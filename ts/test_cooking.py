#!/usr/bin/env python3
"""多锅并发烹饪离线单测。不点屏幕、不调 adb。"""
import io
import json
import math
import unittest
from contextlib import redirect_stdout

import cooking
import cook_run


IDLE = list(cooking.IDLE_ACTIONS)
COOKING = list(cooking.COOKING_ACTIONS)
DONE = list(cooking.DONE_ACTIONS)


def _raw(pid, x, z, actions, prefab="cook_pot"):
    return {
        "id": pid,
        "prefab": prefab,
        "x": x,
        "z": z,
        "actions": list(actions),
    }


class CookWorld(object):
    """内存锅。sleep 推时钟，到点才把 cooking 收成 done。"""

    def __init__(self):
        self.t = 0.0
        self.pos = (0.0, 0.0)
        self.pots = []
        self.taps = []
        self.events = []
        self.cook_presses = []
        self.inventory = {}
        self.warehouse = {}
        self.icebox = {}
        self.open_id = None
        self.reject_ids = set()
        self.cook_time = 28.0
        self.gap = 4.0
        self.peak_cooking = 0
        self.peak_before_harvest = 0
        self.harvested_n = 0
        self.lag_harvest = 0
        self.pending_harvest = None
        self.reads_since_harvest_tap = 0
        self.ignore_harvest = False

    def add_pot(self, pid, x, z, state="idle"):
        actions = {"idle": IDLE, "cooking": COOKING, "done": DONE}[state]
        self.pots.append({
            "id": pid,
            "x": float(x),
            "z": float(z),
            "state": state,
            "actions": list(actions),
            "starts": 0,
            "done_at": None,
        })

    def clock(self):
        return self.t

    def sleep(self, seconds):
        self.t += float(seconds)
        self.mature()

    def mature(self):
        for pot in self.pots:
            if pot["state"] != "cooking" or pot["done_at"] is None:
                continue
            if self.t + 1e-9 >= pot["done_at"]:
                pot["state"] = "done"
                pot["actions"] = list(DONE)
        self._peak()

    def _peak(self):
        n = sum(1 for pot in self.pots if pot["state"] == "cooking")
        if n > self.peak_cooking:
            self.peak_cooking = n
        if self.harvested_n == 0 and n > self.peak_before_harvest:
            self.peak_before_harvest = n

    def read(self, units=True, inventory=False):
        if self.pending_harvest is not None:
            self.reads_since_harvest_tap += 1
            if self.reads_since_harvest_tap >= self.lag_harvest:
                self._set_idle(self.pending_harvest)
                self.pending_harvest = None
        self.mature()
        return {
            "position": [self.pos[0], 0.0, self.pos[1]],
            "nearby": [self._unit(pot) for pot in self.pots],
            "inventory": dict(self.inventory),
            "warehouse": dict(self.warehouse),
            "icebox": dict(self.icebox),
        }

    def _unit(self, pot):
        return {
            "id": pot["id"],
            "prefab": "cook_pot",
            "x": pot["x"],
            "z": pot["z"],
            "actions": list(pot["actions"]),
        }

    def nearest(self):
        return min(
            self.pots,
            key=lambda pot: (
                math.hypot(self.pos[0] - pot["x"], self.pos[1] - pot["z"]),
                str(pot["id"]),
            ),
        )

    def move(self):
        world = self

        class _Move(object):
            def walk_to(self, pos_fn, target, arrive_dist=0.5, **kwargs):
                x = float(target[0])
                z = float(target[2] if len(target) > 2 else target[1])
                world.pos = (x, z)
                return {"ok": True, "arrived": True}

        return _Move()

    def tap(self, x, y):
        xy = (int(x), int(y))
        self.taps.append(xy)
        ui = cook_run.FALLBACK_UI
        if xy == ui["interact"]:
            self._interact()
        elif xy == ui["cook_btn"]:
            self.cook_presses.append(self.open_id)
            pot = self._by_id(self.open_id)
            if pot and pot["state"] == "idle" and pot["id"] not in self.reject_ids:
                self._start(pot)
            self.open_id = None
        elif xy == ui["panel_close"]:
            self.open_id = None

    def _interact(self):
        if not self.pots:
            return
        pot = self.nearest()
        if pot["state"] == "done":
            if self.ignore_harvest:
                return
            if self.lag_harvest > 1:
                self.pending_harvest = pot["id"]
                self.reads_since_harvest_tap = 0
                return
            self._set_idle(pot["id"])
        elif pot["state"] == "idle":
            self.open_id = pot["id"]

    def _by_id(self, pid):
        for pot in self.pots:
            if pot["id"] == pid:
                return pot
        return None

    def _set_idle(self, pid):
        pot = self._by_id(pid)
        if pot is None:
            return
        pot["state"] = "idle"
        pot["actions"] = list(IDLE)
        pot["done_at"] = None
        self.harvested_n += 1
        self.events.append(("harvest", pid, self.t))

    def _start(self, pot):
        pot["starts"] += 1
        pot["state"] = "cooking"
        pot["actions"] = list(COOKING)
        # 第一轮按锅号错开完成，避免一次 wait 把六口一起煮熟。
        if pot["starts"] == 1:
            pot["done_at"] = self.cook_time + float(pot["id"]) * self.gap
        else:
            pot["done_at"] = self.t + self.cook_time
        self.events.append(("start", pot["id"], self.t))
        self._peak()


def _stopped_move(world, pot_x, pot_z, pot_dist, stand_gap):
    """走位停在距站位点 stand_gap、距锅心 pot_dist 处，并回报没贴上站位点。"""

    class _Move(object):
        def __init__(self):
            self.arrive = None
            self.stops = []

        def walk_to(self, pos_fn, target, arrive_dist=0.55, max_steps=12):
            self.arrive = arrive_dist
            sx = float(target[0])
            sz = float(target[2] if len(target) > 2 else target[1])
            dx = sx - pot_x
            dz = sz - pot_z
            base = math.hypot(dx, dz)
            if base < 1e-6:
                px, pz = pot_x + pot_dist, pot_z
            else:
                along = (
                    pot_dist * pot_dist - stand_gap * stand_gap + base * base
                ) / (2.0 * base)
                lateral = math.sqrt(max(
                    0.0, pot_dist * pot_dist - along * along,
                ))
                ux, uz = dx / base, dz / base
                px = pot_x + ux * along - uz * lateral
                pz = pot_z + uz * along + ux * lateral
            world.pos = (px, pz)
            gap = math.hypot(px - sx, pz - sz)
            got = math.hypot(px - pot_x, pz - pot_z)
            self.stops.append({
                "stand": gap, "pot": got, "arrive": arrive_dist,
            })
            return {"ok": False, "arrived": False, "dist": gap}

    return _Move()


def _runner(world, **opts):
    opts.setdefault("log_fn", lambda _text: None)
    opts.setdefault("read_fn", world.read)
    opts.setdefault("tap_fn", world.tap)
    opts.setdefault("move_skill", world.move())
    opts.setdefault("sleep_fn", world.sleep)
    opts.setdefault("clock_fn", world.clock)
    opts.setdefault("settle_s", 0.0)
    opts.setdefault("poll_s", 0.0)
    opts.setdefault("history_xy", cook_run.FALLBACK_UI["history_slot0"])
    opts.setdefault("max_seconds", 180)
    return cook_run.CookRunner(**opts)


def _ring_pots(center=(0.0, 0.0), count=6):
    ring = cooking.plan_pot_ring(center, count=count, radius=2.2, snap=0.5)
    pots = []
    for slot in ring["slots"]:
        pots.append(_raw(slot["index"], slot["x"], slot["z"], IDLE))
    return ring, pots


class ClassifyPotTests(unittest.TestCase):
    def test_action_codes_and_real_signatures(self):
        self.assertEqual(cooking.ACTION_HARVEST, 31)
        self.assertEqual(cooking.ACTION_OPEN, 40)
        self.assertEqual(cooking.ACTION_COOK_INFO, 123)
        self.assertEqual(IDLE, [39, 40, 54, 123, 261])
        self.assertEqual(COOKING, [54, 123, 39])
        self.assertEqual(DONE, [54, 31, 39])
        self.assertEqual(cooking.classify_pot(_raw(1, 0, 0, IDLE)), cooking.POT_IDLE)
        self.assertEqual(cooking.classify_pot(_raw(1, 0, 0, COOKING)), cooking.POT_COOKING)
        self.assertEqual(cooking.classify_pot(_raw(1, 0, 0, DONE)), cooking.POT_DONE)

    def test_prefab_aliases_and_case(self):
        self.assertEqual(
            cooking.classify_pot(_raw(1, 0, 0, IDLE, prefab="cookpot")),
            cooking.POT_IDLE,
        )
        self.assertEqual(
            cooking.classify_pot(_raw(1, 0, 0, DONE, prefab="portablecookpot")),
            cooking.POT_DONE,
        )
        self.assertEqual(
            cooking.classify_pot(_raw(1, 0, 0, COOKING, prefab=" Cook_Pot ")),
            cooking.POT_COOKING,
        )
        self.assertTrue(cooking.is_pot_prefab("COOKPOT"))
        self.assertFalse(cooking.is_pot_prefab("cookpot_clay"))

    def test_done_wins_when_harvest_and_open_both_present(self):
        unit = _raw(1, 0, 0, [40, 31, 54])
        self.assertEqual(cooking.classify_pot(unit), cooking.POT_DONE)

    def test_boundaries_and_non_pots(self):
        self.assertEqual(cooking.classify_pot(_raw(1, 0, 0, [40])), cooking.POT_IDLE)
        self.assertEqual(cooking.classify_pot(_raw(1, 0, 0, [31])), cooking.POT_DONE)
        self.assertEqual(cooking.classify_pot(_raw(1, 0, 0, [54, 123])), cooking.POT_COOKING)
        self.assertEqual(cooking.classify_pot(_raw(1, 0, 0, [])), cooking.POT_UNKNOWN)
        self.assertEqual(cooking.classify_pot({"prefab": "cook_pot", "x": 0, "z": 0}), cooking.POT_UNKNOWN)
        self.assertEqual(
            cooking.classify_pot({"prefab": "cook_pot", "actions": "31"}),
            cooking.POT_UNKNOWN,
        )
        chest = _raw(9, 0, 0, DONE, prefab="treasurechest")
        self.assertEqual(cooking.classify_pot(chest), cooking.POT_UNKNOWN)
        self.assertEqual(cooking.classify_pot(None), cooking.POT_UNKNOWN)
        self.assertEqual(
            cooking.classify_pot(_raw(1, 0, 0, ["54", "31", "39"])),
            cooking.POT_DONE,
        )

    def test_find_pots_sorts_and_drops_unknown(self):
        units = [
            _raw(3, 2.0, 1.0, IDLE),
            {"prefab": "icebox", "id": 8, "x": 0, "z": 0, "actions": [31]},
            _raw(1, 0.0, 0.0, DONE),
            {"prefab": "cook_pot", "id": 4, "x": 1.0, "z": 1.0},
            _raw(2, 0.0, 2.0, COOKING),
            "nope",
        ]
        found = cooking.find_pots(units)
        self.assertEqual([pot["id"] for pot in found], [1, 2, 3])
        self.assertEqual([pot["state"] for pot in found], ["done", "cooking", "idle"])
        found[0]["actions"].append(999)
        self.assertNotIn(999, units[2]["actions"])


class PlanRingTests(unittest.TestCase):
    def test_hex_slots_snap_to_half_grid(self):
        ring = cooking.plan_pot_ring((0, 0), count=6, radius=2.2, snap=0.5)
        self.assertEqual(len(ring["slots"]), 6)
        self.assertEqual(ring["center"], {"x": 0.0, "z": 0.0})
        self.assertAlmostEqual(ring["radius"], 2.2)
        got = {(slot["x"], slot["z"]) for slot in ring["slots"]}
        self.assertEqual(got, {
            (2.0, 0.0), (1.0, 2.0), (-1.0, 2.0),
            (-2.0, 0.0), (-1.0, -2.0), (1.0, -2.0),
        })
        first = ring["slots"][0]
        self.assertAlmostEqual(first["x"], 2.0)
        self.assertAlmostEqual(first["z"], 0.0)
        for slot in ring["slots"]:
            self.assertAlmostEqual(slot["x"] * 2, round(slot["x"] * 2), places=3)
            self.assertAlmostEqual(slot["z"] * 2, round(slot["z"] * 2), places=3)

    def test_matches_existing_and_leaves_far_pot(self):
        existing = [
            _raw(7, 2.1, 0.1, IDLE),
            _raw(8, 100.0, 100.0, IDLE),
        ]
        ring = cooking.plan_pot_ring((0, 0), existing_pots=existing)
        self.assertEqual(len(ring["existing"]), 1)
        self.assertEqual(ring["existing"][0]["id"], 7)
        self.assertEqual(ring["existing"][0]["slot"], 0)
        self.assertEqual(len(ring["missing"]), 5)
        self.assertEqual(len(ring["slots"]), 6)
        self.assertEqual(ring["slots"][0]["pot_id"], 7)
        self.assertIsNone(ring["slots"][1]["pot_id"])

    def test_one_pot_cannot_fill_two_slots(self):
        existing = [
            _raw(1, 2.0, 0.1, IDLE),
            _raw(2, 2.2, 0.0, COOKING),
        ]
        ring = cooking.plan_pot_ring((0, 0), existing_pots=existing)
        self.assertEqual(len(ring["existing"]), 1)
        self.assertEqual(ring["existing"][0]["id"], 1)
        self.assertEqual(len(ring["missing"]), 5)
        ids = [slot["pot_id"] for slot in ring["slots"]]
        self.assertEqual(ids.count(1), 1)
        self.assertNotIn(2, ids)

    def test_start_angle_moves_first_slot(self):
        ring = cooking.plan_pot_ring(
            {"x": 0, "z": 0}, count=6, radius=2.2, start_angle_deg=90,
        )
        slot = ring["slots"][0]
        self.assertAlmostEqual(slot["x"], 0.0, places=3)
        self.assertAlmostEqual(slot["z"], 2.0, places=3)


class StandPointTests(unittest.TestCase):
    def test_ring_stand_keeps_target_nearest(self):
        ring, pots = _ring_pots((5.0, -3.0))
        center = (ring["center"]["x"], ring["center"]["z"])
        for pot in pots:
            stand = cooking.pot_stand_point(
                pot, pots, center=center, stand_offset=0.85,
            )
            self.assertTrue(stand["ok"], stand)
            d_self = math.hypot(stand["x"] - pot["x"], stand["z"] - pot["z"])
            self.assertLess(d_self, 1.4)
            for other in pots:
                if other["id"] == pot["id"]:
                    continue
                d_other = math.hypot(stand["x"] - other["x"], stand["z"] - other["z"])
                self.assertLess(d_self, d_other)

    def test_icebox_on_outward_ray_is_avoided(self):
        ring, pots = _ring_pots((0.0, 0.0))
        pot = pots[0]
        cx = ring["center"]["x"]
        cz = ring["center"]["z"]
        dx = pot["x"] - cx
        dz = pot["z"] - cz
        norm = math.hypot(dx, dz)
        ice = {
            "id": "ice",
            "prefab": "icebox",
            "x": pot["x"] + dx / norm * 0.7,
            "z": pot["z"] + dz / norm * 0.7,
        }
        stand = cooking.pot_stand_point(
            pot, pots, center=(cx, cz), stand_offset=0.85, obstacles=[ice],
        )
        self.assertTrue(stand["ok"], stand)
        d_self = math.hypot(stand["x"] - pot["x"], stand["z"] - pot["z"])
        d_ice = math.hypot(stand["x"] - ice["x"], stand["z"] - ice["z"])
        self.assertLess(d_self, d_ice)
        self.assertGreater(d_ice, 0.35)
        for other in pots:
            if other["id"] == pot["id"]:
                continue
            d_other = math.hypot(stand["x"] - other["x"], stand["z"] - other["z"])
            self.assertLess(d_self, d_other)

    def test_ice_box_and_hearthere_box_are_avoided(self):
        self.assertEqual(
            cook_run.OBSTACLE_HINTS,
            (
                "chest", "icebox", "ice_box", "saltbox", "fridge",
                "hearthere", "conuportum", "home_stock",
            ),
        )
        ring, pots = _ring_pots((0.0, 0.0))
        pot = pots[0]
        cx = ring["center"]["x"]
        cz = ring["center"]["z"]
        dx = pot["x"] - cx
        dz = pot["z"] - cz
        norm = math.hypot(dx, dz) or 1.0
        ux, uz = dx / norm, dz / norm
        px, pz = -uz, ux
        ice = {
            "id": "ice",
            "prefab": "ice_box",
            "x": pot["x"] + ux * 0.50,
            "z": pot["z"] + uz * 0.50,
        }
        phone = {
            "id": "phone",
            "prefab": "hearthere_box",
            "x": pot["x"] + ux * 0.62 + px * 0.18,
            "z": pot["z"] + uz * 0.62 + pz * 0.18,
        }
        units = list(pots) + [
            ice,
            phone,
            {"id": "door", "prefab": "conuportum_lv5", "x": 30.0, "z": 30.0},
            {"id": "stock", "prefab": "home_stock5", "x": -30.0, "z": 12.0},
        ]
        obstacles = cook_run.CookRunner(log_fn=lambda _t: None)._obstacles(units)
        prefs = {row["prefab"] for row in obstacles}
        self.assertTrue(
            {"ice_box", "hearthere_box", "conuportum_lv5", "home_stock5"} <= prefs,
        )
        self.assertFalse(any(row.get("prefab") == "cook_pot" for row in obstacles))
        close = [row for row in obstacles if row.get("id") in ("ice", "phone")]
        self.assertEqual(len(close), 2)
        stand = cooking.pot_stand_point(
            pot, pots, center=(cx, cz), stand_offset=0.85, obstacles=close,
        )
        self.assertTrue(stand["ok"], stand)
        d_self = math.hypot(stand["x"] - pot["x"], stand["z"] - pot["z"])
        for row in close:
            gap = math.hypot(stand["x"] - row["x"], stand["z"] - row["z"])
            self.assertLess(d_self, gap, row["prefab"])
            self.assertGreater(gap, 0.35, row["prefab"])
        for other in pots:
            if other["id"] == pot["id"]:
                continue
            d_other = math.hypot(stand["x"] - other["x"], stand["z"] - other["z"])
            self.assertLess(d_self, d_other)


class CapacityTests(unittest.TestCase):
    def test_dragonpie_constants(self):
        recipe = cooking.get_recipe("dragonpie")
        self.assertEqual(recipe["output_prefab"], "dragonpie")
        self.assertEqual(recipe["cook_time_s"], 28.0)
        self.assertTrue(recipe["cook_time_measured"])
        filler = [g for g in recipe["groups"] if g["role"] == "filler"]
        self.assertEqual(len(filler), 1)
        self.assertEqual(filler[0]["prefabs"], ("twigs",))
        self.assertEqual(filler[0]["count"], 3)
        meat_filler = [
            g for g in cooking.RECIPES["meatballs"]["groups"] if g["role"] == "filler"
        ][0]
        self.assertIn("berries", meat_filler["prefabs"])
        counts = cooking.recipe_feed_counts("dragonpie")
        self.assertEqual(counts, (1, 3))
        self.assertEqual(cooking.recipe_cook_time("dragonpie"), 28.0)
        self.assertEqual(cooking.recipe_cook_time("meatballs"), 28.0)
        self.assertEqual(cooking.RECIPES["meatballs"]["output_prefab"], "meatballs")
        self.assertIs(cooking.RECIPES["pierogi"], cooking.RECIPES["perogies"])
        self.assertEqual(cooking.RECIPES["pierogi"]["output_prefab"], "perogies")
        self.assertIsNone(cooking.recipe_feed_counts("pierogi"))

    def test_filler_preference_and_source_split(self):
        got = cooking.count_recipe_capacity(
            "dragonpie",
            {"dragonfruit": 1, "twigs": 2},
            {"dragonfruit": 2, "twigs": 1},
            {"dragonfruit": 3, "twigs": 10},
        )
        self.assertTrue(got["ok"])
        self.assertEqual(got["batches"], 4)
        self.assertEqual(got["limited_by"], "filler")
        self.assertEqual(got["usage"]["dragonfruit"], {
            "bag": 1, "warehouse": 2, "icebox": 1, "total": 4,
        })
        self.assertEqual(got["usage"]["twigs"]["bag"], 2)
        self.assertEqual(got["usage"]["twigs"]["warehouse"], 1)
        self.assertEqual(got["usage"]["twigs"]["icebox"], 9)
        self.assertEqual(got["usage"]["twigs"]["total"], 12)
        self.assertNotIn("berries", got["usage"])

    def test_dragonpie_filler_is_twigs_only(self):
        got = cooking.count_recipe_capacity(
            "dragonpie",
            {"dragonfruit": 2, "twigs": 4, "berries": 10, "berries_juicy": 6, "tomato": 9},
        )
        self.assertEqual(got["batches"], 1)
        self.assertEqual(got["limited_by"], "filler")
        self.assertEqual(got["usage"]["twigs"]["total"], 3)
        self.assertEqual(got["usage"]["dragonfruit"]["total"], 1)
        self.assertNotIn("berries", got["usage"])
        self.assertNotIn("berries_juicy", got["usage"])
        self.assertNotIn("tomato", got["usage"])
        self.assertEqual(got["by_source"]["bag"]["dragonfruit"], 1)

    def test_dragonpie_berries_cannot_fill_without_twigs(self):
        got = cooking.count_recipe_capacity(
            "dragonpie",
            {"dragonfruit": 4, "berries": 12, "berries_juicy": 9, "tomato": 6},
            {"dragonfruit": 3, "berries": 20, "tomato": 8},
        )
        self.assertTrue(got["ok"])
        self.assertEqual(got["batches"], 0)
        self.assertEqual(got["limited_by"], "filler")
        self.assertNotIn("berries", got["usage"])
        self.assertNotIn("berries_juicy", got["usage"])
        self.assertNotIn("tomato", got["usage"])
        self.assertNotIn("twigs", got["usage"])

    def test_zero_stock_and_unknown_recipe(self):
        empty = cooking.count_recipe_capacity("dragonpie", {})
        self.assertTrue(empty["ok"])
        self.assertEqual(empty["batches"], 0)
        self.assertEqual(empty["limited_by"], "primary")
        bad = cooking.count_recipe_capacity("not-a-dish", {"dragonfruit": 3})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["batches"], 0)
        self.assertIsNone(cooking.get_recipe("not-a-dish"))

    def test_meatballs_and_pierogi_capacity(self):
        balls = cooking.count_recipe_capacity(
            "meatballs",
            {"monstermeat": 3, "berries": 5},
        )
        self.assertEqual(balls["batches"], 1)
        self.assertEqual(balls["limited_by"], "filler")
        meat_alt = cooking.count_recipe_capacity(
            "meatballs",
            {},
            {"meat": 2, "berries": 6},
        )
        self.assertEqual(meat_alt["batches"], 2)
        pierogi = cooking.count_recipe_capacity(
            "pierogi",
            {"bird_egg": 2, "smallmeat": 2, "berries": 2, "green_cap_cooked": 1},
            {"green_cap_cooked": 1},
        )
        self.assertEqual(pierogi["batches"], 2)
        self.assertEqual(pierogi["output_prefab"], "perogies")
        self.assertEqual(pierogi["usage"]["green_cap_cooked"]["bag"], 1)
        self.assertEqual(pierogi["usage"]["green_cap_cooked"]["warehouse"], 1)


class SchedulerTests(unittest.TestCase):
    def test_harvest_nearest_done_before_closer_idle(self):
        pots = [
            _raw(1, 1.0, 0.0, IDLE),
            _raw(2, 10.0, 0.0, DONE),
        ]
        got = cooking.pick_next_pot_action(pots, (0, 0), remaining_batches=4)
        self.assertEqual(got["action"], "harvest")
        self.assertEqual(got["pot"]["id"], 2)

    def test_start_nearest_idle_when_batches_remain(self):
        pots = [
            _raw(1, 5.0, 0.0, IDLE),
            _raw(2, 1.0, 0.0, IDLE),
            _raw(3, 3.0, 0.0, COOKING),
        ]
        got = cooking.pick_next_pot_action(pots, (0, 0), remaining_batches=2)
        self.assertEqual(got["action"], "start")
        self.assertEqual(got["pot"]["id"], 2)

    def test_wait_clamped_between_1_and_3(self):
        pots = [_raw(1, 0, 0, COOKING)]
        long = cooking.pick_next_pot_action(
            pots, (0, 0), 1, now=10, pot_started_at={1: 0}, cook_time_s=28,
        )
        self.assertEqual(long["action"], "wait")
        self.assertAlmostEqual(long["wait_s"], 3.0)
        mid = cooking.pick_next_pot_action(
            pots, (0, 0), 1, now=26, pot_started_at={1: 0}, cook_time_s=28,
        )
        self.assertAlmostEqual(mid["wait_s"], 2.0)
        short = cooking.pick_next_pot_action(
            pots, (0, 0), 1, now=27.5, pot_started_at={1: 0}, cook_time_s=28,
        )
        self.assertAlmostEqual(short["wait_s"], 1.0)
        unknown = cooking.pick_next_pot_action(pots, (0, 0), 1, now=5)
        self.assertEqual(unknown["action"], "wait")
        self.assertAlmostEqual(unknown["wait_s"], 2.0)
        self.assertGreaterEqual(unknown["wait_s"], 1.0)
        self.assertLessEqual(unknown["wait_s"], 3.0)

    def test_wait_when_quota_filled_but_still_cooking(self):
        pots = [
            _raw(1, 0, 0, COOKING),
            _raw(2, 2, 0, IDLE),
        ]
        got = cooking.pick_next_pot_action(pots, (0, 0), remaining_batches=0, now=1)
        self.assertEqual(got["action"], "wait")

    def test_harvest_finished_pot_even_if_quota_filled(self):
        pots = [_raw(4, 1, 1, DONE), _raw(5, 0, 0, IDLE)]
        got = cooking.pick_next_pot_action(pots, (0, 0), remaining_batches=0)
        self.assertEqual(got["action"], "harvest")
        self.assertEqual(got["pot"]["id"], 4)

    def test_complete_reasons(self):
        idle = [_raw(1, 0, 0, IDLE)]
        done = cooking.pick_next_pot_action(idle, (0, 0), remaining_batches=0)
        self.assertEqual(done["action"], "complete")
        self.assertEqual(done["reason"], "份数已完成")
        skipped = cooking.pick_next_pot_action(
            idle, (0, 0), remaining_batches=3, skip_ids={"1"},
        )
        self.assertEqual(skipped["action"], "complete")
        self.assertEqual(skipped["reason"], "没有可用空锅")
        empty = cooking.pick_next_pot_action([], (0, 0), remaining_batches=3)
        self.assertEqual(empty["reason"], "没有烹饪锅")

    def test_skip_blocks_start_not_harvest(self):
        pots = [
            _raw(9, 3, 0, DONE),
            _raw(1, 0, 0, IDLE),
        ]
        got = cooking.pick_next_pot_action(
            pots, (0, 0), remaining_batches=2, skip_ids={1},
        )
        self.assertEqual(got["action"], "harvest")
        self.assertEqual(got["pot"]["id"], 9)
        after = cooking.pick_next_pot_action(
            [_raw(1, 0, 0, IDLE), _raw(2, 2, 0, IDLE)],
            (0, 0), 2, skip_ids={"1"},
        )
        self.assertEqual(after["action"], "start")
        self.assertEqual(after["pot"]["id"], 2)


class CookRunnerTests(unittest.TestCase):
    def test_fallback_ui_matches_measured_panel(self):
        ui = cook_run.FALLBACK_UI
        self.assertEqual(ui["interact"], (1963, 848))
        self.assertEqual(ui["panel_close"], (2205, 55))
        self.assertEqual(ui["cook_btn"], (1815, 870))
        self.assertEqual(ui["tab_bag"], (2245, 200))
        self.assertEqual(ui["tab_warehouse"], (2245, 340))
        self.assertEqual(ui["tab_icebox"], (2245, 490))
        self.assertEqual(ui["history_slot0"], (1405, 760))
        self.assertEqual(ui["history_slot1"], (1405, 830))
        self.assertEqual(cook_run.GRID_ORIGIN, (1615, 230))
        self.assertEqual(cook_run.GRID_STEP, (137, 130))
        self.assertEqual(cook_run.GRID_COLS, 4)
        self.assertEqual(cook_run.grid_xy(0), (1615, 230))
        self.assertEqual(cook_run.grid_xy(1), (1752, 230))
        self.assertEqual(cook_run.grid_xy(4), (1615, 360))
        runner = cook_run.CookRunner(
            coords={"interact": (1, 2)}, log_fn=lambda _t: None,
        )
        self.assertEqual(runner.ui["interact"], (1, 2))
        self.assertEqual(runner.ui["cook_btn"], ui["cook_btn"])

    def test_six_pots_twelve_pies_pipeline(self):
        world = CookWorld()
        _ring, pots = _ring_pots((0.0, 0.0))
        for pot in pots:
            world.add_pot(pot["id"], pot["x"], pot["z"])
        world.warehouse = {"dragonfruit": 12, "twigs": 36}
        runner = _runner(world, count=0, center=(0.0, 0.0), recipe="dragonpie")
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["code"], "OK")
        self.assertEqual(got["details"]["started"], 12)
        self.assertEqual(got["details"]["harvested"], 12)
        self.assertEqual(got["details"]["peak_cooking"], 6)
        self.assertEqual(world.peak_cooking, 6)
        self.assertEqual(world.peak_before_harvest, 6)
        self.assertEqual(len([e for e in world.events if e[0] == "start"]), 12)
        self.assertEqual(len([e for e in world.events if e[0] == "harvest"]), 12)
        self.assertTrue(all(pot["state"] == "idle" for pot in world.pots))
        self.assertTrue(all(40 in pot["actions"] and 31 not in pot["actions"] for pot in world.pots))
        self.assertTrue(all(row["state"] == "idle" for row in got["details"]["pots"]))
        starts = {}
        harvests = {}
        for kind, pid, when in world.events:
            if kind == "start":
                starts.setdefault(pid, []).append(when)
            else:
                harvests.setdefault(pid, []).append(when)
        # 0 号锅第二轮开煮，必须早于 5 号锅第一次出锅。先收完再统一投料过不了这一条。
        self.assertLess(starts[0][1], harvests[5][0])

    def test_history_xy_one_tap_fill(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        world.warehouse = {"dragonfruit": 1, "twigs": 3}
        history = cook_run.FALLBACK_UI["history_slot0"]
        runner = _runner(world, history_xy=history, count=0)
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["started"], 1)
        self.assertEqual(got["details"]["harvested"], 1)
        self.assertIn(history, world.taps)
        self.assertIn(cook_run.FALLBACK_UI["cook_btn"], world.taps)
        self.assertNotIn(cook_run.FALLBACK_UI["tab_bag"], world.taps)
        self.assertNotIn(cook_run.FALLBACK_UI["tab_warehouse"], world.taps)
        kinds = [step["kind"] for step in runner.trace if step.get("op") == "tap"]
        self.assertIn("history", kinds)
        self.assertNotIn("primary", kinds)

    def test_explicit_xy_switches_tabs(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        world.inventory = {"twigs": 3}
        world.warehouse = {"dragonfruit": 1}
        primary = (1615, 230)
        filler = (1752, 230)
        runner = _runner(
            world,
            history_xy=None,
            primary_source="warehouse",
            primary_xy=primary,
            filler_source="bag",
            filler_xy=filler,
            count=1,
        )
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["started"], 1)
        kinds = [step["kind"] for step in runner.trace if step.get("op") == "tap"]
        self.assertEqual(kinds.count("primary"), 1)
        self.assertEqual(kinds.count("filler"), 3)
        self.assertIn("tab_warehouse", kinds)
        self.assertIn("tab_bag", kinds)
        self.assertLess(kinds.index("tab_warehouse"), kinds.index("primary"))
        self.assertLess(kinds.index("tab_bag"), kinds.index("filler"))
        self.assertLess(kinds.index("primary"), kinds.index("tab_bag"))
        self.assertIn(primary, world.taps)
        self.assertEqual(world.taps.count(filler), 3)
        self.assertNotIn(cook_run.FALLBACK_UI["history_slot0"], world.taps)

    def test_feed_fail_skips_after_two_tries(self):
        world = CookWorld()
        world.add_pot(9, 3.0, 0.0)
        world.add_pot(1, 20.0, 0.0)
        world.add_pot(2, 20.0, 20.0)
        world.reject_ids.add(9)
        world.warehouse = {"dragonfruit": 2, "twigs": 12}
        world.cook_time = 4.0
        world.gap = 0.0
        runner = _runner(world, count=2, fail_threshold=2, center=(0.0, 0.0))
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["started"], 2)
        self.assertEqual(got["details"]["harvested"], 2)
        self.assertIn("9", got["details"]["skipped"])
        self.assertEqual(world.cook_presses.count(9), 2)
        self.assertGreaterEqual(
            world.taps.count(cook_run.FALLBACK_UI["panel_close"]), 2,
        )
        self.assertEqual(world._by_id(9)["starts"], 0)
        self.assertEqual(world._by_id(9)["state"], "idle")

    def test_dry_run_never_taps_or_walks(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        world.add_pot(2, -2.0, 0.0)
        world.add_pot(3, 0.0, 3.0)
        world.warehouse = {"dragonfruit": 5, "twigs": 20}

        def boom(*_args, **_kwargs):
            raise AssertionError("dry_run 不应点击")

        class BoomMove(object):
            def walk_to(self, *_args, **_kwargs):
                raise AssertionError("dry_run 不应走位")

        runner = cook_run.CookRunner(
            read_fn=world.read,
            tap_fn=boom,
            move_skill=BoomMove(),
            dry_run=True,
            history_xy=(1405, 760),
            count=2,
            log_fn=lambda _t: None,
        )
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["code"], "PLAN")
        self.assertEqual(got["details"]["started"], 0)
        self.assertEqual(got["details"]["harvested"], 0)
        self.assertTrue(got["details"]["dry_run"])
        starts = [step for step in got["details"]["planned"] if step["action"] == "start"]
        self.assertEqual(len(starts), 2)
        self.assertTrue(any(step.get("op") == "walk" for step in runner.trace))
        self.assertEqual(world.taps, [])

    def test_harvest_not_counted_until_memory_clears(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0, state="done")
        world.lag_harvest = 2
        runner = _runner(world, history_xy=None, count=0, poll_s=0.0)
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["harvested"], 1)
        self.assertEqual(got["details"]["started"], 0)
        self.assertGreaterEqual(world.reads_since_harvest_tap, 2)
        self.assertEqual(world.pots[0]["state"], "idle")
        self.assertNotIn(31, world.pots[0]["actions"])

    def test_stuck_harvest_is_not_counted(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0, state="done")
        world.ignore_harvest = True
        runner = _runner(
            world, history_xy=None, count=0, poll_s=0.4, max_seconds=1.0,
        )
        got = runner.cook()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "TIMEOUT")
        self.assertEqual(got["details"]["harvested"], 0)
        self.assertEqual(world.harvested_n, 0)
        self.assertIn(31, world.pots[0]["actions"])

    def test_walk_pos_fn_reads_live_not_cache(self):
        calls = []
        live = [
            [1.0, 0.0, 2.0],
            [1.4, 0.0, 2.5],
            [1.9, 0.0, 3.1],
        ]
        cursor = {"n": 0}

        def read_fn(units=True, inventory=False):
            calls.append((units, inventory))
            n = cursor["n"]
            cursor["n"] += 1
            if n < len(live):
                return {"position": list(live[n]), "nearby": []}
            return {"nearby": []}

        class FakeMoveSkill(object):
            def __init__(self):
                self.samples = []

            def walk_to(self, pos_fn, target, arrive_dist=0.3, max_steps=12):
                for _ in range(3):
                    before = len(calls)
                    pos = pos_fn()
                    fresh = calls[before:]
                    if fresh != [(False, False)]:
                        raise AssertionError(
                            "pos_fn 必须触发 read(units=False, inventory=False)，得到 %s"
                            % (fresh,)
                        )
                    self.samples.append(list(pos))
                return {"ok": True, "arrived": True}

        move = FakeMoveSkill()
        runner = cook_run.CookRunner(
            read_fn=read_fn, move_skill=move, log_fn=lambda _t: None,
        )
        runner._pos = [99.0, 0.0, 99.0]
        got = runner.walk_to(8.0, -4.0)
        self.assertTrue(got["ok"], got)
        self.assertEqual(move.samples, [
            [1.0, 0.0, 2.0],
            [1.4, 0.0, 2.5],
            [1.9, 0.0, 3.1],
        ])
        self.assertNotIn([99.0, 0.0, 99.0], move.samples)
        self.assertNotEqual(runner._pos, [8.0, 0.0, -4.0])
        self.assertEqual(runner._pos, [1.9, 0.0, 3.1])
        fallback = runner._pos_fn()
        self.assertEqual(calls[-1], (False, False))
        self.assertEqual(fallback, [1.9, 0.0, 3.1])

    def test_default_stand_offset_clears_collision(self):
        self.assertEqual(cook_run.ARRIVE_DIST, 0.55)
        self.assertEqual(cook_run.DEFAULT_STAND_OFFSET, 1.05)
        self.assertGreater(cook_run.DEFAULT_STAND_OFFSET, cook_run.POT_COLLIDE_DIST)
        self.assertLessEqual(cook_run.DEFAULT_STAND_OFFSET, cooking.STAND_MAX_DIST)
        runner = cook_run.CookRunner(log_fn=lambda _t: None)
        self.assertEqual(runner.stand_offset, 1.05)
        self.assertEqual(
            cook_run.CookRunner(stand_offset=0, log_fn=lambda _t: None).stand_offset,
            1.05,
        )
        self.assertEqual(
            cook_run.CookRunner(stand_offset="bad", log_fn=lambda _t: None).stand_offset,
            1.05,
        )
        # 旧默认 0.85 在 0.9 碰撞圈内，抬回 1.05，别再被锅挡住。
        self.assertEqual(
            cook_run.CookRunner(stand_offset=0.85, log_fn=lambda _t: None).stand_offset,
            1.05,
        )
        self.assertEqual(
            cook_run.CookRunner(stand_offset=1.20, log_fn=lambda _t: None).stand_offset,
            1.20,
        )
        self.assertEqual(
            cook_run.CookRunner(stand_offset=2.0, log_fn=lambda _t: None).stand_offset,
            cooking.STAND_MAX_DIST,
        )
        pot = _raw(1, 2.0, 0.0, IDLE)
        stand = cooking.pot_stand_point(
            pot, [pot], center=(0.0, 0.0), stand_offset=runner.stand_offset,
        )
        self.assertTrue(stand["ok"], stand)
        self.assertGreaterEqual(stand["dist"], cook_run.POT_COLLIDE_DIST)
        self.assertLessEqual(stand["dist"], cooking.STAND_MAX_DIST)
        self.assertAlmostEqual(stand["dist"], 1.05, places=2)

    def test_collision_stop_inside_interact_still_cooks(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        # 开走前在交互圈外。不读走完后的实时位置，就会当成没到、空转跳锅。
        world.pos = (0.0, 0.0)
        world.cook_time = 1.0
        world.gap = 0.0
        world.warehouse = {"dragonfruit": 1, "twigs": 3}
        move = _stopped_move(world, 2.0, 0.0, pot_dist=1.25, stand_gap=0.45)
        runner = _runner(
            world, count=1, center=(0.0, 0.0), move_skill=move, fail_threshold=2,
        )
        seen = []
        orig = runner._walk_to_pot

        def _wrapped(pot, pots, units):
            got = orig(pot, pots, units)
            seen.append(dict(got))
            return got

        runner._walk_to_pot = _wrapped
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["started"], 1)
        self.assertEqual(got["details"]["harvested"], 1)
        self.assertEqual(got["details"]["skipped"], [])
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(row.get("ok") and row.get("arrived") for row in seen))
        for row in seen:
            self.assertAlmostEqual(row["dist"], 1.25, places=2)
            self.assertLessEqual(row["dist"], cooking.STAND_MAX_DIST)
            self.assertGreater(row["dist"], cook_run.POT_COLLIDE_DIST)
            self.assertAlmostEqual(row["stand_dist"], 0.45, places=2)
        self.assertEqual(len(move.stops), 2)
        self.assertTrue(all(abs(stop["arrive"] - 0.55) < 1e-9 for stop in move.stops))
        self.assertTrue(all(abs(stop["stand"] - 0.45) < 1e-6 for stop in move.stops))
        self.assertTrue(all(abs(stop["pot"] - 1.25) < 1e-6 for stop in move.stops))
        self.assertIn(cook_run.FALLBACK_UI["interact"], world.taps)
        self.assertIn(cook_run.FALLBACK_UI["cook_btn"], world.taps)
        walks = [step for step in runner.trace if step.get("op") == "walk"]
        self.assertEqual(len(walks), 2)
        self.assertTrue(all(step.get("arrive") == cook_run.ARRIVE_DIST for step in walks))

    def test_outside_interact_does_not_tap_air(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        # 走之前人在交互圈内。若拿缓存位置当到达，就会对着空气点交互。
        world.pos = (2.0 + 1.25, 0.0)
        world.warehouse = {"dragonfruit": 1, "twigs": 3}

        class _Far(object):
            def __init__(self):
                self.arrive = None

            def walk_to(self, pos_fn, target, arrive_dist=0.55, max_steps=12):
                self.arrive = arrive_dist
                world.pos = (2.0, 1.60)
                return {"ok": True, "arrived": True, "dist": 0.0}

        move = _Far()
        runner = _runner(
            world, count=1, center=(0.0, 0.0), move_skill=move, fail_threshold=2,
        )
        seen = []
        orig = runner._walk_to_pot

        def _wrapped(pot, pots, units):
            got = orig(pot, pots, units)
            seen.append(dict(got))
            return got

        runner._walk_to_pot = _wrapped
        got = runner.cook()
        self.assertFalse(got["ok"])
        self.assertEqual(got["details"]["started"], 0)
        self.assertEqual(got["details"]["harvested"], 0)
        self.assertEqual(world.taps, [])
        self.assertGreaterEqual(len(seen), 1)
        for row in seen:
            self.assertFalse(row.get("ok"))
            self.assertFalse(row.get("arrived"))
            self.assertIsNotNone(row.get("dist"))
            self.assertGreater(row["dist"], 1.45)
            self.assertGreater(row["dist"], cooking.STAND_MAX_DIST)
        self.assertAlmostEqual(move.arrive, cook_run.ARRIVE_DIST)
        self.assertNotIn(cook_run.FALLBACK_UI["interact"], world.taps)

    def test_lazy_warehouse_trusts_explicit_count(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        world.warehouse = {}
        world.icebox = {}
        world.inventory = {}
        world.cook_time = 4.0
        world.gap = 0.0
        runner = _runner(
            world,
            history_xy=None,
            count=3,
            primary_source="warehouse",
            primary_xy=(1615, 230),
            filler_source="bag",
            filler_xy=(1752, 230),
        )
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["code"], "OK")
        self.assertEqual(got["details"]["capacity"]["batches"], 0)
        self.assertEqual(got["details"]["target"], 3)
        self.assertEqual(got["details"]["started"], 3)
        self.assertEqual(got["details"]["harvested"], 3)
        self.assertEqual(len([e for e in world.events if e[0] == "start"]), 3)
        # 库存已经读到就仍然封顶；count=0 不借这份信任。
        self.assertEqual(runner._target_batches({"batches": 1}), 1)
        self.assertEqual(runner._target_batches({"batches": 9}), 3)
        zero = cook_run.CookRunner(
            count=0, primary_source="warehouse", history_xy=(1405, 760),
            log_fn=lambda _t: None,
        )
        self.assertEqual(zero._target_batches({"batches": 0}), 0)
        self.assertEqual(zero._target_batches({"batches": 4}), 4)
        bag_only = cook_run.CookRunner(
            count=3, primary_source="bag", filler_source="bag", history_xy=None,
            log_fn=lambda _t: None,
        )
        self.assertEqual(bag_only._target_batches({"batches": 0}), 0)
        history = cook_run.CookRunner(
            count=3, primary_source="bag", filler_source="bag",
            history_xy=(1405, 760), log_fn=lambda _t: None,
        )
        self.assertEqual(history._target_batches({"batches": 0}), 3)

    def test_count_limits_batches(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        world.add_pot(2, -2.0, 1.0)
        world.warehouse = {"dragonfruit": 5, "twigs": 20}
        world.cook_time = 4.0
        world.gap = 0.0
        runner = _runner(world, count=1)
        got = runner.cook()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["details"]["target"], 1)
        self.assertEqual(got["details"]["started"], 1)
        self.assertEqual(got["details"]["harvested"], 1)
        self.assertEqual(len([e for e in world.events if e[0] == "start"]), 1)
        self.assertEqual(got["details"]["peak_cooking"], 1)

    def test_no_feed_and_empty_stock_do_not_tap(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        world.warehouse = {"dragonfruit": 2, "twigs": 6}
        runner = _runner(world, history_xy=None)
        got = runner.cook()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "NO_FEED")
        self.assertEqual(world.taps, [])

        bare = CookWorld()
        bare.add_pot(1, 2.0, 0.0)
        empty = _runner(bare).cook()
        self.assertTrue(empty["ok"], empty)
        self.assertEqual(empty["code"], "EMPTY")
        self.assertEqual(bare.taps, [])

    def test_timeout_while_pot_still_cooking(self):
        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        world.warehouse = {"dragonfruit": 1, "twigs": 3}
        world.cook_time = 1000.0
        runner = _runner(world, count=1, max_seconds=5)
        got = runner.cook()
        self.assertFalse(got["ok"])
        self.assertEqual(got["code"], "TIMEOUT")
        self.assertEqual(got["details"]["started"], 1)
        self.assertEqual(got["details"]["harvested"], 0)
        self.assertEqual(world.pots[0]["state"], "cooking")

    def test_cli_status_json(self):
        args = cook_run.build_parser().parse_args([
            "--mode", "status",
            "--json",
            "--recipe", "dragonpie",
            "--count", "0",
            "--primary-source", "bag",
            "--primary-xy", "1615,230",
            "--filler-source", "icebox",
            "--filler-xy", "1752,360",
            "--history-xy", "1405,760",
            "--center", "1.5,-2",
            "--ring-radius", "2.2",
            "--max-seconds", "600",
            "--dry-run",
        ])
        self.assertEqual(args.mode, "status")
        self.assertTrue(args.as_json)
        self.assertTrue(args.dry_run)
        self.assertEqual(args.count, 0)
        self.assertEqual(args.recipe, "dragonpie")
        self.assertEqual(args.primary_source, "bag")
        self.assertEqual(args.primary_xy, "1615,230")
        self.assertEqual(args.filler_source, "icebox")
        self.assertEqual(args.filler_xy, "1752,360")
        self.assertEqual(args.history_xy, "1405,760")
        self.assertEqual(args.center, "1.5,-2")
        self.assertAlmostEqual(args.ring_radius, 2.2)
        self.assertAlmostEqual(args.max_seconds, 600)

        world = CookWorld()
        world.add_pot(1, 2.0, 0.0)
        world.add_pot(2, -2.0, 0.0)
        world.warehouse = {"dragonfruit": 4, "twigs": 12}

        def boom(*_a, **_k):
            raise AssertionError("status 不应点击")

        def factory(**opts):
            opts["read_fn"] = world.read
            opts["tap_fn"] = boom
            opts["sleep_fn"] = world.sleep
            opts["clock_fn"] = world.clock
            return cook_run.CookRunner(**opts)

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cook_run.main(
                ["--mode", "status", "--json", "--recipe", "dragonpie"],
                runner_factory=factory,
            )
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "status")
        self.assertEqual(payload["code"], "OK")
        self.assertEqual(payload["details"]["pot_count"], 2)
        self.assertEqual(payload["details"]["capacity"]["batches"], 4)
        self.assertEqual(payload["details"]["capacity"]["recipe"], "dragonpie")
        self.assertEqual(
            {row["state"] for row in payload["details"]["pots"]},
            {"idle"},
        )
        self.assertEqual(len(payload["details"]["ring"]["slots"]), 6)
        self.assertIn("missing", payload["details"])


if __name__ == "__main__":
    unittest.main()
