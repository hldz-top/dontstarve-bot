#!/usr/bin/env python3
"""底层硬规则反射护盾（v1 遗留，现役反射已迁至 ts/reflex_shield.py）。每 tick 同步评估，P0→P4 短路。

沙盒黄昏缺火把原料放行补采；只有真正黑夜且无火把无料才撤离。回家会暂停沙盒时间。
"""
from dataclasses import dataclass, field


FLEE_DIST = 4.5
HP_RED = 60
SANITY_RED = 45
HUNGER_RED = 25
# 单次扣血超过这个数视为致命，烤绿蘑菇的 -1 不算。
FATAL_HP = -10
TORCH_MATS = (("cutgrass", 2), ("twigs", 2))
AXE_NAMES = ("axe", "goldenaxe")


@dataclass
class RuleDecision:
    priority: int
    rule_id: str
    skill: str
    params: dict = field(default_factory=dict)
    reason: str = ""


class RuleEngine:
    def evaluate(self, snap, campaign=None):
        if not isinstance(snap, dict):
            return None
        scene = snap.get("scene_kind")
        if scene == "sandbox":
            hit = self._p0(snap)
            if hit:
                return hit
            hit = self._p1(snap)
            if hit:
                return hit
        hit = self._p2(snap)
        if hit:
            return hit
        if scene == "sandbox" and snap.get("time_phase") == "day":
            hit = self._p3(snap, campaign)
            if hit:
                return hit
        if scene == "home":
            hit = self._p4(snap)
            if hit:
                return hit
        return None

    def _p0(self, snap):
        flee, why = _must_flee(snap)
        hp = _num(snap.get("hp", snap.get("health")))
        if flee or (hp is not None and 0 <= hp <= HP_RED):
            reason = "沙盒保命"
            if flee:
                reason += "：怪物贴脸 %s" % why
            if hp is not None and 0 <= hp <= HP_RED:
                reason += "：hp=%s≤%s" % (hp, HP_RED)
            return RuleDecision(0, "P0", "escape_home", {}, reason.strip("："))
        san = _num(snap.get("sanity"))
        if san is not None and 0 <= san <= SANITY_RED:
            food = _best_safe_food(snap, "sanity")
            if food:
                return RuleDecision(
                    0, "P0", "eat_recovery",
                    {"stat": "sanity", "prefab": food},
                    "理智 %s≤%s，吃背包里的 %s" % (san, SANITY_RED, food),
                )
            return RuleDecision(
                0, "P0", "escape_home", {},
                "理智 %s≤%s 且没有安全回理智食物，回≤5级家园免费回满" % (san, SANITY_RED),
            )
        hun = _num(snap.get("hunger"))
        if hun is not None and 0 <= hun <= HUNGER_RED:
            food = _best_safe_food(snap, "hunger")
            if food:
                return RuleDecision(
                    0, "P0", "eat_recovery",
                    {"stat": "hunger", "prefab": food},
                    "饥饿 %s≤%s，吃背包里的 %s" % (hun, HUNGER_RED, food),
                )
            return RuleDecision(
                0, "P0", "escape_home", {},
                "饥饿 %s≤%s 且没有安全口粮，回家园" % (hun, HUNGER_RED),
            )
        return None

    def _p1(self, snap):
        phase = snap.get("time_phase")
        if phase not in ("dusk", "night"):
            return None
        # 黄昏查理不攻击：无火把且原料不足时返回 None，放行补采草/树枝。
        # 采齐后下一拍仍由这里接管搓火把守夜。只有真正 night 且无火把无料才撤离。
        # 回家会暂停沙盒时间，不能拿来躲黄昏。
        if _has_torch(snap):
            return RuleDecision(
                1, "P1", "night_hold", {},
                "沙盒%s，原地守夜（不回家，回家会暂停沙盒时间）" % phase,
            )
        inv = snap.get("inventory")
        if isinstance(inv, dict) and _missing_torch_mats(inv):
            if phase == "dusk":
                return None
            return RuleDecision(
                1, "P1", "escape_home", {},
                "沙盒%s且无火把、造火把原料不足，绝境撤离" % phase,
            )
        return RuleDecision(
            1, "P1", "night_hold", {},
            "沙盒%s，现场续火把并原地守夜" % phase,
        )

    def _p2(self, snap):
        panel = snap.get("panel")
        if not panel or _waiting(snap):
            return None
        return RuleDecision(
            2, "P2", "clear_panel", {"panel": panel},
            "面板 %s 遮挡，先关掉" % panel,
        )

    def _p3(self, snap, campaign):
        batch = _batch_logs(campaign)
        free = snap.get("bag_free_slots")
        logs = _count(snap, "log")
        reasons = []
        if free is not None:
            try:
                if float(free) <= 2:
                    reasons.append("空格 %s≤2" % free)
            except (TypeError, ValueError):
                pass
        if logs is not None and logs >= batch:
            reasons.append("圆木 %s≥%s" % (logs, batch))
        if not _usable_axe(snap):
            inv = snap.get("inventory")
            if isinstance(inv, dict):
                twigs = _count(snap, "twigs") or 0
                flint = _count(snap, "flint") or 0
                if twigs < 1 or flint < 1:
                    reasons.append("无可用斧且原料不够现场造（twigs=%s flint=%s）" % (twigs, flint))
        if not reasons:
            return None
        return RuleDecision(
            3, "P3", "return_home_deposit", {},
            "白天回仓：" + "；".join(reasons),
        )

    def _p4(self, snap):
        level = snap.get("home_level")
        try:
            level = float(level)
        except (TypeError, ValueError):
            return None
        if level > 5:
            return None
        low = []
        hp = _num(snap.get("hp", snap.get("health")))
        san = _num(snap.get("sanity"))
        hun = _num(snap.get("hunger"))
        if hp is not None and hp >= 0 and hp < 130:
            low.append("hp=%s<130" % hp)
        if san is not None and san >= 0 and san < 120:
            low.append("sanity=%s<120" % san)
        if hun is not None and hun >= 0 and hun < 130:
            low.append("hunger=%s<130" % hun)
        if not low:
            return None
        return RuleDecision(
            4, "P4", "rest_home", {},
            "家园 %s 级≤5，%s，原地等免费回满，不带残状态进沙盒" % (int(level) if level == int(level) else level, " ".join(low)),
        )


def _batch_logs(campaign):
    if campaign is None:
        return 140
    if isinstance(campaign, dict):
        v = campaign.get("batch_logs", 140)
    else:
        v = getattr(campaign, "batch_logs", 140)
    try:
        return int(v)
    except (TypeError, ValueError):
        return 140


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _waiting(snap):
    if snap.get("waiting") or snap.get("awaiting"):
        return True
    panel = snap.get("panel")
    return panel in ("waiting", "loading")


def _must_flee(snap):
    for h in snap.get("hostiles") or []:
        if not isinstance(h, dict):
            continue
        d = _num(h.get("dist"))
        if d is not None and d <= FLEE_DIST:
            return True, "%s@%s" % (h.get("prefab"), d)
    nearby = snap.get("nearby")
    if nearby:
        try:
            import threat
            stats = {"health": snap.get("hp", snap.get("health"))}
            need, why = threat.should_flee(stats, nearby, radius=FLEE_DIST)
            if need:
                return True, why
        except Exception:
            pass
    return False, None


def _inv_map(snap):
    inv = snap.get("inventory") if isinstance(snap, dict) else None
    out = {}
    if isinstance(inv, dict):
        for k, v in inv.items():
            try:
                out[str(k)] = int(v)
            except (TypeError, ValueError):
                out[str(k)] = 1
    elif isinstance(inv, (list, tuple)):
        for it in inv:
            if isinstance(it, dict):
                pf = it.get("prefab") or it.get("name")
                n = it.get("count") or it.get("num") or 1
            else:
                pf, n = it, 1
            if pf:
                out[str(pf)] = out.get(str(pf), 0) + int(n)
    items = snap.get("inventory_items") if isinstance(snap, dict) else None
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict):
                continue
            pf = it.get("prefab")
            if not pf or pf in out:
                continue
            try:
                out[str(pf)] = int(it.get("num") or it.get("count") or 1)
            except (TypeError, ValueError):
                out[str(pf)] = 1
    return out


def _count(snap, prefab):
    inv = snap.get("inventory") if isinstance(snap, dict) else None
    if isinstance(inv, dict) and prefab in inv:
        try:
            return int(inv.get(prefab) or 0)
        except (TypeError, ValueError):
            return 0
    if isinstance(inv, dict):
        return 0 if inv is not None else None
    items = snap.get("inventory_items") if isinstance(snap, dict) else None
    if isinstance(items, list):
        n = 0
        seen = False
        for it in items:
            if isinstance(it, dict) and it.get("prefab") == prefab:
                seen = True
                try:
                    n += int(it.get("num") or it.get("count") or 1)
                except (TypeError, ValueError):
                    n += 1
        return n if seen else 0
    return None


def _prefab(obj):
    if obj is None:
        return None
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return obj.get("prefab") or obj.get("name")
    return None


def _dur_of(obj):
    if not isinstance(obj, dict):
        return None
    for k in ("dur", "durability", "left", "useLeft", "uses"):
        if obj.get(k) is not None:
            return _num(obj.get(k))
    return None


def _has_torch(snap):
    if _prefab(snap.get("equipped")) == "torch":
        d = _dur_of(snap.get("equipped"))
        if d is None or d > 0:
            return True
    for it in snap.get("inventory_items") or []:
        if isinstance(it, dict) and it.get("prefab") == "torch":
            d = _dur_of(it)
            if d is None or d > 0:
                return True
    n = _count(snap, "torch")
    return bool(n and n > 0)


def _missing_torch_mats(inv):
    for name, need in TORCH_MATS:
        try:
            have = int(inv.get(name) or 0)
        except (TypeError, ValueError):
            have = 0
        if have < need:
            return True
    return False


def _usable_axe(snap):
    eq = snap.get("equipped")
    if _prefab(eq) in AXE_NAMES:
        d = _dur_of(eq)
        if d is None or d > 0:
            return True
    items = snap.get("inventory_items")
    if isinstance(items, list) and items:
        for it in items:
            if isinstance(it, dict) and it.get("prefab") in AXE_NAMES:
                d = _dur_of(it)
                if d is None or d > 0:
                    return True
        return False
    inv = snap.get("inventory")
    if isinstance(inv, dict):
        for name in AXE_NAMES:
            try:
                if int(inv.get(name) or 0) > 0:
                    return True
            except (TypeError, ValueError):
                continue
    return False


def _safe_food(info, stat):
    if not isinstance(info, dict):
        return False
    val = info.get(stat)
    if not isinstance(val, (int, float)) or val <= 0:
        return False
    san = info.get("sanity")
    if isinstance(san, (int, float)) and san < 0:
        return False
    hp = info.get("health")
    if isinstance(hp, (int, float)) and hp <= FATAL_HP:
        return False
    return True


def _best_safe_food(snap, stat):
    import domain_kb as D
    best_val, best_pf = -1, None
    for pf, n in _inv_map(snap).items():
        if n <= 0:
            continue
        info = D.get_food_info(pf)
        if not _safe_food(info, stat):
            continue
        val = info.get(stat) or 0
        if val > best_val:
            best_val, best_pf = val, pf
    return best_pf
