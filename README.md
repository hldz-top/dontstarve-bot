# 《饥荒：新家园》v2 仿生神经自动化

公开协作仓：[hldz-top/dontstarve-bot](https://github.com/hldz-top/dontstarve-bot)（仅项目协作者可推送、新建分支与合并）。

这是给《饥荒：新家园》用的本机自动化。模拟器里的游戏进程只被只读看内存；点击走已经标定过的坐标。主循环是 `ts/run_brain.py`。种田、移植、烹饪、走A、家园日课、高光录屏、中文日报、宿主机 HUD 是旁边的独立入口，不注入游戏，也不在模拟器里挂悬浮 APK。

下面的脚本名、子命令和参数以仓库里的 `--help` 和模块文档为准。`combat.py`、`reflex_shield.py`、`farming.py`、`cooking.py`、`hud_model.py` 没有自己的命令行。走A 用 `combat_run.py`，日课用 `home_daily.py`。

## 能干什么

| 场景 | 入口 | 做什么 |
|---|---|---|
| 全自动砍树、攒木头 | `ts/run_brain.py` | 沙盒砍树和探图，三档水位，火把/营火过夜，残血或贴脸回城，仓库双账。目标含 40、400、1 万纯原木 |
| 家园种田、巨果拆解 | `ts/farm_run.py`（策略在 `ts/farming.py`） | 2×2 四块田、36 坑。火龙果/番茄 1:1 或 2:1。催长剂、堆肥、粪肥各施。照料、浇水、watch。巨果放下后锤子拆，再捡普通果实和种子 |
| 40×3 资源移植 | `ts/transplant_run.py` | 沙盒挖草、树枝苗、浆果丛，各 40。家园 5×8 矩阵栽种。枯萎草和浆果用便便桶、鸟粪或生便便活化；树枝苗不施肥 |
| 多锅并发烹饪 | `ts/cook_run.py`（调度在 `ts/cooking.py`） | 六锅成圈只做规划，不自动摆锅。内存认 idle / cooking / done。熟的先收，空锅立刻补投。烹饪记录一键填，或按仓库/背包/冰箱指定格投料。默认火龙果派 |
| 分生物走A | `ts/combat_run.py`（打法表在 `ts/combat.py`） | 纯内存锁定目标。打1躲1、打2躲1、打3躲1、打5走1、连击压制按生物选，不在命令行写死一种。门槛不过就不开打。击杀后捡白名单掉落 |
| 家园一键日课 | `ts/home_daily.py` | 巡收 40×3 草、树枝、浆果。有成熟、巨果或待照料才调种田。仓库有火龙果且树枝够 3 根才煮火龙果派，浆果不算辅料。导出日报快照 |
| 1080p 高光录屏 | `ts/highlight_recorder.py` | 宿主机 `screenrecord`，退出 SIGINT 封 moov，pull 后删 `/sdcard` 临时文件，写入 `highlights/manifest.json`。不注入 |
| 自动中文日报 | `ts/daily_report.py` | 汇总家园、仓库、走A、高光和当日 git。缺数写「暂无」，不把没读到的日志写成击杀 0 |
| 宿主机悬浮 HUD | `ts/hud_overlay.py`（模型在 `ts/hud_model.py`） | 只读 `config/hud_state.json` 和 `config/hud_events.jsonl`。macOS 原生浮窗跟随模拟器，后台化就收起。不碰 adb |
| 避战保命 | `ts/combat.py`、`ts/reflex_shield.py` | 无独立命令，由主循环调用。蜘蛛、角蛙、树精只躲。猎犬默认也撤。木甲按 1 穿 + 1 备。血低或贴脸回城。主动走A走上面的 `combat_run.py`，脊髓不会因为有这张打法表就自己开打 |

`run_brain.py` 的 `--goal` 没有枚举限制，名字对上下表才用预设，否则按名字里的数字 ×20 估算。显式 `--target-logs` / `--batch-logs` 覆盖预设。

| `--goal` | 目标 / 单批 | 完成口径 |
|---|---|---|
| `wood_2_stacks`（默认） | 40 / 40 | 本轮 `deposited_logs`。仓库历史存量不算 |
| `wood_20_stacks` | 400 / 140 | 同上 |
| `wood_10k` | 10000 / 80 | 纯原木：本轮入库或仓库原木存量任一 ≥ 目标。木板×4 只进展示用的 `wood_equivalent`，不参与通关，也不自动压板 |
| `fill_warehouse` | 参考 640 / 140 | 仓库空格用尽且没有残组原木。640 不是通关线 |
| `tech_and_fill_warehouse` | 参考 640 / 140 | 同上，并且家园科学机器已经建过 |
| `home_farm` | 0 / 0 | 没有原木通关线，一直照料到人停 |

皮层当前能派的宏是 13 个，一次最多 3 步：`harvest_forest`、`explore_and_replenish`、`goto_landmark`、`craft_gear`、`home_pitstop`、`travel`、`mine_boulders`、`build_science`、`upgrade_warehouse`、`compress_logs`、`home_farm_maintain`、`home_transplant`、`sandbox_farm_forage`。`compress_logs` 只在人明确要点少量木板时才允许，砍树和 `wood_10k` 不会自己压板。小脑另有 `gather_upgrade_materials`，不在皮层工具名单里，主循环不会自己派它。

`run_brain.py --goal home_farm` 走神经栈里的种田宏。`farm_run.py` 是另一条纯内存入口，模式更细（含 watch 和锤子拆巨果），不要当成同一个命令。

## 设计要点

- **零截图、少花钱。** 感官、脊髓、小脑、海马体都不调模型。大脑只在没被脊髓插队时慢思考一次，`max_tokens=1024`，用户消息是紧凑 JSON。`BOT_MODE` 默认 `prod`，调试截图入口会直接抛。
- **分层。** 脊髓只保命。反射命中的那一轮不叫皮层。`prep_torch` 是例外：距夜 ≤30° 且没有火把、原料够时，现场补 1 根后继续当前宏。
- **背包常备 1 组基础料，三档水位。** 只看随身的干草、树枝、燧石，不含仓库。低于低水位（草/枝 `<10`、燧石 `<3`）才专程补。专程补到干草 16、树枝 30、燧石 20 就停，不是补到 40。低水位到满组之间路过顺手采。满 40 停采，不占第 2 格。这三样和工具、口粮在 `RESERVE_PROTECTED` 里，清背包不许当杂物存走。
- **过夜靠火把，有条件才靠营火。** `imminent_night` / `night` 才举火把或现场搓；没有火把也没有原料就回城。黑夜营火续砍在小脑里：坐标已验证、身边没有活怪、还留着备用火把、6 格光圈内有树，才原地生火并只砍圈内的树。门禁不过就退回举火把守夜。
- **自动回城只保命和收工。** 贴脸、突发掉血、血 ≤60、真机低理智或低饥饿，走 `escape_home`，回 ≤5 级家园。`hp<=0` 是幽灵界面，停手，不点回家。背包空格 ≤2、带够单批、或带上的原木已经够填满目标，才回城入库。
- **仓库双账。** 真机两边都读到仓库数量时，记 `min(背包减少, 仓库增加)`。背包少了但仓库没涨，返回失败，不计入库。进度看本轮 `deposited_logs`，不看仓库里的历史存量。`wood_10k` 额外认仓库纯原木存量。
- **四季轮盘不写死角度。** 时钟从指针起每 4° 读真实漆色，扫到夜蓝才算距夜角度。底部「1天/2天」白字不当针尖；单帧 180° 翻转会被丢掉。家园没有轮盘，`time_phase` / `clock` 必须是 `None`。
- **HUD 在宿主机上。** 不注入游戏，不在模拟器里挂悬浮 APK。状态写本机 `config/hud_state.json`，事件追加 `config/hud_events.jsonl`。浮窗只读这两个文件。密钥形态在进模型前换成 `[REDACTED]`。
- **避战。** 树精（`leif` / `treeguard`）、蜘蛛（`spider` / `spider_warrior`）、角蛙（`frog`）、Boss、触手、暗影怪只躲不打。猎犬默认也撤。只有白天或黄昏、血 ≥85、长矛在手、木甲或草甲已穿或随身带着、攻击键已验证、12 格内只有 1～2 只猎犬、而且 24 格内没有猎犬冢，才自卫反杀。缺一条就回城。木甲策略是身上 1 件 + 背包 1 件备份，不看耐久；草甲不算这 2 件。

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

`farm_run.py`、`transplant_run.py`、`cook_run.py`、`combat_run.py`、`home_daily.py`、`highlight_recorder.py`、`daily_report.py` 不走这张图，也不调用脊髓。`run_brain.py --goal home_farm` 仍走图里的种田宏，那条路径会查反射。

## 目录

```text
.
├── AGENTS.md                         助手规范，唯一事实来源
├── CLAUDE.md                         薄入口，指向 AGENTS.md
├── CONTRIBUTING.md                   分支、PR、谁可以动哪
├── README.md
├── TODO.md                           仍是旧的 Phase 3b / HUD / Phase 4 清单，落后于本分支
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
    ├── reflex_shield.py combat.py    脊髓保命；战斗门槛在 combat.py
    ├── muscle_memory.py skill_pack.py
    ├── hippocampus.py cortex.py
    ├── gamestate_fast.py             快读内存。生产调用 allow_discover=False
    ├── perception.py actions.py craft_skill.py move_skill.py
    ├── hud_locator.py skill_base.py state.py domain_kb.py
    ├── farming.py farm_run.py        家园种田策略与命令行
    ├── transplant_run.py             挖苗、矩阵栽种、便便肥
    ├── cooking.py cook_run.py        多锅调度与命令行
    ├── home_daily.py                 家园一键日课：巡收、种田、火龙果派、日报快照
    ├── combat.py combat_run.py       走A打法表与命令行
    ├── highlight_recorder.py         宿主机高光录屏
    ├── daily_report.py               中文生存与工程日报
    ├── hud_model.py hud_overlay.py   只读模型与浮窗 CLI
    ├── hud_overlay.swift hud_template.html
    ├── campaign.py rule_engine.py loop.py policy.py   v1 遗留，不要堆新需求
    └── test_*.py                     离线单测，现役 10 个
```

运行时才会出现、而且被 gitignore 掉的：`config/hud_state.json`、`config/hud_events.jsonl`、`config/memory_v2.json`、`config/escalation_v2.json`。不要提交。

不要直接跑 `python3 ts/gamestate_fast.py`。那个入口会 `allow_discover=True`，扫堆可能触发 ACE 杀进程。库的生产默认仍是 `allow_discover=False`。

## 环境与快速开始

- Python 3.12（CI 用这个版本，Linux 与 Windows 都跑）
- `pip install -r requirements.txt`（`numpy`、`pillow`）
- 实机另要宿主机上的 adb / Android Platform Tools。代码按 `ADB` 环境变量 → `PATH` 里的 `adb`（Windows 为 `adb.exe`）→ macOS Homebrew 路径 `/opt/homebrew/share/android-commandlinetools/platform-tools/adb` 顺序自动解析；设备序列号读 `GAME_SERIAL`，缺省 `emulator-5554`。这不是任何脚本的参数。

```bash
git clone git@github.com:hldz-top/dontstarve-bot.git
cd dontstarve-bot
python3 -m pip install -r requirements.txt
```

没有人明确允许，不要对模拟器做点击。下面带「实机」的命令会点屏幕。`run_brain.py --dry-run` 不连 adb。种田、移植、烹饪、走A、家园日课的 `--dry-run` 和 `--mode status` 仍会读游戏内存，只是不点、不走；没有正在跑的游戏就会读失败。高光的 `--dry-run` 不调用 adb。日报不读内存。它们都不能代替单测。

`farm_run.py`、`transplant_run.py`、`cook_run.py` 的真机装配会 `setdefault("DS_COORDS_NO_PROBE", "1")`，按 2400×1080 用坐标，不探分辨率。画面不是这个尺寸就不要跑。

## 常用脚本运行命令

### `run_brain.py`

只有这些参数：`--goal`、`--target-logs`、`--batch-logs`、`--max-cycles`（默认 120，只对真机/在线装配生效）、`--offline`、`--reset-memory`、`--dry-run`。没有 `--serial`，也没有 status 子命令。

干跑不连 adb，内存里固定走 3 轮。有轮次则退出码 0。它不写 `config/hud_state.json`。

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python3 ts/run_brain.py --dry-run
```

Windows PowerShell：

```powershell
$env:DS_COORDS_NO_PROBE="1"; $env:PYTHONPATH="$PWD\ts"; python ts/run_brain.py --dry-run
```

实机只在人明确允许、角色已经在游戏里（不是登录页）之后跑。密钥用环境变量，不要写进文件。下面的尖括号是占位，换成你自己的，且不要提交。空密钥会本地降级，不必为了跑通把钥匙贴进命令。

```bash
export BOT_MODE=prod
export OPENCODE_GO_KEY='<YOUR_OPENCODE_GO_KEY>'
PYTHONPATH="$PWD/ts" python3 ts/run_brain.py --goal wood_2_stacks
PYTHONPATH="$PWD/ts" python3 ts/run_brain.py --goal wood_10k --offline
```

Windows PowerShell：

```powershell
$env:BOT_MODE="prod"; $env:OPENCODE_GO_KEY="<YOUR_OPENCODE_GO_KEY>"; $env:PYTHONPATH="$PWD\ts"; python ts/run_brain.py --goal wood_2_stacks
$env:PYTHONPATH="$PWD\ts"; python ts/run_brain.py --goal wood_10k --offline
```

`--offline` 只让皮层不联网，真机路径仍然会点模拟器。`--reset-memory` 会清空间记忆并写回 `config/memory_v2.json`，不要随手加。`wood_2_stacks` 是现在的小目标。`wood_20_stacks` 和 `wood_10k` 可以跑，但还没有实机验收记录，不要拿来当已经通过的战役。启动、暂停、对账的步骤在 `.agents/skills/dontstarve-live-verify/SKILL.md`。

### `farm_run.py`

`--mode`：`status`（默认）、`harvest`、`clear`、`till`、`fertilize`、`plant`、`water`、`tend`、`full`、`watch`。

默认 `--primary dragonfruit --secondary tomato --pattern 1to1 --axis z --max-pits 36`。`1to1` 是 18 火龙果 + 18 番茄。`2to1` 是 24 番茄 + 12 火龙果，每块田 6 番茄 + 3 火龙果，三肥净变化 (0, 0, 0)。`--formula-per-tile`、`--compost-per-tile`、`--manure-per-tile` 默认各 1，0 表示跳过该肥。催长剂是生长剂一轴，堆肥是堆肥轴（含腐烂食物），粪肥是便便桶 / 鸟粪 / 生便便，便便桶优先。

`harvest` 四段：收成熟株，背上的巨果点重物槽放下，锤子拆地上的巨大作物，再捡普通果实和种子。打蜡展示的巨大作物不动。没有锤子不会假装收完。

`watch` 默认每 45 秒看一次，最长 3600 秒。有照料对话就对话；全部成熟，或成熟加巨型 ≥30，就收割。`--water-on-stage` 在一轮待对话 ≥6 时，照料后再浇一次。`--stop-before-harvest` 成熟后停在 `MATURE_READY`，不收割。`--dry-run` 的 watch 只读一轮。

状态、干跑、实机：

```bash
PYTHONPATH="$PWD/ts" python3 ts/farm_run.py --mode status
PYTHONPATH="$PWD/ts" python3 ts/farm_run.py --mode plant --pattern 1to1 --dry-run
PYTHONPATH="$PWD/ts" python3 ts/farm_run.py --mode plant --pattern 2to1 --dry-run
PYTHONPATH="$PWD/ts" python3 ts/farm_run.py --mode full --pattern 2to1
PYTHONPATH="$PWD/ts" python3 ts/farm_run.py --mode watch --water-on-stage
PYTHONPATH="$PWD/ts" python3 ts/farm_run.py --mode harvest
```

Windows PowerShell：

```powershell
$env:PYTHONPATH="$PWD\ts"; python ts/farm_run.py --mode status
$env:PYTHONPATH="$PWD\ts"; python ts/farm_run.py --mode plant --pattern 2to1 --dry-run
$env:PYTHONPATH="$PWD\ts"; python ts/farm_run.py --mode full --pattern 2to1
$env:PYTHONPATH="$PWD\ts"; python ts/farm_run.py --mode watch --water-on-stage
```

### `transplant_run.py`

`--mode`：`status`（默认）、`dig`、`plant_grid`、`fertilize_transplants`。

默认配额草 / 树枝苗 / 浆果丛各 40（`--target-grass`、`--target-sapling`、`--target-berry`）。家园矩阵原点 `-24.0,-4.0`，每个区 `5×8=40`，间距 1.5，区间通道 3.0，`--layout horizontal` 或 `vertical`。顺序固定：树枝、草、浆果。挖苗走到旁边点工具键，内存确认后再捡。残血（血 ≤60）不硬挖。施肥只认 `fertilizer`（便便桶）、`poop`、`guano`，不施腐烂食物。树枝苗不施肥。

```bash
PYTHONPATH="$PWD/ts" python3 ts/transplant_run.py --mode status
PYTHONPATH="$PWD/ts" python3 ts/transplant_run.py --mode dig --dry-run
PYTHONPATH="$PWD/ts" python3 ts/transplant_run.py --mode plant_grid --dry-run
PYTHONPATH="$PWD/ts" python3 ts/transplant_run.py --mode dig
PYTHONPATH="$PWD/ts" python3 ts/transplant_run.py --mode plant_grid
PYTHONPATH="$PWD/ts" python3 ts/transplant_run.py --mode fertilize_transplants
```

Windows PowerShell：

```powershell
$env:PYTHONPATH="$PWD\ts"; python ts/transplant_run.py --mode status
$env:PYTHONPATH="$PWD\ts"; python ts/transplant_run.py --mode dig --dry-run
$env:PYTHONPATH="$PWD\ts"; python ts/transplant_run.py --mode plant_grid
$env:PYTHONPATH="$PWD\ts"; python ts/transplant_run.py --mode fertilize_transplants
```

`--confirm` 默认 `1272,745`，`--place` 默认 `2005,150`。这是脚本里的 2400×1080 兜底，不是新的已验证坐标声明。

### `cook_run.py`

`--mode`：`status`（默认）、`cook`。`--recipe` 默认 `dragonpie`。目录里还有 `meatballs`、`pierogi`（别名 `perogies`）；只有火龙果派的耗时是实机量过的 28 秒，另外两道没有实测秒数。

`--count 0`（默认）按当前主料能做的份数做完，并收完还在煮的锅。投料二选一：`--history-xy` 点烹饪记录一键填入，或者同时给 `--primary-xy` 和 `--filler-xy`。来源是 `bag` / `warehouse` / `icebox`，默认仓库。六锅圈只规划缺位（默认半径 2.2），不会自己摆锅。已有的锅按 done → 收、idle → 投、cooking → 等，投完一口就走下一口。`--max-seconds` 默认 600。

```bash
PYTHONPATH="$PWD/ts" python3 ts/cook_run.py --mode status
PYTHONPATH="$PWD/ts" python3 ts/cook_run.py --mode status --json
PYTHONPATH="$PWD/ts" python3 ts/cook_run.py --mode cook --recipe dragonpie --dry-run
PYTHONPATH="$PWD/ts" python3 ts/cook_run.py --mode cook --recipe dragonpie --count 0 --history-xy 1405,760
PYTHONPATH="$PWD/ts" python3 ts/cook_run.py --mode cook --recipe dragonpie --primary-source warehouse --primary-xy 1615,230 --filler-source warehouse --filler-xy 1752,230
```

Windows PowerShell：

```powershell
$env:PYTHONPATH="$PWD\ts"; python ts/cook_run.py --mode status --json
$env:PYTHONPATH="$PWD\ts"; python ts/cook_run.py --mode cook --recipe dragonpie --dry-run
$env:PYTHONPATH="$PWD\ts"; python ts/cook_run.py --mode cook --recipe dragonpie --count 0 --history-xy 1405,760
```

`1405,760` 是模块里 `history_slot0` 的 2400×1080 兜底，不是 `coords.json` 里已验证的键。`1615,230` 是烹饪格原点 `GRID_ORIGIN`，`1752,230` 是向右一格（步长 137）。同样是模块兜底，不是已验证坐标。没在你这台画面上对过，就不要拿去实机点。

### `combat_run.py`

`--mode`：`status`（默认）、`duel`、`hunt`。纯内存，不截图、不识图。打法在 `combat.py` 的表里，按生物选，不要在命令行写死一种：

| 走A | 生物 |
|---|---|
| 打1躲1 | 高脚鸟、青蛙、鱼人、触手、蜘蛛战士 |
| 打2躲1 | 猎犬、火犬、冰犬、猪人、猪人守卫、发条骑士 |
| 打3躲1 | 树精、浣猫 |
| 打5走1 | 皮弗娄牛、考拉象 |
| 连击压制 | 普通蜘蛛。不侧闪，每刀复查增援和血线 |

门槛不过就不开打：不是夜、血不低于 `--min-hp`（默认自卫线）、手里有武器、有甲、同屏没超过这只生物的 `max_pack`。牛和考拉象附近还有同类就不开。`--hits`、`--dodge-dist` 只覆盖这一轮的刀数和躲距。`duel` 锁一只，`--target auto` 或具体 prefab。`hunt` 在 `--safe-radius`（默认 18）里巡，`--max-kills` 默认 3，`--max-seconds` 默认 180，临夜或血低就停。击杀后捡白名单掉落，交互键优先已验证的 `btn_interact`，否则用模块兜底 `(1955, 828)`，不是新的已验证坐标。

这是主动走A入口。主循环的脊髓仍然只躲树精、蜘蛛、角蛙，不会因为有了这张表就自己开打。

```bash
PYTHONPATH="$PWD/ts" python3 ts/combat_run.py --mode status
PYTHONPATH="$PWD/ts" python3 ts/combat_run.py --mode duel --target beefalo --dry-run
PYTHONPATH="$PWD/ts" python3 ts/combat_run.py --mode hunt --targets beefalo,koalefant --max-kills 3 --dry-run --json
```

Windows PowerShell：

```powershell
$env:PYTHONPATH="$PWD\ts"; python ts/combat_run.py --mode status
$env:PYTHONPATH="$PWD\ts"; python ts/combat_run.py --mode duel --target beefalo --dry-run
$env:PYTHONPATH="$PWD\ts"; python ts/combat_run.py --mode hunt --targets beefalo,koalefant --max-kills 3 --dry-run
```

`--dry-run` 只打印计划和门槛，不点不走。真机 `status` 仍会读内存。

### `home_daily.py`

`--mode`：`status`（默认）、`harvest_matrices`、`daily`。纯内存编排，不截图、不识图。外部读内存、点击、走位、种田、烹饪、录屏都可以注入，离线单测不碰 adb。

`status` 扫家园 40×3：`grass*`、`sapling*`、`berrybush*`。actions 含 8 算可采，含 50 算待施肥。草壁虎、断草、已经进包的 `dug_*` 不算。农田复用 `farming.py`，六锅复用 `cooking.py`，另外给背包和仓库的存粮摘要。

`harvest_matrices` 按最近邻蛇形走近可采的移植株，每次点交互键 `(1963, 848)`。这是 2400×1080 兜底，和 `cook_run.py` 同一颗，不是 `coords.json` 里新的已验证键。`--kinds` 默认 `grass,sapling,berrybush`。`--max-picks 0` 表示可采的都采。`--bbox x0,z0,x1,z1` 不传就覆盖扫到的全家园移植区。

`daily` 串行四步：巡收矩阵；有成熟、巨果或待照料（动作 273）才调 `farm_run`（先收再照料）；仓库有火龙果且树枝够 3 根才调 `cook_run` 并发煮火龙果派；把快照写成 `--state-out`，给 `daily_report.py --state-json` 直接读。辅料只认 3 根树枝。浆果、多汁浆果、番茄再多也不顶，背包里的火龙果不算仓库有货。

真机要真的投料，还得给 `--history-xy`，或同时给 `--primary-xy` 和 `--filler-xy`。`--filler-xy` 必须是树枝格。不传坐标时干跑仍列出计划，真机不会假装投料成功。`--record-highlight` 用 `highlight_recorder.HighlightRecorder` 包住这一轮；干跑不调用 adb。

```bash
PYTHONPATH="$PWD/ts" python3 ts/home_daily.py --mode status
PYTHONPATH="$PWD/ts" python3 ts/home_daily.py --mode harvest_matrices --kinds grass,sapling --max-picks 40 --dry-run
PYTHONPATH="$PWD/ts" python3 ts/home_daily.py --mode daily --state-out reports/home_state.json --dry-run --json
PYTHONPATH="$PWD/ts" python3 ts/home_daily.py --mode daily --record-highlight --dry-run
```

Windows PowerShell：

```powershell
$env:PYTHONPATH="$PWD\ts"; python ts/home_daily.py --mode status
$env:PYTHONPATH="$PWD\ts"; python ts/home_daily.py --mode harvest_matrices --kinds grass,sapling,berrybush --dry-run
$env:PYTHONPATH="$PWD\ts"; python ts/home_daily.py --mode daily --state-out reports/home_state.json --dry-run --json
```

`--dry-run` 不点、不走。`status` 和 `daily` 的真机路径仍会读内存。没有人允许就不要拿去点模拟器。

### `highlight_recorder.py`

宿主机录屏，给人宣传插件用。流水线是 `adb shell screenrecord` → 退出时 SIGINT 封 moov → `adb pull` → 删除本次 `/sdcard/` 临时 mp4 → 增量写 `highlights/manifest.json`。不注入，不在模拟器里画窗。录屏启动失败不会把包在外面的种田或日课掐掉。

没有单独的分辨率参数。画面是模拟器的 2400×1080，成片按设备屏走，宣传按 1080p 用。`--duration` 默认 30，自动夹到 5..180。`--bit-rate` 默认 8000000。`--category`：`combat` / `cooking` / `farming` / `transplant` / `upgrade`。`--out-dir` 默认 `highlights`。`--list` 只读清单，不录新片。`--dry-run` 不调用 adb。

```bash
PYTHONPATH="$PWD/ts" python3 ts/highlight_recorder.py --list
PYTHONPATH="$PWD/ts" python3 ts/highlight_recorder.py --title "六锅火龙果派" --category cooking --duration 30 --dry-run
PYTHONPATH="$PWD/ts" python3 ts/highlight_recorder.py --title "走A高光" --category combat --duration 45 --json
```

Windows PowerShell：

```powershell
$env:PYTHONPATH="$PWD\ts"; python ts/highlight_recorder.py --list
$env:PYTHONPATH="$PWD\ts"; python ts/highlight_recorder.py --title "六锅火龙果派" --category cooking --duration 30 --dry-run
```

没有人允许，不要自己跑不带 `--dry-run` / `--list` 的录屏。设备序列号读 `GAME_SERIAL`，缺省 `emulator-5554`。adb 按 `ADB` → `PATH` → 本机 SDK → Homebrew 解析，不是脚本参数。

### `daily_report.py`

自动中文日报，七节固定：今日总览、家园与仓库、物资与农田、战斗走A、高光清单、代码演进、明日计划。缺文件、坏 JSON、仓库不是 git，都写成「暂无」，不把没读到的战斗日志写成击杀 0。

`--state-json` 可以直接吃 `home_daily.py --state-out`。`--combat-log` 是 JSONL。`--highlights-manifest` 是录屏写的 `manifest.json`。`--repo-dir` 可选，读当日 `git log --oneline`。`--notes` 可以是几句话，或一个 txt/md/json。`--out` 默认 `reports/daily_<date>.md`。`--dry-run` 只生成，不写文件。不连 adb，不读游戏内存。

```bash
PYTHONPATH="$PWD/ts" python3 ts/daily_report.py --date 2026-04-12 --state-json reports/home_state.json --dry-run
PYTHONPATH="$PWD/ts" python3 ts/daily_report.py --state-json reports/home_state.json --combat-log reports/combat.jsonl --highlights-manifest highlights/manifest.json --out reports/daily_today.md --json
```

Windows PowerShell：

```powershell
$env:PYTHONPATH="$PWD\ts"; python ts/daily_report.py --state-json reports/home_state.json --dry-run
$env:PYTHONPATH="$PWD\ts"; python ts/daily_report.py --state-json reports/home_state.json --highlights-manifest highlights/manifest.json --out reports/daily_today.md
```

### `hud_overlay.py`

不读游戏内存，不碰 adb。没有 `--dry-run`。`--web` 是本机只读预览。

```bash
PYTHONPATH="$PWD/ts" python3 ts/hud_overlay.py --web
PYTHONPATH="$PWD/ts" python3 ts/hud_overlay.py --anchor bottom --opacity 0.84
PYTHONPATH="$PWD/ts" python3 ts/hud_overlay.py --backend web --port 8765
```

Windows PowerShell：

```powershell
$env:PYTHONPATH="$PWD\ts"; python ts/hud_overlay.py --web
$env:PYTHONPATH="$PWD\ts"; python ts/hud_overlay.py --anchor bottom --opacity 0.84
```

`--backend`：`auto`（默认）、`macos`、`tk`、`web`。`--anchor`：`bottom`（默认）、`top`、`overlay`、`right`。`--opacity` 0.3～1.0，默认 0.84。`--port` 在 `--web` 时默认 8765，否则 0 为自动分配。`--no-follow` 不跟随模拟器。`--interactive` 允许鼠标点浮窗，默认穿透。

macOS 原生浮窗跟着模拟器走。模拟器关闭、最小化、隐藏或切到别的桌面就收起；不在前台且被别的窗口挡住约 15% 以上也收起。Windows 的 tk 浮窗会跟着模拟器窗口停靠；找不到窗口时落到工作区右下角，不会收起。不要把两边说成同一种显隐。

### 避战模块

`ts/combat.py` 和 `ts/reflex_shield.py` 没有 `--help`，也没有子命令。不要给它们编启动命令。主循环真机装配会调用它们。门槛和 1 穿 + 1 备木甲见上面的设计要点。主动走A是 `combat_run.py`，不是这两个文件。

## 全量离线单测

在仓库根跑。这条覆盖现役 10 个测试文件。本次在本机实测：`Ran 1048 tests in 19.537s`，`OK (skipped=5)`，失败 0，退出码 0。

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python3 -m unittest ts/test_home_daily.py ts/test_highlight_and_report.py ts/test_cooking.py ts/test_farming.py ts/test_combat.py ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py ts/test_hud_overlay.py
```

Windows PowerShell：

```powershell
$env:DS_COORDS_NO_PROBE="1"; $env:PYTHONPATH="$PWD\ts"; python -m unittest ts/test_home_daily.py ts/test_highlight_and_report.py ts/test_cooking.py ts/test_farming.py ts/test_combat.py ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py ts/test_hud_overlay.py
```

`DS_COORDS_NO_PROBE=1` 让 `actions.Coords` 跳过 adb 探分辨率，用基准 `2400x1080`。离线必须带上。实机不要把这个变量留在 shell 里，除非画面就是这个尺寸。

CI（`.github/workflows/ci.yml`）目前只跑其中 6 个：`test_v2_nervous.py`、`test_phase1_arch.py`、`test_domain_kb.py`、`test_refactor.py`、`test_hud_overlay.py`、`test_combat.py`。还没纳入 `test_cooking.py`、`test_farming.py`、`test_highlight_and_report.py`、`test_home_daily.py`。提 PR 时本地仍应跑上面的 10 个文件。

`run_brain.py --dry-run` 不能代替单测。

## 协作红线与必读

动代码之前读 [`AGENTS.md`](./AGENTS.md)。怎么开分支、PR 怎么填，读 [`CONTRIBUTING.md`](./CONTRIBUTING.md)。

| 你要做的事 | 读 |
|---|---|
| 改现役模块、跑单测 | [`.agents/skills/dontstarve-dev/SKILL.md`](./.agents/skills/dontstarve-dev/SKILL.md) |
| 改坐标 | [`.agents/skills/dontstarve-coords-calibration/SKILL.md`](./.agents/skills/dontstarve-coords-calibration/SKILL.md) |
| 上模拟器 | [`.agents/skills/dontstarve-live-verify/SKILL.md`](./.agents/skills/dontstarve-live-verify/SKILL.md) |
| 下一步做什么 | [`TODO.md`](./TODO.md) |

硬性的几条：不点 `craft_slot_6`、商城、充值和 `submit_material`；不伪造 `verified: true`；不删档、不加重连 watchdog；不注入；prod 不发截图；钥匙不进仓；入库双账；时钟不写死季节角度；没有人允许就不要点模拟器。

`AGENTS.md` 仍是助手红线和分层边界的事实来源。它里面的宏数量、专程补货退出线还停在旧数字（6 个宏，燧石补到 6）。本页的脚本参数和水位以当前代码为准。红线没有放宽。

## 路线图

代码已经在这个分支里，不等于实机验收通过。没有人在场、没有对账记录的目标，都还不能写成完成。

已经落地的：

1. **主循环。** 沙盒砍树、探图补料、三档水位、火把过夜、条件允许时的营火圈内续砍、双账入库、自动回城。目标从 40、400 接到 1 万纯原木、满仓、科技先行和家园种田。
2. **家园种田与 40×3 移植。** 独立命令行，含 1:1 / 2:1、三肥、watch、巨果锤子拆解、便便肥活化。
3. **多锅烹饪。** 纯内存认三态，并发收和投。默认火龙果派。
4. **宿主机 HUD。** macOS 原生浮窗、Windows/Linux tk、浏览器预览。跟随和显隐见上面的命令节。不注入。
5. **避战。** 蜘蛛、角蛙、树精只躲；猎犬五重门槛；木甲 1 穿 + 1 备；残血回城。主动走A是单独的 `combat_run.py`。
6. **家园日课、高光、日报。** 巡收 40×3、有活才种田、火龙果派只认树枝、宿主机录屏、中文日报。代码在，实机还没验收。

还没做完的：

1. **实机验收。** 40 根、400 根、1 万纯原木都还要人允许之后跑：0 死亡、0 假入库、仓库数字对得上、没有截图进模型。种田、移植、烹饪同理。
2. **CI 补齐。** 把 `test_cooking.py`、`test_farming.py`、`test_highlight_and_report.py`、`test_home_daily.py` 纳入 `.github/workflows/ci.yml`，和本地 10 文件命令对齐。
3. **`TODO.md` 过期。** 它还写着 Phase 3b 之后才做 HUD、再做 400 原木。本分支这两项的代码已经在，文档没跟上。改路线图时先改 `TODO.md`，不要在 README 里再维护第三份清单。
4. **压板保持人工。** `compress_logs` 不自动跑。仓库装不下 1 万根时走 `upgrade_warehouse` 扩容，继续囤纯原木。
