"""砍树 + 捡木头。

实测机制（2026-12-02）：
  1. **必须装备斧头**（快捷栏最后格显示斧头即已装备），否则「砍伐」键点了没反应
  2. 走到树 0.9 以内 → 按「砍伐」(1904,660) 约 10~14 下，树倒下
  3. **木头掉在地上，要捡**：按「互动」(1980,845)，一次捡一个
     （注意：互动键的真实位置是 (1980,845)，模板匹配给的 (1936,836) 偏左，
       点偏了会一次都捡不到）
  4. 每组木头 **20 个**（背包里 num=20 是一组）

用法：
    python3 ts/woodcut.py --trees 3            # 砍 3 棵
    python3 ts/woodcut.py --stacks 20          # 攒够 20 组（400 个）
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CHOP_BTN = (1904, 660)
INTERACT_BTN = (1980, 845)
STACK = 20


def _state(GS):
    return GS.read_states(allow_discover=False, units=True) or {}


def nearest_tree(st):
    ts = [r for r in (st.get("nearby") or []) if "evergreen" in (r.get("prefab") or "")]
    ts.sort(key=lambda r: r.get("dist", 1e9))
    return ts[0] if ts else None


def _btn(name, img, fallback):
    """动态找按钮；找不到就用兜底坐标。按钮位置会随场景浮动，不能写死。"""
    try:
        import buttons as BTN
        got = BTN.locate_tpl(img, names=[name], thr=0.4).get(name)
        if got:
            return (got[0], got[1])
    except Exception:
        pass
    return fallback


def chop_one(read_state, move, tap_fn, pos_fn, inv_fn, log=print, chops=14):
    """砍一棵树并捡走木头。返回拿到几个。"""
    st = read_state()
    t = nearest_tree(st)
    if not t:
        return 0, "附近没有树"
    before = (inv_fn() or {}).get("log") or 0
    r = move.walk_to(pos_fn, [t["x"], 0.0, t["z"]], arrive_dist=0.9, max_steps=26)
    if (r.get("dist") or 99) > 2.0:
        return 0, "走不到树 (dist=%s)" % r.get("dist")
    for _ in range(chops):
        try:
            import hud_locator as H
            tap_fn(*_btn("chop", H._screencap(), CHOP_BTN))
        except Exception:
            tap_fn(*CHOP_BTN)
        time.sleep(0.85)
    # 捡
    for _ in range(20):
        st = read_state()
        near = [x for x in (st.get("nearby") or [])
                if (x.get("prefab") or "") == "log" and x.get("dist", 99) < 2.5]
        if not near:
            break
        try:
            import hud_locator as H
            tap_fn(*_btn("interact", H._screencap(), INTERACT_BTN))
        except Exception:
            tap_fn(*INTERACT_BTN)
        time.sleep(0.9)
    after = (inv_fn() or {}).get("log") or 0
    return max(0, after - before), None


def collect(read_state, move, tap_fn, pos_fn, inv_fn, items_fn,
            trees=None, stacks=None, log=print):
    """砍到指定棵数或组数。"""
    target = STACK * stacks if stacks else None
    got_trees = 0
    while True:
        inv = inv_fn() or {}
        n = inv.get("log") or 0
        if target and n >= target:
            return {"ok": True, "log": n, "trees": got_trees, "reason": "达到目标"}
        if trees and got_trees >= trees:
            return {"ok": True, "log": n, "trees": got_trees, "reason": "达到棵数"}
        g, why = chop_one(read_state, move, tap_fn, pos_fn, inv_fn, log=log)
        if why:
            log("[wood] 停：%s" % why)
            return {"ok": False, "log": n, "trees": got_trees, "reason": why}
        got_trees += 1
        log("[wood] 第 %d 棵 +%d，共 %s 个" % (got_trees, g, inv_fn().get("log")))


def main():
    import actions as A
    import gamestate_fast as GS
    import move_skill as MS
    import safeguard
    ap = argparse.ArgumentParser()
    ap.add_argument("--trees", type=int, default=1)
    ap.add_argument("--stacks", type=int, default=0)
    a = ap.parse_args()
    read_state = lambda: _state(GS)
    pos_fn = lambda: (GS.read_states(allow_discover=False) or {}).get("position")
    inv_fn = lambda: (GS.read_states(allow_discover=False, inventory=True) or {}).get("inventory")
    items_fn = lambda: (GS.read_states(allow_discover=False, inventory=True) or {}).get("inventory_items")
    move = MS.MoveSkill(A.Coords(), swipe_fn=A.swipe)

    def guard():
        try:
            safeguard.attach(read_state, A.tap, log=print)
        except Exception:
            pass

    guard()
    r = collect(read_state, move, A.tap, pos_fn, inv_fn, items_fn,
                trees=a.trees or None, stacks=a.stacks or None, log=print)
    print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
