#!/usr/bin/env python3
"""领域知识库离线单测。不连 adb、不碰模拟器。"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
KB = os.path.join(ROOT, "knowledge")
sys.path.insert(0, HERE)

import domain_kb as D  # noqa: E402


def _doc(name):
    with open(os.path.join(KB, name), encoding="utf-8") as f:
        return json.load(f)


class CatalogFiles(unittest.TestCase):
    def test_four_json_load_and_not_empty(self):
        for name in ("recovery_catalog.json", "tools_catalog.json",
                     "world_rules.json", "entity_catalog.json"):
            doc = _doc(name)
            self.assertTrue(doc, name)
            self.assertIn("_meta", doc)
            self.assertTrue(doc["_meta"].get("gaps") is not None)
            blob = json.dumps(doc, ensure_ascii=False)
            for bad in ("TODO", "placeholder", "待填", "拍脑袋", "TBD"):
                self.assertNotIn(bad, blob, name)

    def test_no_fake_food_placeholder(self):
        foods = _doc("recovery_catalog.json")["foods"]
        self.assertGreater(len(foods), 100)
        self.assertNotIn("example_food", foods)
        self.assertNotIn("unknown_sanity_food", foods)


class StacksAndRecipes(unittest.TestCase):
    def test_stack_sizes(self):
        self.assertEqual(D.stack_size("log"), 20)
        self.assertEqual(D.stack_size("twigs"), 40)
        self.assertEqual(D.stack_size("flint"), 40)
        self.assertEqual(D.stack_size("cutgrass"), 40)
        self.assertEqual(D.stack_size("axe"), 0)
        self.assertEqual(D.stack_size("torch"), 0)

    def test_axe_and_torch_recipes(self):
        axe = D.get_tool_info("axe")
        torch = D.get_tool_info("torch")
        self.assertEqual(axe["recipe"], {"twigs": 1, "flint": 1})
        self.assertEqual(torch["recipe"], {"cutgrass": 2, "twigs": 2})
        self.assertEqual(axe["durabilityUses"], 100)
        self.assertFalse(axe["isBuilding"])
        self.assertFalse(torch["isBuilding"])
        self.assertIsNone(torch["durabilityUses"])


class FoodsAndSanity(unittest.TestCase):
    def test_key_foods_exist_and_sane(self):
        cap = D.get_food_info("green_cap_cooked")
        berries = D.get_food_info("berries_cooked")
        balls = D.get_food_info("meatballs")
        taffy = D.get_food_info("taffy")
        petals = D.get_food_info("petals")
        for f in (cap, berries, balls, taffy, petals):
            self.assertIsNotNone(f)
        self.assertEqual(cap["sanity"], 15.0)
        self.assertEqual(cap["health"], -1.0)
        self.assertEqual(berries["health"], 1.0)
        self.assertEqual(berries["hunger"], 12.5)
        self.assertEqual(balls["hunger"], 62.5)
        self.assertEqual(taffy["sanity"], 15.0)
        self.assertGreater(taffy["hunger"], 0)
        # 花瓣食物理智是 0，不能再当成回理智食物
        self.assertEqual(petals["sanity"], 0.0)
        self.assertEqual(petals["health"], 1.0)

    def test_hats_in_sanity_plan(self):
        rec = _doc("recovery_catalog.json")
        prefs = {e["prefab"] for e in rec["sanityEquips"]}
        self.assertIn("tophat", prefs)
        self.assertIn("flowerhat", prefs)
        ids = {o["id"] for o in rec["bestSanityOptions"]}
        self.assertIn("equip:tophat", ids)
        self.assertIn("equip:flowerhat", ids)


class RecoveryPlan(unittest.TestCase):
    def test_home_level_4_prefers_free_fill_and_not_only_petals(self):
        plan = D.get_recovery_plan("sanity", home_level=4, in_sandbox=True)
        self.assertTrue(plan)
        self.assertEqual(plan[0]["id"], "home_free_fill")
        ids = [p["id"] for p in plan]
        self.assertIn("equip:flowerhat", ids)
        self.assertIn("equip:tophat", ids)
        self.assertIn("eat:green_cap_cooked", ids)
        self.assertNotIn("eat:petals", ids)
        kinds = {p["kind"] for p in plan}
        self.assertGreaterEqual(len(kinds), 3)

    def test_home_level_6_drops_free_fill(self):
        plan = D.get_recovery_plan("sanity", home_level=6)
        ids = [p["id"] for p in plan]
        self.assertNotIn("home_free_fill", ids)
        self.assertTrue(ids)
        self.assertIn("equip:flowerhat", ids)

    def test_inventory_is_used(self):
        plan = D.get_recovery_plan(
            "sanity", home_level=4, inventory={"taffy": 2, "green_cap_cooked": 1})
        bag = [p for p in plan if p["kind"] == "inventory"]
        prefs = {p["prefab"] for p in bag}
        self.assertIn("taffy", prefs)
        self.assertIn("green_cap_cooked", prefs)
        self.assertLess(plan.index(bag[0]),
                        [p["id"] for p in plan].index("eat:icecream"))


class WoodAndTrees(unittest.TestCase):
    def test_wood_campaign_400_and_slot_save(self):
        est = D.estimate_wood_campaign(20, home_level=4)
        self.assertEqual(est["logsNeeded"], 400)
        self.assertEqual(est["logStackSize"], 20)
        self.assertIsNone(est["treesEstimate"])
        carry = est["carry"]
        self.assertGreater(carry["slotSave"], 0)
        self.assertLess(carry["stackedMaterials"]["slots"],
                        carry["finishedSpares"]["slots"])
        trips = est["trips"]
        self.assertGreaterEqual(trips["logsOnlyIfToolsEquipped"], 1)
        self.assertGreaterEqual(trips["logsPlusFinishedSpares"],
                                trips["logsOnlyIfToolsEquipped"])
        # 原料堆叠后的格数少于成品，趟数不应比成品方案更多
        self.assertLessEqual(trips["logsPlusStackedMaterials"],
                             trips["logsPlusFinishedSpares"])

    def test_choppable_tree(self):
        # 5 = CHOP 活树；11 = DIG，树桩/树苗都有，不能当砍伐。
        self.assertTrue(D.is_choppable_tree(
            {"prefab": "evergreen", "actions": [5, 248, 322]}))
        self.assertTrue(D.is_choppable_tree(
            {"prefab": "evergreen_new", "actions": [5, 248, 322]}))
        self.assertTrue(D.is_choppable_tree(
            {"prefab": "tree_marsh", "actions": [5, 248]}))
        self.assertFalse(D.is_choppable_tree(
            {"prefab": "evergreen_stump", "actions": [11]}))
        self.assertFalse(D.is_choppable_tree(
            {"prefab": "stump", "actions": [11]}))
        self.assertFalse(D.is_choppable_tree(
            {"prefab": "evergreen", "actions": [11]}))
        self.assertFalse(D.is_choppable_tree(
            {"prefab": "evergreen", "actions": [9]}))
        self.assertFalse(D.is_choppable_tree(
            {"prefab": "sapling", "actions": [8, 11, 344]}))
        self.assertFalse(D.is_choppable_tree(
            {"prefab": "marble_tree", "actions": [5]}))
        self.assertFalse(D.is_choppable_tree({"prefab": "flower", "actions": [9]}))
        text = D.summary_for_prompt()
        self.assertIn("含 5", text)
        self.assertNotIn("含 11", text)


class World(unittest.TestCase):
    def test_world_rule_and_hostile(self):
        home = D.get_world_rule("home")
        self.assertEqual(home["freeFillMaxLevel"], 5)
        self.assertTrue(home["sandboxTimePausesOnLeave"])
        self.assertTrue(D.is_hostile("hound"))
        self.assertTrue(D.is_hostile("crawlinghorror"))
        # shadow_skittish 是纯视觉暗影特效，不攻击玩家，不算敌怪。
        self.assertFalse(D.is_hostile("shadow_skittish"))
        self.assertFalse(D.is_hostile("pigman"))

    def test_seven_day_hound_wave(self):
        sandbox = D.get_world_rule("sandbox")
        self.assertTrue(sandbox["periodicHounds"])
        self.assertEqual(sandbox["hound_wave_period_days"], 7)
        note = sandbox["houndWaveNote"]
        self.assertIn("7 天", note)
        self.assertIn("猎犬", note)
        self.assertIn("撤离", note)
        # 规则来自真机任务单，和 periodicHounds 放在同一段经验规则里。
        self.assertEqual(sandbox["source"], "live_verified")

    def test_summary_fits(self):
        text = D.summary_for_prompt(home_level=4, max_chars=900)
        self.assertLessEqual(len(text), 900)
        self.assertIn("花环", text)
        self.assertIn("高礼帽", text)
        self.assertIn("15.0", text)


class TallbirdEnginePrefab(unittest.TestCase):
    """Run #11 实机抓到高脚鸟真名 ds_tallbird_basic：引擎前缀 ds_ 也要剥。"""

    def test_engine_prefab_strips_ds_prefix_and_suffix(self):
        self.assertEqual(D.engine_prefab("ds_tallbird_basic"), "tallbird")
        self.assertEqual(D.engine_prefab("DS_HOUND_BUILD"), "hound")
        # 只剥前缀不剥后缀、只剥后缀不剥前缀都会留下半截名字。
        self.assertEqual(D.engine_prefab("ds_merm_basic"), "merm")

    def test_tallbird_is_hostile_and_fast(self):
        unit = {"prefab": "ds_tallbird_basic", "cls": "UnitCreature",
                "actions": [6, 61, 125]}
        self.assertTrue(D.is_hostile_unit(unit))
        self.assertIn(D.engine_prefab(unit["prefab"]), D.FAST_HOSTILE_PREFABS)

    def test_tallbird_is_never_fightable(self):
        unit = {"prefab": "ds_tallbird_basic", "cls": "UnitCreature",
                "actions": [6, 61, 125]}
        self.assertFalse(D.is_fightable_hostile(unit))
        self.assertEqual(D.FIGHTABLE_HOSTILES, ("hound", "firehound", "icehound"))

    def test_tallbird_egg_is_not_a_monster(self):
        self.assertFalse(D.is_hostile_unit(
            {"prefab": "tallbird_egg", "cls": "UnitItem", "actions": [8, 22, 328]}))


class HarmlessShadowIsNotALivingHostile(unittest.TestCase):
    """Cycle 4 实机：怪物贴脸 shadow_skittish@7.06 误逃回家。

    shadow_skittish / shadowwatcher 是饥荒纯视觉暗影特效，不攻击玩家；
    即使带 UnitCreature + 攻击动作码也绝不判活体敌怪。
    真暗影怪 crawlinghorror / terrorbeak 仍必须严格判敌。
    """

    def test_harmless_shadow_prefabs_are_not_hostile(self):
        for name in ("shadow_skittish", "SHADOW_SKITTISH",
                     "shadow_skittish_build", "ds_shadow_skittish_build",
                     "shadowwatcher", "shadowwatcher_build"):
            self.assertFalse(D.is_hostile(name), name)
        # 真暗影怪一个都不能被连带豁免。
        for name in ("crawlinghorror", "crawlinghorror_build",
                     "ds_crawlinghorror_basic", "terrorbeak",
                     "terrorbeak_build"):
            self.assertTrue(D.is_hostile(name), name)

    def test_harmless_shadow_unit_is_not_a_living_hostile(self):
        shadow = {"prefab": "shadow_skittish", "cls": "UnitCreature",
                  "actions": [6], "dist": 7.06, "x": 7.06, "z": 0.0}
        self.assertFalse(D.is_hostile_unit(shadow))
        self.assertFalse(D.is_fightable_hostile(shadow))
        for prefab in ("crawlinghorror", "terrorbeak"):
            unit = {"prefab": prefab, "cls": "UnitCreature",
                    "actions": [6], "dist": 5.0, "x": 5.0, "z": 0.0}
            self.assertTrue(D.is_hostile_unit(unit), prefab)


class WalrusHouseIsNotALivingHostile(unittest.TestCase):
    """Phase 7a：秋季空海象巢 walrus_house 是静态巢屋，不是活体敌怪。

    实机 225 分钟日志里一小队活体海象没在，静止的空巢仍被 is_hostile 判成怪，
    触发一次「怪物贴脸 walrus_house@6.387」的假逃跑。活体 walrus 仍必须是怪。
    """

    def test_walrus_house_is_not_a_living_hostile(self):
        for name in ("walrus_house", "WALRUS_HOUSE", "walrus_house_build",
                     "ds_walrus_house_basic"):
            self.assertFalse(D.is_hostile(name), name)
        # 活体 walrus / little_walrus / icehound 一个都不能误伤。
        for name in ("walrus", "walrus_build", "walrus_basic", "ds_walrus_basic",
                     "icehound", "icehound_build"):
            self.assertTrue(D.is_hostile(name), name)
        # 原有的房子/巢穴判定不变：鱼人屋仍是巢穴，猪人屋/兔人屋不是活怪。
        self.assertTrue(D.is_hostile_nest("mermhouse"))
        for name in ("mermhouse", "pighouse", "rabbithouse", "home_house"):
            self.assertFalse(D.is_hostile(name), name)
        # 海象掉落物照旧不算怪。
        for name in ("walrus_tusk", "walrushat", "walrushard"):
            self.assertFalse(D.is_hostile(name), name)

    def test_walrus_house_camp_item_is_not_a_mobile_hostile(self):
        house = {"prefab": "walrus_house", "cls": "UnitCampItem",
                 "actions": [6], "dist": 6.4, "x": 6.4, "z": 0.0}
        # 带攻击码的 UnitCampItem 是巢穴口径，不是会咬人的活怪。
        self.assertFalse(D.is_hostile_unit(house))
        self.assertTrue(D.is_hostile_nest_unit(house))
        walrus = {"prefab": "walrus", "cls": "UnitCreature",
                  "actions": [6], "dist": 6.4, "x": 6.4, "z": 0.0}
        self.assertTrue(D.is_hostile_unit(walrus))


class CatcoomanWorkmanIsFriendly(unittest.TestCase):
    """实机第 8 轮：桦树林 catcooman_workman_build@6.06 被误判敌怪，触发 R0 逃回家。

    家园/桦树林猫工 catcooman 是友好 NPC。PASSIVE_CREATURES 里只有 catcoon 时，
    "catcooman_workman" 不以 "catcoon_" 开头，引擎兜底（UnitCreature + action 6）
    就把它当活怪。整族 catcooman 都要豁免，真怪一个都不能被连带放过。
    """

    def test_catcooman_names_are_not_hostile(self):
        for name in ("catcooman", "CATCOOMAN", "catcooman_workman",
                     "catcooman_workman_build", "ds_catcooman_workman_basic",
                     "catcoon", "catcoon_build"):
            self.assertFalse(D.is_hostile(name), name)
        # 真怪照旧：豁免只放开猫工，不许放大成「谁都不是怪」。
        for name in ("hound", "crawlinghorror", "terrorbeak", "tallbird",
                     "killerbee", "spider"):
            self.assertTrue(D.is_hostile(name), name)

    def test_catcooman_unit_is_not_a_living_hostile(self):
        unit = {"prefab": "catcooman_workman_build", "cls": "UnitCreature",
                "actions": [6], "dist": 6.06, "x": 6.06, "z": 0.0}
        self.assertFalse(D.is_hostile_unit(unit))
        self.assertFalse(D.is_fightable_hostile(unit))
        self.assertFalse(D.is_hostile_nest_unit(unit))
        self.assertIn("catcooman", D.PASSIVE_CREATURES)
        # 同样的 cls + 攻击动作码，真怪仍必须判敌。
        self.assertTrue(D.is_hostile_unit(
            {"prefab": "hound", "cls": "UnitCreature", "actions": [6],
             "dist": 6.0, "x": 6.0, "z": 0.0}))


class MiningAndScience(unittest.TestCase):
    """2026-12-10 实机标定：MINE=10，rock2 是金矿，researchlab 是科学机器。"""

    def test_mine_action_and_rock_keys(self):
        self.assertEqual(D.MINE_ACTION, 10)
        for prefab in ("rock1", "rock2", "rock_flintless", "rock_moon",
                       "rock_petrified_tree", "boulder"):
            self.assertIn(prefab, D.ROCK_PREFAB_KEYS, prefab)
            self.assertTrue(
                D.is_mineable_rock({"prefab": prefab, "actions": [10]}), prefab)
        # 引擎前缀/后缀先剥掉再判，ds_rock1_build 仍是普通矿石。
        self.assertTrue(D.is_mineable_rock(
            {"prefab": "ds_rock1_build", "actions": [10]}))
        # 表外带 rock_ 前缀的也算，漏了不至于空手。
        self.assertTrue(D.is_mineable_rock(
            {"prefab": "rock_new_variant", "actions": [10]}))

    def test_mine_action_is_required(self):
        self.assertFalse(D.is_mineable_rock({"prefab": "rock1", "actions": [5]}))
        self.assertFalse(D.is_mineable_rock({"prefab": "rock2"}))
        self.assertFalse(D.is_mineable_rock({"prefab": "rock2", "actions": []}))
        self.assertFalse(D.is_mineable_rock({"prefab": "rock2", "actions": ["x"]}))
        self.assertFalse(D.is_mineable_rock(None))
        self.assertEqual(D.CHOP_ACTION, 5)
        self.assertEqual(D.DIG_ACTION, 11)
        self.assertEqual(D.MINE_ACTION, 10)

    def test_non_rocks_are_not_mined(self):
        # 地上的燧石散落物、大理石、树桩、墙、树都不能当矿挖。
        for prefab in ("flint", "marble", "evergreen_stump", "wall_wood",
                       "marble_tree", "evergreen", "sapling"):
            self.assertFalse(
                D.is_mineable_rock({"prefab": prefab, "actions": [10]}), prefab)
        # rock_flintless 名字里带 flint，但它是已知普通矿，不能被误排除。
        self.assertTrue(D.is_mineable_rock(
            {"prefab": "rock_flintless", "actions": [10]}))

    def test_gold_rock(self):
        # rock2 就是饥荒金矿石（实机详情金块1+木头4+石头4）。
        self.assertIn("rock2", D.GOLD_ROCK_KEYS)
        self.assertTrue(D.is_gold_rock({"prefab": "rock2", "actions": [10]}))
        self.assertTrue(D.is_gold_rock(
            {"prefab": "ds_rock2_build", "actions": [10]}))
        self.assertTrue(D.is_gold_rock({"prefab": "rock_gold", "actions": [10]}))
        # 普通石矿不是金矿。
        self.assertFalse(D.is_gold_rock({"prefab": "rock1", "actions": [10]}))
        self.assertFalse(D.is_gold_rock(
            {"prefab": "rock_flintless", "actions": [10]}))
        self.assertFalse(D.is_gold_rock({"prefab": "rock_moon", "actions": [10]}))
        # 不带 MINE 动作的 rock2 不是可挖金矿。
        self.assertFalse(D.is_gold_rock({"prefab": "rock2", "actions": [5]}))

    def test_science_machine(self):
        self.assertEqual(D.SCIENCE_MACHINE_PREFABS, ("researchlab", "researchlab2"))
        self.assertTrue(D.is_science_machine({"prefab": "researchlab"}))
        self.assertTrue(D.is_science_machine({"prefab": "researchlab2"}))
        self.assertTrue(D.is_science_machine({"prefab": "ds_researchlab_build"}))
        self.assertFalse(D.is_science_machine({"prefab": "sciencemachine"}))
        self.assertFalse(D.is_science_machine({"prefab": "rock2"}))
        self.assertFalse(D.is_science_machine({"prefab": "researchlab_blueprint"}))
        self.assertFalse(D.is_science_machine(None))
        # 放置预览幽灵不是建成的建筑：实机截获的 researchlab 预览 cls=UnitVirtualHome，
        # 真落地后才是 cls=UnitHome。预览幽灵绝不能算 has_science_machine。
        self.assertFalse(D.is_science_machine({
            "id": 110000002, "cls": "UnitVirtualHome",
            "prefab": "researchlab", "actions": [],
        }))
        self.assertFalse(D.is_science_machine({
            "cls": "unitvirtualhome", "prefab": "researchlab2",
        }))
        self.assertTrue(D.is_science_machine({
            "id": 546, "cls": "UnitHome", "prefab": "researchlab", "actions": [54],
        }))
        # 不带 cls 字段的旧单测 dict 照常放行。
        self.assertTrue(D.is_science_machine({"prefab": "researchlab"}))


if __name__ == "__main__":
    unittest.main()
