#!/usr/bin/env python3
"""家园一键日课。纯内存编排，不截图、不识图。

status 扫 40×3 移植矩阵、农田、六锅、背包和仓库存粮。
harvest_matrices 按最近邻蛇形走近，点交互键采摘可采的草、树枝、浆果。
daily 串行：巡收 → 有成熟/巨果/待照料才调 farm_run → 仓库有火龙果且树枝够 3 根才调 cook_run 煮火龙果派 → 导出日报快照。

火龙果派辅料只认树枝。浆果、多汁浆果、番茄再多也不顶这 3 根。
read_fn / tap_fn / move_skill / farm / cook / 录屏都可以注入。离线单测不碰 adb。
没有人允许，不要自己跑真机。
"""
import argparse
import json
import os

import cooking
import farming
import highlight_recorder


MODES = ("status", "harvest_matrices", "daily")
KIND_ORDER = ("grass", "sapling", "berrybush")
# 40×3。每类一块 5×8，和 transplant_run 的配额一致。扫描不要求正好 120 株。
MATRIX_PER_KIND = 40
MATRIX_KINDS = 3
# 2400x1080 烹饪/交互实测兜底，和 cook_run 同一颗。不是 coords.json 里新的已验证声明。
INTERACT_XY = (1963, 848)
DRAGONPIE_TWIGS = 3
DRAGONPIE_RECIPE = "dragonpie"
TWIG_PREFABS = ("twigs",)
# 这些永远不能充当火龙果派的辅料。门禁只数树枝。
BERRY_PREFABS = ("berries", "berries_juicy", "tomato")
KIND_ALIASES = {
    "grass": "grass",
    "dug_grass": "grass",
    "sapling": "sapling",
    "dug_sapling": "sapling",
    "berrybush": "berrybush",
    "berry": "berrybush",
    "berries": "berrybush",
    "dug_berrybush": "berrybush",
}
ROW_TOL = 0.75
ARRIVE_DIST = 1.2
FOOD_PREFABS = frozenset({
    "dragonfruit", "tomato", "carrot", "corn", "pumpkin", "potato",
    "watermelon", "eggplant", "asparagus", "garlic", "onion", "pepper",
    "pomegranate", "durian", "berries", "berries_juicy",
    "dragonpie", "meatballs", "perogies", "meat", "smallmeat", "monstermeat",
    "ice", "honey", "butterflywings", "froglegs",
    "green_cap", "green_cap_cooked", "bird_egg", "egg",
})
TRANSPLANT_LABELS = {
    "grass": "草",
    "sapling": "树枝",
    "berrybush": "浆果丛",
}


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    if number.is_integer():
        return int(number)
    return number


def _int(value, default=None):
    number = _num(value)
    if number is None:
        return default
    return int(number)


def _prefab(unit):
    if isinstance(unit, str):
        return unit.strip()
    if isinstance(unit, dict):
        return str(unit.get("prefab") or unit.get("name") or "").strip()
    return ""


def _action_set(unit):
    if not isinstance(unit, dict) or "actions" not in unit:
        return set()
    acts = unit.get("actions")
    if not isinstance(acts, (list, tuple, set)):
        return set()
    out = set()
    for item in acts:
        got = _int(item)
        if got is not None:
            out.add(got)
    return out


def _count_map(mapping, items=None):
    out = {}
    if isinstance(mapping, dict):
        for key, val in mapping.items():
            got = _int(val, 0) or 0
            if got > 0:
                out[str(key)] = out.get(str(key), 0) + got
        if out or items is None:
            return out
    for it in items or []:
        if not isinstance(it, dict):
            continue
        pref = _prefab(it)
        if not pref:
            continue
        num = it.get("num")
        if num is None:
            num = it.get("count", 1)
        got = _int(num, 0) or 0
        if got > 0:
            out[pref] = out.get(pref, 0) + got
    return out


def _stock_count(snap, key, items_key, prefab):
    if not isinstance(snap, dict):
        return 0
    return _count_map(snap.get(key), snap.get(items_key)).get(prefab, 0)


def parse_kinds(value, default=KIND_ORDER):
    """逗号分隔。grass / sapling / berrybush。空串用默认三类。"""
    if value is None or value == "":
        return list(default)
    if isinstance(value, (list, tuple, set)):
        parts = list(value)
    else:
        parts = str(value).split(",")
    out = []
    seen = set()
    for part in parts:
        name = str(part or "").strip().lower()
        if not name:
            continue
        kind = KIND_ALIASES.get(name)
        if kind is None:
            raise ValueError("未知种类 %s" % name)
        if kind not in seen:
            seen.add(kind)
            out.append(kind)
    if not out:
        raise ValueError("kinds 是空的")
    return out


def parse_bbox(value):
    """x0,z0,x1,z1。空表示不过滤，覆盖扫到的全家园移植区。"""
    if value is None or value == "":
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        parts = value[:4]
    else:
        parts = str(value).replace(" ", "").split(",")
        if len(parts) != 4:
            raise ValueError("bbox 需要 x0,z0,x1,z1")
    try:
        x0, z0, x1, z1 = (float(part) for part in parts)
    except (TypeError, ValueError):
        raise ValueError("bbox 不是数字")
    return (min(x0, x1), min(z0, z1), max(x0, x1), max(z0, z1))


def matrix_kind(prefab):
    """地上 grass* / sapling* / berrybush*。dug_*、草壁虎、断草不算矩阵株。"""
    dug = farming.transplant_source_kind(prefab)
    if dug == "dug_grass":
        return "grass"
    if dug == "dug_sapling":
        return "sapling"
    if dug == "dug_berrybush":
        return "berrybush"
    return None


def _point(unit):
    if isinstance(unit, dict) and isinstance(unit.get("unit"), dict):
        point = farming._xz(unit.get("unit"))
        if point is not None:
            return point
    return farming._xz(unit)


def _in_bbox(point, bbox):
    if bbox is None:
        return True
    if point is None:
        return False
    x0, z0, x1, z1 = bbox
    return x0 - 1e-6 <= point[0] <= x1 + 1e-6 and z0 - 1e-6 <= point[1] <= z1 + 1e-6


def _blank_kind_row():
    return {"total": 0, "harvestable": 0, "needs_fertilizer": 0}


def scan_matrix(units, kinds=None, bbox=None):
    """40×3 资源矩阵计数。8 是可采摘，50 是待施肥。树枝苗出现 50 也照实计数，但不在这里施肥。"""
    wanted = set(kinds or KIND_ORDER)
    by_kind = {kind: _blank_kind_row() for kind in KIND_ORDER}
    plants = []
    for unit in units or []:
        if not isinstance(unit, dict):
            continue
        kind = matrix_kind(_prefab(unit))
        if kind is None or kind not in by_kind:
            continue
        point = _point(unit)
        if bbox is not None and not _in_bbox(point, bbox):
            continue
        acts = _action_set(unit)
        harvestable = farming.ACTION_PICK in acts
        needs_fertilizer = farming.ACTION_FERTILIZE in acts
        row = by_kind[kind]
        row["total"] += 1
        if harvestable:
            row["harvestable"] += 1
        if needs_fertilizer:
            row["needs_fertilizer"] += 1
        plants.append({
            "id": unit.get("id", unit.get("unit_id")),
            "prefab": _prefab(unit),
            "kind": kind,
            "x": None if point is None else point[0],
            "z": None if point is None else point[1],
            "harvestable": harvestable,
            "needs_fertilizer": needs_fertilizer,
            "wanted": kind in wanted,
            "unit": unit,
        })
    harvestable = sum(row["harvestable"] for row in by_kind.values())
    needs_fertilizer = sum(row["needs_fertilizer"] for row in by_kind.values())
    return {
        "by_kind": by_kind,
        "harvestable": harvestable,
        "needs_fertilizer": needs_fertilizer,
        "total": sum(row["total"] for row in by_kind.values()),
        "plants": plants,
        "expected_per_kind": MATRIX_PER_KIND,
        "kinds": MATRIX_KINDS,
    }


def _dist(a, b):
    if a is None or b is None:
        return None
    return farming._dist_xz(a, b)


def order_snake_nearest(plants, origin, row_tol=ROW_TOL):
    """最近邻蛇形。

    先按 z 分排，排内按 x。偶数排从左到右，奇数排从右到左，和 transplant 矩阵同一条蛇。
    起点是离 origin 最近的一株。先沿蛇走到这条蛇的尽头，再回头收起点前面没走到的，避免从排尾跳回排头。
    没有坐标的株不进顺序。origin 缺失时不旋转，从蛇头开始。
    """
    located = []
    for plant in plants or []:
        point = _point(plant)
        if point is None:
            continue
        located.append((point, plant))
    if not located:
        return []
    located.sort(key=lambda item: (item[0][1], item[0][0]))
    try:
        tol = float(row_tol)
    except (TypeError, ValueError):
        tol = ROW_TOL
    if tol < 0:
        tol = ROW_TOL
    rows = []
    anchors = []
    for point, plant in located:
        if not rows or abs(point[1] - anchors[-1]) > tol:
            rows.append([(point, plant)])
            anchors.append(point[1])
        else:
            rows[-1].append((point, plant))
    snake = []
    for index, row in enumerate(rows):
        row.sort(key=lambda item: item[0][0])
        if index % 2 == 1:
            row.reverse()
        snake.extend(plant for _point, plant in row)
    if origin is None:
        return snake
    origin_point = farming._xz(origin)
    if origin_point is None:
        return snake
    best_i = 0
    best_d = None
    for index, plant in enumerate(snake):
        point = _point(plant)
        dist = _dist(origin_point, point)
        if dist is None:
            continue
        if best_d is None or dist < best_d - 1e-9 or (abs(dist - best_d) <= 1e-9 and index < best_i):
            best_d = dist
            best_i = index
    forward = snake[best_i:]
    backward = list(reversed(snake[:best_i]))
    return forward + backward


def select_harvestable(units, kinds=None, bbox=None):
    """可采摘（actions 含 8）且种类、范围都命中的移植株。保留原 unit，给走位用。"""
    wanted = set(kinds or KIND_ORDER)
    picked = []
    for unit in units or []:
        if not isinstance(unit, dict):
            continue
        kind = matrix_kind(_prefab(unit))
        if kind is None or kind not in wanted:
            continue
        if farming.ACTION_PICK not in _action_set(unit):
            continue
        point = _point(unit)
        if point is None:
            continue
        if bbox is not None and not _in_bbox(point, bbox):
            continue
        picked.append(unit)
    return picked


def _food_counts(mapping, items=None):
    counts = _count_map(mapping, items)
    return {key: counts[key] for key in counts if key in FOOD_PREFABS}


def summarize_food(snap):
    """背包和仓库里的存粮。树枝、原木不算口粮。"""
    if not isinstance(snap, dict):
        return {"bag": {}, "warehouse": {}}
    return {
        "bag": _food_counts(snap.get("inventory"), snap.get("inventory_items")),
        "warehouse": _food_counts(snap.get("warehouse"), snap.get("warehouse_items")),
    }


def scan_farm(units):
    """复用 farming.py。成熟、巨果、待照料（273）分开计，不在这里猜按钮。"""
    rows = [unit for unit in units or [] if isinstance(unit, dict)]
    tiles = farming.find_farm_tiles(rows)
    reports = []
    for tile in tiles:
        report = farming.tile_pit_report(rows, tile["x"], tile["z"])
        reports.append({
            "x": tile["x"],
            "z": tile["z"],
            "empty": report["empty"],
            "plants": report["plants"],
            "debris": report["debris"],
            "missing": report["missing"],
            "occupied": report["occupied"],
        })
    mature = [unit for unit in rows if farming.is_mature_crop(unit)]
    giant = [unit for unit in rows if farming.is_giant_crop(unit)]
    tend = [unit for unit in rows if farming.needs_tend_talk(unit)]
    debris = [unit for unit in rows if farming.is_clearable_debris(unit)]
    return {
        "tiles": reports,
        "tile_count": len(reports),
        "mature": len(mature),
        "giant": len(giant),
        "tend": len(tend),
        "debris": len(debris),
        "needs_run": bool(mature or giant or tend),
    }


def farm_modes(farm):
    """有成熟或巨果走 harvest，有照料对话走 tend。两样都有就先收再照料。"""
    if not isinstance(farm, dict):
        return []
    modes = []
    if farm.get("mature") or farm.get("giant"):
        modes.append("harvest")
    if farm.get("tend"):
        modes.append("tend")
    return modes


def scan_pots(units):
    """复用 cooking.py 的三态。不是锅的不进 pots_count。"""
    pots = cooking.find_pots(units or [])
    by_state = {name: 0 for name in cooking.POT_STATES}
    brief = []
    for pot in pots:
        state = pot.get("state") or cooking.POT_UNKNOWN
        by_state[state] = by_state.get(state, 0) + 1
        brief.append({
            "id": pot.get("id"),
            "x": pot.get("x"),
            "z": pot.get("z"),
            "state": state,
            "actions": list(pot.get("actions") or []),
        })
    return {
        "pots_count": len(pots),
        "by_state": by_state,
        "pots": brief,
    }


def _usage_has_berries(got):
    """cook_run 的用量里出现浆果，就算这次辅料被换掉了。"""
    if not isinstance(got, dict):
        return False
    details = got.get("details") if isinstance(got.get("details"), dict) else got
    cap = details.get("capacity") if isinstance(details, dict) else None
    if not isinstance(cap, dict):
        return False
    usage = cap.get("usage") or {}
    if not isinstance(usage, dict):
        return False
    for pref in BERRY_PREFABS:
        slot = usage.get(pref)
        if isinstance(slot, dict):
            total = _int(slot.get("total"), 0) or 0
        else:
            total = _int(slot, 0) or 0
        if total > 0:
            return True
    return False


def dragonpie_filler_locked():
    """火龙果派辅料必须仍是且只是树枝。配方被改成就拒绝开煮。"""
    recipe = cooking.get_recipe(DRAGONPIE_RECIPE)
    if not recipe:
        return False
    fillers = []
    for group in recipe.get("groups") or ():
        if group.get("role") == "filler":
            fillers.append(tuple(group.get("prefabs") or ()))
    return fillers == [TWIG_PREFABS]


def _pool_count(pools, prefab):
    return sum(pool.get(prefab, 0) for pool in pools)


def dragonpie_ready(bag=None, warehouse=None, icebox=None):
    """仓库有火龙果，且树枝够 3 根，才可以煮。浆果不计入，也不返回成辅料。"""
    bag_counts = _count_map(bag)
    wh_counts = _count_map(warehouse)
    ice_counts = _count_map(icebox)
    fruit = wh_counts.get("dragonfruit", 0)
    twigs = (
        wh_counts.get("twigs", 0)
        + bag_counts.get("twigs", 0)
        + ice_counts.get("twigs", 0)
    )
    berries = _pool_count((bag_counts, wh_counts, ice_counts), "berries")
    berries += _pool_count((bag_counts, wh_counts, ice_counts), "berries_juicy")
    berries += _pool_count((bag_counts, wh_counts, ice_counts), "tomato")
    sources = (
        ("warehouse", wh_counts.get("twigs", 0)),
        ("bag", bag_counts.get("twigs", 0)),
        ("icebox", ice_counts.get("twigs", 0)),
    )
    filler_source = None
    best = -1
    for name, have in sources:
        if have > best:
            best = have
            filler_source = name
    plan = {
        "ok": False,
        "batches": 0,
        "recipe": DRAGONPIE_RECIPE,
        "filler_prefab": "twigs",
        "filler_count": DRAGONPIE_TWIGS,
        "primary_source": "warehouse",
        "filler_source": filler_source if best > 0 else None,
        "dragonfruit": fruit,
        "twigs": twigs,
        "berries_ignored": berries,
        "berries_used": False,
        "reason": "",
    }
    if not dragonpie_filler_locked():
        plan["reason"] = "火龙果派辅料不是树枝，拒绝开煮"
        plan["filler_source"] = None
        return plan
    if fruit < 1:
        plan["reason"] = "仓库没有火龙果"
        plan["filler_source"] = None
        return plan
    if twigs < DRAGONPIE_TWIGS:
        plan["reason"] = "树枝不足 %d 根，绝不用浆果" % DRAGONPIE_TWIGS
        plan["filler_source"] = None
        return plan
    plan["ok"] = True
    plan["batches"] = min(fruit, twigs // DRAGONPIE_TWIGS)
    plan["reason"] = "可煮 %d 份火龙果派（火龙果 + %d 树枝）" % (
        plan["batches"], DRAGONPIE_TWIGS,
    )
    return plan


def _first(snap, keys):
    if not isinstance(snap, dict):
        return None
    for key in keys:
        if key in snap and snap.get(key) is not None:
            return snap.get(key)
    for nest in ("home", "player", "stats", "snapshot", "state"):
        nested = snap.get(nest)
        if not isinstance(nested, dict):
            continue
        for key in keys:
            if key in nested and nested.get(key) is not None:
                return nested.get(key)
    return None


def _prosperity(snap):
    raw = _first(snap, ("prosperity", "prosperity_value", "prosperity_info"))
    if isinstance(raw, dict) and "addr" in raw and "current" not in raw and "value" not in raw:
        current = raw.get("current", raw.get("value", raw.get("have")))
        target = raw.get("target", raw.get("need", raw.get("max")))
        if current is None and target is None:
            return None
        return {"current": current, "target": target}
    return raw


def build_state_snapshot(snap, units=None):
    """daily_report.py --state-json 直接能读的扁平快照。缺的键留 None，不写成 0。"""
    units = units if units is not None else (snap.get("nearby") if isinstance(snap, dict) else None)
    matrix = scan_matrix(units)
    pots = scan_pots(units)
    transplants = {}
    for kind in KIND_ORDER:
        transplants[TRANSPLANT_LABELS[kind]] = matrix["by_kind"][kind]["total"]
    warehouse = None
    if isinstance(snap, dict) and "warehouse" in snap:
        warehouse = _count_map(snap.get("warehouse"), snap.get("warehouse_items"))
    return {
        "home_star": _num(_first(snap, ("home_star", "home_level", "star"))),
        "warehouse_level": _num(_first(snap, (
            "warehouse_level", "warehouse_star", "warehouse_lv",
        ))),
        "prosperity": _prosperity(snap),
        "hp": _num(_first(snap, ("hp", "health"))),
        "hunger": _num(_first(snap, ("hunger",))),
        "sanity": _num(_first(snap, ("sanity",))),
        "warehouse": warehouse,
        "transplants": transplants,
        "pots_count": pots["pots_count"],
    }


def _json_default(obj):
    if isinstance(obj, tuple):
        return list(obj)
    if isinstance(obj, set):
        return sorted(str(item) for item in obj)
    return str(obj)


def write_state(path, state):
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2, default=_json_default)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def _live_read(units=True, inventory=False):
    import gamestate_fast as GS
    got = GS.read_states(
        allow_discover=False, units=bool(units), inventory=bool(inventory),
    )
    if not isinstance(got, dict):
        return {"_read_failed": True, "nearby": None, "inventory": None}
    return got


class HomeDailyRunner(object):
    """一次家园日课。dry_run 只记走位和点击，不调用 tap_fn / move_skill。"""

    def __init__(self, read_fn=None, tap_fn=None, move_skill=None, coords=None,
                 sleep_fn=None, clock_fn=None, log_fn=None, dry_run=False,
                 verbose=False, kinds=None, max_picks=0, bbox=None,
                 state_out=None, record_highlight=False,
                 farm_runner_factory=None, cook_runner_factory=None,
                 recorder_factory=None, now_fn=None,
                 history_xy=None, primary_xy=None, filler_xy=None):
        self.read_fn = read_fn
        self.tap_fn = tap_fn
        self.move_skill = move_skill
        self.coords = coords
        self.sleep_fn = sleep_fn
        self.clock_fn = clock_fn
        self.log_fn = log_fn or (lambda text: print(text, flush=True))
        self.dry_run = bool(dry_run)
        self.verbose = bool(verbose)
        try:
            self.kinds = parse_kinds(kinds)
        except ValueError:
            self.kinds = list(KIND_ORDER)
            self._kinds_error = "未知种类"
        else:
            self._kinds_error = None
        try:
            self.max_picks = int(max_picks or 0)
        except (TypeError, ValueError):
            self.max_picks = 0
        if self.max_picks < 0:
            self.max_picks = 0
        try:
            self.bbox = parse_bbox(bbox)
            self._bbox_error = None
        except ValueError as exc:
            self.bbox = None
            self._bbox_error = str(exc)
        self.state_out = state_out or None
        self.record_highlight = bool(record_highlight)
        self.farm_runner_factory = farm_runner_factory
        self.cook_runner_factory = cook_runner_factory
        self.recorder_factory = recorder_factory
        self.now_fn = now_fn
        self.history_xy = history_xy or None
        self.primary_xy = primary_xy or None
        self.filler_xy = filler_xy or None
        self.trace = []
        self._pos = None

    @classmethod
    def from_live(cls, **opts):
        """真机装配。钉死 2400x1080，不读画面、不识图。"""
        os.environ.setdefault("DS_COORDS_NO_PROBE", "1")
        import actions as A
        import move_skill as MS
        coords = A.Coords()
        move = MS.MoveSkill(coords, swipe_fn=A.swipe)
        return cls(
            read_fn=_live_read, tap_fn=A.tap, move_skill=move, coords=coords, **opts,
        )

    def run(self, mode):
        name = str(mode or "status")
        if name not in MODES:
            return self._result(False, "BAD_MODE", "未知模式 %s" % name, mode=name)
        if self._kinds_error:
            return self._result(False, "BAD_KINDS", self._kinds_error, mode=name)
        if self._bbox_error:
            return self._result(False, "BAD_BBOX", self._bbox_error, mode=name)
        if not self.record_highlight:
            return self._dispatch(name)
        return self._with_highlight(name)

    def _dispatch(self, mode):
        fn = {
            "status": self.status,
            "harvest_matrices": self.harvest_matrices,
            "daily": self.daily,
        }.get(mode)
        return fn()

    def _with_highlight(self, mode):
        category = "transplant" if mode == "harvest_matrices" else "farming"
        title = {
            "status": "家园状态",
            "harvest_matrices": "移植巡收",
            "daily": "家园日课",
        }.get(mode, "家园日课")
        rec = None
        try:
            rec = self._make_recorder(title, category)
            with rec:
                result = self._dispatch(mode)
        except Exception as exc:
            self._say("[home] 高光录屏没有包住日课：%s" % exc)
            if rec is None:
                result = self._dispatch(mode)
            else:
                result = self._result(False, "HIGHLIGHT_FAILED", str(exc), mode=mode)
        if isinstance(result, dict):
            details = dict(result.get("details") or {})
            details["highlight"] = self._highlight_brief(rec)
            result = dict(result)
            result["details"] = details
        return result

    def _make_recorder(self, title, category):
        if callable(self.recorder_factory):
            return self.recorder_factory(
                title=title, category=category, dry_run=self.dry_run, now_fn=self.now_fn,
            )
        kwargs = {
            "title": title,
            "category": category,
            "dry_run": self.dry_run,
        }
        if self.now_fn is not None:
            kwargs["now_fn"] = self.now_fn
        return highlight_recorder.HighlightRecorder(**kwargs)

    @staticmethod
    def _highlight_brief(rec):
        if rec is None:
            return None
        result = getattr(rec, "result", None)
        if isinstance(result, dict):
            return {
                "ok": result.get("ok"),
                "code": result.get("code"),
                "local_path": result.get("local_path"),
                "dry_run": result.get("dry_run"),
                "category": result.get("category"),
                "title": result.get("title"),
            }
        return {"started": bool(getattr(rec, "started", False))}

    def _say(self, text):
        try:
            self.log_fn(text)
        except Exception:
            pass

    def _v(self, text):
        if self.verbose:
            self._say(text)

    def _result(self, ok, code, reason, mode=None, **details):
        payload = {
            "ok": bool(ok),
            "code": code,
            "reason": reason or "",
            "mode": mode,
            "details": details,
        }
        self._say("[home] %s %s %s" % (mode or "", code, reason or ""))
        return payload

    def read(self, units=True, inventory=False):
        if not callable(self.read_fn):
            return {"_read_failed": True, "nearby": None, "inventory": None}
        try:
            got = self.read_fn(units=units, inventory=inventory)
        except TypeError:
            got = self.read_fn()
        if not isinstance(got, dict):
            return {"_read_failed": True, "nearby": None, "inventory": None}
        return got

    def _units(self, snap):
        if not isinstance(snap, dict) or snap.get("_read_failed"):
            return None
        rows = snap.get("nearby")
        if not isinstance(rows, list):
            return None
        return [row for row in rows if isinstance(row, dict)]

    def _read_world(self, inventory=False):
        snap = self.read(units=True, inventory=inventory)
        return snap, self._units(snap)

    def _origin(self, snap):
        if isinstance(snap, dict):
            point = farming._xz(snap.get("position"))
            if point is not None:
                self._pos = [point[0], 0.0, point[1]]
                return point
        if isinstance(self._pos, (list, tuple)) and len(self._pos) >= 3:
            return (float(self._pos[0]), float(self._pos[2]))
        return None

    def walk_to(self, x, z):
        target = [float(x), 0.0, float(z)]
        self.trace.append({
            "op": "walk", "x": float(x), "z": float(z), "arrive": ARRIVE_DIST,
        })
        self._v("[home] walk (%.2f, %.2f)" % (x, z))
        if self.dry_run:
            self._pos = target
            return {"ok": True, "dry_run": True, "arrived": True}
        if self.move_skill is None:
            return {"ok": False, "arrived": False, "reason": "no move"}
        fn = getattr(self.move_skill, "walk_to", None)
        if not callable(fn):
            return {"ok": False, "arrived": False, "reason": "no walk_to"}
        try:
            walked = fn(self._pos_fn, target, arrive_dist=ARRIVE_DIST, max_steps=12)
        except TypeError:
            walked = fn(self._pos_fn, target)
        self._pos = target
        if isinstance(walked, dict):
            return walked
        return {"ok": True, "walked": walked}

    def _pos_fn(self):
        snap = self.read(units=False, inventory=False)
        point = farming._xz(snap.get("position")) if isinstance(snap, dict) else None
        if point is not None:
            return [float(point[0]), 0.0, float(point[1])]
        if isinstance(self._pos, (list, tuple)) and len(self._pos) >= 3:
            return [float(self._pos[0]), float(self._pos[1]), float(self._pos[2])]
        return [0.0, 0.0, 0.0]

    def tap_interact(self):
        x, y = INTERACT_XY
        self.trace.append({"op": "tap", "kind": "interact", "x": x, "y": y})
        self._v("[home] tap interact (%s,%s)" % (x, y))
        if self.dry_run:
            return {"ok": True, "dry_run": True}
        if not callable(self.tap_fn):
            return {"ok": False, "reason": "no tap"}
        try:
            self.tap_fn(x, y)
        except TypeError:
            self.tap_fn((x, y))
        return {"ok": True}

    def status(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="status")
        matrix = scan_matrix(units, kinds=self.kinds, bbox=self.bbox)
        farm = scan_farm(units)
        pots = scan_pots(units)
        food = summarize_food(snap)
        state = build_state_snapshot(snap, units)
        wrote = self._write_state(state)
        for kind in KIND_ORDER:
            row = matrix["by_kind"][kind]
            self._say(
                "[home] %s 共 %d 可采 %d 待施肥 %d"
                % (kind, row["total"], row["harvestable"], row["needs_fertilizer"])
            )
        self._say(
            "[home] 田 %d 成熟 %d 巨果 %d 待照料 %d 锅 %d"
            % (farm["tile_count"], farm["mature"], farm["giant"], farm["tend"], pots["pots_count"])
        )
        return self._result(
            True, "OK", "家园状态", mode="status",
            matrix=self._public_matrix(matrix), farm=farm, pots=pots, food=food,
            state=state, state_out=wrote,
        )

    def harvest_matrices(self):
        snap, units = self._read_world(inventory=False)
        if units is None:
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="harvest_matrices")
        origin = self._origin(snap)
        pending = select_harvestable(units, kinds=self.kinds, bbox=self.bbox)
        ordered = order_snake_nearest(pending, origin)
        if self.max_picks:
            ordered = ordered[:self.max_picks]
        picked = []
        for unit in ordered:
            point = _point(unit)
            if point is None:
                continue
            kind = matrix_kind(_prefab(unit))
            walked = self.walk_to(point[0], point[1])
            if not walked.get("ok") and not self.dry_run:
                return self._result(
                    False, "MOVE_FAILED", "走近失败", mode="harvest_matrices",
                    picked=picked, planned=len(ordered),
                )
            tapped = self.tap_interact()
            if not tapped.get("ok"):
                return self._result(
                    False, "TAP_FAILED", "交互键没点上", mode="harvest_matrices",
                    picked=picked, planned=len(ordered),
                )
            picked.append({
                "id": unit.get("id", unit.get("unit_id")),
                "prefab": _prefab(unit),
                "kind": kind,
                "x": point[0],
                "z": point[1],
            })
        self._say("[home] 巡收 %d / %d" % (len(picked), len(ordered)))
        return self._result(
            True, "OK" if not self.dry_run else "PLAN",
            "巡收 %d 株" % len(picked), mode="harvest_matrices",
            picked=picked, planned=len(ordered), kinds=list(self.kinds),
            max_picks=self.max_picks, bbox=self.bbox,
            interact=list(INTERACT_XY), dry_run=self.dry_run,
        )

    def daily(self):
        steps = []
        harvest = self.harvest_matrices()
        steps.append({"step": "harvest_matrices", "code": harvest.get("code"), "ok": harvest.get("ok")})
        if harvest.get("code") == "READ_FAILED":
            return self._result(
                False, "READ_FAILED", harvest.get("reason") or "巡收没读到内存",
                mode="daily", steps=steps, harvest=harvest.get("details"),
            )
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(
                False, "READ_FAILED", "巡收后内存读失败", mode="daily",
                steps=steps, harvest=harvest.get("details"),
            )
        farm_info = scan_farm(units)
        farm_step = self._run_farm(farm_info)
        steps.append({
            "step": "farm",
            "called": farm_step["called"],
            "modes": farm_step["modes"],
            "ok": farm_step["ok"],
        })
        cook_step = self._run_cook(snap)
        steps.append({
            "step": "cook",
            "called": cook_step["called"],
            "skipped": cook_step["skipped"],
            "ok": cook_step["ok"],
        })
        snap, units = self._read_world(inventory=True)
        if units is None:
            state = None
            wrote = None
            write_error = "导出前内存读失败"
        else:
            state = build_state_snapshot(snap, units)
            wrote, write_error = self._write_state_result(state)
        steps.append({"step": "snapshot", "ok": write_error is None, "state_out": wrote})
        ok = self._daily_ok(harvest, farm_step, cook_step, write_error)
        code = "OK" if ok else "PARTIAL"
        if self.dry_run and ok:
            code = "PLAN"
        reason = self._daily_reason(harvest, farm_step, cook_step)
        return self._result(
            ok, code, reason, mode="daily",
            steps=steps, harvest=harvest.get("details"), farm=farm_step, cook=cook_step,
            state=state, state_out=wrote, dry_run=self.dry_run,
        )

    def _daily_ok(self, harvest, farm_step, cook_step, write_error):
        if harvest.get("code") == "READ_FAILED":
            return False
        if not self.dry_run and not harvest.get("ok"):
            return False
        if farm_step["called"] and not farm_step["ok"] and not self.dry_run:
            return False
        if cook_step["called"] and not cook_step["ok"] and not self.dry_run:
            return False
        if write_error:
            return False
        return True

    @staticmethod
    def _daily_reason(harvest, farm_step, cook_step):
        picked = (harvest.get("details") or {}).get("picked") or []
        if farm_step["called"]:
            farm_text = "农田 " + ",".join(farm_step["modes"])
        else:
            farm_text = "农田不用管"
        if cook_step["skipped"]:
            cook_text = "跳过烹饪（%s）" % cook_step["reason"]
        elif cook_step["called"]:
            cook_text = "煮火龙果派 %s 份" % cook_step.get("batches")
        else:
            cook_text = "没煮"
        return "巡收 %d，%s，%s" % (len(picked), farm_text, cook_text)

    def _run_farm(self, farm_info):
        modes = farm_modes(farm_info)
        step = {
            "needed": bool(modes),
            "called": False,
            "modes": modes,
            "results": [],
            "ok": True,
            "mature": farm_info.get("mature"),
            "giant": farm_info.get("giant"),
            "tend": farm_info.get("tend"),
        }
        if not modes:
            self._say("[home] 农田没有成熟、巨果或待照料，不调 farm_run")
            return step
        step["called"] = True
        for mode in modes:
            self._say("[home] farm_run %s" % mode)
            runner = self._make_farm_runner()
            try:
                got = runner.run(mode)
            except Exception as exc:
                got = {"ok": False, "code": "FARM_ERROR", "reason": str(exc), "mode": mode}
            step["results"].append(self._brief_child(got))
            if not self._child_ok(got):
                step["ok"] = False
        return step

    def _make_farm_runner(self):
        if callable(self.farm_runner_factory):
            return self.farm_runner_factory(
                read_fn=self.read_fn, tap_fn=self.tap_fn, move_skill=self.move_skill,
                coords=self.coords, sleep_fn=self.sleep_fn, log_fn=self.log_fn,
                dry_run=self.dry_run, verbose=self.verbose,
            )
        import farm_run
        return farm_run.FarmRunner(
            read_fn=self.read_fn, tap_fn=self.tap_fn, move_skill=self.move_skill,
            coords=self.coords, sleep_fn=self.sleep_fn, log_fn=self.log_fn,
            dry_run=self.dry_run, verbose=self.verbose,
        )

    def _run_cook(self, snap):
        bag = _count_map(
            snap.get("inventory") if isinstance(snap, dict) else None,
            snap.get("inventory_items") if isinstance(snap, dict) else None,
        )
        warehouse = _count_map(
            snap.get("warehouse") if isinstance(snap, dict) else None,
            snap.get("warehouse_items") if isinstance(snap, dict) else None,
        )
        icebox = _count_map(
            snap.get("icebox") if isinstance(snap, dict) else None,
            snap.get("icebox_items") if isinstance(snap, dict) else None,
        )
        plan = dragonpie_ready(bag, warehouse, icebox)
        step = {
            "called": False,
            "skipped": not plan["ok"],
            "ok": True,
            "reason": plan["reason"],
            "plan": plan,
            "batches": plan["batches"],
            "recipe": DRAGONPIE_RECIPE,
            "filler_prefab": "twigs",
            "berries_used": False,
            "result": None,
        }
        if not plan["ok"]:
            self._say("[home] 跳过烹饪：%s" % plan["reason"])
            return step
        if plan["filler_prefab"] != "twigs" or plan["berries_used"]:
            step["skipped"] = True
            step["ok"] = False
            step["reason"] = "辅料不是树枝，拒绝开煮"
            return step
        step["called"] = True
        step["skipped"] = False
        self._say("[home] cook_run dragonpie x%d 辅料 twigs@%s" % (
            plan["batches"], plan["filler_source"],
        ))
        runner = self._make_cook_runner(plan)
        try:
            got = runner.run("cook")
        except Exception as exc:
            got = {"ok": False, "code": "COOK_ERROR", "reason": str(exc), "mode": "cook"}
        if _usage_has_berries(got):
            step["berries_used"] = True
            step["ok"] = False
            step["reason"] = "烹饪把浆果当了辅料"
        step["result"] = self._brief_child(got)
        if not step["berries_used"]:
            step["ok"] = self._child_ok(got)
        return step

    def _make_cook_runner(self, plan):
        kwargs = {
            "read_fn": self.read_fn,
            "tap_fn": self.tap_fn,
            "move_skill": self.move_skill,
            "coords": self.coords,
            "sleep_fn": self.sleep_fn,
            "clock_fn": self.clock_fn,
            "log_fn": self.log_fn,
            "dry_run": self.dry_run,
            "verbose": self.verbose,
            "recipe": DRAGONPIE_RECIPE,
            "count": plan["batches"],
            "primary_source": "warehouse",
            "filler_source": plan["filler_source"] or "warehouse",
            "history_xy": self.history_xy,
            "primary_xy": self.primary_xy,
            "filler_xy": self.filler_xy,
        }
        if callable(self.cook_runner_factory):
            return self.cook_runner_factory(**kwargs)
        import cook_run
        return cook_run.CookRunner(**kwargs)

    def _child_ok(self, got):
        if not isinstance(got, dict):
            return False
        if self.dry_run:
            return got.get("code") != "READ_FAILED"
        return bool(got.get("ok"))

    @staticmethod
    def _brief_child(got):
        if not isinstance(got, dict):
            return {"ok": False, "code": "BAD_RESULT", "reason": "子流程没返回 dict"}
        details = got.get("details") if isinstance(got.get("details"), dict) else {}
        return {
            "ok": bool(got.get("ok")),
            "code": got.get("code"),
            "reason": got.get("reason"),
            "mode": got.get("mode"),
            "recipe": details.get("recipe"),
            "target": details.get("target"),
            "capacity": details.get("capacity"),
        }

    def _write_state(self, state):
        path, error = self._write_state_result(state)
        if error:
            self._say("[home] 快照没写成：%s" % error)
        return path

    def _write_state_result(self, state):
        if not self.state_out:
            return None, None
        try:
            return write_state(self.state_out, state), None
        except OSError as exc:
            return None, str(exc)

    @staticmethod
    def _public_matrix(matrix):
        plants = []
        for row in matrix.get("plants") or []:
            plants.append({
                "id": row.get("id"),
                "prefab": row.get("prefab"),
                "kind": row.get("kind"),
                "x": row.get("x"),
                "z": row.get("z"),
                "harvestable": row.get("harvestable"),
                "needs_fertilizer": row.get("needs_fertilizer"),
            })
        return {
            "by_kind": matrix.get("by_kind"),
            "harvestable": matrix.get("harvestable"),
            "needs_fertilizer": matrix.get("needs_fertilizer"),
            "total": matrix.get("total"),
            "expected_per_kind": matrix.get("expected_per_kind"),
            "plants": plants,
        }


def _bbox_type(value):
    try:
        return parse_bbox(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc))


def _kinds_type(value):
    try:
        return parse_kinds(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc))


def build_parser():
    parser = argparse.ArgumentParser(
        description="家园一键日课（纯内存，不截图、不识图）",
    )
    parser.add_argument("--mode", choices=MODES, default="status")
    parser.add_argument(
        "--kinds", type=_kinds_type, default=None,
        help="巡收种类，逗号分隔，默认 grass,sapling,berrybush",
    )
    parser.add_argument(
        "--max-picks", type=int, default=0,
        help="最多采几株。0 表示矩阵里可采的都采",
    )
    parser.add_argument(
        "--bbox", type=_bbox_type, default=None,
        help="只处理这个范围 x0,z0,x1,z1。缺省覆盖扫到的全家园移植区",
    )
    parser.add_argument(
        "--state-out", default=None,
        help="导出 daily_report.py --state-json 能直接读的快照",
    )
    parser.add_argument(
        "--history-xy", default="",
        help="交给 cook_run 的烹饪记录一键填入 X,Y。不传就不会真点投料",
    )
    parser.add_argument("--primary-xy", default="", help="火龙果格 X,Y，和 --filler-xy 一起用")
    parser.add_argument(
        "--filler-xy", default="",
        help="树枝格 X,Y。火龙果派只投树枝，不要把浆果格传进来",
    )
    parser.add_argument("--dry-run", action="store_true", help="只记计划和走位，不点不走")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--record-highlight", action="store_true",
        help="用 highlight_recorder 包住这次日课。干跑不调用 adb",
    )
    return parser


def main(argv=None, runner_factory=None):
    args = build_parser().parse_args(argv)
    logs = []

    def _log(text):
        if args.as_json:
            logs.append(str(text))
        else:
            print(text, flush=True)

    factory = runner_factory or HomeDailyRunner.from_live
    runner = factory(
        dry_run=args.dry_run,
        verbose=args.verbose,
        kinds=args.kinds,
        max_picks=args.max_picks,
        bbox=args.bbox,
        state_out=args.state_out,
        record_highlight=args.record_highlight,
        history_xy=args.history_xy or None,
        primary_xy=args.primary_xy or None,
        filler_xy=args.filler_xy or None,
        log_fn=_log,
    )
    result = runner.run(args.mode)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, default=_json_default))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
