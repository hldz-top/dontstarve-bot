#!/usr/bin/env python3
"""领域知识库查询。只读 JSON，进程内缓存，无副作用。

  python3 ts/domain_kb.py --summary
  python3 ts/domain_kb.py --estimate-wood 20
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
KB = os.path.join(ROOT, "knowledge")

_CACHE = {}

STAT_KEY = {"sanity": "sanity", "hunger": "hunger", "health": "health"}
BEST_KEY = {
    "sanity": "bestSanityOptions",
    "hunger": "bestHungerOptions",
    "health": "bestHealthOptions",
}
# coords.json 注记「16/20 格」按占用/容量来读。不当成已测定常量，只用于趟数估算并标明。
BAG_SLOTS_NOTED = 20
# 会改移速的随身装备。加成数值表里没有，不在这里编。
SPEED_EQUIP_PREFABS = ("cane", "orangestaff", "yellowamulet", "ruinshat")


def _load(name):
    if name not in _CACHE:
        with open(os.path.join(KB, name), encoding="utf-8") as f:
            _CACHE[name] = json.load(f)
    return _CACHE[name]


def recovery():
    return _load("recovery_catalog.json")


def tools():
    return _load("tools_catalog.json")


def world():
    return _load("world_rules.json")


def entities():
    return _load("entity_catalog.json")


def _norm_inv(inventory):
    out = {}
    if not inventory:
        return out
    if isinstance(inventory, dict):
        for k, v in inventory.items():
            try:
                out[str(k)] = int(v)
            except (TypeError, ValueError):
                out[str(k)] = 1
        return out
    if isinstance(inventory, (list, tuple)):
        for it in inventory:
            if isinstance(it, dict):
                pf = it.get("prefab") or it.get("name")
                n = it.get("count") or it.get("num") or 1
            else:
                pf, n = it, 1
            if pf:
                out[str(pf)] = out.get(str(pf), 0) + int(n)
    return out


def get_food_info(prefab):
    return (recovery().get("foods") or {}).get(prefab)


def top_foods(by="sanity", limit=15):
    key = STAT_KEY.get(by, by)
    rows = []
    for f in (recovery().get("foods") or {}).values():
        v = f.get(key)
        if isinstance(v, (int, float)) and v > 0:
            rows.append(f)
    rows.sort(key=lambda f: (-(f.get(key) or 0), f.get("prefab") or ""))
    return rows[:limit]


def get_tool_info(prefab):
    return (tools().get("tools") or {}).get(prefab)


def _items_by_prefab():
    if "_by_prefab" not in _CACHE:
        idx = {}
        raw = (_load("items.json").get("items") or {})
        rows = raw.values() if isinstance(raw, dict) else raw
        for row in rows:
            if not isinstance(row, dict):
                continue
            pf = row.get("prefab")
            if pf and pf not in idx:
                idx[str(pf)] = row
        _CACHE["_by_prefab"] = idx
    return _CACHE["_by_prefab"]


def _catalog_text(prefab, *keys):
    """只取表里已有的中文名/描述。空的就没有，不编一个。"""
    sources = (get_tool_info(prefab) or {}, _items_by_prefab().get(prefab) or {})
    for src in sources:
        for key in keys:
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def get_speed_options(inventory):
    """背包/随身里已有的加速装备。不写移速倍率，表里没有这个数。"""
    inv = _norm_inv(inventory)
    out = []
    for prefab in SPEED_EQUIP_PREFABS:
        try:
            n = int(inv.get(prefab) or 0)
        except (TypeError, ValueError):
            n = 0
        if n <= 0:
            continue
        row = {"prefab": prefab, "count": n}
        name = _catalog_text(prefab, "nameCn", "name")
        desc = _catalog_text(prefab, "desc")
        if name:
            row["nameCn"] = name
        if desc:
            row["desc"] = desc
        out.append(row)
    return out


def stack_size(prefab):
    stacks = tools().get("stackSizes") or {}
    if prefab in stacks:
        return stacks[prefab]
    food = get_food_info(prefab)
    if food and food.get("maxStack") is not None:
        return food["maxStack"]
    tool = get_tool_info(prefab)
    if tool and tool.get("maxStack") is not None:
        return tool["maxStack"]
    return None


def get_world_rule(key):
    doc = world()
    if key in doc and key != "_meta":
        return doc[key]
    return None


def _owned_options(stat, inventory):
    inv = _norm_inv(inventory)
    if not inv:
        return []
    key = STAT_KEY[stat]
    out = []
    foods = recovery().get("foods") or {}
    for pf, n in inv.items():
        if n <= 0:
            continue
        food = foods.get(pf)
        if food and isinstance(food.get(key), (int, float)) and food[key] > 0:
            out.append({
                "id": "bag:" + pf,
                "kind": "inventory",
                "prefab": pf,
                "nameCn": food.get("nameCn"),
                "stat": stat,
                "amount": food.get(key),
                "count": n,
                "cost": "背包已有",
                "prerequisite": "已在背包，×%s" % n,
                "perishes": food.get("perishTime") not in (None, 0, 0.0),
                "source": food.get("source"),
                "rank": 1,
                "why": "不用现做。表内 %s=%s" % (key, food.get(key)),
            })
        if stat == "sanity":
            for eq in recovery().get("sanityEquips") or []:
                if eq.get("prefab") == pf and eq.get("sanityUpFlag"):
                    out.append({
                        "id": "bag-equip:" + pf,
                        "kind": "inventory",
                        "prefab": pf,
                        "nameCn": eq.get("nameCn"),
                        "stat": "sanity",
                        "amount": None,
                        "count": n,
                        "cost": "背包已有，装备",
                        "prerequisite": "已在背包",
                        "perishes": bool(eq.get("perishes")),
                        "source": "resarmorlistimp",
                        "rank": 1,
                        "why": "SanityUp 标志为 1，速率不在表内。",
                    })
    out.sort(key=lambda x: (-(x.get("amount") or 0), x.get("prefab") or ""))
    return out


def get_recovery_plan(stat, home_level=None, inventory=None, in_sandbox=True):
    """按成本/速度给恢复方案。家园≤5 级时免费回满排第一，且不只返回花瓣。"""
    if stat not in BEST_KEY:
        return []
    base = list(recovery().get(BEST_KEY[stat]) or [])
    home_opts, rest = [], []
    for opt in base:
        if opt.get("id") == "home_free_fill":
            if home_level is None or home_level > 5:
                continue
            item = dict(opt)
            item["inSandbox"] = bool(in_sandbox)
            if in_sandbox:
                item["prerequisite"] = (
                    "家园 %s 级≤5。人在沙盒：回家后三维回满，沙盒时间暂停，不能靠这跳黑夜。"
                    % home_level)
            else:
                item["prerequisite"] = "已在家园，等级 %s≤5，站着就回。" % home_level
            home_opts.append(item)
            continue
        if stat == "sanity" and opt.get("prefab") == "petals":
            continue
        rest.append(dict(opt))
    owned = _owned_options(stat, inventory)
    rest.sort(key=lambda x: (
        x.get("rank", 50),
        -(x.get("amount") or 0) if isinstance(x.get("amount"), (int, float)) else 0,
    ))
    return home_opts + owned + rest


def _slots_for(count, prefab):
    ss = stack_size(prefab)
    if not count:
        return 0
    if ss in (None, 0):
        return count  # 不堆叠，一件一格
    return (count + ss - 1) // ss


def estimate_wood_campaign(target_stacks=20, have_inventory=None, home_level=4):
    """20 组木头的格子预算。棵数和斧耗没有表内依据，不估。"""
    log_ss = stack_size("log")
    if not log_ss:
        log_ss = None
    logs = None if not log_ss else int(target_stacks) * int(log_ss)
    axe = get_tool_info("axe") or {}
    gaxe = get_tool_info("goldenaxe") or {}
    torch = get_tool_info("torch") or {}
    inv = _norm_inv(have_inventory)

    # 备用 4 把斧 + 4 支火把：成品各占 1 格；原料按 40 堆叠。
    spare_axes, spare_torches = 4, 4
    mats = {}
    for rec, n in ((axe.get("recipe") or {}, spare_axes),
                   (torch.get("recipe") or {}, spare_torches)):
        for k, v in rec.items():
            mats[k] = mats.get(k, 0) + int(v) * n
    mat_slots = {}
    material_slot_total = 0
    for k, v in mats.items():
        slots = _slots_for(v, k)
        mat_slots[k] = {"count": v, "stack": stack_size(k), "slots": slots}
        material_slot_total += slots
    finished_slots = spare_axes + spare_torches
    log_slots = int(target_stacks)
    bag = BAG_SLOTS_NOTED

    def trips(extra):
        return (log_slots + extra + bag - 1) // bag

    have_logs = inv.get("log") or 0
    return {
        "targetStacks": int(target_stacks),
        "logStackSize": log_ss,
        "logsNeeded": logs,
        "logsStillNeed": None if logs is None else max(0, logs - have_logs),
        "treesEstimate": None,
        "treesNote": "配置表没有每棵树的圆木掉落，不估砍树数。",
        "axe": {
            "prefab": "axe",
            "uses": axe.get("durabilityUses"),
            "damage": axe.get("damage"),
            "recipe": axe.get("recipe"),
            "usesPerTree": None,
            "axesNeeded": None,
            "note": "次数来自 resitem_tips exact。每棵耗几次没有表，不算总消耗。",
        },
        "goldenaxe": {
            "uses": gaxe.get("durabilityUses"),
            "recipe": gaxe.get("recipe"),
            "note": "同次数下黄金斧更耐用（400 vs 100），但要金块和科学机器二本。",
        },
        "torch": {
            "recipe": torch.get("recipe"),
            "configDurability": torch.get("durabilityUses"),
            "liveNewTorch": (torch.get("liveDurability") or {}).get("newTorch"),
            "note": "表内耐久为空。真机新火把显示 100，不拿来反推总支数。",
        },
        "homeLevel": home_level,
        "homeRefill": home_level is not None and home_level <= 5,
        "bagSlotsNoted": bag,
        "bagSlotsNote": "coords.json 注记背包曾显示 16/20。下面趟数按容量 20 估算，不是表内常量。",
        "carry": {
            "logsSlots": log_slots,
            "finishedSpares": {
                "axes": spare_axes,
                "torches": spare_torches,
                "slots": finished_slots,
                "why": "axe/torch maxStack=0，一把一格。",
            },
            "stackedMaterials": {
                "forAxes": spare_axes,
                "forTorches": spare_torches,
                "materials": mat_slots,
                "slots": material_slot_total,
                "why": "树枝/燧石/草堆叠 40，同样 4+4 件备用只占 %s 格，成品要 %s 格。"
                       % (material_slot_total, finished_slots),
            },
            "slotSave": finished_slots - material_slot_total,
        },
        "trips": {
            "logsOnlyIfToolsEquipped": trips(0),
            "logsPlusFinishedSpares": trips(finished_slots),
            "logsPlusStackedMaterials": trips(material_slot_total),
            "recommended": "斧和火把拿在手上不占背包。背包优先塞圆木。"
                           "备用走原料堆叠，不要背一排成品斧/火把。",
        },
    }


# 5 = CHOP 砍伐。11 = DIG。活树不挖，只挖砍倒后留下的树类树桩。
CHOP_ACTION = 5
DIG_ACTION = 11
# 10 = MINE 采矿。手持鹤嘴锄时右侧动作键对矿石发的就是这个码。
MINE_ACTION = 10
TREE_PREFAB_KEYS = (
    "evergreen", "deciduous", "twiggy", "marsh_tree", "tree_marsh",
    "mushtree", "livingtree", "palm",
)
# 可挖矿石。rock2 是饥荒金矿石（实机详情金块1+木头4+石头4）；rock1/rock_flintless 是普通石矿。
# boulder 是手游的大石堆。表外带 rock_ 前缀的也算，漏了不至于空手。
ROCK_PREFAB_KEYS = (
    "rock1", "rock2", "rock_flintless", "rock_moon", "rock_petrified_tree", "boulder",
)
GOLD_ROCK_KEYS = ("rock2", "rock_gold")
# 科学机器。researchlab 是 1 级，researchlab2 是炼金引擎。造过一台就不再造第二台。
SCIENCE_MACHINE_PREFABS = ("researchlab", "researchlab2")
# 名字带这些词的不是矿石：大理石/树桩/墙/地上的燧石散落物。
ROCK_FORBID_KEYS = ("marble", "stump", "wall", "flint")
# 这些词出现在 prefab 里就绝不能当树桩挖。树苗/草/浆果/坟墓/大理石都在这里。
STUMP_FORBID_KEYS = (
    "sapling", "grass", "berry", "grave", "mound", "marble", "flower", "reeds",
)


def is_choppable_tree(unit):
    if not isinstance(unit, dict):
        return False
    prefab = str(unit.get("prefab") or "")
    actions = unit.get("actions") or []
    try:
        actions = [int(a) for a in actions]
    except (TypeError, ValueError):
        return False
    if CHOP_ACTION not in actions:
        return False
    low = prefab.lower()
    if "stump" in low or "sapling" in low or "marble" in low:
        return False
    return any(k in low for k in TREE_PREFAB_KEYS)


def is_diggable_stump(unit):
    """树类树桩才可挖。活树（还带 CHOP）不挖，树苗/草/坟墓一律否。"""
    if not isinstance(unit, dict):
        return False
    actions = unit.get("actions") or []
    try:
        actions = [int(a) for a in actions]
    except (TypeError, ValueError):
        return False
    if DIG_ACTION not in actions or CHOP_ACTION in actions:
        return False
    low = str(unit.get("prefab") or "").lower()
    if any(k in low for k in STUMP_FORBID_KEYS):
        return False
    if "stump" in low or any(k in low for k in TREE_PREFAB_KEYS):
        return True
    return False


def is_mineable_rock(unit):
    """带 MINE 动作的可采矿。rock2 是金矿，rock1/rock_flintless 是普通矿。

    大理石/树桩/墙/地上的燧石散落物一律不是矿：名字里带 marble/stump/wall/flint
    的排除（rock_flintless 这种已知矿石在排除前先按表命中）。
    """
    if not isinstance(unit, dict):
        return False
    if MINE_ACTION not in _unit_actions(unit):
        return False
    low = engine_prefab(unit.get("prefab") or unit.get("name"))
    if not low:
        return False
    if low in ROCK_PREFAB_KEYS:
        return True
    if any(k in low for k in ROCK_FORBID_KEYS):
        return False
    return low.startswith("rock_")


def is_gold_rock(unit):
    """金矿石。手游 rock2 就是饥荒金矿石，优先挖它；rock1/rock_flintless 只是普通石头。"""
    if not is_mineable_rock(unit):
        return False
    low = engine_prefab(unit.get("prefab") or unit.get("name"))
    return bool(low) and any(k in low for k in GOLD_ROCK_KEYS)


def is_science_machine(unit):
    """科学机器/炼金引擎。引擎前缀 ds_ 和后缀 _build 先剥掉再比。

    放置预览幽灵不是建成的建筑：实机截获的 researchlab 预览是
    {'id': 110000002, 'cls': 'UnitVirtualHome', 'actions': []}，而真落地后是
    {'id': 546, 'cls': 'UnitHome', 'actions': [54]}。cls 含 virtual 一律先排掉，
    否则感知层会把放置态预览当成 has_science_machine=True。
    """
    if not isinstance(unit, dict):
        return False
    cls = str(unit.get("cls") or "").lower()
    if "virtual" in cls:
        return False
    stem = engine_prefab(unit.get("prefab") or unit.get("name"))
    return bool(stem) and stem in SCIENCE_MACHINE_PREFABS


# 真机 threats 表里出现过的等级。表外等级不当敌怪。
_THREAT_LEVELS = ("critical", "high", "boss", "medium", "listed")
# 手游 prefab 带引擎后缀：spider_build、hound_build、firehound_build。
# 精确匹配漏判，去掉后缀再查一次表。
ENGINE_SUFFIXES = ("_build", "_basic", "_mob", "_monster", "_enemy", "_npc")
# 手游实机 prefab 还带引擎前缀：ds_tallbird_basic、ds_merm_basic、ds_hound_build。
# Run #11 抓到高脚鸟真名 ds_tallbird_basic，只剥后缀会留成 ds_tallbird 漏识别。
ENGINE_PREFIXES = ("ds_",)
# 名字里带这些词就不是移动怪：掉落物 / 静态巢穴 / 装饰。路过不回家。
HOSTILE_FORBID_KEYS = (
    "spiderden", "spider_cocoon", "spidergland", "spidereggsack", "spiderhat",
    "houndstooth", "houndmound",
    "tentaclespike", "tentaclespots",
    "mermhouse",
    # 高脚鸟蛋两种写法都收：实机记忆读到过 tallbird_egg UnitItem，别把蛋当怪。
    "tallbird_egg", "tallbirdegg", "tallbirdnest",
    # 角蛙的掉落物/食谱/特效/宠物：名字都带 frog，但绝不咬人。
    "froglegs", "frogglebunwich", "frogsplash", "critter_frog",
    # 无花果炖蛙腿，是口粮不是怪。掉在地上也不能吓得回家。
    "frognewton",
)
# 手游敌怪前缀。鸟/兔/蝴蝶/花/地上资源都不在这里。
HOSTILE_PREFIXES = (
    "spider", "hound", "firehound", "icehound", "crawlinghorror", "terrorbeak",
    "leif", "treeguard", "tentacle", "merm", "tallbird", "killerbee", "walrus",
    "bishop", "knight", "rook", "krampus", "deerclops", "bearger", "dragonfly",
    "moose", "frog",
)
# 前缀对上之后再看尾巴：战利品、装备、蓝图、建筑不是活怪。
# 没有这一层，walrus_tusk / bearger_fur / houndwhistle 躺在地上也会被当成怪。
# "_house" 收的是静态巢屋：秋季空海象巢 walrus_house 不咬人，别把房子当活体敌怪。
# 活体 walrus / little_walrus / icehound 不带 house，仍按活怪处理。
LOOT_TAIL_KEYS = (
    "_bait", "_fur", "_tusk", "_eyeball", "_hat", "_head", "_tooth", "whistle",
    "sack", "vest", "hard", "chest", "furnace", "_health", "hole", "whip",
    "blueprint", "gem", "_silk", "_meat", "_gland", "_horn", "_house",
)
# 高速追击怪。实测约 10 单位/秒，预警线和禁区半径都要比普通怪提前。
# 唯一事实来源：脊髓的逃跑距离和小脑的禁区半径都查这一份。
# 高脚鸟（tallbird）实测移速快、单口 50 伤且穷追不舍，跑不掉，必须按高速怪提前预警。
FAST_HOSTILE_PREFABS = (
    "hound", "firehound", "icehound", "crawlinghorror", "terrorbeak",
    "tallbird",
)
# 唯一允许自卫反杀的敌人：猎犬系（强制追击、堵门、跑得比人快，不打就甩不掉）。
# 平时躲怪不打：树精（leif/treeguard）、蜘蛛（spider/spider_warrior）、角蛙（frog）、
# 高脚鸟（tallbird）、Boss/触手/暗影怪一律只躲不打 —— 蜘蛛会带增援、角蛙成群、
# 树精慢速高伤、高脚鸟高速高伤（单口约 50），原地硬拼只会被磨死。表外一律撤离，绝不主动开打。
FIGHTABLE_HOSTILES = ("hound", "firehound", "icehound")
# 敌怪巢穴/危险刷新点。认识它们是为了绕开，不是为了逃跑。
NEST_KEYS = (
    "spider_cocoon", "spiderden", "wasphive", "houndmound", "mermhouse",
    "tallbirdnest",
    # 青蛙池塘是角蛙刷新点：pond_mos 带后缀，单独列；裸 pond 在 is_hostile_nest 里精确匹配。
    "pond_mos",
)
# 引擎通用攻击动作码。UnitCreature 带这个码就是能咬人的活怪，
# UnitCampItem 带这个码就是会刷怪的巢穴，不用等人工补 prefab 白名单。
ATTACK_ACTION_ID = 6
# 带攻击动作但绝不还手的被动生物。表外没有的仍按引擎码判敌。
PASSIVE_CREATURES = frozenset({
    "crow", "robin", "robin_winter", "canary", "puffin", "butterfly", "rabbit",
    "beefalo", "babybeefalo", "pigman", "bunnyman", "chester", "hutch", "perd",
    "catcoon", "catcooman", "mole", "koalefant_summer", "koalefant_winter",
    "glommer",
    "mandrake", "smallbird", "teenbird", "lightninggoat", "penguin", "bee",
})
# 纯视觉暗影特效：饥荒里不攻击玩家，贴脸也只是画面抖动，绝不触发逃跑。
# 实机 Cycle 4 曾把 shadow_skittish@7.06 误判成贴脸怪逃回家。
# 真暗影怪（crawlinghorror / terrorbeak / crawlingnightmare / nightmarebeak）
# 不在这里，仍严格按敌怪处理。
HARMLESS_SHADOW_PREFABS = frozenset({
    "shadow_skittish", "shadowwatcher",
})
# 地上资源/可采集物的引擎 cls 也可能是 UnitCreature 且带 action 6。
PASSIVE_RESOURCES = frozenset({
    "flint", "flowers", "flower", "goldnugget", "gold_nugget", "grass",
    "grass1", "cutgrass", "sapling", "twigs", "log", "rocks", "rock", "rock1",
    "rock2", "pinecone", "acorn", "berrybush", "carrot", "mushrooms", "seeds",
})
# 己方/友好建筑前缀。UnitCampItem 带攻击码也不是敌怪巢穴。
FRIENDLY_CAMP_PREFIXES = (
    "home_", "pighouse", "rabbithouse", "campfire", "firepit", "researchlab",
    "treasurechest", "tent", "siestahut", "beebox", "birdcage", "cookpot",
    "icebox", "wall_", "multiplayer_portal",
)


def engine_prefab(prefab):
    """小写并剥掉手游引擎前后缀。

    ds_tallbird_basic → tallbird；ds_merm_basic → merm；ds_hound_build → hound；
    SPIDERDEN_BUILD → spiderden。前后缀都要剥：只剥后缀会留成 ds_tallbird 漏识别。
    """
    low = str(prefab or "").strip().lower()
    changed = True
    while changed:
        changed = False
        for prefix in ENGINE_PREFIXES:
            if low.startswith(prefix) and len(low) > len(prefix):
                low = low[len(prefix):]
                changed = True
        for suffix in ENGINE_SUFFIXES:
            if low.endswith(suffix) and len(low) > len(suffix):
                low = low[: -len(suffix)]
                changed = True
    return low


def _threat_row(prefab):
    """先按原样精确查，再按去掉引擎后缀的名字查。都查不到返回 None。"""
    raw = str(prefab or "")
    low = engine_prefab(raw)
    for row in entities().get("threats") or []:
        name = str(row.get("prefab") or "")
        if name == raw:
            return row
    if not low:
        return None
    for row in entities().get("threats") or []:
        if engine_prefab(row.get("prefab")) == low:
            return row
    return None


def is_hostile(prefab):
    """真怪物。地上资源、鸟、兔、蝴蝶、花、静态巢穴一律 False。"""
    if not prefab:
        return False
    low = engine_prefab(prefab)
    # 视觉暗影特效会带攻击动作码混进 threats 表，必须先在表前面豁免掉。
    if low in HARMLESS_SHADOW_PREFABS:
        return False
    row = _threat_row(prefab)
    if row is not None:
        return row.get("level") in _THREAT_LEVELS
    if not low:
        return False
    # 前后缀都去掉下划线再比，spider_cocoon 和 spidercocoon 两种写法都认。
    flat = low.replace("_", "")
    if any(key.replace("_", "") in flat for key in HOSTILE_FORBID_KEYS):
        return False
    if not any(low.startswith(prefix) for prefix in HOSTILE_PREFIXES):
        return False
    # 名字对上了但尾巴是战利品/装备/蓝图/建筑：躺在地上的资源，不是活怪。
    return not any(key.replace("_", "") in flat for key in LOOT_TAIL_KEYS)


def is_hostile_nest(prefab):
    """敌怪巢穴/刷新点：蜘蛛巢、黄蜂巢、猎犬丘、鱼人屋、高鸟窝、青蛙池塘。

    大小写不敏感，_build 后缀也一并去掉。认识它们是为了绕开，不是为了逃跑。
    池塘按引擎名精确判：pond / pond_build 认，pond_algae 这类地上杂物不认。
    """
    low = engine_prefab(prefab)
    if not low:
        return False
    if low == "pond":
        return True
    return any(key in low for key in NEST_KEYS)


def _unit_actions(unit):
    """把 unit["actions"] 收成整数集合。缺失或不是列表就给空集合。"""
    if not isinstance(unit, dict):
        return set()
    raw = unit.get("actions")
    if not isinstance(raw, (list, tuple)):
        return set()
    out = set()
    for act in raw:
        try:
            out.add(int(act))
        except (TypeError, ValueError):
            continue
    return out


def _flat_hit(stem, keys):
    """去下划线比较。spider_cocoon 与 spidercocoon 两种写法都认。"""
    flat = str(stem or "").replace("_", "")
    return any(str(key).replace("_", "") in flat for key in keys)


# 被动名字的下划线变体前缀：butterfly_basic、rabbit_winter、beefalo_domesticated。
# 只认「名字 + _」，所以 killerbee 不以 bee_ 开头、pigguard 不以 pigman_ 开头，仍是敌怪。
_PASSIVE_PREFIXES = tuple(
    p + "_" for p in sorted(PASSIVE_CREATURES | PASSIVE_RESOURCES)
)


def _is_passive_stem(stem):
    """stem 命中被动表 / 无害暗影表，或带被动名字的下划线变体前缀。"""
    if not stem:
        return False
    if stem in PASSIVE_CREATURES or stem in PASSIVE_RESOURCES:
        return True
    # 无害暗影特效即使带 UnitCreature + 攻击动作码也不是活体敌怪。
    if stem in HARMLESS_SHADOW_PREFABS:
        return True
    return any(stem.startswith(prefix) for prefix in _PASSIVE_PREFIXES)


def is_hostile_unit(unit):
    """引擎级通用敌怪识别。已知表查不到的新怪，靠 cls+攻击动作码兜底。

    只认 UnitCreature + action 6，且先排除被动生物、地上资源、战利品/建筑，
    绝不把兔子、蜜蜂、乌鸦、燧石判成敌人。
    """
    if not isinstance(unit, dict):
        return False
    if unit.get("hostile") is True:
        return True
    prefab = unit.get("prefab") or unit.get("name")
    if is_hostile(prefab):
        return True
    # 静态巢穴不是活怪，是否敌对交给 is_hostile_nest_unit。
    if is_hostile_nest(prefab):
        return False
    if str(unit.get("cls") or "") != "UnitCreature":
        return False
    if ATTACK_ACTION_ID not in _unit_actions(unit):
        return False
    stem = engine_prefab(prefab)
    if not stem:
        # 引擎明确说这是个会还手的 UnitCreature，名字没读出来也先当敌人。
        return True
    if _is_passive_stem(stem):
        return False
    if _flat_hit(stem, HOSTILE_FORBID_KEYS) or _flat_hit(stem, LOOT_TAIL_KEYS):
        return False
    return True


def is_hostile_nest_unit(unit):
    """引擎级通用敌怪巢穴识别：UnitCampItem + action 6，排除己方/友好建筑。"""
    if not isinstance(unit, dict):
        return False
    prefab = unit.get("prefab") or unit.get("name")
    if is_hostile_nest(prefab):
        return True
    if str(unit.get("cls") or "") != "UnitCampItem":
        return False
    if ATTACK_ACTION_ID not in _unit_actions(unit):
        return False
    stem = engine_prefab(prefab)
    if not stem:
        # 名字没读出来就没法排除己方建筑。引擎已明确说这是会刷怪的营地物件，
        # 先按巢穴绕开，宁可多绕 10 格也不站上去。
        return True
    return not any(stem.startswith(prefix) for prefix in FRIENDLY_CAMP_PREFIXES)


def is_fightable_hostile(unit):
    """能安全反杀的唯一敌人类：活体敌怪（非巢穴）且去引擎后缀后在 FIGHTABLE_HOSTILES 内。

    只有猎犬/火猎犬/冰猎犬。树精、蜘蛛、蜘蛛战士、角蛙、Boss、触手、暗影怪都不算：
    它们只躲不打。策略的唯一事实来源是 combat.is_engageable_hostile。
    """
    if not isinstance(unit, dict):
        return False
    if not is_hostile_unit(unit) or is_hostile_nest_unit(unit):
        return False
    stem = engine_prefab(unit.get("prefab") or unit.get("name"))
    return bool(stem) and stem in FIGHTABLE_HOSTILES


def _nm(opt):
    return opt.get("nameCn") or opt.get("prefab") or opt.get("id")


def summary_for_prompt(home_level=4, max_chars=900):
    """给慢层 / jev 的短摘要。超长就截断。"""
    axe = get_tool_info("axe") or {}
    gaxe = get_tool_info("goldenaxe") or {}
    torch = get_tool_info("torch") or {}
    shovel = get_tool_info("shovel") or {}
    flower = get_tool_info("flowerhat") or {}
    hat = get_tool_info("tophat") or {}
    cap = get_food_info("green_cap_cooked") or {}
    taffy = get_food_info("taffy") or {}
    petals = get_food_info("petals") or {}
    balls = get_food_info("meatballs") or {}
    home = "家园≤5级站着回血/饿/理智（血约 6 秒 +10，饿/理智回满）。" if home_level is not None and home_level <= 5 else "家园已超过 5 级，不能再当免费回三维。"
    lines = [
        "设定摘要（表内数字，缺的不编）：",
        home + "离开沙盒后沙盒时间暂停，不能靠回家跳黑夜。家园没有昼夜轮盘。",
        "理智：花环 SanityUp=1（花瓣×12，描述写缓慢回复且会腐，表内 Spoiled=0、速率空）。"
        "高礼帽 SanityUp=1（丝绸×6，需科学机器；描述没写回理智，只有标志）。"
        "烤绿蘑菇理智 %s，太妃糖理智 %s。"
        "花瓣食物理智 %s、生命 %s，采花才是教程里的回理智动作，量未知。"
        % (cap.get("sanity"), taffy.get("sanity"), petals.get("sanity"), petals.get("health")),
        "饥饿：肉丸 %s。回血别只盯花瓣。" % balls.get("hunger"),
        "斧 伤害%s 次数%s 配方树枝×1燧石×1，不堆叠。黄金斧次数%s（金块×2树枝×4，二本）。"
        "火把配方草×2树枝×2，tips 耐久为空；真机新的显示 100。"
        % (axe.get("damage"), axe.get("durabilityUses"), gaxe.get("durabilityUses")),
        "堆叠：圆木20，草/树枝/燧石40。工具 maxStack=0 占独立格，原料堆叠省格。",
        "沙盒有昼夜。黑夜无光会致死，傍晚掉理智，低理智刷暗影（爬行暗影怪实测致死），定期猎犬。"
        "洞穴白天也暗，别用亮度判夜。开小地图会暂停，可当急刹车。",
        "砍活树：evergreen/tree_marsh 等且 actions 含 5，排除 stump/sapling/marble。",
        "树桩（树类且 actions 有 %s、没有 %s）可用铲子（shovel，树枝×2 燧石×2，%s 耐久）挖出 +1 原木，绝不挖树苗/草/坟墓。"
        % (DIG_ACTION, CHOP_ACTION, shovel.get("durabilityUses") if shovel.get("durabilityUses") is not None else 25),
        "加速道具（如步行手杖 cane）与宠物/坐骑会改变移速，寻路按实测位移自动校准。",
    ]
    text = "".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars - 1] + "…"
    return text


def main(argv=None):
    p = argparse.ArgumentParser(description="领域知识库查询")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--estimate-wood", type=int, metavar="STACKS")
    p.add_argument("--home-level", type=int, default=4)
    args = p.parse_args(argv)
    if args.summary:
        print(summary_for_prompt(home_level=args.home_level))
        return 0
    if args.estimate_wood is not None:
        doc = estimate_wood_campaign(args.estimate_wood, home_level=args.home_level)
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
