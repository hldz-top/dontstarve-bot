"""快速状态读取：一次发现对象地址并缓存，之后每 tick 只读几个字段（目标 <100ms）。

缓存失效检测：player_self 的 vtable 指针必须落在 libil2cpp 的只读段范围内。
"""
import json, os, struct, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gamestate as G

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "config", "state_addrs.json")

# 上次 discover() 的时刻。快读失败默认不再自动全堆扫（ACE K8 会杀进程）；
# 即便显式 allow/force，也要守这个冷却。
_LAST_DISCOVER_TS = 0.0

PAGE = 4096

def read_multi(pid, reqs):
    """一次 adb 往返读完多个地址：reqs=[(addr,size),...] -> [bytes,...]

    同一页只 dd 一次。背包物品经常挤在同一页，按对象各读一页会把 1 次往返拖成十几次 dd。
    """
    if not reqs:
        return []
    spans = []
    need = {}
    order = []
    for addr, size in reqs:
        addr = int(addr)
        size = int(size)
        if size < 0:
            size = 0
        page = (addr // PAGE) * PAGE
        lead = addr - page
        npages = (lead + size + PAGE - 1) // PAGE if size else 1
        spans.append((page, lead, size))
        if page not in need:
            order.append(page)
            need[page] = npages
        elif npages > need[page]:
            need[page] = npages
    cmds = []
    for i, page in enumerate(order):
        npages = need[page]
        cmds.append(f"echo __M{i}__; dd if=/proc/{pid}/mem bs={PAGE} skip={page//PAGE} "
                    f"count={npages} 2>/dev/null | xxd -p | tr -d '\\n'")
    out = G.dev_sh("; ".join(cmds))
    if isinstance(out, bytes):
        out = out.decode("ascii", "replace")
    pages = {}
    for i, page in enumerate(order):
        a = out.find(f"__M{i}__")
        if a < 0:
            pages[page] = b""
            continue
        a += len(f"__M{i}__")
        b = out.find(f"__M{i+1}__", a) if i + 1 < len(order) else len(out)
        hx = "".join(ch for ch in out[a:b] if ch in "0123456789abcdef")
        try:
            pages[page] = bytes.fromhex(hx)
        except Exception:
            pages[page] = b""
    got = []
    for page, lead, size in spans:
        raw = pages.get(page, b"")
        got.append(raw[lead:lead + size] if size else b"")
    return got

def _il2cpp_string(pid, addr):
    """il2cpp String: +0x10 = int32 长度, +0x14 = UTF-16 字符。"""
    if addr <= 0x1000: return None
    hb = G.read_mem(pid, addr, 0x14)
    n = G.i32(hb, 0x10)
    if not (0 < n < 512): return None
    raw = G.read_mem(pid, addr + 0x14, n * 2)
    try: return raw[:n*2].decode("utf-16-le", "replace")
    except Exception: return None

def _il2cpp_string_from_bytes(b):
    """同 _il2cpp_string，但字符串对象已经批量读进来了。"""
    if not b or len(b) < 0x14:
        return None
    n = G.i32(b, 0x10)
    if n is None or not (0 < n < 512) or 0x14 + n * 2 > len(b):
        return None
    try:
        return b[0x14:0x14 + n * 2].decode("utf-16-le", "replace")
    except Exception:
        return None


def _cache_load():
    if not os.path.exists(CACHE): return None
    try:
        with open(CACHE, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception: return None

def _cache_save(c):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, "w", encoding="utf-8") as handle:
        json.dump(c, handle, ensure_ascii=False, indent=2)


# 手上那一件的对象地址。耐久变化不换地址，快读把它并进第一轮 read_multi，
# 避免每次为了 useLeft 再走一遍背包字典（那一趟实测 >0.4s）。
_HAND = {"addr": 0, "pref_p": 0, "prefab": None, "name": None}


def _hand_seed(c):
    if _HAND.get("addr"):
        return
    if not isinstance(c, dict) or not c.get("hand_item"):
        return
    try:
        addr = int(str(c.get("hand_item")), 16)
    except Exception:
        return
    if addr <= 0x1000:
        return
    _HAND["addr"] = addr
    try:
        _HAND["pref_p"] = int(str(c.get("hand_prefab_ptr") or "0"), 16)
    except Exception:
        _HAND["pref_p"] = 0
    _HAND["prefab"] = c.get("hand_prefab")
    _HAND["name"] = c.get("hand_name")


def _remember_hand(addr, pref_p, prefab, name=None):
    """地址或名字变了才落盘。耐久数字变了不写文件。"""
    try:
        addr = int(addr or 0)
        pref_p = int(pref_p or 0)
    except (TypeError, ValueError):
        return
    if addr <= 0x1000 or not prefab:
        return
    changed = (
        _HAND.get("addr") != addr
        or _HAND.get("pref_p") != pref_p
        or _HAND.get("prefab") != prefab
    )
    _HAND["addr"] = addr
    _HAND["pref_p"] = pref_p
    _HAND["prefab"] = prefab
    _HAND["name"] = name
    if not changed:
        return
    try:
        c = _cache_load()
        if not isinstance(c, dict):
            return
        c = dict(c)
        c["hand_item"] = hex(addr)
        c["hand_prefab_ptr"] = hex(pref_p)
        c["hand_prefab"] = prefab
        if name:
            c["hand_name"] = name
        _cache_save(c)
    except Exception:
        pass


def _clear_hand():
    _HAND["addr"] = 0
    _HAND["pref_p"] = 0
    _HAND["prefab"] = None
    _HAND["name"] = None


def _parse_hand_blob(ib):
    """装备栏手格还活着才返回。换装后旧对象 bag_type 会变，这里会拒绝。"""
    if not ib or len(ib) < F_ITEM_EQUIPSLOT + 4:
        return None
    bt = G.i32(ib, F_ITEM_BAGTYPE)
    slot = G.i32(ib, F_ITEM_EQUIPSLOT)
    left = G.i32(ib, F_ITEM_LEFT)
    if len(ib) < F_ITEM_PREFAB + 8:
        return None
    pref_p = G.untag(G.u64(ib, F_ITEM_PREFAB))
    if bt != BAG_EQUIP or slot != HAND_EQUIP_SLOT:
        return None
    if left is None or not (0 <= int(left) <= 100000):
        return None
    if not pref_p or pref_p <= 0x1000:
        return None
    return {
        "pref_p": int(pref_p),
        "left": int(left),
        "obj_id": G.i32(ib, F_ITEM_OBJID),
        "slot": G.i32(ib, F_ITEM_INDEX),
    }


def _equipped_dict(prefab, left, slot=None, obj_id=None, name=None):
    hand = {
        "prefab": prefab,
        "dur": left,
        "left": left,
        "useLeft": left,
        "slot": slot,
        "equip_slot": HAND_EQUIP_SLOT,
        "bag_type": BAG_EQUIP,
    }
    if obj_id is not None:
        hand["item_obj_id"] = obj_id
    if name:
        hand["name"] = name
    return hand

def discover():
    """慢路径：扫类、找实例、记录地址（约 40-60s）。

    只应由显式探针 / 启动时的一次 allow_discover 调用。循环里禁止走到这里。
    """
    global _LAST_DISCOVER_TS
    pid = G.find_pid()
    if not pid: raise RuntimeError("找不到游戏进程")
    meta = G.Metadata(G.METADATA)
    ic = G.Il2Cpp(pid, meta)
    st = G.read_state(ic)
    now = time.time()
    _LAST_DISCOVER_TS = now
    c = {"pid": pid, "libil2cpp_base": ic.base,
         "player_self": st.get("player_self_addr"), "unit_manager": st.get("unit_manager_addr"),
         "netpos": st.get("netpos_addr"), "zone": st.get("zone_addr"),
         "ts": now}
    # 已有的背包/实体地址是探针写进去的，全堆扫不负责发现它们，别覆盖丢了
    old = _cache_load() or {}
    for k in ("inventory_addr", "unit_list_addr", "quickitem_uv",
              "quickitem_window_dic", "quickitem_fields",
              "hand_item", "hand_prefab_ptr", "hand_prefab", "hand_name"):
        if old.get(k) and k not in c:
            c[k] = old[k]
    _cache_save(c)
    return c, st


def _addr(v):
    if v is None or v == "":
        return 0
    try:
        return int(v, 16) if isinstance(v, str) else int(v)
    except Exception:
        return 0


def _read_inventory(pid, addr):
    """只读一小块：CInventory.itemLst@16 → List<T> 头。

    读不到、布局不像 List、或解不出物品名时返回 None。
    **绝不返回 {} 冒充空背包**——空 dict 只在列表头合法且 _size==0 时才出现。
    """
    base = _addr(addr)
    if base <= 0x1000:
        return None
    try:
        head = read_multi(pid, [(base, 0x30)])[0]
    except Exception:
        return None
    if len(head) < 0x24:
        return None
    lst = G.untag(G.u64(head, 16))          # CInventory.itemLst
    if lst <= 0x1000:
        return None
    try:
        lb = read_multi(pid, [(lst, 0x20)])[0]
    except Exception:
        return None
    if len(lb) < 0x1C:
        return None
    items = G.untag(G.u64(lb, 0x10))        # List<T>._items
    size = G.i32(lb, 0x18)                  # List<T>._size
    if size is None or not (0 <= size <= 400) or items <= 0x1000:
        return None
    if size == 0:
        return {}                           # 头合法的空列表，不是“没接通”
    # 只读数组头 + 前若干元素指针，不扫堆
    n = min(size, 24)
    try:
        arr = read_multi(pid, [(items, 0x20 + n * 8)])[0]
    except Exception:
        return None
    if len(arr) < 0x20:
        return None
    out = {}
    named = 0
    for i in range(n):
        ptr = G.untag(G.u64(arr, 0x20 + i * 8))
        if ptr <= 0x1000:
            continue
        # 物品对象上常见的名字指针落在 +0x10/+0x18/+0x20，试完即止
        try:
            ib = read_multi(pid, [(ptr, 0x28)])[0]
        except Exception:
            continue
        name = None
        for off in (0x10, 0x18, 0x20):
            name = _il2cpp_string(pid, G.untag(G.u64(ib, off)))
            if name and 0 < len(name) < 64 and name.isprintable():
                break
            name = None
        if not name:
            continue
        out[name] = out.get(name, 0) + 1
        named += 1
    if named == 0:
        return None                         # 有格子但解不出名字：当没接通，别交一份空表
    return out


def _read_nearby(pid, addr, origin=None):
    """unit_list_addr 指向的 List，元素按 StaticUnit.position@20 读坐标。

    解不出就 None，不返回空列表冒充“附近没东西”。
    """
    base = _addr(addr)
    if base <= 0x1000:
        return None
    try:
        lb = read_multi(pid, [(base, 0x20)])[0]
    except Exception:
        return None
    if len(lb) < 0x1C:
        return None
    items = G.untag(G.u64(lb, 0x10))
    size = G.i32(lb, 0x18)
    if size is None or not (0 <= size <= 256) or items <= 0x1000:
        return None
    if size == 0:
        return []
    n = min(size, 16)
    try:
        arr = read_multi(pid, [(items, 0x20 + n * 8)])[0]
    except Exception:
        return None
    ox = oz = None
    if origin and len(origin) >= 3:
        ox, oz = float(origin[0]), float(origin[2])
    rows = []
    for i in range(n):
        ptr = G.untag(G.u64(arr, 0x20 + i * 8))
        if ptr <= 0x1000:
            continue
        try:
            ub = read_multi(pid, [(ptr, 0x40)])[0]
        except Exception:
            continue
        if len(ub) < 0x2C:
            continue
        pos = G.v3(ub, 20)                  # StaticUnit.position
        if not pos:
            continue
        prefab = None
        for off in (0x10, 0x18):
            prefab = _il2cpp_string(pid, G.untag(G.u64(ub, off)))
            if prefab and prefab.isprintable() and len(prefab) < 64:
                break
            prefab = None
        if not prefab:
            continue
        dist = 0.0
        if ox is not None:
            dist = ((pos[0] - ox) ** 2 + (pos[2] - oz) ** 2) ** 0.5
        rows.append({"prefab": prefab, "x": float(pos[0]), "z": float(pos[2]),
                     "dist": round(dist, 3)})
    return rows or None


# ---- 世界单位表（2026-12-01 实测打通，来源是元数据字段名，不是盲扫）----
# UnitManager+0x18 = Dictionary<int, Unit>；实测 105 个单位
# UnitBase.curlogicPosition @296 (0x128)  Vector3  逻辑坐标
# UnitData.RawBuild        @232 (0x0e8)  string    prefab 名（如 rock_flintless / fence / cactus）
# 类名从对象 +0 的 klass 取：klass+0x10 = const char* name（C 串，无对象头）
OFF_UNIT_DICT = 0x18
F_UNIT_POS   = 296
F_UNIT_DATA  = 440
F_UNIT_NAME  = 232
# UnitData.actions @520 = List<int>（元素是动作码，不是对象）。空列表是真读到了。
OFF_UNIT_ACTIONS = 520


def _klass_names(pid, klasses):
    """批量解 klass -> 类名。klass+0x10 = const char* 名（C 串，没有对象头）。"""
    uniq = [k for k in dict.fromkeys(klasses) if k and k > 0x1000]
    if not uniq:
        return {}
    ptrs = read_multi(pid, [(k + 0x10, 8) for k in uniq])
    wants = []
    for raw in ptrs:
        p = G.untag(struct.unpack("<Q", raw)[0]) if len(raw) >= 8 else 0
        wants.append((p, 64) if p > 0x1000 else None)
    live = [w for w in wants if w]
    if not live:
        return {}
    raws = read_multi(pid, live)
    out, j = {}, 0
    for k, w in zip(uniq, wants):
        if not w:
            continue
        b = raws[j]; j += 1
        i = b.find(b"\x00")
        if 0 < i:
            out[k] = b[:i].decode("utf-8", "replace")
    return out


def _read_action_lists(pid, pairs):
    """pairs=[(md, list_addr)] → {md: [int, ...]}。失败的条目不写入，调用方保持缺字段。"""
    if not pairs:
        return {}
    try:
        lbs = read_multi(pid, [(p, 0x20) for _, p in pairs])
    except Exception:
        return {}
    out = {}
    reqs, meta = [], []
    for (md, _), lb in zip(pairs, lbs):
        if len(lb) < 0x1C:
            continue
        items = G.untag(G.u64(lb, 0x10))
        size = G.i32(lb, 0x18)
        if size == 0:
            out[md] = []
            continue
        if items > 0x1000 and size and 0 < size <= 16:
            reqs.append((items, 0x20 + size * 4))
            meta.append((md, size))
    if not reqs:
        return out
    try:
        arrs = read_multi(pid, reqs)
    except Exception:
        return out
    for (md, size), ab in zip(meta, arrs):
        if len(ab) < 0x20 + size * 4:
            continue
        vals = []
        ok = True
        for k in range(size):
            v = G.i32(ab, 0x20 + k * 4)
            if v is None:
                ok = False
                break
            vals.append(int(v))
        if ok:
            out[md] = vals
    return out


def _read_units(pid, um, origin=None, limit=400, prefab_top=110):
    """UnitManager+0x18 的 Dictionary<int,Unit> → [{id, cls, prefab, x, z, dist}].

    全程批量读（5 次 adb 往返），别按单位一个个读——106 个单位各自读会慢到拖垮主循环。
    只有最近的 prefab_top 个才去解 prefab 名，远的没必要。
    任何环节读不通返回 None，绝不返回空列表冒充"周围没东西"。
    """
    if not um or um <= 0x1000:
        return None
    try:
        ub = read_multi(pid, [(um, 0x40)])[0]
        dct = G.untag(G.u64(ub, OFF_UNIT_DICT))
        if dct <= 0x1000:
            return None
        db = read_multi(pid, [(dct, 0x40)])[0]
        cnt = G.i32(db, 0x20)
        ent = G.untag(G.u64(db, 0x18))
        if cnt is None or not (0 <= cnt <= 4000) or ent <= 0x1000:
            return None
        n = min(cnt, limit)
        ea = read_multi(pid, [(ent, 0x20 + n * 24)])[0]
    except Exception:
        return None
    ids, objs = [], []
    for i in range(n):
        try:
            uid = G.i32(ea, 0x20 + i * 24 + 8)
            obj = G.untag(G.u64(ea, 0x20 + i * 24 + 16))
        except Exception:
            continue
        if obj > 0x1000 and uid:
            ids.append(uid); objs.append(obj)
    if not objs:
        return None
    try:
        bufs = read_multi(pid, [(o, F_UNIT_DATA + 8) for o in objs])
    except Exception:
        return None
    ox = oz = None
    if origin and len(origin) >= 3:
        ox, oz = float(origin[0]), float(origin[2])
    raw_rows = []
    for uid, obj, b in zip(ids, objs, bufs):
        if len(b) < F_UNIT_POS + 12:
            continue
        try:
            pos = G.v3(b, F_UNIT_POS)
        except Exception:
            continue
        if not pos:
            continue
        dist = 0.0
        if ox is not None:
            dist = ((pos[0] - ox) ** 2 + (pos[2] - oz) ** 2) ** 0.5
        klass = G.untag(G.u64(b, 0)) if len(b) >= 8 else 0
        raw_rows.append({"id": uid, "obj": obj, "klass": klass,
                         "md": G.untag(G.u64(b, F_UNIT_DATA)),
                         "x": float(pos[0]), "z": float(pos[2]), "dist": round(dist, 3)})
    if not raw_rows:
        return None
    raw_rows.sort(key=lambda r: r["dist"])
    # 只有最近的才解名字，远的留 None
    near = raw_rows[:prefab_top]
    try:
        cls_map = _klass_names(pid, [r["klass"] for r in near])
    except Exception:
        cls_map = {}
    md_objs = [r["md"] for r in near if r["md"] > 0x1000]
    prefabs = {}
    actions_by_md = {}
    if md_objs:
        try:
            # 多读到 actions@520，同一轮就把动作码指针带走，不再按单位单读。
            mbs = read_multi(pid, [(m, OFF_UNIT_ACTIONS + 8) for m in md_objs])
            wants = []
            act_pairs = []
            for m, mb in zip(md_objs, mbs):
                p = G.untag(G.u64(mb, F_UNIT_NAME)) if len(mb) >= F_UNIT_NAME + 8 else 0
                wants.append(p)
                if len(mb) >= OFF_UNIT_ACTIONS + 8:
                    ap = G.untag(G.u64(mb, OFF_UNIT_ACTIONS))
                    if ap > 0x1000:
                        act_pairs.append((m, ap))
            live = [(p, 96) for p in wants if p > 0x1000]
            if live:
                raws = read_multi(pid, live)
                j = 0
                for m, p in zip(md_objs, wants):
                    if p <= 0x1000:
                        continue
                    b = raws[j]; j += 1
                    s = _il2cpp_string_from_bytes(b)
                    if s:
                        prefabs[m] = s
            actions_by_md = _read_action_lists(pid, act_pairs)
        except Exception:
            pass
    out = []
    for r in raw_rows:
        row = {"id": r["id"], "cls": cls_map.get(r["klass"]),
               "prefab": prefabs.get(r["md"]) if r in near else None,
               "x": r["x"], "z": r["z"], "dist": r["dist"]}
        if r["md"] in actions_by_md:
            row["actions"] = actions_by_md[r["md"]]
        out.append(row)
    return out or None


# ---- 背包（2026-12-01 打通，Phase 2 按 bag_type 拆包）----
# 链路：PlayerSelf.mData@440 -> UnitData.BagContainer@560 (InventoryContainer)
#      -> inventoryDic@24 (Dictionary<int,CInventory>)  key = Starve.bag_type
#      -> CInventory.itemLst@16 (List<InventoryItem>)
#         CInventory.<Type>@28  <UnlockSize>@32
# InventoryItem（2026-12 真机核对）：
#   <Index>@16（1 基格子）  bagType@132  num@140  useLeft@148
#   prefab@160  name@168  equipSlot@184（EquipType.Weapon=1 是手）
# Starve.bag_type（metadata fieldDefaultValues）：
#   Invalid0 Inventorybag1 Activeitembag2 Equipbag3 Extrabag4 Container5
#   HomeDepository6 Taskbag7 GlobalitemBag8 PetBag9
#   HomeResource10 HomeFood11 HomeAccessory12 HomeCollection13 All14
OFF_UNIT_DATA   = 440
OFF_BAG         = 560
OFF_BAG_DIC     = 24
OFF_BAG_ITEMS   = 16
F_ITEM_INDEX    = 16
F_ITEM_BAGTYPE  = 132
F_ITEM_NUM      = 140
F_ITEM_LEFT     = 148
F_ITEM_PREFAB   = 160
F_ITEM_NAME     = 168
F_ITEM_OBJID    = 124
F_ITEM_EQUIPSLOT = 184
F_ITEM_BLOB     = 192
# 快捷栏不是 Activeitembag，也不是 WebIndex。
# 真机：inventoryDic 没有 bag_type=2；WebType/WebIndex 只是背包类型和格子的镜像。
# 画面底栏来自 Lua QuickitemWnd（FairyGUI）：
#   propsBagLst[1..6] = 左起 6 个快捷格（Index + ItemObjId）
#   equipList[3]      = 最右手持格，和 Equipbag 手上那件是同一 itemObjId
# 空的头/身体占位格没有物品，不写入 hotbar_items。读不到整栏时返回 None，不造空列表冒充。
HOTBAR_QUICK_N = 6
HOTBAR_HAND_SLOT = 8
_LUA_M = 0x00FFFFFFFFFFFFFF

BAG_INVENTORY = 1
BAG_ACTIVE = 2
BAG_EQUIP = 3
BAG_EXTRA = 4
BAG_HOME = 6
BAG_HOME_RES = 10   # 仓库面板「道具」，容量 UnlockSize=60
BAG_HOME_FOOD = 11  # 仓库面板「食物」
# 随身：主背包 + 快捷栏 + 装备栏 + 额外包。家园仓库一律不进 inventory。
CARRY_BAG_TYPES = (BAG_INVENTORY, BAG_ACTIVE, BAG_EXTRA, BAG_EQUIP)
# 真机：点地图「仓库」存圆木进的是 HomeResource(10)，不是 HomeDepository(6)。
# 6 在内存里也有，但装的是没有 prefab 的占位。仓库计数三者都算，随身背包一律不含。
WAREHOUSE_BAG_TYPES = (BAG_HOME, BAG_HOME_RES, BAG_HOME_FOOD)
HAND_EQUIP_SLOT = 1   # Starve.EquipType.Weapon
# 身体护甲槽。实机验证 armorwood 穿戴后 bag_type=3, equip_slot=2。
BODY_EQUIP_SLOT = 2   # Starve.EquipType.Body
BAG_TYPE_NAMES = {
    0: "Invalid", 1: "Inventorybag", 2: "Activeitembag", 3: "Equipbag",
    4: "Extrabag", 5: "Container", 6: "HomeDepository", 7: "Taskbag",
    8: "GlobalitemBag", 9: "PetBag", 10: "HomeResource", 11: "HomeFood",
    12: "HomeAccessory", 13: "HomeCollection", 14: "All",
}


def bag_type_name(n):
    try:
        return BAG_TYPE_NAMES.get(int(n))
    except (TypeError, ValueError):
        return None


def _lua_untag(p):
    try:
        return int(p) & _LUA_M
    except (TypeError, ValueError):
        return 0


def _lua_int(raw, tt):
    """Lua 5.3 数字。tt=19 是整数（3|0x10），浮点只在正好是整数时收下。"""
    try:
        tt = int(tt) & 0x3F
        raw = int(raw)
    except (TypeError, ValueError):
        return None
    if (tt & 0x0F) != 3:
        return None
    if tt & 0x10:
        if raw >= (1 << 63):
            raw -= 1 << 64
        return int(raw)
    try:
        f = struct.unpack("<d", struct.pack("<Q", raw & 0xFFFFFFFFFFFFFFFF))[0]
    except Exception:
        return None
    if f != f or abs(f) > 1e7:
        return None
    n = int(f)
    return n if n == f else None


def _lua_table_header(pid, tab):
    tab = _lua_untag(tab)
    if tab <= 0x1000:
        return None
    try:
        b = read_multi(pid, [(tab, 0x40)])[0]
    except Exception:
        return None
    if len(b) < 0x28 or (b[8] & 0x3F) != 5:
        return None
    lsize = b[11]
    if lsize > 8:
        return None
    return {
        "lsize": lsize,
        "sizearr": struct.unpack_from("<I", b, 12)[0],
        "arr": _lua_untag(struct.unpack_from("<Q", b, 16)[0]),
        "node": _lua_untag(struct.unpack_from("<Q", b, 24)[0]),
    }


def _lua_hash_fields(pid, header, want=None):
    """读一张小表的字符串键。want 给定时只留下这些名字。表太大直接放弃，不扫。"""
    if not header:
        return None
    node = header.get("node") or 0
    lsize = header.get("lsize") or 0
    if not node or lsize < 0 or lsize > 8:
        return {} if header else None
    nn = 1 << lsize
    try:
        blob = read_multi(pid, [(node, 32 * nn)])[0]
    except Exception:
        return None
    if len(blob) < 32 * nn:
        return None
    ptrs = []
    metas = []
    for k in range(nn):
        b = k * 32
        if (blob[b + 24] & 0x3F) != 4:
            continue
        ptrs.append(_lua_untag(struct.unpack_from("<Q", blob, b + 16)[0]))
        metas.append((struct.unpack_from("<Q", blob, b)[0], blob[b + 8] & 0x3F))
    if not ptrs:
        return {}
    raws = []
    for i in range(0, len(ptrs), 40):
        try:
            raws.extend(read_multi(pid, [(p, 64) for p in ptrs[i:i + 40]]))
        except Exception:
            return None
    out = {}
    for raw, (rawv, vtt) in zip(raws, metas):
        if len(raw) < 28 or (raw[8] & 0x3F) != 4:
            continue
        name = raw[24:].split(b"\x00")[0].decode("utf-8", "replace")
        if want is not None and name not in want:
            continue
        out[name] = (rawv, vtt)
    return out


def _lua_array(pid, header, limit=16):
    if not header:
        return None
    n = header.get("sizearr") or 0
    arr = header.get("arr") or 0
    if n < 0 or n > limit:
        return None
    if n == 0 or not arr:
        return []
    try:
        ab = read_multi(pid, [(arr, 16 * n)])[0]
    except Exception:
        return None
    if len(ab) < 16 * n:
        return None
    out = []
    for i in range(n):
        rawv = struct.unpack_from("<Q", ab, i * 16)[0]
        tt = ab[i * 16 + 8] & 0x3F
        if tt:
            out.append((i + 1, rawv, tt))
    return out


def _lua_str(pid, rawv, tt):
    if (tt & 0x3F) != 4:
        return None
    p = _lua_untag(rawv)
    if p <= 0x1000:
        return None
    try:
        raw = read_multi(pid, [(p, 80)])[0]
    except Exception:
        return None
    if len(raw) < 28 or (raw[8] & 0x3F) != 4:
        return None
    return raw[24:].split(b"\x00")[0].decode("utf-8", "replace")


def _quickitem_uv_from_dic(pid, window_dic):
    """windowDic 只有三十来个键，用来找回 QuickitemWnd，不扫 _G。"""
    header = _lua_table_header(pid, window_dic)
    fields = _lua_hash_fields(pid, header, want={"QuickitemWnd"})
    if not fields or "QuickitemWnd" not in fields:
        return None
    rawv, tt = fields["QuickitemWnd"]
    if (tt & 0x3F) != 7:
        return None
    ud = _lua_untag(rawv)
    if ud <= 0x1000:
        return None
    try:
        hb = read_multi(pid, [(ud, 24)])[0]
    except Exception:
        return None
    if len(hb) < 24 or (hb[8] & 0x3F) != 7:
        return None
    uv = _lua_untag(struct.unpack_from("<Q", hb, 16)[0])
    return uv if uv > 0x1000 else None


def _quick_field_reqs(cache):
    """只读每格 ItemObjId。格子号从背包行回填，少占页，少一次往返。"""
    fields = cache.get("quickitem_fields") if isinstance(cache, dict) else None
    if not isinstance(fields, list) or not fields:
        return [], []
    reqs = []
    slots = []
    for ent in fields:
        if not isinstance(ent, dict):
            return [], []
        try:
            obj_at = _addr(ent.get("obj_at"))
            slot = int(ent.get("slot"))
        except (TypeError, ValueError):
            return [], []
        if obj_at <= 0x1000:
            return [], []
        slots.append(slot)
        reqs.append((obj_at, 16))
    return reqs, slots


def _quick_slots_from_blobs(blobs, slots):
    if not slots or len(blobs) != len(slots):
        return None
    out = []
    for blob, slot in zip(blobs, slots):
        if len(blob) < 16:
            return None
        oid = _lua_int(struct.unpack_from("<Q", blob, 0)[0], blob[8] & 0x3F)
        if oid is None or oid <= 0:
            return None
        out.append({"slot": slot, "item_obj_id": int(oid), "bag_index": None})
    out.sort(key=lambda r: r["slot"])
    return out


def _quick_slots_cached(pid, cache):
    """缓存没命中批量读时的兜底。布局变了返回 None。"""
    reqs, slots = _quick_field_reqs(cache)
    if not reqs:
        return None
    try:
        blobs = read_multi(pid, reqs)
    except Exception:
        return None
    return _quick_slots_from_blobs(blobs, slots)


def _remember_quick_fields(cache, entries):
    if not isinstance(cache, dict) or not entries:
        return
    try:
        c = _cache_load() or {}
        c["quickitem_fields"] = entries
        if cache.get("quickitem_uv"):
            c["quickitem_uv"] = cache.get("quickitem_uv")
        if cache.get("quickitem_window_dic"):
            c["quickitem_window_dic"] = cache.get("quickitem_window_dic")
        _cache_save(c)
        cache["quickitem_fields"] = entries
    except Exception:
        pass


def _quick_slots_from_uv(pid, uv):
    """返回 (quick_slots, field_entries, ok)。ok=False 表示这地址已经不是快捷栏窗口。"""
    header = _lua_table_header(pid, uv)
    if not header:
        return None, None, False
    fields = _lua_hash_fields(pid, header, want={"wndName", "propsBagLst"})
    if fields is None:
        return None, None, False
    name = _lua_str(pid, *fields["wndName"]) if "wndName" in fields else None
    if name != "QuickitemWnd" or "propsBagLst" not in fields:
        return None, None, False
    rawv, tt = fields["propsBagLst"]
    if (tt & 0x3F) != 5:
        return None, None, False
    ph = _lua_table_header(pid, _lua_untag(rawv))
    arr = _lua_array(pid, ph, limit=12)
    if arr is None:
        return None, None, True
    slots = []
    tables = []
    for idx, rawv, tt in arr:
        if idx > HOTBAR_QUICK_N or (tt & 0x3F) != 5:
            continue
        tables.append((idx, _lua_untag(rawv)))
    if not tables:
        return [], [], True
    headers = []
    for _idx, tab in tables:
        headers.append(_lua_table_header(pid, tab))
    # 六张小表的哈希一起解，避免逐张往返。
    parsed = []
    node_reqs = []
    live = []
    for (idx, tab), hd in zip(tables, headers):
        if not hd or not hd.get("node") or hd.get("lsize", 9) > 4:
            continue
        live.append((idx, tab, hd))
        node_reqs.append((hd["node"], 32 * (1 << hd["lsize"])))
    blobs = read_multi(pid, node_reqs) if node_reqs else []
    str_ptrs = []
    pending = []
    for (idx, tab, hd), blob in zip(live, blobs):
        nn = 1 << hd["lsize"]
        if len(blob) < 32 * nn:
            continue
        keys = {}
        for k in range(nn):
            b = k * 32
            if (blob[b + 24] & 0x3F) != 4:
                continue
            sp = _lua_untag(struct.unpack_from("<Q", blob, b + 16)[0])
            rawv = struct.unpack_from("<Q", blob, b)[0]
            vtt = blob[b + 8] & 0x3F
            keys[sp] = (rawv, vtt, hd["node"] + b)
            str_ptrs.append(sp)
        pending.append((idx, tab, keys))
    names = {}
    if str_ptrs:
        uniq = []
        seen = set()
        for p in str_ptrs:
            if p not in seen:
                seen.add(p)
                uniq.append(p)
        raws = []
        for i in range(0, len(uniq), 40):
            raws.extend(read_multi(pid, [(p, 48) for p in uniq[i:i + 40]]))
        for p, raw in zip(uniq, raws):
            if len(raw) >= 28 and (raw[8] & 0x3F) == 4:
                names[p] = raw[24:].split(b"\x00")[0].decode("utf-8", "replace")
    field_entries = []
    for idx, tab, keys in pending:
        got = {}
        addrs = {}
        for sp, (rawv, vtt, at) in keys.items():
            nm = names.get(sp)
            if nm in ("Index", "ItemObjId"):
                got[nm] = _lua_int(rawv, vtt)
                addrs[nm] = at
        if got.get("ItemObjId") is None or not addrs.get("ItemObjId") or not addrs.get("Index"):
            continue
        parsed.append({
            "slot": idx - 1,
            "item_obj_id": int(got["ItemObjId"]),
            "bag_index": got.get("Index"),
        })
        field_entries.append({
            "slot": idx - 1,
            "tab": hex(tab),
            "obj_at": hex(addrs["ItemObjId"]),
            "idx_at": hex(addrs["Index"]),
        })
    parsed.sort(key=lambda r: r["slot"])
    field_entries.sort(key=lambda r: r["slot"])
    return parsed, field_entries, True


def assemble_hotbar_items(quick_slots, equipped, rows):
    """quick_slots 是快捷栏窗口的格子；equipped 是手上那件。读不到窗口时不要调用。"""
    by_id = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        oid = row.get("item_obj_id")
        if oid is None:
            continue
        try:
            by_id[int(oid)] = row
        except (TypeError, ValueError):
            continue
    items = []
    seen = set()
    for slot in quick_slots or []:
        if not isinstance(slot, dict):
            continue
        try:
            oid = int(slot.get("item_obj_id"))
            vis = int(slot.get("slot"))
        except (TypeError, ValueError):
            continue
        row = by_id.get(oid)
        pref = row.get("prefab") if row else None
        if not pref:
            continue
        seen.add(oid)
        items.append({
            "slot": vis,
            "prefab": pref,
            "dur": row.get("left"),
            "num": row.get("num") or 1,
            "item_obj_id": oid,
            "bag_index": slot.get("bag_index") if slot.get("bag_index") is not None else row.get("index"),
            "kind": "quick",
            "bag_type": row.get("bag_type"),
        })
    hand_id = None
    if isinstance(equipped, dict):
        try:
            hand_id = int(equipped.get("item_obj_id")) if equipped.get("item_obj_id") is not None else None
        except (TypeError, ValueError):
            hand_id = None
        pref = equipped.get("prefab")
        if pref and (hand_id is None or hand_id not in seen):
            items.append({
                "slot": HOTBAR_HAND_SLOT,
                "prefab": pref,
                "dur": equipped.get("dur") if equipped.get("dur") is not None else equipped.get("left"),
                "num": 1,
                "item_obj_id": hand_id,
                "kind": "hand",
                "equip_slot": HAND_EQUIP_SLOT,
                "bag_type": BAG_EQUIP,
            })
    return items


def _read_hotbar_items(pid, rows, equipped, cache, prefetch=None):
    """读快捷栏。失败返回 None，成功（含空栏）返回 list。不扫堆，不走 discover。"""
    cache = cache if isinstance(cache, dict) else {}
    cached = None
    if prefetch and prefetch[0]:
        try:
            cached = _quick_slots_from_blobs(prefetch[0], prefetch[1])
        except Exception:
            cached = None
    if cached is None:
        try:
            cached = _quick_slots_cached(pid, cache)
        except Exception:
            cached = None
    if cached is not None:
        return assemble_hotbar_items(cached, equipped, rows)
    uv = _addr(cache.get("quickitem_uv"))
    quick, fields, ok = (None, None, False)
    if uv:
        try:
            quick, fields, ok = _quick_slots_from_uv(pid, uv)
        except Exception:
            quick, fields, ok = None, None, False
    if not ok:
        dic = _addr(cache.get("quickitem_window_dic"))
        if not dic:
            return None
        try:
            uv = _quickitem_uv_from_dic(pid, dic)
        except Exception:
            uv = None
        if not uv:
            return None
        try:
            quick, fields, ok = _quick_slots_from_uv(pid, uv)
        except Exception:
            return None
        if not ok or quick is None:
            return None
        cache["quickitem_uv"] = hex(uv)
    if quick is None:
        return None
    if fields:
        _remember_quick_fields(cache, fields)
    return assemble_hotbar_items(quick, equipped, rows)


def _read_strings_batch(pid, addrs):
    """一批 il2cpp string。短名字一次读完；超长的再补一轮，绝不逐个 _il2cpp_string。"""
    uniq = []
    seen = set()
    for a in addrs:
        try:
            a = int(a or 0)
        except (TypeError, ValueError):
            continue
        if a > 0x1000 and a not in seen:
            seen.add(a)
            uniq.append(a)
    if not uniq:
        return {}
    try:
        heads = read_multi(pid, [(a, 160) for a in uniq])
    except Exception:
        return {}
    out = {}
    retry = []
    for a, b in zip(uniq, heads):
        s = _il2cpp_string_from_bytes(b)
        if s:
            out[a] = s
            continue
        n = G.i32(b, 0x10) if b and len(b) >= 0x14 else None
        if n and 0 < n < 256 and 0x14 + n * 2 > len(b):
            retry.append((a, n))
    if retry:
        try:
            raws = read_multi(pid, [(a, 0x14 + n * 2) for a, n in retry])
        except Exception:
            raws = []
        for (a, _n), raw in zip(retry, raws):
            s = _il2cpp_string_from_bytes(raw)
            if s:
                out[a] = s
    return out


def _house_slots(house_rows):
    """仓库占格数：同一对象地址只算一格，num<=0 的空格不算。

    obj 缺失（真机偶发名字没读出来）时退回 (bag_key, slot, prefab)，避免把
    同一格重复计成两格。
    """
    counted = []
    seen = set()
    for row in house_rows:
        try:
            num = int(row.get("num") or 0)
        except (TypeError, ValueError):
            num = 0
        if num <= 0:
            continue
        obj = row.get("obj")
        key = ("obj", obj) if obj is not None else (
            "slot", row.get("bag_key"), row.get("slot"), row.get("prefab"))
        if key in seen:
            continue
        seen.add(key)
        counted.append(row)
    return counted


def _warehouse_usage(house_rows, house_unlock_size=None):
    """道具仓已占格数 / 总格数 / 空余格数 / 残组原木。

    实机家园 2 级道具仓（HomeResource, bag_key=10）是 60 格，面板显示 `29/60`。
    仓库自身 UnlockSize 读得到且 >=20 就用它，读不到退回 60。
    warehouse_log_partial：仓里有 0 < num < 20 的未满组原木，说明最后几根原木
    把残组补满了，此时 free==0 也可能还有半格可塞，满仓判定要更谨慎。
    """
    res_rows = [row for row in house_rows if row.get("bag_key") == BAG_HOME_RES]
    slots = _house_slots(res_rows if res_rows else house_rows)
    capacity = None
    try:
        if house_unlock_size is not None:
            cand = int(house_unlock_size)
            # 实机 2 级道具仓 60 格；>=20 才算可信，200 封顶挡掉脏读。
            if 20 <= cand <= 200:
                capacity = cand
    except (TypeError, ValueError):
        capacity = None
    if capacity is None:
        capacity = 60
    partial = False
    for row in house_rows:
        if (row.get("prefab") or row.get("name")) != "log":
            continue
        try:
            num = int(row.get("num") or 0)
        except (TypeError, ValueError):
            num = 0
        if 0 < num < 20:
            partial = True
            break
    return {
        "warehouse_used": len(slots),
        "warehouse_capacity": capacity,
        "warehouse_free_slots": max(0, capacity - len(slots)),
        "warehouse_log_partial": partial,
    }


def split_bag_items(rows, saw_warehouse=False, unlock_size=None,
                    house_unlock_size=None, food_unlock_size=None):
    """把已经读出的物品按包拆开。

    rows 每项至少有 obj / bag_key / bag_type / prefab / num。
    inventory 只计随身包（主背包、快捷栏、额外包、装备栏），按对象地址去重。
    物品自身 bag_type 若是仓库（10/11/6），即使挂在主背包键上也不进 inventory。
    同一 obj 同时挂在 HomeResource 和 HomeFood 只计一次，避免仓库数量加两次。
    HomeDepository 里 bag_type 仍是随身包的条目是镜像，不进 warehouse，也不重复计随身。
    读到了仓库字典键但里面没货，warehouse 是 {}；没读到这个包才是 None。
    unlock_size 是主背包 UnlockSize；house_unlock_size 是仓库（HomeResource）
    自己的 UnlockSize，没读到就按实机家园 2 级道具仓 60 格算；
    food_unlock_size 是食物仓（HomeFood）自己的 UnlockSize，没读到保持 None。
    """
    prefer = []
    equip_only = []
    equipped_rows = []
    house_rows = []
    seen_carry = set()
    seen_house = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        key = row.get("bag_key")
        bt = row.get("bag_type")
        if bt is None:
            bt = key
        obj = row.get("obj")
        if key in WAREHOUSE_BAG_TYPES and bt == key:
            if obj is None or obj not in seen_house:
                if obj is not None:
                    seen_house.add(obj)
                house_rows.append(row)
            continue
        if key == BAG_EQUIP and bt in (None, BAG_EQUIP):
            equipped_rows.append(row)
        if (key in (BAG_INVENTORY, BAG_ACTIVE, BAG_EXTRA)
                and bt in (None, BAG_INVENTORY, BAG_ACTIVE, BAG_EXTRA)
                and row.get("prefab") and obj not in seen_carry):
            seen_carry.add(obj)
            prefer.append(row)
        elif key == BAG_EQUIP and bt in (None, BAG_EQUIP) and row.get("prefab"):
            equip_only.append(row)
    carry = list(prefer)
    for row in equip_only:
        obj = row.get("obj")
        if obj not in seen_carry:
            seen_carry.add(obj)
            carry.append(row)
    items = []
    count = {}
    for row in carry:
        pref = row.get("prefab")
        if not pref:
            continue
        num = row.get("num") or 0
        try:
            num = int(num)
        except (TypeError, ValueError):
            num = 0
        item = {
            "prefab": pref,
            "num": num,
            "left": row.get("left"),
            "name": row.get("name"),
            "bag_type": row.get("bag_type") if row.get("bag_type") is not None else row.get("bag_key"),
            "slot": row.get("slot"),
        }
        if row.get("equip_slot") is not None:
            item["equip_slot"] = row.get("equip_slot")
        if row.get("index") is not None:
            item["index"] = row.get("index")
        if row.get("item_obj_id") is not None:
            item["item_obj_id"] = row.get("item_obj_id")
        items.append(item)
        count[pref] = count.get(pref, 0) + num
    equipped_items = []
    seen_eq = set()
    for row in equipped_rows:
        pref = row.get("prefab")
        obj = row.get("obj")
        if not pref or obj in seen_eq:
            continue
        seen_eq.add(obj)
        left = row.get("left")
        equipped_items.append({
            "prefab": pref,
            "num": row.get("num") or 1,
            "left": left,
            "dur": left,
            "useLeft": left,
            "name": row.get("name"),
            "bag_type": BAG_EQUIP,
            "slot": row.get("slot"),
            "equip_slot": row.get("equip_slot"),
        })
        if row.get("item_obj_id") is not None:
            equipped_items[-1]["item_obj_id"] = row.get("item_obj_id")
    hand = None
    for it in equipped_items:
        if it.get("equip_slot") == HAND_EQUIP_SLOT:
            hand = {"prefab": it.get("prefab"), "dur": it.get("dur"),
                    "left": it.get("left"), "useLeft": it.get("useLeft", it.get("left")),
                    "slot": it.get("slot"),
                    "equip_slot": HAND_EQUIP_SLOT, "bag_type": BAG_EQUIP}
            if it.get("item_obj_id") is not None:
                hand["item_obj_id"] = it.get("item_obj_id")
            break
    # 身体护甲槽：实机 armorwood 穿戴后 bag_type=3, equip_slot=2。没穿就是 None。
    body_armor = None
    for it in equipped_items:
        if it.get("equip_slot") != BODY_EQUIP_SLOT:
            continue
        body_armor = {"prefab": it.get("prefab"), "dur": it.get("dur"),
                      "left": it.get("left"), "useLeft": it.get("useLeft", it.get("left")),
                      "slot": it.get("slot"),
                      "equip_slot": BODY_EQUIP_SLOT, "bag_type": BAG_EQUIP}
        if it.get("item_obj_id") is not None:
            body_armor["item_obj_id"] = it.get("item_obj_id")
        break
    warehouse = None
    if saw_warehouse:
        warehouse = {}
        for row in house_rows:
            pref = row.get("prefab") or row.get("name")
            if not pref:
                continue
            try:
                num = int(row.get("num") or 0)
            except (TypeError, ValueError):
                num = 0
            warehouse[pref] = warehouse.get(pref, 0) + num
    unlock = None
    try:
        if unlock_size is not None and 1 <= int(unlock_size) <= 80:
            unlock = int(unlock_size)
    except (TypeError, ValueError):
        unlock = None
    usage = {
        "warehouse_used": None,
        "warehouse_capacity": None,
        "warehouse_free_slots": None,
        "warehouse_log_partial": None,
    }
    if saw_warehouse:
        usage = _warehouse_usage(house_rows, house_unlock_size)
    warehouse_items = None
    warehouse_food_used = None
    warehouse_food_capacity = None
    if saw_warehouse:
        warehouse_items = []
        food_slots = []
        seen_food = set()
        for row in house_rows:
            try:
                key = int(row.get("bag_key"))
            except (TypeError, ValueError):
                continue
            if key not in (BAG_HOME_RES, BAG_HOME_FOOD):
                continue
            pref = row.get("prefab") or row.get("name")
            try:
                num = int(row.get("num") or 0)
            except (TypeError, ValueError):
                num = 0
            if not pref or num <= 0:
                continue
            warehouse_items.append({
                "slot": row.get("slot"),
                "bag_key": key,
                "bag_type": row.get("bag_type") if row.get("bag_type") is not None else key,
                "prefab": pref,
                "num": num,
                "left": row.get("left"),
            })
            if key != BAG_HOME_FOOD:
                continue
            obj = row.get("obj")
            food_key = ("obj", obj) if obj is not None else (
                "slot", key, row.get("slot"), pref)
            if food_key in seen_food:
                continue
            seen_food.add(food_key)
            food_slots.append(row)
        warehouse_food_used = len(food_slots)
        # 食物格上限必须来自 HomeFood 真实 UnlockSize；读不到就保持 None，不猜 60。
        try:
            if food_unlock_size is not None:
                cand = int(food_unlock_size)
                if 1 <= cand <= 200:
                    warehouse_food_capacity = cand
        except (TypeError, ValueError):
            warehouse_food_capacity = None
    return {
        "items": items,
        "count": count,
        "equipped": hand,
        "body_armor": body_armor,
        "equipped_items": equipped_items,
        "warehouse": warehouse,
        "warehouse_items": warehouse_items,
        "bag_unlock_size": unlock,
        "warehouse_used": usage["warehouse_used"],
        "warehouse_capacity": usage["warehouse_capacity"],
        "warehouse_free_slots": usage["warehouse_free_slots"],
        "warehouse_log_partial": usage["warehouse_log_partial"],
        "warehouse_food_used": warehouse_food_used,
        "warehouse_food_capacity": warehouse_food_capacity,
    }


def _read_inventory_v2(pid, player_self, only_types=None, hotbar_cache=None):
    """读玩家各包。失败返回 None，绝不返回空背包冒充身上没东西。

    only_types 给定时只展开这些 bag_type 的物品（快读装备/仓库用），
    但字典头仍会看一眼，用来判断仓库在不在、主背包 UnlockSize 是多少。
    inventory / inventory_items 只含随身包，不含 HomeDepository。
    """
    if not player_self or player_self <= 0x1000:
        return None
    try:
        b = read_multi(pid, [(player_self, OFF_UNIT_DATA + 8)])[0]
        md = G.untag(G.u64(b, OFF_UNIT_DATA))
        if md <= 0x1000:
            return None
        mb = read_multi(pid, [(md, OFF_BAG + 8)])[0]
        bag = G.untag(G.u64(mb, OFF_BAG))
        if bag <= 0x1000:
            return None
        bb = read_multi(pid, [(bag, OFF_BAG_DIC + 16)])[0]
        dct = G.untag(G.u64(bb, OFF_BAG_DIC))
        if dct <= 0x1000:
            return None
        db = read_multi(pid, [(dct, 0x40)])[0]
        cnt = G.i32(db, 0x20)
        ent = G.untag(G.u64(db, 0x18))
        if cnt is None or not (0 <= cnt <= 64) or ent <= 0x1000:
            return None
        ea = read_multi(pid, [(ent, 0x20 + max(cnt, 1) * 24)])[0]
        entries = []
        for i in range(cnt):
            base = 0x20 + i * 24
            # Dictionary entry.hashCode < 0 是已释放槽。回城加载时旧指针还在，
            # 不跳过会把仓库 log 串进随身背包。
            hc = G.i32(ea, base)
            if hc is None or hc < 0:
                continue
            key = G.i32(ea, base + 8)
            val = G.untag(G.u64(ea, base + 16))
            if key is None or val <= 0x1000:
                continue
            entries.append((int(key), val))
        if not entries:
            return None
        heads = read_multi(pid, [(v, 40) for _, v in entries])
        bags = []
        unlock_size = None
        # 仓库自己的 UnlockSize（HomeResource / HomeFood）。读不到就保持未知。
        house_unlock = None
        food_unlock = None
        saw_warehouse = False
        want = None if not only_types else set(int(x) for x in only_types)
        for (key, _val), hb in zip(entries, heads):
            if len(hb) < 36:
                continue
            lst = G.untag(G.u64(hb, OFF_BAG_ITEMS))
            typ = G.i32(hb, 28)
            unlock = G.i32(hb, 32)
            if key == BAG_INVENTORY:
                unlock_size = unlock
            # 没展开这个包就不能说「仓库是空的」。只有真正要读的类型才算看到了。
            if key in WAREHOUSE_BAG_TYPES and (want is None or key in want):
                saw_warehouse = True
                if key == BAG_HOME_RES and unlock is not None:
                    house_unlock = unlock
                if key == BAG_HOME_FOOD and unlock is not None:
                    food_unlock = unlock
            bags.append({"key": key, "type": typ, "unlock": unlock, "list": lst})
        lists = []
        for bag_row in bags:
            if want is not None and bag_row["key"] not in want:
                continue
            lst = bag_row["list"]
            if lst and lst > 0x1000:
                lists.append(bag_row)
        lbufs = read_multi(pid, [(r["list"], 0x20) for r in lists]) if lists else []
        pending = []
        for bag_row, lb in zip(lists, lbufs):
            if len(lb) < 0x1C:
                continue
            items = G.untag(G.u64(lb, 0x10))
            size = G.i32(lb, 0x18)
            if not size or size <= 0:
                continue
            if items <= 0x1000 or size >= 300:
                continue
            pending.append((bag_row, items, size))
        ptr_bufs = read_multi(pid, [(items, 0x20 + size * 8) for _, items, size in pending]) if pending else []
        raw_rows = []
        for (bag_row, _items, size), arr in zip(pending, ptr_bufs):
            if len(arr) < 0x20 + size * 8:
                continue
            for j in range(size):
                e = G.untag(G.u64(arr, 0x20 + j * 8))
                if e > 0x1000:
                    raw_rows.append((bag_row["key"], j, e))
        item_reqs = [(e, F_ITEM_BLOB) for _, _, e in raw_rows]
        hot_reqs, hot_slots = ([], [])
        if want is None:
            hot_reqs, hot_slots = _quick_field_reqs(hotbar_cache)
        bufs = read_multi(pid, item_reqs + hot_reqs) if (item_reqs or hot_reqs) else []
        ibufs = bufs[:len(item_reqs)]
        hot_blobs = bufs[len(item_reqs):]
        str_addrs = []
        parsed = []
        for (key, j, e), ib in zip(raw_rows, ibufs):
            if len(ib) < F_ITEM_PREFAB + 8:
                continue
            pref_p = G.untag(G.u64(ib, F_ITEM_PREFAB))
            name_p = G.untag(G.u64(ib, F_ITEM_NAME))
            idx = G.i32(ib, F_ITEM_INDEX)
            slot = (idx - 1) if isinstance(idx, int) and idx >= 1 else j
            parsed.append({
                "obj": e,
                "bag_key": key,
                "bag_type": G.i32(ib, F_ITEM_BAGTYPE),
                "num": G.i32(ib, F_ITEM_NUM) or 0,
                "left": G.i32(ib, F_ITEM_LEFT),
                "slot": slot,
                "index": idx,
                "equip_slot": G.i32(ib, F_ITEM_EQUIPSLOT),
                "item_obj_id": G.i32(ib, F_ITEM_OBJID),
                "pref_p": pref_p,
                "name_p": name_p,
            })
            str_addrs.append(pref_p)
            str_addrs.append(name_p)
        strings = _read_strings_batch(pid, str_addrs)
        rows = []
        for row in parsed:
            pref_p = row.pop("pref_p")
            name_p = row.pop("name_p")
            row["prefab"] = strings.get(pref_p)
            row["name"] = strings.get(name_p)
            rows.append(row)
            if (row.get("bag_key") == BAG_EQUIP and row.get("equip_slot") == HAND_EQUIP_SLOT
                    and row.get("prefab")):
                _remember_hand(row.get("obj"), pref_p, row.get("prefab"), row.get("name"))
        # 快读没展开主背包时，不能把只含装备的 count 当成 inventory。
        got = split_bag_items(rows, saw_warehouse=saw_warehouse,
                              unlock_size=unlock_size,
                              house_unlock_size=house_unlock,
                              food_unlock_size=food_unlock)
        if want is not None:
            got["partial"] = True
        if not got["items"] and not got["equipped_items"] and not saw_warehouse and want is None:
            return None
        if want is None:
            try:
                got["hotbar_items"] = _read_hotbar_items(
                    pid, rows, got.get("equipped"), hotbar_cache,
                    prefetch=(hot_blobs, hot_slots))
            except Exception:
                got["hotbar_items"] = None
        return got
    except Exception:
        return None


def _apply_bag_read(out, got, full):
    """把拆包结果写进状态。快读不准用残缺 count 冒充随身背包。"""
    if not isinstance(out, dict) or not isinstance(got, dict):
        return
    if full and not got.get("partial"):
        if isinstance(got.get("count"), dict):
            out["inventory"] = got["count"]
        if isinstance(got.get("items"), list):
            out["inventory_items"] = got["items"]
    if "equipped" in got:
        out["equipped"] = got.get("equipped")
    if "body_armor" in got:
        out["body_armor"] = got.get("body_armor")
    if "equipped_items" in got:
        out["equipped_items"] = got.get("equipped_items")
    if "warehouse" in got:
        out["warehouse"] = got.get("warehouse")
    # 仓库容量快照：只有真正读到仓库字典才有值，没读到保持 None（不是 0）。
    for key in ("warehouse_used", "warehouse_capacity",
                "warehouse_free_slots", "warehouse_log_partial",
                "warehouse_items", "warehouse_food_used", "warehouse_food_capacity"):
        if key in got:
            out[key] = got.get(key)
    if got.get("bag_unlock_size"):
        out["bag_unlock_size"] = got["bag_unlock_size"]
    if "hotbar_items" in got:
        items = got.get("hotbar_items")
        out["hotbar_items"] = items if (items is None or isinstance(items, list)) else None


def _attach_optional(c, out):
    """缓存里有地址才小块读；没有就保持 None。失败也不许把 None 写成 {}。"""
    if not isinstance(out, dict):
        return None
    out = dict(out)
    inv = out.get("inventory", None) if "inventory" in out else None
    near = out.get("nearby", None) if "nearby" in out else None
    if c and c.get("inventory_addr") and inv is None and "inventory" not in out:
        try:
            inv = _read_inventory(c["pid"], c.get("inventory_addr"))
        except Exception:
            inv = None
    if c and c.get("unit_list_addr") and near is None and "nearby" not in out:
        try:
            near = _read_nearby(c["pid"], c.get("unit_list_addr"), out.get("position"))
        except Exception:
            near = None
    # 调用方已经给了 None / dict / list 就原样留，不要“修”成空容器
    if "inventory" in out:
        inv = out["inventory"]
    if "nearby" in out:
        near = out["nearby"]
    out["inventory"] = inv if (inv is None or isinstance(inv, dict)) else None
    out["nearby"] = near if (near is None or isinstance(near, list)) else None
    return out

def _read_fast(c, units=False, inv=False):
    pid = c["pid"]
    cur = G.find_pid()
    if not cur or int(cur) != int(pid):
        raise RuntimeError(f"进程已变（缓存 {pid} / 当前 {cur}）")

    ps = int(c["player_self"], 16)
    um = int(c["unit_manager"], 16) if c.get("unit_manager") else 0
    zn = int(c["zone"], 16) if c.get("zone") else 0

    reqs = [(ps, 0x340)]
    idx_um = idx_zone = idx_npc = -1
    if um:
        idx_um = len(reqs); reqs.append((um, 0x70))
    if zn:
        idx_zone = len(reqs); reqs.append((zn, 0x40))
    _hand_seed(c)
    idx_hand = -1
    if _HAND.get("addr", 0) > 0x1000:
        idx_hand = len(reqs)
        reqs.append((_HAND["addr"], F_ITEM_BLOB))
    # 先读 ps，拿到 netpos 后可能要再读一次，所以第一轮先读已知三者。
    # 手上物品地址已知时并进这一轮，耐久不用再扫包。
    bufs = read_multi(pid, reqs)
    psb = bufs[0]
    if len(psb) < 0x330:
        raise RuntimeError("player_self 读不通")

    out = {"health": G.i32(psb, G.F_HP), "hunger": G.i32(psb, G.F_HUNGER),
           "sanity": G.i32(psb, G.F_SANITY)}
    if not all(0 <= out[k] <= 100000 for k in ("health", "hunger", "sanity")):
        raise RuntimeError("数值异常，缓存可能失效")

    npc = G.untag(G.u64(psb, G.P_NETPOS))

    # ---- 自愈：重登/换场景后 PlayerSelf 是**新对象**，缓存里的旧地址 netpos 为 NULL ----
    # 实测（2026-12-01 重登后）：旧地址 0x6d134df000 的 vitals 仍是 140/160/140
    # （和画面完全一致，所以**不能**靠 vitals 判断地址是否还指着玩家），
    # 但 P_NETPOS@752 = 0x0。此时 UnitManager.<Self> 已经指向新对象 0x6d4c09fa80。
    # 直接换过去并写回缓存，省掉 40-60s 全堆扫（扫堆是 ACE K8 杀进程的高危动作）。
    if npc <= 0x1000 and idx_um >= 0 and len(bufs[idx_um]) >= 0x70:
        live = G.untag(G.u64(bufs[idx_um], 64))
        if live > 0x1000 and live != ps:
            try:
                lb = read_multi(pid, [(live, 0x340)])[0]
            except Exception:
                lb = b""
            if len(lb) >= 0x330:
                lnpc = G.untag(G.u64(lb, G.P_NETPOS))
                hp, hu, sa = (G.i32(lb, G.F_HP), G.i32(lb, G.F_HUNGER),
                              G.i32(lb, G.F_SANITY))
                if lnpc > 0x1000 and all(0 <= v <= 100000 for v in (hp, hu, sa)):
                    ps, psb, npc = live, lb, lnpc
                    out = {"health": hp, "hunger": hu, "sanity": sa}
                    out["user_obj_id"] = G.i32(bufs[idx_um], 84)
                    out["current_unit_id"] = G.i32(bufs[idx_um], 104)
                    out["self_healed"] = True
                    try:
                        c = dict(c)
                        c["player_self"] = hex(live)
                        c["netpos"] = hex(lnpc)
                        c["ts"] = time.time()
                        _cache_save(c)
                    except Exception:
                        pass

    reqs2, tags = [], []
    hand_info = None
    if idx_hand >= 0 and idx_hand < len(bufs):
        hand_info = _parse_hand_blob(bufs[idx_hand])
        if hand_info is None:
            _clear_hand()
        elif hand_info["pref_p"] == _HAND.get("pref_p") and _HAND.get("prefab"):
            out["equipped"] = _equipped_dict(
                _HAND["prefab"], hand_info["left"], hand_info.get("slot"),
                hand_info.get("obj_id"), _HAND.get("name"),
            )
            hand_info = None
        else:
            reqs2.append((hand_info["pref_p"], 0x60))
            tags.append("hand_prefab")
    if npc > 0x1000:
        reqs2.append((npc, 0x70)); tags.append("npc")
    if idx_um >= 0 and len(bufs[idx_um]) >= 0x70:
        ub = bufs[idx_um]
        out["user_obj_id"] = G.i32(ub, 84); out["current_unit_id"] = G.i32(ub, 104)
    if idx_zone >= 0 and len(bufs[idx_zone]) >= 0x28:
        zb = bufs[idx_zone]
        out["zone_id"] = G.i32(zb, 16)
        reqs2.append((G.untag(G.u64(zb, 24)), 0x400)); tags.append("zone_name")

    if reqs2:
        b2 = read_multi(pid, reqs2)
        for t, bb in zip(tags, b2):
            if t == "npc" and len(bb) >= 0x70:
                out["position"] = G.v3(bb, G.F_LASTSYNC)
            elif t == "zone_name" and len(bb) >= 0x18:
                n = G.i32(bb, 0x10)
                if 0 < n < 200:
                    try: out["zone_name"] = bb[0x14:0x14 + n*2].decode("utf-16-le", "replace")
                    except Exception: pass
            elif t == "hand_prefab" and hand_info is not None:
                pref = _il2cpp_string_from_bytes(bb)
                if pref:
                    _remember_hand(_HAND.get("addr") or 0, hand_info["pref_p"], pref, _HAND.get("name"))
                    out["equipped"] = _equipped_dict(
                        pref, hand_info["left"], hand_info.get("slot"), hand_info.get("obj_id"),
                    )
    # 背包 / 附近实体：只吃缓存地址，一次小块，失败保持 None
    out["inventory"] = None
    out["nearby"] = None
    try:
        if c.get("inventory_addr"):
            out["inventory"] = _read_inventory(pid, c.get("inventory_addr"))
        if c.get("unit_list_addr"):
            out["nearby"] = _read_nearby(pid, c.get("unit_list_addr"), out.get("position"))
        # 单位字典是正解：有坐标、有类型、有 prefab 名，而且不依赖额外缓存地址。
        # 但它比基础状态慢一个数量级（实测 1.2~4s，随单位数增长），所以默认**不读**：
        # 主循环每 tick 只要坐标/血量；需要"周围有什么"时显式传 units=True。
        if um and units:
            out["nearby"] = _read_units(pid, um, out.get("position")) or out["nearby"]
        if inv:
            got = _read_inventory_v2(pid, ps, hotbar_cache=c)
            _apply_bag_read(out, got, full=True)
        elif out.get("equipped") is None:
            # 冷启动才走装备栏。只读 Equipbag 那一件，不扫主背包、不扫仓库、不 discover。
            got = _read_inventory_v2(pid, ps, only_types=(BAG_EQUIP,))
            if isinstance(got, dict):
                if got.get("equipped"):
                    out["equipped"] = got["equipped"]
                if got.get("body_armor"):
                    out["body_armor"] = got["body_armor"]
                if got.get("equipped_items"):
                    out["equipped_items"] = got["equipped_items"]
    except Exception:
        out["inventory"] = out.get("inventory", None)
        out["nearby"] = out.get("nearby", None)
    if not isinstance(out.get("inventory"), dict):
        out["inventory"] = None
    for _key in ("warehouse_used", "warehouse_capacity",
                 "warehouse_free_slots", "warehouse_log_partial"):
        out.setdefault(_key, None)
    if not isinstance(out.get("nearby"), list):
        out["nearby"] = None
    return _mark_in_world(out)


def _discover_stamp(cached=None):
    """冷却锚点：模块级时间戳与缓存 ts 取较新的一个。"""
    last = float(_LAST_DISCOVER_TS or 0)
    c = cached
    if c is None:
        try:
            c = _cache_load()
        except Exception:
            c = None
    if isinstance(c, dict) and c.get("ts"):
        try:
            last = max(last, float(c["ts"]))
        except Exception:
            pass
    return last


def _discover_blocked(cached, cooldown):
    try:
        cooldown = float(cooldown)
    except Exception:
        cooldown = 300.0
    if cooldown <= 0:
        return False
    last = _discover_stamp(cached)
    if last <= 0:
        return False
    return (time.time() - last) < cooldown


def _run_discover():
    """真正调用 discover()。调用前先占冷却位，这样连续失败也不会连扫两次。"""
    global _LAST_DISCOVER_TS
    _LAST_DISCOVER_TS = time.time()
    c, st = discover()
    out = _normalize(st)
    try:
        fast = _read_fast(c, units=True)
        if isinstance(fast, dict):
            out = fast
    except Exception:
        pass
    return _attach_optional(c, out)


def read_states(force_discover=False, allow_discover=False, discover_cooldown=300.0,
                units=False, inventory=False):
    """对外接口：返回当前游戏状态 dict（毫秒级），失败返回 None，不抛。

    allow_discover 默认 False：快读失败 / 没缓存时**绝不**自动 discover()。
    切场景、登录页连续全堆扫会触发 ACE K8 杀进程，这是要拆的暗雷。

    force_discover / allow_discover 为 True 时仍守冷却（缓存 ts 或
    `_LAST_DISCOVER_TS`，`discover_cooldown` 秒内拒绝重入），冷却中或
    discover 自己失败都返回 None，不把异常扔给主循环。

    成功时字典与旧字段兼容，并带上：
      inventory: dict | None   —— 没接通必须是 None，禁止 {} 冒充空背包
      nearby:    list | None
    """
    try:
        cached = None if force_discover else _cache_load()
    except Exception:
        cached = None

    if force_discover or not cached:
        if not force_discover and not allow_discover:
            return None
        if _discover_blocked(None if force_discover else cached, discover_cooldown):
            return None
        try:
            return _run_discover()
        except Exception:
            return None
    try:
        try:
            fast = _read_fast(cached, units=units, inv=inventory)
        except TypeError:      # 被单测/外部替换成单参版本时回退，别把异常扔给调用方
            fast = _read_fast(cached)
        return _attach_optional(cached, fast)
    except Exception:
        if not allow_discover:
            return None
        if _discover_blocked(cached, discover_cooldown):
            return None
        try:
            return _run_discover()
        except Exception:
            return None

def _mark_in_world(out):
    """在世界的免费判据：坐标解得出来 **且** 账号已登录过。不抓屏、不加读。

    实测对照（2026-12-01，同一进程 pid 10935）：

        世界内（notes/13a §6.5）    position=[1.617,0.0,5.651]  user_obj_id=192
        标题页（本次复核）          position 读不出            user_obj_id=0

    关键坑：hp/hunger/sanity 在标题页照样读出 140/160/140，与真实世界内**一模一样**，
    那是上次会话角色被销毁后的残留内存。所以**不许**用这三项判活，
    否则登录页会被当成在世界里，动作直接点到 QQ/微信登录按钮上。
    判据只用 position（netpos 链解不出 = 没有玩家单位）和 user_obj_id（未登录计数为 0）。
    """
    if not isinstance(out, dict):
        return out
    try:
        uid = int(out.get("user_obj_id") or 0)
    except Exception:
        uid = 0
    out["in_world"] = bool(out.get("position")) and uid != 0
    return out


# 对外别名：loop 用它把任何来源的状态 dict 归一化（保证判据只有一份实现）
mark_in_world = _mark_in_world


def _normalize(st):
    keep = ("health", "hunger", "sanity", "position", "zone_id", "zone_name",
            "user_obj_id", "current_unit_id")
    return _mark_in_world({k: st[k] for k in keep if k in st})

if __name__ == "__main__":
    # 手工跑才允许一次 discover；库的默认值仍是不许扫
    t0 = time.time()
    s = read_states(allow_discover=True)
    print(f"耗时 {(time.time()-t0)*1000:.0f} ms")
    print(json.dumps(s, ensure_ascii=False, indent=2, default=str))
