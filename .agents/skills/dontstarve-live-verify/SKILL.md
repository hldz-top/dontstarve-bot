---
name: dontstarve-live-verify
description: 饥荒新家园实机验收与排错 SOP。仅在人类明确允许上模拟器之后使用。助手不得自行调用 adb 或点击设备。
---

# dontstarve-live-verify

人已经明确允许上机之后，用这一份做启动、暂停、对账和复盘。红线在 `AGENTS.md`。助手读到本技能也不许自己调用 adb，不许自己点模拟器。命令由人执行，或人盯着执行。

## 启动前

四条都要满足，缺一条就停：

1. 人用一句话允许这次实机操作。上次的允许不算这次。
2. 模拟器和 adb 就绪。现役代码不写死 adb：按 `ADB` 环境变量 → `PATH` 里的 `adb`（Windows 为 `adb.exe`）→ macOS Homebrew 路径 `/opt/homebrew/share/android-commandlinetools/platform-tools/adb` 顺序自动解析；序列号读 `GAME_SERIAL`，缺省 `emulator-5554`。这不是 `run_brain.py` 的 CLI 参数，没有 `--serial`。Windows 上把 Platform Tools 加进 `PATH`，或先 `$env:ADB="C:\...\adb.exe"`。
3. 角色已经在游戏里，不是登录页、不是 QQ/微信扫码页。标题页残留内存里 hp/hunger/sanity 也可以是 140/160/140，不能用这三项判断在世界内。人对着画面确认。若要读内存，只允许 `read_states(allow_discover=False)`。返回 `None` 就停，不要改成 `allow_discover=True` 去扫堆。`discover()` 冷却 300 秒，生产默认关闭，扫堆会触发 ACE K8 杀进程。
4. 密钥只在当前 shell 的环境变量里：`OPENCODE_GO_KEY`，空则皮层回退读 `JEV_KEY`。不写进文件，不 `echo`，不进 git。没有钥匙也可以跑，皮层会本地降级，但那就不是在验收模型路径。

实机 shell 里不要留着 `DS_COORDS_NO_PROBE=1`，除非画面确定是 2400×1080。这个变量是给离线单测跳过分辨率探测的。

## 启动

`BOT_MODE` 缺省就是 `prod`。不要设成 `debug`。prod 下调试截图入口会抛，皮层用户消息也不带图像字段。

Phase 3b（2 组，40 原木）：

```bash
export BOT_MODE=prod
export OPENCODE_GO_KEY='<YOUR_OPENCODE_GO_KEY>'
PYTHONPATH="$PWD/ts" python3 ts/run_brain.py --goal wood_2_stacks
```

Windows PowerShell：

```powershell
$env:BOT_MODE="prod"; $env:OPENCODE_GO_KEY="<YOUR_OPENCODE_GO_KEY>"; $env:PYTHONPATH="$PWD\ts"; python ts/run_brain.py --goal wood_2_stacks
```

Phase 4 才用 `--goal wood_20_stacks`（目标 400，单批 140）。不要提前拿 400 当本轮验收。

存在的可选参数只有 `--target-logs`、`--batch-logs`、`--max-cycles`（默认 120）、`--offline`、`--reset-memory`。`--offline` 让皮层不联网。`--reset-memory` 会清掉本轮已入库进度并写回 `config/memory_v2.json`，验收时不要加，除非人明确要重开一局计数。

进程退出码：`summary.done` 为真才是 0，否则 1。Ctrl-C 不是成功。

## 看 HUD

主循环把状态原子写到 `config/hud_state.json`，事件追加到 `config/hud_events.jsonl`。这两个文件在 `.gitignore` 里，不要提交。干跑不会写它们。

人在另一个终端读本机文件即可，不必再 adb：

```bash
python3 -c 'import json; print(json.dumps(json.load(open("config/hud_state.json")), ensure_ascii=False, indent=2))'
tail -n 30 config/hud_events.jsonl
```

看这些字段：`goal.deposited_logs`、`goal.target_logs`、`warehouse_log`、`scene`、`phase`、`source`、`reflex`、`waterline`。`deposited_logs` 是本轮新入仓，`warehouse_log` 含历史存量，两者不相等是正常的。`source` 为 `fallback` 表示没叫模型；为 `opencode_go` 时用户消息仍应只是紧凑 JSON，没有截图字段。

连续无进展（默认 6 次，不是 CLI 参数）写 `config/escalation_v2.json`，原因 `STALL_ESCALATE`。皮层自己放弃则是 `CORTEX_ESCALATE`。看到升级文件就停，不要在同一局里加一个重连循环。

## 紧急暂停与恢复

打开小地图会暂停沙盒。这是人的急刹车，不是要写进机器人的自动动作。

1. 先停掉 `run_brain.py`（Ctrl-C）。不停的话，脊髓 R2 可能把刚打开的地图当成遮挡面板关掉。
2. 人点右上小地图 `btn_map`（表内 `xf=0.8917`，`yf=0.1065`；2400×1080 下约 2140,115）。画面顶部应出现「游戏已经自动暂停!」。血、理智、饥饿停止变化。
3. 恢复时只点一次红叉，而且红叉必须还在。判定是 `clock.has_red_close_x`（`xf=0.9187`，`yf=0.0509`）。无面板时这个点落在小地图圆里，会把地图又打开。用 `panel_close`，不要另估一个像素。
4. 人决定要不要重新启动。不要在暂停没确认之前把进程拉起来。

## 仓库双账

家园仓库懒加载：面板没打开时，内存里的存量经常是半份。`skill_pack` 入库路径会在打开后再读一次。人复核时同样先开仓库，再记数。

记一笔入库只认：

```text
actual = min(背包原木减少, 仓库原木增加)
```

两边都读到了，背包少了但仓库没涨：日志是「背包读数减少 N 但仓库未增长（前→后），不计入库」。这时 `deposited_logs` 不得增加。只有背包一侧变化，不算数。离线单测没注入仓库时的退路，不适用于实机。

原木以外的松果、种子进 `junk_deposited`，不进木头战役进度。

## 录屏复盘

人来录，助手不要自己跑 adb。录的是验收过程，不是让机器人看图。

```bash
ADB="${ADB:-$(command -v adb || true)}"
ADB="${ADB:-/opt/homebrew/share/android-commandlinetools/platform-tools/adb}"
SERIAL="${GAME_SERIAL:-emulator-5554}"
"$ADB" -s "$SERIAL" shell screenrecord --time-limit 180 /sdcard/ds-review.mp4
"$ADB" -s "$SERIAL" pull /sdcard/ds-review.mp4 .
```

180 秒不够就人再录一段。录像留在本机，不进 git（大文件，也不要塞进 PR 附件以外的仓库路径）。

不要用 `python3 ts/clock.py` 当验收。它的默认守卫会在低血时点击回家。

## 通过标准

Phase 3b 同时满足才算过：

- 0 死亡。看画面，角色没有倒下或重开。不要用标题页残留三维判断还活着。
- 0 假入库。每一次计入的原木都有背包减少和仓库增加，且取两者较小值。
- 真实仓库增量达到本轮目标。`wood_2_stacks` 是新入仓 40，不是仓库里历史上已经有 40。
- 零截图发模型。`BOT_MODE=prod`，没有把帧放进皮层请求。时钟像素只留在本机读轮盘和红叉。
