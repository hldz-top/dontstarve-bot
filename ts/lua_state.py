"""从 Lua VM 里读游戏状态（第 2 章后续用）。

链路（2026-12-02 实测标定）：
    LuaTable.luaEnv(+24) -> LuaEnv.rawL(+16) -> lua_State*
    lua_State+0x18       -> global_State*
    global_State+0x40    -> l_registry (TValue tt=5)
    global_State+0x58    -> allgc（Lua 对象链表，遍历它可枚举所有表）
    registry.array[0]    -> mainthread(== lua_State，用于自检)
    registry.array[1]    -> _G 全局表

用法：
    python3 ts/lua_state.py --globals          # 列全局名
    python3 ts/lua_state.py --world            # 读世界状态（天数/季节）
    python3 ts/lua_state.py --find 时段         # 按正则找表
"""
import argparse
import re
import shutil
import struct
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

M = 0x00FFFFFFFFFFFFFF
LUA_TSTRING, LUA_TTABLE, LUA_TFUNCTION = 4, 5, 6

# adb 解析顺序：ADB 环境变量 → PATH 里的 adb（Windows 即 adb.exe）→ macOS Homebrew 兜底。
ADB = (
    os.environ.get("ADB")
    or shutil.which("adb")
    or "/opt/homebrew/share/android-commandlinetools/platform-tools/adb"
)

# 上次扫描缓存（类指针、LuaEnv、lua_State）；失效会自动重扫
CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "config", "lua_addrs.json")


class LuaState(object):
    def __init__(self, pid=None, adb=ADB):
        import gamestate as G
        import memio
        self.G = G
        self.pid = pid or G.find_pid()
        meta = G.Metadata(G.METADATA)
        self.ic = G.Il2Cpp(self.pid, meta)
        self.rr = memio.RegionReader(self.pid, self.ic.maps, adb)
        self.vm = None
        self.L = None

    # ---------- 定位 ----------
    def attach(self, verbose=False):
        import lua_read as LR
        L = self._cached_L()
        if L is None:
            L = self._scan_L(verbose=verbose)
        if L is None:
            raise RuntimeError("找不到 lua_State（游戏没加载 Lua？）")
        self.L = L
        self.vm = LR.LuaVM(self.pid, lambda _p, a, s: self.rr.read(a, s)).set_lua_state(L)
        return self

    def _cached_L(self):
        try:
            import json
            d = json.load(open(CACHE))
            L = int(d["lua_state"], 16)
        except Exception:
            return None
        if self._looks_like_L(L):
            return L
        return None

    def _looks_like_L(self, L):
        d = self.rr.read(L, 0x20)
        if len(d) < 0x20:
            return False
        tt = d[8] & 0x3F
        g = struct.unpack_from("<Q", d, 0x18)[0] & M
        if tt != 8 or not (0x7000000000 <= g <= 0x73FFFFFFFF):
            return False
        gd = self.rr.read(g, 0x50)
        if len(gd) < 0x50:
            return False
        self._g = g
        return True

    def _scan_L(self, verbose=False):
        """扫 LuaTable 实例 -> luaEnv -> rawL。约 40 秒，成功后写入缓存。"""
        import memscan
        tab_ti = self.G._type_index(self.ic.meta, "LuaTable")
        self.ic.discover_classes([tab_ti])
        cls = self.ic.classes[tab_ti][0]
        regs = memscan.regions_anon(self.ic.maps, min_mb=1)
        if verbose:
            print("[lua] 扫描 LuaTable 实例 ...")
        hits = memscan.scan_pointers(self.pid, cls, regs[:10], max_hits=3,
                                      read_mem=lambda _p, a, s: self.rr.read(a, s))
        for h in hits:
            d = self.rr.read(h + 24, 8)
            if len(d) < 8:
                continue
            env = struct.unpack("<Q", d)[0] & M
            e = self.rr.read(env + 16, 8)
            if len(e) < 8:
                continue
            L = struct.unpack("<Q", e)[0] & M
            if self._looks_like_L(L):
                try:
                    import json
                    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                    json.dump({"lua_state": "0x%x" % L}, open(CACHE, "w"))
                except Exception:
                    pass
                return L
        return None

    # ---------- 读 ----------
    def globals(self):
        g = self.vm.globals_table()
        return self.vm.table_items(g)

    def world(self, max_scan=200000):
        """找**活的**世界/房间状态表并返回 dict。

        坑：GC 里同时存在默认模板（Day=0、Season 是数字）和活对象
        （Day=N、Season 是字符串如 'autumn'、还有 Name）。所以要打分挑，不能取第一个。
        """
        cur = self.rr.q(self.vm.g + 0x58)
        seen = set()
        n = 0
        best, best_score = None, -1
        while cur and cur not in seen and n < max_scan:
            seen.add(cur)
            n += 1
            o = self.rr.read(cur, 16)
            if len(o) < 16:
                break
            tt = o[8] & 0x3F
            nxt = struct.unpack_from("<Q", o, 0)[0] & M
            if tt == LUA_TTABLE:
                h = self.rr.read(cur, 0x40)
                if len(h) == 0x40 and h[11] <= 8 and struct.unpack_from("<I", h, 12)[0] <= 32:
                    it = self.vm.table_items(cur)
                    if "Day" in it and "Season" in it:
                        season_is_str = it["Season"][1] == LUA_TSTRING
                        day = it["Day"][0]
                        name_t = it.get("Name", (0, 0))[1]
                        score = (2 if season_is_str else 0) + (1 if day > 0 else 0) \
                                + (1 if name_t == LUA_TSTRING else 0)
                        if score > best_score:
                            out = {"addr": cur}
                            for k in ("Day", "Season", "GameTime", "Name", "State", "Id"):
                                if k not in it:
                                    continue
                                v, t = it[k]
                                if t == LUA_TSTRING:
                                    out[k] = self.vm.tstring(v)
                                elif (t & 0x0F) == 3 and (t & 0x10):
                                    out[k] = int(v if v < (1 << 63) else v - (1 << 64))
                                elif (t & 0x0F) == 3:
                                    out[k] = struct.unpack("<d", struct.pack("<Q", v))[0]
                                else:
                                    out[k] = v
                            out["_score"] = score
                            best, best_score = out, score
                            if score >= 4:      # 已经是"活对象"的满分特征
                                return best
            cur = nxt
        return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--globals", action="store_true")
    ap.add_argument("--world", action="store_true")
    ap.add_argument("--find", default=None, help="按正则找表名/字段")
    a = ap.parse_args()
    ls = LuaState().attach(verbose=True)
    print("lua_State =", hex(ls.L), " global_State =", hex(ls.vm.g))
    if a.globals:
        items = ls.globals()
        names = sorted([k for k in items if isinstance(k, str)])
        print("全局键 %d 个" % len(names))
        if a.find:
            pat = re.compile(a.find, re.I)
            print([k for k in names if pat.search(k)][:40])
    if a.world:
        w = ls.world()
        print("世界状态:", w)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
