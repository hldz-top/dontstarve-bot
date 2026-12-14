"""读游戏左上角的昼夜轮盘（不用亮度）。

轮盘结构（2026-12-03 实机放大确认，旧「12 点即当前时段」是错的）：
  背景扇区**固定不动**，中间指针在转：
    右半圆黄色   = 白天(day)
    左下/左中红褐 = 傍晚(dusk)
    左上深蓝     = 夜晚(night)
  指针是过圆心对称的粗黑双头针：
    箭头端（当前时间）= 黑框 + 0.50R~0.85R 米白实心
    尾端（+180°）    = 空心黑勾，没有米白填充
  最底部 155°..205° 有白色「1天/2天」文字，不能当成尖端。

角度：0° = 12 点正上，顺时针增大。
当前时段取指针两侧背景色；前瞻 +24° 若已是夜，提前约 20 秒报 dusk。
"""
import math

import numpy as np

# 轮盘大致区域（全分辨率 2400x1080 下的左上角），只在沙盒世界有
DIAL_ROI = (120, 20, 300, 190)
DIAL_CENTER = (226, 80)      # 圆心（实测标定，全分辨率 2400x1080）
DIAL_RADIUS = 60             # 半径（实测标定）

DAY = "day"
DUSK = "dusk"
NIGHT = "night"
UNKNOWN = "unknown"
IMMINENT_NIGHT = "imminent_night"
IMMINENT_DEG = 12.0
DAY_SECONDS = 480.0
# 顺时针 4° 找夜扇区。票面写到 180°，但白天指针（90°）到夜界 306° 有 216°，
# 验收要求这时 deg_to_night > 100，所以扫满一圈减一步，找不到才是 None。
_SCAN_DEG = 356

# 守夜前瞻：指针前方约 24° ≈ 20 秒。两侧 16° 躲开指针黑框。
_AHEAD_DEG = 24
_SIDE_DEG = 16


def _classify_rgb(r, g, b):
    """按**色相**判时段（不是按亮度）。

    实测教训（2026-12-02）：白天 (196,167,66) 和某个被遮挡的暗黄 (132,113,44)
    **色相一模一样**，只是亮度不同。按亮度判会把"暗黄"误判成夜晚。
    所以只要色相在黄色区间就判白天，亮度只用来兜底"真的很黑"的情况。
    """
    import colorsys
    mx = max(r, g, b)
    mn = min(r, g, b)
    if mx <= 0:
        return NIGHT
    h, sat, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    hdeg = h * 360.0
    # 1) 真的很黑 → 夜（(25,22,26) 这种中性极暗）
    if mx < 70:
        return NIGHT
    # 2) 灰暗无彩度 → 夜
    if sat * mx < 18:
        return NIGHT
    # 3) 黄系（40°~75°）→ 白天，无论亮暗
    if 38 <= hdeg <= 78:
        return DAY
    # 4) 红/橙红（<38° 或 >330°）→ 傍晚
    if hdeg < 38 or hdeg >= 330:
        return DUSK
    # 5) 蓝紫 → 夜
    if 170 <= hdeg <= 290:
        return NIGHT
    # 6) 兜底：暗就是夜
    return NIGHT if v < 0.35 else UNKNOWN


def _rgb(img):
    """统一成 HxWx3。RGBA 截图只留前 3 通道，避免 reshape(-1, 3) 崩。"""
    a = np.asarray(img)
    if a.ndim == 2:
        a = np.stack([a, a, a], axis=-1)
    elif a.ndim != 3 or a.shape[-1] < 3:
        return None
    return a[..., :3].astype(int)


# 轮盘底部印着白色「1天/2天」。指针在 12 点时，尾端 180° 会扫到这些白字。
_TEXT_LO = 155.0
_TEXT_HI = 205.0
_TEXT_CMP_LO = 160.0
_TEXT_CMP_HI = 200.0


def _norm_deg(deg):
    return float(deg) % 360.0


def _in_text_zone(deg):
    d = _norm_deg(deg)
    return _TEXT_LO <= d <= _TEXT_HI


def _noon_band(deg):
    d = _norm_deg(deg)
    return d >= 340.0 or d <= 20.0


def _text_band(deg):
    d = _norm_deg(deg)
    return _TEXT_CMP_LO <= d <= _TEXT_CMP_HI


def _counts_as_tip(r, g, b, ang, frac):
    """米白尖端。底部文字区只留内半环暖色，外缘和中性白字剔除。"""
    mx, mn = max(r, g, b), min(r, g, b)
    if mn < 120 or (mx - mn) > 55:
        return False
    if _in_text_zone(ang):
        # 外缘白字在 0.70R 以外。内半环里的「1天」也是中性白，不是暖米白尖端。
        if not (0.50 <= float(frac) <= 0.70):
            return False
        if (mx - mn) <= 18:
            return False
    return True


def _annulus_counts(a, cx, cy, radius, deg, r0, r1, half_w):
    """环带扇区里的黑框像素、米白尖端像素、采样总数。"""
    blacks = 0
    creams = 0
    tot = 0
    nrad = max(4, int((r1 - r0) * radius))
    nang = max(3, int(half_w * 2))
    for f in np.linspace(r0, r1, nrad):
        rad = float(radius) * float(f)
        frac = float(f)
        for da in np.linspace(-half_w, half_w, nang):
            ang = (float(deg) + float(da)) % 360.0
            th = math.radians(ang - 90.0)
            x = int(round(cx + rad * math.cos(th)))
            y = int(round(cy + rad * math.sin(th)))
            if y < 0 or x < 0 or y >= a.shape[0] or x >= a.shape[1]:
                continue
            r, g, b = int(a[y, x, 0]), int(a[y, x, 1]), int(a[y, x, 2])
            tot += 1
            mx = max(r, g, b)
            if mx < 48:
                blacks += 1
            if _counts_as_tip(r, g, b, ang, frac):
                creams += 1
    return blacks, creams, tot


def _inner_tip_score(a, cx, cy, radius, deg, spread=10):
    """正午对底部白字时，只比紧贴轴线的内环尖端。

    spread<=10，半径 0.42R..0.68R，不扫到 0.72R+ 的「1天/2天」外缘，
    也不要 ±26° 串进邻近扇区。内环实心米白 mn>=120 且 (mx-mn)<=55 即计分，
    不再要求 (mx-mn)>18。纯灰 (mx==mn) 是白字笔画，不是米白尖端。
    """
    R = float(radius)
    h, w = a.shape[:2]
    try:
        spread = min(10, abs(int(spread)))
    except (TypeError, ValueError):
        spread = 10
    n = 0
    for step in range(-spread, spread + 1, 2):
        ang = _norm_deg(float(deg) + step)
        for frac in np.linspace(0.42, 0.68, 8):
            for da in (-2.0, 0.0, 2.0):
                if abs(float(step) + da) > float(spread):
                    continue
                sample = _norm_deg(ang + da)
                th = math.radians(sample - 90.0)
                x = int(round(cx + R * float(frac) * math.cos(th)))
                y = int(round(cy + R * float(frac) * math.sin(th)))
                if y < 0 or x < 0 or y >= h or x >= w:
                    continue
                r, g, b = int(a[y, x, 0]), int(a[y, x, 1]), int(a[y, x, 2])
                mx, mn = max(r, g, b), min(r, g, b)
                chroma = mx - mn
                # 纯灰和 1..7 的白字抗锯齿不是米白。不再要求 (mx-mn)>18，
                # 色差 8..55 的实心尖端（含被旧过滤漏掉的淡米白）照计。
                if mn < 120 or chroma < 8 or chroma > 55:
                    continue
                n += 1
    return n


def _warm_near(a, cx, cy, radius, deg, spread=26):
    """邻域暖米白。12 点尖端有时偏到 340°，不能只看轴线正中。"""
    best = 0
    R = float(radius)
    h, w = a.shape[0], a.shape[1]
    for step in range(-spread, spread + 1, 2):
        ang = _norm_deg(float(deg) + step)
        if _in_text_zone(ang):
            r0, r1 = 0.50, 0.70
        else:
            r0, r1 = 0.50, 0.82
        n = 0
        for f in np.linspace(r0, r1, 7):
            for da in (-6.0, -3.0, 0.0, 3.0, 6.0):
                sample = _norm_deg(ang + da)
                th = math.radians(sample - 90.0)
                x = int(round(cx + R * float(f) * math.cos(th)))
                y = int(round(cy + R * float(f) * math.sin(th)))
                if y < 0 or x < 0 or y >= h or x >= w:
                    continue
                r, g, b = int(a[y, x, 0]), int(a[y, x, 1]), int(a[y, x, 2])
                if _counts_as_tip(r, g, b, sample, float(f)):
                    n += 1
        if n > best:
            best = n
    return best


def _arrowhead_deg(a, cx, cy, radius):
    """白字把轴线偷走时，用远离白字的实心黑箭头兜底。"""
    R = float(radius)
    h, w = a.shape[:2]
    raw = [0] * 180
    for i, deg in enumerate(range(0, 360, 2)):
        if _in_text_zone(deg):
            continue
        n = 0
        th = math.radians(float(deg) - 90.0)
        cos_t, sin_t = math.cos(th), math.sin(th)
        for f in (0.48, 0.55, 0.62, 0.70, 0.76):
            x = int(round(cx + R * f * cos_t))
            y = int(round(cy + R * f * sin_t))
            if y < 2 or x < 2 or y >= h - 2 or x >= w - 2:
                continue
            r, g, b = int(a[y, x, 0]), int(a[y, x, 1]), int(a[y, x, 2])
            if max(r, g, b) >= 42:
                continue
            patch = a[y - 3:y + 4, x - 3:x + 4]
            pmx = patch.max(axis=2)
            pmn = patch.min(axis=2)
            if ((pmx >= 170) & ((pmx - pmn) <= 25)).any():
                continue
            n += 1
        raw[i] = n
    smooth = [
        raw[i] + raw[(i - 1) % 180] + raw[(i + 1) % 180]
        for i in range(180)
    ]
    peak = max(range(180), key=lambda i: smooth[i])
    if smooth[peak] < 6:
        return None
    opp = smooth[(peak + 90) % 180]
    if smooth[peak] < opp + 3:
        return None
    return float(peak * 2)


def has_dial(img, center=DIAL_CENTER, radius=DIAL_RADIUS):
    """判断左上角**真的有轮盘**。

    教训（2026-12-02）：家园里没有轮盘，但固定坐标采样会读到背景草地色
    （返回 'dusk (74,54,33)' 这种假结果）。所以必须先验证轮盘存在：
    轮盘 = 一圈**饱和且色相分散**的扇区；背景 / 头像 / 空场景都达不到这个条件。
    """
    a = _rgb(img)
    if a is None:
        return False
    if a.shape[0] < center[1] + radius or a.shape[1] < center[0] + radius:
        return False
    buckets = set()
    sat_cnt = 0
    tot = 0
    for deg in range(0, 360, 15):
        th = math.radians(deg - 90)
        for f in (0.72, 0.88):
            x = int(center[0] + radius * f * math.cos(th))
            y = int(center[1] + radius * f * math.sin(th))
            patch = a[max(0, y - 2):y + 3, max(0, x - 2):x + 3]
            if patch.size == 0:
                continue
            r, g, b = [int(v) for v in patch.reshape(-1, 3).mean(axis=0)]
            tot += 1
            mx, mn = max(r, g, b), min(r, g, b)
            if mx <= 0:
                continue
            sat = (mx - mn) / float(mx)
            if sat < 0.30 or mx < 60:
                continue
            sat_cnt += 1
            import colorsys
            h = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)[0] * 360
            if 38 <= h <= 78:
                buckets.add("y")
            elif h < 38 or h >= 330:
                buckets.add("r")
            elif 170 <= h <= 290:
                buckets.add("b")
            else:
                buckets.add("o")
    # 要求：足够多的饱和点 + 至少两种色相族（轮盘一定是多彩的）
    return (tot > 0) and (sat_cnt >= tot * 0.35) and (len(buckets) >= 2)


def dial_color(img, center=DIAL_CENTER, radius=DIAL_RADIUS):
    """取轮盘 12 点方向环上的颜色。

    没有画指针的合成单测仍走这条。实机饼图是固定的，12 点不是当前时段，
    phase() 只在定位不到指针时才回退到这里。
    """
    cx, cy = center
    a = _rgb(img)
    if a is None:
        return None
    best, best_sat = None, -1
    for f in (0.55, 0.70, 0.85):
        y = int(cy - radius * f)
        x = int(cx)
        patch = a[max(0, y - 3):y + 4, max(0, x - 3):x + 4]
        if patch.size == 0:
            continue
        col = patch.reshape(-1, 3).mean(axis=0)
        sat = float(max(col) - min(col))
        if sat > best_sat:
            best, best_sat = (int(col[0]), int(col[1]), int(col[2])), sat
    return best


def _text_occluded_tip(a, cx, cy, radius, cands):
    """正上无遮挡、正下被「N天」盖住时，看上方有没有米白箭头。

    几何（实机图）：对称黑框把 `_noon_band` 和 `_text_band` 连起来时，
    正上方永远没有文字。`w_top>=6` 或 `inner_top>=4` 才是真箭头在上
    （破晓 352°）。否则上方是空心黑尾，真箭头在下方文字里，直接返回
    `bot_end`，不许打平后退回 `_arrowhead_deg` 把初黄昏翻成夜。
    只采纳对称性最高的那根轴。
    """
    if not cands:
        return None
    best_sym = cands[0][0]
    picks = []
    for sym, deg, _c0, _c1, w0, w1 in cands:
        if sym < best_sym - 1e-12:
            break
        end0 = float(deg) % 360.0
        end1 = float((deg + 180) % 360)
        if _noon_band(end0) and _text_band(end1):
            top_end, bot_end, w_top = end0, end1, w0
        elif _noon_band(end1) and _text_band(end0):
            top_end, bot_end, w_top = end1, end0, w1
        else:
            return None
        inner_top = _inner_tip_score(a, cx, cy, radius, top_end)
        if w_top >= 6 or inner_top >= 4:
            picks.append((1, int(w_top) + int(inner_top), float(top_end)))
        else:
            picks.append((0, 0, float(bot_end)))
    if not picks:
        return None
    picks.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return float(picks[0][2])


def pointer_angle(img, center=DIAL_CENTER, radius=DIAL_RADIUS):
    """箭头方向，0°=12 点顺时针。没有轮盘或定位不到指针时返回 None。

    先找过圆心的对称黑框轴线（尾端也是黑的，底部白字不是），
    再比两端米白尖端。黑边比米白中线偏几度，±4° 对不上时放宽到 ±10°。
    """
    a = _rgb(img)
    if a is None or not has_dial(a, center, radius):
        return None
    cx, cy = int(center[0]), int(center[1])
    R = float(radius)
    rows = []
    for deg in range(0, 180, 2):
        b0, _c0, n0 = _annulus_counts(a, cx, cy, R, deg, 0.48, 0.84, 5)
        b1, _c1, n1 = _annulus_counts(a, cx, cy, R, (deg + 180) % 360, 0.48, 0.84, 5)
        _b, t0, _n = _annulus_counts(a, cx, cy, R, deg, 0.52, 0.82, 4)
        _b, t1, _n = _annulus_counts(a, cx, cy, R, (deg + 180) % 360, 0.52, 0.82, 4)
        _b, w0, _n = _annulus_counts(a, cx, cy, R, deg, 0.52, 0.82, 10)
        _b, w1, _n = _annulus_counts(a, cx, cy, R, (deg + 180) % 360, 0.52, 0.82, 10)
        sym = min(b0 / float(n0 or 1), b1 / float(n1 or 1))
        rows.append((sym, deg, t0, t1, w0, w1))
    if not rows:
        return None
    rows.sort(key=lambda r: r[0], reverse=True)
    best = rows[0][0]
    if best < 0.18:
        return None
    cands = [r for r in rows if r[0] >= best * 0.72 and r[0] >= 0.18]
    # 正上无遮挡区对正下「N天」时，高对称轴直接定方向。
    # 低 sym 偏轴即使米白差更大，也不许把 166°/346° 挤掉再退回 _arrowhead_deg。
    covered = _text_occluded_tip(a, cx, cy, R, cands)
    if covered is not None:
        return covered
    resolved = []
    for sym, deg, c0, c1, w0, w1 in cands:
        end0 = float(deg) % 360.0
        end1 = float((deg + 180) % 360)
        use0, use1 = c0, c1
        if use0 == use1 or max(use0, use1) < 3:
            use0, use1 = w0, w1
        # 12 点对底部白字。指针穿过 160°..200° 时窄扫描可能只差 2 vs 0，
        # 只在打平时看内环会把下午尖端翻成夜。打平、一边几乎没米白（≤2）、
        # 或差值 ≤6 时用内环尖端拆。原计数已经一边倒（差 > 6）且内环同向时
        # 保留原差值，避免 fresh-sandbox-day1 的 352° 被邻近轴拖走。
        if (_noon_band(end0) and _text_band(end1)) or (_noon_band(end1) and _text_band(end0)):
            if use0 == use1 or min(use0, use1) <= 2 or abs(use0 - use1) <= 6:
                s0 = _inner_tip_score(a, cx, cy, R, end0)
                s1 = _inner_tip_score(a, cx, cy, R, end1)
                if max(s0, s1) >= 3 and s0 != s1:
                    if not (abs(use0 - use1) > 6 and (s0 > s1) == (use0 > use1)):
                        use0, use1 = s0, s1
        resolved.append((abs(use0 - use1), sym, end0, end1, use0, use1))
    resolved.sort(key=lambda r: (r[0], r[1]), reverse=True)
    _diff, _sym, end0, end1, use0, use1 = resolved[0]
    if use0 == use1:
        if _text_band(end0) or _text_band(end1):
            return _arrowhead_deg(a, cx, cy, R)
        return None
    if use0 > use1:
        return float(end0)
    return float(end1)


def _close_x_patch(img, xf, yf, half=28):
    """按归一化中心抠出关闭叉检测窗，并做尺寸/缩放/越界保护。空块返回 None。"""
    a = _rgb(img)
    if a is None:
        return None
    h, w = a.shape[:2]
    if h < 8 or w < 8:
        return None
    try:
        scale = float(h) / 1080.0
        rad = max(1, int(round(float(half) * scale)))
        cx = int(w * float(xf))
        cy = int(h * float(yf))
    except (TypeError, ValueError):
        return None
    if scale <= 0:
        return None
    x0 = max(0, cx - rad)
    y0 = max(0, cy - rad)
    x1 = min(w, cx + rad + 1)
    y1 = min(h, cy + rad + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    return a[y0:y1, x0:x1]


def has_red_close_x(img, xf=0.9187, yf=0.0509, half=28, thresh=0.12):
    """右上角红叉还在不在。面板开着约 0.35，世界画面是 0。没有红叉不许点关闭。"""
    try:
        limit = float(thresh)
    except (TypeError, ValueError):
        return False
    patch = _close_x_patch(img, xf, yf, half)
    if patch is None:
        return False
    r = patch[..., 0]
    g = patch[..., 1]
    b = patch[..., 2]
    red = (r >= 150) & ((r - g) >= 55) & ((r - b) >= 55)
    tot = int(red.size)
    if tot <= 0:
        return False
    return bool(float(red.sum()) / float(tot) >= limit)


# 04:00 每日签到弹窗《探险启程》的红叉内缩在 (1875,132)，不是 panel_close(2207,57)。
# 2026-12-10 实机点验关闭；窗口与 panel_close 一致。
DAILY_POPUP_CLOSE_XF = 0.78125
DAILY_POPUP_CLOSE_YF = 0.122222
# 04:00《开服公告》弹窗盖在《探险启程》之上，红叉在 (1970,142)。
# 2026-12-15 实机点验关闭，关后露出底层《探险启程》。窗口与 panel_close 一致。
ANNOUNCEMENT_POPUP_CLOSE_XF = 0.820833
ANNOUNCEMENT_POPUP_CLOSE_YF = 0.131481
# Run #13 Cycle 45–50：秋天桦树的红橙树冠恰好压在 (1875,132) 上，用 panel_close
# 那套宽松红阈值 (r>=150, r-g/r-b>=55) 会假阳性，R2 连点 5 轮空气触发 STALLED 止损。
# 秋桦典型是 (165~185, 95~115, 45~65)，所以这里只认鲜红：g/b 双 ≤90 且色差 ≥85。
# 该色域与真机《探险启程》红叉（鲜红实心叉）匹配，同时 100% 拒绝红橙树冠。
# 开服公告红叉实机 2400x1080 鲜红占比 0.2444 >= 0.14，干净家园活跃红点仅 0.0689。
DAILY_POPUP_X_R_MIN = 165
DAILY_POPUP_X_GB_MAX = 90
DAILY_POPUP_X_DIFF_MIN = 85
DAILY_POPUP_X_THRESH = 0.14


def _has_bright_red_close_x(img, xf, yf):
    """在归一化 (xf, yf) 窗口内识别严格鲜红叉。裁剪/缩放保护同 has_red_close_x。"""
    patch = _close_x_patch(img, xf, yf, 28)
    if patch is None:
        return False
    r = patch[..., 0]
    g = patch[..., 1]
    b = patch[..., 2]
    # _rgb 已经 astype(int)，减法不会 uint8 下溢。
    bright_red = (
        (r >= DAILY_POPUP_X_R_MIN)
        & (g <= DAILY_POPUP_X_GB_MAX)
        & (b <= DAILY_POPUP_X_GB_MAX)
        & ((r - g) >= DAILY_POPUP_X_DIFF_MIN)
        & ((r - b) >= DAILY_POPUP_X_DIFF_MIN)
    )
    tot = int(bright_red.size)
    if tot <= 0:
        return False
    return bool(float(bright_red.sum()) / float(tot) >= DAILY_POPUP_X_THRESH)


def has_daily_popup_close_x(img):
    """04:00 每日签到弹窗《探险启程》右上红叉在不在。

    这颗叉比普通面板红叉内缩约 330px，panel_close 那一下点不到它。
    只在真的看到鲜红叉时才允许点 popup_daily_close，不靠固定坐标盲点。
    裁剪/缩放保护与 has_red_close_x 共用，但不复用它的宽松红阈值。
    """
    return _has_bright_red_close_x(img, DAILY_POPUP_CLOSE_XF, DAILY_POPUP_CLOSE_YF)


def has_announcement_popup_close_x(img):
    """04:00《开服公告》弹窗右上红叉在不在。

    公告盖在《探险启程》之上，红叉在 (1970,142)，离 panel_close 和签到叉都很远。
    复用严格鲜红阈值，避免家园红点/秋桦树冠假阳性；只在真看到鲜红叉时返回 True。
    """
    return _has_bright_red_close_x(
        img, ANNOUNCEMENT_POPUP_CLOSE_XF, ANNOUNCEMENT_POPUP_CLOSE_YF,
    )


# 背包面板的关闭叉不是红的：右上角是米白叉，配一条深棕顶栏。真机 2400x1080
# 实测：背包开着时白叉区米白占比 0.1210、顶栏深棕占比 1.0000；世界画面
# （含右上小地图）白叉区 0.0000、顶栏深棕只到 0.17~0.34。所以两项必须同时成立。
_BAG_X_REGION = (0.035, 0.095, 0.905, 0.942)
_BAG_BAR_REGION = (0.025, 0.105, 0.765, 0.885)
_BAG_X_CREAM = 0.06
_BAG_BAR_BROWN = 0.70


def _frac_patch(a, y0f, y1f, x0f, x1f):
    """按归一化比例切块，空块返回 None。"""
    h, w = a.shape[:2]
    y0, y1 = max(0, int(h * float(y0f))), min(h, int(h * float(y1f)))
    x0, x1 = max(0, int(w * float(x0f))), min(w, int(w * float(x1f)))
    if y1 <= y0 or x1 <= x0:
        return None
    return a[y0:y1, x0:x1]


def has_bag_close_x(img):
    """背包面板「深棕顶栏 + 右上米白叉」在不在。两项同时成立才算。"""
    a = _rgb(img)
    if a is None:
        return False
    h, w = a.shape[:2]
    if h < 8 or w < 8:
        return False
    xp = _frac_patch(a, *_BAG_X_REGION)
    bp = _frac_patch(a, *_BAG_BAR_REGION)
    if xp is None or bp is None:
        return False
    # _rgb 已经 astype(int)，下面的减法/比较不会 uint8 下溢。
    r, g, b = xp[..., 0], xp[..., 1], xp[..., 2]
    cream = (
        (r >= 175) & (g >= 165) & (b >= 135)
        & (abs(r - g) <= 35) & (abs(r - b) <= 65)
    )
    if cream.size <= 0 or float(cream.sum()) / float(cream.size) < _BAG_X_CREAM:
        return False
    r, g, b = bp[..., 0], bp[..., 1], bp[..., 2]
    brown = (
        (r >= 40) & (r <= 115) & (g >= 25) & (g <= 90) & (b >= 15) & (b <= 70)
        & (r > g) & (g >= b)
    )
    if brown.size <= 0 or float(brown.sum()) / float(brown.size) < _BAG_BAR_BROWN:
        return False
    return True


def close_x_coord_key(img):
    """这一帧该点哪颗关闭键：panel_close / popup_announcement_close / popup_daily_close / None。

    顺序固定：普通面板红叉 → 开服公告弹窗红叉 → 每日签到弹窗红叉 → 背包米白叉。
    《开服公告》盖在《探险启程》之上，必须先关公告才会露出底层签到弹窗。
    screen 上只有一颗真正的 X 时返回它；都没有返回 None，调用方不许盲点。
    """
    if has_red_close_x(img):
        return "panel_close"
    if has_announcement_popup_close_x(img):
        return "popup_announcement_close"
    if has_daily_popup_close_x(img):
        return "popup_daily_close"
    if has_bag_close_x(img):
        return "panel_close"
    return None


def has_close_x(img):
    """任意面板的关闭叉：红叉（制作/装备等）、04:00 开服公告/签到弹窗红叉或背包深棕顶栏 + 米白叉。"""
    return bool(
        has_red_close_x(img)
        or has_announcement_popup_close_x(img)
        or has_daily_popup_close_x(img)
        or has_bag_close_x(img)
    )


def _sector_color(a, cx, cy, radius, deg):
    """扇区漆色。跳过黑框、米白尖端、底部灰白文字。"""
    cols = []
    R = float(radius)
    for da in (-4, 0, 4):
        for f in (0.72, 0.76, 0.82, 0.86):
            th = math.radians((float(deg) + da) - 90.0)
            x = int(round(cx + R * f * math.cos(th)))
            y = int(round(cy + R * f * math.sin(th)))
            if y < 0 or x < 0 or y >= a.shape[0] or x >= a.shape[1]:
                continue
            r, g, b = int(a[y, x, 0]), int(a[y, x, 1]), int(a[y, x, 2])
            mx, mn = max(r, g, b), min(r, g, b)
            # mx<70 会被 _classify_rgb 一律收成夜。暗黄扇区末尾 (68,58,23)
            # 和底部文字描边都是这种，不能拿来触发前瞻入夜。
            # 真夜蓝 (55,62,82)/(74,83,109) 的 max 都 ≥ 80，不受影响。
            if mx < 70:
                continue
            if (mx - mn) / float(mx) < 0.22:
                continue
            cols.append((r, g, b))
    if not cols:
        return None
    cols.sort()
    return cols[len(cols) // 2]


def _sector_phase(r, g, b):
    """扇区漆按色相分。暗像素和灰白文字不判成夜，避免底部「1天」误触发前瞻。"""
    import colorsys
    mx, mn = max(r, g, b), min(r, g, b)
    if mx < 70 or mx <= 0:
        return UNKNOWN
    sat = (mx - mn) / float(mx)
    if sat < 0.22:
        return UNKNOWN
    hdeg = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)[0] * 360.0
    if 38 <= hdeg <= 78:
        return DAY
    if hdeg < 38 or hdeg >= 330:
        return DUSK
    if 170 <= hdeg <= 290:
        return NIGHT
    return UNKNOWN


def _phase_at(a, cx, cy, radius, deg, direction):
    """名义角度被指针/文字挡住时，沿同一方向再挪几度找扇区漆。"""
    for extra in (0, 6, 12, 18):
        col = _sector_color(a, cx, cy, radius, (float(deg) + direction * extra) % 360.0)
        if col is None:
            continue
        ph = _sector_phase(*col)
        if ph != UNKNOWN:
            return ph, col
    return UNKNOWN, None


def _crossed_into_day(a, cx, cy, radius, tip):
    """12 点刚过夜昼界。16° 回看还在夜里，但指针自己已经进白天。"""
    d = _norm_deg(tip)
    if not (d >= 350.0 or d <= 20.0):
        return False
    own, _col = _phase_at(a, cx, cy, radius, d, +1)
    if own == NIGHT:
        return False
    ph, _col = _phase_at(a, cx, cy, radius, (d + 8.0) % 360.0, +1)
    return ph == DAY


def phase(img, center=DIAL_CENTER, radius=DIAL_RADIUS):
    """返回 (时段, 颜色, 是否找到轮盘)。找不到轮盘时时段为 unknown。"""
    if not has_dial(img, center, radius):
        return UNKNOWN, None, False
    a = _rgb(img)
    tip = pointer_angle(a, center, radius)
    if tip is None:
        # 纯色/无指针合成图：回退 12 点采样，别让旧单测崩。
        col = dial_color(a, center, radius)
        if col is None:
            return UNKNOWN, None, False
        return _classify_rgb(*col), col, True
    cx, cy = int(center[0]), int(center[1])
    # 指针后方是「已经走在的扇区」；+16 只在后方被黑框挡住时补一刀。
    cur, cur_col = _phase_at(a, cx, cy, radius, (tip - _SIDE_DEG) % 360.0, -1)
    if cur == UNKNOWN:
        cur, cur_col = _phase_at(a, cx, cy, radius, (tip + _SIDE_DEG) % 360.0, +1)
    ahead, ahead_col = _phase_at(a, cx, cy, radius, (tip + _AHEAD_DEG) % 360.0, +1)
    if cur == NIGHT:
        if _crossed_into_day(a, cx, cy, radius, tip):
            col = _phase_at(a, cx, cy, radius, (tip + _SIDE_DEG) % 360.0, +1)[1]
            return DAY, col or cur_col, True
        return NIGHT, cur_col, True
    # 已在黄昏，或前方 ~20 秒就是夜：提前举火把，别等指针扎进蓝扇区。
    if cur == DUSK or ahead == NIGHT:
        col = cur_col if cur == DUSK and cur_col is not None else ahead_col
        return DUSK, col, True
    if cur == DAY:
        return DAY, cur_col, True
    col = dial_color(a, center, radius)
    if col is None:
        return UNKNOWN, None, True
    return _classify_rgb(*col), col, True


def is_night(img):
    """兼容 nightwatch 的接口：True=夜晚。"""
    ph, _c, ok = phase(img)
    return ph == NIGHT if ok else False


def main():
    import argparse, os, sys, json
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import hud_locator as H
    from PIL import Image
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", default=None)
    ap.add_argument("--sample", type=int, default=1, help="采样次数（间隔 5 秒）")
    ap.add_argument("--no-guard", action="store_true",
                    help="关掉常驻守卫（默认开着：血量/理智/饥饿过低或附近有怪就回家）")
    a = ap.parse_args()
    # 常驻守卫：长任务必须挂，否则等于不设防（2026-12-02 被猎犬咬死的教训）
    guard_read = None
    if not a.no_guard:
        try:
            import actions as A
            import gamestate_fast as GS
            import safeguard as GD
            guard_read = lambda: GS.read_states(allow_discover=False, units=True) or {}
        except Exception:
            guard_read = None
    for i in range(a.sample):
        if guard_read is not None:
            try:
                GD.attach(guard_read, A.tap, log=lambda m: print(m, flush=True))
            except Exception:
                pass
        arr = H._screencap()
        ph, col, ok = phase(arr)
        print(json.dumps({"t": i, "phase": ph, "color": col, "dial": ok}, ensure_ascii=False))
        if a.save:
            Image.fromarray(arr).save(a.save)
            a.save = None
        if i < a.sample - 1:
            import time
            time.sleep(5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


class Tracker(object):
    """时段防抖：连续 need 次读到同一时段才真正切换。

    实测（2026-12-02）：有一次轮盘被遮住 2 个采样周期（颜色 (44,40,22)），
    单次判定会瞬间报 night 再跳回 day。要求连续确认就没这个问题。
    """

    def __init__(self, need=3):
        self.need = max(1, int(need))
        self.cur = None
        self.pending = None
        self.count = 0

    def update(self, phase):
        if phase in (UNKNOWN, None):
            return self.cur
        if phase == self.cur:
            self.pending = None
            self.count = 0
            return self.cur
        if phase == self.pending:
            self.count += 1
        else:
            self.pending = phase
            self.count = 1
        if self.count >= self.need or self.cur is None:
            self.cur = phase
            self.pending = None
            self.count = 0
        return self.cur


def is_night_tracked(tracker, img):
    """配合 Tracker 用：返回稳定后的时段。"""
    ph, _c, ok = phase(img)
    if not ok:
        return tracker.cur
    return tracker.update(ph)


def _secs_to_night(deg):
    if deg is None:
        return None
    return round(float(deg) * (DAY_SECONDS / 360.0), 1)


def _countdown(dial, phase, pointer_deg, deg_to_night, color):
    return {
        "dial": bool(dial),
        "phase": phase,
        "pointer_deg": pointer_deg,
        "deg_to_night": deg_to_night,
        "est_secs_to_night": _secs_to_night(deg_to_night),
        "color": color,
    }


def night_countdown(img, center=DIAL_CENTER, radius=DIAL_RADIUS, imminent_deg=IMMINENT_DEG):
    """临夜倒计时。正常黄昏且距夜大于 imminent_deg 仍报 dusk，不提前报临夜。

    phase() 的签名和行为不动：它仍把黄昏和前方约 20 秒的夜收成 dusk。
    这里才区分可干活的 dusk 与 imminent_night。
    """
    if not has_dial(img, center, radius):
        return _countdown(False, UNKNOWN, None, None, None)
    a = _rgb(img)
    if a is None:
        return _countdown(False, UNKNOWN, None, None, None)
    tip = pointer_angle(a, center, radius)
    if tip is None:
        col = dial_color(a, center, radius)
        if col is None:
            return _countdown(True, UNKNOWN, None, None, None)
        ph = _classify_rgb(*col)
        deg = 0.0 if ph == NIGHT else None
        return _countdown(True, ph, None, deg, col)
    cx, cy = int(center[0]), int(center[1])
    cur, cur_col = _phase_at(a, cx, cy, radius, (tip - _SIDE_DEG) % 360.0, -1)
    if cur == UNKNOWN:
        cur, cur_col = _phase_at(a, cx, cy, radius, (tip + _SIDE_DEG) % 360.0, +1)
    if cur == NIGHT and not _crossed_into_day(a, cx, cy, radius, tip):
        return _countdown(True, NIGHT, float(tip), 0.0, cur_col)
    if cur == NIGHT:
        cur = DAY
        day_col = _phase_at(a, cx, cy, radius, (float(tip) + _SIDE_DEG) % 360.0, +1)[1]
        if day_col is not None:
            cur_col = day_col
    deg_to = None
    for step in range(4, _SCAN_DEG + 1, 4):
        col = _sector_color(a, cx, cy, radius, (float(tip) + step) % 360.0)
        if col is None:
            continue
        if _sector_phase(*col) == NIGHT:
            deg_to = float(step)
            break
    try:
        limit = float(imminent_deg)
    except (TypeError, ValueError):
        limit = IMMINENT_DEG
    if deg_to is not None and deg_to <= limit:
        phase_name = IMMINENT_NIGHT
    elif cur in (DAY, DUSK):
        phase_name = cur
    else:
        col = dial_color(a, center, radius)
        if col is None:
            phase_name, cur_col = UNKNOWN, None
        else:
            phase_name, cur_col = _classify_rgb(*col), col
    return _countdown(True, phase_name, float(tip), deg_to, cur_col)
