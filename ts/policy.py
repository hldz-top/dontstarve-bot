"""决策客户端：jev-1.14（OpenCode Go / System One 决策模型）。

契约（实测确认）：
  POST https://opencode.ai/inference/go/systemone/v1/systemone
  Authorization: Bearer oc_sk_...
  body = {"model":"jev-1.14", "state":"<紧凑状态串>",
          "questions":{"<name>":{"type":"choice","instructions":"...",
                                   "criteria":{"<动作名>":"<描述>", ...}}}}
  resp = {"answers":{"<name>":{"type":"choice","choice":"...",
                               "confidence":0.95,
                               "probabilities":{"<动作名>":0.96,...}}}}

响应里的 probabilities 就是我们要的动作权重；解析失败一律降级到规则策略。
环境变量：JEV_URL / JEV_KEY / JEV_MODEL / JEV_TIMEOUT / JEV_MODE(systemone|openai|decide)

主循环走 choose_skill()。decide() 只留兼容。多步 plan() 已删：一次问 N 步会重复答同一动作。
"""
import json, os, re, time, urllib.request

from actions import ACTION_DESC

JEV_URL   = os.environ.get("JEV_URL", "https://opencode.ai/inference/go/systemone/v1/systemone")
JEV_KEY   = os.environ.get("JEV_KEY", "")
JEV_MODEL = os.environ.get("JEV_MODEL", "jev-1.14")
JEV_MODE  = os.environ.get("JEV_MODE", "systemone")
TIMEOUT   = float(os.environ.get("JEV_TIMEOUT", "2.0"))

def _post(url, body, timeout):
    h = {"Content-Type": "application/json",
         "Accept": "application/json",
         "User-Agent": "curl/8.7.1"}          # Cloudflare 会挡默认的 Python-urllib UA
    if JEV_KEY: h["Authorization"] = f"Bearer {JEV_KEY}"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

_KCACHE = {"txt": None}
_DKCACHE = {"level": None, "txt": None}

def _domain_summary(snap):
    """领域摘要只算一次（按家园等级缓存）。失败就当没有，不挡决策。"""
    level = snap.get("home_level") if isinstance(snap, dict) else None
    if level is None:
        il = (snap or {}).get("il2cpp") or {}
        if isinstance(il, dict):
            level = il.get("home_level")
    if level is None:
        level = 4
    if _DKCACHE["txt"] is not None and _DKCACHE["level"] == level:
        return _DKCACHE["txt"]
    try:
        import domain_kb as D
        txt = D.summary_for_prompt(home_level=level)
    except Exception:
        txt = ""
    _DKCACHE["level"] = level
    _DKCACHE["txt"] = txt
    return txt

def _knowledge_text():
    """知识库给的任务清单（静态，只算一次）。jev 不知道游戏内容，这是它唯一的"世界知识"。"""
    if _KCACHE["txt"] is not None:
        return _KCACHE["txt"]
    try:
        import knowledge as K
        t = K.task_context()
    except Exception:
        t = ""
    _KCACHE["txt"] = t
    return t


_PCACHE = {"ts": 0, "txt": ""}

def _progress_text(max_age=1800):
    """读进度缓存（由 guide_state.py --ui 低频更新）。过期就不显示，别误导模型。"""
    import time as _t
    if _t.time() - _PCACHE["ts"] < 60 and _PCACHE["txt"]:
        return _PCACHE["txt"]
    try:
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "config", "guide_progress.json")
        with open(p, encoding="utf-8") as handle:
            d = json.load(handle)
        if _t.time() - d.get("ts", 0) > max_age:
            _PCACHE.update(ts=_t.time(), txt="")
            return ""
        parts = [f"{k}({v['cur']}/{v['max']})" for k, v in (d.get("labels") or {}).items()][:6]
        txt = "进度:" + " ".join(parts) if parts else ""
    except Exception:
        txt = ""
    _PCACHE.update(ts=_t.time(), txt=txt)
    return txt


def _campaign_snap(snap):
    """战役快照不要再塞第2章任务和过期指南进度，那些会把 jev 带偏。"""
    if not isinstance(snap, dict):
        return False
    if snap.get("scene_kind") or snap.get("campaign_stage"):
        return True
    goal = snap.get("goal")
    return isinstance(goal, str) and ("圆木" in goal or "木头" in goal)


def _nested(snap):
    il = snap.get("il2cpp") if isinstance(snap, dict) else None
    return il if isinstance(il, dict) else {}


def _field(snap, key):
    """扁平 Perception 优先，缺了再读旧 il2cpp。None 不算读到。"""
    if isinstance(snap, dict) and snap.get(key) is not None:
        return snap.get(key)
    il = _nested(snap)
    if il.get(key) is not None:
        return il.get(key)
    return None


def _warehouse_text(snap):
    house = snap.get("warehouse") if isinstance(snap, dict) else None
    if house is None:
        house = _nested(snap).get("warehouse")
    if not isinstance(house, dict):
        return ""
    bits = []
    for k, v in list(house.items())[:6]:
        if isinstance(v, dict):
            continue
        bits.append("%s×%s" % (k, v))
    return "仓库=" + (" ".join(bits) if bits else "空")


def _missing_text(missing):
    if not missing:
        return "缺失=无"
    bits = []
    for m in list(missing)[:6]:
        if isinstance(m, dict):
            bits.append("%s:%s/%s" % (m.get("item"), m.get("have"), m.get("need")))
        else:
            bits.append(str(m))
    tail = "…" if len(missing) > 6 else ""
    return "缺失=" + ",".join(bits) + tail


def _state_text(snap):
    """把快照压成一行人话。兼容旧 il2cpp 嵌套，也吃 Perception 扁平字段。"""
    snap = snap or {}
    il = _nested(snap)
    scene = snap.get("scene_kind") or snap.get("scene")
    if "panel" in snap:
        panel = snap.get("panel")
    else:
        panel = il.get("panel")
    parts = []
    # 定位先行：jev 第一眼先知道自己在地图的哪一块，再看场景和面板。
    label = snap.get("location_label")
    if label:
        parts.append("位置区=%s" % label)
    parts.extend(["场景=%s" % scene, "面板=%s" % panel])
    hp = _field(snap, "hp")
    try:
        hp_ok = hp is not None and float(hp) >= 0
    except (TypeError, ValueError):
        hp_ok = False
    if hp_ok:
        parts.append("hp=%s hunger=%s sanity=%s" % (
            hp, _field(snap, "hunger"), _field(snap, "sanity")))
    pos = snap.get("position")
    if isinstance(pos, (list, tuple)) and len(pos) >= 2 and pos[0] is not None:
        z = pos[2] if len(pos) >= 3 else pos[1]
        if z is not None:
            parts.append("位置=(%s,%s)" % (pos[0], z))
    elif il.get("px") is not None and il.get("py") is not None:
        # 世界坐标可为负，只判是否读到（None=未知）
        parts.append("位置=(%s,%s)" % (il.get("px"), il.get("py")))
    hist = snap.get("history") or []
    names = snap.get("actions") or []
    if hist:
        seq = []
        for h in hist[-3:]:
            try: seq.append(f"{names[h[1]]}({'成功' if h[2] else '失败'})")
            except Exception: pass
        if seq: parts.append("最近动作=" + " → ".join(seq))
    if panel is None:
        parts.append("注意：当前没有打开任何面板")
    parts.append(_bag_text(snap))
    parts.append(_near_text(snap))
    # 战役模式只留领域摘要。第2章任务和旧进度会让 jev 去点无关面板。
    if not _campaign_snap(snap):
        pt = _progress_text()
        if pt: parts.append(pt)
        kt = _knowledge_text()
        if kt:
            parts.append("第2章任务｜" + kt)
    eq = _field(snap, "equipped")
    if eq is not None:
        parts.append("装备=%s" % eq)
    if snap.get("time_phase"):
        parts.append("时段=%s" % snap.get("time_phase"))
    free = snap.get("bag_free_slots")
    if free is None and "bag_free_slots" in il:
        free = il.get("bag_free_slots")
    if free is not None:
        parts.append("空格=%s" % free)
    wh = _warehouse_text(snap)
    if wh:
        parts.append(wh)
    trees = snap.get("choppable_trees")
    if isinstance(trees, list):
        parts.append("可砍=%s棵" % len(trees))
    if snap.get("campaign_stage"):
        parts.append("阶段=%s" % snap.get("campaign_stage"))
    if "missing" in snap:
        parts.append(_missing_text(snap.get("missing")))
    dk = _domain_summary(snap)
    if dk:
        parts.append(dk)
    return " ".join(parts)


def _pick_field(snap, key):
    if key in snap:
        return snap[key]
    il = snap.get("il2cpp") or {}
    if isinstance(il, dict) and key in il:
        return il[key]
    return None


def _bag_text(snap):
    inv = _pick_field(snap, "inventory")
    if inv is None:
        return "背包=未知"
    if not inv:
        return "背包=空"
    items = list(inv.items())[:8]
    return "背包=" + " ".join("%s×%s" % (k, v) for k, v in items)


def _near_text(snap):
    nb = _pick_field(snap, "nearby")
    if nb is None:
        return "附近=未知"
    if not nb:
        return "附近=无"
    rows = sorted(nb, key=lambda x: float(x.get("dist", 1e9)))[:5]
    return "附近=" + " ".join("%s@%s" % (x.get("prefab"), x.get("dist")) for x in rows)


def _call_systemone(snap, goal):
    names = snap["actions"]; mask = snap["mask"]
    used = [n for n, m in zip(names, mask) if m]
    if not used: raise ValueError("没有可用动作")
    body = {
        "model": JEV_MODEL,
        "state": _state_text(snap),
        "questions": {"next_action": {
            "type": "choice",
            "instructions": f"目标是「{goal}」。规则：无面板时应当去打开能推进目标的界面（首选 open_guide），不要选 close_panel/back/confirm_ok/idle；有面板时按面板类型选有效动作；避免重复刚做过且失败的动作。",
            "criteria": {n: ACTION_DESC.get(n, n) for n in used},
        }},
    }
    if os.environ.get("JEV_DEBUG"):
        print("[jev-req]", json.dumps(body, ensure_ascii=False)[:600])
    r = _post(JEV_URL, body, TIMEOUT)
    ans = (r.get("answers") or {}).get("next_action") or {}
    if os.environ.get("JEV_DEBUG"):
        print("[jev-resp]", json.dumps(ans, ensure_ascii=False)[:400])
    probs = ans.get("probabilities") or {}
    w = [0.0] * len(names)
    for n, p in probs.items():
        if n in names: w[names.index(n)] = float(p)
    return w, ans, r

def decide(snap, goal="推进冒险指南"):
    """兼容旧的单步决策。主循环不走这里，走 choose_skill。"""
    names = snap["actions"]; mask = snap["mask"]
    t0 = time.time()
    if not JEV_KEY and JEV_MODE != "rule":
        return rule_decide(snap), {"src": "rule", "err": "JEV_KEY 未配置"}
    try:
        if JEV_MODE == "systemone":
            w, ans, raw = _call_systemone(snap, goal)
            conf = ans.get("confidence")
        else:
            w, conf = _call_other(snap, goal), None
        if len(w) != len(names): raise ValueError(f"权重长度 {len(w)} != {len(names)}")
        tot = sum(w)
        if tot <= 0: raise ValueError("全零权重")
        w = [x * (1 if mask[i] else 0) for i, x in enumerate(w)]
        tot = sum(w)
        if tot <= 0: raise ValueError("mask 后无可用权重")
        idx = _pick(w, mask)
        return idx, {"src": "jev", "ms": round((time.time()-t0)*1000),
                     "choice": names[idx] if idx >= 0 else None,
                     "conf": conf, "weights": {names[i]: round(x/tot, 3) for i, x in enumerate(w) if x}}
    except Exception as e:
        return rule_decide(snap), {"src": "rule", "err": str(e)[:140],
                                   "ms": round((time.time()-t0)*1000)}

def _call_other(snap, goal):
    """备用：OpenAI 兼容 / 自定义 decide 端点（保留兼容）。"""
    names = snap["actions"]
    if JEV_MODE == "openai":
        body = {"model": JEV_MODEL, "temperature": 0,
                "messages": [{"role": "user",
                              "content": f"状态: {_state_text(snap)}\n动作: {names}\n只输出 JSON: {{\"weights\":[{','.join('0' for _ in names)}]}}"}]}
        r = _post(JEV_URL, body, TIMEOUT)
        txt = (r.get("choices") or [{}])[0].get("message", {}).get("content", "")
        obj = _extract_json(txt) or {}
        return [float(x) for x in (obj.get("weights") or [0]*len(names))]
    body = {"vector": snap["vector"], "mask": snap["mask"], "actions": names, "goal": goal}
    r = _post(JEV_URL, body, TIMEOUT)
    return [float(x) for x in (r.get("weights") or [0]*len(names))]

def _extract_json(text):
    if not text: return None
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    for m in re.finditer(r"\{.*\}", text, re.S):
        try: return json.loads(m.group())
        except Exception: continue
    return None

# plan() 已删除：一次问多步会得到同一个动作，主循环改为 choose_skill。

def choose_skill(snap, skill_desc, goal="推进冒险指南"):
    """把技能名交给模型。返回前校验选中项确实在 skill_desc 里，幻觉名直接丢掉。"""
    names = sorted(skill_desc.keys())
    if not names:
        return (None, None, None)
    view = snap if isinstance(snap, dict) else {}
    if isinstance(snap, dict) and goal and not snap.get("goal"):
        view = dict(snap)
        view["goal"] = goal
    hint = ""
    if _campaign_snap(view):
        hint = "战役中只选当前阶段真正缺的技能；已经达标的前置不要再选；人在家园时不要选砍树。"
    body = {
        "model": JEV_MODEL,
        "state": _state_text(view),
        "questions": {"skill": {
            "type": "choice",
            "instructions": (f"目标是「{goal}」。从下面这些【整件事】里选一件最该做的。"
                             "注意：你已经看到当前状态；选完会按该技能的固定步骤执行。"
                             + hint),
            "criteria": {k: skill_desc[k] for k in names},
        }},
    }
    if os.environ.get("JEV_DEBUG"):
        print("[jev-skill-req]", json.dumps(body, ensure_ascii=False)[:300])
    r = _post(JEV_URL, body, TIMEOUT)
    a = (r.get("answers") or {}).get("skill") or {}
    pick = a.get("choice")
    if pick not in skill_desc:
        probs = {k: v for k, v in (a.get("probabilities") or {}).items() if k in skill_desc}
        pick = max(probs, key=probs.get) if probs else None
    if pick not in skill_desc:
        return (None, a.get("confidence"), a.get("probabilities"))
    return (pick, a.get("confidence"), a.get("probabilities"))

def _pick(w, mask):
    best, bi = -1.0, -1
    for i, (wi, mi) in enumerate(zip(w, mask)):
        if mi and wi > best: best, bi = wi, i
    return bi

def rule_decide(snap):
    names = snap["actions"]; mask = snap["mask"]
    hist = snap.get("history") or []
    last = hist[-1][1] if hist else -1
    same = 0
    for _, a, ok in reversed(hist):
        if a == last: same += 1
        else: break
    for p in ["claim_reward", "open_guide", "close_panel", "back", "idle"]:
        if p in names:
            i = names.index(p)
            if mask[i] and not (i == last and same >= 2): return i
    for i, m in enumerate(mask):
        if m and i != last: return i
    return names.index("idle") if "idle" in names else -1

if __name__ == "__main__":
    print("mode=%s url=%s model=%s timeout=%.1fs key=%s" %
          (JEV_MODE, JEV_URL, JEV_MODEL, TIMEOUT, "已配置" if JEV_KEY else "缺失"))
