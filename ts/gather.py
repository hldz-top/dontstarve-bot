"""采集技能：找目标 → 走过去 → 按互动 → 验证目标消失。

交互模型（2026-12-01 真机实测）：
  按「互动」作用于**最近**的可交互物，不需要事先"选中"。
  所以必须先把角色走到目标 ~0.7 距离内，否则会作用到别的东西上。

代价警告：按错对象可能弹出花钱面板（实测踩到「修复建筑」300+10）。
  所以每次按之前都核对"最近的可交互物是不是我们要的那个"，并且按完立刻验证。
"""
import argparse, json, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import screen_guard as SG
import buttons as BTN

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 「互动」按钮。实测位置会随界面（家园多了「升级仓库」）小幅漂移，按钮直径约 150px。
BTN_INTERACT = (1935, 835)
# 这些类不算"可交互目标"，别把它们当最近目标
NON_TARGET_CLS = {"PlayerSelf"}


def _rows(state):
    return [r for r in (state.get("nearby") or []) if r.get("cls") not in NON_TARGET_CLS]


def find_target(state, patterns, max_dist=None):
    """按 prefab 名匹配最近的实体。patterns 可以是字符串或字符串列表（前缀匹配）。"""
    if isinstance(patterns, str):
        patterns = [patterns]
    best = None
    for r in _rows(state):
        pf = r.get("prefab") or ""
        if not any(pf.startswith(p) for p in patterns):
            continue
        if max_dist is not None and r.get("dist", 999) > max_dist:
            continue
        if best is None or r["dist"] < best["dist"]:
            best = r
    return best


def gather_one(read_state, move, tap_fn, patterns, arrive=0.3, tries=2, log=print, action="interact", read_pos=None):
    """采一个目标。返回 {ok, id, prefab, reason}。"""
    st = read_state()
    tgt = find_target(st, patterns)
    if not tgt:
        return {"ok": False, "reason": "附近没有 %s" % (patterns,)}
    tid, prefab = tgt["id"], tgt["prefab"]
    for attempt in range(tries):
        st = read_state()
        cur = find_target(st, patterns)
        if not cur or cur["id"] != tid:
            return {"ok": True, "id": tid, "prefab": prefab,
                    "reason": "目标已不在（可能已被采走）", "already": True}
        if cur["dist"] > arrive:
            # 实测：可采目标要贴近 <0.2 才出「互动」键，站远了只会出「攻击」或干脆没有
            # 走路只要坐标：用快读(0.26s)，别用带 nearby 的慢读(3.4s)，否则一步好几秒
            pos_fn = read_pos or (lambda: (read_state().get("position")))
            r = move.walk_to(pos_fn, [cur["x"], 0.0, cur["z"]],
                             arrive_dist=arrive, max_steps=18)
            if not r.get("ok"):
                return {"ok": False, "id": tid, "prefab": prefab,
                        "reason": "走不过去 dist=%s" % r.get("dist")}
        # 按之前核对：最近的可交互物必须就是我们这个目标
        st = read_state()
        rows = _rows(st)
        if not rows:
            return {"ok": False, "id": tid, "reason": "范围内没有可交互物"}
        near = min(rows, key=lambda r: r["dist"])
        if near["id"] != tid:
            return {"ok": False, "id": tid, "prefab": prefab,
                    "reason": "最近的是 %s(%s) 不是目标，拒绝误按" % (near.get("prefab"), near["id"])}
        # 护栏：屏幕被未知面板盖住时绝不按（会点进「修复建筑」这类花钱面板）
        ok, stt = SG.ensure_clean(tap_fn=tap_fn)
        if not ok:
            return {"ok": False, "id": tid, "prefab": prefab,
                    "reason": "屏幕被面板盖住，已尝试关闭仍不干净(state=%s)" % stt}
        okb, info = BTN.tap_button(action, tap_fn=tap_fn)
        if not okb:
            return {"ok": False, "id": tid, "prefab": prefab, "reason": info}
        time.sleep(1.6)
        st2 = read_state()
        left = {r["id"] for r in _rows(st2)}
        if tid not in left:
            return {"ok": True, "id": tid, "prefab": prefab, "reason": "目标消失=采到"}
        log("[gather] 第 %d 次没采到 %s(%s)，重试" % (attempt + 1, prefab, tid))
    return {"ok": False, "id": tid, "prefab": prefab, "reason": "重试 %d 次仍未采到" % tries}


def gather_many(read_state, move, tap_fn, patterns, want=12, max_rounds=None, log=print, action="interact", read_pos=None):
    """反复找同类目标采，直到采够 want 个或者附近没有。"""
    got = []
    rounds = max_rounds or (want * 4)
    seen_fail = {}
    for i in range(rounds):
        if len(got) >= want:
            break
        r = gather_one(read_state, move, tap_fn, patterns, log=log, action=action, read_pos=read_pos)
        if r.get("ok"):
            got.append(r)
            log("[gather] %d/%d %s" % (len(got), want, r.get("prefab")))
        else:
            key = r.get("reason", "")[:40]
            seen_fail[key] = seen_fail.get(key, 0) + 1
            if seen_fail[key] >= 3:
                log("[gather] 连失败 3 次，停：%s" % key)
                break
    return {"ok": len(got) > 0, "got": len(got), "rows": got}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefab", default="flowers", help="要采的 prefab 前缀，可逗号分隔")
    ap.add_argument("--want", type=int, default=12)
    ap.add_argument("--dry", action="store_true", help="只找目标，不动")
    ap.add_argument("--action", default="interact", choices=["interact", "chop", "attack"],
                    help="用哪个动作键。动作码 9→interact(拾取)，11→chop(砍/采树苗)")
    a = ap.parse_args()
    import actions as A
    import gamestate_fast as GS
    import move_skill as MS
    pats = [x.strip() for x in a.prefab.split(",") if x.strip()]
    read_state = lambda: GS.read_states(allow_discover=False, units=True) or {}
    read_pos = lambda: (GS.read_states(allow_discover=False) or {}).get("position")
    st = read_state()
    if not st.get("in_world"):
        print("不在世界，拒绝执行"); return 2
    print("位置", st.get("position"))
    tgt = find_target(st, pats)
    print("最近目标:", tgt)
    if a.dry or not tgt:
        return 0
    move = MS.MoveSkill(A.Coords(), swipe_fn=A.swipe)
    r = gather_many(read_state, move, A.tap, pats, want=a.want, action=a.action, read_pos=read_pos)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
