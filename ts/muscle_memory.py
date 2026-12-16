#!/usr/bin/env python3
"""小脑：0-token 肌肉记忆。10 个参数化宏 + 路过顺手采 + 步间脊髓快反射。

不自己识图、不调 adb。空间记忆复用 skill_pack.MapExplorer / BlockedSectorMemory，
动作复用注册表里已经验证过的技能。反射命中就干净停，把决定权交回上层。
黄昏末段 prep_torch 例外：现场造 1 根火把后继续当前宏，不叫皮层。
"""
import math
import time
from dataclasses import dataclass, field

import combat
import skill_pack
import waterline


MACRO_NAMES = (
    "harvest_forest",
    "explore_and_replenish",
    "goto_landmark",
    "craft_gear",
    "home_pitstop",
    "travel",
    "mine_boulders",
    "build_science",
    # wood_10k：家园把原木压成木板（2 倍压缩）与仓库升星。
    "compress_logs",
    "upgrade_warehouse",
    # 仓库升级料采集（胡萝卜 / 蝴蝶翅膀 / 便便…），按目标字典逐个派技能。
    "gather_upgrade_materials",
    # 家园种田、移植自给、沙盒顺路挖苗捡便便。
    "home_farm_maintain",
    "home_transplant",
    "sandbox_farm_forage",
)
_STOPS = {
    "DONE", "REFLEX", "PLAYER_DEAD", "BAG_FULL", "BATCH_REACHED", "WATERLINE_LOW",
    "NO_TARGET", "NO_TOOL", "BLOCKED", "WRONG_SCENE",
}
_CRAFTABLE = ("axe", "torch", "shovel", "spear", "armorwood", "pickaxe")
_AXES = ("axe", "goldenaxe")
_PICKAXES = ("pickaxe", "goldenpickaxe")
# 鹤嘴锄配方：树枝×2 + 燧石×2（skill_pack.CRAFT_RECIPES 同一份事实）。
_PICKAXE_MATS = {"twigs": 2, "flint": 2}
# 这些失败码说明存仓技能根本没开家园仓库面板，跟完的读数还是懒加载半份。
# 只有没命中这些码的调用才算「水合过」，才允许权威写回（含减少）。
_NO_PANEL_CODES = ("UNVERIFIED_COORDS", "NO_TOOL", "NO_TARGET", "WRONG_SCENE")
# 视野没矿时最多走几段前沿去找矿区，别把一整轮都耗在找矿上。
_MINE_ROAM_SEGMENTS = 4
_MINE_FREE_FLOOR = 2
_BASICS = ("cutgrass", "twigs", "flint")
# 仓库升级料 → 派哪个现役技能。多目标宏只按这张表分发，不现场发明动作。
UPGRADE_TARGET_SKILLS = {
    "carrot": "gather_carrot",
    "butterflywings": "hunt_butterfly",
    "poop": "gather_poop",
    "twigs": "gather_twigs",
    "flint": "gather_flint",
    "cutgrass": "gather_cutgrass",
    "rocks": "mine_rock",
    "nitre": "mine_rock",
    "goldnugget": "mine_rock",
}
# 同一个目标连挂这么多次就先跳过，换下一个未达标目标，别把整轮耗在一处。
_UPGRADE_FAIL_SKIP = 3
# 出门线，与 rule_engine / campaign 的 (hp, sanity, hunger) 一致。
_REST_FLOOR = (("hp", 130), ("sanity", 120), ("hunger", 130))
_SEGMENT = 16.0
_ARRIVE_LANDMARK = 6.0
_BLACKLIST_S = 60.0
_NIGHT_HP = 60
# 守夜快读一次掉这么多血就按“被拍中”处理，立刻撤离。穿木甲被鱼人/蜘蛛/触手
# 拍一下也要掉 6~12 血；黑夜饥饿每秒只掉约 1 血，不会误触发。
_NIGHT_DROP_ABORT = 6
# 穿木甲挨猎犬一口只掉 4 血（20 × 0.2），单次永远够不到 6。滚动基准每轮又被
# 当前低血覆盖，140 → 136 → 132 会一路磨到护甲碎裂。这里另记一个只升不降的
# 本夜峰值血量，累计掉 2 口的 8 血就必须逃生。
_NIGHT_CUMULATIVE_DROP_ABORT = 8
# 续火把红线 35%：一次换装约 6 秒，火焰每秒掉约 1.3%，35% 还留 ~26 秒。
# 等到 25% 再换，换装期间就有熄火挨查理的风险。
_TORCH_RELIGHT = 35
# 夜探出门硬底线 55%：火焰每秒掉约 1.3%，55% 只剩 ~42 秒。手里那根 36%~46%
# 的半残火把只能撑 27~34 秒，3 方向 × 6 步的一段前沿都走不完就要熄火。
_NIGHT_ROAM_MIN_TORCH = 55
# 走完一段前沿后手里还 >50% 才顺手捡 1 件；捡料时火把也在烧，一步一停。
_NIGHT_SWEEP_MIN_TORCH = 50
# 黑夜安全营火续砍：营火 6 格光照是安全绳，砍树/捡木/挖根都不出圈。
_CAMPFIRE_LIGHT_DIST = 6.0
# 原地生火前要求玩家 6.5 格内至少 2 棵可砍活树，生完火才有得砍。
_CAMPFIRE_BUILD_TREE_DIST = 6.5
# 三条身体门槛。血量读不到一律不放行；理智/饥饿读到低于门槛才拦。
_CAMPFIRE_MIN_HP = 110
_CAMPFIRE_MIN_SANITY = 60
_CAMPFIRE_MIN_HUNGER = 50
# 一次快读掉这么多血就按“被咬中”处理，走一半也要停。
_ACUTE_HP_DROP = 10
# 走路时每 2 步、且距上次 ≥3 秒，才全量刷一次 nearby。
_NEARBY_POLL_EVERY = 2
_NEARBY_POLL_S = 3.0
_LIVE_EVENT_CAP = 50
# 第 3 层脱战：10 格内见到敌怪/巢穴就先反向拉 15 格脱离蛛网与仇恨，再回城。
_FLEE_NEAR_RADIUS = 10.0
_THREAT_NEAR_RADIUS = 14.0
_FLEE_JUMP = 15.0
# 赶路撞进禁区时的绕行角度：先缓后急、先右后左。
_DETOUR_ANGLES = (60.0, -60.0, 90.0, -90.0)
# 极速脱战红线：血 ≤60、或 12 格内已有跑得比人快的猎犬/高脚鸟，直接读条回家。
# 判断在 combat.should_urgent_escape。突发掉血：视野全盲时中轻伤（<40）也不盲跑，
# 直接原地读条；只有 ≥40 的盲重击才按树精重拍先反向拉 15 格。
_URGENT_HP = 60
_URGENT_FAST_RADIUS = combat.URGENT_FAST_RADIUS
# 本地开图时顺手采最多 3 件，别让探路变成搬家。
_EXPLORE_SWEEP_PICKS = 3
# 家园地面散落的火把。实机 prefab 是 swap_torch，旧笔记写成 torch，两种都捡。
_HOME_GROUND_TORCH_PREFABS = ("torch", "swap_torch")
_HOME_TORCH_PICKUP_TARGET = 2
_HOME_TORCH_PICKUP_RADIUS = 20.0


@dataclass
class MacroResult:
    ok: bool
    stop_reason: str
    summary: str
    delta: dict = field(default_factory=dict)
    reflex: object = None
    steps: int = 0


def _num(value, default=None):
    if isinstance(value, bool) or value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _code(result):
    if result is None:
        return ""
    if isinstance(result, dict):
        return str(result.get("code") or result.get("stop_reason") or "")
    return str(getattr(result, "code", "") or "")


def _ok(result):
    if result is None:
        return False
    if isinstance(result, dict):
        return bool(result.get("ok"))
    return bool(getattr(result, "ok", False))


def _delta(result):
    if result is None:
        return {}
    raw = result.get("delta") if isinstance(result, dict) else getattr(result, "delta", None)
    return dict(raw) if isinstance(raw, dict) else {}


def _reason(result):
    if result is None:
        return ""
    if isinstance(result, dict):
        return str(result.get("reason") or result.get("summary") or "")
    return str(getattr(result, "reason", "") or "")


def _map_stop(code):
    code = str(code or "")
    if code in _STOPS:
        return code
    if code in ("NO_MATERIAL", "NO_DURABILITY_DROP", "NO_TORCH_MATERIAL"):
        return "NO_TOOL"
    if code in ("STUCK", "UNVERIFIED_COORDS", "UNKNOWN_UI", "TIMEOUT"):
        return "BLOCKED"
    return "BLOCKED" if code else "BLOCKED"


# WoodcutSkill 砍倒了却没捡到原木时的固定文案：树倒了，但松果/树桩抢走了交互焦点。
# 这不是「这片林子没树」，一棵没捡到不该把旁边七八棵活树一起判死。
_ZERO_WOOD_MARK = skill_pack.WOOD_ZERO_LOG_REASON


def _zero_wood(result):
    """这一刀是不是「只砍倒、0 原木」。只看 NO_TARGET + 那句固定原因。"""
    return _code(result) == "NO_TARGET" and _ZERO_WOOD_MARK in _reason(result)


def _off_route(walked):
    return isinstance(walked, dict) and walked.get("off_route") is True


def _walk_aborted(walked):
    return isinstance(walked, dict) and walked.get("aborted") is True


def _reflex_rule(act):
    if act is None:
        return ""
    if isinstance(act, dict):
        return str(act.get("rule_id") or "")
    return str(getattr(act, "rule_id", "") or "")


def _reflex_stop(act):
    return "PLAYER_DEAD" if _reflex_action(act) == "player_dead" else "REFLEX"


def _got_stop(got):
    """顺手采/走路的返回值里有没有反射中断，返回 stop_reason。"""
    if not isinstance(got, dict):
        return None
    act = got.get("reflex")
    if act is not None:
        return _reflex_stop(act)
    if got.get("aborted"):
        return "REFLEX"
    return None


def _got_summary(got, default="走路中途因危险中断"):
    if not isinstance(got, dict):
        return default
    text = _reflex_text(got.get("reflex"))
    if text:
        return text
    reason = got.get("abort_reason")
    return str(reason) if reason else default


def _failed_arrive(walked):
    return isinstance(walked, dict) and walked.get("arrived") is False


def _skill(registry, name):
    if registry is None or not hasattr(registry, "get"):
        return None
    try:
        return registry.get(name)
    except Exception:
        return None


def _call(skill, method, *args, **kwargs):
    if skill is None:
        return None
    fn = getattr(skill, method, None) if method else None
    if not callable(fn):
        fn = getattr(skill, "execute", None)
    if not callable(fn):
        return None
    try:
        return fn(*args, **kwargs)
    except TypeError:
        try:
            return fn(*args)
        except Exception:
            return None
    except Exception:
        return None


def _reflex_action(act):
    if act is None:
        return ""
    if isinstance(act, dict):
        return str(act.get("action") or "")
    return str(getattr(act, "action", "") or "")


def _reflex_params(act):
    if act is None:
        return {}
    raw = act.get("params") if isinstance(act, dict) else getattr(act, "params", None)
    return dict(raw) if isinstance(raw, dict) else {}


def _reflex_text(act):
    if act is None:
        return ""
    if isinstance(act, dict):
        return str(act.get("reason") or act.get("action") or "")
    return str(getattr(act, "reason", "") or getattr(act, "action", "") or "")


def _free_slots(obs):
    if not isinstance(obs, dict):
        return None
    return _num(obs.get("bag_free_slots"))


def _still_alive_in_sandbox(obs):
    """人物还在沙盒且没死。读不到 hp 按活人处理（宁可回城，不站桩挨第二掌）。"""
    if not isinstance(obs, dict):
        return False
    if obs.get("scene_kind") != "sandbox" or obs.get("in_world") is False:
        return False
    hp = _num(obs.get("hp", obs.get("health")))
    return hp is None or hp > 0


def _harvest_clock_only(obs, chopped, clock_skip):
    """白天距夜还远时，连续 2 棵树跳过表盘 OCR。返回 (clock_only, new_skip)。

    chopped==0 的第一棵、黄昏/未知相位、距夜 <90s，每棵都查。查过就把计数清零，
    所以节奏是查、跳、跳、再查：每 3 棵必看一次表盘。R0/R2 不走这条，调用方
    仍然每棵树跑 _check_reflex。
    """
    if chopped <= 0 or clock_skip >= 2:
        return True, 0
    if not isinstance(obs, dict) or obs.get("time_phase") != "day":
        return True, 0
    clock = obs.get("clock")
    secs = _num(clock.get("est_secs_to_night")) if isinstance(clock, dict) else None
    if secs is None or secs < 90.0:
        return True, 0
    return False, clock_skip + 1


def _counts_text(counts):
    """{prefab: n} 收成 "carrot×3、poop×5"。非正数/坏值不进文案。"""
    rows = []
    for name, num in (counts or {}).items():
        try:
            num = int(num)
        except (TypeError, ValueError):
            continue
        if num <= 0:
            continue
        rows.append("%s×%d" % (name, num))
    return "、".join(rows)


def _has_axe(obs):
    if not isinstance(obs, dict):
        return False
    for name in _AXES:
        if waterline.carried_count(obs, name) > 0:
            return True
    return False


def _has_usable_torch(obs):
    """随身（手里/背包/快捷栏）有没有一根能点着的火把。

    营火续砍时必须留底：营火一灭就要能立刻把火把举回来防查理。
    """
    if not isinstance(obs, dict):
        return False
    if waterline.carried_count(obs, "torch") > 0:
        return True
    return _equipped_prefab(obs) == "torch"


def _has_shovel(obs):
    if not isinstance(obs, dict):
        return False
    for name in ("shovel", "goldenshovel"):
        if waterline.carried_count(obs, name) > 0:
            return True
    eq = obs.get("equipped")
    pref = eq.get("prefab") if isinstance(eq, dict) else eq
    return pref in ("shovel", "goldenshovel")


def _owns(obs, names):
    """随身（背包 / 手上 / 装备栏）有没有其中一件。"""
    names = tuple(names or ())
    if not isinstance(obs, dict) or not names:
        return False
    for name in names:
        if waterline.carried_count(obs, name) > 0:
            return True
    eq = obs.get("equipped")
    pref = eq.get("prefab") if isinstance(eq, dict) else eq
    if pref in names:
        return True
    for it in obs.get("equipped_items") or []:
        pf = it.get("prefab") if isinstance(it, dict) else it
        if pf in names:
            return True
    return False


def _house_count(obs, prefab):
    house = obs.get("warehouse") if isinstance(obs, dict) else None
    if not isinstance(house, dict):
        return 0
    try:
        return max(0, int(house.get(prefab) or 0))
    except (TypeError, ValueError):
        return 0


def _mine_totals(obs):
    """随身 + 仓库的金块 / 石头。家园仓里的也算：造科学机器会自动扣仓库。"""
    gold = waterline.carried_count(obs, "goldnugget")
    gold += waterline.carried_count(obs, "gold_nugget")
    gold += _house_count(obs, "goldnugget") + _house_count(obs, "gold_nugget")
    rocks = waterline.carried_count(obs, "rocks") + _house_count(obs, "rocks")
    return {"goldnugget": gold, "rocks": rocks}


def _acute_drop(obs, act=None):
    """这一帧是不是突发掉血（hp_drop > 0），或反射原因里写明「突发掉血」。

    树精重拍（单次 ≥40）时 nearby 可能还没刷新出树精坐标：按掉血本身就得先跑，
    不能站桩读条。中轻伤则交给 combat.should_urgent_escape 判断是否原地回城。
    """
    obs = obs if isinstance(obs, dict) else {}
    params = _reflex_params(act)
    drop = _num(obs.get("hp_drop"))
    if drop is None or drop <= 0:
        drop = _num(params.get("hp_drop"))
    if drop is not None and drop > 0:
        return True
    text = "%s %s" % (_reflex_text(act), params.get("reason") or params.get("why") or "")
    return "突发掉血" in text


def _call_chop(skill, snap, **opts):
    """批砍调用。旧 mock 的 execute 不认 dig_stump 时自动退回只传 snap。"""
    if skill is None:
        return None
    fn = getattr(skill, "execute", None)
    if not callable(fn):
        return None
    try:
        return fn(snap=snap, **opts)
    except TypeError:
        try:
            return fn(snap=snap)
        except Exception:
            return None
    except Exception:
        return None


def _unit_dist(obs, unit):
    raw = unit.get("dist") if isinstance(unit, dict) else None
    dist = _num(raw)
    if dist is not None and dist >= 0:
        return dist
    return skill_pack._xz_dist(
        skill_pack._xyz_pos((obs or {}).get("position")),
        skill_pack._xyz(unit),
    )


def _match_wanted(unit, wanted):
    if not isinstance(unit, dict) or not wanted:
        return None
    pref = str(unit.get("prefab") or "")
    if "log" in wanted and pref == "log":
        return "log"
    for name in wanted:
        if name == "log":
            continue
        try:
            if skill_pack._gather_ok(name, unit):
                return name
        except Exception:
            continue
    return None


def _at_safe(obs, prefab):
    spec = waterline.DEFAULT_WATERLINES.get(prefab)
    if not spec:
        return False
    try:
        safe = int(spec.get("safe") or 40)
    except (TypeError, ValueError):
        safe = 40
    return waterline.carried_count(obs, prefab) >= safe


def _add_carry(obs, prefab, n):
    if not isinstance(obs, dict) or not prefab or not n:
        return
    inv = obs.get("inventory")
    if not isinstance(inv, dict):
        inv = {}
        obs["inventory"] = inv
    inv[str(prefab)] = int(inv.get(prefab) or 0) + int(n)


def _approach(pos, target, step):
    if not pos:
        return list(target)
    dx = target[0] - pos[0]
    dz = target[2] - pos[2]
    dist = math.hypot(dx, dz)
    if dist <= step or dist < 1e-6:
        return list(target)
    scale = float(step) / dist
    return [pos[0] + dx * scale, 0.0, pos[2] + dz * scale]


def _danger_points(obs):
    """obs 里所有带世界坐标的敌怪/敌怪巢穴 [(x, z), ...]。缺坐标的不猜。"""
    import domain_kb as D
    out = []
    for source in ("nearby", "hostiles", "hostile_nests"):
        rows = obs.get(source) if isinstance(obs, dict) else None
        if not isinstance(rows, (list, tuple)):
            continue
        for unit in rows:
            if not isinstance(unit, dict):
                continue
            if not (D.is_hostile_unit(unit) or D.is_hostile_nest_unit(unit)):
                continue
            xz = skill_pack._as_xz(skill_pack._xyz(unit))
            if xz is not None and xz not in out:
                out.append(xz)
    return out


def _danger_near(obs, limit=10.0):
    """视野里 limit 格内有没有敌怪/敌怪巢穴。只有 dist、没有坐标的也算。"""
    import domain_kb as D
    if not isinstance(obs, dict):
        return False
    try:
        limit = float(limit)
    except (TypeError, ValueError):
        limit = _FLEE_NEAR_RADIUS
    for source in ("nearby", "hostiles", "hostile_nests"):
        rows = obs.get(source)
        if not isinstance(rows, (list, tuple)):
            continue
        for unit in rows:
            if not isinstance(unit, dict):
                continue
            if not (D.is_hostile_unit(unit) or D.is_hostile_nest_unit(unit)):
                continue
            dist = _unit_dist(obs, unit)
            # 读不到距离就按「可能贴脸」处理，回城前多跑一段不亏。
            if dist is None or dist <= limit + 1e-6:
                return True
    return False


def _wall_blocked(walls, cur, dest, now):
    if walls is None or not hasattr(walls, "is_blocked"):
        return False
    try:
        return bool(walls.is_blocked(skill_pack._as_xz(cur), dest, now))
    except Exception:
        return False


def _rotate_about(cur, dest, deg):
    """把 cur->dest 这个向量绕 cur 转 deg 度，长度不变。"""
    xz = skill_pack._as_xz(cur)
    if xz is None or not dest:
        return None
    try:
        dx = float(dest[0]) - xz[0]
        dz = float(dest[2]) - xz[1]
        rad = math.radians(float(deg))
    except (TypeError, ValueError, IndexError):
        return None
    if math.hypot(dx, dz) < 1e-6:
        return None
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    return [xz[0] + dx * cos_a - dz * sin_a, 0.0, xz[1] + dx * sin_a + dz * cos_a]


def _detour_dest(cur, dest, zones, walls, now):
    """禁区挡路时的绕行点。左右 ±60°/±90° 里挑第一个不撞危险也不撞墙的。"""
    if not zones or not dest:
        return None
    cur_xz = skill_pack._as_xz(cur)
    for deg in _DETOUR_ANGLES:
        cand = _rotate_about(cur, dest, deg)
        if cand is None:
            continue
        if skill_pack.point_in_danger(cand, zones):
            continue
        if skill_pack.segment_hits_danger(cur_xz, cand, zones):
            continue
        if _wall_blocked(walls, cur, cand, now):
            continue
        return cand
    return None


def _stat(obs, name):
    if not isinstance(obs, dict):
        return None
    if name == "hp":
        return _num(obs.get("hp", obs.get("health")))
    return _num(obs.get(name))


def _vitals_ready(obs):
    if not isinstance(obs, dict) or not obs:
        return False
    return all(_stat(obs, name) is not None for name, _floor in _REST_FLOOR)


def _below_floor(obs):
    saw = False
    for name, floor in _REST_FLOOR:
        val = _stat(obs, name)
        if val is None:
            continue
        saw = True
        if val < floor:
            return True
    return False


def _stats_key(obs):
    return tuple(_stat(obs, name) for name, _floor in _REST_FLOOR)


class Cerebellum(object):
    def __init__(self, sensory, reflex_shield, hippocampus, registry,
                 move_skill=None, tap_fn=None, coords=None, explorer=None,
                 walls=None, now_fn=None, night_poll_s=0.0, max_night_polls=60,
                 rest_poll_s=0.0, sweep_settle_s=0.0, on_live_sync=None):
        self.sensory = sensory
        self.reflex_shield = reflex_shield
        self.hippocampus = hippocampus
        self.registry = registry
        self.move_skill = move_skill
        self.tap_fn = tap_fn
        self.coords = coords
        self.now_fn = now_fn or time.time
        # 宿主 HUD 的近实时回调。小脑只管喊，节流和落盘由调用方决定。
        self.on_live_sync = on_live_sync if callable(on_live_sync) else None
        self._live_events = []
        self._last_live_hp = None
        self._last_nearby_poll_ts = 0.0
        self._live_dead_noted = False
        self._walk_abort = None
        # 守夜快读的滚动血量基准：两次轮询之间被拍掉的血不能被下一次快读吞掉。
        self._night_prev_hp = None
        # 本夜只升不降的血量峰值。滚动基准会被当前低血覆盖，穿木甲挨猎犬一口
        # 只掉 4 血时单次阈值永远不触发，必须拿峰值算本夜累计掉血。
        self._night_peak_hp = None
        # 夜探中标记：走一半的中断复查只放 R0，绝不从 _walk 里递归回 _night_hold。
        self._night_roam_active = False
        # 本夜原地生火失败/营火消失后不再重复生火，避免整夜反复开面板空耗。
        self._night_campfire_no_build = False
        try:
            self.night_poll_s = float(night_poll_s or 0.0)
        except (TypeError, ValueError):
            self.night_poll_s = 0.0
        try:
            self.max_night_polls = max(1, int(max_night_polls or 60))
        except (TypeError, ValueError):
            self.max_night_polls = 60
        try:
            self.rest_poll_s = float(rest_poll_s or 0.0)
        except (TypeError, ValueError):
            self.rest_poll_s = 0.0
        try:
            self.sweep_settle_s = float(sweep_settle_s or 0.0)
        except (TypeError, ValueError):
            self.sweep_settle_s = 0.0
        self._blacklist = {}
        wood = _skill(registry, "woodcut")
        if explorer is not None:
            self.explorer = explorer
        elif wood is not None and getattr(wood, "explorer", None) is not None:
            self.explorer = wood.explorer
        else:
            self.explorer = skill_pack.MapExplorer()
        if walls is not None:
            self.walls = walls
        elif wood is not None and getattr(wood, "walls", None) is not None:
            self.walls = wood.walls
        else:
            self.walls = skill_pack.BlockedSectorMemory()
        if hippocampus is not None and hasattr(hippocampus, "hydrate_explorer"):
            hippocampus.hydrate_explorer(self.explorer)

    def run_macro(self, tool, args=None):
        """皮层入口。只认 6 个宏名，参数按 JSON args 展开。

        cortex_calls 留给 Step 3 在真正调用 LLM 时累加。一次思考会下发多个宏，这里不计。
        """
        name = str(tool or "")
        fn = getattr(self, name, None) if name in MACRO_NAMES else None
        if fn is None:
            return MacroResult(False, "BLOCKED", "未知宏 %s" % name)
        try:
            return fn(**dict(args or {}))
        except TypeError:
            return MacroResult(False, "BLOCKED", "宏参数不匹配 %s" % name)

    def sweep_nearby(self, obs, radius=8.0, max_picks=4, allow_night=False):
        """路过顺手采。满组 40 立刻停，不占第 2 格；墙后和 8 格外不绕。

        allow_night=True 只给黑夜持火把探图用：拾取前只认 R0，命中 R1（例如
        night_hold）一律忽略，免得顺手采在夜里递归进守夜。
        """
        if not isinstance(obs, dict):
            obs = {}
        wanted = set(waterline.sweep_targets(obs))
        free = _free_slots(obs)
        if free is None or free >= 2:
            wanted.add("log")
        wanted = {name for name in wanted if not _at_safe(obs, name)}
        try:
            radius = float(radius)
        except (TypeError, ValueError):
            radius = 8.0
        try:
            limit = max(0, int(max_picks))
        except (TypeError, ValueError):
            limit = 4
        now = self._now()
        cur = skill_pack._as_xz(obs.get("position"))
        # 敌怪/巢穴 10 格禁区。绝不为了捡木/草踩进蜘蛛网。
        zones = skill_pack.collect_danger_zones(obs)
        rows = []
        for unit in obs.get("nearby") or []:
            if not isinstance(unit, dict):
                continue
            if self._blacklisted(unit, now):
                continue
            dist = _unit_dist(obs, unit)
            if dist is None or dist > radius + 1e-6:
                continue
            pref = _match_wanted(unit, wanted)
            if not pref:
                continue
            xyz = skill_pack._xyz(unit)
            if xyz and zones and (
                skill_pack.point_in_danger(xyz, zones)
                or skill_pack.segment_hits_danger(cur, xyz, zones)
            ):
                continue
            if xyz and self.walls is not None and hasattr(self.walls, "is_blocked"):
                try:
                    if self.walls.is_blocked(cur, xyz, now):
                        continue
                except Exception:
                    pass
            rows.append((dist, pref, unit, xyz))
        rows.sort(key=lambda item: (item[0], str(item[1])))
        swept = {}
        picks = 0
        reflex = None
        aborted = False
        abort_reason = ""
        night_mode = bool(allow_night)
        for _dist, pref, unit, xyz in rows:
            if picks >= limit or pref not in wanted or _at_safe(obs, pref):
                if _at_safe(obs, pref):
                    wanted.discard(pref)
                continue
            # 夜里顺手采只认 R0。night_hold 这类 R1 在这里必须忽略，
            # 否则一次拾取就会递归回守夜，走不动也捡不到。
            reflex = (
                self._check_r0_only(obs) if night_mode
                else self._check_reflex(obs, clock_only=True)
            )
            if reflex is not None:
                break
            if not self._reach(obs, unit, xyz, arrive=1.2):
                abort = self._pop_walk_abort()
                if abort is not None:
                    # 走一半被脊髓截断。反射已经在 _walk 里跑过，这里只带回结果。
                    reflex = abort.get("reflex")
                    aborted = True
                    abort_reason = str(abort.get("reason") or "")
                    break
                continue
            before = waterline.carried_count(obs, pref)
            self._tap_interact()
            if self.sweep_settle_s > 0:
                time.sleep(self.sweep_settle_s)
            self._invalidate()
            fresh = self._observe(force=True)
            live_bag = _has_live_bag(fresh)
            if isinstance(fresh, dict) and fresh:
                obs = self._merge_obs(obs, fresh)
            gain = waterline.carried_count(obs, pref) - before
            if gain <= 0:
                # 真机快照证明没捡到就拉黑。只有离线 mock 或没读到背包时才轻量 +1。
                if self.tap_fn is not None and live_bag:
                    self._blacklist_unit(unit, _BLACKLIST_S)
                    continue
                _add_carry(obs, pref, 1)
                gain = 1
            swept[pref] = swept.get(pref, 0) + gain
            if self.hippocampus is not None:
                self.hippocampus.record_sweep(pref, gain)
            picks += 1
            if _at_safe(obs, pref):
                wanted.discard(pref)
            free_now = _free_slots(obs)
            if free_now is not None and free_now < 2:
                wanted.discard("log")
        return {
            "swept": swept, "picks": picks, "reflex": reflex, "obs": obs,
            "aborted": aborted, "abort_reason": abort_reason,
        }

    def harvest_forest(self, target_logs=None, dig_stumps=True, sweep=True,
                       max_trees=10, auto_explore_steps=2):
        obs = self._observe(force=True)
        if obs.get("scene_kind") != "sandbox":
            return self._finish("harvest_forest", False, "WRONG_SCENE", "砍树只在沙盒", steps=0)
        try:
            loops = max(0, int(max_trees))
        except (TypeError, ValueError):
            loops = 10
        try:
            explore_budget = max(0, int(auto_explore_steps))
        except (TypeError, ValueError):
            explore_budget = 2
        chopped = 0
        fails = 0
        # 连着几棵「砍倒却 0 原木」。只有连到 2 棵才按原来的失败退出，
        # 免得一棵树被松果抢了焦点就把旁边整片活树林丢掉。
        zero_log_streak = 0
        log_gain = 0
        stumps = 0
        last_fail = "NO_TARGET"
        # 白天距夜 >=90s 时连续跳过 2 次表盘截屏，第 3 棵（每 3 棵）必复查。
        clock_skip = 0
        for _i in range(loops):
            # 进门那份 obs 直接复用。原来循环头又 force 读一次，等于每棵树读两遍全量；
            # 砍完一棵已经在上一轮末尾刷过 obs，这里再刷就是纯浪费。
            if obs.get("scene_kind") not in (None, "sandbox"):
                return self._harvest_stop(
                    False, "WRONG_SCENE", "已离开沙盒", chopped, log_gain, stumps, obs,
                )
            clock_only, clock_skip = _harvest_clock_only(obs, chopped, clock_skip)
            reflex = self._check_reflex(obs, clock_only=clock_only)
            if reflex is not None:
                return self._harvest_stop(
                    False, "REFLEX", _reflex_text(reflex), chopped, log_gain, stumps,
                    obs, reflex=reflex,
                )
            free = _free_slots(obs)
            if free is not None and free <= 2:
                return self._harvest_stop(
                    True, "BAG_FULL", "背包空格 %s≤2" % int(free),
                    chopped, log_gain, stumps, obs,
                )
            carried = waterline.carried_count(obs, "log")
            if target_logs is not None and carried >= _as_target(target_logs):
                return self._harvest_stop(
                    True, "BATCH_REACHED", "随身圆木 %s 达到本批" % carried,
                    chopped, log_gain, stumps, obs,
                )
            if not _has_axe(obs):
                if not self._try_recraft_axe(obs):
                    return self._harvest_stop(
                        False, "NO_TOOL", "没有斧，树枝或燧石不够续造",
                        chopped, log_gain, stumps, obs,
                    )
                obs = self._observe(force=True) or obs
                if not _has_axe(obs):
                    _add_carry(obs, "axe", 1)
            if sweep:
                got = self.sweep_nearby(obs, radius=8.0, max_picks=3)
                stop = _got_stop(got)
                if stop is not None:
                    return self._harvest_stop(
                        False, stop, _got_summary(got),
                        chopped, log_gain, stumps, got.get("obs") or obs,
                        reflex=got.get("reflex"),
                    )
                obs = got.get("obs") or obs
                free = _free_slots(obs)
                if free is not None and free <= 2:
                    return self._harvest_stop(
                        True, "BAG_FULL", "顺手采后背包空格≤2",
                        chopped, log_gain, stumps, obs,
                    )
                carried = waterline.carried_count(obs, "log")
                if target_logs is not None and carried >= _as_target(target_logs):
                    return self._harvest_stop(
                        True, "BATCH_REACHED", "顺手捡木达到本批",
                        chopped, log_gain, stumps, obs,
                    )
            trees = obs.get("choppable_trees") or []
            if not isinstance(trees, list) or not trees:
                # 0-token 判空：先把这片安全树桩（新旧都算）一次换铲清光，再清掉
                # 26 格内的旧林锚点，然后自己开图找新林，不把空林子交回大模型。
                dug, gain, reflex = self._batch_dig_stumps(obs, target_logs, dig_stumps)
                stumps += dug
                log_gain += gain
                if reflex is not None:
                    return self._harvest_stop(
                        False, _reflex_stop(reflex), _reflex_text(reflex),
                        chopped, log_gain, stumps, obs, reflex=reflex,
                    )
                if dug:
                    obs = self._observe(force=True) or obs
                    free = _free_slots(obs)
                    if free is not None and free <= 2:
                        return self._harvest_stop(
                            True, "BAG_FULL", "批挖树桩后背包空格≤2",
                            chopped, log_gain, stumps, obs,
                        )
                    carried = waterline.carried_count(obs, "log")
                    if target_logs is not None and carried >= _as_target(target_logs):
                        return self._harvest_stop(
                            True, "BATCH_REACHED", "批挖树桩后随身圆木达到本批",
                            chopped, log_gain, stumps, obs,
                        )
                self._clear_empty_forest(obs.get("position"))
                while explore_budget > 0 and self._can_auto_explore(obs, target_logs):
                    explore_budget -= 1
                    moved = self._step_frontier(obs)
                    abort = self._pop_walk_abort()
                    if abort is not None:
                        # 走一半被脊髓截断：反射已经跑过，立刻交回上层。
                        self._sync_explorer()
                        return self._finish_walk_abort(
                            "harvest_forest", abort, steps=chopped,
                            delta={"log": log_gain, "trees": chopped,
                                   "stumps_dug": stumps},
                        )
                    self._sync_explorer()
                    obs = self._observe(force=True) or obs
                    reflex = self._check_reflex(obs, clock_only=True)
                    if reflex is not None:
                        return self._harvest_stop(
                            False, "REFLEX", _reflex_text(reflex),
                            chopped, log_gain, stumps, obs, reflex=reflex,
                        )
                    trees = obs.get("choppable_trees") or []
                    n_trees = len(trees) if isinstance(trees, list) else 0
                    if self.hippocampus is not None and n_trees:
                        self.hippocampus.record_forest(
                            obs.get("position"), n_trees, now=self._now(),
                        )
                    if self.explorer is not None:
                        self.explorer.mark_pos(obs.get("position"), n_trees)
                    self._sync_explorer()
                    free = _free_slots(obs)
                    if free is not None and free <= 2:
                        return self._harvest_stop(
                            True, "BAG_FULL", "探图时背包空格≤2",
                            chopped, log_gain, stumps, obs,
                        )
                    carried = waterline.carried_count(obs, "log")
                    if target_logs is not None and carried >= _as_target(target_logs):
                        return self._harvest_stop(
                            True, "BATCH_REACHED", "探图时随身圆木达到本批",
                            chopped, log_gain, stumps, obs,
                        )
                    if sweep:
                        got = self.sweep_nearby(
                            obs, radius=8.0, max_picks=_EXPLORE_SWEEP_PICKS,
                        )
                        stop = _got_stop(got)
                        if stop is not None:
                            return self._harvest_stop(
                                False, stop, _got_summary(got),
                                chopped, log_gain, stumps, got.get("obs") or obs,
                                reflex=got.get("reflex"),
                            )
                        obs = got.get("obs") or obs
                        trees = obs.get("choppable_trees") or []
                        if isinstance(trees, list) and trees:
                            # 顺手采完视野里已经有活树：直接接着砍，不退回大模型。
                            break
                    if n_trees > 0:
                        # 本地视野已经出现活树：直接接着砍，不退回大模型。
                        break
                    if not moved:
                        break
                trees = obs.get("choppable_trees") or []
                if not isinstance(trees, list) or not trees:
                    return self._harvest_stop(
                        chopped > 0, "NO_TARGET", "附近没有可砍的活树",
                        chopped, log_gain, stumps, obs,
                    )
            wood = _skill(self.registry, "woodcut")
            # 批砍时斧头不离手：树桩留给一次换铲的批挖，不在每棵树中间切铲。
            result = _call_chop(wood, obs, dig_stump=False)
            if _code(result) == "UNDER_ATTACK":
                # 5×5 连砍期间被啃掉一截血：先把这次掉血同步进观测，再当场跑脊髓。
                # 命中就撤回家园/停手，绝不再去试砍第二棵树。
                obs = self._sync_attack(result, obs)
                reflex = self._check_reflex(obs, clock_only=True)
                return self._harvest_stop(
                    False, _reflex_stop(reflex) if reflex is not None else "REFLEX",
                    _reflex_text(reflex) or _reason(result),
                    chopped, log_gain, stumps, obs, reflex=reflex,
                )
            chop_delta = _delta(result)
            if _ok(result) and ("roam_dist" in chop_delta or "trees_found" in chop_delta):
                # 漫游寻林是成功推进，不是砍树失败。拿旧 obs 复读一次漫游就会
                # 直接 BLOCKED，所以先换一份新观测再继续找树，不累加 fails。
                self._sync_explorer()
                obs = self._observe(force=True) or obs
                continue
            if self._chop_succeeded(result):
                fails = 0
                zero_log_streak = 0
                chopped += 1
                gain, dug = self._note_chop(result, dig_stumps)
                log_gain += gain
                stumps += dug
                seen = len(trees)
                if self.hippocampus is not None:
                    self.hippocampus.record_forest(
                        obs.get("position"), max(seen, 2), now=self._now(),
                    )
                self._sync_explorer()
                obs = self._refresh_harvest_obs(obs)
                if self._axe_dead_and_dry(obs, target_logs, chopped):
                    return self._harvest_stop(
                        False, "NO_TOOL", "斧断且没有续造原料",
                        chopped, log_gain, stumps, obs,
                    )
                continue
            fails += 1
            last_fail = _map_stop(_code(result)) or "BLOCKED"
            self._sync_explorer()
            if _zero_wood(result):
                zero_log_streak += 1
                if zero_log_streak < 2:
                    # 树倒了、原木被松果/树桩抢了焦点：先刷一次视野把倒下的树换掉，
                    # 旁边还有活树就接着砍下一棵，不为一棵 0 木收队。
                    obs = self._observe(force=True) or obs
                    trees_left = obs.get("choppable_trees")
                    if isinstance(trees_left, list) and trees_left:
                        continue
            else:
                zero_log_streak = 0
            if fails >= 2:
                # 批砍模式斧头不离手，树桩全堆到最后。连着两棵砍不成也要先把
                # 身边的安全树桩清掉再收尾，别白丢一地能挖出原木的树桩。
                stumps_here = obs.get("diggable_stumps") if isinstance(obs, dict) else None
                if dig_stumps and (chopped > 0 or stumps_here):
                    dug, gain, reflex = self._batch_dig_stumps(
                        obs, target_logs, dig_stumps,
                    )
                    stumps += dug
                    log_gain += gain
                    if reflex is not None:
                        return self._harvest_stop(
                            False, _reflex_stop(reflex), _reflex_text(reflex),
                            chopped, log_gain, stumps, obs, reflex=reflex,
                        )
                return self._harvest_stop(
                    False, last_fail, _reason(result) or "连续砍树失败",
                    chopped, log_gain, stumps, obs,
                )
        if chopped:
            # 正常收尾前把这批砍倒的树桩一次换铲清光，别留一地树桩给下一轮。
            if dig_stumps:
                dug, gain, reflex = self._batch_dig_stumps(obs, target_logs, dig_stumps)
                stumps += dug
                log_gain += gain
                if reflex is not None:
                    return self._harvest_stop(
                        False, _reflex_stop(reflex), _reflex_text(reflex),
                        chopped, log_gain, stumps, obs, reflex=reflex,
                    )
            return self._harvest_stop(
                True, "DONE", "砍完本轮 %s 棵" % chopped, chopped, log_gain, stumps, obs,
            )
        return self._harvest_stop(
            False, last_fail, "没有砍到树", chopped, log_gain, stumps, obs,
        )

    def _can_auto_explore(self, obs, target_logs):
        """还有没有余力自己开图：有移动技能、还有斧、背包不挤、本批没达标。"""
        if self.move_skill is None or not _has_axe(obs):
            return False
        free = _free_slots(obs)
        if free is not None and free <= 2:
            return False
        if target_logs is not None and (
            waterline.carried_count(obs, "log") >= _as_target(target_logs)
        ):
            return False
        return True

    def _clear_empty_forest(self, pos):
        """砍空的林子不留锚点：海马体与探图器一起清，防 sync_from_explorer 复活。"""
        if self.hippocampus is not None:
            self.hippocampus.record_forest(pos, 0, now=self._now())
        explorer = getattr(self, "explorer", None)
        fn = getattr(explorer, "clear_forests_near", None) if explorer is not None else None
        if callable(fn):
            try:
                fn(pos, radius=26.0)
            except Exception:
                pass

    def _batch_dig_stumps(self, obs, target_logs, dig_stumps):
        """一次换铲清光视野里的安全新旧树桩。返回 (挖了几个, 圆木增量, 反射)。"""
        if not dig_stumps or not isinstance(obs, dict):
            return 0, 0, None
        wood = _skill(self.registry, "woodcut")
        fn = getattr(wood, "dig_nearby_stumps", None) if wood is not None else None
        if not callable(fn):
            return 0, 0, None
        if not _has_shovel(obs):
            return 0, 0, None
        stumps = obs.get("diggable_stumps")
        if not (isinstance(stumps, list) and stumps):
            return 0, 0, None

        def stop_fn():
            free = _free_slots(obs)
            if free is not None and free <= 2:
                return "BAG_FULL"
            if target_logs is not None and (
                waterline.carried_count(obs, "log") >= _as_target(target_logs)
            ):
                return "BATCH_REACHED"
            return None

        try:
            got = fn(
                snap=obs,
                reflex_check_fn=lambda: self._check_reflex(obs, clock_only=True),
                stop_check_fn=stop_fn,
            )
        except TypeError:
            try:
                got = fn(obs)
            except Exception:
                got = None
        except Exception:
            got = None
        delta = _delta(got)
        try:
            dug = max(0, int(delta.get("stumps_dug") or 0))
        except (TypeError, ValueError):
            dug = 0
        try:
            gain = max(0, int(delta.get("log") or 0))
        except (TypeError, ValueError):
            gain = 0
        act = delta.get("reflex")
        if dug and self.hippocampus is not None and hasattr(self.hippocampus, "add_stat"):
            self.hippocampus.add_stat("stumps_dug", dug)
        return dug, gain, act

    def explore_and_replenish(self, mode="forest", focus=None, max_steps=8, sweep_radius=8.0,
                              min_steps=0):
        obs = self._observe(force=True)
        if obs.get("scene_kind") != "sandbox":
            return self._finish("explore_and_replenish", False, "WRONG_SCENE", "探图只在沙盒")
        try:
            loops = max(0, int(max_steps))
        except (TypeError, ValueError):
            loops = 8
        try:
            min_walk = max(0, int(min_steps or 0))
        except (TypeError, ValueError):
            min_walk = 0
        min_walk = min(min_walk, loops)
        mode = str(mode or "forest")
        try:
            base_radius = float(sweep_radius)
        except (TypeError, ValueError):
            base_radius = 8.0
        # 探林保持调用方半径（默认 8）。专程补货先扫开到至少 24 格，别放过视野里的料。
        pick_radius = max(base_radius, 24.0) if mode == "replenish" else base_radius
        steps = 0
        if mode == "replenish":
            reflex = self._check_reflex(obs, clock_only=True)
            if reflex is not None:
                return self._finish(
                    "explore_and_replenish", False, "REFLEX", _reflex_text(reflex),
                    reflex=reflex, steps=steps,
                )
            got = self.sweep_nearby(obs, radius=pick_radius, max_picks=6)
            stop = _got_stop(got)
            if stop is not None:
                return self._finish(
                    "explore_and_replenish", False, stop, _got_summary(got),
                    reflex=got.get("reflex"), steps=steps,
                )
            obs = got.get("obs") or obs
            done, text = self._explore_done(obs, mode, focus)
            if done:
                return self._finish("explore_and_replenish", True, "DONE", text, steps=steps)
        for _i in range(loops):
            obs = self._observe(force=True) or obs
            reflex = self._check_reflex(obs, clock_only=True)
            if reflex is not None:
                return self._finish(
                    "explore_and_replenish", False, "REFLEX", _reflex_text(reflex),
                    reflex=reflex, steps=steps,
                )
            # 隔海对岸的树走不过去：forest 先强制探出 min_steps 步离开原海岸，
            # 别在 steps=0 原地数到对岸树就 DONE，下一轮又原地撞海。
            if not (mode == "forest" and steps < min_walk):
                done, text = self._explore_done(obs, mode, focus)
                if done:
                    return self._finish("explore_and_replenish", True, "DONE", text, steps=steps)
            moved = self._step_frontier(obs)
            abort = self._pop_walk_abort()
            if abort is not None:
                # 走一半被猎犬/掉血截断：反射已跑过，立刻交回上层，不再探下一步。
                self._sync_explorer()
                return self._finish_walk_abort(
                    "explore_and_replenish", abort, steps=steps,
                )
            self._sync_explorer()
            obs = self._observe(force=True) or obs
            steps += 1
            reflex = self._check_reflex(obs, clock_only=True)
            if reflex is not None:
                return self._finish(
                    "explore_and_replenish", False, "REFLEX", _reflex_text(reflex),
                    reflex=reflex, steps=steps,
                )
            step_picks = 6 if mode == "replenish" else 5
            got = self.sweep_nearby(obs, radius=pick_radius, max_picks=step_picks)
            stop = _got_stop(got)
            if stop is not None:
                return self._finish(
                    "explore_and_replenish", False, stop, _got_summary(got),
                    reflex=got.get("reflex"), steps=steps,
                )
            obs = got.get("obs") or obs
            # 只登记安全活树林。全在敌怪/巢穴 10 格禁区里时按 0 棵处理，
            # 绝不把危险蜘蛛林记成地标，皮层也就不会反复被骗来砍同一片。
            n_trees = self._safe_tree_count(obs)
            if self.hippocampus is not None:
                self.hippocampus.record_forest(obs.get("position"), n_trees, now=self._now())
            if self.explorer is not None:
                self.explorer.mark_pos(obs.get("position"), n_trees)
            self._sync_explorer()
            if not (mode == "forest" and steps < min_walk):
                done, text = self._explore_done(obs, mode, focus)
                if done:
                    return self._finish("explore_and_replenish", True, "DONE", text, steps=steps)
            free = _free_slots(obs)
            if free is not None and free <= 2:
                return self._finish(
                    "explore_and_replenish", True, "BAG_FULL", "探图时背包空格≤2",
                    steps=steps,
                )
            if not moved:
                return self._finish(
                    "explore_and_replenish", False, "BLOCKED", "前沿被墙堵住",
                    steps=steps,
                )
        if mode == "replenish":
            return self._finish(
                "explore_and_replenish", False, "WATERLINE_LOW", "步数用尽仍未补齐",
                steps=steps,
            )
        return self._finish(
            "explore_and_replenish", False, "NO_TARGET", "没找到活树林", steps=steps,
        )

    def goto_landmark(self, xy, sweep=True, max_steps=10):
        obs = self._observe(force=True)
        scene = obs.get("scene_kind")
        if scene and scene != "sandbox":
            return self._finish("goto_landmark", False, "WRONG_SCENE", "不在沙盒")
        target = _landmark_xyz(xy)
        if target is None:
            return self._finish("goto_landmark", False, "NO_TARGET", "没有地标坐标")
        try:
            loops = max(1, int(max_steps or 1))
        except (TypeError, ValueError):
            loops = 10
        steps = 0
        for _i in range(loops):
            reflex = self._check_reflex(obs, clock_only=True)
            if reflex is not None:
                return self._finish(
                    "goto_landmark", False, "REFLEX", _reflex_text(reflex),
                    reflex=reflex, steps=steps,
                )
            pos = skill_pack._xyz_pos(obs.get("position"))
            dist = skill_pack._xz_dist(pos, target)
            if dist is not None and dist <= _ARRIVE_LANDMARK:
                return self._finish(
                    "goto_landmark", True, "DONE", "到达地标 %.1f" % dist,
                    delta={"dist": round(dist, 2)}, steps=steps,
                )
            dest = _approach(pos, target, _SEGMENT)
            # 直线撞进敌怪/巢穴禁区就绕。左右各 ±60°/±90° 找一个干净落点，
            # 一个都没有就安全停下，绝不从蜘蛛巢正中间走过去。
            zones = skill_pack.collect_danger_zones(obs)
            if zones and (
                skill_pack.point_in_danger(dest, zones)
                or skill_pack.segment_hits_danger(
                    skill_pack._as_xz(obs.get("position")), dest, zones)
            ):
                detour = _detour_dest(
                    obs.get("position"), dest, zones, self.walls, self._now(),
                )
                if detour is None:
                    return self._finish(
                        "goto_landmark", False, "BLOCKED",
                        "去地标的路被敌怪/巢穴禁区堵住，安全停下", steps=steps,
                    )
                dest = detour
            walked = self._walk(obs, dest, arrive=1.6, max_steps=6)
            steps += 1
            abort = self._pop_walk_abort()
            if abort is not None:
                return self._finish_walk_abort(
                    "goto_landmark", abort, steps=steps,
                )
            if _off_route(walked):
                self._note_wall(obs.get("position"), dest)
                return self._finish(
                    "goto_landmark", False, "BLOCKED", "去地标撞墙", steps=steps,
                )
            self._land(obs, walked, dest)
            if sweep:
                got = self.sweep_nearby(obs, radius=8.0, max_picks=3)
                stop = _got_stop(got)
                if stop is not None:
                    return self._finish(
                        "goto_landmark", False, stop, _got_summary(got),
                        reflex=got.get("reflex"), steps=steps,
                    )
                obs = got.get("obs") or obs
            obs = self._observe(force=True) or obs
        pos = skill_pack._xyz_pos(obs.get("position"))
        dist = skill_pack._xz_dist(pos, target)
        if dist is not None and dist <= _ARRIVE_LANDMARK:
            return self._finish(
                "goto_landmark", True, "DONE", "到达地标 %.1f" % dist, steps=steps,
            )
        return self._finish("goto_landmark", False, "BLOCKED", "步数用尽未到地标", steps=steps)

    def craft_gear(self, items):
        obs = self._observe(force=True)
        made = {}
        for raw in items or []:
            name = str(raw or "")
            if name not in _CRAFTABLE:
                return self._finish(
                    "craft_gear", False, "NO_TOOL", "不允许制造 %s" % name,
                    delta={"crafted": made},
                )
            reflex = self._check_reflex(obs, clock_only=True)
            if reflex is not None:
                return self._finish(
                    "craft_gear", False, "REFLEX", _reflex_text(reflex),
                    delta={"crafted": made}, reflex=reflex,
                )
            if not self._craft_one(name, obs):
                return self._finish(
                    "craft_gear", False, "NO_TOOL", "造 %s 失败" % name,
                    delta={"crafted": made},
                )
            made[name] = made.get(name, 0) + 1
            obs = self._observe(force=True) or obs
            if name == "torch" and _phase_of(obs) not in ("night", "imminent_night"):
                # 手游制造完会自动装备火把。白天/黄昏造完立刻切回斧头，别空烧耐久。
                self._sheath_torch(obs, force_refresh=False)
            if name == "armorwood":
                # 造完木甲自动穿上（手游多数会自己穿，没穿就补一次）。失败静默。
                self._wear_body_armor(obs)
        return self._finish("craft_gear", True, "DONE", "制造完成", delta={"crafted": made})

    def mine_boulders(self, target_gold=4, target_rocks=6, max_rocks=6,
                      prefer_gold=True):
        """沙盒采金矿/石矿。缺镐先顺手造，视野没矿就前沿探路找矿区。

        优先级与 MineRockSkill 一致：金矿 rock2 先挖。累计口径是「随身 + 仓库」，
        因为家园造科学机器会直接扣仓里的金块和石头。
        """
        obs = self._observe(force=True)
        if obs.get("scene_kind") != "sandbox":
            return self._finish(
                "mine_boulders", False, "WRONG_SCENE", "采矿只在沙盒",
            )
        try:
            want_gold = max(1, int(target_gold))
        except (TypeError, ValueError):
            want_gold = 4
        try:
            want_rocks = max(1, int(target_rocks))
        except (TypeError, ValueError):
            want_rocks = 6
        try:
            limit = max(1, int(max_rocks))
        except (TypeError, ValueError):
            limit = 6
        prefer_gold = bool(prefer_gold)
        skill = _skill(self.registry, "mine_rock")
        if skill is None:
            return self._finish(
                "mine_boulders", False, "NO_TOOL", "没有注册 mine_rock 技能",
            )
        mined = 0
        walked = 0
        misses = 0
        totals = _mine_totals(obs)
        if not _owns(obs, _PICKAXES):
            # 缺镐：草枝燧够就先造一把，省一趟回城。
            have_twigs = waterline.carried_count(obs, "twigs")
            have_flint = waterline.carried_count(obs, "flint")
            if have_twigs < _PICKAXE_MATS["twigs"] or have_flint < _PICKAXE_MATS["flint"]:
                return self._finish(
                    "mine_boulders", False, "NO_TOOL",
                    "没有鹤嘴锄，树枝(%s)/燧石(%s)也不够造" % (have_twigs, have_flint),
                    delta={"goldnugget": totals["goldnugget"],
                           "rocks": totals["rocks"]},
                )
            reflex = self._check_reflex(obs, clock_only=True)
            if reflex is not None:
                return self._finish(
                    "mine_boulders", False, _reflex_stop(reflex),
                    _reflex_text(reflex), reflex=reflex,
                )
            if not self._craft_one("pickaxe", obs):
                return self._finish(
                    "mine_boulders", False, "NO_TOOL", "造鹤嘴锄失败",
                )
            obs = self._observe(force=True) or obs
            if not _owns(obs, _PICKAXES):
                return self._finish(
                    "mine_boulders", False, "NO_TOOL", "造完鹤嘴锄仍读不到镐",
                )
        while mined < limit:
            totals = _mine_totals(obs)
            if (totals["goldnugget"] >= want_gold
                    and totals["rocks"] >= want_rocks):
                break
            free = _free_slots(obs)
            if free is not None and free <= _MINE_FREE_FLOOR:
                return self._finish(
                    "mine_boulders", True, "BAG_FULL",
                    "背包空格 %s≤%s" % (int(free), _MINE_FREE_FLOOR),
                    delta={"goldnugget": totals["goldnugget"],
                           "rocks": totals["rocks"], "mined": mined,
                           "walked": walked},
                )
            rocks = skill_pack.safe_mineable_rocks(obs, prefer_gold=prefer_gold)
            if not rocks:
                # 视野没有安全矿石：前沿探路找矿区，找到就立刻开挖。
                found = False
                for _seg in range(_MINE_ROAM_SEGMENTS):
                    reflex = self._check_reflex(obs, clock_only=True)
                    if reflex is not None:
                        return self._finish(
                            "mine_boulders", False, _reflex_stop(reflex),
                            _reflex_text(reflex), reflex=reflex,
                            delta={"mined": mined, "walked": walked},
                        )
                    if not self._step_frontier(obs, max_attempts=1, max_steps=6):
                        abort = self._pop_walk_abort()
                        if abort is not None:
                            return self._finish_walk_abort(
                                "mine_boulders", abort,
                                delta={"mined": mined, "walked": walked},
                            )
                        break
                    walked += 1
                    obs = self._observe(force=True) or obs
                    trees = obs.get("choppable_trees") or []
                    if self.hippocampus is not None and trees:
                        # 找矿路上顺手记下林区锚点，回程砍树不用重新找林。
                        self.hippocampus.record_forest(
                            obs.get("position"), len(trees), now=self._now(),
                        )
                    if skill_pack.safe_mineable_rocks(obs, prefer_gold=prefer_gold):
                        found = True
                        break
                if not found:
                    rocks = skill_pack.safe_mineable_rocks(
                        obs, prefer_gold=prefer_gold)
                    if not rocks:
                        totals = _mine_totals(obs)
                        return self._finish(
                            "mine_boulders", False, "NO_TARGET",
                            "附近没有可安全开采的矿石，探图也没找到",
                            delta={"goldnugget": totals["goldnugget"],
                                   "rocks": totals["rocks"], "mined": mined,
                                   "walked": walked},
                        )
            reflex = self._check_reflex(obs, clock_only=True)
            if reflex is not None:
                return self._finish(
                    "mine_boulders", False, _reflex_stop(reflex),
                    _reflex_text(reflex), reflex=reflex,
                    delta={"mined": mined, "walked": walked},
                )
            got = _call(
                skill, "execute", snap=obs, prefer_gold=prefer_gold,
                abort_fn=self._mine_abort_fn(obs),
            )
            if not _ok(got):
                stop = _map_stop(_code(got))
                totals = _mine_totals(obs)
                if stop == "NO_TARGET" and misses < 2:
                    # 目标矿被抢/消失：重读视野再找。连丢两次就交回上层，不空转。
                    misses += 1
                    obs = self._observe(force=True) or obs
                    continue
                return self._finish(
                    "mine_boulders", False, stop,
                    _reason(got) or "挖矿失败",
                    reflex=getattr(got, "reflex", None),
                    delta={"goldnugget": totals["goldnugget"],
                           "rocks": totals["rocks"], "mined": mined,
                           "walked": walked},
                )
            mined += 1
            misses = 0
            obs = self._observe(force=True) or obs
        totals = _mine_totals(obs)
        return self._finish(
            "mine_boulders", True, "DONE",
            "采矿 %d 趟：金块%d 石头%d" % (mined, totals["goldnugget"], totals["rocks"]),
            delta={"goldnugget": totals["goldnugget"], "rocks": totals["rocks"],
                   "mined": mined, "walked": walked},
        )

    def _mine_abort_fn(self, obs):
        """挥镐间隙的极速复查。命中 R0/R1 就让挖矿当场停，反射已经执行过。"""
        base = dict(obs) if isinstance(obs, dict) else {}

        def _check():
            snap = dict(base)
            fresh = self._read_fast()
            if isinstance(fresh, dict):
                for key, val in fresh.items():
                    if val is not None:
                        snap[key] = val
            return self._check_reflex(snap, clock_only=True)

        return _check

    def build_science(self, building="researchlab"):
        """家园造科学机器并落地。幂等：已有机器就直接成功。"""
        obs = self._observe(force=True)
        if obs.get("scene_kind") != "home":
            return self._finish(
                "build_science", False, "WRONG_SCENE", "科学机器只在家园造",
            )
        # 家园主背包懒加载：先开合一次，别拿半份快照判材料。
        obs = self._wake_home_bag(obs)
        prefab = str(building or "researchlab")
        skill = _skill(self.registry, "place_building")
        if skill is None:
            return self._finish(
                "build_science", False, "NO_TOOL", "没有注册 place_building 技能",
            )
        got = _call(skill, "execute", snap=obs, prefab=prefab)
        if not _ok(got):
            return self._finish(
                "build_science", False, _map_stop(_code(got)),
                _reason(got) or "科学机器没造出来", delta=_delta(got),
            )
        if self.hippocampus is not None and hasattr(self.hippocampus, "mark_science_built"):
            self.hippocampus.mark_science_built(True)
        delta = _delta(got)
        return self._finish(
            "build_science", True, "DONE",
            _reason(got) or ("%s 已落地" % prefab), delta=delta,
        )

    def compress_logs(self, max_boards=20):
        """家园把原木压成木板（1 板 = 4 原木，10 板/格 = 40 原木/格）后立刻存板。

        压完绝不留木板在背包：下一步就是出门砍树，木板必须进仓库。
        """
        obs = self._observe(force=True)
        if obs.get("scene_kind") != "home":
            return self._finish(
                "compress_logs", False, "WRONG_SCENE", "木板只在家园压",
            )
        skill = _skill(self.registry, "compress_logs")
        if skill is None:
            return self._finish(
                "compress_logs", False, "NO_TOOL", "没有注册 compress_logs 技能",
            )
        batch = _num(max_boards)
        try:
            batch = max(1, int(batch if batch is not None else 20))
        except (TypeError, ValueError):
            batch = 20
        got = _call(skill, "execute", snap=obs, max_batch=batch, keep_logs=40)
        if not _ok(got):
            return self._finish(
                "compress_logs", False, _map_stop(_code(got)),
                _reason(got) or "原木没压成木板", delta=_delta(got),
            )
        made = max(0, int(_num(_delta(got).get("boards_crafted"), 0) or 0))
        deposited = 0
        hydrated = False
        if made > 0:
            got_dep = self._deposit_boards(obs)
            deposited = self._boards_deposit_actual(got_dep)
            # 压板让仓库原木真的减少：只有开过仓库面板（水合）才允许落这个减少。
            hydrated = self._panel_hydrated(got_dep)
        obs = self._observe(force=True) or obs
        self._sync_warehouse_slots(obs, allow_decrease=hydrated)
        return self._finish(
            "compress_logs", True, "DONE",
            "压木板 %s 块并入库 %s 块" % (made, deposited),
            delta={
                "boards_crafted": made,
                "logs_consumed": made * 4,
                "boards_deposited": deposited,
            },
            steps=1,
        )

    def gather_upgrade_materials(self, targets=None, max_steps=16):
        """沙盒按升级清单逐项收集。targets 是 {prefab: 想要的数量}。

        - 只看背包 + 仓库已有数（仓库为 None 时只算背包），已有够的绝不多采。
        - 每步先跑完整脊髓反射：R0 逃跑 / R1 黑夜守夜 / R2 垂危一律立刻止损。
        - 背包满且未达标目标一件也叠不进去时返回 BAG_FULL，不空转。
        - 同一目标连挂 3 次就跳过换下一个；全都没路可走返回 NO_TARGET。
        """
        obs = self._observe(force=True)
        if obs.get("scene_kind") != "sandbox":
            return self._finish(
                "gather_upgrade_materials", False, "WRONG_SCENE",
                "升级料只在沙盒收集",
            )
        want = {}
        raw_targets = targets if isinstance(targets, dict) else {}
        for key, val in raw_targets.items():
            prefab = str(key or "").strip()
            if not prefab:
                continue
            try:
                need = int(val)
            except (TypeError, ValueError):
                need = 0
            if need > 0:
                want[prefab] = need
        if not want:
            return self._finish(
                "gather_upgrade_materials", True, "DONE", "没有要收集的升级料",
                delta={"collected": {}, "remaining": {}}, steps=0,
            )
        try:
            loops = max(0, int(max_steps))
        except (TypeError, ValueError):
            loops = 16
        start_have = {p: self._upgrade_have(obs, p) for p in want}
        fails = {}
        skipped = {}
        steps = 0
        for _i in range(loops):
            obs = self._observe(force=True) or obs
            # 1. 完整反射：命中就按既有规则止损，绝不在反射之后继续派技能。
            reflex = self._check_reflex(obs, clock_only=True)
            if reflex is not None:
                return self._finish(
                    "gather_upgrade_materials", False, "REFLEX", _reflex_text(reflex),
                    reflex=reflex,
                    delta=self._upgrade_delta(obs, want, start_have), steps=steps,
                )
            have = {p: self._upgrade_have(obs, p) for p in want}
            remaining = {p: want[p] - have[p] for p in want if have[p] < want[p]}
            # 2. 全部达标立刻收工。放在满包判定之前：料齐了就别报 BAG_FULL。
            if not remaining:
                return self._finish(
                    "gather_upgrade_materials", True, "DONE",
                    "升级料已齐：%s" % _counts_text(want),
                    delta={"collected": self._upgrade_collected(have, start_have),
                           "remaining": {}},
                    steps=steps,
                )
            # 3. 背包满：未达标目标一件可叠加的堆都没有就停，省得白跑。
            free = _free_slots(obs)
            if free is not None and free <= 0:
                stackable = any(
                    waterline.carried_count(obs, p) > 0 for p in remaining
                )
                if not stackable:
                    return self._finish(
                        "gather_upgrade_materials", False, "BAG_FULL",
                        "背包已满，升级料没处放",
                        delta=self._upgrade_delta(obs, want, start_have),
                        steps=steps,
                    )
            # 4. 按目标映射派技能。跳过的目标不再试，换下一个未达标目标。
            prefab = None
            for name in want:
                if name in remaining and not skipped.get(name):
                    prefab = name
                    break
            if prefab is None:
                return self._finish(
                    "gather_upgrade_materials", False, "NO_TARGET",
                    "升级料找不到：%s" % _counts_text(remaining),
                    delta=self._upgrade_delta(obs, want, start_have), steps=steps,
                )
            skill_name = UPGRADE_TARGET_SKILLS.get(prefab)
            skill = _skill(self.registry, skill_name) if skill_name else None
            if skill is None:
                # 没注册对应技能算彻底没路：直接跳过这个目标。
                fails[prefab] = _UPGRADE_FAIL_SKIP
                skipped[prefab] = True
                continue
            got = _call(skill, "execute", snap=obs)
            steps += 1
            act = got.get("reflex") if isinstance(got, dict) else getattr(got, "reflex", None)
            if act is not None:
                return self._finish(
                    "gather_upgrade_materials", False, "REFLEX", _reflex_text(act),
                    reflex=act,
                    delta=self._upgrade_delta(obs, want, start_have), steps=steps,
                )
            if _ok(got):
                fails[prefab] = 0
                obs = self._observe(force=True) or obs
                continue
            count = fails.get(prefab, 0) + 1
            fails[prefab] = count
            if count >= _UPGRADE_FAIL_SKIP:
                skipped[prefab] = True
        obs = self._observe(force=True) or obs
        have = {p: self._upgrade_have(obs, p) for p in want}
        remaining = {p: want[p] - have[p] for p in want if have[p] < want[p]}
        if not remaining:
            return self._finish(
                "gather_upgrade_materials", True, "DONE",
                "升级料已齐：%s" % _counts_text(want),
                delta={"collected": self._upgrade_collected(have, start_have),
                       "remaining": {}},
                steps=steps,
            )
        return self._finish(
            "gather_upgrade_materials", False, "NO_TARGET",
            "步数用尽仍有升级料没集齐：%s" % _counts_text(remaining),
            delta={"collected": self._upgrade_collected(have, start_have),
                   "remaining": remaining},
            steps=steps,
        )

    @staticmethod
    def _upgrade_have(obs, prefab):
        """已有数 = 背包 + 仓库。仓库懒加载为 None 时只算背包。"""
        n = waterline.carried_count(obs, prefab)
        if isinstance(obs, dict) and isinstance(obs.get("warehouse"), dict):
            n += _house_count(obs, prefab)
        return n

    @staticmethod
    def _upgrade_collected(have, start_have):
        """本轮新采到的数量（仓库已有数不计入 delta）。"""
        return {
            p: have[p] - start_have[p]
            for p in have if have[p] > start_have.get(p, 0)
        }

    def _upgrade_delta(self, obs, want, start_have):
        have = {p: self._upgrade_have(obs, p) for p in want}
        remaining = {p: want[p] - have[p] for p in want if have[p] < want[p]}
        return {
            "collected": self._upgrade_collected(have, start_have),
            "remaining": remaining,
        }

    def upgrade_warehouse(self):
        """家园仓库/家园升星。容量没涨就不算成功，绝不假报。"""
        obs = self._observe(force=True)
        if obs.get("scene_kind") != "home":
            return self._finish(
                "upgrade_warehouse", False, "WRONG_SCENE", "仓库升级只在家园",
            )
        skill = _skill(self.registry, "upgrade_warehouse")
        if skill is None:
            return self._finish(
                "upgrade_warehouse", False, "NO_TOOL", "没有注册 upgrade_warehouse 技能",
            )
        got = _call(skill, "execute", snap=obs)
        if not _ok(got):
            return self._finish(
                "upgrade_warehouse", False, _map_stop(_code(got)),
                _reason(got) or "仓库没升级成功", delta=_delta(got),
            )
        obs = self._observe(force=True) or obs
        # 升级只碰容量，没开仓库面板：格数快照仍按「只许不降」写，别被半份读数倒退。
        self._sync_warehouse_slots(obs, allow_decrease=False)
        return self._finish(
            "upgrade_warehouse", True, "DONE",
            _reason(got) or "仓库升级完成", delta=_delta(got), steps=1,
        )

    def home_farm_maintain(self, **kwargs):
        """家园农田巡检。每步前问脊髓，反射命中就停。"""
        return self._run_farm_macro(
            "home_farm_maintain", "home", "种田只在家园", "没有注册家园种田技能",
            kwargs,
        )

    def home_transplant(self, **kwargs):
        """家园栽苗。树枝不施肥，草丛和浆果丛优先便便桶。"""
        return self._run_farm_macro(
            "home_transplant", "home", "移栽只在家园", "没有注册家园移栽技能",
            kwargs,
        )

    def sandbox_farm_forage(self, **kwargs):
        """沙盒顺路挖苗、牛群附近捡便便。不安全就不进。"""
        return self._run_farm_macro(
            "sandbox_farm_forage", "sandbox", "顺路采集只在沙盒",
            "没有注册沙盒顺路采集技能", kwargs,
        )

    def _run_farm_macro(self, name, scene, wrong_reason, missing_reason, kwargs):
        obs = self._observe(force=True)
        if obs.get("scene_kind") != scene:
            return self._finish(name, False, "WRONG_SCENE", wrong_reason)
        reflex = self._check_reflex(obs)
        if reflex is not None:
            return self._finish(name, False, "REFLEX", "种田前反射中断", reflex=reflex)
        skill = _skill(self.registry, name)
        if skill is None:
            return self._finish(name, False, "NO_TOOL", missing_reason)
        farm_state = None
        hip = self.hippocampus
        if hip is not None and isinstance(getattr(hip, "farm_state", None), dict):
            farm_state = hip.farm_state
        call_kwargs = dict(kwargs or {})
        call_kwargs.setdefault("farm_state", farm_state)
        call_kwargs.setdefault(
            "reflex_fn",
            lambda snap=None: self._check_reflex(snap if isinstance(snap, dict) else obs),
        )
        if name == "home_farm_maintain":
            call_kwargs.setdefault("warehouse_skill", _skill(self.registry, "warehouse_deposit"))
        got = _call(skill, "execute", snap=obs, **call_kwargs)
        self._absorb_farm_delta(got)
        if got is None:
            return self._finish(name, False, "NO_TOOL", "种田技能没有返回")
        if _code(got) == "REFLEX":
            return self._finish(
                name, False, "REFLEX", _reason(got) or "种田途中反射",
                delta=_delta(got), reflex=_delta(got).get("reflex"),
            )
        if _ok(got):
            return self._finish(
                name, True, "DONE", _reason(got) or "种田完成",
                delta=_delta(got), steps=len(_delta(got).get("ops") or []) or 1,
            )
        return self._finish(
            name, False, _map_stop(_code(got)), _reason(got) or "种田没有完成",
            delta=_delta(got),
        )

    def _absorb_farm_delta(self, got):
        hip = self.hippocampus
        if hip is None or not hasattr(hip, "note_farm_delta"):
            return
        try:
            hip.note_farm_delta(_delta(got))
        except Exception:
            return

    def _home_interact_xy(self):
        """已验证的 btn_interact 优先，否则回退常量。读不到坐标就 None。"""
        ok, xy = skill_pack._verified_xy(self.coords, "btn_interact")
        if ok and isinstance(xy, (tuple, list)) and len(xy) >= 2:
            try:
                return (int(xy[0]), int(xy[1]))
            except (TypeError, ValueError):
                pass
        btn = skill_pack.INTERACT_BTN
        if isinstance(btn, (tuple, list)) and len(btn) >= 2:
            try:
                return (int(btn[0]), int(btn[1]))
            except (TypeError, ValueError):
                return None
        return None

    def _nearest_home_torch(self, obs, skipped):
        """最近的、还没连续失败 2 次的地面火把。返回 (unit, dist) 或 (None, None)。"""
        best = None
        best_key = None
        for unit in obs.get("nearby") or []:
            if not isinstance(unit, dict):
                continue
            pref = str(unit.get("prefab") or "").strip().lower()
            if pref not in _HOME_GROUND_TORCH_PREFABS:
                continue
            uid = skill_pack._uid(unit)
            if uid is not None and skipped.get(uid, 0) >= 2:
                continue
            dist = _unit_dist(obs, unit)
            if dist is None or dist > _HOME_TORCH_PICKUP_RADIUS:
                continue
            key = (dist, str(uid))
            if best_key is None or key < best_key:
                best = unit
                best_key = key
        if best is None:
            return None, None
        return best, best_key[0]

    def _pickup_home_torches(self, obs, target=_HOME_TORCH_PICKUP_TARGET):
        """家园地面免费火把捡到 target 根为止。非家园 / 没点击 / 没交互键返回 0。"""
        if not isinstance(obs, dict) or obs.get("scene_kind") != "home":
            return 0
        if self.tap_fn is None:
            return 0
        interact = self._home_interact_xy()
        if interact is None:
            return 0
        try:
            target_n = int(target)
        except (TypeError, ValueError):
            target_n = _HOME_TORCH_PICKUP_TARGET
        if target_n <= 0:
            return 0
        if waterline.carried_count(obs, "torch") >= target_n:
            return 0
        picked = 0
        skipped = {}
        for _i in range(6):
            have = waterline.carried_count(obs, "torch")
            if have >= target_n:
                break
            free = _free_slots(obs)
            if free is not None and free <= 2:
                break
            unit, dist = self._nearest_home_torch(obs, skipped)
            if unit is None:
                break
            if dist is not None and dist > 1.2 and self.move_skill is not None:
                xyz = skill_pack._xyz(unit)
                if xyz:
                    self._walk(obs, xyz, arrive=1.0)
            skill_pack._tap(self.tap_fn, interact)
            if self.sweep_settle_s > 0:
                time.sleep(0.35)
            self._refresh_torch_view(obs)
            now = waterline.carried_count(obs, "torch")
            uid = skill_pack._uid(unit)
            if now > have:
                picked += now - have
                if uid is not None:
                    skipped.pop(uid, None)
                continue
            if uid is None:
                break
            skipped[uid] = skipped.get(uid, 0) + 1
        return picked

    def home_pitstop(self, deposit_logs=True, clear_junk=True, rest=True,
                     max_rest_polls=25, compress_logs=None):
        obs = self._observe(force=True)
        if obs.get("scene_kind") != "home":
            return self._finish("home_pitstop", False, "WRONG_SCENE", "整备只在家园")
        # 家园主背包懒加载：先开合一次把 slot 1..9 唤醒，否则存仓会把半份快照当全部。
        obs = self._wake_home_bag(obs)
        deposited = 0
        boards_deposited = 0
        compressed = 0
        # 本轮是否真的开过家园仓库面板。开过之后的格数是水合值，增减都权威；
        # 没开过就只能读到懒加载半份，绝不许把海马体的真实值倒退覆写。
        hydrated = False
        house = _skill(self.registry, "warehouse_deposit")
        if deposit_logs and waterline.carried_count(obs, "log") > 0:
            got = _call(house, "execute", snap=obs)
            deposited = self._deposit_actual(got)
            hydrated = self._panel_hydrated(got)
            if self.hippocampus is not None:
                self.hippocampus.record_deposit(deposited)
            obs = self._refresh_home_bag(obs, need_warehouse=True)
        # 木板绝不背着下沙盒：木甲/建筑都不吃它，仓库才是它的家。
        if waterline.carried_count(obs, "boards") > 0:
            got_boards = self._deposit_boards(obs)
            boards_deposited = self._boards_deposit_actual(got_boards)
            hydrated = hydrated or self._panel_hydrated(got_boards)
            if got_boards is not None:
                obs = self._refresh_home_bag(obs, need_warehouse=True)
        # 满仓收尾：仓库格数同步回海马体，快塞满时不再存杂物，别抢最后几个木头格。
        warehouse_free = self._sync_warehouse_slots(obs, allow_decrease=hydrated)
        # 压木板只保留人工显式入口：只有调用方明确传 compress_logs=True 才压。
        # wood_10k 满仓、仓库空位 <= 10 也绝不自动压板——砍树与 wood_10k 只囤纯原木。
        if self._wants_compression(compress_logs):
            compress = _skill(self.registry, "compress_logs")
            for _i in range(3):
                got_zip = _call(
                    compress, "execute", snap=obs,
                    max_batch=skill_pack.BOARDS_PER_STACK,
                    keep_logs=skill_pack.COMPRESS_KEEP_LOGS,
                )
                if not _ok(got_zip):
                    break
                compressed += max(0, int(_num(
                    _delta(got_zip).get("boards_crafted"), 0) or 0))
                obs = self._refresh_home_bag(obs, need_warehouse=True)
                if waterline.carried_count(obs, "boards") > 0:
                    got_more = self._deposit_boards(obs)
                    boards_deposited += self._boards_deposit_actual(got_more)
                    # 只有真的开过仓库面板，之后的格数/存量才允许权威减少。
                    hydrated = hydrated or self._panel_hydrated(got_more)
                    obs = self._refresh_home_bag(obs, need_warehouse=True)
                warehouse_free = self._sync_warehouse_slots(obs, allow_decrease=hydrated)
        # 多余半残火把丢地上：地上不占仓库格，还顺手腾背包格装原木。
        # 所以哪怕仓库快满（free<=6）也照丢，这条不受下面的满仓保护线约束。
        # 只保留耐久最高的 2 根在背包里（DROP_SURPLUS_KEEP_MAX）。
        drop = _skill(self.registry, "drop_surplus")
        if drop is not None and skill_pack._main_bag_slot_count(obs, "torch") > 2:
            _call(drop, "execute", snap=obs)
            obs = self._refresh_home_bag(obs, need_warehouse=False)
        if clear_junk:
            free = _free_slots(obs)
            if free is None or free < 6:
                # 背包也塞死了（≤2 格）就必须清：不清就再也装不进原木，
                # 回城—出门会空转。宁可牺牲 1~2 个仓库格也不让整局卡死。
                if self._warehouse_nearly_full(obs, warehouse_free) and not (
                        free is not None and free <= 2):
                    # 仓库只剩 ≤6 格：只存原木，杂物宁可留在背包里。
                    pass
                else:
                    bag = _skill(self.registry, "free_bag_slots")
                    # 只把清杂物交给技能。技能自己跳过 RESERVE_PROTECTED，这里不另开存仓清单。
                    # 科技没造好前把镐留在身上：格子再紧也别把吃饭家伙存进仓库。
                    # need_slots 必须显式给 6，跟上面 `free < 6` 和皮层 `_home_plan` 的
                    # `free < 6` 严格对齐。技能默认 need_slots=4，free=4/5 时会直接返回
                    # 「背包空格够用」一件杂物都不清，下一轮又判 free<6 → 无限 home_pitstop
                    # （实机 wood_10k 第 6~16 轮就卡在 free=5）。
                    junk_kwargs = {
                        "snap": obs,
                        "exclude": self._junk_exclude(),
                        "need_slots": 6,
                    }
                    if self._goal_mode_name() == "home_farm":
                        # 只有种田目标才护种子和农具。木头战役仍把 seeds 当杂物清走。
                        junk_kwargs["protect_farming"] = True
                        junk_kwargs["goal_mode"] = "home_farm"
                    junk_got = _call(bag, "execute", **junk_kwargs)
                    obs = self._refresh_home_bag(obs, need_warehouse=True)
                    # 清杂物走的就是存仓：真的开了面板才算水合过。
                    self._sync_warehouse_slots(
                        obs,
                        allow_decrease=hydrated or self._panel_hydrated(junk_got),
                    )
        rested = 0
        if rest and self._home_can_rest(obs) and _below_floor(obs):
            try:
                polls = max(1, int(max_rest_polls or 25))
            except (TypeError, ValueError):
                polls = 25
            skill = _skill(self.registry, "rest_home")
            last = None
            for _i in range(polls):
                # 家园连扫全量会堆。有三维的快读就够判断还要不要等。
                fast = self._read_fast()
                if _vitals_ready(fast):
                    poll = fast
                else:
                    obs = self._observe(force=True) or obs
                    poll = obs
                cur = _stats_key(poll)
                # 低于出门线就继续等。过线之后三维还在涨，就再等到不再涨，避免停在 130 就当回满。
                if not _below_floor(poll) and (last is None or cur == last):
                    break
                last = cur
                if hasattr(skill, "rest_home"):
                    _call(skill, "rest_home", snap=poll)
                else:
                    _call(skill, "execute", snap=poll)
                rested += 1
                if self.rest_poll_s > 0:
                    time.sleep(self.rest_poll_s)
            obs = self._observe(force=True) or obs
        # 存完原木、丢完多余火把、清完杂物之后，收火把之前：把地上免费火把捡满 2 根。
        # 捡起 swap_torch 游戏会自动举到手上，紧跟着的 _sheath_torch 会切回斧头，不白烧耐久。
        picked_torches = self._pickup_home_torches(obs, target=_HOME_TORCH_PICKUP_TARGET)
        # 回城整备完手里还举着火把，下一趟下沙盒会一路空烧耐久（实机第 12→13 轮：
        # 夜里举火把守完直接撤离回家，没走天亮收火把，第 14 轮白天进门照样白烧）。
        # 家园没有黑夜威胁，收火把恒安全；缺斧/缺 equip 科技时 _sheath_torch 静默失败。
        if _equipped_prefab(obs) == "torch":
            self._sheath_torch(obs, force_refresh=False)
        if self.hippocampus is not None:
            self.hippocampus.mark_waterline_audit(self._now())
        delta = {
            "deposited": deposited,
            "boards_deposited": boards_deposited,
            "compressed": compressed,
            "rested": rested,
        }
        if picked_torches > 0:
            delta["picked_torches"] = picked_torches
        return self._finish(
            "home_pitstop", True, "DONE", "家园整备完成",
            delta=delta,
        )

    @staticmethod
    def _wants_compression(flag):
        """只有显式 compress_logs=True 才压。wood_10k 与满仓都不自动压板。"""
        return flag is True

    def _deposit_boards(self, obs):
        """只存木板。技能不认 targets 就放弃，绝不退化成「顺手把原木也存了」。"""
        house = _skill(self.registry, "warehouse_deposit")
        fn = getattr(house, "execute", None) if house is not None else None
        if not callable(fn):
            return None
        try:
            return fn(snap=obs, targets=["boards"])
        except Exception:
            return None

    @staticmethod
    def _boards_deposit_actual(got):
        """存板技能把木板记在 junk 桶里（不是原木进度），这里只取板数。"""
        junk = _delta(got).get("junk")
        if not isinstance(junk, dict):
            return 0
        try:
            return max(0, int(junk.get("boards") or 0))
        except (TypeError, ValueError):
            return 0

    def _goal_needs_warehouse(self):
        """当前目标是不是「把仓库塞满」。旧 logs 目标完全不走新分支。"""
        hip = self.hippocampus
        goal = getattr(hip, "goal", None) if hip is not None else None
        if not isinstance(goal, dict):
            return False
        return str(goal.get("mode") or "logs") in (
            "fill_warehouse", "tech_and_fill_warehouse",
        )

    @staticmethod
    def _panel_hydrated(got):
        """这次技能调用是否真的开过家园仓库面板。

        拿不到结果、坐标未验证、或在开面板前就退了（没有可存目标），都不算
        水合，之后的读数仍可能只有半份，不许倒退覆盖已水合的格数。
        """
        if got is None:
            return False
        return _code(got) not in _NO_PANEL_CODES

    def _sync_warehouse_slots(self, obs, allow_decrease=False):
        """把这一轮的仓库格数快照写回海马体。读不到就保持旧值，不落 0。

        allow_decrease=False（默认）时只接受不降的读数：家园/沙盒仓库面板
        没打开前，HomeResource 常只给半份（19/60），会把 30/60 倒退覆写掉。
        真开过面板水合后的那一轮由调用方传 True，增减都权威落盘。
        返回值是写回后海马体里的权威空格数（退化读数被拒时不是本轮读到的值），
        调用方拿它判 free<=6 防杂物线。
        """
        hip = self.hippocampus
        if hip is None or not hasattr(hip, "update_warehouse_state"):
            return None
        if not isinstance(obs, dict):
            return None
        free = obs.get("warehouse_free_slots")
        if free is None:
            return None
        args = (obs.get("warehouse_used"), obs.get("warehouse_capacity"), free)
        kwargs = {"log_partial": obs.get("warehouse_log_partial")}
        # wood_10k 口径：仓库原木/木板跟着格数一起同步。压板后原木真的变少，
        # 只有开过仓库面板（allow_decrease=True）才允许落这个减少。
        house = obs.get("warehouse")
        if isinstance(house, dict):
            if house.get("log") is not None:
                kwargs["warehouse_log"] = house.get("log")
            if house.get("boards") is not None:
                kwargs["warehouse_boards"] = house.get("boards")
        written = None
        try:
            written = hip.update_warehouse_state(
                *args, allow_decrease=allow_decrease, **kwargs
            )
        except TypeError:
            # 旧 mock 的海马体不认 allow_decrease / 木板字段，逐级退回原签名。
            for key in ("warehouse_boards", "warehouse_log"):
                kwargs.pop(key, None)
            try:
                written = hip.update_warehouse_state(
                    *args, allow_decrease=allow_decrease, **kwargs
                )
            except TypeError:
                try:
                    written = hip.update_warehouse_state(*args, **kwargs)
                except Exception:
                    return None
            except Exception:
                return None
        except Exception:
            return None
        # 本次退化读数可能被海马体拒了：带回去的必须是权威 free，
        # 否则 home_pitstop 会拿退化的 40 绕过 free<=6 防杂物保护。
        return self._authoritative_free(written, hip, free)

    @staticmethod
    def _authoritative_free(written, hip, fallback):
        """写回之后以海马体里的仓库空格为准，取不到才回退本轮读数。"""
        for src in (written, getattr(hip, "goal", None)):
            if not isinstance(src, dict):
                continue
            got = _num(src.get("warehouse_free_slots"))
            if got is not None:
                return got
        return fallback

    def _goal_mode_name(self):
        hip = self.hippocampus
        goal = getattr(hip, "goal", None) if hip is not None else None
        if not isinstance(goal, dict):
            return ""
        return str(goal.get("mode") or "")

    def _junk_exclude(self):
        """清包时要留在身上的 prefab。只有「科技先行」目标且机器没造好才护镐。"""
        hip = self.hippocampus
        goal = getattr(hip, "goal", None) if hip is not None else None
        if not isinstance(goal, dict):
            return []
        if not goal.get("require_science"):
            return []
        if getattr(hip, "science_machine_built", False):
            return []
        return ["pickaxe", "goldenpickaxe"]

    def _warehouse_nearly_full(self, obs, free_slots=None):
        """仓库只剩 ≤6 格（或已满）且当前是满仓目标：清杂物必须让路给原木。

        只动 fill_warehouse / tech_and_fill_warehouse 两个新目标，旧 logs 目标
        100% 保持原有清包行为。调用方要自己处理「背包也满了」的死局。
        """
        if not self._goal_needs_warehouse():
            return False
        goal = getattr(self.hippocampus, "goal", {}) or {}
        free = _num(free_slots)
        if free is None:
            free = _num(goal.get("warehouse_free_slots"))
        if free is None:
            free = _num(obs.get("warehouse_free_slots")) if isinstance(obs, dict) else None
        return free is not None and free <= 6

    def travel(self, dest="sandbox"):
        obs = self._observe(force=False)
        dest = str(dest or "")
        if dest == "sandbox":
            got = _call(_skill(self.registry, "enter_sandbox"), "execute", snap=obs)
        elif dest == "home":
            skill = _skill(self.registry, "escape_home")
            if skill is not None and hasattr(skill, "escape_home"):
                got = _call(skill, "escape_home", snap=obs)
            else:
                got = _call(skill, "execute", snap=obs)
            if self.hippocampus is not None and hasattr(self.hippocampus, "note_trip"):
                self.hippocampus.note_trip()
        else:
            return self._finish("travel", False, "BLOCKED", "未知目的地 %s" % dest)
        self._invalidate()
        if _ok(got):
            if dest == "sandbox":
                # 落地后重读一次：上一趟夜里撤离时手上的火把会原样带到白天。
                self._adopt(obs, force=True)
                if (
                    _phase_of(obs) not in ("night", "imminent_night")
                    and _equipped_prefab(obs) == "torch"
                ):
                    # 白天/黄昏进门就收火把换斧头，别扛着燃烧的火把在树旁空烧耐久。
                    # 黑夜/临夜绝不收：收火把等于喂查理，耐久烧光也比熄火强。
                    self._sheath_torch(obs, force_refresh=False)
            return self._finish(
                "travel", True, "DONE", _reason(got) or ("前往 %s" % dest),
                delta=_delta(got),
            )
        return self._finish(
            "travel", False, _map_stop(_code(got)), _reason(got) or ("前往 %s 失败" % dest),
            delta=_delta(got),
        )

    def _check_r0_only(self, obs=None):
        """只放行 R0。夜里顺手采/夜探只保命，不重入 R1 守夜或 R2 关面板。"""
        if not isinstance(obs, dict):
            obs = {}
        shield = self.reflex_shield
        if shield is None or not hasattr(shield, "evaluate"):
            return None
        try:
            act = shield.evaluate(obs)
        except Exception:
            return None
        if act is None or _reflex_rule(act) != "R0":
            return None
        self._run_reflex(act, obs)
        if self.hippocampus is not None and hasattr(self.hippocampus, "add_stat"):
            self.hippocampus.add_stat("reflex_interrupts", 1)
        return act

    def _check_reflex(self, obs=None, clock_only=False):
        """每一步、每一棵树、每一次顺手采之前。命中就执行反射并交还调用方。"""
        if not isinstance(obs, dict):
            obs = {}
        if clock_only and obs.get("scene_kind") == "sandbox":
            clock = self._clock_only()
            if isinstance(clock, dict):
                obs["clock"] = clock
                phase = clock.get("phase")
                if phase:
                    obs["time_phase"] = phase
        shield = self.reflex_shield
        if shield is None or not hasattr(shield, "evaluate"):
            return None
        try:
            act = shield.evaluate(obs)
        except Exception:
            return None
        if act is None:
            return None
        if _reflex_action(act) == "prep_torch":
            # 黄昏末段静默备火把。造成就地刷新，不把正在跑的宏交回去。
            ok = self._craft_one("torch", obs)
            if ok:
                self._adopt(obs, force=True)
                # 手游造完火把会自动举到手上白烧。白天/黄昏立刻换回斧头，
                # 100% 火把存包里等天黑。
                self._sheath_torch(obs, force_refresh=False)
                if self.hippocampus is not None and hasattr(self.hippocampus, "add_stat"):
                    self.hippocampus.add_stat("reflex_interrupts", 1)
                return None
            if self.hippocampus is not None and hasattr(self.hippocampus, "add_stat"):
                self.hippocampus.add_stat("reflex_interrupts", 1)
            return act
        self._run_reflex(act, obs)
        if self.hippocampus is not None and hasattr(self.hippocampus, "add_stat"):
            self.hippocampus.add_stat("reflex_interrupts", 1)
        return act

    def _run_reflex(self, act, obs):
        action = _reflex_action(act)
        params = _reflex_params(act)
        # 一次性痛觉标记。反射已经拿到参数，这里立刻清掉，避免每步反复触发。
        if isinstance(obs, dict):
            obs.pop("hp_drop", None)
        if action == "player_dead":
            # 幽灵界面没有回家按钮，点了只会空耗。停手等人工处理。
            return
        if action == "fight_hostile":
            self._fight_hostile(obs, act=act)
            return
        if action == "escape_home":
            self._escape(obs, act=act)
            return
        if action == "eat_recovery":
            skill = _skill(self.registry, "eat_recovery")
            if skill is not None and hasattr(skill, "eat_recovery"):
                got = _call(
                    skill, "eat_recovery",
                    params.get("stat") or "sanity", params.get("prefab"), snap=obs,
                )
            else:
                got = _call(
                    skill, "execute", snap=obs,
                    stat=params.get("stat"), prefab=params.get("prefab"),
                )
            # 点不动、拒绝食用或技能缺失都算失败。不许在沙盒原地挨饿掉血。
            if not _ok(got):
                self._escape(obs)
            return
        if action == "clear_panel":
            _call(
                _skill(self.registry, "clear_panel"), "execute",
                snap=obs, panel=params.get("panel") or obs.get("panel"),
            )
            return
        if action == "prep_torch":
            if self._craft_one("torch", obs):
                self._adopt(obs, force=True)
                # prep_torch 只在 day/dusk 触发，造完立刻切回斧头继续干活。
                self._sheath_torch(obs, force_refresh=False)
            return
        if action == "night_hold":
            self._night_hold(obs)

    def _fight_hostile(self, obs, act=None):
        """脊髓判过五重门槛才走到这里。技能缺失/返回失败都立刻无缝转回家。"""
        got = _call(_skill(self.registry, "fight_hostile"), "execute", snap=obs)
        if not _ok(got):
            self._escape(obs, act=act)
            return
        self._invalidate()

    def _wear_body_armor(self, obs):
        """造完木甲补穿一次。身上已经穿着 armorwood（任意耐久）就不换，包里没有就静默。

        残甲不提前换穿：身上那件被打碎时游戏会自动换上背包里的备份木甲，皮层
        `combat.needs_armor_replenish` 只保证「身上 1 件 + 背包 1 件」。所以这里
        只负责把背包里那件穿到空身体上，换装失败静默，不覆盖造装成功。
        """
        try:
            if _body_armor_prefab(obs) == "armorwood":
                return False
            if not _bag_armorwood(obs) and waterline.carried_count(obs, "armorwood") <= 0:
                return False
            got = _call(_skill(self.registry, "equip"), "execute",
                        snap=obs, prefab="armorwood")
            return _ok(got)
        except Exception:
            return False

    def _wake_home_bag(self, obs):
        """家园主背包懒加载：开合一次背包再重读，避免 slot 1..9 漏读。

        回城/造装后 CInventory.itemLst 可能只挂着半份快照。真机才动：
        没有 tap_fn、或 btn_bag/panel_close 未验证就原样返回。
        """
        if not isinstance(obs, dict) or obs.get("scene_kind") != "home":
            return obs
        if not _bag_looks_lazy(obs):
            return obs
        if self.tap_fn is None:
            return obs
        bag_ok, bag_xy = skill_pack._verified_xy(self.coords, "btn_bag")
        close_ok, close_xy = skill_pack._verified_xy(self.coords, "panel_close")
        if not bag_ok or not close_ok:
            return obs
        skill_pack._tap(self.tap_fn, bag_xy)
        if self.sweep_settle_s > 0:
            time.sleep(0.8)
        skill_pack._tap(self.tap_fn, close_xy)
        if self.sweep_settle_s > 0:
            time.sleep(0.4)
        self._invalidate()
        return self._observe(force=True) or obs

    def _night_hold(self, obs):
        skill = _skill(self.registry, "night_hold")
        got = _call(skill, "execute", snap=obs)
        # 举火把只要没核验成功就撤：NO_TORCH_MATERIAL 是没料，EQUIP_UNVERIFIED
        # 是换装失手（手里可能还是斧头）。两种情况在夜里原地轮询都只会被查理拍死。
        if got is not None and not _ok(got):
            self._escape(obs)
            return
        if not isinstance(obs, dict):
            obs = {}
        if (
            _ok(got)
            and self.move_skill is not None
            and obs.get("scene_kind") == "sandbox"
            and _equipped_prefab(obs) != "torch"
        ):
            # 进夜前那份 obs 还写着斧头。真机 read_fast 的 equipped 恒为 None，
            # 这里不全量刷一次就永远不敢出门夜探。
            self._adopt(obs, force=True)
        # 守夜轮询的血量基准：拿进夜前这一帧的 hp，之后每次快读滚动更新。
        self._night_prev_hp = _num(obs.get("hp", obs.get("health")))
        # 累计掉血的参照点必须是进夜时的血量，不能跟着滚动基准一起被拉低。
        self._night_peak_hp = self._night_prev_hp
        for _i in range(self.max_night_polls):
            if self._night_poll_abort(obs, skill, poll_idx=_i):
                return
            # 手里是上一轮剩的半残火把就先续满再出门，别拿 42% 硬走一段前沿。
            if self._pre_roam_relight(obs, skill):
                return
            roamed = False
            # 安全营火续砍优先于无产出夜探：有活火/能就地生火就先砍圈内树。
            # 门禁不过或有风险时保持原样回退夜探/守夜，不改变旧行为。
            camping = False
            if self._can_night_campfire_chop(obs):
                camping = True
                if self._night_campfire_chop_step(obs, skill):
                    return
            if not camping and self._can_night_roam(obs):
                roamed = True
                before = skill_pack._as_xz(obs.get("position"))
                if self._night_roam_step(obs, skill):
                    return
                # 前沿走不动时别空转：真机 force observe 一次就是一次全量截图。
                if before == skill_pack._as_xz(obs.get("position")) and self.night_poll_s > 0:
                    time.sleep(self.night_poll_s)
            if not roamed and self.night_poll_s > 0:
                time.sleep(self.night_poll_s)
            clock = self._clock_only()
            if not isinstance(clock, dict):
                return
            phase = clock.get("phase")
            if isinstance(obs, dict):
                obs["clock"] = clock
                if phase:
                    obs["time_phase"] = phase
            if phase == "day":
                # 天亮重置「本夜不再生火」，下一夜还能重新点营火。
                self._night_campfire_no_build = False
                self._sheath_torch_at_dawn(obs)
                return

    def _campfire_anchor(self, obs):
        """玩家 6 格内最近的在燃营火。没有就 None。"""
        got = skill_pack.campfire_near(obs, _CAMPFIRE_LIGHT_DIST)
        return got[0] if got is not None else None

    def _campfire_alive(self, obs, anchor_xyz):
        """锚点那颗营火还在不在。按坐标认，不按「离玩家 6 格」认。

        砍完一棵树玩家可能已经贴到光圈边缘，拿距离重新判会把还在烧的营火
        当成消失，白白收斧跑回火边。
        """
        if not isinstance(obs, dict) or anchor_xyz is None:
            return False
        for unit in obs.get("nearby") or []:
            if not skill_pack.is_live_campfire(unit):
                continue
            dist = skill_pack._xz_dist(anchor_xyz, skill_pack._xyz(unit))
            if dist is not None and dist <= 1.5:
                return True
        return False

    def _campfire_trees(self, obs, anchor_xz, radius):
        """光照锚点 radius 格内可安全砍的活树：非 twiggy、非危险区、非墙后。"""
        if not isinstance(obs, dict) or anchor_xz is None:
            return []
        try:
            limit = float(radius)
        except (TypeError, ValueError):
            return []
        now = self._now()
        cur = skill_pack._as_xz(obs.get("position"))
        out = []
        for unit in skill_pack.safe_choppable_trees(obs):
            if "twiggy" in str(unit.get("prefab") or "").lower():
                continue
            xyz = skill_pack._xyz(unit)
            dist = skill_pack._xz_dist(anchor_xz, xyz) if xyz else None
            if dist is None or dist > limit + 1e-9:
                continue
            if xyz and self.walls is not None and hasattr(self.walls, "is_blocked"):
                try:
                    if self.walls.is_blocked(cur, xyz, now):
                        continue
                except Exception:
                    pass
            out.append(unit)
        return out

    def _campfire_build_ready(self):
        """营火配方行与放置确认键都实机验证过才允许开面板。"""
        if self.coords is None:
            return False
        for key in ("craft_slot_campfire", "btn_place_confirm"):
            ok, _xy = skill_pack._verified_xy(self.coords, key)
            if not ok:
                return False
        return True

    def _can_night_campfire_chop(self, obs):
        """黑夜安全营火续砍的硬门禁。任意一条不满足就 False，回退旧守夜/夜探。

        安全线一条都不降：健康血线 + 理智/饥饿下限 + 无 R0 + 背包有空格 +
        有斧 + 随时能把火把举回来 + 圈内有树（或材料够就地生火）。
        """
        if not isinstance(obs, dict):
            return False
        if obs.get("scene_kind") != "sandbox" or self.move_skill is None:
            return False
        hp = _num(obs.get("hp", obs.get("health")))
        if hp is None or hp < _CAMPFIRE_MIN_HP:
            return False
        sanity = _num(obs.get("sanity"))
        if sanity is not None and sanity < _CAMPFIRE_MIN_SANITY:
            return False
        hunger = _num(obs.get("hunger"))
        if hunger is not None and hunger < _CAMPFIRE_MIN_HUNGER:
            return False
        # 0 敌怪、无 R0。有怪贴脸时直接回退旧守夜/撤离，绝不站怪身边砍树。
        if self._walk_abort_reason(obs) is not None:
            return False
        free = _free_slots(obs)
        if free is not None and free < 1:
            return False
        if not _has_axe(obs):
            return False
        # 备用火把是底线：营火一灭必须能立刻举火把，否则这片林子不进。
        if not _has_usable_torch(obs):
            return False
        pos = skill_pack._xyz_pos(obs.get("position"))
        if pos is None:
            return False
        near = skill_pack.campfire_near(obs, _CAMPFIRE_LIGHT_DIST)
        if near is not None:
            # 已有活火：营火 6 格内至少有 1 棵可砍活树。
            self._night_campfire_no_build = False
            anchor = skill_pack._xyz(near[0])
            return bool(self._campfire_trees(obs, anchor, _CAMPFIRE_LIGHT_DIST))
        if self._night_campfire_no_build:
            # 本夜已经试过生火且失败/火灭了：不再重复开面板空耗。
            return False
        if not self._campfire_build_ready():
            # 离线未提供 coords、或营火/放置键未验证：绝不盲点。
            return False
        if waterline.carried_count(obs, "cutgrass") < 3:
            return False
        if waterline.carried_count(obs, "log") < 2:
            return False
        # 原地生火：玩家 6.5 格内至少 2 棵可砍活树，生完才有得砍。
        return len(self._campfire_trees(obs, pos, _CAMPFIRE_BUILD_TREE_DIST)) >= 2

    def _night_campfire_chop_step(self, obs, night_skill):
        """营火圈内砍 1 棵树。True=守夜收摊，False=继续守夜轮询。

        生火失败本夜不再重试；砍完复检（优先轻量读，缺视野/背包才回退全量），
        营火消失/圈内无树/背包满或掉血风险都先把火把举回来，绝不摸黑站着。
        被偷袭（UNDER_ATTACK）例外：立刻走零截屏保命通道收摊，绝不站桩复检。
        """
        fire_xyz = None
        fire = self._campfire_anchor(obs)
        if fire is not None:
            fire_xyz = skill_pack._xyz(fire)
        if fire_xyz is None:
            if not self._place_night_campfire(obs):
                self._night_campfire_no_build = True
                self._night_relight_or_escape(obs, night_skill)
                return True
            fire = self._campfire_anchor(obs)
            fire_xyz = skill_pack._xyz(fire) if fire is not None else None
            if fire_xyz is None:
                # 造了没落地：本夜不再重复生火，立刻举回火把。
                self._night_campfire_no_build = True
                self._night_relight_or_escape(obs, night_skill)
                return True
        # 以营火 XZ 为锚点，只砍 6 格光照圈内的 1 棵树（圈外绝不漫游）。
        wood = _skill(self.registry, "woodcut")
        result = _call_chop(
            wood, obs, dig_stump=False,
            anchor_xyz=fire_xyz, max_anchor_dist=_CAMPFIRE_LIGHT_DIST,
        )
        if _code(result) == "UNDER_ATTACK":
            # 黑夜营火续砍被树精守卫（leif_lumpy_build）偷袭：这一口掉血先并进
            # 观测，立刻走白天 harvest_forest 同一条零截屏极速保命通道。全量
            # observe(force=True) 要截屏 + 读轮盘（真机 ~4 秒），树精第二掌就会
            # 把人拍死在营火旁，所以这里既不截屏也不读表盘。
            obs = self._sync_attack(result, obs)
            hit = self._check_r0_only(obs)
            if hit is None and _still_alive_in_sandbox(obs):
                # 脊髓没命中（视野还没刷出怪/血量还够）也不许接着砍：直接撤离。
                # 读不到 hp 时按活人处理，宁可白跑一趟回城，也不站桩等第二掌。
                self._escape(obs)
            # 本夜守夜到此为止：不再举火把、不再砍下一棵，交给下一夜重评估。
            return True
        # 每次砍完立即复检：能走轻量读就不截全屏，缺视野/背包才回退全量。
        obs = self._refresh_harvest_obs(obs)
        self._note_chop_drop(obs, result)
        scene = obs.get("scene_kind")
        if (scene and scene != "sandbox") or obs.get("in_world") is False:
            # 被撤离/回城/掉线加载：立刻收摊，不在家园或加载界面动火。
            return True
        if self._sync_night_phase(obs) == "day":
            # 天亮了：收斧结束守夜，下一夜重新允许点营火。
            self._night_campfire_no_build = False
            self._sheath_torch_at_dawn(obs)
            return True
        if self._check_r0_only(obs) is not None:
            # R0 已经自己跑完撤离/反杀/停手，别再举一次火把打断它。
            return True
        if self._night_campfire_risk(obs):
            # 掉血/低血：先把火把举回来；举不回来就立刻撤离保命。
            self._night_relight_or_escape(obs, night_skill)
            return True
        if not self._campfire_alive(obs, fire_xyz):
            # 营火没了：本夜不再重复生火，反正火把已经举起来。
            self._night_campfire_no_build = True
            self._night_relight_or_escape(obs, night_skill)
            return False
        trees = self._campfire_trees(obs, fire_xyz, _CAMPFIRE_LIGHT_DIST)
        free = _free_slots(obs)
        if not trees or (free is not None and free < 1):
            # 圈内砍空或背包塞满：收斧举火把，原地守到天亮。
            self._night_relight_or_escape(obs, night_skill)
            return False
        return False

    def _place_night_campfire(self, obs):
        """就地生营火。place_building 成功后必须全量重读确认真的在 6 格内。"""
        skill = _skill(self.registry, "place_building")
        if skill is None:
            return False
        got = _call(
            skill, "execute", snap=obs,
            prefab="campfire", allow_sandbox=True,
        )
        if not _ok(got):
            return False
        fresh = self._observe(force=True)
        if isinstance(fresh, dict) and fresh:
            self._merge_obs(obs, fresh)
        return self._campfire_anchor(obs) is not None

    def _night_relight_or_escape(self, obs, night_skill):
        """收斧后立刻把火把举回来。举不回来就立刻撤离，绝不摸黑站着。"""
        got = _call(night_skill, "execute", snap=obs)
        if got is None or not _ok(got):
            self._escape(obs)
            return False
        self._adopt(obs, force=True)
        return True

    def _note_chop_drop(self, obs, result):
        """把 WoodcutSkill 的掉血补进观测：被啃一口要立刻反应，不等下一份快照。"""
        if not isinstance(obs, dict):
            return
        delta = _delta(result)
        hp = _num(delta.get("hp"))
        drop = _num(delta.get("hp_drop"))
        if hp is not None:
            now = _num(obs.get("hp", obs.get("health")))
            if now is None or hp < now:
                obs["hp"] = hp
        if drop is not None and drop > 0:
            obs["hp_drop"] = drop

    def _sync_night_phase(self, obs):
        """本机轮盘相位写回 obs。读不到轮盘就退回 obs 里已有的 time_phase。"""
        clock = self._clock_only()
        if isinstance(clock, dict):
            if isinstance(obs, dict):
                obs["clock"] = clock
                phase = clock.get("phase")
                if phase:
                    obs["time_phase"] = phase
            return str(clock.get("phase") or "")
        return _phase_of(obs)

    def _night_campfire_risk(self, obs):
        """砍完复检的掉血风险。R0（敌怪/死亡）由调用方先单独跑，避免重复动作。"""
        if not isinstance(obs, dict):
            return True
        hp = _num(obs.get("hp", obs.get("health")))
        if hp is not None and hp <= _NIGHT_HP:
            return True
        # 砍树期间峰值也要跟着刷新：进夜以后一直砍、没走守夜轮询时，峰值就停在
        # 进夜那帧，累计掉血才有个不动的锚。
        if hp is not None:
            if self._night_peak_hp is None:
                self._night_peak_hp = (
                    self._night_prev_hp
                    if self._night_prev_hp is not None else hp
                )
            if hp > self._night_peak_hp:
                self._night_peak_hp = hp
        base = self._night_prev_hp
        drop = _num(obs.get("hp_drop"))
        if drop is None and hp is not None and base is not None:
            drop = base - hp
        if drop is not None and drop >= _NIGHT_DROP_ABORT:
            return True
        if (
            hp is not None
            and self._night_peak_hp is not None
            and (self._night_peak_hp - hp) >= _NIGHT_CUMULATIVE_DROP_ABORT
        ):
            # 穿木甲挨两口猎犬累计 8 血：滚动基准每口只看到 4，这里兜住。
            return True
        return False

    def _can_night_roam(self, obs):
        """夜探前置全过才出门：手里真举着健康火把、有余量、血厚、没有 R0。

        离线 dummy mock 常常没改 equipped（还是斧头），这里返回 False，
        守夜退回原来的原地巡检，旧单测行为不变。
        """
        if not isinstance(obs, dict):
            return False
        if self.move_skill is None or self.explorer is None:
            return False
        if obs.get("scene_kind") != "sandbox":
            return False
        if _equipped_prefab(obs) != "torch":
            return False
        if _torch_fading(obs):
            return False
        hand_dur = _hand_torch_dur(obs)
        bag_dur = _best_bag_torch_dur(obs)
        mats_ok = (
            waterline.carried_count(obs, "cutgrass") >= 2
            and waterline.carried_count(obs, "twigs") >= 2
        )
        if hand_dur is not None:
            # 硬底线：手里那根 ≤55% 就绝不出门，哪怕随时能续料。半残火把只够
            # 三十秒上下，一段前沿没走完就要熄火挨查理。
            if hand_dur <= _NIGHT_ROAM_MIN_TORCH:
                return False
        elif not (mats_ok or (bag_dur is not None and bag_dur > _TORCH_RELIGHT)):
            # 离线 mock 常常不写耐久。这时仍要有续料或满一把备用才敢出门。
            return False
        hp = _num(obs.get("hp", obs.get("health")))
        if hp is not None and hp <= _NIGHT_HP + 20:
            return False
        if self._walk_abort_reason(obs) is not None:
            return False
        return True

    def _night_roam_step(self, obs, skill):
        """黑夜持火把走一段前沿：开雾、登记树林、顺手捡料。True 表示收摊回上层。

        单段短步（1 次尝试、最多 3 步，约 7~9 秒）。绝不 3 方向连走 45 秒不查火把：
        半残火把在路上烧到 0% 就是熄火挨查理。
        """
        self._night_roam_active = True
        try:
            self._step_frontier(obs, max_attempts=1, max_steps=3)
            abort = self._pop_walk_abort()
            if abort is not None:
                # R0 已经在 _walk 里跑过（回家/死亡停手），这里只收摊。
                self._sync_explorer()
                return True
            self._sync_explorer()
            self._adopt(obs, force=True)
            if self._check_r0_only(obs) is not None:
                return True
            scene = obs.get("scene_kind")
            if scene and scene != "sandbox":
                # 一刷发现已经不在沙盒（被撤离或回城），别再捡也别再记。
                return True
            # 开雾顺手记安全树林。黑夜只登记，绝不砍树；危险树一片也不记。
            n_trees = self._safe_tree_count(obs)
            if self.hippocampus is not None and hasattr(self.hippocampus, "record_forest"):
                self.hippocampus.record_forest(obs.get("position"), n_trees, now=self._now())
            if self.explorer is not None:
                self.explorer.mark_pos(obs.get("position"), n_trees)
            self._sync_explorer()
            if _torch_fading(obs):
                if self._relight_night_torch(obs, skill):
                    return True
            free = _free_slots(obs)
            hand_dur = _hand_torch_dur(obs)
            # 走完这一步火把可能只剩半格。还得 >50% 才敢停下来捡 1 件：
            # 每次夜探最多顺手 1 件，捡完立刻复查火把与时钟，别边走边烧到灭。
            if (
                (hand_dur is None or hand_dur > _NIGHT_SWEEP_MIN_TORCH)
                and not _torch_fading(obs)
                and _equipped_prefab(obs) == "torch"
                and (free is None or free > 2)
            ):
                got = self.sweep_nearby(obs, radius=8.0, max_picks=1, allow_night=True)
                if _got_stop(got) is not None:
                    return True
                fresh = got.get("obs") if isinstance(got, dict) else None
                if isinstance(fresh, dict) and fresh:
                    obs = fresh
                if _torch_fading(obs) and self._relight_night_torch(obs, skill):
                    return True
            return False
        finally:
            self._night_roam_active = False

    def _pre_roam_relight(self, obs, skill):
        """出门前主动把半残火把续满。True 表示没料可续、已经收摊回家。

        刚进夜时手上常是上一轮剩的 40% 上下残把，硬走出去一段前沿就烧完了。
        ≤55% 且包里有料/有满把备用时，掉到 45% 以下就先换一根满血再判断能不能夜探。
        """
        if self.move_skill is None or not isinstance(obs, dict):
            return False
        if obs.get("scene_kind") != "sandbox":
            return False
        if _equipped_prefab(obs) != "torch":
            return False
        hand_dur = _hand_torch_dur(obs)
        if hand_dur is None or hand_dur > _NIGHT_ROAM_MIN_TORCH:
            return False
        mats_ok = (
            waterline.carried_count(obs, "cutgrass") >= 2
            and waterline.carried_count(obs, "twigs") >= 2
        )
        bag_dur = _best_bag_torch_dur(obs)
        spare_ok = bag_dur is not None and bag_dur > _NIGHT_ROAM_MIN_TORCH
        if not mats_ok and not spare_ok:
            return False
        if hand_dur > _TORCH_RELIGHT + 10:
            return False
        return self._relight_night_torch(obs, skill)

    def _relight_night_torch(self, obs, skill):
        """夜探途中火把见底：现场续造/换把。没料或没核验成功就撤。True 表示该收摊。"""
        got = _call(skill, "execute", snap=obs)
        # 换把没核验（EQUIP_UNVERIFIED 等）等于手里没火把，继续走就是熄火等死。
        if got is not None and not _ok(got):
            self._escape(obs)
            return True
        self._adopt(obs, force=True)
        return False

    def _escape(self, obs, act=None):
        """选项 A：先反向狂奔脱战，再安全回城。

        贴脸被咬时直接读条回家，读条那几秒还在蜘蛛网里挨咬。先朝威胁合斥力
        反方向拉开约 15 格，脱离蛛网与仇恨，再走 escape_home。
        act=None 的旧调用方行为不变，只在视野里真有近敌或这一帧刚被拍掉血时多跑一段。

        例外：低血 / 12 格内高速猎犬/高脚鸟 —— 跑不过就别跑，直接读条回家。视野
        全盲的突发掉血也直接读条（中轻伤不知道谁咬的，盲跑 15 格容易撞进怪怀里）；
        只有掉血 ≥40 才按树精重拍特征先拉开 15 格，防连拍。
        """
        # 撤离等于这一夜结束：下一夜重新评估能不能原地生营火。
        self._night_campfire_no_build = False
        params = _reflex_params(act)
        urgent = self._urgent_escape_now(obs, act)
        fled = False
        if not urgent and (params.get("flee")
                           or _danger_near(obs, _FLEE_NEAR_RADIUS)
                           or _acute_drop(obs, act)):
            self._flee_from_danger(obs, act)
            fled = True
        escape_snap = obs
        if fled:
            # 逃跑已经推进了坐标：把最新快读并进快照，别让 escape_home 拿逃跑前的
            # 旧坐标当 before，否则 _wait_home 会把「沙盒里跑了 15 格」误判成到家。
            escape_snap = self._escape_snap(obs)
        skill = _skill(self.registry, "escape_home")
        if skill is not None and hasattr(skill, "escape_home"):
            _call(skill, "escape_home", snap=escape_snap)
        else:
            _call(skill, "execute", snap=escape_snap)
        if self.hippocampus is not None and hasattr(self.hippocampus, "add_stat"):
            self.hippocampus.add_stat("escapes", 1)
        self._invalidate()

    def _escape_snap(self, obs):
        """逃跑后交给 escape_home 的快照：有带坐标的快读就合并最新位置。

        快读拿不到 position 时就退回原快照（_land 已把落点写回 obs），绝不编坐标。
        """
        base = dict(obs) if isinstance(obs, dict) else {}
        fast = self._read_fast()
        if not isinstance(fast, dict) or not fast:
            return base
        if skill_pack._xyz_pos(fast.get("position")) is None:
            return base
        for key, val in fast.items():
            # 快读里没扫到的字段是 None，别拿它覆盖 obs 已有的值。
            if val is None and key in base:
                continue
            base[key] = val
        return base

    def _urgent_escape_now(self, obs, act=None):
        """跑不过就别跑：血 ≤60、12 格内高速追击怪、或盲掉血不重，直接读条回家。

        判断的唯一事实来源是 combat.should_urgent_escape。视野全盲却突然掉血时：
        单次 <40 不知道是谁咬的，盲挑方向走 15 格容易撞进看不见的高脚鸟/猎犬怀里，
        原地读条最稳；只有 ≥40（树精无甲重拍特征）才返回 False，由 _escape 先反向
        拉开 15 格再回城。
        """
        return combat.should_urgent_escape(
            obs if isinstance(obs, dict) else {}, act,
            urgent_hp=_URGENT_HP, fast_radius=_URGENT_FAST_RADIUS,
        )

    def _flee_from_danger(self, obs, act=None):
        """朝威胁合斥力反方向拉开 ~15 格。绝不传 abort_fn，别被同一条 R0 自我打断。

        视野里还没刷新出树精坐标、但这一帧确实被拍掉血（突发掉血）时，也照样挑一个
        不撞墙的 8 方向开放方向先跑 15 格；绝不站在树精面前原地读条。
        """
        if self.move_skill is None or not isinstance(obs, dict):
            return None
        if obs.get("scene_kind") != "sandbox":
            return None
        hp = _num(obs.get("hp", obs.get("health")))
        if hp is not None and hp <= 0:
            return None
        cur = skill_pack._as_xz(obs.get("position"))
        if cur is None:
            return None
        threats = self._threat_points(obs, act)
        if not threats and not _acute_drop(obs, act):
            return None
        rx = 0.0
        rz = 0.0
        for tx, tz in threats:
            scale = max(math.hypot(cur[0] - tx, cur[1] - tz), 0.5)
            rx += (cur[0] - tx) / scale
            rz += (cur[1] - tz) / scale
        norm = math.hypot(rx, rz)
        if norm > 1e-6:
            dest = [
                cur[0] + (rx / norm) * _FLEE_JUMP, 0.0,
                cur[1] + (rz / norm) * _FLEE_JUMP,
            ]
        else:
            # 被围在正中间、合斥力抵消：8 个方向里挑离最近威胁最远且不撞墙的。
            dest = self._flee_spread_dest(cur, threats)
        if dest is None:
            return None
        walked = skill_pack._walk(
            self.move_skill, obs.get("position"), dest, arrive=2.0,
            pos_fn=lambda: self._live_position(obs, obs.get("position")),
            max_steps=3,
        )
        self._land(obs, walked, dest)
        return dest

    def _threat_points(self, obs, act=None):
        """近距威胁坐标 [(x, z), ...]。反射给的 threat_pos + 视野 14 格内的敌人。"""
        pts = []
        params = _reflex_params(act)
        given = skill_pack._as_xz(params.get("threat_pos"))
        if given is not None:
            pts.append(given)
        cur = skill_pack._as_xz(obs.get("position")) if isinstance(obs, dict) else None
        for tx, tz in _danger_points(obs):
            if cur is not None and math.hypot(cur[0] - tx, cur[1] - tz) > _THREAT_NEAR_RADIUS:
                continue
            if (tx, tz) not in pts:
                pts.append((tx, tz))
        return pts

    def _flee_spread_dest(self, cur, threats):
        """合斥力为 0 时的兜底：8 个方向里选离最近威胁最远、且不撞墙的 15 格落点。

        没有威胁坐标（树精拍完一掌但 nearby 还没刷新）时，任何一个不撞墙的开放方向
        都行：按 45° 顺序取第一个可走的，先离开原地再说。
        """
        now = self._now()
        best = None
        best_score = None
        for i in range(8):
            angle = math.radians(45.0 * i)
            dest = [
                cur[0] + math.cos(angle) * _FLEE_JUMP, 0.0,
                cur[1] + math.sin(angle) * _FLEE_JUMP,
            ]
            if _wall_blocked(self.walls, cur, dest, now):
                continue
            if threats:
                near = min(math.hypot(dest[0] - tx, dest[2] - tz) for tx, tz in threats)
            else:
                near = 0.0
            if best_score is None or near > best_score + 1e-9:
                best_score = near
                best = dest
        return best

    def _try_recraft_axe(self, obs):
        twigs = waterline.carried_count(obs, "twigs")
        flint = waterline.carried_count(obs, "flint")
        if twigs < 1 or flint < 1:
            return False
        return self._craft_one("axe", obs)

    def _craft_one(self, item, obs):
        skill = _skill(self.registry, "craft_%s" % item)
        got = _call(skill, "execute", snap=obs)
        if not _ok(got):
            return False
        if self.hippocampus is not None:
            self.hippocampus.record_craft(item, 1)
        return True

    def _axe_dead_and_dry(self, obs, target_logs, chopped):
        if chopped < 1 or _has_axe(obs):
            return False
        limit = 999 if target_logs is None else _as_target(target_logs)
        if waterline.carried_count(obs, "log") >= limit:
            return False
        if not waterline.low_targets(obs):
            return False
        twigs = waterline.carried_count(obs, "twigs")
        flint = waterline.carried_count(obs, "flint")
        return twigs < 1 or flint < 1

    def _chop_succeeded(self, result):
        if not _ok(result):
            return False
        delta = _delta(result)
        if int(delta.get("log") or 0) > 0 or int(delta.get("stumps_dug") or 0) > 0:
            return True
        # 没增量的漫游成功不算砍倒。
        if delta.get("trees_found") or delta.get("roam_dist"):
            return False
        return _code(result) in ("", "OK")

    def _note_chop(self, result, dig_stumps):
        delta = _delta(result)
        try:
            gain = max(0, int(delta.get("log") or 0))
        except (TypeError, ValueError):
            gain = 0
        try:
            dug = max(0, int(delta.get("stumps_dug") or 0))
        except (TypeError, ValueError):
            dug = 0
        if not dig_stumps:
            dug = 0
        if self.hippocampus is not None and hasattr(self.hippocampus, "add_stat"):
            self.hippocampus.add_stat("trees_chopped", 1)
            if dug:
                self.hippocampus.add_stat("stumps_dug", dug)
        return gain, dug

    def _sync_attack(self, result, obs):
        """砍树途中掉血：把 WoodcutSkill 的 hp/hp_drop 补进观测，再交给脊髓。

        真机快照只报当前血量、不报这一次掉了多少，所以 delta 里的 hp_drop
        要显式补回去，否则脊髓看不到「突发掉血」，砍树宏会一直砍到死。

        收到 UNDER_ATTACK 时人可能只剩一口血的时间：全量 observe(force=True)
        要截屏 + 时钟 OCR（真机 ~4 秒），双猎犬会在点下「回家」之前把人咬死。
        所以先走零截屏快路径：只读内存单位（~0.3s）+ read_fast，视野字段直接
        并进原 obs，保留 scene_kind / time_phase / body_armor / inventory / clock。
        只有拿不到视野（离线 stub 没有 read_nearby / perception.read_full）时，
        才退回旧的 observe(force=True)。
        """
        delta = _delta(result)
        hp = _num(delta.get("hp"))
        drop = _num(delta.get("hp_drop"))
        if not isinstance(obs, dict):
            obs = {}
        if hp is not None:
            obs["hp"] = hp
        if drop is not None and drop > 0:
            obs["hp_drop"] = drop
        near = self._read_nearby()
        if _has_view_fields(near):
            for key in ("nearby", "hostiles", "hostile_nests"):
                if isinstance(near.get(key), (list, tuple)):
                    obs[key] = list(near[key])
            fast = self._read_fast()
            if isinstance(fast, dict):
                fast_hp = _num(fast.get("hp", fast.get("health")))
                if fast_hp is not None:
                    obs["hp"] = fast_hp
                if fast.get("position") is not None:
                    obs["position"] = fast.get("position")
            if hp is not None and _num(obs.get("hp", obs.get("health"))) is None:
                obs["hp"] = hp
            # 穿护甲挨一口只掉 4 血（20 × 0.2），写回门槛跟着护甲降。
            drop_min = 4.0 if _body_armor_prefab(obs) else _ACUTE_HP_DROP
            have = _num(obs.get("hp_drop"))
            if drop is not None and drop >= drop_min and (have is None or have < drop):
                obs["hp_drop"] = drop
            return obs
        fresh = None
        try:
            fresh = self._observe(force=True)
        except Exception:
            fresh = None
        if isinstance(fresh, dict) and fresh:
            obs = fresh
        if not isinstance(obs, dict):
            obs = {}
        if hp is not None and _num(obs.get("hp", obs.get("health"))) is None:
            obs["hp"] = hp
        drop_min = 4.0 if _body_armor_prefab(obs) else _ACUTE_HP_DROP
        have = _num(obs.get("hp_drop"))
        if drop is not None and drop >= drop_min and (have is None or have < drop):
            obs["hp_drop"] = drop
        return obs

    def _safe_tree_count(self, obs):
        """刨掉敌怪/巢穴 10 格禁区后还能砍的活树数。0 就是没有安全林。"""
        return len(skill_pack.safe_choppable_trees(obs))

    def _explore_done(self, obs, mode, focus):
        n_trees = self._safe_tree_count(obs)
        if mode == "forest" and n_trees >= 2:
            if self.hippocampus is not None:
                self.hippocampus.record_forest(obs.get("position"), n_trees, now=self._now())
            return True, "发现活树林 %d 棵" % n_trees
        if mode == "replenish" and self._replenish_met(obs, focus):
            return True, "补货达标"
        return False, ""

    def _replenish_met(self, obs, focus):
        if focus:
            for name in focus:
                if waterline.carried_count(obs, name) < waterline.replenish_target(name):
                    return False
            return True
        if waterline.low_targets(obs):
            return False
        for name in _BASICS:
            if waterline.carried_count(obs, name) < waterline.replenish_target(name):
                return False
        return True

    def _sheath_torch(self, obs, force_refresh=False):
        """非夜晚把火把收回包里换上斧头。失败静默，绝不抛异常。

        force_refresh=True 用于天亮那一刻：真机 read_fast 的 equipped 恒为 None，
        旧 obs 又可能还没同步到 torch，两边都没给非空装备时全量刷一次再判断。
        夜里或临夜一律拒收——收火把等于喂查理。
        """
        try:
            if not isinstance(obs, dict):
                obs = {}
            if _phase_of(obs) in ("night", "imminent_night"):
                return False
            fast = self._read_fast()
            hands = [_equipped_prefab(snap) for snap in (fast, obs)]
            if force_refresh and not any(hands):
                self._adopt(obs, force=True)
                fast = self._read_fast()
                hands = [_equipped_prefab(snap) for snap in (fast, obs)]
            if "torch" not in hands:
                return False
            axe_name = ""
            for name in ("goldenaxe", "axe"):
                if (
                    waterline.carried_count(obs, name) > 0
                    or waterline.carried_count(fast, name) > 0
                ):
                    axe_name = name
                    break
            if not axe_name:
                return False
            skill = _skill(self.registry, "equip")
            if skill is None or not hasattr(skill, "execute"):
                return False
            skill.execute(axe_name, snap=obs)
            return True
        except Exception:
            return False

    def _sheath_torch_at_dawn(self, obs):
        """天亮了还举着火把，包里有斧就切回去，省火把耐久。失败静默。"""
        return self._sheath_torch(obs, force_refresh=True)

    def _step_frontier(self, obs, max_attempts=6, max_steps=6):
        """撞海崖当场标封锁并换向，同一步最多 max_attempts 个方向。

        白天默认 6 次尝试 × 6 步；黑夜夜探传 (1, 3) 只走一段短步，
        走完立刻回去复查火把耐久。
        """
        now = self._now()
        moved = False
        try:
            attempts = max(1, int(max_attempts))
        except (TypeError, ValueError):
            attempts = 6
        try:
            steps = max(1, int(max_steps))
        except (TypeError, ValueError):
            steps = 6
        for _attempt in range(attempts):
            if self.explorer is None:
                return False
            pos = obs.get("position")
            # 白天探图、专程补货、黑夜持火把夜探全部走同一条路：自动绕开敌怪与巢穴。
            zones = skill_pack.collect_danger_zones(obs)
            dest = self.explorer.next_frontier(
                pos, self.walls, now, danger_zones=zones,
            )
            if dest is None:
                return moved
            walked = self._walk(obs, dest, arrive=2.5, max_steps=steps)
            if _walk_aborted(walked):
                # 脊髓截断：摇杆已停，_walk 已经跑过反射。标志留给调用方收。
                return False
            if _off_route(walked) or (_failed_arrive(walked) and not self._moved_toward(obs, dest)):
                self.explorer.mark_blocked(dest)
                if self.walls is not None and hasattr(self.walls, "record"):
                    self.walls.record(skill_pack._as_xz(pos), dest, now)
                continue
            if walked is None and self.move_skill is None:
                return False
            self._land(obs, walked, dest)
            if self.explorer is not None:
                self.explorer.mark_pos(obs.get("position"), 0)
            return True
        return moved

    def _reach(self, obs, unit, xyz, arrive):
        dist = _unit_dist(obs, unit)
        if dist is not None and dist <= arrive:
            return True
        walked = self._walk(obs, xyz, arrive=arrive, max_steps=6)
        if _walk_aborted(walked):
            return False
        if _off_route(walked):
            self._blacklist_unit(unit, _BLACKLIST_S)
            self._note_wall(obs.get("position"), xyz)
            return False
        if _failed_arrive(walked) or walked is None:
            self._blacklist_unit(unit, _BLACKLIST_S)
            return False
        self._land(obs, walked, xyz)
        return True

    def _walk(self, obs, xyz, arrive=1.2, max_steps=None):
        if self.move_skill is None or not xyz:
            return None
        cur = obs.get("position") if isinstance(obs, dict) else None
        self._walk_abort = None
        steps = {"n": 0}

        def pos_fn():
            # 真机 walk_to 每拖一次摇杆就问一次。冻结的 obs 坐标会被判成没动，误报 off_route。
            steps["n"] += 1
            if steps["n"] % _NEARBY_POLL_EVERY == 0:
                self._poll_nearby(obs)
            return self._live_position(obs, cur)

        walked = skill_pack._walk(
            self.move_skill, cur, xyz, arrive=arrive, pos_fn=pos_fn,
            max_steps=max_steps, abort_fn=lambda _pos: self._walk_abort_reason(obs),
        )
        if _walk_aborted(walked):
            # 摇杆已经停了，反射动作在这里补跑一次，调用方只看 _walk_abort。
            act = self._walk_abort_reflex(obs)
            self._walk_abort = {
                "reason": str(walked.get("abort_reason") or ""),
                "reflex": act,
            }
            self._note_abort_event(act, walked)
        return walked

    def _note_abort_event(self, act, walked):
        """贴脸中断记成 hostile_near；掉血/死亡已由 _note_live_vitals 记过。"""
        if _reflex_action(act) != "escape_home":
            return
        if not _reflex_params(act).get("flee"):
            return
        reason = _reflex_text(act) or str((walked or {}).get("abort_reason") or "")
        self._note_live_event({"type": "hostile_near", "reason": reason})

    def _walk_abort_reason(self, obs):
        """走一半只认 R0：死亡或撤离。R1 备火把 / R2 关面板不打断赶路。"""
        if not isinstance(obs, dict):
            return None
        shield = self.reflex_shield
        if shield is None or not hasattr(shield, "evaluate"):
            return None
        try:
            act = shield.evaluate(obs)
        except Exception:
            return None
        if act is None or _reflex_rule(act) != "R0":
            return None
        action = _reflex_action(act)
        if action not in ("player_dead", "escape_home", "fight_hostile"):
            return None
        return _reflex_text(act) or action

    def _walk_abort_reflex(self, obs):
        """走路中断本来就只由 R0 触发，这里只补 R0。

        以前走这里会带 clock_only 再读一次轮盘（约 1 秒截屏），被猎犬追时
        这一秒正好白送。摇杆已经停了，直接按 R0 收尾。
        """
        try:
            return self._check_r0_only(obs)
        except Exception:
            return None

    def _pop_walk_abort(self):
        got = self._walk_abort
        self._walk_abort = None
        return got if isinstance(got, dict) else None

    def _land(self, obs, walked, dest):
        if not isinstance(obs, dict) or not dest:
            return
        if _off_route(walked) or _failed_arrive(walked):
            return
        pos = skill_pack._xyz_pos(obs.get("position"))
        landed = skill_pack._xyz_pos(dest)
        moved = skill_pack._xz_dist(pos, landed)
        if moved is None or moved > 1.0:
            # 真机下一帧 observe 会盖掉；离线 mock 没改坐标时按目标落点推进。
            if isinstance(walked, dict) and walked.get("position"):
                obs["position"] = list(walked.get("position"))
            elif pos is None or moved is None or moved > 1.0:
                obs["position"] = list(dest)

    def _moved_toward(self, obs, dest):
        pos = skill_pack._xyz_pos(obs.get("position") if isinstance(obs, dict) else None)
        return (skill_pack._xz_dist(pos, skill_pack._xyz_pos(dest)) or 99) <= 3.0

    def _note_wall(self, origin, target):
        now = self._now()
        if self.walls is not None and hasattr(self.walls, "record"):
            self.walls.record(skill_pack._as_xz(origin), target, now)
        if self.explorer is not None:
            self.explorer.mark_blocked(target)
        self._sync_explorer()

    def _tap_interact(self):
        if self.tap_fn is None:
            return
        skill_pack._tap(self.tap_fn, skill_pack._interact_xy(self.coords, None))

    def _blacklisted(self, unit, now):
        uid = skill_pack._uid(unit)
        if uid is None:
            return False
        exp = self._blacklist.get(uid)
        if exp is None:
            return False
        try:
            return float(now) < float(exp)
        except (TypeError, ValueError):
            return False

    def _blacklist_unit(self, unit, seconds):
        uid = skill_pack._uid(unit)
        if uid is None:
            return
        try:
            span = float(seconds)
        except (TypeError, ValueError):
            span = _BLACKLIST_S
        self._blacklist[uid] = self._now() + span

    def _sync_explorer(self):
        if self.hippocampus is None or self.explorer is None:
            return
        if hasattr(self.hippocampus, "sync_from_explorer"):
            self.hippocampus.sync_from_explorer(self.explorer)

    def _night_poll_abort(self, obs, skill, poll_idx=0, prev_hp=None):
        """守夜中途复查。离开沙盒就停；死亡/突发掉血/血低逃跑；火把熄了或耐久见底就再举一次。

        真机 read_fast 不扫背包，equipped 固定 None。那种帧不要每 2 秒全量扫堆，
        只在 poll_idx % 4 == 3（约 8 秒）force observe 一次，残血再交给 NightHold 换装。
        快读真的给了装备（离线 mock）时仍立即判断。

        穿木甲被鱼人/蜘蛛/触手拍一下只掉 6~12 血，等 hp<=60 才反应往往已经护甲
        碎裂、血线直接见底。这里用滚动基准 prev_hp 抓单次掉血，再用只升不降的
        本夜峰值抓累计掉血（穿木甲挨猎犬一口只有 4 血），并给全量轮询补上
        R0 敌怪检查：黑夜里有 merm/spider/hound/leif 走近就立刻撤。
        """
        fast = self._read_fast()
        if not isinstance(fast, dict) or not fast:
            return False
        scene = fast.get("scene_kind")
        hp = _num(fast.get("hp", fast.get("health")))
        if hp is not None and hp <= 0:
            # 幽灵界面没有回家按钮：同步写回真实血量后直接收摊，绝不空点 escape_home。
            if isinstance(obs, dict):
                obs["hp"] = hp
            return True
        if (scene and scene != "sandbox") or fast.get("in_world") is False:
            return True
        base = _num(prev_hp)
        if base is None:
            base = self._night_prev_hp
        if base is None and isinstance(obs, dict):
            base = _num(obs.get("hp", obs.get("health")))
        if hp is not None:
            self._night_prev_hp = hp
        # 峰值只升不降：滚动基准被当前低血覆盖后，穿木甲挨猎犬一口 4 血就再也
        # 凑不满单次阈值。这里记住本夜最高血量，用累计掉血兜底。
        if self._night_peak_hp is None:
            self._night_peak_hp = base if base is not None else hp
        if hp is not None and hp > self._night_peak_hp:
            self._night_peak_hp = hp
        drop = None
        if hp is not None and base is not None:
            drop = base - hp
        cumulative = None
        if hp is not None and self._night_peak_hp is not None:
            cumulative = self._night_peak_hp - hp
        if (
            (drop is not None and drop >= _NIGHT_DROP_ABORT)
            or (cumulative is not None
                and cumulative >= _NIGHT_CUMULATIVE_DROP_ABORT)
        ):
            # 单次突发和本夜累计哪个先到都算被拍中，报大的那个数给复盘用。
            hit = max(drop or 0, cumulative or 0)
            hold = obs if isinstance(obs, dict) else {}
            hold["hp"] = hp
            hold["hp_drop"] = hit
            self._escape(hold, act={
                "rule_id": "R0", "action": "escape_home",
                "params": {"hp_drop": hit},
                "reason": "黑夜守夜突发掉血 -%s" % hit,
            })
            return True
        if hp is not None and hp <= _NIGHT_HP:
            if isinstance(obs, dict):
                obs["hp"] = hp
            self._escape(obs)
            return True
        if fast.get("equipped") is None:
            try:
                idx = int(poll_idx)
            except (TypeError, ValueError):
                idx = 0
            if idx % 4 != 3:
                return False
            fresh = self._observe(force=True)
            hold = obs
            if isinstance(fresh, dict) and fresh:
                hold = self._merge_obs(obs, fresh)
            if not isinstance(hold, dict):
                hold = {}
            # 黑夜里有鱼人/蜘蛛/猎犬/树精走近：_check_r0_only 内部已执行撤离。
            if self._check_r0_only(hold) is not None:
                return True
            if not _torch_fading(fresh if isinstance(fresh, dict) else {}):
                return False
            got = _call(skill, "execute", snap=hold)
            if got is not None and not _ok(got):
                self._escape(hold if isinstance(hold, dict) else obs)
                return True
            return False
        if not _torch_fading(fast):
            return False
        fresh = self._observe(force=True)
        hold = obs
        if isinstance(fresh, dict) and fresh:
            hold = self._merge_obs(obs, fresh)
        if not isinstance(hold, dict):
            hold = {}
        if self._check_r0_only(hold) is not None:
            return True
        got = _call(skill, "execute", snap=hold)
        if got is not None and not _ok(got):
            self._escape(hold if isinstance(hold, dict) else obs)
            return True
        return False

    def _live_position(self, obs, fallback):
        """快读一次同时同步三维和坐标，别再只要 position 把血丢掉。"""
        fast = self._read_fast()
        if isinstance(fast, dict) and fast:
            self._sync_live(obs, fast)
        if isinstance(fast, dict):
            pos = fast.get("position")
            if skill_pack._xyz_pos(pos) is not None:
                return pos
        if isinstance(obs, dict):
            pos = obs.get("position")
            if skill_pack._xyz_pos(pos) is not None:
                return pos
        return fallback

    def _sync_live(self, obs, fast=None):
        """单线程近实时同步：hp/hunger/sanity/position/scene 直接写回 obs。

        read_fast 本来一次就带回这些字段，旧路径只取 position，等于每步白读。
        掉血 ≥10 记一次性 hp_drop 事件；沙盒 hp<=0 记 player_dead。
        """
        if not isinstance(obs, dict):
            return None
        if fast is None:
            fast = self._read_fast()
        if not isinstance(fast, dict) or not fast:
            return None
        for key in ("hp", "health", "hunger", "sanity"):
            val = fast.get(key)
            if _num(val) is not None:
                obs[key] = val
        pos = fast.get("position")
        if skill_pack._xyz_pos(pos) is not None and isinstance(pos, (list, tuple)):
            obs["position"] = list(pos)
        scene = fast.get("scene_kind")
        if scene:
            obs["scene_kind"] = scene
        if "in_world" in fast and fast.get("in_world") is not None:
            obs["in_world"] = fast.get("in_world")
        self._note_live_vitals(obs)
        callback = self.on_live_sync
        if callable(callback):
            try:
                callback(obs)
            except Exception:
                pass
        return obs

    def _note_live_vitals(self, obs):
        hp = _num(obs.get("hp", obs.get("health")))
        if hp is None:
            return
        sandbox = obs.get("scene_kind") == "sandbox"
        prev = self._last_live_hp
        if sandbox and prev is not None and hp < prev:
            drop = prev - hp
            if drop >= _ACUTE_HP_DROP:
                obs["hp_drop"] = drop
                self._note_live_event({
                    "type": "hp_drop", "from": prev, "to": hp, "delta": -drop,
                })
        if sandbox and hp <= 0:
            if not self._live_dead_noted:
                self._live_dead_noted = True
                self._note_live_event({"type": "player_dead", "hp": 0})
        elif hp > 0:
            self._live_dead_noted = False
        self._last_live_hp = hp

    def _note_live_event(self, event):
        if not isinstance(event, dict):
            return None
        row = dict(event)
        self._live_events.append(row)
        if len(self._live_events) > _LIVE_EVENT_CAP:
            del self._live_events[:-_LIVE_EVENT_CAP]
        return row

    def drain_live_events(self):
        """把攒下的急性变化交给大脑层记账。取走即清空。"""
        events = list(self._live_events)
        self._live_events = []
        return events

    def _poll_nearby(self, obs):
        """沙盒走路中低频刷新视野。单线程，只读内存，绝不 allow_discover。"""
        if not isinstance(obs, dict) or obs.get("scene_kind") != "sandbox":
            return False
        now = self._now()
        try:
            last = float(self._last_nearby_poll_ts or 0.0)
        except (TypeError, ValueError):
            last = 0.0
        if now - last < _NEARBY_POLL_S:
            return False
        self._last_nearby_poll_ts = now
        fresh = self._read_nearby()
        if not isinstance(fresh, dict):
            return False
        merged = False
        nearby = fresh.get("nearby")
        if isinstance(nearby, list):
            obs["nearby"] = nearby
            merged = True
        hostiles = fresh.get("hostiles")
        if isinstance(hostiles, list):
            obs["hostiles"] = hostiles
            merged = True
        nests = fresh.get("hostile_nests")
        if isinstance(nests, list):
            obs["hostile_nests"] = nests
            merged = True
        return merged

    def _read_nearby(self):
        sens = self.sensory
        fn = getattr(sens, "read_nearby", None) if sens is not None else None
        if callable(fn):
            try:
                got = fn()
            except Exception:
                got = None
            if isinstance(got, list):
                return {"nearby": got}
            if isinstance(got, dict):
                return got
        perc = getattr(sens, "perception", None) if sens is not None else None
        fn = getattr(perc, "read_full", None) if perc is not None else None
        if not callable(fn):
            return None
        try:
            snap = fn(force=True)
        except TypeError:
            try:
                snap = fn()
            except Exception:
                return None
        except Exception:
            return None
        if not isinstance(snap, dict):
            return None
        return {
            "nearby": snap.get("nearby"),
            "hostiles": snap.get("hostiles"),
            "hostile_nests": snap.get("hostile_nests"),
        }

    def _read_fast(self):
        fn = getattr(self.sensory, "read_fast", None)
        if not callable(fn):
            return None
        try:
            got = fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def _read_inventory(self):
        """轻量背包。没有这个方法（离线 mock）或读失败就 None，调用方回退全量观测。"""
        sens = self.sensory
        fn = getattr(sens, "read_inventory", None) if sens is not None else None
        if not callable(fn):
            return None
        try:
            got = fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def _merge_light_fields(self, obs, src, keys, only_present=True):
        if not isinstance(obs, dict) or not isinstance(src, dict):
            return obs
        for key in keys:
            if only_present and key not in src:
                continue
            # 位置/血量的 None 不覆盖旧值；背包字段允许显式 None（卸下装备）。
            if src.get(key) is None and key not in (
                "inventory", "inventory_items", "equipped", "equipped_items",
                "body_armor", "hotbar_items", "warehouse",
            ):
                continue
            obs[key] = src.get(key)
        return obs

    def _refresh_harvest_obs(self, obs):
        """砍完一棵后的轻量刷新。视野和背包都在才跳过 1.5s 全量截屏。

        任一不可用（离线 stub）立刻回退 _observe(force=True)，旧单测行为不变。
        """
        near = self._read_nearby()
        inv = self._read_inventory()
        if not (_has_view_fields(near) and isinstance(inv, dict) and inv):
            fresh = self._observe(force=True)
            return fresh if isinstance(fresh, dict) and fresh else (
                obs if isinstance(obs, dict) else {}
            )
        if not isinstance(obs, dict):
            obs = {}
        self._merge_light_fields(obs, near, (
            "nearby", "choppable_trees", "diggable_stumps",
            "hostiles", "hostile_nests", "position",
        ))
        self._merge_light_fields(obs, inv, (
            "inventory", "inventory_items", "equipped", "equipped_items",
            "body_armor", "bag_free_slots", "hotbar_items",
        ))
        fast = self._read_fast()
        if isinstance(fast, dict):
            for key in ("hp", "hunger", "sanity", "position"):
                if fast.get(key) is not None:
                    obs[key] = fast.get(key)
        return obs

    def _refresh_home_bag(self, obs, need_warehouse=False):
        """家园存仓中间刷新。轻量背包够用就跳过全量扫。

        需要同步仓库水位、但这次读数没有 warehouse_used 时，仍走全量观测，
        绝不拿半份背包把仓库空格写丢。
        """
        if not isinstance(obs, dict):
            obs = {}
        inv = self._read_inventory()
        use_light = isinstance(inv, dict) and bool(inv)
        # 要同步仓库水位时，缺 warehouse_used / 空格就当这次轻量读不够，回退全量。
        if use_light and need_warehouse and (
            "warehouse_used" not in inv or "warehouse_free_slots" not in inv
        ):
            use_light = False
        if not use_light:
            fresh = self._observe(force=True)
            if isinstance(fresh, dict) and fresh:
                return fresh
            return obs
        self._merge_light_fields(obs, inv, (
            "inventory", "inventory_items", "equipped", "equipped_items",
            "body_armor", "bag_free_slots", "hotbar_items",
            "warehouse", "warehouse_used", "warehouse_capacity",
            "warehouse_free_slots", "warehouse_log", "warehouse_boards",
            "warehouse_log_partial",
        ))
        return obs

    def _refresh_torch_view(self, obs):
        """捡火把后合并背包和视野。任一不可用就一次全量观测，不连刷两次。"""
        if not isinstance(obs, dict):
            return obs
        inv = self._read_inventory()
        near = self._read_nearby()
        inv_ok = isinstance(inv, dict) and bool(inv)
        near_ok = isinstance(near, dict) and _has_view_fields(near)
        if not inv_ok or not near_ok:
            fresh = self._observe(force=True)
            if isinstance(fresh, dict) and fresh and fresh is not obs:
                obs.clear()
                obs.update(fresh)
            return obs
        self._merge_light_fields(obs, inv, (
            "inventory", "inventory_items", "equipped", "equipped_items",
            "body_armor", "bag_free_slots", "hotbar_items",
        ))
        self._merge_light_fields(obs, near, (
            "nearby", "position", "hostiles", "hostile_nests",
        ))
        return obs

    def _merge_obs(self, obs, fresh):
        if not isinstance(fresh, dict) or not fresh:
            return obs if isinstance(obs, dict) else {}
        if fresh is obs or not isinstance(obs, dict):
            return fresh if not isinstance(obs, dict) else obs
        obs.clear()
        obs.update(fresh)
        return obs

    def _observe(self, force=False):
        sens = self.sensory
        fn = getattr(sens, "observe", None) if sens is not None else None
        if not callable(fn):
            return {}
        try:
            snap = fn(force=force)
        except TypeError:
            try:
                snap = fn()
            except Exception:
                return {}
        except Exception:
            return {}
        return snap if isinstance(snap, dict) else {}

    def _adopt(self, obs, force=True):
        fresh = self._observe(force=force)
        if not isinstance(fresh, dict) or not fresh:
            return obs if isinstance(obs, dict) else {}
        if fresh is obs:
            return obs
        if isinstance(obs, dict):
            # 保留调用方手里的同一份字典，测试里的世界状态才不会丢。
            obs.clear()
            obs.update(fresh)
            return obs
        return fresh

    def _clock_only(self):
        fn = getattr(self.sensory, "check_clock_only", None)
        if not callable(fn):
            return None
        try:
            got = fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def _invalidate(self):
        perc = getattr(self.sensory, "perception", None)
        if perc is not None and hasattr(perc, "invalidate"):
            try:
                perc.invalidate()
            except Exception:
                pass

    def _now(self):
        try:
            return float(self.now_fn())
        except Exception:
            return time.time()

    def _home_can_rest(self, obs):
        level = obs.get("home_level") if isinstance(obs, dict) else None
        if level is None:
            return True
        try:
            return float(level) <= 5
        except (TypeError, ValueError):
            return True

    def _deposit_actual(self, got):
        delta = _delta(got)
        if "deposited" not in delta:
            return 0
        try:
            return int(delta.get("deposited") or 0)
        except (TypeError, ValueError):
            return 0

    def _harvest_stop(self, ok, stop, summary, chopped, log_gain, stumps, obs, reflex=None):
        return self._finish(
            "harvest_forest", ok, stop, summary,
            delta={"log": log_gain, "trees": chopped, "stumps_dug": stumps},
            reflex=reflex, steps=chopped,
        )

    def _finish_walk_abort(self, kind, abort, steps=0, delta=None):
        """走路被脊髓截断时的统一收尾：反射已跑过，只翻成宏结果交回上层。"""
        abort = abort if isinstance(abort, dict) else {}
        act = abort.get("reflex")
        text = _reflex_text(act) or str(abort.get("reason") or "")
        return self._finish(
            kind, False, _reflex_stop(act), text or "走路中途因危险中断",
            delta=delta, reflex=act, steps=steps,
        )

    def _finish(self, kind, ok, stop, summary, delta=None, reflex=None, steps=0):
        if stop not in _STOPS:
            stop = _map_stop(stop)
        text = str(summary or stop)
        if self.hippocampus is not None and hasattr(self.hippocampus, "record_event"):
            self.hippocampus.record_event(kind, text, ok=bool(ok), now=self._now())
        return MacroResult(
            ok=bool(ok), stop_reason=stop, summary=text,
            delta=dict(delta or {}), reflex=reflex, steps=int(steps or 0),
        )


def _has_live_bag(snap):
    if not isinstance(snap, dict) or not snap:
        return False
    if isinstance(snap.get("inventory"), dict):
        return True
    return isinstance(snap.get("inventory_items"), list)


_VIEW_FIELDS = ("nearby", "hostiles", "hostile_nests")


def _has_view_fields(snap):
    """这份视野快照有没有真读到单位列表。三项全是 None 就当没读到，走全量观测。"""
    if not isinstance(snap, dict):
        return False
    return any(isinstance(snap.get(k), (list, tuple)) for k in _VIEW_FIELDS)


def _body_armor_prefab(snap):
    """身上穿着的护甲 prefab。真机在 body_armor，旧快照从 equipped_items 兜底。"""
    if not isinstance(snap, dict):
        return ""
    body = snap.get("body_armor")
    if isinstance(body, dict):
        return str(body.get("prefab") or body.get("name") or "")
    if isinstance(body, str):
        return body
    rows = snap.get("equipped_items")
    if isinstance(rows, list):
        for it in rows:
            if not isinstance(it, dict):
                continue
            try:
                slot = int(it.get("equip_slot"))
            except (TypeError, ValueError):
                continue
            if slot == 2:
                return str(it.get("prefab") or it.get("name") or "")
    return ""


# 背包槽位。数值同 gamestate_fast.BAG_EQUIP：这里只做快照上的轻量判定，
# 不为了一个常量把整条内存拆包链路 import 进小脑。
_ARMOR_BAG_EQUIP = 3


def _body_armor_item_id(snap):
    """身上那件护甲的 item_obj_id。旧快照没有就 None。"""
    if not isinstance(snap, dict):
        return None
    body = snap.get("body_armor")
    if not isinstance(body, dict):
        return None
    try:
        return int(body.get("item_obj_id"))
    except (TypeError, ValueError):
        return None


def _bag_armorwood(snap):
    """背包主槽里有没有还能穿的木甲。

    真机背包里的木甲也带 equip_slot=2，穿在身上和背在包里只能按 bag_type
    区分：bag_type==3 是身上装备槽，bag_type==1 才是主背包。所以这里不再按
    equip_slot 过滤，只排除装备槽那行和 body_armor 同一 item_obj_id 的镜像。
    """
    if not isinstance(snap, dict):
        return False
    items = snap.get("inventory_items")
    if not isinstance(items, list):
        return False
    worn_id = _body_armor_item_id(snap)
    for it in items:
        if not isinstance(it, dict):
            continue
        if str(it.get("prefab") or it.get("name") or "") != "armorwood":
            continue
        try:
            bag_type = int(it.get("bag_type"))
        except (TypeError, ValueError):
            bag_type = None
        if bag_type == _ARMOR_BAG_EQUIP:
            continue
        try:
            item_id = int(it.get("item_obj_id"))
        except (TypeError, ValueError):
            item_id = None
        if item_id is not None and worn_id is not None and item_id == worn_id:
            continue
        return True
    return False


def _bag_looks_lazy(snap):
    """家园背包疑似懒加载：有格子明细，但主背包那 9 格（bag_type 1 / slot 0..9）一格都没读到。"""
    if not isinstance(snap, dict):
        return False
    items = snap.get("inventory_items")
    if not isinstance(items, list) or not items:
        return False
    for it in items:
        if not isinstance(it, dict):
            continue
        bt = it.get("bag_type", it.get("bag_key"))
        if bt is not None:
            try:
                if int(bt) != 1:
                    continue
            except (TypeError, ValueError):
                continue
        try:
            slot = int(it.get("slot"))
        except (TypeError, ValueError):
            continue
        if 0 <= slot <= 9:
            return False
    return True


def _equipped_prefab(snap):
    if not isinstance(snap, dict):
        return ""
    eq = snap.get("equipped")
    if isinstance(eq, str):
        return eq
    if isinstance(eq, dict):
        return str(eq.get("prefab") or eq.get("name") or "")
    return ""


def _phase_of(snap):
    """当前相位：clock.phase 优先，其次 time_phase。"""
    if not isinstance(snap, dict):
        return ""
    clock = snap.get("clock")
    if isinstance(clock, dict) and clock.get("phase"):
        return str(clock.get("phase"))
    return str(snap.get("time_phase") or "")


def _hand_torch_dur(snap):
    """手里那根火把的已知耐久。不是火把或读不到就 None。"""
    if not isinstance(snap, dict):
        return None
    eq = snap.get("equipped")
    if isinstance(eq, dict):
        if str(eq.get("prefab") or eq.get("name") or "") != "torch":
            return None
        for key in ("dur", "durability", "left", "useLeft", "uses"):
            if eq.get(key) is not None:
                return _num(eq.get(key))
        return _num(snap.get("equipped_dur"))
    if eq == "torch":
        return _num(snap.get("equipped_dur"))
    return None


def _best_bag_torch_dur(snap):
    """背包里（不含手上）耐久最高的备用火把。没有就 None。"""
    items = snap.get("inventory_items") if isinstance(snap, dict) else None
    if not isinstance(items, list):
        return None
    best = None
    for it in items:
        if not isinstance(it, dict) or str(it.get("prefab") or "") != "torch":
            continue
        dur = _num(it.get("dur", it.get("durability")))
        if dur is None:
            continue
        if best is None or dur > best:
            best = dur
    return best


def _torch_fading(fast):
    if not isinstance(fast, dict) or "equipped" not in fast:
        return False
    eq = fast.get("equipped")
    pref = None
    dur = None
    if isinstance(eq, str):
        pref = eq
    elif isinstance(eq, dict):
        pref = eq.get("prefab") or eq.get("name")
        for key in ("dur", "durability", "left", "useLeft", "uses"):
            if eq.get(key) is not None:
                dur = _num(eq.get(key))
                break
    if pref != "torch":
        return True
    if dur is None:
        dur = _num(fast.get("equipped_dur"))
    if dur is None:
        return False
    return dur <= _TORCH_RELIGHT


def _as_target(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _landmark_xyz(xy):
    if isinstance(xy, dict):
        x = xy.get("x")
        z = xy.get("z", xy.get("y"))
        try:
            return [float(x), 0.0, float(z)]
        except (TypeError, ValueError):
            return None
    return skill_pack._xyz_pos(xy)
