"""躲避怪物：识别威胁 → 计算撤离方向 → 走开。

依据（2026-12-01 真机 + 游戏教程原文）：
  - 「靠近怪物、进入黄昏和黑夜会使你损失理智值」→ 怪物是理智杀手
  - 理智过低会刷「爬行暗影怪」，实测把角色从 140 血打到 0 死亡
  - 家园内不掉血，所以**最稳的撤离点是回家园**；其次才是走开

这里只做"走开"这一层（不需要切场景）：
  威胁 = nearby 里 cls=UnitCreature 且距离 < DANGER_RADIUS 的实体
  撤离点 = 以玩家为起点，沿"背离最近威胁"的方向走出去 FLEE_DISTANCE
"""
import math

DANGER_RADIUS = 4.5      # 进入这个范围就算威胁
FLEE_DISTANCE = 9.0      # 撤离点取多远
CREATURE_CLS = ("UnitCreature",)


def dangers(nearby, radius=DANGER_RADIUS, cls=CREATURE_CLS):
    """附近构成威胁的生物，按距离排序。"""
    out = []
    for r in nearby or []:
        if r.get("cls") not in cls:
            continue
        d = r.get("dist")
        if d is None or d > radius:
            continue
        out.append(r)
    out.sort(key=lambda r: r.get("dist", 1e9))
    return out


def flee_target(player, threat, distance=FLEE_DISTANCE):
    """算一个远离 threat 的撤离点（world x,z）。"""
    px, pz = float(player[0]), float(player[2] if len(player) > 2 else player[1])
    tx, tz = float(threat["x"]), float(threat["z"])
    dx, dz = px - tx, pz - tz
    n = math.hypot(dx, dz)
    if n < 1e-6:
        # 重合时随便挑一个方向（用 id 当种子，保证确定性）
        ang = (int(threat.get("id") or 0) % 360) * math.pi / 180.0
        dx, dz, n = math.cos(ang), math.sin(ang), 1.0
    ux, uz = dx / n, dz / n
    return [px + ux * distance, 0.0, pz + uz * distance]


def should_flee(stats, nearby, radius=DANGER_RADIUS, hp_ratio=0.5):
    """要不要跑：附近有威胁，并且（血少 或 威胁不止一个）。返回 (bool, reason)。"""
    ds = dangers(nearby, radius=radius)
    if not ds:
        return False, None
    hp = (stats or {}).get("health")
    if hp is not None and hp >= 0 and hp <= 100 * hp_ratio and hp <= 70:
        return True, "血量 %s 偏低且附近有 %s" % (hp, ds[0].get("prefab"))
    if len(ds) >= 2:
        return True, "附近有 %d 个威胁" % len(ds)
    d = ds[0].get("dist")
    if d is not None and d <= radius * 0.5:
        return True, "%s 贴脸 dist=%.1f" % (ds[0].get("prefab"), d)
    return False, None


def avoid(read_state, move, log=print, max_attempts=2):
    """实际执行躲避：算撤离点 → 走过去。返回 (acted, reason)。"""
    st = read_state() or {}
    if not st.get("in_world"):
        return False, "不在世界"
    pos = st.get("position")
    near = st.get("nearby") or []
    need, why = should_flee(st, near)
    if not need:
        return False, None
    for i in range(max_attempts):
        ds = dangers(near)
        if not ds:
            return True, "已脱离威胁"
        target = flee_target(pos, ds[0])
        log("[threat] %s → 撤到 (%.1f, %.1f)" % (why, target[0], target[2]))
        move.walk_to(lambda: (read_state().get("position")), target,
                     arrive_dist=1.5, max_steps=8)
        st = read_state() or {}
        pos = st.get("position")
        near = st.get("nearby") or []
        if not dangers(near):
            return True, "已脱离威胁"
    return True, why


def main():
    import argparse, sys, os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import actions as A, gamestate_fast as GS, move_skill as MS
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--run", action="store_true")
    a = ap.parse_args()
    read_state = lambda: GS.read_states(allow_discover=False, units=True) or {}
    st = read_state()
    ds = dangers(st.get("nearby") or [])
    print("威胁 %d 个: %s" % (len(ds), [(r.get("prefab"), round(r.get("dist", -1), 1)) for r in ds[:5]]))
    print("是否撤离:", should_flee(st, st.get("nearby") or []))
    if a.run:
        move = MS.MoveSkill(A.Coords(), swipe_fn=A.swipe)
        print(avoid(read_state, move))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
