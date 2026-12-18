#!/usr/bin/env python3
"""独立战斗模块：战斗策略、门槛评估、脱战分级、护甲补给判断与战斗执行的唯一事实来源。

策略（Run #8 实机复盘后收紧）：
1. **平时尽量躲怪不打**。树精（leif / treeguard）、蜘蛛（spider / spider_warrior）、
   角蛙（frog）以及所有 Boss / 触手 / 暗影怪一律只躲不打。它们要么打不动
   （蜘蛛网+增援），要么慢速高伤（树精一掌约 50 血），原地硬拼只会被磨死。
2. **唯一自卫反杀场景**：白天/黄昏、满血（hp≥85）、持长矛、已穿/携带木甲或草甲、
   攻击键已验证、12 格内只有 1~2 只强制追击堵门的猎犬系
   （hound / firehound / icehound）时，才由 CombatSkill 原地自卫反杀。
   缺任何一条都回退躲避撤离。
3. **防树精站桩被拍死**：树精走得极慢但一掌约 50 血。只要 hp>60 且 12 格内没有
   高速追击怪，绝不站在原地读条回家，必须先反向跑开 15 格拉开攻击距离再读条。
   hp≤60、12 格内已有跑不过的猎犬/高脚鸟/暗影怪，或视野全盲却突然掉血（<40，
   不知道谁咬的）时，才直接原地读条回家；只有掉血 ≥40 才按树精重拍特征先拉开。

本模块不依赖 skill_pack（避免循环 import）：战斗用到的辅助函数在这里自持一份，
skill_pack 反过来从这里 re-export，保证 `skill_pack.FightHostileSkill` 100% 兼容。

脊髓自卫反杀（CombatSkill）仍然只打猎犬系，门槛一个不放宽。
KiteCombatSkill 是另一条主动走位走A，只给 combat_run 显式点名，不进反射。
"""
import math
import time

import domain_kb
import skill_base as SB
import waterline

# 唯一允许自卫反杀的敌人：猎犬系（强制追击、堵门、跑得比人快）。
# 树精/蜘蛛/角蛙/Boss 绝不主动打，连名单都不进。
ENGAGE_HOSTILES = ("hound", "firehound", "icehound")
# 只躲不打。认识它们是为了绕开、撤离，不是为了开打。
# leif_lumpy_build 是 Run 里黑夜营火续砍偷袭的那只树精守卫：真机 prefab 带
# _build 后缀，去掉后是 leif_lumpy，prefix 匹配同样兜住 leif_sparse_build。
AVOID_ONLY_HOSTILES = (
    "leif", "leif_sparse", "leif_lumpy", "leif_lumpy_build", "treeguard",
    "frog", "spider", "spider_warrior",
    "tentacle", "tallbird", "deerclops", "bearger", "dragonfly", "moose",
    "bishop", "knight", "rook", "crawlinghorror", "terrorbeak", "krampus",
    "walrus", "merm", "killerbee",
)
# 树精一系的引擎变体（leif_lumpy_build / leif_sparse_build / treeguard_build）
# 按前缀认，别让新长出来的名字掉出「只躲不打」名单。
AVOID_ONLY_PREFIXES = ("leif_", "treeguard_")
# 自卫反杀五重门槛：血线、矛+甲、怪数上限、战场半径、攻击键。缺一条一律撤离。
FIGHT_HP_MIN = 85
FIGHT_FLEE_HP = 65.0
FIGHT_MAX_HOSTILES = 2
FIGHT_RADIUS = 12.0
# 猎犬冢周围这个半径内禁止站桩反杀：巢穴会持续刷增援，站旁边打一只猎犬
# 会被后续援军围死（Run #19 实机在矿区 houndmound 旁连咬 -60 暴毙）。
HOUNDMOUND_SAFE_RADIUS = 24.0
_HOUNDMOUND_NAMES = ("houndmound", "hound_mound")
FIGHT_MAX_SWINGS = 30
FIGHT_SWING_SLEEP = 0.45
FIGHT_CHECK_EVERY = 3
FIGHT_MELEE_DIST = 2.5
# 距夜超过这个角度算「安全白天」：战斗里不再每批查入夜，省下每秒的轮盘读。
SAFE_DAY_DEG = 45.0
# 沙盒世界右侧红色「攻击」六边形。2026-12-09 沙盒实机点验 (2107,693)。
ATTACK_BTN = (2107, 693)
# 自卫清怪只认这两件身体护甲（armorwood 木甲 / armorgrass 草甲）。
FIGHT_ARMOR_PREFABS = ("armorwood", "armorgrass")
# 木甲只要求「身上 1 件 + 背包 1 件备份」：身上那件打碎后游戏自动换背包备份，
# 所以不再看耐久（旧 ARMOR_REPLENISH_DUR=50 残甲线已废除）。
# 极速脱战红线：血 ≤60、或 12 格内已有跑不过的高速追击怪，直接读条回家。
# 猎犬/高脚鸟移速快于玩家，12 格内徒步拉开只会边跑边挨咬，直接读条回城最稳。
# 血 >60 且 12 格内没有高速怪时（哪怕刚被树精拍了一掌 -49），先反向拉开 15 格。
URGENT_ESCAPE_HP = 60.0
URGENT_FAST_RADIUS = 12.0
# 视野全盲（nearby 没刷出任何 15 格内活怪）却突然掉血时，只有单次掉这么多
# 才按「树精无甲重拍」处理、先反向拉开 15 格防连拍；中轻伤一律原地读条。
BLIND_TREEGUARD_DROP = 40.0

# 身体护甲槽（Starve.EquipType.Body）。实机 armorwood 穿戴后 bag_type=3, equip_slot=2。
BODY_EQUIP_SLOT = 2
# 主背包槽（Starve.bag_type）。真机背包里的备份木甲也带 equip_slot=2，只能靠它区分。
BAG_EQUIP_SLOT = 3
FIGHT_PHASES = ("day", "dusk")
_DUR_KEYS = ("dur", "durability", "left", "useLeft", "uses")


def _res(ok, code, reason, retryable, delta=None, t0=None, next_panel=None):
    return SB.SkillResult(
        ok=bool(ok),
        code=code,
        delta=delta or {},
        cost_s=round((time.time() - t0), 4) if t0 else 0.0,
        reason=reason or "",
        retryable=bool(retryable),
        next_panel=next_panel,
    )


def _int_val(value):
    """安全转 int。格位/对象 id 这类整数字段用，读不到就 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _num_val(value):
    """安全转 float。None / bool / 非数字一律 None，别让日志里的空值炸掉战斗循环。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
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
            return _num_val(obj.get(key))
    return None


def _fmt_num(val):
    """日志里的数字：90.0 打成 90，90.5 保留一位。"""
    if val is None:
        return "?"
    try:
        num = float(val)
    except (TypeError, ValueError):
        return str(val)
    if num == int(num):
        return str(int(num))
    return "%.1f" % num


def _inv(snap):
    """背包名字->数量。inventory 字典 + inventory_items 明细合并。"""
    if not isinstance(snap, dict):
        return {}
    out = {}
    inv = snap.get("inventory")
    if isinstance(inv, dict):
        for k, v in inv.items():
            try:
                out[str(k)] = int(v)
            except (TypeError, ValueError):
                out[str(k)] = 1
    items = snap.get("inventory_items")
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict):
                continue
            pf = it.get("prefab")
            if not pf or pf in out:
                continue
            try:
                out[str(pf)] = int(it.get("num") or it.get("count") or 1)
            except (TypeError, ValueError):
                out[str(pf)] = 1
    return out


def _count(snap, prefab):
    if not isinstance(snap, dict):
        return 0
    if prefab in snap and not isinstance(snap.get(prefab), (dict, list)):
        try:
            return int(snap.get(prefab) or 0)
        except (TypeError, ValueError):
            pass
    return _inv(snap).get(prefab, 0)


def _body_armor_of(snap):
    """身体槽条目（equip_slot=2）。实机在 snap["body_armor"]，也从 equipped_items 兜底。"""
    if not isinstance(snap, dict):
        return None
    body = snap.get("body_armor")
    if isinstance(body, dict):
        return body
    if isinstance(body, str) and body:
        return {"prefab": body, "equip_slot": BODY_EQUIP_SLOT}
    rows = snap.get("equipped_items")
    if isinstance(rows, list):
        for it in rows:
            if not isinstance(it, dict) or not it.get("prefab"):
                continue
            try:
                slot = int(it.get("equip_slot"))
            except (TypeError, ValueError):
                continue
            if slot == BODY_EQUIP_SLOT:
                return it
    return None


def _hp_of(snap):
    """血量，hp 优先。读不到是 None，调用方别拿 0 当血。"""
    if not isinstance(snap, dict):
        return None
    for key in ("hp", "health"):
        val = _num_val(snap.get(key))
        if val is not None:
            return val
    return None


def _phase(obs):
    """时间相位。clock.phase 优先，其次 time_phase。未知返回 None。"""
    if not isinstance(obs, dict):
        return None
    clock = obs.get("clock")
    if isinstance(clock, dict) and clock.get("phase"):
        return clock.get("phase")
    return obs.get("time_phase")


def _unit_key(unit):
    """去重键。没有 unit_id/id 时按对象身份，别把三只同名猎犬折成一只。"""
    for key in ("unit_id", "id", "uid", "obj", "addr"):
        if unit.get(key) is not None:
            return (key, str(unit.get(key)))
    return ("obj", id(unit))


def _unit_pos(unit):
    """敌怪世界坐标。x/z 缺一个就是 None，绝不编 0。"""
    if not isinstance(unit, dict):
        return None
    if unit.get("x") is None or unit.get("z") is None:
        return None
    try:
        return [float(unit.get("x")), 0.0, float(unit.get("z"))]
    except (TypeError, ValueError):
        return None


def _as_xz(pos):
    if not isinstance(pos, (list, tuple)) or len(pos) < 2:
        return None
    try:
        return (float(pos[0]), float(pos[2] if len(pos) > 2 else pos[1]))
    except (TypeError, ValueError):
        return None


def _unit_dist(obs, unit):
    """单位到人的距离。dist 优先，没有就按坐标算；都读不到返回 None。"""
    dist = _num_val(unit.get("dist")) if isinstance(unit, dict) else None
    if dist is not None and dist >= 0:
        return dist
    cur = _as_xz(obs.get("position")) if isinstance(obs, dict) else None
    pos = _as_xz(_unit_pos(unit))
    if cur is None or pos is None:
        return None
    return ((cur[0] - pos[0]) ** 2 + (cur[1] - pos[1]) ** 2) ** 0.5


def _fast_hostile_near(obs, limit=URGENT_FAST_RADIUS):
    """limit 格内有没有高速追击怪（猎犬系/高脚鸟/暗影怪）。读不到距离按可能贴脸处理。"""
    if not isinstance(obs, dict):
        return False
    try:
        limit = float(limit)
    except (TypeError, ValueError):
        limit = URGENT_FAST_RADIUS
    for source in ("hostiles", "nearby"):
        rows = obs.get(source)
        if not isinstance(rows, (list, tuple)):
            continue
        for unit in rows:
            if not isinstance(unit, dict):
                continue
            if domain_kb.is_hostile_nest_unit(unit):
                continue
            stem = domain_kb.engine_prefab(unit.get("prefab") or unit.get("name"))
            if not stem or stem not in domain_kb.FAST_HOSTILE_PREFABS:
                continue
            dist = _unit_dist(obs, unit)
            if dist is None or dist <= limit + 1e-6:
                return True
    return False


def _act_hp_drop(act):
    """反射动作里带的单次掉血量。act 可能是 dict，也可能是 ReflexAction。"""
    if act is None:
        return None
    params = act.get("params") if isinstance(act, dict) else getattr(act, "params", None)
    if isinstance(params, dict):
        drop = _num_val(params.get("hp_drop"))
        if drop is not None:
            return drop
    return _num_val(act.get("hp_drop") if isinstance(act, dict) else None)


def _hp_drop_of(obs, act=None):
    """这一帧的单次掉血量：快照与反射 params 取较大值，别把同轮更重的痛觉改小。"""
    drops = []
    if isinstance(obs, dict):
        drops.append(_num_val(obs.get("hp_drop")))
    drops.append(_act_hp_drop(act))
    valid = [drop for drop in drops if drop is not None]
    return max(valid) if valid else None


def is_avoid_only_hostile(unit):
    """是不是「只躲不打」的树精守卫/其它高危怪。

    先按原名精确查（leif_lumpy_build 这类带引擎后缀的真机名），再按
    domain_kb.engine_prefab 去掉 ds_/_build/_basic 前后缀查一次；树精一系
    还额外认 leif_ / treeguard_ 前缀，免得新变体掉出只躲不打名单。
    """
    if not isinstance(unit, dict):
        return False
    raw = str(unit.get("prefab") or unit.get("name") or "").strip().lower()
    if raw and raw in AVOID_ONLY_HOSTILES:
        return True
    stem = domain_kb.engine_prefab(raw)
    if not stem:
        return False
    return stem in AVOID_ONLY_HOSTILES or stem.startswith(AVOID_ONLY_PREFIXES)


def is_engageable_hostile(unit):
    """能不能自卫反杀：活体敌怪（非巢穴）且去引擎后缀后属于猎犬系。

    树精 / 蜘蛛 / 蜘蛛战士 / 角蛙 / 触手 / Boss / 暗影怪一律 False。
    """
    if not isinstance(unit, dict):
        return False
    if not domain_kb.is_hostile_unit(unit) or domain_kb.is_hostile_nest_unit(unit):
        return False
    if is_avoid_only_hostile(unit):
        return False
    stem = domain_kb.engine_prefab(unit.get("prefab") or unit.get("name"))
    return bool(stem) and stem in ENGAGE_HOSTILES


def active_hostiles(obs, radius=FIGHT_RADIUS):
    """半径内的活体敌怪（静态巢穴不算），按距离从近到远。

    hostiles + nearby 都收，按 unit_id/id/对象身份去重，别把同一只算两只。
    巢穴（蜘蛛巢/猎犬丘/青蛙池塘）不是活怪，留在这里只会把「绕开」误判成「开打」。
    """
    if not isinstance(obs, dict):
        return []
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
            dist = _num_val(unit.get("dist"))
            if dist is None or dist > radius:
                continue
            key = _unit_key(unit)
            if key in seen:
                continue
            seen.add(key)
            out.append(unit)
    out.sort(key=lambda u: _num_val(u.get("dist")) or 0.0)
    return out


def _body_armor_prefab(obs):
    body = _body_armor_of(obs)
    return _prefab(body)


def _owns_armor(obs):
    """木甲/草甲已穿上，或至少随身带着。带着的那件由 CombatSkill 开打前穿上。"""
    if _body_armor_prefab(obs) in FIGHT_ARMOR_PREFABS:
        return True
    for prefab in FIGHT_ARMOR_PREFABS:
        if waterline.carried_count(obs, prefab) > 0:
            return True
    return False


def _is_houndmound(unit):
    """这只 nearby 条目是不是猎犬冢。引擎前后缀剥完再按两种写法兜底匹配。"""
    if not isinstance(unit, dict):
        return False
    raw = str(unit.get("prefab") or unit.get("name") or "").strip().lower()
    if not raw:
        return False
    stem = domain_kb.engine_prefab(raw)
    if stem in _HOUNDMOUND_NAMES:
        return True
    return any(name in stem or name in raw for name in _HOUNDMOUND_NAMES)


def _has_houndmound_near(obs, radius=HOUNDMOUND_SAFE_RADIUS):
    """附近（默认 24 格）有没有猎犬冢。

    猎犬冢会持续刷增援，站在旁边反杀一只猎犬会被后续援军围死（Run #19 实机
    被连咬 -60 暴毙）。所以只要视线里出现猎犬冢，就别站桩开打。
    距离优先用 dist，其次按玩家与巢穴 XZ 算；两样都读不到时，出现在 nearby
    里即视为危险（宁可多撤一次，也不赌它其实很远）。
    """
    if not isinstance(obs, dict):
        return False
    try:
        limit = float(radius)
    except (TypeError, ValueError):
        limit = HOUNDMOUND_SAFE_RADIUS
    rows = obs.get("nearby")
    if not isinstance(rows, (list, tuple)):
        return False
    for unit in rows:
        if not _is_houndmound(unit):
            continue
        dist = _unit_dist(obs, unit)
        if dist is None or dist <= limit + 1e-6:
            return True
    return False


def evaluate_combat_gate(obs, hp, attack_ready=True):
    """五重安全硬门槛。全过返回 (active, why)，缺一条返回 None（调用方回退躲避撤离）。

    1. 攻击键已核验可用；
    2. hp ≥ FIGHT_HP_MIN(85)，读不到血量也不打；
    3. 随身有长矛，且木甲/草甲已穿上或随身带着；
    4. 时间相位明确是 day/dusk（黑夜/临夜/None/unknown 一律不打，绝不熄火换矛）；
    5. 12 格内活跃敌怪 1~2 只，且每只都是猎犬系（混入树精/蜘蛛/角蛙/Boss 一律不打）。

    另有一条否决项：24 格内出现猎犬冢一律不打 —— 巢穴会刷增援，在冢旁站桩反杀
    必被后续援军围死（Run #19 实机被连咬 -60 暴毙）。
    """
    if _has_houndmound_near(obs, HOUNDMOUND_SAFE_RADIUS):
        return None
    if not attack_ready:
        return None
    if hp is None or hp < FIGHT_HP_MIN:
        return None
    if waterline.carried_count(obs, "spear") <= 0:
        return None
    if not _owns_armor(obs):
        return None
    phase = _phase(obs)
    if phase not in FIGHT_PHASES:
        return None
    active = active_hostiles(obs, FIGHT_RADIUS)
    if not active or len(active) > FIGHT_MAX_HOSTILES:
        return None
    for unit in active:
        if not is_engageable_hostile(unit):
            return None
    names = "、".join(str(u.get("prefab") or u.get("name")) for u in active[:3])
    why = "%d 只 %s，%s，满装持矛" % (len(active), names, phase)
    return active, why


def should_urgent_escape(obs, act=None, urgent_hp=URGENT_ESCAPE_HP,
                         fast_radius=URGENT_FAST_RADIUS):
    """要不要放弃「先跑 15 格」、直接原地读条回家。

    三种情况算紧急：
      1. hp ≤ urgent_hp（默认 60）；
      2. fast_radius（12 格）内已有高速追击怪（猎犬系/高脚鸟/暗影怪），跑不过；
      3. 视野 nearby 里没有任何 15 格内的已知活体敌怪，却突然掉血（hp_drop > 0）：
         不知道谁咬的，别盲挑方向徒步 15 格撞进看不见的高脚鸟/猎犬怀里，
         直接原地读条回城。单次掉血 ≥ BLIND_TREEGUARD_DROP（40）例外，那更像
         树精无甲重拍，先反向拉开 15 格防连拍。

    其余一律返回 False —— 视野里明确有慢速树精/蜘蛛/角蛙且 12 格内无高速怪时，
    站在原地读条那几秒够它再拍一掌，先反向拉开 15 格才安全。
    """
    if not isinstance(obs, dict):
        return False
    hp = _hp_of(obs)
    if hp is not None and hp <= float(urgent_hp):
        return True
    if _fast_hostile_near(obs, fast_radius):
        return True
    hp_drop = _hp_drop_of(obs, act)
    if hp_drop is not None and hp_drop > 0:
        if not active_hostiles(obs, 15.0):
            return hp_drop < BLIND_TREEGUARD_DROP
    return False


def _armorwood_inv_total(obs):
    """没有 inventory_items 明细时的木甲总数：inventory 字典计数或列表条目。"""
    inv = obs.get("inventory") if isinstance(obs, dict) else None
    if isinstance(inv, dict):
        return max(0, _int_val(inv.get("armorwood")) or 0)
    if isinstance(inv, (list, tuple)):
        return sum(1 for it in inv
                   if (isinstance(it, str) and it == "armorwood")
                   or (isinstance(it, dict) and _prefab(it) == "armorwood"))
    return 0


def _armor_wood_counts(obs):
    """(worn_wood, bag_wood)：身上有没有穿木甲，主背包里还有几件木甲备份。

    真机 inventory_items 把装备栏也并进整包明细，背包备份的木甲同样带
    equip_slot=2；要区分「穿着」和「备着」只能看 bag_type（3=装备槽，1=主背包）
    和 body_armor.item_obj_id，绝不能按 equip_slot==2 过滤背包备份。
    """
    if not isinstance(obs, dict):
        return False, 0
    worn = _body_armor_prefab(obs) == "armorwood"
    worn_id = None
    body = _body_armor_of(obs)
    if isinstance(body, dict):
        worn_id = _int_val(body.get("item_obj_id"))
    items = obs.get("inventory_items")
    if isinstance(items, list):
        bag = 0
        vague = 0
        for it in items:
            if not isinstance(it, dict) or _prefab(it) != "armorwood":
                continue
            bag_type = _int_val(it.get("bag_type"))
            item_id = _int_val(it.get("item_obj_id"))
            if bag_type == BAG_EQUIP_SLOT:
                worn = True
                continue
            if item_id is not None:
                if worn_id is not None and item_id == worn_id:
                    continue
                bag += 1
                continue
            if bag_type is not None:
                bag += 1
                continue
            vague += 1
        if vague:
            # 离线 mock 既不写 bag_type 也不写 item_obj_id：分不清哪条是身上那件，
            # 身上确实穿着时按总条数减去身上 1 件算备份。
            bag += max(0, vague - (1 if worn else 0))
        return worn, bag
    total = _armorwood_inv_total(obs)
    # inventory 计数常把身上那件也算进去，穿着时先减 1 件才是背包备份。
    return worn, max(0, total - 1) if worn else total


def needs_armor_replenish(obs):
    """出门前要不要补造木甲：目标「身上穿 1 件 + 背包常备 1 件备份」。

    身上那件被打碎时游戏会自动换上背包备份，所以不看耐久、也不提前换残甲：
      - 0 件 → True（缺甲必造）；
      - 只有 1 件（穿着没备份，或没穿、包里只有 1 件待穿）→ True（凑 1 穿 + 1 备）；
      - 穿着且背包 ≥1 件备份，或没穿但包里 ≥2 件 → False（穿 1 留 1 够用）。
    草甲不算：草甲耐久低、扛不住树精，只做临时应急。
    """
    worn, bag = _armor_wood_counts(obs)
    return (1 if worn else 0) + bag < 2


def _tap(fn, pos):
    if fn is None or pos is None:
        return None
    if isinstance(pos, (tuple, list)):
        if len(pos) >= 2:
            return fn(pos[0], pos[1])
        if len(pos) == 1:
            return fn(pos[0])
        return None
    return fn(pos)


def _xyz_pos(pos):
    if not isinstance(pos, (list, tuple)) or not pos:
        return None
    try:
        x = float(pos[0])
        z = float(pos[2] if len(pos) > 2 else pos[-1])
    except (TypeError, ValueError):
        return None
    return [x, 0.0, z]


def _xz_dist(a, b):
    if not a or not b:
        return None
    try:
        ax = float(a[0])
        az = float(a[2] if len(a) > 2 else a[1])
        bx = float(b[0])
        bz = float(b[2] if len(b) > 2 else b[1])
    except (TypeError, ValueError, IndexError):
        return None
    return ((ax - bx) ** 2 + (az - bz) ** 2) ** 0.5


def _walk(move, cur, xyz, arrive=0.9, pos_fn=None, max_steps=None):
    if move is None or not xyz:
        return None
    x = xyz[0]
    z = xyz[2] if len(xyz) > 2 else xyz[1]
    target = [x, 0.0, z]
    if hasattr(move, "walk_to"):
        fn = pos_fn if pos_fn is not None else (lambda: cur)
        if max_steps is None:
            dist = _xz_dist(_xyz_pos(cur), xyz) or 0.0
            max_steps = min(20, max(10, int(dist / 4.0) + 6))
        return move.walk_to(fn, target, arrive_dist=arrive, max_steps=max_steps)
    if hasattr(move, "move_toward"):
        px = 0.0
        pz = 0.0
        if isinstance(cur, (list, tuple)) and cur:
            px = float(cur[0])
            pz = float(cur[2] if len(cur) > 2 else cur[-1])
        return move.move_toward((px, pz), (x, z))
    return None


def _live_pos(read_fast_fn, fallback):
    """每次走路都问一次最新坐标。没有快读就退回调用时的 cur，单测不用真机。"""
    if not read_fast_fn:
        return lambda: fallback

    def fn():
        try:
            fast = read_fast_fn() or {}
        except Exception:
            return fallback
        pos = fast.get("position") if isinstance(fast, dict) else None
        if isinstance(pos, (list, tuple)) and pos:
            return pos
        return fallback

    return fn


def _verified_xy(coords, key):
    """返回 (verified, xy)。缺坐标或 verified 不是 True 都算不能点。"""
    if coords is None:
        return False, None
    if hasattr(coords, "verified"):
        try:
            ok = bool(coords.verified(key))
        except Exception:
            ok = False
        if not ok:
            return False, None
        xy = None
        if hasattr(coords, "get"):
            try:
                xy = coords.get(key)
            except Exception:
                xy = None
        if isinstance(xy, (tuple, list)) and len(xy) >= 2:
            return True, (int(xy[0]), int(xy[1]))
        return False, None
    if isinstance(coords, dict):
        ent = coords.get(key)
        if not isinstance(ent, dict) or not ent.get("verified"):
            return False, None
        if "x" in ent and "y" in ent:
            return True, (int(ent["x"]), int(ent["y"]))
        if "xf" in ent and "yf" in ent:
            w = int(ent.get("w") or 2400)
            h = int(ent.get("h") or 1080)
            return True, (int(round(float(ent["xf"]) * w)), int(round(float(ent["yf"]) * h)))
        return False, None
    return False, None


def _ok_of(result):
    if result is None:
        return False
    if isinstance(result, dict):
        return bool(result.get("ok"))
    return bool(getattr(result, "ok", False))


def _safe_daylight(snap):
    """安全白天：clock 明确 day 且距夜 >45°。这时不必每 3 刀查一次入夜。"""
    if not isinstance(snap, dict):
        return False
    clock = snap.get("clock")
    if not isinstance(clock, dict) or clock.get("phase") != "day":
        return False
    deg = _num_val(clock.get("deg_to_night"))
    return deg is not None and deg > SAFE_DAY_DEG


def _view_has_units(view):
    """这份视野快照到底有没有读到单位列表。[] 是「读到了，没有」，None 是「没读到」。"""
    if not isinstance(view, dict):
        return False
    for key in ("hostiles", "nearby"):
        if isinstance(view.get(key), list):
            return True
    return False


class CombatSkill:
    """自卫清怪：换矛贴身砍，按刀数节流查血/查敌情，任一熔断立刻交给回家。

    只有脊髓 R0 已经判过「五重门槛全过」时才会被点名。这里再守一层：
    攻击键未验证、没有护甲可穿、换矛失败、血掉到 65、临夜入夜、增援成 3 只以上、
    冒出树精/蜘蛛/角蛙/触手/暗影怪/Boss、靠近猎犬冢、30 刀没清完 —— 一律返回
    FLEE_ABORT 让小脑回家。
    """

    name = "fight_hostile"

    def __init__(self, tap_fn=None, read_fast_fn=None, read_full_fn=None,
                 read_inv_fn=None, read_nearby_fn=None, move_skill=None,
                 equip_skill=None, coords=None, clock_fn=None,
                 swing_sleep=FIGHT_SWING_SLEEP, max_swings=FIGHT_MAX_SWINGS,
                 check_every=FIGHT_CHECK_EVERY, flee_hp=FIGHT_FLEE_HP):
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        # 轻量视野读（~1.9s）用来复查敌情；背包口径以传入的 snap 为准，
        # read_inv_fn 留着与其它技能同一套注入接口（换装核验由 EquipSkill 负责）。
        self.read_inv_fn = read_inv_fn
        self.read_nearby_fn = read_nearby_fn
        self.move_skill = move_skill
        self.equip_skill = equip_skill
        self.coords = coords
        self.clock_fn = clock_fn
        self.swing_sleep = float(swing_sleep or 0.0)
        try:
            self.max_swings = max(0, int(max_swings))
        except (TypeError, ValueError):
            self.max_swings = FIGHT_MAX_SWINGS
        try:
            self.check_every = max(1, int(check_every))
        except (TypeError, ValueError):
            self.check_every = FIGHT_CHECK_EVERY
        try:
            self.flee_hp = float(flee_hp)
        except (TypeError, ValueError):
            self.flee_hp = FIGHT_FLEE_HP

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        snap = snap if snap is not None else (self._full() or {})
        snap = snap or {}
        attack_xy = self._attack_xy()
        if attack_xy is None:
            return _res(
                False, "UNVERIFIED_COORDS", "攻击键未验证，拒绝盲点开打",
                False, t0=t0,
            )
        armor_ready, armor_reason = self._ensure_armor(snap)
        if not armor_ready:
            return _res(
                False, "FLEE_ABORT", armor_reason, False,
                delta={"swings": 0}, t0=t0,
            )
        if _prefab(snap.get("equipped")) != "spear":
            got = self._equip("spear", snap)
            if not _ok_of(got):
                return _res(
                    False, "FLEE_ABORT", "换长矛失败，放弃硬拼", False,
                    delta={"swings": 0}, t0=t0,
                )
        swings = 0
        last_pos = snap.get("position")
        targets = active_hostiles(snap)
        target = targets[0] if targets else None
        while swings < self.max_swings:
            self._approach(last_pos, target)
            batch = min(self.check_every, self.max_swings - swings)
            for _i in range(batch):
                _tap(self.tap_fn, attack_xy)
                swings += 1
                if self.swing_sleep:
                    time.sleep(self.swing_sleep)
            fast = self._fast() or {}
            hp = _hp_of(fast)
            if hp is None:
                hp = _hp_of(snap)
            if hp is not None and hp <= self.flee_hp:
                return _res(
                    False, "FLEE_ABORT",
                    "战斗中血量熔断(hp=%s≤%s)" % (_fmt_num(hp), _fmt_num(self.flee_hp)),
                    False, delta={"swings": swings, "hp": hp}, t0=t0,
                )
            if self._phase_now(fast, snap) in ("night", "imminent_night"):
                return _res(
                    False, "FLEE_ABORT", "战斗中临夜/入夜熔断撤离", False,
                    delta={"swings": swings}, t0=t0,
                )
            view = self._view()
            if not isinstance(view, dict):
                # 视野读不到不能当成清空：继续按刀数打，刀数用完会熔断撤离。
                continue
            if _has_houndmound_near(view, HOUNDMOUND_SAFE_RADIUS):
                # 打着打着走进猎犬冢刷怪范围：别等增援成型，立刻脱战回家。
                return _res(
                    False, "FLEE_ABORT",
                    "战斗中靠近猎犬冢(≤%s格)，熔断撤离" % _fmt_num(HOUNDMOUND_SAFE_RADIUS),
                    False, delta={"swings": swings}, t0=t0,
                )
            active = active_hostiles(view)
            if not active:
                if _view_has_units(view):
                    return self._victory(swings, snap, t0)
                # hostiles/nearby 都是 None = 这次单位读失败了，不是清空。
                continue
            if len(active) > FIGHT_MAX_HOSTILES or any(
                    not is_engageable_hostile(u) for u in active):
                return _res(
                    False, "FLEE_ABORT", "战斗中出现增援或强敌，熔断撤离", False,
                    delta={"swings": swings, "count": len(active)}, t0=t0,
                )
            target = active[0]
            pos = view.get("position")
            if isinstance(pos, (list, tuple)) and pos:
                last_pos = pos
        return _res(
            False, "FLEE_ABORT", "超过最大攻击次数未清完，熔断撤离", False,
            delta={"swings": swings}, t0=t0,
        )

    def _attack_xy(self):
        """攻击键落点。真机必须 verified；离线没坐标表才用实测常量。"""
        ok, xy = _verified_xy(self.coords, "btn_attack")
        if ok:
            return xy
        if self.coords is None:
            return ATTACK_BTN
        return None

    def _ensure_armor(self, snap):
        """没穿甲就先穿。返回 (能否开打, 失败原因)。"""
        if _prefab(_body_armor_of(snap)) in FIGHT_ARMOR_PREFABS:
            return True, ""
        armor = None
        for prefab in FIGHT_ARMOR_PREFABS:
            if _count(snap, prefab) > 0:
                armor = prefab
                break
        if armor is None:
            return False, "随身没有护甲，放弃硬拼"
        if not _ok_of(self._equip(armor, snap)):
            return False, "穿 %s 失败，放弃硬拼" % armor
        return True, ""

    def _approach(self, pos, target):
        """还远就先短步贴近。够近/没坐标/没走位技能就直接砍。

        走位途中每步都问一次最新坐标（pos_fn），别拿战前旧位置走偏。
        """
        if target is None or self.move_skill is None:
            return None
        dist = _num_val(target.get("dist"))
        xyz = _unit_pos(target)
        if dist is None or dist <= FIGHT_MELEE_DIST or xyz is None:
            return None
        return _walk(
            self.move_skill, pos, xyz,
            arrive=1.5, max_steps=2,
            pos_fn=_live_pos(self.read_fast_fn, pos),
        )

    def _phase_now(self, fast, snap):
        """时间相位。安全白天直接判 day，其余再问 clock_fn，最后看快照字段。

        正午距夜 >45° 时，一场十几秒的仗不可能打到天黑，没必要每 3 刀截一次屏
        （真机一帧约 1 秒，站着不动就是白挨咬）。黄昏/未知/没有 deg_to_night 的
        快照仍然照常查轮盘，入夜熔断不受影响。
        """
        if _safe_daylight(snap):
            return "day"
        if self.clock_fn is not None:
            try:
                clock = self.clock_fn()
            except Exception:
                clock = None
            if isinstance(clock, dict) and clock.get("phase"):
                return clock.get("phase")
        for src in (fast, snap):
            if not isinstance(src, dict):
                continue
            clock = src.get("clock")
            if isinstance(clock, dict) and clock.get("phase"):
                return clock.get("phase")
            if src.get("time_phase"):
                return src.get("time_phase")
        return None

    def _victory(self, swings, snap, t0):
        """清完怪切回斧头（静默容错），举着长矛砍树会白掉耐久。

        战前那份 snap 的 equipped 还停在切矛之前（游戏是把旧武器挪进背包的），
        直接拿它去换装，EquipSkill 会看到「已是 axe」直接早退，人还举着长矛。
        所以先轻量刷一次背包快照，确认手上不是目标武器才真去切。
        """
        fresh = self._inv() or self._full() or snap
        if not isinstance(fresh, dict):
            fresh = snap if isinstance(snap, dict) else {}
        for tool in ("goldenaxe", "axe"):
            if _count(fresh, tool) <= 0:
                continue
            target = fresh
            if fresh is snap and _prefab(fresh.get("equipped")) == tool:
                # 没有可刷新的读（离线 mock）：旧 equipped 会骗过换装早退，先清掉。
                target = dict(fresh)
                target["equipped"] = None
            if _prefab(target.get("equipped")) == tool:
                break
            self._equip(tool, target)
            break
        return _res(
            True, "OK", "自卫清怪完成（%d 刀）" % swings, False,
            delta={"swings": swings, "cleared": True}, t0=t0,
        )

    def _equip(self, prefab, snap):
        if self.equip_skill is None or not hasattr(self.equip_skill, "execute"):
            return None
        try:
            return self.equip_skill.execute(prefab, snap=snap)
        except TypeError:
            try:
                return self.equip_skill.execute(prefab)
            except Exception:
                return None
        except Exception:
            return None

    def _fast(self):
        if not self.read_fast_fn:
            return None
        try:
            got = self.read_fast_fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def _inv(self):
        """轻量背包读（~0.55s）。没注入返回 None，调用方自己回退。"""
        if not self.read_inv_fn:
            return None
        try:
            got = self.read_inv_fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def _view(self):
        """轻量视野读。没注入就退全量读；都读不到返回 None。"""
        if self.read_nearby_fn:
            try:
                got = self.read_nearby_fn()
            except Exception:
                got = None
            if isinstance(got, dict) and got:
                return got
        return self._full()

    def _full(self):
        if not self.read_full_fn:
            return None
        try:
            got = self.read_full_fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None


# 向后兼容：旧名字在本模块导出，skill_pack 再 re-export 一层。
FightHostileSkill = CombatSkill


# ---------------------------------------------------------------------------
# 主动走位走A。不改上面的自卫门槛：树精/蜘蛛/高脚鸟进反射仍然只躲。
# 这里的打法表是给显式狩猎用的，刀数和躲距都可以被命令行覆盖后再上真机摸。
# ---------------------------------------------------------------------------

WEAPON_PRIORITY = ("hambat", "tentaclespike", "batbat", "spear", "goldenaxe", "axe")
HELMET_PREFABS = ("footballhat", "wathgrithrhat", "ruinshat")
# 走A认这三件就算有护甲。已穿的战盔（女武神/铥矿）也算，不逼着换下来。
KITE_ARMOR_PREFABS = ("footballhat", "armorwood", "armorgrass")
KITE_SIGHT_RADIUS = 12.0
KITE_HAZARD_CLEARANCE = 2.6
KITE_DODGE_ANGLES = (0.0, 45.0, -45.0, 90.0, -90.0)
KITE_MAX_CYCLES = 14
# 走A出战护甲线。本仓快照里的 dur 就是百分比（46 = 46% 残甲），
# 直接拿 _dur() 的数和 30 比。读不到不编一个百分比，也不拦。
KITE_ARMOR_MIN_PCT = 30.0
# 目标消失后，掉落物必须落在最后坐标这个半径内才算击杀证据。
KITE_KILL_LOOT_RADIUS = 3.5
# 单刀擦到、或者读数抖 1 点，不算击杀。耐久读不到时不套这条。
KITE_KILL_MIN_DUR_DROP = 2
# 消失后给掉落物刷新的时间，再读一次视野。不在连击途中睡。
KITE_KILL_SETTLE_S = 0.6
# 前缀兜底的顺序不能乱：spider_warrior 必须排在 spider 前，
# pig_guard 必须排在 pig_ 前，否则短前缀会把战士/守卫拐走。
KITE_PREFIX_FALLBACK = (
    ("leif_", "leif"),
    ("treeguard_", "treeguard"),
    ("koalefant_", "koalefant"),
    ("beefalo", "beefalo"),
    ("spider_warrior", "spider_warrior"),
    ("spider", "spider"),
    ("pig_guard", "pigguard"),
    ("pig_", "pigman"),
    ("tallbird", "tallbird"),
    ("frog", "frog"),
    ("hound", "hound"),
)
_HERD_FAMILIES = ("koalefant", "beefalo")
_POND_HINTS = ("pond",)
# 静态建筑/道具会撞上 pig_ / spider / tallbird / frog / hound 前缀。
# 猪人房、猪头、高脚鸟蛋、蜘蛛巢、雕像都不会还手，不能进走A表，也不能算进同屏敌怪。
_STATIC_NON_FIGHTER_SUFFIXES = (
    "_house", "_head", "_egg", "_nest", "_cocoon", "_den", "_hole",
    "_statue", "_mound", "_spawner", "_king", "_torch", "_wall",
    "_fence", "_bed", "_hut",
)
_STATIC_NON_FIGHTER_EXACT = frozenset({
    "pig_house", "pighouse", "pig_head", "mermhouse", "merm_house",
    "mermhead", "spiderden", "spider_cocoon", "tallbirdnest",
    "tallbirdegg", "tallbird_egg", "houndmound", "hound_base",
    "frogprince_statue",
})
_STATIC_NON_FIGHTER_FLAT = frozenset(
    name.replace("_", "") for name in _STATIC_NON_FIGHTER_EXACT
)


def _kite_row(label, hits, dodge_dist, dodge_wait_s, bait_first, attack_range,
              swing_sleep, max_pack, loot, herd_radius=None, bait_poke=False):
    row = {
        "label": label,
        "hits": int(hits),
        "dodge_dist": float(dodge_dist),
        "dodge_wait_s": float(dodge_wait_s),
        "bait_first": bool(bait_first),
        "attack_range": float(attack_range),
        "swing_sleep": float(swing_sleep),
        "max_pack": int(max_pack),
        "loot": tuple(loot),
        # 中立怪走近不还手。不先轻捅一刀，第一轮连打会被 0 CD 原地反拍。
        "bait_poke": bool(bait_poke),
    }
    if herd_radius is not None:
        row["herd_radius"] = float(herd_radius)
    return row


# 刀数和躲距落在实机摸索区间里：打1躲1 的 3.8~4.5，打5走1 的 4.6~4.8。
# 真机手感不对时用 --hits / --dodge-dist 盖掉，不必改这张表。
# 真机 frog 打1躲1：18 次点攻击，spear 耐久仍 92/92、0 伤害。
# 旧停点 attack_range 1.8 + arrive 0.65 ≈ 2.45u+，走近途中被 _dodge() 拉断；
# 单刀 0.42s 也盖不住微小追步加长矛命中帧。
# 小中型贴到 1.2，大型贴到 1.5。打1躲1 的 swing_sleep 保持 0.65。
# 真机 pig 打2躲1：hits=11，但 spear 耐久 92→90，只命中 2 刀。
# 新家园长矛单刀动画约 0.50~0.55s。旧 0.28~0.32 连点会被吞刀，
# 后撤前实际只打出 0~1 刀。连击改按真实挥击周期：
# 连击压制每轮 4 刀、swing 0.52，无阻塞打完再查状态，避免每刀 ADB 读内存打断硬直。
# 打2躲1 0.55（2 刀 1.10s + 末刀微缓冲）；
# 打3躲1 0.52（3 刀 1.56s）；打5走1 0.50（5 刀 2.50s，加末刀缓冲仍在牛 3.5s 攻击间隔内）。
# 走A连击末刀若 swing < 0.60，再补 0.15s，等伤害帧落完再拉摇杆。连击压制不补、不侧闪。
KITE_PROFILES = {
    "spider": _kite_row(
        "连击压制", 4, 0.0, 0.0, False, 1.2, 0.52, 2,
        ("silk", "spidergland", "monstermeat"),
    ),
    "tallbird": _kite_row(
        "打1躲1", 1, 4.5, 0.45, True, 1.5, 0.65, 1, ("meat",),
    ),
    "frog": _kite_row(
        "打1躲1", 1, 3.8, 0.40, True, 1.2, 0.65, 1, ("froglegs",),
    ),
    "merm": _kite_row(
        "打1躲1", 1, 4.0, 0.45, True, 1.2, 0.65, 1, ("froglegs",),
    ),
    "tentacle": _kite_row(
        "打1躲1", 1, 4.2, 0.50, True, 1.5, 0.65, 1, ("tentaclespike",),
    ),
    "spider_warrior": _kite_row(
        "打1躲1", 1, 4.3, 0.42, True, 1.2, 0.65, 1,
        ("silk", "spidergland", "monstermeat"),
    ),
    "hound": _kite_row(
        "打2躲1", 2, 4.0, 0.42, True, 1.2, 0.55, 2,
        ("monstermeat", "houndstooth"),
    ),
    "firehound": _kite_row(
        "打2躲1", 2, 4.2, 0.42, True, 1.2, 0.55, 2,
        ("monstermeat", "houndstooth"),
    ),
    "icehound": _kite_row(
        "打2躲1", 2, 4.1, 0.42, True, 1.2, 0.55, 2,
        ("monstermeat", "houndstooth"),
    ),
    "pigman": _kite_row(
        "打2躲1", 2, 4.0, 0.45, True, 1.2, 0.55, 2, ("meat", "pigskin"),
        bait_poke=True,
    ),
    # 新家园真机猪人是 pig_build。engine_prefab 去掉 _build 后是 pig，不是 pigman。
    "pig": _kite_row(
        "打2躲1", 2, 4.0, 0.45, True, 1.2, 0.55, 2, ("meat", "pigskin"),
        bait_poke=True,
    ),
    "pigguard": _kite_row(
        "打2躲1", 2, 3.9, 0.50, True, 1.2, 0.55, 2, ("meat", "pigskin"),
    ),
    # pig_guard_build 去掉 _build 是 pig_guard，走法和猪人守卫相同。
    "pig_guard": _kite_row(
        "打2躲1", 2, 3.9, 0.50, True, 1.2, 0.55, 2, ("meat", "pigskin"),
    ),
    "knight": _kite_row(
        "打2躲1", 2, 3.6, 0.55, True, 1.5, 0.55, 2, ("gears",),
    ),
    "leif": _kite_row(
        "打3躲1", 3, 5.0, 0.70, True, 1.5, 0.52, 1, ("livinglog", "monstermeat"),
    ),
    "leif_sparse": _kite_row(
        "打3躲1", 3, 4.8, 0.70, True, 1.5, 0.52, 1, ("livinglog", "monstermeat"),
    ),
    "leif_lumpy": _kite_row(
        "打3躲1", 3, 4.7, 0.70, True, 1.5, 0.52, 1, ("livinglog", "monstermeat"),
    ),
    "treeguard": _kite_row(
        "打3躲1", 3, 5.0, 0.72, True, 1.5, 0.52, 1, ("livinglog", "monstermeat"),
    ),
    "catcoon": _kite_row(
        "打3躲1", 3, 4.5, 0.48, True, 1.2, 0.52, 1, ("meat",),
    ),
    "beefalo": _kite_row(
        "打5走1", 5, 4.8, 0.55, True, 1.5, 0.50, 1,
        ("meat", "beefalowool", "horn"), herd_radius=14.0, bait_poke=True,
    ),
    "koalefant_summer": _kite_row(
        "打5走1", 5, 4.8, 0.55, True, 1.5, 0.50, 1,
        ("meat", "trunk_summer"), herd_radius=14.0, bait_poke=True,
    ),
    "koalefant_winter": _kite_row(
        "打5走1", 5, 4.8, 0.55, True, 1.5, 0.50, 1,
        ("meat", "trunk_winter"), herd_radius=14.0, bait_poke=True,
    ),
    "koalefant": _kite_row(
        "打5走1", 5, 4.8, 0.55, True, 1.5, 0.50, 1,
        ("meat", "trunk_summer"), herd_radius=14.0, bait_poke=True,
    ),
}


def _raw_prefab(obj):
    if isinstance(obj, str):
        return obj.strip()
    if isinstance(obj, dict):
        return str(obj.get("prefab") or obj.get("name") or "").strip()
    return ""


def _stem_of(obj):
    return domain_kb.engine_prefab(_raw_prefab(obj))


def _prefix_hit(stem, prefix):
    """beefalo 命中 beefalo / beefalo_herd，不命中 beefalowool。"""
    if not stem or not prefix or not stem.startswith(prefix):
        return False
    if prefix.endswith("_"):
        return True
    rest = stem[len(prefix):]
    return rest == "" or rest.startswith("_")


def _kite_identity(unit):
    """同一只怪跨快照去重。没有 id 时用名字加坐标，别把背包掉落算成第二只。"""
    if not isinstance(unit, dict):
        return ("obj", id(unit))
    for key in ("unit_id", "id", "uid", "obj", "addr"):
        if unit.get(key) is not None:
            return (key, str(unit.get(key)))
    pos = _unit_pos(unit)
    if pos is not None:
        return ("pos", _stem_of(unit), round(pos[0], 1), round(pos[2], 1))
    return ("obj", id(unit))


def _action_ids(unit):
    if not isinstance(unit, dict):
        return set()
    out = set()
    for raw in unit.get("actions") or []:
        try:
            out.add(int(raw))
        except (TypeError, ValueError):
            continue
    return out


def _is_ground_loot(unit):
    """地上掉落：带拾取码、又不是会还手的活物。"""
    actions = _action_ids(unit)
    if 9 not in actions or 6 in actions:
        return False
    if isinstance(unit, dict) and unit.get("hostile") is True:
        return False
    return True


def _is_dead_unit(unit):
    if not isinstance(unit, dict):
        return False
    if unit.get("dead") is True or unit.get("alive") is False:
        return True
    hp = _num_val(unit.get("hp"))
    return hp is not None and hp <= 0


def _is_pond(unit):
    stem = _stem_of(unit)
    return bool(stem) and any(hint in stem for hint in _POND_HINTS)


def iter_combat_units(obs):
    """hostiles + nearby 合并去重。读不到的那一侧跳过，不把 None 当成清空。"""
    if not isinstance(obs, dict):
        return []
    out = []
    seen = set()
    for key in ("hostiles", "nearby"):
        rows = obs.get(key)
        if not isinstance(rows, (list, tuple)):
            continue
        for unit in rows:
            if not isinstance(unit, dict):
                continue
            ident = _kite_identity(unit)
            if ident in seen:
                continue
            seen.add(ident)
            out.append(unit)
    return out


def unit_distance(obs, unit):
    return _unit_dist(obs, unit)


def unit_xz(unit):
    pos = _unit_pos(unit)
    if pos is None:
        return None
    return (pos[0], pos[2])


def phase_of(obs):
    return _phase(obs)


def _static_stem_hit(stem):
    """名字本身就是房子/头/蛋/巢/雕像，不是会走A的活体。"""
    low = str(stem or "").strip().lower()
    if not low:
        return False
    if low in _STATIC_NON_FIGHTER_EXACT or low.replace("_", "") in _STATIC_NON_FIGHTER_FLAT:
        return True
    return any(
        low.endswith(suffix) or (suffix + "_") in low
        for suffix in _STATIC_NON_FIGHTER_SUFFIXES
    )


def _is_static_non_fighter(prefab_or_unit):
    """静态非战斗建筑/巢穴/道具。前缀兜底不许把它们认成猪人、蜘蛛或高脚鸟。"""
    if isinstance(prefab_or_unit, dict) and domain_kb.is_hostile_nest_unit(prefab_or_unit):
        return True
    raw = _raw_prefab(prefab_or_unit)
    if not raw:
        return False
    return _static_stem_hit(raw) or _static_stem_hit(domain_kb.engine_prefab(raw))


def get_kite_profile(prefab_or_unit):
    """先剥引擎后缀精确查，再按前缀兜底。查不到返回 None，调用方不要硬打。

    静态建筑/巢穴/道具不是活体。读到了动作列表、里面却没有攻击码、
    也没被标成 hostile 的，同样不能当成会还手的目标。
    """
    if _is_static_non_fighter(prefab_or_unit):
        return None
    if isinstance(prefab_or_unit, dict) and prefab_or_unit.get("hostile") is not True:
        actions = prefab_or_unit.get("actions")
        if isinstance(actions, (list, tuple)) and actions and 6 not in _action_ids(prefab_or_unit):
            return None
    raw = _raw_prefab(prefab_or_unit)
    if not raw:
        return None
    stem = domain_kb.engine_prefab(raw)
    if not stem:
        return None
    row = KITE_PROFILES.get(stem)
    if row is None:
        for prefix, key in KITE_PREFIX_FALLBACK:
            if _prefix_hit(stem, prefix):
                row = KITE_PROFILES.get(key)
                break
    if row is None:
        return None
    return dict(row)


def kite_target_matches(stem, wanted):
    """--target spider 不吞 spider_warrior；koalefant 要罩住同节奏的夏冬象。"""
    stem = domain_kb.engine_prefab(stem)
    wanted = domain_kb.engine_prefab(wanted)
    if not stem or not wanted or wanted == "auto":
        return wanted == "auto"
    if stem == wanted:
        return True
    if not stem.startswith(wanted + "_"):
        return False
    own = KITE_PROFILES.get(stem)
    base = KITE_PROFILES.get(wanted)
    # 打法不同的变体（蜘蛛战士）不能被短名拐走。同节奏的 leif_ / koalefant_ 可以。
    if own is not None and base is not None and own.get("label") != base.get("label"):
        return False
    return True


def _item_rows(snap):
    """装备栏、身上、背包明细。耐久判断以这些行为准，光有计数时再看 inventory。"""
    if not isinstance(snap, dict):
        return []
    rows = []
    equipped = snap.get("equipped")
    if isinstance(equipped, str) and equipped:
        rows.append({"prefab": equipped})
    elif isinstance(equipped, dict):
        if equipped.get("prefab") or equipped.get("name"):
            rows.append(equipped)
        hand = equipped.get("hand") or equipped.get("weapon")
        if isinstance(hand, dict):
            rows.append(hand)
        elif isinstance(hand, str) and hand:
            rows.append({"prefab": hand})
        head = equipped.get("head") or equipped.get("hat")
        if isinstance(head, dict):
            rows.append(head)
        elif isinstance(head, str) and head:
            rows.append({"prefab": head})
    for key in ("equipped_items", "inventory_items"):
        items = snap.get(key)
        if not isinstance(items, (list, tuple)):
            continue
        for it in items:
            if isinstance(it, dict) and (it.get("prefab") or it.get("name")):
                rows.append(it)
            elif isinstance(it, str) and it:
                rows.append({"prefab": it})
    for key in ("body_armor", "head_armor", "hat"):
        it = snap.get(key)
        if isinstance(it, dict) and (it.get("prefab") or it.get("name")):
            rows.append(it)
        elif isinstance(it, str) and it:
            rows.append({"prefab": it})
    return rows


def _row_present(row):
    num = row.get("num", row.get("count", 1))
    if num is None:
        return True
    got = _num_val(num)
    return got is None or got > 0


def _usable_stem(snap, stem):
    """有一条耐久未知或 >0 就算能用。明细全是 0 时，即使计数写着 1 也不用。"""
    if not stem:
        return False
    saw = False
    usable = False
    for row in _item_rows(snap):
        if _stem_of(row) != stem or not _row_present(row):
            continue
        saw = True
        dur = _dur(row)
        if dur is None or dur > 0:
            usable = True
    if saw:
        return usable
    return _count(snap, stem) > 0


def select_best_weapon(snap):
    """从已装备和背包里挑最强还能用的武器。耐久 <= 0 的跳过。没有就 None。"""
    if not isinstance(snap, dict):
        return None
    for stem in WEAPON_PRIORITY:
        if _usable_stem(snap, stem):
            return stem
    return None


def _held_weapon_dur(snap):
    """手上那件武器的耐久。读不到就是 None，不拿护甲或背包里的矛凑数。"""
    if not isinstance(snap, dict):
        return None
    equipped = snap.get("equipped")
    if isinstance(equipped, dict):
        hand = equipped.get("hand") or equipped.get("weapon")
        if isinstance(hand, dict):
            stem = _stem_of(hand)
            if stem in WEAPON_PRIORITY:
                dur = _dur(hand)
                if dur is not None:
                    return dur
        elif isinstance(hand, str):
            stem = domain_kb.engine_prefab(hand)
            if stem in WEAPON_PRIORITY:
                dur = _dur(equipped)
                if dur is None:
                    dur = _num_val(snap.get("equipped_dur"))
                if dur is not None:
                    return dur
        stem = _stem_of(equipped)
        if stem in WEAPON_PRIORITY:
            dur = _dur(equipped)
            if dur is not None:
                return dur
    elif isinstance(equipped, str):
        stem = domain_kb.engine_prefab(equipped)
        if stem in WEAPON_PRIORITY:
            return _num_val(snap.get("equipped_dur"))
    for it in snap.get("equipped_items") or []:
        if not isinstance(it, dict):
            continue
        stem = _stem_of(it)
        if stem not in WEAPON_PRIORITY:
            continue
        slot = _int_val(it.get("equip_slot"))
        bag_type = _int_val(it.get("bag_type"))
        # 手槽是 equip_slot=1。只写 bag_type=3 时也认，但已经用武器名滤过，不会把甲当成矛。
        if slot == 1 or (slot is None and bag_type == BAG_EQUIP_SLOT):
            dur = _dur(it)
            if dur is not None:
                return dur
    return None


def _is_guard_stem(stem):
    return stem in KITE_ARMOR_PREFABS or stem in HELMET_PREFABS


def _worn_guard_row(snap):
    """身上那件护甲的明细，用来读 _dur()。没有明细就 None，别编耐久。"""
    if not isinstance(snap, dict):
        return None
    stem = worn_guard(snap)
    if not stem:
        return None
    body = _body_armor_of(snap)
    if isinstance(body, dict) and _stem_of(body) == stem:
        return body
    for key in ("head_armor", "hat"):
        row = snap.get(key)
        if isinstance(row, dict) and _stem_of(row) == stem:
            return row
    equipped = snap.get("equipped")
    if isinstance(equipped, dict):
        head = equipped.get("head") or equipped.get("hat")
        if isinstance(head, dict) and _stem_of(head) == stem:
            return head
    for it in snap.get("equipped_items") or []:
        if not isinstance(it, dict) or _stem_of(it) != stem:
            continue
        if _worn_row(it, snap):
            return it
    return None


def _is_bag_guard(row, snap):
    """背包里还能换上的甲/盔。身上那件、耐久已低于出战线的，都不算备用。"""
    if not isinstance(row, dict) or not isinstance(snap, dict) or not _row_present(row):
        return False
    stem = _stem_of(row)
    if not _is_guard_stem(stem):
        return False
    if row is snap.get("body_armor") or row is snap.get("head_armor") or row is snap.get("hat"):
        return False
    bag_type = _int_val(row.get("bag_type"))
    if bag_type == BAG_EQUIP_SLOT:
        return False
    if bag_type is None and _worn_row(row, snap) and stem == worn_guard(snap):
        return False
    dur = _dur(row)
    if dur is not None and dur < KITE_ARMOR_MIN_PCT:
        return False
    return True


def _spare_guard(snap):
    """身上甲太残时，用 choose_guard 在背包快照里挑一件能换的。没有就 None。"""
    if not isinstance(snap, dict):
        return None
    rows = [row for row in _item_rows(snap) if _is_bag_guard(row, snap)]
    counts = {}
    if not rows:
        worn = worn_guard(snap)
        inv = _inv(snap)
        for stem in list(KITE_ARMOR_PREFABS) + list(HELMET_PREFABS):
            total = inv.get(stem) or 0
            bag = total - (1 if worn == stem else 0)
            if bag > 0:
                counts[stem] = bag
    if not rows and not counts:
        return None
    masked = {"inventory_items": rows}
    if counts:
        masked["inventory"] = counts
    return choose_guard(masked)


def equipped_weapon(snap):
    """手上那件是不是武器。读不到返回 None，别把木甲当成手持。"""
    if not isinstance(snap, dict):
        return None
    equipped = snap.get("equipped")
    if isinstance(equipped, str):
        stem = domain_kb.engine_prefab(equipped)
        return stem if stem in WEAPON_PRIORITY else None
    if isinstance(equipped, dict):
        hand = equipped.get("hand") or equipped.get("weapon")
        if isinstance(hand, dict):
            stem = _stem_of(hand)
            if stem in WEAPON_PRIORITY:
                return stem
        elif isinstance(hand, str):
            stem = domain_kb.engine_prefab(hand)
            if stem in WEAPON_PRIORITY:
                return stem
        stem = _stem_of(equipped)
        if stem in WEAPON_PRIORITY:
            return stem
    for it in snap.get("equipped_items") or []:
        if not isinstance(it, dict):
            continue
        slot = _int_val(it.get("equip_slot"))
        if slot is not None and slot != 1:
            continue
        bag_type = _int_val(it.get("bag_type"))
        if bag_type is not None and bag_type != BAG_EQUIP_SLOT:
            continue
        stem = _stem_of(it)
        if stem in WEAPON_PRIORITY and (slot == 1 or bag_type == BAG_EQUIP_SLOT):
            return stem
    return None


def _worn_row(row, snap):
    """装备栏明细里，bag_type=1 是背包备份，不能当成已经穿上。"""
    if not isinstance(row, dict):
        return False
    bag_type = _int_val(row.get("bag_type"))
    if bag_type == BAG_EQUIP_SLOT:
        return True
    if bag_type is not None:
        return False
    body = _body_armor_of(snap)
    if isinstance(body, dict) and _stem_of(body) == _stem_of(row):
        body_id = _int_val(body.get("item_obj_id"))
        row_id = _int_val(row.get("item_obj_id"))
        if body_id is not None and row_id is not None:
            return body_id == row_id
    return True


def worn_guard(snap):
    """身上的木甲/草甲/头盔。没穿返回 None。"""
    if not isinstance(snap, dict):
        return None
    body = _stem_of(_body_armor_of(snap))
    if body in ("armorwood", "armorgrass"):
        return body
    for key in ("head_armor", "hat"):
        stem = _stem_of(snap.get(key))
        if stem in HELMET_PREFABS or stem in KITE_ARMOR_PREFABS:
            return stem
    equipped = snap.get("equipped")
    if isinstance(equipped, dict):
        head = equipped.get("head") or equipped.get("hat")
        stem = _stem_of(head)
        if stem in HELMET_PREFABS or stem in KITE_ARMOR_PREFABS:
            return stem
    for it in snap.get("equipped_items") or []:
        if not isinstance(it, dict):
            continue
        stem = _stem_of(it)
        if stem not in HELMET_PREFABS and stem not in KITE_ARMOR_PREFABS:
            continue
        if _worn_row(it, snap):
            return stem
    return None


def choose_guard(snap):
    """还没穿时，按头盔优先、再木甲、再草甲挑一件能用的。"""
    worn = worn_guard(snap)
    if worn:
        return worn
    for stem in KITE_ARMOR_PREFABS:
        if _usable_stem(snap, stem):
            return stem
    for stem in HELMET_PREFABS:
        if _usable_stem(snap, stem):
            return stem
    return None


def guard_ready(snap):
    return bool(worn_guard(snap) or choose_guard(snap))


def kite_loadout(snap):
    return {
        "weapon": select_best_weapon(snap),
        "weapon_held": equipped_weapon(snap),
        "armor": worn_guard(snap),
        "armor_ready": guard_ready(snap),
    }


# 同屏敌怪只数会还手的活物。兔子/蝴蝶/鸟/花/秃鹫/草壁虎/鼹鼠即使带攻击动作码、
# 或被误标 hostile，也不算增援，免得把 PACK_LIMIT 顶爆。
# 普通 bee 中立；bee_angry 是杀人蜂。
# domain_kb 的 bee_ 被动前缀会把 bee_angry 藏成中立，这里必须单独认回来。
_PACK_HARMLESS_EXACT = frozenset({
    "butterfly", "rabbit", "crow", "robin", "robin_winter", "canary",
    "puffin", "bee", "flower", "flowers",
    "buzzard", "grassgecko", "mole",
})
_PACK_HARMLESS_PREFIXES = (
    "butterfly_", "rabbit_", "crow_", "robin_", "canary_", "puffin_",
    "flower_", "flowers_", "bee_",
    "buzzard_", "grassgecko_", "mole_",
)


def _is_angry_bee(stem):
    return stem == "bee_angry" or (stem or "").startswith("bee_angry_")


def _is_pack_bystander(unit):
    """中立无害生物。杀人蜂先排除，别被 bee_ 前缀吞掉。"""
    stem = _stem_of(unit)
    if not stem or _is_angry_bee(stem):
        return False
    if stem in _PACK_HARMLESS_EXACT or stem in domain_kb.PASSIVE_RESOURCES:
        return True
    if any(stem.startswith(prefix) for prefix in _PACK_HARMLESS_PREFIXES):
        return True
    return any(stem.startswith(name + "_") for name in domain_kb.PASSIVE_RESOURCES)


def _is_fighter(unit):
    if not isinstance(unit, dict) or _is_dead_unit(unit) or _is_ground_loot(unit):
        return False
    # 猪人房/猪头/蛋/巢穴即使被误标 hostile，也不算同屏会参战的活体。
    if domain_kb.is_hostile_nest_unit(unit) or _is_static_non_fighter(unit):
        return False
    # 误标 hostile 的兔子/蝴蝶/花也不能算进同屏敌怪。
    if _is_pack_bystander(unit):
        return False
    if _is_angry_bee(_stem_of(unit)):
        return True
    if unit.get("hostile") is True:
        return True
    if get_kite_profile(unit):
        return True
    return domain_kb.is_hostile_unit(unit)


def _pack_count(obs, radius=KITE_SIGHT_RADIUS):
    try:
        limit = float(radius)
    except (TypeError, ValueError):
        limit = KITE_SIGHT_RADIUS
    count = 0
    for unit in iter_combat_units(obs):
        if not _is_fighter(unit):
            continue
        dist = _unit_dist(obs, unit)
        if dist is None or dist <= limit + 1e-6:
            count += 1
    return count


def _herd_family(stem):
    for fam in _HERD_FAMILIES:
        if stem == fam or (stem or "").startswith(fam + "_"):
            return fam
    return None


def _herd_others(obs, unit, radius):
    family = _herd_family(_stem_of(unit))
    if not family:
        return 0
    me = _kite_identity(unit)
    others = 0
    try:
        limit = float(radius)
    except (TypeError, ValueError):
        return 0
    for row in iter_combat_units(obs):
        if _kite_identity(row) == me or _is_ground_loot(row) or _is_dead_unit(row):
            continue
        if domain_kb.is_hostile_nest_unit(row):
            continue
        if _herd_family(_stem_of(row)) != family:
            continue
        dist = _unit_dist(obs, row)
        if dist is None or dist <= limit + 1e-6:
            others += 1
    return others


def _rotate_xz(ux, uz, deg):
    rad = math.radians(deg)
    cos = math.cos(rad)
    sin = math.sin(rad)
    return (ux * cos - uz * sin, ux * sin + uz * cos)


def _hazard_points(hazards):
    points = []
    for item in hazards or []:
        if isinstance(item, dict):
            pos = _as_xz(_unit_pos(item))
            if pos is None:
                pos = _as_xz(item.get("position"))
        else:
            pos = _as_xz(item)
        if pos is not None:
            points.append(pos)
    return points


def _point_clearance(point, hazards):
    if not hazards:
        return 1e9
    return min(math.hypot(point[0] - hx, point[1] - hz) for hx, hz in hazards)


def _segment_clearance(a, b, hazards):
    if not hazards:
        return 1e9
    ax, az = a
    bx, bz = b
    dx, dz = bx - ax, bz - az
    len2 = dx * dx + dz * dz
    worst = 1e9
    for hx, hz in hazards:
        if len2 < 1e-9:
            dist = math.hypot(hx - ax, hz - az)
        else:
            t = ((hx - ax) * dx + (hz - az) * dz) / len2
            t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
            dist = math.hypot(hx - (ax + t * dx), hz - (az + t * dz))
        if dist < worst:
            worst = dist
    return worst


def plan_kite_dodge(player_pos, target_pos, dodge_dist, hazards=None):
    """远离目标的躲避点 (tx, tz)。正后方撞上活怪/巢穴/池塘就 ±45° / ±90° 侧闪。"""
    player = _as_xz(player_pos)
    target = _as_xz(target_pos)
    if player is None or target is None:
        return None
    try:
        dodge = float(dodge_dist or 0.0)
    except (TypeError, ValueError):
        dodge = 0.0
    if dodge <= 0.05:
        return (player[0], player[1])
    dx, dz = player[0] - target[0], player[1] - target[1]
    dist = math.hypot(dx, dz)
    if dist < 1e-6:
        ux, uz = 1.0, 0.0
    else:
        ux, uz = dx / dist, dz / dist
    blocks = _hazard_points(hazards)
    best = None
    best_score = None
    for ang in KITE_DODGE_ANGLES:
        rx, rz = _rotate_xz(ux, uz, ang)
        cand = (player[0] + rx * dodge, player[1] + rz * dodge)
        point_clear = _point_clearance(cand, blocks)
        path_clear = _segment_clearance(player, cand, blocks)
        clear = min(point_clear, path_clear)
        safe = clear + 1e-6 >= KITE_HAZARD_CLEARANCE
        score = (1 if safe else 0, -abs(ang), clear)
        if best_score is None or score > best_score:
            best_score = score
            best = cand
    return best


def _stand_point(player_pos, target_pos, reach):
    """站到目标身前 reach 格，沿玩家到目标的连线，不贴进碰撞圈里。"""
    player = _as_xz(player_pos)
    target = _as_xz(target_pos)
    if player is None or target is None:
        return None
    try:
        reach = float(reach)
    except (TypeError, ValueError):
        reach = 2.2
    if reach < 0.4:
        reach = 0.4
    dx, dz = player[0] - target[0], player[1] - target[1]
    dist = math.hypot(dx, dz)
    if dist <= reach + 0.08:
        return None
    if dist < 1e-6:
        return (target[0] + reach, target[1])
    scale = reach / dist
    return (target[0] + dx * scale, target[1] + dz * scale)


def _collect_hazards(obs, target):
    me = _kite_identity(target) if isinstance(target, dict) else None
    hazards = []
    for unit in iter_combat_units(obs):
        if me is not None and _kite_identity(unit) == me:
            continue
        if _is_ground_loot(unit) or _is_dead_unit(unit):
            continue
        if not (_is_fighter(unit) or domain_kb.is_hostile_nest_unit(unit) or _is_pond(unit)):
            continue
        if unit_xz(unit) is None:
            continue
        hazards.append(unit)
    return hazards


def assess_kite_engagement(obs, unit, min_hp=FIGHT_HP_MIN, profile=None, phase=None):
    """走A开战门槛。不过就别点攻击键。返回 {ok, code, reason}。"""
    if not isinstance(unit, dict):
        return {"ok": False, "code": "NO_TARGET", "reason": "没有可走A的目标"}
    profile = profile or get_kite_profile(unit)
    if not profile:
        return {"ok": False, "code": "NO_PROFILE", "reason": "这个生物没有走位打法"}
    if phase is None:
        phase = _phase(obs)
    if phase in ("night", "imminent_night"):
        return {"ok": False, "code": "NIGHT", "reason": "夜晚/临夜不开打"}
    hp = _hp_of(obs)
    try:
        need = float(min_hp)
    except (TypeError, ValueError):
        need = float(FIGHT_HP_MIN)
    if hp is None or hp < need:
        return {
            "ok": False, "code": "LOW_HP",
            "reason": "血量不足(hp=%s，需要≥%s)" % (_fmt_num(hp), _fmt_num(need)),
        }
    if not select_best_weapon(obs):
        return {"ok": False, "code": "NO_WEAPON", "reason": "没有可用武器"}
    if not guard_ready(obs):
        return {"ok": False, "code": "NO_ARMOR", "reason": "没有木甲/草甲/头盔"}
    if profile.get("bait_first") and unit_xz(unit) is None:
        return {"ok": False, "code": "NO_POSITION", "reason": "目标没有坐标，无法走位"}
    limit = profile.get("max_pack")
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = None
    if limit is not None:
        count = _pack_count(obs, KITE_SIGHT_RADIUS)
        if count > limit:
            return {
                "ok": False, "code": "PACK_LIMIT",
                "reason": "同屏敌怪 %d 只，超过上限 %d，不硬打" % (count, limit),
            }
    herd_radius = profile.get("herd_radius")
    if herd_radius:
        others = _herd_others(obs, unit, herd_radius)
        if others > 0:
            return {
                "ok": False, "code": "HERD",
                "reason": "附近 %s 格内还有 %d 只同类，拒绝开怪" % (
                    _fmt_num(herd_radius), others),
            }
    return {"ok": True, "code": "OK", "reason": ""}


def apply_kite_overrides(profile, hits=None, dodge_dist=None):
    """拷一份再改。0 是合法的躲避距离，不能跟「没传」混成一回事。"""
    out = dict(profile or {})
    if hits is not None:
        try:
            out["hits"] = max(1, int(hits))
        except (TypeError, ValueError):
            pass
    if dodge_dist is not None:
        try:
            out["dodge_dist"] = max(0.0, float(dodge_dist))
        except (TypeError, ValueError):
            pass
    if "bait_range" not in out:
        try:
            reach = float(out.get("attack_range") or 2.2)
        except (TypeError, ValueError):
            reach = 2.2
        out["bait_range"] = max(1.3, reach * 0.72)
    return out


def kite_rhythm(trace):
    """把走位轨迹压成测试和好读的节奏串。已经贴脸的空接近不记。"""
    out = []
    for row in trace or []:
        if not isinstance(row, dict):
            continue
        op = row.get("op")
        if op == "approach" and row.get("skipped"):
            continue
        if op in ("approach", "dodge"):
            out.append("%s:%s" % (op, row.get("kind") or ""))
        elif op == "hit":
            out.append("hit")
        elif op == "wait":
            out.append("wait")
    return out


class KiteCombatSkill:
    """主动走位走A。依赖全部可注入，离线单测不碰 adb、不截图。

    节奏：战前门槛 → 中立怪先轻捅、等伤害帧再拉开，主动怪走近引诱后撤 →
    贴近打 N 刀 → 落刀后再拉开 → 等挥空 → 再读血线。
    走A连段（dodge_dist>0）连击途中不跨 ADB 读血，避免连刀被拖过攻击间隔。
    连击压制（dodge_dist=0）不侧闪，每轮 4 刀无阻塞打完再查状态，避免每刀 ADB 读内存打断硬直。
    """

    name = "kite_combat"

    def __init__(self, tap_fn=None, read_fast_fn=None, read_nearby_fn=None,
                 read_inv_fn=None, move_skill=None, equip_skill=None,
                 coords=None, sleep_fn=None, clock_fn=None,
                 min_hp=FIGHT_HP_MIN, flee_hp=FIGHT_FLEE_HP,
                 hits=None, dodge_dist=None, max_cycles=KITE_MAX_CYCLES,
                 sight_radius=KITE_SIGHT_RADIUS):
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_nearby_fn = read_nearby_fn
        self.read_inv_fn = read_inv_fn
        self.move_skill = move_skill
        self.equip_skill = equip_skill
        self.coords = coords
        self.sleep_fn = sleep_fn
        self.clock_fn = clock_fn
        try:
            self.min_hp = float(min_hp)
        except (TypeError, ValueError):
            self.min_hp = float(FIGHT_HP_MIN)
        try:
            self.flee_hp = float(flee_hp)
        except (TypeError, ValueError):
            self.flee_hp = float(FIGHT_FLEE_HP)
        self.hits_override = hits
        self.dodge_override = dodge_dist
        try:
            self.max_cycles = max(1, int(max_cycles))
        except (TypeError, ValueError):
            self.max_cycles = KITE_MAX_CYCLES
        try:
            self.sight_radius = float(sight_radius)
        except (TypeError, ValueError):
            self.sight_radius = KITE_SIGHT_RADIUS
        self.trace = []
        self._hits = 0
        self._dodges = 0
        self._cycles = 0
        self._start_hp = None
        self._last_hp = None
        self._target_name = None
        self._pattern = None
        self._target_key = None
        self._last_pos = None
        self._target_last_xz = None
        self._dur_start = None
        self._dur_now = None
        self._dur_drop = None
        self._loot_baseline = set()
        self._active_profile = None
        self._active_unit = None
        self._active_view = None
        self._disengage_attempted = False

    def execute(self, snap=None, target=None, **kwargs):
        t0 = time.time()
        self.trace = []
        self._hits = 0
        self._dodges = 0
        self._cycles = 0
        self._disengage_attempted = False
        self._target_last_xz = None
        self._dur_start = None
        self._dur_now = None
        self._dur_drop = None
        self._loot_baseline = set()
        snap = snap if isinstance(snap, dict) else (self._nearby() or self._fast() or {})
        snap = snap or {}
        wanted = target if target is not None else kwargs.get("target")
        unit = self._resolve_target(snap, wanted)
        if unit is None:
            return _res(False, "NO_TARGET", "没有可走A的目标", False, t0=t0)
        base = get_kite_profile(unit)
        if not base:
            name = _stem_of(unit) or "?"
            return _res(False, "NO_PROFILE", "%s 没有走位打法" % name, False, t0=t0)
        profile = apply_kite_overrides(
            base,
            kwargs.get("hits", self.hits_override),
            kwargs.get("dodge_dist", self.dodge_override),
        )
        self._target_name = _stem_of(unit) or _raw_prefab(unit)
        self._pattern = profile.get("label")
        self._target_key = _kite_identity(unit)
        self._remember_unit(unit)
        self._last_pos = snap.get("position")
        self._active_profile = profile
        # 开战前先读手持耐久。读不到保持 None，拒绝路径也不编 0 次命中。
        self._capture_durability(snap, baseline=True)
        phase = self._phase_now(snap)
        gate = assess_kite_engagement(
            snap, unit, min_hp=self.min_hp, profile=profile, phase=phase,
        )
        if not gate.get("ok"):
            return _res(
                False, gate.get("code") or "GATE_REFUSED", gate.get("reason") or "",
                False, delta=self._delta(), t0=t0,
            )
        attack_xy = self._attack_xy()
        if attack_xy is None:
            return _res(
                False, "UNVERIFIED_COORDS", "攻击键未验证，拒绝盲点开打",
                False, delta=self._delta(), t0=t0,
            )
        ready, code, reason = self._prepare_gear(snap)
        if not ready:
            return _res(False, code, reason, False, delta=self._delta(), t0=t0)
        # 换装后再定基准，避免把换下来的旧武器耐久当成这一仗的起点。
        self._capture_durability(snap, baseline=True)
        self._start_hp = _hp_of(self._fast() or snap)
        if self._start_hp is None:
            self._start_hp = _hp_of(snap)
        self._last_hp = self._start_hp
        view = snap
        self._active_profile = profile
        self._active_unit = unit
        self._active_view = view
        if profile.get("bait_first") and float(profile.get("dodge_dist") or 0) > 0:
            ok, err = self._bait(view, unit, profile, t0)
            if not ok:
                return err
            view = self._refresh(view)
            self._last_pos = self._player_pos(self._last_pos)
            self._active_view = view
            located = self._locate(view)
            if located is None and _view_has_units(view):
                return self._fail(t0, "TARGET_LOST", "引诱时目标消失", False)
            if located is not None:
                unit = located
                self._remember_unit(unit)
            abort = self._mid_abort(view, profile, t0)
            if abort is not None:
                return abort
        while self._cycles < self.max_cycles:
            view = self._refresh(view)
            self._active_view = view
            self._capture_durability()
            located = self._locate(view)
            if located is None and _view_has_units(view):
                return self._resolve_missing(view, t0)
            if located is not None:
                unit = located
                self._remember_unit(unit)
            abort = self._mid_abort(view, profile, t0)
            if abort is not None:
                return abort
            # 走A和连击压制都不在连击途中跨 ADB 读内存。
            # 连击压制每轮打完再查状态，避免每刀读内存打断硬直。
            kite = float(profile.get("dodge_dist") or 0) > 0
            if not kite:
                hp_abort = self._hp_abort(t0)
                if hp_abort is not None:
                    return hp_abort
            self._cycles += 1
            reach = profile.get("attack_range") or 2.2
            if not self._approach(unit, reach, "strike"):
                return self._fail(t0, "FLEE_ABORT", "贴近失败，熔断撤离", False)
            if not self._ensure_in_range(unit, reach, "strike"):
                return self._fail(t0, "FLEE_ABORT", "贴近失败，熔断撤离", False)
            self._last_pos = self._player_pos(self._last_pos)
            burst = max(1, int(profile.get("hits") or 1))
            swing_sleep = profile.get("swing_sleep") or 0
            for _i in range(burst):
                _tap(self.tap_fn, attack_xy)
                self.trace.append({"op": "hit"})
                self._hits += 1
                self._pause(swing_sleep)
            if kite:
                # 连击 swing 0.50~0.55 仍可能短于伤害帧。landed < 0.60 时补 0.15s，
                # 等最后一刀落完再拉摇杆，避免末刀被打断。
                try:
                    landed = float(profile.get("swing_sleep") or 0)
                except (TypeError, ValueError):
                    landed = 0.0
                if burst >= 2 and landed < 0.60:
                    self._pause(0.15)
                if not self._dodge(view, unit, profile, "kite"):
                    return self._fail(t0, "FLEE_ABORT", "躲避走位失败，熔断撤离", False)
                self._pause(profile.get("dodge_wait_s") or 0)
            view = self._refresh(view)
            self._active_view = view
            self._capture_durability()
            if self._locate(view) is None and _view_has_units(view):
                return self._resolve_missing(view, t0)
            abort = self._mid_abort(view, profile, t0)
            if abort is not None:
                return abort
            hp_abort = self._hp_abort(t0)
            if hp_abort is not None:
                return hp_abort
        return self._fail(t0, "FLEE_ABORT", "超过最大走位轮次未击杀，熔断撤离", False)

    def _resolve_target(self, snap, wanted):
        if isinstance(wanted, dict):
            return wanted
        rows = []
        for unit in iter_combat_units(snap):
            if _is_ground_loot(unit) or _is_dead_unit(unit):
                continue
            if not get_kite_profile(unit):
                continue
            if isinstance(wanted, str) and wanted and wanted != "auto":
                if not kite_target_matches(_stem_of(unit), wanted):
                    continue
            dist = _unit_dist(snap, unit)
            rows.append((dist if dist is not None else 1e9, unit))
        if not rows:
            return None
        rows.sort(key=lambda item: item[0])
        return rows[0][1]

    def _prepare_gear(self, snap):
        weapon = select_best_weapon(snap)
        if not weapon:
            return False, "NO_WEAPON", "没有可用武器"
        if equipped_weapon(snap) != weapon:
            if not _ok_of(self._equip(weapon, snap)):
                return False, "NO_WEAPON", "换上 %s 失败" % weapon
            self.trace.append({"op": "equip", "prefab": weapon})
        worn = worn_guard(snap)
        if not worn:
            guard = choose_guard(snap)
            if not guard:
                return False, "NO_ARMOR", "没有木甲/草甲/头盔"
            if not _ok_of(self._equip(guard, snap)):
                return False, "NO_ARMOR", "穿上 %s 失败" % guard
            self.trace.append({"op": "equip", "prefab": guard})
            return True, "", ""
        row = _worn_guard_row(snap)
        dur = _dur(row) if row is not None else None
        if dur is not None and dur < KITE_ARMOR_MIN_PCT:
            spare = _spare_guard(snap)
            if not spare:
                return False, "NO_ARMOR", "护甲耐久过低且无备用甲"
            if not _ok_of(self._equip(spare, snap)):
                return False, "NO_ARMOR", "穿上 %s 失败" % spare
            self.trace.append({"op": "equip", "prefab": spare})
        return True, "", ""

    def _bait(self, view, unit, profile, t0):
        if profile.get("bait_poke"):
            # 中立怪靠走进攻击范围不会挥拳。先贴到攻击距离轻捅 1 刀，
            # 等伤害帧落完（至少 0.65s，与单刀命中帧对齐）再拉开躲第一下。
            reach = profile.get("attack_range") or 2.2
            if not self._approach(unit, reach, "bait"):
                return False, self._fail(t0, "FLEE_ABORT", "引诱贴近失败，熔断撤离", False)
            if not self._ensure_in_range(unit, reach, "bait"):
                return False, self._fail(t0, "FLEE_ABORT", "贴近失败，熔断撤离", False)
            self._last_pos = self._player_pos(self._last_pos)
            attack_xy = self._attack_xy()
            if attack_xy is None:
                return False, self._fail(
                    t0, "UNVERIFIED_COORDS", "攻击键未验证，拒绝盲点开打", False,
                )
            _tap(self.tap_fn, attack_xy)
            self.trace.append({"op": "hit", "kind": "bait_poke"})
            self._hits += 1
            try:
                swing = float(profile.get("swing_sleep") or 0.18)
            except (TypeError, ValueError):
                swing = 0.18
            self._pause(max(0.65, swing))
            if not self._dodge(view, unit, profile, "bait"):
                return False, self._fail(t0, "FLEE_ABORT", "引诱后撤失败，熔断撤离", False)
            self._pause(profile.get("dodge_wait_s") or 0)
            return True, None
        reach = profile.get("bait_range") or profile.get("attack_range") or 1.6
        if not self._approach(unit, reach, "bait"):
            return False, self._fail(t0, "FLEE_ABORT", "引诱贴近失败，熔断撤离", False)
        self._last_pos = self._player_pos(self._last_pos)
        if not self._dodge(view, unit, profile, "bait"):
            return False, self._fail(t0, "FLEE_ABORT", "引诱后撤失败，熔断撤离", False)
        self._pause(profile.get("dodge_wait_s") or 0)
        return True, None

    def _approach(self, unit, reach, kind):
        pos = self._player_pos(self._last_pos)
        point = _stand_point(pos, _unit_pos(unit), reach)
        if point is None:
            self.trace.append({"op": "approach", "kind": kind, "skipped": True})
            return True
        self.trace.append({
            "op": "approach", "kind": kind, "skipped": False,
            "x": point[0], "z": point[1],
        })
        # strike 收到 0.35。旧 0.65 叠在 attack_range 上会停到 2.45u 外，
        # 点攻击后还在自动走近，后撤就把这一刀拉断。bait 仍放 0.65。
        arrive = 0.35 if kind == "strike" else 0.65
        if self._go(pos, point, arrive):
            return True
        gap = self._live_gap(unit)
        if gap is None:
            return False
        return gap <= self._approach_limit(unit, reach) + 1e-6

    def _dodge(self, view, unit, profile, kind):
        dodge_dist = float(profile.get("dodge_dist") or 0.0)
        if dodge_dist <= 0:
            return True
        # 最后一刀到起步拉开不能再阻塞读一次内存。有缓存坐标就直接用。
        if self._last_pos is not None:
            pos = self._last_pos
        else:
            pos = self._player_pos(None)
        target_pos = _unit_pos(unit)
        point = plan_kite_dodge(pos, target_pos, dodge_dist, _collect_hazards(view, unit))
        if point is None:
            return False
        self.trace.append({
            "op": "dodge", "kind": kind, "x": point[0], "z": point[1],
        })
        self._dodges += 1
        if self._go(pos, point, 0.55):
            return True
        # 草/石头蹭偏 0.2 格不算后撤失败，只要和活怪的实际距离已经拉开。
        gap = self._live_gap(unit)
        if gap is None:
            return False
        return gap + 1e-9 >= max(2.6, dodge_dist * 0.72)

    def _approach_limit(self, unit, reach):
        try:
            reach_n = float(reach)
        except (TypeError, ValueError):
            reach_n = 2.2
        attack = reach_n
        profile = get_kite_profile(unit)
        if isinstance(profile, dict) and profile.get("attack_range") is not None:
            try:
                attack = float(profile.get("attack_range"))
            except (TypeError, ValueError):
                attack = reach_n
        return max(reach_n, attack) + 0.6

    def _live_gap(self, unit):
        """走位没落到静态点时，用实时坐标重算到活怪的距离。刷得到就用新坐标。"""
        view = self._nearby()
        pos = _as_xz(view.get("position")) if isinstance(view, dict) else None
        if pos is None:
            fast = self._fast()
            if isinstance(fast, dict):
                pos = _as_xz(fast.get("position"))
                if not isinstance(view, dict):
                    view = fast
        target = self._live_target_xz(view, unit)
        if pos is None or target is None:
            return None
        self._last_pos = [pos[0], 0.0, pos[1]]
        return math.hypot(pos[0] - target[0], pos[1] - target[1])

    def _live_target_xz(self, view, unit):
        located = None
        if isinstance(view, dict):
            if self._target_key:
                located = self._locate(view)
            if located is None and isinstance(unit, dict):
                key = _kite_identity(unit)
                for row in iter_combat_units(view):
                    if _is_dead_unit(row):
                        continue
                    if _kite_identity(row) == key:
                        located = row
                        break
        src = located if located is not None else unit
        if src is None:
            return None
        return unit_xz(src)

    def _go(self, pos, xz, arrive):
        if self.move_skill is None:
            return False
        xyz = [float(xz[0]), 0.0, float(xz[1])]
        walked = _walk(
            self.move_skill, pos, xyz, arrive=arrive, max_steps=12,
            pos_fn=_live_pos(self.read_fast_fn, pos),
        )
        if walked is None:
            return False
        if isinstance(walked, dict) and walked.get("ok") is False:
            return False
        self._last_pos = xyz
        return True

    def _mid_abort(self, view, profile, t0):
        phase = self._phase_now(view)
        if phase in ("night", "imminent_night"):
            return self._fail(t0, "FLEE_ABORT", "战斗中临夜/入夜熔断撤离", False)
        count = _pack_count(view, self.sight_radius)
        limit = profile.get("max_pack")
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = None
        if limit is not None and count > limit:
            return self._fail(
                t0, "FLEE_ABORT",
                "同屏增援 %d 只，超过上限 %d，熔断撤离" % (count, limit), False,
            )
        if profile.get("herd_radius") and self._live_herd(view, profile) > 1:
            return self._fail(t0, "FLEE_ABORT", "战斗中靠近牛群，熔断撤离", False)
        return None

    def _live_herd(self, view, profile):
        radius = profile.get("herd_radius")
        if not radius:
            return 0
        family = _herd_family(self._target_name)
        if not family:
            return 0
        count = 0
        for row in iter_combat_units(view):
            if _is_ground_loot(row) or _is_dead_unit(row):
                continue
            if _herd_family(_stem_of(row)) != family:
                continue
            dist = _unit_dist(view, row)
            if dist is None or dist <= float(radius) + 1e-6:
                count += 1
        return count

    def _hp_abort(self, t0):
        fast = self._fast()
        hp = _hp_of(fast) if isinstance(fast, dict) else None
        if hp is None:
            return None
        self._last_hp = hp
        if hp <= self.flee_hp:
            return self._fail(
                t0, "FLEE_ABORT",
                "战斗中血量熔断(hp=%s≤%s)" % (_fmt_num(hp), _fmt_num(self.flee_hp)),
                False, hp=hp,
            )
        return None

    def _locate(self, view):
        if not isinstance(view, dict):
            return None
        for row in iter_combat_units(view):
            if _is_dead_unit(row):
                continue
            if _kite_identity(row) == self._target_key:
                return row
        return None

    def _refresh(self, fallback):
        got = self._nearby()
        if isinstance(got, dict) and _view_has_units(got):
            if not got.get("position") and isinstance(fallback, dict) and fallback.get("position"):
                got = dict(got)
                got["position"] = fallback.get("position")
            return got
        return fallback if isinstance(fallback, dict) else {}

    def _player_pos(self, fallback):
        fast = self._fast() or {}
        pos = fast.get("position") if isinstance(fast, dict) else None
        if isinstance(pos, (list, tuple)) and pos:
            self._last_pos = pos
            return pos
        if self._last_pos is not None:
            return self._last_pos
        return fallback

    def _phase_now(self, snap, fast=None):
        if self.clock_fn is not None:
            try:
                clock = self.clock_fn()
            except Exception:
                clock = None
            if isinstance(clock, str) and clock:
                return clock
            if isinstance(clock, dict) and clock.get("phase"):
                return clock.get("phase")
        for src in (fast, snap):
            phase = _phase(src) if isinstance(src, dict) else None
            if phase:
                return phase
        return None

    def _pause(self, seconds):
        try:
            delay = float(seconds or 0.0)
        except (TypeError, ValueError):
            return
        if delay <= 0:
            return
        self.trace.append({"op": "wait", "s": delay})
        fn = self.sleep_fn or time.sleep
        try:
            fn(delay)
        except Exception:
            return

    def _attack_xy(self):
        ok, xy = _verified_xy(self.coords, "btn_attack")
        if ok:
            return xy
        if self.coords is None:
            return ATTACK_BTN
        return None

    def _equip(self, prefab, snap):
        if self.equip_skill is None or not hasattr(self.equip_skill, "execute"):
            return None
        try:
            return self.equip_skill.execute(prefab, snap=snap)
        except TypeError:
            try:
                return self.equip_skill.execute(prefab)
            except Exception:
                return None
        except Exception:
            return None

    def _fast(self):
        if not self.read_fast_fn:
            return None
        try:
            got = self.read_fast_fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def _nearby(self):
        if not self.read_nearby_fn:
            return None
        try:
            got = self.read_nearby_fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def _read_inv(self):
        if not self.read_inv_fn:
            return None
        try:
            got = self.read_inv_fn()
        except Exception:
            return None
        return got if isinstance(got, dict) else None

    def _read_weapon_dur(self, snap=None):
        """检查点读手持耐久。fast 有数就用 fast，否则 inv。都没有才退回传入的 snap。"""
        dur = _held_weapon_dur(self._fast())
        if dur is not None:
            return dur
        dur = _held_weapon_dur(self._read_inv())
        if dur is not None:
            return dur
        if isinstance(snap, dict):
            return _held_weapon_dur(snap)
        return None

    def _capture_loot_baseline(self, snap):
        """开战快照里已经躺着的地面物。后面多出来的才算新掉落。"""
        found = set()
        if isinstance(snap, dict):
            for row in iter_combat_units(snap):
                if _is_ground_loot(row):
                    found.add(_kite_identity(row))
        self._loot_baseline = found

    def _capture_durability(self, snap=None, baseline=False):
        """只在开战和每轮走A/连击结束后的检查点调用。连击途中不要进来。"""
        if baseline:
            self._capture_loot_baseline(snap)
        dur = self._read_weapon_dur(snap if baseline else None)
        if baseline:
            if dur is None:
                if self._dur_start is None:
                    self._dur_now = None
                    self._dur_drop = None
                return
            self._dur_start = dur
            self._dur_now = dur
            self._dur_drop = 0
            return
        if dur is None or self._dur_start is None:
            self._dur_now = dur
            self._dur_drop = None
            return
        drop = self._dur_start - dur
        if drop < 0:
            drop = 0
        self._dur_now = dur
        self._dur_drop = drop

    def _remember_unit(self, unit):
        if not isinstance(unit, dict):
            return
        self._active_unit = unit
        xz = unit_xz(unit)
        if xz is not None:
            self._target_last_xz = xz

    def _ensure_in_range(self, unit, reach, kind):
        """贴近成功后再量一次实时距离。超距就再贴近一次，仍超距返回 False。"""
        try:
            reach_n = float(reach)
        except (TypeError, ValueError):
            reach_n = 2.2
        limit = reach_n + 0.9
        gap = self._live_gap(unit)
        if gap is None or gap <= limit + 1e-6:
            return True
        if not self._approach(unit, reach_n, kind):
            return False
        gap = self._live_gap(unit)
        if gap is None:
            return False
        return gap <= limit + 1e-6

    def _resolve_missing(self, view, t0):
        """目标从活体列表消失。没有尸体或附近掉落，就不许记成击杀。"""
        if self._confirm_kill(view):
            return self._victory(t0)
        self._pause(KITE_KILL_SETTLE_S)
        view = self._refresh(view)
        self._active_view = view
        self._capture_durability()
        if self._confirm_kill(view):
            return self._victory(t0)
        return self._fail(
            t0, "TARGET_LOST",
            "目标消失但无击杀证据（耐久未降/无尸体掉落）", False,
        )

    def _confirm_kill(self, view):
        """(尸体或合格掉落) 且耐久至少掉 KITE_KILL_MIN_DUR_DROP。
        耐久读不到时，有尸体或合格掉落即算，不编一个下降值。
        """
        dead = self._target_corpse(view) is not None
        loot = self._loot_near_target(view)
        if not (dead or loot):
            return False
        drop = self._dur_drop
        if drop is None:
            return True
        try:
            return float(drop) >= KITE_KILL_MIN_DUR_DROP
        except (TypeError, ValueError):
            return False

    def _target_corpse(self, view):
        if not isinstance(view, dict) or not self._target_key:
            return None
        for row in iter_combat_units(view):
            if _kite_identity(row) != self._target_key:
                continue
            if _is_dead_unit(row):
                return row
        return None

    def _loot_names(self):
        """profile.loot 的原名和剥掉引擎后缀后的 stem，两边都认。"""
        names = set()
        profile = self._active_profile if isinstance(self._active_profile, dict) else {}
        for name in profile.get("loot") or ():
            raw = str(name or "").strip()
            if not raw:
                continue
            names.add(raw)
            stem = domain_kb.engine_prefab(raw)
            if stem:
                names.add(stem)
        return names

    def _row_hits_loot(self, row, names):
        raw = _raw_prefab(row)
        stem = _stem_of(row)
        if raw and (raw in names or domain_kb.engine_prefab(raw) in names):
            return True
        return bool(stem) and stem in names

    def _loot_near_target(self, view):
        """掉落必须是开战基线里没有的新物，并且落在最后坐标 3.5u 内。
        名字命中 profile.loot 也不例外：开战前就躺着的 pigskin 不算。
        基线是 None 或空集合时按没有旧物处理，不崩。
        """
        anchor = self._target_last_xz
        if anchor is None or not isinstance(view, dict):
            return False
        names = self._loot_names()
        baseline = self._loot_baseline if isinstance(self._loot_baseline, set) else set()
        for row in iter_combat_units(view):
            if not _is_ground_loot(row):
                continue
            if _kite_identity(row) in baseline:
                continue
            pos = unit_xz(row)
            if pos is None:
                continue
            dist = math.hypot(pos[0] - anchor[0], pos[1] - anchor[1])
            if dist > KITE_KILL_LOOT_RADIUS + 1e-6:
                continue
            # 已经不在基线里。名字命中战利品表，或就是一件新地面物，都算。
            if self._row_hits_loot(row, names) or _kite_identity(row) not in baseline:
                return True
        return False

    def _delta(self, **extra):
        taken = 0.0
        if self._start_hp is not None and self._last_hp is not None:
            taken = max(0.0, float(self._start_hp) - float(self._last_hp))
        base = {
            "target": self._target_name,
            "pattern": self._pattern,
            "clicks": self._hits,
            "hits_landed": self._dur_drop,
            "dur_start": self._dur_start,
            "dur_now": self._dur_now,
            "dodges": self._dodges,
            "damage_taken": taken,
            "killed": False,
            "cycles": self._cycles,
        }
        base.update(extra)
        return base

    def _cached_close(self, unit, profile):
        """只用已有坐标判断还贴不贴脸，熔断时不再多读一次内存。"""
        pos = _as_xz(self._last_pos)
        target = _as_xz(_unit_pos(unit))
        if pos is None or target is None:
            return False
        gap = math.hypot(pos[0] - target[0], pos[1] - target[1])
        try:
            reach = float(profile.get("attack_range") or 2.2)
        except (TypeError, ValueError):
            reach = 2.2
        return gap <= max(3.0, reach + 0.6)

    def _quick_disengage(self):
        """熔断时人还贴着活怪，再拉开一次。已有精确 dodge 断言的路径不会走到这里。"""
        if self._disengage_attempted:
            return
        self._disengage_attempted = True
        if self.move_skill is None:
            return
        profile = self._active_profile
        unit = self._active_unit
        if not isinstance(profile, dict) or not isinstance(unit, dict):
            return
        try:
            dodge_dist = float(profile.get("dodge_dist") or 0.0)
        except (TypeError, ValueError):
            return
        if dodge_dist <= 0:
            return
        view = self._active_view if isinstance(self._active_view, dict) else {}
        located = self._locate(view)
        src = located if located is not None else unit
        if _is_dead_unit(src) or not self._cached_close(src, profile):
            return
        self._dodge(view, src, profile, "flee")

    def _fail(self, t0, code, reason, retryable, **extra):
        if code == "FLEE_ABORT":
            self._quick_disengage()
        return _res(False, code, reason, retryable, delta=self._delta(**extra), t0=t0)

    def _victory(self, t0):
        landed = self._dur_drop
        landed_txt = _fmt_num(landed) if landed is not None else "?"
        return _res(
            True, "OK",
            "走A击杀 %s（点击 %d / 命中 %s）" % (
                self._target_name, self._hits, landed_txt,
            ),
            False, delta=self._delta(killed=True), t0=t0,
        )
