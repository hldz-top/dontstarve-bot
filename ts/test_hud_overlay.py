#!/usr/bin/env python3
"""宿主机 HUD 全离线单测。不启 GUI、不碰 adb、不点模拟器。

覆盖 hud_model 只读加载/视图模型、run_brain 计划与移速字段、
compute_dock_rect 四种停靠、本地只读 HTTP 端点、模板内联 JS 语法。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DS_COORDS_NO_PROBE"] = "1"

import hud_model
import hud_overlay
import run_brain


def _write_text(path, text):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _write_json(path, payload):
    _write_text(path, json.dumps(payload, ensure_ascii=False))


def _sandbox(**over):
    snap = {
        "scene_kind": "sandbox",
        "hp": 150,
        "hunger": 150,
        "sanity": 150,
        "position": [10.0, 0.0, -4.0],
        "bag_free_slots": 9,
        "waterlines": {
            "cutgrass": {"have": 40, "low": 10, "safe": 40, "status": "FULL"},
            "twigs": {"have": 15, "low": 10, "safe": 40, "status": "SWEEP"},
            "flint": {"have": 1, "low": 3, "safe": 40, "status": "LOW"},
        },
    }
    snap.update(over)
    return snap


def _state(**over):
    state = {
        "version": 2,
        "ts": 1000.0,
        "live_ts": 1002.0,
        "cycle": 5,
        "kind": "macro",
        "done": False,
        "goal": {
            "name": "wood_2_stacks",
            "target_logs": 40,
            "batch_logs": 40,
            "deposited_logs": 20,
            "done": False,
        },
        "scene": "sandbox",
        "phase": "day",
        "clock": {
            "phase": "day",
            "pointer_deg": 90.0,
            "deg_to_night": 180.0,
            "est_secs_to_night": 240.0,
        },
        "hp": 150,
        "hunger": 150,
        "sanity": 150,
        "position": [10.0, 0.0, -4.0],
        "waterlines": {
            "cutgrass": {"have": 40, "low": 10, "safe": 40, "status": "FULL"},
            "twigs": {"have": 15, "low": 10, "safe": 40, "status": "SWEEP"},
            "flint": {"have": 1, "low": 3, "safe": 40, "status": "LOW"},
        },
        "thought": "去林区砍树",
        "source": "opencode_go",
        "stage": "harvest_forest",
        "macro": {
            "tool": "harvest_forest",
            "args": {"mode": "woodcut"},
            "stop_reason": "DONE",
            "ok": True,
            "summary": "砍倒 2 棵",
        },
        "reflex": None,
        "bag": {"log": 7},
        "warehouse_log": 13,
        "free_slots": 9,
        "stats": {
            "trees_chopped": 2,
            "stumps_dug": 1,
            "escapes": 0,
            "cortex_calls": 3,
            "reflex_interrupts": 1,
        },
        "speed_ups": 5.234,
        "plan": [],
    }
    state.update(over)
    return state


class HudModelLoadTests(unittest.TestCase):
    def test_load_state_missing_empty_corrupt_and_not_dict(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "hud_state.json")
            self.assertEqual(hud_model.load_hud_state(path), {})
            self.assertEqual(hud_model.load_hud_state(None), {})
            self.assertEqual(hud_model.load_hud_state(""), {})

            open(path, "w", encoding="utf-8").close()
            self.assertEqual(hud_model.load_hud_state(path), {})

            _write_text(path, "   \n\t\n")
            self.assertEqual(hud_model.load_hud_state(path), {})

            _write_text(path, '{"hp": 120, "goal": {"name": "wood_2_stacks"}}')
            got = hud_model.load_hud_state(path)
            self.assertEqual(got["hp"], 120)
            self.assertEqual(got["goal"]["name"], "wood_2_stacks")

            _write_text(path, '{"hp": 120, "goal": {"name"')
            self.assertEqual(hud_model.load_hud_state(path), {})

            _write_text(path, "[1, 2, 3]")
            self.assertEqual(hud_model.load_hud_state(path), {})

            _write_text(path, '"just a string"')
            self.assertEqual(hud_model.load_hud_state(path), {})

    def test_load_state_redacts_key_shapes_deeply(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "hud_state.json")
            payload = {
                "thought": "拿 oc_sk_live_abcdef 测一下",
                "bag": {"note": "ghp_deadbeef0011"},
                "nested": [{"x": "prefix ghp_abcdef suffix"}],
            }
            _write_json(path, payload)
            got = hud_model.load_hud_state(path)
            blob = json.dumps(got, ensure_ascii=False)
            self.assertNotIn("oc_sk_live_abcdef", blob)
            self.assertNotIn("ghp_deadbeef0011", blob)
            self.assertNotIn("ghp_abcdef", blob)
            self.assertIn("[REDACTED]", got["thought"])
            self.assertIn("[REDACTED]", got["bag"]["note"])
            self.assertIn("[REDACTED]", got["nested"][0]["x"])

    def test_tail_events_newest_first_limit_and_damaged_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "hud_events.jsonl")
            self.assertEqual(hud_model.tail_hud_events(path), [])
            lines = [
                json.dumps({"ts": 1, "kind": "macro"}),
                '{"ts": 2, "kind": "broken"',
                "",
                "   ",
                json.dumps({"ts": 3, "kind": "reflex"}),
                "not json",
                json.dumps({"ts": 4, "kind": "done"}),
            ]
            _write_text(path, "\n".join(lines) + "\n")
            got = hud_model.tail_hud_events(path, 2)
            self.assertEqual([row["ts"] for row in got], [4, 3])
            got_all = hud_model.tail_hud_events(path, 12)
            self.assertEqual([row["ts"] for row in got_all], [4, 3, 1])
            self.assertEqual(hud_model.tail_hud_events(path, 0), [])
            self.assertEqual(hud_model.tail_hud_events(path, -3), [])
            self.assertEqual(hud_model.tail_hud_events(None), [])

    def test_tail_events_truncated_tail_and_redaction(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "hud_events.jsonl")
            rows = [
                {"ts": index, "kind": "macro", "summary": "第 %d 条" % index}
                for index in range(1, 31)
            ]
            rows.append({"ts": 31, "kind": "macro", "summary": "ghp_should_be_gone"})
            text = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)
            # 最后一行拦腰截断，读的时候必须跳过，不能整份返回空。
            text = text[:-12]
            _write_text(path, text)
            got = hud_model.tail_hud_events(path, 3)
            self.assertEqual([row["ts"] for row in got], [30, 29, 28])

            clean_path = os.path.join(folder, "clean.jsonl")
            _write_json(clean_path, rows[-1])
            _write_text(clean_path, json.dumps(rows[-1], ensure_ascii=False) + "\n")
            got2 = hud_model.tail_hud_events(clean_path, 1)
            self.assertEqual(got2[0]["summary"], "[REDACTED]")
            self.assertNotIn("ghp_should_be_gone", json.dumps(got2))

    def test_tail_events_survives_many_corrupt_lines_at_end(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "hud_events.jsonl")
            valid = [
                json.dumps({"ts": index, "kind": "macro", "summary": str(index)})
                for index in range(1, 21)
            ]
            broken = ['{"ts": "half"'] + [
                "garbage %d" % index for index in range(30)
            ]
            _write_text(path, "\n".join(valid + broken))
            got = hud_model.tail_hud_events(path, 5)
            self.assertEqual([row["ts"] for row in got], [20, 19, 18, 17, 16])

            # 末尾没有换行、行尾是 CRLF 也要能读。
            _write_text(path, "\r\n".join(valid) + "\r\n")
            got2 = hud_model.tail_hud_events(path, 3)
            self.assertEqual([row["ts"] for row in got2], [20, 19, 18])

    def test_sanitize_text(self):
        self.assertEqual(hud_model.sanitize_text(None), "")
        self.assertEqual(hud_model.sanitize_text("正常文本"), "正常文本")
        got = hud_model.sanitize_text("oc_sk_abc123 和 ghp_def456")
        self.assertEqual(got, "[REDACTED] 和 [REDACTED]")
        self.assertEqual(hud_model.sanitize_text(123), "123")


class HudViewModelTests(unittest.TestCase):
    now = 1005.0

    def _vm(self, state, events=None, now=None):
        return hud_model.build_view_model(
            state, events or [], now=self.now if now is None else now,
        )

    def test_progress_zero_half_overflow_and_target_clamp(self):
        cases = [
            (0, 40, 0.0),
            (20, 40, 50.0),
            (45, 40, 100.0),
            (45, 400, 11.25),
        ]
        for deposited, target, expected in cases:
            goal = {"name": "wood_2_stacks", "target_logs": target, "deposited_logs": deposited}
            vm = self._vm(_state(goal=goal))
            self.assertAlmostEqual(vm["goal"]["pct"], expected, places=2)
            self.assertGreaterEqual(vm["goal"]["pct"], 0.0)
            self.assertLessEqual(vm["goal"]["pct"], 100.0)
        big = self._vm(_state(goal={"name": "wood_20_stacks", "target_logs": 400, "deposited_logs": 45}))
        self.assertEqual(big["goal"]["title_cn"], "20 组原木战役")
        self.assertEqual(big["goal"]["deposited"], 45)
        self.assertEqual(big["goal"]["target"], 400)

    def test_goal_bag_and_warehouse(self):
        vm = self._vm(_state())
        goal = vm["goal"]
        self.assertEqual(goal["title_cn"], "两堆原木战役")
        self.assertEqual(goal["bag_logs"], 7)
        self.assertEqual(goal["warehouse_log"], 13)
        self.assertEqual(goal["deposited"], 20)
        self.assertFalse(goal["done"])
        self.assertEqual(goal["name"], "wood_2_stacks")

    def test_vitals_red_lines_and_speed(self):
        vm = self._vm(_state(hp=60, hunger=25, sanity=45))
        vitals = vm["vitals"]
        self.assertTrue(vitals["hp_warn"])
        self.assertTrue(vitals["hunger_warn"])
        self.assertTrue(vitals["sanity_warn"])
        self.assertEqual(vitals["hp"], 60.0)
        self.assertEqual(vitals["speed_ups"], 5.23)
        self.assertEqual(vitals["free_slots"], 9)

        ok = self._vm(_state(hp=61, hunger=26, sanity=46))["vitals"]
        self.assertFalse(ok["hp_warn"])
        self.assertFalse(ok["hunger_warn"])
        self.assertFalse(ok["sanity_warn"])

        missing = self._vm(_state(hp=None, hunger=None, sanity=None, speed_ups=None))["vitals"]
        self.assertIsNone(missing["hp"])
        self.assertFalse(missing["hp_warn"])
        self.assertFalse(missing["hunger_warn"])
        self.assertFalse(missing["sanity_warn"])
        self.assertIsNone(missing["speed_ups"])

    def test_scene_phases_and_home_has_no_clock(self):
        mapping = {
            "day": ("白天", "day"),
            "dusk": ("黄昏", "dusk"),
            "imminent_night": ("临夜", "imminent"),
            "night": ("黑夜", "night"),
        }
        for phase, (cn, tone) in mapping.items():
            state = _state(phase=phase, clock={
                "phase": phase, "deg_to_night": 42.0, "est_secs_to_night": 56.0,
            })
            scene = self._vm(state)["scene"]
            self.assertEqual(scene["kind"], "sandbox")
            self.assertEqual(scene["label"], "沙盒")
            self.assertEqual(scene["phase"], phase)
            self.assertEqual(scene["phase_cn"], cn)
            self.assertEqual(scene["phase_tone"], tone)
            self.assertEqual(scene["deg_to_night"], 42.0)
            self.assertEqual(scene["est_secs_to_night"], 56.0)
            self.assertEqual(scene["position"], [10.0, -4.0])

        home = self._vm(_state(
            scene="home", phase=None, clock=None,
            position=[1.0, 2.0],
        ))["scene"]
        self.assertEqual(home["kind"], "home")
        self.assertEqual(home["label"], "家园")
        self.assertEqual(home["phase_cn"], "家园")
        self.assertEqual(home["phase_tone"], "home")
        self.assertIsNone(home["deg_to_night"])
        self.assertIsNone(home["est_secs_to_night"])
        self.assertEqual(home["position"], [1.0, 2.0])

    def test_waterline_three_bands_and_marks(self):
        rows = self._vm(_state())["waterlines"]
        self.assertEqual([row["key"] for row in rows], ["cutgrass", "twigs", "flint"])
        self.assertEqual([row["cn"] for row in rows], ["草", "枝", "燧"])
        self.assertEqual([row["status"] for row in rows], ["FULL", "SWEEP", "LOW"])
        self.assertEqual([row["mark"] for row in rows], ["满", "顺", "缺!"])
        self.assertEqual(rows[0]["have"], 40)
        self.assertEqual(rows[2]["low"], 3)

        defaults = self._vm(_state(waterlines={}))["waterlines"]
        self.assertEqual([row["status"] for row in defaults], ["LOW", "LOW", "LOW"])
        self.assertEqual([row["safe"] for row in defaults], [40, 40, 40])

    def test_brain_source_badge_and_reflex(self):
        vm = self._vm(_state())
        self.assertEqual(vm["brain"]["source"], "opencode_go")
        self.assertEqual(vm["brain"]["source_cn"], "大脑 OpenCode Go")
        self.assertEqual(vm["brain"]["stage_cn"], "采集林区")
        self.assertIsNone(vm["brain"]["reflex"])

        fallback = self._vm(_state(source="fallback"))["brain"]
        self.assertEqual(fallback["source_cn"], "本地兜底")

        reflex_state = _state(
            kind="reflex", source=None, stage="night_hold",
            reflex={"rule_id": "R1", "action": "prep_torch", "reason": "距夜 28°"},
        )
        reflex = self._vm(reflex_state)["brain"]
        self.assertEqual(reflex["source_cn"], "脊髓反射")
        self.assertEqual(reflex["reflex"]["rule_id"], "R1")
        self.assertEqual(reflex["reflex"]["action"], "prep_torch")
        self.assertIn("距夜", reflex["reflex"]["reason"])

    def test_plan_statuses_and_macro_fallback(self):
        state = _state(plan=[
            {"tool": "harvest_forest", "args": {}, "status": "done"},
            {"tool": "travel", "args": {"dest": "home"}, "status": "active"},
            {"tool": "home_pitstop", "args": {}, "status": "pending"},
            {"tool": "craft_gear", "args": {}, "status": "failed"},
        ])
        plan = self._vm(state)["plan"]
        self.assertEqual([row["status"] for row in plan], ["done", "active", "pending", "failed"])
        self.assertEqual(plan[0]["label"], "采集林区")
        self.assertEqual(plan[1]["label"], "赶路")

        fallback_done = self._vm(_state(plan=[], macro={
            "tool": "travel", "stop_reason": "DONE", "ok": True,
        }))["plan"]
        self.assertEqual(len(fallback_done), 1)
        self.assertEqual(fallback_done[0]["tool"], "travel")
        self.assertEqual(fallback_done[0]["status"], "done")

        fallback_active = self._vm(_state(plan=[], macro={
            "tool": "travel", "stop_reason": "REFLEX", "ok": True,
        }))["plan"]
        self.assertEqual(fallback_active[0]["status"], "active")

        no_macro = self._vm(_state(plan=[], macro=None))["plan"]
        self.assertEqual(no_macro, [])

    def test_status_active_stale_done_and_escalate(self):
        fresh = self._vm(_state(live_ts=1000.0, ts=1000.0), now=1005.0)
        self.assertTrue(fresh["active"])
        self.assertEqual(fresh["status_label"], "运行中")
        self.assertEqual(fresh["age_s"], 5.0)

        stale = self._vm(_state(live_ts=1000.0, ts=1000.0), now=1030.0)
        self.assertFalse(stale["active"])
        self.assertEqual(stale["status_label"], "引擎待命中")
        self.assertEqual(stale["age_s"], 30.0)
        self.assertGreater(stale["age_s"], 20.0)

        done = self._vm(_state(kind="done", done=True, goal={
            "name": "wood_2_stacks", "target_logs": 40, "deposited_logs": 40, "done": True,
        }))
        self.assertEqual(done["status_label"], "已完成")
        self.assertFalse(done["active"])
        self.assertTrue(done["goal"]["done"])

        escalate = self._vm(_state(kind="escalate"))
        self.assertEqual(escalate["status_label"], "已停机(异常)")
        self.assertFalse(escalate["active"])

        empty = self._vm({})
        self.assertFalse(empty["active"])
        self.assertEqual(empty["status_label"], "引擎待命中")
        self.assertIsNone(empty["age_s"])
        self.assertEqual(empty["goal"]["pct"], 0.0)

    def test_stats_defaults_and_cycle(self):
        stats = self._vm(_state())["stats"]
        self.assertEqual(stats["trees_chopped"], 2)
        self.assertEqual(stats["stumps_dug"], 1)
        self.assertEqual(stats["cortex_calls"], 3)
        self.assertEqual(stats["reflex_interrupts"], 1)
        self.assertEqual(stats["cycle"], 5)
        empty = self._vm({})["stats"]
        self.assertEqual(empty, {
            "trees_chopped": 0, "stumps_dug": 0, "escapes": 0,
            "cortex_calls": 0, "reflex_interrupts": 0, "cycle": 0,
        })

    def test_events_newest_first_tones_and_cap(self):
        events = [
            {"ts": 1004, "kind": "macro", "tool": "travel", "ok": True,
             "stop_reason": "DONE", "summary": "回家", "deposited_logs": 20},
            {"ts": 1003, "kind": "reflex", "thought": "脊髓接管",
             "reflex": {"rule_id": "R1", "action": "prep_torch", "reason": "距夜 28°"},
             "deposited_logs": 18},
            {"ts": 1002, "kind": "macro", "tool": "craft_gear", "ok": False,
             "stop_reason": "NO_TOOL", "summary": "缺树枝", "deposited_logs": 18},
            {"ts": 1001, "kind": "done", "thought": "目标已达成", "deposited_logs": 40},
            {"ts": 1000, "kind": "escalate", "thought": "连续无进展，止损", "deposited_logs": 40},
        ]
        rows = self._vm(_state(), events)["events"]
        self.assertEqual([row["tone"] for row in rows], ["ok", "reflex", "err", "done", "err"])
        self.assertEqual(rows[0]["badge"], "赶路")
        self.assertEqual(rows[1]["badge"], "反射")
        self.assertEqual(rows[2]["badge"], "制作")
        self.assertEqual(rows[3]["badge"], "完成")
        self.assertEqual(rows[4]["badge"], "止损")
        self.assertEqual(rows[0]["text"], "回家")
        self.assertEqual(rows[0]["deposited"], 20)
        for row in rows:
            self.assertRegex(row["time"], r"^\d{2}:\d{2}:\d{2}$")

        many = [
            {"ts": 2000 + index, "kind": "macro", "tool": "travel",
             "ok": True, "stop_reason": "DONE", "summary": "第 %d 条" % index}
            for index in range(12)
        ]
        capped = self._vm(_state(), many)["events"]
        self.assertEqual(len(capped), 8)
        self.assertEqual(capped[0]["text"], "第 11 条")

        broken = self._vm(_state(), [{"ts": None, "kind": "other"}])["events"]
        self.assertEqual(broken[0]["time"], "--:--:--")
        self.assertEqual(broken[0]["tone"], "ok")


class _Move(object):
    def __init__(self, speed=5.234):
        self.speed_ups = speed


class _Hip(object):
    def __init__(self):
        self.goal = {
            "name": "wood_2_stacks",
            "target_logs": 40,
            "batch_logs": 40,
            "deposited_logs": 20,
        }
        self.stats = {
            "trees_chopped": 3,
            "stumps_dug": 1,
            "swept": {},
            "crafted": {},
            "trips": 0,
            "escapes": 0,
            "reflex_interrupts": 1,
            "cortex_calls": 2,
        }
        self.recent_events = []

    def goal_done(self):
        return False

    def record_event(self, event):
        self.recent_events.append(event)


class _Cerebellum(object):
    def __init__(self, results=None, speed=5.234):
        self.move_skill = _Move(speed) if speed is not None else None
        self.calls = []
        self._results = results

    def run_macro(self, tool, args):
        self.calls.append((tool, dict(args)))
        if self._results is not None:
            return self._results(len(self.calls) - 1)
        return {
            "ok": True, "stop_reason": "DONE",
            "summary": "完成 %s" % tool, "delta": {},
        }

    def drain_live_events(self):
        return []


class _Sens(object):
    def observe(self, force=False, **kwargs):
        return _sandbox()

    def read_fast(self, **kwargs):
        return _sandbox()


class RunBrainPlanTests(unittest.TestCase):
    def _runner(self, folder, cerebellum):
        return run_brain.NervousRunner(
            _Sens(), object(), _Hip(), cerebellum, None,
            hud_state_path=os.path.join(folder, "hud_state.json"),
            hud_events_path=os.path.join(folder, "hud_events.jsonl"),
            escalation_path=False, max_cycles=3, logger=lambda line: None,
        )

    def test_act_writes_speed_ups_and_plan_statuses(self):
        cerebellum = _Cerebellum()
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder, cerebellum)
            decision = {"thought": "走完整套计划", "plan": [
                {"tool": "harvest_forest", "args": {
                    "mode": "woodcut", "api_key": "oc_sk_LEAK_123",
                }},
                {"tool": "travel", "args": {"dest": "home", "token": "ghp_LEAK_456"}},
                {"tool": "home_pitstop", "args": {}},
            ]}
            results = runner._act(_sandbox(), 1, decision, None)
            self.assertEqual([row["tool"] for row in results], [
                "harvest_forest", "travel", "home_pitstop",
            ])
            self.assertEqual(len(cerebellum.calls), 3)

            with open(runner.hud_state_path, encoding="utf-8") as handle:
                raw = handle.read()
            state = json.loads(raw)
            self.assertEqual(state["speed_ups"], 5.23)
            self.assertEqual(len(state["plan"]), 3)
            self.assertEqual(
                [row["status"] for row in state["plan"]],
                ["done", "done", "active"],
            )
            self.assertEqual(state["plan"][0]["args"].get("mode"), "woodcut")
            self.assertNotIn("api_key", state["plan"][0]["args"])
            self.assertNotIn("token", state["plan"][1]["args"])
            self.assertNotIn("oc_sk_LEAK_123", raw)
            self.assertNotIn("ghp_LEAK_456", raw)

            with open(runner.hud_events_path, encoding="utf-8") as handle:
                event_raw = handle.read()
            events = [json.loads(line) for line in event_raw.splitlines() if line.strip()]
            self.assertEqual(len(events), 3)
            self.assertEqual([row["kind"] for row in events], ["macro", "macro", "macro"])
            self.assertNotIn("api_key", events[0]["args"])
            self.assertNotIn("token", events[1]["args"])
            self.assertNotIn("oc_sk_LEAK_123", event_raw)
            self.assertNotIn("ghp_LEAK_456", event_raw)

    def test_live_sync_refreshes_plan_and_speed(self):
        cerebellum = _Cerebellum()
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder, cerebellum)
            decision = {"thought": "两步", "plan": [
                {"tool": "harvest_forest", "args": {}},
                {"tool": "travel", "args": {"dest": "sandbox"}},
            ]}
            runner._act(_sandbox(), 1, decision, None)
            runner._live_ts = 0.0
            self.assertTrue(runner._live_sync(_sandbox(hp=131)))
            with open(runner.hud_state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            self.assertEqual(state["hp"], 131)
            self.assertEqual(state["speed_ups"], 5.23)
            self.assertEqual([row["status"] for row in state["plan"]], ["done", "done"])

    def test_done_publish_finalizes_active_step(self):
        cerebellum = _Cerebellum()
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder, cerebellum)
            decision = {"thought": "两步", "plan": [
                {"tool": "harvest_forest", "args": {}},
                {"tool": "travel", "args": {"dest": "home"}},
            ]}
            runner._act(_sandbox(), 1, decision, None)
            runner._publish(
                _sandbox(), 2, kind="done", thought="目标已达成",
                decision={"status": "done"},
            )
            with open(runner.hud_state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            self.assertEqual(state["kind"], "done")
            self.assertEqual([row["status"] for row in state["plan"]], ["done", "done"])

    def test_failed_step_then_escalate_marks_failed(self):
        def results(index):
            if index == 0:
                return {"ok": False, "stop_reason": "BLOCKED", "summary": "卡住"}
            return {"ok": True, "stop_reason": "DONE", "summary": "不会执行"}

        cerebellum = _Cerebellum(results=results)
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder, cerebellum)
            decision = {"thought": "两步", "plan": [
                {"tool": "harvest_forest", "args": {}},
                {"tool": "travel", "args": {"dest": "home"}},
            ]}
            got = runner._act(_sandbox(), 1, decision, None)
            self.assertEqual(len(got), 1)
            self.assertEqual(runner._hud_plan_rows()[0]["status"], "failed")
            runner._publish(
                _sandbox(), 2, kind="escalate", thought="连续无进展，止损",
                decision={"status": "escalate"},
            )
            with open(runner.hud_state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            self.assertEqual([row["status"] for row in state["plan"]], ["failed", "pending"])

    def test_state_plan_empty_and_speed_none_without_move_skill(self):
        cerebellum = _Cerebellum(speed=None)
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder, cerebellum)
            state = runner._state(
                _sandbox(), 1, "live", "待命", {}, None, None, None, None,
            )
            self.assertIsNone(state["speed_ups"])
            self.assertEqual(state["plan"], [])
            self.assertEqual(runner._act(_sandbox(), 1, {"plan": []}, None), [])
            self.assertFalse(os.path.exists(runner.hud_state_path))


class DockRectTests(unittest.TestCase):
    SCREEN = (0, 0, 1920, 1080)

    def test_bottom_docks_below_emulator(self):
        got = hud_overlay.compute_dock_rect(
            (100, 100, 1280, 720), (780, 228), self.SCREEN, "bottom",
        )
        self.assertEqual(got, (100, 826, 780, 228))

    def test_bottom_flips_above_when_no_room(self):
        got = hud_overlay.compute_dock_rect(
            (100, 600, 1280, 400), (780, 228), self.SCREEN, "bottom",
        )
        self.assertEqual(got, (100, 366, 780, 228))

    def test_top_docks_above_and_flips_when_no_room(self):
        got = hud_overlay.compute_dock_rect(
            (100, 300, 1280, 400), (780, 228), self.SCREEN, "top",
        )
        self.assertEqual(got, (100, 66, 780, 228))

        flipped = hud_overlay.compute_dock_rect(
            (100, 0, 1280, 400), (780, 228), self.SCREEN, "top",
        )
        self.assertEqual(flipped, (100, 406, 780, 228))

    def test_overlay_centers_inside_emulator_top(self):
        got = hud_overlay.compute_dock_rect(
            (100, 300, 1280, 400), (780, 228), self.SCREEN, "overlay",
        )
        self.assertEqual(got, (350, 306, 780, 228))

    def test_right_docks_beside_emulator_and_clamps(self):
        got = hud_overlay.compute_dock_rect(
            (20, 300, 1000, 400), (780, 228), self.SCREEN, "right",
        )
        self.assertEqual(got, (1026, 300, 780, 228))

        clamped = hud_overlay.compute_dock_rect(
            (1400, 300, 500, 400), (780, 228), self.SCREEN, "right",
        )
        self.assertEqual(clamped[0], 1920 - 780)
        self.assertGreaterEqual(clamped[0], 0)

    def test_margin_screen_clamp_and_bad_input(self):
        got = hud_overlay.compute_dock_rect(
            (100, 100, 1280, 720), (780, 228), self.SCREEN, "bottom", margin=12,
        )
        self.assertEqual(got[1], 100 + 720 + 12)

        tiny = hud_overlay.compute_dock_rect(
            (0, 0, 800, 600), (2000, 1000), (0, 0, 800, 600), "bottom",
        )
        self.assertEqual(tiny, (0, 0, 800, 600))

        self.assertEqual(
            hud_overlay.compute_dock_rect(None, (780, 228), self.SCREEN),
            (0, 0, 0, 0),
        )
        self.assertEqual(
            hud_overlay.compute_dock_rect((1, 2), (780, 228), self.SCREEN),
            (0, 0, 0, 0),
        )
        unknown = hud_overlay.compute_dock_rect(
            (100, 100, 1280, 720), (780, 228), self.SCREEN, "sideways",
        )
        self.assertEqual(unknown, (100, 826, 780, 228))


class HttpEndpointTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.folder.name, "hud_state.json")
        self.events = os.path.join(self.folder.name, "hud_events.jsonl")
        _write_json(self.state, _state())
        _write_text(self.events, json.dumps({
            "ts": 1004.0, "kind": "macro", "tool": "travel",
            "ok": True, "stop_reason": "DONE", "summary": "回家",
            "deposited_logs": 20,
        }, ensure_ascii=False) + "\n")
        self.server = hud_overlay.make_server(self.state, self.events, port=0)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True,
        )
        self.thread.start()

    def tearDown(self):
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass
        self.thread.join(timeout=3)
        self.folder.cleanup()

    def _get(self, path):
        return urllib.request.urlopen(
            "http://127.0.0.1:%d%s" % (self.port, path), timeout=5,
        )

    def test_server_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_root_serves_transparent_template(self):
        response = self._get("/")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.headers.get("Content-Type", ""))
        body = response.read().decode("utf-8")
        self.assertIn("updateHud", body)
        self.assertIn("hud-card", body)
        self.assertIn("body.web-mode", body)
        self.assertIn("rgba(16, 19, 24, var(--hud-alpha, 0.82))", body)
        self.assertIn("backdrop-filter: blur(12px)", body)

    def test_api_returns_view_model_and_no_store(self):
        response = self._get("/api/hud")
        self.assertEqual(response.status, 200)
        self.assertIn("application/json", response.headers.get("Content-Type", ""))
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        view = json.loads(response.read().decode("utf-8"))
        self.assertEqual(view["goal"]["title_cn"], "两堆原木战役")
        self.assertEqual(view["goal"]["deposited"], 20)
        self.assertEqual(view["goal"]["pct"], 50.0)
        self.assertEqual(view["scene"]["phase_cn"], "白天")
        self.assertEqual(len(view["events"]), 1)
        self.assertEqual(view["events"][0]["text"], "回家")
        self.assertTrue(view["vitals"]["hp_warn"] is False)
        self.assertIn("plan", view)
        self.assertIn("waterlines", view)

    def test_api_reflects_new_state_and_missing_files(self):
        _write_json(self.state, _state(hp=42, scene="home", phase=None, clock=None))
        view = json.loads(self._get("/api/hud").read().decode("utf-8"))
        self.assertEqual(view["vitals"]["hp"], 42.0)
        self.assertTrue(view["vitals"]["hp_warn"])
        self.assertEqual(view["scene"]["kind"], "home")

        os.unlink(self.state)
        os.unlink(self.events)
        view = json.loads(self._get("/api/hud").read().decode("utf-8"))
        self.assertEqual(view["status_label"], "引擎待命中")
        self.assertEqual(view["events"], [])

    def test_unknown_path_is_404(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self._get("/nope")
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()


def _strip_js_literals(source):
    """去掉 JS 字符串/注释，保留结构字符，用于粗略配平检查。"""
    out = []
    index = 0
    state = None
    quote = ""
    length = len(source)
    while index < length:
        char = source[index]
        nxt = source[index + 1] if index + 1 < length else ""
        if state is None:
            if char in ("'", '"', "`"):
                state = "string"
                quote = char
                index += 1
                continue
            if char == "/" and nxt == "/":
                state = "line"
                index += 2
                continue
            if char == "/" and nxt == "*":
                state = "block"
                index += 2
                continue
            out.append(char)
            index += 1
            continue
        if state == "string":
            if char == "\\":
                index += 2
                continue
            if char == quote:
                state = None
            index += 1
            continue
        if state == "line":
            if char == "\n":
                state = None
                out.append("\n")
            index += 1
            continue
        if state == "block":
            if char == "*" and nxt == "/":
                state = None
                index += 2
                continue
            index += 1
            continue
    return "".join(out)


class TemplateTests(unittest.TestCase):
    def _template(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hud_template.html")
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_single_inline_script_and_no_html_injection(self):
        html = self._template()
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 1)
        script = scripts[0]
        self.assertIn("window.updateHud", script)
        self.assertIn("fetch(\"/api/hud\"", script)
        self.assertIn("AbortController", script)
        self.assertIn("setInterval(poll, 400)", script)
        self.assertIn("textContent", script)
        self.assertNotIn("innerHTML", script)
        self.assertNotIn("outerHTML", script)
        self.assertNotIn("document.write", script)

    def test_script_braces_and_quotes_balanced(self):
        script = re.findall(
            r"<script[^>]*>(.*?)</script>", self._template(), re.S,
        )[0]
        stripped = _strip_js_literals(script)
        for opener, closer in (("(", ")"), ("{", "}"), ("[", "]")):
            self.assertEqual(
                stripped.count(opener), stripped.count(closer),
                "JS %s%s 不配平" % (opener, closer),
            )
        self.assertNotIn("\r", script)

    def test_node_check_inline_script(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不在 PATH，跳过 node --check")
        script = re.findall(
            r"<script[^>]*>(.*?)</script>", self._template(), re.S,
        )[0]
        with tempfile.NamedTemporaryFile(
            "w", suffix=".js", delete=False, encoding="utf-8",
        ) as handle:
            handle.write(script)
            path = handle.name
        try:
            result = subprocess.run(
                [node, "--check", path], capture_output=True, text=True, timeout=30,
            )
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_css_contract(self):
        html = self._template()
        self.assertIn(
            'font-family: "-apple-system", "PingFang SC", "Microsoft YaHei", sans-serif;',
            html,
        )
        self.assertIn("font-variant-numeric: tabular-nums;", html)
        self.assertIn("border: 1px solid rgba(212, 175, 106, 0.32);", html)
        self.assertIn("border-radius: 12px;", html)
        self.assertIn("box-shadow: 0 8px 28px rgba(0,0,0,0.48);", html)
        self.assertIn("max-height: 235px;", html)
        self.assertIn("width: 780px;", html)
        self.assertIn("background-color: #0f1216;", html)

    def test_visual_qa_refinements(self):
        html = self._template()
        script = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)[0]

        # 百分比是 goal-line 里的金色徽标，进度条内部不再叠浅色文字。
        goal_line = re.search(
            r'<div class="goal-line">(.*?)</div>', html, re.S,
        ).group(1)
        self.assertIn('id="progress-pct"', goal_line)
        progress_wrap = re.search(
            r'<div class="progress-wrap">(.*?)</div>\s*</div>', html, re.S,
        ).group(1)
        self.assertNotIn("progress-pct", progress_wrap)
        self.assertRegex(html, r"\.progress-wrap \{[^}]*height: 8px;")
        self.assertRegex(html, r"\.progress-pct \{[^}]*color: var\(--gold-bright\);")

        # 流水行高 16px、行距 2px，6 条能填满底部。
        self.assertRegex(html, r"\.event-list \{[^}]*gap: 2px;")
        self.assertRegex(
            html,
            r"\.event-list li \{[^}]*height: 16px;[^}]*line-height: 16px;"
            r"[^}]*font-size: 11px;",
        )

        # 图标去重：HP 彩色心、挖根木头、大脑调用机器人，理智仍是脑。
        self.assertIn("\u2764\ufe0f --", html)
        self.assertIn("\\u2764\\uFE0F ", script)
        self.assertIn("\U0001fab5", html)
        self.assertIn("\U0001f916", html)
        self.assertNotIn("⛏", html)
        self.assertIn('id="s-stumps"', html)
        self.assertIn('id="s-cortex"', html)

        # 零值背包徽标隐藏；家园隐藏重复的夜间胶囊。
        self.assertIn('HUD.bagBadge.style.display = "none"', script)
        self.assertIn('HUD.nightPill.style.display = "none"', script)
        self.assertIn('style="display: none;"', html)


class HudOverlaySwiftSourceTests(unittest.TestCase):
    """静态校验 macOS 浮窗不强制浮顶，并在模拟器后台化时自动收起。"""

    def _swift_source(self):
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "hud_overlay.swift",
        )
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_no_forced_floating_and_collapses_when_emulator_backgrounds(self):
        source = self._swift_source()
        # 不再全局强制浮顶 / 跨桌面跟随。
        self.assertNotIn(".floating", source)
        self.assertNotIn(".canJoinAllSpaces", source)
        self.assertIn("win.level = .normal", source)
        self.assertIn("win.collectionBehavior = [.stationary]", source)
        # 识别模拟器窗口号、PID 和前置遮挡窗口（零辅助功能权限）。
        self.assertIn("struct EmulatorMatch", source)
        for field in ("var rect: CGRect", "var windowID: Int",
                      "var pid: pid_t", "var aboveRects: [CGRect]"):
            self.assertIn(field, source)
        for key in ("kCGWindowNumber", "kCGWindowOwnerPID", "kCGWindowLayer",
                    "kCGWindowAlpha", "bestIndex"):
            self.assertIn(key, source)
        # 后台化/最小化/隐藏/切桌面立刻收起，不再停在右下角常驻。
        self.assertIn("win.orderOut(nil)", source)
        self.assertNotIn("停在主屏右下角", source)
        self.assertIn("hudCGRect", source)
        self.assertIn("0.15", source)
        self.assertIn("win.order(.above, relativeTo: emu.windowID)", source)
        # NSWorkspace 通知毫秒级响应，退出时移除观察者并停 timer。
        for name in (
            "NSWorkspace.didActivateApplicationNotification",
            "NSWorkspace.didHideApplicationNotification",
            "NSWorkspace.didUnhideApplicationNotification",
            "NSWorkspace.activeSpaceDidChangeNotification",
        ):
            self.assertIn(name, source)
        self.assertIn("workspaceObservers", source)
        self.assertIn("removeObserver", source)
        self.assertIn("timer?.invalidate()", source)


class HudUpgradeGatherTests(unittest.TestCase):
    """Phase 7b：wood_10k 纯原木进度 + 升级料工具中文标签。"""

    now = 1005.0

    def _vm(self, state):
        return hud_model.build_view_model(state, [], now=self.now)

    def test_wood_10k_title_and_pure_log_progress(self):
        vm = self._vm(_state(goal={
            "name": "wood_10k", "target_logs": 10000, "deposited_logs": 600,
        }, warehouse_log=840))
        goal = vm["goal"]
        self.assertEqual(goal["title_cn"], "1 万纯原木战役")
        # 仓库 840 > 本轮入库 600：按仓库纯原木算，8.4%。
        self.assertEqual(goal["progress_logs"], 840)
        self.assertAlmostEqual(goal["pct"], 8.4, places=2)
        self.assertEqual(goal["deposited"], 600)
        # 本轮入库反超仓库时按本轮入库算。
        vm = self._vm(_state(goal={
            "name": "wood_10k", "target_logs": 10000, "deposited_logs": 1200,
        }, warehouse_log=840))
        self.assertEqual(vm["goal"]["progress_logs"], 1200)
        self.assertAlmostEqual(vm["goal"]["pct"], 12.0, places=2)

    def test_wood_10k_never_uses_boards_times_four(self):
        # 木板×4 折算数就算写进状态也不许影响进度：阶段 7b 已删掉自动压板。
        state = _state(goal={
            "name": "wood_10k", "target_logs": 10000, "deposited_logs": 840,
        }, warehouse_log=840)
        state["warehouse_boards"] = 2290
        state["wood_equivalent"] = 10000
        vm = self._vm(state)
        self.assertEqual(vm["goal"]["progress_logs"], 840)
        self.assertAlmostEqual(vm["goal"]["pct"], 8.4, places=2)
        self.assertFalse(vm["goal"]["done"])

    def test_legacy_goals_keep_deposited_only_progress(self):
        legacy = (
            "wood_2_stacks", "wood_20_stacks",
            "fill_warehouse", "tech_and_fill_warehouse",
        )
        for name in legacy:
            vm = self._vm(_state(goal={
                "name": name, "target_logs": 400, "deposited_logs": 100,
            }, warehouse_log=9999))
            self.assertEqual(vm["goal"]["progress_logs"], 100, name)
            self.assertAlmostEqual(vm["goal"]["pct"], 25.0, places=2)
        titles = {
            "wood_2_stacks": "两堆原木战役",
            "wood_20_stacks": "20 组原木战役",
            "fill_warehouse": "满仓战役",
            "tech_and_fill_warehouse": "满仓战役（科技先行）",
        }
        for name, title in titles.items():
            vm = self._vm(_state(goal={"name": name, "target_logs": 40,
                                       "deposited_logs": 20}))
            self.assertEqual(vm["goal"]["title_cn"], title, name)

    def test_upgrade_gather_tool_labels(self):
        expected = {
            "upgrade_warehouse": ("升级仓库", "升级"),
            "gather_upgrade_materials": ("收集升级料", "寻料"),
            "hunt_butterfly": ("捕蝶", "捕蝶"),
            "gather_carrot": ("拔胡萝卜", "采萝卜"),
            "gather_poop": ("捡便便", "捡便"),
            "drop_surplus": ("丢多余火把", "丢弃"),
        }
        for tool, (cn, badge) in expected.items():
            self.assertEqual(hud_model._TOOL_CN.get(tool), cn, tool)
            self.assertEqual(hud_model._EVENT_BADGE.get(tool), badge, tool)
            plan = self._vm(_state(plan=[{"tool": tool, "status": "active"}]))
            self.assertEqual(plan["plan"][0]["label"], cn, tool)
            event = self._vm(_state(
                kind="macro",
                macro={"tool": tool, "ok": True, "stop_reason": "DONE"},
                stage=tool,
            ))
            self.assertEqual(event["events"], [])
        # 事件流水里的动作标签用短 badge。
        row = hud_model._event_row({
            "ts": 1000.0, "kind": "macro", "tool": "gather_upgrade_materials",
            "ok": True, "stop_reason": "DONE", "summary": "升级料已齐",
        })
        self.assertEqual(row["badge"], "寻料")
        self.assertEqual(row["tone"], "ok")


if __name__ == "__main__":
    unittest.main()
