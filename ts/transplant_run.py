#!/usr/bin/env python3
"""沙盒挖移植体、家园整齐矩阵栽种、枯萎草浆果施肥。纯内存，不截图、不识图。

挖苗：走到目标旁点工具键 (1904, 660)，内存确认植株消失后用 (1955, 828) 捡掉落。
真机铲掉 grass1 后地上仍叫 grass1 且带拾取码 9，进包才变成 dug_grass。
栽种：开背包按真实 slot 点格子，放置 (2005, 150)，居中绿勾 (1272, 745)。不走快捷栏。
预览红叉/绿勾走 preview_ui_xy。点红叉退出后背包会自己弹出，再 close_bag()。
便便桶施肥走 (2005, 65)（150 是拆分、250 是丢弃），便便走 (2005, 185)。
"""
import argparse
import os

import farming
import farm_run


MODES = ("status", "dig", "plant_grid", "fertilize_transplants")
PICKUP_XY = (1955, 828)
PLACE_XY = (2005, 150)
CONFIRM_XY = (1272, 745)
# 居中红叉实测默认。正中投影是 (1128, 745)，差 2px，在 8px 精度内。
# 有角色/格子坐标时走 preview_ui_xy，没有坐标才退回这一颗。
CANCEL_XY = (1130, 745)
# 便便桶菜单「施肥」中心。同菜单 150 是拆分，250 是丢弃。便便/鸟粪仍走 (2005, 185)。
FERTILIZE_BUCKET_XY = (2005, 65)
# 真机官方自动网格间距。草/树苗 1.0，浆果丛 2.0。矩阵间距仍由调用方 spacing 决定。
TRANSPLANT_GRID_STEP = {"grass": 1.0, "sapling": 1.0, "berrybush": 2.0}
DEFAULT_ORIGIN = (-24.0, -4.0)
DIG_ARRIVE = 1.1
PLANT_ARRIVE = 0.35
FERT_ARRIVE = 1.1
OCCUPY_RADIUS = 0.7
DIG_LIMIT = 1.6
PLANT_LIMIT = 0.55
DROP_RADIUS = 2.5
# 与脊髓红线一致：残血不硬挖。
DIG_HP_RED = 60.0
MANURE_PREFABS = ("fertilizer", "poop", "guano")
DROP_PREFABS = frozenset({
    "dug_grass", "dug_sapling",
    "dug_berrybush", "dug_berrybush2", "dug_berrybush_juicy",
    "cutgrass", "twigs", "berries", "berries_juicy",
})


def is_ground_drop(prefab):
    """铲苗后地上待捡的移植体或副产物。调用方还要看 actions 含 9。

    真机掉落进包前仍叫 grass1 / sapling1 / berrybush*。草壁虎、断草不算。
    """
    pref = str(prefab or "")
    if not pref:
        return False
    if pref in DROP_PREFABS or farming.transplant_dug_kind(pref):
        return True
    return farming.transplant_source_kind(pref) is not None
ZONE_KINDS = {
    "sapling": ("dug_sapling",),
    "grass": ("dug_grass",),
    "berrybush": ("dug_berrybush",),
    "all": farming.TRANSPLANT_KINDS,
}
_OBSTACLE_EXACT = frozenset({
    "evergreen", "deciduoustree", "twiggytree", "marsh_tree", "livingtree",
    "pond", "pond_mos", "pond_cave",
    "pighouse", "rabbithouse", "homesign", "firepit", "researchlab", "cookpot",
})


def parse_origin(value, default=DEFAULT_ORIGIN):
    if value is None or value == "":
        return default
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            x = float(value[0])
            z = float(value[2] if len(value) > 2 else value[1])
        except (TypeError, ValueError):
            return default
        return (x, z)
    parts = str(value).replace(" ", "").split(",")
    if len(parts) != 2:
        return default
    try:
        return (float(parts[0]), float(parts[1]))
    except ValueError:
        return default


def parse_xy(value, default):
    if value is None or value == "":
        return default
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return (int(float(value[0])), int(float(value[1])))
        except (TypeError, ValueError):
            return default
    parts = str(value).replace(" ", "").split(",")
    if len(parts) != 2:
        return default
    try:
        return (int(float(parts[0])), int(float(parts[1])))
    except ValueError:
        return default


def preview_ui_xy(pos, cell):
    """0° 视角下，栽种预览格子相对角色的红叉/绿勾。8px 精度。

    sx = 1200 + 72 * (px - cx)
    sy = 540 - 65 * (pz - cz)
    btn_y = clamp(round(sy + 205), 120, 985)
    红叉在 sx-72，绿勾在 sx+72，x 钳在 [80, 2320]。
    pos/cell 可以是 (x, z)、(x, y, z) 或带 x/z 的字典。解不开返回 None。
    """
    origin = farming._xz(pos)
    point = farming._xz(cell)
    if origin is None or point is None:
        return None
    cx, cz = origin
    px, pz = point
    sx = 1200.0 + 72.0 * (px - cx)
    sy = 540.0 - 65.0 * (pz - cz)
    btn_y = min(985, max(120, int(round(sy + 205))))
    x_xy = (max(80, min(2320, int(round(sx - 72)))), btn_y)
    ok_xy = (max(80, min(2320, int(round(sx + 72)))), btn_y)
    return (x_xy, ok_xy)


def _count_map(mapping, kind):
    total = 0
    if not isinstance(mapping, dict):
        return 0
    for pref, num in mapping.items():
        if farming.transplant_dug_kind(pref) != kind:
            continue
        got = farming._int_val(num, 0) or 0
        if got > 0:
            total += got
    return total


def _count_items(items, kind):
    total = 0
    for it in items or []:
        if not isinstance(it, dict):
            continue
        if farming.transplant_dug_kind(it.get("prefab")) != kind:
            continue
        total += farm_run._num_of(it)
    return total


def _kind_count(mapping, items, kind):
    """字典里已经有该类变体时信字典，避免和明细加两次。"""
    item_n = _count_items(items, kind)
    if isinstance(mapping, dict) and any(
        farming.transplant_dug_kind(key) == kind for key in mapping
    ):
        return _count_map(mapping, kind)
    if item_n:
        return item_n
    if isinstance(mapping, dict):
        return _count_map(mapping, kind)
    return 0


def bag_kind_count(snap, kind):
    if not isinstance(snap, dict):
        return 0
    return _kind_count(snap.get("inventory"), snap.get("inventory_items"), kind)


def warehouse_kind_count(snap, kind):
    if not isinstance(snap, dict):
        return 0
    return _kind_count(snap.get("warehouse"), snap.get("warehouse_items"), kind)


def stock_count(snap, prefab):
    bag = farm_run.count_prefab(snap, prefab)
    wh = 0
    if not isinstance(snap, dict):
        return bag
    house = snap.get("warehouse")
    if isinstance(house, dict) and prefab in house:
        wh = farming._int_val(house.get(prefab), 0) or 0
    else:
        for it in snap.get("warehouse_items") or []:
            if isinstance(it, dict) and it.get("prefab") == prefab:
                wh += farm_run._num_of(it)
    return bag + wh


def find_dug_item(snap, kind):
    best = None
    items = snap.get("inventory_items") if isinstance(snap, dict) else None
    for it in items or []:
        if not isinstance(it, dict):
            continue
        if farming.transplant_dug_kind(it.get("prefab")) != kind:
            continue
        slot = farm_run._slot_of(it)
        num = farm_run._num_of(it)
        if slot is None or num <= 0:
            continue
        rank = (num, -slot)
        if best is None or rank > best[0]:
            best = (rank, it)
    return best[1] if best else None


def _hp(snap):
    if not isinstance(snap, dict):
        return None
    for key in ("hp", "health"):
        val = farming._num_val(snap.get(key))
        if val is not None:
            return val
    return None


def is_grid_obstacle(unit):
    """建筑、树、池塘、农田和已经种下的草树枝浆果。掉落物不算障碍。"""
    pref = farming._prefab(unit)
    if not pref:
        return False
    if farming.transplant_source_kind(pref):
        return True
    if pref.startswith("farm_"):
        return True
    if "pond" in pref or "tree" in pref:
        return True
    return pref in _OBSTACLE_EXACT


def _live_read(units=True, inventory=False):
    import gamestate_fast as GS
    got = GS.read_states(
        allow_discover=False, units=bool(units), inventory=bool(inventory),
    )
    if not isinstance(got, dict):
        return {"_read_failed": True, "nearby": None, "inventory": None}
    return got


class TransplantRunner(farm_run.FarmRunner):
    """一次移植流程。dry_run 只记计划，不点、不走。"""

    def __init__(self, target_grass=None, target_sapling=None, target_berry=None,
                 origin=None, rows=5, cols=8, spacing=1.5, zone_gap=3.0,
                 zone="all", max_steps=60, layout="horizontal",
                 confirm_xy=None, place_xy=None, pickup_xy=None,
                 refresh_bag_every=8, **kwargs):
        super(TransplantRunner, self).__init__(**kwargs)
        quota = farming.TRANSPLANT_TARGET_QUOTA
        self.targets = {
            "dug_grass": self._nonneg(target_grass, quota["dug_grass"]),
            "dug_sapling": self._nonneg(target_sapling, quota["dug_sapling"]),
            "dug_berrybush": self._nonneg(target_berry, quota["dug_berrybush"]),
        }
        self.origin = parse_origin(origin, DEFAULT_ORIGIN)
        self.rows = self._nonneg(rows, 5)
        self.cols = self._nonneg(cols, 8)
        try:
            self.spacing = float(spacing)
        except (TypeError, ValueError):
            self.spacing = 1.5
        try:
            self.zone_gap = float(zone_gap)
        except (TypeError, ValueError):
            self.zone_gap = 3.0
        self.zone = str(zone or "all")
        if self.zone not in ZONE_KINDS:
            self.zone = "all"
        self.max_steps = self._nonneg(max_steps, 60)
        self.layout = str(layout or "horizontal")
        self.confirm_xy = parse_xy(confirm_xy, CONFIRM_XY)
        self.cancel_xy = CANCEL_XY
        # CLI 默认字符串会解析成 CONFIRM_XY，那不算覆盖，仍走投影。
        self._confirm_overridden = (
            confirm_xy is not None and self.confirm_xy != CONFIRM_XY
        )
        self.place_xy = parse_xy(place_xy, PLACE_XY)
        # farm_run 兜底仍是旧点。移植施肥只改本实例，不碰农田那条路径。
        if isinstance(getattr(self, "ui", None), dict):
            self.ui["fertilize_bucket"] = FERTILIZE_BUCKET_XY
        self.pickup_xy = parse_xy(pickup_xy, PICKUP_XY)
        self.refresh_bag_every = self._nonneg(refresh_bag_every, 8)
        self._skip_ids = set()
        self._successful_digs = 0

    @staticmethod
    def _nonneg(value, default):
        if value is None:
            return default
        got = farming._int_val(value)
        if got is None:
            try:
                got = int(float(value))
            except (TypeError, ValueError):
                return default
        return max(0, got)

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
            "dig": self.dig,
            "plant_grid": self.plant_grid,
            "fertilize_transplants": self.fertilize_transplants,
        }.get(name)
        if fn is None:
            return self._result(False, "BAD_MODE", "未知模式 %s" % name, mode=name)
        return fn()

    def _totals(self, snap):
        out = {}
        for kind in farming.TRANSPLANT_KINDS:
            out[kind] = bag_kind_count(snap, kind) + warehouse_kind_count(snap, kind)
        return out

    def _gaps(self, totals):
        return {
            kind: max(0, self.targets.get(kind, 0) - totals.get(kind, 0))
            for kind in farming.TRANSPLANT_KINDS
        }

    def status(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="status")
        bag, house, total, gap = {}, {}, {}, {}
        for kind in farming.TRANSPLANT_KINDS:
            bag[kind] = bag_kind_count(snap, kind)
            house[kind] = warehouse_kind_count(snap, kind)
            total[kind] = bag[kind] + house[kind]
            gap[kind] = max(0, self.targets.get(kind, 0) - total[kind])
        planted = {kind: 0 for kind in farming.TRANSPLANT_KINDS}
        for unit in units:
            kind = farming.transplant_source_kind(farming._prefab(unit))
            if kind:
                planted[kind] += 1
        stock = {
            "shovel": stock_count(snap, "shovel"),
            "goldenshovel": stock_count(snap, "goldenshovel"),
            "poop": stock_count(snap, "poop"),
            "fertilizer": stock_count(snap, "fertilizer"),
        }
        self._say("[transplant] 背包 %s 仓库 %s 缺口 %s" % (bag, house, gap))
        self._say("[transplant] 已种 %s 存量 %s" % (planted, stock))
        return self._result(
            True, "OK", "移植体存量", mode="status",
            bag=bag, warehouse=house, total=total, gap=gap,
            targets=dict(self.targets), planted=planted, stock=stock,
        )

    def _dig_safety(self, snap):
        """开挖前的红线。sandbox_forage_safe 不过，或残血/贴脸，都不硬扛。"""
        safe = farming.sandbox_forage_safe(snap)
        hp = _hp(snap)
        low = hp is not None and hp <= DIG_HP_RED
        threat = farming._face_threat(snap)
        if low or threat:
            return self._result(
                False, "UNSAFE", "敌对怪贴近或残血，停止挖掘",
                mode="dig", hp=hp, safe=bool(safe),
            )
        if farming._scene(snap) != "sandbox":
            return self._result(
                False, "WRONG_SCENE", "挖苗只在沙盒", mode="dig", safe=bool(safe),
            )
        return None

    def dig(self):
        dug = {kind: 0 for kind in farming.TRANSPLANT_KINDS}
        poop_picked = 0
        self._skip_ids = set()
        self._successful_digs = 0
        last_gap = self._gaps(self._totals({}))
        for _step in range(self.max_steps):
            snap, units = self._read_world(inventory=True)
            if units is None:
                return self._result(
                    False, "READ_FAILED", "挖苗时内存读失败", mode="dig",
                    dug=dug, poop_picked=poop_picked,
                )
            blocked = self._dig_safety(snap)
            if blocked:
                blocked["details"]["dug"] = dug
                blocked["details"]["poop_picked"] = poop_picked
                return blocked
            totals = self._totals(snap)
            gaps = self._gaps(totals)
            last_gap = gaps
            if not any(gaps.values()):
                return self._result(
                    True, "QUOTA_MET", "草/树枝/浆果都已达到配额",
                    mode="dig", dug=dug, poop_picked=poop_picked,
                    total=totals, gap=gaps,
                )
            free = farming._free_slots(snap)
            if free is None or free <= 1:
                return self._result(
                    False, "BAG_FULL", "背包空格不足，停下回家存仓",
                    mode="dig", dug=dug, poop_picked=poop_picked,
                    total=totals, gap=gaps, free_slots=free,
                )
            equipped = self.ensure_hand("shovel")
            if not equipped.get("ok"):
                return self._result(
                    False, equipped.get("code") or "need_shovel",
                    equipped.get("reason") or "背包没有 shovel，或铲子耐久已耗尽",
                    mode="dig", dug=dug, poop_picked=poop_picked, gap=gaps,
                )
            poops = [
                u for u in units
                if farming.is_poop_loot(u)
                and farm_run._unit_key(u) not in self._skip_ids
            ]
            if poops:
                target = self._nearest(poops, snap)
                if target is not None and self._pickup_unit(target):
                    poop_picked += 1
                    if self.dry_run:
                        self._skip_ids.add(farm_run._unit_key(target))
                else:
                    self._skip_ids.add(farm_run._unit_key(target))
                continue
            sources = []
            for unit in units:
                if not farming.is_transplant_source(unit):
                    continue
                key = farm_run._unit_key(unit)
                if key in self._skip_ids:
                    continue
                kind = farming.transplant_source_kind(farming._prefab(unit))
                if kind and gaps.get(kind, 0) > 0:
                    sources.append(unit)
            if not sources:
                code = "DRY_RUN" if self.dry_run and any(dug.values()) else "NO_TARGET"
                ok = code == "DRY_RUN"
                return self._result(
                    ok, code, "附近没有还能挖的草/树枝/浆果",
                    mode="dig", dug=dug, poop_picked=poop_picked,
                    total=totals, gap=gaps,
                )
            target = self._nearest(sources, snap)
            kind = farming.transplant_source_kind(farming._prefab(target))
            if not self._dig_one(target):
                self._skip_ids.add(farm_run._unit_key(target))
                continue
            if kind:
                dug[kind] = dug.get(kind, 0) + 1
            self._successful_digs += 1
            self._refresh_bag_if_due()
            if self.dry_run:
                self._skip_ids.add(farm_run._unit_key(target))
        snap = self.read(units=False, inventory=True)
        totals = self._totals(snap)
        gaps = self._gaps(totals) if isinstance(snap, dict) else last_gap
        if not any(gaps.values()):
            return self._result(
                True, "QUOTA_MET", "草/树枝/浆果都已达到配额",
                mode="dig", dug=dug, poop_picked=poop_picked, total=totals, gap=gaps,
            )
        return self._result(
            False, "MAX_STEPS", "步数用尽，还有缺口",
            mode="dig", dug=dug, poop_picked=poop_picked, total=totals, gap=gaps,
        )

    def _pickup_unit(self, unit):
        point = farming._xz(unit)
        if point is None:
            return False
        self.close_bag()
        if not self._approach(point[0], point[1], DIG_ARRIVE, DIG_LIMIT):
            return False
        tapped = self.tap(self.pickup_xy, "pickup")
        if not tapped.get("ok"):
            return False
        if self.dry_run:
            return True
        for poll in range(farm_run.CONFIRM_POLLS):
            _snap, units = self._read_world(inventory=False)
            if units is None:
                return False
            still = [row for row in units if farm_run._same_unit(row, unit)]
            if not still:
                return True
            if poll < farm_run.CONFIRM_POLLS - 1:
                self._pause()
        return False

    def _dig_one(self, unit):
        point = farming._xz(unit)
        if point is None:
            return False
        self.close_bag()
        if not self._approach(point[0], point[1], DIG_ARRIVE, DIG_LIMIT):
            return False
        tapped = self.tap(self.xy("tool"), "dig")
        if not tapped.get("ok"):
            return False
        if self.dry_run:
            self.tap(self.pickup_xy, "pickup")
            return True
        gone = False
        for poll in range(farm_run.CONFIRM_POLLS):
            _snap, units = self._read_world(inventory=False)
            if units is None:
                return False
            still = [
                row for row in units
                if farm_run._same_unit(row, unit) and farming.is_transplant_source(row)
            ]
            if not still:
                gone = True
                break
            if poll < farm_run.CONFIRM_POLLS - 1:
                self._pause()
        if not gone:
            return False
        self._pickup_drops(point)
        return True

    def _pickup_drops(self, point, limit=6):
        for _i in range(limit):
            _snap, units = self._read_world(inventory=False)
            if units is None:
                return
            drops = []
            for unit in units:
                if farming.ACTION_PICKUP not in farming._action_set(unit):
                    continue
                if not is_ground_drop(farming._prefab(unit)):
                    continue
                other = farming._xz(unit)
                dist = farming._dist_xz(point, other)
                if dist is not None and dist <= DROP_RADIUS:
                    drops.append(unit)
            if not drops:
                return
            self.close_bag()
            self.tap(self.pickup_xy, "pickup")
            if self.dry_run:
                return
            self._pause()

    def _refresh_bag_if_due(self):
        """沙盒拾取后 inventory_items 可能还没水合，bag_kind_count 会漏计。

        非 dry_run 连续挖满 refresh_bag_every 棵就开关一次背包，趁开包重读精确计数。
        """
        every = self.refresh_bag_every
        done = self._successful_digs
        if self.dry_run or every <= 0 or done <= 0 or done % every != 0:
            return
        self.open_bag()
        self.read(units=False, inventory=True)
        self.close_bag()

    def _need_home(self, snap, mode):
        scene = farming._scene(snap)
        if scene and scene != "home":
            return self._result(False, "WRONG_SCENE", "这一步只在家园做", mode=mode)
        return None

    def plant_grid(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "种苗前没读到附近", mode="plant_grid")
        wrong = self._need_home(snap, "plant_grid")
        if wrong:
            return wrong
        kinds = ZONE_KINDS.get(self.zone) or ZONE_KINDS["all"]
        obstacles = [u for u in units if is_grid_obstacle(u)]
        zones = farming.plan_three_transplant_zones(
            self.origin, rows=self.rows, cols=self.cols, spacing=self.spacing,
            zone_gap=self.zone_gap, obstacles=obstacles, layout=self.layout,
        )
        planted = 0
        skipped = 0
        remaining = 0
        failed = []
        by_kind = {kind: 0 for kind in farming.TRANSPLANT_KINDS}
        steps = 0
        for kind in farming.TRANSPLANT_KINDS:
            if kind not in kinds:
                continue
            for cell in zones.get(kind) or []:
                snap, units = self._read_world(inventory=True)
                if units is None:
                    return self._result(
                        False, "READ_FAILED", "种苗途中内存读失败", mode="plant_grid",
                        planted=planted, skipped=skipped, remaining=remaining,
                        by_kind=by_kind,
                    )
                occupied = self._occupied(units, cell, kind)
                if cell.get("blocked") or occupied:
                    skipped += 1
                    continue
                if steps >= self.max_steps:
                    remaining += 1
                    continue
                if bag_kind_count(snap, kind) <= 0:
                    remaining += 1
                    continue
                steps += 1
                ok, why = self._plant_dug(cell, kind)
                if ok:
                    planted += 1
                    by_kind[kind] = by_kind.get(kind, 0) + 1
                else:
                    failed.append({
                        "kind": kind, "x": cell.get("x"), "z": cell.get("z"), "reason": why,
                    })
                    remaining += 1
        ok = remaining == 0 and not failed
        return self._result(
            ok, "OK" if ok else "PARTIAL",
            "种下 %d，跳过 %d，剩余 %d" % (planted, skipped, remaining),
            mode="plant_grid", planted=planted, skipped=skipped, remaining=remaining,
            failed=failed, by_kind=by_kind, origin=list(self.origin), zone=self.zone,
        )

    def _occupied(self, units, cell, kind):
        point = (cell.get("x"), cell.get("z"))
        for unit in units or []:
            if farming.transplant_source_kind(farming._prefab(unit)) != kind:
                continue
            dist = farming._dist_xz(point, farming._xz(unit))
            if dist is not None and dist <= OCCUPY_RADIUS:
                return True
        return False

    def _landed(self, units, cell, kind):
        return self._occupied(units, cell, kind)

    def _preview_points(self, cell):
        """预览红叉/绿勾。显式 confirm 覆盖只替换绿勾，红叉仍走投影。"""
        pos = self._position()
        got = preview_ui_xy(pos, cell) if pos is not None else None
        if not got:
            return self.cancel_xy, self.confirm_xy
        x_xy, ok_xy = got
        if self._confirm_overridden:
            ok_xy = self.confirm_xy
        return x_xy, ok_xy

    def _exit_preview(self, cell):
        """点红叉退出栽种预览。真机退出后背包会自动重新弹出，顺手关掉。

        白叉是 bag_close (2212, 75)，不是 panel_close。先把 bag_open 记上，
        否则 close_bag 以为包没开，会漏点。
        """
        x_xy, _ok_xy = self._preview_points(cell)
        self.tap(x_xy, "cancel")
        self.bag_open = True
        self.close_bag()

    def _plant_dug(self, cell, kind):
        if not self._approach(cell["x"], cell["z"], PLANT_ARRIVE, PLANT_LIMIT):
            return False, "走不到格点"
        _x_xy, ok_xy = self._preview_points(cell)
        self.open_bag()
        snap = self.read(units=False, inventory=True)
        item = find_dug_item(snap, kind)
        before = bag_kind_count(snap, kind)
        if item is None or before <= 0:
            self.close_bag()
            return False, "need_dug"
        slot_at = farm_run.slot_xy(item.get("slot"), self.bag_origin, self.bag_step)
        if slot_at is None:
            self.close_bag()
            return False, "no_slot"
        tapped = self.tap(slot_at, "bag_slot")
        if not tapped.get("ok"):
            self.close_bag()
            return False, "hotbar"
        self.tap(self.place_xy, "place")
        self.tap(ok_xy, "confirm")
        if self.dry_run:
            self.bag_open = False
            return True, "dry-run"
        if self._poll_dug(cell, kind, before):
            self.close_bag()
            return True, "planted"
        snap = self.read(units=False, inventory=True)
        if bag_kind_count(snap, kind) < before:
            self.close_bag()
            return True, "spent"
        item = find_dug_item(snap, kind)
        if item is None:
            self._exit_preview(cell)
            return False, "need_dug"
        slot_at = farm_run.slot_xy(item.get("slot"), self.bag_origin, self.bag_step)
        if slot_at is None:
            self._exit_preview(cell)
            return False, "no_slot"
        self.tap(slot_at, "bag_slot")
        self.tap(self.place_xy, "place")
        self.tap(ok_xy, "confirm")
        confirmed = self._poll_dug(cell, kind, before)
        fresh = self.read(units=False, inventory=True)
        if confirmed or bag_kind_count(fresh, kind) < before:
            self.close_bag()
            return True, "planted"
        self._exit_preview(cell)
        return False, "unconfirmed"

    def _poll_dug(self, cell, kind, before):
        for attempt in range(farm_run.CONFIRM_POLLS):
            snap, units = self._read_world(inventory=True)
            if isinstance(snap, dict) and bag_kind_count(snap, kind) < before:
                return True
            if self._landed(units or [], cell, kind):
                return True
            if attempt < farm_run.CONFIRM_POLLS - 1:
                self._pause()
        return False

    def fertilize_transplants(self):
        done = 0
        tools = []
        self._skip_ids = set()
        for _step in range(self.max_steps):
            snap, units = self._read_world(inventory=True)
            if units is None:
                return self._result(
                    False, "READ_FAILED", "施肥前没读到附近",
                    mode="fertilize_transplants", fertilized=done,
                )
            wrong = self._need_home(snap, "fertilize_transplants")
            if wrong:
                wrong["details"]["fertilized"] = done
                return wrong
            barren = [
                u for u in units
                if farming.is_barren_transplant(u)
                and farm_run._unit_key(u) not in self._skip_ids
            ]
            if not barren:
                return self._result(
                    True, "OK", "枯萎草和浆果已活化 %d" % done,
                    mode="fertilize_transplants", fertilized=done, left=0, tools=tools,
                )
            prefab, item = farm_run.find_fertilizer_item(snap, MANURE_PREFABS)
            if item is None:
                self.open_bag()
                snap = self.read(units=False, inventory=True)
                prefab, item = farm_run.find_fertilizer_item(snap, MANURE_PREFABS)
                if item is None:
                    self.close_bag()
                    return self._result(
                        False, "need_manure",
                        "肥料用尽，还有 %d 棵没活化" % len(barren),
                        mode="fertilize_transplants", fertilized=done, left=len(barren),
                    )
            self.close_bag()
            target = self._nearest(barren, snap)
            point = farming._xz(target)
            if point is None or not self._approach(point[0], point[1], FERT_ARRIVE, DIG_LIMIT):
                self._skip_ids.add(farm_run._unit_key(target))
                continue
            ok, why = self._fertilize_once(MANURE_PREFABS)
            if not ok:
                if why == "missing":
                    return self._result(
                        False, "need_manure",
                        "肥料用尽，还有 %d 棵没活化" % len(barren),
                        mode="fertilize_transplants", fertilized=done, left=len(barren),
                    )
                self._skip_ids.add(farm_run._unit_key(target))
                continue
            if prefab:
                tools.append(prefab)
            if self.dry_run or self._barren_cleared(target):
                done += 1
            else:
                self._skip_ids.add(farm_run._unit_key(target))
        _snap, units = self._read_world(inventory=False)
        left = len([u for u in (units or []) if farming.is_barren_transplant(u)])
        if left:
            return self._result(
                False, "need_manure" if not tools else "PARTIAL",
                "还有 %d 棵没活化" % left,
                mode="fertilize_transplants", fertilized=done, left=left, tools=tools,
            )
        return self._result(
            True, "OK", "活化 %d" % done,
            mode="fertilize_transplants", fertilized=done, left=0, tools=tools,
        )

    def _barren_cleared(self, unit):
        for poll in range(farm_run.CONFIRM_POLLS):
            _snap, units = self._read_world(inventory=False)
            if units is None:
                return False
            still = [
                row for row in units
                if farm_run._same_unit(row, unit) and farming.is_barren_transplant(row)
            ]
            if not still:
                return True
            if poll < farm_run.CONFIRM_POLLS - 1:
                self._pause()
        return False


def build_parser():
    parser = argparse.ArgumentParser(
        description="沙盒挖移植体与家园整齐矩阵移植（纯内存，不截图、不识图）",
    )
    parser.add_argument(
        "--mode", choices=MODES, default="status",
        help="status/dig/plant_grid/fertilize_transplants",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不点不走")
    parser.add_argument("--target-grass", type=int, default=farming.TRANSPLANT_TARGET_QUOTA["dug_grass"])
    parser.add_argument("--target-sapling", type=int, default=farming.TRANSPLANT_TARGET_QUOTA["dug_sapling"])
    parser.add_argument("--target-berry", type=int, default=farming.TRANSPLANT_TARGET_QUOTA["dug_berrybush"])
    parser.add_argument(
        "--zone", choices=("sapling", "grass", "berrybush", "all"), default="all",
    )
    parser.add_argument("--origin", default="-24.0,-4.0", help="家园矩阵原点 X,Z")
    parser.add_argument("--rows", type=int, default=5)
    parser.add_argument("--cols", type=int, default=8)
    parser.add_argument("--spacing", type=float, default=1.5)
    parser.add_argument("--zone-gap", type=float, default=3.0)
    parser.add_argument("--max-steps", type=int, default=60)
    parser.add_argument(
        "--layout", choices=("horizontal", "vertical"), default="horizontal",
        help="三区并排或纵排",
    )
    parser.add_argument(
        "--confirm", default="1272,745",
        help="放置后的绿勾确认坐标 X,Y",
    )
    parser.add_argument(
        "--place", default="2005,150",
        help="移植体放置按钮 X,Y",
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    runner = TransplantRunner.from_live(
        dry_run=args.dry_run,
        verbose=args.verbose,
        target_grass=args.target_grass,
        target_sapling=args.target_sapling,
        target_berry=args.target_berry,
        origin=args.origin,
        rows=args.rows,
        cols=args.cols,
        spacing=args.spacing,
        zone_gap=args.zone_gap,
        zone=args.zone,
        max_steps=args.max_steps,
        layout=args.layout,
        confirm_xy=args.confirm,
        place_xy=args.place,
    )
    result = runner.run(args.mode)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
