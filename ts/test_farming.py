#!/usr/bin/env python3
"""家园种田、移植自给和仓库双向冷链的离线单测。不点屏幕、不调 adb。"""
import json
import os
import tempfile
import unittest

import farming
import gamestate_fast as GS
import hippocampus
import hud_model
import muscle_memory
import perception
import run_brain
import skill_base as SB
import skill_pack as SP


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _unit(prefab, actions=None, **extra):
    row = {"prefab": prefab, "actions": list(actions or [])}
    row.update(extra)
    return row


class CropTableTests(unittest.TestCase):
    def test_fourteen_crops_and_core_formulas(self):
        self.assertEqual(len(farming.CROP_SPECS), 14)
        dragon = farming.CROP_SPECS["dragonfruit"]
        tomato = farming.CROP_SPECS["tomato"]
        potato = farming.CROP_SPECS["potato"]
        self.assertEqual(dragon["nutrients"], (4, 4, -8))
        self.assertEqual(dragon["seasons"], ("spring", "summer"))
        self.assertEqual(dragon["seed_prefab"], "dragonfruit_seeds")
        self.assertEqual(dragon["plant_prefab"], "farm_plant_dragonfruit")
        self.assertEqual(tomato["nutrients"], (-2, -2, 4))
        self.assertEqual(tomato["seasons"], ("spring", "summer", "autumn"))
        self.assertEqual(tomato["seed_prefab"], "tomato_seeds")
        self.assertEqual(potato["nutrients"], (2, 2, -4))
        self.assertIn("autumn", potato["seasons"])
        self.assertIn("winter", potato["seasons"])
        for name, spec in farming.CROP_SPECS.items():
            self.assertEqual(len(spec["nutrients"]), 3, name)
            self.assertTrue(spec["seed_prefab"].endswith("_seeds"), name)
            self.assertTrue(spec["plant_prefab"].startswith("farm_plant_"), name)
            self.assertTrue(spec["cn_name"], name)

    def test_action_ids_match_client_table(self):
        self.assertEqual(farming.ACTION_PICK, 8)
        self.assertEqual(farming.ACTION_PICKUP, 9)
        self.assertEqual(farming.ACTION_DIG, 11)
        self.assertEqual(farming.ACTION_HARVEST, 31)
        self.assertEqual(farming.ACTION_FERTILIZE, 50)
        self.assertEqual(farming.ACTION_HAMMER, 54)
        self.assertEqual(farming.ACTION_TEND_PLANT, 273)
        self.assertEqual(farming.ACTION_PLANT_SOIL, 223)
        self.assertEqual(farming.ACTION_PLANT_SOILS, 329)

    def test_perpetual_ratio_and_family_floor(self):
        seeds = {"tomato_seeds": 40, "dragonfruit_seeds": 20}
        one = farming.plan_plot_layout(seeds, season="summer", slots=9, num_plots=1)
        self.assertEqual(one["counts"], {"tomato": 6, "dragonfruit": 3})
        self.assertEqual(one["net_nutrients"], (0, 0, 0))
        self.assertTrue(one["perpetual"])
        self.assertEqual(one["slots_plan"].count("tomato"), 6)
        self.assertEqual(one["slots_plan"].count("dragonfruit"), 3)
        self.assertGreaterEqual(one["family_counts"]["tomato"], farming.FAMILY_MIN)
        self.assertLess(one["family_counts"]["dragonfruit"], farming.FAMILY_MIN)
        self.assertFalse(one["family_ok"])

        two = farming.plan_plot_layout(seeds, season="autumn", slots=9, num_plots=2)
        self.assertEqual(two["counts"], {"tomato": 12, "dragonfruit": 6})
        self.assertEqual(two["net_nutrients"], (0, 0, 0))
        self.assertTrue(two["family_ok"])
        self.assertGreaterEqual(two["family_counts"]["tomato"], 4)
        self.assertGreaterEqual(two["family_counts"]["dragonfruit"], 4)
        self.assertEqual(len(two["slots_plan"]), 18)

    def test_short_seeds_fall_back_and_report_real_nutrients(self):
        got = farming.plan_plot_layout(
            {"tomato": 2, "dragonfruit": 1, "potato_seeds": 10},
            season="autumn", slots=9, num_plots=1,
        )
        self.assertEqual(got["counts"]["tomato"], 2)
        self.assertEqual(got["counts"]["dragonfruit"], 1)
        self.assertEqual(got["counts"]["potato"], 6)
        self.assertFalse(got["perpetual"])
        self.assertEqual(got["net_nutrients"], farming.net_nutrients(got["counts"]))
        self.assertNotEqual(got["net_nutrients"], (0, 0, 0))


class FertilizerAndWarehouseGuardTests(unittest.TestCase):
    def test_bucket_beats_poop_on_manure_axis(self):
        got = farming.recommend_fertilizers(
            (100, 100, 0),
            {"fertilizer": 1, "poop": 40, "guano": 3},
            expected_delta=(0, 0, 0),
            min_level=24,
        )
        self.assertEqual(got["missing_axes"], [2])
        self.assertTrue(got["picks"])
        self.assertEqual(got["picks"][0]["prefab"], "fertilizer")
        self.assertNotIn("poop", [row["prefab"] for row in got["picks"]])
        self.assertGreaterEqual(got["projected"][2], 24)

        only_poop = farming.recommend_fertilizers(
            (100, 100, 0), {"poop": 10}, min_level=24,
        )
        self.assertEqual(only_poop["picks"][0]["prefab"], "poop")
        self.assertEqual(farming.FERTILIZER_SPECS[2][0][0], "fertilizer")
        self.assertEqual(farming.FERTILIZER_SPECS[2][0][1], 16)

    def test_ferment_starters_never_enter_eternal_warehouse(self):
        for pref in (
            "soil_amender", "soil_amender_fresh",
            "soil_amender_stale", "soil_amender_fermented",
        ):
            self.assertIn(pref, farming.NO_WAREHOUSE_FERMENT_PREFABS)
            self.assertTrue(farming.warehouse_rejects(pref))
        self.assertNotIn("soil_amender_spoiled", farming.NO_WAREHOUSE_FERMENT_PREFABS)
        self.assertFalse(farming.warehouse_rejects("soil_amender_spoiled"))
        self.assertFalse(farming.warehouse_rejects("seeds"))
        self.assertTrue(farming.is_farm_protected("tomato_seeds"))
        self.assertTrue(farming.is_farm_protected("dug_berrybush_juicy"))
        self.assertTrue(farming.is_farm_protected("soil_amender_fresh"))
        self.assertIn("farm_hoe", farming.FARM_PROTECTED_PREFABS)
        self.assertIn("plantregistryhat", farming.FARM_PROTECTED_PREFABS)

    def test_warehouse_execute_drops_ferment_starters_before_tap(self):
        taps = []
        skill = SP.WarehouseSkill(tap_fn=lambda *args: taps.append(args))
        coords = {
            "warehouse_open": {"xf": 0.45, "yf": 0.8, "verified": True},
            "warehouse_deposit_log": {"xf": 0.77, "yf": 0.2, "verified": True},
        }
        got = skill.run(
            snap={"inventory": {"soil_amender": 1, "log": 0}, "inventory_items": []},
            coords=coords,
            targets=["soil_amender"],
        )
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertEqual(taps, [])

    def test_free_bag_default_still_stores_seeds(self):
        stored = []

        class _Dep(object):
            def execute(self, snap=None, **kwargs):
                stored.extend(kwargs.get("targets") or [])
                return SB.SkillResult(True, "OK", reason="存了")

        snap = {
            "inventory": {"seeds": 2, "pinecone": 1, "log": 0},
            "bag_free_slots": 1,
        }
        got = SP.FreeBagSkill(_Dep()).execute(snap=snap, need_slots=4)
        self.assertTrue(got.ok)
        self.assertIn("seeds", stored)
        self.assertIn("pinecone", stored)

    def test_home_farm_protects_seeds_and_tools(self):
        stored = []

        class _Dep(object):
            def execute(self, snap=None, **kwargs):
                stored.extend(kwargs.get("targets") or [])
                self.kwargs = kwargs
                return SB.SkillResult(True, "OK", reason="存了")

        dep = _Dep()
        snap = {
            "inventory": {
                "seeds": 2, "tomato_seeds": 4, "pinecone": 1,
                "poop": 3, "farm_hoe": 1, "log": 0,
            },
            "bag_free_slots": 1,
        }
        SP.FreeBagSkill(dep).execute(
            snap=snap, need_slots=4, goal_mode="home_farm",
        )
        self.assertIn("pinecone", stored)
        self.assertNotIn("seeds", stored)
        self.assertNotIn("tomato_seeds", stored)
        self.assertNotIn("poop", stored)
        self.assertNotIn("farm_hoe", stored)
        self.assertTrue(dep.kwargs.get("protect_farming"))


class TendAndPlannerTests(unittest.TestCase):
    def _home(self):
        return {
            "scene_kind": "home",
            "season": "summer",
            "inventory": {
                "fertilizer": 1, "poop": 8, "wateringcan": 1,
                "soil_amender_spoiled": 1,
                "tomato_seeds": 6, "dug_sapling": 1, "tomato": 2,
                "shovel": 1, "hammer": 1,
            },
            "nearby": [
                _unit("weed_tillweed", [], dist=3),
                _unit("farm_plant_tomato", [273], dist=2, unit_id=1),
                _unit("farm_plant_dragonfruit", [54], dist=2.5, unit_id=2),
                _unit("farm_plant_potato", [31], dist=3, unit_id=3),
                _unit("farm_soil", [], dist=4, unit_id=4, nutrients=(0, 100, 100)),
                _unit("farm_soil", [], dist=4.2, unit_id=5, moisture=0,
                      nutrients=(100, 100, 100)),
                _unit("grass", [50], dist=5, unit_id=6),
                _unit("berrybush", [8], dist=5.5, unit_id=7),
                _unit("farm_soil", [223], dist=6, unit_id=8, nutrients=(100, 100, 100)),
                _unit("sapling", [50], dist=7, unit_id=9),
            ],
        }

    def test_predicates_and_home_priority(self):
        talk = _unit("farm_plant_tomato", [273])
        self.assertTrue(farming.needs_tend_talk(talk))
        self.assertFalse(farming.needs_tend_talk(_unit("farm_plant_tomato", [8])))
        self.assertTrue(farming.is_weed_or_debris(_unit("weed_tillweed")))
        self.assertTrue(farming.is_weed_or_debris(_unit("farm_soil_debris")))
        self.assertTrue(farming.is_giant_crop(_unit("farm_plant_tomato", [54])))
        self.assertTrue(farming.is_mature_crop(_unit("farm_plant_tomato", [8])))
        self.assertFalse(farming.is_mature_crop(_unit("farm_plant_tomato", [54, 8])))
        self.assertTrue(farming.is_transplant_source(_unit("sapling", [11])))
        self.assertTrue(farming.is_barren_transplant(_unit("grass", [50])))
        self.assertFalse(farming.is_barren_transplant(_unit("sapling", [50])))
        self.assertTrue(farming.is_harvestable_transplant(_unit("berrybush", [8])))
        self.assertTrue(farming.is_beefalo(_unit("beefalo_build")))
        self.assertTrue(farming.is_poop_loot(_unit("poop", [9])))
        self.assertFalse(farming.is_poop_loot(_unit("poop", [])))

        self.assertEqual(farming.evaluate_home_farm({"scene_kind": "sandbox"}), [])
        ops = [row["op"] for row in farming.evaluate_home_farm(self._home())]
        self.assertEqual(ops, [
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
        ])
        fert = next(row for row in farming.evaluate_home_farm(self._home())
                    if row["op"] == "fertilize_soil")
        self.assertEqual(fert["tool"], "soil_amender_spoiled")
        barren = next(row for row in farming.evaluate_home_farm(self._home())
                      if row["op"] == "fertilize_barren_transplants")
        self.assertEqual(barren["prefab"], "grass")
        self.assertEqual(barren["tool"], "fertilizer")

    def test_sandbox_forage_poop_near_herd_and_safety_gates(self):
        near = _unit("poop", [9], x=10, z=1, dist=2, unit_id=1)
        far = _unit("poop", [9], x=80, z=80, dist=40, unit_id=2)
        sap = _unit("sapling", [11], dist=3, unit_id=3)
        herd = _unit("beefalo_build", [], x=10, z=0, dist=4, unit_id=9)
        base = {
            "scene_kind": "sandbox",
            "inventory": {"shovel": 1},
            "bag_free_slots": 4,
            "hostiles": [],
            "position": [0, 0, 0],
            "nearby": [far, sap, near, herd, _unit("grass", [11], dist=5)],
        }
        ops = farming.evaluate_sandbox_farm_forage(base, quota={"poop": 2, "dug_sapling": 1, "dug_grass": 1})
        self.assertEqual(ops[0]["op"], "collect_poop")
        self.assertTrue(ops[0]["near_beefalo"])
        self.assertEqual(ops[0]["unit_id"], "1")
        self.assertEqual(ops[1]["op"], "collect_poop")
        self.assertFalse(ops[1]["near_beefalo"])
        self.assertIn("uproot_transplant", [row["op"] for row in ops])
        self.assertLess(
            [row["op"] for row in ops].index("collect_poop"),
            [row["op"] for row in ops].index("uproot_transplant"),
        )

        unsafe = dict(base, hostiles=[_unit("hound", [], dist=1.5)])
        self.assertEqual(farming.evaluate_sandbox_farm_forage(unsafe), [])
        spider = dict(base, hostiles=[], nearby=list(base["nearby"]) + [
            _unit("spider", [], dist=2),
        ])
        self.assertEqual(farming.evaluate_sandbox_farm_forage(spider), [])
        self.assertEqual(farming.evaluate_sandbox_farm_forage(dict(base, inventory={})), [])
        self.assertEqual(farming.evaluate_sandbox_farm_forage(dict(base, bag_free_slots=1)), [])
        self.assertEqual(farming.evaluate_sandbox_farm_forage(dict(base, scene_kind="home")), [])


class SkillExecutionTests(unittest.TestCase):
    def test_tend_talk_clears_273_and_rejects_sticky_talk(self):
        plants = [
            _unit("farm_plant_tomato", [273], unit_id=1),
            _unit("farm_plant_dragonfruit", [273], unit_id=2),
        ]
        calls = []

        def act(action_id, unit, snap=None, tool=None):
            calls.append(action_id)
            if action_id == 273 and isinstance(unit, dict):
                unit["actions"] = [a for a in unit.get("actions") or [] if int(a) != 273]
            return {"ok": True}

        snap = {"scene_kind": "home", "nearby": plants, "inventory": {}}
        skill = farming.HomeFarmMaintainSkill(action_fn=act)
        got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got.reason)
        self.assertEqual(calls, [273, 273])
        self.assertNotIn(273, plants[0]["actions"])
        self.assertNotIn(273, plants[1]["actions"])
        self.assertEqual(got.delta["tended"], 2)

        sticky = _unit("farm_plant_tomato", [273], unit_id=3)

        def noop(action_id, unit, snap=None, tool=None):
            return {"ok": True}

        bad = farming.HomeFarmMaintainSkill(action_fn=noop).execute(
            snap={"scene_kind": "home", "nearby": [sticky], "inventory": {}},
        )
        self.assertFalse(bad.ok)
        self.assertIn("273", bad.reason)
        self.assertIn(273, sticky["actions"])

    def test_maintain_deposits_fruit_not_seeds(self):
        seen = {}

        class _House(object):
            def execute(self, snap=None, **kwargs):
                seen.update(kwargs)
                return SB.SkillResult(True, "OK", delta={"deposited": 2})

        snap = {
            "scene_kind": "home",
            "inventory": {"tomato": 2, "tomato_seeds": 4, "soil_amender": 1},
            "nearby": [],
        }
        got = farming.HomeFarmMaintainSkill(warehouse_skill=_House()).execute(snap=snap)
        self.assertTrue(got.ok, got.reason)
        self.assertIn("tomato", seen.get("targets") or [])
        self.assertNotIn("tomato_seeds", seen.get("targets") or [])
        self.assertNotIn("soil_amender", seen.get("targets") or [])
        self.assertEqual(seen.get("goal_mode"), "home_farm")

    def test_transplant_bucket_first_and_twigs_skip_fertilizer(self):
        calls = []

        def act(action_id, unit, snap=None, tool=None):
            calls.append((action_id, tool, farming._prefab(unit)))
            return {"ok": True}

        snap = {
            "scene_kind": "home",
            "inventory": {"dug_grass": 1, "dug_sapling": 1, "fertilizer": 1, "poop": 9},
            "nearby": [
                _unit("grass", [50], unit_id=1),
                _unit("sapling", [50], unit_id=2),
            ],
        }
        got = farming.HomeTransplantSkill(action_fn=act).execute(snap=snap)
        self.assertTrue(got.ok, got.reason)
        self.assertEqual(got.delta["fertilizer"], "fertilizer")
        self.assertEqual(got.delta["fertilized"], 1)
        planted = [row for row in calls if row[0] == farming.ACTION_DEPLOY_PLANT]
        self.assertEqual(len(planted), 2)
        ferts = [row for row in calls if row[0] == farming.ACTION_FERTILIZE]
        self.assertEqual(len(ferts), 1)
        self.assertEqual(ferts[0][1], "fertilizer")
        self.assertEqual(ferts[0][2], "grass")

    def test_sandbox_forage_skill_and_reflex_between_steps(self):
        calls = []

        def act(action_id, unit, snap=None, tool=None):
            calls.append(action_id)
            return {"ok": True}

        snap = {
            "scene_kind": "sandbox",
            "inventory": {"shovel": 1},
            "bag_free_slots": 4,
            "hostiles": [],
            "position": [0, 0, 0],
            "nearby": [
                _unit("poop", [9], x=1, z=1, dist=1, unit_id=1),
                _unit("beefalo_build", [], x=1, z=0, dist=2),
                _unit("sapling", [11], dist=3, unit_id=3),
            ],
        }
        got = farming.SandboxFarmForageSkill(action_fn=act).execute(
            snap=snap, quota={"poop": 1, "dug_sapling": 1, "dug_grass": 0, "dug_berrybush": 0},
        )
        self.assertTrue(got.ok, got.reason)
        self.assertEqual(calls[0], farming.ACTION_PICKUP)
        self.assertIn(farming.ACTION_DIG, calls)

        seen = {"n": 0}

        def reflex(current=None):
            seen["n"] += 1
            if seen["n"] >= 2:
                return {"action": "escape_home"}
            return None

        plants = [
            _unit("farm_plant_tomato", [273], unit_id=1),
            _unit("farm_plant_potato", [273], unit_id=2),
        ]
        stopped = farming.HomeFarmMaintainSkill(action_fn=act, reflex_fn=reflex).execute(
            snap={"scene_kind": "home", "nearby": plants, "inventory": {}},
        )
        self.assertFalse(stopped.ok)
        self.assertEqual(stopped.code, "REFLEX")


class WarehouseColdChainTests(unittest.TestCase):
    def test_split_bag_items_keeps_old_fields_and_adds_slots(self):
        rows = [
            {"obj": 1, "bag_key": 1, "bag_type": 1, "prefab": "log", "num": 4, "slot": 0},
            {"obj": 10, "bag_key": 10, "bag_type": 10, "prefab": "twigs", "num": 20,
             "slot": 3, "left": 0},
            {"obj": 11, "bag_key": 11, "bag_type": 11, "prefab": "berries", "num": 8,
             "slot": 1, "left": 12},
            {"obj": 12, "bag_key": 11, "bag_type": 11, "prefab": "meat", "num": 0, "slot": 2},
        ]
        got = GS.split_bag_items(rows, saw_warehouse=True)
        self.assertEqual(got["count"].get("log"), 4)
        self.assertEqual(got["warehouse"].get("twigs"), 20)
        self.assertEqual(got["warehouse"].get("berries"), 8)
        self.assertEqual(got["warehouse_used"], 1)
        prefs = [(row["bag_key"], row["slot"], row["prefab"], row["num"], row["left"])
                 for row in got["warehouse_items"]]
        self.assertIn((10, 3, "twigs", 20, 0), prefs)
        self.assertIn((11, 1, "berries", 8, 12), prefs)
        self.assertNotIn("meat", [row["prefab"] for row in got["warehouse_items"]])
        self.assertEqual(got["warehouse_food_used"], 1)
        self.assertIsNone(got["warehouse_food_capacity"])
        known = GS.split_bag_items(rows, saw_warehouse=True, food_unlock_size=35)
        self.assertEqual(known["warehouse_food_capacity"], 35)
        unread = GS.split_bag_items(rows, saw_warehouse=False)
        self.assertIsNone(unread["warehouse"])
        self.assertIsNone(unread["warehouse_items"])
        self.assertIsNone(unread["warehouse_food_used"])
        self.assertIsNone(unread["warehouse_food_capacity"])

    def test_perception_passes_warehouse_grid_fields_through(self):
        items = [
            {"slot": 0, "bag_key": 10, "bag_type": 10, "prefab": "log", "num": 20, "left": 0},
            {"slot": 1, "bag_key": 11, "bag_type": 11, "prefab": "berries", "num": 5, "left": 3},
        ]

        class _Gs(object):
            def read_states(self, **kwargs):
                return {
                    "scene_kind": "home", "in_world": True,
                    "health": 150, "hunger": 160, "sanity": 150,
                    "position": [0.0, 0.0, 0.0],
                    "inventory": {"log": 1}, "inventory_items": [],
                    "nearby": [],
                    "warehouse_items": items,
                    "warehouse_food_used": 1,
                    "warehouse_food_capacity": 35,
                }

        perc = perception.Perception(gs_mod=_Gs())
        inv = perc.read_inventory()
        full = perc.read_full(force=True)
        for snap in (inv, full):
            self.assertEqual(snap.get("warehouse_items"), items)
            self.assertEqual(snap.get("warehouse_food_used"), 1)
            self.assertEqual(snap.get("warehouse_food_capacity"), 35)

    def test_withdraw_switches_props_and_food_tabs(self):
        taps = []
        state = {"log": 0, "berries": 1}

        def tap(x, y=None):
            taps.append((x, y) if y is not None else x)

        def read_full():
            return {"inventory": dict(state)}

        skill = SP.WarehouseSkill(tap_fn=tap, read_full_fn=read_full, settle_s=0)
        coords = {
            "warehouse_open": {"xf": 0.458333, "yf": 0.796296, "verified": True},
            "warehouse_tab_props": {"xf": 0.172917, "yf": 0.069444, "verified": True},
            "warehouse_tab_food": {"xf": 0.285417, "yf": 0.069444, "verified": True},
            "warehouse_close_left": {"xf": 0.389167, "yf": 0.068519, "verified": True},
            "panel_close": {"xf": 0.9187, "yf": 0.0509, "verified": True},
        }
        snap = {
            "inventory": {"log": 0, "berries": 1},
            "warehouse_items": [
                {"slot": 0, "bag_key": 10, "bag_type": 10, "prefab": "log", "num": 20, "left": 0},
                {"slot": 1, "bag_key": 11, "bag_type": 11, "prefab": "berries", "num": 5, "left": 3},
            ],
        }

        def tap_and_gain(x, y=None):
            taps.append((int(x), int(y) if y is not None else None))
            if (int(x), int(y)) == (360, 225):
                state["log"] += 20
            if (int(x), int(y)) == (490, 225):
                state["berries"] += 5

        skill.tap_fn = tap_and_gain
        got = skill.withdraw(["log", "berries"], snap=snap, coords=coords)
        self.assertTrue(got.ok, got.reason)
        self.assertEqual(got.delta["withdrawn"].get("log"), 20)
        self.assertEqual(got.delta["withdrawn"].get("berries"), 5)
        self.assertIn((415, 75), taps)
        self.assertIn((685, 75), taps)
        self.assertLess(taps.index((415, 75)), taps.index((360, 225)))
        self.assertLess(taps.index((685, 75)), taps.index((490, 225)))

        blind = skill.withdraw(["log"], snap=snap, coords={
            "warehouse_open": {"xf": 0.4, "yf": 0.8, "verified": True},
            "warehouse_tab_props": {"xf": 0.17, "yf": 0.07, "verified": False},
        })
        self.assertEqual(blind.code, "UNVERIFIED_COORDS")

    def test_coords_json_tabs_round_to_measured_pixels(self):
        with open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8") as handle:
            table = json.load(handle)
        props = table["warehouse_tab_props"]
        food = table["warehouse_tab_food"]
        self.assertIs(props["verified"], True)
        self.assertIs(food["verified"], True)
        self.assertEqual(
            (int(round(props["xf"] * 2400)), int(round(props["yf"] * 1080))),
            (415, 75),
        )
        self.assertEqual(
            (int(round(food["xf"] * 2400)), int(round(food["yf"] * 1080))),
            (685, 75),
        )


class NervousMountTests(unittest.TestCase):
    def test_registry_and_macro_names(self):
        reg = SP.build_registry()
        for name in ("home_farm_maintain", "home_transplant", "sandbox_farm_forage"):
            self.assertIsNotNone(reg.get(name), name)
            self.assertIn(name, muscle_memory.MACRO_NAMES)
            self.assertIn(name, __import__("cortex").MACRO_NAMES)
        self.assertIs(SP.HomeFarmMaintainSkill, farming.HomeFarmMaintainSkill)
        text = __import__("cortex").SYSTEM_PROMPT
        self.assertIn("home_farm_maintain", text)
        self.assertIn("sandbox_farm_forage", text)
        self.assertIn("home_farm", text)

    def test_cerebellum_macro_checks_reflex_and_records_stats(self):
        plants = [_unit("farm_plant_tomato", [273], unit_id=7)]
        calls = []

        def act(action_id, unit, snap=None, tool=None):
            calls.append(action_id)
            if isinstance(unit, dict):
                unit["actions"] = [a for a in unit.get("actions") or [] if int(a) != 273]
            return {"ok": True}

        snap = {"scene_kind": "home", "nearby": plants, "inventory": {}, "hp": 150}
        skill = farming.HomeFarmMaintainSkill(action_fn=act)

        class _Sens(object):
            def observe(self, force=False):
                return snap

        class _Reg(object):
            def get(self, name):
                return skill if name == "home_farm_maintain" else None

        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("home_farm", 0, mode="home_farm")
        cb = muscle_memory.Cerebellum(_Sens(), None, hip, _Reg(), now_fn=lambda: 10)
        got = cb.run_macro("home_farm_maintain", {})
        self.assertTrue(got.ok, got.summary)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(calls, [273])
        self.assertEqual(hip.farm_state["stats"]["tended"], 1)
        self.assertEqual(hip.goal["mode"], "home_farm")
        self.assertFalse(hip.goal_done())

        class _Shield(object):
            def evaluate(self, obs):
                return type("Act", (), {"action": "escape_home", "rule_id": "R0", "params": {}})()

        cb_hot = muscle_memory.Cerebellum(_Sens(), _Shield(), hip, _Reg(), now_fn=lambda: 11)
        stopped = cb_hot.home_farm_maintain()
        self.assertFalse(stopped.ok)
        self.assertEqual(stopped.stop_reason, "REFLEX")

    def test_cortex_fallback_only_for_home_farm(self):
        import cortex
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("home_farm", 0, mode="home_farm")
        home = {
            "scene_kind": "home",
            "hp": 150, "sanity": 150, "hunger": 150,
            "nearby": [_unit("farm_plant_tomato", [273], unit_id=1)],
            "inventory": {},
        }
        plan = cortex.fallback_plan(home, hip)
        self.assertEqual(plan["plan"][0]["tool"], "home_farm_maintain")
        sandbox = {
            "scene_kind": "sandbox",
            "inventory": {"shovel": 1, "axe": 1, "torch": 2, "cutgrass": 40, "twigs": 40, "flint": 10},
            "bag_free_slots": 5,
            "hostiles": [],
            "hp": 150, "sanity": 150, "hunger": 150,
            "choppable_trees": [{"prefab": "evergreen"}],
            "nearby": [_unit("poop", [9], dist=2, unit_id=1), _unit("beefalo_build", [], dist=3)],
        }
        forage = cortex.fallback_plan(sandbox, hip)
        self.assertEqual(forage["plan"][0]["tool"], "sandbox_farm_forage")

        wood = hippocampus.Hippocampus(path=False)
        wood.set_goal("wood_2_stacks", 40, batch_logs=40)
        chopped = cortex.fallback_plan(sandbox, wood)
        self.assertEqual(chopped["plan"][0]["tool"], "harvest_forest")
        self.assertNotIn("home_farm_maintain", [step["tool"] for step in chopped["plan"]])

    def test_hippocampus_old_memory_and_farm_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "memory_v2.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({
                    "goal": {
                        "name": "wood_2_stacks", "target_logs": 40, "batch_logs": 40,
                        "deposited_logs": 6, "mode": "logs",
                    },
                    "visited_cells": [[1, 2]],
                    "forests": [{"x": 3, "z": 4, "trees": 2, "ts": 1}],
                }, handle)
            old = hippocampus.Hippocampus(path=path)
            self.assertEqual(old.goal["deposited_logs"], 6)
            self.assertEqual(old.goal["mode"], "logs")
            self.assertEqual(old.farm_state["priority_crops"], ["dragonfruit", "tomato"])
            self.assertEqual(old.farm_state["stats"]["tended"], 0)
            self.assertEqual(old.visited_cells, [[1, 2]])

            old.note_farm_anchor("plot", [8, 0, 9])
            old.note_farm_anchor("beefalo", [20, 0, 21])
            old.note_farm_delta({"tended": 3, "harvested": 2, "poop_collected": 4})
            again = hippocampus.Hippocampus(path=path)
            self.assertEqual(again.goal["deposited_logs"], 6)
            self.assertEqual(again.farm_state["stats"]["tended"], 3)
            self.assertEqual(again.farm_state["stats"]["harvested"], 2)
            self.assertEqual(again.farm_state["plot_anchors"][0]["x"], 8)
            self.assertEqual(again.farm_state["beefalo_anchors"][0]["z"], 21)
            self.assertEqual(again.farm_state["priority_crops"], ["dragonfruit", "tomato"])

    def test_goal_meta_and_hud_labels(self):
        self.assertEqual(run_brain.resolve_goal("home_farm"), ("home_farm", 0, 0))
        self.assertEqual(run_brain.resolve_goal_meta("home_farm"), ("home_farm", False))
        self.assertEqual(hud_model._GOAL_TITLES["home_farm"], "家园种田")
        self.assertEqual(hud_model._TOOL_CN["home_farm_maintain"], "家园种田")
        self.assertEqual(hud_model._TOOL_CN["home_transplant"], "家园移栽")
        self.assertEqual(hud_model._TOOL_CN["sandbox_farm_forage"], "沙盒顺路")
        self.assertEqual(hud_model._EVENT_BADGE["home_farm_maintain"], "种田")
        self.assertEqual(hud_model._EVENT_BADGE["home_transplant"], "移栽")
        self.assertEqual(hud_model._EVENT_BADGE["sandbox_farm_forage"], "顺路")
        row = hud_model._event_row({
            "ts": 1, "kind": "macro", "tool": "home_farm_maintain",
            "ok": True, "stop_reason": "DONE", "summary": "巡检完成",
        })
        self.assertEqual(row["badge"], "种田")


if __name__ == "__main__":
    unittest.main()
