#!/usr/bin/env python3
"""自动化中文生存与工程日报。给项目负责人看，也方便把当天高光拿去宣传插件。

输入全部可选。文件缺失、JSON 坏了、仓库不是 git，都降级成「暂无」，不抛给调用方。
缺日志不等于打了 0 场，不会把「没读到」写成「击杀 0」。
"""
import argparse
import json
import os
import subprocess
from datetime import datetime, timedelta


SECTION_TITLES = (
    "今日总览指标卡",
    "家园与仓库升级进度",
    "物资与农田产出",
    "战斗走A战报",
    "高光宣传视频清单",
    "代码与自动化演进",
    "明日优先级计划",
)

PATTERN_ORDER = ("打1躲1", "打5走1")
PATTERN_ALIASES = {
    "打1躲1": "打1躲1",
    "打一躲一": "打1躲1",
    "k1d1": "打1躲1",
    "hit1dodge1": "打1躲1",
    "1dodge1": "打1躲1",
    "打5走1": "打5走1",
    "打五走一": "打5走1",
    "k5w1": "打5走1",
    "hit5walk1": "打5走1",
    "5walk1": "打5走1",
}
CATEGORY_LABELS = {
    "combat": "战斗",
    "cooking": "烹饪",
    "farming": "种田",
    "transplant": "移植",
    "upgrade": "升级",
}
ITEM_NAMES = (
    ("log", "原木"),
    ("boards", "木板"),
    ("cutgrass", "干草"),
    ("twigs", "树枝"),
    ("flint", "燧石"),
    ("rocks", "石头"),
    ("goldnugget", "金块"),
    ("rope", "绳子"),
    ("cutreeds", "芦苇"),
    ("charcoal", "木炭"),
    ("nitre", "硝石"),
    ("dragonfruit", "火龙果"),
    ("tomato", "番茄"),
    ("carrot", "胡萝卜"),
    ("corn", "玉米"),
    ("pumpkin", "南瓜"),
    ("berries", "浆果"),
    ("berries_juicy", "多汁浆果"),
    ("seeds", "种子"),
    ("dragonpie", "火龙果派"),
    ("meatballs", "肉丸"),
    ("monstermeat", "怪物肉"),
    ("meat", "大肉"),
    ("smallmeat", "小肉"),
    ("manure", "便便"),
    ("poop", "便便"),
    ("guano", "鸟粪"),
    ("compost", "堆肥"),
    ("fertilizer", "催长剂"),
    ("ice", "冰"),
    ("honey", "蜂蜜"),
    ("butterflywings", "蝴蝶翅膀"),
)
ITEM_LABELS = dict(ITEM_NAMES)
KILL_FIELDS = ("kills", "kill_count", "kill")
DEATH_FIELDS = ("deaths", "death_count", "death")
DODGE_FIELDS = ("dodges", "dodge", "dodge_count", "evades", "evade", "evade_count")
DAMAGE_FIELDS = ("damage_taken", "dmg_taken", "taken", "damage", "dmg", "hurt")
KILL_TYPES = ("kill", "killed", "slay", "slain")
DEATH_TYPES = ("death", "died", "down", "dead")
DODGE_TYPES = ("dodge", "evade", "dodged")


def coerce_date(value, now=None):
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    text = str(value or "").strip()
    if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
        day = text[:10]
        try:
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            pass
        else:
            return day
    clock = now or datetime.now()
    if not isinstance(clock, datetime):
        clock = datetime.now()
    return clock.strftime("%Y-%m-%d")


def next_day(day):
    return (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")


def default_out_path(day, folder="reports"):
    return os.path.join(folder, "daily_%s.md" % day)


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def fmt_int(value):
    number = _num(value)
    if number is None:
        return "0"
    if float(number).is_integer():
        return str(int(number))
    return ("%.1f" % number).rstrip("0").rstrip(".")


def _cell(value):
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _pick(state, *keys):
    if not isinstance(state, dict):
        return None
    for key in keys:
        if key in state and state[key] is not None:
            return state[key]
    for nest in ("home", "player", "stats", "snapshot", "state", "character"):
        nested = state.get(nest)
        if not isinstance(nested, dict):
            continue
        for key in keys:
            if key in nested and nested[key] is not None:
                return nested[key]
    return None


def _as_count(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(round(float(value)))
    if isinstance(value, (list, tuple)):
        return len(value)
    if isinstance(value, dict):
        for key in ("count", "n", "qty", "amount", "value"):
            if key in value:
                return _as_count(value[key])
    return None


def normalize_counts(value):
    """物资/移植。None 表示没给，空 dict 表示给了但是空的。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return {"_total": int(round(float(value)))}
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            count = _as_count(item)
            if count is None:
                continue
            out[str(key)] = count
        return out
    if isinstance(value, (list, tuple)):
        out = {}
        for item in value:
            if isinstance(item, str):
                out[item] = out.get(item, 0) + 1
                continue
            if not isinstance(item, dict):
                continue
            name = item.get("prefab") or item.get("name") or item.get("item") or "未知"
            count = _as_count(item.get("count", item.get("n", 1)))
            out[str(name)] = out.get(str(name), 0) + (1 if count is None else count)
        return out
    number = _num(value)
    if number is None:
        return None
    return {"_total": int(round(number))}


def parse_prosperity(value):
    if value is None:
        return None, None
    if isinstance(value, dict):
        current = _num(value.get("current", value.get("value", value.get("have"))))
        target = _num(value.get("target", value.get("need", value.get("max"))))
        return current, target
    if isinstance(value, str) and "/" in value:
        left, right = value.split("/", 1)
        return _num(left), _num(right)
    return _num(value), None


def item_label(key):
    if key == "_total":
        return "合计"
    return ITEM_LABELS.get(key, key)


def sorted_items(counts):
    order = {key: index for index, (key, _label) in enumerate(ITEM_NAMES)}

    def sort_key(item):
        key, count = item
        return (order.get(key, 1000), -int(count or 0), key)

    return sorted(counts.items(), key=sort_key)


def load_json(path):
    if not path:
        return None, "absent"
    if not os.path.isfile(path):
        return None, "missing"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh), "ok"
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "unreadable"


def load_jsonl(path):
    if not path:
        return [], "absent"
    if not os.path.isfile(path):
        return [], "missing"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeError):
        return [], "unreadable"
    stripped = text.strip()
    if not stripped:
        return [], "empty"
    rows = _jsonl_rows(stripped, text)
    if rows is None:
        return [], "unreadable"
    if not rows:
        return [], "empty"
    return rows, "ok"


def _jsonl_rows(stripped, text):
    if stripped[0] in "[{":
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        else:
            if isinstance(data, list):
                return [row for row in data if isinstance(row, dict)]
            if isinstance(data, dict):
                for key in ("events", "fights", "rows", "log"):
                    nested = data.get(key)
                    if isinstance(nested, list):
                        return [row for row in nested if isinstance(row, dict)]
                return [data]
    rows = []
    bad = 0
    kept = 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        kept += 1
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            bad += 1
            continue
        if isinstance(item, dict):
            rows.append(item)
    if kept and bad == kept:
        return None
    return rows


def load_highlights(path):
    data, status = load_json(path)
    if status != "ok":
        return [], status
    rows = _highlight_rows(data)
    if not rows:
        return [], "empty"
    return rows, "ok"


def _highlight_rows(data):
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        for key in ("videos", "clips", "highlights"):
            nested = data.get(key)
            if isinstance(nested, list):
                return [row for row in nested if isinstance(row, dict)]
    return []


def _looks_like_path(text):
    if os.path.isabs(text) or os.sep in text:
        return True
    if os.altsep and os.altsep in text:
        return True
    lower = text.lower()
    return lower.endswith((".txt", ".md", ".json"))


def coerce_notes(notes):
    if notes is None:
        return [], "absent"
    items = _note_items(notes)
    if items is None:
        return [], "missing"
    if not items:
        return [], "empty"
    return items, "ok"


def _note_items(notes):
    if isinstance(notes, str):
        return _notes_from_string(notes)
    if isinstance(notes, (list, tuple)):
        out = []
        saw_missing_file = False
        saw_value = False
        for item in notes:
            if item is None:
                continue
            saw_value = True
            got = _note_items(item)
            if got is None:
                saw_missing_file = True
                continue
            out.extend(got)
        if not out and saw_missing_file and saw_value:
            return None
        return out
    text = str(notes).strip()
    return [text] if text else []


def _notes_from_string(text):
    text = text.strip()
    if not text:
        return []
    if os.path.isfile(text):
        return _notes_from_file(text)
    if _looks_like_path(text):
        return None
    return [text]


def _notes_from_file(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = fh.read()
    except (OSError, UnicodeError):
        return []
    stripped = raw.strip()
    if not stripped:
        return []
    if stripped[0] in "[{":
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        else:
            if isinstance(data, list):
                return [str(item).strip() for item in data if str(item).strip()]
            if isinstance(data, dict):
                nested = data.get("notes") or data.get("items") or []
                if isinstance(nested, list):
                    return [str(item).strip() for item in nested if str(item).strip()]
                if isinstance(nested, str) and nested.strip():
                    return [nested.strip()]
    return [
        line.strip() for line in raw.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def _decode(value):
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def _git_output(got):
    if got is None:
        return "", 1
    if isinstance(got, tuple):
        code = got[0] if got else 1
        text = got[1] if len(got) > 1 else ""
        return _decode(text), int(code)
    code = getattr(got, "returncode", 0)
    text = getattr(got, "stdout", "") or ""
    return _decode(text), 0 if code is None else int(code)


def parse_oneline(text):
    rows = []
    for line in _decode(text).splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(" ", 1)
        rows.append({
            "hash": parts[0],
            "subject": parts[1].strip() if len(parts) > 1 else "",
            "raw": line,
        })
    return rows


def git_log_since(repo_dir, day, runner=None):
    if not repo_dir:
        return [], "absent"
    if not os.path.isdir(repo_dir):
        return [], "missing"
    argv = [
        "git", "-C", repo_dir, "log",
        "--since", day + " 00:00:00",
        "--until", next_day(day) + " 00:00:00",
        "--oneline",
    ]
    run = runner or _default_git
    try:
        try:
            got = run(argv, capture_output=True, timeout=20)
        except TypeError:
            got = run(argv)
    except Exception:
        return [], "failed"
    text, code = _git_output(got)
    if code != 0:
        return [], "failed"
    return parse_oneline(text), "ok"


def _default_git(argv, timeout=20, capture_output=True):
    return subprocess.run(list(argv), capture_output=capture_output, timeout=timeout)


def normalize_pattern(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text in PATTERN_ALIASES:
        return PATTERN_ALIASES[text]
    compact = text.replace(" ", "").replace("_", "").replace("-", "").lower()
    if compact in PATTERN_ALIASES:
        return PATTERN_ALIASES[compact]
    return text


def event_date(ev):
    if not isinstance(ev, dict):
        return None
    for key in ("date", "day"):
        value = ev.get(key)
        if isinstance(value, str) and len(value) >= 10 and value[4:5] == "-":
            return value[:10]
    for key in ("ts", "time", "timestamp", "at", "started_at"):
        value = ev.get(key)
        if isinstance(value, str) and len(value) >= 10 and value[4:5] == "-":
            return value[:10]
        number = _num(value)
        if number is not None and number > 10 ** 9:
            try:
                return datetime.fromtimestamp(number).strftime("%Y-%m-%d")
            except (OverflowError, OSError, ValueError):
                return None
    return None


def event_on_day(ev, day):
    found = event_date(ev)
    if found is None:
        return True
    return found == day


def _kind(ev):
    for key in ("type", "event", "kind", "action"):
        value = ev.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return ""


def _count_from(ev, fields, type_names):
    for key in fields:
        if key not in ev or ev[key] is None:
            continue
        number = _num(ev[key])
        if number is None:
            continue
        if number < 0:
            return 0
        return int(round(number))
    if _kind(ev) in type_names:
        return 1
    return 0


def _pattern_of(ev):
    for key in ("pattern", "mode", "kite", "walk_a", "style"):
        if key in ev and ev[key] not in (None, ""):
            return normalize_pattern(ev[key]) or "未标注"
    return "未标注"


def empty_combat():
    return {
        "present": False,
        "status": "absent",
        "totals": {"kills": 0, "dodges": 0, "damage_taken": 0, "deaths": 0},
        "by_pattern": [],
        "skipped_other_day": 0,
    }


def summarize_combat(events, day, status="ok"):
    groups = {}
    totals = {"kills": 0, "dodges": 0, "damage_taken": 0, "deaths": 0}
    skipped = 0
    used = 0
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        if not event_on_day(ev, day):
            skipped += 1
            continue
        used += 1
        pattern = _pattern_of(ev)
        bucket = groups.get(pattern)
        if bucket is None:
            bucket = {
                "pattern": pattern,
                "kills": 0,
                "dodges": 0,
                "damage_taken": 0,
                "deaths": 0,
            }
            groups[pattern] = bucket
        kills = _count_from(ev, KILL_FIELDS, KILL_TYPES)
        dodges = _count_from(ev, DODGE_FIELDS, DODGE_TYPES)
        damage = _count_from(ev, DAMAGE_FIELDS, ())
        deaths = _count_from(ev, DEATH_FIELDS, DEATH_TYPES)
        bucket["kills"] += kills
        bucket["dodges"] += dodges
        bucket["damage_taken"] += damage
        bucket["deaths"] += deaths
        totals["kills"] += kills
        totals["dodges"] += dodges
        totals["damage_taken"] += damage
        totals["deaths"] += deaths
    present = status in ("ok", "empty")
    if status == "ok" and used == 0 and not events:
        present = False
    return {
        "present": present and status != "empty" and used > 0,
        "status": status if status != "ok" or used or events else "empty",
        "totals": totals,
        "by_pattern": _sort_patterns(groups),
        "skipped_other_day": skipped,
        "used": used,
    }


def _sort_patterns(groups):
    def sort_key(row):
        pattern = row["pattern"]
        if pattern in PATTERN_ORDER:
            return (0, PATTERN_ORDER.index(pattern), "")
        if pattern == "未标注":
            return (2, 0, pattern)
        return (1, -row["kills"], pattern)

    return sorted(groups.values(), key=sort_key)


def clip_date(clip):
    if not isinstance(clip, dict):
        return None
    for key in ("date", "day"):
        value = clip.get(key)
        if isinstance(value, str) and len(value) >= 10 and value[4:5] == "-":
            return value[:10]
    for key in ("started_at", "stopped_at", "created_at", "ts", "time"):
        value = clip.get(key)
        if isinstance(value, str) and len(value) >= 10 and value[4:5] == "-":
            return value[:10]
    return None


def split_highlights(clips, day):
    today = []
    other = 0
    undated = 0
    for clip in clips or []:
        if not isinstance(clip, dict):
            continue
        found = clip_date(clip)
        if found is None:
            undated += 1
            today.append(clip)
            continue
        if found == day:
            today.append(clip)
        else:
            other += 1
    return today, other, undated


def extract_state(raw):
    if not isinstance(raw, dict):
        return {"present": False}
    prosperity, prosperity_target = parse_prosperity(_pick(raw, "prosperity", "prosperity_value"))
    pots = _pick(raw, "pots_count", "pot_count", "pots")
    return {
        "present": True,
        "home_star": _num(_pick(raw, "home_star", "home_level", "star")),
        "warehouse_level": _num(_pick(raw, "warehouse_level", "warehouse_star", "warehouse_lv")),
        "prosperity": prosperity,
        "prosperity_target": prosperity_target,
        "hp": _num(_pick(raw, "hp", "health")),
        "hunger": _num(_pick(raw, "hunger")),
        "sanity": _num(_pick(raw, "sanity")),
        "warehouse": normalize_counts(_pick(raw, "warehouse", "storage")),
        "transplants": normalize_counts(_pick(raw, "transplants", "transplant", "transplanted")),
        "pots_count": None if pots is None else _as_count(pots),
    }


def merge_state(file_state, explicit):
    if not isinstance(file_state, dict) and not isinstance(explicit, dict):
        return None
    merged = {}
    if isinstance(file_state, dict):
        merged.update(file_state)
    if isinstance(explicit, dict):
        merged.update(explicit)
    return merged


def _metric(value, suffix=""):
    if value is None:
        return "暂无"
    return "%s%s" % (fmt_int(value), suffix)


def _prosperity_text(state):
    if not state.get("present"):
        return "暂无"
    current = state.get("prosperity")
    target = state.get("prosperity_target")
    if current is None and target is None:
        return "暂无"
    if target is None:
        return fmt_int(current)
    if current is None:
        return "目标 %s" % fmt_int(target)
    return "%s / %s" % (fmt_int(current), fmt_int(target))


def _vitals_text(state):
    if not state.get("present"):
        return "暂无"
    parts = (
        ("血", state.get("hp")),
        ("饥饿", state.get("hunger")),
        ("理智", state.get("sanity")),
    )
    if all(value is None for _label, value in parts):
        return "暂无"
    return " / ".join(
        "%s %s" % (label, fmt_int(value) if value is not None else "暂无")
        for label, value in parts
    )


def build_tomorrow(state, combat, highlights_today, commits, sources):
    items = []
    if combat.get("present") and combat["totals"]["deaths"] > 0:
        items.append(
            "先复盘今天的死亡，走A先用打1躲1。血量不到 85 不反杀，树精、蜘蛛、角蛙只躲不打。"
        )
    home_star = state.get("home_star") if state.get("present") else None
    warehouse_level = state.get("warehouse_level") if state.get("present") else None
    if home_star is not None and warehouse_level is not None and warehouse_level < home_star:
        items.append(
            "仓库 %s 级，落后家园 %s 星。先升仓库，容量没涨就不要记成升级成功。"
            % (fmt_int(warehouse_level), fmt_int(home_star))
        )
    elif home_star is not None and home_star < 6:
        items.append("家园 %s 星，继续攒升星材料。升过 5 星后不能再靠站着回三维。" % fmt_int(home_star))
    if state.get("present") and state.get("prosperity") is not None and state.get("prosperity_target") is not None:
        if state["prosperity"] < state["prosperity_target"]:
            items.append(
                "繁荣度 %s / %s。修破损建筑来补，种树不算繁荣度。"
                % (fmt_int(state["prosperity"]), fmt_int(state["prosperity_target"]))
            )
    pots = state.get("pots_count") if state.get("present") else None
    if pots is not None and pots < 6:
        items.append("烹饪锅 %s 口，补到六锅再开火龙果派（火龙果 + 树枝）。" % fmt_int(pots))
    elif pots == 6:
        items.append("六锅已齐。明天可以再跑一轮火龙果派，并留一段烹饪高光。")
    hp = state.get("hp") if state.get("present") else None
    hunger = state.get("hunger") if state.get("present") else None
    sanity = state.get("sanity") if state.get("present") else None
    if hp is not None and hp < 85:
        items.append("血量 %s，低于自卫线。先回血再出沙盒，≤5 级家园可以站着回。" % fmt_int(hp))
    elif hunger is not None and hunger < 50:
        items.append("饥饿 %s，偏低。先补口粮或回 ≤5 级家园，再砍树、下田。" % fmt_int(hunger))
    elif sanity is not None and sanity < 50:
        items.append("理智 %s，偏低。先回家园或吃回复食物，再出远门。" % fmt_int(sanity))
    highlight_status = sources.get("highlights")
    if highlight_status in ("ok", "empty") and not highlights_today:
        items.append("今天没有能直接发出去的高光。战斗、六锅、种田、升星各留一段，方便插件宣传。")
    elif highlight_status in ("absent", "missing", "unreadable"):
        items.append("今天的宣传片还没接进日报。录完战斗、六锅或升星，下一次会自动列出来。")
    if sources.get("repo") == "ok" and not commits:
        items.append("今天仓库没有新提交。自动化改动记得落下来，日报才能带上代码演进。")
    if len(items) < 2:
        items.append("续砍纯原木入库，农田和六锅照常转，再留一条能直接拿去宣传的高光。")
    # 负责人看的是优先级，不是愿望清单。
    return items[:5]


def build_daily_report(
    date=None,
    state=None,
    state_json=None,
    combat_events=None,
    combat_log=None,
    highlights=None,
    highlights_manifest=None,
    commits=None,
    repo_dir=None,
    notes=None,
    git_runner=None,
    now=None,
):
    clock = now if isinstance(now, datetime) else None
    day = coerce_date(date, now=clock)
    file_state, state_status = load_json(state_json) if state_json else (None, "absent")
    if state_json and state_status == "ok" and not isinstance(file_state, dict):
        state_status = "unreadable"
        file_state = None
    merged = merge_state(file_state if state_status == "ok" else None, state)
    if isinstance(state, dict):
        state_status = "ok"
    extracted = extract_state(merged)

    log_events, log_status = load_jsonl(combat_log) if combat_log else ([], "absent")
    events = []
    if combat_events is not None:
        events.extend(row for row in combat_events if isinstance(row, dict))
        combat_status = "ok"
    else:
        combat_status = log_status
    if log_status == "ok":
        events.extend(log_events)
        combat_status = "ok"
    elif combat_events is not None and log_status in ("missing", "unreadable", "empty", "absent"):
        combat_status = "ok" if events else "empty"
    if combat_status == "absent" and combat_events is None and not combat_log:
        combat = empty_combat()
    else:
        combat = summarize_combat(events, day, status=combat_status if combat_status != "absent" else "ok")
        if combat_status in ("missing", "unreadable"):
            combat["present"] = False
            combat["status"] = combat_status
        elif combat_status == "empty" or (combat_status == "ok" and not combat.get("used")):
            combat["present"] = False
            combat["status"] = "empty" if combat_status in ("ok", "empty") else combat_status

    file_clips, highlight_status = (
        load_highlights(highlights_manifest) if highlights_manifest else ([], "absent")
    )
    clip_rows = []
    if highlights is not None:
        clip_rows.extend(row for row in highlights if isinstance(row, dict))
        if highlight_status == "absent":
            highlight_status = "ok" if clip_rows else "empty"
    if highlight_status == "ok":
        clip_rows.extend(file_clips)
    elif highlights is not None and highlight_status in ("missing", "unreadable"):
        highlight_status = "ok" if clip_rows else highlight_status
    today_clips, other_clips, undated_clips = split_highlights(clip_rows, day)
    if highlights is None and highlights_manifest and highlight_status == "ok" and not clip_rows:
        highlight_status = "empty"

    note_rows, note_status = coerce_notes(notes)
    commit_rows = [row for row in (commits or []) if isinstance(row, dict)]
    git_rows, repo_status = git_log_since(repo_dir, day, runner=git_runner)
    if commit_rows and repo_status == "absent":
        repo_status = "ok"
    if repo_status == "ok":
        commit_rows.extend(git_rows)

    sources = {
        "state": "ok" if extracted.get("present") else state_status,
        "combat": combat.get("status") or combat_status,
        "highlights": highlight_status if highlight_status != "ok" or today_clips or clip_rows else "empty",
        "repo": repo_status,
        "notes": note_status,
    }
    if sources["highlights"] == "ok" and not today_clips and other_clips:
        sources["highlights"] = "ok"
    tomorrow = build_tomorrow(extracted, combat, today_clips, commit_rows, sources)
    report = {
        "date": day,
        "title": "饥荒新家园 · 生存与工程日报 %s" % day,
        "state": extracted,
        "combat": combat,
        "highlights": {
            "today": today_clips,
            "other_days": other_clips,
            "undated": undated_clips,
        },
        "commits": commit_rows,
        "notes": note_rows,
        "sources": sources,
        "tomorrow": tomorrow,
        "overview": _overview_rows(extracted, combat, today_clips, commit_rows),
    }
    report["markdown"] = render_markdown(report)
    return report


def _overview_rows(state, combat, clips, commits):
    combat_ready = bool(combat.get("present"))
    totals = combat.get("totals") or {}
    return [
        ("家园星级", _metric(state.get("home_star") if state.get("present") else None, " 星")),
        ("仓库等级", _metric(state.get("warehouse_level") if state.get("present") else None, " 级")),
        ("繁荣度", _prosperity_text(state)),
        ("血 / 饥饿 / 理智", _vitals_text(state)),
        ("今日击杀", fmt_int(totals.get("kills")) if combat_ready else "暂无"),
        ("闪避", fmt_int(totals.get("dodges")) if combat_ready else "暂无"),
        ("承伤", fmt_int(totals.get("damage_taken")) if combat_ready else "暂无"),
        ("死亡", fmt_int(totals.get("deaths")) if combat_ready else "暂无"),
        ("高光成片", str(len(clips)) if clips else ("0" if clips is not None else "暂无")),
        ("代码提交", str(len(commits)) if commits else "暂无"),
    ]


def render_markdown(report):
    lines = [
        "# %s" % report.get("title") or "饥荒新家园 · 生存与工程日报",
        "",
        "给项目负责人。缺的数写成「暂无」，不拿空日志冒充击杀 0。高光路径可以直接拿去发插件宣传。",
        "",
    ]
    lines.extend(_section_overview(report))
    lines.extend(_section_home(report))
    lines.extend(_section_materials(report))
    lines.extend(_section_combat(report))
    lines.extend(_section_highlights(report))
    lines.extend(_section_code(report))
    lines.extend(_section_tomorrow(report))
    text = "\n".join(lines).rstrip() + "\n"
    return text


def _heading(title):
    return ["## %s" % title, ""]


def _section_overview(report):
    lines = _heading(SECTION_TITLES[0])
    lines.append("| 指标 | 数值 |")
    lines.append("| --- | --- |")
    rows = report.get("overview")
    if not rows:
        rows = _overview_rows(
            report.get("state") or {},
            report.get("combat") or empty_combat(),
            (report.get("highlights") or {}).get("today") or [],
            report.get("commits") or [],
        )
    for label, value in rows:
        # 高光 0 条是读过清单后的结果；没读到清单时概览写暂无。
        if label == "高光成片" and not (report.get("highlights") or {}).get("today"):
            status = (report.get("sources") or {}).get("highlights")
            if status not in ("ok", "empty"):
                value = "暂无"
            elif status == "empty":
                value = "0"
        if label == "代码提交" and not report.get("commits"):
            status = (report.get("sources") or {}).get("repo")
            value = "0" if status == "ok" else "暂无"
        lines.append("| %s | %s |" % (_cell(label), _cell(value)))
    lines.append("")
    return lines


def _section_home(report):
    lines = _heading(SECTION_TITLES[1])
    state = report.get("state") or {}
    status = (report.get("sources") or {}).get("state")
    if not state.get("present"):
        if status == "unreadable":
            lines.append("状态快照读不了，家园和仓库进度先空着。")
        else:
            lines.append("暂无家园 / 仓库快照。补上当日状态后，这里会写星级、仓库和繁荣度。")
        lines.append("")
        return lines
    home_star = state.get("home_star")
    warehouse_level = state.get("warehouse_level")
    if home_star is None:
        lines.append("- 家园星级：暂无。")
    else:
        note = "5 级及以下可以在家园站着回血、饥饿和理智。"
        if home_star > 5:
            note = "已经超过 5 级，不能再把家园当免费回三维的地方。"
        lines.append("- 家园 %s 星。%s" % (fmt_int(home_star), note))
    if warehouse_level is None:
        lines.append("- 仓库等级：暂无。")
    elif home_star is not None and warehouse_level < home_star:
        lines.append(
            "- 仓库 %s 级，落后家园星级。升级要看到容量上涨才算数。"
            % fmt_int(warehouse_level)
        )
    else:
        lines.append("- 仓库 %s 级。升级以容量上涨为准，点过按钮不算完成。" % fmt_int(warehouse_level))
    prosperity = _prosperity_text(state)
    if prosperity == "暂无":
        lines.append("- 繁荣度：暂无。")
    else:
        lines.append("- 繁荣度 %s。修破损建筑才涨，种树不计。" % prosperity)
    lines.append("")
    return lines


def _section_materials(report):
    lines = _heading(SECTION_TITLES[2])
    state = report.get("state") or {}
    if not state.get("present"):
        lines.append("暂无仓库和农田快照。")
        lines.append("")
        return lines
    warehouse = state.get("warehouse")
    if warehouse is None:
        lines.append("仓库物资：暂无。")
    elif not warehouse:
        lines.append("仓库物资：快照是空的。")
    elif set(warehouse) == {"_total"}:
        lines.append("仓库物资合计 %s。" % fmt_int(warehouse["_total"]))
    else:
        lines.append("| 物资 | 数量 |")
        lines.append("| --- | ---: |")
        for key, count in sorted_items(warehouse):
            lines.append("| %s | %s |" % (_cell(item_label(key)), _cell(fmt_int(count))))
    lines.append("")
    transplants = state.get("transplants")
    if transplants is None:
        lines.append("移植：暂无。")
    elif not transplants:
        lines.append("移植：还没有记录。")
    elif set(transplants) == {"_total"}:
        lines.append("移植：共 %s 株。" % fmt_int(transplants["_total"]))
    else:
        parts = [
            "%s %s" % (item_label(key), fmt_int(count))
            for key, count in sorted_items(transplants)
        ]
        lines.append("移植：%s。" % "、".join(parts))
    pots = state.get("pots_count")
    if pots is None:
        lines.append("烹饪锅：暂无。")
    elif pots >= 6:
        lines.append("烹饪锅：%s 口，六锅已齐。" % fmt_int(pots))
    else:
        lines.append("烹饪锅：%s 口，距六锅还差 %s。" % (fmt_int(pots), fmt_int(6 - pots)))
    lines.append("")
    return lines


def _section_combat(report):
    lines = _heading(SECTION_TITLES[3])
    combat = report.get("combat") or empty_combat()
    status = combat.get("status") or (report.get("sources") or {}).get("combat")
    if not combat.get("present"):
        if status == "unreadable":
            lines.append("战斗日志读不了，今天的走A战报先空着。")
        elif status == "empty":
            lines.append("战斗日志里没有今天的记录。")
        else:
            lines.append("暂无战斗遥测。有记录之后，会按打1躲1、打5走1 这类走A分开统计。")
        skipped = combat.get("skipped_other_day") or 0
        if skipped:
            lines.append("另有 %s 条不是今天的，没有算进今天。" % skipped)
        lines.append("")
        return lines
    lines.append("| 走A | 击杀 | 闪避 | 承伤 | 死亡 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for row in combat.get("by_pattern") or []:
        lines.append("| %s | %s | %s | %s | %s |" % (
            _cell(row.get("pattern")),
            fmt_int(row.get("kills")),
            fmt_int(row.get("dodges")),
            fmt_int(row.get("damage_taken")),
            fmt_int(row.get("deaths")),
        ))
    totals = combat.get("totals") or {}
    lines.append("| 合计 | %s | %s | %s | %s |" % (
        fmt_int(totals.get("kills")),
        fmt_int(totals.get("dodges")),
        fmt_int(totals.get("damage_taken")),
        fmt_int(totals.get("deaths")),
    ))
    lines.append("")
    lead = _lead_pattern(combat.get("by_pattern") or [])
    if lead:
        lines.append("今天打得最多的是%s。" % lead)
    if totals.get("deaths"):
        lines.append("死亡 %s。明天先复盘，再开下一场。" % fmt_int(totals.get("deaths")))
    else:
        lines.append("今天没有死亡记录。")
    lines.append("树精、蜘蛛、角蛙只躲不打，不写进反杀战报。")
    skipped = combat.get("skipped_other_day") or 0
    if skipped:
        lines.append("另有 %s 条不是今天的，没有算进来。" % skipped)
    lines.append("")
    return lines


def _lead_pattern(rows):
    best = None
    for row in rows:
        if row.get("pattern") in (None, "", "未标注"):
            continue
        if best is None or row.get("kills", 0) > best.get("kills", 0):
            best = row
    if best is None:
        return None
    return best.get("pattern")


def _section_highlights(report):
    lines = _heading(SECTION_TITLES[4])
    bundle = report.get("highlights") or {}
    clips = bundle.get("today") or []
    status = (report.get("sources") or {}).get("highlights")
    other = bundle.get("other_days") or 0
    if not clips:
        if status in ("missing", "unreadable"):
            lines.append("高光清单读不了。录屏清单补上之后，这里会列出今天的 MP4。")
        elif status in ("ok", "empty"):
            lines.append("今天还没有可宣传的高光 MP4。")
        else:
            lines.append("暂无高光清单。")
        if other:
            lines.append("清单里另有 %s 条不是今天的，没有放进宣传表。" % other)
        lines.append("")
        return lines
    lines.append("今天 %s 条，路径可以直接拿去发插件宣传。" % len(clips))
    lines.append("")
    lines.append("| 标题 | 分类 | 时长 | 路径 |")
    lines.append("| --- | --- | --- | --- |")
    for clip in clips:
        lines.append("| %s | %s | %s | %s |" % (
            _cell(clip.get("title") or "(无标题)"),
            _cell(_clip_category(clip)),
            _cell(_clip_duration(clip)),
            _cell(_clip_path(clip)),
        ))
    lines.append("")
    if other:
        lines.append("另有 %s 条不是今天的，没有放进上面的表。" % other)
        lines.append("")
    return lines


def _clip_category(clip):
    label = clip.get("category_label")
    if label:
        return label
    category = clip.get("category") or ""
    return CATEGORY_LABELS.get(category, category or "未分类")


def _clip_duration(clip):
    value = clip.get("duration_s", clip.get("duration"))
    if value is None:
        return "未知"
    return "%s 秒" % fmt_int(value)


def _clip_path(clip):
    path = clip.get("local_path") or clip.get("remote_path") or ""
    if not path:
        return "路径缺失"
    mark = ""
    if clip.get("ok") is False:
        mark = "（拉取失败）"
    return "`%s`%s" % (str(path).replace("`", "'"), mark)


def _section_code(report):
    lines = _heading(SECTION_TITLES[5])
    commits = report.get("commits") or []
    status = (report.get("sources") or {}).get("repo")
    if commits:
        for row in commits:
            subject = str(row.get("subject") or row.get("summary") or row.get("raw") or "").strip()
            digest = str(row.get("hash") or row.get("id") or "").strip()
            if digest and subject:
                lines.append("- `%s` %s" % (digest, subject))
            elif subject:
                lines.append("- %s" % subject)
            elif digest:
                lines.append("- `%s`" % digest)
    elif status == "ok":
        lines.append("今天没有新的代码提交。")
    elif status == "failed":
        lines.append("git 日志没读出来，代码演进先空着。")
    elif status == "missing":
        lines.append("给的仓库目录不存在，没有汇总提交。")
    else:
        lines.append("今天没有读仓库，代码提交先空着。")
    notes = report.get("notes") or []
    note_status = (report.get("sources") or {}).get("notes")
    if notes:
        lines.append("")
        lines.append("额外进度：")
        lines.append("")
        for note in notes:
            lines.append("- %s" % str(note).strip())
    elif note_status == "missing":
        lines.append("")
        lines.append("额外进度的文件没找到，这条跳过。")
    lines.append("")
    return lines


def _section_tomorrow(report):
    lines = _heading(SECTION_TITLES[6])
    items = report.get("tomorrow") or []
    if not items:
        items = ["续砍纯原木入库，农田和六锅照常转，再留一条能直接拿去宣传的高光。"]
    for index, item in enumerate(items, 1):
        lines.append("%d. %s" % (index, item))
    lines.append("")
    return lines


def write_daily_report(report=None, out=None, **kwargs):
    """把日报写成 Markdown。可以传 ``build_daily_report`` 的结果，也可以直接传同样的参数。"""
    if out is None:
        out = kwargs.pop("out", None)
    else:
        kwargs.pop("out", None)
    if report is None:
        report = build_daily_report(**kwargs)
    elif not isinstance(report, dict):
        raise TypeError("report must be a dict from build_daily_report")
    day = report.get("date") or coerce_date(None, now=kwargs.get("now"))
    path = out or default_out_path(day)
    text = report.get("markdown") or render_markdown(report)
    if not text.endswith("\n"):
        text += "\n"
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def build_parser():
    parser = argparse.ArgumentParser(description="饥荒新家园生存与工程日报")
    parser.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    parser.add_argument("--state-json", default=None, help="角色/家园/仓库快照 JSON")
    parser.add_argument("--combat-log", default=None, help="战斗遥测 JSONL")
    parser.add_argument("--highlights-manifest", default=None, help="高光 manifest.json")
    parser.add_argument("--repo-dir", default=None, help="可选，读取当日 git log --oneline")
    parser.add_argument(
        "--notes", nargs="*", default=None,
        help="额外进度。可以是多句话，或一个 txt/md/json 文件",
    )
    parser.add_argument("--out", default=None, help="输出 Markdown，默认 reports/daily_<date>.md")
    parser.add_argument("--dry-run", action="store_true", help="只生成，不写文件")
    parser.add_argument("--json", action="store_true", dest="as_json", help="机器可读输出")
    return parser


def main(argv=None, git_runner=None, now=None):
    args = build_parser().parse_args(argv)
    report = build_daily_report(
        date=args.date,
        state_json=args.state_json,
        combat_log=args.combat_log,
        highlights_manifest=args.highlights_manifest,
        repo_dir=args.repo_dir,
        notes=args.notes,
        git_runner=git_runner,
        now=now,
    )
    out = args.out or default_out_path(report["date"])
    wrote = None
    if not args.dry_run:
        wrote = write_daily_report(report, out)
    payload = {
        "date": report["date"],
        "out": out,
        "wrote": wrote,
        "dry_run": bool(args.dry_run),
        "sources": report["sources"],
        "tomorrow": report["tomorrow"],
        "markdown": report["markdown"],
    }
    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif args.dry_run:
        print(report["markdown"], end="" if report["markdown"].endswith("\n") else "\n")
    else:
        print(wrote)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
