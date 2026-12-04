# 协作约定

公开协作仓 `hldz-top/dontstarve-bot`（仅项目协作者可推送、新建分支与合并）。规范以根目录 `AGENTS.md` 为准，这里只写人怎么配合。

## 分支

`main` 受保护，禁止直推。从最新 `main` 拉分支：

| 前缀 | 用在 |
|---|---|
| `feat/` | 新宏、新目标、新知识库条目 |
| `fix/` | 修现役逻辑 |
| `calib/` | 坐标标定。`verified: true` 必须带证据 |
| `docs/` | 文档和规范 |
| `hud/` | 宿主机透明浮窗 |

远程保护规则要在 GitHub 上由 `@hldz-top` 打开（禁直推、必须 PR、CODEOWNERS 评审）。本仓库的 `CODEOWNERS` 已经把默认和红线文件指给 `@hldz-top`，但平台侧的分支保护不会因为文件在仓库里就自动生效。

## 提 PR

1. `git fetch` 后把分支 rebase 或 merge 到最新 `main`。不要在过期分支上改红线文件。
2. 改代码就补离线单测。新测试不许点屏幕、不许调 adb、不许 `discover()`。
3. 在仓库根跑与 CI 相同的命令，退出码必须是 0：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

Windows PowerShell（复制即用）：

```powershell
$env:DS_COORDS_NO_PROBE="1"; $env:PYTHONPATH="$PWD\ts"; python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

4. 推分支，开 PR 到 `main`。模板会问改动说明、关联模块、红线勾选、单测输出、实机证据。没上机就写「未上机」，不要留空。
5. 等 `@hldz-top` Review。红线文件他不批，就不要合并。不要自己关检查，也不要 force-push 到 `main`。

干跑可以附在说明里，但不能代替上面的单测：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python3 ts/run_brain.py --dry-run
```

Windows PowerShell：

```powershell
$env:DS_COORDS_NO_PROBE="1"; $env:PYTHONPATH="$PWD\ts"; python ts/run_brain.py --dry-run
```

## 环境

- adb 不再写死。按 `ADB` 环境变量 → `PATH` 里的 `adb`（Windows 为 `adb.exe`）→ macOS Homebrew 路径自动解析；设备序列号读 `GAME_SERIAL`，默认 `emulator-5554`。
- 文本 JSON 读写一律 `encoding="utf-8"`，临时目录用 `tempfile.gettempdir()`，不要写死 `/tmp`、`/Users/...`。
- CI 矩阵是 `ubuntu-latest` + `windows-latest`，两边都必须绿。

实机启动前先读 `.agents/skills/dontstarve-live-verify/SKILL.md`，并得到人明确允许。Windows PowerShell：

```powershell
$env:BOT_MODE="prod"; $env:OPENCODE_GO_KEY="<YOUR_OPENCODE_GO_KEY>"; $env:PYTHONPATH="$PWD\ts"; python ts/run_brain.py --goal wood_2_stacks
```

## 谁动哪里

认领不等于自己合并。碰到 `CODEOWNERS` 里的文件，仍然要 `@hldz-top` 审。

### 高危禁区，不要擅动

- `config/coords.json` 的 `verified`，尤其 `craft_slot_6` 必须保持 false
- 商城、充值、`submit_material`、`dlg_ok`
- `ts/gamestate_fast.py` 的 `discover()` / `allow_discover` 默认值
- 入库双账、时钟的动态扫漆色、prod 不发截图
- 删档、建档、断线重连 watchdog
- v1 状态机上的新功能：`ts/campaign.py`、`ts/rule_engine.py`、`ts/loop.py`、`ts/policy.py`

### 可以并行认领

这些适合朋友开分支做。仍走 PR，红线照旧。

- **宿主机透明 HUD（macOS / Windows）。** 无边框、置顶、点击穿透，只读订阅本机 `config/hud_state.json` 和 `config/hud_events.jsonl`。两端各自可做轻量浮窗，也可以走跨平台方案，不耦合核心引擎。不注入游戏进程，不在模拟器里装 APK。Phase 3b 的 2 组原木没过之前，不要把它塞进主循环。
- **新战役目标或宏。** 加在 v2：`run_brain.resolve_goal` 的预设，或小脑那 6 个宏的参数。不要往 `loop.py` 的旧状态机加。新宏必须有离线单测。
- **四季表盘。** 补合成图和实机样本，证明不同季节仍靠扇区漆色算出 `deg_to_night`。禁止写死某一季的夜界角度。实机采样要人先允许。
- **知识库。** 补 `knowledge/` 里的工具、食谱、恢复方案。`ts/test_domain_kb.py` 拒绝 `TODO`、`placeholder`、`待填`、`拍脑袋`、`TBD`。没有表或实测支撑的数字不要写进去。

## AI 助手

Antigravity 打开仓库会读 `.agents/rules/dontstarve-guardrails.md`（`always_on`）。Claude Code 读 `CLAUDE.md`。Codex、Cursor 和其它助手以根目录 `AGENTS.md` 为准。

三个项目技能在 `.agents/skills/`：

- `dontstarve-dev` — 改代码和单测
- `dontstarve-coords-calibration` — 标定
- `dontstarve-live-verify` — 实机。没有人明确允许，助手不得调用 adb

不要在某个工具的私有配置里再写一套规则。规则分叉了，以 `AGENTS.md` 为准，并删掉分叉。
