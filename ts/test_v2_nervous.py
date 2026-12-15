#!/usr/bin/env python3
"""v2 仿生神经离线单测。不点屏幕、不调 adb。"""
import inspect
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DS_COORDS_NO_PROBE"] = "1"

import clock
import cortex
import domain_kb
import hippocampus
import muscle_memory
import reflex_shield
import run_brain
import sensory
import skill_base as SB
import skill_pack as SP
import waterline


def _ang_err(got, expect):
    d = abs(float(got) - float(expect)) % 360.0
    return min(d, 360.0 - d)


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


def _synth_dial(tip):
    """右半黄 day，左下红褐 dusk 180~306，左上蓝 night 306~360。"""
    import numpy as np
    cx, cy = clock.DIAL_CENTER
    radius = clock.DIAL_RADIUS
    arr = np.zeros((400, 400, 3), dtype=np.uint8)
    _paint_sector(arr, cx, cy, radius + 2, 0, 180, (196, 167, 66))
    _paint_sector(arr, cx, cy, radius + 2, 180, 306, (164, 90, 82))
    _paint_sector(arr, cx, cy, radius + 2, 306, 360, (55, 62, 82))
    _paint_pointer(arr, cx, cy, radius, tip)
    return arr


class ClockCountdownTests(unittest.TestCase):
    def test_day_dusk_imminent_night_and_blank(self):
        day = clock.night_countdown(_synth_dial(90))
        self.assertTrue(day["dial"])
        self.assertEqual(day["phase"], "day")
        self.assertLessEqual(_ang_err(day["pointer_deg"], 90), 15.0)
        self.assertGreater(day["deg_to_night"], 100)
        self.assertEqual(
            day["est_secs_to_night"],
            round(day["deg_to_night"] * (clock.DAY_SECONDS / 360.0), 1),
        )
        # phase() 仍只报 day，不认识 imminent_night。
        self.assertEqual(clock.phase(_synth_dial(90))[0], clock.DAY)

        dusk = clock.night_countdown(_synth_dial(240))
        self.assertEqual(dusk["phase"], "dusk")
        self.assertGreater(dusk["deg_to_night"], 12)
        self.assertAlmostEqual(dusk["deg_to_night"], 66, delta=16)
        self.assertEqual(clock.phase(_synth_dial(240))[0], clock.DUSK)

        imminent = clock.night_countdown(_synth_dial(298))
        self.assertEqual(imminent["phase"], "imminent_night")
        self.assertLessEqual(imminent["deg_to_night"], 12)
        self.assertGreater(imminent["deg_to_night"], 0)
        # 正常黄昏接口不提前改名。298° 对 phase() 仍是 dusk。
        self.assertEqual(clock.phase(_synth_dial(298))[0], clock.DUSK)

        night = clock.night_countdown(_synth_dial(330))
        self.assertEqual(night["phase"], "night")
        self.assertEqual(night["deg_to_night"], 0.0)
        self.assertEqual(night["est_secs_to_night"], 0.0)
        self.assertEqual(clock.phase(_synth_dial(330))[0], clock.NIGHT)

        import numpy as np
        blank = clock.night_countdown(np.zeros((400, 400, 3), dtype=np.uint8))
        self.assertFalse(blank["dial"])
        self.assertEqual(blank["phase"], "unknown")
        self.assertIsNone(blank["pointer_deg"])
        self.assertIsNone(blank["deg_to_night"])
        self.assertIsNone(blank["est_secs_to_night"])
        self.assertIsNone(blank["color"])

    def test_no_pointer_falls_back_without_countdown(self):
        import numpy as np
        cx, cy = clock.DIAL_CENTER
        radius = clock.DIAL_RADIUS
        arr = np.zeros((400, 400, 3), dtype=np.uint8)
        _paint_sector(arr, cx, cy, radius + 2, 330, 150, (196, 167, 66))
        _paint_sector(arr, cx, cy, radius + 2, 150, 330, (164, 90, 82))
        self.assertIsNone(clock.pointer_angle(arr))
        got = clock.night_countdown(arr)
        self.assertTrue(got["dial"])
        self.assertIsNone(got["pointer_deg"])
        self.assertEqual(got["phase"], "day")
        self.assertIsNone(got["deg_to_night"])
        self.assertIsNone(got["est_secs_to_night"])

    def test_noon_pointer_ignores_bottom_day_label(self):
        """12 点指针 + 底部 180° 白字，不能翻成 6 点。"""
        arr = _synth_dial(0.0)
        _paint_day_label(arr)
        ang = clock.pointer_angle(arr)
        self.assertIsNotNone(ang)
        self.assertLessEqual(_ang_err(ang, 0.0), 20.0, ang)
        self.assertGreater(_ang_err(ang, 180.0), 45.0, ang)
        self.assertEqual(clock.phase(arr)[0], clock.DAY)

        # 真箭头就在 6 点、外缘再印白字时，仍认暖米白尖端，不改判到 12 点。
        six = _synth_dial(180.0)
        _paint_day_label(six, outer_only=True)
        six_ang = clock.pointer_angle(six)
        self.assertIsNotNone(six_ang)
        self.assertLessEqual(_ang_err(six_ang, 180.0), 20.0, six_ang)

    def test_bottom_text_does_not_flip_pointer_into_night(self):
        """尖端穿过底部「1天」，尾端在 12 点夜/昼交界，不能被邻域扫描翻成夜。"""
        for tip in (166.0, 180.0, 192.0, 194.0):
            arr = _synth_dial(tip)
            _paint_day_label(arr)
            ang = clock.pointer_angle(arr)
            cd = clock.night_countdown(arr)
            self.assertIsNotNone(ang, tip)
            self.assertLessEqual(_ang_err(ang, tip), 20.0, (tip, ang, cd))
            self.assertNotEqual(cd["phase"], "night", (tip, ang, cd))
            self.assertGreater(_ang_err(ang, (tip + 180.0) % 360.0), 45.0, (tip, ang))

        for tip in (352.0, 0.0):
            noon = _synth_dial(tip)
            _paint_day_label(noon)
            ang = clock.pointer_angle(noon)
            cd = clock.night_countdown(noon)
            self.assertLessEqual(_ang_err(ang, tip), 20.0, (tip, ang))
            self.assertEqual(cd["phase"], "day", (tip, cd))
            self.assertGreater(cd["deg_to_night"], 280, (tip, cd))

        bleed = _synth_dial(166.0)
        _paint_false_cream(bleed, 8.0)
        _paint_day_label(bleed)
        bang = clock.pointer_angle(bleed)
        bcd = clock.night_countdown(bleed)
        self.assertLessEqual(_ang_err(bang, 166.0), 20.0, (bang, bcd))
        self.assertNotEqual(bcd["phase"], "night", bcd)
        self.assertGreater(_ang_err(bang, 346.0), 45.0, bang)
        a = clock._rgb(bleed)
        cx, cy = clock.DIAL_CENTER
        radius = clock.DIAL_RADIUS
        self.assertGreaterEqual(clock._inner_tip_score(a, cx, cy, radius, 166.0), 3)
        self.assertEqual(clock._inner_tip_score(a, cx, cy, radius, 346.0), 0)

    def test_v2_r5_saved_dials_match_countdown(self):
        shots = (
            ("/tmp/fresh-sandbox-day1.png", "day", 352.0, 280.0),
            ("/tmp/v2-r5-start.png", "day", 138.0, 150.0),
            # 底部「N天」盖住箭头、上方是空心尾。真角度在正下，不是 _arrowhead_deg 的 212°/214°。
            ("/tmp/v2-r3-180s.png", "day", 170.0, 90.0),
            ("/tmp/debug-sandbox-craft.png", "day", 188.0, 90.0),
            ("/tmp/v2-r3-stop.png", "dusk", 270.0, None),
            ("/tmp/v2-r4-start.png", "dusk", 270.0, None),
            ("/tmp/v2-r1-stop.png", "dusk", 280.0, None),
            ("/tmp/v2-r2-start.png", "dusk", 280.0, None),
            ("/tmp/v2-r5-90s.png", "imminent_night", 304.0, None),
            ("/tmp/v2-r6-120s.png", "day", 98.0, 180.0),
            ("/tmp/v2-r6-300s.png", "imminent_night", 312.0, None),
            ("/tmp/v2-r6-600s.png", "day", 44.0, 200.0),
            ("/tmp/v2-r7-exact-moment.png", "day", 164.0, 90.0),
        )
        if not all(os.path.exists(path) for path, _ph, _ang, _deg in shots):
            self.skipTest("真机截图不在本机")
        from PIL import Image
        import numpy as np
        for path, phase, ang, deg_min in shots:
            cd = clock.night_countdown(np.asarray(Image.open(path)))
            self.assertEqual(cd["phase"], phase, (path, cd))
            self.assertLessEqual(_ang_err(cd["pointer_deg"], ang), 15.0, (path, cd))
            if path.endswith("fresh-sandbox-day1.png"):
                self.assertEqual(cd["phase"], "day")
                self.assertEqual(cd["pointer_deg"], 352.0, cd)
            if phase == "day":
                self.assertGreater(cd["deg_to_night"], deg_min, (path, cd))
            if phase == "imminent_night":
                self.assertLessEqual(cd["deg_to_night"], 12.0, (path, cd))

    def test_saved_dials_match_visual_angles(self):
        shots = (
            ("/tmp/fresh-sandbox-day1.png", 0.0, 20.0),
            ("/tmp/debug-r5-end.png", 42.0, 15.0),
            ("/tmp/debug-r6-end.png", 294.0, 15.0),
            ("/tmp/debug-r7-check.png", 144.0, 15.0),
            ("/tmp/r11-start.png", 168.0, 15.0),
        )
        if not all(os.path.exists(path) for path, _want, _tol in shots):
            self.skipTest("真机截图不在本机")
        from PIL import Image
        import numpy as np
        for path, want, tol in shots:
            ang = clock.pointer_angle(np.asarray(Image.open(path)))
            self.assertIsNotNone(ang, path)
            self.assertLessEqual(_ang_err(ang, want), tol, (path, ang, want))

    def test_exact_moment_covered_arrow_is_not_night(self):
        """初黄昏箭头被底部「6天」盖住，不能翻进黑夜扇区去举火把。"""
        path = "/tmp/v2-r7-exact-moment.png"
        fresh = "/tmp/fresh-sandbox-day1.png"
        if not (os.path.exists(path) and os.path.exists(fresh)):
            self.skipTest("真机截图不在本机")
        from PIL import Image
        import numpy as np
        cd = clock.night_countdown(np.asarray(Image.open(path)))
        self.assertIn(cd["phase"], ("day", "dusk"), cd)
        self.assertNotIn(cd["phase"], ("night", "imminent_night"), cd)
        self.assertIsNotNone(cd["deg_to_night"], cd)
        self.assertGreaterEqual(cd["deg_to_night"], 90, cd)
        self.assertLessEqual(_ang_err(cd["pointer_deg"], 170.0), 20.0, cd)
        self.assertGreater(_ang_err(cd["pointer_deg"], 350.0), 45.0, cd)
        dawn = clock.night_countdown(np.asarray(Image.open(fresh)))
        self.assertEqual(dawn["phase"], "day")
        self.assertEqual(dawn["pointer_deg"], 352.0, dawn)

    def test_covered_bottom_hollow_tail_stays_down(self):
        """底部 166°..194° 被白字盖死、上方 346°..14° 是空心黑尾，必须返回下方。"""
        for tip in range(166, 195, 2):
            arr = _covered_hollow_dial(float(tip))
            ang = clock.pointer_angle(arr)
            cd = clock.night_countdown(arr)
            self.assertIsNotNone(ang, tip)
            self.assertLessEqual(_ang_err(ang, tip), 20.0, (tip, ang, cd))
            self.assertGreater(_ang_err(ang, (tip + 180.0) % 360.0), 45.0, (tip, ang))
            self.assertNotIn(cd["phase"], ("night", "imminent_night"), (tip, ang, cd))
            self.assertGreaterEqual(cd["deg_to_night"], 90, (tip, ang, cd))
            self.assertTrue(clock._text_band(ang), (tip, ang))
            top = (float(ang) + 180.0) % 360.0
            self.assertTrue(clock._noon_band(top), (tip, ang, top))

    def test_has_red_close_x(self):
        import numpy as np
        self.assertFalse(clock.has_red_close_x(None))
        self.assertFalse(clock.has_red_close_x(np.zeros((4, 4, 3), dtype=np.uint8)))
        dark = np.zeros((1080, 2400, 3), dtype=np.uint8)
        self.assertFalse(clock.has_red_close_x(dark))
        red = dark.copy()
        cx, cy = int(2400 * 0.9187), int(1080 * 0.0509)
        red[cy - 20:cy + 21, cx - 20:cx + 21] = (220, 30, 30)
        self.assertTrue(clock.has_red_close_x(red))
        # 不够红的暗块不能当成关闭叉。
        dull = dark.copy()
        dull[cy - 20:cy + 21, cx - 20:cx + 21] = (80, 40, 40)
        self.assertFalse(clock.has_red_close_x(dull))
        shots = (
            ("/tmp/v2-r7-dusk-torch.png", True),
            ("/tmp/dbg-c1-open.png", True),
            ("/tmp/dbg-c4-slot.png", True),
            ("/tmp/v2-r7-exact-moment.png", False),
            ("/tmp/v2-r7-start.png", False),
            ("/tmp/v2-r5-start.png", False),
            ("/tmp/v2-r6-600s.png", False),
        )
        if not all(os.path.exists(path) for path, _want in shots):
            self.skipTest("红叉截图不在本机")
        from PIL import Image
        for path, want in shots:
            got = clock.has_red_close_x(np.asarray(Image.open(path)))
            self.assertEqual(got, want, path)


def _paint_false_cream(arr, deg):
    """在指定角度涂暖米白，模拟 ±26° 扫进白天扇区的假尖端。"""
    import numpy as np
    cx, cy = clock.DIAL_CENTER
    radius = clock.DIAL_RADIUS
    for frac in np.linspace(0.50, 0.80, 12):
        for da in np.linspace(-6.0, 6.0, 9):
            th = math.radians(float(deg) + float(da) - 90.0)
            x = int(round(cx + radius * float(frac) * math.cos(th)))
            y = int(round(cy + radius * float(frac) * math.sin(th)))
            if 0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]:
                arr[y, x, 0] = 200
                arr[y, x, 1] = 190
                arr[y, x, 2] = 160


def _covered_hollow_dial(tip):
    """合成轮盘：箭头在底部被白字盖死，对侧 346°..14° 只留空心黑勾。"""
    import numpy as np
    cx, cy = clock.DIAL_CENTER
    radius = clock.DIAL_RADIUS
    arr = np.zeros((400, 400, 3), dtype=np.uint8)
    _paint_sector(arr, cx, cy, radius + 2, 0, 180, (196, 167, 66))
    _paint_sector(arr, cx, cy, radius + 2, 180, 306, (164, 90, 82))
    _paint_sector(arr, cx, cy, radius + 2, 306, 360, (55, 62, 82))
    tail = (float(tip) + 180.0) % 360.0

    def _black(deg, da, frac):
        th = math.radians(float(deg) + float(da) - 90.0)
        x = int(round(cx + radius * float(frac) * math.cos(th)))
        y = int(round(cy + radius * float(frac) * math.sin(th)))
        if 0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]:
            arr[y, x, 0] = 8
            arr[y, x, 1] = 8
            arr[y, x, 2] = 8

    for end in (float(tip), tail):
        for frac in np.linspace(0.46, 0.86, 22):
            for da in (-6.5, -5.5, -4.5, 4.5, 5.5, 6.5):
                _black(end, da, frac)
    for frac in np.linspace(0.50, 0.80, 16):
        for da in np.linspace(-3.0, 3.0, 9):
            th = math.radians(float(tip) + float(da) - 90.0)
            x = int(round(cx + radius * float(frac) * math.cos(th)))
            y = int(round(cy + radius * float(frac) * math.sin(th)))
            if 0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]:
                arr[y, x, 0] = 200
                arr[y, x, 1] = 190
                arr[y, x, 2] = 160
    for deg in range(156, 206):
        for frac in np.linspace(0.40, 0.78, 16):
            th = math.radians(float(deg) - 90.0)
            x = int(round(cx + radius * float(frac) * math.cos(th)))
            y = int(round(cy + radius * float(frac) * math.sin(th)))
            if 0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]:
                arr[y, x, 0] = 245
                arr[y, x, 1] = 245
                arr[y, x, 2] = 245
    for end in (float(tip), tail):
        for frac in np.linspace(0.46, 0.86, 22):
            for da in (-6.5, -5.5, -4.5, 4.5, 5.5, 6.5):
                _black(end, da, frac)
    return arr


def _paint_day_label(arr, outer_only=False):
    """底部 160°..200° 印中性白字，模拟「1天」。"""
    import numpy as np
    cx, cy = clock.DIAL_CENTER
    radius = clock.DIAL_RADIUS
    span = np.linspace(0.72, 0.96, 12) if outer_only else np.linspace(0.52, 0.96, 18)
    for deg in range(158, 204):
        for f in span:
            th = math.radians(float(deg) - 90.0)
            x = int(round(cx + radius * float(f) * math.cos(th)))
            y = int(round(cy + radius * float(f) * math.sin(th)))
            if 0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]:
                arr[y, x, 0] = 240
                arr[y, x, 1] = 240
                arr[y, x, 2] = 240


class WaterlineTests(unittest.TestCase):
    def test_three_bands(self):
        cases = (
            ("cutgrass", 9, "LOW"),
            ("cutgrass", 10, "SWEEP"),
            ("cutgrass", 39, "SWEEP"),
            ("cutgrass", 40, "FULL"),
            ("cutgrass", 45, "FULL"),
            ("flint", 2, "LOW"),
            ("flint", 3, "SWEEP"),
            ("flint", 40, "FULL"),
        )
        for pref, n, status in cases:
            row = waterline.evaluate_waterlines({"inventory": {pref: n}})[pref]
            self.assertEqual(row["status"], status, (pref, n, row))
            self.assertEqual(row["have"], n)
            self.assertEqual(row["need_to_safe"], max(0, row["safe"] - n))

    def test_sweep_and_low_drop_full_stack(self):
        snap = {"inventory": {"cutgrass": 9, "twigs": 40, "flint": 7}}
        self.assertEqual(waterline.sweep_targets(snap), {"cutgrass", "flint"})
        self.assertNotIn("twigs", waterline.sweep_targets(snap))
        # 燧石 low=3，7 已是顺手采，只有草还在紧缺线以下。
        self.assertEqual(waterline.low_targets(snap), ["cutgrass"])
        full = {"inventory": {"cutgrass": 40, "twigs": 45, "flint": 40}}
        self.assertEqual(waterline.sweep_targets(full), set())
        self.assertEqual(waterline.low_targets(full), [])
        # 缺口比例：燧石空比草缺 1 根更紧，树枝居中。
        ranked = waterline.low_targets({
            "inventory": {"flint": 0, "twigs": 5, "cutgrass": 9},
        })
        self.assertEqual(ranked, ["flint", "twigs", "cutgrass"])

    def test_protected_and_warehouse_not_carried(self):
        for pref in (
            "cutgrass", "twigs", "flint",
            "axe", "goldenaxe", "shovel", "goldenshovel", "torch",
            "cane", "orangestaff", "yellowamulet",
        ):
            self.assertTrue(waterline.is_protected(pref), pref)
        for pref in ("pinecone", "seeds", "spoiled_food"):
            self.assertFalse(waterline.is_protected(pref), pref)
        snap = {
            "inventory": {"torch": 1, "cutgrass": 12},
            "equipped": "torch",
            "warehouse": {"torch": 9, "cutgrass": 100, "flint": 40},
        }
        self.assertEqual(waterline.carried_count(snap, "torch"), 1)
        self.assertEqual(waterline.carried_count(snap, "cutgrass"), 12)
        self.assertEqual(waterline.carried_count(snap, "flint"), 0)
        hand = {"inventory": {}, "equipped": {"prefab": "axe", "dur": 10}}
        self.assertEqual(waterline.carried_count(hand, "axe"), 1)
        items = {
            "inventory_items": [
                {"prefab": "flint", "num": 7},
                {"prefab": "flint", "num": 30, "bag_type": 10},
            ],
        }
        self.assertEqual(waterline.carried_count(items, "flint"), 7)

    def test_format_brief(self):
        snap = {"inventory": {"cutgrass": 12, "twigs": 40, "flint": 5}}
        text = waterline.format_brief(waterline.evaluate_waterlines(snap))
        self.assertEqual(text, "草12(顺) 枝40(满) 燧5(顺)")
        self.assertEqual(waterline.replenish_target("cutgrass"), 16)
        self.assertEqual(waterline.replenish_target("twigs"), 30)
        self.assertEqual(waterline.replenish_target("flint"), 20)
        self.assertEqual(waterline.replenish_target("log"), 12)
        self.assertEqual(waterline.DEFAULT_WATERLINES["flint"]["safe"], 40)
        self.assertEqual(waterline.DEFAULT_WATERLINES["twigs"]["safe"], 40)
        self.assertEqual(waterline.DEFAULT_WATERLINES["cutgrass"]["safe"], 40)
        self.assertIn("燧<3", cortex.SYSTEM_PROMPT)
        self.assertNotIn("燧<8", cortex.SYSTEM_PROMPT)


class _Perc(object):
    def __init__(self, fast=None, full=None):
        self.fast = dict(fast or {})
        self.full = dict(full or {})
        self.full_args = []
        self.fast_calls = 0

    def read_fast(self):
        self.fast_calls += 1
        return dict(self.fast)

    def read_full(self, force=False, ttl=12.0):
        self.full_args.append((force, ttl))
        return dict(self.full)


def _sandbox_world():
    tree_near = {"id": 1, "prefab": "evergreen", "actions": [5], "dist": 3.0, "x": 1, "z": 2}
    tree_far = {"id": 2, "prefab": "evergreen", "actions": [5], "dist": 8.0, "x": 9, "z": 0}
    stump = {"id": 3, "prefab": "evergreen_stump", "actions": [11], "dist": 4.5, "x": 2, "z": 2}
    grass = {"id": 4, "prefab": "grass", "actions": [8], "dist": 1.2, "x": 0, "z": 1}
    twig = {"id": 5, "prefab": "sapling", "actions": [8], "dist": 2.4, "x": 2, "z": 0}
    flint = {"id": 6, "prefab": "flint", "actions": [9], "dist": 6.0, "x": 5, "z": 1}
    log = {"id": 7, "prefab": "log", "actions": [9], "dist": 1.0, "x": 0, "z": 0}
    berries = {"id": 8, "prefab": "berries", "actions": [8], "dist": 5.5, "x": 4, "z": 4}
    carrot = {"id": 9, "prefab": "carrot", "actions": [9], "dist": 3.3, "x": 3, "z": 1}
    dead = {"id": 10, "prefab": "grass_withered", "actions": [8], "dist": 0.4, "x": 0, "z": 0}
    rock = {"id": 11, "prefab": "rock1", "actions": [5], "dist": 2.0, "x": 8, "z": 8}
    bare_carrot = {"id": 12, "prefab": "carrot", "dist": 0.8, "x": 1, "z": 1}
    # 蜘蛛放到 10 格禁区外：本 fixture 校验的是分类计数与最近距离，
    # 危险树过滤由 test_nearby_summary_zero_trees_inside_danger_zone 单独覆盖。
    spider = {"id": 14, "prefab": "spider", "dist": 7.0, "hostile": True, "x": 40, "z": 40}
    hound = {"id": 13, "prefab": "hound", "dist": 9.0, "cls": "UnitCreature"}
    canary = {"id": 99, "prefab": "CANARY_NEARBY_UNIT", "dist": 1.1, "x": 3, "z": 3}
    nearby = [
        tree_near, stump, grass, twig, flint, log, berries, carrot,
        dead, rock, bare_carrot, spider, canary,
    ]
    items = [{"prefab": "CANARY_ITEM", "num": 1, "slot": i} for i in range(30)]
    items.append({"prefab": "axe", "num": 1, "dur": 40, "slot": 30})
    return {
        "scene_kind": "sandbox",
        "in_world": True,
        "hp": 140,
        "hunger": 160,
        "sanity": 120,
        "position": [10, 0, 20],
        "time_phase": "day",
        "equipped": {"prefab": "axe", "dur": 56},
        "inventory": {"cutgrass": 12, "twigs": 40, "flint": 5, "axe": 1, "log": 3},
        "inventory_items": items,
        "nearby": nearby,
        "choppable_trees": [tree_near, tree_far],
        "diggable_stumps": [stump],
        "hostiles": [hound],
        "bag_free_slots": 4,
        "warehouse": {"log": 20, "cutgrass": 80},
        "panel": None,
    }


class SensoryTests(unittest.TestCase):
    def test_observe_summary_clock_and_home_forced_none(self):
        calls = []

        def countdown():
            calls.append(1)
            return {
                "dial": True,
                "phase": "imminent_night",
                "pointer_deg": 298.0,
                "deg_to_night": 8.0,
                "est_secs_to_night": 10.7,
                "color": (164, 90, 82),
            }

        full = _sandbox_world()
        perc = _Perc(
            fast={"scene_kind": "sandbox", "hp": 140, "nearby": [{"prefab": "SHOULD_NOT_LEAK"}]},
            full=full,
        )
        sens = sensory.Sensory(perc, clock_countdown_fn=countdown)
        fast = sens.read_fast()
        self.assertNotIn("nearby", fast)
        self.assertEqual(perc.full_args, [])
        obs = sens.observe()
        self.assertEqual(perc.full_args, [(False, 8.0)])
        self.assertEqual(calls, [1])
        self.assertEqual(obs["time_phase"], "imminent_night")
        self.assertEqual(obs["clock"]["deg_to_night"], 8.0)
        self.assertEqual(obs["clock"]["est_secs_to_night"], 10.7)
        summary = obs["nearby_summary"]
        self.assertEqual(summary["trees"], {"count": 2, "nearest_dist": 3.0})
        self.assertEqual(summary["stumps"], {"count": 1, "nearest_dist": 4.5})
        self.assertEqual(summary["cutgrass"], {"count": 1, "nearest_dist": 1.2})
        self.assertEqual(summary["twigs"], {"count": 1, "nearest_dist": 2.4})
        self.assertEqual(summary["flint"], {"count": 1, "nearest_dist": 6.0})
        self.assertEqual(summary["log"], {"count": 1, "nearest_dist": 1.0})
        self.assertEqual(summary["food"], {"count": 2, "nearest_dist": 3.3})
        self.assertEqual(summary["hostiles"], {"count": 2, "nearest_dist": 7.0})
        self.assertEqual(obs["waterlines"]["flint"]["status"], "SWEEP")
        self.assertEqual(obs["low_prefabs"], [])
        self.assertIn("cutgrass", obs["sweep_prefabs"])
        self.assertNotIn("twigs", obs["sweep_prefabs"])
        # 原数组还在 observe 里，给小脑用；简报必须丢掉。
        self.assertIn("nearby", obs)
        self.assertIn("inventory_items", obs)

        home_calls = []

        def home_clock():
            home_calls.append(1)
            return {"dial": True, "phase": "night", "deg_to_night": 0.0}

        home = _Perc(full={
            "scene_kind": "home",
            "time_phase": "night",
            "hp": 40,
            "inventory": {"cutgrass": 5},
            "nearby": [{"prefab": "home_warehouse", "dist": 4}],
        })
        home_obs = sensory.Sensory(home, clock_countdown_fn=home_clock).observe()
        self.assertEqual(home_calls, [])
        self.assertIsNone(home_obs["time_phase"])
        self.assertIsNone(home_obs["clock"])

    def test_nearby_summary_zero_trees_inside_danger_zone(self):
        """皮层看到的 trees 计数必须和小脑同一口径：禁区里的树不算可砍。"""
        nest = {
            "id": 90, "prefab": "spiderden", "cls": "UnitCampItem",
            "actions": [6], "dist": 6.0, "x": 0.0, "z": 0.0,
        }
        coords = ((1, 1), (2, -2), (-3, 1), (4, 3), (-1, -4))
        trees = [
            {"id": i, "prefab": "evergreen", "actions": [5],
             "dist": 2.0 + i, "x": float(dx), "z": float(dz)}
            for i, (dx, dz) in enumerate(coords, 1)
        ]
        snap = {
            "scene_kind": "sandbox", "position": [20.0, 0.0, 20.0],
            "nearby": [nest], "hostile_nests": [nest],
            "choppable_trees": list(trees),
        }
        summary = sensory.nearby_summary(snap)
        self.assertEqual(summary["trees"], {"count": 0, "nearest_dist": None})
        self.assertEqual(summary["nests"]["count"], 1)
        # 禁区外再放一棵：只数安全那棵，证明不是一刀切清零。
        safe_tree = {
            "id": 99, "prefab": "evergreen", "actions": [5],
            "dist": 6.0, "x": 40.0, "z": 30.0,
        }
        snap["choppable_trees"] = list(trees) + [safe_tree]
        summary_safe = sensory.nearby_summary(snap)
        self.assertEqual(summary_safe["trees"], {"count": 1, "nearest_dist": 6.0})

    def test_brief_drops_raw_arrays_and_keeps_signals(self):
        full = _sandbox_world()
        perc = _Perc(full=full)
        sens = sensory.Sensory(perc, clock_countdown_fn=lambda: {
            "dial": True, "phase": "dusk", "pointer_deg": 240.0,
            "deg_to_night": 66.0, "est_secs_to_night": 88.0,
        })
        obs = sens.observe()
        brief = sens.brief_for_cortex(obs)
        dumped = json.dumps(brief, ensure_ascii=False)
        self.assertNotIn("nearby", brief)
        self.assertNotIn("inventory_items", brief)
        self.assertNotIn("CANARY", dumped)
        self.assertIn("nearby_summary", brief)
        self.assertEqual(brief["nearby_summary"]["trees"]["count"], 2)
        self.assertEqual(brief["nearby_summary"]["trees"]["nearest_dist"], 3.0)
        self.assertEqual(brief["waterline"], "草12(顺) 枝40(满) 燧5(顺)")
        self.assertEqual(brief["warehouse_log"], 20)
        self.assertEqual(brief["free_slots"], 4)
        self.assertEqual(brief["tool_dur"].get("axe"), 56.0)
        self.assertEqual(brief["clock"]["deg_to_night"], 66.0)
        self.assertEqual(brief["phase"], "dusk")
        self.assertLess(len(dumped), 1200)
        self.assertLess(len(dumped), len(json.dumps(obs, ensure_ascii=False, default=str)) / 2)

    def test_check_clock_only_sandbox(self):
        got = {"dial": True, "phase": "day", "deg_to_night": 200.0,
               "pointer_deg": 90.0, "est_secs_to_night": 266.7}
        sand = sensory.Sensory(
            _Perc(fast={"scene_kind": "sandbox"}),
            clock_countdown_fn=lambda: got,
        )
        self.assertEqual(sand.check_clock_only(), got)
        home = sensory.Sensory(
            _Perc(fast={"scene_kind": "home"}),
            clock_countdown_fn=lambda: got,
        )
        self.assertIsNone(home.check_clock_only())


def _healthy(**over):
    snap = {
        "scene_kind": "sandbox",
        "time_phase": "day",
        "hp": 140,
        "hunger": 160,
        "sanity": 140,
        "hostiles": [],
        "nearby": [],
        "panel": None,
        "inventory": {},
        "bag_free_slots": 10,
        "equipped": None,
    }
    snap.update(over)
    return snap


class ReflexShieldTests(unittest.TestCase):
    def setUp(self):
        self.shield = reflex_shield.ReflexShield()

    def test_day_and_normal_dusk_do_not_interrupt(self):
        day = _healthy(time_phase="day", inventory={"cutgrass": 0, "twigs": 0})
        self.assertIsNone(self.shield.evaluate(day))
        dusk = _healthy(
            time_phase="night",
            clock={"phase": "dusk", "deg_to_night": 40},
            inventory={"cutgrass": 0, "twigs": 0},
            equipped=None,
        )
        self.assertIsNone(self.shield.evaluate(dusk))
        # 新鲜轮盘说白天时，过期的 time_phase=night 也不许打断。
        stale = _healthy(
            time_phase="night",
            clock={"phase": "day", "deg_to_night": 200},
            inventory={},
        )
        self.assertIsNone(self.shield.evaluate(stale))

    def test_dusk_end_preps_one_torch_without_stopping_day(self):
        self.assertEqual(reflex_shield.PREP_TORCH_DEG, 30.0)
        day = _healthy(
            time_phase="day",
            clock={"phase": "day", "deg_to_night": 5},
            inventory={"cutgrass": 4, "twigs": 4},
            equipped=None,
        )
        # 距夜 5° 的 day 是盛夏极短黄昏，不是普通白天，要静默备火把。
        near = self.shield.evaluate(day)
        self.assertEqual(near.action, "prep_torch")
        self.assertIn("30", near.reason)
        early = _healthy(
            time_phase="dusk",
            clock={"phase": "dusk", "deg_to_night": 45},
            inventory={"cutgrass": 4, "twigs": 4},
            equipped=None,
        )
        self.assertIsNone(self.shield.evaluate(early))
        missing_clock = _healthy(
            time_phase="dusk",
            inventory={"cutgrass": 4, "twigs": 4},
            equipped=None,
        )
        self.assertIsNone(self.shield.evaluate(missing_clock))
        late = _healthy(
            time_phase="dusk",
            clock={"phase": "dusk", "deg_to_night": 25},
            inventory={"cutgrass": 4, "twigs": 4},
            equipped=None,
        )
        act = self.shield.evaluate(late)
        self.assertEqual(act.rule_id, "R1")
        self.assertEqual(act.action, "prep_torch")
        self.assertEqual(act.params.get("reason"), "craft_torch_before_night")
        self.assertIn("30", act.reason)
        lit = _healthy(
            time_phase="dusk",
            clock={"phase": "dusk", "deg_to_night": 25},
            inventory={"torch": 1, "cutgrass": 4, "twigs": 4},
        )
        self.assertIsNone(self.shield.evaluate(lit))
        dry = _healthy(
            time_phase="dusk",
            clock={"phase": "dusk", "deg_to_night": 25},
            inventory={"cutgrass": 1, "twigs": 0},
            equipped=None,
        )
        self.assertIsNone(self.shield.evaluate(dry))

    def test_imminent_and_night_hold_or_escape(self):
        lit = _healthy(
            time_phase="dusk",
            clock={"phase": "imminent_night", "deg_to_night": 8},
            inventory={"torch": 1, "cutgrass": 0, "twigs": 0},
        )
        act = self.shield.evaluate(lit)
        self.assertEqual(act.rule_id, "R1")
        self.assertEqual(act.action, "night_hold")
        self.assertEqual(act.params.get("reason"), "torch")

        mats = _healthy(
            time_phase="imminent_night",
            inventory={"cutgrass": 2, "twigs": 2},
            equipped=None,
        )
        act = self.shield.evaluate(mats)
        self.assertEqual(act.rule_id, "R1")
        self.assertEqual(act.action, "night_hold")
        self.assertEqual(act.params.get("reason"), "craft_torch")

        for phase in ("imminent_night", "night"):
            stranded = _healthy(
                time_phase=phase,
                inventory={"cutgrass": 1, "twigs": 0},
                equipped=None,
            )
            act = self.shield.evaluate(stranded)
            self.assertEqual(act.rule_id, "R1", phase)
            self.assertEqual(act.action, "escape_home", phase)

    def test_r0_face_hp_and_cooked_cap_not_raw(self):
        face = _healthy(
            hp=140, sanity=20,
            hostiles=[{"prefab": "hound", "dist": 4.5}],
            inventory={"green_cap_cooked": 1},
        )
        act = self.shield.evaluate(face)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")

        low = _healthy(hp=60, hostiles=[], time_phase="day", sanity=140)
        act = self.shield.evaluate(low)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        self.assertIsNone(self.shield.evaluate(_healthy(hp=61)))

        cooked = _healthy(sanity=45, hp=140, hunger=100, hostiles=[],
                          inventory={"green_cap_cooked": 1})
        act = self.shield.evaluate(cooked)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "eat_recovery")
        self.assertEqual(act.params.get("stat"), "sanity")
        self.assertEqual(act.params.get("prefab"), "green_cap_cooked")

        raw = _healthy(sanity=40, hp=140, hunger=100, hostiles=[],
                       inventory={"green_cap": 3})
        act = self.shield.evaluate(raw)
        self.assertEqual(act.action, "escape_home")
        self.assertNotEqual(act.params.get("prefab"), "green_cap")

        hungry_raw = _healthy(hunger=25, sanity=140, inventory={"green_cap": 3})
        act = self.shield.evaluate(hungry_raw)
        self.assertEqual(act.action, "escape_home")
        self.assertNotEqual(act.params.get("prefab"), "green_cap")

        fed = _healthy(hunger=25, inventory={"meatballs": 1})
        act = self.shield.evaluate(fed)
        self.assertEqual(act.action, "eat_recovery")
        self.assertEqual(act.params.get("prefab"), "meatballs")
        self.assertEqual(act.params.get("stat"), "hunger")

    def test_r2_panel_and_no_policy_coupling(self):
        blocked = _healthy(panel="craft")
        act = self.shield.evaluate(blocked)
        self.assertEqual(act.rule_id, "R2")
        self.assertEqual(act.action, "clear_panel")
        self.assertEqual(act.params.get("panel"), "craft")
        self.assertIsNone(self.shield.evaluate(_healthy(panel="waiting")))
        self.assertIsNone(self.shield.evaluate(_healthy(panel="loading")))

        home = {
            "scene_kind": "home",
            "home_level": 4,
            "hp": 20,
            "sanity": 10,
            "hunger": 10,
            "time_phase": "night",
            "panel": None,
            "hostiles": [{"prefab": "hound", "dist": 1.0}],
            "inventory": {},
        }
        self.assertIsNone(self.shield.evaluate(home))

        full = _healthy(
            bag_free_slots=0,
            inventory={"log": 400, "axe": 1, "twigs": 4, "flint": 4},
        )
        self.assertIsNone(self.shield.evaluate(full))

    def test_ground_unitcreature_is_not_r0_but_real_monster_is(self):
        decoys = []
        uid = 1
        for pref in (
            "flint", "flowers", "crow_build", "gold_nugget", "bee_build",
            "butterfly", "rabbit",
        ):
            for n in range(2):
                decoys.append({
                    "id": uid, "prefab": pref, "cls": "UnitCreature",
                    "dist": 1.5, "x": float(n), "z": 0.0,
                })
                uid += 1
        calm = _healthy(hp=140, sanity=140, hunger=160, nearby=decoys, hostiles=[])
        self.assertIsNone(self.shield.evaluate(calm))
        listed = _healthy(hostiles=[
            {"prefab": "flint", "cls": "UnitCreature", "dist": 1.0},
            {"prefab": "flowers", "cls": "UnitCreature", "dist": 1.2},
        ])
        self.assertIsNone(self.shield.evaluate(listed))
        legacy = _healthy(hostiles=[{"dist": 2.0}])
        legacy_act = self.shield.evaluate(legacy)
        self.assertEqual(legacy_act.rule_id, "R0")
        self.assertEqual(legacy_act.action, "escape_home")

        for pref in ("hound", "spider"):
            foe = _healthy(
                hp=140, sanity=140, hunger=160, hostiles=[],
                nearby=[{
                    "id": 1, "prefab": pref, "cls": "UnitCreature",
                    "dist": 3.0, "x": 3.0, "z": 0.0,
                }],
            )
            act = self.shield.evaluate(foe)
            self.assertIsNotNone(act, pref)
            self.assertEqual(act.rule_id, "R0", pref)
            self.assertEqual(act.action, "escape_home", pref)
        # 猎犬是高速追击怪：12 格内就撤，13 格才算还远。
        far = _healthy(nearby=[{
            "prefab": "hound", "cls": "UnitCreature", "dist": 13.0,
        }])
        self.assertIsNone(self.shield.evaluate(far))

    def test_r0_hunger_does_not_eat_twigs_or_raw_materials(self):
        shield = reflex_shield.ReflexShield(can_eat=True)
        snap = _healthy(
            hunger=20, sanity=140, hp=140, hostiles=[],
            inventory={
                "twigs": 16,
                "cutgrass": 33,
                "pinecone": 17,
                "acorn": 4,
                "spoiled_food": 6,
            },
        )
        act = shield.evaluate(snap)
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        self.assertNotEqual(act.params.get("prefab"), "twigs")
        self.assertNotIn(act.params.get("prefab"), {
            "twigs", "cutgrass", "pinecone", "acorn", "spoiled_food",
        })

    def test_can_eat_false_goes_home_even_with_real_food(self):
        shield = reflex_shield.ReflexShield(can_eat=False)
        bag = {"green_cap_cooked": 2, "meatballs": 1}
        hungry = _healthy(hunger=20, sanity=140, hp=140, hostiles=[], inventory=bag)
        act = shield.evaluate(hungry)
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        self.assertNotIn(act.params.get("prefab"), ("green_cap_cooked", "meatballs"))

        low_san = _healthy(sanity=30, hunger=160, hp=140, hostiles=[], inventory=dict(bag))
        act = shield.evaluate(low_san)
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        self.assertNotIn(act.params.get("prefab"), ("green_cap_cooked", "meatballs"))


def _res(ok=True, code="OK", reason="", delta=None):
    return SB.SkillResult(ok=ok, code=code, reason=reason, delta=delta or {})


class _Reg(object):
    def __init__(self, **skills):
        self._skills = skills

    def get(self, name):
        return self._skills.get(name)


class _FnSkill(object):
    def __init__(self, fn=None, name="skill"):
        self.fn = fn
        self.name = name
        self.calls = []

    def execute(self, snap=None, **kwargs):
        self.calls.append(("execute", kwargs))
        if self.fn is None:
            return _res(reason=self.name)
        return self.fn(snap, **kwargs)

    def escape_home(self, snap=None, **kwargs):
        self.calls.append(("escape_home", kwargs))
        if self.fn is None:
            return _res(reason="回家")
        return self.fn(snap, **kwargs)

    def eat_recovery(self, stat, prefab, snap=None, **kwargs):
        self.calls.append(("eat", stat, prefab))
        return _res(reason="吃 %s" % prefab, delta={stat: 1, "prefab": prefab})

    def rest_home(self, snap=None, **kwargs):
        self.calls.append(("rest_home", kwargs))
        if self.fn is None:
            return _res(reason="休息")
        return self.fn(snap, **kwargs)


class _World(object):
    def __init__(self, snap, phase="day"):
        self.snap = snap
        self.clock = {
            "dial": True,
            "phase": phase,
            "pointer_deg": 90.0,
            "deg_to_night": 200.0,
            "est_secs_to_night": 266.7,
        }
        self.invalidated = 0

    def observe(self, force=False, ttl=8.0, check_clock=True):
        if self.snap.get("scene_kind") == "sandbox":
            self.snap["clock"] = dict(self.clock)
            self.snap["time_phase"] = self.clock.get("phase")
        return self.snap

    def check_clock_only(self):
        if self.snap.get("scene_kind") != "sandbox":
            return None
        return dict(self.clock)

    def invalidate(self):
        self.invalidated += 1

    def read_fast(self):
        return {"scene_kind": self.snap.get("scene_kind")}


class _Sens(object):
    def __init__(self, world):
        self.world = world
        self.perception = world

    def observe(self, force=False, ttl=8.0, check_clock=True):
        return self.world.observe(force=force)

    def check_clock_only(self):
        return self.world.check_clock_only()


class _Move(object):
    def __init__(self, world, mode="ok"):
        self.world = world
        self.mode = mode
        self.calls = []
        self._walled = False

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        z = target[2] if len(target) > 2 else target[1]
        point = [float(target[0]), float(z)]
        self.calls.append(point)
        if self.mode == "wall" and not self._walled:
            self._walled = True
            return {"ok": False, "arrived": False, "off_route": True, "dist": 12.0}
        if self.mode == "always_wall":
            return {"ok": False, "arrived": False, "off_route": True, "dist": 8.0}
        self.world.snap["position"] = [point[0], 0.0, point[1]]
        if self.mode == "wall":
            self.world.snap["choppable_trees"] = [
                _tree(1, point[0] + 1, point[1]),
                _tree(2, point[0] + 2, point[1]),
            ]
        return {"ok": True, "arrived": True, "dist": 0.4}


def _tree(uid, x, z, dist=3.0):
    return {
        "id": uid, "prefab": "evergreen", "actions": [5],
        "dist": dist, "x": x, "z": z,
    }


def _unit(uid, pref, x, z, dist, actions=None):
    if actions is None:
        actions = [9] if pref in ("flint", "log") else [8]
    return {
        "id": uid, "prefab": pref, "actions": actions,
        "dist": dist, "x": x, "z": z,
    }


def _sandbox(**over):
    snap = {
        "scene_kind": "sandbox",
        "in_world": True,
        "hp": 140,
        "hunger": 160,
        "sanity": 140,
        "position": [0.0, 0.0, 0.0],
        "time_phase": "day",
        "panel": None,
        "hostiles": [],
        "nearby": [],
        "choppable_trees": [],
        "inventory": {
            "cutgrass": 20, "twigs": 20, "flint": 20, "axe": 1, "log": 0, "torch": 1,
        },
        "bag_free_slots": 8,
        "equipped": {"prefab": "axe", "dur": 40},
        "home_level": 4,
        "warehouse": {"log": 0},
    }
    snap.update(over)
    return snap


def _home(**over):
    snap = _sandbox(scene_kind="home", time_phase=None, choppable_trees=[], nearby=[])
    snap["clock"] = None
    snap.update(over)
    return snap


def _cb(world, skills, move=None, walls=None, explorer=None, now=1000.0, **kwargs):
    sens = _Sens(world)
    hip = kwargs.pop("hip", None) or hippocampus.Hippocampus(path=False)
    cb = muscle_memory.Cerebellum(
        sens, reflex_shield.ReflexShield(), hip, _Reg(**skills),
        move_skill=move, walls=walls, explorer=explorer,
        now_fn=lambda: now, night_poll_s=0.0, rest_poll_s=0.0, sweep_settle_s=0.0,
        **kwargs,
    )
    return cb, hip


class HippocampusTests(unittest.TestCase):
    def test_disk_roundtrip_and_memory_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "memory_v2.json")
            hip = hippocampus.Hippocampus(path=path, load=False)
            hip.set_goal("wood", 40, batch_logs=10)
            self.assertEqual(hip.record_deposit(6), 6)
            self.assertEqual(hip.record_deposit(0), 0)
            self.assertEqual(hip.record_deposit(-3), 0)
            self.assertEqual(hip.record_deposit(None), 0)
            self.assertEqual(hip.goal["deposited_logs"], 6)
            hip.record_forest([10, 0, 20], 5, now=100)
            hip.visited_cells = [[1, 2], [3, -4]]
            hip.blocked_cells = [[8, 8]]
            hip.record_event("chop", "卡住", ok=False, now=100)
            hip.save()
            self.assertFalse(os.path.exists(path + ".tmp"))
            with open(path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            self.assertEqual(loaded["goal"]["deposited_logs"], 6)
            hip2 = hippocampus.Hippocampus(path=path, load=True)
            self.assertEqual(hip2.goal["name"], "wood")
            self.assertEqual(hip2.goal["deposited_logs"], 6)
            self.assertEqual(hip2.goal["batch_logs"], 10)
            self.assertEqual(hip2.visited_cells, [[1, 2], [3, -4]])
            self.assertEqual(len(hip2.forests), 1)
            self.assertAlmostEqual(hip2.forests[0]["x"], 10.0)
            self.assertEqual(hip2.recent_events[-1]["kind"], "chop")
        mem = hippocampus.Hippocampus(path=False)
        self.assertIsNone(mem.path)
        mem.set_goal("a", 3)
        mem.record_deposit(1)
        self.assertEqual(mem.goal["deposited_logs"], 1)
        fresh = hippocampus.Hippocampus(load=False)
        self.assertTrue(str(fresh.path).endswith(os.path.join("config", "memory_v2.json")))

    def test_explorer_roundtrip_and_constructor_hydrate(self):
        hip = hippocampus.Hippocampus(path=False)
        ex = SP.MapExplorer()
        ex.visited.add((1, 2))
        ex.visited.add((-3, 4))
        ex.blocked.add((9, 9))
        ex.forests.append((12.0, 34.0))
        hip.sync_from_explorer(ex)
        self.assertIn([1, 2], hip.visited_cells)
        self.assertIn([-3, 4], hip.visited_cells)
        self.assertIn([9, 9], hip.blocked_cells)
        self.assertTrue(any(
            abs(row["x"] - 12.0) < 1e-6 and abs(row["z"] - 34.0) < 1e-6
            for row in hip.forests
        ))
        ex2 = SP.MapExplorer()
        hip.hydrate_explorer(ex2)
        self.assertIn((1, 2), ex2.visited)
        self.assertIn((-3, 4), ex2.visited)
        self.assertIn((9, 9), ex2.blocked)
        self.assertTrue(any(abs(pt[0] - 12.0) < 1e-6 and abs(pt[1] - 34.0) < 1e-6 for pt in ex2.forests))

        wood = SP.WoodcutSkill(swing_sleep=0)
        world = _World(_sandbox())
        cb, _hip = _cb(world, {"woodcut": wood}, hip=hip)
        self.assertIs(cb.explorer, wood.explorer)
        self.assertIs(cb.walls, wood.walls)
        self.assertIn((1, 2), cb.explorer.visited)
        self.assertIn((9, 9), cb.explorer.blocked)

    def test_forest_merge_clear_nearest_and_deposit_goal(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.record_forest([0, 0, 0], 4, now=1)
        hip.record_forest([10, 0, 0], 9, now=2)
        self.assertEqual(len(hip.forests), 1)
        self.assertEqual(hip.forests[0]["trees"], 9)
        self.assertAlmostEqual(hip.forests[0]["x"], 10.0)
        self.assertEqual(hip.forests[0]["ts"], 2)
        hip.record_forest([40, 0, 0], 3, now=3)
        self.assertEqual(len(hip.forests), 2)
        hip.record_forest([40, 0, 0], 0, now=4)
        self.assertEqual(len(hip.forests), 1)
        self.assertAlmostEqual(hip.forests[0]["x"], 10.0)
        near = hip.nearest_forest([0, 0, 0])
        self.assertIsNotNone(near)
        self.assertGreaterEqual(near["trees"], 2)
        self.assertIsNone(hippocampus.Hippocampus(path=False).nearest_forest([1, 0, 1]))

        hip.set_goal("wood", 10, batch_logs=4)
        hip.record_deposit(4)
        hip.add_stat("trees_chopped", 3)
        hip.set_goal("wood", 12)
        self.assertEqual(hip.goal["deposited_logs"], 4)
        self.assertEqual(hip.stats["trees_chopped"], 3)
        self.assertEqual(hip.goal["target_logs"], 12)
        self.assertEqual(hip.goal["batch_logs"], 4)
        self.assertFalse(hip.goal_done())
        hip.set_goal("stone", 5)
        self.assertEqual(hip.goal["deposited_logs"], 0)
        self.assertEqual(hip.stats["trees_chopped"], 0)
        self.assertEqual(len(hip.forests), 1)
        hip.record_deposit(5)
        self.assertTrue(hip.goal_done())
        hip.set_goal("zero", 0)
        hip.record_deposit(9)
        self.assertFalse(hip.goal_done())

    def test_audit_events_and_brief_has_no_cell_arrays(self):
        hip = hippocampus.Hippocampus(path=False)
        self.assertTrue(hip.needs_waterline_audit(180, now=1000))
        hip.mark_waterline_audit(now=1000)
        self.assertFalse(hip.needs_waterline_audit(180, now=1179))
        self.assertTrue(hip.needs_waterline_audit(180, now=1180))
        hip.set_goal("wood", 40, batch_logs=8)
        for i in range(30):
            hip.visited_cells.append([i, i])
        hip.blocked_cells.append([7, 8])
        hip.record_forest([5, 0, 6], 4, now=1)
        for i in range(12):
            hip.record_event("e", "n%d" % i, ok=True, now=i)
        self.assertEqual(len(hip.recent_events), 10)
        self.assertEqual(hip.recent_events[-1]["summary"], "n11")
        brief = hip.brief_for_cortex([0, 0, 0])
        dumped = json.dumps(brief, ensure_ascii=False)
        self.assertNotIn("visited_cells", brief)
        self.assertNotIn("blocked_cells", brief)
        self.assertNotIn("visited_cells", dumped)
        self.assertNotIn("[29, 29]", dumped)
        self.assertEqual(brief["visited_count"], 30)
        self.assertEqual(brief["blocked_count"], 1)
        self.assertEqual(brief["forest_count"], 1)
        self.assertEqual(brief["nearest_forest"]["trees"], 4)
        self.assertAlmostEqual(brief["nearest_forest"]["x"], 5.0)
        self.assertEqual(len(brief["recent_events"]), 3)
        self.assertEqual(brief["recent_events"][-1]["summary"], "n11")
        self.assertEqual(brief["goal"]["target_logs"], 40)
        self.assertLess(len(dumped), 2500)


class CerebellumTests(unittest.TestCase):
    def test_sweep_nearby_habits(self):
        snap = _sandbox(
            inventory={"cutgrass": 5, "twigs": 5, "flint": 5, "axe": 1, "log": 0},
            bag_free_slots=6,
            nearby=[
                _unit(1, "log", 1, 0, 1.0),
                _unit(2, "grass", 2, 0, 2.0),
                _unit(3, "sapling", 0, 3, 3.0),
                _unit(4, "flint", 0, -4, 4.0),
                _unit(5, "grass", 0, 15, 15.0),
                _unit(6, "flint", 6, 0, 6.0),
            ],
        )
        world = _World(snap)
        walls = SP.BlockedSectorMemory()
        now = 5000.0
        walls.record((0, 0), (8, 0), now)
        move = _Move(world)
        cb, hip = _cb(world, {}, move=move, walls=walls, now=now)
        got = cb.sweep_nearby(snap, radius=8.0, max_picks=4)
        self.assertEqual(got["picks"], 4)
        self.assertGreaterEqual(got["swept"].get("cutgrass", 0), 1)
        self.assertGreaterEqual(got["swept"].get("twigs", 0), 1)
        self.assertGreaterEqual(got["swept"].get("flint", 0), 1)
        self.assertGreaterEqual(got["swept"].get("log", 0), 1)
        walked = {(round(p[0], 1), round(p[1], 1)) for p in move.calls}
        self.assertNotIn((0.0, 15.0), walked)
        self.assertNotIn((6.0, 0.0), walked)
        self.assertEqual(hip.stats["swept"]["cutgrass"], got["swept"]["cutgrass"])

        full = _sandbox(
            inventory={"cutgrass": 39, "twigs": 40, "flint": 40, "axe": 1},
            bag_free_slots=5,
            nearby=[
                _unit(11, "grass", 2, 0, 2.0),
                _unit(12, "grass", 3, 0, 3.0),
            ],
        )
        world2 = _World(full)
        move2 = _Move(world2)
        cb2, _hip2 = _cb(world2, {}, move=move2, now=now)
        got2 = cb2.sweep_nearby(full, radius=8.0, max_picks=4)
        self.assertEqual(got2["picks"], 1)
        self.assertEqual(len(move2.calls), 1)
        self.assertGreaterEqual(waterline.carried_count(full, "cutgrass"), 40)
        self.assertIsNone(got2["reflex"])

    def test_sweep_off_route_marks_wall(self):
        snap = _sandbox(nearby=[_unit(1, "grass", 4, 0, 4.0)])
        world = _World(snap)
        walls = SP.BlockedSectorMemory()
        move = _Move(world, mode="always_wall")
        cb, hip = _cb(world, {}, move=move, walls=walls, now=5000.0)
        got = cb.sweep_nearby(snap, radius=8.0, max_picks=2)
        self.assertEqual(got["picks"], 0)
        self.assertTrue(walls.is_blocked((0, 0), (4, 0), 5000.0))
        self.assertTrue(hip.blocked_cells)

    def _chopper(self, world, per_log=2, break_axe=False, night_after=False):
        def chop(snap=None, **kwargs):
            trees = world.snap.get("choppable_trees") or []
            if trees:
                trees.pop(0)
            inv = world.snap.setdefault("inventory", {})
            inv["log"] = int(inv.get("log") or 0) + per_log
            if break_axe:
                inv["axe"] = 0
                world.snap["equipped"] = None
            if night_after:
                world.clock["phase"] = "imminent_night"
                world.clock["deg_to_night"] = 6.0
            return _res(reason="砍倒", delta={"log": per_log, "stumps_dug": 1})
        return chop

    def test_harvest_dusk_continues_and_batch_or_bag(self):
        trees = [_tree(1, 3, 0), _tree(2, 4, 1)]
        world = _World(_sandbox(
            choppable_trees=trees,
            inventory={"cutgrass": 0, "twigs": 0, "flint": 0, "axe": 1, "log": 0},
            time_phase="dusk",
        ), phase="dusk")
        wood = _FnSkill(self._chopper(world), "woodcut")
        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        cb, hip = _cb(world, {
            "woodcut": wood, "night_hold": night, "escape_home": escape,
            "eat_recovery": _FnSkill(), "clear_panel": _FnSkill(),
        })
        got = cb.harvest_forest(target_logs=20, max_trees=5)
        self.assertNotEqual(got.stop_reason, "REFLEX")
        self.assertEqual(got.stop_reason, "NO_TARGET")
        self.assertEqual(len(wood.calls), 2)
        self.assertEqual(night.calls, [])
        self.assertEqual(escape.calls, [])
        self.assertEqual(hip.stats["trees_chopped"], 2)
        self.assertEqual(hip.stats["stumps_dug"], 2)
        self.assertEqual(got.delta["log"], 4)

        bag_world = _World(_sandbox(bag_free_slots=2, choppable_trees=[_tree(1, 1, 1)]))
        bag_wood = _FnSkill(self._chopper(bag_world), "woodcut")
        cb_bag, _hip = _cb(bag_world, {"woodcut": bag_wood})
        bag = cb_bag.harvest_forest(target_logs=20)
        self.assertEqual(bag.stop_reason, "BAG_FULL")
        self.assertEqual(bag_wood.calls, [])

        batch_world = _World(_sandbox(
            inventory={"axe": 1, "log": 5, "twigs": 10, "flint": 10, "cutgrass": 10},
        ))
        batch_wood = _FnSkill(self._chopper(batch_world), "woodcut")
        cb_batch, _hip = _cb(batch_world, {"woodcut": batch_wood})
        batch = cb_batch.harvest_forest(target_logs=5)
        self.assertEqual(batch.stop_reason, "BATCH_REACHED")
        self.assertEqual(batch_wood.calls, [])

        mid = _World(_sandbox(
            choppable_trees=[_tree(1, 1, 0), _tree(2, 2, 0), _tree(3, 3, 0)],
            inventory={"axe": 1, "log": 0, "twigs": 10, "flint": 10, "cutgrass": 10},
        ))
        mid_wood = _FnSkill(self._chopper(mid, per_log=2), "woodcut")
        cb_mid, _hip = _cb(mid, {"woodcut": mid_wood})
        mid_got = cb_mid.harvest_forest(target_logs=4, max_trees=6)
        self.assertEqual(mid_got.stop_reason, "BATCH_REACHED")
        self.assertEqual(len(mid_wood.calls), 2)

    def test_harvest_recrafts_axe_and_reflex_on_imminent_night(self):
        world = _World(_sandbox(
            choppable_trees=[_tree(1, 2, 0), _tree(2, 3, 0), _tree(3, 4, 0)],
            inventory={"axe": 1, "twigs": 4, "flint": 4, "cutgrass": 12, "log": 0, "torch": 1},
            equipped={"prefab": "axe", "dur": 8},
        ))
        craft = _FnSkill(name="craft_axe")

        def craft_fn(snap=None, **kwargs):
            inv = world.snap["inventory"]
            inv["axe"] = int(inv.get("axe") or 0) + 1
            inv["twigs"] = int(inv.get("twigs") or 0) - 1
            inv["flint"] = int(inv.get("flint") or 0) - 1
            world.snap["equipped"] = {"prefab": "axe", "dur": 20}
            return _res(reason="造斧", delta={"axe": 1})

        craft.fn = craft_fn
        wood = _FnSkill(self._chopper(world, break_axe=True), "woodcut")
        cb, hip = _cb(world, {"woodcut": wood, "craft_axe": craft})
        got = cb.harvest_forest(target_logs=30, max_trees=6)
        self.assertGreaterEqual(len(wood.calls), 2)
        self.assertGreaterEqual(len(craft.calls), 1)
        self.assertGreaterEqual(hip.stats["trees_chopped"], 2)
        self.assertGreaterEqual(hip.stats["crafted"].get("axe", 0), 1)
        self.assertNotEqual(got.stop_reason, "REFLEX")

        night_world = _World(_sandbox(
            choppable_trees=[_tree(1, 2, 0), _tree(2, 3, 1)],
            inventory={"axe": 1, "twigs": 4, "flint": 4, "cutgrass": 4, "log": 0, "torch": 1},
        ))
        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        night_wood = _FnSkill(self._chopper(night_world, night_after=True), "woodcut")
        cb_night, hip_night = _cb(
            night_world,
            {"woodcut": night_wood, "night_hold": night, "escape_home": escape},
            max_night_polls=3,
        )
        reflex = cb_night.harvest_forest(target_logs=20, max_trees=5)
        self.assertEqual(reflex.stop_reason, "REFLEX")
        self.assertEqual(reflex.reflex.action, "night_hold")
        self.assertEqual(len(night_wood.calls), 1)
        self.assertEqual(len(night.calls), 1)
        self.assertEqual(escape.calls, [])
        self.assertGreaterEqual(hip_night.stats["reflex_interrupts"], 1)

    def test_harvest_preps_torch_then_keeps_chopping(self):
        world = _World(_sandbox(
            choppable_trees=[_tree(1, 2, 0), _tree(2, 3, 0)],
            inventory={"axe": 1, "torch": 0, "cutgrass": 6, "twigs": 6, "flint": 4, "log": 0},
            equipped={"prefab": "axe", "dur": 40},
        ), phase="dusk")
        world.clock["phase"] = "dusk"
        world.clock["deg_to_night"] = 25.0

        def craft_torch(snap=None, **kwargs):
            inv = world.snap.setdefault("inventory", {})
            inv["torch"] = int(inv.get("torch") or 0) + 1
            return _res(reason="造火把", delta={"torch": 1})

        craft = _FnSkill(craft_torch, "craft_torch")
        wood = _FnSkill(self._chopper(world), "woodcut")
        night = _FnSkill(name="night_hold")
        cb, hip = _cb(world, {
            "woodcut": wood, "craft_torch": craft, "night_hold": night,
        })
        got = cb.harvest_forest(target_logs=20, max_trees=5)
        self.assertNotEqual(got.stop_reason, "REFLEX", got)
        self.assertEqual(len(wood.calls), 2)
        self.assertEqual(len(craft.calls), 1)
        self.assertEqual(night.calls, [])
        self.assertGreaterEqual(hip.stats.get("reflex_interrupts", 0), 1)
        self.assertEqual(hip.stats.get("cortex_calls", 0), 0)
        self.assertGreaterEqual(waterline.carried_count(world.snap, "torch"), 1)

    def test_explore_cliff_forest_and_replenish(self):
        cliff = _World(_sandbox(
            inventory={"cutgrass": 20, "twigs": 20, "flint": 20, "axe": 1, "log": 0},
            choppable_trees=[],
        ))
        move = _Move(cliff, mode="wall")
        walls = SP.BlockedSectorMemory()
        cb, hip = _cb(cliff, {}, move=move, walls=walls, now=1000.0)
        got = cb.explore_and_replenish(mode="forest", max_steps=4)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertGreaterEqual(len(move.calls), 2)
        self.assertTrue(cb.explorer.blocked)
        self.assertTrue(walls.is_blocked((0, 0), move.calls[0], 1000.0))
        self.assertTrue(hip.blocked_cells)
        self.assertGreaterEqual(hip.brief_for_cortex(cliff.snap["position"])["forest_count"], 1)
        self.assertGreaterEqual(hip.nearest_forest(cliff.snap["position"])["trees"], 2)

        found = _World(_sandbox(choppable_trees=[_tree(1, 2, 1), _tree(2, 3, 1)]))
        move_found = _Move(found)
        cb_found, hip_found = _cb(found, {}, move=move_found, now=1000.0)
        got_found = cb_found.explore_and_replenish(mode="forest", max_steps=4)
        self.assertEqual(got_found.stop_reason, "DONE")
        self.assertEqual(move_found.calls, [])
        self.assertGreaterEqual(len(hip_found.forests), 1)

        replen = _World(_sandbox(
            inventory={"cutgrass": 9, "twigs": 20, "flint": 18, "axe": 1, "log": 0},
            nearby=[
                _unit(1, "grass", 2, 0, 2.0),
                _unit(2, "flint", 0, 3, 3.0),
                _unit(3, "flint", 0, -3, 3.2),
                _unit(4, "flint", 0, 30, 30.0),
            ],
            choppable_trees=[],
        ))
        move_r = _Move(replen)
        cb_r, hip_r = _cb(replen, {}, move=move_r, now=1000.0)
        got_r = cb_r.explore_and_replenish(mode="replenish", focus=["flint"], max_steps=4)
        self.assertEqual(got_r.stop_reason, "DONE")
        self.assertGreaterEqual(waterline.carried_count(replen.snap, "flint"), 20)
        self.assertGreaterEqual(hip_r.stats["swept"].get("cutgrass", 0), 1)
        self.assertLess(waterline.carried_count(replen.snap, "flint"), 21)
        self.assertTrue(move_r.calls)

    def test_explore_forest_keeps_walking_when_trees_all_in_danger_zone(self):
        """Run #9 Cycle 12~19：5 棵活树全在蜘蛛巢 10 格禁区里。

        旧口径直接数 choppable_trees，step 0 就报「发现活树林 5 棵」，皮层
        转头调 harvest_forest 又被 woodcut 判 NO_TARGET，两个宏原地乒乓。
        现在必须真的往前探，且绝不把这片危险林记成安全地标。
        """
        nest = {
            "id": 90, "prefab": "spiderden", "cls": "UnitCampItem",
            "actions": [6], "dist": 30.0, "x": 0.0, "z": 0.0,
        }
        trees = [
            _tree(1, 2, 1), _tree(2, 3, -2), _tree(3, -2, 3),
            _tree(4, 4, 4), _tree(5, -4, 1),
        ]
        world = _World(_sandbox(
            position=[20.0, 0.0, 20.0], nearby=[nest],
            hostile_nests=[nest], choppable_trees=trees,
        ))
        move = _Move(world)
        cb, hip = _cb(world, {}, move=move, now=1000.0)
        self.assertEqual(cb._safe_tree_count(world.snap), 0)
        got = cb.explore_and_replenish(mode="forest", max_steps=4)
        self.assertEqual(got.stop_reason, "NO_TARGET")
        self.assertNotIn("发现活树林", str(got.summary))
        self.assertGreaterEqual(
            len(move.calls), 2, "危险林不该让角色站在原地空转",
        )
        self.assertEqual(hip.forests, [])

    def test_explore_forest_done_when_three_trees_far_from_danger(self):
        """3 棵活树离敌怪/巢穴 >15 格：照旧在 step 0 识别成安全活树林。"""
        nest = {
            "id": 90, "prefab": "spiderden", "cls": "UnitCampItem",
            "actions": [6], "dist": 30.0, "x": 40.0, "z": 40.0,
        }
        trees = [_tree(1, 5, 5), _tree(2, 7, 8), _tree(3, 4, -6)]
        world = _World(_sandbox(
            nearby=[nest], hostile_nests=[nest], choppable_trees=trees,
        ))
        move = _Move(world)
        cb, hip = _cb(world, {}, move=move, now=1000.0)
        self.assertEqual(cb._safe_tree_count(world.snap), 3)
        got = cb.explore_and_replenish(mode="forest", max_steps=4)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(got.summary, "发现活树林 3 棵")
        self.assertEqual(move.calls, [])
        self.assertEqual([row["trees"] for row in hip.forests], [3])

    def test_explore_forest_min_steps_forces_walk_past_coast_trees(self):
        """隔海对岸有 >=3 棵活树时，min_steps=2 必须先走满 2 步才判 DONE。"""
        trees = [_tree(1, 5, 5), _tree(2, 7, 8), _tree(3, 4, -6)]
        world = _World(_sandbox(choppable_trees=trees))
        move = _Move(world)
        cb, hip = _cb(world, {}, move=move, now=1000.0)
        got = cb.explore_and_replenish(mode="forest", max_steps=4, min_steps=2)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(got.steps, 2)
        self.assertEqual(len(move.calls), 2)
        self.assertEqual(got.summary, "发现活树林 3 棵")

    def test_explore_forest_default_min_steps_keeps_zero_step_done(self):
        """min_steps 默认 0：视野里已有安全活树林时仍在 step 0 立刻 DONE。"""
        trees = [_tree(1, 5, 5), _tree(2, 7, 8), _tree(3, 4, -6)]
        world = _World(_sandbox(choppable_trees=trees))
        move = _Move(world)
        cb, hip = _cb(world, {}, move=move, now=1000.0)
        got = cb.explore_and_replenish(mode="forest", max_steps=4)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(got.steps, 0)
        self.assertEqual(move.calls, [])
        self.assertEqual(got.summary, "发现活树林 3 棵")

    def test_replenish_picks_visible_19_forest_stays_at_8(self):
        visible = _unit(1, "flint", 19, 0, 19.0)
        visible["cls"] = "UnitCreature"
        world = _World(_sandbox(
            inventory={"cutgrass": 20, "twigs": 20, "flint": 19, "axe": 1, "log": 0},
            nearby=[visible],
            choppable_trees=[],
        ))
        move = _Move(world)
        cb, _hip = _cb(world, {}, move=move, now=1000.0)
        got = cb.explore_and_replenish(mode="replenish", focus=["flint"], max_steps=4)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertGreaterEqual(waterline.carried_count(world.snap, "flint"), 20)
        self.assertEqual(
            [(round(p[0], 1), round(p[1], 1)) for p in move.calls],
            [(19.0, 0.0)],
        )

        forest = _World(_sandbox(
            inventory={"cutgrass": 5, "twigs": 20, "flint": 5, "axe": 1, "log": 0},
            nearby=[
                _unit(1, "grass", 0, 6, 6.0),
                _unit(2, "flint", 19, 0, 19.0),
            ],
            choppable_trees=[],
        ))
        move_f = _Move(forest)
        cb_f, _hip_f = _cb(forest, {}, move=move_f, now=1000.0)
        got_f = cb_f.explore_and_replenish(mode="forest", max_steps=1, sweep_radius=8.0)
        self.assertNotEqual(got_f.stop_reason, "DONE")
        self.assertEqual(waterline.carried_count(forest.snap, "flint"), 5)
        self.assertGreaterEqual(waterline.carried_count(forest.snap, "cutgrass"), 6)
        walked_f = [(round(p[0], 1), round(p[1], 1)) for p in move_f.calls]
        self.assertNotIn((19.0, 0.0), walked_f)

    def test_replenish_met_at_flint_target_twenty_and_twigs_thirty(self):
        short = {"inventory": {"flint": 19, "cutgrass": 16, "twigs": 29}}
        met = {"inventory": {"flint": 20, "cutgrass": 16, "twigs": 30}}
        cb, _hip = _cb(_World(_sandbox()), {})
        self.assertFalse(cb._replenish_met(short, ["flint"]))
        self.assertTrue(cb._replenish_met(met, ["flint"]))
        self.assertFalse(cb._replenish_met({"inventory": {"flint": 6}}, ["flint"]))
        self.assertFalse(cb._replenish_met({"inventory": {"twigs": 29}}, ["twigs"]))
        self.assertTrue(cb._replenish_met({"inventory": {"twigs": 30}}, ["twigs"]))
        self.assertFalse(cb._replenish_met({"inventory": {"cutgrass": 15}}, None))
        self.assertTrue(cb._replenish_met(
            {"inventory": {"cutgrass": 16, "twigs": 30, "flint": 20}}, None,
        ))
        world = _World(_sandbox(
            inventory={"cutgrass": 20, "twigs": 30, "flint": 20, "axe": 1, "log": 0},
            nearby=[],
            choppable_trees=[],
        ))
        cb_done, _hip_done = _cb(world, {}, now=1000.0)
        got = cb_done.explore_and_replenish(mode="replenish", focus=["flint"], max_steps=4)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(waterline.carried_count(world.snap, "flint"), 20)

    def test_home_pitstop_deposit_junk_rest_and_wrong_scene(self):
        home = _World(_home(
            inventory={
                "log": 7, "cutgrass": 12, "twigs": 11, "flint": 9,
                "axe": 1, "pinecone": 4,
            },
            bag_free_slots=3,
            warehouse={"log": 20},
            hp=50, hunger=50, sanity=50, home_level=4,
        ))

        def deposit(snap=None, **kwargs):
            targets = kwargs.get("targets") or kwargs.get("prefabs") or ["log"]
            for pref in targets:
                self.assertNotIn(pref, waterline.RESERVE_PROTECTED)
            n = int(snap["inventory"].get("log") or 0)
            before = int(snap["warehouse"].get("log") or 0)
            snap["inventory"]["log"] = 0
            snap["warehouse"]["log"] = before + n
            return _res(reason="入库", delta={"deposited": n})

        def clear(snap=None, **kwargs):
            targets = kwargs.get("targets") or kwargs.get("prefabs") or []
            for pref in targets:
                self.assertNotIn(pref, waterline.RESERVE_PROTECTED)
            for junk in ("pinecone", "seeds", "spoiled_food"):
                snap["inventory"].pop(junk, None)
            snap["bag_free_slots"] = 8
            return _res(reason="清杂物")

        def rest(snap=None, **kwargs):
            snap["hp"] = min(150, int(snap["hp"]) + 40)
            snap["hunger"] = min(150, int(snap["hunger"]) + 40)
            snap["sanity"] = min(200, int(snap["sanity"]) + 40)
            return _res(reason="休息")

        house = _FnSkill(deposit, "warehouse_deposit")
        bag = _FnSkill(clear, "free_bag_slots")
        sleeper = _FnSkill(rest, "rest_home")
        cb, hip = _cb(home, {
            "warehouse_deposit": house,
            "free_bag_slots": bag,
            "rest_home": sleeper,
        }, now=2000.0)
        got = cb.home_pitstop()
        self.assertEqual(got.stop_reason, "DONE")
        self.assertTrue(got.ok)
        self.assertEqual(hip.goal.get("deposited_logs", hip.goal["deposited_logs"]), 7)
        self.assertEqual(hip.goal["deposited_logs"], 7)
        self.assertEqual(home.snap["inventory"]["cutgrass"], 12)
        self.assertEqual(home.snap["inventory"]["twigs"], 11)
        self.assertEqual(home.snap["inventory"]["flint"], 9)
        self.assertEqual(home.snap["inventory"]["axe"], 1)
        self.assertNotIn("pinecone", home.snap["inventory"])
        self.assertGreaterEqual(home.snap["hp"], 130)
        self.assertGreaterEqual(home.snap["hunger"], 130)
        self.assertGreaterEqual(home.snap["sanity"], 120)
        self.assertGreaterEqual(len(sleeper.calls), 2)
        self.assertLess(len(sleeper.calls), 25)
        self.assertFalse(hip.needs_waterline_audit(180, now=2000.0))

        fake_home = _World(_home(
            inventory={"log": 5, "cutgrass": 10, "twigs": 10, "flint": 10, "axe": 1},
            bag_free_slots=8,
            hp=150, hunger=150, sanity=150,
            warehouse={"log": 3},
        ))
        fake = _FnSkill(
            lambda snap=None, **k: _res(ok=False, code="NO_TARGET", reason="假入库", delta={"deposited": 0}),
            "warehouse_deposit",
        )
        cb_fake, hip_fake = _cb(fake_home, {"warehouse_deposit": fake}, now=2000.0)
        hip_fake.set_goal("wood", 20)
        fake_got = cb_fake.home_pitstop(clear_junk=False, rest=False)
        self.assertEqual(fake_got.stop_reason, "DONE")
        self.assertEqual(hip_fake.goal["deposited_logs"], 0)
        self.assertEqual(len(fake.calls), 1)

        sand = _World(_sandbox())
        house2 = _FnSkill(name="warehouse_deposit")
        cb_bad, hip_bad = _cb(sand, {"warehouse_deposit": house2})
        wrong = cb_bad.home_pitstop()
        self.assertEqual(wrong.stop_reason, "WRONG_SCENE")
        self.assertEqual(house2.calls, [])
        self.assertTrue(hip_bad.needs_waterline_audit(180, now=1000.0))

    def test_run_macro_dispatch_and_unknown(self):
        home = _World(_home(hp=150, hunger=150, sanity=150, bag_free_slots=8, inventory={"log": 0}))
        cb, hip = _cb(home, {})
        got = cb.run_macro("home_pitstop", {
            "deposit_logs": False, "clear_junk": False, "rest": False,
        })
        self.assertTrue(got.ok)
        self.assertEqual(got.stop_reason, "DONE")
        bad = cb.run_macro("sudo_rm")
        self.assertFalse(bad.ok)
        self.assertEqual(bad.stop_reason, "BLOCKED")
        self.assertIn("未知宏", bad.summary)
        self.assertIn("sudo_rm", bad.summary)
        mismatch = cb.run_macro("goto_landmark", {"nope": 1})
        self.assertEqual(mismatch.stop_reason, "BLOCKED")
        # cortex_calls 只在真正问大脑时累加，宏分派本身不加。
        self.assertEqual(hip.stats["cortex_calls"], 0)

    def test_reflex_no_torch_falls_back_home(self):
        world = _World(_sandbox(
            inventory={"torch": 1, "axe": 1, "twigs": 0, "flint": 0, "cutgrass": 0, "log": 0},
            choppable_trees=[_tree(1, 1, 1)],
        ), phase="imminent_night")
        night = _FnSkill(
            lambda snap=None, **k: _res(ok=False, code="NO_TORCH_MATERIAL", reason="没火把"),
            "night_hold",
        )
        escape = _FnSkill(name="escape_home")
        wood = _FnSkill(name="woodcut")
        cb, hip = _cb(world, {
            "night_hold": night, "escape_home": escape, "woodcut": wood,
        }, max_night_polls=2)
        got = cb.harvest_forest()
        self.assertEqual(got.stop_reason, "REFLEX")
        self.assertEqual(got.reflex.action, "night_hold")
        self.assertEqual(len(night.calls), 1)
        self.assertEqual(len(escape.calls), 1)
        self.assertEqual(wood.calls, [])
        self.assertGreaterEqual(hip.stats["escapes"], 1)

    def test_walk_pos_fn_reads_live_fast_position(self):
        class _Live(object):
            def __init__(self):
                self.fast_calls = 0
                self.track = [[0.0, 0.0, 0.0], [4.0, 0.0, 1.0], [8.0, 0.0, 2.0]]

            def read_fast(self):
                idx = min(self.fast_calls, len(self.track) - 1)
                pos = self.track[idx]
                self.fast_calls += 1
                return {"scene_kind": "sandbox", "position": list(pos), "hp": 140}

            def observe(self, force=False, **kwargs):
                return {"scene_kind": "sandbox", "position": [0.0, 0.0, 0.0]}

            def check_clock_only(self):
                return {"dial": True, "phase": "day"}

        class _Probe(object):
            def __init__(self):
                self.seen = []

            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                for _ in range(3):
                    self.seen.append(list(pos_fn()))
                return {"ok": True, "arrived": True, "dist": 0.2}

        sens = _Live()
        move = _Probe()
        frozen = {"scene_kind": "sandbox", "position": [0.0, 0.0, 0.0], "hp": 140}
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(), move_skill=move, now_fn=lambda: 1000.0,
        )
        cb._walk(frozen, [20.0, 0.0, 0.0], arrive=1.2, max_steps=3)
        self.assertGreaterEqual(sens.fast_calls, 3)
        self.assertEqual(move.seen[0][0], 0.0)
        self.assertEqual(move.seen[1][0], 4.0)
        self.assertEqual(move.seen[2][0], 8.0)
        # 快读同时把最新坐标同步回 obs；走路决策仍以每步快读为准，不靠冻结帧。
        self.assertEqual(frozen["position"], [8.0, 0.0, 2.0])

    def test_night_hold_relights_then_escapes_when_torch_dies(self):
        snap = {
            "scene_kind": "sandbox", "hp": 140, "hunger": 150, "sanity": 140,
            "position": [0.0, 0.0, 0.0], "equipped": None,
            "inventory": {"torch": 0, "cutgrass": 0, "twigs": 0},
            "time_phase": "night",
        }

        class _Clock(object):
            def __init__(self, fast):
                self.fast = fast
                self.observes = 0

            def read_fast(self):
                return dict(self.fast)

            def observe(self, force=False, **kwargs):
                self.observes += 1
                return snap

            def check_clock_only(self):
                return {"dial": True, "phase": "night", "deg_to_night": 0.0}

        night = _FnSkill(name="night_hold")

        def night_fn(obs=None, **kwargs):
            if len(night.calls) <= 1:
                return _res(reason="举火把")
            return _res(ok=False, code="NO_TORCH_MATERIAL", reason="没料续不上")

        night.fn = night_fn
        escape = _FnSkill(name="escape_home")
        sens = _Clock({"scene_kind": "sandbox", "hp": 140, "equipped": None})
        cb, hip = _cb(sens, {"night_hold": night, "escape_home": escape}, max_night_polls=5)
        # _cb 会再包一层 _Sens，这里要直接用带 read_fast 的感官。
        cb.sensory = sens
        cb._night_hold(snap)
        self.assertEqual(len(night.calls), 2)
        self.assertGreaterEqual(sens.observes, 1)
        self.assertEqual(len(escape.calls), 1)
        self.assertGreaterEqual(hip.stats["escapes"], 1)

        low = _FnSkill(name="night_hold")
        low_escape = _FnSkill(name="escape_home")
        low_sens = _Clock({
            "scene_kind": "sandbox", "hp": 60,
            "equipped": {"prefab": "torch", "dur": 80},
        })
        cb_low, hip_low = _cb(
            low_sens, {"night_hold": low, "escape_home": low_escape}, max_night_polls=4,
        )
        cb_low.sensory = low_sens
        cb_low._night_hold(dict(snap, hp=140, equipped={"prefab": "torch", "dur": 80}))
        self.assertEqual(len(low.calls), 1)
        self.assertEqual(len(low_escape.calls), 1)
        self.assertGreaterEqual(hip_low.stats["escapes"], 1)

    def test_night_hold_daybreak_swaps_torch_for_axe(self):
        class _Equip(object):
            def __init__(self, boom=False):
                self.calls = []
                self.boom = boom

            def execute(self, prefab, snap=None, **kwargs):
                self.calls.append(prefab)
                if self.boom:
                    raise RuntimeError("equip failed")
                if isinstance(snap, dict):
                    snap["equipped"] = {"prefab": prefab, "dur": 40}
                return _res(reason="换上 %s" % prefab)

        class _Dawn(object):
            def __init__(self, phases, fast):
                self.phases = list(phases)
                self.fast = fast
                self.i = 0

            def read_fast(self):
                return dict(self.fast)

            def observe(self, force=False, **kwargs):
                return {}

            def check_clock_only(self):
                phase = self.phases[min(self.i, len(self.phases) - 1)]
                self.i += 1
                return {"dial": True, "phase": phase, "deg_to_night": 200.0}

        snap = {
            "scene_kind": "sandbox", "hp": 140, "hunger": 150, "sanity": 140,
            "position": [0.0, 0.0, 0.0],
            "equipped": {"prefab": "torch", "dur": 60},
            "inventory": {"torch": 1, "axe": 1, "goldenaxe": 0, "cutgrass": 4, "twigs": 4},
            "time_phase": "night",
        }
        equip = _Equip()
        sens = _Dawn(["night", "day"], {
            "scene_kind": "sandbox", "hp": 140,
            "equipped": {"prefab": "torch", "dur": 60},
            "inventory": {"axe": 1, "torch": 1},
        })
        cb, _hip = _cb(sens, {"night_hold": _FnSkill(name="night_hold"), "equip": equip}, max_night_polls=4)
        cb.sensory = sens
        cb._night_hold(snap)
        self.assertEqual(equip.calls, ["axe"])
        self.assertEqual(snap["equipped"]["prefab"], "axe")

        gold = _Equip()
        gold_snap = dict(snap, inventory={"torch": 1, "axe": 1, "goldenaxe": 1}, equipped={"prefab": "torch", "dur": 40})
        gold_sens = _Dawn(["day"], {
            "equipped": {"prefab": "torch", "dur": 40},
            "inventory": {"goldenaxe": 1, "axe": 1},
        })
        cb_gold, _hip_g = _cb(
            gold_sens, {"night_hold": _FnSkill(name="night_hold"), "equip": gold}, max_night_polls=2,
        )
        cb_gold.sensory = gold_sens
        cb_gold._night_hold(gold_snap)
        self.assertEqual(gold.calls, ["goldenaxe"])

        bare = _Equip()
        bare_snap = dict(snap, inventory={"torch": 1, "axe": 0, "goldenaxe": 0}, equipped={"prefab": "torch", "dur": 40})
        bare_sens = _Dawn(["day"], {"equipped": "torch", "inventory": {"torch": 1}})
        cb_bare, _hip_b = _cb(
            bare_sens, {"night_hold": _FnSkill(name="night_hold"), "equip": bare}, max_night_polls=2,
        )
        cb_bare.sensory = bare_sens
        cb_bare._night_hold(bare_snap)
        self.assertEqual(bare.calls, [])

        boom = _Equip(boom=True)
        boom_sens = _Dawn(["day"], {"equipped": {"prefab": "torch", "dur": 20}, "hp": 140})
        cb_boom, _hip_boom = _cb(
            boom_sens, {"night_hold": _FnSkill(name="night_hold"), "equip": boom}, max_night_polls=2,
        )
        cb_boom.sensory = boom_sens
        cb_boom._night_hold(dict(snap))
        self.assertEqual(boom.calls, ["axe"])

    def test_sweep_live_bag_no_gain_blacklists_without_fake_plus(self):
        snap = _sandbox(
            inventory={"cutgrass": 5, "twigs": 20, "flint": 20, "axe": 1, "log": 0},
            bag_free_slots=6,
            nearby=[_unit(21, "grass", 2, 0, 2.0)],
        )
        world = _World(snap)
        taps = []

        def tap(x, y):
            taps.append((x, y))

        move = _Move(world)
        cb, hip = _cb(world, {}, move=move, tap_fn=tap, now=5000.0)
        got = cb.sweep_nearby(snap, radius=8.0, max_picks=2)
        self.assertTrue(taps)
        self.assertEqual(got["picks"], 0)
        self.assertEqual(got["swept"], {})
        self.assertEqual(waterline.carried_count(snap, "cutgrass"), 5)
        self.assertEqual(hip.stats["swept"]["cutgrass"], 0)
        self.assertTrue(cb._blacklisted(snap["nearby"][0], 5000.0))

    def test_eat_recovery_failure_falls_back_to_escape_home(self):
        class _FailEat(object):
            def __init__(self):
                self.calls = []

            def eat_recovery(self, stat, prefab, snap=None, **kwargs):
                self.calls.append((stat, prefab))
                return _res(ok=False, code="EAT_MISS", reason="点不动")

        eat = _FailEat()
        escape = _FnSkill(name="escape_home")
        world = _World(_sandbox(hunger=20, inventory={"twigs": 16}))
        cb, hip = _cb(world, {"eat_recovery": eat, "escape_home": escape})
        act = reflex_shield.ReflexAction(
            "R0", "eat_recovery",
            {"stat": "hunger", "prefab": "twigs"},
            "饥饿过低试图吃树枝",
        )
        cb._run_reflex(act, world.snap)
        self.assertEqual(eat.calls, [("hunger", "twigs")])
        self.assertTrue(escape.calls)
        self.assertEqual(escape.calls[0][0], "escape_home")
        self.assertGreaterEqual(hip.stats.get("escapes", 0), 1)


def _llm_envelope(thought, status, plan):
    content = json.dumps({
        "thought": thought, "status": status, "plan": plan,
    }, ensure_ascii=False)
    return json.dumps({"choices": [{"message": {"content": content}}]}, ensure_ascii=False)


def _cortex_obs():
    return {
        "scene_kind": "sandbox",
        "in_world": True,
        "hp": 140,
        "hunger": 150,
        "sanity": 140,
        "position": [3.0, 0.0, 4.0],
        "time_phase": "day",
        "clock": {
            "phase": "day", "pointer_deg": 90.0,
            "deg_to_night": 160.0, "est_secs_to_night": 213.3,
        },
        "inventory": {
            "axe": 1, "torch": 1, "shovel": 1,
            "cutgrass": 20, "twigs": 20, "flint": 20, "log": 3,
        },
        "bag_free_slots": 8,
        "home_level": 4,
        "warehouse": {"log": 0},
        "nearby": [{"prefab": "SECRET_NEARBY_MARKER", "id": i, "dist": 1.0} for i in range(40)],
        "image": "data:image/png;base64,AAAA_SCREENSHOT_BLOB",
        "choppable_trees": [_tree(1, 2, 2)],
        "panel": None,
        "hostiles": [],
    }


def _empty_home():
    return _home(
        inventory={
            "cutgrass": 0, "twigs": 0, "flint": 0,
            "axe": 0, "torch": 0, "shovel": 0, "log": 0,
        },
        equipped=None,
        bag_free_slots=10,
        hp=150, hunger=160, sanity=150,
        warehouse={"log": 32},
        home_level=4,
    )


class CortexTests(unittest.TestCase):
    def test_prompt_splits_new_deposits_from_warehouse_stock(self):
        text = cortex.SYSTEM_PROMPT
        self.assertIn("goal.deposited_logs", text)
        self.assertIn("goal.target_logs", text)
        self.assertIn("warehouse_log", text)
        self.assertIn("历史存量", text)
        self.assertIn("不能把 warehouse_log 当成本轮已完成进度", text)

    def test_prompt_documents_partial_warehouse_finish(self):
        text = cortex.SYSTEM_PROMPT
        # 满仓判定改成 free_slots/partial 双条件，target_logs 只是参考估数
        self.assertIn("warehouse_log_partial", text)
        self.assertIn("warehouse_free_slots == 0", text)
        self.assertIn("参考估数", text)
        self.assertIn('goal.mode="logs"', text)
        # 残组收尾严禁升级退出，直接砍最后一趟回来补满
        self.assertIn('严禁 status="escalate"', text)
        self.assertIn("target_logs=20", text)
        self.assertIn("home_pitstop(deposit_logs=true, clear_junk=false)", text)

    def test_prompt_documents_two_torch_loadout(self):
        text = cortex.SYSTEM_PROMPT
        self.assertIn("2 根火把", text)
        self.assertIn("干草 ≥ 2", text)
        self.assertIn("树枝 ≥ 2", text)
        self.assertIn("严禁存仓库", text)

    def _hip(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        hip.visited_cells = [[99, 88], [99, 88], [7, 7]]
        return hip

    def _partial_hip(self, mode="tech_and_fill_warehouse"):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal(mode, 640, batch_logs=140)
        if mode == "tech_and_fill_warehouse":
            hip.mark_science_built(True)
        hip.update_warehouse_state(60, 60, 0, log_partial=True)
        hip.record_deposit(412)
        return hip

    def _partial_home(self, **over):
        return _home(
            inventory={"axe": 1, "torch": 1, "shovel": 1, "cutgrass": 20,
                       "twigs": 20, "flint": 20, "log": 0},
            equipped={"prefab": "axe", "dur": 40},
            bag_free_slots=20,
            warehouse={"log": 592},
            warehouse_used=60, warehouse_capacity=60,
            warehouse_free_slots=0, warehouse_log_partial=True,
            **over
        )

    def _escalate_brain(self, seen=None):
        def post(url, body, headers, timeout):
            if seen is not None:
                seen.append(body)
            return 200, _llm_envelope("仓库已满无法到640", "escalate", [])
        return cortex.Cortex(
            api_key="test-key-not-real", post_fn=post, offline=False)

    def test_partial_warehouse_escalate_downgraded_at_home(self):
        # Run #14: 60/60 + 592 根残组，LLM 以为到不了 640 就想升级退出。
        hip = self._partial_hip()
        self.assertFalse(hip.goal_done())
        seen = []
        brain = self._escalate_brain(seen)
        got = brain.think(self._partial_home(), hip, sensory=sensory.Sensory(None))
        self.assertEqual(len(seen), 1)          # 模型确实被问过并答了 escalate
        self.assertEqual(got["status"], "continue")
        self.assertEqual(got["source"], "fallback")
        self.assertIn("残组", got["thought"])
        self.assertEqual(got["plan"][0],
                         {"tool": "travel", "args": {"dest": "sandbox"}})
        self.assertEqual(got["plan"][1]["tool"], "harvest_forest")
        self.assertEqual(got["plan"][1]["args"]["target_logs"], 20)
        self.assertNotIn("home_pitstop", [s["tool"] for s in got["plan"]])

        # fill_warehouse 不需要科技，同样不许升级。
        fill_hip = self._partial_hip(mode="fill_warehouse")
        fill_got = self._escalate_brain().think(
            self._partial_home(), fill_hip, sensory=sensory.Sensory(None))
        self.assertEqual(fill_got["status"], "continue")
        self.assertEqual(fill_got["plan"][0]["args"]["dest"], "sandbox")

    def test_partial_warehouse_escalate_downgraded_in_sandbox(self):
        hip = self._partial_hip()
        obs = _sandbox(
            inventory={"axe": 1, "torch": 1, "shovel": 1, "cutgrass": 20,
                       "twigs": 20, "flint": 20, "log": 0},
            choppable_trees=[_tree(1, 2, 2)],
            bag_free_slots=8,
        )
        got = self._escalate_brain().think(obs, hip, sensory=sensory.Sensory(None))
        self.assertEqual(got["status"], "continue")
        self.assertEqual(got["plan"][0]["tool"], "harvest_forest")
        self.assertEqual(got["plan"][0]["args"]["target_logs"], 20)

        # 已经砍到原木：先回城 home_pitstop 补残组，别在沙盒空转。
        carry = _sandbox(
            inventory={"axe": 1, "torch": 1, "shovel": 1, "cutgrass": 20,
                       "twigs": 20, "flint": 20, "log": 20},
            choppable_trees=[_tree(1, 2, 2)],
            bag_free_slots=8,
        )
        got2 = self._escalate_brain().think(
            carry, self._partial_hip(), sensory=sensory.Sensory(None))
        self.assertEqual(got2["status"], "continue")
        self.assertEqual(got2["plan"][0],
                         {"tool": "travel", "args": {"dest": "home"}})
        self.assertEqual(got2["plan"][1]["tool"], "home_pitstop")

    def test_logs_mode_escalate_is_untouched(self):
        hip = self._hip()
        brain = self._escalate_brain()
        got = brain.think(self._partial_home(), hip, sensory=sensory.Sensory(None))
        self.assertEqual(got["status"], "escalate")
        self.assertEqual(got["source"], "opencode_go")
        self.assertEqual(got["plan"], [])
        self.assertEqual(got["thought"], "仓库已满无法到640")
        self.assertEqual(brain.decide(
            self._partial_home(), hip, sensory=sensory.Sensory(None))["status"],
            "escalate")

    def test_parse_json_fence_filter_and_cap(self):
        calls = []
        bodies = []

        def post_ok(url, body, headers, timeout):
            bodies.append(body)
            calls.append(headers)
            if len(bodies) == 1:
                return 200, _llm_envelope("纯 JSON", "continue", [
                    {"tool": "travel", "args": {"dest": "home"}},
                ])
            plan = [
                {"tool": "sudo_rm", "args": {}},
                {"tool": "travel", "args": {"dest": "sandbox"}},
                {"tool": "harvest_forest", "args": {"target_logs": 8}},
                {"tool": "craft_gear", "args": {"items": "axe"}},
                {"tool": "home_pitstop", "args": {}},
            ]
            content = json.dumps({
                "thought": "过滤后再截断", "status": "continue", "plan": plan,
            }, ensure_ascii=False)
            fenced = "```json\n%s\n```" % content
            return 200, json.dumps({"choices": [{"message": {"content": fenced}}]})

        hip = self._hip()
        brain = cortex.Cortex(api_key="test-key-not-real", post_fn=post_ok, offline=False)
        sens = sensory.Sensory(None)
        first = brain.think(_cortex_obs(), hip, sensory=sens)
        self.assertEqual(first["source"], "opencode_go")
        self.assertEqual(first["thought"], "纯 JSON")
        self.assertEqual(first["plan"], [
            {"tool": "travel", "args": {"dest": "home"}},
        ])
        second = brain.think(_cortex_obs(), hip, sensory=sens)
        self.assertEqual(second["source"], "opencode_go")
        self.assertEqual([step["tool"] for step in second["plan"]], [
            "travel", "harvest_forest", "craft_gear",
        ])
        self.assertEqual(second["plan"][2]["args"]["items"], ["axe"])
        self.assertEqual(hip.stats["cortex_calls"], 2)
        blob = json.dumps(bodies, ensure_ascii=False)
        self.assertNotIn("SECRET_NEARBY_MARKER", blob)
        self.assertNotIn("AAAA_SCREENSHOT_BLOB", blob)
        self.assertNotIn("visited_cells", blob)
        self.assertNotIn("[99, 88]", blob)
        self.assertNotIn("data:image", blob)
        self.assertEqual(bodies[0]["temperature"], 0.1)
        self.assertGreaterEqual(bodies[0]["max_tokens"], 1024)
        self.assertGreaterEqual(bodies[1]["max_tokens"], 1024)
        self.assertEqual(bodies[0]["model"], cortex.DEFAULT_MODEL)
        self.assertIn("reasoning_effort", bodies[0])
        user = json.loads(bodies[0]["messages"][1]["content"])
        self.assertEqual(set(user), {"obs", "memory", "last", "audit_due"})
        self.assertNotIn("nearby", user["obs"])
        self.assertEqual(calls[0]["User-Agent"], "curl/8.7.1")
        self.assertEqual(calls[0]["Authorization"], "Bearer test-key-not-real")
        self.assertTrue(calls[0].get("x-opencode-session"))
        self.assertEqual(calls[0]["x-opencode-session"], calls[1]["x-opencode-session"])
        self.assertEqual(calls[0]["x-opencode-session"], brain.session_id)
        prompt = bodies[0]["messages"][0]["content"]
        self.assertIn("travel({\"dest\":\"sandbox\"})", prompt)
        self.assertIn("仅 scene=\"sandbox\"", prompt)

    def test_reasoning_effort_400_retries_without_field(self):
        seen = []

        def post(url, body, headers, timeout):
            seen.append(dict(body))
            if "reasoning_effort" in body:
                return 400, '{"error":{"message":"unknown field reasoning_effort"}}'
            return 200, _llm_envelope("重试成功", "continue", [
                {"tool": "harvest_forest", "args": {"max_trees": 8}},
            ])

        hip = self._hip()
        brain = cortex.Cortex(
            api_key="test-key-not-real", post_fn=post,
            reasoning_effort="low", offline=False,
        )
        got = brain.think(_cortex_obs(), hip, sensory=sensory.Sensory(None))
        self.assertEqual(got["source"], "opencode_go")
        self.assertEqual(got["plan"][0]["tool"], "harvest_forest")
        self.assertEqual(len(seen), 2)
        self.assertIn("reasoning_effort", seen[0])
        self.assertNotIn("reasoning_effort", seen[1])
        self.assertEqual(hip.stats["cortex_calls"], 1)

    def test_session_id_explicit_env_or_generated(self):
        pinned = cortex.Cortex(api_key="", session_id="sess-fixed", offline=True)
        self.assertEqual(pinned.session_id, "sess-fixed")
        again = cortex.Cortex(api_key="", session_id="sess-fixed", offline=True)
        self.assertEqual(again.session_id, pinned.session_id)

        old = os.environ.get("OPENCODE_GO_SESSION")
        os.environ["OPENCODE_GO_SESSION"] = "from-env"
        try:
            from_env = cortex.Cortex(api_key="", offline=True)
            self.assertEqual(from_env.session_id, "from-env")
            os.environ.pop("OPENCODE_GO_SESSION", None)
            generated = cortex.Cortex(api_key="", offline=True)
            self.assertTrue(generated.session_id.startswith("ds-v2-"))
            self.assertGreaterEqual(len(generated.session_id), 16)
            self.assertEqual(generated.session_id, generated.session_id)
        finally:
            if old is None:
                os.environ.pop("OPENCODE_GO_SESSION", None)
            else:
                os.environ["OPENCODE_GO_SESSION"] = old

    def test_errors_fall_back_without_raising(self):
        hip = self._hip()

        def boom(url, body, headers, timeout):
            raise OSError("offline network")

        brain = cortex.Cortex(api_key="test-key-not-real", post_fn=boom, offline=False)
        got = brain.think(_empty_home(), hip)
        self.assertEqual(got["source"], "fallback")
        self.assertEqual(got["plan"][0]["tool"], "travel")
        self.assertEqual(hip.stats["cortex_calls"], 1)

        def bad_json(url, body, headers, timeout):
            return 200, "this is not json {{{"

        hip2 = self._hip()
        brain2 = cortex.Cortex(api_key="test-key-not-real", post_fn=bad_json, offline=False)
        got2 = brain2.think(_empty_home(), hip2)
        self.assertEqual(got2["source"], "fallback")
        self.assertEqual(hip2.stats["cortex_calls"], 1)

        hip3 = self._hip()
        calls = []
        brain3 = cortex.Cortex(api_key="", post_fn=lambda *a, **k: calls.append(1), offline=False)
        # 没 key 也没把 post_fn 当通道？注入了 post_fn 仍算可调用。这里测的是显式空 key 且不注入。
        brain3 = cortex.Cortex(api_key="", offline=False)
        got3 = brain3.think(_empty_home(), hip3)
        self.assertEqual(got3["source"], "fallback")
        self.assertEqual(hip3.stats["cortex_calls"], 0)
        self.assertEqual(calls, [])

        hip4 = self._hip()
        hip4.record_deposit(40)
        self.assertTrue(hip4.goal_done())
        used = []
        brain4 = cortex.Cortex(
            api_key="test-key-not-real",
            post_fn=lambda *a, **k: used.append(1),
            offline=False,
        )
        got4 = brain4.think(_empty_home(), hip4)
        self.assertEqual(got4["status"], "done")
        self.assertEqual(got4["plan"], [])
        self.assertEqual(got4["source"], "fallback")
        self.assertEqual(used, [])
        self.assertEqual(hip4.stats["cortex_calls"], 0)

        brain5 = cortex.Cortex(api_key="test-key-not-real", post_fn=boom, offline=True)
        got5 = brain5.think(_empty_home(), self._hip())
        self.assertEqual(got5["source"], "fallback")

    def test_fallback_zero_axe_home_and_sandbox_bank(self):
        hip = self._hip()
        home = cortex.fallback_plan(_empty_home(), hip)
        self.assertEqual(home["status"], "continue")
        self.assertEqual(home["plan"], [
            {"tool": "travel", "args": {"dest": "sandbox"}},
        ])
        self.assertNotIn("craft_gear", [step["tool"] for step in home["plan"]])

        rich = _sandbox(
            inventory={"axe": 1, "torch": 1, "shovel": 1, "log": 40,
                       "cutgrass": 20, "twigs": 20, "flint": 20},
            bag_free_slots=8,
            choppable_trees=[_tree(1, 1, 1)],
        )
        bank = cortex.fallback_plan(rich, hip)
        self.assertEqual([step["tool"] for step in bank["plan"]], ["travel", "home_pitstop"])
        self.assertEqual(bank["plan"][0]["args"]["dest"], "home")

        bare = _sandbox(
            inventory={"axe": 0, "torch": 0, "shovel": 0, "log": 0,
                       "cutgrass": 0, "twigs": 0, "flint": 0},
            choppable_trees=[_tree(1, 1, 1)],
            bag_free_slots=8,
        )
        replen = cortex.fallback_plan(bare, hip)
        self.assertEqual(replen["plan"][0]["tool"], "explore_and_replenish")
        self.assertEqual(replen["plan"][0]["args"]["mode"], "replenish")

    def test_home_plan_stops_repeating_pitstop_when_bag_stuck_without_junk(self):
        """free=5、身上没原木、刚整备过：别再复读 home_pitstop，直接出门。

        实机 wood_10k 第 6~16 轮：包里只剩受保护装备，free 停在 5，
        _home_plan 每轮都判 free<6 → home_pitstop → 一件杂物都清不出来 → 死循环。
        """
        hip = self._hip()
        home = _home(
            inventory={"cutgrass": 12, "twigs": 11, "flint": 9, "axe": 1,
                       "torch": 2, "spear": 1, "armorwood": 2, "log": 0},
            bag_free_slots=5, hp=150, hunger=160, sanity=150,
            warehouse={"log": 32}, home_level=4,
            # 1 穿 + 1 备（计数含身上那件）：别让补甲口径在「背包卡住」用例里插 craft_gear。
            body_armor={"prefab": "armorwood", "equip_slot": 2},
        )
        # 没有 last_result：旧调用签名行为 100% 不变，free<6 仍然先整备。
        first = cortex.fallback_plan(home, hip)
        self.assertEqual([s["tool"] for s in first["plan"]], ["home_pitstop"])
        # 刚跑完 home_pitstop（ok=True）仍是 free=5：不再复读，直接推进出门。
        done = {"tool": "home_pitstop", "ok": True, "stop_reason": "DONE"}
        after = cortex.fallback_plan(home, hip, done)
        self.assertEqual([s["tool"] for s in after["plan"]], ["travel"], after)
        self.assertEqual(after["plan"][0]["args"]["dest"], "sandbox")
        self.assertEqual(after["status"], "continue")
        # 无杂物可清（NO_TARGET）也算整备过，同样不许死循环。
        none = cortex.fallback_plan(home, hip, {
            "tool": "home_pitstop", "ok": False, "stop_reason": "NO_TARGET",
        })
        self.assertEqual([s["tool"] for s in none["plan"]], ["travel"], none)
        # 身上还有原木：照样先入库，这条不受影响。
        with_log = _home(
            inventory={"cutgrass": 12, "twigs": 11, "flint": 9, "axe": 1,
                       "torch": 2, "spear": 1, "armorwood": 1, "log": 6},
            bag_free_slots=5, hp=150, hunger=160, sanity=150,
            warehouse={"log": 32}, home_level=4,
        )
        bank = cortex.fallback_plan(with_log, hip, done)
        self.assertEqual([s["tool"] for s in bank["plan"]], ["home_pitstop"], bank)
        # 真塞死（free<=2）仍要再清一次，不许放行。
        stuck = _home(
            inventory={"cutgrass": 12, "twigs": 11, "flint": 9, "axe": 1,
                       "torch": 2, "spear": 1, "armorwood": 1, "log": 0},
            bag_free_slots=2, hp=150, hunger=160, sanity=150,
            warehouse={"log": 32}, home_level=4,
        )
        again = cortex.fallback_plan(stuck, hip, done)
        self.assertEqual([s["tool"] for s in again["plan"]], ["home_pitstop"], again)

    def test_default_timeout_is_25(self):
        self.assertEqual(cortex.DEFAULT_TIMEOUT, 25.0)
        brain = cortex.Cortex(api_key="", offline=True)
        self.assertEqual(brain.timeout, 25.0)
        pinned = cortex.Cortex(api_key="", timeout=8, offline=True)
        self.assertEqual(pinned.timeout, 8.0)
        bad = cortex.Cortex(api_key="", timeout="slow", offline=True)
        self.assertEqual(bad.timeout, 25.0)


class SandboxGrassNineTorchTests(unittest.TestCase):
    """Run #42：草只差 1 根（9/10）且火把够时，别再派专程漫游补草。

    真机曾为补最后一根草 explore_and_replenish 逛 25 分钟一棵树没砍。有树可砍时
    应直接落到 harvest_forest / goto_landmark（sweep=True 顺手补草）。
    """

    def _hip(self, forests=()):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        for pos, count in forests:
            hip.record_forest(pos, count, now=100)
        return hip

    def _obs(self, trees=(1,), **over):
        inv = {"axe": 1, "shovel": 1, "torch": 2, "cutgrass": 9,
               "twigs": 20, "flint": 20, "log": 0}
        inv.update(over.pop("inventory", {}))
        return _sandbox(
            inventory=inv,
            choppable_trees=[_tree(uid, uid, 1) for uid in trees],
            equipped={"prefab": "axe", "dur": 40},
            bag_free_slots=8,
            **over
        )

    def _plan(self, obs, hip=None, last_result=None):
        got = cortex.fallback_plan(obs, hip or self._hip(), last_result)
        return [step["tool"] for step in got["plan"]], got["plan"]

    def test_grass_nine_two_torches_chops_instead_of_wandering(self):
        tools, plan = self._plan(self._obs(inventory={"torch": 2, "cutgrass": 9}))
        self.assertEqual(tools[0], "harvest_forest", plan)
        self.assertNotIn("explore_and_replenish", tools)
        self.assertTrue(plan[0]["args"].get("sweep"))

    def test_grass_five_one_torch_chops_instead_of_wandering(self):
        tools, plan = self._plan(self._obs(inventory={"torch": 1, "cutgrass": 5}))
        self.assertEqual(tools[0], "harvest_forest", plan)
        self.assertNotIn("explore_and_replenish", tools)
        self.assertTrue(plan[0]["args"].get("sweep"))

    def test_known_forest_goes_goto_with_sweep_when_view_has_no_tree(self):
        hip = self._hip(forests=(([10, 0, 20], 5),))
        tools, plan = self._plan(self._obs(trees=()), hip=hip)
        self.assertEqual(tools[0], "goto_landmark", plan)
        self.assertEqual(plan[0]["args"]["xy"]["x"], 10)
        self.assertTrue(plan[0]["args"].get("sweep"))
        self.assertNotIn("explore_and_replenish", tools)

    def test_grass_two_one_torch_still_replenishes_grass(self):
        tools, plan = self._plan(self._obs(inventory={"torch": 1, "cutgrass": 2}))
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "replenish")
        self.assertIn("cutgrass", plan[0]["args"]["focus"])

    def test_no_torch_still_keeps_old_replenish(self):
        # 草只有 1 根，连现场造火把都不够：不跳过补料，仍专程补草。
        tools, plan = self._plan(self._obs(inventory={"torch": 0, "cutgrass": 1}))
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "replenish")
        self.assertIn("cutgrass", plan[0]["args"]["focus"])

    def test_twigs_or_flint_shortage_still_replenishes(self):
        for inv, want in (
            ({"torch": 2, "cutgrass": 9, "twigs": 5}, "twigs"),
            ({"torch": 2, "cutgrass": 9, "flint": 1}, "flint"),
        ):
            tools, plan = self._plan(self._obs(inventory=inv))
            self.assertEqual(tools, ["explore_and_replenish"], (inv, plan))
            self.assertEqual(plan[0]["args"]["mode"], "replenish", inv)
            self.assertIn(want, plan[0]["args"]["focus"], inv)

    def test_no_tree_and_no_known_forest_keeps_old_replenish(self):
        # 火把再足，视野没树、海马体也没已知树林时，还是原来的补料路径。
        tools, plan = self._plan(self._obs(trees=(), inventory={"torch": 2}))
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "replenish")
        self.assertIn("cutgrass", plan[0]["args"]["focus"])

    def test_blocked_goto_does_not_pass_through(self):
        # 最近树林上次已经 BLOCKED：有树可砍这个前提不成立，别假装能砍。
        hip = self._hip(forests=(([10, 0, 20], 5),))
        tools, plan = self._plan(
            self._obs(trees=(), inventory={"torch": 2}), hip=hip,
            last_result={"tool": "goto_landmark", "stop": "BLOCKED"},
        )
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "replenish")


class SandboxFlintPassThroughTests(unittest.TestCase):
    """实机 Run：只缺燧石（flint=0）且手握高耐久斧、有树可砍时，不要满地图找燧石。

    应直接落到 harvest_forest / goto_landmark（sweep=True 顺手捡燧石）；
    斧头耐久不足、没斧，或同时还缺草/树枝时，仍专程补货。
    """

    def _hip(self, forests=()):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        for pos, count in forests:
            hip.record_forest(pos, count, now=100)
        return hip

    def _obs(self, trees=(1,), equipped=None, **over):
        inv = {"axe": 1, "torch": 2, "cutgrass": 20, "twigs": 20,
               "flint": 0, "log": 0}
        inv.update(over.pop("inventory", {}))
        if equipped is None:
            equipped = {"prefab": "axe", "dur": 80}
        return _sandbox(
            inventory=inv,
            choppable_trees=[_tree(uid, uid, 1) for uid in trees],
            equipped=equipped,
            bag_free_slots=8,
            **over
        )

    def _plan(self, obs, hip=None, last_result=None):
        got = cortex.fallback_plan(obs, hip or self._hip(), last_result)
        return [step["tool"] for step in got["plan"]], got["plan"]

    def test_high_dur_axe_with_tree_chops_instead_of_flint_run(self):
        tools, plan = self._plan(self._obs())
        self.assertEqual(tools[0], "harvest_forest", plan)
        self.assertNotIn("explore_and_replenish", tools)
        self.assertTrue(plan[0]["args"].get("sweep"))

    def test_golden_axe_with_tree_chops_instead_of_flint_run(self):
        obs = self._obs(inventory={"axe": 0, "goldenaxe": 1}, equipped={"prefab": "goldenaxe"})
        tools, plan = self._plan(obs)
        self.assertEqual(tools[0], "harvest_forest", plan)
        self.assertNotIn("explore_and_replenish", tools)

    def test_high_dur_axe_with_known_forest_goto_with_sweep(self):
        hip = self._hip(forests=(([10, 0, 20], 5),))
        tools, plan = self._plan(self._obs(trees=()), hip=hip)
        self.assertEqual(tools[0], "goto_landmark", plan)
        self.assertIn("harvest_forest", tools)
        self.assertTrue(plan[0]["args"].get("sweep"))
        self.assertNotIn("explore_and_replenish", tools)

    def test_low_dur_axe_still_replenishes_flint(self):
        low = int(cortex._HIGH_AXE_DUR) - 1
        obs = self._obs(equipped={"prefab": "axe", "dur": low})
        tools, plan = self._plan(obs)
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "replenish")
        self.assertIn("flint", plan[0]["args"]["focus"])

    def test_no_axe_still_replenishes_flint(self):
        obs = self._obs(
            inventory={"axe": 0},
            equipped={},
        )
        tools, plan = self._plan(obs)
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "replenish")
        self.assertIn("flint", plan[0]["args"]["focus"])

    def test_flint_plus_twigs_still_replenishes(self):
        obs = self._obs(inventory={"twigs": 5})
        tools, plan = self._plan(obs)
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "replenish")
        self.assertIn("flint", plan[0]["args"]["focus"])
        self.assertIn("twigs", plan[0]["args"]["focus"])

    def test_flint_plus_grass_still_replenishes(self):
        obs = self._obs(inventory={"cutgrass": 5})
        tools, plan = self._plan(obs)
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "replenish")
        self.assertIn("flint", plan[0]["args"]["focus"])
        self.assertIn("cutgrass", plan[0]["args"]["focus"])


class SandboxHarvestBlockedEscapeTests(unittest.TestCase):
    """实机：对岸的树隔海走不过去，harvest_forest BLOCKED 后不能原地重复派单。

    视野里仍有那棵树、海马体也记着那片隔海林子时，下一轮必须
    explore_and_replenish(mode="forest") 离开海岸/障碍区另找可到达的树林，
    否则会连着 BLOCKED 触发 STALL_ESCALATE 停机。
    """

    def _hip(self, forests=(([10, 0, 20], 5),)):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        for pos, count in forests:
            hip.record_forest(pos, count, now=100)
        return hip

    def _obs(self, trees=(1,), equipped=None, **over):
        inv = {"axe": 1, "shovel": 1, "torch": 2, "cutgrass": 20, "twigs": 20,
               "flint": 20, "log": 0}
        inv.update(over.pop("inventory", {}))
        if equipped is None:
            equipped = {"prefab": "axe", "dur": 80}
        return _sandbox(
            inventory=inv,
            choppable_trees=[_tree(uid, uid, 1) for uid in trees],
            equipped=equipped,
            bag_free_slots=8,
            **over
        )

    def _plan(self, obs, hip=None, last_result=None):
        got = cortex.fallback_plan(obs, hip or self._hip(), last_result)
        return [step["tool"] for step in got["plan"]], got["plan"]

    def _blocked(self):
        return {"tool": "harvest_forest", "ok": False, "stop_reason": "BLOCKED",
                "summary": "未走到活树旁，已拉黑"}

    def test_harvest_blocked_explores_forest_instead_of_repeating(self):
        tools, plan = self._plan(self._obs(), last_result=self._blocked())
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"]["mode"], "forest")
        self.assertNotIn("harvest_forest", tools)
        self.assertNotIn("goto_landmark", tools)

    def test_harvest_blocked_explore_args_carry_min_steps_two(self):
        tools, plan = self._plan(self._obs(trees=()), last_result=self._blocked())
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"], {
            "mode": "forest", "max_steps": 8, "min_steps": 2,
        })

    def test_fallback_explore_args_no_min_steps_without_block(self):
        tools, plan = self._plan(
            self._obs(trees=()),
            hip=self._hip(forests=()),
            last_result=None,
        )
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"], {"mode": "forest", "max_steps": 8})
        self.assertNotIn("min_steps", plan[0]["args"])

    def test_harvest_reflex_or_done_not_blocked_still_chops(self):
        for reason in ("REFLEX", "DONE"):
            last = {"tool": "harvest_forest", "ok": False,
                    "stop_reason": reason}
            tools, plan = self._plan(self._obs(), last_result=last)
            self.assertEqual(tools[0], "harvest_forest", (reason, plan))

    def test_harvest_blocked_zero_flint_escapes_loop(self):
        tools, plan = self._plan(
            self._obs(inventory={"flint": 0}),
            last_result=self._blocked())
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertIn(plan[0]["args"]["mode"], ("replenish", "forest"))
        self.assertNotIn("harvest_forest", tools)
        self.assertNotIn("goto_landmark", tools)

    def test_spider_zone_no_target_ok_false_explores_forest_instead_of_repeating(self):
        """实机：视野里的活树全在蜘蛛巢/敌怪 10 格内，harvest_forest 安全拒砍。

        ok=False + NO_TARGET 说明树还在但砍不了，必须立刻 explore_and_replenish
        走出 2 步甩开蜘蛛巢，不能因为 _tree_count(obs) >= 1 原地重复派单。
        """
        last = {"tool": "harvest_forest", "ok": False, "stop_reason": "NO_TARGET",
                "summary": "活树都在敌怪/巢穴 10.0 格内，不站蜘蛛网上砍树"}
        tools, plan = self._plan(self._obs(), last_result=last)
        self.assertEqual(tools, ["explore_and_replenish"], plan)
        self.assertEqual(plan[0]["args"], {
            "mode": "forest", "max_steps": 8, "min_steps": 2,
        })
        self.assertNotIn("harvest_forest", tools)
        self.assertNotIn("goto_landmark", tools)

    def test_harvest_done_no_target_ok_true_still_chops_new_trees(self):
        """正常把一片林子砍光（ok=True + NO_TARGET）后，新视野有树仍继续砍。"""
        last = {"tool": "harvest_forest", "ok": True, "stop_reason": "NO_TARGET"}
        tools, plan = self._plan(self._obs(), last_result=last)
        self.assertEqual(tools[0], "harvest_forest", plan)
        self.assertNotIn("min_steps", plan[0].get("args", {}))


class _SimWorld(object):
    """0 斧家园残局。采集靠小脑顺手采的 +1，砍树和昼夜由这里推进。"""

    def __init__(self):
        self.phase = "day"
        self.chops = 0
        self.chop_phases = []
        self.night_polls = 0
        self._uid = 100
        self.snap = _empty_home()
        self.snap["nearby"] = []
        self.snap["choppable_trees"] = []

    def next_uid(self):
        self._uid += 1
        return self._uid

    def apply_clock(self):
        if self.snap.get("scene_kind") != "sandbox":
            self.snap["clock"] = None
            self.snap["time_phase"] = None
            return
        deg = {"day": 180.0, "dusk": 60.0, "imminent_night": 8.0, "night": 0.0}
        tip = {"day": 90.0, "dusk": 240.0, "imminent_night": 298.0, "night": 330.0}
        self.snap["clock"] = {
            "dial": True,
            "phase": self.phase,
            "pointer_deg": tip.get(self.phase, 90.0),
            "deg_to_night": deg.get(self.phase, 0.0),
            "est_secs_to_night": round(deg.get(self.phase, 0.0) * (clock.DAY_SECONDS / 360.0), 1),
        }
        self.snap["time_phase"] = self.phase

    def observe(self, force=False, **kwargs):
        self.apply_clock()
        self.snap["waterlines"] = waterline.evaluate_waterlines(self.snap)
        self.snap["low_prefabs"] = waterline.low_targets(self.snap)
        self.snap["sweep_prefabs"] = sorted(waterline.sweep_targets(self.snap))
        self.snap["nearby_summary"] = sensory.nearby_summary(self.snap)
        return self.snap

    def check_clock_only(self):
        if self.snap.get("scene_kind") != "sandbox":
            return None
        if self.phase in ("imminent_night", "night"):
            self.night_polls += 1
            # 第一次仍报临夜，脊髓先命中；守夜轮询再报到天亮。
            if self.night_polls >= 2:
                self.phase = "day"
                self.night_polls = 0
        self.apply_clock()
        return dict(self.snap["clock"])

    def read_fast(self):
        return {
            "scene_kind": self.snap.get("scene_kind"),
            "hp": self.snap.get("hp", 150),
            "position": list(self.snap.get("position") or [0, 0, 0]),
            "equipped": self.snap.get("equipped"),
            "in_world": True,
        }

    def invalidate(self):
        return None

    def enter_sandbox(self, snap=None, **kwargs):
        snap = snap if isinstance(snap, dict) else self.snap
        snap["scene_kind"] = "sandbox"
        snap["nearby"] = [
            _unit(1, "grass", 1, 0, 1.0),
            _unit(2, "sapling", 0, 1, 1.0),
            _unit(3, "flint", 1, 1, 1.0),
        ]
        snap["choppable_trees"] = [_tree(11, 4, 0), _tree(12, 5, 1)]
        self.apply_clock()
        return _res(reason="进沙盒")

    def go_home(self, snap=None, **kwargs):
        snap = snap if isinstance(snap, dict) else self.snap
        snap["scene_kind"] = "home"
        snap["nearby"] = []
        snap["choppable_trees"] = []
        snap["clock"] = None
        snap["time_phase"] = None
        return _res(reason="回家")

    def chop(self, snap=None, **kwargs):
        snap = snap if isinstance(snap, dict) else self.snap
        self.chop_phases.append(self.phase)
        trees = snap.setdefault("choppable_trees", [])
        if trees:
            trees.pop(0)
        while len(trees) < 2:
            uid = self.next_uid()
            trees.append(_tree(uid, 4 + uid, 1))
        dug = 1 if waterline.carried_count(snap, "shovel") > 0 else 0
        gain = 2 if dug else 1
        inv = snap.setdefault("inventory", {})
        inv["log"] = int(inv.get("log") or 0) + gain
        self.chops += 1
        if self.phase == "day" and self.chops >= 3:
            self.phase = "dusk"
        elif self.phase == "dusk" and self.chops >= 7:
            self.phase = "imminent_night"
        self.apply_clock()
        return _res(reason="砍倒", delta={"log": gain, "stumps_dug": dug})


def _craft_fn(name, cost):
    def fn(snap=None, **kwargs):
        inv = snap.setdefault("inventory", {})
        for pref, need in cost.items():
            if int(inv.get(pref) or 0) < need:
                return _res(ok=False, code="NO_TOOL", reason="缺 %s" % pref)
        for pref, need in cost.items():
            inv[pref] = int(inv.get(pref) or 0) - need
        inv[name] = int(inv.get(name) or 0) + 1
        if name == "axe":
            snap["equipped"] = {"prefab": "axe", "dur": 80}
        return _res(reason="造 %s" % name, delta={name: 1})
    return fn


def _sim_stack(world, hud_state, hud_events, escalation, max_cycles=80, max_stalls=8, logger=None):
    sens = _Sens(world)
    sens.read_fast = world.read_fast
    hip = hippocampus.Hippocampus(path=False)
    hip.set_goal("wood_2_stacks", 40, batch_logs=40)
    night = _FnSkill(lambda snap=None, **k: _hold_torch(world, snap), "night_hold")
    reg = _Reg(**{
        "enter_sandbox": _FnSkill(world.enter_sandbox, "enter_sandbox"),
        "escape_home": _FnSkill(world.go_home, "escape_home"),
        "woodcut": _FnSkill(world.chop, "woodcut"),
        "craft_axe": _FnSkill(_craft_fn("axe", {"twigs": 1, "flint": 1}), "craft_axe"),
        "craft_torch": _FnSkill(_craft_fn("torch", {"cutgrass": 2, "twigs": 2}), "craft_torch"),
        "craft_shovel": _FnSkill(_craft_fn("shovel", {"twigs": 2, "flint": 2}), "craft_shovel"),
        "warehouse_deposit": _FnSkill(_deposit, "warehouse_deposit"),
        "night_hold": night,
        "escape_home_reflex": _FnSkill(name="escape_unused"),
        "free_bag_slots": _FnSkill(name="free_bag_slots"),
        "rest_home": _FnSkill(name="rest_home"),
        "clear_panel": _FnSkill(name="clear_panel"),
        "eat_recovery": _FnSkill(name="eat_recovery"),
    })
    # 反射撤离和旅行回家是同一个技能名。上面 escape_home 已经会切场景。
    cb = muscle_memory.Cerebellum(
        sens, reflex_shield.ReflexShield(), hip, reg,
        move_skill=_Move(world), now_fn=lambda: 5000.0,
        night_poll_s=0.0, rest_poll_s=0.0, sweep_settle_s=0.0,
    )
    brain = cortex.Cortex(offline=True, api_key="")
    runner = run_brain.NervousRunner(
        sens, reflex_shield.ReflexShield(), hip, cb, brain,
        hud_state_path=hud_state, hud_events_path=hud_events,
        escalation_path=escalation,
        max_cycles=max_cycles, max_stalls=max_stalls, logger=logger,
    )
    return runner, hip, night


def _hold_torch(world, snap):
    world.night_holds = getattr(world, "night_holds", 0) + 1
    if isinstance(snap, dict) and int((snap.get("inventory") or {}).get("torch") or 0) > 0:
        snap["equipped"] = {"prefab": "torch", "dur": 80}
    return _res(reason="举火把")


def _deposit(snap=None, **kwargs):
    inv = snap.setdefault("inventory", {})
    house = snap.setdefault("warehouse", {})
    n = int(inv.get("log") or 0)
    house["log"] = int(house.get("log") or 0) + n
    inv["log"] = 0
    return _res(reason="入库", delta={"deposited": n})


class _ListLog(object):
    def __init__(self):
        self.lines = []

    def __call__(self, line):
        self.lines.append(line)


class RunnerTests(unittest.TestCase):
    def test_zero_axe_to_forty_logs_offline(self):
        world = _SimWorld()
        logs = _ListLog()
        with tempfile.TemporaryDirectory() as folder:
            state_path = os.path.join(folder, "hud_state.json")
            events_path = os.path.join(folder, "hud_events.jsonl")
            esc_path = os.path.join(folder, "escalation_v2.json")
            runner, hip, night = _sim_stack(
                world, state_path, events_path, esc_path, logger=logs,
            )
            result = runner.run()
            events = []
            with open(events_path, encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        events.append(json.loads(line))
            tools = [row.get("tool") for row in events if row.get("kind") == "macro"]
            detail = "reason=%s cycles=%s tools=%s phases=%s inv=%s stats=%s" % (
                result.get("reason"), result.get("cycles"), tools,
                world.chop_phases, world.snap.get("inventory"), hip.stats,
            )
            self.assertTrue(result["done"], detail)
            self.assertEqual(result["reason"], "GOAL_DONE", detail)
            self.assertGreaterEqual(result["deposited_logs"], 40, detail)
            self.assertGreaterEqual(result["reflex_interrupts"], 1, detail)
            self.assertGreaterEqual(world.snap["warehouse"]["log"], 72, detail)
            self.assertEqual(world.snap["warehouse"]["log"], 32 + result["deposited_logs"])
            self.assertGreaterEqual(hip.stats["crafted"].get("axe", 0), 1, detail)
            self.assertGreaterEqual(hip.stats["crafted"].get("torch", 0), 1, detail)
            self.assertGreaterEqual(hip.stats["crafted"].get("shovel", 0), 1, detail)
            self.assertGreaterEqual(hip.stats["stumps_dug"], 1, detail)
            self.assertIn("day", world.chop_phases, detail)
            self.assertIn("dusk", world.chop_phases, detail)
            self.assertGreaterEqual(getattr(world, "night_holds", 0), 1, detail)
            self.assertEqual(tools[0], "travel", detail)
            self.assertEqual(events[0]["args"].get("dest"), "sandbox", detail)
            self.assertLess(tools.index("explore_and_replenish"), tools.index("craft_gear"), detail)
            self.assertLess(tools.index("craft_gear"), tools.index("harvest_forest"), detail)
            self.assertLess(tools.index("harvest_forest"), tools.index("home_pitstop"), detail)
            self.assertIn("home", [
                row.get("args", {}).get("dest") for row in events if row.get("tool") == "travel"
            ], detail)
            self.assertLess(result["cortex_calls"] * 4, max(4, len(tools)), detail)
            self.assertFalse(os.path.exists(esc_path), detail)
            with open(state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            self.assertFalse(os.path.exists(state_path + ".tmp"))
            self.assertTrue(state["done"])
            self.assertGreaterEqual(state["goal"]["deposited_logs"], 40)
            self.assertIn("waterline", state)
            self.assertIn("thought", state)
            self.assertIn("clock", state)
            self.assertTrue(events)
            self.assertIn("waterline", events[-1])
            self.assertIn("deg_to_night", events[0])

    def test_hud_roundtrip_and_dry_run(self):
        world = _World(_empty_home())
        entered = []

        def enter(snap=None, **kwargs):
            entered.append(1)
            snap["scene_kind"] = "sandbox"
            snap["time_phase"] = "day"
            snap["clock"] = {
                "phase": "day", "pointer_deg": 90.0,
                "deg_to_night": 120.0, "est_secs_to_night": 160.0,
            }
            return _res(reason="进沙盒")

        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip,
            _Reg(**{"enter_sandbox": _FnSkill(enter, "enter_sandbox")}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        brain = cortex.Cortex(offline=True, api_key="")
        with tempfile.TemporaryDirectory() as folder:
            state_path = os.path.join(folder, "hud_state.json")
            events_path = os.path.join(folder, "hud_events.jsonl")
            runner = run_brain.NervousRunner(
                sens, reflex_shield.ReflexShield(), hip, cb, brain,
                hud_state_path=state_path, hud_events_path=events_path,
                escalation_path=False, max_cycles=2, max_stalls=6,
                logger=lambda line: None,
            )
            result = runner.run()
            self.assertEqual(result["reason"], "MAX_CYCLES")
            self.assertTrue(entered)
            self.assertFalse(os.path.exists(state_path + ".tmp"))
            with open(state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            self.assertEqual(state["goal"]["name"], "wood_2_stacks")
            self.assertEqual(state["goal"]["target_logs"], 40)
            self.assertIn("waterline", state)
            self.assertIn("thought", state)
            self.assertIn("macro", state)
            with open(events_path, encoding="utf-8") as handle:
                lines = handle.read().strip().splitlines()
            self.assertGreaterEqual(len(lines), 1)
            row = json.loads(lines[0])
            self.assertEqual(row["tool"], "travel")
            self.assertEqual(row["kind"], "macro")
            self.assertIn("waterline", row)
            self.assertIn("deposited_logs", row)
        self.assertEqual(run_brain.main(["--dry-run"]), 0)
        self.assertEqual(run_brain.resolve_goal("wood_2_stacks")[1:], (40, 40))
        self.assertEqual(run_brain.resolve_goal("wood_20_stacks")[1:], (400, 140))

    def test_stall_writes_escalation_and_stops(self):
        world = _World(_empty_home())

        def blocked(snap=None, **kwargs):
            return _res(ok=False, code="BLOCKED", reason="沙盒门打不开")

        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip,
            _Reg(**{"enter_sandbox": _FnSkill(blocked, "enter_sandbox")}),
            now_fn=lambda: 1000.0,
        )
        brain = cortex.Cortex(offline=True, api_key="")
        with tempfile.TemporaryDirectory() as folder:
            esc = os.path.join(folder, "escalation_v2.json")
            runner = run_brain.NervousRunner(
                sens, reflex_shield.ReflexShield(), hip, cb, brain,
                hud_state_path=False, hud_events_path=False,
                escalation_path=esc, max_cycles=20, max_stalls=3,
                logger=lambda line: None,
            )
            result = runner.run()
            self.assertFalse(result["done"])
            self.assertEqual(result["reason"], "STALL_ESCALATE")
            self.assertEqual(result["cycles"], 3)
            self.assertFalse(os.path.exists(esc + ".tmp"))
            with open(esc, encoding="utf-8") as handle:
                doc = json.load(handle)
            self.assertEqual(doc["reason"], "STALL_ESCALATE")
            self.assertEqual(doc["cycles"], 3)
            self.assertEqual(doc["goal"]["deposited_logs"], 0)
            self.assertEqual(doc["last_result"]["stop_reason"], "BLOCKED")

    def test_travel_escape_pingpong_stalls(self):
        world = _World(_empty_home())

        def enter(snap=None, **kwargs):
            snap["scene_kind"] = "sandbox"
            snap["inventory"]["torch"] = 0
            snap["inventory"]["cutgrass"] = 0
            snap["inventory"]["twigs"] = 0
            world.clock["phase"] = "imminent_night"
            world.clock["deg_to_night"] = 4.0
            return _res(reason="进沙盒")

        def go_home(snap=None, **kwargs):
            snap["scene_kind"] = "home"
            snap["time_phase"] = None
            snap["clock"] = None
            world.clock["phase"] = "day"
            return _res(reason="回家")

        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip,
            _Reg(**{
                "enter_sandbox": _FnSkill(enter, "enter_sandbox"),
                "escape_home": _FnSkill(go_home, "escape_home"),
            }),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        brain = cortex.Cortex(offline=True, api_key="")
        runner = run_brain.NervousRunner(
            sens, reflex_shield.ReflexShield(), hip, cb, brain,
            hud_state_path=False, hud_events_path=False, escalation_path=False,
            max_cycles=20, max_stalls=3, logger=lambda line: None,
        )
        travel = {"tool": "travel", "ok": True, "stop_reason": "DONE", "reflex": None}
        escape = {
            "tool": "REFLEX", "ok": True, "stop_reason": "REFLEX",
            "reflex": reflex_shield.ReflexAction("R1", "escape_home", {}, "临夜撤离"),
        }
        hold = {
            "tool": "harvest_forest", "ok": False, "stop_reason": "REFLEX",
            "reflex": reflex_shield.ReflexAction("R1", "night_hold", {}, "守夜"),
        }
        self.assertFalse(runner._stall_cycle([travel]))
        self.assertTrue(runner._stall_cycle([travel, escape]))
        self.assertTrue(runner._stall_cycle([escape]))
        self.assertFalse(runner._stall_cycle([hold]))
        self.assertFalse(runner._stall_cycle([travel, hold]))
        result = runner.run()
        self.assertFalse(result["done"])
        self.assertEqual(result["reason"], "STALL_ESCALATE")
        self.assertEqual(result["cycles"], 6)

    def test_night_hold_reflex_does_not_stall(self):
        world = _World(_sandbox(
            inventory={"torch": 1, "axe": 1, "cutgrass": 8, "twigs": 8, "flint": 6, "log": 0},
            choppable_trees=[_tree(1, 2, 1)],
        ), phase="night")
        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip,
            _Reg(**{"night_hold": _FnSkill(name="night_hold")}),
            now_fn=lambda: 1000.0, night_poll_s=0.0, max_night_polls=2,
        )
        brain = cortex.Cortex(offline=True, api_key="")
        runner = run_brain.NervousRunner(
            sens, reflex_shield.ReflexShield(), hip, cb, brain,
            hud_state_path=False, hud_events_path=False, escalation_path=False,
            max_cycles=4, max_stalls=2, logger=lambda line: None,
        )
        result = runner.run()
        self.assertEqual(result["reason"], "MAX_CYCLES")
        self.assertEqual(result["cycles"], 4)

    def test_prep_torch_reflex_does_not_stall(self):
        class _Prep(object):
            def __init__(self):
                self.ran = []

            def _check_reflex(self, obs):
                return reflex_shield.ReflexAction(
                    "R1", "prep_torch",
                    {"reason": "craft_torch_before_night"},
                    "黄昏末段备火把",
                )

            def _run_reflex(self, act, obs):
                self.ran.append(getattr(act, "action", None))

        world = _World(_sandbox())
        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb = _Prep()
        brain = cortex.Cortex(offline=True, api_key="")
        runner = run_brain.NervousRunner(
            sens, reflex_shield.ReflexShield(), hip, cb, brain,
            hud_state_path=False, hud_events_path=False, escalation_path=False,
            max_cycles=3, max_stalls=2, logger=lambda line: None,
        )
        result = runner.run()
        self.assertEqual(result["reason"], "MAX_CYCLES")
        self.assertEqual(result["cycles"], 3)
        self.assertEqual(cb.ran, ["prep_torch", "prep_torch", "prep_torch"])
        self.assertNotEqual(result["reason"], "STALL_ESCALATE")


class UnknownSceneSettleTests(unittest.TestCase):
    """加载黑屏的 scene="unknown" 先补读，别把瞬态丢给皮层触发 CORTEX_ESCALATE。"""

    class _SeqSens(object):
        def __init__(self, frames):
            self.frames = [dict(frame) for frame in frames]
            self.observes = 0

        def observe(self, force=True, ttl=8.0, check_clock=True):
            idx = min(self.observes, len(self.frames) - 1)
            self.observes += 1
            return dict(self.frames[idx])

    def _runner(self, sens, brain=None, tap_fn=None, retry_sleep_s=0.0):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip, _Reg(),
            tap_fn=tap_fn,
            now_fn=lambda: 1000.0, night_poll_s=0.0, rest_poll_s=0.0,
            sweep_settle_s=0.0,
        )
        return run_brain.NervousRunner(
            sens, reflex_shield.ReflexShield(), hip, cb,
            brain if brain is not None else cortex.Cortex(offline=True, api_key=""),
            hud_state_path=False, hud_events_path=False, escalation_path=False,
            max_cycles=1, max_stalls=2, unknown_retry_sleep_s=retry_sleep_s,
            logger=lambda line: None,
        )

    def test_transient_unknown_then_home_does_not_escalate(self):
        home = _home()
        unknown = dict(home, scene_kind="unknown")
        sens = self._SeqSens([unknown, unknown, home])
        scenes = []

        class _Brain(object):
            def think(self, obs, hippocampus, sensory=None, last_result=None):
                scenes.append(obs.get("scene_kind"))
                return {
                    "thought": "", "status": "continue",
                    "plan": [], "source": "stub",
                }

        result = self._runner(sens, _Brain()).run()
        self.assertEqual(result["reason"], "MAX_CYCLES")
        self.assertNotEqual(result["reason"], "CORTEX_ESCALATE")
        # 皮层只看落定后的 home，看不到瞬态 unknown。
        self.assertEqual(scenes, ["home"])
        # 原始一帧 + 两次补读：第 3 次看到 home 就停，不再多读。
        self.assertEqual(sens.observes, 3)

    def test_persistent_unknown_still_escalates(self):
        home = _home()
        unknown = dict(home, scene_kind="unknown")
        sens = self._SeqSens([unknown])
        result = self._runner(sens).run()
        self.assertEqual(result["reason"], "CORTEX_ESCALATE")
        # 原始一帧 + 4 次补读后仍是 unknown：行为与既有单测一致。
        self.assertEqual(sens.observes, 5)

    def test_dead_unknown_frame_returns_without_retry(self):
        dead = dict(_home(), scene_kind="unknown", hp=0)
        sens = self._SeqSens([dead, _home()])
        result = self._runner(sens).run()
        # hp<=0 时不再补读等加载：看一眼就交回主循环处理死亡。
        self.assertEqual(sens.observes, 1)
        self.assertFalse(result["done"])

    def test_live_unknown_retry_sleeps_between_reads(self):
        """真机装配才有 tap_fn；每次补读前按注入间隔 sleep。"""
        home = _home()
        unknown = dict(home, scene_kind="unknown")
        sens = self._SeqSens([unknown, home])
        runner = self._runner(sens, tap_fn=lambda *a: None, retry_sleep_s=3.0)
        saved = os.environ.pop("DS_COORDS_NO_PROBE", None)
        sleeps = []
        orig_sleep = run_brain.time.sleep
        run_brain.time.sleep = lambda sec: sleeps.append(sec)
        try:
            obs = runner._settle_unknown_scene(dict(unknown))
        finally:
            run_brain.time.sleep = orig_sleep
            if saved is not None:
                os.environ["DS_COORDS_NO_PROBE"] = saved
        self.assertEqual(obs.get("scene_kind"), "home")
        self.assertEqual(sleeps, [3.0, 3.0])


class V2R5FixTests(unittest.TestCase):
    def test_night_hold_equips_real_slot_not_forged_len(self):
        seen = []

        class Equip(object):
            def execute(self, prefab, snap=None, **kwargs):
                seen.append(snap)
                return SB.SkillResult(True, "OK", {}, 0.0, "eq", False)

        fresh = {
            "inventory": {"torch": 1, "cutgrass": 2, "twigs": 2},
            "inventory_items": [
                {"prefab": "twigs", "slot": 0, "num": 2},
                {"prefab": "cutgrass", "slot": 1, "num": 2},
                {"prefab": "torch", "slot": 2, "dur": 100, "num": 1},
            ],
            "hotbar_items": [{"slot": 1, "prefab": "torch", "dur": 100}],
            "equipped": {"prefab": "axe", "dur": 40},
        }
        skill = SP.NightHoldSkill(
            tap_fn=lambda *a: None,
            craft_fn=lambda name, snap=None: {"ok": True},
            equip_skill=Equip(),
            read_full_fn=lambda: fresh,
            hold_s=0,
        )
        before = [
            {"prefab": "twigs", "slot": 0},
            {"prefab": "cutgrass", "slot": 1},
            {"prefab": "flint", "slot": 5},
            {"prefab": "rocks", "slot": 6},
        ]
        with mock.patch("skill_pack.time.sleep") as slept:
            result = skill.execute({
                "equipped": None,
                "inventory": {"cutgrass": 4, "twigs": 4},
                "inventory_items": before,
            })
        self.assertTrue(result.ok, result)
        self.assertIn((0.5,), [c.args for c in slept.call_args_list])
        torches = [it for it in seen[0]["inventory_items"] if it.get("prefab") == "torch"]
        self.assertEqual(len(torches), 1)
        self.assertEqual(torches[0]["slot"], 2)
        self.assertNotEqual(torches[0]["slot"], len(before))
        self.assertEqual(seen[0]["hotbar_items"][0]["slot"], 1)

    def test_night_hold_keeps_fake_slot_when_reread_has_no_torch(self):
        seen = []

        class Equip(object):
            def execute(self, prefab, snap=None, **kwargs):
                seen.append(snap)
                return SB.SkillResult(True, "OK", {}, 0.0, "eq", False)

        skill = SP.NightHoldSkill(
            craft_fn=lambda name, snap=None: {"ok": True},
            equip_skill=Equip(),
            read_full_fn=lambda: {"inventory": {"cutgrass": 2, "twigs": 2}},
            hold_s=0,
        )
        result = skill.execute({
            "equipped": None,
            "inventory": {"cutgrass": 4, "twigs": 4},
            "inventory_items": [{"prefab": "twigs", "slot": 0}],
        })
        self.assertTrue(result.ok, result)
        torches = [it for it in seen[0]["inventory_items"] if it.get("prefab") == "torch"]
        self.assertEqual(torches[0]["slot"], 1)

    def test_warehouse_hydrates_before_house_after_open(self):
        queue = [
            {
                "inventory": {"log": 20, "axe": 1},
                "warehouse": {"log": 33},
                "inventory_items": [
                    {"prefab": "log", "slot": 0, "num": 20, "bag_type": 1},
                ],
                "scene_kind": "home",
            },
            {
                "inventory": {"log": 0, "axe": 1},
                "warehouse": {"log": 45},
                "scene_kind": "home",
            },
        ]

        def read_full():
            return queue.pop(0)

        coords = {
            "btn_map": {"x": 2140, "y": 115, "verified": True},
            "warehouse_open": {"x": 585, "y": 860, "verified": True},
            "warehouse_deposit_log": {"x": 1860, "y": 214, "verified": True},
            "panel_close": {"x": 2205, "y": 55, "verified": True},
        }
        skill = SP.WarehouseSkill(
            tap_fn=lambda *a: None,
            read_full_fn=read_full,
            settle_s=0.05,
            coords=coords,
        )
        with mock.patch("skill_pack.time.sleep"):
            result = skill.execute(snap={
                "inventory": {"log": 20, "axe": 1},
                "warehouse": {"log": 13},
                "inventory_items": [
                    {"prefab": "log", "slot": 0, "num": 20, "bag_type": 1},
                ],
                "scene_kind": "home",
                "position": [0, 0, 0],
            }, coords=coords)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.delta["warehouse_log_before"], 33)
        self.assertEqual(result.delta["warehouse_log_after"], 45)
        self.assertEqual(result.delta["deposited"], 12)
        self.assertEqual(queue, [])

    def test_warehouse_offline_settle_zero_does_not_extra_read(self):
        calls = []

        def read_full():
            calls.append(1)
            return {"inventory": {"log": 0}, "scene_kind": "home"}

        skill = SP.WarehouseSkill(
            tap_fn=lambda *a: None,
            read_full_fn=read_full,
            settle_s=0,
        )
        result = skill.execute(
            snap={"inventory": {"log": 20}, "scene_kind": "home", "position": [0, 0, 8]},
            coords={
                "warehouse_open": {"xf": 0.2, "yf": 0.3, "verified": True},
                "warehouse_deposit_log": {"xf": 0.4, "yf": 0.5, "verified": True},
            },
        )
        self.assertEqual(calls, [1])
        self.assertEqual(result.delta.get("deposited"), 20)
        self.assertNotIn("warehouse_log_before", result.delta)


class V2R6FixTests(unittest.TestCase):
    def test_tool_durability_keeps_max_not_first_axe(self):
        obs = {
            "equipped": {"prefab": "axe", "dur": 10},
            "equipped_items": [{"prefab": "axe", "dur": 10}],
            "inventory_items": [
                {"prefab": "axe", "dur": 10},
                {"prefab": "axe", "dur": 100},
                {"prefab": "axe", "dur": 96},
            ],
            "hotbar_items": [{"prefab": "axe", "durability": 40}],
        }
        self.assertEqual(sensory.tool_durability(obs), {"axe": 100.0})

    def test_night_hold_swaps_dying_hand_torch_for_fresh_one(self):
        taps = []

        def read_fast():
            return {"scene_kind": "sandbox", "hp": 140, "equipped": None}

        def read_full():
            return {
                "scene_kind": "sandbox",
                "equipped": {"prefab": "torch", "dur": 100},
            }

        equip = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=read_fast,
            read_full_fn=read_full,
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131,
            settle_s=0, hotbar_settle_s=0,
        )
        night = SP.NightHoldSkill(
            craft_fn=lambda name, snap=None: {"ok": True},
            equip_skill=equip,
            hold_s=0,
        )
        result = night.execute({
            "equipped": {"prefab": "torch", "dur": 20},
            "inventory": {"torch": 1, "cutgrass": 4, "twigs": 4},
            "inventory_items": [{"prefab": "torch", "dur": 20, "slot": 0}],
            "hotbar_items": [{
                "slot": 0, "prefab": "torch", "dur": 20, "kind": "quick",
            }],
        })
        self.assertTrue(result.ok, result)
        # 造出的 100% 在 slot 1，不能早退，也不能去点手上那把 20%。
        self.assertIn((1725, 216), taps)
        self.assertNotIn((1591, 216), taps)
        self.assertNotIn((748, 980), taps)

    def test_equip_falls_back_to_full_when_fast_equipped_is_none(self):
        taps = []
        skill = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=lambda: {"hp": 140, "equipped": None},
            read_full_fn=lambda: {"equipped": {"prefab": "torch", "dur": 100}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131, settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "axe", "dur": 56},
            "inventory": {"torch": 1},
            "inventory_items": [{"prefab": "torch", "slot": 3, "dur": 100}],
        }
        result = skill.execute("torch", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.delta.get("equipped"), "torch")
        self.assertTrue(taps)

        bare = SP.EquipSkill(
            tap_fn=lambda x, y=None: None,
            read_fast_fn=lambda: {"hp": 140},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131, settle_s=0,
        )
        missed = bare.execute("torch", snap=snap)
        self.assertFalse(missed.ok)
        self.assertEqual(missed.code, "EQUIP_UNVERIFIED")

    def test_night_hold_tolerates_equip_mock_without_force_swap(self):
        class OldEquip(object):
            def __init__(self):
                self.calls = []

            def execute(self, prefab, snap=None):
                self.calls.append(prefab)
                return SB.SkillResult(True, "OK", {}, 0.0, "eq", False)

        equip = OldEquip()
        night = SP.NightHoldSkill(equip_skill=equip, hold_s=0)
        result = night.execute({
            "equipped": {"prefab": "torch", "dur": 20},
            "inventory": {"torch": 2, "cutgrass": 0, "twigs": 0},
            "inventory_items": [
                {"prefab": "torch", "dur": 20, "slot": 0},
                {"prefab": "torch", "dur": 100, "slot": 1},
            ],
        })
        self.assertTrue(result.ok, result)
        self.assertEqual(equip.calls, ["torch"])

    def test_night_poll_full_scan_only_on_fourth_when_fast_equipped_is_none(self):
        class Sens(object):
            def __init__(self, dur):
                self.dur = dur
                self.observes = 0

            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "hp": 140,
                    "equipped": None, "in_world": True,
                }

            def observe(self, force=False, **kwargs):
                self.observes += 1
                return {
                    "scene_kind": "sandbox",
                    "hp": 140,
                    "equipped": {"prefab": "torch", "dur": self.dur},
                    "inventory": {"torch": 2},
                    "inventory_items": [
                        {"prefab": "torch", "dur": self.dur, "slot": 0},
                        {"prefab": "torch", "dur": 100, "slot": 1},
                    ],
                }

            def check_clock_only(self):
                return {"dial": True, "phase": "night", "pointer_deg": 330.0}

        night = _FnSkill(name="night_hold")
        sens = Sens(20)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(**{"night_hold": night}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        obs = {"scene_kind": "sandbox", "hp": 140, "equipped": None}
        for idx in (0, 1, 2):
            self.assertFalse(cb._night_poll_abort(obs, night, poll_idx=idx), idx)
        self.assertEqual(sens.observes, 0)
        self.assertEqual(night.calls, [])
        self.assertFalse(cb._night_poll_abort(obs, night, poll_idx=3))
        self.assertEqual(sens.observes, 1)
        self.assertEqual(len(night.calls), 1)
        held = night.calls[0][0]
        self.assertEqual(held, "execute")

        healthy = _FnSkill(name="night_hold")
        calm = Sens(80)
        cb_calm = muscle_memory.Cerebellum(
            calm, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(**{"night_hold": healthy}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        self.assertFalse(cb_calm._night_poll_abort(dict(obs), healthy, poll_idx=3))
        self.assertEqual(calm.observes, 1)
        self.assertEqual(healthy.calls, [])

    def test_night_poll_aborts_on_armored_burst_drop_above_sixty(self):
        class Sens(object):
            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "in_world": True,
                    "hp": 130, "equipped": None,
                }

            def observe(self, force=False, **kwargs):
                raise AssertionError("突发掉血不该再等全量轮询")

        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        hip = hippocampus.Hippocampus(path=False)
        cb = muscle_memory.Cerebellum(
            Sens(), reflex_shield.ReflexShield(), hip,
            _Reg(**{"night_hold": night, "escape_home": escape}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        obs = {
            "scene_kind": "sandbox", "in_world": True, "hp": 140,
            "position": [0.0, 0.0, 0.0], "equipped": None,
        }
        # 穿木甲被鱼人拍一下 140→130，还没跌破 60，但必须立刻撤。
        self.assertTrue(cb._night_poll_abort(obs, night, poll_idx=0))
        self.assertEqual(len(escape.calls), 1)
        self.assertEqual(escape.calls[0][0], "escape_home")
        self.assertEqual(obs["hp"], 130)
        self.assertEqual(obs["hp_drop"], 10)
        self.assertGreaterEqual(hip.stats["escapes"], 1)
        self.assertEqual(night.calls, [])

    def test_night_poll_aborts_on_armored_hound_cumulative_drop(self):
        """穿木甲挨猎犬一口只掉 4 血：滚动基准永远够不到 6，累计 8 必须逃生。"""

        class Sens(object):
            def __init__(self):
                self.hp = 136

            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "in_world": True,
                    "hp": self.hp, "equipped": {"prefab": "torch", "dur": 80},
                }

            def observe(self, force=False, **kwargs):
                raise AssertionError("累计掉血不该再等全量轮询")

        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        sens = Sens()
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(**{"night_hold": night, "escape_home": escape}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        # 进夜基准 140：第 1 轮 136 只累计 -4，不到 8，不逃。
        cb._night_prev_hp = 140
        cb._night_peak_hp = 140
        obs = {
            "scene_kind": "sandbox", "in_world": True, "hp": 140,
            "position": [0.0, 0.0, 0.0], "equipped": None,
        }
        self.assertFalse(cb._night_poll_abort(obs, night, poll_idx=0))
        self.assertEqual(escape.calls, [])
        self.assertEqual(cb._night_prev_hp, 136)
        self.assertEqual(cb._night_peak_hp, 140)
        # 第 2 轮 132：单次仍只掉 4，但本夜累计 -8，必须立刻中止守夜。
        sens.hp = 132
        self.assertTrue(cb._night_poll_abort(obs, night, poll_idx=1))
        self.assertEqual(len(escape.calls), 1)
        self.assertEqual(escape.calls[0][0], "escape_home")
        self.assertEqual(obs["hp"], 132)
        self.assertEqual(obs["hp_drop"], 8)
        # 峰值只升不降：不能被当前 132 拉低，否则下一口又会重新算。
        self.assertEqual(cb._night_peak_hp, 140)

    def test_night_poll_ignores_single_scratch_under_cumulative_threshold(self):
        """偶发一次擦伤 140→136 后再不掉血：累计 -4 < 8，不许误逃。"""

        class Sens(object):
            def __init__(self):
                self.hp = 136

            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "in_world": True,
                    "hp": self.hp, "equipped": {"prefab": "torch", "dur": 80},
                }

            def observe(self, force=False, **kwargs):
                raise AssertionError("不该等到全量轮询")

        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        sens = Sens()
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(**{"night_hold": night, "escape_home": escape}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        cb._night_prev_hp = 140
        cb._night_peak_hp = 140
        obs = {
            "scene_kind": "sandbox", "in_world": True, "hp": 140,
            "position": [0.0, 0.0, 0.0], "equipped": None,
        }
        # 140 → 136 之后血量稳住在 136，连跑三轮都不该触发。
        for idx in (0, 1, 2):
            self.assertFalse(cb._night_poll_abort(obs, night, poll_idx=idx), idx)
        self.assertEqual(escape.calls, [])
        self.assertEqual(cb._night_peak_hp, 140)
        self.assertNotIn("hp_drop", obs)

    def test_night_campfire_risk_stops_on_armored_hound_cumulative_drop(self):
        """营火续砍：一口 4 血不算风险，累计两口 8 血立刻停砍举火/撤离。"""
        cb = muscle_memory.Cerebellum(
            None, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(), now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        cb._night_prev_hp = 140
        cb._night_peak_hp = 140
        # 第一口：滚动基准与累计都只有 4，不收斧。
        self.assertFalse(cb._night_campfire_risk({"hp": 136, "hp_drop": 4}))
        self.assertEqual(cb._night_peak_hp, 140)
        # 第二口：滚动基准（4）不够 6，靠累计 -8 触发。
        self.assertTrue(cb._night_campfire_risk({"hp": 132, "hp_drop": 4}))

    def test_night_poll_ignores_slow_hunger_drop(self):
        class Sens(object):
            def __init__(self):
                self.observes = 0

            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "in_world": True,
                    "hp": 139, "equipped": None,
                }

            def observe(self, force=False, **kwargs):
                self.observes += 1
                return {"scene_kind": "sandbox", "hp": 139}

        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        sens = Sens()
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(**{"night_hold": night, "escape_home": escape}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        obs = {
            "scene_kind": "sandbox", "in_world": True, "hp": 140,
            "position": [0.0, 0.0, 0.0], "equipped": None,
        }
        # 黑夜饥饿每秒约 -1：drop < 6 不得误触发撤离。
        self.assertFalse(cb._night_poll_abort(obs, night, poll_idx=0))
        self.assertEqual(escape.calls, [])
        self.assertEqual(sens.observes, 0)
        self.assertNotIn("hp_drop", obs)

    def test_night_poll_full_scan_flees_r0_merm_at_distance_eight(self):
        class Sens(object):
            def __init__(self):
                self.observes = 0

            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "in_world": True,
                    "hp": 140, "equipped": None,
                }

            def observe(self, force=False, **kwargs):
                self.observes += 1
                return {
                    "scene_kind": "sandbox", "in_world": True, "hp": 140,
                    "position": [0.0, 0.0, 0.0],
                    "nearby": [
                        {"prefab": "merm", "dist": 8.0, "x": 4.0, "z": 6.0},
                    ],
                    "equipped": {"prefab": "torch", "dur": 80},
                }

        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        sens = Sens()
        hip = hippocampus.Hippocampus(path=False)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip,
            _Reg(**{"night_hold": night, "escape_home": escape}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        obs = {
            "scene_kind": "sandbox", "in_world": True, "hp": 140,
            "position": [0.0, 0.0, 0.0], "equipped": None,
        }
        # poll_idx=3 触发全量轮询，鱼人 8 格内：必须命中 R0 撤离。
        self.assertTrue(cb._night_poll_abort(obs, night, poll_idx=3))
        self.assertEqual(sens.observes, 1)
        self.assertEqual(len(escape.calls), 1)
        self.assertEqual(escape.calls[0][0], "escape_home")
        self.assertGreaterEqual(hip.stats["reflex_interrupts"], 1)
        self.assertEqual(night.calls, [])

    def test_night_poll_dead_player_stops_without_escape_home(self):
        class Sens(object):
            def __init__(self):
                self.observes = 0

            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "in_world": True,
                    "hp": 0, "equipped": None,
                }

            def observe(self, force=False, **kwargs):
                self.observes += 1
                return {"scene_kind": "sandbox", "hp": 0}

        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        sens = Sens()
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(**{"night_hold": night, "escape_home": escape}),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        obs = {
            "scene_kind": "sandbox", "in_world": True, "hp": 140,
            "position": [0.0, 0.0, 0.0], "equipped": None,
        }
        # 幽灵界面没有回家按钮：写回真实血量后直接收摊，不空点 escape_home。
        self.assertTrue(cb._night_poll_abort(obs, night, poll_idx=3))
        self.assertEqual(obs["hp"], 0)
        self.assertEqual(escape.calls, [])
        self.assertEqual(sens.observes, 0)

    def test_clock_text_flip_does_not_report_night(self):
        class Perc(object):
            def __init__(self):
                self.scene = "sandbox"
                self.full = {"scene_kind": "sandbox", "hp": 140}

            def read_fast(self):
                return {"scene_kind": self.scene, "hp": 140}

            def read_full(self, force=False, ttl=8.0):
                return dict(self.full, scene_kind=self.scene)

        class Frames(object):
            def __init__(self, rows):
                self.rows = list(rows)
                self.i = 0

            def __call__(self):
                row = self.rows[min(self.i, len(self.rows) - 1)]
                self.i += 1
                return dict(row)

        now = {"t": 1000.0}
        day = {
            "dial": True, "phase": "day", "pointer_deg": 146.0,
            "deg_to_night": 164.0, "est_secs_to_night": 218.7,
        }
        flipped = {
            "dial": True, "phase": "night", "pointer_deg": 326.0,
            "deg_to_night": 0.0, "est_secs_to_night": 0.0,
        }
        perc = Perc()
        frames = Frames([day])
        sens = sensory.Sensory(perc, clock_countdown_fn=frames, now_fn=lambda: now["t"])
        first = sens.check_clock_only()
        self.assertEqual(first["phase"], "day")
        self.assertEqual(frames.i, 1)

        now["t"] = 1010.0
        frames.rows = [flipped, flipped]
        frames.i = 0
        got = sens.check_clock_only()
        self.assertEqual(got["phase"], "day")
        self.assertNotIn(got["phase"], ("night", "imminent_night"))
        self.assertAlmostEqual(got["deg_to_night"], max(40.0, 164.0 - 10 * 0.75))
        self.assertEqual(frames.i, 2)
        self.assertEqual(sens._last_clock[1], "day")
        self.assertEqual(sens._last_clock[2], 146.0)

        # 超过 60 秒的真跳变不再当文字翻转。上次记住的是 t=1000 的白天。
        now["t"] = 1061.0
        frames.rows = [flipped]
        frames.i = 0
        late = sens.check_clock_only()
        self.assertEqual(late["phase"], "night")
        self.assertEqual(frames.i, 1)

        dusk_frames = Frames([{
            "dial": True, "phase": "dusk", "pointer_deg": 240.0,
            "deg_to_night": 66.0,
        }])
        dusk_sens = sensory.Sensory(
            Perc(), clock_countdown_fn=dusk_frames, now_fn=lambda: 2000.0,
        )
        self.assertEqual(dusk_sens.check_clock_only()["phase"], "dusk")
        dusk_frames.rows = [{
            "dial": True, "phase": "night", "pointer_deg": 320.0,
            "deg_to_night": 0.0,
        }]
        dusk_frames.i = 0
        self.assertEqual(dusk_sens.check_clock_only()["phase"], "night")
        self.assertEqual(dusk_frames.i, 1)

        fresh = sensory.Sensory(
            Perc(),
            clock_countdown_fn=lambda: {
                "dial": True, "phase": "night", "pointer_deg": 330.0,
                "deg_to_night": 0.0,
            },
            now_fn=lambda: 3000.0,
        )
        self.assertEqual(fresh.check_clock_only()["phase"], "night")
        self.assertIsNotNone(fresh._last_clock)

        # 离开沙盒清掉白天记录，回来直接报夜，不被旧 day 按住。
        held = sensory.Sensory(
            perc, clock_countdown_fn=Frames([day]), now_fn=lambda: 4000.0,
        )
        self.assertEqual(held.check_clock_only()["phase"], "day")
        perc.scene = "home"
        self.assertIsNone(held.check_clock_only())
        self.assertIsNone(held._last_clock)
        home_obs = held.observe()
        self.assertIsNone(home_obs["time_phase"])
        self.assertIsNone(held._last_clock)
        perc.scene = "sandbox"
        perc.full = {"scene_kind": "sandbox", "hp": 140}
        held.clock_countdown_fn = lambda: {
            "dial": True, "phase": "night", "pointer_deg": 330.0,
            "deg_to_night": 0.0,
        }
        self.assertEqual(held.check_clock_only()["phase"], "night")

    def test_short_summer_day_preps_torch_normal_day_does_not(self):
        shield = reflex_shield.ReflexShield()
        late = _healthy(
            time_phase="day",
            clock={"phase": "day", "deg_to_night": 24.0},
            inventory={"cutgrass": 4, "twigs": 4},
            equipped=None,
        )
        act = shield.evaluate(late)
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R1")
        self.assertEqual(act.action, "prep_torch")
        normal = _healthy(
            time_phase="day",
            clock={"phase": "day", "deg_to_night": 180.0},
            inventory={"cutgrass": 4, "twigs": 4},
            equipped=None,
        )
        self.assertIsNone(shield.evaluate(normal))
        missing = _healthy(
            time_phase="day",
            inventory={"cutgrass": 4, "twigs": 4},
            equipped=None,
        )
        self.assertIsNone(shield.evaluate(missing))

    def test_prompt_chops_with_high_dur_axe_before_third_flint(self):
        text = cortex.SYSTEM_PROMPT
        self.assertIn("tool_dur.axe≥50", text)
        self.assertIn("即使燧石暂时仅 1~2 颗也优先直接 harvest_forest", text)
        self.assertIn("绝不为凑第 3 颗燧石放弃眼前树林", text)
        self.assertIn("最佳斧耐久<30", text)
        self.assertIn("燧<3", text)


class V2R7FixTests(unittest.TestCase):
    def test_dusk_text_flip_within_60s_stays_dusk(self):
        """黄昏距夜 100°，40 秒后单帧翻 180° 进夜，必须拦住，不能举火把。"""
        class Perc(object):
            def read_fast(self):
                return {"scene_kind": "sandbox", "hp": 140}

            def read_full(self, force=False, ttl=8.0):
                return {"scene_kind": "sandbox", "hp": 140}

        class Frames(object):
            def __init__(self, rows):
                self.rows = list(rows)
                self.i = 0

            def __call__(self):
                row = self.rows[min(self.i, len(self.rows) - 1)]
                self.i += 1
                return dict(row)

        now = {"t": 5000.0}
        dusk = {
            "dial": True, "phase": "dusk", "pointer_deg": 200.0,
            "deg_to_night": 100.0, "est_secs_to_night": 133.3,
        }
        flipped = {
            "dial": True, "phase": "night", "pointer_deg": 20.0,
            "deg_to_night": 0.0, "est_secs_to_night": 0.0,
        }
        frames = Frames([dusk])
        sens = sensory.Sensory(
            Perc(), clock_countdown_fn=frames, now_fn=lambda: now["t"],
        )
        self.assertEqual(sens.check_clock_only()["phase"], "dusk")
        now["t"] = 5040.0
        frames.rows = [flipped, flipped]
        frames.i = 0
        got = sens.check_clock_only()
        self.assertEqual(got["phase"], "dusk")
        self.assertNotIn(got["phase"], ("night", "imminent_night"))
        self.assertAlmostEqual(got["deg_to_night"], max(40.0, 100.0 - 40 * 0.75))
        self.assertEqual(got["pointer_deg"], 200.0)
        self.assertEqual(sens._last_clock[1], "dusk")
        self.assertEqual(frames.i, 2)

    def test_overlay_panel_detect_triggers_r2(self):
        calls = []

        def detect():
            calls.append(1)
            return "overlay"

        perc = _Perc(full={
            "scene_kind": "sandbox",
            "hp": 140,
            "hunger": 160,
            "sanity": 140,
            "hostiles": [],
            "inventory": {},
            "panel": None,
            "time_phase": "day",
        })
        sens = sensory.Sensory(
            perc,
            clock_countdown_fn=lambda: {
                "dial": False, "phase": "unknown", "pointer_deg": None,
            },
            panel_detect_fn=detect,
        )
        obs = sens.observe()
        self.assertEqual(obs["panel"], "overlay")
        self.assertEqual(calls, [1])
        act = reflex_shield.ReflexShield().evaluate(obs)
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R2")
        self.assertEqual(act.action, "clear_panel")
        self.assertEqual(act.params.get("panel"), "overlay")

        perc.full["panel"] = "craft"
        calls.clear()
        kept = sens.observe()
        self.assertEqual(kept["panel"], "craft")
        self.assertEqual(calls, [])

    def test_equip_skips_close_without_red_x(self):
        snap = {
            "equipped": None,
            "inventory": {"torch": 1},
            "inventory_items": [{"prefab": "torch", "slot": 0, "dur": 100}],
        }
        close = (2205, 55)

        def run(has_x):
            taps = []
            skill = SP.EquipSkill(
                tap_fn=lambda x, y=None: taps.append((x, y)),
                read_fast_fn=lambda: {"equipped": {"prefab": "torch", "dur": 100}},
                bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=close,
                origin_x=1591, origin_y=216, step_x=134, step_y=131, settle_s=0,
                has_close_x_fn=has_x,
            )
            result = skill.execute("torch", snap=snap)
            return result, taps

        missed, taps = run(lambda: False)
        self.assertTrue(missed.ok, missed)
        self.assertNotIn(close, taps)
        self.assertIn((2112, 347), taps)
        self.assertIn((2005, 61), taps)

        hit, taps = run(lambda: True)
        self.assertTrue(hit.ok, hit)
        self.assertIn(close, taps)

        plain, taps = run(None)
        self.assertTrue(plain.ok, plain)
        self.assertIn(close, taps)

        flag = {"n": 0}

        def wired():
            flag["n"] += 1
            return True

        reg = SP.build_registry(has_close_x_fn=wired)
        self.assertIs(reg.get("equip").has_close_x_fn, wired)
        self.assertTrue(reg.get("equip").has_close_x_fn())
        self.assertEqual(flag["n"], 1)


class WindowsCompatTests(unittest.TestCase):
    """Windows 协作者克隆后零报错：adb 解析、临时目录、UTF-8 坐标表。"""

    def _adb_probe(self, env):
        code = (
            "import actions, hud_locator, os, shutil, state;"
            "expected = os.environ.get('ADB') or shutil.which('adb');"
            "mods = (actions, hud_locator, state);"
            "print('OK' if expected and all(m.ADB == expected for m in mods) "
            "else 'FAIL:' + repr([m.ADB for m in mods]))"
        )
        return subprocess.run([sys.executable, "-c", code], env=env,
                              capture_output=True, timeout=60)

    def test_adb_resolution_does_not_assume_homebrew_or_user_path(self):
        import actions
        import hud_locator
        import state
        for mod in (actions, hud_locator, state):
            adb = getattr(mod, "ADB", None)
            self.assertIsInstance(adb, str, mod.__name__)
            self.assertTrue(adb.strip(), mod.__name__)
            self.assertNotIn("/Users/", adb, mod.__name__)

        ts_dir = os.path.dirname(os.path.abspath(__file__))
        # 1) ADB 环境变量优先（子进程隔离，避免污染本进程的模块状态）
        sentinel = os.path.join(tempfile.gettempdir(), "fake-adb-for-test")
        env = dict(os.environ)
        env["ADB"] = sentinel
        env["PYTHONPATH"] = ts_dir
        got = self._adb_probe(env)
        self.assertEqual(got.returncode, 0, got.stderr.decode("utf-8", "replace"))
        self.assertEqual(got.stdout.decode("utf-8", "replace").strip(), "OK")

        # 2) 没有 ADB 时认 PATH 里的 adb（Windows 为 adb.exe）
        with tempfile.TemporaryDirectory() as td:
            name = "adb.exe" if os.name == "nt" else "adb"
            fake = os.path.join(td, name)
            with open(fake, "w", encoding="utf-8"):
                pass
            if os.name != "nt":
                os.chmod(fake, 0o755)
            env = dict(os.environ)
            env.pop("ADB", None)
            env["PATH"] = td + os.pathsep + env.get("PATH", "")
            env["PYTHONPATH"] = ts_dir
            got = self._adb_probe(env)
            self.assertEqual(got.returncode, 0, got.stderr.decode("utf-8", "replace"))
            self.assertEqual(got.stdout.decode("utf-8", "replace").strip(), "OK")

    def test_logtail_degrades_when_adb_missing(self):
        """离线 CI 上没有 adb：LogTail 不许抛，也不许起后台线程。"""
        import actions

        with mock.patch.object(actions, "ADB", "/nonexistent/adb"):
            tail = actions.LogTail(["WouldNeverMatch"])
            try:
                self.assertIsNone(tail.proc)
                self.assertIsNone(tail.t)
                self.assertEqual(tail.drain(), [])
                self.assertEqual(tail.since(0.0), [])
                self.assertIsNone(tail.wait("anything", timeout=0.2))
            finally:
                tail.close()          # proc is None：必须安全空转，不许抛
            self.assertIsNone(tail.proc)

        # dry-run 传 spawn=False：连 Popen 都不尝试。
        silent = actions.LogTail(["WouldNeverMatch"], spawn=False)
        try:
            self.assertIsNone(silent.proc)
            self.assertIsNone(silent.t)
            self.assertEqual(silent.drain(), [])
        finally:
            silent.close()

    def test_memreader_defaults_to_system_tempdir(self):
        import memio
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("tempfile.gettempdir", return_value=td):
                reader = memio.MemReader(4321, [], "adb", tmpdir=None)
            self.assertEqual(reader.tmpdir, os.path.join(td, "ds_regions"))
            self.assertTrue(os.path.isdir(reader.tmpdir))
        self.assertIs(memio.MemReader, memio.RegionReader)

    def test_coords_reads_utf8_chinese_notes(self):
        import actions
        coords = actions.Coords()
        self.assertTrue(coords.d)
        self.assertIn("_comment", coords.d)
        self.assertIn("归一化", coords.d["_comment"])

        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "coords.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"btn_test": {"xf": 0.5, "yf": 0.5,
                                        "verified": True,
                                        "note": "中文注释：不要写死 /tmp"}},
                          handle, ensure_ascii=False)
            loaded = actions.Coords(path=path)
            self.assertEqual(loaded.get("btn_test"), (1200, 540))
            loaded.save()
            with open(path, encoding="utf-8") as handle:
                raw = handle.read()
            self.assertIn("中文注释", raw)


class _Joy(object):
    w = 2400
    h = 1080

    def get(self, _key):
        return (400, 800)


class PlanAFastHostileReflexTests(unittest.TestCase):
    def setUp(self):
        self.shield = reflex_shield.ReflexShield()

    def test_fast_hostiles_flee_at_twelve_units(self):
        self.assertEqual(reflex_shield.FLEE_DIST, 8.0)
        self.assertEqual(reflex_shield.FAST_HOSTILE_FLEE_DIST, 12.0)
        self.assertEqual(reflex_shield.ACUTE_HP_DROP, 10)
        for prefab in ("hound", "firehound", "crawlinghorror"):
            snap = _healthy(
                hp=140, hunger=160, sanity=140, hostiles=[],
                nearby=[{
                    "prefab": prefab, "cls": "UnitCreature", "dist": 10.0,
                    "x": 10.0, "z": 0.0,
                }],
            )
            act = self.shield.evaluate(snap)
            self.assertIsNotNone(act, prefab)
            self.assertEqual(act.rule_id, "R0", prefab)
            self.assertEqual(act.action, "escape_home", prefab)
            self.assertTrue(act.params.get("flee"), prefab)
        # 普通怪 10 格外不算贴脸，4.5 格才撤；高速怪才提前到 12 格。
        normal = _healthy(
            hp=140, hunger=160, sanity=140, hostiles=[],
            nearby=[{
                "prefab": "spider", "cls": "UnitCreature", "dist": 10.0,
                "x": 10.0, "z": 0.0,
            }],
        )
        self.assertIsNone(self.shield.evaluate(normal))
        close = _healthy(
            hp=140, hunger=160, sanity=140, hostiles=[],
            nearby=[{
                "prefab": "spider", "cls": "UnitCreature", "dist": 4.0,
                "x": 4.0, "z": 0.0,
            }],
        )
        act = self.shield.evaluate(close)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")

    def test_acute_hp_drop_and_death_guard(self):
        bite = _healthy(hp=120, hp_drop=20, hostiles=[], nearby=[])
        act = self.shield.evaluate(bite)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        self.assertEqual(act.params.get("hp_drop"), 20)
        self.assertIn("-20", act.reason)
        # 只掉 9 点不报，别把每次小擦伤都当贴脸。
        self.assertIsNone(self.shield.evaluate(
            _healthy(hp=140, hp_drop=9, hostiles=[], nearby=[])))

        dead = _healthy(hp=0, hostiles=[], nearby=[])
        act = self.shield.evaluate(dead)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "player_dead")
        self.assertEqual(act.params.get("hp"), 0)
        self.assertIn("死亡", act.reason)
        # hp=0 优先于低血/掉血：幽灵界面只停手，不回家。
        both = _healthy(hp=0, hp_drop=30, hostiles=[], nearby=[])
        self.assertEqual(self.shield.evaluate(both).action, "player_dead")

    def test_light_drop_without_hostiles_does_not_flee_home(self):
        """Phase 7a：守夜结束跨轮残留 1 次 -10，满血、视野干净时不回城。"""
        tree = {"prefab": "evergreen", "actions": [5], "dist": 3.0,
                "x": 3.0, "z": 0.0}
        # 10 <= drop < 20、hp>=110、nearby 非空、14 格内 0 活怪：不触发逃跑。
        for drop in (10, 15, 19):
            self.assertIsNone(self.shield.evaluate(
                _healthy(hp=130, hp_drop=drop, hostiles=[], nearby=[tree],),
            ), drop)
        # hostiles 里只有 14 格外的怪，同样放行。
        far = {"prefab": "spider", "dist": 20.0, "x": 20.0, "z": 0.0}
        self.assertIsNone(self.shield.evaluate(
            _healthy(hp=130, hp_drop=10, hostiles=[far], nearby=[tree])))
        # 真机 read_states(units=True) 的 nearby 混着玩家自己/地皮/装饰这类
        # 无名实体（prefab=None 或 ""，dist 常 <5）：它们不是活怪，不许把
        # 轻伤放行整体判死。hostiles 里的匿名敌怪则仍严格算怪。
        nameless = [
            {"prefab": None, "dist": 1.0},
            {"prefab": "", "dist": 2.0},
            tree,
        ]
        self.assertIsNone(self.shield.evaluate(
            _healthy(hp=130, hp_drop=10, hostiles=[], nearby=nameless)))
        self.assertEqual(self.shield.evaluate(
            _healthy(hp=130, hp_drop=10, hostiles=[{"dist": 2.0}],
                     nearby=nameless)).action, "escape_home")

        # 重击（-20）仍然秒撤，轻伤新规不碰重击。
        act = self.shield.evaluate(
            _healthy(hp=130, hp_drop=20, hostiles=[], nearby=[tree]))
        self.assertEqual(act.action, "escape_home")
        self.assertEqual(act.params.get("hp_drop"), 20)
        # 血线不够（hp=90）仍按突发掉血秒撤。
        act = self.shield.evaluate(
            _healthy(hp=90, hp_drop=10, hostiles=[], nearby=[tree]))
        self.assertEqual(act.action, "escape_home")
        self.assertEqual(act.params.get("hp_drop"), 10)
        # 盲区：nearby 空列表 / 缺失都不放行。
        self.assertEqual(self.shield.evaluate(
            _healthy(hp=130, hp_drop=10, hostiles=[], nearby=[])).action,
            "escape_home")
        blind = _healthy(hp=130, hp_drop=10, hostiles=[])
        blind.pop("nearby")
        self.assertEqual(self.shield.evaluate(blind).action, "escape_home")
        # 14 格内有怪：仍立刻撤离。
        near = {"prefab": "spider", "dist": 12.0, "x": 12.0, "z": 0.0}
        act = self.shield.evaluate(
            _healthy(hp=130, hp_drop=10, hostiles=[near], nearby=[tree]))
        self.assertEqual(act.action, "escape_home")
        # 距离读不出来的怪按「在圈内」保守处理。
        unknown = {"prefab": "spider", "x": 30.0, "z": 0.0}
        self.assertEqual(self.shield.evaluate(
            _healthy(hp=130, hp_drop=10, hostiles=[unknown],
                     nearby=[tree])).action, "escape_home")


class ArmoredChopEscapeTests(unittest.TestCase):
    """穿木甲砍树被猎犬咬：-4 掉血就是突发掉血，砍树中断后必须零截屏逃生。"""

    def setUp(self):
        self.shield = reflex_shield.ReflexShield()

    def test_armored_four_hp_drop_is_acute(self):
        self.assertEqual(reflex_shield.ACUTE_HP_DROP, 10)
        self.assertEqual(reflex_shield.ARMORED_ACUTE_HP_DROP, 4)
        # 黄昏双猎犬、木甲在身、没矛：不反杀，立刻回家。-4 就要报。
        dusk = _healthy(
            hp=136, hp_drop=4, time_phase="dusk",
            hostiles=[
                {"id": 1, "prefab": "hound", "dist": 6.0, "x": 4.0, "z": 3.0},
                {"id": 2, "prefab": "firehound_build", "dist": 8.0, "x": 6.0, "z": 5.0},
            ],
            body_armor={"prefab": "armorwood", "dur": 80},
        )
        act = self.shield.evaluate(dusk)
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        self.assertEqual(act.params.get("hp_drop"), 4)
        # 白天单猎犬满装：-4 也进战场，换矛反杀而不是撤退。
        fight = self.shield.evaluate(_fight_obs(hp=136, hp_drop=4))
        self.assertEqual(fight.action, "fight_hostile")
        # 无甲 -4 仍不报：白天阈值保持 10，别把擦伤都当贴脸。
        self.assertIsNone(self.shield.evaluate(
            _healthy(hp=136, hp_drop=4, hostiles=[], nearby=[])))
        # 旧快照只有 equipped_items：equip_slot=2 的木甲同样算穿甲。
        legacy = _healthy(
            hp=136, hp_drop=4, hostiles=[], nearby=[], body_armor=None,
            equipped_items=[
                {"prefab": "spear", "equip_slot": 1},
                {"prefab": "armorwood", "equip_slot": 2},
            ],
        )
        self.assertEqual(self.shield.evaluate(legacy).action, "escape_home")
        # 木甲只在包里没穿上：不算穿甲，-4 不触发。
        bag_only = _healthy(
            hp=136, hp_drop=4, hostiles=[], nearby=[],
            inventory={"armorwood": 1},
        )
        self.assertIsNone(self.shield.evaluate(bag_only))

    @staticmethod
    def _cb(sens, skills):
        return muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(),
            hippocampus.Hippocampus(path=False), _Reg(**skills),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
            rest_poll_s=0.0, sweep_settle_s=0.0,
        )

    def test_sync_attack_skips_full_observe_when_read_nearby_works(self):
        class Sens(object):
            def __init__(self):
                self.read_nearby_calls = 0
                self.read_fast_calls = 0

            def read_nearby(self):
                self.read_nearby_calls += 1
                return {
                    "nearby": [],
                    "hostiles": [
                        {"id": 1, "prefab": "hound", "dist": 6.0,
                         "x": 6.0, "z": 0.0},
                    ],
                    "hostile_nests": [],
                }

            def read_fast(self):
                self.read_fast_calls += 1
                return {
                    "scene_kind": "sandbox", "in_world": True,
                    "hp": 136, "position": [1.0, 0.0, 2.0],
                }

            def observe(self, force=False, **kwargs):
                raise AssertionError("穿甲挨咬后不许再全量截屏")

        sens = Sens()
        cb = self._cb(sens, {})
        obs = {
            "scene_kind": "sandbox", "in_world": True,
            "time_phase": "dusk", "hp": 140,
            "position": [0.0, 0.0, 0.0],
            "body_armor": {"prefab": "armorwood", "dur": 80},
            "inventory": {"axe": 1, "log": 0},
            "clock": {"phase": "dusk", "deg_to_night": 40.0},
        }
        got = cb._sync_attack(
            _res(False, "UNDER_ATTACK", "砍树途中掉血",
                 delta={"swings": 5, "hp": 136, "hp_drop": 4}),
            obs,
        )
        self.assertEqual(sens.read_nearby_calls, 1)
        self.assertGreaterEqual(sens.read_fast_calls, 1)
        # 穿甲 -4 必须原样写回，脊髓才看得到突发掉血。
        self.assertEqual(got["hp_drop"], 4)
        self.assertEqual(got["hp"], 136)
        self.assertEqual(got["position"], [1.0, 0.0, 2.0])
        # 原 obs 的现场字段一个都不能丢。
        self.assertEqual(got["scene_kind"], "sandbox")
        self.assertEqual(got["time_phase"], "dusk")
        self.assertEqual(got["clock"]["phase"], "dusk")
        self.assertEqual(got["body_armor"]["prefab"], "armorwood")
        self.assertEqual(got["inventory"], {"axe": 1, "log": 0})
        self.assertEqual(len(got["hostiles"]), 1)

    def test_sync_attack_falls_back_to_full_observe_without_read_nearby(self):
        class Sens(_Sens):
            def __init__(self, world):
                _Sens.__init__(self, world)
                self.observes = 0

            def observe(self, force=False, ttl=8.0, check_clock=True):
                self.observes += 1
                return _Sens.observe(self, force=force)

        world = _World(_sandbox(
            hp=136, body_armor={"prefab": "armorwood", "dur": 80},
        ))
        sens = Sens(world)
        cb = self._cb(sens, {})
        obs = {"scene_kind": "sandbox", "hp": 140, "position": [0.0, 0.0, 0.0]}
        got = cb._sync_attack(
            _res(False, "UNDER_ATTACK", "砍树途中掉血",
                 delta={"hp": 136, "hp_drop": 4}),
            obs,
        )
        # 离线 stub 没有 read_nearby / read_full：旧的全量刷新必须兜住。
        self.assertEqual(sens.observes, 1)
        self.assertEqual(got["hp"], 136)
        self.assertEqual(got["hp_drop"], 4)

        # read_nearby 存在但三项全 None（这次没读到）：同样退回全量观测。
        class BlindSens(Sens):
            def read_nearby(self):
                return {"nearby": None, "hostiles": None, "hostile_nests": None}

        blind_world = _World(_sandbox(
            hp=136, body_armor={"prefab": "armorwood", "dur": 80},
        ))
        blind = BlindSens(blind_world)
        cb_blind = self._cb(blind, {})
        got_blind = cb_blind._sync_attack(
            _res(False, "UNDER_ATTACK", "砍树途中掉血",
                 delta={"hp": 136, "hp_drop": 4}),
            {"scene_kind": "sandbox", "hp": 140, "position": [0.0, 0.0, 0.0]},
        )
        self.assertEqual(blind.observes, 1)
        self.assertEqual(got_blind["hp_drop"], 4)

    def test_harvest_forest_under_attack_escapes_home_without_full_observe(self):
        trees = [_tree(1, 2, 0), _tree(2, 3, 0)]
        world = _World(_sandbox(
            hp=140, time_phase="dusk", choppable_trees=list(trees),
            body_armor={"prefab": "armorwood", "dur": 80},
            inventory={"axe": 1, "log": 0, "twigs": 10, "flint": 10, "cutgrass": 10},
        ), phase="dusk")

        class Sens(object):
            def __init__(self, world):
                self.world = world
                self.perception = world
                self.observes = 0
                self.read_nearby_calls = 0

            def observe(self, force=False, ttl=8.0, check_clock=True):
                self.observes += 1
                if self.observes > 1:
                    raise AssertionError("UNDER_ATTACK 之后不许再全量观测")
                return self.world.observe(force=force)

            def check_clock_only(self):
                return self.world.check_clock_only()

            def read_fast(self):
                return {"scene_kind": "sandbox", "hp": 136,
                        "position": [0.0, 0.0, 0.0]}

            def read_nearby(self):
                self.read_nearby_calls += 1
                return {
                    "nearby": [],
                    "hostiles": [
                        {"id": 1, "prefab": "hound", "dist": 6.0,
                         "x": 6.0, "z": 0.0},
                    ],
                    "hostile_nests": [],
                }

        def wood_fn(snap=None, **kwargs):
            return _res(
                False, "UNDER_ATTACK", "砍树途中掉血/低血(hp=136)，立刻中断保命",
                delta={"swings": 5, "hp": 136, "hp_drop": 4},
            )

        escape = _FnSkill(name="escape_home")
        sens = Sens(world)
        cb = self._cb(sens, {
            "woodcut": _FnSkill(wood_fn, "woodcut"), "escape_home": escape,
        })
        got = cb.harvest_forest(target_logs=40, max_trees=5, sweep=False)
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "REFLEX")
        self.assertIsNotNone(got.reflex)
        self.assertEqual(got.reflex.action, "escape_home")
        # 穿甲 -4 写回了，才轮得到脊髓接管；不是等到 -10。
        self.assertEqual(got.reflex.params.get("hp_drop"), 4)
        # 零截屏：只有进门那一次全量观测，UNDER_ATTACK 后直接回家。
        self.assertEqual(sens.observes, 1)
        self.assertGreaterEqual(sens.read_nearby_calls, 1)
        self.assertEqual(len(escape.calls), 1)


class PlanAMoveAbortTests(unittest.TestCase):
    def test_walk_to_aborts_before_next_drag(self):
        import move_skill as MS
        held = []
        ms = MS.MoveSkill(_Joy(), swipe_fn=lambda *a: held.append(a))
        seen = []

        def pos_fn():
            return [0.0, 0.0, 0.0]

        def abort_now(cur):
            seen.append(list(cur))
            return "hound@11"

        got = ms.walk_to(
            pos_fn, [40.0, 0.0, 0.0], arrive_dist=1.6, max_steps=5,
            settle=0, abort_fn=abort_now,
        )
        self.assertTrue(got["aborted"])
        self.assertFalse(got["arrived"])
        self.assertFalse(got["ok"])
        self.assertEqual(got["abort_reason"], "hound@11")
        self.assertEqual(got["steps"], [])
        self.assertEqual(got["position"], [0.0, 0.0, 0.0])
        self.assertEqual(seen, [[0.0, 0.0, 0.0]])
        # 一帧都不再拖摇杆。
        self.assertEqual(held, [])

    def test_walk_to_aborts_after_first_step_only(self):
        import move_skill as MS
        held = []
        ms = MS.MoveSkill(_Joy(), swipe_fn=lambda *a: held.append(a))
        calls = {"n": 0}

        def abort_second(cur):
            calls["n"] += 1
            return None if calls["n"] == 1 else "hp_drop"

        got = ms.walk_to(
            lambda: [0.0, 0.0, 0.0], [40.0, 0.0, 0.0],
            arrive_dist=1.6, max_steps=5, settle=0, abort_fn=abort_second,
        )
        self.assertTrue(got["aborted"])
        self.assertEqual(got["abort_reason"], "hp_drop")
        self.assertEqual(len(got["steps"]), 1)
        self.assertEqual(len(held), 1)

    def test_skill_pack_walk_keeps_old_mocks_working(self):
        class Legacy:
            def __init__(self):
                self.kw = None

            def walk_to(self, pos_fn, target, arrive_dist=0.9, max_steps=8):
                self.kw = (arrive_dist, max_steps)
                return {"ok": True, "arrived": True}

        legacy = Legacy()
        got = SP._walk(
            legacy, [0, 0, 0], [3, 0, 4], pos_fn=lambda: [0, 0, 0],
            abort_fn=lambda _pos: "hound",
        )
        self.assertTrue(got["arrived"])
        self.assertEqual(legacy.kw, (0.9, 10))

        class Modern:
            def __init__(self):
                self.seen = None

            def walk_to(self, *a, **k):
                self.seen = dict(k)
                return {"ok": True, "arrived": True}

        modern = Modern()
        SP._walk(
            modern, [0, 0, 0], [3, 0, 4], pos_fn=lambda: [0, 0, 0],
            abort_fn=lambda _pos: "hound",
        )
        self.assertIn("abort_fn", modern.seen)


class PlanALiveSyncTests(unittest.TestCase):
    def test_walk_syncs_hp_detects_bite_and_aborts(self):
        import move_skill as MS

        class _BiteWorld(object):
            def __init__(self):
                self.fast_calls = 0
                self.snap = _sandbox(hp=140, position=[0.0, 0.0, 0.0])

            def read_fast(self):
                self.fast_calls += 1
                hp = 140 if self.fast_calls == 1 else 120
                return {
                    "scene_kind": "sandbox", "hp": hp, "health": hp,
                    "hunger": 150, "sanity": 140,
                    "position": [float(self.fast_calls * 2), 0.0, 0.0],
                    "in_world": True,
                }

            def observe(self, force=False, **kwargs):
                return self.snap

            def check_clock_only(self):
                return {"dial": True, "phase": "day", "deg_to_night": 180.0}

        world = _BiteWorld()
        swipes = []
        move = MS.MoveSkill(_Joy(), swipe_fn=lambda *a: swipes.append(a))
        escape = _FnSkill(name="escape_home")
        cb, hip = _cb(world, {"escape_home": escape}, move=move)
        cb.sensory = world
        got = cb.goto_landmark({"x": 60.0, "z": 0.0}, sweep=False, max_steps=1)
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "REFLEX")
        self.assertEqual(got.steps, 1)
        # 掉血后按新脱战策略：视野里没有已知敌怪，20 点盲伤不盲目徒步拉 15 格，
        # 直接原地读条回家，避免撞进看不见的高脚鸟/猎犬怀里。只剩原路那 1 步。
        self.assertEqual(len(swipes), 1)
        self.assertEqual(len(escape.calls), 1)
        self.assertGreaterEqual(hip.stats["escapes"], 1)
        # 快读把三维同步回 obs，掉血立刻可判。
        self.assertEqual(world.snap["hp"], 120)
        self.assertEqual(world.snap["hunger"], 150)
        self.assertEqual(world.snap["sanity"], 140)
        events = cb.drain_live_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "hp_drop")
        self.assertEqual(events[0]["from"], 140)
        self.assertEqual(events[0]["to"], 120)
        self.assertEqual(events[0]["delta"], -20)
        # 痛觉标记只活一次，别在内存里粘住。
        self.assertNotIn("hp_drop", world.snap)

    def test_walk_polls_nearby_and_aborts_before_bite(self):
        import move_skill as MS

        class _HoundWorld(object):
            def __init__(self):
                self.snap = _sandbox(hp=140, position=[0.0, 0.0, 0.0])
                self.polls = 0

            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "hp": 140,
                    "position": [4.0, 0.0, 0.0], "in_world": True,
                }

            def read_nearby(self):
                self.polls += 1
                return [{
                    "prefab": "hound", "cls": "UnitCreature",
                    "dist": 11.0, "x": 15.0, "z": 0.0,
                }]

            def observe(self, force=False, **kwargs):
                return self.snap

            def check_clock_only(self):
                return {"dial": True, "phase": "day", "deg_to_night": 180.0}

        world = _HoundWorld()
        swipes = []
        move = MS.MoveSkill(_Joy(), swipe_fn=lambda *a: swipes.append(a))
        escape = _FnSkill(name="escape_home")
        cb, hip = _cb(world, {"escape_home": escape}, move=move)
        cb.sensory = world
        got = cb.goto_landmark({"x": 60.0, "z": 0.0}, sweep=False, max_steps=1)
        self.assertEqual(got.stop_reason, "REFLEX")
        # 第 1 次 swipe 是被 R0 打断的那一步；之后是选项 A 的先反向拉距离脱战步。
        self.assertGreaterEqual(len(swipes), 1)
        self.assertEqual(world.polls, 1)
        self.assertEqual(world.snap["nearby"][0]["prefab"], "hound")
        self.assertEqual(len(escape.calls), 1)
        events = cb.drain_live_events()
        self.assertEqual([row.get("type") for row in events], ["hostile_near"])
        self.assertIn("hound@11", events[0]["reason"])

    def test_harvest_sweep_aborts_on_mid_walk_bite(self):
        import move_skill as MS

        class _BiteHarvestWorld(object):
            def __init__(self):
                self.fast_calls = 0
                self.snap = _sandbox(
                    hp=140, position=[0.0, 0.0, 0.0],
                    nearby=[{
                        "id": 1, "prefab": "log", "actions": [9],
                        "dist": 6.0, "x": 6.0, "z": 0.0,
                    }],
                    choppable_trees=[],
                )

            def read_fast(self):
                self.fast_calls += 1
                hp = 140 if self.fast_calls == 1 else 120
                return {
                    "scene_kind": "sandbox", "hp": hp,
                    "position": [float(self.fast_calls), 0.0, 0.0],
                    "in_world": True,
                }

            def observe(self, force=False, **kwargs):
                return self.snap

            def check_clock_only(self):
                return {"dial": True, "phase": "day", "deg_to_night": 180.0}

        world = _BiteHarvestWorld()
        escape = _FnSkill(name="escape_home")
        cb, hip = _cb(
            world, {"escape_home": escape}, move=MS.MoveSkill(_Joy()),
        )
        cb.sensory = world
        got = cb.harvest_forest(
            target_logs=40, dig_stumps=False, sweep=True, max_trees=2,
        )
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "REFLEX")
        self.assertEqual(len(escape.calls), 1)
        events = cb.drain_live_events()
        self.assertEqual([row.get("type") for row in events], ["hp_drop"])

    def test_cerebellum_on_live_sync_callback_never_breaks_locomotion(self):
        seen = []
        world = _World(_sandbox())
        cb, hip = _cb(
            world, {}, on_live_sync=lambda snap: seen.append(dict(snap)),
        )
        out = cb._sync_live({}, {
            "hp": 120, "hunger": 140, "sanity": 130,
            "position": [1.0, 0.0, 2.0], "scene_kind": "sandbox",
        })
        self.assertEqual(out["hp"], 120)
        self.assertEqual(seen[-1]["hp"], 120)
        self.assertEqual(seen[-1]["position"], [1.0, 0.0, 2.0])
        # HUD 回调抛异常也不能把快读同步带崩。
        def boom(_snap):
            raise RuntimeError("hud boom")
        cb.on_live_sync = boom
        out2 = cb._sync_live({}, {"hp": 110, "scene_kind": "sandbox"})
        self.assertEqual(out2["hp"], 110)
        self.assertEqual(cb.drain_live_events()[0]["type"], "hp_drop")

    def test_runner_live_sync_hud_and_event_drain(self):
        world = _World(_sandbox())
        cb, hip = _cb(world, {})
        brain = cortex.Cortex(offline=True, api_key="")
        with tempfile.TemporaryDirectory() as folder:
            state_path = os.path.join(folder, "hud_state.json")
            events_path = os.path.join(folder, "hud_events.jsonl")
            runner = run_brain.NervousRunner(
                _Sens(world), reflex_shield.ReflexShield(), hip, cb, brain,
                hud_state_path=state_path, hud_events_path=events_path,
                escalation_path=False, max_cycles=5, logger=_ListLog(),
            )
            obs = _sandbox(
                hp=133, hunger=141, sanity=129, position=[7.0, 0.0, 8.0],
            )
            self.assertTrue(runner._live_sync(obs))
            with open(state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            self.assertEqual(state["hp"], 133)
            self.assertEqual(state["hunger"], 141)
            self.assertEqual(state["sanity"], 129)
            self.assertEqual(state["scene"], "sandbox")
            self.assertEqual(state["position"], [7.0, 0.0, 8.0])
            # 近实时只写状态文件，不往事件流里灌噪声。
            self.assertFalse(os.path.exists(events_path))
            obs["hp"] = 101
            self.assertFalse(runner._live_sync(obs))
            with open(state_path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["hp"], 133)
            runner._live_ts = 0.0
            self.assertTrue(runner._live_sync(obs))
            with open(state_path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["hp"], 101)

            cb._live_events = [
                {"type": "hp_drop", "from": 133, "to": 101, "delta": -32},
                {"type": "hostile_near", "reason": "hound@11"},
            ]
            drained = runner._drain_live_events()
            self.assertEqual(
                [row.get("type") for row in drained],
                ["hp_drop", "hostile_near"],
            )
            self.assertEqual(cb.drain_live_events(), [])
            types = [row.get("type") for row in hip.recent_events]
            self.assertIn("hp_drop", types)
            self.assertIn("hostile_near", types)
            # 事件里的 to 回填 _last_hp，下一轮不会把同一次掉血再记一遍。
            self.assertEqual(runner._last_hp, 101.0)


class PlanADeathHaltTests(unittest.TestCase):
    def test_hp_zero_halts_runner_without_escape(self):
        world = _World(_sandbox(hp=0, hostiles=[], nearby=[]))
        escape = _FnSkill(name="escape_home")
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb = muscle_memory.Cerebellum(
            _Sens(world), reflex_shield.ReflexShield(), hip,
            _Reg(escape_home=escape), move_skill=_Move(world),
            now_fn=lambda: 1000.0, night_poll_s=0.0, rest_poll_s=0.0,
            sweep_settle_s=0.0,
        )
        brain = cortex.Cortex(offline=True, api_key="")
        with tempfile.TemporaryDirectory() as folder:
            state_path = os.path.join(folder, "hud_state.json")
            events_path = os.path.join(folder, "hud_events.jsonl")
            esc_path = os.path.join(folder, "escalation_v2.json")
            runner = run_brain.NervousRunner(
                _Sens(world), reflex_shield.ReflexShield(), hip, cb, brain,
                hud_state_path=state_path, hud_events_path=events_path,
                escalation_path=esc_path, max_cycles=20, logger=_ListLog(),
            )
            summary = runner.run()
            self.assertFalse(summary["done"])
            self.assertEqual(summary["reason"], "PLAYER_DEAD")
            self.assertEqual(summary["cycles"], 1)
            self.assertEqual(escape.calls, [])
            with open(esc_path, encoding="utf-8") as handle:
                esc = json.load(handle)
            self.assertEqual(esc["reason"], "PLAYER_DEAD")
            with open(events_path, encoding="utf-8") as handle:
                events = [json.loads(line) for line in handle if line.strip()]
            self.assertTrue(any(row.get("kind") == "escalate" for row in events))
            with open(state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            self.assertEqual(state["kind"], "escalate")
            # 幽灵界面不点回家：直连小脑也返回 player_dead，不发 escape。
            act = cb._check_reflex(dict(_sandbox(hp=0, hostiles=[], nearby=[])))
            self.assertEqual(act.rule_id, "R0")
            self.assertEqual(act.action, "player_dead")
            self.assertEqual(escape.calls, [])


class PlanAEventFlowTests(unittest.TestCase):
    def test_recent_events_ring_persists_and_reaches_cortex(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "memory_v2.json")
            hip = hippocampus.Hippocampus(path=path, load=False)
            hip.set_goal("wood_2_stacks", 40, batch_logs=40)
            hip.visited_cells = [[99, 88]]
            hip.record_event({
                "type": "hp_drop", "from": 140, "to": 120,
                "delta": -20, "scene": "sandbox",
            }, now=5)
            brief = hip.brief_for_cortex([0, 0, 0])
            event = brief["recent_events"][-1]
            self.assertEqual(event["type"], "hp_drop")
            self.assertEqual(event["from"], 140)
            self.assertEqual(event["to"], 120)
            self.assertEqual(event["delta"], -20)
            self.assertEqual(event["scene"], "sandbox")
            self.assertNotIn("visited_cells", brief)

            hip.save()
            loaded = hippocampus.Hippocampus(path=path, load=True)
            self.assertEqual(loaded.recent_events[-1]["type"], "hp_drop")
            self.assertEqual(loaded.recent_events[-1]["ts"], 5.0)

            bodies = []

            def post(url, body, headers, timeout):
                bodies.append(body)
                return 200, _llm_envelope("看到掉血，先回满", "continue", [
                    {"tool": "travel", "args": {"dest": "home"}},
                ])

            brain = cortex.Cortex(
                api_key="test-key-not-real", post_fn=post, offline=False,
            )
            got = brain.think(_cortex_obs(), hip, sensory=sensory.Sensory(None))
            self.assertEqual(got["source"], "opencode_go")
            blob = json.dumps(bodies, ensure_ascii=False)
            self.assertIn("hp_drop", blob)
            self.assertNotIn("visited_cells", blob)
            self.assertNotIn("[99, 88]", blob)
            self.assertNotIn("SECRET_NEARBY_MARKER", blob)
            self.assertNotIn("data:image", blob)
            user = json.loads(bodies[0]["messages"][1]["content"])
            self.assertEqual(
                user["memory"]["recent_events"][-1]["type"], "hp_drop",
            )
            system = bodies[0]["messages"][0]["content"]
            self.assertIn("每 7 天", system)
            self.assertIn("recent_events", system)

        # 急性变化只留最近 6 条，旧事件不无限堆积。
        mem = hippocampus.Hippocampus(path=False)
        for i in range(8):
            mem.record_event({
                "type": "hostile_near", "reason": "hound@%d" % i,
                "scene": "sandbox",
            }, now=10 + i)
        compact = [row for row in mem.recent_events if row.get("type")]
        self.assertEqual(len(compact), 6)
        self.assertEqual(compact[-1]["reason"], "hound@7")
        self.assertEqual(compact[0]["reason"], "hound@2")


class TorchSheathNightRoamTests(unittest.TestCase):
    """白天/黄昏造完火把立刻收回去 + 35% 续火 + 黑夜持火把开雾捡料。

    三条线别混：续火红线 `_TORCH_RELIGHT=35`、夜探出门硬底线
    `_NIGHT_ROAM_MIN_TORCH=55`、走完一步顺手的捡料线
    `_NIGHT_SWEEP_MIN_TORCH=50`。夜探固件故意用 dur=80，落在两条夜探线之上。
    """

    def _equip_probe(self):
        class _Equip(object):
            def __init__(self):
                self.calls = []

            def execute(self, prefab, snap=None, **kwargs):
                self.calls.append(prefab)
                if isinstance(snap, dict):
                    snap["equipped"] = {"prefab": prefab, "dur": 100}
                return _res(reason="换上 %s" % prefab)

        return _Equip()

    def _craft_torch_auto_equip(self):
        def craft(snap=None, **kwargs):
            inv = snap.setdefault("inventory", {})
            inv["torch"] = int(inv.get("torch") or 0) + 1
            snap.setdefault("inventory_items", []).append(
                {"prefab": "torch", "dur": 100, "slot": 0},
            )
            # 手游制造完会自动把火把举到手上。
            snap["equipped"] = {"prefab": "torch", "dur": 100}
            return _res(reason="造火把", delta={"torch": 1})

        return craft

    def test_craft_gear_sheaths_auto_equipped_torch_by_day_and_dusk(self):
        for phase, deg in (("day", 200.0), ("dusk", 60.0)):
            world = _World(_sandbox(
                inventory={
                    "cutgrass": 8, "twigs": 8, "flint": 4, "log": 0, "torch": 0,
                    "axe": 1, "goldenaxe": 1,
                },
                equipped={"prefab": "axe", "dur": 40},
            ), phase=phase)
            world.clock["deg_to_night"] = deg
            equip = self._equip_probe()
            cb, _hip = _cb(world, {
                "craft_torch": _FnSkill(self._craft_torch_auto_equip(), "craft_torch"),
                "equip": equip,
            })
            got = cb.craft_gear(["torch"])
            self.assertTrue(got.ok, (phase, got.summary))
            # 优先进阶斧，其次普通斧。
            self.assertEqual(equip.calls, ["goldenaxe"], phase)
            self.assertEqual(world.snap["equipped"]["prefab"], "goldenaxe", phase)
            self.assertEqual(waterline.carried_count(world.snap, "torch"), 1, phase)

        # 已经是 night 就绝不收：白烧耐久也比熄火挨查理强。
        night_world = _World(_sandbox(
            inventory={
                "cutgrass": 8, "twigs": 8, "flint": 4, "log": 0, "torch": 0,
                "axe": 1, "goldenaxe": 1,
            },
            equipped={"prefab": "axe", "dur": 40},
        ), phase="night")
        night_equip = self._equip_probe()
        cb_night, _hip = _cb(night_world, {
            "craft_torch": _FnSkill(self._craft_torch_auto_equip(), "craft_torch"),
            "equip": night_equip,
        })
        # 只验收火把护栏，不在这里测守夜反射。
        cb_night.reflex_shield = None
        got_night = cb_night.craft_gear(["torch"])
        self.assertTrue(got_night.ok, got_night.summary)
        self.assertEqual(night_equip.calls, [])
        self.assertEqual(night_world.snap["equipped"]["prefab"], "torch")

        # 相位护栏本身：night / imminent_night 直接拒收，连 observe 都不该发。
        guard = self._equip_probe()
        cb_guard, _hip = _cb(_World(_sandbox()), {"equip": guard})
        for phase in ("night", "imminent_night"):
            obs = {
                "scene_kind": "sandbox",
                "clock": {"dial": True, "phase": phase, "deg_to_night": 0.0},
                "equipped": {"prefab": "torch", "dur": 90},
                "inventory": {"axe": 1, "torch": 1},
            }
            self.assertFalse(cb_guard._sheath_torch(obs, force_refresh=True), phase)
        self.assertEqual(guard.calls, [])

    def test_dusk_prep_torch_sheaths_torch_and_keeps_chopping(self):
        def chop(snap=None, **kwargs):
            trees = snap.get("choppable_trees") or []
            if trees:
                trees.pop(0)
            inv = snap.setdefault("inventory", {})
            inv["log"] = int(inv.get("log") or 0) + 1
            return _res(reason="砍倒", delta={"log": 1})

        world = _World(_sandbox(
            choppable_trees=[_tree(1, 2, 0), _tree(2, 3, 0)],
            inventory={
                "cutgrass": 6, "twigs": 6, "flint": 4, "log": 0, "torch": 0,
                "axe": 1, "goldenaxe": 1,
            },
            equipped={"prefab": "axe", "dur": 40},
        ), phase="dusk")
        world.clock["deg_to_night"] = 25.0
        equip = self._equip_probe()
        night = _FnSkill(name="night_hold")
        wood = _FnSkill(chop, "woodcut")
        cb, hip = _cb(world, {
            "craft_torch": _FnSkill(self._craft_torch_auto_equip(), "craft_torch"),
            "equip": equip, "woodcut": wood, "night_hold": night,
        })
        got = cb.harvest_forest(target_logs=20, max_trees=5)
        self.assertNotEqual(got.stop_reason, "REFLEX", got.summary)
        # 造完立刻切回斧头，继续砍下一棵；火把存包里等天黑。
        self.assertEqual(equip.calls, ["goldenaxe"])
        self.assertEqual(len(wood.calls), 2)
        self.assertEqual(night.calls, [])
        self.assertGreaterEqual(hip.stats.get("reflex_interrupts", 0), 1)
        self.assertEqual(waterline.carried_count(world.snap, "torch"), 1)

    def test_dawn_sheath_refreshes_equipped_when_fast_has_no_prefab(self):
        class _DawnSens(object):
            def __init__(self):
                self.observes = 0

            def read_fast(self):
                # 真机 read_fast 的 equipped 恒为 None。
                return {"scene_kind": "sandbox", "hp": 140, "equipped": None}

            def observe(self, force=False, **kwargs):
                self.observes += 1
                return {
                    "scene_kind": "sandbox", "hp": 140,
                    "equipped": {"prefab": "torch", "dur": 100},
                    "inventory": {"goldenaxe": 1, "axe": 1, "torch": 1},
                }

            def check_clock_only(self):
                return {"dial": True, "phase": "day", "deg_to_night": 180.0}

        sens = _DawnSens()
        equip = self._equip_probe()
        cb, _hip = _cb(_World(_sandbox()), {"equip": equip})
        cb.sensory = sens
        obs = {"scene_kind": "sandbox", "hp": 140, "inventory": {"goldenaxe": 1, "axe": 1}}
        # 旧路径：read_fast 没 equipped、旧 obs 也没同步，会漏收。
        self.assertFalse(cb._sheath_torch(obs, force_refresh=False))
        self.assertEqual(equip.calls, [])
        self.assertEqual(sens.observes, 0)
        # 天亮收火把必须主动 observe(force=True) 拿到真实 equipped。
        cb._sheath_torch_at_dawn(obs)
        self.assertEqual(sens.observes, 1)
        self.assertEqual(equip.calls, ["goldenaxe"])
        self.assertEqual(obs["equipped"]["prefab"], "goldenaxe")

    def test_torch_relight_threshold_is_35(self):
        self.assertEqual(muscle_memory._TORCH_RELIGHT, 35)
        self.assertEqual(SP.TORCH_LOW, 35)
        # 34% 已经低于红线，36% 还算健康（旧 25% 会拖到更晚才动）。
        self.assertTrue(muscle_memory._torch_fading(
            {"equipped": {"prefab": "torch", "dur": 34}}))
        self.assertFalse(muscle_memory._torch_fading(
            {"equipped": {"prefab": "torch", "dur": 36}}))

        crafted = []
        equip = self._equip_probe()
        night = SP.NightHoldSkill(
            craft_fn=lambda name, snap=None: crafted.append(name) or {"ok": True},
            equip_skill=equip, hold_s=0,
        )
        result = night.execute({
            "equipped": {"prefab": "torch", "dur": 34},
            "inventory": {"torch": 1, "cutgrass": 4, "twigs": 4},
            "inventory_items": [{"prefab": "torch", "dur": 34, "slot": 0}],
        })
        self.assertTrue(result.ok, result)
        self.assertEqual(crafted, ["torch"])
        self.assertEqual(equip.calls, ["torch"])
        self.assertEqual(result.delta.get("torch"), 1)

        # 36% 不续不换，别在 35% 红线之上白造。
        crafted_high = []
        equip_high = self._equip_probe()
        night_high = SP.NightHoldSkill(
            craft_fn=lambda name, snap=None: crafted_high.append(name) or {"ok": True},
            equip_skill=equip_high, hold_s=0,
        )
        high = night_high.execute({
            "equipped": {"prefab": "torch", "dur": 36},
            "inventory": {"torch": 1, "cutgrass": 4, "twigs": 4},
            "inventory_items": [{"prefab": "torch", "dur": 36, "slot": 0}],
        })
        self.assertTrue(high.ok, high)
        self.assertEqual(crafted_high, [])
        self.assertEqual(equip_high.calls, [])

    def test_night_roam_opens_fog_records_forest_and_sweeps(self):
        snap = _sandbox(
            hp=140, hunger=150, sanity=140, time_phase="night",
            position=[0.0, 0.0, 0.0],
            # dur=80 在 55% 出门线与 50% 捡料线之上，夜探才会放行。
            equipped={"prefab": "torch", "dur": 80},
            inventory={
                "cutgrass": 12, "twigs": 12, "flint": 4, "axe": 1, "torch": 1, "log": 0,
            },
            choppable_trees=[_tree(1, 6, 0), _tree(2, 7, 1)],
            nearby=[
                _unit(21, "grass", 2, 0, 2.0),
                _unit(22, "sapling", 3, 0, 2.2),
                _unit(23, "flint", 4, 0, 2.4),
            ],
            bag_free_slots=8,
        )
        world = _World(snap, phase="night")
        move = _Move(world)
        night = _FnSkill(name="night_hold")
        wood = _FnSkill(name="woodcut")
        cb, hip = _cb(world, {"night_hold": night, "woodcut": wood}, move=move, now=3000.0)
        cb.max_night_polls = 1
        cb._night_hold(snap)
        # 持火把推进了前沿。
        self.assertTrue(move.calls)
        self.assertNotEqual(snap["position"], [0.0, 0.0, 0.0])
        # 树林登记进海马体与探图网格。
        self.assertTrue(hip.forests)
        self.assertGreaterEqual(int(hip.forests[0].get("trees") or 0), 2)
        # 每次夜探最多顺手捡 1 件：草先捡，树枝被 max_picks=1 截在门外。
        swept = (hip.stats.get("swept") or {})
        self.assertEqual(swept.get("cutgrass"), 1)
        self.assertEqual(swept.get("twigs"), 0)
        self.assertEqual(waterline.carried_count(snap, "cutgrass"), 13)
        self.assertEqual(waterline.carried_count(snap, "twigs"), 12)
        self.assertIn("flint", waterline.sweep_targets(snap))
        # 黑夜绝不砍树，也没有 R1 night_hold 递归。
        self.assertEqual(wood.calls, [])
        self.assertEqual(len(night.calls), 1)
        self.assertEqual(hip.stats.get("reflex_interrupts", 0), 0)

    def test_night_roam_aborts_on_hound_and_escapes(self):
        import move_skill as MS

        class _HoundNight(object):
            def __init__(self):
                self.snap = _sandbox(
                    hp=140, hunger=150, sanity=140, time_phase="night",
                    position=[0.0, 0.0, 0.0],
                    equipped={"prefab": "torch", "dur": 80},
                    inventory={
                        "cutgrass": 12, "twigs": 12, "flint": 4,
                        "axe": 1, "torch": 1, "log": 0,
                    },
                    nearby=[], hostiles=[], choppable_trees=[],
                    bag_free_slots=8,
                )
                self.polls = 0

            def read_fast(self):
                return {
                    "scene_kind": "sandbox", "hp": 140,
                    "equipped": None, "in_world": True,
                    "position": [0.0, 0.0, 0.0],
                }

            def read_nearby(self):
                self.polls += 1
                return [{
                    "prefab": "hound", "cls": "UnitCreature",
                    "dist": 10.0, "x": 11.0, "z": 0.0,
                }]

            def observe(self, force=False, **kwargs):
                self.snap["clock"] = {"dial": True, "phase": "night", "deg_to_night": 0.0}
                self.snap["time_phase"] = "night"
                return self.snap

            def check_clock_only(self):
                return {"dial": True, "phase": "night", "deg_to_night": 0.0}

            def invalidate(self):
                pass

        world = _HoundNight()
        swipes = []
        move = MS.MoveSkill(_Joy(), swipe_fn=lambda *a: swipes.append(a))
        escape = _FnSkill(name="escape_home")
        night = _FnSkill(name="night_hold")
        cb, hip = _cb(
            world, {"night_hold": night, "escape_home": escape},
            move=move, now=3000.0,
        )
        cb.sensory = world
        cb.max_night_polls = 3
        cb._night_hold(world.snap)
        # 走中猎犬进入 12 格 → R0 立刻中断摇杆，先反向拉距离再回家。
        self.assertEqual(world.polls, 1)
        self.assertGreaterEqual(len(swipes), 1)
        self.assertEqual(len(escape.calls), 1)
        self.assertGreaterEqual(hip.stats["escapes"], 1)
        events = cb.drain_live_events()
        self.assertEqual([row.get("type") for row in events], ["hostile_near"])
        # 中断走的是 R0，不递归回守夜。
        self.assertEqual(len(night.calls), 1)

    def test_night_sweep_ignores_r1_night_hold_and_still_picks(self):
        snap = _sandbox(
            hp=140, hunger=150, sanity=140, time_phase="night",
            position=[0.0, 0.0, 0.0],
            equipped={"prefab": "torch", "dur": 80},
            inventory={
                "cutgrass": 5, "twigs": 5, "flint": 5, "axe": 1, "torch": 1, "log": 0,
            },
            nearby=[_unit(31, "grass", 1, 0, 1.0)],
            bag_free_slots=6,
        )
        world = _World(snap, phase="night")
        night = _FnSkill(name="night_hold")
        cb, hip = _cb(world, {"night_hold": night}, move=_Move(world), now=6000.0)
        got = cb.sweep_nearby(snap, radius=8.0, max_picks=1, allow_night=True)
        # 夜里的 R1 night_hold 被忽略：捡得到，且不会递归回守夜。
        self.assertEqual(got["picks"], 1)
        self.assertIsNone(got["reflex"])
        self.assertEqual(night.calls, [])
        self.assertEqual(waterline.carried_count(snap, "cutgrass"), 6)
        self.assertEqual((hip.stats.get("swept") or {}).get("cutgrass"), 1)

    def test_night_roam_relights_at_34_and_escapes_without_material(self):
        def _fade_world(mats):
            class _Fade(object):
                def __init__(self):
                    self.snap = _sandbox(
                        hp=140, hunger=150, sanity=140, time_phase="night",
                        position=[0.0, 0.0, 0.0],
                        equipped={"prefab": "torch", "dur": 80},
                        inventory={
                            "cutgrass": 4 if mats else 0,
                            "twigs": 4 if mats else 0,
                            "flint": 4, "axe": 1, "torch": 1, "log": 0,
                        },
                        nearby=[], choppable_trees=[], bag_free_slots=8,
                    )

                def read_fast(self):
                    return {
                        "scene_kind": "sandbox", "hp": 140,
                        "equipped": None, "in_world": True,
                        "position": [0.0, 0.0, 0.0],
                    }

                def observe(self, force=False, **kwargs):
                    self.snap["clock"] = {
                        "dial": True, "phase": "night", "deg_to_night": 0.0,
                    }
                    self.snap["time_phase"] = "night"
                    return self.snap

                def check_clock_only(self):
                    return {"dial": True, "phase": "night", "deg_to_night": 0.0}

                def invalidate(self):
                    pass

            return _Fade()

        class _FadeMove(object):
            """走一段火焰烧到 34%，模拟夜探途中掉耐久。"""

            def __init__(self, world):
                self.world = world
                self.calls = []

            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                z = target[2] if len(target) > 2 else target[1]
                self.calls.append([float(target[0]), float(z)])
                self.world.snap["position"] = [float(target[0]), 0.0, float(z)]
                self.world.snap["equipped"] = {"prefab": "torch", "dur": 34}
                return {"ok": True, "arrived": True, "dist": 0.4}

        def night_craft(snap=None, **kwargs):
            snap["equipped"] = {"prefab": "torch", "dur": 100}
            return _res(reason="续上火把", delta={"torch": 1})

        # 有料：立刻续把，继续守夜不回家。
        rich = _fade_world(mats=True)
        rich_move = _FadeMove(rich)
        rich_night = _FnSkill(night_craft, "night_hold")
        rich_escape = _FnSkill(name="escape_home")
        cb, _hip = _cb(
            rich, {"night_hold": rich_night, "escape_home": rich_escape},
            move=rich_move, now=4000.0,
        )
        cb.sensory = rich
        cb.max_night_polls = 1
        cb._night_hold(rich.snap)
        self.assertTrue(rich_move.calls)
        self.assertEqual(len(rich_night.calls), 2)
        self.assertEqual(rich_escape.calls, [])
        self.assertEqual(rich.snap["equipped"]["dur"], 100)

        # 无料：不硬撑，直接回家。
        dry = _fade_world(mats=False)
        dry_move = _FadeMove(dry)
        dry_night = _FnSkill(name="night_hold")

        def dry_night_fn(snap=None, **kwargs):
            # 入口那次举火把成功；夜探掉到 34% 再续就没料了。
            if len(dry_night.calls) <= 1:
                return _res(reason="举火把")
            return _res(ok=False, code="NO_TORCH_MATERIAL", reason="没料续不上")

        dry_night.fn = dry_night_fn
        dry_escape = _FnSkill(name="escape_home")
        cb_dry, hip_dry = _cb(
            dry, {"night_hold": dry_night, "escape_home": dry_escape},
            move=dry_move, now=4000.0,
        )
        cb_dry.sensory = dry
        cb_dry.max_night_polls = 1
        cb_dry._night_hold(dry.snap)
        self.assertTrue(dry_move.calls)
        self.assertEqual(len(dry_night.calls), 2)
        self.assertEqual(len(dry_escape.calls), 1)
        self.assertGreaterEqual(hip_dry.stats["escapes"], 1)

    def test_night_roam_refuses_when_torch_unconfirmed_or_hp_low(self):
        def _stay_world(**over):
            snap = _sandbox(
                hp=140, hunger=150, sanity=140, time_phase="night",
                position=[0.0, 0.0, 0.0],
                equipped={"prefab": "axe", "dur": 40},
                inventory={
                    "cutgrass": 12, "twigs": 12, "flint": 4,
                    "axe": 1, "torch": 1, "log": 0,
                },
                nearby=[], choppable_trees=[], bag_free_slots=8,
            )
            snap.update(over)
            return snap

        cases = (
            # 没确认手里真举着火把，绝不摸黑乱走。
            ("axe", _stay_world()),
            # 残血：原地保命。
            ("low_hp", _stay_world(
                hp=70, equipped={"prefab": "torch", "dur": 80})),
            # 火把见底且没料续：不出门。
            ("dry_torch", _stay_world(
                equipped={"prefab": "torch", "dur": 34},
                inventory={
                    "cutgrass": 0, "twigs": 0, "flint": 4,
                    "axe": 1, "torch": 1, "log": 0,
                },
            )),
        )
        for label, snap in cases:
            world = _World(snap, phase="night")
            move = _Move(world)
            night = _FnSkill(name="night_hold")
            escape = _FnSkill(name="escape_home")
            cb, _hip = _cb(
                world, {"night_hold": night, "escape_home": escape},
                move=move, now=5000.0,
            )
            cb.max_night_polls = 2
            cb._night_hold(snap)
            self.assertFalse(cb._can_night_roam(snap), label)
            self.assertEqual(move.calls, [], label)
            self.assertEqual(escape.calls, [], label)
            self.assertEqual(len(night.calls), 1, label)


class WoodcutRealMachineDurTests(unittest.TestCase):
    """第 9b 轮实机根因：read_fast 不带 equipped/inventory，耐久只能靠全量读判。

    5 刀后不能把「读不到耐久」当成「耐久没掉」，否则所有 10~15 刀的大树都会在
    第 5 刀被误判 NO_DURABILITY_DROP 拉黑 60 秒，木头永远是 0。
    """

    def _rig(self, dur_seq, fell_after_swings, equip_skill=None):
        """dur_seq: 每次 read_full 读到的斧头耐久；fell_after_swings: 几刀砍倒。"""
        state = {"swings": 0, "chops": 0, "log": 0, "reads": 0}

        def tap(x, y=None):
            if (x, y) == (1904, 660):
                state["swings"] += 1
                state["chops"] += 1
            elif (x, y) == (1980, 845):
                state["log"] += 1

        def read_fast():
            # 真机快门快照：没有 equipped，没有 axe_dur，也没有 nearby。
            return {
                "scene_kind": "sandbox", "in_world": True, "hp": 140,
                "position": [1.0, 0.0, 1.0], "equipped": None,
            }

        def read_full():
            idx = min(state["reads"], len(dur_seq) - 1)
            state["reads"] += 1
            standing = state["swings"] < fell_after_swings
            trees = []
            nearby = []
            if standing:
                trees = [{
                    "unit_id": 5, "prefab": "evergreen", "actions": [5],
                    "dist": 1.2, "x": 1.5, "z": 1.5,
                }]
            else:
                nearby = [
                    {"unit_id": 5, "prefab": "evergreen_stump", "actions": [11],
                     "x": 1.5, "z": 1.5, "dist": 0.6},
                    {"prefab": "log", "x": 1.6, "z": 1.6, "dist": 0.6},
                ]
            return {
                "scene_kind": "sandbox", "position": [1.0, 0.0, 1.0],
                "equipped": {"prefab": "axe", "dur": dur_seq[idx]},
                "inventory": {"axe": 1, "log": state["log"]},
                "choppable_trees": trees, "nearby": nearby,
            }

        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=read_fast, read_full_fn=read_full,
            equip_skill=equip_skill, swing_sleep=0,
            btn_fn=lambda name: (1904, 660) if name == "chop" else (1980, 845),
        )
        return skill, state

    def _snap(self, equipped="axe", axe_dur=100):
        return {
            "equipped": equipped,
            "axe_dur": axe_dur,
            "position": [1.0, 0.0, 1.0],
            "inventory": {"axe": 1, "log": 0},
            "choppable_trees": [{
                "unit_id": 5, "prefab": "evergreen", "actions": [5],
                "dist": 1.2, "x": 1.5, "z": 1.5,
            }],
        }

    def test_big_tree_keeps_chopping_when_full_snapshot_shows_dur_drop(self):
        skill, state = self._rig([95, 90], fell_after_swings=10)
        result = skill.execute(self._snap())
        # 第 1 批 5 刀后全量读看到 100 -> 95，继续砍第 2 批直到树倒捡木。
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.delta["log"], 1)
        self.assertEqual(result.delta["swings"], 10)
        self.assertEqual(result.delta["axe_dur"], -10)
        self.assertNotIn(5, skill.blacklist)
        self.assertEqual(state["chops"], 10)
        self.assertEqual(state["log"], 1)

    def test_full_snapshot_without_dur_drop_still_blacklists(self):
        skill, state = self._rig([100, 100], fell_after_swings=999)
        result = skill.execute(self._snap())
        # 一刀没砍中：全量读也是 100 == 100 且树还在，照旧报没掉耐久。
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "NO_DURABILITY_DROP")
        self.assertTrue(result.retryable)
        self.assertIn(5, skill.blacklist)
        self.assertEqual(state["chops"], 5)
        self.assertEqual(state["log"], 0)
        again = skill.execute(self._snap())
        self.assertEqual(again.code, "NO_TARGET")

    def test_equip_axe_refreshes_dur_start_from_full_snapshot(self):
        equips = []

        class _Equip(object):
            def execute(self, prefab, snap=None, **kwargs):
                equips.append(prefab)
                # 造完铲子会自动装备铲子，切回来这根是耐 90 的，包里另一把只剩 12。
                snap["equipped"] = {"prefab": prefab, "dur": 90}
                return _res(reason="换上 %s" % prefab)

        skill, _state = self._rig([90, 85, 85], fell_after_swings=5, equip_skill=_Equip())
        result = skill.execute(
            self._snap(equipped={"prefab": "shovel", "dur": 40}, axe_dur=12),
        )
        self.assertTrue(result.ok, result)
        self.assertEqual(equips, ["axe"])
        # dur_start 取手里这根 90，不是包里那把残斧的 12。
        self.assertEqual(result.delta["axe_dur"], -5)


class _StepMove(object):
    """记录每一步的 max_steps / arrive，并在走完后把火把烧掉一截。"""

    def __init__(self, world, dur_after=None):
        self.world = world
        self.dur_after = dur_after
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        z = target[2] if len(target) > 2 else target[1]
        self.calls.append({
            "target": [float(target[0]), float(z)],
            "arrive": arrive_dist,
            "max_steps": max_steps,
        })
        self.world.snap["position"] = [float(target[0]), 0.0, float(z)]
        if self.dur_after is not None:
            self.world.snap["equipped"] = {"prefab": "torch", "dur": self.dur_after}
        return {"ok": True, "arrived": True, "dist": 0.5}


class NightRoamTorchFloorTests(unittest.TestCase):
    """第 9b 轮实机：半残火把不许出门夜探，夜探只走单段短步，捡料前复查火把。"""

    def _roam_rig(self, dur_after):
        snap = _sandbox(
            hp=140, hunger=150, sanity=140, time_phase="night",
            position=[0.0, 0.0, 0.0],
            equipped={"prefab": "torch", "dur": 80},
            inventory={
                "cutgrass": 12, "twigs": 12, "flint": 4,
                "axe": 1, "torch": 1, "log": 0,
            },
            nearby=[
                _unit(41, "grass", 1, 0, 1.0),
                _unit(42, "sapling", 1, 1, 1.2),
            ],
            bag_free_slots=8,
        )
        world = _World(snap, phase="night")
        move = _StepMove(world, dur_after=dur_after)
        night = _FnSkill(name="night_hold")
        cb, hip = _cb(world, {"night_hold": night}, move=move, now=8000.0)
        swept = []
        real_sweep = cb.sweep_nearby

        def spy_sweep(obs, radius=8.0, max_picks=4, allow_night=False):
            swept.append({"max_picks": max_picks, "allow_night": allow_night})
            return real_sweep(
                obs, radius=radius, max_picks=max_picks, allow_night=allow_night,
            )

        cb.sweep_nearby = spy_sweep
        return cb, snap, move, swept, hip

    def test_can_night_roam_hard_floor_blocks_half_dead_torch(self):
        # 有满组草枝（mats_ok=True）也不能拿 46% 半残火把往外走。
        snap = _sandbox(
            hp=140, time_phase="night",
            equipped={"prefab": "torch", "dur": 46},
            inventory={
                "cutgrass": 40, "twigs": 15, "flint": 4,
                "axe": 1, "torch": 1, "log": 0,
            },
        )
        world = _World(snap, phase="night")
        cb, _hip = _cb(
            world, {"night_hold": _FnSkill(name="night_hold")},
            move=_Move(world), now=7000.0,
        )
        self.assertFalse(cb._can_night_roam(snap))
        # 阈值 55 是硬底线，正好 55 也不放行，56 才走。
        self.assertEqual(muscle_memory._NIGHT_ROAM_MIN_TORCH, 55)
        self.assertEqual(muscle_memory._NIGHT_SWEEP_MIN_TORCH, 50)
        snap["equipped"] = {"prefab": "torch", "dur": 55}
        self.assertFalse(cb._can_night_roam(snap))
        snap["equipped"] = {"prefab": "torch", "dur": 56}
        self.assertTrue(cb._can_night_roam(snap))

    def test_night_roam_uses_single_short_step_and_one_pick(self):
        cb, snap, move, swept, hip = self._roam_rig(dur_after=75)
        skill = _FnSkill(name="night_hold")
        self.assertFalse(cb._night_roam_step(snap, skill))
        # 单段短步：1 次尝试 3 步，不再 3 方向连走 45 秒不查火把。
        self.assertEqual(len(move.calls), 1)
        self.assertEqual(move.calls[0]["max_steps"], 3)
        self.assertEqual(move.calls[0]["arrive"], 2.5)
        # 火把还有 75%：最多顺手捡 1 件，且走 allow_night 通道。
        self.assertEqual(len(swept), 1)
        self.assertEqual(swept[0]["max_picks"], 1)
        self.assertTrue(swept[0]["allow_night"])
        self.assertEqual((hip.stats.get("swept") or {}).get("cutgrass"), 1)
        self.assertEqual((hip.stats.get("swept") or {}).get("twigs"), 0)

    def test_night_roam_skips_sweep_when_torch_drops_below_50(self):
        cb, snap, move, swept, hip = self._roam_rig(dur_after=48)
        skill = _FnSkill(name="night_hold")
        self.assertFalse(cb._night_roam_step(snap, skill))
        self.assertEqual(len(move.calls), 1)
        self.assertEqual(move.calls[0]["max_steps"], 3)
        # 走完一步烧到 48%（≤ 50）：别再停下来捡，先保住火把。
        self.assertEqual(swept, [])
        self.assertFalse(any((hip.stats.get("swept") or {}).values()))


class _WoodWalk(object):
    """砍树选树走位记录器。不连 adb，也不改世界坐标。"""

    def __init__(self):
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        z = target[2] if len(target) > 2 else target[1]
        self.calls.append((round(float(target[0]), 2), round(float(z), 2)))
        return {"ok": True, "arrived": True, "dist": 0.4}


class PlanBSpiderWoodcutTests(unittest.TestCase):
    """第 9c 轮实机：手游 prefab 带 _build/_cocoon，站蜘蛛网上砍树被啃死。

    1) domain_kb 只做精确匹配，spider_build 漏判成 hostiles: []；
    2) WoodcutSkill 25 秒连砍从不看血，被啃到 20 才切脊髓；
    3) 砍到上限树还在就 TIMEOUT，丢下满地原木。
    """

    def test_mobile_prefab_suffixes_and_nest_helpers(self):
        for name in ("spider_build", "hound_build", "firehound_build",
                     "icehound_build", "crawlinghorror_build", "terrorbeak_build",
                     "spider", "spider_warrior", "hound", "tentacle", "merm",
                     "tallbird", "killerbee", "treeguard_build", "leif_build"):
            self.assertTrue(domain_kb.is_hostile(name), name)
        # 静态巢穴/掉落物/中立单位/地上资源都不许当移动怪，否则路过就回家。
        for name in ("spider_cocoon", "spiderden", "spiderden_1", "spidergland",
                     "spidereggsack", "spiderhat", "houndstooth", "houndmound",
                     "tentaclespike", "mermhouse", "tallbirdegg", "tallbirdnest",
                     "robin_build", "flint", "butterfly", "rabbit", "flower", ""):
            self.assertFalse(domain_kb.is_hostile(name), name)
        # 海象牙、熊獾皮、猎犬哨这类躺在地上的战利品不是活怪。
        for name in ("walrus_tusk", "walrushat", "bearger_fur", "beargervest",
                     "houndwhistle", "tentacleswhip", "deerclops_eyeball",
                     "krampus_sack", "dragonflychest", "mermhead",
                     "spider_hat", "tentacle_spike", "hound_tooth",
                     "spider_gland", "COCOON_BUILD_SPIDERDEN"):
            self.assertFalse(domain_kb.is_hostile(name), name)
        for name in ("spider_cocoon", "spiderden", "spiderden_1", "spiderden_2",
                     "spiderden_3", "SPIDERDEN_BUILD", "spider_cocoon_build",
                     "wasphive", "houndmound", "mermhouse", "tallbirdnest"):
            self.assertTrue(domain_kb.is_hostile_nest(name), name)
        self.assertFalse(domain_kb.is_hostile_nest("spider_build"))
        self.assertFalse(domain_kb.is_hostile_nest("flint"))
        self.assertEqual(domain_kb.engine_prefab("spider_build"), "spider")
        self.assertEqual(domain_kb.engine_prefab("SPIDER_MONSTER"), "spider")

    def test_reflex_flees_mobile_variants_but_not_static_nest(self):
        shield = reflex_shield.ReflexShield()
        spider = _healthy(hp=140, hostiles=[], nearby=[{
            "prefab": "spider_build", "cls": "UnitCreature",
            "dist": 2.5, "x": 2.5, "z": 0.0,
        }])
        act = shield.evaluate(spider)
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")

        # hound_build 是高速怪：10 格就要撤，4.5 格来不及。
        hound = {
            "prefab": "hound_build", "cls": "UnitCreature",
            "dist": 10.0, "x": 10.0, "z": 0.0,
        }
        self.assertEqual(reflex_shield._flee_limit(hound), 12.0)
        act = shield.evaluate(_healthy(hp=140, hostiles=[], nearby=[hound]))
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        for name in ("firehound_build", "icehound_build",
                     "crawlinghorror_build", "terrorbeak_build"):
            self.assertEqual(reflex_shield._flee_limit({
                "prefab": name, "cls": "UnitCreature", "dist": 10.0,
            }), 12.0, name)

        # 静态蜘蛛巢不是移动怪：站在 3.5 格不动，不触发逃跑。
        cocoon = _healthy(hp=140, hostiles=[], nearby=[{
            "prefab": "spider_cocoon", "cls": "UnitCreature",
            "dist": 3.5, "x": 3.5, "z": 0.0,
        }])
        self.assertIsNone(shield.evaluate(cocoon))

    def _skill(self, snap, state, read_fast, read_full, walk=None, equip=None):
        def tap(x, y=None):
            if (x, y) == (1904, 660):
                state["swings"] += 1
            elif (x, y) == (1980, 845):
                state["log"] += 1

        def fast():
            return read_fast(state)

        def full():
            return read_full(state)

        return SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=fast, read_full_fn=full,
            move_skill=walk, equip_skill=equip, swing_sleep=0,
            btn_fn=lambda name: (1904, 660) if name == "chop" else (1980, 845),
        )

    def test_woodcut_skips_twiggy_and_still_chops_evergreen(self):
        """Phase 7a：多枝树 twiggy 只掉树枝，砍它等于白烧斧头耐久。"""
        twiggy = _unit(60, "twiggy", 2.0, 0.0, 2.0, actions=[5])
        twiggy_build = _unit(61, "twiggy_tree_build", -2.0, 0.0, 2.0, actions=[5])
        evergreen = _tree(62, 30.0, 0.0)
        snap = {
            "scene_kind": "sandbox",
            "hp": 140,
            "position": [0.0, 0.0, 0.0],
            "equipped": {"prefab": "axe", "dur": 100},
            "inventory": {"axe": 1, "log": 0},
            "nearby": [],
            "choppable_trees": [twiggy, twiggy_build, evergreen],
        }
        # is_choppable_tree 本身没改：twiggy 仍是「能砍」，只是 WoodcutSkill 不选。
        self.assertTrue(domain_kb.is_choppable_tree(twiggy))
        state = {"swings": 0, "log": 0}

        def read_fast(st):
            return {
                "scene_kind": "sandbox", "hp": 140,
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "tree_present": st["swings"] < 5,
            }

        def read_full(st):
            fallen = st["swings"] >= 5
            return {
                "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0],
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "inventory": {"axe": 1, "log": st["log"]},
                "choppable_trees": [] if fallen else [evergreen],
                "nearby": [{"prefab": "log", "x": 30.4, "z": 0.0, "dist": 0.4}]
                if fallen else [],
            }

        walk = _WoodWalk()
        skill = self._skill(snap, state, read_fast, read_full, walk=walk)
        result = skill.execute(dict(snap))
        self.assertTrue(result.ok, result)
        self.assertEqual(state["log"], 1)
        # 只朝 30 格外的常青树走，两棵多枝树一下都不砍。
        self.assertEqual(walk.calls[0], (30.0, 0.0))
        self.assertNotIn((2.0, 0.0), walk.calls)
        self.assertNotIn((-2.0, 0.0), walk.calls)

        # 视野里只有多枝树：一下都不砍，宁可漫游找真林子也不烧斧头。
        only_twiggy = dict(snap)
        only_twiggy["choppable_trees"] = [twiggy, twiggy_build]
        state2 = {"swings": 0, "log": 0}
        walk2 = _WoodWalk()
        skill2 = self._skill(only_twiggy, state2, read_fast, read_full, walk=walk2)
        skill2.execute(dict(only_twiggy))
        self.assertEqual(state2["swings"], 0)
        self.assertNotIn((2.0, 0.0), walk2.calls)
        self.assertNotIn((-2.0, 0.0), walk2.calls)

    def test_woodcut_skips_trees_near_nest_and_monster(self):
        near_cocoon = _tree(1, 2, 0)
        near_spider = _tree(2, -2, 0)
        safe = _tree(3, 30, 0)
        snap = {
            "scene_kind": "sandbox",
            "hp": 140,
            "position": [0.0, 0.0, 0.0],
            "equipped": {"prefab": "axe", "dur": 100},
            "inventory": {"axe": 1, "log": 0},
            "nearby": [
                _unit(50, "spider_cocoon", 3, 0, 3.0),
                _unit(51, "spider_build", -4, 0, 4.0),
            ],
            "choppable_trees": [near_cocoon, near_spider, safe],
        }
        state = {"swings": 0, "log": 0}

        def read_fast(st):
            return {
                "scene_kind": "sandbox", "hp": 140,
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "tree_present": st["swings"] < 5,
            }

        def read_full(st):
            fallen = st["swings"] >= 5
            return {
                "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0],
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "inventory": {"axe": 1, "log": st["log"]},
                "choppable_trees": [] if fallen else [safe],
                "nearby": [{"prefab": "log", "x": 30.4, "z": 0.0, "dist": 0.4}] if fallen else [],
            }

        walk = _WoodWalk()
        skill = self._skill(snap, state, read_fast, read_full, walk=walk)
        result = skill.execute(dict(snap))
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.delta["swings"], 5)
        # 只朝 30 格外的安全树走，绝不站到蜘蛛巢/蜘蛛身上砍。
        self.assertEqual(walk.calls[0], (30.0, 0.0))
        self.assertNotIn((2.0, 0.0), walk.calls)
        self.assertNotIn((-2.0, 0.0), walk.calls)
        self.assertEqual(state["log"], 1)

        # 周围每棵树都在巢穴 8 格内：不漫游、不乱砍，直接 NO_TARGET。
        near_only = {
            "scene_kind": "sandbox",
            "hp": 140,
            "position": [0.0, 0.0, 0.0],
            "equipped": {"prefab": "axe", "dur": 100},
            "inventory": {"axe": 1, "log": 0},
            "nearby": [_unit(50, "spider_cocoon", 1, 0, 1.0)],
            "choppable_trees": [_tree(1, 2, 0), _tree(2, -2, 0)],
        }
        state2 = {"swings": 0, "log": 0}
        walk2 = _WoodWalk()
        skill2 = self._skill(near_only, state2, read_fast, read_full, walk=walk2)
        blocked = skill2.execute(dict(near_only))
        self.assertFalse(blocked.ok)
        self.assertEqual(blocked.code, "NO_TARGET")
        self.assertEqual(state2["swings"], 0)
        self.assertEqual(walk2.calls, [])

    def test_woodcut_aborts_batch_on_hp_drop_or_low_hp(self):
        target = _tree(1, 3, 0)
        snap = {
            "scene_kind": "sandbox",
            "hp": 140,
            "position": [0.0, 0.0, 0.0],
            "equipped": {"prefab": "axe", "dur": 100},
            "inventory": {"axe": 1, "log": 0},
            "choppable_trees": [target],
        }

        def rig(hp_after_first_batch):
            state = {"swings": 0, "log": 0}

            def read_fast(st):
                # 真机快读就是一张快门：hp + 斧头耐久，没有 nearby。
                hp = 140 if st["swings"] <= 0 else hp_after_first_batch
                return {
                    "scene_kind": "sandbox", "hp": hp,
                    "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                    "tree_present": True,
                }

            def read_full(st):
                return {
                    "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0],
                    "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                    "inventory": {"axe": 1, "log": st["log"]},
                    "choppable_trees": [target], "nearby": [],
                }

            return state, read_fast, read_full

        # 第 1 批 5 刀后 140 → 125（掉 15）：立刻中断，不砍第 2 批。
        state, read_fast, read_full = rig(125)
        skill = self._skill(snap, state, read_fast, read_full, walk=_WoodWalk())
        result = skill.execute(dict(snap))
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "UNDER_ATTACK")
        self.assertFalse(result.retryable)
        self.assertEqual(result.delta["swings"], 5)
        self.assertEqual(state["swings"], 5)
        self.assertEqual(result.delta["hp"], 125.0)
        self.assertEqual(result.delta["hp_drop"], 15.0)
        self.assertIn("hp=125", result.reason)

        # 掉到 55（≤60）：同样是 UNDER_ATTACK。
        state, read_fast, read_full = rig(55)
        skill = self._skill(snap, state, read_fast, read_full, walk=_WoodWalk())
        result = skill.execute(dict(snap))
        self.assertEqual(result.code, "UNDER_ATTACK")
        self.assertEqual(state["swings"], 5)
        self.assertEqual(result.delta["hp_drop"], 85.0)

        # 只掉 5 点、还在 60 以上：不能误报，继续砍到树倒。
        state = {"swings": 0, "log": 0}

        def read_fast_small(st):
            hp = 140 if st["swings"] <= 0 else 135
            return {
                "scene_kind": "sandbox", "hp": hp,
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "tree_present": st["swings"] < 10,
            }

        def read_full_small(st):
            fallen = st["swings"] >= 10
            return {
                "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0],
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "inventory": {"axe": 1, "log": st["log"]},
                "choppable_trees": [] if fallen else [target],
                "nearby": [{"prefab": "log", "x": 3.4, "z": 0.0, "dist": 0.4}] if fallen else [],
            }

        skill = self._skill(snap, state, read_fast_small, read_full_small, walk=_WoodWalk())
        result = skill.execute(dict(snap))
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.delta["swings"], 10)

    def test_harvest_forest_under_attack_escapes_home_without_second_tree(self):
        trees = [_tree(1, 2, 0), _tree(2, 3, 0), _tree(3, 4, 0)]
        # 刷新后的整份快照只报当前血 125，不会报「这一次掉了 15」。
        world = _World(_sandbox(
            hp=125,
            choppable_trees=trees,
            inventory={"axe": 1, "log": 0, "twigs": 10, "flint": 10, "cutgrass": 10},
        ))
        calls = []

        def wood_fn(snap=None, **kwargs):
            calls.append(1)
            return _res(
                False, "UNDER_ATTACK", "砍树途中掉血/低血(hp=125)，立刻中断保命",
                delta={"swings": 5, "hp": 125, "hp_drop": 15},
            )

        wood = _FnSkill(wood_fn, "woodcut")
        escape = _FnSkill(name="escape_home")
        cb, hip = _cb(world, {"woodcut": wood, "escape_home": escape})
        got = cb.harvest_forest(target_logs=40, max_trees=5)
        # 只砍了 1 次：收到 UNDER_ATTACK 立刻交回脊髓，绝不再试砍第二棵树。
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(wood.calls), 1)
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "REFLEX")
        self.assertIsNotNone(got.reflex)
        self.assertEqual(got.reflex.rule_id, "R0")
        self.assertEqual(got.reflex.action, "escape_home")
        # 快照没有 hp_drop，靠 delta 的 -15 补上才触发「突发掉血」。
        self.assertEqual(got.reflex.params.get("hp_drop"), 15)
        self.assertEqual(len(escape.calls), 1)
        self.assertGreaterEqual(hip.stats.get("reflex_interrupts", 0), 1)
        self.assertIn("掉血", got.summary)
        self.assertEqual(got.delta["trees"], 0)

        # 刷新后已经 55 血：低血也当场撤，仍只砍一次。
        low = _World(_sandbox(
            hp=55,
            choppable_trees=list(trees),
            inventory={"axe": 1, "log": 0, "twigs": 10, "flint": 10, "cutgrass": 10},
        ))
        escape_low = _FnSkill(name="escape_home")
        cb_low, _hip_low = _cb(
            low, {"woodcut": _FnSkill(wood_fn, "woodcut"), "escape_home": escape_low},
        )
        got_low = cb_low.harvest_forest(target_logs=40, max_trees=5)
        self.assertEqual(got_low.stop_reason, "REFLEX")
        self.assertEqual(got_low.reflex.action, "escape_home")
        self.assertEqual(len(escape_low.calls), 1)
        self.assertIn("hp=55", got_low.reflex.reason)

    def test_harvest_forest_light_drop_with_clean_view_does_not_escape_home(self):
        """Phase 7a：-10 + 满血 + 视野干净 0 怪，只收这一刀，不跑 3 分钟回家。"""
        trees = [_tree(1, 2, 0), _tree(2, 3, 0)]
        clean = _World(_sandbox(
            hp=130,
            choppable_trees=list(trees),
            # 视野读到了东西（非空 nearby），但里面没有活怪。
            nearby=[_unit(90, "sapling", 1, 1, 1.0)],
            inventory={"axe": 1, "log": 0, "twigs": 10, "flint": 10, "cutgrass": 10},
        ))
        calls = {"n": 0}

        def wood_fn(snap=None, **kwargs):
            calls["n"] += 1
            return _res(
                False, "UNDER_ATTACK", "砍树途中掉血/低血(hp=130)，立刻中断保命",
                delta={"swings": 5, "hp": 130, "hp_drop": 10},
            )

        escape = _FnSkill(name="escape_home")
        cb, _hip = _cb(
            clean, {"woodcut": _FnSkill(wood_fn, "woodcut"), "escape_home": escape},
        )
        got = cb.harvest_forest(target_logs=40, max_trees=5)
        # 轻伤无怪：脊髓不接管，绝不点回家（这正是实机 ~35 分钟的假逃跑损耗）。
        self.assertIsNone(got.reflex)
        self.assertEqual(escape.calls, [])
        self.assertEqual(calls["n"], 1)

        # 同样 -10 但视野全盲：照旧立刻回家。
        blind = _World(_sandbox(
            hp=130,
            choppable_trees=list(trees),
            inventory={"axe": 1, "log": 0, "twigs": 10, "flint": 10, "cutgrass": 10},
        ))
        escape_blind = _FnSkill(name="escape_home")
        cb_blind, _hip2 = _cb(
            blind,
            {"woodcut": _FnSkill(wood_fn, "woodcut"), "escape_home": escape_blind},
        )
        got_blind = cb_blind.harvest_forest(target_logs=40, max_trees=5)
        self.assertEqual(got_blind.reflex.action, "escape_home")
        self.assertEqual(len(escape_blind.calls), 1)

    def test_woodcut_max_batches_picks_ground_logs_then_timeout(self):
        target = _tree(1, 3, 0)
        snap = {
            "scene_kind": "sandbox",
            "hp": 140,
            "position": [0.0, 0.0, 0.0],
            "equipped": {"prefab": "axe", "dur": 100},
            "inventory": {"axe": 1, "shovel": 1, "log": 0},
            "choppable_trees": [target],
        }
        stump = {"prefab": "evergreen_stump", "actions": [11], "x": 3.0, "z": 0.0, "dist": 0.5}

        class _Equip(object):
            def __init__(self):
                self.calls = []

            def execute(self, prefab, snap=None, **kwargs):
                self.calls.append(prefab)
                return _res(reason="换上 %s" % prefab)

        def read_fast_of(st):
            return {
                "scene_kind": "sandbox", "hp": 140,
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "tree_present": True,
            }

        # 树一直不倒，但旁边已经倒了一棵：先把地上原木捡了再说。
        state = {"swings": 0, "log": 0}

        def read_full_with_logs(st):
            return {
                "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0],
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "inventory": {"axe": 1, "shovel": 1, "log": st["log"]},
                "choppable_trees": [target],
                "nearby": [stump, {"prefab": "log", "x": 3.4, "z": 0.0, "dist": 0.4}],
            }

        equip = _Equip()
        walk = _WoodWalk()
        skill = self._skill(snap, state, read_fast_of, read_full_with_logs,
                            walk=walk, equip=equip)
        result = skill.execute(dict(snap))
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.delta["swings"], 25)
        self.assertEqual(result.delta["log"], 1)
        # 没倒的目标树不挖根，跳过挖桩直接捡木。
        self.assertNotIn("stumps_dug", result.delta)
        self.assertEqual(equip.calls, [])
        self.assertEqual(state["log"], 1)

        # 地上一个 log 都没有：维持原来的 TIMEOUT 返回，不再是假 OK。
        state2 = {"swings": 0, "log": 0}

        def read_full_no_logs(st):
            return {
                "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0],
                "equipped": {"prefab": "axe", "dur": 100 - st["swings"]},
                "inventory": {"axe": 1, "shovel": 1, "log": st["log"]},
                "choppable_trees": [target],
                "nearby": [stump],
            }

        skill2 = self._skill(snap, state2, read_fast_of, read_full_no_logs,
                             walk=_WoodWalk(), equip=_Equip())
        timeout = skill2.execute(dict(snap))
        self.assertFalse(timeout.ok)
        self.assertEqual(timeout.code, "TIMEOUT")
        self.assertTrue(timeout.retryable)
        self.assertEqual(timeout.delta.get("swings"), 25)
        self.assertNotIn("log", timeout.delta)
        self.assertEqual(state2["log"], 0)

    def test_waterline_flint_twenty_twigs_thirty_safe_forty(self):
        self.assertEqual(waterline.replenish_target("flint"), 20)
        self.assertEqual(waterline.replenish_target("twigs"), 30)
        self.assertEqual(waterline.replenish_target("cutgrass"), 16)
        self.assertEqual(waterline.DEFAULT_WATERLINES["flint"]["safe"], 40)
        self.assertEqual(waterline.DEFAULT_WATERLINES["twigs"]["safe"], 40)
        self.assertEqual(waterline.DEFAULT_WATERLINES["cutgrass"]["safe"], 40)
        # 顺手捡仍按满组 40 停：到 30 枝、20 燧石还是 SWEEP，不是 FULL。
        partial = {"inventory": {"flint": 20, "twigs": 30, "cutgrass": 40}}
        wl = waterline.evaluate_waterlines(partial)
        self.assertEqual(wl["flint"]["status"], "SWEEP")
        self.assertEqual(wl["twigs"]["status"], "SWEEP")
        self.assertEqual(wl["cutgrass"]["status"], "FULL")


class ProactiveHostileAvoidanceTests(unittest.TestCase):
    """三层主动避险：引擎级识别 / 10 格全局禁区 / 8 格预警先跑开再回家。

    第 1 层不再给每种怪补一个名字：UnitCreature + action 6 就是会咬人的活怪，
    UnitCampItem + action 6 就是会刷怪的巢穴。第 2 层所有走位统一绕开 10 格禁区。
    第 3 层遇到贴脸先朝威胁合斥力反方向拉 15 格脱战，再走 escape_home。
    """

    def _known(self, prefab, dist, cls="UnitCreature", actions=(6, 12), x=None):
        unit = {
            "cls": cls, "prefab": prefab, "actions": list(actions),
            "dist": dist, "x": float(dist if x is None else x), "z": 0.0,
        }
        return unit

    def _snap_from(self, nearby, hp=140, position=None):
        import perception
        rows = [dict(u) for u in nearby]

        class GS:
            def read_states(self, allow_discover=False, units=False, inventory=False):
                return {
                    "health": hp, "hunger": 160, "sanity": 140,
                    "position": list(position or [0.0, 0.0, 0.0]),
                    "in_world": True, "scene_kind": "sandbox",
                    "nearby": rows if units else None,
                    "inventory": {} if inventory else None,
                }

        perc = perception.Perception(gs_mod=GS(), clock_fn=lambda: None)
        return perc.read_full(force=True)

    def test_engine_level_unknown_creature_is_hostile(self):
        unit = self._known("new_season_monster_build", 7.5)
        # 已知表里没有这个 prefab，纯靠引擎类名 + 攻击动作码认出来。
        self.assertFalse(domain_kb.is_hostile("new_season_monster_build"))
        self.assertTrue(domain_kb.is_hostile_unit(unit))
        self.assertFalse(domain_kb.is_hostile_nest_unit(unit))

        snap = self._snap_from([unit])
        self.assertEqual(snap["scene_kind"], "sandbox")
        self.assertEqual([u["prefab"] for u in snap["hostiles"]],
                         ["new_season_monster_build"])
        self.assertEqual(snap["hostile_nests"], [])

        act = reflex_shield.ReflexShield().evaluate(snap)
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        self.assertTrue(act.params.get("flee"))
        self.assertEqual(act.params.get("threat_pos"), [7.5, 0.0, 0.0])

    def test_engine_level_unknown_nest_is_not_a_monster(self):
        nest = self._known(
            "unknown_den_build", 3.5, cls="UnitCampItem", actions=(6, 22),
        )
        self.assertTrue(domain_kb.is_hostile_nest_unit(nest))
        self.assertFalse(domain_kb.is_hostile_unit(nest))

        snap = self._snap_from([nest])
        self.assertEqual(snap["hostiles"], [])
        self.assertEqual([u["prefab"] for u in snap["hostile_nests"]],
                         ["unknown_den_build"])
        # 静态巢穴只影响走位，绝不触发逃回家。
        self.assertIsNone(reflex_shield.ReflexShield().evaluate(snap))

    def test_passive_creatures_and_friendly_camps_are_never_hostile(self):
        # 带 action 6 也不行：兔子/蜜蜂/牛/猪人不主动咬人。
        for prefab in ("rabbit_build", "beefalo_build", "bee_build", "pigman_build"):
            unit = self._known(prefab, 2.0)
            self.assertFalse(domain_kb.is_hostile_unit(unit), prefab)
        # 乌鸦连攻击动作都没有，别按引擎类名误判。
        crow = {"cls": "UnitCreature", "prefab": "crow_build", "actions": [],
                "dist": 2.0, "x": 2.0, "z": 0.0}
        self.assertFalse(domain_kb.is_hostile_unit(crow))

        for prefab in ("pighouse", "home_stock", "campfire"):
            unit = self._known(prefab, 4.0, cls="UnitCampItem", actions=(6,))
            self.assertFalse(domain_kb.is_hostile_nest_unit(unit), prefab)
        # 反过来，真巢穴仍要认出来。
        self.assertTrue(domain_kb.is_hostile_nest_unit(
            self._known("spider_cocoon", 4.0, cls="UnitCampItem", actions=(6,))))

        snap = self._snap_from([
            self._known("rabbit_build", 1.5),
            self._known("bee_build", 2.5),
            self._known("pighouse", 3.0, cls="UnitCampItem", actions=(6,)),
        ])
        self.assertEqual(snap["hostiles"], [])
        self.assertEqual(snap["hostile_nests"], [])
        summary = sensory.nearby_summary(snap)
        self.assertEqual(summary["hostiles"]["count"], 0)
        self.assertEqual(summary["nests"]["count"], 0)

    def test_passive_prefab_variants_are_never_hostile(self):
        # 实机真实快照：蝴蝶/知更鸟/兔子都带 action 6，但是被动生物，不逃回家。
        for prefab, actions in (
            ("butterfly_basic", (6, 45, 61, 125)),
            ("robin_build", (61, 125, 6)),
            ("rabbit_build", (61, 6, 259, 125)),
        ):
            unit = self._known(prefab, 2.0, actions=actions)
            self.assertFalse(domain_kb.is_hostile_unit(unit), prefab)

        # 下划线变体走被动名字前缀：rabbit_winter、beefalo_domesticated。
        for prefab in ("rabbit_winter", "beefalo_domesticated"):
            unit = self._known(prefab, 3.0, actions=(6,))
            self.assertFalse(domain_kb.is_hostile_unit(unit), prefab)

        # 反过来，killerbee 不以 bee_ 开头、pigguard 不以 pigman_ 开头，仍算敌怪。
        for prefab in ("killerbee_basic", "pigguard_build"):
            unit = self._known(prefab, 6.0, actions=(6, 12))
            self.assertTrue(domain_kb.is_hostile_unit(unit), prefab)

        # 快照层面也不该把这些变体收进 hostiles。
        snap = self._snap_from([
            self._known("butterfly_basic", 1.5, actions=(6, 45, 61, 125)),
            self._known("robin_build", 2.5, actions=(61, 125, 6)),
            self._known("rabbit_build", 3.0, actions=(61, 6, 259, 125)),
        ])
        self.assertEqual(snap["hostiles"], [])

    def test_collect_danger_zones_radii_and_geometry(self):
        snap = {
            "nearby": [
                self._known("spider_build", 12.0),
                self._known("spider_cocoon", 20.0, cls="UnitCampItem", actions=(6,)),
            ],
            "hostiles": [self._known("hound_build", 30.0)],
            "hostile_nests": [],
        }
        zones = SP.collect_danger_zones(snap)
        radii = sorted((round(x), round(z), round(r)) for x, z, r in zones)
        self.assertEqual(radii, [
            (12, 0, 10.0), (20, 0, 10.0), (30, 0, 14.0),
        ])
        one = [(12.0, 0.0, 10.0)]
        self.assertTrue(SP.point_in_danger((12.0, 9.9), one))
        self.assertFalse(SP.point_in_danger((-40.0, 0.0), one))
        # 起点已在圆内、终点更远：这是逃跑方向，不许判成撞危险。
        self.assertFalse(SP.segment_hits_danger((12.0, 0.0), (40.0, 0.0), one))
        # 从圆外横穿圆心：必须拦。
        self.assertTrue(SP.segment_hits_danger((-10.0, 0.0), (40.0, 0.0), one))
        # 多圆叠加时同样成立：贴着边绕开的短段不拦，横穿就拦。
        self.assertTrue(SP.segment_hits_danger((-10.0, 0.0), (40.0, 0.0), zones))
        self.assertFalse(SP.segment_hits_danger((-10.0, 40.0), (40.0, 40.0), zones))

    def test_sweep_nearby_skips_loot_inside_nest_zone(self):
        nest = self._known("spider_cocoon", 18.0, cls="UnitCampItem", actions=(6,))
        near_log = _unit(1, "log", 14, 0, 14.0)
        near_flint = _unit(2, "flint", 16, 0, 15.0)
        safe_log = _unit(3, "log", 4, 0, 4.0)
        safe_flint = _unit(4, "flint", -6, 0, 6.0)
        snap = _sandbox(
            position=[0.0, 0.0, 0.0],
            nearby=[nest, near_log, near_flint, safe_log, safe_flint],
        )
        world = _World(snap)
        move = _Move(world)
        cb, _hip = _cb(world, {}, move=move, now=5000.0)
        got = cb.sweep_nearby(snap, radius=20.0, max_picks=4)
        self.assertEqual(got["picks"], 2)
        self.assertGreaterEqual(got["swept"].get("log", 0), 1)
        self.assertGreaterEqual(got["swept"].get("flint", 0), 1)
        walked = {(round(p[0], 1), round(p[1], 1)) for p in move.calls}
        # 巢穴 10 格内的圆木/燧石一律不捡，绝不为了捡木踩蜘蛛网。
        self.assertNotIn((14.0, 0.0), walked)
        self.assertNotIn((16.0, 0.0), walked)
        self.assertIn((4.0, 0.0), walked)

        # 会跑的蜘蛛同样画禁区：离它 4 格的圆木也不捡。
        spider = self._known("spider_build", 30.0, x=30.0)
        snap2 = _sandbox(
            position=[0.0, 0.0, 0.0],
            nearby=[spider, _unit(5, "log", 34, 0, 34.0), safe_log],
        )
        world2 = _World(snap2)
        move2 = _Move(world2)
        cb2, _hip2 = _cb(world2, {}, move=move2, now=5000.0)
        got2 = cb2.sweep_nearby(snap2, radius=40.0, max_picks=4)
        self.assertEqual(got2["picks"], 1)
        walked2 = {(round(p[0], 1), round(p[1], 1)) for p in move2.calls}
        self.assertNotIn((34.0, 0.0), walked2)
        self.assertIn((4.0, 0.0), walked2)

    def test_next_frontier_avoids_nest_zone_and_crossing(self):
        nest = self._known("spider_cocoon", 10.0, cls="UnitCampItem", actions=(6,),
                           x=10.0)
        nest["z"] = 6.0
        zones = SP.collect_danger_zones({"nearby": [nest]})
        self.assertTrue(zones)
        ex = SP.MapExplorer(cell_size=10.0)
        dest = ex.next_frontier([0.0, 0.0, 0.0], danger_zones=zones, max_ring=2)
        self.assertIsNotNone(dest)
        self.assertFalse(SP.point_in_danger(dest, zones))
        self.assertFalse(SP.segment_hits_danger((0.0, 0.0), dest, zones))
        # 直线穿过禁区的格子 (20, 0) 不能被选。
        self.assertNotEqual([round(v, 3) for v in dest], [20.0, 0.0, 0.0])
        # 不传 danger_zones 时行为 100% 不变：最近格 (10, 0) 照旧。
        legacy = SP.MapExplorer(cell_size=10.0)
        self.assertEqual(legacy.next_frontier([0.0, 0.0, 0.0], max_ring=2),
                         [10.0, 0.0, 0.0])

    def test_step_frontier_walks_around_nest(self):
        nest = self._known("spider_cocoon", 20.0, cls="UnitCampItem", actions=(6,),
                           x=20.0)
        snap = _sandbox(position=[0.0, 0.0, 0.0], nearby=[nest])
        world = _World(snap)
        move = _Move(world)
        cb, _hip = _cb(world, {}, move=move, now=5000.0,
                       explorer=SP.MapExplorer(cell_size=16.0))
        self.assertTrue(cb._step_frontier(snap, max_attempts=1, max_steps=2))
        self.assertTrue(move.calls)
        self.assertNotEqual(move.calls[0], [16.0, 0.0])
        zones = SP.collect_danger_zones(snap)
        self.assertFalse(
            SP.point_in_danger(move.calls[0], zones)
            or SP.segment_hits_danger((0.0, 0.0), move.calls[0], zones)
        )

    def test_gather_nearest_skips_resources_in_nest_zone(self):
        nest = self._known("spider_cocoon", 14.0, cls="UnitCampItem", actions=(6,),
                           x=14.0)
        near = _unit(1, "flint", 14, 0, 3.0)
        safe = _unit(2, "flint", -7, 0, 7.0)
        snap = _sandbox(position=[0.0, 0.0, 0.0], nearby=[nest, near, safe])
        skill = SP.GatherSkill("gather_flint", "flint", now_fn=lambda: 5000.0)
        self.assertEqual(skill._nearest(snap, 5000.0)["id"], 2)
        # 没有敌怪/巢穴时仍选最近的那个，旧行为不变。
        no_nest = _sandbox(position=[0.0, 0.0, 0.0], nearby=[near, safe])
        self.assertEqual(skill._nearest(no_nest, 5000.0)["id"], 1)

    def test_goto_landmark_detours_around_nest(self):
        nest = self._known("spider_cocoon", 16.0, cls="UnitCampItem", actions=(6,),
                           x=16.0)
        snap = _sandbox(position=[0.0, 0.0, 0.0], nearby=[nest])
        world = _World(snap)
        move = _Move(world)
        cb, _hip = _cb(world, {}, move=move, now=5000.0)
        got = cb.goto_landmark({"x": 60.0, "z": 0.0}, sweep=False, max_steps=1)
        self.assertEqual(got.steps, 1)
        self.assertTrue(move.calls)
        # 原直线落点 (16, 0) 正好是巢穴圆心，必须偏转出去。
        self.assertNotEqual(move.calls[0], [16.0, 0.0])
        zones = SP.collect_danger_zones(snap)
        self.assertFalse(SP.point_in_danger(move.calls[0], zones))
        self.assertFalse(SP.segment_hits_danger((0.0, 0.0), move.calls[0], zones))

    def test_reflex_flee_line_raised_to_eight_units(self):
        self.assertEqual(reflex_shield.FLEE_DIST, 8.0)
        self.assertEqual(reflex_shield.FAST_HOSTILE_FLEE_DIST, 12.0)
        shield = reflex_shield.ReflexShield()
        near = _healthy(nearby=[self._known("spider", 7.5)])
        act = shield.evaluate(near)
        self.assertIsNotNone(act)
        self.assertEqual((act.rule_id, act.action), ("R0", "escape_home"))
        self.assertTrue(act.params.get("flee"))
        self.assertEqual(act.params.get("threat_pos"), [7.5, 0.0, 0.0])
        # 8 格外不再触发；高速怪仍按 12 格提前撤。
        self.assertIsNone(shield.evaluate(_healthy(nearby=[self._known("spider", 10.0)])))
        fast = shield.evaluate(_healthy(nearby=[self._known("hound_build", 11.0)]))
        self.assertIsNotNone(fast)
        self.assertEqual(fast.action, "escape_home")

    def test_escape_runs_away_before_going_home(self):
        events = []

        class _OrderMove(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                events.append(("move", list(target)))
                return {"ok": True, "arrived": True, "dist": 0.4}

        class _OrderEscape(object):
            def escape_home(self, snap=None, **kwargs):
                events.append(("escape_home", snap))
                return _res(reason="回家")

        act = {
            "rule_id": "R0", "action": "escape_home",
            "params": {"flee": True, "why": "spider@2.5",
                       "threat_pos": [-70.0, 0.0, 58.0]},
        }
        world = _World(_sandbox(position=[-66.0, 0.0, 58.0]))
        cb, _hip = _cb(world, {"escape_home": _OrderEscape()},
                       move=_OrderMove(), now=5000.0)
        cb._escape(world.snap, act=act)
        # 严格顺序：先 move 拉开距离，再 escape_home。
        self.assertEqual([row[0] for row in events], ["move", "escape_home"])
        target = events[0][1]
        # 威胁在西边 (-70)，人 (-66) 必须朝东 (+X) 跑，且要跑出去。
        self.assertGreater(target[0], -66.0)
        self.assertAlmostEqual(target[0], -51.0, places=1)
        self.assertEqual(world.snap["position"][0], target[0])

        # _run_reflex 必须把 act 传进 _escape，否则参数丢了就不跑了。
        events[:] = []
        world2 = _World(_sandbox(position=[-66.0, 0.0, 58.0]))
        cb2, _hip2 = _cb(world2, {"escape_home": _OrderEscape()},
                         move=_OrderMove(), now=5000.0)
        cb2._run_reflex(dict(act), world2.snap)
        self.assertEqual([row[0] for row in events], ["move", "escape_home"])
        self.assertGreater(events[0][1][0], -66.0)


class FrogAndPondAvoidanceTests(unittest.TestCase):
    """角蛙与青蛙池塘进主动躲避清单。

    角蛙按前缀认，即使快照缺 cls/actions 也要认成敌怪；蛙腿/三明治/水花/宠物
    青蛙用禁配表排除，绝不误判。青蛙池塘是刷新点，pond / pond_build / pond_mos
    都要画 10 格禁区，但 pond_algae 这类地上杂物不算。
    """

    def test_frog_prefabs_are_hostile_without_cls_or_actions(self):
        for name in ("frog", "frog_build", "frog_basic", "FROG_BUILD"):
            self.assertTrue(domain_kb.is_hostile(name), name)
        self.assertEqual(domain_kb.engine_prefab("frog_build"), "frog")
        # 快照缺 cls/actions 也得认出来，否则角蛙贴脸了还不跑。
        self.assertTrue(domain_kb.is_hostile_unit({"prefab": "frog_build"}))
        self.assertTrue(domain_kb.is_hostile_unit({"name": "frog", "dist": 3.0}))
        self.assertTrue(domain_kb.is_hostile_unit({
            "prefab": "frog_build", "cls": "UnitCreature",
            "actions": [6, 12], "dist": 5.0, "x": 5.0, "z": 0.0,
        }))

    def test_frog_loot_food_fx_and_critter_are_never_hostile(self):
        for name in ("froglegs", "froglegs_cooked", "frogglebunwich",
                     "frogsplash", "critter_frog", "critter_frog_paper",
                     "frognewton", "frogheadhat", "FROGLEGS"):
            self.assertFalse(domain_kb.is_hostile(name), name)
        # 带攻击码也一样：掉在地上的蛙腿不是怪，不许吓得回家。
        self.assertFalse(domain_kb.is_hostile_unit({
            "prefab": "froglegs", "cls": "UnitCreature", "actions": [6],
            "dist": 2.0, "x": 2.0, "z": 0.0,
        }))

    def test_pond_is_hostile_nest_but_algae_is_not(self):
        for name in ("pond", "pond_build", "pond_mos", "POND_BUILD"):
            self.assertTrue(domain_kb.is_hostile_nest(name), name)
        for name in ("pond_algae", "algae", "flint", ""):
            self.assertFalse(domain_kb.is_hostile_nest(name), name)

    def test_danger_zones_cover_frog_and_pond(self):
        snap = _healthy(nearby=[
            {"prefab": "frog_build", "dist": 12.0, "x": 12.0, "z": 0.0},
            {"prefab": "pond", "dist": 25.0, "x": 25.0, "z": 0.0},
            {"prefab": "pond_algae", "dist": 6.0, "x": 6.0, "z": 0.0},
        ])
        zones = SP.collect_danger_zones(snap)
        radii = sorted((round(x), round(z), round(r)) for x, z, r in zones)
        # 角蛙和池塘都是 10 格；pond_algae 不画圆。
        self.assertEqual(radii, [(12, 0, 10.0), (25, 0, 10.0)])
        self.assertTrue(SP.point_in_danger((12.0, 9.9), zones))
        self.assertTrue(SP.point_in_danger((25.0, 0.0), zones))
        self.assertFalse(SP.point_in_danger((0.0, 0.0), zones))

    def test_reflex_escapes_near_frog(self):
        shield = reflex_shield.ReflexShield()
        near = _healthy(nearby=[{
            "prefab": "frog_build", "cls": "UnitCreature",
            "actions": [6, 12], "dist": 5.0, "x": 5.0, "z": 0.0,
        }])
        act = shield.evaluate(near)
        self.assertIsNotNone(act)
        self.assertEqual((act.rule_id, act.action), ("R0", "escape_home"))
        self.assertTrue(act.params.get("flee"))
        self.assertEqual(act.params.get("threat_pos"), [5.0, 0.0, 0.0])
        # 8 格预警线之外不再触发。
        far = _healthy(nearby=[{
            "prefab": "frog_build", "dist": 9.0, "x": 9.0, "z": 0.0,
        }])
        self.assertIsNone(shield.evaluate(far))


def _paint_bag_x(arr, color=(238, 231, 206), t=6):
    """在右上白叉区画一个米白叉。t 是笔画粗细，跟真机那个叉差不多。"""
    h, w = arr.shape[:2]
    y0, y1 = int(h * 0.035), int(h * 0.095)
    x0, x1 = int(w * 0.905), int(w * 0.942)
    hh, ww = max(1, y1 - y0), max(1, x1 - x0)
    n = max(hh, ww)
    half = max(0, int(t) // 2)
    for i in range(n):
        fy = y0 + int(round(i * (hh - 1) / float(max(1, n - 1))))
        fa = x0 + int(round(i * (ww - 1) / float(max(1, n - 1))))
        fb = x0 + int(round((ww - 1) - i * (ww - 1) / float(max(1, n - 1))))
        for fx in (fa, fb):
            arr[max(0, fy - half):fy + half + 1, max(0, fx - half):fx + half + 1] = color
    return arr


def _bag_panel_frame(with_bar=True, with_x=True, h=1080, w=2400):
    """合成背包面板：深棕顶栏 + 右上米白叉。灰底既不算深棕也不算米白。"""
    import numpy as np
    arr = np.full((h, w, 3), (88, 88, 92), dtype=np.uint8)
    if with_bar:
        arr[int(h * 0.025):int(h * 0.105), int(w * 0.765):int(w * 0.885)] = (74, 55, 33)
    if with_x:
        _paint_bag_x(arr)
    return arr


def _world_frame(kind="grass", h=1080, w=2400):
    """合成世界画面：纯黑、草地、右上小地图。"""
    import numpy as np
    if kind == "black":
        return np.zeros((h, w, 3), dtype=np.uint8)
    arr = np.full((h, w, 3), (58, 104, 52), dtype=np.uint8)
    if kind == "minimap":
        y0, y1 = int(h * 0.02), int(h * 0.11)
        x0, x1 = int(w * 0.74), int(w * 0.95)
        arr[y0:y1, x0:x1] = (70, 95, 60)
        # 小地图里几块棕色地形，只占顶栏区三成左右（真机是 0.17~0.34）。
        arr[y0:y0 + (y1 - y0) // 3, x0:x1] = (86, 62, 40)
    return arr


class BagCloseXTests(unittest.TestCase):
    """背包「深棕顶栏 + 右上米白叉」要认得，别把世界画面当面板。"""

    def test_bag_panel_close_x(self):
        arr = _bag_panel_frame()
        # 米白叉不是红叉，红叉检测必须还是 False，不能靠放宽红色阈值蒙过去。
        self.assertFalse(clock.has_red_close_x(arr))
        self.assertTrue(clock.has_bag_close_x(arr))
        self.assertTrue(clock.has_close_x(arr))

    def test_bag_needs_both_bar_and_x(self):
        # 只有顶栏没有叉 / 只有叉没有顶栏，都不算背包面板。
        self.assertFalse(clock.has_bag_close_x(_bag_panel_frame(with_x=False)))
        self.assertFalse(clock.has_bag_close_x(_bag_panel_frame(with_bar=False)))
        self.assertFalse(clock.has_close_x(_bag_panel_frame(with_bar=False)))

    def test_world_screen_is_not_bag(self):
        for kind in ("black", "grass", "minimap"):
            arr = _world_frame(kind)
            self.assertFalse(clock.has_bag_close_x(arr), kind)
            self.assertFalse(clock.has_close_x(arr), kind)

    def test_red_close_x_still_works(self):
        import numpy as np
        arr = _world_frame("grass")
        cx, cy = int(2400 * 0.9187), int(1080 * 0.0509)
        arr[cy - 20:cy + 21, cx - 20:cx + 21] = (220, 30, 30)
        self.assertTrue(clock.has_red_close_x(arr))
        self.assertFalse(clock.has_bag_close_x(arr))
        self.assertTrue(clock.has_close_x(arr))
        self.assertFalse(clock.has_close_x(np.zeros((4, 4, 3), dtype=np.uint8)))

    def test_bag_close_x_input_guards(self):
        import numpy as np
        self.assertFalse(clock.has_bag_close_x(None))
        self.assertFalse(clock.has_bag_close_x(np.zeros((4, 4, 3), dtype=np.uint8)))
        self.assertFalse(clock.has_bag_close_x(np.zeros((1080, 2400), dtype=np.uint8)))
        # RGBA 也要能吃（_rgb 只留前三通道）。
        rgba = np.dstack([_bag_panel_frame(), np.full((1080, 2400, 1), 255, np.uint8)])
        self.assertTrue(clock.has_bag_close_x(rgba))

    def test_bag_close_x_on_real_shots(self):
        """真机 2400x1080：背包开着米白 0.1210/深棕 1.0000，世界 0.0000/0.17~0.34。"""
        shots = (
            ("/tmp/run11-stuck.png", True),
            ("/tmp/run11-home.png", False),
            ("/tmp/run9b-check.png", False),
            ("/tmp/run9c-exit.png", False),
        )
        if not all(os.path.exists(path) for path, _want in shots):
            self.skipTest("背包/世界截图不在本机")
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("没有 pillow")
        import numpy as np
        for path, want in shots:
            arr = np.asarray(Image.open(path))
            self.assertEqual(clock.has_bag_close_x(arr), want, path)
            self.assertEqual(clock.has_close_x(arr), want, path)


def _paint_red_x(arr, xf, yf, half=28, t=5, color=(220, 30, 30)):
    """在归一化坐标处画一个红叉。t 是笔画粗细，覆盖率要过 0.12 门槛。"""
    h, w = arr.shape[:2]
    cx, cy = int(w * float(xf)), int(h * float(yf))
    half = max(2, int(half))
    span = max(0, int(t) // 2)
    for i in range(-half, half + 1):
        y = min(max(0, cy + i), h - 1)
        for d in range(-span, span + 1):
            for x in (cx + i + d, cx - i + d):
                x = min(max(0, x), w - 1)
                arr[y, x] = color
    return arr


def _paint_blob(arr, xf, yf, color, half=40):
    """在归一化坐标处涂一整块实色，模拟树冠/地形盖住检测窗。"""
    h, w = arr.shape[:2]
    cx, cy = int(w * float(xf)), int(h * float(yf))
    half = max(1, int(half))
    y0, y1 = max(0, cy - half), min(h, cy + half + 1)
    x0, x1 = max(0, cx - half), min(w, cx + half + 1)
    arr[y0:y1, x0:x1] = color
    return arr


class DailyPopupCloseXTests(unittest.TestCase):
    """04:00 每日签到弹窗《探险启程》的红叉内缩在 (1875,132)，不是 panel_close。"""

    def test_daily_popup_x_detected_and_keyed(self):
        arr = _paint_red_x(_world_frame("grass"), 0.78125, 0.122222)
        self.assertTrue(clock.has_daily_popup_close_x(arr))
        # 它离 panel_close 很远，普通红叉检测必须还是 False。
        self.assertFalse(clock.has_red_close_x(arr))
        self.assertFalse(clock.has_bag_close_x(arr))
        self.assertEqual(clock.close_x_coord_key(arr), "popup_daily_close")
        self.assertTrue(clock.has_close_x(arr))

    def test_autumn_birch_crown_is_not_daily_popup(self):
        """Run #13 Cycle 45–50：秋桦红橙树冠压在 (1875,132) 上，不许当成签到红叉。

        树冠典型 RGB (165~185, 95~115, 45~65) 能过 panel_close 的宽松红阈值，
        但过不了签到叉的鲜红判定；否则 R2 会连点 5 轮空气直到 STALLED 止损。
        """
        for color in ((175, 98, 52), (182, 102, 58)):
            arr = _world_frame("grass")
            _paint_blob(arr, 0.78125, 0.122222, color, half=40)
            self.assertFalse(clock.has_daily_popup_close_x(arr), color)
            self.assertIsNone(clock.close_x_coord_key(arr), color)
            self.assertFalse(clock.has_close_x(arr), color)
            # 同一片橙褐树冠上盖一颗鲜红叉，仍然必须认出来：收紧不能收过头。
            fresh = _paint_red_x(arr, 0.78125, 0.122222, color=(200, 45, 45))
            self.assertTrue(clock.has_daily_popup_close_x(fresh), color)

    def test_plain_world_has_no_close_key(self):
        for kind in ("black", "grass", "minimap"):
            arr = _world_frame(kind)
            self.assertFalse(clock.has_daily_popup_close_x(arr), kind)
            self.assertIsNone(clock.close_x_coord_key(arr), kind)
            self.assertFalse(clock.has_close_x(arr), kind)

    def test_panel_close_keeps_priority(self):
        arr = _paint_red_x(_world_frame("grass"), 0.9187, 0.0509)
        arr = _paint_red_x(arr, 0.78125, 0.122222)
        self.assertTrue(clock.has_red_close_x(arr))
        self.assertTrue(clock.has_daily_popup_close_x(arr))
        self.assertEqual(clock.close_x_coord_key(arr), "panel_close")

    def test_bag_close_key_is_panel_close(self):
        self.assertEqual(clock.close_x_coord_key(_bag_panel_frame()), "panel_close")

    def test_daily_popup_requires_red_x(self):
        # 同一位置不是红叉就不许点（比如世界画面里的草地/小地图）。
        arr = _world_frame("grass")
        self.assertFalse(clock.has_daily_popup_close_x(arr))
        self.assertIsNone(clock.close_x_coord_key(arr))

    def test_input_guards(self):
        import numpy as np
        self.assertFalse(clock.has_daily_popup_close_x(None))
        self.assertFalse(clock.has_daily_popup_close_x(np.zeros((4, 4, 3), dtype=np.uint8)))
        self.assertIsNone(clock.close_x_coord_key(None))


class AnnouncementPopupCloseXTests(unittest.TestCase):
    """04:00《开服公告》红叉在 (1970,142)，盖在签到弹窗《探险启程》之上。"""

    @staticmethod
    def _announcement_xf():
        return 1970.0 / 2400.0

    @staticmethod
    def _announcement_yf():
        return 142.0 / 1080.0

    def test_constants_match_verified_pixels(self):
        self.assertEqual(int(round(clock.ANNOUNCEMENT_POPUP_CLOSE_XF * 2400)), 1970)
        self.assertEqual(int(round(clock.ANNOUNCEMENT_POPUP_CLOSE_YF * 1080)), 142)

    def test_announcement_popup_x_detected_and_keyed(self):
        arr = _paint_red_x(
            _world_frame("grass"), self._announcement_xf(), self._announcement_yf(),
        )
        self.assertTrue(clock.has_announcement_popup_close_x(arr))
        # 它离 panel_close 和签到红叉都远，其它关闭叉检测必须还是 False。
        self.assertFalse(clock.has_red_close_x(arr))
        self.assertFalse(clock.has_daily_popup_close_x(arr))
        self.assertFalse(clock.has_bag_close_x(arr))
        self.assertEqual(clock.close_x_coord_key(arr), "popup_announcement_close")
        self.assertTrue(clock.has_close_x(arr))

    def test_clean_world_has_no_announcement_popup(self):
        for kind in ("black", "grass", "minimap"):
            arr = _world_frame(kind)
            self.assertFalse(clock.has_announcement_popup_close_x(arr), kind)
            self.assertFalse(clock.has_close_x(arr), kind)
            self.assertIsNone(clock.close_x_coord_key(arr), kind)

    def test_small_red_dot_is_not_announcement_popup(self):
        """干净三星家园右上角活跃红点实测鲜红占比 0.0689，远低于 0.14 门槛。"""
        import numpy as np
        arr = _world_frame("grass")
        h, w = arr.shape[:2]
        cx = int(w * clock.ANNOUNCEMENT_POPUP_CLOSE_XF)
        cy = int(h * clock.ANNOUNCEMENT_POPUP_CLOSE_YF)
        # 15x15 鲜红点：225 / 57x57 = 0.0693，和实机 0.0689 同量级。
        arr[cy - 7:cy + 8, cx - 7:cx + 8] = (220, 30, 30)
        patch = clock._close_x_patch(
            arr, clock.ANNOUNCEMENT_POPUP_CLOSE_XF, clock.ANNOUNCEMENT_POPUP_CLOSE_YF, 28,
        )
        ratio = 225.0 / float(patch.shape[0] * patch.shape[1])
        self.assertAlmostEqual(ratio, 0.0693, places=3)
        self.assertLess(ratio, clock.DAILY_POPUP_X_THRESH)
        self.assertFalse(clock.has_announcement_popup_close_x(arr))
        self.assertFalse(clock.has_close_x(arr))
        self.assertIsNone(clock.close_x_coord_key(arr))

    def test_autumn_birch_crown_is_not_announcement_popup(self):
        """秋桦橙红树冠压在开服公告红叉窗上也要被严格鲜红阈值拒绝。"""
        for color in ((175, 98, 52), (182, 102, 58)):
            arr = _world_frame("grass")
            _paint_blob(
                arr, clock.ANNOUNCEMENT_POPUP_CLOSE_XF,
                clock.ANNOUNCEMENT_POPUP_CLOSE_YF, color, half=40,
            )
            self.assertFalse(clock.has_announcement_popup_close_x(arr), color)
            self.assertFalse(clock.has_close_x(arr), color)
            self.assertIsNone(clock.close_x_coord_key(arr), color)
            fresh = _paint_red_x(
                arr, self._announcement_xf(), self._announcement_yf(),
                color=(200, 45, 45),
            )
            self.assertTrue(clock.has_announcement_popup_close_x(fresh), color)

    def test_announcement_priority_over_daily_popup(self):
        arr = _paint_red_x(
            _world_frame("grass"), self._announcement_xf(), self._announcement_yf(),
        )
        arr = _paint_red_x(arr, 0.78125, 0.122222)
        self.assertTrue(clock.has_announcement_popup_close_x(arr))
        self.assertTrue(clock.has_daily_popup_close_x(arr))
        self.assertEqual(clock.close_x_coord_key(arr), "popup_announcement_close")
        self.assertTrue(clock.has_close_x(arr))

    def test_panel_close_keeps_priority_over_announcement(self):
        arr = _paint_red_x(
            _world_frame("grass"), self._announcement_xf(), self._announcement_yf(),
        )
        arr = _paint_red_x(arr, 0.78125, 0.122222)
        arr = _paint_red_x(arr, 0.9187, 0.0509)
        self.assertTrue(clock.has_red_close_x(arr))
        self.assertTrue(clock.has_announcement_popup_close_x(arr))
        self.assertTrue(clock.has_daily_popup_close_x(arr))
        self.assertEqual(clock.close_x_coord_key(arr), "panel_close")

    def test_announcement_input_guards(self):
        import numpy as np
        self.assertFalse(clock.has_announcement_popup_close_x(None))
        self.assertFalse(clock.has_announcement_popup_close_x(
            np.zeros((4, 4, 3), dtype=np.uint8)))
        self.assertFalse(clock.has_announcement_popup_close_x(
            np.zeros((1080, 2400), dtype=np.uint8)))
        self.assertIsNone(clock.close_x_coord_key(None))


class _RockMove(object):
    """地形 mock：walk_to 直接把玩家挪到目标，记录落点。"""

    def __init__(self, snap):
        self.snap = snap
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        x, z = float(target[0]), float(target[2])
        self.calls.append((x, z))
        self.snap["position"] = [x, 0.0, z]
        return {"ok": True, "arrived": True, "dist": 0.4}


def _rock(uid, prefab, x, z, dist=None, actions=(10,)):
    return {
        "id": uid, "prefab": prefab, "actions": list(actions),
        "x": float(x), "z": float(z),
        "dist": float(dist if dist is not None else abs(x) + abs(z)),
    }


_MINE_COORDS = {
    "btn_chop": {"x": 1900, "y": 660, "verified": True},
    "btn_interact": {"x": 1980, "y": 845, "verified": True},
}


class _MineSnap(object):
    """沙盒矿点：一只蜘蛛巢挡在 (0,12)，三块矿。"""

    def __init__(self, **over):
        self.snap = {
            "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0],
            "inventory": {"pickaxe": 1}, "equipped": {"prefab": "pickaxe"},
            "nearby": [
                # 最近的 rock2 在蜘蛛巢 10 格禁区里，绝不能选。
                _rock(1, "rock2", 0, 11, dist=1.0),
                _rock(2, "rock1", 0, -15, dist=8.0),
                _rock(3, "rock2", 0, -20, dist=12.0),
            ],
            "hostiles": [],
            "hostile_nests": [
                {"prefab": "spiderden", "cls": "UnitCampItem",
                 "dist": 11.0, "x": 0.0, "z": 12.0},
            ],
        }
        self.snap.update(over)


class MineRockSkillTests(unittest.TestCase):
    """鹤嘴锄挖矿：金矿优先、避开 10 格禁区、碎矿后捡 goldnugget/rocks/flint。"""

    def _after_mine(self, inventory=None):
        snap = {
            "scene_kind": "sandbox", "position": [0.0, 0.0, -18.0],
            "inventory": {"pickaxe": 1},
            "nearby": [
                {"id": 9, "prefab": "goldnugget", "dist": 1.0, "x": 0.0, "z": -18.0},
                {"id": 10, "prefab": "rocks", "dist": 1.5, "x": 0.5, "z": -19.0},
                {"id": 11, "prefab": "flint", "dist": 2.0, "x": 0.0, "z": -21.0},
                # 禁区里的一颗金块：走过去就踩蜘蛛网，不许捡。
                {"id": 12, "prefab": "goldnugget", "dist": 3.0, "x": 0.0, "z": 11.0},
            ],
        }
        if inventory is not None:
            snap["inventory"] = inventory
        return snap

    def test_no_pickaxe_reports_no_tool(self):
        taps = []
        skill = SP.MineRockSkill(
            tap_fn=lambda x, y: taps.append((x, y)), coords=_MINE_COORDS,
        )
        got = skill.execute({
            "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0],
            "inventory": {}, "equipped": None,
            "nearby": [_rock(1, "rock2", 3, 0)],
        })
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "NO_TOOL")
        self.assertEqual(taps, [])

    def test_safe_rocks_prefer_gold_and_skip_danger(self):
        snap = _MineSnap().snap
        rows = SP.safe_mineable_rocks(snap)
        # 禁区里的 1 号被刨掉；金矿 3 比普通矿 2 优先。
        self.assertEqual([u["id"] for u in rows], [3, 2])
        plain = SP.safe_mineable_rocks(snap, prefer_gold=False)
        self.assertEqual([u["id"] for u in plain], [2, 3])

    def test_mines_gold_rock_and_picks_drops(self):
        holder = _MineSnap()
        taps = []
        move = _RockMove(holder.snap)
        seq = [
            self._after_mine(),
            self._after_mine({"pickaxe": 1, "goldnugget": 2, "rocks": 3, "flint": 1}),
        ]

        def read_full():
            return seq.pop(0) if seq else self._after_mine(
                {"pickaxe": 1, "goldnugget": 2, "rocks": 3, "flint": 1})

        skill = SP.MineRockSkill(
            move_skill=move, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=read_full, coords=_MINE_COORDS,
            max_swings=3, swing_interval=0.0,
        )
        got = skill.execute(holder.snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta, {"goldnugget": 2, "rocks": 3, "flint": 1})
        # 先走到安全的 rock2(0,-20)，绝不进蜘蛛巢旁的 rock2(0,11)。
        self.assertEqual(move.calls[0], (0.0, -20.0))
        self.assertNotIn((0.0, 11.0), move.calls)
        # 前三下是 btn_chop 挥镐，之后全是 btn_interact 捡掉落物。
        self.assertEqual(taps[:3], [(1900, 660)] * 3)
        self.assertTrue(all(t == (1980, 845) for t in taps[3:]), taps)

    def test_equips_pickaxe_from_bag_before_mining(self):
        holder = _MineSnap(equipped=None, inventory={"pickaxe": 1})
        taps = []
        move = _RockMove(holder.snap)
        seq = [
            self._after_mine(),
            self._after_mine({"pickaxe": 1, "rocks": 1}),
        ]

        class _Equip(object):
            def __init__(self):
                self.calls = []

            def execute(self, prefab, snap=None, **kwargs):
                self.calls.append(prefab)
                return SB.SkillResult(
                    ok=True, code="OK", delta={"equipped": prefab},
                    cost_s=0.0, reason="", retryable=False, next_panel=None,
                )

        equip = _Equip()
        skill = SP.MineRockSkill(
            move_skill=move, equip_skill=equip,
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: seq.pop(0) if seq else {},
            coords=_MINE_COORDS, max_swings=3, swing_interval=0.0,
        )
        got = skill.execute(holder.snap)
        self.assertEqual(equip.calls, ["pickaxe"])
        self.assertTrue(got.ok, got)
        self.assertGreaterEqual(len(taps), 3)

    def test_no_target_when_all_rocks_in_danger(self):
        snap = _MineSnap(nearby=[_rock(1, "rock2", 0, 11, dist=1.0)])
        move = _RockMove(snap.snap)
        skill = SP.MineRockSkill(
            move_skill=move, tap_fn=lambda x, y: None, coords=_MINE_COORDS,
        )
        got = skill.execute(snap.snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertEqual(move.calls, [])

    def test_abort_fn_interrupts_every_three_swings(self):
        holder = _MineSnap()
        calls, taps = [], []

        def abort():
            calls.append(1)
            return {"rule_id": "R0"} if len(calls) >= 2 else None

        skill = SP.MineRockSkill(
            move_skill=_RockMove(holder.snap),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: self._after_mine(),
            coords=_MINE_COORDS, max_swings=14, swing_interval=0.0,
        )
        got = skill.execute(holder.snap, abort_fn=abort)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "ABORTED")
        # 第 0 镐前查一次放行，第 3 镐前第二次命中：只挥了 3 镐就交还主循环。
        self.assertEqual(len(calls), 2)
        self.assertEqual(taps, [(1900, 660)] * 3)


_BUILD_COORDS = {
    "btn_place_confirm": {"x": 1280, "y": 900, "verified": True},
    "btn_place_cancel": {"x": 1137, "y": 901, "verified": True},
    "craft_tab_science": {"x": 2230, "y": 705, "verified": True},
    "craft_cat_science": {"x": 2070, "y": 396, "verified": True},
    "craft_slot_researchlab": {"x": 1660, "y": 108, "verified": True},
}

# 家园建筑放置态的浮动 ✓/X 在建筑脚下，比沙盒营火那一对高出 114px。
_HOME_PLACE_COORDS = dict(_BUILD_COORDS)
_HOME_PLACE_COORDS.update({
    "btn_home_place_confirm": {"x": 1244, "y": 786, "verified": True},
    "btn_home_place_cancel": {"x": 1101, "y": 793, "verified": True},
})


def _home_site(**over):
    snap = {
        "scene_kind": "home", "position": [0.0, 0.0, 0.0],
        "nearby": [], "inventory": {},
        "warehouse": {"goldnugget": 2, "log": 8, "rocks": 5},
    }
    snap.update(over)
    return snap


class _BuildCraft(object):
    def __init__(self, result=None):
        self.calls = []
        self.result = result or {
            "ok": True, "next_panel": "placing", "needs_place": True,
        }

    def execute(self, prefab, cn, **kwargs):
        self.calls.append((prefab, cn, dict(kwargs)))
        return dict(self.result)


class _BuildMove(object):
    def __init__(self):
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        self.calls.append((float(target[0]), float(target[2])))
        return {"ok": True, "arrived": True, "dist": 0.2}


class PlaceBuildingSkillTests(unittest.TestCase):
    """家园造科学机器：幂等、材料判仓库、放置核验、失败自动取消。"""

    def test_already_built_is_idempotent(self):
        taps = []
        craft = _BuildCraft()
        snap = _home_site(nearby=[{"prefab": "researchlab", "x": 3.0, "z": 3.0}])
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: snap, coords=_BUILD_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"already_built": 1})
        self.assertEqual(taps, [])
        self.assertEqual(craft.calls, [])

    def test_missing_material_reports_no_tool(self):
        taps = []
        craft = _BuildCraft()
        snap = _home_site(
            inventory={}, warehouse={"goldnugget": 0, "log": 20, "rocks": 20},
        )
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: snap, coords=_BUILD_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "NO_TOOL")
        self.assertIn("goldnugget", got.reason)
        self.assertEqual(craft.calls, [])
        self.assertEqual(taps, [])

    def test_wrong_scene_is_refused(self):
        craft = _BuildCraft()
        snap = _home_site(scene_kind="sandbox", inventory={"goldnugget": 9, "log": 9, "rocks": 9})
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: None,
            read_full_fn=lambda: snap, coords=_BUILD_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "WRONG_SCENE")
        self.assertEqual(craft.calls, [])

    def test_unverified_place_keys_refuse_to_tap(self):
        taps = []
        craft = _BuildCraft()
        snap = _home_site()
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: snap,
            coords={"btn_place_confirm": {"x": 1, "y": 2, "verified": False}},
            place_settle_s=0,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNVERIFIED_COORDS")
        self.assertEqual(taps, [])
        self.assertEqual(craft.calls, [])

    def test_home_scene_prefers_home_place_keys(self):
        """家园放置态优先点建筑脚下的浮动 ✓，不是沙盒营火那对 (1280,900)。"""
        snap = _home_site(
            inventory={"rocks": 4, "goldnugget": 1, "log": 4},
            warehouse={"goldnugget": 2, "log": 8, "rocks": 5},
        )
        after = {
            "scene_kind": "home", "position": [1.0, 0.0, 1.0],
            "nearby": [{"id": 546, "cls": "UnitHome", "prefab": "researchlab",
                        "actions": [54], "x": 1.0, "z": 1.0}],
            "inventory": {"rocks": 0, "goldnugget": 0, "log": 0},
        }
        taps = []
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(), move_skill=_BuildMove(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(after),
            coords=_HOME_PLACE_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"researchlab": 1})
        self.assertEqual(taps, [(1244, 786)])

    def test_home_scene_cancel_uses_home_cancel_key(self):
        """家园放置失败点浮动红叉 (1101,793)，且预览幽灵不算已建成。"""
        snap = _home_site(
            inventory={"rocks": 4, "goldnugget": 1, "log": 4},
            warehouse={"goldnugget": 2, "log": 8, "rocks": 5},
        )
        ghost = {
            "scene_kind": "home", "position": [1.0, 0.0, 1.0],
            "nearby": [{"id": 110000002, "cls": "UnitVirtualHome",
                        "prefab": "researchlab", "actions": [],
                        "x": 1.0, "z": 1.0}],
            "inventory": {"rocks": 4, "goldnugget": 1, "log": 4},
        }
        taps = []
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(), move_skill=_BuildMove(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(ghost),
            coords=_HOME_PLACE_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "BLOCKED")
        self.assertEqual(taps, [(1244, 786), (1244, 786), (1101, 793)])

    def test_home_place_keys_absent_falls_back_to_legacy(self):
        """旧 mock 只配 btn_place_*：家园仍能回退，不因缺新键拒绝。"""
        snap = _home_site(
            inventory={"rocks": 4, "goldnugget": 1, "log": 4},
            warehouse={"goldnugget": 2, "log": 8, "rocks": 5},
        )
        after = {
            "scene_kind": "home", "position": [1.0, 0.0, 1.0],
            "nearby": [{"prefab": "researchlab", "x": 1.0, "z": 1.0}],
            "inventory": {"rocks": 0, "goldnugget": 0, "log": 0},
        }
        taps = []
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(), move_skill=_BuildMove(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(after),
            coords=dict(_BUILD_COORDS), place_settle_s=0,
        ).execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(taps, [(1280, 900)])

    def test_home_place_keys_unverified_do_not_fall_back(self):
        """家园键显式存在但未验证：拒绝 UNVERIFIED_COORDS，绝不回退盲点旧键。"""
        taps = []
        craft = _BuildCraft()
        coords = dict(_BUILD_COORDS)
        coords.update({
            "btn_home_place_confirm": {"x": 1244, "y": 786, "verified": False},
            "btn_home_place_cancel": {"x": 1101, "y": 793, "verified": False},
        })
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: _home_site(), coords=coords, place_settle_s=0,
        ).execute(_home_site())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNVERIFIED_COORDS")
        self.assertIn("btn_home_place_confirm", got.reason)
        self.assertIn("btn_home_place_cancel", got.reason)
        self.assertEqual(taps, [])
        self.assertEqual(craft.calls, [])

    def test_builds_from_bag_plus_warehouse_and_confirms(self):
        # 背包只有一半，仓库补另一半：家园实机会自动扣仓库材料。
        snap = _home_site(
            inventory={"log": 2, "rocks": 2},
            warehouse={"goldnugget": 1, "log": 2, "rocks": 2},
        )
        no_lab = {"scene_kind": "home", "position": [1.0, 0.0, 1.0], "nearby": []}
        with_lab = {
            "scene_kind": "home", "position": [4.5, 0.0, 4.5],
            "nearby": [{"prefab": "researchlab", "x": 4.0, "z": 4.0}],
        }
        seq = [no_lab, with_lab]
        taps = []
        craft = _BuildCraft()
        move = _BuildMove()
        skill = SP.PlaceBuildingSkill(
            craft_skill=craft, move_skill=move,
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: seq.pop(0) if seq else with_lab,
            coords=_BUILD_COORDS, place_settle_s=0,
        )
        got = skill.execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"researchlab": 1})
        self.assertEqual(len(craft.calls), 1)
        prefab, cn, kwargs = craft.calls[0]
        self.assertEqual((prefab, cn), ("researchlab", "科学机器"))
        self.assertEqual(kwargs.get("strategy"), "category")
        self.assertEqual(kwargs.get("tab_key"), "craft_tab_science")
        self.assertEqual(kwargs.get("cat_key"), "craft_cat_science")
        self.assertEqual(kwargs.get("slot_key"), "craft_slot_researchlab")
        self.assertIs(kwargs.get("is_building"), True)
        # 首次落点没生成：确认 → 挪 3.5 格 → 再确认 → 核验成功。
        self.assertEqual(taps, [(1280, 900), (1280, 900)])
        self.assertEqual(move.calls, [(4.5, 4.5)])

    def test_place_failure_cancels_placing(self):
        snap = _home_site()
        no_lab = {"scene_kind": "home", "position": [1.0, 0.0, 1.0], "nearby": []}
        taps = []
        craft = _BuildCraft()
        skill = SP.PlaceBuildingSkill(
            craft_skill=craft, move_skill=_BuildMove(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: no_lab,
            coords=_BUILD_COORDS, place_settle_s=0,
        )
        got = skill.execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "BLOCKED")
        # 两次确认都建不出来，必须点取消退出 placing 态。
        self.assertEqual(taps, [(1280, 900), (1280, 900), (1137, 901)])
        self.assertIsNone(got.next_panel)

    def test_craft_failure_does_not_tap_place_keys(self):
        snap = _home_site()
        taps = []
        craft = _BuildCraft({"ok": False, "reason": "材料不足或未找到确认按钮"})
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: snap, coords=_BUILD_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(taps, [])
        self.assertIn("材料不足", got.reason)

    def test_ghost_preview_without_material_deduction_retries_then_cancels(self):
        """实机 Cycle 12 假阳性：nearby 有预览幽灵、材料没扣，绝不报成功。"""
        snap = _home_site(
            inventory={"rocks": 4, "goldnugget": 1, "log": 4},
            warehouse={"goldnugget": 2, "log": 8, "rocks": 5},
        )
        ghost = {
            "scene_kind": "home", "position": [1.0, 0.0, 1.0],
            "nearby": [{"prefab": "researchlab", "x": 1.0, "z": 1.0}],
            "inventory": {"rocks": 4, "goldnugget": 1, "log": 4},
        }
        taps = []
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(), move_skill=_BuildMove(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(ghost),
            coords=_BUILD_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "BLOCKED")
        # 首次确认 → 挪位重试一次 → 仍没扣料，点取消退出放置态。
        self.assertEqual(taps, [(1280, 900), (1280, 900), (1137, 901)])

    def test_ghost_preview_with_bag_deduction_is_success(self):
        """真落地：金块从背包扣掉 1，nearby 也出现科学机器。"""
        snap = _home_site(
            inventory={"rocks": 8, "goldnugget": 2, "log": 8},
            warehouse={"goldnugget": 2, "log": 8, "rocks": 5},
        )
        after = {
            "scene_kind": "home", "position": [1.0, 0.0, 1.0],
            "nearby": [{"prefab": "researchlab", "x": 1.0, "z": 1.0}],
            "inventory": {"rocks": 8, "goldnugget": 1, "log": 8},
        }
        taps = []
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(), move_skill=_BuildMove(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(after),
            coords=_BUILD_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"researchlab": 1})
        self.assertEqual(taps, [(1280, 900)])

    def test_ghost_preview_with_warehouse_deduction_is_success(self):
        """家园自动扣仓库：背包不动，仓库金块 1 → 0 也算真落地。"""
        snap = _home_site(
            inventory={"rocks": 4, "goldnugget": 0, "log": 4},
            warehouse={"goldnugget": 1, "log": 8, "rocks": 8},
        )
        after = {
            "scene_kind": "home", "position": [1.0, 0.0, 1.0],
            "nearby": [{"prefab": "researchlab", "x": 1.0, "z": 1.0}],
            "inventory": {"rocks": 4, "goldnugget": 0, "log": 4},
            "warehouse": {"goldnugget": 0, "log": 8, "rocks": 8},
        }
        taps = []
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(), move_skill=_BuildMove(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(after),
            coords=_BUILD_COORDS, place_settle_s=0,
        ).execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"researchlab": 1})
        self.assertEqual(taps, [(1280, 900)])

    def test_craft_named_researchlab_counts_warehouse(self):
        class _Craft(object):
            def __init__(self):
                self.calls = []

            def execute(self, *a, **k):
                self.calls.append((a, k))
                return {"ok": True, "next_panel": "craft"}

        craft = _Craft()
        craft_coords = {
            "craft_tab_science": {"x": 2230, "y": 705, "verified": True},
            "craft_cat_science": {"x": 2070, "y": 396, "verified": True},
            "craft_slot_researchlab": {"x": 1660, "y": 108, "verified": True},
        }
        skill = SP.CraftNamedSkill(
            "craft_researchlab", "researchlab", craft_skill=craft, coords=craft_coords,
        )
        snap = _home_site(
            inventory={}, warehouse={"goldnugget": 1, "log": 4, "rocks": 4},
        )
        got = skill.execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(len(craft.calls), 1)

        # 仓库懒加载成 None：存量未知，不许提前拦死，交给真机面板判料。
        lazy = _home_site(inventory={}, warehouse=None)
        got2 = skill.execute(lazy)
        self.assertTrue(got2.ok, got2)
        self.assertEqual(len(craft.calls), 2)


_CAMPFIRE_COORDS = dict(_BUILD_COORDS)
_CAMPFIRE_COORDS.update({
    "craft_tab_fire_sandbox": {"x": 2230, "y": 185, "verified": True},
    "craft_cat_light": {"x": 2074, "y": 392, "verified": True},
    "craft_slot_campfire": {"x": 1660, "y": 108, "verified": True},
})

_CHEST_COORDS = dict(_HOME_PLACE_COORDS)
_CHEST_COORDS.update({
    "craft_tab_fire": {"x": 2230, "y": 353, "verified": True},
    "craft_cat_town": {"x": 2072, "y": 865, "verified": True},
    "craft_slot_treasurechest": {"x": 1660, "y": 108, "verified": True},
})


def _sandbox_site(**over):
    snap = {
        "scene_kind": "sandbox", "position": [0.0, 0.0, 0.0], "nearby": [],
        "inventory": {"cutgrass": 5, "log": 5},
    }
    snap.update(over)
    return snap


def _chest(i):
    return {"prefab": "treasurechest", "x": float(i), "z": 0.0}


class PlaceBuildingCampfireChestTests(unittest.TestCase):
    """营火（沙盒，6 格幂等）与木箱（家园，可建多个、数量 +1 验收）。"""

    def test_campfire_in_sandbox_builds_and_confirms(self):
        snap = _sandbox_site()
        after = _sandbox_site(
            nearby=[{"prefab": "campfire", "x": 1.0, "z": 0.0}],
            inventory={"cutgrass": 2, "log": 3},
        )
        taps = []
        craft = _BuildCraft()
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(after),
            coords=_CAMPFIRE_COORDS, prefab="campfire",
            allow_sandbox=True, place_settle_s=0,
        ).execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"campfire": 1})
        self.assertEqual(taps, [(1280, 900)])
        prefab, cn, kwargs = craft.calls[0]
        self.assertEqual((prefab, cn), ("campfire", "营火"))
        self.assertEqual(kwargs.get("tab_key"), "craft_tab_fire_sandbox")
        self.assertEqual(kwargs.get("cat_key"), "craft_cat_light")
        self.assertEqual(kwargs.get("slot_key"), "craft_slot_campfire")
        self.assertIs(kwargs.get("is_building"), True)

    def test_campfire_existing_within_six_is_idempotent(self):
        taps = []
        craft = _BuildCraft()
        snap = _sandbox_site(
            nearby=[{"prefab": "campfire", "x": 3.0, "z": 3.0}],
        )
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(snap),
            coords=_CAMPFIRE_COORDS, prefab="campfire",
            allow_sandbox=True, place_settle_s=0,
        ).execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta, {"already_built": 1})
        self.assertEqual(taps, [])
        self.assertEqual(craft.calls, [])
        # 已建幂等线 6.0 格；放置验收线 6.5 格。
        skill = SP.PlaceBuildingSkill(coords=_CAMPFIRE_COORDS)
        near = {"position": [0.0, 0.0, 0.0],
                "nearby": [{"prefab": "firepit", "x": 6.0, "z": 0.0}]}
        self.assertTrue(skill._has_building(near, "campfire"))
        far = {"position": [0.0, 0.0, 0.0],
               "nearby": [{"prefab": "campfire", "x": 6.6, "z": 0.0}]}
        self.assertFalse(skill._has_building(far, "campfire"))

    def test_campfire_ghost_far_away_is_not_confirmed(self):
        snap = _sandbox_site()
        # 预览幽灵离玩家 10 格，材料也一分没扣：既不在 6.5 格内，也不算真落地。
        ghost = _sandbox_site(
            nearby=[{"prefab": "campfire", "x": 10.0, "z": 0.0}],
            inventory={"cutgrass": 5, "log": 5},
        )
        taps = []
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(ghost),
            coords=_CAMPFIRE_COORDS, prefab="campfire",
            allow_sandbox=True, place_settle_s=0,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "BLOCKED")
        self.assertEqual(taps, [(1280, 900), (1137, 901)])

    def test_treasurechest_can_build_multiple_and_counts_one(self):
        snap = _home_site(
            nearby=[_chest(1)], inventory={"boards": 10}, warehouse={},
        )
        after1 = _home_site(
            nearby=[_chest(1), _chest(2)], inventory={"boards": 7}, warehouse={},
        )
        after2 = _home_site(
            nearby=[_chest(1), _chest(2), _chest(3)],
            inventory={"boards": 4}, warehouse={},
        )
        seq = [after1, after2]
        taps = []
        craft = _BuildCraft()
        skill = SP.PlaceBuildingSkill(
            craft_skill=craft, move_skill=_BuildMove(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: seq.pop(0),
            coords=_CHEST_COORDS, prefab="treasurechest", place_settle_s=0,
        )
        first = skill.execute(snap)
        self.assertTrue(first.ok, first)
        self.assertEqual(first.delta, {"treasurechest": 1})
        # 不做单台幂等拦截：已有 2 台时仍能造第 3 台。
        second = skill.execute(after1)
        self.assertTrue(second.ok, second)
        self.assertEqual(second.delta, {"treasurechest": 1})
        self.assertEqual(len(craft.calls), 2)
        self.assertEqual(taps, [(1244, 786), (1244, 786)])
        prefab, cn, kwargs = craft.calls[-1]
        self.assertEqual((prefab, cn), ("treasurechest", "木箱"))
        self.assertEqual(kwargs.get("tab_key"), "craft_tab_fire")
        self.assertEqual(kwargs.get("cat_key"), "craft_cat_town")
        self.assertEqual(kwargs.get("slot_key"), "craft_slot_treasurechest")

    def test_treasurechest_requires_count_plus_one(self):
        snap = _home_site(
            nearby=[_chest(1)], inventory={"boards": 10}, warehouse={},
        )
        # 材料扣了但视野里还是那 1 台：数量没 +1，不算落地。
        after = _home_site(
            nearby=[_chest(1)], inventory={"boards": 7}, warehouse={},
        )
        taps = []
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(),
            tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: dict(after),
            coords=_CHEST_COORDS, prefab="treasurechest", place_settle_s=0,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "BLOCKED")
        self.assertEqual(taps, [(1244, 786), (1101, 793)])

    def test_treasurechest_only_in_home(self):
        taps = []
        craft = _BuildCraft()
        got = SP.PlaceBuildingSkill(
            craft_skill=craft, tap_fn=lambda x, y: taps.append((x, y)),
            read_full_fn=lambda: _sandbox_site(),
            coords=_CHEST_COORDS, prefab="treasurechest",
            allow_sandbox=True, place_settle_s=0,
        ).execute(_sandbox_site(
            inventory={"boards": 10},
        ))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "WRONG_SCENE")
        self.assertEqual(craft.calls, [])
        self.assertEqual(taps, [])


class DailyPopupClearTests(unittest.TestCase):
    """R2 关遮挡面板要认得签到弹窗，并优先点已标定的 popup_daily_close。"""

    def test_clear_panel_prefers_daily_popup_xy(self):
        taps = []
        coords = {
            "popup_daily_close": {"x": 1875, "y": 132, "verified": True},
            "panel_close": {"x": 2205, "y": 55, "verified": True},
        }
        skill = SP.ClearPanelSkill(
            tap_fn=lambda *a: taps.append(a), coords=coords,
            daily_popup_fn=lambda: True,
        )
        got = skill.execute(snap={"panel": "overlay"}, panel="overlay")
        self.assertTrue(got.ok, got)
        self.assertEqual(taps, [(1875, 132)])
        self.assertIn("popup_daily_close", got.reason)

    def test_clear_panel_without_detection_uses_close_panel(self):
        taps = []
        coords = {"popup_daily_close": {"x": 1875, "y": 132, "verified": True}}
        skill = SP.ClearPanelSkill(
            tap_fn=lambda act: taps.append(act), coords=coords,
            daily_popup_fn=lambda: False,
        )
        got = skill.execute(panel="overlay")
        self.assertTrue(got.ok, got)
        self.assertEqual(taps, ["close_panel"])

    def test_clear_panel_needs_verified_popup_coords(self):
        taps = []
        skill = SP.ClearPanelSkill(
            tap_fn=lambda act: taps.append(act), coords={},
            daily_popup_fn=lambda: True,
        )
        self.assertTrue(skill.execute(panel="overlay").ok)
        self.assertEqual(taps, ["close_panel"])

    def test_r2_recognizes_daily_popup_without_panel(self):
        shield = reflex_shield.ReflexShield(daily_popup_fn=lambda: True)
        act = shield.evaluate(_healthy(panel=None))
        self.assertIsNotNone(act)
        self.assertEqual(act.rule_id, "R2")
        self.assertEqual(act.action, "clear_panel")
        self.assertEqual(act.params.get("panel"), "overlay")
        self.assertEqual(act.params.get("coord"), "popup_daily_close")
        # 默认没有检测钩子：旧装配/旧单测行为完全不变。
        self.assertIsNone(reflex_shield.ReflexShield().evaluate(_healthy(panel=None)))

    def test_r2_keeps_old_panel_params(self):
        act = reflex_shield.ReflexShield().evaluate(_healthy(panel="craft"))
        self.assertEqual(act.rule_id, "R2")
        self.assertEqual(act.params, {"panel": "craft"})
        # waiting / loading 不算遮挡，签到钩子也不许把加载页当弹窗。
        shield = reflex_shield.ReflexShield(daily_popup_fn=lambda: True)
        self.assertIsNone(shield.evaluate(_healthy(panel="loading")))
        self.assertIsNone(shield.evaluate(_healthy(panel="waiting")))

    def test_clear_panel_prefers_announcement_over_daily(self):
        taps = []
        coords = {
            "popup_announcement_close": {"x": 1970, "y": 142, "verified": True},
            "popup_daily_close": {"x": 1875, "y": 132, "verified": True},
            "panel_close": {"x": 2205, "y": 55, "verified": True},
        }
        skill = SP.ClearPanelSkill(
            tap_fn=lambda *a: taps.append(a), coords=coords,
            daily_popup_fn=lambda: True,
            announcement_popup_fn=lambda: True,
        )
        got = skill.execute(snap={"panel": "overlay"}, panel="overlay")
        self.assertTrue(got.ok, got)
        self.assertEqual(taps, [(1970, 142)])
        self.assertEqual(got.reason, "关闭 overlay → popup_announcement_close")

    def test_clear_panel_announcement_falls_back_to_daily(self):
        taps = []
        coords = {
            "popup_announcement_close": {"x": 1970, "y": 142, "verified": True},
            "popup_daily_close": {"x": 1875, "y": 132, "verified": True},
        }
        skill = SP.ClearPanelSkill(
            tap_fn=lambda *a: taps.append(a), coords=coords,
            daily_popup_fn=lambda: True,
            announcement_popup_fn=lambda: False,
        )
        got = skill.execute(panel="overlay")
        self.assertTrue(got.ok, got)
        self.assertEqual(taps, [(1875, 132)])
        self.assertEqual(got.reason, "关闭 overlay → popup_daily_close")

    def test_clear_panel_announcement_from_grab_frame(self):
        taps = []
        coords = {
            "popup_announcement_close": {
                "xf": clock.ANNOUNCEMENT_POPUP_CLOSE_XF,
                "yf": clock.ANNOUNCEMENT_POPUP_CLOSE_YF,
                "verified": True,
            },
        }
        frame = _paint_red_x(
            _world_frame("grass"), 1970.0 / 2400.0, 142.0 / 1080.0,
        )
        skill = SP.ClearPanelSkill(
            tap_fn=lambda *a: taps.append(a), coords=coords,
            grab_fn=lambda: frame,
            daily_popup_fn=lambda: False,
        )
        got = skill.execute(panel="overlay")
        self.assertTrue(got.ok, got)
        self.assertEqual(taps, [(1970, 142)])
        self.assertIn("popup_announcement_close", got.reason)

    def test_clear_panel_announcement_needs_verified_coords(self):
        taps = []
        skill = SP.ClearPanelSkill(
            tap_fn=lambda act: taps.append(act), coords={},
            announcement_popup_fn=lambda: True,
            daily_popup_fn=lambda: False,
        )
        self.assertTrue(skill.execute(panel="overlay").ok)
        self.assertEqual(taps, ["close_panel"])

    def test_r2_recognizes_announcement_popup(self):
        for panel in ("overlay", None):
            shield = reflex_shield.ReflexShield(announcement_popup_fn=lambda: True)
            act = shield.evaluate(_healthy(panel=panel))
            self.assertIsNotNone(act, panel)
            self.assertEqual(act.rule_id, "R2")
            self.assertEqual(act.action, "clear_panel")
            self.assertEqual(
                act.params,
                {"panel": "overlay", "coord": "popup_announcement_close"},
            )
            self.assertIn("开服公告", act.reason)
        # 默认没有公告检测钩子：旧装配/旧单测行为不变。
        self.assertIsNone(reflex_shield.ReflexShield().evaluate(_healthy(panel=None)))
        # 公告钩子只在 overlay 生效，别把普通面板也改写成公告。
        old = reflex_shield.ReflexShield(announcement_popup_fn=lambda: True)
        act = old.evaluate(_healthy(panel="craft"))
        self.assertEqual(act.params, {"panel": "craft"})

    def test_r2_announcement_priority_over_daily(self):
        for panel in ("overlay", None):
            shield = reflex_shield.ReflexShield(
                daily_popup_fn=lambda: True,
                announcement_popup_fn=lambda: True,
            )
            act = shield.evaluate(_healthy(panel=panel))
            self.assertIsNotNone(act, panel)
            self.assertEqual(
                act.params,
                {"panel": "overlay", "coord": "popup_announcement_close"},
            )
            self.assertIn("开服公告", act.reason)


class _CountingSens(_Sens):
    """记录 observe / check_clock_only 次数，用来证明没有双读、没有多余截屏。"""

    def __init__(self, world):
        _Sens.__init__(self, world)
        self.observes = 0
        self.clocks = 0

    def observe(self, force=False, ttl=8.0, check_clock=True):
        self.observes += 1
        return self.world.observe(force=force)

    def check_clock_only(self):
        self.clocks += 1
        return self.world.check_clock_only()


class PerceptionSensoryLightReadTests(unittest.TestCase):
    """感官侧包装：有轻量读就直连，没有就退回全量读的视野子集。"""

    def test_sensory_delegates_light_reads(self):
        class _Perc(object):
            def __init__(self):
                self.calls = []

            def read_nearby(self):
                self.calls.append("nearby")
                return {"nearby": [], "choppable_trees": [], "scene_kind": "sandbox"}

            def read_inventory(self):
                self.calls.append("inventory")
                return {"inventory": {"log": 1}, "equipped": None}

        perc = _Perc()
        sens = sensory.Sensory(perc)
        self.assertEqual(sens.read_nearby()["scene_kind"], "sandbox")
        self.assertEqual(sens.read_inventory(), {"inventory": {"log": 1}, "equipped": None})
        self.assertEqual(perc.calls, ["nearby", "inventory"])

    def test_sensory_falls_back_for_old_perception(self):
        class _Old(object):
            def __init__(self):
                self.full_args = []

            def read_full(self, force=False, ttl=12.0):
                self.full_args.append((force, ttl))
                return {
                    "nearby": [{"prefab": "log"}],
                    "choppable_trees": [],
                    "diggable_stumps": [],
                    "hostiles": [],
                    "hostile_nests": [],
                    "hp": 120,
                    "position": [1.0, 0.0, 2.0],
                    "scene_kind": "sandbox",
                    "inventory": {"log": 3},
                    "equipped": {"prefab": "axe", "dur": 40},
                }

        old = _Old()
        sens = sensory.Sensory(old)
        view = sens.read_nearby()
        # 老感知没有轻量读：退回一次强刷全量，只交出视野子集。
        self.assertEqual(old.full_args, [(True, 0)])
        self.assertEqual([u["prefab"] for u in view["nearby"]], ["log"])
        self.assertEqual(view["hp"], 120)
        self.assertNotIn("inventory", view)
        self.assertNotIn("equipped", view)
        # 没有轻量背包读就不编一份，直接 None。
        self.assertIsNone(sens.read_inventory())

    def test_sensory_light_read_failure_falls_back_to_full(self):
        class _Broken(object):
            def read_nearby(self):
                raise RuntimeError("memory gone")

            def read_inventory(self):
                return None

            def read_full(self, force=False, ttl=12.0):
                return {"nearby": [], "choppable_trees": [], "scene_kind": "sandbox"}

        sens = sensory.Sensory(_Broken())
        self.assertEqual(sens.read_nearby()["scene_kind"], "sandbox")
        self.assertIsNone(sens.read_inventory())


_NIGHT_CAMPFIRE_COORDS = {
    "craft_slot_campfire": {"x": 1660, "y": 108, "verified": True},
    "btn_place_confirm": {"x": 1280, "y": 900, "verified": True},
}


class NightCampfireChopTests(unittest.TestCase):
    """黑夜安全林区：原地生营火续砍，6 格光照圈内砍树，营火灭立刻举火把。"""

    @staticmethod
    def _night_snap(**over):
        snap = _sandbox(
            time_phase="night",
            equipped={"prefab": "axe", "dur": 40},
            inventory={
                "cutgrass": 5, "twigs": 5, "log": 4, "torch": 1, "axe": 1,
            },
            nearby=[],
            choppable_trees=[_tree(1, 3.0, 0.0), _tree(2, 0.0, 4.0)],
        )
        snap.update(over)
        return snap

    @staticmethod
    def _skills(place_fn, wood_fn, night_fn=None):
        return {
            "night_hold": _FnSkill(name="night_hold", fn=night_fn),
            "place_building": _FnSkill(name="place_building", fn=place_fn),
            "woodcut": _FnSkill(name="woodcut", fn=wood_fn),
        }

    def test_safe_forest_builds_campfire_and_chops_inside_circle(self):
        snap = self._night_snap()
        world = _World(snap, phase="night")
        place = _FnSkill(name="place_building")

        def place_fn(snap=None, **kwargs):
            snap.setdefault("nearby", []).append(
                {"id": 90, "prefab": "campfire", "x": 1.0, "z": 0.0},
            )
            return _res(reason="营火已放置", delta={"campfire": 1})

        place.fn = place_fn
        anchors = []
        wood = _FnSkill(name="woodcut")

        def wood_fn(snap=None, **kwargs):
            anchors.append((kwargs.get("anchor_xyz"), kwargs.get("max_anchor_dist")))
            trees = snap.get("choppable_trees") or []
            if trees:
                snap["choppable_trees"] = trees[1:]
            return _res(reason="砍倒并捡木", delta={"log": 2})

        wood.fn = wood_fn
        night = _FnSkill(name="night_hold")
        cb, _hip = _cb(
            world,
            {"night_hold": night, "place_building": place, "woodcut": wood},
            move=_Move(world), coords=_NIGHT_CAMPFIRE_COORDS, max_night_polls=4,
        )
        cb._night_hold(snap)
        self.assertEqual(len(place.calls), 1)
        self.assertEqual(place.calls[0][1].get("prefab"), "campfire")
        self.assertIs(place.calls[0][1].get("allow_sandbox"), True)
        # 两棵树各砍一次；锚点始终是营火坐标，安全绳 6.0 格。
        self.assertEqual(len(wood.calls), 2)
        self.assertEqual(
            anchors,
            [([1.0, 0.0, 0.0], 6.0), ([1.0, 0.0, 0.0], 6.0)],
        )
        # 进夜举一次火把 + 圈内砍空后立刻再举回来，绝不空手摸黑。
        self.assertEqual(len(night.calls), 2)
        self.assertFalse(cb._night_campfire_no_build)

    def test_existing_campfire_chops_without_building(self):
        world = _World(
            dict(self._night_snap(
                nearby=[{"id": 90, "prefab": "campfire", "x": 2.0, "z": 0.0}],
                choppable_trees=[_tree(1, 4.0, 0.0)],
                inventory={"cutgrass": 0, "log": 0, "torch": 1, "axe": 1},
            )),
            phase="night",
        )
        snap = world.snap
        place = _FnSkill(name="place_building")
        anchors = []
        wood = _FnSkill(name="woodcut")

        def wood_fn(snap=None, **kwargs):
            anchors.append(kwargs.get("anchor_xyz"))
            snap["choppable_trees"] = []
            return _res(reason="砍倒并捡木", delta={"log": 2})

        wood.fn = wood_fn
        cb, _hip = _cb(
            world,
            {"night_hold": _FnSkill(name="night_hold"),
             "place_building": place, "woodcut": wood},
            move=_Move(world), coords=_NIGHT_CAMPFIRE_COORDS, max_night_polls=3,
        )
        cb._night_hold(snap)
        self.assertEqual(place.calls, [])
        self.assertEqual(anchors, [[2.0, 0.0, 0.0]])

    def test_lost_campfire_relights_torch_and_stops_building(self):
        world = _World(
            self._night_snap(
                nearby=[{"id": 90, "prefab": "campfire", "x": 2.0, "z": 0.0}],
                choppable_trees=[_tree(1, 4.0, 0.0)],
            ),
            phase="night",
        )
        snap = world.snap
        night = _FnSkill(name="night_hold")
        wood = _FnSkill(name="woodcut")

        def wood_fn(snap=None, **kwargs):
            # 砍完这一棵，营火也没了（熄灭/被拆）。
            snap["choppable_trees"] = []
            snap["nearby"] = [
                u for u in (snap.get("nearby") or [])
                if u.get("prefab") != "campfire"
            ]
            return _res(reason="砍倒并捡木", delta={"log": 2})

        wood.fn = wood_fn
        cb, _hip = _cb(
            world,
            {"night_hold": night, "place_building": _FnSkill("place_building"),
             "woodcut": wood},
            move=_Move(world), coords=_NIGHT_CAMPFIRE_COORDS, max_night_polls=3,
        )
        cb._night_hold(snap)
        # 营火消失：进夜 + 砍完各举一次火把，并标记本夜不再重复生火。
        self.assertEqual(len(night.calls), 2)
        self.assertTrue(cb._night_campfire_no_build)

    def test_relight_failure_escapes_immediately(self):
        world = _World(
            self._night_snap(
                nearby=[{"id": 90, "prefab": "campfire", "x": 2.0, "z": 0.0}],
                choppable_trees=[_tree(1, 4.0, 0.0)],
            ),
            phase="night",
        )
        snap = world.snap
        escape = _FnSkill(name="escape_home")
        night_state = {"n": 0}

        def night_fn(snap=None, **kwargs):
            night_state["n"] += 1
            # 进夜那一次能举起来；营火没了要复举时才发现没料。
            if night_state["n"] <= 1:
                return _res(reason="举火把")
            return _res(ok=False, code="NO_TORCH_MATERIAL", reason="没料续不上")

        wood = _FnSkill(name="woodcut")

        def wood_fn(snap=None, **kwargs):
            snap["choppable_trees"] = []
            snap["nearby"] = []
            return _res(reason="砍倒并捡木", delta={"log": 2})

        wood.fn = wood_fn
        cb, _hip = _cb(
            world,
            {"night_hold": _FnSkill(name="night_hold", fn=night_fn),
             "place_building": _FnSkill("place_building"),
             "woodcut": wood, "escape_home": escape},
            move=_Move(world), coords=_NIGHT_CAMPFIRE_COORDS, max_night_polls=2,
        )
        cb._night_hold(snap)
        self.assertEqual(night_state["n"], 2)
        self.assertGreaterEqual(len(escape.calls), 1)

    def test_gate_refuses_unhealthy_or_unverified_states(self):
        world = _World(self._night_snap(), phase="night")
        cb, _hip = _cb(
            world, {}, move=_Move(world),
            coords=_NIGHT_CAMPFIRE_COORDS, max_night_polls=2,
        )
        base = dict(world.snap)
        self.assertTrue(cb._can_night_campfire_chop(base))
        # 敌怪贴脸：绝不站在怪身边砍树。
        hostile = dict(base, hostiles=[_unit(51, "spider_build", 3.0, 0.0, 3.0)])
        self.assertFalse(cb._can_night_campfire_chop(hostile))
        # 血量低于 110（含读不到）不放行。
        self.assertFalse(cb._can_night_campfire_chop(dict(base, hp=100)))
        self.assertFalse(cb._can_night_campfire_chop(dict(base, hp=None)))
        # 理智/饥饿低于门槛不放行。
        self.assertFalse(cb._can_night_campfire_chop(dict(base, sanity=50)))
        self.assertFalse(cb._can_night_campfire_chop(dict(base, hunger=40)))
        # 没有备用火把不放行：营火一灭就只剩摸黑。
        self.assertFalse(cb._can_night_campfire_chop(dict(
            base, inventory={"cutgrass": 5, "log": 4, "axe": 1},
        )))
        # 圈内树不足、材料不够、背包满都不放行。
        self.assertFalse(cb._can_night_campfire_chop(dict(
            base, choppable_trees=[_tree(1, 3.0, 0.0)],
        )))
        self.assertFalse(cb._can_night_campfire_chop(dict(
            base, inventory={"cutgrass": 1, "log": 4, "torch": 1, "axe": 1},
        )))
        self.assertFalse(cb._can_night_campfire_chop(dict(base, bag_free_slots=0)))
        # 有营火时只需要圈内 1 棵树；没有营火时才要玩家 6.5 格内 2 棵。
        self.assertTrue(cb._can_night_campfire_chop(dict(
            base, nearby=[{"id": 90, "prefab": "campfire", "x": 2.0, "z": 0.0}],
            choppable_trees=[_tree(1, 4.0, 0.0)],
        )))

    def test_unverified_coords_never_try_campfire(self):
        snap = self._night_snap()
        world = _World(snap, phase="night")
        place = _FnSkill(name="place_building")
        wood = _FnSkill(name="woodcut")
        coords = {
            "craft_slot_campfire": {"x": 1660, "y": 108, "verified": False},
            "btn_place_confirm": {"x": 1280, "y": 900, "verified": True},
        }
        cb, _hip = _cb(
            world, {"night_hold": _FnSkill(name="night_hold"),
                    "place_building": place, "woodcut": wood},
            move=_Move(world), coords=coords, max_night_polls=2,
        )
        cb._night_hold(snap)
        self.assertEqual(place.calls, [])
        self.assertEqual(wood.calls, [])

    def test_hostile_night_hold_never_tries_campfire(self):
        snap = self._night_snap(
            hostiles=[_unit(51, "spider_build", 3.0, 0.0, 3.0)],
        )
        world = _World(snap, phase="night")
        place = _FnSkill(name="place_building")
        wood = _FnSkill(name="woodcut")
        escape = _FnSkill(name="escape_home")
        cb, _hip = _cb(
            world, {"night_hold": _FnSkill(name="night_hold"),
                    "place_building": place, "woodcut": wood,
                    "escape_home": escape},
            move=_Move(world), coords=_NIGHT_CAMPFIRE_COORDS, max_night_polls=1,
        )
        cb._night_hold(snap)
        self.assertEqual(place.calls, [])
        self.assertEqual(wood.calls, [])


class _NightAttackSens(object):
    """砍树被偷袭时只许内存快读：全量截屏 / 轮盘 OCR 都记一次账，用断言卡死。"""

    def __init__(self, world, view):
        self.world = world
        self.view = view
        self.observe_calls = 0
        self.clock_calls = 0

    def observe(self, force=False, ttl=8.0, check_clock=True):
        self.observe_calls += 1
        return self.world.observe(force=force)

    def check_clock_only(self):
        self.clock_calls += 1
        return self.world.check_clock_only()

    def read_nearby(self):
        return dict(self.view)

    def read_inventory(self):
        out = {}
        for key in ("inventory", "inventory_items", "equipped", "equipped_items",
                    "body_armor", "bag_free_slots"):
            if self.view.get(key) is not None:
                out[key] = self.view[key]
        return out

    def read_fast(self):
        return {"hp": 120, "position": [0.0, 0.0, 0.0]}


class NightCampfireUnderAttackTests(unittest.TestCase):
    """Run：黑夜营火续砍被树精守卫（leif_lumpy_build）偷袭，站桩 4 秒全量
    截屏 + 读表盘，第二掌直接拍死。收到 UNDER_ATTACK 必须零截屏立刻跑。
    """

    def _rig(self, view, wood_fn, phase="night"):
        snap = _sandbox(
            time_phase=phase,
            hp=140,
            equipped={"prefab": "axe", "dur": 40},
            inventory={"cutgrass": 5, "twigs": 5, "log": 4, "torch": 1, "axe": 1},
            nearby=[{"id": 90, "prefab": "campfire", "x": 2.0, "z": 0.0}],
            choppable_trees=[_tree(1, 4.0, 0.0)],
        )
        world = _World(snap, phase=phase)
        sens = _NightAttackSens(world, view)
        night = _FnSkill(name="night_hold")
        escape = _FnSkill(name="escape_home")
        wood = _FnSkill(name="woodcut", fn=wood_fn)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(),
            hippocampus.Hippocampus(path=False),
            _Reg(night_hold=night, place_building=_FnSkill("place_building"),
                 woodcut=wood, escape_home=escape),
            move_skill=_Move(world), now_fn=lambda: 1000.0,
            night_poll_s=0.0, rest_poll_s=0.0, sweep_settle_s=0.0,
            coords=_NIGHT_CAMPFIRE_COORDS, max_night_polls=2,
        )
        return cb, snap, night, wood, escape, sens

    def test_under_attack_never_screenshots_and_escapes_immediately(self):
        guard = {"id": 51, "prefab": "leif_lumpy_build", "dist": 3.0,
                 "x": 3.0, "z": 0.0}
        view = {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "nearby": [
                {"id": 90, "prefab": "campfire", "x": 2.0, "z": 0.0},
                dict(guard),
            ],
            "hostiles": [dict(guard)],
            "choppable_trees": [_tree(1, 4.0, 0.0)],
            "inventory": {"cutgrass": 5, "twigs": 5, "log": 4, "torch": 1, "axe": 1},
        }
        cb, snap, night, wood, escape, sens = self._rig(
            view,
            lambda snap=None, **kw: _res(
                code="UNDER_ATTACK", reason="被树精守卫拍",
                delta={"hp": 120, "hp_drop": 20},
            ),
        )
        self.assertTrue(cb._night_campfire_chop_step(snap, night))
        self.assertEqual(len(wood.calls), 1)
        # 零截屏极速保命：不 observe(force=True)、不读轮盘、不再举火把砍下一棵。
        self.assertEqual(sens.observe_calls, 0)
        self.assertEqual(sens.clock_calls, 0)
        self.assertEqual(night.calls, [])
        self.assertEqual(len(escape.calls), 1)
        self.assertEqual(escape.calls[0][0], "escape_home")

    def test_under_attack_without_visible_hostile_still_escapes(self):
        """脊髓没命中（视野还没刷出怪）也不许站桩：兜底直接撤离收摊。"""
        view = {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "nearby": [{"id": 90, "prefab": "campfire", "x": 2.0, "z": 0.0}],
            "hostiles": [],
            "choppable_trees": [_tree(1, 4.0, 0.0)],
            "inventory": {"cutgrass": 5, "twigs": 5, "log": 4, "torch": 1, "axe": 1},
        }
        cb, snap, night, wood, escape, sens = self._rig(
            view,
            lambda snap=None, **kw: _res(
                code="UNDER_ATTACK", reason="被拍但视野没刷出怪",
                delta={"hp": 120, "hp_drop": 0},
            ),
        )
        self.assertTrue(cb._night_campfire_chop_step(snap, night))
        self.assertEqual(sens.observe_calls, 0)
        self.assertEqual(sens.clock_calls, 0)
        self.assertEqual(night.calls, [])
        self.assertEqual(len(escape.calls), 1)

    def test_clean_chop_keeps_light_refresh_without_full_observe(self):
        """正常砍完一棵仍走轻量刷新：视野+背包都在就不全量截屏。"""
        view = {
            "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
            "nearby": [{"id": 90, "prefab": "campfire", "x": 2.0, "z": 0.0}],
            "hostiles": [],
            "choppable_trees": [_tree(1, 4.0, 0.0), _tree(2, 5.0, 0.0)],
            "inventory": {"cutgrass": 5, "twigs": 5, "log": 6, "torch": 1, "axe": 1},
        }
        cb, snap, night, wood, escape, sens = self._rig(
            view,
            lambda snap=None, **kw: _res(reason="砍倒并捡木", delta={"log": 2}),
        )
        self.assertFalse(cb._night_campfire_chop_step(snap, night))
        self.assertEqual(sens.observe_calls, 0)
        # 天亮判定仍要看表盘；砍完这一棵还没入夜逻辑结束，必须查一次。
        self.assertEqual(sens.clock_calls, 1)
        self.assertEqual(escape.calls, [])
        self.assertEqual(snap.get("inventory", {}).get("log"), 6)


class HarvestBatchCerebellumTests(unittest.TestCase):
    """小脑批砍：去掉循环头二次全量读，判空后本地批挖 + 自己开图找新林。"""

    class _BatchWood(_FnSkill):
        def __init__(self, fn, dug=2, gain=3):
            _FnSkill.__init__(self, fn, "woodcut")
            self.digs = []
            self.dug = dug
            self.gain = gain

        def dig_nearby_stumps(self, snap=None, reflex_check_fn=None, stop_check_fn=None):
            self.digs.append({
                "snap": snap, "reflex": reflex_check_fn, "stop": stop_check_fn,
            })
            snap["diggable_stumps"] = []
            inv = snap.setdefault("inventory", {})
            inv["log"] = int(inv.get("log") or 0) + self.gain
            return _res(reason="挖桩", delta={
                "stumps_dug": self.dug, "log": self.gain, "reflex": None,
            })

    def _rig(self, snap, skills, move=None, explorer=None, hip=None):
        world = _World(snap)
        sens = _CountingSens(world)
        hip = hip if hip is not None else hippocampus.Hippocampus(path=False)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip, _Reg(**skills),
            move_skill=move, explorer=explorer, now_fn=lambda: 1000.0,
            night_poll_s=0.0, rest_poll_s=0.0, sweep_settle_s=0.0,
        )
        return cb, world, sens, hip

    def test_harvest_reads_observation_once_per_tree(self):
        snap = _sandbox(choppable_trees=[_tree(1, 2, 0)])
        dig_args = []

        def chop(snap=None, **kwargs):
            dig_args.append(kwargs.get("dig_stump"))
            trees = snap.get("choppable_trees") or []
            if trees:
                trees.pop(0)
            inv = snap.setdefault("inventory", {})
            inv["log"] = int(inv.get("log") or 0) + 2
            return _res(reason="砍倒", delta={"log": 2, "stumps_dug": 1})

        wood = _FnSkill(chop, "woodcut")
        cb, _world, sens, hip = self._rig(snap, {"woodcut": wood})
        got = cb.harvest_forest(target_logs=40, max_trees=3)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "NO_TARGET")
        # 进门 1 次 + 砍完刷 1 次。循环头不再重复 force 读一遍全量。
        self.assertEqual(sens.observes, 2)
        self.assertEqual(dig_args, [False])
        self.assertEqual(got.delta["log"], 2)
        self.assertEqual(got.delta["stumps_dug"], 1)
        self.assertEqual(hip.stats["trees_chopped"], 1)
        self.assertEqual(hip.stats["stumps_dug"], 1)

    def test_empty_forest_digs_stumps_then_explores_and_chops(self):
        snap = _sandbox(
            choppable_trees=[],
            inventory={
                "axe": 1, "shovel": 1, "log": 0,
                "twigs": 20, "flint": 20, "cutgrass": 20,
            },
            diggable_stumps=[{
                "prefab": "evergreen_stump", "actions": [11],
                "x": 4.0, "z": 0.0, "dist": 4.0,
            }],
        )
        world = _World(snap)
        move = _Move(world, mode="wall")

        def chop(snap=None, **kwargs):
            trees = snap.get("choppable_trees") or []
            if trees:
                trees.pop(0)
            inv = snap.setdefault("inventory", {})
            inv["log"] = int(inv.get("log") or 0) + 2
            return _res(reason="砍倒", delta={"log": 2})

        wood = self._BatchWood(chop)
        ex = SP.MapExplorer()
        ex.forests = [(4.0, 0.0)]
        hip = hippocampus.Hippocampus(path=False)
        hip.forests = [{"x": 4.0, "z": 0.0, "trees": 4, "ts": 1.0}]
        cb, _world, _sens, _hip = self._rig(
            snap, {"woodcut": wood}, move=move, explorer=ex, hip=hip,
        )
        got = cb.harvest_forest(target_logs=40, max_trees=3, auto_explore_steps=2)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        # 判空后先一次换铲批挖，再清掉这片 26 格内的旧林锚点。
        self.assertEqual(len(wood.digs), 1)
        self.assertTrue(callable(wood.digs[0]["reflex"]))
        self.assertTrue(callable(wood.digs[0]["stop"]))
        self.assertNotIn((4.0, 0.0), ex.forests)
        self.assertFalse([row for row in hip.forests if abs(row["x"] - 4.0) < 1e-6])
        self.assertEqual(got.delta["stumps_dug"], 2)
        self.assertEqual(hip.stats["stumps_dug"], 2)
        self.assertEqual(got.delta["log"], 9)
        # 本地开图后看见活树就直接接着砍，没退回大模型。
        self.assertGreaterEqual(len(wood.calls), 1)
        self.assertTrue(all(
            kwargs.get("dig_stump") is False for _name, kwargs in wood.calls
        ))
        self.assertTrue(move.calls)

    def test_batch_dig_reflex_is_returned_immediately(self):
        snap = _sandbox(
            choppable_trees=[],
            inventory={"axe": 1, "shovel": 1, "log": 0},
            diggable_stumps=[{
                "prefab": "stump", "actions": [11], "x": 4.0, "z": 0.0, "dist": 4.0,
            }],
        )

        class _ReflexWood(_FnSkill):
            def dig_nearby_stumps(self, snap=None, reflex_check_fn=None, stop_check_fn=None):
                return _res(ok=False, code="REFLEX", reason="猎犬贴脸", delta={
                    "stumps_dug": 1, "log": 0,
                    "reflex": {"rule_id": "R0", "action": "escape_home", "reason": "猎犬"},
                })

        wood = _ReflexWood(None, "woodcut")
        cb, _world, _sens, hip = self._rig(snap, {"woodcut": wood})
        got = cb.harvest_forest(target_logs=40, max_trees=3)
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "REFLEX")
        self.assertEqual(got.reflex["action"], "escape_home")
        self.assertEqual(got.reflex["rule_id"], "R0")
        self.assertEqual(got.delta["stumps_dug"], 1)
        self.assertEqual(hip.stats["stumps_dug"], 1)

    def test_batch_dig_skipped_without_shovel_or_stumps(self):
        # 没铲子：不批挖，也不把 diggable_stumps 当成还有树。
        snap = _sandbox(
            choppable_trees=[],
            inventory={"axe": 1, "log": 0},
            diggable_stumps=[{
                "prefab": "stump", "actions": [11], "x": 4.0, "z": 0.0, "dist": 4.0,
            }],
        )
        wood = self._BatchWood(lambda snap=None, **k: _res(reason="不该砍"))
        cb, _world, _sens, hip = self._rig(snap, {"woodcut": wood})
        got = cb.harvest_forest(target_logs=40, max_trees=2)
        self.assertEqual(got.stop_reason, "NO_TARGET")
        self.assertEqual(wood.digs, [])
        self.assertEqual(wood.calls, [])
        self.assertEqual(hip.stats["stumps_dug"], 0)


class WoodcutFallenLogWaitTests(unittest.TestCase):
    """Run #6 真机根因：树倒后倒地动画约 0.9s 才把圆木吐到地上。

    那一帧的 post_chop_snap 里只有松果。批砍模式（dig_stump=False）当场判
    「树倒了但背包圆木没有增加」，连着两轮就退出，连批挖树桩都来不及。
    swing_sleep=0.001 只用来打开真机路径，不拖慢单测。
    """

    def _rig(self):
        state = {
            "swings": 0, "log": 0, "pinecone_picks": 0, "extra_taps": 0,
            "nearby_reads": 0, "logs_on_ground": False,
        }
        moves = []

        def tap(x, y=None):
            if (x, y) == (1904, 660):
                state["swings"] += 1
            elif (x, y) == (1980, 845):
                if not state["logs_on_ground"]:
                    state["pinecone_picks"] += 1
                elif state["log"] == 0:
                    state["log"] += 1
                else:
                    # 圆木已进包。旁边松果/树桩在 2 格内时，Phase 7a 会为这堆
                    # 原木补点第 2 下交互防焦点被抢；这一下在真机上落到松果。
                    state["extra_taps"] += 1

        def read_fast():
            # 真机快门快照：没有 equipped / axe_dur，也没有 nearby。
            return {
                "scene_kind": "sandbox", "in_world": True, "hp": 140,
                "position": [1.0, 0.0, 1.0], "equipped": None,
            }

        def read_inv():
            return {"inventory": {"axe": 1, "log": state["log"]}}

        def view(nearby):
            return {
                "scene_kind": "sandbox", "position": [1.0, 0.0, 1.0],
                "inventory": {"axe": 1, "log": state["log"]},
                "nearby": nearby,
            }

        def read_nearby():
            state["nearby_reads"] += 1
            stump = {
                "unit_id": 5, "prefab": "evergreen_stump", "actions": [11],
                "x": 1.5, "z": 1.5, "dist": 0.6,
            }
            cones = [
                {"unit_id": 71, "prefab": "pinecone", "actions": [9],
                 "x": 1.2, "z": 1.1, "dist": 0.3},
                {"unit_id": 72, "prefab": "pinecone", "actions": [9],
                 "x": 1.3, "z": 1.4, "dist": 0.4},
            ]
            if state["nearby_reads"] == 1:
                # 树刚倒这一帧：地上只有松果，圆木还在倒地动画里。
                return view([stump] + cones)
            state["logs_on_ground"] = True
            log = {"prefab": "log", "x": 1.6, "z": 1.6, "dist": 0.6}
            return view([stump, log] + cones)

        class _Move(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                moves.append(arrive_dist)
                return {"ok": True, "arrived": True, "dist": 0.3}

        skill = SP.WoodcutSkill(
            tap_fn=tap, read_fast_fn=read_fast, read_inv_fn=read_inv,
            read_nearby_fn=read_nearby, move_skill=_Move(),
            swing_sleep=0.001,
            btn_fn=lambda name: (1904, 660) if name == "chop" else (1980, 845),
        )
        snap = {
            "equipped": {"prefab": "axe", "dur": 100},
            "axe_dur": 100,
            "position": [1.0, 0.0, 1.0],
            "inventory": {"axe": 1, "log": 0},
            "choppable_trees": [{
                "unit_id": 5, "prefab": "evergreen", "actions": [5],
                "dist": 1.2, "x": 1.5, "z": 1.5,
            }],
        }
        return skill, snap, state, moves

    def test_batch_mode_waits_for_fallen_log_then_picks_it(self):
        skill, snap, state, moves = self._rig()
        result = skill.execute(snap, dig_stump=False)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.delta["log"], 1)
        self.assertEqual(result.delta["swings"], 5)
        self.assertEqual(state["log"], 1)
        # 落地前那一帧没去点松果；等动画落地后重读视野，走近 0.9 格再捡。
        self.assertEqual(state["pinecone_picks"], 0)
        # 这堆原木 2 格内有松果/树桩：捡木时补点第 2 下，防交互焦点被抢。
        self.assertEqual(state["extra_taps"], 1)
        self.assertGreaterEqual(state["nearby_reads"], 2)
        self.assertEqual(moves[-1], 0.9)


class HarvestRoamRefreshTests(unittest.TestCase):
    """Run #6：WoodcutSkill 漫游寻林成功被当成失败，拿旧 obs 复读两次就 BLOCKED。"""

    def _rig(self, snap, wood):
        world = _World(snap)
        sens = _CountingSens(world)
        hip = hippocampus.Hippocampus(path=False)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip, _Reg(woodcut=wood),
            now_fn=lambda: 1000.0, night_poll_s=0.0, rest_poll_s=0.0,
            sweep_settle_s=0.0,
        )
        return cb, world, sens, hip

    def test_roam_result_refreshes_obs_and_keeps_chopping(self):
        snap = _sandbox(choppable_trees=[_tree(1, 2.0, 0.0)])
        calls = {"n": 0}

        def chop(snap=None, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return _res(
                    reason="漫游寻林 8.0 格，发现活树 0 棵",
                    delta={"roam_dist": 8.0, "trees_found": 0},
                )
            if calls["n"] == 2:
                return _res(
                    reason="漫游寻林 5.0 格，发现活树 2 棵",
                    delta={"roam_dist": 5.0, "trees_found": 2},
                )
            inv = snap.setdefault("inventory", {})
            inv["log"] = int(inv.get("log") or 0) + 2
            snap["choppable_trees"] = []
            return _res(reason="砍倒并捡木 +2", delta={"log": 2})

        wood = _FnSkill(chop, "woodcut")
        cb, world, sens, hip = self._rig(snap, wood)
        got = cb.harvest_forest(target_logs=40, max_trees=3)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(got.delta["log"], 2)
        self.assertEqual(got.delta["trees"], 1)
        self.assertEqual(calls["n"], 3)
        self.assertEqual(hip.stats["trees_chopped"], 1)
        # 进门 1 次 + 两次漫游各刷 1 次 + 砍倒后刷 1 次。漫游没累加 fails，
        # 否则第 2 次漫游就会 fail>=2 以 BLOCKED 收尾，第三刀根本轮不到。
        self.assertEqual(sens.observes, 4)


class HarvestFailsDigStumpsTests(unittest.TestCase):
    """连着两棵砍不成也要先把身边安全树桩批挖掉再收尾，别白丢一地原木。"""

    class _Wood(_FnSkill):
        def __init__(self, fn):
            _FnSkill.__init__(self, fn, "woodcut")
            self.digs = []

        def dig_nearby_stumps(self, snap=None, reflex_check_fn=None, stop_check_fn=None):
            self.digs.append({
                "snap": snap, "reflex": reflex_check_fn, "stop": stop_check_fn,
            })
            snap["diggable_stumps"] = []
            inv = snap.setdefault("inventory", {})
            inv["log"] = int(inv.get("log") or 0) + 3
            return _res(
                reason="挖桩",
                delta={"stumps_dug": 2, "log": 3, "reflex": None},
            )

    def test_two_fails_still_digs_stumps_before_blocked(self):
        snap = _sandbox(
            choppable_trees=[_tree(1, 2.0, 0.0)],
            inventory={
                "axe": 1, "shovel": 1, "log": 0,
                "twigs": 20, "flint": 20, "cutgrass": 20,
            },
            diggable_stumps=[{
                "prefab": "evergreen_stump", "actions": [11],
                "x": 4.0, "z": 0.0, "dist": 4.0,
            }],
        )
        state = {"n": 0}

        def chop(snap=None, **kwargs):
            state["n"] += 1
            if state["n"] == 1:
                inv = snap.setdefault("inventory", {})
                inv["log"] = int(inv.get("log") or 0) + 2
                return _res(reason="砍倒并捡木 +2", delta={"log": 2})
            return _res(ok=False, code="TIMEOUT", reason="树倒了但背包圆木没有增加")

        wood = self._Wood(chop)
        cb, _hip = _cb(_World(snap), {"woodcut": wood})
        got = cb.harvest_forest(target_logs=40, max_trees=3)
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "BLOCKED")
        # 退场前补一次换铲批挖，把身边安全树桩清掉。
        self.assertEqual(len(wood.digs), 1)
        self.assertTrue(callable(wood.digs[0]["reflex"]))
        self.assertEqual(got.delta["stumps_dug"], 2)
        self.assertEqual(got.delta["log"], 5)


class HarvestZeroLogContinuesTests(unittest.TestCase):
    """Phase 7a：一棵树 0 原木 ≠ 这片林子没树。

    实机 8 次「树倒了但背包圆木没有增加」都因为松果/树桩抢了交互焦点，
    旧逻辑连着两次就收队，把旁边七八棵活树一起丢掉。现在只砍倒没捡到不算
    死路：刷一次视野接着砍下一棵，连着 2 棵 0 木才按原逻辑停。
    """

    def _rig(self, trees, chop_fn):
        snap = _sandbox(
            choppable_trees=list(trees),
            inventory={
                "axe": 1, "shovel": 1, "log": 0,
                "twigs": 20, "flint": 20, "cutgrass": 20,
            },
        )
        wood = _FnSkill(chop_fn, "woodcut")
        cb, _hip = _cb(_World(snap), {"woodcut": wood})
        return cb, wood, snap

    def test_single_zero_log_tree_keeps_chopping_next_tree(self):
        trees = [_tree(1, 2.0, 0.0), _tree(2, 3.0, 0.0), _tree(3, 4.0, 0.0)]
        calls = {"n": 0}

        def chop(snap=None, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                # 第 1 棵砍倒了，松果抢焦点，原木一根没进包。
                snap["choppable_trees"] = trees[1:]
                return _res(ok=False, code="NO_TARGET",
                            reason="树倒了但背包圆木没有增加")
            snap["choppable_trees"] = []
            inv = snap.setdefault("inventory", {})
            inv["log"] = int(inv.get("log") or 0) + 2
            return _res(reason="砍倒并捡木 +2", delta={"log": 2})

        cb, wood, snap = self._rig(trees, chop)
        # max_trees=2：第 1 棵 0 木后接着砍第 2 棵，砍完正好用完本轮额度。
        got = cb.harvest_forest(target_logs=40, max_trees=2)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(calls["n"], 2)          # 第 2 棵照砍，没被第 1 棵打断
        self.assertEqual(got.delta["trees"], 1)
        self.assertEqual(got.delta["log"], 2)

    def test_two_zero_log_trees_in_a_row_stop_the_round(self):
        trees = [_tree(1, 2.0, 0.0), _tree(2, 3.0, 0.0), _tree(3, 4.0, 0.0)]
        calls = {"n": 0}

        def chop(snap=None, **kwargs):
            calls["n"] += 1
            snap["choppable_trees"] = trees[calls["n"]:]
            return _res(ok=False, code="NO_TARGET",
                        reason="树倒了但背包圆木没有增加")

        cb, wood, snap = self._rig(trees, chop)
        got = cb.harvest_forest(target_logs=40, max_trees=3)
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "NO_TARGET")
        # 连续 2 棵 0 木才停：第 3 棵不再试。
        self.assertEqual(calls["n"], 2)
        self.assertEqual(got.delta["trees"], 0)

    def test_timeout_zero_log_is_still_two_fails(self):
        """TIMEOUT 版「树倒了但背包圆木没有增加」不享受轻放行。"""
        trees = [_tree(1, 2.0, 0.0), _tree(2, 3.0, 0.0)]
        calls = {"n": 0}

        def chop(snap=None, **kwargs):
            calls["n"] += 1
            snap["choppable_trees"] = trees[calls["n"]:]
            return _res(ok=False, code="TIMEOUT",
                        reason="树倒了但背包圆木没有增加")

        cb, wood, snap = self._rig(trees, chop)
        got = cb.harvest_forest(target_logs=40, max_trees=3)
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "BLOCKED")
        self.assertEqual(calls["n"], 2)


class UrgentEscapeTests(unittest.TestCase):
    """猎犬/低血/突发掉血秒点回家；中远距蜘蛛仍先反向脱战。"""

    def _rig(self, snap):
        events = []

        class _OrderMove(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                events.append(("move", list(target)))
                return {"ok": True, "arrived": True, "dist": 0.4}

        class _OrderEscape(object):
            def escape_home(self, snap=None, **kwargs):
                events.append(("escape_home", None))
                return _res(reason="回家")

        world = _World(snap)
        cb = muscle_memory.Cerebellum(
            _CountingSens(world), reflex_shield.ReflexShield(),
            hippocampus.Hippocampus(path=False), _Reg(escape_home=_OrderEscape()),
            move_skill=_OrderMove(), now_fn=lambda: 5000.0,
        )
        return cb, events

    @staticmethod
    def _spider(dist=7.0):
        return {"prefab": "spider", "cls": "UnitCreature", "actions": [6],
                "dist": dist, "x": dist, "z": 0.0}

    @staticmethod
    def _hound(dist=4.0):
        return {"prefab": "hound", "cls": "UnitCreature", "actions": [6],
                "dist": dist, "x": dist, "z": 0.0}

    def test_hound_low_hp_and_bleed_skip_the_slow_flee(self):
        # 5 格内猎犬跑不过：直接读条回家。
        for snap in (
            _sandbox(hp=140, nearby=[self._hound(4.0)]),
            _sandbox(hp=55, nearby=[self._spider(7.0)]),
        ):
            cb, events = self._rig(snap)
            cb._escape(snap)
            self.assertEqual([row[0] for row in events], ["escape_home"], snap["hp"])

        # 5 格内猎犬 + 突发掉血：同样秒撤，别先跑 15 格被边追边啃。
        snap = _sandbox(hp=140, nearby=[self._hound(4.0)])
        cb, events = self._rig(snap)
        cb._escape(snap, act={
            "rule_id": "R0", "action": "escape_home", "reason": "突发掉血 15",
            "params": {"flee": True, "hp_drop": 15},
        })
        self.assertEqual([row[0] for row in events], ["escape_home"])

    def test_full_hp_bleed_still_flees_before_going_home(self):
        """掉血 ≠ 紧急：血还够、5 格内没高速怪时，先反向拉 15 格再读条。"""
        snap = _sandbox(hp=140, nearby=[self._spider(7.0)])
        cb, events = self._rig(snap)
        cb._escape(snap, act={
            "rule_id": "R0", "action": "escape_home", "reason": "突发掉血 15",
            "params": {"flee": True, "hp_drop": 15},
        })
        self.assertEqual([row[0] for row in events], ["move", "escape_home"])
        # 蜘蛛在东边 (+7)，脱战落点必须往西跑出去。
        self.assertLess(events[0][1][0], 0.0)

    def test_mid_range_spider_still_flees_before_going_home(self):
        snap = _sandbox(hp=140, nearby=[self._spider(7.0)])
        cb, events = self._rig(snap)
        cb._escape(snap)
        # 血还够、威胁是普通蜘蛛：先反向拉 15 格再回城，旧逃生行为不变。
        self.assertEqual([row[0] for row in events], ["move", "escape_home"])
        # 蜘蛛在东边 (+7)，脱战落点必须往西跑出去。
        self.assertLess(events[0][1][0], 0.0)

    def test_walk_abort_only_runs_r0_without_clock_screenshot(self):
        snap = _sandbox(hp=140, nearby=[self._hound(4.0)])

        class _AbortMove(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                return {
                    "ok": False, "aborted": True, "abort_reason": "hound@4",
                    "arrived": False, "position": [0.0, 0.0, 0.0], "steps": [],
                }

        calls = []

        class _Escape(object):
            def escape_home(self, snap=None, **kwargs):
                calls.append("escape_home")
                return _res(reason="回家")

        world = _World(snap)
        sens = _CountingSens(world)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(escape_home=_Escape()), move_skill=_AbortMove(),
            now_fn=lambda: 5000.0,
        )
        cb._walk(snap, [12.0, 0.0, 0.0])
        abort = cb._pop_walk_abort()
        self.assertIsNotNone(abort)
        self.assertEqual(abort["reflex"].action, "escape_home")
        # 走路中断本来就只由 R0 触发：不再多截一次轮盘（约 1 秒）。
        self.assertEqual(sens.clocks, 0)
        self.assertEqual(calls, ["escape_home"])

    def test_escape_home_gets_post_flee_position(self):
        """逃完 15 格再回城：escape_home 的 before 必须是逃跑后的新坐标。"""
        seen = {}
        holder = {}

        class _FreshSens(_Sens):
            def __init__(self, world):
                _Sens.__init__(self, world)
                self.fast = {
                    "scene_kind": "sandbox", "hp": 140, "in_world": True,
                    "position": [0.0, 0.0, 0.0],
                }

            def read_fast(self):
                return dict(self.fast)

        class _Move(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                dest = [float(target[0]), 0.0, float(target[2])]
                holder["world"].snap["position"] = list(dest)
                holder["sens"].fast["position"] = list(dest)
                return {"ok": True, "arrived": True, "dist": 0.4}

        class _Escape(object):
            def escape_home(self, snap=None, **kwargs):
                seen["snap"] = snap
                return _res(reason="回家")

        snap = _sandbox(hp=140, nearby=[self._spider(7.0)])
        world = _World(snap)
        sens = _FreshSens(world)
        holder["world"] = world
        holder["sens"] = sens
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(escape_home=_Escape()), move_skill=_Move(), now_fn=lambda: 5000.0,
        )
        cb._escape(snap)
        got = seen.get("snap")
        self.assertIsInstance(got, dict)
        # 蜘蛛在东边 (+7)，逃跑落点往西；绝不能还是逃跑前的 (0,0,0)。
        self.assertLess(got["position"][0], 0.0)
        self.assertNotEqual(list(got["position"]), [0.0, 0.0, 0.0])
        # 快读里没有背包字段，原 obs 的字段不能被 None 覆盖掉。
        self.assertIsInstance(got.get("inventory"), dict)


class WaitHomeDeathTests(unittest.TestCase):
    """回家读条途中死了就立刻停，不傻等 45 秒。"""

    def test_wait_home_bails_out_immediately_when_hp_zero(self):
        sleeps = []
        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        clock = {"t": 1000.0}
        SP.time.sleep = lambda sec: sleeps.append(sec)
        SP.time.time = lambda: clock["t"]
        try:
            skill = SP.RecoverSkill(
                tap_fn=lambda *a: None, settle_s=1.0,
                read_fast_fn=lambda: {"hp": 0, "position": [5.0, 0.0, 5.0]},
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "STUCK")
        self.assertIn("死亡", got.reason)
        self.assertEqual(sleeps, [])

    def test_wait_home_still_confirms_arrival(self):
        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        clock = {"t": 2000.0}
        SP.time.sleep = lambda sec: None
        SP.time.time = lambda: clock["t"]
        try:
            skill = SP.RecoverSkill(
                read_fast_fn=lambda: {
                    "hp": 140, "in_world": True, "scene_kind": "home",
                    "position": [9.0, 0.0, 9.0],
                },
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")


class WaitHomeSandboxSceneTests(unittest.TestCase):
    """沙盒里先跑 15 格不算到家：只有 scene_kind=home 才收工。

    实机 Phase 4 Run #10b：_escape 先逃 15 格再调 escape_home，_wait_home 用
    moved>1.0 提前判到达，下一轮正好撞上沙盒->家园加载黑屏。
    """

    def test_sandbox_flee_never_counts_as_arrival(self):
        reads, sleeps = [], []
        clock = {"t": 3000.0}
        sandbox = {
            "hp": 140, "in_world": True, "scene_kind": "sandbox",
            "position": [15.0, 0.0, 0.0],
        }
        frames = [dict(sandbox), dict(sandbox), dict(sandbox), {
            "hp": 140, "in_world": True, "scene_kind": "home",
            "position": [0.0, 0.0, 0.0],
        }]

        def read_fast():
            reads.append(1)
            return frames.pop(0)

        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        SP.time.sleep = lambda sec: sleeps.append(sec)
        SP.time.time = lambda: clock["t"]
        try:
            skill = SP.RecoverSkill(
                tap_fn=lambda *a: None, read_fast_fn=read_fast, settle_s=1.0,
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        # 前三帧都在沙盒里：一帧都不能判到家。
        self.assertEqual(len(reads), 4)
        self.assertEqual(sleeps[:3], [2.0, 2.0, 2.0])
        self.assertIn(2.4, sleeps)

    def test_sandbox_forever_times_out_instead_of_fake_arrival(self):
        sleeps = []
        clock = {"t": 4000.0}

        def _sleep(sec):
            sleeps.append(sec)
            clock["t"] = clock["t"] + float(sec or 0.0)

        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        SP.time.sleep = _sleep
        SP.time.time = lambda: clock["t"]
        try:
            skill = SP.RecoverSkill(
                tap_fn=lambda *a: None, settle_s=1.0,
                read_fast_fn=lambda: {
                    "hp": 140, "in_world": True, "scene_kind": "sandbox",
                    "position": [15.0, 0.0, 0.0],
                },
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "STUCK")
        self.assertIn("超时", got.reason)
        # 只按 2 秒轮询到 45 秒上限，绝不在沙盒里走 2.4s 家园淡入/开背包。
        self.assertGreaterEqual(len(sleeps), 20)
        self.assertTrue(all(sec == 2.0 for sec in sleeps))
        self.assertNotIn(2.4, sleeps)

    def test_missing_scene_kind_keeps_legacy_moved_arrival(self):
        """旧离线 stub 不带 scene_kind：仍按位移确认，别把老测试打断。"""
        sleeps = []
        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        clock = {"t": 5000.0}
        SP.time.sleep = lambda sec: sleeps.append(sec)
        SP.time.time = lambda: clock["t"]
        try:
            skill = SP.RecoverSkill(
                read_fast_fn=lambda: {
                    "hp": 140, "in_world": True, "position": [9.0, 0.0, 9.0],
                },
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")


class ForestAnchorClearTests(unittest.TestCase):
    """砍空的林子要清够 26 格，下次 goto_landmark 才不会再跑空。"""

    def test_clearcut_clears_26_radius_anchors(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.record_forest([20.0, 0.0, 0.0], 3, now=1)
        hip.record_forest([40.0, 0.0, 0.0], 4, now=2)
        self.assertEqual(len(hip.forests), 2)
        # 20 格外的旧锚点旧版本（14 格）会漏掉，现在一并清。
        hip.record_forest([0.0, 0.0, 0.0], 0, now=3)
        self.assertEqual([round(row["x"]) for row in hip.forests], [40])

    def test_sync_from_explorer_does_not_resurrect_cleared_forest(self):
        hip = hippocampus.Hippocampus(path=False)
        ex = SP.MapExplorer()
        ex.forests = [(4.0, 0.0)]
        hip.sync_from_explorer(ex)
        self.assertEqual(len(hip.forests), 1)
        hip.record_forest([0.0, 0.0, 0.0], 0, now=2)
        self.assertEqual(hip.forests, [])
        # 探图器也已清空 → 再同步也不会把空林锚点带回来。
        self.assertEqual(ex.clear_forests_near([0.0, 0.0, 0.0], radius=26.0), 1)
        hip.sync_from_explorer(ex)
        self.assertEqual(hip.forests, [])


class NightTorchGuardTests(unittest.TestCase):
    """进夜举火把：背包里绝不抓残把，换装失手绝不留在黑暗里等查理。"""

    def test_equip_torch_without_hotbar_takes_highest_durability(self):
        taps = []

        skill = SP.EquipSkill(
            tap_fn=lambda x, y=None: taps.append((x, y)),
            read_fast_fn=lambda: {
                "scene_kind": "sandbox", "hp": 140,
                "equipped": {"prefab": "torch", "dur": 38},
            },
            read_full_fn=lambda: {"equipped": {"prefab": "torch", "dur": 38}},
            bag_xy=(2112, 347), menu_xy=(2005, 61), close_xy=(2205, 55),
            origin_x=1591, origin_y=216, step_x=134, step_y=131,
            settle_s=0, hotbar_settle_s=0,
        )
        snap = {
            "equipped": {"prefab": "axe", "dur": 80},
            "hotbar_items": None,
            "inventory": {"torch": 3},
            "inventory_items": [
                {"prefab": "torch", "slot": 0, "dur": 6},
                {"prefab": "torch", "slot": 1, "dur": 38},
                {"prefab": "torch", "slot": 2, "dur": 6},
            ],
        }
        result = skill.execute("torch", snap=snap)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "OK")
        # slot 1（1591+134, 216）才是 38% 那把；6% 的 0/2 格绝不能点。
        self.assertIn((1725, 216), taps)
        self.assertNotIn((1591, 216), taps)
        self.assertNotIn((1859, 216), taps)

    def test_night_hold_equip_unverified_escapes_immediately(self):
        night = _FnSkill(
            lambda snap=None, **k: _res(
                ok=False, code="EQUIP_UNVERIFIED",
                reason="点了背包但内存 equipped=axe，未核验为 torch",
            ),
            "night_hold",
        )
        escape = _FnSkill(name="escape_home")

        class _Clock(object):
            def __init__(self):
                self.fast_calls = 0
                self.clock_calls = 0

            def read_fast(self):
                self.fast_calls += 1
                return {
                    "scene_kind": "sandbox", "hp": 140,
                    "equipped": {"prefab": "axe", "dur": 80},
                }

            def observe(self, force=False, **kwargs):
                return {"scene_kind": "sandbox", "hp": 140}

            def check_clock_only(self):
                self.clock_calls += 1
                return {"dial": True, "phase": "night"}

        sens = _Clock()
        hip = hippocampus.Hippocampus(path=False)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip,
            _Reg(night_hold=night, escape_home=escape),
            now_fn=lambda: 1000.0, night_poll_s=0.0, max_night_polls=60,
        )
        cb._night_hold({
            "scene_kind": "sandbox", "hp": 140, "time_phase": "night",
            "equipped": {"prefab": "axe", "dur": 80},
            "inventory": {"torch": 3},
        })
        # 换火把没核验成功：一次就撤，不进 60 轮黑暗轮询。
        self.assertEqual(len(night.calls), 1)
        self.assertEqual(len(escape.calls), 1)
        self.assertEqual(escape.calls[0][0], "escape_home")
        self.assertEqual(sens.clock_calls, 0)
        self.assertGreaterEqual(hip.stats["escapes"], 1)

    def test_night_poll_abort_escapes_on_unverified_relight(self):
        night = _FnSkill(
            lambda snap=None, **k: _res(
                ok=False, code="EQUIP_UNVERIFIED", reason="换火把没举起来",
            ),
            "night_hold",
        )
        escape = _FnSkill(name="escape_home")

        class _SensNight(object):
            def read_fast(self):
                # 快读给了残血火把，逼出「再举一次」分支。
                return {
                    "scene_kind": "sandbox", "hp": 140,
                    "equipped": {"prefab": "torch", "dur": 5},
                }

            def observe(self, force=False, **kwargs):
                return {
                    "scene_kind": "sandbox", "hp": 140,
                    "equipped": {"prefab": "torch", "dur": 5},
                }

            def check_clock_only(self):
                return {"dial": True, "phase": "night"}

        hip = hippocampus.Hippocampus(path=False)
        cb = muscle_memory.Cerebellum(
            _SensNight(), reflex_shield.ReflexShield(), hip,
            _Reg(night_hold=night, escape_home=escape),
            now_fn=lambda: 1000.0, night_poll_s=0.0,
        )
        obs = {
            "scene_kind": "sandbox", "hp": 140, "time_phase": "night",
            "equipped": {"prefab": "torch", "dur": 5},
        }
        self.assertTrue(cb._night_poll_abort(obs, night, poll_idx=0))
        self.assertEqual(len(night.calls), 1)
        self.assertEqual(len(escape.calls), 1)
        self.assertGreaterEqual(hip.stats["escapes"], 1)


class R2OverlayCloseTests(unittest.TestCase):
    """R2 clear_panel(panel="overlay") 曾经没有关闭动作，实机空转 143 轮。"""

    def test_overlay_uses_panel_close(self):
        import actions
        self.assertEqual(actions.close_action_for("overlay"), "close_panel")
        taps = []
        skill = SP.ClearPanelSkill(tap_fn=lambda act: taps.append(act))
        got = skill.execute(snap={"panel": "overlay"}, panel="overlay")
        self.assertTrue(got.ok)
        self.assertEqual(taps, ["close_panel"])
        self.assertEqual(got.next_panel, None)

    def test_runner_stalled_when_overlay_never_closes(self):
        class _ScriptedReflex(object):
            """按脚本回放反射：clear_panel / night_hold（打断连续计数）。"""

            def __init__(self, script):
                self.script = list(script)
                self.idx = 0
                self.taps = 0

            def _check_reflex(self, obs):
                step = self.script[self.idx] if self.idx < len(self.script) else "clear_panel"
                self.idx += 1
                if step == "clear_panel":
                    self.taps += 1
                    return reflex_shield.ReflexAction(
                        "R2", "clear_panel", {"panel": "overlay"},
                        "面板 overlay 遮挡",
                    )
                if step == "night_hold":
                    return reflex_shield.ReflexAction("R1", "night_hold", {}, "守夜")
                return None

        # 4 轮关不掉 → 一轮别的反射清零 → 再连续 5 轮才止损。
        script = ["clear_panel"] * 4 + ["night_hold"] + ["clear_panel"] * 4
        cb = _ScriptedReflex(script)
        world = _World(_sandbox(panel="overlay"))
        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        brain = cortex.Cortex(offline=True, api_key="")
        with tempfile.TemporaryDirectory() as folder:
            esc = os.path.join(folder, "escalation_v2.json")
            runner = run_brain.NervousRunner(
                sens, reflex_shield.ReflexShield(), hip, cb, brain,
                hud_state_path=False, hud_events_path=False,
                escalation_path=esc, max_cycles=60, max_stalls=6,
                logger=lambda line: None,
            )
            result = runner.run()
            self.assertFalse(result["done"])
            self.assertEqual(result["reason"], "STALLED")
            # 4 轮 → 清零 → 再 5 轮，第 10 轮才触发止损，别跑到 MAX_CYCLES。
            self.assertEqual(result["cycles"], 10)
            self.assertEqual(cb.taps, 9)
            self.assertFalse(os.path.exists(esc + ".tmp"))
            with open(esc, encoding="utf-8") as handle:
                doc = json.load(handle)
            self.assertEqual(doc["reason"], "STALLED")
            self.assertEqual(doc["cycles"], 10)


# ===========================================================================
# 2026-12-09：家园全格背包唤醒 + 长矛/木甲 + 自卫反杀（R0 五重门槛）
# ===========================================================================


def _coords_ok(*keys):
    """假坐标表：只把点名键标 verified，其余一律未验证。"""
    table = {key: (1200, 540) for key in keys}

    class _C(object):
        def verified(self, key):
            return key in table

        def get(self, key):
            if key not in table:
                raise KeyError(key)
            return table[key]

    return _C()


class HomeBagWakeupTests(unittest.TestCase):
    """家园主背包懒加载：回城等待固定 2.4s，整备前开合一次背包。"""

    def test_wait_home_sleeps_fixed_2_4s_before_opening_bag(self):
        sleeps, taps = [], []
        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        clock = {"t": 1000.0}
        SP.time.sleep = lambda sec: sleeps.append(sec)
        SP.time.time = lambda: clock["t"]
        try:
            skill = SP.RecoverSkill(
                tap_fn=lambda x, y: taps.append((x, y)),
                coords=_coords_ok("btn_bag", "panel_close"),
                # 真机 escape_settle_s=0.6：老实现 min(2.5, 0.6*2) 只等 1.2s。
                settle_s=0.6,
                read_fast_fn=lambda: {
                    "hp": 140, "in_world": True, "scene_kind": "home",
                    "position": [9.0, 0.0, 9.0],
                },
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time
        self.assertTrue(got.ok, got)
        self.assertIn(2.4, sleeps)
        self.assertGreaterEqual(max(sleeps), 2.0)
        self.assertIn(0.8, sleeps)
        self.assertIn(0.4, sleeps)
        # 开合一次背包：先 btn_bag 再 panel_close。
        self.assertEqual(len(taps), 2)

    def test_zero_settle_path_never_waits_for_home_load(self):
        sleeps = []
        orig_sleep = SP.time.sleep
        SP.time.sleep = lambda sec: sleeps.append(sec)
        try:
            skill = SP.RecoverSkill(
                tap_fn=lambda x, y: None, settle_s=0.0,
                read_fast_fn=lambda: {
                    "hp": 140, "scene_kind": "sandbox",
                    "position": [0.0, 0.0, 0.0],
                },
            )
            got = skill.escape_home(
                snap={"scene_kind": "sandbox", "position": [0.0, 0.0, 0.0]},
            )
        finally:
            SP.time.sleep = orig_sleep
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "STUCK")
        self.assertIn("坐标没变", got.reason)
        self.assertEqual(sleeps, [])

    def test_home_pitstop_wakes_lazy_bag_before_deposit(self):
        world = _LazyHomeWorld()
        seen = []

        def deposit(snap=None, **kwargs):
            seen.append(list((snap or {}).get("inventory_items") or []))
            inv = snap.setdefault("inventory", {})
            n = int(inv.get("log") or 0)
            house = snap.setdefault("warehouse", {})
            house["log"] = int(house.get("log") or 0) + n
            inv["log"] = 0
            return _res(reason="入库", delta={"deposited": n})

        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        reg = _Reg(
            warehouse_deposit=_FnSkill(deposit, "warehouse_deposit"),
            free_bag_slots=_FnSkill(name="free_bag_slots"),
            rest_home=_FnSkill(name="rest_home"),
        )
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip, reg,
            tap_fn=world.tap, coords=_coords_ok("btn_bag", "panel_close"),
            now_fn=lambda: 1000.0, night_poll_s=0.0, rest_poll_s=0.0,
            sweep_settle_s=0.0,
        )
        got = cb.home_pitstop(deposit_logs=True, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(world.bag_opens, 1)
        self.assertEqual(len(world.taps), 2)
        self.assertTrue(seen)
        # 存仓拿到的是开合之后的全格背包（含主背包 slot 0 的圆木）。
        self.assertIn("log", [it.get("prefab") for it in seen[0]])
        self.assertEqual(got.delta.get("deposited"), 20)

    def test_home_pitstop_skips_bag_toggle_without_verified_coords(self):
        world = _LazyHomeWorld()

        def deposit(snap=None, **kwargs):
            return _res(reason="入库", delta={"deposited": 0})

        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        reg = _Reg(
            warehouse_deposit=_FnSkill(deposit, "warehouse_deposit"),
            rest_home=_FnSkill(name="rest_home"),
        )
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip, reg,
            tap_fn=world.tap, coords=_coords_ok("btn_bag"),  # 缺 panel_close
            now_fn=lambda: 1000.0, night_poll_s=0.0, rest_poll_s=0.0,
            sweep_settle_s=0.0,
        )
        got = cb.home_pitstop(deposit_logs=True, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(world.taps, [])

    def test_runner_wakes_home_bag_once_per_home_stay(self):
        """主循环在 _think 前唤醒懒背包，但同一次家园停留只开合一次。"""
        world = _LazyHomeWorld()
        world.snap["inventory"] = {"log": 0, "axe": 1}
        sens = _Sens(world)
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hip, _Reg(),
            tap_fn=world.tap, coords=_coords_ok("btn_bag", "panel_close"),
            now_fn=lambda: 1000.0, night_poll_s=0.0, rest_poll_s=0.0,
            sweep_settle_s=0.0,
        )
        runner = run_brain.NervousRunner(
            sens, reflex_shield.ReflexShield(), hip, cb,
            cortex.Cortex(offline=True, api_key=""),
            hud_state_path=False, hud_events_path=False, escalation_path=False,
            max_cycles=3, max_stalls=2, unknown_retry_sleep_s=0,
            logger=lambda line: None,
        )
        runner.run()
        self.assertEqual(world.bag_opens, 1)
        self.assertEqual(len(world.taps), 2)

    def test_runner_rearms_home_bag_wake_after_leaving_home(self):
        class _Cb(object):
            def __init__(self):
                self.calls = []

            def _wake_home_bag(self, obs):
                self.calls.append(obs.get("scene_kind"))
                woke = dict(obs)
                woke["woke"] = len(self.calls)
                return woke

        cb = _Cb()
        runner = run_brain.NervousRunner(
            None, None, None, cb, None,
            hud_state_path=False, hud_events_path=False, escalation_path=False,
        )
        home = {"scene_kind": "home"}
        first = runner._maybe_wake_home_bag(home)
        second = runner._maybe_wake_home_bag(first)
        self.assertEqual(cb.calls, ["home"])
        self.assertEqual(second.get("woke"), 1)
        # 离开家园清零：下次回城才允许再唤醒一次。
        runner._maybe_wake_home_bag({"scene_kind": "sandbox"})
        third = runner._maybe_wake_home_bag(home)
        self.assertEqual(cb.calls, ["home", "home"])
        self.assertEqual(third.get("woke"), 2)


class WaitHomeLoadingSceneTests(unittest.TestCase):
    """回城加载后快读一直 unknown：靠一次单位读确认家园，不许死等 45 秒。

    实机：沙盒回城过加载帧（in_world=False）后，Perception._fast_scene 把
    _last_scene 清空、_saw_loading 置真，read_fast 之后永远返回 unknown，
    直到有人 read_nearby/read_full 认出家园单位才会提交 "home"。
    """

    def _patch_time(self):
        sleeps = []
        clock = {"t": 1000.0}

        def _sleep(sec):
            sleeps.append(sec)
            clock["t"] = clock["t"] + float(sec or 0.0)

        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        SP.time.sleep, SP.time.time = _sleep, lambda: clock["t"]
        return sleeps, clock, orig_sleep, orig_time

    def test_unknown_after_loading_confirms_home_by_nearby_read(self):
        sleeps, clock, orig_sleep, orig_time = self._patch_time()
        taps, fast, nearby, full = [], [], [], []
        try:
            def read_fast():
                fast.append(1)
                if len(fast) == 1:
                    return {"hp": 140, "in_world": False, "scene_kind": "unknown",
                            "position": [0.0, 0.0, 0.0]}
                return {"hp": 140, "in_world": True, "scene_kind": "unknown",
                        "position": [30.0, 0.0, 0.0]}

            def read_nearby():
                nearby.append(1)
                return {"hp": 140, "in_world": True, "scene_kind": "home",
                        "position": [30.0, 0.0, 0.0]}

            def read_full():
                # 单位读优先：全量读若被先调就会拿到沙盒、把这条路拖到超时。
                full.append(1)
                return {"hp": 140, "in_world": True, "scene_kind": "sandbox"}

            skill = SP.RecoverSkill(
                tap_fn=lambda x, y: taps.append((x, y)),
                coords=_coords_ok("btn_bag", "panel_close"),
                read_fast_fn=read_fast, read_nearby_fn=read_nearby,
                read_full_fn=read_full, settle_s=0.6,
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep, SP.time.time = orig_sleep, orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        # 加载帧 + 一帧 unknown 就确认，没走到 45 秒。
        self.assertEqual(len(fast), 2)
        self.assertEqual(nearby, [1])
        self.assertEqual(full, [])
        self.assertLess(clock["t"] - 1000.0, 45.0)
        # 确认到家后照常走 2.4s 淡入 + 开合背包唤醒懒加载。
        self.assertIn(2.4, sleeps)
        self.assertEqual(len(taps), 2)

    def test_unknown_after_loading_falls_back_to_full_read(self):
        sleeps, clock, orig_sleep, orig_time = self._patch_time()
        fast, full = [], []
        try:
            def read_fast():
                fast.append(1)
                if len(fast) == 1:
                    return {"hp": 140, "in_world": False, "scene_kind": "unknown",
                            "position": [0.0, 0.0, 0.0]}
                return {"hp": 140, "in_world": True, "scene_kind": "unknown",
                        "position": [0.0, 0.0, 0.0]}

            def read_full():
                full.append(1)
                return {"hp": 140, "scene_kind": "home",
                        "position": [0.0, 0.0, 0.0]}

            skill = SP.RecoverSkill(
                read_fast_fn=read_fast, read_full_fn=read_full, settle_s=0.6,
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep, SP.time.time = orig_sleep, orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(len(full), 1)
        self.assertLess(clock["t"] - 1000.0, 45.0)

    def test_sandbox_jump_with_sandbox_confirm_never_counts_as_home(self):
        """沙盒内只是跑了 >25 格还没切图：单位读仍写 sandbox，绝不能判到家。"""
        sleeps = []
        clock = {"t": 1000.0}

        def _sleep(sec):
            sleeps.append(sec)
            clock["t"] = clock["t"] + float(sec or 0.0)

        taps, nearby = [], []
        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        SP.time.sleep, SP.time.time = _sleep, lambda: clock["t"]
        try:
            def read_nearby():
                nearby.append(1)
                return {"hp": 140, "in_world": True, "scene_kind": "sandbox",
                        "position": [40.0, 0.0, 0.0]}

            skill = SP.RecoverSkill(
                tap_fn=lambda x, y: taps.append((x, y)),
                coords=_coords_ok("btn_bag", "panel_close"),
                read_fast_fn=lambda: {
                    "hp": 140, "in_world": True, "scene_kind": "sandbox",
                    "position": [40.0, 0.0, 0.0],
                },
                read_nearby_fn=read_nearby, settle_s=0.6,
            )
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep, SP.time.time = orig_sleep, orig_time
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "STUCK")
        self.assertIn("超时", got.reason)
        # 确认读真的被调过，只是每次都还是 sandbox。
        self.assertTrue(nearby)
        # 没误判到家：不走 2.4s 淡入，也不开合背包。
        self.assertNotIn(2.4, sleeps)
        self.assertEqual(taps, [])

    def test_legacy_stub_without_confirm_reads_keeps_moved_arrival(self):
        """旧离线 stub：无 scene_kind、无 nearby/full 读，仍按位移 >1 格确认。"""
        sleeps, clock, orig_sleep, orig_time = self._patch_time()
        taps = []
        try:
            skill = SP.RecoverSkill(
                tap_fn=lambda x, y: taps.append((x, y)),
                read_fast_fn=lambda: {
                    "hp": 140, "in_world": True, "position": [9.0, 0.0, 9.0],
                },
            )
            self.assertIsNone(skill.read_nearby_fn)
            self.assertIsNone(skill.read_full_fn)
            self.assertEqual(skill._confirm_read(), {})
            got = skill._wait_home([0.0, 0.0, 0.0], clock["t"])
        finally:
            SP.time.sleep, SP.time.time = orig_sleep, orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        # 没注入坐标表 -> 不盲点背包，但到达确认和老的位移逻辑一致。
        self.assertEqual(taps, [])
        self.assertIn(2.4, sleeps)


class EscapeHomeRetryTapTests(unittest.TestCase):
    """顶栏「回家」首击被系统手势区吞掉时，_wait_home 必须自己补点，不许干等 45 秒。

    实机缺陷：btn_home_top 旧落点 (1910, 42) 落在 Android 横屏顶部 <48px 手势拦截区，
    input swipe 被吞 → 「是否确认离开世界？」不弹 → 沙盒原地发呆 45 秒被猎犬/树精打死。
    """

    def _patch_time(self):
        sleeps = []
        clock = {"t": 1000.0}

        def _sleep(sec):
            sleeps.append(sec)
            clock["t"] = clock["t"] + float(sec or 0.0)

        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        SP.time.sleep, SP.time.time = _sleep, lambda: clock["t"]
        return sleeps, clock, orig_sleep, orig_time

    def test_missed_first_tap_retaps_ok_home_ok_and_returns_home(self):
        sleeps, clock, orig_sleep, orig_time = self._patch_time()
        taps = []
        sandbox = {
            "hp": 140, "in_world": True, "scene_kind": "sandbox",
            "position": [0.0, 0.0, 0.0],
        }

        def read_fast():
            # 补点齐（首击 2 下 + 补点 3 下）之前都算弹窗没出、人还在沙盒。
            if len(taps) >= 5:
                return {
                    "hp": 140, "in_world": True, "scene_kind": "home",
                    "position": [8.0, 0.0, 8.0],
                }
            return dict(sandbox)

        try:
            skill = SP.RecoverSkill(
                tap_fn=lambda x, y: taps.append((x, y)),
                read_fast_fn=read_fast, settle_s=1.0,
            )
            got = skill.escape_home(
                snap={"scene_kind": "sandbox", "position": [0.0, 0.0, 0.0]},
            )
        finally:
            SP.time.sleep, SP.time.time = orig_sleep, orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        # 无 coords 兜底默认也必须是图标中心 (1910, 60) + 弹窗确定 (1426, 610)。
        self.assertEqual(taps[:2], [(1910, 60), (1426, 610)])
        # poll_i==3 补一拍：先补确定、再补回家、再补确定，正好 3 下。
        self.assertEqual(taps[2:], [(1426, 610), (1910, 60), (1426, 610)])
        self.assertEqual(len(taps), 5)
        # 补点节奏：先 0.4s 让上一拍弹窗就绪，再等满 settle 后补确定。
        self.assertIn(0.4, sleeps)
        self.assertIn(1.0, sleeps)
        self.assertIn(2.4, sleeps)  # 确认到家后照常等家园淡入
        self.assertLess(clock["t"] - 1000.0, 45.0)

    def test_saw_loading_skips_retap(self):
        sleeps, clock, orig_sleep, orig_time = self._patch_time()
        taps, reads = [], []

        def read_fast():
            reads.append(1)
            if len(reads) == 1:
                return {
                    "hp": 140, "in_world": True, "scene_kind": "sandbox",
                    "position": [0.0, 0.0, 0.0],
                }
            if len(reads) == 2:
                # 这一下其实点中了，已经在切图加载。
                return {
                    "hp": 140, "in_world": False, "scene_kind": "unknown",
                    "position": [0.0, 0.0, 0.0],
                }
            if len(reads) <= 3:
                return {
                    "hp": 140, "in_world": True, "scene_kind": "sandbox",
                    "position": [0.0, 0.0, 0.0],
                }
            return {
                "hp": 140, "in_world": True, "scene_kind": "home",
                "position": [8.0, 0.0, 8.0],
            }

        try:
            skill = SP.RecoverSkill(
                tap_fn=lambda x, y: taps.append((x, y)),
                read_fast_fn=read_fast, settle_s=1.0,
            )
            got = skill._wait_home(
                [0.0, 0.0, 0.0], clock["t"],
                home_xy=(1910, 60), ok_xy=(1426, 610),
            )
        finally:
            SP.time.sleep, SP.time.time = orig_sleep, orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        # 已经见过加载帧（saw_loading=True）：哪怕正好到 poll_i==3 也不误补点 home。
        self.assertEqual(taps, [])
        self.assertEqual(sleeps[:2], [2.0, 2.0])
        self.assertNotIn(0.4, sleeps)


class HomeButtonTopCoordTests(unittest.TestCase):
    """顶栏「回家」落点必须在 Android 横屏顶部手势区之下，否则真机点击被吞。"""

    def test_btn_home_top_sits_below_gesture_strip(self):
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "config", "coords.json",
        )
        with open(path, encoding="utf-8") as handle:
            table = json.load(handle)
        row = table["btn_home_top"]
        self.assertTrue(row["verified"])
        # 基准 2400×1080：yf*1080 必须 >= 52，避开顶部 <48px 系统手势区。
        self.assertGreaterEqual(round(row["yf"] * 1080), 52)
        self.assertEqual(round(row["xf"] * 2400), 1910)
        self.assertEqual(round(row["yf"] * 1080), 60)


class SandboxBagWakeupTests(unittest.TestCase):
    """进沙盒后主背包也是懒加载：确认进沙盒后再开合一次背包唤醒 slot 0..9。"""

    def test_enter_sandbox_wakes_lazy_bag_after_confirm(self):
        taps, sleeps = [], []
        orig_sleep, orig_time = SP.time.sleep, SP.time.time
        clock = {"t": 1000.0}

        def _sleep(sec):
            sleeps.append(sec)
            clock["t"] = clock["t"] + float(sec or 0.0)

        SP.time.sleep = _sleep
        SP.time.time = lambda: clock["t"]
        try:
            n = {"fast": 0}

            def read_fast():
                n["fast"] += 1
                if n["fast"] == 1:
                    return {
                        "scene_kind": "home", "zone_id": 7,
                        "position": [0.0, 0.0, 0.0], "in_world": True,
                    }
                # 沙盒和家园同 zone：靠 scene_kind 直接确认，同回城一样还要唤醒背包。
                return {
                    "scene_kind": "sandbox", "zone_id": 7,
                    "position": [4.0, 0.0, 9.0], "in_world": True,
                }

            skill = SP.EnterSandboxSkill(
                run_fn=lambda name: None,
                tap_fn=lambda x, y: taps.append((x, y)),
                coords={
                    "sandbox_bell": {"x": 1, "y": 2, "verified": True},
                    "btn_bag": {"x": 900, "y": 60, "verified": True},
                    "panel_close": {"x": 2330, "y": 60, "verified": True},
                },
                read_fast_fn=read_fast,
                read_full_fn=lambda: {"scene_kind": "sandbox", "zone_id": 7},
                settle_s=0.6,
            )
            got = skill.execute(
                snap={"scene_kind": "home", "position": [0.0, 0.0, 0.0]},
            )
        finally:
            SP.time.sleep = orig_sleep
            SP.time.time = orig_time
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta, {"entered_sandbox": 1})
        # 淡入先等 1.5s，再开、等 0.8s、关、等 0.4s，与 _wait_home 同款节奏。
        self.assertIn(1.5, sleeps)
        self.assertIn(0.8, sleeps)
        self.assertIn(0.4, sleeps)
        # 开合一次背包：先 btn_bag 再 panel_close，不能只开不关。
        bag_close = [t for t in taps if t in ((900, 60), (2330, 60))]
        self.assertEqual(bag_close, [(900, 60), (2330, 60)])


class _LazyHomeWorld(object):
    """家园背包懒加载：第一次只读到装备格，开合一次后才吐出主背包那 9 格。"""

    def __init__(self):
        self.snap = {
            "scene_kind": "home",
            "in_world": True,
            "hp": 150, "hunger": 160, "sanity": 150,
            "position": [0.0, 0.0, 0.0],
            "time_phase": None, "clock": None, "panel": None,
            "hostiles": [], "nearby": [], "choppable_trees": [],
            "bag_free_slots": 8,
            "equipped": {"prefab": "axe", "dur": 60},
            "inventory": {"log": 20, "axe": 1},
            "warehouse": {"log": 32},
            "inventory_items": [
                {"prefab": "axe", "num": 1, "slot": 0, "bag_type": 3, "equip_slot": 1},
            ],
        }
        self.taps = []
        self.bag_opens = 0

    def tap(self, x, y):
        self.taps.append((x, y))
        if len(self.taps) % 2 == 1:
            self.bag_opens += 1
            self.snap["inventory_items"] = [
                {"prefab": "log", "num": 20, "slot": 0, "bag_type": 1},
                {"prefab": "axe", "num": 1, "slot": 0, "bag_type": 3, "equip_slot": 1},
            ]

    def observe(self, force=False, **kwargs):
        return self.snap

    def read_fast(self):
        return {
            "scene_kind": "home", "hp": 150, "in_world": True,
            "position": [0.0, 0.0, 0.0],
            "equipped": self.snap.get("equipped"),
        }

    def invalidate(self):
        return None


class CraftPanelCleanupTests(unittest.TestCase):
    """造失败/造成功都要收面板；家园造装要补读懒刷新背包、算仓库原木。"""

    def test_failed_craft_still_closes_residual_craft_panel(self):
        taps = []

        def fail(item, snap=None, **kwargs):
            return {"ok": False, "code": "NO_TOOL", "reason": "面板卡住",
                    "next_panel": "craft"}

        skill = SP.CraftNamedSkill(
            "craft_axe", "axe", craft_fn=fail,
            tap_fn=lambda x, y: taps.append((x, y)),
            coords=_coords_ok("panel_close"),
        )
        got = skill.execute(snap={})
        self.assertFalse(got.ok)
        self.assertIsNone(got.next_panel)
        self.assertEqual(len(taps), 1)

        # 离线无 tap_fn 时安全跳过，不留下半关状态。
        offline = SP.CraftNamedSkill(
            "craft_axe", "axe", craft_fn=fail, coords=_coords_ok("panel_close"),
        ).execute(snap={})
        self.assertFalse(offline.ok)
        self.assertEqual(offline.next_panel, "craft")

    def test_successful_craft_also_closes_craft_panel(self):
        taps = []

        def ok(item, snap=None, **kwargs):
            return {"ok": True, "code": "OK", "reason": "造好了", "next_panel": "craft"}

        skill = SP.CraftNamedSkill(
            "craft_axe", "axe", craft_fn=ok,
            tap_fn=lambda x, y: taps.append((x, y)),
            coords=_coords_ok("panel_close"),
        )
        got = skill.execute(snap={})
        self.assertTrue(got.ok, got)
        self.assertIsNone(got.next_panel)
        self.assertEqual(len(taps), 1)

    def test_home_craft_spear_refreshes_lazy_bag_and_recounts(self):
        taps = []
        reads = {"n": 0}

        def read_full():
            reads["n"] += 1
            if reads["n"] == 1:
                # 造完但 CInventory.itemLst 还没刷新：读回还是旧包。
                return {"inventory": {"twigs": 0, "cutgrass": 0}, "inventory_items": []}
            return {
                "inventory": {"spear": 1, "twigs": 0},
                "inventory_items": [
                    {"prefab": "spear", "num": 1, "slot": 0, "bag_type": 1},
                ],
            }

        def craft(item, snap=None, **kwargs):
            return {"ok": True, "code": "OK", "reason": "造 %s" % item}

        snap = {
            "scene_kind": "home",
            "inventory": {"twigs": 2, "cutgrass": 3, "flint": 1},
            "inventory_items": [],
        }
        skill = SP.CraftNamedSkill(
            "craft_spear", "spear", craft_fn=craft,
            tap_fn=lambda x, y: taps.append((x, y)),
            coords=_coords_ok("btn_bag", "panel_close"),
            read_full_fn=read_full,
        )
        got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta.get("spear"), 1)
        self.assertEqual(reads["n"], 2)
        self.assertEqual(len(taps), 2)   # 开合一次背包

    def test_sandbox_craft_axe_refreshes_lazy_bag_and_recounts(self):
        """沙盒现场造斧也落懒槽：开合一次背包后必须确认成功，不能误报 NO_TOOL。"""
        taps = []
        reads = {"n": 0}

        def read_full():
            reads["n"] += 1
            if reads["n"] == 1:
                return {"inventory": {"twigs": 1, "flint": 1}, "inventory_items": []}
            return {
                "inventory": {"axe": 1, "twigs": 1},
                "inventory_items": [
                    {"prefab": "axe", "num": 1, "slot": 0, "bag_type": 1},
                ],
            }

        def craft(item, snap=None, **kwargs):
            return {"ok": True, "code": "OK", "reason": "造 %s" % item}

        snap = {
            "scene_kind": "sandbox",
            "inventory": {"twigs": 2, "flint": 2},
            "inventory_items": [],
        }
        skill = SP.CraftNamedSkill(
            "craft_axe", "axe", craft_fn=craft,
            tap_fn=lambda x, y: taps.append((x, y)),
            coords=_coords_ok("btn_bag", "panel_close"),
            read_full_fn=read_full,
        )
        got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta.get("axe"), 1)
        self.assertEqual(reads["n"], 2)
        self.assertEqual(len(taps), 2)   # 沙盒也要开合一次背包

    def test_home_armorwood_counts_warehouse_logs(self):
        made = []

        def craft(item, snap=None, **kwargs):
            made.append(item)
            return {"ok": True, "code": "OK", "reason": "造 %s" % item}

        home = {
            "scene_kind": "home",
            "inventory": {"log": 0, "cutgrass": 6},
            "warehouse": {"log": 32},
        }
        got = SP.CraftNamedSkill(
            "craft_armorwood", "armorwood", craft_fn=craft,
        ).execute(snap=home)
        self.assertTrue(got.ok, got)
        self.assertEqual(made, ["armorwood"])

        # 沙盒没有仓库可拉：仍按随身原木拦，不能凭仓库余量开面板。
        bare = {
            "scene_kind": "sandbox",
            "inventory": {"log": 0, "cutgrass": 6},
            "warehouse": {"log": 32},
        }
        got2 = SP.CraftNamedSkill(
            "craft_armorwood", "armorwood", craft_fn=craft,
        ).execute(snap=bare)
        self.assertFalse(got2.ok)
        self.assertEqual(got2.code, "NO_MATERIAL")
        self.assertEqual(made, ["armorwood"])

    def test_fight_gear_is_protected_from_deposit_and_cleanup(self):
        for prefab in ("spear", "armorwood", "armorgrass"):
            self.assertIn(prefab, SP.PROTECTED_PREFABS)
            self.assertIn(prefab, waterline.RESERVE_PROTECTED)
            self.assertTrue(waterline.is_protected(prefab))
            self.assertFalse(SP._is_junk(prefab))

    def test_spear_and_armorwood_craft_tables(self):
        self.assertEqual(
            SP._craft_path("spear", "home"),
            ("craft_tab_gear", "craft_cat_war", "craft_slot_spear"),
        )
        self.assertEqual(
            SP._craft_path("spear", "sandbox"),
            ("craft_tab_gear_sandbox", "craft_cat_war", "craft_slot_spear"),
        )
        self.assertEqual(
            SP._craft_path("armorwood", None),
            ("craft_tab_gear", "craft_cat_armor", "craft_slot_armorwood"),
        )
        self.assertEqual(
            SP._craft_path("armorwood", "sandbox"),
            ("craft_tab_gear_sandbox", "craft_cat_armor", "craft_slot_armorwood"),
        )
        self.assertEqual(SP.CRAFT_RECIPES["spear"],
                         {"twigs": 2, "cutgrass": 3, "flint": 1})
        self.assertEqual(SP.CRAFT_RECIPES["armorwood"],
                         {"log": 8, "cutgrass": 6})
        self.assertEqual(SP._CRAFT_CN["spear"], "长矛")
        self.assertEqual(SP._CRAFT_CN["armorwood"], "木甲")
        self.assertIn("armorwood", [p for p in SP.BODY_ARMOR_PREFABS])

    def test_craft_gear_accepts_spear_and_armorwood_and_wears_wood_armor(self):
        world = _World(_home())
        equip = _FnSkill(name="equip")
        craft = _FnSkill(lambda snap=None, **kwargs: _res(reason="造"), "craft")
        cb, _hip = _cb(world, {"craft_armorwood": craft, "craft_spear": craft,
                               "equip": equip})
        self.assertIn("spear", muscle_memory._CRAFTABLE)
        self.assertIn("armorwood", muscle_memory._CRAFTABLE)
        world.snap["inventory"]["armorwood"] = 1
        got = cb.craft_gear(["armorwood"])
        self.assertTrue(got.ok, got)
        self.assertTrue(equip.calls)
        self.assertEqual(equip.calls[0][1].get("prefab"), "armorwood")


class WearBodyArmorTests(unittest.TestCase):
    """补穿木甲：身上已穿着（任意耐久）就不换，空身体才把背包那件穿上。

    真机背包备份也带 equip_slot=2、bag_type=1，判「包里有甲」只能看 bag_type，
    不能按 equip_slot==2 过滤；46% 残甲也不提前换穿，打碎后游戏自动换备份。
    """

    def _home_with_armor(self, worn_dur, bag_dur):
        snap = _home()
        snap["body_armor"] = {"prefab": "armorwood", "dur": worn_dur,
                              "left": worn_dur, "equip_slot": 2, "bag_type": 3}
        # 身上这件也会出现在装备栏明细里（真机全量读的口径）。
        snap["equipped_items"] = [dict(snap["body_armor"])]
        snap["inventory_items"] = [
            {"prefab": "armorwood", "num": 1, "dur": bag_dur, "left": bag_dur,
             "bag_type": 1, "slot": 3},
        ]
        if bag_dur is not None and bag_dur >= 50:
            snap["inventory"] = dict(snap["inventory"], armorwood=1)
        return snap

    def test_worn_46_with_bag_spare_does_not_swap(self):
        """46% 残甲 + 背包 100% 备份：不换穿，打碎后游戏会自动换上备份。"""
        world = _World(self._home_with_armor(46, 100))
        equip = _FnSkill(name="equip")
        cb, _hip = _cb(world, {"equip": equip})
        self.assertFalse(cb._wear_body_armor(world.snap))
        self.assertEqual(equip.calls, [])

    def test_worn_80_skips_equip(self):
        world = _World(self._home_with_armor(80, 100))
        equip = _FnSkill(name="equip")
        cb, _hip = _cb(world, {"equip": equip})
        self.assertFalse(cb._wear_body_armor(world.snap))
        self.assertEqual(equip.calls, [])

    def test_worn_dur_unknown_keeps_old_skip_behavior(self):
        """旧快照只写 prefab 不写耐久：身上有甲就不重穿。"""
        snap = _home(inventory=dict(_home()["inventory"], armorwood=1))
        snap["body_armor"] = {"prefab": "armorwood"}
        world = _World(snap)
        equip = _FnSkill(name="equip")
        cb, _hip = _cb(world, {"equip": equip})
        self.assertFalse(cb._wear_body_armor(world.snap))
        self.assertEqual(equip.calls, [])

    def test_worn_46_without_bag_spare_does_not_equip(self):
        snap = self._home_with_armor(46, 46)
        snap["inventory_items"] = []
        world = _World(snap)
        equip = _FnSkill(name="equip")
        cb, _hip = _cb(world, {"equip": equip})
        self.assertFalse(cb._wear_body_armor(world.snap))
        self.assertEqual(equip.calls, [])

    def test_no_worn_equips_bag_spare(self):
        """空身体 + 背包 1 件（真机 bag_type=1 / equip_slot=2）→ 正常穿上。"""
        snap = _home()
        snap["inventory"] = dict(snap["inventory"], armorwood=1)
        snap["inventory_items"] = [
            {"prefab": "armorwood", "left": 100, "bag_type": 1, "slot": 0,
             "equip_slot": 2, "item_obj_id": 226},
        ]
        world = _World(snap)
        equip = _FnSkill(name="equip")
        cb, _hip = _cb(world, {"equip": equip})
        self.assertTrue(cb._wear_body_armor(world.snap))
        self.assertEqual(len(equip.calls), 1)
        self.assertEqual(equip.calls[0][1].get("prefab"), "armorwood")


class WoodcutMaxBatchesWiringTests(unittest.TestCase):
    """真机 turbo 砍树：7 批透传，离线默认仍是 5 批。"""

    def test_registry_passes_max_batches_through(self):
        self.assertEqual(SP.build_registry(max_batches=7).get(
            "woodcut").max_batches, 7)
        self.assertEqual(SP.build_registry().get("woodcut").max_batches, 5)

    def test_live_stack_uses_seven_batches(self):
        src = inspect.getsource(run_brain.build_live_stack)
        self.assertIn("max_batches=7", src)


class FightCoordsTests(unittest.TestCase):
    def test_new_fight_coords_verified_and_shop_slot_still_false(self):
        import actions
        coords = actions.Coords()
        for key in ("craft_tab_gear_sandbox", "craft_cat_war", "craft_cat_armor",
                    "craft_slot_spear", "craft_slot_armorwood", "btn_attack"):
            self.assertTrue(coords.verified(key), key)
        self.assertFalse(coords.verified("craft_slot_6"))
        self.assertEqual(coords.get("btn_attack"), (2107, 693))
        self.assertEqual(coords.get("craft_slot_spear"), (1660, 108))
        self.assertEqual(coords.get("craft_slot_armorwood"), (1660, 108))
        self.assertEqual(coords.get("craft_cat_war"), (2070, 396))
        self.assertEqual(coords.get("craft_cat_armor"), (2070, 756))
        self.assertEqual(coords.get("craft_tab_gear_sandbox"), (2235, 353))
        self.assertEqual(SP.ATTACK_BTN, (2107, 693))


class HomePlaceCoordsTests(unittest.TestCase):
    """家园建筑放置态浮动 ✓/X 已实机验证；craft_slot_6 仍永久禁用。"""

    def test_home_place_keys_verified_and_map_to_pixels(self):
        import actions
        coords = actions.Coords()
        self.assertTrue(coords.verified("btn_home_place_confirm"))
        self.assertTrue(coords.verified("btn_home_place_cancel"))
        self.assertEqual(coords.get("btn_home_place_confirm"), (1244, 786))
        self.assertEqual(coords.get("btn_home_place_cancel"), (1101, 793))
        self.assertFalse(coords.verified("craft_slot_6"))

    def test_bag_menu_drop_key_verified(self):
        """丢弃按钮 (2004,365)：2026-12-11 家园实机连丢 14 根火把验证。"""
        import actions
        coords = actions.Coords()
        self.assertTrue(coords.verified("bag_menu_drop"))
        self.assertEqual(coords.get("bag_menu_drop"), (2004, 365))
        # 装备按钮仍在上方第一颗，两颗不能串。
        self.assertEqual(coords.get("bag_menu_equip"), (2005, 61))
        self.assertFalse(coords.verified("craft_slot_6"))


class LiveStackWiringTests(unittest.TestCase):
    """真机装配的两条接线不能掉：攻击键坐标要进脊髓，轮盘快查要进清怪技能。"""

    def test_live_stack_wires_attack_coords_and_clock(self):
        src = inspect.getsource(run_brain.build_live_stack)
        self.assertIn("ReflexShield(can_eat=False, coords=coords)", src)
        self.assertIn("clock_fn=sens.check_clock_only", src)
        self.assertIn("swing_sleep=0.30", src)
        self.assertIn('"spear": "长矛"', src)
        self.assertIn('"armorwood": "木甲"', src)
        self.assertIn("spear", run_brain._BAG_KEYS)
        self.assertIn("armorwood", run_brain._BAG_KEYS)

    def test_registry_forwards_fight_clock_and_default_swing_sleep(self):
        calls = []
        reg = SP.build_registry(clock_fn=lambda: calls.append(1))
        skill = reg.get("fight_hostile")
        self.assertIsNotNone(skill)
        self.assertEqual(skill.swing_sleep, 0.0)
        skill.clock_fn()
        self.assertEqual(calls, [1])


class _GsStub(object):
    def __init__(self, snap):
        self.snap = snap

    def read_states(self, allow_discover=False, units=False, inventory=False):
        return dict(self.snap)


class BodyArmorPerceptionTests(unittest.TestCase):
    """身体护甲槽（equip_slot=2）：内存拆包 + 感知三档读都要透传。"""

    def test_split_bag_items_extracts_body_armor(self):
        import gamestate_fast as GS
        rows = [
            {"obj": 1, "bag_key": 3, "bag_type": 3, "prefab": "armorwood",
             "num": 1, "left": 88, "slot": 0, "equip_slot": 2,
             "item_obj_id": 11, "index": 1},
            {"obj": 2, "bag_key": 3, "bag_type": 3, "prefab": "axe",
             "num": 1, "left": 56, "slot": 1, "equip_slot": 1,
             "item_obj_id": 12, "index": 2},
            {"obj": 3, "bag_key": 1, "bag_type": 1, "prefab": "log",
             "num": 20, "slot": 2, "left": 0, "index": 3},
        ]
        got = GS.split_bag_items(rows)
        self.assertEqual(GS.BODY_EQUIP_SLOT, 2)
        self.assertEqual(got["equipped"]["prefab"], "axe")
        self.assertEqual(got["body_armor"]["prefab"], "armorwood")
        self.assertEqual(got["body_armor"]["equip_slot"], GS.BODY_EQUIP_SLOT)
        self.assertEqual(got["body_armor"]["dur"], 88)
        self.assertEqual(got["body_armor"]["item_obj_id"], 11)
        self.assertEqual(got["count"].get("log"), 20)

        bare = GS.split_bag_items([rows[1]])
        self.assertIsNone(bare["body_armor"])
        self.assertEqual(bare["equipped"]["prefab"], "axe")

    def test_apply_bag_read_passes_body_armor(self):
        import gamestate_fast as GS
        out = {}
        GS._apply_bag_read(out, {"body_armor": {"prefab": "armorwood"}}, full=False)
        self.assertEqual(out["body_armor"]["prefab"], "armorwood")

    def test_perception_passes_body_armor_through_all_reads(self):
        import perception as PERC
        body = {"prefab": "armorwood", "dur": 88, "equip_slot": 2}
        st = {
            "scene_kind": "sandbox", "in_world": True,
            "health": 140, "hunger": 160, "sanity": 140,
            "position": [0.0, 0.0, 0.0],
            "equipped": {"prefab": "spear", "dur": 60},
            "equipped_items": [
                {"prefab": "spear", "equip_slot": 1},
                {"prefab": "armorwood", "equip_slot": 2},
            ],
            "body_armor": body,
            "inventory": {"spear": 1, "armorwood": 1},
            "inventory_items": [{"prefab": "spear", "num": 1, "slot": 0, "bag_type": 1}],
            "nearby": [], "time_phase": "day",
        }
        perc = PERC.Perception(gs_mod=_GsStub(st))
        self.assertEqual(perc.read_fast().get("body_armor"), body)
        self.assertEqual(perc.read_inventory().get("body_armor"), body)
        full = perc.read_full(force=True)
        self.assertEqual(full.get("body_armor"), body)
        self.assertEqual(waterline.carried_count(full, "armorwood"), 1)

        # 内存只给装备栏明细时也要能从 equip_slot==2 提出来。
        st2 = dict(st)
        st2.pop("body_armor")
        st2.pop("inventory")
        perc2 = PERC.Perception(gs_mod=_GsStub(st2))
        fast2 = perc2.read_fast()
        self.assertEqual((fast2.get("body_armor") or {}).get("prefab"), "armorwood")
        self.assertEqual(perc2.read_inventory()["body_armor"]["prefab"], "armorwood")

    def test_waterline_counts_worn_armor_as_carried(self):
        snap = {
            "inventory": {},
            "equipped": {"prefab": "spear", "dur": 60},
            "body_armor": {"prefab": "armorwood", "equip_slot": 2},
        }
        self.assertEqual(waterline.carried_count(snap, "armorwood"), 1)
        self.assertEqual(waterline.carried_count(snap, "spear"), 1)
        # 衣服只在装备栏明细里也要算。
        rows_only = {"equipped_items": [{"prefab": "armorgrass", "equip_slot": 2}]}
        self.assertEqual(waterline.carried_count(rows_only, "armorgrass"), 1)
        # 没有这件就是 0，别凭空加。
        self.assertEqual(waterline.carried_count(snap, "armorgrass"), 0)


class BodyArmorEquipTests(unittest.TestCase):
    def test_equip_armorwood_verifies_body_slot(self):
        taps = []
        fast = {"scene_kind": "sandbox", "hp": 140}   # 真机快读不扫背包/装备
        inv = {
            "equipped": {"prefab": "axe"},
            "equipped_items": [
                {"prefab": "axe", "equip_slot": 1},
                {"prefab": "armorwood", "equip_slot": 2, "dur": 90},
            ],
            "body_armor": {"prefab": "armorwood", "equip_slot": 2, "dur": 90},
        }
        skill = SP.EquipSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            read_fast_fn=lambda: dict(fast),
            read_inv_fn=lambda: dict(inv),
            coords=_coords_ok("btn_bag", "bag_menu_equip", "panel_close"),
            settle_s=0.0,
        )
        snap = {
            "scene_kind": "sandbox",
            "inventory": {"armorwood": 1},
            "inventory_items": [{"prefab": "armorwood", "num": 1, "slot": 0}],
            "equipped": {"prefab": "axe"},
        }
        got = skill.execute("armorwood", snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta.get("via"), "body")
        self.assertEqual(got.delta.get("equipped"), "armorwood")
        self.assertTrue(taps)

    def test_equip_armorwood_already_worn_short_circuits(self):
        got = SP.EquipSkill().execute(
            "armorwood", snap={"body_armor": {"prefab": "armorwood", "equip_slot": 2}},
        )
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta.get("via"), "body")

    def test_equip_armorwood_falls_back_past_empty_fast_body_armor(self):
        """真机快读的 body_armor 恒为 None（键在、值是空），不能据此早退。"""
        taps = []
        skill = SP.EquipSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            read_fast_fn=lambda: {"body_armor": None, "equipped": "axe"},
            read_inv_fn=lambda: {"body_armor": {"prefab": "armorwood",
                                                "equip_slot": 2, "dur": 100}},
            coords=_coords_ok("btn_bag", "bag_menu_equip", "panel_close"),
            settle_s=0.0,
        )
        snap = {
            "body_armor": None,
            "inventory": {"armorwood": 1},
            "inventory_items": [{"prefab": "armorwood", "num": 1, "slot": 0}],
        }
        got = skill.execute("armorwood", snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta.get("via"), "body")
        self.assertEqual(got.delta.get("dur"), 100)
        self.assertTrue(taps)

    def test_equip_armorwood_wrong_body_slot_reports_unverified(self):
        skill = SP.EquipSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {
                "body_armor": {"prefab": "armorgrass", "equip_slot": 2},
                "equipped": "axe",
            },
            coords=_coords_ok("btn_bag", "bag_menu_equip", "panel_close"),
            settle_s=0.0,
        )
        snap = {
            "inventory": {"armorwood": 1},
            "inventory_items": [{"prefab": "armorwood", "num": 1, "slot": 0}],
        }
        got = skill.execute("armorwood", snap=snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "EQUIP_UNVERIFIED")
        self.assertIn("armorgrass", got.reason)

    def test_equip_armorwood_without_body_read_reports_unverified(self):
        skill = SP.EquipSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"equipped": None},
            coords=_coords_ok("btn_bag", "bag_menu_equip", "panel_close"),
            settle_s=0.0,
        )
        snap = {
            "inventory": {"armorwood": 1},
            "inventory_items": [{"prefab": "armorwood", "num": 1, "slot": 0}],
        }
        got = skill.execute("armorwood", snap=snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "EQUIP_UNVERIFIED")
        self.assertIn("body_armor", got.reason)


def _fight_obs(**over):
    snap = {
        "scene_kind": "sandbox",
        "time_phase": "day",
        "hp": 140, "hunger": 160, "sanity": 140,
        "position": [0.0, 0.0, 0.0],
        "panel": None,
        "hostiles": [{"id": 1, "prefab": "hound", "dist": 10.0, "x": 8.0, "z": 6.0}],
        "nearby": [],
        "inventory": {"spear": 1, "cutgrass": 12, "twigs": 12, "flint": 6, "torch": 1},
        "equipped": {"prefab": "spear", "dur": 80},
        "equipped_items": [
            {"prefab": "spear", "equip_slot": 1},
            {"prefab": "armorwood", "equip_slot": 2},
        ],
        "body_armor": {"prefab": "armorwood", "dur": 90, "equip_slot": 2},
        "bag_free_slots": 8,
    }
    snap.update(over)
    return snap


class FightHostileReflexTests(unittest.TestCase):
    """R0 五重安全门槛：全过才打，缺一条一律回家。"""

    def setUp(self):
        self.shield = reflex_shield.ReflexShield()

    def test_constants(self):
        self.assertEqual(reflex_shield.FIGHT_HP_MIN, 85)
        self.assertEqual(reflex_shield.FIGHT_HOSTILE_RADIUS, 12.0)
        self.assertEqual(reflex_shield.FIGHT_MAX_HOSTILES, 2)
        self.assertEqual(reflex_shield._ARMOR_PREFABS, ("armorwood", "armorgrass"))
        self.assertEqual(reflex_shield._FIGHT_PHASES, ("day", "dusk"))

    def test_only_hound_family_may_fight_back(self):
        """自卫反杀只给猎犬系。白天/黄昏、满装 1~2 只猎犬才打，其它一律躲。"""
        fight_cases = [
            ("hound", [{"id": 1, "prefab": "hound", "dist": 10.0, "x": 8.0, "z": 6.0}]),
            # 猎犬预警线是 12 格：两只狗都算进战场。
            ("hound_pair", [
                {"id": 1, "prefab": "firehound_build", "dist": 7.5, "x": 6.0, "z": 4.0},
                {"id": 2, "prefab": "icehound", "dist": 11.0, "x": 9.0, "z": 6.0},
            ]),
        ]
        for name, hostiles in fight_cases:
            act = self.shield.evaluate(_fight_obs(hostiles=list(hostiles)))
            self.assertIsNotNone(act, name)
            self.assertEqual(act.rule_id, "R0", name)
            self.assertEqual(act.action, "fight_hostile", name)
            self.assertEqual(act.params.get("count"), len(hostiles), name)
            self.assertEqual(len(act.params.get("targets") or []), len(hostiles), name)
            self.assertIn("自卫反杀", act.reason, name)
            self.assertEqual(len(act.params.get("threat_pos") or []), 3, name)

        # 平时躲怪不打：树精/蜘蛛/角蛙一律只躲不打（新策略，旧断言是反的）。
        avoid_cases = [
            ("leif", [{"id": 1, "prefab": "leif", "dist": 6.0, "x": 5.0, "z": 3.0}]),
            # 黑夜营火续砍偷袭的树精守卫：满血满装也绝不 fight_hostile。
            ("leif_lumpy_build", [{"id": 9, "prefab": "leif_lumpy_build",
                                   "dist": 4.0, "x": 3.0, "z": 2.0}]),
            ("treeguard", [{"id": 1, "prefab": "treeguard_build", "dist": 6.0,
                            "x": 5.0, "z": 3.0}]),
            ("frog", [{"id": 1, "prefab": "FROG_BUILD", "dist": 4.0,
                       "x": 3.0, "z": 2.0}]),
            ("spider", [{"id": 1, "prefab": "spider", "dist": 7.5,
                         "x": 6.0, "z": 4.0}]),
            ("spider_warrior", [{"id": 1, "prefab": "spider_warrior_build", "dist": 7.0,
                                 "x": 5.0, "z": 5.0}]),
        ]
        for name, hostiles in avoid_cases:
            act = self.shield.evaluate(_fight_obs(hostiles=list(hostiles)))
            self.assertIsNotNone(act, name)
            self.assertEqual(act.rule_id, "R0", name)
            self.assertEqual(act.action, "escape_home", name)

        dusk = self.shield.evaluate(_fight_obs(
            time_phase="dusk",
            hostiles=[{"id": 1, "prefab": "hound", "dist": 11.5, "x": 8.0, "z": 6.0}],
        ))
        self.assertEqual(dusk.action, "fight_hostile")
        via_clock = self.shield.evaluate(_fight_obs(
            time_phase=None, clock={"phase": "dusk", "deg_to_night": 40.0},
        ))
        self.assertEqual(via_clock.action, "fight_hostile")

    def test_hostile_outside_radius_never_fights(self):
        act = self.shield.evaluate(_fight_obs(
            hostiles=[{"id": 1, "prefab": "hound", "dist": 13.0, "x": 12.0, "z": 6.0}],
        ))
        # 13 格不算贴脸、也不算战场，R0 不触发；既不打也不撤。
        self.assertIsNone(act)

    def test_every_gate_failure_falls_back_to_escape_home(self):
        cases = {
            "three_hounds": dict(hostiles=[
                {"id": i, "prefab": "hound", "dist": 9.0} for i in (1, 2, 3)
            ]),
            "boss": dict(hostiles=[{"id": 1, "prefab": "dragonfly", "dist": 6.0}]),
            "treeguard": dict(hostiles=[{"id": 1, "prefab": "treeguard", "dist": 6.0}]),
            "tentacle": dict(hostiles=[{"id": 1, "prefab": "tentacle", "dist": 6.0}]),
            "shadow": dict(hostiles=[{"id": 1, "prefab": "crawlinghorror", "dist": 6.0}]),
            "no_spear": dict(
                inventory={"cutgrass": 12, "torch": 1},
                equipped={"prefab": "axe"},
                equipped_items=[{"prefab": "armorwood", "equip_slot": 2}],
            ),
            "no_armor": dict(
                body_armor=None,
                equipped_items=[{"prefab": "spear", "equip_slot": 1}],
                inventory={"spear": 1, "cutgrass": 12},
            ),
            "hp80": dict(hp=80),
            "night": dict(time_phase="night"),
            "imminent": dict(time_phase="imminent_night"),
            "phase_none": dict(time_phase=None, clock=None),
            "phase_unknown": dict(time_phase="unknown"),
        }
        for name, over in cases.items():
            act = self.shield.evaluate(_fight_obs(**over))
            self.assertIsNotNone(act, name)
            self.assertEqual(act.rule_id, "R0", name)
            self.assertEqual(act.action, "escape_home", name)
            # 回退撤离必须带得动小脑：贴脸/掉血场景要有可读原因。
            self.assertTrue(act.reason, name)

    def test_armor_carried_in_bag_still_counts_for_the_gate(self):
        # 甲还在包里没穿上：脊髓照样判能打，FightHostileSkill 开打前会先穿。
        act = self.shield.evaluate(_fight_obs(
            body_armor=None,
            equipped_items=[{"prefab": "spear", "equip_slot": 1}],
            inventory={"spear": 1, "armorwood": 1, "cutgrass": 12},
        ))
        self.assertEqual(act.action, "fight_hostile")

    def test_hp_threshold_is_inclusive_and_low_hp_never_fights(self):
        self.assertEqual(
            self.shield.evaluate(_fight_obs(hp=85)).action, "fight_hostile",
        )
        low = self.shield.evaluate(_fight_obs(hp=84.9))
        self.assertEqual(low.action, "escape_home")
        self.assertEqual(
            self.shield.evaluate(_fight_obs(hp=60)).action, "escape_home",
        )

    def test_acute_drop_fights_only_with_hostiles_otherwise_escapes(self):
        fight = self.shield.evaluate(_fight_obs(hp_drop=12))
        self.assertEqual(fight.action, "fight_hostile")
        escape = self.shield.evaluate(_fight_obs(hp_drop=12, hostiles=[]))
        self.assertEqual(escape.action, "escape_home")
        self.assertEqual(escape.params.get("hp_drop"), 12)

    def test_unverified_attack_button_never_fights(self):
        bad = reflex_shield.ReflexShield(coords={"btn_attack": {"verified": False}})
        self.assertEqual(bad.evaluate(_fight_obs()).action, "escape_home")
        good = reflex_shield.ReflexShield(coords={"btn_attack": {"verified": True}})
        self.assertEqual(good.evaluate(_fight_obs()).action, "fight_hostile")
        # 没有坐标表的离线路径默认按可用处理。
        self.assertEqual(
            reflex_shield.ReflexShield().evaluate(_fight_obs()).action, "fight_hostile",
        )
        self.assertEqual(
            reflex_shield.ReflexShield(can_fight=False).evaluate(_fight_obs()).action,
            "escape_home",
        )

    def test_player_dead_still_wins_over_fight(self):
        act = self.shield.evaluate(_fight_obs(hp=0))
        self.assertEqual(act.action, "player_dead")


def _fight_snap(**over):
    snap = {
        "scene_kind": "sandbox",
        "hp": 140,
        "time_phase": "day",
        "position": [0.0, 0.0, 0.0],
        "inventory": {"spear": 1, "armorwood": 1, "axe": 1, "cutgrass": 6, "log": 0},
        "equipped": {"prefab": "axe", "dur": 60},
        "hostiles": [{"id": 1, "prefab": "hound", "dist": 6.0, "x": 4.0, "z": 3.0}],
        "nearby": [],
    }
    snap.update(over)
    return snap


class _EquipRecorder(object):
    name = "equip"

    def __init__(self, fail=()):
        self.calls = []
        self.snaps = []
        self.fail = set(fail)

    def execute(self, prefab, snap=None, **kwargs):
        self.calls.append(prefab)
        self.snaps.append(snap)
        ok = prefab not in self.fail
        return SB.SkillResult(
            ok=ok, code="OK" if ok else "EQUIP_UNVERIFIED",
            reason="equip %s" % prefab, delta={},
        )


class _BagWorld(object):
    """迷你背包/装备状态：EquipSkill 点到哪一格就把哪一格换到手上。"""

    def __init__(self, items, equipped):
        self.inv = {"inventory_items": list(items), "equipped": equipped}
        self.taps = []

    @staticmethod
    def cell(slot):
        return (1591 + int(slot) % 5 * 134, 216 + int(slot) // 5 * 131)

    def tap(self, x, y):
        self.taps.append((x, y))
        for slot, row in enumerate(self.inv["inventory_items"]):
            if self.cell(slot) == (x, y):
                self.inv["equipped"] = row["prefab"]
                return

    def read_fast(self):
        # 真机快读不扫背包：equipped 恒为 None，逼 EquipSkill 走轻量背包读。
        return {"equipped": None, "hp": 140, "time_phase": "day"}

    def read_inv(self):
        return {
            "inventory_items": [dict(row) for row in self.inv["inventory_items"]],
            "equipped": self.inv["equipped"],
        }


class FightHostileSkillTests(unittest.TestCase):
    """清怪主循环：正常清零切回斧头，四条熔断都要立刻收手。"""

    def test_clear_hostiles_and_re_equip_axe(self):
        taps = []
        equip = _EquipRecorder()
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            read_fast_fn=lambda: {"hp": 140, "time_phase": "day"},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=equip, swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertTrue(got.delta.get("cleared"))
        self.assertEqual(got.delta.get("swings"), SP.FIGHT_CHECK_EVERY)
        self.assertEqual(equip.calls[:2], ["armorwood", "spear"])
        self.assertEqual(equip.calls[-1], "axe")
        self.assertEqual(taps, [SP.ATTACK_BTN] * SP.FIGHT_CHECK_EVERY)

    def test_armor_already_worn_skips_body_equip(self):
        equip = _EquipRecorder()
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=equip, swing_sleep=0.0,
        )
        snap = _fight_snap(
            equipped={"prefab": "spear"},
            body_armor={"prefab": "armorwood", "equip_slot": 2},
        )
        got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertNotIn("armorwood", equip.calls)
        self.assertNotIn("spear", equip.calls)
        self.assertEqual(equip.calls, ["axe"])

    def test_hp_cutoff_flees(self):
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 60, "time_phase": "day"},
            read_nearby_fn=lambda: {
                "hostiles": [{"id": 1, "prefab": "hound", "dist": 5.0}], "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("血量熔断", got.reason)
        self.assertEqual(got.delta.get("hp"), 60.0)

        dead = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 0, "time_phase": "day"},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = dead.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("血量熔断", got.reason)

    def test_reinforcement_third_hostile_flees(self):
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {
                "hostiles": [
                    {"id": i, "prefab": "hound", "dist": 5.0} for i in (1, 2, 3)
                ],
                "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("增援或强敌", got.reason)

    def test_treeguard_spawn_flees(self):
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {
                "hostiles": [{"id": 9, "prefab": "treeguard", "dist": 5.0}],
                "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("增援或强敌", got.reason)

    def test_night_falls_back_from_snapshot_and_clock(self):
        snap_skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140, "time_phase": "night"},
            read_nearby_fn=lambda: {
                "hostiles": [{"id": 1, "prefab": "hound", "dist": 5.0}], "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = snap_skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("临夜", got.reason)

        clock_skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140, "time_phase": "day"},
            read_nearby_fn=lambda: {
                "hostiles": [{"id": 1, "prefab": "hound", "dist": 5.0}], "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
            clock_fn=lambda: {"dial": True, "phase": "imminent_night"},
        )
        got = clock_skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertIn("临夜", got.reason)

    def test_unreadable_view_is_not_treated_as_cleared(self):
        for view in (None, {"hostiles": None, "nearby": None}):
            # 视野读不到 ≠ 怪清完了：不许报 OK，只能打满刀数熔断撤离。
            skill = SP.FightHostileSkill(
                tap_fn=lambda x, y: None,
                read_fast_fn=lambda: {"hp": 140},
                read_nearby_fn=lambda v=view: v,
                equip_skill=_EquipRecorder(), swing_sleep=0.0,
            )
            got = skill.execute(snap=_fight_snap())
            self.assertFalse(got.ok, view)
            self.assertEqual(got.code, "FLEE_ABORT", view)
            self.assertIn("最大攻击次数", got.reason, view)

    def test_max_swings_timeout_flees(self):
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {
                "hostiles": [{"id": 1, "prefab": "hound", "dist": 5.0}], "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("最大攻击次数", got.reason)
        self.assertEqual(got.delta.get("swings"), SP.FIGHT_MAX_SWINGS)

    def test_missing_armor_or_spear_aborts_before_swinging(self):
        taps = []
        no_armor = SP.FightHostileSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = no_armor.execute(snap=_fight_snap(inventory={"spear": 1}))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("没有护甲", got.reason)
        self.assertEqual(taps, [])

        armor_fail = SP.FightHostileSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            equip_skill=_EquipRecorder(fail={"armorwood"}), swing_sleep=0.0,
        )
        got = armor_fail.execute(snap=_fight_snap())
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("穿 armorwood 失败", got.reason)

        spear_fail = SP.FightHostileSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            equip_skill=_EquipRecorder(fail={"spear"}), swing_sleep=0.0,
        )
        got = spear_fail.execute(snap=_fight_snap(
            body_armor={"prefab": "armorwood", "equip_slot": 2},
        ))
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("换长矛失败", got.reason)
        self.assertEqual(taps, [])

    def test_unverified_attack_coords_refuse(self):
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            coords={"btn_attack": {"verified": False}},
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNVERIFIED_COORDS")
        self.assertIn("攻击键", got.reason)

    def test_victory_refreshes_bag_and_switches_back_to_axe(self):
        """战前 snap 的 equipped 还写着斧头，切矛后必须真把斧头换回手上。"""
        world = _BagWorld(
            items=[
                {"prefab": "armorwood", "num": 1, "slot": 0},
                {"prefab": "spear", "num": 1, "slot": 1},
                {"prefab": "axe", "num": 1, "slot": 2},
            ],
            equipped="axe",
        )
        equip = SP.EquipSkill(
            tap_fn=world.tap, read_fast_fn=world.read_fast,
            read_inv_fn=world.read_inv,
            coords=_coords_ok("btn_bag", "bag_menu_equip", "panel_close"),
            settle_s=0.0,
        )
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=world.read_fast,
            read_inv_fn=world.read_inv,
            read_nearby_fn=lambda: {
                "hostiles": [], "nearby": [],
                "position": [0.0, 0.0, 0.0],
            },
            equip_skill=equip, swing_sleep=0.0,
        )
        snap = {
            "scene_kind": "sandbox", "hp": 140, "time_phase": "day",
            "position": [0.0, 0.0, 0.0],
            "inventory": {"spear": 1, "armorwood": 1, "axe": 1},
            "inventory_items": [
                {"prefab": "armorwood", "num": 1, "slot": 0},
                {"prefab": "spear", "num": 1, "slot": 1},
                {"prefab": "axe", "num": 1, "slot": 2},
            ],
            "equipped": {"prefab": "axe", "dur": 60},
            "body_armor": {"prefab": "armorwood", "equip_slot": 2},
            "hostiles": [
                {"id": 1, "prefab": "hound", "dist": 6.0, "x": 4.0, "z": 3.0},
            ],
            "nearby": [],
        }
        got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertTrue(got.delta.get("cleared"))
        self.assertEqual(world.inv["equipped"], "axe")
        self.assertIn((1859, 216), world.taps)   # 背包 slot 2 的斧头格被点过

    def test_victory_clears_stale_equipped_without_fresh_read(self):
        equip = _EquipRecorder()
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None, equip_skill=equip, swing_sleep=0.0,
        )
        snap = {"equipped": {"prefab": "axe"}, "inventory": {"axe": 1}}
        got = skill._victory(3, snap, 1000.0)
        self.assertTrue(got.ok, got)
        self.assertEqual(equip.calls, ["axe"])
        # 旧快照的 equipped 会让换装早退，必须清掉再切。
        self.assertIsNone(equip.snaps[-1].get("equipped"))
        self.assertIsNot(equip.snaps[-1], snap)

    def test_approach_uses_live_position(self):
        seen = []

        class _Step(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                seen.append(list(pos_fn()))
                return {"ok": True, "arrived": True, "dist": 0.5}

        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140, "position": [5.0, 0.0, 5.0]},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=_EquipRecorder(), move_skill=_Step(), swing_sleep=0.0,
        )
        snap = _fight_snap(hostiles=[
            {"id": 1, "prefab": "hound", "dist": 8.0, "x": 7.0, "z": 6.0},
        ])
        got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        # 走位中途拿的是快读最新坐标，不是战前 snap 的 [0,0,0]。
        self.assertEqual(seen, [[5.0, 0.0, 5.0]])

    def test_safe_daylight_skips_clock_screenshot(self):
        calls = []
        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
            clock_fn=lambda: calls.append(1) or {"dial": True, "phase": "night"},
        )
        noon = _fight_snap(clock={"phase": "day", "deg_to_night": 180.0})
        got = skill.execute(snap=noon)
        self.assertTrue(got.ok, got)
        # 距夜 180° 的正午不可能打到天黑，不该每 3 刀停 1 秒截屏。
        self.assertEqual(calls, [])

        calls[:] = []
        dim = _fight_snap(clock={"phase": "day", "deg_to_night": 20.0})
        got = skill.execute(snap=dim)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("临夜", got.reason)
        self.assertTrue(calls)   # 距夜 ≤45°（含盛夏短黄昏）仍照常查轮盘

    def test_far_target_takes_short_step_first(self):
        moves = []

        class _Step(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                moves.append((list(target), arrive_dist, max_steps))
                return {"ok": True, "arrived": True, "dist": 0.5}

        skill = SP.FightHostileSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=_EquipRecorder(), move_skill=_Step(), swing_sleep=0.0,
        )
        snap = _fight_snap(hostiles=[
            {"id": 1, "prefab": "hound", "dist": 8.0, "x": 7.0, "z": 6.0},
        ])
        got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertTrue(moves)
        self.assertEqual(moves[0][0], [7.0, 0.0, 6.0])
        self.assertEqual(moves[0][1], 1.5)
        self.assertEqual(moves[0][2], 2)

    def test_build_registry_registers_fight_and_craft_skills(self):
        reg = SP.build_registry()
        self.assertIsNotNone(reg.get("fight_hostile"))
        self.assertEqual(reg.get("fight_hostile").swing_sleep, 0.0)
        self.assertEqual(reg.get("craft_spear").prefab, "spear")
        self.assertEqual(reg.get("craft_armorwood").prefab, "armorwood")
        live = SP.build_registry(tap_fn=lambda *a: None)
        self.assertEqual(live.get("fight_hostile").swing_sleep,
                         SP.FIGHT_SWING_SLEEP)


class CerebellumFightHostileTests(unittest.TestCase):
    """小脑：fight_hostile 反射要真跑技能，失败无缝转回家。"""

    def test_fight_reflex_runs_skill_and_invalidates(self):
        world = _World(_sandbox())
        fight = _FnSkill(lambda snap=None, **kwargs: _res(reason="清怪"), "fight_hostile")
        escape = _FnSkill(name="escape_home")
        cb, _hip = _cb(world, {"fight_hostile": fight, "escape_home": escape})
        act = {"rule_id": "R0", "action": "fight_hostile",
               "params": {"count": 1, "targets": [{"prefab": "hound"}]}}
        cb._run_reflex(act, world.snap)
        self.assertTrue(fight.calls)
        self.assertFalse(escape.calls)
        self.assertGreaterEqual(world.invalidated, 1)

    def test_fight_failure_escapes_home(self):
        world = _World(_sandbox())
        fight = _FnSkill(
            lambda snap=None, **kwargs: _res(ok=False, code="FLEE_ABORT",
                                             reason="战斗中血量熔断"),
            "fight_hostile",
        )
        escape = _FnSkill(name="escape_home")
        cb, hip = _cb(world, {"fight_hostile": fight, "escape_home": escape})
        cb._run_reflex({"rule_id": "R0", "action": "fight_hostile", "params": {}},
                       world.snap)
        self.assertTrue(escape.calls)
        self.assertEqual(escape.calls[0][0], "escape_home")
        self.assertGreaterEqual(hip.stats.get("escapes", 0), 1)

    def test_missing_fight_skill_still_escapes(self):
        world = _World(_sandbox())
        escape = _FnSkill(name="escape_home")
        cb, _hip = _cb(world, {"escape_home": escape})
        cb._run_reflex({"rule_id": "R0", "action": "fight_hostile", "params": {}},
                       world.snap)
        self.assertTrue(escape.calls)

    def test_walk_abort_reason_allows_fight_hostile(self):
        snap = _sandbox(
            hp=140, time_phase="day",
            inventory={"spear": 1, "cutgrass": 10, "twigs": 10, "flint": 5, "torch": 1},
            equipped={"prefab": "spear"},
            equipped_items=[{"prefab": "armorwood", "equip_slot": 2}],
            body_armor={"prefab": "armorwood", "equip_slot": 2},
            hostiles=[{"id": 1, "prefab": "hound", "dist": 9.0, "x": 5.0, "z": 5.0}],
        )
        world = _World(snap)
        cb, _hip = _cb(world, {})
        reason = cb._walk_abort_reason(world.snap)
        self.assertTrue(reason)
        self.assertIn("自卫反杀", reason)


class CortexFightGearPlanTests(unittest.TestCase):
    def test_home_plan_prepares_spear_and_armorwood_when_materials_ready(self):
        # 出门契约是「优先带满 2 根火把」：这里给足 2 根，才会轮到补长矛+木甲。
        obs = _home(
            inventory={"axe": 1, "torch": 2, "shovel": 0, "log": 0,
                       "cutgrass": 12, "twigs": 6, "flint": 4},
            warehouse={"log": 32},
            equipped={"prefab": "axe"},
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual([step["tool"] for step in plan["plan"]],
                         ["craft_gear", "travel"])
        self.assertEqual(plan["plan"][0]["args"]["items"], ["spear", "armorwood"])
        self.assertEqual(plan["plan"][1]["args"]["dest"], "sandbox")

    def test_home_plan_skips_fight_gear_when_materials_short(self):
        obs = _home(
            inventory={"axe": 1, "torch": 1, "log": 0,
                       "cutgrass": 2, "twigs": 1, "flint": 1},
            warehouse={"log": 32},
            equipped={"prefab": "axe"},
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual([step["tool"] for step in plan["plan"]], ["travel"])

    def test_home_plan_skips_armorwood_without_logs(self):
        # 同上：先满 2 根火把，再谈防身。
        obs = _home(
            inventory={"axe": 1, "torch": 2, "log": 0,
                       "cutgrass": 12, "twigs": 6, "flint": 4},
            warehouse={"log": 0},
            equipped={"prefab": "axe"},
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual(plan["plan"][0]["args"]["items"], ["spear"])

    def test_home_plan_skips_fight_gear_without_axe_or_torch(self):
        obs = _home(
            inventory={"axe": 0, "torch": 0, "log": 0,
                       "cutgrass": 12, "twigs": 6, "flint": 4},
            warehouse={"log": 32},
            equipped=None,
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual([step["tool"] for step in plan["plan"]],
                         ["craft_gear", "travel"])
        self.assertEqual(plan["plan"][0]["args"]["items"], ["axe"])

    def test_home_plan_zero_axe_still_crafts_armorwood_before_heading_out(self):
        """0 斧残局 + flint=0 + 火把够：出门补燧石前先造木甲，绝不裸奔。"""
        obs = _home(
            inventory={"axe": 0, "torch": 2, "log": 0, "flint": 0,
                       "cutgrass": 37, "twigs": 6},
            warehouse={"log": 518},
            equipped=None,
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual([step["tool"] for step in plan["plan"]],
                         ["craft_gear", "travel"])
        self.assertEqual(plan["plan"][0]["args"]["items"], ["armorwood"])
        self.assertEqual(plan["plan"][1]["args"]["dest"], "sandbox")
        # 刚回城仓库还没展开（warehouse=None），只靠海马体记过的入库原木也认。
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood", 40, batch_logs=40)
        hip.record_deposit(8)
        obs_no_house = _home(
            inventory={"axe": 0, "torch": 2, "log": 0, "flint": 0,
                       "cutgrass": 37, "twigs": 6},
            warehouse=None,
            equipped=None,
            bag_free_slots=10,
        )
        plan_no_house = cortex._home_plan(obs_no_house, hip)
        self.assertEqual([step["tool"] for step in plan_no_house["plan"]],
                         ["craft_gear", "travel"])
        self.assertEqual(plan_no_house["plan"][0]["args"]["items"], ["armorwood"])
        self.assertEqual(plan_no_house["plan"][1]["args"]["dest"], "sandbox")

    def test_home_plan_zero_axe_skips_armor_craft_when_one_worn_one_spare(self):
        """已有 1 穿 + 1 备木甲：0 斧残局也不再重复造甲，直接出门。"""
        obs = _home(
            inventory={"axe": 0, "torch": 2, "log": 0, "flint": 0,
                       "cutgrass": 37, "twigs": 6, "armorwood": 2},
            warehouse={"log": 518},
            equipped=None,
            body_armor={"prefab": "armorwood", "equip_slot": 2},
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual([step["tool"] for step in plan["plan"]], ["travel"])
        self.assertEqual(plan["plan"][0]["args"]["dest"], "sandbox")

    def test_home_plan_zero_axe_no_torch_no_grass_still_enters_sandbox(self):
        """0 斧 + 没火把 + 没草：保持原样直接走 0 斧残局进沙盒。"""
        obs = _home(
            inventory={"axe": 0, "torch": 0, "log": 0, "flint": 0,
                       "cutgrass": 0, "twigs": 0},
            warehouse={"log": 518},
            equipped=None,
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual([step["tool"] for step in plan["plan"]], ["travel"])
        self.assertEqual(plan["plan"][0]["args"]["dest"], "sandbox")
        self.assertIn("0 斧残局也进沙盒", plan["thought"])

    def test_home_plan_tops_up_to_two_torches_before_fight_gear(self):
        # 出门契约：先保证斧头，再保证 2 根火把，最后才谈长矛+木甲。
        obs = _home(
            inventory={"axe": 1, "torch": 1, "log": 0,
                       "cutgrass": 12, "twigs": 6, "flint": 4},
            warehouse={"log": 32},
            equipped={"prefab": "axe"},
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual([step["tool"] for step in plan["plan"]],
                         ["craft_gear", "travel"])
        self.assertEqual(plan["plan"][0]["args"]["items"], ["torch"])
        self.assertEqual(plan["plan"][1]["args"]["dest"], "sandbox")

    def test_home_plan_crafts_two_torches_when_empty_and_materials_rich(self):
        obs = _home(
            inventory={"axe": 1, "torch": 0, "log": 0,
                       "cutgrass": 8, "twigs": 8, "flint": 4},
            warehouse={"log": 32},
            equipped={"prefab": "axe"},
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual(plan["plan"][0]["args"]["items"], ["torch", "torch"])
        self.assertEqual(plan["plan"][1]["args"]["dest"], "sandbox")

    def test_home_plan_clamps_torch_craft_by_materials(self):
        obs = _home(
            inventory={"axe": 1, "torch": 0, "log": 0,
                       "cutgrass": 3, "twigs": 2, "flint": 4},
            warehouse={"log": 32},
            equipped={"prefab": "axe"},
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual(plan["plan"][0]["args"]["items"], ["torch"])

    def test_home_plan_skips_torch_topup_without_materials(self):
        obs = _home(
            inventory={"axe": 1, "torch": 1, "log": 0,
                       "cutgrass": 20, "twigs": 1, "flint": 4},
            warehouse={"log": 0},
            equipped={"prefab": "axe"},
            bag_free_slots=10,
        )
        plan = cortex._home_plan(obs)
        self.assertEqual([step["tool"] for step in plan["plan"]], ["travel"])

    def test_home_plan_counts_hand_torch_once(self):
        # 真机全量读会把手上那根并进 inventory：背包 1 根 + 手上 1 根 = 2，不再补造。
        obs = _home(
            inventory={"axe": 1, "torch": 2, "log": 0,
                       "cutgrass": 20, "twigs": 20, "flint": 20},
            inventory_items=[
                {"prefab": "torch", "kind": "quick", "slot": 0, "num": 1, "dur": 90},
                {"prefab": "torch", "kind": "hand", "slot": 8, "num": 1, "dur": 80},
            ],
            warehouse={"log": 0},
            equipped={"prefab": "torch", "dur": 80},
            bag_free_slots=10,
        )
        self.assertEqual(cortex._carried_torch_count(obs), 2)
        plan = cortex._home_plan(obs)
        crafted = [step.get("args", {}).get("items") or []
                   for step in plan["plan"] if step["tool"] == "craft_gear"]
        self.assertFalse([items for items in crafted if "torch" in items], crafted)

    def test_carried_torch_count_without_detail_avoids_double_count(self):
        self.assertEqual(cortex._carried_torch_count(
            {"inventory": {"torch": 1}, "equipped": "torch"}), 1)
        self.assertEqual(cortex._carried_torch_count(
            {"inventory": {"torch": 1}, "equipped": "axe"}), 1)
        self.assertEqual(cortex._carried_torch_count(
            {"inventory": {"torch": 3}}), 3)
        self.assertEqual(cortex._carried_torch_count({}), 0)

    def test_carried_torch_count_with_real_equip_row(self):
        # 真机形状：装备栏那根也在 inventory_items 里（bag_type=3），不许再加一次。
        self.assertEqual(cortex._carried_torch_count({
            "inventory": {"torch": 2},
            "inventory_items": [
                {"prefab": "torch", "slot": 0, "num": 1, "bag_type": 1},
                {"prefab": "torch", "slot": 0, "num": 1, "bag_type": 3},
            ],
            "equipped": {"prefab": "torch", "dur": 60},
        }), 2)
        # 只有装备栏那一根：1 根。
        self.assertEqual(cortex._carried_torch_count({
            "inventory": {"torch": 1},
            "inventory_items": [
                {"prefab": "torch", "slot": 0, "num": 1, "bag_type": 3},
            ],
            "equipped": {"prefab": "torch", "dur": 60},
        }), 1)

    def test_home_plan_partial_finish_does_not_force_second_torch(self):
        # 60/60 残组收尾：1 根火把就够这一趟，不许为了补第 2 根停在家园。
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("fill_warehouse", 640, batch_logs=140)
        hip.update_warehouse_state(60, 60, 0, log_partial=True)
        obs = _home(
            inventory={"axe": 1, "torch": 1, "log": 0,
                       "cutgrass": 20, "twigs": 20, "flint": 20},
            warehouse={"log": 592},
            warehouse_used=60, warehouse_capacity=60,
            warehouse_free_slots=0, warehouse_log_partial=True,
            equipped={"prefab": "axe"},
            bag_free_slots=20,
        )
        plan = cortex._home_plan(obs, hip)
        self.assertEqual(plan["plan"][0],
                         {"tool": "travel", "args": {"dest": "sandbox"}})
        self.assertEqual(plan["plan"][1]["tool"], "harvest_forest")
        self.assertNotIn("craft_gear", [step["tool"] for step in plan["plan"]])

    def test_prompt_and_brief_carry_fight_gear(self):
        text = cortex.SYSTEM_PROMPT
        self.assertIn("spear", text)
        self.assertIn("armorwood", text)
        self.assertIn("长矛", text)
        self.assertIn("木甲", text)
        obs = _sandbox(
            inventory={"spear": 1, "armorwood": 1, "armorgrass": 1, "axe": 1},
            body_armor={"prefab": "armorwood", "equip_slot": 2},
            equipped={"prefab": "spear", "dur": 70},
        )
        brief = cortex._manual_brief(obs)
        self.assertEqual(brief.get("body_armor"), "armorwood")
        for prefab in ("spear", "armorwood", "armorgrass"):
            self.assertIn(prefab, brief["bag"])

        sens_brief = sensory.Sensory(None).brief_for_cortex(obs)
        self.assertEqual(sens_brief.get("body_armor"), "armorwood")
        self.assertEqual((sens_brief.get("tool_dur") or {}).get("spear"), 70)
        self.assertEqual((sens_brief.get("tool_dur") or {}).get("armorwood"), None)
        self.assertIn("spear", sens_brief["bag"])


# ---------------------------------------------------------------------------
# Phase 5 Part B：科技先行（挖金矿 → 建科学机器）+ 把仓库塞满
# ---------------------------------------------------------------------------


def _warehouse_rows(count, prefab="twigs", num=20, bag_key=10, start=1000):
    rows = []
    for i in range(count):
        rows.append({
            "obj": start + i, "bag_key": bag_key, "bag_type": bag_key,
            "prefab": prefab, "num": num, "slot": i, "left": 0, "name": prefab,
        })
    return rows


class _ObsPerc(object):
    """最简单的全量感知桩：observe 只包一份给定快照。"""

    def __init__(self, snap, fast=None):
        self.snap = snap
        self.fast = fast or {"scene_kind": snap.get("scene_kind")}

    def read_full(self, force=False, ttl=8.0):
        return dict(self.snap)

    def read_fast(self):
        return dict(self.fast)


class _FillWorld(object):
    """主循环级联调桩：每次 observe 按脚本吐一个仓库快照，塞满就返回 0。"""

    def __init__(self, frees=(5, 0)):
        self.frees = list(frees)
        self.seen = 0

    def observe(self, force=False, ttl=8.0, check_clock=True):
        free = self.frees[min(self.seen, len(self.frees) - 1)]
        self.seen += 1
        return {
            "scene_kind": "home", "in_world": True,
            "hp": 150, "hunger": 160, "sanity": 150,
            "position": [0.0, 0.0, 0.0], "time_phase": None, "clock": None,
            "panel": None, "hostiles": [], "nearby": [
                {"prefab": "researchlab", "dist": 2.0, "x": 2.0, "z": 2.0},
            ],
            "choppable_trees": [],
            "inventory": {"axe": 1, "torch": 1, "shovel": 1, "log": 0},
            "inventory_items": [],
            "bag_free_slots": 10, "equipped": None, "home_level": 4,
            "warehouse": {"log": 40},
            "warehouse_used": 60 - free, "warehouse_capacity": 60,
            "warehouse_free_slots": free, "warehouse_log_partial": False,
            "has_science_machine": True,
        }

    def read_fast(self):
        return {"scene_kind": "home"}


class _FillSens(object):
    def __init__(self, world):
        self.world = world
        self.perception = world

    def observe(self, force=False, ttl=8.0, check_clock=True):
        return self.world.observe(force=force)

    def check_clock_only(self):
        return None


class _FillCerebellum(object):
    def __init__(self):
        self.calls = []

    def run_macro(self, tool, args=None):
        self.calls.append((tool, dict(args or {})))
        return muscle_memory.MacroResult(True, "DONE", str(tool), delta={})


class Phase5TechFillWarehouseTests(unittest.TestCase):
    """仓库容量感知、满仓目标、两个新宏、两阶段降级、满仓清包保护。"""

    # ---- 1. 感知层：仓库容量 ------------------------------------------------
    def test_split_bag_items_counts_29_of_60(self):
        import gamestate_fast as GS
        got = GS.split_bag_items(_warehouse_rows(29), saw_warehouse=True,
                                 house_unlock_size=60)
        self.assertEqual(got["warehouse_used"], 29)
        self.assertEqual(got["warehouse_capacity"], 60)
        self.assertEqual(got["warehouse_free_slots"], 31)
        self.assertFalse(got["warehouse_log_partial"])
        # 旧字段形态不许动：warehouse 仍是 prefab -> 总数
        self.assertEqual(got["warehouse"].get("twigs"), 29 * 20)

    def test_split_bag_items_full_60_and_default_capacity(self):
        import gamestate_fast as GS
        got = GS.split_bag_items(_warehouse_rows(60), saw_warehouse=True)
        self.assertEqual(got["warehouse_used"], 60)
        # 读不到仓库自身 UnlockSize 时按实机家园 2 级道具仓 60 格算
        self.assertEqual(got["warehouse_capacity"], 60)
        self.assertEqual(got["warehouse_free_slots"], 0)

    def test_split_bag_items_house_unlock_and_log_partial(self):
        import gamestate_fast as GS
        rows = _warehouse_rows(8, prefab="log", num=20)
        rows.append({"obj": 2000, "bag_key": 10, "bag_type": 10, "prefab": "log",
                     "num": 13, "slot": 8})
        got = GS.split_bag_items(rows, saw_warehouse=True, house_unlock_size=80)
        self.assertEqual(got["warehouse_capacity"], 80)
        self.assertEqual(got["warehouse_used"], 9)
        self.assertEqual(got["warehouse_free_slots"], 71)
        self.assertTrue(got["warehouse_log_partial"])
        full_log = GS.split_bag_items(
            _warehouse_rows(2, prefab="log", num=20), saw_warehouse=True)
        self.assertFalse(full_log["warehouse_log_partial"])
        # 小于 20 的 UnlockSize 不可信，回退 60
        weak = GS.split_bag_items(rows, saw_warehouse=True, house_unlock_size=10)
        self.assertEqual(weak["warehouse_capacity"], 60)

    def test_split_bag_items_unread_warehouse_is_none(self):
        import gamestate_fast as GS
        got = GS.split_bag_items(_warehouse_rows(5), saw_warehouse=False)
        self.assertIsNone(got["warehouse"])
        for key in ("warehouse_used", "warehouse_capacity",
                    "warehouse_free_slots", "warehouse_log_partial"):
            self.assertIsNone(got[key], key)

    def test_split_bag_items_prefers_home_resource_and_skips_empty_slots(self):
        import gamestate_fast as GS
        rows = _warehouse_rows(3, prefab="rocks", bag_key=10)
        rows += _warehouse_rows(2, prefab="berries", bag_key=11, start=5000)
        rows.append({"obj": 7000, "bag_key": 10, "bag_type": 10,
                     "prefab": None, "num": 0, "slot": 99})
        got = GS.split_bag_items(rows, saw_warehouse=True)
        # HomeResource 有数据就按它算，不把 HomeFood 的格子重复加一遍
        self.assertEqual(got["warehouse_used"], 3)
        self.assertEqual(got["warehouse_free_slots"], 57)

    def test_perception_passes_warehouse_slots_through(self):
        import perception as PERC
        st = {
            "scene_kind": "home", "in_world": True,
            "health": 140, "hunger": 160, "sanity": 140,
            "position": [0.0, 0.0, 0.0],
            "inventory": {"log": 12}, "inventory_items": [],
            "warehouse": {"log": 20},
            "warehouse_used": 29, "warehouse_capacity": 60,
            "warehouse_free_slots": 31, "warehouse_log_partial": False,
            "nearby": [], "time_phase": None,
        }
        perc = PERC.Perception(gs_mod=_GsStub(st))
        inv = perc.read_inventory()
        self.assertEqual(inv.get("warehouse_used"), 29)
        self.assertEqual(inv.get("warehouse_capacity"), 60)
        self.assertEqual(inv.get("warehouse_free_slots"), 31)
        full = perc.read_full(force=True)
        self.assertEqual(full.get("warehouse_free_slots"), 31)
        self.assertIs(full.get("warehouse_log_partial"), False)

    def test_sensory_observe_and_brief_carry_slots_science_and_rocks(self):
        home = _home(
            nearby=[{"id": 1, "prefab": "researchlab", "dist": 2.0,
                     "x": 2.0, "z": 0.0}],
            warehouse_used=60, warehouse_capacity=60,
            warehouse_free_slots=0, warehouse_log_partial=False,
        )
        obs = sensory.Sensory(_ObsPerc(home)).observe()
        self.assertTrue(obs.get("has_science_machine"))
        self.assertEqual(obs.get("warehouse_free_slots"), 0)
        brief = sensory.Sensory(None).brief_for_cortex(obs)
        self.assertTrue(brief.get("has_science_machine"))
        self.assertEqual(brief.get("warehouse_used"), 60)
        self.assertEqual(brief.get("warehouse_capacity"), 60)
        self.assertEqual(brief.get("warehouse_free_slots"), 0)
        self.assertTrue(sensory.has_science_machine(home))
        self.assertFalse(sensory.has_science_machine(_sandbox()))

        rocks = _sandbox(nearby=[
            _rock(1, "rock2", 5, 0, dist=5.0),
            _rock(2, "rock1", 6, 0, dist=6.0),
        ])
        brief = sensory.Sensory(None).brief_for_cortex(rocks)
        self.assertEqual(brief.get("rocks"), 2)
        self.assertEqual(brief.get("gold_rocks"), 1)
        summary = sensory.nearby_summary(rocks)
        self.assertEqual(summary["rocks"]["count"], 2)
        self.assertEqual(summary["gold_rocks"]["count"], 1)
        # 禁区里的矿不算「能挖」，和 trees 同口径
        blocked = _sandbox(
            nearby=[_rock(3, "rock2", 0, 4, dist=4.0)],
            hostile_nests=[{"id": 9, "prefab": "spiderden", "cls": "UnitCampItem",
                            "dist": 2.0, "x": 0.0, "z": 0.0}],
        )
        self.assertEqual(sensory.Sensory(None).brief_for_cortex(blocked).get("rocks"), 0)

    # ---- 2. 海马体：满仓目标 ------------------------------------------------
    def test_goal_done_tech_needs_science_before_full_warehouse(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        self.assertEqual(hip.goal["mode"], "tech_and_fill_warehouse")
        self.assertTrue(hip.goal["require_science"])
        hip.update_warehouse_state(60, 60, 0, log_partial=False)
        # 仓满了但科学机器没建：不算完成
        self.assertFalse(hip.goal_done())
        hip.mark_science_built(True)
        self.assertTrue(hip.goal_done())
        hip.update_warehouse_state(59, 60, 1, log_partial=False)
        self.assertFalse(hip.goal_done())

    def test_goal_done_fill_warehouse_and_log_partial(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("fill_warehouse", 640, batch_logs=140)
        self.assertEqual(hip.goal["mode"], "fill_warehouse")
        self.assertFalse(hip.goal["require_science"])
        hip.update_warehouse_state(60, 60, 0, log_partial=True)
        # 还有 13/20 的残组原木：最后几根能补满，别提前收工
        self.assertFalse(hip.goal_done())
        hip.update_warehouse_state(60, 60, 0, log_partial=False)
        self.assertTrue(hip.goal_done())

    def test_goal_done_room_left_beats_deposited_overflow(self):
        """腾格后 deposited_logs 越过 640 也只是参考估数：仓库还有空位就不收工。"""
        for mode in ("fill_warehouse", "tech_and_fill_warehouse"):
            hip = hippocampus.Hippocampus(path=False)
            hip.set_goal(mode, 640, batch_logs=140)
            self.assertEqual(hip.goal["mode"], mode)
            if mode == "tech_and_fill_warehouse":
                hip.mark_science_built(True)
            hip.record_deposit(700)
            self.assertGreaterEqual(hip.goal["deposited_logs"], 640)
            # 清火把腾出 4 格继续塞木头：实机 56/60，绝不能被 _logs_done() 判死。
            hip.update_warehouse_state(56, 60, 4, log_partial=False)
            self.assertFalse(hip.goal_done(), mode)
            # 0 空位但还有残组原木：仍要再砍一趟补满。
            hip.update_warehouse_state(60, 60, 0, log_partial=True)
            self.assertFalse(hip.goal_done(), mode)
            # 真满仓（0 空位且无残组）才通关。
            hip.update_warehouse_state(60, 60, 0, log_partial=False)
            self.assertTrue(hip.goal_done(), mode)

    def test_goal_done_without_warehouse_slots_keeps_logs_fallback(self):
        """没有仓库格数读数的离线旧桩：仍按入库原木数兜底。"""
        for mode in ("fill_warehouse", "tech_and_fill_warehouse"):
            hip = hippocampus.Hippocampus(path=False)
            hip.set_goal(mode, 640, batch_logs=140)
            if mode == "tech_and_fill_warehouse":
                hip.mark_science_built(True)
            self.assertIsNone(hip.goal.get("warehouse_free_slots"))
            self.assertFalse(hip.goal_done())
            hip.record_deposit(640)
            self.assertTrue(hip.goal_done(), mode)

    def test_goal_done_logs_mode_is_unchanged(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood", 40, batch_logs=40)
        self.assertEqual(hip.goal["mode"], "logs")
        hip.update_warehouse_state(60, 60, 0)
        self.assertFalse(hip.goal_done())      # 旧目标只认本轮入库原木
        hip.record_deposit(40)
        self.assertTrue(hip.goal_done())

    def test_goal_and_science_persist_across_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "memory_v2.json")
            hip = hippocampus.Hippocampus(path=path, load=False)
            hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
            hip.mark_science_built(True)
            hip.update_warehouse_state(29, 60, 31, log_partial=True)
            again = hippocampus.Hippocampus(path=path)
            self.assertTrue(again.science_machine_built)
            self.assertEqual(again.goal["mode"], "tech_and_fill_warehouse")
            self.assertTrue(again.goal["require_science"])
            self.assertEqual(again.goal["warehouse_used"], 29)
            self.assertEqual(again.goal["warehouse_capacity"], 60)
            self.assertEqual(again.goal["warehouse_free_slots"], 31)
            self.assertTrue(again.goal["warehouse_log_partial"])
            # 同名 set_goal 不从仓库快照清零
            again.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
            self.assertEqual(again.goal["warehouse_free_slots"], 31)

    def test_brief_carries_science_and_warehouse_snapshot(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        hip.update_warehouse_state(29, 60, 31)
        brief = hip.brief_for_cortex()
        self.assertFalse(brief["science_machine_built"])
        goal = brief["goal"]
        self.assertEqual(goal["mode"], "tech_and_fill_warehouse")
        self.assertTrue(goal["require_science"])
        self.assertEqual(goal["warehouse_used"], 29)
        self.assertEqual(goal["warehouse_capacity"], 60)
        self.assertEqual(goal["warehouse_free_slots"], 31)

    # ---- 3. 小脑：mine_boulders / build_science ----------------------------
    def _mine_fn(self, world, calls, per=(2, 3)):
        def execute(snap=None, **kwargs):
            calls.append(dict(kwargs))
            snap = snap if isinstance(snap, dict) else world.snap
            inv = snap.setdefault("inventory", {})
            inv["goldnugget"] = int(inv.get("goldnugget") or 0) + per[0]
            inv["rocks"] = int(inv.get("rocks") or 0) + per[1]
            return _res(delta={"goldnugget": per[0], "rocks": per[1]})
        return _FnSkill(execute, "mine_rock")

    def _craft_fn(self, world, item="pickaxe", cost=None):
        cost = {"twigs": 2, "flint": 2} if cost is None else cost

        def execute(snap=None, **kwargs):
            snap = snap if isinstance(snap, dict) else world.snap
            inv = snap.setdefault("inventory", {})
            for pref, need in cost.items():
                inv[pref] = int(inv.get(pref) or 0) - need
            inv[item] = int(inv.get(item) or 0) + 1
            return _res(delta={item: 1})
        return _FnSkill(execute, "craft_" + item)

    def test_mine_boulders_crafts_pickaxe_then_mines_gold(self):
        world = _World(_sandbox(
            inventory={"twigs": 6, "flint": 6, "log": 0},
            equipped=None, nearby=[_rock(2, "rock2", 5, 0, dist=5.0)],
        ))
        calls = []
        cb, hip = _cb(world, {
            "mine_rock": self._mine_fn(world, calls),
            "craft_pickaxe": self._craft_fn(world),
        })
        got = cb.mine_boulders()
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        inv = world.snap["inventory"]
        self.assertGreaterEqual(inv.get("goldnugget", 0), 4)
        self.assertGreaterEqual(inv.get("rocks", 0), 6)
        self.assertEqual(inv.get("pickaxe"), 1)
        self.assertEqual(inv.get("twigs"), 4)
        self.assertEqual(inv.get("flint"), 4)
        # 每一镐都挂 abort_fn：R0/R1 不能漏
        self.assertTrue(calls)
        self.assertTrue(all(call.get("abort_fn") for call in calls))
        self.assertTrue(all(call.get("prefer_gold") for call in calls))

    def test_mine_boulders_without_pickaxe_or_materials_is_no_tool(self):
        world = _World(_sandbox(
            inventory={"twigs": 1, "flint": 0, "log": 0}, equipped=None,
            nearby=[_rock(2, "rock2", 5, 0, dist=5.0)],
        ))
        calls = []
        cb, _hip = _cb(world, {"mine_rock": self._mine_fn(world, calls)})
        got = cb.mine_boulders()
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "NO_TOOL")
        self.assertIn("鹤嘴锄", got.summary)
        self.assertEqual(calls, [])

    def test_mine_boulders_wrong_scene_is_refused(self):
        world = _World(_home(inventory={"pickaxe": 1}))
        calls = []
        cb, _hip = _cb(world, {"mine_rock": self._mine_fn(world, calls)})
        got = cb.mine_boulders()
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "WRONG_SCENE")
        self.assertEqual(calls, [])

    def test_build_science_places_researchlab_and_marks_memory(self):
        world = _World(_home(warehouse={"goldnugget": 2, "log": 8, "rocks": 5}))
        built = []

        def build(snap=None, **kwargs):
            built.append(dict(kwargs))
            world.snap["nearby"] = [
                {"prefab": "researchlab", "dist": 3.0, "x": 3.0, "z": 3.0},
            ]
            return _res(delta={"researchlab": 1})

        cb, hip = _cb(world, {"place_building": _FnSkill(build, "place_building")})
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        self.assertFalse(hip.science_machine_built)
        got = cb.build_science()
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertTrue(hip.science_machine_built)
        self.assertEqual(built[0].get("prefab"), "researchlab")
        # 已在家园建好：满仓条件满足就该 GOAL_DONE
        hip.update_warehouse_state(60, 60, 0, log_partial=False)
        self.assertTrue(hip.goal_done())

    def test_build_science_wrong_scene_and_failure_keep_memory_clean(self):
        world = _World(_sandbox(inventory={"pickaxe": 1}))
        cb, hip = _cb(world, {
            "place_building": _FnSkill(lambda snap=None, **k: _res(), "place_building"),
        })
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        got = cb.build_science()
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "WRONG_SCENE")
        self.assertFalse(hip.science_machine_built)

        world.snap["scene_kind"] = "home"
        bad = _FnSkill(lambda snap=None, **k: SB.SkillResult(
            ok=False, code="NO_TOOL", reason="缺少原料 goldnugget(0/1)"), "place_building")
        cb2, hip2 = _cb(world, {"place_building": bad})
        hip2.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        got2 = cb2.build_science()
        self.assertFalse(got2.ok)
        self.assertEqual(got2.stop_reason, "NO_TOOL")
        self.assertFalse(hip2.science_machine_built)

    # ---- 4. 皮层：两阶段降级 ------------------------------------------------
    def test_fallback_tech_stage1_mine_then_home_build(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        sandbox = _sandbox(
            inventory={"pickaxe": 1, "twigs": 10, "flint": 10, "axe": 1, "torch": 1},
            equipped={"prefab": "pickaxe"},
            nearby=[_rock(2, "rock2", 5, 0, dist=5.0)],
        )
        plan = cortex.fallback_plan(sandbox, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]], ["mine_boulders"])
        self.assertEqual(plan["plan"][0]["args"].get("target_gold"), 4)
        self.assertEqual(plan["plan"][0]["args"].get("target_rocks"), 6)

        ready = _sandbox(
            inventory={"pickaxe": 1, "goldnugget": 4, "rocks": 6, "log": 8,
                       "twigs": 10, "flint": 10, "axe": 1, "torch": 1},
            equipped={"prefab": "pickaxe"},
        )
        plan = cortex.fallback_plan(ready, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]],
                         ["travel", "build_science"])
        self.assertEqual(plan["plan"][1]["args"], {"building": "researchlab"})
        self.assertEqual(plan["plan"][0]["args"], {"dest": "home"})

        home = _home(inventory={}, equipped=None, bag_free_slots=10,
                     warehouse={"goldnugget": 2, "log": 8, "rocks": 5})
        plan = cortex.fallback_plan(home, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]], ["build_science"])

        # 金石够了但差造机器那 4 根原木：先在沙盒砍树，不空手回城
        no_logs = _sandbox(
            inventory={"pickaxe": 1, "goldnugget": 4, "rocks": 6, "shovel": 1,
                       "cutgrass": 20, "twigs": 20, "flint": 20,
                       "axe": 1, "torch": 1, "log": 0},
            equipped={"prefab": "pickaxe"},
            nearby=[_tree(1, 4, 0)], choppable_trees=[_tree(1, 4, 0)],
        )
        plan = cortex.fallback_plan(no_logs, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]], ["harvest_forest"])

    def test_fallback_tech_home_crafts_pickaxe_before_sandbox(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        home = _home(inventory={"twigs": 6, "flint": 6, "axe": 1, "torch": 1},
                     equipped=None, bag_free_slots=10, warehouse={})
        plan = cortex.fallback_plan(home, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]],
                         ["craft_gear", "travel"])
        self.assertEqual(plan["plan"][0]["args"]["items"], ["pickaxe"])

    def test_fallback_switches_back_to_wood_after_science_built(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        stage2 = _sandbox(
            inventory={"pickaxe": 1, "shovel": 1, "cutgrass": 20,
                       "twigs": 20, "flint": 20, "axe": 1, "torch": 1, "log": 8,
                       "goldnugget": 4, "rocks": 6},
            nearby=[_tree(1, 4, 0)], choppable_trees=[_tree(1, 4, 0)],
        )
        # 科学机器没造好：即使仓库已经 0 空位也不算完成，先把金块石头送回城
        hip.update_warehouse_state(60, 60, 0, log_partial=False)
        plan = cortex.fallback_plan(stage2, hip)
        self.assertEqual(plan["status"], "continue")
        self.assertEqual([s["tool"] for s in plan["plan"]],
                         ["travel", "build_science"])

        # 机器落成后自然切回砍树入库
        hip.update_warehouse_state(29, 60, 31, log_partial=False)
        hip.mark_science_built(True)
        plan = cortex.fallback_plan(stage2, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]], ["harvest_forest"])
        # 仓库 0 空位 + 没有残组原木：GOAL_DONE
        hip.update_warehouse_state(60, 60, 0, log_partial=False)
        done = cortex.fallback_plan(stage2, hip)
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["plan"], [])

    def test_fill_warehouse_goal_goes_straight_to_wood(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("fill_warehouse", 640, batch_logs=140)
        sandbox = _sandbox(
            inventory={"pickaxe": 1, "shovel": 1, "cutgrass": 20,
                       "twigs": 20, "flint": 20, "axe": 1, "torch": 1, "log": 0},
            nearby=[_tree(1, 4, 0)], choppable_trees=[_tree(1, 4, 0)],
        )
        plan = cortex.fallback_plan(sandbox, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]], ["harvest_forest"])

    def test_harvest_step_big_batch_only_in_fill_modes_with_room(self):
        """Phase 7a：满仓模式仓空充足时一趟至少 80 根 / 16 棵，残组仍 20 / 8。"""
        for mode in ("fill_warehouse", "tech_and_fill_warehouse"):
            hip = hippocampus.Hippocampus(path=False)
            hip.set_goal(mode, 640, batch_logs=40)
            if mode == "tech_and_fill_warehouse":
                hip.mark_science_built(True)
            args = cortex._harvest_step(hip)["args"]
            self.assertEqual(args["target_logs"], 80, mode)
            self.assertEqual(args["max_trees"], 16, mode)
            self.assertTrue(args["dig_stumps"] and args["sweep"])

        # 默认满仓目标 batch=140：只往上抬，绝不把已定目标压到 80 以下。
        wide = hippocampus.Hippocampus(path=False)
        wide.set_goal("fill_warehouse", 640, batch_logs=140)
        args = cortex._harvest_step(wide)["args"]
        self.assertEqual(args["target_logs"], 140)
        self.assertEqual(args["max_trees"], 16)

        # 仓库只剩 1~3 格：不放大，回到原来的 8 棵小批量。
        tight = hippocampus.Hippocampus(path=False)
        tight.set_goal("fill_warehouse", 640, batch_logs=40)
        tight.update_warehouse_state(58, 60, 2, log_partial=False)
        args = cortex._harvest_step(tight)["args"]
        self.assertEqual(args["target_logs"], 40)
        self.assertEqual(args["max_trees"], 8)

        # 残组收尾（60/60 + 有残组原木）：仍是一趟 20 / 8。
        partial = hippocampus.Hippocampus(path=False)
        partial.set_goal("fill_warehouse", 640, batch_logs=140)
        partial.update_warehouse_state(60, 60, 0, log_partial=True)
        args = cortex._harvest_step(partial)["args"]
        self.assertEqual(args["target_logs"], 20)
        self.assertEqual(args["max_trees"], 8)

        # 旧 logs 目标保持原逻辑：40 目标就是 40，不受满仓批量影响。
        logs = hippocampus.Hippocampus(path=False)
        logs.set_goal("wood_2_stacks", 40, batch_logs=40)
        args = cortex._harvest_step(logs)["args"]
        self.assertEqual(args["target_logs"], 40)
        self.assertEqual(args["max_trees"], 8)

        # SYSTEM_PROMPT 里要明确写出「仓空充足就派 60~80 / 12~16」。
        text = cortex.SYSTEM_PROMPT
        self.assertIn("target_logs=60~80", text)
        self.assertIn("max_trees=12~16", text)

    def test_cortex_new_macros_and_prompt(self):
        self.assertIn("mine_boulders", cortex.MACRO_NAMES)
        self.assertIn("build_science", cortex.MACRO_NAMES)
        text = cortex.SYSTEM_PROMPT
        for needle in ("mine_boulders", "build_science", "require_science",
                       "science_machine_built", "warehouse_free_slots"):
            self.assertIn(needle, text)
        packed = cortex._pack("t", "continue", [
            {"tool": "mine_boulders", "args": {}},
            {"tool": "build_science", "args": {"building": "researchlab"}},
        ])
        self.assertEqual([s["tool"] for s in packed["plan"]],
                         ["mine_boulders", "build_science"])

    # ---- 5. 家园整备：满仓收尾保护 ----------------------------------------
    def test_home_pitstop_skips_junk_when_warehouse_almost_full(self):
        world = _World(_home(
            inventory={"log": 20, "pickaxe": 1, "rocks": 6},
            bag_free_slots=4, warehouse={"log": 40},
            warehouse_used=58, warehouse_capacity=60,
            warehouse_free_slots=2, warehouse_log_partial=False,
        ))
        calls = {"deposit": 0, "junk": 0, "sync": []}

        def deposit(snap=None, **kwargs):
            calls["deposit"] += 1
            return _res(delta={"deposited": 20})

        def junk(snap=None, **kwargs):
            calls["junk"] += 1
            return _res()

        cb, hip = _cb(world, {
            "warehouse_deposit": _FnSkill(deposit, "warehouse_deposit"),
            "free_bag_slots": _FnSkill(junk, "free_bag_slots"),
        })
        hip.set_goal("fill_warehouse", 640, batch_logs=140)
        got = cb.home_pitstop()
        self.assertTrue(got.ok, got)
        self.assertEqual(calls["deposit"], 1)
        self.assertEqual(calls["junk"], 0)      # 只剩 2 格：杂物不许抢木头槽
        self.assertEqual(hip.goal["warehouse_free_slots"], 2)
        self.assertEqual(hip.goal["warehouse_used"], 58)

    def test_home_pitstop_clears_junk_when_bag_also_stuck(self):
        """仓库快满 + 背包也塞死：不清包就再也装不进原木，必须放行清包。"""
        world = _World(_home(
            inventory={"log": 0, "pickaxe": 1}, bag_free_slots=2,
            warehouse={"log": 40}, warehouse_used=58,
            warehouse_capacity=60, warehouse_free_slots=2,
            warehouse_log_partial=False,
        ))
        calls = {"junk": 0}

        def junk(snap=None, **kwargs):
            calls["junk"] += 1
            return _res()

        cb, hip = _cb(world, {"free_bag_slots": _FnSkill(junk, "free_bag_slots")})
        hip.set_goal("fill_warehouse", 640, batch_logs=140)
        got = cb.home_pitstop()
        self.assertTrue(got.ok, got)
        self.assertEqual(calls["junk"], 1)

        # 背包还有 5 格可用时仍然只存原木，不让杂物抢最后木头槽
        world.snap["bag_free_slots"] = 5
        calls["junk"] = 0
        cb.home_pitstop()
        self.assertEqual(calls["junk"], 0)

    def test_home_pitstop_keeps_pickaxe_until_science_built(self):
        world = _World(_home(
            inventory={"log": 20, "pickaxe": 1},
            bag_free_slots=2, warehouse={"log": 40},
            warehouse_used=29, warehouse_capacity=60,
            warehouse_free_slots=31, warehouse_log_partial=False,
        ))
        seen = []

        def junk(snap=None, **kwargs):
            seen.append(dict(kwargs))
            return _res()

        cb, hip = _cb(world, {
            "warehouse_deposit": _FnSkill(
                lambda snap=None, **k: _res(delta={"deposited": 20}),
                "warehouse_deposit"),
            "free_bag_slots": _FnSkill(junk, "free_bag_slots"),
        })
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        cb.home_pitstop()
        self.assertEqual(len(seen), 1)
        self.assertIn("pickaxe", seen[0].get("exclude") or [])
        # 科学机器造好后照常清包，不再护镐
        hip.mark_science_built(True)
        cb.home_pitstop()
        self.assertEqual(len(seen), 2)
        self.assertFalse(seen[1].get("exclude"))

    def test_home_pitstop_old_logs_goal_still_clears_junk(self):
        world = _World(_home(
            inventory={"log": 20}, bag_free_slots=2, warehouse={"log": 40},
            warehouse_used=58, warehouse_capacity=60,
            warehouse_free_slots=2, warehouse_log_partial=False,
        ))
        calls = {"junk": 0}

        def junk(snap=None, **kwargs):
            calls["junk"] += 1
            return _res()

        cb, hip = _cb(world, {
            "warehouse_deposit": _FnSkill(
                lambda snap=None, **k: _res(delta={"deposited": 20}),
                "warehouse_deposit"),
            "free_bag_slots": _FnSkill(junk, "free_bag_slots"),
        })
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb.home_pitstop()
        self.assertEqual(calls["junk"], 1)      # 旧目标行为 100% 不变

    def test_home_pitstop_five_free_slots_really_clears_junk(self):
        """free=5 时空格「够用」是假的：必须带 need_slots=6 真去清杂物。

        FreeBagSkill 默认 need_slots=4，5>=4 会直接返回「背包空格够用」，一件
        杂物都不清；下一轮 _home_plan 又看到 free<6 → 实机 wood_10k 连卡 11 轮。
        """
        world = _World(_home(
            inventory={
                "cutgrass": 12, "twigs": 11, "flint": 9, "axe": 1, "torch": 2,
                "pinecone": 3, "seeds": 2, "log": 0,
            },
            bag_free_slots=5, warehouse={"log": 20},
            warehouse_used=10, warehouse_capacity=60,
            warehouse_free_slots=50, warehouse_log_partial=False,
            hp=150, hunger=160, sanity=150,
        ))
        stored = []
        seen_kwargs = []

        class _Dep(object):
            def execute(self, snap=None, **kwargs):
                seen_kwargs.append(dict(kwargs))
                targets = list(kwargs.get("targets") or [])
                for pref in targets:
                    stored.append(pref)
                    snap["inventory"].pop(pref, None)
                snap["bag_free_slots"] = 5 + len(targets)
                return _res(reason="存杂物")

        cb, hip = _cb(world, {"free_bag_slots": SP.FreeBagSkill(_Dep())})
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        got = cb.home_pitstop(deposit_logs=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        # 真去清过杂物：pinecone / seeds 都进了仓库，不再空返「背包空格够用」。
        self.assertIn(6, [kw.get("need_slots") for kw in seen_kwargs])
        self.assertIn("pinecone", stored)
        self.assertIn("seeds", stored)
        for pref in stored:
            self.assertNotIn(pref, waterline.RESERVE_PROTECTED)
        self.assertNotIn("pinecone", world.snap["inventory"])
        self.assertNotIn("seeds", world.snap["inventory"])
        self.assertGreaterEqual(world.snap["bag_free_slots"], 6)
        # 受保护的家当一件都不许被当杂物存走。
        for pref in ("cutgrass", "twigs", "flint", "axe", "torch"):
            self.assertNotIn(pref, stored)

    def test_free_bag_skill_honours_exclude(self):
        deposited = []

        class _Dep(object):
            def execute(self, snap=None, **kwargs):
                deposited.append(kwargs.get("targets"))
                return _res()

        snap = {
            "inventory": {"pickaxe": 1, "rocks": 4, "log": 0},
            "inventory_items": [], "bag_free_slots": 1,
        }
        free = SP.FreeBagSkill(_Dep())
        free.execute(snap=snap)
        self.assertIn("pickaxe", deposited[-1])
        deposited.clear()
        free.execute(snap=snap, exclude=["pickaxe", "goldenpickaxe"])
        self.assertNotIn("pickaxe", deposited[-1])
        self.assertIn("rocks", deposited[-1])

    # ---- 6. 主循环装配 ------------------------------------------------------
    def test_resolve_goal_new_modes_keep_tuple_signature(self):
        self.assertEqual(
            run_brain.resolve_goal("tech_and_fill_warehouse"),
            ("tech_and_fill_warehouse", 640, 140),
        )
        self.assertEqual(run_brain.resolve_goal("fill_warehouse"),
                         ("fill_warehouse", 640, 140))
        self.assertEqual(run_brain.resolve_goal("fill_warehouse", 200, 50),
                         ("fill_warehouse", 200, 50))
        self.assertEqual(run_brain.resolve_goal_meta("tech_and_fill_warehouse"),
                         ("tech_and_fill_warehouse", True))
        self.assertEqual(run_brain.resolve_goal_meta("fill_warehouse"),
                         ("fill_warehouse", False))
        self.assertEqual(run_brain.resolve_goal_meta("wood_2_stacks"),
                         ("logs", False))
        for pref in ("pickaxe", "rocks", "goldnugget"):
            self.assertIn(pref, run_brain._BAG_KEYS)
        # HUD 别把新目标显示成英文原名
        import hud_model
        view = hud_model.build_view_model(
            {"goal": {"name": "tech_and_fill_warehouse", "target_logs": 640,
                      "deposited_logs": 0}}, [], now=1000.0,
        )
        self.assertEqual(view["goal"]["title_cn"], "满仓战役（科技先行）")

    def test_runner_syncs_science_and_warehouse_from_observation(self):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140)
        runner = run_brain.NervousRunner(
            None, None, hip, None, None,
            hud_state_path=False, hud_events_path=False, escalation_path=False,
        )
        home = _home(
            nearby=[{"prefab": "researchlab", "dist": 2.0, "x": 1.0, "z": 1.0}],
            has_science_machine=True,
            warehouse_used=60, warehouse_capacity=60,
            warehouse_free_slots=0, warehouse_log_partial=False,
        )
        runner._sync_goal_truth(home)
        self.assertTrue(hip.science_machine_built)
        self.assertEqual(hip.goal["warehouse_free_slots"], 0)
        self.assertTrue(hip.goal_done())
        # 没读到仓库格数时不许把 None 写成 0
        runner._sync_goal_truth({"scene_kind": "sandbox"})
        self.assertEqual(hip.goal["warehouse_free_slots"], 0)

    def test_runner_reaches_goal_done_when_warehouse_fills(self):
        """主循环级闭环：感知到科学机器 + 仓库 0 空位 → 自动 GOAL_DONE。"""
        world = _FillWorld(frees=(5, 0))
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("tech_and_fill_warehouse", 640, batch_logs=140,
                     mode="tech_and_fill_warehouse", require_science=True)
        cb = _FillCerebellum()
        runner = run_brain.NervousRunner(
            _FillSens(world), reflex_shield.ReflexShield(), hip, cb,
            cortex.Cortex(offline=True),
            hud_state_path=False, hud_events_path=False, escalation_path=False,
            max_cycles=6,
        )
        summary = runner.run()
        self.assertEqual(summary.get("reason"), "GOAL_DONE")
        self.assertTrue(summary.get("done"))
        self.assertTrue(hip.science_machine_built)
        self.assertEqual(hip.goal["warehouse_free_slots"], 0)
        self.assertTrue(hip.goal_done())

    def test_live_stack_wires_daily_popup_hook(self):
        src = inspect.getsource(run_brain.build_live_stack)
        self.assertIn("has_daily_popup_fn", src)
        self.assertIn("daily_popup_fn", src)
        self.assertIn("has_daily_popup_close_x", src)
        # 脊髓构造保持旧签名，旧装配单测只认这一行
        self.assertIn("ReflexShield(can_eat=False, coords=coords)", src)

    def test_live_stack_wires_announcement_popup_hook(self):
        src = inspect.getsource(run_brain.build_live_stack)
        self.assertIn("has_announcement_popup_fn", src)
        self.assertIn("announcement_popup_fn", src)
        self.assertIn("has_announcement_popup_close_x", src)
        # 公告必须挂到清面板技能和脊髓 R2 两处，且不破坏旧 ReflexShield 构造签名
        self.assertIn("announcement_popup_fn=kwargs.get(\"has_announcement_popup_fn\")",
                      inspect.getsource(SP.build_registry))
        self.assertIn("ReflexShield(can_eat=False, coords=coords)", src)


class WarehouseHydrationGuardTests(unittest.TestCase):
    """仓库格数只认水合后的权威读数：沙盒/未开面板的懒加载半份不许倒退覆盖。"""

    @staticmethod
    def _hip():
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("fill_warehouse", 640, batch_logs=140, mode="fill_warehouse")
        return hip

    @staticmethod
    def _runner(hip):
        return run_brain.NervousRunner(
            None, None, hip, None, None,
            hud_state_path=False, hud_events_path=False, escalation_path=False,
        )

    def test_hippocampus_can_refuse_a_decreasing_snapshot(self):
        hip = self._hip()
        hip.update_warehouse_state(30, 60, 30, log_partial=False)
        kept = hip.update_warehouse_state(19, 60, 41, allow_decrease=False)
        self.assertEqual(kept.get("warehouse_used"), 30)
        self.assertEqual(kept.get("warehouse_free_slots"), 30)
        # 默认 True 保持旧行为，既有调用零破坏
        hip.update_warehouse_state(19, 60, 41)
        self.assertEqual(hip.goal["warehouse_used"], 19)

    def test_sandbox_reading_never_overwrites_hydrated_slots(self):
        hip = self._hip()
        hip.update_warehouse_state(30, 60, 30, log_partial=False)
        self._runner(hip)._sync_goal_truth({
            "scene_kind": "sandbox", "warehouse_used": 19,
            "warehouse_capacity": 60, "warehouse_free_slots": 41,
            "warehouse_log_partial": False,
        })
        self.assertEqual(hip.goal["warehouse_used"], 30)
        self.assertEqual(hip.goal["warehouse_free_slots"], 30)
        self.assertTrue(hip.goal.get("warehouse_capacity") == 60)

    def test_home_partial_reading_does_not_regress_hydrated_slots(self):
        hip = self._hip()
        hip.update_warehouse_state(30, 60, 30, log_partial=False)
        self._runner(hip)._sync_goal_truth({
            "scene_kind": "home", "warehouse_used": 20,
            "warehouse_capacity": 60, "warehouse_free_slots": 40,
            "warehouse_log_partial": False,
        })
        self.assertEqual(hip.goal["warehouse_used"], 30)
        self.assertEqual(hip.goal["warehouse_free_slots"], 30)

    def test_home_full_reading_updates_and_completes_goal(self):
        hip = self._hip()
        hip.update_warehouse_state(30, 60, 30, log_partial=False)
        self.assertFalse(hip.goal_done())
        self._runner(hip)._sync_goal_truth({
            "scene_kind": "home", "warehouse_used": 60,
            "warehouse_capacity": 60, "warehouse_free_slots": 0,
            "warehouse_log_partial": False,
        })
        self.assertEqual(hip.goal["warehouse_used"], 60)
        self.assertEqual(hip.goal["warehouse_free_slots"], 0)
        self.assertTrue(hip.goal_done())

    def test_home_pitstop_after_deposit_syncs_authoritative_slots(self):
        """开过仓库面板（水合）后，真实读数减少也要权威落盘。"""
        world = _World(_home(
            inventory={"log": 5}, warehouse_used=40,
            warehouse_capacity=60, warehouse_free_slots=20,
        ))
        hip = self._hip()
        hip.update_warehouse_state(40, 60, 20, log_partial=False)

        def deposit(snap=None, **kwargs):
            world.snap.update({
                "warehouse_used": 30, "warehouse_capacity": 60,
                "warehouse_free_slots": 30, "warehouse_log_partial": False,
            })
            return _res(reason="入库圆木 5", delta={"deposited": 5})

        cb, _hip2 = _cb(world, {
            "warehouse_deposit": _FnSkill(deposit, "warehouse_deposit"),
        }, hip=hip)
        got = cb.home_pitstop(deposit_logs=True, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(hip.goal["warehouse_used"], 30)
        self.assertEqual(hip.goal["warehouse_free_slots"], 30)

    def test_home_pitstop_without_opening_panel_keeps_hydrated_slots(self):
        """没开仓库面板（没原木可存）时，懒加载半份读数不许倒退覆盖。"""
        world = _World(_home(
            inventory={"log": 0}, warehouse_used=20,
            warehouse_capacity=60, warehouse_free_slots=40,
        ))
        hip = self._hip()
        hip.update_warehouse_state(30, 60, 30, log_partial=False)
        called = []

        def deposit(snap=None, **kwargs):
            called.append(dict(kwargs))
            return _res(reason="入库圆木 0", delta={"deposited": 0})

        cb, _hip2 = _cb(world, {
            "warehouse_deposit": _FnSkill(deposit, "warehouse_deposit"),
        }, hip=hip)
        got = cb.home_pitstop(deposit_logs=True, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(called, [])
        self.assertEqual(hip.goal["warehouse_used"], 30)
        self.assertEqual(hip.goal["warehouse_free_slots"], 30)

    def test_home_pitstop_returns_authoritative_free_slots_for_junk_guard(self):
        """退化读数被拒后，返回给 home_pitstop 的必须是权威 free=4。

        否则 home_pitstop 会拿未开仓读到的 free=40 当仓库还有空位，
        把最后 6 格的防杂物保护绕过去。
        """
        world = _World(_home(
            inventory={"log": 0}, warehouse_used=20,
            warehouse_capacity=60, warehouse_free_slots=40,
            bag_free_slots=4,
        ))
        hip = self._hip()
        hip.update_warehouse_state(56, 60, 4, log_partial=False)
        bag = _FnSkill(None, "free_bag_slots")
        cb, _hip2 = _cb(world, {"free_bag_slots": bag}, hip=hip)
        # 退化快照被海马体拒绝，但返回值不能是退化的 40
        self.assertEqual(cb._sync_warehouse_slots(dict(world.snap)), 4)
        self.assertEqual(hip.goal["warehouse_used"], 56)
        self.assertEqual(hip.goal["warehouse_free_slots"], 4)
        got = cb.home_pitstop(deposit_logs=False, clear_junk=True, rest=False)
        self.assertTrue(got.ok, got)
        # 仓库只剩 4 格：杂物必须让路，不许调 free_bag_slots
        self.assertEqual(bag.calls, [])
        self.assertEqual(hip.goal["warehouse_free_slots"], 4)

    def test_home_pitstop_unverified_deposit_keeps_hydrated_slots(self):
        """存仓坐标未验证：根本没开面板，读数仍是半份，不许倒退。"""
        world = _World(_home(
            inventory={"log": 5}, warehouse_used=20,
            warehouse_capacity=60, warehouse_free_slots=40,
        ))
        hip = self._hip()
        hip.update_warehouse_state(30, 60, 30, log_partial=False)

        cb, _hip2 = _cb(world, {
            "warehouse_deposit": _FnSkill(
                lambda snap=None, **k: _res(
                    ok=False, code="UNVERIFIED_COORDS", reason="仓库键未验证",
                ),
                "warehouse_deposit",
            ),
        }, hip=hip)
        got = cb.home_pitstop(deposit_logs=True, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(hip.goal["warehouse_used"], 30)
        self.assertEqual(hip.goal["warehouse_free_slots"], 30)


class HomeDropSurplusPitstopTests(unittest.TestCase):
    """家园整备先丢多余半残火把：地上不占仓库格，仓库快满也照丢。"""

    @staticmethod
    def _torches(n):
        return [
            {"prefab": "torch", "slot": i, "num": 1, "bag_type": 1, "dur": 100 - i * 5}
            for i in range(n)
        ]

    def test_pitstop_drops_surplus_torches_even_when_warehouse_almost_full(self):
        world = _World(_home(
            inventory={"log": 0, "torch": 5},
            inventory_items=self._torches(5),
            bag_free_slots=5,
            warehouse={"log": 40}, warehouse_used=58,
            warehouse_capacity=60, warehouse_free_slots=2,
            warehouse_log_partial=False,
        ))
        seen = []

        def drop_fn(snap=None, **kwargs):
            seen.append(dict(snap or {}))
            return _res(reason="丢了多余火把", delta={"dropped": {"torch": 3}})

        drop = _FnSkill(drop_fn, "drop_surplus")
        junk = _FnSkill(None, "free_bag_slots")
        cb, hip = _cb(world, {"drop_surplus": drop, "free_bag_slots": junk})
        hip.set_goal("fill_warehouse", 640, batch_logs=140)
        got = cb.home_pitstop(deposit_logs=False)
        self.assertTrue(got.ok, got)
        # 仓库只剩 2 格：杂物不许抢木头槽，但火把丢地上不占仓库格，必须丢。
        self.assertEqual(junk.calls, [])
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["inventory"]["torch"], 5)

    def test_pitstop_keeps_two_torches(self):
        world = _World(_home(
            inventory={"log": 0, "torch": 2},
            inventory_items=self._torches(2),
            bag_free_slots=8,
        ))
        drop = _FnSkill(None, "drop_surplus")
        cb, _hip = _cb(world, {"drop_surplus": drop})
        cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertEqual(drop.calls, [])

    def test_pitstop_with_hand_torch_only_is_noop(self):
        # 只有手上那根（明细里没有主背包行）：不过 2 根上限，不许开包。
        world = _World(_home(
            inventory={"log": 0, "torch": 1},
            inventory_items=self._torches(1),
            equipped={"prefab": "torch", "dur": 80},
            bag_free_slots=8,
        ))
        drop = _FnSkill(None, "drop_surplus")
        cb, _hip = _cb(world, {"drop_surplus": drop})
        cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertEqual(drop.calls, [])

    def test_pitstop_without_drop_skill_is_safe(self):
        world = _World(_home(
            inventory={"log": 0, "torch": 5},
            inventory_items=self._torches(5),
            bag_free_slots=8,
        ))
        cb, _hip = _cb(world, {})
        got = cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)


class Phase7bWood10kTests(unittest.TestCase):
    """Phase 7b：wood_10k 只囤纯原木（不自动压板）+ 仓库升星扩容。"""

    # ---- 1. 海马体：wood_10k 口径 ------------------------------------------
    @staticmethod
    def _hip():
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_10k", 10000, batch_logs=80)
        return hip

    def test_goal_done_needs_pure_logs_not_boards(self):
        hip = self._hip()
        self.assertEqual(hip.goal["mode"], "wood_10k")
        self.assertFalse(hip.goal["require_science"])
        self.assertIsNone(hip.goal["wood_equivalent"])
        self.assertFalse(hip.goal_done())
        # 木板×4 只是展示折算：840 + 2290×4 = 10000，也绝不算通关。
        hip.update_warehouse_state(
            59, 60, 1, warehouse_log=840, warehouse_boards=2290,
        )
        self.assertEqual(hip.goal["wood_equivalent"], 840 + 2290 * 4)
        self.assertEqual(hip.goal["wood_equivalent"], 10000)
        self.assertFalse(hip.goal_done())
        # 纯原木口径：仓库真实原木到 1 万才算完成。
        hip.update_warehouse_state(
            59, 60, 1, warehouse_log=10000, warehouse_boards=2290,
        )
        self.assertTrue(hip.goal_done())

    def test_goal_not_done_below_ten_thousand_pure_logs(self):
        hip = self._hip()
        hip.update_warehouse_state(
            59, 60, 1, warehouse_log=840, warehouse_boards=2289,
        )
        self.assertEqual(hip.goal["wood_equivalent"], 9996)
        self.assertFalse(hip.goal_done())
        # 60 格仓库只装得下 1200 根原木：纯原木口径下没到 1 万就是没完成。
        # 装不下靠仓库升星/木箱扩容，绝不靠压板把等价数刷上去。
        logs_only = self._hip()
        logs_only.update_warehouse_state(60, 60, 0, warehouse_log=1200)
        self.assertEqual(logs_only.goal["wood_equivalent"], 1200)
        self.assertFalse(logs_only.goal_done())
        # 本轮入库原木数达标同样算完成。
        logs_only.record_deposit(10000)
        self.assertTrue(logs_only.goal_done())

    def test_no_warehouse_reading_keeps_logs_fallback(self):
        """离线旧桩从没读到仓库：wood_equivalent 是 None，退回本轮入库原木。"""
        hip = self._hip()
        self.assertIsNone(hip.goal["wood_equivalent"])
        self.assertFalse(hip.goal_done())
        hip.record_deposit(10000)
        self.assertTrue(hip.goal_done())

    def test_warehouse_reading_survives_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "memory_v2.json")
            hip = hippocampus.Hippocampus(path=path, load=False)
            hip.set_goal("wood_10k", 10000, batch_logs=80)
            hip.update_warehouse_state(
                59, 60, 1, warehouse_log=10000, warehouse_boards=0,
            )
            again = hippocampus.Hippocampus(path=path)
            self.assertEqual(again.goal["mode"], "wood_10k")
            self.assertEqual(again.goal["warehouse_log"], 10000)
            self.assertEqual(again.goal["warehouse_boards"], 0)
            self.assertEqual(again.goal["wood_equivalent"], 10000)
            self.assertTrue(again.goal_done())
            # 同名 set_goal 不从展示折算口径清零
            again.set_goal("wood_10k", 10000, batch_logs=80)
            self.assertEqual(again.goal["warehouse_log"], 10000)
            self.assertEqual(again.goal["wood_equivalent"], 10000)

    def test_partial_half_reading_does_not_regress_equivalent(self):
        hip = self._hip()
        hip.update_warehouse_state(60, 60, 0, warehouse_log=840, warehouse_boards=0)
        self.assertEqual(hip.goal["wood_equivalent"], 840)
        kept = hip.update_warehouse_state(
            19, 60, 41, warehouse_log=19, warehouse_boards=0,
            allow_decrease=False,
        )
        self.assertEqual(kept["warehouse_log"], 840)
        self.assertEqual(kept["wood_equivalent"], 840)

    def test_brief_carries_boards_and_equivalent_only_when_known(self):
        hip = self._hip()
        goal = hip.brief_for_cortex()["goal"]
        self.assertNotIn("warehouse_boards", goal)
        self.assertNotIn("wood_equivalent", goal)
        hip.update_warehouse_state(
            59, 60, 1, warehouse_log=840, warehouse_boards=2290,
        )
        goal = hip.brief_for_cortex()["goal"]
        self.assertEqual(goal["warehouse_boards"], 2290)
        self.assertEqual(goal["wood_equivalent"], 10000)
        # 展示折算到 1 万，但纯原木只有 840 根：done 必须是 False。
        self.assertFalse(goal["done"])
        hip.update_warehouse_state(
            59, 60, 1, warehouse_log=10000, warehouse_boards=2290,
        )
        self.assertTrue(hip.brief_for_cortex()["goal"]["done"])

    # ---- 2. 主循环透传 ------------------------------------------------------
    def test_resolve_goal_maps_wood_10k(self):
        self.assertEqual(
            run_brain.resolve_goal("wood_10k"), ("wood_10k", 10000, 80),
        )
        self.assertEqual(
            run_brain.resolve_goal_meta("wood_10k"), ("wood_10k", False),
        )

    @staticmethod
    def _runner(hip):
        return run_brain.NervousRunner(
            None, None, hip, None, None,
            hud_state_path=False, hud_events_path=False, escalation_path=False,
        )

    def test_runner_passes_warehouse_log_and_boards(self):
        hip = self._hip()
        self._runner(hip)._sync_goal_truth(_home(
            warehouse={"log": 840, "boards": 2290},
            warehouse_used=60, warehouse_capacity=60,
            warehouse_free_slots=0, warehouse_log_partial=False,
        ))
        self.assertEqual(hip.goal["warehouse_log"], 840)
        self.assertEqual(hip.goal["warehouse_boards"], 2290)
        self.assertEqual(hip.goal["wood_equivalent"], 10000)
        # 木板不计入通关：真实仓库原木 840 根仍没完成。
        self.assertFalse(hip.goal_done())
        self._runner(hip)._sync_goal_truth(_home(
            warehouse={"log": 10000, "boards": 2290},
            warehouse_used=60, warehouse_capacity=60,
            warehouse_free_slots=0, warehouse_log_partial=False,
        ))
        self.assertEqual(hip.goal["warehouse_log"], 10000)
        self.assertTrue(hip.goal_done())

    def test_runner_half_read_does_not_regress_equivalent(self):
        hip = self._hip()
        runner = self._runner(hip)
        runner._sync_goal_truth(_home(
            warehouse={"log": 840, "boards": 0},
            warehouse_used=60, warehouse_capacity=60,
            warehouse_free_slots=0, warehouse_log_partial=False,
        ))
        runner._sync_goal_truth(_home(
            warehouse={"log": 19, "boards": 0},
            warehouse_used=19, warehouse_capacity=60,
            warehouse_free_slots=41, warehouse_log_partial=False,
        ))
        self.assertEqual(hip.goal["warehouse_log"], 840)
        self.assertEqual(hip.goal["wood_equivalent"], 840)

    # ---- 3. 家园整备：存板 + 自动压板 --------------------------------------
    def test_pitstop_deposits_carried_boards(self):
        world = _World(_home(
            inventory={"log": 0, "boards": 10},
            inventory_items=[
                {"prefab": "boards", "slot": 0, "num": 10, "bag_type": 1},
            ],
            bag_free_slots=8, warehouse={"log": 40, "boards": 0},
            warehouse_used=50, warehouse_capacity=60,
            warehouse_free_slots=10, warehouse_log_partial=False,
        ))
        seen = []

        def deposit(snap=None, **kwargs):
            seen.append(dict(kwargs))
            world.snap["inventory"]["boards"] = 0
            return _res(delta={"deposited": 0, "junk": {"boards": 10}})

        cb, hip = _cb(world, {
            "warehouse_deposit": _FnSkill(deposit, "warehouse_deposit"),
        })
        hip.set_goal("wood_10k", 10000, batch_logs=80)
        got = cb.home_pitstop(deposit_logs=True, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(seen[0].get("targets"), ["boards"])
        self.assertEqual(got.delta["boards_deposited"], 10)

    def test_pitstop_never_auto_compresses_on_wood_10k_full_warehouse(self):
        """用户明确要求：wood_10k 满仓默认绝不自动压板，只有显式 True 才压。"""
        world = _World(_home(
            inventory={"log": 0},
            inventory_items=[],
            bag_free_slots=8,
            warehouse={"log": 840, "boards": 0},
            warehouse_used=60, warehouse_capacity=60,
            warehouse_free_slots=0, warehouse_log_partial=False,
        ))
        calls = {"compress": 0}

        def compress_fn(snap=None, **kwargs):
            calls["compress"] += 1
            return _res(ok=False, code="NO_TARGET", reason="不该被自动调用")

        cb, hip = _cb(world, {
            "compress_logs": _FnSkill(compress_fn, "compress_logs"),
        })
        hip.set_goal("wood_10k", 10000, batch_logs=80)
        got = cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(calls["compress"], 0)
        self.assertEqual(got.delta["compressed"], 0)
        self.assertEqual(got.delta["boards_deposited"], 0)
        # 只有调用方显式 compress_logs=True 才允许压。
        cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False,
                        compress_logs=True)
        self.assertEqual(calls["compress"], 1)

    def test_pitstop_does_not_compress_for_old_logs_goal(self):
        world = _World(_home(
            inventory={"log": 0}, inventory_items=[], bag_free_slots=8,
            warehouse={"log": 840}, warehouse_used=60,
            warehouse_capacity=60, warehouse_free_slots=0,
            warehouse_log_partial=False,
        ))
        calls = {"compress": 0}

        def compress_fn(snap=None, **kwargs):
            calls["compress"] += 1
            return _res(delta={"boards_crafted": 10, "logs_consumed": 40})

        cb, hip = _cb(world, {
            "compress_logs": _FnSkill(compress_fn, "compress_logs"),
        })
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        got = cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(calls["compress"], 0)

    def test_pitstop_compress_defaults_off_even_with_warehouse_room(self):
        world = _World(_home(
            inventory={"log": 0}, inventory_items=[], bag_free_slots=8,
            warehouse={"log": 840}, warehouse_used=48,
            warehouse_capacity=60, warehouse_free_slots=12,
            warehouse_log_partial=False,
        ))
        calls = {"compress": 0}

        def compress_fn(snap=None, **kwargs):
            calls["compress"] += 1
            return _res(delta={"boards_crafted": 10, "logs_consumed": 40})

        cb, hip = _cb(world, {
            "compress_logs": _FnSkill(compress_fn, "compress_logs"),
        })
        hip.set_goal("wood_10k", 10000, batch_logs=80)
        cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertEqual(calls["compress"], 0)

    def test_pitstop_explicit_compress_flag_overrides_goal_mode(self):
        """显式 compress_logs=True 时旧目标也压；显式 False 时 wood_10k 也不压。"""
        world = _World(_home(
            inventory={"log": 0}, inventory_items=[], bag_free_slots=8,
            warehouse={"log": 840}, warehouse_used=60,
            warehouse_capacity=60, warehouse_free_slots=0,
            warehouse_log_partial=False,
        ))
        calls = {"compress": 0}

        def compress_fn(snap=None, **kwargs):
            calls["compress"] += 1
            return _res(ok=False, code="NO_TARGET", reason="没料")

        cb, hip = _cb(world, {
            "compress_logs": _FnSkill(compress_fn, "compress_logs"),
        })
        hip.set_goal("wood_2_stacks", 40, batch_logs=40)
        cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertEqual(calls["compress"], 0)
        cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False,
                        compress_logs=True)
        self.assertEqual(calls["compress"], 1)

        calls["compress"] = 0
        hip.set_goal("wood_10k", 10000, batch_logs=80)
        cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False,
                        compress_logs=False)
        self.assertEqual(calls["compress"], 0)

    # ---- 4. 皮层：wood_10k 规划 --------------------------------------------
    def test_home_plan_never_dispatches_compress_logs_for_wood_10k(self):
        """仓库满到 0 格、纯原木 840 根，_home_plan 也绝不自动派 compress_logs。"""
        hip = self._hip()
        hip.update_warehouse_state(60, 60, 0, warehouse_log=840, warehouse_boards=0)
        obs = _home(
            inventory={"log": 0, "boards": 0, "axe": 1, "torch": 1},
            bag_free_slots=8,
            warehouse={"log": 840}, warehouse_used=60,
            warehouse_capacity=60, warehouse_free_slots=0,
            warehouse_log_partial=False,
        )
        plan = cortex.fallback_plan(obs, hip)
        tools = [s["tool"] for s in plan["plan"]]
        self.assertNotIn("compress_logs", tools)
        self.assertEqual(tools, ["travel"])
        self.assertEqual(plan["plan"][0]["args"], {"dest": "sandbox"})

    def test_home_plan_deposits_boards_before_anything_else(self):
        hip = self._hip()
        hip.update_warehouse_state(30, 60, 30, warehouse_log=200, warehouse_boards=0)
        obs = _home(
            inventory={"log": 0, "boards": 10}, bag_free_slots=8,
            warehouse={"log": 200}, warehouse_used=30,
            warehouse_capacity=60, warehouse_free_slots=30,
            warehouse_log_partial=False,
        )
        plan = cortex.fallback_plan(obs, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]], ["home_pitstop"])

    def test_home_plan_deposits_logs_before_compressing(self):
        """身上还有原木时先入库，不许先压板再背着原木出沙盒。"""
        hip = self._hip()
        hip.update_warehouse_state(60, 60, 0, warehouse_log=840, warehouse_boards=0)
        obs = _home(
            inventory={"log": 20, "boards": 0}, bag_free_slots=8,
            warehouse={"log": 840}, warehouse_used=60,
            warehouse_capacity=60, warehouse_free_slots=0,
            warehouse_log_partial=False,
        )
        plan = cortex.fallback_plan(obs, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]], ["home_pitstop"])

    def test_wood_10k_harvest_step_uses_big_batch(self):
        hip = self._hip()
        args = cortex._harvest_step(hip)["args"]
        self.assertEqual(args["target_logs"], 80)
        self.assertEqual(args["max_trees"], 16)
        # 仓库只剩 2 格：不放大批量，回到 8 棵，别砍没处放的木头。
        hip.update_warehouse_state(58, 60, 2, warehouse_log=600)
        args = cortex._harvest_step(hip)["args"]
        self.assertEqual(args["target_logs"], 80)
        self.assertEqual(args["max_trees"], 8)

    # ---- 4b. wood_10k 无甲早回城护栏 ----------------------------------------
    @staticmethod
    def _sandbox_armor_obs(**over):
        obs = _sandbox(
            inventory={
                "cutgrass": 6, "twigs": 20, "flint": 3,
                "axe": 1, "torch": 1, "log": 20,
            },
            inventory_items=[],
            equipped={"prefab": "axe", "dur": 10},
            body_armor=None,
            choppable_trees=[_tree(1, 2.0, 0.0)],
        )
        obs.update(over)
        return obs

    def test_wood_10k_science_ready_no_armor_banks_at_one_log_stack(self):
        """科学机器已就绪、无甲、草够、身上 20 根原木：不等 80 根，立刻回城。"""
        hip = self._hip()
        hip.science_machine_built = True
        obs = self._sandbox_armor_obs()
        plan = cortex.fallback_plan(obs, hip)
        self.assertEqual([s["tool"] for s in plan["plan"]],
                         ["travel", "home_pitstop"])
        self.assertEqual(plan["plan"][0]["args"], {"dest": "home"})

    def test_wood_10k_with_wood_armor_keeps_harvesting_to_batch(self):
        """已穿木甲或背包已有木甲：不提前在 20 根回城，继续凑 batch_logs=80。"""
        hip = self._hip()
        hip.science_machine_built = True
        cases = (
            ("worn", {"body_armor": {
                "prefab": "armorwood", "equip_slot": 2,
            }}),
            ("bag", {"inventory": {
                "cutgrass": 6, "twigs": 20, "flint": 3,
                "axe": 1, "torch": 1, "log": 20, "armorwood": 1,
            }}),
        )
        for name, over in cases:
            with self.subTest(case=name):
                obs = self._sandbox_armor_obs(**over)
                self.assertFalse(cortex._should_bank(obs, hip))
                plan = cortex.fallback_plan(obs, hip)
                tools = [s["tool"] for s in plan["plan"]]
                self.assertNotIn("home_pitstop", tools)
                self.assertNotIn(
                    {"tool": "travel", "args": {"dest": "home"}}, plan["plan"],
                )
                self.assertIn("harvest_forest", tools)

    def test_wood_10k_early_bank_waits_for_grass_and_one_stack(self):
        """草不足 6 或原木不足一组 20：不提前回城，先补草或砍够 1 组。"""
        hip = self._hip()
        hip.science_machine_built = True
        cases = (
            ("grass_short", {"inventory": {
                "cutgrass": 5, "twigs": 20, "flint": 3,
                "axe": 1, "torch": 1, "log": 20,
            }}),
            ("log_short", {"inventory": {
                "cutgrass": 6, "twigs": 20, "flint": 3,
                "axe": 1, "torch": 1, "log": 19,
            }}),
        )
        for name, over in cases:
            with self.subTest(case=name):
                obs = self._sandbox_armor_obs(**over)
                self.assertFalse(cortex._should_bank(obs, hip))
                plan = cortex.fallback_plan(obs, hip)
                tools = [s["tool"] for s in plan["plan"]]
                self.assertNotIn("home_pitstop", tools)
                self.assertNotIn(
                    {"tool": "travel", "args": {"dest": "home"}}, plan["plan"],
                )

    def test_wood_10k_without_science_does_not_early_bank(self):
        """科学机器还没造好时，不启用 wood_10k 无甲早回城护栏。"""
        hip = self._hip()
        self.assertFalse(hip.science_machine_built)
        obs = self._sandbox_armor_obs()
        self.assertFalse(cortex._should_bank(obs, hip))
        plan = cortex.fallback_plan(obs, hip)
        tools = [s["tool"] for s in plan["plan"]]
        self.assertNotIn("home_pitstop", tools)

    def test_other_modes_do_not_early_bank_at_one_log_stack(self):
        """非 wood_10k（wood_20_stacks，batch_logs=40）不受早回城护栏影响。"""
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_20_stacks", 400, batch_logs=40)
        hip.science_machine_built = True
        obs = self._sandbox_armor_obs()
        self.assertFalse(cortex._should_bank(obs, hip))
        plan = cortex.fallback_plan(obs, hip)
        tools = [s["tool"] for s in plan["plan"]]
        self.assertNotIn("home_pitstop", tools)
        self.assertNotIn(
            {"tool": "travel", "args": {"dest": "home"}}, plan["plan"],
        )
        self.assertIn("harvest_forest", tools)

    def test_cortex_accepts_new_macros_and_prompt_documents_wood_10k(self):
        for name in ("compress_logs", "upgrade_warehouse"):
            self.assertIn(name, cortex.MACRO_NAMES)
            self.assertIn(name, muscle_memory.MACRO_NAMES)
        packed = cortex._pack("t", "continue", [
            {"tool": "compress_logs", "args": {"max_boards": 10}},
            {"tool": "upgrade_warehouse", "args": {}},
        ])
        self.assertEqual([s["tool"] for s in packed["plan"]],
                         ["compress_logs", "upgrade_warehouse"])
        text = cortex.SYSTEM_PROMPT
        for needle in ("wood_10k", "deposited_logs", "warehouse_log",
                       "upgrade_warehouse", "升星", "木箱"):
            self.assertIn(needle, text)
        # 自动压缩引导必须彻底删掉：wood_10k 只囤纯原木。
        for banned in ("2 倍", "压板腾格", "wood_equivalent",
                       "必须在家园把原木压成木板"):
            self.assertNotIn(banned, text)
        self.assertIn("绝不把原木压成木板", text)
        self.assertIn("模型永不主动派", text)

    # ---- 5. 小脑宏：compress_logs / upgrade_warehouse ----------------------
    def test_run_macro_compress_logs_deposits_boards(self):
        world = _World(_home(
            inventory={"log": 0}, inventory_items=[], bag_free_slots=8,
            warehouse={"log": 840}, warehouse_used=60,
            warehouse_capacity=60, warehouse_free_slots=0,
            warehouse_log_partial=False,
        ))
        calls = {"compress": [], "targets": []}

        def compress_fn(snap=None, **kwargs):
            calls["compress"].append(dict(kwargs))
            return _res(delta={"boards_crafted": 10, "logs_consumed": 40})

        def deposit(snap=None, **kwargs):
            calls["targets"].append(list(kwargs.get("targets") or []))
            return _res(delta={"deposited": 0, "junk": {"boards": 10}})

        cb, hip = _cb(world, {
            "compress_logs": _FnSkill(compress_fn, "compress_logs"),
            "warehouse_deposit": _FnSkill(deposit, "warehouse_deposit"),
        })
        hip.set_goal("wood_10k", 10000, batch_logs=80)
        got = cb.run_macro("compress_logs", {"max_boards": 10})
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(calls["compress"][0]["max_batch"], 10)
        self.assertEqual(calls["compress"][0]["keep_logs"], 40)
        self.assertEqual(calls["targets"], [["boards"]])
        self.assertEqual(got.delta["boards_crafted"], 10)

    def test_run_macro_compress_logs_wrong_scene(self):
        world = _World(_sandbox(inventory={"log": 100}))
        called = []
        cb, hip = _cb(world, {
            "compress_logs": _FnSkill(
                lambda snap=None, **k: called.append(1) or _res(),
                "compress_logs"),
        })
        got = cb.run_macro("compress_logs", {})
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "WRONG_SCENE")
        self.assertEqual(called, [])

    def test_run_macro_upgrade_warehouse_reports_failure(self):
        world = _World(_home(inventory={"log": 0}))
        cb, hip = _cb(world, {
            "upgrade_warehouse": _FnSkill(
                lambda snap=None, **k: _res(
                    ok=False, code="STUCK", reason="容量没有上升"),
                "upgrade_warehouse"),
        })
        got = cb.run_macro("upgrade_warehouse", {})
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "BLOCKED")
        self.assertIn("容量没有上升", got.summary)

    def test_run_macro_upgrade_warehouse_success_syncs_slots(self):
        world = _World(_home(
            inventory={"log": 0}, warehouse_used=60,
            warehouse_capacity=70, warehouse_free_slots=10,
            warehouse_log_partial=False,
        ))
        cb, hip = _cb(world, {
            "upgrade_warehouse": _FnSkill(
                lambda snap=None, **k: _res(delta={
                    "warehouse_capacity_before": 60,
                    "warehouse_capacity_after": 70,
                }),
                "upgrade_warehouse"),
        })
        hip.set_goal("wood_10k", 10000, batch_logs=80)
        got = cb.run_macro("upgrade_warehouse", {})
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(hip.goal["warehouse_capacity"], 70)


class GatherUpgradeMaterialTests(unittest.TestCase):
    """Phase 7b 升级料：野胡萝卜 / 便便 / 捕蝶，以及 gather_upgrade_materials 宏。"""

    # ---- 1. 名字匹配与注册 ----------------------------------------------
    def test_gather_carrot_matches_wild_carrot_only(self):
        ok = SP._gather_name_ok
        for name in ("carrot", "carrot_planted", "CARROT_PLANTED", "ds_carrot_basic"):
            self.assertTrue(ok("carrot", name), name)
        for name in ("carrot_seeds", "carrot_cooked", "oversized_carrot",
                     "carrot_seed_build"):
            self.assertFalse(ok("carrot", name), name)

    def test_gather_poop_matches_poop_and_manure_only(self):
        ok = SP._gather_name_ok
        for name in ("poop", "manure", "POOP", "ds_poop_build", "manure_basic"):
            self.assertTrue(ok("poop", name), name)
        for name in ("poop_gun", "redpoop", "red_poop", "butterflywings"):
            self.assertFalse(ok("poop", name), name)

    def test_gather_nearest_skips_seeds_cooked_and_poop_gun(self):
        snap = _sandbox(nearby=[
            _unit(1, "carrot_seeds", 2.0, 0.0, 2.0),
            _unit(2, "carrot_cooked", 3.0, 0.0, 3.0),
            _unit(3, "carrot_planted", 8.0, 0.0, 8.0),
        ])
        carrot = SP.GatherSkill("gather_carrot", "carrot", now_fn=lambda: 5000.0)
        self.assertEqual(carrot._nearest(snap, 5000.0)["id"], 3)
        snap = _sandbox(nearby=[
            _unit(1, "poop_gun", 2.0, 0.0, 2.0),
            _unit(2, "redpoop", 3.0, 0.0, 3.0),
            _unit(3, "manure", 9.0, 0.0, 9.0),
        ])
        poop = SP.GatherSkill("gather_poop", "poop", now_fn=lambda: 5000.0)
        self.assertEqual(poop._nearest(snap, 5000.0)["id"], 3)

    def test_gather_carrot_collects_and_verifies_delta(self):
        world = _World(_sandbox(nearby=[_unit(1, "carrot_planted", 5.0, 0.0, 5.0)]))
        taps = []
        skill = SP.GatherSkill(
            "gather_carrot", "carrot", tap_fn=lambda x, y: taps.append((x, y)),
            move_skill=_Move(world), now_fn=lambda: 5000.0,
            read_full_fn=lambda: {"inventory": {"carrot": 1}},
        )
        got = skill.execute(world.snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta.get("carrot"), 1)
        self.assertTrue(taps)

    def test_protected_prefabs_and_registry_cover_upgrade_gather(self):
        self.assertIn("butterflywings", SP.PROTECTED_PREFABS)
        self.assertIn("carrot", SP.PROTECTED_PREFABS)
        reg = SP.build_registry()
        self.assertIsInstance(reg.get("gather_carrot"), SP.GatherSkill)
        self.assertIsInstance(reg.get("gather_poop"), SP.GatherSkill)
        self.assertEqual(reg.get("gather_carrot").prefab, "carrot")
        self.assertEqual(reg.get("gather_poop").prefab, "poop")
        hunt = reg.get("hunt_butterfly")
        self.assertIsInstance(hunt, SP.HuntButterflySkill)
        # 三个技能共用同一份探图/空气墙，绝不各记一套。
        self.assertIs(hunt.explorer, reg.get("woodcut").explorer)
        self.assertIs(hunt.walls, reg.get("woodcut").walls)
        self.assertIs(reg.get("gather_carrot").explorer, hunt.explorer)


class _HuntRig(object):
    """捕蝶单测的假现场：read_full 按队列吐快照，move 更新共享坐标。"""

    def __init__(self, snap, snaps=None):
        self.snap = snap
        self.snaps = list(snaps or [])
        self.taps = []
        self.walks = []

    def read_full(self):
        if self.snaps:
            return self.snaps.pop(0)
        return self.snap

    def read_fast(self):
        return {"position": self.snap.get("position")}

    def tap(self, x, y=None):
        self.taps.append((x, y))

    def skill(self, move=True, **kwargs):
        rig = self

        class _M(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                z = target[2] if len(target) > 2 else target[1]
                rig.walks.append([float(target[0]), float(z)])
                rig.snap["position"] = [float(target[0]), 0.0, float(z)]
                return {"ok": True, "arrived": True, "dist": 0.4}

        return SP.HuntButterflySkill(
            tap_fn=rig.tap, move_skill=_M() if move else None,
            read_fast_fn=rig.read_fast, read_full_fn=rig.read_full,
            now_fn=lambda: 5000.0, explorer=SP.MapExplorer(cell_size=16.0),
            **kwargs
        )


class HuntButterflySkillTests(unittest.TestCase):
    """捕蝶：先捡地上翅膀，再扑被动蝴蝶后捡掉落，最后漫游；月光蝶不算。"""

    def test_dropped_wings_picked_first(self):
        snap = _sandbox(nearby=[_unit(5, "butterflywings", 6.0, 0.0, 6.0)])
        rig = _HuntRig(snap, snaps=[{"inventory": {"butterflywings": 1}, "nearby": []}])
        got = rig.skill().execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertEqual(got.delta.get("butterflywings"), 1)
        self.assertEqual(rig.walks, [[6.0, 0.0]])
        self.assertEqual(rig.taps, [SP.INTERACT_BTN])

    def test_kill_butterfly_then_pick_dropped_wings(self):
        butterfly = _unit(1, "butterfly", 4.0, 0.0, 4.0)
        wings = _unit(2, "butterflywings", 4.5, 0.0, 4.5)
        snap = _sandbox(nearby=[butterfly])
        rig = _HuntRig(snap, snaps=[
            {"position": [0.0, 0.0, 0.0], "inventory": {"butterflywings": 0},
             "nearby": [wings]},
            {"position": [4.5, 0.0, 0.0], "inventory": {"butterflywings": 1},
             "nearby": []},
        ])
        got = rig.skill().execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta.get("butterflywings"), 1)
        # 先走到蝴蝶 2 格内普攻，再走 1.2 格捡掉落。
        self.assertEqual(rig.walks[0], [4.0, 0.0])
        self.assertEqual(rig.walks[1], [4.5, 0.0])
        self.assertEqual(len(rig.taps), 2)
        self.assertEqual(rig.taps[0], SP.ATTACK_BTN)
        self.assertEqual(rig.taps[1], SP.INTERACT_BTN)

    def test_verified_attack_button_wins_over_constant(self):
        class _Coords(object):
            def verified(self, key):
                return key == "btn_attack"

            def get(self, key):
                return (2222, 333)

        snap = _sandbox(nearby=[_unit(1, "butterfly", 4.0, 0.0, 4.0)])
        rig = _HuntRig(snap, snaps=[
            {"position": [0.0, 0.0, 0.0], "inventory": {"butterflywings": 1},
             "nearby": []},
        ])
        got = rig.skill(move=False, coords=_Coords()).execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(rig.taps, [(2222, 333)])

    def test_moonbutterfly_and_its_wings_are_not_hunted(self):
        snap = _sandbox(nearby=[
            _unit(1, "moonbutterfly", 3.0, 0.0, 3.0),
            _unit(2, "moonbutterflywings", 4.0, 0.0, 4.0),
        ])
        rig = _HuntRig(snap)
        got = rig.skill(move=False).execute(snap)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertFalse(got.ok)
        self.assertEqual(rig.taps, [])
        self.assertEqual(rig.walks, [])

    def test_butterfly_in_nest_zone_is_skipped(self):
        nest = {"id": 9, "prefab": "spider_cocoon", "cls": "UnitCampItem",
                "actions": [6], "dist": 2.0, "x": 3.0, "z": 0.0}
        near = _unit(1, "butterfly", 3.0, 0.0, 3.0)
        safe = _unit(2, "butterfly", -20.0, 0.0, 20.0)
        snap = _sandbox(nearby=[nest, near, safe])
        rig = _HuntRig(snap, snaps=[
            {"inventory": {"butterflywings": 1}, "nearby": []},
        ])
        got = rig.skill().execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(rig.walks[0], [-20.0, 0.0])

    def test_missed_butterfly_blacklisted_45s(self):
        snap = _sandbox(nearby=[_unit(1, "butterfly", 4.0, 0.0, 4.0)])
        rig = _HuntRig(snap, snaps=[
            {"position": [0.0, 0.0, 0.0], "inventory": {"butterflywings": 0},
             "nearby": []},
        ])
        skill = rig.skill(move=False)
        got = skill.execute(snap)
        self.assertEqual(got.code, "NO_TARGET")
        self.assertTrue(got.retryable)
        self.assertAlmostEqual(skill.blacklist[1], 5045.0)
        # 拉黑期内再调：不重复走过去扑同一只。
        walks = list(rig.walks)
        again = skill.execute(snap)
        self.assertEqual(again.code, "NO_TARGET")
        self.assertEqual(rig.walks, walks)

    def test_roams_toward_frontier_when_no_butterfly(self):
        snap = _sandbox(nearby=[])
        rig = _HuntRig(snap)
        got = rig.skill().execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertGreaterEqual(got.delta.get("roam_dist"), 3.0)
        self.assertTrue(rig.walks)

    def test_roam_prefers_nearby_flower(self):
        flower = _unit(7, "flower", 8.0, 0.0, 8.0)
        snap = _sandbox(nearby=[flower])
        rig = _HuntRig(snap)
        got = rig.skill().execute(snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(rig.walks[0], [8.0, 0.0])


class GatherUpgradeMaterialsMacroTests(unittest.TestCase):
    """gather_upgrade_materials：背包+仓库合并计数、逐项收集、反射即停。"""

    @staticmethod
    def _world(**over):
        snap = _sandbox(inventory={"carrot": 0, "butterflywings": 0},
                        warehouse={"log": 0})
        snap.update(over)
        return _World(snap)

    def test_multi_target_collects_until_done_and_counts_warehouse(self):
        world = self._world(inventory={"carrot": 1, "butterflywings": 0},
                            warehouse={"log": 0, "carrot": 1})
        calls = []

        def carrot(snap=None, **kwargs):
            calls.append("carrot")
            inv = world.snap["inventory"]
            inv["carrot"] = int(inv.get("carrot") or 0) + 1
            return _res(delta={"carrot": 1})

        def wings(snap=None, **kwargs):
            calls.append("wings")
            inv = world.snap["inventory"]
            inv["butterflywings"] = int(inv.get("butterflywings") or 0) + 1
            return _res(delta={"butterflywings": 1})

        cb, _hip = _cb(world, {
            "gather_carrot": _FnSkill(carrot, "gather_carrot"),
            "hunt_butterfly": _FnSkill(wings, "hunt_butterfly"),
        })
        got = cb.gather_upgrade_materials({"carrot": 3, "butterflywings": 2})
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        # 仓库已有 1 根胡萝卜、背包 1 根：只补 1 根，绝不重复采满。
        self.assertEqual(got.delta["collected"], {"carrot": 1, "butterflywings": 2})
        self.assertEqual(got.delta["remaining"], {})
        self.assertEqual(calls, ["carrot", "wings", "wings"])
        self.assertEqual(got.steps, 3)

    def test_warehouse_stock_already_met_returns_done_without_skill(self):
        world = self._world(warehouse={"log": 0, "carrot": 3})
        carrot = _FnSkill(name="gather_carrot")
        cb, _hip = _cb(world, {"gather_carrot": carrot})
        got = cb.gather_upgrade_materials({"carrot": 3})
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(got.delta, {"collected": {}, "remaining": {}})
        self.assertEqual(carrot.calls, [])
        self.assertEqual(got.steps, 0)

    def test_empty_targets_is_done(self):
        world = self._world()
        cb, _hip = _cb(world, {})
        got = cb.gather_upgrade_materials({})
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")

    def test_home_scene_is_wrong_scene(self):
        world = _World(_home())
        cb, _hip = _cb(world, {})
        got = cb.gather_upgrade_materials({"carrot": 3})
        self.assertEqual(got.stop_reason, "WRONG_SCENE")

    def test_reflex_aborts_before_any_collection(self):
        world = self._world(hp=55)
        carrot = _FnSkill(name="gather_carrot")
        escape = _FnSkill(name="escape_home")
        cb, hip = _cb(world, {
            "gather_carrot": carrot, "escape_home": escape,
        })
        got = cb.gather_upgrade_materials({"carrot": 3})
        self.assertFalse(got.ok)
        self.assertEqual(got.stop_reason, "REFLEX")
        self.assertEqual(got.reflex.action, "escape_home")
        self.assertEqual(carrot.calls, [])
        self.assertEqual(len(escape.calls), 1)
        self.assertGreaterEqual(hip.stats.get("reflex_interrupts", 0), 1)

    def test_bag_full_stops_when_no_stack_to_add(self):
        world = self._world(bag_free_slots=0, inventory={"axe": 1})
        carrot = _FnSkill(name="gather_carrot")
        cb, _hip = _cb(world, {"gather_carrot": carrot})
        got = cb.gather_upgrade_materials({"carrot": 3})
        self.assertEqual(got.stop_reason, "BAG_FULL")
        self.assertFalse(got.ok)
        self.assertEqual(carrot.calls, [])
        self.assertEqual(got.delta["remaining"], {"carrot": 3})

    def test_bag_full_still_collects_into_existing_stack(self):
        world = self._world(bag_free_slots=0, inventory={"carrot": 1})

        def carrot(snap=None, **kwargs):
            world.snap["inventory"]["carrot"] = 2
            return _res(delta={"carrot": 1})

        cb, _hip = _cb(world, {"gather_carrot": _FnSkill(carrot, "gather_carrot")})
        got = cb.gather_upgrade_materials({"carrot": 2})
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(got.delta["collected"], {"carrot": 1})

    def test_three_failures_skip_to_next_target(self):
        world = self._world()
        calls = []

        def carrot(snap=None, **kwargs):
            calls.append("carrot")
            return _res(ok=False, code="NO_TARGET", reason="附近没胡萝卜")

        def wings(snap=None, **kwargs):
            calls.append("wings")
            world.snap["inventory"]["butterflywings"] = 1
            return _res(delta={"butterflywings": 1})

        cb, _hip = _cb(world, {
            "gather_carrot": _FnSkill(carrot, "gather_carrot"),
            "hunt_butterfly": _FnSkill(wings, "hunt_butterfly"),
        })
        got = cb.gather_upgrade_materials(
            {"carrot": 2, "butterflywings": 1}, max_steps=6,
        )
        self.assertEqual(got.stop_reason, "NO_TARGET")
        self.assertEqual(calls.count("carrot"), 3)
        self.assertEqual(calls.count("wings"), 1)
        self.assertEqual(got.delta["remaining"], {"carrot": 2})
        self.assertEqual(got.delta["collected"], {"butterflywings": 1})

    def test_unregistered_skill_skips_target(self):
        world = self._world()
        cb, _hip = _cb(world, {})
        got = cb.gather_upgrade_materials({"carrot": 2})
        self.assertEqual(got.stop_reason, "NO_TARGET")
        self.assertEqual(got.delta["remaining"], {"carrot": 2})

    def test_run_macro_dispatches_gather_upgrade_materials(self):
        world = self._world(inventory={"carrot": 1})

        def carrot(snap=None, **kwargs):
            world.snap["inventory"]["carrot"] = 2
            return _res(delta={"carrot": 1})

        cb, _hip = _cb(world, {"gather_carrot": _FnSkill(carrot, "gather_carrot")})
        got = cb.run_macro("gather_upgrade_materials", {"targets": {"carrot": 2}})
        self.assertTrue(got.ok, got)
        self.assertEqual(got.stop_reason, "DONE")
        self.assertEqual(got.delta["collected"], {"carrot": 1})


class TorchSheathOnPitstopAndTravelTests(unittest.TestCase):
    """实机第 12~16 轮：夜里举火把守完直接撤离回家，没走天亮 `_sheath_torch_at_dawn`。

    第 14 轮白天再下沙盒时手里还举着那根燃烧的火把，一路空烧耐久，还在树旁
    显示「点燃」。两处兜底：回城整备完收火把；白天/黄昏进沙盒落地就收火把。
    黑夜/临夜绝不收——收火把等于喂查理，烧光耐久也比熄火强。
    """

    def _equip(self):
        class _Equip(object):
            def __init__(self):
                self.calls = []

            def execute(self, prefab, snap=None, **kwargs):
                self.calls.append(prefab)
                if isinstance(snap, dict):
                    snap["equipped"] = {"prefab": prefab, "dur": 40}
                return _res(reason="换上 %s" % prefab)

        return _Equip()

    @staticmethod
    def _enter(snap=None, **kwargs):
        if isinstance(snap, dict):
            snap["scene_kind"] = "sandbox"
        return _res(reason="进沙盒")

    def test_home_pitstop_sheaths_hand_torch_before_next_trip(self):
        world = _World(_home(
            inventory={"log": 0, "axe": 1, "goldenaxe": 1, "torch": 1},
            equipped={"prefab": "torch", "dur": 90},
            bag_free_slots=8,
        ))
        equip = self._equip()
        cb, _hip = _cb(world, {"equip": equip})
        got = cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        # 优先进阶斧，其次普通斧；手里那根火把回包里，不再扛着出门。
        self.assertEqual(equip.calls, ["goldenaxe"])
        self.assertEqual(world.snap["equipped"]["prefab"], "goldenaxe")

    def test_home_pitstop_without_axe_keeps_torch_silently(self):
        # 没斧/没 equip 科技时 `_sheath_torch` 静默失败，整备照样算完成。
        world = _World(_home(
            inventory={"log": 0, "torch": 1},
            equipped={"prefab": "torch", "dur": 90},
        ))
        equip = self._equip()
        cb, _hip = _cb(world, {"equip": equip})
        got = cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(equip.calls, [])
        self.assertEqual(world.snap["equipped"]["prefab"], "torch")
        # 连 equip 技能都没注册的轻量离线桩也不许被打红。
        bare = _World(_home(
            inventory={"log": 0, "axe": 1, "torch": 1},
            equipped={"prefab": "torch", "dur": 90},
        ))
        cb_bare, _hip2 = _cb(bare, {})
        self.assertTrue(cb_bare.home_pitstop(
            deposit_logs=False, clear_junk=False, rest=False).ok)
        self.assertEqual(bare.snap["equipped"]["prefab"], "torch")

    def test_travel_sandbox_by_day_and_dusk_sheaths_torch(self):
        for phase, deg in (("day", 200.0), ("dusk", 60.0)):
            world = _World(_home(
                inventory={"log": 0, "axe": 1, "goldenaxe": 1, "torch": 1},
                equipped={"prefab": "torch", "dur": 90},
            ))
            world.clock["phase"] = phase
            world.clock["deg_to_night"] = deg
            equip = self._equip()
            cb, _hip = _cb(world, {
                "enter_sandbox": _FnSkill(self._enter, "enter_sandbox"),
                "equip": equip,
            })
            got = cb.travel("sandbox")
            self.assertTrue(got.ok, (phase, got.summary))
            self.assertEqual(equip.calls, ["goldenaxe"], phase)
            self.assertEqual(world.snap["equipped"]["prefab"], "goldenaxe", phase)

    def test_travel_sandbox_at_night_and_imminent_night_keeps_torch(self):
        for phase in ("night", "imminent_night"):
            world = _World(_home(
                inventory={"log": 0, "axe": 1, "goldenaxe": 1, "torch": 1},
                equipped={"prefab": "torch", "dur": 90},
            ))
            world.clock["phase"] = phase
            world.clock["deg_to_night"] = 0.0
            equip = self._equip()
            cb, _hip = _cb(world, {
                "enter_sandbox": _FnSkill(self._enter, "enter_sandbox"),
                "equip": equip,
            })
            got = cb.travel("sandbox")
            self.assertTrue(got.ok, (phase, got.summary))
            self.assertEqual(equip.calls, [], phase)
            self.assertEqual(world.snap["equipped"]["prefab"], "torch", phase)

    def test_travel_sandbox_leaves_axe_alone(self):
        world = _World(_home(
            inventory={"log": 0, "axe": 1, "torch": 1},
            equipped={"prefab": "axe", "dur": 40},
        ))
        equip = self._equip()
        cb, _hip = _cb(world, {
            "enter_sandbox": _FnSkill(self._enter, "enter_sandbox"),
            "equip": equip,
        })
        self.assertTrue(cb.travel("sandbox").ok)
        self.assertEqual(equip.calls, [])


class TreasureChestEnginePrefabTests(unittest.TestCase):
    """实机建成木箱后读到 {'cls': 'UnitHome', 'prefab': 'treasure_chest'}。

    早期只认不带下划线的 treasurechest，于是「木箱真造出来了但验收读不到」。
    两种写法都认，但放置态预览幽灵照旧不算。
    """

    def test_both_prefab_spellings_count_as_built(self):
        for prefab in ("treasurechest", "treasure_chest", "TREASURE_CHEST",
                       "treasure_chest_build", "ds_treasure_chest_build"):
            self.assertTrue(SP.is_treasurechest_unit({
                "cls": "UnitHome", "prefab": prefab,
            }), prefab)
        self.assertTrue(SP.is_treasurechest_unit({
            "cls": "UnitHome", "prefab": "treasure_chest", "actions": [54]}))

    def test_virtual_preview_ghost_is_not_built(self):
        for cls in ("UnitVirtual", "UnitVirtualHome", "unitvirtualhome"):
            for prefab in ("treasurechest", "treasure_chest"):
                self.assertFalse(SP.is_treasurechest_unit({
                    "cls": cls, "prefab": prefab,
                }), (cls, prefab))

    def test_other_buildings_are_not_chests(self):
        for prefab in ("campfire", "firepit", "researchlab", "chest", ""):
            self.assertFalse(SP.is_treasurechest_unit({
                "cls": "UnitHome", "prefab": prefab,
            }), prefab)
        self.assertFalse(SP.is_treasurechest_unit(None))
        self.assertFalse(SP.is_treasurechest_unit("treasure_chest"))


def _png_rgb(width, height, paint):
    """滤镜 0 的 RGB PNG。给浮动红叉单测用，不依赖 PIL。"""
    import struct
    import zlib
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            r, g, b = paint(x, y)
            raw.extend((r & 255, g & 255, b & 255))
    comp = zlib.compress(bytes(raw), 9)

    def chunk(tag, payload):
        return (
            struct.pack(">I", len(payload)) + tag + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", comp) + chunk(b"IEND", b"")
    )


def _place_button_png():
    """400x200 下半区一对色块：红叉质心 (47,147)，右侧 120px 绿勾 (167,147)。"""
    def paint(x, y):
        if 40 <= x < 56 and 140 <= y < 156:
            return (220, 20, 20)
        if 160 <= x < 176 and 140 <= y < 156:
            return (20, 200, 30)
        return (30, 30, 30)
    return _png_rgb(400, 200, paint)


def _blocked_place_button_png():
    """400x200：红叉质心 (47,147) + 右侧 31px 灰色不可点 ✓ 质心 (78,147)。

    实机 stall_eb35.png 的落点被树挡住就是这一对：亮红 X + 灰 ✓，
    不是可放置态的绿 ✓。
    """
    def paint(x, y):
        if 40 <= x < 56 and 140 <= y < 156:
            return (220, 20, 20)
        if 70 <= x < 86 and 140 <= y < 156:
            return (150, 150, 150)
        return (30, 30, 30)
    return _png_rgb(400, 200, paint)


class HomeGroundTorchTests(unittest.TestCase):
    """家园地面 swap_torch 是免费火把。身上不足 2 根就捡满，捡完若自动举火再收回斧头。"""

    def _equip(self):
        class _Equip(object):
            def __init__(self):
                self.calls = []

            def execute(self, prefab, snap=None, **kwargs):
                self.calls.append(prefab)
                if isinstance(snap, dict):
                    snap["equipped"] = {"prefab": prefab, "dur": 40}
                return _res(reason="换上 %s" % prefab)

        return _Equip()

    def _torches(self):
        return [
            {"id": 1, "cls": "UnitHome", "prefab": "swap_torch", "dist": 0.40,
             "actions": [9], "x": 0.4, "z": 0.0},
            {"id": 2, "cls": "UnitHome", "prefab": "swap_torch", "dist": 3.20,
             "actions": [9], "x": 3.2, "z": 0.0},
            {"id": 3, "cls": "UnitHome", "prefab": "torch", "dist": 4.80,
             "actions": [9], "x": 4.8, "z": 0.0},
        ]

    def test_pitstop_picks_two_ground_torches_then_sheaths_axe(self):
        world = _World(_home(
            inventory={"log": 0, "axe": 1, "torch": 0, "cutgrass": 4, "twigs": 4},
            equipped={"prefab": "axe", "dur": 40},
            bag_free_slots=8, nearby=self._torches(),
            hp=150, hunger=150, sanity=150,
        ))
        taps = []
        arrives = []

        class _Move(object):
            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                arrives.append(arrive_dist)
                return {"ok": True, "arrived": True, "dist": 0.4, "position": list(target)}

        def tap(x, y):
            taps.append((x, y))
            rows = world.snap.get("nearby") or []
            rows.sort(key=lambda u: float(u.get("dist") or 99))
            if rows:
                rows.pop(0)
            inv = world.snap.setdefault("inventory", {})
            inv["torch"] = int(inv.get("torch") or 0) + 1
            # 实机捡起 swap_torch 会自动举到手上。
            world.snap["equipped"] = {"prefab": "torch", "dur": 90}

        equip = self._equip()
        cb, _hip = _cb(
            world, {"equip": equip}, move=_Move(), tap_fn=tap,
            coords={"btn_interact": {"x": 1900, "y": 800, "verified": True}},
        )
        got = cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta.get("picked_torches"), 2)
        self.assertEqual(taps, [(1900, 800), (1900, 800)])
        # 0.4 格那根不用走；3.2 格那根走近到 arrive=1.0。第三根留在地上。
        self.assertEqual(arrives, [1.0])
        self.assertEqual([u["id"] for u in world.snap["nearby"]], [3])
        self.assertEqual(waterline.carried_count(world.snap, "torch"), 2)
        # 自动举火之后立刻切回斧头，不把刚捡的火把白烧完。
        self.assertEqual(equip.calls, ["axe"])
        self.assertEqual(world.snap["equipped"]["prefab"], "axe")

    def test_already_two_or_no_ground_torch_does_not_tap(self):
        taps = []

        def tap(x, y):
            taps.append((x, y))

        full = _World(_home(
            inventory={"log": 0, "axe": 1, "torch": 2},
            equipped={"prefab": "axe", "dur": 40},
            bag_free_slots=8,
            nearby=[{"id": 9, "prefab": "swap_torch", "dist": 1.0,
                     "actions": [9], "x": 1.0, "z": 0.0}],
            hp=150, hunger=150, sanity=150,
        ))
        equip = self._equip()
        cb, _hip = _cb(full, {"equip": equip}, tap_fn=tap)
        got = cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        self.assertEqual(taps, [])
        self.assertNotIn("picked_torches", got.delta)
        self.assertEqual(equip.calls, [])

        empty = _World(_home(
            inventory={"log": 0, "axe": 1, "torch": 0},
            equipped={"prefab": "axe", "dur": 40},
            bag_free_slots=8, nearby=[],
            hp=150, hunger=150, sanity=150,
        ))
        cb_empty, _hip2 = _cb(empty, {"equip": self._equip()}, tap_fn=tap)
        got_empty = cb_empty.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertEqual(taps, [])
        self.assertNotIn("picked_torches", got_empty.delta)
        # 没有 tap_fn 时即使地上有火把也不空点。
        bare = _World(_home(
            inventory={"log": 0, "axe": 1, "torch": 0},
            nearby=[{"id": 1, "prefab": "swap_torch", "dist": 0.5, "actions": [9]}],
            bag_free_slots=8, hp=150, hunger=150, sanity=150,
        ))
        cb_bare, _hip3 = _cb(bare, {})
        self.assertEqual(cb_bare._pickup_home_torches(bare.snap), 0)

    def test_two_misses_skip_that_torch(self):
        world = _World(_home(
            inventory={"log": 0, "axe": 1, "torch": 0},
            equipped={"prefab": "axe"},
            bag_free_slots=8,
            nearby=[{"id": 7, "prefab": "swap_torch", "dist": 0.5,
                     "actions": [9], "x": 0.5, "z": 0.0}],
            hp=150, hunger=150, sanity=150,
        ))
        taps = []
        cb, _hip = _cb(world, {}, tap_fn=lambda x, y: taps.append((x, y)))
        got = cb.home_pitstop(deposit_logs=False, clear_junk=False, rest=False)
        self.assertTrue(got.ok, got)
        # 点了没进包：连续 2 次无增就换下一根。只有这一根，所以停在 2 下。
        self.assertEqual(len(taps), 2)
        self.assertEqual(taps[0], SP.INTERACT_BTN)
        self.assertNotIn("picked_torches", got.delta)


class HomeGroundTorchPlanTests(unittest.TestCase):
    def _obs(self, **over):
        snap = _home(
            inventory={"axe": 1, "torch": 0, "log": 0, "cutgrass": 0, "twigs": 0, "flint": 0},
            equipped={"prefab": "axe"},
            bag_free_slots=8,
            nearby=[{
                "id": 1, "cls": "UnitHome", "prefab": "swap_torch",
                "dist": 1.2, "actions": [9],
            }],
        )
        snap.update(over)
        return snap

    def test_home_plan_pitstops_for_ground_torch_once(self):
        obs = self._obs()
        plan = cortex._home_plan(obs)
        self.assertEqual([s["tool"] for s in plan["plan"]], ["home_pitstop"])
        done = {"tool": "home_pitstop", "ok": True, "stop_reason": "DONE"}
        again = cortex._home_plan(obs, last_result=done)
        self.assertNotEqual(again["plan"][0]["tool"], "home_pitstop", again)
        self.assertEqual(again["plan"][0]["tool"], "travel")
        self.assertEqual(again["plan"][0]["args"]["dest"], "sandbox")

    def test_full_bag_or_far_torch_does_not_force_pickup(self):
        full = self._obs(inventory={
            "axe": 1, "torch": 2, "log": 0, "cutgrass": 0, "twigs": 0, "flint": 0,
        })
        self.assertNotEqual(cortex._home_plan(full)["plan"][0]["tool"], "home_pitstop")
        far = self._obs(nearby=[{"prefab": "swap_torch", "dist": 21.0, "actions": [9]}])
        self.assertNotEqual(cortex._home_plan(far)["plan"][0]["tool"], "home_pitstop")
        # 没写 dist 的家园火把也算。空格未知（None）不拦。
        missing = self._obs()
        missing.pop("bag_free_slots", None)
        missing["nearby"] = [{"prefab": "torch", "actions": [9]}]
        self.assertEqual(cortex._home_plan(missing)["plan"][0]["tool"], "home_pitstop")
        tight = self._obs(bag_free_slots=2)
        self.assertIsNone(cortex._ground_torch_pitstop(tight, None))


class _HarvestLightSens(_CountingSens):
    """真机轻量读：砍完一棵不该再 force observe。"""

    def read_nearby(self):
        snap = self.world.snap
        return {
            "nearby": list(snap.get("nearby") or []),
            "choppable_trees": list(snap.get("choppable_trees") or []),
            "diggable_stumps": list(snap.get("diggable_stumps") or []),
            "hostiles": list(snap.get("hostiles") or []),
            "hostile_nests": list(snap.get("hostile_nests") or []),
            "position": snap.get("position"),
        }

    def read_inventory(self):
        snap = self.world.snap
        return {
            "inventory": dict(snap.get("inventory") or {}),
            "equipped": snap.get("equipped"),
            "bag_free_slots": snap.get("bag_free_slots"),
        }

    def read_fast(self):
        snap = self.world.snap
        return {
            "hp": snap.get("hp"),
            "hunger": snap.get("hunger"),
            "sanity": snap.get("sanity"),
            "position": snap.get("position"),
        }


class HarvestTurboRefreshTests(unittest.TestCase):
    """砍树热循环：轻量读跳过全量截屏；白天远夜连续 2 棵跳过表盘，第 4 棵复查。"""

    def _chop(self, snap=None, **kwargs):
        trees = snap.get("choppable_trees") or []
        if trees:
            trees.pop(0)
        inv = snap.setdefault("inventory", {})
        inv["log"] = int(inv.get("log") or 0) + 1
        return _res(reason="砍倒", delta={"log": 1})

    def _run(self, world, trees=4, **skills):
        snap = world.snap
        snap["choppable_trees"] = [_tree(i, float(i), 0.0) for i in range(1, trees + 1)]
        sens = _HarvestLightSens(world)
        wood = _FnSkill(self._chop, "woodcut")
        reg = {"woodcut": wood}
        reg.update(skills)
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(**reg), now_fn=lambda: 1000.0,
            night_poll_s=0.0, rest_poll_s=0.0, sweep_settle_s=0.0,
        )
        flags = []
        orig = cb._check_reflex

        def wrapped(obs=None, clock_only=False):
            flags.append(bool(clock_only))
            return orig(obs, clock_only=clock_only)

        cb._check_reflex = wrapped
        got = cb.harvest_forest(
            target_logs=40, max_trees=trees, sweep=False, dig_stumps=False,
        )
        return got, sens, flags, wood

    def test_light_reads_skip_full_observe_and_throttle_day_clock(self):
        world = _World(_sandbox(
            inventory={"axe": 1, "log": 0, "twigs": 8, "flint": 8, "cutgrass": 8, "torch": 2},
            bag_free_slots=8,
        ))
        world.clock["phase"] = "day"
        world.clock["est_secs_to_night"] = 120.0
        got, sens, flags, wood = self._run(world, trees=4)
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["trees"], 4)
        # 进门 1 次全量。砍完 4 棵都走轻量读，不再 force observe。
        self.assertEqual(sens.observes, 1)
        # 第 1 棵必查，连续 2 棵跳过，第 4 棵（每 3 棵）复查表盘。
        self.assertEqual(flags, [True, False, False, True])
        self.assertEqual(sens.clocks, 2)
        self.assertEqual(len(wood.calls), 4)

    def test_dusk_and_near_night_check_clock_every_tree(self):
        dusk = _World(_sandbox(
            inventory={"axe": 1, "log": 0, "twigs": 8, "flint": 8, "cutgrass": 8, "torch": 2},
            bag_free_slots=8,
        ), phase="dusk")
        got, sens, flags, _wood = self._run(dusk, trees=3)
        self.assertTrue(got.ok, got)
        self.assertEqual(flags, [True, True, True])
        self.assertEqual(sens.clocks, 3)

        near = _World(_sandbox(
            inventory={"axe": 1, "log": 0, "twigs": 8, "flint": 8, "cutgrass": 8, "torch": 2},
            bag_free_slots=8,
        ))
        near.clock["phase"] = "day"
        near.clock["est_secs_to_night"] = 80.0
        got2, sens2, flags2, _wood2 = self._run(near, trees=3)
        self.assertTrue(got2.ok, got2)
        self.assertEqual(flags2, [True, True, True])
        self.assertEqual(sens2.clocks, 3)

    def test_skipped_clock_tree_still_runs_r0(self):
        world = _World(_sandbox(
            inventory={"axe": 1, "log": 0, "twigs": 8, "flint": 8, "cutgrass": 8, "torch": 2},
            bag_free_slots=8, hp=140,
        ))
        world.clock["est_secs_to_night"] = 180.0
        bitten = {"n": 0}

        def chop(snap=None, **kwargs):
            bitten["n"] += 1
            if bitten["n"] == 1:
                snap["hostiles"] = [{
                    "id": 9, "prefab": "spider", "dist": 3.0, "x": 3.0, "z": 0.0,
                }]
                snap["hp_drop"] = 25
            trees = snap.get("choppable_trees") or []
            if trees:
                trees.pop(0)
            return _res(reason="砍倒", delta={"log": 1})

        sens = _HarvestLightSens(world)
        world.snap["choppable_trees"] = [_tree(1, 1.0, 0.0), _tree(2, 2.0, 0.0)]
        wood = _FnSkill(chop, "woodcut")
        escape = _FnSkill(name="escape_home")
        cb = muscle_memory.Cerebellum(
            sens, reflex_shield.ReflexShield(), hippocampus.Hippocampus(path=False),
            _Reg(woodcut=wood, escape_home=escape), now_fn=lambda: 1000.0,
        )
        flags = []
        orig = cb._check_reflex

        def wrapped(obs=None, clock_only=False):
            flags.append(bool(clock_only))
            return orig(obs, clock_only=clock_only)

        cb._check_reflex = wrapped
        got = cb.harvest_forest(
            target_logs=40, max_trees=4, sweep=False, dig_stumps=False,
        )
        self.assertEqual(got.stop_reason, "REFLEX")
        self.assertEqual(got.reflex.rule_id, "R0")
        self.assertEqual(got.reflex.action, "escape_home")
        # 第二棵跳过了表盘，但贴脸/掉血仍然当场停。
        self.assertEqual(flags, [True, False])
        self.assertEqual(sens.clocks, 1)
        self.assertEqual(sens.observes, 1)
        self.assertEqual(len(wood.calls), 1)
        self.assertEqual(len(escape.calls), 1)


class FloatingPlaceButtonTests(unittest.TestCase):
    def test_find_placement_buttons_returns_centroids(self):
        got = SP._find_placement_buttons(_place_button_png())
        self.assertEqual(got, {"cancel": (47, 147), "confirm": (167, 147)})
        self.assertIsNone(SP._find_placement_buttons(b"not-a-png"))
        blank = _png_rgb(80, 40, lambda x, y: (0, 0, 0))
        self.assertIsNone(SP._find_placement_buttons(blank))
        # 只有红叉、右侧没有绿勾：不成对，不猜。
        def red_only(x, y):
            if 40 <= x < 56 and 140 <= y < 156:
                return (220, 20, 20)
            return (30, 30, 30)
        self.assertIsNone(SP._find_placement_buttons(_png_rgb(400, 200, red_only)))

    def test_red_plus_grey_check_reports_blocked_cancel(self):
        got = SP._find_placement_buttons(_blocked_place_button_png())
        self.assertIsNotNone(got)
        self.assertEqual(got["cancel"], (47, 147))
        self.assertIsNone(got["confirm"])
        self.assertTrue(got["blocked"])
        # 可放置态仍然只返回红+绿，不新增 blocked 键。
        ok = SP._find_placement_buttons(_place_button_png())
        self.assertEqual(ok, {"cancel": (47, 147), "confirm": (167, 147)})
        # 灰勾离红叉太远（不是同一对浮动按钮）不算。
        def far_grey(x, y):
            if 40 <= x < 56 and 140 <= y < 156:
                return (220, 20, 20)
            if 330 <= x < 346 and 140 <= y < 156:
                return (150, 150, 150)
            return (30, 30, 30)
        self.assertIsNone(SP._find_placement_buttons(_png_rgb(400, 200, far_grey)))
        # 零星灰点不是按钮尺度，不许当成灰勾。
        def speckle(x, y):
            if 40 <= x < 56 and 140 <= y < 156:
                return (220, 20, 20)
            if (x, y) in ((78, 147), (79, 147), (78, 148)):
                return (150, 150, 150)
            return (30, 30, 30)
        self.assertIsNone(SP._find_placement_buttons(_png_rgb(400, 200, speckle)))

    def test_blocked_grey_window_scales_with_resolution(self):
        # 1200 宽时窗口按 2400 基准等比缩到 45..110px，灰勾落在其中才算。
        def paint(x, y):
            if 385 <= x < 415 and 455 <= y < 485:
                return (230, 25, 25)
            if 470 <= x < 505 and 455 <= y < 485:
                return (150, 150, 150)
            return (25, 25, 25)
        got = SP._find_placement_buttons(_png_rgb(1200, 540, paint))
        self.assertIsNotNone(got)
        self.assertEqual(got["cancel"], (400, 470))
        self.assertIsNone(got["confirm"])
        self.assertTrue(got["blocked"])

    def test_blocked_place_skips_confirm_and_taps_live_cancel(self):
        png = _blocked_place_button_png()
        taps = []
        snap = _sandbox_site()
        ghost = _sandbox_site(
            nearby=[{"prefab": "campfire", "x": 10.0, "z": 0.0}],
            inventory={"cutgrass": 5, "log": 5},
        )
        coords = dict(_CAMPFIRE_COORDS)
        coords["panel_close"] = {"x": 2205, "y": 55, "verified": True}
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(),
            tap_fn=lambda x, y: taps.append((int(x), int(y))),
            read_full_fn=lambda: dict(ghost),
            coords=coords, prefab="campfire", allow_sandbox=True,
            place_settle_s=0, grab_fn=lambda: png,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "BLOCKED")
        # 灰勾不可点：首拍确认直接跳过，只点活红叉 + 关制作栏。
        self.assertEqual(taps, [(47, 147), (2205, 55)])
        self.assertNotIn((1280, 900), taps)

    def test_blocked_after_shift_cancels_without_confirm_tap(self):
        png = _blocked_place_button_png()
        taps = []
        move = _BuildMove()
        snap = _sandbox_site()
        coords = dict(_CAMPFIRE_COORDS)
        coords["panel_close"] = {"x": 2205, "y": 55, "verified": True}
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(), move_skill=move,
            tap_fn=lambda x, y: taps.append((int(x), int(y))),
            read_full_fn=lambda: dict(snap),
            coords=coords, prefab="campfire", allow_sandbox=True,
            place_settle_s=0, grab_fn=lambda: png,
        ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "BLOCKED")
        # 挪位后仍是灰勾：不空点确认，直接红叉退出。
        self.assertEqual(len(move.calls), 1)
        self.assertEqual(taps, [(47, 147), (2205, 55)])
        self.assertNotIn((1280, 900), taps)

    def test_failed_place_taps_live_cancel_then_panel_close(self):
        png = _place_button_png()
        taps = []
        slept = []
        snap = _sandbox_site()
        ghost = _sandbox_site(
            nearby=[{"prefab": "campfire", "x": 10.0, "z": 0.0}],
            inventory={"cutgrass": 5, "log": 5},
        )
        coords = dict(_CAMPFIRE_COORDS)
        coords["panel_close"] = {"x": 2205, "y": 55, "verified": True}
        with mock.patch("skill_pack.time.sleep", lambda s: slept.append(s)):
            got = SP.PlaceBuildingSkill(
                craft_skill=_BuildCraft(),
                tap_fn=lambda x, y: taps.append((int(x), int(y))),
                read_full_fn=lambda: dict(ghost),
                coords=coords, prefab="campfire", allow_sandbox=True,
                place_settle_s=1.5, grab_fn=lambda: png,
            ).execute(snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "BLOCKED")
        # 绿勾/红叉都偏离静态 (1280,900) / (1137,901)，点的是活坐标。
        self.assertEqual(taps, [(167, 147), (47, 147), (2205, 55)])
        self.assertNotIn((1137, 901), taps)
        self.assertEqual(slept, [0.6])

    def test_grab_failure_falls_back_to_static_cancel(self):
        taps = []

        def boom():
            raise RuntimeError("screencap failed")

        snap = _sandbox_site()
        ghost = _sandbox_site(nearby=[{"prefab": "campfire", "x": 10.0, "z": 0.0}])
        got = SP.PlaceBuildingSkill(
            craft_skill=_BuildCraft(),
            tap_fn=lambda x, y: taps.append((int(x), int(y))),
            read_full_fn=lambda: dict(ghost),
            coords=_CAMPFIRE_COORDS, prefab="campfire", allow_sandbox=True,
            place_settle_s=0, grab_fn=boom,
        ).execute(snap)
        self.assertEqual(got.code, "BLOCKED")
        self.assertEqual(taps, [(1280, 900), (1137, 901)])

    def test_registry_forwards_grab_fn_and_keeps_offline_swing(self):
        marker = object()
        reg = SP.build_registry(grab_fn=lambda: marker)
        for name in ("place_building", "place_campfire", "place_chest"):
            skill = reg.get(name)
            self.assertIsNotNone(skill, name)
            self.assertTrue(callable(skill.grab_fn), name)
        self.assertEqual(reg.get("place_campfire").prefab, "campfire")
        self.assertTrue(reg.get("place_campfire").allow_sandbox)
        self.assertEqual(reg.get("place_chest").prefab, "treasurechest")
        # 离线默认节奏不动，单测不跟真机 0.30 走。
        self.assertEqual(SP.WoodcutSkill().swing_sleep, 0.65)
        self.assertEqual(SP.build_registry().get("woodcut").swing_sleep, 0.65)
        self.assertEqual(SP.WOOD_LOG_FALL_S, 0.6)


class OceanFrontierLineTests(unittest.TestCase):
    def test_next_frontier_skips_sea_behind_blocked_cliff(self):
        ex = SP.MapExplorer(cell_size=16.0)
        c0 = (0, -6)
        ex.blocked = {(-1, -5), (0, -5), (1, -5)}
        ex.visited = {(-1, -6), (1, -6), (-1, -7), (0, -7), (1, -7)}
        # 墙后的第 2 圈海格确实会被直线遮挡判定拦住。
        for cell in ((0, -4), (-1, -4), (1, -4)):
            self.assertTrue(ex._line_hits_blocked(c0, cell))
        dest = ex.next_frontier([0.0, 0.0, -6.0 * 16.0], max_ring=4)
        self.assertIsNotNone(dest)
        cell = ex.cell_of(dest)
        self.assertNotIn(cell, {(0, -4), (-1, -4), (1, -4)})
        self.assertNotIn(cell, ex.blocked)
        self.assertNotIn(cell, ex.visited)
        self.assertFalse(ex._line_hits_blocked(c0, cell))

    def test_next_frontier_dead_end_peninsula_retreats_along_bridge(self):
        ex = SP.MapExplorer(cell_size=16.0)
        c0 = (0, -6)
        ex.visited = {(0, -7), (0, -8)}
        blocked = {
            (-1, -5), (0, -5), (1, -5),
            (-1, -6), (1, -6),
            (-1, -7), (1, -7),
        }
        for dz in range(-8, -3):
            for dx in range(-2, 3):
                if max(abs(dx), abs(dz - (-6))) != 2:
                    continue
                cell = (dx, dz)
                if cell != (0, -8):
                    blocked.add(cell)
        ex.blocked = blocked
        # 第一圈四面无路，第二圈也全封；清空 visited 后只能沿南向陆桥回撤。
        dest = ex.next_frontier([0.0, 0.0, -6.0 * 16.0], max_ring=2)
        self.assertEqual(dest, ex.center_of((0, -7)))
        self.assertNotIn((0, -4), ex.visited)
        self.assertFalse(ex._line_hits_blocked(c0, ex.cell_of(dest)))

    def test_step_frontier_default_tries_six_and_keeps_explicit_one(self):
        class _FlakyMove(object):
            def __init__(self, world, fails):
                self.world = world
                self.fails = fails
                self.calls = []

            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                z = target[2] if len(target) > 2 else target[1]
                point = [float(target[0]), float(z)]
                self.calls.append(point)
                if len(self.calls) <= self.fails:
                    return {
                        "ok": False, "arrived": False,
                        "off_route": True, "dist": 12.0,
                    }
                self.world.snap["position"] = [point[0], 0.0, point[1]]
                return {"ok": True, "arrived": True, "dist": 0.4}

        world = _World(_sandbox(position=[0.0, 0.0, 0.0]))
        move = _FlakyMove(world, fails=4)
        cb, _hip = _cb(world, {}, move=move, now=5000.0,
                       explorer=SP.MapExplorer(cell_size=16.0))
        self.assertTrue(cb._step_frontier(world.snap))
        self.assertEqual(len(move.calls), 5)

        world2 = _World(_sandbox(position=[0.0, 0.0, 0.0]))
        move2 = _FlakyMove(world2, fails=4)
        cb2, _hip2 = _cb(world2, {}, move=move2, now=5000.0,
                         explorer=SP.MapExplorer(cell_size=16.0))
        self.assertFalse(cb2._step_frontier(world2.snap, max_attempts=1))
        self.assertEqual(len(move2.calls), 1)


if __name__ == "__main__":
    unittest.main()
