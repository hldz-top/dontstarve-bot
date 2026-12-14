#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从运行中的 com.tencent.dontstarve 进程读 il2cpp 游戏状态（只读内存，不注入/hook/写）。

⚠️ 重要：ACE(libtersprt) 会因**高频大块读 /proc/<pid>/mem** 把游戏杀掉。
   实测：4MB 块全速连读 2.5 分钟 → 进程 `has died: fg TOP`（无 SIGSEGV，主动退出）；
   改成 2MB 块 + 30ms 间隔（约 8.5MB/s）→ 扫 900MB 游戏存活。
   本脚本所有扫描默认走这个节流参数（THROTTLE_*），别随手调大。

原理（全部实测验证，见 notes/13a）
--------------------------------
1. /proc/<pid>/maps 找 libil2cpp.so 的 r-xp(file off 0) 起点 = load base B，
   以及 global-metadata.dat 的映射起点 META（metadata 按文件原样映射，无搬移）
2. 扫 rw(scudo) 区，找指向 metadata TypeDefinition 表（[META+0xea4cd8, +0x160ba0)）
   的 8 字节指针 —— 即 Il2CppClass.typeMetadataHandle(+0x68)。
3. Il2CppClass 布局（arm64/v24/本 build）：
     0x00 image   0x08 gc_desc  0x10 name   0x18 namespaze
     0x20 byval_arg(16) 0x30 this_arg(16)
     0x40 element_class 0x48 castClass 0x50 declaringType 0x58 parent
     0x60 generic_class 0x68 typeMetadataHandle 0x70 interopData
     0x78 klass(self)   0x80 fields   0xb8 static_fields
4. FieldInfo(32B)：+0 name, +8 type, +0x10 parent, +0x18 offset(i32), +0x1c token
   （实例字段的 offset 相对对象起始，已含 16B 对象头；静态字段的 offset 相对 static_fields）
5. 对象起始判定：obj+0 == class 指针 且 **obj+8(monitor) == 0**
   （不判 monitor 会混进大量「类型表里存 class 指针」的假阳性）
6. 指针带 TBI top-byte tag，比较前 `& 0x00ffffffffffffff`

已实测的读取路径（2026-11-30，画面 HP140/饥饿160/理智140/区域一区 对得上）
    UnitManager(static 类外的实例) .<Self>@64 ──► PlayerSelf
        ├─ beforeHealth@792 / beforeHunger@796 / beforeSanity@800
        └─ netPosSyncCompoment@752 ──► NetPosSyncCompoment
                                        └─ lastSyncPos@88  = 世界坐标 Vector3
    ZoneInfo.zoneid@16 / zonename@24

用法
    python3 gamestate.py            # 打印状态
    python3 gamestate.py --json
    python3 gamestate.py --classes  # 列目标类字段偏移
    python3 gamestate.py --pid N
"""
import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time

# adb 解析顺序：ADB 环境变量 → PATH 里的 adb（Windows 即 adb.exe）→ macOS Homebrew 兜底。
ADB = (
    os.environ.get("ADB")
    or shutil.which("adb")
    or "/opt/homebrew/share/android-commandlinetools/platform-tools/adb"
)
DEVICE = os.environ.get("ADB_SERIAL", "emulator-5554")
PKG = "com.tencent.dontstarve"
HERE = os.path.dirname(os.path.abspath(__file__))
METADATA = os.environ.get("DS_METADATA", os.path.join(HERE, "..", "il2cpp", "global-metadata.dat"))

TAG_MASK = 0x00FFFFFFFFFFFFFF
PAGE = 4096

# --- 节流参数（别调大：ACE 会杀进程） ---
THROTTLE_CHUNK = 2048 * 1024      # 每次 dd 读 2MB
THROTTLE_SLEEP = 0.03             # 每次之间 30ms
SCAN_BUDGET_MB = 1000             # 单次扫描上限

# Il2CppClass 字段偏移
OFF_FIELDS = 0x80
OFF_STATIC_FIELDS = 0xB8
OFF_TYPEMETA = 0x68

# 已验证的状态路径
P_SELF = 64                       # UnitManager.<Self>k__BackingField
P_NETPOS = 752                    # PlayerSelf.netPosSyncCompoment
F_HP, F_HUNGER, F_SANITY = 792, 796, 800   # PlayerSelf.beforeHealth/Hunger/Sanity
F_LASTSYNC = 88                   # NetPosSyncCompoment.lastSyncPos


def untag(p):
    return p & TAG_MASK


def _is_not_klass_block(buf):
    """分配器/类型缓存里的 `~klass` 假块，不是真对象。

    冷启动扫早期匿名段（实测 0x71f0000000 的 4MB 块）会命中：
      +0  == klass 指针，+8(monitor) == 0，+48 == ~klass（klass 按位取反）。
    它满足 `+0==class and +8==0` 的对象起始判定，但 +P_SELF 是脏值/0；
    真对象的 +48 是 castClass/declaringType 一类指针，不会恰好等于 ~klass。
    """
    if len(buf) < 56:
        return False
    return u64(buf, 48) == ((~u64(buf, 0)) & 0xFFFFFFFFFFFFFFFF)


def adb(*args, binary=False):
    r = subprocess.run([ADB, "-s", DEVICE] + list(args), capture_output=True)
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def dev_sh(script, binary=False):
    return adb("exec-out", "su", "0", "sh", "-c", script, binary=binary)


def find_pid():
    """返回真正加载了 libil2cpp 的那个 pid（本机还有 :xg_vip_service 进程）。"""
    for p in adb("shell", "pidof " + PKG).split():
        n = dev_sh("grep -c 'libil2cpp.so' /proc/%s/maps 2>/dev/null" % p).strip()
        if n.isdigit() and int(n) > 0:
            return int(p)
    return None


def read_mem(pid, addr, size, retries=4, throttle=True):
    if size <= 0:
        return b""
    page = (addr // PAGE) * PAGE
    lead = addr - page
    npages = (lead + size + PAGE - 1) // PAGE
    for _ in range(retries):
        d = dev_sh("dd if=/proc/%d/mem bs=%d skip=%d count=%d 2>/dev/null"
                   % (pid, PAGE, page // PAGE, npages), binary=True)
        if len(d) == npages * PAGE:
            if throttle:
                time.sleep(THROTTLE_SLEEP)
            return d[lead:lead + size]
        time.sleep(0.15)
    return b""


class PageCache(object):
    def __init__(self, pid, limit=4000):
        self.pid, self.limit, self.d = pid, limit, {}

    def read(self, addr, size):
        page = (addr // PAGE) * PAGE
        d = self.d.get(page)
        if d is None or len(d) < PAGE:
            d = read_mem(self.pid, page, PAGE)
            if len(self.d) > self.limit:
                self.d.clear()
            self.d[page] = d
        off = addr - page
        if off + size <= len(d):
            return d[off:off + size]
        return read_mem(self.pid, addr, size)


class Metadata(object):
    """il2cpp global-metadata v24 最小读取器（只要名字 + 段偏移 + field_count）。"""

    NAMES = ['stringLiteral', 'stringLiteralData', 'string', 'events', 'properties',
             'methods', 'parameterDefaultValues', 'fieldDefaultValues',
             'fieldAndParameterDefaultValueData', 'fieldMarshaledSizes', 'parameters',
             'fields', 'genericParameters', 'genericParameterConstraints',
             'genericContainers', 'nestedTypes', 'interfaces', 'vtableMethods',
             'interfaceOffsets', 'typeDefinitions', 'images', 'assemblies', 'fieldRefs',
             'referencedAssemblies', 'attributesInfo', 'attributeTypes',
             'unresolvedVirtualCallParameterTypes',
             'unresolvedVirtualCallParameterRanges', 'windowsRuntimeTypeNames',
             'exportedTypeDefinitions']
    TD_SIZE = 92

    def __init__(self, path):
        with open(path, "rb") as f:
            self.d = f.read()
        if self.d[:4] != b"\xaf\x1b\xb1\xfa":
            raise SystemExit("not il2cpp metadata: " + path)
        self.version = struct.unpack_from("<i", self.d, 4)[0]
        self.sec = {}
        pos = 8
        for name in self.NAMES:
            off, size = struct.unpack_from("<ii", self.d, pos)
            if off < 0 or size < 0:
                break
            self.sec[name] = (off, size)
            pos += 8
        self.td_off = self.sec["typeDefinitions"][0]
        self._n2i = None

    def cstr(self, fileoff):
        if fileoff < 0 or fileoff >= len(self.d):
            return None
        e = self.d.find(b"\0", fileoff)
        return self.d[fileoff:e].decode("utf-8", "replace") if e >= 0 else None

    def name_at(self, ptr, meta_base):
        return self.cstr(untag(ptr) - meta_base)

    def type_count(self):
        return self.sec["typeDefinitions"][1] // self.TD_SIZE

    def field_count(self, ti):
        o = self.td_off + ti * self.TD_SIZE + 72
        return struct.unpack_from("<h", self.d, o)[0] if o + 2 <= len(self.d) else 0

    def td_name(self, ti):
        o = self.td_off + ti * self.TD_SIZE
        n = self.cstr_at(struct.unpack_from("<i", self.d, o)[0])
        s = self.cstr_at(struct.unpack_from("<i", self.d, o + 4)[0])
        return n or "", s or ""

    def cstr_at(self, idx):
        """nameIndex/namespaceIndex 是 'string' section 的**字节偏移**。"""
        if idx < 0:
            return ""
        q = self.sec["string"][0] + idx
        if q < 0 or q >= len(self.d):
            return ""
        e = self.d.find(b"\0", q)
        return self.d[q:e].decode("utf-8", "replace")

    def field_names(self, ti):
        """纯元数据读字段名（不需要内存里的类实例）。

        FieldDefinition = 12 字节（nameIndex/typeIndex/token），
        TypeDefinition 里字段起始是 ints[9]（偏移 36），field_count 在偏移 72。
        校验过：PlayerSelf 能读出 beforeHealth/SelectorTarget。
        """
        o = self.td_off + ti * self.TD_SIZE
        if o + self.TD_SIZE > len(self.d):
            return []
        n = self.field_count(ti)
        start = struct.unpack_from("<i", self.d, o + 36)[0]
        fld_off, fld_size = self.sec["fields"]
        total = fld_size // 12
        if n <= 0 or not (0 <= start < total):
            return []
        out = []
        for j in range(n):
            q = fld_off + (start + j) * 12
            if q + 12 > len(self.d):
                break
            ni, ty, tok = struct.unpack_from("<3i", self.d, q)
            out.append({"name": self.cstr_at(ni), "typeIndex": ty, "token": tok})
        return out

    def field_type_name(self, type_index):
        """字段类型 -> 可读类型名（类索引走 td_name，基础类型走内置表）。"""
        if type_index is None or type_index < 0:
            return "?"
        if type_index < self.type_count():
            n, s = self.td_name(type_index)
            if n:
                return (s + "." + n) if s else n
        return "type#%d" % type_index

    def type_index_of(self, name, namespace=None):
        if self._n2i is None:
            self._n2i = {}
            for i in range(self.type_count()):
                n, s = self.td_name(i)
                self._n2i.setdefault((s, n), i)
        return self._n2i.get((namespace or "", name))


class Il2Cpp(object):
    def __init__(self, pid, meta):
        self.pid, self.meta = pid, meta
        self.maps = self._maps()
        self.base = self._find_lib()
        self.meta_base = self._find_metadata()
        self.td_lo = self.meta_base + self.meta.td_off
        self.td_hi = self.td_lo + self.meta.sec["typeDefinitions"][1]
        self.pc = PageCache(pid)
        self.classes = {}
        self._by_name = {}
        self._tname = {}

    def _maps(self):
        out = []
        for line in dev_sh("cat /proc/%d/maps" % self.pid).splitlines():
            m = re.match(r"^([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+(\S+)\s+\S+\s+\S+\s*(.*)$", line.strip())
            if m:
                out.append((int(m.group(1), 16), int(m.group(2), 16),
                            m.group(3), int(m.group(4), 16), m.group(5)))
        return out

    def _find_lib(self):
        c = [r for r in self.maps if r[4].endswith("/libil2cpp.so") and "r-x" in r[2]]
        if not c:
            raise SystemExit("libil2cpp.so 未映射（游戏未完全启动？）")
        s, e, perm, off, path = max(c, key=lambda r: r[1] - r[0])
        return s - off

    def _find_metadata(self):
        c = [r for r in self.maps if r[4].endswith("/global-metadata.dat")]
        if not c:
            raise SystemExit("global-metadata.dat 未映射")
        return min(r[0] for r in c)

    def _regions(self, kind="class"):
        out = []
        for s, e, perm, off, path in self.maps:
            if "rw" not in perm or e - s < 0x10000:
                continue
            if "stack_and_tls" in path or "dalvik" in path or "jit" in path:
                continue
            out.append((s, e, path))
        # 实测（本游戏，见 notes/13a）：
        #   * 全部 Il2CppClass 落在同一个 ~6.5MB 的 scudo chunk —— 类 arena 在 4~16MB 这一档
        #   * 游戏对象（UnitManager / ZoneInfo / …）在最大的无名 anon 区（~143MB）
        #   * scudo 总量可达 8GB+，按"类别优先"或"纯大小"排序都会把预算耗光却扫不到类
        MB = 1048576
        if kind == "class":
            out.sort(key=lambda r: (0 if 4 * MB <= r[1] - r[0] <= 16 * MB else 1,
                                    -(r[1] - r[0])))
        else:
            # 对象在无名 anon 堆；scudo 里是类型表（会把 class 指针当噪声命中）
            out.sort(key=lambda r: (0 if r[2] == "" else 1, -(r[1] - r[0])))
        return out

    def _scan(self, needles, budget_mb=SCAN_BUDGET_MB, regions=None, kind="class"):
        """节流扫描；needles: {8字节值: 键}，命中即记地址。"""
        got = {}
        scanned = 0
        budget = budget_mb * 1048576
        for s, e, path in (regions if regions is not None else self._regions(kind)):
            npg = (e - s) // PAGE
            step = THROTTLE_CHUNK // PAGE
            for k in range(0, npg, step):
                n = min(step, npg - k)
                d = read_mem(self.pid, s + k * PAGE, n * PAGE)
                if len(d) != n * PAGE:
                    continue
                scanned += len(d)
                base = s + k * PAGE
                for i in range(0, len(d) - 8, 8):
                    v = struct.unpack_from("<Q", d, i)[0]
                    key = needles.get(v)
                    if key is not None and key not in got:
                        got[key] = base + i
                if len(got) == len(needles) or scanned >= budget:
                    break
            if len(got) == len(needles) or scanned >= budget:
                break
        return got, scanned

    def discover_classes(self, type_indices):
        """按 TypeDefinition 地址定位 Il2CppClass（唯一值锚点）。"""
        need = {self.td_lo + ti * self.meta.TD_SIZE: ti for ti in type_indices}
        got, scanned = self._scan(need)
        for ti, slot in got.items():
            self._register(ti, untag(slot) - OFF_TYPEMETA)
        return self.classes

    def _register(self, ti, cls):
        d = self.pc.read(cls + 0x10, 16)
        if len(d) < 16:
            return
        nm = self.meta.name_at(struct.unpack_from("<Q", d, 0)[0], self.meta_base)
        ns = self.meta.name_at(struct.unpack_from("<Q", d, 8)[0], self.meta_base)
        self.classes[ti] = (cls, nm or "", ns or "")
        self._by_name[(ns or "", nm or "")] = ti

    def find_class(self, name, namespace=None):
        ti = self.meta.type_index_of(name, namespace)
        if ti is None:
            return None
        if ti not in self.classes:
            self.discover_classes([ti])
        return ti if ti in self.classes else None

    def fields(self, ti):
        n = self.meta.field_count(ti)
        if n <= 0:
            return []
        cls = self.classes[ti][0]
        d = self.pc.read(cls + OFF_FIELDS, 8)
        fp = untag(struct.unpack_from("<Q", d, 0)[0]) if len(d) >= 8 else 0
        if not fp:
            return []
        r = self.pc.read(fp, 32 * n)
        out = []
        for k in range(n):
            o = k * 32
            if o + 32 > len(r):
                break
            out.append({
                "name": self.meta.name_at(struct.unpack_from("<Q", r, o)[0], self.meta_base),
                "type_ptr": untag(struct.unpack_from("<Q", r, o + 8)[0]),
                "offset": struct.unpack_from("<i", r, o + 24)[0],
                "token": struct.unpack_from("<i", r, o + 28)[0],
            })
        return out

    PRIM = {1: "void", 2: "bool", 3: "char", 4: "sbyte", 5: "byte", 6: "short",
            7: "ushort", 8: "int", 9: "uint", 10: "long", 11: "ulong", 12: "float",
            13: "double", 14: "string", 24: "IntPtr", 25: "UIntPtr", 28: "object"}

    def tname(self, tp, depth=0):
        if not tp or depth > 4:
            return "?"
        if tp in self._tname:
            return self._tname[tp]
        r = self.pc.read(tp, 16)
        if len(r) < 16:
            return "?"
        data = struct.unpack_from("<Q", r, 0)[0]
        kind = (struct.unpack_from("<I", r, 8)[0] >> 16) & 0xFF
        if kind in self.PRIM:
            out = self.PRIM[kind]
        elif kind in (17, 18):
            n, s = self.meta.td_name(data)
            out = (s + "." + n) if s else n
        elif kind == 29:
            out = self.tname(data, depth + 1) + "[]"
        elif kind == 15:
            out = self.tname(data, depth + 1) + "*"
        elif kind == 21:
            out = "generic"
        elif kind in (19, 31):
            out = "T"
        else:
            out = "k%d" % kind
        self._tname[tp] = out
        return out

    def static_fields(self, ti):
        cls = self.classes[ti][0]
        d = self.pc.read(cls + OFF_STATIC_FIELDS, 8)
        return untag(struct.unpack_from("<Q", d, 0)[0]) if len(d) >= 8 else 0

    def instances_multi(self, tis, limit=64, budget_mb=SCAN_BUDGET_MB):
        """一次扫描找多个类的真实例：obj+0==class 且 obj+8(monitor)==0。

        注意：**不能**"命中即停" —— scudo 里的类型表也会存 class 指针，
        必须逐个校验 monitor==0，且只有当每个类都拿到真实例才提前结束。
        """
        want = {}
        for ti in tis:
            if ti in self.classes:
                c = self.classes[ti][0]
                want[c] = ti
                want[c | 0xb400000000000000] = ti
        out = {ti: [] for ti in tis}
        if not want:
            return out
        need = set(out)
        scanned = 0
        budget = budget_mb * 1048576
        for s, e, path in self._regions("object"):
            npg = (e - s) // PAGE
            step = THROTTLE_CHUNK // PAGE
            for k in range(0, npg, step):
                n = min(step, npg - k)
                d = read_mem(self.pid, s + k * PAGE, n * PAGE)
                if len(d) != n * PAGE:
                    continue
                scanned += len(d)
                base = s + k * PAGE
                for i in range(0, len(d) - 8, 8):
                    ti = want.get(struct.unpack_from("<Q", d, i)[0])
                    if ti is None or len(out[ti]) >= limit:
                        continue
                    a = base + i
                    # 读 56 字节：+48 用来识别分配器/类型缓存的 ~klass 假块
                    b = read_mem(self.pid, a, 56)
                    if len(b) < 16 or _is_not_klass_block(b):
                        continue
                    if untag(struct.unpack_from("<Q", b, 0)[0]) \
                            == self.classes[ti][0] and struct.unpack_from("<Q", b, 8)[0] == 0:
                        out[ti].append(a)
                if all(out[t] for t in need):
                    return out
                if scanned >= budget:
                    return out
        return out

    def instances(self, ti, limit=64):
        """返回 obj+0==class 且 obj+8==0(monitor) 的对象地址。"""
        if ti not in self.classes:
            return []
        cls = self.classes[ti][0]
        needles = {cls: 0, cls | 0xb400000000000000: 0}
        got, _ = self._scan(needles, kind="object")
        out = []
        for _ti, slot in got.items():
            a = untag(slot)
            b = read_mem(self.pid, a, 56)
            if len(b) < 16 or _is_not_klass_block(b):
                continue
            if untag(struct.unpack_from("<Q", b, 0)[0]) == cls \
                    and struct.unpack_from("<Q", b, 8)[0] == 0:
                out.append(a)
                if len(out) >= limit:
                    break
        return out


# ------------------------------------------------------------------ value codecs
def u64(b, o):
    return struct.unpack_from("<Q", b, o)[0] if o + 8 <= len(b) else 0


def i32(b, o):
    return struct.unpack_from("<i", b, o)[0] if o + 4 <= len(b) else None


def f32(b, o):
    return round(struct.unpack_from("<f", b, o)[0], 3) if o + 4 <= len(b) else None


def v3(b, o):
    if o + 12 > len(b):
        return None
    return [round(x, 3) for x in struct.unpack_from("<3f", b, o)]


def il2cpp_string(ic, ptr):
    ptr = untag(ptr)
    if ptr < 0x1000:
        return None
    d = ic.pc.read(ptr, 24)
    if len(d) < 24:
        return None
    n = struct.unpack_from("<i", d, 16)[0]
    if n <= 0 or n > 200:
        return None
    r = ic.pc.read(ptr + 20, n * 2)
    return r.decode("utf-16-le", "replace") if len(r) >= n * 2 else None


def obj_at(ic, addr):
    return read_mem(ic.pid, addr, 0x400)


# ---------------------------------------------------------------------- report
def read_state(ic):
    st = {}
    ti_um = ic.meta.type_index_of("UnitManager")
    ti_zone = ic.meta.type_index_of("ZoneInfo")
    ic.discover_classes([t for t in (ti_um, ti_zone) if t is not None])
    inst_map = ic.instances_multi([t for t in (ti_um, ti_zone) if t in ic.classes])
    ti = ti_um
    if ti is not None and ti in ic.classes:
        insts = inst_map.get(ti, [])
        st["unit_manager_instances"] = len(insts)
        if insts:
            # 冷启动可能先命中过假块；这里再按 <Self> 指针挑第一个真 UnitManager，
            # 全都挑不出来才退回 insts[0]。
            um_addr = insts[0]
            for a in insts:
                b = read_mem(ic.pid, a, P_SELF + 8)
                if len(b) >= P_SELF + 8 and untag(u64(b, P_SELF)) > 0x1000:
                    um_addr = a
                    break
            um = obj_at(ic, um_addr)
            st["user_obj_id"] = i32(um, 84)
            st["current_unit_id"] = i32(um, 104)
            st["unit_manager_addr"] = hex(um_addr)
            # 静态字段（class+0xb8）
            sf = ic.static_fields(ti)
            if sf:
                sb = read_mem(ic.pid, sf, 0x40)
                st["local_start_unit_id"] = i32(sb, 0)
                st["create_all_count"] = i32(sb, 4)
                st["destroy_count"] = i32(sb, 8)
            # <Self> -> PlayerSelf
            self_obj = untag(u64(um, P_SELF))
            if self_obj > 0x1000:
                st["player_self_addr"] = hex(self_obj)
                ps = obj_at(ic, self_obj)
                st["health"] = i32(ps, F_HP)
                st["hunger"] = i32(ps, F_HUNGER)
                st["sanity"] = i32(ps, F_SANITY)
                # netPosSyncCompoment -> lastSyncPos
                npc = untag(u64(ps, P_NETPOS))
                if npc > 0x1000:
                    nb = read_mem(ic.pid, npc, 0x80)
                    st["position"] = v3(nb, F_LASTSYNC)
                    st["netpos_addr"] = hex(npc)
    ti = ti_zone
    if ti is not None and ti in ic.classes:
        for a in inst_map.get(ti, []):
            b = read_mem(ic.pid, a, 0x40)
            if len(b) < 0x40:
                continue
            nm = il2cpp_string(ic, u64(b, 24))
            if nm:
                st["zone_id"] = i32(b, 16)
                st["zone_name"] = nm
                st["zone_addr"] = hex(a)
                break
    return st


SPECS = [("UnitManager", None), ("PlayerSelf", None), ("NetPosSyncCompoment", None),
         ("ZoneInfo", None), ("CullingPlayerData", None), ("SimpleRoleInfo_Temp", None),
         ("UnitData", None), ("BeginnerGuideLevelManager", None)]


def _type_index(meta, name):
    """按类名找 type index。空命名空间优先，对不上再按短名扫一遍。不改 type_index_of 签名。"""
    ti = meta.type_index_of(name)
    if ti is not None:
        return ti
    if meta._n2i is None:
        meta.type_index_of(name)
    for (ns, n), i in (meta._n2i or {}).items():
        if n == name:
            return i
    return None


def _list_summary(pid, list_ptr, item_limit=8):
    """Il2Cpp List<T> 头：+0x10 _items，+0x18 _size。只读，短了就停。"""
    list_ptr = untag(list_ptr or 0)
    if list_ptr <= 0x1000:
        return {"ptr": None, "size": None, "plausible": False}
    b = read_mem(pid, list_ptr, 0x20)
    if len(b) < 0x1C:
        return {"ptr": hex(list_ptr), "size": None, "plausible": False, "reason": "list 头太短"}
    items = untag(u64(b, 0x10))
    size = i32(b, 0x18)
    summary = {
        "ptr": hex(list_ptr),
        "items": hex(items) if items else None,
        "size": size,
        "version": i32(b, 0x1C),
        "plausible": bool(items > 0x1000 and size is not None and 0 <= size <= 500),
    }
    if summary["plausible"]:
        ab = read_mem(pid, items, 0x20)
        if len(ab) >= 0x1C:
            summary["array_max"] = i32(ab, 0x18)
            n = min(int(size), item_limit)
            if n > 0:
                eb = read_mem(pid, items, 0x20 + n * 8)
                ptrs = []
                for i in range(n):
                    p = untag(u64(eb, 0x20 + i * 8))
                    if p > 0x1000:
                        ptrs.append(hex(p))
                summary["elem_ptrs"] = ptrs
    return summary


def probe_bag(pid=None, budget_mb=400):
    """只读探针：CInventory / PlayerSelfBagManager 实例与 List 布局摘要。

    走现有节流扫描（THROTTLE_CHUNK / THROTTLE_SLEEP），不写游戏内存。
    任何异常都收成 {"ok": False, "reason": ...}，不抛给 CLI。
    登录进世界后再跑一次；不要放进主循环。
    """
    try:
        pid = pid or find_pid()
        if not pid:
            return {"ok": False, "reason": "找不到游戏进程（登录进世界后再探）"}
        meta = Metadata(METADATA)
        ic = Il2Cpp(pid, meta)
        names = ("CInventory", "EmptyInventory", "PlayerSelfBagManager")
        idx = {n: _type_index(meta, n) for n in names}
        ic.discover_classes([t for t in idx.values() if t is not None])
        tis = [t for t in idx.values() if t is not None]
        inst = ic.instances_multi(tis, limit=8, budget_mb=budget_mb) if tis else {}
        inventories = []
        ti = idx.get("CInventory")
        for addr in (inst.get(ti) or [])[:4]:
            b = read_mem(pid, addr, 0x30)
            inventories.append({
                "addr": hex(addr),
                "owner": i32(b, 24) if len(b) >= 28 else None,
                "type": i32(b, 28) if len(b) >= 32 else None,
                "unlock_size": i32(b, 32) if len(b) >= 36 else None,
                "itemLst": _list_summary(pid, u64(b, 16) if len(b) >= 24 else 0),
            })
        bags = []
        ti = idx.get("PlayerSelfBagManager")
        for addr in (inst.get(ti) or [])[:2]:
            b = read_mem(pid, addr, 0x40)
            bags.append({
                "addr": hex(addr),
                "itemParer": hex(untag(u64(b, 16))) if len(b) >= 24 else None,
                "equipPool": hex(untag(u64(b, 24))) if len(b) >= 32 else None,
                "equipDic": hex(untag(u64(b, 32))) if len(b) >= 40 else None,
                "tempPool": hex(untag(u64(b, 40))) if len(b) >= 48 else None,
            })
        return {
            "ok": True,
            "pid": pid,
            "classes_found": {n: bool(t is not None and t in ic.classes) for n, t in idx.items()},
            "cinventory": inventories,
            "bag_manager": bags,
            "note": ("只读摘要，没写游戏内存。确认哪条 CInventory 是玩家背包后，"
                     "把地址写进 config/state_addrs.json 的 inventory_addr，快读才会尝试解物品；"
                     "解不出时快读保持 inventory=null，不会用 {} 冒充空背包。"),
        }
    except Exception as e:
        return {"ok": False, "reason": "%s: %s" % (type(e).__name__, e)[:300]}


def probe_nearby(pid=None, budget_mb=400, limit=12):
    """只读探针：UnitManager / StaticUnit 附近实体与坐标。节流、异常安全。"""
    try:
        pid = pid or find_pid()
        if not pid:
            return {"ok": False, "reason": "找不到游戏进程（登录进世界后再探）"}
        meta = Metadata(METADATA)
        ic = Il2Cpp(pid, meta)
        names = ("UnitManager", "StaticUnit", "StaticUnitInfo")
        idx = {n: _type_index(meta, n) for n in names}
        ic.discover_classes([t for t in idx.values() if t is not None])
        tis = [t for t in idx.values() if t is not None]
        inst = ic.instances_multi(tis, limit=limit, budget_mb=budget_mb) if tis else {}
        player = None
        um_rows = []
        ti = idx.get("UnitManager")
        for addr in (inst.get(ti) or [])[:2]:
            b = read_mem(pid, addr, 0x80)
            pos = v3(b, 72) if len(b) >= 84 else None
            um_rows.append({
                "addr": hex(addr),
                "self_ptr": hex(untag(u64(b, 64))) if len(b) >= 72 else None,
                "runtime_pos": pos,
                "user_obj_id": i32(b, 84) if len(b) >= 88 else None,
                "current_unit_id": i32(b, 104) if len(b) >= 108 else None,
            })
            if pos and pos != [0.0, 0.0, 0.0]:
                player = pos
        units = []
        for cls_name in ("StaticUnit", "StaticUnitInfo"):
            ti = idx.get(cls_name)
            for addr in (inst.get(ti) or [])[:limit]:
                b = read_mem(pid, addr, 0x30)
                pos = v3(b, 20) if len(b) >= 32 else None
                row = {"class": cls_name, "addr": hex(addr), "pos": pos}
                if pos and player and len(pos) >= 3 and len(player) >= 3:
                    dx, dz = pos[0] - player[0], pos[2] - player[2]
                    row["dist"] = round((dx * dx + dz * dz) ** 0.5, 3)
                units.append(row)
        return {
            "ok": True,
            "pid": pid,
            "classes_found": {n: bool(t is not None and t in ic.classes) for n, t in idx.items()},
            "unit_manager": um_rows,
            "units": units,
            "note": ("prefab 名这条快读还解不稳。确认实体列表指针后写入 "
                     "config/state_addrs.json 的 unit_list_addr，快读才填 nearby；否则 nearby=null。"
                     "本探针只跑一次，不要放进循环。"),
        }
    except Exception as e:
        return {"ok": False, "reason": "%s: %s" % (type(e).__name__, e)[:300]}


def main():
    ap = argparse.ArgumentParser(description="读取 dontstarve 的 il2cpp 运行时状态")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--classes", action="store_true")
    ap.add_argument("--pid", type=int)
    ap.add_argument("--metadata", default=METADATA)
    ap.add_argument("--probe-bag", action="store_true",
                    help="只读探测 CInventory / PlayerSelfBagManager（节流，不写内存）")
    ap.add_argument("--probe-nearby", action="store_true",
                    help="只读探测 UnitManager / StaticUnit 附近实体（节流，不写内存）")
    a = ap.parse_args()

    if a.probe_bag or a.probe_nearby:
        pid = a.pid or find_pid()
        out = {}
        if a.probe_bag:
            out["bag"] = probe_bag(pid)
        if a.probe_nearby:
            out["nearby"] = probe_nearby(pid)
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return

    pid = a.pid or find_pid()
    if not pid:
        raise SystemExit("找不到 %s 的 Unity 进程" % PKG)
    meta = Metadata(a.metadata)
    ic = Il2Cpp(pid, meta)

    if a.classes:
        idx = {n: meta.type_index_of(n) for n, _ in SPECS}
        ic.discover_classes([v for v in idx.values() if v is not None])
        for n, ti in idx.items():
            if ti is None or ti not in ic.classes:
                print("== %s: NOT FOUND" % n)
                continue
            cls, nm, ns = ic.classes[ti]
            print("== %s (td=%d, cls=%#x, static_fields=%#x)" %
                  (n, ti, cls, ic.static_fields(ti)))
            for f in ic.fields(ti):
                print("   +%-6d %-44s %s" % (f["offset"], f["name"], ic.tname(f["type_ptr"])))
        return

    st = read_state(ic)
    st["pid"] = pid
    st["libil2cpp_base"] = hex(ic.base)
    st["metadata_base"] = hex(ic.meta_base)
    if a.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return
    print("pid=%d  libil2cpp=%s  metadata=%s" % (pid, hex(ic.base), hex(ic.meta_base)))
    order = ["position", "health", "hunger", "sanity", "zone_id", "zone_name",
             "user_obj_id", "current_unit_id", "local_start_unit_id",
             "create_all_count", "destroy_count", "unit_manager_instances"]
    for k in order:
        if k in st:
            print("  %-22s %s" % (k, st[k]))
    for k in sorted(st):
        if k not in order and k not in ("pid", "libil2cpp_base", "metadata_base"):
            print("  %-22s %s" % (k, st[k]))


if __name__ == "__main__":
    main()
