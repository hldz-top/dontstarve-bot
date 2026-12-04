#!/usr/bin/env python3
"""海马体：跨回城的 0-token 情景记忆。

只记紧凑事实（目标进度、已探/封锁格、林区锚点、水位巡检节拍、最近受阻事件）。
给大脑的简报绝不塞 visited 原数组。path=False 只放内存，方便单测隔离。
"""
import json
import os
import time


_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
DEFAULT_MEMORY_PATH = os.path.join(_ROOT, "config", "memory_v2.json")

_FOREST_MERGE = 18.0
# 清空半径要覆盖视野（26 格），否则砍空的林子还留着旧锚点，下次 goto_landmark 又跑空。
_FOREST_CLEAR = 26.0
_FOREST_CAP = 24
_EVENT_CAP = 10
# 急性变化（掉血/遇怪/撤离/换场景）只留最近 6 条，别把简报撑爆。
_CHANGE_EVENT_CAP = 6
_STAT_KEYS = (
    "trees_chopped", "stumps_dug", "trips", "escapes",
    "reflex_interrupts", "cortex_calls",
)


def _empty_goal():
    return {"name": "", "target_logs": 0, "batch_logs": 0, "deposited_logs": 0}


def _empty_stats():
    return {
        "trees_chopped": 0,
        "stumps_dug": 0,
        "swept": {"cutgrass": 0, "twigs": 0, "flint": 0, "log": 0},
        "crafted": {},
        "trips": 0,
        "escapes": 0,
        "reflex_interrupts": 0,
        "cortex_calls": 0,
    }


def _empty_audit():
    return {"last_ts": 0.0, "trips_since": 0}


def _as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _xz(pos):
    """(x, z) / [x, z] / [x, y, z] 都收成平面坐标。"""
    if isinstance(pos, dict):
        x = pos.get("x")
        z = pos.get("z", pos.get("y"))
    elif isinstance(pos, (list, tuple)) and len(pos) >= 2:
        x = pos[0]
        z = pos[2] if len(pos) > 2 else pos[1]
    else:
        return None
    x = _as_float(x)
    z = _as_float(z)
    if x is None or z is None:
        return None
    return x, z


def _dist(a, b):
    if a is None or b is None:
        return None
    dx = a[0] - b[0]
    dz = a[1] - b[1]
    return (dx * dx + dz * dz) ** 0.5


def _cell(value):
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        cx = _as_int(value[0], None)
        cz = _as_int(value[1], None)
        if cx is None or cz is None:
            return None
        return cx, cz
    return None


class Hippocampus(object):
    def __init__(self, path=None, load=True):
        # path=False 仅内存。path=None 才落默认盘，不能用 `path or default`。
        if path is False:
            self.path = None
            self._memory_only = True
        elif path is None:
            self.path = DEFAULT_MEMORY_PATH
            self._memory_only = False
        else:
            self.path = os.fspath(path)
            self._memory_only = False
        self.goal = _empty_goal()
        self.visited_cells = []
        self.blocked_cells = []
        self.forests = []
        self.stats = _empty_stats()
        self.waterline_audit = _empty_audit()
        self.recent_events = []
        if load and not self._memory_only and self.path and os.path.isfile(self.path):
            self._load()

    def set_goal(self, name, target_logs, batch_logs=None):
        """同名保留已入库与统计；换目标名才清这两项。空间记忆不动。"""
        name = str(name or "")
        target = _as_int(target_logs, 0)
        same = bool(name) and name == str(self.goal.get("name") or "")
        if same:
            deposited = _as_int(self.goal.get("deposited_logs"), 0)
            batch = _as_int(self.goal.get("batch_logs"), target)
        else:
            deposited = 0
            self.stats = _empty_stats()
            batch = target
        if batch_logs is not None:
            batch = _as_int(batch_logs, batch)
        self.goal = {
            "name": name,
            "target_logs": target,
            "batch_logs": batch,
            "deposited_logs": deposited,
        }
        self.save()
        return dict(self.goal)

    def sync_from_explorer(self, explorer):
        """把 MapExplorer 的已探/封锁/林区锚点并进来。

        用并集而不是覆盖：探图四圈走完会清空 visited，覆盖会把跨回城记忆一起抹掉。
        """
        if explorer is None:
            return
        self.visited_cells = _merge_cells(self.visited_cells, getattr(explorer, "visited", None))
        self.blocked_cells = _merge_cells(self.blocked_cells, getattr(explorer, "blocked", None))
        now = time.time()
        for pt in getattr(explorer, "forests", None) or []:
            xz = _xz(pt)
            if xz is None:
                continue
            if self._nearest_forest_rec(xz, limit=_FOREST_MERGE, min_trees=1) is None:
                self.forests.append({
                    "x": xz[0], "z": xz[1], "trees": 2, "ts": now,
                })
        self._cap_forests()
        self.save()

    def hydrate_explorer(self, explorer):
        """把已持久化的格子和林区锚点灌回 MapExplorer。不抹掉探图器里已有的格。"""
        if explorer is None:
            return explorer
        visited = getattr(explorer, "visited", None)
        if not isinstance(visited, set):
            visited = set()
            explorer.visited = visited
        for cell in _cell_tuples(self.visited_cells):
            visited.add(cell)
        blocked = getattr(explorer, "blocked", None)
        if not isinstance(blocked, set):
            blocked = set()
            explorer.blocked = blocked
        for cell in _cell_tuples(self.blocked_cells):
            blocked.add(cell)
        forests = getattr(explorer, "forests", None)
        if not isinstance(forests, list):
            forests = []
            explorer.forests = forests
        for row in self.forests:
            if not isinstance(row, dict):
                continue
            if _as_int(row.get("trees"), 0) < 2:
                continue
            x = _as_float(row.get("x"))
            z = _as_float(row.get("z"))
            if x is None or z is None:
                continue
            pt = (x, z)
            if pt not in forests:
                forests.append(pt)
        return explorer

    def record_forest(self, pos, trees_count, now=None):
        """trees>=2 合并 18 格内的旧林或追加（最多 24）。trees==0 清除 26 格内砍空林。"""
        xz = _xz(pos)
        if xz is None:
            return None
        try:
            count = int(trees_count)
        except (TypeError, ValueError):
            return None
        now_v = time.time() if now is None else _as_float(now, time.time())
        if count >= 2:
            hit = self._nearest_forest_rec(xz, limit=_FOREST_MERGE, min_trees=0)
            if hit is not None:
                hit["x"] = xz[0]
                hit["z"] = xz[1]
                hit["trees"] = count
                hit["ts"] = now_v
            else:
                self.forests.append({
                    "x": xz[0], "z": xz[1], "trees": count, "ts": now_v,
                })
            self._cap_forests()
            self.save()
            return dict(self._nearest_forest_rec(xz, limit=_FOREST_MERGE, min_trees=2) or {})
        if count == 0:
            kept = []
            for row in self.forests:
                row_xz = _xz(row)
                dist = _dist(xz, row_xz)
                if dist is not None and dist <= _FOREST_CLEAR:
                    continue
                kept.append(row)
            self.forests = kept
            self.save()
        return None

    def nearest_forest(self, cur_pos):
        xz = _xz(cur_pos)
        if xz is None:
            return None
        hit = self._nearest_forest_rec(xz, limit=None, min_trees=2)
        return dict(hit) if hit else None

    def record_deposit(self, actual_delta):
        """只认正增量。假入库 0、读数回退都不记账。"""
        try:
            delta = int(actual_delta)
        except (TypeError, ValueError):
            return 0
        if delta <= 0:
            return 0
        self.goal["deposited_logs"] = _as_int(self.goal.get("deposited_logs"), 0) + delta
        self.save()
        return delta

    def record_sweep(self, prefab, count=1):
        return self._add_bucket("swept", prefab, count)

    def record_craft(self, prefab, count=1):
        return self._add_bucket("crafted", prefab, count)

    def record_event(self, kind, summary=None, ok=True, now=None):
        """两种记法。

        - 宏事件：record_event(kind, summary, ok=True, now=...)
        - 急性变化：record_event({"type": "hp_drop", ...}, now=...)
          只留紧凑键（type / reason|detail / delta / scene / from|to|hp / ts），
          最多 6 条，落进 memory JSON，reset 时随 --reset-memory 一起清空。
        """
        if isinstance(kind, dict):
            if now is None and isinstance(summary, (int, float)) and not isinstance(summary, bool):
                now = summary
            row = _compact_event(kind, now)
            self.recent_events.append(row)
            self._trim_events()
            self.save()
            return row
        now_v = time.time() if now is None else _as_float(now, time.time())
        self.recent_events.append({
            "ts": now_v,
            "kind": str(kind or ""),
            "ok": bool(ok),
            "summary": str(summary or "")[:180],
        })
        self._trim_events()
        self.save()
        return self.recent_events[-1]

    def add_stat(self, key, n=1):
        if key not in _STAT_KEYS:
            return 0
        try:
            n = int(n)
        except (TypeError, ValueError):
            return _as_int(self.stats.get(key), 0)
        self.stats[key] = _as_int(self.stats.get(key), 0) + n
        self.save()
        return self.stats[key]

    def note_trip(self):
        self.stats["trips"] = _as_int(self.stats.get("trips"), 0) + 1
        self.waterline_audit["trips_since"] = _as_int(
            self.waterline_audit.get("trips_since"), 0) + 1
        self.save()
        return self.stats["trips"]

    def needs_waterline_audit(self, interval_s=180.0, now=None):
        now_v = time.time() if now is None else _as_float(now, time.time())
        last = _as_float(self.waterline_audit.get("last_ts"), 0.0) or 0.0
        if last <= 0:
            return True
        try:
            interval = float(interval_s)
        except (TypeError, ValueError):
            interval = 180.0
        return (now_v - last) >= interval

    def mark_waterline_audit(self, now=None):
        now_v = time.time() if now is None else _as_float(now, time.time())
        self.waterline_audit["last_ts"] = now_v
        self.waterline_audit["trips_since"] = 0
        self.save()
        return dict(self.waterline_audit)

    def goal_done(self):
        target = _as_int(self.goal.get("target_logs"), 0)
        deposited = _as_int(self.goal.get("deposited_logs"), 0)
        return target > 0 and deposited >= target

    def brief_for_cortex(self, cur_pos=None):
        """极紧凑。只有计数和最近林区坐标，没有 visited_cells / blocked_cells 原数组。"""
        living = [row for row in self.forests if _as_int(row.get("trees"), 0) >= 2]
        nearest = self.nearest_forest(cur_pos) if cur_pos is not None else None
        if nearest is None and living:
            nearest = dict(max(living, key=lambda row: _as_float(row.get("ts"), 0.0) or 0.0))
        near_view = None
        if nearest:
            near_view = {
                "x": nearest.get("x"),
                "z": nearest.get("z"),
                "trees": _as_int(nearest.get("trees"), 0),
            }
        swept = dict((self.stats.get("swept") or {}))
        crafted = dict((self.stats.get("crafted") or {}))
        brief = {
            "goal": {
                "name": self.goal.get("name") or "",
                "target_logs": _as_int(self.goal.get("target_logs"), 0),
                "batch_logs": _as_int(self.goal.get("batch_logs"), 0),
                "deposited_logs": _as_int(self.goal.get("deposited_logs"), 0),
                "done": self.goal_done(),
            },
            "forest_count": len(living),
            "nearest_forest": near_view,
            "visited_count": len(self.visited_cells),
            "blocked_count": len(self.blocked_cells),
            "stats": {
                "trees_chopped": _as_int(self.stats.get("trees_chopped"), 0),
                "stumps_dug": _as_int(self.stats.get("stumps_dug"), 0),
                "trips": _as_int(self.stats.get("trips"), 0),
                "escapes": _as_int(self.stats.get("escapes"), 0),
                "reflex_interrupts": _as_int(self.stats.get("reflex_interrupts"), 0),
                "cortex_calls": _as_int(self.stats.get("cortex_calls"), 0),
                "swept": swept,
                "crafted": crafted,
            },
            "waterline_audit": {
                "last_ts": _as_float(self.waterline_audit.get("last_ts"), 0.0) or 0.0,
                "trips_since": _as_int(self.waterline_audit.get("trips_since"), 0),
            },
        }
        events = [dict(row) for row in self.recent_events[-3:]]
        if events:
            brief["recent_events"] = events
        return brief

    def save(self):
        if self._memory_only or not self.path:
            return False
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        payload = self.to_dict()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, self.path)
        return True

    def to_dict(self):
        return {
            "goal": dict(self.goal),
            "visited_cells": [list(pair) for pair in self.visited_cells],
            "blocked_cells": [list(pair) for pair in self.blocked_cells],
            "forests": [dict(row) for row in self.forests if isinstance(row, dict)],
            "stats": _copy_stats(self.stats),
            "waterline_audit": {
                "last_ts": _as_float(self.waterline_audit.get("last_ts"), 0.0) or 0.0,
                "trips_since": _as_int(self.waterline_audit.get("trips_since"), 0),
            },
            "recent_events": [dict(row) for row in self.recent_events[-_EVENT_CAP:]],
        }

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                raw = json.load(handle)
        except Exception:
            return
        if isinstance(raw, dict):
            self._apply(raw)

    def _apply(self, raw):
        goal = raw.get("goal") if isinstance(raw.get("goal"), dict) else {}
        fresh = _empty_goal()
        fresh["name"] = str(goal.get("name") or "")
        fresh["target_logs"] = _as_int(goal.get("target_logs"), 0)
        fresh["batch_logs"] = _as_int(goal.get("batch_logs"), 0)
        fresh["deposited_logs"] = _as_int(goal.get("deposited_logs"), 0)
        self.goal = fresh
        self.visited_cells = _merge_cells([], raw.get("visited_cells"))
        self.blocked_cells = _merge_cells([], raw.get("blocked_cells"))
        forests = []
        for row in raw.get("forests") or []:
            if not isinstance(row, dict):
                continue
            xz = _xz(row)
            if xz is None:
                continue
            forests.append({
                "x": xz[0],
                "z": xz[1],
                "trees": _as_int(row.get("trees"), 0),
                "ts": _as_float(row.get("ts"), 0.0) or 0.0,
            })
        self.forests = forests
        self.stats = _copy_stats(raw.get("stats"))
        audit = raw.get("waterline_audit") if isinstance(raw.get("waterline_audit"), dict) else {}
        self.waterline_audit = {
            "last_ts": _as_float(audit.get("last_ts"), 0.0) or 0.0,
            "trips_since": _as_int(audit.get("trips_since"), 0),
        }
        events = []
        for row in raw.get("recent_events") or []:
            if not isinstance(row, dict):
                continue
            if row.get("type"):
                events.append(_compact_event(row, row.get("ts")))
                continue
            events.append({
                "ts": _as_float(row.get("ts"), 0.0) or 0.0,
                "kind": str(row.get("kind") or ""),
                "ok": bool(row.get("ok")),
                "summary": str(row.get("summary") or ""),
            })
        self.recent_events = events
        self._trim_events()

    def _trim_events(self):
        """急性变化最多 6 条；宏事件总上限仍是 10，旧简报体的用例不变。"""
        rows = list(self.recent_events)
        changes = [i for i, row in enumerate(rows)
                   if isinstance(row, dict) and row.get("type")]
        if len(changes) > _CHANGE_EVENT_CAP:
            drop = set(changes[:-_CHANGE_EVENT_CAP])
            rows = [row for i, row in enumerate(rows) if i not in drop]
        if len(rows) > _EVENT_CAP:
            rows = rows[-_EVENT_CAP:]
        self.recent_events = rows

    def _add_bucket(self, bucket, prefab, count):
        prefab = str(prefab or "")
        if not prefab:
            return 0
        try:
            n = int(count)
        except (TypeError, ValueError):
            n = 1
        if n == 0:
            return _as_int((self.stats.get(bucket) or {}).get(prefab), 0)
        store = self.stats.setdefault(bucket, {})
        if not isinstance(store, dict):
            store = {}
            self.stats[bucket] = store
        store[prefab] = _as_int(store.get(prefab), 0) + n
        self.save()
        return store[prefab]

    def _nearest_forest_rec(self, xz, limit, min_trees):
        best = None
        best_dist = None
        for row in self.forests:
            if not isinstance(row, dict):
                continue
            if _as_int(row.get("trees"), 0) < min_trees:
                continue
            dist = _dist(xz, _xz(row))
            if dist is None:
                continue
            if limit is not None and dist > limit:
                continue
            if best is None or dist < best_dist - 1e-9:
                best = row
                best_dist = dist
        return best

    def _cap_forests(self):
        if len(self.forests) <= _FOREST_CAP:
            return
        ranked = sorted(
            self.forests,
            key=lambda row: _as_float(row.get("ts"), 0.0) or 0.0,
            reverse=True,
        )
        self.forests = ranked[:_FOREST_CAP]


def _compact_event(event, now=None):
    """急性变化压成紧凑行。只留能影响决策的几个键，不塞原始视野。"""
    row = {
        "type": str(event.get("type") or "")[:32],
        "ts": time.time() if now is None else _as_float(now, time.time()),
    }
    for key in ("reason", "detail"):
        val = event.get(key)
        if val:
            row[key] = str(val)[:120]
    for key in ("from", "to", "hp"):
        val = event.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            row[key] = val
    delta = event.get("delta")
    if isinstance(delta, (int, float)) and not isinstance(delta, bool):
        row["delta"] = delta
    scene = event.get("scene")
    if scene:
        row["scene"] = str(scene)[:16]
    return row


def _cell_tuples(rows):
    out = []
    seen = set()
    for row in rows or []:
        cell = _cell(row)
        if cell is None or cell in seen:
            continue
        seen.add(cell)
        out.append(cell)
    return out


def _merge_cells(existing, extra):
    seen = set(_cell_tuples(existing))
    if isinstance(extra, dict):
        extra = extra.keys()
    for row in extra or []:
        cell = _cell(row)
        if cell is not None:
            seen.add(cell)
    return [[c[0], c[1]] for c in sorted(seen)]


def _copy_stats(raw):
    stats = _empty_stats()
    if not isinstance(raw, dict):
        return stats
    for key in _STAT_KEYS:
        stats[key] = _as_int(raw.get(key), 0)
    swept = stats["swept"]
    incoming = raw.get("swept")
    if isinstance(incoming, dict):
        for key, val in incoming.items():
            swept[str(key)] = _as_int(val, 0)
    crafted = {}
    incoming = raw.get("crafted")
    if isinstance(incoming, dict):
        for key, val in incoming.items():
            crafted[str(key)] = _as_int(val, 0)
    stats["crafted"] = crafted
    return stats
