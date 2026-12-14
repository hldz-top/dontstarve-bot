"""离线重构回归。不点屏幕、不扫堆、不连 jev。"""
import json, os, struct, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DS_COORDS_NO_PROBE"] = "1"

import actions as A
import state as S
import policy as P
import task_planner as TP
import craft_skill as CS
import move_skill as MS


class _Coords(object):
    def __init__(self, verified=None, extra=None, w=2400, h=1080):
        self.w, self.h = w, h
        self.d = {}
        for k, flag in (verified or {}).items():
            self.d[k] = {"xf": 0.5, "yf": 0.5, "verified": bool(flag)}
        if extra:
            self.d.update(extra)

    def status(self, k):
        ent = self.d.get(k)
        if not isinstance(ent, dict) or not (("xf" in ent) or ("x" in ent)):
            return "missing"
        return "ok" if ent.get("verified") else "unverified"

    def verified(self, k):
        return self.status(k) == "ok"

    def has(self, k):
        return self.status(k) != "missing"

    def get(self, k):
        ent = self.d[k]
        return (int(round(ent["xf"] * self.w)), int(round(ent["yf"] * self.h)))


class FuseTests(unittest.TestCase):
    def test_fast_fail_does_not_discover(self):
        import gamestate_fast as GF
        calls = {"n": 0}
        saved = (GF.discover, GF._read_fast, GF._cache_load, GF._LAST_DISCOVER_TS)

        def discover():
            calls["n"] += 1
            raise RuntimeError("should not scan")

        def read_fast(c):
            raise RuntimeError("fast fail")

        def cache():
            return {"pid": 1, "player_self": "0x10", "ts": 0}

        try:
            GF.discover = discover
            GF._read_fast = read_fast
            GF._cache_load = cache
            GF._LAST_DISCOVER_TS = 0
            self.assertIsNone(GF.read_states(allow_discover=False))
            self.assertEqual(calls["n"], 0)
        finally:
            GF.discover, GF._read_fast, GF._cache_load, GF._LAST_DISCOVER_TS = saved

    def test_discover_cooldown(self):
        import gamestate_fast as GF
        calls = {"n": 0}
        saved = (GF.discover, GF._read_fast, GF._cache_load, GF._LAST_DISCOVER_TS)

        def discover():
            calls["n"] += 1
            raise RuntimeError("discover fail")

        def read_fast(c):
            raise RuntimeError("fast fail")

        def cache():
            return {"pid": 1, "player_self": "0x10", "ts": 0}

        try:
            GF.discover = discover
            GF._read_fast = read_fast
            GF._cache_load = cache
            GF._LAST_DISCOVER_TS = 0
            self.assertIsNone(GF.read_states(allow_discover=True, discover_cooldown=300))
            self.assertIsNone(GF.read_states(allow_discover=True, discover_cooldown=300))
            self.assertEqual(calls["n"], 1)
        finally:
            GF.discover, GF._read_fast, GF._cache_load, GF._LAST_DISCOVER_TS = saved

    def test_inventory_none_not_empty_dict(self):
        import gamestate_fast as GF
        saved = (GF._read_fast, GF._cache_load, GF._LAST_DISCOVER_TS)

        def read_fast(c):
            return {"health": 10, "hunger": 10, "sanity": 10, "inventory": None, "nearby": None}

        def cache():
            return {"pid": 1, "player_self": "0x10", "ts": 0}

        try:
            GF._read_fast = read_fast
            GF._cache_load = cache
            GF._LAST_DISCOVER_TS = 0
            r = GF.read_states(allow_discover=False)
            self.assertIsNotNone(r)
            self.assertIsNone(r["inventory"])
            self.assertIsNone(r["nearby"])
            self.assertNotEqual(r["inventory"], {})
        finally:
            GF._read_fast, GF._cache_load, GF._LAST_DISCOVER_TS = saved


class _FakeMeta(object):
    def type_index_of(self, name, namespace=None):
        return {"UnitManager": 11, "ZoneInfo": 22}.get(name)


class _FakeIc(object):
    """gamestate.Il2Cpp 的只内存替身：不扫堆、不调 adb。"""

    def __init__(self, instances):
        self.pid = 1
        self.meta = _FakeMeta()
        self.classes = {11: (0x7100001000, "UnitManager", ""),
                        22: (0x7100001100, "ZoneInfo", "")}
        self._insts = list(instances)

    def discover_classes(self, tis):
        pass

    def instances_multi(self, tis, limit=64, budget_mb=1000):
        return {t: (list(self._insts) if t == 11 else []) for t in tis}

    def static_fields(self, ti):
        return 0


class GamestateKlassBlockTests(unittest.TestCase):
    """冷启动 ~klass 假块回归（2026-12-14 实测 player_self=null 的根因）。"""

    KLASS = 0x7100001000

    def _patch_read_mem(self, G, table):
        saved = G.read_mem

        def fake(pid, addr, size, *a, **kw):
            return table.get(addr, b"")[:size]

        G.read_mem = fake
        self.addCleanup(setattr, G, "read_mem", saved)

    def test_is_not_klass_block(self):
        import gamestate as G
        fake = bytearray(56)
        struct.pack_into("<Q", fake, 0, self.KLASS)
        struct.pack_into("<Q", fake, 48, (~self.KLASS) & 0xFFFFFFFFFFFFFFFF)
        self.assertTrue(G._is_not_klass_block(bytes(fake)))

        real = bytearray(56)
        struct.pack_into("<Q", real, 0, self.KLASS)
        struct.pack_into("<Q", real, 48, 0x7100009000)
        self.assertFalse(G._is_not_klass_block(bytes(real)))
        # 短缓冲（读不满 56 字节）不能误判成假块
        self.assertFalse(G._is_not_klass_block(bytes(real)[:16]))

    def test_instances_multi_filters_klass_block(self):
        import gamestate as G
        base = 0x7100000000
        fake_addr, real_addr = base + 0x100, base + 0x400
        fake = bytearray(56)
        struct.pack_into("<Q", fake, 0, self.KLASS)
        struct.pack_into("<Q", fake, 48, (~self.KLASS) & 0xFFFFFFFFFFFFFFFF)
        real = bytearray(56)
        struct.pack_into("<Q", real, 0, self.KLASS)
        struct.pack_into("<Q", real, 48, 0x7100009000)
        region = bytearray(G.PAGE * 4)
        struct.pack_into("<Q", region, 0x100, self.KLASS)
        struct.pack_into("<Q", region, 0x400, self.KLASS)
        table = {base: bytes(region), fake_addr: bytes(fake), real_addr: bytes(real)}
        self._patch_read_mem(G, table)

        ic = G.Il2Cpp.__new__(G.Il2Cpp)
        ic.pid = 1
        ic.classes = {7: (self.KLASS, "UnitManager", "")}
        ic._regions = lambda kind="object": [(base, base + G.PAGE * 4, "")]

        got = ic.instances_multi([7])
        # 假块在扫描顺序里更靠前；过滤后不能提前 return 掉后面的真实例
        self.assertEqual(got[7], [real_addr])

    def test_instances_filters_klass_block(self):
        import gamestate as G
        fake_addr, real_addr = 0x7100003000, 0x7100004000
        fake = bytearray(56)
        struct.pack_into("<Q", fake, 0, self.KLASS)
        struct.pack_into("<Q", fake, 48, (~self.KLASS) & 0xFFFFFFFFFFFFFFFF)
        real = bytearray(56)
        struct.pack_into("<Q", real, 0, self.KLASS)
        struct.pack_into("<Q", real, 48, 0x7100009000)
        table = {fake_addr: bytes(fake), real_addr: bytes(real)}
        self._patch_read_mem(G, table)

        ic = G.Il2Cpp.__new__(G.Il2Cpp)
        ic.pid = 1
        ic.classes = {7: (self.KLASS, "UnitManager", "")}
        ic._scan = lambda needles, kind="object": ({0: fake_addr}, 1)
        self.assertEqual(ic.instances(7), [])
        ic._scan = lambda needles, kind="object": ({0: real_addr}, 1)
        self.assertEqual(ic.instances(7), [real_addr])

    def _read_state_memory(self, G):
        klass = self.KLASS
        inst0, inst1, self_obj = 0x7100003000, 0x7100004000, 0x7100005000
        um0 = bytearray(0x400)
        struct.pack_into("<Q", um0, 0, klass)
        struct.pack_into("<i", um0, 84, -1275068299)   # 假块/残片上的脏值
        um1 = bytearray(0x400)
        struct.pack_into("<Q", um1, 0, klass)
        struct.pack_into("<Q", um1, G.P_SELF, self_obj)
        struct.pack_into("<i", um1, 84, 42)
        struct.pack_into("<i", um1, 104, 7)
        ps = bytearray(0x400)
        struct.pack_into("<i", ps, G.F_HP, 140)
        struct.pack_into("<i", ps, G.F_HUNGER, 160)
        struct.pack_into("<i", ps, G.F_SANITY, 140)
        mem = {inst0: bytes(um0), inst1: bytes(um1), self_obj: bytes(ps)}
        return mem, inst0, inst1, self_obj

    def test_read_state_picks_instance_with_self(self):
        import gamestate as G
        mem, inst0, inst1, self_obj = self._read_state_memory(G)
        self._patch_read_mem(G, mem)
        st = G.read_state(_FakeIc([inst0, inst1]))
        self.assertEqual(st["unit_manager_instances"], 2)
        self.assertEqual(st["unit_manager_addr"], hex(inst1))
        self.assertEqual(st["player_self_addr"], hex(self_obj))
        self.assertEqual(st["health"], 140)
        self.assertEqual(st["hunger"], 160)
        self.assertEqual(st["sanity"], 140)
        self.assertEqual(st["user_obj_id"], 42)
        self.assertEqual(st["current_unit_id"], 7)

    def test_read_state_falls_back_to_first_instance(self):
        import gamestate as G
        mem, inst0, _inst1, _self_obj = self._read_state_memory(G)
        self._patch_read_mem(G, mem)
        st = G.read_state(_FakeIc([inst0]))
        self.assertEqual(st["unit_manager_addr"], hex(inst0))
        self.assertNotIn("player_self_addr", st)


class ActionStateTests(unittest.TestCase):
    def tearDown(self):
        A.clear_state_provider()

    def test_panels_slim_and_gates(self):
        self.assertNotIn("craft_flower", A.PANELS)
        self.assertNotIn("craft_plant", A.PANELS)
        self.assertNotIn("craft_dress", A.PANELS)
        self.assertIn("placing", A.PANELS)
        self.assertIn(None, A.PANELS)
        names = set(A.ACTION_NAMES)
        for gone in ("craft_tab_flower", "craft_cat_plant", "craft_slot_1", "craft_confirm"):
            self.assertNotIn(gone, names)
        self.assertIn("place_confirm", names)
        self.assertIn("place_cancel", names)
        self.assertIn("craft_slot_6", A.FORBIDDEN_COORDS)
        sub = A.SPEC_BY_NAME["submit_material"]
        self.assertFalse(sub.get("exec_enabled", True))
        self.assertEqual(A.close_action_for(None), None)
        self.assertEqual(A.close_action_for("tutorial"), "close_panel_inset")
        self.assertEqual(A.close_action_for("placing"), "place_cancel")
        self.assertEqual(A.close_action_for("dialog"), "confirm_ok")
        self.assertEqual(A.close_action_for("craft"), "close_panel")
        stack = ["placing"]
        A.apply_effect(stack, A.SPEC_BY_NAME["place_cancel"]["effect"])
        self.assertEqual(stack, [])

    def test_reconcile_panel(self):
        class Log(object):
            def since(self, t):
                return []
        coords = _Coords({"btn_guide": True})
        acts, _ = A.build_actions(coords, Log())
        sb = S.StateBuilder(Log(), coords, acts)
        sb.panel_stack = ["tutorial"]
        sb.panel = "tutorial"
        self.assertTrue(sb.reconcile_panel(True))
        self.assertEqual(sb.panel_stack, [])
        self.assertIsNone(sb.panel)
        self.assertTrue(sb.panel_reconciled)
        sb.panel_stack = ["bag"]
        sb.panel = "bag"
        self.assertFalse(sb.reconcile_panel(False))
        self.assertEqual(sb.panel_stack, ["bag"])

    def test_snapshot_passes_inventory(self):
        class Log(object):
            def since(self, t):
                return []
        coords = _Coords()
        acts, _ = A.build_actions(coords, Log())
        sb = S.StateBuilder(Log(), coords, acts)
        sb.il2cpp = {"hp": 1, "inventory": None, "nearby": [{"prefab": "flower", "x": 1, "z": 2, "dist": 3}]}
        snap = sb.snapshot()
        self.assertIsNone(snap["inventory"])
        self.assertEqual(snap["nearby"][0]["prefab"], "flower")
        self.assertIsNone(snap["il2cpp"]["inventory"])


class CraftMoveTests(unittest.TestCase):
    def _ready_search(self):
        return _Coords({k: True for k in CS.SEARCH_KEYS})

    def test_unverified_search_blocked(self):
        sk = CS.CraftSkill(_Coords(), lambda n: {"ok": True})
        ok, reason = sk.check_ready("search")
        self.assertFalse(ok)
        self.assertIn("未验证", reason)
        r = sk.execute("flowerhat", "花环")
        self.assertFalse(r["ok"])

    def test_search_flow_and_building(self):
        calls = []

        def run_action(name):
            calls.append(("action", name))
            return {"ok": True}

        def tap(key):
            calls.append(("tap", key))
            return {"ok": True}

        def text(s):
            calls.append(("text", s))
            return {"ok": True}

        def confirm():
            calls.append(("confirm",))
            return {"ok": True, "state": "enabled"}

        sk = CS.CraftSkill(self._ready_search(), run_action, confirm_tap_fn=confirm,
                           text_input_fn=text, tap_fn=tap)
        r = sk.execute("flowerhat", "花环", is_building=CS.is_building_recipe("flowerhat"))
        self.assertTrue(r["ok"])
        self.assertEqual(r["next_panel"], "craft")
        self.assertFalse(r["needs_place"])
        self.assertIn(("text", "花环"), calls)
        self.assertIn(("confirm",), calls)
        self.assertFalse(CS.is_building_recipe("flowerhat"))
        self.assertTrue(CS.is_building_recipe("campfire"))
        self.assertTrue(CS.is_building_recipe("researchlab"))
        for name in ("campfire", "researchlab"):
            calls.clear()
            r = sk.execute(name, name, is_building=CS.is_building_recipe(name))
            self.assertTrue(r["ok"], name)
            self.assertEqual(r["next_panel"], "placing")
            self.assertTrue(r["needs_place"])

    def test_gray_confirm(self):
        sk = CS.CraftSkill(
            self._ready_search(), lambda n: {"ok": True},
            confirm_tap_fn=lambda: {"ok": False, "state": "disabled"},
            text_input_fn=lambda s: {"ok": True}, tap_fn=lambda k: {"ok": True},
        )
        r = sk.execute("flowerhat", "花环")
        self.assertFalse(r["ok"])
        self.assertIn("材料不足", r["reason"])

    def test_slot6_refused(self):
        coords = _Coords({
            "craft_tab_flower": True, "craft_cat_plant": True, "craft_slot_6": True,
        })
        sk = CS.CraftSkill(coords, lambda n: {"ok": True}, tap_fn=lambda k: {"ok": True})
        ok, reason = sk.check_ready("category", slot_key="craft_slot_6",
                                    tab_key="craft_tab_flower", cat_key="craft_cat_plant")
        self.assertFalse(ok)
        self.assertIn("craft_slot_6", reason)
        r = sk.execute("x", "x", strategy="category", slot_key="craft_slot_6",
                       tab_key="craft_tab_flower", cat_key="craft_cat_plant")
        self.assertFalse(r["ok"])

    def test_move_blocked_and_vector(self):
        raw = _Coords()
        raw.d["joystick_center"] = {"xf": 0.15, "yf": 0.75, "radius_f": 0.08, "verified": False}
        ms = MS.MoveSkill(raw)
        ok, reason = ms.check_ready()
        self.assertFalse(ok)
        self.assertIn("未验证", reason)
        r = ms.move_toward((0, 0), (10, 0))
        self.assertFalse(r["ok"])
        self.assertFalse(r["arrived"])

        raw.d["joystick_center"]["verified"] = True
        ms = MS.MoveSkill(raw, swipe_fn=lambda *a: None)
        arrived = ms.move_toward((0, 0), (1.0, 0.0), arrive_dist=1.8)
        self.assertTrue(arrived["ok"] and arrived["arrived"])
        self.assertLessEqual(arrived["dist"], 1.8)
        right = ms.compute_swipe((0, 0), (3, 0), invert_z=True)
        self.assertGreater(right["dir"][0], 0.9)
        self.assertAlmostEqual(right["dir"][1], 0.0, places=3)
        up = ms.compute_swipe((0, 0), (0, 4), invert_z=True)
        # 世界 +Z，invert_z 后屏幕 Y 为负（摇杆上推）
        self.assertLess(up["dir"][1], -0.9)
        far = ms.move_toward((0, 0), (10, 0), arrive_dist=1.8, dry_run=True)
        self.assertTrue(far["ok"] and not far["arrived"])
        self.assertGreater(far["dist"], 1.8)


class PlannerTests(unittest.TestCase):
    def test_unknown_inventory_no_contradiction(self):
        rows = TP.candidates(max_n=99)
        self.assertTrue(rows)
        for c in rows:
            self.assertTrue(c.get("material_unknown"), c["skill"])
            self.assertFalse(c.get("executable") and c.get("blocked"), c)

    def test_petals_and_calibration(self):
        short = TP.candidates(inventory={"petals": 5}, max_n=99)
        flower = [c for c in short if "花环" in c["skill"] and any(
            s == "interact" or s == "chop" for s in c["steps"])]
        self.assertTrue(flower, [c["skill"] for c in short if "花环" in c["skill"]])
        self.assertTrue(any(c.get("executable") and not c.get("blocked") for c in flower))

        # 制作闸门 = 「页→行→建造」路径 或 搜索路径 二者之一已验证。
        # 2026-12-01 起页路径已验证（花环/火炬实测），所以材料齐了就该放行。
        full = TP.candidates(inventory={"petals": 12}, max_n=99)
        craftable = [c for c in full if c.get("task") == "制作花环" and c.get("group") != "备料"]
        self.assertTrue(craftable)
        self.assertTrue(any(c["executable"] and not c.get("blocked") for c in craftable),
                        [c.get("blocked") for c in craftable])

        # 把两条路都弄成不可用，才应该被拦
        with open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8") as handle:
            table_no = json.load(handle)
        for k in list(TP.PAGE_KEYS) + list(CS.SEARCH_KEYS):
            table_no[k] = dict(table_no.get(k) or {}, xf=0.5, yf=0.5, verified=False)
        stopped = TP.candidates(inventory={"petals": 12}, coords=table_no, max_n=99)
        blocked = [c for c in stopped if c.get("task") == "制作花环" and c.get("group") != "备料"]
        self.assertTrue(blocked)
        self.assertTrue(all((not c["executable"]) and c.get("blocked") for c in blocked))
        self.assertTrue(any("未验证" in (c.get("blocked") or "") for c in blocked))

        with open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8") as handle:
            table = json.load(handle)
        for k in CS.SEARCH_KEYS:
            table[k] = dict(table.get(k) or {}, xf=0.5, yf=0.5, verified=True)
        ready = TP.candidates(inventory={"petals": 12}, coords=table, max_n=99)
        crafted = [c for c in ready if any(
            isinstance(s, dict) and s.get("op") == "craft" and s.get("recipe") == "flowerhat"
            for s in c["steps"])]
        self.assertTrue(crafted)
        self.assertTrue(crafted[0]["executable"])
        self.assertIsNone(crafted[0]["blocked"])
        step = next(s for s in crafted[0]["steps"] if isinstance(s, dict))
        self.assertFalse(step["building"])

    def test_nearby_inserts_move(self):
        rows = TP.candidates(
            inventory={"petals": 3},
            nearby=[{"prefab": "flower", "x": 4.0, "z": 1.5, "dist": 2.2}],
            max_n=99,
        )
        hit = None
        for c in rows:
            if "花环" not in c["skill"]:
                continue
            ops = [s.get("op") if isinstance(s, dict) else s for s in c["steps"]]
            if "move_to" in ops and ("interact" in ops or "chop" in ops):
                hit = c
                break
        self.assertIsNotNone(hit)
        kinds = [s.get("op") if isinstance(s, dict) else s for s in hit["steps"]]
        self.assertLess(kinds.index("move_to"), kinds.index("interact"))
        mv = next(s for s in hit["steps"] if isinstance(s, dict) and s.get("op") == "move_to")
        self.assertEqual(mv["target"], "flower")
        self.assertEqual(mv["pos"][0], 4.0)

    def test_sort_must_before_generic(self):
        # 必做自身可执行时，必须排在通用前，且不会被挤出 max_n=8
        with open(os.path.join(ROOT, "config", "coords.json"), encoding="utf-8") as handle:
            table = json.load(handle)
        for k in CS.SEARCH_KEYS:
            table[k] = dict(table.get(k) or {}, xf=0.5, yf=0.5, verified=True)
        inv = {k: 999 for k in (
            "petals", "twigs", "flint", "log", "cutgrass", "rocks", "goldnugget",
            "carrot", "butterflywings", "flower",
        )}
        rows = TP.candidates(inventory=inv, coords=table, max_n=8)
        wide = TP.candidates(inventory=inv, coords=table, max_n=99)
        must_ok = [c["skill"] for c in wide if c.get("group") == "沙盒必做" and c.get("executable")]
        self.assertTrue(must_ok)
        self.assertLessEqual(len(must_ok), 8)
        got = [c["skill"] for c in rows]
        for name in must_ok:
            self.assertIn(name, got)
        gen_i = [i for i, c in enumerate(rows) if c.get("group") == "通用"]
        must_i = [i for i, c in enumerate(rows) if c.get("group") == "沙盒必做" and c.get("executable")]
        self.assertTrue(must_i)
        if gen_i:
            self.assertLess(max(must_i), min(gen_i))
        self.assertLessEqual(sum(1 for c in rows if c.get("group") == "通用"), 2)
        self.assertLessEqual(sum(1 for c in wide if c.get("group") == "通用"), 2)

    def test_planner_never_starves_executable_skills(self):
        rows = TP.candidates(max_n=8)
        execs = [c for c in rows if c.get("executable")]
        blocked = [c for c in rows if not c.get("executable")]
        prep = [c for c in execs if c.get("group") == "备料"]
        self.assertTrue(prep, [c["skill"] for c in rows])
        self.assertGreater(len(execs), 1)
        self.assertLess(len(blocked), 7)
        seen_generic = False
        for c in rows:
            if c.get("group") == "通用":
                seen_generic = True
            elif c.get("executable") and seen_generic and c.get("group") in ("沙盒必做", "推荐选做", "备料"):
                self.fail("可执行技能排到了通用后面: %s" % c["skill"])
        self.assertLessEqual(sum(1 for c in rows if c.get("group") == "通用"), 2)
        only = TP.candidates(max_n=8, runnable_only=True)
        self.assertTrue(only)
        self.assertTrue(all(c.get("executable") and not c.get("blocked") for c in only))


class ReviewFixTests(unittest.TestCase):
    def tearDown(self):
        A.clear_state_provider()

    def test_note_effect_idempotent_across_snapshots(self):
        class Log(object):
            def since(self, t):
                return []
        coords = _Coords({"btn_guide": True})
        acts, _ = A.build_actions(coords, Log())
        sb = S.StateBuilder(Log(), coords, acts)
        sb.note_effect("placing")
        for _ in range(3):
            snap = sb.snapshot()
            self.assertEqual(snap["panel"], "placing")
            self.assertEqual(sb.panel, "placing")
        self.assertTrue(sb.reconcile_panel(True))
        self.assertIsNone(sb.panel)
        self.assertEqual(sb.panel_stack, [])
        self.assertIsNone(sb.snapshot()["panel"])

    def test_craft_aborts_on_open_fail_and_reports_craft_panel(self):
        counts = {"tap": 0, "text": 0, "confirm": 0}

        def tap(k):
            counts["tap"] += 1
            return {"ok": True}

        def text(s):
            counts["text"] += 1
            return {"ok": True}

        def confirm():
            counts["confirm"] += 1
            return {"ok": True, "state": "enabled"}

        sk = CS.CraftSkill(
            _Coords({k: True for k in CS.SEARCH_KEYS}),
            lambda n: {"ok": False, "err": "打不开制作面板"},
            confirm_tap_fn=confirm, text_input_fn=text, tap_fn=tap,
        )
        r = sk.execute("flowerhat", "花环")
        self.assertFalse(r["ok"])
        self.assertEqual(counts, {"tap": 0, "text": 0, "confirm": 0})

        sk2 = CS.CraftSkill(
            _Coords({k: True for k in CS.SEARCH_KEYS}),
            lambda n: {"ok": True},
            confirm_tap_fn=lambda: {"ok": False, "state": "disabled"},
            text_input_fn=lambda s: {"ok": True},
            tap_fn=lambda k: {"ok": True},
        )
        r2 = sk2.execute("flowerhat", "花环")
        self.assertFalse(r2["ok"])
        self.assertEqual(r2.get("next_panel"), "craft")


class PolicyLoopTests(unittest.TestCase):
    def test_action_desc_identity_and_state_text(self):
        self.assertIs(P.ACTION_DESC, A.ACTION_DESC)
        unknown = P._state_text({"scene": "game", "panel": None, "il2cpp": {},
                                 "actions": [], "history": [], "inventory": None, "nearby": None})
        self.assertIn("背包=未知", unknown)
        self.assertIn("附近=未知", unknown)
        known = P._state_text({
            "scene": "game", "panel": None, "il2cpp": {},
            "actions": [], "history": [],
            "inventory": {"petals": 12, "log": 3},
            "nearby": [
                {"prefab": "flower", "x": 1, "z": 2, "dist": 1.2},
                {"prefab": "rock1", "x": 9, "z": 9, "dist": 8},
            ],
        })
        self.assertIn("petals×12", known)
        self.assertIn("flower@1.2", known)
        self.assertNotIn("背包=未知", known)

    def test_tutorial_close_and_dry_run(self):
        import loop
        steps = loop.close_before("tutorial", ["interact"])
        self.assertEqual(steps[0], "close_panel_inset")
        self.assertNotEqual(steps[0], "close_panel")
        self.assertEqual(loop.close_before("craft", ["open_guide"])[0], "close_panel")
        self.assertEqual(loop.close_before(None, ["interact"]), ["interact"])

        import subprocess
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, "ts", "loop.py"), "--dry-run", "--ticks", "6"],
            cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20,
        )
        self.assertEqual(r.returncode, 0, r.stderr[-500:] + r.stdout[-500:])
        self.assertNotIn("Traceback", r.stderr)

    def test_dry_run_without_adb_exits_zero(self):
        """ADB 指到不存在的路径也要能干跑：离线 CI 没有 Android SDK。"""
        import subprocess
        env = dict(os.environ)
        env["ADB"] = "/nonexistent/adb"
        env["DS_COORDS_NO_PROBE"] = "1"
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, "ts", "loop.py"),
             "--dry-run", "--ticks", "2"],
            cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30, env=env,
        )
        self.assertEqual(r.returncode, 0, r.stderr[-500:] + r.stdout[-500:])
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn("FileNotFoundError", r.stderr)


class SettleTests(unittest.TestCase):
    """进世界清弹层：能关就关，关不掉必须停手，判不了不许装懂。"""

    @staticmethod
    def _coords():
        return _Coords({"panel_close": True, "panel_close_inset": True})

    def _run(self, seq, taps_out=None, rounds=None):
        import settle as ST
        seq = list(seq)
        calls = {"n": 0}
        saved = ST._grab_and_detect

        def fake():
            i = min(calls["n"], len(seq) - 1)
            calls["n"] += 1
            v = seq[i]
            return ({"in_world": v, "scores": {}} if v is not None
                    else {"in_world": None, "scores": {}, "err": "模板未加载"}), None

        def tap(key):
            if taps_out is not None:
                taps_out.append(key)

        try:
            ST._grab_and_detect = fake
            return ST.settle(self._coords(), tap, rounds=rounds, wait_polls=(0.0,),
                             pause=0.0)
        finally:
            ST._grab_and_detect = saved

    def test_clean_screen_taps_nothing(self):
        taps = []
        r = self._run([True], taps)
        self.assertTrue(r["ok"])
        self.assertEqual(r["phase"], "clean")
        self.assertEqual(taps, [])

    def test_taps_close_then_stops_when_clean(self):
        taps = []
        # 等待阶段 False，点一次后变 True
        r = self._run([False, True], taps)
        self.assertTrue(r["ok"])
        self.assertEqual(r["phase"], "closed")
        self.assertEqual(taps, ["panel_close"])

    def test_gives_up_instead_of_tapping_forever(self):
        taps = []
        r = self._run([False, False, False, False], taps)
        self.assertFalse(r["ok"], "关不掉必须报失败，让调用方空转")
        self.assertEqual(r["phase"], "still-covered")
        self.assertEqual(taps, ["panel_close", "panel_close_inset"])

    def test_unknown_is_not_false(self):
        """判不了 ≠ 不在世界。否则模板缺失时登录后被永久卡住。"""
        r = self._run([None])
        self.assertIsNone(r["ok"])
        self.assertEqual(r["phase"], "unknown")

    def test_hud_detect_says_unknown_without_templates(self):
        import hud_locator as H
        loc = H.HudLocator()
        loc._tpl = {}
        r = loc.detect_world_hud(img=None)
        self.assertIsNone(r["in_world"], "模板没加载时不许返回 False")
        self.assertIn("err", r)


class ThreatTests(unittest.TestCase):
    """躲避怪物：威胁识别与撤离方向。"""

    NEAR = [
        {"cls": "UnitCreature", "prefab": "hounds", "x": 10, "z": 10, "dist": 3.0, "id": 1},
        {"cls": "UnitCreature", "prefab": "crow", "x": 0, "z": 0, "dist": 12.0, "id": 2},
        {"cls": "UnitItem", "prefab": "log", "x": 1, "z": 1, "dist": 1.0},
    ]

    def test_filters_by_radius_and_class(self):
        import threat as T
        got = T.dangers(self.NEAR)
        self.assertEqual([r["prefab"] for r in got], ["hounds"])  # 远处的 crow 不算

    def test_flee_direction_is_away(self):
        import threat as T
        t = T.flee_target([0, 0, 0], {"x": 10.0, "z": 10.0})
        self.assertLess(t[0], 0)
        self.assertLess(t[2], 0)
        self.assertAlmostEqual((t[0] ** 2 + t[2] ** 2) ** 0.5, T.FLEE_DISTANCE, places=3)

    def test_should_flee_thresholds(self):
        import threat as T
        self.assertFalse(T.should_flee({"health": 140}, self.NEAR)[0])
        self.assertTrue(T.should_flee({"health": 40}, self.NEAR)[0])
        two = [self.NEAR[0], dict(self.NEAR[0], id=9, dist=4.0)]
        self.assertTrue(T.should_flee({"health": 140}, two)[0])
        self.assertFalse(T.should_flee({"health": 140}, [])[0])

    def test_no_threat_no_action(self):
        import threat as T
        self.assertFalse(T.dangers([])[:])
        self.assertEqual(T.should_flee({"health": 140}, []), (False, None))


class SafeguardTests(unittest.TestCase):
    """常驻守卫：血量/理智/饥饿/怪物触发撤离。"""

    def test_low_hp_triggers(self):
        import safeguard
        need, why = safeguard.needs_escape({"health": 40})
        self.assertTrue(need)
        self.assertIn("血量", why)

    def test_low_sanity_and_hunger(self):
        import safeguard
        self.assertTrue(safeguard.needs_escape({"health": 140, "sanity": 30})[0])
        self.assertTrue(safeguard.needs_escape({"health": 140, "hunger": 20})[0])

    def test_monster_nearby_triggers(self):
        import safeguard
        near = [{"cls": "UnitCreature", "prefab": "hounds", "x": 1, "z": 1, "dist": 1.5, "id": 1}]
        need, why = safeguard.needs_escape({"health": 140}, near)
        self.assertTrue(need)

    def test_healthy_quiet_is_fine(self):
        import safeguard
        self.assertEqual(
            safeguard.needs_escape({"health": 140, "sanity": 140, "hunger": 160}, []),
            (False, None))


class ClockTests(unittest.TestCase):
    """昼夜轮盘：颜色分类要分对。"""

    def test_classify_colors(self):
        import clock
        self.assertEqual(clock._classify_rgb(196, 167, 66), clock.DAY)     # 黄
        self.assertEqual(clock._classify_rgb(150, 80, 70), clock.DUSK)     # 红褐
        self.assertEqual(clock._classify_rgb(55, 61, 81), clock.NIGHT)     # 深蓝
        self.assertEqual(clock._classify_rgb(20, 20, 22), clock.NIGHT)     # 黑

    def test_phase_rejects_blank(self):
        import numpy as np, clock
        blank = np.zeros((1080, 2400, 3), dtype=np.uint8)
        ph, col, ok = clock.phase(blank)
        self.assertTrue(ok) if ok else None      # 空白图至少不报错
        self.assertIn(ph, (clock.NIGHT, clock.UNKNOWN))

    def test_tracker_rejects_blip(self):
        """历史回放：t=29..30 那 2 次极暗不该让时段翻成夜晚。"""
        import clock
        tr = clock.Tracker(need=3)
        seq = ["day"] * 29 + ["night"] * 2 + ["day"] * 15
        out = [tr.update(p) for p in seq]
        self.assertNotIn("night", out[:46], "2 次抖动被当成了夜晚")
        self.assertEqual(out[45], "day")

    def test_tracker_commits_real_change(self):
        import clock
        tr = clock.Tracker(need=3)
        for _ in range(5):
            tr.update("day")
        for i in range(3):
            r = tr.update("night")
        self.assertEqual(r, "night")
        self.assertEqual(tr.cur, "night")

    def test_no_dial_means_unknown(self):
        """家园没有轮盘 → 不许用亮度猜（用户反馈：家园夜里不暗、洞穴白天也暗）。"""
        import nightwatch as N
        import numpy as np
        N.reset_tracker()
        dark = np.zeros((1080, 2400, 3), dtype=np.uint8)   # 没有轮盘的纯黑图
        self.assertIsNone(N.time_state(dark))
        self.assertFalse(N.is_night(dark))                 # 未知不当作夜晚


class TravelTests(unittest.TestCase):
    """游戏自带寻路封装：定位键语义要对。"""

    def test_locators_defined(self):
        import travel as T
        for k in ("gate", "storage", "wardrobe"):
            self.assertIn(k, T.LOCATORS)
            self.assertEqual(len(T.LOCATORS[k]), 2)

    def test_gate_is_panel_not_travel(self):
        import travel as T
        self.assertNotIn("gate", T.TRAVEL_KEYS)      # 家园之门是开面板
        self.assertIn("wardrobe", T.TRAVEL_KEYS)     # 建筑才会弹寻路

    def test_travel_dry_does_not_tap(self):
        import travel as T
        taps = []
        r = T.travel(lambda x, y: taps.append((x, y)), "gate")
        # gate 分支会点 地图 + 定位键 两次，然后不发前往
        self.assertEqual(len(taps), 2, taps)
        self.assertTrue(r.get("panel"))


class NavigationTests(unittest.TestCase):
    """寻路绕障：卡住要能侧移绕过去，不能原地来回摆。"""

    class _C:
        w = 2400
        h = 1080
        def get(self, k):
            return (400, 800)
        def status(self, k):
            return "ok"

    def _run(self, wall_lo, wall_hi, target=(10.0, 0.0, 0.0), max_steps=40):
        import math
        import move_skill as MS
        pos = [0.0, 0.0, 0.0]

        def blocked(x, z):
            return x >= 1.5 and wall_lo <= z <= wall_hi

        def swipe(start, end, dur):
            dx, dz = end[0] - start[0], -(end[1] - start[1])
            n = math.hypot(dx, dz) or 1
            step = 2.4
            nx, nz = pos[0] + dx / n * step, pos[2] + dz / n * step
            if blocked(nx, nz):
                nx = pos[0]
            pos[0], pos[2] = nx, nz

        ms = MS.MoveSkill(self._C(), swipe_fn=swipe)
        r = ms.walk_to(lambda: list(pos), list(target),
                       arrive_dist=1.0, max_steps=max_steps)
        return r, pos

    def test_detours_around_wall(self):
        r, pos = self._run(-3.0, 3.0)
        self.assertTrue(r["ok"], r)
        self.assertGreaterEqual(r.get("detours", 0), 1)
        self.assertLess(r["dist"], 1.0)

    def test_open_field_walks_straight(self):
        r, pos = self._run(-50.0, -49.0)     # 墙在很远处，等于没障碍
        self.assertTrue(r["ok"])
        self.assertEqual(r.get("detours", 0), 0)


class ProsperityTests(unittest.TestCase):
    """修建筑涨繁荣度：目标挑选逻辑。"""

    def test_find_ruins_sorted_and_filtered(self):
        import prosperity as P
        fake = [
            {"cls": "UnitHome", "prefab": "homenew_pillar_ruins", "x": -4.5, "z": 18.0, "dist": 24.2},
            {"cls": "UnitHome", "prefab": "broken_wardrobe", "x": 1.0, "z": 2.0, "dist": 3.1},
            {"cls": "UnitItem", "prefab": "log", "dist": 1.0},
            {"cls": "UnitItem", "prefab": "homenew_sign_ruins", "x": 18, "z": 11.5, "dist": 21.3},
            {"cls": "UnitCreature", "prefab": "broken_thing", "dist": 0.5},
        ]
        got = P.find_ruins(fake)
        self.assertEqual([r["prefab"] for r in got],
                         ["broken_wardrobe", "homenew_sign_ruins", "homenew_pillar_ruins"])
        # 非 UnitHome/UnitItem 的破损物不算（可能是怪）
        self.assertNotIn("broken_thing", [r["prefab"] for r in got])

    def test_find_ruins_empty(self):
        import prosperity as P
        self.assertEqual(P.find_ruins([{"cls": "UnitItem", "prefab": "log", "dist": 1}]), [])
        self.assertEqual(P.find_ruins(None), [])


class WorldGateTests(unittest.TestCase):
    """标题页/登录页不许动作，以及登录后地址失效必须能自愈。

    背景（2026-12-01 实测，pid 10935 停在标题页）：
      hp/hunger/sanity 读出来还是 140/160/140，与真实世界内完全相同 —— 是上次会话
      角色销毁后的残留内存。旧代码把它当活体证据，于是"不在世界"也能读出"已接通"。
      判据改成 position + user_obj_id 之后才分得开。
    """

    @staticmethod
    def _sb(coords=None):
        class Log(object):
            def since(self, t):
                return []
        allkeys = sorted({k for sp in A.SPECS for k in sp.get("keys", ())})
        coords = coords or _Coords({k: True for k in allkeys})
        acts, _ = A.build_actions(coords, Log())
        return S.StateBuilder(Log(), coords, acts)

    def test_map_state_no_position_is_none_not_origin(self):
        import loop
        m = loop._map_state({"health": 140, "hunger": 160, "sanity": 140,
                             "in_world": False})
        self.assertIsNone(m["px"])
        self.assertIsNone(m["py"])
        m2 = loop._map_state({"position": [1.617, 0.0, 5.651], "in_world": True})
        self.assertAlmostEqual(m2["px"], 1.617)
        self.assertAlmostEqual(m2["py"], 5.651)

    def test_offworld_blocks_everything_but_idle(self):
        sb = self._sb()
        sb.in_world = False
        snap = sb.snapshot()
        allowed = [n for n, ok in zip(snap["actions"], snap["mask"]) if ok]
        self.assertEqual(allowed, ["idle"])
        self.assertIn("不在世界", snap["mask_reason"].get("open_guide", ""))

    def test_unknown_world_does_not_block(self):
        """in_world 未知（没算过）时不许拦：否则离线单测和首帧全成了死锁。"""
        sb = self._sb()
        sb.in_world = None
        snap = sb.snapshot()
        self.assertIsNone(snap["in_world"])
        self.assertGreater(sum(snap["mask"]), 1)

    def test_acquire_healthy_path_touches_nothing_extra(self):
        """健康态（在世界）：不许抓屏、不许重扫 —— 这是 99% 的 tick 走的路。"""
        import loop

        class FakeGS(object):
            def __init__(self):
                self.calls = []

            def read_states(self, allow_discover=False, **kw):
                self.calls.append(bool(allow_discover))
                return {"health": 140, "user_obj_id": 192, "in_world": True,
                        "position": [3.5, 0.0, -1.25]}

        gs = FakeGS()
        hud_hit = {"n": 0}
        saved = loop._hud_in_world

        def boom(every=10.0):
            hud_hit["n"] += 1
            return True

        try:
            loop._hud_in_world = boom
            mapped, iw, how = loop._acquire(gs)
        finally:
            loop._hud_in_world = saved
        self.assertTrue(iw)
        self.assertEqual(how, "mem")
        self.assertEqual(hud_hit["n"], 0, "在世界时不该抓屏")
        self.assertEqual(gs.calls, [False], "在世界时不该重扫")
        self.assertAlmostEqual(mapped["px"], 3.5)
        self.assertAlmostEqual(mapped["py"], -1.25)

    def test_acquire_never_scans_at_title_screen(self):
        """内存说不在世界、画面也不在世界 → 一次堆扫都不许发。"""
        import loop

        class FakeGS(object):
            def __init__(self):
                self.calls = []

            def read_states(self, allow_discover=False, **kw):
                self.calls.append(bool(allow_discover))
                return None

        gs = FakeGS()
        saved = loop._hud_in_world
        try:
            loop._hud_in_world = lambda every=10.0: False
            mapped, iw, how = loop._acquire(gs)
        finally:
            loop._hud_in_world = saved
        self.assertFalse(iw)
        self.assertEqual(how, "hud")
        self.assertEqual(gs.calls, [False])      # 只有快读，没有 allow_discover=True

    def test_acquire_rescans_when_screen_says_in_world(self):
        """重登后 player_self 失效：内存说不在世界、画面在世界 → 必须重扫一次自愈。"""
        import loop

        class FakeGS(object):
            def __init__(self):
                self.calls = []

            def read_states(self, allow_discover=False, **kw):
                self.calls.append(bool(allow_discover))
                if allow_discover:
                    return {"health": 140, "user_obj_id": 192, "in_world": True,
                            "position": [1.0, 0.0, 2.0]}
                # 旧地址：没有 position，in_world=False
                return {"health": 140, "user_obj_id": 0, "in_world": False}

        gs = FakeGS()
        saved = loop._hud_in_world
        try:
            loop._hud_in_world = lambda every=10.0: True
            mapped, iw, how = loop._acquire(gs)
        finally:
            loop._hud_in_world = saved
        self.assertTrue(iw, "重扫后应当回到在世界状态")
        self.assertEqual(how, "rediscover")
        self.assertEqual(gs.calls, [False, True])
        self.assertAlmostEqual(mapped["px"], 1.0)

    def test_snapshot_survives_unknown_position(self):
        """坐标读不出（px=None）时 snapshot 不许炸，向量里编码成 -1。"""
        sb = self._sb()
        sb.in_world = True
        sb.il2cpp = {"hp": 140, "hunger": 160, "sanity": 140,
                     "px": None, "py": None, "inventory": None, "nearby": None}
        snap = sb.snapshot()
        self.assertEqual(len(snap["vector"]), S.vector_layout(len(snap["actions"]))[1])
        seg = dict((n, (i, ln)) for n, i, ln in S.vector_layout(len(snap["actions"]))[0])
        i, ln = seg["il2cpp"]
        self.assertEqual(snap["vector"][i:i + ln][4:6], [-1.0, -1.0])

    def test_in_world_judgement_ignores_stale_vitals(self):
        import gamestate_fast as GF
        stale = GF._mark_in_world({"health": 140, "hunger": 160, "sanity": 140,
                                   "user_obj_id": 0})
        self.assertFalse(stale["in_world"], "残留的 140/160/140 不许当成在世界")
        live = GF._mark_in_world({"health": 140, "user_obj_id": 192,
                                  "position": [1.6, 0.0, 5.6]})
        self.assertTrue(live["in_world"])
        no_uid = GF._mark_in_world({"position": [1.6, 0.0, 5.6], "user_obj_id": 0})
        self.assertFalse(no_uid["in_world"], "未登录不该算在世界")


if __name__ == "__main__":
    unittest.main()
