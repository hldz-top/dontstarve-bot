#!/usr/bin/env python3
"""多锅并发烹饪的纯逻辑。不读内存、不点屏幕、不走 ADB。

真机 cook_pot 的 actions 三态（2400x1080 实测，不要另猜按钮语义）：

- idle：含 40 且不含 31。原样 ``[39, 40, 54, 123, 261]``。
- cooking：不含 40 且不含 31。原样 ``[54, 123, 39]``。火龙果派约 28 秒。
- done：含 31。原样 ``[54, 31, 39]``。点一次交互即收获并回到 idle。

39 / 54 / 261 只是当时一起出现的码，这里不命名、不依赖。
"""
import math


POT_PREFABS = frozenset({"cook_pot", "cookpot", "portablecookpot"})

ACTION_HARVEST = 31
ACTION_OPEN = 40
ACTION_COOK_INFO = 123

# 真机原样，测试和执行器都从这里取，避免各写一份。
IDLE_ACTIONS = (39, 40, 54, 123, 261)
COOKING_ACTIONS = (54, 123, 39)
DONE_ACTIONS = (54, 31, 39)

POT_IDLE = "idle"
POT_COOKING = "cooking"
POT_DONE = "done"
POT_UNKNOWN = "unknown"
POT_STATES = (POT_IDLE, POT_COOKING, POT_DONE, POT_UNKNOWN)

SOURCE_ORDER = ("bag", "warehouse", "icebox")
WAIT_MIN_S = 1.0
WAIT_MAX_S = 3.0
WAIT_UNKNOWN_S = 2.0
RING_MATCH_RADIUS = 1.25
STAND_MAX_DIST = 1.40
STAND_CLEARANCE = 0.35

# 目录里的样品配方写在注释里。多选辅料的顺序是投料优先级，不是数值排序。
# dragonpie 辅料锁死为树枝：dragonfruit x1 + twigs x3。不用浆果、多汁浆果、番茄。
# 树枝不用施肥，比浆果好拿。耗时是真机火龙果派，不是目录猜的。
# meatballs 样品：monstermeat x1 + berries x3。
# perogies 样品：bird_egg x1 + smallmeat x1 + berries x1 + green_cap_cooked x1。
RECIPES = {
    "dragonpie": {
        "name": "dragonpie",
        "cn_name": "火龙果派",
        "output_prefab": "dragonpie",
        "cook_time_s": 28.0,
        "cook_time_measured": True,
        "groups": (
            {"role": "primary", "prefabs": ("dragonfruit",), "count": 1},
            {
                "role": "filler",
                "prefabs": ("twigs",),
                "count": 3,
            },
        ),
    },
    "meatballs": {
        "name": "meatballs",
        "cn_name": "肉丸",
        "output_prefab": "meatballs",
        "cook_time_s": None,
        "cook_time_measured": False,
        "groups": (
            {
                "role": "primary",
                "prefabs": ("monstermeat", "meat"),
                "count": 1,
            },
            {
                "role": "filler",
                "prefabs": ("berries", "berries_juicy", "ice", "carrot"),
                "count": 3,
            },
        ),
    },
    "pierogi": {
        "name": "pierogi",
        "cn_name": "饺子",
        "output_prefab": "perogies",
        "cook_time_s": None,
        "cook_time_measured": False,
        "groups": (
            {"role": "egg", "prefabs": ("bird_egg", "egg"), "count": 1},
            {"role": "meat", "prefabs": ("smallmeat", "meat"), "count": 1},
            {"role": "fruit", "prefabs": ("berries", "berries_juicy"), "count": 1},
            {
                "role": "veg",
                "prefabs": ("green_cap_cooked", "green_cap"),
                "count": 1,
            },
        ),
    },
}
RECIPES["perogies"] = RECIPES["pierogi"]


def is_pot_prefab(prefab):
    return str(prefab or "").strip().lower() in POT_PREFABS


def get_recipe(name):
    if name is None:
        return None
    return RECIPES.get(str(name).strip().lower())


def recipe_cook_time(name, default=28.0):
    """只有实机量过的菜用自己的秒数。没量过的回退到调用方给的轮询上界。"""
    recipe = get_recipe(name)
    if not recipe:
        return float(default)
    val = recipe.get("cook_time_s")
    if val is None:
        return float(default)
    try:
        got = float(val)
    except (TypeError, ValueError):
        return float(default)
    if got <= 0:
        return float(default)
    return got


def recipe_feed_counts(name):
    """显式格子投料只服务「主料 + 辅料」两段。多段菜（饺子）走烹饪记录。"""
    recipe = get_recipe(name)
    if not recipe:
        return None
    primary = 0
    filler = 0
    other = 0
    for group in recipe.get("groups") or ():
        count = _int(group.get("count"), 0)
        role = group.get("role")
        if role == "primary":
            primary += count
        elif role == "filler":
            filler += count
        else:
            other += count
    if other or primary <= 0 or filler <= 0:
        return None
    return primary, filler


def _int(value, default=None):
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _prefab(obj):
    if isinstance(obj, str):
        return obj.strip().lower()
    if isinstance(obj, dict):
        return str(obj.get("prefab") or obj.get("name") or "").strip().lower()
    return ""


def _action_list(unit):
    if not isinstance(unit, dict) or "actions" not in unit:
        return None
    acts = unit.get("actions")
    if not isinstance(acts, (list, tuple, set)):
        return None
    out = []
    for item in acts:
        got = _int(item)
        if got is not None:
            out.append(got)
    return out


def point_of(obj):
    """世界点 (x, z)。三维列表的 z 在下标 2，和 gamestate 的 position 一致。"""
    if isinstance(obj, dict):
        if "x" in obj and ("z" in obj or "y" in obj):
            x = _num(obj.get("x"))
            z = _num(obj.get("z", obj.get("y")))
            if x is not None and z is not None:
                return (x, z)
        if "position" in obj:
            return point_of(obj.get("position"))
        return None
    if isinstance(obj, (list, tuple)) and len(obj) >= 2:
        x = _num(obj[0])
        z = _num(obj[2] if len(obj) > 2 else obj[1])
        if x is not None and z is not None:
            return (x, z)
    return None


def dist_xz(a, b):
    if a is None or b is None:
        return None
    dx = a[0] - b[0]
    dz = a[1] - b[1]
    return math.hypot(dx, dz)


def pot_id(unit):
    if not isinstance(unit, dict):
        return None
    for key in ("id", "unit_id", "uid"):
        if unit.get(key) is not None:
            return unit.get(key)
    point = point_of(unit)
    pref = _prefab(unit) or "pot"
    if point is not None:
        return "%s@%.2f,%.2f" % (pref, point[0], point[1])
    return pref or None


def _same_id(a, b):
    if a is None or b is None:
        return False
    return a == b or str(a) == str(b)


def classify_pot(unit):
    """``done | idle | cooking | unknown``。不是锅，或没有动作表，一律 unknown。"""
    if not isinstance(unit, dict) or not is_pot_prefab(_prefab(unit)):
        return POT_UNKNOWN
    actions = _action_list(unit)
    if not actions:
        return POT_UNKNOWN
    if ACTION_HARVEST in actions:
        return POT_DONE
    if ACTION_OPEN in actions:
        return POT_IDLE
    return POT_COOKING


def _as_pot(row):
    if not isinstance(row, dict):
        return None
    unit = row.get("unit") if isinstance(row.get("unit"), dict) else row
    state = classify_pot(unit)
    actions = _action_list(unit)
    if state == POT_UNKNOWN and actions is not None and row.get("state") in (
        POT_IDLE, POT_COOKING, POT_DONE,
    ):
        state = classify_pot({"prefab": "cook_pot", "actions": actions})
    if state == POT_UNKNOWN:
        return None
    point = point_of(row)
    if point is None:
        point = point_of(unit)
    pid = row.get("id")
    if pid is None:
        pid = pot_id(unit)
    return {
        "id": pid,
        "x": None if point is None else point[0],
        "z": None if point is None else point[1],
        "state": state,
        "actions": list(actions or []),
        "unit": unit,
    }


def find_pots(units):
    """筛出烹饪锅，按 (x, z, id) 稳定排序。"""
    found = []
    for unit in units or []:
        pot = _as_pot(unit)
        if pot is not None:
            found.append(pot)
    found.sort(key=lambda pot: (
        pot["x"] is None,
        0.0 if pot["x"] is None else pot["x"],
        pot["z"] is None,
        0.0 if pot["z"] is None else pot["z"],
        str(pot["id"]),
    ))
    return found


def snap_coord(value, snap):
    """对齐到 snap 网格。半数远离 0，避开 Python round 的银行家舍入。"""
    got = _num(value)
    step = _num(snap)
    if got is None:
        return None
    if step is None or step <= 0:
        return got
    scaled = got / step
    if scaled >= 0:
        snapped = math.floor(scaled + 0.5)
    else:
        snapped = math.ceil(scaled - 0.5)
    return round(snapped * step, 4)


def _center_of(center):
    point = point_of(center)
    if point is not None:
        return point
    return (0.0, 0.0)


def plan_pot_ring(center, count=6, radius=2.2, existing_pots=(), snap=0.5,
                  start_angle_deg=0.0):
    """count 口锅围成正多边形。坐标对齐到 snap，并就近认领已有锅。"""
    cx, cz = _center_of(center)
    try:
        n = int(count)
    except (TypeError, ValueError):
        n = 6
    if n < 0:
        n = 0
    try:
        rad = abs(float(radius))
    except (TypeError, ValueError):
        rad = 2.2
    try:
        start = float(start_angle_deg or 0.0)
    except (TypeError, ValueError):
        start = 0.0
    slots = []
    for index in range(n):
        angle = start + (360.0 * index / n if n else 0.0)
        theta = math.radians(angle)
        x = snap_coord(cx + rad * math.cos(theta), snap)
        z = snap_coord(cz + rad * math.sin(theta), snap)
        slots.append({
            "index": index,
            "x": x,
            "z": z,
            "angle_deg": round(angle % 360.0, 4),
            "pot_id": None,
        })
    candidates = []
    for row in existing_pots or ():
        point = point_of(row)
        if point is None and isinstance(row, dict):
            point = point_of(row.get("unit"))
        if point is None:
            continue
        pid = row.get("id") if isinstance(row, dict) and row.get("id") is not None else pot_id(row)
        candidates.append((pid, point, row))
    pairs = []
    for pi, (_pid, point, _row) in enumerate(candidates):
        for slot in slots:
            gap = dist_xz(point, (slot["x"], slot["z"]))
            if gap is not None and gap <= RING_MATCH_RADIUS:
                pairs.append((gap, slot["index"], pi))
    pairs.sort(key=lambda item: (item[0], item[1], item[2]))
    used_slots = set()
    used_pots = set()
    existing = []
    for gap, slot_index, pi in pairs:
        if slot_index in used_slots or pi in used_pots:
            continue
        used_slots.add(slot_index)
        used_pots.add(pi)
        pid, point, row = candidates[pi]
        slot = slots[slot_index]
        slot["pot_id"] = pid
        slot["dist"] = round(gap, 4)
        existing.append({
            "id": pid,
            "x": point[0],
            "z": point[1],
            "slot": slot_index,
            "dist": round(gap, 4),
            "pot": row,
        })
    missing = [dict(slot) for slot in slots if slot["index"] not in used_slots]
    return {
        "center": {"x": cx, "z": cz},
        "radius": rad,
        "slots": slots,
        "existing": existing,
        "missing": missing,
    }


def _centroid(pots):
    points = []
    for row in pots or []:
        point = point_of(row)
        if point is not None:
            points.append(point)
    if not points:
        return (0.0, 0.0)
    return (
        sum(p[0] for p in points) / float(len(points)),
        sum(p[1] for p in points) / float(len(points)),
    )


def _unit_vec(dx, dz):
    norm = math.hypot(dx, dz)
    if norm < 1e-6:
        return (1.0, 0.0)
    return (dx / norm, dz / norm)


def _rotate(ux, uz, deg):
    theta = math.radians(deg)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    return (ux * cos_t - uz * sin_t, ux * sin_t + uz * cos_t)


def _other_points(pot, all_pots, obstacles):
    target = point_of(pot)
    pid = pot.get("id") if isinstance(pot, dict) else None
    points = []
    for row in list(all_pots or []) + list(obstacles or []):
        if not isinstance(row, dict):
            point = point_of(row)
        else:
            if _same_id(row.get("id"), pid) and pid is not None:
                continue
            point = point_of(row)
            if point is None:
                point = point_of(row.get("unit"))
        if point is None or target is None:
            continue
        if dist_xz(point, target) is not None and dist_xz(point, target) <= 0.05:
            continue
        points.append(point)
    return points


def pot_stand_point(pot, all_pots, center=None, stand_offset=0.85, obstacles=()):
    """沿外法向站到锅旁。目标锅必须严格近于邻锅、箱子和冰箱，否则换角度。

    返回的点给执行器走位。``ok`` 为假时不要点交互，免得打开旁边的锅或箱子。
    """
    target = point_of(pot)
    if target is None:
        return {
            "ok": False, "x": None, "z": None, "dist": None,
            "nearest_other": None, "margin": None, "reason": "no position",
        }
    try:
        offset = float(stand_offset)
    except (TypeError, ValueError):
        offset = 0.85
    if offset <= 0:
        offset = 0.85
    origin = point_of(center) if center is not None else None
    if origin is None:
        origin = _centroid(all_pots)
    ux, uz = _unit_vec(target[0] - origin[0], target[1] - origin[1])
    others = _other_points(pot, all_pots, obstacles)
    angles = [0]
    for step in range(1, 24):
        angles.append(step * 15)
        angles.append(-step * 15)
    offsets = []
    for extra in (0.0, 0.2, 0.4, 0.55):
        got = min(STAND_MAX_DIST, offset + extra)
        if got not in offsets and got > 0.2:
            offsets.append(got)
    best = None
    for off in offsets:
        for deg in angles:
            rx, rz = _rotate(ux, uz, deg)
            sx = target[0] + rx * off
            sz = target[1] + rz * off
            d_self = math.hypot(sx - target[0], sz - target[1])
            if d_self > STAND_MAX_DIST + 1e-6:
                continue
            nearest = None
            blocked = False
            for ox, oz in others:
                gap = math.hypot(sx - ox, sz - oz)
                if gap < STAND_CLEARANCE:
                    blocked = True
                    break
                if nearest is None or gap < nearest:
                    nearest = gap
            if blocked:
                continue
            if nearest is None:
                nearest = 99.0
            margin = nearest - d_self
            valid = margin > 1e-6 and d_self + 1e-6 < nearest
            rank = (
                1 if valid else 0,
                margin,
                -abs(deg),
                -abs(off - offset),
            )
            if best is None or rank > best[0]:
                best = (rank, sx, sz, d_self, nearest, margin, valid, deg, off)
            if valid and deg == 0 and abs(off - offset) < 1e-6 and margin > 0.15:
                break
        else:
            continue
        break
    if best is None:
        return {
            "ok": False, "x": None, "z": None, "dist": None,
            "nearest_other": None, "margin": None, "reason": "no stand",
        }
    _rank, sx, sz, d_self, nearest, margin, valid, deg, off = best
    return {
        "ok": bool(valid),
        "x": round(sx, 4),
        "z": round(sz, 4),
        "dist": round(d_self, 4),
        "nearest_other": None if nearest >= 90 else round(nearest, 4),
        "margin": round(margin, 4),
        "angle_deg": deg,
        "offset": round(off, 4),
        "reason": "" if valid else "target not nearest",
    }


def _count_map(mapping):
    out = {}
    if not isinstance(mapping, dict):
        return out
    for key, val in mapping.items():
        got = _int(val, 0)
        if got is None or got <= 0:
            continue
        out[str(key)] = out.get(str(key), 0) + got
    return out


def _pool_total(pools, prefab):
    return sum(pools[src].get(prefab, 0) for src in SOURCE_ORDER)


def _take(pools, prefabs, need):
    usage = []
    left = need
    for pref in prefabs:
        if left <= 0:
            break
        for source in SOURCE_ORDER:
            have = pools[source].get(pref, 0)
            if have <= 0:
                continue
            got = have if have < left else left
            pools[source][pref] = have - got
            left -= got
            usage.append((source, pref, got))
            if left <= 0:
                break
    return left, usage


def _empty_usage():
    return {src: 0 for src in SOURCE_ORDER}


def count_recipe_capacity(recipe_name, bag_counts, wh_counts=None, icebox_counts=None):
    """当前背包 + 仓库 + 冰箱最多能做多少份，并拆开每样食材从哪来。

    同一食材先用背包，再用仓库，最后用冰箱。一组辅料按配方顺序用完再换下一种。
    火龙果派的辅料组只有树枝，浆果和番茄不能顶上。
    """
    recipe = get_recipe(recipe_name)
    if recipe is None:
        return {
            "ok": False,
            "recipe": recipe_name,
            "batches": 0,
            "reason": "unknown recipe",
            "limited_by": None,
            "usage": {},
            "by_source": {src: {} for src in SOURCE_ORDER},
        }
    pools = {
        "bag": _count_map(bag_counts),
        "warehouse": _count_map(wh_counts),
        "icebox": _count_map(icebox_counts),
    }
    groups = list(recipe.get("groups") or ())
    upper = 0
    for group in groups:
        count = _int(group.get("count"), 0) or 0
        if count <= 0:
            continue
        have = sum(_pool_total(pools, pref) for pref in group.get("prefabs") or ())
        upper = max(upper, have // count)
    # 组与组抢同一 prefab 时，上面的上界偏大，从高往低试到能装下为止。
    batches = 0
    for guess in range(upper, -1, -1):
        trial = {src: dict(pools[src]) for src in SOURCE_ORDER}
        ok = True
        for group in groups:
            need = (_int(group.get("count"), 0) or 0) * guess
            left, _usage = _take(trial, group.get("prefabs") or (), need)
            if left > 0:
                ok = False
                break
        if ok:
            batches = guess
            break
    spent = {src: dict(pools[src]) for src in SOURCE_ORDER}
    usage_rows = []
    for group in groups:
        need = (_int(group.get("count"), 0) or 0) * batches
        _left, rows = _take(spent, group.get("prefabs") or (), need)
        usage_rows.extend(rows)
    usage = {}
    by_source = {src: {} for src in SOURCE_ORDER}
    for source, pref, got in usage_rows:
        slot = usage.setdefault(pref, _empty_usage())
        slot[source] = slot.get(source, 0) + got
        slot["total"] = slot.get("total", 0) + got
        by_source[source][pref] = by_source[source].get(pref, 0) + got
    limited = None
    if batches < upper or batches == 0:
        trial = {src: dict(pools[src]) for src in SOURCE_ORDER}
        for group in groups:
            need = (_int(group.get("count"), 0) or 0) * (batches + 1)
            if need <= 0:
                continue
            left, _rows = _take(trial, group.get("prefabs") or (), need)
            if left > 0:
                limited = group.get("role") or "ingredient"
                break
    per_batch = []
    for group in groups:
        per_batch.append({
            "role": group.get("role"),
            "count": _int(group.get("count"), 0) or 0,
            "prefabs": list(group.get("prefabs") or ()),
        })
    return {
        "ok": True,
        "recipe": recipe["name"],
        "output_prefab": recipe.get("output_prefab"),
        "cn_name": recipe.get("cn_name"),
        "cook_time_s": recipe.get("cook_time_s"),
        "batches": batches,
        "limited_by": limited,
        "per_batch": per_batch,
        "usage": usage,
        "by_source": by_source,
        "leftover": spent,
    }


def _dist_key(pot, pos):
    point = point_of(pot)
    if pos is None or point is None:
        return (1, 0.0, str(pot.get("id")))
    gap = dist_xz(pos, point)
    if gap is None:
        return (1, 0.0, str(pot.get("id")))
    return (0, gap, str(pot.get("id")))


def _skipped(pot, skip_ids):
    if not skip_ids:
        return False
    pid = pot.get("id")
    if pid in skip_ids:
        return True
    text = str(pid)
    for item in skip_ids:
        if str(item) == text:
            return True
    return False


def _started_at(pot, pot_started_at):
    if not isinstance(pot_started_at, dict):
        return None
    pid = pot.get("id")
    if pid in pot_started_at:
        return pot_started_at.get(pid)
    return pot_started_at.get(str(pid))


def _wait_s(cooking_pots, pot_started_at, now, cook_time_s):
    remains = []
    soonest_pot = None
    soonest = None
    for pot in cooking_pots:
        started = _started_at(pot, pot_started_at)
        if started is None:
            continue
        try:
            elapsed = float(now) - float(started)
            remain = float(cook_time_s) - elapsed
        except (TypeError, ValueError):
            continue
        remains.append(remain)
        if soonest is None or remain < soonest:
            soonest = remain
            soonest_pot = pot
    if not remains:
        return WAIT_UNKNOWN_S, soonest_pot
    remain = min(remains)
    if remain <= WAIT_MIN_S:
        return WAIT_MIN_S, soonest_pot
    if remain >= WAIT_MAX_S:
        return WAIT_MAX_S, soonest_pot
    return remain, soonest_pot


def pick_next_pot_action(pots, pos, remaining_batches, now=0.0,
                         pot_started_at=None, cook_time_s=28.0, skip_ids=None):
    """并发流水线的下一步。收熟锅优先，其次给空锅投料，再次短轮询，最后才结束。

    投完一口不等它煮完。调用方确认进入 cooking 后应立刻再调一次。
    """
    try:
        left = int(remaining_batches)
    except (TypeError, ValueError):
        left = 0
    try:
        cook_s = float(cook_time_s)
    except (TypeError, ValueError):
        cook_s = 28.0
    if cook_s <= 0:
        cook_s = 28.0
    try:
        now_s = float(now)
    except (TypeError, ValueError):
        now_s = 0.0
    origin = point_of(pos)
    normalized = []
    for row in pots or []:
        pot = _as_pot(row)
        if pot is not None:
            normalized.append(pot)
    done = [pot for pot in normalized if pot["state"] == POT_DONE]
    if done:
        done.sort(key=lambda pot: _dist_key(pot, origin))
        return {"action": "harvest", "pot": done[0]}
    idle = [
        pot for pot in normalized
        if pot["state"] == POT_IDLE and not _skipped(pot, skip_ids)
    ]
    if idle and left > 0:
        idle.sort(key=lambda pot: _dist_key(pot, origin))
        return {"action": "start", "pot": idle[0]}
    cooking = [pot for pot in normalized if pot["state"] == POT_COOKING]
    if cooking:
        wait, soonest = _wait_s(cooking, pot_started_at, now_s, cook_s)
        return {
            "action": "wait",
            "wait_s": float(wait),
            "pot": soonest or cooking[0],
        }
    if not normalized:
        reason = "没有烹饪锅"
    elif left <= 0:
        reason = "份数已完成"
    elif any(pot["state"] == POT_IDLE for pot in normalized):
        reason = "没有可用空锅"
    else:
        reason = "没有可用空锅"
    return {"action": "complete", "reason": reason}
