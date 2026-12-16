#!/usr/bin/env python3
"""统一感知快照。快读不扫堆，慢读守 TTL。

gamestate_fast 默认 allow_discover=False（ACE K8 的 300s 冷却由那边守）。
时钟只在已确认的沙盒里问；家园没有轮盘，time_phase 强制 None，不拿亮度猜夜。
equipped 只透传内存真给了的值，没有就保持 None，绝不编造。
"""
import time


# 家园特征单位。快读没有 zone_name，靠附近单位，或最近一次明确识别。
# zone_id 不能当场景键：家园和沙盒实机可能共用同一个 zone_id。
HOME_UNIT_MARKERS = (
    "home_stock", "home_ros_shop", "home_shop_", "home_anvil",
    "homenew_", "survivorpost", "ros_daar_", "home_warehouse",
)

# 身体护甲槽（Starve.EquipType.Body）。实机 armorwood 穿戴后 equip_slot=2。
BODY_EQUIP_SLOT = 2


def _body_armor(src):
    """身体护甲槽条目。st 没直接给 body_armor 就从 equipped_items 里找 equip_slot==2。"""
    if not isinstance(src, dict):
        return None
    ba = src.get("body_armor")
    if isinstance(ba, dict):
        return ba
    if isinstance(ba, str) and ba:
        return {"prefab": ba, "equip_slot": BODY_EQUIP_SLOT}
    rows = src.get("equipped_items")
    if not isinstance(rows, list):
        return None
    for it in rows:
        if not isinstance(it, dict) or not it.get("prefab"):
            continue
        try:
            slot = int(it.get("equip_slot"))
        except (TypeError, ValueError):
            continue
        if slot == BODY_EQUIP_SLOT:
            return it
    return None


class Perception:
    def __init__(self, gs_mod=None, clock_fn=None, home_level=4, bag_capacity=20):
        self.gs = gs_mod
        self.clock_fn = clock_fn
        self.home_level = home_level
        self.bag_capacity = int(bag_capacity) if bag_capacity else 20
        self._full = None
        self._full_ts = 0.0
        self._last_zone_id = None
        self._last_scene = None
        self._last_pos = None
        self._saw_loading = False
        self._last_location_label = None
        self._last_location_scene = None

    def invalidate(self):
        """技能改了背包/场景后丢掉 TTL，下一轮 read_full 会重读。"""
        self._full = None
        self._full_ts = 0.0
        self._last_location_label = None
        self._last_location_scene = None

    def read_fast(self):
        st = self._call_gs(units=False, inventory=False)
        if not isinstance(st, dict):
            return self._empty_fast()
        scene = self._scene_kind(st)
        # 快读见到加载：丢掉场景记忆。显式字段若已认成家园/沙盒，不能被这次加载粘住。
        if st.get("in_world") is False:
            self._mark_loading()
            scene = "unknown"
        equipped = st["equipped"] if "equipped" in st else None
        snap = {
            "hp": st.get("health", st.get("hp")),
            "hunger": st.get("hunger"),
            "sanity": st.get("sanity"),
            "position": st.get("position"),
            "in_world": st.get("in_world"),
            "equipped": equipped,
            "scene_kind": scene,
            "zone_id": st.get("zone_id"),
            "home_level": st.get("home_level", self.home_level),
        }
        self._pass_bag(snap, st)
        snap["location_label"] = self._fast_location_label(scene)
        return snap

    def read_nearby(self):
        """轻量视野读：扫单位，不扫背包。真机 ~1.9s 而不是 3.6s。

        真机 read_full 一次要 3.6s（units=True, inventory=True）。批砍/批挖只需要
        「周围有什么、人站哪」，不该每次都为背包和装备付全价。
        """
        st = self._call_gs(units=True, inventory=False)
        if not isinstance(st, dict):
            return self._empty_view()
        nearby = st["nearby"] if "nearby" in st else None
        if not isinstance(nearby, list):
            nearby = None
        choppable, hostiles, nests = self._split_nearby(nearby)
        scene = self._scene_kind(st)
        snap = {
            "nearby": nearby,
            "choppable_trees": choppable,
            "diggable_stumps": self._diggable_stumps(nearby),
            "hostiles": hostiles,
            "hostile_nests": nests,
            "position": st.get("position"),
            "hp": st.get("health", st.get("hp")),
            "hunger": st.get("hunger"),
            "sanity": st.get("sanity"),
            "in_world": st.get("in_world"),
            "scene_kind": scene or "unknown",
            "zone_id": st.get("zone_id"),
        }
        self._merge_full(snap)
        return snap

    def read_inventory(self):
        """轻量背包读：扫背包/装备，不扫单位。真机 ~0.55s 而不是 3.6s。

        只透传内存真给了的值。没给 equipped 也保留 None 键，方便调用方区分
        「内存不支持」和「核验失败」。
        """
        st = self._call_gs(units=False, inventory=True)
        if not isinstance(st, dict):
            return self._empty_inv()
        inv = st["inventory"] if "inventory" in st else None
        items = st["inventory_items"] if "inventory_items" in st else None
        snap = {
            "inventory": inv if (inv is None or isinstance(inv, dict)) else None,
            "inventory_items": items if (items is None or isinstance(items, list)) else None,
            "equipped": st["equipped"] if "equipped" in st else None,
            "equipped_items": st.get("equipped_items"),
            "body_armor": _body_armor(st),
            "hotbar_items": st.get("hotbar_items"),
            "warehouse": st.get("warehouse"),
            "warehouse_used": st.get("warehouse_used"),
            "warehouse_capacity": st.get("warehouse_capacity"),
            "warehouse_free_slots": st.get("warehouse_free_slots"),
            "warehouse_log_partial": st.get("warehouse_log_partial"),
            "warehouse_items": st.get("warehouse_items"),
            "warehouse_food_used": st.get("warehouse_food_used"),
            "warehouse_food_capacity": st.get("warehouse_food_capacity"),
            "bag_unlock_size": st.get("bag_unlock_size"),
            "bag_free_slots": self._free_slots(inv, items, st.get("bag_unlock_size")),
            "hp": st.get("health", st.get("hp")),
            "hunger": st.get("hunger"),
            "sanity": st.get("sanity"),
            "position": st.get("position"),
        }
        self._merge_full(snap)
        return snap

    def _merge_full(self, light):
        """全量快照已存在时原地刷新对应字段，下一次 read_full 不会拿旧树林/旧背包。

        轻读取不到（None）的字段不覆盖旧值：读失败和「真的空了」不是一回事。
        """
        if not isinstance(self._full, dict) or not isinstance(light, dict):
            return False
        for key, val in light.items():
            if val is None and self._full.get(key) is not None:
                continue
            if key == "scene_kind" and val in (None, "", "unknown"):
                if self._full.get(key) not in (None, "", "unknown"):
                    continue
            self._full[key] = val
        return True

    def _empty_view(self):
        return {
            "nearby": None,
            "choppable_trees": None,
            "diggable_stumps": None,
            "hostiles": None,
            "hostile_nests": None,
            "position": None,
            "hp": None,
            "hunger": None,
            "sanity": None,
            "in_world": None,
            "scene_kind": "unknown",
            "zone_id": None,
        }

    def _empty_inv(self):
        return {
            "inventory": None,
            "inventory_items": None,
            "equipped": None,
            "equipped_items": None,
            "body_armor": None,
            "hotbar_items": None,
            "warehouse": None,
            "warehouse_used": None,
            "warehouse_capacity": None,
            "warehouse_free_slots": None,
            "warehouse_log_partial": None,
            "warehouse_items": None,
            "warehouse_food_used": None,
            "warehouse_food_capacity": None,
            "bag_unlock_size": None,
            "bag_free_slots": None,
            "hp": None,
            "hunger": None,
            "sanity": None,
            "position": None,
        }

    def read_full(self, force=False, ttl=12.0):
        now = time.time()
        if (not force) and self._full is not None and (now - self._full_ts) < float(ttl or 0):
            return dict(self._full)
        fast = self.read_fast()
        st = self._call_gs(units=True, inventory=True)
        if not isinstance(st, dict):
            st = {}
        inv = st["inventory"] if "inventory" in st else None
        items = st["inventory_items"] if "inventory_items" in st else None
        nearby = st["nearby"] if "nearby" in st else None
        equipped = st["equipped"] if "equipped" in st else fast.get("equipped")
        zone_id = st.get("zone_id")
        if zone_id is None:
            zone_id = fast.get("zone_id")
        # 全量状态才有 nearby。不能因为没有 zone_name 就跳过识别，否则场景永远 unknown。
        scene = self._scene_kind(st)
        if scene in (None, "", "unknown") and fast.get("scene_kind") not in (None, "", "unknown"):
            scene = fast.get("scene_kind")
        choppable, hostiles, nests = self._split_nearby(nearby)
        diggable = self._diggable_stumps(nearby)
        phase = None
        if scene == "sandbox":
            phase = self._time_phase(st)
        # 家园不判夜。未知场景也不拿轮盘结果乱填。
        if scene == "home":
            phase = None
        snap = {
            "hp": st.get("health", fast.get("hp")),
            "hunger": st.get("hunger", fast.get("hunger")),
            "sanity": st.get("sanity", fast.get("sanity")),
            "position": st.get("position", fast.get("position")),
            "in_world": st.get("in_world", fast.get("in_world")),
            "equipped": equipped,
            "equipped_items": st.get("equipped_items"),
            "body_armor": _body_armor(st) or _body_armor(fast),
            "scene_kind": scene or "unknown",
            "zone_id": zone_id,
            "home_level": st.get("home_level", fast.get("home_level", self.home_level)),
            "inventory": inv if (inv is None or isinstance(inv, dict)) else None,
            "inventory_items": items if (items is None or isinstance(items, list)) else None,
            "nearby": nearby if (nearby is None or isinstance(nearby, list)) else None,
            "choppable_trees": choppable,
            "diggable_stumps": diggable,
            "hostiles": hostiles,
            "hostile_nests": nests,
            "bag_free_slots": self._free_slots(inv, items, st.get("bag_unlock_size")),
            "time_phase": phase,
        }
        snap["location_label"] = self._remember_location(
            scene or "unknown", snap.get("position"), nearby, choppable,
        )
        self._pass_bag(snap, st, fallback=fast)
        if "panel" in st:
            snap["panel"] = st.get("panel")
        self._full = snap
        self._full_ts = now
        return dict(snap)

    def _empty_fast(self):
        return {
            "hp": None,
            "hunger": None,
            "sanity": None,
            "position": None,
            "in_world": None,
            "equipped": None,
            "equipped_items": None,
            "body_armor": None,
            "hotbar_items": None,
            "warehouse": None,
            "warehouse_used": None,
            "warehouse_capacity": None,
            "warehouse_free_slots": None,
            "warehouse_log_partial": None,
            "warehouse_items": None,
            "warehouse_food_used": None,
            "warehouse_food_capacity": None,
            "bag_unlock_size": None,
            "scene_kind": "unknown",
            "zone_id": None,
            "home_level": self.home_level,
            "location_label": "未知位置",
        }

    def _pass_bag(self, snap, st, fallback=None):
        """内存真给了才透传。没给就保持 None，不编一份空仓库或空装备。"""
        fallback = fallback if isinstance(fallback, dict) else {}
        for key in ("equipped_items", "warehouse", "bag_unlock_size", "hotbar_items",
                    "warehouse_used", "warehouse_capacity",
                    "warehouse_free_slots", "warehouse_log_partial",
                    "warehouse_items", "warehouse_food_used",
                    "warehouse_food_capacity"):
            if isinstance(st, dict) and key in st:
                snap[key] = st.get(key)
            elif key in fallback:
                snap[key] = fallback.get(key)
            else:
                snap[key] = None
        snap["body_armor"] = _body_armor(st) or _body_armor(fallback)
        return snap

    def _call_gs(self, units, inventory):
        if self.gs is None:
            return None
        fn = getattr(self.gs, "read_states", None)
        if not callable(fn):
            return None
        try:
            return fn(allow_discover=False, units=units, inventory=inventory)
        except TypeError:
            try:
                return fn(allow_discover=False)
            except Exception:
                return None
        except Exception:
            return None

    def _note_zone(self, st):
        """zone_id 变了就丢掉 TTL 和场景记忆。第一次见到不算切换。"""
        if not isinstance(st, dict) or st.get("zone_id") is None:
            return
        zid = st.get("zone_id")
        if self._last_zone_id is not None and zid != self._last_zone_id:
            self.invalidate()
            self._last_scene = None
        self._last_zone_id = zid

    def _mark_loading(self):
        self._saw_loading = True
        self._last_scene = None
        self.invalidate()

    def _commit_scene(self, st, kind):
        """明确认出家园/沙盒后才记住。快读不得按 zone_id 把旧场景粘回去。"""
        if kind not in ("home", "sandbox"):
            return
        self._last_scene = kind
        self._saw_loading = False
        xz = self._xz(st.get("position") if isinstance(st, dict) else None)
        if xz is not None:
            self._last_pos = [xz[0], 0.0, xz[1]]

    @staticmethod
    def _xz(pos):
        if not isinstance(pos, (list, tuple)) or len(pos) < 2:
            return None
        try:
            x = float(pos[0])
            z = float(pos[2] if len(pos) > 2 else pos[1])
        except (TypeError, ValueError):
            return None
        return x, z

    def _teleported(self, st, limit=30.0):
        last = self._xz(self._last_pos)
        cur = self._xz(st.get("position") if isinstance(st, dict) else None)
        if last is None or cur is None:
            return False
        dx = last[0] - cur[0]
        dz = last[1] - cur[1]
        return (dx * dx + dz * dz) ** 0.5 > float(limit)

    @staticmethod
    def _home_unit(unit):
        if not isinstance(unit, dict):
            return False
        blob = " ".join(
            str(unit.get(k) or "") for k in ("prefab", "name", "cls")
        ).lower()
        if not blob.strip():
            return False
        return any(mark in blob for mark in HOME_UNIT_MARKERS)

    def _explicit_scene(self, st):
        sk = st.get("scene_kind") or st.get("scene")
        if sk in ("sandbox", "home", "unknown"):
            return sk
        zn = str(st.get("zone_name") or "")
        if not zn:
            return None
        low = zn.lower()
        if "家园" in zn or low in ("home", "hub"):
            return "home"
        if "沙盒" in zn or "sandbox" in low or "forest" in low:
            return "sandbox"
        return None

    def _fast_scene(self, st, prev_zone):
        """无 nearby、无显式字段。加载或大瞬移后不许沿用旧场景。"""
        if st.get("in_world") is False:
            self._mark_loading()
            return "unknown"
        if self._teleported(st):
            self._last_scene = None
            self.invalidate()
            return "unknown"
        zid = st.get("zone_id")
        # 比的是切换前的 zone。_note_zone 已经把 _last_zone_id 写成当前值。
        if zid is not None and zid != prev_zone:
            return "unknown"
        if (not self._saw_loading) and self._last_scene in ("home", "sandbox"):
            return self._last_scene
        return "unknown"

    def _scene_kind(self, st):
        if not isinstance(st, dict):
            return "unknown"
        prev_zone = self._last_zone_id
        self._note_zone(st)
        explicit = self._explicit_scene(st)
        if explicit in ("home", "sandbox"):
            self._commit_scene(st, explicit)
            return explicit
        if explicit == "unknown":
            return "unknown"
        nearby = st.get("nearby")
        if isinstance(nearby, list):
            if any(self._home_unit(u) for u in nearby):
                self._commit_scene(st, "home")
                return "home"
            # 空列表不能当沙盒，否则离线缺字段会被猜成野外。
            if nearby:
                self._commit_scene(st, "sandbox")
                return "sandbox"
            return "unknown"
        return self._fast_scene(st, prev_zone)

    def _fast_location_label(self, scene):
        """快读没有 nearby。最近一次全量定位还没失效，且场景没变，就原样透传。"""
        cached = self._last_location_label
        if cached and self._last_location_scene == scene and scene in ("home", "sandbox"):
            return cached
        if scene == "home":
            return "家园"
        if scene == "sandbox":
            return "沙盒"
        return "未知位置"

    def _remember_location(self, scene, pos, nearby, choppable):
        label = self._location_label(scene, pos, nearby, choppable)
        if scene in ("home", "sandbox"):
            self._last_location_label = label
            self._last_location_scene = scene
        else:
            self._last_location_label = None
            self._last_location_scene = None
        return label

    def _location_label(self, scene, pos, nearby, choppable):
        """人类/模型可读的空间语义。先认地标，再退回短坐标。"""
        nearby = nearby if isinstance(nearby, list) else []
        if scene == "home":
            if self._labeled_near(nearby, ("home_stock", "warehouse", "home_warehouse"), 22.0):
                return "家园·仓库旁"
            if self._labeled_near(nearby, ("gate", "portal"), 22.0):
                return "家园·家园之门旁"
            xz = self._xz(pos)
            if xz is None:
                return "家园"
            return "家园(%.0f,%.0f)" % (xz[0], xz[1])
        if scene == "sandbox":
            if self._sandbox_portal(nearby, 22.0):
                return "沙盒·绚丽之门"
            n = len(choppable) if isinstance(choppable, list) else 0
            if n >= 3:
                return "沙盒·树林(%d棵活树)" % n
            xz = self._xz(pos)
            if xz is None:
                return "沙盒"
            return "沙盒·野外(%.0f,%.0f)" % (xz[0], xz[1])
        return "未知位置"

    @staticmethod
    def _unit_text(unit):
        if not isinstance(unit, dict):
            return ""
        return " ".join(
            str(unit.get(k) or "") for k in ("prefab", "name", "cls")
        ).lower()

    @staticmethod
    def _unit_dist(unit):
        if not isinstance(unit, dict) or unit.get("dist") is None:
            return None
        try:
            return float(unit.get("dist"))
        except (TypeError, ValueError):
            return None

    @classmethod
    def _labeled_near(cls, nearby, marks, limit):
        limit = float(limit)
        for unit in nearby:
            blob = cls._unit_text(unit)
            if not blob.strip() or not any(mark in blob for mark in marks):
                continue
            dist = cls._unit_dist(unit)
            if dist is not None and dist <= limit:
                return True
        return False

    @classmethod
    def _sandbox_portal(cls, nearby, limit):
        """绚丽之门只认 prefab。dist 缺失或站得太远都不算在门口。"""
        limit = float(limit)
        for unit in nearby:
            if not isinstance(unit, dict):
                continue
            pref = str(unit.get("prefab") or "").lower()
            if pref != "multiplayer_portal" and "portal" not in pref:
                continue
            dist = cls._unit_dist(unit)
            if dist is not None and dist <= limit:
                return True
        return False

    def _split_nearby(self, nearby):
        """拆成 (可砍树, 敌怪, 敌怪巢穴) 三元组。

        敌怪走引擎级 is_hostile_unit：cls=UnitCreature + action 6 就算，
        已知表查不到的新赛季怪也收进来。静态巢穴单独收，别混进 hostiles。
        """
        if nearby is None:
            return None, None, None
        if not isinstance(nearby, list):
            return None, None, None
        import domain_kb as D
        trees, foes, nests = [], [], []
        for u in nearby:
            if not isinstance(u, dict):
                continue
            if D.is_choppable_tree(u):
                trees.append(u)
            if D.is_hostile_unit(u):
                foes.append(u)
            if D.is_hostile_nest_unit(u):
                nests.append(u)
        return trees, foes, nests

    def _diggable_stumps(self, nearby):
        """全量 nearby 才筛树桩。没有列表就保持 None，不编空表。"""
        if not isinstance(nearby, list):
            return None
        import domain_kb as D
        return [u for u in nearby if D.is_diggable_stump(u)]

    def _time_phase(self, st):
        if self.clock_fn is not None:
            try:
                got = self.clock_fn()
            except Exception:
                got = None
            ph = self._parse_phase(got)
            if ph:
                return ph
        raw = st.get("time_phase") if isinstance(st, dict) else None
        if raw in ("day", "dusk", "night"):
            return raw
        return None

    @staticmethod
    def _parse_phase(got):
        if isinstance(got, str):
            return got if got in ("day", "dusk", "night") else None
        if isinstance(got, (list, tuple)) and got:
            ph = got[0]
            ok = got[2] if len(got) > 2 else True
            if ok and ph in ("day", "dusk", "night"):
                return ph
        return None

    def _free_slots(self, inv, items, unlock_size=None):
        """背包为 None 时保持 None。有格子明细按去重格子数，否则按堆叠估算。

        UnlockSize 读到正数才当容量，0 或缺失沿用构造时的 bag_capacity（默认 20）。
        """
        if inv is None and items is None:
            return None
        occupied = self._occupied(inv, items)
        if occupied is None:
            return None
        cap = self.bag_capacity
        try:
            if unlock_size is not None and int(unlock_size) > 0:
                cap = int(unlock_size)
        except (TypeError, ValueError):
            cap = self.bag_capacity
        return max(0, cap - occupied)

    def _occupied(self, inv, items):
        if isinstance(items, list):
            seen = set()
            n = 0
            for i, it in enumerate(items):
                if not isinstance(it, dict):
                    n += 1
                    continue
                key = it.get("slot", it.get("id", it.get("addr")))
                if key is None:
                    key = ("row", i)
                if key in seen:
                    continue
                seen.add(key)
                pref = it.get("prefab")
                num = it.get("num", it.get("count", 1))
                try:
                    num = int(num)
                except (TypeError, ValueError):
                    num = 1
                if not pref or num <= 0:
                    continue
                n += 1
            return n
        if isinstance(inv, dict):
            import domain_kb as D
            n = 0
            for pref, cnt in inv.items():
                try:
                    cnt = int(cnt)
                except (TypeError, ValueError):
                    cnt = 1
                if cnt <= 0:
                    continue
                ss = D.stack_size(str(pref))
                if not ss:
                    n += cnt
                else:
                    n += (cnt + int(ss) - 1) // int(ss)
            return n
        return None
