#!/usr/bin/env python3
"""独立战斗模块 combat.py 的离线单测。

覆盖：反杀白名单（只猎犬系）、五重门槛、脱战分级（树精一掌不能站桩读条）、
护甲补给判断、EquipSkill 动态「装备」按钮、CraftNamedSkill 建造动画等待、
CombatSkill 完整战斗与熔断。全部不碰 adb、不调模型。
"""
import io
import json
import math
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

import combat
import combat_run
import cortex
import domain_kb
import hippocampus
import muscle_memory
import nightwatch
import reflex_shield
import run_brain
import skill_base as SB
import skill_pack


def _res(ok=True, code="OK", reason="", delta=None):
    return SB.SkillResult(ok=ok, code=code, reason=reason, delta=delta or {})


def _unit(prefab, dist, x=None, z=None, uid=None):
    row = {"prefab": prefab, "dist": dist}
    if uid is not None:
        row["id"] = uid
    if x is not None:
        row["x"] = x
    if z is not None:
        row["z"] = z
    return row


def _combat_obs(**over):
    snap = {
        "scene_kind": "sandbox",
        "time_phase": "day",
        "hp": 140,
        "position": [0.0, 0.0, 0.0],
        "hostiles": [_unit("hound", 10.0, 8.0, 6.0, uid=1)],
        "nearby": [],
        "inventory": {"spear": 1, "cutgrass": 12, "twigs": 12, "flint": 6, "torch": 1},
        "equipped": {"prefab": "spear", "dur": 80},
        "equipped_items": [
            {"prefab": "spear", "equip_slot": 1},
            {"prefab": "armorwood", "equip_slot": 2},
        ],
        "body_armor": {"prefab": "armorwood", "dur": 90, "equip_slot": 2},
        "bag_free_slots": 8,
    }
    snap.update(over)
    return snap


class CombatConstantsTests(unittest.TestCase):
    def test_strategy_constants(self):
        self.assertEqual(combat.ENGAGE_HOSTILES,
                         ("hound", "firehound", "icehound"))
        self.assertEqual(combat.FIGHT_HP_MIN, 85)
        self.assertEqual(combat.FIGHT_FLEE_HP, 65.0)
        self.assertEqual(combat.FIGHT_MAX_HOSTILES, 2)
        self.assertEqual(combat.FIGHT_RADIUS, 12.0)
        self.assertEqual(combat.FIGHT_MAX_SWINGS, 30)
        self.assertEqual(combat.FIGHT_SWING_SLEEP, 0.45)
        self.assertEqual(combat.FIGHT_CHECK_EVERY, 3)
        self.assertEqual(combat.FIGHT_MELEE_DIST, 2.5)
        self.assertEqual(combat.SAFE_DAY_DEG, 45.0)
        self.assertEqual(combat.ATTACK_BTN, (2107, 693))
        self.assertEqual(combat.FIGHT_ARMOR_PREFABS, ("armorwood", "armorgrass"))
        self.assertEqual(combat.URGENT_ESCAPE_HP, 60.0)
        self.assertEqual(combat.URGENT_FAST_RADIUS, 12.0)
        self.assertEqual(combat.BLIND_TREEGUARD_DROP, 40.0)
        self.assertEqual(muscle_memory._URGENT_FAST_RADIUS,
                         combat.URGENT_FAST_RADIUS)
        for prefab in ("leif", "leif_sparse", "leif_lumpy", "leif_lumpy_build",
                       "treeguard", "frog", "spider",
                       "spider_warrior", "tentacle", "deerclops", "bearger",
                       "dragonfly", "crawlinghorror", "terrorbeak"):
            self.assertIn(prefab, combat.AVOID_ONLY_HOSTILES, prefab)


class EngageableHostileTests(unittest.TestCase):
    """平时躲怪不打：只有猎犬系在自卫场景可以反杀。"""

    def test_leif_lumpy_build_is_avoid_only_and_never_fights(self):
        """黑夜营火续砍偷袭的那只树精守卫：明确只躲不打，绝不开打。"""
        guard = _unit("leif_lumpy_build", 4.0, 3.0, 2.0, uid=7)
        self.assertTrue(combat.is_avoid_only_hostile(guard))
        self.assertFalse(combat.is_engageable_hostile(guard))
        # 引擎前后缀/大小写变体都要认得（leif_ 前缀兜住新长出来的变体）。
        for name in ("leif_lumpy", "ds_leif_lumpy_build", "LEIF_LUMPY_BUILD",
                     "leif_sparse_build", "treeguard_build", "leif"):
            self.assertTrue(combat.is_avoid_only_hostile(_unit(name, 5.0)), name)
            self.assertFalse(combat.is_engageable_hostile(_unit(name, 5.0)), name)
        # 满血满装 + 白天也不许开打：单只和混编都回退躲避。
        self.assertIsNone(combat.evaluate_combat_gate(
            _combat_obs(hostiles=[guard]), 140))
        self.assertIsNone(combat.evaluate_combat_gate(
            _combat_obs(hostiles=[_unit("hound", 8.0, 6.0, 6.0, uid=1), guard]),
            140))

    def test_hound_family_is_engageable(self):
        for prefab in ("hound", "hound_build", "firehound", "firehound_build",
                       "icehound", "ICEHOUND"):
            self.assertTrue(combat.is_engageable_hostile(_unit(prefab, 5.0)), prefab)

    def test_everything_else_is_avoid_only(self):
        for prefab in ("leif", "leif_build", "treeguard", "frog_build",
                       "spider", "spider_warrior_build", "tentacle",
                       "deerclops", "crawlinghorror", "terrorbeak", "krampus",
                       "bearger", "dragonfly", "moose"):
            self.assertFalse(combat.is_engageable_hostile(_unit(prefab, 5.0)), prefab)

    def test_nest_and_non_hostile_are_never_engageable(self):
        self.assertFalse(combat.is_engageable_hostile(
            {"prefab": "houndmound", "cls": "UnitCampItem", "actions": [6], "dist": 4.0}))
        self.assertFalse(combat.is_engageable_hostile({"prefab": "flint", "dist": 2.0}))
        self.assertFalse(combat.is_engageable_hostile(None))

    def test_domain_kb_whitelist_matches_combat(self):
        self.assertEqual(domain_kb.FIGHTABLE_HOSTILES, ("hound", "firehound", "icehound"))
        self.assertFalse(domain_kb.is_fightable_hostile(_unit("spider", 5.0)))
        self.assertFalse(domain_kb.is_fightable_hostile(_unit("frog_build", 5.0)))
        self.assertTrue(domain_kb.is_fightable_hostile(_unit("hound", 5.0)))


class ActiveHostilesTests(unittest.TestCase):
    def test_collects_dedupes_and_sorts(self):
        obs = _combat_obs(
            hostiles=[
                _unit("hound", 9.0, uid=1),
                _unit("spider", 6.0, uid=9),
            ],
            nearby=[
                _unit("hound", 9.0, uid=1),           # 同一只，别算两次
                _unit("firehound", 4.0, uid=2),
                _unit("houndmound", 3.0, uid=3),      # 巢穴不是活怪
            ],
        )
        active = combat.active_hostiles(obs)
        self.assertEqual([u.get("id") for u in active], [2, 9, 1])
        # 半径外的不进战场。
        self.assertEqual(
            [u.get("id") for u in combat.active_hostiles(obs, radius=5.0)], [2],
        )


class EvaluateCombatGateTests(unittest.TestCase):
    def test_hound_pair_passes_with_spear_and_armor(self):
        active, why = combat.evaluate_combat_gate(_combat_obs(), 140)
        self.assertEqual(len(active), 1)
        self.assertIn("满装持矛", why)
        self.assertIn("day", why)

    def test_attack_ready_hp_spear_armor_phase_gates(self):
        obs = _combat_obs()
        self.assertIsNone(combat.evaluate_combat_gate(obs, 140, attack_ready=False))
        self.assertIsNone(combat.evaluate_combat_gate(obs, None))
        self.assertIsNone(combat.evaluate_combat_gate(obs, 84.9))
        self.assertIsNotNone(combat.evaluate_combat_gate(obs, 85))
        self.assertIsNone(combat.evaluate_combat_gate(
            _combat_obs(inventory={"cutgrass": 12}, equipped={"prefab": "axe"},
                        equipped_items=[{"prefab": "armorwood", "equip_slot": 2}]),
            140))
        self.assertIsNone(combat.evaluate_combat_gate(
            _combat_obs(body_armor=None,
                        equipped_items=[{"prefab": "spear", "equip_slot": 1}],
                        inventory={"spear": 1, "cutgrass": 12}), 140))
        for phase in ("night", "imminent_night", None, "unknown"):
            self.assertIsNone(combat.evaluate_combat_gate(
                _combat_obs(time_phase=phase, clock=None), 140), phase)
        for phase in ("day", "dusk"):
            self.assertIsNotNone(combat.evaluate_combat_gate(
                _combat_obs(time_phase=phase), 140), phase)

    def test_armor_carried_in_bag_counts(self):
        obs = _combat_obs(
            body_armor=None,
            equipped_items=[{"prefab": "spear", "equip_slot": 1}],
            inventory={"spear": 1, "armorwood": 1, "cutgrass": 12},
        )
        self.assertIsNotNone(combat.evaluate_combat_gate(obs, 140))

    def test_three_hostiles_or_mixed_avoid_only_never_fights(self):
        three = _combat_obs(hostiles=[_unit("hound", 6.0, uid=i) for i in (1, 2, 3)])
        self.assertIsNone(combat.evaluate_combat_gate(three, 140))
        for prefab in ("leif", "treeguard", "frog", "spider", "spider_warrior",
                       "tentacle", "deerclops", "crawlinghorror"):
            mixed = _combat_obs(hostiles=[
                _unit("hound", 6.0, uid=1),
                _unit(prefab, 7.0, uid=2),
            ])
            self.assertIsNone(combat.evaluate_combat_gate(mixed, 140), prefab)
            solo = _combat_obs(hostiles=[_unit(prefab, 6.0, uid=1)])
            self.assertIsNone(combat.evaluate_combat_gate(solo, 140), prefab)

    def test_tallbird_never_triggers_fight(self):
        # Run #11：高脚鸟只躲不打，即使满血满装、时间在白天也不开打。
        solo = _combat_obs(hostiles=[_unit("ds_tallbird_basic", 6.0, uid=1)])
        self.assertIsNone(combat.evaluate_combat_gate(solo, 140))
        mixed = _combat_obs(hostiles=[
            _unit("hound", 6.0, uid=1),
            _unit("ds_tallbird_basic", 7.0, uid=2),
        ])
        self.assertIsNone(combat.evaluate_combat_gate(mixed, 140))

    def test_reflex_delegates_to_combat_gate(self):
        shield = reflex_shield.ReflexShield()
        hound = shield.evaluate(_combat_obs())
        self.assertEqual(hound.action, "fight_hostile")
        # 蜘蛛 7.5 格触发 R0，但只躲不打 → 撤离。
        spider = shield.evaluate(_combat_obs(
            hostiles=[_unit("spider", 7.5, 6.0, 4.0, uid=1)]))
        self.assertEqual(spider.action, "escape_home")


class HoundmoundGateTests(unittest.TestCase):
    """猎犬冢旁边不许站桩反杀：巢穴会刷增援，站旁边打一只会被围死。"""

    def test_single_hound_next_to_houndmound_is_refused(self):
        obs = _combat_obs(
            hostiles=[_unit("hound", 6.0, 4.0, 3.0, uid=1)],
            nearby=[{"prefab": "houndmound", "cls": "UnitCampItem",
                     "actions": [6], "dist": 15.0}],
        )
        self.assertIsNone(combat.evaluate_combat_gate(obs, 140))

    def test_houndmound_at_radius_edge_is_refused(self):
        for dist in (0.0, 15.0, combat.HOUNDMOUND_SAFE_RADIUS):
            obs = _combat_obs(
                nearby=[_unit("houndmound", dist, uid=3)],
            )
            self.assertIsNone(combat.evaluate_combat_gate(obs, 140), dist)

    def test_far_houndmound_still_allows_self_defense(self):
        obs = _combat_obs(
            nearby=[_unit("houndmound", combat.HOUNDMOUND_SAFE_RADIUS + 10.0, uid=3)],
        )
        self.assertIsNotNone(combat.evaluate_combat_gate(obs, 140))

    def test_engine_suffix_and_underscore_names_are_recognized(self):
        for prefab in ("ds_hound_mound_build", "HOUND_MOUND", "houndmound"):
            obs = _combat_obs(nearby=[_unit(prefab, 12.0, uid=3)])
            self.assertIsNone(combat.evaluate_combat_gate(obs, 140), prefab)

    def test_no_dist_uses_xz_and_blind_entry_counts_as_danger(self):
        obs = _combat_obs(
            position=[0.0, 0.0, 0.0],
            nearby=[{"prefab": "houndmound", "x": 20.0, "z": 0.0}],
        )
        self.assertIsNone(combat.evaluate_combat_gate(obs, 140))
        far = _combat_obs(
            position=[0.0, 0.0, 0.0],
            nearby=[{"prefab": "houndmound", "x": 40.0, "z": 0.0}],
        )
        self.assertIsNotNone(combat.evaluate_combat_gate(far, 140))
        # dist 和坐标都读不到：出现在 nearby 里就按危险处理。
        blind = _combat_obs(nearby=[{"prefab": "houndmound"}])
        self.assertIsNone(combat.evaluate_combat_gate(blind, 140))


class ShouldUrgentEscapeTests(unittest.TestCase):
    """逃跑分级：12 格内高速怪绝不徒步赛跑；盲掉血中轻伤原地读条，重击才先跑 15 格。"""

    def test_treeguard_hit_at_91_hp_is_not_urgent(self):
        obs = _combat_obs(
            hp=91, hp_drop=49,
            hostiles=[_unit("treeguard", 6.0, 5.0, 3.0, uid=1)],
        )
        # 慢怪有坐标：先反向跑 15 格，别站桩读条挨第二掌。
        self.assertFalse(combat.should_urgent_escape(obs))

    def test_blind_light_drop_goes_home_without_running(self):
        # 视野全盲、只掉 20（不知道谁咬的）：不盲挑方向跑，原地读条回家。
        self.assertTrue(combat.should_urgent_escape(
            _combat_obs(hp=140, hp_drop=20, hostiles=[], nearby=[])))
        # act params 里的单次掉血同样算数。
        self.assertTrue(combat.should_urgent_escape(
            _combat_obs(hp=140, hostiles=[], nearby=[]),
            {"action": "escape_home", "params": {"hp_drop": 20}}))
        # 真机路径传的是 ReflexAction 而不是 dict，也要读到 params.hp_drop。
        self.assertTrue(combat.should_urgent_escape(
            _combat_obs(hp=140, hostiles=[], nearby=[]),
            reflex_shield.ReflexAction(
                "R0", "escape_home", {"hp_drop": 20}, "沙盒保命：突发掉血 -20")))
        # 快照 5 / params 49 取较大值：按重击处理，先跑 15 格。
        self.assertFalse(combat.should_urgent_escape(
            _combat_obs(hp=91, hp_drop=5, hostiles=[], nearby=[]),
            {"params": {"hp_drop": 49}}))

    def test_blind_heavy_hit_still_pulls_back_first(self):
        # 树精无甲重拍特征（≥40）且视野还没刷新：先反向拉开 15 格防连拍。
        self.assertFalse(combat.should_urgent_escape(
            _combat_obs(hp=91, hp_drop=49, hostiles=[], nearby=[])))

    def test_slow_hostile_with_coords_still_flees_first(self):
        # 视野里明确有慢速树精/蜘蛛、12 格内无高速怪、hp>60：先反向拉开 15 格。
        self.assertFalse(combat.should_urgent_escape(_combat_obs(
            hp=140, hostiles=[_unit("spider", 7.0, 7.0, 0.0, uid=1)])))
        self.assertFalse(combat.should_urgent_escape(_combat_obs(
            hp=91, hp_drop=20,
            hostiles=[_unit("treeguard", 6.0, 5.0, 3.0, uid=1)])))

    def test_low_hp_is_urgent(self):
        self.assertTrue(combat.should_urgent_escape(_combat_obs(hp=55)))
        self.assertTrue(combat.should_urgent_escape(_combat_obs(hp=60)))
        self.assertFalse(combat.should_urgent_escape(
            _combat_obs(hp=61, hostiles=[], nearby=[])))

    def test_close_hound_is_urgent_far_hound_is_not(self):
        # 12 格内猎犬跑不过：直接读条回家，别边跑边挨咬。
        close = _combat_obs(hp=140, hostiles=[_unit("hound", 7.0, 7.0, 0.0, uid=1)])
        self.assertTrue(combat.should_urgent_escape(close))
        edge = _combat_obs(hp=140, hostiles=[_unit("hound", 12.0, 12.0, 0.0, uid=1)])
        self.assertTrue(combat.should_urgent_escape(edge))
        far = _combat_obs(hp=140, hostiles=[_unit("hound", 14.0, 14.0, 0.0, uid=1)])
        self.assertFalse(combat.should_urgent_escape(far))

    def test_fast_hostile_without_dist_uses_position(self):
        obs = _combat_obs(hp=140, hostiles=[{"prefab": "icehound", "x": 2.0, "z": 2.0}])
        self.assertTrue(combat.should_urgent_escape(obs))

    def test_close_tallbird_is_urgent_no_foot_race(self):
        # Run #11b：高脚鸟实测跑得比人快、单口 50 伤。12 格内直接读条回家，别徒步赛跑。
        close = _combat_obs(hp=110, hostiles=[_unit("ds_tallbird_basic", 7.0, 7.0, 0.0, uid=1)])
        self.assertTrue(combat.should_urgent_escape(close))
        # 14 格已超出 12 格警戒圈，且满血：先反向拉开距离。
        far = _combat_obs(hp=140, hostiles=[_unit("ds_tallbird_basic", 14.0, 14.0, 0.0, uid=1)])
        self.assertFalse(combat.should_urgent_escape(far))


class NeedsArmorReplenishTests(unittest.TestCase):
    """木甲只凑「身上 1 穿 + 背包 1 备」：身上打碎游戏自动换备份，不看耐久。"""

    def test_no_armorwood_anywhere_needs_craft(self):
        self.assertTrue(combat.needs_armor_replenish(_combat_obs(
            body_armor=None,
            equipped_items=[{"prefab": "spear", "equip_slot": 1}],
            inventory={"spear": 1},
        )))
        self.assertTrue(combat.needs_armor_replenish({}))
        self.assertTrue(combat.needs_armor_replenish(None))

    def test_grass_armor_does_not_count_as_wooden(self):
        self.assertTrue(combat.needs_armor_replenish(_combat_obs(
            body_armor={"prefab": "armorgrass", "dur": 100, "equip_slot": 2},
            equipped_items=[{"prefab": "armorgrass", "equip_slot": 2}],
        )))

    def test_worn_wood_without_bag_spare_needs_craft(self):
        """穿着木甲但背包 0 备份：100% 还是 46% 都得补 1 件备份。"""
        for dur in (100, 46):
            obs = _combat_obs(
                body_armor={"prefab": "armorwood", "dur": dur, "equip_slot": 2},
                equipped_items=[{"prefab": "armorwood", "dur": dur,
                                 "equip_slot": 2}],
            )
            self.assertTrue(combat.needs_armor_replenish(obs), dur)

    def test_worn_46_with_real_bag_spare_does_not_craft(self):
        """真机样例：背包备份也带 equip_slot=2，只能靠 bag_type=1 认出来。"""
        obs = _combat_obs(
            body_armor={"prefab": "armorwood", "left": 46, "bag_type": 3,
                        "slot": 1, "equip_slot": 2, "item_obj_id": 281},
            equipped_items=[{"prefab": "armorwood", "left": 46, "equip_slot": 2,
                             "bag_type": 3, "item_obj_id": 281}],
            inventory_items=[
                {"prefab": "armorwood", "left": 100, "bag_type": 1, "slot": 0,
                 "equip_slot": 2, "item_obj_id": 226},
                {"prefab": "armorwood", "left": 46, "bag_type": 3, "slot": 1,
                 "equip_slot": 2, "item_obj_id": 281},
            ],
        )
        self.assertFalse(combat.needs_armor_replenish(obs))
        # 100% 满甲 + 1 件背包备份同样不补造。
        obs["body_armor"] = dict(obs["body_armor"], left=100)
        self.assertFalse(combat.needs_armor_replenish(obs))

    def test_not_worn_with_two_spares_is_fine(self):
        obs = _combat_obs(body_armor=None, equipped_items=[],
                          inventory={"armorwood": 2})
        self.assertFalse(combat.needs_armor_replenish(obs))
        # 没穿且包里只有 1 件：还缺备份，得凑 1 穿 + 1 备。
        self.assertTrue(combat.needs_armor_replenish(
            dict(obs, inventory={"armorwood": 1})))

    def test_offline_count_mock_subtracts_worn(self):
        """纯离线只给 inventory 计数：穿着时那件先减掉，剩下才算背包备份。"""
        worn = {"prefab": "armorwood", "equip_slot": 2}
        self.assertTrue(combat.needs_armor_replenish(_combat_obs(
            body_armor=dict(worn), equipped_items=[dict(worn)],
            inventory={"armorwood": 1})))
        self.assertFalse(combat.needs_armor_replenish(_combat_obs(
            body_armor=dict(worn), equipped_items=[dict(worn)],
            inventory={"armorwood": 2})))
        # 没穿、包里 1 件 → 只有 1 件，无备份。
        self.assertTrue(combat.needs_armor_replenish(
            {"inventory": {"armorwood": 1}}))

    def test_offline_items_without_bag_type_subtract_worn(self):
        """旧 mock 不写 bag_type/item_obj_id：按总条数减身上那 1 件。"""
        worn = {"prefab": "armorwood", "dur": 44, "equip_slot": 2}
        one = _combat_obs(
            body_armor=dict(worn), equipped_items=[dict(worn)],
            inventory={"armorwood": 1},
            inventory_items=[dict(worn, slot=0)],
        )
        self.assertTrue(combat.needs_armor_replenish(one))
        two = _combat_obs(
            body_armor=dict(worn), equipped_items=[dict(worn)],
            inventory={"armorwood": 2},
            inventory_items=[dict(worn, slot=0),
                             {"prefab": "armorwood", "dur": 80, "slot": 1}],
        )
        self.assertFalse(combat.needs_armor_replenish(two))

    def test_cortex_home_fight_gear_uses_replenish(self):
        import cortex
        base = _combat_obs(
            scene_kind="home",
            body_armor={"prefab": "armorwood", "dur": 40, "equip_slot": 2},
            equipped_items=[{"prefab": "armorwood", "dur": 40, "equip_slot": 2}],
            inventory={"spear": 1, "cutgrass": 10, "log": 10},
            equipped={"prefab": "axe"},
        )
        self.assertIn("armorwood", cortex._home_fight_gear(base))
        healthy = dict(base)
        healthy["body_armor"] = {"prefab": "armorwood", "dur": 90, "equip_slot": 2}
        healthy["equipped_items"] = [
            {"prefab": "armorwood", "dur": 90, "equip_slot": 2},
        ]
        healthy["inventory_items"] = [
            {"prefab": "armorwood", "left": 100, "bag_type": 1,
             "slot": 0, "equip_slot": 2, "item_obj_id": 226},
        ]
        self.assertNotIn("armorwood", cortex._home_fight_gear(healthy))


class _Sens(object):
    def __init__(self, snap):
        self.snap = snap

    def observe(self, force=False, ttl=8.0, check_clock=True):
        return self.snap

    def check_clock_only(self):
        return None


class _Reg(object):
    def __init__(self, **skills):
        self._skills = skills

    def get(self, name):
        return self._skills.get(name)


class _EscapeSkill(object):
    name = "escape_home"

    def __init__(self):
        self.calls = 0

    def escape_home(self, snap=None, **kwargs):
        self.calls += 1
        return _res(reason="回家")

    def execute(self, snap=None, **kwargs):
        self.calls += 1
        return _res(reason="回家")


class _Move(object):
    def __init__(self, world):
        self.world = world
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        z = target[2] if len(target) > 2 else target[1]
        point = [float(target[0]), 0.0, float(z)]
        self.calls.append(point)
        self.world.snap["position"] = point
        return {"ok": True, "arrived": True, "dist": 0.4}


class _World(object):
    def __init__(self, snap):
        self.snap = snap

    def observe(self, force=False, ttl=8.0, check_clock=True):
        return self.snap

    def check_clock_only(self):
        return None

    def invalidate(self):
        pass


def _sandbox(**over):
    snap = {
        "scene_kind": "sandbox",
        "hp": 140,
        "hunger": 160,
        "sanity": 140,
        "position": [0.0, 0.0, 0.0],
        "time_phase": "day",
        "panel": None,
        "hostiles": [],
        "nearby": [],
        "inventory": {"cutgrass": 20, "twigs": 20, "flint": 20, "axe": 1},
        "bag_free_slots": 8,
        "equipped": {"prefab": "axe"},
    }
    snap.update(over)
    return snap


def _cerebellum(snap, move, skills=None):
    world = _World(snap)
    reg = _Reg(escape_home=_EscapeSkill(), **(skills or {}))
    cb = muscle_memory.Cerebellum(
        _Sens(world), reflex_shield.ReflexShield(),
        hippocampus.Hippocampus(path=False), reg,
        move_skill=move, now_fn=lambda: 5000.0,
        night_poll_s=0.0, rest_poll_s=0.0, sweep_settle_s=0.0,
    )
    return cb, world


class FleeFromDangerTests(unittest.TestCase):
    """突发掉血但 nearby 还没刷新出树精坐标，也要先拉开 15 格。"""

    def test_acute_bleed_without_threats_still_jumps_15(self):
        snap = _sandbox(hp=91, hp_drop=49, nearby=[], hostiles=[])
        move = _Move(_World(snap))
        cb, world = _cerebellum(snap, move)
        dest = cb._flee_from_danger(snap, act={
            "action": "escape_home", "reason": "沙盒保命：突发掉血 -49",
            "params": {"hp_drop": 49},
        })
        self.assertIsNotNone(dest)
        self.assertEqual(len(move.calls), 1)
        self.assertAlmostEqual(
            math.hypot(dest[0] - 0.0, dest[2] - 0.0), 15.0, places=3)
        self.assertEqual(world.snap["position"], dest)

    def test_no_threat_no_bleed_does_not_blindly_walk(self):
        snap = _sandbox(hp=140, nearby=[])
        move = _Move(_World(snap))
        cb, _world = _cerebellum(snap, move)
        self.assertIsNone(cb._flee_from_danger(snap))
        self.assertEqual(move.calls, [])

    def test_walls_force_another_open_direction(self):
        snap = _sandbox(hp=91, hp_drop=49, nearby=[])
        move = _Move(_World(snap))

        class _EastWall(object):
            def is_blocked(self, cur, dest, now):
                # 东、东南、东北都封死，逼它换方向。
                return dest[0] > 1.0 and abs(dest[2]) < 8.0

        cb, _world = _cerebellum(snap, move)
        cb.walls = _EastWall()
        dest = cb._flee_from_danger(snap, act={
            "action": "escape_home", "reason": "突发掉血",
            "params": {"hp_drop": 49},
        })
        self.assertIsNotNone(dest)
        self.assertFalse(dest[0] > 1.0 and abs(dest[2]) < 8.0)
        self.assertAlmostEqual(
            math.hypot(dest[0], dest[2]), 15.0, places=3)

    def test_blind_light_bleed_goes_home_without_walking(self):
        # 视野全盲 + 掉 20：不知道谁咬的，不盲跑 15 格，直接原地读条回家。
        snap = _sandbox(hp=140, hp_drop=20, nearby=[])
        move = _Move(_World(snap))
        cb, _world = _cerebellum(snap, move)
        cb._escape(snap, act={
            "rule_id": "R0", "action": "escape_home",
            "reason": "沙盒保命：突发掉血 -20",
            "params": {"hp_drop": 20},
        })
        self.assertEqual(move.calls, [])
        self.assertEqual(cb.registry.get("escape_home").calls, 1)

    def test_escape_runs_before_going_home_on_treeguard_hit(self):
        snap = _sandbox(hp=91, hp_drop=49, nearby=[])
        move = _Move(_World(snap))
        cb, world = _cerebellum(snap, move)
        escape = cb.registry.get("escape_home")
        cb._escape(snap, act={
            "rule_id": "R0", "action": "escape_home",
            "reason": "沙盒保命：突发掉血 -49",
            "params": {"hp_drop": 49},
        })
        # 先拉开 15 格，再读条回家；绝不站在树精面前原地读条。
        self.assertEqual(len(move.calls), 1)
        self.assertEqual(escape.calls, 1)

    def test_hound_close_still_skips_the_slow_flee(self):
        snap = _sandbox(hp=140, nearby=[_unit("hound", 4.0, 4.0, 0.0, uid=1)])
        move = _Move(_World(snap))
        cb, _world = _cerebellum(snap, move)
        cb._escape(snap)
        self.assertEqual(move.calls, [])
        self.assertEqual(cb.registry.get("escape_home").calls, 1)

    def test_urgent_escape_delegates_to_combat(self):
        cb, _world = _cerebellum(_sandbox(hp=140), _Move(_World(_sandbox())))
        with mock.patch.object(combat, "should_urgent_escape",
                               return_value=True) as fn:
            self.assertTrue(cb._urgent_escape_now(_sandbox(hp=140), None))
        self.assertTrue(fn.called)
        self.assertEqual(fn.call_args.kwargs.get("urgent_hp"),
                         muscle_memory._URGENT_HP)
        self.assertEqual(fn.call_args.kwargs.get("fast_radius"),
                         muscle_memory._URGENT_FAST_RADIUS)


class _Coords(object):
    def __init__(self, rows):
        self.rows = rows

    def verified(self, key):
        ent = self.rows.get(key)
        return isinstance(ent, dict) and bool(ent.get("verified"))

    def get(self, key):
        ent = self.rows.get(key)
        if not isinstance(ent, dict):
            return None
        if "x" in ent and "y" in ent:
            return (ent["x"], ent["y"])
        return None


def _equip_coords():
    """bag_menu_equip 用真实静态落点 (2005,61)，别的按钮随便给个已验证点。"""
    return _Coords({
        "btn_bag": {"x": 2112, "y": 347, "verified": True},
        "bag_menu_equip": {"x": 2005, "y": 61, "verified": True},
        "panel_close": {"x": 2207, "y": 57, "verified": True},
    })


class EquipMenuPointTests(unittest.TestCase):
    """真机 slot=0 长矛的「装备」按钮在 (2004,261)，静态 (2005,61) 会点空。"""

    def _skill(self, grab_fn=None):
        return skill_pack.EquipSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"equipped": None},
            read_inv_fn=lambda: {"equipped": "spear"},
            coords=_equip_coords(),
            grab_fn=grab_fn, settle_s=0.0,
        )

    def test_dynamic_button_wins_over_static_coords(self):
        skill = self._skill(grab_fn=lambda: "frame")
        with mock.patch.object(nightwatch, "_menu_button",
                               return_value=(2004, 261)) as fn:
            self.assertEqual(skill._menu_point(), (2004, 261))
        self.assertEqual(fn.call_args.kwargs.get("index"), 0)
        self.assertEqual(fn.call_args.kwargs.get("roi"), (1850, 20, 2300, 700))

    def test_execute_taps_dynamic_equip_button(self):
        taps = []
        skill = skill_pack.EquipSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            read_fast_fn=lambda: {"equipped": None},
            read_inv_fn=lambda: {"equipped": "spear"},
            coords=_equip_coords(),
            grab_fn=lambda: "frame", settle_s=0.0,
        )
        snap = {
            "inventory": {"spear": 1},
            "inventory_items": [{"prefab": "spear", "num": 1, "slot": 0}],
        }
        with mock.patch.object(nightwatch, "_menu_button",
                               return_value=(2004, 261)):
            got = skill.execute("spear", snap=snap)
        self.assertTrue(got.ok, got)
        self.assertIn((2004, 261), taps)
        self.assertNotIn((2005, 61), taps)

    def test_falls_back_to_static_coords_without_grab_or_when_not_found(self):
        self.assertEqual(self._skill()._menu_point(), (2005, 61))
        skill = self._skill(grab_fn=lambda: "frame")
        with mock.patch.object(nightwatch, "_menu_button", return_value=None):
            self.assertEqual(skill._menu_point(), (2005, 61))

    def test_grab_failure_falls_back(self):
        def boom():
            raise RuntimeError("adb 掉线")

        skill = self._skill(grab_fn=boom)
        self.assertEqual(skill._menu_point(), (2005, 61))

    def test_explicit_menu_xy_has_top_priority(self):
        skill = self._skill(grab_fn=lambda: "frame")
        skill.menu_xy = (2001, 300)
        with mock.patch.object(nightwatch, "_menu_button",
                               return_value=(2004, 261)) as fn:
            self.assertEqual(skill._menu_point(), (2001, 300))
        self.assertFalse(fn.called)


class CraftConfirmSleepTests(unittest.TestCase):
    """真机点完建造先等 1.2s 落袋，别把造成功的木甲误报成失败。"""

    def _rig(self):
        events = []
        state = {"armed": False}

        def craft_fn(prefab, snap=None):
            events.append("craft")
            state["armed"] = True
            return {"ok": True, "reason": "造 %s" % prefab}

        def read_full():
            events.append("read")
            inv = {"armorwood": 1} if state["armed"] else {}
            return {"inventory": inv}

        skill = skill_pack.CraftNamedSkill(
            "craft_armorwood", "armorwood", craft_fn=craft_fn,
            tap_fn=lambda x, y: None, read_full_fn=read_full,
        )
        snap = {
            "scene_kind": "home",
            "inventory": {"cutgrass": 10, "log": 10},
            "owned": {},
        }
        return skill, snap, events

    def test_waits_1_2s_before_first_recount_in_live_path(self):
        skill, snap, events = self._rig()
        sleeps = []

        def fake_sleep(sec):
            sleeps.append(sec)
            events.append("sleep")

        with mock.patch.dict(os.environ):
            os.environ.pop("DS_COORDS_NO_PROBE", None)
            with mock.patch.object(skill_pack.time, "sleep", fake_sleep):
                got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(sleeps, [1.2])
        self.assertEqual(events[:3], ["craft", "sleep", "read"])

    def test_offline_probe_path_does_not_sleep(self):
        skill, snap, events = self._rig()
        sleeps = []
        with mock.patch.dict(os.environ, {"DS_COORDS_NO_PROBE": "1"}):
            with mock.patch.object(skill_pack.time, "sleep",
                                   lambda sec: sleeps.append(sec)):
                got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(sleeps, [])
        self.assertEqual(events[:2], ["craft", "read"])

    def test_no_tap_fn_does_not_sleep(self):
        skill, snap, events = self._rig()
        skill.tap_fn = None
        sleeps = []
        with mock.patch.dict(os.environ):
            os.environ.pop("DS_COORDS_NO_PROBE", None)
            with mock.patch.object(skill_pack.time, "sleep",
                                   lambda sec: sleeps.append(sec)):
                got = skill.execute(snap=snap)
        self.assertTrue(got.ok, got)
        self.assertEqual(sleeps, [])


class _EquipRecorder(object):
    name = "equip"

    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    def execute(self, prefab, snap=None, **kwargs):
        self.calls.append(prefab)
        ok = prefab not in self.fail
        return SB.SkillResult(ok=ok, code="OK" if ok else "EQUIP_UNVERIFIED",
                              reason="equip %s" % prefab, delta={})


def _fight_snap(**over):
    snap = {
        "scene_kind": "sandbox",
        "hp": 140,
        "time_phase": "day",
        "position": [0.0, 0.0, 0.0],
        "inventory": {"spear": 1, "armorwood": 1, "axe": 1},
        "equipped": {"prefab": "axe", "dur": 60},
        "hostiles": [{"id": 1, "prefab": "hound", "dist": 6.0, "x": 4.0, "z": 3.0}],
        "nearby": [],
    }
    snap.update(over)
    return snap


class CombatSkillTests(unittest.TestCase):
    """清怪主循环：正常清零切回斧头，四条熔断都要立刻收手。"""

    def test_alias_is_the_same_class(self):
        self.assertIs(skill_pack.FightHostileSkill, combat.CombatSkill)
        self.assertIs(combat.FightHostileSkill, combat.CombatSkill)

    def test_clear_hounds_and_re_equip_axe(self):
        taps = []
        equip = _EquipRecorder()
        skill = combat.CombatSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            read_fast_fn=lambda: {"hp": 140, "time_phase": "day"},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=equip, swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertTrue(got.delta.get("cleared"))
        self.assertEqual(got.delta.get("swings"), combat.FIGHT_CHECK_EVERY)
        self.assertEqual(equip.calls[:2], ["armorwood", "spear"])
        self.assertEqual(equip.calls[-1], "axe")
        self.assertEqual(taps, [combat.ATTACK_BTN] * combat.FIGHT_CHECK_EVERY)

    def test_treeguard_spawn_aborts_at_once(self):
        skill = combat.CombatSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {
                "hostiles": [{"id": 9, "prefab": "treeguard", "dist": 5.0}],
                "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("增援或强敌", got.reason)

    def test_houndmound_in_range_aborts_midfight(self):
        # Run #19 实机：在猎犬冢旁打一只猎犬，巢穴刷增援连咬 -60 暴毙。
        skill = combat.CombatSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140, "time_phase": "day"},
            read_nearby_fn=lambda: {
                "position": [0.0, 0.0, 0.0],
                "hostiles": [{"id": 1, "prefab": "hound", "dist": 5.0}],
                "nearby": [{"prefab": "houndmound", "dist": 15.0}],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("猎犬冢", got.reason)
        self.assertEqual(got.delta.get("swings"), combat.FIGHT_CHECK_EVERY)

    def test_spider_reinforcement_aborts(self):
        skill = combat.CombatSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {
                "hostiles": [
                    {"id": 1, "prefab": "hound", "dist": 5.0},
                    {"id": 2, "prefab": "spider", "dist": 6.0},
                ],
                "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("增援或强敌", got.reason)

    def test_hp_cutoff_flees(self):
        skill = combat.CombatSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 60},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("血量熔断", got.reason)
        self.assertEqual(got.delta.get("hp"), 60.0)

    def test_night_cutoff_flees(self):
        skill = combat.CombatSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140, "time_phase": "dusk"},
            read_nearby_fn=lambda: {"hostiles": [], "nearby": []},
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
            clock_fn=lambda: {"dial": True, "phase": "night"},
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("临夜", got.reason)

    def test_max_swings_timeout_flees(self):
        skill = combat.CombatSkill(
            tap_fn=lambda x, y: None,
            read_fast_fn=lambda: {"hp": 140},
            read_nearby_fn=lambda: {
                "hostiles": [{"id": 1, "prefab": "hound", "dist": 5.0}], "nearby": [],
            },
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("最大攻击次数", got.reason)
        self.assertEqual(got.delta.get("swings"), combat.FIGHT_MAX_SWINGS)

    def test_missing_armor_or_spear_aborts_before_swinging(self):
        taps = []
        no_armor = combat.CombatSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            equip_skill=_EquipRecorder(), swing_sleep=0.0,
        )
        got = no_armor.execute(snap=_fight_snap(inventory={"spear": 1}))
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("没有护甲", got.reason)
        self.assertEqual(taps, [])

        spear_fail = combat.CombatSkill(
            tap_fn=lambda x, y: taps.append((x, y)),
            equip_skill=_EquipRecorder(fail={"spear"}), swing_sleep=0.0,
        )
        got = spear_fail.execute(snap=_fight_snap(
            body_armor={"prefab": "armorwood", "equip_slot": 2},
        ))
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("换长矛失败", got.reason)
        self.assertEqual(taps, [])

    def test_unverified_attack_coords_refuse(self):
        skill = combat.CombatSkill(
            tap_fn=lambda x, y: None,
            coords={"btn_attack": {"verified": False}},
        )
        got = skill.execute(snap=_fight_snap())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "UNVERIFIED_COORDS")
        self.assertIn("攻击键", got.reason)

    def test_unreadable_view_is_not_treated_as_cleared(self):
        for view in (None, {"hostiles": None, "nearby": None}):
            skill = combat.CombatSkill(
                tap_fn=lambda x, y: None,
                read_fast_fn=lambda: {"hp": 140},
                read_nearby_fn=lambda v=view: v,
                equip_skill=_EquipRecorder(), swing_sleep=0.0,
            )
            got = skill.execute(snap=_fight_snap())
            self.assertFalse(got.ok, view)
            self.assertEqual(got.code, "FLEE_ABORT", view)
            self.assertIn("最大攻击次数", got.reason, view)

    def test_build_registry_still_registers_combat_skill(self):
        reg = skill_pack.build_registry()
        self.assertIsInstance(reg.get("fight_hostile"), combat.CombatSkill)
        self.assertEqual(reg.get("fight_hostile").swing_sleep, 0.0)
        live = skill_pack.build_registry(tap_fn=lambda *a: None,
                                         grab_fn=lambda: "frame")
        self.assertEqual(live.get("fight_hostile").swing_sleep,
                         combat.FIGHT_SWING_SLEEP)
        self.assertIsNotNone(live.get("equip").grab_fn)


def _safe_sandbox(hp=140):
    """没有威胁、三维正常的沙盒快照。脊髓不该在这上面出手。"""
    return {
        "scene_kind": "sandbox",
        "hp": hp,
        "hunger": 160,
        "sanity": 140,
        "time_phase": "day",
        "panel": None,
        "hostiles": [],
        "nearby": [],
        "position": [0.0, 0.0, 0.0],
        "inventory": {"spear": 1, "armorwood": 1, "axe": 1, "log": 0},
        "equipped": {"prefab": "axe", "dur": 60},
        "bag_free_slots": 8,
    }


class _ScriptedSens(object):
    def __init__(self, snaps):
        self.snaps = [dict(snap) for snap in snaps]
        self.calls = 0

    def observe(self, force=False, ttl=8.0, check_clock=True):
        idx = min(self.calls, len(self.snaps) - 1)
        self.calls += 1
        # 每轮给一份新的 dict，回写的 hp_drop 不泄漏到下一轮。
        return dict(self.snaps[idx])


class _ShieldOnlyCerebellum(object):
    """只保留脊髓检查：证明跑者把痛觉写进 obs 后才交班，不碰其它宏。"""

    def __init__(self, shield):
        self.shield = shield
        self.seen = []
        self.actions = []

    def _check_reflex(self, obs):
        self.seen.append(dict(obs))
        act = self.shield.evaluate(obs)
        if act is not None:
            self.actions.append(act)
        return act

    def drain_live_events(self):
        return []


class _CountingCortex(object):
    def __init__(self):
        self.calls = 0

    def think(self, obs, hippocampus, sensory=None, last_result=None):
        self.calls += 1
        return {"thought": "探图", "status": "continue", "plan": [], "source": "fake"}


class CrossCycleHpDropTests(unittest.TestCase):
    """Run #9c 复盘：第 4 轮结束到第 5 轮开局之间被咬掉 40 血，不能放给皮层。"""

    def _run(self, hp_a, hp_b):
        shield = reflex_shield.ReflexShield()
        cb = _ShieldOnlyCerebellum(shield)
        brain = _CountingCortex()
        hip = hippocampus.Hippocampus(path=False)
        runner = run_brain.NervousRunner(
            _ScriptedSens([_safe_sandbox(hp_a), _safe_sandbox(hp_b)]),
            shield, hip, cb, brain,
            hud_state_path=False, hud_events_path=False, escalation_path=False,
            max_cycles=2, max_stalls=6, logger=lambda line: None,
        )
        return runner, cb, brain, hip, runner.run()

    def test_cross_cycle_drop_140_to_100_is_injected_and_reflexed(self):
        runner, cb, brain, hip, result = self._run(140, 100)
        self.assertEqual(result["reason"], "MAX_CYCLES")
        # 第 2 轮开局立刻看到本轮 hp_drop，脊髓 R0 接管。
        self.assertEqual(cb.seen[1].get("hp_drop"), 40.0)
        self.assertTrue(cb.actions)
        act = cb.actions[0]
        self.assertEqual(act.rule_id, "R0")
        self.assertEqual(act.action, "escape_home")
        self.assertEqual(act.params.get("hp_drop"), 40)
        # 掉血那一轮没走到皮层；只有上一轮（140）正常慢思考了一次。
        self.assertEqual(brain.calls, 1)
        self.assertEqual(runner._last_hp, 100.0)
        types = [row.get("type") for row in hip.recent_events]
        self.assertEqual(types.count("hp_drop"), 1)

    def test_small_drop_below_note_threshold_still_reaches_cortex(self):
        runner, cb, brain, hip, result = self._run(140, 132)
        self.assertEqual(result["reason"], "MAX_CYCLES")
        self.assertNotIn("hp_drop", cb.seen[1])
        self.assertEqual(cb.actions, [])
        self.assertEqual(brain.calls, 2)


class HomeArmorwoodLazyWarehouseTests(unittest.TestCase):
    """刚回城还没展开仓库时 warehouse=None，不能当成 0 根木头提前拦死木甲。"""

    def test_home_unknown_warehouse_does_not_block_armorwood(self):
        snap = {
            "scene_kind": "home",
            "inventory": {"log": 0, "cutgrass": 6},
            "warehouse": None,
        }
        skill = skill_pack.CraftNamedSkill("craft_armorwood", "armorwood")
        self.assertIsNone(skill._short_material(snap))
        got = skill.execute(snap=snap)
        # 没接制造技能必然 NO_TOOL，但绝不能是「缺木头」。
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "NO_TOOL")

    def test_home_known_warehouse_below_recipe_still_blocks(self):
        snap = {
            "scene_kind": "home",
            "inventory": {"log": 0, "cutgrass": 6},
            "warehouse": {"log": 2},
        }
        skill = skill_pack.CraftNamedSkill("craft_armorwood", "armorwood")
        self.assertEqual(skill._short_material(snap), ("log", 2, 8))
        got = skill.execute(snap=snap)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "NO_MATERIAL")


def _home_for_gear(**over):
    snap = {
        "scene_kind": "home",
        "hp": 140,
        "hunger": 160,
        "sanity": 140,
        "time_phase": None,
        "clock": None,
        "position": [0.0, 0.0, 0.0],
        "panel": None,
        "hostiles": [],
        "nearby": [],
        "inventory": {
            "axe": 1, "torch": 1, "spear": 1, "log": 0,
            "cutgrass": 10, "twigs": 0, "flint": 0,
        },
        "equipped": {"prefab": "axe", "dur": 60},
        "body_armor": None,
        "warehouse": None,
        "bag_free_slots": 10,
        "home_level": 4,
    }
    snap.update(over)
    return snap


class HomeDepositedLogsArmorPlanTests(unittest.TestCase):
    """仓库懒加载未知，但海马体明确记过已入库 ≥8 根时，出门前必须先补木甲。"""

    def _hip(self, deposited):
        hip = hippocampus.Hippocampus(path=False)
        hip.set_goal("wood_20_stacks", 400, batch_logs=140)
        if deposited:
            hip.record_deposit(deposited)
        return hip

    def test_plans_armorwood_first_when_deposited_logs_prove_stock(self):
        plan = cortex.fallback_plan(_home_for_gear(), self._hip(107))
        self.assertEqual([step["tool"] for step in plan["plan"]],
                         ["craft_gear", "travel"])
        self.assertEqual(plan["plan"][0]["args"]["items"], ["armorwood"])
        self.assertEqual(plan["plan"][1]["args"]["dest"], "sandbox")

    def test_no_armorwood_when_never_deposited_keeps_old_path(self):
        plan = cortex.fallback_plan(_home_for_gear(), self._hip(0))
        self.assertEqual([step["tool"] for step in plan["plan"]], ["travel"])
        self.assertEqual(plan["plan"][0]["args"]["dest"], "sandbox")


def _rhythm(trace):
    return [step for step in combat.kite_rhythm(trace) if step != "wait"]


class _KiteMove(object):
    def __init__(self, world):
        self.world = world
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        z = target[2] if len(target) > 2 else target[1]
        point = [float(target[0]), 0.0, float(z)]
        self.calls.append(point)
        self.world.pos = point
        return {"ok": True, "arrived": True}


class _FalseWalk(object):
    """人有往静态点走，但固定谎报失败。short 是离请求点还差的格数。"""

    def __init__(self, world, short=0.5):
        self.world = world
        self.short = float(short)
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        z = target[2] if len(target) > 2 else target[1]
        point = [float(target[0]), 0.0, float(z)]
        cur = self.world.pos
        cx = float(cur[0])
        cz = float(cur[2] if len(cur) > 2 else cur[1])
        dx, dz = point[0] - cx, point[2] - cz
        dist = math.hypot(dx, dz)
        if dist > self.short + 1e-9:
            scale = (dist - self.short) / dist
            landed = [cx + dx * scale, 0.0, cz + dz * scale]
        else:
            landed = [cx, 0.0, cz]
        self.world.pos = landed
        gap, point_gap = self._gaps(landed, point)
        self.calls.append({
            "arrive": float(arrive_dist),
            "ok": False,
            "gap": gap,
            "point_gap": point_gap,
        })
        return {"ok": False, "arrived": False}

    def _gaps(self, landed, point):
        tgt = None
        for unit in self.world.units:
            if unit.get("x") is None or not combat.get_kite_profile(unit):
                continue
            tgt = unit
            break
        if tgt is None:
            return None, None
        tx, tz = float(tgt["x"]), float(tgt["z"])
        return (
            math.hypot(landed[0] - tx, landed[2] - tz),
            math.hypot(point[0] - tx, point[2] - tz),
        )


class _StuckWalk(object):
    """走位插件直接失败，人停在原地。"""

    def __init__(self, world):
        self.world = world
        self.calls = []

    def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
        self.calls.append(float(arrive_dist))
        return {"ok": False, "arrived": False}


class _KiteWorld(object):
    """离线战场。攻击键会记账，附近读可以在躲开之后才判死，用来卡走A节奏。"""

    def __init__(self, units, hp=140, phase="day", kill_after=None,
                 punish_if_close=False, dur_per_click=1, vanish_on_kill=False):
        self.units = [dict(unit) for unit in units]
        self.hp = hp
        self.phase = phase
        self.pos = [0.0, 0.0, 0.0]
        self.kill_after = kill_after
        self.punish_if_close = punish_if_close
        self.pending_swing = False
        self.hits = 0
        self.taps = []
        self.sleeps = []
        self.drops = []
        self.converted = False
        self.on_attack = None
        self.inventory = {"spear": 1, "armorwood": 1}
        self.equipped = {"prefab": "spear", "dur": 80}
        self.weapon_dur = 80
        self.dur_per_click = dur_per_click
        self.vanish_on_kill = vanish_on_kill
        self.bag_items = []
        self.body_armor = {"prefab": "armorwood", "dur": 90, "equip_slot": 2,
                           "bag_type": 3}

    def snapshot(self, include_units=True):
        rows = [dict(unit) for unit in self.units]
        equipped = dict(self.equipped) if isinstance(self.equipped, dict) else {"prefab": "spear"}
        spear = {"prefab": equipped.get("prefab") or "spear", "equip_slot": 1, "bag_type": 3}
        if self.weapon_dur is None:
            for key in ("dur", "durability", "left", "useLeft", "uses"):
                equipped.pop(key, None)
        else:
            equipped["dur"] = self.weapon_dur
            spear["dur"] = self.weapon_dur
        body = dict(self.body_armor) if self.body_armor else None
        equipped_items = [spear]
        if body:
            equipped_items.append(body)
        equipped_items.extend(dict(it) for it in self.bag_items)
        snap = {
            "scene_kind": "sandbox",
            "hp": self.hp,
            "health": self.hp,
            "time_phase": self.phase,
            "clock": {"phase": self.phase, "deg_to_night": 120},
            "position": list(self.pos),
            "inventory": dict(self.inventory),
            "equipped": equipped,
            "equipped_items": equipped_items,
            "inventory_items": [dict(it) for it in self.bag_items],
            "body_armor": body,
        }
        if include_units:
            snap["nearby"] = rows
            snap["hostiles"] = [dict(unit) for unit in rows if unit.get("hostile")]
        return snap

    def read(self, units=True, inventory=False):
        if units:
            self._resolve_read()
        return self.snapshot(include_units=units)

    def read_fast(self):
        return self.read(units=False)

    def read_nearby(self):
        return self.read(units=True)

    def tap(self, x, y):
        self.taps.append((int(x), int(y)))
        if (int(x), int(y)) != combat.ATTACK_BTN:
            return
        self.hits += 1
        if self.weapon_dur is not None and self.dur_per_click:
            self.weapon_dur = self.weapon_dur - self.dur_per_click
            if self.weapon_dur < 0:
                self.weapon_dur = 0
        self.pending_swing = True
        if self.on_attack is not None:
            self.on_attack(self)

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def clock(self):
        return {"phase": self.phase, "deg_to_night": 120}

    def _target(self):
        for unit in self.units:
            if unit.get("hostile") or combat.get_kite_profile(unit):
                if combat._action_ids(unit) and 9 in combat._action_ids(unit):
                    continue
                return unit
        return None

    def _resolve_read(self):
        if self.punish_if_close and self.pending_swing:
            self.pending_swing = False
            tgt = self._target()
            if tgt is not None and tgt.get("x") is not None:
                dist = math.hypot(self.pos[0] - float(tgt["x"]),
                                  self.pos[2] - float(tgt["z"]))
                if dist < 3.0:
                    self.hp = max(0.0, self.hp - 20)
        if self.converted or not self.kill_after or self.hits < self.kill_after:
            return
        tgt = self._target()
        pos = (0.0, 0.0)
        if tgt is not None:
            pos = (float(tgt.get("x") or 0.0), float(tgt.get("z") or 0.0))
            if self.vanish_on_kill:
                self.units = [unit for unit in self.units if unit.get("id") != tgt.get("id")]
            else:
                tgt["dead"] = True
                tgt["alive"] = False
                tgt["hp"] = 0
        for prefab, dx in self.drops:
            self.units.append({
                "id": "drop-%s" % prefab,
                "prefab": prefab,
                "actions": [9],
                "x": pos[0] + dx,
                "z": pos[1],
                "dist": 1.0,
            })
        self.converted = True


def _kite_skill(world, **over):
    opts = dict(
        tap_fn=world.tap,
        read_fast_fn=world.read_fast,
        read_nearby_fn=world.read_nearby,
        move_skill=_KiteMove(world),
        equip_skill=_EquipRecorder(),
        sleep_fn=world.sleep,
        clock_fn=world.clock,
    )
    opts.update(over)
    return combat.KiteCombatSkill(**opts)


class KiteProfileTests(unittest.TestCase):
    def test_core_creatures_keep_their_rhythm(self):
        cases = {
            "tallbird": "打1躲1",
            "frog": "打1躲1",
            "ds_tallbird_basic": "打1躲1",
            "hound": "打2躲1",
            "pigman": "打2躲1",
            "leif_lumpy_build": "打3躲1",
            "beefalo": "打5走1",
            "koalefant_summer": "打5走1",
            "spider": "连击压制",
        }
        for name, label in cases.items():
            profile = combat.get_kite_profile(name)
            self.assertIsNotNone(profile, name)
            self.assertEqual(profile["label"], label, name)
        warrior = combat.get_kite_profile("spider_warrior")
        self.assertEqual(warrior["label"], "打1躲1")
        self.assertNotEqual(warrior["label"], combat.get_kite_profile("spider")["label"])
        self.assertIsNone(combat.get_kite_profile("rabbit"))
        self.assertIsNone(combat.get_kite_profile(None))
        self.assertIsNone(combat.get_kite_profile({"prefab": "evergreen"}))

    def test_profile_numbers_stay_inside_the_asked_ranges(self):
        spider = combat.get_kite_profile("spider")
        self.assertEqual(spider["hits"], 4)
        self.assertEqual(spider["dodge_dist"], 0.0)
        self.assertFalse(spider["bait_first"])
        self.assertEqual(spider["max_pack"], 2)
        self.assertAlmostEqual(spider["swing_sleep"], 0.52)
        for name in ("tallbird", "frog", "merm", "tentacle", "spider_warrior"):
            row = combat.get_kite_profile(name)
            self.assertEqual(row["hits"], 1, name)
            self.assertTrue(row["bait_first"], name)
            self.assertEqual(row["max_pack"], 1, name)
            self.assertGreaterEqual(row["dodge_dist"], 3.8, name)
            self.assertLessEqual(row["dodge_dist"], 4.5, name)
        for name in (
            "hound", "firehound", "icehound", "pigman", "pig",
            "pigguard", "pig_guard", "knight",
        ):
            row = combat.get_kite_profile(name)
            self.assertEqual(row["hits"], 2, name)
            self.assertEqual(row["label"], "打2躲1", name)
            self.assertEqual(row["max_pack"], 2, name)
            self.assertAlmostEqual(row["swing_sleep"], 0.55, name)
            self.assertGreaterEqual(row["dodge_dist"], 3.6, name)
            self.assertLessEqual(row["dodge_dist"], 4.2, name)
        for name in ("leif", "leif_sparse", "leif_lumpy", "treeguard", "catcoon"):
            row = combat.get_kite_profile(name)
            self.assertEqual(row["label"], "打3躲1", name)
            self.assertEqual(row["hits"], 3, name)
            self.assertEqual(row["max_pack"], 1, name)
            self.assertAlmostEqual(row["swing_sleep"], 0.52, name)
            self.assertGreaterEqual(row["dodge_dist"], 4.5, name)
            self.assertLessEqual(row["dodge_dist"], 5.0, name)
        for name in ("beefalo", "koalefant_summer", "koalefant_winter", "koalefant"):
            row = combat.get_kite_profile(name)
            self.assertEqual(row["hits"], 5, name)
            self.assertEqual(row["herd_radius"], 14.0, name)
            self.assertEqual(row["dodge_dist"], 4.8, name)
            self.assertAlmostEqual(row["dodge_wait_s"], 0.55, name)
            self.assertAlmostEqual(row["swing_sleep"], 0.50, name)
            self.assertTrue(row["bait_poke"], name)
            self.assertGreaterEqual(row["dodge_dist"], 4.6, name)
            self.assertLessEqual(row["dodge_dist"], 4.8, name)
        small = (
            "spider", "frog", "merm", "spider_warrior", "hound", "firehound",
            "icehound", "pigman", "pig", "pigguard", "pig_guard", "catcoon",
        )
        for name in small:
            row = combat.get_kite_profile(name)
            self.assertAlmostEqual(row["attack_range"], 1.2, msg=name)
        large = (
            "tallbird", "tentacle", "knight", "leif", "leif_sparse", "leif_lumpy",
            "treeguard", "beefalo", "koalefant_summer", "koalefant_winter", "koalefant",
        )
        for name in large:
            row = combat.get_kite_profile(name)
            self.assertAlmostEqual(row["attack_range"], 1.5, msg=name)
        expected_swing = {
            "打1躲1": 0.65,
            "打2躲1": 0.55,
            "打3躲1": 0.52,
            "打5走1": 0.50,
            "连击压制": 0.52,
        }
        for name, row in combat.KITE_PROFILES.items():
            label = row["label"]
            self.assertIn(label, expected_swing, name)
            self.assertAlmostEqual(row["swing_sleep"], expected_swing[label], msg=name)
            if int(row["hits"]) == 1:
                self.assertEqual(label, "打1躲1", name)
                self.assertAlmostEqual(row["swing_sleep"], 0.65, name)
            else:
                self.assertGreaterEqual(row["swing_sleep"], 0.50, name)
                self.assertLessEqual(row["swing_sleep"], 0.55, name)
        self.assertGreaterEqual(combat.KITE_MAX_CYCLES, 14)
        for name in ("pig", "pigman"):
            self.assertTrue(combat.get_kite_profile(name)["bait_poke"], name)
        for name in ("tallbird", "hound", "spider", "pigguard", "leif"):
            self.assertFalse(combat.get_kite_profile(name)["bait_poke"], name)

    def test_one_hit_kite_waits_inside_the_spear_swing(self):
        for name in ("frog", "tallbird"):
            row = combat.get_kite_profile(name)
            self.assertEqual(row["hits"], 1, name)
            self.assertEqual(row["label"], "打1躲1", name)
            self.assertAlmostEqual(row["swing_sleep"], 0.65, msg=name)
            self.assertGreaterEqual(row["attack_range"], 1.2, name)
            self.assertLessEqual(row["attack_range"], 1.5, name)

    def test_prefix_fallback_does_not_steal_a_different_rhythm(self):
        self.assertEqual(combat.get_kite_profile("leif_unknown")["label"], "打3躲1")
        self.assertEqual(combat.get_kite_profile("treeguard_alt")["label"], "打3躲1")
        self.assertEqual(combat.get_kite_profile("koalefant_young")["label"], "打5走1")
        self.assertEqual(combat.get_kite_profile("beefalo_herd")["label"], "打5走1")
        self.assertEqual(combat.get_kite_profile("spider_warrior_2")["label"], "打1躲1")
        self.assertIsNone(combat.get_kite_profile("beefalowool"))
        self.assertIsNone(combat.get_kite_profile("tallbirdnest"))
        self.assertFalse(combat.kite_target_matches("spider_warrior", "spider"))
        self.assertTrue(combat.kite_target_matches("koalefant_summer", "koalefant"))

    def test_newhome_engine_prefabs_keep_their_rhythm(self):
        pig = combat.get_kite_profile({"prefab": "pig_build"})
        self.assertIsNotNone(pig)
        self.assertEqual(pig["label"], "打2躲1")
        self.assertEqual(pig["hits"], 2)
        self.assertEqual(pig["dodge_dist"], 4.0)
        self.assertAlmostEqual(pig["dodge_wait_s"], 0.45)
        self.assertAlmostEqual(pig["swing_sleep"], 0.55)
        self.assertTrue(pig["bait_poke"])
        self.assertTrue(pig["bait_first"])
        self.assertEqual(pig["max_pack"], 2)
        self.assertIn("meat", pig["loot"])
        self.assertIn("pigskin", pig["loot"])
        bare = combat.get_kite_profile("pig")
        self.assertEqual(bare["label"], "打2躲1")
        self.assertEqual(bare["hits"], 2)
        self.assertEqual(bare["loot"], pig["loot"])

        guard = combat.get_kite_profile({"prefab": "pig_guard_build"})
        self.assertEqual(guard["label"], "打2躲1")
        self.assertEqual(guard["hits"], 2)
        self.assertEqual(guard["dodge_dist"], combat.get_kite_profile("pigguard")["dodge_dist"])
        self.assertAlmostEqual(guard["swing_sleep"], 0.55)
        self.assertAlmostEqual(
            guard["swing_sleep"],
            combat.get_kite_profile("pigguard")["swing_sleep"],
        )
        self.assertEqual(guard["loot"], ("meat", "pigskin"))

        warrior = combat.get_kite_profile({"prefab": "spider_warrior_build"})
        self.assertEqual(warrior["label"], "打1躲1")
        self.assertEqual(warrior["hits"], 1)
        spider = combat.get_kite_profile({"prefab": "spider_basic"})
        self.assertEqual(spider["label"], "连击压制")
        self.assertNotEqual(warrior["label"], spider["label"])

        self.assertEqual(combat.get_kite_profile({"prefab": "frog_build"})["label"], "打1躲1")
        self.assertEqual(combat.get_kite_profile({"prefab": "hound_build"})["label"], "打2躲1")
        self.assertEqual(combat.get_kite_profile({"prefab": "beefalo_build"})["label"], "打5走1")
        # 短前缀不能把战士拐成普通蜘蛛，也不能把守卫拐成普通猪人。
        self.assertEqual(combat.get_kite_profile("spider_warrior_2")["label"], "打1躲1")
        self.assertEqual(combat.get_kite_profile("pig_guard_elite")["dodge_dist"], 3.9)
        self.assertEqual(combat.get_kite_profile("pig_herd")["dodge_dist"], 4.0)

    def test_static_buildings_are_not_kite_targets_or_pack_fighters(self):
        names = (
            "pig_house", "pig_head", "tallbird_egg", "spider_cocoon",
            "merm_house", "frogprince_statue",
        )
        static_rows = []
        for i, name in enumerate(names):
            self.assertIsNone(combat.get_kite_profile(name), name)
            self.assertFalse(combat._is_fighter(name), name)
            unit = {
                "prefab": name,
                "id": 100 + i,
                "actions": [22, 54, 328],
                "x": 2.0 + i,
                "z": 1.0,
                "dist": 3.0,
            }
            self.assertIsNone(combat.get_kite_profile(unit), name)
            self.assertFalse(combat._is_fighter(unit), name)
            tagged = dict(unit, hostile=True, id=200 + i)
            self.assertIsNone(combat.get_kite_profile(tagged), name)
            self.assertFalse(combat._is_fighter(tagged), name)
            static_rows.append(unit)
            static_rows.append(tagged)
        house = {"prefab": "pig_house", "actions": [22, 54, 328], "id": 1, "dist": 2.0}
        self.assertIsNone(combat.get_kite_profile(house))
        self.assertFalse(combat._is_fighter(house))
        obs = {
            "position": [0.0, 0.0, 0.0],
            "nearby": static_rows + [house],
            "hostiles": list(static_rows) + [house],
        }
        self.assertEqual(combat._pack_count(obs), 0)

        live = (
            "pig_build", "pig_guard_build", "spider_build", "ds_tallbird_basic",
        )
        fighters = []
        for i, name in enumerate(live):
            self.assertIsNotNone(combat.get_kite_profile(name), name)
            bare = {"prefab": name, "id": 400 + i, "x": 1.0, "z": 1.0, "dist": 2.0}
            self.assertIsNotNone(combat.get_kite_profile(bare), name)
            self.assertTrue(combat._is_fighter(bare), name)
            unit = {
                "prefab": name,
                "id": 300 + i,
                "cls": "UnitCreature",
                "actions": [6, 12, 61],
                "x": 4.0,
                "z": 0.0,
                "dist": 4.0,
            }
            self.assertIsNotNone(combat.get_kite_profile(unit), name)
            self.assertTrue(combat._is_fighter(unit), name)
            fighters.append(unit)
        silent_pig = {"prefab": "pig_build", "actions": [22, 54, 328], "id": 9}
        self.assertIsNone(combat.get_kite_profile(silent_pig))
        angry_pig = dict(silent_pig, hostile=True, id=10, actions=[22, 54, 328])
        self.assertIsNotNone(combat.get_kite_profile(angry_pig))
        self.assertTrue(combat._is_fighter(angry_pig))
        self.assertIsNotNone(combat.get_kite_profile({"prefab": "pig_build", "actions": []}))
        mixed = {
            "position": [0.0, 0.0, 0.0],
            "nearby": static_rows + fighters,
            "hostiles": list(static_rows) + fighters,
        }
        self.assertEqual(combat._pack_count(mixed), len(fighters))
        self.assertEqual(combat.KITE_PROFILES["spider"]["max_pack"], 2)

    def test_select_best_weapon_skips_broken_and_keeps_priority(self):
        self.assertEqual(combat.WEAPON_PRIORITY[0], "hambat")
        self.assertEqual(combat.HELMET_PREFABS[0], "footballhat")
        self.assertEqual(
            combat.select_best_weapon({"inventory": {"axe": 1, "hambat": 1}}),
            "hambat",
        )
        broken = {
            "equipped": {"prefab": "goldenaxe", "dur": 0},
            "inventory": {"spear": 1, "hambat": 1},
            "inventory_items": [
                {"prefab": "hambat", "dur": 0},
                {"prefab": "spear", "dur": 40},
            ],
        }
        self.assertEqual(combat.select_best_weapon(broken), "spear")
        self.assertIsNone(combat.select_best_weapon(
            {"equipped": {"prefab": "axe", "dur": 0}}))
        self.assertIsNone(combat.select_best_weapon(None))


class PlanKiteDodgeTests(unittest.TestCase):
    def test_straight_retreat_is_away_from_the_target(self):
        got = combat.plan_kite_dodge((0.0, 0.0), (8.0, 0.0), 4.0)
        self.assertAlmostEqual(got[0], -4.0, places=2)
        self.assertAlmostEqual(got[1], 0.0, places=2)
        north = combat.plan_kite_dodge([0.0, 0.0, 0.0], [0.0, 0.0, 6.0], 3.0)
        self.assertAlmostEqual(north[0], 0.0, places=2)
        self.assertAlmostEqual(north[1], -3.0, places=2)
        self.assertIsNone(combat.plan_kite_dodge(None, (1.0, 0.0), 4.0))

    def test_hazard_behind_or_second_mob_forces_a_sidestep(self):
        straight = combat.plan_kite_dodge((0.0, 0.0), (8.0, 0.0), 4.0)
        blocked = combat.plan_kite_dodge(
            (0.0, 0.0), (8.0, 0.0), 4.0,
            hazards=[{"x": -4.0, "z": 0.0, "prefab": "pond"}],
        )
        self.assertGreater(abs(blocked[1]), 1.0)
        self.assertGreater(
            math.hypot(blocked[0] - straight[0], blocked[1] - straight[1]), 1.0)
        # 正后方、+z 侧 45° 和 +z 侧 90° 都堵住，只能往 -z 闪。
        side = combat.plan_kite_dodge((0.0, 0.0), (8.0, 0.0), 4.0, hazards=[
            {"x": -4.0, "z": 0.0, "prefab": "pond"},
            {"x": -2.8, "z": 2.8, "prefab": "hound"},
            {"x": 0.0, "z": 4.0, "prefab": "spiderden"},
        ])
        self.assertLess(side[1], -1.0)
        self.assertAlmostEqual(math.hypot(side[0], side[1]), 4.0, places=1)
        self.assertGreater(math.hypot(side[0] + 2.8, side[1] - 2.8), 2.6)


class KiteCombatSkillTests(unittest.TestCase):
    def _tallbird(self):
        world = _KiteWorld(
            [_unit("tallbird", 6.0, 6.0, 0.0, uid=1)],
            kill_after=2, punish_if_close=True,
        )
        world.units[0]["hostile"] = True
        return world

    def test_tallbird_baits_then_hits_once_and_takes_no_damage(self):
        world = self._tallbird()
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=world.units[0])
        self.assertTrue(got.ok, got)
        self.assertTrue(got.delta["killed"])
        self.assertEqual(got.delta["pattern"], "打1躲1")
        self.assertEqual(got.delta["target"], "tallbird")
        self.assertEqual(got.delta["damage_taken"], 0)
        self.assertEqual(world.hp, 140)
        self.assertEqual(_rhythm(skill.trace), [
            "approach:bait", "dodge:bait",
            "approach:strike", "hit", "dodge:kite",
            "approach:strike", "hit", "dodge:kite",
        ])
        self.assertEqual(got.delta["clicks"], 2)
        self.assertEqual(got.delta["hits_landed"], 2)
        self.assertEqual(got.delta["dur_start"] - got.delta["dur_now"], 2)
        self.assertGreaterEqual(got.delta["dodges"], 3)

    def test_beefalo_five_step_and_refuses_a_nearby_herd(self):
        world = _KiteWorld(
            [_unit("beefalo", 7.0, 7.0, 0.0, uid=3)],
            kill_after=5,
        )
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.delta["pattern"], "打5走1")
        self.assertEqual(got.delta["clicks"], 6)
        self.assertEqual(got.delta["hits_landed"], 6)
        self.assertEqual(_rhythm(skill.trace), [
            "approach:bait", "hit", "dodge:bait",
            "approach:strike", "hit", "hit", "hit", "hit", "hit", "dodge:kite",
        ])
        hits = [row for row in skill.trace if row.get("op") == "hit"]
        self.assertEqual(hits[0].get("kind"), "bait_poke")
        self.assertTrue(all(row.get("kind") != "bait_poke" for row in hits[1:]))

        herd = _KiteWorld([
            _unit("beefalo", 5.0, 5.0, 0.0, uid=3),
            _unit("beefalo", 13.0, 0.0, 13.0, uid=4),
        ])
        taps = []
        skill = _kite_skill(herd, tap_fn=lambda x, y: taps.append((x, y)))
        refused = skill.execute(snap=herd.snapshot(), target=dict(herd.units[0]))
        self.assertFalse(refused.ok)
        self.assertEqual(refused.code, "HERD")
        self.assertIn("同类", refused.reason)
        self.assertEqual(taps, [])
        self.assertEqual(refused.delta["clicks"], 0)
        self.assertEqual(refused.delta["hits_landed"], 0)

    def test_spider_combos_without_dodging_and_aborts_on_three_reinforcements(self):
        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=1)],
            kill_after=1,
        )
        world.units[0]["hostile"] = True
        seen = {"fast": [], "nearby": []}

        def read_fast():
            seen["fast"].append(world.hits)
            return world.read_fast()

        def read_nearby():
            seen["nearby"].append(world.hits)
            return world.read_nearby()

        skill = _kite_skill(
            world, read_fast_fn=read_fast, read_nearby_fn=read_nearby,
        )
        got = skill.execute(snap=world.snapshot())
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertTrue(got.delta["killed"])
        self.assertEqual(got.delta["pattern"], "连击压制")
        self.assertEqual(got.delta["clicks"], 4)
        self.assertEqual(got.delta["hits_landed"], 4)
        self.assertEqual(got.delta["cycles"], 1)
        self.assertEqual(got.delta["dodges"], 0)
        self.assertEqual(_rhythm(skill.trace), ["hit", "hit", "hit", "hit"])
        self.assertFalse(any(row.get("op") == "dodge" for row in skill.trace))
        self.assertEqual([n for n in seen["fast"] if n % 4], [], seen["fast"])
        self.assertEqual([n for n in seen["nearby"] if n % 4], [], seen["nearby"])
        self.assertIn(4, seen["nearby"])

        packed = _KiteWorld([_unit("spider", 1.2, 1.2, 0.0, uid=1)])
        packed.units[0]["hostile"] = True
        packed_seen = {"fast": [], "nearby": []}

        def packed_fast():
            packed_seen["fast"].append(packed.hits)
            return packed.read_fast()

        def packed_nearby():
            packed_seen["nearby"].append(packed.hits)
            return packed.read_nearby()

        def reinforce(world):
            if world.hits < 1 or len(world.units) > 1:
                return
            for idx, xz in enumerate(((1.0, 1.0), (-1.0, 1.2), (0.4, -1.1)), start=2):
                packed.units.append({
                    "prefab": "spider", "id": idx, "hostile": True,
                    "dist": 2.0, "x": xz[0], "z": xz[1],
                })

        packed.on_attack = reinforce
        skill = _kite_skill(
            packed, read_fast_fn=packed_fast, read_nearby_fn=packed_nearby,
        )
        fled = skill.execute(snap=packed.snapshot())
        self.assertFalse(fled.ok)
        self.assertEqual(fled.code, "FLEE_ABORT")
        self.assertIn("增援", fled.reason)
        self.assertFalse(fled.delta["killed"])
        self.assertEqual(fled.delta["dodges"], 0)
        self.assertEqual(fled.delta["clicks"], 4)
        self.assertEqual(fled.delta["hits_landed"], 4)
        self.assertEqual(len(packed.taps), 4)
        self.assertNotIn("dodge:kite", _rhythm(skill.trace))
        self.assertEqual(
            [n for n in packed_seen["fast"] if n % 4], [], packed_seen["fast"],
        )
        self.assertEqual(
            [n for n in packed_seen["nearby"] if n % 4], [], packed_seen["nearby"],
        )

    def test_hp_at_flee_line_aborts_immediately(self):
        world = _KiteWorld([_unit("tallbird", 6.0, 6.0, 0.0, uid=9)])
        world.units[0]["hostile"] = True

        def drop(world):
            world.hp = 65

        world.on_attack = drop
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("血量熔断", got.reason)
        self.assertLessEqual(got.delta["hp"], 65)
        self.assertEqual(got.delta["clicks"], 1)
        self.assertEqual(got.delta["hits_landed"], 1)
        self.assertEqual(got.delta["damage_taken"], 75)
        self.assertEqual(_rhythm(skill.trace), [
            "approach:bait", "dodge:bait", "approach:strike", "hit", "dodge:kite",
        ])
        self.assertNotIn("dodge:flee", _rhythm(skill.trace))
        self.assertEqual(got.delta["dodges"], 2)
        self.assertEqual(len(world.taps), 1)

    def test_pack_count_skips_neutrals_and_counts_angry_bees(self):
        def row(prefab, uid, **extra):
            unit = _unit(prefab, 3.0, 1.0, 1.0, uid=uid)
            unit.update(extra)
            return unit

        neutrals = [
            row("rabbit_build", 1, hostile=True, cls="UnitCreature", actions=[6, 61]),
            row("butterfly_basic", 2, hostile=True, cls="UnitCreature",
                actions=[6, 45, 61, 125]),
            row("crow_build", 3, hostile=True, cls="UnitCreature", actions=[6]),
            row("flowers", 4, hostile=True),
            row("robin_build", 5, cls="UnitCreature", actions=[61, 125, 6]),
            row("puffin", 6, hostile=True, cls="UnitCreature", actions=[6]),
            row("bee_build", 7, hostile=True, cls="UnitCreature", actions=[6]),
        ]
        obs = {"position": [0.0, 0.0, 0.0], "nearby": neutrals, "hostiles": list(neutrals)}
        self.assertEqual(combat._pack_count(obs), 0)
        angry = row("bee_angry_build", 8, cls="UnitCreature", actions=[6, 12])
        pig = row("pig_build", 9, cls="UnitCreature", actions=[6, 12, 61, 125, 259])
        obs["nearby"] = neutrals + [angry, pig]
        self.assertEqual(combat._pack_count(obs), 2)
        dead = row("bee_angry_build", 10, dead=True, actions=[6], cls="UnitCreature")
        self.assertEqual(combat._pack_count({
            "position": [0.0, 0.0, 0.0], "nearby": [dead],
        }), 0)

    def test_single_pig_build_kites_past_neutrals(self):
        pig = _unit("pig_build", 6.0, 6.0, 0.0, uid=1)
        pig["cls"] = "UnitCreature"
        pig["actions"] = [6, 12, 61, 125, 259]
        neutrals = []
        for uid, prefab, xz in (
            (11, "rabbit_build", (2.0, 0.5)),
            (12, "butterfly_basic", (-1.2, 1.0)),
            (13, "crow_build", (0.4, 2.2)),
            (14, "flowers", (1.5, -0.8)),
            (15, "robin_build", (-1.6, -0.4)),
            (16, "puffin", (0.8, -1.4)),
            (17, "bee_build", (-2.0, 0.6)),
        ):
            unit = _unit(prefab, 2.0, xz[0], xz[1], uid=uid)
            unit["hostile"] = True
            unit["cls"] = "UnitCreature"
            unit["actions"] = [6, 61, 125]
            neutrals.append(unit)
        world = _KiteWorld([pig] + neutrals, kill_after=2)
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertNotEqual(got.code, "PACK_LIMIT")
        self.assertTrue(got.delta["killed"])
        self.assertEqual(got.delta["pattern"], "打2躲1")
        self.assertEqual(got.delta["target"], "pig")
        self.assertEqual(got.delta["clicks"], 3)
        self.assertEqual(got.delta["hits_landed"], 3)
        self.assertEqual(_rhythm(skill.trace), [
            "approach:bait", "hit", "dodge:bait",
            "approach:strike", "hit", "hit", "dodge:kite",
        ])
        hits = [row for row in skill.trace if row.get("op") == "hit"]
        self.assertEqual(hits[0].get("kind"), "bait_poke")

    def test_harmless_bystanders_do_not_trip_pack_limit(self):
        frog = _unit("frog", 6.0, 6.0, 0.0, uid=1)
        frog["hostile"] = True
        frog["cls"] = "UnitCreature"
        frog["actions"] = [6]
        bystanders = []
        for uid, prefab, xz in (
            (21, "buzzard_build", (1.2, 0.4)),
            (22, "grassgecko", (-0.6, 1.1)),
            (23, "mole_build", (0.5, -1.2)),
        ):
            unit = _unit(prefab, 2.0, xz[0], xz[1], uid=uid)
            unit["hostile"] = True
            unit["cls"] = "UnitCreature"
            unit["actions"] = [6, 61]
            bystanders.append(unit)
            self.assertTrue(combat._is_pack_bystander(unit), prefab)
        world = _KiteWorld([frog] + bystanders, kill_after=2)
        obs = world.snapshot()
        self.assertEqual(combat._pack_count(obs), 1)
        skill = _kite_skill(world)
        got = skill.execute(snap=obs, target=dict(world.units[0]))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertNotEqual(got.code, "PACK_LIMIT")
        self.assertTrue(got.delta["killed"])
        self.assertEqual(got.delta["target"], "frog")
        waits = [row["s"] for row in skill.trace if row.get("op") == "wait"]
        self.assertIn(0.65, waits)
        self.assertNotIn(0.12, waits)
        self.assertNotIn(0.24, waits)
        self.assertNotIn(0.15, waits)
        hound = _unit("hound", 3.0, 2.0, 1.0, uid=30)
        hound["hostile"] = True
        packed = {
            "position": [0.0, 0.0, 0.0],
            "nearby": [frog, hound],
            "hostiles": [frog, hound],
        }
        self.assertGreater(combat._pack_count(packed), 1)

    def test_bait_poke_waits_for_the_hit_frame(self):
        world = _KiteWorld([_unit("pig", 6.0, 6.0, 0.0, uid=1)], kill_after=99)
        skill = _kite_skill(world)
        profile = dict(combat.get_kite_profile("pig"))
        profile["swing_sleep"] = 0.18
        ok, err = skill._bait(world.snapshot(), dict(world.units[0]), profile, 0.0)
        self.assertTrue(ok, err)
        waits = [row["s"] for row in skill.trace if row.get("op") == "wait"]
        self.assertTrue(waits)
        self.assertGreaterEqual(waits[0], 0.65)
        self.assertAlmostEqual(waits[0], max(0.65, 0.18))
        self.assertNotAlmostEqual(waits[0], 0.18)
        self.assertEqual(
            [row for row in skill.trace if row.get("op") == "hit"][0].get("kind"),
            "bait_poke",
        )
        long_swing = _kite_skill(world)
        profile["swing_sleep"] = 0.72
        ok, err = long_swing._bait(
            world.snapshot(), dict(world.units[0]), profile, 0.0,
        )
        self.assertTrue(ok, err)
        long_waits = [row["s"] for row in long_swing.trace if row.get("op") == "wait"]
        self.assertGreaterEqual(long_waits[0], 0.65)
        self.assertAlmostEqual(long_waits[0], max(0.65, 0.72))
        self.assertAlmostEqual(long_waits[0], 0.72)

    def test_neutral_bait_poke_then_burst_then_dodge(self):
        cases = (
            ("beefalo", 7.0, 5, 4.8, 1.5, 0.55),
            ("koalefant", 8.0, 5, 4.8, 1.5, 0.55),
            ("pig", 6.0, 2, 4.0, 1.2, 0.45),
        )
        for name, dist, hits, dodge_dist, reach, wait_s in cases:
            world = _KiteWorld(
                [_unit(name, dist, dist, 0.0, uid=1)],
                kill_after=hits + 1,
            )
            skill = _kite_skill(world)
            got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
            self.assertTrue(got.ok, got.reason)
            self.assertEqual(combat.get_kite_profile(name)["dodge_dist"], dodge_dist, name)
            self.assertEqual(got.delta["clicks"], hits + 1, name)
            self.assertEqual(got.delta["hits_landed"], hits + 1, name)
            rhythm = _rhythm(skill.trace)
            self.assertEqual(rhythm[:3], ["approach:bait", "hit", "dodge:bait"], name)
            self.assertEqual(rhythm[3], "approach:strike", name)
            self.assertEqual(rhythm[4:4 + hits], ["hit"] * hits, name)
            self.assertEqual(rhythm[4 + hits], "dodge:kite", name)
            poked = [row for row in skill.trace if row.get("op") == "hit"][0]
            self.assertEqual(poked.get("kind"), "bait_poke", name)
            bait = next(
                row for row in skill.trace
                if row.get("op") == "approach" and row.get("kind") == "bait"
            )
            stood = math.hypot(bait["x"] - dist, bait["z"] - 0.0)
            self.assertAlmostEqual(stood, reach, places=2, msg=name)
            waits = [row["s"] for row in skill.trace if row.get("op") == "wait"]
            swing = combat.get_kite_profile(name)["swing_sleep"]
            self.assertGreaterEqual(waits[0], 0.65, msg=name)
            self.assertAlmostEqual(waits[0], max(0.65, swing), msg=name)
            self.assertNotAlmostEqual(waits[0], 0.18, msg=name)
            self.assertAlmostEqual(waits[1], wait_s, msg=name)
            self.assertEqual(waits.count(0.15), 1, name)
            self.assertNotIn(0.24, waits, name)
            self.assertLess(swing, 0.60, name)

    def test_combo_tail_buffer_only_when_swing_is_short_of_the_hit_frame(self):
        """连击且 swing < 0.60 才补 0.15s。单刀、已够长、连击压制都不补。"""

        def waits_for(prefab, **skill_over):
            world = _KiteWorld(
                [_unit(prefab, 4.0, 4.0, 0.0, uid=1)],
                kill_after=99,
            )
            world.units[0]["hostile"] = True
            skill = _kite_skill(world, max_cycles=1, **skill_over)
            got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
            waits = [row["s"] for row in skill.trace if row.get("op") == "wait"]
            return got, waits

        def assert_waits(got, waits, want):
            self.assertFalse(got.ok)
            self.assertEqual(got.code, "FLEE_ABORT")
            self.assertEqual(len(waits), len(want), waits)
            for idx, (left, right) in enumerate(zip(waits, want)):
                self.assertAlmostEqual(left, right, msg=(idx, waits))

        got, waits = waits_for("hound")
        assert_waits(got, waits, [0.42, 0.55, 0.55, 0.15, 0.42])
        got, waits = waits_for("leif")
        assert_waits(got, waits, [0.70, 0.52, 0.52, 0.52, 0.15, 0.70])
        got, waits = waits_for("frog")
        assert_waits(got, waits, [0.40, 0.65, 0.40])
        self.assertNotIn(0.15, waits)
        got, waits = waits_for("hound", hits=1)
        assert_waits(got, waits, [0.42, 0.55, 0.42])

        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=1)],
            kill_after=4,
        )
        world.units[0]["hostile"] = True
        skill = _kite_skill(world, max_cycles=1)
        got = skill.execute(snap=world.snapshot())
        self.assertTrue(got.ok, got)
        spider_waits = [row["s"] for row in skill.trace if row.get("op") == "wait"]
        self.assertEqual(len(spider_waits), 4, spider_waits)
        for item in spider_waits:
            self.assertAlmostEqual(item, 0.52)
        self.assertTrue(all(abs(item - 0.15) > 1e-9 for item in spider_waits))

        saved = combat.KITE_PROFILES["hound"]["swing_sleep"]
        try:
            combat.KITE_PROFILES["hound"]["swing_sleep"] = 0.60
            got, waits = waits_for("hound")
            assert_waits(got, waits, [0.42, 0.60, 0.60, 0.42])
            combat.KITE_PROFILES["hound"]["swing_sleep"] = 0.599
            got, waits = waits_for("hound")
            assert_waits(got, waits, [0.42, 0.599, 0.599, 0.15, 0.42])
        finally:
            combat.KITE_PROFILES["hound"]["swing_sleep"] = saved

    def test_kite_burst_checks_hp_only_after_dodge(self):
        world = _KiteWorld(
            [_unit("beefalo", 7.0, 7.0, 0.0, uid=3)],
            kill_after=99,
        )
        fast_reads = {"n": 0}
        hit_reads = []

        def read_fast():
            fast_reads["n"] += 1
            return world.read_fast()

        class _MarkMove(_KiteMove):
            def __init__(self, world):
                super(_MarkMove, self).__init__(world)
                self.dodge_reads = []

            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                if abs(float(arrive_dist) - 0.55) < 1e-9:
                    self.dodge_reads.append(fast_reads["n"])
                return super(_MarkMove, self).walk_to(
                    pos_fn, target, arrive_dist=arrive_dist, max_steps=max_steps,
                )

        move = _MarkMove(world)
        skill = _kite_skill(
            world, move_skill=move, read_fast_fn=read_fast, max_cycles=1,
        )
        checks = []
        orig = skill._hp_abort

        def wrapped(t0):
            checks.append({"hits": skill._hits, "dodges": skill._dodges})
            return orig(t0)

        skill._hp_abort = wrapped
        real_tap = world.tap

        def tap(x, y):
            hit_reads.append(fast_reads["n"])
            return real_tap(x, y)

        world.tap = tap
        skill.tap_fn = tap
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("轮次", got.reason)
        self.assertEqual(got.delta["clicks"], 6)
        self.assertEqual(got.delta["hits_landed"], 6)
        mid_burst = [row for row in checks if row["hits"] > 1 and row["dodges"] < 2]
        self.assertEqual(mid_burst, [])
        self.assertTrue(checks)
        self.assertGreaterEqual(checks[-1]["dodges"], 2)
        self.assertGreaterEqual(checks[-1]["hits"], 6)
        self.assertGreaterEqual(len(hit_reads), 6)
        self.assertGreaterEqual(len(move.dodge_reads), 2)
        # 轻捅之后、五刀连击的最后一刀之后，起步躲开前都不再读 fast。
        self.assertEqual(move.dodge_reads[0], hit_reads[0])
        self.assertEqual(move.dodge_reads[1], hit_reads[-1])

    def test_spider_burst_aborts_when_hp_breaks_after_the_round(self):
        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=1)],
            kill_after=99,
        )
        world.units[0]["hostile"] = True
        seen = {"fast": [], "nearby": []}

        def read_fast():
            seen["fast"].append(world.hits)
            return world.read_fast()

        def read_nearby():
            seen["nearby"].append(world.hits)
            return world.read_nearby()

        def drop(world):
            world.hp = 60

        world.on_attack = drop
        skill = _kite_skill(
            world, read_fast_fn=read_fast, read_nearby_fn=read_nearby,
        )
        got = skill.execute(snap=world.snapshot())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("血量熔断", got.reason)
        self.assertLessEqual(got.delta["hp"], skill.flee_hp)
        self.assertFalse(got.delta["killed"])
        self.assertEqual(got.delta["clicks"], 4)
        self.assertEqual(got.delta["hits_landed"], 4)
        self.assertEqual(got.delta["dodges"], 0)
        self.assertEqual(len(world.taps), 4)
        self.assertNotIn("dodge", _rhythm(skill.trace))
        self.assertEqual([n for n in seen["fast"] if n % 4], [], seen["fast"])
        self.assertEqual([n for n in seen["nearby"] if n % 4], [], seen["nearby"])

    def test_spider_continues_when_the_round_leaves_it_alive(self):
        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=1)],
            kill_after=8,
        )
        world.units[0]["hostile"] = True
        seen = {"fast": [], "nearby": []}

        def read_fast():
            seen["fast"].append(world.hits)
            return world.read_fast()

        def read_nearby():
            seen["nearby"].append(world.hits)
            return world.read_nearby()

        skill = _kite_skill(
            world, read_fast_fn=read_fast, read_nearby_fn=read_nearby,
        )
        got = skill.execute(snap=world.snapshot())
        self.assertTrue(got.ok, got)
        self.assertTrue(got.delta["killed"])
        self.assertEqual(got.delta["clicks"], 8)
        self.assertEqual(got.delta["hits_landed"], 8)
        self.assertEqual(got.delta["cycles"], 2)
        self.assertEqual(got.delta["dodges"], 0)
        self.assertEqual(_rhythm(skill.trace), ["hit"] * 8)
        self.assertEqual([n for n in seen["fast"] if n % 4], [], seen["fast"])
        self.assertEqual([n for n in seen["nearby"] if n % 4], [], seen["nearby"])
        self.assertIn(4, seen["fast"])
        self.assertIn(4, seen["nearby"])

    def test_twelve_hit_and_dodge_rounds_do_not_exhaust_cycles(self):
        self.assertGreaterEqual(combat.KITE_MAX_CYCLES, 14)
        world = _KiteWorld(
            [_unit("tallbird", 6.0, 6.0, 0.0, uid=1)],
            kill_after=12,
        )
        world.units[0]["hostile"] = True
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertTrue(got.ok, got.reason)
        self.assertTrue(got.delta["killed"])
        self.assertGreaterEqual(got.delta["cycles"], 12)
        self.assertNotIn("轮次", got.reason)
        self.assertEqual(got.delta["clicks"], 12)
        self.assertEqual(got.delta["hits_landed"], 12)

    def test_approach_succeeds_when_walk_lies_but_already_in_reach(self):
        # 插件报 ok=False，人却停在静态点外 0.5 格、离活怪仍 <= reach+0.5。
        world = self._tallbird()
        move = _FalseWalk(world, short=0.5)
        skill = _kite_skill(world, move_skill=move)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertTrue(got.ok, got)
        self.assertEqual(got.code, "OK")
        self.assertTrue(got.delta["killed"])
        self.assertEqual(got.delta["clicks"], 2)
        self.assertEqual(got.delta["hits_landed"], 2)
        self.assertEqual(got.delta["damage_taken"], 0)
        self.assertEqual(world.hp, 140)
        self.assertEqual(_rhythm(skill.trace), [
            "approach:bait", "dodge:bait",
            "approach:strike", "hit", "dodge:kite",
            "approach:strike", "hit", "dodge:kite",
        ])
        self.assertTrue(move.calls)
        self.assertTrue(all(row["ok"] is False for row in move.calls))
        baits = [row for row in move.calls if abs(row["arrive"] - 0.65) < 1e-9]
        strikes = [row for row in move.calls if abs(row["arrive"] - 0.35) < 1e-9]
        self.assertEqual(len(baits), 1)
        self.assertEqual(len(strikes), 2)
        for row in baits + strikes:
            self.assertIsNotNone(row["gap"])
            self.assertLessEqual(row["gap"], row["point_gap"] + 0.5 + 1e-6)
        dodges = [row for row in move.calls if abs(row["arrive"] - 0.55) < 1e-9]
        self.assertGreaterEqual(len(dodges), 3)
        need = max(2.6, 4.5 * 0.72)
        for row in dodges:
            self.assertGreaterEqual(row["gap"], need - 1e-6)

    def test_strike_and_bait_use_separate_arrive_tolerances(self):
        # 真机 frog：停在 2.45u 外点攻击，走近途中被后撤拉断，矛耐久不动。
        # strike 收到 0.35，bait 仍用 0.65。
        world = _KiteWorld(
            [_unit("frog", 6.0, 6.0, 0.0, uid=9)],
            kill_after=99,
        )
        world.units[0]["hostile"] = True

        class _ArriveMove(object):
            def __init__(self):
                self.arrives = []

            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                self.arrives.append(float(arrive_dist))
                return {"ok": True, "arrived": True}

        move = _ArriveMove()
        skill = _kite_skill(world, move_skill=move)
        unit = dict(world.units[0])
        reach = combat.get_kite_profile(unit)["attack_range"]
        self.assertTrue(skill._approach(unit, reach, "strike"))
        self.assertTrue(skill._approach(unit, reach, "bait"))
        self.assertEqual(len(move.arrives), 2)
        self.assertAlmostEqual(move.arrives[0], 0.35)
        self.assertAlmostEqual(move.arrives[1], 0.65)
        kinds = [
            row.get("kind") for row in skill.trace if row.get("op") == "approach"
        ]
        self.assertEqual(kinds, ["strike", "bait"])

    def test_approach_still_aborts_when_walk_fails_and_player_stays_far(self):
        world = _KiteWorld(
            [_unit("tallbird", 8.0, 8.0, 0.0, uid=21)],
            kill_after=2,
        )
        world.units[0]["hostile"] = True
        move = _StuckWalk(world)
        skill = _kite_skill(world, move_skill=move)
        unit = dict(world.units[0])
        reach = combat.get_kite_profile(unit)["attack_range"]
        self.assertFalse(skill._approach(unit, reach, "strike"))
        gap = math.hypot(world.pos[0] - float(unit["x"]), world.pos[2] - float(unit["z"]))
        self.assertGreater(gap, 6.0)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("贴近失败", got.reason)
        self.assertIn("熔断撤离", got.reason)
        self.assertEqual(got.delta["clicks"], 0)
        self.assertEqual(got.delta["hits_landed"], 0)
        self.assertEqual(world.taps, [])
        self.assertGreater(len(move.calls), 0)

    def test_defaults_keep_the_fight_hp_lines(self):
        skill = combat.KiteCombatSkill()
        self.assertEqual(skill.min_hp, combat.FIGHT_HP_MIN)
        self.assertEqual(skill.flee_hp, combat.FIGHT_FLEE_HP)
        self.assertEqual(combat.assess_kite_engagement.__defaults__[0], combat.FIGHT_HP_MIN)

    def test_vanish_without_durability_or_loot_is_not_a_kill(self):
        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=1)],
            kill_after=1, dur_per_click=0, vanish_on_kill=True,
        )
        world.units[0]["hostile"] = True
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "TARGET_LOST")
        self.assertIn("无击杀证据", got.reason)
        self.assertIs(got.delta["killed"], False)
        self.assertGreater(got.delta["clicks"], 0)
        self.assertEqual(got.delta["hits_landed"], 0)
        self.assertEqual(got.delta["dur_start"], got.delta["dur_now"])
        self.assertIn(combat.KITE_KILL_SETTLE_S, world.sleeps)

    def test_distant_loot_does_not_confirm_a_kill(self):
        world = _KiteWorld(
            [_unit("pig", 6.0, 6.0, 0.0, uid=1)],
            kill_after=3, dur_per_click=1, vanish_on_kill=True,
        )
        world.drops = [("meat", 10.0), ("pigskin", 9.0)]
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertFalse(got.ok, got.reason)
        self.assertEqual(got.code, "TARGET_LOST")
        self.assertIs(got.delta["killed"], False)
        self.assertGreaterEqual(got.delta["hits_landed"], combat.KITE_KILL_MIN_DUR_DROP)

    def test_vanish_with_durability_drop_and_nearby_loot_is_a_kill(self):
        world = _KiteWorld(
            [_unit("pig", 6.0, 6.0, 0.0, uid=1)],
            kill_after=3, dur_per_click=1, vanish_on_kill=True,
        )
        world.drops = [("meat", 0.2), ("pigskin", -0.3)]
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertTrue(got.ok, got.reason)
        self.assertIs(got.delta["killed"], True)
        self.assertEqual(
            got.delta["hits_landed"],
            got.delta["dur_start"] - got.delta["dur_now"],
        )
        self.assertGreaterEqual(got.delta["hits_landed"], combat.KITE_KILL_MIN_DUR_DROP)
        self.assertIn("点击", got.reason)
        self.assertIn("命中", got.reason)

    def _pig_vanish(self, drop, extra_units=(), drops=()):
        units = [_unit("pig", 6.0, 6.0, 0.0, uid=1)]
        units.extend(extra_units)
        world = _KiteWorld(units, kill_after=3, dur_per_click=0, vanish_on_kill=True)
        world.weapon_dur = 90

        def apply(world):
            if world.hits >= 1:
                world.weapon_dur = 90 - drop

        world.on_attack = apply
        world.drops = list(drops)
        return world

    def test_preexisting_twigs_do_not_confirm_a_kill(self):
        twig = {
            "prefab": "twigs", "id": "old-twig", "actions": [9],
            "x": 6.3, "z": 0.1, "dist": 0.4,
        }
        self.assertTrue(combat._is_ground_loot(twig))
        self.assertLess(
            math.hypot(6.3 - 6.0, 0.1 - 0.0), combat.KITE_KILL_LOOT_RADIUS,
        )
        world = self._pig_vanish(5, extra_units=(twig,))
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertIn(("id", "old-twig"), skill._loot_baseline)
        self.assertFalse(got.ok, got.reason)
        self.assertEqual(got.code, "TARGET_LOST")
        self.assertIs(got.delta["killed"], False)
        self.assertEqual(got.delta["hits_landed"], 5)

    def test_preexisting_pigskin_does_not_confirm_a_kill(self):
        skin = {
            "prefab": "pigskin", "id": "old-skin", "actions": [9],
            "x": 6.4, "z": 0.2, "dist": 0.5,
        }
        self.assertTrue(combat._is_ground_loot(skin))
        self.assertIn("pigskin", combat.get_kite_profile("pig")["loot"])
        self.assertLess(
            math.hypot(6.4 - 6.0, 0.2 - 0.0), combat.KITE_KILL_LOOT_RADIUS,
        )
        world = self._pig_vanish(5, extra_units=(skin,))
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertIn(("id", "old-skin"), skill._loot_baseline)
        self.assertFalse(got.ok, got.reason)
        self.assertEqual(got.code, "TARGET_LOST")
        self.assertIs(got.delta["killed"], False)
        self.assertEqual(got.delta["hits_landed"], 5)

    def test_new_profile_loot_confirms_kill_after_five_durability(self):
        world = self._pig_vanish(5, drops=(("pigskin", 0.2),))
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertNotIn(("id", "drop-pigskin"), skill._loot_baseline)
        self.assertTrue(got.ok, got.reason)
        self.assertIs(got.delta["killed"], True)
        self.assertEqual(got.delta["hits_landed"], 5)
        self.assertIn("pigskin", combat.get_kite_profile("pig")["loot"])

    def test_new_ground_item_outside_the_loot_table_still_confirms(self):
        world = self._pig_vanish(5, drops=(("twigs", 0.2),))
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertNotIn("twigs", combat.get_kite_profile("pig")["loot"])
        self.assertTrue(got.ok, got.reason)
        self.assertIs(got.delta["killed"], True)
        self.assertEqual(got.delta["hits_landed"], 5)
        self.assertNotIn(("id", "drop-twigs"), skill._loot_baseline)

    def test_one_durability_drop_is_not_enough_even_with_loot(self):
        world = self._pig_vanish(1, drops=(("pigskin", 0.2),))
        got = _kite_skill(world).execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertFalse(got.ok, got.reason)
        self.assertEqual(got.code, "TARGET_LOST")
        self.assertIs(got.delta["killed"], False)
        self.assertEqual(got.delta["hits_landed"], 1)

    def test_empty_or_missing_loot_baseline_treats_ground_items_as_new(self):
        skill = combat.KiteCombatSkill()
        skill._target_last_xz = (6.0, 0.0)
        skill._active_profile = combat.get_kite_profile("pig")
        view = {
            "nearby": [{
                "prefab": "pigskin", "id": "fresh", "actions": [9],
                "x": 6.2, "z": 0.0,
            }],
            "hostiles": [],
        }
        skill._loot_baseline = None
        self.assertTrue(skill._loot_near_target(view))
        skill._loot_baseline = set()
        self.assertTrue(skill._loot_near_target(view))

    def test_two_durability_drop_with_profile_loot_is_a_kill(self):
        world = self._pig_vanish(2, drops=(("pigskin", 0.2),))
        got = _kite_skill(world).execute(snap=world.snapshot(), target=dict(world.units[0]))
        self.assertTrue(got.ok, got.reason)
        self.assertIs(got.delta["killed"], True)
        self.assertEqual(got.delta["hits_landed"], 2)
        self.assertEqual(combat.KITE_KILL_MIN_DUR_DROP, 2)

    def test_dead_flag_and_durability_drop_is_a_kill(self):
        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=7)],
            kill_after=4, dur_per_click=1,
        )
        world.units[0]["hostile"] = True
        skill = _kite_skill(world)
        got = skill.execute(snap=world.snapshot())
        self.assertTrue(got.ok, got.reason)
        self.assertIs(got.delta["killed"], True)
        self.assertGreaterEqual(got.delta["hits_landed"], combat.KITE_KILL_MIN_DUR_DROP)
        self.assertTrue(any(unit.get("dead") is True for unit in world.units))
        self.assertFalse(any(9 in combat._action_ids(unit) for unit in world.units))

        bare = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=8)],
            kill_after=1, dur_per_click=0,
        )
        bare.units[0]["hostile"] = True
        missed = _kite_skill(bare).execute(snap=bare.snapshot())
        self.assertFalse(missed.ok)
        self.assertEqual(missed.code, "TARGET_LOST")
        self.assertIs(missed.delta["killed"], False)
        self.assertEqual(missed.delta["hits_landed"], 0)

    def test_unreadable_durability_needs_loot_and_reports_none(self):
        lost = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=1)],
            kill_after=1, vanish_on_kill=True,
        )
        lost.units[0]["hostile"] = True
        lost.weapon_dur = None
        lost.equipped = {"prefab": "spear"}
        missed = _kite_skill(lost).execute(snap=lost.snapshot())
        self.assertFalse(missed.ok)
        self.assertEqual(missed.code, "TARGET_LOST")
        self.assertIs(missed.delta["killed"], False)
        self.assertIsNone(missed.delta["hits_landed"])
        self.assertIsNone(missed.delta["dur_start"])
        self.assertIsNone(missed.delta["dur_now"])

        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=2)],
            kill_after=4, vanish_on_kill=True,
        )
        world.units[0]["hostile"] = True
        world.weapon_dur = None
        world.equipped = {"prefab": "spear"}
        world.drops = [("silk", 0.2)]
        got = _kite_skill(world).execute(snap=world.snapshot())
        self.assertTrue(got.ok, got.reason)
        self.assertIs(got.delta["killed"], True)
        self.assertIsNone(got.delta["hits_landed"])
        self.assertIsNone(got.delta["dur_start"])
        self.assertIn("命中 ?", got.reason)
        self.assertGreater(got.delta["clicks"], 0)

    def test_clicks_and_landed_hits_stay_apart(self):
        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=1)],
            kill_after=7, dur_per_click=0,
        )
        world.units[0]["hostile"] = True
        world.weapon_dur = 84

        def land_two(world):
            if world.hits >= 7:
                world.weapon_dur = 82

        world.on_attack = land_two
        skill = _kite_skill(world, hits=7, max_cycles=1)
        got = skill.execute(snap=world.snapshot())
        self.assertTrue(got.ok, got.reason)
        self.assertEqual(got.delta["clicks"], 7)
        self.assertEqual(got.delta["hits_landed"], 2)
        self.assertEqual(got.delta["dur_start"], 84)
        self.assertEqual(got.delta["dur_now"], 82)
        self.assertIn("点击 7 / 命中 2", got.reason)
        self.assertIs(got.delta["killed"], True)

    def test_low_armor_refuses_without_a_spare_and_equips_when_one_exists(self):
        bare = _KiteWorld([_unit("spider", 1.2, 1.2, 0.0, uid=1)])
        bare.units[0]["hostile"] = True
        bare.body_armor = {"prefab": "armorwood", "dur": 20, "equip_slot": 2, "bag_type": 3}
        bare.inventory = {"spear": 1}
        equip = _EquipRecorder()
        refused = _kite_skill(bare, equip_skill=equip).execute(snap=bare.snapshot())
        self.assertFalse(refused.ok)
        self.assertEqual(refused.code, "NO_ARMOR")
        self.assertIn("护甲耐久过低且无备用甲", refused.reason)
        self.assertEqual(bare.taps, [])
        self.assertEqual(equip.calls, [])

        edge = _KiteWorld([_unit("spider", 1.2, 1.2, 0.0, uid=2)])
        edge.units[0]["hostile"] = True
        edge.body_armor = {"prefab": "armorwood", "dur": 29.9, "equip_slot": 2, "bag_type": 3}
        edge.inventory = {"spear": 1}
        edge_got = _kite_skill(edge).execute(snap=edge.snapshot())
        self.assertEqual(edge_got.code, "NO_ARMOR")

        held = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=3)],
            kill_after=4,
        )
        held.units[0]["hostile"] = True
        held.body_armor = {"prefab": "armorwood", "dur": 30, "equip_slot": 2, "bag_type": 3}
        held.inventory = {"spear": 1}
        held_got = _kite_skill(held).execute(snap=held.snapshot())
        self.assertNotEqual(held_got.code, "NO_ARMOR")
        self.assertTrue(held_got.ok, held_got.reason)

        spare = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=4)],
            kill_after=4,
        )
        spare.units[0]["hostile"] = True
        spare.body_armor = {
            "prefab": "armorwood", "dur": 12, "equip_slot": 2, "bag_type": 3,
            "item_obj_id": 1,
        }
        spare.inventory = {"spear": 1}
        spare.bag_items = [{
            "prefab": "footballhat", "dur": 90, "bag_type": 1, "num": 1,
            "item_obj_id": 9,
        }]
        recorder = _EquipRecorder()
        got = _kite_skill(spare, equip_skill=recorder).execute(snap=spare.snapshot())
        self.assertNotEqual(got.code, "NO_ARMOR", got.reason)
        self.assertEqual(recorder.calls, ["footballhat"])
        self.assertTrue(got.ok, got.reason)

    def test_still_out_of_range_after_a_second_approach_aborts(self):
        world = _KiteWorld([_unit("spider", 8.0, 8.0, 0.0, uid=1)])
        world.units[0]["hostile"] = True

        class _LieWalk(object):
            def __init__(self):
                self.calls = 0

            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                self.calls += 1
                return {"ok": True, "arrived": True}

        move = _LieWalk()
        skill = _kite_skill(world, move_skill=move)
        got = skill.execute(snap=world.snapshot())
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "FLEE_ABORT")
        self.assertIn("贴近失败", got.reason)
        self.assertEqual(world.taps, [])
        self.assertGreaterEqual(move.calls, 2)
        kinds = [row.get("kind") for row in skill.trace if row.get("op") == "approach"]
        self.assertEqual(kinds, ["strike", "strike"])

    def test_second_approach_closes_the_gap_and_the_fight_continues(self):
        world = _KiteWorld(
            [_unit("spider", 8.0, 8.0, 0.0, uid=1)],
            kill_after=4,
        )
        world.units[0]["hostile"] = True

        class _SecondWalk(object):
            def __init__(self, world):
                self.world = world
                self.n = 0

            def walk_to(self, pos_fn, target, arrive_dist=1.2, max_steps=10):
                self.n += 1
                if self.n >= 2:
                    z = target[2] if len(target) > 2 else target[1]
                    self.world.pos = [float(target[0]), 0.0, float(z)]
                return {"ok": True, "arrived": True}

        move = _SecondWalk(world)
        skill = _kite_skill(world, move_skill=move)
        got = skill.execute(snap=world.snapshot())
        self.assertTrue(got.ok, got.reason)
        self.assertGreaterEqual(move.n, 2)
        self.assertGreater(len(world.taps), 0)


class CombatRunTests(unittest.TestCase):
    def _factory(self, world):
        move = _KiteMove(world)

        def factory(**opts):
            opts["read_fn"] = world.read
            opts["tap_fn"] = world.tap
            opts["move_skill"] = move
            opts["equip_skill"] = _EquipRecorder()
            opts["sleep_fn"] = world.sleep
            opts["clock_fn"] = world.clock
            return combat_run.CombatRunner(**opts)

        return factory

    def test_status_lists_rhythm_distance_and_gear(self):
        world = _KiteWorld([
            _unit("tallbird", 6.0, 6.0, 0.0, uid=1),
            _unit("hound", 4.0, 4.0, 0.0, uid=2),
            _unit("beefalo", 9.0, 9.0, 0.0, uid=3),
            _unit("spider", 3.0, 0.0, 3.0, uid=4),
            _unit("rabbit", 2.0, 2.0, 0.0, uid=5),
        ])
        for unit in world.units:
            if unit["prefab"] != "rabbit":
                unit["hostile"] = unit["prefab"] != "beefalo"

        def boom(*_a, **_k):
            raise AssertionError("status 不应点击")

        world.tap = boom
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = combat_run.main(
                ["--mode", "status", "--json"],
                runner_factory=self._factory(world),
            )
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "status")
        rows = {row["prefab"]: row for row in payload["details"]["creatures"]}
        self.assertEqual(set(rows), {"tallbird", "hound", "beefalo", "spider"})
        self.assertEqual(rows["tallbird"]["pattern"], "打1躲1")
        self.assertEqual(rows["hound"]["pattern"], "打2躲1")
        self.assertEqual(rows["beefalo"]["pattern"], "打5走1")
        self.assertEqual(rows["spider"]["pattern"], "连击压制")
        self.assertAlmostEqual(rows["hound"]["dist"], 4.0)
        self.assertEqual(payload["details"]["weapon"], "spear")
        self.assertEqual(payload["details"]["armor"], "armorwood")
        self.assertTrue(payload["details"]["armor_ready"])

    def test_duel_dry_run_does_not_tap(self):
        world = _KiteWorld([_unit("beefalo", 6.0, 6.0, 0.0, uid=3)])

        def boom(*_a, **_k):
            raise AssertionError("dry-run 不应点击")

        world.tap = boom
        args = combat_run.build_parser().parse_args([
            "--mode", "duel", "--dry-run", "--json", "--target", "beefalo",
            "--min-hp", "85", "--flee-hp", "65",
        ])
        self.assertEqual(args.mode, "duel")
        self.assertTrue(args.dry_run)
        self.assertEqual(args.target, "beefalo")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = combat_run.main(
                ["--mode", "duel", "--dry-run", "--json", "--target", "beefalo"],
                runner_factory=self._factory(world),
            )
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["code"], "DRY_RUN")
        self.assertEqual(payload["details"]["target"], "beefalo")
        self.assertEqual(payload["details"]["pattern"], "打5走1")
        self.assertEqual(payload["details"]["hits"], 5)
        self.assertTrue(payload["details"]["would_engage"])
        self.assertTrue(payload["details"]["bait_first"])

    def test_duel_picks_up_whitelist_drops_after_the_kill(self):
        world = _KiteWorld(
            [_unit("spider", 1.2, 1.2, 0.0, uid=1)],
            kill_after=4,
        )
        world.units[0]["hostile"] = True
        # twigs 带拾取码但不在白名单，不该被捡走。
        world.drops = [("meat", 0.0), ("houndstooth", 0.4), ("silk", -0.3), ("twigs", 0.8)]
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = combat_run.main(
                ["--mode", "duel", "--json", "--target", "spider"],
                runner_factory=self._factory(world),
            )
        self.assertEqual(code, 0, buf.getvalue())
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["details"]["killed"], payload)
        self.assertEqual(set(payload["details"]["picked"]), {"meat", "houndstooth", "silk"})
        self.assertNotIn("twigs", payload["details"]["picked"])
        attacks = [tap for tap in world.taps if tap == combat.ATTACK_BTN]
        pickups = [tap for tap in world.taps if tap == combat_run.PICKUP_XY]
        self.assertEqual(len(attacks), 4)
        self.assertEqual(len(pickups), 3)
        # 没有 action 9 的肉不捡。补一刀确认过滤还在。
        naked = {"prefab": "meat", "id": "raw", "x": 0.2, "z": 0.2, "actions": []}
        self.assertFalse(combat_run._is_loot_drop(naked))
        self.assertTrue(combat_run._is_loot_drop(
            {"prefab": "silk", "actions": [9], "x": 0.0, "z": 0.0}))

    def test_hits_override_changes_the_burst(self):
        world = _KiteWorld(
            [_unit("tallbird", 6.0, 6.0, 0.0, uid=8)],
            kill_after=2,
        )
        world.units[0]["hostile"] = True
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = combat_run.main(
                ["--mode", "duel", "--json", "--target", "tallbird", "--hits", "2"],
                runner_factory=self._factory(world),
            )
        self.assertEqual(code, 0, buf.getvalue())
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["details"]["pattern"], "打1躲1")
        self.assertEqual(payload["details"]["hits"], 2)
        self.assertEqual(payload["details"]["hits_landed"], 2)
        self.assertIsNotNone(payload["details"]["hits_landed"])
        self.assertEqual(
            [step for step in payload["details"]["rhythm"] if step != "wait"],
            [
                "approach:bait", "dodge:bait",
                "approach:strike", "hit", "hit", "dodge:kite",
            ],
        )


if __name__ == "__main__":
    unittest.main()
