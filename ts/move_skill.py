"""虚拟摇杆移动。未标定 joystick_center 一律拦截，登录后点一次才解锁。

屏幕方向默认按 Unity 常见映射：世界 (dx, dz) → 屏幕 (dx, -dz)。
也就是摇杆向上推对应世界 -Z。朝向反了就把 invert_z 设成 False，登录后实测改这一处即可。
"""
import math, time

# 满推摇杆大约 5.3 单位/秒。长按时长按这段距离算，不再写死 450ms。
# 手杖/坐骑/宠物/地皮会改这个数，走起来按实测位移再校准，不写死加成。
SPEED_UPS = 5.3
MIN_SPEED_UPS = 2.5
MAX_SPEED_UPS = 18.0
MIN_STEP_MS = 250
MAX_STEP_MS = 1800


def calc_step_ms(dist, arrive_dist=1.6, speed_ups=SPEED_UPS,
                 min_ms=MIN_STEP_MS, max_ms=MAX_STEP_MS):
    """按剩余路程和移速算一段摇杆长按。结果夹在 [min_ms, max_ms]。"""
    travel = max(0.0, float(dist) - float(arrive_dist) * 0.5)
    speed = float(speed_ups) or float(SPEED_UPS)
    ms = int(round(travel / speed * 1000.0))
    lo = int(min_ms)
    hi = int(max_ms)
    if hi < lo:
        hi = lo
    if ms < lo:
        return lo
    if ms > hi:
        return hi
    return ms


def _clamp_speed(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return float(SPEED_UPS)
    if value != value:
        return float(SPEED_UPS)
    if value < MIN_SPEED_UPS:
        return float(MIN_SPEED_UPS)
    if value > MAX_SPEED_UPS:
        return float(MAX_SPEED_UPS)
    return value


def _abort_reason(abort_fn, pos):
    """脊髓中断回调。回调自身报错不能把走路拖死，按“没中断”处理。"""
    try:
        reason = abort_fn(pos)
    except Exception:
        return None
    if not reason:
        return None
    return reason if isinstance(reason, str) else str(reason)


def _verified(coords, key):
    if coords is None:
        return False
    if hasattr(coords, "verified"):
        return bool(coords.verified(key))
    if isinstance(coords, dict):
        ent = coords.get(key) or {}
        return bool(isinstance(ent, dict) and ent.get("verified"))
    return False


def _xz(pos):
    if pos is None or len(pos) < 2:
        raise ValueError("坐标至少要有 x,z")
    if len(pos) >= 3:
        return float(pos[0]), float(pos[2])
    return float(pos[0]), float(pos[1])


def _dist(a, b):
    ax, az = _xz(a)
    bx, bz = _xz(b)
    return math.hypot(bx - ax, bz - az)


def _wrap_pi(angle):
    """规整到 (-pi, pi]。"""
    twopi = 2.0 * math.pi
    angle = math.fmod(float(angle), twopi)
    if angle <= -math.pi:
        angle += twopi
    elif angle > math.pi:
        angle -= twopi
    return angle


def _screen_compensate(ux, uy, cam_yaw, invert_z):
    """屏幕单位向量补偿相机偏航，使下一步世界方向转 -cam_yaw。

    实测世界向量相对预期转了 +theta 时，摇杆世界方向要反向转 -theta。
    invert_z 把屏幕 Y 映成 -世界 Z，旋转符号相反：这时屏幕向量转 +cam_yaw
    才等效于世界方向转 -cam_yaw。cam_yaw == 0 时调用方不得进来，保证旧像素不变。
    """
    phi = float(cam_yaw) if invert_z else -float(cam_yaw)
    c = math.cos(phi)
    s = math.sin(phi)
    return (ux * c - uy * s, ux * s + uy * c)


def check_route(prev_pos, cur_pos, aim_pos, target_pos, prev_target_dist,
                min_progress=0.35, max_angle_deg=60.0, min_move=0.35,
                in_detour=False):
    """一段走完后，看实际位移是否还贴着预期路线。

    正常逼近要有位移、朝目标有净进展、偏航不超过 max_angle_deg。
    绕行段故意偏离目标，只要求沿侧移方向真正挪动，不拿距离变大当失败。
    """
    px, pz = _xz(prev_pos)
    cx, cz = _xz(cur_pos)
    ax, az = _xz(aim_pos)
    act_x, act_z = cx - px, cz - pz
    want_x, want_z = ax - px, az - pz
    moved = math.hypot(act_x, act_z)
    new_dist = _dist(cur_pos, target_pos)
    progress = float(prev_target_dist) - new_dist
    yaw_err_rad = None
    yaw_err_deg = None
    if moved >= 1e-4 and math.hypot(want_x, want_z) >= 1e-4:
        yaw_err_rad = math.atan2(
            want_x * act_z - want_z * act_x,
            want_x * act_x + want_z * act_z,
        )
        yaw_err_deg = math.degrees(yaw_err_rad)
    angle_ok = yaw_err_deg is None or abs(yaw_err_deg) <= float(max_angle_deg)
    if in_detour:
        on_route = moved >= float(min_move) and angle_ok
    else:
        on_route = (
            moved >= float(min_move)
            and progress >= float(min_progress)
            and angle_ok
        )
    return {
        "on_route": bool(on_route),
        "moved": round(moved, 3),
        "progress": round(progress, 3),
        "yaw_err_deg": round(yaw_err_deg, 1) if yaw_err_deg is not None else None,
        "yaw_err_rad": yaw_err_rad,
    }


def _geom(coords):
    raw = {}
    if hasattr(coords, "d"):
        raw = (coords.d or {}).get("joystick_center") or {}
    elif isinstance(coords, dict):
        raw = coords.get("joystick_center") or {}
    if hasattr(coords, "get"):
        cx, cy = coords.get("joystick_center")
    else:
        cx = int(round(float(raw.get("xf", 0)) * getattr(coords, "w", 2400)))
        cy = int(round(float(raw.get("yf", 0)) * getattr(coords, "h", 1080)))
    w = float(getattr(coords, "w", 2400) or 2400)
    rf = float(raw.get("radius_f", 0.08) or 0.08)
    # radius_f ≤ 1.5 视为相对屏宽的比例；更大则当成像素
    radius = rf * w if rf <= 1.5 else rf
    return int(cx), int(cy), float(radius)


class MoveSkill(object):
    def __init__(self, coords, swipe_fn=None, speed_ups=SPEED_UPS, cam_yaw=0.0):
        self.coords = coords
        self.swipe_fn = swipe_fn
        self.speed_ups = _clamp_speed(speed_ups or SPEED_UPS)
        try:
            yaw = float(cam_yaw or 0.0)
        except (TypeError, ValueError):
            yaw = 0.0
        if yaw != yaw:
            yaw = 0.0
        self.cam_yaw = 0.0 if yaw == 0.0 else _wrap_pi(yaw)

    def _observe_speed(self, moved, dur_ms):
        """满推且确实挪动了才记。撞墙的 0.1 格不能把估计打到地板。"""
        try:
            moved = float(moved)
            dur_ms = float(dur_ms)
        except (TypeError, ValueError):
            return
        if moved < 0.8 or dur_ms < 250:
            return
        measured = moved / (dur_ms / 1000.0)
        measured = max(MIN_SPEED_UPS, min(MAX_SPEED_UPS, measured))
        base = max(float(self.speed_ups), 0.1)
        # 手杖/坐骑/加速宠物是突变，权重大一点；平时用 EMA 抹抖动。
        if abs(measured - self.speed_ups) / base > 0.35:
            alpha = 0.65
        else:
            alpha = 0.35
        self.speed_ups = (1.0 - alpha) * float(self.speed_ups) + alpha * measured

    def _with_speed(self, payload):
        payload["speed_ups"] = round(self.speed_ups, 2)
        return payload

    def check_ready(self):
        if not _verified(self.coords, "joystick_center"):
            return False, "joystick_center 未验证，拒绝盲滑"
        return True, None

    def compute_swipe(self, cur_pos, target_pos, step_ms=450, invert_z=True, push=1.0):
        """世界位移 → 摇杆起止像素。

        invert_z=True（默认）：屏幕向量 = (dx, -dz)。
        Unity 相机朝 +Z 时，摇杆上推（屏幕 Y 减小）对应世界 -Z。登录后若人往反方向跑，改 False。
        """
        px, pz = _xz(cur_pos)
        tx, tz = _xz(target_pos)
        dx, dz = tx - px, tz - pz
        dist = math.hypot(dx, dz)
        if dist < 1e-6:
            ux, uy = 0.0, 0.0
        else:
            ux = dx / dist
            uy = (-dz if invert_z else dz) / dist
        # cam_yaw == 0 时不碰向量，端点与旧单测逐像素一致。
        if self.cam_yaw != 0.0 and (ux != 0.0 or uy != 0.0):
            ux, uy = _screen_compensate(ux, uy, self.cam_yaw, invert_z)
        cx, cy, radius = _geom(self.coords)
        # push<1 时推幅变小 → 单步距离变短，近距离逼近时不会冲过头
        push = max(0.15, min(1.0, float(push)))
        end = (int(round(cx + ux * radius * push)), int(round(cy + uy * radius * push)))
        return {
            "dir": (round(ux, 4), round(uy, 4)),
            "start": (cx, cy),
            "end": end,
            "step_ms": int(step_ms),
            "dist": round(dist, 4),
            "invert_z": bool(invert_z),
        }

    def walk_to(self, pos_fn, target_pos, arrive_dist=1.6, max_steps=10,
                step_ms=450, dry_run=False, invert_z=True, settle=0.15,
                stuck_eps=0.35, stuck_limit=2, sidestep=True, progress_eps=0.5,
                speed_ups=None, dynamic_time=True,
                min_step_ms=MIN_STEP_MS, max_step_ms=MAX_STEP_MS,
                max_detour=1, abort_fn=None):
        """闭环走向世界目标：读坐标 → 推摇杆 → 再读，直到进入 arrive_dist。

        abort_fn: 可选 `fn(cur_pos) -> reason`。每段读坐标之后、下一次拖摇杆之前
        调用；返回非空就立刻停，返回 `aborted=True` 和 `abort_reason`，不再拖。
        脊髓用它做走一半被猎犬咬中断，别把摇杆继续拖满整段。

        dynamic_time=True（默认）时，每段长按按剩余距离 / 当前移速计算，
        夹在 min_step_ms..max_step_ms。默认用 self.speed_ups；调用方显式传
        speed_ups 才覆盖。满推且非绕行时按实测位移校准，手杖/坐骑/宠物不用写死。
        远距离满推，近距离收力、时长变短。
        dynamic_time=False 时仍用 step_ms（默认 450），给旧调用留后路。
        单步约走 2.4 单位。每步都拿内存坐标校对，方向有偏差下一帧自动修正，
        所以不要求一次把映射算得极准（实测映射误差 5°，单步足矣）。

        **卡住绕行**：连续 `stuck_limit` 步位移过小或没有净进展，就垂直于目标侧移。
        同一段卡住只给 `max_detour` 次绕行（默认 1）。绕行把路线拉回来之后清零，
        下一段障碍还能再试。侧移段长用 `2 + 本段次数`：固定 2 段侧移绕不过
        test_refactor 那堵窄墙，旧夹具要第二次更长的侧移才过得去。

        每段结束用 `check_route` 对预期方向。空气墙/迷雾墙绕完仍不回路线，立刻停，
        不许在墙前空耗 max_steps。满推走歪超过 25° 先当成相机偏航，校准一次；
        下一段还歪或几乎没动，就撤回这次校准，不再改 cam_yaw。

        pos_fn: () -> [x,y,z] 或 None，由调用方注入（避免本模块依赖 gamestate）。
        """
        hist = []
        cur = pos_fn()
        prev = None
        best_d = float("inf")
        stuck = 0
        detours = 0
        detour_episode = 0
        detour_left = 0
        side = 1.0
        off_route_streak = 0
        pending_post = False
        cam_fixes = 0
        cam_hold = False
        cam_locked = False
        saved_cam = self.cam_yaw
        try:
            max_detour = int(max_detour)
        except (TypeError, ValueError):
            max_detour = 1
        if max_detour < 0:
            max_detour = 0
        for i in range(max_steps):
            if cur is None:
                return self._with_speed({
                    "ok": False, "reason": "坐标未知，无法行走", "steps": hist,
                })
            # 脊髓中断：读到的这一帧已经危险（猎犬/掉血/死亡）就不再拖下一段。
            if callable(abort_fn):
                reason = _abort_reason(abort_fn, cur)
                if reason:
                    return self._with_speed({
                        "ok": False, "arrived": False, "aborted": True,
                        "abort_reason": reason, "steps": hist, "position": cur,
                    })
            d = _dist(cur, target_pos)
            if d <= arrive_dist:
                return self._with_speed({
                    "ok": True, "arrived": True, "dist": round(d, 3),
                    "steps": hist, "detours": detours,
                })
            # ---- 卡住判定 + 绕行阶段 ----
            aim = target_pos
            in_detour = False
            # 只有不在绕行阶段才评估进度；侧移时距离变大是正常的，不能当成"卡住"，
            # 否则会一路侧移绕远（实测模拟里 spirals 出去）。
            if detour_left > 0:
                detour_left -= 1
                aim = self._perp_point(cur, target_pos, side)
                in_detour = True
                hist.append({"i": i, "dist": round(d, 3), "detour": True, "left": detour_left})
            else:
                moved_too_little = prev is not None and _dist(prev, cur) < stuck_eps
                no_progress = d >= best_d - progress_eps
                if moved_too_little or no_progress:
                    stuck += 1
                else:
                    stuck = 0
                    best_d = d
                if sidestep and stuck >= stuck_limit and detour_episode < max_detour:
                    detours += 1
                    detour_episode += 1
                    stuck = 0
                    best_d = d              # 绕完重新给一次机会
                    # 段长随本段次数加长。固定 2 段侧移绕不过旧夹具那堵墙。
                    detour_left = 2 + detour_episode
                    side = 1.0 if (detours % 2 == 1) else -1.0
                    detour_left -= 1
                    aim = self._perp_point(cur, target_pos, side)
                    in_detour = True
                    hist.append({"i": i, "dist": round(d, 3), "detour": True,
                                 "left": detour_left, "why": "no-progress"})
            dd = _dist(cur, aim)
            if dynamic_time:
                # 没显式覆盖就用实例估计，上一段校准完，下一段立刻变短。
                pace = self.speed_ups if speed_ups is None else speed_ups
                # 绕行一次不要推太久，免得侧移冲出半张图。
                cap_ms = min(900, int(max_step_ms)) if in_detour else int(max_step_ms)
                dur_ms = calc_step_ms(
                    dd, arrive_dist, pace, min_step_ms, cap_ms)
                if dd > 3.5:
                    push = 1.0
                else:
                    # 近了收力，时长也按剩余路程缩短，方便刹停。
                    push = max(0.25, min(1.0, (dd - float(arrive_dist) * 0.5) / 3.5))
            else:
                dur_ms = int(step_ms)
                push = 1.0 if dd > 5.0 else max(0.25, (dd - arrive_dist * 0.5) / 5.0)
            plan = self.compute_swipe(cur, aim, step_ms=dur_ms, invert_z=invert_z, push=push)
            if not dry_run and self.swipe_fn:
                self.swipe_fn(plan["start"], plan["end"], plan["step_ms"])
                time.sleep(settle)
            step_rec = {
                "i": i, "dist": round(d, 3), "end": plan["end"],
                "step_ms": plan["step_ms"], "push": round(push, 4),
                "detour": bool(in_detour),
            }
            hist.append(step_rec)
            prev = cur
            cur = pos_fn()
            # 只吃满推直线的真实位移。绕行、收力、干跑、撞墙微动都不更新。
            if (not dry_run) and (not in_detour) and push >= 0.8 and prev is not None and cur is not None:
                self._observe_speed(_dist(prev, cur), plan["step_ms"])
            if prev is None or cur is None:
                continue
            route = check_route(
                prev, cur, aim, target_pos, d, in_detour=in_detour,
            )
            step_rec["moved"] = route["moved"]
            step_rec["progress"] = route["progress"]
            step_rec["yaw_err_deg"] = route["yaw_err_deg"]
            step_rec["on_route"] = route["on_route"]
            just_calibrated = False
            yaw_deg = None if route["yaw_err_rad"] is None else math.degrees(route["yaw_err_rad"])
            full_push = (not dry_run) and (not in_detour) and push >= 0.7
            if cam_hold and not in_detour:
                # 上一段疑似相机旋转。这一段还歪或几乎没动，就是墙，撤回校准。
                still_bad = (
                    route["moved"] < 1.0
                    or yaw_deg is None
                    or abs(yaw_deg) >= 25.0
                )
                if still_bad:
                    self.cam_yaw = saved_cam
                    cam_locked = True
                cam_hold = False
            elif (
                full_push and (not cam_locked) and cam_fixes < 2
                and route["moved"] >= 1.0 and yaw_deg is not None
                and 25.0 <= abs(yaw_deg) <= 175.0
                # 还在净接近目标的是贴墙滑，不是相机整角转歪。90° 相机没有净进展。
                and route["progress"] < 0.35
            ):
                saved_cam = self.cam_yaw
                self.cam_yaw = _wrap_pi(self.cam_yaw + route["yaw_err_rad"])
                cam_fixes += 1
                cam_hold = True
                just_calibrated = True
                off_route_streak = 0
            if not just_calibrated:
                if (not in_detour) and route["on_route"]:
                    off_route_streak = 0
                    detour_episode = 0
                elif not route["on_route"]:
                    off_route_streak += 1
            if cur is not None and _dist(cur, target_pos) <= arrive_dist:
                continue
            if (not in_detour) and (not just_calibrated):
                give_up = (
                    off_route_streak >= 2 and detour_episode >= max_detour
                ) or (pending_post and not route["on_route"])
                if give_up:
                    return self._with_speed({
                        "ok": False, "arrived": False, "off_route": True,
                        "dist": round(_dist(cur, target_pos), 3),
                        "steps": hist, "detours": detours,
                        "reason": "偏离预期路线/前方阻挡",
                    })
                pending_post = False
            elif in_detour and detour_left == 0:
                pending_post = True
        d = _dist(cur, target_pos) if cur else None
        return self._with_speed({
            "ok": bool(d is not None and d <= arrive_dist),
            "arrived": bool(d is not None and d <= arrive_dist),
            "off_route": False,
            "dist": round(d, 3) if d is not None else None,
            "steps": hist, "detours": detours, "reason": "步数用尽",
        })

    @staticmethod
    def _perp_point(cur, target, side=1.0, span=4.0):
        """垂直于"我→目标"方向的一个点（只用来定方向）。"""
        px, pz = _xz(cur)
        tx, tz = _xz(target)
        dx, dz = tx - px, tz - pz
        n = math.hypot(dx, dz) or 1.0
        ux, uz = dx / n, dz / n
        return [px + (-uz) * side * span, 0.0, pz + (ux) * side * span]

    @staticmethod
    def _sidestep_point(cur, target, k=1, span=3.0):
        """绕行目标点：垂直于"我→目标"方向偏移，左右交替，**每绕一次走得更远**。

        固定 3 格绕不过宽障碍（模拟里一堵 6 格宽的墙就会来回摆），
        所以把偏移量按 k 递增：3 / 6 / 9 ... 逐步试探。
        """
        px, pz = _xz(cur)
        tx, tz = _xz(target)
        dx, dz = tx - px, tz - pz
        n = math.hypot(dx, dz) or 1.0
        ux, uz = dx / n, dz / n
        side = 1.0 if (k % 2 == 1) else -1.0
        reach = span * k
        return [px + (-uz) * side * reach, 0.0, pz + (ux) * side * reach]

    def move_toward(self, cur_pos, target_pos, arrive_dist=1.8, dry_run=False, invert_z=True):
        d = _dist(cur_pos, target_pos)
        if d <= arrive_dist:
            return {"ok": True, "arrived": True, "dist": round(d, 4)}
        ok, reason = self.check_ready()
        if not ok:
            return {"ok": False, "arrived": False, "dist": round(d, 4), "reason": reason}
        plan = self.compute_swipe(cur_pos, target_pos, invert_z=invert_z)
        if not dry_run and self.swipe_fn:
            self.swipe_fn(plan["start"], plan["end"], plan["step_ms"])
        return {"ok": True, "arrived": False, "dist": round(d, 4), "plan": plan, "dry_run": bool(dry_run)}
