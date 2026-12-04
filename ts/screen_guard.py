"""动作前护栏：确认屏幕没被未知面板盖住。

踩过的坑（2026-12-01 两次）：
  角色站在「损坏立柱」/「老旧衣柜」旁边按了 interact，弹出「修复建筑」面板，
  里面有个要花 300+10 或 1000+20+1 的「修复」按钮；而且弹窗期间摇杆输入全被吞，
  表现成"走路原地不动"，很容易被误判成摇杆标定坏了。

所以任何**会作用到世界的按钮**（互动/砍伐/攻击）按之前，先确认世界顶栏可见。
判据复用 hud_locator.detect_world_hud（activity/guide 图标任一 ≥ 0.52）。
"""
import time

PANEL_CLOSE = (2207, 57)      # 已验证的面板红 X；只在有面板时点一次


def screen_state():
    """True=干净(在世界) / False=被盖住 / None=判不了。"""
    try:
        from hud_locator import HudLocator
        v = HudLocator().detect_world_hud().get("in_world")
        return None if v is None else bool(v)
    except Exception:
        return None


def ensure_clean(tap_fn=None, rounds=1, pause=1.2):
    """动手前确认屏幕干净；被盖住就点一次红 X 再判。

    返回 (ok, state)：ok=True 表示可以动作；ok=False 表示别动。
    """
    st = screen_state()
    if st is not False:
        return True, st          # 干净，或判不了（不因为识图失败卡死）
    if tap_fn is not None:
        for _ in range(rounds):
            tap_fn(*PANEL_CLOSE)
            time.sleep(pause)
            st = screen_state()
            if st is not False:
                return True, st
    return False, st

# 面板右上角红 X 的扫描区（不同面板 X 略有差别：指南 (2210,64)、通用 (2207,57)）
# 实测不同面板的红 X 位置差异很大：通用(2207,57)、指南(2210,64)、
# 修复建筑(1860,130)、探险启程(1870,130) → 扫描区必须放宽到接近整条顶边
PANEL_X_ROI = (1450, 15, 2400, 220)


def find_panel_x(img, roi=PANEL_X_ROI, min_px=150):
    import numpy as np
    a = np.asarray(img).astype(int)
    x0, y0, x1, y1 = roi
    sub = a[y0:y1, x0:x1]
    r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    m = (r > 140) & (g < 100) & (b < 100)
    if int(m.sum()) < min_px:
        return None
    ys, xs = np.nonzero(m)
    # **要求是一团紧凑的圆点**：红 X 图标约 40~70 px。
    # 之前只按像素总数判，会把小地图红标记、指南红点等当成面板，导致反复误点。
    w = int(xs.max() - xs.min() + 1)
    h = int(ys.max() - ys.min() + 1)
    if w > 110 or h > 110 or w < 12 or h < 12:
        return None
    density = int(m.sum()) / float(w * h)
    if density < 0.12:
        return None
    return (x0 + int(xs.mean()), y0 + int(ys.mean()))


def ensure_no_panel(tap_fn=None, grab_fn=None, rounds=2, pause=1.4, log=print):
    """**走路前必须调用**：有面板就关掉。

    血泪教训（2026-12-02）：指南面板开着时，滑摇杆 4 次坐标纹丝不动；
    关掉后滑一次就走 2.4 格。之前好几轮把"走路不动"误判成摇杆标定/绕障问题。
    返回 (ok, state)：ok=True 表示现在可以动。
    """
    if grab_fn is None:
        def grab_fn():
            import hud_locator as H
            return H._screencap()
    for i in range(rounds + 1):
        img = grab_fn()
        pos = find_panel_x(img)
        if not pos:
            return True, None
        if i >= rounds or tap_fn is None:
            return False, pos
        log("[guard] 有面板，先关 (%d,%d)" % pos)
        tap_fn(*pos)
        import time as _t
        _t.sleep(pause)
    return True, None
