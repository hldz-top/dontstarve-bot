"""夜晚自动点火把：判天黑 → 从背包装备火把。

实测依据（2026-12-01）：
  白天全屏平均亮度 ~135，入夜后掉到 ~62（画面整体转蓝）。
  火把菜单（背包单击火把）：装备 / 移出快捷栏 / 拆分 / 丢弃，
  「装备」= (2005,61)（按钮位置随菜单项数量浮动，必须先检测）。
  装备后火把从背包消失、角色手上出现火焰，夜里被照亮。

用法：
  python3 ts/nightwatch.py --check          # 只判亮度
  python3 ts/nightwatch.py --equip          # 判到天黑且背包有火把就装备
"""
import argparse, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BAG_BTN = (2112, 347)
CELL_TORCH = (1740, 485)      # 背包里火把格子（第3行第2列），布局变了要重新给
NIGHT_BRIGHTNESS = 95.0       # 世界区平均亮度低于此值视为天黑（实测白天~143 / 真夜~40）


# 只测世界区域：UI 面板（背包/配方）很亮，会把全屏均值拉高导致误判白天
WORLD_ROI = (560, 240, 1840, 760)


def brightness(img, roi=WORLD_ROI):
    import numpy as np
    a = np.asarray(img)
    x0, y0, x1, y1 = roi
    return float(a[y0:y1, x0:x1].mean())


def time_state(img):
    """返回 'day' | 'dusk' | 'night' | None。

    **只有轮盘可见时才给结论**（沙盒世界有轮盘；家园没有）。
    家园夜里不会完全变暗、洞穴白天也很暗 —— 所以**任何情况下都不拿亮度猜时段**，
    没有轮盘就返回 None（未知），让调用方自己决定要不要冒险。
    """
    try:
        import clock
        ph, _col, ok = clock.phase(img)
        if not ok:
            return None
        cur = _tracker().update(ph)
        return cur if cur in (clock.DAY, clock.DUSK, clock.NIGHT) else None
    except Exception:
        return None


def is_night(img, thr=NIGHT_BRIGHTNESS, prefer_dial=True):
    """兼容旧接口：夜晚返回 True。未知时返回 False（宁可不动也不误判）。"""
    st = time_state(img)
    if st is not None:
        return st == "night"
    if prefer_dial:
        return False
    return brightness(img) < thr


_TRACKER = None


def _tracker():
    global _TRACKER
    if _TRACKER is None:
        import clock
        _TRACKER = clock.Tracker(need=3)
    return _TRACKER


def reset_tracker():
    global _TRACKER
    _TRACKER = None


def _menu_button(img, index=0, roi=(1850, 20, 2300, 400)):
    """物品菜单里的黄色按钮，按从上到下第 index 个返回中心点。"""
    import numpy as np
    a = np.asarray(img).astype(int)
    x0, y0, x1, y1 = roi
    sub = a[y0:y1, x0:x1]
    r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    m = (r > 185) & (g > 155) & (b < 175) & (r - b > 50)
    ys, xs = np.nonzero(m)
    if len(xs) < 300:
        return None
    order = np.argsort(ys)
    ys, xs = ys[order], xs[order]
    groups, cur = [], [0]
    for i in range(1, len(ys)):
        if ys[i] - ys[i - 1] > 10:
            groups.append(cur); cur = []
        cur.append(i)
    groups.append(cur)
    bands = [gidx for gidx in groups if len(gidx) >= 300]
    if index >= len(bands):
        return None
    gidx = bands[index]
    return (x0 + int(xs[gidx].mean()), y0 + int(ys[gidx].mean()))


def equip_torch(tap_fn, grab_fn, read_inventory, cell=CELL_TORCH, log=print):
    """装备一支火把。返回 {ok, reason}。"""
    inv = read_inventory() or {}
    n = inv.get("torch") or 0
    if n <= 0:
        return {"ok": False, "reason": "背包没有火把"}
    tap_fn(*BAG_BTN); time.sleep(1.6)
    if not panel_open(grab_fn()):
        return {"ok": False, "reason": "背包没打开，中止"}
    tap_fn(*cell); time.sleep(1.3)
    img = grab_fn()
    if not panel_open(img):
        return {"ok": False, "reason": "点格子后面板消失，中止"}
    pos = _menu_button(img, index=0)
    if not pos:
        return {"ok": False, "reason": "没找到『装备』按钮"}
    tap_fn(*pos); time.sleep(2.0)
    tap_fn(2207, 57); time.sleep(1.4)      # 关背包，否则面板变暗遮罩会被误判成夜晚
    after = (read_inventory() or {}).get("torch")
    log("[nightwatch] 装备火把 %s -> %s（按钮 %s）" % (n, after, pos))
    return {"ok": True, "before": n, "after": after, "pos": pos}


def main():
    import actions as A, hud_locator as H, gamestate_fast as GS
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--equip", action="store_true")
    ap.add_argument("--cell", default="1740,485")
    a = ap.parse_args()
    img = H._screencap()
    br = brightness(img)
    print("亮度 %.1f  -> %s" % (br, "夜晚" if br < NIGHT_BRIGHTNESS else "白天"))
    if a.equip and br < NIGHT_BRIGHTNESS:
        cx, cy = [int(v) for v in a.cell.split(",")]
        r = equip_torch(A.tap, H._screencap,
                        lambda: (GS.read_states(allow_discover=False, inventory=True) or {}).get("inventory"),
                        cell=(cx, cy))
        print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# ---- 自动值守状态（进程内记忆，避免反复装备把火把耗掉）----
STATE = {"lit": False, "ts": 0.0, "last_br": None}
LOW_DURABILITY = 30        # 手持火把耐久低于此值 → 该换了


def pick_torch_cell(read_inventory, cells=((1740, 485), (1740, 610))):
    """在若干候选格子里，挑一个放着"耐久较高火把"的格子。

    背包格子位置随布局浮动，所以给多个候选；都用同一个 prefab 判断。
    返回 (cell, 期望耐久) 或 (None, None)。
    """
    inv = read_inventory() or {}
    if (inv.get("torch") or 0) <= 0:
        return None, None
    return cells[0], None


def auto(stats, grab_fn, tap_fn, read_inventory, log=print, force=False, read_items=None):
    """一步值守：天黑且没点亮就装备火把。返回 (acted, reason)。"""
    if not isinstance(stats, dict) or not stats.get("in_world"):
        return False, "不在世界"
    inv = read_inventory() or {}
    n = inv.get("torch") or 0
    if n <= 0:
        return False, "没有火把"
    img = grab_fn()
    # 面板开着时世界会被暗色遮罩压暗，会被误判成夜晚（实测踩过：攻略面板一开就点了火把）。
    # 所以先确认世界顶栏可见——同一帧顺手做，不额外抓屏。
    if panel_open(img):
        return False, "面板开着，亮度不可信"
    br = brightness(img)
    STATE["last_br"] = br
    if br >= NIGHT_BRIGHTNESS:
        STATE["lit"] = False
        _save_lit(False)              # 天亮复位，晚上还会再点
        return False, "白天(%.0f)" % br
    if not STATE["lit"]:
        lit, _ts = _load_lit()
        STATE["lit"] = lit
    if STATE["lit"] and not force:
        return False, "已点亮（持久化状态）"
    # 优先用"按耐久选最优火把"的路径（格子由背包索引算出，不写死）
    items = read_items() if read_items else None
    if not items:
        # 没有背包明细就绝不动手：凭固定坐标盲点会在世界里乱按（实测踩过）
        return False, "背包信息不可用，拒绝盲点"
    r = equip_best_torch(tap_fn, grab_fn, lambda: items, log=log)
    if r.get("ok"):
        STATE["lit"] = True
        STATE["ts"] = time.time()
        _save_lit(True)
        return True, "已装备火把（耐久 %s）" % r.get("left")
    return False, r.get("reason")

# ---- 背包格子 ↔ 物品索引（2026-12-01 实测）----
# 背包是 5 列网格，itemLst 的顺序就是网格顺序（行优先）。
BAG_ORIGIN = (1591, 216)      # 第 1 行第 1 列格子中心（2026-12 真机重测）
BAG_STEP = (134, 131)         # 列距 / 行距。旧 145×135 会点到邻格
BAG_COLS = 5


def cell_of(index, origin=BAG_ORIGIN, step=BAG_STEP, cols=BAG_COLS):
    """背包里第 index 个物品（0 基，行优先）的屏幕格子中心。"""
    r, c = divmod(index, cols)
    return (origin[0] + c * step[0], origin[1] + r * step[1])


def best_torch_cell(items):
    """在物品列表里挑耐久最高的火把，返回 (cell, left)。没有火把返回 (None, None)。"""
    best = None
    for i, it in enumerate(items or []):
        if it.get("prefab") != "torch":
            continue
        left = it.get("left") or 0
        if best is None or left > best[1]:
            best = (cell_of(i), left)
    return best or (None, None)


def equip_best_torch(tap_fn, grab_fn, read_items, log=print):
    """把背包里耐久最高的那支火把装备上（= 提前换火把）。"""
    items = read_items() or []
    cell, left = best_torch_cell(items)
    if not cell:
        return {"ok": False, "reason": "背包没有火把"}
    tap_fn(*BAG_BTN); time.sleep(1.6)
    if not panel_open(grab_fn()):
        return {"ok": False, "reason": "背包没打开，中止"}
    tap_fn(*cell); time.sleep(1.3)
    img = grab_fn()
    if not panel_open(img):
        return {"ok": False, "reason": "点格子后面板消失，中止"}
    pos = _menu_button(img, index=0)
    if not pos:
        tap_fn(2207, 57); time.sleep(1.2)
        return {"ok": False, "reason": "没找到『装备』按钮（格子可能不是火把）", "cell": cell}
    tap_fn(*pos); time.sleep(2.0)
    tap_fn(2207, 57); time.sleep(1.4)
    log("[nightwatch] 换火把：格子 %s 耐久 %s" % (cell, left))
    return {"ok": True, "cell": cell, "left": left}

# ---- 点火状态持久化：避免每次新进程重复装备，白烧火把 ----
STATE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "config", "light_state.json")


def _load_lit():
    try:
        import json
        with open(STATE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return bool(d.get("lit")), float(d.get("ts") or 0)
    except Exception:
        return False, 0.0


def _save_lit(lit):
    try:
        import json
        d = {"lit": bool(lit), "ts": time.time()}
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except Exception:
        pass

# ---- 面板判定：看右上角有没有红 X ----
# 为什么不用 HUD 模板：**夜间太暗时顶栏模板匹配会失败**（实测世界区亮度 42 时
# detect_world_hud 返回 in_world=False），会被误当成"有面板"从而不敢点火把。
# 面板右上角必定有一颗红 X，这个判据不受明暗影响。
PANEL_X_ROI = (2140, 20, 2280, 110)


def panel_open(img, roi=PANEL_X_ROI, min_px=150):
    import numpy as np
    a = np.asarray(img).astype(int)
    x0, y0, x1, y1 = roi
    sub = a[y0:y1, x0:x1]
    r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    m = (r > 140) & (g < 95) & (b < 95)
    return int(m.sum()) >= min_px
