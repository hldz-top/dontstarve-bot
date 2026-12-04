"""三道硬闸：动作白名单、付费/不可逆黑名单、停止条件。
决策层的选择必须再过一遍这里，模型无权越过。
"""
import time

# 任何情况下都不允许进入的动作/面板（模型没有机会选到，这里是二次保险）
FORBIDDEN = {"open_shop", "buy", "recharge", "delete_item", "settings_account", "unbind"}

class Guard:
    def __init__(self, max_ticks=600, max_fail=5, max_minutes=30, max_same=3):
        self.max_ticks = max_ticks; self.max_fail = max_fail
        self.max_minutes = max_minutes; self.max_same = max_same
        self.t0 = time.time(); self.ticks = 0
        self.fail = 0; self.same = 0; self.last = None
        self.stop_reason = None

    def check_before(self, name, actions):
        if self.stop_reason: return False, self.stop_reason
        if name in FORBIDDEN: return False, f"黑名单动作: {name}"
        if name not in actions: return False, f"不在白名单: {name}"
        if (time.time()-self.t0)/60 > self.max_minutes: return False, "超时"
        if self.ticks >= self.max_ticks: return False, "达 tick 上限"
        if self.same >= self.max_same: return False, f"同一动作连续 {self.same} 次"
        return True, None

    def record(self, name, ok):
        self.ticks += 1
        self.same = self.same + 1 if name == self.last else 0
        self.last = name
        if ok: self.fail = 0
        else:
            self.fail += 1
            if self.fail >= self.max_fail: self.stop_reason = f"连续失败 {self.fail} 次"

    def stop(self, reason):
        self.stop_reason = reason
