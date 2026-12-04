"""种树：背包 → 单击物品 → 「栽种」 → 放置模式 → ✓ 确认。

实测流程（2026-12-01）：
  1. 开背包 (2112,347)
  2. 单击物品格子 → 弹出菜单（栽种/拆分/丢弃）
  3. 点「栽种」(2005,154) → 进入放置模式：显示「剩余N」+ 方向箭头 + 红X / 灰✓
  4. 点 ✓ 确认 → 背包里该物品 -1，地上出现已栽种对象

⚠️ 确认键位置随放置点移动，必须实时定位：
   红 X 可以用颜色稳定找到，✓ 就在它右侧 ~165px；
   再用模板 `assets/hud/btn_plant_ok.png` 在 X 右侧局部窗口里精确定位（实测 score 0.85）。
⚠️ 放置点会留在原地：角色走远再点 ✓ 会失败，所以必须原地立刻确认。
"""
import time

BAG_BTN = (2112, 347)
MENU_PLANT = (2005, 154)      # 物品菜单里的「栽种」
X_OFFSET = 165                # ✓ 相对红 X 的水平偏移


def _find_cancel(img):
    import numpy as np
    a = np.asarray(img).astype(int)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    m = (r > 150) & (g < 90) & (b < 90)
    ys, xs = np.nonzero(m)
    if len(xs) <= 200:
        return None
    return int(xs.mean()), int(ys.mean())


def plant_once(tap_fn, grab_fn, read_inventory, cell, prefab="pinecone", log=print):
    """cell 是背包里该物品格子的屏幕坐标 (x, y)。返回 {ok, before, after}。"""
    before = (read_inventory() or {}).get(prefab)
    tap_fn(*BAG_BTN)
    time.sleep(1.7)
    tap_fn(*cell)
    time.sleep(1.2)
    tap_fn(*MENU_PLANT)
    time.sleep(2.0)
    img = grab_fn()
    x = _find_cancel(img)
    if not x:
        return {"ok": False, "reason": "没进入放置模式（找不到红X）", "before": before}
    ok_pos = None
    try:
        import buttons as BTN
        roi = (max(0, x[0] + 80), max(0, x[1] - 90),
               min(2400, x[0] + 280), min(1080, x[1] + 90))
        got = BTN.locate_tpl(img, names=["plant_ok"], roi=roi)
        if got.get("plant_ok"):
            ok_pos = got["plant_ok"][:2]
    except Exception:
        ok_pos = None
    tap_fn(*(ok_pos or (x[0] + X_OFFSET, x[1])))
    time.sleep(2.5)
    after = (read_inventory() or {}).get(prefab)
    ok = (before is not None and after is not None and after == before - 1)
    log("[plant] %s %s -> %s %s" % (prefab, before, after, "OK" if ok else "失败"))
    return {"ok": ok, "before": before, "after": after, "confirm": ok_pos}


def main():
    import argparse, sys, os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import actions as A, gamestate_fast as GS, hud_locator as H
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefab", default="pinecone")
    ap.add_argument("--cell", default="1740,225", help="背包里物品格子的像素坐标 x,y")
    a = ap.parse_args()
    cx, cy = [int(v) for v in a.cell.split(",")]
    r = plant_once(A.tap, H._screencap,
                   lambda: (GS.read_states(allow_discover=False, inventory=True) or {}).get("inventory"),
                   (cx, cy), prefab=a.prefab)
    print(r)
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
