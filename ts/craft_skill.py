"""高层制作技能：搜索框 / 指南跳转 / 已验证安全分类兜底。

不把「页 × 子分类 × 格子」塞进 jev 的原子动作空间。
未验证坐标一律拒绝，绝不盲点。craft_slot_6（付费地皮）任何路径都拒绝。

道具确认后留在 craft；建筑确认后进入 placing，由放置键收尾。
"""
import argparse, json, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import actions as A

# 这些工位做出的是要放置的建筑，不是进背包的道具。
BUILDING_STATIONS = {"BUILD", "LIGHT", "SCIENCE", "DECOR", "PLANT"}

# 可覆盖的配方表。道具明确 False，避免仅凭工位猜错。
BUILDING_RECIPES = {
    "campfire": True,
    "firepit": True,
    "researchlab": True,
    "researchlab2": True,
    "researchlab3": True,
    "researchlab4": True,
    "flowerhat": False,
    "pickaxe": False,
    "axe": False,
}

SEARCH_KEYS = ("craft_search_tab", "craft_search_input", "craft_search_result_1")
GUIDE_KEYS = ("btn_guide", "guide_row1_go")


def is_building_recipe(recipe_name, recipe_meta=None):
    """建筑要进 placing；道具留在制作面板。显式表优先于工位。"""
    meta = recipe_meta or {}
    if isinstance(meta, dict) and "is_building" in meta:
        return bool(meta["is_building"])
    name = str(recipe_name or "").lower()
    if name in BUILDING_RECIPES:
        return bool(BUILDING_RECIPES[name])
    station = ""
    if isinstance(meta, dict):
        station = meta.get("station") or meta.get("recipeStation") or ""
    return str(station).upper() in BUILDING_STATIONS


def _status(coords, key):
    if coords is None:
        return "missing"
    if hasattr(coords, "status"):
        return coords.status(key)
    if isinstance(coords, dict):
        ent = coords.get(key)
        if not isinstance(ent, dict) or not (("xf" in ent) or ("x" in ent)):
            return "missing"
        return "ok" if ent.get("verified") else "unverified"
    if hasattr(coords, "verified"):
        return "ok" if coords.verified(key) else "unverified"
    return "missing"


def _bad_keys(coords, keys):
    bad = []
    for k in keys:
        st = _status(coords, k)
        if st != "ok":
            bad.append("%s(%s)" % (k, "未标定" if st == "missing" else "未验证"))
    return bad


class CraftSkill(object):
    def __init__(self, coords, run_action, confirm_tap_fn=None, text_input_fn=None, tap_fn=None,
                 step_sleep=None):
        self.coords = coords
        self.run_action = run_action
        self.confirm_tap_fn = confirm_tap_fn
        self.text_input_fn = text_input_fn or A.input_text
        self.tap_fn = tap_fn
        # None：真机分类切换默认 0.7s。单测传 0，或设了 DS_COORDS_NO_PROBE，就不睡。
        self.step_sleep = step_sleep

    def check_ready(self, strategy="search", recipe=None, tab_key=None, cat_key=None, slot_key=None):
        """所需坐标必须 verified。未验证一律拒绝，并给出原因。"""
        if strategy == "search":
            bad = _bad_keys(self.coords, SEARCH_KEYS)
            if bad:
                return False, "搜索坐标未验证，拒绝盲点: " + ",".join(bad)
            return True, None
        if strategy == "guide_jump":
            bad = _bad_keys(self.coords, GUIDE_KEYS)
            if bad:
                return False, "指南跳转坐标未验证，拒绝盲点: " + ",".join(bad)
            return True, None
        if strategy == "page":
            # 实测路径：配方 → 页签 → 配方行 → 建造。不需要子分类（火页/服饰页都是直出列表）
            keys = [k for k in (tab_key, slot_key) if k]
            if len(keys) < 2:
                return False, "页路径需要 tab + 配方行"
            bad = _bad_keys(self.coords, keys)
            if bad:
                return False, "页路径坐标未验证，拒绝盲点: " + ",".join(bad)
            return True, None
        if strategy == "category":
            if slot_key in A.FORBIDDEN_COORDS or slot_key == "craft_slot_6":
                return False, "craft_slot_6 永久拒绝（付费地皮入口）"
            keys = [k for k in (tab_key, cat_key, slot_key) if k]
            if len(keys) < 3:
                return False, "分类兜底需要已验证的 tab/cat/slot，缺键拒绝"
            bad = _bad_keys(self.coords, keys)
            if bad:
                return False, "分类坐标未验证，拒绝盲点: " + ",".join(bad)
            return True, None
        return False, "未知制作策略: %s" % strategy

    def _tap(self, key):
        if self.tap_fn:
            return self.tap_fn(key)
        x, y = self.coords.get(key)
        return A.tap(x, y)

    def _pause_category(self):
        """分类页签切过去要等渲染。离线单测设了 DS_COORDS_NO_PROBE 时不睡。"""
        if os.environ.get("DS_COORDS_NO_PROBE"):
            return
        delay = 0.7 if self.step_sleep is None else self.step_sleep
        try:
            delay = float(delay)
        except (TypeError, ValueError):
            delay = 0.7
        if delay > 0:
            time.sleep(delay)

    def _aborted(self, name, result, recipe_name, opened_craft):
        """run_action 明确失败就停，不再点后面的坐标。"""
        if not isinstance(result, dict) or result.get("ok", True):
            return None
        why = result.get("err") or result.get("reason") or ("%s 失败，已停止后续点击" % name)
        out = {"ok": False, "reason": why, "recipe": recipe_name, "failed_action": name}
        if opened_craft:
            out["next_panel"] = "craft"
        return out

    def _confirm(self):
        # 先走原有定位器（按颜色区分橄榄黄/灰 + 背景米色门槛）
        r = None
        if self.confirm_tap_fn is not None:
            try:
                r = self.confirm_tap_fn()
            except Exception as e:
                r = {"ok": False, "err": str(e)[:120]}
        if isinstance(r, dict) and r.get("ok") and r.get("state") not in ("disabled", "gray", "grey"):
            return True, None, r
        # 兜底：在详情面板区域按颜色找亮黄『建造』键（位置随材料行数浮动，不能写死）
        # 离线单测（DS_COORDS_NO_PROBE=1）里不做，否则会真去抓屏，把测试拖到十几秒
        if os.environ.get("DS_COORDS_NO_PROBE"):
            return False, "材料不足或未找到确认按钮", r
        try:
            import buttons as BTN
            import hud_locator as H
            img = H._screencap()
            hit = BTN.find_build_button(img)
            if hit:
                A.tap(hit[0], hit[1])
                return True, None, {"ok": True, "via": "find_build_button", "at": hit[:2]}
        except Exception as e:
            return False, "材料不足或未找到确认按钮", {"ok": False, "err": str(e)[:120]}
        if not isinstance(r, dict) or not r.get("ok") or r.get("state") in ("disabled", "gray", "grey"):
            return False, "材料不足或未找到确认按钮", r
        return True, None, r

    def _finish(self, recipe_name, is_building, confirm):
        # 显式 True 强制进放置；显式 False 仍让配方表把建筑捞回来（campfire 不能当道具做完就停）。
        building = bool(is_building) or is_building_recipe(recipe_name)
        return {
            "ok": True,
            "recipe": recipe_name,
            "next_panel": "placing" if building else "craft",
            "needs_place": bool(building),
            "confirm": confirm,
        }

    def execute(self, recipe_name, recipe_cn, strategy="search", is_building=False, dry_run=False,
                tab_key=None, cat_key=None, slot_key=None):
        ok, reason = self.check_ready(strategy, recipe_name, tab_key=tab_key, cat_key=cat_key, slot_key=slot_key)
        if not ok:
            return {"ok": False, "reason": reason, "recipe": recipe_name}

        if slot_key in A.FORBIDDEN_COORDS or slot_key == "craft_slot_6":
            return {"ok": False, "reason": "craft_slot_6 永久拒绝（付费地皮入口）", "recipe": recipe_name}

        text = recipe_cn or recipe_name
        if strategy == "search":
            plan = ["open_craft", "craft_search_tab", "craft_search_input", text, "craft_search_result_1", "confirm"]
        elif strategy == "guide_jump":
            plan = ["open_guide", "goto_guide_task", "confirm"]
        elif strategy == "page":
            plan = ["open_craft", tab_key, slot_key, "confirm"]
        else:
            plan = ["open_craft", tab_key, cat_key, slot_key, "confirm"]

        if dry_run:
            building = bool(is_building) or is_building_recipe(recipe_name)
            return {
                "ok": True, "dry_run": True, "recipe": recipe_name, "plan": plan,
                "next_panel": "placing" if building else "craft",
                "needs_place": bool(building),
            }

        opened_craft = False

        def run(name):
            nonlocal opened_craft
            r = self.run_action(name)
            err = self._aborted(name, r, recipe_name, opened_craft)
            if err:
                return err
            if name == "open_craft":
                opened_craft = True
            return None

        if strategy == "search":
            err = run("open_craft")
            if err:
                return err
            self._tap("craft_search_tab")
            self._tap("craft_search_input")
            self.text_input_fn(text)
            self._tap("craft_search_result_1")
        elif strategy == "guide_jump":
            err = run("open_guide")
            if err:
                return err
            err = run("goto_guide_task")
            if err:
                return err
        elif strategy == "page":
            err = run("open_craft")
            if err:
                return err
            self._tap(tab_key)
            time.sleep(0.8)
            self._tap(slot_key)
        else:
            err = run("open_craft")
            if err:
                return err
            for key in (tab_key, cat_key, slot_key):
                self._tap(key)
                self._pause_category()

        cok, why, confirm = self._confirm()
        if not cok:
            out = {"ok": False, "reason": why, "recipe": recipe_name, "confirm": confirm}
            # 面板已经打开，确认没点下去，调用方要知道人还停在制作面板
            if opened_craft:
                out["next_panel"] = "craft"
            return out
        return self._finish(recipe_name, is_building, confirm)


def _probe_search_live(coords, name):
    """坐标已验证时的安全探针：打开搜索，只读确认按钮，绝不按压。"""
    def run_action(act):
        spec = A.SPEC_BY_NAME.get(act) or {}
        keys = spec.get("keys") or []
        if not keys or not coords.verified(keys[0]):
            return {"ok": False, "err": "%s 坐标未验证" % act}
        A.tap(*coords.get(keys[0]))
        return {"ok": True, "action": act}

    def tap_fn(key):
        if not coords.verified(key):
            return {"ok": False, "err": "%s 未验证" % key}
        A.tap(*coords.get(key))
        return {"ok": True, "key": key}

    opened = run_action("open_craft")
    if not isinstance(opened, dict) or not opened.get("ok", True):
        return {"ok": False, "reason": (opened or {}).get("err") or "open_craft 失败",
                "clicked_confirm": False}
    tap_fn("craft_search_tab")
    tap_fn("craft_search_input")
    A.input_text(name)
    tap_fn("craft_search_result_1")
    confirm = {"found": False, "state": None}
    try:
        import hud_locator
        confirm = hud_locator.find_confirm()
    except Exception as e:
        confirm = {"found": False, "reason": "%s: %s" % (type(e).__name__, e)}
    return {
        "ok": bool(confirm.get("found")),
        "probe": name,
        "strategy": "search",
        "clicked_confirm": False,
        "next_panel": "craft",
        "confirm": confirm,
        "note": "只读确认按钮，没有按压。",
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="制作技能探针（未验证坐标只报告，不点击）")
    ap.add_argument("--probe-search", metavar="NAME", help="检查搜索框坐标是否已验证")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if not args.probe_search:
        ap.print_help()
        return 2
    # dry-run 不抓屏。真探针才用当前分辨率换算落点。
    if args.dry_run:
        os.environ["DS_COORDS_NO_PROBE"] = "1"
    coords = A.Coords()
    skill = CraftSkill(coords, run_action=lambda name: {"ok": False, "err": "probe-not-started"})
    ok, reason = skill.check_ready("search", args.probe_search)
    if args.dry_run or not ok:
        print(json.dumps({
            "probe": args.probe_search,
            "strategy": "search",
            "ready": ok,
            "reason": reason,
            "dry_run": bool(args.dry_run),
            "clicked": False,
            "note": "未验证或 --dry-run 不会点击。登录后标定 craft_search_* 再去掉拦截。",
        }, ensure_ascii=False))
        return 0
    print(json.dumps(_probe_search_live(coords, args.probe_search), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
