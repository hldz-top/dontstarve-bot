"""用游戏自带寻路移动（比手搓摇杆可靠得多）。

实测（2026-12-02）：
  小地图(2140,115) 打开家园地图 → 点底栏定位键 → 弹出「是否寻路前往修复建筑？」
  → 点「前往」→ **角色自动跑过去**（4 秒移动 19 格）。
  同一次里坐标从 (-27,-1.5) 直接到 (-25.9,17.7)，比 walk_to 稳太多。

底栏定位键（家园地图，实测）：
  家园之门 (344,850) / 仓库 (610,850) / 老旧衣柜 (860,850)
确认框「前往」在 (1426,604)。

以后所有"走到某个建筑"的需求优先用这个，别自己绕障。
"""
import time

MAP_BTN = (2140, 115)          # 右上小地图

LOCATORS = {
    "gate": (344, 850),        # 家园之门 → **打开沙盒世界选择面板**（不是寻路）
    "storage": (610, 850),     # 仓库
    "wardrobe": (860, 850),    # 老旧衣柜（破损建筑）→ 弹「是否寻路前往修复建筑？」
}
# 只有建筑类定位键会弹寻路确认；家园之门是开面板，不能套用 DLG_GO
TRAVEL_KEYS = ("storage", "wardrobe")

DLG_GO = (1426, 604)           # 「是否寻路前往修复建筑？」→ 前往
DLG_CANCEL = (730, 604)        # 取消


def travel(tap_fn, key="wardrobe", pause=1.8, settle=4.0, log=print):
    """打开地图 → 点定位键 → 确认前往。返回 {ok, key}。"""
    pos = LOCATORS.get(key)
    if not pos:
        return {"ok": False, "reason": "未知定位键: %s" % key}
    tap_fn(*MAP_BTN); time.sleep(pause)
    tap_fn(*pos); time.sleep(pause)
    if key not in TRAVEL_KEYS:
        # 家园之门这类是"开面板"，不点前往
        return {"ok": True, "key": key, "panel": True}
    tap_fn(*DLG_GO); time.sleep(settle)
    log("[travel] 已寻路前往 %s" % key)
    return {"ok": True, "key": key}


def main():
    import argparse, os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import actions as A, gamestate_fast as GS, screen_guard as SG
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", default="wardrobe", choices=sorted(LOCATORS))
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    def pos(): return (GS.read_states(allow_discover=False) or {}).get("position")
    SG.ensure_no_panel(tap_fn=A.tap)
    print("前", pos())
    if a.dry:
        print("dry: 只显示定位键", LOCATORS[a.key]); return 0
    r = travel(A.tap, a.key)
    for i in range(4):
        time.sleep(2); print(" t=%ds" % ((i + 1) * 2), pos())
    print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
