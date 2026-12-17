#!/usr/bin/env python3
"""家园种田与沙盒移植自给。策略、三肥表、动作规划和可注入技能都在这里。

本模块不依赖 skill_pack（避免循环 import）。skill_pack 反过来 re-export，
仓库冷链和注册表从这里取常量与技能类。
"""
import time

import skill_base as SB


# 客户端动作表里的整数码。名字是按钮语义，技能只认这些码，不猜界面。
ACTION_PICK = 8
ACTION_PICKUP = 9
ACTION_DIG = 11
ACTION_PLANT = 30
ACTION_HARVEST = 31
ACTION_FERTILIZE = 50
ACTION_HAMMER = 54
ACTION_TILL = 114
ACTION_DEPLOY_PLANT = 136
ACTION_POUR_WATER = 189
ACTION_POUR_WATER_TILE = 222
ACTION_PLANT_SOIL = 223          # PLANTSOIL2
ACTION_TEND_PLANT = 273          # INTERACT_WITH, tag tendable_farmplant
ACTION_PLANT_SOILS = 329         # PLANTSOILS
# 实机田心那条空 prefab UnitItem 上，114/222 旁边总会再带 196。名字不在动作表里单列，只认这个码。
ACTION_FARM_PLOT = 196
FARM_TILE_ACTIONS = (ACTION_TILL, ACTION_FARM_PLOT, ACTION_POUR_WATER_TILE)

# 2×2 已开垦农田：4 块田心，每块 3×3=9 坑，整片是 6 排 × 6 列 = 36 坑。
FARM_GRID_TILES = 4
PITS_PER_TILE = 9
TOTAL_FARM_PITS = 36
PIT_OFFSETS = (-1.33, 0.0, 1.33)
# 本田坑离田心最远约 1.88；邻田最近的坑约 2.67。2.15 只包住自己的 9 个格。
TILE_MATCH_RADIUS = 2.15
PIT_POINT_MATCH = 0.7
FARM_DROP_PREFABS = frozenset({
    "tomato", "dragonfruit", "tomato_seeds", "dragonfruit_seeds", "seeds",
})

FAMILY_MIN = 4
NUTRIENT_MIN = 24
FACE_THREAT_RADIUS = 4.0
BEEFALO_POOP_RADIUS = 16.0
PERPETUAL_RATIO = (2, 1)  # 番茄:火龙果

# 养分轴：0 催长剂 N1，1 堆肥 N2，2 粪肥 N3。元组是植株对地皮的净变化。
CROP_SPECS = {
    "dragonfruit": {
        "seed_prefab": "dragonfruit_seeds",
        "plant_prefab": "farm_plant_dragonfruit",
        "nutrients": (4, 4, -8),
        "seasons": ("spring", "summer"),
        "cn_name": "火龙果",
    },
    "tomato": {
        "seed_prefab": "tomato_seeds",
        "plant_prefab": "farm_plant_tomato",
        "nutrients": (-2, -2, 4),
        "seasons": ("spring", "summer", "autumn"),
        "cn_name": "番茄",
    },
    "potato": {
        "seed_prefab": "potato_seeds",
        "plant_prefab": "farm_plant_potato",
        "nutrients": (2, 2, -4),
        "seasons": ("autumn", "winter", "spring"),
        "cn_name": "土豆",
    },
    "carrot": {
        "seed_prefab": "carrot_seeds",
        "plant_prefab": "farm_plant_carrot",
        "nutrients": (-4, 2, 2),
        "seasons": ("autumn", "winter", "spring"),
        "cn_name": "胡萝卜",
    },
    "corn": {
        "seed_prefab": "corn_seeds",
        "plant_prefab": "farm_plant_corn",
        "nutrients": (2, -4, 2),
        "seasons": ("spring", "summer", "autumn"),
        "cn_name": "玉米",
    },
    "pumpkin": {
        "seed_prefab": "pumpkin_seeds",
        "plant_prefab": "farm_plant_pumpkin",
        "nutrients": (-4, 2, 2),
        "seasons": ("autumn", "winter"),
        "cn_name": "南瓜",
    },
    "watermelon": {
        "seed_prefab": "watermelon_seeds",
        "plant_prefab": "farm_plant_watermelon",
        "nutrients": (4, -2, -2),
        "seasons": ("spring", "summer"),
        "cn_name": "西瓜",
    },
    "eggplant": {
        "seed_prefab": "eggplant_seeds",
        "plant_prefab": "farm_plant_eggplant",
        "nutrients": (2, 2, -4),
        "seasons": ("autumn", "spring"),
        "cn_name": "茄子",
    },
    "asparagus": {
        "seed_prefab": "asparagus_seeds",
        "plant_prefab": "farm_plant_asparagus",
        "nutrients": (2, -4, 2),
        "seasons": ("winter", "spring"),
        "cn_name": "芦笋",
    },
    "garlic": {
        "seed_prefab": "garlic_seeds",
        "plant_prefab": "farm_plant_garlic",
        "nutrients": (4, -8, 4),
        "seasons": ("spring", "summer", "autumn", "winter"),
        "cn_name": "大蒜",
    },
    "onion": {
        "seed_prefab": "onion_seeds",
        "plant_prefab": "farm_plant_onion",
        "nutrients": (-8, 4, 4),
        "seasons": ("summer", "autumn"),
        "cn_name": "洋葱",
    },
    "pepper": {
        "seed_prefab": "pepper_seeds",
        "plant_prefab": "farm_plant_pepper",
        "nutrients": (4, 4, -8),
        "seasons": ("summer", "autumn"),
        "cn_name": "辣椒",
    },
    "pomegranate": {
        "seed_prefab": "pomegranate_seeds",
        "plant_prefab": "farm_plant_pomegranate",
        "nutrients": (-8, 4, 4),
        "seasons": ("spring", "summer"),
        "cn_name": "石榴",
    },
    "durian": {
        "seed_prefab": "durian_seeds",
        "plant_prefab": "farm_plant_durian",
        "nutrients": (4, -8, 4),
        "seasons": ("spring",),
        "cn_name": "榴莲",
    },
}

# 每轴按优先级排列，不是按数值排序。N3 便便桶必须压过鸟粪和生便便。
FERTILIZER_SPECS = {
    0: (
        ("soil_amender_spoiled", 32),
        ("soil_amender_fermented", 16),
        ("soil_amender_stale", 16),
        ("soil_amender_fresh", 8),
        ("soil_amender", 8),
        ("spoiled_fish", 16),
        ("spoiled_fish_small", 8),
        ("treegrowthsolution", 32),
        ("glommerfuel", 8),
    ),
    1: (
        ("compost", 24),
        ("spoiled_food", 8),
        ("rottenegg", 16),
        ("glommerfuel", 8),
    ),
    2: (
        ("fertilizer", 16),
        ("guano", 16),
        ("poop", 8),
        ("glommerfuel", 8),
    ),
}
# 便便桶一格 10 次耐久，每次仍是 16 点粪肥。其它肥料一格一次。
FERTILIZER_USES = {"fertilizer": 10}
NUTRIENT_AXES = ("n1", "n2", "n3")

# 没发酵完的催长剂起子进永鲜仓库就永远停在这一档。腐熟成品不在这张表里。
NO_WAREHOUSE_FERMENT_PREFABS = frozenset({
    "soil_amender",
    "soil_amender_fresh",
    "soil_amender_stale",
    "soil_amender_fermented",
})

_SEED_PREFABS = tuple(spec["seed_prefab"] for spec in CROP_SPECS.values())
_SOIL_AMENDER_PREFABS = (
    "soil_amender",
    "soil_amender_fresh",
    "soil_amender_stale",
    "soil_amender_fermented",
    "soil_amender_spoiled",
)
_DUG_PREFABS = (
    "dug_grass",
    "dug_sapling",
    "dug_berrybush",
    "dug_berrybush2",
    "dug_berrybush_juicy",
)
FARM_PROTECTED_PREFABS = frozenset(
    _SEED_PREFABS + _SOIL_AMENDER_PREFABS + _DUG_PREFABS + (
        "seeds",
        "farm_plow_item",
        "farm_hoe",
        "golden_farm_hoe",
        "wateringcan",
        "premiumwateringcan",
        "fertilizer",
        "compost",
        "poop",
        "guano",
        "boneshard",
        "shovel",
        "goldenshovel",
        "hammer",
        "plantregistryhat",
    )
)

_HOSTILE_EXACT = {
    "hound", "firehound", "icehound", "spider", "spider_warrior",
    "frog", "tentacle", "tallbird", "leif", "treeguard",
    "crawlinghorror", "terrorbeak", "killerbee", "bee", "mosquito",
    "merm", "walrus", "knight", "bishop", "rook", "deerclops",
    "bearger", "dragonfly", "moose",
}
_HOSTILE_PREFIXES = ("leif_", "treeguard_", "spider", "hound")
_CROP_PRODUCTS = tuple(CROP_SPECS.keys())
_WATER_CANS = ("premiumwateringcan", "wateringcan")
_SHOVELS = ("goldenshovel", "shovel")
_HAMMERS = ("hammer",)
DEFAULT_FORAGE_QUOTA = {
    "dug_sapling": 2,
    "dug_grass": 2,
    "dug_berrybush": 2,
    "poop": 6,
}
# 沙盒挖苗的标准配额。浆果三种 dug_* 都记在 dug_berrybush 这一格上。
TRANSPLANT_TARGET_QUOTA = {
    "dug_grass": 40,
    "dug_sapling": 40,
    "dug_berrybush": 40,
}
TRANSPLANT_KINDS = ("dug_sapling", "dug_grass", "dug_berrybush")
_HOME_MAINTAIN_OPS = (
    "clear_weeds",
    "tend_talk",
    "harvest_giant",
    "harvest_mature",
    "fertilize_soil",
    "water_soil",
    "fertilize_barren_transplants",
    "harvest_transplants",
    "plant_seeds",
    "plant_transplants",
    "deposit_harvest",
)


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
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return str(obj.get("prefab") or obj.get("name") or "")
    return ""


def _int_val(value, default=None):
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _num_val(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _action_set(unit):
    """没给 actions 就当没有可执行动作，绝不把缺字段猜成能对话。"""
    if not isinstance(unit, dict) or "actions" not in unit:
        return set()
    acts = unit.get("actions")
    if not isinstance(acts, (list, tuple, set)):
        return set()
    out = set()
    for item in acts:
        got = _int_val(item)
        if got is not None:
            out.add(got)
    return out


def _scene(obs):
    if not isinstance(obs, dict):
        return ""
    return str(obs.get("scene_kind") or obs.get("scene") or "").strip().lower()


def _inv(snap):
    if not isinstance(snap, dict):
        return {}
    out = {}
    inv = snap.get("inventory")
    if isinstance(inv, dict):
        for key, val in inv.items():
            got = _int_val(val, 0)
            out[str(key)] = got if got is not None else 0
    for it in snap.get("inventory_items") or []:
        if not isinstance(it, dict):
            continue
        pref = _prefab(it)
        if not pref or pref in out:
            continue
        got = _int_val(it.get("num") or it.get("count"), 1)
        out[pref] = got if got is not None else 1
    return out


def _count(snap, prefab):
    if not isinstance(snap, dict):
        return 0
    if prefab in snap and not isinstance(snap.get(prefab), (dict, list)):
        got = _int_val(snap.get(prefab))
        if got is not None:
            return got
    return _inv(snap).get(prefab, 0)


def _has_any(snap, names):
    for name in names:
        if _count(snap, name) > 0:
            return True
    equipped = snap.get("equipped") if isinstance(snap, dict) else None
    pref = equipped if isinstance(equipped, str) else _prefab(equipped)
    return pref in set(names)


def _free_slots(obs):
    if not isinstance(obs, dict):
        return None
    for key in ("bag_free_slots", "free_slots"):
        if obs.get(key) is None:
            continue
        got = _int_val(obs.get(key))
        if got is not None:
            return got
    return None


def _unit_dist(obs, unit):
    if not isinstance(unit, dict):
        return None
    dist = _num_val(unit.get("dist"))
    if dist is not None:
        return dist
    origin = _xz(obs.get("position") if isinstance(obs, dict) else None)
    point = _xz(unit)
    if origin is None or point is None:
        return None
    dx = origin[0] - point[0]
    dz = origin[1] - point[1]
    return (dx * dx + dz * dz) ** 0.5


def _xz(pos):
    if isinstance(pos, dict):
        x = pos.get("x")
        z = pos.get("z", pos.get("y"))
    elif isinstance(pos, (list, tuple)) and len(pos) >= 2:
        x = pos[0]
        z = pos[2] if len(pos) > 2 else pos[1]
    else:
        return None
    x = _num_val(x)
    z = _num_val(z)
    if x is None or z is None:
        return None
    return x, z


def _dist_xz(a, b):
    if a is None or b is None:
        return None
    dx = a[0] - b[0]
    dz = a[1] - b[1]
    return (dx * dx + dz * dz) ** 0.5


def _unit_id(unit):
    if not isinstance(unit, dict):
        return None
    for key in ("unit_id", "id", "uid", "obj", "addr"):
        if unit.get(key) is not None:
            return (key, str(unit.get(key)))
    return ("obj", id(unit))


def _nearby(obs):
    if not isinstance(obs, dict):
        return []
    rows = obs.get("nearby")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def is_farm_protected(prefab):
    """种子、农具、未发酵催长剂、挖起来的苗。pattern 兜住表外变体。"""
    pref = str(prefab or "")
    if not pref:
        return False
    if pref in FARM_PROTECTED_PREFABS:
        return True
    if pref == "seeds" or pref.endswith("_seeds"):
        return True
    if pref.startswith("soil_amender"):
        return True
    if pref.startswith("dug_grass") or pref.startswith("dug_sapling"):
        return True
    if pref.startswith("dug_berrybush"):
        return True
    return False


def warehouse_rejects(prefab):
    """永鲜仓库拒收还在发酵的催长剂起子。腐熟 soil_amender_spoiled 可以进。"""
    return str(prefab or "") in NO_WAREHOUSE_FERMENT_PREFABS


def should_protect_farm(protect_farming=False, goal_mode=None):
    if protect_farming:
        return True
    return str(goal_mode or "") == "home_farm"


def _crop_stem(prefab):
    """farm_plant_tomato / farm_plant_dragonfruit_build → 作物名。

    实机火龙果植株是 farm_plant_dragonfruit_build，去掉 _build 才对得上表。
    """
    pref = str(prefab or "")
    if not pref.startswith("farm_plant_"):
        return None
    stem = pref[len("farm_plant_"):]
    if stem.endswith("_build"):
        stem = stem[: -len("_build")]
    return stem or None


def is_farm_plant(unit):
    """植株。farm_plant_dragonfruit 与 farm_plant_dragonfruit_build 都算。"""
    return _crop_stem(_prefab(unit)) is not None


def crop_name_of(unit):
    """植株归类。火龙果的 _build 后缀映射回 dragonfruit，不是另一种作物。"""
    pref = unit if isinstance(unit, str) else _prefab(unit)
    stem = _crop_stem(pref)
    if not stem:
        return None
    return stem


def seed_prefab_for(crop):
    spec = CROP_SPECS.get(str(crop or "")) or {}
    seed = spec.get("seed_prefab")
    if seed:
        return seed
    text = str(crop or "").strip()
    if not text:
        return ""
    if text.endswith("_seeds"):
        return text
    return text + "_seeds"


def needs_tend_talk(unit):
    """每个生长阶段的照料对话只认 273。没有这个码就不是该说话的那一株。"""
    return is_farm_plant(unit) and ACTION_TEND_PLANT in _action_set(unit)


def is_weed_or_debris(unit):
    pref = _prefab(unit)
    return pref.startswith("weed_") or pref == "farm_soil_debris"


def is_oversized_prefab(obj):
    """巨大化果实。*_oversized / *_oversized_rotten 算，打蜡展示 *_oversized_waxed 不算。"""
    pref = _prefab(obj)
    if not pref or pref.endswith("_oversized_waxed"):
        return False
    return pref.endswith("_oversized") or pref.endswith("_oversized_rotten")


def is_giant_crop(unit):
    """地上待锤子拆的巨大作物。植株或巨大化 prefab，且动作含 54。

    打蜡展示用 *_oversized_waxed 不拆。背上的巨果还没落地时没有 54，这里不算。
    """
    pref = _prefab(unit)
    if pref.endswith("_oversized_waxed"):
        return False
    if not (is_farm_plant(unit) or is_oversized_prefab(unit)):
        return False
    return ACTION_HAMMER in _action_set(unit)


def is_mature_crop(unit):
    if not is_farm_plant(unit) or is_giant_crop(unit):
        return False
    acts = _action_set(unit)
    return ACTION_PICK in acts or ACTION_HARVEST in acts


def _blank_prefab(unit):
    """实机空土坑 / 田心的 prefab 是 None 或空字符串，不是缺字段猜出来的。"""
    if isinstance(unit, str):
        return unit == ""
    if not isinstance(unit, dict) or "prefab" not in unit:
        return False
    pref = unit.get("prefab")
    return pref is None or pref == ""


def _has_plant_soil_action(unit):
    acts = _action_set(unit)
    return ACTION_PLANT_SOIL in acts or ACTION_PLANT_SOILS in acts


def is_farm_soil(unit):
    """耕地土。farm_soil，或实机 prefab 为空且动作含 223/329 的空土坑。

    收获后的旧坑、田边装饰也会 prefab=""，但 actions=[]。那种不是土。
    """
    if _prefab(unit) == "farm_soil":
        return True
    return _blank_prefab(unit) and _has_plant_soil_action(unit)


def is_plantable_pit(unit):
    """可下种的空土坑。只认 223/329，不把 actions=[] 的空 prefab 算进去。"""
    if not _has_plant_soil_action(unit):
        return False
    return _prefab(unit) in ("", "farm_soil")


def is_farm_tile(unit):
    """一块已开垦农田的中心。水分地皮，或空 prefab 且动作含 114/196/222。"""
    if not isinstance(unit, dict):
        return False
    if _prefab(unit) == "farm_soil_moisture":
        return True
    if not _blank_prefab(unit):
        return False
    acts = _action_set(unit)
    return any(code in acts for code in FARM_TILE_ACTIONS)


def is_farm_drop(unit):
    """地上的果实或种子。没有拾取码 9 的同名实体不算掉落。

    带 54 的巨大作物即使也有 9，也不能当普通掉落捡，否则会重新背回身上。
    """
    if is_giant_crop(unit):
        return False
    return _prefab(unit) in FARM_DROP_PREFABS and ACTION_PICKUP in _action_set(unit)


def carried_giant_prefab(snap):
    """正在背负的巨大作物 prefab。没有就 None。

    重物在 body_armor，或 equipped_items 里 equip_slot==2 /
    (bag_type==3 且 slot==1)，或装备栏里任意 *_oversized。
    打蜡展示用 *_oversized_waxed 不当成背上的巨果。
    """
    if not isinstance(snap, dict):
        return None

    def _pref_of(item):
        if isinstance(item, str):
            return item if is_oversized_prefab(item) else ""
        if isinstance(item, dict) and is_oversized_prefab(item):
            return _prefab(item)
        return ""

    def _heavy(item):
        if not isinstance(item, dict):
            return False
        equip_slot = _int_val(item.get("equip_slot"))
        bag_type = _int_val(item.get("bag_type"))
        slot = _int_val(item.get("slot"))
        return equip_slot == 2 or (bag_type == 3 and slot == 1)

    body_pref = _pref_of(snap.get("body_armor"))
    if body_pref:
        return body_pref
    rows = snap.get("equipped_items")
    if not isinstance(rows, list):
        return None
    loose = ""
    for it in rows:
        pref = _pref_of(it)
        if not pref:
            continue
        # 重物槽优先；装备栏里其它 *_oversized 也算背上了。
        if _heavy(it) or is_oversized_prefab(it):
            if _heavy(it):
                return pref
            if not loose:
                loose = pref
    return loose or None


def is_clearable_debris(unit):
    return _prefab(unit) == "farm_soil_debris" and ACTION_DIG in _action_set(unit)


def _transplant_kind(prefab):
    dug = transplant_source_kind(prefab)
    if dug == "dug_grass":
        return "grass"
    if dug == "dug_sapling":
        return "sapling"
    if dug == "dug_berrybush":
        return "berry"
    return None


def is_transplant_source(unit):
    return _transplant_kind(_prefab(unit)) is not None and ACTION_DIG in _action_set(unit)


def is_barren_transplant(unit):
    kind = _transplant_kind(_prefab(unit))
    # 树枝苗不吃肥。只有草丛和浆果丛缺肥时才出现施肥动作。
    return kind in ("grass", "berry") and ACTION_FERTILIZE in _action_set(unit)


def is_harvestable_transplant(unit):
    return _transplant_kind(_prefab(unit)) is not None and ACTION_PICK in _action_set(unit)


def transplant_dug_kind(prefab):
    """背包/仓库里的挖苗归到 40 配额键。其它 prefab 返回 None。

    dug_berrybush / dug_berrybush2 / dug_berrybush_juicy 都算 dug_berrybush。
    """
    pref = str(prefab or "")
    if not pref:
        return None
    if pref == "dug_grass" or pref.startswith("dug_grass_"):
        return "dug_grass"
    if pref == "dug_sapling" or pref.startswith("dug_sapling_"):
        return "dug_sapling"
    if (
        pref in ("dug_berrybush", "dug_berrybush2", "dug_berrybush_juicy")
        or pref.startswith("dug_berrybush")
    ):
        return "dug_berrybush"
    return None


# 沙盒野生株常带数字后缀（grass1 / sapling1 / berrybush1）。这三类不是草丛。
_NOT_GRASS_SOURCE = ("grassgekko", "broken_grass", "withered_grass")


def transplant_source_kind(prefab):
    """地上的草、树枝苗、浆果丛对应哪一类挖苗。dug_* 本身不是源。

    兼容 grass* / sapling* / berrybush*。排除草壁虎、断草、枯草、
    cutgrass 和已经进包的 dug_grass / dug_sapling / dug_berrybush*。
    """
    pref = str(prefab or "")
    if not pref or pref.startswith("dug_") or pref.startswith("cut"):
        return None
    if pref.startswith(_NOT_GRASS_SOURCE):
        return None
    if pref.startswith("grass"):
        return "dug_grass"
    if pref.startswith("sapling"):
        return "dug_sapling"
    if pref.startswith("berrybush"):
        return "dug_berrybush"
    return None


def is_beefalo(unit):
    return _prefab(unit) == "beefalo_build"


def is_poop_loot(unit):
    return _prefab(unit) == "poop" and ACTION_PICKUP in _action_set(unit)


def _hostile_name(prefab):
    pref = str(prefab or "")
    if not pref:
        return False
    if pref in _HOSTILE_EXACT:
        return True
    return any(pref.startswith(prefix) for prefix in _HOSTILE_PREFIXES)


def _face_threat(obs):
    """贴脸才算不安全。远处的猎犬不挡顺路挖苗。"""
    if not isinstance(obs, dict):
        return False
    hostiles = obs.get("hostiles") if isinstance(obs.get("hostiles"), list) else []
    hostile_ids = set()
    for unit in hostiles:
        if not isinstance(unit, dict):
            continue
        hostile_ids.add(id(unit))
        dist = _unit_dist(obs, unit)
        if dist is None or dist <= FACE_THREAT_RADIUS:
            return True
    for unit in _nearby(obs):
        if id(unit) in hostile_ids:
            continue
        if not _hostile_name(_prefab(unit)):
            continue
        dist = _unit_dist(obs, unit)
        if dist is not None and dist <= FACE_THREAT_RADIUS:
            return True
    return False


def _needs_water(unit):
    if not isinstance(unit, dict):
        return False
    if unit.get("needs_water") is True or unit.get("moisture_stress") is True:
        return True
    for key in ("moisture", "water"):
        val = _num_val(unit.get(key))
        if val is not None and val < 25:
            return True
    acts = _action_set(unit)
    return ACTION_POUR_WATER in acts or ACTION_POUR_WATER_TILE in acts


def _season_of(obs, default="autumn"):
    if not isinstance(obs, dict):
        return default
    for key in ("season", "world_season"):
        text = str(obs.get(key) or "").strip().lower()
        if text:
            return text
    return default


def _crop_by_seed(prefab):
    pref = str(prefab or "")
    if pref in CROP_SPECS:
        return pref
    for name, spec in CROP_SPECS.items():
        if spec["seed_prefab"] == pref:
            return name
    return None


def _available_seeds(seeds_avail):
    counts = {name: 0 for name in CROP_SPECS}
    if not isinstance(seeds_avail, dict):
        return counts
    for key, val in seeds_avail.items():
        crop = _crop_by_seed(key)
        got = _int_val(val, 0) or 0
        if crop and got > 0:
            counts[crop] += got
    return counts


def _in_season(crop, season):
    if not season:
        return True
    seasons = CROP_SPECS.get(crop, {}).get("seasons") or ()
    return season in seasons


def net_nutrients(counts):
    """按实际株数算三肥净变化。不够 2:1 时这里就是真账，不假装是 (0,0,0)。"""
    total = [0, 0, 0]
    if not isinstance(counts, dict):
        return (0, 0, 0)
    for crop, num in counts.items():
        spec = CROP_SPECS.get(crop)
        got = _int_val(num, 0) or 0
        if not spec or got <= 0:
            continue
        formula = spec["nutrients"]
        for idx in range(3):
            total[idx] += int(formula[idx]) * got
    return (total[0], total[1], total[2])


def find_farm_tiles(units):
    """按 (round(x), round(z)) 去重，返回田心列表。

    同一中心上会同时有 farm_soil_moisture 和一条空 prefab 的 UnitItem。
    水分地皮优先当代表，坐标用它的。
    """
    buckets = {}
    for unit in units or []:
        if not is_farm_tile(unit):
            continue
        point = _xz(unit)
        if point is None:
            continue
        key = (int(round(point[0])), int(round(point[1])))
        row = buckets.get(key)
        if row is None:
            buckets[key] = {
                "x": point[0],
                "z": point[1],
                "key": key,
                "unit": unit,
                "prefab": _prefab(unit),
            }
            continue
        if _prefab(unit) == "farm_soil_moisture" and row.get("prefab") != "farm_soil_moisture":
            row["x"] = point[0]
            row["z"] = point[1]
            row["unit"] = unit
            row["prefab"] = "farm_soil_moisture"
    rows = list(buckets.values())
    rows.sort(key=lambda item: (item["key"][1], item["key"][0]))
    return rows


def iter_pit_points(cx, cz):
    """一块田的 3×3 理论坑位。dx, dz ∈ {-1.33, 0, +1.33}。"""
    for dz in PIT_OFFSETS:
        for dx in PIT_OFFSETS:
            yield (cx + dx, cz + dz)


def _units_on_tile(units, cx, cz, radius=TILE_MATCH_RADIUS):
    found = []
    center = (cx, cz)
    for unit in units or []:
        if not isinstance(unit, dict):
            continue
        point = _xz(unit)
        if point is None:
            continue
        dist = _dist_xz(point, center)
        if dist is not None and dist <= radius:
            found.append(unit)
    return found


def tile_pit_report(units, cx, cz):
    """一块田的空坑 / 植株 / 杂物 / 缺坑，以及离已有坑最远的理论格点。"""
    on_tile = _units_on_tile(units, cx, cz)
    empty = [unit for unit in on_tile if is_plantable_pit(unit)]
    plants = [unit for unit in on_tile if is_farm_plant(unit)]
    debris = [unit for unit in on_tile if _prefab(unit) == "farm_soil_debris"]
    occupied_pts = []
    for unit in empty + plants:
        point = _xz(unit)
        if point is not None:
            occupied_pts.append(point)
    missing = []
    for cand in iter_pit_points(cx, cz):
        if any(
            (dist is not None and dist <= PIT_POINT_MATCH)
            for dist in (_dist_xz(cand, occ) for occ in occupied_pts)
        ):
            continue
        if occupied_pts:
            nearest = min(
                (dist if dist is not None else 99.0)
                for dist in (_dist_xz(cand, occ) for occ in occupied_pts)
            )
        else:
            nearest = _dist_xz(cand, (cx, cz)) or 0.0
        missing.append((nearest, cand))
    missing.sort(key=lambda item: (-item[0], item[1][0], item[1][1]))
    occupied = len(empty) + len(plants)
    return {
        "x": cx,
        "z": cz,
        "empty": len(empty),
        "plants": len(plants),
        "debris": len(debris),
        "occupied": occupied,
        "missing": max(0, PITS_PER_TILE - occupied),
        "missing_points": [point for _dist, point in missing],
        "empty_units": empty,
        "plant_units": plants,
        "debris_units": debris,
    }


def _cluster_rows(pits, axis="z", row_tol=0.65):
    """按 axis 聚类。相近 row_tol 归同一排，排按该轴从小到大。"""
    idx = 0 if str(axis) == "x" else 1
    other = 1 - idx
    keyed = []
    for order, pit in enumerate(pits or []):
        point = _xz(pit)
        if point is None:
            continue
        keyed.append((point, pit, order))
    keyed.sort(key=lambda item: (item[0][idx], item[0][other], item[2]))
    rows = []
    for point, pit, order in keyed:
        if not rows:
            rows.append({"anchor": point[idx], "items": [(point, pit, order)]})
            continue
        anchor = rows[-1]["anchor"]
        if abs(point[idx] - anchor) <= float(row_tol):
            rows[-1]["items"].append((point, pit, order))
            vals = [item[0][idx] for item in rows[-1]["items"]]
            rows[-1]["anchor"] = sum(vals) / float(len(vals))
        else:
            rows.append({"anchor": point[idx], "items": [(point, pit, order)]})
    return rows, other


ROW_PATTERNS = ("1to1", "2to1")
_ROW_PATTERN_ALIASES = {
    "1to1": "1to1",
    "alternating": "1to1",
    "alternating_1to1": "1to1",
    "2to1": "2to1",
    "perpetual": "2to1",
    "perpetual_2to1": "2to1",
}


def normalize_row_pattern(pattern):
    """排型只留 1to1 / 2to1。alternating*、perpetual* 是旧名字。"""
    key = str(pattern or "1to1").strip().lower()
    return _ROW_PATTERN_ALIASES.get(key, "1to1")


def _row_crop(pattern, row_i, primary, secondary):
    if pattern == "2to1":
        # 每块 3×3 是三排：secondary, primary, secondary。再下一块照样循环。
        return primary if (row_i % 3) == 1 else secondary
    return primary if row_i % 2 == 0 else secondary


def assign_row_pattern(pits, pattern="1to1", primary="dragonfruit", secondary="tomato",
                       axis="z", row_tol=0.55):
    """按排分配作物。每排全是同一种，排内沿另一轴蛇形。

    1to1：偶数排 primary，奇数排 secondary。6 排是 18+18。
    2to1：每 3 排循环 secondary, primary, secondary。默认火龙果/番茄时
    6 排是番茄、火龙果、番茄、番茄、火龙果、番茄，共 24 番茄 + 12 火龙果。
    每块 3×3 正好 6 番茄 + 3 火龙果，三肥净变化 (0, 0, 0)。
    """
    primary = str(primary or "dragonfruit")
    secondary = str(secondary or "tomato")
    pattern = normalize_row_pattern(pattern)
    rows, other = _cluster_rows(pits, axis=axis, row_tol=row_tol)
    plan = []
    for row_i, row in enumerate(rows):
        crop = _row_crop(pattern, row_i, primary, secondary)
        items = list(row["items"])
        items.sort(key=lambda item: (item[0][other], item[2]), reverse=(row_i % 2 == 1))
        for point, pit, _order in items:
            plan.append({
                "pit": pit,
                "row": row_i,
                "crop": crop,
                "seed_prefab": seed_prefab_for(crop),
                "x": point[0],
                "z": point[1],
            })
    return plan


def assign_alternating_rows(pits, primary="dragonfruit", secondary="tomato",
                            axis="z", row_tol=0.55):
    """一排 primary、一排 secondary。兼容旧调用，内部就是 1to1。"""
    return assign_row_pattern(
        pits, pattern="1to1", primary=primary, secondary=secondary,
        axis=axis, row_tol=row_tol,
    )


def _plan_point(step):
    if not isinstance(step, dict):
        return None
    if step.get("x") is not None and step.get("z") is not None:
        point = _xz((step.get("x"), step.get("z")))
        if point is not None:
            return point
    return _xz(step.get("pit"))


def verify_planted_rows(units, plan, axis="z", row_tol=0.55, match_dist=0.55):
    """播后纯内存对账。每个计划坑只认距离内、且落在同一排上的最近植株。

    错种和漏坑都让该排 ok=False。邻排植株超出 match_dist 不算本坑种上了。
    """
    idx = 0 if str(axis) == "x" else 1
    try:
        tol = float(row_tol)
    except (TypeError, ValueError):
        tol = 0.55
    try:
        limit = float(match_dist)
    except (TypeError, ValueError):
        limit = 0.55
    plants = [u for u in (units or []) if is_farm_plant(u)]
    by_row = {}
    for order, step in enumerate(plan or []):
        if not isinstance(step, dict):
            continue
        by_row.setdefault(step.get("row"), []).append((order, step))
    rows_out = []
    wrong = []
    missing = []
    total_matched = 0
    used = set()
    for row_i in sorted(by_row, key=lambda key: (key is None, key if isinstance(key, int) else 0, str(key))):
        steps = [step for _order, step in by_row[row_i]]
        expected_crop = steps[0].get("crop") if steps else None
        matched = 0
        row_wrong = []
        row_missing = []
        for step in steps:
            point = _plan_point(step)
            want = step.get("crop")
            if point is None:
                item = {"x": None, "z": None, "row": row_i, "expected": want}
                row_missing.append(item)
                missing.append(dict(item))
                continue
            best_i = None
            best_d = None
            for plant_i, plant in enumerate(plants):
                if plant_i in used:
                    continue
                other = _xz(plant)
                dist = _dist_xz(point, other) if other else None
                if dist is None or dist > limit:
                    continue
                if abs(other[idx] - point[idx]) > tol:
                    continue
                if best_i is None or dist < best_d:
                    best_i = plant_i
                    best_d = dist
            if best_i is None:
                item = {"x": point[0], "z": point[1], "row": row_i, "expected": want}
                row_missing.append(item)
                missing.append(dict(item))
                continue
            used.add(best_i)
            actual = crop_name_of(plants[best_i])
            if actual == want:
                matched += 1
                total_matched += 1
                continue
            item = {
                "x": point[0],
                "z": point[1],
                "crop": actual,
                "expected": want,
                "row": row_i,
            }
            row_wrong.append(item)
            wrong.append(dict(item))
        rows_out.append({
            "row": row_i,
            "expected_crop": expected_crop,
            "expected_count": len(steps),
            "matched": matched,
            "wrong": row_wrong,
            "missing": row_missing,
            "ok": not row_wrong and not row_missing,
        })
    return {
        "ok": not wrong and not missing,
        "rows": rows_out,
        "total_expected": sum(row["expected_count"] for row in rows_out),
        "total_matched": total_matched,
        "wrong": wrong,
        "missing": missing,
    }


def _grid_origin(origin):
    point = _xz(origin)
    if point is not None:
        return point
    if isinstance(origin, (list, tuple)) and len(origin) >= 2:
        return _xz(origin)
    return None


def _obstacle_points(obstacles):
    points = []
    for item in obstacles or []:
        point = _xz(item)
        if point is not None:
            points.append(point)
    return points


def plan_transplant_grid(origin, rows=5, cols=8, spacing=1.5, obstacles=None,
                         obstacle_radius=1.15, skip_blocked=False):
    """从 origin 铺 rows×cols 等距格，默认 5×8=40。

    偶数行从左到右，奇数行从右到左，少折返。
    距离任一障碍 <= obstacle_radius 的格 blocked=True。
    skip_blocked 为真时这些格不进返回列表。
    """
    point = _grid_origin(origin)
    if point is None:
        return []
    ox, oz = point
    try:
        row_n = max(0, int(rows))
    except (TypeError, ValueError):
        row_n = 5
    try:
        col_n = max(0, int(cols))
    except (TypeError, ValueError):
        col_n = 8
    try:
        step = float(spacing)
    except (TypeError, ValueError):
        step = 1.5
    try:
        radius = float(obstacle_radius)
    except (TypeError, ValueError):
        radius = 1.15
    blocked_pts = _obstacle_points(obstacles)
    planned = []
    for row_i in range(row_n):
        cols_iter = range(col_n) if row_i % 2 == 0 else range(col_n - 1, -1, -1)
        for col_i in cols_iter:
            x = ox + col_i * step
            z = oz + row_i * step
            blocked = False
            for obs in blocked_pts:
                dist = _dist_xz((x, z), obs)
                if dist is not None and dist <= radius:
                    blocked = True
                    break
            if blocked and skip_blocked:
                continue
            planned.append({
                "row": row_i,
                "col": col_i,
                "x": x,
                "z": z,
                "blocked": blocked,
            })
    return planned


def plan_three_transplant_zones(origin, rows=5, cols=8, spacing=1.5, zone_gap=3.0,
                                obstacles=None, layout="horizontal",
                                obstacle_radius=1.15, skip_blocked=False):
    """树枝、草、浆果三块对齐矩阵。区与区之间留 zone_gap 通道，不重叠。

    layout=horizontal 沿 X 并排；vertical 沿 Z 纵排。
    顺序固定：dug_sapling、dug_grass、dug_berrybush。
    """
    point = _grid_origin(origin)
    if point is None:
        return {}
    try:
        gap = float(zone_gap)
    except (TypeError, ValueError):
        gap = 3.0
    try:
        step = float(spacing)
    except (TypeError, ValueError):
        step = 1.5
    try:
        row_n = max(0, int(rows))
    except (TypeError, ValueError):
        row_n = 5
    try:
        col_n = max(0, int(cols))
    except (TypeError, ValueError):
        col_n = 8
    span_x = max(0, col_n - 1) * step
    span_z = max(0, row_n - 1) * step
    vertical = str(layout or "horizontal").strip().lower() in (
        "vertical", "v", "column", "z",
    )
    zones = {}
    for index, kind in enumerate(TRANSPLANT_KINDS):
        if vertical:
            origin_i = (point[0], point[1] + index * (span_z + gap))
        else:
            origin_i = (point[0] + index * (span_x + gap), point[1])
        cells = plan_transplant_grid(
            origin_i, rows=row_n, cols=col_n, spacing=step,
            obstacles=obstacles, obstacle_radius=obstacle_radius,
            skip_blocked=skip_blocked,
        )
        for cell in cells:
            cell["kind"] = kind
        zones[kind] = cells
    return zones


def _slots_alternating_rows(planted, primary, secondary, row_width=6):
    """计数已经是 1:1 时，能排满 6 格就按排交替，否则逐格交替。"""
    left_p = int(planted.get(primary, 0) or 0)
    left_s = int(planted.get(secondary, 0) or 0)
    if left_p <= 0 and left_s <= 0:
        return []
    if (
        row_width > 1
        and left_p == left_s
        and left_p % row_width == 0
    ):
        plan = []
        for _i in range(left_p // row_width):
            plan.extend([primary] * row_width)
            plan.extend([secondary] * row_width)
        return plan
    plan = []
    while left_p > 0 or left_s > 0:
        if left_p > 0:
            plan.append(primary)
            left_p -= 1
        if left_s > 0:
            plan.append(secondary)
            left_s -= 1
    return plan


def plan_plot_layout(seeds_avail, season="autumn", priority=("dragonfruit", "tomato"),
                     slots=9, num_plots=1, layout_mode="perpetual_2to1"):
    """两种配方。

    默认 perpetual_2to1：番茄:火龙果 = 2:1，三肥净变化是 (0,0,0)。
    单地块 9 格是 6+3，火龙果家族不到 4，family_ok 为假。
    双地块 18 格是 12+6，两个家族都满 4。

    alternating_1to1：一排火龙果一排番茄。36 坑、种子够时正好 18+18。
    1:1 不是永动机，net_nutrients 按真实株数报，不假装是 (0,0,0)。

    种子不够就回退当季其它种子，并按实际配比算净消耗。
    """
    try:
        slot_n = max(0, int(slots))
    except (TypeError, ValueError):
        slot_n = 0
    try:
        plots = max(1, int(num_plots))
    except (TypeError, ValueError):
        plots = 1
    total = slot_n * plots
    season = str(season or "autumn")
    avail = _available_seeds(seeds_avail)
    prio = [name for name in (priority or ()) if name in CROP_SPECS]
    counts = {name: 0 for name in CROP_SPECS}
    used = {name: 0 for name in CROP_SPECS}

    mode = str(layout_mode or "perpetual_2to1").strip().lower().replace("-", "_")
    alternating = mode in ("alternating_1to1", "alternating", "1to1", "one_to_one")
    primary = prio[0] if prio else "dragonfruit"
    secondary = prio[1] if len(prio) > 1 else (
        "tomato" if primary != "tomato" else "dragonfruit"
    )
    if (
        alternating and total > 0
        and primary in CROP_SPECS and secondary in CROP_SPECS and primary != secondary
    ):
        pairs = min(total // 2, avail.get(primary, 0), avail.get(secondary, 0))
        if pairs > 0:
            used[primary] = pairs
            used[secondary] = pairs
            counts[primary] = pairs
            counts[secondary] = pairs
    perpetual = (not alternating) and "tomato" in prio and "dragonfruit" in prio
    if perpetual and total > 0:
        groups = min(
            total // 3,
            avail.get("tomato", 0) // PERPETUAL_RATIO[0],
            avail.get("dragonfruit", 0) // PERPETUAL_RATIO[1],
        )
        used["tomato"] = groups * PERPETUAL_RATIO[0]
        used["dragonfruit"] = groups * PERPETUAL_RATIO[1]
        counts["tomato"] = used["tomato"]
        counts["dragonfruit"] = used["dragonfruit"]

    remaining = total - sum(counts.values())
    order = []
    for name in prio:
        if name not in order:
            order.append(name)
    for name in CROP_SPECS:
        if name not in order:
            order.append(name)
    # 先填当季，再把剩下的种子种上，避免空格子。永动机已经占掉的不再重复扣。
    for prefer_season in (True, False):
        if remaining <= 0:
            break
        for name in order:
            if remaining <= 0:
                break
            if prefer_season and not _in_season(name, season):
                continue
            if not prefer_season and _in_season(name, season) and name in prio:
                # 当季优先作物上一轮已经试过。非优先的当季作物也试过。
                # 这里只补上一轮没资格的季外种子。
                continue
            spare = avail.get(name, 0) - used.get(name, 0)
            if spare <= 0:
                continue
            take = min(spare, remaining)
            counts[name] = counts.get(name, 0) + take
            used[name] = used.get(name, 0) + take
            remaining -= take

    planted = {name: num for name, num in counts.items() if num > 0}
    family_counts = dict(planted)
    family_ok = bool(planted) and all(num >= FAMILY_MIN for num in planted.values())
    slots_plan = []
    if alternating and planted.get(primary) and planted.get(secondary):
        slots_plan = _slots_alternating_rows(planted, primary, secondary)
        for name in order:
            if name in (primary, secondary):
                continue
            slots_plan.extend([name] * planted.get(name, 0))
    else:
        for name in order:
            slots_plan.extend([name] * planted.get(name, 0))
    nutrients = net_nutrients(planted)
    ratio_ok = (
        planted.get("tomato", 0) == planted.get("dragonfruit", 0) * PERPETUAL_RATIO[0]
        and planted.get("dragonfruit", 0) > 0
        and set(planted) <= {"tomato", "dragonfruit"}
    )
    return {
        "counts": planted,
        "net_nutrients": nutrients,
        "family_ok": family_ok,
        "family_counts": family_counts,
        "slots_plan": slots_plan,
        "slots": slot_n,
        "num_plots": plots,
        "season": season,
        "perpetual": bool(ratio_ok and nutrients == (0, 0, 0)),
        "layout_mode": "alternating_1to1" if alternating else "perpetual_2to1",
    }


def _nutrient_tuple(value):
    if isinstance(value, dict):
        keys = (("n1", "formula", "growth"), ("n2", "compost"), ("n3", "manure"))
        out = []
        for names in keys:
            got = None
            for name in names:
                if value.get(name) is not None:
                    got = _int_val(value.get(name), 0)
                    break
            out.append(0 if got is None else got)
        return (out[0], out[1], out[2])
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return tuple(_int_val(value[i], 0) or 0 for i in range(3))
    return (0, 0, 0)


def _inventory_uses(inventory_counts):
    uses = {}
    if not isinstance(inventory_counts, dict):
        return uses
    for pref, num in inventory_counts.items():
        got = _int_val(num, 0) or 0
        if got <= 0:
            continue
        pref = str(pref)
        uses[pref] = got * int(FERTILIZER_USES.get(pref, 1))
    return uses


def recommend_fertilizers(soil_nutrients, inventory_counts, expected_delta=(0, 0, 0),
                          min_level=24):
    """按地皮现值和本轮净变化找缺口。N3 有便便桶就绝不用生便便顶上。"""
    soil = list(_nutrient_tuple(soil_nutrients))
    delta = _nutrient_tuple(expected_delta)
    try:
        floor = int(min_level)
    except (TypeError, ValueError):
        floor = NUTRIENT_MIN
    projected = [soil[i] + delta[i] for i in range(3)]
    missing = [i for i in range(3) if projected[i] < floor]
    uses = _inventory_uses(inventory_counts)
    picks = []
    for axis in missing:
        for pref, amount in FERTILIZER_SPECS.get(axis, ()):
            if projected[axis] >= floor:
                break
            have = uses.get(pref, 0)
            if have <= 0:
                continue
            need = floor - projected[axis]
            want = max(1, (need + amount - 1) // amount)
            take = min(have, want)
            uses[pref] = have - take
            projected[axis] += take * amount
            if pref == "glommerfuel":
                for other in range(3):
                    if other != axis:
                        projected[other] += take * 8
            picks.append({
                "axis": axis,
                "axis_name": NUTRIENT_AXES[axis],
                "prefab": pref,
                "amount": amount,
                "uses": take,
            })
    still = [i for i in range(3) if projected[i] < floor]
    return {
        "missing_axes": missing,
        "picks": picks,
        "projected": (projected[0], projected[1], projected[2]),
        "still_short": still,
    }


def _op(name, unit, action, **extra):
    row = {
        "op": name,
        "action": action,
        "prefab": _prefab(unit) if unit is not None else extra.get("prefab") or "",
        "unit": unit,
    }
    uid = _unit_id(unit) if unit is not None else None
    if uid is not None:
        row["unit_id"] = uid[1]
    point = _xz(unit) if unit is not None else None
    if point is not None:
        row["x"] = point[0]
        row["z"] = point[1]
    row.update(extra)
    return row


def _sorted_units(obs, units):
    return sorted(units, key=lambda unit: (_unit_dist(obs, unit) is None, _unit_dist(obs, unit) or 0.0))


def _crop_products_in_bag(obs):
    found = []
    inv = _inv(obs)
    for name in _CROP_PRODUCTS:
        if inv.get(name, 0) > 0 or inv.get(name + "_oversized", 0) > 0:
            if inv.get(name, 0) > 0:
                found.append(name)
            if inv.get(name + "_oversized", 0) > 0:
                found.append(name + "_oversized")
    return found


def _dug_in_bag(obs):
    found = []
    for pref, num in _inv(obs).items():
        if num > 0 and (pref in _DUG_PREFABS or pref.startswith("dug_")):
            found.append(pref)
    return found


def _manure_prefab(obs):
    inv = _inv(obs)
    for pref, _amount in FERTILIZER_SPECS[2]:
        if inv.get(pref, 0) > 0:
            return pref
    return None


def _plantable_soil(unit):
    """可下种的坑。实机只认 223/329；旧 farm_soil 上的种植码仍兼容。"""
    if is_plantable_pit(unit):
        return True
    if _prefab(unit) != "farm_soil":
        return False
    acts = _action_set(unit)
    return any(code in acts for code in (
        ACTION_PLANT, ACTION_DEPLOY_PLANT, ACTION_TILL,
    ))


def evaluate_home_farm(obs, farm_state=None):
    """只在家园出动作。优先级固定，照料对话不能漏掉任何一株 273。"""
    if _scene(obs) != "home":
        return []
    nearby = _nearby(obs)
    ops = []
    weeds = _sorted_units(obs, [u for u in nearby if is_weed_or_debris(u)])
    for unit in weeds:
        ops.append(_op("clear_weeds", unit, ACTION_DIG))
    talks = _sorted_units(obs, [u for u in nearby if needs_tend_talk(u)])
    for unit in talks:
        ops.append(_op("tend_talk", unit, ACTION_TEND_PLANT))
    giants = _sorted_units(obs, [u for u in nearby if is_giant_crop(u)])
    for unit in giants:
        ops.append(_op("harvest_giant", unit, ACTION_HAMMER, tool="hammer"))
    mature = _sorted_units(obs, [u for u in nearby if is_mature_crop(u)])
    for unit in mature:
        action = ACTION_HARVEST if ACTION_HARVEST in _action_set(unit) else ACTION_PICK
        ops.append(_op("harvest_mature", unit, action))

    expected = (0, 0, 0)
    if isinstance(farm_state, dict):
        expected = _nutrient_tuple(farm_state.get("expected_delta") or farm_state.get("net_nutrients"))
    inv = _inv(obs)
    for unit in _sorted_units(obs, [u for u in nearby if is_farm_soil(u)]):
        nuts = unit.get("nutrients", unit.get("soil_nutrients"))
        if nuts is None and ACTION_FERTILIZE not in _action_set(unit):
            continue
        advice = recommend_fertilizers(nuts or (0, 0, 0), inv, expected)
        if advice["picks"]:
            pick = advice["picks"][0]
            ops.append(_op(
                "fertilize_soil", unit, ACTION_FERTILIZE,
                tool=pick["prefab"], picks=advice["picks"],
            ))
        elif ACTION_FERTILIZE in _action_set(unit):
            tool = _manure_prefab(obs) or (advice["picks"][0]["prefab"] if advice["picks"] else None)
            if tool:
                ops.append(_op("fertilize_soil", unit, ACTION_FERTILIZE, tool=tool))
    for unit in _sorted_units(obs, nearby):
        if not (is_farm_soil(unit) or is_farm_plant(unit)):
            continue
        if not _needs_water(unit):
            continue
        action = ACTION_POUR_WATER_TILE if is_farm_soil(unit) else ACTION_POUR_WATER
        if ACTION_POUR_WATER_TILE in _action_set(unit):
            action = ACTION_POUR_WATER_TILE
        elif ACTION_POUR_WATER in _action_set(unit):
            action = ACTION_POUR_WATER
        can = next((name for name in _WATER_CANS if inv.get(name, 0) > 0), None)
        if can or _needs_water(unit):
            ops.append(_op("water_soil", unit, action, tool=can))
    for unit in _sorted_units(obs, [u for u in nearby if is_barren_transplant(u)]):
        tool = _manure_prefab(obs)
        if tool:
            ops.append(_op("fertilize_barren_transplants", unit, ACTION_FERTILIZE, tool=tool))
    for unit in _sorted_units(obs, [u for u in nearby if is_harvestable_transplant(u)]):
        ops.append(_op("harvest_transplants", unit, ACTION_PICK))

    soils = _sorted_units(obs, [u for u in nearby if _plantable_soil(u)])
    if soils:
        season = _season_of(obs)
        priority = ("dragonfruit", "tomato")
        if isinstance(farm_state, dict) and farm_state.get("priority_crops"):
            priority = tuple(farm_state.get("priority_crops"))
        plan = plan_plot_layout(inv, season=season, priority=priority, slots=len(soils), num_plots=1)
        for unit, crop in zip(soils, plan["slots_plan"]):
            spec = CROP_SPECS.get(crop) or {}
            ops.append(_op(
                "plant_seeds", unit, ACTION_PLANT_SOIL,
                crop=crop, seed=spec.get("seed_prefab"), tool=spec.get("seed_prefab"),
            ))
    for pref in _dug_in_bag(obs):
        ops.append(_op("plant_transplants", None, ACTION_DEPLOY_PLANT, prefab=pref, tool=pref))
    products = _crop_products_in_bag(obs)
    if products:
        ops.append({
            "op": "deposit_harvest",
            "action": None,
            "prefab": products[0],
            "prefabs": products,
            "unit": None,
        })
    return ops


def _quota_map(quota):
    base = dict(DEFAULT_FORAGE_QUOTA)
    if not isinstance(quota, dict):
        return base
    for key, val in quota.items():
        got = _int_val(val)
        if got is None:
            continue
        base[str(key)] = max(0, got)
    return base


def _dug_prefab_for(prefab):
    kind = _transplant_kind(prefab)
    text = str(prefab or "")
    if kind == "sapling":
        return "dug_sapling"
    if kind == "grass":
        return "dug_grass"
    if kind == "berry":
        if "juicy" in text:
            return "dug_berrybush_juicy"
        if "berrybush2" in text or text.endswith("2"):
            return "dug_berrybush2"
        return "dug_berrybush"
    return None


def _near_beefalo(unit, herds):
    point = _xz(unit)
    if point is None:
        return False
    for herd in herds:
        dist = _dist_xz(point, _xz(herd))
        if dist is not None and dist <= BEEFALO_POOP_RADIUS:
            return True
    return False


def sandbox_forage_safe(obs):
    if _scene(obs) != "sandbox":
        return False
    if _face_threat(obs):
        return False
    if not _has_any(obs, _SHOVELS):
        return False
    free = _free_slots(obs)
    return free is not None and free >= 2


def evaluate_sandbox_farm_forage(obs, quota=None):
    """沙盒安全态才顺路。便便优先牛群旁边，挖苗按配额收手。"""
    if not sandbox_forage_safe(obs):
        return []
    limits = _quota_map(quota)
    inv = _inv(obs)
    ops = []
    herds = [u for u in _nearby(obs) if is_beefalo(u)]
    poop_need = max(0, limits.get("poop", 0) - inv.get("poop", 0))
    poops = [u for u in _nearby(obs) if is_poop_loot(u)]
    poops.sort(key=lambda unit: (
        0 if _near_beefalo(unit, herds) else 1,
        _unit_dist(obs, unit) is None,
        _unit_dist(obs, unit) or 0.0,
    ))
    for unit in poops[:poop_need]:
        ops.append(_op(
            "collect_poop", unit, ACTION_PICKUP,
            near_beefalo=_near_beefalo(unit, herds),
        ))
    taken = {}
    sources = _sorted_units(obs, [u for u in _nearby(obs) if is_transplant_source(u)])
    for unit in sources:
        dug = _dug_prefab_for(_prefab(unit))
        if not dug:
            continue
        cap_key = dug if dug in limits else (
            "dug_berrybush" if dug.startswith("dug_berrybush") else dug
        )
        cap = limits.get(cap_key, limits.get(dug, 0))
        have = inv.get(dug, 0) + taken.get(dug, 0)
        if have >= cap:
            continue
        taken[dug] = taken.get(dug, 0) + 1
        ops.append(_op("uproot_transplant", unit, ACTION_DIG, dug=dug, tool="shovel"))
    return ops


def _call_reflex(reflex_fn, snap):
    if not callable(reflex_fn):
        return None
    try:
        return reflex_fn(snap)
    except TypeError:
        try:
            return reflex_fn()
        except Exception:
            return None
    except Exception:
        return None


def _invoke_action(action_fn, action_id, unit, snap, tool=None):
    if not callable(action_fn):
        return None
    try:
        return action_fn(action_id, unit, snap, tool)
    except TypeError:
        try:
            return action_fn(action_id, unit, snap)
        except TypeError:
            return action_fn(action_id, unit)


def _find_unit(rows, unit):
    if not isinstance(unit, dict):
        return None
    want = _unit_id(unit)
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if want is not None and _unit_id(row) == want:
            return row
        if row is unit:
            return row
    return None


class _FarmSkill(object):
    def __init__(self, tap_fn=None, read_fast_fn=None, read_full_fn=None,
                 read_nearby_fn=None, move_skill=None, action_fn=None,
                 equip_skill=None, coords=None, warehouse_skill=None,
                 reflex_fn=None, settle_s=0.0):
        self.tap_fn = tap_fn
        self.read_fast_fn = read_fast_fn
        self.read_full_fn = read_full_fn
        self.read_nearby_fn = read_nearby_fn
        self.move_skill = move_skill
        self.action_fn = action_fn
        self.equip_skill = equip_skill
        self.coords = coords
        self.warehouse_skill = warehouse_skill
        self.reflex_fn = reflex_fn
        try:
            self.settle_s = float(settle_s or 0.0)
        except (TypeError, ValueError):
            self.settle_s = 0.0

    def run(self, snap=None, **kwargs):
        return self.execute(snap=snap, **kwargs)

    def _bind(self, kwargs):
        reflex_fn = kwargs.get("reflex_fn", self.reflex_fn)
        action_fn = kwargs.get("action_fn", self.action_fn)
        warehouse = kwargs.get("warehouse_skill", self.warehouse_skill)
        return reflex_fn, action_fn, warehouse

    def _read(self, snap):
        for fn in (self.read_nearby_fn, self.read_full_fn, self.read_fast_fn):
            if not callable(fn):
                continue
            try:
                got = fn()
            except Exception:
                got = None
            if isinstance(got, dict) and got:
                return got
        return snap if isinstance(snap, dict) else {}

    def _act(self, action_fn, action_id, unit, snap, tool=None):
        if callable(action_fn):
            return _invoke_action(action_fn, action_id, unit, snap, tool)
        if callable(self.tap_fn):
            xy = (1980, 845)
            try:
                self.tap_fn(xy[0], xy[1])
            except TypeError:
                self.tap_fn(xy)
            if self.settle_s:
                time.sleep(self.settle_s)
            return {"ok": True, "via": "tap"}
        return None

    def _reread_unit(self, unit, snap):
        fresh = self._read(snap)
        rows = fresh.get("nearby") if isinstance(fresh, dict) else None
        found = _find_unit(rows, unit)
        if found is not None:
            return found
        return unit


class HomeFarmMaintainSkill(_FarmSkill):
    """家园农田巡检：除草、逐株 273 对话并复核消失、施肥浇水、收获、零腐烂入库。"""

    name = "home_farm_maintain"

    def execute(self, snap=None, farm_state=None, **kwargs):
        t0 = time.time()
        reflex_fn, action_fn, warehouse = self._bind(kwargs)
        snap = snap if isinstance(snap, dict) else (self._read(None) or {})
        if _scene(snap) != "home":
            return _res(False, "WRONG_SCENE", "种田巡检只在家园", False, t0=t0)
        ops = evaluate_home_farm(snap, farm_state)
        work = [op for op in ops if op.get("op") != "deposit_harvest"]
        if not work and not _crop_products_in_bag(snap):
            return _res(False, "NO_TARGET", "家园农田没有要做的事", True, t0=t0)
        if work and not callable(action_fn) and not callable(self.tap_fn):
            return _res(False, "NO_TOOL", "没有动作注入，拒绝盲点照料", False, t0=t0)
        delta = {
            "ops": [],
            "actions": [],
            "tended": 0,
            "harvested": 0,
            "giants_harvested": 0,
            "weeds_cleared": 0,
            "watered": 0,
            "fertilized": 0,
            "transplanted": 0,
        }
        unverified = []
        for op in work:
            hit = _call_reflex(reflex_fn, snap)
            if hit:
                delta["reflex"] = hit
                delta["stopped"] = op.get("op")
                return _res(False, "REFLEX", "种田途中反射中断", False, delta=delta, t0=t0)
            if op.get("op") == "plant_transplants":
                # 栽苗交给 HomeTransplantSkill，巡检不抢种植点。
                continue
            acted = self._act(action_fn, op.get("action"), op.get("unit"), snap, op.get("tool"))
            delta["actions"].append(op.get("action"))
            delta["ops"].append(op.get("op"))
            if op.get("op") == "tend_talk":
                fresh = self._reread_unit(op.get("unit"), snap)
                cleared = ACTION_TEND_PLANT not in _action_set(fresh)
                if not cleared:
                    unverified.append("273:%s" % (op.get("prefab") or op.get("unit_id")))
                else:
                    delta["tended"] += 1
            elif op.get("op") == "clear_weeds":
                delta["weeds_cleared"] += 1
            elif op.get("op") == "harvest_giant":
                delta["giants_harvested"] += 1
                delta["harvested"] += 1
            elif op.get("op") in ("harvest_mature", "harvest_transplants"):
                delta["harvested"] += 1
            elif op.get("op") == "water_soil":
                delta["watered"] += 1
            elif op.get("op") in ("fertilize_soil", "fertilize_barren_transplants"):
                delta["fertilized"] += 1
            if isinstance(acted, dict) and acted.get("ok") is False:
                unverified.append(op.get("op"))
        products = _crop_products_in_bag(snap)
        if products:
            delta["deposit_prefabs"] = products
            deposited = self._deposit(warehouse, snap, products)
            delta["deposited"] = deposited
            if not deposited.get("ok"):
                return _res(
                    False, deposited.get("code") or "NO_TOOL",
                    deposited.get("reason") or "收获还在背包，没能零腐烂入库",
                    True, delta=delta, t0=t0,
                )
        if unverified:
            return _res(
                False, "BLOCKED",
                "照料未复核通过，273 仍在: %s" % ",".join(str(item) for item in unverified),
                True, delta=delta, t0=t0,
            )
        if not delta["ops"] and not products:
            return _res(False, "NO_TARGET", "家园农田没有要做的事", True, delta=delta, t0=t0)
        return _res(True, "OK", "家园农田巡检完成", False, delta=delta, t0=t0)

    def _deposit(self, warehouse, snap, products):
        if warehouse is None or not hasattr(warehouse, "execute"):
            return {"ok": False, "code": "NO_TOOL", "reason": "没有仓库技能，收获无法入库"}
        try:
            got = warehouse.execute(
                snap=snap, targets=list(products),
                protect_farming=True, goal_mode="home_farm",
                exclude_prefabs=NO_WAREHOUSE_FERMENT_PREFABS,
            )
        except TypeError:
            try:
                got = warehouse.execute(snap=snap, targets=list(products))
            except Exception as exc:
                return {"ok": False, "code": "BLOCKED", "reason": str(exc)}
        except Exception as exc:
            return {"ok": False, "code": "BLOCKED", "reason": str(exc)}
        ok = bool(getattr(got, "ok", False) if not isinstance(got, dict) else got.get("ok"))
        code = getattr(got, "code", None) if not isinstance(got, dict) else got.get("code")
        reason = getattr(got, "reason", "") if not isinstance(got, dict) else got.get("reason")
        return {"ok": ok, "code": code or "", "reason": reason or ""}


class HomeTransplantSkill(_FarmSkill):
    """家园栽 dug_*。草丛和浆果丛优先便便桶，树枝苗不施肥。"""

    name = "home_transplant"

    def execute(self, snap=None, farm_state=None, **kwargs):
        t0 = time.time()
        reflex_fn, action_fn, _warehouse = self._bind(kwargs)
        snap = snap if isinstance(snap, dict) else (self._read(None) or {})
        if _scene(snap) != "home":
            return _res(False, "WRONG_SCENE", "移栽只在家园", False, t0=t0)
        dug = _dug_in_bag(snap)
        barren = [u for u in _nearby(snap) if is_barren_transplant(u)]
        if not dug and not barren:
            return _res(False, "NO_TARGET", "没有要栽的苗，也没有缺肥的草丛浆果", True, t0=t0)
        if not callable(action_fn) and not callable(self.tap_fn):
            return _res(False, "NO_TOOL", "没有动作注入，拒绝盲点移栽", False, t0=t0)
        delta = {"ops": [], "actions": [], "transplanted": 0, "fertilized": 0, "planted": []}
        for pref in dug:
            hit = _call_reflex(reflex_fn, snap)
            if hit:
                delta["reflex"] = hit
                return _res(False, "REFLEX", "移栽途中反射中断", False, delta=delta, t0=t0)
            count = _count(snap, pref)
            for _i in range(max(1, count)):
                self._act(action_fn, ACTION_DEPLOY_PLANT, {"prefab": pref}, snap, pref)
                delta["actions"].append(ACTION_DEPLOY_PLANT)
                delta["ops"].append("plant_transplants")
                delta["transplanted"] += 1
                delta["planted"].append(pref)
                if count <= 1:
                    break
        tool = _manure_prefab(snap)
        for unit in barren:
            hit = _call_reflex(reflex_fn, snap)
            if hit:
                delta["reflex"] = hit
                return _res(False, "REFLEX", "施肥途中反射中断", False, delta=delta, t0=t0)
            if _transplant_kind(_prefab(unit)) == "sapling":
                continue
            if not tool:
                continue
            self._act(action_fn, ACTION_FERTILIZE, unit, snap, tool)
            delta["actions"].append(ACTION_FERTILIZE)
            delta["ops"].append("fertilize_barren_transplants")
            delta["fertilized"] += 1
            delta["fertilizer"] = tool
        if not delta["ops"]:
            return _res(False, "NO_TARGET", "移栽没有可执行的动作", True, delta=delta, t0=t0)
        return _res(True, "OK", "家园移栽完成", False, delta=delta, t0=t0)


class SandboxFarmForageSkill(_FarmSkill):
    """沙盒顺路：牛群旁边捡便便，铲子挖树枝/草/浆果苗。贴脸或没铲子就停。"""

    name = "sandbox_farm_forage"

    def execute(self, snap=None, quota=None, **kwargs):
        t0 = time.time()
        reflex_fn, action_fn, _warehouse = self._bind(kwargs)
        snap = snap if isinstance(snap, dict) else (self._read(None) or {})
        if _scene(snap) != "sandbox":
            return _res(False, "WRONG_SCENE", "顺路挖苗只在沙盒", False, t0=t0)
        if not sandbox_forage_safe(snap):
            return _res(False, "BLOCKED", "沙盒不安全或缺铲子/背包格，不顺路采集", True, t0=t0)
        if quota is None:
            quota = kwargs.get("quota")
        ops = evaluate_sandbox_farm_forage(snap, quota=quota)
        if not ops:
            return _res(False, "NO_TARGET", "附近没有便便或可挖的苗", True, t0=t0)
        if not callable(action_fn) and not callable(self.tap_fn):
            return _res(False, "NO_TOOL", "没有动作注入，拒绝盲点采集", False, t0=t0)
        delta = {
            "ops": [],
            "actions": [],
            "poop_collected": 0,
            "transplanted": 0,
            "uprooted": [],
        }
        for op in ops:
            hit = _call_reflex(reflex_fn, snap)
            if hit:
                delta["reflex"] = hit
                return _res(False, "REFLEX", "顺路采集途中反射中断", False, delta=delta, t0=t0)
            self._act(action_fn, op.get("action"), op.get("unit"), snap, op.get("tool"))
            delta["actions"].append(op.get("action"))
            delta["ops"].append(op.get("op"))
            if op.get("op") == "collect_poop":
                delta["poop_collected"] += 1
            elif op.get("op") == "uproot_transplant":
                delta["transplanted"] += 1
                if op.get("dug"):
                    delta["uprooted"].append(op.get("dug"))
        return _res(True, "OK", "沙盒顺路采集完成", False, delta=delta, t0=t0)
