"""动作按钮动态定位：按颜色找圆块，不依赖固定坐标。

背景（2026-12-01 实测）：同一会话内「砍伐」出现在过 (1892,655) 和 (1875,670)，
「互动」出现过 (1935,835) 之后整个消失（范围内无可交互物时按钮不显示），
还插进来过「升级仓库」。硬编码坐标会打空，甚至变成"走路"。

三个键颜色区分明显：砍伐偏黄、攻击偏红、互动偏绿。这里在右下角区域找
对应颜色的最密集窗口（近似 blob），返回质心。
"""
import os

import numpy as np

# 只在右下角找，避开地面/树木
ROI = (1700, 520, 2400, 1010)
WIN = 96

# 颜色判据（在 max>120 且饱和度足够的前提下再分色）
MASKS = {
    "chop":   lambda r, g, b: (r > b + 55) & (g > b + 35) & (abs(r - g) < 70),
    "attack": lambda r, g, b: (r > g + 45) & (r > b + 45),
    "interact": lambda r, g, b: (g > r + 18) & (g > b + 18),
}


def _window_sums(mask, win=WIN):
    m = mask.astype(np.int32)
    ii = m.cumsum(0).cumsum(1)
    ii = np.pad(ii, ((1, 0), (1, 0)))
    H, W = m.shape
    if H < win or W < win:
        return None
    sums = ii[win:, win:] - ii[:-win, win:] - ii[win:, :-win] + ii[:-win, :-win]
    return sums


def locate(img, min_pixels=400):
    """img: (H,W,3) uint8。返回 {name: (x,y,pixels)}，找得到才有键。"""
    arr = np.asarray(img)
    x0, y0, x1, y1 = ROI
    sub = arr[y0:y1, x0:x1].astype(np.int32)
    r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    mx = sub.max(axis=2)
    mn = sub.min(axis=2)
    sat = (mx - mn) / np.maximum(mx, 1)
    strong = (mx > 120) & (sat > 0.42)
    out = {}
    for name, fn in MASKS.items():
        m = strong & fn(r, g, b)
        sums = _window_sums(m)
        if sums is None:
            continue
        k = int(np.argmax(sums))
        iy, ix = np.unravel_index(k, sums.shape)
        best = int(sums[iy, ix])
        if best < min_pixels:
            continue
        win = m[iy:iy + WIN, ix:ix + WIN]
        ys, xs = np.nonzero(win)
        if len(xs) == 0:
            continue
        cx = x0 + ix + int(xs.mean())
        cy = y0 + iy + int(ys.mean())
        out[name] = (cx, cy, best)
    return out


def grab_and_locate(min_pixels=400):
    """抓一帧并定位。返回 (positions, frame)。"""
    import hud_locator as H
    arr = H._screencap()
    return locate(arr, min_pixels=min_pixels), arr


def main():
    import sys
    pos, arr = grab_and_locate()
    print(pos)
    return 0


if __name__ == "__main__":
    sys.exit(main())

# ---- 模板定位（更准，优先用这个）----
TPL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "hud")
TPL_NAMES = {"chop": "btn_chop", "interact": "btn_interact", "attack": "btn_attack",
             "plant_ok": "btn_plant_ok", "plant_cancel": "btn_plant_cancel"}
SEARCH_ROI = (1600, 480, 2400, 1010)


def locate_tpl(img, names=None, thr=0.55, roi=None):
    """用 ZNCC 在右下角找按钮。实测「砍伐」在不同帧都稳定落在同一点（得分 0.70~1.0），
    比目测坐标可靠。找不到就不返回该键——调用方据此判断"这个动作现在不可用"。"""
    import hud_locator as H
    g = H._gray(np.asarray(img))
    x0, y0, x1, y1 = roi or SEARCH_ROI
    band = g[y0:y1, x0:x1]
    out = {}
    for key, base in TPL_NAMES.items():
        if names and key not in names:
            continue
        fp = os.path.join(TPL_DIR, base + ".png")
        if not os.path.exists(fp):
            continue
        t = H._gray(np.asarray(H.Image.open(fp).convert("RGB")))
        s, ys, xs = H.zncc_map(band, t)
        if s is None:
            continue
        k = int(np.argmax(s))
        iy, ix = np.unravel_index(k, s.shape)
        sc = float(s[iy, ix])
        if sc >= thr:
            out[key] = (int(x0 + ix + t.shape[1] // 2), int(y0 + iy + t.shape[0] // 2), round(sc, 3))
    return out


def tap_button(key, tap_fn=None, img=None, thr=0.55, roi=None):
    """定位并点击某个动作键。找不到返回 (False, reason)。"""
    import hud_locator as H
    if img is None:
        img = H._screencap()
    found = locate_tpl(img, names=[key], thr=thr, roi=roi)
    hit = found.get(key)
    if not hit:
        return False, "没找到 %s 按钮（当前不可用或模板不匹配）" % key
    x, y, sc = hit
    (tap_fn or _default_tap)(x, y)
    return True, {"key": key, "x": x, "y": y, "score": sc}


def _default_tap(x, y):
    import actions as A
    A.tap(x, y)

# 配方详情面板里的「建造」按钮：位置随材料行数浮动（实测花环在 660，鹤嘴锄在 555），
# 所以按颜色在右半边找亮黄圆角块，不要写死坐标。
BUILD_ROI = (1380, 430, 2000, 790)


def find_build_button(img, roi=BUILD_ROI, min_px=2000):
    """在配方详情面板区域找亮黄色的『建造』按钮，返回 (x, y, 像素数) 或 None。"""
    import numpy as np
    a = np.asarray(img).astype(int)
    x0, y0, x1, y1 = roi
    sub = a[y0:y1, x0:x1]
    r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    m = (r > 185) & (g > 150) & (b < 165) & (r - b > 45)
    n = int(m.sum())
    if n < min_px:
        return None
    ys, xs = np.nonzero(m)
    return (x0 + int(xs.mean()), y0 + int(ys.mean()), n)
