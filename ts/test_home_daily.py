#!/usr/bin/env python3
"""家园日课离线单测。不点屏幕、不调 adb。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime

import cooking
import daily_report
import highlight_recorder
import home_daily as HD


IDLE = list(cooking.IDLE_ACTIONS)
DAY = "2026-04-12"


class World(object):
    def __init__(self):
        self.units = []
        self.inventory = {}
        self.warehouse = {}
        self.icebox = {}
        self.position = [0.0, 0.0, 0.0]
        self.taps = []
        self.home_star = 4
        self.warehouse_level = 2
        self.prosperity = {"current": 800, "target": 2000}
        self.hp = 92
        self.hunger = 80
        self.sanity = 75

    def add(self, prefab, x, z, actions, uid=None):
        self.units.append({
            "id": uid or "%s@%s,%s" % (prefab, x, z),
            "prefab": prefab,
            "x": float(x),
            "z": float(z),
            "actions": list(actions),
        })
        return self.units[-1]

    def read(self, units=True, inventory=False):
        snap = {
            "position": list(self.position),
            "home_star": self.home_star,
            "warehouse_level": self.warehouse_level,
            "prosperity": dict(self.prosperity),
            "hp": self.hp,
            "hunger": self.hunger,
            "sanity": self.sanity,
        }
        if units:
            snap["nearby"] = [
                dict(unit, actions=list(unit["actions"])) for unit in self.units
            ]
        else:
            snap["nearby"] = None
        if inventory:
            snap["inventory"] = dict(self.inventory)
            snap["warehouse"] = dict(self.warehouse)
            snap["icebox"] = dict(self.icebox)
        return snap

    def tap(self, x, y=None):
        if y is None and isinstance(x, (list, tuple)):
            x, y = x[0], x[1]
        self.taps.append((int(x), int(y)))


class Move(object):
    def __init__(self):
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=12):
        self.calls.append({
            "target": list(target),
            "arrive": arrive_dist,
            "pos": pos_fn() if callable(pos_fn) else None,
        })
        return {"ok": True, "arrived": True}


class Spy(object):
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.modes = []

    def run(self, mode):
        self.modes.append(mode)
        return {
            "ok": True,
            "code": "OK",
            "reason": "spy",
            "mode": mode,
            "details": {"recipe": self.kwargs.get("recipe"), "target": self.kwargs.get("count")},
        }


class SpyFactory(object):
    def __init__(self):
        self.made = []

    def __call__(self, **kwargs):
        spy = Spy(**kwargs)
        self.made.append(spy)
        return spy


class BoomRecorder(object):
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.started = False
        self.stopped = False
        self.result = {
            "ok": True,
            "code": "DRY_RUN",
            "title": kwargs.get("title"),
            "category": kwargs.get("category"),
            "dry_run": kwargs.get("dry_run"),
            "local_path": "highlights/fake.mp4",
        }

    def __enter__(self):
        self.started = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stopped = True
        return False


def _runner(world, **kwargs):
    kwargs.setdefault("read_fn", world.read)
    kwargs.setdefault("tap_fn", world.tap)
    kwargs.setdefault("log_fn", lambda text: None)
    kwargs.setdefault("dry_run", True)
    return HD.HomeDailyRunner(**kwargs)


def _grid(world):
    """两排蛇形。玩家靠近右下那株树枝。"""
    world.position = [2.9, 0.0, 1.6]
    specs = (
        ("g0", "grass1", 0.0, 0.0),
        ("g1", "grass1", 1.5, 0.0),
        ("g2", "grass1", 3.0, 0.0),
        ("s0", "sapling1", 0.0, 1.5),
        ("s1", "sapling1", 1.5, 1.5),
        ("s2", "sapling1", 3.0, 1.5),
    )
    for uid, prefab, x, z in specs:
        world.add(prefab, x, z, [HD.farming.ACTION_PICK], uid=uid)
    return ["s2", "s1", "s0", "g2", "g1", "g0"]


class MatrixScanTests(unittest.TestCase):
    def test_status_counts_pick_and_fertilizer_and_ignores_decoys(self):
        world = World()
        world.add("grass1", 0, 0, [8])
        world.add("grass2", 1.5, 0, [50])
        world.add("sapling1", 0, 1.5, [8])
        world.add("berrybush1", 1.5, 1.5, [8, 50])
        world.add("grassgekko", 9, 9, [8])
        world.add("dug_grass", 8, 8, [8])
        world.add("cutgrass", 7, 7, [9])
        world.add("farm_plant_dragonfruit", 20, 20, [8])
        world.add("farm_plant_tomato", 21, 20, [273])
        world.add("cook_pot", 4, 4, IDLE, uid="pot-1")
        world.inventory = {"dragonpie": 2, "twigs": 4, "log": 10}
        world.warehouse = {"dragonfruit": 5, "twigs": 9, "berries": 3, "log": 20}
        runner = _runner(world, dry_run=False)
        result = runner.run("status")
        self.assertTrue(result["ok"])
        matrix = result["details"]["matrix"]
        self.assertEqual(matrix["by_kind"]["grass"], {
            "total": 2, "harvestable": 1, "needs_fertilizer": 1,
        })
        self.assertEqual(matrix["by_kind"]["sapling"], {
            "total": 1, "harvestable": 1, "needs_fertilizer": 0,
        })
        self.assertEqual(matrix["by_kind"]["berrybush"], {
            "total": 1, "harvestable": 1, "needs_fertilizer": 1,
        })
        self.assertEqual(matrix["harvestable"], 3)
        self.assertEqual(matrix["needs_fertilizer"], 2)
        prefabs = [row["prefab"] for row in matrix["plants"]]
        self.assertNotIn("grassgekko", prefabs)
        self.assertNotIn("dug_grass", prefabs)
        self.assertNotIn("cutgrass", prefabs)
        farm = result["details"]["farm"]
        self.assertEqual(farm["mature"], 1)
        self.assertEqual(farm["tend"], 1)
        self.assertEqual(result["details"]["pots"]["pots_count"], 1)
        self.assertEqual(result["details"]["pots"]["by_state"]["idle"], 1)
        food = result["details"]["food"]
        self.assertEqual(food["bag"]["dragonpie"], 2)
        self.assertNotIn("twigs", food["bag"])
        self.assertNotIn("log", food["warehouse"])
        self.assertEqual(food["warehouse"]["dragonfruit"], 5)
        self.assertEqual(food["warehouse"]["berries"], 3)
        self.assertEqual(world.taps, [])


class SnakeOrderTests(unittest.TestCase):
    def test_nearest_then_snake_does_not_jump_back_to_the_head(self):
        world = World()
        expected = _grid(world)
        ordered = HD.order_snake_nearest(world.units, (2.9, 1.6))
        self.assertEqual([unit["id"] for unit in ordered], expected)

    def test_grass_only_starts_at_the_nearest_grass(self):
        world = World()
        _grid(world)
        grasses = HD.select_harvestable(world.units, kinds=["grass"])
        ordered = HD.order_snake_nearest(grasses, (2.9, 1.6))
        self.assertEqual([unit["id"] for unit in ordered], ["g2", "g1", "g0"])


class HarvestMatricesTests(unittest.TestCase):
    def test_dry_run_walks_snake_and_does_not_tap(self):
        world = World()
        expected = _grid(world)
        world.add("berrybush2", 9, 9, [8], uid="berry-far")
        runner = _runner(world, kinds="grass,sapling")
        result = runner.run("harvest_matrices")
        self.assertTrue(result["ok"])
        self.assertEqual(result["code"], "PLAN")
        self.assertEqual([row["id"] for row in result["details"]["picked"]], expected)
        self.assertEqual(world.taps, [])
        taps = [row for row in runner.trace if row["op"] == "tap"]
        self.assertEqual(len(taps), 6)
        self.assertTrue(all((row["x"], row["y"]) == HD.INTERACT_XY for row in taps))
        walks = [row for row in runner.trace if row["op"] == "walk"]
        self.assertEqual([(row["x"], row["z"]) for row in walks], [
            (3.0, 1.5), (1.5, 1.5), (0.0, 1.5), (3.0, 0.0), (1.5, 0.0), (0.0, 0.0),
        ])

    def test_kinds_filter_skips_sapling_and_berry(self):
        world = World()
        _grid(world)
        world.add("berrybush1", 0.2, 0.2, [8], uid="berry")
        runner = _runner(world, kinds=["grass"])
        result = runner.run("harvest_matrices")
        kinds = {row["kind"] for row in result["details"]["picked"]}
        self.assertEqual(kinds, {"grass"})
        self.assertEqual([row["id"] for row in result["details"]["picked"]], ["g2", "g1", "g0"])

    def test_bbox_and_max_picks(self):
        world = World()
        _grid(world)
        runner = _runner(world, bbox="0,0,2,2", max_picks=2)
        result = runner.run("harvest_matrices")
        # 玩家在 (2.9, 1.6)。框内最近的是 s1，蛇形接着 s0。g2/s2 在框外。
        self.assertEqual([row["id"] for row in result["details"]["picked"]], ["s1", "s0"])
        self.assertNotIn("g2", [row["id"] for row in result["details"]["picked"]])
        self.assertNotIn("s2", [row["id"] for row in result["details"]["picked"]])

    def test_live_path_calls_move_and_interact(self):
        world = World()
        world.position = [0.0, 0.0, 0.0]
        world.add("grass1", 1.5, 0.0, [8], uid="g0")
        move = Move()
        runner = _runner(world, dry_run=False, move_skill=move)
        result = runner.run("harvest_matrices")
        self.assertTrue(result["ok"])
        self.assertEqual(world.taps, [HD.INTERACT_XY])
        self.assertEqual(len(move.calls), 1)
        self.assertEqual(move.calls[0]["target"], [1.5, 0.0, 0.0])


class DragonpieGateTests(unittest.TestCase):
    def test_recipe_filler_is_three_twigs(self):
        self.assertTrue(HD.dragonpie_filler_locked())
        recipe = cooking.get_recipe("dragonpie")
        filler = [group for group in recipe["groups"] if group["role"] == "filler"]
        self.assertEqual(filler[0]["prefabs"], ("twigs",))
        self.assertEqual(filler[0]["count"], 3)

    def test_berries_do_not_make_a_pie(self):
        skipped = HD.dragonpie_ready(
            bag={"berries": 40, "berries_juicy": 10},
            warehouse={"dragonfruit": 4, "twigs": 2, "berries": 30, "tomato": 6},
        )
        self.assertFalse(skipped["ok"])
        self.assertEqual(skipped["batches"], 0)
        self.assertIn("浆果", skipped["reason"])
        self.assertFalse(skipped["berries_used"])
        self.assertGreater(skipped["berries_ignored"], 0)
        self.assertEqual(skipped["filler_prefab"], "twigs")

    def test_warehouse_dragonfruit_and_three_twigs(self):
        ready = HD.dragonpie_ready(
            bag={"twigs": 1, "berries": 9},
            warehouse={"dragonfruit": 2, "twigs": 5, "berries": 12},
        )
        self.assertTrue(ready["ok"])
        self.assertEqual(ready["batches"], 2)
        self.assertEqual(ready["filler_prefab"], "twigs")
        self.assertEqual(ready["filler_source"], "warehouse")
        self.assertFalse(ready["berries_used"])

    def test_bag_fruit_does_not_count(self):
        skipped = HD.dragonpie_ready(
            bag={"dragonfruit": 4, "twigs": 12},
            warehouse={"berries": 20},
        )
        self.assertFalse(skipped["ok"])
        self.assertIn("仓库没有火龙果", skipped["reason"])


class DailyFlowTests(unittest.TestCase):
    def _base(self):
        world = World()
        world.position = [0.0, 0.0, 0.0]
        world.add("grass1", 1.0, 0.0, [8], uid="g0")
        world.add("sapling1", 2.0, 0.0, [8], uid="s0")
        world.add("cook_pot", 6.0, 0.0, IDLE, uid="pot")
        return world

    def test_dry_run_skips_cook_without_fruit_or_twigs(self):
        world = self._base()
        world.warehouse = {"berries": 40, "twigs": 9}
        cook = SpyFactory()
        runner = _runner(world, cook_runner_factory=cook)
        result = runner.run("daily")
        self.assertTrue(result["ok"])
        self.assertEqual(result["code"], "PLAN")
        self.assertFalse(result["details"]["cook"]["called"])
        self.assertTrue(result["details"]["cook"]["skipped"])
        self.assertIn("仓库没有火龙果", result["details"]["cook"]["reason"])
        self.assertFalse(result["details"]["cook"]["berries_used"])
        self.assertEqual(cook.made, [])
        self.assertEqual(world.warehouse["berries"], 40)
        self.assertEqual(world.taps, [])

        world.warehouse = {"dragonfruit": 3, "twigs": 2, "berries": 40, "tomato": 5}
        cook = SpyFactory()
        runner = _runner(world, cook_runner_factory=cook)
        result = runner.run("daily")
        self.assertTrue(result["ok"])
        self.assertFalse(result["details"]["cook"]["called"])
        self.assertIn("绝不用浆果", result["details"]["cook"]["reason"])
        self.assertEqual(cook.made, [])
        self.assertEqual(world.warehouse["berries"], 40)

    def test_daily_cooks_dragonpie_with_twigs_only(self):
        world = self._base()
        world.warehouse = {"dragonfruit": 2, "twigs": 7, "berries": 15}
        world.inventory = {"berries": 9}
        cook = SpyFactory()
        farm = SpyFactory()
        runner = _runner(world, cook_runner_factory=cook, farm_runner_factory=farm)
        result = runner.run("daily")
        self.assertTrue(result["ok"])
        self.assertFalse(result["details"]["farm"]["called"])
        self.assertEqual(farm.made, [])
        self.assertTrue(result["details"]["cook"]["called"])
        self.assertFalse(result["details"]["cook"]["berries_used"])
        self.assertEqual(result["details"]["cook"]["filler_prefab"], "twigs")
        self.assertEqual(len(cook.made), 1)
        kwargs = cook.made[0].kwargs
        self.assertEqual(kwargs["recipe"], "dragonpie")
        self.assertEqual(kwargs["count"], 2)
        self.assertEqual(kwargs["primary_source"], "warehouse")
        self.assertEqual(kwargs["filler_source"], "warehouse")
        self.assertNotIn("berries", kwargs)
        self.assertEqual(cook.made[0].modes, ["cook"])
        steps = [row["step"] for row in result["details"]["steps"]]
        self.assertEqual(steps, ["harvest_matrices", "farm", "cook", "snapshot"])

    def test_farm_run_modes_follow_mature_giant_and_tend(self):
        world = self._base()
        world.add("farm_plant_dragonfruit", 12, 1, [8], uid="ripe")
        world.add("farm_plant_tomato_oversized", 13, 1, [54], uid="giant")
        world.add("farm_plant_tomato", 14, 1, [273], uid="talk")
        farm = SpyFactory()
        cook = SpyFactory()
        runner = _runner(world, farm_runner_factory=farm, cook_runner_factory=cook)
        result = runner.run("daily")
        self.assertTrue(result["details"]["farm"]["called"])
        self.assertEqual(result["details"]["farm"]["modes"], ["harvest", "tend"])
        self.assertEqual(farm.made[0].modes, ["harvest"])
        self.assertEqual(farm.made[1].modes, ["tend"])
        self.assertFalse(result["details"]["cook"]["called"])

    def test_real_farm_and_cook_dry_run_never_uses_berries(self):
        world = self._base()
        world.add("farm_plant_dragonfruit", 12, 2, [8], uid="ripe")
        world.warehouse = {"dragonfruit": 1, "twigs": 3, "berries": 20, "log": 8}
        runner = _runner(world)
        result = runner.run("daily")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["code"], "PLAN")
        self.assertTrue(result["details"]["farm"]["called"])
        self.assertEqual(result["details"]["farm"]["results"][0]["mode"], "harvest")
        cook = result["details"]["cook"]
        self.assertTrue(cook["called"])
        self.assertFalse(cook["berries_used"])
        self.assertEqual(cook["filler_prefab"], "twigs")
        self.assertEqual(cook["batches"], 1)
        usage = (cook["result"].get("capacity") or {}).get("usage") or {}
        self.assertIn("twigs", usage)
        self.assertIn("dragonfruit", usage)
        self.assertNotIn("berries", usage)
        self.assertEqual(world.warehouse["berries"], 20)
        self.assertEqual(world.taps, [])
        self.assertTrue(all(
            row["x"] == HD.INTERACT_XY[0] and row["y"] == HD.INTERACT_XY[1]
            for row in runner.trace if row["op"] == "tap"
        ))


class StateOutReportTests(unittest.TestCase):
    def test_state_json_feeds_daily_report(self):
        world = World()
        world.position = [0.0, 0.0, 0.0]
        for index in range(6):
            world.add("cook_pot", 4 + index, 1, IDLE, uid="pot-%d" % index)
        world.add("grass1", 0, 0, [8], uid="g")
        world.add("sapling1", 1.5, 0, [8], uid="s")
        world.add("berrybush", 3, 0, [50], uid="b")
        world.warehouse = {
            "log": 40, "dragonfruit": 6, "twigs": 12, "boards": 2,
        }
        world.inventory = {"dragonpie": 1}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            runner = _runner(world, state_out=path)
            result = runner.run("status")
            self.assertTrue(result["ok"])
            self.assertEqual(result["details"]["state_out"], path)
            with open(path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
            for key in (
                "home_star", "warehouse_level", "prosperity", "hp", "hunger",
                "sanity", "warehouse", "transplants", "pots_count",
            ):
                self.assertIn(key, payload)
            self.assertEqual(payload["home_star"], 4)
            self.assertEqual(payload["warehouse_level"], 2)
            self.assertEqual(payload["pots_count"], 6)
            self.assertEqual(payload["transplants"]["草"], 1)
            self.assertEqual(payload["transplants"]["树枝"], 1)
            self.assertEqual(payload["transplants"]["浆果丛"], 1)
            self.assertEqual(payload["warehouse"]["dragonfruit"], 6)
            report = daily_report.build_daily_report(
                date=DAY, state_json=path, now=datetime(2026, 4, 12, 21, 0, 0),
            )
            md = report["markdown"]
            for title in daily_report.SECTION_TITLES:
                self.assertIn("## " + title, md)
            self.assertTrue(report["state"]["present"])
            self.assertIn("| 家园星级 | 4 星 |", md)
            self.assertIn("| 仓库等级 | 2 级 |", md)
            self.assertIn("| 繁荣度 | 800 / 2000 |", md)
            self.assertIn("| 火龙果 | 6 |", md)
            self.assertIn("烹饪锅：6 口，六锅已齐。", md)
            self.assertIn("移植：", md)
            self.assertIn("草 1", md)
            self.assertNotIn("暂无家园", md)


class HighlightAndCliTests(unittest.TestCase):
    def test_record_highlight_wraps_without_adb(self):
        world = World()
        world.add("grass1", 1, 0, [8], uid="g")
        seen = []

        def factory(**kwargs):
            rec = BoomRecorder(**kwargs)
            seen.append(rec)
            return rec

        runner = _runner(world, record_highlight=True, recorder_factory=factory)
        result = runner.run("harvest_matrices")
        self.assertTrue(result["ok"])
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].started)
        self.assertTrue(seen[0].stopped)
        self.assertEqual(seen[0].kwargs["category"], "transplant")
        self.assertEqual(result["details"]["highlight"]["code"], "DRY_RUN")
        self.assertEqual(world.taps, [])

    def test_default_recorder_dry_run_does_not_popen(self):
        world = World()
        called = []

        def popen_fn(argv):
            called.append(list(argv))
            raise AssertionError("dry-run 不应拉起 screenrecord")

        def factory(**kwargs):
            return highlight_recorder.HighlightRecorder(
                popen_fn=popen_fn,
                runner=lambda *args, **kw: called.append(args) or (_ for _ in ()).throw(
                    AssertionError("dry-run 不应跑 adb")
                ),
                **kwargs,
            )

        runner = _runner(world, record_highlight=True, recorder_factory=factory)
        result = runner.run("status")
        self.assertTrue(result["ok"])
        self.assertEqual(called, [])
        self.assertEqual(result["details"]["highlight"]["code"], "DRY_RUN")

    def test_cli_json_and_state_out(self):
        world = World()
        world.add("grass1", 0, 0, [8, 50], uid="g")
        world.warehouse = {"dragonfruit": 1, "twigs": 3}

        def factory(**kwargs):
            kwargs["read_fn"] = world.read
            kwargs["tap_fn"] = world.tap
            return HD.HomeDailyRunner(**kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "snap.json")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = HD.main([
                    "--mode", "status", "--json", "--dry-run",
                    "--state-out", path, "--verbose",
                ], runner_factory=factory)
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["details"]["matrix"]["needs_fertilizer"], 1)
            self.assertTrue(os.path.isfile(path))
            self.assertEqual(world.taps, [])

    def test_bad_mode_is_rejected_by_parser(self):
        with self.assertRaises(SystemExit):
            HD.main(["--mode", "shop"])


if __name__ == "__main__":
    unittest.main()
