"""常驻守卫：任何长任务（采样/采集/建造）都应该挂上它。

**事故背景（2026-12-02）**：验证轮盘时我在沙盒只跑了 `clock.py --sample`，
没有跑 loop，结果角色被猎犬咬死（存活 7 天、承受伤害 152）。
躲避逻辑本身是好的，但它只存在于 loop.py 里——独立脚本等于不设防。

这个模块把"要不要撤"的判定收敛到一处：
  · 血量/理智/饥饿过低（safety）
  · 附近有怪且贴脸/多只/血量低（threat）
两者任一成立就执行 回家 → 确认，并**验证真的走掉了**。
"""
import time

# 撤离阈值（与 safety.py 保持一致）
HP_FLOOR = 60
SANITY_FLOOR = 45
HUNGER_FLOOR = 25
FLEE_RADIUS = 4.5

HOME_BTN = (1910, 42)       # 顶栏「回家」
DLG_OK = (1426, 610)        # 确认框「确定」


def needs_escape(stats, nearby=None, hp_floor=HP_FLOOR, flee_radius=FLEE_RADIUS):
    """返回 (是否需要撤离, 原因)。"""
    st = stats or {}
    hp = st.get("health")
    if hp is not None and 0 <= hp <= hp_floor:
        return True, "血量 %s ≤ %s" % (hp, hp_floor)
    san = st.get("sanity")
    if san is not None and 0 <= san <= SANITY_FLOOR:
        return True, "理智 %s ≤ %s" % (san, SANITY_FLOOR)
    hun = st.get("hunger")
    if hun is not None and 0 <= hun <= HUNGER_FLOOR:
        return True, "饥饿 %s ≤ %s" % (hun, HUNGER_FLOOR)
    try:
        import threat
        need, why = threat.should_flee(st, nearby or [], radius=flee_radius)
        if need:
            return True, why
    except Exception:
        pass
    return False, None


def escape(read_state, tap_fn, log=print, wait=3.5):
    """执行撤离并验证。返回 (是否执行, 原因, 是否真的离开了)。"""
    st = read_state() or {}
    need, why = needs_escape(st, st.get("nearby"))
    if not need:
        return False, None, False
    before = st.get("position")
    log("[guard] 撤离：%s" % why)
    tap_fn(*HOME_BTN)
    time.sleep(1.6)
    tap_fn(*DLG_OK)
    time.sleep(wait)
    after = (read_state() or {}).get("position")
    moved = (before is not None and after is not None and
             (abs(after[0] - before[0]) > 1.0 or abs(after[2] - before[2]) > 1.0))
    return True, why, moved


def attach(read_state, tap_fn, log=print):
    """给长任务用的一步到位接口：需要就撤。"""
    return escape(read_state, tap_fn, log=log)


def main():
    import argparse, os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import actions as A, gamestate_fast as GS
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="真的执行撤离")
    a = ap.parse_args()
    read_state = lambda: GS.read_states(allow_discover=False, units=True) or {}
    st = read_state()
    need, why = needs_escape(st, st.get("nearby"))
    print("血量/理智/饥饿:", st.get("health"), st.get("sanity"), st.get("hunger"))
    print("需要撤离:", need, why)
    if a.run and need:
        print(escape(read_state, A.tap))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
