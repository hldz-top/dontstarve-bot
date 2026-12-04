# AGENTS.md

《饥荒：新家园》v2 仿生神经自动化仓的唯一事实来源。Claude Code、Codex、Cursor、Antigravity 及其它编码助手都读这一份。不要在别的文件里再维护一套会分叉的规则。

人读的入口是 `README.md` 和 `CONTRIBUTING.md`。操作步骤在 `.agents/skills/`。这里只定边界。

## 架构分层（v2）

主循环是 `ts/run_brain.py` 的 Plan-Act-Observe：皮层想，小脑做，脊髓插队。反射命中的那一轮不叫皮层。`prep_torch` 是例外，现场补 1 根火把后继续当前宏，不算逃跑。

| 层 | 模块 | token | 职责 | 禁止越界 |
|---|---|---|---|---|
| 感官 | `ts/sensory.py`、`ts/clock.py`、`ts/waterline.py` | 0。不调模型 | 打包内存态、轮盘余量、背包三档水位。时钟只在本机读轮盘像素 | 感官不自己调 adb。截图不进皮层。家园没有轮盘，`time_phase` / `clock` 必须是 `None`，不许用亮度猜夜 |
| 脊髓 | `ts/reflex_shield.py` | 0 | 只保命。R0 贴脸/低血撤离，低理智低饥饿在真机不空点进食、回 ≤5 级家园；R1 距夜 ≤30° 静默备火把，`imminent_night` / `night` 才举火或撤离；R2 关遮挡面板。`waiting` / `loading` 不算遮挡 | 不写回仓、家园休息或前置备料策略 |
| 小脑 | `ts/muscle_memory.py`、`ts/skill_pack.py` | 0 | 6 个参数化宏，外加路过顺手采和步间快反射。动作只复用已经验证过的技能 | 不识图决策，不调 LLM，不调 adb。未验证坐标拒绝盲点。不要把宏拆成皮层来点的原子点击 |
| 海马体 | `ts/hippocampus.py` | 0 | 跨回城的紧凑事实：目标进度、已探/封锁格、林区锚点、水位巡检、最近受阻。默认落盘 `config/memory_v2.json` | 给大脑的简报不许塞 `visited` 原数组 |
| 大脑 | `ts/cortex.py`、`ts/run_brain.py` | 事件驱动的慢思考。单次 `max_tokens=1024`，用户消息只放紧凑 JSON | 选最多 3 步宏。失败就本地降级，不把异常扔给主循环 | 不发截图，不替小脑拆微操。`tool` 只能是下面 6 个 |

6 个宏：`harvest_forest`、`explore_and_replenish`、`goto_landmark`、`craft_gear`、`home_pitstop`、`travel`。

真机装配还会用到这些现役支撑，改了要补对应单测，但它们不是决策层：`perception.py`、`gamestate_fast.py`、`actions.py`、`craft_skill.py`、`move_skill.py`、`hud_locator.py`、`skill_base.py`、`state.py`、`domain_kb.py`。

进度只看 `goal.deposited_logs / goal.target_logs`（本轮新入仓原木）。`warehouse_log` 含历史存量，不能当成本轮完成数。

预设目标（`run_brain.resolve_goal`）：

- `wood_2_stacks`：目标 40，单批 40（Phase 3b，2 组，每组 20）
- `wood_20_stacks`：目标 400，单批 140（Phase 4）

背包常备不是原木。`waterline.py` 只管随身的干草/树枝/燧石，不含仓库。三档：低于低水位（草/枝 `<10`、燧石 `<3`）大脑才专程补，专程补货退出线是草/枝 16、燧石 6（`replenish_target`），不是补到 40；低水位到满组之间路过顺手采；满 40（`safe`）停采，不占第 2 格。这三样和工具、口粮在 `RESERVE_PROTECTED` 里，清背包不许当杂物存走。

## v2 现役 vs v1 遗留

**v2 现役。** 新需求只加在上一节的神经栈和它的支撑模块上。

**v1 遗留，禁止堆新需求：**

- `ts/campaign.py` — 旧木头战役阶段机
- `ts/rule_engine.py` — 旧 P0–P4 反射。玩法反射的现役实现是 `reflex_shield.py`，不是这个文件
- `ts/loop.py` — 旧主循环。没有网络看门狗；循环里 `allow_discover=False`
- `ts/policy.py` — 旧 jev-1.14 决策客户端

这四份还被离线单测 import。修测试破损可以动，加功能不行。

## 绝对红线

触碰即拒合 PR。

1. **永不触碰付费和敏感入口。** `craft_slot_6` 是地皮分类下的商店地皮，永久 `verified: false`。`actions.FORBIDDEN_COORDS` 和 `craft_skill` 任何路径都拒绝它，CI 也卡这一条。不点商城、不点充值（`open_activity` 的说明写明活动中心内含充值入口；活跃度领取只允许在 `reward` 面板）。`submit_material` 的 `exec_enabled=False`，只留坐标，永不执行。`dlg_ok` 未标定，因为能弹出确认的入口是消耗/付费类，不要为了“把弹窗点掉”去补这一下。
2. **不许盲猜或伪造 `verified: true`。** `verified` 缺失按 `false`。未验证坐标由 mask 屏蔽。改真值必须走 `dontstarve-coords-calibration`，并有实机证据。
3. **不许向公开仓库提交逆向笔记、二进制解包产物或个人绝对路径。** 历史逆向资料已剥离至本地私有备份，不要重新塞回公开仓。
4. **不许自动化删档、新建档，不许加网络断线重连 watchdog。** 掉线就停，等人处理。
5. **零 ACE 注入。** 不注入游戏进程，不在模拟器里装悬浮 APK。`gamestate_fast.read_states` 的生产默认是 `allow_discover=False`；`discover()` 扫堆，冷却 300 秒，触发 ACE K8 会杀进程。HUD 只走宿主机透明只读订阅：`config/hud_state.json`、`config/hud_events.jsonl`。不要在游戏进程里画窗。
6. **`BOT_MODE=prod` 不向外部 LLM 发任何截图。** 这是默认值。`skill_base.assert_debug` 在 prod 下直接抛。皮层用户消息丢掉 `screenshot` / `image` / `png` / `base64` 一类字段。时钟截图只在本机读扇区像素和红叉，用完即清，不进皮层。
7. **密钥只走环境变量。** 皮层依次读 `OPENCODE_GO_KEY`、`JEV_KEY`。相关还有 `OPENCODE_GO_URL` / `OPENCODE_GO_MODEL` / `OPENCODE_GO_REASONING` / `OPENCODE_GO_TIMEOUT` / `OPENCODE_GO_SESSION`，以及旧客户端的 `JEV_URL` / `JEV_MODEL` / `JEV_TIMEOUT` / `JEV_MODE`。不硬编码，不写进仓库，不进日志，不进 HUD。空密钥就本地降级，不要为了“先跑通”把钥匙贴进代码。
8. **入库必须双账。** 真机两边都读到仓库数量时，记 `min(bag_drop, house_gain)`。背包少了但仓库没涨，返回失败，不计入库。离线单测没注入 `warehouse` 时才退回背包减量；不要把这条测试退路抄进真机路径。家园仓库懒加载，开面板前的存量经常是半份，先打开再读。
9. **时钟必须动态扫真实扇区漆色。** `night_countdown` 从指针起顺时针每 4° 读色相，最多扫 356°，找到夜蓝才得到 `deg_to_night`。禁止写死某一季的昼夜角度。底部 155°–205° 的白色「1天/2天」不是针尖。`sensory` 会丢掉 60 秒内、距夜仍 ≥60° 时突然翻转约 180° 的单帧。
10. **没有人明确允许，不对模拟器做任何自动操作。** 技能里的 adb / 点击步骤是给人执行的清单，不是助手自行开跑的授权。

## 提交流程

- 禁直推 `main`。开分支再提 PR 给 `@hldz-top`：`feat/`、`fix/`、`calib/`、`docs/`、`hud/`。
- 提 PR 前跑全量离线单测，退出码必须是 0。PR 里贴命令和原始输出，并写风险：动了哪一层、有没有坐标/实机/密钥面。

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

只跑你刚改的那个类不够。CI 与这条命令相同，另外卡住 `craft_slot_6.verified == false`、真实密钥形态，以及本文件、`CLAUDE.md`、三个技能文件缺失。

`ts/run_brain.py --dry-run` 不连 adb，只在内存里走 3 轮。它不能代替上面的单测。

## 按场景读技能

| 场景 | 技能 |
|---|---|
| 改现役模块、补测试、提 PR | `.agents/skills/dontstarve-dev/SKILL.md` |
| 改 `config/coords.json` 或制作页签落点 | `.agents/skills/dontstarve-coords-calibration/SKILL.md` |
| 人已经允许上模拟器，要启动、暂停、对账、复盘 | `.agents/skills/dontstarve-live-verify/SKILL.md` |

没有对应技能的活，先对照本文件的红线，再动手。不要发明 `run_brain.py` 不存在的 CLI 参数。现有参数只有：`--goal`、`--target-logs`、`--batch-logs`、`--max-cycles`、`--offline`、`--reset-memory`、`--dry-run`。
