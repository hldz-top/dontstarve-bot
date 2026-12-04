#!/usr/bin/env python3
"""从已解密配置表构建领域知识库。纯离线，不改运行时脚本。

列类型是用 parse_rows 小样本探查后、整文件 status=exact 才采用的。
探不到的字段写 null，并记入 _meta.gaps。不编造数值。
"""
import datetime
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
KB = os.path.join(ROOT, "knowledge")
DEC = os.path.join(KB, "decoded")
sys.path.insert(0, HERE)

from build_knowledge import parse_rows, u8i  # noqa: E402


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _load(name):
    with open(os.path.join(KB, name), encoding="utf-8") as f:
        return json.load(f)


def _blob(table):
    return open(os.path.join(DEC, table + ".bin"), "rb").read()


def _rows(table, cols):
    rows, st = parse_rows(_blob(table), cols)
    return rows, st


def _dicts(rows, names):
    return [dict(zip(names, r)) for r in rows]


# 以下类型序均已用 parse_rows 吃到文件尾（status=exact）后写死。
# 字段名来自 tables_schema.json，去掉 __ID__ 及其后的计算属性。

TIPSFOOD_COLS = [
    ("Prefab", "string"), ("FoodHealth", "float"), ("FoodHungry", "float"),
    ("FoodSanity", "float"), ("FoodOx", "float"),
    ("FoodHealthStale", "float"), ("FoodHungryStale", "float"),
    ("FoodSanityStale", "float"), ("FoodOxStale", "float"),
    ("FoodHealthSpoil", "float"), ("FoodHungrySpoil", "float"),
    ("FoodSanitySpoil", "float"), ("FoodOxSpoil", "float"),
    ("Temperatureduration", "float"), ("Temperaturedelta", "float"), ("ID", "int"),
]
PREPARED_COLS = [
    ("ID", "int"), ("Name", "string"), ("Test", "string"), ("Priority", "float"),
    ("Cooktime", "float"), ("PotLevel", "string"), ("Foodtype", "string"),
    ("Health", "float"), ("Hunger", "float"), ("Sanity", "float"),
    ("Oxygen", "float"), ("Thirst", "float"), ("Tags", "string"),
    ("Perishtime", "float"), ("Temperature", "float"), ("Temperatureduration", "float"),
    ("Stacksize", "int"), ("Overridebuild", "string"), ("Overridesymbolname", "string"),
    ("FoodRecipe", "string"), ("SandBox", "int"), ("Preparednonfood", "int"),
]
COOKED_COLS = [("Prefab", "string"), ("PrefabCooked", "string")]
TIPS_COLS = [
    ("ID", "int"), ("Prefab", "string"), ("ItemId", "int"),
    ("SucculentPicked", "string"), ("ShowNameb", "int"), ("DescriptionUnlock", "int"),
    ("ItemType", "int"), ("ItemSubType", "int"), ("ItemTypeText", "int"),
    ("FoodHealth", "float"), ("FoodHungry", "float"), ("FoodSanity", "float"),
    ("EquipDamage", "float"), ("EquipFinitenessNum", "int"),
    ("EquipFinitenessTime", "int"), ("EquipCondition", "int"), ("EquipAbsorb", "int"),
    ("EquipSpelldamage", "int"), ("EquipSpeffect", "int"), ("EquipSkill", "string"),
    ("AppearNum", "int"),
]
# resarmor：116 列。中间段由「落在 Material 字符串上」回溯确定，后缀由行尾对齐确定。
_ARMOR_MID = (
    ["float", "float", "int", "float", "float", "string", "int", "string", "int"]
    + ["string"] * 8 + ["int", "string"] + ["int"] * 6 + ["string", "int"]
)
ARMOR_TYPES = (
    ["string", "int", "int"] + ["float"] * 10 + _ARMOR_MID + ["string"]
    + ["float", "float", "int", "int", "int", "string", "string", "string",
       "string", "string", "int"]
    + ["string"] * 40 + ["int"] * 24
)
ARMOR_NAMES = None  # filled from schema
BUFF_COLS = [
    ("ID", "int"), ("BuffType", "int"), ("BufIcon", "string"), ("Priority", "int"),
    ("CanOverlay", "int"), ("Buffstack", "int"), ("Effect", "string"),
    ("Duration", "int"), ("Interval", "string"), ("DurationWay", "int"),
    ("DurationCount", "int"),
]
SURVIVAL_COLS = [
    ("ID", "int"), ("Description", "int"), ("TopSub", "int"), ("AchieveId", "int"),
    ("TopText", "int"), ("Award", "string"), ("GuideWindow", "int"),
    ("GuideWindowId", "int"),
]
EXPLORE_COLS = [("ID", "int"), ("Icon", "string"), ("Name", "int"), ("Setting", "int")]
CREATURE_COLS = [
    ("Id", "int"), ("Name", "string"), ("Nameid", "int"), ("Type", "int"),
    ("Subtype", "int"), ("AttributeId", "int"), ("DropId", "int"),
    ("Transform", "int"), ("Brain", "string"), ("Sleeper", "int"), ("Eater", "int"),
    ("Sanityaura", "int"), ("Follower", "int"), ("Trader", "int"), ("Talker", "int"),
    ("Burnable", "int"), ("Workable", "int"), ("Freshness", "int"),
    ("Trapable", "int"), ("Growable", "int"), ("Spawner", "int"), ("Tag", "string"),
]

# craft_skill.py 已验证：这些工位确认后进 placing。显式表优先。
BUILDING_STATIONS = {"BUILD", "LIGHT", "SCIENCE", "DECOR", "PLANT"}
BUILDING_OVERRIDE = {
    "campfire": True, "firepit": True,
    "researchlab": True, "researchlab2": True, "researchlab3": True, "researchlab4": True,
    "flowerhat": False, "pickaxe": False, "axe": False, "goldenaxe": False,
    "torch": False, "lantern": False, "tophat": False, "strawhat": False,
}

FOCUS_TOOLS = [
    "axe", "goldenaxe", "pickaxe", "goldenpickaxe", "shovel", "goldenshovel",
    "torch", "lantern", "campfire", "firepit", "hammer", "spear",
    "armorgrass", "armorwood", "footballhat",
]
FOCUS_HATS = [
    "tophat", "flowerhat", "walrushat", "featherhat", "strawhat", "minerhat",
    "beefalohat", "catcoonhat", "earmuffshat", "winterhat", "rainhat", "icehat",
    "watermelonhat", "spiderhat", "bushhat", "beehat", "footballhat",
    "armorgrass", "armorwood", "armor_sanity", "amulet", "yellowamulet",
    "blueamulet", "purpleamulet", "greenamulet",
]
STACK_KEYS = [
    "log", "twigs", "cutgrass", "flint", "pinecone", "rocks", "goldnugget",
    "petals", "axe", "goldenaxe", "torch", "pickaxe", "boards", "silk",
    "berries", "carrot",
]

# 任务单点名的已验证真机规则。表里没有对应数值，不把它们写成 config。
LIVE_RULES = {
    "home": {
        "noDamage": True,
        "freeFillMaxLevel": 5,
        "autoRegen": "血/饿/理智向满回复。实测饥饿与理智直接回满（当次读数 160/140），"
                     "血量约每 6 秒 +10，不是瞬间满血。",
        "noDayClock": True,
        "sandboxTimePausesOnLeave": True,
        "cannotSkipNightByGoingHome": True,
        "source": "live_verified",
        "evidence": [
            "notes/15 家园回属性：饥饿/理智回满 160/140，血量 6 秒一跳 +10",
            "ts/safety.py 家园不掉血、回属性",
            "ts/nightwatch.py / ts/clock.py 家园没有昼夜轮盘",
            "任务单给定：家园≤5 级免费回满；离开沙盒后沙盒时间暂停，不能靠回家跳黑夜",
        ],
        "notInConfigTables": "respersonalworld_exploresetting 只有图标/文案 id，没有这条阈值",
    },
    "sandbox": {
        "hasClock": True,
        "phases": ["day", "dusk", "night"],
        "nightWithoutLightLethal": True,
        "duskNightSanityDrain": True,
        "lowSanitySpawnsShadows": True,
        "periodicHounds": True,
        "hound_wave_period_days": 7,
        "houndWaveNote": "沙盒每 7 天刷新一波猎犬（7 天周期），需提前警戒或撤离",
        "torchWatch": {
            "action": "傍晚前装备火把，并预留原料",
            "materials": {"cutgrass": 2, "twigs": 2},
            "recipe": "torch",
        },
        "source": "live_verified",
        "evidence": [
            "notes/15 低理智刷爬行暗影怪致死；猎犬咬死复盘",
            "notes/13a 教程：夜晚前做火把并装备",
            "recipes.json torch = cutgrass×2 + twigs×2",
            "任务单给定：沙盒每 7 天刷新一波猎犬（7 天周期），需提前警戒或撤离",
        ],
    },
    "cave": {
        "darkInDaytime": True,
        "doNotUseBrightnessAsNight": True,
        "source": "live_verified",
        "evidence": ["ts/nightwatch.py 洞穴白天也暗，禁止用亮度判夜"],
    },
    "uiMechanics": {
        "mapPausesGame": True,
        "mapPauseEvidence": "notes/15 打开小地图后顶部显示「游戏已经自动暂停!」",
        "toolsDoNotStack": True,
        "stackedMaterialsSaveSlots": True,
        "source": "live_verified",
    },
}


def load_lang_numeric():
    """text_Chinese：strId -> 中文。失败则返回空表，调用方保留 ID。"""
    ab = os.path.join(ROOT, "ab", "assets", "language", "chinese.ab")
    if not os.path.exists(ab):
        return {}, "missing:" + ab
    pylib = os.path.join(ROOT, "pylib")
    if pylib not in sys.path:
        sys.path.insert(0, pylib)
    try:
        import UnityPy
    except ImportError:
        return {}, "UnityPy missing"
    from build_task_plan import _parse_compact
    env = UnityPy.load(ab)
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        buf = o.get_raw_data()
        n = struct.unpack_from("<i", buf, 0)[0]
        p = (4 + n + 3) & ~3
        sz = struct.unpack_from("<i", buf, p)[0]
        p += 4
        body = buf[p:p + sz]
        name = buf[4:4 + n].decode("utf-8", "replace")
        if name == "text_Chinese" and not body.startswith(b"msgid"):
            return _parse_compact(body), "exact"
    return {}, "text_Chinese not found"


def armor_names():
    schema = _load("tables_schema.json")["tables"]["resarmorlistimp"]["columns"]
    names = schema[:schema.index("__ID__")]
    if len(names) != len(ARMOR_TYPES):
        raise SystemExit("armor column count %d != types %d" % (len(names), len(ARMOR_TYPES)))
    return [(n, t) for n, t in zip(names, ARMOR_TYPES)]


def index_items(items):
    by_prefab = {}
    icon_cn = {}
    for it in items.values():
        pf = it.get("prefab") or ""
        if pf and pf not in by_prefab:
            by_prefab[pf] = it
        # 道具外观：同 icon 的中文名，用来补 STRINGS.NAMES.* 没进 items.name 的条目
        if it.get("name") and it.get("icon") and not pf and it.get("category") == "道具外观":
            icon_cn.setdefault(it["icon"], it["name"])
    return by_prefab, icon_cn


def index_recipes(recipes):
    by_name = {}
    for r in recipes.values():
        name = r.get("name") or ""
        if not name:
            continue
        prev = by_name.get(name)
        if prev is None or (not prev.get("materials") and r.get("materials")):
            by_name[name] = r
    return by_name


def name_cn(prefab, by_prefab, icon_cn):
    it = by_prefab.get(prefab) or {}
    if it.get("name"):
        return it["name"], "items.name"
    icon = it.get("icon") or prefab
    if icon_cn.get(icon):
        return icon_cn[icon], "items.icon外观"
    if icon_cn.get(prefab):
        return icon_cn[prefab], "items.icon外观"
    return None, None


def desc_of(prefab, by_prefab):
    it = by_prefab.get(prefab) or {}
    return it.get("desc") or None


def stack_of(prefab, by_prefab):
    it = by_prefab.get(prefab)
    if not it or "maxStack" not in it:
        return None
    return it.get("maxStack")


def recipe_of(prefab, by_name):
    r = by_name.get(prefab)
    if not r:
        return None
    return {
        "id": r.get("id"),
        "materials": r.get("materials") or {},
        "station": r.get("station") or "",
        "technique": r.get("technique") or "",
        "level": r.get("level") or "",
        "source": "recipes.json",
    }


def is_building(prefab, by_name):
    if prefab in BUILDING_OVERRIDE:
        return BUILDING_OVERRIDE[prefab], "craft_skill.BUILDING_RECIPES"
    r = by_name.get(prefab) or {}
    station = str(r.get("station") or "")
    if not station:
        return None, None
    return station.upper() in BUILDING_STATIONS, "station:" + station


def lang_text(lang, sid):
    if not lang or sid is None:
        return None
    return lang.get(int(sid)) if isinstance(sid, int) else None


def build_foods(tipsfood, prepared, cooked_rows, by_prefab, icon_cn):
    cooked_to = {}
    cooked_from = {}
    for r in cooked_rows:
        cooked_to.setdefault(r["Prefab"], []).append(r["PrefabCooked"])
        cooked_from.setdefault(r["PrefabCooked"], []).append(r["Prefab"])
    prep = {r["Name"]: r for r in prepared}
    foods = {}
    for r in tipsfood:
        pf = r["Prefab"]
        if not pf or pf in foods:
            continue
        pr = prep.get(pf)
        cn, cn_src = name_cn(pf, by_prefab, icon_cn)
        cf = cooked_from.get(pf) or []
        ct = cooked_to.get(pf) or []
        foods[pf] = {
            "prefab": pf,
            "nameCn": cn,
            "nameCnSource": cn_src,
            "health": r["FoodHealth"],
            "hunger": r["FoodHungry"],
            "sanity": r["FoodSanity"],
            "healthStale": r["FoodHealthStale"],
            "hungerStale": r["FoodHungryStale"],
            "sanityStale": r["FoodSanityStale"],
            "perishTime": pr["Perishtime"] if pr else None,
            "cookedFrom": cf[0] if len(cf) == 1 else (cf or None),
            "cookedTo": ct[0] if len(ct) == 1 else (ct or None),
            "maxStack": stack_of(pf, by_prefab),
            "tags": (pr.get("Foodtype") or None) if pr else None,
            "recipe": pr.get("FoodRecipe") or None if pr else None,
            "source": "resitem_tipsfoodlistimp",
            "perishSource": "respreparedfood_cfglistimp" if pr else None,
        }
    # 锅物如果没进 tipsfood，用 prepared 的新鲜值补一行，腐烂三围标 null
    for r in prepared:
        pf = r["Name"]
        if not pf or pf in foods:
            continue
        cn, cn_src = name_cn(pf, by_prefab, icon_cn)
        foods[pf] = {
            "prefab": pf,
            "nameCn": cn,
            "nameCnSource": cn_src,
            "health": r["Health"],
            "hunger": r["Hunger"],
            "sanity": r["Sanity"],
            "healthStale": None,
            "hungerStale": None,
            "sanityStale": None,
            "perishTime": r["Perishtime"],
            "cookedFrom": None,
            "cookedTo": None,
            "maxStack": stack_of(pf, by_prefab),
            "tags": r.get("Foodtype") or None,
            "recipe": r.get("FoodRecipe") or None,
            "source": "respreparedfood_cfglistimp",
            "perishSource": "respreparedfood_cfglistimp",
        }
    return foods


def _food_option(food, stat, rank, why):
    key = {"sanity": "sanity", "hunger": "hunger", "health": "health"}[stat]
    return {
        "id": "eat:" + food["prefab"],
        "kind": "food",
        "prefab": food["prefab"],
        "nameCn": food.get("nameCn"),
        "stat": stat,
        "amount": food.get(key),
        "amountStale": food.get(key + "Stale") if key != "hunger" else food.get("hungerStale"),
        "cost": "吃掉一份",
        "prerequisite": _food_gate(food),
        "perishes": food.get("perishTime") not in (None, 0, 0.0),
        "perishTime": food.get("perishTime"),
        "source": food.get("source"),
        "rank": rank,
        "why": why,
    }


def _food_gate(food):
    if food.get("cookedFrom") and not food.get("recipe"):
        return "营火/火坑烤 %s" % food["cookedFrom"]
    if food.get("recipe"):
        return "烹饪锅 " + food["recipe"]
    return "直接食用（获取方式见 items.desc / sources）"


def sanity_equips(armor_rows, by_prefab, icon_cn, by_name):
    out = []
    for r in armor_rows:
        up, down = r.get("SanityUp"), r.get("SanityDown")
        desc = desc_of(r["Prefab"], by_prefab) or ""
        mentions = "理智" in desc
        if not up and not down and not mentions:
            continue
        cn, cn_src = name_cn(r["Prefab"], by_prefab, icon_cn)
        rec = recipe_of(r["Prefab"], by_name)
        out.append({
            "prefab": r["Prefab"],
            "nameCn": cn,
            "nameCnSource": cn_src,
            "slotHint": "head/body",
            "sanityUpFlag": up,
            "sanityDownFlag": down,
            "flagMeaning": "表内是 0/1 标志，不是每分钟回复量。回复速率不在 resarmor。",
            "equipCondition": r.get("EquipCondition"),
            "maxEquipCondition": r.get("MaxEquipCondition"),
            "spoiled": r.get("Spoiled"),
            "fuel": r.get("Fuel"),
            "armorAbsorb": r.get("EquipAbsorb"),
            "warmNum": r.get("WarmNum"),
            "coldNum": r.get("ColdNum"),
            "winterInsulationFlag": r.get("EquipWinterInsulation"),
            "recipe": rec,
            "desc": desc or None,
            "perishes": ("腐" in desc) or ("腐烂" in desc),
            "perishNumeric": r.get("Spoiled") if r.get("Spoiled") else None,
            "source": "resarmorlistimp",
        })
    out.sort(key=lambda x: (-(x["sanityUpFlag"] or 0), x["sanityDownFlag"] or 0, x["prefab"]))
    return out


def home_option():
    return {
        "id": "home_free_fill",
        "kind": "home",
        "prefab": None,
        "nameCn": "家园≤5级免费回满三维",
        "covers": ["health", "hunger", "sanity"],
        "amount": "full",
        "amountNote": "饥饿/理智实测回满；血量约每 6 秒 +10，不是瞬间。",
        "cost": "zero",
        "prerequisite": "家园等级≤5，且能离开当前世界回家。沙盒时间会暂停，不能靠回家跳黑夜。",
        "perishes": False,
        "requiresHomeLevelMax": 5,
        "source": "live_verified",
        "rank": 0,
        "why": "零材料、零制作。等级≤5 时优先于采花/做帽子。",
    }


def pick_flower_option():
    return {
        "id": "pick_flower",
        "kind": "action",
        "prefab": "flower",
        "nameCn": "采集花朵",
        "stat": "sanity",
        "amount": None,
        "cost": "走近花按互动",
        "prerequisite": "附近有花。吃花瓣不等于采花：花瓣食物理智为 0。",
        "perishes": False,
        "source": "live_verified",
        "rank": 40,
        "why": "教程原文「采集花朵是舒缓精神的好办法」。回复量不在配置表。",
    }


def equip_option(eq, rank):
    rec = eq.get("recipe") or {}
    mats = rec.get("materials") or {}
    mat_s = "、".join("%s×%s" % (k, v) for k, v in mats.items()) if mats else "无配方/掉落"
    gate = mat_s
    if rec.get("technique"):
        gate += "，需 " + rec["technique"]
    if rec.get("station"):
        gate += "，工位 " + rec["station"]
    direction = "回/维持理智" if eq.get("sanityUpFlag") else "掉理智"
    return {
        "id": "equip:" + eq["prefab"],
        "kind": "equip",
        "prefab": eq["prefab"],
        "nameCn": eq.get("nameCn"),
        "stat": "sanity",
        "amount": None,
        "amountNote": "SanityUp=%s SanityDown=%s（标志，非速率）" % (
            eq.get("sanityUpFlag"), eq.get("sanityDownFlag")),
        "cost": gate,
        "prerequisite": gate,
        "perishes": bool(eq.get("perishes")),
        "perishTime": eq.get("perishNumeric"),
        "source": "resarmorlistimp+items.desc+recipes.json",
        "rank": rank,
        "why": direction + "。" + ((eq.get("desc") or "")[:48]),
    }


def best_lists(foods, equips):
    home = home_option()
    # 实用性：先家园，再低门槛装备，再烤物，再高值但难做的料理，最后采花动作。
    easy_equips = []
    for pf, rank in (("flowerhat", 10), ("tophat", 12), ("walrushat", 14),
                     ("featherhat", 16), ("strawhat", 30)):
        eq = next((e for e in equips if e["prefab"] == pf), None)
        if eq and (eq.get("sanityUpFlag") or "理智" in (eq.get("desc") or "")):
            easy_equips.append(equip_option(eq, rank))
    # 负理智装备单独记，不放进「恢复」推荐前排
    drain = [equip_option(e, 80) for e in equips if e.get("sanityDownFlag") and not e.get("sanityUpFlag")]

    def food_rank(pf, base):
        f = foods.get(pf)
        if not f or not (f.get("sanity") or 0) > 0:
            return None
        return _food_option(f, "sanity", base, "表内理智 %s" % f.get("sanity"))

    sanity_foods = [x for x in (
        food_rank("green_cap_cooked", 20),
        food_rank("taffy", 22),
        food_rank("cookedmandrake", 24),
        food_rank("icecream", 26),
    ) if x]
    # 再补表内高理智、且还没列入的前几名
    seen = {x["prefab"] for x in sanity_foods}
    ranked = sorted(
        (f for f in foods.values() if (f.get("sanity") or 0) > 0 and f["prefab"] not in seen),
        key=lambda f: -(f.get("sanity") or 0),
    )
    for i, f in enumerate(ranked[:8]):
        sanity_foods.append(_food_option(f, "sanity", 28 + i, "表内理智 %s" % f.get("sanity")))

    best_sanity = [home] + easy_equips + sanity_foods + [pick_flower_option()]
    # 掉理智的帽子不混进恢复清单，挂在字段里供查询避开
    best_sanity_avoid = drain[:8]

    def top(stat, key, n=12):
        rows = [f for f in foods.values() if (f.get(key) or 0) > 0]
        rows.sort(key=lambda f: -(f.get(key) or 0))
        out = [home]
        # 低门槛优先插在高数值前面的少数几条
        prefer = {
            "hunger": ["meatballs", "berries_cooked", "cookedmeat", "carrot_cooked", "bonestew"],
            "health": ["spidergland", "berries_cooked", "petals", "carrot_cooked"],
        }[stat]
        used = set()
        rank = 10
        for pf in prefer:
            f = foods.get(pf)
            if f and (f.get(key) or 0) > 0:
                out.append(_food_option(f, stat, rank, "低门槛，表内 %s=%s" % (key, f.get(key))))
                used.add(pf)
                rank += 2
        for f in rows:
            if f["prefab"] in used:
                continue
            out.append(_food_option(f, stat, rank, "表内 %s=%s" % (key, f.get(key))))
            rank += 1
            if len(out) >= n + 1:
                break
        return out

    return best_sanity, top("hunger", "hunger"), top("health", "health"), best_sanity_avoid


def build_tools(tips_rows, armor_rows, by_prefab, icon_cn, by_name):
    tips = {r["Prefab"]: r for r in tips_rows if r.get("Prefab")}
    armor = {r["Prefab"]: r for r in armor_rows}
    catalog = {}
    wanted = set(FOCUS_TOOLS) | set(FOCUS_HATS) | set(BUILDING_OVERRIDE)
    # 再收一批评分里常见的光源/护甲
    for pf in list(tips):
        if pf in ("torch", "lantern", "minerhat", "campfire", "firepit"):
            wanted.add(pf)
    for pf in wanted:
        cn, cn_src = name_cn(pf, by_prefab, icon_cn)
        rec = recipe_of(pf, by_name)
        building, bsrc = is_building(pf, by_name)
        tip = tips.get(pf) or {}
        arm = armor.get(pf) or {}
        # 耐久：工具用 tips 的次数；护甲用 armor 的 EquipCondition（与 tips 的整数耐久交叉）
        uses = tip.get("EquipFinitenessNum")
        if uses == 0:
            uses = None
        time_v = tip.get("EquipFinitenessTime")
        if time_v == 0:
            time_v = None
        absorb = arm.get("EquipAbsorb")
        if absorb in (0, 0.0, None) and tip.get("EquipAbsorb"):
            absorb = tip.get("EquipAbsorb")
            absorb_note = "tips.EquipAbsorb 是百分数"
        else:
            absorb_note = "resarmor.EquipAbsorb 是比例" if absorb not in (None, 0, 0.0) else None
        dmg = tip.get("EquipDamage")
        if dmg == 0:
            dmg = None
        entry = {
            "prefab": pf,
            "nameCn": cn,
            "nameCnSource": cn_src,
            "category": (by_prefab.get(pf) or {}).get("category"),
            "recipe": None if not rec else rec.get("materials"),
            "recipeId": None if not rec else rec.get("id"),
            "station": None if not rec else rec.get("station"),
            "technique": None if not rec else rec.get("technique"),
            "maxStack": stack_of(pf, by_prefab),
            "damage": dmg,
            "durabilityUses": uses,
            "durabilityTime": time_v,
            "durabilityTimeUnit": None,
            "armorAbsorb": absorb,
            "armorAbsorbNote": absorb_note,
            "equipCondition": arm.get("EquipCondition"),
            "isBuilding": building,
            "isBuildingSource": bsrc,
            "desc": desc_of(pf, by_prefab),
            "source": "resitem_tipslistimp+resarmorlistimp+recipes.json+items.json",
        }
        if pf == "torch":
            entry["durabilityUses"] = None
            entry["liveDurability"] = {
                "newTorch": 100,
                "source": "live_verified",
                "evidence": "notes/15 新火把耐久 100，用旧的显示 20。tips 表这三列都是 0，不把 100 写成表内值。",
            }
        catalog[pf] = entry
    stacks = {}
    for k in STACK_KEYS:
        stacks[k] = stack_of(k, by_prefab)
    return catalog, stacks


def build_buildings(by_name):
    buildings, items = [], []
    for name, r in by_name.items():
        flag, src = is_building(name, by_name)
        rec = {
            "prefab": name,
            "station": r.get("station") or "",
            "isBuilding": flag,
            "source": src,
            "materials": r.get("materials") or {},
        }
        if flag is True:
            buildings.append(rec)
        elif flag is False:
            items.append(rec)
    buildings.sort(key=lambda x: x["prefab"])
    return buildings, items


def build_threats(creatures):
    known = {
        "hound": ("high", "live_verified", "沙盒定期刷猎犬，贴脸可致死"),
        "firehound": ("high", "config_table", "与 hound 同族，Subtype=23"),
        "icehound": ("high", "config_table", "与 hound 同族，Subtype=24"),
        "crawlinghorror": ("critical", "live_verified", "低理智刷出，notes/15 实测致死"),
        "terrorbeak": ("critical", "config_table", "与 crawlinghorror 同族暗影，Subtype=72"),
        "crawlingnightmare": ("critical", "config_table", "暗影系，Subtype=71"),
        "nightmarebeak": ("critical", "config_table", "暗影系，Subtype=73"),
        "shadow_skittish": ("medium", "live_verified", "任务单点名。rescreature_template 没有这一行"),
        "deerclops": ("boss", "config_table", "Subtype=96，首领"),
        "bearger": ("boss", "config_table", "Subtype=95"),
        "moose": ("boss", "config_table", "Subtype=91"),
        "dragonfly": ("boss", "config_table", "Subtype=94"),
        "spider": ("medium", "config_table", "Tag 含 monster"),
        "spider_warrior": ("medium", "config_table", "Subtype=19"),
        "tentacle": ("high", "config_table", "Subtype=77"),
    }
    by_name = {r["Name"]: r for r in creatures}
    threats = []
    seen = set()
    for name, (level, source, note) in known.items():
        row = by_name.get(name)
        threats.append({
            "prefab": name,
            "level": level,
            "inTemplate": row is not None,
            "type": None if not row else row.get("Type"),
            "subtype": None if not row else row.get("Subtype"),
            "sanityAuraFlag": None if not row else row.get("Sanityaura"),
            "tag": None if not row else row.get("Tag"),
            "source": source,
            "note": note,
        })
        seen.add(name)
    for r in creatures:
        if r["Name"] in seen:
            continue
        tag = r.get("Tag") or ""
        if "monster" in tag or r["Name"].startswith("shadow"):
            threats.append({
                "prefab": r["Name"],
                "level": "listed",
                "inTemplate": True,
                "type": r.get("Type"),
                "subtype": r.get("Subtype"),
                "sanityAuraFlag": r.get("Sanityaura"),
                "tag": tag,
                "source": "config_table",
                "note": "Tag/名字命中 monster 或 shadow。Sanityaura 在这张表里只是 0/1，不是光环强度。",
            })
    threats.sort(key=lambda x: (x["level"], x["prefab"]))
    return threats


def survival_notes(rows, lang, lang_status):
    out = []
    for r in rows:
        out.append({
            "id": r["ID"],
            "descriptionId": r["Description"],
            "description": lang_text(lang, r["Description"]),
            "topTextId": r["TopText"],
            "topText": lang_text(lang, r["TopText"]),
            "topSub": r["TopSub"],
            "achieveId": r["AchieveId"],
            "award": r["Award"],
            "guideWindow": r["GuideWindow"],
            "guideWindowId": r["GuideWindowId"],
        })
    return out, lang_status


def explore_summary(rows, lang):
    """设置表是文案 id，不是机制参数。只保留去重后的可读名，避免把 364 行当规则。"""
    names = []
    seen = set()
    unresolved = 0
    for r in rows:
        text = lang_text(lang, r["Name"])
        setting = lang_text(lang, r["Setting"])
        if text is None and setting is None:
            unresolved += 1
        key = (text, setting, r["Icon"])
        if key in seen:
            continue
        seen.add(key)
        if len(names) < 40:
            names.append({
                "id": r["ID"],
                "icon": r["Icon"],
                "nameId": r["Name"],
                "name": text,
                "settingId": r["Setting"],
                "setting": setting,
            })
    return {
        "rows": len(rows),
        "uniqueShown": len(names),
        "unresolvedNameAndSetting": unresolved,
        "sample": names,
        "note": "这张表是探索设置的图标和文案 id，没有家园等级阈值、没有昼夜秒数。",
    }


def meta(table, status, rows, cols, gaps):
    return {
        "table": table,
        "status": status,
        "rows": rows if isinstance(rows, int) else len(rows),
        "columns": len(cols),
        "gaps": gaps,
    }


def main():
    built = _now()
    items = _load("items.json")["items"]
    recipes = _load("recipes.json")["recipes"]
    by_prefab, icon_cn = index_items(items)
    by_name = index_recipes(recipes)
    lang, lang_status = load_lang_numeric()

    tipsfood, st_tf = _rows("resitem_tipsfoodlistimp", TIPSFOOD_COLS)
    prepared, st_pf = _rows("respreparedfood_cfglistimp", PREPARED_COLS)
    cooked, st_ck = _rows("resitem_cookedlistimp", COOKED_COLS)
    tips, st_tips = _rows("resitem_tipslistimp", TIPS_COLS)
    armor_cols = armor_names()
    armor, st_ar = _rows("resarmorlistimp", armor_cols)
    buffs, st_bf = _rows("resbufflistimp", BUFF_COLS)
    survival, st_sv = _rows("ressurvivalnotelistimp", SURVIVAL_COLS)
    explore, st_ex = _rows("respersonalworld_exploresettinglistimp", EXPLORE_COLS)
    creatures, st_cr = _rows("rescreature_templatelistimp", CREATURE_COLS)

    statuses = {
        "resitem_tipsfoodlistimp": st_tf,
        "respreparedfood_cfglistimp": st_pf,
        "resitem_cookedlistimp": st_ck,
        "resitem_tipslistimp": st_tips,
        "resarmorlistimp": st_ar,
        "resbufflistimp": st_bf,
        "ressurvivalnotelistimp": st_sv,
        "respersonalworld_exploresettinglistimp": st_ex,
        "rescreature_templatelistimp": st_cr,
        "resweaponlistimp": "partial",
    }
    bad = [k for k, v in statuses.items() if k != "resweaponlistimp" and v != "exact"]
    if bad:
        raise SystemExit("解析未 exact，拒绝落库: %s" % bad)

    tf = _dicts(tipsfood, [c[0] for c in TIPSFOOD_COLS])
    pf = _dicts(prepared, [c[0] for c in PREPARED_COLS])
    ck = _dicts(cooked, [c[0] for c in COOKED_COLS])
    tp = _dicts(tips, [c[0] for c in TIPS_COLS])
    ar = _dicts(armor, [c[0] for c in armor_cols])
    bf = _dicts(buffs, [c[0] for c in BUFF_COLS])
    sv = _dicts(survival, [c[0] for c in SURVIVAL_COLS])
    ex = _dicts(explore, [c[0] for c in EXPLORE_COLS])
    cr = _dicts(creatures, [c[0] for c in CREATURE_COLS])

    foods = build_foods(tf, pf, ck, by_prefab, icon_cn)
    equips = sanity_equips(ar, by_prefab, icon_cn, by_name)
    best_s, best_h, best_hp, avoid = best_lists(foods, equips)
    tools, stacks = build_tools(tp, ar, by_prefab, icon_cn, by_name)
    buildings, item_recipes = build_buildings(by_name)
    threats = build_threats(cr)
    notes, notes_lang = survival_notes(sv, lang, lang_status)
    explore_sum = explore_summary(ex, lang)

    gaps = [
        "食物腐烂秒数只在 respreparedfood_cfg 里；生食/烤物的 perishTime 为 null，没有另表可 exact 对齐。",
        "resitem_cooked 只有 49 行，没有 green_cap→green_cap_cooked、berries→berries_cooked。烤物三维在 tipsfood，来源链不在 cooked 表。",
        "resarmor.SanityUp/SanityDown 是 0/1 标志，不是每分钟回复量。高礼帽/花环的回复速率不在表内。",
        "花环 items.desc 写会腐坏，但 resarmor.Spoiled=0。腐坏秒数未解出。",
        "火把在 resitem_tips 的次数/时间/耐久三列都是 0。新火把耐久 100 只来自 notes/15 真机，不写入表内字段。",
        "resweaponlistimp 有 63 列，行内夹着动画名，整表没有 exact 吃完。工具伤害/次数以 tips 的 exact 行为准。",
        "rescreature_template.Sanityaura 只有 0/1，不是光环强度。shadow_skittish 不在这张表。",
        "每棵树掉几根木头、砍一棵耗几次斧耐久，配置表没有。不估算棵数。",
        "背包容量只在 coords.json 注记里出现过「16/20 格」，没有当常量写进规则。",
        "buff.Effect 是 {类型,数值} 串，没有效果码到三维的对照表，不把 buff 算进恢复方案。",
        "探索设置表解出的是文案（如「春/无」），不是家园≤5 级这条机制。",
    ]
    if lang_status != "exact":
        gaps.append("中文语言表未加载（%s），生存笔记保留文案 id。" % lang_status)

    common_meta = {
        "builtAt": built,
        "builder": "ts/build_domain_kb.py",
        "parser": "build_knowledge.parse_rows",
        "language": {"status": lang_status, "entries": len(lang)},
        "gaps": gaps,
    }

    recovery = {
        "_meta": dict(common_meta, tables=[
            meta("resitem_tipsfoodlistimp", st_tf, tf, TIPSFOOD_COLS,
                 ["生食/烤物无 perishTime"]),
            meta("respreparedfood_cfglistimp", st_pf, pf, PREPARED_COLS,
                 ["PotLevel 是字符串（含引号的 high/low），不是整数"]),
            meta("resitem_cookedlistimp", st_ck, ck, COOKED_COLS, []),
            meta("resarmorlistimp", st_ar, ar, armor_cols,
                 ["SanityUp/SanityDown 为标志", "Spoiled 对花环为 0，与描述不符"]),
            meta("resitem_tipslistimp", st_tips, tp, TIPS_COLS,
                 ["SucculentPicked 列实际存的是 STRINGS.NAMES.* 或空串，列名与内容不符"]),
            meta("resbufflistimp", st_bf, bf, BUFF_COLS,
                 ["Effect 码未映射到三维"]),
            {"table": "items.json", "status": "exact", "rows": len(items)},
            {"table": "recipes.json", "status": "exact", "rows": len(recipes)},
        ]),
        "foods": foods,
        "sanityEquips": equips,
        "sanityAvoid": avoid,
        "bestSanityOptions": best_s,
        "bestHungerOptions": best_h,
        "bestHealthOptions": best_hp,
        "buffsRaw": [{
            "id": r["ID"], "buffType": r["BuffType"], "effect": r["Effect"],
            "duration": r["Duration"], "interval": r["Interval"],
        } for r in bf],
    }
    tools_doc = {
        "_meta": dict(common_meta, tables=[
            meta("resitem_tipslistimp", st_tips, tp, TIPS_COLS, ["火把三列耐久为 0"]),
            meta("resarmorlistimp", st_ar, ar, armor_cols, []),
            {"table": "resweaponlistimp", "status": "partial", "rows": None,
             "gaps": ["63 列整表未 exact，不采用其耐久数字"]},
            {"table": "recipes.json", "status": "exact", "rows": len(recipes)},
            {"table": "items.json", "status": "exact", "rows": len(items)},
        ]),
        "tools": tools,
        "stackSizes": stacks,
        "stackNote": "maxStack=0 表示不堆叠，占独立格。40 是草/树枝/燧石的堆叠上限。",
    }
    world = {
        "_meta": dict(common_meta, tables=[
            meta("ressurvivalnotelistimp", st_sv, sv, SURVIVAL_COLS,
                 [] if lang_status == "exact" else ["文案 id 未还原"]),
            meta("respersonalworld_exploresettinglistimp", st_ex, ex, EXPLORE_COLS,
                 ["只有文案 id，没有机制参数"]),
        ]),
        "home": LIVE_RULES["home"],
        "sandbox": LIVE_RULES["sandbox"],
        "cave": LIVE_RULES["cave"],
        "uiMechanics": LIVE_RULES["uiMechanics"],
        "survivalNotes": notes,
        "exploreSettings": explore_sum,
    }
    trees = {
        "includePrefabs": ["evergreen", "evergreen_sparse", "deciduoustree",
                           "twiggytree", "marsh_tree", "mushtree", "livingtree"],
        "excludeSubstring": ["stump", "sapling"],
        "requireAction": 11,
        "source": "live_verified",
        "evidence": "notes/13c：evergreen_new actions 含 11 可砍；stump 排除；sapling 也有 11 但砍了不消耗，不当活树。",
    }
    entities = {
        "_meta": dict(common_meta, tables=[
            meta("rescreature_templatelistimp", st_cr, cr, CREATURE_COLS,
                 ["Sanityaura 只是 0/1", "shadow_skittish 不在表内",
                  "DropId 未与 loot 表关联"]),
        ]),
        "actionCodes": {
            "9": "pick/interact",
            "11": "chop",
            "145": "decoration",
        },
        "actionCodeSource": "live_verified notes/13c",
        "trees": trees,
        "threats": threats,
        "sanityAuraNote": "Sanityaura 列在 117 行里只有 0 和 1，不能当光环强度。",
        "buildings": {
            "rule": "工位 BUILD/LIGHT/SCIENCE/DECOR/PLANT 的产物进 placing；"
                    "显式表里的道具（花环/斧/稿）留在背包。来源 craft_skill.py，不是配置表布尔列。",
            "buildingStations": sorted(BUILDING_STATIONS),
            "examples": buildings[:40],
            "exampleCount": len(buildings),
            "itemExamples": [r for r in item_recipes if r["prefab"] in (
                "axe", "torch", "flowerhat", "tophat", "pickaxe", "spear", "armorgrass")],
        },
    }

    outs = {
        "recovery_catalog.json": recovery,
        "tools_catalog.json": tools_doc,
        "world_rules.json": world,
        "entity_catalog.json": entities,
    }
    for name, doc in outs.items():
        path = os.path.join(KB, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        print("wrote", name, "bytes", os.path.getsize(path))

    print("--- parse ---")
    for k, v in statuses.items():
        print("  %-42s %s" % (k, v))
    print("foods", len(foods), "sanityEquips", len(equips), "tools", len(tools))
    print("lang", lang_status, len(lang))
    gf = foods.get("green_cap_cooked") or {}
    print("green_cap_cooked", gf.get("sanity"), gf.get("nameCn"))
    print("tophat", tools.get("tophat", {}).get("nameCn"), "axe uses",
          tools.get("axe", {}).get("durabilityUses"))
    print("survival0", notes[0].get("description"), notes[0].get("topText"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
