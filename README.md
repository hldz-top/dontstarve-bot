# 《饥荒：新家园》v2 仿生神经自动化

公开协作仓：[hldz-top/dontstarve-bot](https://github.com/hldz-top/dontstarve-bot)（仅项目协作者可推送、新建分支与合并）。

这是给《饥荒：新家园》用的本机自动化。模拟器里的游戏进程只被只读看内存；点击走已经标定过的坐标。决策按五层拆开，平时不叫模型，叫的时候也只发一小段文本，不发截图。

## 设计要点

- **零截图、少花钱。** 感官、脊髓、小脑、海马体都不调模型。大脑只在没被脊髓插队时慢思考一次，`max_tokens=1024`，用户消息是紧凑 JSON。`BOT_MODE` 默认 `prod`，调试截图入口会直接抛。
- **五层分工。** 脊髓只保命，小脑跑 6 个宏，大脑不拆微操。反射命中的那一轮不叫皮层。
- **背包常备 1 组基础料，三档水位。** 干草、树枝、燧石各满 40 就停，不占第二格，也不存仓库。低于低水位（草/枝 10、燧石 3）才专程补；专程补到草/枝 16、燧石 6 就停，不是补到 40。中间档路过顺手采。
- **四季轮盘不写死角度。** 沙盒左上角表盘的昼夜扇区随季节变长变短。时钟从指针起每 4° 读真实漆色，扫到夜蓝才算距夜角度。底部「1天/2天」白字不当针尖；单帧 180° 翻转会被丢掉。
- **仓库双账。** 真机入库记 `min(背包减少, 仓库增加)`。背包少了但仓库没涨，不算数。进度看本轮 `deposited_logs`，不看仓库里的历史存量。
- **HUD 在宿主机上。** 不注入游戏，不在模拟器里挂悬浮 APK。状态写本机 `config/hud_state.json`，事件追加 `config/hud_events.jsonl`。透明悬浮 HUD 只读订阅这两个文件，不耦合核心引擎；macOS 与 Windows 各自可做轻量浮窗，也可以走跨平台方案。

```mermaid
flowchart TD
  world["游戏进程（只读内存，不注入）"]
  sens["感官 sensory / clock / waterline"]
  spine["脊髓 reflex_shield"]
  cere["小脑 muscle_memory / skill_pack"]
  hip["海马体 hippocampus"]
  brain["大脑 cortex / run_brain"]
  llm["外部 LLM（仅紧凑文本，零截图）"]
  hud["宿主机 HUD（只读 json）"]

  world --> sens
  sens --> spine
  spine -->|"保命插队"| cere
  sens --> cere
  cere --> hip
  hip --> brain
  brain -->|"最多 3 个宏"| cere
  brain -->|"慢思考时"| llm
  brain --> hud
  cere -->|"已验证坐标"| world
```

## 目录

```text
.
├── AGENTS.md                         助手规范，唯一事实来源
├── CLAUDE.md                         薄入口，指向 AGENTS.md
├── CONTRIBUTING.md                   分支、PR、谁可以动哪
├── README.md
├── TODO.md                           Phase 3b 之后的 HUD，以及 Phase 4
├── requirements.txt                  numpy、pillow；adb 要另装
├── .agents/
│   ├── rules/dontstarve-guardrails.md
│   └── skills/                       开发 / 标定 / 实机验收
├── .github/                          CI、CODEOWNERS、PR 模板
├── assets/hud/                       按钮参考图，不是模拟器内悬浮窗
├── config/
│   ├── coords.json                   归一化坐标。craft_slot_6 永久未验证
│   ├── skills.json
│   └── craft_slots.json
├── knowledge/                        配方、恢复、世界规则
└── ts/
    ├── run_brain.py                  v2 主循环
    ├── sensory.py clock.py waterline.py
    ├── reflex_shield.py
    ├── muscle_memory.py skill_pack.py
    ├── hippocampus.py cortex.py
    ├── campaign.py rule_engine.py loop.py policy.py   v1 遗留，不要堆新需求
    └── test_*.py                     离线单测
```

运行时才会出现、而且被 gitignore 掉的：`config/hud_state.json`、`config/hud_events.jsonl`、`config/memory_v2.json`、`config/escalation_v2.json`。不要提交。

## 环境与快速开始

- Python 3.12（CI 用这个版本，Linux 与 Windows 都跑）
- `pip install -r requirements.txt`（`numpy`、`pillow`）
- 实机另要宿主机上的 adb / Android Platform Tools。代码按 `ADB` 环境变量 → `PATH` 里的 `adb`（Windows 为 `adb.exe`）→ macOS Homebrew 路径 `/opt/homebrew/share/android-commandlinetools/platform-tools/adb` 顺序自动解析；设备序列号读 `GAME_SERIAL`，缺省 `emulator-5554`。这不是 `run_brain.py` 的参数。

```bash
git clone git@github.com:hldz-top/dontstarve-bot.git
cd dontstarve-bot
python3 -m pip install -r requirements.txt
```

全量离线单测，退出码必须是 0：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python3 -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

Windows PowerShell（复制即用）：

```powershell
$env:DS_COORDS_NO_PROBE="1"; $env:PYTHONPATH="$PWD\ts"; python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

干跑不连 adb，内存里走 3 轮：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python3 ts/run_brain.py --dry-run
```

Windows PowerShell：

```powershell
$env:DS_COORDS_NO_PROBE="1"; $env:PYTHONPATH="$PWD\ts"; python ts/run_brain.py --dry-run
```

实机只在人明确允许、角色已经在游戏里（不是登录页）之后跑。密钥用环境变量，不要写进文件。下面的尖括号是占位，换成你自己的，且不要提交。

```bash
export BOT_MODE=prod
export OPENCODE_GO_KEY='<YOUR_OPENCODE_GO_KEY>'
PYTHONPATH="$PWD/ts" python3 ts/run_brain.py --goal wood_2_stacks
```

Windows PowerShell：

```powershell
$env:BOT_MODE="prod"; $env:OPENCODE_GO_KEY="<YOUR_OPENCODE_GO_KEY>"; $env:PYTHONPATH="$PWD\ts"; python ts/run_brain.py --goal wood_2_stacks
```

`wood_2_stacks` 是 40 根新入仓原木。`wood_20_stacks` 是 400，那是 Phase 4，不要拿来当现在的验收目标。启动、暂停、对账的步骤在 `.agents/skills/dontstarve-live-verify/SKILL.md`。

`run_brain.py` 只有这些参数：`--goal`、`--target-logs`、`--batch-logs`、`--max-cycles`、`--offline`、`--reset-memory`、`--dry-run`。没有 `--serial`。

## 协作红线与必读

动代码之前读 [`AGENTS.md`](./AGENTS.md)。怎么开分支、PR 怎么填，读 [`CONTRIBUTING.md`](./CONTRIBUTING.md)。

| 你要做的事 | 读 |
|---|---|
| 改现役模块、跑单测 | [`.agents/skills/dontstarve-dev/SKILL.md`](./.agents/skills/dontstarve-dev/SKILL.md) |
| 改坐标 | [`.agents/skills/dontstarve-coords-calibration/SKILL.md`](./.agents/skills/dontstarve-coords-calibration/SKILL.md) |
| 上模拟器 | [`.agents/skills/dontstarve-live-verify/SKILL.md`](./.agents/skills/dontstarve-live-verify/SKILL.md) |
| 下一步做什么 | [`TODO.md`](./TODO.md) |

硬性的几条：不点 `craft_slot_6`、商城、充值和 `submit_material`；不伪造 `verified: true`；不删档、不加重连 watchdog；不注入；prod 不发截图；钥匙不进仓；入库双账；时钟不写死季节角度；没有人允许就不要点模拟器。

## 路线图

对齐 `TODO.md`，顺序不要跳：

1. **Phase 3b。** 2 组原木（40）端到端跑通：0 死亡、0 假入库、仓库真实增加 40、没有截图进模型。
2. **宿主机透明 HUD。** Phase 3b 过了再做。无边框置顶浮窗，点击穿透，只读订阅本机 `config/hud_state.json` 与 `config/hud_events.jsonl`。macOS 与 Windows 各自可做轻量浮窗（或跨平台方案），不耦合核心引擎，不注入，不在模拟器里装 APK。
3. **Phase 4。** 20 组、400 原木的完整战役。用 `--goal wood_20_stacks`。
