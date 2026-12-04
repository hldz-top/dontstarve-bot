"""HUD 图标模板匹配定位：解决"顶部图标簇会随『活跃』图标显隐整体平移"的问题。

背景
----
顶部那排图标不是固定槽位，实测两套布局：

    3 图标（有活跃度可领）  活动 1710 / 冒险指南 1813 / 活跃 1914
    2 图标（无可领奖励）    活动 1808 / 冒险指南 1920 / 无活跃

两套布局里「活动」的横向区间（1685-1745 / 1765-1855）**没有重叠点**，
所以任何单一静态坐标都不可能两边都对——静态表在这个簇上无解。

做法
----
把每个图标（图标本体 + 下方文字标签）切成一张模板，运行时在 HUD 条带里做
**零均值归一化互相关（ZNCC）** 匹配，直接得到"当前这帧里每个图标在哪"，
再点匹配到的实际位置。ZNCC 对整体亮度/对比度线性变化不敏感，所以昼夜切换不影响。

依赖：numpy + Pillow（本机 cv2 没装，所以 ZNCC 自己实现，不引入新依赖）。

用法
----
    python3 ts/hud_locator.py                # 打印当前帧的定位结果(JSON)
    python3 ts/hud_locator.py --tap reward   # 定位到「活跃」并点击
    python3 ts/hud_locator.py --shot a.png   # 用已有截图离线调试

作为库：
    from hud_locator import HudLocator
    loc = HudLocator()
    r = loc.locate("reward")          # {'found':bool,'score':float,'x':int,'y':int}
    if r["found"]: loc.tap("reward")  # 点实际匹配到的位置
"""
import json
import os
import shutil
import subprocess
import sys

import numpy as np
try:
    from PIL import Image
except ImportError:                    # 默认解释器可能没装 Pillow；离线单测仍要能 import
    Image = None

# adb 解析顺序：ADB 环境变量 → PATH 里的 adb（Windows 即 adb.exe）→ macOS Homebrew 兜底。
ADB = (
    os.environ.get("ADB")
    or shutil.which("adb")
    or "/opt/homebrew/share/android-commandlinetools/platform-tools/adb"
)
SERIAL = os.environ.get("GAME_SERIAL", "emulator-5554")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TPL_DIR = os.path.join(ROOT, "assets", "hud")

# 标定基准分辨率；模板与搜索条带都按这个坐标写，运行时按实际分辨率等比缩放
SCREEN_BASE = (2400, 1080)

# 顶部图标簇的搜索条带（基准坐标，含三图标两套布局的全部可能位置）
BAND_BASE = (1540, 0, 2110, 130)

# 判定阈值。实测：命中 0.86~0.99，未命中（图标不在场上）通常 < 0.35
THRESHOLD = 0.52

ICONS = ("activity", "guide", "reward")          # 活动 / 冒险指南 / 活跃
ICON_LABEL = {"activity": "活动", "guide": "冒险指南", "reward": "活跃"}


def _decode_raw(buf):
    """裸帧解码：w(4) h(4) format(4) [colorSpace(4)] + w*h*4 像素(RGBA)。

    ⚠️ 头长度**不是固定 12 字节**：Android 11 起多了 colorSpace 字段 =>
    这台模拟器实测就是 16 字节（len-16 == w*h*4，len-12 == w*h*4+4）。
    写死 12 会让整幅图**横向错位一个像素**，且最后一行像素丢失 ——
    因为错位只有 1px，匹配分数掉得不明显，属于会"看起来能用"的隐性 bug。

    所以不猜头长度，直接用它 = 总长 - 像素字节数（对 12/16 及以后的新头都成立）。
    """
    import struct
    if len(buf) < 16:
        raise RuntimeError("raw 帧太短")
    w, h, fmt = struct.unpack_from("<III", buf, 0)
    if not (100 <= w <= 10000 and 100 <= h <= 10000):
        raise RuntimeError(f"raw 尺寸异常: {w}x{h}")
    need = w * h * 4
    hdr = len(buf) - need
    if not (12 <= hdr <= 64):
        raise RuntimeError(f"raw 头长度异常: {hdr} (w={w} h={h} len={len(buf)})")
    arr = np.frombuffer(buf, dtype=np.uint8, count=need, offset=hdr)
    # format 1=RGBA_8888，取前 3 通道
    return arr.reshape(h, w, 4)[:, :, :3].copy()


def _screencap(fast=True):
    """抓一帧，返回 (H,W,3) uint8。**不再经过 PIL**，省掉 RGBA→RGB 的一次拷贝。

    fast=True 走裸帧：实测 PNG 4.7s / 裸帧 1.9s，快 2.5 倍，瓶颈全在 PNG 编解码。
    裸帧失败回退 PNG，保证老设备也能跑。
    """
    if fast:
        try:
            out = subprocess.run([ADB, "-s", SERIAL, "exec-out", "screencap"],
                                 capture_output=True, timeout=25)
            if out.returncode == 0 and out.stdout:
                return _decode_raw(out.stdout)
        except Exception:
            pass  # 回退 PNG

    out = subprocess.run([ADB, "-s", SERIAL, "exec-out", "screencap", "-p"],
                         capture_output=True, timeout=25)
    if out.returncode != 0 or out.stdout[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("screencap 失败: " + out.stderr.decode("utf-8", "ignore")[:200])
    import io
    return np.asarray(Image.open(io.BytesIO(out.stdout)).convert("RGB"))


def _gray(arr):
    """RGB -> 灰度 float32（BT.601 权重，够用且快）。"""
    return (arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114).astype(np.float32)


def zncc_map(image, tpl):
    """在 image 上滑窗算 ZNCC 图。返回 (score_map, 左上角 y 数组, 左上角 x 数组)。

    ZNCC = sum((I-Ibar)*(T-Tbar)) / (||I-Ibar|| * ||T-Tbar||)
    分母里的 ||T-Tbar|| 是常数，先归一化掉；||I-Ibar|| 每个窗口现算。
    """
    h, w = tpl.shape
    H, W = image.shape
    if H < h or W < w:
        return None, None, None
    t = tpl - tpl.mean()
    tnorm = float(np.sqrt((t * t).sum())) + 1e-9

    ny, nx = H - h + 1, W - w + 1
    scores = np.empty((ny, nx), dtype=np.float32)
    for y in range(ny):
        # 只沿 x 方向滑窗，避免一次性构造 ny*nx*h*w 的巨大数组
        win = np.lib.stride_tricks.sliding_window_view(image[y:y + h, :], (h, w))[0]
        win = win.reshape(nx, h * w)
        wmean = win.mean(axis=1, keepdims=True)
        wc = win - wmean
        wnorm = np.sqrt((wc * wc).sum(axis=1)) + 1e-9
        numerator = wc @ t.reshape(-1)
        scores[y] = numerator / (wnorm * tnorm)
    return scores, np.arange(ny), np.arange(nx)


def ui_mask(tpl):
    """从模板里挑出"UI 像素"的掩膜：亮填充/白字 或 近黑描边。

    为什么要掩膜：图标块里除 UI 外还有地形背景，玩家相机一滚动背景就变，
    拿整块做相关会把背景差异算进去（实测「活跃」会在「活动」位置拿到 0.65 的假高分）。
    只比 UI 像素后，背景怎么变都不影响。
    """
    # 阈值实测择优：>240/<45 比 >190/<55 好得多——宽松阈值会把白天地面的高光也算成 UI，
    # 导致「活跃」模板在「活动」位置拿到 0.66 的假高分（实测 tight 掉到 0.35）。
    return ((tpl > 240) | (tpl < 45)).astype(np.float32)


def masked_zncc_map(image, tpl, mask):
    """只在 mask 覆盖的像素上算 ZNCC（掩膜 ZNCC）。

    记 k = mask 像素数，A = 模板在掩膜上的均值（常数）。
      c1 = Σ_masked(I·T)   c2 = Σ_masked(I)   c3 = Σ_masked(I²)
      B  = c2/k            N_I = sqrt(c3 - c2²/k)
      ZNCC = (c1 - A·c2) / (N_I · N_T)
    三个求和都能用一次滑窗矩阵乘拿到。
    """
    h, w = tpl.shape
    H, W = image.shape
    if H < h or W < w:
        return None, None, None
    k = float(mask.sum())
    if k < 50:                       # 掩膜太小，退回普通 ZNCC
        s, ys, xs = zncc_map(image, tpl)
        return s, ys, xs

    A = float((tpl * mask).sum() / k)
    tt = (tpl - A) * mask
    NT = float(np.sqrt((tt * tt).sum())) + 1e-9

    kernels = np.stack([tt.reshape(-1), mask.reshape(-1)], axis=0)   # c1, c2 的核
    mk = mask.reshape(-1)

    ny, nx = H - h + 1, W - w + 1
    scores = np.empty((ny, nx), dtype=np.float32)
    for y in range(ny):
        win = np.lib.stride_tricks.sliding_window_view(image[y:y + h, :], (h, w))[0]
        win = win.reshape(nx, h * w)
        c1 = win @ kernels[0]
        c2 = win @ kernels[1]
        c3 = (win * win) @ mk
        var = np.maximum(c3 - c2 * c2 / k, 0.0)
        NI = np.sqrt(var) + 1e-9
        # c1 已经是 Σ_masked(I·(T-A))，不能再减一次 A·c2
        scores[y] = c1 / (NI * NT)
    return scores, np.arange(ny), np.arange(nx)


class HudLocator:
    def __init__(self, tpl_dir=TPL_DIR, threshold=THRESHOLD):
        self.tpl_dir = tpl_dir
        self.threshold = threshold
        self._tpl = {}
        self._mask = {}
        if Image is None:
            return
        for name in ICONS:
            fp = os.path.join(tpl_dir, f"{name}.png")
            if os.path.exists(fp):
                g = _gray(np.asarray(Image.open(fp).convert("RGB")))
                self._tpl[name] = g
                self._mask[name] = ui_mask(g)

    # ---------- 主流程 ----------
    def locate_all(self, shot=None, img=None):
        # 整帧是 numpy；只切条带，不做 PIL crop / convert，省两次大数组拷贝。
        # img 是离线数组，优先于 shot / 抓屏，单测不用碰设备。
        if img is not None:
            arr = np.asarray(img)
            if arr.ndim == 2:
                arr = np.stack([arr, arr, arr], axis=-1)
            if arr.shape[-1] == 4:
                arr = arr[..., :3]
        elif shot is None:
            arr = _screencap()
        else:
            if Image is None:
                raise RuntimeError("PIL 不可用，无法读截图")
            arr = np.asarray(Image.open(shot).convert("RGB"))
        H, W = arr.shape[:2]
        sx, sy = W / SCREEN_BASE[0], H / SCREEN_BASE[1]

        bx0, by0, bx1, by1 = BAND_BASE
        band_box = (max(0, int(bx0 * sx)), max(0, int(by0 * sy)),
                    min(W, int(bx1 * sx)), min(H, int(by1 * sy)))
        band = _gray(arr[band_box[1]:band_box[3], band_box[0]:band_box[2]])

        out = {}
        for name, tpl in self._tpl.items():
            # 分辨率变化时模板等比缩放
            th = max(8, int(round(tpl.shape[0] * sy)))
            tw = max(8, int(round(tpl.shape[1] * sx)))
            t = tpl
            if (th, tw) != tpl.shape:
                t = _gray(np.asarray(
                    Image.fromarray(tpl.astype(np.uint8)).resize((tw, th), Image.LANCZOS)))
            m = self._mask[name]
            if m.shape != t.shape:
                m = np.asarray(Image.fromarray((m * 255).astype(np.uint8))
                               .resize((tw, th), Image.NEAREST)).astype(np.float32) / 255.0
            scores, ys, xs = masked_zncc_map(band, t, m)
            if scores is None:
                out[name] = {"found": False, "score": 0.0, "x": 0, "y": 0,
                             "reason": "条带小于模板"}
                continue
            k = int(np.argmax(scores))
            iy, ix = divmod(k, scores.shape[1])
            score = float(scores[iy, ix])
            # 模板中心 -> 屏幕坐标
            cx = band_box[0] + int(xs[ix]) + tw // 2
            cy = band_box[1] + int(ys[iy]) + th // 2
            out[name] = {"found": score >= self.threshold, "score": round(score, 4),
                         "x": cx, "y": cy, "label": ICON_LABEL.get(name, name)}
        return out

    def locate(self, name, shot=None):
        return self.locate_all(shot).get(name, {"found": False, "score": 0.0})

    def present(self, shot=None):
        """当前这帧里实际存在哪些图标（按 x 排序返回）。"""
        r = self.locate_all(shot)
        got = [(v["x"], k) for k, v in r.items() if v["found"]]
        return [k for _, k in sorted(got)]

    def detect_world_hud(self, img=None):
        """轻量判定是否处于世界主界面。返回 in_world = True / False / **None(判不了)**。

        复用 activity / guide 两张世界顶栏模板：任一得分 >= THRESHOLD 即 in_world。

        None 的意义：模板没加载（PIL 缺失时 __init__ 直接 return，_tpl 为空）或者
        抓屏失败。这时**不能返回 False** —— 调用方会把它当成"确定不在世界"，
        于是登录后被一道弹层永久卡住，还查不出原因。允许沉默失败，不允许说谎。
        img 为 (H, W, 3) uint8 时不抓屏，方便离线单测。不引入新依赖。
        """
        scores = {"activity": 0.0, "guide": 0.0}
        if not self._tpl:
            return {"in_world": None, "scores": scores, "err": "模板未加载（PIL 不可用？）"}
        try:
            located = self.locate_all(img=img) if img is not None else self.locate_all()
        except Exception as e:
            return {"in_world": None, "scores": scores, "err": type(e).__name__}
        for name in ("activity", "guide"):
            v = located.get(name) or {}
            try:
                scores[name] = float(v.get("score") or 0.0)
            except Exception:
                scores[name] = 0.0
        in_world = any(scores[n] >= self.threshold for n in ("activity", "guide"))
        return {"in_world": bool(in_world), "scores": scores}

    def tap(self, name, shot=None, jitter=3):
        """定位到 name 再点它**实际匹配到的位置**。找不到就不点，返回 found=False。"""
        r = self.locate(name, shot)
        if not r.get("found"):
            return {"ok": False, **r, "reason": "未匹配到图标，未点击"}
        import random
        x = r["x"] + random.randint(-jitter, jitter)
        y = r["y"] + random.randint(-jitter, jitter)
        subprocess.run([ADB, "-s", SERIAL, "shell", f"input tap {x} {y}"],
                       capture_output=True, timeout=20)
        return {"ok": True, "tapped": [x, y], **r}


def main(argv):
    loc = HudLocator()
    shot = None
    do_tap = None
    as_json = "--json" in argv
    for i, a in enumerate(argv):
        if a == "--shot" and i + 1 < len(argv):
            shot = argv[i + 1]
        if a == "--tap" and i + 1 < len(argv):
            do_tap = argv[i + 1]

    if do_tap:
        print(json.dumps(loc.tap(do_tap, shot), ensure_ascii=False))
        return 0

    r = loc.locate_all(shot)
    if as_json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print("HUD 图标定位（阈值 %.2f）" % loc.threshold)
        for name in ICONS:
            v = r[name]
            mark = "✓" if v["found"] else "✗"
            print("  %s %-9s %-5s score=%.3f  (%d,%d)" %
                  (mark, name, ICON_LABEL[name], v["score"], v["x"], v["y"]))
        print("  当前存在的图标:", " / ".join(loc.present(shot)) or "(无)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


# =====================================================================
# 配方弹窗「建造/制作」按钮定位
# =====================================================================
# 为什么不能用固定坐标：弹窗锚点会变，实测 2 列页按钮在 (1433,690)、
# 科技页在 (1717,671)，x 差 284px；而且按钮文字/颜色随材料是否足够变化。
#
# 颜色差异非常干净（实测采样）：
#   可用「建造」  (226,196,106) sat=120  橄榄黄
#   禁用「材料不足」(115,115,115) sat=0    中性灰
#
CONFIRM_BAND = (1150, 540, 2050, 810)     # 弹窗底部横条搜索区（基准坐标）


def _find_bar(arr, band, kind):
    """在 band 里找一条**连续**的横向按钮条。返回 bbox 或 None。

    必须按"连续段"判定，不能取 mask 的 min/max —— 否则左边背景里一块受光的
    石头/植物也会满足颜色条件，把 bbox 拉宽（实测把 1156 拉扯进来，真按钮从 1327 起）。
    """
    x0, y0, x1, y1 = band
    sub = arr[y0:y1, x0:x1].astype(np.int16)
    r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    if kind == "enabled":
        # 实测按钮色 (226,196,106)：偏黄、r 明显大于 g 和 b
        m = (r > 195) & (g > 160) & (b < 150) & ((r - g) > 15) & ((r - b) > 90)
    else:
        mx = np.maximum(np.maximum(r, g), b)
        mn = np.minimum(np.minimum(r, g), b)
        m = ((mx - mn) < 22) & (r > 95) & (r < 165)

    runs = []                      # [(y, xs, xe)]
    for yy in range(m.shape[0]):
        idx = np.where(m[yy])[0]
        if len(idx) < 140:
            continue
        brk = np.where(np.diff(idx) > 45)[0]   # 按钮上的文字会把色块打断，实测断口最大 38px
        starts = np.r_[idx[0], idx[brk + 1]]
        ends = np.r_[idx[brk], idx[-1]]
        for a, e in zip(starts, ends):
            if e - a + 1 >= 140:
                runs.append((yy, int(a), int(e)))
    if not runs:
        return None

    # 相邻且左右边界接近的行归成同一块
    runs.sort()
    groups, cur = [], [runs[0]]
    for it in runs[1:]:
        py, pa, pe = cur[-1]
        if it[0] - py <= 3 and abs(it[1] - pa) < 30 and abs(it[2] - pe) < 30:
            cur.append(it)
        else:
            groups.append(cur); cur = [it]
    groups.append(cur)

    gbest = max(groups, key=lambda gr: (gr[-1][0] - gr[0][0] + 1) * (max(t[2] for t in gr) - min(t[1] for t in gr) + 1))
    ys = [t[0] for t in gbest]
    ax0 = min(t[1] for t in gbest); ax1 = max(t[2] for t in gbest)
    return (ax0 + x0, min(ys) + y0, ax1 + x0, max(ys) + y0)



# ---- 背景上下文门槛 ----
# 橄榄黄/灰 这种"牌子"是游戏里的**通用组件**（教学、退出、返回登录、领奖、建造都用同一套图形），
# 单靠颜色+形状会误命中。实测：登录标题页上就有一条灰带被判成 disabled 按钮。
# 真「建造/制作」按钮一定压在米色配方弹窗上，假命中压在背景/深色面板上。
#   真按钮 环内米色 = 0.61 / 0.78
#   标题页假命中 环内米色 = 0.07
# 所以再加一道"按钮四周必须是弹窗米色"的门槛。
BG_CREAM_MIN = 0.35

def _ring_cream(arr, box, pad=20, inner=6):
    """按钮外围一圈里"弹窗米色"像素的占比（挖掉按钮本体+内边距，避开描边/阴影）。

    弹窗米色实测 ≈ (185,165,143)，不是纯白，所以阈值要比直觉的低。
    """
    x0, y0, x1, y1 = box
    ox0, oy0 = max(0, x0 - pad), max(0, y0 - pad)
    ox1, oy1 = min(arr.shape[1], x1 + pad), min(arr.shape[0], y1 + pad)
    sub = arr[oy0:oy1, ox0:ox1].astype(np.int16)
    m = np.ones(sub.shape[:2], bool)
    m[max(0, y0 - inner - oy0):(y1 - oy0 + inner),
      max(0, x0 - inner - ox0):(x1 - ox0 + inner)] = False
    ring = sub[m]
    if len(ring) == 0:
        return 0.0
    r, g, b = ring[:, 0], ring[:, 1], ring[:, 2]
    cream = (r > 170) & (g > 148) & (b > 120) & (r >= g) & (g >= b) & ((r - b) > 20) & ((r - b) < 70)
    return float(cream.mean())


def find_confirm(shot=None, band=CONFIRM_BAND):
    """定位配方弹窗底部的「建造/制作」按钮。

    返回 {'found','state','x','y','w','h','box'}：
      state='enabled'  → 材料够，可点
      state='disabled' → 材料不足（按钮显示"材料不足"），点它没意义
    弹窗没开 / 没找到 → found=False

    两个状态都找，谁的面积大用谁；同面积优先 enabled（避免把灰底误判）。
    """
    if shot is None:
        arr = _screencap()
    else:
        arr = np.asarray(Image.open(shot).convert("RGB"))
    H, W = arr.shape[:2]
    sx, sy = W / SCREEN_BASE[0], H / SCREEN_BASE[1]
    bd = (max(0, int(band[0] * sx)), max(0, int(band[1] * sy)),
          min(W, int(band[2] * sx)), min(H, int(band[3] * sy)))

    cands = []
    for kind in ("enabled", "disabled"):
        box = _find_bar(arr, bd, kind)
        if box:
            w, h = box[2] - box[0], box[3] - box[1]
            if w >= 150 and h >= 25:
                cands.append((w * h, kind, box))
    if not cands:
        return {"found": False, "state": None, "x": 0, "y": 0, "w": 0, "h": 0, "box": None}
    cands.sort(key=lambda t: (-t[0], 0 if t[1] == "enabled" else 1))
    # 背景门槛：按钮四周必须像配方弹窗（米色），否则认为是背景里的同形状杂块
    kept = []
    for area, kind, box in cands:
        cr = _ring_cream(arr, box)
        if cr >= BG_CREAM_MIN:
            kept.append((area, kind, box, cr))
    if not kept:
        return {"found": False, "state": None, "x": 0, "y": 0, "w": 0, "h": 0,
                "box": None, "bg_cream": 0.0,
                "reason": "找到同色块但不是压在米色弹窗上(背景不符)"}
    kept.sort(key=lambda t: (-t[0], 0 if t[1] == "enabled" else 1))
    _, kind, box, bgc = kept[0]
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    return {"found": True, "state": kind, "x": cx, "y": cy,
            "w": box[2] - box[0], "h": box[3] - box[1], "box": list(box),
            "bg_cream": round(bgc, 2)}


def tap_confirm(shot=None, require_enabled=True, jitter=3):
    """找到「建造/制作」按钮再点。require_enabled=True 时禁用态不点。"""
    r = find_confirm(shot)
    if not r["found"]:
        return {"ok": False, **r, "reason": "未找到制作按钮"}
    if require_enabled and r["state"] != "enabled":
        return {"ok": False, **r, "reason": "按钮为禁用态(材料不足)，未点击"}
    import random
    x = r["x"] + random.randint(-jitter, jitter)
    y = r["y"] + random.randint(-jitter, jitter)
    subprocess.run([ADB, "-s", SERIAL, "shell", f"input tap {x} {y}"],
                   capture_output=True, timeout=20)
    return {"ok": True, "tapped": [x, y], **r}
