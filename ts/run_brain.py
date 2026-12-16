#!/usr/bin/env python3
"""v2 主循环：Plan-Act-Observe。皮层想，小脑做，脊髓插队。

HUD 状态给后续 macOS 透明悬浮窗读。密钥不进日志、不进状态文件。
--dry-run 不连 adb，只在内存里走 3 轮通路。
"""
import argparse
import copy
import json
import math
import os
import re
import sys
import time


_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
DEFAULT_HUD_STATE = os.path.join(_ROOT, "config", "hud_state.json")
DEFAULT_HUD_EVENTS = os.path.join(_ROOT, "config", "hud_events.jsonl")
DEFAULT_ESCALATION_V2 = os.path.join(_ROOT, "config", "escalation_v2.json")

_FAIL_STOPS = {"BLOCKED", "NO_TARGET", "NO_TOOL", "WATERLINE_LOW", "WRONG_SCENE"}
_BAG_KEYS = ("log", "axe", "goldenaxe", "torch", "shovel", "cutgrass", "twigs", "flint",
             "pickaxe", "rocks", "goldnugget", "spear", "armorwood")
# 小脑每次快读都回调，HUD 最多 1.5 秒落一次盘。
_LIVE_SYNC_S = 1.5
# 沙盒一帧掉这么多血就记进海马体，交给皮层判断要不要休整。
_HP_DROP_NOTE = 10
# 连续这么多轮 R2 clear_panel 还没清掉面板就停手。地图/背包的红 X 打偏或者面板
# 被反复重开时，反射会每轮都命中，干跑到 MAX_CYCLES 只是空耗（实机卡过 143 轮）。
CLEAR_PANEL_STREAK_LIMIT = 5
# 加载黑屏的 scene="unknown" 最多补读几次再交给皮层。
UNKNOWN_SCENE_RETRIES = 4
_GOALS = {
    "wood_2_stacks": (40, 40),
    "wood_20_stacks": (400, 140),
    # 满仓目标：先挖金矿/石头 → 家园造科学机器提科技 → 砍木头把剩余空位塞满。
    "fill_warehouse": (640, 140),
    "tech_and_fill_warehouse": (640, 140),
    # 1 万原木等价：仓库原木 + 木板×4。60~80 格仓库装不下，全靠家园压板（2 倍压缩）。
    "wood_10k": (10000, 80),
    # 家园种田没有原木通关线，目标持续到人停。
    "home_farm": (0, 0),
}
# 目标名 → (海马体 goal mode, require_science)。表外旧目标仍是 logs 口径，行为不变。
_GOAL_MODE_META = {
    "fill_warehouse": ("fill_warehouse", False),
    "tech_and_fill_warehouse": ("tech_and_fill_warehouse", True),
    # 木板走精炼，不需要科学机器前置。
    "wood_10k": ("wood_10k", False),
    "home_farm": ("home_farm", False),
}


def resolve_goal_meta(name):
    """给 run_brain 装配用的 (mode, require_science)。旧目标返回 ("logs", False)。"""
    name = str(name or "wood_2_stacks")
    mode, require = _GOAL_MODE_META.get(name, ("logs", False))
    return mode, bool(require)


def resolve_goal(name, target_logs=None, batch_logs=None):
    """wood_2_stacks=40，wood_20_stacks=400，满仓目标 640。显式参数覆盖预设。"""
    name = str(name or "wood_2_stacks")
    if name in _GOALS:
        target, batch = _GOALS[name]
    else:
        digits = ""
        for ch in name:
            if ch.isdigit():
                digits += ch
            elif digits:
                break
        stacks = int(digits) if digits else 2
        target = stacks * 20
        batch = min(140, target) if target else 40
    if target_logs is not None:
        target = int(target_logs)
    if batch_logs is not None:
        batch = int(batch_logs)
    return name, int(target), int(batch)


def _path_of(given, default):
    if given is False:
        return None
    if given is None:
        return default
    return os.fspath(given)


def _num_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pos_list(pos):
    """世界坐标转纯 float 列表。读不到就 None，不写半截坐标进 HUD。"""
    if not isinstance(pos, (list, tuple)) or len(pos) < 2:
        return None
    out = []
    for item in pos:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            return None
    return out


# HUD 计划摘要只留工具名与脱敏参数。密钥/环境变量绝不落进 hud_state.json。
_HUD_ARG_LIMIT = 8
_HUD_SECRET_HINTS = (
    "key", "token", "secret", "password", "passwd",
    "authorization", "cookie", "credential",
)
_SECRET_RE = re.compile(r"(?:oc_sk_[A-Za-z0-9_\-]+|ghp_[A-Za-z0-9_\-]+)")


def _scrub_secret(value, limit=64):
    """过滤密钥形态并截断，避免长文本把 HUD 撑爆。"""
    text = _SECRET_RE.sub("[REDACTED]", str(value if value is not None else ""))
    return text[:limit]


def _hud_arg_value(value, depth=0):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        # NaN/Infinity 不是合法 JSON，别让它们混进 HUD。
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _scrub_secret(value)
    if isinstance(value, (list, tuple)):
        if depth >= 1:
            return None
        return [_hud_arg_value(item, depth + 1) for item in list(value)[:6]]
    if isinstance(value, dict):
        if depth >= 1:
            return None
        return _hud_args(value, depth + 1)
    return None


def _hud_args(args, depth=0):
    """计划步骤的脱敏参数摘要。带 key/token/secret 字样的参数整条丢掉。"""
    if not isinstance(args, dict) or depth > 1:
        return {}
    out = {}
    for idx, key in enumerate(args):
        if idx >= _HUD_ARG_LIMIT:
            break
        text_key = str(key)[:40]
        low = text_key.lower()
        if any(hint in low for hint in _HUD_SECRET_HINTS):
            continue
        value = _hud_arg_value(args.get(key), depth)
        if value is not None:
            out[text_key] = value
    return out


def _safe_arg_value(value, depth=0):
    """事件/宏参数保留原貌，只削掉密钥字段与密钥形态字符串。"""
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _SECRET_RE.sub("[REDACTED]", value)
    if isinstance(value, (list, tuple)):
        if depth >= 3:
            return []
        return [_safe_arg_value(item, depth + 1) for item in value]
    if isinstance(value, dict):
        if depth >= 3:
            return {}
        return _safe_args(value, depth + 1)
    return _scrub_secret(value, 240)


def _safe_args(args, depth=0):
    """事件流用的参数副本。非密钥字段原样保留，避免改掉既有行为。"""
    if not isinstance(args, dict) or depth > 3:
        return {}
    out = {}
    for key, value in args.items():
        text_key = str(key)
        if any(hint in text_key.lower() for hint in _HUD_SECRET_HINTS):
            continue
        out[text_key] = _safe_arg_value(value, depth)
    return out


def _hud_live_skeleton(now):
    """第一次快读早于首轮 _publish 时的骨架，字段与 _state 对齐。"""
    return {
        "version": 2,
        "ts": now,
        "cycle": 0,
        "kind": "live",
        "done": False,
        "goal": {},
        "scene": None,
        "phase": None,
        "clock": None,
        "waterline": "",
        "waterlines": {},
        "thought": "实时同步",
        "status": None,
        "source": None,
        "stage": "live",
        "macro": None,
        "reflex": None,
        "bag": {},
        "warehouse_log": None,
        "free_slots": None,
        "stats": {},
        "speed_ups": None,
        "plan": [],
    }


def _dump_atomic(path, payload):
    if not path:
        return False
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, path)
    return True


def _append_jsonl(path, payload):
    if not path:
        return False
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
    return True


def _result_view(res, tool=None):
    if res is None:
        return {
            "tool": tool, "ok": False, "stop_reason": "BLOCKED",
            "summary": "", "delta": {}, "steps": 0, "reflex": None,
        }
    if isinstance(res, dict):
        delta = res.get("delta")
        return {
            "tool": tool or res.get("tool"),
            "ok": bool(res.get("ok")),
            "stop_reason": str(res.get("stop_reason") or res.get("code") or "BLOCKED"),
            "summary": str(res.get("summary") or res.get("reason") or ""),
            "delta": dict(delta) if isinstance(delta, dict) else {},
            "steps": int(res.get("steps") or 0),
            "reflex": res.get("reflex"),
        }
    delta = getattr(res, "delta", None)
    return {
        "tool": tool or getattr(res, "tool", None),
        "ok": bool(getattr(res, "ok", False)),
        "stop_reason": str(getattr(res, "stop_reason", "") or "BLOCKED"),
        "summary": str(getattr(res, "summary", "") or ""),
        "delta": dict(delta) if isinstance(delta, dict) else {},
        "steps": int(getattr(res, "steps", 0) or 0),
        "reflex": getattr(res, "reflex", None),
    }


def _reflex_view(act):
    if act is None:
        return None
    if isinstance(act, dict):
        return {
            "rule_id": act.get("rule_id"),
            "action": act.get("action"),
            "reason": str(act.get("reason") or ""),
        }
    return {
        "rule_id": getattr(act, "rule_id", None),
        "action": getattr(act, "action", None),
        "reason": str(getattr(act, "reason", "") or ""),
    }


def _progress_key(hip):
    if hip is None:
        return (0, 0, 0, 0)
    goal = hip.goal if isinstance(getattr(hip, "goal", None), dict) else {}
    stats = hip.stats if isinstance(getattr(hip, "stats", None), dict) else {}
    swept = stats.get("swept") if isinstance(stats.get("swept"), dict) else {}
    crafted = stats.get("crafted") if isinstance(stats.get("crafted"), dict) else {}
    try:
        swept_n = sum(int(v or 0) for v in swept.values())
    except (TypeError, ValueError):
        swept_n = 0
    try:
        crafted_n = sum(int(v or 0) for v in crafted.values())
    except (TypeError, ValueError):
        crafted_n = 0
    try:
        deposited = int(goal.get("deposited_logs") or 0)
    except (TypeError, ValueError):
        deposited = 0
    try:
        chopped = int(stats.get("trees_chopped") or 0)
    except (TypeError, ValueError):
        chopped = 0
    return (deposited, chopped, swept_n, crafted_n)


def _grew(before, after):
    return any(a > b for a, b in zip(after, before))


def _is_fail(view):
    stop = str((view or {}).get("stop_reason") or "")
    if stop in _FAIL_STOPS:
        return True
    if stop in ("DONE", "BAG_FULL", "BATCH_REACHED", "REFLEX"):
        return False
    return not bool((view or {}).get("ok"))


def _reflex_action_name(act):
    view = _reflex_view(act)
    if not isinstance(view, dict):
        return ""
    return str(view.get("action") or "")


def _row_tool(row):
    return str((row or {}).get("tool") or "")


def _row_stop(row):
    return str((row or {}).get("stop_reason") or "")


def _is_reflex_row(row):
    return _row_stop(row) == "REFLEX" or _row_tool(row) == "REFLEX"


def _is_escape_row(row):
    if not _is_reflex_row(row):
        return False
    return _reflex_action_name((row or {}).get("reflex")) == "escape_home"


def _pingpong_escape(results):
    """travel 与 escape_home 来回切。night_hold 守夜成功不算。"""
    if not results:
        return False
    if _is_escape_row(results[-1]):
        return True
    if any(_is_escape_row(row) for row in results) and all(
        _row_tool(row) == "travel" or _is_reflex_row(row) for row in results
    ):
        return True
    return False


def _deferrable_travel(results):
    """仅成功 travel、零进展：先挂起，等紧接着的撤离反射一起判。"""
    if not results:
        return False
    for row in results:
        if _row_tool(row) != "travel" or _row_stop(row) != "DONE" or _is_fail(row):
            return False
    return True


class NervousRunner(object):
    def __init__(self, sensory, reflex_shield, hippocampus, cerebellum, cortex,
                 hud_state_path=None, hud_events_path=None, escalation_path=None,
                 max_cycles=120, max_stalls=6, logger=None,
                 max_clear_panel_streak=CLEAR_PANEL_STREAK_LIMIT,
                 unknown_retry_sleep_s=3.0):
        self.sensory = sensory
        self.reflex_shield = reflex_shield
        self.hippocampus = hippocampus
        self.cerebellum = cerebellum
        self.cortex = cortex
        self.hud_state_path = _path_of(hud_state_path, DEFAULT_HUD_STATE)
        self.hud_events_path = _path_of(hud_events_path, DEFAULT_HUD_EVENTS)
        self.escalation_path = _path_of(escalation_path, DEFAULT_ESCALATION_V2)
        try:
            self.max_cycles = max(1, int(max_cycles))
        except (TypeError, ValueError):
            self.max_cycles = 120
        try:
            self.max_stalls = max(1, int(max_stalls))
        except (TypeError, ValueError):
            self.max_stalls = 6
        try:
            self.max_clear_panel_streak = max(1, int(max_clear_panel_streak))
        except (TypeError, ValueError):
            self.max_clear_panel_streak = CLEAR_PANEL_STREAK_LIMIT
        try:
            self.unknown_retry_sleep_s = max(0.0, float(unknown_retry_sleep_s))
        except (TypeError, ValueError):
            self.unknown_retry_sleep_s = 3.0
        # 家园懒背包只在一次连续停留里唤醒一次；离开 home 清零。
        self._home_bag_woke_streak = 0
        self.logger = logger
        self._live_ts = 0.0
        self._last_hp = None
        # 本轮 _note_cycle_hp 已记过的跨轮掉血 (from, to)。用来和小脑的同一次
        # hp_drop 急性事件去重，避免同一口海马体记两遍。
        self._cycle_hp_note = None
        self._dead_flag = False
        # 当前计划步骤快照。只在 _act 里推进，_state 只读地附到 HUD。
        self._active_plan = {"steps": [], "active_idx": -1}

    def run(self):
        last_result = None
        last_decision = None
        stalls = 0
        clear_panel_streak = 0
        cycles = 0
        deferred = []
        try:
            while cycles < self.max_cycles:
                cycles += 1
                obs = self._observe()
                # 回城/进沙盒的加载黑屏只给出 scene="unknown"：先等它落定，
                # 别把瞬态当成「场景不明」丢给皮层触发 CORTEX_ESCALATE。
                obs = self._settle_unknown_scene(obs)
                self._sync_goal_truth(obs)
                self._note_cycle_hp(obs)
                # 沙盒 hp<=0 是幽灵界面，任何宏都没有意义。先停手再谈目标。
                if self._dead_guard(obs):
                    return self._halt_dead(obs, cycles, last_decision, last_result)
                if self._goal_done():
                    self._publish(
                        obs, cycles, kind="done", thought="目标已达成",
                        decision=last_decision, result=last_result,
                    )
                    return self._summary(True, "GOAL_DONE", cycles)
                reflex = self._reflex(obs)
                # 面板关不掉的止损：R2 clear_panel 每轮都会重新命中，主循环却没有任何
                # 进展。连续 max_clear_panel_streak 轮还挡着就直接升级停手，别空转。
                # 任何一轮不是 clear_panel（皮层接管 / 面板清掉了）就立刻清零。
                if _reflex_action_name(reflex) == "clear_panel":
                    clear_panel_streak += 1
                else:
                    clear_panel_streak = 0
                if reflex is not None:
                    self._note_step(obs, reflex=reflex)
                    if self._dead_guard(obs, reflex):
                        return self._halt_dead(obs, cycles, last_decision, last_result)
                    if clear_panel_streak >= self.max_clear_panel_streak:
                        self._write_escalation(
                            "STALLED", cycles, obs, last_decision, last_result,
                        )
                        self._publish(
                            obs, cycles, kind="escalate",
                            thought="连续 %d 轮关面板失败，止损" % clear_panel_streak,
                            decision=last_decision, result=last_result,
                            reflex=reflex,
                        )
                        return self._summary(False, "STALLED", cycles)
                    # 黄昏末段备火把：走小脑 _run_reflex，不算逃跑、不计入死循环。
                    if _reflex_action_name(reflex) == "prep_torch":
                        cb = self.cerebellum
                        run = getattr(cb, "_run_reflex", None) if cb is not None else None
                        if callable(run):
                            try:
                                run(reflex, obs)
                            except Exception:
                                pass
                        self._publish(
                            obs, cycles, kind="reflex", reflex=reflex,
                            thought="黄昏末段静默备火把", decision=last_decision,
                        )
                        continue
                    self._publish(
                        obs, cycles, kind="reflex", reflex=reflex,
                        thought="脊髓接管", decision=last_decision,
                    )
                    pending = deferred
                    deferred = []
                    # 进沙盒秒遇临夜逃回家：travel 后紧接着 escape_home 且零进展，计入 stalls。
                    # night_hold 守过黑夜不走这条，也不清掉已有 stalls。
                    if _reflex_action_name(reflex) == "escape_home" and pending:
                        row = {
                            "tool": "REFLEX",
                            "ok": True,
                            "stop_reason": "REFLEX",
                            "summary": str(getattr(reflex, "reason", "") or ""),
                            "delta": {},
                            "steps": 0,
                            "reflex": reflex,
                        }
                        last_result = row
                        if self._stall_cycle(list(pending) + [row]):
                            stalls += 1
                    if stalls >= self.max_stalls:
                        self._write_escalation(
                            "STALL_ESCALATE", cycles, obs, last_decision, last_result,
                        )
                        self._publish(
                            obs, cycles, kind="escalate", thought="连续无进展，止损",
                            decision=last_decision, result=last_result,
                        )
                        return self._summary(False, "STALL_ESCALATE", cycles)
                    continue
                # 家园主背包启动/回城是懒加载的：皮层规划前开合一次唤醒，
                # 但同一次家园停留只做一次，空包也不会每轮空点。
                obs = self._maybe_wake_home_bag(obs)
                decision = self._think(obs, last_result)
                last_decision = decision
                status = str(decision.get("status") or "continue")
                if status == "done" and self._goal_done():
                    self._publish(
                        obs, cycles, kind="done", thought=decision.get("thought"),
                        decision=decision,
                    )
                    return self._summary(True, "GOAL_DONE", cycles)
                if status == "escalate":
                    self._publish(
                        obs, cycles, kind="escalate", thought=decision.get("thought"),
                        decision=decision, result=last_result,
                    )
                    self._write_escalation(
                        "CORTEX_ESCALATE", cycles, obs, decision, last_result,
                    )
                    return self._summary(False, "CORTEX_ESCALATE", cycles)
                before = _progress_key(self.hippocampus)
                results = self._act(obs, cycles, decision, last_result)
                if results:
                    last_result = results[-1]
                if self._dead_guard(obs, results=results):
                    return self._halt_dead(obs, cycles, decision, last_result)
                after = _progress_key(self.hippocampus)
                if _grew(before, after):
                    stalls = 0
                    deferred = []
                elif self._stall_cycle(results):
                    stalls += 1
                    deferred = []
                elif _deferrable_travel(results):
                    # 零进展的 travel 先挂起，等下一轮 REFLEX 再判乒乓。
                    deferred = list(results)
                else:
                    stalls = 0
                    deferred = []
                if stalls >= self.max_stalls:
                    self._write_escalation(
                        "STALL_ESCALATE", cycles, obs, decision, last_result,
                    )
                    self._publish(
                        obs, cycles, kind="escalate", thought="连续无进展，止损",
                        decision=decision, result=last_result,
                    )
                    return self._summary(False, "STALL_ESCALATE", cycles)
                self._clear_hp_drop(obs)
            return self._summary(False, "MAX_CYCLES", cycles)
        except Exception as exc:
            return self._summary(False, "RUNNER_ERROR:%s" % type(exc).__name__, cycles)

    def _observe(self):
        sens = self.sensory
        fn = getattr(sens, "observe", None) if sens is not None else None
        if not callable(fn):
            return {}
        try:
            snap = fn(force=True)
        except TypeError:
            try:
                snap = fn()
            except Exception:
                return {}
        except Exception:
            return {}
        return snap if isinstance(snap, dict) else {}

    def _sync_goal_truth(self, obs):
        """把感知到的硬事实写回海马体：科学机器已建 / 仓库格数快照。

        满仓目标的 goal_done 全靠这两个；读不到就保持旧值，绝不落 0 冒充仓满。
        仓库格数只认家园场景：沙盒/unknown 的 HomeResource 只是半份懒加载读数，
        盲目写回会把水合过的 30/60 倒退成 19/60，破坏 free<=6 防杂物保护。
        """
        hip = self.hippocampus
        if hip is None or not isinstance(obs, dict):
            return
        scene = obs.get("scene_kind")
        if scene == "home" and obs.get("has_science_machine"):
            mark = getattr(hip, "mark_science_built", None)
            if callable(mark) and not getattr(hip, "science_machine_built", False):
                try:
                    mark(True)
                except Exception:
                    pass
        if scene != "home":
            return
        free = obs.get("warehouse_free_slots")
        if free is None:
            return
        update = getattr(hip, "update_warehouse_state", None)
        if not callable(update):
            return
        args = (obs.get("warehouse_used"), obs.get("warehouse_capacity"), free)
        kwargs = {"log_partial": obs.get("warehouse_log_partial")}
        # wood_10k 的口径：仓库原木 + 木板×4。木板数量在仓库字典里，读到才透传，
        # 读不到就保持旧值，不把 None 写成 0 冒充「仓里没板」。
        house = obs.get("warehouse")
        if isinstance(house, dict):
            if house.get("log") is not None:
                kwargs["warehouse_log"] = house.get("log")
            if house.get("boards") is not None:
                kwargs["warehouse_boards"] = house.get("boards")
        try:
            # 被动观察不做水合：家园没开仓库面板前的读数常是半份，只许不降。
            update(*args, allow_decrease=False, **kwargs)
        except TypeError:
            # 旧签名 mock 不认 allow_decrease / 木板字段，逐级退回原签名。
            for key in ("warehouse_boards", "warehouse_log"):
                kwargs.pop(key, None)
            try:
                update(*args, allow_decrease=False, **kwargs)
            except TypeError:
                try:
                    update(*args, **kwargs)
                except Exception:
                    pass
            except Exception:
                pass
        except Exception:
            pass

    @staticmethod
    def _scene_of(obs):
        if not isinstance(obs, dict):
            return ""
        return str(obs.get("scene_kind") or obs.get("scene") or "")

    @classmethod
    def _scene_is_unknown(cls, obs):
        return cls._scene_of(obs) == "unknown"

    @staticmethod
    def _obs_dead(obs):
        if not isinstance(obs, dict):
            return False
        hp = _num_or_none(obs.get("hp", obs.get("health")))
        return hp is not None and hp <= 0

    def _live_unknown_settle(self):
        """加载瞬态的补读只有在真机装配下才值得 sleep，离线秒过。

        真机有 tap_fn；DS_COORDS_NO_PROBE 是离线/干跑标记，两种都别拖慢单测。
        """
        if os.environ.get("DS_COORDS_NO_PROBE"):
            return False
        cb = self.cerebellum
        return getattr(cb, "tap_fn", None) is not None

    def _settle_unknown_scene(self, obs):
        """加载瞬态 scene="unknown" 先补读，最多 4 次，等它落成 home/sandbox。

        场景不明会把离线皮层逼进 CORTEX_ESCALATE。回城黑屏那一两帧不该停手；
        但如果持续 unknown（或玩家已死），原样返回，后续行为与既有路径一致。
        """
        if not self._scene_is_unknown(obs):
            return obs
        for _ in range(UNKNOWN_SCENE_RETRIES):
            if self._obs_dead(obs):
                return obs
            if self.unknown_retry_sleep_s > 0 and self._live_unknown_settle():
                time.sleep(self.unknown_retry_sleep_s)
            fresh = self._observe()
            if not isinstance(fresh, dict) or not fresh:
                continue
            obs = fresh
            if not self._scene_is_unknown(obs) or self._obs_dead(obs):
                break
        return obs

    def _maybe_wake_home_bag(self, obs):
        """家园主背包懒加载：一次家园停留只开合一次，离开 home 就清零。

        小脑内部自己判断 _bag_looks_lazy / tap_fn，离线无副作用；这里只管
        别在真·空包上每轮重复开合。
        """
        if self._scene_of(obs) != "home":
            self._home_bag_woke_streak = 0
            return obs
        if self._home_bag_woke_streak > 0:
            return obs
        cb = self.cerebellum
        fn = getattr(cb, "_wake_home_bag", None) if cb is not None else None
        if not callable(fn):
            return obs
        self._home_bag_woke_streak = 1
        try:
            woke = fn(obs)
        except Exception:
            return obs
        if isinstance(woke, dict) and woke:
            return woke
        return obs

    def _goal_done(self):
        hip = self.hippocampus
        if hip is None or not hasattr(hip, "goal_done"):
            return False
        try:
            return bool(hip.goal_done())
        except Exception:
            return False

    def _reflex(self, obs):
        cb = self.cerebellum
        fn = getattr(cb, "_check_reflex", None) if cb is not None else None
        if not callable(fn):
            return None
        try:
            return fn(obs)
        except Exception:
            return None

    def _think(self, obs, last_result):
        brain = self.cortex
        if brain is None or not hasattr(brain, "think"):
            return {
                "thought": "没有皮层", "status": "escalate",
                "plan": [], "source": "fallback",
            }
        try:
            got = brain.think(
                obs, self.hippocampus, sensory=self.sensory, last_result=last_result,
            )
        except Exception:
            got = None
        if not isinstance(got, dict):
            return {
                "thought": "皮层无输出", "status": "escalate",
                "plan": [], "source": "fallback",
            }
        return got

    def _act(self, obs, cycles, decision, last_result):
        plan = decision.get("plan") if isinstance(decision, dict) else None
        if not isinstance(plan, list) or not plan:
            # 新一轮没有计划，就别让上一轮的面包屑继续亮着。
            self._active_plan = {"steps": [], "active_idx": -1}
            return []
        steps = [step for step in plan if isinstance(step, dict)]
        self._begin_plan(steps)
        results = []
        for idx, step in enumerate(steps):
            tool = str(step.get("tool") or "")
            args = step.get("args") if isinstance(step.get("args"), dict) else {}
            self._mark_plan(idx, "active")
            try:
                res = self.cerebellum.run_macro(tool, args)
            except Exception as exc:
                res = {
                    "ok": False, "stop_reason": "BLOCKED",
                    "summary": type(exc).__name__,
                }
            view = _result_view(res, tool)
            view["args"] = dict(args)
            results.append(view)
            fresh = self._observe() or obs
            # 这里先发布：HUD 上能同时看到前几步 ✓ 和当前步 ▶。
            self._publish(
                fresh, cycles, kind="macro", tool=tool, args=args,
                result=view, thought=(decision or {}).get("thought"),
                decision=decision, reflex=view.get("reflex"),
            )
            done = bool(view.get("ok")) and str(view.get("stop_reason") or "") == "DONE"
            self._mark_plan(idx, "done" if done else "failed")
            # 每个宏之后立刻把快读攒下的急性变化交给海马体，不攒到下一轮。
            self._note_step(fresh, reflex=view.get("reflex"), result=view)
            # 死了或宏没做完都不再派下一步，主循环统一收尾。
            if self._dead_flag or view["stop_reason"] != "DONE":
                break
        return results

    def _begin_plan(self, steps):
        """开一轮新计划：全部 pending，执行到哪一步再点哪一步的灯。"""
        rows = []
        for step in steps or []:
            if not isinstance(step, dict):
                continue
            rows.append({
                "tool": str(step.get("tool") or "")[:40],
                "args": _hud_args(step.get("args")),
                "status": "pending",
            })
        self._active_plan = {"steps": rows, "active_idx": -1}
        return self._active_plan

    def _mark_plan(self, idx, status):
        ap = self._active_plan if isinstance(getattr(self, "_active_plan", None), dict) else None
        if ap is None:
            return
        steps = ap.get("steps")
        if not isinstance(steps, list) or not (0 <= idx < len(steps)):
            return
        if status not in ("active", "done", "failed", "pending"):
            status = "pending"
        steps[idx]["status"] = status
        ap["active_idx"] = idx if status == "active" else -1

    def _finish_plan(self, kind):
        """done/escalate 是终态，别让 HUD 一直亮着 ▶。"""
        ap = self._active_plan if isinstance(getattr(self, "_active_plan", None), dict) else None
        if ap is None:
            return
        for row in ap.get("steps") or []:
            if isinstance(row, dict) and row.get("status") == "active":
                row["status"] = "done" if kind == "done" else "failed"
        ap["active_idx"] = -1

    def _stall_cycle(self, results):
        if not results:
            return True
        # 调用方已确认本轮 _grew 为 False。travel↔escape_home 乒乓计入，night_hold 不算。
        if _pingpong_escape(results):
            return True
        return all(_is_fail(row) for row in results)

    def _publish(self, obs, cycle, kind, thought=None, decision=None,
                 tool=None, args=None, result=None, reflex=None):
        if kind in ("done", "escalate"):
            self._finish_plan(kind)
        state = self._state(
            obs, cycle, kind, thought, decision, tool, args, result, reflex,
        )
        _dump_atomic(self.hud_state_path, state)
        event = self._event(state, kind, tool, args, result, reflex)
        _append_jsonl(self.hud_events_path, event)
        self._log(event)

    def _live_sync(self, obs):
        """小脑快读回调：最多 1.5 秒原子更新一次 hud_state.json。

        只改 hp/hunger/sanity/position/scene，不碰 hud_events.jsonl，也不进日志。
        Host HUD 因此能近实时看到三维，而不必等下一轮 _publish。
        """
        path = self.hud_state_path
        if not path or not isinstance(obs, dict):
            return False
        now = time.time()
        try:
            if now - float(self._live_ts) < _LIVE_SYNC_S:
                return False
        except (TypeError, ValueError):
            pass
        self._live_ts = now
        try:
            state = self._read_hud_state(path)
            if not state:
                state = _hud_live_skeleton(now)
            hp = _num_or_none(obs.get("hp", obs.get("health")))
            if hp is not None:
                state["hp"] = hp
            hunger = _num_or_none(obs.get("hunger"))
            if hunger is not None:
                state["hunger"] = hunger
            sanity = _num_or_none(obs.get("sanity"))
            if sanity is not None:
                state["sanity"] = sanity
            pos = _pos_list(obs.get("position"))
            if pos is not None:
                state["position"] = pos
            scene = obs.get("scene_kind") or obs.get("scene")
            if scene:
                state["scene"] = scene
            # 计划与移速也随快读刷新，长宏执行中 HUD 不会停在旧步骤上。
            state["plan"] = self._hud_plan_rows()
            state["speed_ups"] = self._hud_speed_ups()
            state["live_ts"] = now
            _dump_atomic(path, state)
            return True
        except Exception:
            return False

    @staticmethod
    def _read_hud_state(path):
        if not path or not os.path.isfile(path):
            return {}
        try:
            with open(path, encoding="utf-8") as handle:
                got = json.load(handle)
        except Exception:
            return {}
        return got if isinstance(got, dict) else {}

    def _drain_live_events(self):
        cb = self.cerebellum
        fn = getattr(cb, "drain_live_events", None) if cb is not None else None
        if not callable(fn):
            return []
        try:
            events = fn()
        except Exception:
            return []
        out = []
        for event in events or []:
            if not isinstance(event, dict):
                continue
            kind = str(event.get("type") or "")
            if kind == "player_dead":
                self._dead_flag = True
            if kind == "hp_drop":
                to = _num_or_none(event.get("to"))
                if to is not None:
                    # 事件已经记过这次掉血，下一轮别再重复记一遍。
                    self._last_hp = to
                note = getattr(self, "_cycle_hp_note", None)
                if note is not None:
                    sig = (_num_or_none(event.get("from")), to)
                    if sig == note:
                        # 同一口跨轮掉血，_note_cycle_hp 已经记过，别再记一遍。
                        continue
            self._record_event(event)
            out.append(event)
        return out

    def _record_event(self, event):
        hip = self.hippocampus
        fn = getattr(hip, "record_event", None) if hip is not None else None
        if not callable(fn):
            return None
        try:
            return fn(event)
        except Exception:
            return None

    def _note_step(self, obs, reflex=None, result=None):
        """一步结束：排空急性事件，顺手记反射撤离和原木增量。"""
        events = self._drain_live_events()
        scene = obs.get("scene_kind") if isinstance(obs, dict) else None
        if _reflex_action_name(reflex) == "escape_home":
            view = _reflex_view(reflex) or {}
            self._record_event({
                "type": "reflex_escape",
                "reason": str(view.get("reason") or ""),
                "scene": scene,
            })
        if isinstance(result, dict):
            delta = result.get("delta") if isinstance(result.get("delta"), dict) else {}
            try:
                logs = int(delta.get("log") or 0)
            except (TypeError, ValueError):
                logs = 0
            if logs > 0:
                self._record_event({"type": "log_gain", "delta": logs, "scene": scene})
        self._clear_hp_drop(obs)
        return events

    def _note_cycle_hp(self, obs):
        """宏与宏之间的掉血也要记账。走路里的 hp_drop 事件会用 to 回填 _last_hp 去重。

        跨轮掉血必须当轮就写进 obs["hp_drop"]：上一轮结束到这一轮开局之间挨的
        一口（Run #9c 第 4→5 轮 140→100）只记海马体的话，紧跟着的 _reflex 看不到
        痛觉，hp=100>60 又没有 hp_drop，就会放行给皮层继续探图/砍树，等于把保命
        脊髓短路。写进去之后同轮 R0 立刻接手。
        """
        if not isinstance(obs, dict):
            return
        self._cycle_hp_note = None
        hp = _num_or_none(obs.get("hp", obs.get("health")))
        if hp is None:
            return
        prev = self._last_hp
        if obs.get("scene_kind") == "sandbox" and prev is not None and hp < prev:
            drop = prev - hp
            if drop >= _HP_DROP_NOTE and hp > 0:
                self._record_event({
                    "type": "hp_drop", "from": prev, "to": hp, "delta": -drop,
                    "scene": "sandbox",
                })
                # 已有更大的 hp_drop 就保留较大值，别把同轮更重的痛觉改小。
                have = _num_or_none(obs.get("hp_drop"))
                if have is None or drop > have:
                    obs["hp_drop"] = float(drop)
                # 小脑可能同时攒了同一次掉血的急性事件，用 (from,to) 去重。
                self._cycle_hp_note = (float(prev), float(hp))
        self._last_hp = hp

    @staticmethod
    def _clear_hp_drop(obs):
        # 痛觉标记只活一轮。不清理会在内存里贴一整天，每步都误报撤离。
        if isinstance(obs, dict):
            obs.pop("hp_drop", None)

    def _dead(self, obs):
        if not isinstance(obs, dict) or obs.get("scene_kind") != "sandbox":
            return False
        hp = _num_or_none(obs.get("hp", obs.get("health")))
        return hp is not None and hp <= 0

    def _dead_guard(self, obs, reflex=None, results=None):
        if self._dead_flag:
            return True
        if _reflex_action_name(reflex) == "player_dead":
            return True
        if self._dead(obs):
            return True
        for row in results or []:
            if _row_stop(row) == "PLAYER_DEAD":
                return True
        return False

    def _halt_dead(self, obs, cycles, decision=None, last_result=None):
        """hp=0 就写升级文件、发 HUD escalate，干净返回。绝不循环点幽灵界面。"""
        self._write_escalation("PLAYER_DEAD", cycles, obs, decision, last_result)
        self._publish(
            obs, cycles, kind="escalate",
            thought="角色已死亡(hp=0)，停止自动操作等待人工处理",
            decision=decision, result=last_result,
        )
        return self._summary(False, "PLAYER_DEAD", cycles)

    def _hud_plan_rows(self):
        """只读副本。HUD 拿到的永远不是内部列表的引用。"""
        rows = []
        active_plan = getattr(self, "_active_plan", None)
        if isinstance(active_plan, dict):
            for row in active_plan.get("steps") or []:
                if not isinstance(row, dict):
                    continue
                status = str(row.get("status") or "pending")
                if status not in ("done", "active", "pending", "failed"):
                    status = "pending"
                args = row.get("args")
                rows.append({
                    "tool": str(row.get("tool") or ""),
                    "args": dict(args) if isinstance(args, dict) else {},
                    "status": status,
                })
        return rows

    def _hud_speed_ups(self):
        """移速只读，取不到就是 None，绝不因为 HUD 抛异常。"""
        pace = getattr(getattr(self.cerebellum, "move_skill", None), "speed_ups", None)
        if pace is None or isinstance(pace, bool):
            return None
        try:
            value = float(pace)
        except (TypeError, ValueError):
            return None
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return round(value, 2)

    def _state(self, obs, cycle, kind, thought, decision, tool, args, result, reflex):
        obs = obs if isinstance(obs, dict) else {}
        hip = self.hippocampus
        goal = hip.goal if hip is not None and isinstance(getattr(hip, "goal", None), dict) else {}
        stats = {}
        if hip is not None and isinstance(getattr(hip, "stats", None), dict):
            try:
                stats = copy.deepcopy(hip.stats)
            except Exception:
                stats = dict(hip.stats)
        clock = obs.get("clock") if isinstance(obs.get("clock"), dict) else None
        phase = None
        if clock and clock.get("phase"):
            phase = clock.get("phase")
        else:
            phase = obs.get("time_phase")
        try:
            import waterline
            wl = obs.get("waterlines")
            if not isinstance(wl, dict):
                wl = waterline.evaluate_waterlines(obs)
            brief = waterline.format_brief(wl)
        except Exception:
            wl = {}
            brief = ""
        bag = {}
        try:
            import waterline
            for pref in _BAG_KEYS:
                n = waterline.carried_count(obs, pref)
                if n:
                    bag[pref] = n
        except Exception:
            bag = {}
        house = obs.get("warehouse") if isinstance(obs.get("warehouse"), dict) else {}
        try:
            warehouse_log = int(house.get("log") or 0) if house else None
        except (TypeError, ValueError):
            warehouse_log = None
        reflex_view = _reflex_view(reflex if reflex is not None else (result or {}).get("reflex"))
        if reflex_view:
            reflex_view = dict(reflex_view)
            reflex_view["reason"] = _scrub_secret(reflex_view.get("reason"), 240)
        macro = None
        if tool or result:
            macro = {
                "tool": tool or (result or {}).get("tool"),
                "args": _safe_args(args),
                "stop_reason": None if not result else result.get("stop_reason"),
                "ok": None if not result else result.get("ok"),
                "summary": None if not result else _scrub_secret(result.get("summary"), 240),
            }
        decision = decision if isinstance(decision, dict) else {}
        plan_rows = self._hud_plan_rows()
        speed_ups = self._hud_speed_ups()
        return {
            "version": 2,
            "ts": time.time(),
            "cycle": int(cycle),
            "kind": kind,
            "done": self._goal_done(),
            "goal": {
                "name": goal.get("name") or "",
                "target_logs": int(goal.get("target_logs") or 0),
                "batch_logs": int(goal.get("batch_logs") or 0),
                "deposited_logs": int(goal.get("deposited_logs") or 0),
                "done": self._goal_done(),
            },
            "scene": obs.get("scene_kind") or obs.get("scene"),
            "hp": obs.get("hp", obs.get("health")),
            "hunger": obs.get("hunger"),
            "sanity": obs.get("sanity"),
            "position": obs.get("position"),
            "phase": phase,
            "clock": None if clock is None else {
                "phase": clock.get("phase"),
                "pointer_deg": clock.get("pointer_deg"),
                "deg_to_night": clock.get("deg_to_night"),
                "est_secs_to_night": clock.get("est_secs_to_night"),
            },
            "waterline": brief,
            "waterlines": wl if isinstance(wl, dict) else {},
            "thought": _scrub_secret(thought or decision.get("thought") or "", 240),
            "status": decision.get("status"),
            "source": decision.get("source"),
            "stage": tool or (reflex_view or {}).get("action") or kind,
            "macro": macro,
            "reflex": reflex_view,
            "bag": bag,
            "warehouse_log": warehouse_log,
            "free_slots": obs.get("bag_free_slots", obs.get("free_slots")),
            "stats": stats,
            "speed_ups": speed_ups,
            "plan": plan_rows,
        }

    def _event(self, state, kind, tool, args, result, reflex):
        goal = state.get("goal") or {}
        clock = state.get("clock") or {}
        reflex_view = state.get("reflex")
        summary = (None if not result else result.get("summary")) or (
            (reflex_view or {}).get("reason")
        )
        if summary is not None:
            summary = _scrub_secret(summary, 240)
        return {
            "ts": state.get("ts"),
            "cycle": state.get("cycle"),
            "kind": kind,
            "tool": tool,
            "args": _safe_args(args),
            "stop_reason": None if not result else result.get("stop_reason"),
            "ok": None if not result else result.get("ok"),
            "summary": summary,
            "thought": state.get("thought"),
            "status": state.get("status"),
            "source": state.get("source"),
            "scene": state.get("scene"),
            "phase": state.get("phase"),
            "deg_to_night": clock.get("deg_to_night") if isinstance(clock, dict) else None,
            "est_secs_to_night": clock.get("est_secs_to_night") if isinstance(clock, dict) else None,
            "waterline": state.get("waterline"),
            "deposited_logs": goal.get("deposited_logs"),
            "target_logs": goal.get("target_logs"),
            "warehouse_log": state.get("warehouse_log"),
            "reflex": reflex_view,
        }

    def _log(self, payload):
        try:
            line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        except Exception:
            line = str(payload)
        fn = self.logger
        if fn is None:
            print(line, flush=True)
            return
        if callable(fn):
            fn(line)
            return
        write = getattr(fn, "write", None)
        if callable(write):
            write(line + "\n")
            flush = getattr(fn, "flush", None)
            if callable(flush):
                flush()

    def _write_escalation(self, reason, cycles, obs, decision, last_result):
        hip = self.hippocampus
        goal = hip.goal if hip is not None and isinstance(getattr(hip, "goal", None), dict) else {}
        stats = {}
        if hip is not None and isinstance(getattr(hip, "stats", None), dict):
            try:
                stats = copy.deepcopy(hip.stats)
            except Exception:
                stats = dict(hip.stats)
        decision = decision if isinstance(decision, dict) else {}
        obs = obs if isinstance(obs, dict) else {}
        payload = {
            "version": 2,
            "reason": reason,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "cycles": int(cycles),
            "goal": {
                "name": goal.get("name") or "",
                "target_logs": int(goal.get("target_logs") or 0),
                "batch_logs": int(goal.get("batch_logs") or 0),
                "deposited_logs": int(goal.get("deposited_logs") or 0),
            },
            "scene": obs.get("scene_kind") or obs.get("scene"),
            "thought": str(decision.get("thought") or "")[:240],
            "status": decision.get("status"),
            "source": decision.get("source"),
            "last_result": _public_result(last_result),
            "stats": stats,
        }
        _dump_atomic(self.escalation_path, payload)

    def _summary(self, done, reason, cycles):
        hip = self.hippocampus
        goal = hip.goal if hip is not None and isinstance(getattr(hip, "goal", None), dict) else {}
        stats = {}
        if hip is not None and isinstance(getattr(hip, "stats", None), dict):
            try:
                stats = copy.deepcopy(hip.stats)
            except Exception:
                stats = dict(hip.stats)
        try:
            deposited = int(goal.get("deposited_logs") or 0)
        except (TypeError, ValueError):
            deposited = 0
        try:
            target = int(goal.get("target_logs") or 0)
        except (TypeError, ValueError):
            target = 0
        try:
            calls = int(stats.get("cortex_calls") or 0)
        except (TypeError, ValueError):
            calls = 0
        try:
            interrupts = int(stats.get("reflex_interrupts") or 0)
        except (TypeError, ValueError):
            interrupts = 0
        return {
            "done": bool(done),
            "reason": str(reason or ""),
            "cycles": int(cycles),
            "deposited_logs": deposited,
            "target_logs": target,
            "cortex_calls": calls,
            "reflex_interrupts": interrupts,
            "stats": stats,
        }


def _public_result(last):
    if last is None:
        return None
    if isinstance(last, dict):
        return {
            "tool": last.get("tool"),
            "ok": last.get("ok"),
            "stop_reason": last.get("stop_reason"),
            "summary": str(last.get("summary") or "")[:180],
        }
    return {
        "tool": getattr(last, "tool", None),
        "ok": getattr(last, "ok", None),
        "stop_reason": getattr(last, "stop_reason", None),
        "summary": str(getattr(last, "summary", "") or "")[:180],
    }


def build_live_stack(goal_name="wood_2_stacks", target_logs=None, batch_logs=None,
                     offline=False, reset_memory=False, max_cycles=120):
    """真机装配。时钟只在本地读轮盘像素，截图不进皮层。"""
    import actions
    import clock
    import craft_skill
    import gamestate_fast
    import hud_locator
    import move_skill
    import perception
    import skill_pack
    import state

    import cortex as cortex_mod
    import hippocampus as hip_mod
    import muscle_memory
    import reflex_shield
    import sensory as sensory_mod

    name, target, batch = resolve_goal(goal_name, target_logs, batch_logs)
    coords = actions.Coords()

    # 本轮时钟截图顺手留给红叉检测，用完即清，避免旧帧把世界当成还开着面板。
    last_img = {"arr": None}

    def clock_countdown_fn():
        arr = hud_locator._screencap()
        last_img["arr"] = arr
        return clock.night_countdown(arr)

    def panel_detect_fn():
        arr = last_img.get("arr")
        last_img["arr"] = None
        if arr is None:
            try:
                arr = hud_locator._screencap()
            except Exception:
                return None
        try:
            if clock.has_close_x(arr):
                return "overlay"
        except Exception:
            return None
        return None

    perc = perception.Perception(
        gs_mod=gamestate_fast, clock_fn=None, home_level=4,
    )
    sens = sensory_mod.Sensory(
        perc, clock_countdown_fn=clock_countdown_fn,
        panel_detect_fn=panel_detect_fn,
    )
    hip = hip_mod.Hippocampus(load=not reset_memory)
    if reset_memory:
        hip.visited_cells = []
        hip.blocked_cells = []
        hip.forests = []
        hip.recent_events = []
        hip.stats = hip_mod._empty_stats()
        hip.waterline_audit = hip_mod._empty_audit()
    mode, require_science = resolve_goal_meta(name)
    hip.set_goal(name, target, batch_logs=batch,
                 mode=mode, require_science=require_science)

    log = actions.LogTail(state.EVENT_PATTERNS)
    _acts, run = actions.build_actions(coords, log)

    def tap_fn(*a, **_k):
        if len(a) == 1 and isinstance(a[0], str):
            return run(a[0])
        if len(a) == 1 and isinstance(a[0], (tuple, list)) and len(a[0]) >= 2:
            return actions.tap(a[0][0], a[0][1])
        if len(a) >= 2:
            return actions.tap(a[0], a[1])
        return None

    move = move_skill.MoveSkill(coords, swipe_fn=actions.swipe)
    craft = craft_skill.CraftSkill(
        coords, run,
        confirm_tap_fn=actions._confirm_tap,
        text_input_fn=actions.input_text,
        tap_fn=lambda key: actions.tap(*coords.get(key)),
    )

    def craft_fn(item, snap=None):
        cn = {"axe": "斧子", "torch": "火把", "shovel": "铲子",
              "spear": "长矛", "armorwood": "木甲"}.get(item, item)
        src = snap if isinstance(snap, dict) else getattr(perc, "_full", None)
        scene = None
        if isinstance(src, dict):
            scene = src.get("scene_kind") or src.get("scene")
        path = skill_pack._craft_path(item, scene)
        if path and all(coords.verified(k) for k in path):
            got = craft.execute(
                item, cn, strategy="category",
                tab_key=path[0], cat_key=path[1], slot_key=path[2],
            )
            if isinstance(got, dict) and got.get("next_panel") == "craft" and coords.verified("panel_close"):
                try:
                    if clock.has_red_close_x(hud_locator._screencap()):
                        actions.tap(*coords.get("panel_close"))
                except Exception:
                    pass
                got = dict(got)
                got["next_panel"] = None
            return got
        return {
            "ok": False,
            "code": "NO_TOOL",
            "reason": "分类坐标未验证，拒绝盲点制造",
            "recipe": item,
        }

    reg = skill_pack.build_registry(
        tap_fn=tap_fn,
        read_fast_fn=perc.read_fast,
        read_full_fn=lambda: perc.read_full(force=True),
        # 轻量读：换装核验只要背包（~0.55s），找树/找桩只要单位（~1.9s）。
        read_inv_fn=perc.read_inventory,
        read_nearby_fn=perc.read_nearby,
        move_skill=move,
        craft_skill=craft,
        craft_fn=craft_fn,
        coords=coords,
        run_fn=run,
        settle_s=1.2,
        equip_settle_s=1.0,
        enter_settle_s=1.2,
        escape_settle_s=1.0,
        # 真机 EquipSkill 靠这一帧动态定位物品菜单的「装备」按钮：
        # slot=0 长矛的按钮在 (2004, 261)，静态 bag_menu_equip 会点空。
        grab_fn=hud_locator._screencap,
        has_close_x_fn=lambda: clock.has_close_x(hud_locator._screencap()),
        # 04:00 每日签到弹窗《探险启程》：清面板和 R2 都要认这个红叉。
        has_daily_popup_fn=lambda: clock.has_daily_popup_close_x(hud_locator._screencap()),
        # 04:00《开服公告》盖在签到弹窗之上：清面板优先关公告，再露出签到弹窗。
        has_announcement_popup_fn=lambda: clock.has_announcement_popup_close_x(
            hud_locator._screencap()),
        # 自卫清怪的入夜熔断要能在砍怪间隙极速复查轮盘（只读像素，不进皮层）。
        clock_fn=sens.check_clock_only,
        # 砍树热循环：默认 0.65 太慢。真机 0.30，叠加 tap ~0.25s 后约 0.55s/下，
        # 5 刀一批的挨咬检测从 ~4.5s 收到 ~2.7s。WoodcutSkill 离线默认仍是 0.65。
        swing_sleep=0.30,
        # 5 批 × 5 刀 × ~0.55s/下 只有 ~13.7 秒，3 阶常青树要 ~15 秒才倒，
        # 大号树连着两轮砍到上限还站着。7 批给到 ~19 秒；树倒立刻退出，
        # 中小树一秒都不多花。
        max_batches=7,
    )
    # 真机没标定开背包吃食物。家园 ≤5 级回城约 5 秒免费回满，关掉进食避免空点卡死。
    # 传 coords：btn_attack 未验证时脊髓绝不放行自卫反杀。
    shield = reflex_shield.ReflexShield(can_eat=False, coords=coords)
    # 遮挡面板只有 overlay 一档；给脊髓挂一个独立的 04:00 签到弹窗探测器，
    # 免得感知层没给 panel 时签到弹窗一直盖着屏幕空转。
    shield.daily_popup_fn = lambda: clock.has_daily_popup_close_x(
        hud_locator._screencap())
    # 开服公告盖在签到弹窗之上，脊髓 R2 先认公告红叉。
    shield.announcement_popup_fn = lambda: clock.has_announcement_popup_close_x(
        hud_locator._screencap())
    cb = muscle_memory.Cerebellum(
        sens, shield, hip, reg,
        move_skill=move, tap_fn=tap_fn, coords=coords,
        night_poll_s=2.0, rest_poll_s=2.0, sweep_settle_s=0.6,
    )
    brain = cortex_mod.Cortex(offline=bool(offline))
    runner = NervousRunner(
        sens, shield, hip, cb, brain, max_cycles=max_cycles,
    )
    # 近实时 HUD：小脑每次快读都回调，Runner 自己节流到 1.5 秒。
    cb.on_live_sync = runner._live_sync
    runner._live_log = log
    return runner


def _dry_run(args):
    """纯内存走 3 轮。不构造真机栈，所以不会去连 adb。"""
    os.environ["DS_COORDS_NO_PROBE"] = "1"
    import hippocampus as hip_mod
    import muscle_memory
    import reflex_shield

    import cortex as cortex_mod

    name, target, batch = resolve_goal(args.goal, args.target_logs, args.batch_logs)
    world = _DryWorld()
    sens = _DrySens(world)
    hip = hip_mod.Hippocampus(path=False)
    mode, require_science = resolve_goal_meta(name)
    hip.set_goal(name, target, batch_logs=batch,
                 mode=mode, require_science=require_science)
    reg = _DryReg(world)
    shield = reflex_shield.ReflexShield()
    cb = muscle_memory.Cerebellum(
        sens, shield, hip, reg,
        move_skill=_DryMove(world),
        night_poll_s=0.0, rest_poll_s=0.0, sweep_settle_s=0.0,
    )
    brain = cortex_mod.Cortex(offline=True)
    runner = NervousRunner(
        sens, shield, hip, cb, brain,
        hud_state_path=False, hud_events_path=False, escalation_path=False,
        max_cycles=3, max_stalls=6,
    )
    summary = runner.run()
    print(json.dumps({
        "dry_run": True,
        "done": summary.get("done"),
        "reason": summary.get("reason"),
        "cycles": summary.get("cycles"),
        "deposited_logs": summary.get("deposited_logs"),
        "target_logs": summary.get("target_logs"),
        "cortex_calls": summary.get("cortex_calls"),
    }, ensure_ascii=False), flush=True)
    if not summary.get("cycles"):
        return 1
    return 0


class _DryWorld(object):
    def __init__(self):
        self.snap = {
            "scene_kind": "home",
            "in_world": True,
            "hp": 150,
            "hunger": 160,
            "sanity": 150,
            "position": [0.0, 0.0, 0.0],
            "time_phase": None,
            "clock": None,
            "panel": None,
            "hostiles": [],
            "nearby": [],
            "choppable_trees": [],
            "inventory": {
                "cutgrass": 0, "twigs": 0, "flint": 0,
                "axe": 0, "torch": 0, "shovel": 0, "log": 0,
                "pickaxe": 1,
            },
            "bag_free_slots": 10,
            "equipped": None,
            "home_level": 4,
            "warehouse": {"log": 0},
        }

    def observe(self, force=False, **kwargs):
        if self.snap.get("scene_kind") == "sandbox":
            self.snap["clock"] = {
                "dial": True, "phase": "day", "pointer_deg": 90.0,
                "deg_to_night": 180.0, "est_secs_to_night": 240.0,
            }
            self.snap["time_phase"] = "day"
        else:
            self.snap["clock"] = None
            self.snap["time_phase"] = None
        return self.snap

    def check_clock_only(self):
        if self.snap.get("scene_kind") != "sandbox":
            return None
        return {
            "dial": True, "phase": "day", "pointer_deg": 90.0,
            "deg_to_night": 180.0, "est_secs_to_night": 240.0,
        }

    def read_fast(self):
        return {
            "scene_kind": self.snap.get("scene_kind"),
            "hp": self.snap.get("hp"),
            "position": list(self.snap.get("position") or [0, 0, 0]),
            "equipped": self.snap.get("equipped"),
            "in_world": True,
        }

    def invalidate(self):
        return None


class _DrySens(object):
    def __init__(self, world):
        self.world = world
        self.perception = world

    def observe(self, force=False, **kwargs):
        return self.world.observe(force=force)

    def check_clock_only(self):
        return self.world.check_clock_only()

    def read_fast(self):
        return self.world.read_fast()


class _DryMove(object):
    def __init__(self, world):
        self.world = world

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        z = target[2] if len(target) > 2 else target[1]
        self.world.snap["position"] = [float(target[0]), 0.0, float(z)]
        return {"ok": True, "arrived": True, "dist": 0.2}


class _DrySkill(object):
    def __init__(self, fn):
        self.fn = fn

    def execute(self, snap=None, **kwargs):
        if self.fn is None:
            return {"ok": True, "code": "OK", "reason": "dry", "delta": {}}
        return self.fn(snap, **kwargs)

    def escape_home(self, snap=None, **kwargs):
        return self.execute(snap, **kwargs)


class _DryReg(object):
    def __init__(self, world):
        self.world = world

        def enter(snap=None, **kwargs):
            world.snap["scene_kind"] = "sandbox"
            world.snap["nearby"] = [
                {"id": 1, "prefab": "grass", "actions": [8], "dist": 1.0, "x": 1, "z": 0},
                {"id": 2, "prefab": "sapling", "actions": [8], "dist": 1.2, "x": 0, "z": 1},
                {"id": 3, "prefab": "flint", "actions": [9], "dist": 1.4, "x": 1, "z": 1},
            ]
            world.snap["choppable_trees"] = [
                {"id": 9, "prefab": "evergreen", "actions": [5], "dist": 3.0, "x": 4, "z": 0},
            ]
            # 矿区：金矿石 rock2。tech_and_fill_warehouse 的前半段就要挖它。
            world.snap["nearby"].append(
                {"id": 4, "prefab": "rock2", "actions": [10],
                 "dist": 5.0, "x": 5, "z": 5},
            )
            # 干跑世界里随身带 8 根原木：够造科学机器的 4 根，好看清两段通路。
            inv = world.snap.setdefault("inventory", {})
            inv["log"] = max(int(inv.get("log") or 0), 8)
            return {"ok": True, "code": "OK", "reason": "进沙盒", "delta": {}}

        def home(snap=None, **kwargs):
            world.snap["scene_kind"] = "home"
            world.snap["nearby"] = []
            world.snap["choppable_trees"] = []
            return {"ok": True, "code": "OK", "reason": "回家", "delta": {}}

        def craft(item, cost):
            def fn(snap=None, **kwargs):
                inv = (snap or world.snap).setdefault("inventory", {})
                for pref, need in cost.items():
                    if int(inv.get(pref) or 0) < need:
                        return {"ok": False, "code": "NO_TOOL", "reason": "缺料", "delta": {}}
                for pref, need in cost.items():
                    inv[pref] = int(inv.get(pref) or 0) - need
                inv[item] = int(inv.get(item) or 0) + 1
                return {"ok": True, "code": "OK", "reason": "造%s" % item, "delta": {item: 1}}
            return fn

        def mine(snap=None, **kwargs):
            # 干跑只演示通路：每趟稳定吐 2 金块 + 3 石头，不模拟碎矿动画。
            src = snap if isinstance(snap, dict) else world.snap
            inv = src.setdefault("inventory", {})
            inv["goldnugget"] = int(inv.get("goldnugget") or 0) + 2
            inv["rocks"] = int(inv.get("rocks") or 0) + 3
            return {"ok": True, "code": "OK", "reason": "挖矿", "delta": {}}

        def build(snap=None, **kwargs):
            return {"ok": True, "code": "OK", "reason": "科学机器已放置",
                    "delta": {"researchlab": 1}}

        self._skills = {
            "enter_sandbox": _DrySkill(enter),
            "escape_home": _DrySkill(home),
            "craft_axe": _DrySkill(craft("axe", {"twigs": 1, "flint": 1})),
            "craft_torch": _DrySkill(craft("torch", {"cutgrass": 2, "twigs": 2})),
            "craft_shovel": _DrySkill(craft("shovel", {"twigs": 2, "flint": 2})),
            "craft_pickaxe": _DrySkill(craft("pickaxe", {"twigs": 2, "flint": 2})),
            "mine_rock": _DrySkill(mine),
            "place_building": _DrySkill(build),
            "night_hold": _DrySkill(None),
            "clear_panel": _DrySkill(None),
            "eat_recovery": _DrySkill(None),
        }

    def get(self, name):
        return self._skills.get(name)


def _configure_utf8_stdio():
    """Windows 控制台默认 cp1252/GBK，打印中文 JSON 会 UnicodeEncodeError。

    有 reconfigure 就切到 UTF-8 + replace；没有就跳过，不影响其它平台。
    """
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            try:
                _s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv=None):
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="v2 仿生神经主循环")
    parser.add_argument("--goal", default="wood_2_stacks")
    parser.add_argument("--target-logs", type=int, default=None)
    parser.add_argument("--batch-logs", type=int, default=None)
    parser.add_argument("--max-cycles", type=int, default=120)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--reset-memory", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.dry_run:
        try:
            return _dry_run(args)
        except Exception as exc:
            print(json.dumps({
                "dry_run": True, "ok": False, "error": type(exc).__name__,
                "summary": str(exc)[:180],
            }, ensure_ascii=False), flush=True)
            return 1
    runner = build_live_stack(
        goal_name=args.goal,
        target_logs=args.target_logs,
        batch_logs=args.batch_logs,
        offline=bool(args.offline),
        reset_memory=bool(args.reset_memory),
        max_cycles=args.max_cycles,
    )
    try:
        summary = runner.run()
    finally:
        log = getattr(runner, "_live_log", None)
        close = getattr(log, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
    print(json.dumps({
        "done": summary.get("done"),
        "reason": summary.get("reason"),
        "cycles": summary.get("cycles"),
        "deposited_logs": summary.get("deposited_logs"),
        "target_logs": summary.get("target_logs"),
        "cortex_calls": summary.get("cortex_calls"),
        "reflex_interrupts": summary.get("reflex_interrupts"),
    }, ensure_ascii=False), flush=True)
    return 0 if summary.get("done") else 1


if __name__ == "__main__":
    sys.exit(main() or 0)
