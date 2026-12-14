#!/usr/bin/env python3
"""Phase 1 三层控制体系离线单测。不点屏幕、不调 adb、不连 jev。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DS_COORDS_NO_PROBE"] = "1"

import skill_base as SB
import perception as PERC
import rule_engine as RE
import campaign as CAMP
import skill_pack as SP


def _healthy(**over):
    snap = {
        "scene_kind": "sandbox",
        "time_phase": "day",
        "hp": 140,
        "hunger": 160,
        "sanity": 140,
        "home_level": 4,
        "hostiles": [],
        "nearby": [],
        "panel": None,
        "inventory": {},
        "bag_free_slots": 10,
        "equipped": None,
    }
    snap.update(over)
    return snap


class BotModeTests(unittest.TestCase):
    def test_prod_blocks_debug_shot_and_debug_allows(self):
        old = os.environ.get("BOT_MODE")
        try:
            os.environ["BOT_MODE"] = "prod"
            self.assertFalse(SB.is_debug())
            with self.assertRaises(RuntimeError) as cm:
                SB.assert_debug("unit-shot")
            self.assertIn("prod 模式禁止调试截图", str(cm.exception))
            os.environ["BOT_MODE"] = "debug"
            self.assertTrue(SB.is_debug())
            SB.assert_debug("unit-shot")
        finally:
            if old is None:
                os.environ.pop("BOT_MODE", None)
            else:
                os.environ["BOT_MODE"] = old


class RuleEngineTests(unittest.TestCase):
    def setUp(self):
        self.eng = RE.RuleEngine()

    def test_p0_flee_and_low_hp_interrupt_everything(self):
        face = _healthy(
            time_phase="night",
            hp=140,
            sanity=20,
            inventory={"torch": 1, "green_cap_cooked": 1},
            panel="craft",
            bag_free_slots=0,
            hostiles=[{"prefab": "hound", "dist": 4.0, "cls": "UnitCreature"}],
        )
        d = self.eng.evaluate(face)
        self.assertIsNotNone(d)
        self.assertEqual(d.rule_id, "P0")
        self.assertEqual(d.priority, 0)
        self.assertEqual(d.skill, "escape_home")

        low = _healthy(hp=60, hostiles=[], time_phase="day", sanity=140)
        d = self.eng.evaluate(low)
        self.assertEqual(d.rule_id, "P0")
        self.assertEqual(d.skill, "escape_home")

    def test_sanity_eats_cooked_cap_not_raw(self):
        cooked = _healthy(sanity=45, hp=140, hunger=100, hostiles=[],
                          inventory={"green_cap_cooked": 1})
        d = self.eng.evaluate(cooked)
        self.assertEqual(d.skill, "eat_recovery")
        self.assertEqual(d.params.get("stat"), "sanity")
        self.assertEqual(d.params.get("prefab"), "green_cap_cooked")

        raw = _healthy(sanity=40, hp=140, hunger=100, hostiles=[],
                       inventory={"green_cap": 3})
        d = self.eng.evaluate(raw)
        self.assertEqual(d.skill, "escape_home")
        self.assertNotEqual(d.params.get("prefab"), "green_cap")
        self.assertEqual(d.rule_id, "P0")

        rec = SP.RecoverSkill()
        refused = rec.eat_recovery("sanity", "green_cap")
        self.assertFalse(refused.ok)
        refused_h = rec.eat_recovery("hunger", "green_cap")
        self.assertFalse(refused_h.ok)
        ok = rec.eat_recovery("sanity", "green_cap_cooked")
        self.assertTrue(ok.ok)
        self.assertEqual(ok.code, "OK")

    def test_night_holds_unless_no_torch_and_no_mats(self):
        dusk = _healthy(
            time_phase="dusk", hp=140, sanity=140, hunger=160,
            inventory={"torch": 1, "cutgrass": 0, "twigs": 0},
            equipped="axe",
        )
        d = self.eng.evaluate(dusk)
        self.assertEqual(d.rule_id, "P1")
        self.assertEqual(d.skill, "night_hold")
        self.assertNotEqual(d.skill, "escape_home")

        night_mats = _healthy(
            time_phase="night",
            inventory={"cutgrass": 2, "twigs": 2},
            equipped=None,
        )
        d = self.eng.evaluate(night_mats)
        self.assertEqual(d.skill, "night_hold")

        stranded = _healthy(
            time_phase="night",
            inventory={"cutgrass": 1, "twigs": 0},
            equipped=None,
        )
        d = self.eng.evaluate(stranded)
        self.assertEqual(d.rule_id, "P1")
        self.assertEqual(d.skill, "escape_home")

    def test_dusk_missing_torch_mats_does_not_escape(self):
        # 黄昏查理不攻击。缺 1 根草就撤离会暂停沙盒时间，再进仍是 dusk，死循环。
        short = _healthy(
            time_phase="dusk",
            inventory={"cutgrass": 1, "twigs": 4},
            equipped=None,
        )
        self.assertIsNone(self.eng._p1(short))

        ready = _healthy(
            time_phase="dusk",
            inventory={"cutgrass": 2, "twigs": 2},
            equipped=None,
        )
        held = self.eng._p1(ready)
        self.assertIsNotNone(held)
        self.assertEqual(held.rule_id, "P1")
        self.assertEqual(held.skill, "night_hold")

        lit = _healthy(
            time_phase="dusk",
            inventory={"torch": 1, "cutgrass": 0, "twigs": 0},
            equipped=None,
        )
        held = self.eng._p1(lit)
        self.assertEqual(held.rule_id, "P1")
        self.assertEqual(held.skill, "night_hold")

        night = _healthy(
            time_phase="night",
            inventory={"cutgrass": 1, "twigs": 4},
            equipped=None,
        )
        fled = self.eng._p1(night)
        self.assertEqual(fled.rule_id, "P1")
        self.assertEqual(fled.skill, "escape_home")

    def test_day_full_bag_or_log_quota_goes_home(self):
        full = _healthy(bag_free_slots=2, inventory={"log": 10, "axe": 1, "twigs": 4, "flint": 4})
        d = self.eng.evaluate(full)
        self.assertEqual(d.rule_id, "P3")
        self.assertEqual(d.skill, "return_home_deposit")

        quota = _healthy(bag_free_slots=10, inventory={"log": 140, "axe": 1, "twigs": 4, "flint": 4})
        d = self.eng.evaluate(quota)
        self.assertEqual(d.skill, "return_home_deposit")

        unknown_bag = _healthy(
            bag_free_slots=None,
            inventory={"log": 0, "axe": 1, "twigs": 4, "flint": 4},
        )
        self.assertIsNone(self.eng.evaluate(unknown_bag))

    def test_home_level_4_rests_before_sandbox(self):
        home = {
            "scene_kind": "home",
            "home_level": 4,
            "hp": 140,
            "sanity": 80,
            "hunger": 160,
            "time_phase": "night",
            "panel": None,
            "hostiles": [{"prefab": "hound", "dist": 1.0}],
        }
        d = self.eng.evaluate(home)
        self.assertEqual(d.rule_id, "P4")
        self.assertEqual(d.skill, "rest_home")

        full = dict(home, sanity=140, hp=140, hunger=160, hostiles=[])
        self.assertIsNone(self.eng.evaluate(full))

        grown = dict(home, home_level=6, sanity=80)
        self.assertNotEqual(getattr(self.eng.evaluate(grown), "skill", None), "rest_home")

    def test_panel_clears_after_survival_rules(self):
        blocked = _healthy(panel="craft")
        d = self.eng.evaluate(blocked)
        self.assertEqual(d.rule_id, "P2")
        self.assertEqual(d.skill, "clear_panel")
        waiting = _healthy(
            panel="craft", waiting=True,
            inventory={"axe": 1, "twigs": 4, "flint": 4, "log": 0},
            bag_free_slots=10,
        )
        self.assertIsNone(self.eng.evaluate(waiting))


class CampaignTests(unittest.TestCase):
    def test_wood_budget_preflight_and_done(self):
        fd, path = tempfile.mkstemp(prefix="camp-", suffix=".json")
        os.close(fd)
        os.remove(path)
        try:
            planner = CAMP.CampaignPlanner(path=path)
            plan = planner.plan_wood_campaign(
                target_stacks=20, home_level=4, inventory={"tophat": 1})
            self.assertEqual(plan["estimate"]["logsNeeded"], 400)
            self.assertEqual(plan["estimate"]["targetStacks"], 20)
            self.assertEqual(planner.state.target_logs, 400)
            self.assertTrue(plan["recovery"])
            self.assertEqual(plan["recovery"][0]["id"], "home_free_fill")
            self.assertTrue(plan["forbid_petal_gather"])
            opts = {o["prefab"] for o in plan["optional_equips"]}
            self.assertIn("tophat", opts)
            self.assertTrue(all(not o.get("required") for o in plan["optional_equips"]))
            mandatory = [r for r in plan["requirements"] if r.get("required", True)]
            items = [r["item"] for r in mandatory]
            self.assertNotIn("petals", items)
            self.assertNotIn("flowerhat", items)
            blob = json.dumps(mandatory, ensure_ascii=False)
            self.assertNotIn("花瓣", blob)
            self.assertNotIn("采花", blob)

            missing_snap = {
                "scene_kind": "home",
                "home_level": 4,
                "hp": 140, "sanity": 140, "hunger": 160,
                "inventory": {"axe": 0, "torch": 0, "twigs": 0, "flint": 0, "cutgrass": 0},
                "bag_free_slots": 20,
            }
            pre = planner.check_preflight(missing_snap)
            self.assertFalse(pre["ready"])
            self.assertEqual(pre["prep_skills"], [
                "gather_twigs", "gather_flint", "gather_cutgrass", "craft_axe", "craft_torch",
            ])
            self.assertNotIn("gather_petals", pre["prep_skills"])
            self.assertNotIn("craft_flowerhat", pre["prep_skills"])

            ready = {
                "scene_kind": "home",
                "home_level": 4,
                "hp": 140, "sanity": 140, "hunger": 160,
                "inventory": {
                    "axe": 2, "torch": 2, "twigs": 20, "flint": 12, "cutgrass": 12, "log": 0,
                },
                "bag_free_slots": 9,
            }
            pre_ok = planner.check_preflight(ready)
            self.assertTrue(pre_ok["ready"], pre_ok)
            self.assertEqual(planner.next_stage(ready), "SANDBOX_WORK")

            planner.state.deposited_logs = 400
            self.assertEqual(planner.next_stage(ready), "CAMPAIGN_DONE")

            other = CAMP.CampaignPlanner(path=path + ".dep")
            self.assertEqual(other.record_deposit(15), 15)
            self.assertEqual(other.record_deposit(0), 15)
            self.assertEqual(other.record_deposit(-4), 15)
            saved = json.load(open(path + ".dep", encoding="utf-8"))
            self.assertEqual(saved["deposited_logs"], 15)
        finally:
            for p in (path, path + ".dep"):
                if os.path.exists(p):
                    os.remove(p)


class PerceptionTests(unittest.TestCase):
    def test_no_discover_no_invented_equipped_home_has_no_phase(self):
        calls = []

        class GS:
            def read_states(self, allow_discover=False, units=False, inventory=False):
                calls.append(allow_discover)
                st = {
                    "health": 100, "hunger": 90, "sanity": 80,
                    "position": [1.0, 0.0, 2.0],
                    "in_world": True,
                    "scene_kind": "home",
                }
                if inventory:
                    st["inventory"] = None
                if units:
                    st["nearby"] = None
                return st

        clocked = []
        p = PERC.Perception(gs_mod=GS(), clock_fn=lambda: clocked.append("night") or "night",
                            home_level=4, bag_capacity=20)
        fast = p.read_fast()
        self.assertIsNone(fast["equipped"])
        self.assertEqual(fast["scene_kind"], "home")
        self.assertEqual(fast["hp"], 100)
        full = p.read_full(force=True)
        self.assertIsNone(full["equipped"])
        self.assertIsNone(full["inventory"])
        self.assertIsNone(full["bag_free_slots"])
        self.assertIsNone(full["time_phase"])
        self.assertEqual(clocked, [])
        self.assertTrue(calls)
        self.assertTrue(all(c is False for c in calls))

        class GS2:
            def read_states(self, allow_discover=False, units=False, inventory=False):
                self_calls.append(allow_discover)
                st = {
                    "health": 110, "hunger": 100, "sanity": 90,
                    "position": [3, 0, 4],
                    "in_world": True,
                    "scene_kind": "sandbox",
                    "equipped": "axe",
                }
                if inventory:
                    st["inventory"] = {"log": 20, "axe": 1}
                    st["inventory_items"] = [
                        {"prefab": "log", "num": 20, "slot": 1},
                        {"prefab": "axe", "num": 1, "slot": 2},
                    ]
                if units:
                    st["nearby"] = [
                        {"prefab": "evergreen_stump", "actions": [11], "dist": 1.0},
                        {"prefab": "sapling", "actions": [8, 11, 344], "dist": 1.2},
                        {"prefab": "evergreen", "actions": [5, 248], "dist": 2.0, "unit_id": 7},
                        {"prefab": "hound", "dist": 3.0, "cls": "UnitCreature"},
                    ]
                return st

        self_calls = []
        p2 = PERC.Perception(gs_mod=GS2(), clock_fn=lambda: "dusk", home_level=4)
        full2 = p2.read_full(force=True)
        self.assertEqual(full2["equipped"], "axe")
        self.assertEqual(full2["time_phase"], "dusk")
        prefs = [t.get("prefab") for t in full2["choppable_trees"]]
        self.assertEqual(prefs, ["evergreen"])
        self.assertEqual(
            [u.get("prefab") for u in full2["diggable_stumps"]],
            ["evergreen_stump"],
        )
        self.assertIsNone(full["diggable_stumps"])
        self.assertTrue(any(h.get("prefab") == "hound" for h in full2["hostiles"]))
        self.assertEqual(full2["bag_free_slots"], 18)
        self.assertTrue(all(c is False for c in self_calls))


class WoodcutTests(unittest.TestCase):
    def test_filters_stumps_batches_five_and_picks_logs(self):
        shots = []
        taps = []
        btn_calls = []
        state = {"phase": "chop", "axe_dur": 100, "log": 0, "swings": 0}

        def grab():
            shots.append(1)
            raise AssertionError("批砍不允许截屏")

        def btn_fn(name):
            btn_calls.append(name)
            if name == "chop":
                return (1904, 660)
            if name == "interact":
                return (1980, 845)
            return None

        def tap(x, y=None):
            taps.append((x, y))
            if (x, y) == (1904, 660):
                state["swings"] += 1
                state["axe_dur"] -= 1
                if state["swings"] >= 5:
                    state["phase"] = "down"
            if (x, y) == (1980, 845):
                state["log"] += 2

        def read_fast():
            return {
                "axe_dur": state["axe_dur"],
                "tree_present": state["phase"] != "down",
                "equipped": "axe",
                "log": state["log"],
            }

        def read_full():
            logs = []
            if state["phase"] == "down":
                logs = [{"prefab": "log", "dist": 0.4, "x": 5.2, "z": 6.1}]
            return {
                "inventory": {"log": state["log"], "axe": 1},
                "nearby": logs,
                "axe_dur": state["axe_dur"],
                "equipped": "axe",
            }

        class Move:
            def __init__(self):
                self.calls = []

            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                self.calls.append(tuple(target))
                return {"ok": True, "dist": 0.4}

        move = Move()
        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=read_fast, read_full_fn=read_full,
            move_skill=move, btn_fn=btn_fn, swing_sleep=0, grab_fn=grab,
        )
        snap = {
            "equipped": "axe",
            "axe_dur": 100,
            "position": [0, 0, 0],
            "inventory": {"log": 0, "axe": 1},
            "choppable_trees": [
                {"unit_id": 1, "prefab": "evergreen_stump", "actions": [11], "dist": 1.0, "x": 1, "z": 1},
                {"unit_id": 2, "prefab": "sapling", "actions": [8, 11, 344], "dist": 1.1, "x": 2, "z": 2},
                {"unit_id": 3, "prefab": "evergreen", "actions": [9], "dist": 1.2, "x": 3, "z": 3},
                {"unit_id": 4, "prefab": "evergreen", "actions": [5, 248], "dist": 3.0, "x": 5, "z": 6},
            ],
        }
        old = os.environ.get("BOT_MODE")
        os.environ["BOT_MODE"] = "prod"
        try:
            result = skill.execute(snap)
        finally:
            if old is None:
                os.environ.pop("BOT_MODE", None)
            else:
                os.environ["BOT_MODE"] = old
        self.assertTrue(result.ok, result)
        self.assertGreater(result.delta["log"], 0)
        self.assertEqual(result.delta["swings"], 5)
        self.assertEqual(shots, [])
        self.assertEqual(btn_calls.count("chop"), 1)
        chops = [t for t in taps if t == (1904, 660)]
        self.assertEqual(len(chops), 5)
        self.assertTrue(move.calls)
        self.assertEqual(move.calls[0][0], 5)
        self.assertNotEqual(move.calls[0][0], 1)

    def test_no_durability_drop_blacklists_tree(self):
        taps = []

        def tap(x, y=None):
            taps.append((x, y))

        def read_fast():
            return {"axe_dur": 80, "tree_present": True, "log": 0, "equipped": "axe"}

        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=read_fast, swing_sleep=0,
            btn_fn=lambda name: (1904, 660) if name == "chop" else (1980, 845),
        )
        snap = {
            "equipped": "axe",
            "axe_dur": 80,
            "position": [0, 0, 0],
            "inventory": {"log": 0, "axe": 1},
            "choppable_trees": [
                {"unit_id": 9, "prefab": "evergreen", "actions": [5, 248], "dist": 2.0, "x": 3, "z": 4},
            ],
        }
        result = skill.execute(snap)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "NO_DURABILITY_DROP")
        self.assertTrue(result.retryable)
        self.assertIn(9, skill.blacklist)
        self.assertEqual(len([t for t in taps if t == (1904, 660)]), 5)
        again = skill.execute(snap)
        self.assertEqual(again.code, "NO_TARGET")

    def test_sandbox_empty_trees_roam_skips_wall_and_keeps_no_move_compat(self):
        taps = []
        walks = []
        state = {"pos": [0.0, 0.0, 0.0], "trees": []}

        class Move:
            def walk_to(self, pos_fn, target, arrive_dist=2.5, max_steps=6):
                walks.append((list(target), arrive_dist, max_steps))
                if target[2] < -1:
                    return {"ok": False, "off_route": True, "arrived": False, "dist": 18}
                state["pos"] = [float(target[0]), 0.0, float(target[2])]
                state["trees"] = [
                    {"prefab": "evergreen", "x": target[0] + 1, "z": target[2]},
                    {"prefab": "evergreen", "x": target[0] + 2, "z": target[2]},
                ]
                return {"ok": True, "arrived": True, "dist": 1.0}

        def read_full():
            return {
                "position": list(state["pos"]),
                "choppable_trees": list(state["trees"]),
                "scene_kind": "sandbox",
            }

        skill = SP.WoodcutSkill(
            tap_fn=lambda *a: taps.append(a),
            move_skill=Move(),
            read_full_fn=read_full,
            swing_sleep=0,
            now_fn=lambda: 1000.0,
        )
        self.assertEqual(skill.max_batches, 5)
        # 首选东格被空气墙挡住，前沿应改走北格，不再用旧的 18 步绕圈。
        skill.walls.record((0, 0), (18, 0), 1000.0)
        result = skill.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "equipped": "axe",
            "inventory": {"axe": 1},
            "choppable_trees": [],
        })
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertGreaterEqual(result.delta["roam_dist"], 3.0)
        self.assertEqual(result.delta["trees_found"], 2)
        self.assertIn("漫游寻林", result.reason)
        self.assertEqual(taps, [])
        self.assertTrue(walks)
        self.assertEqual(walks[0][0], [0.0, 0.0, 16.0])
        self.assertEqual(walks[0][1], 2.5)
        self.assertEqual(walks[0][2], 6)
        self.assertEqual(skill._forest_anchor, [0.0, 0.0, 16.0])

        # 网格前沿按最近未探索格推进，不再按旧林锚回头。
        back_walks = []

        class Back:
            def walk_to(self, pos_fn, target, arrive_dist=2.5, max_steps=6):
                back_walks.append(list(target))
                return {"ok": True, "arrived": True}

        back = SP.WoodcutSkill(
            move_skill=Back(),
            read_full_fn=lambda: {
                "position": [0.0, 0.0, -18.0],
                "choppable_trees": [{"prefab": "evergreen"}],
            },
            swing_sleep=0,
            now_fn=lambda: 1000.0,
        )
        back._forest_anchor = [0.0, 0.0, -40.0]
        back._roam_idx = 2
        headed = back.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "choppable_trees": [],
        })
        self.assertTrue(headed.ok, headed)
        self.assertEqual(back_walks[0], [16.0, 0.0, 0.0])

        # 撞海边：记下墙并旋转，几乎没位移就仍报 NO_TARGET。
        class Wall:
            def walk_to(self, pos_fn, target, arrive_dist=2.5, max_steps=6):
                # 同 tick 撞墙会换向再走。断言仍认首选东格，不把最后一脚当成唯一目标。
                if not hasattr(self, "target"):
                    self.target = list(target)
                return {"off_route": True, "arrived": False, "dist": 1.0}

        wall_move = Wall()
        walled = SP.WoodcutSkill(
            move_skill=wall_move,
            read_full_fn=lambda: {"position": [0, 0, 0], "choppable_trees": []},
            swing_sleep=0,
            now_fn=lambda: 50.0,
        )
        missed_wall = walled.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "choppable_trees": [],
        })
        self.assertEqual(missed_wall.code, "NO_TARGET")
        self.assertEqual(wall_move.target, [16.0, 0.0, 0.0])
        self.assertIn((1, 0), walled.explorer.blocked)
        self.assertTrue(walled.walls.is_blocked((0, 0), (16, 0), 50.0))
        nxt = walled.explorer.next_frontier([0, 0, 0], walled.walls, 50.0)
        self.assertNotEqual(walled.explorer.cell_of(nxt), (1, 0))
        self.assertNotEqual(walled.explorer.cell_of(nxt), (0, 0))

        bare = SP.WoodcutSkill(swing_sleep=0, now_fn=lambda: 1.0)
        missed = bare.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "choppable_trees": [],
        })
        self.assertFalse(missed.ok)
        self.assertEqual(missed.code, "NO_TARGET")
        self.assertEqual(missed.reason, "附近没有可砍的活树")

        home_walks = []

        class HomeMove:
            def walk_to(self, *a, **k):
                home_walks.append(1)
                return {"ok": True}

        home = SP.WoodcutSkill(move_skill=HomeMove(), swing_sleep=0, now_fn=lambda: 1.0)
        home_miss = home.execute({
            "scene_kind": "home",
            "position": [0, 0, 0],
            "choppable_trees": [],
        })
        self.assertEqual(home_miss.code, "NO_TARGET")
        self.assertEqual(home_walks, [])


class WoodcutAnchorTests(unittest.TestCase):
    """黑夜营火续砍：anchor_xyz + max_anchor_dist 把动作锁在 6 格光照圈内。"""

    @staticmethod
    def _fast(state):
        return {
            "axe_dur": state["axe"],
            "tree_present": not state["down"],
            "equipped": "axe",
            "hp": state.get("hp", 140),
        }

    def _full(self, state, logs=None, stumps=None):
        return {
            "position": [0.0, 0.0, 0.0],
            "inventory": {"log": state["log"], "axe": 1, "shovel": 1},
            "nearby": list(logs or []) + list(stumps or []),
            "equipped": "axe",
            "axe_dur": state["axe"],
        }

    def _skill(self, state, read_full):
        taps = []

        def tap(x, y=None):
            taps.append((x, y))
            if (x, y) == (1904, 660):
                state["axe"] -= 1
                if state["axe"] <= 95:
                    state["down"] = True
            if (x, y) == (1980, 845):
                state["log"] += 1

        class Move:
            def __init__(self):
                self.calls = []

            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                self.calls.append(tuple(target))
                return {"ok": True, "arrived": True, "dist": 0.4}

        move = Move()
        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=lambda: self._fast(state),
            read_full_fn=lambda: read_full(state), move_skill=move,
            swing_sleep=0, max_batches=1, batch_swings=5,
        )
        return skill, taps, move

    def test_anchor_mode_aborts_swing_on_four_hp_drop(self):
        """黑夜营火续砍穿木甲挨猎犬一口只掉 4 血，必须当批收斧。"""
        state = {"axe": 100, "log": 0, "down": False, "hp": 136}
        skill, taps, _move = self._skill(state, lambda st: self._full(st))
        snap = {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "equipped": "axe",
            "axe_dur": 100,
            "hp": 140,
            "inventory": {"log": 0, "axe": 1},
            "choppable_trees": [
                {"id": 1, "prefab": "evergreen", "actions": [5],
                 "dist": 2.0, "x": 2.0, "z": 0.0},
            ],
        }
        got = skill.execute(
            snap, anchor_xyz=[0.0, 0.0, 0.0], max_anchor_dist=6.0,
        )
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNDER_ATTACK")
        self.assertEqual(got.delta.get("hp_drop"), 4)
        # 第一批 5 刀砍完立刻停，交回小脑逃生，不再挥第二批。
        self.assertEqual(len([t for t in taps if t == (1904, 660)]), 5)

    def test_day_mode_keeps_ten_hp_drop_threshold(self):
        """白天非锚点仍是 10 点阈值：4 点擦伤不打断砍树。"""
        state = {"axe": 100, "log": 0, "down": False, "hp": 136}
        skill, taps, _move = self._skill(state, lambda st: self._full(st))
        snap = {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "equipped": "axe",
            "axe_dur": 100,
            "hp": 140,
            "inventory": {"log": 0, "axe": 1},
            "choppable_trees": [
                {"id": 1, "prefab": "evergreen", "actions": [5],
                 "dist": 2.0, "x": 2.0, "z": 0.0},
            ],
        }
        got = skill.execute(snap)
        self.assertNotEqual(got.code, "UNDER_ATTACK")
        self.assertEqual(len([t for t in taps if t == (1904, 660)]), 5)

    def test_day_mode_armored_four_hp_drop_aborts_immediately(self):
        """白天穿木甲：一口只掉 4 血，也必须第一批 5 刀后立刻收斧。"""
        state = {"axe": 100, "log": 0, "down": False, "hp": 136}
        skill, taps, _move = self._skill(state, lambda st: self._full(st))
        snap = {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "equipped": "axe",
            "axe_dur": 100,
            "hp": 140,
            "body_armor": {"prefab": "armorwood", "dur": 100},
            "inventory": {"log": 0, "axe": 1},
            "choppable_trees": [
                {"id": 1, "prefab": "evergreen", "actions": [5],
                 "dist": 2.0, "x": 2.0, "z": 0.0},
            ],
        }
        got = skill.execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNDER_ATTACK")
        self.assertEqual(got.delta.get("hp_drop"), 4)
        # 第一批 5 刀砍完立刻停，交回小脑逃生，木甲不会在站桩里被咬碎。
        self.assertEqual(len([t for t in taps if t == (1904, 660)]), 5)

    def test_day_mode_equipped_slot_two_armor_also_aborts(self):
        """旧快照没有 body_armor：equipped_items 里 equip_slot=2 的木甲同样收紧。"""
        state = {"axe": 100, "log": 0, "down": False, "hp": 136}
        skill, taps, _move = self._skill(state, lambda st: self._full(st))
        snap = {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "equipped": "axe",
            "axe_dur": 100,
            "hp": 140,
            "equipped_items": [
                {"prefab": "spear", "equip_slot": 1},
                {"prefab": "armorwood", "equip_slot": 2},
            ],
            "inventory": {"log": 0, "axe": 1},
            "choppable_trees": [
                {"id": 1, "prefab": "evergreen", "actions": [5],
                 "dist": 2.0, "x": 2.0, "z": 0.0},
            ],
        }
        got = skill.execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNDER_ATTACK")
        self.assertEqual(got.delta.get("hp_drop"), 4)
        self.assertEqual(len([t for t in taps if t == (1904, 660)]), 5)

    def test_only_chops_and_picks_logs_inside_circle(self):
        state = {"axe": 100, "log": 0, "down": False}
        logs = [
            {"prefab": "log", "x": 2.5, "z": 0.0, "dist": 2.5},
            {"prefab": "log", "x": 9.0, "z": 0.0, "dist": 9.0},
        ]
        skill, taps, move = self._skill(
            state, lambda st: self._full(st, logs=logs if st["down"] else []),
        )
        snap = {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "equipped": "axe",
            "axe_dur": 100,
            "inventory": {"log": 0, "axe": 1},
            "choppable_trees": [
                {"id": 1, "prefab": "evergreen", "actions": [5],
                 "dist": 2.0, "x": 2.0, "z": 0.0},
                {"id": 2, "prefab": "evergreen", "actions": [5],
                 "dist": 10.0, "x": 10.0, "z": 0.0},
            ],
        }
        got = skill.execute(
            snap, anchor_xyz=[0.0, 0.0, 0.0], max_anchor_dist=6.0,
        )
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta.get("log"), 1)
        # 只朝圈内那棵树和圈内那堆原木走，圈外的树/原木一步都不去。
        self.assertEqual(move.calls[0], (2.0, 0.0, 0.0))
        self.assertEqual(move.calls[1], (2.5, 0.0, 0.0))
        self.assertEqual(len(move.calls), 2)
        self.assertNotIn((10.0, 0.0, 0.0), move.calls)
        self.assertNotIn((9.0, 0.0, 0.0), move.calls)
        self.assertEqual(len([t for t in taps if t == (1904, 660)]), 5)

    def test_no_tree_inside_circle_never_roams(self):
        state = {"axe": 100, "log": 0, "down": False}
        skill, _taps, move = self._skill(state, lambda st: self._full(st))
        got = skill.execute(
            {
                "scene_kind": "sandbox",
                "position": [0.0, 0.0, 0.0],
                "equipped": "axe",
                "axe_dur": 100,
                "choppable_trees": [
                    {"id": 2, "prefab": "evergreen", "actions": [5],
                     "dist": 10.0, "x": 10.0, "z": 0.0},
                ],
            },
            anchor_xyz=[0.0, 0.0, 0.0], max_anchor_dist=6.0,
        )
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertIn("光照圈", got.reason)
        # 光照锚点模式绝不漫游出圈：一步都不走。
        self.assertEqual(move.calls, [])

    def test_stump_outside_circle_is_skipped(self):
        state = {"axe": 100, "log": 0, "down": False}
        stumps = [
            {"prefab": "evergreen_stump", "actions": [11], "x": 3.0, "z": 0.0},
            {"prefab": "evergreen_stump", "actions": [11], "x": 9.0, "z": 0.0},
        ]
        skill, _taps, move = self._skill(
            state, lambda st: self._full(st, stumps=stumps),
        )

        class _Equip:
            def execute(self, prefab, snap=None, **kwargs):
                if isinstance(snap, dict):
                    snap["equipped"] = {"prefab": prefab, "dur": 50}
                return SB.SkillResult(True, "OK", {}, 0.0, "换铲", False)

        skill.equip_skill = _Equip()
        got = skill.execute(
            {
                "scene_kind": "sandbox",
                "position": [0.0, 0.0, 0.0],
                "equipped": "axe",
                "axe_dur": 100,
                "inventory": {"log": 0, "axe": 1, "shovel": 1},
                "choppable_trees": [
                    {"id": 1, "prefab": "evergreen", "actions": [5],
                     "dist": 2.0, "x": 2.0, "z": 0.0},
                ],
            },
            anchor_xyz=[0.0, 0.0, 0.0], max_anchor_dist=6.0,
        )
        # mock 的交互点会把原木数 +1，这里只关心走位：圈内树桩挖了，圈外那根绝不追。
        self.assertIn((3.0, 0.0, 0.0), move.calls)
        self.assertNotIn((9.0, 0.0, 0.0), move.calls)


class NightHoldTests(unittest.TestCase):
    def test_low_torch_crafts_then_equips(self):
        calls = []

        def craft_fn(name):
            calls.append(("craft", name))
            return {"ok": True}

        class Equip:
            def execute(self, prefab, snap=None, **kwargs):
                calls.append(("equip", prefab))
                return SB.SkillResult(True, "OK", {}, 0.0, "eq", False)

        class Boom:
            def walk_to(self, *a, **k):
                raise AssertionError("守夜不许乱跑")

            def move_toward(self, *a, **k):
                raise AssertionError("守夜不许乱跑")

        skill = SP.NightHoldSkill(
            craft_fn=craft_fn, equip_skill=Equip(), move_skill=Boom(), hold_s=0,
        )
        snap = {
            "equipped": None,
            "inventory": {"cutgrass": 4, "twigs": 4, "torch": 1},
            "inventory_items": [{"prefab": "torch", "dur": 25, "slot": 0}],
        }
        result = skill.execute(snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(calls[0], ("craft", "torch"))
        self.assertEqual(calls[1], ("equip", "torch"))

    def test_no_torch_and_no_material(self):
        skill = SP.NightHoldSkill(hold_s=0)
        snap = {
            "equipped": None,
            "inventory": {"cutgrass": 0, "twigs": 0},
            "inventory_items": [],
        }
        result = skill.execute(snap)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "NO_TORCH_MATERIAL")
        self.assertFalse(result.retryable)


class WarehouseTests(unittest.TestCase):
    def test_unverified_coords_do_not_tap(self):
        taps = []
        skill = SP.WarehouseSkill(tap_fn=lambda *a: taps.append(a))
        result = skill.execute(
            snap={"inventory": {"log": 10}, "scene_kind": "home"},
            coords={
                "warehouse_open": {"xf": 0.1, "yf": 0.2, "verified": False},
                "warehouse_deposit_log": {"xf": 0.3, "yf": 0.4, "verified": True},
            },
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "UNVERIFIED_COORDS")
        self.assertFalse(result.retryable)
        self.assertEqual(taps, [])

        real = json.load(open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8"))
        self.assertIs(real["warehouse_open"]["verified"], True)
        self.assertIs(real["warehouse_deposit_log"]["verified"], True)
        self.assertTrue(real["panel_close"]["verified"])
        self.assertTrue(real["bag_menu_equip"]["verified"])

    def test_real_warehouse_open_is_star3_fourth_slot(self):
        real = json.load(open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8"))
        wh = real["warehouse_open"]
        self.assertIs(wh["verified"], True)
        self.assertGreaterEqual(wh["xf"], 0.43)
        self.assertLessEqual(wh["xf"], 0.49)
        self.assertAlmostEqual(wh["xf"], 0.458333, places=5)
        self.assertNotAlmostEqual(wh["xf"], 0.24375, places=3)

    def test_verified_books_actual_bag_delta(self):
        state = {"log": 40}
        taps = []

        def tap(x, y=None):
            taps.append((x, y))
            state["log"] = 0

        def read_full():
            return {"inventory": {"log": state["log"]}, "scene_kind": "home"}

        skill = SP.WarehouseSkill(tap_fn=tap, read_full_fn=read_full)
        result = skill.execute(
            snap={"inventory": {"log": 40}, "scene_kind": "home", "position": [0, 0, 8]},
            coords={
                "warehouse_open": {"xf": 0.2, "yf": 0.3, "verified": True},
                "warehouse_deposit_log": {"xf": 0.4, "yf": 0.5, "verified": True},
            },
        )
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta["deposited"], 40)
        self.assertGreaterEqual(len(taps), 2)

    def _deposit(self, before_logs, after_logs, before_house=None, after_house=None):
        before = {"inventory": {"log": before_logs}, "scene_kind": "home", "position": [0, 0, 8]}
        after = {"inventory": {"log": after_logs}, "scene_kind": "home"}
        if before_house is not None:
            before["warehouse"] = {"log": before_house}
        if after_house is not None:
            after["warehouse"] = {"log": after_house}
        skill = SP.WarehouseSkill(
            tap_fn=lambda *a: None,
            read_full_fn=lambda: after,
        )
        return skill.execute(
            snap=before,
            coords={
                "warehouse_open": {"xf": 0.2, "yf": 0.3, "verified": True},
                "warehouse_deposit_log": {"xf": 0.4, "yf": 0.5, "verified": True},
            },
        )

    def test_fake_deposit_rejected_when_warehouse_does_not_grow(self):
        result = self._deposit(32, 0, before_house=32, after_house=32)
        self.assertFalse(result.ok, result)
        self.assertEqual(result.code, "NO_TARGET")
        self.assertEqual(result.delta["deposited"], 0)
        self.assertEqual(
            result.reason,
            "背包读数减少 32 但仓库未增长（32→32），不计入库",
        )

    def test_deposit_capped_by_warehouse_gain(self):
        partial = self._deposit(32, 0, before_house=12, after_house=32)
        self.assertTrue(partial.ok, partial)
        self.assertEqual(partial.delta["deposited"], 20)

        full = self._deposit(20, 0, before_house=32, after_house=52)
        self.assertTrue(full.ok, full)
        self.assertEqual(full.delta["deposited"], 20)

    def test_offline_mock_without_warehouse_uses_bag_drop(self):
        result = self._deposit(20, 0)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta["deposited"], 20)
        self.assertNotIn("warehouse_log_before", result.delta)

    BOARDS_COORDS = {
        "warehouse_open": {"x": 585, "y": 860, "verified": True},
        "warehouse_deposit_log": {"x": 1860, "y": 214, "verified": True},
        "warehouse_close_left": {"x": 934, "y": 74, "verified": True},
        "panel_close": {"x": 2205, "y": 55, "verified": True},
    }

    def test_boards_can_be_deposited_with_explicit_targets(self):
        """Phase 7b：木板也允许存家园仓库（不是受保护装备，不该被拦）。"""
        before = {
            "scene_kind": "home", "position": [0, 0, 8],
            "inventory": {"boards": 20},
            "inventory_items": [
                {"prefab": "boards", "slot": 0, "num": 20, "bag_type": 1},
            ],
        }
        after = {"scene_kind": "home", "inventory": {"boards": 0}}
        taps = []
        skill = SP.WarehouseSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_full_fn=lambda: after,
        )
        got = skill.execute(
            snap=before, coords=self.BOARDS_COORDS, targets=["boards"],
        )
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["junk"], {"boards": 20})
        self.assertIn("boards", SP.CRAFT_CATEGORY)
        self.assertNotIn("boards", SP.PROTECTED_PREFABS)
        # slot 0 落在背包首格；默认原木落点(1860,214)不该在存板这趟被点。
        self.assertIn((1591, 216), taps)
        self.assertNotIn((1860, 214), taps)

    def test_log_and_boards_targets_together(self):
        before = {
            "scene_kind": "home", "position": [0, 0, 8],
            "inventory": {"log": 20, "boards": 10},
            "inventory_items": [
                {"prefab": "log", "slot": 0, "num": 20, "bag_type": 1},
                {"prefab": "boards", "slot": 1, "num": 10, "bag_type": 1},
            ],
            "warehouse": {"log": 40},
        }
        after = {
            "scene_kind": "home", "inventory": {"log": 0, "boards": 0},
            "warehouse": {"log": 60, "boards": 10},
        }
        taps = []
        skill = SP.WarehouseSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_full_fn=lambda: after,
        )
        got = skill.execute(
            snap=before, coords=self.BOARDS_COORDS, targets=["log", "boards"],
        )
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["deposited"], 20)
        self.assertEqual(got.delta["junk"], {"boards": 10})
        self.assertIn((1591, 216), taps)     # log slot 0
        self.assertIn((1725, 216), taps)     # boards slot 1

    def test_default_targets_still_only_deposit_log(self):
        """默认 targets=None 100% 保持只存原木，绝不顺手把木板点进仓库。"""
        before = {
            "scene_kind": "home", "position": [0, 0, 8],
            "inventory": {"boards": 20},
            "inventory_items": [
                {"prefab": "boards", "slot": 0, "num": 20, "bag_type": 1},
            ],
        }
        taps = []
        skill = SP.WarehouseSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_full_fn=lambda: dict(before),
        )
        got = skill.execute(snap=before, coords=self.BOARDS_COORDS)
        self.assertFalse(got.ok, got)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertNotIn((1591, 216), taps)
        self.assertEqual(got.delta["deposited"], 0)


_COMPRESS_COORDS = {
    "btn_craft": {"x": 1992, "y": 347, "verified": True},
    "craft_tab_science": {"x": 2230, "y": 705, "verified": True},
    "craft_cat_refine": {"x": 2065, "y": 480, "verified": True},
    "craft_slot_boards": {"x": 1650, "y": 215, "verified": True},
    "craft_confirm": {"x": 1665, "y": 635, "verified": True},
    "craft_qty_plus": {"x": 1820, "y": 545, "verified": True},
    "panel_close": {"x": 2205, "y": 55, "verified": True},
}


class CompressLogsSkillTests(unittest.TestCase):
    """Phase 7b：家园把原木批量压成木板（1 板 = 4 原木，10 块/格 = 2 倍压缩）。"""

    HOME = {
        "scene_kind": "home",
        "inventory": {"log": 60},
        "warehouse": {"log": 840},
        "warehouse_used": 60, "warehouse_capacity": 60,
        "warehouse_free_slots": 0, "warehouse_log_partial": False,
    }

    def _skill(self, taps, **kwargs):
        return SP.CompressLogsSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            coords=kwargs.pop("coords", _COMPRESS_COORDS),
            **kwargs
        )

    def test_compress_ten_boards_in_one_batch(self):
        taps = []
        got = self._skill(taps).execute(snap=dict(self.HOME))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta["boards_crafted"], 10)
        self.assertEqual(got.delta["logs_consumed"], 40)
        # 页 → 子分类 → 木板格 → 9 次数量+ → 建造 → 关面板
        self.assertEqual(len(taps), 4 + 9 + 1 + 1)
        self.assertEqual(taps[0], (1992, 347))
        self.assertEqual(taps[1], (2230, 705))
        self.assertEqual(taps[2], (2065, 480))
        self.assertEqual(taps[3], (1650, 215))
        self.assertEqual(taps[4], (1820, 545))
        self.assertEqual(taps[-2], (1665, 635))
        self.assertEqual(taps[-1], (2205, 55))

    def test_single_board_skips_qty_plus(self):
        """want==1 时 craft_qty_plus 未验证也必须放行：一下都不该点 +。"""
        coords = dict(_COMPRESS_COORDS)
        coords.pop("craft_qty_plus")
        taps = []
        snap = {"scene_kind": "home", "inventory": {"log": 44}, "warehouse": {}}
        got = self._skill(taps, coords=coords).execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["boards_crafted"], 1)
        self.assertEqual(len(taps), 4 + 1 + 1)
        self.assertNotIn((1820, 545), taps)

    def test_refuses_outside_home(self):
        taps = []
        got = self._skill(taps).execute(snap={
            "scene_kind": "sandbox", "inventory": {"log": 900},
        })
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "WRONG_SCENE")
        self.assertEqual(taps, [])

    def test_no_target_when_logs_under_keep_line(self):
        taps = []
        snap = {
            "scene_kind": "home",
            "inventory": {"log": 20},
            "warehouse": {"log": 20},
        }
        got = self._skill(taps).execute(snap=snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertEqual(got.delta["logs_available"], 40)
        self.assertEqual(taps, [])          # 不开面板
        self.assertTrue(got.retryable)

    def test_unverified_coords_do_not_tap(self):
        coords = dict(_COMPRESS_COORDS)
        coords["craft_slot_boards"] = {"x": 1650, "y": 215, "verified": False}
        taps = []
        got = self._skill(taps, coords=coords).execute(snap=dict(self.HOME))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNVERIFIED_COORDS")
        self.assertIn("craft_slot_boards", got.reason)
        self.assertFalse(got.retryable)
        self.assertEqual(taps, [])

    def test_offline_settle_zero_returns_immediately(self):
        """settle_s==0 离线不睡：即使注入了 read_full 也不轮询等待。"""
        reads = []

        def read_full():
            reads.append(1)
            return {"scene_kind": "home", "inventory": {"log": 0, "boards": 10}}

        taps = []
        skill = SP.CompressLogsSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_full_fn=read_full,
            coords=_COMPRESS_COORDS,
            settle_s=0.0,
        )
        got = skill.execute(snap=dict(self.HOME))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["boards_crafted"], 10)
        self.assertEqual(reads, [])

    def test_real_machine_waits_and_uses_measured_gain(self):
        """settle_s>0：轮询看到 boards 涨够就提前收工，delta 用实测增量。"""
        state = {"boards": 0}

        def read_inv():
            state["boards"] = 10
            return {"inventory": {"log": 900, "boards": state["boards"]}}

        taps = []
        skill = SP.CompressLogsSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_inv_fn=read_inv,
            coords=_COMPRESS_COORDS,
            settle_s=0.01,
        )
        got = skill.execute(snap=dict(self.HOME))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["boards_crafted"], 10)
        self.assertEqual(taps[3], (1650, 215))

    def test_real_machine_refreshes_bag_after_craft(self):
        """真机造完开合一次背包，否则新木板读不到、存不回仓库。"""
        old = os.environ.pop("DS_COORDS_NO_PROBE", None)
        try:
            coords = dict(_COMPRESS_COORDS)
            coords["btn_bag"] = {"x": 2112, "y": 347, "verified": True}
            frames = {"n": 0}

            def read_inv():
                frames["n"] += 1
                return {"inventory": {"log": 900,
                                      "boards": 10 if frames["n"] >= 2 else 0}}

            taps = []
            skill = SP.CompressLogsSkill(
                tap_fn=lambda x, y=None: taps.append((x, y)),
                read_inv_fn=read_inv,
                coords=coords,
                settle_s=0.01,
            )
            got = skill.execute(snap=dict(self.HOME))
            self.assertTrue(got.ok, got)
            # 关制作面板 → 开背包 → 关背包
            self.assertEqual(taps[-3:], [(2205, 55), (2112, 347), (2205, 55)])
        finally:
            os.environ["DS_COORDS_NO_PROBE"] = "1"

    def test_offline_never_opens_bag(self):
        """离线（DS_COORDS_NO_PROBE）不点背包：单测绝不产生额外点击。"""
        coords = dict(_COMPRESS_COORDS)
        coords["btn_bag"] = {"x": 2112, "y": 347, "verified": True}
        taps = []
        got = self._skill(taps, coords=coords).execute(snap=dict(self.HOME))
        self.assertTrue(got.ok, got)
        self.assertNotIn((2112, 347), taps)
        self.assertEqual(len(taps), 4 + 9 + 1 + 1)


_UPGRADE_COORDS = {
    "btn_home_upgrade": {"x": 2145, "y": 700, "verified": True},
    "dlg_upgrade_confirm": {"x": 1515, "y": 855, "verified": True},
    "dlg_upgrade_close": {"x": 1840, "y": 130, "verified": True},
}


class _WalkMove(object):
    def __init__(self):
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        self.calls.append((list(target), arrive_dist))
        return {"ok": True, "arrived": True, "dist": 0.4}


class UpgradeWarehouseSkillTests(unittest.TestCase):
    """Phase 7b：家园仓库升星。容量没涨绝不假报成功。"""

    BEFORE = {
        "scene_kind": "home", "position": [0.0, 0.0, 0.0],
        "warehouse_capacity": 60, "warehouse_free_slots": 0,
    }

    def _skill(self, after, taps=None, move=None):
        return SP.UpgradeWarehouseSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_full_fn=lambda: dict(after),
            move_skill=move,
            coords=_UPGRADE_COORDS,
            settle_s=0.0,
        )

    def test_upgrade_success_when_capacity_grows(self):
        taps = []
        got = self._skill({"scene_kind": "home", "warehouse_capacity": 70},
                          taps).execute(snap=dict(self.BEFORE))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta["warehouse_capacity_before"], 60)
        self.assertEqual(got.delta["warehouse_capacity_after"], 70)
        self.assertEqual([x for x, _y in taps], [2145, 1515, 1840])

    def test_no_fake_success_when_capacity_flat(self):
        taps = []
        got = self._skill({"scene_kind": "home", "warehouse_capacity": 60},
                          taps).execute(snap=dict(self.BEFORE))
        self.assertFalse(got.ok, got)
        self.assertEqual(got.code, "STUCK")
        self.assertIn("不假报成功", got.reason)
        self.assertEqual(len(taps), 3)

    def test_no_fake_success_when_capacity_unreadable(self):
        taps = []
        got = self._skill({"scene_kind": "home"}, taps).execute(snap=dict(self.BEFORE))
        self.assertFalse(got.ok, got)
        self.assertEqual(got.code, "STUCK")

    def test_success_flag_from_full_read(self):
        taps = []
        got = self._skill({"scene_kind": "home", "warehouse_capacity": 60,
                           "home_upgrade_ok": True}, taps).execute(snap=dict(self.BEFORE))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")

    def test_walks_to_home_stock_before_tapping(self):
        move = _WalkMove()
        snap = dict(self.BEFORE)
        snap["nearby"] = [
            {"prefab": "home_stock", "x": 0.0, "z": 24.0, "dist": 24.0},
        ]
        self._skill({"scene_kind": "home", "warehouse_capacity": 70}, [],
                    move=move).execute(snap=snap)
        self.assertEqual(len(move.calls), 1)
        self.assertEqual(move.calls[0][1], 3.5)
        self.assertEqual(move.calls[0][0], [0.0, 0.0, 24.0])

    def test_no_walk_when_already_at_stock(self):
        move = _WalkMove()
        snap = dict(self.BEFORE)
        snap["nearby"] = [
            {"prefab": "home_stock", "x": 0.0, "z": 2.0, "dist": 2.0},
        ]
        self._skill({"scene_kind": "home", "warehouse_capacity": 70}, [],
                    move=move).execute(snap=snap)
        self.assertEqual(move.calls, [])

    def test_refuses_outside_home(self):
        taps = []
        got = self._skill({"scene_kind": "sandbox", "warehouse_capacity": 70},
                          taps).execute(snap={"scene_kind": "sandbox"})
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "WRONG_SCENE")
        self.assertEqual(taps, [])

    def test_unverified_coords_do_not_tap(self):
        coords = dict(_UPGRADE_COORDS)
        coords["dlg_upgrade_confirm"] = {"x": 1515, "y": 855, "verified": False}
        taps = []
        skill = SP.UpgradeWarehouseSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_full_fn=lambda: {"scene_kind": "home", "warehouse_capacity": 70},
            coords=coords,
        )
        got = skill.execute(snap=dict(self.BEFORE))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNVERIFIED_COORDS")
        self.assertEqual(taps, [])


class Phase7bCoordsTests(unittest.TestCase):
    """2026-12-11 实机标定的压板/升仓坐标。"""

    @staticmethod
    def _table():
        with open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def test_new_coords_verified_and_pixel_exact(self):
        table = self._table()
        expect = {
            "craft_cat_refine": (2065, 480),
            "craft_slot_boards": (1650, 215),
            "craft_qty_plus": (1820, 545),
            "btn_home_upgrade": (2145, 700),
            "dlg_upgrade_confirm": (1515, 855),
            "dlg_upgrade_close": (1840, 130),
        }
        for key, (x, y) in expect.items():
            ent = table.get(key)
            self.assertIsInstance(ent, dict, key)
            self.assertIs(ent.get("verified"), True, key)
            self.assertEqual(
                (int(round(float(ent["xf"]) * 2400)),
                 int(round(float(ent["yf"]) * 1080))),
                (x, y), key,
            )
            self.assertIn("2026-12-11", ent.get("note", ""), key)

    def test_registry_and_craft_path_wiring(self):
        reg = SP.build_registry()
        self.assertIsNotNone(reg.get("compress_logs"))
        self.assertIsNotNone(reg.get("upgrade_warehouse"))
        self.assertEqual(reg.get("compress_logs").name, "compress_logs")
        self.assertEqual(reg.get("upgrade_warehouse").name, "upgrade_warehouse")
        self.assertEqual(
            SP._craft_path("boards", "home"),
            ("craft_tab_science", "craft_cat_refine", "craft_slot_boards"),
        )
        self.assertIsNone(SP._craft_path("boards", "sandbox"))
        self.assertEqual(SP.LOGS_PER_BOARD, 4)


class Phase7cCoordsTests(unittest.TestCase):
    """2026-12-11 实机点验的营火/建筑分类/木箱坐标。"""

    @staticmethod
    def _table():
        with open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def test_campfire_and_town_coords_verified_and_pixel_exact(self):
        table = self._table()
        expect = {
            "craft_slot_campfire": (1660, 108),
            "craft_cat_town": (2072, 865),
            "craft_slot_treasurechest": (1660, 108),
        }
        for key, (x, y) in expect.items():
            ent = table.get(key)
            self.assertIsInstance(ent, dict, key)
            self.assertIs(ent.get("verified"), True, key)
            self.assertEqual(
                (int(round(float(ent["xf"]) * 2400)),
                 int(round(float(ent["yf"]) * 1080))),
                (x, y), key,
            )
            self.assertIn("2026-12-11", ent.get("note", ""), key)

    def test_craft_paths_and_chinese_names(self):
        self.assertEqual(
            SP.CRAFT_CATEGORY["campfire"],
            ("craft_tab_fire", "craft_cat_light", "craft_slot_campfire"),
        )
        self.assertEqual(
            SP.CRAFT_CATEGORY_SANDBOX["campfire"],
            ("craft_tab_fire_sandbox", "craft_cat_light", "craft_slot_campfire"),
        )
        self.assertEqual(
            SP.CRAFT_CATEGORY["treasurechest"],
            ("craft_tab_fire", "craft_cat_town", "craft_slot_treasurechest"),
        )
        # 木箱只在家园造，沙盒表里绝不能有它。
        self.assertIsNone(SP.CRAFT_CATEGORY_SANDBOX.get("treasurechest"))
        self.assertEqual(SP._CRAFT_CN["campfire"], "营火")
        self.assertEqual(SP._CRAFT_CN["treasurechest"], "木箱")
        self.assertEqual(SP.CRAFT_RECIPES["campfire"], {"cutgrass": 3, "log": 2})
        self.assertEqual(SP.CRAFT_RECIPES["treasurechest"], {"boards": 3})
        # 红线不回归：付费地皮入口永久 false。
        self.assertIs(self._table()["craft_slot_6"]["verified"], False)


class BagSurplusTests(unittest.TestCase):
    """Run #12：BAG_FULL 乒乓的根因——杂物表漏了吃的，半残火把又无人精简。"""

    COORDS = {
        "warehouse_open": {"x": 585, "y": 860, "verified": True},
        "warehouse_deposit_log": {"x": 1860, "y": 214, "verified": True},
        "warehouse_close_left": {"x": 934, "y": 74, "verified": True},
        "panel_close": {"x": 2205, "y": 55, "verified": True},
    }

    @staticmethod
    def _cell(slot):
        # 背包格原点 (1591, 216)，步长 (134, 131)，5 列。
        return (1591 + (slot % 5) * 134, 216 + (slot // 5) * 131)

    def _house(self, taps, after):
        return SP.WarehouseSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            coords=self.COORDS, settle_s=0,
            read_full_fn=lambda: dict(after),
        )

    def test_junk_table_covers_common_bag_clutter(self):
        for prefab in ("berries", "red_cap", "smallmeat", "monstermeat"):
            self.assertIn(prefab, SP.JUNK_PREFABS, prefab)
            self.assertTrue(SP._is_junk(prefab), prefab)
            self.assertNotIn(prefab, SP.PROTECTED_PREFABS, prefab)
        # 保护契约一个都不许动。
        for prefab in ("axe", "torch", "twigs", "flint", "cutgrass", "shovel",
                       "spear", "armorwood", "armorgrass", "carrot"):
            self.assertIn(prefab, SP.PROTECTED_PREFABS, prefab)
            self.assertFalse(SP._is_junk(prefab), prefab)

    def test_food_and_caps_are_deposited_as_junk(self):
        taps = []
        house = self._house(taps, {"inventory": {"torch": 1}, "scene_kind": "home"})
        snap = {
            "inventory": {
                "berries": 5, "red_cap": 3, "smallmeat": 2, "monstermeat": 2,
                "torch": 1,
            },
            "inventory_items": [
                {"prefab": "berries", "slot": 0, "num": 5, "bag_type": 1},
                {"prefab": "red_cap", "slot": 1, "num": 3, "bag_type": 1},
                {"prefab": "smallmeat", "slot": 2, "num": 2, "bag_type": 1},
                {"prefab": "monstermeat", "slot": 3, "num": 2, "bag_type": 1},
                {"prefab": "torch", "slot": 4, "num": 1, "bag_type": 1},
            ],
            "bag_free_slots": 0,
            "scene_kind": "home",
        }
        got = SP.FreeBagSkill(house).execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["deposited"], 0)
        self.assertEqual(got.delta["junk"],
                         {"berries": 5, "red_cap": 3, "smallmeat": 2, "monstermeat": 2})
        for slot in (0, 1, 2, 3):
            self.assertIn(self._cell(slot), taps)
        # 只有 1 根火把，未超上限，不许动。
        self.assertNotIn(self._cell(4), taps)

    def test_surplus_torches_never_go_into_warehouse(self):
        """新契约：多余半残火把绝不进仓库，交给家园的 drop_surplus 丢地上。

        仓库格留给原木/关键物资。清包路径连存火把的面板都不许开。
        """
        taps = []
        house = self._house(taps, {"inventory": {"torch": 5}, "scene_kind": "home"})
        snap = {
            "inventory": {"torch": 5},
            "inventory_items": [
                {"prefab": "torch", "slot": 0, "num": 1, "bag_type": 1, "dur": 95},
                {"prefab": "torch", "slot": 1, "num": 1, "bag_type": 1, "dur": 80},
                {"prefab": "torch", "slot": 2, "num": 1, "bag_type": 1, "dur": 30},
                {"prefab": "torch", "slot": 3, "num": 1, "bag_type": 1, "dur": 15},
                {"prefab": "torch", "slot": 4, "num": 1, "bag_type": 1, "dur": 5},
            ],
            "bag_free_slots": 1,
            "scene_kind": "home",
        }
        got = SP.FreeBagSkill(house).execute(snap=snap)
        self.assertFalse(got.ok, got)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertEqual(taps, [])
        # PROTECTED_PREFABS 契约不变：直接点名 torch 仍被拦住。
        blocked = house.execute(snap=snap, targets=["torch"])
        self.assertFalse(blocked.ok, blocked)
        self.assertEqual(blocked.code, "NO_TARGET")
        self.assertEqual(taps, [])

    def test_two_torches_kept_and_direct_target_still_blocked(self):
        taps = []
        house = self._house(taps, {"inventory": {"torch": 2}})
        snap = {
            "inventory": {"torch": 2},
            "inventory_items": [
                {"prefab": "torch", "slot": 0, "num": 1, "bag_type": 1, "dur": 90},
                {"prefab": "torch", "slot": 1, "num": 1, "bag_type": 1, "dur": 20},
            ],
            "bag_free_slots": 1,
            "scene_kind": "home",
        }
        got = SP.FreeBagSkill(house).execute(snap=snap)
        self.assertFalse(got.ok, got)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertEqual(taps, [])
        # 不传 surplus_keep 时，直接拿 targets=["torch"] 仍被 PROTECTED_PREFABS 拦住。
        blocked = house.execute(snap=snap, targets=["torch"])
        self.assertFalse(blocked.ok, blocked)
        self.assertEqual(blocked.code, "NO_TARGET")
        self.assertEqual(taps, [])

    def test_armorgrass_pruned_only_when_wood_armor_owned(self):
        taps = []
        house = self._house(taps, {"inventory": {"armorwood": 1, "twigs": 4}})
        with_wood = {
            "inventory": {"armorwood": 1, "armorgrass": 2, "twigs": 4},
            "inventory_items": [
                {"prefab": "armorwood", "slot": 0, "num": 1, "bag_type": 1, "dur": 100},
                {"prefab": "armorgrass", "slot": 1, "num": 1, "bag_type": 1, "dur": 60},
                {"prefab": "armorgrass", "slot": 2, "num": 1, "bag_type": 1, "dur": 20},
                {"prefab": "twigs", "slot": 3, "num": 4, "bag_type": 1},
            ],
            "bag_free_slots": 0,
            "scene_kind": "home",
        }
        got = SP.FreeBagSkill(house).execute(snap=with_wood)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["deposited"], 0)
        self.assertEqual(got.delta["junk"], {"armorgrass": 2})
        self.assertIn(self._cell(1), taps)
        self.assertIn(self._cell(2), taps)
        self.assertNotIn(self._cell(0), taps)

        # 没有木甲就别清草甲，不然夜里裸奔。
        bare_taps = []
        bare = SP.WarehouseSkill(
            tap_fn=lambda x, y=None: bare_taps.append((x, y)),
            coords=self.COORDS, settle_s=0,
            read_full_fn=lambda: {"inventory": {"armorgrass": 2, "twigs": 4}},
        )
        no_wood = {
            "inventory": {"armorgrass": 2, "twigs": 4},
            "inventory_items": [
                {"prefab": "armorgrass", "slot": 1, "num": 1, "bag_type": 1, "dur": 60},
                {"prefab": "armorgrass", "slot": 2, "num": 1, "bag_type": 1, "dur": 20},
                {"prefab": "twigs", "slot": 3, "num": 4, "bag_type": 1},
            ],
            "bag_free_slots": 0,
            "scene_kind": "home",
        }
        kept = SP.FreeBagSkill(bare).execute(snap=no_wood)
        self.assertFalse(kept.ok, kept)
        self.assertEqual(kept.code, "NO_TARGET")
        self.assertEqual(bare_taps, [])


class DropSurplusSkillTests(unittest.TestCase):
    """多余半残火把丢地上：留最高耐久 2 根，只在家园丢，绝不进仓库。"""

    COORDS = {
        "btn_bag": {"xf": 0.88, "yf": 0.3213, "verified": True},
        "panel_close": {"xf": 0.9187, "yf": 0.0509, "verified": True},
        "bag_menu_drop": {"xf": 0.835, "yf": 0.337963, "verified": True},
    }
    BAG = (2112, 347)
    CLOSE = (2205, 55)
    DROP = (2004, 365)

    @staticmethod
    def _cell(slot):
        # 背包格原点 (1591, 216)，步长 (134, 131)，5 列。
        return (1591 + (slot % 5) * 134, 216 + (slot // 5) * 131)

    @staticmethod
    def _snap(torch_durs, scene="home", **over):
        rows = [
            {"prefab": "torch", "slot": slot, "num": 1, "bag_type": 1, "dur": dur}
            for slot, dur in enumerate(torch_durs)
        ]
        snap = {
            "scene_kind": scene,
            "inventory": {"torch": len(torch_durs)},
            "inventory_items": rows,
            "bag_free_slots": 1,
        }
        snap.update(over)
        return snap

    def _skill(self, taps, **kwargs):
        kwargs.setdefault("coords", self.COORDS)
        return SP.DropSurplusSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)), settle_s=0, **kwargs)

    def test_keeps_two_freshest_and_drops_the_rest(self):
        taps = []
        got = self._skill(taps).execute(snap=self._snap([95, 80, 30, 15, 5]))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta, {"dropped": {"torch": 3}})
        self.assertEqual(taps[0], self.BAG)
        self.assertEqual(taps[-1], self.CLOSE)
        for slot in (2, 3, 4):
            self.assertIn(self._cell(slot), taps)
        for slot in (0, 1):
            self.assertNotIn(self._cell(slot), taps)
        self.assertEqual(taps.count(self.DROP), 3)

    def test_two_torches_untouched_without_opening_panel(self):
        taps = []
        got = self._skill(taps).execute(snap=self._snap([95, 80]))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertEqual(got.delta, {})
        self.assertEqual(taps, [])

    def test_sandbox_and_unknown_scene_never_drop_gear(self):
        for scene in ("sandbox", "unknown", None):
            taps = []
            got = self._skill(taps).execute(snap=self._snap([95, 80, 30], scene=scene))
            self.assertFalse(got.ok, got)
            self.assertEqual(got.code, "WRONG_SCENE")
            self.assertEqual(taps, [], scene)

    def test_ignores_hand_slot_and_extra_bag(self):
        # 背包 2 根 + 手上 1 根 + 额外包 1 根：主背包没超上限，不许动。
        snap = {
            "scene_kind": "home",
            "inventory": {"torch": 4},
            "inventory_items": [
                {"prefab": "torch", "slot": 0, "num": 1, "bag_type": 1, "dur": 90},
                {"prefab": "torch", "slot": 1, "num": 1, "bag_type": 1, "dur": 80},
                {"prefab": "torch", "slot": 8, "num": 1, "bag_type": 3, "dur": 70},
                {"prefab": "torch", "slot": 0, "num": 1, "bag_type": 4, "dur": 60},
            ],
            "bag_free_slots": 4,
        }
        taps = []
        got = self._skill(taps).execute(snap=snap)
        self.assertEqual(got.code, "NO_TARGET", got)
        self.assertEqual(taps, [])

    def test_prefers_dynamic_drop_button_over_static_coord(self):
        import nightwatch as NW
        calls = []
        taps = []
        real = NW._menu_button

        def fake(img, index=0, roi=(1850, 20, 2300, 400)):
            calls.append((index, roi))
            return (2004, 351)

        NW._menu_button = fake
        try:
            got = self._skill(taps, grab_fn=lambda: object()).execute(
                snap=self._snap([95, 80, 30]))
        finally:
            NW._menu_button = real
        self.assertTrue(got.ok, got)
        self.assertTrue(calls, "应当用 nightwatch._menu_button 动态定位")
        self.assertEqual(calls[0][0], 2)                 # 第 3 颗黄按钮=丢弃
        self.assertEqual(calls[0][1], (1850, 20, 2300, 700))
        self.assertIn((2004, 351), taps)
        self.assertNotIn(self.DROP, taps)

    def test_falls_back_to_verified_coord_when_dynamic_locate_misses(self):
        import nightwatch as NW
        taps = []
        real = NW._menu_button
        NW._menu_button = lambda img, index=0, roi=None: None
        try:
            got = self._skill(taps, grab_fn=lambda: object()).execute(
                snap=self._snap([95, 80, 30]))
        finally:
            NW._menu_button = real
        self.assertTrue(got.ok, got)
        self.assertIn(self.DROP, taps)

    def test_no_drop_point_closes_bag_and_never_blind_taps(self):
        taps = []
        coords = dict(self.COORDS)
        coords["bag_menu_drop"] = {"xf": 0.835, "yf": 0.337963, "verified": False}
        got = self._skill(taps, coords=coords).execute(snap=self._snap([95, 80, 30]))
        self.assertFalse(got.ok, got)
        self.assertEqual(got.code, "DROP_UNVERIFIED")
        self.assertEqual(got.delta, {"dropped": {"torch": 0}})
        self.assertIn(self.BAG, taps)
        self.assertIn(self._cell(2), taps)      # 点了低耐久格子看菜单
        self.assertIn(self.CLOSE, taps)         # 安全关包
        self.assertEqual(taps.count((2004, 365)), 0)

    def test_unverified_bag_or_close_refuses_to_open(self):
        for key in ("btn_bag", "panel_close"):
            coords = dict(self.COORDS)
            coords[key] = {"xf": 0.5, "yf": 0.5, "verified": False}
            taps = []
            got = self._skill(taps, coords=coords).execute(snap=self._snap([95, 80, 30]))
            self.assertFalse(got.ok, got)
            self.assertEqual(got.code, "UNVERIFIED_COORDS", key)
            self.assertEqual(taps, [])

    def test_stops_when_reread_shows_no_drop(self):
        """读数没掉说明这一下没生效：不许拿旧格子坐标继续连点。"""
        taps = []
        frozen = self._snap([95, 80, 30, 20])
        got = self._skill(taps, read_inv_fn=lambda: frozen).execute(snap=frozen)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"dropped": {"torch": 0}})
        self.assertEqual(taps.count(self.DROP), 1)
        self.assertIn(self.CLOSE, taps)

    def test_rereads_bag_between_drops(self):
        taps = []
        state = {"snap": self._snap([95, 80, 30, 20, 10])}
        reads = []

        def read_inv():
            reads.append(1)
            return state["snap"]

        def tap(x, y=None):
            taps.append((x, y))
            if (x, y) == self.DROP:
                # 丢一根：明细同步减一行，模拟面板刷新后的重读。
                rows = list(state["snap"]["inventory_items"])
                rows.pop()
                inv = dict(state["snap"]["inventory"])
                inv["torch"] = len(rows)
                state["snap"] = dict(state["snap"], inventory_items=rows, inventory=inv)

        skill = SP.DropSurplusSkill(
            tap_fn=tap, coords=self.COORDS, settle_s=0, read_inv_fn=read_inv)
        got = skill.execute(snap=state["snap"])
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"dropped": {"torch": 3}})
        self.assertEqual(taps.count(self.DROP), 3)
        self.assertGreaterEqual(len(reads), 2)

    def test_caps_drops_at_twelve(self):
        taps = []
        snap = self._snap([100 - i for i in range(20)])
        got = self._skill(taps).execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"dropped": {"torch": 12}})
        self.assertEqual(taps.count(self.DROP), 12)

    def test_close_x_gate_respected(self):
        taps = []
        got = self._skill(taps, has_close_x_fn=lambda: False).execute(
            snap=self._snap([95, 80, 30]))
        self.assertTrue(got.ok, got)
        self.assertNotIn(self.CLOSE, taps)

    def test_registry_registers_drop_surplus(self):
        reg = SP.build_registry()
        skill = reg.get("drop_surplus")
        self.assertIsNotNone(skill)
        self.assertEqual(skill.name, "drop_surplus")
        self.assertEqual(skill.keep_max, {"torch": 2})
        live = SP.build_registry(tap_fn=lambda *a: None, has_close_x_fn=lambda: True)
        self.assertTrue(callable(live.get("drop_surplus").has_close_x_fn))
        self.assertGreater(live.get("drop_surplus").settle_s, 0)
        # 保护契约没动：torch 仍在 PROTECTED_PREFABS 里，存仓路径不能点名它。
        self.assertIn("torch", SP.PROTECTED_PREFABS)
        self.assertEqual(SP.SURPLUS_KEEP_MAX, {})


class ExpectationTests(unittest.TestCase):
    def test_three_strikes_write_diagnostic(self):
        fd, path = tempfile.mkstemp(prefix="esc-", suffix=".json")
        os.close(fd)
        os.remove(path)
        try:
            mon = CAMP.ExpectationMonitor(path=path, max_strikes=3, no_progress_seconds=180)
            bad = SB.SkillResult(
                False, "NO_DURABILITY_DROP", {"swings": 5}, 0.1,
                "耐久没掉", True,
            )
            snap = {"scene_kind": "home", "hp": 140, "sanity": 140, "hunger": 160}
            camp = {"name": "wood_20_stacks", "stage": "SANDBOX_WORK", "target_logs": 400}
            first = mon.observe(bad, snap, camp, skill="woodcut")
            second = mon.observe(bad, snap, camp, skill="woodcut")
            self.assertFalse(first["escalate"])
            self.assertFalse(second["escalate"])
            third = mon.observe(bad, snap, camp, skill="woodcut")
            self.assertTrue(third["escalate"])
            self.assertTrue(os.path.exists(path))
            doc = json.load(open(path, encoding="utf-8"))
            self.assertIn("reason", doc)
            self.assertIn("campaign", doc)
            self.assertEqual(doc["campaign"]["name"], "wood_20_stacks")
            self.assertIn("recent_results", doc)
            self.assertGreaterEqual(len(doc["recent_results"]), 3)
            self.assertLessEqual(len(doc["recent_results"]), 10)
            self.assertIn("last_snap_summary", doc)
            self.assertTrue(doc["suggested_actions"])
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_unknown_ui_escalates_immediately(self):
        fd, path = tempfile.mkstemp(prefix="esc-ui-", suffix=".json")
        os.close(fd)
        os.remove(path)
        try:
            mon = CAMP.ExpectationMonitor(path=path, max_strikes=3)
            bad = SB.SkillResult(False, "UNKNOWN_UI", {}, 0.0, "未知面板", False)
            got = mon.observe(bad, {"panel": "???"}, {"name": "wood_20_stacks"}, skill="clear_panel")
            self.assertTrue(got["escalate"])
            doc = json.load(open(path, encoding="utf-8"))
            self.assertIn("UNKNOWN_UI", doc["reason"])
        finally:
            if os.path.exists(path):
                os.remove(path)


class WiringTests(unittest.TestCase):
    def test_preflight_orders_materials_before_craft(self):
        fd, path = tempfile.mkstemp(prefix="camp-order-", suffix=".json")
        os.close(fd)
        os.remove(path)
        try:
            planner = CAMP.CampaignPlanner(path=path)
            planner.plan_wood_campaign(target_stacks=20, home_level=4)
            empty = {
                "scene_kind": "home",
                "home_level": 4,
                "hp": 140, "sanity": 140, "hunger": 160,
                "inventory": {},
                "bag_free_slots": 20,
            }
            skills = planner.check_preflight(empty)["prep_skills"]
            for gather in ("gather_twigs", "gather_flint", "gather_cutgrass"):
                self.assertLess(skills.index(gather), skills.index("craft_axe"))
                self.assertLess(skills.index(gather), skills.index("craft_torch"))
            self.assertLess(skills.index("craft_axe"), skills.index("craft_torch"))
            tight = dict(empty, bag_free_slots=1)
            tight_skills = planner.check_preflight(tight)["prep_skills"]
            self.assertEqual(tight_skills[0], "free_bag_slots")
            self.assertLess(tight_skills.index("free_bag_slots"), tight_skills.index("gather_twigs"))
            self.assertIn("craft_axe", CAMP.STAGE_WHITELIST["SANDBOX_WORK"])
            self.assertIn("craft_torch", CAMP.STAGE_WHITELIST["SANDBOX_WORK"])
            self.assertIn("enter_sandbox", CAMP.STAGE_WHITELIST["PREFLIGHT_PREP"])
            ready = dict(empty, inventory={
                "axe": 2, "torch": 2, "twigs": 20, "flint": 12, "cutgrass": 12,
            }, bag_free_slots=9)
            self.assertTrue(planner.check_preflight(ready)["ready"])
            self.assertEqual(planner.next_stage(ready), "SANDBOX_WORK")
            allowed = list(planner.allowed_skills(ready))
            self.assertEqual(allowed[0], "enter_sandbox")
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_campaign_registry_covers_all_rule_and_stage_skills(self):
        reg = SP.build_registry()
        names = set(reg.names())
        needed = {
            "escape_home", "eat_recovery", "night_hold", "clear_panel",
            "return_home_deposit", "rest_home", "warehouse_deposit",
            "woodcut", "equip", "idle", "enter_sandbox",
            "craft_axe", "craft_torch",
        }
        for seq in CAMP.STAGE_WHITELIST.values():
            needed.update(seq)
        for spec in CAMP.PREFLIGHT_SPEC:
            needed.add(spec["skill"])
        self.assertTrue(needed <= names, sorted(needed - names))
        # 沙盒回仓先撤离，家园才存木。两个名字不能是同一个不会分支的对象。
        self.assertIsNot(reg.get("return_home_deposit"), reg.get("warehouse_deposit"))
        home = reg.get("return_home_deposit").execute(
            snap={"scene_kind": "home", "inventory": {"log": 0}},
            coords={
                "warehouse_open": {"verified": False},
                "warehouse_deposit_log": {"verified": False},
            },
        )
        self.assertEqual(home.code, "UNVERIFIED_COORDS")
        taps = []
        branched = SP.build_registry(tap_fn=lambda *a: taps.append(a))
        fled = branched.get("return_home_deposit").execute(
            snap={"scene_kind": "sandbox", "position": [1, 0, 2]},
        )
        self.assertEqual(fled.code, "OK")
        self.assertEqual(len(taps), 2)

        import loop
        import perception as perc_mod
        made = []
        real = perc_mod.Perception

        class Wrap(real):
            def __init__(self, *a, **k):
                made.append(self)
                super().__init__(*a, **k)

        old = perc_mod.Perception
        perc_mod.Perception = Wrap
        try:
            import argparse
            ns = argparse.Namespace(
                campaign="wood_20_stacks", dry_run=True, ticks=5,
                goal="入库", perceive_ttl=12.0,
            )
            code = loop.run_campaign(ns)
        finally:
            perc_mod.Perception = old
        self.assertEqual(code, 0)
        self.assertEqual(len(made), 1, "Perception 应在循环外建一次，而不是每 tick 重建")
        self.assertIsNone(made[0].clock_fn)
        self.assertIsNone(made[0].gs)


class BagSplitTests(unittest.TestCase):
    def test_home_stock_does_not_inflate_carry_and_hand_comes_from_equipbag(self):
        import gamestate_fast as GS
        rows = [
            {"obj": 1, "bag_key": 1, "bag_type": 1, "prefab": "log", "num": 20,
             "slot": 2, "left": 0, "name": "STRINGS.NAMES.LOG"},
            {"obj": 2, "bag_key": 3, "bag_type": 3, "prefab": "axe", "num": 1,
             "slot": 0, "left": 56, "equip_slot": 1, "name": "STRINGS.NAMES.AXE"},
            {"obj": 3, "bag_key": 10, "bag_type": 10, "prefab": "log", "num": 20,
             "slot": 0, "left": 0, "name": "STRINGS.NAMES.LOG"},
            {"obj": 4, "bag_key": 6, "bag_type": 1, "prefab": "torch", "num": 1,
             "slot": 16, "left": 20, "name": "STRINGS.NAMES.TORCH"},
            {"obj": 5, "bag_key": 6, "bag_type": 6, "prefab": None, "num": 3500,
             "name": "缺失名字", "slot": 2, "left": 0},
        ]
        got = GS.split_bag_items(rows, saw_warehouse=True, unlock_size=0)
        self.assertEqual(got["count"].get("log"), 20)
        self.assertEqual(got["count"].get("axe"), 1)
        self.assertNotIn("torch", got["count"])
        self.assertEqual(got["warehouse"].get("log"), 20)
        self.assertEqual(got["warehouse"].get("缺失名字"), 3500)
        self.assertEqual(got["equipped"]["prefab"], "axe")
        self.assertEqual(got["equipped"]["dur"], 56)
        self.assertEqual(got["equipped_items"][0]["bag_type"], GS.BAG_EQUIP)
        self.assertIsNone(got["bag_unlock_size"])
        unseen = GS.split_bag_items(rows, saw_warehouse=False, unlock_size=20)
        self.assertIsNone(unseen["warehouse"])
        self.assertEqual(unseen["bag_unlock_size"], 20)
        self.assertEqual(GS.bag_type_name(3), "Equipbag")
        self.assertEqual(GS.bag_type_name(10), "HomeResource")

    def test_warehouse_bag_type_stays_out_of_carry_and_house_obj_not_doubled(self):
        import gamestate_fast as GS
        rows = [
            {"obj": 100, "bag_key": 1, "bag_type": 10, "prefab": "log", "num": 32,
             "slot": 0, "left": 0, "name": "STRINGS.NAMES.LOG"},
            {"obj": 101, "bag_key": 1, "bag_type": 11, "prefab": "log", "num": 8,
             "slot": 1, "left": 0, "name": "STRINGS.NAMES.LOG"},
            {"obj": 102, "bag_key": 1, "bag_type": 6, "prefab": "log", "num": 4,
             "slot": 2, "left": 0, "name": "STRINGS.NAMES.LOG"},
            {"obj": 200, "bag_key": 10, "bag_type": 10, "prefab": "log", "num": 32,
             "slot": 0, "left": 0, "name": "STRINGS.NAMES.LOG"},
            {"obj": 200, "bag_key": 11, "bag_type": 11, "prefab": "log", "num": 32,
             "slot": 1, "left": 0, "name": "STRINGS.NAMES.LOG"},
            {"obj": 300, "bag_key": 1, "bag_type": 1, "prefab": "twigs", "num": 2,
             "slot": 3, "left": 0, "name": "STRINGS.NAMES.TWIGS"},
        ]
        got = GS.split_bag_items(rows, saw_warehouse=True)
        self.assertNotIn("log", got["count"])
        self.assertEqual(got["count"].get("twigs"), 2)
        self.assertEqual(got["warehouse"].get("log"), 32)
        self.assertEqual(
            [it.get("prefab") for it in got["items"]],
            ["twigs"],
        )


class EquipFlowTests(unittest.TestCase):
    def test_already_equipped_does_not_tap(self):
        taps = []
        skill = SP.EquipSkill(tap_fn=lambda *a: taps.append(a), settle_s=0)
        result = skill.execute("axe", snap={"equipped": "axe", "inventory": {"axe": 1}})
        self.assertTrue(result.ok)
        self.assertEqual(result.code, "OK")
        self.assertEqual(taps, [])

    def test_no_slot_refuses_without_tapping(self):
        taps = []
        skill = SP.EquipSkill(tap_fn=lambda *a: taps.append(a), settle_s=0)
        result = skill.execute("axe", snap={"equipped": None, "inventory": {"axe": 1}})
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "EQUIP_UNVERIFIED")
        self.assertEqual(taps, [])

    def test_slot_menu_and_memory_verify(self):
        taps = []

        def tap(x, y=None):
            taps.append((x, y))

        skill = SP.EquipSkill(
            tap_fn=tap,
            read_fast_fn=lambda: {"equipped": {"prefab": "axe", "dur": 56}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131, settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "torch", "dur": 100},
            "inventory": {"axe": 1},
            "inventory_items": [{"prefab": "axe", "slot": 8, "num": 1, "bag_type": 1}],
        }
        result = skill.execute("axe", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.delta["equipped"], "axe")
        self.assertEqual(result.delta["via"], "bag")
        self.assertEqual(taps, [(2112, 347), (1993, 347), (2005, 61), (2205, 55)])

    def test_hotbar_hit_taps_once_and_skips_bag(self):
        taps = []
        skill = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=lambda: {"equipped": {"prefab": "torch", "dur": 80}},
            coords={"hotbar_slot_0": {"x": 748, "y": 980, "verified": True}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            settle_s=0, hotbar_settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "axe", "dur": 56},
            "inventory": {"torch": 1, "axe": 1},
            "inventory_items": [{"prefab": "torch", "slot": 16, "dur": 80, "num": 1}],
            "hotbar_items": [{"slot": 0, "prefab": "torch", "dur": 80, "kind": "quick"}],
        }
        result = skill.execute("torch", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta.get("via"), "hotbar")
        self.assertEqual(result.delta.get("equipped"), "torch")
        self.assertEqual(taps, [(748, 980)])
        self.assertNotIn((2112, 347), taps)

    def test_missing_hotbar_falls_back_to_bag(self):
        taps = []
        skill = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=lambda: {"equipped": {"prefab": "axe", "dur": 56}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131, settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "torch", "dur": 20},
            "inventory": {"axe": 1},
            "inventory_items": [{"prefab": "axe", "slot": 8, "num": 1, "bag_type": 1}],
            "hotbar_items": [{"slot": 0, "prefab": "torch", "dur": 20, "kind": "quick"}],
        }
        result = skill.execute("axe", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta.get("via"), "bag")
        self.assertEqual(taps, [(2112, 347), (1993, 347), (2005, 61), (2205, 55)])

    def test_hotbar_tap_miss_falls_back_to_bag(self):
        taps = []
        seen = {"n": 0}

        def read_fast():
            seen["n"] += 1
            if seen["n"] == 1:
                return {"equipped": {"prefab": "axe", "dur": 56}}
            return {"equipped": {"prefab": "torch", "dur": 80}}

        skill = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=read_fast,
            coords={"hotbar_slot_0": {"x": 748, "y": 980, "verified": True}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131, settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "axe", "dur": 56},
            "inventory": {"torch": 1},
            "inventory_items": [{"prefab": "torch", "slot": 4, "dur": 80, "num": 1}],
            "hotbar_items": [{"slot": 0, "prefab": "torch", "dur": 80, "kind": "quick"}],
        }
        result = skill.execute("torch", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta.get("via"), "bag")
        self.assertEqual(taps[0], (748, 980))
        # slot 4 = 列 4 行 0 → (2127, 216)
        self.assertEqual(taps[1:], [(2112, 347), (2127, 216), (2005, 61), (2205, 55)])

    def test_dying_hotbar_torch_equips_fresh_one_from_bag(self):
        taps = []
        skill = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=lambda: {"equipped": {"prefab": "torch", "dur": 100}},
            coords={"hotbar_slot_0": {"x": 748, "y": 980, "verified": True}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131, settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "axe", "dur": 56},
            "inventory": {"torch": 2},
            "inventory_items": [
                {"prefab": "torch", "slot": 16, "dur": 20, "num": 1, "item_obj_id": 219},
                {"prefab": "torch", "slot": 8, "dur": 100, "num": 1, "item_obj_id": 214},
            ],
            "hotbar_items": [{
                "slot": 0, "prefab": "torch", "dur": 20, "kind": "quick", "item_obj_id": 219,
            }],
        }
        result = skill.execute("torch", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta.get("via"), "bag")
        self.assertNotIn((748, 980), taps)
        # slot 8 = 列 3 行 1，不是快捷栏那把耐久 20 的 slot 16。
        self.assertEqual(taps, [(2112, 347), (1993, 347), (2005, 61), (2205, 55)])


class Phase3aWiringTests(unittest.TestCase):
    def test_scene_kind_from_nearby_and_zone_cache(self):
        class GS:
            def __init__(self):
                self.zone = 111
                self.nearby = [{"prefab": "home_stock", "name": "仓库"}]

            def read_states(self, allow_discover=False, units=False, inventory=False):
                st = {
                    "health": 140, "hunger": 160, "sanity": 140,
                    "position": [1.0, 0.0, 8.0],
                    "in_world": True,
                    "zone_id": self.zone,
                }
                if units:
                    st["nearby"] = list(self.nearby)
                return st

        gs = GS()
        p = PERC.Perception(gs_mod=gs, home_level=4)
        p._full = {"stale": True}
        p._full_ts = 1.0
        full = p.read_full(force=True)
        self.assertEqual(full["scene_kind"], "home")
        self.assertEqual(p._last_scene, "home")
        # 同 zone、原地快读复用最近一次明确场景，不再按 zone_id 永久缓存。
        self.assertEqual(p.read_fast()["scene_kind"], "home")

        wild = PERC.Perception(gs_mod=None)
        self.assertEqual(wild._scene_kind({
            "nearby": [{"prefab": "evergreen_new", "actions": [5, 248]}],
            "zone_id": 9,
        }), "sandbox")
        self.assertEqual(wild._scene_kind({"zone_id": 9}), "sandbox")
        self.assertEqual(wild._scene_kind({"nearby": []}), "unknown")
        self.assertEqual(wild._scene_kind({"zone_id": 404}), "unknown")

        fresh = PERC.Perception(gs_mod=None)
        fresh._full = {"keep": 1}
        fresh._full_ts = 5.0
        fresh._scene_kind({"zone_id": 42, "scene_kind": "sandbox"})
        self.assertEqual(fresh._full, {"keep": 1})
        fresh._scene_kind({"zone_id": 43, "nearby": [{"prefab": "tree_marsh"}]})
        self.assertIsNone(fresh._full)
        self.assertEqual(fresh._last_zone_id, 43)

    def test_same_zone_teleport_or_loading_rejudges_sandbox(self):
        """家园与沙盒实机共用 zone_id。大瞬移/加载后必须丢掉 home 记忆。"""
        zone = 1297858224

        class GS:
            def __init__(self):
                self.pos = [15.0, 0.0, 17.0]
                self.nearby = [{"prefab": "home_stock", "name": "仓库"}]
                self.in_world = True

            def read_states(self, allow_discover=False, units=False, inventory=False):
                st = {
                    "health": 140, "hunger": 160, "sanity": 140,
                    "position": list(self.pos),
                    "in_world": self.in_world,
                    "zone_id": zone,
                }
                if units:
                    st["nearby"] = list(self.nearby)
                return st

        gs = GS()
        p = PERC.Perception(gs_mod=gs, home_level=4)
        home = p.read_full(force=True)
        self.assertEqual(home["scene_kind"], "home")
        self.assertEqual(home["zone_id"], zone)
        self.assertEqual(p._last_scene, "home")

        # 同 zone 小位移，快读仍复用家园。
        gs.pos = [16.0, 0.0, 18.0]
        self.assertEqual(p.read_fast()["scene_kind"], "home")

        # 瞬移到沙盒坐标，zone 不变。快读必须失效，全量靠野外单位重判。
        gs.pos = [-92.0, 0.0, 191.0]
        gs.nearby = [{"prefab": "evergreen_new", "actions": [5, 248]}]
        fast = p.read_fast()
        self.assertEqual(fast["scene_kind"], "unknown")
        self.assertEqual(fast["zone_id"], zone)
        self.assertIsNone(p._last_scene)
        wild = p.read_full(force=True)
        self.assertEqual(wild["scene_kind"], "sandbox")
        self.assertEqual(wild["zone_id"], zone)
        self.assertEqual(p._last_scene, "sandbox")
        self.assertFalse(p._saw_loading)

        # 加载同样清记忆，回来后按 nearby 重判，不能把沙盒粘成 home。
        gs.pos = [15.0, 0.0, 17.0]
        gs.nearby = [{"prefab": "home_stock"}]
        gs.in_world = True
        self.assertEqual(p.read_full(force=True)["scene_kind"], "home")
        gs.in_world = False
        loading = p.read_fast()
        self.assertEqual(loading["scene_kind"], "unknown")
        self.assertTrue(p._saw_loading)
        self.assertIsNone(p._last_scene)
        gs.in_world = True
        gs.pos = [-92.63, 0.0, 191.62]
        gs.nearby = [{"prefab": "evergreen", "actions": [5]}]
        self.assertEqual(p.read_fast()["scene_kind"], "unknown")
        again = p.read_full(force=True)
        self.assertEqual(again["scene_kind"], "sandbox")
        self.assertEqual(again["zone_id"], zone)

    def test_fast_passes_zone_id_and_unknown_scene_confirms_sandbox(self):
        class GS:
            def __init__(self):
                self.mode = "home"

            def read_states(self, allow_discover=False, units=False, inventory=False):
                if self.mode == "fast_only_zone":
                    if units or inventory:
                        return {
                            "health": 140, "in_world": True,
                            "scene_kind": "sandbox",
                            "nearby": [{"prefab": "evergreen", "actions": [5]}],
                            "inventory": {},
                        }
                    return {
                        "health": 140, "in_world": True,
                        "zone_id": 42, "scene_kind": "home",
                        "position": [1.0, 0.0, 2.0],
                    }
                st = {
                    "health": 140, "hunger": 160, "sanity": 140,
                    "position": [1.0, 0.0, 2.0],
                    "in_world": True,
                    "zone_id": 7,
                    "scene_kind": "home",
                }
                return st

        p = PERC.Perception(gs_mod=GS(), home_level=4)
        fast = p.read_fast()
        self.assertEqual(fast["zone_id"], 7)
        self.assertIsNone(p._empty_fast()["zone_id"])
        p.gs.mode = "fast_only_zone"
        p.invalidate()
        full = p.read_full(force=True)
        self.assertEqual(full["zone_id"], 42)
        self.assertEqual(full["scene_kind"], "sandbox")

        clock = {"t": 2000.0}
        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        SP.time.sleep = lambda sec: clock.__setitem__("t", clock["t"] + float(sec or 0.0))
        SP.time.time = lambda: clock["t"]
        try:
            n = {"fast": 0, "full": 0}

            def read_fast():
                n["fast"] += 1
                if n["fast"] == 1:
                    return {
                        "scene_kind": "home", "zone_id": 7,
                        "position": [0.0, 0.0, 0.0], "in_world": True,
                    }
                # 新沙盒首次：zone 已变，但快读缓存还没有，scene_kind 仍是 unknown。
                return {
                    "scene_kind": "unknown", "zone_id": None,
                    "position": [8.0, 0.0, 3.0], "in_world": True,
                }

            def read_full():
                n["full"] += 1
                return {"scene_kind": "sandbox", "zone_id": 99}

            skill = SP.EnterSandboxSkill(
                run_fn=lambda name: None,
                tap_fn=lambda *a: None,
                coords={"sandbox_bell": {"x": 1, "y": 2, "verified": True}},
                read_fast_fn=read_fast,
                read_full_fn=read_full,
                settle_s=0.05,
            )
            got = skill.execute(snap={"scene_kind": "home", "position": [0, 0, 0]})
            self.assertTrue(got.ok, got)
            self.assertEqual(got.delta, {"entered_sandbox": 1})
            self.assertGreaterEqual(n["full"], 1)
            # 同 zone、小位移、快读仍是家园：不能靠坐标差放行。
            self.assertFalse(skill._sandbox_confirmed(
                {"in_world": True, "scene_kind": "home", "zone_id": 7,
                 "position": [5, 0, 0]},
                7,
                [0.0, 0.0, 0.0],
            ))
            # unknown 会问全量；全量仍是家园则绝不报成功。
            skill.read_full_fn = lambda: {"scene_kind": "home", "zone_id": 7}
            self.assertFalse(skill._sandbox_confirmed(
                {"in_world": True, "scene_kind": "unknown", "zone_id": 7,
                 "position": [9, 0, 1]},
                7,
            ))
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time

    def test_walk_pos_fn_reads_latest_each_call(self):
        seq = [[1, 0, 1], [4, 0, 9]]

        class Move:
            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                self.a = list(pos_fn())
                self.b = list(pos_fn())

        move = Move()
        SP._walk(move, [0, 0, 0], [3, 0, 4], pos_fn=lambda: seq.pop(0))
        self.assertEqual(move.a, [1, 0, 1])
        self.assertEqual(move.b, [4, 0, 9])

        seen = []

        class Move2:
            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                seen.append(list(pos_fn()))

        state = {"position": [2, 0, 3]}
        skill = SP.WoodcutSkill(
            move_skill=Move2(),
            read_fast_fn=lambda: {"position": state["position"], "axe_dur": 1, "tree_present": False},
            read_full_fn=lambda: {"inventory": {"log": 0}, "nearby": []},
            swing_sleep=0, batch_swings=1, max_batches=1,
            btn_fn=lambda name: (1, 2),
        )
        skill.execute({
            "equipped": "axe", "axe_dur": 9, "position": [0, 0, 0],
            "choppable_trees": [
                {"unit_id": 1, "prefab": "evergreen", "actions": [5], "dist": 1, "x": 8, "z": 1},
            ],
        })
        self.assertTrue(seen)
        self.assertEqual(seen[0], [2, 0, 3])

    def test_felled_tree_without_durability_drop_picks_logs(self):
        state = {"log": 0}

        def tap(x, y=None):
            if (x, y) == (1980, 845):
                state["log"] += 2

        def read_fast():
            return {"equipped": {"prefab": "axe", "dur": 80}, "axe_dur": 80}

        def read_full():
            return {
                "inventory": {"log": state["log"], "axe": 1},
                "equipped": {"prefab": "axe", "dur": 80},
                "nearby": [
                    {"unit_id": 9, "prefab": "evergreen_stump", "actions": [11], "x": 3, "z": 4},
                    {"prefab": "log", "x": 3.2, "z": 4.1, "dist": 0.3},
                    {"prefab": "log", "x": 30, "z": 30, "dist": 40},
                ],
            }

        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=read_fast, read_full_fn=read_full,
            swing_sleep=0, batch_swings=5, max_batches=2,
            btn_fn=lambda name: (1904, 660) if name == "chop" else (1980, 845),
        )
        result = skill.execute({
            "equipped": "axe",
            "axe_dur": 80,
            "position": [0, 0, 0],
            "inventory": {"log": 0, "axe": 1},
            "choppable_trees": [
                {"unit_id": 9, "prefab": "evergreen", "actions": [5], "dist": 2.0, "x": 3, "z": 4},
            ],
        })
        self.assertNotEqual(result.code, "NO_DURABILITY_DROP")
        self.assertTrue(result.ok, result)
        self.assertGreater(result.delta["log"], 0)
        self.assertNotIn(9, skill.blacklist)

    def test_warehouse_remote_close_and_junk_guard(self):
        taps = []

        class Boom:
            def walk_to(self, *a, **k):
                raise AssertionError("远程开仓不应走路")

        coords = {
            "btn_map": {"x": 2140, "y": 115, "verified": True},
            "warehouse_open": {"x": 585, "y": 860, "verified": True},
            "warehouse_deposit_log": {"x": 1860, "y": 214, "verified": True},
            "warehouse_close_left": {"x": 934, "y": 74, "verified": True},
            "panel_close": {"x": 2205, "y": 55, "verified": True},
        }
        state = {"log": 20, "pinecone": 3, "axe": 1}

        def tap(x, y=None):
            taps.append((x, y))
            if (x, y) not in ((2140, 115), (585, 860), (934, 74), (2205, 55)):
                state["log"] = 0

        skill = SP.WarehouseSkill(
            tap_fn=tap, move_skill=Boom(), coords=coords, settle_s=0,
            read_full_fn=lambda: {"inventory": dict(state), "scene_kind": "home"},
        )
        result = skill.execute(snap={
            "inventory": {"log": 20, "axe": 1},
            "inventory_items": [
                {"prefab": "log", "slot": 0, "num": 10, "bag_type": 1},
                {"prefab": "log", "slot": 1, "num": 10, "bag_type": 1},
                {"prefab": "axe", "slot": 2, "num": 1, "bag_type": 1},
            ],
            "position": [0, 0, 0],
            "scene_kind": "home",
            "nearby": [{"prefab": "home_warehouse", "x": 40, "z": 40}],
        }, coords=coords)
        self.assertTrue(result.ok, result)
        self.assertEqual(taps[0], (2140, 115))
        self.assertEqual(taps[1], (585, 860))
        self.assertIn((1591, 216), taps)
        self.assertIn((1725, 216), taps)
        self.assertNotIn((1859, 216), taps)
        self.assertEqual(taps[-2], (934, 74))
        self.assertEqual(taps[-1], (2205, 55))

        junk_taps = []
        bag = {"pinecone": 3, "axe": 1, "twigs": 4, "torch": 1}

        def tap_junk(x, y=None):
            junk_taps.append((x, y))
            if (x, y) == (1591 + 3 * 134, 216):
                bag["pinecone"] = 0

        house = SP.WarehouseSkill(
            tap_fn=tap_junk, move_skill=Boom(), coords=coords, settle_s=0,
            read_full_fn=lambda: {"inventory": dict(bag)},
        )
        free = SP.FreeBagSkill(house)
        got = free.execute(snap={
            "inventory": dict(bag),
            "inventory_items": [
                {"prefab": "pinecone", "slot": 3, "num": 3, "bag_type": 1},
                {"prefab": "axe", "slot": 4, "num": 1, "bag_type": 1},
                {"prefab": "twigs", "slot": 5, "num": 4, "bag_type": 1},
                {"prefab": "torch", "slot": 6, "num": 1, "bag_type": 1},
            ],
            "bag_free_slots": 1,
            "scene_kind": "home",
        })
        self.assertTrue(got.ok, got)
        self.assertIn((1591 + 3 * 134, 216), junk_taps)
        self.assertNotIn((1591 + 4 * 134, 216), junk_taps)
        self.assertNotIn((1591 + 0 * 134, 347), junk_taps)

    def test_small_campaign_counts_equipped_axe(self):
        fd, path = tempfile.mkstemp(prefix="camp-small-", suffix=".json")
        os.close(fd)
        os.remove(path)
        try:
            planner = CAMP.CampaignPlanner(path=path)
            plan = planner.plan_wood_campaign(target_stacks=2, home_level=4)
            self.assertEqual(planner.state.batch_logs, 40)
            self.assertEqual(planner.state.target_logs, 40)
            mins = {r["item"]: r["min"] for r in plan["requirements"]}
            self.assertEqual(mins["bag_free_slots"], 4)
            self.assertEqual(mins["twigs"], 4)
            self.assertEqual(mins["flint"], 2)
            self.assertEqual(mins["cutgrass"], 4)
            self.assertEqual(mins["axe"], 1)
            self.assertEqual(mins["torch"], 2)
            snap = {
                "scene_kind": "home",
                "home_level": 4,
                "hp": 140, "sanity": 140, "hunger": 160,
                "inventory": {"torch": 2, "twigs": 4, "flint": 2, "cutgrass": 4},
                "equipped": "axe",
                "bag_free_slots": 4,
            }
            pre = planner.check_preflight(snap)
            self.assertTrue(pre["ready"], pre)
            self.assertNotIn("axe", [m["item"] for m in pre["missing"]])
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_craft_named_uses_category_and_closes(self):
        calls = []
        taps = []

        class Craft:
            def execute(self, prefab, cn, strategy="search", tab_key=None, cat_key=None, slot_key=None):
                calls.append((prefab, strategy, tab_key, cat_key, slot_key))
                return {"ok": True, "next_panel": "craft", "recipe": prefab}

        coords = {
            "craft_tab_fire": {"x": 2230, "y": 353, "verified": True},
            "craft_cat_tools": {"x": 2028, "y": 518, "verified": True},
            "craft_slot_axe": {"x": 1500, "y": 200, "verified": True},
            "craft_cat_light": {"x": 2050, "y": 405, "verified": True},
            "craft_slot_torch": {"x": 1500, "y": 330, "verified": True},
            "panel_close": {"x": 2205, "y": 55, "verified": True},
        }
        axe = SP.CraftNamedSkill(
            "craft_axe", "axe", craft_skill=Craft(), coords=coords,
            tap_fn=lambda x, y=None: taps.append((x, y)),
        )
        result = axe.execute()
        self.assertTrue(result.ok, result)
        self.assertEqual(calls[0], (
            "axe", "category", "craft_tab_fire", "craft_cat_tools", "craft_slot_axe",
        ))
        self.assertIsNone(result.next_panel)
        self.assertEqual(taps, [(2205, 55)])
        torch = SP.CraftNamedSkill(
            "craft_torch", "torch", craft_skill=Craft(), coords=coords,
            tap_fn=lambda x, y=None: taps.append((x, y)),
        )
        got = torch.execute()
        self.assertEqual(calls[1][1:], (
            "category", "craft_tab_fire", "craft_cat_light", "craft_slot_torch",
        ))
        self.assertIsNone(got.next_panel)

    def test_junk_deposit_does_not_count_as_logs(self):
        bag = {"pinecone": 3, "axe": 1, "twigs": 4}

        def tap(x, y=None):
            if (x, y) == (1591 + 3 * 134, 216):
                bag["pinecone"] = 0

        coords = {
            "btn_map": {"x": 2140, "y": 115, "verified": True},
            "warehouse_open": {"x": 585, "y": 860, "verified": True},
            "warehouse_deposit_log": {"x": 1860, "y": 214, "verified": True},
            "warehouse_close_left": {"x": 934, "y": 74, "verified": True},
            "panel_close": {"x": 2205, "y": 55, "verified": True},
        }
        house = SP.WarehouseSkill(
            tap_fn=tap, coords=coords, settle_s=0,
            read_full_fn=lambda: {"inventory": dict(bag)},
        )
        got = SP.FreeBagSkill(house).execute(snap={
            "inventory": {"pinecone": 3, "axe": 1, "twigs": 4},
            "inventory_items": [
                {"prefab": "pinecone", "slot": 3, "num": 3, "bag_type": 1},
                {"prefab": "axe", "slot": 4, "num": 1, "bag_type": 1},
                {"prefab": "twigs", "slot": 5, "num": 4, "bag_type": 1},
            ],
            "bag_free_slots": 1,
            "scene_kind": "home",
        })
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["deposited"], 0)
        self.assertGreater(got.delta["junk_deposited"], 0)

        fd, path = tempfile.mkstemp(prefix="camp-junk-", suffix=".json")
        os.close(fd)
        os.remove(path)
        try:
            import loop
            planner = CAMP.CampaignPlanner(path=path)
            planner.state.deposited_logs = 0
            loop._note_campaign(planner, "free_bag_slots", got)
            self.assertEqual(planner.state.deposited_logs, 0)
            loop._note_campaign(planner, "warehouse_deposit", got)
            self.assertEqual(planner.state.deposited_logs, 0)
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_category_taps_wait_unless_probe_disabled(self):
        import time
        import craft_skill as CS
        taps = []
        slept = []

        class Coords:
            def verified(self, k):
                return k != "craft_slot_6"

            def status(self, k):
                return "ok" if self.verified(k) else "unverified"

            def get(self, k):
                return (1, 2)

        sk = CS.CraftSkill(
            Coords(), lambda n: {"ok": True},
            tap_fn=lambda k: taps.append(k) or {"ok": True},
            confirm_tap_fn=lambda: {"ok": True, "state": "enabled"},
        )
        old_sleep = CS.time.sleep
        CS.time.sleep = lambda s: slept.append(s)
        old = os.environ.pop("DS_COORDS_NO_PROBE", None)
        try:
            t0 = time.time()
            # 单测环境本来就设了 NO_PROBE，先确认这条路径不睡。
            os.environ["DS_COORDS_NO_PROBE"] = "1"
            fast = sk.execute(
                "axe", "斧子", strategy="category",
                tab_key="craft_tab_fire", cat_key="craft_cat_tools", slot_key="craft_slot_axe",
            )
            self.assertTrue(fast["ok"], fast)
            self.assertEqual(taps, ["craft_tab_fire", "craft_cat_tools", "craft_slot_axe"])
            self.assertEqual(slept, [])
            self.assertLess(time.time() - t0, 0.4)

            taps.clear()
            os.environ.pop("DS_COORDS_NO_PROBE", None)
            live = sk.execute(
                "torch", "火把", strategy="category",
                tab_key="craft_tab_fire", cat_key="craft_cat_light", slot_key="craft_slot_torch",
            )
            self.assertTrue(live["ok"], live)
            self.assertEqual(slept, [0.7, 0.7, 0.7])
        finally:
            CS.time.sleep = old_sleep
            if old is None:
                os.environ.pop("DS_COORDS_NO_PROBE", None)
            else:
                os.environ["DS_COORDS_NO_PROBE"] = old


class LoopCampaignTests(unittest.TestCase):
    def test_campaign_dry_run_exits_zero(self):
        env = dict(os.environ)
        env["DS_COORDS_NO_PROBE"] = "1"
        env.pop("JEV_KEY", None)
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, "ts", "loop.py"),
             "--campaign", "wood_20_stacks", "--dry-run", "--ticks", "5"],
            cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30, env=env,
        )
        self.assertEqual(r.returncode, 0, (r.stderr or "")[-800:] + (r.stdout or "")[-800:])
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn("Traceback", r.stdout)
        self.assertIn("wood_20_stacks", r.stdout)


class Phase3bFixTests(unittest.TestCase):
    """实机压测四个根因：扁平快照、准备阶段收窄、采集核增量、空转升级。"""

    def test_state_text_reads_flat_perception_without_chapter_noise(self):
        import policy as P
        flat = {
            "scene_kind": "home",
            "panel": None,
            "hp": 140,
            "hunger": 160,
            "sanity": 130,
            "position": [3.5, 0.0, 8.25],
            "bag_free_slots": 8,
            "inventory": {"log": 2, "twigs": 4},
            "nearby": [{"prefab": "sapling", "dist": 2.0}],
            "time_phase": "day",
            "equipped": "axe",
            "warehouse": {"log": 20},
            "choppable_trees": [{"prefab": "evergreen"}, {"prefab": "evergreen"}],
            "campaign_stage": "PREFLIGHT_PREP",
            "missing": [{"item": "flint", "have": 0, "need": 2, "skill": "gather_flint"}],
            "goal": "入库 40 根圆木",
        }
        text = P._state_text(flat)
        self.assertIn("场景=home", text)
        self.assertIn("hp=140", text)
        self.assertIn("hunger=160", text)
        self.assertIn("sanity=130", text)
        self.assertIn("空格=8", text)
        self.assertIn("log×2", text)
        self.assertIn("twigs×4", text)
        self.assertIn("位置=(3.5,8.25)", text)
        self.assertIn("装备=axe", text)
        self.assertIn("仓库=log×20", text)
        self.assertIn("可砍=2棵", text)
        self.assertIn("阶段=PREFLIGHT_PREP", text)
        self.assertIn("flint:0/2", text)
        self.assertIn("设定摘要", text)
        self.assertNotIn("第2章任务", text)
        self.assertNotIn("进度:", text)

        wood = P._state_text({
            "scene": "game", "panel": None, "goal": "收集木头",
            "inventory": {"log": 1}, "nearby": [],
        })
        self.assertIn("场景=game", wood)
        self.assertIn("log×1", wood)
        self.assertNotIn("第2章任务", wood)

        old = P._state_text({
            "scene": "game", "panel": None,
            "il2cpp": {"hp": 100, "hunger": 90, "sanity": 80, "px": 1, "py": 2},
            "actions": [], "history": [],
            "inventory": None, "nearby": None,
        })
        self.assertIn("场景=game", old)
        self.assertIn("hp=100", old)
        self.assertIn("hunger=90", old)
        self.assertIn("位置=(1,2)", old)
        self.assertIn("背包=未知", old)
        self.assertIn("附近=未知", old)
        if P._knowledge_text():
            self.assertIn("第2章任务", old)

    def test_preflight_allowed_skills_drop_satisfied_and_home_ready_is_gate_only(self):
        planner = CAMP.CampaignPlanner(path=False)
        planner.plan_wood_campaign(target_stacks=2, home_level=4)
        planner.state.stage = "PREFLIGHT_PREP"
        base = {
            "scene_kind": "home",
            "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "inventory": {"twigs": 1},
            "bag_free_slots": 8,
        }
        allowed = planner.allowed_skills(base)
        self.assertNotIn("free_bag_slots", allowed)
        self.assertNotIn("rest_home", allowed)
        self.assertNotIn("enter_sandbox", allowed)
        self.assertNotIn("woodcut", allowed)
        # 树枝只有 1、燧石干草都是 0：造斧造火把现在做不了，不能塞给 jev 空点。
        self.assertEqual(list(allowed), [
            "gather_twigs", "gather_flint", "gather_cutgrass",
        ])
        self.assertNotIn("craft_axe", allowed)
        self.assertNotIn("craft_torch", allowed)

        wide = CAMP.CampaignPlanner(path=False)
        wide.plan_wood_campaign(target_stacks=20, home_level=4)
        wide.state.stage = "PREFLIGHT_PREP"
        full = {
            "scene_kind": "home", "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "inventory": {}, "bag_free_slots": 8,
        }
        self.assertIn("free_bag_slots", wide.allowed_skills(full))
        self.assertNotIn("free_bag_slots", wide.allowed_skills(dict(full, bag_free_slots=9)))

        ready = {
            "scene_kind": "home", "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "inventory": {"axe": 1, "torch": 2, "twigs": 4, "flint": 2, "cutgrass": 4},
            "bag_free_slots": 8,
            "equipped": None,
        }
        self.assertTrue(planner.check_preflight(ready)["ready"])
        for stage in ("PREFLIGHT_PREP", "SANDBOX_WORK"):
            planner.state.stage = stage
            home_allowed = planner.allowed_skills(ready)
            self.assertEqual(list(home_allowed), ["enter_sandbox"], stage)
            self.assertNotIn("woodcut", home_allowed)

        planner.optional_equips = [{"prefab": "tophat", "skill": "equip", "required": False}]
        planner.state.stage = "SANDBOX_WORK"
        wearing_axe = dict(ready, equipped="axe")
        with_hat = planner.allowed_skills(wearing_axe)
        self.assertEqual(list(with_hat), ["enter_sandbox", "equip"])
        self.assertNotIn("woodcut", with_hat)
        worn = planner.allowed_skills(dict(ready, equipped="tophat"))
        self.assertEqual(list(worn), ["enter_sandbox"])

        planner.state.stage = "SANDBOX_WORK"
        in_world = dict(ready, scene_kind="sandbox")
        self.assertIn("woodcut", planner.allowed_skills(in_world))

    def test_gather_filters_distance_and_rejects_fake_ok(self):
        taps = []
        walks = []
        clock = {"t": 1000.0}
        bag = {"twigs": 3}

        class Move:
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=8):
                walks.append(list(target))

        skill = SP.GatherSkill(
            "gather_twigs", "twigs",
            tap_fn=lambda *a: taps.append(a),
            move_skill=Move(),
            coords={"btn_interact": {"x": 111, "y": 222, "verified": True}},
            read_full_fn=lambda: {"inventory": dict(bag)},
            now_fn=lambda: clock["t"],
            settle_s=0.0,
        )
        snap = {
            "position": [0, 0, 0],
            "inventory": {"twigs": 3},
            "nearby": [
                {"prefab": "withered_grass", "actions": [145], "dist": 1.0,
                 "x": 1, "z": 0, "unit_id": "bad-grass"},
                {"prefab": "rock2", "actions": [10], "dist": 1.2,
                 "x": 9, "z": 0, "unit_id": "bad-rock"},
                {"prefab": "sapling", "actions": [8], "dist": 5.0,
                 "x": 5, "z": 0, "unit_id": "far"},
                {"prefab": "twigs", "actions": [9], "dist": 2.0,
                 "x": 2, "z": 1, "unit_id": "near"},
            ],
        }
        missed = skill.execute(snap)
        self.assertFalse(missed.ok)
        self.assertEqual(missed.code, "NO_TARGET")
        self.assertTrue(missed.retryable)
        self.assertEqual(walks[0], [2, 0.0, 1])
        self.assertEqual(taps, [(111, 222)])
        self.assertNotEqual(taps[0], SP.INTERACT_BTN)
        self.assertEqual(skill.blacklist.get("near"), 1060.0)
        self.assertNotIn("bad-grass", skill.blacklist)

        bag["twigs"] = 5
        got = skill.execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta.get("twigs"), 2)
        self.assertEqual(walks[1], [5, 0.0, 0])
        self.assertNotIn("far", skill.blacklist)

        flint_walks = []

        class Move2:
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=8):
                flint_walks.append(list(target))

        flint = SP.GatherSkill(
            "gather_flint", "flint", move_skill=Move2(), settle_s=0.0,
        )
        flint_snap = {
            "nearby": [
                {"prefab": "rock2", "actions": [10], "dist": 1.0, "x": 1, "z": 0},
                {"prefab": "flint", "actions": [9], "dist": 4.0, "x": 8, "z": 2},
                {"prefab": "rock1", "actions": [9], "dist": 6.0, "x": 6, "z": 0},
            ],
        }
        offline = flint.execute(flint_snap)
        self.assertTrue(offline.ok)
        self.assertEqual(offline.delta.get("flint"), 1)
        self.assertEqual(flint_walks[0], [8, 0.0, 2])

        grass_walks = []

        class Move3:
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=8):
                grass_walks.append(list(target))

        grass = SP.GatherSkill("gather_cutgrass", "cutgrass", move_skill=Move3())
        grass.execute({
            "nearby": [
                {"prefab": "withered_grass", "actions": [145], "dist": 0.4, "x": 1, "z": 1},
                {"prefab": "grass1", "actions": [8], "dist": 3.0, "x": 4, "z": 1},
            ],
        })
        self.assertEqual(grass_walks[0], [4, 0.0, 1])

        bare = SP.GatherSkill("gather_twigs", "twigs")
        legacy = bare.execute({
            "nearby": [{"prefab": "sapling", "dist": 1.5, "x": 1, "z": 1}],
            "inventory": {},
        })
        self.assertTrue(legacy.ok)
        self.assertEqual(legacy.code, "OK")

        off = SP.build_registry()
        self.assertEqual(off.get("gather_twigs").settle_s, 0.0)
        self.assertIsNone(off.get("gather_twigs").read_full_fn)
        live = SP.build_registry(
            tap_fn=lambda *a: None,
            read_full_fn=lambda: {},
            coords={"btn_interact": {"x": 1, "y": 2, "verified": True}},
        )
        self.assertEqual(live.get("gather_flint").settle_s, 0.8)
        self.assertIsNotNone(live.get("gather_flint").read_full_fn)
        self.assertIsNotNone(live.get("gather_flint").coords)

    def test_noop_streak_escalates_at_six(self):
        fd, path = tempfile.mkstemp(prefix="esc-noop-", suffix=".json")
        os.close(fd)
        os.remove(path)
        try:
            mon = CAMP.ExpectationMonitor(path=path, max_strikes=3, max_noop=6)
            snap = {
                "scene_kind": "home",
                "hp": 140,
                "inventory": {"log": 0},
                "campaign_stage": "PREFLIGHT_PREP",
                "missing": [{"item": "twigs", "have": 0, "need": 4}],
            }
            camp = {"name": "wood_2_stacks", "stage": "PREFLIGHT_PREP"}
            spinning = SB.SkillResult(True, "OK", {}, 0.0, "背包空格够用", False)
            for i in range(5):
                got = mon.observe(spinning, snap, camp, skill="free_bag_slots")
                self.assertFalse(got["escalate"], i)
            sixth = mon.observe(spinning, snap, camp, skill="free_bag_slots")
            self.assertTrue(sixth["escalate"])
            self.assertIn("连续空转无进展", sixth["reason"])
            self.assertTrue(os.path.exists(path))
            doc = json.load(open(path, encoding="utf-8"))
            self.assertIn("连续空转无进展", doc["reason"])
            self.assertTrue(doc["suggested_actions"])
        finally:
            if os.path.exists(path):
                os.remove(path)

        idle_fd, idle_path = tempfile.mkstemp(prefix="esc-idle-", suffix=".json")
        os.close(idle_fd)
        os.remove(idle_path)
        try:
            idle_mon = CAMP.ExpectationMonitor(path=idle_path, max_noop=6)
            idle = SB.SkillResult(True, "OK", {}, 0.0, "待命", False)
            for name in ("idle", "rest_home", "night_hold"):
                for _ in range(8):
                    got = idle_mon.observe(
                        idle, {"scene_kind": "home"}, {"stage": "PREFLIGHT_PREP"}, skill=name,
                    )
                    self.assertFalse(got["escalate"], name)
            self.assertFalse(os.path.exists(idle_path))
        finally:
            if os.path.exists(idle_path):
                os.remove(idle_path)

    def test_campaign_tick_log_carries_diagnostics(self):
        import argparse
        import io
        import contextlib
        import loop
        buf = io.StringIO()
        ns = argparse.Namespace(
            campaign="wood_2_stacks", dry_run=True, ticks=2,
            goal="入库圆木", perceive_ttl=12.0,
        )
        with contextlib.redirect_stdout(buf):
            code = loop.run_campaign(ns)
        self.assertEqual(code, 0)
        rows = []
        for line in buf.getvalue().splitlines():
            if line.startswith("{"):
                rows.append(json.loads(line))
        self.assertEqual(len(rows), 2)
        row = rows[0]
        for key in ("scene", "phase", "log", "free", "reason", "delta", "loc"):
            self.assertIn(key, row)
        self.assertEqual(row["scene"], "home")
        self.assertEqual(row["log"], 0)
        self.assertEqual(row["free"], 20)
        self.assertIsInstance(row["delta"], dict)
        self.assertTrue(row["reason"])
        self.assertFalse(any(r.get("escalate") for r in rows))

        planner = CAMP.CampaignPlanner(path=False)
        planner.plan_wood_campaign(target_stacks=2, home_level=4)
        view = loop._policy_view({
            "scene_kind": "home",
            "inventory": {},
            "bag_free_slots": 8,
            "hp": 140, "sanity": 140, "hunger": 160,
        }, planner, "PREFLIGHT_PREP")
        self.assertEqual(view["campaign_stage"], "PREFLIGHT_PREP")
        self.assertTrue(view["missing"])
        skills = [m.get("skill") for m in view["missing"] if isinstance(m, dict)]
        self.assertNotIn("free_bag_slots", skills)
        self.assertIn("圆木", view.get("goal") or "")


class _Joy:
    w = 2400
    h = 1080

    def get(self, _k):
        return (400, 800)


class MoveTimeAndStuckTests(unittest.TestCase):
    def _hold(self, target, **kw):
        import move_skill as MS
        held = []
        ms = MS.MoveSkill(_Joy(), swipe_fn=lambda _s, _e, dur: held.append(dur))
        got = ms.walk_to(
            lambda: [0.0, 0.0, 0.0], list(target),
            arrive_dist=1.6, max_steps=1, settle=0, **kw,
        )
        step = next(s for s in got["steps"] if "step_ms" in s)
        return held[0], step, got

    def test_step_ms_follows_speed_not_fixed_450(self):
        import move_skill as MS
        self.assertEqual(MS.SPEED_UPS, 5.3)
        self.assertEqual(MS.MIN_STEP_MS, 250)
        self.assertEqual(MS.MAX_STEP_MS, 1800)
        # 20 格：travel=19.2，19.2/5.3s ≈ 3.6s，夹到 1800，不是写死的 450。
        self.assertEqual(MS.calc_step_ms(20, 1.6), 1800)
        self.assertEqual(MS.calc_step_ms(2, 1.6), 250)
        far_ms, far, _ = self._hold([20.0, 0.0, 0.0])
        near_ms, near, _ = self._hold([2.0, 0.0, 0.0])
        self.assertEqual(far_ms, 1800)
        self.assertEqual(far["step_ms"], 1800)
        self.assertNotEqual(far_ms, 450)
        self.assertEqual(far["push"], 1.0)
        self.assertEqual(near_ms, 250)
        self.assertLess(near_ms, far_ms)
        self.assertLess(near["push"], 1.0)
        legacy_ms, legacy, _ = self._hold([20.0, 0.0, 0.0], dynamic_time=False)
        self.assertEqual(legacy_ms, 450)
        self.assertEqual(legacy["step_ms"], 450)
        plain = MS.MoveSkill(_Joy()).compute_swipe((0, 0), (20, 0))
        self.assertEqual(plain["step_ms"], 450)

        # 绕行阶段时长上限 900，避免一次侧移太远。
        ms = MS.MoveSkill(_Joy())
        det = ms.walk_to(
            lambda: [0.0, 0.0, 0.0], [20.0, 0.0, 0.0],
            arrive_dist=1.6, max_steps=2, dry_run=True, stuck_limit=1,
        )
        detour_holds = [s["step_ms"] for s in det["steps"] if s.get("detour") and "step_ms" in s]
        self.assertTrue(detour_holds)
        self.assertLessEqual(max(detour_holds), 900)

    def test_walk_steps_scale_with_distance(self):
        class Rec:
            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                self.max_steps = max_steps

        near = Rec()
        SP._walk(near, [0, 0, 0], [1, 0, 0])
        self.assertEqual(near.max_steps, 10)
        mid = Rec()
        SP._walk(mid, [0, 0, 0], [40, 0, 0])
        self.assertEqual(mid.max_steps, 16)
        far = Rec()
        SP._walk(far, [0, 0, 0], [100, 0, 0])
        self.assertEqual(far.max_steps, 20)

    def test_gather_stuck_does_not_tap_and_blacklists(self):
        taps = []

        class Stuck:
            def walk_to(self, *a, **k):
                return {"ok": False, "arrived": False, "dist": 8.0}

        skill = SP.GatherSkill(
            "gather_flint", "flint",
            tap_fn=lambda *a: taps.append(a),
            move_skill=Stuck(),
            now_fn=lambda: 1000.0,
            coords={"btn_interact": {"x": 9, "y": 8, "verified": True}},
        )
        res = skill.execute({
            "position": [0, 0, 0],
            "inventory": {"flint": 0},
            "nearby": [{
                "prefab": "flint", "actions": [9], "dist": 8.0,
                "x": 8, "z": 1, "unit_id": "rock-flint",
            }],
        })
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "STUCK")
        self.assertTrue(res.retryable)
        self.assertEqual(taps, [])
        self.assertIn("未走到 flint 附近，已拉黑", res.reason)
        self.assertEqual(skill.blacklist.get("rock-flint"), 1120.0)

        # mock 没给 arrived=False 时仍照旧点，不破坏旧单测。
        class OkMove:
            def walk_to(self, *a, **k):
                return {"ok": True}

        again = []
        legacy = SP.GatherSkill(
            "gather_flint", "flint",
            tap_fn=lambda *a: again.append(a),
            move_skill=OkMove(),
        )
        got = legacy.execute({
            "nearby": [{"prefab": "flint", "dist": 1.0, "x": 1, "z": 0}],
            "inventory": {},
        })
        self.assertTrue(got.ok)
        self.assertEqual(again, [SP.INTERACT_BTN])

    def test_woodcut_stuck_does_not_swing(self):
        taps = []

        class Far:
            def walk_to(self, *a, **k):
                return {"ok": False, "arrived": False, "dist": 5.0}

        skill = SP.WoodcutSkill(
            tap_fn=lambda *a: taps.append(a),
            move_skill=Far(),
            swing_sleep=0,
            now_fn=lambda: 200.0,
            btn_fn=lambda name: (1904, 660),
        )
        res = skill.execute({
            "equipped": "axe",
            "position": [0, 0, 0],
            "inventory": {"axe": 1},
            "choppable_trees": [{
                "unit_id": 7, "prefab": "evergreen", "actions": [5, 248],
                "dist": 6.0, "x": 6, "z": 0,
            }],
        })
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "STUCK")
        self.assertTrue(res.retryable)
        self.assertEqual(taps, [])
        self.assertIn("未走到活树旁，已拉黑", res.reason)
        self.assertEqual(skill.blacklist.get(7), 260.0)

        # 已经贴到 2.5 格内，即使 arrived 标记是 False，仍要砍，不能当没走到。
        class Close:
            def walk_to(self, *a, **k):
                return {"arrived": False, "dist": 2.0}

        swings = []
        close = SP.WoodcutSkill(
            tap_fn=lambda *a: swings.append(a),
            move_skill=Close(),
            swing_sleep=0,
            read_fast_fn=lambda: {"axe_dur": 70, "tree_present": True, "equipped": "axe"},
            btn_fn=lambda name: (1904, 660),
        )
        chopped = close.execute({
            "equipped": "axe",
            "axe_dur": 80,
            "position": [0, 0, 0],
            "choppable_trees": [{
                "unit_id": 8, "prefab": "evergreen", "actions": [5],
                "dist": 2.2, "x": 2, "z": 0,
            }],
        })
        self.assertNotEqual(chopped.code, "STUCK")
        self.assertTrue(swings)


class PrepFallbackTests(unittest.TestCase):
    def _planner(self):
        planner = CAMP.CampaignPlanner(path=False)
        planner.plan_wood_campaign(target_stacks=2, home_level=4)
        planner.state.stage = "PREFLIGHT_PREP"
        return planner

    def _home(self, **over):
        snap = {
            "scene_kind": "home",
            "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "inventory": {"twigs": 4, "axe": 1, "torch": 2},
            "bag_free_slots": 4,
            "equipped": None,
        }
        snap.update(over)
        return snap

    def test_backoff_then_sandbox_fallback(self):
        planner = self._planner()
        ready = self._home()
        self.assertEqual(
            planner.check_preflight(ready)["prep_skills"],
            ["gather_flint", "gather_cutgrass"],
        )
        # 斧火把空格三维都够、只缺野外料：第 1 次就进沙盒，不再等撞两次墙。
        opened = planner.allowed_skills(ready)
        self.assertEqual(list(opened), ["enter_sandbox"])
        self.assertEqual(opened["enter_sandbox"], CAMP.READY_WILD_ENTER_DESC)
        self.assertNotIn("gather_flint", opened)
        self.assertNotIn("woodcut", opened)

        # 缺斧头时仍走退避。撞墙也不放行，基地活没干完不能出门。
        home = self._home(inventory={"twigs": 4, "torch": 2}, equipped=None)
        self.assertIn("craft_axe", planner.check_preflight(home)["prep_skills"])
        bad = SB.SkillResult(False, "NO_TARGET", {}, 0.0, "附近没有", True)
        planner.note_skill_result("gather_flint", bad, now=1000, snap=home)
        allowed = list(planner.allowed_skills(home))
        self.assertEqual(allowed[0], "gather_cutgrass")
        self.assertNotIn("gather_flint", allowed)
        self.assertNotIn("enter_sandbox", allowed)

        planner.note_skill_result("gather_flint", bad, now=1001, snap=home)
        self.assertIn("gather_flint", planner.home_unreachable)
        self.assertNotIn("enter_sandbox", planner.allowed_skills(home))
        planner.note_skill_result("gather_cutgrass", bad, now=1002, snap=home)
        planner.note_skill_result("gather_cutgrass", bad, now=1003, snap=home)
        self.assertIn("gather_cutgrass", planner.home_unreachable)
        blocked = planner.allowed_skills(home)
        self.assertNotIn("enter_sandbox", blocked)
        # 没燧石造不了斧，不能再把 craft_axe 塞回去空点。采集放回来避免 idle。
        self.assertNotIn("craft_axe", blocked)
        self.assertIn("gather_cutgrass", blocked)

        # 手上金斧也算有斧。火把凑满前置后，只缺野外料同样秒进。
        gold = self._home(inventory={"twigs": 4, "torch": 2}, equipped="goldenaxe")
        self.assertEqual(list(planner.allowed_skills(gold)), ["enter_sandbox"])

        no_axe = self._home(inventory={"twigs": 4, "torch": 1}, equipped=None)
        self.assertNotIn("enter_sandbox", planner.allowed_skills(no_axe))
        no_torch = self._home(inventory={"twigs": 4, "axe": 1}, equipped=None)
        # 缺的燧石和草都已不可达、有斧：无火把先去沙盒补。home_unreachable 为空时仍不放行。
        walled_torch = planner.allowed_skills(no_torch)
        self.assertEqual(list(walled_torch), ["enter_sandbox"])
        self.assertEqual(walled_torch["enter_sandbox"], CAMP.HOME_FORAGE_ENTER_DESC)
        ware = self._home(
            inventory={"twigs": 4, "torch": 1},
            warehouse={"axe": 3},
            equipped=None,
        )
        self.assertNotIn("enter_sandbox", planner.allowed_skills(ware))
        self.assertNotIn("enter_sandbox", planner.allowed_skills(self._home(bag_free_slots=3)))
        hungry = self._home(hunger=10)
        self.assertNotIn("enter_sandbox", planner.allowed_skills(hungry))

        # 还要再造一把斧，但家园野料已不可达、出门底线够：仍走降级进沙盒。
        wide = CAMP.CampaignPlanner(path=False)
        wide.plan_wood_campaign(target_stacks=20, home_level=4)
        wide.state.stage = "PREFLIGHT_PREP"
        half = {
            "scene_kind": "home", "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "inventory": {"twigs": 20, "cutgrass": 12, "axe": 1, "torch": 2},
            "bag_free_slots": 9,
        }
        self.assertIn("craft_axe", wide.check_preflight(half)["prep_skills"])
        self.assertNotIn("enter_sandbox", wide.allowed_skills(half))
        wide.note_skill_result("gather_flint", bad, now=2000, snap=half)
        wide.note_skill_result("gather_flint", bad, now=2001, snap=half)
        degraded = wide.allowed_skills(half)
        self.assertEqual(list(degraded), ["enter_sandbox"])
        self.assertEqual(degraded["enter_sandbox"], CAMP.DEGRADED_ENTER_DESC)
        self.assertNotIn("woodcut", degraded)

        # 进沙盒后清不可达，先把缺的料采齐，再转入砍树。
        box = self._home(scene_kind="sandbox")
        self.assertEqual(planner.next_stage(box), "PREFLIGHT_PREP")
        self.assertEqual(set(planner.home_unreachable), set())
        box_allowed = planner.allowed_skills(box)
        self.assertIn("gather_flint", box_allowed)
        self.assertIn("gather_cutgrass", box_allowed)
        self.assertNotIn("woodcut", box_allowed)
        ready = self._home(
            scene_kind="sandbox",
            inventory={"twigs": 4, "flint": 2, "cutgrass": 4, "axe": 1, "torch": 2},
        )
        self.assertEqual(planner.next_stage(ready), "SANDBOX_WORK")
        self.assertIn("woodcut", planner.allowed_skills(ready))

        # STUCK 和 NO_TARGET 一样计入家园连续失败。
        other = self._planner()
        stuck = SB.SkillResult(False, "STUCK", {}, 0.0, "未走到", True)
        snap = self._home()
        other.note_skill_result("gather_flint", stuck, snap=snap)
        other.note_skill_result("gather_flint", stuck, snap=snap)
        self.assertIn("gather_flint", other.home_unreachable)

    def test_loop_notes_result_and_clears_on_sandbox(self):
        import loop
        planner = self._planner()
        planner.home_unreachable.update(["gather_flint", "gather_cutgrass"])
        prev = loop._watch_campaign_scene(planner, "home", None)
        self.assertEqual(set(planner.home_unreachable), {"gather_flint", "gather_cutgrass"})
        prev = loop._watch_campaign_scene(planner, "sandbox", prev)
        self.assertEqual(set(planner.home_unreachable), set())
        self.assertEqual(prev, "sandbox")
        # 已经在沙盒里再看一次，不要把刚记下的沙盒退避清掉。
        planner.note_skill_result(
            "gather_flint",
            SB.SkillResult(False, "NO_TARGET", {}, 0.0, "没有", True),
            snap={"scene_kind": "sandbox", "campaign_stage": "PREFLIGHT_PREP"},
        )
        self.assertTrue(planner.skill_backoff_until.get("gather_flint"))
        loop._watch_campaign_scene(planner, "sandbox", prev)
        self.assertTrue(planner.skill_backoff_until.get("gather_flint"))

        planner.home_unreachable.add("gather_twigs")
        ok = SB.SkillResult(True, "OK", {}, 0.0, "已进入沙盒", False)
        loop._note_campaign(planner, "enter_sandbox", ok, snap={"scene_kind": "home"})
        self.assertNotIn("gather_twigs", planner.home_unreachable)

        bad = SB.SkillResult(False, "NO_TARGET", {}, 0.0, "没有", True)
        planner.state.stage = "PREFLIGHT_PREP"
        loop._note_campaign(planner, "gather_cutgrass", bad, snap={"scene_kind": "home"})
        self.assertTrue(planner._backing_off("gather_cutgrass"))
        # 只缺草、斧火把齐：不再在家园空等冷却，直接进沙盒。
        only = planner.allowed_skills(
            self._home(inventory={"twigs": 4, "axe": 1, "torch": 2, "flint": 2}))
        self.assertEqual(list(only), ["enter_sandbox"])
        self.assertNotIn("idle", only)
        self.assertNotIn("gather_cutgrass", only)
        # 三维未知，出门底线不成立。冷却滤空后仍放回采集，不能 idle。
        cold = self._home(
            inventory={"twigs": 4, "axe": 1, "torch": 2, "flint": 2},
            hp=None, sanity=None, hunger=None,
        )
        cold_allowed = planner.allowed_skills(cold)
        self.assertIn("gather_cutgrass", cold_allowed)
        self.assertNotIn("idle", cold_allowed)
        self.assertNotIn("enter_sandbox", cold_allowed)

    def test_preflight_hides_craft_torch_when_grass_and_torch_missing(self):
        planner = self._planner()
        snap = self._home(inventory={
            "twigs": 4, "flint": 2, "axe": 1, "cutgrass": 0, "torch": 0,
        })
        pre = planner.check_preflight(snap)
        self.assertIn("gather_cutgrass", pre["prep_skills"])
        self.assertIn("craft_torch", pre["prep_skills"])
        allowed = planner.allowed_skills(snap)
        self.assertEqual(list(allowed), ["gather_cutgrass"])
        self.assertNotIn("craft_torch", allowed)
        self.assertNotIn("enter_sandbox", allowed)
        # 干草树枝够造一支：仍然放出 craft_torch，不要误藏。
        can = self._home(inventory={
            "twigs": 4, "flint": 2, "axe": 1, "cutgrass": 2, "torch": 0,
        })
        shown = planner.allowed_skills(can)
        self.assertIn("craft_torch", shown)
        self.assertIn("gather_cutgrass", shown)
        self.assertNotIn("enter_sandbox", shown)

    def test_all_home_gathers_walled_allows_axe_without_torch(self):
        planner = self._planner()
        planner.home_unreachable.update(CAMP.GATHER_PREP_SKILLS)
        snap = self._home(
            inventory={"axe": 1, "twigs": 0, "flint": 0, "cutgrass": 0},
            equipped=None,
        )
        allowed = planner.allowed_skills(snap)
        self.assertEqual(list(allowed), ["enter_sandbox"])
        self.assertEqual(allowed["enter_sandbox"], CAMP.HOME_FORAGE_ENTER_DESC)

        gold = self._home(
            inventory={"twigs": 0, "flint": 0, "cutgrass": 0},
            equipped="goldenaxe",
        )
        self.assertEqual(list(planner.allowed_skills(gold)), ["enter_sandbox"])

        no_axe = self._home(inventory={"twigs": 2, "torch": 0}, equipped=None)
        self.assertNotIn("enter_sandbox", planner.allowed_skills(no_axe))
        tight = self._home(inventory={"axe": 1, "twigs": 0}, bag_free_slots=1)
        self.assertNotIn("enter_sandbox", planner.allowed_skills(tight))
        hungry = self._home(inventory={"axe": 1, "twigs": 0}, hunger=10)
        self.assertNotIn("enter_sandbox", planner.allowed_skills(hungry))

        # 实机：树枝燧石已达标，raw 里只剩 gather_cutgrass。没撞墙不放行；草不可达才出门。
        live = self._planner()
        live_snap = self._home(inventory={
            "axe": 1, "flint": 2, "twigs": 4, "cutgrass": 0, "torch": 0,
        }, equipped=None)
        self.assertEqual(
            live.check_preflight(live_snap)["prep_skills"],
            ["gather_cutgrass", "craft_torch"],
        )
        before = live.allowed_skills(live_snap)
        self.assertNotIn("enter_sandbox", before)
        self.assertEqual(list(before), ["gather_cutgrass"])
        live.home_unreachable.add("gather_cutgrass")
        opened = live.allowed_skills(live_snap)
        self.assertEqual(list(opened), ["enter_sandbox"])
        self.assertEqual(opened["enter_sandbox"], CAMP.HOME_FORAGE_ENTER_DESC)

    def test_sandbox_work_spent_axe_only_crafts(self):
        planner = self._planner()
        planner.state.stage = "SANDBOX_WORK"
        spent = {
            "scene_kind": "sandbox",
            "hp": 140, "sanity": 140, "hunger": 160,
            "inventory": {"axe": 0, "goldenaxe": 0, "twigs": 1, "flint": 1, "torch": 2},
            "equipped": None,
            "bag_free_slots": 8,
            "warehouse": {"axe": 3},
        }
        allowed = planner.allowed_skills(spent)
        self.assertEqual(list(allowed), ["craft_axe"])
        self.assertNotIn("woodcut", allowed)

        held = dict(spent, inventory={"axe": 1, "twigs": 1, "flint": 1, "torch": 2}, equipped="torch")
        kept = planner.allowed_skills(held)
        self.assertIn("woodcut", kept)
        self.assertIn("equip", kept)
        self.assertNotEqual(list(kept), ["craft_axe"])

        hand = dict(spent, equipped={"prefab": "goldenaxe", "dur": 20}, inventory={"twigs": 1, "flint": 1})
        self.assertIn("woodcut", planner.allowed_skills(hand))

        no_mat = dict(spent, inventory={"twigs": 0, "flint": 0, "torch": 1}, warehouse={})
        wide = planner.allowed_skills(no_mat)
        self.assertIn("woodcut", wide)
        self.assertNotEqual(list(wide), ["craft_axe"])


class SpeedAdaptTests(unittest.TestCase):
    def test_fast_travel_raises_speed_and_shortens_hold(self):
        import move_skill as MS
        pos = [0.0]

        def swipe(_start, _end, dur):
            # 骑坐骑/拿手杖：大约 10 格/秒，按时长比例走。
            pos[0] += 10.0 * (float(dur) / 1000.0)

        ms = MS.MoveSkill(_Joy(), swipe_fn=swipe)
        self.assertAlmostEqual(ms.speed_ups, 5.3)
        got = ms.walk_to(
            lambda: [pos[0], 0.0, 0.0], [22.0, 0.0, 0.0],
            arrive_dist=1.6, max_steps=3, settle=0,
        )
        holds = [s["step_ms"] for s in got["steps"] if "step_ms" in s]
        self.assertGreaterEqual(len(holds), 2)
        self.assertGreaterEqual(ms.speed_ups, 8.0)
        self.assertGreaterEqual(got["speed_ups"], 8.0)
        self.assertLess(holds[1], holds[0])
        self.assertLess(holds[1], 600)
        self.assertTrue(got.get("arrived"), got)
        self.assertLess(abs(pos[0] - 22.0), 3.0)

    def test_wall_scrape_does_not_drop_speed_to_floor(self):
        import move_skill as MS
        pos = [0.0]

        def swipe(_start, _end, _dur):
            pos[0] += 0.1

        ms = MS.MoveSkill(_Joy(), swipe_fn=swipe)
        ms.walk_to(
            lambda: [pos[0], 0.0, 0.0], [20.0, 0.0, 0.0],
            arrive_dist=1.6, max_steps=4, settle=0, stuck_limit=2,
        )
        self.assertAlmostEqual(ms.speed_ups, 5.3, places=2)
        self.assertGreater(ms.speed_ups, MS.MIN_SPEED_UPS + 1.0)

    def test_cane_protected_and_single_cooldown_not_idle(self):
        import domain_kb as D
        self.assertIn("cane", SP.PROTECTED_PREFABS)
        self.assertIn("orangestaff", SP.PROTECTED_PREFABS)
        self.assertIn("yellowamulet", SP.PROTECTED_PREFABS)
        self.assertFalse(SP._is_junk("cane"))
        opts = D.get_speed_options({"cane": 1, "log": 3})
        self.assertEqual([o["prefab"] for o in opts], ["cane"])
        self.assertNotIn("speed", opts[0])
        self.assertNotIn("speedMult", opts[0])
        text = D.summary_for_prompt()
        self.assertIn("步行手杖", text)
        self.assertIn("自动校准", text)
        self.assertLessEqual(len(D.summary_for_prompt(max_chars=900)), 900)

        planner = CAMP.CampaignPlanner(path=False)
        plan = planner.plan_wood_campaign(
            target_stacks=2, home_level=4, inventory={"cane": 1, "tophat": 1})
        equips = {o["prefab"]: o for o in plan["optional_equips"]}
        self.assertIn("cane", equips)
        self.assertFalse(equips["cane"].get("required"))
        self.assertIn("跑图", equips["cane"].get("why") or "")
        planner.state.stage = "PREFLIGHT_PREP"
        snap = {
            "scene_kind": "home",
            "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "inventory": {"twigs": 4, "axe": 1, "torch": 2, "cutgrass": 4, "cane": 1},
            "bag_free_slots": 4,
        }
        self.assertEqual(planner.check_preflight(snap)["prep_skills"], ["gather_flint"])
        bad = SB.SkillResult(False, "NO_TARGET", {}, 0.0, "附近没有", True)
        planner.note_skill_result("gather_flint", bad, now=5000, snap=snap)
        self.assertTrue(planner._backing_off("gather_flint"))
        # 只缺燧石且出门底线已够：不等冷却结束，直接进沙盒，也不能 idle。
        allowed = planner.allowed_skills(snap)
        self.assertEqual(list(allowed), ["enter_sandbox"])
        self.assertEqual(allowed["enter_sandbox"], CAMP.READY_WILD_ENTER_DESC)
        self.assertNotIn("gather_flint", allowed)
        self.assertNotIn("idle", allowed)
        self.assertTrue(allowed)


class RouteGuardTests(unittest.TestCase):
    """路线校验、相机偏航自校准、进沙盒假阳性、空转误杀。不碰真机。"""

    def test_airwall_stops_before_wandering(self):
        import math
        import move_skill as MS

        def run(kind):
            pos = [0.0, 0.0, 0.0]

            def swipe(start, end, _dur):
                dx = end[0] - start[0]
                dz = -(end[1] - start[1])
                n = math.hypot(dx, dz) or 1.0
                if kind == "tiny":
                    pos[0] += 0.05 * dx / n
                    pos[2] += 0.05 * dz / n
                else:
                    # 沿墙横滑：不管摇杆指向哪，都往 +Z 挪，离 +X 目标没有净进展。
                    pos[2] += 2.0

            ms = MS.MoveSkill(_Joy(), swipe_fn=swipe)
            got = ms.walk_to(
                lambda: [pos[0], 0.0, pos[2]], [20.0, 0.0, 0.0],
                arrive_dist=1.6, max_steps=20, settle=0,
            )
            moves = [s for s in got["steps"] if "step_ms" in s]
            return got, moves, ms

        for kind in ("tiny", "slide"):
            got, moves, _ms = run(kind)
            self.assertFalse(got["ok"], kind)
            self.assertFalse(got["arrived"], kind)
            self.assertTrue(got.get("off_route"), got)
            self.assertLess(len(moves), 10, (kind, len(moves), got.get("reason")))
            self.assertIn("偏离预期路线", got.get("reason") or "")
            self.assertTrue(moves)
            self.assertIn("on_route", moves[-1])
            self.assertFalse(moves[-1]["on_route"])

    def test_camera_yaw_90_calibrates_then_arrives(self):
        import math
        import move_skill as MS

        plain = MS.MoveSkill(_Joy())
        base = plain.compute_swipe((0.0, 0.0, 0.0), (12.0, 0.0, 0.0), step_ms=450, push=1.0)
        zero = MS.MoveSkill(_Joy(), cam_yaw=0.0)
        self.assertEqual(
            zero.compute_swipe((0.0, 0.0, 0.0), (12.0, 0.0, 0.0), step_ms=450, push=1.0),
            base,
        )
        self.assertEqual(zero.cam_yaw, 0.0)

        pos = [0.0, 0.0, 0.0]
        trail = []

        def swipe(start, end, _dur):
            dx = end[0] - start[0]
            dz = -(end[1] - start[1])
            n = math.hypot(dx, dz) or 1.0
            wx, wz = dx / n, dz / n
            # 世界把指令再转 +90°（逆时针）。没校准时应往 +Z 跑。
            ax, az = -wz, wx
            pos[0] += ax * 2.4
            pos[2] += az * 2.4
            trail.append((round(pos[0], 3), round(pos[2], 3)))

        ms = MS.MoveSkill(_Joy(), swipe_fn=swipe)
        got = ms.walk_to(
            lambda: [pos[0], 0.0, pos[2]], [12.0, 0.0, 0.0],
            arrive_dist=1.6, max_steps=12, settle=0,
        )
        self.assertTrue(got.get("arrived"), (got, trail, ms.cam_yaw))
        self.assertFalse(got.get("off_route"))
        self.assertAlmostEqual(ms.cam_yaw, math.pi / 2.0, places=2)
        self.assertGreaterEqual(len(trail), 2)
        # 第一段还没校准，+90° 后应主要往 +Z。
        self.assertLess(abs(trail[0][0]), 0.3)
        self.assertGreater(trail[0][1], 1.5)
        # 校准一次之后沿预期世界方向走，X 单调接近目标，不再横着跑。
        self.assertGreater(trail[1][0], trail[0][0] + 1.0)
        self.assertLess(abs(pos[0] - 12.0), 2.0)
        self.assertLess(abs(pos[2]), 2.5)

    def test_enter_sandbox_rejects_stale_position_delta(self):
        clock = {"t": 1000.0}
        orig_sleep = SP.time.sleep
        orig_time = SP.time.time

        def fake_sleep(sec):
            clock["t"] += float(sec or 0.0)

        def fake_time():
            return clock["t"]

        SP.time.sleep = fake_sleep
        SP.time.time = fake_time
        try:
            fast_calls = {"n": 0}
            full_calls = []

            def read_fast():
                fast_calls["n"] += 1
                if fast_calls["n"] == 1:
                    return {
                        "scene_kind": "home", "zone_id": 7,
                        "position": [0.0, 0.0, 0.0], "in_world": True,
                    }
                # 坐标相对点击前挪了 5 格，但人还在家园。
                return {
                    "scene_kind": "home", "zone_id": 7,
                    "position": [5.0, 0.0, 0.0], "in_world": True,
                }

            def read_full():
                full_calls.append("home")
                return {"scene_kind": "home", "zone_id": 7}

            skill = SP.EnterSandboxSkill(
                run_fn=lambda name: None,
                tap_fn=lambda *a: None,
                coords={"sandbox_bell": {"x": 10, "y": 20, "verified": True}},
                read_fast_fn=read_fast,
                read_full_fn=read_full,
                settle_s=0.05,
            )
            stale = {
                "scene_kind": "home", "zone_id": 1,
                "position": [0.0, 0.0, 0.0],
            }
            bad = skill.execute(snap=stale)
            self.assertFalse(bad.ok)
            self.assertEqual(bad.code, "STUCK")
            self.assertNotEqual(bad.delta.get("entered_sandbox"), 1)
            self.assertIn("未能进入沙盒", bad.reason)
            self.assertGreaterEqual(fast_calls["n"], 2)

            fast_calls["n"] = 0

            def read_fast_ok():
                fast_calls["n"] += 1
                if fast_calls["n"] == 1:
                    return {
                        "scene_kind": "home", "zone_id": 7,
                        "position": [1.0, 0.0, 1.0], "in_world": True,
                    }
                return {
                    "zone_id": 88, "position": [4.0, 0.0, 9.0], "in_world": True,
                }

            def read_full_ok():
                full_calls.append("sandbox")
                return {"scene_kind": "sandbox", "zone_id": 88}

            skill.read_fast_fn = read_fast_ok
            skill.read_full_fn = read_full_ok
            good = skill.execute(snap=stale)
            self.assertTrue(good.ok, good)
            self.assertEqual(good.code, "OK")
            self.assertEqual(good.delta, {"entered_sandbox": 1})
            self.assertIn("sandbox", full_calls)
            self.assertIsNone(good.next_panel)

            wired = SP.build_registry(read_full_fn=read_full_ok, read_fast_fn=read_fast_ok)
            self.assertIs(wired.get("enter_sandbox").read_full_fn, read_full_ok)
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time

    def _freeze_skill_clock(self):
        clock = {"t": 4000.0}
        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        SP.time.sleep = lambda sec: clock.__setitem__("t", clock["t"] + float(sec or 0.0))
        SP.time.time = lambda: clock["t"]
        return orig_sleep, orig_time

    def test_enter_sandbox_same_zone_jump_confirms_via_full(self):
        """家园与沙盒同 zone_id。加载/瞬移后必须问全量，不能因 zone 没变超时。"""
        zone = 1297858224
        orig_sleep, orig_time = self._freeze_skill_clock()
        try:
            n = {"fast": 0, "full": 0}

            def read_fast():
                n["fast"] += 1
                if n["fast"] == 1:
                    return {
                        "scene_kind": "home", "zone_id": zone,
                        "position": [15.0, 0.0, 17.0], "in_world": True,
                    }
                if n["fast"] == 2:
                    return {
                        "scene_kind": "unknown", "zone_id": zone,
                        "position": [15.0, 0.0, 17.0], "in_world": False,
                    }
                # 快读仍可能写着 home（旧缓存），zone 也没变。坐标已经在沙盒。
                return {
                    "scene_kind": "home", "zone_id": zone,
                    "position": [-92.0, 0.0, 191.0], "in_world": True,
                }

            def read_full():
                n["full"] += 1
                return {
                    "scene_kind": "sandbox", "zone_id": zone,
                    "nearby": [{"prefab": "evergreen_new"}],
                }

            skill = SP.EnterSandboxSkill(
                run_fn=lambda name: None,
                tap_fn=lambda *a: None,
                coords={"sandbox_bell": {"x": 1, "y": 2, "verified": True}},
                read_fast_fn=read_fast,
                read_full_fn=read_full,
                settle_s=0.05,
            )
            got = skill.execute(snap={"scene_kind": "home", "zone_id": zone})
            self.assertTrue(got.ok, got)
            self.assertEqual(got.code, "OK")
            self.assertEqual(got.delta, {"entered_sandbox": 1})
            self.assertGreaterEqual(n["full"], 1)
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time

    def test_enter_sandbox_same_home_small_move_not_false_positive(self):
        """还在家园、全量仍是 home 时，坐标差 5 格不能报进入沙盒。"""
        zone = 1297858224
        orig_sleep, orig_time = self._freeze_skill_clock()
        try:
            n = {"fast": 0, "full": 0}

            def read_fast():
                n["fast"] += 1
                pos = [15.0, 0.0, 17.0] if n["fast"] == 1 else [20.0, 0.0, 17.0]
                return {
                    "scene_kind": "home", "zone_id": zone,
                    "position": pos, "in_world": True,
                }

            def read_full():
                n["full"] += 1
                return {"scene_kind": "home", "zone_id": zone}

            skill = SP.EnterSandboxSkill(
                run_fn=lambda name: None,
                tap_fn=lambda *a: None,
                coords={"sandbox_bell": {"x": 1, "y": 2, "verified": True}},
                read_fast_fn=read_fast,
                read_full_fn=read_full,
                settle_s=0.05,
            )
            bad = skill.execute(snap={"scene_kind": "home", "zone_id": zone})
            self.assertFalse(bad.ok)
            self.assertEqual(bad.code, "STUCK")
            self.assertNotEqual((bad.delta or {}).get("entered_sandbox"), 1)
            self.assertIn("未能进入沙盒", bad.reason)
            self.assertGreaterEqual(n["full"], 1)
            self.assertFalse(skill._sandbox_confirmed(
                {"in_world": True, "scene_kind": "home", "zone_id": zone,
                 "position": [20.0, 0.0, 17.0]},
                zone,
                [15.0, 0.0, 17.0],
            ))
            self.assertFalse(skill._sandbox_confirmed(
                {"in_world": True, "scene_kind": "unknown", "zone_id": zone,
                 "position": [20.0, 0.0, 17.0]},
                zone,
                [15.0, 0.0, 17.0],
                True,
            ))
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time

    def test_enter_sandbox_success_resets_noop_streak(self):
        fd, path = tempfile.mkstemp(prefix="esc-enter-", suffix=".json")
        os.close(fd)
        os.remove(path)
        try:
            mon = CAMP.ExpectationMonitor(path=path, max_strikes=3, max_noop=6)
            snap = {
                "scene_kind": "home",
                "hp": 140,
                "inventory": {"log": 0},
                "campaign_stage": "PREFLIGHT_PREP",
                "missing": [{"item": "twigs", "have": 0, "need": 4}],
            }
            camp = {"name": "wood_2_stacks", "stage": "PREFLIGHT_PREP"}
            fail = SB.SkillResult(False, "NO_TARGET", {}, 0.0, "附近没有", True)
            for i in range(5):
                got = mon.observe(fail, snap, camp, skill="gather_flint")
                self.assertFalse(got["escalate"], i)
            self.assertGreaterEqual(mon._noop_streak, 5)
            ok = SB.SkillResult(
                True, "OK", {"entered_sandbox": 1}, 0.2, "已进入沙盒", False,
            )
            sixth = mon.observe(ok, snap, camp, skill="enter_sandbox")
            self.assertFalse(sixth["escalate"], sixth)
            self.assertEqual(mon._noop_streak, 0)
            self.assertEqual(mon._miss_run, 0)
            self.assertIsNone(mon._noop_skill)
            self.assertIsNone(mon._miss_sig)
            self.assertFalse(os.path.exists(path))
            # 切场景同样清零，不能把刚进沙盒的下一拍再当成第 6 次空转。
            mon._noop_streak = 5
            mon._miss_run = 5
            mon._noop_skill = "gather_flint"
            mon._miss_sig = (("twigs", 0, 4),)
            mon._last_scene = "home"
            switched = dict(snap, scene_kind="sandbox")
            again = mon.observe(fail, switched, camp, skill="gather_flint")
            self.assertFalse(again["escalate"], again)
            self.assertEqual(mon._noop_streak, 0)
            self.assertEqual(mon._miss_run, 0)
            self.assertEqual(mon._last_scene, "sandbox")
        finally:
            if os.path.exists(path):
                os.remove(path)


class LocationLabelTests(unittest.TestCase):
    def _perc(self, scene, nearby, pos=(12.2, 0.0, 8.4)):
        class GS:
            def read_states(self, allow_discover=False, units=False, inventory=False):
                st = {
                    "health": 140, "hunger": 160, "sanity": 140,
                    "position": None if pos is None else list(pos),
                    "in_world": True,
                    "scene_kind": scene,
                }
                if units:
                    st["nearby"] = list(nearby)
                if inventory:
                    st["inventory"] = {"axe": 1, "torch": 1}
                return st

        return PERC.Perception(gs_mod=GS(), home_level=4)

    def test_read_full_location_label_enters_policy_state(self):
        import policy as P
        import loop
        trees = [
            {"prefab": "evergreen", "actions": [5], "dist": 4.0, "x": 1, "z": 0},
            {"prefab": "evergreen", "actions": [5], "dist": 5.0, "x": 2, "z": 0},
            {"prefab": "evergreen", "actions": [5], "dist": 6.0, "x": 3, "z": 1},
        ]
        home = self._perc("home", [
            {"prefab": "home_warehouse", "dist": 6.0},
            {"prefab": "multiplayer_portal", "dist": 18.0},
        ], pos=(10.2, 0.0, -3.4))
        full = home.read_full(force=True)
        self.assertEqual(full["location_label"], "家园·仓库旁")
        self.assertTrue(P._state_text(full).startswith("位置区=家园·仓库旁"))
        self.assertEqual(home.read_fast()["location_label"], "家园·仓库旁")
        home.invalidate()
        self.assertEqual(home.read_fast()["location_label"], "家园")
        loc = loop._loc_summary(full)
        self.assertTrue(loc.startswith("[loc] 位置=家园·仓库旁"))
        self.assertIn("场景=home", loc)
        self.assertIn("axe×1", loc)
        self.assertIn("空格=", loc)

        gate = self._perc("home", [
            {"prefab": "home_gate", "dist": 9.0, "name": "家园之门"},
            {"prefab": "home_warehouse", "dist": 40.0},
        ])
        gate_full = gate.read_full(force=True)
        self.assertEqual(gate_full["location_label"], "家园·家园之门旁")
        self.assertTrue(P._state_text(gate_full).startswith("位置区=家园·家园之门旁"))

        portal = self._perc("sandbox", [
            {"prefab": "multiplayer_portal", "dist": 8.0},
        ] + trees, pos=(-92.2, 0.0, 191.6))
        portal_full = portal.read_full(force=True)
        self.assertEqual(portal_full["location_label"], "沙盒·绚丽之门")
        self.assertEqual(portal_full["scene_kind"], "sandbox")
        self.assertTrue(P._state_text(portal_full).startswith("位置区=沙盒·绚丽之门"))

        woods = self._perc("sandbox", trees, pos=(30.2, 0.0, 4.2))
        woods_full = woods.read_full(force=True)
        self.assertEqual(woods_full["location_label"], "沙盒·树林(3棵活树)")
        self.assertTrue(P._state_text(woods_full).startswith("位置区=沙盒·树林(3棵活树)"))
        self.assertEqual(woods.read_fast()["location_label"], "沙盒·树林(3棵活树)")

        far = self._perc("sandbox", [
            {"prefab": "multiplayer_portal", "dist": 30.0},
            {"prefab": "flint", "actions": [9], "dist": 3.0},
        ], pos=(4.2, 0.0, 5.8))
        self.assertEqual(far.read_full(force=True)["location_label"], "沙盒·野外(4,6)")

        bare = self._perc("home", [], pos=None)
        self.assertEqual(bare.read_full(force=True)["location_label"], "家园")
        self.assertEqual(
            PERC.Perception(gs_mod=None)._location_label("unknown", None, [], []),
            "未知位置",
        )
        self.assertTrue(P._state_text({"scene": "game", "panel": None}).startswith("场景=game"))


class HomeWildSplitTests(unittest.TestCase):
    def test_ready_home_enters_sandbox_before_any_wall(self):
        planner = CAMP.CampaignPlanner(path=False)
        planner.plan_wood_campaign(target_stacks=2, home_level=4)
        planner.state.stage = "PREFLIGHT_PREP"
        home = {
            "scene_kind": "home",
            "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "inventory": {"axe": 1, "torch": 2, "twigs": 4},
            "bag_free_slots": 4,
        }
        self.assertEqual(
            planner.check_preflight(home)["prep_skills"],
            ["gather_flint", "gather_cutgrass"],
        )
        first = planner.allowed_skills(home)
        self.assertEqual(list(first), ["enter_sandbox"])
        self.assertEqual(first["enter_sandbox"], CAMP.READY_WILD_ENTER_DESC)
        self.assertNotIn("gather_flint", first)
        self.assertNotIn("woodcut", first)
        # 第二次仍然直接放行，不要求先撞墙。
        self.assertEqual(list(planner.allowed_skills(home)), ["enter_sandbox"])

        no_axe = dict(home, inventory={"torch": 2, "twigs": 4}, equipped=None)
        no_axe_allowed = planner.allowed_skills(no_axe)
        self.assertNotIn("enter_sandbox", no_axe_allowed)
        self.assertNotIn("craft_axe", no_axe_allowed)
        self.assertIn("gather_flint", no_axe_allowed)
        no_torch = dict(home, inventory={"axe": 1, "twigs": 4})
        no_torch_allowed = planner.allowed_skills(no_torch)
        self.assertNotIn("enter_sandbox", no_torch_allowed)
        self.assertNotIn("craft_torch", no_torch_allowed)
        self.assertIn("gather_cutgrass", no_torch_allowed)
        tight = dict(home, bag_free_slots=3)
        self.assertNotIn("enter_sandbox", planner.allowed_skills(tight))
        self.assertIn("free_bag_slots", planner.allowed_skills(tight))
        ware = dict(home, inventory={"torch": 2, "twigs": 4}, warehouse={"axe": 3})
        self.assertNotIn("enter_sandbox", planner.allowed_skills(ware))
        one_torch = dict(home, inventory={"axe": 1, "torch": 1, "twigs": 4})
        self.assertIn("craft_torch", planner.check_preflight(one_torch)["prep_skills"])
        # 已有 1 支火把，第二支因没草做不了：出门底线够，直奔沙盒采草，不再空点 craft_torch。
        opened_one = planner.allowed_skills(one_torch)
        self.assertEqual(list(opened_one), ["enter_sandbox"])
        self.assertEqual(opened_one["enter_sandbox"], CAMP.READY_WILD_ENTER_DESC)
        self.assertNotIn("craft_torch", opened_one)

        box = dict(home, scene_kind="sandbox")
        planner.state.stage = "PREFLIGHT_PREP"
        box_allowed = planner.allowed_skills(box)
        self.assertIn("gather_flint", box_allowed)
        self.assertIn("gather_cutgrass", box_allowed)
        self.assertNotIn("enter_sandbox", box_allowed)
        self.assertNotIn("woodcut", box_allowed)


class BlockedSectorTests(unittest.TestCase):
    def test_gather_skips_farther_targets_behind_the_same_wall(self):
        walks = []
        taps = []

        class Move:
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=8):
                walks.append(list(target))
                if target[0] > 0:
                    return {"ok": False, "arrived": False, "off_route": True, "dist": 6.0}
                return {"ok": True, "arrived": True, "off_route": False}

        skill = SP.GatherSkill(
            "gather_flint", "flint",
            tap_fn=lambda *a: taps.append(a),
            move_skill=Move(),
            now_fn=lambda: 1000.0,
            settle_s=0.0,
        )
        snap = {
            "position": [0, 0, 0],
            "inventory": {"flint": 0},
            "nearby": [
                {"prefab": "flint", "actions": [9], "dist": 6.0,
                 "x": 6, "z": 0, "unit_id": "east-near"},
                {"prefab": "flint", "actions": [9], "dist": 14.0,
                 "x": 14, "z": 1, "unit_id": "east-far-1"},
                {"prefab": "flint", "actions": [9], "dist": 18.0,
                 "x": 18, "z": -1, "unit_id": "east-far-2"},
                {"prefab": "flint", "actions": [9], "dist": 7.0,
                 "x": -7, "z": 0, "unit_id": "west"},
            ],
        }
        got = skill.execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(walks, [[6.0, 0.0, 0.0], [-7.0, 0.0, 0.0]])
        self.assertEqual(taps, [SP.INTERACT_BTN])
        self.assertTrue(skill.walls.is_blocked((0, 0), (14, 1), 1000.0))
        self.assertTrue(skill.walls.is_blocked((0, 0), (18, -1), 1000.0))
        self.assertFalse(skill.walls.is_blocked((0, 0), (-7, 0), 1000.0))
        self.assertNotIn("east-far-1", skill.blacklist)
        self.assertNotIn("east-far-2", skill.blacklist)
        self.assertEqual(skill.blacklist.get("east-near"), 1120.0)


class PhaseCacheTests(unittest.TestCase):
    def test_long_timeout_invalidates_stale_phase(self):
        import loop

        class Perc:
            def __init__(self):
                self.invalidated = 0
                self.fast = 0

            def invalidate(self):
                self.invalidated += 1

            def read_fast(self):
                self.fast += 1

        perc = Perc()
        late = SB.SkillResult(False, "TIMEOUT", {}, 2.0, "砍到上限树还在", True)
        loop._refresh_after_skill(perc, "woodcut", late)
        self.assertEqual(perc.invalidated, 1)
        self.assertEqual(perc.fast, 1)

        quick = SB.SkillResult(False, "NO_TARGET", {}, 0.2, "附近没有可砍的活树", True)
        loop._refresh_after_skill(perc, "woodcut", quick)
        self.assertEqual(perc.invalidated, 1)

        stuck = SB.SkillResult(False, "STUCK", {}, 2.5, "未走到", True)
        loop._refresh_after_skill(perc, "gather_flint", stuck)
        self.assertEqual(perc.invalidated, 2)

        idle = SB.SkillResult(False, "TIMEOUT", {}, 9.0, "待命", True)
        loop._refresh_after_skill(perc, "idle", idle)
        self.assertEqual(perc.invalidated, 2)

    def test_cached_sandbox_phase_refreshes_without_full_reread(self):
        import loop

        class Cached:
            def __init__(self):
                self._full = {"scene_kind": "sandbox", "time_phase": "day", "hp": 140}
                self._full_ts = 10.0
                self.clock_calls = 0
                self.clock_fn = self._clock

            def _clock(self):
                self.clock_calls += 1
                return "dusk"

            def read_full(self, force=False, ttl=12.0):
                return dict(self._full)

            @staticmethod
            def _parse_phase(got):
                return got if got in ("day", "dusk", "night") else None

        perc = Cached()
        seen = {"ts": 0.0, "tick": None}
        snap = loop._read_campaign_snap(perc, 12.0, 1, seen)
        self.assertEqual(snap["time_phase"], "dusk")
        self.assertEqual(perc._full["time_phase"], "dusk")
        self.assertEqual(perc.clock_calls, 1)

        class Fresh:
            def __init__(self):
                self._full = None
                self._full_ts = 0.0
                self.clock_calls = 0
                self.clock_fn = lambda: self._bump()

            def _bump(self):
                self.clock_calls += 1
                return "night"

            def read_full(self, force=False, ttl=12.0):
                self._full = {"scene_kind": "sandbox", "time_phase": "day"}
                self._full_ts = 99.0
                return dict(self._full)

            @staticmethod
            def _parse_phase(got):
                return got

        fresh = Fresh()
        got = loop._read_campaign_snap(fresh, 12.0, 0, {"ts": 0.0, "tick": None})
        self.assertEqual(got["time_phase"], "day")
        self.assertEqual(fresh.clock_calls, 0)


class StumpAndFrontierTests(unittest.TestCase):
    def test_diggable_stump_rejects_live_trees_and_forbids(self):
        import domain_kb as D
        self.assertTrue(D.is_diggable_stump(
            {"prefab": "evergreen_stump", "actions": [11]}))
        self.assertTrue(D.is_diggable_stump(
            {"prefab": "stump", "actions": ["11"]}))
        self.assertTrue(D.is_diggable_stump(
            {"prefab": "evergreen", "actions": [11]}))
        self.assertTrue(D.is_diggable_stump(
            {"prefab": "tree_marsh", "actions": [11, 9]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "evergreen", "actions": [5, 248]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "evergreen", "actions": [5, 11]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "sapling", "actions": [11]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "grass", "actions": [11]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "berrybush", "actions": [11]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "mound", "actions": [11]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "grave", "actions": [11]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "flower", "actions": [11]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "reeds", "actions": [11]}))
        self.assertFalse(D.is_diggable_stump(
            {"prefab": "marble_stump", "actions": [11]}))
        self.assertFalse(D.is_diggable_stump({"prefab": "evergreen", "actions": [9]}))
        self.assertFalse(D.is_diggable_stump("evergreen_stump"))
        self.assertFalse(D.is_diggable_stump({"prefab": "", "actions": [11]}))
        text = D.summary_for_prompt()
        self.assertIn("铲子", text)
        self.assertIn("树苗", text)
        self.assertNotIn("含 11", text)
        self.assertIn("shovel", SP.PROTECTED_PREFABS)
        self.assertIn("goldenshovel", SP.PROTECTED_PREFABS)
        self.assertFalse(SP._is_junk("shovel"))

    def test_map_explorer_pushes_frontier_and_skips_blocked(self):
        ex = SP.MapExplorer()
        self.assertEqual(ex.cell_of((32, 0)), (2, 0))
        self.assertEqual(ex.cell_of([32, 1, 0]), (2, 0))
        pos = [0.0, 0.0, 0.0]
        cells = []
        for _ in range(4):
            ex.mark_pos(pos, 0)
            nxt = ex.next_frontier(pos)
            cell = ex.cell_of(nxt)
            self.assertIsNotNone(cell)
            self.assertNotIn(cell, ex.visited)
            self.assertNotIn(cell, cells)
            cells.append(cell)
            pos = nxt
        self.assertEqual(cells, [(1, 0), (2, 0), (3, 0), (4, 0)])
        self.assertNotIn((0, 0), cells)

        blocked = SP.MapExplorer()
        blocked.mark_pos([0, 0, 0])
        blocked.mark_blocked([16, 0, 0])
        nxt = blocked.next_frontier([0, 0, 0])
        self.assertEqual(blocked.cell_of(nxt), (0, 1))
        self.assertNotIn((1, 0), [blocked.cell_of(nxt)])

        walls = SP.BlockedSectorMemory()
        walls.record((0, 0), (16, 0), 10.0)
        walled = SP.MapExplorer()
        walled.mark_pos([0, 0, 0], trees_count=2)
        self.assertEqual(walled.forests, [(0.0, 0.0)])
        walled.mark_pos([0, 0, 0], trees_count=2)
        self.assertEqual(len(walled.forests), 1)
        skipped = walled.next_frontier([0, 0, 0], walls, 10.0)
        self.assertNotEqual(walled.cell_of(skipped), (1, 0))
        self.assertEqual(walled.cell_of(skipped), (0, 1))

        full = SP.MapExplorer()
        full.visited.add((0, 0))
        for r in range(1, 5):
            for dz in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dz)) == r:
                        full.visited.add((dx, dz))
        again = full.next_frontier([0, 0, 0])
        self.assertEqual(full.cell_of(again), (1, 0))
        self.assertIn((0, 0), full.visited)
        self.assertNotIn((2, 0), full.visited)

    def _chop_skill(self, state, equip, shovel=1, golden=0, swing_sleep=0):
        taps = []
        walks = []

        def tap(x, y=None):
            taps.append((x, y))
            if (x, y) == (1904, 660):
                state["swings"] += 1
                state["axe_dur"] -= 1
                if state["swings"] >= 5:
                    state["phase"] = "down"
            if (x, y) == (1980, 845):
                state["log"] += 1

        class Move:
            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                walks.append((list(target), arrive_dist))
                return {"ok": True, "dist": 0.4}

        def read_fast():
            return {
                "axe_dur": state["axe_dur"],
                "tree_present": state["phase"] != "down",
                "equipped": "axe",
                "log": state["log"],
            }

        def read_full():
            nearby = []
            if state["phase"] == "down":
                nearby = [
                    {"prefab": "evergreen_stump", "actions": [11], "x": 5.1, "z": 6.0},
                    {"prefab": "sapling", "actions": [11], "x": 5.2, "z": 6.0},
                    {"prefab": "grass", "actions": [11], "x": 5.0, "z": 6.2},
                    {"prefab": "log", "x": 5.2, "z": 6.1},
                ]
            inv = {"log": state["log"], "axe": 1, "shovel": shovel}
            if golden:
                inv["goldenshovel"] = golden
            return {
                "inventory": inv,
                "nearby": nearby,
                "equipped": "axe",
                "position": [5, 0, 6],
            }

        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=read_fast, read_full_fn=read_full,
            move_skill=Move(), equip_skill=equip, swing_sleep=swing_sleep,
            btn_fn=lambda name: (1904, 660) if name == "chop" else (1980, 845),
        )
        snap = {
            "equipped": "axe",
            "axe_dur": 100,
            "position": [5, 0, 6],
            "inventory": {"log": 0, "axe": 1, "shovel": shovel, "goldenshovel": golden},
            "choppable_trees": [
                {"unit_id": 4, "prefab": "evergreen", "actions": [5], "dist": 1.0, "x": 5, "z": 6},
            ],
        }
        return skill, snap, taps, walks

    def test_chop_digs_stump_when_shovel_owned_and_skips_without(self):
        state = {"phase": "chop", "axe_dur": 100, "log": 0, "swings": 0}
        equips = []

        class Equip:
            def execute(self, prefab, snap=None, **kwargs):
                equips.append(prefab)
                return SB.SkillResult(True, "OK", {}, 0.0, "ok", False)

        slept = []
        old_sleep = SP.time.sleep
        SP.time.sleep = lambda s: slept.append(s)
        try:
            skill, snap, taps, walks = self._chop_skill(state, Equip(), shovel=1)
            result = skill.execute(snap)
        finally:
            SP.time.sleep = old_sleep
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta.get("stumps_dug"), 1)
        self.assertGreater(result.delta["log"], 0)
        self.assertEqual(equips, ["shovel"])
        self.assertTrue(any(abs(t[0][0] - 5.1) < 0.01 and t[1] == 1.2 for t in walks))
        self.assertNotIn(0.6, slept)

        bare_state = {"phase": "chop", "axe_dur": 100, "log": 0, "swings": 0}
        bare_equips = []

        class NoEquip:
            def execute(self, prefab, snap=None, **kwargs):
                bare_equips.append(prefab)
                return SB.SkillResult(True, "OK", {}, 0.0, "ok", False)

        bare, bare_snap, _t, _w = self._chop_skill(bare_state, NoEquip(), shovel=0)
        missed = bare.execute(bare_snap)
        self.assertTrue(missed.ok, missed)
        self.assertGreater(missed.delta["log"], 0)
        self.assertNotIn("stumps_dug", missed.delta)
        self.assertEqual(bare_equips, [])

        both = {"phase": "chop", "axe_dur": 100, "log": 0, "swings": 0}
        picked = []

        class Prefer:
            def execute(self, prefab, snap=None, **kwargs):
                picked.append(prefab)
                return SB.SkillResult(True, "OK", {}, 0.0, "ok", False)

        gold, gold_snap, _gt, _gw = self._chop_skill(both, Prefer(), shovel=1, golden=1)
        got = gold.execute(gold_snap)
        self.assertEqual(got.delta.get("stumps_dug"), 1)
        self.assertEqual(picked, ["goldenshovel"])

        failed = {"phase": "chop", "axe_dur": 100, "log": 0, "swings": 0}

        class BadEquip:
            def execute(self, prefab, snap=None, **kwargs):
                return SB.SkillResult(False, "NO_TOOL", {}, 0.0, "no", True)

        stuck, stuck_snap, _st, _sw = self._chop_skill(failed, BadEquip(), shovel=1)
        kept = stuck.execute(stuck_snap)
        self.assertTrue(kept.ok, kept)
        self.assertNotIn("stumps_dug", kept.delta)
        self.assertGreater(kept.delta["log"], 0)

    def test_sandbox_shovel_gate_and_roam_does_not_count_tree(self):
        import loop
        planner = CAMP.CampaignPlanner(path=False)
        planner.state.stage = "SANDBOX_WORK"
        base = {
            "scene_kind": "sandbox",
            "hp": 140, "sanity": 140, "hunger": 160,
            "bag_free_slots": 8,
            "equipped": "axe",
            "inventory": {
                "axe": 1, "torch": 1, "twigs": 2, "flint": 2,
                "shovel": 0, "goldenshovel": 0,
            },
        }
        allowed = planner.allowed_skills(base)
        self.assertIn("craft_shovel", allowed)
        self.assertIn("woodcut", allowed)
        self.assertEqual(
            allowed["craft_shovel"],
            "造铲子：树枝×2 燧石×2，25耐久可挖树根额外+1原木",
        )

        owned = dict(base, inventory={"axe": 1, "twigs": 4, "flint": 4, "shovel": 1})
        self.assertNotIn("craft_shovel", planner.allowed_skills(owned))
        golden = dict(
            base, equipped={"prefab": "goldenshovel"},
            inventory={"axe": 1, "twigs": 4, "flint": 4},
        )
        self.assertNotIn("craft_shovel", planner.allowed_skills(golden))
        poor = dict(base, inventory={"axe": 1, "twigs": 1, "flint": 2, "shovel": 0})
        self.assertNotIn("craft_shovel", planner.allowed_skills(poor))
        spent = {
            "scene_kind": "sandbox",
            "hp": 140, "sanity": 140, "hunger": 160,
            "bag_free_slots": 8,
            "equipped": None,
            "inventory": {
                "axe": 0, "goldenaxe": 0, "twigs": 2, "flint": 2,
                "torch": 1, "shovel": 0,
            },
        }
        self.assertEqual(list(planner.allowed_skills(spent)), ["craft_axe"])

        planner.coords = {
            "craft_tab_fire": {"x": 1, "y": 2, "verified": True},
            "craft_cat_tools": {"x": 1, "y": 2, "verified": True},
            "craft_slot_shovel": {"x": 1, "y": 2, "verified": False},
        }
        self.assertNotIn("craft_shovel", planner.allowed_skills(base))
        planner.coords = None
        self.assertIn("craft_shovel", planner.allowed_skills(base))
        self.assertIn("craft_shovel", SP.build_registry().names())

        roam = SB.SkillResult(True, "OK", {"roam_dist": 16.0, "trees_found": 2}, 0.0, "漫游", False)
        loop._note_campaign(planner, "woodcut", roam)
        self.assertEqual(planner.state.stats["trees_chopped"], 0)
        chop = SB.SkillResult(True, "OK", {"log": 1, "swings": 5}, 0.0, "砍倒", False)
        loop._note_campaign(planner, "woodcut", chop)
        self.assertEqual(planner.state.stats["trees_chopped"], 1)
        loop._note_campaign(planner, "woodcut", roam)
        self.assertEqual(planner.state.stats["trees_chopped"], 1)
        axe = SB.SkillResult(True, "OK", {"axe": 1}, 0.0, "造斧", False)
        loop._note_campaign(planner, "craft_axe", axe)
        self.assertEqual(planner.state.stats["axes_crafted"], 1)
        loop._note_campaign(
            planner, "craft_axe",
            SB.SkillResult(False, "NO_TOOL", {}, 0.0, "no", True),
        )
        self.assertEqual(planner.state.stats["axes_crafted"], 1)
        loop._note_campaign(
            planner, "craft_torch",
            SB.SkillResult(True, "OK", {"torch": 1}, 0.0, "造火把", False),
        )
        self.assertEqual(planner.state.stats["torches_crafted"], 1)


def _paint_sector(arr, cx, cy, radius, d0, d1, color):
    import numpy as np
    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    dx = xx - cx
    dy = yy - cy
    dist = np.sqrt(dx * dx + dy * dy)
    ang = (np.degrees(np.arctan2(dx, -dy)) + 360.0) % 360.0
    if d0 <= d1:
        sel = (dist <= radius) & (ang >= d0) & (ang < d1)
    else:
        sel = (dist <= radius) & ((ang >= d0) | (ang < d1))
    arr[sel, 0] = color[0]
    arr[sel, 1] = color[1]
    arr[sel, 2] = color[2]


def _paint_pointer(arr, cx, cy, radius, tip):
    """黑边双头针，只有箭头端填米白。角度 0=12 点顺时针。"""
    import math
    import numpy as np
    cream = (200, 190, 160)
    for end, fill in ((tip, True), ((tip + 180.0) % 360.0, False)):
        for f in np.linspace(0.46, 0.86, 28):
            rad = radius * float(f)
            for da in np.linspace(-7.0, 7.0, 15):
                th = math.radians(end + float(da) - 90.0)
                x = int(round(cx + rad * math.cos(th)))
                y = int(round(cy + rad * math.sin(th)))
                if 0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]:
                    arr[y, x, 0] = 8
                    arr[y, x, 1] = 8
                    arr[y, x, 2] = 8
        if not fill:
            continue
        for f in np.linspace(0.52, 0.80, 20):
            rad = radius * float(f)
            for da in np.linspace(-3.2, 3.2, 9):
                th = math.radians(end + float(da) - 90.0)
                x = int(round(cx + rad * math.cos(th)))
                y = int(round(cy + rad * math.sin(th)))
                if 0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]:
                    arr[y, x, 0] = cream[0]
                    arr[y, x, 1] = cream[1]
                    arr[y, x, 2] = cream[2]


def _synth_dial(tip, rgba=False):
    """固定扇区：黄 0..175 白天，红褐 175..300 黄昏，蓝 300..360 夜。"""
    import numpy as np
    import clock
    cx, cy = clock.DIAL_CENTER
    radius = clock.DIAL_RADIUS
    arr = np.zeros((400, 400, 4 if rgba else 3), dtype=np.uint8)
    if rgba:
        arr[..., 3] = 255
    yellow = (196, 167, 66)
    dusk = (164, 90, 82)
    night = (55, 62, 82)
    _paint_sector(arr, cx, cy, radius + 2, 0, 175, yellow)
    _paint_sector(arr, cx, cy, radius + 2, 175, 300, dusk)
    _paint_sector(arr, cx, cy, radius + 2, 300, 360, night)
    _paint_pointer(arr, cx, cy, radius, tip)
    return arr


class Round7ClockTests(unittest.TestCase):
    def _ang_err(self, got, expect):
        d = abs(float(got) - float(expect)) % 360.0
        return min(d, 360.0 - d)

    def test_pointer_phases_and_rgba(self):
        import clock
        cases = (
            (45.0, clock.DAY),
            (280.0, clock.DUSK),
            (340.0, clock.NIGHT),
            # 黄昏末期，+24° 已进入夜扇区（300°），必须提前报 dusk。
            (282.0, clock.DUSK),
        )
        for tip, want in cases:
            for rgba in (False, True):
                img = _synth_dial(tip, rgba=rgba)
                ang = clock.pointer_angle(img)
                self.assertIsNotNone(ang, (tip, rgba))
                self.assertLessEqual(self._ang_err(ang, tip), 15.0, (tip, ang, rgba))
                ph, _col, ok = clock.phase(img)
                self.assertTrue(ok, (tip, rgba))
                self.assertEqual(ph, want, (tip, ang, ph, rgba))

    def test_no_pointer_falls_back_to_noon_sample(self):
        """没画指针的多彩圆盘仍用 12 点颜色，不因黑边缺失报错。"""
        import numpy as np
        import clock
        cx, cy = clock.DIAL_CENTER
        radius = clock.DIAL_RADIUS
        arr = np.zeros((400, 400, 3), dtype=np.uint8)
        _paint_sector(arr, cx, cy, radius + 2, 330, 150, (196, 167, 66))
        _paint_sector(arr, cx, cy, radius + 2, 150, 330, (164, 90, 82))
        self.assertIsNone(clock.pointer_angle(arr))
        ph, _col, ok = clock.phase(arr)
        self.assertTrue(ok)
        self.assertEqual(ph, clock.DAY)


class Round7CampaignTests(unittest.TestCase):
    def _planner(self):
        planner = CAMP.CampaignPlanner(path=False)
        planner.plan_wood_campaign(target_stacks=2, home_level=4)
        return planner

    def _ready(self, **over):
        snap = {
            "scene_kind": "sandbox",
            "home_level": 4,
            "hp": 90,
            "hunger": 141,
            "sanity": 128,
            "inventory": {
                "axe": 1, "torch": 2, "twigs": 4, "flint": 2, "cutgrass": 4, "log": 0,
            },
            "bag_free_slots": 9,
        }
        snap.update(over)
        return snap

    def test_sandbox_low_hp_does_not_home_recover(self):
        planner = self._planner()
        box = self._ready()
        self.assertEqual(planner.next_stage(box), "SANDBOX_WORK")
        self.assertNotEqual(planner.state.stage, "HOME_RECOVER")

    def test_home_low_hp_recovers(self):
        planner = self._planner()
        home = self._ready(scene_kind="home")
        self.assertEqual(planner.next_stage(home), "HOME_RECOVER")

    def test_sandbox_rest_home_is_not_noop_exempt(self):
        mon = CAMP.ExpectationMonitor(path=False, max_noop=6)
        spinning = SB.SkillResult(True, "OK", {}, 0.0, "沙盒傻等", False)
        snap = {"scene_kind": "sandbox", "hp": 90}
        for i in range(5):
            got = mon.observe(spinning, snap, {"stage": "SANDBOX_WORK"}, skill="rest_home")
            self.assertFalse(got["escalate"], i)
        sixth = mon.observe(spinning, snap, {"stage": "SANDBOX_WORK"}, skill="rest_home")
        self.assertTrue(sixth["escalate"])


class Round7RecoverTests(unittest.TestCase):
    def test_rest_home_refuses_sandbox(self):
        skill = SP.RecoverSkill(wait_s=0)
        got = skill.rest_home(snap={"scene_kind": "sandbox", "hp": 90})
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "WRONG_SCENE")
        self.assertIn("沙盒", got.reason)

    def test_rest_home_allows_home(self):
        skill = SP.RecoverSkill(wait_s=0)
        got = skill.rest_home(snap={"scene_kind": "home", "hp": 90})
        self.assertTrue(got.ok)
        self.assertEqual(got.code, "OK")


class Round7TorchFastTests(unittest.TestCase):
    def test_night_hold_taps_usable_hotbar_instead_of_bag(self):
        taps = []
        equip = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=lambda: {"equipped": {"prefab": "torch", "dur": 20}},
            coords={"hotbar_slot_0": {"x": 748, "y": 980, "verified": True}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131,
            settle_s=0, hotbar_settle_s=0,
        )
        night = SP.NightHoldSkill(equip_skill=equip, hold_s=0)
        snap = {
            "equipped": {"prefab": "axe", "dur": 56},
            "inventory": {"torch": 2, "cutgrass": 0, "twigs": 0},
            "inventory_items": [
                {"prefab": "torch", "slot": 16, "dur": 20, "num": 1, "item_obj_id": 219},
                {"prefab": "torch", "slot": 8, "dur": 100, "num": 1, "item_obj_id": 214},
            ],
            "hotbar_items": [{
                "slot": 0, "prefab": "torch", "dur": 20, "kind": "quick", "item_obj_id": 219,
            }],
        }
        result = night.execute(snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(taps, [(748, 980)])

    def test_dying_hotbar_still_uses_bag_by_default(self):
        """旧契约：EquipSkill 默认 20 vs 100 走背包，不被守夜快路径改掉。"""
        taps = []
        skill = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=lambda: {"equipped": {"prefab": "torch", "dur": 100}},
            coords={"hotbar_slot_0": {"x": 748, "y": 980, "verified": True}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131, settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "axe", "dur": 56},
            "inventory": {"torch": 2},
            "inventory_items": [
                {"prefab": "torch", "slot": 16, "dur": 20, "num": 1, "item_obj_id": 219},
                {"prefab": "torch", "slot": 8, "dur": 100, "num": 1, "item_obj_id": 214},
            ],
            "hotbar_items": [{
                "slot": 0, "prefab": "torch", "dur": 20, "kind": "quick", "item_obj_id": 219,
            }],
        }
        result = skill.execute("torch", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta.get("via"), "bag")
        self.assertNotIn((748, 980), taps)


class SandboxCraftTabTests(unittest.TestCase):
    """沙盒右列没有家园顶格绿植花，火页在第 1 格，不能点到装备剑。"""

    def _coords(self):
        return {
            "craft_tab_fire": {"x": 2230, "y": 353, "verified": True},
            "craft_tab_fire_sandbox": {"x": 2230, "y": 185, "verified": True},
            "craft_cat_tools": {"x": 2028, "y": 518, "verified": True},
            "craft_cat_light": {"x": 2050, "y": 405, "verified": True},
            "craft_slot_axe": {"x": 1500, "y": 200, "verified": True},
            "craft_slot_torch": {"x": 1500, "y": 330, "verified": True},
            "craft_slot_shovel": {"x": 1500, "y": 334, "verified": True},
            "panel_close": {"x": 2205, "y": 55, "verified": True},
        }

    def test_coords_fire_sandbox_is_first_column_slot(self):
        table = json.load(open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8"))
        ent = table["craft_tab_fire_sandbox"]
        self.assertIs(ent["verified"], True)
        x = int(round(float(ent["xf"]) * 2400))
        y = int(round(float(ent["yf"]) * 1080))
        self.assertEqual((x, y), (2230, 185))

    def test_named_craft_picks_tab_by_scene(self):
        calls = []

        class Craft:
            def execute(self, prefab, cn, strategy="search", tab_key=None,
                        cat_key=None, slot_key=None):
                calls.append((prefab, tab_key, cat_key, slot_key))
                return {"ok": True, "recipe": prefab}

        coords = self._coords()
        expect = {
            "torch": ("craft_cat_light", "craft_slot_torch"),
            "axe": ("craft_cat_tools", "craft_slot_axe"),
            "shovel": ("craft_cat_tools", "craft_slot_shovel"),
        }
        for prefab in ("torch", "axe", "shovel"):
            skill = SP.CraftNamedSkill(
                "craft_%s" % prefab, prefab, craft_skill=Craft(), coords=coords,
            )
            got = skill.execute({"scene_kind": "sandbox"})
            self.assertTrue(got.ok, got)
            cat, slot = expect[prefab]
            self.assertEqual(calls[-1], (prefab, "craft_tab_fire_sandbox", cat, slot))

        home = SP.CraftNamedSkill(
            "craft_torch", "torch", craft_skill=Craft(), coords=coords,
        )
        got = home.execute({"scene_kind": "home"})
        self.assertTrue(got.ok, got)
        self.assertEqual(calls[-1][1], "craft_tab_fire")
        self.assertEqual(calls[-1][0], "torch")

    def test_night_hold_passes_sandbox_snap_to_craft_fn(self):
        seen = []

        def craft_fn(name, snap=None):
            seen.append((name, snap))
            return {"ok": True}

        class Equip:
            def execute(self, prefab, snap=None, **kwargs):
                return SB.SkillResult(True, "OK", {}, 0.0, "eq", False)

        skill = SP.NightHoldSkill(
            craft_fn=craft_fn, equip_skill=Equip(), hold_s=0,
        )
        snap = {
            "scene_kind": "sandbox",
            "equipped": None,
            "inventory": {"cutgrass": 4, "twigs": 4},
            "inventory_items": [],
        }
        result = skill.execute(snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(seen[0][0], "torch")
        self.assertIsInstance(seen[0][1], dict)
        self.assertEqual(seen[0][1].get("scene_kind"), "sandbox")


class CraftGainTests(unittest.TestCase):
    def test_named_craft_rejects_missing_mats_and_fake_ok(self):
        order = []

        def craft_fn(prefab, snap=None):
            order.append("craft")
            return {"ok": True, "next_panel": "craft", "reason": "造了"}

        def tap(x, y=None):
            order.append(("tap", x, y))

        coords = {"panel_close": {"x": 2205, "y": 55, "verified": True}}
        bag = {"torch": 0}

        def read_full():
            order.append("read")
            return {"inventory": dict(bag), "equipped": None}

        skill = SP.CraftNamedSkill(
            "craft_torch", "torch", craft_fn=craft_fn, coords=coords, tap_fn=tap,
            read_full_fn=read_full,
        )
        denied = skill.execute({"inventory": {"cutgrass": 0, "twigs": 2, "torch": 0}})
        self.assertFalse(denied.ok)
        self.assertEqual(denied.code, "NO_MATERIAL")
        self.assertIn("缺少原料 cutgrass(0/2)，无法造 torch", denied.reason)
        self.assertEqual(order, [])

        fake = skill.execute({"inventory": {"cutgrass": 2, "twigs": 2, "torch": 0}})
        self.assertFalse(fake.ok)
        self.assertEqual(fake.code, "NO_TOOL")
        self.assertEqual(fake.delta, {})
        self.assertIn("未增加", fake.reason)
        self.assertEqual(order, ["craft", ("tap", 2205, 55), "read"])

        bag["torch"] = 1
        order.clear()
        good = skill.execute({"inventory": {"cutgrass": 2, "twigs": 2, "torch": 0}})
        self.assertTrue(good.ok, good)
        self.assertEqual(good.code, "OK")
        self.assertEqual(good.delta, {"torch": 1})
        self.assertEqual(order[0], "craft")
        self.assertEqual(order[-1], "read")

        # 没传背包、没注入读数：旧离线路径仍报 OK。
        bare = SP.CraftNamedSkill("craft_torch", "torch", craft_fn=craft_fn)
        legacy = bare.execute()
        self.assertTrue(legacy.ok, legacy)
        self.assertEqual(legacy.code, "OK")

        wired = SP.build_registry(read_full_fn=read_full)
        self.assertIs(wired.get("craft_axe").read_full_fn, read_full)
        self.assertIs(wired.get("craft_torch").read_full_fn, read_full)
        self.assertIs(wired.get("craft_shovel").read_full_fn, read_full)


class GatherRoamSandboxHoldTests(unittest.TestCase):
    def test_sandbox_roam_finds_grass_and_switches_off_cliff(self):
        walks = []
        state = {"pos": [0.0, 0.0, 0.0], "nearby": []}

        class Move:
            def walk_to(self, pos_fn, target, arrive_dist=2.5, max_steps=6):
                walks.append((list(target), arrive_dist, max_steps))
                state["pos"] = [float(target[0]), 0.0, float(target[2])]
                state["nearby"] = [{
                    "prefab": "grass", "actions": [8], "dist": 1.5,
                    "x": float(target[0]) + 1.0, "z": float(target[2]),
                    "unit_id": "grass-1",
                }]
                return {"ok": True, "arrived": True, "dist": 1.0}

        def read_full():
            return {
                "position": list(state["pos"]),
                "nearby": list(state["nearby"]),
                "choppable_trees": [],
                "scene_kind": "sandbox",
            }

        skill = SP.GatherSkill(
            "gather_cutgrass", "cutgrass",
            move_skill=Move(),
            read_full_fn=read_full,
            read_fast_fn=lambda: {"position": list(state["pos"])},
            now_fn=lambda: 1000.0,
            settle_s=0.0,
        )
        got = skill.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "nearby": [],
            "choppable_trees": [],
            "inventory": {"cutgrass": 0},
        })
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertIn("漫游寻 cutgrass", got.reason)
        self.assertGreaterEqual(got.delta["roam_dist"], 3.0)
        self.assertGreaterEqual(got.delta["found"], 1)
        self.assertEqual(set(got.delta), {"roam_dist", "found"})
        self.assertEqual(walks[0][0], [16.0, 0.0, 0.0])
        self.assertEqual(walks[0][1], 2.5)
        self.assertEqual(walks[0][2], 6)
        self.assertEqual(len(walks), 1)

        cliff_walks = []
        cliff = {"pos": [0.0, 0.0, 0.0], "nearby": []}

        class Cliff:
            def walk_to(self, pos_fn, target, arrive_dist=2.5, max_steps=6):
                cliff_walks.append(list(target))
                if target[0] > 1:
                    return {"off_route": True, "arrived": False, "dist": 1.0}
                cliff["pos"] = [float(target[0]), 0.0, float(target[2])]
                cliff["nearby"] = [{
                    "prefab": "grass", "actions": [8], "dist": 1.2,
                    "x": float(target[0]), "z": float(target[2]) + 1.0,
                    "unit_id": "grass-n",
                }]
                return {"ok": True, "arrived": True, "dist": 0.8}

        def read_cliff():
            return {
                "position": list(cliff["pos"]),
                "nearby": list(cliff["nearby"]),
                "choppable_trees": [],
            }

        switched = SP.GatherSkill(
            "gather_cutgrass", "cutgrass",
            move_skill=Cliff(),
            read_full_fn=read_cliff,
            now_fn=lambda: 50.0,
            settle_s=0.0,
        )
        turned = switched.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "nearby": [],
            "choppable_trees": [],
        })
        self.assertTrue(turned.ok, turned)
        self.assertEqual(cliff_walks[0], [16.0, 0.0, 0.0])
        self.assertEqual(cliff_walks[1], [0.0, 0.0, 16.0])
        self.assertLessEqual(len(cliff_walks), 3)
        self.assertIn((1, 0), switched.explorer.blocked)
        self.assertTrue(switched.walls.is_blocked((0, 0), (16, 0), 50.0))
        self.assertGreaterEqual(turned.delta["found"], 1)

        # 走目标时普通 STUCK（非 off_route）仍立刻停，不改去漫游。
        stuck_n = {"n": 0}

        class Stuck:
            def walk_to(self, *a, **k):
                stuck_n["n"] += 1
                return {"arrived": False, "dist": 8.0, "off_route": False}

        stuck = SP.GatherSkill(
            "gather_cutgrass", "cutgrass",
            move_skill=Stuck(), now_fn=lambda: 1.0, settle_s=0.0,
        )
        held = stuck.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "nearby": [{
                "prefab": "grass", "actions": [8], "dist": 8.0,
                "x": 8, "z": 0, "unit_id": "far-grass",
            }],
        })
        self.assertEqual(held.code, "STUCK")
        self.assertEqual(stuck_n["n"], 1)

    def test_home_and_no_move_do_not_roam(self):
        home_walks = []

        class HomeMove:
            def walk_to(self, *a, **k):
                home_walks.append(1)
                return {"ok": True, "arrived": True}

        home = SP.GatherSkill(
            "gather_cutgrass", "cutgrass",
            move_skill=HomeMove(), now_fn=lambda: 1.0,
        )
        missed = home.execute({
            "scene_kind": "home",
            "position": [0, 0, 0],
            "nearby": [],
        })
        self.assertFalse(missed.ok)
        self.assertEqual(missed.code, "NO_TARGET")
        self.assertEqual(home_walks, [])
        self.assertNotIn("roam_dist", missed.delta)

        bare_walks = []

        class AnyMove:
            def walk_to(self, *a, **k):
                bare_walks.append(1)
                return {"ok": True}

        no_scene = SP.GatherSkill(
            "gather_twigs", "twigs", move_skill=AnyMove(), now_fn=lambda: 1.0,
        )
        plain = no_scene.execute({"position": [0, 0, 0], "nearby": []})
        self.assertEqual(plain.code, "NO_TARGET")
        self.assertEqual(bare_walks, [])

        no_move = SP.GatherSkill("gather_flint", "flint", now_fn=lambda: 1.0)
        boxed = no_move.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "nearby": [],
        })
        self.assertEqual(boxed.code, "NO_TARGET")
        self.assertFalse(boxed.ok)

    def test_registry_shares_explorer_and_walls(self):
        reg = SP.build_registry()
        wood = reg.get("woodcut")
        grass = reg.get("gather_cutgrass")
        twigs = reg.get("gather_twigs")
        flint = reg.get("gather_flint")
        self.assertIs(wood.explorer, grass.explorer)
        self.assertIs(wood.walls, grass.walls)
        self.assertIs(twigs.explorer, wood.explorer)
        self.assertIs(flint.walls, wood.walls)
        self.assertIs(twigs.walls, flint.walls)

        lone = SP.GatherSkill("gather_twigs", "twigs")
        other = SP.WoodcutSkill()
        self.assertIsNot(lone.explorer, wood.explorer)
        self.assertIsNot(other.walls, wood.walls)

        class Boom:
            def walk_to(self, pos_fn, target, arrive_dist=2.5, max_steps=6):
                return {"off_route": True, "arrived": False, "dist": 1.0}

        wood.move_skill = Boom()
        wood.read_full_fn = lambda: {
            "position": [0, 0, 0], "choppable_trees": [], "nearby": [],
        }
        wood.swing_sleep = 0
        wood.now_fn = lambda: 80.0
        missed = wood.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "choppable_trees": [],
        })
        self.assertEqual(missed.code, "NO_TARGET")
        self.assertIn((1, 0), grass.explorer.blocked)
        self.assertTrue(grass.walls.is_blocked((0, 0), (16, 0), 80.0))

        grass_walks = []
        state = {"pos": [0.0, 0.0, 0.0]}

        class GrassMove:
            def walk_to(self, pos_fn, target, arrive_dist=2.5, max_steps=6):
                grass_walks.append(list(target))
                state["pos"] = [float(target[0]), 0.0, float(target[2])]
                return {"ok": True, "arrived": True, "dist": 1.0}

        def read_grass():
            pos = state["pos"]
            return {
                "position": list(pos),
                "choppable_trees": [],
                "nearby": [{
                    "prefab": "grass", "actions": [8], "dist": 1.0,
                    "x": pos[0] + 1, "z": pos[2], "unit_id": "shared-g",
                }],
            }

        grass.move_skill = GrassMove()
        grass.read_full_fn = read_grass
        grass.now_fn = lambda: 80.0
        got = grass.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "nearby": [],
            "choppable_trees": [],
        })
        self.assertTrue(got.ok, got)
        self.assertEqual(grass_walks[0], [-16.0, 0.0, 0.0])
        self.assertNotEqual(grass.explorer.cell_of(grass_walks[0]), (1, 0))

    def test_woodcut_same_tick_switches_frontier_after_wall(self):
        walks = []
        state = {"pos": [0.0, 0.0, 0.0], "trees": []}

        class Move:
            def walk_to(self, pos_fn, target, arrive_dist=2.5, max_steps=6):
                walks.append(list(target))
                if len(walks) == 1:
                    return {"off_route": True, "arrived": False, "dist": 1.0}
                state["pos"] = [float(target[0]), 0.0, float(target[2])]
                state["trees"] = [{"prefab": "evergreen", "x": 1, "z": 1, "actions": [5]}]
                return {"ok": True, "arrived": True, "dist": 1.0}

        def read_full():
            return {
                "position": list(state["pos"]),
                "choppable_trees": list(state["trees"]),
            }

        skill = SP.WoodcutSkill(
            move_skill=Move(), read_full_fn=read_full,
            swing_sleep=0, now_fn=lambda: 10.0,
        )
        got = skill.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "choppable_trees": [],
        })
        self.assertTrue(got.ok, got)
        self.assertEqual(walks[0], [16.0, 0.0, 0.0])
        self.assertEqual(walks[1], [0.0, 0.0, 16.0])
        self.assertLessEqual(len(walks), 3)
        self.assertIn((1, 0), skill.explorer.blocked)
        self.assertEqual(got.delta["trees_found"], 1)

        class Always:
            def __init__(self):
                self.n = 0

            def walk_to(self, *a, **k):
                self.n += 1
                return {"off_route": True, "arrived": False, "dist": 0.4}

        move = Always()
        walled = SP.WoodcutSkill(
            move_skill=move,
            read_full_fn=lambda: {"position": [0, 0, 0], "choppable_trees": []},
            swing_sleep=0, now_fn=lambda: 10.0,
        )
        missed = walled.execute({
            "scene_kind": "sandbox",
            "position": [0, 0, 0],
            "choppable_trees": [],
        })
        self.assertEqual(missed.code, "NO_TARGET")
        self.assertEqual(move.n, 3)

    def test_sandbox_work_holds_after_shovel_or_one_torch(self):
        planner = CAMP.CampaignPlanner(path=False)
        planner.plan_wood_campaign(target_stacks=2, home_level=4)
        planner.state.stage = "SANDBOX_WORK"
        after_shovel = {
            "scene_kind": "sandbox",
            "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "bag_free_slots": 8,
            "equipped": None,
            "inventory": {
                "axe": 1, "torch": 2, "twigs": 2, "flint": 0,
                "cutgrass": 4, "shovel": 1,
            },
        }
        self.assertEqual(planner.next_stage(after_shovel), "SANDBOX_WORK")

        one_torch = {
            "scene_kind": "sandbox",
            "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "bag_free_slots": 8,
            "equipped": "axe",
            "inventory": {
                "torch": 1, "twigs": 4, "flint": 2, "cutgrass": 4,
            },
        }
        planner.state.stage = "SANDBOX_WORK"
        self.assertEqual(planner.next_stage(one_torch), "SANDBOX_WORK")

        # 还没进入干活阶段：缺料仍停在准备，不因新保持逻辑被抬进 SANDBOX_WORK。
        planner.state.stage = "PREFLIGHT_PREP"
        self.assertEqual(planner.next_stage(after_shovel), "PREFLIGHT_PREP")

        planner.state.stage = "SANDBOX_WORK"
        no_torch = dict(after_shovel, inventory={
            "axe": 1, "torch": 0, "twigs": 4, "flint": 2, "cutgrass": 4,
        })
        self.assertEqual(planner.next_stage(no_torch), "PREFLIGHT_PREP")

        planner.state.stage = "SANDBOX_WORK"
        no_axe = {
            "scene_kind": "sandbox",
            "home_level": 4,
            "hp": 140, "sanity": 140, "hunger": 160,
            "bag_free_slots": 8,
            "equipped": None,
            "inventory": {
                "axe": 0, "goldenaxe": 0, "torch": 1,
                "twigs": 0, "flint": 0, "cutgrass": 4,
            },
        }
        self.assertEqual(planner.next_stage(no_axe), "PREFLIGHT_PREP")

        planner.state.stage = "SANDBOX_WORK"
        # 低于出门前置 4/9，但还没满到只剩 1 格：继续砍，不要提前回家清包。
        picked = dict(after_shovel, bag_free_slots=3)
        self.assertEqual(planner.next_stage(picked), "SANDBOX_WORK")
        wide = CAMP.CampaignPlanner(path=False)
        wide.plan_wood_campaign(target_stacks=20, home_level=4)
        wide.state.stage = "SANDBOX_WORK"
        self.assertEqual(wide.next_stage(dict(after_shovel, bag_free_slots=7)), "SANDBOX_WORK")

        planner.state.stage = "SANDBOX_WORK"
        almost = dict(after_shovel, bag_free_slots=1)
        self.assertEqual(planner.next_stage(almost), "PREFLIGHT_PREP")

        planner.state.stage = "SANDBOX_WORK"
        tight = dict(after_shovel, bag_free_slots=0)
        self.assertEqual(planner.next_stage(tight), "PREFLIGHT_PREP")

        planner.state.stage = "SANDBOX_WORK"
        poor = {
            "scene_kind": "sandbox",
            "hp": 140, "sanity": 140, "hunger": 160,
            "bag_free_slots": 8,
            "equipped": None,
            "inventory": {
                "axe": 1, "torch": 1, "twigs": 0, "flint": 0, "cutgrass": 1,
            },
        }
        hidden = planner.allowed_skills(poor)
        self.assertNotIn("craft_axe", hidden)
        self.assertNotIn("craft_torch", hidden)
        self.assertIn("woodcut", hidden)

        can = dict(poor, inventory={
            "axe": 1, "torch": 1, "twigs": 2, "flint": 1, "cutgrass": 2,
        })
        shown = planner.allowed_skills(can)
        self.assertIn("craft_axe", shown)
        self.assertIn("craft_torch", shown)

    def test_night_hold_torch_delta_counts(self):
        import loop

        def craft_fn(name, snap=None):
            return {"ok": True}

        class Equip:
            def execute(self, prefab, snap=None, **kwargs):
                return SB.SkillResult(True, "OK", {}, 0.0, "eq", False)

        skill = SP.NightHoldSkill(
            craft_fn=craft_fn, equip_skill=Equip(), hold_s=0,
        )
        result = skill.execute({
            "equipped": None,
            "inventory": {"cutgrass": 4, "twigs": 4},
            "inventory_items": [],
        })
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta, {"torch": 1})

        planner = CAMP.CampaignPlanner(path=False)
        loop._note_campaign(planner, "night_hold", result)
        self.assertEqual(planner.state.stats["torches_crafted"], 1)

        quiet = skill.execute({
            "equipped": {"prefab": "torch", "dur": 80},
            "inventory": {"torch": 1, "cutgrass": 0, "twigs": 0},
            "inventory_items": [{"prefab": "torch", "dur": 80}],
        })
        self.assertTrue(quiet.ok, quiet)
        self.assertEqual(quiet.delta, {})
        loop._note_campaign(planner, "night_hold", quiet)
        self.assertEqual(planner.state.stats["torches_crafted"], 1)


class PerceptionLightReadTests(unittest.TestCase):
    """只读单位 / 只读背包：批砍批挖不再每次为另一侧付 1.7 秒。"""

    class _GS(object):
        def __init__(self):
            self.calls = []
            self.nearby = [
                {"prefab": "evergreen", "actions": [5], "x": 5, "z": 5, "dist": 2.8},
                {"prefab": "evergreen_stump", "actions": [11], "x": 4, "z": 4, "dist": 1.0},
                {"prefab": "hound", "cls": "UnitCreature", "actions": [6],
                 "x": 9, "z": 9, "dist": 7.0},
                {"prefab": "spider_cocoon", "cls": "UnitCampItem", "actions": [6],
                 "x": 9, "z": 6, "dist": 6.0},
            ]

        def read_states(self, allow_discover=False, units=False, inventory=False):
            self.calls.append((units, inventory))
            out = {
                "health": 130, "hunger": 150, "sanity": 140,
                "position": [3.0, 0.0, 4.0], "in_world": True, "zone_id": 42,
            }
            if units:
                out["nearby"] = [dict(u) for u in self.nearby]
                out["zone_name"] = "沙盒"
            if inventory:
                out["inventory"] = {"log": 3, "axe": 1}
                out["inventory_items"] = [{"prefab": "axe", "slot": 1, "dur": 70}]
                out["equipped"] = {"prefab": "axe", "dur": 70}
                out["equipped_items"] = [{"prefab": "torch", "dur": 90}]
                out["hotbar_items"] = [{"slot": 0, "prefab": "torch", "dur": 90}]
                out["warehouse"] = {"log": 11}
                out["bag_unlock_size"] = 20
            return out

    def test_read_nearby_scans_units_only(self):
        gs = self._GS()
        perc = PERC.Perception(gs_mod=gs, clock_fn=lambda: None)
        snap = perc.read_nearby()
        # 只发一次 units=True / inventory=False 的读，不扫背包。
        self.assertEqual(gs.calls, [(True, False)])
        self.assertEqual(snap["hp"], 130)
        self.assertEqual(snap["hunger"], 150)
        self.assertEqual(snap["sanity"], 140)
        self.assertEqual(snap["position"], [3.0, 0.0, 4.0])
        self.assertIs(snap["in_world"], True)
        self.assertEqual(snap["scene_kind"], "sandbox")
        self.assertEqual(snap["zone_id"], 42)
        self.assertEqual([u["prefab"] for u in snap["choppable_trees"]], ["evergreen"])
        self.assertEqual([u["prefab"] for u in snap["diggable_stumps"]], ["evergreen_stump"])
        self.assertEqual([u["prefab"] for u in snap["hostiles"]], ["hound"])
        self.assertEqual([u["prefab"] for u in snap["hostile_nests"]], ["spider_cocoon"])
        self.assertEqual(len(snap["nearby"]), 4)
        # 轻量视野读不编造背包字段。
        self.assertNotIn("inventory", snap)
        self.assertNotIn("equipped", snap)

    def test_read_inventory_scans_bag_only(self):
        gs = self._GS()
        perc = PERC.Perception(gs_mod=gs, clock_fn=lambda: None)
        snap = perc.read_inventory()
        self.assertEqual(gs.calls, [(False, True)])
        self.assertEqual(snap["inventory"], {"log": 3, "axe": 1})
        self.assertEqual(snap["equipped"], {"prefab": "axe", "dur": 70})
        self.assertEqual(snap["equipped_items"], [{"prefab": "torch", "dur": 90}])
        self.assertEqual(snap["hotbar_items"], [{"slot": 0, "prefab": "torch", "dur": 90}])
        self.assertEqual(snap["warehouse"], {"log": 11})
        self.assertEqual(snap["bag_unlock_size"], 20)
        self.assertEqual(snap["bag_free_slots"], 19)
        self.assertEqual(snap["hp"], 130)
        self.assertEqual(snap["position"], [3.0, 0.0, 4.0])
        # 轻量背包读不编造视野字段。
        self.assertNotIn("nearby", snap)
        self.assertNotIn("choppable_trees", snap)

    def test_light_reads_refresh_cached_full_in_place(self):
        gs = self._GS()
        perc = PERC.Perception(gs_mod=gs, clock_fn=lambda: None)
        perc.read_full(force=True)
        self.assertIsInstance(perc._full, dict)
        gs.calls[:] = []
        near = perc.read_nearby()
        self.assertEqual(gs.calls, [(True, False)])
        self.assertEqual(perc._full["choppable_trees"], near["choppable_trees"])
        self.assertEqual(perc._full["diggable_stumps"], near["diggable_stumps"])
        gs.calls[:] = []
        inv = perc.read_inventory()
        self.assertEqual(gs.calls, [(False, True)])
        self.assertEqual(perc._full["inventory"], inv["inventory"])
        self.assertEqual(perc._full["equipped"], inv["equipped"])
        self.assertEqual(perc._full["bag_free_slots"], inv["bag_free_slots"])
        # 合并没有把视野字段清掉，也没把背包字段编进 read_nearby。
        self.assertIsInstance(perc._full["nearby"], list)

    def test_light_reads_survive_dead_memory(self):
        class _Dead(object):
            def read_states(self, allow_discover=False, units=False, inventory=False):
                return None

        perc = PERC.Perception(gs_mod=_Dead(), clock_fn=lambda: None)
        self.assertEqual(perc.read_nearby()["scene_kind"], "unknown")
        self.assertIsNone(perc.read_nearby()["choppable_trees"])
        self.assertIsNone(perc.read_inventory()["inventory"])
        self.assertIsNone(perc.read_inventory()["equipped"])


class BatchHarvestSkillTests(unittest.TestCase):
    """批砍 + 批挖：5 刀先读背包、树倒复用快照、一次换铲挖多桩。"""

    def _stump_snap(self):
        return {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "inventory": {"axe": 1, "goldenshovel": 1, "log": 3},
            "equipped": {"prefab": "axe", "dur": 50},
            "nearby": [
                {"prefab": "evergreen_stump", "actions": [11], "unit_id": 21,
                 "x": 4.0, "z": 0.0, "dist": 4.0},
                {"prefab": "stump", "actions": [11], "unit_id": 22,
                 "x": 0.0, "z": 6.0, "dist": 6.0},
                # 蜘蛛巢 10 格禁区里的旧树桩：绝不走过去挖。
                {"prefab": "evergreen_stump", "actions": [11], "unit_id": 23,
                 "x": -22.0, "z": 0.0, "dist": 22.0},
                {"prefab": "stump", "actions": [11], "unit_id": 24,
                 "x": 6.0, "z": 0.0, "dist": 6.0},
                {"prefab": "stump", "actions": [11], "unit_id": 25,
                 "x": 12.0, "z": 0.0, "dist": 12.0},
                {"prefab": "spider_cocoon", "cls": "UnitCampItem", "actions": [6],
                 "x": -20.0, "z": 0.0, "dist": 20.0},
            ],
            "diggable_stumps": [
                {"prefab": "evergreen_stump", "actions": [11], "unit_id": 21,
                 "x": 4.0, "z": 0.0, "dist": 4.0},
                {"prefab": "stump", "actions": [11], "unit_id": 22,
                 "x": 0.0, "z": 6.0, "dist": 6.0},
                {"prefab": "evergreen_stump", "actions": [11], "unit_id": 23,
                 "x": -22.0, "z": 0.0, "dist": 22.0},
                {"prefab": "stump", "actions": [11], "unit_id": 24,
                 "x": 6.0, "z": 0.0, "dist": 6.0},
                {"prefab": "stump", "actions": [11], "unit_id": 25,
                 "x": 12.0, "z": 0.0, "dist": 12.0},
            ],
        }

    def _dig_rig(self, snap, read_inv=None):
        taps = []
        walks = []
        equips = []

        def tap(x, y=None):
            taps.append((x, y))

        class Move(object):
            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                walks.append((list(target), arrive_dist))
                return {"ok": True, "arrived": True, "dist": 0.4}

        class Equip(object):
            def execute(self, prefab, snap=None, **kwargs):
                equips.append(prefab)
                return SB.SkillResult(True, "OK", {"equipped": prefab, "dur": 100}, 0.0, "ok", False)

        walls = SP.BlockedSectorMemory()
        walls.record((0.0, 0.0), (12.0, 0.0), 1000.0)
        skill = SP.WoodcutSkill(
            tap_fn=tap, move_skill=Move(), equip_skill=Equip(), swing_sleep=0,
            now_fn=lambda: 1000.0, walls=walls,
            read_inv_fn=read_inv or (lambda: {"inventory": {"log": 5, "goldenshovel": 1}}),
            btn_fn=lambda name: (1980, 845),
        )
        skill.blacklist[24] = 1000.0 + 60.0
        return skill, taps, walks, equips

    def test_dig_nearby_stumps_swaps_shovel_once_and_avoids_danger(self):
        snap = self._stump_snap()
        skill, taps, walks, equips = self._dig_rig(snap)
        result = skill.dig_nearby_stumps(snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        # 只换一次铲，优先金铲。
        self.assertEqual(equips, ["goldenshovel"])
        # 只走两个安全树桩：禁区里（23）、黑名单（24）、空气墙后（25）都跳过。
        self.assertEqual([w[0] for w in walks], [[4.0, 0.0, 0.0], [0.0, 0.0, 6.0]])
        self.assertTrue(all(w[1] == 1.2 for w in walks))
        self.assertEqual(result.delta["stumps_dug"], 2)
        self.assertIsNone(result.delta["reflex"])
        # 每个桩点两下：挖根 + 顺手捡刚弹出的原木。
        self.assertEqual(taps, [(1980, 845)] * 4)
        # 挖前 3 根、挖后 5 根。
        self.assertEqual(result.delta["log"], 2)

    def test_dig_nearby_stumps_stops_on_reflex_or_stop_check(self):
        snap = self._stump_snap()
        skill, taps, walks, equips = self._dig_rig(snap)
        seen = {"n": 0}

        def reflex():
            seen["n"] += 1
            if seen["n"] >= 2:
                return {"rule_id": "R0", "action": "escape_home", "reason": "猎犬"}
            return None

        result = skill.dig_nearby_stumps(snap, reflex_check_fn=reflex)
        self.assertEqual(result.delta["stumps_dug"], 1)
        self.assertEqual(result.delta["reflex"]["action"], "escape_home")
        self.assertEqual(len(walks), 1)
        self.assertEqual(taps, [(1980, 845)] * 2)

        snap2 = self._stump_snap()
        skill2, taps2, walks2, equips2 = self._dig_rig(snap2)
        result2 = skill2.dig_nearby_stumps(snap2, stop_check_fn=lambda: "BAG_FULL")
        self.assertEqual(result2.delta["stumps_dug"], 0)
        self.assertEqual(walks2, [])
        self.assertEqual(taps2, [])

    def test_dig_nearby_stumps_without_candidate_or_shovel_does_not_swap(self):
        empty = {
            "position": [0.0, 0.0, 0.0],
            "inventory": {"shovel": 1, "log": 0},
            "nearby": [],
            "diggable_stumps": [],
        }
        skill, taps, walks, equips = self._dig_rig(empty)
        result = skill.dig_nearby_stumps(empty)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.reason, "附近无安全树桩")
        self.assertEqual(result.delta, {"stumps_dug": 0, "log": 0})
        self.assertEqual(equips, [])
        self.assertEqual(taps, [])
        self.assertEqual(walks, [])

        bare = dict(empty, inventory={"axe": 1, "log": 0}, diggable_stumps=[
            {"prefab": "stump", "actions": [11], "x": 4.0, "z": 0.0, "dist": 4.0},
        ])
        skill2, taps2, walks2, equips2 = self._dig_rig(bare)
        result2 = skill2.dig_nearby_stumps(bare)
        self.assertTrue(result2.ok, result2)
        self.assertEqual(result2.reason, "附近无安全树桩")
        self.assertEqual(result2.delta, {"stumps_dug": 0, "log": 0})
        self.assertEqual(equips2, [])
        self.assertEqual(taps2, [])

        # 换铲失败就当没这回事，不挖、不捡。
        snap = self._stump_snap()
        skill3, taps3, walks3, _e3 = self._dig_rig(snap)

        class BadEquip(object):
            def execute(self, prefab, snap=None, **kwargs):
                return SB.SkillResult(False, "NO_TOOL", {}, 0.0, "换不上", True)

        skill3.equip_skill = BadEquip()
        result3 = skill3.dig_nearby_stumps(snap)
        self.assertFalse(result3.ok)
        self.assertEqual(result3.code, "NO_TOOL")
        self.assertEqual(result3.delta["stumps_dug"], 0)
        self.assertEqual(taps3, [])

    def _wood_rig(self, inv, nearby_after, read_inv=None, read_nearby=None):
        state = {"phase": "chop", "axe_dur": 100, "swings": 0, "log": 0}
        taps, equips, walks = [], [], []

        def tap(x, y=None):
            taps.append((x, y))
            if (x, y) == (1904, 660):
                state["swings"] += 1
                state["axe_dur"] -= 1
                if state["swings"] >= 5:
                    state["phase"] = "down"
            elif (x, y) == (1980, 845):
                state["log"] += 1

        def read_fast():
            return {
                "axe_dur": state["axe_dur"],
                "tree_present": state["phase"] != "down",
                "equipped": "axe",
                "log": state["log"],
            }

        def read_full():
            rows = nearby_after if state["phase"] == "down" else []
            return {
                "inventory": dict(inv, log=state["log"]),
                "nearby": rows,
                "equipped": "axe",
                "position": [5.0, 0.0, 6.0],
            }

        class Move(object):
            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                walks.append((list(target), arrive_dist))
                return {"ok": True, "arrived": True, "dist": 0.4}

        class Equip(object):
            def execute(self, prefab, snap=None, **kwargs):
                equips.append(prefab)
                return SB.SkillResult(True, "OK", {"equipped": prefab, "dur": 100}, 0.0, "ok", False)

        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=read_fast, read_full_fn=read_full,
            read_inv_fn=read_inv, read_nearby_fn=read_nearby,
            move_skill=Move(), equip_skill=Equip(), swing_sleep=0,
            btn_fn=lambda name: (1904, 660) if name == "chop" else (1980, 845),
        )
        snap = {
            "equipped": {"prefab": "axe", "dur": 100},
            "axe_dur": 100,
            "position": [5.0, 0.0, 6.0],
            "inventory": dict(inv),
            "choppable_trees": [
                {"unit_id": 4, "prefab": "evergreen", "actions": [5],
                 "dist": 1.0, "x": 5, "z": 6},
            ],
        }
        return skill, snap, state, taps, equips, walks

    def test_dig_stump_false_keeps_axe_handy_and_skips_single_stump(self):
        rows = [
            {"prefab": "evergreen_stump", "actions": [11], "x": 5.1, "z": 6.0},
            {"prefab": "log", "x": 5.2, "z": 6.1},
        ]
        inv = {"axe": 1, "shovel": 1, "log": 0}

        skill, snap, state, taps, equips, walks = self._wood_rig(inv, rows)
        batched = skill.execute(dict(snap), dig_stump=False)
        self.assertTrue(batched.ok, batched)
        self.assertEqual(batched.delta["log"], 1)
        self.assertEqual(batched.delta["swings"], 5)
        # 斧头不离手：一次铲子都没换，树桩留给一次换铲的批挖。
        self.assertNotIn("stumps_dug", batched.delta)
        self.assertEqual(equips, [])
        self.assertEqual([t for t in taps if t == (1980, 845)], [(1980, 845)])
        self.assertEqual(state["log"], 1)

        # 默认 dig_stump=True 行为不变：砍倒后切铲挖根，再捡木。
        single, single_snap, single_state, single_taps, single_equips, single_walks =             self._wood_rig(inv, rows)
        dug = single.execute(dict(single_snap))
        self.assertTrue(dug.ok, dug)
        self.assertEqual(dug.delta.get("stumps_dug"), 1)
        self.assertEqual(single_equips, ["shovel"])
        # 挖根那一下也把树桩里的原木带出来了，捡木再 +1。
        self.assertEqual(dug.delta["log"], 2)
        self.assertEqual(len([t for t in single_taps if t == (1980, 845)]), 2)
        self.assertTrue(any(
            abs(w[0][0] - 5.1) < 0.01 and w[1] == 1.2 for w in single_walks
        ))

    def test_woodcut_prefers_inventory_read_and_reuses_nearby_snapshot(self):
        state = {"swings": 0, "log": 0}
        counts = {"full": 0, "nearby": 0, "inv": 0}

        def tap(x, y=None):
            if (x, y) == (1904, 660):
                state["swings"] += 1
            elif (x, y) == (1980, 845):
                state["log"] += 1

        def read_fast():
            # 真机快门快照：没有 equipped / axe_dur / nearby。
            return {"scene_kind": "sandbox", "hp": 140,
                    "position": [1.0, 0.0, 1.0], "equipped": None}

        def read_full():
            counts["full"] += 1
            raise AssertionError("批砍路径不该再调全量读")

        def read_inv():
            counts["inv"] += 1
            # 树倒之后斧头耐久不再下降，和 dur_now 相等。
            return {"inventory": {"axe": 1, "log": state["log"]},
                    "equipped": {"prefab": "axe", "dur": 100 - min(state["swings"], 5)}}

        def read_nearby():
            counts["nearby"] += 1
            fallen = state["swings"] >= 5
            return {
                "scene_kind": "sandbox", "position": [1.0, 0.0, 1.0],
                "nearby": ([{"prefab": "log", "x": 1.5, "z": 1.5, "dist": 0.6}]
                           if fallen else []),
                "choppable_trees": [] if fallen else [
                    {"unit_id": 5, "prefab": "evergreen", "actions": [5],
                     "dist": 1.2, "x": 1.5, "z": 1.5},
                ],
            }

        class Move(object):
            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                return {"ok": True, "arrived": True, "dist": 0.4}

        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=read_fast, read_full_fn=read_full,
            read_inv_fn=read_inv, read_nearby_fn=read_nearby,
            move_skill=Move(), swing_sleep=0,
            btn_fn=lambda name: (1904, 660) if name == "chop" else (1980, 845),
        )
        snap = {
            "scene_kind": "sandbox", "position": [1.0, 0.0, 1.0],
            "equipped": {"prefab": "axe", "dur": 100},
            "inventory": {"axe": 1, "log": 0},
            "choppable_trees": [
                {"unit_id": 5, "prefab": "evergreen", "actions": [5],
                 "dist": 1.2, "x": 1.5, "z": 1.5},
            ],
        }
        result = skill.execute(dict(snap), dig_stump=False)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.delta["swings"], 10)
        self.assertEqual(result.delta["log"], 1)
        # 一次全量读都没有：第 2 批先读背包发现耐久掉了 → 接着砍；
        # 第 3 批耐久不再掉 → 读一次视野确认树倒，这份快照直接拿去捡原木。
        self.assertEqual(counts["full"], 0)
        self.assertEqual(counts["nearby"], 1)
        self.assertGreaterEqual(counts["inv"], 2)
        self.assertEqual(state["log"], 1)

    def test_equip_verifies_via_light_inventory_read(self):
        taps = []
        full_calls = []
        skill = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=lambda: {"equipped": None},
            read_inv_fn=lambda: {"equipped": {"prefab": "axe", "dur": 66}},
            read_full_fn=lambda: full_calls.append("full") or {},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "torch", "dur": 100},
            "inventory": {"axe": 1},
            "inventory_items": [{"prefab": "axe", "slot": 8, "num": 1}],
        }
        result = skill.execute("axe", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta["via"], "bag")
        # 新装备对象和耐久一起带回，调用方不用再扫一次全量。
        self.assertEqual(result.delta["equipped_obj"], {"prefab": "axe", "dur": 66})
        self.assertEqual(result.delta["dur"], 66.0)
        self.assertEqual(full_calls, [])

        # 轻量背包读给不出 equipped 时才回退全量读。
        fallback_calls = []
        skill2 = SP.EquipSkill(
            tap_fn=lambda x, y=None: None,
            read_fast_fn=lambda: {"equipped": None},
            read_inv_fn=lambda: {"equipped": None},
            read_full_fn=lambda: fallback_calls.append("full") or {
                "equipped": {"prefab": "axe", "dur": 88},
            },
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            settle_s=0,
        )
        result2 = skill2.execute("axe", snap=dict(snap))
        self.assertTrue(result2.ok, result2)
        self.assertEqual(result2.delta["dur"], 88.0)
        self.assertEqual(fallback_calls, ["full"])

    def test_already_equipped_delta_carries_durability(self):
        skill = SP.EquipSkill(settle_s=0)
        snap = {"equipped": {"prefab": "axe", "dur": 73}, "inventory": {"axe": 1}}
        result = skill.execute("axe", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta["via"], "hand")
        self.assertEqual(result.delta["equipped_obj"], {"prefab": "axe", "dur": 73})
        self.assertEqual(result.delta["dur"], 73.0)

    def test_map_explorer_clears_empty_forest_anchors(self):
        ex = SP.MapExplorer()
        ex.forests = [(4.0, 0.0), (0.0, 20.0), (40.0, 0.0)]
        # 26 格内全清（旧值 14 会漏掉 20 格那条）。
        removed = ex.clear_forests_near([0.0, 0.0, 0.0], radius=26.0)
        self.assertEqual(removed, 2)
        self.assertEqual(ex.forests, [(40.0, 0.0)])
        # 读不到坐标不动手。
        self.assertEqual(ex.clear_forests_near(None), 0)
        self.assertEqual(ex.forests, [(40.0, 0.0)])
        self.assertEqual(ex.clear_forests_near({"x": 40.0, "z": 0.0}, radius=26.0), 1)
        self.assertEqual(ex.forests, [])


class Phase5CoordsTests(unittest.TestCase):
    """2026-12-10 实机标定的 Phase 5 坐标。craft_slot_6 永远保持 verified=false。"""

    @staticmethod
    def _table():
        with open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def test_place_and_science_keys_verified(self):
        table = self._table()
        expect = {
            "btn_place_confirm": (1280, 900),
            "btn_place_cancel": (1137, 901),
            "popup_daily_close": (1875, 132),
            "popup_announcement_close": (1970, 142),
            "craft_cat_science": (2070, 396),
            "craft_slot_researchlab": (1660, 108),
            "craft_slot_pickaxe": (1660, 215),
        }
        for key, (x, y) in expect.items():
            ent = table.get(key)
            self.assertIsInstance(ent, dict, key)
            self.assertIs(ent.get("verified"), True, key)
            self.assertEqual(
                (int(round(float(ent["xf"]) * 2400)),
                 int(round(float(ent["yf"]) * 1080))),
                (x, y), key,
            )

    def test_craft_slot_6_stays_forbidden(self):
        import actions as A
        table = self._table()
        self.assertIs(table["craft_slot_6"]["verified"], False)
        self.assertIn("craft_slot_6", A.FORBIDDEN_COORDS)

    def test_recipes_and_registry_wiring(self):
        import skill_pack as SP
        self.assertEqual(SP.CRAFT_RECIPES["pickaxe"], {"twigs": 2, "flint": 2})
        self.assertEqual(
            SP.CRAFT_RECIPES["researchlab"],
            {"goldnugget": 1, "log": 4, "rocks": 4},
        )
        self.assertEqual(
            SP._craft_path("pickaxe", "home"),
            ("craft_tab_fire", "craft_cat_tools", "craft_slot_pickaxe"),
        )
        self.assertEqual(
            SP._craft_path("researchlab", "home"),
            ("craft_tab_science", "craft_cat_science", "craft_slot_researchlab"),
        )
        self.assertEqual(
            SP._craft_path("pickaxe", "sandbox"),
            ("craft_tab_fire_sandbox", "craft_cat_tools", "craft_slot_pickaxe"),
        )
        self.assertIsNone(SP._craft_path("researchlab", "sandbox"))
        reg = SP.build_registry()
        self.assertIsNotNone(reg.get("mine_rock"))
        self.assertIsNotNone(reg.get("place_building"))
        self.assertIsNotNone(reg.get("craft_pickaxe"))


if __name__ == "__main__":
    unittest.main()
