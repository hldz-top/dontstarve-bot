#!/usr/bin/env python3
"""零截图结构化感官。打包内存态、时钟余量、水位和视野分类。

不自己调 adb。时钟只吃注入的 countdown 函数，或调用方已经拿到的图。
家园没有轮盘，time_phase / clock 强制 None。
"""
import time

import waterline


_FAST_DROP = (
    "nearby", "inventory", "inventory_items", "choppable_trees",
    "diggable_stumps", "hostiles", "hostile_nests",
)
_SUMMARY_KEYS = (
    "trees", "stumps", "cutgrass", "twigs", "flint", "log", "food",
    "hostiles", "nests", "rocks", "gold_rocks",
)
_GATHER_KEYS = ("cutgrass", "twigs", "flint", "log")
# 轻量视野读回退时从全量快照里挑出来的子集。不含背包/装备/时钟。
_VIEW_KEYS = (
    "nearby", "choppable_trees", "diggable_stumps", "hostiles", "hostile_nests",
    "position", "hp", "hunger", "sanity", "in_world", "scene_kind", "zone_id",
)
_FOOD_MARKS = ("berries", "berrybush", "carrot")
_TOOLS = ("axe", "goldenaxe", "torch", "shovel", "goldenshovel", "pickaxe",
          "spear", "armorwood", "armorgrass")
_DUR_KEYS = ("dur", "durability", "left", "useLeft", "uses")
_BAG_KEYS = (
    "cutgrass", "twigs", "flint", "log", "torch",
    "axe", "goldenaxe", "shovel", "goldenshovel", "pickaxe",
    "spear", "armorwood", "armorgrass",
    "rocks", "goldnugget", "gold_nugget",
    "green_cap_cooked", "taffy", "meatballs", "carrot", "berries",
)
# 仓库容量四项。没展开仓库面板时都是 None，不能当 0 / 仓满。
_WAREHOUSE_KEYS = (
    "warehouse_used", "warehouse_capacity",
    "warehouse_free_slots", "warehouse_log_partial",
)
_CLOCK_PHASES = ("day", "dusk", "imminent_night", "night")


class Sensory:
    def __init__(self, perception, clock_countdown_fn=None, now_fn=None,
                 panel_detect_fn=None):
        self.perception = perception
        self.clock_countdown_fn = clock_countdown_fn
        self.now_fn = now_fn or time.time
        # 默认 None。离线单测不传，不会去探红叉。
        self.panel_detect_fn = panel_detect_fn
        # (ts, phase, pointer_deg, deg_to_night)。只记有效轮盘，用来抓 180° 单帧翻转。
        self._last_clock = None

    def read_fast(self):
        """毫秒快读。丢掉 units / inventory，避免快路径扫堆。"""
        snap = self._call_fast()
        for key in _FAST_DROP:
            snap.pop(key, None)
        return snap

    def read_nearby(self):
        """只扫单位的视野快照。有轻量读就直连，没有就退回全量读的视野子集。"""
        perc = self.perception
        fn = getattr(perc, "read_nearby", None) if perc is not None else None
        if callable(fn):
            try:
                got = fn()
            except Exception:
                got = None
            if isinstance(got, dict):
                return got
        snap = self._read_full(force=True, ttl=0)
        return dict((key, snap.get(key)) for key in _VIEW_KEYS)

    def read_inventory(self):
        """只扫背包/装备的轻量快照。没有轻量读就不编一份，直接 None。"""
        perc = self.perception
        fn = getattr(perc, "read_inventory", None) if perc is not None else None
        if not callable(fn):
            return None
        try:
            got = fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def observe(self, force=False, ttl=8.0, check_clock=True):
        snap = self._read_full(force=force, ttl=ttl)
        scene = snap.get("scene_kind")
        if scene != "sandbox":
            self._last_clock = None
        dial_covered = False
        if scene == "home":
            snap["time_phase"] = None
            snap["clock"] = None
        elif scene == "sandbox" and check_clock:
            clock = self._read_clock()
            snap["clock"] = _clock_view(clock)
            phase = _clock_phase(clock)
            if phase:
                snap["time_phase"] = phase
            # 轮盘读不到：多半是大地图/背包把表盘挡住了，下面必须查红叉。
            if isinstance(clock, dict) and clock.get("dial") is False:
                dial_covered = True
        else:
            snap.setdefault("clock", None)
        self._note_overlay_panel(snap, dial_covered)
        # 仓库容量快照：没读到就保持 None，别让家园懒加载的 None 冒充「仓是空的」。
        for key in _WAREHOUSE_KEYS:
            if key not in snap:
                snap[key] = None
        snap["has_science_machine"] = has_science_machine(snap)
        snap["waterlines"] = waterline.evaluate_waterlines(snap)
        snap["sweep_prefabs"] = sorted(waterline.sweep_targets(snap))
        snap["low_prefabs"] = waterline.low_targets(snap)
        snap["nearby_summary"] = nearby_summary(snap)
        return snap

    def brief_for_cortex(self, obs):
        """给大脑的紧凑字典。不带 nearby / inventory_items 原数组。"""
        obs = obs if isinstance(obs, dict) else {}
        clock = obs.get("clock") if isinstance(obs.get("clock"), dict) else None
        bag = {}
        for pref in _BAG_KEYS:
            n = waterline.carried_count(obs, pref)
            if n:
                bag[pref] = n
        eq = obs.get("equipped")
        if isinstance(eq, dict):
            equipped = eq.get("prefab") or eq.get("name")
        else:
            equipped = eq
        body = obs.get("body_armor")
        if isinstance(body, dict):
            body_armor = body.get("prefab") or body.get("name")
        elif isinstance(body, str):
            body_armor = body or None
        else:
            body_armor = None
        rock_n, gold_n = rock_counts(obs)
        brief = {
            "scene": obs.get("scene_kind"),
            "in_world": obs.get("in_world"),
            "hp": obs.get("hp"),
            "hunger": obs.get("hunger"),
            "sanity": obs.get("sanity"),
            "pos": obs.get("position"),
            "phase": clock.get("phase") if clock else obs.get("time_phase"),
            "clock": None if clock is None else {
                "phase": clock.get("phase"),
                "pointer_deg": clock.get("pointer_deg"),
                "deg_to_night": clock.get("deg_to_night"),
                "est_secs_to_night": clock.get("est_secs_to_night"),
            },
            "equipped": equipped,
            "body_armor": body_armor,
            "tool_dur": tool_durability(obs),
            "free_slots": obs.get("bag_free_slots"),
            "warehouse_log": warehouse_log(obs),
            "warehouse_used": obs.get("warehouse_used"),
            "warehouse_capacity": obs.get("warehouse_capacity"),
            "warehouse_free_slots": obs.get("warehouse_free_slots"),
            "warehouse_log_partial": obs.get("warehouse_log_partial"),
            "has_science_machine": obs.get("has_science_machine"),
            "rocks": rock_n,
            "gold_rocks": gold_n,
            "waterline": waterline.format_brief(obs.get("waterlines") or {}),
            "sweep": list(obs.get("sweep_prefabs") or []),
            "low": list(obs.get("low_prefabs") or []),
            "nearby_summary": obs.get("nearby_summary") or {},
            "bag": bag,
        }
        if obs.get("location_label"):
            brief["where"] = obs.get("location_label")
        return brief

    def check_clock_only(self):
        """小脑在沙盒里极速复查轮盘。家园或不在沙盒返回 None。"""
        if self._fast_scene() != "sandbox":
            self._last_clock = None
            return None
        got = self._read_clock()
        if isinstance(got, dict):
            return got
        return {
            "dial": False,
            "phase": "unknown",
            "pointer_deg": None,
            "deg_to_night": None,
            "est_secs_to_night": None,
            "color": None,
        }

    def _fast_scene(self):
        fast = self._call_fast()
        return fast.get("scene_kind") if isinstance(fast, dict) else None

    def _call_fast(self):
        perc = self.perception
        if perc is None or not hasattr(perc, "read_fast"):
            return {}
        try:
            snap = perc.read_fast()
        except Exception:
            return {}
        return dict(snap) if isinstance(snap, dict) else {}

    def _read_full(self, force, ttl):
        perc = self.perception
        if perc is None or not hasattr(perc, "read_full"):
            return self._call_fast()
        try:
            snap = perc.read_full(force=force, ttl=ttl)
        except TypeError:
            try:
                snap = perc.read_full()
            except Exception:
                return {}
        except Exception:
            return {}
        return dict(snap) if isinstance(snap, dict) else {}

    def _read_clock(self):
        got = self._clock_raw()
        return self._guard_clock_flip(got)

    def _clock_raw(self):
        fn = self.clock_countdown_fn
        if fn is not None:
            try:
                got = fn()
            except TypeError:
                img = _attached_img(self)
                if img is None:
                    return None
                try:
                    got = fn(img)
                except Exception:
                    return None
            except Exception:
                return None
            return got if isinstance(got, dict) else None
        img = _attached_img(self)
        if img is None:
            return None
        try:
            import clock
            return clock.night_countdown(img)
        except Exception:
            return None

    def _now_s(self):
        try:
            return float(self.now_fn())
        except Exception:
            return time.time()

    def _note_overlay_panel(self, snap, dial_covered):
        """空 panel 查红叉。沙盒 dial=False（面板挡住轮盘）时同样要查，不能跳过。"""
        fn = self.panel_detect_fn
        if not callable(fn) or not isinstance(snap, dict):
            return
        panel = snap.get("panel")
        # 已有面板名交给 R2，不覆盖。dial_covered 且 panel 仍空，必须检测。
        if panel not in (None, "") and not dial_covered:
            return
        if panel not in (None, ""):
            return
        try:
            found = fn()
        except Exception:
            return
        if isinstance(found, str) and found:
            snap["panel"] = found

    def _guard_clock_flip(self, got):
        """底部「N天」白字会把指针翻 180° 报成夜。60 秒物理上最多走约 45°。

        近期还是 day/dusk 且距夜 ≥60°，突然报 night/imminent_night 且指针差
        140°..220°，再读一帧仍如此，就保持原时段并外推余量，绝不触发 R1 night_hold。
        正常走进夜，或刚进沙盒就是夜（没有近期 day/dusk），原样放行。
        """
        if not _valid_dial(got):
            return got
        now = self._now_s()
        if not self._suspicious_text_flip(got, now):
            return self._remember_clock(got, now)
        confirm = self._clock_raw()
        if _valid_dial(confirm) and not self._angle_flip_from_last(confirm):
            return self._remember_clock(confirm, now)
        return self._safe_day_clock(now)

    def _suspicious_text_flip(self, got, now):
        last = self._last_clock
        if not last or not self._angle_flip_from_last(got):
            return False
        ts, phase, _deg, to_night = last
        if phase not in ("day", "dusk") or to_night is None or to_night < 60.0:
            return False
        try:
            dt = float(now) - float(ts)
        except (TypeError, ValueError):
            return False
        # 60 秒最多走 45°，不可能从距夜 ≥60° 瞬间跳 140°..220° 进夜。
        return 0.0 <= dt <= 60.0

    def _angle_flip_from_last(self, got):
        last = self._last_clock
        if not last or not _valid_dial(got):
            return False
        if got.get("phase") not in ("night", "imminent_night"):
            return False
        delta = _ang_sep(got.get("pointer_deg"), last[2])
        if delta is None:
            return False
        return 140.0 <= delta <= 220.0

    def _remember_clock(self, got, now):
        try:
            deg = float(got.get("pointer_deg"))
        except (TypeError, ValueError):
            return got
        to_night = got.get("deg_to_night")
        try:
            to_f = None if to_night is None else float(to_night)
        except (TypeError, ValueError):
            to_f = None
        self._last_clock = (float(now), got.get("phase"), deg, to_f)
        return got

    def _safe_day_clock(self, now):
        """不覆盖 _last_clock。外推余量最低留 40°，避免被当成临夜。

        上次是 dusk 就还报 dusk，不要一律改回 day。
        """
        ts, phase, last_deg, last_to = self._last_clock
        try:
            dt = max(0.0, float(now) - float(ts))
        except (TypeError, ValueError):
            dt = 0.0
        deg_to = max(40.0, float(last_to) - dt * 0.75)
        held = phase if phase in ("day", "dusk") else "day"
        return {
            "dial": True,
            "phase": held,
            "pointer_deg": last_deg,
            "deg_to_night": deg_to,
            "est_secs_to_night": round(deg_to * (480.0 / 360.0), 1),
            "color": None,
        }


def _attached_img(sens):
    perc = getattr(sens, "perception", None)
    for owner in (sens, perc):
        if owner is None:
            continue
        img = getattr(owner, "last_img", None)
        if img is not None:
            return img
        img = getattr(owner, "img", None)
        if img is not None:
            return img
    return None


def _clock_view(clock):
    if not isinstance(clock, dict):
        return None
    return {
        "phase": clock.get("phase"),
        "pointer_deg": clock.get("pointer_deg"),
        "deg_to_night": clock.get("deg_to_night"),
        "est_secs_to_night": clock.get("est_secs_to_night"),
    }


def _valid_dial(got):
    return (
        isinstance(got, dict)
        and got.get("dial") is True
        and got.get("pointer_deg") is not None
    )


def _ang_sep(a, b):
    """未折成最短弧的绝对差，180° 翻转落在 140..220。"""
    try:
        return abs(float(a) - float(b)) % 360.0
    except (TypeError, ValueError):
        return None


def _clock_phase(clock):
    if not isinstance(clock, dict) or clock.get("dial") is False:
        return None
    phase = clock.get("phase")
    if phase in _CLOCK_PHASES:
        return phase
    return None


def warehouse_log(obs):
    house = obs.get("warehouse") if isinstance(obs, dict) else None
    if not isinstance(house, dict):
        return None
    try:
        return int(house.get("log") or 0)
    except (TypeError, ValueError):
        return 0


def safe_rock_units(obs):
    """视野里能安全挖的矿石清单。和小脑 MineRockSkill 同一个口径（金矿优先）。"""
    if not isinstance(obs, dict):
        return []
    try:
        import skill_pack as SP
        return list(SP.safe_mineable_rocks(obs))
    except Exception:
        return []


def _is_gold_rock(unit):
    try:
        import domain_kb as D
        return bool(D.is_gold_rock(unit))
    except Exception:
        return False


def gold_rock_units(obs):
    """其中金矿石（rock2）的那部分。没金矿皮层就该先挖石头凑材料。"""
    if not isinstance(obs, dict):
        return []
    return [unit for unit in safe_rock_units(obs) if _is_gold_rock(unit)]


def rock_counts(obs):
    """(安全可挖矿石数, 其中金矿数)。一次扫完，简报里不用算两遍。"""
    rows = safe_rock_units(obs)
    return len(rows), sum(1 for unit in rows if _is_gold_rock(unit))


def has_science_machine(obs):
    """家园视野里有没有科学机器 / 炼金引擎。造过一台就不再造第二台。"""
    if not isinstance(obs, dict):
        return False
    try:
        import domain_kb as D
    except Exception:
        return False
    for unit in obs.get("nearby") or []:
        if isinstance(unit, dict) and D.is_science_machine(unit):
            return True
    return False


def _put_max_dur(out, pref, val):
    try:
        num = float(val)
    except (TypeError, ValueError):
        return False
    key = str(pref)
    prev = out.get(key)
    if prev is None or num > prev:
        out[key] = num
    return True


def tool_durability(obs):
    """同一工具取最大耐久。残血斧在前不能把 100% 的新斧盖掉。"""
    if not isinstance(obs, dict):
        return {}
    out = {}

    def take(obj):
        if not isinstance(obj, dict):
            return
        pref = obj.get("prefab")
        if pref not in _TOOLS:
            return
        for key in _DUR_KEYS:
            if obj.get(key) is None:
                continue
            _put_max_dur(out, pref, obj.get(key))
            return

    eq = obs.get("equipped")
    if isinstance(eq, dict):
        take(eq)
    elif isinstance(eq, str) and obs.get("equipped_dur") is not None:
        _put_max_dur(out, eq, obs.get("equipped_dur"))
    # 身体护甲槽：armorwood/armorgrass 的耐久也要能读到。
    body = obs.get("body_armor")
    if isinstance(body, dict):
        take(body)
    for key in ("equipped_items", "inventory_items", "hotbar_items"):
        rows = obs.get(key)
        if not isinstance(rows, list):
            continue
        for it in rows:
            take(it)
    if obs.get("axe_dur") is not None and "goldenaxe" not in out:
        _put_max_dur(out, "axe", obs.get("axe_dur"))
    return out


def nearby_summary(snap):
    """视野分类计数 + 最近距离。同一单位只计一次。

    有 choppable_trees 时，树按小脑同一个口径（skill_pack.safe_choppable_trees）
    剔除敌怪/巢穴 10 格禁区里的危险树：皮层就不会看到「5 棵可砍」被骗去砍一片
    砍不得的蜘蛛林。没有这个字段的老快照仍走原逻辑。
    """
    import domain_kb as D
    import skill_pack as SP
    buckets = {key: {"count": 0, "nearest_dist": None} for key in _SUMMARY_KEYS}
    if not isinstance(snap, dict):
        return buckets
    safe_tree_keys = None
    if isinstance(snap.get("choppable_trees"), list):
        safe_tree_keys = {
            _unit_key(unit)
            for unit in SP.safe_choppable_trees(snap)
            if isinstance(unit, dict)
        }
    seen = set()
    for source in (
        "nearby", "choppable_trees", "diggable_stumps", "hostiles",
        "hostile_nests",
    ):
        rows = snap.get(source)
        if not isinstance(rows, list):
            continue
        for unit in rows:
            if not isinstance(unit, dict):
                continue
            key = _unit_key(unit)
            if key in seen:
                continue
            seen.add(key)
            kind = _classify(unit, source, D, SP)
            if not kind:
                continue
            if kind == "trees" and safe_tree_keys is not None and key not in safe_tree_keys:
                continue
            _bump(buckets[kind], _dist(unit))
    # 矿石单独按小脑口径统计：禁区里的矿不算「能挖」，金矿再单列一份。
    for unit in safe_rock_units(snap):
        _bump(buckets["rocks"], _dist(unit))
        if _is_gold_rock(unit):
            _bump(buckets["gold_rocks"], _dist(unit))
    return buckets


def _unit_key(unit):
    if unit.get("unit_id") is not None:
        return ("uid", unit.get("unit_id"))
    if unit.get("id") is not None:
        return ("id", unit.get("id"))
    if unit.get("x") is not None or unit.get("z") is not None:
        return ("geo", unit.get("prefab"), unit.get("x"), unit.get("z"))
    return ("obj", id(unit))


def _dist(unit):
    try:
        d = float(unit.get("dist"))
    except (TypeError, ValueError):
        return None
    if d < 0:
        return None
    return d


def _bump(bucket, dist):
    bucket["count"] += 1
    if dist is None:
        return
    cur = bucket["nearest_dist"]
    if cur is None or dist < cur:
        bucket["nearest_dist"] = dist


def _classify(unit, source, D, SP):
    if source == "hostiles" or D.is_hostile_unit(unit):
        return "hostiles"
    # 静态巢穴不喊回家，但必须在大脑简报里可见：绕开它，别在门口砍树。
    if D.is_hostile_nest_unit(unit):
        return "nests"
    if D.is_choppable_tree(unit):
        return "trees"
    if D.is_diggable_stump(unit):
        return "stumps"
    for name in _GATHER_KEYS:
        try:
            if SP._gather_ok(name, unit):
                return name
        except Exception:
            continue
    if _is_food(unit, SP):
        return "food"
    return None


def _is_food(unit, SP):
    pref = str(unit.get("prefab") or "").lower()
    if not any(mark in pref for mark in _FOOD_MARKS):
        return False
    acts = SP._action_ids(unit)
    if not acts:
        return False
    return 8 in acts or 9 in acts
