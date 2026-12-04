#!/usr/bin/env python3
"""慢层：木头战役预算、阶段机、期望值 SLA。

单测传入 path 时只写那一个文件，默认路径才落到 config/。
家园 ≤5 级时免费回三维，采花瓣做花环绝不进强制前置。
"""
import json
import os
import time
from dataclasses import dataclass, field, asdict


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_CAMPAIGN = os.path.join(ROOT, "config", "campaign.json")
DEFAULT_ESCALATION = os.path.join(ROOT, "config", "escalation_latest.json")

STAGES = (
    "HOME_RECOVER",
    "HOME_DEPOSIT",
    "PREFLIGHT_PREP",
    "SANDBOX_WORK",
    "CAMPAIGN_DONE",
)

# 强制前置。先腾格、采原料，再造工具。花瓣/花环不在这里。
PREFLIGHT_SPEC = (
    {"item": "bag_free_slots", "min": 9, "skill": "free_bag_slots"},
    {"item": "twigs", "min": 20, "skill": "gather_twigs"},
    {"item": "flint", "min": 12, "skill": "gather_flint"},
    {"item": "cutgrass", "min": 12, "skill": "gather_cutgrass"},
    {"item": "axe", "min": 2, "skill": "craft_axe"},
    {"item": "torch", "min": 2, "skill": "craft_torch"},
)

STAT_MIN = (("hp", 130), ("sanity", 120), ("hunger", 130))

# 采集类前置。家园里连续找不到就退避，别对着同一个 NO_TARGET 连撞。
GATHER_PREP_SKILLS = ("gather_flint", "gather_cutgrass", "gather_twigs")
PREP_BACKOFF_S = 30.0
HOME_UNREACH_FAILS = 2
DEGRADED_ENTER_DESC = "家园缺料不可达，已有斧和火把，先赴沙盒就地补料"
READY_WILD_ENTER_DESC = "家园基地准备就绪（已有斧和火把），直奔沙盒就地补齐野外原料"
HOME_FORAGE_ENTER_DESC = "家园缺草不可达，已有斧头且三维满，先赴沙盒白天就近采草续火把；若遇黄昏无火把由 P1 自动撤离"

PREP_DESC = {
    "craft_axe": "造斧：树枝×1 燧石×1，至少 2 把",
    "craft_torch": "造火把：干草×2 树枝×2，至少 2 支",
    "craft_shovel": "造铲子：树枝×2 燧石×2，25耐久可挖树根额外+1原木",
    "gather_twigs": "采集树枝，背包至少 20",
    "gather_flint": "采集燧石，背包至少 12",
    "gather_cutgrass": "采集干草，背包至少 12",
    "free_bag_slots": "清出至少 9 个空格，原料堆叠着带不要背成品",
    "rest_home": "家园≤5级原地等三维回满，不采花瓣",
    "equip": "把斧头或已有的 SanityUp 帽子戴上",
    "woodcut": "只砍 actions 含 5 的活树，批挥不每刀截屏",
    "return_home_deposit": "回仓，按背包实际扣减计入库",
    "warehouse_deposit": "打开已验证的仓库坐标，存入圆木",
    "eat_recovery": "只吃三维为正且不重创理智的食物",
    "idle": "目标已达成，停手",
    "enter_sandbox": "家园之门进入沙盒。料齐了才走，不要空手进",
    "night_hold": "沙盒黄昏/黑夜原地守夜，不回家躲夜",
    "clear_panel": "关掉遮挡面板",
    "escape_home": "沙盒保命：顶栏回家并确认",
}

STAGE_WHITELIST = {
    "HOME_RECOVER": ("rest_home", "eat_recovery"),
    "HOME_DEPOSIT": ("return_home_deposit", "warehouse_deposit"),
    "PREFLIGHT_PREP": (
        "free_bag_slots", "gather_twigs", "gather_flint", "gather_cutgrass",
        "craft_axe", "craft_torch", "equip", "rest_home", "enter_sandbox",
    ),
    "SANDBOX_WORK": (
        "woodcut", "equip", "craft_axe", "craft_torch", "craft_shovel",
        "return_home_deposit",
    ),
    "CAMPAIGN_DONE": ("idle",),
}

SANITY_HATS = ("tophat", "flowerhat")
SHOVEL_CRAFT_PATH = ("craft_tab_fire", "craft_cat_tools", "craft_slot_shovel")
SHOVEL_CRAFT_PATH_SANDBOX = ("craft_tab_fire_sandbox", "craft_cat_tools", "craft_slot_shovel")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _empty_stats():
    return {
        "trees_chopped": 0,
        "axes_crafted": 0,
        "torches_crafted": 0,
        "trips": 0,
        "escapes": 0,
    }


@dataclass
class CampaignState:
    name: str = ""
    goal: str = ""
    target_logs: int = 400
    batch_logs: int = 140
    deposited_logs: int = 0
    stage: str = "HOME_RECOVER"
    preflight_requirements: list = field(default_factory=list)
    stats: dict = field(default_factory=_empty_stats)
    updated_at: str = ""

    def to_dict(self):
        d = asdict(self)
        stats = _empty_stats()
        stats.update(d.get("stats") or {})
        d["stats"] = stats
        return d

    @classmethod
    def from_dict(cls, raw):
        raw = raw or {}
        stats = _empty_stats()
        if isinstance(raw.get("stats"), dict):
            stats.update(raw["stats"])
        reqs = raw.get("preflight_requirements")
        if not isinstance(reqs, list):
            reqs = []
        try:
            target = int(raw.get("target_logs", 400))
        except (TypeError, ValueError):
            target = 400
        try:
            batch = int(raw.get("batch_logs", 140))
        except (TypeError, ValueError):
            batch = 140
        try:
            deposited = int(raw.get("deposited_logs", 0))
        except (TypeError, ValueError):
            deposited = 0
        stage = raw.get("stage") or "HOME_RECOVER"
        if stage not in STAGES:
            stage = "HOME_RECOVER"
        return cls(
            name=str(raw.get("name") or ""),
            goal=str(raw.get("goal") or ""),
            target_logs=target,
            batch_logs=batch,
            deposited_logs=deposited,
            stage=stage,
            preflight_requirements=reqs,
            stats=stats,
            updated_at=str(raw.get("updated_at") or ""),
        )


def _dump(path, obj):
    if not path:
        return
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def _norm_inv(*sources):
    out = {}
    for src in sources:
        if not src:
            continue
        if isinstance(src, dict):
            # 仓库/背包都是 prefab→数量；跳过嵌套元数据
            for k, v in src.items():
                if isinstance(v, dict):
                    continue
                try:
                    out[str(k)] = out.get(str(k), 0) + int(v)
                except (TypeError, ValueError):
                    out[str(k)] = out.get(str(k), 0) + 1
        elif isinstance(src, (list, tuple)):
            for it in src:
                if isinstance(it, dict):
                    pf = it.get("prefab") or it.get("name")
                    n = it.get("count") or it.get("num") or 1
                else:
                    pf, n = it, 1
                if pf:
                    try:
                        out[str(pf)] = out.get(str(pf), 0) + int(n)
                    except (TypeError, ValueError):
                        out[str(pf)] = out.get(str(pf), 0) + 1
    return out


def _coords_verified(coords, key):
    """只认显式 verified。没有坐标对象不算通过。"""
    if coords is None:
        return False
    if hasattr(coords, "verified"):
        try:
            return bool(coords.verified(key))
        except Exception:
            return False
    if isinstance(coords, dict):
        ent = coords.get(key)
        if not isinstance(ent, dict):
            return False
        return bool(ent.get("verified"))
    return False


def _count_in(inv, prefab):
    if not isinstance(inv, dict):
        return 0
    try:
        return int(inv.get(prefab) or 0)
    except (TypeError, ValueError):
        return 0


_CRAFT_MATS = {
    "craft_axe": (("twigs", 1), ("flint", 1)),
    "craft_torch": (("cutgrass", 2), ("twigs", 2)),
    "craft_shovel": (("twigs", 2), ("flint", 2)),
}


def _craft_mats_ok(snap, skill_name):
    """制造技能现在拿不拿得出来。没给背包的离线 snap 不误拦。

    inventory 是 dict 时只看随身（含手上），仓库里的原料不算。
    """
    need = _CRAFT_MATS.get(skill_name)
    if not need:
        return True
    if not isinstance(snap, dict):
        return True
    inv = snap.get("inventory")
    if not isinstance(inv, dict):
        return True
    carried = _norm_inv(inv)
    _absorb_equipped(carried, snap)
    for mat, n in need:
        if _count_in(carried, mat) < n:
            return False
    return True


def _absorb_equipped(inv, snap):
    """手上的东西也是已有资产。背包明细里同一 item_obj_id 不重复加。"""
    if not isinstance(inv, dict) or not isinstance(snap, dict):
        return inv
    seen = set()
    for it in snap.get("inventory_items") or []:
        if isinstance(it, dict) and it.get("item_obj_id") is not None:
            seen.add(it.get("item_obj_id"))
    extras = []
    eq = snap.get("equipped")
    hand_pref = None
    hand_id = None
    if isinstance(eq, str) and eq:
        hand_pref = eq
        extras.append({"prefab": eq, "num": 1, "_hand": True})
    elif isinstance(eq, dict) and (eq.get("prefab") or eq.get("name")):
        hand_pref = eq.get("prefab") or eq.get("name")
        hand_id = eq.get("item_obj_id")
        extras.append(dict(eq, _hand=True))
    for it in snap.get("equipped_items") or []:
        if isinstance(it, dict):
            extras.append(it)
        elif isinstance(it, str) and it:
            extras.append({"prefab": it, "num": 1})
    added_hand = False
    for it in extras:
        if not isinstance(it, dict):
            continue
        oid = it.get("item_obj_id")
        pref = it.get("prefab") or it.get("name")
        if not pref:
            continue
        if oid is not None and oid in seen:
            if it.get("_hand"):
                added_hand = True
            continue
        if (not it.get("_hand")) and hand_pref and pref == hand_pref and added_hand:
            if oid is None or oid == hand_id:
                continue
        try:
            n = int(it.get("num") or it.get("count") or 1)
        except (TypeError, ValueError):
            n = 1
        if n <= 0:
            n = 1
        inv[str(pref)] = inv.get(str(pref), 0) + n
        if it.get("_hand"):
            added_hand = True
        if oid is not None:
            seen.add(oid)
    return inv


class CampaignPlanner:
    def __init__(self, path=None, load=True):
        # path 显式 None：只放内存，不碰 config/campaign.json。
        # 不传则用默认配置路径。用 sentinel 区分「没传」和「传了 None」。
        self.path = DEFAULT_CAMPAIGN if path is None and load is not False else path
        # 上面这行在 path=None 时仍会指向默认文件。单测要隔离就传路径。
        # loop 的 dry-run 会传 path=False 表示不落盘。
        if path is False:
            self.path = None
        self.state = CampaignState()
        self.optional_equips = []
        self._estimate = None
        self._recovery = None
        # 家园缺料追踪只放内存，不写进 campaign.json。
        self.home_unreachable = set()
        self.home_fail_streak = {}
        self.skill_backoff_until = {}
        self._now_override = None
        self._seen_scene = None
        if self.path and load:
            self.load()

    def load(self):
        if not self.path or not os.path.exists(self.path):
            return self.state
        try:
            with open(self.path, encoding="utf-8") as f:
                self.state = CampaignState.from_dict(json.load(f))
        except Exception:
            pass
        return self.state

    def save(self):
        self.state.updated_at = _now()
        if self.path:
            _dump(self.path, self.state.to_dict())
        return self.state

    def plan_wood_campaign(self, target_stacks=20, home_level=4, inventory=None):
        import domain_kb as D
        name = "wood_%s_stacks" % int(target_stacks)
        kept_deposited = 0
        kept_stats = None
        if self.state.name == name:
            kept_deposited = self.state.deposited_logs
            kept_stats = dict(self.state.stats)
        est = D.estimate_wood_campaign(
            target_stacks, have_inventory=inventory, home_level=home_level)
        recovery = D.get_recovery_plan(
            "sanity", home_level=home_level, inventory=inventory, in_sandbox=False)
        try:
            stacks = int(target_stacks)
        except (TypeError, ValueError):
            stacks = 20
        logs = est.get("logsNeeded")
        try:
            logs = int(logs) if logs is not None else stacks * 20
        except (TypeError, ValueError):
            logs = stacks * 20
        # 小目标不要按 20 组满配。2 组 = 40 根，砍满就该触发 P3 回仓。
        if stacks <= 4:
            scaled = {
                "bag_free_slots": max(4, stacks + 2),
                "twigs": 4,
                "flint": 2,
                "cutgrass": 4,
                "axe": 1,
                "torch": 2,
            }
        else:
            scaled = None
        reqs = []
        for spec in PREFLIGHT_SPEC:
            reqs.append({
                "item": spec["item"],
                "min": scaled[spec["item"]] if scaled else spec["min"],
                "skill": spec["skill"],
                "required": True,
            })
        for stat, lim in STAT_MIN:
            reqs.append({
                "item": stat,
                "min": lim,
                "skill": "rest_home" if home_level is not None and home_level <= 5 else "eat_recovery",
                "required": True,
                "kind": "stat",
            })
        owned = _norm_inv(inventory)
        optional = []
        for hat in SANITY_HATS:
            if owned.get(hat, 0) > 0:
                optional.append({
                    "prefab": hat,
                    "skill": "equip",
                    "required": False,
                    "why": "背包已有 SanityUp 装备，进沙盒可顺手戴上，不是强制前置",
                })
        for opt in D.get_speed_options(inventory):
            label = opt.get("nameCn") or opt.get("prefab")
            optional.append({
                "prefab": opt.get("prefab"),
                "skill": "equip",
                "required": False,
                "why": "背包已有加速装备 %s，可顺手戴上跑图，不是强制前置" % label,
            })
        # 仓库侧如果调用方把仓库并进 inventory，上面已经覆盖。
        # ≤5 级：恢复方案里的免费回满优先，禁止把采花瓣写进强制清单。
        self.optional_equips = optional
        self._estimate = est
        self._recovery = recovery
        self.clear_home_unreachable()
        self._seen_scene = None
        self.state.name = name
        self.state.goal = "入库 %s 根圆木（%s 组）" % (logs, int(target_stacks))
        self.state.target_logs = logs
        self.state.batch_logs = min(140, int(logs))
        self.state.deposited_logs = kept_deposited
        self.state.preflight_requirements = reqs
        if kept_stats:
            self.state.stats = kept_stats
        self.state.stage = "HOME_RECOVER"
        self.save()
        return {
            "estimate": est,
            "recovery": recovery,
            "requirements": reqs,
            "optional_equips": optional,
            "forbid_petal_gather": home_level is not None and home_level <= 5,
            "home_level": home_level,
        }

    def check_preflight(self, snap):
        snap = snap or {}
        inv = _norm_inv(
            snap.get("inventory"),
            snap.get("warehouse"),
            snap.get("storage"),
        )
        _absorb_equipped(inv, snap)
        missing = []
        prep = []
        reqs = self.state.preflight_requirements or [
            dict(s, required=True) for s in PREFLIGHT_SPEC
        ]
        for req in reqs:
            if req.get("required") is False:
                continue
            item = req.get("item")
            need = req.get("min", 1)
            skill = req.get("skill")
            if req.get("kind") == "stat" or item in ("hp", "sanity", "hunger"):
                have = snap.get(item)
                if have is None and item == "hp":
                    have = snap.get("health")
                try:
                    have_n = float(have) if have is not None else None
                except (TypeError, ValueError):
                    have_n = None
                if have_n is None:
                    continue
                if have_n < float(need):
                    missing.append({
                        "item": item, "have": have_n, "need": need, "skill": skill,
                    })
                    if skill and skill not in prep:
                        prep.append(skill)
                continue
            if item == "bag_free_slots":
                have = snap.get("bag_free_slots")
                if have is None:
                    missing.append({
                        "item": item, "have": None, "need": need, "skill": skill,
                    })
                    if skill and skill not in prep:
                        prep.append(skill)
                    continue
                try:
                    have_n = float(have)
                except (TypeError, ValueError):
                    have_n = 0
                if have_n < float(need):
                    missing.append({
                        "item": item, "have": have_n, "need": need, "skill": skill,
                    })
                    if skill and skill not in prep:
                        prep.append(skill)
                continue
            have_n = _count_in(inv, item)
            if have_n < int(need):
                missing.append({
                    "item": item, "have": have_n, "need": int(need), "skill": skill,
                })
                if skill and skill not in prep:
                    prep.append(skill)
        # 双保险：就算恢复方案里提到花环，也不把采花瓣塞进准备技能。
        banned = {"gather_petals", "craft_flowerhat", "gather_flowers", "pick_petals"}
        prep = [s for s in prep if s not in banned]
        missing = [m for m in missing if m.get("item") not in ("petals", "flowerhat")]
        return {"ready": not missing, "missing": missing, "prep_skills": prep}

    def next_stage(self, snap):
        snap = snap or {}
        self.note_scene(snap.get("scene_kind"))
        if self.state.deposited_logs >= self.state.target_logs:
            self.state.stage = "CAMPAIGN_DONE"
            self.save()
            return self.state.stage
        scene = snap.get("scene_kind") or "home"
        logs = _count_in(_norm_inv(snap.get("inventory")), "log")
        if scene == "home" and logs >= 20:
            self.state.stage = "HOME_DEPOSIT"
            self.save()
            return self.state.stage
        # 只有人在家园、三维没回满才原地等。沙盒里 hp=90 这种不到 P0 的
        # 缺口交给 RuleEngine，不许切 HOME_RECOVER 傻等几十轮。
        if scene == "home" and _stats_incomplete(snap):
            self.state.stage = "HOME_RECOVER"
            self.save()
            return self.state.stage
        pre = self.check_preflight(snap)
        missing = list(pre.get("missing") or [])
        if scene == "sandbox":
            # 沙盒三维不挡砍树。料没齐才回准备，血没满不算没备齐。
            missing = [
                m for m in missing
                if m.get("item") not in ("hp", "health", "sanity", "hunger")
            ]
        # 已经通过出门前置、人在沙盒干活：造铲耗燧石、或火把用到剩 1 支，不退回准备。
        # 还停在 PREFLIGHT_PREP 的（刚进沙盒）仍走下面的原缺口逻辑。
        if (
            self.state.stage == "SANDBOX_WORK"
            and scene == "sandbox"
            and self._hold_sandbox_work(snap, pre)
        ):
            self.state.stage = "SANDBOX_WORK"
            self.save()
            return self.state.stage
        if missing:
            self.state.stage = "PREFLIGHT_PREP"
            self.save()
            return self.state.stage
        self.state.stage = "SANDBOX_WORK"
        self.save()
        return self.state.stage

    def _hold_sandbox_work(self, snap, pre=None):
        """已在沙盒干活才调用。有斧（或造斧料）、至少 1 支火把、空格至少 2，就留在干活阶段。

        不因 flint/twigs/cutgrass 下降、火把从 2 降到 1、或捡木头把空格降到 2 以上而退回准备。
        出门前置的 4/9 格不再当退回线。空格缺失或 < 2、火把用光、没斧也没造斧料，才交给原缺口逻辑。
        """
        snap = snap or {}
        carried = _norm_inv(snap.get("inventory"))
        _absorb_equipped(carried, snap)
        has_axe = (
            _count_in(carried, "axe") + _count_in(carried, "goldenaxe") >= 1
            or self._axe_spent(snap)
        )
        if not has_axe:
            return False
        if _count_in(carried, "torch") < 1:
            return False
        slots = snap.get("bag_free_slots")
        if slots is None:
            return False
        try:
            if float(slots) < 2:
                return False
        except (TypeError, ValueError):
            return False
        return True

    def _equip_desc(self):
        base = PREP_DESC.get("equip", "equip")
        hats = ",".join(
            o.get("prefab") for o in (self.optional_equips or []) if o.get("prefab")
        )
        if not hats:
            return base
        return base + "（可选 %s）" % hats

    def _want_optional_equip(self, snap):
        """有可选帽子且手上还没戴，才把 equip 附在进沙盒旁边。"""
        wanted = {
            o.get("prefab") for o in (self.optional_equips or []) if o.get("prefab")
        }
        if not wanted:
            return False
        return not (wanted & _worn_names(snap))

    def note_scene(self, scene_kind):
        """进入沙盒时清掉家园不可达。同一场景重复调用不清退避。"""
        scene = scene_kind or None
        if scene == "sandbox" and self._seen_scene != "sandbox":
            self.clear_home_unreachable()
        if scene:
            self._seen_scene = scene
        return self._seen_scene

    def clear_home_unreachable(self):
        """家园围栏外找不到的标记作废。连带清采集退避，沙盒里才能马上补料。"""
        self.home_unreachable.clear()
        self.home_fail_streak.clear()
        for name in GATHER_PREP_SKILLS:
            self.skill_backoff_until.pop(name, None)

    def note_skill_result(self, skill_name, result, now=None, snap=None):
        """采集前置 NO_TARGET/STUCK：先退避 30s。家园里连续两次就标不可达。"""
        snap = snap or {}
        ok, code = _result_bits(result)
        if skill_name == "enter_sandbox" and ok:
            self.clear_home_unreachable()
            if snap.get("scene_kind") == "sandbox":
                self.note_scene("sandbox")
            return
        stage = self.state.stage
        if snap.get("campaign_stage"):
            stage = snap.get("campaign_stage")
        if stage != "PREFLIGHT_PREP":
            return
        if skill_name not in GATHER_PREP_SKILLS:
            return
        now_v = self._now(now)
        if ok or code not in ("NO_TARGET", "STUCK"):
            self.home_fail_streak[skill_name] = 0
            self.skill_backoff_until.pop(skill_name, None)
            self.home_unreachable.discard(skill_name)
            return
        self.skill_backoff_until[skill_name] = now_v + PREP_BACKOFF_S
        if snap.get("scene_kind") != "home":
            return
        n = int(self.home_fail_streak.get(skill_name) or 0) + 1
        self.home_fail_streak[skill_name] = n
        if n >= HOME_UNREACH_FAILS:
            self.home_unreachable.add(skill_name)

    def _now(self, now=None):
        if now is not None:
            try:
                self._now_override = float(now)
            except (TypeError, ValueError):
                pass
        if self._now_override is not None:
            return self._now_override
        return time.time()

    def _backing_off(self, skill, now=None):
        until = self.skill_backoff_until.get(skill)
        if until is None:
            return False
        if now is None:
            now = self._now()
        try:
            return float(now) < float(until)
        except (TypeError, ValueError):
            return False

    def _req_min(self, item, default):
        for req in self.state.preflight_requirements or []:
            if req.get("item") == item and req.get("required") is not False:
                try:
                    return float(req.get("min"))
                except (TypeError, ValueError):
                    break
        for spec in PREFLIGHT_SPEC:
            if spec["item"] == item:
                return float(spec["min"])
        for stat, lim in STAT_MIN:
            if stat == item:
                return float(lim)
        return float(default)

    def _sandbox_floor_ok(self, snap):
        """出门底线：身上有斧和火把，空格和三维达标。仓库里的不算随身。"""
        return self._leave_ok(snap, need_torch=True)

    def _leave_ok(self, snap, need_torch=True):
        """斧、空格、三维。need_torch 为假时给无火把的家园墙外兜底用。"""
        snap = snap or {}
        inv = _norm_inv(snap.get("inventory"))
        _absorb_equipped(inv, snap)
        axes = _count_in(inv, "axe") + _count_in(inv, "goldenaxe")
        if axes < 1:
            return False
        if need_torch and _count_in(inv, "torch") < 1:
            return False
        slots = snap.get("bag_free_slots")
        if slots is None:
            return False
        try:
            if float(slots) < self._req_min("bag_free_slots", 4):
                return False
        except (TypeError, ValueError):
            return False
        for stat, alt, lim in (("hp", "health", 130), ("sanity", "sanity", 120), ("hunger", "hunger", 130)):
            need = self._req_min(stat, lim)
            val = snap.get(stat)
            if val is None:
                val = snap.get(alt)
            if val is None:
                return False
            try:
                if float(val) < need:
                    return False
            except (TypeError, ValueError):
                return False
        return True

    def _wild_ready(self, snap, raw):
        """缺口只剩野外采集，或只差因缺料做不了的火把。还缺造斧/腾格/休息不算。"""
        if not raw:
            return False
        saw = False
        for skill in raw:
            if skill in GATHER_PREP_SKILLS:
                saw = True
                continue
            if skill == "craft_torch" and not _craft_mats_ok(snap, skill):
                saw = True
                continue
            return False
        return saw

    def _home_forage_fallback_ok(self, snap, raw):
        """当前缺失的采集都在家园墙外，有斧、空格、三维：无火把也先去沙盒白天补草。

        只看 raw 里真正缺的采集。树枝/燧石已经达标时不会被调用，也永远不会进
        home_unreachable，不能要求三种都标过墙。home_unreachable 为空不秒放行。
        无斧头也绝不放行。现在就能造的东西、或还要腾格/休息，先在家做完。
        """
        gather_missing = [s for s in (raw or []) if s in GATHER_PREP_SKILLS]
        if not gather_missing or not all(s in self.home_unreachable for s in gather_missing):
            return False
        if not self._leave_ok(snap, need_torch=False):
            return False
        for skill in raw or []:
            if skill in GATHER_PREP_SKILLS or skill == "enter_sandbox":
                continue
            if skill in ("craft_axe", "craft_torch", "craft_shovel") and not _craft_mats_ok(snap, skill):
                continue
            return False
        return True

    def _offer_craft_shovel(self, snap):
        """无铲且树枝×2 燧石×2 才露出造铲。坐标表在场时，未验证格子不算允许。"""
        snap = snap if isinstance(snap, dict) else {}
        inv = _norm_inv(snap.get("inventory"), snap.get("inventory_items"))
        _absorb_equipped(inv, snap)
        if _count_in(inv, "shovel") > 0 or _count_in(inv, "goldenshovel") > 0:
            return False
        for name in ("shovel", "goldenshovel"):
            raw = snap.get(name)
            if isinstance(raw, (dict, list)):
                continue
            try:
                if int(raw or 0) > 0:
                    return False
            except (TypeError, ValueError):
                continue
        if _count_in(inv, "twigs") < 2 or _count_in(inv, "flint") < 2:
            return False
        coords = getattr(self, "coords", None)
        if coords is None:
            coords = snap.get("coords")
        if coords is None:
            return "craft_shovel" in STAGE_WHITELIST.get("SANDBOX_WORK", ())
        scene = snap.get("scene_kind") or snap.get("scene")
        paths = (SHOVEL_CRAFT_PATH,)
        if scene == "sandbox":
            # 沙盒校验上移后的火页。旧单测字典只有 craft_tab_fire 且已验证时也放行。
            paths = (SHOVEL_CRAFT_PATH_SANDBOX, SHOVEL_CRAFT_PATH)
        return any(all(_coords_verified(coords, key) for key in path) for path in paths)

    def _axe_spent(self, snap):
        """沙盒干活：背包+手上都没有斧，但树枝燧石够造一把。仓库里的斧不算随身。"""
        inv = _norm_inv(snap.get("inventory") if isinstance(snap, dict) else None)
        _absorb_equipped(inv, snap if isinstance(snap, dict) else {})
        if _count_in(inv, "axe") + _count_in(inv, "goldenaxe") > 0:
            return False
        return _count_in(inv, "twigs") >= 1 and _count_in(inv, "flint") >= 1

    def _prep_offer(self, snap, skills, scene, now, respect_block):
        """只交出现在真能做的技能。料不够的 craft_* 不给 jev 空点。"""
        ordered = {}
        for skill in skills:
            if skill == "enter_sandbox":
                continue
            if not _craft_mats_ok(snap, skill):
                continue
            if respect_block and self._backing_off(skill, now):
                continue
            if respect_block and scene == "home" and skill in self.home_unreachable:
                continue
            ordered.setdefault(skill, PREP_DESC.get(skill, skill))
        return ordered

    def _prep_allowed(self, snap, pre, scene):
        raw = list(pre.get("prep_skills") or [])
        now = self._now()
        # 基地活干完、只剩野外料（或因缺野外料做不了的火把）：别在家园撞墙。
        # 斧火把空格三维达标就直接进沙盒。还缺造斧/腾格/休息，或出门底线不够，绝不提前放行。
        if scene == "home" and self._wild_ready(snap, raw) and self._sandbox_floor_ok(snap):
            return {"enter_sandbox": READY_WILD_ENTER_DESC}
        gather_missing = [s for s in raw if s in GATHER_PREP_SKILLS]
        home_blocked = (
            scene == "home" and gather_missing
            and all(s in self.home_unreachable for s in gather_missing)
        )
        if home_blocked and self._sandbox_floor_ok(snap):
            return {"enter_sandbox": DEGRADED_ENTER_DESC}
        # 当前缺的采集都在墙外、有斧且三维满：无火把也先出门，白天补草搓火把。无斧绝不放行。
        if scene == "home" and self._home_forage_fallback_ok(snap, raw):
            return {"enter_sandbox": HOME_FORAGE_ENTER_DESC}
        ordered = self._prep_offer(snap, raw, scene, now, respect_block=True)
        # 冷却/不可达把候选滤空、又还不能出门：放回现在真能做的，别空等 idle。
        # 料不够的制造不放回，免得连点空面板。
        if not ordered and raw:
            ordered = self._prep_offer(snap, raw, scene, now, respect_block=False)
        if not ordered and raw:
            for skill in raw:
                if skill in GATHER_PREP_SKILLS:
                    ordered.setdefault(skill, PREP_DESC.get(skill, skill))
        if "equip" in ordered and self.optional_equips:
            ordered["equip"] = self._equip_desc()
        return ordered

    def allowed_skills(self, snap):
        snap = snap or {}
        self.note_scene(snap.get("scene_kind"))
        if not self.state.stage or self.state.stage not in STAGE_WHITELIST:
            self.next_stage(snap)
        stage = self.state.stage
        pre = self.check_preflight(snap)
        scene = snap.get("scene_kind")
        # 料齐了还站在家园：只放行进沙盒。家里砍不了树，woodcut 不要塞给 jev。
        if pre.get("ready") and scene != "sandbox" and stage in ("PREFLIGHT_PREP", "SANDBOX_WORK"):
            ordered = {"enter_sandbox": PREP_DESC.get("enter_sandbox", "enter_sandbox")}
            if self._want_optional_equip(snap):
                ordered["equip"] = self._equip_desc()
            return ordered
        # 准备阶段只给真正缺的技能。已达标的 free_bag_slots / rest_home 不再空转。
        # 退避中的采集技能先让开，避免同一个 NO_TARGET 连撞。
        if stage == "PREFLIGHT_PREP" and pre.get("prep_skills"):
            return self._prep_allowed(snap, pre, scene)
        ordered = {}
        for name in STAGE_WHITELIST.get(stage, ()):
            ordered.setdefault(name, PREP_DESC.get(name, name))
        if self.optional_equips and "equip" in ordered:
            ordered["equip"] = self._equip_desc()
        # 斧还在包里、只是没拿手上：留 woodcut（技能内部会换斧）和 equip。
        # 斧头用断且料够：只造斧，别让 jev 去选无斧可砍的 woodcut。
        if stage == "SANDBOX_WORK" and scene == "sandbox" and self._axe_spent(snap):
            return {"craft_axe": PREP_DESC.get("craft_axe", "craft_axe")}
        # 料不够的配方别塞给 jev 空点。斧用断且料够的早退上面已经单独放行。
        if stage == "SANDBOX_WORK":
            for craft_name in ("craft_axe", "craft_torch"):
                if craft_name in ordered and not _craft_mats_ok(snap, craft_name):
                    ordered.pop(craft_name, None)
        # 已有铲子或树枝/燧石不够：藏起 craft_shovel，免得空转。
        # 没带坐标表时，白名单本身就是许可；带了就要求铲子格子已验证。
        if stage == "SANDBOX_WORK" and "craft_shovel" in ordered and not self._offer_craft_shovel(snap):
            ordered.pop("craft_shovel", None)
        return ordered

    def record_deposit(self, actual_delta):
        """只按实际背包扣减累加。0 和负数不加。"""
        try:
            n = int(actual_delta)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            self.state.deposited_logs += n
        self.save()
        return self.state.deposited_logs


def _stats_incomplete(snap):
    """未知不算未满。已知且低于家园出门线才拦。"""
    checks = (("hp", "health", 130), ("sanity", "sanity", 120), ("hunger", "hunger", 130))
    for primary, alt, lim in checks:
        v = snap.get(primary)
        if v is None:
            v = snap.get(alt)
        if v is None:
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if v >= 0 and v < lim:
            return True
    return False


_NOOP_EXEMPT = ("idle", "rest_home", "night_hold")


def _delta_dead(delta):
    """空 delta，或每个数值都是 0，算没有进展。"""
    if not delta:
        return True
    if not isinstance(delta, dict):
        return False
    for v in delta.values():
        if isinstance(v, bool):
            if v:
                return False
            continue
        if v in (None, "", [], {}):
            continue
        try:
            if float(v) != 0:
                return False
        except (TypeError, ValueError):
            return False
    return True


def _stage_of(snap, campaign):
    if isinstance(snap, dict) and snap.get("campaign_stage"):
        return snap.get("campaign_stage")
    if isinstance(campaign, dict):
        return campaign.get("stage")
    if hasattr(campaign, "stage"):
        return getattr(campaign, "stage", None)
    state = getattr(campaign, "state", None)
    return getattr(state, "stage", None)


def _worn_names(snap):
    names = set()
    if not isinstance(snap, dict):
        return names
    eq = snap.get("equipped")
    if isinstance(eq, str) and eq:
        names.add(eq)
    elif isinstance(eq, dict):
        pref = eq.get("prefab") or eq.get("name")
        if pref:
            names.add(str(pref))
    for it in snap.get("equipped_items") or []:
        if isinstance(it, str) and it:
            names.add(it)
        elif isinstance(it, dict):
            pref = it.get("prefab") or it.get("name")
            if pref:
                names.add(str(pref))
    return names


class ExpectationMonitor:
    """快层结果对不上期望就记偏离。连续到顶，或撞上 UNKNOWN_UI，落盘并升级。

    同一非等待技能连续空转（delta 全空），或准备阶段缺失项连续不变，
    到 max_noop 次就升级。不许默默空转几十 tick。
    """

    def __init__(self, path=None, max_strikes=3, no_progress_seconds=180.0,
                 now_fn=None, max_noop=6):
        self.path = DEFAULT_ESCALATION if path is None else path
        self.max_strikes = int(max_strikes)
        self.no_progress_seconds = float(no_progress_seconds)
        self.max_noop = int(max_noop)
        self.now_fn = now_fn or time.time
        self.strikes = 0
        self.recent = []
        self._log_anchor = None
        self._log_ts = None
        self._noop_streak = 0
        self._noop_skill = None
        self._miss_sig = None
        self._miss_run = 0
        self._last_scene = None

    def observe(self, result, snap=None, campaign=None, skill=None, expected=None):
        snap = snap or {}
        rec = _as_result(result)
        if skill and not rec.get("skill"):
            rec["skill"] = skill
        rec["ts"] = self.now_fn()
        self.recent.append(rec)
        self.recent = self.recent[-10:]
        code = rec.get("code")
        name = rec.get("skill") or skill
        cur_scene = snap.get("scene_kind") if isinstance(snap, dict) else None
        scene_switch = (
            cur_scene in ("home", "sandbox")
            and self._last_scene in ("home", "sandbox")
            and cur_scene != self._last_scene
        )
        entered = name == "enter_sandbox" and bool(rec.get("ok"))
        # 进沙盒成功或家园/沙盒对切，不能算进空转。连续失败后的这一下尤其不能杀进程。
        if entered or scene_switch:
            self._noop_streak = 0
            self._miss_run = 0
            self._noop_skill = None
            self._miss_sig = None
        self._last_scene = cur_scene
        if code == "UNKNOWN_UI":
            return self._escalate("命中不可重试码 UNKNOWN_UI", snap, campaign)
        if not (entered or scene_switch) and self._note_noop(rec, snap, campaign, name):
            self.strikes += 1
            why = "连续空转无进展：%s 已连续 %s 次没有变化（缺失未变 %s 次）" % (
                name or "?", self._noop_streak, self._miss_run,
            )
            return self._escalate(why, snap, campaign)
        reasons = []
        if code == "EQUIP_UNVERIFIED" or (
            name == "equip" and expected and not rec.get("ok")
        ):
            reasons.append("equip 未核验或未达预期装备")
        if code == "NO_DURABILITY_DROP" or (
            name == "woodcut" and not rec.get("ok") and code == "NO_DURABILITY_DROP"
        ):
            reasons.append("woodcut 批砍后耐久未变化且树未倒")
        if name == "night_hold" and (
            not rec.get("ok") or code in ("NO_TORCH_MATERIAL", "NO_TORCH")
        ):
            reasons.append("night_hold 失败或无火把可用")
        if self._no_progress(snap):
            reasons.append("沙盒白天圆木连续 %ss 无增量" % int(self.no_progress_seconds))
        if reasons:
            self.strikes += 1
        elif rec.get("ok"):
            self.strikes = 0
        if self.strikes >= self.max_strikes:
            return self._escalate(
                "连续偏离 %s 次：%s" % (self.strikes, "；".join(reasons)),
                snap, campaign,
            )
        return {"escalate": False, "strikes": self.strikes, "reasons": reasons}

    def _preflight_sig(self, snap, campaign):
        if _stage_of(snap, campaign) != "PREFLIGHT_PREP":
            return None
        missing = snap.get("missing") if isinstance(snap, dict) and "missing" in snap else None
        if missing is None and hasattr(campaign, "check_preflight"):
            try:
                missing = (campaign.check_preflight(snap) or {}).get("missing")
            except Exception:
                missing = None
        if not isinstance(missing, list):
            return None
        rows = []
        for m in missing:
            if isinstance(m, dict):
                rows.append((str(m.get("item")), m.get("have"), m.get("need")))
            else:
                rows.append((str(m), None, None))
        return tuple(rows)

    def _note_noop(self, rec, snap, campaign, skill):
        """同一非等待技能空转，或准备阶段缺失集合不变，累计到 max_noop 就该停。"""
        name = rec.get("skill") or skill or ""
        scene = snap.get("scene_kind") if isinstance(snap, dict) else None
        exempt = name in _NOOP_EXEMPT
        # rest_home 只在家园豁免。沙盒（以及任何非家园）刷原地休息必须被空转抓住。
        if name == "rest_home" and scene != "home":
            exempt = False
        if (not name) or exempt:
            self._noop_streak = 0
            self._noop_skill = None
            self._miss_sig = None
            self._miss_run = 0
            return False
        sig = self._preflight_sig(snap, campaign)
        repeated_missing = (
            sig is not None and self._miss_sig is not None and sig == self._miss_sig
        )
        if sig is None:
            self._miss_sig = None
            self._miss_run = 0
        elif sig == self._miss_sig:
            self._miss_run += 1
        else:
            self._miss_sig = sig
            self._miss_run = 1
        dead = _delta_dead(rec.get("delta"))
        if dead and self._noop_skill not in (None, name):
            if not repeated_missing:
                self._noop_skill = name
                self._noop_streak = 1
                return self._miss_run >= self.max_noop
            self._noop_streak += 1
            self._noop_skill = name
        elif (dead and self._noop_skill in (None, name)) or repeated_missing:
            self._noop_streak += 1
            self._noop_skill = name
        else:
            self._noop_streak = 0
            self._noop_skill = name
        return self._noop_streak >= self.max_noop or self._miss_run >= self.max_noop

    def _no_progress(self, snap):
        if snap.get("scene_kind") != "sandbox" or snap.get("time_phase") != "day":
            return False
        logs = _count_in(_norm_inv(snap.get("inventory")), "log")
        if snap.get("inventory") is None and "log" in snap:
            try:
                logs = int(snap.get("log") or 0)
            except (TypeError, ValueError):
                logs = 0
        now = self.now_fn()
        if self._log_anchor is None:
            self._log_anchor = logs
            self._log_ts = now
            return False
        if logs > self._log_anchor:
            self._log_anchor = logs
            self._log_ts = now
            return False
        if self._log_ts is None:
            self._log_ts = now
            return False
        return (now - self._log_ts) >= self.no_progress_seconds

    def _escalate(self, reason, snap, campaign):
        pack = {
            "reason": reason,
            "campaign": _campaign_dict(campaign),
            "recent_results": list(self.recent[-10:]),
            "last_snap_summary": _snap_summary(snap),
            "suggested_actions": _suggestions(reason, self.recent),
        }
        path = self.path
        if path:
            _dump(path, pack)
        return {
            "escalate": True,
            "reason": reason,
            "path": path,
            "pack": pack,
            "strikes": self.strikes,
        }


def _result_bits(result):
    if result is None:
        return False, None
    if isinstance(result, dict):
        return bool(result.get("ok")), result.get("code")
    return bool(getattr(result, "ok", False)), getattr(result, "code", None)


def _as_result(result):
    if result is None:
        return {"ok": False, "code": "TIMEOUT", "reason": "空结果", "delta": {}}
    if hasattr(result, "to_dict"):
        d = result.to_dict()
    elif isinstance(result, dict):
        d = dict(result)
    else:
        d = {"ok": False, "code": "TIMEOUT", "reason": str(result), "delta": {}}
    d.setdefault("delta", {})
    return d


def _campaign_dict(campaign):
    if campaign is None:
        return {}
    if hasattr(campaign, "to_dict"):
        return campaign.to_dict()
    if isinstance(campaign, CampaignState):
        return campaign.to_dict()
    if isinstance(campaign, dict):
        if "state" in campaign and hasattr(campaign["state"], "to_dict"):
            return campaign["state"].to_dict()
        return dict(campaign)
    if hasattr(campaign, "state") and hasattr(campaign.state, "to_dict"):
        return campaign.state.to_dict()
    return {"repr": str(campaign)}


def _snap_summary(snap):
    snap = snap or {}
    inv = snap.get("inventory") if isinstance(snap.get("inventory"), dict) else {}
    return {
        "scene_kind": snap.get("scene_kind"),
        "time_phase": snap.get("time_phase"),
        "hp": snap.get("hp"),
        "hunger": snap.get("hunger"),
        "sanity": snap.get("sanity"),
        "equipped": snap.get("equipped"),
        "bag_free_slots": snap.get("bag_free_slots"),
        "log": inv.get("log", snap.get("log")),
        "panel": snap.get("panel"),
        "home_level": snap.get("home_level"),
    }


def _suggestions(reason, recent):
    codes = {r.get("code") for r in recent or []}
    text = reason or ""
    out = []
    if "EQUIP_UNVERIFIED" in codes or "equip" in text:
        out.append("Phase 2 接通 equipSlot 后再核验手上装备，未核验前不要当已经戴上")
    if "NO_DURABILITY_DROP" in codes or "耐久" in text:
        out.append("批砍 5 刀耐久没掉：核对斧头是否真在手上，砍伐键是否点空，该树已拉黑 60 秒")
    if "NO_TORCH_MATERIAL" in codes or "火把" in text or "night_hold" in text:
        out.append("无火把或守夜失败：回仓补干草和树枝，不要在沙盒夜里硬扛，也不要回家躲夜")
    if "UNKNOWN_UI" in codes or "UNKNOWN_UI" in text:
        out.append("未知界面：切 BOT_MODE=debug 标定关闭键，确认面板名后再继续")
    if "无增量" in text or "NO_PROGRESS" in text:
        out.append("沙盒白天圆木长时间不涨：确认砍的是活树不是树桩，或人卡在原地")
    if "空转" in text or "无进展" in text:
        out.append("连续空转无进展：只做当前缺失前置，已达标技能不要再选；采集背包没涨就换目标")
    if not out:
        out.append("连续偏离期望，暂停等慢层排障；不要加网络看门狗，也不要盲点未验证坐标")
    return out
