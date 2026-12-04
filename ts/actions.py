"""动作原子层：把"点/滑/返回/等事件"封装成可被决策层调用的确定性动作。

设计原则
1. 所有动作都有名字，决策层只能从**白名单**里选，无法自由指定坐标（这是最重要的安全属性）
2. 每个动作带**元数据**（依赖坐标 / 允许的面板 / 执行后的面板效果 / 人类可读描述），
   这些元数据同时被 state.py（算 mask）和 policy.py（喂模型语义）消费 —— 一处定义，两处使用
3. 人类化：落点抖动 ±3px、按压时长随机、动作间随机停顿、偶发"犹豫"停顿
4. 每个动作返回结构化结果，便于回放与统计

坐标键命名约定（action-calib 按这里的 keys 标定，改名等于破坏标定，勿动）
  世界入口   btn_guide / btn_quest / btn_map / btn_bag / btn_craft / btn_activity
  世界交互   btn_interact / btn_chop
  面板通用   panel_close（教学面板例外，见 panel_close_inset）
  面板专属   gate_home / btn_claim / dlg_ok / guide_row1_go / submit_material

注意 gate_home 挂在**地图面板**里（不是世界里那扇会随相机滚动的门）。

⚠️ 顶部图标簇（btn_activity / btn_reward）**不是固定槽位**：『活跃』图标是条件显示的，
隐藏时整排右移约 98px，同一坐标会落到『冒险指南』。这是静态单点在这簇上的固有缺陷，
mask 层无法判定（没有视觉）。缓解手段：两者误命中都落在**可被通用红 X 关闭的指南面板**，
且 claim_reward 用 ONCE_PER_PANEL 限死一次，损失有界。
旧名（open_guide/open_map/... ）通过 KEY_ALIASES 继续可用，已标定的坐标不会因为改名失效。
"""
import os, random, re, shutil, subprocess, sys, threading, time, json

# adb 解析顺序：ADB 环境变量 → PATH 里的 adb（Windows 即 adb.exe）→ macOS Homebrew 兜底。
ADB = (
    os.environ.get("ADB")
    or shutil.which("adb")
    or "/opt/homebrew/share/android-commandlinetools/platform-tools/adb"
)
SERIAL = os.environ.get("GAME_SERIAL", "emulator-5554")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COORDS_PATH = os.path.join(ROOT, "config", "coords.json")

# ---------- 基础 ----------
def _run(args, timeout=20):
    return subprocess.run([ADB, "-s", SERIAL] + args,
                          capture_output=True, timeout=timeout)

def human_delay(lo=0.25, hi=0.9, pause_prob=0.06, pause=(1.2, 2.6)):
    """动作之间的停顿。偶尔来一次长停顿，避免机械节律。"""
    time.sleep(random.uniform(lo, hi))
    if random.random() < pause_prob:
        time.sleep(random.uniform(*pause))

def tap(x, y, hold_ms=None, jitter=3):
    """人类化点击：落点抖动 + 随机按压时长。"""
    xx = x + random.randint(-jitter, jitter)
    yy = y + random.randint(-jitter, jitter)
    hold = hold_ms if hold_ms is not None else random.randint(55, 130)
    _run(["shell", f"input swipe {xx} {yy} {xx} {yy} {hold}"])
    return {"ok": True, "at": [xx, yy], "hold_ms": hold}

def swipe(p1, p2, dur_ms=None):
    dur = dur_ms or random.randint(180, 320)
    _run(["shell", f"input swipe {p1[0]} {p1[1]} {p2[0]} {p2[1]} {dur}"])
    return {"ok": True, "dur_ms": dur}

def back():
    _run(["shell", "input keyevent 4"])
    return {"ok": True}


def input_text(text, runner=None):
    """把文本送进当前焦点输入框。供 craft_skill 和单测 mock。

    纯 ASCII（无空格/壳元字符）走 `adb shell input text`；
    中文或空格走剪贴板再 KEYCODE_PASTE(279)。
    runner(args) 可注入，单测不必真打 adb。
    """
    run = runner or (lambda args, timeout=20: _run(args, timeout=timeout))
    if text is None:
        return {"ok": False, "err": "text is None"}
    s = str(text)
    if s == "":
        return {"ok": False, "err": "empty text"}
    if all(32 < ord(ch) < 127 and ch not in "&|;<>()'`\"\\" for ch in s):
        run(["shell", "input", "text", s.replace(" ", "%s")])
        return {"ok": True, "via": "input_text", "text": s}
    run(["shell", "cmd", "clipboard", "set-text", s])
    run(["shell", "input", "keyevent", "279"])
    return {"ok": True, "via": "clipboard", "text": s}

def home():
    _run(["shell", "input keyevent 3"])
    return {"ok": True}

# ---------- 事件同步 ----------
class LogTail:
    """后台 tail logcat，用于把'协议事件'当作同步原语。

    adb 不可用（离线 CI、没装 Android SDK、Windows 无 platform-tools）时优雅降级：
    proc=None、不起后台线程，drain() 返回 []、close() 安全空转。调用方不需要包 try。
    spawn=False 用于 dry-run，连 Popen 都不尝试。
    """
    def __init__(self, patterns, spawn=True):
        self.patterns = [re.compile(p) for p in patterns]
        self.buf = []
        self.lock = threading.Lock()
        self.proc = None
        self.t = None
        if not spawn:
            return
        try:
            self.proc = subprocess.Popen(
                [ADB, "-s", SERIAL, "logcat", "-v", "brief", "-T", "1"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1)
        except OSError:
            # 找不到 adb / 没有执行权限：当作没有事件源，不抛给主循环。
            self.proc = None
            return
        self.t = threading.Thread(target=self._pump, daemon=True); self.t.start()

    def _pump(self):
        proc = self.proc
        stdout = getattr(proc, "stdout", None)
        if stdout is None:
            return
        try:
            for line in stdout:
                if any(p.search(line) for p in self.patterns):
                    with self.lock:
                        self.buf.append((time.time(), line.strip()))
                        if len(self.buf) > 400: self.buf = self.buf[-200:]
        except (OSError, ValueError):
            # 进程被 terminate / 管道关闭：安静退出。
            return

    def since(self, ts):
        with self.lock:
            return [l for t, l in self.buf if t > ts]

    def drain(self):
        """取走并清空已缓冲事件；没有 adb 时恒为 []。"""
        with self.lock:
            out = self.buf
            self.buf = []
        return out

    def wait(self, regex, timeout=8.0, since=None):
        if self.proc is None:
            return None
        pat = re.compile(regex); t0 = time.time()
        base = since if since is not None else t0
        while time.time() - t0 < timeout:
            with self.lock:
                hits = [l for t, l in self.buf if t >= base and pat.search(l)]
            if hits: return hits[-1]
            time.sleep(0.05)
        return None

    def close(self):
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try: proc.terminate()
        except Exception: pass

# ---------- 坐标 ----------
# 键名别名：primary -> 兼容旧键。标定时只写 primary；旧坐标在过渡期仍然生效。
# （task-16 之前用 open_* 命名，改名后靠这张表兜住已 verified 的条目）
KEY_ALIASES = {
    "btn_guide":    ("open_guide",),
    "btn_map":      ("open_map",),
    "btn_bag":      ("open_bag",),
    "btn_craft":    ("open_craft",),
    "btn_activity": ("open_activity",),
    "gate_home":    ("enter_gate",),
    "btn_interact": ("interact",),
    "btn_chop":     ("chop",),
}


class Coords:
    """归一化坐标表：xf/yf 是屏幕比例，运行时按实际分辨率换算。
       这样用户改分辨率/DPI/缩放后不需要重新标定。

       verified 语义：True = 已实测点中过。**只有 verified 的坐标才算可用**，
       未标定/未验证的条目一律由 mask 屏蔽，绝不"猜一个位置先点着"。"""
    def __init__(self, path=COORDS_PATH):
        self.path = path
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                self.d = json.load(handle)
        else:
            self.d = {}
        self.w, self.h = self._probe_size()

    @staticmethod
    def _probe_size():
        """坐标空间 = screencap 的输出尺寸（= input tap 使用的显示空间）。
           只读 PNG 头的宽高，不解析画面内容。"""
        if os.environ.get("DS_COORDS_NO_PROBE"):
            return 2400, 1080
        try:
            raw = subprocess.run([ADB, "-s", SERIAL, "exec-out", "screencap", "-p"],
                                 capture_output=True, timeout=15).stdout
            if raw[:8] == b"\x89PNG\r\n\x1a\n":
                import struct
                w, h = struct.unpack(">II", raw[16:24])
                if 100 <= w <= 10000 and 100 <= h <= 10000:
                    return w, h
        except Exception:
            pass
        return 2400, 1080          # 兜底：标定时的基准分辨率

    def refresh(self):
        self.w, self.h = self._probe_size()
        return self.w, self.h

    def _resolve(self, key):
        """primary 键 → 实际存在的键（含别名回退）。都没有返回 None。"""
        if key in self.d: return key
        for alt in KEY_ALIASES.get(key, ()):
            if alt in self.d: return alt
        return None

    def get(self, key):
        r = self._resolve(key)
        if r is None: raise KeyError(f"坐标未标定: {key}")
        v = self.d[r]
        if "xf" in v:
            return (int(round(v["xf"] * self.w)), int(round(v["yf"] * self.h)))
        return (int(v["x"]), int(v["y"]))     # 兼容旧的绝对坐标

    def has(self, k):
        r = self._resolve(k)
        return r is not None and ("xf" in self.d[r] or "x" in self.d[r])

    def verified(self, k):
        """坐标存在且被实点验证过。verified 缺失按 False 处理（保守）。"""
        r = self._resolve(k)
        return self.has(r) and bool(self.d.get(r, {}).get("verified", False))

    def status(self, k):
        """'ok' | 'missing' | 'unverified' —— 给 mask 生成原因用。"""
        if not self.has(k): return "missing"
        if not self.verified(k): return "unverified"
        return "ok"

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(self.d, handle, ensure_ascii=False, indent=2)

# =====================================================================
# 面板词表 + 动作表
# =====================================================================
# 面板状态机里可能出现的一切"界面"。None = 世界（没有任何面板）。
# ★ 改动这个元组会让 state.py 的 one-hot 维度变化，模型侧需同步。
# 制作不再占面板态。页/子分类/格子收口到 craft_skill，这里只留「制作面板开着」和「放置中」。
PANELS = (None, "guide", "quest", "bag", "craft", "map",
          "activity", "reward", "dialog", "home", "shop", "tutorial",
          "placing")

# allow 的三种哨兵值
ANY   = "*"      # 任何状态都可用
WORLD = "world"  # 仅"无面板"（世界）可用
OPEN  = "open"   # 仅"有面板打开"时可用

# effect 的哨兵值
KEEP  = "keep"   # 不改变面板栈
RESET = "reset"  # 清空面板栈（回到世界）


class _Switch:
    """切换分类：**替换栈顶**而不是再压一层。

    制作面板的分类是同一个面板里的 tab，不是嵌套界面；用入栈会让
    panel_path 变成 世界/craft/craft_flower 这种假嵌套，关闭语义也会乱。
    """
    __slots__ = ("panel",)

    def __init__(self, panel): self.panel = panel
    def __repr__(self): return f"switch({self.panel})"


def switch(panel):
    return _Switch(panel)


# 面板重入冷却：某个面板刚被关掉后，N tick 内不许再打开它（防"开了就关、关了再开"死循环）
PANEL_REOPEN_COOLDOWN = 2

# 右上角红 X (panel_close) 实测通用的面板集合。
# 教学面板的 X 内缩，走 close_panel_inset；放置态走 place_cancel；都不要硬套这颗红 X。
# overlay 是感知层的兜底面板名：只有 clock.has_close_x() 真的在屏幕右上角看见红 X / 背包白 X
# 时才会产生，所以那颗 panel_close 落点一定存在，点它安全可靠。
CLOSE_OK = ("guide", "quest", "map", "bag", "craft", "activity", "home", "reward",
            "overlay")

# 同一"面板打开周期"内某动作最多用几次（面板一换就重置）。
# claim_reward 设 1 是因为顶部图标簇会平移：活跃图标隐藏时 btn_reward 会误开"冒险指南"，
# 状态机却以为在 reward 面板。限制成一次，最坏损失就是多点一下（落在指南的任务行上，
# 非付费/非破坏），且不会反复点。
ONCE_PER_PANEL = {"claim_reward": 1}

# 制作确认已收口到 craft_skill + 颜色定位，不再挂前置槽位。
REQUIRES_PRIOR = {}

# 任何路径都不许点的坐标键。craft_slot_6 在地皮子分类下是「商店地皮」付费入口。
# 动作表里已经拿掉格子，这颗闸留给 craft_skill 的 category 兜底和 run() 二次拒绝。
FORBIDDEN_COORDS = {"craft_slot_6"}

# 动作表：**唯一的定义处**。加动作 = 在这里加一行。
#
# never=True = **永久屏蔽**，与坐标无关：即使 coords.json 把它标成 verified 也不会放开。
# 用于"落点本身不可接受"的动作（例如制作网格里那一格是付费入口）。
#   keys        依赖的坐标键（缺任一 / 未 verified → 自动 mask）
#   allow       允许出现的前置面板状态（见上面三个哨兵）
#   effect      执行后对面板栈的影响（面板名=入栈 / None=出栈 / KEEP / RESET）
#   exec_enabled False = 只标定坐标、永不执行（submit_material）
#
# ★ 2026-12-01 按 action-calib 的实测结论修正（见 notes/13e §9）：
#   - 删除 back：实测 keyevent 4 关不掉本游戏任何面板，且无面板时点红 X 会打开地图
#   - enter_gate 改挂地图面板：gate_home 是地图里的固定按钮，世界里那扇门随相机滚动
#   - open_quest 改为世界动作：btn_quest 是"世界左侧追踪栏标题"，不在指南面板里
#   - claim_reward 收紧到 reward 面板：btn_claim 在活跃度宝箱里，活动中心那个位置是付费位
#   - close_panel 收紧到红 X 实测通用的面板：无面板时该点会打开地图
SPECS = [
    # ---- 世界（无面板） ----
    dict(name="open_guide", kind="tap", keys=["btn_guide"], allow=WORLD, effect="guide",
         desc="打开冒险指南全书，看章节目标该做什么（世界界面可用）"),
    dict(name="open_quest", kind="tap", keys=["btn_quest"], allow=WORLD, effect="quest",
         desc="打开任务面板，看已接/可接的任务（世界界面可用）"),
    dict(name="open_map", kind="tap", keys=["btn_map"], allow=WORLD, effect="map",
         desc="打开家园地图，可传送到家园之门/仓库（世界界面可用）"),
    dict(name="open_bag", kind="tap", keys=["btn_bag"], allow=WORLD, effect="bag",
         desc="打开背包查看物品（世界界面可用）"),
    dict(name="open_craft", kind="tap", keys=["btn_craft"], allow=WORLD, effect="craft",
         desc="打开配方面板制作工具/建筑（世界界面可用，内含付费地皮不要点）"),
    dict(name="open_activity", kind="tap", keys=["btn_activity"], allow=WORLD, effect="activity",
         desc="打开活动中心看当前活动（世界界面可用，内含充值入口不要点）"),
    dict(name="interact", kind="tap", keys=["btn_interact"], allow=WORLD, effect=KEEP,
         desc="与身边最近的对象互动：采集、对话、开箱子（世界界面可用）"),
    dict(name="chop", kind="tap", keys=["btn_chop"], allow=WORLD, effect=KEEP,
         desc="对身边的树/矿等资源砍伐采集（世界界面可用）"),
    dict(name="open_reward", kind="tap", keys=["btn_reward"], allow=WORLD, effect="reward",
         desc="打开活跃度宝箱面板领取奖励（世界界面可用）"),

    # ---- 面板 ----
    dict(name="close_panel", kind="tap", keys=["panel_close"], allow=CLOSE_OK, effect=RESET,
         desc="点右上角红色 X 关掉当前面板回到世界（仅面板打开时可用，一次只点一下）"),
    dict(name="enter_gate", kind="tap", keys=["gate_home"], allow=("map",), effect="home",
         desc="在地图里点「家园之门」，打开沙盒世界选择（仅地图面板可用）"),
    dict(name="goto_guide_task", kind="tap", keys=["guide_row1_go"], allow=("guide",), effect=KEEP,
         desc="点指南右侧第一条的「前往」，弹出目标详情（仅指南全书可用）"),
    dict(name="confirm_ok", kind="tap", keys=["dlg_ok"], allow=("dialog",), effect=None,
         desc="在确认弹窗里点「确定」接受当前操作（仅弹窗打开时可用）"),
    dict(name="open_tutorial", kind="tap", keys=["btn_tutorial"], allow=("quest",), effect="tutorial",
         desc="在任务面板里点「教学」，打开教学面板看基础/生存条目（仅任务面板可用）"),
    dict(name="close_panel_inset", kind="tap", keys=["panel_close_inset"], allow=("tutorial",),
         effect=RESET,
         desc="关掉教学面板（它的关闭按钮位置和其它面板不同，内缩在 (0.853,0.106)）"),
    dict(name="claim_reward", kind="tap", keys=["btn_claim"], allow=("reward",), effect=KEEP,
         desc="领取活跃度宝箱的奖励（仅在活跃度宝箱面板里可用）"),
    dict(name="submit_material", kind="tap", keys=["submit_material"], allow=("guide",),
         effect=KEEP, exec_enabled=False,
         desc="提交章节目标材料（只标定坐标，永不自动执行）"),


    # ---- 建筑放置态 ----
    # 道具制作确认后留在 craft；建筑确认后游戏进入放置，这两颗键只在 placing 有意义。
    # 坐标未实点，verified=false，mask 会挡住，不许拿占位坐标盲点。
    dict(name="place_confirm", kind="tap", keys=["btn_place_confirm"], allow=("placing",),
         effect=RESET,
         desc="建筑放置态点确认，把建筑放在当前落点（仅 placing 可用；坐标未标定前不可用）"),
    dict(name="place_cancel", kind="tap", keys=["btn_place_cancel"], allow=("placing",),
         effect=RESET,
         desc="建筑放置态点取消，退出放置回到世界（仅 placing 可用；坐标未标定前不可用）"),

    # ---- 兜底 ----
    dict(name="idle", kind="idle", keys=[], allow=ANY, effect=KEEP,
         desc="原地等一个 tick，什么都不做（兜底动作，没有更好的选择时才用）"),
]

SPEC_BY_NAME = {s["name"]: s for s in SPECS}
ACTION_NAMES = [s["name"] for s in SPECS]


def panel_action_map(specs=SPECS):
    """反推 面板 → 可用动作 的映射（task 要求的 PANEL_ACTIONS）。

    由 SPECS 派生而不是手写第二份，避免两张表打架。
    """
    m = {}
    for s in specs:
        if s.get("never"):        # 永久屏蔽的动作不进映射表，避免文档里看起来"可用"
            continue
        allow = s["allow"]
        if allow == ANY:
            targets = list(PANELS)
        elif allow == WORLD:
            targets = [None]
        elif allow == OPEN:
            targets = [p for p in PANELS if p is not None]
        else:
            targets = list(allow)
        for p in targets:
            m.setdefault(p, []).append(s["name"])
    return m


PANEL_ACTIONS = panel_action_map()

# 动作的语义描述（喂给决策模型当 criteria 的 value）。policy 直接引用这一份。
ACTION_DESC = {s["name"]: s["desc"] for s in SPECS}


def close_action_for(panel):
    """当前面板该用哪个关闭动作。没有安全关闭动作就返回 None，不许猜一颗红 X。"""
    if panel is None:
        return None
    if panel == "tutorial":
        return "close_panel_inset"
    if panel == "placing":
        return "place_cancel"
    if panel == "dialog":
        return "confirm_ok"
    if panel in CLOSE_OK:
        return "close_panel"
    return None


def _spec_public(s):
    """动作元数据的对外投影（不含实现，方便打印/序列化）。"""
    return {k: v for k, v in s.items() if k != "fn"}


def apply_effect(stack, effect):
    """面板状态机的单步转移。stack 是 list[str]，就地修改。"""
    if isinstance(effect, _Switch):          # 换分类：替换栈顶
        if stack: stack[-1] = effect.panel
        else: stack.append(effect.panel)
        return stack
    if effect == KEEP:
        return stack
    if effect is None:                       # 出栈：回上一级
        if stack: stack.pop()
        return stack
    if effect == RESET:                      # 清空：回世界
        stack.clear()
        return stack
    if not stack or stack[-1] != effect:     # 入栈：打开新面板
        stack.append(effect)
    return stack


# ---------- HUD 图标定位 ----------
# 顶部图标簇（活动 / 冒险指南 / 活跃）**不是固定槽位**，会随「活跃」显隐整体平移约 98px，
# 两套布局的活动图标区间（1685-1745 / 1765-1855）没有重叠点 —— 静态坐标在这簇上无解。
# 所以这两个键改走 ts/hud_locator.py 的模板匹配：先定位当前帧的真实位置再点，
# 图标不在场就**拒绝点击**（返回 ok=False，交给状态机重规划）。
# 定位器不可用时退回静态坐标（此时误命中的风险由 state.ONCE_PER_PANEL 兜底）。
LOCATE_KEYS = {"btn_activity": "activity", "btn_reward": "reward"}

# 运行时 python（miniconda）没有 numpy，而 hud_locator 需要它。
# 这里按优先级找一个能用的解释器走子进程；都没有就退回静态坐标。
# 不写死个人本机路径：优先 HUD_PYTHON，再试当前解释器和 PATH 里的 python。
HUD_PYTHON_CANDIDATES = [
    os.environ.get("HUD_PYTHON"),
    sys.executable,
    shutil.which("python3"),
    shutil.which("python"),
]
_HUD = {"tried": False, "kind": None, "backend": None}


def hud_backend():
    """探测 HUD 定位后端，结果缓存。返回 'inproc' | 'subprocess' | None。"""
    if _HUD["tried"]:
        return _HUD["kind"]
    _HUD["tried"] = True
    try:                                   # 首选：本进程直接 import（零额外开销）
        import hud_locator
        _HUD["kind"], _HUD["backend"], _HUD["mod"] = "inproc", hud_locator.HudLocator(), hud_locator
        return _HUD["kind"]
    except Exception:
        pass
    for py in HUD_PYTHON_CANDIDATES:       # 次选：带 numpy 的解释器走子进程
        if not py or not os.path.exists(py):
            continue
        try:
            r = subprocess.run([py, "-c", "import numpy, PIL"], capture_output=True, timeout=20)
            if r.returncode == 0:
                _HUD["kind"], _HUD["backend"] = "subprocess", py
                return _HUD["kind"]
        except Exception:
            continue
    return None


def _confirm_tap():
    """定位「建造/制作」按钮并点击。返回 dict 或 None（后端不可用）。

    与图标定位的区别：按钮**位置随弹窗锚点变**（2 列页 x≈1433 / 科技页 x≈1717，差 284px），
    而且有可用/禁用两态（橄榄黄 / 中性灰）。所以交给 hud_locator 按颜色找，
    禁用态默认**不点**（等于"材料不足，跳过"）。
    """
    kind = hud_backend()
    if kind == "inproc":
        return _HUD["mod"].tap_confirm()
    if kind == "subprocess":
        tsdir = os.path.dirname(os.path.abspath(__file__))
        code = ("import json,sys;sys.path.insert(0,%r);"
                "import hud_locator;print(json.dumps(hud_locator.tap_confirm(),ensure_ascii=False))"
                % tsdir)
        out = subprocess.run([_HUD["backend"], "-c", code], capture_output=True, timeout=90)
        for line in reversed(out.stdout.decode("utf-8", "replace").strip().splitlines()):
            if line.strip().startswith("{"):
                try: return json.loads(line)
                except Exception: break
        return {"ok": False, "reason": "确认按钮定位器无输出",
                "stderr": out.stderr.decode("utf-8", "replace")[:200]}
    return None


def _hud_tap(target):
    """定位并点击 target 图标。返回 {'ok','score','tapped'} 或 None（后端不可用）。"""
    kind = hud_backend()
    if kind == "inproc":
        return _HUD["backend"].tap(target)
    if kind == "subprocess":
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hud_locator.py")
        out = subprocess.run([_HUD["backend"], script, "--tap", target],
                             capture_output=True, timeout=90)
        for line in reversed(out.stdout.decode("utf-8", "replace").strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try: return json.loads(line)
                except Exception: break
        return {"ok": False, "reason": "定位器无输出",
                "stderr": out.stderr.decode("utf-8", "replace")[:200]}
    return None


# ---------- 状态提供者 ----------
# 由 state.StateBuilder 注册。有了它，run() 不只看坐标，还能拦住"当前面板下无意义"的动作。
# 为什么需要：skills 层（ts/skills.py）按固定步骤执行，**不看 mask**；若状态机认为面板开着，
# 技能却仍去点世界按钮，就会把点击打到错误的位置。run() 是最后一道闸。
_STATE_PROVIDER = None


def set_state_provider(fn):
    """注册状态查询回调。fn(action_name) -> (allowed: bool, reason: str|None)"""
    global _STATE_PROVIDER
    _STATE_PROVIDER = fn


def clear_state_provider():
    global _STATE_PROVIDER
    _STATE_PROVIDER = None


# ---------- 动作白名单 ----------
# 每个动作 = 名字 + 依赖坐标 + 元数据 + 实现。决策层只能选这里列出的名字。
def build_actions(coords: Coords, log: LogTail):
    A = {}

    def _make(spec):
        name, kind, keys = spec["name"], spec["kind"], list(spec["keys"])
        if kind == "idle":
            def fn():
                human_delay(0.6, 1.4)
                return {"ok": True}
        elif kind == "locate":                 # 颜色/模板定位，不吃静态坐标
            def fn():
                try:
                    r = _confirm_tap()
                except Exception as e:
                    return {"ok": False, "err": f"确认按钮定位异常: {type(e).__name__}: {e}"[:120]}
                if r is None:
                    return {"ok": False, "err": "确认按钮定位器不可用（无 numpy 解释器）"}
                if not r.get("ok"):
                    out = {"ok": False, "err": r.get("reason") or "确认按钮不可用",
                           "state": r.get("state"), "found": r.get("found")}
                    if r.get("bg_cream") is not None:   # 米色弹窗占比，排查误报用
                        out["bg_cream"] = r.get("bg_cream")
                    return out
                human_delay()
                return {"ok": True, "via": "hud-confirm", "at": r.get("tapped"),
                        "state": r.get("state")}
        else:
            key = keys[0]
            def fn():
                tgt = LOCATE_KEYS.get(key)
                if tgt:
                    try:
                        r = _hud_tap(tgt)
                    except Exception as e:          # 定位过程本身出错 → 不点，避免盲点
                        return {"ok": False, "err": f"HUD 定位异常: {type(e).__name__}: {e}"[:120]}
                    if r is not None:               # 后端可用：图标不在场就不点
                        if not r.get("ok"):
                            return {"ok": False, "err": "HUD 图标未匹配，未点击",
                                    "score": r.get("score"), "reason": r.get("reason")}
                        human_delay()
                        return {"ok": True, "via": "hud", "at": r.get("tapped"),
                                "score": r.get("score")}
                tap(*coords.get(key)); human_delay()   # 后端不可用 → 退回静态坐标
                return {"ok": True, "via": "static"}
        fn.__name__ = f"do_{name}"
        return fn

    for spec in SPECS:
        A[spec["name"]] = {
            "fn": _make(spec),
            "keys": list(spec["keys"]),
            "allow": spec["allow"],
            "effect": spec["effect"],
            "desc": spec["desc"],
            "exec_enabled": spec.get("exec_enabled", True),
            "never": spec.get("never", False),
            "blocked": spec.get("blocked"),
            "kind": spec["kind"],
            "locator": spec.get("locator"),
        }

    def run(name):
        if name in FORBIDDEN_COORDS or name == "craft_slot_6":
            return {"ok": False, "err": "永久屏蔽：craft_slot_6 是付费地皮入口，任何路径都不点"}
        if name not in A:
            return {"ok": False, "err": f"未知动作: {name}"}
        meta = A[name]
        if meta.get("never"):
            return {"ok": False, "err": f"动作 {name} 已永久屏蔽（落点不可接受）"}
        if not meta["exec_enabled"]:
            return {"ok": False, "err": f"动作 {name} 只标定不执行"}
        if meta.get("kind") != "locate":       # locate 类动作不吃静态坐标
            missing = [k for k in meta["keys"] if coords.status(k) != "ok"]
            if missing:
                return {"ok": False, "err": f"坐标未标定: {missing}"}
        # 最后一道闸：当前面板/场景下这个动作有没有意义（由 state.StateBuilder 提供）
        if _STATE_PROVIDER is not None:
            try:
                allowed, why = _STATE_PROVIDER(name)
            except Exception:
                allowed, why = True, None
            if not allowed:
                return {"ok": False, "err": f"状态拦截: {why or '当前状态不适用'}"}
        return meta["fn"]()

    return A, run


def whitelist(actions):
    return sorted(actions.keys())


def sync_policy_desc(policy_module=None):
    """已废弃空壳。policy.ACTION_DESC 直接 `from actions import ACTION_DESC`。"""
    return True


if __name__ == "__main__":
    # 冒烟测试：不点屏幕，只检查动作表结构与坐标状态
    c = Coords()
    print(f"屏幕坐标空间: {c.w}x{c.h}")
    print(f"动作数: {len(SPECS)}")
    for s in SPECS:
        st = [c.status(k) for k in s["keys"]]
        ok = all(x == "ok" for x in st) and s.get("exec_enabled", True)
        print(f"  {'✓' if ok else '·'} {s['name']:<16} keys={s['keys']} "
              f"allow={s['allow']} effect={s['effect']!r} state={st or '-'}")
    print("PANEL_ACTIONS:")
    for p, acts in PANEL_ACTIONS.items():
        print(f"  {str(p):<9} -> {acts}")
    if os.environ.get("SMOKE_TAP"):
        print("tap ->", tap(1200, 600)); print("back ->", back())
