#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""读取「冒险指南」相关的客户端状态（只读 /proc/<pid>/mem，不注入、不写游戏）。

结论先说（2026-12-01 实测，详见 notes/13d）
------------------------------------------------
* **il2cpp 侧能读到的指南状态只有「客户端存档 protobuf」这一层**：
    - `Clientsave.GuideNodeSchedule.guideID_`  → repeated int32（实测 21 条）
    - `Clientsave.GuideWindowRecord.guideID_`  → repeated int32（实测 1 条）
    - `Clientsave.ProsperityInfo.broadcast_`   → int32
  这三条是**已持久化的调度表**，名字里的 GuideNode 指的是「教学/指南窗口调度」，
  **不是**冒险指南界面上的 `沙盒必做(2/5)` 那种分数。
* 界面上 `沙盒必做(2/5) / 家园必做(0/2) / 推荐选做(0/5) / 繁荣度达到(1000/3000) /
  开启活跃宝箱(1/2) / 材料 3/5 2/5 0/5` 这些**分数本身在 Lua 5.3.5 里**（libxlua.so 已加载，
  XLua.LuaEnv 单实例已定位），il2cpp 那边没有对应的 manager / 字段（见 notes/13d §4 排除清单）。
  本脚本因此只能打印「配置侧目标值」+「客户端存档调度表」，读不到 cur/target 分数。
* `Resadventureguide`（707 行）是冒险指南的**配置表**，含 Id/Label/Optional/AchievementId/
  GuideidSandbox/Percent/PreId/Tag…，界面上的「5、2、5、3000」这类**分母/目标值**来自这里
  （真正的目标数字在 `Resachievement.TargetNum` 里，见 --config）。

用法
    python3 guide_state.py            # 打印指南相关客户端状态 + 配置分组统计
    python3 guide_state.py --json
    python3 guide_state.py --config   # 额外 dump Resadventureguide 全表（707 行）
    python3 guide_state.py --pid N
"""
import argparse
import collections
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gamestate as G

META = G.METADATA
TAG = 0x00FFFFFFFFFFFFFF


# ------------------------------------------------------------------ 小工具
def u64(b, o):
    return struct.unpack_from("<Q", b, o)[0] if o + 8 <= len(b) else 0


def untag(p):
    return p & TAG


def il2cpp_list(ic, addr):
    """List<T> / RepeatedField<T> 的通用布局：+0x10 _items, +0x18 _size。"""
    b = G.read_mem(ic.pid, addr, 0x28)
    if len(b) < 0x20:
        return [], None, None
    items = untag(u64(b, 16))
    size = G.i32(b, 24)
    return items, size, b


def int32_array(ic, items, size):
    """int[] 布局：+0x10 bounds, +0x18 max_length, +0x20 起是数据。"""
    if not (0x1000 < items < 0x00FFFFFFFFFFFF):
        return []
    h = G.read_mem(ic.pid, items, 0x20)
    if len(h) < 0x20:
        return []
    maxlen = u64(h, 0x18)
    n = min(maxlen, size if size and size > 0 else maxlen, 4096)
    raw = G.read_mem(ic.pid, items + 0x20, n * 4)
    return list(struct.unpack_from("<%di" % (len(raw) // 4), raw)) if raw else []


def read_int_repeated_field(ic, ti_fields, obj_addr, fname):
    """protobuf RepeatedField<int>：message 的字段指向 RepeatedField 对象，
    对象里 +0x10 _items(int[])，+0x18 _size。"""
    f = ti_fields.get(fname)
    if not f or f["offset"] <= 0:
        return []
    b = G.read_mem(ic.pid, obj_addr, f["offset"] + 8)
    rf = untag(u64(b, f["offset"]))
    if not (0x1000 < rf < 0x00FFFFFFFFFFFF):
        return []
    items, size, _ = il2cpp_list(ic, rf)
    return int32_array(ic, items, size)


# ------------------------------------------------------------------ 类定位
def locate(ic, meta, spec_list):
    """[(namespace, name)] -> {name: ti}，并一次性做 class 发现。"""
    out = {}
    for ns, nm in spec_list:
        ti = meta.type_index_of(nm, ns)
        if ti is not None:
            out[nm] = ti
    ic.discover_classes([t for t in out.values() if t is not None])
    return out


def field_map(ic, ti):
    return {f["name"]: f for f in ic.fields(ti)}


def instance0(ic, ti):
    inst = ic.instances_multi([ti], limit=2)
    got = inst.get(ti) or []
    return got[0] if got else None


def read_field_value(ic, ti_fields, buf, name):
    f = ti_fields.get(name)
    if not f or f["offset"] <= 0:
        return None
    o = f["offset"]
    tn = ic.tname(f["type_ptr"])
    if tn == "int":
        return G.i32(buf, o)
    if tn == "bool":
        return bool(buf[o]) if o < len(buf) else None
    if tn == "float":
        return G.f32(buf, o)
    if tn in ("long", "ulong"):
        return u64(buf, o)
    if tn == "string":
        return G.il2cpp_string(ic, u64(buf, o))
    p = untag(u64(buf, o))
    return ("ptr", hex(p)) if 0x1000 < p < 0x00FFFFFFFFFFFF else None


# --------------------------------------------------- Clientsave 里的指南存档
CLIENTSAVE = [("Clientsave", "GuideNodeSchedule"),
              ("Clientsave", "GuideWindowRecord"),
              ("Clientsave", "ProsperityInfo")]


def read_client_save(ic, meta):
    """读 Clientsave.* 的运行时 protobuf 实例；这些是「客户端存档」层，不是界面分数。"""
    out = {"note": "客户端存档层（protobuf 实例），非界面分数"}
    tis = locate(ic, meta, CLIENTSAVE)

    ti = tis.get("GuideNodeSchedule")
    if ti is not None:
        a = instance0(ic, ti)
        fl = field_map(ic, ti)
        if a:
            out["guide_node_schedule"] = {
                "addr": hex(a),
                "guide_ids": read_int_repeated_field(ic, fl, a, "guideID_"),
            }
        else:
            out["guide_node_schedule"] = None

    ti = tis.get("GuideWindowRecord")
    if ti is not None:
        a = instance0(ic, ti)
        fl = field_map(ic, ti)
        if a:
            out["guide_window_record"] = {
                "addr": hex(a),
                "guide_ids": read_int_repeated_field(ic, fl, a, "guideID_"),
            }
        else:
            out["guide_window_record"] = None

    ti = tis.get("ProsperityInfo")
    if ti is not None:
        a = instance0(ic, ti)
        if a:
            fl = field_map(ic, ti)
            b = G.read_mem(ic.pid, a, 0x60)
            out["prosperity_info"] = {
                "addr": hex(a),
                "broadcast": read_field_value(ic, fl, b, "broadcast_"),
            }
    return out


# --------------------------------------------- 冒险指南配置表 Resadventureguide
CFG_LISTIMP = [("ProjectxResource", "ResadventureguideListImp")]
CFG_ROW = [("ProjectxResource", "Resadventureguide")]

CFG_COLS = ["Id", "Label", "Optional", "AchievementId", "AchievementText",
            "Percent", "GuideidSandbox", "Tag", "Tagsort", "PreId",
            "Important", "Tosandbox", "Select", "WndName"]


def read_adventure_config(ic, meta, full=False):
    """读 Resadventureguide 全表（默认只做分组统计；full=True 返回每一行）。"""
    tis = locate(ic, meta, CFG_LISTIMP + CFG_ROW)
    ti_imp = tis.get("ResadventureguideListImp")
    ti_row = tis.get("Resadventureguide")
    if ti_imp is None or ti_row is None:
        return {"error": "配置表类型缺失"}
    a_imp = instance0(ic, ti_imp)
    if not a_imp:
        return {"error": "ResadventureguideListImp 无实例（配置表未加载？）"}
    fl_imp = field_map(ic, ti_imp)
    f = fl_imp.get("_dataList")
    list_obj = untag(u64(G.read_mem(ic.pid, a_imp, 0x40), f["offset"]))
    items, size, _ = il2cpp_list(ic, list_obj)
    if not size:
        return {"error": "_dataList 为空"}
    raw = G.read_mem(ic.pid, items + 0x20, size * 8)
    rows = [untag(struct.unpack_from("<Q", raw, i * 8)[0]) for i in range(len(raw) // 8)]

    fl = field_map(ic, ti_row)
    need = max([fl[c]["offset"] for c in CFG_COLS if c in fl and fl[c]["offset"] > 0] + [0x40])
    recs = []
    for r in rows:
        b = G.read_mem(ic.pid, r, need + 8)
        recs.append({c: read_field_value(ic, fl, b, c) for c in CFG_COLS})

    # 分组：Optional=0/1 × Tosandbox=0/1，正好对应界面上的
    #   沙盒必做 / 家园必做 / 推荐选做 三类（沙盒必做=Tosandbox=1&Optional=0）
    grp = collections.Counter((r.get("Tosandbox"), r.get("Optional")) for r in recs)
    label = collections.Counter(r.get("Label") for r in recs)
    out = {
        "table": "ProjectxResource.Resadventureguide",
        "row_count": len(recs),
        "group_by_(Tosandbox,Optional)": {"%s" % (k,): v for k, v in sorted(
            grp.items(), key=lambda kv: (kv[0][0] is None, kv[0][1] is None, kv[0]))},
        "label_histogram": {str(k): v for k, v in label.most_common()},
        "note": "这里只有『分母/目标』这一侧的静态配置；cur/user 侧分数在 Lua，读不到",
    }
    if full:
        out["rows"] = recs
    return out


# --------------------------------------------------- UI 实时进度（窗口打开时）
# 实测结论：界面上那行 `沙盒必做条目(2/5)` 是一个**已格式化好的 il2cpp System.String**
# （对象 = class(8) monitor(8) len(4) utf16…，len=11，正文 "沙盒必做条目(2/5)"）。
# 所以只要冒险指南窗口/全书页开着，直接把这些串从内存里捞出来解析就能拿到 cur/max。
# 关键：**不能**按 `len=3 + "2/5"` 去找 —— 长度是整个标签的长度。
GUIDE_LABELS = ("沙盒必做", "家园必做", "推荐选做", "提交升星材料", "提交家园升星材料",
                "繁荣度达到", "开启活跃宝箱", "材料", "冒险指南")


def _scan_regions(ic):
    """无名 anon 优先（游戏对象/UI 文本都在那），scudo 最后。"""
    out = []
    for s, e, perm, off, path in ic.maps:
        if "rw" not in perm or e - s < 0x10000:
            continue
        if "stack_and_tls" in path or "dalvik" in path or "jit" in path:
            continue
        out.append((s, e, path))
    out.sort(key=lambda r: (0 if r[2] == "" else 1, -(r[1] - r[0])))
    return out


def _parse_label_at(d, i):
    """i 指向 UTF-16 '(' 处；返回 (label, cur, max)。"""
    try:
        txt = d[i:i + 120].decode("utf-16-le", "replace")
    except Exception:
        return None
    m = re.match(r"\((\d{1,6})/(\d{1,6})\)", txt)
    if not m:
        return None
    j = i
    while j >= 2 and i - j < 64:
        try:
            c = d[j - 2:j].decode("utf-16-le")
        except Exception:
            break
        if not ("\u4e00" <= c <= "\u9fff"):
            break
        j -= 2
    return (d[j:i].decode("utf-16-le", "replace"), int(m.group(1)), int(m.group(2)))


def read_ui_labels(ic, budget_mb=320, max_labels=25):
    """扫 rw 区找 UTF-16 形如 `标签(cur/max)` 的串（窗口开着才有）。

    实测这些串在最大的无名 anon 区（约 143 MB）里，扫前 320 MB 足够；
    想更稳就调大 budget_mb（全量约 1.4 GB / 5 min）。
    """
    got = {}
    scanned = 0
    for s, e, path in _scan_regions(ic):
        npg = (e - s) // G.PAGE
        step = G.THROTTLE_CHUNK // G.PAGE
        for k in range(0, npg, step):
            n = min(step, npg - k)
            d = G.read_mem(ic.pid, s + k * G.PAGE, n * G.PAGE)
            if len(d) != n * G.PAGE:
                continue
            scanned += len(d)
            i = d.find(b"(\x00")
            while i >= 0:
                r = _parse_label_at(d, i)
                if r and len(r[0]) >= 2:
                    got.setdefault(r[0], (s + k * G.PAGE + i, r[1], r[2]))
                i = d.find(b"(\x00", i + 2)
            if len(got) >= max_labels or scanned > budget_mb * 1048576:
                break
        # 目标标签基本都在前几个区里，凑够 3 条就走，别为了凑数把 1.4 GB 扫完
        want_hit = sum(1 for k in got if any(w in k for w in GUIDE_LABELS))
        if want_hit >= 3 or len(got) >= max_labels or scanned > budget_mb * 1048576:
            break
    return {"scanned_mb": scanned // 1048576, "labels": got}


# ---------------------------------------------------------------------- main
# ------------------------------------------------------------------ Lua 侧
# 结构体偏移全部来自 libxlua.so 自带 DWARF（不是猜的）：
#   lua_State   size=0xD0  tt@0x08 top@0x10 l_G@0x18 ci@0x20 twups@0x50 base_ci@0x60
#   global_State size=0x538 frealloc@0x00 ud@0x08 totalbytes@0x10 GCdebt@0x18
#                 GCmemtrav@0x20 GCestimate@0x28 strt@0x30 l_registry@0x40 seed@0x50
#                 gcrunning@0x57 allgc@0x58 … twups@0xA8 panic@0xC0 mainthread@0xC8 …
#   TValue      size=0x10  value@0  tt@8(byte，低 4 位=类型，0x40=可回收)
#   Table       size=0x38  tt@8 flags@0x0A lsizenode@0x0B sizearray@0x0C(u32)
#                          array@0x10 node@0x18 lastfree@0x20 metatable@0x28 gclist@0x30
#   TString     size=0x18  tt@8 extra@0x0A shrlen@0x0B hash@0x0C u@0x10 正文@0x18
#   Node        40 字节    i_val(16) + i_key.tvk(16) + i_key.next(8)
LT = {0: "nil", 1: "bool", 3: "number", 4: "string", 5: "table",
      6: "function", 7: "userdata", 8: "thread"}


class LuaState(object):
    """从 XLua.LuaEnv.rawL 起，一路读到 _G，并能按名字展开 Lua 表。"""

    def __init__(self, ic, meta):
        ti = meta.type_index_of("LuaEnv", "XLua")
        if ti is None:
            raise RuntimeError("metadata 里没有 XLua.LuaEnv")
        ic.discover_classes([ti])
        if ti not in ic.classes:
            raise RuntimeError("找不到 XLua.LuaEnv 的 Il2CppClass")
        fl = {f["name"]: f for f in ic.fields(ti)}
        self.ic = ic
        inst = ic.instances_multi([ti], limit=1).get(ti) or []
        if not inst:
            raise RuntimeError("XLua.LuaEnv 无实例")
        self.env = inst[0]
        b = G.read_mem(ic.pid, self.env, 0x40)
        self.rawL = untag(u64(b, fl["rawL"]["offset"]))
        self.gtab = untag(u64(b, fl["_G"]["offset"]))
        d = G.read_mem(ic.pid, self.rawL, 0x700)
        self.Gs = untag(struct.unpack_from("<Q", d, 0x18)[0])   # l_G
        self.registry = untag(struct.unpack_from(
            "<Q", d, (self.Gs - self.rawL) + 0x40)[0])          # l_registry 表

    # -- 基础读 --
    def _t(self, addr):
        b = G.read_mem(self.ic.pid, addr, 0x38)
        if len(b) < 0x38:
            return None
        return dict(tt=b[8] & 0x0F,
                    sizearray=struct.unpack_from("<I", b, 12)[0],
                    array=untag(u64(b, 16)), node=untag(u64(b, 24)),
                    lastfree=untag(u64(b, 32)))

    def _tv(self, addr):
        b = G.read_mem(self.ic.pid, addr, 16)
        return (untag(u64(b, 0)), b[8] & 0x0F) if len(b) == 16 else (0, 0)

    def _ts(self, addr):
        b = G.read_mem(self.ic.pid, addr, 0x18 + 0x40)
        if len(b) < 0x28:
            return None
        if b[0x0B] == 0xFF:                     # 长字符串
            n = struct.unpack_from("<Q", b, 16)[0]
            if n > 300:
                return None
            return G.read_mem(self.ic.pid, addr + 0x18, n).decode("utf-8", "replace")
        return b[0x18:0x18 + b[0x0B]].decode("utf-8", "replace")

    def entries(self, addr, maxarray=2000, maxnode=4000):
        t = self._t(addr)
        out = []
        if not t:
            return out
        n = min(t["sizearray"], maxarray)
        if n and t["array"]:
            raw = G.read_mem(self.ic.pid, t["array"], n * 16)
            for i in range(len(raw) // 16):
                v = untag(struct.unpack_from("<Q", raw, i * 16)[0])
                tt = raw[i * 16 + 8] & 0x0F
                if tt:
                    out.append((i + 1, v, tt))
        if t["node"] and t["lastfree"] and t["lastfree"] > t["node"]:
            nn = min((t["lastfree"] - t["node"]) // 40, maxnode)
            raw = G.read_mem(self.ic.pid, t["node"], nn * 40)
            for i in range(len(raw) // 40):
                o = i * 40
                kt = raw[o + 24] & 0x0F
                if not kt:
                    continue
                kv = untag(struct.unpack_from("<Q", raw, o + 16)[0])
                vv = untag(struct.unpack_from("<Q", raw, o)[0])
                vt = raw[o + 8] & 0x0F
                if kt == 4:
                    k = self._ts(kv)
                elif kt == 3:
                    k = struct.unpack_from("<d", raw, o + 16)[0]
                else:
                    k = "(%s %#x)" % (LT.get(kt, "?"), kv)
                out.append((k, vv, vt))
        return out

    def global_table(self):
        """registry[LUA_RIDX_GLOBALS=2] == _G。"""
        reg = self._t(self.registry)
        v, tt = self._tv(reg["array"] + 16)
        return v if tt == 5 else self.gtab

    def get(self, gaddr, name):
        for k, v, tt in self.entries(gaddr):
            if k == name:
                return v, tt
        return None, None


def dump_lua(st, name=None):
    """打印 Lua 侧：_G 里的键；给了 name 就展开该表。"""
    try:
        lu = LuaState(st["ic"], st["meta"])
    except RuntimeError as e:
        return {"error": str(e)}
    g = lu.global_table()
    out = {"luaenv": hex(lu.env), "rawL": hex(lu.rawL), "l_G": hex(lu.Gs),
           "registry": hex(lu.registry), "_G": hex(g)}
    ent = lu.entries(g)
    out["num_globals"] = len(ent)
    out["globals"] = sorted(k for k, _, _ in ent if isinstance(k, str))
    if name:
        v, tt = lu.get(g, name)
        if tt != 5:
            out["expand"] = {"name": name, "found": bool(tt), "type": LT.get(tt)}
        else:
            out["expand"] = {"name": name, "addr": hex(v),
                             "entries": [(str(k), LT.get(t, t), vv if t != 5 else hex(vv))
                                         for k, vv, t in lu.entries(v)]}
    return out


def main():
    ap = argparse.ArgumentParser(description="读取冒险指南相关客户端状态")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--config", action="store_true", help="额外 dump 配置全表")
    ap.add_argument("--ui", action="store_true",
                    help="扫内存里已格式化的 UI 文本 `标签(cur/max)`（需窗口开着）")
    ap.add_argument("--ui-all", action="store_true", help="--ui 时不过滤，列出全部标签")
    ap.add_argument("--lua", action="store_true", help="读 Lua 侧（lua_State → _G）")
    ap.add_argument("--lua-table", metavar="NAME", help="展开 _G[NAME] 这个 Lua 表")
    ap.add_argument("--pid", type=int)
    ap.add_argument("--metadata", default=META)
    a = ap.parse_args()

    pid = a.pid or G.find_pid()
    if not pid:
        raise SystemExit("找不到 %s 的 Unity 进程" % G.PKG)
    meta = G.Metadata(a.metadata)
    ic = G.Il2Cpp(pid, meta)

    st = {"pid": pid, "ic": ic, "meta": meta}
    st.update(read_client_save(ic, meta))
    st["adventure_guide_config"] = read_adventure_config(ic, meta, full=a.config)

    ui = None
    if a.ui or a.ui_all:
        ui = read_ui_labels(ic)
        if not a.ui_all:
            ui["labels"] = {k: v for k, v in ui["labels"].items()
                            if any(w in k for w in GUIDE_LABELS)}
        st["ui_labels"] = {k: {"addr": hex(v[0]), "cur": v[1], "max": v[2]}
                           for k, v in ui["labels"].items()}
        st["ui_scanned_mb"] = ui["scanned_mb"]
        # 写一份低频缓存，供决策层直接读（扫描很慢，不能每 tick 做）
        try:
            import time as _t
            _cache = {k: {"cur": v[1], "max": v[2]} for k, v in ui["labels"].items()}
            _p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "config", "guide_progress.json")
            json.dump({"ts": _t.time(), "labels": _cache}, open(_p, "w"),
                      ensure_ascii=False, indent=2)
        except Exception:
            pass

    if a.lua or a.lua_table:
        st["lua"] = dump_lua(st, a.lua_table)

    for k in ("ic", "meta"):
        st.pop(k, None)
    if a.json:
        print(json.dumps(st, ensure_ascii=False, indent=2, default=str))
        return

    print("pid=%d" % pid)
    if ui is not None:
        print("\n[0] UI 实时进度（扫了 %d MB；窗口开着才读得到）" % ui["scanned_mb"])
        if not st.get("ui_labels"):
            print("  未找到 —— 冒险指南窗口没开？")
        for lbl, v in sorted(st.get("ui_labels", {}).items(),
                             key=lambda kv: -kv[1]["cur"]):
            mark = "*" if any(w in lbl for w in ("沙盒必做", "家园必做", "推荐选做",
                                                 "提交升星材料", "繁荣度达到", "开启活跃宝箱")) else " "
            print("   %s %-16s (%d/%d)   @%s" % (mark, lbl, v["cur"], v["max"], v["addr"]))
    print("\n[1] 客户端存档层（Clientsave protobuf，可读）")
    gns = st.get("guide_node_schedule")
    if gns:
        ids = gns["guide_ids"]
        print("  GuideNodeSchedule @%s  %d 条" % (gns["addr"], len(ids)))
        print("    guide_ids =", ids)
    gwr = st.get("guide_window_record")
    if gwr:
        print("  GuideWindowRecord  @%s  %d 条 -> %s" % (gwr["addr"], len(gwr["guide_ids"]), gwr["guide_ids"]))
    pi = st.get("prosperity_info")
    if pi:
        print("  ProsperityInfo     @%s  broadcast=%s" % (pi["addr"], pi.get("broadcast")))

    cfg = st.get("adventure_guide_config") or {}
    print("\n[2] 冒险指南配置表 %s" % cfg.get("table"))
    if "error" in cfg:
        print("  !!", cfg["error"])
    else:
        print("  行数 %d" % cfg["row_count"])
        print("  按 (Tosandbox,Optional) 分组：")
        for k, v in cfg["group_by_(Tosandbox,Optional)"].items():
            print("    %-12s %d" % (k, v))
        print("  Label 直方图：", cfg["label_histogram"])
        if a.config and cfg.get("rows"):
            print("\n  ---- 全表 ----")
            for r in cfg["rows"]:
                print("   Id=%-4s Label=%-2s Opt=%s Sandbox=%-5s Tosandbox=%s Ach=%-6s Tag=%-2s Pre=%-4s Pct=%s"
                      % (r["Id"], r["Label"], r["Optional"], r["GuideidSandbox"],
                         r["Tosandbox"], r["AchievementId"], r["Tag"], r["PreId"], r["Percent"]))

    lu = st.get("lua")
    if lu:
        print("\n[3] Lua 5.3.5 侧（XLua，界面/业务逻辑）")
        if "error" in lu:
            print("  !!", lu["error"])
        else:
            print("  LuaEnv=%s rawL=%s l_G=%s registry=%s _G=%s"
                  % (lu["luaenv"], lu["rawL"], lu["l_G"], lu["registry"], lu["_G"]))
            print("  _G 共 %d 个键" % lu["num_globals"])
            names = lu["globals"]
            hit = [n for n in names if any(w in n.lower() for w in
                                          ("guide", "adventure", "prosper", "achiev", "prestige"))]
            print("  指南/成就相关:", hit)
            if "expand" in lu:
                print("  展开 %s:" % lu["expand"]["name"], lu["expand"].get("entries"))

    print("\n[4] 界面分数（沙盒必做 2/5、繁荣度达到 1000/3000 …）")
    print("    ✗ il2cpp 侧不存在：无 manager / 无字段，AchieveInfo 实例是对象池（全 0）")
    print("    → 该分数在 Lua 5.3.5（libxlua.so）里，见 notes/13d §4/§5")


if __name__ == "__main__":
    main()
