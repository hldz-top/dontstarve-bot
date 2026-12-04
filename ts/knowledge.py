"""知识库访问层：把配置表解析结果变成决策层能用的"事实"。

jev 不知道"石头去哪采""营火要什么料"——这些都从这里查，查好了再喂给模型。
"""
import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KDIR = os.path.join(ROOT, "knowledge")
_cache = {}

def _load(name):
    if name in _cache: return _cache[name]
    p = os.path.join(KDIR, f"{name}.json")
    try:
        with open(p, encoding="utf-8") as handle:
            d = json.load(handle)
    except Exception:
        d = {}
    _cache[name] = d
    return d

def items():    return _load("items").get("items", {})
def recipes():  return _load("recipes").get("recipes", {})
def quests():   return _load("quests").get("quests", {})
def sources():  return _load("sources").get("byItem", {})
def loot():     return _load("sources").get("lootTables", {})

def item_name(iid):
    it = items().get(str(iid)) or items().get(iid) or {}
    return it.get("name") or it.get("nameRaw") or str(iid)

def find_recipe(name):
    """按名字（英文 key 或中文名）找配方。"""
    name_l = str(name).lower()
    for rid, r in recipes().items():
        if str(r.get("name", "")).lower() == name_l or str(r.get("nameCn", "")) == str(name):
            return r
    return None

def recipe_materials(name):
    r = find_recipe(name)
    if not r: return None
    mats = r.get("materials") or {}
    return {item_name(k): v for k, v in mats.items()} if mats else {}

def material_sources(item_key):
    """某材料能从哪来：craft / shop / loot / gather。"""
    s = sources()
    key = str(item_key).lower()
    out = []
    for k, v in s.items():
        if str(k).lower() == key:
            if isinstance(v, dict):
                for kind, detail in v.items():
                    out.append(f"{kind}:{detail}" if not isinstance(detail, (list, dict)) else f"{kind}×{len(detail)}")
            elif isinstance(v, list):
                out.extend(v[:3])
            break
    # 配方来源：哪些配方产出它
    for rid, r in recipes().items():
        if str(r.get("name", "")).lower() == key:
            mats = r.get("materials") or {}
            if mats:
                out.append("craft(" + ",".join(f"{item_name(a)}{b}" for a, b in mats.items()) + ")")
            break
    return out

# 第 2 章任务分组：receiveCondition = (type,id)，id 4265=沙盒、8315=家园（已与界面 5/5 对上）
CH2_GROUPS = (("2", "4265"), ("1", "8315"))

# 任务名 → 配方名：改由 task_plan.json 提供（手工表已废弃）
# 规则见 notes/14 §7：NewrecipeId 是 language 表 strId，词条里 <a href=N> 的 N 才是配方 id
PLAN = {}

def _load_plan():
    global PLAN
    if PLAN: return PLAN
    try:
        d = _load("task_plan")
        rows = d.get("tasks") or {}
        if isinstance(rows, dict):
            pairs = rows.items()
        else:
            pairs = [(r.get("task") or r.get("goal"), r) for r in rows]
        for k, v in pairs:
            if k: PLAN[k] = v
    except Exception:
        pass
    return PLAN

def task_plan(name=None):
    _load_plan()
    return PLAN.get(name) if name else PLAN

def _recipe_name_for(task_name):
    p = task_plan(task_name) or {}
    return p.get("recipe")

def _grp(r):
    c = (r.get("receiveCondition") or "").strip(";")
    p = c.split(",")
    return (p[0], p[1]) if len(p) == 2 else None

def chapter_tasks(groups=CH2_GROUPS):
    """还原章节任务清单：必做 / 选做，附材料需求与来源。"""
    must, opt = [], []
    for r in quests().values():
        if _grp(r) not in groups: continue
        e = {"id": r["id"], "name": r.get("name", "")}
        rec_name = _recipe_name_for(e["name"])
        if rec_name:
            mats = recipe_materials(rec_name) or {}
            if mats:
                e["needs"] = mats
                e["where"] = {m: (material_sources(m) or ["未知"])[:2] for m in mats}
        (must if r.get("optional") == 0 else opt).append(e)
    return {"must": must, "optional": opt}

def task_context(limit=12, extra_names=None):
    """给决策层的一句话任务上下文（省 token，信息密度高）。"""
    ch = chapter_tasks()
    def fmt(lst):
        out = []
        for e in lst[:limit]:
            if e.get("needs"):
                need = "+".join(f"{k}×{v}" for k, v in e["needs"].items())
                out.append(f"{e['name']}({need})")
            else:
                out.append(e["name"])
        return "/".join(out)
    parts = []
    if ch["must"]: parts.append("必做:" + fmt(ch["must"]))
    if ch["optional"]: parts.append("选做:" + fmt(ch["optional"]))
    return "；".join(parts)

def summarize():
    return {"items": len(items()), "quests": len(quests()),
            "recipes": len(recipes()), "sources": len(sources()), "lootTables": len(loot())}

if __name__ == "__main__":
    print(json.dumps(summarize(), ensure_ascii=False))
    for e in task_context(4):
        print(" ", json.dumps(e, ensure_ascii=False)[:200])
