---
name: dontstarve-dev
description: 饥荒新家园 v2 日常开发与离线单测 SOP。改现役神经栈、补测试、提 PR 前自检时使用。不授权连接模拟器。
---

# dontstarve-dev

改代码、补测试、提 PR 用这一份。红线以根目录 `AGENTS.md` 为准。本技能不授权任何 adb 或实机点击；要上模拟器先读 `dontstarve-live-verify`，并得到人的明确允许。

## 现役 vs 不要动的边界

**v2 现役主链（新需求放这里）：**

- 感官：`ts/sensory.py`、`ts/clock.py`、`ts/waterline.py`
- 脊髓：`ts/reflex_shield.py`
- 小脑：`ts/muscle_memory.py`、`ts/skill_pack.py`
- 海马体：`ts/hippocampus.py`
- 大脑：`ts/cortex.py`、`ts/run_brain.py`

**v2 支撑（真机装配会 import，改了要补单测）：** `perception.py`、`gamestate_fast.py`、`actions.py`、`craft_skill.py`、`move_skill.py`、`hud_locator.py`、`skill_base.py`、`state.py`、`domain_kb.py`。

**v1 遗留，禁止堆新需求：** `ts/campaign.py`、`ts/rule_engine.py`、`ts/loop.py`、`ts/policy.py`。单测还 import 它们，修破损可以，加功能不行。

## 离线命令

宿主机 adb 不写死：按 `ADB` 环境变量 → `PATH` 里的 `adb`（Windows 为 `adb.exe`）→ macOS Homebrew 路径自动解析；设备序列号读 `GAME_SERIAL`（默认 `emulator-5554`）。离线单测不需要 adb。

工作目录是仓库根。不要给 `run_brain.py` 编参数。它只有：

| 参数 | 事实 |
|---|---|
| `--goal` | 默认 `wood_2_stacks`（目标 40 / 单批 40）。`wood_20_stacks` 是 400 / 140 |
| `--target-logs` | 覆盖目标原木数 |
| `--batch-logs` | 覆盖单批 |
| `--max-cycles` | 默认 120。只对真机/在线装配生效 |
| `--offline` | 皮层不联网，走本地降级 |
| `--reset-memory` | 不加载 `config/memory_v2.json`，并清空空间记忆和统计。会通过 `set_goal` 写回记忆文件，不要随手加 |
| `--dry-run` | 不构造真机栈，不连 adb，内存里固定走 3 轮。有轮次则退出码 0，否则 1 |

干跑：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python3 ts/run_brain.py --dry-run
```

`--dry-run` 自己也会把 `DS_COORDS_NO_PROBE` 设上。干跑不写 `config/hud_state.json`。它不能代替单测。

合入门禁，与 CI 相同，退出码必须是 0：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

Windows PowerShell（复制即用）：

```powershell
$env:DS_COORDS_NO_PROBE="1"; $env:PYTHONPATH="$PWD\ts"; python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

`DS_COORDS_NO_PROBE=1` 让 `actions.Coords` 跳过 adb 探分辨率，用基准 `2400x1080`。离线必须带上。实机不要把这个变量留在 shell 里，除非你确定画面就是这个尺寸。

## 改哪一层，补哪类测试

门禁是四份全绿，不是只跑一个类。下表是改动后至少要盯住的现有测试类，避免改了下层却只跑了大脑。

| 改动 | 至少盯住 |
|---|---|
| `clock.py` | `ClockCountdownTests`、`Round7ClockTests`、`ClockTests`。保持动态扫漆色和底部文字防翻转，不要写死一季的角度 |
| `waterline.py` | `WaterlineTests`。低水位仍是草/枝 10、燧石 3，满组 40，且不含仓库 |
| `sensory.py` | `SensoryTests`。家园时钟必须是 `None`；180° 单帧翻转不能当成入夜 |
| `reflex_shield.py` | `ReflexShieldTests`。只保命。真机装配是 `can_eat=False` |
| `hippocampus.py` | `HippocampusTests`。简报不带 `visited` 原数组 |
| `muscle_memory.py` | `CerebellumTests`。宏名保持那 6 个 |
| `skill_pack.py` | `WarehouseTests`、`SandboxCraftTabTests`。真机入库保持 `min(bag_drop, house_gain)`；沙盒火页用 `craft_tab_fire_sandbox` |
| `cortex.py` | `CortexTests`。用户消息不得出现截图字段；空密钥走降级 |
| `run_brain.py` | `RunnerTests`。HUD 与升级止损路径不要在干跑里落盘 |
| `actions.py` / `coords.json` | `ActionStateTests`、`FuseTests`。`craft_slot_6` 仍在 `FORBIDDEN_COORDS`，`verified` 仍为 false |
| `domain_kb.py` / `knowledge/` | `ts/test_domain_kb.py`。不要写 `TODO`、`placeholder`、`待填`、`拍脑袋`、`TBD` |
| `gamestate_fast.py` | `FuseTests` 里 discover 冷却用例。生产调用保持 `allow_discover=False` |

新测试必须离线：不点屏幕、不调 adb、不连模型。用注入的假感知，不要在测试里 `discover()`。

## 改动约束

- 脊髓不写回仓、不排休息、不写战役前置。
- 小脑不调模型。未验证坐标返回失败，不要“先点一下试试”。
- 皮层 `tool` 只能是 6 个宏，`plan` 最多 3 步。系统提示词是缓存体，动态局面放用户消息。
- 生产默认 `BOT_MODE=prod`。不要把调试截图路径接到皮层。`debug` 才允许调试截图，而且那也不是给外部模型发图的许可。
- 密钥不进源码、不进 `config/`、不进 HUD。占位用 `<YOUR_OPENCODE_GO_KEY>` 这种尖括号，不要写真实钥匙。
- 不新增删档、建档、断线重连 watchdog。
- 不注入进程，不加模拟器内悬浮窗。HUD 只读本机 json。

## 提 PR 前自检

- [ ] 分支是 `feat/`、`fix/`、`calib/`、`docs/` 或 `hud/`，没有直推 `main`
- [ ] 没向公开仓塞入逆向笔记、二进制解包产物或个人绝对路径
- [ ] `craft_slot_6.verified` 仍是 false；没有新的商城/充值/`submit_material` 点击
- [ ] 没有伪造 `verified: true`；没有硬编码密钥；没有截图进模型的路径
- [ ] 入库仍是双账；时钟仍是动态扫漆色
- [ ] 上面的全量单测退出码 0，输出贴进 PR
- [ ] 动过实机的，另附 `dontstarve-live-verify` 的证据；纯离线改动写明「未上机」
