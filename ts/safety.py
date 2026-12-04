"""保命策略：血量/理智/饥饿过低就撤离回家。

依据（2026-12-01 真机，血泪）：
  理智掉到个位数 → 刷「爬行暗影怪」→ HP 从 140 掉到 0 死亡，存活 4 天。
  游戏教程原文：「理智值过低会让你看见可怕的怪物」「采集花朵是舒缓精神的好办法」。

家园实测会回属性（hp 每 6s +10，饥饿/理智回满），所以撤离点选家园最稳。
撤离路径（已验证）：
  顶栏『回家』(1910,42) → 确认框『确定』(1426,610) → 加载 ~30s → 家园 (0,0,8)
"""
import time

# 阈值：留出反应余量，别等真的危险了才跑
THRESHOLDS = {"sanity": 45, "health": 60, "hunger": 25}

BTN_HOME = (1910, 42)
DLG_OK = (1426, 610)
DLG_CANCEL = (1122, 610)


def check(stats):
    """返回 (need_retreat, reason)。stats 是 read_states() 的返回值。"""
    if not isinstance(stats, dict):
        return False, None
    if not stats.get("in_world"):
        return False, None
    for k, lim in THRESHOLDS.items():
        v = stats.get(k)
        if v is None or v < 0:
            continue
        if v <= lim:
            return True, "%s=%s ≤ %s" % (k, v, lim)
    return False, None


def go_home(tap_fn, pause=1.8, wait=3.0):
    """点『回家』并确认。调用方自己负责等待加载。"""
    tap_fn(*BTN_HOME)
    time.sleep(pause)
    tap_fn(*DLG_OK)
    time.sleep(wait)
    return True


def guard(stats, tap_fn, log=print):
    """一步到位：需要撤离就撤离。返回 (retreated, reason)。"""
    need, reason = check(stats)
    if not need:
        return False, None
    log("[safety] 触发撤离：%s" % reason)
    go_home(tap_fn)
    return True, reason
