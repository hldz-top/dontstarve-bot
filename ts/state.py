"""状态层：把"当前局面"压成定长向量，供决策模型（jev）在几百毫秒内消费。

分三档，缺哪档就置 0 并用 available 位标出来，绝不假装有数据：
  A. 可稳定获得：游戏协议事件（日志）、脚本自维护的面板状态、ACE 开关
  B. 待接通：il2cpp 对象状态（血/背包/坐标）—— 由 ts/gamestate.py 提供
  C. 不可得：视觉信息（本项目不使用）

本文件负责两件事（task-18 B/C）：
  B. mask 状态化：mask = 坐标齐备(且 verified) AND 面板前置满足 AND 场景前置满足
                   AND 动作可执行 AND 不在冷却期
  C. 面板状态机：用动作历史重放"面板栈"，让 panel 尽量接近真实界面
                 （面板词表与每个动作的 effect 都定义在 actions.py，这里只做重放）
"""
import json, os, re, shutil, subprocess, time

import actions as A                       # 面板词表 / 动作元数据 / 状态机转移函数
from actions import PANELS, KEEP, RESET, ANY, WORLD, OPEN, apply_effect

# adb 解析顺序：ADB 环境变量 → PATH 里的 adb（Windows 即 adb.exe）→ macOS Homebrew 兜底。
ADB = (
    os.environ.get("ADB")
    or shutil.which("adb")
    or "/opt/homebrew/share/android-commandlinetools/platform-tools/adb"
)
SERIAL = os.environ.get("GAME_SERIAL", "emulator-5554")

# 协议事件 → 场景推断（名字来自 logcat 实测）
PROTO_SCENE = [
    ("ON_Server_Enter_Game_Normal_Rsp", "game"),
    ("ON_Server_Enter_Room_Rsp",        "room"),
    ("ON_Server_Enter_Game_Fail",       "fail"),
]

EVENT_PATTERNS = [
    r"GStarveProtocolImpl:ON_Server_\w+",
    r"GStarveBase:ON_Server_\w+",
    r"EC\.isROOT",
    r"TSSInit",
]

# 场景白名单：某些场景下只有极少数动作有意义（登录失败时点什么都不对）
SCENE_ONLY = {
    # back 已从动作库删除（实测 keyevent 4 关不掉本游戏面板），失败场景只剩兜底
    "fail": ("idle",),
}


class StateBuilder:
    def __init__(self, logtail, coords, actions):
        self.log = logtail
        self.coords = coords
        self.actions = actions
        self.t0 = time.time()
        self.last_scene = "unknown"
        self.panel = None            # 由动作历史重放得出（见 _panel_stack）
        self.panel_stack = []
        self.last_action = -1
        self.history = []            # [(tick, action_idx, ok)]
        self.il2cpp = None           # 待 gamestate.py 注入
        self.mask_reason = {}        # 动作名 -> 被屏蔽的原因（调试/报告用）
        self._last_mask = None       # 最近一次快照的 {动作名: 0/1}，供 actions.run() 复核
        self.panel_reconciled = False
        self._reconcile_after = 0    # 视觉校准后，只重放这之后的动作
        self._pending_effects = []   # 高层技能回报的面板效果（如 placing）
        # 是否在世界内：True/False 由 loop 用内存判据（position+user_obj_id）注入，
        # None = 未知。只有**明确为 False** 才拦动作——标题页/登录页点什么都错。
        self.in_world = None
        A.set_state_provider(self.mask_lookup)

    # ---- A 档：可稳定获得 ----
    def _scene_from_events(self):
        hits = self.log.since(self.t0)
        for line in reversed(hits):
            for pat, name in PROTO_SCENE:
                if pat in line:
                    self.last_scene = name
                    return name
        return self.last_scene

    def _ace_switches(self):
        """ACE 关键开关（可选，慢路径）。读不到就返回 None。"""
        try:
            out = subprocess.run(
                ["/opt/miniconda3/bin/python3", "ts/tree_dump.py", "map30"],
                capture_output=True, timeout=25,
                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                env={**os.environ,
                     "PYTHONPATH": os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pylib")}
            ).stdout.decode("utf-8", "replace")
            m = {}
            for k in ("down_mrpcs", "emu_tp", "enable_mrpcs_lib_parse"):
                mm = re.search(rf"{k}\s+=\s+(\d+)", out)
                if mm: m[k] = int(mm.group(1))
            return m or None
        except Exception:
            return None

    # ---- C 档：面板状态机 ----
    def _panel_timeline(self, names):
        """重放动作历史 → (时间线, 当前栈, 本面板周期内的动作计数)。

        面板是脚本**自维护**的，没有视觉/内存证据可读，所以只能靠"动作 → 预期效果"
        推演。这就是 actions.py 里 effect 字段存在的理由：漏一个动作，面板就会漂。

        counters 在面板一换就清空，用来实现"同一面板周期内最多用 N 次"（ONCE_PER_PANEL）。
        """
        stack, tl = [], []
        ctx = {"counters": {}, "last_name": {}, "last_prefix": {}}
        prefixes = tuple({p for v in A.REQUIRES_PRIOR.values() for p in v})
        epoch = None                      # 上一次记录的"当前面板"
        start = getattr(self, "_reconcile_after", 0) or 0
        for entry in self.history[start:]:
            try:
                tick, idx = entry[0], entry[1]
            except Exception:
                continue
            # 高层技能写进时间线的面板效果。多次 snapshot 重放同一段历史，结果不变。
            if isinstance(idx, tuple) and idx and idx[0] == "effect":
                try:
                    ok = entry[2]
                except Exception:
                    ok = True
                if ok:
                    apply_effect(stack, idx[1])
                tl.append((tick, stack[-1] if stack else None))
                continue
            if not isinstance(idx, int) or not (0 <= idx < len(names)):
                continue
            name = names[idx]
            meta = self.actions.get(name)
            if not meta:
                continue
            cur = stack[-1] if stack else None
            if cur != epoch:              # 换了面板 → 全部计数清零
                for v in ctx.values():
                    v.clear()
                epoch = cur
            # 失败的动作（坐标没标定 / 图标没匹配到 / 被状态拦截）**什么都没做**，
            # 不能把它的 effect 算进去，否则面板栈会凭空多出一层。
            try:
                ok = entry[2]
            except Exception:
                ok = True
            if ok:
                apply_effect(stack, meta.get("effect", KEEP))
                ctx["counters"][name] = ctx["counters"].get(name, 0) + 1
                ctx["last_name"][name] = tick
                for pre in prefixes:
                    if name.startswith(pre):
                        ctx["last_prefix"][pre] = tick
            tl.append((tick, stack[-1] if stack else None))
        return tl, stack, ctx

    def _reopen_blocked(self, effect, timeline):
        """面板重入冷却：刚关掉的面板 N tick 内不许再开，防"开了就关、关了再开"。"""
        if not isinstance(effect, str) or effect in (KEEP, RESET):
            return False
        if not timeline:
            return False
        next_tick = timeline[-1][0] + 1
        last_close, prev = None, None
        for tick, p in timeline:
            if prev == effect and p != effect:
                last_close = tick
            prev = p
        if last_close is None:
            return False
        return (next_tick - last_close) <= A.PANEL_REOPEN_COOLDOWN

    # ---- B 档：mask 状态化 ----
    def _bad_keys(self, keys):
        bad = []
        for k in keys:
            st = self.coords.status(k)
            if st != "ok":
                bad.append(f"{k}({'未标定' if st == 'missing' else '未验证'})")
        return bad

    @staticmethod
    def _panel_ok(allow, panel):
        if allow == ANY:   return True
        if allow == WORLD: return panel is None
        if allow == OPEN:  return panel is not None
        return panel in allow

    @staticmethod
    def _requires_ok(name, ctx):
        """前置动作是否满足：本面板周期内、且在上一次自身执行之后，前置动作跑过。"""
        for pre in A.REQUIRES_PRIOR.get(name, ()):
            t_pre = ctx["last_prefix"].get(pre)
            t_self = ctx["last_name"].get(name)
            if t_pre is None or (t_self is not None and t_self >= t_pre):
                return False
        return True

    def compute_mask(self, names, panel, scene, timeline, ctx=None):
        mask, reasons = [], {}
        ctx = ctx or {"counters": {}, "last_name": {}, "last_prefix": {}}
        for n in names:
            meta = self.actions[n]
            why = None
            bad = self._bad_keys(meta.get("keys", []))
            if meta.get("never"):
                why = "永久屏蔽（落点不可接受）"
            elif meta.get("blocked"):
                why = f"暂不开放（{meta['blocked']}）"
            elif not meta.get("exec_enabled", True):
                why = "只标定不执行"
            elif self.in_world is False and n != "idle":
                # 标题页/登录页：除了空转，任何点击都可能落在 QQ/微信登录按钮或
                # 用户协议勾选框上，把人的登录流程搅乱。明确不在世界就一律拦死。
                why = "不在世界（标题/登录页）"
            elif bad:
                why = "坐标" + "/".join(bad)
            elif not self._panel_ok(meta.get("allow", ANY), panel):
                why = f"面板={panel} 下无意义"
            elif scene in SCENE_ONLY and n not in SCENE_ONLY[scene]:
                why = f"场景={scene} 下只允许 {'/'.join(SCENE_ONLY[scene])}"
            elif not self._requires_ok(n, ctx):
                why = f"需要先做 {'/'.join(A.REQUIRES_PRIOR[n])}*"
            elif ctx["counters"].get(n, 0) >= A.ONCE_PER_PANEL.get(n, 1 << 30):
                why = f"本面板内已用过 {ctx['counters'][n]} 次"
            elif self._reopen_blocked(meta.get("effect"), timeline):
                why = f"面板 {meta['effect']} 刚关闭，冷却中"
            mask.append(0 if why else 1)
            if why: reasons[n] = why
        return mask, reasons

    def mask_lookup(self, name):
        """给 actions.run() 用的状态查询：当前状态下这个动作是否被 mask 掉。

        没有快照过（_last_mask 为 None）时一律放行 —— 宁可漏拦，也不要因为没算过就拒绝执行。
        """
        if not self._last_mask or name not in self._last_mask:
            return True, None
        if self._last_mask[name]:
            return True, None
        return False, self.mask_reason.get(name)

    def reconcile_panel(self, world_visible):
        """世界顶栏 HUD 在场、内部栈却非空：清栈，防开环面板漂移。

        返回是否做了校准。panel_reconciled 只在真正清过栈时为 True。
        之后的 snapshot 不再重放校准点之前的动作，否则栈会被历史立刻填回来。
        """
        self.panel_reconciled = False
        if not world_visible:
            return False
        if not self.panel_stack and self.panel is None:
            return False
        self.panel_stack.clear()
        self.panel = None
        self._pending_effects = []
        # 截断点落在当前历史末尾：之前的 placing/craft 效果不再重放
        self._reconcile_after = len(self.history)
        self.panel_reconciled = True
        return True

    def note_effect(self, effect):
        """把高层面板效果写进时间线。连续 snapshot 重放同一结果，不会丢。"""
        if not effect:
            return
        tick = (self.history[-1][0] + 1) if self.history else 0
        self.history.append((tick, ("effect", effect), True))

    # ---- 组装 ----
    def snapshot(self, use_ace=False):
        names = sorted(self.actions.keys())
        scene = self._scene_from_events()
        ace = self._ace_switches() if use_ace else None
        il = self.il2cpp if isinstance(self.il2cpp, dict) else {}

        # 面板栈由历史重放得出；外部（loop.py 的 ACTION_EFFECT）写 sb.panel 会被这里覆盖，
        # 因为这里的推演覆盖全部动作，比 loop.py 的局部表更完整。
        timeline, stack, ctx = self._panel_timeline(names)
        self.panel_stack = stack
        self.panel = stack[-1] if stack else None
        panel = self.panel

        mask, reasons = self.compute_mask(names, panel, scene, timeline, ctx)
        self.mask_reason = reasons
        self._last_mask = dict(zip(names, mask))

        snap = {
            "t": round(time.time() - self.t0, 2),
            "scene": scene,
            "panel": panel,
            "panel_path": "/".join(["世界"] + [str(p) for p in stack]),
            "last_action": self.last_action,
            "history": self.history[-8:],
            "ace": ace,
            "il2cpp": il,
            "in_world": self.in_world,
            # 原样透传：缺键 / None 都保持 None，禁止收成 {} 或 []
            "inventory": il["inventory"] if "inventory" in il else None,
            "nearby": il["nearby"] if "nearby" in il else None,
            "panel_reconciled": bool(self.panel_reconciled),
            "actions": names,
            "mask": mask,
            "mask_reason": reasons,
        }
        snap["vector"] = self.vectorize(snap, names)
        return snap

    def _action_keys(self, names):
        return [k for n in names for k in self.actions[n]["keys"]]

    def vectorize(self, snap, names):
        """定长数值向量。布局固定，模型侧按同样顺序解释。"""
        v = []
        # 1) 场景 one-hot 8
        scenes = ["unknown", "game", "room", "fail", "home", "sandbox", "shop", "dialog"]
        v += [1.0 if snap["scene"] == s else 0.0 for s in scenes]
        # 2) 面板 one-hot len(PANELS)（词表在 actions.PANELS，None=世界）
        v += [1.0 if snap["panel"] == p else 0.0 for p in PANELS]
        # 3) ACE 三值（缺失 = -1）
        ace = snap.get("ace") or {}
        for k in ("down_mrpcs", "emu_tp", "enable_mrpcs_lib_parse"):
            v.append(-1.0 if k not in ace else ace[k] / 100.0)
        # 4) il2cpp 占位：血/饿/理智/背包总数/坐标xy（缺失或 None = -1）
        #    None 是合法输出（坐标读不出时就是 None），不能直接 float() ——
        #    否则一帧读不到坐标就把整个 snapshot 炸掉。
        il = snap.get("il2cpp") or {}
        for k in ("hp", "hunger", "sanity", "bag_n", "px", "py"):
            val = il.get(k)
            try:
                v.append(-1.0 if val is None else float(val))
            except (TypeError, ValueError):
                v.append(-1.0)
        # 5) 历史：最近 4 步原子动作。高层 effect 元组不是动作索引，跳过。
        atomic = [h for h in (snap.get("history") or [])
                  if isinstance(h, (list, tuple)) and len(h) >= 3 and isinstance(h[1], int)]
        for i in range(4):
            if i < len(atomic):
                _, a, ok = atomic[-1 - i]
                v += [a / max(1, len(names) - 1), 1.0 if ok else 0.0]
            else:
                v += [-1.0, -1.0]
        # 6) 动作掩码
        v += [float(x) for x in snap["mask"]]
        return v

def vector_layout(n_actions):
    """返回 (段名, 起始下标, 长度)，供模型侧对齐。"""
    seg = []
    i = 0
    for name, ln in (("scene", 8), ("panel", len(PANELS)), ("ace", 3), ("il2cpp", 6), ("history", 8)):
        seg.append((name, i, ln)); i += ln
    seg.append(("mask", i, n_actions)); i += n_actions
    return seg, i

if __name__ == "__main__":
    print(f"面板词表 ({len(PANELS)}): {PANELS}")
    print(f"面板 → 可用动作 ({len(A.PANEL_ACTIONS)} 组):")
    for p, acts in A.PANEL_ACTIONS.items():
        print(f"  {str(p):<9} -> {acts}")
    n = len(A.ACTION_NAMES)
    print(f"向量长度（{n} 个动作）: {vector_layout(n)[1]}")
    print("布局:", vector_layout(n)[0])
