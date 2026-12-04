"""DEPRECATED: 确认按钮定位已并入 ts/hud_locator.py（find_confirm / tap_confirm）。

本文件保留，避免历史文档引用断裂。新代码请走 hud_locator，不要再从这里接制作链。

配方弹窗「制作/建造」按钮定位：**按颜色找**，不按坐标。

问题
----
配方详情弹窗底部那颗确认按钮，位置**跟着弹窗锚点走**，实测两处：

    2 列页（地皮·森林/长草）  (1433,690)  文字「建造」 橄榄黄 = 可用
    科技页（科学机器）        (1717,671)  文字「材料不足」 灰 = 禁用

x 差 284px —— 任何单一静态坐标在一类页上必错。所以不按坐标找，按颜色找。

而且颜色本身携带**状态**：够材料是橄榄黄，不够是灰。定位顺带就把
"材料不足时点了也没反应"这个问题解决了 —— 直接判定不可制作，连点都不用点。

做法
----
1. 只在**屏幕中下部的搜索带**里扫（`CONFIRM_BAND`），不碰世界画面；
2. 转 **HSV**，用「色相 + 饱和度」而不是固定 RGB 阈值。

   为什么不用 RGB：按钮是 UI 贴图，但游戏有昼夜光照。HSV 的 H/S 对**整体亮度缩放
   完全不变**（RGB 乘 k：S = kd/(k·max) = d/max，H 也不动），而 `hud_locator.py`
   里旧版的 `r>190 & b<170` 这种硬 RGB 门槛，画面一暗就直接失效。
   实测橄榄黄 H=22.5 / S=135 / V=226，同屏的**米色弹窗底**是 H=15 / S=57 / V=187 ——
   光靠 S 就差一倍多，两者不会混。

3. **两道几何门槛**（数量上都能验）：
   - 形状：横向长条。实测按钮 289x71（含字则 294x85），长宽比 3.7~4.2，填充率 0.84~0.88；
   - **背景上下文**：按钮必须**嵌在米色弹窗卡片里**。这是把"世界里的黄色物件"
     和"别的弹窗"一起挡掉的关键 —— 实测这条最能打。

4. 找不到 / 不确定 → `found=False`，**绝不猜坐标**。

为什么"背景上下文"这道门槛是必须的（实测过，没有它就会误报）
------------------------------------------------------------
这游戏的橄榄黄牌子是**通用 UI 组件**，不止确认按钮在用。把 147 张历史全帧跑遍，
单靠"颜色+长条"光这一条会命中 19 帧，里面除了真按钮还有：

    「教学」      (1199,774)  深色底
    「退出游戏」   (1200,661)  深色底
    「返回登录」   (1199,614)  深色底（网络连接失败弹窗）
    领「☀100」    (1200,750)  红毯底

全是同一个牌子、同样的橄榄黄、同样的长宽比 4.1 —— 只按颜色/形状**无法**区分。
能区分的是它们底下压着什么：确认按钮压在一块**米色羊皮纸卡片**上（配方详情弹窗），
上面那几个压的是深色面板/红毯。

所以加一条：牌子四周（外扩一圈）必须有一定比例的米色像素。实测区分度极干净：

    真正的确认按钮（建造 / 材料不足）  环内米色占比 0.50~0.61（左右两侧 0.82~0.95）
    教学 / 退出游戏 / 返回登录 / 领100  环内米色占比 0.00

阈值取 0.30，两边都留着一倍以上余量。

依赖：numpy。**PIL 只在 `--from-file` 时用**（惰性导入）——
项目运行时解释器（miniconda）有 numpy 没装 PIL，而抓屏走裸帧也不需要 PIL，
所以 on-device 路径在这个解释器里能直接 `import confirm_locator` 跑，
不用像 hud_locator 那样退子进程。

用法
----
    python3 ts/confirm_locator.py                     # 抓当前帧判定，打印结果
    python3 ts/confirm_locator.py --probe             # 打候选色块细节，人工确认
    python3 ts/confirm_locator.py --from-file a.png   # 用本地截图离线测
    python3 ts/confirm_locator.py --tap               # 定位后点（禁用态不点）

作为库：
    from confirm_locator import ConfirmLocator
    loc = ConfirmLocator()
    r = loc.find()                 # {'found','enabled','x','y','color','area',...}
    if r["found"] and r["enabled"]:
        loc.tap()                  # 点它实际定位到的位置
"""
import json
import os
import random
import shutil
import struct
import subprocess
import sys

import numpy as np

# adb 解析顺序：ADB 环境变量 → PATH 里的 adb（Windows 即 adb.exe）→ macOS Homebrew 兜底。
ADB = (
    os.environ.get("ADB")
    or shutil.which("adb")
    or "/opt/homebrew/share/android-commandlinetools/platform-tools/adb"
)
SERIAL = os.environ.get("GAME_SERIAL", "emulator-5554")

# 标定基准分辨率；搜索带按这个坐标写，运行时按实际分辨率等比缩放
SCREEN_BASE = (2400, 1080)

# 弹窗底部的搜索带（基准坐标）。两处已知锚点 (1433,690) / (1717,671) 都在里面。
# 故意给得比实测范围宽：这一带里那些"别的橄榄黄牌子"应该由上下文门槛挡掉，
# 而不是靠把搜索带收窄（收窄就等于又回到按坐标找，锚点再漂就废了）。
CONFIRM_BAND = (1000, 540, 2150, 840)

# ---------------- HSV 阈值（OpenCV 口径：H 0~179 即 0~360°，S/V 0~255） ----------------
# 可用态橄榄黄：实测 (226,196,106) → H=22.5 S=135 V=226（同一块区域的 H 极稳，p10~p90 只差 0.2）
OLIVE_HUE = (18.0, 27.0)
OLIVE_S_MIN = 100.0
OLIVE_V_MIN = 140.0        # 只是挡掉暗棕（木头的 H/S 也在这一带，暗）; UI 不受昼夜影响，实测夜景帧仍 V=226

# 禁用态中性灰：实测 (115,115,115) → H=0 S=0 V=115
GREY_S_MAX = 30.0
GREY_V_MIN = 80.0
GREY_V_MAX = 185.0

# 米色弹窗卡片（判断"按钮是不是嵌在弹窗里"）：实测 (184,168,144) → H=15 S=57 V=187
PARCH_HUE = (10.0, 20.0)
PARCH_S = (40.0, 85.0)
PARCH_V = (150.0, 225.0)

# ---------------- 形状门槛（基准分辨率，运行时按比例缩放） ----------------
MIN_W = 150                # 按钮宽（实测 289）
MIN_H = 30                 # 按钮高（实测 71，这是纯色内芯；带黑描边是 85）
AR_RANGE = (2.2, 9.0)      # 长宽比（实测 3.75~4.13）
MIN_FILL = 0.55            # 填充率 = 掩膜像素数 / bbox 面积（实测含字 0.84~0.88；低于这个就不是实心块）

# ---------------- 上下文门槛 ----------------
RING_PAD = 24              # 往牌子外面扩多少像素去采样"背景"
MIN_PARCH_RING = 0.30      # 环内米色占比下限（真按钮 0.50~0.61，别的牌子 0.00）

ENABLED_S_MIN = 80.0       # 颜色里 S 高于这个 = 有彩色 = 可用；低于 = 中性灰 = 禁用

STATE_LABEL = {"olive": "可用(橄榄黄)", "grey": "禁用(灰/材料不足)"}


# =====================================================================
# 基础工具
# =====================================================================
def _hsv(arr):
    """RGB(H,W,3) uint8 -> (H,S,V)：H 0~179、S/V 0~255，float32。

    手写而不是引 cv2：本机没装 cv2，而且就这三个数组，numpy 十几行够了。
    H 的算法照 OpenCV 的 0~179 口径，方便和网上/tool 里的阈值对照。
    """
    a = arr.astype(np.float32) / 255.0
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    mx = a.max(axis=-1)
    mn = a.min(axis=-1)
    d = mx - mn
    s = np.where(mx > 0, d / np.maximum(mx, 1e-6), 0.0)
    h = np.zeros_like(mx)
    m = d > 1e-6
    i = m & (mx == r)
    h[i] = ((g[i] - b[i]) / np.maximum(d[i], 1e-6)) % 6.0
    i = m & (mx == g) & ~(mx == r)
    h[i] = ((b[i] - r[i]) / np.maximum(d[i], 1e-6)) + 2.0
    i = m & (mx == b) & ~(mx == r) & ~(mx == g)
    h[i] = ((r[i] - g[i]) / np.maximum(d[i], 1e-6)) + 4.0
    return (h * 30.0).astype(np.float32), (s * 255.0).astype(np.float32), (mx * 255.0).astype(np.float32)


def _decode_raw(buf):
    """裸帧解码：w(4) h(4) format(4) [colorSpace(4)] + w*h*4 像素(RGBA)。

    ⚠️ 头长度**不是固定 12 字节**：Android 11 起多了 colorSpace 字段，这台模拟器
    实测就是 16 字节（`len-16 == w*h*4`）。写死 12 会让整幅图横向错位一个像素。
    所以不猜，直接用 头长 = 总长 - 像素字节数（对 12/16 及以后的新头都成立）。
    （和 hud_locator._decode_raw 同一套坑，这里为了不依赖 PIL 单独复制一份。）
    """
    if len(buf) < 16:
        raise RuntimeError("raw 帧太短")
    w, h, _fmt = struct.unpack_from("<III", buf, 0)
    if not (100 <= w <= 10000 and 100 <= h <= 10000):
        raise RuntimeError("raw 尺寸异常: %dx%d" % (w, h))
    need = w * h * 4
    hdr = len(buf) - need
    if not (12 <= hdr <= 64):
        raise RuntimeError("raw 头长度异常: %d (w=%d h=%d len=%d)" % (hdr, w, h, len(buf)))
    a = np.frombuffer(buf, dtype=np.uint8, count=need, offset=hdr)
    return a.reshape(h, w, 4)[:, :, :3].copy()      # format 1 = RGBA_8888，取前 3 通道


def _screencap(fast=True):
    """抓一帧，返回 (H,W,3) uint8。优先裸帧（不经过 PNG 编解码，快 2.5 倍）。"""
    if fast:
        try:
            out = subprocess.run([ADB, "-s", SERIAL, "exec-out", "screencap"],
                                 capture_output=True, timeout=25)
            if out.returncode == 0 and out.stdout:
                return _decode_raw(out.stdout)
        except Exception:
            pass                                    # 回退 PNG
    out = subprocess.run([ADB, "-s", SERIAL, "exec-out", "screencap", "-p"],
                         capture_output=True, timeout=25)
    if out.returncode != 0 or out.stdout[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("screencap 失败: " + out.stderr.decode("utf-8", "ignore")[:200])
    return _load_png_bytes(out.stdout)


def _load_png_bytes(buf):
    import io
    Image = _pil()
    return np.asarray(Image.open(io.BytesIO(buf)).convert("RGB"))


def _pil():
    """惰性导入 PIL：只有读本地图片才需要，on-device 路径（裸帧）不需要。"""
    try:
        from PIL import Image
        return Image
    except ImportError:
        raise RuntimeError(
            "这个解释器没装 Pillow，只能用裸帧抓屏 + 实时判定；"
            "--from-file / --shot 请换带 PIL 的解释器")


def _as_rgb(shot):
    """shot 可以是 None(抓屏) / ndarray / 文件路径。统一成 (H,W,3) uint8。"""
    if shot is None:
        return _screencap()
    if isinstance(shot, np.ndarray):
        return shot
    return np.asarray(_pil().open(shot).convert("RGB"))


# =====================================================================
# 形状 / 上下文
# =====================================================================
def _group_bars(mask, min_row_px, gap=3, min_run_px=1):
    """在二值掩膜里找出「成片的水平长条」，返回 [(x0,y0,x1,y1), ...]（掩膜内坐标）。

    做法比连通域便宜得多，而且对这种"实心长条"足够：先按**行投影**切出连续行段，
    再在行段内按**列投影**切出连续列段。按钮里的深色文字会把掩膜打洞，
    所以列方向用「gap 容错」而不是要求连续——中间缺几个像素不算断开。

    min_run_px 挡掉零碎小段：行投影是跨整个搜索带算的，地面/纸张的杂色也能让某一行
    凑够行门槛，再被列投影切成几十个 1~2px 的碎片。不挡的话 probe 会被噪音刷屏。
    """
    out = []
    rows = np.where(mask.sum(axis=1) >= min_row_px)[0]
    if len(rows) == 0:
        return out
    segs, start, prev = [], rows[0], rows[0]
    for y in rows[1:]:
        if y - prev > gap:
            segs.append((start, prev))
            start = y
        prev = y
    segs.append((start, prev))
    for y0, y1 in segs:
        cols = np.where(mask[y0:y1 + 1].sum(axis=0) > 0)[0]
        if len(cols) == 0:
            continue
        start, prev = cols[0], cols[0]
        for x in list(cols[1:]) + [None]:
            if x is None or x - prev > gap:
                if prev + 1 - start >= min_run_px:
                    out.append((int(start), int(y0), int(prev + 1), int(y1 + 1)))
                if x is not None:
                    start = x
            if x is not None:
                prev = x
    return out


def _bar_stats(mask, box, min_w, min_h, ar_range, min_fill):
    """算一个候选长条的形状指标，够不够"像按钮"由调用方判断。"""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return None
    px = int(mask[y0:y1, x0:x1].sum())
    ar = w / float(h)
    fill = px / float(w * h)
    return {"w": w, "h": h, "area": px, "ar": ar, "fill": fill,
            "big_enough": (w >= min_w and h >= min_h),
            "ar_ok": (ar_range[0] <= ar <= ar_range[1]),
            "fill_ok": (fill >= min_fill)}


def _ring_frac(parch, box, pad):
    """牌子**四周一圈**里米色像素的占比。

    这一圈是"背景上下文"：确认按钮压在一块米色羊皮纸卡片上，
    别的橄榄黄牌子压的是深色面板/红毯。实测 0.50~0.61 vs 0.00。
    """
    x0, y0, x1, y1 = box
    H, W = parch.shape
    ex0, ey0 = max(0, x0 - pad), max(0, y0 - pad)
    ex1, ey1 = min(W, x1 + pad), min(H, y1 + pad)
    ring = np.ones((ey1 - ey0, ex1 - ex0), dtype=bool)
    ring[y0 - ey0:y1 - ey0, x0 - ex0:x1 - ex0] = False      # 挖掉牌子本身
    if ring.sum() == 0:
        return 0.0
    return float(parch[ey0:ey1, ex0:ex1][ring].mean())


# =====================================================================
# 主类
# =====================================================================
class ConfirmLocator:
    """配方弹窗底部「建造/制作」按钮的颜色定位器。

    返回的 dict：
      found   bool  找到按钮了吗（False 就**不要点**，也没坐标给出）
      enabled bool  按钮可用吗（False = 灰的「材料不足」，点了没反应）
      x, y    int   按钮中心（找到才有意义，找不到固定 0,0）
      color   str   'olive'(橄榄黄/可用) | 'grey'(灰/禁用) | None
      area    int   按钮纯色像素面积（px）
      w,h,bbox,fill,ar,ring,hue,sat  定位依据，便于回放/调参
      reason  str   没找到的原因（给日志看）
    """

    def __init__(self, band=CONFIRM_BAND, base=SCREEN_BASE, min_parch_ring=MIN_PARCH_RING):
        self.band = band
        self.base = base
        self.min_parch_ring = min_parch_ring

    # ---------- 掩膜 ----------
    @staticmethod
    def _masks(h, s, v):
        olive = (h >= OLIVE_HUE[0]) & (h <= OLIVE_HUE[1]) & (s >= OLIVE_S_MIN) & (v >= OLIVE_V_MIN)
        grey = (s <= GREY_S_MAX) & (v >= GREY_V_MIN) & (v <= GREY_V_MAX)
        parch = ((h >= PARCH_HUE[0]) & (h <= PARCH_HUE[1]) &
                 (s >= PARCH_S[0]) & (s <= PARCH_S[1]) &
                 (v >= PARCH_V[0]) & (v <= PARCH_V[1]))
        return olive, grey, parch

    # ---------- 主流程 ----------
    def _candidates(self, arr):
        """返回 (candidates, info)。candidates 的坐标已经是**全帧坐标**。"""
        H, W = arr.shape[:2]
        sx, sy = W / float(self.base[0]), H / float(self.base[1])
        min_w, min_h = max(20, int(MIN_W * sx)), max(10, int(MIN_H * sy))
        min_row_px = max(20, int(40 * sx))
        pad = max(6, int(RING_PAD * sx))

        # 搜索带（缩放到实际分辨率）
        bx0 = max(0, int(self.band[0] * sx))
        by0 = max(0, int(self.band[1] * sy))
        bx1 = min(W, int(self.band[2] * sx))
        by1 = min(H, int(self.band[3] * sy))
        if bx1 - bx0 < min_w or by1 - by0 < min_h:
            return [], {"reason": "搜索带比按钮下限还小", "band": [bx0, by0, bx1, by1]}

        # 多算一圈 pad，好让"环"能伸到搜索带外面采样
        gx0, gy0 = max(0, bx0 - pad), max(0, by0 - pad)
        gx1, gy1 = min(W, bx1 + pad), min(H, by1 + pad)
        h, s, v = _hsv(arr[gy0:gy1, gx0:gx1])
        olive, grey, parch = self._masks(h, s, v)

        # 只在搜索带内找牌子（环则用整块）
        ox, oy = bx0 - gx0, by0 - gy0
        bw, bh = bx1 - bx0, by1 - by0
        band_olive = olive[oy:oy + bh, ox:ox + bw]
        band_grey = grey[oy:oy + bh, ox:ox + bw]
        band_h, band_s, band_v = h[oy:oy + bh, ox:ox + bw], s[oy:oy + bh, ox:ox + bw], v[oy:oy + bh, ox:ox + bw]

        cands = []
        min_run_px = max(8, min_w // 2)
        for kind, m in (("olive", band_olive), ("grey", band_grey)):
            for box in _group_bars(m, min_row_px, min_run_px=min_run_px):
                st = _bar_stats(m, box, min_w, min_h, AR_RANGE, MIN_FILL)
                if st is None:
                    continue
                x0, y0, x1, y1 = box
                # 环在"带 pad 的整块"坐标里算
                ring = _ring_frac(parch, (x0 + ox, y0 + oy, x1 + ox, y1 + oy), pad)
                sel = m[y0:y1, x0:x1]
                st.update({
                    "kind": kind,
                    "bbox": [x0 + bx0, y0 + by0, x1 + bx0, y1 + by0],
                    "x": (x0 + x1) // 2 + bx0,
                    "y": (y0 + y1) // 2 + by0,
                    "ring": ring,
                    "ring_ok": ring >= self.min_parch_ring,
                    "hue": float(np.median(band_h[y0:y1, x0:x1][sel])) if sel.any() else 0.0,
                    "sat": float(np.median(band_s[y0:y1, x0:x1][sel])) if sel.any() else 0.0,
                    "val": float(np.median(band_v[y0:y1, x0:x1][sel])) if sel.any() else 0.0,
                })
                st["ok"] = bool(st["big_enough"] and st["ar_ok"] and st["fill_ok"] and st["ring_ok"])
                cands.append(st)
        info = {"band": [bx0, by0, bx1, by1], "pad": pad,
                "olive_px": int(band_olive.sum()), "grey_px": int(band_grey.sum()),
                "parch_px": int(parch.sum()), "scale": [round(sx, 4), round(sy, 4)]}
        return cands, info

    def find(self, shot=None, detail=False):
        """定位「建造/制作」按钮。shot=None 抓当前帧；也可传 ndarray 或图片路径。"""
        arr = _as_rgb(shot)
        cands, info = self._candidates(arr)
        good = [c for c in cands if c["ok"]]
        dbg = {"candidates": cands, "info": info} if detail else {}

        if not good:
            reason = "搜索带内没有「嵌在米色弹窗里的橄榄黄/灰色长条」"
            if cands:
                reason += "（有 %d 个色块，但形状或上下文不达标，用 --probe 看）" % len(cands)
            return dict({"found": False, "enabled": False, "x": 0, "y": 0,
                         "color": None, "area": 0, "reason": reason}, **dbg)

        # 越"确定在弹窗里"越优先；再看面积；最后同分才偏向可用态
        good.sort(key=lambda c: (-round(c["ring"], 3), -c["area"], 0 if c["kind"] == "olive" else 1))
        c = good[0]
        enabled = c["sat"] >= ENABLED_S_MIN
        return dict({
            "found": True,
            "enabled": bool(enabled),
            "x": int(c["x"]), "y": int(c["y"]),
            "color": c["kind"],
            "area": int(c["area"]),
            "w": c["w"], "h": c["h"], "bbox": c["bbox"],
            "fill": round(c["fill"], 3), "ar": round(c["ar"], 2),
            "ring": round(c["ring"], 3),
            "hue": round(c["hue"], 1), "sat": round(c["sat"], 1), "val": round(c["val"], 1),
            "label": STATE_LABEL.get(c["kind"], c["kind"]),
            "reason": "",
        }, **dbg)

    def probe(self, shot=None):
        """调试：把搜索带里**所有**色块连同被拒原因打出来。"""
        arr = _as_rgb(shot)
        cands, info = self._candidates(arr)
        return {"info": info, "candidates": cands}

    # ---------- 动作 ----------
    def tap(self, shot=None, require_enabled=True, jitter=3):
        """定位到再点**实际定位到的位置**。禁用态默认不点（点了也没反应，还会污染重试计数）。"""
        r = self.find(shot)
        if not r["found"]:
            return {"ok": False, **r, "reason": "未定位到制作按钮，未点击"}
        if require_enabled and not r["enabled"]:
            return {"ok": False, **r, "reason": "按钮为禁用态(材料不足)，未点击"}
        x = r["x"] + random.randint(-jitter, jitter)
        y = r["y"] + random.randint(-jitter, jitter)
        subprocess.run([ADB, "-s", SERIAL, "shell", "input tap %d %d" % (x, y)],
                       capture_output=True, timeout=20)
        return {"ok": True, "tapped": [x, y], **r}


# =====================================================================
# CLI
# =====================================================================
def _fmt_cand(c, idx):
    mark = "✓" if c["ok"] else "✗"
    why = []
    if not c["big_enough"]:
        why.append("太小")
    if not c["ar_ok"]:
        why.append("长宽比%.1f出界" % c["ar"])
    if not c["fill_ok"]:
        why.append("填充%.2f不够" % c["fill"])
    if not c["ring_ok"]:
        why.append("环内米色%.2f<%.2f(不像在弹窗里)" % (c["ring"], MIN_PARCH_RING))
    return ("  %s #%d %-5s H=%5.1f S=%5.1f V=%5.1f  面积=%6d  bbox=(%d,%d,%d,%d) "
            "%dx%d ar=%.2f fill=%.2f 环米色=%.2f  中心=(%d,%d)%s") % (
        mark, idx, c["kind"], c["hue"], c["sat"], c["val"], c["area"],
        c["bbox"][0], c["bbox"][1], c["bbox"][2], c["bbox"][3],
        c["w"], c["h"], c["ar"], c["fill"], c["ring"], c["x"], c["y"],
        ("   ← " + "，".join(why)) if why else "")


def main(argv):
    loc = ConfirmLocator()
    shot, do_tap, do_probe, as_json = None, False, False, "--json" in argv
    for i, a in enumerate(argv):
        if a in ("--from-file", "--shot") and i + 1 < len(argv):
            shot = argv[i + 1]
        if a == "--tap":
            do_tap = True
        if a == "--probe":
            do_probe = True

    if do_probe:
        p = loc.probe(shot)
        if as_json:
            print(json.dumps(p, ensure_ascii=False, indent=2))
            return 0
        inf = p["info"]
        print("搜索带 %s  scale=%s  掩膜像素: 橄榄黄=%d 灰=%d 米色=%d" % (
            inf.get("band"), inf.get("scale"), inf.get("olive_px", 0),
            inf.get("grey_px", 0), inf.get("parch_px", 0)))
        cs = p["candidates"]
        if not cs:
            print("  搜索带内没有任何连续色块（连形状门槛都没过）")
        for i, c in enumerate(cs):
            print(_fmt_cand(c, i))
        print("  门槛：宽≥%d 高≥%d 长宽比%s 填充率≥%.2f 环内米色≥%.2f" % (
            MIN_W, MIN_H, AR_RANGE, MIN_FILL, MIN_PARCH_RING))
        r = loc.find(shot)
        print("  → 结论:", json.dumps({k: r[k] for k in ("found", "enabled", "x", "y", "color", "reason") if k in r},
                                    ensure_ascii=False))
        return 0

    if do_tap:
        print(json.dumps(loc.tap(shot), ensure_ascii=False))
        return 0

    r = loc.find(shot)
    if as_json:
        print(json.dumps({k: v for k, v in r.items() if k != "candidates"}, ensure_ascii=False, indent=2))
        return 0
    if not r["found"]:
        print("未定位到「建造/制作」按钮 —— %s（不猜坐标，不点）" % r["reason"])
        return 0
    print("定位到「建造/制作」按钮：%s  中心=(%d,%d)  尺寸=%dx%d  HSV=(%.1f,%.1f,%.1f)  面积=%d" % (
        r["label"], r["x"], r["y"], r["w"], r["h"], r["hue"], r["sat"], r["val"], r["area"]))
    print("  可点吗：%s" % ("可以（材料够）" if r["enabled"] else "不行（材料不足，是灰的）"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except RuntimeError as e:          # 例如当前解释器没装 Pillow
        sys.stderr.write("confirm_locator: %s\n" % e)
        sys.exit(2)
