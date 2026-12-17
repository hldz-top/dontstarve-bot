#!/usr/bin/env python3
"""多锅并发烹饪执行器。纯内存读状态，不截图、不识图。

投完一口就走下一口，不等煮完。熟了（actions 含 31）先收，再立刻补投。
read_fn / tap_fn / move_skill / sleep_fn / clock_fn 都可注入，离线单测不碰 ADB。
"""
import argparse
import json
import os
import time

import cooking


MODES = ("status", "cook")
SOURCES = ("bag", "warehouse", "icebox")

# 2400x1080 烹饪面板实测。coords 或构造参数可覆盖，未验证的键不猜。
FALLBACK_UI = {
    "interact": (1963, 848),
    "panel_close": (2205, 55),
    "cook_btn": (1815, 870),
    "tab_bag": (2245, 200),
    "tab_warehouse": (2245, 340),
    "tab_icebox": (2245, 490),
    "history_slot0": (1405, 760),
    "history_slot1": (1405, 830),
}
GRID_ORIGIN = (1615, 230)
GRID_STEP = (137, 130)
GRID_COLS = 4
TAB_KEYS = {
    "bag": "tab_bag",
    "warehouse": "tab_warehouse",
    "icebox": "tab_icebox",
}
JSON_XY = {
    "interact": "btn_interact",
    "panel_close": "panel_close",
}
# 真机家园：ice_box 冰箱、hearthere 电话、conuportum 家园之门、home_stock 仓库。
OBSTACLE_HINTS = (
    "chest", "icebox", "ice_box", "saltbox", "fridge",
    "hearthere", "conuportum", "home_stock",
)
# 锅碰撞约 0.9，交互约 1.4。站位 1.05 躲开碰撞圈，又留在 STAND_MAX_DIST 内。
# 到站放宽到 0.55：人被挡住时，脚常停在站位点外 0.35~0.5。
ARRIVE_DIST = 0.55
DEFAULT_STAND_OFFSET = 1.05
POT_COLLIDE_DIST = 0.90
DEFAULT_FAILS = 2
DEFAULT_POLLS = 3
DEFAULT_MAX_SECONDS = 600.0


def _stand_offset(value):
    """站位必须躲开 0.9 碰撞圈，且不超出交互圈。非法或贴圈的值抬到 1.05。"""
    try:
        offset = float(value)
    except (TypeError, ValueError):
        return DEFAULT_STAND_OFFSET
    if offset <= 0:
        return DEFAULT_STAND_OFFSET
    # 贴进碰撞圈会被锅挡住，到不了这个脚点。抬回默认，别悄悄站进 0.9。
    if offset < POT_COLLIDE_DIST:
        return DEFAULT_STAND_OFFSET
    if offset > cooking.STAND_MAX_DIST:
        return cooking.STAND_MAX_DIST
    return offset


def _xy_pair(value):
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        if value.get("verified") is False:
            return None
        if value.get("x") is None or value.get("y") is None:
            return None
        try:
            return (int(float(value["x"])), int(float(value["y"])))
        except (TypeError, ValueError):
            return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return (int(float(value[0])), int(float(value[1])))
        except (TypeError, ValueError):
            return None
    parts = str(value).replace(" ", "").split(",")
    if len(parts) != 2:
        return None
    try:
        return (int(float(parts[0])), int(float(parts[1])))
    except ValueError:
        return None


def _xz_pair(value):
    if value is None or value == "":
        return None
    point = cooking.point_of(value)
    if point is not None:
        return point
    parts = str(value).replace(" ", "").split(",")
    if len(parts) != 2:
        return None
    try:
        return (float(parts[0]), float(parts[1]))
    except ValueError:
        return None


def _xy_of(coords, key):
    if coords is None:
        return None
    if isinstance(coords, dict):
        return _xy_pair(coords.get(key))
    verified = getattr(coords, "verified", None)
    getter = getattr(coords, "get", None)
    if not callable(verified) or not callable(getter):
        return None
    try:
        if not verified(key):
            return None
        return _xy_pair(getter(key))
    except Exception:
        return None


def resolve_ui(coords=None):
    """实测兜底。调用方显式传入的点优先，coords.json 只覆盖已验证的键。"""
    out = dict(FALLBACK_UI)
    explicit = {}
    if isinstance(coords, dict):
        explicit = {name: _xy_pair(coords.get(name)) for name in FALLBACK_UI}
    for name, key in JSON_XY.items():
        got = _xy_of(coords, key)
        if got and not explicit.get(name):
            out[name] = got
    for name, got in explicit.items():
        if got:
            out[name] = got
    return out


def grid_xy(index, origin=GRID_ORIGIN, step=GRID_STEP, cols=GRID_COLS):
    got = cooking._int(index)
    if got is None or got < 0:
        return None
    return (
        int(origin[0] + (got % cols) * step[0]),
        int(origin[1] + (got // cols) * step[1]),
    )


def _as_counts(mapping, items):
    out = {}
    if isinstance(mapping, dict):
        for key, val in mapping.items():
            got = cooking._int(val, 0) or 0
            if got > 0:
                out[str(key)] = got
        if out:
            return out
    for it in items or []:
        if not isinstance(it, dict):
            continue
        pref = str(it.get("prefab") or "")
        if not pref:
            continue
        num = it.get("num")
        if num is None:
            num = it.get("count", 1)
        got = cooking._int(num, 0) or 0
        if got > 0:
            out[pref] = out.get(pref, 0) + got
    return out


def _is_obstacle(unit):
    if not isinstance(unit, dict):
        return False
    pref = str(unit.get("prefab") or "").lower()
    if not pref or cooking.is_pot_prefab(pref):
        return False
    return any(hint in pref for hint in OBSTACLE_HINTS)


def _live_read(units=True, inventory=False):
    import gamestate_fast as GS
    got = GS.read_states(
        allow_discover=False, units=bool(units), inventory=bool(inventory),
    )
    if not isinstance(got, dict):
        return {"_read_failed": True, "nearby": None, "inventory": None}
    return got


class CookRunner(object):
    """一次多锅烹饪。dry_run 只记走位和点击计划，不调用 tap_fn / move_skill。"""

    def __init__(self, read_fn=None, tap_fn=None, move_skill=None, coords=None,
                 sleep_fn=None, clock_fn=None, log_fn=None, dry_run=False,
                 recipe="dragonpie", count=0, primary_source="warehouse",
                 primary_xy=None, filler_source="warehouse", filler_xy=None,
                 history_xy=None, center=None, ring_radius=2.2,
                 max_seconds=DEFAULT_MAX_SECONDS, verbose=False,
                 fail_threshold=DEFAULT_FAILS, confirm_polls=DEFAULT_POLLS,
                 settle_s=0.0, poll_s=0.25, stand_offset=DEFAULT_STAND_OFFSET):
        self.read_fn = read_fn
        self.tap_fn = tap_fn
        self.move_skill = move_skill
        self.coords = coords
        self.sleep_fn = sleep_fn
        self.clock_fn = clock_fn
        self.log_fn = log_fn or (lambda text: print(text, flush=True))
        self.dry_run = bool(dry_run)
        self.recipe = str(recipe or "dragonpie")
        self.count = self._nonneg(count, 0)
        self.primary_source = self._source(primary_source, "warehouse")
        self.filler_source = self._source(filler_source, "warehouse")
        self.primary_xy = _xy_pair(primary_xy)
        self.filler_xy = _xy_pair(filler_xy)
        self.history_xy = _xy_pair(history_xy)
        self.center = _xz_pair(center)
        try:
            self.ring_radius = abs(float(ring_radius))
        except (TypeError, ValueError):
            self.ring_radius = 2.2
        try:
            self.max_seconds = float(max_seconds)
        except (TypeError, ValueError):
            self.max_seconds = DEFAULT_MAX_SECONDS
        if self.max_seconds <= 0:
            self.max_seconds = DEFAULT_MAX_SECONDS
        self.verbose = bool(verbose)
        self.fail_threshold = max(1, self._nonneg(fail_threshold, DEFAULT_FAILS))
        self.confirm_polls = max(1, self._nonneg(confirm_polls, DEFAULT_POLLS))
        try:
            self.settle_s = max(0.0, float(settle_s or 0.0))
        except (TypeError, ValueError):
            self.settle_s = 0.0
        try:
            self.poll_s = max(0.0, float(poll_s if poll_s is not None else 0.25))
        except (TypeError, ValueError):
            self.poll_s = 0.25
        self.stand_offset = _stand_offset(stand_offset)
        self.ui = resolve_ui(coords)
        self.trace = []
        self._pos = None
        self._panel_open = False
        self._panel_tab = None
        self.peak_cooking = 0
        self.skip_ids = set()
        self._t0 = None

    @staticmethod
    def _nonneg(value, default):
        got = cooking._int(value)
        if got is None:
            return default
        return max(0, got)

    @staticmethod
    def _source(value, default):
        name = str(value or default).strip().lower()
        if name not in SOURCES:
            return default
        return name

    @classmethod
    def from_live(cls, **opts):
        """真机装配。钉死 2400x1080，不读画面、不识图。"""
        os.environ.setdefault("DS_COORDS_NO_PROBE", "1")
        import actions as A
        import move_skill as MS
        coords = A.Coords()
        move = MS.MoveSkill(coords, swipe_fn=A.swipe)
        opts.setdefault("settle_s", 0.35)
        # 确认窗 6 * 0.4s，抗真机弱网抖动。调用方显式传入仍优先。
        opts.setdefault("confirm_polls", 6)
        opts.setdefault("poll_s", 0.4)
        return cls(
            read_fn=_live_read, tap_fn=A.tap, move_skill=move, coords=coords, **opts,
        )

    def run(self, mode):
        name = str(mode or "status")
        fn = {"status": self.status, "cook": self.cook}.get(name)
        if fn is None:
            return self._result(False, "BAD_MODE", "未知模式 %s" % name, mode=name)
        return fn()

    def clock(self):
        if callable(self.clock_fn):
            try:
                return float(self.clock_fn())
            except (TypeError, ValueError):
                pass
        return time.time()

    def read(self, units=True, inventory=False):
        if not callable(self.read_fn):
            return {"_read_failed": True, "nearby": None, "inventory": None}
        try:
            got = self.read_fn(units=units, inventory=inventory)
        except TypeError:
            got = self.read_fn()
        if not isinstance(got, dict):
            return {"_read_failed": True, "nearby": None, "inventory": None}
        return got

    def _say(self, text):
        try:
            self.log_fn(text)
        except Exception:
            pass

    def _v(self, text):
        if self.verbose:
            self._say(text)

    def _result(self, ok, code, reason, mode=None, **details):
        payload = {
            "ok": bool(ok),
            "code": code,
            "reason": reason or "",
            "mode": mode,
            "details": details,
        }
        self._say("[cook] %s %s %s" % (mode or "", code, reason or ""))
        return payload

    def _pause(self, seconds):
        if self.dry_run:
            return
        try:
            delay = float(seconds or 0.0)
        except (TypeError, ValueError):
            return
        if delay <= 0:
            return
        fn = self.sleep_fn or time.sleep
        fn(delay)

    def tap(self, xy, kind):
        if not xy:
            return {"ok": False, "reason": "no xy"}
        x, y = int(xy[0]), int(xy[1])
        self.trace.append({"op": "tap", "kind": kind, "x": x, "y": y})
        self._v("[cook] tap %s (%s,%s)" % (kind, x, y))
        if self.dry_run:
            return {"ok": True, "dry_run": True}
        if not callable(self.tap_fn):
            return {"ok": False, "reason": "no tap"}
        try:
            self.tap_fn(x, y)
        except TypeError:
            self.tap_fn((x, y))
        if self.settle_s and kind != "panel_close":
            self._pause(self.settle_s)
        return {"ok": True}

    def _units(self, snap):
        if not isinstance(snap, dict) or snap.get("_read_failed"):
            return None
        rows = snap.get("nearby")
        if not isinstance(rows, list):
            return None
        return [row for row in rows if isinstance(row, dict)]

    def _read_world(self, inventory=False):
        snap = self.read(units=True, inventory=inventory)
        return snap, self._units(snap)

    def _position(self, snap=None):
        if isinstance(snap, dict):
            point = cooking.point_of(snap.get("position"))
            if point is not None:
                self._pos = [point[0], 0.0, point[1]]
                return self._pos
        return self._pos

    def _pos_fn(self):
        # MoveSkill 每次滑动前后都调这个。只回缓存会被判成位移 0，直接假死。
        snap = self.read(units=False, inventory=False)
        pos = self._position(snap)
        if isinstance(pos, (list, tuple)) and len(pos) >= 3:
            return [float(pos[0]), float(pos[1]), float(pos[2])]
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            return [float(pos[0]), 0.0, float(pos[1])]
        return [0.0, 0.0, 0.0]

    def walk_to(self, x, z, arrive=ARRIVE_DIST):
        target = [float(x), 0.0, float(z)]
        self.trace.append({
            "op": "walk", "x": float(x), "z": float(z), "arrive": float(arrive),
        })
        self._v("[cook] walk (%.2f, %.2f)" % (x, z))
        if self.dry_run:
            self._pos = target
            return {"ok": True, "dry_run": True, "arrived": True}
        if self.move_skill is None:
            return {"ok": False, "arrived": False, "reason": "no move"}
        fn = getattr(self.move_skill, "walk_to", None)
        if not callable(fn):
            return {"ok": False, "arrived": False, "reason": "no walk_to"}
        try:
            walked = fn(self._pos_fn, target, arrive_dist=arrive, max_steps=12)
        except TypeError:
            walked = fn(self._pos_fn, target)
        # 真机没走到目标就不能写成已到达，否则下一步 pos_fn 还没读时缓存是假的。
        if isinstance(walked, dict):
            return walked
        return {"ok": True, "walked": walked}

    def _stock(self, snap):
        if not isinstance(snap, dict):
            return {}, {}, {}
        bag = _as_counts(snap.get("inventory"), snap.get("inventory_items"))
        wh = _as_counts(snap.get("warehouse"), snap.get("warehouse_items"))
        ice = _as_counts(snap.get("icebox"), snap.get("icebox_items"))
        return bag, wh, ice

    def _ring(self, pots):
        center = self.center
        if center is None:
            points = [(p["x"], p["z"]) for p in pots if p.get("x") is not None]
            if points:
                center = (
                    sum(p[0] for p in points) / float(len(points)),
                    sum(p[1] for p in points) / float(len(points)),
                )
            else:
                center = (0.0, 0.0)
        return cooking.plan_pot_ring(
            center, count=6, radius=self.ring_radius, existing_pots=pots, snap=0.5,
        )

    def _obstacles(self, units):
        return [row for row in units or [] if _is_obstacle(row)]

    def _note_cooking(self, pots):
        n = sum(1 for pot in pots or [] if pot.get("state") == cooking.POT_COOKING)
        if n > self.peak_cooking:
            self.peak_cooking = n
        return n

    def _feed_mode(self):
        if self.history_xy:
            return "history"
        if self.primary_xy and self.filler_xy and cooking.recipe_feed_counts(self.recipe):
            return "explicit"
        return None

    def _intended_taps(self):
        mode = self._feed_mode()
        taps = [{"kind": "interact", "xy": self.ui.get("interact")}]
        if mode == "history":
            taps.append({"kind": "history", "xy": self.history_xy})
        elif mode == "explicit":
            counts = cooking.recipe_feed_counts(self.recipe) or (1, 3)
            taps.append({
                "kind": "tab",
                "source": self.primary_source,
                "xy": self.ui.get(TAB_KEYS[self.primary_source]),
            })
            taps.append({"kind": "primary", "xy": self.primary_xy, "n": counts[0]})
            if self.filler_source != self.primary_source:
                taps.append({
                    "kind": "tab",
                    "source": self.filler_source,
                    "xy": self.ui.get(TAB_KEYS[self.filler_source]),
                })
            taps.append({"kind": "filler", "xy": self.filler_xy, "n": counts[1]})
        taps.append({"kind": "cook_btn", "xy": self.ui.get("cook_btn")})
        taps.append({"kind": "panel_close", "xy": self.ui.get("panel_close")})
        return taps

    def _trust_explicit_count(self):
        """仓库/冰箱面板懒加载时存量经常是 0。显式份数先信，真缺料由确认轮询停。"""
        if self.history_xy:
            return True
        for source in (self.primary_source, self.filler_source):
            if source in ("warehouse", "icebox"):
                return True
        return False

    def _target_batches(self, cap):
        stock = cooking._int(cap.get("batches"), 0) or 0
        if self.count <= 0:
            return stock
        if stock <= 0 and self._trust_explicit_count():
            return self.count
        return min(self.count, stock)

    def status(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="status")
        pots = cooking.find_pots(units)
        ring = self._ring(pots)
        bag, wh, ice = self._stock(snap)
        cap = cooking.count_recipe_capacity(self.recipe, bag, wh, ice)
        brief = []
        for pot in pots:
            brief.append({
                "id": pot["id"],
                "x": pot["x"],
                "z": pot["z"],
                "state": pot["state"],
                "actions": list(pot["actions"]),
            })
            self._say(
                "[cook] 锅 %s (%.2f, %.2f) %s"
                % (pot["id"], pot["x"] or 0.0, pot["z"] or 0.0, pot["state"])
            )
        self._say(
            "[cook] 锅 %d  缺口 %d  %s 可做 %s"
            % (len(pots), len(ring["missing"]), self.recipe, cap.get("batches"))
        )
        return self._result(
            True, "OK", "烹饪锅 %d 口" % len(pots), mode="status",
            pot_count=len(pots), pots=brief, ring=ring,
            missing=len(ring["missing"]), capacity=cap, recipe=self.recipe,
            warehouse_loaded=isinstance(snap, dict) and "warehouse" in snap,
            icebox_loaded=isinstance(snap, dict) and "icebox" in snap,
        )

    def cook(self):
        if self.dry_run:
            return self._dry_plan()
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="cook")
        recipe = cooking.get_recipe(self.recipe)
        if recipe is None:
            return self._result(False, "BAD_RECIPE", "未知菜谱 %s" % self.recipe, mode="cook")
        bag, wh, ice = self._stock(snap)
        cap = cooking.count_recipe_capacity(self.recipe, bag, wh, ice)
        target = self._target_batches(cap)
        pots = cooking.find_pots(units)
        busy = any(
            pot["state"] in (cooking.POT_COOKING, cooking.POT_DONE) for pot in pots
        )
        # 还要开新锅才需要投料坐标。只收已经在煮的，不必有格子。
        if target > 0 and self._feed_mode() is None:
            return self._result(
                False, "NO_FEED", "需要 history_xy，或主料格 + 辅料格",
                mode="cook", recipe=self.recipe, target=target,
            )
        if target <= 0 and not busy:
            return self._result(
                True, "EMPTY", "没有可做的份数", mode="cook",
                recipe=self.recipe, target=0, started=0, harvested=0,
                peak_cooking=0, capacity=cap,
            )
        return self._cook_loop(target, cap)

    def _cook_loop(self, target, cap):
        remaining = target
        started = 0
        harvested = 0
        started_at = {}
        fails = {}
        self.skip_ids = set()
        self.peak_cooking = 0
        cook_s = cooking.recipe_cook_time(self.recipe)
        t0 = self.clock()
        self._t0 = t0
        loops = 0
        read_fails = 0
        max_loops = max(80, (target + 8) * 14)
        while loops < max_loops:
            loops += 1
            now = self.clock()
            if now - t0 >= self.max_seconds:
                return self._finish(
                    False, "TIMEOUT", "超过 %s 秒" % self.max_seconds,
                    target, started, harvested, remaining, cap, started_at,
                )
            snap, units = self._read_world(inventory=False)
            if units is None:
                read_fails += 1
                if read_fails >= 3:
                    return self._finish(
                        False, "READ_FAILED", "连续读内存失败",
                        target, started, harvested, remaining, cap, started_at,
                    )
                self._pause(self.poll_s or 0.25)
                continue
            read_fails = 0
            pots = cooking.find_pots(units)
            self._note_cooking(pots)
            pos = self._position(snap)
            decision = cooking.pick_next_pot_action(
                pots, pos, remaining, now=now, pot_started_at=started_at,
                cook_time_s=cook_s, skip_ids=self.skip_ids,
            )
            action = decision.get("action")
            pot = decision.get("pot") or {}
            self.trace.append({
                "op": "decision", "action": action, "pot": pot.get("id"),
                "t": now,
            })
            self._v("[cook] %s pot=%s left=%s" % (action, pot.get("id"), remaining))
            if action == "complete":
                return self._finish(
                    True, "OK", "做完 %d 份，收获 %d" % (started, harvested),
                    target, started, harvested, remaining, cap, started_at, pots,
                )
            if action == "wait":
                self._pause(decision.get("wait_s") or cooking.WAIT_UNKNOWN_S)
                continue
            if action == "harvest":
                if self._harvest(pot, pots, units):
                    harvested += 1
                    self._pop_started(started_at, pot.get("id"))
                elif self.poll_s:
                    # 收获失败不进 skip。skip 只给投料没进 cooking 的空锅。
                    self._pause(self.poll_s)
                continue
            if action == "start":
                if self._start(pot, pots, units):
                    started += 1
                    remaining -= 1
                    started_at[pot.get("id")] = self.clock()
                    fails[pot.get("id")] = 0
                else:
                    self._close_panel()
                    self._mark_fail(fails, pot.get("id"))
                continue
            return self._finish(
                False, "BAD_ACTION", "未知调度 %s" % action,
                target, started, harvested, remaining, cap, started_at,
            )
        return self._finish(
            False, "LOOP", "调度步数用尽",
            target, started, harvested, remaining, cap, started_at,
        )

    def _mark_fail(self, fails, pid):
        fails[pid] = fails.get(pid, 0) + 1
        if fails[pid] >= self.fail_threshold:
            self.skip_ids.add(pid)
            self._say("[cook] 跳过锅 %s（连续 %d 次没确认）" % (pid, fails[pid]))

    @staticmethod
    def _pop_started(started_at, pid):
        if pid in started_at:
            started_at.pop(pid, None)
            return
        started_at.pop(str(pid), None)

    def _finish(self, ok, code, reason, target, started, harvested, remaining,
                cap, started_at, pots=None):
        if pots is None:
            _snap, units = self._read_world(inventory=False)
            pots = cooking.find_pots(units) if units is not None else []
        self._note_cooking(pots)
        states = [pot.get("state") for pot in pots]
        busy = any(state in (cooking.POT_COOKING, cooking.POT_DONE) for state in states)
        clean = (not busy) and remaining <= 0 and started == target and harvested >= started
        if code == "OK" and not clean:
            ok = False
            if busy:
                code = "BUSY"
                reason = "还有锅没收完"
            elif started < target:
                code = "PARTIAL"
                reason = "只做成 %d / %d 份" % (started, target)
            elif harvested < started:
                code = "PARTIAL"
                reason = "开煮 %d 份，只收获 %d" % (started, harvested)
        brief = [
            {"id": pot.get("id"), "state": pot.get("state"),
             "x": pot.get("x"), "z": pot.get("z")}
            for pot in pots
        ]
        elapsed = None
        if self._t0 is not None:
            elapsed = self.clock() - self._t0
        return self._result(
            ok, code, reason, mode="cook",
            recipe=self.recipe, target=target, started=started, harvested=harvested,
            remaining=remaining, peak_cooking=self.peak_cooking,
            skipped=sorted((str(item) for item in self.skip_ids)),
            capacity=cap, pots=brief, elapsed=elapsed,
        )

    def _dry_plan(self):
        snap, units = self._read_world(inventory=True)
        if units is None:
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="cook")
        pots = cooking.find_pots(units)
        bag, wh, ice = self._stock(snap)
        cap = cooking.count_recipe_capacity(self.recipe, bag, wh, ice)
        if not cap.get("ok", True) and cooking.get_recipe(self.recipe) is None:
            return self._result(False, "BAD_RECIPE", "未知菜谱 %s" % self.recipe, mode="cook")
        target = self._target_batches(cap) if cap.get("ok") else 0
        pos = self._position(snap)
        origin = cooking.point_of(pos)
        plans = []
        done = [pot for pot in pots if pot["state"] == cooking.POT_DONE]
        done.sort(key=lambda pot: cooking._dist_key(pot, origin))
        for pot in done:
            plans.append(self._plan_step("harvest", pot, pots, units))
        remaining = target
        idle = [pot for pot in pots if pot["state"] == cooking.POT_IDLE]
        idle.sort(key=lambda pot: cooking._dist_key(pot, origin))
        for pot in idle:
            if remaining <= 0:
                break
            plans.append(self._plan_step("start", pot, pots, units))
            remaining -= 1
        self._say("[cook] 干跑 %d 步，不点击" % len(plans))
        return self._result(
            True, "PLAN", "干跑计划 %d 步" % len(plans), mode="cook",
            recipe=self.recipe, target=target, started=0, harvested=0,
            peak_cooking=0, planned=plans, dry_run=True, capacity=cap,
            feed=self._feed_mode(),
        )

    def _plan_step(self, action, pot, pots, units):
        stand = cooking.pot_stand_point(
            pot, pots, center=self.center, stand_offset=self.stand_offset,
            obstacles=self._obstacles(units),
        )
        if stand.get("x") is not None:
            self.walk_to(stand["x"], stand["z"])
        step = {
            "action": action,
            "pot": pot.get("id"),
            "x": pot.get("x"),
            "z": pot.get("z"),
            "stand": {"x": stand.get("x"), "z": stand.get("z"), "ok": stand.get("ok")},
        }
        if action == "start":
            step["taps"] = self._intended_taps()
        else:
            step["taps"] = [{"kind": "interact", "xy": list(self.ui.get("interact") or ())}]
        self.trace.append({"op": "plan", "action": action, "pot": pot.get("id")})
        return step

    def _walk_to_pot(self, pot, pots, units):
        """走到锅旁。碰撞圈挡住站位点时，人已经在交互圈内也算到，允许点击。"""
        obstacles = self._obstacles(units)
        stand = cooking.pot_stand_point(
            pot, pots, center=self.center, stand_offset=self.stand_offset,
            obstacles=obstacles,
        )
        if not stand.get("ok") or stand.get("x") is None or stand.get("z") is None:
            self._say("[cook] 锅 %s 站位会误开旁边的实体" % pot.get("id"))
            return {"ok": False, "arrived": False, "reason": "bad stand"}
        # 站位点本身要在碰撞圈外。pot_stand_point 已把偏移封在交互圈内。
        stand_off = stand.get("dist")
        if stand_off is not None and stand_off + 1e-6 < POT_COLLIDE_DIST:
            self._say("[cook] 锅 %s 站位贴进碰撞圈" % pot.get("id"))
            return {"ok": False, "arrived": False, "reason": "stand inside collide"}
        self.walk_to(stand["x"], stand["z"], arrive=ARRIVE_DIST)
        snap = self.read(units=False, inventory=False)
        if not isinstance(snap, dict) or snap.get("_read_failed"):
            return {"ok": False, "arrived": False, "reason": "no position"}
        pos = cooking.point_of(self._position(snap))
        target = cooking.point_of(pot)
        d_pot = cooking.dist_xz(pos, target)
        d_stand = None
        if pos is not None:
            d_stand = cooking.dist_xz(pos, (stand["x"], stand["z"]))
        # 脚可以没贴上站位点，甚至略超出 ARRIVE_DIST。交互只看距锅心。
        if d_pot is not None and d_pot <= cooking.STAND_MAX_DIST + 1e-6:
            return {
                "ok": True,
                "arrived": True,
                "dist": d_pot,
                "stand_dist": d_stand,
                "reason": "",
            }
        if d_pot is not None:
            self._say(
                "[cook] 锅 %s 还在交互圈外（%.2f > %.2f）"
                % (pot.get("id"), d_pot, cooking.STAND_MAX_DIST)
            )
        return {
            "ok": False,
            "arrived": False,
            "dist": d_pot,
            "stand_dist": d_stand,
            "reason": "outside interact",
        }

    def _stand_and_check(self, pot, pots, units):
        walked = self._walk_to_pot(pot, pots, units)
        if not isinstance(walked, dict) or not walked.get("ok"):
            return False
        snap, fresh_units = self._read_world(inventory=False)
        if fresh_units is None:
            return False
        fresh = cooking.find_pots(fresh_units)
        pos = cooking.point_of(self._position(snap))
        if not self._target_is_nearest(pot, fresh, pos, self._obstacles(fresh_units)):
            self._say("[cook] 走到了仍不是最近的锅 %s" % pot.get("id"))
            return False
        return True

    def _target_is_nearest(self, pot, pots, pos, obstacles):
        target = cooking.point_of(pot)
        if target is None or pos is None:
            return False
        d_self = cooking.dist_xz(pos, target)
        if d_self is None:
            return False
        pid = pot.get("id")
        for row in list(pots or []) + list(obstacles or []):
            if cooking._same_id(row.get("id"), pid):
                continue
            point = cooking.point_of(row)
            if point is None:
                continue
            gap = cooking.dist_xz(pos, point)
            if gap is None:
                continue
            if gap <= d_self:
                return False
        return True

    def _start(self, pot, pots, units):
        if not self._stand_and_check(pot, pots, units):
            return False
        opened = self.tap(self.ui.get("interact"), "interact")
        if not opened.get("ok"):
            return False
        self._panel_open = True
        self._panel_tab = None
        if not self._feed():
            self._close_panel()
            return False
        cooked = self.tap(self.ui.get("cook_btn"), "cook_btn")
        if not cooked.get("ok"):
            self._close_panel()
            return False
        self._close_panel()
        return self._confirm_cooking(pot.get("id"))

    def _feed(self):
        mode = self._feed_mode()
        if mode == "history":
            return self.tap(self.history_xy, "history").get("ok", False)
        if mode != "explicit":
            return False
        counts = cooking.recipe_feed_counts(self.recipe)
        if not counts:
            return False
        primary_n, filler_n = counts
        if not self._switch_tab(self.primary_source):
            return False
        for _i in range(primary_n):
            if not self.tap(self.primary_xy, "primary").get("ok"):
                return False
        if not self._switch_tab(self.filler_source):
            return False
        for _i in range(filler_n):
            if not self.tap(self.filler_xy, "filler").get("ok"):
                return False
        return True

    def _switch_tab(self, source):
        if self._panel_tab == source:
            return True
        key = TAB_KEYS.get(source)
        got = self.tap(self.ui.get(key), "tab_%s" % source)
        if not got.get("ok"):
            return False
        self._panel_tab = source
        return True

    def _close_panel(self):
        if not self._panel_open:
            return {"ok": True, "already": True}
        got = self.tap(self.ui.get("panel_close"), "panel_close")
        self._panel_open = False
        self._panel_tab = None
        return got

    def _find_pot(self, units, pid):
        for pot in cooking.find_pots(units):
            if cooking._same_id(pot.get("id"), pid):
                return pot
        return None

    def _confirm_cooking(self, pid):
        for poll in range(self.confirm_polls):
            if poll == 0 and self.settle_s:
                self._pause(self.settle_s)
            snap, units = self._read_world(inventory=False)
            if units is None:
                return False
            found = self._find_pot(units, pid)
            pots = cooking.find_pots(units)
            self._note_cooking(pots)
            if found is not None and cooking.ACTION_OPEN not in found["actions"]:
                if found["state"] != cooking.POT_IDLE:
                    return True
            if poll + 1 < self.confirm_polls:
                self._pause(self.poll_s)
        return False

    def _harvest(self, pot, pots, units):
        if not self._stand_and_check(pot, pots, units):
            return False
        tapped = self.tap(self.ui.get("interact"), "interact")
        if not tapped.get("ok"):
            return False
        for poll in range(self.confirm_polls):
            _snap, fresh = self._read_world(inventory=False)
            if fresh is None:
                return False
            found = self._find_pot(fresh, pot.get("id"))
            if found is not None and cooking.ACTION_HARVEST not in found["actions"]:
                return True
            if found is None:
                return False
            if poll + 1 < self.confirm_polls:
                self._pause(self.poll_s)
        return False


def build_parser():
    parser = argparse.ArgumentParser(
        description="多锅并发烹饪（纯内存，不截图、不识图）",
    )
    parser.add_argument("--mode", choices=MODES, default="status")
    parser.add_argument("--recipe", default="dragonpie")
    parser.add_argument(
        "--count", type=int, default=0,
        help="做几份。0 表示按当前主料库存全做完，并收完所有在煮的锅",
    )
    parser.add_argument("--primary-source", choices=SOURCES, default="warehouse")
    parser.add_argument("--primary-xy", default="", help="主料格 X,Y")
    parser.add_argument("--filler-source", choices=SOURCES, default="warehouse")
    parser.add_argument("--filler-xy", default="", help="辅料格 X,Y")
    parser.add_argument("--history-xy", default="", help="烹饪记录一键填入 X,Y")
    parser.add_argument("--center", default="", help="锅圈中心 X,Z")
    parser.add_argument("--ring-radius", type=float, default=2.2)
    parser.add_argument("--max-seconds", type=float, default=DEFAULT_MAX_SECONDS)
    parser.add_argument("--dry-run", action="store_true", help="只打印调度和走位，不点不走")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--verbose", action="store_true")
    return parser


def _json_default(obj):
    if isinstance(obj, tuple):
        return list(obj)
    if isinstance(obj, set):
        return sorted(str(item) for item in obj)
    return str(obj)


def main(argv=None, runner_factory=None):
    args = build_parser().parse_args(argv)
    logs = []

    def _log(text):
        if args.as_json:
            logs.append(str(text))
        else:
            print(text, flush=True)

    factory = runner_factory or CookRunner.from_live
    runner = factory(
        dry_run=args.dry_run,
        recipe=args.recipe,
        count=args.count,
        primary_source=args.primary_source,
        primary_xy=args.primary_xy or None,
        filler_source=args.filler_source,
        filler_xy=args.filler_xy or None,
        history_xy=args.history_xy or None,
        center=args.center or None,
        ring_radius=args.ring_radius,
        max_seconds=args.max_seconds,
        verbose=args.verbose,
        log_fn=_log,
    )
    result = runner.run(args.mode)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, default=_json_default))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
