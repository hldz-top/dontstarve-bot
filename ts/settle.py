"""进世界后的弹层清理：活动通知 / 广告 / 公告 / 签到。

判据只有一条：**世界顶栏图标簇（activity/guide/reward）可见 = 屏幕干净**。
这条判据是从 hud_locator 复用的，不额外引入新模板。

为什么不能"判定失败就随便点"：
  这些弹层上常见首充、礼包、限时折扣按钮，位置往往就在屏幕正中偏下。
  盲点一下的代价不是浪费一次动作，而是可能产生真实扣费。
  所以顺序是 **先等 → 再点候选 → 还不行就停手存帧**，
  宁可卡住让主人看一眼，也不猜。

候选用完还判不干净时返回 ok=False，loop 会把它当成"不在世界"一律空转，
并把那一帧存到 frames/ 便于事后补一条真实坐标。
"""
import argparse, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRAME_DIR = os.path.join(ROOT, "frames")

# 按可能性排序，逐个试；每点一次都重新判一次，判干净立刻停。
# panel_close  = 已验证的红 X（2207,57）
# panel_close_inset = 教学面板那种内缩版 X（2046,114）
CLOSE_CANDIDATES = ("panel_close", "panel_close_inset")


def _grab_and_detect():
    """抓一帧 + 判屏幕是否干净。返回 (result, frame_array|None)。

    **判据用"右上有红 X"而不是 HUD 模板**：
    夜间顶栏太暗，detect_world_hud 会返回 False，被误判成"被弹层盖住"，
    于是去点关闭键——实测夜里就这样误触过（settle 日志：弹层清不掉）。
    红 X 判据不受明暗影响，白天夜里都稳。
    """
    try:
        import hud_locator as H
    except Exception as e:
        return {"in_world": None, "scores": {}, "err": "import:%s" % type(e).__name__}, None
    arr = None
    try:
        arr = H._screencap()
    except Exception as e:
        return {"in_world": None, "scores": {}, "err": type(e).__name__}, None
    try:
        import screen_guard as SG
        if SG.find_panel_x(arr):
            return {"in_world": False, "scores": {}, "why": "有面板"}, arr
        return {"in_world": True, "scores": {}}, arr
    except Exception as e:
        return {"in_world": None, "scores": {}, "err": type(e).__name__}, arr


def save_frame(arr, tag="popup"):
    """存一帧到 frames/，返回路径。存不下来就返回 None，不抛。"""
    if arr is None:
        return None
    try:
        import hud_locator as H
        if H.Image is None:
            return None
        os.makedirs(FRAME_DIR, exist_ok=True)
        fp = os.path.join(FRAME_DIR, "%s-%d.png" % (tag, int(time.time())))
        H.Image.fromarray(arr).save(fp)
        return fp
    except Exception:
        return None


def probe():
    """只判不点。给 --probe 用。"""
    r, _ = _grab_and_detect()
    return r


def settle(coords, tap_fn, rounds=None, wait_polls=(0.0, 1.6, 1.6, 1.6),
           pause=1.4, save_dir=None, log=None):
    """清弹层。返回 dict：{ok, phase, taps, shot, reason}

    ok=True   屏幕干净（顶栏可见），可以开始动作
    ok=False  有东西盖着且关不掉 —— 调用方必须停手，不许带着它盲点
    ok=None   判不了（模板没加载 / 抓屏失败）—— 调用方按"不确定"降级到内存判据

    wait_polls：先纯等世界渲染，**不点**。刚 Enter_Game 时黑屏/加载中，
                顶栏还没出来是正常的，这时候点关闭纯属瞎点。
    """
    log = log or (lambda *a: None)
    shots = []
    taps = []

    # ---- 阶段 1：等渲染（只判）。加载中的黑屏不是弹层。----
    last = None
    for i, d in enumerate(wait_polls):
        if d:
            time.sleep(d)
        r, arr = _grab_and_detect()
        last = r
        if r.get("in_world") is True:
            return {"ok": True, "phase": "clean", "taps": taps, "shot": None,
                    "scores": r.get("scores")}
        if r.get("in_world") is None:
            # 判不了就别装懂，交回调用方按不确定处理
            return {"ok": None, "phase": "unknown", "taps": taps,
                    "shot": save_frame(arr, "settle-unknown"),
                    "reason": r.get("err") or "无法判定"}
    # 到这里：内存说在世界，顶栏却一直不可见 → 认定有东西盖着

    # ---- 阶段 2：按候选点关闭，每点一次重判 ----
    cands = [k for k in CLOSE_CANDIDATES if _known(coords, k)]
    if rounds:
        cands = cands[:rounds]
    if not cands:
        return {"ok": False, "phase": "no-candidate", "taps": taps,
                "shot": save_frame(arr, "popup-unknown"),
                "reason": "顶栏被盖住，但没有可用关闭坐标", "scores": last.get("scores")}

    for key in cands:
        tap_fn(key)
        taps.append(key)
        log("[settle] 点了 %s，重判" % key)
        time.sleep(pause)
        r, arr = _grab_and_detect()
        last = r
        if r.get("in_world") is True:
            return {"ok": True, "phase": "closed", "taps": taps, "shot": None,
                    "scores": r.get("scores")}
        if r.get("in_world") is None:
            return {"ok": None, "phase": "unknown", "taps": taps,
                    "shot": save_frame(arr, "settle-unknown"), "reason": r.get("err")}

    # ---- 阶段 3：关不掉就停手，存帧让人看 ----
    fp = save_frame(arr, "popup-unclosed")
    return {"ok": False, "phase": "still-covered", "taps": taps, "shot": fp,
            "reason": "顶栏仍被遮挡，候选关闭键无效（帧已存，需补真实坐标）",
            "scores": last.get("scores") if last else {}}


def _known(coords, key):
    """坐标存在且已验证才算可用。未验证的坐标盲点是明确禁止的。"""
    try:
        return coords.status(key) == "ok"
    except Exception:
        return False


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="只判不点")
    ap.add_argument("--run", action="store_true", help="真点关闭（进世界后手动用）")
    ap.add_argument("--frame", help="离线判一张图（校准用，不碰设备）")
    ap.add_argument("--max-taps", type=int, default=2)
    args = ap.parse_args(argv)

    if args.frame:
        import numpy as np
        import hud_locator as H
        arr = np.asarray(H.Image.open(args.frame).convert("RGB"))
        print(H.HudLocator().detect_world_hud(img=arr))
        return 0

    if args.probe:
        r = probe()
        print({"detect": r, "clean": r.get("in_world") is True})
        return 0 if r.get("in_world") is not None else 2

    if args.run:
        import actions as A
        coords = A.Coords()
        r = settle(coords, lambda k: A.tap(*coords.get(k)),
                   rounds=args.max_taps, log=print)
        print(r)
        return 0 if r.get("ok") else 1

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
