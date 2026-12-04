---
name: dontstarve-coords-calibration
description: 饥荒新家园安全 UI 坐标标定 SOP。改 config/coords.json、制作页签或关闭红叉落点时使用。未获人类明确允许不得点击模拟器。
---

# dontstarve-coords-calibration

改 `config/coords.json` 之前读这一份，并先读 `AGENTS.md` 的红线。没有人明确允许，停。不要自己调用 adb，不要自己点模拟器。下面的点击由人执行，或人盯着执行。

## 文件格式

`config/coords.json` 是归一化表，不是像素表。

- `screen_base`：`[2400, 1080]`，标定当时的基准分辨率
- 每个键：`xf`、`yf`、`verified`、`note`
- `xf` / `yf` 是屏幕宽高的比例，范围 0–1
- 运行时 `actions.Coords.get` 按 screencap 的宽高换算。`DS_COORDS_NO_PROBE=1` 时不探设备，固定用 2400×1080
- `verified` 缺失按 false。只有 true 才算可用，mask 会挡住其余的

把一个键改成 `verified: true` 的唯一条件：人已经单点试探过，并且画面或内存增量对得上。坐标推算、目测、旧笔记里的像素，都不够。

## 永久禁区

这些键可以留在表里当警告，不许点，也不许改成 `verified: true`。

| 键 | 事实 |
|---|---|
| `craft_slot_6` | 2 列网格第 3 行第 2 格。地皮分类下是「商店地皮」付费入口。`verified` 必须保持 false。`FORBIDDEN_COORDS` 和 `craft_skill` 即使被人改成 true 也拒绝。CI 卡这条 |
| `submit_material` | 冒险指南里的提交。`exec_enabled=False`，`verified: false`，永不执行 |
| `dlg_ok` | 确认弹窗占位，`verified: false`。能触发它的入口是提交材料、宝箱补开、解锁世界，按红线不点 |
| 商城 / 充值 | 不新增落点。`open_activity` 的活动中心内含充值入口，不要点。活跃度领取只允许在 `reward` 面板，活动中心那个位置是付费位 |

`craft_cat_tile`（地皮分类）本身 `verified: false`，只用于识别和避开。不要用它去点格子。

## 五步标定

每一步都要人点头。一步对不上就停，`verified` 保持 false。

1. **抓帧，量中心。** 人确认可以截一帧之后，在当前分辨率上量按钮中心像素，再换成 `xf = x / 宽`、`yf = y / 高`。不要凭记忆写像素。顶部图标簇会随「活跃」显隐平移，旧的 1710/1808 不能直接复用。
2. **单点试探。** 只点这一下，人看着。走现有白名单动作或人亲手点。不要绕过 `FORBIDDEN_COORDS` 直接 `input tap`。禁区键连这一下都不许有。
3. **核对画面或内存增量。** 页签变了、面板开了、或者背包/仓库计数变了，才算点中。没反应就当没标定。点在空白上不算成功。
4. **先写 note，再改 `verified`。** `note` 里写日期、证据（帧路径或前后计数）、以及这个键在什么面板下才安全。没有这句，不许改 true。`craft_slot_6` 的 note 可以补充警告，但 `verified` 永远是 false。
5. **跑回归单测。** 仓库根目录：

```bash
DS_COORDS_NO_PROBE=1 PYTHONPATH=$PWD/ts python -m unittest ts/test_v2_nervous.py ts/test_phase1_arch.py ts/test_domain_kb.py ts/test_refactor.py
```

`ActionStateTests` 会读 `craft_slot_6` 仍被禁止。全绿之前不要开 PR。

## 家园火页 ≠ 沙盒火页

`skill_pack._craft_path`：`scene_kind == "sandbox"` 用 `CRAFT_CATEGORY_SANDBOX`，否则用家园表。

| 场景 | 火页键 | 现表 |
|---|---|---|
| 家园 | `craft_tab_fire` | `xf=0.9292`，`yf=0.3269`。最右列第 2 个图标，切到工具页。已实测 |
| 沙盒 | `craft_tab_fire_sandbox` | `xf=0.9292`，`yf=0.1713`。沙盒没有顶格绿植花，火页上移到第 1 格。已实测 |

在沙盒里点家园火页 `(约 2230, 353)` 会切到装备剑页。左栏分类和格子两套表相同：斧/铲走 `craft_cat_tools`，火把走 `craft_cat_light`。改页签时两套一起核对，不要只改一个键然后假设另一场景跟着动。

## 右上角红叉

`panel_close` 是 `xf=0.9187`，`yf=0.0509`。无面板时这个点落在小地图圆内，一点就开地图。

关面板前必须先确认红叉还在。判定函数是：

```text
clock.has_red_close_x(img, xf=0.9187, yf=0.0509, half=28, thresh=0.12)
```

面板开着时红像素占比约 0.35，世界画面是 0。返回 false 就不许点关闭。教学面板的叉是内缩的 `panel_close_inset`（`xf=0.8525`，`yf=0.1056`），不要拿 `panel_close` 去关它。

`run_brain` 的红叉检测复用本轮时钟截图，用完即清。不要为了关面板再把这张图送进皮层。
