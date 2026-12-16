#!/usr/bin/env python3
"""宿主机透明 HUD 的只读模型层。零第三方依赖，不 import adb / 游戏模块。

只读订阅：
  config/hud_state.json   主循环原子落盘的快照
  config/hud_events.jsonl 追加事件流

任何读取失败都退化成空数据，绝不把异常抛给浮窗。密钥形态（oc_sk_* / ghp_*）
在入模型前就替换成 [REDACTED]，HUD 页面拿不到原始串。
"""
import json
import math
import os
import re
import time


# 计划/事件里出现的工具名 -> 中文短标签。未知工具原样显示。
_TOOL_CN = {
    "harvest_forest": "采集林区",
    "explore_and_replenish": "探索补给",
    "goto_landmark": "前往地标",
    "craft_gear": "制作装备",
    "home_pitstop": "家园补给",
    "travel": "赶路",
    "enter_sandbox": "进入沙盒",
    "escape_home": "撤离回家",
    "night_hold": "守夜",
    "warehouse_deposit": "入库",
    "woodcut": "砍树",
    "craft_axe": "造斧",
    "craft_torch": "造火把",
    "craft_shovel": "造铲",
    "rest_home": "家园休息",
    "clear_panel": "关面板",
    "live": "实时同步",
    "reflex": "脊髓反射",
    # 仓库升星与升级料采集（胡萝卜 / 捕蝶 / 便便）。
    "upgrade_warehouse": "升级仓库",
    "gather_upgrade_materials": "收集升级料",
    "hunt_butterfly": "捕蝶",
    "gather_carrot": "拔胡萝卜",
    "gather_poop": "捡便便",
    "drop_surplus": "丢多余火把",
    "home_farm_maintain": "家园种田",
    "home_transplant": "家园移栽",
    "sandbox_farm_forage": "沙盒顺路",
}

# 事件流水左侧的彩色动作标签，比完整工具名更适合一行显示。
_EVENT_BADGE = {
    "harvest_forest": "砍树",
    "explore_and_replenish": "补给",
    "goto_landmark": "前往",
    "craft_gear": "制作",
    "home_pitstop": "回城",
    "travel": "赶路",
    "enter_sandbox": "进沙盒",
    "escape_home": "撤离",
    "night_hold": "守夜",
    "warehouse_deposit": "入库",
    "woodcut": "砍树",
    "craft_axe": "造斧",
    "craft_torch": "造火把",
    "craft_shovel": "造铲",
    "upgrade_warehouse": "升级",
    "gather_upgrade_materials": "寻料",
    "hunt_butterfly": "捕蝶",
    "gather_carrot": "采萝卜",
    "gather_poop": "捡便",
    "drop_surplus": "丢弃",
    "home_farm_maintain": "种田",
    "home_transplant": "移栽",
    "sandbox_farm_forage": "顺路",
}

_GOAL_TITLES = {
    "wood_2_stacks": "两堆原木战役",
    "wood_20_stacks": "20 组原木战役",
    "fill_warehouse": "满仓战役",
    "tech_and_fill_warehouse": "满仓战役（科技先行）",
    # 纯原木口径：仓库原木 + 本轮入库，木板×4 只做展示折算，不算进度。
    "wood_10k": "1 万纯原木战役",
    "home_farm": "家园种田",
}

_SCENE_LABEL = {"sandbox": "沙盒", "home": "家园", "unknown": "未知"}

_PHASE_CN = {
    "day": "白天",
    "dusk": "黄昏",
    "imminent_night": "临夜",
    "night": "黑夜",
    "home": "家园",
}
_PHASE_TONE = {
    "day": "day",
    "dusk": "dusk",
    "imminent_night": "imminent",
    "night": "night",
    "home": "home",
}

# 与 ts/waterline.py 的默认三档一致：草/枝低于 10、燧石低于 3 才专程补。
_WATERLINES = (
    ("cutgrass", "草", 10, 40),
    ("twigs", "枝", 10, 40),
    ("flint", "燧", 3, 40),
)
_WATERLINE_MARK = {"LOW": "缺!", "SWEEP": "顺", "FULL": "满"}
_PLAN_STATUS = ("done", "active", "pending", "failed")
_EVENT_TONES = ("ok", "warn", "reflex", "done", "err")

_SECRET_RE = re.compile(r"(?:oc_sk_[A-Za-z0-9_\-]*|ghp_[A-Za-z0-9_\-]*)")


def sanitize_text(text):
    """把意外混进来的密钥形态替换成 [REDACTED]。None 变空串。"""
    if text is None:
        return ""
    if not isinstance(text, str):
        try:
            text = str(text)
        except Exception:
            return ""
    try:
        return _SECRET_RE.sub("[REDACTED]", text)
    except Exception:
        return text


def _sanitize_obj(value):
    """递归脱敏。只用于刚 json.loads 出来的新对象，不改调用方数据。"""
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            clean_key = sanitize_text(key) if isinstance(key, str) else key
            out[clean_key] = _sanitize_obj(item)
        return out
    if isinstance(value, list):
        return [_sanitize_obj(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_obj(item) for item in value)
    return value


def load_hud_state(path):
    """读 hud_state.json。文件不存在/空/半行损坏都返回 {}，绝不抛异常。"""
    if not path:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeError):
        return {}
    except Exception:
        return {}
    if not text or not text.strip():
        return {}
    try:
        got = json.loads(text)
    except (ValueError, TypeError):
        return {}
    except Exception:
        return {}
    if not isinstance(got, dict):
        return {}
    try:
        return _sanitize_obj(got)
    except Exception:
        return {}


def _iter_lines_backward(path, block=64 * 1024):
    """从文件尾部按块倒读，逐行产出（最新在前）。不整份读进内存。"""
    try:
        handle = open(path, "rb")
    except OSError:
        return
    with handle:
        try:
            handle.seek(0, os.SEEK_END)
            pos = handle.tell()
        except OSError:
            return
        buffer = b""
        while pos > 0:
            step = min(block, pos)
            pos -= step
            try:
                handle.seek(pos)
                chunk = handle.read(step)
            except OSError:
                return
            buffer = chunk + buffer
            pieces = buffer.split(b"\n")
            if pos > 0:
                # 首块可能是从半行开始，留到下一轮和更早的字节拼完整。
                buffer = pieces[0]
                complete = pieces[1:]
            else:
                buffer = b""
                complete = pieces
            for raw in reversed(complete):
                text = raw.strip()
                if text:
                    yield text.decode("utf-8", errors="replace")
        leftover = buffer.strip()
        if leftover:
            yield leftover.decode("utf-8", errors="replace")


def tail_hud_events(path, limit=12):
    """读 JSONL 末尾最多 limit 条有效 dict，按最新在前返回。"""
    if not path:
        return []
    try:
        want = int(limit)
    except (TypeError, ValueError):
        want = 12
    want = max(0, want)
    if want <= 0:
        return []
    events = []
    for line in _iter_lines_backward(path):
        if not line:
            continue
        try:
            row = json.loads(line)
        except (ValueError, TypeError):
            continue
        except Exception:
            continue
        if not isinstance(row, dict):
            continue
        try:
            events.append(_sanitize_obj(row))
        except Exception:
            continue
        if len(events) >= want:
            break
    return events


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _int(value, default=0):
    if isinstance(value, bool) or value is None:
        return int(default)
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return int(default)


def _int_or_none(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _short(text, limit):
    text = sanitize_text(text)
    if len(text) <= limit:
        return text
    return text[:max(1, limit - 1)] + "…"


def _tool_label(tool):
    tool = str(tool or "")
    return _TOOL_CN.get(tool) or tool or "步骤"


def _build_goal(state):
    raw = state.get("goal") if isinstance(state.get("goal"), dict) else {}
    name = str(raw.get("name") or "")
    target = max(0, _int(raw.get("target_logs"), 0))
    deposited = max(0, _int(raw.get("deposited_logs"), 0))
    bag = state.get("bag") if isinstance(state.get("bag"), dict) else {}
    bag_logs = max(0, _int(bag.get("log"), 0))
    warehouse = state.get("warehouse_log")
    warehouse_log = None if warehouse is None else max(0, _int(warehouse, 0))
    # wood_10k 只认纯原木：仓库存量与本轮入库取大。木板×4 是折算数，
    # 绝不拿来报进度（60 格仓装不下 1 万根，靠的是仓库扩容，不是压板刷数）。
    progress = deposited
    if name == "wood_10k":
        progress = max(deposited, warehouse_log or 0)
    pct = 0.0
    if target > 0:
        try:
            pct = round(max(0.0, min(100.0, progress * 100.0 / target)), 2)
        except (OverflowError, ValueError):
            pct = 100.0 if progress > 0 else 0.0
    return {
        "name": name,
        "title_cn": _GOAL_TITLES.get(name) or (name or "待命"),
        "deposited": deposited,
        "target": target,
        "progress_logs": progress,
        "bag_logs": bag_logs,
        "warehouse_log": warehouse_log,
        "pct": pct,
        "done": bool(raw.get("done")),
    }


def _build_scene(state):
    raw = str(state.get("scene") or state.get("scene_kind") or "").strip().lower()
    if "sandbox" in raw:
        kind = "sandbox"
    elif "home" in raw:
        kind = "home"
    else:
        kind = "unknown"
    clock = state.get("clock") if isinstance(state.get("clock"), dict) else {}
    phase = str(state.get("phase") or clock.get("phase") or "").strip().lower()
    deg = _num(clock.get("deg_to_night"))
    est = _num(clock.get("est_secs_to_night"))
    if kind == "home":
        # 家园没有轮盘，不许用亮度猜夜。
        phase, deg, est = "home", None, None
    elif phase not in _PHASE_CN:
        phase = phase or "unknown"
    position = None
    raw_pos = state.get("position")
    if isinstance(raw_pos, (list, tuple)) and len(raw_pos) >= 2:
        if len(raw_pos) >= 3:
            x, z = raw_pos[0], raw_pos[2]
        else:
            x, z = raw_pos[0], raw_pos[1]
        xn, zn = _num(x), _num(z)
        if xn is not None and zn is not None:
            position = [round(xn, 1), round(zn, 1)]
    return {
        "kind": kind,
        "label": _SCENE_LABEL[kind],
        "phase": phase or None,
        "phase_cn": _PHASE_CN.get(phase, "未知"),
        "phase_tone": _PHASE_TONE.get(phase, "day"),
        "deg_to_night": None if deg is None else round(deg, 1),
        "est_secs_to_night": None if est is None else round(est, 1),
        "position": position,
    }


def _build_waterlines(state):
    raw = state.get("waterlines") if isinstance(state.get("waterlines"), dict) else {}
    rows = []
    for key, cn, default_low, default_safe in _WATERLINES:
        item = raw.get(key) if isinstance(raw.get(key), dict) else {}
        have = max(0, _int(item.get("have"), 0))
        low = max(0, _int(item.get("low"), default_low))
        safe = max(0, _int(item.get("safe"), default_safe))
        status = str(item.get("status") or "").upper()
        if status not in _WATERLINE_MARK:
            if have < low:
                status = "LOW"
            elif have < safe:
                status = "SWEEP"
            else:
                status = "FULL"
        rows.append({
            "key": key,
            "cn": cn,
            "have": have,
            "low": low,
            "safe": safe,
            "status": status,
            "mark": _WATERLINE_MARK[status],
        })
    return rows


def _build_brain(state, kind):
    source = str(state.get("source") or "").strip()
    if kind == "reflex":
        # 反射抢到的那一轮不算皮层，哪怕上一轮 source 还留着 opencode_go。
        source_cn = "脊髓反射"
    elif source == "opencode_go":
        source_cn = "大脑 OpenCode Go"
    elif source == "fallback":
        source_cn = "本地兜底"
    elif source in ("reflex", "spinal", "shield"):
        source_cn = "脊髓反射"
    elif not source and kind in ("reflex", "live"):
        source_cn = "脊髓反射"
    else:
        source_cn = "本地兜底"
    stage = str(state.get("stage") or "")
    reflex = None
    raw_reflex = state.get("reflex")
    if isinstance(raw_reflex, dict):
        rule = raw_reflex.get("rule_id")
        action = raw_reflex.get("action")
        reason = raw_reflex.get("reason")
        if rule or action or reason:
            reflex = {
                "rule_id": "" if rule is None else str(rule),
                "action": "" if action is None else str(action),
                "reason": _short(reason or "", 80),
            }
    return {
        "source": source or None,
        "source_cn": source_cn,
        "thought": _short(state.get("thought") or "", 160),
        "stage": stage or None,
        "stage_cn": _TOOL_CN.get(stage) or (stage or "待命"),
        "reflex": reflex,
    }


def _build_plan(state):
    rows = []
    raw_plan = state.get("plan")
    if isinstance(raw_plan, list):
        for row in raw_plan:
            if not isinstance(row, dict):
                continue
            tool = str(row.get("tool") or "")
            status = str(row.get("status") or "pending").strip().lower()
            if status not in _PLAN_STATUS:
                status = "pending"
            rows.append({"tool": tool, "label": _tool_label(tool), "status": status})
    if not rows:
        macro = state.get("macro") if isinstance(state.get("macro"), dict) else None
        tool = str((macro or {}).get("tool") or "")
        if tool:
            ok = macro.get("ok") is True and str(macro.get("stop_reason") or "") == "DONE"
            rows.append({
                "tool": tool,
                "label": _tool_label(tool),
                "status": "done" if ok else "active",
            })
    return rows


def _build_stats(state):
    raw = state.get("stats") if isinstance(state.get("stats"), dict) else {}
    return {
        "trees_chopped": max(0, _int(raw.get("trees_chopped"), 0)),
        "stumps_dug": max(0, _int(raw.get("stumps_dug"), 0)),
        "escapes": max(0, _int(raw.get("escapes"), 0)),
        "cortex_calls": max(0, _int(raw.get("cortex_calls"), 0)),
        "reflex_interrupts": max(0, _int(raw.get("reflex_interrupts"), 0)),
        "cycle": max(0, _int(state.get("cycle"), 0)),
    }


def _event_time(ts):
    stamp = _num(ts)
    if stamp is None:
        return "--:--:--"
    try:
        return time.strftime("%H:%M:%S", time.localtime(stamp))
    except (OSError, ValueError, OverflowError):
        return "--:--:--"


def _event_row(raw):
    kind = str(raw.get("kind") or "").strip().lower()
    tool = str(raw.get("tool") or "")
    stop = str(raw.get("stop_reason") or "")
    ok = raw.get("ok")
    tone = "ok"
    if kind == "done":
        badge, tone = "完成", "done"
    elif kind == "escalate":
        badge, tone = "止损", "err"
    elif kind == "reflex" or (kind == "macro" and stop == "REFLEX"):
        badge, tone = "反射", "reflex"
    elif kind == "macro":
        badge = _EVENT_BADGE.get(tool) or (tool[:6] if tool else "动作")
        if ok is True and stop in ("DONE", ""):
            tone = "ok"
        elif ok is False and stop in (
            "BLOCKED", "NO_TOOL", "NO_TARGET", "PLAYER_DEAD",
            "WRONG_SCENE", "WATERLINE_LOW", "",
        ):
            tone = "err"
        else:
            tone = "warn"
    elif kind == "live":
        badge, tone = "状态", "ok"
    else:
        badge = _EVENT_BADGE.get(tool) or (tool[:6] if tool else "事件")
    summary = raw.get("summary")
    thought = raw.get("thought")
    reflex = raw.get("reflex") if isinstance(raw.get("reflex"), dict) else {}
    text = summary or thought or reflex.get("reason") or tool or kind
    deposited = raw.get("deposited_logs")
    if deposited is None:
        deposited = raw.get("deposited")
    return {
        "time": _event_time(raw.get("ts")),
        "badge": _short(badge, 8),
        "tone": tone if tone in _EVENT_TONES else "ok",
        "text": _short(text, 72),
        "deposited": _int_or_none(deposited),
    }


def _event_stamp(raw):
    stamp = _num(raw.get("ts"))
    return -1e18 if stamp is None else stamp


def _build_events(events):
    rows = []
    valid = [raw for raw in events or [] if isinstance(raw, dict)]
    if len(valid) > 1:
        # 最新在前。调用方给正序也能纠正；没有 ts 的排到最后。
        valid = sorted(valid, key=_event_stamp, reverse=True)
    for raw in valid:
        rows.append(_event_row(raw))
        if len(rows) >= 8:
            break
    return rows


def build_view_model(state, events, now=None, stale_s=20.0):
    """把磁盘快照与事件流收成前端能直接渲染的统一结构。"""
    state = state if isinstance(state, dict) else {}
    events = events if isinstance(events, list) else []
    now_ts = _num(now)
    if now_ts is None:
        now_ts = time.time()
    try:
        stale_limit = float(stale_s)
    except (TypeError, ValueError):
        stale_limit = 20.0

    goal = _build_goal(state)
    kind = str(state.get("kind") or "").strip().lower()
    status = str(state.get("status") or "").strip().lower()
    goal_done = bool(goal.get("done")) or bool(state.get("done")) or kind == "done" or status == "done"
    goal["done"] = goal_done
    failed = kind == "escalate" or status == "escalate"

    stamps = []
    for key in ("live_ts", "ts"):
        stamp = _num(state.get(key))
        if stamp is not None:
            stamps.append(stamp)
    latest = max(stamps) if stamps else None
    age_s = None if latest is None else round(max(0.0, now_ts - latest), 1)
    stale = age_s is not None and age_s > stale_limit

    if goal_done:
        status_label = "已完成"
    elif failed:
        status_label = "已停机(异常)"
    elif not state or age_s is None or stale:
        status_label = "引擎待命中"
    else:
        status_label = "运行中"
    active = bool(state) and not goal_done and not failed and not stale

    hp = _num(state.get("hp"))
    if hp is None:
        hp = _num(state.get("health"))
    hunger = _num(state.get("hunger"))
    sanity = _num(state.get("sanity"))
    speed_ups = _num(state.get("speed_ups"))
    if speed_ups is not None:
        speed_ups = round(speed_ups, 2)
    free_slots = _int_or_none(state.get("free_slots"))
    vitals = {
        "hp": None if hp is None else round(hp, 1),
        "hp_warn": hp is not None and hp <= 60,
        "hunger": None if hunger is None else round(hunger, 1),
        "hunger_warn": hunger is not None and hunger <= 25,
        "sanity": None if sanity is None else round(sanity, 1),
        "sanity_warn": sanity is not None and sanity <= 45,
        "speed_ups": speed_ups,
        "free_slots": free_slots,
    }

    return {
        "active": active,
        "status_label": status_label,
        "age_s": age_s,
        "goal": goal,
        "scene": _build_scene(state),
        "vitals": vitals,
        "waterlines": _build_waterlines(state),
        "brain": _build_brain(state, kind),
        "plan": _build_plan(state),
        "stats": _build_stats(state),
        "events": _build_events(events),
    }
