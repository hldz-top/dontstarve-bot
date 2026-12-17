#!/usr/bin/env python3
"""家园种田纯内存自动化。不截图、不识图、不走快捷栏种子。

实机按钮按 2400×1080。coords.json 里已验证的交互/背包开关优先，
缺的用下面这组兜底（种子第一颗是“吃”，栽种在第二颗；工具/肥料第一颗就是装备/施肥）：

  交互/收割/拾取/对话       (1970, 845)
  工具键（锄/壶/锤/池塘打水）(1904, 660)
  放下背负重物（巨大作物）  (1490, 980)
  背包开 (2100, 330)  关 (2212, 75) 白 X，不是 panel_close 红 X
  栽种/催长剂/堆肥（第 2 颗）(2005, 185)   装备（第 1 颗）(2005, 61)
  便便桶 fertilizer 单格不可堆叠，施肥按钮在 (2005, 85)，不走 185
  背包格 origin=(1591, 216) step=(134, 131) 5 列，slot 0..19
  清杂 farm_soil_debris 必须先装备 shovel，再走近点工具键（点交互无效）。
  池塘兜底 (20.5, 0.8)。池塘边只点工具键，禁止点交互，免得误开破路灯维修。

read_fn / tap_fn / move_skill 都可注入。真机路径才碰 gamestate_fast 和 adb。
"""
import argparse
import inspect
import os
import time

import farming


MODES = (
    "status", "harvest", "clear", "till", "fertilize",
    "plant", "water", "tend", "full", "watch",
)

FALLBACK_XY = {
    "interact": (1970, 845),
    "tool": (1904, 660),
    # 2400x1080 真机实测：快捷栏身体/重物槽，把背上的巨大作物放到地上。
    "drop_heavy": (1490, 980),
    "bag_open": (2100, 330),
    # 背包白 X 中心。panel_close (2205, 55) 是地图/任务红 X，点上去关不掉包。
    "bag_close": (2212, 75),
    "plant": (2005, 185),
    "equip": (2005, 61),
    "fertilize": (2005, 185),
    # 便便桶单格，菜单没有「吃/检查」占第一颗，施肥在第二颗更靠上。
    "fertilize_bucket": (2005, 85),
}
# 只拿已验证的世界按钮。装备兜底 (2005, 61) 与 bag_menu_equip 一致。
# bag_close 不映射 panel_close。显式传入 bag_close 仍走 resolve_ui 的 explicit 覆盖。
JSON_XY = {
    "interact": "btn_interact",
    "bag_open": "btn_bag",
}
BAG_ORIGIN = (1591, 216)
BAG_STEP = (134, 131)
BAG_COLS = 5
BAG_SLOTS = 20
HOTBAR_Y_MIN = 900
POND_FALLBACK = (20.5, 0.8)
WATER_REFILL_AT = 15
HOE_PREFAB = "farm_hoe"
CAN_PREFABS = ("wateringcan", "premiumwateringcan")
FORMULA_PREFABS = (
    "soil_amender_fermented", "soil_amender_high", "soil_amender_med",
    "soil_amender_low", "spoiled_fish", "spoiled_fish_small",
)
# 有耐久字段的肥料；其余可堆叠肥料内存里 left=0 是正常的，只看 num。
DURABILITY_FERTILIZERS = frozenset({
    "soil_amender_fermented", "soil_amender_high", "soil_amender_med",
    "soil_amender_low", "fertilizer",
})
COMPOST_PREFABS = ("compostwrap", "compost", "spoiled_food")
MANURE_PREFABS = ("fertilizer", "poop", "guano")
FERTILIZER_GROUPS = (
    ("formula", FORMULA_PREFABS, "缺催长剂", "催长剂"),
    ("compost", COMPOST_PREFABS, "缺堆肥", "堆肥"),
    ("manure", MANURE_PREFABS, "缺便便", "便便"),
)
INTERACT_DIST = 1.6
DEBRIS_DIST = 1.5
# 相邻坑距 1.33，半距 0.665。容差必须小于半距，否则人会停在更靠近邻排空坑的位置。
PLANT_ARRIVE = 0.30
PLANT_LIMIT = 0.50
PLANT_CONFIRM_DIST = 0.50
PLANT_NEAREST_MARGIN = 0.12
TILL_STALL_LIMIT = 2
CONFIRM_POLLS = 3


def _xy_of(coords, key):
    """从注入表或 Coords 取一颗已验证的点。没有就 None，不猜。"""
    if coords is None:
        return None
    if isinstance(coords, dict):
        val = coords.get(key)
        if isinstance(val, (list, tuple)) and len(val) >= 2:
            return (int(val[0]), int(val[1]))
        if isinstance(val, dict) and val.get("verified") and val.get("x") is not None:
            return (int(val["x"]), int(val["y"]))
        return None
    verified = getattr(coords, "verified", None)
    getter = getattr(coords, "get", None)
    if not callable(verified) or not callable(getter):
        return None
    try:
        if not verified(key):
            return None
        got = getter(key)
    except Exception:
        return None
    if isinstance(got, (list, tuple)) and len(got) >= 2:
        return (int(got[0]), int(got[1]))
    return None


def resolve_ui(coords=None):
    """交互和开背包优先 coords.json。关背包用白 X 兜底，不借用 panel_close。

    调用方显式传入 bag_close 才覆盖兜底。工具键、栽种、装备用实机兜底。
    """
    out = dict(FALLBACK_XY)
    explicit = {name: _xy_of(coords, name) for name in FALLBACK_XY}
    for name, key in JSON_XY.items():
        got = _xy_of(coords, key)
        if got and explicit.get(name) is None:
            out[name] = got
    for name, got in explicit.items():
        if got:
            out[name] = got
    return out


def _dur(obj):
    if not isinstance(obj, dict):
        return None
    for key in ("dur", "left", "useLeft", "uses", "durability"):
        if obj.get(key) is None:
            continue
        try:
            return float(obj.get(key))
        except (TypeError, ValueError):
            return None
    return None


def _slot_of(item):
    if not isinstance(item, dict) or item.get("slot") is None:
        return None
    try:
        slot = int(item.get("slot"))
    except (TypeError, ValueError):
        return None
    if slot < 0 or slot >= BAG_SLOTS:
        return None
    return slot


def _num_of(item):
    if not isinstance(item, dict):
        return 0
    if item.get("num") is None:
        return 1
    try:
        return int(item.get("num"))
    except (TypeError, ValueError):
        return 0


def find_bag_item(snap, prefab):
    """背包明细里该 prefab 的一格。没有 slot 的不能点。"""
    best = None
    items = snap.get("inventory_items") if isinstance(snap, dict) else None
    for it in items or []:
        if not isinstance(it, dict) or it.get("prefab") != prefab:
            continue
        slot = _slot_of(it)
        num = _num_of(it)
        if slot is None or num <= 0:
            continue
        dur = _dur(it)
        rank = (dur if dur is not None else -1.0, num, -slot)
        if best is None or rank > best[0]:
            best = (rank, it)
    return best[1] if best else None


def hand_info(snap):
    """兼容 equipped.hand.prefab（实机描述）和 gamestate 直接给出的手上 dict。"""
    if not isinstance(snap, dict):
        return None, None
    eq = snap.get("equipped")
    if isinstance(eq, str):
        return eq or None, None
    if not isinstance(eq, dict):
        return None, None
    src = eq.get("hand") if isinstance(eq.get("hand"), dict) else eq
    pref = src.get("prefab")
    return (str(pref) if pref else None), _dur(src)


def count_prefab(snap, prefab):
    if not isinstance(snap, dict):
        return 0
    inv = snap.get("inventory")
    if isinstance(inv, dict) and prefab in inv:
        try:
            return int(inv.get(prefab) or 0)
        except (TypeError, ValueError):
            return 0
    total = 0
    for it in snap.get("inventory_items") or []:
        if isinstance(it, dict) and it.get("prefab") == prefab:
            total += _num_of(it)
    return total


def find_fertilizer_item(snap, prefabs):
    """按优先级找一个还有余量的肥料格。可堆叠肥料忽略 left=0，只看 num。"""
    items = snap.get("inventory_items") if isinstance(snap, dict) else None
    for prefab in prefabs or ():
        best = None
        durable = prefab in DURABILITY_FERTILIZERS
        for it in items or []:
            if not isinstance(it, dict) or it.get("prefab") != prefab:
                continue
            slot = _slot_of(it)
            num = _num_of(it)
            if slot is None or num <= 0:
                continue
            dur = _dur(it)
            if durable and dur is not None and dur <= 0:
                continue
            rank = (dur if durable and dur is not None else -1.0, num, -slot)
            if best is None or rank > best[0]:
                best = (rank, it)
        if best is not None:
            return prefab, best[1]
    return None, None


def find_pond(units):
    best = None
    best_d = None
    for unit in units or []:
        if not isinstance(unit, dict):
            continue
        pref = str(unit.get("prefab") or "")
        if "pond" not in pref.lower():
            continue
        point = farming._xz(unit)
        if point is None:
            continue
        dist = farming._num_val(unit.get("dist"))
        if best is None or (dist is not None and (best_d is None or dist < best_d)):
            best = point
            best_d = dist
    return best


def slot_xy(slot, origin=BAG_ORIGIN, step=BAG_STEP, cols=BAG_COLS):
    got = _slot_of({"slot": slot})
    if got is None:
        return None
    return (
        int(origin[0] + (got % cols) * step[0]),
        int(origin[1] + (got // cols) * step[1]),
    )


def _unit_key(unit):
    if not isinstance(unit, dict):
        return None
    for key in ("id", "unit_id", "uid"):
        if unit.get(key) is not None:
            return (key, unit.get(key))
    point = farming._xz(unit)
    if point is None:
        return None
    return ("xz", round(point[0], 2), round(point[1], 2), farming._prefab(unit))


def _same_unit(a, b):
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    for key in ("id", "unit_id", "uid"):
        if a.get(key) is not None and a.get(key) == b.get(key):
            return True
    pa = farming._xz(a)
    pb = farming._xz(b)
    if pa is None or pb is None:
        return False
    dist = farming._dist_xz(pa, pb)
    return dist is not None and dist <= 0.35


def _accepts_kwarg(fn, name):
    """旧 mock 没有这个关键字就返回 False。签名读不出来交给调用方试一次。"""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return None
    for key, param in params.items():
        if key == name or param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


class FarmRunner(object):
    """一次种田流程。dry_run 只记计划，不点、不走。"""

    def __init__(self, read_fn=None, tap_fn=None, move_skill=None, coords=None,
                 sleep_fn=None, log_fn=None, dry_run=False, max_pits=36,
                 axis="z", primary="dragonfruit", secondary="tomato",
                 verbose=False, settle_s=0.0, row_tol=0.55,
                 formula_per_tile=1, compost_per_tile=1, manure_per_tile=1,
                 interval=45, max_wait=3600, pattern="1to1",
                 stop_before_harvest=False, water_on_stage=False):
        self.read_fn = read_fn
        self.tap_fn = tap_fn
        self.move_skill = move_skill
        self.coords = coords
        self.sleep_fn = sleep_fn
        self.log_fn = log_fn or (lambda text: print(text, flush=True))
        self.dry_run = bool(dry_run)
        try:
            self.max_pits = max(0, int(max_pits))
        except (TypeError, ValueError):
            self.max_pits = farming.TOTAL_FARM_PITS
        self.axis = "x" if str(axis) == "x" else "z"
        self.primary = str(primary or "dragonfruit")
        self.secondary = str(secondary or "tomato")
        self.pattern = farming.normalize_row_pattern(pattern)
        self.verbose = bool(verbose)
        try:
            self.settle_s = float(settle_s or 0.0)
        except (TypeError, ValueError):
            self.settle_s = 0.0
        try:
            self.row_tol = float(row_tol)
        except (TypeError, ValueError):
            self.row_tol = 0.55
        self.formula_per_tile = self._per_tile(formula_per_tile)
        self.compost_per_tile = self._per_tile(compost_per_tile)
        self.manure_per_tile = self._per_tile(manure_per_tile)
        try:
            self.interval = float(interval)
        except (TypeError, ValueError):
            self.interval = 45.0
        if self.interval <= 0:
            self.interval = 45.0
        try:
            self.max_wait = float(max_wait)
        except (TypeError, ValueError):
            self.max_wait = 3600.0
        if self.max_wait < 0:
            self.max_wait = 3600.0
        self.stop_before_harvest = bool(stop_before_harvest)
        self.water_on_stage = bool(water_on_stage)
        self.ui = resolve_ui(coords)
        origin = _xy_of(coords, "bag_origin") if coords is not None else None
        step = _xy_of(coords, "bag_step") if coords is not None else None
        self.bag_origin = origin or BAG_ORIGIN
        self.bag_step = step or BAG_STEP
        self.bag_open = False
        self._pos = None
        self._forbid_interact = False
        self.trace = []

    @staticmethod
    def _per_tile(value):
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 1

    @classmethod
    def from_live(cls, **opts):
        """真机装配。钉死 2400×1080，不读画面、不识图。"""
        os.environ.setdefault("DS_COORDS_NO_PROBE", "1")
        import actions as A
        import move_skill as MS
        coords = A.Coords()
        move = MS.MoveSkill(coords, swipe_fn=A.swipe)
        opts.setdefault("settle_s", 0.45)
        return cls(
            read_fn=_live_read, tap_fn=A.tap, move_skill=move, coords=coords, **opts,
        )

    def run(self, mode):
        name = str(mode or "status")
        fn = {
            "status": self.status,
            "harvest": self.harvest,
            "clear": self.clear,
            "till": self.till,
            "fertilize": self.fertilize,
            "plant": self.plant,
            "water": self.water,
            "tend": self.tend,
            "full": self.full,
            "watch": self.watch,
        }.get(name)
        if fn is None:
            return self._result(False, "BAD_MODE", "未知模式 %s" % name, mode=name)
        return fn()

    def xy(self, name):
        return self.ui.get(name) or FALLBACK_XY.get(name)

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

    def _say(self, text):
        if self.verbose or text:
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
        self._say("[farm] %s %s %s" % (mode or "", code, reason or ""))
        return payload

    def _pause(self, seconds=None):
        if self.dry_run:
            return
        delay = self.settle_s if seconds is None else seconds
        if not delay:
            return
        fn = self.sleep_fn or time.sleep
        try:
            fn(delay)
        except Exception:
            pass

    def tap(self, xy, kind):
        if not xy:
            return {"ok": False, "reason": "no xy"}
        x, y = int(xy[0]), int(xy[1])
        self.trace.append({"op": "tap", "kind": kind, "x": x, "y": y})
        if kind in ("bag_slot", "plant", "equip", "seed", "fertilize") and y >= HOTBAR_Y_MIN:
            self._say("拒绝点快捷栏 (%s,%s)" % (x, y))
            return {"ok": False, "reason": "hotbar"}
        interact = self.xy("interact")
        forbidden = (x, y) in ((1970, 845), tuple(interact) if interact else ())
        if self._forbid_interact and forbidden:
            self._say("池塘边禁止点交互 (%s,%s)" % (x, y))
            return {"ok": False, "reason": "pond_interact"}
        self._v("[farm] tap %s (%s,%s)" % (kind, x, y))
        if self.dry_run:
            return {"ok": True, "dry_run": True}
        if not callable(self.tap_fn):
            return {"ok": False, "reason": "no tap"}
        try:
            self.tap_fn(x, y)
        except TypeError:
            self.tap_fn((x, y))
        self._pause()
        return {"ok": True}

    def _position(self, snap=None):
        snap = snap if isinstance(snap, dict) else self.read(units=False, inventory=False)
        if isinstance(snap, dict):
            pos = snap.get("position")
            if isinstance(pos, (list, tuple)) and len(pos) >= 2:
                self._pos = list(pos)
                return self._pos
        return self._pos

    def _pos_fn(self):
        pos = self._position()
        if isinstance(pos, (list, tuple)) and len(pos) >= 3:
            return [pos[0], pos[1], pos[2]]
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            return [pos[0], 0.0, pos[1]]
        return [0.0, 0.0, 0.0]

    def walk_to(self, x, z, arrive=0.9, fine=False):
        target = [float(x), 0.0, float(z)]
        self.trace.append({
            "op": "walk", "x": float(x), "z": float(z),
            "arrive": float(arrive), "fine": bool(fine),
        })
        self._v("[farm] walk (%.2f, %.2f) arrive=%.2f" % (x, z, arrive))
        if self.dry_run:
            self._pos = target
            return {"ok": True, "dry_run": True, "arrived": True}
        if self.move_skill is None:
            return {"ok": False, "arrived": False, "reason": "no move"}
        if fine:
            walked, used = self._try_fine_walk(target, arrive)
            if used:
                self._position()
                return walked if isinstance(walked, dict) else {"ok": True, "walked": walked}
        import skill_pack
        cur = self._pos_fn()
        walked = skill_pack._walk(
            self.move_skill, cur, target, arrive=arrive, pos_fn=self._pos_fn,
        )
        self._position()
        return walked if isinstance(walked, dict) else {"ok": True, "walked": walked}

    def _try_fine_walk(self, target, arrive):
        """近距离用短步走，避免默认 250ms 一步冲过坑心。mock 不吃这些参数就回退。"""
        fn = getattr(self.move_skill, "walk_to", None)
        if not callable(fn):
            return None, False
        if _accepts_kwarg(fn, "min_step_ms") is False:
            return None, False
        try:
            walked = fn(
                self._pos_fn, target, arrive_dist=arrive, max_steps=12,
                min_step_ms=100, progress_eps=0.15, stuck_eps=0.10, sidestep=False,
            )
        except TypeError:
            return None, False
        return walked, True

    def _dist_to_point(self, point, snap=None):
        pos = farming._xz(self._position(snap))
        if pos is None or point is None:
            return None
        return farming._dist_xz(pos, point)

    def _approach(self, x, z, arrive, limit, fine=False):
        self.walk_to(x, z, arrive=arrive, fine=fine)
        if self.dry_run:
            return True
        dist = self._dist_to_point((x, z))
        return dist is not None and dist <= limit

    def open_bag(self):
        if self.bag_open:
            return {"ok": True, "already": True}
        got = self.tap(self.xy("bag_open"), "bag_open")
        if got.get("ok"):
            self.bag_open = True
        return got

    def close_bag(self):
        if not self.bag_open:
            return {"ok": True, "already": True}
        got = self.tap(self.xy("bag_close"), "bag_close")
        if got.get("ok"):
            self.bag_open = False
        return got

    def _units(self, snap):
        if not isinstance(snap, dict) or snap.get("_read_failed"):
            return None
        rows = snap.get("nearby")
        if rows is None:
            return None
        if not isinstance(rows, list):
            return None
        return [row for row in rows if isinstance(row, dict)]

    def _read_world(self, inventory=False):
        snap = self.read(units=True, inventory=inventory)
        units = self._units(snap)
        if units is None:
            return snap, None
        return snap, units

    def _nearest(self, units, snap):
        pos = farming._xz(snap.get("position") if isinstance(snap, dict) else None)
        if pos is None:
            pos = farming._xz(self._pos)
        best = None
        best_d = None
        for unit in units or []:
            point = farming._xz(unit)
            dist = farming._dist_xz(pos, point) if pos and point else None
            if dist is None:
                dist = farming._num_val(unit.get("dist"))
            if dist is None:
                continue
            if best is None or dist < best_d:
                best = unit
                best_d = dist
        return best

    def status(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="status")
        tiles = farming.find_farm_tiles(units)
        reports = []
        for tile in tiles:
            report = farming.tile_pit_report(units, tile["x"], tile["z"])
            reports.append({
                "x": tile["x"],
                "z": tile["z"],
                "empty": report["empty"],
                "plants": report["plants"],
                "debris": report["debris"],
                "missing": report["missing"],
                "occupied": report["occupied"],
            })
            self._say(
                "[farm] 田 (%.2f, %.2f) 空坑 %d / 植株 %d / 杂物 %d / 缺坑 %d"
                % (tile["x"], tile["z"], report["empty"], report["plants"],
                   report["debris"], report["missing"])
            )
        mature = [u for u in units if farming.is_farm_plant(u) and farming.ACTION_PICK in farming._action_set(u)]
        talks = [u for u in units if farming.needs_tend_talk(u)]
        drops = [u for u in units if farming.is_farm_drop(u)]
        debris = [u for u in units if farming.is_clearable_debris(u)]
        tools = {}
        for prefab in (HOE_PREFAB, "wateringcan", "premiumwateringcan"):
            item = find_bag_item(snap, prefab)
            hand, dur = hand_info(snap)
            tools[prefab] = {
                "in_hand": hand == prefab,
                "hand_dur": dur if hand == prefab else None,
                "bag_slot": item.get("slot") if item else None,
                "bag_dur": _dur(item) if item else None,
                "count": count_prefab(snap, prefab),
            }
        seeds = {
            name: count_prefab(snap, name)
            for name in (
                "dragonfruit_seeds", "tomato_seeds", "seeds",
                "dragonfruit", "tomato",
            )
        }
        self._say(
            "[farm] 田块 %d  成熟 %d  待对话 %d  可清杂 %d  掉落 %d"
            % (len(reports), len(mature), len(talks), len(debris), len(drops))
        )
        self._say("[farm] 种子/果实 %s" % seeds)
        self._say("[farm] 工具 %s" % tools)
        return self._result(
            True, "OK", "农田状态", mode="status",
            tiles=reports, tile_count=len(reports),
            mature=len(mature), tend=len(talks),
            debris=len(debris), drops=len(drops),
            tools=tools, seeds=seeds,
        )

    def _act_near(self, picker, arrive, limit, kind, cap=80,
                  tap_name="interact", confirm_polls=1, after_each=None):
        """走近并点交互/工具键。picker(units) 给出这一轮要处理的实体。

        after_each 在每次点成功后立刻调用。返回 False 或 (..., False) 时中止，
        错误码 DROP_FAILED。收割用它在巨果上背后马上放下，免得背着龟速走。
        """
        done = 0
        skipped = []
        fails = {}
        for _i in range(cap):
            snap, units = self._read_world(inventory=False)
            if units is None:
                return done, skipped, "READ_FAILED"
            pending = [u for u in picker(units) if fails.get(_unit_key(u), 0) < 2]
            if not pending:
                left = [u for u in picker(units)]
                if left:
                    skipped.extend(_unit_key(u) for u in left)
                break
            target = self._nearest(pending, snap)
            if target is None:
                break
            point = farming._xz(target)
            key = _unit_key(target)
            if point is None:
                fails[key] = fails.get(key, 0) + 1
                continue
            self.close_bag()
            if not self._approach(point[0], point[1], arrive, limit):
                fails[key] = fails.get(key, 0) + 1
                continue
            tapped = self.tap(self.xy(tap_name), kind)
            if not tapped.get("ok"):
                fails[key] = fails.get(key, 0) + 1
                continue
            done += 1
            if callable(after_each):
                hooked = after_each()
                failed_hook = hooked is False or (
                    isinstance(hooked, tuple) and len(hooked) >= 1 and not hooked[-1]
                )
                if failed_hook:
                    return done, skipped, "DROP_FAILED"
            if self.dry_run:
                fails[key] = 2
                continue
            polls = max(1, int(confirm_polls or 1))
            still = None
            read_failed = False
            for poll in range(polls):
                snap, units = self._read_world(inventory=False)
                if units is None:
                    read_failed = True
                    break
                still = [u for u in picker(units) if _same_unit(u, target)]
                if not still:
                    break
                if poll < polls - 1:
                    self._pause()
            if read_failed:
                return done, skipped, "READ_FAILED"
            if still:
                fails[key] = fails.get(key, 0) + 1
        return done, skipped, None

    def _drop_carried_giant(self):
        """背上有巨大作物就点重物槽放下。dry-run 只记 trace。返回 (放下数, 是否确认)。"""
        snap = self.read(units=False, inventory=True)
        if not isinstance(snap, dict) or snap.get("_read_failed"):
            return 0, False
        pref = farming.carried_giant_prefab(snap)
        if not pref:
            return 0, True
        self.close_bag()
        self._say("[farm] 放下背上的巨大作物 %s" % pref)
        tapped = self.tap(self.xy("drop_heavy"), "drop_heavy")
        if not tapped.get("ok"):
            return 0, False
        if self.dry_run:
            return 1, True
        for poll in range(CONFIRM_POLLS):
            snap = self.read(units=False, inventory=True)
            if not isinstance(snap, dict) or snap.get("_read_failed"):
                return 0, False
            if not farming.carried_giant_prefab(snap):
                return 1, True
            if poll < CONFIRM_POLLS - 1:
                self._pause()
        return 0, False

    def harvest(self):
        """四段收割：采摘并实时卸巨果、兜底卸重、锤子拆解、再捡果实和种子。"""
        def mature(units):
            return [
                u for u in units
                if farming.is_farm_plant(u)
                and farming.ACTION_PICK in farming._action_set(u)
                and not farming.is_giant_crop(u)
            ]

        def drops(units):
            return [u for u in units if farming.is_farm_drop(u)]

        def giants(units):
            return [u for u in units if farming.is_giant_crop(u)]

        dropped = 0

        def unload():
            nonlocal dropped
            n, ok_drop = self._drop_carried_giant()
            dropped += n
            return n, ok_drop

        def blocked(code, reason, cut, picked, hammered, left_m, left_g, left_d):
            return self._result(
                False, code, reason, mode="harvest",
                harvested=cut, picked=picked, mature_left=left_m, drops_left=left_d,
                dropped_giants=dropped, hammered=hammered, giants_left=left_g,
            )

        # 阶段 1：收割成熟普通/巨大植株。巨果一上背就放下，避免龟速卡住后续采摘。
        cut, skipped, err = self._act_near(
            mature, 1.2, INTERACT_DIST, "harvest", after_each=unload,
        )
        if err == "DROP_FAILED":
            return blocked(
                "DROP_FAILED", "背上的巨大作物没放下",
                cut, 0, 0, None, None, None,
            )
        if err:
            return blocked(err, "收割时内存读失败", cut, 0, 0, None, None, None)
        # 阶段 2：开跑前已经背着巨果时，阶段 1 不会触发卸重，这里再卸一次。
        _n, ok_drop = unload()
        if not ok_drop:
            return blocked(
                "DROP_FAILED", "背上的巨大作物没放下",
                cut, 0, 0, None, None, None,
            )
        snap, units = self._read_world(inventory=False)
        if units is None:
            return blocked("READ_FAILED", "敲锤前内存读失败", cut, 0, 0, None, None, None)
        # 阶段 3：地上有巨大作物就必须锤子拆开。缺锤子或锤子坏了不能假装收完。
        hammered = 0
        hammer_skipped = []
        pending_giants = giants(units)
        if pending_giants:
            equipped = self.ensure_hand("hammer")
            if not equipped.get("ok"):
                return blocked(
                    equipped.get("code") or "need_hammer",
                    equipped.get("reason") or self._tool_reason("hammer")[1],
                    cut, 0, 0, len(mature(units)), len(pending_giants), len(drops(units)),
                )
            hammered, hammer_skipped, err = self._act_near(
                giants, 1.2, DEBRIS_DIST, "hammer_giant",
                tap_name="tool", confirm_polls=CONFIRM_POLLS,
            )
            if err:
                return blocked(
                    err, "敲碎巨大作物时内存读失败",
                    cut, 0, hammered, None, None, None,
                )
        # 阶段 4：普通果实，以及锤碎巨果爆出的果实和种子，全部捡进背包。
        picked, drop_skipped, err = self._act_near(drops, 1.2, INTERACT_DIST, "pickup")
        if err:
            return blocked(err, "捡掉落时内存读失败", cut, picked, hammered, None, None, None)
        _snap, units = self._read_world(inventory=False)
        left_m = len(mature(units or [])) if units is not None else None
        left_g = len(giants(units or [])) if units is not None else None
        left_d = len(drops(units or [])) if units is not None else None
        no_skip = not skipped and not hammer_skipped and not drop_skipped
        cleared = left_m == 0 and left_g == 0 and left_d == 0
        ok = bool(no_skip and cleared)
        reason = "收割 %d，放下巨大 %d，敲碎 %d，捡起 %d" % (cut, dropped, hammered, picked)
        if not ok:
            reason += "，还有没清掉的"
        return self._result(
            ok, "OK" if ok else "BLOCKED", reason, mode="harvest",
            harvested=cut, picked=picked, mature_left=left_m, drops_left=left_d,
            dropped_giants=dropped, hammered=hammered, giants_left=left_g,
        )

    def clear(self):
        def debris(units):
            return [u for u in units if farming.is_clearable_debris(u)]

        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "清杂时内存读失败", mode="clear", cleared=0)
        if not debris(units):
            return self._result(
                True, "OK", "清理杂物 0，剩余 0",
                mode="clear", cleared=0, left=0,
            )
        equipped = self.ensure_hand("shovel")
        if not equipped.get("ok"):
            return self._result(
                False, equipped.get("code") or "need_shovel", equipped.get("reason"),
                mode="clear", cleared=0,
            )
        cleared, skipped, err = self._act_near(
            debris, 1.2, DEBRIS_DIST, "clear",
            tap_name="tool", confirm_polls=CONFIRM_POLLS,
        )
        if err:
            return self._result(False, err, "清杂时内存读失败", mode="clear", cleared=cleared)
        _snap, units = self._read_world(inventory=False)
        left = len(debris(units or [])) if units is not None else None
        ok = left == 0
        return self._result(
            ok, "OK" if ok else "BLOCKED",
            "清理杂物 %d，剩余 %s" % (cleared, left),
            mode="clear", cleared=cleared, left=left,
        )

    def _tool_reason(self, prefab):
        if prefab == HOE_PREFAB:
            return "need_hoe", "背包没有 farm_hoe，或锄头耐久已耗尽，需要先制作"
        if prefab == "shovel":
            return "need_shovel", "背包没有 shovel，或铲子耐久已耗尽，需要先制作"
        if prefab == "hammer":
            return "need_hammer", "背包没有 hammer，或锤子耐久已耗尽，需要先制作或从仓库取出"
        return "need_can", "背包没有可用的 wateringcan，或水壶耐久已耗尽"

    def ensure_hand(self, prefab, allow_empty=False):
        """手上不是目标就开背包，按内存 slot 点格子再点装备。不点快捷栏。

        allow_empty 只给水壶续水：0% 是没水，不是坏了，仍要装备着去池塘。
        """
        code, reason = self._tool_reason(prefab)
        allow_empty = bool(allow_empty)

        def usable(dur):
            return allow_empty or dur is None or dur > 0

        snap = self.read(units=False, inventory=True)
        hand, dur = hand_info(snap)
        if hand == prefab and usable(dur):
            return self._result(True, "OK", "已装备 %s" % prefab, mode="equip", prefab=prefab)
        item = find_bag_item(snap, prefab)
        if item is None:
            # 家园不先开背包时 inventory_items 可能未水合，开包后必须重读一次。
            self.open_bag()
            snap = self.read(units=False, inventory=True)
            item = find_bag_item(snap, prefab)
            hand, dur = hand_info(snap)
            if hand == prefab and usable(dur):
                if self.bag_open:
                    self.close_bag()
                return self._result(True, "OK", "已装备 %s" % prefab, mode="equip", prefab=prefab)
        item_dur = _dur(item) if item else None
        if item is None or not usable(item_dur):
            if self.bag_open:
                self.close_bag()
            self._say(reason)
            return self._result(False, code, reason, mode="equip", prefab=prefab)
        self.open_bag()
        snap = self.read(units=False, inventory=True)
        item = find_bag_item(snap, prefab) or item
        cell = slot_xy(item.get("slot"), self.bag_origin, self.bag_step)
        if cell is None:
            self.close_bag()
            return self._result(False, code, "有 %s 但格子无效，拒绝盲点" % prefab,
                                mode="equip", prefab=prefab)
        tapped = self.tap(cell, "bag_slot")
        if not tapped.get("ok"):
            self.close_bag()
            return self._result(False, "HOTBAR_REFUSED", "拒绝在快捷栏点 %s" % prefab,
                                mode="equip", prefab=prefab)
        self.tap(self.xy("equip"), "equip")
        self.close_bag()
        if self.dry_run:
            return self._result(True, "OK", "dry-run 装备 %s" % prefab, mode="equip", prefab=prefab)
        snap = self.read(units=False, inventory=True)
        hand, dur = hand_info(snap)
        if hand != prefab:
            return self._result(
                False, "EQUIP_UNVERIFIED",
                "点了背包但手上不是 %s（当前 %s）" % (prefab, hand),
                mode="equip", prefab=prefab,
            )
        if not usable(dur):
            self._say(reason)
            return self._result(False, code, reason, mode="equip", prefab=prefab)
        return self._result(True, "OK", "已核验装备 %s" % prefab, mode="equip", prefab=prefab)

    def _needs_till(self, units):
        tiles = farming.find_farm_tiles(units)
        short = []
        occupied = 0
        for tile in tiles:
            report = farming.tile_pit_report(units, tile["x"], tile["z"])
            occupied += report["occupied"]
            if report["occupied"] < farming.PITS_PER_TILE and report["missing_points"]:
                short.append((tile, report))
        return tiles, short, occupied

    def till(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "刨坑前没读到田", mode="till")
        tiles, short, occupied = self._needs_till(units)
        if not tiles:
            return self._result(False, "NO_TILE", "内存里没有耕地中心", mode="till")
        if not short or occupied >= self.max_pits:
            return self._result(
                True, "OK", "不需要刨坑（已有 %d，田块 %d）" % (occupied, len(tiles)),
                mode="till", tiles=len(tiles), occupied=occupied, tilled=0,
            )
        equipped = self.ensure_hand(HOE_PREFAB)
        if not equipped.get("ok"):
            return self._result(
                False, equipped.get("code") or "need_hoe", equipped.get("reason"),
                mode="till", tilled=0,
            )
        tilled = 0
        stalled = []
        for tile, _report in short:
            if occupied + tilled >= self.max_pits:
                break
            stall = 0
            attempts = 0
            while stall < TILL_STALL_LIMIT and attempts < farming.PITS_PER_TILE + 2:
                snap, units = self._read_world(inventory=True)
                if units is None:
                    return self._result(False, "READ_FAILED", "刨坑途中内存读失败",
                                        mode="till", tilled=tilled)
                hand, dur = hand_info(snap)
                if hand != HOE_PREFAB or (dur is not None and dur <= 0):
                    reason = self._tool_reason(HOE_PREFAB)[1]
                    self._say(reason)
                    return self._result(False, "need_hoe", reason, mode="till", tilled=tilled)
                report = farming.tile_pit_report(units, tile["x"], tile["z"])
                if report["occupied"] >= farming.PITS_PER_TILE or not report["missing_points"]:
                    break
                if occupied + tilled >= self.max_pits:
                    break
                point = report["missing_points"][0]
                before = report["empty"]
                self.close_bag()
                if not self._approach(point[0], point[1], 0.7, 1.2):
                    stall += 1
                    attempts += 1
                    continue
                self.tap(self.xy("tool"), "tool")
                attempts += 1
                if self.dry_run:
                    stall += 1
                    continue
                after = before
                read_failed = False
                for poll in range(CONFIRM_POLLS):
                    snap, units = self._read_world(inventory=False)
                    if units is None:
                        read_failed = True
                        break
                    after = farming.tile_pit_report(units, tile["x"], tile["z"])["empty"]
                    if after > before:
                        break
                    if poll < CONFIRM_POLLS - 1:
                        self._pause()
                if read_failed:
                    return self._result(False, "READ_FAILED", "刨坑后没读到土坑",
                                        mode="till", tilled=tilled)
                if after > before:
                    tilled += after - before
                    stall = 0
                else:
                    stall += 1
            snap, units = self._read_world(inventory=False)
            if units is None:
                break
            report = farming.tile_pit_report(units, tile["x"], tile["z"])
            if report["occupied"] < farming.PITS_PER_TILE:
                stalled.append((round(tile["x"], 2), round(tile["z"], 2), report["occupied"]))
        ok = not stalled
        return self._result(
            ok, "OK" if ok else "TILL_STALLED",
            "刨坑 %d，未满田 %s" % (tilled, stalled or "无"),
            mode="till", tilled=tilled, stalled=stalled, tiles=len(tiles),
        )

    def _plant_confirmed(self, pit, crop, snap):
        if not isinstance(snap, dict):
            return False
        rows = [row for row in (snap.get("nearby") or []) if isinstance(row, dict)]
        point = farming._xz(pit)
        still = next((row for row in rows if _same_unit(pit, row)), None)
        pit_gone = still is None or not farming.is_plantable_pit(still)
        if point is None:
            return pit_gone
        wrong = False
        matched = False
        for row in rows:
            if not farming.is_farm_plant(row):
                continue
            other = farming._xz(row)
            dist = farming._dist_xz(point, other) if other else None
            if dist is None or dist > PLANT_CONFIRM_DIST:
                continue
            if farming.crop_name_of(row) != crop:
                wrong = True
            else:
                matched = True
        if wrong:
            return False
        if matched:
            return True
        return pit_gone

    def _plants_within(self, point, units, limit):
        found = []
        if point is None:
            return found
        for row in units or []:
            if not farming.is_farm_plant(row):
                continue
            other = farming._xz(row)
            dist = farming._dist_xz(point, other) if other else None
            if dist is not None and dist <= limit:
                found.append(row)
        return found

    def _pit_has_wrong_crop(self, pit, crop):
        snap, units = self._read_world(inventory=False)
        if units is None:
            return False
        near = self._plants_within(farming._xz(pit), units, PLANT_CONFIRM_DIST)
        return any(farming.crop_name_of(row) != crop for row in near)

    def _is_target_pit_strictly_nearest(self, point, units, snap):
        """人必须更靠近目标坑，而不是邻排还空着的坑。dry_run 只记计划。"""
        if self.dry_run:
            return True
        if point is None or units is None:
            return False
        pos = farming._xz(self._position(snap))
        if pos is None:
            return False
        d_target = farming._dist_xz(pos, point)
        if d_target is None or d_target > PLANT_LIMIT:
            return False
        d_other = None
        for row in units:
            if not farming.is_plantable_pit(row):
                continue
            other = farming._xz(row)
            if other is None:
                continue
            gap = farming._dist_xz(point, other)
            if gap is None or gap <= 0.35:
                continue
            dist = farming._dist_xz(pos, other)
            if dist is None:
                continue
            if d_other is None or dist < d_other:
                d_other = dist
        if d_other is None:
            return True
        return (d_target + PLANT_NEAREST_MARGIN) < d_other

    def _stand_on_pit(self, point):
        arrived = self._approach(point[0], point[1], PLANT_ARRIVE, PLANT_LIMIT, fine=True)
        snap, units = self._read_world(inventory=False)
        nearest = self._is_target_pit_strictly_nearest(point, units, snap)
        return bool(arrived) and bool(nearest)

    def _poll_plant(self, pit, crop):
        """点栽种后按动画轮询内存，最多 CONFIRM_POLLS 次；一旦确认立刻返回。"""
        snap = None
        for attempt in range(CONFIRM_POLLS):
            snap, _units = self._read_world(inventory=False)
            if isinstance(snap, dict) and self._plant_confirmed(pit, crop, snap):
                return True, "planted"
            if attempt < CONFIRM_POLLS - 1:
                self._pause()
        if isinstance(snap, dict) and snap.get("_read_failed"):
            return False, "READ_FAILED"
        return False, "unconfirmed"

    def _plant_one(self, step):
        pit = step["pit"]
        crop = step["crop"]
        seed = step["seed_prefab"]
        point = farming._xz(pit)
        if point is None:
            return False, "坑没有坐标"
        _snap, units = self._read_world(inventory=False)
        if units is not None:
            near = self._plants_within(point, units, PLANT_CONFIRM_DIST)
            if any(farming.crop_name_of(row) != crop for row in near):
                return False, "wrong_crop_in_pit"
            if any(farming.crop_name_of(row) == crop for row in near):
                return True, "already_planted"
        if not self._stand_on_pit(point):
            if not self._stand_on_pit(point):
                return False, "not_centered_on_pit"
        self.open_bag()
        snap = self.read(units=False, inventory=True)
        item = find_bag_item(snap, seed)
        # 刚开包时明细偶发还没水合，空读会把整类种子判没并跳过后面所有坑。
        if (item is None or count_prefab(snap, seed) <= 0) and not self.dry_run:
            self._pause()
            snap = self.read(units=False, inventory=True)
            item = find_bag_item(snap, seed)
        if item is None or count_prefab(snap, seed) <= 0:
            self.close_bag()
            return False, "need_seeds"
        before_seeds = count_prefab(snap, seed)
        cell = slot_xy(item.get("slot"), self.bag_origin, self.bag_step)
        if cell is None:
            self.close_bag()
            return False, "种子没有格子"
        tapped = self.tap(cell, "bag_slot")
        if not tapped.get("ok"):
            self.close_bag()
            return False, "hotbar"
        self.tap(self.xy("plant"), "plant")
        # 栽种和施肥一样会自动收包。再点 bag_close 会打到右上角小地图。
        self.bag_open = False
        if self.dry_run:
            return True, "dry-run"
        confirmed, why = self._poll_plant(pit, crop)
        if confirmed:
            return True, why
        if why == "READ_FAILED":
            return False, "READ_FAILED"
        # 点过一次后种子已经少了，就别再点。动画没落地不等于没种上，重试会把 18+18 点成 19+17。
        self.open_bag()
        snap = self.read(units=False, inventory=True)
        if count_prefab(snap, seed) < before_seeds:
            self.close_bag()
            confirmed, why = self._poll_plant(pit, crop)
            if confirmed:
                return True, why
            if why == "READ_FAILED":
                return False, "READ_FAILED"
            if self._pit_has_wrong_crop(pit, crop):
                return False, "wrong_crop_in_pit"
            return True, "seed_spent"
        item = find_bag_item(snap, seed)
        if item is None:
            self.close_bag()
            return False, "need_seeds"
        cell = slot_xy(item.get("slot"), self.bag_origin, self.bag_step)
        if cell is None:
            self.close_bag()
            return False, "种子没有格子"
        self.tap(cell, "bag_slot")
        self.tap(self.xy("plant"), "plant")
        self.bag_open = False
        confirmed, why = self._poll_plant(pit, crop)
        if confirmed:
            return True, why
        if why == "READ_FAILED":
            return False, "READ_FAILED"
        if self._pit_has_wrong_crop(pit, crop):
            return False, "wrong_crop_in_pit"
        return False, "未确认植株"

    def plant(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "播种前没读到土坑", mode="plant")
        pits = [u for u in units if farming.is_plantable_pit(u)]
        plan = farming.assign_row_pattern(
            pits, pattern=self.pattern, primary=self.primary, secondary=self.secondary,
            axis=self.axis, row_tol=self.row_tol,
        )
        plan = plan[:self.max_pits]
        if not plan:
            return self._result(True, "OK", "没有可种的空土坑", mode="plant", planted=0, planned=0)
        planted = 0
        failed = []
        by_crop = {}
        skip_seeds = set()
        # 按排蛇形走完。先把所有主作物排种完再跨田回头，容易被邻排空坑吸走。
        for step in plan:
            if step["seed_prefab"] in skip_seeds:
                failed.append({
                    "crop": step["crop"], "seed": step["seed_prefab"], "reason": "need_seeds",
                })
                continue
            ok, why = self._plant_one(step)
            if ok:
                planted += 1
                by_crop[step["crop"]] = by_crop.get(step["crop"], 0) + 1
            else:
                failed.append({"crop": step["crop"], "seed": step["seed_prefab"], "reason": why})
                if why == "need_seeds":
                    skip_seeds.add(step["seed_prefab"])
        need_seeds = any(row["reason"] == "need_seeds" for row in failed)
        ok = not failed
        code = "OK" if ok else ("need_seeds" if need_seeds and planted == 0 else "PARTIAL")
        if need_seeds and not ok:
            code = "need_seeds"
        reason = "种下 %d / %d" % (planted, len(plan))
        if need_seeds:
            reason += "，种子不够"
        elif failed:
            reason += "，有坑未确认"
        row_audit = None
        if not self.dry_run:
            snap, units = self._read_world(inventory=False)
            if units is None:
                row_audit = {
                    "ok": False,
                    "rows": [],
                    "total_expected": len(plan),
                    "total_matched": 0,
                    "wrong": [],
                    "missing": [],
                }
            else:
                row_audit = farming.verify_planted_rows(
                    units, plan, axis=self.axis, row_tol=self.row_tol,
                    match_dist=PLANT_CONFIRM_DIST,
                )
            for row in row_audit.get("rows") or []:
                self._say("[farm] row %s (%s): %s/%s %s" % (
                    row.get("row"), row.get("expected_crop"),
                    row.get("matched"), row.get("expected_count"),
                    "ok" if row.get("ok") else "mismatch",
                ))
            if not row_audit.get("ok") and code != "need_seeds":
                ok = False
                code = "ROW_MISMATCH"
                reason += "，排没对齐"
        details = {
            "planted": planted,
            "planned": len(plan),
            "failed": failed,
            "by_crop": by_crop,
        }
        if row_audit is not None:
            details["row_audit"] = row_audit
        return self._result(
            ok, code, reason, mode="plant",
            **details,
        )

    def _fertilizer_decreased(self, snap, prefab, before_count, before_dur):
        if not isinstance(snap, dict) or snap.get("_read_failed"):
            return False
        if count_prefab(snap, prefab) < before_count:
            return True
        if before_dur is None:
            return False
        best = None
        for it in snap.get("inventory_items") or []:
            if not isinstance(it, dict) or it.get("prefab") != prefab:
                continue
            if _slot_of(it) is None or _num_of(it) <= 0:
                continue
            dur = _dur(it)
            if dur is not None and (best is None or dur > best):
                best = dur
        return best is not None and best < before_dur

    def _fertilize_once(self, prefabs):
        self.open_bag()
        snap = self.read(units=False, inventory=True)
        prefab, item = find_fertilizer_item(snap, prefabs)
        if item is None:
            self.close_bag()
            return False, "missing"
        cell = slot_xy(item.get("slot"), self.bag_origin, self.bag_step)
        if cell is None:
            self.close_bag()
            return False, "no_slot"
        before_count = count_prefab(snap, prefab)
        before_dur = _dur(item)
        tapped = self.tap(cell, "bag_slot")
        if not tapped.get("ok"):
            self.close_bag()
            return False, tapped.get("reason") or "tap"
        # 便便桶单格，施肥在 (2005, 85)。催长剂/堆肥第一颗是拆分或吃，施肥仍在 (2005, 185)。
        fert_name = "fertilize_bucket" if prefab == "fertilizer" else "fertilize"
        self.tap(self.xy(fert_name), "fertilize")
        # 施肥后游戏自动收起背包；再点 bag_close 会误点小地图，只清状态不再点击。
        self.bag_open = False
        if self.dry_run:
            return True, "dry-run"
        for attempt in range(CONFIRM_POLLS):
            snap = self.read(units=False, inventory=True)
            if self._fertilizer_decreased(snap, prefab, before_count, before_dur):
                return True, "fertilized"
            if attempt < CONFIRM_POLLS - 1:
                self._pause()
        return False, "unconfirmed"

    def fertilize(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "施肥前没读到田", mode="fertilize")
        tiles = farming.find_farm_tiles(units)
        if not tiles:
            return self._result(False, "NO_TILE", "内存里没有耕地中心", mode="fertilize")
        needs = {
            "formula": self.formula_per_tile,
            "compost": self.compost_per_tile,
            "manure": self.manure_per_tile,
        }
        applied = {"formula": 0, "compost": 0, "manure": 0}
        missing = []
        missing_keys = []
        skip = set()
        for tile in tiles:
            self.close_bag()
            self.walk_to(tile["x"], tile["z"], arrive=0.8)
            for key, prefabs, label, _cn in FERTILIZER_GROUPS:
                times = needs.get(key, 0)
                if times <= 0 or key in skip:
                    continue
                for _i in range(times):
                    ok, why = self._fertilize_once(prefabs)
                    if ok:
                        applied[key] += 1
                        continue
                    if why == "missing":
                        skip.add(key)
                        missing_keys.append(key)
                        missing.append(label)
                        self._say(label)
                    else:
                        self._say("施肥 %s 未确认：%s" % (key, why))
                    break
        required = {
            key: needs.get(key, 0) * len(tiles) if needs.get(key, 0) > 0 else 0
            for key in ("formula", "compost", "manure")
        }
        short = any(applied[key] < required[key] for key in required)
        ok = not missing and not short
        code = "OK" if ok else ("need_fertilizer" if missing else "PARTIAL")
        reason = "施肥 催长剂 %d / 堆肥 %d / 便便 %d" % (
            applied["formula"], applied["compost"], applied["manure"],
        )
        if missing:
            reason += "，" + "、".join(missing)
        elif short:
            reason += "，有施肥未确认"
        return self._result(
            ok, code, reason, mode="fertilize",
            applied=applied, tiles=len(tiles), missing=missing,
            missing_keys=missing_keys, required=required,
        )

    def _pick_can(self, snap):
        """有水的壶优先。0% 只是空壶，仍可拿去池塘灌，不算损毁。"""
        hand, dur = hand_info(snap)
        if hand in CAN_PREFABS and (dur is None or dur > 0):
            return hand
        empty = hand if hand in CAN_PREFABS else None
        for prefab in CAN_PREFABS:
            item = find_bag_item(snap, prefab)
            if item is None:
                continue
            item_dur = _dur(item)
            if item_dur is None or item_dur > 0:
                return prefab
            if empty is None:
                empty = prefab
        return empty

    def water(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "浇水前没读到田", mode="water")
        prefab = self._pick_can(snap)
        if not prefab:
            self.open_bag()
            snap = self.read(units=False, inventory=True)
            prefab = self._pick_can(snap)
        if not prefab:
            self.close_bag()
            reason = "背包没有可用的 wateringcan，或水壶耐久已耗尽"
            self._say(reason)
            return self._result(False, "need_can", reason, mode="water")
        equipped = self.ensure_hand(prefab, allow_empty=True)
        if not equipped.get("ok"):
            return self._result(
                False, equipped.get("code") or "need_can", equipped.get("reason"),
                mode="water",
            )
        snap = self.read(units=False, inventory=True)
        _hand, dur = hand_info(snap)
        refilled = False
        # dur == 0 也要去池塘。空壶不是坏壶，工具键 (1904, 660) 会灌满。
        if dur is not None and dur <= WATER_REFILL_AT:
            snap, units = self._read_world(inventory=False)
            pond = find_pond(units) or POND_FALLBACK
            self.close_bag()
            self._approach(pond[0], pond[1], 1.2, 2.5)
            self._forbid_interact = True
            try:
                self.tap(self.xy("tool"), "tool")
                self._pause(self.settle_s)
                snap = self.read(units=False, inventory=True)
                _hand, dur = hand_info(snap)
                if not self.dry_run and dur is not None and dur <= WATER_REFILL_AT:
                    self.tap(self.xy("tool"), "tool")
            finally:
                self._forbid_interact = False
            refilled = True
        snap, units = self._read_world(inventory=False)
        if units is None:
            return self._result(False, "READ_FAILED", "续水后没读到田", mode="water", refilled=refilled)
        tiles = farming.find_farm_tiles(units)
        watered = 0
        for tile in tiles:
            self.close_bag()
            self._approach(tile["x"], tile["z"], 1.0, 1.6)
            self.tap(self.xy("tool"), "tool")
            watered += 1
        return self._result(
            True, "OK", "浇水 %d 块田%s" % (watered, "，池塘续过水" if refilled else ""),
            mode="water", watered=watered, refilled=refilled, can=prefab,
        )

    def tend(self):
        self.close_bag()

        def talks(units):
            return [u for u in units if farming.needs_tend_talk(u)]

        tended, skipped, err = self._act_near(talks, 1.2, INTERACT_DIST, "tend")
        if err:
            return self._result(False, err, "照料时内存读失败", mode="tend", tended=tended)
        _snap, units = self._read_world(inventory=False)
        left = len(talks(units or [])) if units is not None else None
        ok = left == 0
        return self._result(
            ok, "OK" if ok else "BLOCKED",
            "对话照料 %d，剩余 %s" % (tended, left),
            mode="tend", tended=tended, left=left,
        )

    def watch(self):
        """守望成熟。有 273 立刻照料；全部成熟或成熟 >= 30 立刻收割。

        water_on_stage 时，一轮待对话 >= 6（阶段切换）照料后再浇一次。
        stop_before_harvest 时成熟只回报 MATURE_READY，不收割。
        巨型作物算进成熟数。dry_run 只读一轮就返回，不睡满 max_wait。
        """
        elapsed = 0.0
        rounds = 0
        tended = 0
        interval = self.interval
        max_wait = self.max_wait
        while rounds < 10000:
            rounds += 1
            snap, units = self._read_world(inventory=False)
            if units is None:
                return self._result(
                    False, "READ_FAILED", "守望时内存读失败", mode="watch",
                    elapsed=elapsed, rounds=rounds, tended=tended,
                )
            plants = [u for u in units if farming.is_farm_plant(u)]
            talks = [u for u in plants if farming.needs_tend_talk(u)]
            mature = [u for u in plants if farming.is_mature_crop(u)]
            giant = [u for u in plants if farming.is_giant_crop(u)]
            ready_count = len(mature) + len(giant)
            self._v(
                "[farm] watch plants=%d tend=%d mature=%d giant=%d elapsed=%.0f"
                % (len(plants), len(talks), len(mature), len(giant), elapsed)
            )
            if talks:
                got = self.tend()
                tended += int((got.get("details") or {}).get("tended") or 0)
                if got.get("code") == "READ_FAILED":
                    return self._result(
                        False, "READ_FAILED", got.get("reason"), mode="watch",
                        elapsed=elapsed, tended=tended, rounds=rounds,
                    )
                # 用照料前的对话数判断阶段切换，清完再浇就来不及。
                if self.water_on_stage and len(talks) >= 6:
                    self.water()
                if self.dry_run:
                    return self._result(
                        True, "WATCHING",
                        "dry-run 单次守望，待对话 %d" % len(talks),
                        mode="watch", tend=len(talks), mature=len(mature),
                        plants=len(plants), tended=tended, elapsed=elapsed,
                    )
                left = (got.get("details") or {}).get("left")
                if left:
                    self._pause(interval)
                    elapsed += interval
                    if elapsed >= max_wait:
                        return self._result(
                            False, "TIMEOUT",
                            "守望超时，对话还没清完",
                            mode="watch", tend=len(talks), mature=len(mature),
                            plants=len(plants), tended=tended, elapsed=elapsed,
                        )
                continue
            ready = ready_count > 0 and (
                ready_count >= len(plants) or ready_count >= 30
            )
            if ready:
                if self.stop_before_harvest:
                    return self._result(
                        True, "MATURE_READY",
                        "守望成熟待收，成熟 %d + 巨型 %d / 植株 %d" % (
                            len(mature), len(giant), len(plants),
                        ),
                        mode="watch",
                        mature=len(mature), giant=len(giant), plants=len(plants),
                        tended=tended, elapsed=elapsed, rounds=rounds,
                    )
                got = self.harvest()
                ok = True if self.dry_run else bool(got.get("ok"))
                return self._result(
                    ok, "HARVESTED",
                    "守望收割，成熟 %d + 巨型 %d / 植株 %d" % (
                        len(mature), len(giant), len(plants),
                    ),
                    mode="watch", mature=len(mature), giant=len(giant),
                    plants=len(plants),
                    tended=tended, elapsed=elapsed, rounds=rounds,
                    harvested=(got.get("details") or {}).get("harvested"),
                    picked=(got.get("details") or {}).get("picked"),
                    harvest=got,
                )
            if self.dry_run:
                return self._result(
                    True, "WATCHING",
                    "dry-run 单次守望，成熟 %d / 植株 %d" % (len(mature), len(plants)),
                    mode="watch", mature=len(mature), plants=len(plants),
                    tend=0, tended=tended, elapsed=elapsed,
                )
            if elapsed >= max_wait:
                return self._result(
                    False, "TIMEOUT",
                    "守望超时，成熟 %d / 植株 %d" % (len(mature), len(plants)),
                    mode="watch", mature=len(mature), plants=len(plants),
                    tended=tended, elapsed=elapsed, rounds=rounds,
                )
            self._pause(interval)
            elapsed += interval
        return self._result(
            False, "TIMEOUT", "守望轮次用尽", mode="watch",
            elapsed=elapsed, tended=tended, rounds=rounds,
        )

    def full(self):
        stages = {}
        for name in ("harvest", "clear", "till", "fertilize", "plant", "water", "tend"):
            stages[name] = getattr(self, name)()
        ok = all(row.get("ok") for row in stages.values())
        brief = "，".join(
            "%s:%s" % (name, stages[name].get("code")) for name in stages
        )
        return self._result(
            ok, "OK" if ok else "PARTIAL",
            "全流程 %s" % brief, mode="full", stages=stages,
        )


def _live_read(units=True, inventory=False):
    import gamestate_fast as GS
    got = GS.read_states(
        allow_discover=False, units=bool(units), inventory=bool(inventory),
    )
    if not isinstance(got, dict):
        return {"_read_failed": True, "nearby": None, "inventory": None}
    return got


def build_parser():
    parser = argparse.ArgumentParser(
        description="家园种田纯内存自动化（不截图、不识图）",
    )
    parser.add_argument(
        "--mode", choices=MODES, default="status",
        help="status/harvest/clear/till/fertilize/plant/water/tend/full/watch",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不点不走")
    parser.add_argument("--max-pits", type=int, default=farming.TOTAL_FARM_PITS)
    parser.add_argument("--axis", choices=("z", "x"), default="z", help="分排用的轴")
    parser.add_argument("--primary", default="dragonfruit")
    parser.add_argument("--secondary", default="tomato")
    parser.add_argument(
        "--pattern", choices=farming.ROW_PATTERNS, default="1to1",
        help="1to1 交替 18+18；2to1 永动机 24 番茄 + 12 火龙果",
    )
    parser.add_argument(
        "--formula-per-tile", type=int, default=1,
        help="每块田施催长剂的次数，0 表示跳过该肥",
    )
    parser.add_argument(
        "--compost-per-tile", type=int, default=1,
        help="每块田施堆肥的次数，0 表示跳过该肥",
    )
    parser.add_argument(
        "--manure-per-tile", type=int, default=1,
        help="每块田施便便/便便桶的次数，0 表示跳过该肥",
    )
    parser.add_argument(
        "--interval", type=float, default=45,
        help="watch 模式轮询间隔秒，默认 45",
    )
    parser.add_argument(
        "--max-wait", type=float, default=3600,
        help="watch 模式最长等待秒，默认 3600",
    )
    parser.add_argument(
        "--stop-before-harvest", action="store_true",
        help="watch 成熟后停手，不收割，方便先拍全熟成果",
    )
    parser.add_argument(
        "--water-on-stage", action="store_true",
        help="watch 一轮待对话 >= 6（阶段切换）时，照料后再浇一次水",
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    runner = FarmRunner.from_live(
        dry_run=args.dry_run,
        max_pits=args.max_pits,
        axis=args.axis,
        primary=args.primary,
        secondary=args.secondary,
        pattern=args.pattern,
        verbose=args.verbose,
        formula_per_tile=args.formula_per_tile,
        compost_per_tile=args.compost_per_tile,
        manure_per_tile=args.manure_per_tile,
        interval=args.interval,
        max_wait=args.max_wait,
        stop_before_harvest=args.stop_before_harvest,
        water_on_stage=args.water_on_stage,
    )
    result = runner.run(args.mode)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
