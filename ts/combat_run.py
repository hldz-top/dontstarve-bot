#!/usr/bin/env python3
"""主动走位走A。纯内存读状态，不截图、不识图。

status 只报附近认得出的生物和身上武器护甲。
duel 锁定一只，按打法表引诱、连击、后撤，击杀后捡白名单掉落。
hunt 在安全半径里巡航，低血或临夜就停。
read_fn / tap_fn / move_skill / equip_skill / sleep_fn / clock_fn 都可注入。
"""
import argparse
import json
import os
import time

import combat
import domain_kb


MODES = ("status", "duel", "hunt")
# 2400x1080 的互动键。coords 里 btn_interact 已验证时优先用那一格。
PICKUP_XY = (1955, 828)
ACTION_PICKUP = 9
LOOT_WHITELIST = (
    "meat", "smallmeat", "monstermeat", "silk", "spidergland",
    "houndstooth", "beefalowool", "horn", "pigskin", "livinglog",
    "trunk_summer", "trunk_winter", "froglegs",
)
LOCK_RADIUS = 30.0
PICKUP_RADIUS = 12.0
DEFAULT_MAX_KILLS = 3
DEFAULT_MAX_SECONDS = 180.0
DEFAULT_SAFE_RADIUS = 18.0
HUNT_STEP_CAP = 8
_CRUISE = ((6.0, 0.0), (0.0, 6.0), (-6.0, 0.0), (0.0, -6.0), (4.0, 4.0), (-4.0, -4.0))


def _live_read(units=True, inventory=False):
    import gamestate_fast as GS
    got = GS.read_states(
        allow_discover=False, units=bool(units), inventory=bool(inventory),
    )
    if not isinstance(got, dict):
        return {"_read_failed": True, "nearby": None, "inventory": None}
    return got


def _xy_pair(value):
    if isinstance(value, dict):
        if value.get("verified") is False:
            return None
        if value.get("x") is None or value.get("y") is None:
            return None
        try:
            return (int(float(value["x"])), int(float(value["y"])))
        except (TypeError, ValueError):
            return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return (int(float(value[0])), int(float(value[1])))
        except (TypeError, ValueError):
            return None
    return None


def _xy_of(coords, key):
    if coords is None:
        return None
    if isinstance(coords, dict):
        ent = coords.get(key)
        if isinstance(ent, dict) and ent.get("verified") is False:
            return None
        return _xy_pair(ent)
    verified = getattr(coords, "verified", None)
    getter = getattr(coords, "get", None)
    if not callable(verified) or not callable(getter):
        return None
    try:
        if not verified(key):
            return None
        return _xy_pair(getter(key))
    except Exception:
        return None


def _as_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _wanted_list(raw):
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        parts = raw
    else:
        parts = str(raw).split(",")
    out = []
    for part in parts:
        name = str(part or "").strip().lower()
        if name:
            out.append(name)
    return out


def _is_loot_drop(unit):
    if not isinstance(unit, dict) or combat._is_dead_unit(unit):
        return False
    actions = combat._action_ids(unit)
    if ACTION_PICKUP not in actions:
        return False
    stem = domain_kb.engine_prefab(unit.get("prefab") or unit.get("name"))
    return bool(stem) and stem in LOOT_WHITELIST


class CombatRunner(object):
    """一次走A。dry_run 只报计划和门槛，不点攻击、不走位。"""

    def __init__(self, read_fn=None, tap_fn=None, move_skill=None, equip_skill=None,
                 coords=None, sleep_fn=None, clock_fn=None, now_fn=None, log_fn=None,
                 dry_run=False, verbose=False, min_hp=combat.FIGHT_HP_MIN,
                 flee_hp=combat.FIGHT_FLEE_HP, hits=None, dodge_dist=None,
                 target="auto", targets=None, max_kills=DEFAULT_MAX_KILLS,
                 max_seconds=DEFAULT_MAX_SECONDS, safe_radius=DEFAULT_SAFE_RADIUS):
        self.read_fn = read_fn
        self.tap_fn = tap_fn
        self.move_skill = move_skill
        self.equip_skill = equip_skill
        self.coords = coords
        self.sleep_fn = sleep_fn
        self.clock_fn = clock_fn
        self.now_fn = now_fn
        self.log_fn = log_fn or (lambda text: print(text, flush=True))
        self.dry_run = bool(dry_run)
        self.verbose = bool(verbose)
        self.min_hp = _as_float(min_hp, combat.FIGHT_HP_MIN)
        self.flee_hp = _as_float(flee_hp, combat.FIGHT_FLEE_HP)
        self.hits = hits
        self.dodge_dist = dodge_dist
        self.target = str(target or "auto").strip().lower() or "auto"
        self.targets = _wanted_list(targets) or ["beefalo", "koalefant", "spider", "hound"]
        self.max_kills = max(1, _as_int(max_kills, DEFAULT_MAX_KILLS))
        self.max_seconds = _as_float(max_seconds, DEFAULT_MAX_SECONDS)
        if self.max_seconds <= 0:
            self.max_seconds = DEFAULT_MAX_SECONDS
        self.safe_radius = abs(_as_float(safe_radius, DEFAULT_SAFE_RADIUS)) or DEFAULT_SAFE_RADIUS
        self.trace = []
        self.last_skill = None
        self._pos = None
        self._skip = set()
        self._t0 = None

    @classmethod
    def from_live(cls, **opts):
        """真机装配。只读内存，不截图、不识图。相位靠快照或调用方注入的 clock_fn。"""
        os.environ.setdefault("DS_COORDS_NO_PROBE", "1")
        import actions as A
        import move_skill as MS
        import skill_pack
        coords = A.Coords()
        move = MS.MoveSkill(coords, swipe_fn=A.swipe)
        equip = skill_pack.EquipSkill(
            tap_fn=A.tap, coords=coords,
            read_fast_fn=lambda: _live_read(units=False, inventory=False),
            read_inv_fn=lambda: _live_read(units=False, inventory=True),
        )
        return cls(
            read_fn=_live_read, tap_fn=A.tap, move_skill=move,
            equip_skill=equip, coords=coords, **opts,
        )

    def run(self, mode):
        name = str(mode or "status")
        fn = {"status": self.status, "duel": self.duel, "hunt": self.hunt}.get(name)
        if fn is None:
            return self._result(False, "BAD_MODE", "未知模式 %s" % name, mode=name)
        return fn()

    def status(self):
        snap = self._read(units=True, inventory=True)
        if not self._has_units(snap):
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="status")
        creatures = self._creature_rows(snap)
        loadout = combat.kite_loadout(snap)
        phase = self._phase(snap)
        hp = combat._hp_of(snap)
        for row in creatures:
            self._say("[combat] %s %.1f格 %s" % (
                row["prefab"], row.get("dist") or 0.0, row["pattern"],
            ))
        self._say("[combat] 武器 %s 护甲 %s 血 %s %s" % (
            loadout.get("weapon") or "无",
            loadout.get("armor") or ("有备甲" if loadout.get("armor_ready") else "无"),
            combat._fmt_num(hp), phase or "相位未知",
        ))
        return self._result(
            True, "OK", "可识别生物 %d 只" % len(creatures), mode="status",
            creatures=creatures, weapon=loadout.get("weapon"),
            weapon_held=loadout.get("weapon_held"), armor=loadout.get("armor"),
            armor_ready=bool(loadout.get("armor_ready")), hp=hp, phase=phase,
        )

    def duel(self):
        snap = self._read(units=True, inventory=True)
        if not self._has_units(snap):
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="duel")
        unit, gate, profile = self._lock(snap, self.target, radius=LOCK_RADIUS)
        if unit is None:
            return self._result(
                False, gate.get("code") or "NO_TARGET",
                gate.get("reason") or "没有可走A的目标", mode="duel",
                would_engage=False,
            )
        return self._engage(snap, unit, gate, profile, mode="duel")

    def hunt(self):
        snap = self._read(units=True, inventory=True)
        if not self._has_units(snap):
            return self._result(False, "READ_FAILED", "内存没读到附近实体", mode="hunt")
        anchor = self._anchor(snap)
        self._t0 = self._now()
        kills = 0
        picked = []
        fights = []
        steps = 0
        while kills < self.max_kills and steps < HUNT_STEP_CAP:
            if self._now() - self._t0 > self.max_seconds:
                return self._result(
                    kills > 0, "TIMEOUT", "巡航超时", mode="hunt",
                    kills=kills, picked=picked, fights=fights,
                )
            snap = self._read(units=True, inventory=True)
            stop = self._safe_stop(snap)
            if stop is not None:
                return self._result(
                    True, "SAFE_EXIT", stop, mode="hunt",
                    kills=kills, picked=picked, fights=fights,
                )
            unit, gate, profile = self._lock(
                snap, self.targets, radius=self.safe_radius, anchor=anchor,
            )
            if unit is None or not gate.get("ok"):
                if unit is not None:
                    self._skip.add(combat._kite_identity(unit))
                if self.dry_run or self.move_skill is None:
                    break
                if not self._cruise(anchor, steps):
                    break
                steps += 1
                continue
            got = self._engage(snap, unit, gate, profile, mode="hunt")
            fights.append({
                "target": got["details"].get("target"),
                "code": got.get("code"),
                "killed": bool(got["details"].get("killed")),
            })
            steps += 1
            if got["details"].get("killed"):
                kills += 1
                picked.extend(got["details"].get("picked") or [])
                continue
            self._skip.add(combat._kite_identity(unit))
            if got.get("code") == "FLEE_ABORT":
                return self._result(
                    False, "FLEE_ABORT", got.get("reason") or "熔断", mode="hunt",
                    kills=kills, picked=picked, fights=fights,
                )
            if self.dry_run:
                break
        if kills >= self.max_kills:
            return self._result(
                True, "DONE", "猎到 %d 只" % kills, mode="hunt",
                kills=kills, picked=picked, fights=fights,
            )
        if kills > 0:
            return self._result(
                True, "PARTIAL", "猎到 %d 只后停" % kills, mode="hunt",
                kills=kills, picked=picked, fights=fights,
            )
        return self._result(
            False, "NO_TARGET", "安全半径内没有可打的目标", mode="hunt",
            kills=0, picked=picked, fights=fights,
        )

    def _engage(self, snap, unit, gate, profile, mode):
        name = domain_kb.engine_prefab(unit.get("prefab") or unit.get("name"))
        plan = {
            "target": name,
            "pattern": profile.get("label"),
            "hits": profile.get("hits"),
            "dodge_dist": profile.get("dodge_dist"),
            "bait_first": bool(profile.get("bait_first")),
            "dist": combat.unit_distance(snap, unit),
            "would_engage": bool(gate.get("ok")),
        }
        if not gate.get("ok"):
            return self._result(
                False, gate.get("code") or "GATE_REFUSED",
                gate.get("reason") or "不开打", mode=mode, **plan,
            )
        if self.dry_run:
            self._say("[combat] 演练 %s %s，不点不走" % (plan["pattern"], name))
            return self._result(
                True, "DRY_RUN",
                "演练 %s %s" % (plan["pattern"], name), mode=mode, **plan,
            )
        skill = self._skill()
        self.last_skill = skill
        result = skill.execute(snap, target=unit)
        delta = dict(result.delta or {})
        picked = []
        if result.ok and delta.get("killed"):
            picked = self._pickup()
        landed = delta.get("hits_landed")
        self._v("[combat] %s %s 刀 %s 躲 %s" % (
            result.code, delta.get("pattern"), landed, delta.get("dodges"),
        ))
        return self._result(
            bool(result.ok), result.code, result.reason, mode=mode,
            target=delta.get("target") or name,
            pattern=delta.get("pattern") or plan["pattern"],
            hits=plan["hits"], dodge_dist=plan["dodge_dist"],
            bait_first=plan["bait_first"], dist=plan["dist"],
            # 耐久读不到时 hits_landed 是 None，不要改写成 0。
            would_engage=True, hits_landed=landed,
            dodges=delta.get("dodges") or 0,
            damage_taken=delta.get("damage_taken") or 0,
            killed=bool(delta.get("killed")), cycles=delta.get("cycles") or 0,
            picked=picked, rhythm=combat.kite_rhythm(skill.trace),
        )

    def _skill(self):
        return combat.KiteCombatSkill(
            tap_fn=self.tap_fn,
            read_fast_fn=lambda: self._read(units=False, inventory=False),
            read_nearby_fn=lambda: self._read(units=True, inventory=False),
            read_inv_fn=lambda: self._read(units=False, inventory=True),
            move_skill=self.move_skill, equip_skill=self.equip_skill,
            coords=self.coords, sleep_fn=self.sleep_fn, clock_fn=self.clock_fn,
            min_hp=self.min_hp, flee_hp=self.flee_hp,
            hits=self.hits, dodge_dist=self.dodge_dist,
        )

    def _lock(self, snap, wanted, radius, anchor=None):
        names = wanted if isinstance(wanted, (list, tuple)) else [wanted]
        auto = len(names) == 1 and names[0] == "auto"
        ranked = []
        for unit in combat.iter_combat_units(snap):
            if combat._is_ground_loot(unit) or combat._is_dead_unit(unit):
                continue
            if combat._kite_identity(unit) in self._skip:
                continue
            profile = combat.get_kite_profile(unit)
            if not profile:
                continue
            stem = domain_kb.engine_prefab(unit.get("prefab") or unit.get("name"))
            if not auto and not any(combat.kite_target_matches(stem, name) for name in names):
                continue
            dist = combat.unit_distance(snap, unit)
            if dist is None:
                dist = 1e9
            if dist > float(radius) + 1e-6:
                continue
            if anchor is not None:
                pos = combat.unit_xz(unit)
                if pos is None:
                    continue
                away = ((pos[0] - anchor[0]) ** 2 + (pos[1] - anchor[1]) ** 2) ** 0.5
                if away > float(radius) + 1e-6:
                    continue
            ranked.append((dist, unit))
        ranked.sort(key=lambda item: item[0])
        if not ranked:
            return None, {"ok": False, "code": "NO_TARGET", "reason": "没有可走A的目标"}, {}
        first_fail = None
        first_unit = None
        first_profile = {}
        for _dist, unit in ranked:
            profile = self._profile_for(unit)
            gate = combat.assess_kite_engagement(
                snap, unit, min_hp=self.min_hp, profile=profile, phase=self._phase(snap),
            )
            if gate.get("ok"):
                return unit, gate, profile
            if first_fail is None:
                first_fail = gate
                first_unit = unit
                first_profile = profile
        return first_unit, first_fail, first_profile

    def _profile_for(self, unit):
        return combat.apply_kite_overrides(
            combat.get_kite_profile(unit) or {}, self.hits, self.dodge_dist,
        )

    def _creature_rows(self, snap):
        rows = []
        for unit in combat.iter_combat_units(snap):
            if combat._is_ground_loot(unit) or combat._is_dead_unit(unit):
                continue
            profile = combat.get_kite_profile(unit)
            if not profile:
                continue
            dist = combat.unit_distance(snap, unit)
            rows.append({
                "id": unit.get("id", unit.get("unit_id")),
                "prefab": domain_kb.engine_prefab(unit.get("prefab") or unit.get("name")),
                "pattern": profile.get("label"),
                "dist": None if dist is None else round(float(dist), 2),
                "hits": profile.get("hits"),
                "dodge_dist": profile.get("dodge_dist"),
                "bait_first": bool(profile.get("bait_first")),
                "max_pack": profile.get("max_pack"),
            })
        rows.sort(key=lambda row: row["dist"] if row["dist"] is not None else 1e9)
        return rows

    def _pickup(self):
        snap = self._read(units=True, inventory=False)
        drops = []
        for unit in combat.iter_combat_units(snap):
            if not _is_loot_drop(unit):
                continue
            dist = combat.unit_distance(snap, unit)
            if dist is not None and dist > PICKUP_RADIUS:
                continue
            drops.append((dist if dist is not None else 0.0, unit))
        drops.sort(key=lambda item: item[0])
        picked = []
        seen = set()
        xy = self._pickup_xy()
        for _dist, unit in drops[:8]:
            ident = combat._kite_identity(unit)
            if ident in seen:
                continue
            seen.add(ident)
            pos = combat.unit_xz(unit)
            if pos is not None and (_dist is None or _dist > 1.2):
                self._walk(pos[0], pos[1], arrive=0.8)
            if not self._tap(xy, "pickup"):
                break
            picked.append(domain_kb.engine_prefab(unit.get("prefab") or unit.get("name")))
        return picked

    def _pickup_xy(self):
        return _xy_of(self.coords, "btn_interact") or PICKUP_XY

    def _safe_stop(self, snap):
        phase = self._phase(snap)
        if phase in ("night", "imminent_night"):
            return "临夜/入夜，安全退出"
        hp = combat._hp_of(snap)
        if hp is not None and hp <= self.flee_hp:
            return "血量 %s，安全退出" % combat._fmt_num(hp)
        if hp is not None and hp < self.min_hp:
            return "血量 %s 低于开战线，安全退出" % combat._fmt_num(hp)
        return None

    def _anchor(self, snap):
        pos = snap.get("position") if isinstance(snap, dict) else None
        point = combat._as_xz(pos)
        if point is None:
            return (0.0, 0.0)
        self._pos = [point[0], 0.0, point[1]]
        return point

    def _cruise(self, anchor, step):
        if anchor is None:
            return False
        dx, dz = _CRUISE[step % len(_CRUISE)]
        dist = (dx * dx + dz * dz) ** 0.5
        limit = self.safe_radius * 0.75
        if dist > limit and dist > 0:
            scale = limit / dist
            dx, dz = dx * scale, dz * scale
        return self._walk(anchor[0] + dx, anchor[1] + dz, arrive=0.9)

    def _walk(self, x, z, arrive=0.8):
        target = [float(x), 0.0, float(z)]
        self.trace.append({"op": "walk", "x": float(x), "z": float(z), "arrive": float(arrive)})
        self._v("[combat] walk (%.2f, %.2f)" % (x, z))
        if self.dry_run:
            self._pos = target
            return True
        if self.move_skill is None or not hasattr(self.move_skill, "walk_to"):
            return False
        try:
            walked = self.move_skill.walk_to(
                self._pos_fn, target, arrive_dist=arrive, max_steps=12,
            )
        except TypeError:
            walked = self.move_skill.walk_to(self._pos_fn, target)
        if isinstance(walked, dict) and walked.get("ok") is False:
            return False
        self._pos = target
        return walked is not None or True

    def _tap(self, xy, kind):
        if not xy:
            return False
        x, y = int(xy[0]), int(xy[1])
        self.trace.append({"op": "tap", "kind": kind, "x": x, "y": y})
        self._v("[combat] tap %s (%s,%s)" % (kind, x, y))
        if self.dry_run:
            return True
        if not callable(self.tap_fn):
            return False
        try:
            self.tap_fn(x, y)
        except TypeError:
            self.tap_fn((x, y))
        return True

    def _pos_fn(self):
        snap = self._read(units=False, inventory=False)
        pos = snap.get("position") if isinstance(snap, dict) else None
        if isinstance(pos, (list, tuple)) and pos:
            self._pos = list(pos)
            return self._pos
        return self._pos or [0.0, 0.0, 0.0]

    def _phase(self, snap):
        if callable(self.clock_fn):
            try:
                clock = self.clock_fn()
            except Exception:
                clock = None
            if isinstance(clock, str) and clock:
                return clock
            if isinstance(clock, dict) and clock.get("phase"):
                return clock.get("phase")
        return combat.phase_of(snap)

    def _read(self, units=True, inventory=False):
        if not callable(self.read_fn):
            return {"_read_failed": True, "nearby": None, "inventory": None}
        try:
            got = self.read_fn(units=units, inventory=inventory)
        except TypeError:
            try:
                got = self.read_fn()
            except Exception:
                return {"_read_failed": True, "nearby": None, "inventory": None}
        except Exception:
            return {"_read_failed": True, "nearby": None, "inventory": None}
        if not isinstance(got, dict):
            return {"_read_failed": True, "nearby": None, "inventory": None}
        return got

    def _has_units(self, snap):
        if not isinstance(snap, dict) or snap.get("_read_failed"):
            return False
        return isinstance(snap.get("nearby"), list) or isinstance(snap.get("hostiles"), list)

    def _now(self):
        if callable(self.now_fn):
            try:
                return float(self.now_fn())
            except (TypeError, ValueError):
                pass
        return time.time()

    def _say(self, text):
        try:
            self.log_fn(text)
        except Exception:
            pass

    def _v(self, text):
        if self.verbose:
            self._say(text)

    def _result(self, ok, code, reason, mode=None, **details):
        payload = {
            "ok": bool(ok),
            "code": code,
            "reason": reason or "",
            "mode": mode,
            "details": details,
        }
        self._say("[combat] %s %s %s" % (mode or "", code, reason or ""))
        return payload


def build_parser():
    parser = argparse.ArgumentParser(
        description="主动走位走A（纯内存，不截图、不识图）",
    )
    parser.add_argument("--mode", choices=MODES, default="status")
    parser.add_argument(
        "--target", default="auto",
        help="duel 目标 prefab，或 auto。例：beefalo/tallbird/hound/spider/pigman/koalefant/leif",
    )
    parser.add_argument(
        "--targets", default="beefalo,koalefant,spider,hound",
        help="hunt 用逗号分隔的 prefab",
    )
    parser.add_argument("--max-kills", type=int, default=DEFAULT_MAX_KILLS)
    parser.add_argument("--max-seconds", type=float, default=DEFAULT_MAX_SECONDS)
    parser.add_argument("--safe-radius", type=float, default=DEFAULT_SAFE_RADIUS)
    parser.add_argument("--min-hp", type=float, default=combat.FIGHT_HP_MIN)
    parser.add_argument("--flee-hp", type=float, default=combat.FIGHT_FLEE_HP)
    parser.add_argument("--hits", type=int, default=None, help="覆盖每轮刀数，真机摸索调参用")
    parser.add_argument(
        "--dodge-dist", type=float, default=None,
        help="覆盖躲避距离，真机摸索调参用",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印计划和门槛，不点不走")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--verbose", action="store_true")
    return parser


def _json_default(obj):
    if isinstance(obj, tuple):
        return list(obj)
    if isinstance(obj, set):
        return sorted(str(item) for item in obj)
    return str(obj)


def main(argv=None, runner_factory=None):
    args = build_parser().parse_args(argv)
    logs = []

    def _log(text):
        if args.as_json:
            logs.append(str(text))
        else:
            print(text, flush=True)

    factory = runner_factory or CombatRunner.from_live
    runner = factory(
        dry_run=args.dry_run,
        verbose=args.verbose,
        min_hp=args.min_hp,
        flee_hp=args.flee_hp,
        hits=args.hits,
        dodge_dist=args.dodge_dist,
        target=args.target,
        targets=args.targets,
        max_kills=args.max_kills,
        max_seconds=args.max_seconds,
        safe_radius=args.safe_radius,
        log_fn=_log,
    )
    result = runner.run(args.mode)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, default=_json_default))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
