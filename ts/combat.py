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
"""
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
