## 改动说明

<!-- 做了什么，为什么。不要只贴文件名。 -->

## 关联模块

<!-- 勾实际碰到的。没碰到的留空。 -->

- [ ] 感官 `sensory` / `clock` / `waterline`
- [ ] 脊髓 `reflex_shield`
- [ ] 小脑 `muscle_memory` / `skill_pack`
- [ ] 海马体 `hippocampus`
- [ ] 大脑 `cortex` / `run_brain`
- [ ] 坐标 `config/coords.json`
- [ ] 知识库 `knowledge/` / `domain_kb.py`
- [ ] 文档 / 规范
- [ ] 其它：

## 红线自检

- [ ] 没点、没放开 `craft_slot_6`（`verified` 仍是 false），没动商城、充值、`submit_material`
- [ ] 没有盲猜或伪造任何 `verified: true`；改了坐标的，note 里有日期和证据
- [ ] 没有向公开仓塞入逆向笔记、二进制解包产物或个人绝对路径
- [ ] 没有自动化删档/新建档，没有加断线重连 watchdog
- [ ] 没有注入游戏进程，没有模拟器内悬浮 APK；没有把 `allow_discover` 改成生产默认开启
- [ ] `BOT_MODE=prod` 路径没有把截图发给外部 LLM
- [ ] 没有硬编码或提交 `OPENCODE_GO_KEY` / `JEV_KEY`
- [ ] 真机入库仍是 `min(bag_drop, house_gain)`，没有改成单边记账
- [ ] 时钟仍按真实扇区漆色动态扫描，没有写死单一季节角度
- [ ] 没有在无人确认的情况下对模拟器发起自动操作

## 本地单测

命令：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

退出码：

输出（贴原始摘要，不要只写“通过了”）：

```text
```

## 实机验收

纯离线改动写「未上机」。上过机的按 `dontstarve-live-verify` 填写：

- [ ] 未上机
- [ ] 人已明确允许本次操作；角色在游戏内，不是登录页
- [ ] 0 死亡
- [ ] 0 假入库（背包减少且仓库增加，取较小值）
- [ ] 仓库真实增量达到本轮目标（不要拿历史 `warehouse_log` 当进度）
- [ ] `BOT_MODE=prod`，没有向模型发送截图

证据（HUD 字段、仓库前后计数、录像路径。录像不要提交进 git）：
