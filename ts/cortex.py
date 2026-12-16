#!/usr/bin/env python3
"""大脑皮层：事件驱动的慢思考。默认走 OpenCode Go，失败就本地降级。

系统提示词固定，方便吃 prompt cache。密钥只读环境变量，不落盘、不写进提示词。
给模型的用户消息只放紧凑简报，不塞 nearby / visited 原数组，也不塞截图。
"""
import json
import os
import re
import uuid
import urllib.error
import urllib.request

import combat
import farming
import waterline


DEFAULT_URL = os.environ.get(
    "OPENCODE_GO_URL", "https://opencode.ai/zen/go/v1/chat/completions")
DEFAULT_MODEL = os.environ.get("OPENCODE_GO_MODEL", "deepseek-v4.1-flash")
DEFAULT_REASONING = os.environ.get("OPENCODE_GO_REASONING", "low")
DEFAULT_TIMEOUT = float(os.environ.get("OPENCODE_GO_TIMEOUT", "25.0"))

MACRO_NAMES = (
    "harvest_forest",
    "explore_and_replenish",
    "goto_landmark",
    "craft_gear",
    "home_pitstop",
    "travel",
    "mine_boulders",
    "build_science",
    # 仓库升星扩容。
    "upgrade_warehouse",
    # 人工预留的压板入口：模型永不自动派，只在人工显式要求时调用。
    "compress_logs",
    # 家园种田与沙盒顺路自给。只在 goal.mode=home_farm 时由降级规划派发。
    "home_farm_maintain",
    "home_transplant",
    "sandbox_farm_forage",
)
_STATUSES = ("continue", "done", "escalate")
_AXES = ("axe", "goldenaxe")
_SHOVELS = ("shovel", "goldenshovel")
_VITALS = (("hp", 130), ("sanity", 120), ("hunger", 130))
_HIGH_AXE_DUR = 20.0
_FILL_MODES = ("fill_warehouse", "tech_and_fill_warehouse")
# 大批量单趟的适用模式：满仓系 + wood_10k。wood_10k 要 1 万根纯原木，
# 每趟 80 根全靠满包自然回城，少跑低效往返。
_BIG_TRIP_MODES = _FILL_MODES + ("wood_10k",)
# 满仓只差残组时，一趟沙盒最多带这么多原木回来补满（残组最多缺 19 根）。
_ENDGAME_TRIP_LOGS = 20
# 仓库空位充足时的单趟批量：80 根原木正好 4 组，16 棵树够装满一包，
# 靠 bag_free_slots<=2 满包自然回城，少跑几趟切图 + 家园整备。
_FILL_TRIP_LOGS = 80
_FILL_TRIP_TREES = 16
# 仓库至少还剩这么多格才值得放大单趟。只剩 1~3 格时多砍的木头没处放。
_FILL_TRIP_MIN_FREE = 4
_ENDGAME_TRIP_TREES = 8
_DROP_KEYS = {
    "nearby", "visited_cells", "blocked_cells", "inventory_items",
    "equipped_items", "hotbar_items", "choppable_trees", "diggable_stumps",
    "hostiles", "image", "img", "screenshot", "screen", "pixels", "frame",
    "png", "jpeg", "jpg", "base64", "b64",
}

# 固定不变。动态局面只放进 user 消息，避免把 cache 打穿。
SYSTEM_PROMPT = """你是《饥荒：新家园》的大脑皮层，只做慢思考。脊髓负责保命，小脑负责赶路、砍树、顺手采和制造微操。不要替它们拆步骤。

玩法：
1. 家园是安全大本营：家园等级≤5 可免费回三维，双账仓库存取，没有昼夜。前期家园多白雾，不是采料区；沙盒才是资源大世界。
2. 背包永久常备 1 组基础三件套（干草 cutgrass / 树枝 twigs / 燧石 flint，每组 40），绝不存仓。小脑在移动和砍树时会自动把低于 40 的基础料顺手补齐，满 40 就停采。跌破紧缺线（草<10 / 枝<10 / 燧<3）或 0 斧残局时，进沙盒后再派 explore_and_replenish，mode="replenish"。人还在家园时，不要直接派沙盒宏。
3. 白天和黄昏都可以正常干活。黑夜降临的瞬间脊髓会自动举火把或现场续造。不要在黄昏提前停工，也不要为了躲夜逃回家（回家会暂停沙盒时间）。在家园准备进沙盒时，优先随身带满 2 根火把：若火把 < 2 且干草 ≥ 2、树枝 ≥ 2，优先 craft_gear 补造火把至 2 根再出门；多余半残火把严禁存仓库，由家园整备（home_pitstop）丢在地上。
4. 砍树时如果带着铲子，小脑会自动挖树根，多拿 1 原木。燧石和树枝有闲余就顺手造铲子。已有至少 1 把高耐久斧（tool_dur.axe≥50）且需砍树时，即使燧石暂时仅 1~2 颗也优先直接 harvest_forest 砍树（小脑砍树途中会自动顺手捡燧石），绝不为凑第 3 颗燧石放弃眼前树林；只有 0 斧或最佳斧耐久<30 且原料不够续造斧时，才专程 explore_and_replenish 找燧石。
目标完成度分三种口径：
- goal.mode="logs"（旧日志目标）只看 goal.deposited_logs / goal.target_logs（本轮新入仓原木数）。warehouse_log 包含历史存量，不能把 warehouse_log 当成本轮已完成进度。
- goal.mode 为 "fill_warehouse" 或 "tech_and_fill_warehouse" 时，满仓只看 goal.warehouse_free_slots == 0 且 goal.warehouse_log_partial == false；科技先行还必须 science_machine_built == true。goal.target_logs（比如 640）只是参考估数，不是通关线，deposited_logs 没到它不影响完成。
- goal.mode="wood_10k"（1 万根纯原木）只看纯原木口径：本轮 goal.deposited_logs 或仓库真实 goal.warehouse_log 任意一个 ≥ target_logs 就算完成，木板折算（boards×4）不计入通关。绝不把原木压成木板：平时砍树与 wood_10k 一律只囤纯原木，不派任何自动压板宏。仓库 60~80 格装不下时，靠 upgrade_warehouse 家园升星、造木箱扩容，继续砍纯原木入库。
- warehouse_free_slots == 0 但 warehouse_log_partial == true：仓库里还有一组不满 20 的残组原木可继续叠，这不是「仓满进不去」。此时严禁 status="escalate"，应直接去沙盒砍 1 趟原木（target_logs=20），回城 home_pitstop(deposit_logs=true, clear_junk=false) 补满残组即可通关。
5. 沙盒每 7 天刷一波猎犬（7 天周期）。平时尽量躲怪不打：树精/蜘蛛/角蛙/Boss 一律躲开不打。收到 recent_events 里的掉血或猎犬撤离事件，先回满休整或调整路线，不要无视危险复读同一个失败宏。家园材料够时，出门前顺手备齐 1 根长矛 + 1 件木甲：仅白天/黄昏、满血、穿木甲持长矛遭遇 1~2 只猎犬时，脊髓才交给战斗模块原地自卫反杀；黑夜、3 只以上或混入树精/蜘蛛/角蛙/Boss 仍然撤离，绝不为换矛熄火。木甲不看耐久、也不提前换残甲：身上那件被打碎时游戏会自动换上背包里的备份。策略只保证「身上穿着 1 件 + 背包常备 1 件」：身上没有木甲、或只有 1 件（穿着但背包没备份／没穿且包里只有 1 件）时，只要干草 ≥6、仓库已有历史存木（goal.deposited_logs 已 ≥8，即使这次 warehouse_log 暂为 null / 仓库面板还没展开），在家园出门前就必须先 craft_gear(["armorwood"]) 凑齐 1 穿 + 1 备再 travel("sandbox")，严禁无甲出门。仓库刚回城尚未展开时 warehouse 可能是 null，不等于仓里没木头，不要因此跳补甲。
6. 每次只输出一个 JSON 对象，不要 markdown，不要额外解释：{"thought":"简短中文思考","status":"continue"|"done"|"escalate","plan":[{"tool":"...","args":{...}}]}。plan 最多 3 步。tool 只能是下面 13 个。目标已经达成就 status="done" 且 plan=[]。局面无法安全继续就 status="escalate"。
7. goal.mode="home_farm"（家园种田）时不要改去砍树。人在家园优先 home_farm_maintain，背包有 dug_* 再接 home_transplant。人在沙盒且没有贴脸敌怪、带着铲子、背包至少 2 格空位时派 sandbox_farm_forage，顺路挖树枝/草/浆果苗，并优先捡牛群附近的便便。未发酵的催长剂起子（soil_amender / fresh / stale / fermented）禁止存进永鲜仓库。种田目标下种子和农具不许当垃圾清掉。

宏签名（场景不对就先 travel，禁止直接派错场景的宏）：
- travel: {"dest":"sandbox"|"home"}。在家园要执行沙盒宏，第 1 步必须是 travel({"dest":"sandbox"})。在沙盒要回仓，第 1 步必须是 travel({"dest":"home"})。
- home_pitstop: {"deposit_logs":true,"clear_junk":true,"rest":true}。仅 scene="home"。会顺手把背包里意外出现的木板入库，但绝不自动压板。
- explore_and_replenish: {"mode":"replenish"|"forest","focus":["cutgrass","twigs","flint"],"max_steps":8}。仅 scene="sandbox"。
- harvest_forest: {"target_logs":40,"dig_stumps":true,"sweep":true,"max_trees":8}。仅 scene="sandbox"。仓库空位充足（warehouse_free_slots ≥ 4 或读不到）时尽量派 target_logs=60~80、max_trees=12~16，满包（bag_free_slots≤2）再回城，少跑低效往返；仓库只剩 1~3 格才按小批量派。target_logs 必须大于随身已带原木数，否则宏会在循环头立刻 BATCH_REACHED 空转。
- goto_landmark: {"xy":{"x":0,"z":0},"sweep":true}。仅 scene="sandbox"。
- craft_gear: {"items":["axe"|"torch"|"shovel"|"spear"|"armorwood"|"pickaxe"]}。家园和沙盒都可以，背包原料够才造。
- mine_boulders: {"target_gold":4,"target_rocks":6,"max_rocks":6,"prefer_gold":true}。仅 scene="sandbox"。缺鹤嘴锄会自动造；视野没矿会自己探路找矿区。
- build_science: {"building":"researchlab"}。仅 scene="home"。
- compress_logs: {"max_boards":10}。人工预留项，模型永不主动派：只有 user 消息明确点名要压少量木板（例如仓库升级只差 boards×3）时才允许调用。wood_10k、仓库快满、砍树回城都禁止自行压板；木板绝不背着下沙盒。
- upgrade_warehouse: {}。仅 scene="home"。靠近仓库/家园之门时点升级仓库或家园升星；仓库容量没涨就不算成功。
- home_farm_maintain: {}。仅 scene="home"。除草、逐株照料对话、施肥浇水、收获普通株和巨型株、采收移植菜，收获后立即入库避免腐烂。
- home_transplant: {}。仅 scene="home"。栽种 dug_*，便便桶优先给草丛和浆果丛施肥，树枝苗不施肥。
- sandbox_farm_forage: {}。仅 scene="sandbox"。贴脸无敌、有铲子、背包至少 2 格空位时，顺路捡牛群附近便便并挖树枝/草/浆果苗。

科技先行（goal.require_science 为真且 memory.science_machine_built 为假）：
第一优先级是攒齐造科学机器的材料（金块至少 1，建议 4；石头至少 4，建议 6）。在沙盒派 mine_boulders 挖金矿/石矿；凑齐后回城 build_science({"building":"researchlab"}) 落地科学机器，不要重复造第二台。
科学机器落成后（或 goal.mode="fill_warehouse" 不需要科技时），专注砍树入库，直到 warehouse_free_slots 变成 0 且 warehouse_log_partial 变成 false 才算塞满；仓库只剩几格时别再往仓里塞杂物。"""


def _api_key():
    """依次查 OPENCODE_GO_KEY、JEV_KEY。都空就返回空串，调用方走降级。"""
    for name in ("OPENCODE_GO_KEY", "JEV_KEY"):
        val = os.environ.get(name)
        if val and str(val).strip():
            return str(val).strip()
    return ""


def _num(value, default=None):
    if isinstance(value, bool) or value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _goal(hippocampus):
    raw = getattr(hippocampus, "goal", None) if hippocampus is not None else None
    return raw if isinstance(raw, dict) else {}


def _carried(obs, prefab):
    try:
        return int(waterline.carried_count(obs, prefab))
    except Exception:
        return 0


def _has_any(obs, names):
    return any(_carried(obs, name) > 0 for name in names)


_TORCH_SLOT_KINDS = ("hand", "head", "body")
_BAG_EQUIP = 3


def _equipped_prefab(obs):
    """手上那件的 prefab。equipped 可能是字符串，也可能是带 prefab 的对象。"""
    if not isinstance(obs, dict):
        return ""
    eq = obs.get("equipped")
    if isinstance(eq, str):
        return eq
    if isinstance(eq, dict):
        return str(eq.get("prefab") or eq.get("name") or "")
    return ""


def _worn_row(it):
    """inventory_items 里这条是不是装备栏那件（真机 bag_type=3，mock 可能给 kind）。"""
    if it.get("kind") in _TORCH_SLOT_KINDS:
        return True
    try:
        return int(it.get("bag_type")) == _BAG_EQUIP
    except (TypeError, ValueError):
        return False


def _carried_torch_count(obs):
    """随身火把总数：背包明细 + 手持，同一根不算两次。

    真机全量读会把装备栏并进 inventory，装备栏那行也在 inventory_items 里
    （bag_type=3），不能再额外加一次 equipped。没有明细时才只认汇总。
    """
    if not isinstance(obs, dict):
        return 0
    hand = 1 if _equipped_prefab(obs) == "torch" else 0
    bag = 0
    worn = 0
    detailed = False
    for it in obs.get("inventory_items") or []:
        if not isinstance(it, dict) or str(it.get("prefab") or "") != "torch":
            continue
        detailed = True
        if _worn_row(it):
            worn += 1
            continue
        bag += 1
    if detailed:
        # 装备栏那行就是手上举着的那根；有行就不再拿 equipped 重复加。
        return bag + (worn if worn else hand)
    return max(_carried(obs, "torch"), hand)


def _free_slots(obs):
    if not isinstance(obs, dict):
        return None
    for key in ("bag_free_slots", "free_slots"):
        if obs.get(key) is None:
            continue
        val = _num(obs.get(key))
        if val is None:
            continue
        return int(val)
    return None


def _scene(obs):
    if not isinstance(obs, dict):
        return ""
    return str(obs.get("scene_kind") or obs.get("scene") or "")


def _home_level(obs):
    if not isinstance(obs, dict):
        return None
    return _num(obs.get("home_level"))


def _can_rest_home(obs):
    level = _home_level(obs)
    if level is None:
        return True
    return level <= 5


def _low_vitals(obs):
    if not isinstance(obs, dict):
        return False
    for name, floor in _VITALS:
        val = obs.get(name)
        if val is None and name == "hp":
            val = obs.get("health")
        val = _num(val)
        if val is None:
            continue
        if val < floor:
            return True
    return False


def _axe_dur(obs):
    if not isinstance(obs, dict):
        return None
    eq = obs.get("equipped")
    pref = None
    if isinstance(eq, str):
        pref = eq
    elif isinstance(eq, dict):
        pref = eq.get("prefab") or eq.get("name")
        if pref in _AXES:
            for key in ("dur", "durability", "left", "useLeft", "uses"):
                if eq.get(key) is not None:
                    return _num(eq.get(key))
    if pref in _AXES and obs.get("equipped_dur") is not None:
        return _num(obs.get("equipped_dur"))
    if obs.get("axe_dur") is not None:
        return _num(obs.get("axe_dur"))
    td = obs.get("tool_dur")
    if isinstance(td, dict):
        for name in _AXES:
            if td.get(name) is not None:
                return _num(td.get(name))
    return None


def _high_dur_axe(obs):
    if _carried(obs, "goldenaxe") > 0:
        return True
    dur = _axe_dur(obs)
    return dur is not None and dur >= _HIGH_AXE_DUR


def _tree_count(obs):
    if not isinstance(obs, dict):
        return 0
    n = 0
    summary = obs.get("nearby_summary")
    if isinstance(summary, dict):
        trees = summary.get("trees")
        if isinstance(trees, dict):
            n = max(n, _as_int(trees.get("count"), 0))
        elif isinstance(trees, (int, float)) and not isinstance(trees, bool):
            n = max(n, int(trees))
    rows = obs.get("choppable_trees")
    if isinstance(rows, list):
        n = max(n, len(rows))
    return n


def _pos(obs):
    if not isinstance(obs, dict):
        return None
    pos = obs.get("position")
    if pos is None:
        pos = obs.get("pos")
    return pos


def _field(obj, *names):
    if obj is None:
        return None
    if isinstance(obj, dict):
        for name in names:
            if obj.get(name) not in (None, ""):
                return obj.get(name)
        return None
    for name in names:
        val = getattr(obj, name, None)
        if val not in (None, ""):
            return val
    return None


def _stop_reason(last):
    val = _field(last, "stop_reason", "stop", "code")
    return str(val or "")


def _tool_name(last):
    val = _field(last, "tool", "kind")
    return str(val or "")


def _delta(last):
    raw = _field(last, "delta")
    return raw if isinstance(raw, dict) else {}


def _fruitless_waterline(last):
    """刚补完仍是 WATERLINE_LOW，且结果里看不到正增量，就算无果。"""
    if _stop_reason(last) != "WATERLINE_LOW":
        return False
    tool = _tool_name(last)
    if tool and tool != "explore_and_replenish":
        return False
    delta = _delta(last)
    swept = delta.get("swept")
    if isinstance(swept, dict):
        for val in swept.values():
            if _as_int(val, 0) > 0:
                return False
    for key in ("cutgrass", "twigs", "flint", "log"):
        if _as_int(delta.get(key), 0) > 0:
            return False
    return True


def _goto_blocked(last):
    return _tool_name(last) == "goto_landmark" and _stop_reason(last) == "BLOCKED"


def _harvest_blocked(last):
    if _tool_name(last) != "harvest_forest":
        return False
    reason = _stop_reason(last)
    return reason == "BLOCKED" or (reason == "NO_TARGET" and _field(last, "ok") is False)


def _pitstop_done(last):
    """上一宏是不是「已经整备过一轮」的 home_pitstop。

    ok=True 说明整备跑完（存原木/清杂物/休息都做过）；NO_TARGET 说明清杂物时
    背包里没有可存的非必需杂物（剩下的全是受保护装备和核心料）。
    两种都算整备过一次，不该再派一次 home_pitstop。
    """
    if _tool_name(last) != "home_pitstop":
        return False
    if _field(last, "ok") is True:
        return True
    return _stop_reason(last) in ("NO_TARGET", "DONE")


def _step(tool, args=None):
    return {"tool": tool, "args": dict(args or {})}


def _pack(thought, status, plan):
    status = str(status or "continue").strip().lower()
    if status not in _STATUSES:
        status = "continue"
    clean = []
    for step in plan or []:
        if not isinstance(step, dict):
            continue
        tool = str(step.get("tool") or "").strip()
        if tool not in MACRO_NAMES:
            continue
        args = step.get("args")
        if not isinstance(args, dict):
            args = {}
        else:
            args = dict(args)
        if tool == "craft_gear" and isinstance(args.get("items"), str):
            args["items"] = [args["items"]]
        clean.append({"tool": tool, "args": args})
        if len(clean) >= 3:
            break
    return {
        "thought": str(thought or "")[:240],
        "status": status,
        "plan": clean,
    }


def _goal_mode(hippocampus):
    goal = _goal(hippocampus)
    return str(goal.get("mode") or "logs")


def _require_science(hippocampus):
    """科技先行：显式 require_science，或 mode=tech_and_fill_warehouse。"""
    goal = _goal(hippocampus)
    if goal.get("require_science"):
        return True
    return _goal_mode(hippocampus) == "tech_and_fill_warehouse"


def _science_built(hippocampus):
    return bool(getattr(hippocampus, "science_machine_built", False))


def _partial_endgame_goal(hippocampus):
    """满仓但残组没补满：只差最后一趟原木的收尾阶段。

    判据只看海马体的仓库快照：满仓模式 + 0 空格 + 还有不满 20 的残组原木。
    科技先行必须先把科学机器造出来，否则不算收尾。
    """
    if _goal_mode(hippocampus) not in _FILL_MODES:
        return False
    goal = _goal(hippocampus)
    if _as_int(goal.get("warehouse_free_slots"), -1) != 0:
        return False
    if goal.get("warehouse_log_partial") is not True:
        return False
    if _require_science(hippocampus) and not _science_built(hippocampus):
        return False
    return True


def _partial_endgame(obs, hippocampus):
    """残组收尾并且人还活着、场景可行动：这时候绝不能升级退出。"""
    if not _partial_endgame_goal(hippocampus):
        return False
    if not isinstance(obs, dict):
        return False
    if _scene(obs) not in ("home", "sandbox"):
        return False
    hp = _num(obs.get("hp") if obs.get("hp") is not None else obs.get("health"))
    return hp is None or hp > 0


def _partial_endgame_guard(obs, hippocampus, got):
    """代码级防呆：残组收尾阶段把 LLM 的 escalate 改回兜底继续砍。

    模型的系统提示词可能没被遵守，这里不依赖它听话：只要仓库是 60/60 但
    还有残组原木可叠，升级退出一定错。改走 fallback，下一轮自然补满残组。
    """
    if not isinstance(got, dict) or str(got.get("status") or "") != "escalate":
        return got
    if not _partial_endgame(obs, hippocampus):
        return got
    plan = fallback_plan(obs, hippocampus)
    note = "满仓残组收尾禁止升级，改由兜底继续补满残组"
    if str(plan.get("status") or "") == "escalate":
        # 兜底也认不出场景时至少别卡在家园：带着标签进沙盒砍最后一趟。
        plan = _pack(note, "continue", [_step("travel", {"dest": "sandbox"})])
    else:
        plan["thought"] = ("%s：%s" % (note, plan.get("thought") or ""))[:240]
    plan["source"] = "fallback"
    return plan


def _goal_target(hippocampus, key, default):
    goal = _goal(hippocampus)
    try:
        val = goal.get(key)
        return int(default if val is None else val)
    except (TypeError, ValueError):
        return default


def _house_count(obs, prefab):
    """家园仓库存量。没读到仓库就是 0（只用于判料，不当本轮进度）。"""
    house = obs.get("warehouse") if isinstance(obs, dict) else None
    if not isinstance(house, dict):
        return 0
    val = _num(house.get(prefab), 0)
    return max(0, int(val or 0))


def _total_count(obs, prefab):
    """随身 + 仓库。家园实机造建筑会自动从仓库扣料。"""
    return _carried(obs, prefab) + _house_count(obs, prefab)


def _has_pickaxe(obs):
    return _has_any(obs, ("pickaxe", "goldenpickaxe"))


def _pickaxe_mats(obs):
    return _carried(obs, "twigs") >= 2 and _carried(obs, "flint") >= 2


def _need_logs(hippocampus):
    goal = _goal(hippocampus)
    if _partial_endgame_goal(hippocampus):
        # 仓满残组收尾：只砍最后一趟，target_logs 的剩余量是参考估数不是缺口。
        return _ENDGAME_TRIP_LOGS
    target = _as_int(goal.get("target_logs"), 0)
    deposited = _as_int(goal.get("deposited_logs"), 0)
    batch = _as_int(goal.get("batch_logs"), 0)
    remaining = max(0, target - deposited) if target > 0 else 0
    if batch > 0 and remaining > 0:
        return min(batch, remaining)
    if remaining > 0:
        return remaining
    if batch > 0:
        return batch
    return 8


def _fill_trip_big(hippocampus):
    """这一趟要不要按满包批量派（80 原木 / 16 棵树）。

    只在满仓/科技满仓/wood_10k 的正常推进段放大：残组收尾仍是一趟 20；
    仓库空位读不到按充足算，读到 1~3 格则不放大，别砍没处放的木头。
    """
    if _goal_mode(hippocampus) not in _BIG_TRIP_MODES:
        return False
    if _partial_endgame_goal(hippocampus):
        return False
    raw = _goal(hippocampus).get("warehouse_free_slots")
    if raw is None:
        return True
    return _as_int(raw, -1) < 0 or _as_int(raw, -1) >= _FILL_TRIP_MIN_FREE


def _harvest_step(hippocampus):
    # 单趟派单：满仓模式仓空充足时至少按 80 根 / 16 棵派，靠满包自然回城。
    # 只往上抬、不压低 _need_logs 的原值：目标一旦低于随身已带原木，
    # harvest_forest 会在循环头立刻 BATCH_REACHED，皮层原地派单空转。
    target_logs = _need_logs(hippocampus)
    max_trees = _ENDGAME_TRIP_TREES
    if _fill_trip_big(hippocampus):
        target_logs = max(target_logs, _FILL_TRIP_LOGS)
        max_trees = _FILL_TRIP_TREES
    return _step("harvest_forest", {
        "target_logs": target_logs,
        "dig_stumps": True,
        "sweep": True,
        "max_trees": max_trees,
    })


def _warehouse_log(obs):
    """家园仓库存量。没读到仓库就是 0，不拿它当本轮进度。"""
    house = obs.get("warehouse") if isinstance(obs, dict) else None
    if not isinstance(house, dict):
        return 0
    val = _num(house.get("log"), 0)
    return max(0, int(val or 0))


def _body_armor_prefab(obs):
    """身上穿着的护甲 prefab。真机在 body_armor，旧快照从 equipped_items 兜底。"""
    if not isinstance(obs, dict):
        return ""
    body = obs.get("body_armor")
    if isinstance(body, dict):
        return str(body.get("prefab") or body.get("name") or "")
    if isinstance(body, str):
        return body
    for it in obs.get("equipped_items") or []:
        if not isinstance(it, dict):
            continue
        try:
            slot = int(it.get("equip_slot"))
        except (TypeError, ValueError):
            continue
        if slot == 2:
            return str(it.get("prefab") or it.get("name") or "")
    return ""


def _deposited_logs(hippocampus):
    """海马体记过的本轮已入库原木数。没有记忆就是 0。"""
    return max(0, _as_int(_goal(hippocampus).get("deposited_logs"), 0))


def _home_fight_gear(obs, hippocampus=None):
    """家园出门前要补的防身装备。按需，最多同时补矛和甲两件。

    长矛：twigs>=2 + cutgrass>=3 + flint>=1（草×3 自动合草绳）。
    木甲：combat.needs_armor_replenish(obs)（身上没穿，或穿着但背包没有 1 件备份）
         且 cutgrass>=6、carried_log + warehouse_log >= 8 才补。
          真机身上那件被打碎会自动换上背包备份，所以只看件数凑「1 穿 + 1 备」，
          不看耐久、也不提前换残甲。
    刚回城还没展开仓库（warehouse=None）时存量未知：只要海马体明确记过
    已入库 >=8 根原木，就按「仓里有料」处理，别让懒加载的 None 把木甲漏掉，
    穿着空身体裸奔进第 5 天沙盒。
    """
    need = []
    if (_carried(obs, "spear") <= 0
            and _carried(obs, "twigs") >= 2
            and _carried(obs, "cutgrass") >= 3
            and _carried(obs, "flint") >= 1):
        need.append("spear")
    logs = _carried(obs, "log")
    house = obs.get("warehouse") if isinstance(obs, dict) else None
    if isinstance(house, dict):
        logs += _warehouse_log(obs)
    elif _deposited_logs(hippocampus) >= 8:
        logs = max(logs, 8)
    if (combat.needs_armor_replenish(obs)
            and _carried(obs, "cutgrass") >= 6
            and logs >= 8):
        need.append("armorwood")
    return need


def _should_bank(obs, hippocampus):
    free = _free_slots(obs)
    carried = _carried(obs, "log")
    goal = _goal(hippocampus)
    batch = _as_int(goal.get("batch_logs"), 0)
    target = _as_int(goal.get("target_logs"), 0)
    deposited = _as_int(goal.get("deposited_logs"), 0)
    if _partial_endgame_goal(hippocampus) and carried > 0:
        # 满仓残组收尾：身上有原木就先回去补残组，别在沙盒继续空砍。
        return True
    if (_goal_mode(hippocampus) == "wood_10k"
            and _science_built(hippocampus)
            and _body_armor_prefab(obs) != "armorwood"
            and _carried(obs, "armorwood") <= 0
            and _carried(obs, "cutgrass") >= 6
            and carried >= 20):
        # wood_10k 无甲早回城护栏：科学机器已就绪、草够造甲、身上已有一组
        # 原木却还没木甲时，先回家入库并补甲，别为凑满 80 根在沙盒裸奔硬扛。
        return True
    if free is not None and free <= 2:
        return True
    if batch > 0 and carried >= batch:
        return True
    if target > 0 and carried > 0 and deposited + carried >= target:
        return True
    return False


def fallback_plan(obs, hippocampus, last_result=None):
    """0 斧残局也能进沙盒。不是 v1 那套补丁状态机，只按当前局面选下一步。"""
    try:
        return _fallback(obs if isinstance(obs, dict) else {}, hippocampus, last_result)
    except Exception:
        return _pack("降级规划失败，先停手", "escalate", [])


def _fallback(obs, hippocampus, last_result):
    if hippocampus is not None and hasattr(hippocampus, "goal_done"):
        try:
            if hippocampus.goal_done():
                return _pack("目标已达成", "done", [])
        except Exception:
            pass
    scene = _scene(obs)
    if scene == "home":
        return _home_plan(obs, hippocampus, last_result)
    if scene == "sandbox":
        return _sandbox_plan(obs, hippocampus, last_result)
    return _pack("场景不明，先停手等人看", "escalate", [])


def _tech_ready(obs):
    """科学机器的材料够不够：金块>=1、石头>=4、原木>=4（背包 + 仓库）。"""
    return (_total_count(obs, "goldnugget") >= 1
            and _total_count(obs, "rocks") >= 4
            and _total_count(obs, "log") >= 4)


def _home_tech_plan(obs, hippocampus):
    """科技先行的家园阶段：材料齐了就落地科学机器，缺镐先补镐再进沙盒。"""
    if not _require_science(hippocampus) or _science_built(hippocampus):
        return None
    if _tech_ready(obs):
        return _pack("材料齐了，家园落地科学机器", "continue", [
            _step("build_science", {"building": "researchlab"}),
        ])
    if not _has_pickaxe(obs) and _pickaxe_mats(obs):
        return _pack("缺鹤嘴锄，家园先造镐再进沙盒挖矿", "continue", [
            _step("craft_gear", {"items": ["pickaxe"]}),
            _step("travel", {"dest": "sandbox"}),
        ])
    return None


def _field_plan(obs, hippocampus):
    """科技先行的沙盒阶段：先挖金矿/石矿，凑够材料就回城造科学机器。

    返回 None 表示这一轮不归科技管：交给原来的砍树入库主逻辑。
    bag 满且材料还不齐时也不硬挖，落回 _should_bank 回城清包再出来。
    """
    if not _require_science(hippocampus) or _science_built(hippocampus):
        return None
    target_gold = _goal_target(hippocampus, "target_gold", 4)
    target_rocks = _goal_target(hippocampus, "target_rocks", 6)
    gold = _total_count(obs, "goldnugget")
    rocks = _total_count(obs, "rocks")
    free = _free_slots(obs)
    bag_full = free is not None and free <= 2
    mats_ok = gold >= 1 and rocks >= 4
    if mats_ok and _total_count(obs, "log") < 4:
        # 金石够了但差造机器那 4 根原木：先砍树凑够，别空手回城再被打回来。
        return None
    if mats_ok and (bag_full or (gold >= target_gold and rocks >= target_rocks)):
        return _pack("金块石头够了，回城造科学机器", "continue", [
            _step("travel", {"dest": "home"}),
            _step("build_science", {"building": "researchlab"}),
        ])
    if bag_full:
        return None
    if not _has_pickaxe(obs):
        if _pickaxe_mats(obs):
            return _pack("没有鹤嘴锄，先造镐再挖矿", "continue", [
                _step("craft_gear", {"items": ["pickaxe"]}),
            ])
        # 树枝/燧石不够造镐：交给下面原有的补货/砍树路径凑齐原料。
        return None
    return _pack("先挖金矿/石矿，攒科学机器材料", "continue", [
        _step("mine_boulders", {
            "target_gold": target_gold,
            "target_rocks": target_rocks,
        }),
    ])


_HOME_GROUND_TORCH_PREFABS = ("torch", "swap_torch")
_HOME_GROUND_TORCH_RADIUS = 20.0


def _has_home_ground_torch(obs):
    """家园列表里 20 格内有没有能捡的火把。没写 dist 的也算（人就站在家园里）。"""
    if not isinstance(obs, dict):
        return False
    for unit in obs.get("nearby") or []:
        if not isinstance(unit, dict):
            continue
        pref = str(unit.get("prefab") or "").strip().lower()
        if pref not in _HOME_GROUND_TORCH_PREFABS:
            continue
        dist = unit.get("dist")
        if dist is None:
            return True
        try:
            if float(dist) <= _HOME_GROUND_TORCH_RADIUS:
                return True
        except (TypeError, ValueError):
            return True
    return False


def _ground_torch_pitstop(obs, last_result):
    """出门前先捡地上免费火把。刚整备过就不再派，避免死循环。"""
    if _pitstop_done(last_result):
        return None
    if waterline.carried_count(obs, "torch") >= 2:
        return None
    free = _free_slots(obs)
    if free is not None and free < 3:
        return None
    if not _has_home_ground_torch(obs):
        return None
    return _pack("家园地面有免费火把，先捡满 2 根再出门", "continue", [
        _step("home_pitstop"),
    ])


def _carrying_dug(obs):
    if not isinstance(obs, dict):
        return False
    inv = obs.get("inventory") if isinstance(obs.get("inventory"), dict) else {}
    for key, val in inv.items():
        if str(key).startswith("dug_") and _as_int(val, 0) > 0:
            return True
    return False


def _home_farm_plan(obs, hippocampus, last_result):
    """种田目标的家园降级。其它目标不会进这里。"""
    if _can_rest_home(obs) and _low_vitals(obs) and not _pitstop_done(last_result):
        return _pack("三维偏低，家园先回满再种田", "continue", [_step("home_pitstop")])
    farm_state = getattr(hippocampus, "farm_state", None) if hippocampus is not None else None
    try:
        actions = farming.evaluate_home_farm(obs, farm_state)
    except Exception:
        actions = []
    ops = [row.get("op") for row in actions if isinstance(row, dict)]
    steps = []
    maintain_ops = {
        "clear_weeds", "tend_talk", "harvest_giant", "harvest_mature",
        "fertilize_soil", "water_soil", "fertilize_barren_transplants",
        "harvest_transplants", "plant_seeds", "deposit_harvest",
    }
    if any(op in maintain_ops for op in ops):
        steps.append(_step("home_farm_maintain"))
    if "plant_transplants" in ops or _carrying_dug(obs):
        steps.append(_step("home_transplant"))
    if steps:
        return _pack("家园农田需要照料", "continue", steps)
    return _pack("家园农田已照料，进沙盒顺路挖苗捡便便", "continue", [
        _step("travel", {"dest": "sandbox"}),
        _step("sandbox_farm_forage"),
    ])


def _sandbox_farm_plan(obs, hippocampus, last_result):
    """种田目标的沙盒降级。不顺路就回家看田，不改去砍树。"""
    try:
        actions = farming.evaluate_sandbox_farm_forage(obs)
    except Exception:
        actions = []
    if actions:
        return _pack("沙盒安全，顺路挖苗并捡牛群便便", "continue", [
            _step("sandbox_farm_forage"),
        ])
    if _tool_name(last_result) == "sandbox_farm_forage":
        return _pack("附近没有可挖的苗，先回家照料农田", "continue", [
            _step("travel", {"dest": "home"}),
            _step("home_farm_maintain"),
        ])
    return _pack("沙盒这会儿不适合顺路采集，先回家看田", "continue", [
        _step("travel", {"dest": "home"}),
        _step("home_farm_maintain"),
    ])


def _home_plan(obs, hippocampus=None, last_result=None):
    if _goal_mode(hippocampus) == "home_farm":
        return _home_farm_plan(obs, hippocampus, last_result)
    log = _carried(obs, "log")
    free = _free_slots(obs)
    partial_finish = _partial_endgame_goal(hippocampus)
    bag_stuck = free is not None and free < 6
    # 刚整备完、身上没有原木，free 还停在 4~5：说明剩下的全是受保护装备和核心料，
    # free_bag_slots 已经没杂物可清。这时再判 free<6 就是死循环（实机 wood_10k
    # 第 6~16 轮连卡 11 轮的形态）。free<=2 不放行：那是真塞死，必须再清一次。
    if (bag_stuck and free >= 3 and log == 0 and _pitstop_done(last_result)):
        bag_stuck = False
    wood10k = _goal_mode(hippocampus) == "wood_10k"
    # 木板绝不背着下沙盒：背包里意外有木板就先入库（home_pitstop 只存板，不压板）。
    if wood10k and _carried(obs, "boards") > 0:
        return _pack("身上还有木板，先入库再出门砍树", "continue", [
            _step("home_pitstop"),
        ])
    if log > 0 or (bag_stuck and not partial_finish) or (
            _can_rest_home(obs) and _low_vitals(obs)):
        why = "家园整备"
        if log > 0:
            why = "身上还有原木，先入库"
        elif bag_stuck:
            why = "背包空格不足，先清再出门"
        else:
            why = "三维偏低，家园先回满"
        return _pack(why, "continue", [_step("home_pitstop")])
    # wood_10k 只囤纯原木：仓库再满也绝不自动派 compress_logs。
    # 装不下就靠 upgrade_warehouse 升星扩容，继续出门砍原木。
    tech = _home_tech_plan(obs, hippocampus)
    if tech is not None:
        tools = [
            step.get("tool") for step in (tech.get("plan") or [])
            if isinstance(step, dict)
        ]
        # 科技计划里如果接着就要出门，先把地上免费火把捡了，别空着手进沙盒。
        # 只造机器、不出门的计划不拦。
        if "travel" in tools:
            pickup = _ground_torch_pitstop(obs, last_result)
            if pickup is not None:
                return pickup
        return tech
    # 决定出门之前：身上火把不足 2 根、地上又有免费的，先整备捡满。刚跑完不再派。
    pickup = _ground_torch_pitstop(obs, last_result)
    if pickup is not None:
        return pickup
    if (not _has_any(obs, _AXES)
            and _carried(obs, "twigs") >= 1 and _carried(obs, "flint") >= 1):
        return _pack("家园有料，造斧后进沙盒", "continue", [
            _step("craft_gear", {"items": ["axe"]}),
            _step("travel", {"dest": "sandbox"}),
        ])
    # 出门优先带满 2 根火把：不足 2 根且料够就现场补造。
    # 残组收尾（60/60 只差那组原木）例外：只要有 1 根就够走这一趟，不再补第 2 根，
    # 别把收尾时间花在家园补造上。
    torch_cnt = _carried_torch_count(obs)
    grass = _carried(obs, "cutgrass")
    twigs = _carried(obs, "twigs")
    if partial_finish:
        need = 1 if torch_cnt <= 0 and grass >= 2 and twigs >= 2 else 0
    elif torch_cnt < 2 and grass >= 2 and twigs >= 2:
        need = min(2 - torch_cnt, grass // 2, twigs // 2)
    else:
        need = 0
    if need > 0:
        return _pack("家园有料，补满 2 根火把后进沙盒", "continue", [
            _step("craft_gear", {"items": ["torch"] * need}),
            _step("travel", {"dest": "sandbox"}),
        ])
    if partial_finish:
        # 60/60 但残组没满：唯一缺口就是那组原木。别在家园整备/补甲空转，
        # 直接进沙盒砍一趟（target_logs=20）再回来补满残组。
        return _pack("满仓只差残组收尾，进沙盒砍最后一趟原木补满残组", "continue", [
            _step("travel", {"dest": "sandbox"}),
            _harvest_step(hippocampus),
        ])
    # 出门前备防身：有斧缺矛就补矛、缺甲就补甲；0 斧残局只补不耗燧石的木甲。
    if torch_cnt > 0:
        need = _home_fight_gear(obs, hippocampus)
        if not _has_any(obs, _AXES):
            # 0 斧残局出门补燧石前同样先造木甲（不耗燧石），避免裸奔撞猎犬。
            need = [item for item in need if item == "armorwood"]
        if need:
            return _pack("出门前备齐长矛+木甲（1 穿 + 1 备）", "continue", [
                _step("craft_gear", {"items": need}),
                _step("travel", {"dest": "sandbox"}),
            ])
    return _pack("0 斧残局也进沙盒，开新图补料", "continue", [
        _step("travel", {"dest": "sandbox"}),
    ])


def _sandbox_plan(obs, hippocampus, last_result):
    if _goal_mode(hippocampus) == "home_farm":
        return _sandbox_farm_plan(obs, hippocampus, last_result)
    tech = _field_plan(obs, hippocampus)
    if tech is not None:
        return tech
    if _should_bank(obs, hippocampus):
        return _pack("这批原木够了，回仓入库", "continue", [
            _step("travel", {"dest": "home"}),
            _step("home_pitstop"),
        ])
    twigs = _carried(obs, "twigs")
    flint = _carried(obs, "flint")
    grass = _carried(obs, "cutgrass")
    has_axe = _has_any(obs, _AXES)
    if not has_axe and twigs >= 1 and flint >= 1:
        return _pack("没有斧，先造斧", "continue", [
            _step("craft_gear", {"items": ["axe"]}),
        ])
    if not _has_any(obs, ("torch",)) and grass >= 2 and twigs >= 2:
        return _pack("没有火把，先造火把", "continue", [
            _step("craft_gear", {"items": ["torch"]}),
        ])
    if (not _has_any(obs, _SHOVELS) and has_axe and twigs >= 2 and flint >= 2
            and (flint >= 4 or _high_dur_axe(obs))):
        return _pack("有闲余燧石树枝，顺手造铲子挖根", "continue", [
            _step("craft_gear", {"items": ["shovel"]}),
        ])
    try:
        lows = list(waterline.low_targets(obs) or [])
    except Exception:
        lows = []
    missing_axe = (not has_axe) and (twigs < 1 or flint < 1)
    fruitless = _fruitless_waterline(last_result)
    # Run #42 实机：草只差 1 根（9/10）、火把够用（2 根，或 1 根 + 草 ≥4）、
    # 斧头在手上、视野/海马体又有树可砍时，别为了补这一根草派专程漫游的
    # explore_and_replenish（真机曾为此 25 分钟一棵树没砍，一路逛进猎犬冢）。
    # 直接落到下面的 harvest_forest / goto_landmark：两者都带 sweep=True，
    # 砍树路上顺手就把草补了。其余补料条件保持原样，零回归。
    torch_cnt = _carried_torch_count(obs)
    torch_ok = torch_cnt >= 2 or (torch_cnt >= 1 and grass >= 4)
    grass_only = lows == ["cutgrass"]
    chop_ready = (_tree_count(obs) >= 1 or (
        _nearest_forest(hippocampus, _pos(obs)) is not None
        and not _goto_blocked(last_result)
    )) and not _harvest_blocked(last_result)
    grass_pass_through = (
        has_axe and not missing_axe and grass_only and torch_ok and chop_ready
    )
    flint_pass_through = (
        has_axe and not missing_axe and lows == ["flint"]
        and _high_dur_axe(obs) and chop_ready
    )
    if (missing_axe or (lows and not fruitless)) and not (grass_pass_through or flint_pass_through):
        focus = list(lows)
        if missing_axe:
            for name, have in (("flint", flint), ("twigs", twigs)):
                if have < 1 and name not in focus:
                    focus.append(name)
        return _pack("基础料紧缺，专程补货", "continue", [
            _step("explore_and_replenish", {
                "mode": "replenish",
                "focus": focus,
                "max_steps": 8,
            }),
        ])
    if _tree_count(obs) >= 1 and not _harvest_blocked(last_result):
        return _pack("视野有活树，砍树挖根", "continue", [_harvest_step(hippocampus)])
    nearest = _nearest_forest(hippocampus, _pos(obs))
    if nearest and not _goto_blocked(last_result) and not _harvest_blocked(last_result):
        return _pack("去已知最近树林再砍", "continue", [
            _step("goto_landmark", {
                "xy": {"x": nearest.get("x"), "z": nearest.get("z")},
                "sweep": True,
            }),
            _harvest_step(hippocampus),
        ])
    explore_args = {"mode": "forest", "max_steps": 8}
    if _harvest_blocked(last_result):
        # 刚砍树被隔海/障碍挡住：先强制走出 2 步（约 32 格）把对岸树甩出视野。
        explore_args["min_steps"] = 2
    return _pack("附近没树，出去找林子", "continue", [
        _step("explore_and_replenish", explore_args),
    ])


def _nearest_forest(hippocampus, pos):
    if hippocampus is None or not hasattr(hippocampus, "nearest_forest"):
        return None
    try:
        hit = hippocampus.nearest_forest(pos)
    except Exception:
        return None
    if not isinstance(hit, dict):
        return None
    if hit.get("x") is None or hit.get("z") is None:
        return None
    return hit


def _scrub(obj, depth=0):
    """递归丢掉视野原数组和任何像截图的字段。"""
    if depth > 6:
        return None
    if isinstance(obj, dict):
        out = {}
        for key, val in obj.items():
            name = str(key)
            if name in _DROP_KEYS or name.lower() in _DROP_KEYS:
                continue
            cleaned = _scrub(val, depth + 1)
            if cleaned is None and val is not None:
                continue
            out[name] = cleaned
        return out
    if isinstance(obj, (list, tuple)):
        if len(obj) > 8:
            return {"_len": len(obj)}
        return [_scrub(item, depth + 1) for item in obj]
    if isinstance(obj, str):
        low = obj.lower()
        if obj.startswith("data:image") or "base64," in low:
            return None
        if len(obj) > 240:
            return obj[:180]
        return obj
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        return obj
    if isinstance(obj, bool) or obj is None:
        return obj
    return str(obj)[:120]


def _manual_brief(obs):
    obs = obs if isinstance(obs, dict) else {}
    bag = {}
    for pref in ("cutgrass", "twigs", "flint", "log", "axe", "goldenaxe",
                 "torch", "shovel", "goldenshovel", "pickaxe",
                 "rocks", "goldnugget",
                 "spear", "armorwood", "armorgrass"):
        n = _carried(obs, pref)
        if n:
            bag[pref] = n
    clock = obs.get("clock") if isinstance(obs.get("clock"), dict) else None
    return {
        "scene": _scene(obs),
        "hp": obs.get("hp", obs.get("health")),
        "hunger": obs.get("hunger"),
        "sanity": obs.get("sanity"),
        "pos": _pos(obs),
        "phase": None if clock is None else clock.get("phase"),
        "clock": None if clock is None else {
            "phase": clock.get("phase"),
            "pointer_deg": clock.get("pointer_deg"),
            "deg_to_night": clock.get("deg_to_night"),
            "est_secs_to_night": clock.get("est_secs_to_night"),
        },
        "free_slots": _free_slots(obs),
        "home_level": obs.get("home_level"),
        "bag": bag,
        "body_armor": _body_armor_prefab(obs) or None,
        "low": list(obs.get("low_prefabs") or []),
        "waterline": obs.get("waterline") or "",
    }


def _obs_brief(obs, sensory):
    brief = None
    if sensory is not None and hasattr(sensory, "brief_for_cortex"):
        try:
            brief = sensory.brief_for_cortex(obs)
        except Exception:
            brief = None
    if not isinstance(brief, dict):
        brief = _manual_brief(obs)
    return _scrub(brief)


def _mem_brief(hippocampus, obs):
    if hippocampus is None or not hasattr(hippocampus, "brief_for_cortex"):
        return {}
    try:
        brief = hippocampus.brief_for_cortex(_pos(obs))
    except Exception:
        return {}
    if not isinstance(brief, dict):
        return {}
    return _scrub(brief)


def _compact_last(last):
    if last is None:
        return None
    summary = _field(last, "summary", "reason")
    return {
        "tool": _tool_name(last) or None,
        "stop": _stop_reason(last) or None,
        "ok": _field(last, "ok"),
        "summary": str(summary or "")[:120],
    }


def _user_payload(obs, hippocampus, sensory, last_result):
    audit = False
    if hippocampus is not None and hasattr(hippocampus, "needs_waterline_audit"):
        try:
            audit = bool(hippocampus.needs_waterline_audit())
        except Exception:
            audit = False
    return {
        "obs": _obs_brief(obs, sensory),
        "memory": _mem_brief(hippocampus, obs),
        "last": _compact_last(last_result),
        "audit_due": audit,
    }


def _extract_json(text):
    raw = str(text or "").strip()
    if not raw:
        return None
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.S)
    if fence:
        raw = fence.group(1).strip()
    try:
        got = json.loads(raw)
    except Exception:
        got = None
    if isinstance(got, dict):
        return got
    start = raw.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(raw)):
        ch = raw[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    got = json.loads(raw[start:i + 1])
                except Exception:
                    return None
                return got if isinstance(got, dict) else None
    return None


def _assistant_text(body):
    if isinstance(body, dict):
        choices = body.get("choices")
        if isinstance(choices, list) and choices:
            msg = choices[0] if isinstance(choices[0], dict) else {}
            message = msg.get("message") if isinstance(msg.get("message"), dict) else {}
            content = message.get("content")
            if content is None:
                content = msg.get("text")
            if isinstance(content, list):
                bits = []
                for part in content:
                    if isinstance(part, dict):
                        bits.append(str(part.get("text") or ""))
                    else:
                        bits.append(str(part))
                return "".join(bits)
            if content is not None:
                return str(content)
        if body.get("content") is not None:
            return str(body.get("content"))
        return json.dumps(body, ensure_ascii=False)
    return str(body or "")


def _rejects_reasoning(status, text):
    if int(status or 0) != 400:
        return False
    blob = str(text or "").lower()
    return "reasoning_effort" in blob or "reasoning effort" in blob


def _normalize_http(got):
    if isinstance(got, tuple) and len(got) >= 2:
        return int(got[0]), got[1]
    if isinstance(got, dict):
        status = int(got.get("status") or got.get("code") or 200)
        text = got.get("text", got.get("body", got.get("content", "")))
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False)
        return status, text
    if isinstance(got, str):
        return 200, got
    raise RuntimeError("post_fn 返回值无法识别")


def _urllib_post(url, payload, headers, timeout):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200) or 200
            text = resp.read().decode("utf-8", "replace")
            return int(status), text
    except urllib.error.HTTPError as exc:
        try:
            text = exc.read().decode("utf-8", "replace")
        except Exception:
            text = str(exc)
        return int(exc.code or 0), text


def _session_id(given):
    """未传则读 OPENCODE_GO_SESSION；仍空就生成实例级稳定 ID。"""
    if given:
        text = str(given).strip()
        if text:
            return text
    env = os.environ.get("OPENCODE_GO_SESSION")
    if env and str(env).strip():
        return str(env).strip()
    return "ds-v2-" + uuid.uuid4().hex[:16]


class Cortex(object):
    def __init__(self, api_key=None, url=None, model=None, reasoning_effort=None,
                 timeout=None, post_fn=None, offline=False, session_id=None):
        if api_key is None:
            api_key = _api_key()
        self.api_key = str(api_key or "")
        self.url = url or DEFAULT_URL
        self.model = model or DEFAULT_MODEL
        self.session_id = _session_id(session_id)
        if reasoning_effort is None:
            reasoning_effort = DEFAULT_REASONING
        self.reasoning_effort = reasoning_effort
        try:
            self.timeout = float(timeout if timeout is not None else DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            self.timeout = 25.0
        self.post_fn = post_fn
        self.offline = bool(offline)

    def think(self, obs, hippocampus, sensory=None, last_result=None):
        """返回 thought/status/plan/source。网络和解析失败都降级，不抛。"""
        try:
            return self._think(obs, hippocampus, sensory, last_result)
        except Exception:
            got = fallback_plan(obs, hippocampus, last_result)
            got["source"] = "fallback"
            return got

    def _think(self, obs, hippocampus, sensory, last_result):
        if hippocampus is not None and hasattr(hippocampus, "goal_done"):
            try:
                done = bool(hippocampus.goal_done())
            except Exception:
                done = False
            if done:
                got = _pack("目标已达成", "done", [])
                got["source"] = "fallback"
                return got
        if self._can_call():
            try:
                parsed = self._call_model(obs, hippocampus, sensory, last_result)
            except Exception:
                parsed = None
            if parsed is not None:
                parsed = _partial_endgame_guard(obs, hippocampus, parsed)
                parsed.setdefault("source", "opencode_go")
                return parsed
        got = fallback_plan(obs, hippocampus, last_result)
        got["source"] = "fallback"
        return got

    def decide(self, obs, hippocampus, sensory=None, last_result=None):
        """兼容别名：与 think 等价，方便调用方按「做决策」语义调用。"""
        return self.think(obs, hippocampus, sensory=sensory, last_result=last_result)

    def _can_call(self):
        if self.offline:
            return False
        if self.post_fn is not None:
            return True
        return bool(self.api_key)

    def _call_model(self, obs, hippocampus, sensory, last_result):
        if hippocampus is not None and hasattr(hippocampus, "add_stat"):
            hippocampus.add_stat("cortex_calls", 1)
        user = _user_payload(obs, hippocampus, sensory, last_result)
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(
                    user, ensure_ascii=False, separators=(",", ":"))},
            ],
            "temperature": 0.1,
            "max_tokens": 1024,
        }
        effort = str(self.reasoning_effort or "").strip()
        if effort and effort.lower() != "off":
            payload["reasoning_effort"] = effort
        status, text = self._post(payload)
        if status == 400 and "reasoning_effort" in payload and _rejects_reasoning(status, text):
            retry = dict(payload)
            retry.pop("reasoning_effort", None)
            status, text = self._post(retry)
        if int(status or 0) >= 400:
            raise RuntimeError("HTTP %s" % status)
        body = text
        try:
            decoded = json.loads(text) if isinstance(text, str) else text
        except Exception:
            decoded = text
        content = _assistant_text(decoded if decoded is not None else body)
        parsed = _extract_json(content)
        if not isinstance(parsed, dict):
            return None
        got = _pack(
            parsed.get("thought"),
            parsed.get("status"),
            parsed.get("plan"),
        )
        if got["plan"] or got["status"] in ("done", "escalate"):
            return got
        return None

    def _post(self, payload):
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "curl/8.7.1",
            "x-opencode-session": self.session_id,
        }
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        if self.post_fn is not None:
            return _normalize_http(self.post_fn(self.url, payload, headers, self.timeout))
        return _urllib_post(self.url, payload, headers, self.timeout)
