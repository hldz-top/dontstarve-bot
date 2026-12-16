#!/usr/bin/env python3
"""标准技能包。全部返回 SkillResult，依赖可注入，离线单测不碰 adb。

生产路径不在每刀之间截屏。未验证坐标拒绝盲点。
负理智食物（生绿蘑菇）拒绝下口。
战斗策略与执行已收口到独立模块 combat.py，这里只 re-export 保持旧 import 兼容。
"""
import inspect
import math
import os
import struct
import time
import zlib

import skill_base as SB
# 战斗的唯一事实来源：常量、门槛、脱战分级、CombatSkill 都在 combat.py。
# 这里 re-export 一层，`skill_pack.FightHostileSkill` / `skill_pack.ATTACK_BTN`
# 等旧写法 100% 继续可用。
from combat import (  # noqa: F401  向后兼容 re-export
    ATTACK_BTN,
    CombatSkill,
    FIGHT_ARMOR_PREFABS,
    FIGHT_CHECK_EVERY,
    FIGHT_FLEE_HP,
    FIGHT_MAX_HOSTILES,
    FIGHT_MAX_SWINGS,
    FIGHT_MELEE_DIST,
    FIGHT_RADIUS,
    FIGHT_SWING_SLEEP,
    FightHostileSkill,
    SAFE_DAY_DEG,
)
# 种田的唯一事实来源在 farming.py。这里 re-export，旧 import 和注册表都能用。
from farming import (  # noqa: F401  向后兼容 re-export
    ACTION_DEPLOY_PLANT,
    ACTION_TEND_PLANT,
    CROP_SPECS,
    FARM_PROTECTED_PREFABS,
    FERTILIZER_SPECS,
    HomeFarmMaintainSkill,
    HomeTransplantSkill,
    NO_WAREHOUSE_FERMENT_PREFABS,
    SandboxFarmForageSkill,
    is_farm_protected,
    should_protect_farm,
    warehouse_rejects,
)

CHOP_BTN = (1904, 660)
INTERACT_BTN = (1980, 845)
# 身体护甲槽（Starve.EquipType.Body）。实机 armorwood 穿戴后 bag_type=3, equip_slot=2。
BODY_EQUIP_SLOT = 2
# 能穿在身上的护甲。命中就按身体槽核验，不按手持核验。
BODY_ARMOR_PREFABS = (
    "armorwood", "armorgrass", "armormarble", "armorruins",
    "armorsnurtleshell", "armordragonfly",
)
AXE_NAMES = ("axe", "goldenaxe")
# 采矿工具。手持镐时右侧动作键（btn_chop 同位）变成采矿，砍树/挖矿共用这颗键。
PICKAXE_NAMES = ("pickaxe", "goldenpickaxe")
# 挖矿掉在地上的三类可捡物。gold_nugget 是另一种写法，delta 仍归到 goldnugget。
MINE_DROPS = ("goldnugget", "rocks", "flint")
SHOVEL_NAMES = ("shovel", "goldenshovel")
SHOVEL_PREFER = ("goldenshovel", "shovel")
# 火把低耐久红线 35%：换装约 6 秒，火焰每秒掉约 1.3%，35% 还留 ~26 秒安全余量。
TORCH_LOW = 35
TORCH_BAG_GAP = 30
# 守夜紧急：快捷栏火把高于这个值就 1-tap，别为了背包里的满耐久走 6 秒换装。
FAST_HOTBAR_MIN = 10
BLACKLIST_S = 60.0
# 全局禁区半径：敌怪 10 格、敌怪巢穴 10 格、高速追击怪 14 格。
# 探图/顺手捡料/采集/赶路统一绕开，绝不为了捡木踩蜘蛛网。
DANGER_AVOID_RADIUS = 10.0
FAST_DANGER_AVOID_RADIUS = 14.0
# 选树时看这个半径内有没有敌怪/敌怪巢穴。已对齐 10 格全局禁区。
WOOD_DANGER_RADIUS = 10.0
# 砍树途中痛觉红线：hp 掉到 60 以下、一次掉 10 点、或已经死了，立刻中断保命。
WOOD_HP_RED = 60.0
WOOD_HP_DROP = 10.0
# 黑夜营火续砍（anchor 模式）单独收紧到 4 点：穿木甲挨猎犬一口只掉 4 血，
# 白天那 10 点阈值要等挨两三口才停，砍一棵树就多挨好几口。白天非锚点不变。
WOOD_ANCHOR_HP_DROP = 4.0
# 树倒后圆木落地。真机热循环把等待从 0.9s 收到 0.6s，否则砍树产能停在 ~2.6 根/分钟。
# 这之前视野里只有松果，急着捡会先点松果，然后误判「树倒了但背包圆木没有增加」。
WOOD_LOG_FALL_S = 0.6
# 砍倒却一根原木都没进包时的固定文案（多半是松果/树桩抢走交互焦点）。
# 小脑靠这句话判「这棵树是白砍的，不是这片林子没树」，跨模块共用同一份。
WOOD_ZERO_LOG_REASON = "树倒了但背包圆木没有增加"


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


def _prefab(obj):
    if obj is None:
        return None
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return obj.get("prefab") or obj.get("name")
    return None


def _dur(obj):
    if not isinstance(obj, dict):
        return None
    for k in ("dur", "durability", "left", "useLeft", "uses"):
        if obj.get(k) is not None:
            try:
                return float(obj[k])
            except (TypeError, ValueError):
                return None
    return None


def _num_val(value):
    """安全转 float。None / bool / 非数字一律 None，别让日志里的空值炸掉砍树循环。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_val(value, default=None):
    """安全转 int。None / bool / 非数字一律 default，别让半份读数冒充真实数量。"""
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _hp_of(snap):
    """快照里的血量。hp 优先，没有再看 health。读不到就是 None。"""
    if not isinstance(snap, dict):
        return None
    hp = _num_val(snap.get("hp"))
    return hp if hp is not None else _num_val(snap.get("health"))


def _inv(snap):
    if not isinstance(snap, dict):
        return {}
    inv = snap.get("inventory")
    out = {}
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
    """身体槽条目（equip_slot=2）。真机在 snap["body_armor"]，也从 equipped_items 兜底。"""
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


def _wearing_body_armor(snap):
    """身上是否穿着身体槽护甲。真机在 snap["body_armor"]，旧快照从 equipped_items 兜底。

    只认有 prefab/name 的 body_armor（dict 或非空字符串），或 equipped_items 里
    equip_slot=2 且 prefab 是 armor* 的条目。穿甲时挨一口只掉 4 血，砍树掉血
    阈值要跟着降，别等 10 点才收斧。
    """
    body = _body_armor_of(snap)
    if not isinstance(body, dict):
        return False
    prefab = str(body.get("prefab") or body.get("name") or "").strip().lower()
    if not prefab:
        return False
    if prefab in BODY_ARMOR_PREFABS:
        return True
    return prefab.startswith("armor")


def _worn_items(snap):
    """手上 + 身体护甲槽 + 装备栏明细，同一件不重复计。"""
    out = []
    keys = set()
    if not isinstance(snap, dict):
        return out

    def add(obj, slot_hint=None):
        if isinstance(obj, str):
            obj = {"prefab": obj}
        if not isinstance(obj, dict):
            return
        pref = _prefab(obj)
        if not pref:
            return
        oid = obj.get("item_obj_id")
        if oid is not None:
            key = ("oid", oid)
        else:
            key = ("slot", pref, obj.get("equip_slot", slot_hint), obj.get("slot"))
        if key in keys:
            return
        keys.add(key)
        out.append(obj)

    add(snap.get("equipped"), 1)
    add(snap.get("body_armor"), BODY_EQUIP_SLOT)
    rows = snap.get("equipped_items")
    if isinstance(rows, list):
        for it in rows:
            add(it)
    return out


def _owns_count(snap, prefab):
    """背包 + 手上 + 身上。同一件不重复计。

    真机全量读已把装备栏并进 inventory。有明细或背包已有同名时不加装备栏，
    避免 {"inventory": {"axe": 1}, "equipped": "axe"} 算成 2。
    造完自动穿到身体槽的 armorwood 也要能算进来，否则制造核验会误报失败。
    """
    if not isinstance(snap, dict) or not prefab:
        return 0
    n = _inv(snap).get(prefab, 0)
    oids = set()
    items = snap.get("inventory_items")
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and it.get("item_obj_id") is not None:
                oids.add(it.get("item_obj_id"))
    extra = 0
    for obj in _worn_items(snap):
        if _prefab(obj) != prefab:
            continue
        oid = obj.get("item_obj_id")
        if oid is not None:
            if oid in oids:
                continue
            oids.add(oid)
        elif n + extra > 0:
            # 无 item_obj_id 时背包已有同名，不重复计
            continue
        extra += 1
    return n + extra


def _owns_any(snap, names):
    """背包、手上或装备栏里有任一名字就算随身拥有。"""
    if not isinstance(snap, dict):
        return False
    wanted = tuple(names or ())
    if not wanted:
        return False
    hand = _prefab(snap.get("equipped"))
    if hand in wanted:
        return True
    inv = _inv(snap)
    for name in wanted:
        if inv.get(name, 0) > 0 or _count(snap, name) > 0:
            return True
    for it in snap.get("equipped_items") or []:
        pf = it if isinstance(it, str) else _prefab(it)
        if pf in wanted:
            return True
    return False


def _warehouse_count(snap, prefab):
    if not isinstance(snap, dict):
        return None
    house = snap.get("warehouse")
    if not isinstance(house, dict) or prefab not in house:
        return None
    try:
        return int(house.get(prefab) or 0)
    except (TypeError, ValueError):
        return None


def _log_of(snap):
    if not isinstance(snap, dict):
        return None
    if "log" in snap and not isinstance(snap.get("log"), (dict, list)):
        try:
            return int(snap.get("log") or 0)
        except (TypeError, ValueError):
            pass
    inv = snap.get("inventory")
    if isinstance(inv, dict) and "log" in inv:
        try:
            return int(inv.get("log") or 0)
        except (TypeError, ValueError):
            return 0
    if isinstance(inv, dict):
        return 0
    return None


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


def _accepts_kwarg(fn, name):
    """看 walk_to 能不能吃这个关键字。旧 mock 只写给固定形参，不能硬塞。"""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True
    for key, param in params.items():
        if key == name or param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def _walk(move, cur, xyz, arrive=0.9, pos_fn=None, max_steps=None, abort_fn=None):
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
        kwargs = {"arrive_dist": arrive, "max_steps": max_steps}
        # 旧 mock 的 walk_to 没有 abort_fn 形参，只有调用方给了才尝试注入。
        if abort_fn is not None and _accepts_kwarg(move.walk_to, "abort_fn"):
            kwargs["abort_fn"] = abort_fn
        try:
            return move.walk_to(fn, target, **kwargs)
        except TypeError:
            if "abort_fn" not in kwargs:
                raise
            kwargs.pop("abort_fn")
            return move.walk_to(fn, target, **kwargs)
    if hasattr(move, "move_toward"):
        px = 0.0
        pz = 0.0
        if isinstance(cur, (list, tuple)) and cur:
            px = float(cur[0])
            pz = float(cur[2] if len(cur) > 2 else cur[-1])
        return move.move_toward((px, pz), (x, z))
    return None


def _arrived_false(w):
    return isinstance(w, dict) and w.get("arrived") is False


def _walk_too_far(w, limit):
    """明确没走到，且距离未知或仍远于 limit。mock 没给 arrived=False 不算。"""
    if not _arrived_false(w):
        return False
    dist = w.get("dist")
    if dist is None:
        return True
    try:
        return float(dist) > float(limit)
    except (TypeError, ValueError):
        return True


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


def _coord_registered(coords, key):
    """坐标表里是否注册了这个键（不看 verified）。缺键才允许回退旧键。"""
    if coords is None:
        return False
    if hasattr(coords, "has"):
        try:
            return bool(coords.has(key))
        except Exception:
            return False
    if isinstance(coords, dict):
        return key in coords
    return False


def _is_axe(obj):
    return _prefab(obj) in AXE_NAMES


def _axe_dur(snap):
    if not isinstance(snap, dict):
        return None
    if snap.get("axe_dur") is not None:
        try:
            return float(snap["axe_dur"])
        except (TypeError, ValueError):
            return None
    eq = snap.get("equipped")
    if _is_axe(eq):
        d = _dur(eq) if isinstance(eq, dict) else None
        if d is None and snap.get("equipped_dur") is not None:
            try:
                d = float(snap["equipped_dur"])
            except (TypeError, ValueError):
                d = None
        if d is not None:
            return d
    for it in snap.get("inventory_items") or []:
        if isinstance(it, dict) and it.get("prefab") in AXE_NAMES:
            d = _dur(it)
            if d is not None:
                return d
    return None


def _uid(unit):
    if not isinstance(unit, dict):
        return None
    if unit.get("unit_id") is not None:
        return unit["unit_id"]
    if unit.get("id") is not None:
        return unit["id"]
    return (unit.get("prefab"), unit.get("x"), unit.get("z"))


def _is_danger_unit(unit):
    """砍树要绕开的单位：移动怪或敌怪巢穴。静态巢穴不算怪，但一样不能站上面砍树。"""
    import domain_kb as D
    return bool(D.is_hostile_unit(unit) or D.is_hostile_nest_unit(unit))


def _is_fast_danger(unit):
    """高速追击怪：一秒钟能咬你三口，禁区半径要再放大 4 格。"""
    if not isinstance(unit, dict):
        return False
    import domain_kb as D
    stem = D.engine_prefab(unit.get("prefab") or unit.get("name"))
    return bool(stem) and stem in D.FAST_HOSTILE_PREFABS


def _zone_rows(snap):
    if not isinstance(snap, dict):
        return []
    rows = []
    for key in ("nearby", "hostiles", "hostile_nests"):
        raw = snap.get(key)
        if isinstance(raw, (list, tuple)):
            rows.extend(raw)
    return rows


def collect_danger_zones(snap, radius=DANGER_AVOID_RADIUS):
    """视线内所有敌怪/敌怪巢穴的禁走圆 [(x, z, r), ...]。纯几何，无副作用。

    只统计真给了 x/z 的单位：没有坐标就画不出圆，不猜位置。
    高速追击怪用更大的 FAST_DANGER_AVOID_RADIUS。
    """
    try:
        base = float(radius)
    except (TypeError, ValueError):
        base = DANGER_AVOID_RADIUS
    if base <= 0:
        base = DANGER_AVOID_RADIUS
    import domain_kb as D
    zones = []
    seen = set()
    for unit in _zone_rows(snap):
        if not isinstance(unit, dict):
            continue
        nest = D.is_hostile_nest_unit(unit)
        if not (nest or D.is_hostile_unit(unit)):
            continue
        xyz = _xyz(unit)
        if xyz is None:
            continue
        x = float(xyz[0])
        z = float(xyz[2])
        r = base if nest or not _is_fast_danger(unit) else FAST_DANGER_AVOID_RADIUS
        key = (round(x, 2), round(z, 2), round(r, 2))
        if key in seen:
            continue
        seen.add(key)
        zones.append((x, z, r))
    return zones


def point_in_danger(pt_xz, zones):
    """点 (x, z) 是否落在任一危险圆内（含边界）。"""
    if not zones:
        return False
    pt = _as_xz(pt_xz)
    if pt is None:
        return False
    px, pz = pt
    for zone in zones:
        try:
            zx, zz, r = float(zone[0]), float(zone[1]), float(zone[2])
        except (TypeError, ValueError, IndexError):
            continue
        if math.hypot(px - zx, pz - zz) <= r + 1e-9:
            return True
    return False


def safe_choppable_trees(snap, radius=WOOD_DANGER_RADIUS):
    """视野里能安全砍的活树：可砍树里刨掉敌怪/巢穴 radius 格禁区内的那批。

    纯读、无副作用，给皮层/小脑/感官共用同一套判定，避免「小脑说全是危险树、
    皮层却数到 5 棵」的原地乒乓。没有 x/z 的极简离线 mock 画不出圆，只要不进
    禁区就保留，绝不误杀旧快照里的无坐标树。
    """
    if not isinstance(snap, dict):
        return []
    rows = snap.get("choppable_trees")
    if not isinstance(rows, list):
        return []
    import domain_kb as D
    zones = collect_danger_zones(snap, radius=radius)
    out = []
    for unit in rows:
        if not isinstance(unit, dict):
            continue
        if not D.is_choppable_tree(unit):
            continue
        if zones:
            xyz = _xyz(unit)
            if xyz is not None:
                try:
                    pt = (float(xyz[0]), float(xyz[2]))
                except (TypeError, ValueError):
                    pt = None
                if pt is not None and point_in_danger(pt, zones):
                    continue
        out.append(unit)
    return out


def _unit_dist(unit, cur_xz=None):
    """节点距离。优先用感知给的 dist；没有就用当前位置算，再不行排到最后。"""
    if not isinstance(unit, dict):
        return 1e9
    try:
        return float(unit.get("dist"))
    except (TypeError, ValueError):
        pass
    xyz = _xyz(unit)
    if xyz is not None and cur_xz is not None:
        xz = _as_xz(xyz)
        if xz is not None:
            dist = _xz_dist(cur_xz, xz)
            if dist is not None:
                return dist
    return 1e9


def safe_mineable_rocks(snap, prefer_gold=True):
    """视野里能安全挖的矿石。纯读、无副作用，皮层/小脑/感官共用同一套判定。

    刨掉敌怪/敌怪巢穴 10 格禁区内的那批（宁可不挖也不站蜘蛛网上）。
    prefer_gold=True 时按 (0=金矿 / 1=普通矿, 距离) 排序：rock2 是金矿石，优先挖。
    """
    if not isinstance(snap, dict):
        return []
    import domain_kb as D
    cur = _as_xz(snap.get("position"))
    zones = collect_danger_zones(snap)
    out = []
    for unit in snap.get("nearby") or []:
        if not isinstance(unit, dict) or not D.is_mineable_rock(unit):
            continue
        if zones:
            xyz = _xyz(unit)
            if xyz is not None:
                xz = _as_xz(xyz)
                if xz is not None and point_in_danger(xz, zones):
                    continue
        out.append(unit)
    if prefer_gold:
        out.sort(key=lambda u: (
            0.0 if D.is_gold_rock(u) else 1.0, _unit_dist(u, cur),
        ))
    else:
        out.sort(key=lambda u: _unit_dist(u, cur))
    return out


def _seg_point_dist(ax, az, bx, bz, px, pz):
    """点到线段的最短距离。"""
    dx = bx - ax
    dz = bz - az
    span = dx * dx + dz * dz
    if span <= 1e-12:
        return math.hypot(px - ax, pz - az)
    t = ((px - ax) * dx + (pz - az) * dz) / span
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + dx * t), pz - (az + dz * t))


def segment_hits_danger(cur_xz, dst_xz, zones):
    """直线 cur -> dst 是否穿过危险圆。

    正在逃离时（起点已在圆内、终点离圆心严格更远）不算撞危险，
    否则「先反向狂奔脱战」会被自己的禁区判定拦死。
    """
    if not zones:
        return False
    dst = _as_xz(dst_xz)
    if dst is None:
        return False
    cur = _as_xz(cur_xz)
    bx, bz = dst
    for zone in zones:
        try:
            zx, zz, r = float(zone[0]), float(zone[1]), float(zone[2])
        except (TypeError, ValueError, IndexError):
            continue
        if cur is None:
            if math.hypot(bx - zx, bz - zz) <= r + 1e-9:
                return True
            continue
        ax, az = cur
        d_cur = math.hypot(ax - zx, az - zz)
        d_dst = math.hypot(bx - zx, bz - zz)
        if d_cur <= r + 1e-9 and d_dst > d_cur + 1e-9:
            continue
        if _seg_point_dist(ax, az, bx, bz, zx, zz) <= r + 1e-9:
            return True
    return False


_PRESENCE_KEYS = ("tree_present", "target_present", "choppable_trees", "nearby")
PROTECTED_PREFABS = {
    "axe", "goldenaxe", "torch", "twigs", "flint", "cutgrass",
    "green_cap_cooked", "taffy", "meatballs", "carrot",
    # 仓库升级料：蝴蝶翅膀是 Lv2→Lv3 的稀缺材料，清背包绝不能当杂物存走。
    "butterflywings",
    # 加速装备不是杂物，清背包不能存进仓库。
    "cane", "orangestaff", "yellowamulet",
    # 铲子挖树根白嫖原木，清背包不能当杂物存走。
    "shovel", "goldenshovel",
    # 自卫反杀的家当：长矛和护甲清背包时不能当杂物存走。
    "spear", "armorwood", "armorgrass",
}
JUNK_PREFABS = (
    "pinecone", "acorn", "seeds", "spoiled_food", "silk", "gems", "rocks",
    "pickaxe", "flute_pipe",
    # Run #12 卡死在 BAG_FULL：浆果/蘑菇/小肉/花瓣这类随手捡的占格最多，
    # 不列进杂物表清包就一格也清不出来。
    "berries", "red_cap", "blue_cap", "green_cap", "smallmeat", "meat",
    "monstermeat", "petals", "charcoal", "ash", "houndstooth", "spidergland",
    "stinger", "froglegs", "foliage", "manure", "poop", "nitre", "goldnugget",
)
# 半残火把会越背越多，但绝不进仓库：仓库格留给原木/关键物资。
# 超出上限的多余火把由 DropSurplusSkill 在家园整备时丢在地上（不占仓库格，
# 还顺带腾背包格装原木）。这里的空表是历史接口：_bag_surplus_keep 只留草甲规则。
SURPLUS_KEEP_MAX = {}
# 家园丢多余的装备上限（同类留最高耐久的 N 根，其余丢地上）。
DROP_SURPLUS_KEEP_MAX = {"torch": 2}
CRAFT_CATEGORY = {
    "axe": ("craft_tab_fire", "craft_cat_tools", "craft_slot_axe"),
    "torch": ("craft_tab_fire", "craft_cat_light", "craft_slot_torch"),
    "shovel": ("craft_tab_fire", "craft_cat_tools", "craft_slot_shovel"),
    # 火页→工具第2行是鹤嘴锄（树枝2+燧石2），2026-12-10 实机点验。
    "pickaxe": ("craft_tab_fire", "craft_cat_tools", "craft_slot_pickaxe"),
    # 装备页→战斗第1行是长矛，→护甲第1行是木甲。2026-12-09 实机点验。
    "spear": ("craft_tab_gear", "craft_cat_war", "craft_slot_spear"),
    "armorwood": ("craft_tab_gear", "craft_cat_armor", "craft_slot_armorwood"),
    # 科技页→科技第1行是科学机器（金块1+木头4+石头4），2026-12-10 实机点验。
    "researchlab": ("craft_tab_science", "craft_cat_science", "craft_slot_researchlab"),
    # 科技页→精炼第2行是木板（1 木板 = 4 原木，10 块/叠 = 40 原木/格），
    # 2026-12-11 实机点验：详情 842/4 并实造 2 块。仓库 2 倍空间压缩靠它。
    "boards": ("craft_tab_science", "craft_cat_refine", "craft_slot_boards"),
    # 火页→照明第1行「营火」（草3+原木2），2026-12-11 实机点验。
    # 夜里在安全树林原地生火，把守夜死等换成圈内原木产能。
    "campfire": ("craft_tab_fire", "craft_cat_light", "craft_slot_campfire"),
    # 火页→建筑第1行「木箱」（木板3），2026-12-11 实机点验。
    "treasurechest": ("craft_tab_fire", "craft_cat_town", "craft_slot_treasurechest"),
}
# 沙盒右列没有家园顶格绿植花，火页上移到第 1 格，装备页也跟着上移。
# 左栏分类和格子与家园相同。
CRAFT_CATEGORY_SANDBOX = {
    "axe": ("craft_tab_fire_sandbox", "craft_cat_tools", "craft_slot_axe"),
    "torch": ("craft_tab_fire_sandbox", "craft_cat_light", "craft_slot_torch"),
    "shovel": ("craft_tab_fire_sandbox", "craft_cat_tools", "craft_slot_shovel"),
    "pickaxe": ("craft_tab_fire_sandbox", "craft_cat_tools", "craft_slot_pickaxe"),
    "spear": ("craft_tab_gear_sandbox", "craft_cat_war", "craft_slot_spear"),
    "armorwood": ("craft_tab_gear_sandbox", "craft_cat_armor", "craft_slot_armorwood"),
    # 沙盒右列没有家园顶格绿植花，火页上移到第 1 格；左栏分类与家园相同。
    # 夜里原地生营火走这条沙盒火页路径（2026-12-11 坐标已实机点验）。
    "campfire": ("craft_tab_fire_sandbox", "craft_cat_light", "craft_slot_campfire"),
    # 科学机器只在家园造（PlaceBuildingSkill 默认 scene_kind=home）。
    # 沙盒右列只有 3 格、科技页位置未实机标定，不给沙盒路径。
    # 木箱只在家园造，同样不进沙盒表。
}


def _craft_path(prefab, scene_kind=None):
    """家园用 craft_tab_fire；沙盒火页键改成 craft_tab_fire_sandbox。"""
    table = CRAFT_CATEGORY_SANDBOX if scene_kind == "sandbox" else CRAFT_CATEGORY
    return table.get(prefab)


def _invoke_craft_fn(fn, prefab, snap=None):
    """优先把现场 snap 传进去。旧单测 mock 只收一个参数，TypeError 再退回。"""
    try:
        return fn(prefab, snap=snap)
    except TypeError:
        return fn(prefab)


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


def _fast_has_presence(fast):
    return isinstance(fast, dict) and any(k in fast for k in _PRESENCE_KEYS)


def _tree_up(fast, target):
    if not isinstance(fast, dict):
        return True
    if "tree_present" in fast:
        return bool(fast["tree_present"])
    if "target_present" in fast:
        return bool(fast["target_present"])
    uid = _uid(target)
    if "choppable_trees" in fast:
        return any(_uid(t) == uid for t in (fast.get("choppable_trees") or []) if isinstance(t, dict))
    if isinstance(fast.get("nearby"), list):
        return any(_uid(t) == uid for t in fast["nearby"] if isinstance(t, dict))
    return True


def _target_still_up(snap, target):
    """True 还活着，False 已倒或不在，None 这份快照没法判断。"""
    if not isinstance(snap, dict):
        return None
    trees = snap.get("choppable_trees") if isinstance(snap.get("choppable_trees"), list) else None
    nearby = snap.get("nearby") if isinstance(snap.get("nearby"), list) else None
    if trees is None and nearby is None:
        return None
    import domain_kb as D
    uid = _uid(target)
    if trees is not None:
        for u in trees:
            if isinstance(u, dict) and _uid(u) == uid and D.is_choppable_tree(u):
                return True
    if nearby is not None:
        for u in nearby:
            if isinstance(u, dict) and _uid(u) == uid:
                return bool(D.is_choppable_tree(u))
    if trees is not None or nearby is not None:
        return False
    return None


def _delta_of(result):
    """技能返回的 delta。SkillResult 和旧 dict mock 都认。"""
    raw = result.get("delta") if isinstance(result, dict) else getattr(result, "delta", None)
    return dict(raw) if isinstance(raw, dict) else {}


def _ok_of(result):
    if isinstance(result, dict):
        return bool(result.get("ok"))
    return bool(getattr(result, "ok", False))


def _equip_delta(got, prefab, via):
    """换装成功的 delta。带上新装备对象和耐久，调用方不用再扫一次全量堆。"""
    out = {"equipped": prefab, "via": via}
    if isinstance(got, dict):
        out["equipped_obj"] = got
    out["dur"] = _dur(got)
    return out


def _has_body_fields(src):
    """这份快照能不能核验身体护甲槽。有 body_armor 键或装备栏明细才算。"""
    return isinstance(src, dict) and (
        "body_armor" in src or isinstance(src.get("equipped_items"), list)
    )


def _is_junk(prefab):
    p = str(prefab or "")
    if not p or p in PROTECTED_PREFABS:
        return False
    if p in JUNK_PREFABS or p.endswith("gem"):
        return True
    return False


def _surplus_keep_map(surplus_keep):
    """规范化 surplus_keep：{prefab: 保留格数}。非法条目丢弃，负数当 0。"""
    out = {}
    if not isinstance(surplus_keep, dict):
        return out
    for pref, keep in surplus_keep.items():
        p = str(pref or "")
        if not p:
            continue
        try:
            n = int(keep)
        except (TypeError, ValueError):
            continue
        out[p] = max(0, n)
    return out


def _main_bag_items(snap, prefab):
    """主背包里的同名明细：bag_type None/1/2/4、有 slot、num>0。

    快捷栏（bag_type 3）和装备槽不在清包范围，不能拿去点存仓格。
    """
    out = []
    if not isinstance(snap, dict) or not prefab:
        return out
    for it in snap.get("inventory_items") or []:
        if not isinstance(it, dict) or it.get("prefab") != prefab:
            continue
        if it.get("bag_type") not in (None, 1, 2, 4):
            continue
        if it.get("slot") is None:
            continue
        try:
            num = int(it.get("num") or it.get("count") or 0)
        except (TypeError, ValueError):
            continue
        if num <= 0:
            continue
        out.append(it)
    return out


def _main_bag_slot_count(snap, prefab):
    """主背包占格数。没有明细时退回背包读数（离线 mock 常只给 inventory）。"""
    rows = _main_bag_items(snap, prefab)
    if rows:
        return len(rows)
    try:
        return int(_count(snap, prefab) or 0)
    except (TypeError, ValueError):
        return 0


def _drop_bag_items(snap, prefab):
    """判「该丢哪几根」用的主背包明细：只认 bag_type 1 或没有 bag_type 的格子。

    _main_bag_items 还放行 2/4（真机字典里没有 2），但丢地上只针对背包面板
    那 20 格；快捷栏/额外包不在这里点名，免得把手上举着的火把点丢。
    """
    out = []
    for it in _main_bag_items(snap, prefab):
        if it.get("bag_type") not in (None, 1):
            continue
        out.append(it)
    return out


def _drop_without(snap, victim):
    """本地扣掉一根：明细去掉该行，汇总读数也减 1。

    只给没注入重读的离线路径兜底（真机每次丢完都重读背包）。不这么做，
    下一次循环还会拿同一行旧格子坐标去点，可能把保留下来的高耐久火把丢掉。
    """
    out = dict(snap) if isinstance(snap, dict) else {}
    items = snap.get("inventory_items") if isinstance(snap, dict) else None
    if isinstance(items, list):
        out["inventory_items"] = [it for it in items if it is not victim]
    prefab = _prefab(victim) or ""
    inv = snap.get("inventory") if isinstance(snap, dict) else None
    if prefab and isinstance(inv, dict) and prefab in inv:
        new_inv = dict(inv)
        try:
            new_inv[prefab] = max(0, int(inv.get(prefab) or 0) - 1)
        except (TypeError, ValueError):
            new_inv[prefab] = 0
        out["inventory"] = new_inv
    return out


def _bag_surplus_keep(snap):
    """清包时该精简的多余装备。只算超出上限的部分，上限内的原样带走。

    火把已从这张表移出：多余半残火把绝不进仓库，由家园的 drop_surplus
    丢在地上。这里只剩「有木甲时草甲是纯占格」这一条。
    """
    out = {}
    # 已经有木甲时，草甲就是纯占格；没有木甲还要留着保命。
    if _owns_count(snap, "armorwood") > 0 and _main_bag_slot_count(snap, "armorgrass") > 0:
        out["armorgrass"] = 0
    return out


class EquipSkill:
    name = "equip"

    def __init__(self, tap_fn=None, read_fast_fn=None, read_full_fn=None,
                 step_x=134, step_y=131, origin_x=1591, origin_y=216, cols=5,
                 coords=None, bag_xy=None, menu_xy=None, close_xy=None,
                 grab_fn=None, settle_s=0.0, hotbar_settle_s=0.0,
                 has_close_x_fn=None, read_inv_fn=None):
        # 格子原点/步长：2026-12 真机量槽内亮块中心。
        # 列中心 1591/1725/1860/1994/2128（步长 134），行中心 216/346/478/609（步长 131）。
        # 旧值 145×135 会点偏一格。不是 124。
        # 快捷栏是另一套坐标（hotbar_slot_N），未 verified 不许点，回退背包。
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        # 轻量背包读（~0.55s）。真机 read_fast 不扫背包，核验装备不必每次全量 3.6s。
        self.read_inv_fn = read_inv_fn
        self.step_x = step_x
        self.step_y = step_y
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.cols = cols or 5
        self.coords = coords
        self.bag_xy = bag_xy
        self.menu_xy = menu_xy
        self.close_xy = close_xy
        self.grab_fn = grab_fn
        self.settle_s = settle_s
        self.hotbar_settle_s = hotbar_settle_s
        # 默认 None：离线单测照旧点关闭。真机传入后，没有红叉绝不点。
        self.has_close_x_fn = has_close_x_fn

    def execute(self, prefab, snap=None, **kwargs):
        t0 = time.time()
        prefab = prefab or kwargs.get("prefab")
        snap = snap if snap is not None else self._full()
        snap = snap or {}
        if not prefab:
            return _res(False, "NO_TOOL", "没有指定装备", False, t0=t0)
        if prefab in BODY_ARMOR_PREFABS:
            # 已经穿在身体槽上就是成功，不再点背包（点一下会脱掉）。
            worn = _body_armor_of(snap)
            if _prefab(worn) == prefab:
                return _res(True, "OK", "已穿戴 %s" % prefab, False,
                            delta=_equip_delta(worn, prefab, "body"), t0=t0)
        if not self._owns(snap, prefab):
            return _res(False, "NO_TOOL", "背包没有 %s" % prefab, True, t0=t0)
        force_swap = bool(kwargs.get("force_swap"))
        prefer_fast = bool(kwargs.get("prefer_fast_hotbar"))
        eq = snap.get("equipped")
        # 手上已经是火把时，残血或守夜强制换装不能早退，要去背包拿最高耐久。
        swap_fresh_torch = self._swap_fresh_torch(prefab, eq, snap, force_swap)
        if _prefab(eq) == prefab and not swap_fresh_torch:
            return _res(True, "OK", "已装备 %s" % prefab, False,
                        delta=_equip_delta(eq, prefab, "hand"), t0=t0)
        if not swap_fresh_torch:
            hot = self._try_hotbar(prefab, snap, t0, prefer_fast_hotbar=prefer_fast)
            if hot is not None:
                return hot
        # 火把永远按耐久挑：进夜守夜时手里常是斧头、hotbar_items 又读不到，
        # 旧逻辑会按格子顺序抓到 6% 残把，点完才发现举不起来。
        refresh = swap_fresh_torch or (prefab == "torch")
        slot = self._slot_index(snap, prefab, best_dur=refresh)
        if slot is None:
            return _res(
                False, "EQUIP_UNVERIFIED",
                "知道有 %s 但没有格子坐标，拒绝盲点" % prefab,
                False, t0=t0,
            )
        xy = self._cell_xy(slot)
        bag_xy = self._named_xy("bag", self.bag_xy, "btn_bag")
        close_xy = self._named_xy("close", self.close_xy, "panel_close")
        opened = False
        if bag_xy:
            _tap(self.tap_fn, bag_xy)
            opened = True
            self._pause()
        _tap(self.tap_fn, xy)
        self._pause()
        menu = self._menu_point()
        if menu is None:
            self._tap_close(opened, close_xy)
            return _res(
                False, "EQUIP_UNVERIFIED",
                "点了格子但没有『装备』按钮坐标，拒绝盲点",
                False, t0=t0,
            )
        _tap(self.tap_fn, menu)
        self._pause()
        self._tap_close(opened, close_xy)
        fast = self._fast() or {}
        if prefab in BODY_ARMOR_PREFABS:
            return self._verify_body(prefab, fast, t0)
        # 真机 read_fast 不扫背包，equipped 固定 None。先问轻量背包读（~0.55s），
        # 读不到或没注入再回退全量读（~3.6s）。快读根本没给 equipped 键、
        # 又没有可回退的读时，仍报 EQUIP_UNVERIFIED。
        if fast.get("equipped") is None:
            if self.read_inv_fn is not None:
                inv = self._inv() or {}
                if isinstance(inv, dict) and inv.get("equipped") is not None:
                    fast = inv
            if fast.get("equipped") is None and self.read_full_fn:
                full = self._full() or {}
                if (
                    isinstance(full, dict)
                    and "equipped" in full
                    and full.get("equipped") is not None
                ):
                    fast = full
        # 二次核验只看内存。内存没给 equipped 字段就不能假装成功。
        if "equipped" not in fast:
            return _res(
                False, "EQUIP_UNVERIFIED",
                "内存尚不支持 equipped，点过背包但未核验",
                False, t0=t0,
            )
        got = fast.get("equipped", None)
        if _prefab(got) == prefab:
            return _res(True, "OK", "已核验装备 %s" % prefab, False,
                        delta=_equip_delta(got, prefab, "bag"), t0=t0)
        return _res(
            False, "EQUIP_UNVERIFIED",
            "点了背包但内存 equipped=%s，未核验为 %s" % (got, prefab),
            False, t0=t0,
        )

    def _swap_fresh_torch(self, prefab, eq, snap, force_swap):
        """手上已是同名火把时，是否还要换背包里更高耐久的那根。"""
        if prefab != "torch" or _prefab(eq) != "torch":
            return False
        if force_swap:
            return True
        hand_dur = _dur(eq)
        if hand_dur is None or hand_dur > TORCH_LOW:
            return False
        best_bag = self._best_bag_dur(snap, "torch")
        return best_bag is not None and best_bag > hand_dur

    def _best_bag_dur(self, snap, prefab):
        best = None
        items = snap.get("inventory_items") if isinstance(snap, dict) else None
        if not isinstance(items, list):
            return None
        for it in items:
            if not isinstance(it, dict) or it.get("prefab") != prefab:
                continue
            dur = _dur(it)
            if dur is None:
                continue
            if best is None or dur > best:
                best = dur
        return best

    def _try_hotbar(self, prefab, snap, t0, prefer_fast_hotbar=False):
        """快捷栏 1 下。不该走这条、或点完没换上，返回 None，调用方改走背包。"""
        items = snap.get("hotbar_items") if isinstance(snap, dict) else None
        if not isinstance(items, list):
            return None
        best = self._pick_hotbar(items, prefab)
        if best is None:
            return None
        if prefab == "torch" and self._torch_needs_fresh(
            snap, best, prefer_fast_hotbar=prefer_fast_hotbar,
        ):
            return None
        try:
            slot = int(best.get("slot"))
        except (TypeError, ValueError):
            return None
        xy = self._hotbar_xy(slot)
        if xy is None:
            return None
        _tap(self.tap_fn, xy)
        self._pause_hotbar()
        fast = self._fast() or {}
        if not fast and self.read_full_fn:
            fast = self._full() or {}
        if "equipped" not in fast or _prefab(fast.get("equipped")) != prefab:
            return None
        return _res(True, "OK", "快捷栏已核验装备 %s" % prefab, False,
                    delta=_equip_delta(fast.get("equipped"), prefab, "hotbar"), t0=t0)

    def _pick_hotbar(self, items, prefab):
        cands = []
        for it in items:
            if not isinstance(it, dict) or it.get("prefab") != prefab:
                continue
            if it.get("kind") in ("hand", "head", "body"):
                continue
            cands.append(it)
        if not cands:
            return None

        def slot_of(it):
            try:
                return int(it.get("slot"))
            except (TypeError, ValueError):
                return 99

        if prefab != "torch":
            return sorted(cands, key=slot_of)[0]
        best = None
        best_d = None
        for it in cands:
            d = _dur(it)
            if d is None or d <= 0:
                continue
            if best is None or d > best_d or (d == best_d and slot_of(it) < slot_of(best)):
                best = it
                best_d = d
        return best

    def _torch_needs_fresh(self, snap, hot=None, prefer_fast_hotbar=False):
        """快捷栏火把太残、背包另有一把高出 ≥30，才放弃 1-tap 去背包。

        默认阈值 TORCH_LOW(35)，快捷栏残血、背包另有高出 ≥30 的才走背包慢换装。
        守夜传入 prefer_fast_hotbar 时，耐久 > 10 就直接秒举，≤10 才慢速换装。
        """
        if hot is None:
            hot = self._pick_hotbar(snap.get("hotbar_items") or [], "torch") if isinstance(snap, dict) else None
        if not isinstance(hot, dict):
            return False
        hot_d = _dur(hot)
        limit = FAST_HOTBAR_MIN if prefer_fast_hotbar else TORCH_LOW
        if hot_d is None or hot_d > limit:
            return False
        hot_id = hot.get("item_obj_id")
        best = None
        for it in (snap.get("inventory_items") or []) if isinstance(snap, dict) else []:
            if not isinstance(it, dict) or it.get("prefab") != "torch":
                continue
            if hot_id is not None and it.get("item_obj_id") == hot_id:
                continue
            d = _dur(it)
            if d is None:
                continue
            if best is None or d > best:
                best = d
        if best is None:
            return False
        return (best - hot_d) >= TORCH_BAG_GAP and hot_d <= limit

    def _hotbar_xy(self, slot):
        ok, xy = _verified_xy(self.coords, "hotbar_slot_%d" % int(slot))
        return xy if ok else None

    def _pause_hotbar(self):
        if self.hotbar_settle_s:
            time.sleep(self.hotbar_settle_s)

    def _cell_xy(self, slot):
        col = int(slot) % self.cols
        row = int(slot) // self.cols
        return (int(self.origin_x + col * self.step_x), int(self.origin_y + row * self.step_y))

    def _named_xy(self, kind, explicit, coord_key):
        if explicit:
            if isinstance(explicit, (tuple, list)) and len(explicit) >= 2:
                return (int(explicit[0]), int(explicit[1]))
            return explicit
        ok, xy = _verified_xy(self.coords, coord_key)
        if ok:
            return xy
        return None

    def _menu_point(self):
        """物品弹出菜单第 1 颗黄按钮「装备」的落点。

        优先级（Run #8 实机根因）：
        1. 显式传入的 menu_xy；
        2. 真机注入了 grab_fn：先抓一帧动态定位当前菜单的「装备」按钮。
           slot=0 长矛的按钮在 (2004, 261)，静态 bag_menu_equip=(2005, 61) 会点空，
           换了半天矛还是举着斧头，血量却已经掉到熔断线。
        3. 只有没注入 grab_fn 或动态定位失败，才回退坐标表里的 bag_menu_equip。
        """
        if self.menu_xy:
            if isinstance(self.menu_xy, (tuple, list)) and len(self.menu_xy) >= 2:
                return (int(self.menu_xy[0]), int(self.menu_xy[1]))
            return self.menu_xy
        if self.grab_fn:
            try:
                import nightwatch as NW
                img = self.grab_fn()
                found = NW._menu_button(img, index=0, roi=(1850, 20, 2300, 700))
                if isinstance(found, (tuple, list)) and len(found) >= 2:
                    return (int(found[0]), int(found[1]))
            except Exception:
                pass
        ok, xy = _verified_xy(self.coords, "bag_menu_equip")
        if ok:
            return xy
        return None

    def _pause(self):
        if self.settle_s:
            time.sleep(self.settle_s)

    def _tap_close(self, opened, close_xy):
        """点过背包才关。没有红叉说明装备后面板已经自己关了，再点会打开大地图。"""
        if not opened or not close_xy:
            return False
        fn = self.has_close_x_fn
        if callable(fn):
            try:
                visible = bool(fn())
            except Exception:
                visible = False
            if not visible:
                return False
        _tap(self.tap_fn, close_xy)
        self._pause()
        return True

    def _verify_body(self, prefab, fast, t0):
        """穿戴核验只看身体槽（equip_slot=2）。

        真机 read_fast 不扫背包，Perception._pass_bag 会把 body_armor 写成 None
        （键在、值是空）。所以「键存在」不等于「内存支持身体槽」：读到空值时必须
        依次追问轻量背包读和全量读，任何一份读到目标护甲都算穿上。三份都没有目标
        护甲时再区分「身体槽里是别的」和「内存根本不支持」，都报 EQUIP_UNVERIFIED。
        """
        sources = [fast]
        if _body_armor_of(fast) is None:
            sources.append(self._inv() or {})
            if self.read_full_fn:
                sources.append(self._full() or {})
        saw_fields = False
        other = None
        for src in sources:
            if not isinstance(src, dict):
                continue
            if _has_body_fields(src):
                saw_fields = True
            worn = _body_armor_of(src)
            if worn is None:
                continue
            if other is None:
                other = worn
            if _prefab(worn) == prefab:
                return _res(True, "OK", "已核验穿戴 %s" % prefab, False,
                            delta=_equip_delta(worn, prefab, "body"), t0=t0)
        if not saw_fields:
            return _res(
                False, "EQUIP_UNVERIFIED",
                "内存尚不支持 body_armor，点过背包但未核验 %s" % prefab,
                False, t0=t0,
            )
        return _res(
            False, "EQUIP_UNVERIFIED",
            "点了背包但身体槽是 %s，未核验为 %s" % (_prefab(other), prefab),
            False, t0=t0,
        )

    def _owns(self, snap, prefab):
        if _inv(snap).get(prefab, 0) > 0:
            return True
        if _prefab(snap.get("equipped")) == prefab:
            return True
        # 穿在身上的护甲也算随身拥有（真机快读不扫背包时尤其重要）。
        return any(_prefab(obj) == prefab for obj in _worn_items(snap))

    def _slot_index(self, snap, prefab, best_dur=False):
        items = snap.get("inventory_items")
        if not isinstance(items, list):
            # 只有计数、没有格子：不能猜第一格。
            return None
        chosen = None
        chosen_d = None
        for i, it in enumerate(items):
            if not isinstance(it, dict) or it.get("prefab") != prefab:
                continue
            slot = i
            if it.get("slot") is not None:
                try:
                    slot = int(it["slot"])
                except (TypeError, ValueError):
                    slot = i
            elif it.get("index") is not None:
                try:
                    slot = int(it["index"])
                except (TypeError, ValueError):
                    slot = i
            if not best_dur:
                return slot
            d = _dur(it)
            if chosen is None or (d is not None and (chosen_d is None or d > chosen_d)):
                chosen = slot
                chosen_d = d
        return chosen

    def _inv(self):
        if not self.read_inv_fn:
            return None
        try:
            return self.read_inv_fn()
        except Exception:
            return None

    def _full(self):
        if not self.read_full_fn:
            return None
        try:
            return self.read_full_fn()
        except Exception:
            return None

    def _fast(self):
        if not self.read_fast_fn:
            return None
        try:
            return self.read_fast_fn()
        except Exception:
            return None


class DropSurplusSkill:
    """家园整备时把多余半残火把丢在地上。

    丢地上不占仓库格（仓库格留给原木/关键物资），还顺手腾出背包格装原木。
    所以哪怕仓库只剩 ≤6 格也照丢，这条不受「满仓只存原木」的保护线约束。
    只在家园执行：沙盒里点了「丢弃」就是把装备扔在野外，直接 WRONG_SCENE。
    """

    name = "drop_surplus"

    def __init__(self, tap_fn=None, read_full_fn=None, read_inv_fn=None,
                 coords=None, grab_fn=None, settle_s=0.0, has_close_x_fn=None,
                 keep_max=None, step_x=134, step_y=131, origin_x=1591,
                 origin_y=216, cols=5):
        # 格子原点/步长与 EquipSkill/WarehouseSkill 同一套：2026-12 真机槽内亮块中心。
        self.tap_fn = tap_fn
        self.read_full_fn = read_full_fn
        # 轻量背包读（~0.55s）。每丢一次都要重读，别拿旧的格子坐标连点。
        self.read_inv_fn = read_inv_fn
        self.coords = coords
        self.grab_fn = grab_fn
        self.settle_s = settle_s
        # 默认 None：离线单测照旧点关闭。真机传入后，没有红叉绝不点。
        self.has_close_x_fn = has_close_x_fn
        self.keep_max = _surplus_keep_map(
            DROP_SURPLUS_KEEP_MAX if keep_max is None else keep_max)
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.step_x = step_x
        self.step_y = step_y
        self.cols = cols or 5

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        snap = snap if snap is not None else self._initial()
        snap = snap or {}
        if snap.get("scene_kind") != "home":
            return _res(
                False, "WRONG_SCENE", "多余火把只在家园丢，非家园不丢装备", False, t0=t0,
            )
        # 只丢「超出上限」的那些：按耐久从高到低留前 limit 根，其余是目标。
        plans = []
        for prefab, limit in self.keep_max.items():
            rows = self._candidates(snap, prefab)
            if len(rows) > limit:
                plans.append((prefab, limit))
        if not plans:
            return _res(
                True, "NO_TARGET", "随身没有超出上限的装备，不用丢", False, t0=t0,
            )
        ok_bag, bag_xy = _verified_xy(self.coords, "btn_bag")
        ok_close, close_xy = _verified_xy(self.coords, "panel_close")
        if not ok_bag or not ok_close:
            return _res(
                False, "UNVERIFIED_COORDS",
                "btn_bag / panel_close 未验证，拒绝盲点", False, t0=t0,
            )
        _tap(self.tap_fn, bag_xy)
        self._pause()
        dropped = {}
        failed = None
        cur = snap
        for prefab, limit in plans:
            dropped.setdefault(prefab, 0)
            # 最多 min(12, 超额 + 2) 次，防止读数不动时死循环。
            loops = min(12, (len(self._candidates(cur, prefab)) - limit) + 2)
            for _i in range(max(1, loops)):
                rows = self._candidates(cur, prefab)
                if len(rows) <= limit:
                    break
                before_n = len(rows)
                victim = rows[-1]        # 排好序了，最后一行就是最残的
                xy = self._slot_xy(victim.get("slot"))
                if xy is None:
                    failed = _res(
                        False, "DROP_UNVERIFIED",
                        "%s 的格子号不可用，拒绝盲点，已安全关包" % prefab,
                        False, t0=t0, delta={"dropped": dropped},
                    )
                    break
                _tap(self.tap_fn, xy)
                self._pause()
                menu = self._drop_point()
                if menu is None:
                    failed = _res(
                        False, "DROP_UNVERIFIED",
                        "点了格子但拿不到『丢弃』按钮落点，拒绝盲点，已安全关包",
                        False, t0=t0, delta={"dropped": dropped},
                    )
                    break
                _tap(self.tap_fn, menu)
                self._pause()
                fresh = self._reread()
                if fresh:
                    cur = fresh
                    got = max(0, before_n - self._left(cur, prefab))
                    if got <= 0:
                        # 读数没掉：面板或坐标没生效，再拿旧格子点就可能丢错东西。
                        break
                    dropped[prefab] = dropped.get(prefab, 0) + got
                else:
                    # 没有重读注入：按本地扣一根继续，别对同一格重复点。
                    cur = _drop_without(cur, victim)
                    dropped[prefab] = dropped.get(prefab, 0) + 1
            if failed is not None:
                break
        self._tap_close(True, close_xy)
        if failed is not None:
            return failed
        total = sum(dropped.values())
        if total <= 0:
            return _res(
                True, "NO_TARGET", "没有真的丢出东西", False,
                delta={"dropped": dropped}, t0=t0,
            )
        return _res(
            True, "OK",
            "地上丢了 " + ", ".join("%s×%s" % (k, v) for k, v in dropped.items()),
            False, delta={"dropped": dropped}, t0=t0,
        )

    def _candidates(self, snap, prefab):
        """主背包里该 prefab 的格子明细，按耐久从高到低（同耐久按 slot 靠前）。"""

        def slot_of(it):
            try:
                return int(it.get("slot"))
            except (TypeError, ValueError):
                return 99

        rows = _drop_bag_items(snap, prefab)
        rows.sort(key=lambda it: (-(self._dur_of(it)), slot_of(it)))
        return rows

    @staticmethod
    def _dur_of(it):
        d = _dur(it)
        return -1.0 if d is None else float(d)

    def _left(self, snap, prefab):
        """最新读数里的剩余数。有格子明细按明细数，否则退回汇总读数。"""
        rows = _drop_bag_items(snap, prefab)
        if rows:
            return len(rows)
        try:
            return int(_main_bag_slot_count(snap, prefab) or 0)
        except (TypeError, ValueError):
            return 0

    def _slot_xy(self, slot):
        if slot is None:
            return None
        try:
            n = int(slot)
        except (TypeError, ValueError):
            return None
        if n < 0:
            return None
        col = n % self.cols
        row = n // self.cols
        return (int(self.origin_x + col * self.step_x),
                int(self.origin_y + row * self.step_y))

    def _drop_point(self):
        """物品菜单第 3 颗黄按钮「丢弃」。

        0=装备、1=加入/移出快捷栏、2=丢弃；灰色的「拆分」不是黄色，不计入分组。
        先抓一帧动态定位（坐标随菜单项数量漂），失败才回退已实机验证的
        bag_menu_drop。两条都拿不到就返回 None，调用方安全关包，绝不盲点。
        """
        if self.grab_fn:
            try:
                import nightwatch as NW
                img = self.grab_fn()
                found = NW._menu_button(img, index=2, roi=(1850, 20, 2300, 700))
                if isinstance(found, (tuple, list)) and len(found) >= 2:
                    return (int(found[0]), int(found[1]))
            except Exception:
                pass
        ok, xy = _verified_xy(self.coords, "bag_menu_drop")
        return xy if ok else None

    def _initial(self):
        """没传快照时的首读：全量优先，要拿到 scene_kind 才能判家园。"""
        for fn in (self.read_full_fn, self.read_inv_fn):
            if fn is None:
                continue
            try:
                snap = fn()
            except Exception:
                snap = None
            if isinstance(snap, dict) and snap:
                return snap
        return {}

    def _reread(self):
        """丢完一次后的重读：先轻量背包读（~0.55s），没有再退回全量。"""
        for fn in (self.read_inv_fn, self.read_full_fn):
            if fn is None:
                continue
            try:
                snap = fn()
            except Exception:
                snap = None
            if isinstance(snap, dict) and snap:
                return snap
        return None

    def _pause(self):
        if self.settle_s:
            time.sleep(self.settle_s)

    def _tap_close(self, opened, close_xy):
        """点过背包才关。没有红叉说明面板已经自己关了，再点会打开大地图。"""
        if not opened or not close_xy:
            return False
        fn = self.has_close_x_fn
        if callable(fn):
            try:
                visible = bool(fn())
            except Exception:
                visible = False
            if not visible:
                return False
        _tap(self.tap_fn, close_xy)
        self._pause()
        return True


def _as_xz(pos):
    """(x, z) 或 [x, y, z] 都收成平面坐标。读不到就 None。"""
    if isinstance(pos, (list, tuple)) and len(pos) >= 2:
        try:
            x = float(pos[0])
            z = float(pos[2] if len(pos) > 2 else pos[1])
        except (TypeError, ValueError):
            return None
        return x, z
    return None


def _dest_key(dest):
    xz = _as_xz(dest)
    if xz is None:
        return None
    return (round(xz[0], 3), round(xz[1], 3))


class BlockedSectorMemory:
    """空气墙/迷雾墙扇区。同起点附近、同方向、墙后的目标直接跳过。"""

    def __init__(self, ttl_s=180.0, cone_cos=0.82, origin_radius=25.0):
        self.ttl_s = float(ttl_s)
        self.cone_cos = float(cone_cos)
        self.origin_radius = float(origin_radius)
        self._rows = []

    def record(self, origin_xz, target_xz, now):
        origin = _as_xz(origin_xz)
        target = _as_xz(target_xz)
        if origin is None or target is None:
            return False
        dx = target[0] - origin[0]
        dz = target[1] - origin[1]
        dist = (dx * dx + dz * dz) ** 0.5
        if dist < 1e-6:
            return False
        try:
            now_v = float(now)
        except (TypeError, ValueError):
            now_v = time.time()
        self._rows.append({
            "ox": origin[0],
            "oz": origin[1],
            "ux": dx / dist,
            "uz": dz / dist,
            "blocked_dist": dist,
            "until": now_v + self.ttl_s,
        })
        return True

    def is_blocked(self, cur_xz, target_xz, now):
        try:
            now_v = float(now)
        except (TypeError, ValueError):
            now_v = time.time()
        self._rows = [row for row in self._rows if row["until"] > now_v]
        cur = _as_xz(cur_xz)
        target = _as_xz(target_xz)
        if cur is None or target is None:
            return False
        dx = target[0] - cur[0]
        dz = target[1] - cur[1]
        dist = (dx * dx + dz * dz) ** 0.5
        if dist < 1e-6:
            return False
        ux, uz = dx / dist, dz / dist
        limit_sq = self.origin_radius * self.origin_radius
        for row in self._rows:
            odx = cur[0] - row["ox"]
            odz = cur[1] - row["oz"]
            if odx * odx + odz * odz > limit_sq:
                continue
            if ux * row["ux"] + uz * row["uz"] < self.cone_cos:
                continue
            if dist >= max(2.0, row["blocked_dist"] - 2.0):
                return True
        return False


class MapExplorer:
    """网格探图。已走过的格、海崖/空气墙格、林区锚点分开记。

    前沿按同心环扫未探索格，取离当前点最近的格心。不回头踩 visited。
    四圈都走完就清空 visited（blocked 留下，当前格留着），避免永远无路。
    """

    def __init__(self, cell_size=16.0):
        try:
            self.cell_size = float(cell_size or 16.0)
        except (TypeError, ValueError):
            self.cell_size = 16.0
        if self.cell_size <= 0:
            self.cell_size = 16.0
        self.visited = set()
        self.blocked = set()
        self.forests = []

    def cell_of(self, pos):
        if not isinstance(pos, (list, tuple)) or len(pos) < 2:
            return None
        try:
            x = float(pos[0])
            z = float(pos[2] if len(pos) > 2 else pos[1])
        except (TypeError, ValueError, IndexError):
            return None
        cs = self.cell_size
        return (int(round(x / cs)), int(round(z / cs)))

    def center_of(self, cell):
        cs = self.cell_size
        return [cell[0] * cs, 0.0, cell[1] * cs]

    def mark_pos(self, pos, trees_count=0):
        cell = self.cell_of(pos)
        if cell is not None:
            self.visited.add(cell)
        try:
            n = int(trees_count or 0)
        except (TypeError, ValueError):
            n = 0
        if n < 2:
            return
        xyz = _xyz_pos(pos)
        if xyz is None and cell is not None:
            xyz = self.center_of(cell)
        if xyz is None:
            return
        pt = (xyz[0], xyz[2])
        if pt not in self.forests:
            self.forests.append(pt)

    def mark_blocked(self, dest_pos):
        cell = self.cell_of(dest_pos)
        if cell is not None:
            self.blocked.add(cell)

    def clear_forests_near(self, pos, radius=26.0):
        """砍空的林子不留锚点。删掉 pos 附近 radius 格内的林区记录。"""
        if isinstance(pos, dict):
            pos = [pos.get("x"), 0.0, pos.get("z", pos.get("y"))]
        xz = _xyz_pos(pos)
        if xz is None:
            return 0
        try:
            limit = float(radius)
        except (TypeError, ValueError):
            limit = 26.0
        kept = []
        removed = 0
        for pt in self.forests:
            row = pt
            if isinstance(row, dict):
                row = [row.get("x"), 0.0, row.get("z", row.get("y"))]
            pxz = _xyz_pos(row)
            dist = _xz_dist(xz, pxz) if pxz is not None else None
            if dist is not None and dist <= limit:
                removed += 1
                continue
            kept.append(pt)
        self.forests = kept
        return removed

    def next_frontier(self, cur_pos, walls=None, now=None, max_ring=4,
                      danger_zones=None):
        """最近未探索格。danger_zones 非空时跳过落点/直线穿过禁区的格。"""
        c0 = self.cell_of(cur_pos)
        if c0 is None:
            return None
        best = self._nearest_open(
            cur_pos, c0, walls, now, max_ring, danger_zones=danger_zones,
        )
        if best is not None:
            return best
        # 四圈全探索完才清 visited。只剩当前格、或全被墙挡住，清了也没用。
        if not self.visited or self.visited <= {c0}:
            return None
        self.visited.clear()
        self.visited.add(c0)
        return self._nearest_open(
            cur_pos, c0, walls, now, max_ring, danger_zones=danger_zones,
        )

    def _nearest_open(self, cur_pos, c0, walls, now, max_ring,
                      danger_zones=None):
        try:
            rings = int(max_ring or 4)
        except (TypeError, ValueError):
            rings = 4
        if rings < 1:
            rings = 1
        cur_xyz = _xyz_pos(cur_pos)
        if cur_xyz is None:
            cur_xyz = self.center_of(c0)
        cur_xz = _as_xz(cur_pos)
        best = None
        best_dist = None
        best_key = None
        for r in range(1, rings + 1):
            for cell in self._ring(c0, r):
                if cell in self.visited or cell in self.blocked:
                    continue
                if self._line_hits_blocked(c0, cell):
                    continue
                center = self.center_of(cell)
                if self._wall_blocks(walls, cur_xz, center, now):
                    continue
                if danger_zones and (
                    point_in_danger(center, danger_zones)
                    or segment_hits_danger(cur_xz, center, danger_zones)
                ):
                    # 落点在禁区里，或这直线上要穿过蜘蛛巢。换下一格。
                    continue
                dist = _xz_dist(cur_xyz, center)
                if dist is None:
                    continue
                key = self._tie_key(cell, c0)
                if best is None or dist < best_dist - 1e-9 or (
                    abs(dist - best_dist) <= 1e-9 and key < best_key
                ):
                    best = center
                    best_dist = dist
                    best_key = key
        return best

    def _line_hits_blocked(self, origin, cell):
        """从当前格走到外环格会不会直线穿过已封锁格。"""
        if not self.blocked:
            return False
        dx = cell[0] - origin[0]
        dz = cell[1] - origin[1]
        steps = max(abs(dx), abs(dz))
        if steps <= 1:
            return False
        for k in range(1, steps):
            t = float(k) / float(steps)
            mid = (
                int(round(origin[0] + dx * t)),
                int(round(origin[1] + dz * t)),
            )
            if mid != origin and mid != cell and mid in self.blocked:
                return True
        return False

    def _wall_blocks(self, walls, cur_xz, center, now):
        if walls is None or not hasattr(walls, "is_blocked"):
            return False
        try:
            return bool(walls.is_blocked(cur_xz, center, now))
        except Exception:
            return False

    @staticmethod
    def _tie_key(cell, origin):
        # 同距时朝 +x 再 +z 推，不折返。
        dx = cell[0] - origin[0]
        dz = cell[1] - origin[1]
        return (-dx, -dz, abs(dx) + abs(dz))

    @staticmethod
    def _ring(c0, r):
        cx, cz = c0
        cells = []
        for dz in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if max(abs(dx), abs(dz)) != r:
                    continue
                cells.append((cx + dx, cz + dz))
        return cells


# 网格前沿走不通时的兜底。先四个正方向，再四个斜向。
WOOD_ROAM_OFFSETS = (
    (0, -18), (18, 0), (0, 18), (-18, 0),
    (14, -14), (14, 14), (-14, 14), (-14, -14),
)


class WoodcutSkill:
    """高效批砍。每棵树最多定位一次砍伐键，一批 5 刀之间不截屏。

    默认最多 5 批（25 刀），粗大常青树不会在 20 刀差两刀就 TIMEOUT。
    沙盒眼前没活树就朝最近的未探索网格前沿推进，不原地连报 NO_TARGET。
    砍倒后若随身有铲子且旁边是树类树桩，切铲挖根再捡木。
    """

    name = "woodcut"

    def __init__(self, tap_fn=None, read_fast_fn=None, read_full_fn=None,
                 move_skill=None, craft_skill=None, btn_fn=None, equip_skill=None,
                 swing_sleep=0.65, batch_swings=5, blacklist=None, now_fn=None,
                 grab_fn=None, max_batches=5, coords=None,
                 explorer=None, walls=None, read_inv_fn=None, read_nearby_fn=None):
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        # 轻量读：背包 0.55s、单位 1.9s。全量读 3.6s，能少一次是一次。
        self.read_inv_fn = read_inv_fn
        self.read_nearby_fn = read_nearby_fn
        self.move_skill = move_skill
        self.craft_skill = craft_skill
        self.btn_fn = btn_fn
        self.equip_skill = equip_skill
        self.swing_sleep = swing_sleep
        self.batch_swings = int(batch_swings or 5)
        self.blacklist = blacklist if isinstance(blacklist, dict) else {}
        self.now_fn = now_fn or time.time
        self.grab_fn = grab_fn  # 生产路径不调用。调试截屏必须先 assert_debug。
        self.max_batches = max_batches
        self.coords = coords
        # 未传则各自新建，旧构造签名仍可用。战役注册表会注入同一份。
        self.walls = walls if walls is not None else BlockedSectorMemory()
        self.explorer = explorer if explorer is not None else MapExplorer()
        self._roam_idx = 0
        self._forest_anchor = None
        self._roam_offsets = WOOD_ROAM_OFFSETS
        # 本次 execute 因敌怪/巢穴跳过几棵树。全跳光就不再漫游，直接 NO_TARGET。
        self._danger_skipped = 0

    def execute(self, snap=None, dig_stump=True, anchor_xyz=None,
                max_anchor_dist=None, **kwargs):
        t0 = time.time()
        if snap is None and self.read_full_fn:
            try:
                snap = self.read_full_fn()
            except Exception:
                snap = None
        snap = snap or {}
        now = self.now_fn()
        # 黑夜营火续砍：锚点圈内选树/拾木/挖根。两个参数都没传时 anchor=None，
        # 走原来的整片林逻辑，旧调用与旧单测行为 100% 不变。
        anchor = _anchor_constraint(anchor_xyz, max_anchor_dist)
        self._danger_skipped = 0
        trees = self._candidates(snap, now, anchor=anchor)
        self.explorer.mark_pos(snap.get("position"), len(trees))
        if len(trees) >= 2:
            anchor_pos = _xyz_pos(snap.get("position"))
            if anchor_pos is not None:
                self._forest_anchor = list(anchor_pos)
        if not trees:
            if self._danger_skipped:
                # 活树都在敌怪/蜘蛛巢半径里。别为了找树往巢里走。
                return _res(
                    False, "NO_TARGET",
                    "活树都在敌怪/巢穴 %s 格内，不站蜘蛛网上砍树" % WOOD_DANGER_RADIUS,
                    True, t0=t0,
                )
            if anchor is not None:
                # 光照锚点模式绝不漫游出圈：圈内没树就当场收斧回营火边。
                return _res(
                    False, "NO_TARGET",
                    "营火 %.1f 格光照圈内没有可砍的活树" % anchor[1],
                    True, t0=t0,
                )
            roamed = self._roam_for_forest(snap, now, t0)
            if roamed is not None:
                return roamed
            return _res(False, "NO_TARGET", "附近没有可砍的活树", True, t0=t0)
        trees.sort(key=lambda u: float(u.get("dist", 1e9)))
        eq = snap.get("equipped")
        dur_after_equip = None
        # 5 刀复查时顺手留下的含 nearby 快照。树倒后找原木直接复用。
        post_chop_snap = None
        if eq is not None and not _is_axe(eq):
            equip = self.equip_skill or EquipSkill(
                tap_fn=self.tap_fn, read_fast_fn=self.read_fast_fn,
                read_full_fn=self.read_full_fn,
            )
            got = equip.execute("axe", snap=snap)
            if not getattr(got, "ok", False):
                return got
            # 造完铲子会自动把铲子举到手上，再切回斧头时旧 snap 的 axe_dur 可能是
            # 包里另一把斧头的。换装 delta 已经带新装备和耐久，直接拿来用；
            # 缺失才轻量读背包（0.55s），最后才回退全量（3.6s）。
            env = _delta_of(got)
            dur_after_equip = _num_val(env.get("dur"))
            equipped_obj = env.get("equipped_obj")
            if isinstance(equipped_obj, dict):
                snap["equipped"] = equipped_obj
            elif env.get("equipped"):
                snap["equipped"] = env.get("equipped")
            if dur_after_equip is not None:
                snap["axe_dur"] = dur_after_equip
                snap["equipped_dur"] = dur_after_equip
            if dur_after_equip is None:
                inv = self._inv() or {}
                dur_after_equip = _axe_dur(inv)
                if dur_after_equip is not None:
                    for key in ("equipped", "equipped_dur", "axe_dur"):
                        if key in inv:
                            snap[key] = inv[key]
            if dur_after_equip is None:
                fresh = self._full()
                if isinstance(fresh, dict):
                    dur_after_equip = _axe_dur(fresh)
                    if dur_after_equip is not None:
                        for key in ("equipped", "equipped_dur", "axe_dur"):
                            if key in fresh:
                                snap[key] = fresh[key]
        pos = snap.get("position")
        pos_fn = _live_pos(self.read_fast_fn, pos)
        cur_xz = _as_xz(pos)
        target = None
        xyz = None
        stuck = None
        for cand in trees:
            cand_xyz = _xyz(cand)
            if cand_xyz and self.walls.is_blocked(cur_xz, cand_xyz, now):
                continue
            if cand_xyz:
                w = _walk(self.move_skill, pos, cand_xyz, arrive=0.9, pos_fn=pos_fn)
                if isinstance(w, dict) and w.get("off_route") is True:
                    self.walls.record(cur_xz, cand_xyz, self.now_fn())
                    self.explorer.mark_blocked(cand_xyz)
                # 人还在 2.5 格外就别空挥。mock 返回 None / {"ok": True} 仍照旧砍。
                if _walk_too_far(w, 2.5):
                    uid = _uid(cand)
                    if uid is not None:
                        self.blacklist[uid] = self.now_fn() + BLACKLIST_S
                    stuck = _res(False, "STUCK", "未走到活树旁，已拉黑", True, t0=t0)
                    # 撞墙才换方向。普通走不到仍立刻停，别把旧单测的一次失败改成连试。
                    if isinstance(w, dict) and w.get("off_route") is True:
                        continue
                    return stuck
            target = cand
            xyz = cand_xyz
            break
        if target is None:
            if stuck is not None:
                return stuck
            return _res(False, "NO_TARGET", "附近没有可砍的活树", True, t0=t0)
        # 已验证的砍伐键优先。没有再问 btn_fn，最后才用常量。不截屏。
        chop_at = self._locate_once("chop", CHOP_BTN)
        dur_start = dur_after_equip if dur_after_equip is not None else _axe_dur(snap)
        dur_now = dur_start
        hp_start = _hp_of(snap)
        # 黑夜营火续砍挨咬只掉 4 血/口，阈值必须比白天低，否则一整棵树砍完
        # 才收斧。穿身体护甲（armorwood 80% 减伤）同理：一口 4 血，白天那 10 点
        # 阈值要等木甲原地碎裂才停。无甲且非锚点的白天仍是 WOOD_HP_DROP=10。
        hp_drop_abort = WOOD_ANCHOR_HP_DROP if (
            anchor is not None or _wearing_body_armor(snap)
        ) else WOOD_HP_DROP
        swings = 0
        tree_up = True
        full_timeout = None
        timed_out = False
        for _batch in range(self.max_batches):
            for _ in range(self.batch_swings):
                _tap(self.tap_fn, chop_at)
                swings += 1
                if self.swing_sleep:
                    time.sleep(self.swing_sleep)
            fast = self._fast() or {}
            # 25 秒连砍期间手机没有脊髓插队：每批 5 刀先看一次血，
            # 被蜘蛛从 140 啃到 20 才切脊髓就是这一步漏的。
            hp_now = _hp_of(fast)
            if hp_now is not None and (
                hp_now <= 0
                or hp_now <= WOOD_HP_RED
                or (hp_start is not None and hp_start - hp_now >= hp_drop_abort)
            ):
                hp_drop = max(0.0, (hp_start - hp_now) if hp_start is not None else 0.0)
                return _res(
                    False, "UNDER_ATTACK",
                    "砍树途中掉血/低血(hp=%s)，立刻中断保命" % hp_now,
                    False,
                    delta={"swings": swings, "hp": hp_now, "hp_drop": hp_drop},
                    t0=t0,
                )
            dur_after = _axe_dur(fast)
            if dur_after is None:
                dur_after = dur_now
            tree_up = _tree_up(fast, target)
            unchanged = dur_after == dur_now
            # 实机快读默认没有 nearby，也没有 equipped / inventory_items。
            # 耐久“没掉”可能只是读不到，不能当成没砍中。先只读背包核验（0.55s）：
            # 真降了就是这 5 刀砍中了，直接再砍一批，不扫单位也不全量读。
            if unchanged and tree_up and not _fast_has_presence(fast):
                dur_known = None
                if self.read_inv_fn is not None and _axe_dur(fast) is None:
                    inv_chk = self._inv() or {}
                    dur_known = _axe_dur(inv_chk)
                    if dur_known is not None and dur_known != dur_now:
                        dur_now = dur_known
                        continue
                # 耐久没降（树大概率已倒或没砍中）：再看一眼单位。这份带 nearby
                # 的快照直接留给后面找原木，绝不再为同一件事全量读第二遍。
                view = self._nearby() or {}
                if not isinstance(view, dict):
                    view = {}
                post_chop_snap = view
                if _axe_dur(fast) is None:
                    real_dur = _axe_dur(view)
                    if real_dur is None:
                        real_dur = dur_known
                    if real_dur is not None:
                        dur_after = real_dur
                        unchanged = dur_after == dur_now
                judged = _target_still_up(view, target)
                if judged is False:
                    tree_up = False
                elif judged is None and unchanged:
                    dur_now = dur_after
                    continue
            if unchanged and tree_up:
                uid = _uid(target)
                self.blacklist[uid] = self.now_fn() + BLACKLIST_S
                return _res(
                    False, "NO_DURABILITY_DROP",
                    "连砍 %s 刀斧头耐久未变且树未倒，拉黑 %s 60 秒" % (swings, uid),
                    True,
                    delta={"log": 0, "axe_dur": 0, "swings": swings},
                    t0=t0,
                )
            dur_now = dur_after
            if not tree_up:
                break
        else:
            if tree_up:
                # 手游点「砍伐」会自动切相邻树：目标树还立着，周围已经倒一地原木。
                # 先看地上有没有能捡的木头，有就捡走，别空手 TIMEOUT 丢一地原木。
                full_timeout = self._full() or {}
                if not self._nearby_logs(full_timeout, xyz, pos, anchor=anchor):
                    return _res(False, "TIMEOUT", "砍到上限树还在", True,
                                delta={"swings": swings}, t0=t0)
                timed_out = True
        # 树倒那一刻已经有一份带 nearby 的快照（砍到上限的全量 / 5 刀复查），
        # 直接复用，别再为找原木全量读一遍。都没有才补一次视野读。
        full = None
        for cand in (full_timeout, post_chop_snap):
            if isinstance(cand, dict) and isinstance(cand.get("nearby"), list):
                full = cand
                break
        if full is None:
            full = self._nearby() or {}
            if not isinstance(full, dict):
                full = {}
        before = _log_of(full)
        if before is None:
            before = _log_of(snap) or 0
        stumps_dug = 0
        # 砍到上限还没倒的树不挖根，先把已经倒下的原木捡了。
        # dig_stump=False 是批砍模式：斧头不离手，树桩留给一次换铲的批挖。
        if not timed_out and dig_stump:
            stumps_dug = self._dig_fresh_stump(snap, full, xyz, pos, pos_fn, anchor=anchor)
            if stumps_dug:
                full = self._full() or full
        logs = self._nearby_logs(full, xyz, pos, anchor=anchor)
        if not logs and not timed_out and self.swing_sleep:
            # 树刚倒：倒地动画还要约 0.6s 才掉出圆木，这一帧视野里只有松果。
            # 等落地再读一次视野，别当下就判「树倒了但背包圆木没有增加」。
            time.sleep(WOOD_LOG_FALL_S)
            full = self._nearby() or {}
            if not isinstance(full, dict):
                full = {}
            logs = self._nearby_logs(full, xyz, pos, anchor=anchor)
        interact_at = self._locate_once("interact", INTERACT_BTN) if logs else None
        for lg in logs:
            # 走近距离收紧到 0.9：站远一点时交互焦点容易被旁边松果抢走。
            _walk(self.move_skill, pos, _xyz(lg) or xyz, arrive=0.9, pos_fn=pos_fn)
            _tap(self.tap_fn, interact_at)
            # swing_sleep==0 是离线单测，不睡。真机捡木间隔 0.20（原 0.35）。
            if self.swing_sleep:
                if self._litter_near(full, lg):
                    # 这堆原木 2 格内有松果/树枝/树桩：第 1 下可能被抢走焦点，
                    # 隔 0.20s 补第 2 下，别让「树倒了但圆木没增加」白砍一棵树。
                    time.sleep(0.20)
                    _tap(self.tap_fn, interact_at)
                time.sleep(0.20)
        after = None
        if self.read_inv_fn is not None:
            after = _log_of(self._inv() or {})
        if after is None and self.read_full_fn:
            after = _log_of(self._full() or {})
        if after is None:
            after = _log_of(self._fast() or {})
        if after is None:
            after = before
        delta_log = max(0, int(after) - int(before))
        if delta_log <= 0 and not timed_out and self.swing_sleep:
            # 补捡一次：原木散在松果堆里，第一轮 interact 可能先点了松果。
            # 只再读一次视野，有剩余圆木就逐个走近点掉，最后轻量读背包核验。
            retry_view = self._nearby() or {}
            if not isinstance(retry_view, dict):
                retry_view = {}
            retry_logs = self._nearby_logs(retry_view, xyz, pos, anchor=anchor)
            if retry_logs:
                retry_at = self._locate_once("interact", INTERACT_BTN)
                for lg in retry_logs:
                    _walk(self.move_skill, pos, _xyz(lg) or xyz, arrive=0.8, pos_fn=pos_fn)
                    _tap(self.tap_fn, retry_at)
                    time.sleep(0.20)
                again = None
                if self.read_inv_fn is not None:
                    again = _log_of(self._inv() or {})
                if again is None and self.read_full_fn:
                    again = _log_of(self._full() or {})
                if again is None:
                    again = _log_of(self._fast() or {})
                if again is not None:
                    delta_log = max(0, int(again) - int(before))
        axe_delta = 0
        if dur_start is not None and dur_now is not None:
            axe_delta = dur_now - dur_start
        delta = {"log": delta_log, "axe_dur": axe_delta, "swings": swings}
        if stumps_dug > 0:
            delta["stumps_dug"] = stumps_dug
        if timed_out:
            # 目标树还在，但地上的原木真捡到了才算成功；捡不到仍是 TIMEOUT。
            if delta_log > 0:
                return _res(
                    True, "OK",
                    "砍到上限目标树还在，先把地上原木捡了 +%s" % delta_log,
                    False,
                    delta=delta,
                    t0=t0,
                )
            return _res(False, "TIMEOUT", "砍到上限树还在", True,
                        delta={"swings": swings}, t0=t0)
        reason = "砍倒并捡木 +%s" % delta_log if delta_log > 0 else WOOD_ZERO_LOG_REASON
        if stumps_dug > 0 and delta_log > 0:
            reason = "砍倒挖根并捡木 +%s" % delta_log
        return _res(
            delta_log > 0, "OK" if delta_log > 0 else "NO_TARGET",
            reason,
            delta_log <= 0,
            delta=delta,
            t0=t0,
        )

    def dig_nearby_stumps(self, snap, radius=18.0, max_stumps=12,
                          reflex_check_fn=None, stop_check_fn=None):
        """一次换铲，把视野里所有安全树桩（含旧树桩）一口气挖掉。

        批砍中途不换铲：斧头不离手，砍完一片再统一挖根。只换一次装，
        没有候选或随身没铲子立刻返回，不动背包。
        """
        t0 = time.time()
        snap = snap if isinstance(snap, dict) else {}
        idle = {"stumps_dug": 0, "log": 0}
        if not _owns_any(snap, SHOVEL_NAMES):
            return _res(True, "OK", "附近无安全树桩", False, delta=dict(idle), t0=t0)
        cands = self._stump_candidates(snap, radius, max_stumps)
        name = None
        for cand in SHOVEL_PREFER:
            if _owns_any(snap, (cand,)):
                name = cand
                break
        if not cands or not name:
            return _res(True, "OK", "附近无安全树桩", False, delta=dict(idle), t0=t0)
        equip = self.equip_skill or EquipSkill(
            tap_fn=self.tap_fn, read_fast_fn=self.read_fast_fn,
            read_full_fn=self.read_full_fn, coords=self.coords,
            read_inv_fn=self.read_inv_fn,
        )
        try:
            got = equip.execute(name, snap=snap)
        except Exception:
            got = None
        if not _ok_of(got):
            return _res(False, "NO_TOOL", "换铲失败，放弃批挖树桩", True,
                        delta=dict(idle), t0=t0)
        # 挖前圆木数。snap 里读不到背包才轻量读一次。
        before_log = _log_of(snap)
        if before_log is None:
            before_log = _log_of(self._inv() or {})
        if before_log is None:
            before_log = _log_of(self._full() or {})
        pos = snap.get("position")
        pos_fn = _live_pos(self.read_fast_fn, pos)
        interact_at = self._locate_once("interact", INTERACT_BTN)
        dug = 0
        hit_reflex = None
        for unit, xyz in cands:
            if callable(reflex_check_fn):
                try:
                    hit_reflex = reflex_check_fn()
                except Exception:
                    hit_reflex = None
                if hit_reflex is not None:
                    break
            if callable(stop_check_fn):
                try:
                    stopped = stop_check_fn()
                except Exception:
                    stopped = None
                if stopped:
                    break
            walked = _walk(self.move_skill, pos, xyz, arrive=1.2, pos_fn=pos_fn)
            if _walk_too_far(walked, 2.5):
                uid = _uid(unit)
                if uid is not None:
                    self.blacklist[uid] = self.now_fn() + BLACKLIST_S
                continue
            _tap(self.tap_fn, interact_at)
            # swing_sleep==0 是离线单测，不睡。真机挖根 0.55s。
            if self.swing_sleep:
                time.sleep(0.55)
            # 再补一刀，把刚弹出来的原木顺手捡进包。
            _tap(self.tap_fn, interact_at)
            if self.swing_sleep:
                time.sleep(0.35)
            dug += 1
        delta = dict(idle)
        delta["stumps_dug"] = dug
        delta["reflex"] = hit_reflex
        if dug > 0:
            after = None
            if self.read_inv_fn is not None:
                after = _log_of(self._inv() or {})
            if after is None:
                after = _log_of(self._full() or {})
            if after is None:
                after = _log_of(self._fast() or {})
            if after is not None and before_log is not None:
                delta["log"] = max(0, int(after) - int(before_log))
        return _res(True, "OK", "挖了 %s 个安全树桩" % dug, False, delta=delta, t0=t0)

    def _stump_candidates(self, snap, radius, max_stumps):
        """安全树桩 [(unit, xyz), ...]，按离人距离升序，最多 max_stumps 个。

        跳过黑名单、空气墙/海崖扇区、敌怪 10 格禁区（落点在禁区或直线穿过禁区）。
        """
        import domain_kb as D
        try:
            limit = float(radius)
        except (TypeError, ValueError):
            limit = 18.0
        try:
            cap = max(0, int(max_stumps))
        except (TypeError, ValueError):
            cap = 12
        if cap <= 0:
            return []
        rows = snap.get("diggable_stumps")
        if not isinstance(rows, list):
            rows = [u for u in (snap.get("nearby") or []) if isinstance(u, dict)]
        pos_xz = _as_xz(snap.get("position"))
        zones = collect_danger_zones(snap)
        now = self.now_fn()
        out = []
        for unit in rows:
            if not isinstance(unit, dict) or not D.is_diggable_stump(unit):
                continue
            uid = _uid(unit)
            exp = self.blacklist.get(uid)
            if exp is not None and now < exp:
                continue
            xyz = _xyz(unit)
            if xyz is None:
                continue
            xz = _as_xz(xyz)
            dist = None
            if pos_xz is not None and xz is not None:
                dist = _xz_dist(pos_xz, xz)
            if dist is None:
                dist = _num_val(unit.get("dist"))
            if dist is None or dist > limit:
                continue
            if self.walls.is_blocked(pos_xz, xyz, now):
                continue
            if zones and (
                point_in_danger(xz, zones)
                or segment_hits_danger(pos_xz, xz, zones)
            ):
                continue
            out.append((unit, xyz, dist))
        out.sort(key=lambda row: row[2])
        return [(unit, xyz) for unit, xyz, _dist in out[:cap]]

    def _roam_for_forest(self, snap, now, t0):
        """眼前没树：沙盒里朝最近未探索格推进。没移动技能、不在沙盒、无路可走则交给 NO_TARGET。

        首选格撞海崖/空气墙时同一次调用最多再试 2 个前沿（合计 3 次）。
        第 1 次就走出 3 格或看见活树，返回和旧单测一致。
        """
        if snap.get("scene_kind") != "sandbox" or self.move_skill is None:
            return None
        pos = snap.get("position")
        cur = _xyz_pos(pos)
        cur_xz = _as_xz(pos)
        if cur is None or cur_xz is None:
            return None
        pos_fn = _live_pos(self.read_fast_fn, pos)
        explorer = getattr(self, "explorer", None)
        tried = set()
        probe = pos
        for _attempt in range(3):
            dest, used = self._pick_forest_dest(probe, cur, cur_xz, now, tried)
            if dest is None:
                return None
            key = _dest_key(dest)
            if key is not None:
                tried.add(key)
            walked = _walk(self.move_skill, probe, dest, arrive=2.5, pos_fn=pos_fn, max_steps=6)
            off = isinstance(walked, dict) and walked.get("off_route") is True
            after_full = {}
            if self.read_full_fn:
                after_full = self._full() or {}
            after_pos = after_full.get("position") if isinstance(after_full, dict) else None
            if _xyz_pos(after_pos) is None:
                try:
                    after_pos = pos_fn()
                except Exception:
                    after_pos = None
            raw_trees = after_full.get("choppable_trees") if isinstance(after_full, dict) else None
            new_trees = len(raw_trees) if isinstance(raw_trees, list) else 0
            moved = _xz_dist(cur, _xyz_pos(after_pos))
            if new_trees >= 2:
                landed = _xyz_pos(after_pos) or cur
                self._forest_anchor = list(landed)
            # 撞墙或几乎没动：格子和扇区都记下，当场换下一个前沿。
            stuck = off or moved is None or moved < 3.0
            if stuck:
                if explorer is not None:
                    explorer.mark_blocked(dest)
                self.walls.record(cur_xz, dest, now)
                if used is not None and self._roam_offsets:
                    self._roam_idx = (used + 1) % len(self._roam_offsets)
                if _xyz_pos(after_pos) is not None:
                    probe = after_pos
            if new_trees > 0 or (moved is not None and moved >= 3.0):
                return _res(
                    True, "OK",
                    "漫游寻林 %.1f 格，发现活树 %d 棵" % (moved or 0.0, new_trees),
                    False,
                    delta={"roam_dist": round(moved or 0.0, 1), "trees_found": new_trees},
                    t0=t0,
                )
        return None

    def _pick_forest_dest(self, pos, cur, cur_xz, now, tried):
        explorer = getattr(self, "explorer", None)
        if explorer is not None:
            for _ in range(8):
                dest = explorer.next_frontier(pos, self.walls, now)
                if dest is None:
                    break
                key = _dest_key(dest)
                if key not in tried:
                    return dest, None
                explorer.mark_blocked(dest)
        picked = self._pick_roam_dest(cur, cur_xz, now, skip=tried)
        if picked is None:
            return None, None
        return picked

    def _dig_fresh_stump(self, snap, full, xyz, pos, pos_fn, anchor=None):
        """砍倒后顺手挖树桩。没铲子、切铲失败、附近不是树类树桩，都当没这回事。

        anchor 是黑夜营火光照圈：圈外树桩一律不挖，绝不为了一根原木走出光圈。
        """
        if not xyz:
            return 0
        if not (_owns_any(full, SHOVEL_NAMES) or _owns_any(snap, SHOVEL_NAMES)):
            return 0
        import domain_kb as D
        stump = None
        best = None
        for u in (full or {}).get("nearby") or []:
            if not isinstance(u, dict) or not D.is_diggable_stump(u):
                continue
            sz = _xyz(u)
            if not _within_anchor(sz, anchor):
                continue
            dist = _xz_dist(xyz, sz) if sz else None
            if dist is None or dist > 12.0:
                continue
            if best is None or dist < best:
                best = dist
                stump = u
        if stump is None:
            return 0
        name = None
        for cand in SHOVEL_PREFER:
            if _owns_any(full, (cand,)) or _owns_any(snap, (cand,)):
                name = cand
                break
        if not name:
            return 0
        equip = self.equip_skill or EquipSkill(
            tap_fn=self.tap_fn, read_fast_fn=self.read_fast_fn,
            read_full_fn=self.read_full_fn, coords=self.coords,
        )
        holder = full if _owns_any(full, (name,)) else snap
        try:
            got = equip.execute(name, snap=holder)
        except Exception:
            return 0
        ok = getattr(got, "ok", None)
        if ok is None and isinstance(got, dict):
            ok = got.get("ok")
        if not ok:
            return 0
        _walk(self.move_skill, pos, _xyz(stump) or xyz, arrive=1.2, pos_fn=pos_fn)
        _tap(self.tap_fn, self._locate_once("interact", INTERACT_BTN))
        if self.swing_sleep:
            time.sleep(0.6)
        return 1

    def _pick_roam_dest(self, cur, cur_xz, now, skip=None):
        offsets = self._roam_offsets or WOOD_ROAM_OFFSETS
        n = len(offsets)
        if n <= 0:
            return None
        skip = skip or set()
        start = self._roam_idx % n
        order = [(start + i) % n for i in range(n)]
        anchor = _xyz_pos(self._forest_anchor)
        if anchor is not None:
            far = _xz_dist(cur, anchor)
            if far is not None and far > 25.0:
                def _rank(i):
                    dx, dz = offsets[i]
                    dest = [cur[0] + dx, 0.0, cur[2] + dz]
                    dist = _xz_dist(dest, anchor)
                    return (dist if dist is not None else 1e9, i)
                order = sorted(order, key=_rank)
        for i in order:
            dx, dz = offsets[i]
            dest = [cur[0] + dx, 0.0, cur[2] + dz]
            if _dest_key(dest) in skip:
                continue
            if self.walls.is_blocked(cur_xz, dest, now):
                continue
            return dest, i
        return None

    def _near_danger(self, snap, tree_xyz, radius=WOOD_DANGER_RADIUS):
        """这棵树 radius 格内有没有敌怪或敌怪巢穴。有就不去砍，绝不站蜘蛛网上。

        移动怪（spider_build / hound_build）和静态巢穴（spider_cocoon / spiderden）
        都算危险。地上资源、鸟、兔、蝴蝶、花由 domain_kb 判成中立，不会误跳。
        """
        if tree_xyz is None:
            return False
        try:
            limit = float(radius)
        except (TypeError, ValueError):
            limit = WOOD_DANGER_RADIUS
        rows = []
        for key in ("nearby", "hostiles"):
            raw = (snap or {}).get(key) if isinstance(snap, dict) else None
            if isinstance(raw, (list, tuple)):
                rows.extend(raw)
        for u in rows:
            if not isinstance(u, dict):
                continue
            if not _is_danger_unit(u):
                continue
            uz = _xyz(u)
            dist = _xz_dist(tree_xyz, uz) if uz else None
            if dist is None:
                # 只有离人的距离时按它近似：走到树边就停在那儿。
                dist = _num_val(u.get("dist"))
            if dist is not None and dist <= limit:
                return True
        return False

    def _candidates(self, snap, now, anchor=None):
        import domain_kb as D
        raw = snap.get("choppable_trees")
        if not isinstance(raw, list):
            return []
        out = []
        for u in raw:
            if not isinstance(u, dict):
                continue
            if not D.is_choppable_tree(u):
                continue
            # 多枝树 twiggy 只掉树枝不掉原木：砍它等于白烧斧头耐久。
            # 只在这里跳过，domain_kb.is_choppable_tree 保持原样（它是「能砍」不是「值得砍」）。
            if "twiggy" in str(u.get("prefab") or "").lower():
                continue
            uid = _uid(u)
            exp = self.blacklist.get(uid)
            if exp is not None and now < exp:
                continue
            xyz = _xyz(u)
            if not _within_anchor(xyz, anchor):
                continue
            cur = _as_xz(snap.get("position"))
            if xyz and self.walls.is_blocked(cur, xyz, now):
                continue
            if xyz and self._near_danger(snap, xyz):
                self._danger_skipped += 1
                continue
            out.append(u)
        return out

    def _locate_once(self, name, fallback):
        key = {"chop": "btn_chop", "interact": "btn_interact"}.get(name)
        if key and self.coords is not None:
            ok, xy = _verified_xy(self.coords, key)
            if ok:
                return xy
        if self.btn_fn:
            try:
                got = self.btn_fn(name)
            except Exception:
                got = None
            if isinstance(got, (tuple, list)) and len(got) >= 2:
                return (got[0], got[1])
            if isinstance(got, dict) and "x" in got and "y" in got:
                return (got["x"], got["y"])
        return fallback

    def _nearby_logs(self, full, tree_xyz, player_pos, anchor=None):
        """只捡离刚倒下的树 12 格内的圆木，近的先捡，最多 8 个。

        anchor 是黑夜营火光照圈：圈外原木不捡，绝不追着一根木头走出光圈。
        """
        rows = []
        for u in (full or {}).get("nearby") or []:
            if not isinstance(u, dict) or u.get("prefab") != "log":
                continue
            lz = _xyz(u)
            if not _within_anchor(lz, anchor):
                continue
            dist_tree = _xz_dist(tree_xyz, lz) if tree_xyz and lz else None
            if tree_xyz is not None:
                if dist_tree is None or dist_tree > 12.0:
                    continue
            dist_player = _xz_dist(_xyz_pos(player_pos), lz) if lz else None
            rank = dist_tree if dist_tree is not None else dist_player
            if rank is None:
                try:
                    rank = float(u.get("dist", 1e9))
                except (TypeError, ValueError):
                    rank = 1e9
            rows.append((rank, u))
        rows.sort(key=lambda r: r[0])
        return [u for _d, u in rows[:8]]

    def _litter_near(self, full, log_unit, radius=2.0):
        """这堆原木 radius 格内有没有别的掉落物（松果/树枝/树桩）。

        真机交互焦点是一堆里随机锁一个：站着捡木时旁边的松果会把第一下抢走，
        delta_log 就变成 0。有杂物贴着就补点第 2 下交互，别只赌一次。
        距离都读不出来时按「没有杂物」处理，不凭猜补点。
        """
        lz = _xyz(log_unit)
        if lz is None:
            return False
        try:
            limit = float(radius)
        except (TypeError, ValueError):
            limit = 2.0
        for u in (full or {}).get("nearby") or []:
            if not isinstance(u, dict):
                continue
            if str(u.get("prefab") or "").lower() == "log":
                continue
            uz = _xyz(u)
            if uz is None:
                continue
            d = _xz_dist(lz, uz)
            if d is not None and d <= limit:
                return True
        return False

    def _fast(self):
        if not self.read_fast_fn:
            return None
        try:
            return self.read_fast_fn()
        except Exception:
            return None

    def _inv(self):
        if not self.read_inv_fn:
            return None
        try:
            return self.read_inv_fn()
        except Exception:
            return None

    def _nearby(self):
        """视野读。轻量读拿不到 nearby（读失败）才回退全量。"""
        if self.read_nearby_fn:
            try:
                got = self.read_nearby_fn()
            except Exception:
                got = None
            if isinstance(got, dict) and isinstance(got.get("nearby"), list):
                return got
        return self._full()

    def _full(self):
        if not self.read_full_fn:
            return None
        try:
            return self.read_full_fn()
        except Exception:
            return None


def _xyz(unit):
    if not isinstance(unit, dict):
        return None
    if unit.get("x") is None:
        return None
    z = unit.get("z", unit.get("y", 0))
    return [unit.get("x"), 0.0, z]


def _xyz_pos(pos):
    if not isinstance(pos, (list, tuple)) or not pos:
        return None
    try:
        x = float(pos[0])
        z = float(pos[2] if len(pos) > 2 else pos[-1])
    except (TypeError, ValueError):
        return None
    return [x, 0.0, z]


# 营火/石头营火是夜里的光源锚点。灰烬、熄灭、放置预览幽灵都不是能续砍的活火。
CAMPFIRE_PREFABS = ("campfire", "firepit")
CAMPFIRE_DEAD_KEYS = ("ash", "burnt", "burned", "extinguish", "coldfire")
# 家园木箱实机 prefab 是带下划线的 treasure_chest（cls=UnitHome），
# 早期笔记写成不带下划线的 treasurechest，两种写法都要认。
TREASURECHEST_PREFABS = ("treasurechest", "treasure_chest")
# 营火光照安全绳：砍树/捡木都不许走出 6 格光圈。放置后的验收半径略放到 6.5。
CAMPFIRE_SAFE_DIST = 6.0
CAMPFIRE_ACCEPT_DIST = 6.5


def _unit_stem(unit):
    """单位 prefab 去引擎前后缀后的主干名。读不到返回空串。"""
    if not isinstance(unit, dict):
        return ""
    import domain_kb as D
    return D.engine_prefab(unit.get("prefab") or unit.get("name"))


def is_live_campfire(unit):
    """真烧着的营火/石头营火。灰烬、熄灭、放置预览幽灵一律不算。"""
    if not isinstance(unit, dict):
        return False
    cls = str(unit.get("cls") or "").lower()
    if "virtual" in cls:
        return False
    for key in ("extinguished", "is_extinguished", "burned_out", "burnout", "dead"):
        if unit.get(key) is True:
            return False
    stem = _unit_stem(unit)
    if not stem or not any(k in stem for k in CAMPFIRE_PREFABS):
        return False
    return not any(k in stem for k in CAMPFIRE_DEAD_KEYS)


def is_treasurechest_unit(unit):
    """真落地的木箱。放置态预览幽灵不算，否则 +1 验收会被假阳性骗过。"""
    if not isinstance(unit, dict):
        return False
    cls = str(unit.get("cls") or "").lower()
    if "virtual" in cls:
        return False
    return any(k in _unit_stem(unit) for k in TREASURECHEST_PREFABS)


def campfire_near(snap, radius=CAMPFIRE_SAFE_DIST):
    """玩家 radius 格内最近的在燃营火。位置/坐标都读不到返回 None。

    有玩家坐标就按平面距离算；没有时退回感知给的 dist（和 _unit_dist 同口径），
    绝不自己编一个坐标。
    """
    if not isinstance(snap, dict):
        return None
    pos = _xyz_pos(snap.get("position"))
    try:
        limit = float(radius)
    except (TypeError, ValueError):
        limit = CAMPFIRE_SAFE_DIST
    best = None
    for unit in snap.get("nearby") or []:
        if not is_live_campfire(unit):
            continue
        dist = _xz_dist(pos, _xyz(unit)) if pos is not None else None
        if dist is None:
            dist = _num_val(unit.get("dist"))
        if dist is None or dist > limit + 1e-9:
            continue
        if best is None or dist < best[1]:
            best = (unit, dist)
    return best


def _anchor_constraint(anchor_xyz, max_anchor_dist):
    """光照锚点约束 (anchor_xyz, limit)。两个参数缺一个就不启用约束。"""
    if anchor_xyz is None or max_anchor_dist is None:
        return None
    anchor = _xyz_pos(anchor_xyz)
    if anchor is None:
        return None
    try:
        limit = float(max_anchor_dist)
    except (TypeError, ValueError):
        return None
    return (anchor, max(0.0, limit))


def _within_anchor(xyz, anchor):
    """目标坐标是否在光照锚点圈内。没有坐标就证明不了在圈内，按圈外处理。"""
    if anchor is None:
        return True
    if xyz is None:
        return False
    dist = _xz_dist(anchor[0], xyz)
    return dist is not None and dist <= anchor[1] + 1e-9


def _mine_counts(snap):
    """背包里的 rocks / goldnugget / flint 三件套。gold_nugget 归到 goldnugget。"""
    out = {}
    for mat in MINE_DROPS:
        n = _count(snap, mat)
        if mat == "goldnugget":
            n += _count(snap, "gold_nugget")
        out[mat] = n
    return out


def _mine_drop_present(rows):
    if not isinstance(rows, (list, tuple)):
        return False
    for unit in rows:
        if isinstance(unit, dict) and unit.get("prefab") in MINE_DROPS + ("gold_nugget",):
            return True
    return False


def _mine_target_gone(rows, target):
    """目标矿石还在不在。uid 相同、或同位置还有一块可采矿，都算还在。"""
    if not isinstance(rows, (list, tuple)):
        return None
    import domain_kb as D
    uid = _uid(target)
    pos = _as_xz(_xyz(target))
    for unit in rows:
        if not isinstance(unit, dict):
            continue
        if uid is not None and _uid(unit) == uid and D.is_mineable_rock(unit):
            return False
        if pos is not None and D.is_mineable_rock(unit):
            xz = _as_xz(_xyz(unit))
            if xz is not None and math.hypot(xz[0] - pos[0], xz[1] - pos[1]) <= 1.0:
                return False
    return True


class MineRockSkill:
    """挖石/金矿。选最近的安全矿石（rock2 金矿优先），走近后点已验证的 btn_chop。

    结构与 WoodcutSkill 对齐：先保证手持鹤嘴锄，再走到矿石 2.2 格内。
    每 3 镐查一次 abort_fn，让 R0/R1 插队零延迟（挥镐期间主循环不转）。
    矿石碎裂后顺手用 btn_interact 捡 rocks/goldnugget/flint，同样避开 10 格禁区。
    """

    name = "mine_rock"

    def __init__(self, move_skill=None, equip_skill=None, tap_fn=None,
                 read_fast_fn=None, read_full_fn=None, coords=None,
                 settle_s=0.0, max_swings=14, swing_interval=0.75,
                 blacklist=None, now_fn=None):
        self.move_skill = move_skill
        self.equip_skill = equip_skill
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        self.coords = coords
        try:
            self.settle_s = float(settle_s or 0.0)
        except (TypeError, ValueError):
            self.settle_s = 0.0
        try:
            self.max_swings = max(1, int(max_swings))
        except (TypeError, ValueError):
            self.max_swings = 14
        try:
            self.swing_interval = max(0.0, float(swing_interval))
        except (TypeError, ValueError):
            self.swing_interval = 0.75
        self.blacklist = blacklist if isinstance(blacklist, dict) else {}
        self.now_fn = now_fn or time.time

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        if snap is None:
            snap = self._full()
        snap = snap if isinstance(snap, dict) else {}
        now = self.now_fn()
        prefer_gold = kwargs.get("prefer_gold", True)
        if not isinstance(prefer_gold, bool):
            prefer_gold = True
        abort_fn = kwargs.get("abort_fn") or kwargs.get("reflex_check_fn")
        if not _owns_any(snap, PICKAXE_NAMES):
            return _res(
                False, "NO_TOOL",
                "背包/手里没有鹤嘴锄(pickaxe/goldenpickaxe)，无法采矿",
                True, t0=t0,
            )
        if _prefab(snap.get("equipped")) not in PICKAXE_NAMES:
            name = "pickaxe"
            for cand in PICKAXE_NAMES:
                if _owns_any(snap, (cand,)):
                    name = cand
                    break
            equip = self.equip_skill or EquipSkill(
                tap_fn=self.tap_fn, read_fast_fn=self.read_fast_fn,
                read_full_fn=self.read_full_fn, coords=self.coords,
            )
            got = equip.execute(name, snap=snap)
            if not _ok_of(got):
                if isinstance(got, SB.SkillResult):
                    return got
                return _res(False, "NO_TOOL", "装备 %s 失败" % name, True, t0=t0)
            snap = dict(snap)
            env = _delta_of(got)
            if isinstance(env.get("equipped_obj"), dict):
                snap["equipped"] = env.get("equipped_obj")
            elif env.get("equipped"):
                snap["equipped"] = env.get("equipped")
            else:
                snap["equipped"] = {"prefab": name}

        rocks = safe_mineable_rocks(snap, prefer_gold=prefer_gold)
        target = None
        for cand in rocks:
            uid = _uid(cand)
            until = self.blacklist.get(uid) if uid is not None else None
            if until is not None and now < until:
                continue
            target = cand
            break
        if target is None:
            return _res(False, "NO_TARGET", "附近没有可安全开采的矿石", True, t0=t0)

        xyz = _xyz(target)
        pos = snap.get("position")
        pos_fn = _live_pos(self.read_fast_fn, pos)
        walked = _walk(self.move_skill, pos, xyz, arrive=2.2, pos_fn=pos_fn)
        if _walk_too_far(walked, 3.0):
            uid = _uid(target)
            if uid is not None:
                self.blacklist[uid] = self.now_fn() + BLACKLIST_S
            return _res(False, "STUCK", "未走到矿石旁，已拉黑", True, t0=t0)

        chop_at = self._locate_once("chop", CHOP_BTN)
        interact_at = self._locate_once("interact", INTERACT_BTN)
        before = _mine_counts(snap)
        swings = 0
        broke_early = False
        while swings < self.max_swings:
            # 每 3 镐一次。挥镐循环里主循环不转，R0/R1 必须能在这里插队。
            if swings % 3 == 0 and callable(abort_fn):
                try:
                    hit = abort_fn()
                except Exception:
                    hit = None
                if hit is not None:
                    return _res(
                        False, "ABORTED",
                        "挖矿途中脊髓插队：%s" % (hit,),
                        True, delta={"swings": swings}, t0=t0,
                    )
            _tap(self.tap_fn, chop_at)
            swings += 1
            if self.swing_interval:
                time.sleep(self.swing_interval)
            if swings % 3 == 0:
                probe = self._fast() or {}
                nearby = probe.get("nearby") if isinstance(probe, dict) else None
                if isinstance(nearby, list) and (
                    _mine_target_gone(nearby, target) or _mine_drop_present(nearby)
                ):
                    broke_early = True
                    break

        # 矿石碎裂有约 0.5s 的碎块动画，等落地再读视野，别把还没吐出来的矿判成没挖到。
        if self.settle_s and self.tap_fn is not None:
            time.sleep(self.settle_s)
        full = self._full() or {}
        nearby_after = full.get("nearby") if isinstance(full, dict) else None
        if isinstance(nearby_after, list):
            broken = _mine_target_gone(nearby_after, target) or _mine_drop_present(nearby_after)
            picked = self._pickup_drops(full, pos, pos_fn, interact_at, snap=snap)
        else:
            broken = broke_early
            picked = 0
        after_snap = self._full() if picked else full
        after = _mine_counts(after_snap) if isinstance(after_snap, dict) and after_snap else before
        delta = {
            mat: max(0, int(after.get(mat, 0)) - int(before.get(mat, 0)))
            for mat in MINE_DROPS
        }
        gained = sum(delta.values())
        if not broken and gained <= 0:
            return _res(
                False, "TIMEOUT",
                "挥镐 %d 次矿石未碎" % swings,
                True, delta=delta, t0=t0,
            )
        return _res(
            True, "OK",
            "挖矿 %d 镐，捡回 %d 件" % (swings, gained),
            False, delta=delta, t0=t0,
        )

    def _pickup_drops(self, full, player_pos, pos_fn, interact_at, snap=None):
        """矿石碎后的掉落物。只捡 rocks/goldnugget/flint，禁区里的一概不捡。"""
        if not isinstance(full, dict):
            return 0
        # 视野快照不一定带 hostiles/hostile_nests，出发前的快照也要并进来，
        # 否则会为了一颗金块走进蜘蛛网。
        zones = collect_danger_zones(full)
        for zone in collect_danger_zones(snap):
            if zone not in zones:
                zones.append(zone)
        cur_xz = _as_xz(full.get("position")) or _as_xz(player_pos)
        rows = []
        for unit in full.get("nearby") or []:
            if not isinstance(unit, dict):
                continue
            if unit.get("prefab") not in MINE_DROPS + ("gold_nugget",):
                continue
            xyz = _xyz(unit)
            if xyz is None:
                continue
            xz = _as_xz(xyz)
            if zones and xz is not None and point_in_danger(xz, zones):
                continue
            rows.append((_unit_dist(unit, cur_xz), unit, xyz))
        rows.sort(key=lambda row: row[0])
        picked = 0
        for _dist, _unit, xyz in rows[:8]:
            walked = _walk(
                self.move_skill, full.get("position") or player_pos, xyz,
                arrive=1.2, pos_fn=pos_fn,
            )
            if _walk_too_far(walked, 2.5):
                continue
            _tap(self.tap_fn, interact_at)
            if self.swing_interval:
                time.sleep(0.35)
            picked += 1
        return picked

    def _locate_once(self, name, fallback):
        key = {"chop": "btn_chop", "interact": "btn_interact"}.get(name)
        if key and self.coords is not None:
            ok, xy = _verified_xy(self.coords, key)
            if ok:
                return xy
        return fallback

    def _fast(self):
        if not self.read_fast_fn:
            return None
        try:
            return self.read_fast_fn()
        except Exception:
            return None

    def _full(self):
        if not self.read_full_fn:
            return None
        try:
            return self.read_full_fn()
        except Exception:
            return None


class NightHoldSkill:
    """沙盒原地守夜。低耐久先造再换，绝不往树林里跑。"""

    name = "night_hold"

    def __init__(self, tap_fn=None, read_fast_fn=None, read_full_fn=None,
                 move_skill=None, craft_skill=None, craft_fn=None, btn_fn=None,
                 equip_skill=None, hold_s=0.0):
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        self.move_skill = move_skill  # 守夜故意不用
        self.craft_skill = craft_skill
        self.craft_fn = craft_fn
        self.btn_fn = btn_fn
        self.equip_skill = equip_skill
        self.hold_s = hold_s

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        if snap is None and self.read_full_fn:
            try:
                snap = self.read_full_fn()
            except Exception:
                snap = None
        snap = dict(snap or {})
        torches = _torches(snap)
        best = None
        if torches:
            known = [d for _w, d in torches if d is not None]
            best = max(known) if known else None
        mats_ok = _count(snap, "cutgrass") >= 2 and _count(snap, "twigs") >= 2
        need_craft = (not torches) or (best is not None and _torch_low(best))
        crafted = False
        if need_craft:
            if not torches and not mats_ok:
                return _res(
                    False, "NO_TORCH_MATERIAL",
                    "没有火把，干草或树枝不足，无法现场续造",
                    False, t0=t0,
                )
            if mats_ok and ((not torches) or (best is not None and _torch_low(best))):
                got = self._craft_torch(snap)
                if isinstance(got, SB.SkillResult) and not got.ok:
                    return got
                if isinstance(got, dict) and got.get("ok") is False:
                    return _res(False, got.get("code") or "NO_TORCH_MATERIAL",
                                got.get("reason") or "造火把失败", False, t0=t0)
                crafted = True
                if not self._adopt_crafted_torch(snap):
                    # 离线 mock 读不到新火把时才补一格，真机绝不能伪造 slot。
                    inv = dict(snap.get("inventory") or {})
                    inv["torch"] = int(inv.get("torch") or 0) + 1
                    snap["inventory"] = inv
                    items = list(snap.get("inventory_items") or [])
                    items.append({"prefab": "torch", "dur": 100, "slot": len(items)})
                    snap["inventory_items"] = items
        hand = _prefab(snap.get("equipped"))
        hand_dur = _dur(snap.get("equipped")) if isinstance(snap.get("equipped"), dict) else None
        if hand == "torch" and hand_dur is None:
            hand_dur = best
        should_swap = hand != "torch" or (
            best is not None and hand_dur is not None and hand_dur + 1e-6 < best
        ) or crafted
        if should_swap:
            equip = self.equip_skill or EquipSkill(
                tap_fn=self.tap_fn, read_fast_fn=self.read_fast_fn,
                read_full_fn=self.read_full_fn,
            )
            if hand == "torch":
                # 手上是残血火把。刚造的或包里更高耐久的必须换上，不能因已装备早退。
                # 自定义 mock 不收 force_swap 时退回旧签名。
                try:
                    got = equip.execute(
                        "torch", snap=snap,
                        force_swap=True, prefer_fast_hotbar=False,
                    )
                except TypeError:
                    try:
                        got = equip.execute(
                            "torch", snap=snap, prefer_fast_hotbar=False,
                        )
                    except TypeError:
                        got = equip.execute("torch", snap=snap)
            else:
                # 没举火把：刚造的在主背包，走背包；快捷栏原本有火把则 1-tap。
                got = equip.execute(
                    "torch", snap=snap, prefer_fast_hotbar=(not crafted),
                )
            if isinstance(got, SB.SkillResult) and not got.ok and got.code != "OK":
                # 造出来了但核验不了：把核验失败交回去，调用方决定要不要升级。
                if got.code == "EQUIP_UNVERIFIED" and not crafted:
                    return got
                if not got.ok and got.code not in ("EQUIP_UNVERIFIED",):
                    return got
        if self.hold_s:
            time.sleep(self.hold_s)
        delta = {"torch": 1} if crafted else {}
        return _res(True, "OK", "持火把原地守夜，不进树林", False, delta=delta, t0=t0)

    def _craft_torch(self, snap=None):
        if self.craft_fn:
            return _invoke_craft_fn(self.craft_fn, "torch", snap)
        if self.craft_skill is not None:
            fn = getattr(self.craft_skill, "execute", None)
            if callable(fn):
                scene = snap.get("scene_kind") if isinstance(snap, dict) else None
                coords = getattr(self, "coords", None)
                if coords is None:
                    coords = getattr(self.craft_skill, "coords", None)
                path = _craft_path("torch", scene)
                if path and all(_verified_xy(coords, key)[0] for key in path):
                    tab, cat, slot = path
                    try:
                        return fn(
                            "torch", "火把", strategy="category",
                            tab_key=tab, cat_key=cat, slot_key=slot,
                        )
                    except TypeError:
                        return fn("torch")
                try:
                    return fn("torch", "火把")
                except TypeError:
                    return fn("torch")
        return {"ok": False, "code": "NO_TORCH_MATERIAL", "reason": "没有接入制造"}

    def _adopt_crafted_torch(self, snap):
        """造完重读真实格子。读不到火把才让调用方伪造 slot。"""
        if self.tap_fn is not None:
            time.sleep(0.5)
        if not callable(self.read_full_fn):
            return False
        try:
            fresh = self.read_full_fn()
        except Exception:
            return False
        if not _fresh_has_torch(fresh):
            return False
        for key in ("inventory", "inventory_items", "hotbar_items", "equipped", "equipped_dur"):
            if key in fresh:
                snap[key] = fresh[key]
        # 明细里已经有火把、计数却还是 0 时补上，免得装备技能以为没有。
        if _count(snap, "torch") <= 0:
            n = 0
            for it in snap.get("inventory_items") or []:
                if not isinstance(it, dict) or it.get("prefab") != "torch":
                    continue
                try:
                    n += int(it.get("num") or it.get("count") or 1)
                except (TypeError, ValueError):
                    n += 1
            inv = dict(snap.get("inventory") or {})
            inv["torch"] = max(1, n)
            snap["inventory"] = inv
        return True


def _fresh_has_torch(fresh):
    if not isinstance(fresh, dict) or not fresh:
        return False
    if _torches(fresh):
        return True
    for it in fresh.get("inventory_items") or []:
        if isinstance(it, dict) and it.get("prefab") == "torch":
            return True
    return False


def _torch_low(dur):
    try:
        dur = float(dur)
    except (TypeError, ValueError):
        return False
    return dur <= TORCH_LOW


def _torches(snap):
    out = []
    eq = snap.get("equipped")
    if _prefab(eq) == "torch":
        out.append(("hand", _dur(eq) if isinstance(eq, dict) else _dur({"dur": snap.get("equipped_dur")})))
    for it in snap.get("inventory_items") or []:
        if isinstance(it, dict) and it.get("prefab") == "torch":
            out.append(("bag", _dur(it)))
    if not out and _count(snap, "torch") > 0:
        out.append(("bag", None))
    return out


class WarehouseSkill:
    """家园仓库存木/存木板。坐标没 verified 就拒绝，绝不盲点。

    默认 targets=None 仍然只存原木（旧行为 100% 不变）。显式传
    targets=["boards"] 或 ["log","boards"] 才会把背包里的木板也点进仓库，
    木板不在 PROTECTED_PREFABS 里，不会被当成受保护装备拦掉。
    存木板必须靠 inventory_items 的 slot 现算格子：warehouse_deposit_log
    那颗是原木专用落点，不能拿来点木板。
    """

    name = "warehouse_deposit"

    def __init__(self, tap_fn=None, read_fast_fn=None, read_full_fn=None,
                 move_skill=None, coords=None, close_fn=None, settle_s=0.0,
                 origin_x=1591, origin_y=216, step_x=134, step_y=131, cols=5):
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        self.move_skill = move_skill
        self.coords = coords
        self.close_fn = close_fn
        self.settle_s = settle_s
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.step_x = step_x
        self.step_y = step_y
        self.cols = cols or 5

    def run(self, snap=None, **kwargs):
        """execute 的别名。exclude_prefabs 默认排除未发酵催长剂起子。"""
        return self.execute(snap=snap, **kwargs)

    def execute(self, snap=None, coords=None, surplus_keep=None, exclude_prefabs=None,
                protect_farming=False, goal_mode=None, **kwargs):
        t0 = time.time()
        coords = coords if coords is not None else self.coords
        open_ok, open_xy = _verified_xy(coords, "warehouse_open")
        dep_ok, dep_xy = _verified_xy(coords, "warehouse_deposit_log")
        if not open_ok or not dep_ok:
            return _res(
                False, "UNVERIFIED_COORDS",
                "warehouse_open / warehouse_deposit_log 未验证，拒绝盲点",
                False, t0=t0,
            )
        if snap is None and self.read_full_fn:
            try:
                snap = self.read_full_fn()
            except Exception:
                snap = None
        snap = snap or {}
        before = _log_of(snap)
        if before is None and self.read_full_fn:
            before = _log_of(self._full() or {})
        if before is None:
            before = 0
        raw_targets = kwargs.get("targets")
        if raw_targets is None:
            raw_targets = kwargs.get("prefabs")
        if raw_targets is None:
            raw_targets = ["log"]
        keep_map = _surplus_keep_map(surplus_keep)
        targets = []
        for p in raw_targets or []:
            p = str(p or "")
            if not p:
                continue
            # PROTECTED_PREFABS 照旧拦：只有 surplus_keep 点名的才放开多余格子。
            if p in PROTECTED_PREFABS and p not in keep_map:
                continue
            if p not in targets:
                targets.append(p)
        # 未发酵催长剂永远不进永鲜仓库。种田目标或显式 protect_farming 才护种子/农具，
        # 默认仍允许把 seeds 当杂物清走，避免改掉木头战役的清包行为。
        blocked = set(NO_WAREHOUSE_FERMENT_PREFABS)
        if exclude_prefabs is None:
            exclude_prefabs = NO_WAREHOUSE_FERMENT_PREFABS
        blocked.update(str(p) for p in exclude_prefabs if p)
        protect = should_protect_farm(protect_farming, goal_mode)
        def _deposit_blocked(pref):
            if not pref or pref in blocked or warehouse_rejects(pref):
                return True
            return bool(protect and is_farm_protected(pref))
        targets = [p for p in targets if not _deposit_blocked(p)]
        if protect or blocked:
            keep_map = {
                p: n for p, n in keep_map.items() if not _deposit_blocked(p)
            }
        count_keys = list(targets)
        for p in keep_map:
            if p not in count_keys:
                count_keys.append(p)
        if not targets and not keep_map:
            return _res(False, "NO_TARGET", "没有允许存入的物品", False, t0=t0)
        before_counts = {p: _count(snap, p) for p in count_keys}
        pos = snap.get("position")
        door = snap.get("warehouse_pos") or self._warehouse_xyz(snap)
        before_house = _warehouse_count(snap, "log")
        # 地图上的仓库图标已验证时直接远程打开，不去 47 格外的门口。
        map_ok, map_xy = _verified_xy(coords, "btn_map")
        if map_ok:
            _tap(self.tap_fn, map_xy)
            self._pause()
        elif door:
            _walk(self.move_skill, pos, door, arrive=1.6, pos_fn=_live_pos(self.read_fast_fn, pos))
        _tap(self.tap_fn, open_xy)
        self._pause()
        snap, before, before_house, before_counts = self._hydrate_opened(
            snap, before, before_house, before_counts, count_keys,
        )
        select_ok, select_xy = _verified_xy(coords, "warehouse_select_log")
        if select_ok and "log" in targets:
            _tap(self.tap_fn, select_xy)
            self._pause()
        # surplus_keep 点名的 prefab 走「只存多余格子」，不能整类一锅端，免得重复点。
        plain_targets = [p for p in targets if p not in keep_map]
        cells = self._item_cells(snap, plain_targets)
        cells += self._surplus_cells(snap, keep_map)
        if not cells and "log" in targets:
            cells = [dep_xy]
        if not cells:
            self._close_panels(coords)
            return _res(False, "NO_TARGET", "没有可存的格子", True, t0=t0)
        for cell in cells:
            _tap(self.tap_fn, cell)
            self._pause()
        self._close_panels(coords)
        after_snap = self._full() if self.read_full_fn else None
        if after_snap is None and self.read_fast_fn:
            try:
                after_snap = self.read_fast_fn()
            except Exception:
                after_snap = None
        after = _log_of(after_snap) if after_snap is not None else before
        if after is None:
            after = before
        bag_drop = max(0, int(before) - int(after))
        junk_drop = 0
        dropped = {}
        if after_snap is not None:
            for pref in count_keys:
                if pref == "log":
                    continue
                got = max(0, int(before_counts.get(pref) or 0) - _count(after_snap, pref))
                if got:
                    dropped[pref] = got
                    junk_drop += got
        after_house = _warehouse_count(after_snap, "log") if after_snap else None
        # 离线单测没注入 warehouse 时两边都是 None，仍按背包减量记账。
        # 真机两边都读到了才双账核验：背包减了但仓库没涨，坚决不计入库。
        if "log" not in targets:
            # 这一趟没点原木：背包减量全是杂物，不许算进木头战役进度。
            actual = 0
        elif before_house is not None and after_house is not None:
            house_gain = max(0, int(after_house) - int(before_house))
            actual = min(bag_drop, house_gain)
        else:
            actual = bag_drop
        # deposited 只记圆木。松果/种子这类杂物不能算进木头战役进度。
        delta = {"deposited": actual, "junk_deposited": junk_drop}
        if dropped:
            delta["junk"] = dropped
        if before_house is not None or after_house is not None:
            delta["warehouse_log_before"] = before_house
            delta["warehouse_log_after"] = after_house
        if (bag_drop > 0 and actual == 0 and junk_drop == 0
                and "log" in targets
                and before_house is not None and after_house is not None):
            return _res(
                False, "NO_TARGET",
                "背包读数减少 %s 但仓库未增长（%s→%s），不计入库" % (
                    bag_drop, before_house, after_house),
                True, delta=delta, t0=t0,
            )
        if actual > 0:
            reason = "入库圆木 %s" % actual
        elif junk_drop > 0:
            reason = "存入杂物 %s" % junk_drop
        else:
            reason = "背包没有减少"
        if actual > 0 and after_house is not None and before_house is not None:
            reason += "，仓库 log %s→%s" % (before_house, after_house)
        if dropped:
            reason += "，杂物 " + ",".join("%s-%s" % (k, v) for k, v in dropped.items())
        progressed = actual > 0 or junk_drop > 0
        return _res(
            progressed,
            "OK" if progressed else "NO_TARGET",
            reason,
            not progressed,
            delta=delta,
            t0=t0,
        )

    def withdraw(self, prefabs, snap=None, coords=None, **kwargs):
        """从仓库左栏取出。按 bag_key 10/11 切道具/食物页签，点格后复核背包增量。

        页签必须走 _verified_xy。左栏 5 列网格原点 (360, 225)，步长 130。
        """
        t0 = time.time()
        coords = coords if coords is not None else self.coords
        wanted = []
        for pref in prefabs or []:
            pref = str(pref or "")
            if pref and pref not in wanted:
                wanted.append(pref)
        if not wanted:
            return _res(False, "NO_TARGET", "没有要取出的物品", True, t0=t0)
        open_ok, open_xy = _verified_xy(coords, "warehouse_open")
        if not open_ok:
            return _res(
                False, "UNVERIFIED_COORDS",
                "warehouse_open 未验证，拒绝盲点取物", False, t0=t0,
            )
        if snap is None and self.read_full_fn:
            snap = self._full() or {}
        snap = snap or {}
        grouped = {10: [], 11: []}
        for it in snap.get("warehouse_items") or []:
            if not isinstance(it, dict):
                continue
            pref = str(it.get("prefab") or "")
            if pref not in wanted:
                continue
            try:
                bag_key = int(it.get("bag_key"))
                slot = int(it.get("slot"))
                num = int(it.get("num") or 0)
            except (TypeError, ValueError):
                continue
            if bag_key not in grouped or num <= 0:
                continue
            grouped[bag_key].append((slot, pref))
        if not grouped[10] and not grouped[11]:
            return _res(False, "NO_TARGET", "仓库里没有要取的物品", True, t0=t0)
        tab_for = {10: "warehouse_tab_props", 11: "warehouse_tab_food"}
        tab_xy = {}
        missing = []
        for bag_key, rows in grouped.items():
            if not rows:
                continue
            key = tab_for[bag_key]
            ok, xy = _verified_xy(coords, key)
            if not ok:
                missing.append(key)
            else:
                tab_xy[key] = xy
        if missing:
            return _res(
                False, "UNVERIFIED_COORDS",
                "仓库页签未验证，拒绝盲点: " + ",".join(missing),
                False, t0=t0,
            )
        before = {pref: _count(snap, pref) for pref in wanted}
        _tap(self.tap_fn, open_xy)
        self._pause()
        tapped = []
        for bag_key in (10, 11):
            rows = grouped[bag_key]
            if not rows:
                continue
            tab = tab_for[bag_key]
            _tap(self.tap_fn, tab_xy[tab])
            self._pause()
            tapped.append(("tab", tab, tab_xy[tab]))
            for slot, pref in rows:
                cell = self._warehouse_left_cell(slot)
                _tap(self.tap_fn, cell)
                self._pause()
                tapped.append(("slot", bag_key, slot, pref, cell))
        self._close_panels(coords)
        after_snap = self._full() if self.read_full_fn else None
        gained = {}
        if after_snap is not None:
            for pref in wanted:
                got = _count(after_snap, pref) - int(before.get(pref) or 0)
                if got > 0:
                    gained[pref] = got
            if not gained:
                return _res(
                    False, "NO_TARGET", "取出后背包没有增加", True,
                    delta={"tapped": tapped, "withdrawn": {}}, t0=t0,
                )
        else:
            for row in tapped:
                if row[0] != "slot":
                    continue
                gained[row[3]] = gained.get(row[3], 0) + 1
        return _res(
            True, "OK",
            "取出 " + ",".join("%s+%s" % (k, v) for k, v in gained.items()),
            False, delta={"withdrawn": gained, "tapped": tapped}, t0=t0,
        )

    def _warehouse_left_cell(self, slot):
        """仓库左栏 5 列。原点 (360, 225)，步长 130，和道具/食物页签无关。"""
        origin_x = int(getattr(self, "wh_origin_x", 360))
        origin_y = int(getattr(self, "wh_origin_y", 225))
        step_x = int(getattr(self, "wh_step_x", 130))
        step_y = int(getattr(self, "wh_step_y", 130))
        cols = int(getattr(self, "wh_cols", 5) or 5)
        col = int(slot) % cols
        row = int(slot) // cols
        return (origin_x + col * step_x, origin_y + row * step_y)

    def _hydrate_opened(self, snap, before, before_house, before_counts, targets):
        """打开仓库后再读一次。家园懒加载在开面板前往往只给半份存量。

        离线 mock 常把 read_full 排成前后两次。settle_s==0 时不多读，避免吃掉 after。
        """
        if self.tap_fn is None or not self.settle_s or not self.read_full_fn:
            return snap, before, before_house, before_counts
        opened = self._full()
        if not isinstance(opened, dict) or not opened:
            return snap, before, before_house, before_counts
        house = _warehouse_count(opened, "log")
        has_bag = (
            isinstance(opened.get("inventory_items"), list)
            or isinstance(opened.get("inventory"), dict)
        )
        if house is None and not has_bag and _log_of(opened) is None:
            return snap, before, before_house, before_counts
        if house is not None:
            before_house = house
        if has_bag:
            snap = opened
            before_counts = {p: _count(opened, p) for p in targets}
        got = _log_of(opened)
        if got is not None:
            before = got
        return snap, before, before_house, before_counts

    def _pause(self):
        if self.settle_s:
            time.sleep(self.settle_s)

    def _close_panels(self, coords):
        left_ok, left_xy = _verified_xy(coords, "warehouse_close_left")
        close_ok, close_xy = _verified_xy(coords, "panel_close")
        if left_ok:
            _tap(self.tap_fn, left_xy)
            self._pause()
            if close_ok:
                _tap(self.tap_fn, close_xy)
            return
        if self.close_fn:
            try:
                self.close_fn()
            except Exception:
                pass
            return
        if close_ok:
            _tap(self.tap_fn, close_xy)

    def _item_cells(self, snap, prefabs):
        wanted = [p for p in (prefabs or []) if p not in PROTECTED_PREFABS]
        if not wanted:
            return []
        want = set(wanted)
        cells = []
        for it in (snap or {}).get("inventory_items") or []:
            if not isinstance(it, dict):
                continue
            pref = it.get("prefab")
            if pref not in want or pref in PROTECTED_PREFABS:
                continue
            if it.get("bag_type") not in (None, 1, 2, 4):
                continue
            if it.get("slot") is None:
                continue
            try:
                slot = int(it["slot"])
                num = int(it.get("num") or it.get("count") or 0)
            except (TypeError, ValueError):
                continue
            if num <= 0:
                continue
            col = slot % self.cols
            row = slot // self.cols
            cells.append((int(self.origin_x + col * self.step_x), int(self.origin_y + row * self.step_y)))
        return cells

    def _surplus_cells(self, snap, keep_map):
        """受保护装备的多余格子。按耐久从高到低排，保留前 keep 个，其余点走。"""
        if not keep_map:
            return []
        cells = []
        for pref, keep in keep_map.items():
            rows = []
            for idx, it in enumerate(_main_bag_items(snap, pref)):
                try:
                    slot = int(it.get("slot"))
                except (TypeError, ValueError):
                    continue
                dur = _dur(it)
                # 耐久读不到的排最后（优先存掉）。同耐久按格子顺序，保证稳定。
                rank = -1.0 if dur is None else dur
                rows.append((rank, -idx, slot))
            rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
            for _rank, _idx, slot in rows[keep:]:
                col = slot % self.cols
                row = slot // self.cols
                cells.append((
                    int(self.origin_x + col * self.step_x),
                    int(self.origin_y + row * self.step_y),
                ))
        return cells

    def _log_cell(self, snap):
        cells = self._item_cells(snap, ["log"])
        return cells[0] if cells else None

    def _warehouse_xyz(self, snap):
        for u in (snap or {}).get("nearby") or []:
            if not isinstance(u, dict):
                continue
            pref = str(u.get("prefab") or "")
            if pref in ("home_stock", "warehouse", "home_warehouse") or "stock" in pref:
                if u.get("x") is None or u.get("z") is None:
                    continue
                return [u.get("x"), 0.0, u.get("z")]
        return None

    def _full(self):
        try:
            return self.read_full_fn()
        except Exception:
            return None


# 木板压原木的换算：1 木板 = 4 原木，每组叠 10 块 = 40 原木/格。
# 仓库 60 格里原本装 60×20=1200 根原木，压成木板后同格能装 2400 根等价，
# 这就是 Phase 7b 的 2 倍空间压缩；压板只在家园科学机器旁做。
LOGS_PER_BOARD = 4
BOARDS_PER_STACK = 10
# 至少留这么多原木不压：木甲 8 根、建筑 4~8 根，再加一点损耗余量。
COMPRESS_KEEP_LOGS = 40
# 家园仓库快没格时先压板腾空间：这么少空格已经塞不下下一趟原木。
COMPRESS_FREE_TRIGGER = 10


class CompressLogsSkill:
    """家园把仓库原木批量压成木板（2 倍空间压缩），绝不盲点。

    路径：配方 → 科技页 → 精炼 → 木板 → 数量 + → 建造。
    want = min(max_batch, (随身+仓库原木 - keep_logs) // 4)，留给木甲/建筑。
    坐标没 verified 一律 UNVERIFIED_COORDS；want<=0 直接 NO_TARGET 不开面板。
    settle_s>0 才等合成落袋（最多 min(30, want*1.8+2) 秒），看到 boards 涨够
    就提前收工；离线 settle_s==0 立即返回，单测不睡。
    """

    name = "compress_logs"

    def __init__(self, tap_fn=None, read_full_fn=None, read_inv_fn=None,
                 coords=None, settle_s=0.0, keep_logs=COMPRESS_KEEP_LOGS,
                 max_batch=BOARDS_PER_STACK):
        self.tap_fn = tap_fn
        self.read_full_fn = read_full_fn
        self.read_inv_fn = read_inv_fn
        self.coords = coords
        self.settle_s = settle_s
        self.keep_logs = keep_logs
        self.max_batch = max_batch

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        coords = kwargs.get("coords")
        if coords is None:
            coords = self.coords
        if not isinstance(snap, dict) or not snap:
            snap = self._full() or self._inv() or {}
        scene = snap.get("scene_kind")
        if scene != "home":
            return _res(
                False, "WRONG_SCENE",
                "木板只在家园压（当前 scene_kind=%s）" % scene,
                False, t0=t0,
            )
        keep = _int_val(kwargs.get("keep_logs"), self.keep_logs)
        keep = max(0, COMPRESS_KEEP_LOGS if keep is None else keep)
        batch = _int_val(kwargs.get("max_batch"), self.max_batch)
        batch = max(0, BOARDS_PER_STACK if batch is None else batch)
        total = self._available_logs(snap)
        want = min(batch, max(0, (total - keep) // LOGS_PER_BOARD))
        if want <= 0:
            return _res(
                False, "NO_TARGET",
                "可用原木 %s 根，保留 %s 根后不够压一块木板" % (total, keep),
                True, delta={"logs_available": total, "keep_logs": keep}, t0=t0,
            )
        keys = ["btn_craft", "craft_tab_science", "craft_cat_refine",
                "craft_slot_boards", "craft_confirm", "panel_close"]
        if want > 1:
            keys.append("craft_qty_plus")
        missing = [key for key in keys if not _verified_xy(coords, key)[0]]
        if missing:
            return _res(
                False, "UNVERIFIED_COORDS",
                "压板坐标未验证，拒绝盲点: " + ",".join(missing),
                False, t0=t0,
            )
        before_boards = _count(snap, "boards")
        # 页 → 子分类 → 木板格，每步都要等面板切过去再点下一个。
        for key in ("btn_craft", "craft_tab_science", "craft_cat_refine",
                    "craft_slot_boards"):
            _tap(self.tap_fn, _verified_xy(coords, key)[1])
            self._pause()
        if want > 1:
            plus_xy = _verified_xy(coords, "craft_qty_plus")[1]
            for _i in range(want - 1):
                _tap(self.tap_fn, plus_xy)
                self._tap_pause()
        _tap(self.tap_fn, _verified_xy(coords, "craft_confirm")[1])
        gained = self._wait_boards(want, before_boards) if self.settle_s else 0
        made = gained if gained > 0 else want
        _tap(self.tap_fn, _verified_xy(coords, "panel_close")[1])
        self._refresh_bag(coords)
        return _res(
            True, "OK",
            "压木板 %s 块（消耗原木 %s）" % (made, made * LOGS_PER_BOARD),
            False,
            delta={
                "boards_crafted": made,
                "logs_consumed": made * LOGS_PER_BOARD,
            },
            t0=t0,
        )

    @staticmethod
    def _available_logs(snap):
        """随身 + 仓库的原木总量。仓库没读到按 0 算，只压眼前确定的量。"""
        carried = _log_of(snap)
        if carried is None:
            carried = _count(snap, "log")
        house = _warehouse_count(snap, "log")
        return max(0, _int_val(carried, 0) or 0) + max(0, _int_val(house, 0) or 0)

    def _wait_boards(self, want, before):
        """等合成落袋：最多 min(30, want*1.8+2) 秒，boards 涨够就提前收工。"""
        try:
            timeout = min(30.0, float(want) * 1.8 + 2.0)
        except (TypeError, ValueError):
            timeout = 30.0
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                break
            time.sleep(min(float(self.settle_s), left))
            got = self._read_boards()
            if got is not None and got - before >= want:
                return got - before
        got = self._read_boards()
        if got is None:
            return 0
        return max(0, got - before)

    def _read_boards(self):
        """先读轻量背包（~0.55s），没有再退回全量。都读不到返回 None。"""
        for fn in (self.read_inv_fn, self.read_full_fn):
            if fn is None:
                continue
            try:
                snap = fn()
            except Exception:
                snap = None
            if isinstance(snap, dict) and snap:
                return _count(snap, "boards")
        return None

    def _refresh_bag(self, coords=None):
        """造完开合一次背包，逼 CInventory.itemLst 刷新出新木板。

        真机造完新件先进 slot 0，不刷新内存读不到；读不到就没法把木板存回仓库，
        会背着板子进沙盒。只在家园真机、btn_bag 与 panel_close 都 verified 时动，
        离线单测（tap_fn=None / DS_COORDS_NO_PROBE）一律跳过。
        """
        if self.tap_fn is None or os.environ.get("DS_COORDS_NO_PROBE"):
            return False
        coords = coords if coords is not None else self.coords
        bag_ok, bag_xy = _verified_xy(coords, "btn_bag")
        close_ok, close_xy = _verified_xy(coords, "panel_close")
        if not bag_ok or not close_ok:
            return False
        _tap(self.tap_fn, bag_xy)
        if self.settle_s:
            time.sleep(min(0.8, float(self.settle_s)))
        _tap(self.tap_fn, close_xy)
        if self.settle_s:
            time.sleep(min(0.4, float(self.settle_s)))
        return True

    def _full(self):
        if self.read_full_fn is None:
            return None
        try:
            return self.read_full_fn()
        except Exception:
            return None

    def _inv(self):
        if self.read_inv_fn is None:
            return None
        try:
            return self.read_inv_fn()
        except Exception:
            return None

    def _pause(self):
        if self.settle_s:
            time.sleep(float(self.settle_s))

    def _tap_pause(self):
        """连点数量 + 只留一帧让 UI 记数，不能每下都整段 settle。"""
        if self.settle_s:
            time.sleep(min(0.25, float(self.settle_s)))


class UpgradeWarehouseSkill:
    """家园仓库/家园升星。点了升级必须看到仓库容量上升，绝不假报成功。

    升级键只在仓库/家园之门旁边出现，有 move_skill 且 home_stock 还在 4 格外
    就先走过去再点。流程：升级键 → 建筑升级面板 → 确认 → 关闭红叉 → 重读全量。
    容量读数拿不到（面板懒加载/读失败）也按失败收，宁可下一轮再试。
    """

    name = "upgrade_warehouse"
    STOCK_PREFABS = ("home_stock", "warehouse", "home_warehouse")
    # 有些全量读会给升级结果标志；有这个就不用等仓库容量重新落盘。
    SUCCESS_FLAGS = ("warehouse_upgraded", "home_upgrade_ok", "upgrade_ok")

    def __init__(self, tap_fn=None, read_full_fn=None, move_skill=None,
                 coords=None, settle_s=0.0):
        self.tap_fn = tap_fn
        self.read_full_fn = read_full_fn
        self.move_skill = move_skill
        self.coords = coords
        self.settle_s = settle_s

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        coords = kwargs.get("coords")
        if coords is None:
            coords = self.coords
        if not isinstance(snap, dict) or not snap:
            snap = self._full() or {}
        scene = snap.get("scene_kind")
        if scene != "home":
            return _res(
                False, "WRONG_SCENE",
                "仓库升级只在家园（当前 scene_kind=%s）" % scene,
                False, t0=t0,
            )
        keys = ("btn_home_upgrade", "dlg_upgrade_confirm", "dlg_upgrade_close")
        missing = [key for key in keys if not _verified_xy(coords, key)[0]]
        if missing:
            return _res(
                False, "UNVERIFIED_COORDS",
                "仓库升级坐标未验证，拒绝盲点: " + ",".join(missing),
                False, t0=t0,
            )
        before = _int_val(snap.get("warehouse_capacity"))
        self._approach_stock(snap)
        _tap(self.tap_fn, _verified_xy(coords, "btn_home_upgrade")[1])
        # 建筑升级面板有 0.5~1s 弹出动画，确认键要等它铺开再点。
        self._pause(2.0)
        _tap(self.tap_fn, _verified_xy(coords, "dlg_upgrade_confirm")[1])
        self._pause()
        _tap(self.tap_fn, _verified_xy(coords, "dlg_upgrade_close")[1])
        after_snap = self._full()
        after = _int_val((after_snap or {}).get("warehouse_capacity"))
        delta = {}
        if before is not None:
            delta["warehouse_capacity_before"] = before
        if after is not None:
            delta["warehouse_capacity_after"] = after
        if before is not None and after is not None and after > before:
            return _res(
                True, "OK",
                "仓库升级成功：容量 %s→%s" % (before, after),
                False, delta=delta, t0=t0,
            )
        if self._success_flag(after_snap):
            return _res(
                True, "OK",
                "仓库升级面板回报成功（容量 %s→%s）" % (before, after),
                False, delta=delta, t0=t0,
            )
        return _res(
            False, "STUCK",
            "点了仓库升级但容量没有上升（%s→%s），不假报成功" % (before, after),
            False, delta=delta, t0=t0,
        )

    def _approach_stock(self, snap):
        """仓库/家园之门在 4 格外就先走过去，升级键只有靠近才出现。"""
        if self.move_skill is None:
            return None
        target = self._stock_xyz(snap)
        if target is None:
            return None
        dist = _xz_dist(_xyz_pos(snap.get("position")), target)
        if dist is not None and dist <= 4.0:
            return None
        return _walk(
            self.move_skill, snap.get("position"), target, arrive=3.5,
            pos_fn=self._pos_fn(snap.get("position")),
        )

    def _pos_fn(self, fallback):
        """走路途中重读坐标。全量读 ~3.6s，隔 1.5s 才刷一次，别把一步拖成整读。

        读不到就退回静态兜底：方向仍然对，最坏靠 max_steps 收尾。
        """
        if self.read_full_fn is None:
            return None
        cache = {"ts": 0.0, "pos": fallback}

        def fn():
            now = time.time()
            if now - cache["ts"] < 1.5:
                return cache["pos"]
            cache["ts"] = now
            snap = self._full()
            pos = snap.get("position") if isinstance(snap, dict) else None
            if isinstance(pos, (list, tuple)) and len(pos) >= 2:
                cache["pos"] = list(pos)
            return cache["pos"]

        return fn

    @classmethod
    def _stock_xyz(cls, snap):
        for unit in snap.get("nearby") or []:
            if not isinstance(unit, dict):
                continue
            pref = str(unit.get("prefab") or "")
            if pref not in cls.STOCK_PREFABS and "stock" not in pref:
                continue
            if unit.get("x") is None or unit.get("z") is None:
                continue
            return [unit.get("x"), 0.0, unit.get("z")]
        return None

    @classmethod
    def _success_flag(cls, snap):
        if not isinstance(snap, dict):
            return False
        return any(snap.get(key) is True for key in cls.SUCCESS_FLAGS)

    def _pause(self, scale=1.0):
        if self.settle_s:
            time.sleep(float(self.settle_s) * float(scale))

    def _full(self):
        if self.read_full_fn is None:
            return None
        try:
            return self.read_full_fn()
        except Exception:
            return None


class RecoverSkill:
    name = "rest_home"

    def __init__(self, tap_fn=None, read_fast_fn=None, read_full_fn=None,
                 move_skill=None, coords=None, wait_s=0.0, settle_s=0.0,
                 read_nearby_fn=None):
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        # 家园加载完快读可能长期停在 unknown：回城确认靠这一次单位读（~1.9s）。
        self.read_nearby_fn = read_nearby_fn
        self.move_skill = move_skill
        self.coords = coords
        self.wait_s = wait_s
        self.settle_s = float(settle_s or 0.0)

    def eat_recovery(self, stat, prefab, snap=None, **kwargs):
        t0 = time.time()
        import domain_kb as D
        info = D.get_food_info(prefab) if prefab else None
        if not info:
            return _res(False, "NO_TOOL", "不认识的食物 %s" % prefab, False, t0=t0)
        val = info.get(stat)
        if not isinstance(val, (int, float)) or val <= 0:
            return _res(
                False, "NO_TOOL",
                "拒绝食用 %s：%s=%s 不是正向恢复" % (prefab, stat, val),
                False, t0=t0,
            )
        san = info.get("sanity")
        if isinstance(san, (int, float)) and san < 0:
            return _res(
                False, "NO_TOOL",
                "拒绝食用 %s：理智 %s，生绿蘑菇这类负值不能吃" % (prefab, san),
                False, t0=t0,
            )
        hp = info.get("health")
        if isinstance(hp, (int, float)) and hp <= -10:
            return _res(
                False, "NO_TOOL",
                "拒绝食用 %s：单次掉血 %s，视为致命" % (prefab, hp),
                False, t0=t0,
            )
        if self.tap_fn:
            try:
                self.tap_fn("eat", prefab)
            except TypeError:
                self.tap_fn(prefab)
        return _res(True, "OK", "吃 %s，%s+%s" % (prefab, stat, val), False,
                    delta={stat: val, "prefab": prefab}, t0=t0)

    def rest_home(self, snap=None, **kwargs):
        t0 = time.time()
        if isinstance(snap, dict) and snap.get("scene_kind") == "sandbox":
            return _res(False, "WRONG_SCENE", "人在沙盒不能执行家园原地休息", False, t0=t0)
        if self.wait_s:
            time.sleep(self.wait_s)
        return _res(True, "OK", "家园≤5级原地等免费回满三维", False, t0=t0)

    def escape_home(self, snap=None, **kwargs):
        t0 = time.time()
        coords = self.coords
        # 有坐标表就必须两步都验证过。没注入坐标表时允许调用方自己的 tap_fn 走已验证按钮。
        if coords is not None:
            home_ok, home_xy = _verified_xy(coords, "btn_home_top")
            ok_ok, ok_xy = _verified_xy(coords, "dlg_leave_ok")
            if not home_ok or not ok_ok:
                return _res(
                    False, "UNVERIFIED_COORDS",
                    "回家或确认键未验证，拒绝盲点",
                    False, t0=t0,
                )
        else:
            home_xy = (1910, 60)
            ok_xy = (1426, 610)
        before = (snap or {}).get("position")
        before_zone = (snap or {}).get("zone_id")
        _tap(self.tap_fn, home_xy)
        if self.settle_s > 0:
            time.sleep(self.settle_s)
        _tap(self.tap_fn, ok_xy)
        if self.settle_s > 0:
            return self._wait_home(
                before, t0, before_zone=before_zone,
                home_xy=home_xy, ok_xy=ok_xy,
            )
        after = None
        if self.read_fast_fn:
            try:
                after_snap = self.read_fast_fn() or {}
            except Exception:
                after_snap = {}
            after = after_snap.get("position")
        if after is not None and before is not None and list(after) == list(before):
            return _res(False, "STUCK", "点了回家但坐标没变", True, t0=t0)
        return _res(True, "OK", "顶栏回家并确认", False, t0=t0)

    def _wait_home(self, before, t0, before_zone=None, home_xy=None, ok_xy=None):
        """真机加载要几十秒。离线 settle_s=0 不会进这里。

        快读读不到 nearby：回家过加载帧或大瞬移后 _fast_scene 会把场景清成
        "unknown" 并一直停在那里，等不到 "home"。所以要像 _wait_enter 那样，
        在加载/瞬移/换 zone/unknown 时补一次单位读确认（顺带提交感知场景）。
        """
        deadline = time.time() + 45.0
        last = {}
        saw_loading = False
        jumped = False
        poll_i = 0
        while True:
            if self.read_fast_fn:
                try:
                    last = self.read_fast_fn() or {}
                except Exception:
                    last = {}
            if not isinstance(last, dict):
                last = {}
            poll_i += 1
            # 回家读条途中死了：幽灵界面没有回家按钮，再等 45 秒纯属瞎耗。
            if _hp_of(last) is not None and _hp_of(last) <= 0:
                return _res(False, "STUCK", "回家途中玩家已死亡，停手等人工处理", True, t0=t0)
            if last.get("in_world") is not True:
                saw_loading = True
            dist = _xz_dist(_xyz_pos(before), _xyz_pos(last.get("position")))
            if dist is not None and dist > 25.0:
                jumped = True
            if self._home_confirmed(
                last, before, before_zone, saw_loading, poll_i, jumped,
            ):
                # 回城加载瞬间仓库列表可能还挂在主背包上。固定等 2.4 秒：
                # 旧实现 min(2.5, settle_s*2) 在 settle_s=0.6 时只剩 1.2s，
                # 家园淡入还没完成就点背包，主背包 slot 1..9 会懒加载漏读。
                time.sleep(2.4)
                # 家园主背包懒加载：不开合一次，CInventory.itemLst 可能只剩残缺快照。
                bag_ok, bag_xy = _verified_xy(self.coords, "btn_bag")
                close_ok, close_xy = _verified_xy(self.coords, "panel_close")
                if self.tap_fn and bag_ok and close_ok:
                    _tap(self.tap_fn, bag_xy)
                    time.sleep(0.8)
                    _tap(self.tap_fn, close_xy)
                    time.sleep(0.4)
                return _res(True, "OK", "顶栏回家并确认，已回到家园", False, t0=t0)
            # 真机首击常被 Android 顶部手势区吞掉：「是否确认离开世界？」没弹，
            # 只等 45 秒就是原地挨打。仍在沙盒活态且还没切图时，poll_i 3/6 各补
            # 一拍：先补确定（上一拍弹窗可能已开但确定点早了），再补回家 + 确定。
            hp_now = _hp_of(last)
            if (self.tap_fn and home_xy and ok_xy
                    and poll_i in (3, 6)
                    and not saw_loading and not jumped
                    and last.get("in_world") is True
                    and last.get("scene_kind") == "sandbox"
                    and (hp_now is None or hp_now > 0)):
                settle = float(self.settle_s or 0.0)
                _tap(self.tap_fn, ok_xy)
                time.sleep(min(0.4, max(0.0, settle)))
                probe = {}
                if self.read_fast_fn:
                    try:
                        probe = self.read_fast_fn() or {}
                    except Exception:
                        probe = {}
                if not isinstance(probe, dict):
                    probe = {}
                probe_hp = _hp_of(probe)
                left = (
                    probe.get("in_world") is not True
                    or probe.get("scene_kind") != "sandbox"
                    or (probe_hp is not None and probe_hp <= 0)
                )
                if not left:
                    _tap(self.tap_fn, home_xy)
                    time.sleep(max(0.8, settle))
                    _tap(self.tap_fn, ok_xy)
            if time.time() >= deadline:
                break
            time.sleep(2.0)
        return _res(False, "STUCK", "回家加载超时", True, t0=t0)

    def _home_confirmed(self, last, before=None, before_zone=None,
                        saw_loading=False, poll_i=0, jumped=False):
        """in_world 且快读已是家园，或加载/瞬移/zone 变化/unknown 后单位读确认。

        与 EnterSandboxSkill._sandbox_confirmed 对称：坐标差几格不算到家，
        单位读仍写着 sandbox（沙盒里只是跑了 >25 格还没切图）也必须返回 False。
        旧离线 stub 没有 scene_kind 字段，仍按位移 >1 格确认，保持兼容。
        """
        if not isinstance(last, dict) or last.get("in_world") is not True:
            return False
        scene = last.get("scene_kind")
        if scene == "home":
            return True
        if scene is None:
            moved = _xz_dist(_xyz_pos(before), _xyz_pos(last.get("position")))
            return moved is not None and moved > 1.0
        if not jumped:
            dist = _xz_dist(_xyz_pos(before), _xyz_pos(last.get("position")))
            jumped = dist is not None and dist > 25.0
        zone = last.get("zone_id")
        zone_changed = (
            before_zone is not None and zone is not None and zone != before_zone
        )
        periodic = poll_i > 0 and (poll_i % 3 == 0)
        if not (saw_loading or jumped or zone_changed or scene == "unknown" or periodic):
            return False
        full = self._confirm_read()
        if not isinstance(full, dict) or full.get("scene_kind") != "home":
            return False
        hp = _hp_of(full)
        return hp is None or hp > 0

    def _confirm_read(self):
        """优先轻量单位读（1.9s），没有就退回全量读。读崩了当没读到。"""
        for fn in (self.read_nearby_fn, self.read_full_fn):
            if not fn:
                continue
            try:
                got = fn()
            except Exception:
                got = None
            if isinstance(got, dict):
                return got
        return {}

    def execute(self, snap=None, **kwargs):
        stat = kwargs.get("stat")
        prefab = kwargs.get("prefab")
        if stat and prefab:
            return self.eat_recovery(stat, prefab, snap=snap)
        return self.rest_home(snap=snap)


class ClearPanelSkill:
    """关遮挡面板。overlay 若叠着 04:00 开服公告/签到弹窗，优先点各自内缩红叉。

    开服公告盖在《探险启程》之上，所以先点 popup_announcement_close，再点
    popup_daily_close。旧装配（只有 run_fn）行为不变：仍然走
    A.close_action_for(panel) → close_panel。真机装配会传 coords + grab_fn，
    抓一帧确认红叉真的在屏幕上才点，不盲点。
    """

    name = "clear_panel"

    def __init__(self, tap_fn=None, run_fn=None, coords=None, grab_fn=None,
                 daily_popup_fn=None, announcement_popup_fn=None):
        self.tap_fn = tap_fn
        self.run_fn = run_fn
        self.coords = coords
        # grab_fn 只在真机装配传入（hud_locator._screencap）。小脑自己不调 adb。
        self.grab_fn = grab_fn
        # 显式检测钩子优先（离线单测注入）。没有就用 grab_fn 抓帧交给 clock 判红叉。
        self.daily_popup_fn = daily_popup_fn
        self.announcement_popup_fn = announcement_popup_fn

    def _daily_popup_present(self):
        fn = self.daily_popup_fn
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return False
        if self.grab_fn is None:
            return False
        try:
            img = self.grab_fn()
        except Exception:
            return False
        if img is None:
            return False
        try:
            import clock
            return bool(clock.has_daily_popup_close_x(img))
        except Exception:
            return False

    def _announcement_popup_present(self):
        fn = self.announcement_popup_fn
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return False
        if self.grab_fn is None:
            return False
        try:
            img = self.grab_fn()
        except Exception:
            return False
        if img is None:
            return False
        try:
            import clock
            return bool(clock.has_announcement_popup_close_x(img))
        except Exception:
            return False

    def _daily_popup_xy(self, panel):
        """签到弹窗的已标定红叉。只有 overlay 且屏幕真检测到红叉才返回坐标。"""
        if panel != "overlay":
            return None
        ok, xy = _verified_xy(self.coords, "popup_daily_close")
        if not ok or xy is None:
            return None
        if not self._daily_popup_present():
            return None
        return xy

    def _announcement_popup_xy(self, panel):
        """开服公告的已标定红叉。只有 overlay 且屏幕真检测到红叉才返回坐标。"""
        if panel != "overlay":
            return None
        ok, xy = _verified_xy(self.coords, "popup_announcement_close")
        if not ok or xy is None:
            return None
        if not self._announcement_popup_present():
            return None
        return xy

    def execute(self, snap=None, panel=None, **kwargs):
        t0 = time.time()
        import actions as A
        panel = panel or kwargs.get("panel") or (snap or {}).get("panel")
        act = A.close_action_for(panel)
        if not act:
            return _res(
                False, "UNKNOWN_UI",
                "面板 %s 没有安全关闭动作，停手" % panel,
                False, t0=t0,
            )
        xy = self._announcement_popup_xy(panel)
        if xy is not None and self.tap_fn is not None:
            try:
                self.tap_fn(xy[0], xy[1])
            except TypeError:
                xy = None
            if xy is not None:
                return _res(
                    True, "OK",
                    "关闭 %s → popup_announcement_close" % panel,
                    False, next_panel=None, t0=t0,
                )
        xy = self._daily_popup_xy(panel)
        if xy is not None and self.tap_fn is not None:
            try:
                self.tap_fn(xy[0], xy[1])
            except TypeError:
                xy = None
            if xy is not None:
                return _res(
                    True, "OK",
                    "关闭 %s → popup_daily_close" % panel,
                    False, next_panel=None, t0=t0,
                )
        if self.run_fn:
            try:
                self.run_fn(act)
            except Exception as e:
                return _res(False, "UNKNOWN_UI", "关闭失败 %s" % type(e).__name__, False, t0=t0)
        elif self.tap_fn:
            try:
                self.tap_fn(act)
            except TypeError:
                self.tap_fn(act, None)
        return _res(True, "OK", "关闭 %s → %s" % (panel, act), False, next_panel=None, t0=t0)


_CRAFT_CN = {"axe": "斧子", "torch": "火把", "shovel": "铲子",
             "spear": "长矛", "armorwood": "木甲",
             "pickaxe": "鹤嘴锄", "researchlab": "科学机器",
             "campfire": "营火", "treasurechest": "木箱"}
CRAFT_RECIPES = {
    "axe": {"twigs": 1, "flint": 1},
    "torch": {"cutgrass": 2, "twigs": 2},
    "shovel": {"twigs": 2, "flint": 2},
    # 鹤嘴锄：树枝×2 + 燧石×2（2026-12-10 实机详情）。
    "pickaxe": {"twigs": 2, "flint": 2},
    # 长矛：树枝×2 + 草绳(草×3) + 燧石×1；木甲：原木×8 + 草×6。
    "spear": {"twigs": 2, "cutgrass": 3, "flint": 1},
    "armorwood": {"log": 8, "cutgrass": 6},
    # 科学机器：金块×1 + 原木×4 + 石头×4（2026-12-10 实机详情）。
    # 家园实机会自动从仓库扣料，判定时要把 warehouse 存量算进来。
    "researchlab": {"goldnugget": 1, "log": 4, "rocks": 4},
    # 营火：草×3 + 原木×2（2026-12-11 实机详情）。黑夜安全树林生火续砍用。
    "campfire": {"cutgrass": 3, "log": 2},
    # 木箱：木板×3（2026-12-11 实机详情 119/3）。家园可建多个，无单台幂等。
    "treasurechest": {"boards": 3},
}
# 历史任务单称这张表为 _CRAFT_COSTS。唯一事实来源仍是 CRAFT_RECIPES，别名只为旧引用。
_CRAFT_COSTS = CRAFT_RECIPES
_GATHER_NEAR = {
    "twigs": ("sapling", "twigs", "twiggy"),
    # 燧石只认 flint。rock/rock1/rock2 是挖矿，除非动作码 9（拾取）才算。
    "flint": ("flint",),
    "cutgrass": ("grass", "cutgrass"),
    # 野生胡萝卜：carrot / carrot_planted。种子、熟胡萝卜、巨型作物不算。
    "carrot": ("carrot",),
    # 便便只认去引擎前后缀后精确等于 poop / manure 的，poop_gun / redpoop 不算。
    "poop": ("poop", "manure"),
}
_GATHER_BAD = ("withered", "broken", "stump")
# 胡萝卜的禁配词：种子 / 熟食 / 巨型作物都是别的 prefab，不是能拔的野萝卜。
_CARROT_BAD = ("seed", "cook", "oversized")
_PICK_ACTIONS = (8, 9)


def _adapt_craft(got, prefab, t0):
    if isinstance(got, SB.SkillResult):
        return got
    if isinstance(got, dict):
        ok = bool(got.get("ok"))
        code = got.get("code") or ("OK" if ok else "NO_TOOL")
        return _res(
            ok, code, got.get("reason") or ("造 %s" % prefab), not ok,
            delta={prefab: 1} if ok else {}, t0=t0,
            next_panel=got.get("next_panel"),
        )
    return _res(False, "NO_TOOL", "制造 %s 没有返回" % prefab, True, t0=t0)


class CraftNamedSkill:
    """按配方名造一件。已验证的分类路径优先，不走未验证搜索。

    随身背包是 dict 时，料不够不开面板。造完若注入了 read_full_fn，
    背包+手上的数量没涨就不得报 OK。
    """

    def __init__(self, name, prefab, craft_skill=None, craft_fn=None, cn=None,
                 coords=None, tap_fn=None, read_full_fn=None):
        self.name = name
        self.prefab = prefab
        self.cn = cn or _CRAFT_CN.get(prefab, prefab)
        self.craft_skill = craft_skill
        self.craft_fn = craft_fn
        self.coords = coords
        self.tap_fn = tap_fn
        self.read_full_fn = read_full_fn

    def _category_path(self, scene_kind=None):
        path = _craft_path(self.prefab, scene_kind)
        if not path:
            return None
        if not all(_verified_xy(self.coords, key)[0] for key in path):
            return None
        return path

    def _short_material(self, snap):
        """有背包字典才拦。没传 inventory 的离线 mock 保持旧路径。"""
        if not isinstance(snap, dict):
            return None
        if not isinstance(snap.get("inventory"), dict):
            return None
        recipe = CRAFT_RECIPES.get(self.prefab)
        if not recipe:
            return None
        home = snap.get("scene_kind") == "home"
        # 家园实机造木甲/科学机器会自动从仓库扣料（2026-12-09/10 实机验证），
        # 仓库里的同名材料要算进可用量。其它配方仍然只看背包。
        warehouse_mats = ()
        if self.prefab == "armorwood":
            warehouse_mats = ("log",)
        elif self.prefab == "researchlab":
            warehouse_mats = ("log", "rocks", "goldnugget")
        for mat, need in recipe.items():
            have = _count(snap, mat)
            if home and mat in warehouse_mats:
                if isinstance(snap.get("warehouse"), dict):
                    have += _warehouse_count(snap, mat) or 0
                else:
                    # 刚回城还没点开仓库：warehouse 是懒加载的 None，存量未知，
                    # 不能当成 0 把配方提前拦死。交给制作面板直接拉仓库，
                    # 按钮真灰了会自然失败并收起面板，比裸奔出门安全。
                    continue
            try:
                need_n = int(need)
            except (TypeError, ValueError):
                need_n = need
            if have < need_n:
                return mat, have, need_n
        return None

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        short = self._short_material(snap)
        if short:
            mat, have, need = short
            return _res(
                False, "NO_MATERIAL",
                "缺少原料 %s(%s/%s)，无法造 %s" % (mat, have, need, self.prefab),
                True, t0=t0,
            )
        result = self._craft(snap, t0)
        return self._confirm_owned(snap, result, t0)

    def _craft(self, snap, t0):
        scene = snap.get("scene_kind") if isinstance(snap, dict) else None
        path = self._category_path(scene)
        if path and self.craft_skill is not None and hasattr(self.craft_skill, "execute"):
            tab, cat, slot = path
            try:
                got = self.craft_skill.execute(
                    self.prefab, self.cn, strategy="category",
                    tab_key=tab, cat_key=cat, slot_key=slot,
                )
            except TypeError:
                got = self.craft_skill.execute(self.prefab, self.cn)
            return self._close_if_craft(_adapt_craft(got, self.prefab, t0))
        if self.craft_fn:
            got = _invoke_craft_fn(self.craft_fn, self.prefab, snap)
            return self._close_if_craft(_adapt_craft(got, self.prefab, t0))
        if self.craft_skill is not None and hasattr(self.craft_skill, "execute"):
            # 没有已验证分类路径时不默认 search。
            return _res(False, "NO_TOOL", "分类坐标未验证，拒绝搜索制作 %s" % self.prefab, True, t0=t0)
        return _res(False, "NO_TOOL", "没有接入制造 %s" % self.prefab, True, t0=t0)

    def _confirm_owned(self, snap, result, t0):
        """点了建造之后，背包+身上没多出这件，就不能报 OK。

        真机（self.tap_fn 非空且没开 DS_COORDS_NO_PROBE）先等 1.2s 建造动画落袋：
        点完建造到内存 CInventory.itemLst 写进新件之间有延迟，立刻 recount() 会读到
        旧数量，把「明明造进了包」误报成失败。离线单测不睡，保持秒级。
        家园实机造完不会立刻刷新主背包：新件已经进了 slot 0，但要开合一次背包内存里
        才读得到。首次 after<=before 时按实机手法补一次开合 + 重读。
        """
        if not isinstance(result, SB.SkillResult) or not result.ok:
            return result
        if not self.read_full_fn:
            return result
        if not isinstance((snap or {}).get("inventory"), dict):
            return result

        def recount():
            try:
                got = self.read_full_fn() or {}
            except Exception:
                got = {}
            if not isinstance(got, dict):
                got = {}
            return _owns_count(got, self.prefab)

        if self.tap_fn is not None and not os.environ.get("DS_COORDS_NO_PROBE"):
            # 建造动画约 1.2s 才把新件写进背包内存。
            time.sleep(1.2)
        before = _owns_count(snap, self.prefab)
        after = recount()
        if after <= before and self._open_bag_refresh(snap):
            after = recount()
        if after <= before:
            return _res(
                False, "NO_TOOL",
                "点了建造但背包 %s 未增加" % self.prefab,
                True, delta={}, next_panel=result.next_panel, t0=t0,
            )
        return _res(
            True, "OK",
            result.reason or ("造 %s" % self.cn),
            False,
            delta={self.prefab: after - before},
            next_panel=result.next_panel,
            t0=t0,
        )

    def _open_bag_refresh(self, snap):
        """家园/沙盒开合一次背包，逼 CInventory.itemLst 刷新。不可用（离线无坐标）返回 False。

        实机在沙盒现场造斧也会落进主背包懒槽：没开合前 itemLst 读不到新斧，
        会误报 NO_TOOL 并浪费燧石重造。家园回城同理，两地都要能补这一次开合。
        """
        scene = snap.get("scene_kind") if isinstance(snap, dict) else None
        if scene not in ("home", "sandbox") or self.tap_fn is None:
            return False
        bag_ok, bag_xy = _verified_xy(self.coords, "btn_bag")
        close_ok, close_xy = _verified_xy(self.coords, "panel_close")
        if not bag_ok or not close_ok:
            return False
        offline = bool(os.environ.get("DS_COORDS_NO_PROBE"))
        _tap(self.tap_fn, bag_xy)
        if not offline:
            time.sleep(0.8)
        _tap(self.tap_fn, close_xy)
        if not offline:
            time.sleep(0.4)
        return True

    def _close_if_craft(self, result):
        """造成功还是造失败都要收面板。

        残留的 craft 面板会挡住下一个宏（存仓/换装都要先点背包），所以这里
        不看 result.ok：只要 next_panel 还是 craft、红叉已验证、有 tap_fn 就点掉。
        离线单测没有 tap_fn 或坐标未验证时安全跳过。
        """
        if not isinstance(result, SB.SkillResult) or result.next_panel != "craft":
            return result
        ok, xy = _verified_xy(self.coords, "panel_close")
        if ok and self.tap_fn:
            _tap(self.tap_fn, xy)
            result.next_panel = None
        return result


# 科学机器的建造材料。CRAFT_RECIPES 是唯一事实来源；这里只给表外 prefab 兜底。
BUILD_RECIPE_FALLBACK = {"goldnugget": 1, "log": 4, "rocks": 4}


def _paeth(a, b, c):
    """PNG Paeth 预测。a/b/c 都是已经还原过的邻像素。"""
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _png_rgb_rows(png_bytes):
    """标准库解 8-bit 非隔行 PNG，返回 (w, h, [row_rgb_bytes])。失败返回 None。

    只认 RGB / RGBA。滤镜 0–4 都还原。不依赖 PIL，真机 grab_fn 的 screencap -p 能直接吃。
    """
    if not isinstance(png_bytes, (bytes, bytearray)):
        return None
    data = bytes(png_bytes)
    sig = b"\x89PNG\r\n\x1a\n"
    if len(data) < 8 or data[:8] != sig:
        return None
    pos = 8
    width = height = None
    color_type = None
    idat = []
    while pos + 8 <= len(data):
        try:
            length = struct.unpack(">I", data[pos:pos + 4])[0]
        except struct.error:
            return None
        ctype = data[pos + 4:pos + 8]
        pos += 8
        if length < 0 or pos + length + 4 > len(data):
            return None
        chunk = data[pos:pos + length]
        pos += length + 4
        if ctype == b"IHDR":
            if length < 13:
                return None
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(
                ">IIBBBBB", chunk[:13],
            )
            if comp != 0 or filt != 0 or interlace != 0:
                return None
            if bit_depth != 8 or color_type not in (2, 6):
                return None
            if not width or not height or width > 8000 or height > 8000:
                return None
        elif ctype == b"IDAT":
            idat.append(chunk)
        elif ctype == b"IEND":
            break
    if not width or not height or not idat or color_type not in (2, 6):
        return None
    try:
        raw = zlib.decompress(b"".join(idat))
    except Exception:
        return None
    bpp = 3 if color_type == 2 else 4
    stride = width * bpp
    if len(raw) < height * (stride + 1):
        return None
    rows = []
    prev = bytearray(stride)
    offset = 0
    for _y in range(height):
        ftype = raw[offset]
        offset += 1
        cur = bytearray(raw[offset:offset + stride])
        offset += stride
        if ftype == 1:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + left) & 255
        elif ftype == 2:
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) // 2)) & 255
        elif ftype == 4:
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + _paeth(a, b, c)) & 255
        elif ftype != 0:
            return None
        prev = cur
        if bpp == 3:
            rows.append(cur)
        else:
            rgb = bytearray(width * 3)
            for x in range(width):
                rgb[x * 3] = cur[x * 4]
                rgb[x * 3 + 1] = cur[x * 4 + 1]
                rgb[x * 3 + 2] = cur[x * 4 + 2]
            rows.append(rgb)
    return width, height, rows


def _cluster_xy(points, radius):
    """把采样点按半径并成簇。返回 [(points, cx, cy), ...]。单点噪音丢掉。"""
    if not points:
        return []
    r2 = float(radius) * float(radius)
    clusters = []
    for x, y in points:
        placed = False
        for cl in clusters:
            n = len(cl)
            mx = sum(p[0] for p in cl) / n
            my = sum(p[1] for p in cl) / n
            if (x - mx) * (x - mx) + (y - my) * (y - my) <= r2:
                cl.append((x, y))
                placed = True
                break
        if not placed:
            clusters.append([(x, y)])
    out = []
    for cl in clusters:
        if len(cl) < 2:
            continue
        n = float(len(cl))
        out.append((cl, sum(p[0] for p in cl) / n, sum(p[1] for p in cl) / n))
    return out


def _grey_check_centroid(rows, width, cx, cy, scale, y0, y1, step):
    """在红叉右侧局部窗口找灰色不可点的 ✓。返回 (gx, gy) 或 None。

    落点被树/建筑挡住时，右侧 ✓ 是低饱和中性灰、且不可点。判定：
    max(R,G,B)-min(R,G,B) <= 30 且 110 <= 平均亮度 <= 220（全黑背景天然被亮度下限挡掉），
    这些像素还要凑成一块按钮尺度（非零星噪点）的簇，且与红叉同一行。
    """
    dx_lo = 90.0 * scale
    dx_hi = 220.0 * scale
    dy_max = 45.0 * scale
    min_extent = max(8.0, float(step) * 2.5)
    scan = 1 if width < 800 else 2
    wx0 = max(0, int(round(cx + dx_lo)))
    wx1 = min(width - 1, int(round(cx + dx_hi)))
    wy0 = max(y0, int(round(cy - dy_max)))
    wy1 = min(y1 - 1, int(round(cy + dy_max)))
    if wx1 <= wx0 or wy1 <= wy0:
        return None
    greys = []
    for y in range(wy0, wy1 + 1, scan):
        row = rows[y]
        for x in range(wx0, wx1 + 1, scan):
            i = x * 3
            r = row[i]
            g = row[i + 1]
            b = row[i + 2]
            hi = max(r, g, b)
            lo = min(r, g, b)
            if hi - lo > 30:
                continue
            if not (110 <= (r + g + b) // 3 <= 220):
                continue
            greys.append((x, y))
    if len(greys) < max(8, scan * 3):
        return None
    grey_radius = max(12, int(min_extent * 1.5))
    best = None
    best_score = -1
    for gpts, gx, gy in _cluster_xy(greys, grey_radius):
        if abs(gy - cy) > dy_max:
            continue
        if gx - cx < dx_lo or gx - cx > dx_hi:
            continue
        if len(gpts) < max(8, scan * 3):
            continue
        xs = [p[0] for p in gpts]
        ys = [p[1] for p in gpts]
        if (max(xs) - min(xs)) < min_extent * 0.6:
            continue
        if (max(ys) - min(ys)) < min_extent * 0.6:
            continue
        score = len(gpts)
        if score > best_score:
            best_score = score
            best = (int(round(gx)), int(round(gy)))
    return best


def _find_placement_buttons(png_bytes):
    """在屏幕下半区找浮动按钮，找不到返回 None，绝不猜坐标。

    优先旧逻辑「亮红 X + 右侧亮绿 ✓」：
    红 R > 165 且比 G/B 都高出 55；绿在同一行右侧 90..220px：
    G > 135 且 G-R > 30、G-B > 45。命中返回质心
    {"cancel": (cx, cy), "confirm": (gx, gy)}。

    落点被树/建筑挡住时右侧 ✓ 是灰色不可点，找不到绿勾就退回兜底：
    亮红簇面积够按钮尺度，且其右侧 90..220px（按 2400 宽等比缩放）、同一行
    |y-cy| <= 45px 的窗口里有一块中性灰 ✓ 像素。命中返回
    {"cancel": (cx, cy), "confirm": None, "blocked": True}，调用方据此点红叉取消。
    """
    decoded = _png_rgb_rows(png_bytes)
    if not decoded:
        return None
    width, height, rows = decoded
    if width < 16 or height < 16:
        return None
    y0 = int(height * 0.50)
    y1 = int(height * 0.97)
    if y1 <= y0:
        return None
    # 小合成图用密步长，别把 16px 色块踩空；真机 2400 宽用 4px 步长就够。
    step = 2 if width < 800 else 4
    reds = []
    greens = []
    for y in range(y0, y1, step):
        row = rows[y]
        for x in range(0, width, step):
            i = x * 3
            r = row[i]
            g = row[i + 1]
            b = row[i + 2]
            if r > 165 and (r - g) > 55 and (r - b) > 55:
                reds.append((x, y))
            elif g > 135 and (g - r) > 30 and (g - b) > 45:
                greens.append((x, y))
    if not reds:
        return None
    radius = max(18, step * 8)
    red_clusters = _cluster_xy(reds, radius)
    green_clusters = _cluster_xy(greens, radius) if greens else []
    best = None
    best_score = -1
    for _rp, cx, cy in red_clusters:
        for gp, gx, gy in green_clusters:
            dx = gx - cx
            if dx < 90.0 or dx > 220.0:
                continue
            if abs(gy - cy) > 40.0:
                continue
            score = len(gp)
            if score > best_score:
                best_score = score
                best = {
                    "cancel": (int(round(cx)), int(round(cy))),
                    "confirm": (int(round(gx)), int(round(gy))),
                }
    if best is not None:
        return best
    # 没有绿勾：可能是落点被挡，右侧 ✓ 变灰不可点。红叉本身必须够大，
    # 不能拿零星红色噪点当按钮。
    scale = max(0.05, float(width) / 2400.0)
    min_extent = max(8.0, float(step) * 2.5)
    best = None
    best_score = -1
    for rp, cx, cy in red_clusters:
        if len(rp) < 4:
            continue
        xs = [p[0] for p in rp]
        ys = [p[1] for p in rp]
        if (max(xs) - min(xs)) < min_extent:
            continue
        if (max(ys) - min(ys)) < min_extent:
            continue
        grey = _grey_check_centroid(rows, width, cx, cy, scale, y0, y1, step)
        if grey is None:
            continue
        score = len(rp)
        if score > best_score:
            best_score = score
            best = {
                "cancel": (int(round(cx)), int(round(cy))),
                "confirm": None,
                "blocked": True,
            }
    return best


class PlaceBuildingSkill:
    """造建筑并放置。默认科学机器 researchlab（金块1+原木4+石头4）。

    科学机器：附近已有科学机器/炼金引擎就直接成功，不重复花材料（原行为不变）。
    营火 campfire：沙盒内 allow_sandbox=True 走 craft_tab_fire_sandbox 配方页，
    6 格内已有活营火/石头营火时幂等；放置确认用 btn_place_confirm，
    验收 nearby 出现 campfire 且距玩家 <= 6.5 格。
    木箱 treasurechest：只在家园造，放置确认用 btn_home_place_confirm，
    验收 nearby 里 treasurechest 数量 +1；允许建多个，不做单台幂等拦截。
    放置键必须 verified。首次落点被占（如传送门）时挪 3.5 格重试一次，
    仍不生成就点对应的取消键退出放置态，绝不连续空点确认键。
    """

    name = "place_building"

    def __init__(self, craft_skill=None, move_skill=None, tap_fn=None,
                 read_full_fn=None, coords=None, prefab="researchlab",
                 cn=None, allow_sandbox=False, place_settle_s=1.5,
                 shift=(3.5, 3.5), grab_fn=None):
        self.craft_skill = craft_skill
        self.move_skill = move_skill
        self.tap_fn = tap_fn
        self.read_full_fn = read_full_fn
        self.coords = coords
        self.grab_fn = grab_fn
        self.prefab = prefab or "researchlab"
        self.cn = cn or _CRAFT_CN.get(self.prefab, self.prefab)
        self.allow_sandbox = bool(allow_sandbox)
        try:
            self.place_settle_s = max(0.0, float(place_settle_s or 0.0))
        except (TypeError, ValueError):
            self.place_settle_s = 1.5
        try:
            self.shift = (float(shift[0]), float(shift[1]))
        except (TypeError, ValueError, IndexError):
            self.shift = (3.5, 3.5)

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        if not isinstance(snap, dict):
            snap = self._full() or {}
        prefab = kwargs.get("prefab") or self.prefab
        if kwargs.get("cn"):
            cn = kwargs.get("cn")
        elif prefab == self.prefab:
            cn = self.cn
        else:
            cn = _CRAFT_CN.get(prefab) or prefab
        allow_sandbox = bool(kwargs.get("allow_sandbox", self.allow_sandbox))
        scene = snap.get("scene_kind")
        # 幂等只对科学机器：researchlab/researchlab2 造过一台就不再花材料。
        # 营火只在 6 格内已有活火时幂等；木箱允许建多个，绝不拦截。
        if prefab in ("researchlab", "researchlab2"):
            import domain_kb as D
            if any(D.is_science_machine(u) for u in snap.get("nearby") or []):
                return _res(
                    True, "OK", "科学机器已存在", False,
                    delta={"already_built": 1}, t0=t0,
                )
        elif prefab == "campfire":
            near = campfire_near(snap, CAMPFIRE_SAFE_DIST)
            if near is not None:
                return _res(
                    True, "OK", "营火已在 %.1f 格内" % near[1], False,
                    delta={"already_built": 1}, t0=t0,
                )
        if prefab == "treasurechest":
            if scene != "home":
                return _res(
                    False, "WRONG_SCENE",
                    "木箱只在家园造（当前 scene_kind=%s）" % scene,
                    True, t0=t0,
                )
        elif scene != "home" and not allow_sandbox:
            if prefab in ("researchlab", "researchlab2"):
                why = "科学机器只在家园造（当前 scene_kind=%s）" % scene
            else:
                why = "%s 只在家园造（当前 scene_kind=%s）" % (cn, scene)
            return _res(False, "WRONG_SCENE", why, True, t0=t0)
        # 家园放置态的浮动 ✓/X 在建筑脚下（比沙盒营火那对高出 114px），
        # 只有坐标表注册了 btn_home_place_* 才用家园键；老 mock 只配了
        # btn_place_* 时回退兼容。家园键显式存在但未验证则拒绝，不盲点回退。
        confirm_key, cancel_key = "btn_place_confirm", "btn_place_cancel"
        home_keys = (
            _coord_registered(self.coords, "btn_home_place_confirm")
            or _coord_registered(self.coords, "btn_home_place_cancel")
        )
        if prefab == "treasurechest" and scene == "home" and not home_keys:
            # 家园木箱优先家园放置键；只有老 mock 连 btn_place_* 都没配时才回退。
            home_keys = not (
                _coord_registered(self.coords, "btn_place_confirm")
                or _coord_registered(self.coords, "btn_place_cancel")
            )
        if scene == "home" and home_keys:
            confirm_key = "btn_home_place_confirm"
            cancel_key = "btn_home_place_cancel"
        confirm_ok, confirm_xy = _verified_xy(self.coords, confirm_key)
        cancel_ok, cancel_xy = _verified_xy(self.coords, cancel_key)
        if not confirm_ok or not cancel_ok:
            missing = []
            if not confirm_ok:
                missing.append(confirm_key)
            if not cancel_ok:
                missing.append(cancel_key)
            return _res(
                False, "UNVERIFIED_COORDS",
                "放置键未验证，拒绝盲点: " + ",".join(missing),
                False, t0=t0,
            )
        short = self._short_material(snap, prefab)
        if short:
            mat, have, need = short
            return _res(
                False, "NO_TOOL",
                "缺少原料 %s(%s/%s)，无法造 %s" % (mat, have, need, cn),
                True, t0=t0,
            )
        path = _craft_path(prefab, scene if scene else "home")
        if not path:
            return _res(
                False, "NO_TOOL",
                "%s 没有已验证的分类制作路径" % prefab,
                True, t0=t0,
            )
        craft = self.craft_skill
        if craft is None or not hasattr(craft, "execute"):
            return _res(
                False, "NO_TOOL", "没有接入 CraftSkill，无法造 %s" % cn,
                True, t0=t0,
            )
        tab, cat, slot = path
        # 放置态会生成预览幽灵实体：落点被挡时 nearby 也能读到 researchlab，
        # 但材料没扣。先记下配方原料基线与同类建筑基线，确认时必须看到
        # 至少一种原料减少（木箱还要求 nearby 数量 +1）。
        before_totals = self._material_totals(snap, prefab)
        before_count = self._built_count(snap, prefab)
        try:
            got = craft.execute(
                prefab, cn, strategy="category",
                tab_key=tab, cat_key=cat, slot_key=slot, is_building=True,
            )
        except TypeError:
            got = craft.execute(prefab, cn)
        next_panel = (
            got.get("next_panel") if isinstance(got, dict)
            else getattr(got, "next_panel", None)
        )
        if not _ok_of(got) or next_panel != "placing":
            reason = (
                got.get("reason") if isinstance(got, dict)
                else getattr(got, "reason", None)
            )
            code = (
                got.get("code") if isinstance(got, dict)
                else getattr(got, "code", None)
            )
            return _res(
                False, code or "NO_TOOL",
                reason or "制造 %s 未进入放置态" % cn,
                True, next_panel=next_panel, t0=t0,
            )

        # 落点被树/建筑挡住时右侧 ✓ 是灰色不可点，点确认纯属空拍。
        # 先抓一帧（离线无 grab_fn 时为 None，老路径不变）；明确 blocked=True
        # 才跳过首拍确认，直接走挪位重试或干脆取消退出放置态。
        found = self._scan_place_buttons()
        blocked = isinstance(found, dict) and bool(found.get("blocked"))
        after = None
        confirmed_tap = False
        if not blocked:
            _tap(self.tap_fn, self._xy_of(found, "confirm", confirm_xy))
            confirmed_tap = True
            after = self._read_after_confirm()
            if self._is_confirmed_placed(after, before_totals, prefab, before_count):
                return _res(
                    True, "OK", "%s已放置" % cn, False,
                    delta={prefab: 1}, t0=t0,
                )
        if self.move_skill is not None:
            base = (after or {}).get("position") or snap.get("position")
            dest = self._shift_dest(base)
            if dest is not None:
                _walk(self.move_skill, base, dest, arrive=0.6)
                if confirmed_tap:
                    _tap(self.tap_fn, self._live_place_xy("confirm", confirm_xy))
                    after = self._read_after_confirm()
                    if self._is_confirmed_placed(after, before_totals, prefab, before_count):
                        return _res(
                            True, "OK", "%s已放置（挪位后）" % cn, False,
                            delta={prefab: 1}, t0=t0,
                        )
                else:
                    # blocked 态先挪位再看一眼：还是灰勾就别再空点确认了。
                    moved = self._scan_place_buttons()
                    if isinstance(moved, dict) and moved.get("blocked"):
                        self._cancel_placement(cancel_xy)
                        return _res(
                            False, "BLOCKED",
                            "%s落点被挡（灰勾不可放），挪位后仍不可放，已取消放置" % cn,
                            True, delta={prefab: 0}, t0=t0,
                        )
                    _tap(self.tap_fn, self._xy_of(moved, "confirm", confirm_xy))
                    after = self._read_after_confirm()
                    if self._is_confirmed_placed(after, before_totals, prefab, before_count):
                        return _res(
                            True, "OK", "%s已放置（挪位后）" % cn, False,
                            delta={prefab: 1}, t0=t0,
                        )
        if blocked:
            # 首拍就没点确认：直接点活红叉退出放置态，别留在预览里白等。
            self._cancel_placement(cancel_xy)
            return _res(
                False, "BLOCKED",
                "%s落点被挡（灰勾不可放），已取消放置" % cn,
                True, delta={prefab: 0}, t0=t0,
            )
        if after is None:
            # 读不到落地快照就既不能报成功、也不能盲点取消（可能已经建好）。
            return _res(
                False, "UNVERIFIED",
                "放置后读不到快照，无法核验%s；未点取消" % cn,
                True, t0=t0,
            )
        # 落点被传送门/建筑占住，确认键不会建出东西。点取消退出 placing 态，
        # 别把玩家留在放置模式里空点。红叉会跟着建筑幽灵漂，优先点活坐标。
        self._cancel_placement(cancel_xy)
        return _res(
            False, "BLOCKED",
            "%s未生成（落点可能被传送门挡住），已取消放置" % cn,
            True, delta={prefab: 0}, t0=t0,
        )

    def _scan_place_buttons(self):
        """抓一帧找浮动红叉/绿勾。没有 grab_fn 或解不开就 None，调用方回退静态坐标。"""
        fn = self.grab_fn
        if not callable(fn):
            return None
        try:
            raw = fn()
        except Exception:
            return None
        if isinstance(raw, bytearray):
            raw = bytes(raw)
        if not isinstance(raw, bytes) or not raw:
            return None
        try:
            return _find_placement_buttons(raw)
        except Exception:
            return None

    def _live_place_xy(self, kind, fallback):
        return self._xy_of(self._scan_place_buttons(), kind, fallback)

    @staticmethod
    def _xy_of(found, kind, fallback):
        """从一帧扫描结果取活坐标；缺项/非法就回退静态坐标。"""
        if isinstance(found, dict):
            xy = found.get(kind)
            if isinstance(xy, (tuple, list)) and len(xy) >= 2:
                try:
                    return (int(xy[0]), int(xy[1]))
                except (TypeError, ValueError):
                    pass
        return fallback

    def _cancel_placement(self, cancel_xy):
        """点活红叉（找不到才用静态坐标），再关掉退回来的制作栏。"""
        _tap(self.tap_fn, self._live_place_xy("cancel", cancel_xy))
        if self.place_settle_s > 0:
            time.sleep(min(0.6, self.place_settle_s))
        close_ok, close_xy = _verified_xy(self.coords, "panel_close")
        if close_ok and close_xy:
            _tap(self.tap_fn, close_xy)

    def _short_material(self, snap, prefab):
        """材料不够就不开面板。家园把仓库存量也算进来（实机自动扣仓库）。"""
        recipe = CRAFT_RECIPES.get(prefab) or BUILD_RECIPE_FALLBACK
        home = snap.get("scene_kind") == "home"
        for mat, need in recipe.items():
            have = _count(snap, mat)
            if home:
                if isinstance(snap.get("warehouse"), dict):
                    have += _warehouse_count(snap, mat) or 0
                else:
                    # 仓库懒加载成 None：存量未知，交给真机面板判料，不能提前拦死。
                    continue
            try:
                need_n = int(need)
            except (TypeError, ValueError):
                need_n = need
            if have < need_n:
                return mat, have, need_n
        return None

    def _read_after_confirm(self):
        """放置后重读。真机等 1.5s 让建筑落地；离线单测不睡。"""
        if (self.place_settle_s and self.tap_fn is not None
                and not os.environ.get("DS_COORDS_NO_PROBE")):
            time.sleep(self.place_settle_s)
        return self._full()

    def _material_totals(self, snap, prefab):
        """配方各原料的「背包 / 背包+仓库」基线。仓库不是 dict 时总量记 None。"""
        recipe = CRAFT_RECIPES.get(prefab) or BUILD_RECIPE_FALLBACK
        house = snap.get("warehouse") if isinstance(snap, dict) else None
        out = {}
        for mat in recipe:
            bag = _count(snap, mat)
            total = None
            if isinstance(house, dict):
                in_house = _warehouse_count(snap, mat)
                if in_house is not None:
                    total = bag + in_house
            out[mat] = {"bag": bag, "total": total}
        return out

    def _is_confirmed_placed(self, after, before_totals, prefab,
                            before_count=None):
        """真落地核验：只看 nearby 会把放置状态的预览幽灵当成已建成。

        放置确认键落点被挡/没成交时，预览实体仍在 nearby 里，但配方材料
        一分没扣（实机 Cycle 12 的假阳性）。所以有真实背包字典时要求至少
        一种配方原料减少才算落地，否则按未成交处理走挪位重试/取消闭环。
        旧轻量单测 mock 不带 inventory 键，沿用 _has_building 保持兼容。
        木箱允许建多个：另要求 nearby 里 treasurechest 数量比放置前 +1。
        """
        if not self._has_building(after, prefab):
            return False
        if prefab == "treasurechest" and before_count is not None:
            if self._built_count(after, prefab) < int(before_count) + 1:
                return False
        inv = after.get("inventory") if isinstance(after, dict) else None
        if not isinstance(inv, dict) or not before_totals:
            return True
        after_totals = self._material_totals(after, prefab)
        for mat, before in before_totals.items():
            now = after_totals.get(mat)
            if not isinstance(before, dict) or not isinstance(now, dict):
                continue
            if now.get("bag", 0) < before.get("bag", 0):
                return True
            # 家园自动扣仓库：背包不减、仓库减了也算真落地。
            was, is_now = before.get("total"), now.get("total")
            if was is not None and is_now is not None and is_now < was:
                return True
        return False

    def _built_count(self, full, prefab):
        """视野里同类建筑的数量。营火按最近那台算 0/1，木箱按台数算。"""
        if prefab == "treasurechest":
            if not isinstance(full, dict):
                return 0
            return sum(
                1 for unit in full.get("nearby") or []
                if is_treasurechest_unit(unit)
            )
        return 1 if self._has_building(full, prefab) else 0

    def _has_building(self, full, prefab=None):
        """nearby 里有没有这台建筑。科学机器/营火/木箱各按自己的口径判定。"""
        if not isinstance(full, dict):
            return False
        prefab = prefab or self.prefab
        if prefab in ("researchlab", "researchlab2"):
            import domain_kb as D
            return any(D.is_science_machine(u) for u in full.get("nearby") or [])
        if prefab == "campfire":
            return campfire_near(full, CAMPFIRE_ACCEPT_DIST) is not None
        if prefab == "treasurechest":
            return any(is_treasurechest_unit(u) for u in full.get("nearby") or [])
        return any(
            isinstance(u, dict) and _unit_stem(u) == prefab
            for u in full.get("nearby") or []
        )

    def _shift_dest(self, base):
        """往旁边挪 3.5 格。读不到当前位置就返回 None，不乱编坐标。"""
        xz = _as_xz(base)
        if xz is None:
            return None
        return [xz[0] + self.shift[0], 0.0, xz[1] + self.shift[1]]

    def _full(self):
        if not self.read_full_fn:
            return None
        try:
            return self.read_full_fn()
        except Exception:
            return None


class EnterSandboxSkill:
    """家园进沙盒。只走已注册动作或已验证坐标，不盲点。

    成功只认快读已是沙盒，或加载/大瞬移/zone 变化/unknown 之后全量读数确认沙盒。
    家园和沙盒可能共用 zone_id。同 zone、全量仍是 home 时，挪几格也不算进去了。
    """

    name = "enter_sandbox"

    def __init__(self, run_fn=None, tap_fn=None, coords=None, read_fast_fn=None,
                 settle_s=0.0, read_full_fn=None):
        self.run_fn = run_fn
        self.tap_fn = tap_fn
        self.coords = coords
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        self.settle_s = float(settle_s or 0.0)

    def _live(self):
        if not self.read_fast_fn:
            return {}
        try:
            live = self.read_fast_fn() or {}
        except Exception:
            return {}
        return live if isinstance(live, dict) else {}

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        live = self._live()
        scene = live.get("scene_kind")
        if not scene and isinstance(snap, dict):
            scene = snap.get("scene_kind")
        if scene == "sandbox":
            return _res(True, "OK", "已在沙盒", False, next_panel=None, t0=t0)
        # 点击前拿实时 zone / 坐标。过期的 snap["position"] 不能当「已经出门」的证据。
        before_zone = live.get("zone_id") if "zone_id" in live else None
        before_pos = live.get("position") if "position" in live else None
        # 只点地图、家园之门、进入世界。绝不碰删除存档。
        if self.run_fn:
            try:
                self.run_fn("open_map")
                if self.settle_s > 0:
                    time.sleep(self.settle_s)
                self.run_fn("enter_gate")
                if self.settle_s > 0:
                    time.sleep(self.settle_s * 1.3)
            except Exception as e:
                return _res(False, "UNKNOWN_UI", "进沙盒动作失败 %s" % type(e).__name__, True, t0=t0)
            ok, xy = _verified_xy(self.coords, "sandbox_bell")
            if ok and self.tap_fn:
                _tap(self.tap_fn, xy)
            if self.settle_s > 0:
                return self._wait_enter(before_zone, before_pos, t0)
            return _res(
                True, "OK", "地图 → 家园之门 → 进入世界", False,
                delta={"entered_sandbox": 1}, next_panel=None, t0=t0,
            )
        points = []
        for key in ("btn_map", "map_gate_icon", "sandbox_bell"):
            ok, xy = _verified_xy(self.coords, key)
            if not ok:
                return _res(False, "UNVERIFIED_COORDS", "进沙盒缺少已验证坐标 %s" % key, False, t0=t0)
            points.append((key, xy))
        for i, (_key, xy) in enumerate(points):
            _tap(self.tap_fn, xy)
            if self.settle_s > 0 and i == 0:
                time.sleep(self.settle_s)
            elif self.settle_s > 0 and i == 1:
                time.sleep(self.settle_s * 1.3)
        if self.settle_s > 0:
            return self._wait_enter(before_zone, before_pos, t0)
        return _res(True, "OK", "已点进入世界", False, delta={"entered_sandbox": 1}, next_panel=None, t0=t0)

    def _wait_enter(self, before_zone, before_pos, t0):
        # 先让游戏切入加载，避免 0.1 秒读到旧世界。
        # 同 zone 的大瞬移/加载只用来决定要不要问全量读数，坐标差本身不算成功。
        time.sleep(min(3.0, self.settle_s * 2.0))
        deadline = time.time() + 40.0
        saw_loading = False
        jumped = False
        poll_i = 0
        while True:
            last = self._live()
            poll_i += 1
            if not isinstance(last, dict) or last.get("in_world") is not True:
                saw_loading = True
            else:
                dist = _xz_dist(before_pos, last.get("position"))
                if dist is not None and dist > 25.0:
                    jumped = True
            if self._sandbox_confirmed(
                last, before_zone, before_pos, saw_loading, poll_i, jumped,
            ):
                # 沙盒淡入还没走完就点背包，主背包 slot 0..9 会懒加载漏读：
                # spear / shovel / flint 和第一组 cutgrass 全在 0..9。与回家同款开合一次唤醒。
                time.sleep(1.5)
                bag_ok, bag_xy = _verified_xy(self.coords, "btn_bag")
                close_ok, close_xy = _verified_xy(self.coords, "panel_close")
                if self.tap_fn and bag_ok and close_ok:
                    _tap(self.tap_fn, bag_xy)
                    time.sleep(0.8)
                    _tap(self.tap_fn, close_xy)
                    time.sleep(0.4)
                return _res(
                    True, "OK", "已进入沙盒", False,
                    delta={"entered_sandbox": 1}, next_panel=None, t0=t0,
                )
            if time.time() >= deadline:
                break
            time.sleep(2.0)
        return _res(False, "STUCK", "未能进入沙盒（仍在家园或加载超时）", True, next_panel=None, t0=t0)

    def _sandbox_confirmed(self, last, before_zone, before_pos=None,
                           saw_loading=False, poll_i=0, jumped=False):
        """in_world 且快读已是沙盒，或加载/瞬移/zone 变化/unknown 后全量确认。

        同 zone、快读仍写着 home，也不能短路拒调 read_full_fn。
        全量仍是 home 时，坐标差几格也必须返回 False。
        """
        if not isinstance(last, dict) or last.get("in_world") is not True:
            return False
        scene = last.get("scene_kind")
        if scene == "sandbox":
            return True
        zone = last.get("zone_id")
        zone_changed = (
            before_zone is not None and zone is not None and zone != before_zone
        )
        if not jumped:
            dist = _xz_dist(before_pos, last.get("position"))
            jumped = dist is not None and dist > 25.0
        periodic = poll_i > 0 and (poll_i % 3 == 0)
        if not (saw_loading or jumped or zone_changed or scene == "unknown" or periodic):
            return False
        full = {}
        if self.read_full_fn:
            try:
                full = self.read_full_fn() or {}
            except Exception:
                full = {}
        return isinstance(full, dict) and full.get("scene_kind") == "sandbox"


class ReturnHomeDepositSkill:
    """沙盒里先回家；人已经在家园才开仓库存木。"""

    name = "return_home_deposit"

    def __init__(self, recover, warehouse):
        self.recover = recover
        self.warehouse = warehouse

    def execute(self, snap=None, **kwargs):
        if (snap or {}).get("scene_kind") == "sandbox":
            return self.recover.escape_home(snap=snap)
        return self.warehouse.execute(snap=snap, **kwargs)


def _action_ids(unit):
    """没给 actions 就返回 None，离线单测不拦截。给了就只认整数码。"""
    if not isinstance(unit, dict) or "actions" not in unit:
        return None
    acts = unit.get("actions")
    if not isinstance(acts, (list, tuple)):
        return None
    out = []
    for a in acts:
        try:
            out.append(int(a))
        except (TypeError, ValueError):
            continue
    return out


def _mining_rock(pref):
    low = str(pref or "").lower()
    if not low or "flint" in low:
        return False
    if low in ("rock", "rock1", "rock2") or "rock1" in low or "rock2" in low:
        return True
    return low.startswith("rock_")


def _gather_name_ok(skill_prefab, unit_pref):
    low = str(unit_pref or "").lower()
    if not low or any(bad in low for bad in _GATHER_BAD):
        return False
    if skill_prefab == "carrot":
        import domain_kb as D
        # carrot_seeds / carrot_cooked / oversized_carrot 都是别的 prefab，拔不得。
        if any(bad in low for bad in _CARROT_BAD):
            return False
        return "carrot" in D.engine_prefab(low)
    if skill_prefab == "poop":
        import domain_kb as D
        # 只认精确引擎名：poop / manure。poop_gun、redpoop 一律排除。
        return D.engine_prefab(low) in ("poop", "manure")
    if skill_prefab == "flint":
        return "flint" in low
    if skill_prefab == "cutgrass":
        return "grass" in low or "cutgrass" in low
    if skill_prefab == "twigs":
        return any(k in low for k in ("sapling", "twigs", "twiggy"))
    keys = _GATHER_NEAR.get(skill_prefab, (skill_prefab,))
    return any(k in low for k in keys)


def _gather_ok(skill_prefab, unit):
    pref = str(unit.get("prefab") or "")
    acts = _action_ids(unit)
    if skill_prefab == "flint" and _mining_rock(pref):
        # 挖矿大石头默认不是燧石。只有动作 9 的地面拾取才收。
        return bool(acts) and 9 in acts
    if not _gather_name_ok(skill_prefab, pref):
        return False
    if acts is not None and not any(a in _PICK_ACTIONS for a in acts):
        return False
    return True


def _interact_xy(coords, btn_fn):
    """已验证的 btn_interact 优先，其次按钮定位，最后才用常量。"""
    ok, xy = _verified_xy(coords, "btn_interact")
    if ok:
        return xy
    if btn_fn:
        try:
            got = btn_fn("interact")
        except Exception:
            got = None
        if isinstance(got, (tuple, list)) and len(got) >= 2:
            return (got[0], got[1])
        if isinstance(got, dict) and got.get("x") is not None and got.get("y") is not None:
            return (got["x"], got["y"])
    return INTERACT_BTN


def _attack_xy(coords):
    """扑蝶普攻键：先用已验证的 btn_attack，没标定才退回常量。"""
    ok, xy = _verified_xy(coords, "btn_attack")
    if ok:
        return xy
    return ATTACK_BTN


class GatherSkill:
    name = "gather"

    def __init__(self, name, prefab, tap_fn=None, move_skill=None, btn_fn=None,
                 read_fast_fn=None, read_full_fn=None, coords=None,
                 settle_s=0.0, blacklist=None, now_fn=None,
                 explorer=None, walls=None):
        self.name = name
        self.prefab = prefab
        self.tap_fn = tap_fn
        self.move_skill = move_skill
        self.btn_fn = btn_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        self.coords = coords
        try:
            self.settle_s = float(settle_s or 0.0)
        except (TypeError, ValueError):
            self.settle_s = 0.0
        self.blacklist = blacklist if isinstance(blacklist, dict) else {}
        self.now_fn = now_fn or time.time
        # 未传则各自新建，旧构造签名仍可用。战役注册表会注入同一份。
        self.walls = walls if walls is not None else BlockedSectorMemory()
        self.explorer = explorer if explorer is not None else MapExplorer()
        self._roam_idx = 0

    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        snap = snap or {}
        now = self.now_fn()
        if snap.get("scene_kind") == "sandbox" and getattr(self, "explorer", None) is not None:
            raw_trees = snap.get("choppable_trees") or []
            try:
                n_trees = len(raw_trees)
            except TypeError:
                n_trees = 0
            self.explorer.mark_pos(snap.get("position"), n_trees)
        last_stuck = None
        # 撞墙后换下一个不在扇区里的目标。普通走不到仍立刻返回，避免连点。
        for _attempt in range(6):
            target = self._nearest(snap, now)
            if target is None:
                break
            before = _count(snap, self.prefab)
            cur = snap.get("position")
            xyz = _xyz(target)
            w = _walk(self.move_skill, cur, xyz, arrive=1.2,
                      pos_fn=_live_pos(self.read_fast_fn, cur))
            if isinstance(w, dict) and w.get("off_route") is True:
                self.walls.record(_as_xz(cur), xyz, now)
            # 没走到就别点交互，免得捡到路边花瓣。mock 没给 arrived=False 仍照旧点。
            if _arrived_false(w):
                self._blacklist(target, 120.0)
                last_stuck = _res(
                    False, "STUCK", "未走到 %s 附近，已拉黑" % self.prefab, True, t0=t0,
                )
                if isinstance(w, dict) and w.get("off_route") is True:
                    continue
                return last_stuck
            _tap(self.tap_fn, _interact_xy(self.coords, self.btn_fn))
            if self.settle_s > 0:
                time.sleep(self.settle_s)
            if not self.read_full_fn:
                # 离线单测没注入复核，保留旧的成功返回，避免把历史用例打红。
                return _res(True, "OK", "采集 %s" % self.prefab, False,
                            delta={self.prefab: 1}, t0=t0)
            try:
                after_snap = self.read_full_fn() or {}
            except Exception:
                after_snap = {}
            delta_cnt = _count(after_snap, self.prefab) - before
            if delta_cnt > 0:
                return _res(True, "OK", "采集 %s +%s" % (self.prefab, delta_cnt), False,
                            delta={self.prefab: delta_cnt}, t0=t0)
            self._blacklist(target)
            return _res(False, "NO_TARGET", "采集 %s 背包未增加，拉黑 60 秒" % self.prefab,
                        True, t0=t0)
        if last_stuck is not None:
            return last_stuck
        # 家园、缺场景、没移动技能：绝不漫游，照旧 NO_TARGET。
        if snap.get("scene_kind") == "sandbox" and self.move_skill is not None:
            roamed = self._roam_for_resource(snap, now, t0)
            if roamed is not None:
                return roamed
        return _res(False, "NO_TARGET", "附近没有可采的 %s" % self.prefab, True, t0=t0)

    def _roam_for_resource(self, snap, now, t0):
        """沙盒附近没料：朝未探索前沿走。撞海崖当场换向，单次最多 3 个不同格。"""
        if snap.get("scene_kind") != "sandbox" or self.move_skill is None:
            return None
        pos = snap.get("position")
        cur = _xyz_pos(pos)
        cur_xz = _as_xz(pos)
        if cur is None or cur_xz is None:
            return None
        pos_fn = _live_pos(self.read_fast_fn, pos)
        explorer = getattr(self, "explorer", None)
        tried = set()
        probe = pos
        for _attempt in range(3):
            dest = self._pick_resource_dest(
                probe, cur, cur_xz, now, tried,
                danger_zones=collect_danger_zones(snap),
            )
            if dest is None:
                return None
            key = _dest_key(dest)
            if key is not None:
                tried.add(key)
            walked = _walk(self.move_skill, probe, dest, arrive=2.5, pos_fn=pos_fn, max_steps=6)
            off = isinstance(walked, dict) and walked.get("off_route") is True
            after_full = {}
            if self.read_full_fn:
                try:
                    got = self.read_full_fn() or {}
                except Exception:
                    got = {}
                if isinstance(got, dict):
                    after_full = got
            after_pos = after_full.get("position") if isinstance(after_full, dict) else None
            if _xyz_pos(after_pos) is None:
                try:
                    after_pos = pos_fn()
                except Exception:
                    after_pos = None
            raw_trees = after_full.get("choppable_trees") or []
            try:
                n_trees = len(raw_trees)
            except TypeError:
                n_trees = 0
            if explorer is not None:
                explorer.mark_pos(after_pos, n_trees)
            found = 0
            landed_xz = _as_xz(after_pos)
            for u in after_full.get("nearby") or []:
                if not isinstance(u, dict) or not _gather_ok(self.prefab, u):
                    continue
                if self._blacklisted(u, now):
                    continue
                xyz = _xyz(u)
                if xyz and self.walls.is_blocked(landed_xz, xyz, now):
                    continue
                found += 1
            moved = _xz_dist(cur, _xyz_pos(after_pos))
            stuck = off or moved is None or moved < 3.0
            if stuck:
                if explorer is not None:
                    explorer.mark_blocked(dest)
                self.walls.record(cur_xz, dest, now)
                if _xyz_pos(after_pos) is not None:
                    probe = after_pos
            if found > 0 or (moved is not None and moved >= 3.0):
                return _res(
                    True, "OK",
                    "漫游寻 %s %.1f 格，发现 %d 处" % (self.prefab, moved or 0.0, found),
                    False,
                    delta={"roam_dist": round(moved or 0.0, 1), "found": found},
                    t0=t0,
                )
        return None

    def _pick_resource_dest(self, pos, cur, cur_xz, now, tried,
                            danger_zones=None):
        explorer = getattr(self, "explorer", None)
        if explorer is not None:
            for _ in range(8):
                dest = explorer.next_frontier(
                    pos, self.walls, now, danger_zones=danger_zones,
                )
                if dest is None:
                    break
                if _dest_key(dest) not in tried:
                    return dest
                explorer.mark_blocked(dest)
        return self._fallback_roam_dest(
            cur, cur_xz, now, tried, danger_zones=danger_zones,
        )

    def _fallback_roam_dest(self, cur, cur_xz, now, tried, danger_zones=None):
        offsets = WOOD_ROAM_OFFSETS
        n = len(offsets)
        if n <= 0 or cur is None:
            return None
        start = int(getattr(self, "_roam_idx", 0) or 0) % n
        for step in range(n):
            i = (start + step) % n
            dx, dz = offsets[i]
            dest = [cur[0] + dx, 0.0, cur[2] + dz]
            if _dest_key(dest) in tried:
                continue
            if self.walls.is_blocked(cur_xz, dest, now):
                continue
            if danger_zones and (
                point_in_danger(dest, danger_zones)
                or segment_hits_danger(cur_xz, dest, danger_zones)
            ):
                continue
            self._roam_idx = (i + 1) % n
            return dest
        return None

    def _nearest(self, snap, now):
        cur = _as_xz(snap.get("position"))
        # 敌怪/巢穴 10 格禁区：宁可空手回去，也不钻进蜘蛛网里采。
        zones = collect_danger_zones(snap)
        rows = []
        for u in snap.get("nearby") or []:
            if not isinstance(u, dict) or not _gather_ok(self.prefab, u):
                continue
            if self._blacklisted(u, now):
                continue
            xyz = _xyz(u)
            if xyz and self.walls.is_blocked(cur, xyz, now):
                continue
            if xyz and zones and (
                point_in_danger(xyz, zones)
                or segment_hits_danger(cur, xyz, zones)
            ):
                continue
            try:
                dist = float(u.get("dist", 1e9))
            except (TypeError, ValueError):
                dist = 1e9
            rows.append((dist, u))
        if not rows:
            return None
        rows.sort(key=lambda r: r[0])
        return rows[0][1]

    def _blacklisted(self, unit, now):
        uid = _uid(unit)
        if uid is None or uid not in self.blacklist:
            return False
        try:
            return float(now) < float(self.blacklist[uid])
        except (TypeError, ValueError):
            return False

    def _blacklist(self, unit, seconds=None):
        uid = _uid(unit)
        if uid is None:
            return
        try:
            span = float(BLACKLIST_S if seconds is None else seconds)
        except (TypeError, ValueError):
            span = BLACKLIST_S
        self.blacklist[uid] = self.now_fn() + span


class HuntButterflySkill:
    """沙盒捕蝶：先捡地上现成翅膀，再扑被动蝴蝶，最后朝花丛/未探索前沿漫游。

    只认 butterfly / butterfly_* 的被动蝴蝶，moonbutterfly（月光蝶）与
    butterflywings（掉落翅膀本身）都不当活蝶。危险区一样画禁区，绝不为了
    一只蝴蝶踩进蜘蛛网。
    """

    name = "hunt_butterfly"
    WINGS = "butterflywings"
    # 扑空的蝴蝶拉黑 45 秒：蝶群会飞走，但也别每秒重扑同一只。
    MISS_BLACKLIST_S = 45.0
    FLOWER_NEAR = 25.0

    def __init__(self, name="hunt_butterfly", tap_fn=None, move_skill=None,
                 btn_fn=None, read_fast_fn=None, read_full_fn=None, coords=None,
                 settle_s=0.0, blacklist=None, now_fn=None, explorer=None,
                 walls=None):
        self.name = name
        self.tap_fn = tap_fn
        self.move_skill = move_skill
        self.btn_fn = btn_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        self.coords = coords
        try:
            self.settle_s = float(settle_s or 0.0)
        except (TypeError, ValueError):
            self.settle_s = 0.0
        self.blacklist = blacklist if isinstance(blacklist, dict) else {}
        self.now_fn = now_fn or time.time
        self.walls = walls if walls is not None else BlockedSectorMemory()
        self.explorer = explorer if explorer is not None else MapExplorer()
        self._roam_idx = 0

    # ---- 名字识别 -------------------------------------------------------
    @staticmethod
    def _stem(pref):
        import domain_kb as D
        return D.engine_prefab(pref)

    def _is_wings(self, unit):
        return isinstance(unit, dict) and self._stem(unit.get("prefab")) == self.WINGS

    def _is_butterfly(self, unit):
        if not isinstance(unit, dict):
            return False
        stem = self._stem(unit.get("prefab"))
        if not stem or stem in (self.WINGS, "moonbutterfly", "moonbutterflywings"):
            return False
        if stem.startswith("moonbutterfly"):
            return False
        return stem == "butterfly" or stem.startswith("butterfly_")

    def _is_flower(self, unit):
        if not isinstance(unit, dict):
            return False
        return self._stem(unit.get("prefab")) in ("flower", "flowers")

    # ---- 主流程 ---------------------------------------------------------
    def execute(self, snap=None, **kwargs):
        t0 = time.time()
        snap = snap or {}
        if snap.get("scene_kind") != "sandbox":
            return _res(False, "WRONG_SCENE", "捕蝶只在沙盒", False, t0=t0)
        now = self.now_fn()
        raw_trees = snap.get("choppable_trees") or []
        try:
            n_trees = len(raw_trees)
        except TypeError:
            n_trees = 0
        if self.explorer is not None:
            self.explorer.mark_pos(snap.get("position"), n_trees)
        # 优先级 1：地上已经掉落的翅膀，直接走过去捡，不用打。
        drop = self._nearest(snap, now, self._is_wings)
        if drop is not None:
            return self._grab(snap, drop, t0)
        # 优先级 2：扑最近的一只被动蝴蝶。
        target = self._nearest(snap, now, self._is_butterfly)
        if target is not None:
            return self._hunt(snap, target, now, t0)
        # 优先级 3：视野内蝶与翅膀都没有，才朝花丛/前沿漫游。
        if self.move_skill is not None:
            roamed = self._roam(snap, now, t0)
            if roamed is not None:
                return roamed
        return _res(False, "NO_TARGET", "视野内没有蝴蝶也没有蝴蝶翅膀", True, t0=t0)

    def _nearest(self, snap, now, pred):
        cur = _as_xz(snap.get("position"))
        zones = collect_danger_zones(snap)
        rows = []
        for unit in snap.get("nearby") or []:
            if not pred(unit) or self._blacklisted(unit, now):
                continue
            xyz = _xyz(unit)
            if xyz and self.walls.is_blocked(cur, xyz, now):
                continue
            if xyz and zones and (
                point_in_danger(xyz, zones)
                or segment_hits_danger(cur, xyz, zones)
            ):
                continue
            rows.append((self._dist_of(unit, cur, xyz), unit))
        if not rows:
            return None
        rows.sort(key=lambda row: row[0])
        return rows[0][1]

    @staticmethod
    def _dist_of(unit, cur, xyz):
        try:
            return float(unit.get("dist"))
        except (TypeError, ValueError):
            pass
        dist = _xz_dist(cur, xyz)
        return 1e9 if dist is None else dist

    def _read_after(self):
        if not self.read_full_fn:
            return None
        try:
            got = self.read_full_fn() or {}
        except Exception:
            got = {}
        return got if isinstance(got, dict) else {}

    def _walk_to(self, snap, unit, arrive):
        """走到目标点，返回 walk 结果；off_route 记进空气墙记忆。"""
        cur = snap.get("position")
        xyz = _xyz(unit)
        cur_xz = _as_xz(cur)
        w = _walk(self.move_skill, cur, xyz, arrive=arrive,
                  pos_fn=_live_pos(self.read_fast_fn, cur))
        if isinstance(w, dict) and w.get("off_route") is True:
            self.walls.record(cur_xz, xyz, self.now_fn())
        return w

    def _grab(self, snap, unit, t0):
        """捡地上的 butterflywings。有复核就必须真的 +1，否则拉黑。"""
        before = _count(snap, self.WINGS)
        w = self._walk_to(snap, unit, 1.2)
        if _arrived_false(w):
            self._blacklist(unit, 120.0)
            return _res(False, "STUCK", "没走到蝴蝶翅膀旁边，已拉黑", True, t0=t0)
        _tap(self.tap_fn, _interact_xy(self.coords, self.btn_fn))
        if self.settle_s > 0:
            time.sleep(self.settle_s)
        after = self._read_after()
        if after is None:
            return _res(True, "OK", "拾取 butterflywings", False,
                        delta={self.WINGS: 1}, t0=t0)
        gain = _count(after, self.WINGS) - before
        if gain > 0:
            return _res(True, "OK", "拾取 butterflywings +%s" % gain, False,
                        delta={self.WINGS: gain}, t0=t0)
        self._blacklist(unit)
        return _res(False, "NO_TARGET", "捡翅膀后背包没增加，拉黑 60 秒", True, t0=t0)

    def _hunt(self, snap, target, now, t0):
        """扑一只蝴蝶。先看包里涨没涨，没涨再看地上有没有掉的翅膀。"""
        before = _count(snap, self.WINGS)
        w = self._walk_to(snap, target, 2.0)
        if _arrived_false(w):
            self._blacklist(target, 120.0)
            return _res(False, "STUCK", "没走到蝴蝶旁边，已拉黑", True, t0=t0)
        _tap(self.tap_fn, _attack_xy(self.coords))
        if self.settle_s > 0:
            time.sleep(self.settle_s)
        after = self._read_after()
        if after is None:
            return _res(True, "OK", "扑杀蝴蝶", False,
                        delta={self.WINGS: 1}, t0=t0)
        gain = _count(after, self.WINGS) - before
        if gain > 0:
            return _res(True, "OK", "扑杀蝴蝶 +%s" % gain, False,
                        delta={self.WINGS: gain}, t0=t0)
        # 蝴蝶死了但翅膀还在掉落动画里：重读到的 nearby 里有就立刻去捡。
        drop = self._nearest(after, now, self._is_wings)
        if drop is not None:
            if _as_xz(after.get("position")) is None:
                # 重读缺坐标时沿用扑蝶前的位姿，别让走路拿 None 当起点。
                after = dict(after, position=snap.get("position"))
            got = self._grab(after, drop, t0)
            if got.ok:
                return got
        self._blacklist(target, self.MISS_BLACKLIST_S)
        return _res(False, "NO_TARGET", "扑蝶后没拿到翅膀，拉黑 45 秒", True, t0=t0)

    # ---- 漫游寻蝶 -------------------------------------------------------
    def _flower_dest(self, snap, now, zones, tried=None):
        """25 格内有安全的花就先往花丛靠一步。蝴蝶贴着花飞。"""
        cur = _as_xz(snap.get("position"))
        tried = tried or set()
        best = None
        for unit in snap.get("nearby") or []:
            if not self._is_flower(unit):
                continue
            xyz = _xyz(unit)
            if xyz is None or self.walls.is_blocked(cur, xyz, now):
                continue
            if _dest_key(xyz) in tried:
                continue
            if zones and (
                point_in_danger(xyz, zones)
                or segment_hits_danger(cur, xyz, zones)
            ):
                continue
            dist = self._dist_of(unit, cur, xyz)
            if dist > self.FLOWER_NEAR + 1e-6:
                continue
            if best is None or dist < best[0]:
                best = (dist, xyz)
        return None if best is None else best[1]

    def _fallback_dest(self, cur, cur_xz, now, tried, zones=None):
        offsets = WOOD_ROAM_OFFSETS
        n = len(offsets)
        if n <= 0 or cur is None:
            return None
        start = int(getattr(self, "_roam_idx", 0) or 0) % n
        for step in range(n):
            i = (start + step) % n
            dx, dz = offsets[i]
            dest = [cur[0] + dx, 0.0, cur[2] + dz]
            if _dest_key(dest) in tried:
                continue
            if self.walls.is_blocked(cur_xz, dest, now):
                continue
            if zones and (
                point_in_danger(dest, zones)
                or segment_hits_danger(cur_xz, dest, zones)
            ):
                continue
            self._roam_idx = (i + 1) % n
            return dest
        return None

    def _roam(self, snap, now, t0):
        """视野内没蝶：先靠花丛，再走未探索前沿。撞墙换一格，最多试 3 次。"""
        if self.move_skill is None:
            return None
        pos = snap.get("position")
        cur = _xyz_pos(pos)
        cur_xz = _as_xz(pos)
        if cur is None or cur_xz is None:
            return None
        pos_fn = _live_pos(self.read_fast_fn, pos)
        zones = collect_danger_zones(snap)
        tried = set()
        probe = pos
        for _attempt in range(3):
            dest = self._flower_dest({"position": probe, "nearby": snap.get("nearby")},
                                     now, zones, tried)
            if dest is None and self.explorer is not None:
                for _ in range(8):
                    dest = self.explorer.next_frontier(
                        probe, self.walls, now, danger_zones=zones,
                    )
                    if dest is None or _dest_key(dest) not in tried:
                        break
                    self.explorer.mark_blocked(dest)
            if dest is None:
                dest = self._fallback_dest(cur, cur_xz, now, tried, zones=zones)
            if dest is None:
                return None
            key = _dest_key(dest)
            if key is not None:
                tried.add(key)
            walked = _walk(self.move_skill, probe, dest, arrive=2.5,
                           pos_fn=pos_fn, max_steps=6)
            off = isinstance(walked, dict) and walked.get("off_route") is True
            after = self._read_after()
            if after is None:
                after = {}
            after_pos = after.get("position")
            if _xyz_pos(after_pos) is None:
                try:
                    after_pos = pos_fn()
                except Exception:
                    after_pos = None
            raw_trees = after.get("choppable_trees") or []
            try:
                n_trees = len(raw_trees)
            except TypeError:
                n_trees = 0
            if self.explorer is not None:
                self.explorer.mark_pos(after_pos, n_trees)
            moved = _xz_dist(cur, _xyz_pos(after_pos))
            stuck = off or moved is None or moved < 3.0
            if stuck:
                if self.explorer is not None:
                    self.explorer.mark_blocked(dest)
                self.walls.record(cur_xz, dest, now)
                if _xyz_pos(after_pos) is not None:
                    probe = after_pos
            found = 0
            landed = _as_xz(after_pos)
            for unit in after.get("nearby") or []:
                if not (self._is_butterfly(unit) or self._is_wings(unit)):
                    continue
                if self._blacklisted(unit, now):
                    continue
                xyz = _xyz(unit)
                if xyz and self.walls.is_blocked(landed, xyz, now):
                    continue
                found += 1
            if found > 0 or (moved is not None and moved >= 3.0):
                return _res(
                    True, "OK",
                    "漫游寻蝶 %.1f 格，发现 %d 处" % (moved or 0.0, found),
                    False,
                    delta={"roam_dist": round(moved or 0.0, 1), "found": found},
                    t0=t0,
                )
        return None

    # ---- 拉黑 -----------------------------------------------------------
    def _blacklisted(self, unit, now):
        uid = _uid(unit)
        if uid is None or uid not in self.blacklist:
            return False
        try:
            return float(now) < float(self.blacklist[uid])
        except (TypeError, ValueError):
            return False

    def _blacklist(self, unit, seconds=None):
        uid = _uid(unit)
        if uid is None:
            return
        try:
            span = float(self.MISS_BLACKLIST_S if seconds is None else seconds)
        except (TypeError, ValueError):
            span = self.MISS_BLACKLIST_S
        self.blacklist[uid] = self.now_fn() + span


class FreeBagSkill:
    name = "free_bag_slots"

    def __init__(self, deposit_skill):
        self.deposit = deposit_skill

    def execute(self, snap=None, exclude=None, protect_farming=False, goal_mode=None,
                exclude_prefabs=None, **kwargs):
        """exclude 里的 prefab 这轮不清：科技没造好前，镐不能当杂物存走。

        protect_farming 或 goal_mode=home_farm 才保护种子和农具。
        默认不保护，seeds 仍按杂物清走，木头战役单测行为不变。
        """
        snap = snap or {}
        skip = {str(p) for p in (exclude or ()) if p}
        protect = should_protect_farm(protect_farming, goal_mode)
        if protect:
            skip |= set(FARM_PROTECTED_PREFABS)
        if _count(snap, "log") > 0 and "log" not in skip:
            return self.deposit.execute(snap=snap, targets=["log"], **kwargs)
        free = snap.get("bag_free_slots")
        try:
            need = free is None or int(free) < int(kwargs.get("need_slots", 4) or 4)
        except (TypeError, ValueError):
            need = True
        if not need:
            return _res(True, "OK", "背包空格够用", False)
        junk = []
        for pref, num in _inv(snap).items():
            if protect and is_farm_protected(pref):
                continue
            if num > 0 and _is_junk(pref) and pref not in skip:
                junk.append(pref)
        for it in snap.get("inventory_items") or []:
            if not isinstance(it, dict):
                continue
            pref = it.get("prefab")
            if protect and is_farm_protected(pref):
                continue
            if _is_junk(pref) and pref not in skip and pref not in junk:
                junk.append(pref)
        # 冗余草甲也占格：上限内的保留，多出来的跟杂物一起存掉。
        # 火把不在这条路径上——多余半残火把绝不进仓库，由家园 drop_surplus 丢地上。
        surplus_keep = _bag_surplus_keep(snap)
        if not junk and not surplus_keep:
            return _res(False, "NO_TARGET", "没有可存的非必需杂物，核心工具原料不存", True)
        dep_kwargs = dict(kwargs)
        dep_kwargs["protect_farming"] = protect
        dep_kwargs["goal_mode"] = goal_mode
        if exclude_prefabs is not None:
            dep_kwargs["exclude_prefabs"] = exclude_prefabs
        return self.deposit.execute(
            snap=snap, targets=junk, surplus_keep=surplus_keep or None, **dep_kwargs,
        )


class IdleSkill:
    name = "idle"

    def execute(self, snap=None, **kwargs):
        return _res(True, "OK", "待命", False, t0=time.time())


def build_registry(tap_fn=None, read_fast_fn=None, read_full_fn=None,
                   move_skill=None, craft_skill=None, craft_fn=None,
                   btn_fn=None, coords=None, run_fn=None,
                   read_inv_fn=None, read_nearby_fn=None, equip_settle_s=None,
                   grab_fn=None, **kwargs):
    """标准技能 + 规则层/战役层会点名的名字。无参调用仍然能注册全套，方便单测。

    read_inv_fn / read_nearby_fn 是可选的轻量读（背包 0.55s / 单位 1.9s），
    不传时全部退回全量读，旧调用行为不变。equip_settle_s 不传就跟随 settle_s。
    grab_fn 只在真机装配传入（hud_locator._screencap）：EquipSkill 靠它动态定位
    物品菜单的「装备」按钮，修 slot=0 长矛静态坐标点空的问题。
    """
    reg = SB.SkillRegistry()
    # 砍树和三种采集共用一份探图/空气墙，一方撞海崖另一方别再往同一格送。
    explorer = MapExplorer()
    walls = BlockedSectorMemory()
    # 真机要点开面板再点格子，离线无 tap_fn 时不睡，免得单测变慢。
    settle = kwargs.get("settle_s", 1.2 if tap_fn is not None else 0.0)
    equip_settle = settle if equip_settle_s is None else equip_settle_s
    equip = EquipSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        coords=coords, settle_s=equip_settle, read_inv_fn=read_inv_fn,
        grab_fn=grab_fn,
        hotbar_settle_s=kwargs.get("hotbar_settle_s", 0.2 if tap_fn is not None else 0.0),
        has_close_x_fn=kwargs.get("has_close_x_fn"),
    )
    wood = WoodcutSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        move_skill=move_skill, craft_skill=craft_skill, btn_fn=btn_fn,
        equip_skill=equip, swing_sleep=kwargs.get("swing_sleep", 0.65),
        # 真机 turbo 砍树加批数配 swing_sleep=0.30：树倒立即退出，多给的批次
        # 只在「砍到上限树还站着」的大树上才用得到。离线默认仍是 5 批。
        max_batches=kwargs.get("max_batches", 5),
        coords=coords, explorer=explorer, walls=walls,
        read_inv_fn=read_inv_fn, read_nearby_fn=read_nearby_fn,
    )
    mine = MineRockSkill(
        move_skill=move_skill, equip_skill=equip, tap_fn=tap_fn,
        read_fast_fn=read_fast_fn, read_full_fn=read_full_fn, coords=coords,
        max_swings=kwargs.get("mine_max_swings", 14),
        # 碎矿动画约 0.5s 才吐掉落物；离线无 tap_fn 不睡，免得单测变慢。
        settle_s=kwargs.get("mine_settle_s", 0.9 if tap_fn is not None else 0.0),
        swing_interval=kwargs.get(
            "mine_swing_interval", 0.75 if tap_fn is not None else 0.0,
        ),
    )
    night = NightHoldSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        move_skill=move_skill, craft_skill=craft_skill, craft_fn=craft_fn,
        btn_fn=btn_fn, equip_skill=equip, hold_s=kwargs.get("hold_s", 0.0),
    )
    house = WarehouseSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        move_skill=move_skill, coords=coords, settle_s=settle,
    )
    # 2 倍空间压缩：家园把仓库原木批量压成木板。合成落袋比普通 UI 切页慢，
    # 真机最多等 min(30, want*1.8+2) 秒；离线无 tap_fn 时 settle=0 立即返回。
    compress = CompressLogsSkill(
        tap_fn=tap_fn, read_full_fn=read_full_fn, read_inv_fn=read_inv_fn,
        coords=coords, settle_s=kwargs.get("compress_settle_s", settle),
    )
    upgrade = UpgradeWarehouseSkill(
        tap_fn=tap_fn, read_full_fn=read_full_fn, move_skill=move_skill,
        coords=coords, settle_s=settle,
    )
    # 多余半残火把丢地上，不占仓库格。grab_fn 用来动态找菜单第 3 颗黄按钮「丢弃」。
    drop_surplus = DropSurplusSkill(
        tap_fn=tap_fn, read_full_fn=read_full_fn, read_inv_fn=read_inv_fn,
        coords=coords, grab_fn=grab_fn, settle_s=equip_settle,
        has_close_x_fn=kwargs.get("has_close_x_fn"),
    )
    recover = RecoverSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        move_skill=move_skill, coords=coords,
        settle_s=kwargs.get("escape_settle_s", 0.0),
        # 回城加载后快读可能长期 unknown，规划时用单位读确认家园并提交场景。
        read_nearby_fn=read_nearby_fn,
    )
    clear = ClearPanelSkill(
        tap_fn=tap_fn, run_fn=run_fn, coords=coords, grab_fn=grab_fn,
        daily_popup_fn=kwargs.get("has_daily_popup_fn"),
        announcement_popup_fn=kwargs.get("has_announcement_popup_fn"),
    )
    deposit = ReturnHomeDepositSkill(recover, house)
    place_settle = kwargs.get("place_settle_s", 1.5)
    place = PlaceBuildingSkill(
        craft_skill=craft_skill, move_skill=move_skill, tap_fn=tap_fn,
        read_full_fn=read_full_fn, coords=coords,
        place_settle_s=place_settle, grab_fn=grab_fn,
    )
    place_campfire = PlaceBuildingSkill(
        craft_skill=craft_skill, move_skill=move_skill, tap_fn=tap_fn,
        read_full_fn=read_full_fn, coords=coords, prefab="campfire",
        allow_sandbox=True, place_settle_s=place_settle, grab_fn=grab_fn,
    )
    place_chest = PlaceBuildingSkill(
        craft_skill=craft_skill, move_skill=move_skill, tap_fn=tap_fn,
        read_full_fn=read_full_fn, coords=coords, prefab="treasurechest",
        place_settle_s=place_settle, grab_fn=grab_fn,
    )
    reg.register("equip", equip)
    reg.register("woodcut", wood)
    reg.register("mine_rock", mine)
    reg.register("place_building", place)
    reg.register("place_campfire", place_campfire)
    reg.register("place_chest", place_chest)
    reg.register("night_hold", night)
    reg.register("warehouse_deposit", house)
    reg.register("home_farm_maintain", HomeFarmMaintainSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        read_nearby_fn=read_nearby_fn, move_skill=move_skill, coords=coords,
        warehouse_skill=house,
        settle_s=0.0 if tap_fn is None else settle,
    ))
    reg.register("home_transplant", HomeTransplantSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        read_nearby_fn=read_nearby_fn, move_skill=move_skill, coords=coords,
        settle_s=0.0 if tap_fn is None else settle,
    ))
    reg.register("sandbox_farm_forage", SandboxFarmForageSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        read_nearby_fn=read_nearby_fn, move_skill=move_skill, coords=coords,
        settle_s=0.0 if tap_fn is None else settle,
    ))
    reg.register("compress_logs", compress)
    reg.register("upgrade_warehouse", upgrade)
    reg.register("return_home_deposit", deposit)
    reg.register("clear_panel", clear)
    reg.register("eat_recovery", recover)
    reg.register("rest_home", recover)
    reg.register("escape_home", recover)
    reg.register("craft_axe", CraftNamedSkill(
        "craft_axe", "axe", craft_skill, craft_fn, coords=coords, tap_fn=tap_fn,
        read_full_fn=read_full_fn,
    ))
    reg.register("craft_torch", CraftNamedSkill(
        "craft_torch", "torch", craft_skill, craft_fn, coords=coords, tap_fn=tap_fn,
        read_full_fn=read_full_fn,
    ))
    reg.register("craft_shovel", CraftNamedSkill(
        "craft_shovel", "shovel", craft_skill, craft_fn, coords=coords, tap_fn=tap_fn,
        read_full_fn=read_full_fn,
    ))
    reg.register("craft_spear", CraftNamedSkill(
        "craft_spear", "spear", craft_skill, craft_fn, coords=coords, tap_fn=tap_fn,
        read_full_fn=read_full_fn,
    ))
    reg.register("craft_armorwood", CraftNamedSkill(
        "craft_armorwood", "armorwood", craft_skill, craft_fn, coords=coords,
        tap_fn=tap_fn, read_full_fn=read_full_fn,
    ))
    reg.register("craft_pickaxe", CraftNamedSkill(
        "craft_pickaxe", "pickaxe", craft_skill, craft_fn, coords=coords,
        tap_fn=tap_fn, read_full_fn=read_full_fn,
    ))
    reg.register("enter_sandbox", EnterSandboxSkill(
        run_fn=run_fn, tap_fn=tap_fn, coords=coords, read_fast_fn=read_fast_fn,
        read_full_fn=read_full_fn,
        settle_s=kwargs.get("enter_settle_s", 0.0),
    ))
    reg.register("fight_hostile", FightHostileSkill(
        tap_fn=tap_fn, read_fast_fn=read_fast_fn, read_full_fn=read_full_fn,
        read_inv_fn=read_inv_fn, read_nearby_fn=read_nearby_fn,
        move_skill=move_skill, equip_skill=equip, coords=coords,
        clock_fn=kwargs.get("clock_fn"),
        # 真机点击要留 0.45s 让动作进队列；离线无 tap_fn 不睡，免得单测变慢。
        swing_sleep=kwargs.get(
            "fight_swing_sleep", FIGHT_SWING_SLEEP if tap_fn is not None else 0.0,
        ),
    ))
    reg.register("idle", IdleSkill())
    reg.register("free_bag_slots", FreeBagSkill(deposit))
    reg.register("drop_surplus", drop_surplus)
    for prefab, skill_name in (
        ("twigs", "gather_twigs"),
        ("flint", "gather_flint"),
        ("cutgrass", "gather_cutgrass"),
        # 仓库升级料：野胡萝卜、便便，和三种基础采集共用同一份探图/空气墙。
        ("carrot", "gather_carrot"),
        ("poop", "gather_poop"),
    ):
        reg.register(skill_name, GatherSkill(
            skill_name, prefab, tap_fn=tap_fn, move_skill=move_skill, btn_fn=btn_fn,
            read_fast_fn=read_fast_fn, read_full_fn=read_full_fn, coords=coords,
            settle_s=kwargs.get("gather_settle_s", 0.8 if tap_fn is not None else 0.0),
            explorer=explorer, walls=walls,
        ))
    # 捕蝶同样共享这份探图/空气墙：翅膀是仓库 Lv2→Lv3 的稀缺料。
    reg.register("hunt_butterfly", HuntButterflySkill(
        tap_fn=tap_fn, move_skill=move_skill, btn_fn=btn_fn,
        read_fast_fn=read_fast_fn, read_full_fn=read_full_fn, coords=coords,
        settle_s=kwargs.get("gather_settle_s", 0.8 if tap_fn is not None else 0.0),
        explorer=explorer, walls=walls,
    ))
    return reg


class SkillRunner:
    def __init__(self, registry, dry_run=False):
        self.registry = registry
        self.dry_run = dry_run

    def execute(self, name, params=None, snap=None):
        params = dict(params or {})
        if self.dry_run:
            return _res(True, "OK", "dry-run:%s" % name, False, delta={})
        sk = self.registry.get(name) if self.registry else None
        if sk is None:
            return _res(False, "NO_TARGET", "未注册技能 %s" % name, False)
        if name == "eat_recovery" and hasattr(sk, "eat_recovery"):
            return sk.eat_recovery(params.get("stat") or "sanity", params.get("prefab"), snap=snap)
        if name == "rest_home" and hasattr(sk, "rest_home"):
            return sk.rest_home(snap=snap)
        if name == "escape_home" and hasattr(sk, "escape_home"):
            return sk.escape_home(snap=snap)
        if name == "equip" and hasattr(sk, "execute"):
            return sk.execute(params.get("prefab") or "axe", snap=snap)
        if hasattr(sk, "execute"):
            return sk.execute(snap=snap, **params)
        return _res(False, "NO_TARGET", "技能 %s 不能执行" % name, False)
