---
trigger: always_on
description: 饥荒新家园自动化仓的常驻红线。打开仓库即生效；细则只以根目录 AGENTS.md 为准。
---

# dontstarve 常驻红线

打开本仓库就生效。完整边界、分层和命令以根目录 `AGENTS.md` 为唯一事实来源。这里只重复会拒合 PR 的部分，不另写一套。

## 先看哪

- 改现役代码、补单测、提 PR：`.agents/skills/dontstarve-dev/SKILL.md`
- 改 `config/coords.json`：`.agents/skills/dontstarve-coords-calibration/SKILL.md`
- 要上模拟器：`.agents/skills/dontstarve-live-verify/SKILL.md`。没有人明确允许，就停。

新需求进 v2 神经栈（`sensory` / `reflex_shield` / `muscle_memory` / `skill_pack` / `hippocampus` / `cortex` / `run_brain`）。不要往 v1 的 `campaign.py`、`rule_engine.py`、`loop.py`、`policy.py` 上堆功能。

## 禁区文件

未获 `@hldz-top` 明确批准，不要改：

- `config/coords.json` 里任何 `verified: true`（尤其 `craft_slot_6` 必须保持 `false`）
- `AGENTS.md`、`.agents/`、`.github/` 里的协作红线与门禁

## 十条红线（触碰即拒合）

1. 不点付费和敏感入口：`craft_slot_6`（商店地皮，永久 `verified: false`）、商城、充值、`submit_material`。
2. 不盲猜、不伪造 `config/coords.json` 的 `verified: true`。
3. 不向公开仓提交逆向笔记、二进制解包产物或个人绝对路径。
4. 不自动化删档/新建档，不加网络断线重连 watchdog。
5. 零注入：不注入游戏进程，不在模拟器里装悬浮 APK。生产路径 `allow_discover=False`，`discover()` 守 300 秒冷却。HUD 只读宿主机上的 `config/hud_state.json` 与 `config/hud_events.jsonl`。
6. `BOT_MODE=prod`（默认）不向外部 LLM 发送任何截图。
7. `OPENCODE_GO_KEY`、`JEV_KEY` 只走环境变量，不硬编码，不进仓，不进日志和 HUD。
8. 入库记 `min(bag_drop, house_gain)`。背包减了但仓库没涨，不算入库。
9. `ts/clock.py` 按真实扇区漆色动态扫描。不写死单一季节的夜界角度；底部「1天/2天」不是指针。
10. 没有人明确允许，不对模拟器做任何自动操作。

## 合入门禁

- 禁直推 `main`。分支用 `feat/`、`fix/`、`calib/`、`docs/`、`hud/`，PR 给 `@hldz-top`。
- 提 PR 前跑全量离线单测，退出码必须是 0，并把命令输出和风险写进 PR：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

CI 还会卡住 `craft_slot_6.verified == false`、真实密钥形态，以及 `AGENTS.md` / `CLAUDE.md` / 三个技能文件缺失。
