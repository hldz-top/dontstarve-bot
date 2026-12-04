"""修建筑涨繁荣度。

游戏原文（攻略面板 →「繁荣度达到 1000/3000」→ 前往）：
  获取繁荣度的主要方法：
  1. 修复家园中的破损建筑，如"损坏的立柱""老旧的衣柜"等；
  2. 在家园中建造功能建筑或部分沙盒建筑也能获得繁荣度，可在配方查看详情；
  3. 建造家园装饰品可以获得大量繁荣度（蓝图来自奇珍货栈/交易行/沙盒探索）。

实测：种树不计入繁荣度（种了 3 棵仍是 1000/3000）。
家园里的破损建筑 prefab 命名有规律：`*_ruins`、`broken_*`。

安全约束：
  修复要花材料，且可能弹出面板。按之前踩过的坑，**任何面板出现都先用红X关掉**，
  绝不盲点面板里的按钮——除非明确要修且已确认按钮是「修复」。
"""
import argparse, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

RUIN_HINTS = ("ruins", "broken")


def find_ruins(nearby, cls_filter=("UnitHome", "UnitItem")):
    """从 nearby 里挑出破损建筑，按距离排序。"""
    out = []
    for r in nearby or []:
        pf = r.get("prefab") or ""
        if not any(h in pf for h in RUIN_HINTS):
            continue
        if cls_filter and r.get("cls") not in cls_filter:
            continue
        out.append(r)
    out.sort(key=lambda r: r.get("dist", 1e9))
    return out


def repair_flow(read_state, move, tap_fn, grab_fn, log=print, max_ruins=3):
    """走到最近的破损建筑 → 按互动 → 报告弹窗内容（不盲点确认键）。"""
    import buttons as BTN
    import nightwatch as N
    import screen_guard as SG
    # 走路前必须先确认没有面板盖着（否则滑摇杆完全无效）
    okc, why = SG.ensure_no_panel(tap_fn=tap_fn, grab_fn=grab_fn, log=log)
    if not okc:
        return {"ok": False, "reason": "面板关不掉，无法移动: %s" % (why,)}
    st = read_state()
    ruins = find_ruins(st.get("nearby"))
    if not ruins:
        return {"ok": False, "reason": "附近没有破损建筑"}
    for r in ruins[:max_ruins]:
        log("[prosper] 目标 %s dist=%.1f" % (r.get("prefab"), r.get("dist", -1)))
        res = move.walk_to(lambda: (read_state().get("position")),
                           [r["x"], 0.0, r["z"]], arrive_dist=1.2, max_steps=14)
        if not res.get("ok"):
            log("[prosper] 走不到，跳下一个")
            continue
        time.sleep(0.3)
        ok, info = BTN.tap_button("interact", tap_fn=tap_fn, img=grab_fn())
        if not ok:
            log("[prosper] 互动键不可用：%s" % info)
            continue
        time.sleep(2.2)
        img = grab_fn()
        if not N.panel_open(img):
            log("[prosper] 按了互动但没弹面板（可能不是可修对象）")
            continue
        # 面板开了：只报告，不盲点。确认键要人工确认后再做成技能。
        return {"ok": True, "need_manual": True, "target": r.get("prefab"),
                "reason": "修复面板已打开，等待确认按钮标定"}
    return {"ok": False, "reason": "没有可用的破损建筑"}


def main():
    import actions as A, gamestate_fast as GS, hud_locator as H, move_skill as MS
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="只列破损建筑")
    a = ap.parse_args()
    read_state = lambda: GS.read_states(allow_discover=False, units=True) or {}
    st = read_state()
    if not st.get("in_world"):
        print("不在世界"); return 2
    ruins = find_ruins(st.get("nearby"))
    print("破损建筑 %d 个：" % len(ruins))
    for r in ruins[:8]:
        print("   %-10s %-24s dist=%.1f" % (r.get("cls"), r.get("prefab"), r.get("dist", -1)))
    if a.list or not ruins:
        return 0
    move = MS.MoveSkill(A.Coords(), swipe_fn=A.swipe)
    print(repair_flow(read_state, move, A.tap, H._screencap))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
