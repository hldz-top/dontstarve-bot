#!/usr/bin/env python3
"""0-token 脊髓快反射。只保命，不写回仓、家园休息或任何前置策略。

R0 沙盒痛觉：怪贴脸或低血撤离；突然掉血也算贴脸级危险。
猎犬/猎犬变种/爬行暗影怪这类高速追击的怪，12 格就开始撤，别等它咬上来。
hp<=0 是幽灵界面，直接 player_dead 停手，不点回家。
低理智/低饥饿只吃人类安全食物。树枝、草、木头等原料即使配置表标了饥饿值也不吃。
can_eat=False 时不发进食，直接回 ≤5 级家园免费回满。
R1 沙盒临夜：day 与 dusk 在距夜 ≤30° 且无火把有原料时静默备 1 根
（盛夏极短黄昏轮盘仍可能报 day），不打断干活。
imminent_night / night 才举火把或撤离。
R2 任意场景：遮挡面板关掉。waiting / loading 不算遮挡。

R0 还有一条「自卫反杀」：白天/黄昏、hp≥85、长矛在手、木甲在身、12 格内只有
1~2 只打得过的普通怪（猎犬/蜘蛛/角蛙）、攻击键已验证 —— 五条同时满足才换矛开打。
缺一条都还是回家。黑夜/临夜绝不熄火换矛，树精/触手/暗影怪/Boss 一律不打。
"""
from dataclasses import dataclass, field

import domain_kb
import waterline


# 8 格是蜘蛛网外的预警线：4.5 格才反应，等于先贴脸读条再被咬死。
FLEE_DIST = 8.0
# 猎犬实测约 10 单位/秒，8 格也只够它咬一口。高速追击怪提前到 12 格撤。
FAST_HOSTILE_FLEE_DIST = 12.0
# 名单在 domain_kb，小脑的禁区半径查的是同一份。
FAST_HOSTILE_PREFABS = domain_kb.FAST_HOSTILE_PREFABS
# 一次快读就掉这么多血，按贴脸处理，不等 hp 掉到红线。
ACUTE_HP_DROP = 10
HP_RED = 60
SANITY_RED = 45
HUNGER_RED = 25
FATAL_HP = -10
PREP_TORCH_DEG = 30.0
# 自卫反杀五重门槛：血线、矛+甲、怪数上限、半径、时间相位。缺一条一律回家。
FIGHT_HP_MIN = 85
FIGHT_HOSTILE_RADIUS = 12.0
FIGHT_MAX_HOSTILES = 2
# 能穿的护甲。armorwood 是木甲，armorgrass 是草甲，都算身体防御。
_ARMOR_PREFABS = ("armorwood", "armorgrass")
_FIGHT_PHASES = ("day", "dusk")
_HOUSE_BAGS = (6, 10, 11)
_DUR_KEYS = ("dur", "durability", "left", "useLeft", "uses")


@dataclass
class ReflexAction:
    rule_id: str
    action: str
    params: dict = field(default_factory=dict)
    reason: str = ""


class ReflexShield:
    def __init__(self, can_eat=True, coords=None, can_fight=None):
        # 默认 True，离线单测仍走“有安全食物就吃”。真机未标定进食按钮时关掉。
        self.can_eat = bool(can_eat)
        self.coords = coords
        # 攻击键可用性：显式给 can_fight 就听它；给了坐标表就查 btn_attack 是否
        # verified；都没有（离线单测）按可用处理，真实装配一定传 coords。
        if can_fight is not None:
            self.can_fight = bool(can_fight)
        elif coords is not None:
            self.can_fight = _coords_verified(coords, "btn_attack")
        else:
            self.can_fight = True

    def _attack_ready(self):
        return bool(self.can_fight)

    def evaluate(self, obs):
        if not isinstance(obs, dict):
            return None
        if obs.get("scene_kind") == "sandbox":
            hit = self._r0(obs)
            if hit:
                return hit
            hit = self._r1(obs)
            if hit:
                return hit
        return self._r2(obs)

    def _r0(self, obs):
        hp = _num(obs.get("hp", obs.get("health")))
        # 死亡守卫排第一：幽灵界面没有回家按钮，逃跑只会空点。
        if hp is not None and hp <= 0 and _in_sandbox(obs):
            return ReflexAction(
                "R0", "player_dead", {"hp": 0},
                "角色已死亡(hp=0)，停止自动操作等待人工处理",
            )
        drop = _num(obs.get("hp_drop"))
        acute = drop is not None and drop >= ACUTE_HP_DROP and _in_sandbox(obs)
        flee, why, threat_pos = _face(obs)
        # 自卫反杀：只在掉血/贴脸报警时评估，五条硬门槛全过才换矛开打。
        # 未跌破 HP_RED 才评估；hp<=60 连评估都不做，直接撤。
        if (_in_sandbox(obs) and (acute or flee)
                and not (hp is not None and 0 < hp <= HP_RED)):
            fight = self._can_fight_hostiles(obs, hp)
            if fight is not None:
                active, fwhy = fight
                params = {
                    "targets": _fight_targets(active),
                    "count": len(active),
                    "why": fwhy or why,
                }
                pos = _nearest_threat_pos(active)
                if pos is not None:
                    params["threat_pos"] = pos
                return ReflexAction(
                    "R0", "fight_hostile", params,
                    "沙盒自卫反杀：hp=%s，%s" % (_fmt(hp), params["why"]),
                )
        if acute:
            return ReflexAction(
                "R0", "escape_home", {"hp_drop": drop},
                "沙盒保命：突发掉血 -%s" % _fmt(drop),
            )
        if flee or (hp is not None and 0 < hp <= HP_RED):
            bits = []
            if flee:
                bits.append("怪物贴脸 %s" % why)
            if hp is not None and 0 < hp <= HP_RED:
                bits.append("hp=%s≤%s" % (_fmt(hp), HP_RED))
            params = {"flee": True, "why": why} if flee else {}
            if flee and threat_pos is not None:
                # 小脑拿到威胁坐标才能先朝反方向拉距离，再安全回城。
                params["threat_pos"] = threat_pos
            return ReflexAction("R0", "escape_home", params, "沙盒保命：" + "；".join(bits))
        san = _num(obs.get("sanity"))
        if san is not None and 0 <= san <= SANITY_RED:
            if not self.can_eat:
                return ReflexAction(
                    "R0", "escape_home", {},
                    "理智 %s≤%s，真机不空点进食，回≤5级家园免费回满三维" % (
                        _fmt(san), SANITY_RED,
                    ),
                )
            food = _best_safe_food(obs, "sanity")
            if food:
                return ReflexAction(
                    "R0", "eat_recovery",
                    {"stat": "sanity", "prefab": food},
                    "理智 %s≤%s，吃 %s" % (_fmt(san), SANITY_RED, food),
                )
            return ReflexAction("R0", "escape_home", {}, "理智过低且没有安全回理智食物")
        hun = _num(obs.get("hunger"))
        if hun is not None and 0 <= hun <= HUNGER_RED:
            if not self.can_eat:
                return ReflexAction(
                    "R0", "escape_home", {},
                    "饥饿 %s≤%s，真机不空点进食，回≤5级家园免费回满三维" % (
                        _fmt(hun), HUNGER_RED,
                    ),
                )
            food = _best_safe_food(obs, "hunger")
            if food:
                return ReflexAction(
                    "R0", "eat_recovery",
                    {"stat": "hunger", "prefab": food},
                    "饥饿 %s≤%s，吃 %s" % (_fmt(hun), HUNGER_RED, food),
                )
            return ReflexAction("R0", "escape_home", {}, "饥饿过低且没有安全口粮")
        return None

    def _can_fight_hostiles(self, obs, hp):
        """五重安全门槛。全过返回 (active, why)，缺一条返回 None（调用方回退撤离）。

        1. hp ≥ FIGHT_HP_MIN(85)；2. 长矛在手/在包，且木甲/草甲已穿上或随身带着
        （带着的由 FightHostileSkill 开打前穿上）；
        3. 12 格内活跃普通怪 1~2 只，且每只都在可反杀名单；
        4. 相位明确是 day/dusk（黑夜绝不熄火换矛）；5. 攻击键已核验可用。
        """
        if not self._attack_ready():
            return None
        if hp is None or hp < FIGHT_HP_MIN:
            return None
        if waterline.carried_count(obs, "spear") <= 0:
            return None
        if not _owns_armor(obs):
            return None
        phase = _phase(obs)
        if phase not in _FIGHT_PHASES:
            return None
        active = _active_hostiles(obs, FIGHT_HOSTILE_RADIUS)
        if not active or len(active) > FIGHT_MAX_HOSTILES:
            return None
        for unit in active:
            if not domain_kb.is_fightable_hostile(unit):
                return None
        names = "、".join(str(u.get("prefab") or u.get("name")) for u in active[:3])
        why = "%d 只 %s，%s，满装持矛" % (len(active), names, phase)
        return active, why

    def _r1(self, obs):
        phase = _phase(obs)
        # day / dusk 统一：距夜 ≤30° 且无火把有原料才静默备一根。
        # 盛夏黄昏可能短于 30°，轮盘仍报 day，也要提前约 40 秒备好。
        # 正常白天（deg > 30° 或没有余量）依旧放行。
        if phase in ("day", "dusk"):
            deg = _num((obs.get("clock") or {}).get("deg_to_night"))
            if deg is None or deg > PREP_TORCH_DEG:
                return None
            if not _usable_torch(obs) and _torch_mats(obs):
                return ReflexAction(
                    "R1", "prep_torch",
                    {"reason": "craft_torch_before_night"},
                    "距夜≤30°无火把，提前备 1 根火把",
                )
            return None
        if phase not in ("imminent_night", "night"):
            return None
        if _usable_torch(obs):
            return ReflexAction(
                "R1", "night_hold", {"reason": "torch"},
                "临夜/夜，秒举火把",
            )
        if _torch_mats(obs):
            return ReflexAction(
                "R1", "night_hold", {"reason": "craft_torch"},
                "临夜/夜，草枝够，现场搓火把",
            )
        return ReflexAction("R1", "escape_home", {}, "临夜/夜且无火把无原料，撤离")

    def _r2(self, obs):
        panel = obs.get("panel")
        if not panel or panel in ("waiting", "loading"):
            return None
        return ReflexAction("R2", "clear_panel", {"panel": panel}, "面板 %s 遮挡" % panel)


def _fmt(n):
    if isinstance(n, float) and n == int(n):
        return str(int(n))
    return str(n)


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _phase(obs):
    clock = obs.get("clock")
    if isinstance(clock, dict) and clock.get("phase"):
        return clock.get("phase")
    return obs.get("time_phase")


def _coords_verified(coords, key):
    """坐标表里这一项是否 verified。形状不认识就按未验证处理。"""
    if coords is None:
        return False
    if hasattr(coords, "verified"):
        try:
            return bool(coords.verified(key))
        except Exception:
            return False
    if isinstance(coords, dict):
        ent = coords.get(key)
        return isinstance(ent, dict) and bool(ent.get("verified"))
    return False


def _unit_key(unit):
    """去重键。没有 unit_id/id 时按对象身份，别把三只同名猎犬折成一只。"""
    for key in ("unit_id", "id", "uid", "obj", "addr"):
        if unit.get(key) is not None:
            return (key, str(unit.get(key)))
    return ("obj", id(unit))


def _active_hostiles(obs, radius):
    """hostiles + nearby 去重后，半径内还活着的敌怪（巢穴不算）。"""
    import domain_kb
    out = []
    seen = set()
    for source in ("hostiles", "nearby"):
        rows = obs.get(source)
        if not isinstance(rows, (list, tuple)):
            continue
        for unit in rows:
            if not isinstance(unit, dict):
                continue
            if not domain_kb.is_hostile_unit(unit) or domain_kb.is_hostile_nest_unit(unit):
                continue
            dist = _num(unit.get("dist"))
            if dist is None or dist > radius:
                continue
            key = _unit_key(unit)
            if key in seen:
                continue
            seen.add(key)
            out.append(unit)
    return out


def _fight_targets(active):
    """给技能/日志的紧凑目标表。坐标缺 x/z 就不编。"""
    out = []
    for unit in active or []:
        row = {
            "prefab": unit.get("prefab") or unit.get("name"),
            "dist": _num(unit.get("dist")),
        }
        pos = _threat_pos(unit)
        if pos is not None:
            row["x"], row["z"] = pos[0], pos[2]
        out.append(row)
    return out


def _nearest_threat_pos(active):
    best = None
    best_d = None
    for unit in active or []:
        pos = _threat_pos(unit)
        if pos is None:
            continue
        dist = _num(unit.get("dist"))
        if dist is None:
            dist = 0.0
        if best is None or dist < best_d:
            best, best_d = pos, dist
    return best


def _body_armor_prefab(obs):
    body = obs.get("body_armor") if isinstance(obs, dict) else None
    if isinstance(body, dict):
        return body.get("prefab") or body.get("name")
    if isinstance(body, str):
        return body or None
    rows = obs.get("equipped_items") if isinstance(obs, dict) else None
    if isinstance(rows, list):
        for it in rows:
            if not isinstance(it, dict):
                continue
            try:
                slot = int(it.get("equip_slot"))
            except (TypeError, ValueError):
                continue
            if slot == 2:
                return it.get("prefab") or it.get("name")
    return None


def _wears_armor(obs):
    """身上真穿着木甲/草甲（身体槽 equip_slot=2）。"""
    return _body_armor_prefab(obs) in _ARMOR_PREFABS


def _owns_armor(obs):
    """木甲/草甲已穿上，或至少随身带着。带着的那件由清怪技能开打前穿上。"""
    if _wears_armor(obs):
        return True
    for prefab in _ARMOR_PREFABS:
        if waterline.carried_count(obs, prefab) > 0:
            return True
    return False


def _known_hostile(unit):
    """引擎级通用判敌。地上 flint/花/被动生物由 domain_kb 白名单排除。

    静态巢穴（spider_cocoon）不算活怪，这里返 False：认识它是为了绕开，
    不是为了回家。
    """
    import domain_kb
    return bool(domain_kb.is_hostile_unit(unit))


def _in_sandbox(obs):
    return isinstance(obs, dict) and obs.get("scene_kind") == "sandbox"


def _fast_hostile(unit):
    """猎犬/火猎犬/冰猎犬/爬行暗影怪/尖牙暗影怪：跑得比 4.5 格反应快。

    手游 prefab 带 _build/_mob/_monster 后缀（hound_build / firehound_build），
    去掉引擎后缀再比，否则高速怪按 4.5 格反应，来不及撤。
    """
    if not isinstance(unit, dict):
        return False
    prefab = str(unit.get("prefab") or "").strip().lower()
    if not prefab:
        return False
    if prefab in FAST_HOSTILE_PREFABS:
        return True
    import domain_kb
    stem = domain_kb.engine_prefab(prefab)
    return bool(stem) and stem in FAST_HOSTILE_PREFABS


def _flee_limit(unit):
    return FAST_HOSTILE_FLEE_DIST if _fast_hostile(unit) else FLEE_DIST


def _face(obs):
    """贴脸判定。返回 (flee, why, threat_pos)。威胁坐标缺 x/z 就是 None。"""
    for h in obs.get("hostiles") or []:
        if not isinstance(h, dict):
            continue
        d = _num(h.get("dist"))
        if d is None or d > _flee_limit(h):
            continue
        # 无 prefab 的旧 mock 仍放行；带了名字就必须是真怪物或 hostile=True。
        if h.get("prefab") and not _known_hostile(h):
            continue
        return True, "%s@%s" % (h.get("prefab"), d), _threat_pos(h)
    nearby = obs.get("nearby") or []
    if not isinstance(nearby, (list, tuple)):
        return False, None, None
    for u in nearby:
        if not _known_hostile(u):
            continue
        d = _num(u.get("dist"))
        if d is not None and d <= _flee_limit(u):
            return True, "%s@%s" % (u.get("prefab"), d), _threat_pos(u)
    return False, None, None


def _threat_pos(unit):
    """威胁的世界坐标。只有 x 和 z 都在才给，缺一个就 None，绝不编 0。"""
    if not isinstance(unit, dict):
        return None
    if unit.get("x") is None or unit.get("z") is None:
        return None
    try:
        return [float(unit.get("x")), 0.0, float(unit.get("z"))]
    except (TypeError, ValueError):
        return None


def _prefab(obj):
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return obj.get("prefab") or obj.get("name")
    return None


def _dur(obj):
    if not isinstance(obj, dict):
        return None
    for key in _DUR_KEYS:
        if obj.get(key) is not None:
            return _num(obj.get(key))
    return None


def _torch_ok(obj):
    if _prefab(obj) != "torch":
        return False
    dur = _dur(obj)
    return dur is None or dur > 0


def _usable_torch(obs):
    if _torch_ok(obs.get("equipped")):
        return True
    saw = False
    for key in ("inventory_items", "equipped_items", "hotbar_items"):
        rows = obs.get(key)
        if not isinstance(rows, list):
            continue
        for it in rows:
            if not isinstance(it, dict) or it.get("prefab") != "torch":
                continue
            saw = True
            if _torch_ok(it):
                return True
    if saw:
        return False
    return waterline.carried_count(obs, "torch") > 0


def _torch_mats(obs):
    return (waterline.carried_count(obs, "cutgrass") >= 2
            and waterline.carried_count(obs, "twigs") >= 2)


def _carry_map(obs):
    """随身食物表。不读 warehouse。"""
    out = {}
    inv = obs.get("inventory")
    if isinstance(inv, dict):
        for key, val in inv.items():
            try:
                out[str(key)] = int(val)
            except (TypeError, ValueError):
                out[str(key)] = 1
    items = obs.get("inventory_items")
    if isinstance(items, list) and not isinstance(inv, dict):
        for it in items:
            if not isinstance(it, dict) or not it.get("prefab"):
                continue
            bt = it.get("bag_type", it.get("bag_key"))
            try:
                if int(bt) in _HOUSE_BAGS:
                    continue
            except (TypeError, ValueError):
                pass
            pf = str(it["prefab"])
            try:
                n = int(it.get("num") or it.get("count") or 1)
            except (TypeError, ValueError):
                n = 1
            out[pf] = out.get(pf, 0) + n
    hand = _prefab(obs.get("equipped"))
    if hand and out.get(str(hand), 0) <= 0:
        out[str(hand)] = 1
    return out


def _safe_food(info, stat):
    if not isinstance(info, dict):
        return False
    val = info.get(stat)
    if isinstance(val, bool) or not isinstance(val, (int, float)) or val <= 0:
        return False
    san = info.get("sanity")
    if isinstance(san, (int, float)) and not isinstance(san, bool) and san < 0:
        return False
    hp = info.get("health")
    if isinstance(hp, (int, float)) and not isinstance(hp, bool) and hp <= FATAL_HP:
        return False
    return True


# 牛/伍迪口粮或基础耗材。表里的饥饿值不是人类回饱，真机点了还会卡死。
_INEDIBLE_MATERIALS = {
    "twigs", "cutgrass", "log", "flint", "rocks", "pinecone", "acorn",
    "spoiled_food", "petals", "ash", "charcoal", "goldnugget", "gold_nugget",
    "nitre", "marble", "boards", "rope", "cutstone",
}


def _best_safe_food(obs, stat):
    import domain_kb as D
    best_val, best_pf = -1, None
    for pf, n in _carry_map(obs).items():
        if n <= 0 or str(pf).lower() in _INEDIBLE_MATERIALS:
            continue
        info = D.get_food_info(pf)
        if not _safe_food(info, stat):
            continue
        val = info.get(stat) or 0
        if val > best_val:
            best_val, best_pf = val, pf
    return best_pf
