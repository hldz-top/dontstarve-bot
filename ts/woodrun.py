"""DEPRECATED: 请改用 `python3 ts/loop.py --campaign wood_20_stacks` 与 ts/skill_pack.py 的 WoodcutSkill。

长时间砍木头：循环 选树→贴身→砍到倒下→捡，直到目标或时间到。
本文件保留，不再作为主路径。
"""
import argparse, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CHOP = "chop"
PICK_POS = [(1980, 845), (1935, 835), (1990, 860)]


def main():
    import actions as A, gamestate_fast as GS, move_skill as MS
    import buttons as BTN, hud_locator as H, safeguard
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--stacks", type=int, default=20)
    a = ap.parse_args()

    def st(): return GS.read_states(allow_discover=False, units=True) or {}
    def pos(): return (GS.read_states(allow_discover=False) or {}).get("position")
    def inv(): return (GS.read_states(allow_discover=False, inventory=True) or {}).get("inventory") or {}
    def tree(tid):
        for r in (st().get("nearby") or []):
            if r.get("id") == tid:
                return r
        return None

    move = MS.MoveSkill(A.Coords(), swipe_fn=A.swipe)
    target = 20 * a.stacks
    t0 = time.time()
    trees_done = 0
    try:
        safeguard.attach(lambda: st(), A.tap, log=print)
    except Exception:
        pass
    while time.time() - t0 < a.minutes * 60:
        if (inv().get("log") or 0) >= target:
            print("[run] 达到目标 %d" % target); break
        try:
            safeguard.attach(lambda: st(), A.tap, log=print)
        except Exception:
            pass
        s = st()
        ts = [r for r in (s.get("nearby") or []) if "evergreen" in (r.get("prefab") or "") and "stump" not in (r.get("prefab") or "")]
        ts.sort(key=lambda r: r.get("dist", 1e9))
        if not ts:
            print("[run] 附近没树，等 30s"); time.sleep(30); continue
        t = ts[0]
        r = move.walk_to(pos, [t["x"], 0.0, t["z"]], arrive_dist=0.9, max_steps=26)
        if (r.get("dist") or 99) > 2.0:
            print("[run] 走不到树 %.1f，等 10s" % (r.get("dist") or -1)); time.sleep(10); continue
        swings = 0
        for i in range(45):
            if tree(t["id"]) is None:
                break
            got = BTN.locate_tpl(H._screencap(), names=[CHOP], thr=0.4).get(CHOP)
            if not got:
                break
            A.tap(got[0], got[1]); time.sleep(0.85); swings += 1
        fallen = tree(t["id"]) is None
        # 捡木头
        picked = 0
        for _ in range(30):
            logs = [x for x in (st().get("nearby") or []) if (x.get("prefab") or "") == "log" and x.get("dist", 99) < 4.0]
            if not logs:
                break
            for p in PICK_POS:
                A.tap(*p); time.sleep(0.55)
            picked += 1
        trees_done += 1
        print("[run] 第%d棵 swings=%d 倒下=%s log=%s (%.0fs)" %
              (trees_done, swings, fallen, inv().get("log"), time.time() - t0), flush=True)
    print("[run] 结束 log=%s trees=%d" % (inv().get("log"), trees_done))


if __name__ == "__main__":
    raise SystemExit(main())
