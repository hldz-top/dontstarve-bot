"""DEPRECATED: 固定宏技能已让位给 task_planner + craft_skill/move_skill。

本文件保留，只为历史文档（notes/13e 等）的引用不断。不要再往这里加制作步骤。

技能层：把"多步流程"固化成宏，让决策模型只选技能、不编排步骤。

为什么需要这层
--------------
jev-1.14 实测：让它一次输出 N 步计划时，N 个问题都会得到**同一个动作**
（它看不到"第 1 步执行后状态会变"）。而每次都只选 1 步 → 每 tick 一次调用 → 2 s/动作。

技能层把这件事反过来：**序列在代码里确定，模型只选"做哪件事"**。
一次调用 → 一个技能 → 执行器跑它的固定步骤，摊薄延迟。
"""
import json, os

# name -> (描述, [动作序列])
SKILLS = {
    "看指南并跟进任务": ("打开冒险指南，点第一条任务的『前往』看目标详情，然后关掉；用于确定下一步做什么",
                   ["open_guide", "goto_guide_task", "close_panel"]),
    "查看任务列表":   ("打开任务面板看已接/可接任务，然后关掉",
                   ["open_quest", "close_panel"]),
    "查看背包":      ("打开背包确认手上有什么，然后关掉",
                   ["open_bag", "close_panel"]),
    "打开地图":      ("打开家园地图，看能不能传送到家园之门或仓库",
                   ["open_map"]),
    "采集附近资源":   ("与身边最近的对象互动采集（连续几次），用于获取花草/石头等",
                   ["interact", "interact", "interact"]),
    "砍伐资源":      ("对身边的树/矿砍伐采集，连续几次",
                   ["chop", "chop", "chop"]),
    "去沙盒世界":     ("先开地图，再点家园之门进入沙盒世界选择",
                   ["open_map", "enter_gate"]),
    "打开活动中心":   ("打开活动中心看当前活动（内有充值入口，只看不点）",
                   ["open_activity", "close_panel"]),
    "领取活跃度宝箱":  ("打开活跃度宝箱面板领取可领的奖励，然后关掉（活跃度攒够才有可领）",
                   ["open_reward", "claim_reward", "close_panel"]),
    "什么都不做":     ("原地等待一个周期，让游戏状态自然推进",
                   ["idle"]),
}

def names():
    return sorted(SKILLS.keys())

def describe():
    return {k: v[0] for k, v in SKILLS.items()}

def steps(skill):
    return list(SKILLS[skill][1]) if skill in SKILLS else []

def to_json(path=None):
    path = path or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "config", "skills.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({k: {"desc": v[0], "steps": v[1]} for k, v in SKILLS.items()},
                  f, ensure_ascii=False, indent=2)
    return path

if __name__ == "__main__":
    for k in names():
        print(f"  {k:<14} -> {SKILLS[k][1]}")
    print("写出:", to_json())
