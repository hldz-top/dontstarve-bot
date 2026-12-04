"""任务规划层：把知识库里的任务翻译成可执行技能。

可行性由脚本算，不让模型猜。两条硬规则：

1. executable=True 时 blocked 必须是 None。做不了的步骤不许混进可执行列表。
2. 前段能采集、后段制作没标定：拆成独立的「备料·…」技能，只含采集步。
   材料齐了但搜索坐标没验证：整条标 blocked，不假装能做。

排序：沙盒必做 > 推荐选做 > 备料 > 通用。通用最多占 2 个席位，
免得第 2 章必做被兜底技能挤出 max_n。
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import knowledge as K

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COORDS = os.path.join(ROOT, "config", "coords.json")

SEARCH_KEYS = ("craft_search_tab", "craft_search_input", "craft_search_result_1")
RANK = {"沙盒必做": 0, "推荐选做": 1, "备料": 2, "通用": 3}

# 花瓣的采集物是花，不是花瓣自己。其余材料用 sources 里的 prefab。
PREFAB_ALIAS = {"petals": ("flower",)}


def _known_actions():
    import actions as A
    return A.SPEC_BY_NAME


def _table(coords):
    if coords is None:
        try:
            with open(COORDS, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    if hasattr(coords, "d") and isinstance(getattr(coords, "d", None), dict):
        return coords.d
    return coords


def _key_ok(table, key):
    if hasattr(table, "status") and not isinstance(table, dict):
        return table.status(key) == "ok"
    ent = table.get(key) if isinstance(table, dict) else None
    return bool(isinstance(ent, dict) and ent.get("verified") and (("xf" in ent) or ("x" in ent)))


def _action_block(name, table):
    spec = _known_actions().get(name)
    if not spec:
        return "缺动作 %s" % name
    if spec.get("never") or not spec.get("exec_enabled", True):
        return "%s 不可执行" % name
    if spec.get("blocked"):
        return spec["blocked"]
    bad = [k for k in (spec.get("keys") or []) if not _key_ok(table, k)]
    if bad:
        return "坐标未验证: " + ",".join(bad)
    return None


# 「页 → 子分类 → 配方行 → 建造」这条路（2026-12-01 实测通过：花环、火炬都是这么做的）。
# 有它就不必依赖搜索框——搜索只能搜"装饰品配方"而且中文输入法 adb 打不出来。
PAGE_KEYS = ("craft_row_1", "craft_confirm")


def _craft_block(table):
    if all(_key_ok(table, k) for k in PAGE_KEYS):
        return None                      # 已验证的页路径可用
    bad = [k for k in SEARCH_KEYS if not _key_ok(table, k)]
    if bad:
        return "制作坐标未验证（页路径与搜索都不可用）: " + ",".join(bad)
    return None


def _joystick_block(table):
    if _key_ok(table, "joystick_center"):
        return None
    return "joystick_center 未验证，无法 move_to"


def _materials(name):
    plan = K.task_plan(name) or {}
    mats = []
    for m in plan.get("materials") or []:
        if not isinstance(m, dict) or not m.get("item"):
            continue
        prefabs = []
        kind = None
        for s in m.get("sources") or []:
            if not isinstance(s, dict):
                continue
            if s.get("prefab"):
                prefabs.append(s["prefab"])
            if not kind and s.get("type") in ("gather", "chop", "mine", "pick"):
                kind = s["type"]
        for extra in PREFAB_ALIAS.get(m["item"], ()):
            if extra not in prefabs:
                prefabs.append(extra)
        mats.append({
            "item": m["item"],
            "cn": m.get("cn") or m["item"],
            "need": int(m.get("need") or 1),
            "prefabs": prefabs,
            "kind": kind or "gather",
        })
    if not mats:
        for st in plan.get("steps") or []:
            if st.get("op") in ("gather", "chop", "mine") and st.get("item"):
                prefabs = [st["item"]] + list(PREFAB_ALIAS.get(st["item"], ()))
                mats.append({
                    "item": st["item"],
                    "cn": st.get("cn") or st["item"],
                    "need": int(st.get("n") or 1),
                    "prefabs": prefabs,
                    "kind": st.get("op"),
                })
    return mats, plan


def _have(inventory, mat):
    """inventory 是 dict 时缺键算 0（背包读到了，只是没有这件）。None 表示未知。"""
    if not isinstance(inventory, dict):
        return None
    keys = [mat["item"], mat.get("cn")] + list(mat.get("prefabs") or [])
    for k in keys:
        if not k:
            continue
        if k in inventory:
            try:
                return int(inventory[k])
            except Exception:
                return 0
        for ik, iv in inventory.items():
            if str(ik).lower() == str(k).lower():
                try:
                    return int(iv)
                except Exception:
                    return 0
    return 0


def _gather_act(mat):
    blob = " ".join([mat.get("item") or "", mat.get("kind") or ""] + list(mat.get("prefabs") or [])).lower()
    if "chop" in blob or mat.get("item") in ("log", "logs") or "evergreen" in blob or "tree" in blob:
        return "chop"
    if mat.get("kind") == "mine" or mat.get("item") in ("rocks", "flint", "goldnugget", "nitre"):
        return "chop"
    return "interact"


def _nearest(nearby, prefabs):
    if not nearby or not prefabs:
        return None
    want = {str(p).lower() for p in prefabs}
    best = None
    for row in nearby:
        if not isinstance(row, dict):
            continue
        if str(row.get("prefab") or "").lower() not in want:
            continue
        dist = row.get("dist")
        try:
            dist = float(dist)
        except Exception:
            dist = 1e9
        if best is None or dist < best[0]:
            best = (dist, row)
    return best[1] if best else None


def _move_step(row):
    x = row.get("x", 0)
    z = row.get("z", row.get("y", 0))
    return {"op": "move_to", "target": row.get("prefab"), "pos": [float(x), float(z)]}


def _craft_step(plan):
    import craft_skill as CS
    recipe = plan.get("recipe")
    station = plan.get("recipeStation") or ""
    # 步骤上的 station 优先（与 task_plan.steps 一致）
    for st in plan.get("steps") or []:
        if st.get("op") == "craft" and st.get("station"):
            station = st["station"]
            recipe = recipe or st.get("item")
            break
    cn = plan.get("recipeCn") or recipe
    building = CS.is_building_recipe(recipe, {"station": station})
    return {
        "op": "craft",
        "recipe": recipe,
        "cn": cn,
        "station": station,
        "building": bool(building),
    }


def _seal(skill):
    """executable 与 blocked 不能同时成立。"""
    blocked = skill.get("blocked") or None
    steps = skill.get("steps") or []
    if blocked or not steps:
        skill["executable"] = False
        skill["blocked"] = blocked or ("没有可执行步骤" if not steps else blocked)
        if skill["executable"]:
            skill["blocked"] = None
        return skill
    skill["executable"] = True
    skill["blocked"] = None
    return skill


def _one(group, name, qid, needs, steps, blocked, completable, unknown, where=None):
    return _seal({
        "skill": "%s·%s" % (group, name) if group != "备料" else name,
        "task": name,
        "id": qid,
        "group": group,
        "needs": needs or {},
        "where": where or {},
        "steps": list(steps),
        "executable": not blocked and bool(steps),
        "completable": bool(completable),
        "blocked": blocked,
        "material_unknown": bool(unknown),
    })


def _gather_block(mats, inventory, nearby, table, unknown):
    """只产出缺口材料的采集步。返回 (steps, blocked_reasons, detail_cn)。"""
    steps, reasons, details = [], [], []
    for mat in mats:
        have = _have(inventory, mat)
        if have is None:
            deficit = int(mat["need"])          # 未知：按需求列采集，但不假装背包是空的
        else:
            deficit = int(mat["need"]) - int(have)
        if deficit <= 0:
            continue
        act = _gather_act(mat)
        verb = "砍" if act == "chop" else "采"
        details.append(verb + (mat.get("cn") or mat["item"]))
        hit = _nearest(nearby, mat.get("prefabs")) if nearby is not None else None
        if hit:
            steps.append(_move_step(hit))
            jb = _joystick_block(table)
            if jb:
                reasons.append(jb)
        why = _action_block(act, table)
        if why:
            reasons.append(why)
            continue
        # 差额次数：小缺口按实数走，太大截到 8，避免队列拖死
        steps.extend([act] * max(1, min(8, deficit)))
    return steps, reasons, details


def _skills_for(entry, group, inventory, nearby, table, unknown):
    name = entry.get("name") or ""
    mats, plan = _materials(name)
    needs = entry.get("needs") or {}
    if not needs and mats:
        needs = {m["item"]: m["need"] for m in mats}
    recipe = plan.get("recipe")
    out = []

    if not mats and not recipe:
        # 没有材料链：survive → idle；其余标做不了。kill/submit 不进可执行列表。
        raw = plan.get("steps") or []
        if any(st.get("op") == "survive" for st in raw):
            why = _action_block("idle", table)
            out.append(_one(group, name, entry.get("id"), needs, [] if why else ["idle"],
                            why, False, unknown, entry.get("where")))
            return out
        if not raw:
            out.append(_one(group, name, entry.get("id"), needs, [],
                            "该任务没有可用计划", False, unknown, entry.get("where")))
            return out
        missing = []
        steps = []
        for st in raw:
            op = st.get("op")
            if op in ("gather", "chop", "mine"):
                act = "chop" if op in ("chop", "mine") else "interact"
                why = _action_block(act, table)
                if why:
                    missing.append(why)
                else:
                    steps.extend([act] * max(1, min(8, int(st.get("n") or 1))))
            elif op in ("submit", "kill", "buy", "craft"):
                missing.append("%s 缺可执行动作" % op)
            elif op == "interact":
                why = _action_block("interact", table)
                if why:
                    missing.append(why)
                else:
                    steps.append("interact")
        if missing:
            # 能采集的部分拆成备料；父任务标 blocked，不把做不了的步塞进 executable
            if steps and not any("缺动作" in m or "未验证" in m for m in missing if "interact" in m or "chop" in m):
                pass
            if steps:
                detail = "采集"
                prep = _one("备料", "备料·%s（%s）" % (name, detail), entry.get("id"),
                            needs, steps, None, False, unknown, entry.get("where"))
                prep["skill"] = "备料·%s（%s）" % (name, detail)
                out.append(prep)
            out.append(_one(group, name, entry.get("id"), needs, [],
                            "；".join(missing), False, unknown, entry.get("where")))
            return out
        out.append(_one(group, name, entry.get("id"), needs, steps, None, False, unknown, entry.get("where")))
        return out

    g_steps, g_reasons, details = _gather_block(mats, inventory, nearby, table, unknown)
    all_met = (not unknown) and mats and all((_have(inventory, m) or 0) >= int(m["need"]) for m in mats)

    if unknown or not all_met:
        if g_steps:
            detail = "+".join(details) or "采集"
            blocked = "；".join(g_reasons) if g_reasons else None
            # 摇杆没标定：move_to 留在步骤里给测试/上层看，但技能不可执行。
            # 另外拆一条只有原子采集的备料，让 bot 还能先攒材料。
            if blocked and any(isinstance(s, dict) and s.get("op") == "move_to" for s in g_steps):
                # 规范名上保留 move_to → 采集 的顺序；摇杆未验证则这条不可执行。
                shown = _one("备料", name, entry.get("id"), needs, g_steps, blocked, False, unknown, entry.get("where"))
                shown["skill"] = "备料·%s（%s）" % (name, detail)
                shown["task"] = name
                out.append(shown)
                atomic = [s for s in g_steps if isinstance(s, str)]
                if atomic:
                    prep = _one("备料", name, entry.get("id"), needs, atomic, None, False, unknown, entry.get("where"))
                    prep["skill"] = "备料·%s（%s·就地）" % (name, detail)
                    prep["task"] = name
                    out.append(prep)
            else:
                prep = _one("备料", name, entry.get("id"), needs, g_steps, blocked, False, unknown, entry.get("where"))
                prep["skill"] = "备料·%s（%s）" % (name, detail)
                out.append(prep)
        elif g_reasons:
            out.append(_one(group, name, entry.get("id"), needs, [],
                            "；".join(g_reasons), False, unknown, entry.get("where")))
        # 父任务留在原分组，保证沙盒必做不会从名单里消失。
        # 做不了的 craft 不放进它的 steps（那条若可执行，只活在备料技能里）。
        if not any(c.get("group") == group and c.get("task") == name for c in out):
            why = "材料未知，不能假定能制作" if unknown else "材料未齐，制作步不进入可执行列表"
            out.append(_one(group, name, entry.get("id"), needs, [], why, False, unknown, entry.get("where")))
        return out

    # 材料已齐：只出制作，不再夹采集
    cb = _craft_block(table)
    if not recipe:
        out.append(_one(group, name, entry.get("id"), needs, [],
                        "材料已齐但没有配方", False, unknown, entry.get("where")))
        return out
    step = _craft_step(plan)
    if cb:
        out.append(_one(group, name, entry.get("id"), needs, [],
                        cb, False, unknown, entry.get("where")))
        return out
    out.append(_one(group, name, entry.get("id"), needs, [step],
                    None, True, unknown, entry.get("where")))
    return out


def _generics(table, unknown):
    specs = [
        ("查看指南确认进度", ["open_guide"]),
        ("采集身边资源", ["interact", "interact", "interact"]),
        ("查看背包看手上有什么", ["open_bag"]),
        ("去沙盒世界", ["open_map", "enter_gate"]),
    ]
    out = []
    for name, steps in specs:
        bad = [s for s in steps if _action_block(s, table)]
        blocked = ("；".join(_action_block(s, table) for s in bad)) if bad else None
        sk = _one("通用", name, None, {}, [] if blocked else steps, blocked, not blocked, unknown)
        sk["skill"] = name
        sk["task"] = None
        out.append(sk)
    return out


def _select(pool, max_n, runnable_only=False):
    """先排可执行，再拿剩余席位补 blocked 的必做/选做。

    顺序：沙盒必做(OK) > 推荐选做(OK) > 备料(OK) > 通用(OK，最多 2 席)。
    blocked 任务不许先占满 max_n，否则备料和通用全被饿死。
    """
    buckets = {k: [] for k in RANK}
    for c in pool:
        buckets.setdefault(c.get("group") or "通用", []).append(c)

    def take(group, want_exec):
        return [c for c in buckets.get(group, []) if bool(c.get("executable")) == want_exec]

    ordered = []
    ordered.extend(take("沙盒必做", True))
    ordered.extend(take("推荐选做", True))
    ordered.extend(take("备料", True))
    room = max_n - len(ordered)
    if room > 0:
        ordered.extend(take("通用", True)[:min(2, room, max_n)])
    if not runnable_only and len(ordered) < max_n:
        # blocked 必做/选做补剩余席位；再有空位才带上不可执行的备料（含 move_to 计划）
        for g in ("沙盒必做", "推荐选做", "备料"):
            if len(ordered) >= max_n:
                break
            ordered.extend(take(g, False)[:max_n - len(ordered)])
    return ordered[:max_n]


def candidates(inventory=None, nearby=None, coords=None, max_n=8, include_generic=True,
               runnable_only=False):
    """候选技能。全参数有默认值，无参调用与旧签名兼容。"""
    unknown = inventory is None
    table = _table(coords)
    ch = K.chapter_tasks()
    pool = []
    for group, lst in (("沙盒必做", ch.get("must") or []), ("推荐选做", ch.get("optional") or [])):
        for e in lst:
            pool.extend(_skills_for(e, group, inventory, nearby, table, unknown))
    if include_generic:
        pool.extend(_generics(table, unknown))
    # 最后再扫一遍，防止某条漏了矛盾
    for c in pool:
        if c.get("executable") and c.get("blocked"):
            c["executable"] = False
        if c.get("executable"):
            c["blocked"] = None
        c["material_unknown"] = bool(unknown)
    return _select(pool, max_n, runnable_only=runnable_only)


def blocked_reasons():
    seen = {}
    for c in candidates(max_n=99):
        if not c.get("executable") and c.get("blocked"):
            seen[c["skill"]] = c["blocked"]
    return sorted(seen.items())


def _label(step):
    if isinstance(step, str):
        return step
    if isinstance(step, dict):
        op = step.get("op")
        if op == "craft":
            return "craft:%s" % (step.get("cn") or step.get("recipe"))
        if op == "move_to":
            return "move_to:%s" % step.get("target")
        return op or "?"
    return str(step)


def describe(cands=None):
    cands = cands or candidates()
    d = {}
    for c in cands:
        bits = []
        if c.get("material_unknown"):
            bits.append("材料未知")
        elif c.get("needs"):
            bits.append("需要" + "+".join("%s×%s" % (k, v) for k, v in c["needs"].items()))
        if c.get("blocked"):
            bits.append("【暂时做不了：" + c["blocked"] + "】")
        if c.get("steps"):
            bits.append("步骤:" + "→".join(_label(s) for s in c["steps"][:6]))
        d[c["skill"]] = "；".join(bits) or c["skill"]
    return d


def steps_of(skill, cands=None):
    cands = cands or candidates(max_n=99)
    for c in cands:
        if c["skill"] == skill:
            return list(c["steps"])
    return []


if __name__ == "__main__":
    rows = candidates(max_n=8)
    for c in rows:
        flag = "OK" if c["executable"] else "NO"
        steps = [_label(s) for s in c["steps"][:4]]
        extra = (" (" + c["blocked"] + ")") if c.get("blocked") else ""
        print("%s %-28s %s%s" % (flag, c["skill"], steps, extra))
