"""DEPRECATED: 请改用 `python3 ts/loop.py --campaign wood_20_stacks` 与 ts/skill_pack.py 的 WoodcutSkill。

按"砍伐键亮不亮"闭环砍树（不依赖距离计算）。

实测（2026-12-02）：按距离走位经常把人带走样；但**按钮可用性是权威信号**：
  · 砍伐键亮着 → 在范围内，可以砍
  · 砍伐键暗着 → 太远或没有目标，朝最近的树走一小步再试
"""
import time


def btn_state(img, name="chop"):
    """返回 (位置, 是否可用)。可用 = 按钮中心不是灰暗色。"""
    import numpy as np
    import buttons as BTN
    got = BTN.locate_tpl(img, names=[name], thr=0.4).get(name)
    if not got:
        return None, False
    a = np.asarray(img).astype(int)
    x, y = got[0], got[1]
    patch = a[max(0, y - 18):y + 18, max(0, x - 18):x + 18]
    mean = float(patch.reshape(-1, 3).mean())
    return (x, y), mean > 90        # 暗 < 90 视为禁用


def step_toward(coords, cur, target, push=0.35):
    """朝目标迈一小步（直接算摇杆，不做闭环判断）。"""
    import math
    import actions as A
    px, pz = cur[0], cur[2]
    dx, dz = target[0] - px, target[2] - pz
    n = math.hypot(dx, dz) or 1.0
    ux, uy = dx / n, -dz / n
    cx, cy = coords.get("joystick_center")[0], coords.get("joystick_center")[1]
    radius = 150
    A.swipe((cx, cy), (int(cx + ux * radius * push), int(cy + uy * radius * push)), 380)
    time.sleep(0.55)


def chop_nearest(read_state, pos_fn, inv_fn, tap_fn, coords, log=print,
                 max_approach=14, max_chops=18):
    """砍最近的一棵树并把它周围的木头捡掉。返回 (是否砍倒, 拿到数)。"""
    import hud_locator as H
    before = (inv_fn() or {}).get("log") or 0
    for _ in range(max_approach):
        st = read_state()
        ts = sorted([r for r in (st.get("nearby") or []) if "evergreen" in (r.get("prefab") or "")],
                    key=lambda r: r.get("dist", 1e9))
        if not ts:
            return False, 0
        t = ts[0]
        pos_, ok = btn_state(H._screencap(), "chop")
        if ok:
            break
        p = pos_fn()
        if p is None:
            return False, 0
        step_toward(coords, p, (t["x"], 0, t["z"]))
    else:
        return False, 0

    # 已经在范围内：砍到按钮变暗（树倒了）或次数用尽
    chops = 0
    for _ in range(max_chops):
        pos_, ok = btn_state(H._screencap(), "chop")
        if not ok:
            break
        tap_fn(pos_[0], pos_[1])
        chops += 1
        time.sleep(0.75)
    # 捡木头：只用实测可用的互动位置
    for _ in range(25):
        st = read_state()
        logs = [x for x in (st.get("nearby") or [])
                if (x.get("prefab") or "") == "log" and x.get("dist", 99) < 3.0]
        if not logs:
            break
        for p in ((1980, 845), (1935, 835)):
            tap_fn(*p)
            time.sleep(0.5)
    after = (inv_fn() or {}).get("log") or 0
    return chops > 0, max(0, after - before)
