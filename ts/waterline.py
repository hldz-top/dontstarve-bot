#!/usr/bin/env python3
"""背包常备 1 组基础物资的三档水位。不含仓库。

LOW  低于低水位：大脑专程补货。
SWEEP 低水位到满组之间：路过顺手采。
FULL 已满常备 1 组：停采，不占第 2 格。
"""

DEFAULT_WATERLINES = {
    # replenish_target：专程补货退出线。safe 仍是满组停采线。
    # 树枝补到 30、燧石补到 20 才收手（用户明确要求），3~39 路过顺手采，满 40 停。
    "cutgrass": {"low": 10, "safe": 40, "stack": 40, "replenish_target": 16, "cn": "干草"},
    "twigs": {"low": 10, "safe": 40, "stack": 40, "replenish_target": 30, "cn": "树枝"},
    "flint": {"low": 3, "safe": 40, "stack": 40, "replenish_target": 20, "cn": "燧石"},
}

# 不许当杂物存仓。基础三件套 + 工具 + 加速装 + 安全口粮。
RESERVE_PROTECTED = {
    "cutgrass", "twigs", "flint",
    "axe", "goldenaxe", "shovel", "goldenshovel", "torch",
    "cane", "orangestaff", "yellowamulet",
    # 自卫反杀的家当：长矛和身上的护甲不能当杂物存走。
    "spear", "armorwood", "armorgrass",
    "green_cap_cooked", "taffy", "meatballs", "carrot", "berries",
}

_HOUSE_BAGS = (6, 10, 11)
_SHORT = {"cutgrass": "草", "twigs": "枝", "flint": "燧"}
_MARK = {"LOW": "缺!", "SWEEP": "顺", "FULL": "满"}


def _eq_prefab(snap):
    eq = snap.get("equipped")
    if isinstance(eq, str):
        return eq
    if isinstance(eq, dict):
        return eq.get("prefab") or eq.get("name")
    return None


def _eq_num(snap):
    eq = snap.get("equipped")
    if not isinstance(eq, dict):
        return 1
    raw = eq.get("num")
    if raw is None:
        raw = eq.get("count")
    if raw is None:
        return 1
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 1


def _is_house_row(it):
    bt = it.get("bag_type")
    if bt is None:
        bt = it.get("bag_key")
    try:
        return int(bt) in _HOUSE_BAGS
    except (TypeError, ValueError):
        return False


def _sum_rows(rows, prefab):
    n = 0
    seen = False
    for it in rows or []:
        if isinstance(it, str):
            if it == prefab:
                n += 1
                seen = True
            continue
        if not isinstance(it, dict) or _is_house_row(it):
            continue
        pf = it.get("prefab") or it.get("name")
        if str(pf or "") != prefab:
            continue
        seen = True
        raw = it.get("num")
        if raw is None:
            raw = it.get("count")
        if raw is None:
            raw = 1
        try:
            n += int(raw)
        except (TypeError, ValueError):
            n += 1
    return n if seen else None


def _prefab_of(obj):
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return obj.get("prefab") or obj.get("name")
    return None


def _worn_count(snap, prefab):
    """穿上/拿在手上的同名装备。同一件不重复计。

    真机全量读通常已把装备栏并进 inventory，所以只在背包口径为 0 时才走这里：
    手上（equipped）、身体护甲槽（body_armor，equip_slot=2）、装备栏明细。
    """
    n = 0
    seen = set()
    eq = snap.get("equipped")
    if _eq_prefab(snap) == prefab:
        oid = eq.get("item_obj_id") if isinstance(eq, dict) else None
        if oid is not None:
            seen.add(oid)
        n += _eq_num(snap)
    body = snap.get("body_armor")
    if _prefab_of(body) == prefab:
        oid = body.get("item_obj_id") if isinstance(body, dict) else None
        if oid is None or oid not in seen:
            if oid is not None:
                seen.add(oid)
            n += 1
    rows = snap.get("equipped_items")
    if isinstance(rows, list):
        for it in rows:
            if not isinstance(it, dict) or _prefab_of(it) != prefab:
                continue
            oid = it.get("item_obj_id")
            if oid is not None:
                if oid in seen:
                    continue
                seen.add(oid)
                n += 1
            elif n <= 0:
                n += 1
    return n


def carried_count(snap, prefab):
    """随身数量。inventory / inventory_items 二选一取较大，不含仓库。

    背包口径为 0 时才补手上/身上：真机全量读已把装备栏并进 inventory，
    这里再无条件加就会把手上的斧头算成 2 把。
    """
    if not isinstance(snap, dict) or not prefab:
        return 0
    prefab = str(prefab)
    from_inv = None
    inv = snap.get("inventory")
    if isinstance(inv, dict):
        if prefab in inv:
            try:
                from_inv = int(inv.get(prefab) or 0)
            except (TypeError, ValueError):
                from_inv = 0
        else:
            from_inv = 0
    elif isinstance(inv, (list, tuple)):
        from_inv = _sum_rows(inv, prefab)
    from_items = _sum_rows(snap.get("inventory_items"), prefab)
    if from_inv is None and from_items is None:
        have = 0
    elif from_inv is None:
        have = from_items or 0
    elif from_items is None:
        have = from_inv
    else:
        have = max(from_inv, from_items)
    if have <= 0:
        have += _worn_count(snap, prefab)
    return max(0, int(have))


def evaluate_waterlines(snap, spec=None):
    spec = DEFAULT_WATERLINES if spec is None else spec
    out = {}
    for prefab, row in (spec or {}).items():
        row = row or {}
        try:
            low = int(row.get("low", 0))
        except (TypeError, ValueError):
            low = 0
        try:
            safe = int(row.get("safe", low))
        except (TypeError, ValueError):
            safe = low
        have = carried_count(snap, prefab)
        if have < low:
            status = "LOW"
        elif have < safe:
            status = "SWEEP"
        else:
            status = "FULL"
        out[prefab] = {
            "have": have,
            "low": low,
            "safe": safe,
            "status": status,
            "need_to_safe": max(0, safe - have),
        }
    return out


def sweep_targets(snap, spec=None):
    wl = evaluate_waterlines(snap, spec)
    return {pref for pref, row in wl.items() if row.get("status") in ("LOW", "SWEEP")}


def low_targets(snap, spec=None):
    """LOW 项按缺口比例从最紧缺到次紧缺。缺口比例 = (low - have) / low。"""
    wl = evaluate_waterlines(snap, spec)
    rows = []
    for pref, row in wl.items():
        if row.get("status") != "LOW":
            continue
        low = row.get("low") or 0
        try:
            low = float(low)
        except (TypeError, ValueError):
            low = 0.0
        have = row.get("have") or 0
        ratio = 1.0 if low <= 0 else (low - float(have)) / low
        rows.append((-ratio, str(pref)))
    rows.sort()
    return [pref for _ratio, pref in rows]


def replenish_target(prefab, spec=None):
    """专程补货退出线。未知项默认 12，不再硬凑 20。"""
    table = DEFAULT_WATERLINES if spec is None else spec
    row = (table or {}).get(str(prefab or "")) or {}
    try:
        return max(0, int(row.get("replenish_target", 12)))
    except (TypeError, ValueError):
        return 12


def is_protected(prefab):
    return str(prefab or "") in RESERVE_PROTECTED


def format_brief(wl):
    """极短一行，如「草12(顺) 枝40(满) 燧5(缺!)」。"""
    if not isinstance(wl, dict) or not wl:
        return ""
    order = [k for k in DEFAULT_WATERLINES if k in wl]
    order += [k for k in wl if k not in order]
    bits = []
    for key in order:
        row = wl.get(key)
        if not isinstance(row, dict):
            continue
        name = _SHORT.get(key)
        if not name:
            name = str((DEFAULT_WATERLINES.get(key) or {}).get("cn") or key)
        try:
            have = int(row.get("have") or 0)
        except (TypeError, ValueError):
            have = 0
        bits.append("%s%s(%s)" % (name, have, _MARK.get(row.get("status"), "?")))
    return " ".join(bits)
