"""主循环：慢决策（选一个技能）+ 快执行（原子动作或高层步骤）。

没有网络看门狗。内存读取：启动时最多 discover 一次（dry-run 不做），
循环里只快读，allow_discover=False。
"""
import argparse, json, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import actions as A
import state as S
import policy as P
import guard as G
import screen_guard as SG
import safety as SAFETY
import threat as THREAT
import nightwatch as NIGHT
import task_planner as TP

# 这些动作 / 高层步骤要求人在世界里，面板开着就得先关
WORLD_ATOMIC = {
    "chop", "interact", "open_map", "open_bag", "open_craft",
    "open_activity", "open_reward", "open_guide", "open_quest",
}
HIGH_LEVEL = {"craft", "move_to"}


def step_needs_world(step):
    if isinstance(step, dict):
        return step.get("op") in ("craft", "move_to", "gather")
    return step in WORLD_ATOMIC


def close_before(panel, steps):
    """面板开着、下一步却要世界：插入这个面板自己的关闭动作。

    tutorial 用 close_panel_inset，不能硬套 close_panel（位置不对，会卡死）。
    """
    steps = list(steps or [])
    if not steps or not step_needs_world(steps[0]):
        return steps
    act = A.close_action_for(panel)
    if not act:
        return steps
    return [act] + steps


def _opt(d, key):
    if not isinstance(d, dict) or key not in d:
        return None
    return d[key]


def _map_state(st):
    if not st:
        return None
    # 坐标读不出就是**未知**，不许写成 (0,0)：否则 move_to 会以为站在原点照常寻路。
    pos = st.get("position")
    px = pz = None
    if isinstance(pos, (list, tuple)) and len(pos) >= 3:
        try:
            px = round(float(pos[0]), 3)
            pz = round(float(pos[2]), 3)
        except Exception:
            px = pz = None
    return {
        "hp": st.get("health", -1),
        "hunger": st.get("hunger", -1),
        "sanity": st.get("sanity", -1),
        "px": px,
        "py": pz,
        "in_world": st.get("in_world"),
        "inventory": st["inventory"] if "inventory" in st else None,
        "nearby": st["nearby"] if "nearby" in st else None,
    }


# ---- 状态获取阶梯：内存优先，识图只做兜底交叉验证 ----
# 抓一帧实测 ~1.9s（瓶颈是 adb 传 10MB 裸帧，不是 ZNCC），所以画面判定不进主路径。
HUD = {"val": None, "ts": 0.0, "has": False}


def _hud_in_world(every=10.0):
    """抓一帧看世界顶栏在不在。True/False/None(抓不到)。结果按 every 秒缓存。

    连"抓失败"也缓存：否则抓屏挂掉时会每 tick 都白等 1.9s。
    """
    now = time.time()
    if HUD["has"] and (now - HUD["ts"]) < every:
        return HUD["val"]
    try:
        from hud_locator import HudLocator
        v = HudLocator().detect_world_hud().get("in_world")
        # None(判不了) 必须原样保留：bool(None)=False 会把"不知道"说成"确定不在"
        HUD["val"] = None if v is None else bool(v)
    except Exception:
        HUD["val"] = None
    HUD["has"] = True
    HUD["ts"] = now
    return HUD["val"]


def _with_in_world(GS, st):
    """状态源没给 in_world 时，用 gamestate_fast 里那唯一一份判据补齐。"""
    if not isinstance(st, dict) or "in_world" in st:
        return st
    try:
        return GS.mark_in_world(dict(st))
    except Exception:
        return st


def _acquire(GS, dry_run=False, hud_every=10.0):
    """返回 (mapped, in_world, how)。

    1) 内存快读（0.2s）：判据明确就直接用，**不抓屏**（绝大多数 tick 走这条）
    2) 内存说不确定/不在世界时，抓一帧交叉验证：
         画面也不在世界 → 确认是标题/登录页，空转，**绝不扫堆**（登录页扫堆是 ACE 风险）
         画面在世界     → 缓存地址过期（重登/换场景），按 300s 冷却重扫一次
    没有第 2 步就会死锁：重登后 player_self 失效，内存永远说"不在世界"。
    """
    try:
        st = GS.read_states(allow_discover=False, units=False)
    except Exception:
        st = None
    st = _with_in_world(GS, st)
    mapped = _map_state(st)
    if dry_run:
        return mapped, (mapped or {}).get("in_world"), "dry"
    if mapped is not None and mapped.get("in_world"):
        return mapped, True, "mem"

    hud = _hud_in_world(hud_every)
    if hud is False:
        return mapped, False, "hud"
    if hud is None:
        return mapped, (mapped or {}).get("in_world"), "mem-only"
    try:
        st = GS.read_states(allow_discover=True)
    except Exception:
        st = None
    st = _with_in_world(GS, st)
    mapped = _map_state(st) or mapped
    return mapped, (mapped or {}).get("in_world"), "rediscover"


def _run_step(step, run, coords, il, dry_run):
    if isinstance(step, str):
        if dry_run:
            return {"ok": True, "dry_run": True, "action": step}
        return run(step)
    op = step.get("op")
    if dry_run:
        return {"ok": True, "dry_run": True, "op": op}
    if op == "craft":
        import craft_skill as CS
        sk = CS.CraftSkill(
            coords, run,
            confirm_tap_fn=A._confirm_tap,
            text_input_fn=A.input_text,
            tap_fn=lambda key: A.tap(*coords.get(key)),
        )
        return sk.execute(
            step.get("recipe"), step.get("cn") or step.get("recipe"),
            is_building=bool(step.get("building")), dry_run=False,
        )
    if op == "move_to":
        import move_skill as MS
        ms = MS.MoveSkill(coords, swipe_fn=A.swipe)
        px = _opt(il, "px")
        pz = _opt(il, "py")
        # ⚠️ 世界坐标本来就有负数（实测 x=-25.95），只能判 None，不能判 <0
        if px is None or pz is None:
            return {"ok": False, "reason": "玩家坐标未知，无法移动"}
        return ms.move_toward((px, pz), tuple(step.get("pos") or (0, 0)))
    return {"ok": False, "err": "未知高层步骤: %s" % op}


def _reconcile(sb):
    """非 dry-run 才抓屏。失败吞掉，不让定位器缺依赖把循环打死。"""
    try:
        from hud_locator import HudLocator
        r = HudLocator().detect_world_hud()
        if r.get("in_world"):
            sb.reconcile_panel(True)
    except Exception:
        pass


PERCEIVE = {"ts": 0.0, "nearby": None, "inv": None, "inv_ts": 0.0}


def _perceive(GS, args, inv, near, ttl=None):
    """慢感知：按 TTL 刷新 once 的 nearby（3.4s/次，不能每 tick 做）。

    主循环每 tick 只读 0.26s 的快状态；"周围有什么"这种重活缓着来。
    """
    ttl_n = args.perceive_ttl if ttl is None else ttl
    ttl_i = getattr(args, "inv_ttl", 60.0)
    if not GS:
        return inv, near
    now = time.time()
    need_n = ttl_n > 0 and (PERCEIVE["nearby"] is None or (now - PERCEIVE["ts"]) >= ttl_n)
    need_i = ttl_i > 0 and (PERCEIVE["inv"] is None or (now - PERCEIVE["inv_ts"]) >= ttl_i)
    if not need_n and not need_i:
        return (PERCEIVE["inv"] if PERCEIVE["inv"] is not None else inv), PERCEIVE["nearby"]
    try:
        # 只读需要的那几项：units 3.4s、inventory 8.6s，都不便宜
        st = GS.read_states(allow_discover=False, units=need_n, inventory=need_i)
    except Exception:
        st = None
    if isinstance(st, dict):
        if need_n:
            PERCEIVE["nearby"] = st.get("nearby")
            PERCEIVE["ts"] = now
            near = st.get("nearby")
        if need_i:
            if st.get("inventory") is not None:
                PERCEIVE["inv"] = st.get("inventory")
                inv = st.get("inventory")
            PERCEIVE["inv_ts"] = now
    return inv, near


def _grab():
    from hud_locator import _screencap
    return _screencap()


def _settle_once(rounds):
    """进世界后清活动通知/广告弹层。返回 settle 的结果 dict。

    清不掉时调用方必须停手：这些弹层上常有首充、礼包、限时折扣，
    位置又多半在屏幕正中偏下，盲点的代价可能是真实扣费。
    """
    try:
        import settle as ST
    except Exception as e:
        return {"ok": None, "phase": "import", "reason": type(e).__name__}
    try:
        coords = A.Coords()
        return ST.settle(coords, lambda k: A.tap(*coords.get(k)), rounds=rounds,
                         log=lambda m: print(m, flush=True))
    except Exception as e:
        return {"ok": None, "phase": "error", "reason": type(e).__name__}


def _campaign_stacks(name):
    import re
    m = re.search(r"(\d+)", name or "")
    return int(m.group(1)) if m else 20


def _policy_view(snap, planner, stage):
    """给 jev 的视图。执行仍用原始快照，这里只补阶段和缺失前置。"""
    view = dict(snap or {})
    view["campaign_stage"] = stage
    missing = []
    try:
        missing = list((planner.check_preflight(snap) or {}).get("missing") or [])
    except Exception:
        missing = list(view.get("missing") or [])
    view["missing"] = missing
    goal = getattr(getattr(planner, "state", None), "goal", None)
    if goal and not view.get("goal"):
        view["goal"] = goal
    return view


_LOC_CARRY = ("axe", "goldenaxe", "torch", "flint", "cutgrass", "twigs", "log")


def _loc_summary(snap):
    """首 tick 给人看的定位行。标签、场景、坐标、三维、随身工具原料、空格。"""
    snap = snap or {}
    pos = snap.get("position")
    coord = "?"
    if isinstance(pos, (list, tuple)) and len(pos) >= 2 and pos[0] is not None:
        z = pos[2] if len(pos) >= 3 else pos[1]
        if z is not None:
            try:
                coord = "(%.0f,%.0f)" % (float(pos[0]), float(z))
            except (TypeError, ValueError):
                coord = "?"
    inv = snap.get("inventory")
    if not isinstance(inv, dict):
        carry = "未知"
    else:
        bits = []
        for key in _LOC_CARRY:
            if key not in inv:
                continue
            try:
                n = int(inv.get(key) or 0)
            except (TypeError, ValueError):
                n = 0
            if n:
                bits.append("%s×%s" % (key, n))
        eq = snap.get("equipped")
        held = eq.get("prefab") or eq.get("name") if isinstance(eq, dict) else eq
        if isinstance(held, str) and held:
            bits.append("手持%s" % held)
        carry = " ".join(bits) if bits else "无"
    return (
        "[loc] 位置=%s 场景=%s 坐标=%s hp=%s hunger=%s sanity=%s 随身=%s 空格=%s"
        % (
            snap.get("location_label") or "未知位置",
            snap.get("scene_kind") or snap.get("scene") or "?",
            coord,
            snap.get("hp"),
            snap.get("hunger"),
            snap.get("sanity"),
            carry,
            snap.get("bag_free_slots"),
        )
    )


def _snap_logs(snap):
    snap = snap or {}
    inv = snap.get("inventory")
    if isinstance(inv, dict) and "log" in inv:
        try:
            return int(inv.get("log") or 0)
        except (TypeError, ValueError):
            return 0
    raw = snap.get("log")
    if raw is not None and not isinstance(raw, (dict, list)):
        try:
            return int(raw or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def _slim_delta(delta):
    if not isinstance(delta, dict) or not delta:
        return {}
    out = {}
    for k, v in delta.items():
        if isinstance(v, bool) or v is None or isinstance(v, (int, float, str)):
            out[str(k)] = v
        else:
            try:
                out[str(k)] = int(v)
            except (TypeError, ValueError):
                out[str(k)] = str(v)[:40]
    return out


def _pick_campaign_skill(allowed, planner, snap, args):
    """有钥匙且不是 dry-run 才问 jev。否则按规划器把缺的前置排在白名单最前，取首个。"""
    allowed = allowed or {}
    if (not args.dry_run) and os.environ.get("JEV_KEY") and allowed:
        try:
            pick, _conf, _probs = P.choose_skill(
                snap, allowed, getattr(planner.state, "goal", None) or args.goal)
            if pick in allowed:
                return pick, {}, "jev"
        except Exception as e:
            print("[campaign] jev 不可用，改走规划器：%s" % type(e).__name__, flush=True)
    pre = planner.check_preflight(snap)
    for name in pre.get("prep_skills") or []:
        if name in allowed:
            return name, {}, "planner"
    if allowed:
        return next(iter(allowed)), {}, "planner"
    return "idle", {}, "planner"


def _sandbox_clock_fn(grab_fn=None, phase_fn=None):
    """只在 Perception 确认是沙盒后才会被调用。抓屏失败就返回 None，不猜夜。"""
    def _fn():
        try:
            if grab_fn is not None or phase_fn is not None:
                img = grab_fn() if grab_fn else None
                return phase_fn(img) if phase_fn else None
            import clock
            import hud_locator
            return clock.phase(hud_locator._screencap())
        except Exception:
            return None
    return _fn


def _campaign_perception(args, home_level):
    """整段战役只建一个 Perception。dry-run 不接内存、不接时钟。"""
    import perception as PERC
    if args.dry_run:
        return PERC.Perception(gs_mod=None, clock_fn=None, home_level=home_level)
    gs = None
    try:
        import gamestate_fast as gs
    except Exception as e:
        print("[campaign] 内存状态未接通：%s" % type(e).__name__, flush=True)
        gs = None
    return PERC.Perception(
        gs_mod=gs, clock_fn=_sandbox_clock_fn(), home_level=home_level,
    )


def _live_registry(perc):
    """非 dry-run 才接点击/移动/制造。LogTail 会拉 logcat，干跑不许进这里。"""
    import skill_pack as SP
    import move_skill as MS
    import craft_skill as CS
    coords = A.Coords()
    log = A.LogTail(S.EVENT_PATTERNS)
    _acts, run = A.build_actions(coords, log)

    def tap_fn(*a, **_k):
        if len(a) == 1 and isinstance(a[0], str):
            return run(a[0])
        if len(a) == 1 and isinstance(a[0], (tuple, list)) and len(a[0]) >= 2:
            return A.tap(a[0][0], a[0][1])
        if len(a) >= 2:
            return A.tap(a[0], a[1])
        return None

    move = MS.MoveSkill(coords, swipe_fn=A.swipe)
    craft = CS.CraftSkill(
        coords, run,
        confirm_tap_fn=A._confirm_tap,
        text_input_fn=A.input_text,
        tap_fn=lambda key: A.tap(*coords.get(key)),
    )

    def craft_fn(name, snap=None):
        cn = {"axe": "斧子", "torch": "火把", "shovel": "铲子"}.get(name, name)
        src = snap
        if src is None:
            src = getattr(perc, "_full", None)
        scene = None
        if isinstance(src, dict):
            scene = src.get("scene_kind") or src.get("scene")
        # 沙盒火页在右列第 1 格，不能沿用家园第 2 格（那一格在沙盒是装备剑）。
        path = SP._craft_path(name, scene)
        if path and all(coords.verified(k) for k in path):
            got = craft.execute(
                name, cn, strategy="category",
                tab_key=path[0], cat_key=path[1], slot_key=path[2],
            )
            if isinstance(got, dict) and got.get("next_panel") == "craft" and coords.verified("panel_close"):
                try:
                    A.tap(*coords.get("panel_close"))
                except Exception:
                    pass
                got = dict(got)
                got["next_panel"] = None
            return got
        return {
            "ok": False,
            "code": "NO_TOOL",
            "reason": "分类坐标未验证，拒绝未验证的搜索制作",
            "recipe": name,
        }

    reg = SP.build_registry(
        tap_fn=tap_fn,
        read_fast_fn=perc.read_fast,
        read_full_fn=lambda: perc.read_full(force=True),
        move_skill=move,
        craft_skill=craft,
        craft_fn=craft_fn,
        coords=coords,
        run_fn=run,
        escape_settle_s=1.6,
        enter_settle_s=1.5,
    )
    reg._craft_coords = coords
    return reg, log


_PHASE_RISK_SKILLS = (
    "woodcut", "gather_flint", "gather_cutgrass", "gather_twigs", "enter_sandbox",
)
_PHASE_RISK_CODES = ("NO_TARGET", "STUCK", "TIMEOUT")


def _long_miss_needs_refresh(skill_name, result):
    """砍树/采集失败但刚漫游或挥了至少 2 秒：旧 day 不能再盖住黄昏。"""
    if skill_name not in _PHASE_RISK_SKILLS:
        return False
    if getattr(result, "ok", False):
        return False
    if getattr(result, "code", None) not in _PHASE_RISK_CODES:
        return False
    delta = getattr(result, "delta", None) or {}
    if isinstance(delta, dict):
        roam = delta.get("roam_dist")
        if roam not in (None, 0, 0.0, ""):
            return True
        if delta.get("trees_found"):
            return True
    try:
        cost = float(getattr(result, "cost_s", 0) or 0)
    except (TypeError, ValueError):
        return False
    return cost >= 2.0


def _refresh_after_skill(perc, skill_name, result):
    """有实际动作才丢掉 TTL，并补一次快读。原地待命不刷。

    沙盒长砍/寻林失败也丢掉 TTL，避免下 tick 死守 10 秒前的 time_phase=day。
    """
    if perc is None or skill_name in ("idle",):
        return
    delta = getattr(result, "delta", None) or {}
    acted = bool(getattr(result, "ok", False)) or bool(delta)
    if not acted and not _long_miss_needs_refresh(skill_name, result):
        return
    try:
        perc.invalidate()
        perc.read_fast()
    except Exception:
        pass


def _phase_refresh_due(tick, phase_seen, now):
    """缓存命中时：每隔 1 tick 刷一次相位；超过 8 秒没刷也刷。"""
    last_tick = phase_seen.get("tick")
    last_ts = phase_seen.get("ts") or 0.0
    if last_tick is None or int(tick) - int(last_tick) >= 1:
        return True
    try:
        return float(now) - float(last_ts) >= 8.0
    except (TypeError, ValueError):
        return True


def _refresh_cached_phase(perc, snap, tick, phase_seen):
    """全量 TTL 还没过期时，只补沙盒时钟，不重读堆。"""
    if not isinstance(snap, dict) or snap.get("scene_kind") != "sandbox":
        return snap
    clock = getattr(perc, "clock_fn", None)
    if not callable(clock):
        return snap
    now = time.time()
    if not _phase_refresh_due(tick, phase_seen, now):
        return snap
    try:
        got = clock()
    except Exception:
        got = None
    phase = None
    parser = getattr(perc, "_parse_phase", None)
    if callable(parser):
        try:
            phase = parser(got)
        except Exception:
            phase = None
    if not phase and isinstance(got, str) and got in ("day", "dusk", "night"):
        phase = got
    phase_seen["ts"] = now
    phase_seen["tick"] = tick
    if not phase:
        return snap
    snap["time_phase"] = phase
    cached = getattr(perc, "_full", None)
    if isinstance(cached, dict):
        cached["time_phase"] = phase
    return snap


def _read_campaign_snap(perc, ttl, tick, phase_seen):
    """非 dry-run 的一帧。缓存命中且在沙盒时补刷 time_phase，黄昏才能秒切守夜。"""
    full_obj = getattr(perc, "_full", None)
    ts_before = getattr(perc, "_full_ts", None)
    snap = perc.read_full(force=False, ttl=ttl) or {}
    if not isinstance(snap, dict):
        return {}
    cache_hit = (
        full_obj is not None
        and getattr(perc, "_full", None) is full_obj
        and getattr(perc, "_full_ts", None) == ts_before
    )
    if cache_hit:
        return _refresh_cached_phase(perc, snap, tick, phase_seen)
    if snap.get("scene_kind") == "sandbox" and callable(getattr(perc, "clock_fn", None)):
        phase_seen["ts"] = time.time()
        phase_seen["tick"] = tick
    return snap


def run_campaign(args):
    """三层控制环。dry-run 不读内存、不点屏幕、不写 config、不问网络。

    没有网络看门狗。escalate 落盘后退出码 0。
    Perception 在循环外只建一次，沙盒时钟也只挂这一份。
    """
    import rule_engine as RE
    import campaign as CAMP
    import skill_pack as SP

    stacks = _campaign_stacks(args.campaign)
    home_level = 4
    # path=False：不落盘。真跑才写 config/campaign.json。
    planner = CAMP.CampaignPlanner(path=False if args.dry_run else None)
    planner.plan_wood_campaign(target_stacks=stacks, home_level=home_level)
    monitor = CAMP.ExpectationMonitor(path=False if args.dry_run else None)
    engine = RE.RuleEngine()
    perc = _campaign_perception(args, home_level)
    log = None
    if args.dry_run:
        registry = SP.build_registry()
    else:
        registry, log = _live_registry(perc)
        planner.coords = getattr(registry, "_craft_coords", None)
    runner = SP.SkillRunner(registry, dry_run=bool(args.dry_run))
    ttl = getattr(args, "perceive_ttl", 12.0)
    if ttl is None:
        ttl = 12.0

    print("[campaign] %s target_logs=%s dry_run=%s" % (
        args.campaign, planner.state.target_logs, bool(args.dry_run)), flush=True)

    prev_scene = None
    loc_printed = False
    phase_seen = {"ts": 0.0, "tick": None}
    try:
        for t in range(args.ticks):
            if args.dry_run:
                snap = {
                    "scene_kind": "home",
                    "home_level": home_level,
                    "hp": 140,
                    "hunger": 160,
                    "sanity": 140,
                    "time_phase": None,
                    "inventory": {},
                    "bag_free_slots": 20,
                    "panel": None,
                    "equipped": None,
                    "in_world": True,
                    "hostiles": [],
                    "nearby": [],
                    "choppable_trees": [],
                }
            else:
                try:
                    snap = _read_campaign_snap(perc, ttl, t, phase_seen)
                except Exception as e:
                    print("[campaign] 感知失败 %s" % type(e).__name__, flush=True)
                    snap = {"scene_kind": "unknown", "home_level": home_level, "panel": None}
            if (not args.dry_run) and (not loc_printed):
                print(_loc_summary(snap), flush=True)
                loc_printed = True
            prev_scene = _watch_campaign_scene(planner, snap.get("scene_kind"), prev_scene)
            decision = engine.evaluate(snap, campaign=planner.state)
            if decision is not None:
                skill_name = decision.skill
                params = decision.params or {}
                src = "rule:%s" % decision.rule_id
                stage = planner.state.stage
            else:
                stage = planner.next_stage(snap)
                allowed = planner.allowed_skills(snap)
            view = _policy_view(snap, planner, stage)
            if decision is None:
                skill_name, params, src = _pick_campaign_skill(allowed, planner, view, args)
            if args.dry_run:
                result = SP._res(True, "OK", "dry-run:%s" % skill_name, False, delta={})
            else:
                result = runner.execute(skill_name, params, snap)
                _note_campaign(planner, skill_name, result, snap=snap)
                _refresh_after_skill(perc, skill_name, result)
            obs = monitor.observe(result, view, planner.state, skill=skill_name)
            line = {
                "tick": t,
                "campaign": args.campaign,
                "stage": stage,
                "skill": skill_name,
                "src": src,
                "ok": bool(getattr(result, "ok", False)),
                "code": getattr(result, "code", None),
                "dry_run": bool(args.dry_run),
                "scene": snap.get("scene_kind") or snap.get("scene"),
                "loc": snap.get("location_label"),
                "phase": snap.get("time_phase"),
                "log": _snap_logs(snap),
                "free": snap.get("bag_free_slots"),
                "reason": getattr(result, "reason", "") or "",
                "delta": _slim_delta(getattr(result, "delta", None)),
            }
            print(json.dumps(line, ensure_ascii=False), flush=True)
            if stage == "CAMPAIGN_DONE" or planner.state.stage == "CAMPAIGN_DONE":
                st = planner.state
                print("[campaign] 达成 %s deposited=%s/%s stage=%s stats=%s" % (
                    st.goal, st.deposited_logs, st.target_logs, st.stage,
                    json.dumps(st.stats, ensure_ascii=False),
                ), flush=True)
                return 0
            if obs.get("escalate"):
                print(json.dumps({
                    "escalate": True,
                    "reason": obs.get("reason"),
                    "path": obs.get("path"),
                }, ensure_ascii=False), flush=True)
                return 0
        print("[campaign] done stage=%s ticks=%s" % (planner.state.stage, args.ticks), flush=True)
        return 0
    finally:
        if log is not None:
            try:
                log.close()
            except Exception:
                pass


def _watch_campaign_scene(planner, scene, prev):
    """切进沙盒就清家园不可达。场景未知时保持上一场景，避免误判。"""
    if scene == "sandbox" and prev != "sandbox":
        clear = getattr(planner, "clear_home_unreachable", None)
        if callable(clear):
            clear()
    if scene:
        return scene
    return prev


def _woodcut_counts_as_tree(delta):
    """纯漫游（只有 roam_dist、没捡到木）不要算砍倒一棵。"""
    if not isinstance(delta, dict):
        return True
    try:
        logs = float(delta.get("log") or 0)
    except (TypeError, ValueError):
        logs = 0.0
    if logs > 0:
        return True
    return "roam_dist" not in delta


def _note_campaign(planner, skill_name, result, snap=None):
    delta = getattr(result, "delta", None) or {}
    if not isinstance(delta, dict):
        delta = {}
    stats = planner.state.stats
    ok = bool(getattr(result, "ok", False))
    if ok and skill_name == "woodcut" and _woodcut_counts_as_tree(delta):
        stats["trees_chopped"] = int(stats.get("trees_chopped") or 0) + 1
    if ok and skill_name == "craft_axe":
        stats["axes_crafted"] = int(stats.get("axes_crafted") or 0) + 1
    if ok and skill_name == "craft_torch":
        stats["torches_crafted"] = int(stats.get("torches_crafted") or 0) + 1
    if ok and skill_name == "night_hold":
        try:
            made_torch = int(delta.get("torch") or 0)
        except (TypeError, ValueError):
            made_torch = 0
        if made_torch > 0:
            stats["torches_crafted"] = int(stats.get("torches_crafted") or 0) + 1
    if skill_name == "escape_home" and getattr(result, "ok", False):
        stats["escapes"] = int(stats.get("escapes") or 0) + 1
    note = getattr(planner, "note_skill_result", None)
    if callable(note):
        note(skill_name, result, snap=snap)
    if skill_name == "enter_sandbox" and getattr(result, "ok", False):
        clear = getattr(planner, "clear_home_unreachable", None)
        if callable(clear):
            clear()
    deposited = 0
    if skill_name in ("warehouse_deposit", "return_home_deposit"):
        try:
            deposited = int(delta.get("deposited") or 0)
        except (TypeError, ValueError):
            deposited = 0
    if deposited > 0:
        planner.record_deposit(deposited)
    else:
        planner.save()


def _configure_utf8_stdio():
    """Windows 控制台默认 cp1252/GBK，打印中文日志会 UnicodeEncodeError。

    有 reconfigure 就切到 UTF-8 + replace；没有（被重定向到 StringIO 等）就跳过。
    """
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            try:
                _s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main():
    _configure_utf8_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--ticks", type=int, default=20)
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--plan-steps", type=int, default=int(os.environ.get("JEV_PLAN_STEPS", "3")))
    ap.add_argument("--plan-ttl", type=float, default=60.0, help="计划最长存活秒数")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--goal", default="推进冒险指南")
    ap.add_argument("--ace-every", type=int, default=20)
    ap.add_argument("--reconcile-every", type=int, default=0,
                    help="每 N tick 用世界 HUD 校准面板栈；0=关闭。非 dry-run 动作失败时也会试一次")
    ap.add_argument("--hud-every", type=float, default=10.0,
                    help="内存判据不确定时，隔多少秒才允许抓一帧交叉验证（抓帧 ~1.9s）")
    ap.add_argument("--wait-world", type=float, default=0.0,
                    help="启动后最多等这么多秒进入世界（登录后用）；0=不等")
    ap.add_argument("--settle-rounds", type=int, default=2,
                    help="进世界后最多点几次关闭键清弹层；0=不点只判")
    ap.add_argument("--no-settle", action="store_true", help="完全跳过弹层清理")
    ap.add_argument("--light-every", type=float, default=15.0,
                    help="每隔多少秒检查一次亮度/点火把；0=关闭")
    ap.add_argument("--flee-radius", type=float, default=4.5,
                    help="附近威胁进入这个半径就考虑躲避；0=关闭")
    ap.add_argument("--inv-ttl", type=float, default=60.0,
                    help="背包慢感知缓存秒数（整包读约 8.6s）；0=不读背包")
    ap.add_argument("--perceive-ttl", type=float, default=25.0,
                    help="nearby 慢感知缓存秒数；0=每次规划都重读")
    ap.add_argument("--campaign", default=None,
                    help="战役名，如 wood_20_stacks。给定后走三层控制环")
    ap.add_argument("--bot-mode", default=None, choices=["prod", "debug"],
                    help="prod 禁止调试截图；默认不改环境变量")
    args = ap.parse_args()

    if args.dry_run:
        # 离线验证不抓屏、不扫堆
        os.environ["DS_COORDS_NO_PROBE"] = "1"
    if args.bot_mode:
        os.environ["BOT_MODE"] = args.bot_mode
    if args.campaign:
        if not os.environ.get("BOT_MODE"):
            os.environ["BOT_MODE"] = "prod"
        # 不在这里加网络看门狗。dry-run 也不问 jev。
        sys.exit(run_campaign(args) or 0)

    coords = A.Coords()
    # dry-run 不拉 logcat：没有 adb 的离线 CI 上也必须能跑完。
    log = A.LogTail(S.EVENT_PATTERNS, spawn=not args.dry_run)
    acts, run = A.build_actions(coords, log)
    sb = S.StateBuilder(log, coords, acts)
    gd = G.Guard(max_ticks=args.ticks, max_minutes=args.minutes)

    GS = None
    try:
        import gamestate_fast as GS
    except Exception as e:
        print(f"[init] il2cpp 状态：未接通（{type(e).__name__}）")

    if GS is not None:
        try:
            mapped, iw, how = _acquire(GS, dry_run=args.dry_run, hud_every=args.hud_every)
            sb.il2cpp = mapped
            # 未知一律当"不在世界"处理（fail closed）：宁可空转，也不要在
            # 标题页/登录页盲点，那里每一下点击都可能碰到登录按钮或协议勾选框。
            sb.in_world = bool(iw)
            print("[init] il2cpp 状态：", "在世界" if iw else "不在世界",
                  "(%s)" % how, mapped)
        except Exception as e:
            sb.in_world = False
            print(f"[init] il2cpp 状态：未接通（{type(e).__name__}）")

    if args.wait_world > 0 and GS is not None and not args.dry_run:
        deadline = time.time() + args.wait_world
        while time.time() < deadline and not sb.in_world:
            print("[wait] 还没进世界，%.0fs 后再看（最多等到 %s）" % (
                3.0, time.strftime("%H:%M:%S", time.localtime(deadline))), flush=True)
            time.sleep(3.0)
            try:
                mapped, iw, how = _acquire(GS, hud_every=args.hud_every)
                if mapped is not None:
                    sb.il2cpp = mapped
                sb.in_world = bool(iw)
            except Exception:
                pass
        print("[wait] %s" % ("已进入世界，开始跑" if sb.in_world else "等待超时，仍不在世界"))

    print(f"[init] 动作 {len(acts)} 个；计划步数 {args.plan_steps}；TTL {args.plan_ttl}s")

    plan_q = []
    plan_ts = 0.0
    plan_miss = 0
    cur_skill = None
    stats = {"plan_calls": 0, "plan_ms": 0, "executed": 0, "replanned": 0}
    last_panel = None
    last_scene = None
    LIGHT = {"ts": 0.0}
    settled = False          # 本轮进世界后弹层是否已确认清干净
    prev_in_world = False
    fail_streak = 0          # 连续动作失败次数，超阈值就重新确认弹层

    for t in range(args.ticks):
        if GS is not None:
            try:
                mapped, iw, how = _acquire(GS, dry_run=args.dry_run,
                                           hud_every=args.hud_every)
                if mapped is not None:
                    sb.il2cpp = mapped
                sb.in_world = bool(iw)
            except Exception:
                pass
        # 刚进世界（或刚确认在世界）先清弹层：顶栏被盖住时，动作会直接点到弹层上。
        if sb.in_world and (not settled or not prev_in_world):
            if args.dry_run or args.no_settle:
                settled = True
            else:
                r = _settle_once(args.settle_rounds)
                if r.get("ok") is True:
                    settled = True
                    if r.get("taps"):
                        print("[settle] 已清弹层：%s" % ",".join(r["taps"]), flush=True)
                elif r.get("ok") is False:
                    # 关不掉：宁可空转等人，也不带着弹层盲点
                    settled = False
                    sb.in_world = False
                    print("[settle] 弹层清不掉：%s；帧=%s" % (
                        r.get("reason"), r.get("shot")), flush=True)
                else:
                    # 判不了（模板缺失/抓屏失败）：保留内存判据，不为识图卡死
                    settled = True
        prev_in_world = bool(sb.in_world)

        # 保命优先：血量/理智过低直接撤离回家（实测理智个位数会被暗影怪打死）
        if (not args.dry_run) and sb.in_world:
            retreated, why = SAFETY.guard(sb.il2cpp or {}, A.tap, log=lambda m: print(m, flush=True))
            if retreated:
                print(json.dumps({"tick": t, "action": "go_home", "ok": True,
                                  "why": "保命撤离: %s" % why, "src": "safety"}, ensure_ascii=False),
                      flush=True)
                time.sleep(8)
                continue

        # 夜间值守：每隔 --light-every 秒看一次左上角轮盘（不是亮度），
        # 判定为夜晚才点/换火把；看不到轮盘（家园）就不动——家园是安全区，且亮度不可靠
        if (not args.dry_run) and sb.in_world and args.light_every > 0 \
                and (time.time() - LIGHT["ts"]) > args.light_every:
            LIGHT["ts"] = time.time()
            try:
                st_now = (GS.read_states(allow_discover=False, inventory=True) or {}) if GS else {}
                inv_now = st_now.get("inventory")
                items_now = st_now.get("inventory_items")
                acted, why = NIGHT.auto(sb.il2cpp or {}, _grab, A.tap,
                                        lambda: inv_now, read_items=lambda: items_now,
                                        log=lambda m: print(m, flush=True))
                if acted:
                    print(json.dumps({"tick": t, "action": "equip_torch", "ok": True,
                                      "why": why, "src": "night"}, ensure_ascii=False), flush=True)
            except Exception as e:
                print("[night] 值守异常 %s" % type(e).__name__, flush=True)

        # 躲避怪物：附近有威胁（且贴脸/多只/血量低）就先走开
        if (not args.dry_run) and sb.in_world and args.flee_radius > 0:
            try:
                near_now = PERCEIVE["nearby"]
                if near_now:
                    need, why = THREAT.should_flee(sb.il2cpp or {}, near_now,
                                                   radius=args.flee_radius)
                    if need:
                        import move_skill as _MS
                        mv = _MS.MoveSkill(coords, swipe_fn=A.swipe)
                        acted, reason = THREAT.avoid(
                            lambda: (GS.read_states(allow_discover=False, units=True) or {}),
                            mv, log=lambda m: print(m, flush=True))
                        print(json.dumps({"tick": t, "action": "flee", "ok": bool(acted),
                                          "why": reason, "src": "threat"}, ensure_ascii=False),
                              flush=True)
            except Exception as e:
                print("[threat] 规避异常 %s" % type(e).__name__, flush=True)

        if not sb.in_world:
            # 标题/登录页：不规划、不点、不扫堆。等人工登录（或 --wait-world 到点）。
            print(json.dumps({"tick": t, "action": "idle", "ok": True,
                              "why": "不在世界（标题/登录页），等人工登录",
                              "panel": None, "src": "gate", "left": 0},
                             ensure_ascii=False), flush=True)
            if not args.dry_run:
                time.sleep(1.0)
            continue
        use_ace = (not args.dry_run) and args.ace_every and (t % args.ace_every == 0)
        snap = sb.snapshot(use_ace=use_ace)
        if (not args.dry_run) and args.reconcile_every and t % args.reconcile_every == 0:
            _reconcile(sb)
            snap = sb.snapshot(use_ace=False)

        expired = (time.time() - plan_ts) > args.plan_ttl
        state_changed = (snap["panel"] != last_panel) or (snap["scene"] != last_scene)
        need_plan = (not plan_q) or expired or plan_miss >= 2 or (state_changed and plan_miss > 0)

        meta = {}
        if need_plan:
            t0 = time.time()
            skill = None
            il = sb.il2cpp if isinstance(sb.il2cpp, dict) else {}
            inv = il["inventory"] if "inventory" in il else None
            near = il["nearby"] if "nearby" in il else None
            if not args.dry_run:
                inv, near = _perceive(GS, args, inv, near)
            cands = TP.candidates(inventory=inv, nearby=near, coords=coords, runnable_only=True)
            if P.JEV_KEY and cands:
                try:
                    r = P.choose_skill(snap, TP.describe(cands), args.goal)
                    if r and r[0]:
                        skill = r[0]
                except Exception as e:
                    meta["skill_err"] = str(e)[:100]
            if skill:
                steps = close_before(snap.get("panel"), TP.steps_of(skill, cands))
                plan_q = list(steps)
                plan_ts = time.time()
                plan_miss = 0
                cur_skill = skill
                stats["plan_calls"] += 1
                stats["plan_ms"] += int((time.time() - t0) * 1000)
                meta = {"src": "jev-skill", "ms": int((time.time() - t0) * 1000),
                        "skill": skill, "steps": [_step_label(s) for s in steps]}
            else:
                idx = P.rule_decide(snap)
                nm = snap["actions"][idx] if 0 <= idx < len(snap["actions"]) else "idle"
                plan_q = [nm]
                plan_ts = time.time()
                plan_miss = 0
                cur_skill = "规则兜底"
                meta = {"src": "rule", "skill": cur_skill, "steps": plan_q}
            stats["replanned"] += 1

        step = plan_q.pop(0)
        if isinstance(step, dict):
            name = step.get("op")
            idx = -1
            if name in G.FORBIDDEN or name not in HIGH_LEVEL:
                ok, why = False, "高层步骤不可执行: %s" % name
            else:
                ok, why = True, None
        else:
            name = step
            idx = snap["actions"].index(name) if name in snap["actions"] else -1
            ok, why = gd.check_before(name, acts) if idx >= 0 else (False, "策略要求停止")

        line = {"tick": t, "action": _step_label(step), "ok": ok, "why": why,
                "panel": snap["panel"], "src": meta.get("src", "skill-run"),
                "skill": meta.get("skill", cur_skill), "left": len(plan_q)}
        if not ok:
            print(json.dumps(line, ensure_ascii=False))
            gd.stop(why)
            break

        # 护栏：会作用到世界的按钮，按之前确认没被未知面板盖住。
        # 实测踩过「修复建筑」弹窗（里面有 300+10 / 1000+20+1 的付费修复键）。
        if (not args.dry_run) and isinstance(step, str) and step in ("interact", "chop", "attack"):
            sg_ok, sg_state = SG.ensure_clean(tap_fn=A.tap)
            if not sg_ok:
                print("[guard] 屏幕被未知面板盖住，停手（state=%s）" % sg_state, flush=True)
                gd.stop("未知面板遮挡")
                break
        res = _run_step(step, run, coords, sb.il2cpp, args.dry_run)
        stats["executed"] += 1
        gd.record(name, res.get("ok", True))
        if idx >= 0:
            sb.history.append((t, idx, res.get("ok", True)))
        # 制作成功进 placing，或打开后停在 craft（含灰色确认），都要写进时间线
        nxt = res.get("next_panel") if isinstance(res, dict) else None
        if nxt:
            sb.note_effect(nxt)
        if not res.get("ok", True):
            plan_q = []
            plan_miss = 0
            fail_streak += 1
            # 连着几次都失败，很可能是又弹了一层盖住屏幕：重新做一次弹层确认，
            # 而不是继续对着弹层瞎点。
            if fail_streak >= 3:
                settled = False
                fail_streak = 0
            if not args.dry_run:
                _reconcile(sb)
        else:
            fail_streak = 0
        last_panel, last_scene = snap["panel"], snap["scene"]
        line["result"] = res
        print(json.dumps(line, ensure_ascii=False))
        if gd.stop_reason:
            print("[stop]", gd.stop_reason)
            break
        if not args.dry_run:
            A.human_delay()

    tot = stats["plan_calls"] or 1
    print("[stats] 规划 %s 次，平均 %s ms/次；执行 %s 个动作；摊薄后 ~%.0f ms/动作" % (
        stats["plan_calls"],
        (stats["plan_ms"] // tot) if stats["plan_calls"] else 0,
        stats["executed"],
        stats["plan_ms"] / max(stats["executed"], 1)))
    log.close()


def _step_label(step):
    if isinstance(step, str):
        return step
    if isinstance(step, dict):
        op = step.get("op")
        if op == "craft":
            return "craft:%s" % (step.get("cn") or step.get("recipe"))
        if op == "move_to":
            return "move_to:%s" % step.get("target")
        return op or "?"
    return str(step)


if __name__ == "__main__":
    main()
