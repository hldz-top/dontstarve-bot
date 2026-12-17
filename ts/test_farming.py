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


class LiveMemoryFarmTests(unittest.TestCase):
    """实机内存特征：火龙果 _build、空 prefab 土坑、2×2 四块田、一排一排交替。"""

    def test_dragonfruit_build_is_dragonfruit(self):
        unit = _unit("farm_plant_dragonfruit_build", [273], x=1, z=2)
        self.assertTrue(farming.is_farm_plant(unit))
        self.assertTrue(farming.needs_tend_talk(unit))
        self.assertEqual(farming.crop_name_of(unit), "dragonfruit")
        self.assertEqual(farming.crop_name_of("farm_plant_dragonfruit_build"), "dragonfruit")
        self.assertEqual(farming.crop_name_of(_unit("farm_plant_tomato", [8])), "tomato")
        ripe = _unit("farm_plant_dragonfruit_build", [8])
        self.assertTrue(farming.is_mature_crop(ripe))
        self.assertFalse(farming.is_farm_plant(_unit("farm_soil", [223])))
        self.assertEqual(farming.seed_prefab_for("dragonfruit"), "dragonfruit_seeds")

    def test_blank_prefab_pit_needs_plant_action(self):
        pit = {"prefab": None, "actions": [223, 329], "x": 1.0, "z": 2.0}
        self.assertTrue(farming.is_farm_soil(pit))
        self.assertTrue(farming.is_plantable_pit(pit))
        self.assertTrue(farming._plantable_soil(pit))
        blank = {"prefab": "", "actions": []}
        self.assertFalse(farming.is_farm_soil(blank))
        self.assertFalse(farming.is_plantable_pit(blank))
        self.assertFalse(farming.is_plantable_pit({"prefab": None, "actions": []}))
        self.assertFalse(farming.is_plantable_pit({"prefab": None}))
        self.assertTrue(farming.is_farm_soil(_unit("farm_soil", [])))
        self.assertFalse(farming.is_plantable_pit(_unit("farm_soil", [])))

    def test_find_farm_tiles_dedup_and_gap(self):
        self.assertEqual(farming.FARM_GRID_TILES, 4)
        self.assertEqual(farming.PITS_PER_TILE, 9)
        self.assertEqual(farming.TOTAL_FARM_PITS, 36)
        units = []
        centers = [(0.0, 0.0), (4.0, 0.0), (0.0, 4.0), (4.0, 4.0)]
        for cx, cz in centers:
            units.append(_unit("farm_soil_moisture", [], x=cx, z=cz))
            units.append({
                "prefab": None, "actions": [114, 196, 222], "x": cx, "z": cz,
            })
        tiles = farming.find_farm_tiles(units)
        self.assertEqual(len(tiles), 4)
        self.assertEqual(
            sorted((round(t["x"]), round(t["z"])) for t in tiles),
            [(0, 0), (0, 4), (4, 0), (4, 4)],
        )
        offsets = [-1.33, 0.0, 1.33]
        points = [(dx, dz) for dz in offsets for dx in offsets]
        for dx, dz in points[:6]:
            units.append({
                "prefab": None, "actions": [223], "x": dx, "z": dz, "id": "p-%s-%s" % (dx, dz),
            })
        units.append({"prefab": "", "actions": [], "x": points[6][0], "z": points[6][1]})
        report = farming.tile_pit_report(units, 0.0, 0.0)
        self.assertEqual(report["empty"], 6)
        self.assertEqual(report["missing"], 3)
        missing = {(round(x, 2), round(z, 2)) for x, z in report["missing_points"]}
        self.assertEqual(missing, {(round(x, 2), round(z, 2)) for x, z in points[6:]})
        self.assertEqual(report["missing_points"][0][0] or report["missing_points"][0][1], report["missing_points"][0][0])
        nearest = []
        occupied = points[:6]
        for cand in report["missing_points"]:
            nearest.append(min(
                ((cand[0] - ox) ** 2 + (cand[1] - oz) ** 2) ** 0.5 for ox, oz in occupied
            ))
        self.assertEqual(nearest, sorted(nearest, reverse=True))

    def test_alternating_rows_36_is_18_and_18_snake(self):
        pits = []
        offsets = [-1.33, 0.0, 1.33]
        centers = [(0.0, 0.0), (4.0, 0.0), (0.0, 4.0), (4.0, 4.0)]
        n = 0
        for cx, cz in centers:
            for dz in offsets:
                for dx in offsets:
                    pits.append({
                        "prefab": None, "actions": [223, 329],
                        "x": cx + dx, "z": cz + dz, "id": n,
                    })
                    n += 1
        self.assertEqual(len(pits), 36)
        plan = farming.assign_alternating_rows(pits, axis="z", row_tol=0.65)
        self.assertEqual(len(plan), 36)
        self.assertEqual(sum(1 for row in plan if row["crop"] == "dragonfruit"), 18)
        self.assertEqual(sum(1 for row in plan if row["crop"] == "tomato"), 18)
        rows = {}
        for row in plan:
            rows.setdefault(row["row"], []).append(row)
        self.assertEqual(sorted(rows), [0, 1, 2, 3, 4, 5])
        for row_i, items in rows.items():
            self.assertEqual(len(items), 6)
            crop = "dragonfruit" if row_i % 2 == 0 else "tomato"
            seed = crop + "_seeds"
            self.assertTrue(all(item["crop"] == crop for item in items))
            self.assertTrue(all(item["seed_prefab"] == seed for item in items))
            xs = [item["x"] for item in items]
            ordered = sorted(xs, reverse=(row_i % 2 == 1))
            self.assertEqual(xs, ordered)
        got = farming.plan_plot_layout(
            {"dragonfruit_seeds": 20, "tomato_seeds": 20},
            season="summer", slots=9, num_plots=4, layout_mode="alternating_1to1",
        )
        self.assertEqual(got["counts"], {"dragonfruit": 18, "tomato": 18})
        self.assertEqual(got["layout_mode"], "alternating_1to1")
        self.assertFalse(got["perpetual"])
        self.assertTrue(got["family_ok"])
        self.assertEqual(got["slots_plan"].count("dragonfruit"), 18)
        self.assertEqual(got["slots_plan"].count("tomato"), 18)
        self.assertEqual(got["slots_plan"][:6], ["dragonfruit"] * 6)
        self.assertEqual(got["slots_plan"][6:12], ["tomato"] * 6)
        kept = farming.plan_plot_layout(
            {"tomato_seeds": 40, "dragonfruit_seeds": 20},
            season="summer", slots=9, num_plots=1,
        )
        self.assertEqual(kept["counts"], {"tomato": 6, "dragonfruit": 3})
        self.assertEqual(kept["layout_mode"], "perpetual_2to1")


class _FarmWorld(object):
    """假内存 + 假点击。按实机兜底坐标响应，不连 adb。"""

    INTERACT = (1970, 845)
    TOOL = (1904, 660)
    BAG_OPEN = (2100, 330)
    # 跟 farm_run.FALLBACK_XY["bag_close"] 对齐。白 X 中心，不是 panel_close。
    BAG_CLOSE = (2212, 75)
    EQUIP = (2005, 61)
    FERTILIZE = (2005, 185)
    FERTILIZE_BUCKET = (2005, 85)
    PLANT = (2005, 185)
    # 跟 farm_run.FALLBACK_XY["drop_heavy"] 对齐。身体/重物槽，不是快捷栏误点。
    DROP_HEAVY = (1490, 980)
    MENU = EQUIP
    BAG_ORIGIN = (1591, 216)
    BAG_STEP = (134, 131)
    HOTBAR = (748, 980)
    FERTILIZER_PREFABS = frozenset({
        "soil_amender_fermented", "soil_amender_high", "soil_amender_med",
        "soil_amender_low", "spoiled_fish", "spoiled_fish_small",
        "compostwrap", "compost", "spoiled_food",
        "fertilizer", "poop", "guano",
    })

    def __init__(self):
        self.position = [0.0, 0.0, 0.0]
        self.nearby = []
        self.inventory = {}
        self.inventory_items = []
        self.equipped = {"hand": {"prefab": None, "dur": None}}
        self.bag_open = False
        self.selected_slot = None
        self.taps = []
        self.watered = []
        self.fertilized = []
        self.fert_delay_reads = 0
        self._fert_pending = None
        self._fert_delay_left = 0
        self.bad_hotbar = False
        self.bad_lamp = False
        self.body_armor = None
        self.equipped_items = []
        self.grounded = []
        self._seq = 1

    def add(self, unit):
        row = dict(unit)
        if row.get("id") is None:
            row["id"] = self._seq
            self._seq += 1
        self.nearby.append(row)
        return row

    def snapshot(self, units=True, inventory=False):
        if inventory and not units and self._fert_pending is not None:
            if self._fert_delay_left > 0:
                self._fert_delay_left -= 1
            else:
                item, pref = self._fert_pending
                self._fert_pending = None
                self._commit_fertilizer(item, pref)
        rows = []
        if units:
            px, pz = self.position[0], self.position[2]
            for unit in self.nearby:
                row = dict(unit)
                dx = px - float(row.get("x") or 0)
                dz = pz - float(row.get("z") or 0)
                row["dist"] = (dx * dx + dz * dz) ** 0.5
                rows.append(row)
        out = {
            "scene_kind": "home",
            "position": list(self.position),
            "nearby": rows if units else None,
        }
        if inventory:
            out["inventory"] = dict(self.inventory)
            out["inventory_items"] = [dict(it) for it in self.inventory_items]
            hand = self.equipped.get("hand") if isinstance(self.equipped, dict) else None
            out["equipped"] = {"hand": dict(hand)} if isinstance(hand, dict) else dict(self.equipped)
            if isinstance(self.body_armor, dict):
                out["body_armor"] = dict(self.body_armor)
            else:
                out["body_armor"] = self.body_armor
            out["equipped_items"] = [
                dict(it) if isinstance(it, dict) else it for it in self.equipped_items
            ]
        return out

    def _near(self, pred, limit):
        best = None
        best_d = None
        px, pz = self.position[0], self.position[2]
        for unit in self.nearby:
            if not pred(unit):
                continue
            dx = px - float(unit.get("x") or 0)
            dz = pz - float(unit.get("z") or 0)
            dist = (dx * dx + dz * dz) ** 0.5
            if dist > limit:
                continue
            if best is None or dist < best_d:
                best = unit
                best_d = dist
        return best

    def _item(self, slot):
        for it in self.inventory_items:
            if it.get("slot") == slot and (it.get("num") or 0) > 0:
                return it
        return None

    def tap(self, x, y=None):
        if y is None and isinstance(x, (list, tuple)):
            x, y = x[0], x[1]
        xy = (int(x), int(y))
        self.taps.append(xy)
        # 放下重物的 (1490, 980) 是身体槽，不是误点快捷栏。
        if xy[1] >= 900 and xy != self.DROP_HEAVY:
            self.bad_hotbar = True
        if xy == self.HOTBAR:
            self.bad_hotbar = True
        if xy == self.DROP_HEAVY:
            self._drop_heavy()
            return
        if xy == self.BAG_OPEN:
            self.bag_open = True
            return
        if xy == self.BAG_CLOSE:
            self.bag_open = False
            self.selected_slot = None
            return
        if xy == self.INTERACT:
            self._interact()
            return
        if xy == self.TOOL:
            self._tool()
            return
        if self.bag_open:
            slot = self._slot_at(xy)
            if slot is not None:
                self.selected_slot = slot
                return
            if xy == self.EQUIP:
                self._menu(xy)
            elif xy == self.FERTILIZE_BUCKET:
                self._menu(xy)
            elif xy == self.PLANT:
                self._menu(xy)

    def _slot_at(self, xy):
        col = int(round((xy[0] - self.BAG_ORIGIN[0]) / float(self.BAG_STEP[0])))
        row = int(round((xy[1] - self.BAG_ORIGIN[1]) / float(self.BAG_STEP[1])))
        if (
            0 <= col < 5 and 0 <= row < 4
            and abs(xy[0] - (self.BAG_ORIGIN[0] + col * self.BAG_STEP[0])) < 2
            and abs(xy[1] - (self.BAG_ORIGIN[1] + row * self.BAG_STEP[1])) < 2
        ):
            return row * 5 + col
        return None

    def _carry(self, pref):
        self.body_armor = {
            "prefab": pref, "bag_type": 3, "slot": 1, "equip_slot": 2,
        }
        self.equipped_items = [dict(self.body_armor)]

    def _oversized_name(self, plant):
        explicit = plant.get("giant_prefab")
        if explicit:
            return str(explicit)
        crop = farming.crop_name_of(plant) or "tomato"
        return crop + "_oversized"

    def _crop_of_giant(self, unit):
        crop = farming.crop_name_of(unit)
        if crop and crop in farming.CROP_SPECS:
            return crop
        pref = farming._prefab(unit)
        for suffix in ("_oversized_rotten", "_oversized_waxed", "_oversized"):
            if pref.endswith(suffix):
                pref = pref[: -len(suffix)]
                break
        if pref in farming.CROP_SPECS:
            return pref
        return "tomato"

    def _ground_form(self, pref):
        crop = str(pref or "")
        for suffix in ("_oversized_rotten", "_oversized_waxed", "_oversized"):
            if crop.endswith(suffix):
                crop = crop[: -len(suffix)]
                break
        if crop in farming.CROP_SPECS:
            # 真机 Wave 2：放下后是 farm_plant_*，动作 [9, 54, 321]。
            return "farm_plant_" + crop, [9, 54, 321]
        return str(pref or "tomato_oversized"), [9, 54]

    def _drop_heavy(self):
        snap = {"body_armor": self.body_armor, "equipped_items": self.equipped_items}
        pref = farming.carried_giant_prefab(snap)
        if not pref:
            return
        ground_pref, actions = self._ground_form(pref)
        self.add({
            "prefab": ground_pref, "actions": list(actions),
            "x": self.position[0], "z": self.position[2],
        })
        self.grounded.append({"prefab": ground_pref, "actions": list(actions)})
        self.body_armor = None
        self.equipped_items = [
            it for it in self.equipped_items
            if not (isinstance(it, dict) and farming.is_oversized_prefab(it))
        ]

    def _recarry_giant(self, giant):
        """误点交互会把地上巨大作物重新背回去。正确路径必须走锤子，不能走拾取。"""
        pref = self._crop_of_giant(giant) + "_oversized"
        self.nearby.remove(giant)
        self._carry(pref)

    def _smash_giant(self, giant):
        crop = self._crop_of_giant(giant)
        x, z = giant.get("x"), giant.get("z")
        self.nearby.remove(giant)
        self.add({"prefab": crop, "actions": [9], "x": x, "z": z})
        self.add({"prefab": crop + "_seeds", "actions": [9], "x": x, "z": z})

    def _interact(self):
        plant = self._near(
            lambda u: str(u.get("prefab") or "").startswith("farm_plant_") and 8 in (u.get("actions") or []),
            1.6,
        )
        if plant is not None:
            plant["actions"] = [a for a in plant.get("actions") or [] if int(a) != 8]
            if plant.get("oversized"):
                self._carry(self._oversized_name(plant))
                return
            self.add({
                "prefab": "tomato", "actions": [9],
                "x": plant.get("x"), "z": plant.get("z"),
            })
            return
        giant = self._near(lambda u: farming.is_giant_crop(u), 1.6)
        if giant is not None:
            self._recarry_giant(giant)
            return
        drop = self._near(
            lambda u: u.get("prefab") in farming.FARM_DROP_PREFABS and 9 in (u.get("actions") or []),
            1.6,
        )
        if drop is not None:
            self.nearby.remove(drop)
            return
        talk = self._near(
            lambda u: str(u.get("prefab") or "").startswith("farm_plant_") and 273 in (u.get("actions") or []),
            1.6,
        )
        if talk is not None:
            talk["actions"] = [a for a in talk.get("actions") or [] if int(a) != 273]
            return
        pond = self._near(lambda u: "pond" in str(u.get("prefab") or ""), 2.5)
        if pond is not None:
            self.bad_lamp = True

    def _tool(self):
        hand = (self.equipped.get("hand") or {}) if isinstance(self.equipped, dict) else {}
        pref = hand.get("prefab")
        if pref == "farm_hoe":
            self._dig()
            return
        if pref in ("wateringcan", "premiumwateringcan"):
            pond = self._near(lambda u: "pond" in str(u.get("prefab") or ""), 2.2)
            if pond is not None or (abs(self.position[0] - 20.5) < 1.5 and abs(self.position[2] - 0.8) < 1.5):
                hand["dur"] = 80
                hand["left"] = 80
                return
            self.watered.append((round(self.position[0], 2), round(self.position[2], 2)))
            return
        if pref == "shovel":
            debris = self._near(
                lambda u: u.get("prefab") == "farm_soil_debris"
                and 11 in (u.get("actions") or []),
                1.5,
            )
            if debris is not None:
                self.nearby.remove(debris)
                if hand.get("dur") is not None:
                    hand["dur"] = max(0, hand["dur"] - 1)
            return
        if pref == "hammer":
            giant = self._near(lambda u: farming.is_giant_crop(u), 1.5)
            if giant is not None:
                self._smash_giant(giant)
                if hand.get("dur") is not None:
                    hand["dur"] = max(0, hand["dur"] - 1)
                    hand["left"] = hand["dur"]

    def _dig(self):
        for unit in self.nearby:
            if not farming.is_plantable_pit(unit) and not farming.is_farm_plant(unit):
                continue
            dx = self.position[0] - float(unit.get("x") or 0)
            dz = self.position[2] - float(unit.get("z") or 0)
            if (dx * dx + dz * dz) ** 0.5 <= 0.45:
                return
        self.add({
            "prefab": None, "actions": [223, 329],
            "x": self.position[0], "z": self.position[2],
        })
        hand = self.equipped.get("hand") or {}
        if hand.get("dur") is not None:
            hand["dur"] = hand["dur"] - 1

    def _menu(self, xy=None):
        item = self._item(self.selected_slot)
        if item is None:
            return
        pref = item.get("prefab")
        if xy == self.EQUIP:
            if pref in ("farm_hoe", "wateringcan", "premiumwateringcan", "shovel", "hammer"):
                self.equipped = {"hand": {
                    "prefab": pref,
                    "dur": item.get("dur", item.get("left", 20)),
                    "left": item.get("left", item.get("dur", 20)),
                }}
                return
            return
        if xy == self.FERTILIZE_BUCKET:
            if pref == "fertilizer":
                self._apply_fertilizer(item, pref)
                self.bag_open = False
                self.selected_slot = None
            return
        if xy != self.PLANT:
            return
        if pref == "fertilizer":
            # 便便桶不走催长剂那颗 (2005, 185)。
            return
        if pref in self.FERTILIZER_PREFABS:
            self._apply_fertilizer(item, pref)
            self.bag_open = False
            self.selected_slot = None
            return
        if not str(pref or "").endswith("_seeds") and pref != "seeds":
            return
        # 实机点「栽种」会自动收包，和施肥一样。多点 bag_close 会打到小地图。
        self.bag_open = False
        self.selected_slot = None
        pit = self._near(lambda u: farming.is_plantable_pit(u), 1.0)
        if pit is None:
            return
        crop = "dragonfruit" if "dragonfruit" in str(pref) else "tomato"
        pit["prefab"] = (
            "farm_plant_dragonfruit_build" if crop == "dragonfruit" else "farm_plant_tomato"
        )
        pit["actions"] = []
        item["num"] = max(0, int(item.get("num") or 0) - 1)
        self.inventory[pref] = max(0, int(self.inventory.get(pref) or 0) - 1)
        if pref == "dragonfruit_seeds" and item["num"] > 0 and item.get("slot") == 3:
            item["slot"] = 12

    def _apply_fertilizer(self, item, pref):
        if self.fert_delay_reads > 0:
            self._fert_pending = (item, pref)
            self._fert_delay_left = self.fert_delay_reads
            return
        self._commit_fertilizer(item, pref)

    def _commit_fertilizer(self, item, pref):
        import farm_run
        durable = pref in farm_run.DURABILITY_FERTILIZERS
        dur = item.get("dur", item.get("left"))
        if durable and dur is not None:
            after = max(0, int(dur) - 1)
            if "dur" in item:
                item["dur"] = after
            if "left" in item:
                item["left"] = after
            if "dur" not in item and "left" not in item:
                item["dur"] = after
        else:
            item["num"] = max(0, int(item.get("num") or 0) - 1)
            self.inventory[pref] = max(0, int(self.inventory.get(pref) or 0) - 1)
        self.fertilized.append((
            round(self.position[0], 2), round(self.position[2], 2), pref,
        ))


class _LazyBagWorld(_FarmWorld):
    """家园不先开背包时 inventory_items 未水合为空。"""

    def snapshot(self, units=True, inventory=False):
        out = super().snapshot(units=units, inventory=inventory)
        if inventory and not self.bag_open:
            out["inventory_items"] = []
        return out


class _LateHydrateWorld(_FarmWorld):
    """刚开背包后第一次读明细还是空的，下一帧才水合。"""

    def __init__(self):
        super(_LateHydrateWorld, self).__init__()
        self.bag_item_reads = 0

    def snapshot(self, units=True, inventory=False):
        out = super(_LateHydrateWorld, self).snapshot(units=units, inventory=inventory)
        if inventory and self.bag_open:
            self.bag_item_reads += 1
            if self.bag_item_reads == 1:
                out["inventory_items"] = []
        return out


def _runner(world, **opts):
    import farm_run

    opts.setdefault("sleep_fn", lambda _s: None)
    opts.setdefault("log_fn", lambda _text: None)
    move = type("Move", (), {})()

    def walk_to(pos_fn, target, arrive_dist=0.9, max_steps=10, **kwargs):
        z = target[2] if len(target) > 2 else target[1]
        world.position = [float(target[0]), 0.0, float(z)]
        return {"arrived": True, "dist": 0.0}

    move.walk_to = walk_to
    return farm_run.FarmRunner(
        read_fn=world.snapshot, tap_fn=world.tap, move_skill=move, **opts,
    )


class GiantCropHammerTests(unittest.TestCase):
    def test_oversized_and_giant_crop_match_live_forms_not_waxed(self):
        self.assertTrue(farming.is_oversized_prefab("tomato_oversized"))
        self.assertTrue(farming.is_oversized_prefab(_unit("dragonfruit_oversized")))
        self.assertTrue(farming.is_oversized_prefab("tomato_oversized_rotten"))
        self.assertFalse(farming.is_oversized_prefab("tomato_oversized_waxed"))
        self.assertFalse(farming.is_oversized_prefab(_unit("tomato_oversized_waxed", [54])))
        self.assertFalse(farming.is_oversized_prefab("tomato"))
        self.assertFalse(farming.is_oversized_prefab("farm_plant_tomato"))

        wave2 = _unit("farm_plant_tomato", [9, 54, 321])
        carried = _unit("tomato_oversized", [9, 54])
        fruit = _unit("dragonfruit_oversized", [54])
        waxed = _unit("tomato_oversized_waxed", [9, 54, 321])
        self.assertTrue(farming.is_giant_crop(wave2))
        self.assertTrue(farming.is_giant_crop(carried))
        self.assertTrue(farming.is_giant_crop(fruit))
        self.assertFalse(farming.is_giant_crop(waxed))
        self.assertFalse(farming.is_giant_crop(_unit("farm_plant_tomato", [8])))
        self.assertFalse(farming.is_giant_crop(_unit("tomato_oversized", [9])))
        self.assertFalse(farming.is_mature_crop(wave2))
        self.assertTrue(farming.is_mature_crop(_unit("farm_plant_tomato", [8])))

    def test_farm_drop_does_not_pick_giants_back_up(self):
        wave2 = _unit("farm_plant_tomato", [9, 54, 321])
        carried = _unit("tomato_oversized", [9, 54])
        self.assertTrue(farming.is_giant_crop(wave2))
        self.assertTrue(farming.is_giant_crop(carried))
        self.assertIn(farming.ACTION_PICKUP, farming._action_set(wave2))
        self.assertFalse(farming.is_farm_drop(wave2))
        self.assertFalse(farming.is_farm_drop(carried))
        self.assertFalse(farming.is_farm_drop(_unit("dragonfruit_oversized", [9, 54])))
        self.assertTrue(farming.is_farm_drop(_unit("tomato", [9])))
        self.assertTrue(farming.is_farm_drop(_unit("tomato_seeds", [9])))
        self.assertTrue(farming.is_farm_drop(_unit("dragonfruit", [9])))
        self.assertFalse(farming.is_farm_drop(_unit("tomato", [])))
        # 即使把巨大 prefab 临时塞进掉落表，带 54 的也不能当普通掉落捡。
        old = farming.FARM_DROP_PREFABS
        farming.FARM_DROP_PREFABS = frozenset(set(old) | {"tomato_oversized", "farm_plant_tomato"})
        try:
            self.assertFalse(farming.is_farm_drop(wave2))
            self.assertFalse(farming.is_farm_drop(carried))
            self.assertTrue(farming.is_farm_drop(_unit("tomato", [9])))
        finally:
            farming.FARM_DROP_PREFABS = old

    def test_carried_giant_prefab_body_armor_and_equipped_items(self):
        self.assertIsNone(farming.carried_giant_prefab(None))
        self.assertIsNone(farming.carried_giant_prefab({}))
        self.assertIsNone(farming.carried_giant_prefab({
            "body_armor": {"prefab": "armorwood", "equip_slot": 2, "bag_type": 3, "slot": 1},
        }))
        self.assertIsNone(farming.carried_giant_prefab({
            "body_armor": {"prefab": "tomato_oversized_waxed", "equip_slot": 2},
        }))
        self.assertEqual(
            farming.carried_giant_prefab({
                "body_armor": {
                    "prefab": "tomato_oversized", "bag_type": 3, "slot": 1, "equip_slot": 2,
                },
            }),
            "tomato_oversized",
        )
        self.assertEqual(
            farming.carried_giant_prefab({"body_armor": "dragonfruit_oversized"}),
            "dragonfruit_oversized",
        )
        self.assertEqual(
            farming.carried_giant_prefab({
                "body_armor": None,
                "equipped_items": [{"prefab": "tomato_oversized", "equip_slot": 2}],
            }),
            "tomato_oversized",
        )
        self.assertEqual(
            farming.carried_giant_prefab({
                "equipped_items": [
                    {"prefab": "dragonfruit_oversized", "bag_type": 3, "slot": 1},
                ],
            }),
            "dragonfruit_oversized",
        )
        self.assertEqual(
            farming.carried_giant_prefab({
                "equipped_items": [
                    {"prefab": "armorwood", "equip_slot": 2, "bag_type": 3, "slot": 1},
                    {"prefab": "tomato_oversized", "bag_type": 1, "slot": 4},
                ],
            }),
            "tomato_oversized",
        )
        self.assertIsNone(farming.carried_giant_prefab({
            "equipped_items": [
                {"prefab": "armorwood", "equip_slot": 2, "bag_type": 3, "slot": 1},
            ],
        }))


class FarmRunMemoryTests(unittest.TestCase):
    def test_source_does_not_see(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "farm_run.py")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        for banned in ("screencap", "locate_tpl", "hud_locator", "cv2", "pytesseract", "grab_fn"):
            self.assertNotIn(banned, text, banned)
        self.assertIn("allow_discover=False", text)
        self.assertIn("skill_pack._walk", text)

    def test_hand_info_accepts_both_shapes(self):
        import farm_run
        self.assertEqual(
            farm_run.hand_info({"equipped": {"hand": {"prefab": "farm_hoe", "dur": 12}}}),
            ("farm_hoe", 12.0),
        )
        self.assertEqual(
            farm_run.hand_info({"equipped": {"prefab": "wateringcan", "left": 9}}),
            ("wateringcan", 9.0),
        )

    def _tiles(self, world, centers=((0, 0), (4, 0), (0, 4), (4, 4))):
        for cx, cz in centers:
            world.add(_unit("farm_soil_moisture", [], x=cx, z=cz))
            world.add({"prefab": None, "actions": [114, 196, 222], "x": cx, "z": cz})

    def test_status_counts_tiles_tools_and_does_not_tap(self):
        world = _FarmWorld()
        self._tiles(world)
        world.add({"prefab": None, "actions": [223], "x": 1.33, "z": 0.0})
        world.add(_unit("farm_plant_dragonfruit_build", [8], x=0.0, z=1.33))
        world.add(_unit("farm_plant_tomato", [273], x=0.0, z=-1.33))
        world.add(_unit("farm_soil_debris", [11], x=4.0, z=1.0))
        world.add({"prefab": "", "actions": [], "x": 2.0, "z": 2.0})
        world.inventory = {"farm_hoe": 1, "dragonfruit_seeds": 18, "tomato_seeds": 18, "tomato": 2}
        world.inventory_items = [
            {"prefab": "farm_hoe", "slot": 1, "num": 1, "dur": 11, "left": 11},
            {"prefab": "dragonfruit_seeds", "slot": 3, "num": 18},
            {"prefab": "tomato_seeds", "slot": 4, "num": 18},
        ]
        world.equipped = {"hand": {"prefab": "wateringcan", "dur": 40, "left": 40}}
        got = _runner(world).status()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["tile_count"], 4)
        self.assertEqual(got["details"]["mature"], 1)
        self.assertEqual(got["details"]["tend"], 1)
        self.assertEqual(got["details"]["debris"], 1)
        self.assertEqual(got["details"]["seeds"]["dragonfruit_seeds"], 18)
        self.assertEqual(got["details"]["seeds"]["tomato"], 2)
        self.assertTrue(got["details"]["tools"]["wateringcan"]["in_hand"])
        self.assertEqual(got["details"]["tools"]["farm_hoe"]["bag_dur"], 11)
        self.assertEqual(world.taps, [])

    def test_harvest_and_clear_use_interact_not_hotbar(self):
        world = _FarmWorld()
        world.add(_unit("farm_plant_dragonfruit_build", [8], x=1.0, z=1.0))
        world.add(_unit("farm_plant_tomato", [8], x=3.0, z=1.0))
        world.add({"prefab": "dragonfruit", "actions": [9], "x": 1.2, "z": 1.1})
        world.add(_unit("farm_soil_debris", [11], x=5.0, z=1.0))
        world.add({"prefab": "farm_soil_debris", "actions": [], "x": 6.0, "z": 1.0})
        world.inventory = {"shovel": 1}
        world.inventory_items = [
            {"prefab": "shovel", "slot": 0, "num": 1, "dur": 20, "left": 20},
        ]
        runner = _runner(world)
        harvested = runner.harvest()
        self.assertTrue(harvested["ok"], harvested["reason"])
        self.assertEqual(harvested["details"]["mature_left"], 0)
        self.assertEqual(harvested["details"]["drops_left"], 0)
        self.assertFalse(any(8 in (u.get("actions") or []) for u in world.nearby))
        self.assertIn(_FarmWorld.INTERACT, world.taps)
        world.taps = []
        cleared = runner.clear()
        self.assertTrue(cleared["ok"], cleared["reason"])
        self.assertFalse(any(
            u.get("prefab") == "farm_soil_debris" and 11 in (u.get("actions") or [])
            for u in world.nearby
        ))
        self.assertTrue(any(u.get("prefab") == "farm_soil_debris" for u in world.nearby))
        self.assertEqual(world.equipped["hand"]["prefab"], "shovel")
        self.assertIn(_FarmWorld.TOOL, world.taps)
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)
        self.assertIn(_FarmWorld.EQUIP, world.taps)
        self.assertLess(world.taps.index(_FarmWorld.EQUIP), world.taps.index(_FarmWorld.TOOL))
        self.assertNotIn(_FarmWorld.HOTBAR, world.taps)
        self.assertFalse(world.bad_hotbar)
        self.assertTrue(any(step.get("kind") == "harvest" for step in runner.trace))
        self.assertTrue(any(step.get("kind") == "clear" for step in runner.trace))

    def test_harvest_drops_carried_giant_then_hammers_and_picks(self):
        import farm_run
        world = _FarmWorld()
        world.add(_unit("farm_plant_tomato", [8], x=1.0, z=1.0, oversized=True))
        world.inventory = {"hammer": 1}
        world.inventory_items = [
            {"prefab": "hammer", "slot": 2, "num": 1, "dur": 20, "left": 20},
        ]
        runner = _runner(world)
        self.assertEqual(farm_run.FALLBACK_XY["drop_heavy"], (1490, 980))
        self.assertEqual(runner.xy("drop_heavy"), (1490, 980))
        self.assertEqual(
            runner._tool_reason("hammer"),
            ("need_hammer", "背包没有 hammer，或锤子耐久已耗尽，需要先制作或从仓库取出"),
        )
        got = runner.harvest()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["code"], "OK")
        details = got["details"]
        self.assertEqual(details["dropped_giants"], 1)
        self.assertEqual(details["hammered"], 1)
        self.assertEqual(details["giants_left"], 0)
        self.assertEqual(details["mature_left"], 0)
        self.assertEqual(details["drops_left"], 0)
        self.assertEqual(details["harvested"], 1)
        self.assertEqual(details["picked"], 2)
        self.assertEqual(
            world.grounded, [{"prefab": "farm_plant_tomato", "actions": [9, 54, 321]}],
        )
        self.assertIn((1490, 980), world.taps)
        self.assertLess(world.taps.index(_FarmWorld.INTERACT), world.taps.index((1490, 980)))
        self.assertLess(world.taps.index((1490, 980)), world.taps.index(_FarmWorld.TOOL))
        self.assertLess(world.taps.index(_FarmWorld.EQUIP), world.taps.index(_FarmWorld.TOOL))
        self.assertEqual(world.equipped["hand"]["prefab"], "hammer")
        self.assertFalse(any(farming.is_giant_crop(u) for u in world.nearby))
        self.assertFalse(any(farming.is_farm_drop(u) for u in world.nearby))
        self.assertIsNone(farming.carried_giant_prefab(world.snapshot(units=False, inventory=True)))
        self.assertFalse(world.bad_hotbar)

    def test_harvest_hammers_three_ground_giants_and_picks_all(self):
        world = _FarmWorld()
        world.add(_unit("farm_plant_tomato", [9, 54, 321], x=1.0, z=1.0))
        world.add(_unit("farm_plant_tomato", [9, 54, 321], x=4.0, z=1.0))
        world.add(_unit("tomato_oversized", [9, 54], x=7.0, z=1.0))
        world.inventory = {"hammer": 1}
        world.inventory_items = [
            {"prefab": "hammer", "slot": 0, "num": 1, "dur": 20, "left": 20},
        ]
        got = _runner(world).harvest()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["dropped_giants"], 0)
        self.assertEqual(got["details"]["hammered"], 3)
        self.assertEqual(got["details"]["giants_left"], 0)
        self.assertEqual(got["details"]["drops_left"], 0)
        self.assertEqual(got["details"]["picked"], 6)
        self.assertFalse(any(farming.is_giant_crop(u) for u in world.nearby))
        self.assertFalse(any(farming.is_farm_drop(u) for u in world.nearby))
        self.assertNotIn((1490, 980), world.taps)
        self.assertEqual(world.equipped["hand"]["prefab"], "hammer")

    def test_harvest_need_hammer_does_not_skip_ground_giants(self):
        world = _FarmWorld()
        for x in (1.0, 4.0, 7.0):
            world.add(_unit("farm_plant_tomato", [9, 54, 321], x=x, z=1.0))
        got = _runner(world).harvest()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "need_hammer")
        for key in ("harvested", "dropped_giants", "hammered", "giants_left"):
            self.assertIn(key, got["details"])
        self.assertEqual(got["details"]["giants_left"], 3)
        self.assertEqual(got["details"]["hammered"], 0)
        self.assertEqual(got["details"]["dropped_giants"], 0)
        self.assertEqual(
            got["reason"],
            "背包没有 hammer，或锤子耐久已耗尽，需要先制作或从仓库取出",
        )
        self.assertEqual(len([u for u in world.nearby if farming.is_giant_crop(u)]), 3)
        self.assertNotIn(_FarmWorld.TOOL, world.taps)
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)

    def test_harvest_need_hammer_when_hammer_is_broken(self):
        world = _FarmWorld()
        for x in (1.0, 4.0, 7.0):
            world.add(_unit("farm_plant_tomato", [9, 54, 321], x=x, z=1.0))
        world.inventory = {"hammer": 1}
        world.inventory_items = [
            {"prefab": "hammer", "slot": 0, "num": 1, "dur": 0, "left": 0},
        ]
        got = _runner(world).harvest()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "need_hammer")
        self.assertEqual(got["details"]["giants_left"], 3)
        self.assertEqual(got["details"]["hammered"], 0)
        self.assertEqual(len([u for u in world.nearby if farming.is_giant_crop(u)]), 3)
        self.assertNotIn(_FarmWorld.TOOL, world.taps)

    def test_harvest_drops_giant_already_on_back(self):
        world = _FarmWorld()
        world.body_armor = {
            "prefab": "dragonfruit_oversized", "bag_type": 3, "slot": 1, "equip_slot": 2,
        }
        world.equipped_items = [dict(world.body_armor)]
        world.inventory = {"hammer": 1}
        world.inventory_items = [
            {"prefab": "hammer", "slot": 1, "num": 1, "dur": 10, "left": 10},
        ]
        got = _runner(world).harvest()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["dropped_giants"], 1)
        self.assertEqual(got["details"]["hammered"], 1)
        self.assertEqual(got["details"]["giants_left"], 0)
        self.assertEqual(got["details"]["drops_left"], 0)
        self.assertIn((1490, 980), world.taps)
        self.assertEqual(world.grounded[0]["prefab"], "farm_plant_dragonfruit")
        self.assertFalse(any(farming.is_farm_drop(u) for u in world.nearby))
        self.assertIsNone(farming.carried_giant_prefab(world.snapshot(units=False, inventory=True)))

    def test_harvest_leaves_waxed_display_crop(self):
        world = _FarmWorld()
        world.add(_unit("tomato_oversized_waxed", [9, 54, 321], x=1.0, z=1.0))
        got = _runner(world).harvest()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["hammered"], 0)
        self.assertEqual(got["details"]["giants_left"], 0)
        self.assertEqual(got["details"]["dropped_giants"], 0)
        self.assertTrue(any(u.get("prefab") == "tomato_oversized_waxed" for u in world.nearby))
        self.assertNotIn(_FarmWorld.TOOL, world.taps)
        self.assertNotIn((1490, 980), world.taps)

    def test_clear_without_shovel_returns_need_shovel(self):
        world = _FarmWorld()
        world.add(_unit("farm_soil_debris", [11], x=1.0, z=1.0))
        got = _runner(world).clear()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "need_shovel")
        self.assertTrue(any(u.get("prefab") == "farm_soil_debris" for u in world.nearby))
        self.assertNotIn(_FarmWorld.TOOL, world.taps)
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)

    def test_till_equips_hoe_from_memory_slot_and_grows_pits(self):
        world = _FarmWorld()
        world.add(_unit("farm_soil_moisture", [], x=10.0, z=10.0))
        world.add({"prefab": None, "actions": [114, 196, 222], "x": 10.0, "z": 10.0})
        offsets = [-1.33, 0.0, 1.33]
        points = [(10.0 + dx, 10.0 + dz) for dz in offsets for dx in offsets]
        for x, z in points[:8]:
            world.add({"prefab": None, "actions": [223], "x": x, "z": z})
        world.inventory_items = [
            {"prefab": "farm_hoe", "slot": 2, "num": 1, "dur": 15, "left": 15},
        ]
        world.inventory = {"farm_hoe": 1}
        world.equipped = {"hand": {"prefab": "axe", "dur": 20}}
        got = _runner(world).till()
        self.assertTrue(got["ok"], got["reason"])
        report = farming.tile_pit_report(world.nearby, 10.0, 10.0)
        self.assertEqual(report["empty"], 9)
        self.assertEqual(world.equipped["hand"]["prefab"], "farm_hoe")
        self.assertIn((1591 + 2 * 134, 216), world.taps)
        self.assertIn(_FarmWorld.MENU, world.taps)
        self.assertIn(_FarmWorld.TOOL, world.taps)
        self.assertNotIn(_FarmWorld.HOTBAR, world.taps)
        self.assertLess(world.taps.index((1859, 216)), world.taps.index(_FarmWorld.MENU))
        self.assertLess(world.taps.index(_FarmWorld.MENU), world.taps.index(_FarmWorld.TOOL))

    def test_till_need_hoe_when_missing_or_exhausted(self):
        world = _FarmWorld()
        world.add(_unit("farm_soil_moisture", [], x=10.0, z=10.0))
        world.add({"prefab": None, "actions": [114, 196, 222], "x": 10.0, "z": 10.0})
        missing = _runner(world).till()
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["code"], "need_hoe")
        self.assertIn("farm_hoe", missing["reason"])
        self.assertIn("制作", missing["reason"])
        self.assertNotIn(_FarmWorld.TOOL, world.taps)

        world.inventory_items = [
            {"prefab": "farm_hoe", "slot": 1, "num": 1, "dur": 0, "left": 0},
        ]
        world.inventory = {"farm_hoe": 1}
        world.taps = []
        dead = _runner(world).till()
        self.assertEqual(dead["code"], "need_hoe")
        self.assertIn("耐久", dead["reason"])
        self.assertEqual(world.taps, [])

    def test_plant_alternates_and_rereads_slot(self):
        world = _FarmWorld()
        pits = []
        for x in (0.0, 1.33):
            pits.append(world.add({"prefab": None, "actions": [223, 329], "x": x, "z": 0.0}))
            pits.append(world.add({"prefab": None, "actions": [223], "x": x, "z": 1.33}))
        world.inventory = {"dragonfruit_seeds": 4, "tomato_seeds": 4}
        world.inventory_items = [
            {"prefab": "dragonfruit_seeds", "slot": 3, "num": 4},
            {"prefab": "tomato_seeds", "slot": 8, "num": 4},
        ]
        runner = _runner(world)
        got = runner.plant()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["by_crop"], {"dragonfruit": 2, "tomato": 2})
        kinds = {}
        for pit in pits:
            kinds.setdefault(farming.crop_name_of(pit), 0)
            kinds[farming.crop_name_of(pit)] += 1
        self.assertEqual(kinds, {"dragonfruit": 2, "tomato": 2})
        for pit in pits:
            if abs(pit["z"]) < 0.2:
                self.assertEqual(farming.crop_name_of(pit), "dragonfruit")
            else:
                self.assertEqual(farming.crop_name_of(pit), "tomato")
        slot_taps = [xy for xy in world.taps if xy[1] < 900 and xy[0] >= 1600 and xy != _FarmWorld.MENU
                     and xy not in (_FarmWorld.BAG_OPEN, _FarmWorld.BAG_CLOSE, _FarmWorld.INTERACT, _FarmWorld.TOOL)]
        self.assertIn((1993, 216), world.taps)
        self.assertIn((1859, 478), world.taps)
        self.assertIn((1993, 347), world.taps)
        self.assertLess(world.taps.index((1993, 216)), world.taps.index((1859, 478)))
        self.assertLess(world.taps.index((1859, 478)), world.taps.index((1993, 347)))
        self.assertNotIn(_FarmWorld.HOTBAR, world.taps)
        self.assertFalse(world.bad_hotbar)
        self.assertTrue(all(step.get("y", 0) < 900 for step in runner.trace if step.get("op") == "tap"))
        import farm_run
        self.assertTrue(any(
            step.get("op") == "walk" and step.get("arrive") == farm_run.PLANT_ARRIVE
            for step in runner.trace
        ))
        self.assertEqual(farm_run.PLANT_ARRIVE, 0.30)
        self.assertNotIn(_FarmWorld.BAG_CLOSE, world.taps)
        self.assertFalse(runner.bag_open)
        self.assertFalse(world.bag_open)
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertAlmostEqual(walks[0]["x"], 0.0)
        self.assertAlmostEqual(walks[1]["x"], 1.33)
        self.assertNotIn(_FarmWorld.HOTBAR, slot_taps)

    def test_plant_need_seeds_does_not_touch_hotbar(self):
        world = _FarmWorld()
        world.add({"prefab": None, "actions": [329], "x": 0.0, "z": 0.0})
        got = _runner(world).plant()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "need_seeds")
        self.assertNotIn(_FarmWorld.HOTBAR, world.taps)
        self.assertFalse(world.bad_hotbar)
        self.assertTrue(world.nearby[0].get("actions"))

    def test_plant_rereads_late_bag_items_instead_of_need_seeds(self):
        world = _LateHydrateWorld()
        world.add({"prefab": None, "actions": [223, 329], "x": 0.0, "z": 0.0})
        world.add({"prefab": None, "actions": [223, 329], "x": 1.33, "z": 0.0})
        world.inventory = {"dragonfruit_seeds": 4}
        world.inventory_items = [{"prefab": "dragonfruit_seeds", "slot": 0, "num": 4}]
        sleeps = []
        got = _runner(world, sleep_fn=sleeps.append, settle_s=0.45).plant()
        self.assertTrue(got["ok"], got)
        self.assertNotEqual(got["code"], "need_seeds")
        self.assertEqual(got["details"]["planted"], 2)
        self.assertFalse(any(
            row.get("reason") == "need_seeds" for row in got["details"]["failed"]
        ))
        self.assertGreaterEqual(world.bag_item_reads, 2)
        self.assertIn(0.45, sleeps)
        self.assertIn(_FarmWorld.PLANT, world.taps)

    def test_water_refills_at_pond_with_tool_not_interact(self):
        world = _FarmWorld()
        self._tiles(world)
        world.add({"prefab": "pond", "actions": [], "x": 20.5, "z": 0.8})
        world.equipped = {"hand": {"prefab": "wateringcan", "dur": 10, "left": 10}}
        world.inventory = {"wateringcan": 1}
        got = _runner(world).water()
        self.assertTrue(got["ok"], got["reason"])
        self.assertTrue(got["details"]["refilled"])
        self.assertEqual(got["details"]["watered"], 4)
        self.assertGreaterEqual(world.equipped["hand"]["dur"], 80)
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)
        self.assertFalse(world.bad_lamp)
        self.assertIn(_FarmWorld.TOOL, world.taps)
        self.assertGreaterEqual(world.taps.count(_FarmWorld.TOOL), 5)

    def test_water_refill_trace_and_skip_when_full(self):
        world = _FarmWorld()
        self._tiles(world)
        world.add({"prefab": "pond", "actions": [], "x": 20.5, "z": 0.8})
        world.equipped = {"hand": {"prefab": "wateringcan", "dur": 10, "left": 10}}
        runner = _runner(world)
        got = runner.water()
        self.assertTrue(got["ok"], got["reason"])
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertAlmostEqual(walks[0]["x"], 20.5)
        self.assertAlmostEqual(walks[0]["z"], 0.8)
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)
        self.assertFalse(world.bad_lamp)

        full = _FarmWorld()
        self._tiles(full)
        full.add({"prefab": "pond", "actions": [], "x": 20.5, "z": 0.8})
        full.equipped = {"hand": {"prefab": "wateringcan", "dur": 40, "left": 40}}
        runner = _runner(full)
        got = runner.water()
        self.assertTrue(got["ok"], got["reason"])
        self.assertFalse(got["details"]["refilled"])
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertNotAlmostEqual(walks[0]["x"], 20.5)
        self.assertEqual(full.taps.count(_FarmWorld.TOOL), 4)
        self.assertNotIn(_FarmWorld.INTERACT, full.taps)

    def test_water_zero_dur_still_refills_and_waters_four(self):
        held = _FarmWorld()
        held.equipped = {"hand": {"prefab": "wateringcan", "dur": 0.0, "left": 0.0}}
        held.inventory = {"wateringcan": 1}
        blocked = _runner(held).ensure_hand("wateringcan")
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["code"], "need_can")

        world = _FarmWorld()
        self._tiles(world)
        world.add({"prefab": "pond", "actions": [], "x": 20.5, "z": 0.8})
        world.equipped = {"hand": {"prefab": "wateringcan", "dur": 0.0, "left": 0.0}}
        world.inventory = {"wateringcan": 1}
        runner = _runner(world)
        got = runner.water()
        self.assertTrue(got["ok"], got["reason"])
        self.assertNotEqual(got["code"], "need_can")
        self.assertTrue(got["details"]["refilled"])
        self.assertEqual(got["details"]["watered"], 4)
        self.assertGreaterEqual(world.equipped["hand"]["dur"], 80)
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertTrue(walks)
        self.assertAlmostEqual(walks[0]["x"], 20.5)
        self.assertAlmostEqual(walks[0]["z"], 0.8)
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)
        self.assertFalse(world.bad_lamp)
        self.assertGreaterEqual(world.taps.count(_FarmWorld.TOOL), 5)

        stowed = _FarmWorld()
        self._tiles(stowed)
        stowed.add({"prefab": "pond", "actions": [], "x": 20.5, "z": 0.8})
        stowed.inventory = {"wateringcan": 1}
        stowed.inventory_items = [
            {"prefab": "wateringcan", "slot": 2, "num": 1, "dur": 0.0, "left": 0.0},
        ]
        stowed.equipped = {"hand": {"prefab": "axe", "dur": 10}}
        got = _runner(stowed).water()
        self.assertTrue(got["ok"], got["reason"])
        self.assertTrue(got["details"]["refilled"])
        self.assertEqual(got["details"]["watered"], 4)
        self.assertEqual(stowed.equipped["hand"]["prefab"], "wateringcan")
        self.assertGreaterEqual(stowed.equipped["hand"]["dur"], 80)

    def test_tend_closes_bag_then_talks_until_zero(self):
        world = _FarmWorld()
        world.add(_unit("farm_plant_tomato", [273], x=1.0, z=0.0))
        world.add(_unit("farm_plant_dragonfruit_build", [273], x=3.0, z=0.5))
        runner = _runner(world)
        runner.bag_open = True
        got = runner.tend()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["left"], 0)
        self.assertEqual(got["details"]["tended"], 2)
        self.assertEqual(world.taps[0], _FarmWorld.BAG_CLOSE)
        self.assertIn(_FarmWorld.INTERACT, world.taps)
        self.assertFalse(any(273 in (u.get("actions") or []) for u in world.nearby))

    def test_full_chain_and_dry_run_does_not_tap(self):
        world = _FarmWorld()
        self._tiles(world)
        offsets = [-1.33, 0.0, 1.33]
        for cx, cz in ((0.0, 0.0), (4.0, 0.0), (0.0, 4.0), (4.0, 4.0)):
            for dz in offsets:
                for dx in offsets:
                    world.add(_unit("farm_plant_potato", [], x=cx + dx, z=cz + dz))
        world.add(_unit("farm_plant_tomato", [8], x=8.0, z=8.0))
        world.add({"prefab": "tomato_seeds", "actions": [9], "x": 8.2, "z": 8.1})
        world.add(_unit("farm_soil_debris", [11], x=8.5, z=7.5))
        world.add(_unit("farm_plant_dragonfruit_build", [273], x=7.0, z=7.0))
        world.add({"prefab": None, "actions": [223], "x": 30.0, "z": 30.0})
        world.add({"prefab": None, "actions": [329], "x": 30.0, "z": 31.33})
        world.inventory = {
            "dragonfruit_seeds": 2, "tomato_seeds": 2, "wateringcan": 1,
            "farm_hoe": 1, "shovel": 1,
            "soil_amender_fermented": 4, "compost": 4,
            "fertilizer": 4,
        }
        world.inventory_items = [
            {"prefab": "shovel", "slot": 0, "num": 1, "dur": 20, "left": 20},
            {"prefab": "dragonfruit_seeds", "slot": 3, "num": 2},
            {"prefab": "tomato_seeds", "slot": 8, "num": 2},
            {"prefab": "farm_hoe", "slot": 1, "num": 1, "dur": 20, "left": 20},
            {"prefab": "wateringcan", "slot": 4, "num": 1, "dur": 40, "left": 40},
            {"prefab": "soil_amender_fermented", "slot": 5, "num": 4},
            {"prefab": "compost", "slot": 6, "num": 4},
            {"prefab": "fertilizer", "slot": 7, "num": 4},
        ]
        world.equipped = {"hand": {"prefab": "wateringcan", "dur": 40, "left": 40}}
        got = _runner(world).full()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(list(got["details"]["stages"]), [
            "harvest", "clear", "till", "fertilize", "plant", "water", "tend",
        ])
        self.assertIn("fertilize", got["details"]["stages"])
        self.assertEqual(
            got["details"]["stages"]["fertilize"]["details"]["applied"],
            {"formula": 4, "compost": 4, "manure": 4},
        )
        self.assertTrue(all(got["details"]["stages"][name]["ok"] for name in got["details"]["stages"]))
        self.assertFalse(any(8 in (u.get("actions") or []) for u in world.nearby if farming.is_farm_plant(u)))
        self.assertFalse(any(farming.is_clearable_debris(u) for u in world.nearby))
        self.assertFalse(any(farming.needs_tend_talk(u) for u in world.nearby))
        self.assertFalse(any(farming.is_plantable_pit(u) for u in world.nearby))
        self.assertFalse(world.bad_hotbar)

        bare = _FarmWorld()
        bare.add(_unit("farm_plant_tomato", [8], x=1, z=1))
        calls = []

        def boom(x, y=None):
            calls.append((x, y))
            raise AssertionError("dry-run 不应点击")

        import farm_run
        runner = farm_run.FarmRunner(
            read_fn=bare.snapshot, tap_fn=boom, move_skill=object(),
            dry_run=True, log_fn=lambda _t: None, sleep_fn=lambda _s: None,
        )
        planned = runner.harvest()
        self.assertEqual(calls, [])
        self.assertTrue(any(step.get("op") == "tap" for step in runner.trace))
        self.assertTrue(planned.get("ok") or planned.get("code") in ("OK", "BLOCKED", "DRY_RUN"))

    def test_fallback_bag_menu_coords_split_plant_and_equip(self):
        import farm_run
        self.assertEqual(farm_run.FALLBACK_XY["plant"], (2005, 185))
        self.assertEqual(farm_run.FALLBACK_XY["equip"], (2005, 61))
        self.assertEqual(farm_run.FALLBACK_XY["fertilize"], (2005, 185))
        self.assertEqual(farm_run.BAG_ORIGIN, (1591, 216))
        self.assertEqual(farm_run.BAG_STEP, (134, 131))
        self.assertIn("fertilize", farm_run.MODES)

    def test_bag_close_ignores_panel_close_unless_explicit(self):
        import farm_run
        self.assertEqual(farm_run.FALLBACK_XY["bag_close"], (2212, 75))
        self.assertNotIn("bag_close", farm_run.JSON_XY)
        self.assertEqual(_FarmWorld.BAG_CLOSE, farm_run.FALLBACK_XY["bag_close"])
        coords = {
            "panel_close": {"x": 2205, "y": 55, "verified": True},
            "btn_bag": {"x": 2100, "y": 330, "verified": True},
            "btn_interact": {"x": 1970, "y": 845, "verified": True},
        }
        ui = farm_run.resolve_ui(coords)
        self.assertEqual(ui["bag_close"], (2212, 75))
        self.assertEqual(ui["bag_open"], (2100, 330))
        self.assertNotEqual(ui["bag_close"], (2205, 55))
        explicit = dict(coords)
        explicit["bag_close"] = {"x": 2220, "y": 80, "verified": True}
        self.assertEqual(farm_run.resolve_ui(explicit)["bag_close"], (2220, 80))
        explicit["bag_close"] = (2212, 90)
        self.assertEqual(farm_run.resolve_ui(explicit)["bag_close"], (2212, 90))
        runner = farm_run.FarmRunner(coords=coords, log_fn=lambda _t: None)
        self.assertEqual(runner.xy("bag_close"), (2212, 75))

    def test_ensure_hand_lazy_loads_after_open_bag(self):
        import farm_run
        world = _LazyBagWorld()
        world.inventory = {"farm_hoe": 1}
        world.inventory_items = [
            {"prefab": "farm_hoe", "slot": 4, "num": 1, "dur": 12, "left": 12},
        ]
        world.equipped = {"hand": {"prefab": "axe", "dur": 20}}
        self.assertIsNone(farm_run.find_bag_item(
            world.snapshot(units=False, inventory=True), "farm_hoe",
        ))
        runner = _runner(world)
        got = runner.ensure_hand("farm_hoe")
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(world.equipped["hand"]["prefab"], "farm_hoe")
        self.assertIn(_FarmWorld.BAG_OPEN, world.taps)
        self.assertIn((1591 + 4 * 134, 216), world.taps)
        self.assertIn(_FarmWorld.EQUIP, world.taps)
        self.assertIn(_FarmWorld.BAG_CLOSE, world.taps)
        self.assertFalse(world.bad_hotbar)

        empty = _LazyBagWorld()
        empty.equipped = {"hand": {"prefab": "axe", "dur": 20}}
        got = _runner(empty).ensure_hand("farm_hoe")
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "need_hoe")
        self.assertIn(_FarmWorld.BAG_OPEN, empty.taps)
        self.assertIn(_FarmWorld.BAG_CLOSE, empty.taps)

    def test_fertilize_three_types_on_four_tiles(self):
        world = _FarmWorld()
        self._tiles(world)
        world.inventory = {
            "soil_amender_fermented": 4, "compost": 4, "fertilizer": 4,
        }
        world.inventory_items = [
            {"prefab": "soil_amender_fermented", "slot": 0, "num": 4},
            {"prefab": "compost", "slot": 1, "num": 4},
            {"prefab": "fertilizer", "slot": 2, "num": 4},
        ]
        runner = _runner(world)
        got = runner.fertilize()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["code"], "OK")
        self.assertEqual(
            got["details"]["applied"],
            {"formula": 4, "compost": 4, "manure": 4},
        )
        self.assertEqual(got["details"]["tiles"], 4)
        self.assertEqual(got["details"]["missing"], [])
        self.assertEqual(len(world.fertilized), 12)
        prefs = [pref for _x, _z, pref in world.fertilized]
        self.assertEqual(prefs.count("soil_amender_fermented"), 4)
        self.assertEqual(prefs.count("compost"), 4)
        self.assertEqual(prefs.count("fertilizer"), 4)
        self.assertNotIn(_FarmWorld.HOTBAR, world.taps)
        self.assertIn(_FarmWorld.FERTILIZE, world.taps)
        self.assertFalse(any(step.get("kind") == "plant" for step in runner.trace))
        self.assertFalse(world.bad_hotbar)
        self.assertIn((1591, 216), world.taps)
        self.assertIn((1725, 216), world.taps)
        self.assertIn((1859, 216), world.taps)
        self.assertNotIn(_FarmWorld.BAG_CLOSE, world.taps)
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertEqual(len(walks), 4)
        self.assertTrue(all(step.get("arrive") == 0.8 for step in walks))

    def test_fertilize_stackable_compost_with_left_zero(self):
        world = _FarmWorld()
        world.add(_unit("farm_soil_moisture", [], x=10.0, z=10.0))
        world.add({"prefab": None, "actions": [114, 196, 222], "x": 10.0, "z": 10.0})
        world.inventory = {"compost": 20}
        world.inventory_items = [
            {"prefab": "compost", "slot": 1, "num": 20, "left": 0},
        ]
        runner = _runner(
            world, formula_per_tile=0, compost_per_tile=1, manure_per_tile=0,
        )
        got = runner.fertilize()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(
            got["details"]["applied"],
            {"formula": 0, "compost": 1, "manure": 0},
        )
        self.assertEqual(world.inventory_items[0]["left"], 0)
        self.assertEqual(world.inventory_items[0]["num"], 19)
        self.assertEqual(len(world.fertilized), 1)
        self.assertEqual(world.fertilized[0][2], "compost")
        self.assertNotIn(_FarmWorld.BAG_CLOSE, world.taps)
        self.assertNotIn(_FarmWorld.HOTBAR, world.taps)
        self.assertFalse(world.bad_hotbar)

    def test_fertilize_missing_reports_need_fertilizer_and_keeps_going(self):
        world = _FarmWorld()
        self._tiles(world)
        world.inventory = {"compost": 4}
        world.inventory_items = [
            {"prefab": "compost", "slot": 1, "num": 4},
        ]
        logs = []
        got = _runner(world, log_fn=logs.append).fertilize()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "need_fertilizer")
        self.assertEqual(
            got["details"]["applied"],
            {"formula": 0, "compost": 4, "manure": 0},
        )
        self.assertIn("缺催长剂", got["details"]["missing"])
        self.assertIn("缺便便", got["details"]["missing"])
        self.assertTrue(any("缺催长剂" in text for text in logs))
        self.assertTrue(any("缺便便" in text for text in logs))
        self.assertEqual(len(world.fertilized), 4)
        self.assertNotIn(_FarmWorld.HOTBAR, world.taps)
        self.assertFalse(world.bad_hotbar)

    def test_fertilize_poll_succeeds_when_second_read_updates(self):
        world = _FarmWorld()
        world.add(_unit("farm_soil_moisture", [], x=10.0, z=10.0))
        world.add({"prefab": None, "actions": [114, 196, 222], "x": 10.0, "z": 10.0})
        world.inventory = {"compost": 1}
        world.inventory_items = [
            {"prefab": "compost", "slot": 1, "num": 1},
        ]
        world.fert_delay_reads = 1
        sleeps = []
        runner = _runner(
            world, sleep_fn=sleeps.append, settle_s=0.45,
            formula_per_tile=0, compost_per_tile=1, manure_per_tile=0,
        )
        got = runner.fertilize()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(
            got["details"]["applied"],
            {"formula": 0, "compost": 1, "manure": 0},
        )
        self.assertEqual(len(world.fertilized), 1)
        self.assertTrue(sleeps)

    def test_till_stops_when_memory_does_not_grow(self):
        world = _FarmWorld()
        world.add(_unit("farm_soil_moisture", [], x=10.0, z=10.0))
        world.add({"prefab": None, "actions": [114, 196, 222], "x": 10.0, "z": 10.0})
        world.equipped = {"hand": {"prefab": "farm_hoe", "dur": 20}}

        def no_grow(x, y=None):
            world.taps.append((int(x), int(y) if y is not None else 0))

        class _Move(object):
            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=10, **kwargs):
                z = target[2] if len(target) > 2 else target[1]
                world.position = [float(target[0]), 0.0, float(z)]
                return {"arrived": True, "dist": 0.0}

        import farm_run
        runner = farm_run.FarmRunner(
            read_fn=world.snapshot, tap_fn=no_grow, move_skill=_Move(),
            log_fn=lambda _t: None, sleep_fn=lambda _s: None,
        )
        got = runner.till()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "TILL_STALLED")
        tool_taps = [xy for xy in world.taps if xy == _FarmWorld.TOOL]
        self.assertGreaterEqual(len(tool_taps), 1)
        self.assertLessEqual(len(tool_taps), 4)


class TransplantPlanTests(unittest.TestCase):
    def test_dug_and_source_kinds_share_berry_quota(self):
        self.assertEqual(farming.TRANSPLANT_TARGET_QUOTA, {
            "dug_grass": 40, "dug_sapling": 40, "dug_berrybush": 40,
        })
        self.assertEqual(farming.transplant_dug_kind("dug_grass"), "dug_grass")
        self.assertEqual(farming.transplant_dug_kind("dug_sapling"), "dug_sapling")
        for pref in ("dug_berrybush", "dug_berrybush2", "dug_berrybush_juicy"):
            self.assertEqual(farming.transplant_dug_kind(pref), "dug_berrybush", pref)
        self.assertIsNone(farming.transplant_dug_kind("grass"))
        self.assertIsNone(farming.transplant_dug_kind("cutgrass"))
        self.assertEqual(farming.transplant_source_kind("grass"), "dug_grass")
        self.assertEqual(farming.transplant_source_kind("grass1"), "dug_grass")
        self.assertEqual(farming.transplant_source_kind("sapling"), "dug_sapling")
        self.assertEqual(farming.transplant_source_kind("sapling1"), "dug_sapling")
        self.assertEqual(farming.transplant_source_kind("sapling_moon"), "dug_sapling")
        for pref in ("berrybush", "berrybush1", "berrybush2", "berrybush_juicy"):
            self.assertEqual(farming.transplant_source_kind(pref), "dug_berrybush", pref)
        self.assertIsNone(farming.transplant_source_kind("dug_grass"))
        self.assertIsNone(farming.transplant_source_kind("dug_sapling"))
        self.assertIsNone(farming.transplant_source_kind("dug_berrybush2"))
        self.assertIsNone(farming.transplant_source_kind("cutgrass"))
        self.assertIsNone(farming.transplant_source_kind("twigs"))
        self.assertIsNone(farming.transplant_source_kind("grassgekko"))
        self.assertIsNone(farming.transplant_source_kind("grassgekko_adult"))
        self.assertIsNone(farming.transplant_source_kind("broken_grass04"))
        self.assertIsNone(farming.transplant_source_kind("withered_grass"))
        self.assertTrue(farming.is_transplant_source(_unit("grass1", [11])))
        self.assertFalse(farming.is_transplant_source(_unit("grassgekko", [11])))
        self.assertFalse(farming.is_transplant_source(_unit("broken_grass04", [11])))

    def test_grid_is_40_snake_and_filters_obstacles(self):
        grid = farming.plan_transplant_grid((0, 0), rows=5, cols=8, spacing=1.5)
        self.assertEqual(len(grid), 40)
        order = [(p["row"], p["col"]) for p in grid]
        self.assertEqual(order[:8], [(0, c) for c in range(8)])
        self.assertEqual(order[8:16], [(1, c) for c in range(7, -1, -1)])
        self.assertEqual(order[16:24], [(2, c) for c in range(8)])
        self.assertAlmostEqual(grid[0]["x"], 0.0)
        self.assertAlmostEqual(grid[0]["z"], 0.0)
        self.assertAlmostEqual(grid[1]["x"], 1.5)
        self.assertEqual(grid[8]["col"], 7)
        self.assertAlmostEqual(grid[8]["x"], 10.5)
        self.assertAlmostEqual(grid[8]["z"], 1.5)
        self.assertTrue(all(p["blocked"] is False for p in grid))

        blocked = farming.plan_transplant_grid(
            (0, 0), rows=5, cols=8, spacing=1.5,
            obstacles=[{"x": 1.5, "z": 0.0, "prefab": "evergreen"}],
            obstacle_radius=1.15,
        )
        self.assertEqual(len(blocked), 40)
        hit = [p for p in blocked if p["row"] == 0 and p["col"] == 1]
        self.assertEqual(len(hit), 1)
        self.assertTrue(hit[0]["blocked"])
        origin = next(p for p in blocked if p["row"] == 0 and p["col"] == 0)
        self.assertFalse(origin["blocked"])
        skipped = farming.plan_transplant_grid(
            (0, 0), rows=5, cols=8, spacing=1.5,
            obstacles=[{"x": 1.5, "z": 0.0}], obstacle_radius=1.15,
            skip_blocked=True,
        )
        self.assertLess(len(skipped), 40)
        self.assertTrue(all(not p["blocked"] for p in skipped))
        self.assertFalse(any(p["row"] == 0 and p["col"] == 1 for p in skipped))

    def test_three_zones_keep_a_channel(self):
        zones = farming.plan_three_transplant_zones(
            (0, 0), rows=5, cols=8, spacing=1.5, zone_gap=3.0,
        )
        self.assertEqual(set(zones), {"dug_sapling", "dug_grass", "dug_berrybush"})
        self.assertTrue(all(len(zones[k]) == 40 for k in zones))
        pts = [
            (round(p["x"], 4), round(p["z"], 4))
            for rows in zones.values() for p in rows
        ]
        self.assertEqual(len(pts), 120)
        self.assertEqual(len(set(pts)), 120)
        sap_max = max(p["x"] for p in zones["dug_sapling"])
        grass_min = min(p["x"] for p in zones["dug_grass"])
        grass_max = max(p["x"] for p in zones["dug_grass"])
        berry_min = min(p["x"] for p in zones["dug_berrybush"])
        self.assertAlmostEqual(grass_min - sap_max, 3.0)
        self.assertAlmostEqual(berry_min - grass_max, 3.0)
        self.assertAlmostEqual(zones["dug_grass"][0]["x"], 7 * 1.5 + 3.0)
        self.assertEqual(zones["dug_grass"][0]["kind"], "dug_grass")
        self.assertAlmostEqual(
            min(p["z"] for p in zones["dug_sapling"]),
            min(p["z"] for p in zones["dug_grass"]),
        )

        vertical = farming.plan_three_transplant_zones((0, 0), layout="vertical")
        sap_max_z = max(p["z"] for p in vertical["dug_sapling"])
        grass_min_z = min(p["z"] for p in vertical["dug_grass"])
        self.assertAlmostEqual(grass_min_z - sap_max_z, 3.0)
        self.assertAlmostEqual(
            min(p["x"] for p in vertical["dug_sapling"]),
            min(p["x"] for p in vertical["dug_grass"]),
        )
        vpts = [
            (round(p["x"], 4), round(p["z"], 4))
            for rows in vertical.values() for p in rows
        ]
        self.assertEqual(len(vpts), len(set(vpts)))


class _SeedGhostWorld(_FarmWorld):
    """点栽种会扣种子，但土坑不变。用来卡住连点。"""

    def _menu(self, xy=None):
        if xy == self.PLANT:
            item = self._item(self.selected_slot)
            if item is None:
                return
            pref = item.get("prefab")
            if str(pref or "").endswith("_seeds") or pref == "seeds":
                item["num"] = max(0, int(item.get("num") or 0) - 1)
                self.inventory[pref] = max(0, int(self.inventory.get(pref) or 0) - 1)
                self.bag_open = False
                self.selected_slot = None
                return
        return _FarmWorld._menu(self, xy)


class FarmExperienceTests(unittest.TestCase):
    def test_bucket_uses_y85_formula_and_compost_stay_y185(self):
        import farm_run
        self.assertEqual(farm_run.FALLBACK_XY["fertilize_bucket"], (2005, 85))
        self.assertEqual(farm_run.FALLBACK_XY["fertilize"], (2005, 185))
        world = _FarmWorld()
        world.add(_unit("farm_soil_moisture", [], x=10.0, z=10.0))
        world.add({"prefab": None, "actions": [114, 196, 222], "x": 10.0, "z": 10.0})
        world.inventory = {
            "soil_amender_fermented": 1, "compost": 1, "fertilizer": 1,
        }
        world.inventory_items = [
            {"prefab": "soil_amender_fermented", "slot": 0, "num": 1},
            {"prefab": "compost", "slot": 1, "num": 1},
            {"prefab": "fertilizer", "slot": 2, "num": 1, "dur": 8, "left": 8},
        ]
        got = _runner(world).fertilize()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["applied"], {"formula": 1, "compost": 1, "manure": 1})
        self.assertEqual(world.taps[world.taps.index((1591, 216)) + 1], (2005, 185))
        self.assertEqual(world.taps[world.taps.index((1725, 216)) + 1], (2005, 185))
        self.assertEqual(world.taps[world.taps.index((1859, 216)) + 1], (2005, 85))
        self.assertEqual(world.inventory_items[2]["dur"], 7)
        self.assertFalse(world.bad_hotbar)

    def test_plant_retry_stops_when_seed_already_spent(self):
        world = _SeedGhostWorld()
        world.add({"prefab": None, "actions": [223, 329], "x": 0.0, "z": 0.0})
        world.inventory = {"dragonfruit_seeds": 4}
        world.inventory_items = [{"prefab": "dragonfruit_seeds", "slot": 3, "num": 4}]
        got = _runner(world).plant()
        # 种子扣了就不能再点，但内存里坑还是空的，整田审计必须拦住。
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "ROW_MISMATCH")
        self.assertEqual(got["details"]["planted"], 1)
        self.assertEqual(len(got["details"]["row_audit"]["missing"]), 1)
        self.assertEqual(world.taps.count(_FarmWorld.PLANT), 1)
        self.assertEqual(world.inventory["dragonfruit_seeds"], 3)
        self.assertEqual(world.inventory_items[0]["num"], 3)

    def test_watch_parser_and_dry_run_is_one_pass(self):
        import farm_run
        args = farm_run.build_parser().parse_args(
            ["--mode", "watch", "--interval", "12", "--max-wait", "90"],
        )
        self.assertEqual(args.mode, "watch")
        self.assertEqual(args.interval, 12.0)
        self.assertEqual(args.max_wait, 90.0)
        self.assertIn("watch", farm_run.MODES)
        world = _FarmWorld()
        world.add(_unit("farm_plant_tomato", [273], x=1.0, z=0.0))
        sleeps = []

        def boom(x, y=None):
            raise AssertionError("dry-run 不应点击")

        runner = farm_run.FarmRunner(
            read_fn=world.snapshot, tap_fn=boom, move_skill=object(),
            dry_run=True, log_fn=lambda _t: None, sleep_fn=sleeps.append,
            interval=45, max_wait=3600,
        )
        got = runner.watch()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["code"], "WATCHING")
        self.assertEqual(sleeps, [])
        self.assertEqual(got["details"]["tend"], 1)

    def test_watch_tends_then_harvests_when_mature(self):
        world = _FarmWorld()
        world.add(_unit("farm_plant_tomato", [273], x=1.0, z=0.0))
        world.add(_unit("farm_plant_dragonfruit_build", [273], x=3.0, z=0.0))
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            for unit in world.nearby:
                pref = str(unit.get("prefab") or "")
                if pref.startswith("farm_plant_") and 273 not in (unit.get("actions") or []):
                    unit["actions"] = [8]

        got = _runner(world, sleep_fn=sleep, interval=1, max_wait=10).watch()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["code"], "HARVESTED")
        self.assertEqual(got["details"]["tended"], 2)
        self.assertGreaterEqual(got["details"]["harvested"], 2)
        self.assertEqual(sleeps, [1.0])
        self.assertFalse(any(273 in (u.get("actions") or []) for u in world.nearby))
        self.assertFalse(any(
            farming.is_farm_plant(u) and 8 in (u.get("actions") or []) for u in world.nearby
        ))
        self.assertIn(_FarmWorld.INTERACT, world.taps)

    def test_watch_waits_out_partial_mature_and_harvests_at_thirty(self):
        world = _FarmWorld()
        world.add(_unit("farm_plant_tomato", [8], x=1.0, z=0.0))
        world.add(_unit("farm_plant_tomato", [], x=4.0, z=0.0))
        waiting = _runner(world, interval=45, max_wait=0).watch()
        self.assertEqual(waiting["code"], "TIMEOUT")
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)

        ripe = _FarmWorld()
        for i in range(30):
            ripe.add(_unit("farm_plant_tomato", [8], x=float(i * 3), z=0.0))
        ripe.add(_unit("farm_plant_tomato", [], x=0.0, z=8.0))
        got = _runner(ripe, interval=45, max_wait=5).watch()
        self.assertEqual(got["code"], "HARVESTED")
        self.assertGreaterEqual(got["details"]["harvested"], 30)

    def test_watch_waters_on_stage_and_stops_before_harvest(self):
        import farm_run
        args = farm_run.build_parser().parse_args(
            ["--mode", "watch", "--stop-before-harvest", "--water-on-stage"],
        )
        self.assertEqual(args.mode, "watch")
        self.assertTrue(args.stop_before_harvest)
        self.assertTrue(args.water_on_stage)
        bare_args = farm_run.build_parser().parse_args([])
        self.assertFalse(bare_args.stop_before_harvest)
        self.assertFalse(bare_args.water_on_stage)
        bare = farm_run.FarmRunner(log_fn=lambda _t: None)
        self.assertFalse(bare.stop_before_harvest)
        self.assertFalse(bare.water_on_stage)
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "farm_run.py")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("stop_before_harvest=args.stop_before_harvest", text)
        self.assertIn("water_on_stage=args.water_on_stage", text)

        world = _FarmWorld()
        for i in range(6):
            world.add(_unit(
                "farm_plant_tomato", [farming.ACTION_TEND_PLANT], x=float(i * 3), z=0.0,
            ))
        world.add(_unit(
            "farm_plant_tomato", [farming.ACTION_HAMMER], x=0.0, z=6.0,
        ))
        world.add(_unit("farm_soil_moisture", [], x=40.0, z=40.0))
        world.equipped = {"hand": {"prefab": "wateringcan", "dur": 80, "left": 80}}
        world.inventory = {"wateringcan": 1}
        waters = []
        harvests = []

        def sleep(seconds):
            for unit in world.nearby:
                acts = list(unit.get("actions") or [])
                pref = str(unit.get("prefab") or "")
                if not pref.startswith("farm_plant_"):
                    continue
                if farming.ACTION_TEND_PLANT in acts or farming.ACTION_HAMMER in acts:
                    continue
                unit["actions"] = [farming.ACTION_PICK]

        runner = _runner(
            world, sleep_fn=sleep, interval=1, max_wait=5,
            stop_before_harvest=True, water_on_stage=True,
        )
        real_water = runner.water
        real_harvest = runner.harvest

        def water():
            waters.append(1)
            return real_water()

        def harvest():
            harvests.append(1)
            return real_harvest()

        runner.water = water
        runner.harvest = harvest
        got = runner.watch()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["code"], "MATURE_READY")
        details = got["details"]
        for key in ("mature", "giant", "plants", "tended", "elapsed", "rounds"):
            self.assertIn(key, details)
        self.assertEqual(details["giant"], 1)
        self.assertEqual(details["mature"], 6)
        self.assertEqual(details["plants"], 7)
        self.assertEqual(details["mature"] + details["giant"], details["plants"])
        self.assertEqual(details["tended"], 6)
        self.assertGreaterEqual(len(waters), 1)
        self.assertEqual(harvests, [])
        self.assertTrue(world.watered)
        self.assertIn(_FarmWorld.TOOL, world.taps)
        self.assertTrue(any(
            farming.ACTION_PICK in (u.get("actions") or []) for u in world.nearby
        ))
        self.assertTrue(any(
            farming.ACTION_HAMMER in (u.get("actions") or []) for u in world.nearby
        ))
        self.assertFalse(any(farming.is_farm_drop(u) for u in world.nearby))

        quiet = _FarmWorld()
        for i in range(5):
            quiet.add(_unit(
                "farm_plant_tomato", [farming.ACTION_TEND_PLANT], x=float(i * 3), z=0.0,
            ))
        quiet.add(_unit("farm_soil_moisture", [], x=40.0, z=40.0))
        quiet.equipped = {"hand": {"prefab": "wateringcan", "dur": 80, "left": 80}}
        quiet.inventory = {"wateringcan": 1}
        skipped = []

        def quiet_sleep(_seconds):
            for unit in quiet.nearby:
                acts = list(unit.get("actions") or [])
                pref = str(unit.get("prefab") or "")
                if pref.startswith("farm_plant_") and farming.ACTION_TEND_PLANT not in acts:
                    unit["actions"] = [farming.ACTION_PICK]

        quiet_runner = _runner(
            quiet, sleep_fn=quiet_sleep, interval=1, max_wait=5,
            stop_before_harvest=True, water_on_stage=True,
        )
        real_quiet_water = quiet_runner.water

        def quiet_water():
            skipped.append(1)
            return real_quiet_water()

        quiet_runner.water = quiet_water
        held = quiet_runner.watch()
        self.assertEqual(held["code"], "MATURE_READY")
        self.assertEqual(skipped, [])
        self.assertEqual(quiet.watered, [])


class _TransplantWorld(_FarmWorld):
    PICKUP = (1955, 828)
    PLACE = (2005, 150)
    CONFIRM = (1272, 745)
    # 移植路径便便桶施肥是 (2005, 65)。农田兜底仍是父类的 (2005, 85)。
    FERTILIZE_BUCKET = (2005, 65)

    def __init__(self):
        super(_TransplantWorld, self).__init__()
        self.free_slots = 8
        self.hostiles = []
        self.warehouse = {}
        self.hp = 150
        self.scene = "home"
        self.pending_place = False

    def snapshot(self, units=True, inventory=False):
        out = super(_TransplantWorld, self).snapshot(units=units, inventory=inventory)
        out["scene_kind"] = self.scene
        out["bag_free_slots"] = self.free_slots
        out["hostiles"] = [dict(row) for row in self.hostiles]
        out["warehouse"] = dict(self.warehouse)
        out["hp"] = self.hp
        return out

    def tap(self, x, y=None):
        if y is None and isinstance(x, (list, tuple)):
            x, y = x[0], x[1]
        xy = (int(x), int(y))
        if xy == self.PICKUP:
            self.taps.append(xy)
            self._pickup_one()
            return
        if xy == self.PLACE and self.bag_open:
            self.taps.append(xy)
            self.pending_place = True
            return
        if xy == self.CONFIRM and self.pending_place:
            self.taps.append(xy)
            self._deploy()
            return
        super(_TransplantWorld, self).tap(x, y)

    def _tool(self):
        hand = (self.equipped.get("hand") or {}) if isinstance(self.equipped, dict) else {}
        if hand.get("prefab") == "shovel":
            src = self._near(lambda u: farming.is_transplant_source(u), 1.6)
            if src is not None:
                self._uproot(src, hand)
                return
        super(_TransplantWorld, self)._tool()

    def _uproot(self, src, hand):
        pref = str(src.get("prefab") or "")
        dug = {
            "grass": "dug_grass",
            "sapling": "dug_sapling",
            "sapling_moon": "dug_sapling",
            "berrybush": "dug_berrybush",
            "berrybush2": "dug_berrybush2",
            "berrybush_juicy": "dug_berrybush_juicy",
        }.get(pref)
        # 真机：grass1 铲掉后地上仍叫 grass1，拾取进包才变成 dug_grass。
        ground_pref = None
        if dug is None:
            kind = farming.transplant_source_kind(pref)
            if kind:
                ground_pref = pref
                dug = kind
        if dug is None and pref.startswith("sapling"):
            dug = "dug_sapling"
        if dug is None and pref.startswith("berrybush"):
            dug = "dug_berrybush"
        if dug is None and (pref == "grass" or pref.startswith("grass_")):
            dug = "dug_grass"
        byproduct = {
            "dug_grass": "cutgrass",
            "dug_sapling": "twigs",
            "dug_berrybush": "berries",
            "dug_berrybush2": "berries",
            "dug_berrybush_juicy": "berries_juicy",
        }.get(dug)
        if src in self.nearby:
            self.nearby.remove(src)
        drop_pref = ground_pref or dug
        if drop_pref:
            self.add({"prefab": drop_pref, "actions": [9], "x": src.get("x"), "z": src.get("z")})
        if byproduct:
            self.add({"prefab": byproduct, "actions": [9], "x": src.get("x"), "z": src.get("z")})
        if hand.get("dur") is not None:
            hand["dur"] = max(0, hand["dur"] - 1)

    def _pickup_one(self):
        drop = self._near(lambda u: 9 in (u.get("actions") or []), 2.5)
        if drop is None or drop not in self.nearby:
            return
        pref = drop.get("prefab")
        self.nearby.remove(drop)
        if not pref:
            return
        kind = farming.transplant_source_kind(pref)
        if kind:
            pref = kind
        self.inventory[pref] = int(self.inventory.get(pref) or 0) + 1

    def _deploy(self):
        item = self._item(self.selected_slot)
        self.pending_place = False
        self.bag_open = False
        self.selected_slot = None
        if item is None:
            return
        pref = item.get("prefab")
        kind = farming.transplant_dug_kind(pref)
        if not kind:
            return
        source = {
            "dug_grass": "grass",
            "dug_sapling": "sapling",
            "dug_berrybush": "berrybush",
            "dug_berrybush2": "berrybush2",
            "dug_berrybush_juicy": "berrybush_juicy",
        }.get(pref) or {
            "dug_grass": "grass", "dug_sapling": "sapling", "dug_berrybush": "berrybush",
        }.get(kind)
        item["num"] = max(0, int(item.get("num") or 0) - 1)
        self.inventory[pref] = max(0, int(self.inventory.get(pref) or 0) - 1)
        self.add({
            "prefab": source, "actions": [],
            "x": self.position[0], "z": self.position[2],
        })

    def _commit_fertilizer(self, item, pref):
        super(_TransplantWorld, self)._commit_fertilizer(item, pref)
        barren = self._near(lambda u: farming.is_barren_transplant(u), 1.6)
        if barren is not None:
            barren["actions"] = [a for a in (barren.get("actions") or []) if int(a) != 50]


def _give(world, prefab, num, slot, **extra):
    world.inventory[prefab] = int(world.inventory.get(prefab) or 0) + num
    row = {"prefab": prefab, "slot": slot, "num": num}
    row.update(extra)
    world.inventory_items.append(row)


def _transplant_runner(world, **opts):
    import transplant_run
    opts.setdefault("sleep_fn", lambda _s: None)
    opts.setdefault("log_fn", lambda _t: None)
    opts.setdefault("max_steps", 30)
    move = type("Move", (), {})()

    def walk_to(pos_fn, target, arrive_dist=0.9, max_steps=10, **kwargs):
        z = target[2] if len(target) > 2 else target[1]
        world.position = [float(target[0]), 0.0, float(z)]
        return {"arrived": True, "dist": 0.0}

    move.walk_to = walk_to
    return transplant_run.TransplantRunner(
        read_fn=world.snapshot, tap_fn=world.tap, move_skill=move, **opts,
    )


class TransplantRunTests(unittest.TestCase):
    def test_source_is_memory_only(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "transplant_run.py")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        for banned in ("screencap", "locate_tpl", "hud_locator", "cv2", "pytesseract", "grab_fn"):
            self.assertNotIn(banned, text, banned)
        self.assertIn("allow_discover=False", text)
        self.assertIn("sandbox_forage_safe", text)

    def test_parser_defaults(self):
        import transplant_run
        args = transplant_run.build_parser().parse_args([])
        self.assertEqual(args.mode, "status")
        self.assertEqual(args.target_grass, 40)
        self.assertEqual(args.target_sapling, 40)
        self.assertEqual(args.target_berry, 40)
        self.assertEqual(args.zone, "all")
        self.assertEqual(args.origin, "-24.0,-4.0")
        self.assertEqual(args.rows, 5)
        self.assertEqual(args.cols, 8)
        self.assertEqual(args.spacing, 1.5)
        self.assertEqual(args.zone_gap, 3.0)
        self.assertEqual(args.max_steps, 60)
        self.assertEqual(args.place, "2005,150")
        self.assertEqual(args.confirm, "1272,745")
        self.assertEqual(transplant_run.PICKUP_XY, (1955, 828))
        self.assertEqual(transplant_run.PLACE_XY, (2005, 150))
        self.assertEqual(transplant_run.CONFIRM_XY, (1272, 745))
        self.assertEqual(transplant_run.CANCEL_XY, (1130, 745))
        self.assertEqual(transplant_run.FERTILIZE_BUCKET_XY, (2005, 65))
        self.assertEqual(transplant_run.TRANSPLANT_GRID_STEP, {
            "grass": 1.0, "sapling": 1.0, "berrybush": 2.0,
        })

    def test_status_sums_bag_warehouse_and_planted(self):
        world = _TransplantWorld()
        world.inventory = {
            "dug_grass": 10, "dug_berrybush_juicy": 2,
            "shovel": 1, "poop": 3, "fertilizer": 1,
        }
        world.warehouse = {"dug_grass": 5, "dug_berrybush2": 4, "dug_sapling": 1}
        world.add(_unit("grass", [], x=1, z=1))
        world.add(_unit("sapling", [], x=2, z=1))
        world.add(_unit("berrybush", [], x=3, z=1))
        got = _transplant_runner(world).status()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["bag"]["dug_grass"], 10)
        self.assertEqual(got["details"]["warehouse"]["dug_grass"], 5)
        self.assertEqual(got["details"]["total"]["dug_grass"], 15)
        self.assertEqual(got["details"]["gap"]["dug_grass"], 25)
        self.assertEqual(got["details"]["total"]["dug_berrybush"], 6)
        self.assertEqual(got["details"]["gap"]["dug_berrybush"], 34)
        self.assertEqual(got["details"]["total"]["dug_sapling"], 1)
        self.assertEqual(got["details"]["gap"]["dug_sapling"], 39)
        self.assertEqual(got["details"]["planted"], {
            "dug_grass": 1, "dug_sapling": 1, "dug_berrybush": 1,
        })
        self.assertEqual(got["details"]["stock"]["shovel"], 1)
        self.assertEqual(got["details"]["stock"]["poop"], 3)
        self.assertEqual(got["details"]["stock"]["fertilizer"], 1)
        self.assertEqual(world.taps, [])

    def _sandbox(self, world):
        world.scene = "sandbox"
        world.hp = 150
        world.free_slots = 8
        _give(world, "shovel", 1, 0, dur=20, left=20)

    def test_dig_stops_at_forty_and_picks_drops(self):
        import transplant_run
        world = _TransplantWorld()
        self._sandbox(world)
        world.inventory.update({
            "dug_grass": 39, "dug_sapling": 40, "dug_berrybush": 40,
        })
        world.add(_unit("grass", [11], x=1.0, z=0.0))
        world.add(_unit("grass", [11], x=8.0, z=0.0))
        got = _transplant_runner(world).dig()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["code"], "QUOTA_MET")
        self.assertEqual(world.inventory["dug_grass"], 40)
        self.assertGreaterEqual(world.inventory.get("cutgrass", 0), 1)
        grasses = [u for u in world.nearby if u.get("prefab") == "grass"]
        self.assertEqual(len(grasses), 1)
        self.assertIn(transplant_run.PICKUP_XY, world.taps)
        self.assertIn(_FarmWorld.TOOL, world.taps)
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)
        self.assertEqual(world.taps.count(_FarmWorld.TOOL), 1)

    def test_dig_grass1_picks_ground_drop_still_named_grass1(self):
        import transplant_run
        world = _TransplantWorld()
        self._sandbox(world)
        world.inventory.update({
            "dug_grass": 39, "dug_sapling": 40, "dug_berrybush": 40,
        })
        world.add(_unit("grass1", [11], x=1.0, z=0.0))
        self.assertTrue(transplant_run.is_ground_drop("grass1"))
        self.assertTrue(transplant_run.is_ground_drop("sapling1"))
        self.assertTrue(transplant_run.is_ground_drop("berrybush1"))
        self.assertFalse(transplant_run.is_ground_drop("grassgekko"))
        self.assertFalse(transplant_run.is_ground_drop("broken_grass04"))
        got = _transplant_runner(world).dig()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["code"], "QUOTA_MET")
        self.assertEqual(world.inventory.get("dug_grass"), 40)
        self.assertFalse(any(
            u.get("prefab") == "grass1" and 9 in (u.get("actions") or [])
            for u in world.nearby
        ))
        self.assertFalse(any(farming.is_transplant_source(u) for u in world.nearby))
        self.assertIn(transplant_run.PICKUP_XY, world.taps)
        self.assertIn(_FarmWorld.TOOL, world.taps)
        self.assertNotIn(_FarmWorld.INTERACT, world.taps)

    def test_dig_refreshes_bag_every_n_successful_plants(self):
        import transplant_run
        bare = transplant_run.TransplantRunner()
        self.assertEqual(bare.refresh_bag_every, 8)
        world = _TransplantWorld()
        self._sandbox(world)
        for i in range(8):
            world.add(_unit("grass", [11], x=1.0 + i * 3.0, z=0.0))
        runner = _transplant_runner(
            world, max_steps=8, refresh_bag_every=8,
            target_grass=40, target_sapling=0, target_berry=0,
        )
        got = runner.dig()
        self.assertEqual(got["details"]["dug"]["dug_grass"], 8)
        kinds = [step.get("kind") for step in runner.trace if step.get("op") == "tap"]
        digs = [i for i, kind in enumerate(kinds) if kind == "dig"]
        opens = [i for i, kind in enumerate(kinds) if kind == "bag_open"]
        self.assertGreaterEqual(len(digs), 8)
        self.assertTrue(any(i > digs[7] for i in opens))
        self.assertIn(_FarmWorld.BAG_CLOSE, world.taps)

        dry = _TransplantWorld()
        self._sandbox(dry)
        dry.equipped = {"hand": {"prefab": "shovel", "dur": 20, "left": 20}}
        for i in range(8):
            dry.add(_unit("grass", [11], x=1.0 + i * 3.0, z=0.0))
        dry_runner = _transplant_runner(
            dry, dry_run=True, max_steps=8, refresh_bag_every=1,
            target_grass=40, target_sapling=0, target_berry=0,
        )
        dry_runner.dig()
        self.assertEqual(dry.taps, [])
        dry_kinds = [step.get("kind") for step in dry_runner.trace if step.get("op") == "tap"]
        self.assertIn("dig", dry_kinds)
        self.assertNotIn("bag_open", dry_kinds)

    def test_dig_trace_pickup_after_tool_and_skips_full_kind(self):
        world = _TransplantWorld()
        self._sandbox(world)
        world.inventory.update({"dug_sapling": 0, "dug_berrybush": 40})
        world.warehouse = {"dug_grass": 10, "dug_berrybush2": 20, "dug_berrybush_juicy": 20}
        world.inventory["dug_grass"] = 30
        world.add(_unit("grass", [11], x=1.0, z=0.0))
        world.add(_unit("sapling", [11], x=6.0, z=0.0))
        runner = _transplant_runner(
            world, target_grass=40, target_sapling=1, target_berry=40,
        )
        got = runner.dig()
        self.assertEqual(got["code"], "QUOTA_MET", got["reason"])
        self.assertTrue(any(u.get("prefab") == "grass" for u in world.nearby))
        self.assertFalse(any(u.get("prefab") == "sapling" for u in world.nearby))
        self.assertEqual(world.inventory.get("dug_sapling"), 1)
        self.assertGreaterEqual(world.inventory.get("twigs", 0), 1)
        kinds = [step.get("kind") for step in runner.trace if step.get("op") == "tap"]
        self.assertLess(kinds.index("dig"), kinds.index("pickup"))
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertTrue(any(abs(step.get("arrive") - 1.1) < 1e-6 for step in walks))
        self.assertFalse(world.bad_hotbar)

    def test_dig_picks_poop_stops_for_enemy_bag_and_shovel(self):
        import transplant_run
        world = _TransplantWorld()
        self._sandbox(world)
        world.inventory.update({"dug_grass": 40, "dug_berrybush": 40})
        world.add(_unit("poop", [9], x=1.5, z=0.0))
        world.add(_unit("sapling", [11], x=6.0, z=0.0))
        got = _transplant_runner(
            world, target_grass=40, target_sapling=1, target_berry=40,
        ).dig()
        self.assertEqual(got["code"], "QUOTA_MET", got["reason"])
        self.assertGreaterEqual(world.inventory.get("poop", 0), 1)
        self.assertEqual(world.inventory.get("dug_sapling"), 1)
        self.assertFalse(any(u.get("prefab") == "poop" for u in world.nearby))
        self.assertLess(world.taps.index(_FarmWorld.EQUIP), world.taps.index(transplant_run.PICKUP_XY))
        self.assertLess(world.taps.index(transplant_run.PICKUP_XY), world.taps.index(_FarmWorld.TOOL))

        enemy = _TransplantWorld()
        self._sandbox(enemy)
        enemy.hostiles = [_unit("hound", [], dist=1.5)]
        enemy.add(_unit("sapling", [11], x=2.0, z=0.0))
        stopped = _transplant_runner(enemy).dig()
        self.assertEqual(stopped["code"], "UNSAFE")
        self.assertEqual(enemy.taps, [])
        self.assertTrue(any(u.get("prefab") == "sapling" for u in enemy.nearby))

        hurt = _TransplantWorld()
        self._sandbox(hurt)
        hurt.hp = 40
        hurt.add(_unit("sapling", [11], x=2.0, z=0.0))
        low = _transplant_runner(hurt).dig()
        self.assertEqual(low["code"], "UNSAFE")
        self.assertNotIn(_FarmWorld.TOOL, hurt.taps)

        full = _TransplantWorld()
        self._sandbox(full)
        full.free_slots = 1
        full.add(_unit("sapling", [11], x=2.0, z=0.0))
        packed = _transplant_runner(full).dig()
        self.assertEqual(packed["code"], "BAG_FULL")
        self.assertNotIn(_FarmWorld.TOOL, full.taps)

        bare = _TransplantWorld()
        bare.scene = "sandbox"
        bare.free_slots = 8
        bare.hp = 150
        bare.add(_unit("sapling", [11], x=2.0, z=0.0))
        missing = _transplant_runner(bare).dig()
        self.assertEqual(missing["code"], "need_shovel")
        self.assertNotIn(_FarmWorld.TOOL, bare.taps)

    def test_plant_grid_snake_skips_occupied_and_blocked(self):
        import transplant_run
        world = _TransplantWorld()
        _give(world, "dug_grass", 4, 1)
        runner = _transplant_runner(
            world, origin=(0.0, 0.0), rows=2, cols=2, spacing=1.5,
            zone_gap=3.0, zone="grass", max_steps=10,
        )
        got = runner.plant_grid()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["planted"], 4)
        self.assertEqual(got["details"]["remaining"], 0)
        self.assertEqual(world.inventory["dug_grass"], 0)
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        expect = [(4.5, 0.0), (6.0, 0.0), (6.0, 1.5), (4.5, 1.5)]
        self.assertEqual(len(walks), 4)
        for step, (x, z) in zip(walks, expect):
            self.assertAlmostEqual(step["x"], x)
            self.assertAlmostEqual(step["z"], z)
            self.assertAlmostEqual(step["arrive"], 0.35)
        self.assertEqual(world.taps.count(transplant_run.PLACE_XY), 4)
        self.assertEqual(world.taps.count(transplant_run.CONFIRM_XY), 4)
        self.assertNotIn((2005, 185), world.taps)
        self.assertFalse(world.bad_hotbar)
        self.assertEqual(len([u for u in world.nearby if u.get("prefab") == "grass"]), 4)

        occupied = _TransplantWorld()
        _give(occupied, "dug_grass", 4, 1)
        occupied.add(_unit("grass", [], x=4.5, z=0.0))
        runner = _transplant_runner(
            occupied, origin=(0.0, 0.0), rows=2, cols=2, spacing=1.5,
            zone_gap=3.0, zone="grass", max_steps=10,
        )
        got = runner.plant_grid()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["planted"], 3)
        self.assertEqual(got["details"]["skipped"], 1)
        self.assertEqual(got["details"]["remaining"], 0)
        self.assertEqual(occupied.inventory["dug_grass"], 1)
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertFalse(any(
            abs(step["x"] - 4.5) < 0.01 and abs(step["z"] - 0.0) < 0.01 for step in walks
        ))
        at_origin = [
            u for u in occupied.nearby
            if u.get("prefab") == "grass" and abs(u["x"] - 4.5) < 0.01 and abs(u["z"]) < 0.01
        ]
        self.assertEqual(len(at_origin), 1)

        blocked = _TransplantWorld()
        _give(blocked, "dug_grass", 4, 1)
        blocked.add(_unit("evergreen", [], x=6.0, z=0.0))
        runner = _transplant_runner(
            blocked, origin=(0.0, 0.0), rows=2, cols=2, spacing=1.5,
            zone_gap=3.0, zone="grass", max_steps=10,
        )
        got = runner.plant_grid()
        self.assertEqual(got["details"]["planted"], 3)
        self.assertEqual(got["details"]["skipped"], 1)
        self.assertFalse(any(
            u.get("prefab") == "grass" and abs(u.get("x") - 6.0) < 0.01 and abs(u.get("z") or 0) < 0.01
            for u in blocked.nearby
        ))

        short = _TransplantWorld()
        _give(short, "dug_grass", 2, 1)
        got = _transplant_runner(
            short, origin=(0.0, 0.0), rows=2, cols=2, spacing=1.5,
            zone_gap=3.0, zone="grass", max_steps=10,
        ).plant_grid()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "PARTIAL")
        self.assertEqual(got["details"]["planted"], 2)
        self.assertEqual(got["details"]["remaining"], 2)
        self.assertEqual(short.inventory["dug_grass"], 0)

    def test_plant_grid_default_origin_and_custom_confirm(self):
        import transplant_run
        world = _TransplantWorld()
        _give(world, "dug_sapling", 1, 0)
        runner = _transplant_runner(world, zone="sapling", rows=1, cols=1, max_steps=5)
        got = runner.plant_grid()
        self.assertTrue(got["ok"], got["reason"])
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertAlmostEqual(walks[0]["x"], -24.0)
        self.assertAlmostEqual(walks[0]["z"], -4.0)
        self.assertTrue(any(
            u.get("prefab") == "sapling" and abs(u["x"] + 24) < 0.01 and abs(u["z"] + 4) < 0.01
            for u in world.nearby
        ))

        custom = _TransplantWorld()
        custom.CONFIRM = (1100, 600)
        _give(custom, "dug_grass", 1, 1)
        runner = _transplant_runner(
            custom, origin=(0.0, 0.0), rows=1, cols=1, zone="grass",
            confirm_xy=(1100, 600), max_steps=5,
        )
        got = runner.plant_grid()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(runner.confirm_xy, (1100, 600))
        self.assertIn((1100, 600), custom.taps)
        self.assertIn(transplant_run.PLACE_XY, custom.taps)
        self.assertNotIn(transplant_run.CONFIRM_XY, custom.taps)

    def test_fertilize_bucket_poop_and_need_manure(self):
        world = _TransplantWorld()
        world.add(_unit("grass", [50], x=1.0, z=0.0))
        world.add(_unit("grass", [50], x=4.0, z=0.0))
        world.add(_unit("sapling", [50], x=1.0, z=3.0))
        _give(world, "fertilizer", 1, 2, dur=8, left=8)
        got = _transplant_runner(world, max_steps=10).fertilize_transplants()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["fertilized"], 2)
        self.assertEqual(got["details"]["left"], 0)
        self.assertFalse(any(farming.is_barren_transplant(u) for u in world.nearby))
        sap = next(u for u in world.nearby if u.get("prefab") == "sapling")
        self.assertIn(50, sap.get("actions") or [])
        self.assertIn((2005, 65), world.taps)
        self.assertNotIn((2005, 85), world.taps)
        self.assertNotIn((2005, 185), world.taps)
        self.assertEqual(world.inventory_items[0]["dur"], 6)
        self.assertFalse(world.bad_hotbar)
        bucket_runner = _transplant_runner(world, max_steps=1)
        self.assertEqual(bucket_runner.xy("fertilize_bucket"), (2005, 65))

        berries = _TransplantWorld()
        berries.add(_unit("berrybush", [50], x=2.0, z=1.0))
        _give(berries, "poop", 3, 1)
        got = _transplant_runner(berries, max_steps=5).fertilize_transplants()
        self.assertTrue(got["ok"], got["reason"])
        self.assertEqual(got["details"]["fertilized"], 1)
        self.assertNotIn((2005, 65), berries.taps)
        self.assertNotIn((2005, 85), berries.taps)
        self.assertIn((2005, 185), berries.taps)
        self.assertEqual(berries.inventory["poop"], 2)
        self.assertFalse(farming.is_barren_transplant(berries.nearby[0]))

        dry = _TransplantWorld()
        dry.add(_unit("grass", [50], x=1.0, z=0.0))
        got = _transplant_runner(dry, max_steps=5).fertilize_transplants()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "need_manure")
        self.assertIn(50, dry.nearby[0].get("actions") or [])
        self.assertNotIn((2005, 65), dry.taps)
        self.assertNotIn((2005, 85), dry.taps)
        self.assertNotIn((2005, 185), dry.taps)

    def test_preview_ui_xy_projects_and_clamps(self):
        import transplant_run
        centered = transplant_run.preview_ui_xy((0.0, 0.0), {"x": 0.0, "z": 0.0})
        self.assertEqual(centered, ((1128, 745), (1272, 745)))
        self.assertEqual(centered[1], transplant_run.CONFIRM_XY)
        self.assertEqual(transplant_run.CANCEL_XY, (1130, 745))
        self.assertLessEqual(abs(centered[0][0] - transplant_run.CANCEL_XY[0]), 8)

        # (x, y, z) 角色坐标 + 东 1、北 1 的格子。
        shifted = transplant_run.preview_ui_xy((10.0, 0.0, 4.0), (11.0, 5.0))
        self.assertEqual(shifted, ((1200, 680), (1344, 680)))

        low_x = transplant_run.preview_ui_xy((0.0, 0.0), (-20.0, 0.0))
        self.assertEqual(low_x, ((80, 745), (80, 745)))
        high_x = transplant_run.preview_ui_xy((0.0, 0.0), (20.0, 0.0))
        self.assertEqual(high_x, ((2320, 745), (2320, 745)))
        high_y = transplant_run.preview_ui_xy((0.0, 0.0), (0.0, -10.0))
        self.assertEqual(high_y, ((1128, 985), (1272, 985)))
        low_y = transplant_run.preview_ui_xy((0.0, 0.0), (0.0, 10.0))
        self.assertEqual(low_y, ((1128, 120), (1272, 120)))
        # 半像素走 round 的银行家舍入，不改成 int(x + 0.5)。
        half = transplant_run.preview_ui_xy((0.0, 0.0), (0.0, 0.5 / 65.0))
        self.assertEqual(half[0][1], 744)
        self.assertIsNone(transplant_run.preview_ui_xy(None, (0.0, 0.0)))
        self.assertIsNone(transplant_run.preview_ui_xy((0.0, 0.0), None))

    def test_offset_preview_uses_projection_then_cancel_closes_bag(self):
        import transplant_run
        world = _TransplantWorld()
        _give(world, "dug_grass", 1, 1)
        runner = _transplant_runner(
            world, origin=(0.0, 0.0), rows=1, cols=1, spacing=1.5,
            zone="grass", max_steps=2,
        )

        def walk_to(pos_fn, target, arrive_dist=0.9, max_steps=10, **kwargs):
            z = target[2] if len(target) > 2 else target[1]
            # 停在格点东 0.5，仍小于 PLANT_LIMIT 0.55，绿勾不再是居中默认。
            world.position = [float(target[0]) + 0.5, 0.0, float(z)]
            return {"arrived": True, "dist": 0.5}

        runner.move_skill.walk_to = walk_to
        got = runner.plant_grid()
        self.assertFalse(got["ok"])
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertTrue(walks)
        cell = {"x": walks[0]["x"], "z": walks[0]["z"]}
        pos = (cell["x"] + 0.5, cell["z"])
        x_xy, ok_xy = transplant_run.preview_ui_xy(pos, cell)
        self.assertNotEqual(ok_xy, transplant_run.CONFIRM_XY)
        confirms = [
            (step["x"], step["y"]) for step in runner.trace
            if step.get("op") == "tap" and step.get("kind") == "confirm"
        ]
        cancels = [
            (step["x"], step["y"]) for step in runner.trace
            if step.get("op") == "tap" and step.get("kind") == "cancel"
        ]
        self.assertTrue(confirms)
        self.assertTrue(all(xy == ok_xy for xy in confirms))
        self.assertEqual(cancels, [x_xy])
        kinds = [step.get("kind") for step in runner.trace if step.get("op") == "tap"]
        self.assertLess(kinds.index("cancel"), kinds.index("bag_close"))
        self.assertIn(_FarmWorld.BAG_CLOSE, world.taps)
        self.assertNotIn(transplant_run.CONFIRM_XY, world.taps)
        self.assertEqual(world.inventory["dug_grass"], 1)


class _WrongCropWorld(_FarmWorld):
    """点栽种一律落成番茄，用来卡住错种假阳性。"""

    def _menu(self, xy=None):
        if xy == self.PLANT:
            item = self._item(self.selected_slot)
            if item is not None and str(item.get("prefab") or "").endswith("_seeds"):
                pit = self._near(lambda u: farming.is_plantable_pit(u), 1.0)
                if pit is not None:
                    pit["prefab"] = "farm_plant_tomato"
                    pit["actions"] = []
                    pref = item.get("prefab")
                    item["num"] = max(0, int(item.get("num") or 0) - 1)
                    self.inventory[pref] = max(0, int(self.inventory.get(pref) or 0) - 1)
                self.bag_open = False
                self.selected_slot = None
                return
        return _FarmWorld._menu(self, xy)


def _home_grid_pits():
    pits = []
    offsets = [-1.33, 0.0, 1.33]
    centers = [(0.0, 0.0), (4.0, 0.0), (0.0, 4.0), (4.0, 4.0)]
    n = 0
    for cx, cz in centers:
        for dz in offsets:
            for dx in offsets:
                pits.append({
                    "prefab": None, "actions": [223, 329],
                    "x": cx + dx, "z": cz + dz, "id": n,
                })
                n += 1
    return pits


def _plants_from_plan(plan, flip=None, drop=None):
    units = []
    for i, step in enumerate(plan):
        if drop is not None and i == drop:
            continue
        crop = step["crop"]
        if flip is not None and i == flip:
            crop = "tomato" if crop != "tomato" else "dragonfruit"
        pref = (
            "farm_plant_dragonfruit_build" if crop == "dragonfruit"
            else "farm_plant_" + crop
        )
        units.append({
            "prefab": pref, "actions": [],
            "x": step["x"], "z": step["z"], "id": "plant-%s" % i,
        })
    return units


class HomeFarmRowTests(unittest.TestCase):
    def test_pattern_1to1_and_2to1_fill_each_row_with_one_crop(self):
        pits = _home_grid_pits()
        self.assertEqual(len(pits), 36)
        one = farming.assign_row_pattern(pits, pattern="1to1")
        self.assertEqual(farming.assign_alternating_rows(pits), one)
        self.assertEqual(sum(1 for row in one if row["crop"] == "dragonfruit"), 18)
        self.assertEqual(sum(1 for row in one if row["crop"] == "tomato"), 18)
        rows = {}
        for step in one:
            rows.setdefault(step["row"], []).append(step)
        self.assertEqual(sorted(rows), [0, 1, 2, 3, 4, 5])
        for row_i, items in rows.items():
            self.assertEqual(len(items), 6)
            crop = "dragonfruit" if row_i % 2 == 0 else "tomato"
            self.assertTrue(all(item["crop"] == crop for item in items))
            self.assertTrue(all(item["seed_prefab"] == crop + "_seeds" for item in items))
            xs = [item["x"] for item in items]
            self.assertEqual(xs, sorted(xs, reverse=(row_i % 2 == 1)))

        two = farming.assign_row_pattern(pits, pattern="perpetual_2to1")
        self.assertEqual(
            farming.assign_row_pattern(pits, pattern="2to1"),
            two,
        )
        self.assertEqual(sum(1 for row in two if row["crop"] == "tomato"), 24)
        self.assertEqual(sum(1 for row in two if row["crop"] == "dragonfruit"), 12)
        by_row = {}
        for step in two:
            by_row.setdefault(step["row"], []).append(step)
        crops = []
        for row_i in range(6):
            items = by_row[row_i]
            self.assertEqual(len(items), 6)
            kinds = {item["crop"] for item in items}
            self.assertEqual(len(kinds), 1)
            crops.append(kinds.pop())
            xs = [item["x"] for item in items]
            self.assertEqual(xs, sorted(xs, reverse=(row_i % 2 == 1)))
        self.assertEqual(
            crops,
            ["tomato", "dragonfruit", "tomato", "tomato", "dragonfruit", "tomato"],
        )
        tiles = {}
        for step in two:
            cx = 0.0 if step["x"] < 2.0 else 4.0
            cz = 0.0 if step["z"] < 2.0 else 4.0
            tiles.setdefault((cx, cz), []).append(step["crop"])
        self.assertEqual(len(tiles), 4)
        for crops_in_tile in tiles.values():
            counts = {
                "tomato": crops_in_tile.count("tomato"),
                "dragonfruit": crops_in_tile.count("dragonfruit"),
            }
            self.assertEqual(counts, {"tomato": 6, "dragonfruit": 3})
            self.assertEqual(farming.net_nutrients(counts), (0, 0, 0))

        split = farming.assign_row_pattern([
            {"x": 0.0, "z": 0.0, "prefab": None, "actions": [223]},
            {"x": 0.0, "z": 0.60, "prefab": None, "actions": [223]},
        ])
        self.assertEqual(sorted(step["row"] for step in split), [0, 1])

    def test_verify_planted_rows_flags_wrong_crop_and_missing_pit(self):
        plan = farming.assign_row_pattern(_home_grid_pits(), pattern="1to1")
        perfect = farming.verify_planted_rows(_plants_from_plan(plan), plan, match_dist=0.50)
        self.assertTrue(perfect["ok"], perfect)
        self.assertEqual(perfect["total_expected"], 36)
        self.assertEqual(perfect["total_matched"], 36)
        self.assertEqual(len(perfect["rows"]), 6)
        self.assertTrue(all(row["ok"] and row["matched"] == 6 for row in perfect["rows"]))
        self.assertEqual(perfect["wrong"], [])
        self.assertEqual(perfect["missing"], [])

        flipped = 7
        wrong = farming.verify_planted_rows(
            _plants_from_plan(plan, flip=flipped), plan, match_dist=0.50,
        )
        self.assertFalse(wrong["ok"])
        self.assertEqual(len(wrong["wrong"]), 1)
        self.assertAlmostEqual(wrong["wrong"][0]["x"], plan[flipped]["x"])
        self.assertAlmostEqual(wrong["wrong"][0]["z"], plan[flipped]["z"])
        self.assertNotEqual(wrong["wrong"][0]["crop"], plan[flipped]["crop"])
        self.assertEqual(wrong["wrong"][0]["row"], plan[flipped]["row"])
        bad = next(row for row in wrong["rows"] if row["row"] == plan[flipped]["row"])
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["matched"], 5)

        dropped = 4
        missed = farming.verify_planted_rows(
            _plants_from_plan(plan, drop=dropped), plan, match_dist=0.50,
        )
        self.assertFalse(missed["ok"])
        self.assertEqual(len(missed["missing"]), 1)
        self.assertAlmostEqual(missed["missing"][0]["x"], plan[dropped]["x"])
        self.assertAlmostEqual(missed["missing"][0]["z"], plan[dropped]["z"])
        self.assertEqual(missed["wrong"], [])

        # 旧阈值 1.0 会把邻排植株认成这一坑。0.50 必须报漏。
        neighbor = {
            "prefab": "farm_plant_dragonfruit_build", "actions": [],
            "x": plan[0]["x"], "z": plan[0]["z"] + 1.0,
        }
        far = farming.verify_planted_rows([neighbor], [plan[0]], match_dist=0.50)
        self.assertFalse(far["ok"])
        self.assertEqual(far["total_matched"], 0)
        self.assertEqual(len(far["missing"]), 1)

    def test_plant_tolerances_stay_inside_half_spacing(self):
        import farm_run
        half = 1.33 / 2.0
        self.assertEqual(farm_run.PLANT_ARRIVE, 0.30)
        self.assertEqual(farm_run.PLANT_LIMIT, 0.50)
        self.assertEqual(farm_run.PLANT_CONFIRM_DIST, 0.50)
        self.assertEqual(farm_run.PLANT_NEAREST_MARGIN, 0.12)
        self.assertLess(farm_run.PLANT_LIMIT, 0.665)
        self.assertLess(farm_run.PLANT_CONFIRM_DIST, 0.665)
        self.assertLess(farm_run.PLANT_ARRIVE, half)

    def test_off_center_refuses_plant_instead_of_snapping_rows(self):
        import farm_run
        world = _FarmWorld()
        target = world.add({"prefab": None, "actions": [223, 329], "x": 0.0, "z": 0.0})
        world.add({"prefab": None, "actions": [223, 329], "x": 0.0, "z": 1.33})
        world.position = [0.0, 0.0, 0.75]
        world.inventory = {"dragonfruit_seeds": 4}
        world.inventory_items = [{"prefab": "dragonfruit_seeds", "slot": 0, "num": 4}]
        seen = []

        def walk_to(pos_fn, target_pos, arrive_dist=0.9, max_steps=10, **kwargs):
            seen.append((max_steps, dict(kwargs)))
            return {"arrived": True, "dist": 0.0}

        move = type("Move", (), {})()
        move.walk_to = walk_to
        runner = farm_run.FarmRunner(
            read_fn=world.snapshot, tap_fn=world.tap, move_skill=move,
            log_fn=lambda _t: None, sleep_fn=lambda _s: None,
        )
        d_target = abs(world.position[2] - 0.0)
        d_other = abs(1.33 - world.position[2])
        self.assertAlmostEqual(d_target, 0.75)
        self.assertAlmostEqual(d_other, 0.58, places=2)
        ok, why = runner._plant_one({
            "pit": target, "row": 0, "crop": "dragonfruit",
            "seed_prefab": "dragonfruit_seeds", "x": 0.0, "z": 0.0,
        })
        self.assertFalse(ok)
        self.assertEqual(why, "not_centered_on_pit")
        self.assertNotIn(_FarmWorld.PLANT, world.taps)
        self.assertEqual(target.get("prefab"), None)
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0][0], 12)
        self.assertEqual(seen[0][1]["min_step_ms"], 100)
        self.assertEqual(seen[0][1]["progress_eps"], 0.15)
        self.assertEqual(seen[0][1]["stuck_eps"], 0.10)
        self.assertIs(seen[0][1]["sidestep"], False)
        self.assertEqual(world.position[2], 0.75)

    def test_plant_tap_does_not_click_bag_close(self):
        world = _FarmWorld()
        world.add({"prefab": None, "actions": [223], "x": 0.0, "z": 0.0})
        world.inventory = {"dragonfruit_seeds": 2}
        world.inventory_items = [{"prefab": "dragonfruit_seeds", "slot": 0, "num": 2}]
        runner = _runner(world)
        got = runner.plant()
        self.assertTrue(got["ok"], got)
        self.assertIn(_FarmWorld.PLANT, world.taps)
        self.assertNotIn(_FarmWorld.BAG_CLOSE, world.taps)
        self.assertNotIn("bag_close", [step.get("kind") for step in runner.trace])
        self.assertFalse(runner.bag_open)
        self.assertFalse(world.bag_open)
        self.assertEqual(got["details"]["row_audit"]["total_matched"], 1)

    def test_wrong_crop_in_pit_and_row_audit_blocks_success(self):
        world = _FarmWorld()
        occupied = world.add({
            "prefab": "farm_plant_tomato", "actions": [], "x": 0.0, "z": 0.0,
        })
        world.inventory = {"dragonfruit_seeds": 2}
        world.inventory_items = [{"prefab": "dragonfruit_seeds", "slot": 0, "num": 2}]
        runner = _runner(world)
        ok, why = runner._plant_one({
            "pit": occupied, "row": 0, "crop": "dragonfruit",
            "seed_prefab": "dragonfruit_seeds", "x": 0.0, "z": 0.0,
        })
        self.assertFalse(ok)
        self.assertEqual(why, "wrong_crop_in_pit")
        self.assertNotIn(_FarmWorld.PLANT, world.taps)

        snapped = _WrongCropWorld()
        snapped.add({"prefab": None, "actions": [223], "x": 1.0, "z": 2.0})
        snapped.inventory = {"dragonfruit_seeds": 2}
        snapped.inventory_items = [{"prefab": "dragonfruit_seeds", "slot": 0, "num": 2}]
        got = _runner(snapped).plant()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "ROW_MISMATCH")
        self.assertEqual(got["details"]["failed"][0]["reason"], "wrong_crop_in_pit")
        self.assertEqual(snapped.taps.count(_FarmWorld.PLANT), 1)
        audit = got["details"]["row_audit"]
        self.assertFalse(audit["ok"])
        self.assertEqual(len(audit["wrong"]), 1)
        self.assertAlmostEqual(audit["wrong"][0]["x"], 1.0)
        self.assertAlmostEqual(audit["wrong"][0]["z"], 2.0)
        self.assertEqual(audit["wrong"][0]["crop"], "tomato")

    def test_pattern_cli_passes_2to1(self):
        import farm_run
        args = farm_run.build_parser().parse_args(["--pattern", "2to1"])
        self.assertEqual(args.pattern, "2to1")
        self.assertEqual(farm_run.build_parser().parse_args([]).pattern, "1to1")
        runner = farm_run.FarmRunner(pattern=args.pattern, log_fn=lambda _t: None)
        self.assertEqual(runner.pattern, "2to1")
        self.assertEqual(
            farm_run.FarmRunner(pattern="perpetual", log_fn=lambda _t: None).pattern,
            "2to1",
        )
        self.assertEqual(
            farm_run.FarmRunner(pattern="alternating_1to1", log_fn=lambda _t: None).pattern,
            "1to1",
        )
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "farm_run.py")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("pattern=args.pattern", text)
        self.assertIn("skill_pack._walk", text)

        world = _FarmWorld()
        for z in (0.0, 1.33, 2.66):
            world.add({"prefab": None, "actions": [223], "x": 0.0, "z": z})
        world.inventory = {"dragonfruit_seeds": 3, "tomato_seeds": 3}
        world.inventory_items = [
            {"prefab": "dragonfruit_seeds", "slot": 0, "num": 3},
            {"prefab": "tomato_seeds", "slot": 1, "num": 3},
        ]
        got = _runner(world, pattern="2to1").plant()
        self.assertTrue(got["ok"], got)
        by_z = {}
        for pit in world.nearby:
            by_z[round(pit["z"], 2)] = farming.crop_name_of(pit)
        self.assertEqual(by_z[0.0], "tomato")
        self.assertEqual(by_z[1.33], "dragonfruit")
        self.assertEqual(by_z[2.66], "tomato")

    def test_plant_walks_each_row_before_the_next(self):
        world = _FarmWorld()
        for z in (0.0, 1.33, 2.66):
            world.add({"prefab": None, "actions": [223], "x": 0.0, "z": z})
        world.inventory = {"dragonfruit_seeds": 3, "tomato_seeds": 3}
        world.inventory_items = [
            {"prefab": "dragonfruit_seeds", "slot": 0, "num": 3},
            {"prefab": "tomato_seeds", "slot": 1, "num": 3},
        ]
        runner = _runner(world)
        got = runner.plant()
        self.assertTrue(got["ok"], got)
        zs = [step["z"] for step in runner.trace if step.get("op") == "walk"]
        self.assertEqual(zs, [0.0, 1.33, 2.66])

    def test_fine_walk_falls_back_when_mock_has_no_extra_kwargs(self):
        world = _FarmWorld()
        world.add({"prefab": None, "actions": [223], "x": 0.5, "z": 0.0})
        world.inventory = {"dragonfruit_seeds": 1}
        world.inventory_items = [{"prefab": "dragonfruit_seeds", "slot": 0, "num": 1}]
        calls = []

        def walk_to(pos_fn, target, arrive_dist=0.9, max_steps=10):
            calls.append(max_steps)
            z = target[2] if len(target) > 2 else target[1]
            world.position = [float(target[0]), 0.0, float(z)]
            return {"arrived": True, "dist": 0.0}

        move = type("Move", (), {})()
        move.walk_to = walk_to
        import farm_run
        runner = farm_run.FarmRunner(
            read_fn=world.snapshot, tap_fn=world.tap, move_skill=move,
            log_fn=lambda _t: None, sleep_fn=lambda _s: None,
        )
        got = runner.plant()
        self.assertTrue(got["ok"], got)
        self.assertTrue(calls)
        self.assertIn(_FarmWorld.PLANT, world.taps)

    def test_confirm_ignores_neighbor_crop_beyond_half_spacing(self):
        import farm_run
        runner = farm_run.FarmRunner(log_fn=lambda _t: None, sleep_fn=lambda _s: None)
        pit = {"prefab": None, "actions": [223], "x": 0.0, "z": 0.0, "id": 1}
        still = {
            "nearby": [
                dict(pit),
                {"prefab": "farm_plant_dragonfruit_build", "x": 0.0, "z": 0.9, "id": 9},
            ],
        }
        self.assertFalse(runner._plant_confirmed(pit, "dragonfruit", still))
        wrong = {
            "nearby": [
                {"prefab": "farm_plant_tomato", "x": 0.0, "z": 0.4, "id": 2},
            ],
        }
        self.assertFalse(runner._plant_confirmed(pit, "dragonfruit", wrong))
        matched = {
            "nearby": [
                {"prefab": "farm_plant_dragonfruit_build", "x": 0.0, "z": 0.2, "id": 3},
            ],
        }
        self.assertTrue(runner._plant_confirmed(pit, "dragonfruit", matched))


if __name__ == "__main__":
    unittest.main()
