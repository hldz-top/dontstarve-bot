"""读 Lua 5.3 VM 里的表/字符串（值都在游戏进程内存里）。

定位链（2026-12-02 实测）：
  LuaTable.luaEnv(+24) -> LuaEnv
  LuaEnv.rawL(+16)     -> lua_State*
  lua_State+0x18       -> global_State*
  global_State+0x40    -> l_registry (TValue, tt=5)
  registry.Table.array[1] -> 全局表 _G
（registry.array[0] = mainthread = lua_State，可用来校验）

结构偏移（实测标定）：
  TValue  = {value:8, tt:4(低6位是类型), pad:4}
  Table   = {next:8, tt:1, marked:1, flags:1, lsizenode:1, sizearray:4,
             array:8, node:8, lastfree:8, metatable:8, gclist:8}
  Node    = {value:8, tt:4, pad:4, key_val:8, key_tt:4, next:4}   ← 32 字节
  TString = {next:8, tt:1, marked:1, extra:1, shrlen:1, hash:4, u:8, data@24}
"""
import struct

M = 0x00FFFFFFFFFFFFFF
LUA_TSTRING = 4
LUA_TTABLE = 5


class LuaVM(object):
    def __init__(self, pid, read_mem):
        self.pid = pid
        self.rm = read_mem
        self.L = None
        self.g = None
        self.globals = None

    # ---------- 定位 ----------
    def attach(self, lua_table_env_addr=None):
        """给一个 LuaTable 的 luaEnv 地址，或直接给 lua_State。返回 self。"""
        raise NotImplementedError

    def set_lua_state(self, L):
        self.L = L
        d = self.rm(self.pid, L, 0x40)
        self.g = struct.unpack_from("<Q", d, 0x18)[0] & M
        return self

    def _registry(self):
        d = self.rm(self.pid, self.g, 0x60)
        val = struct.unpack_from("<Q", d, 0x40)[0] & M
        tt = d[0x48] & 0x3F
        if tt != LUA_TTABLE:
            return None
        return val

    def globals_table(self):
        reg = self._registry()
        if not reg:
            return None
        h = self.rm(self.pid, reg, 0x40)
        arr = struct.unpack_from("<Q", h, 16)[0] & M
        if not arr:
            return None
        a = self.rm(self.pid, arr, 0x20)
        self.globals = struct.unpack_from("<Q", a, 16)[0] & M     # array[1] = _G
        return self.globals

    # ---------- 读取 ----------
    def tstring(self, p, maxlen=96):
        if not (0x7000000000 <= p <= 0x73FFFFFFFF):
            return None
        d = self.rm(self.pid, p, 32 + maxlen)
        if len(d) < 32 or (d[8] & 0x3F) != LUA_TSTRING:
            return None
        return d[24:24 + maxlen].split(b"\x00")[0].decode("utf-8", "replace")

    def table_items(self, tab, max_nodes=None):
        """返回 {key: (value, tt)}，含数组部分与哈希部分。"""
        h = self.rm(self.pid, tab, 0x40)
        if len(h) < 0x28:
            return {}
        lsize = h[11]
        sizearr = struct.unpack_from("<I", h, 12)[0]
        arr = struct.unpack_from("<Q", h, 16)[0] & M
        node = struct.unpack_from("<Q", h, 24)[0] & M
        out = {}
        if arr and 0 < sizearr < 1 << 20:
            blob = self.rm(self.pid, arr, 16 * sizearr)
            for k in range(min(sizearr, len(blob) // 16)):
                v = struct.unpack_from("<Q", blob, k * 16)[0] & M
                tt = blob[k * 16 + 8] & 0x3F
                if tt:
                    out[k + 1] = (v, tt)
        nn = 1 << lsize if lsize < 20 else 0
        if node and nn:
            blob = self.rm(self.pid, node, 32 * nn)
            for k in range(min(nn, len(blob) // 32)):
                b = k * 32
                ktt = blob[b + 24] & 0x3F
                if ktt != LUA_TSTRING:
                    continue
                nm = self.tstring(struct.unpack_from("<Q", blob, b + 16)[0] & M)
                if nm is None:
                    continue
                v = struct.unpack_from("<Q", blob, b)[0] & M
                tt = blob[b + 8] & 0x3F
                out[nm] = (v, tt)
        return out

    def get(self, tab, key, tries=0):
        """从表里取一个键；数量太大时按需重扫。"""
        for _ in range(tries + 1):
            items = self.table_items(tab)
            if key in items:
                return items[key]
            return None
        return None


# ---------- 找状态表 ----------
TIME_KEYS = ("day", "phase", "seg", "season", "time", "clock", "isday", "isnight",
             "dusk", "daycount", "worldtime", "gametime")


def find_state_tables(vm, root, max_depth=3, max_tables=6000, log=print):
    """从 root 表广度遍历，找含时间/季节类字段的表。返回 [(path, addr, hits)]。"""
    import re
    pat = re.compile(r"^(%s)$" % "|".join(TIME_KEYS), re.I)
    seen = {root}
    frontier = [(root, "G")]
    found = []
    visited = 0
    for depth in range(max_depth):
        nxt = []
        for tab, path in frontier:
            if visited >= max_tables:
                break
            visited += 1
            try:
                items = vm.table_items(tab)
            except Exception:
                continue
            if not items or len(items) > 3000:
                continue
            hits = [k for k in items if isinstance(k, str) and pat.match(k)]
            if hits:
                found.append((path, tab, hits))
            for k, (v, tt) in items.items():
                if tt != LUA_TTABLE or v in seen:
                    continue
                seen.add(v)
                nxt.append((v, "%s.%s" % (path, k)))
        frontier = nxt
        log("[lua] 深度 %d: 待查 %d 表，累计访问 %d" % (depth + 1, len(frontier), visited))
        if not frontier:
            break
    return found, visited
