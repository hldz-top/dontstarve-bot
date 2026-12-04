"""按需 dump 的内存读取器：给地址，自动把所在内存区整块 dump 到本地再解析。

为什么这么做：Python 在主机、进程在模拟器，`/proc/<pid>/mem` 只能走 adb。
原 `gamestate.read_mem` 每次 `dd` 一个子进程（≈100ms），遍历 Lua GC 链表根本跑不完。
这里每个内存区只 dump 一次（32MB ≈ 4 秒），之后本地 mmap 读取是微秒级。
"""
import mmap
import os
import struct
import tempfile

MASK = 0x00FFFFFFFFFFFFFF


class RegionReader(object):
    def __init__(self, pid, maps, adb, tmpdir=None):
        self.pid = pid
        self.maps = maps          # [(start, end, perm, off, path), ...]
        self.adb = adb
        if tmpdir is None:
            tmpdir = os.path.join(tempfile.gettempdir(), "ds_regions")
        self.tmpdir = tmpdir
        os.makedirs(tmpdir, exist_ok=True)
        self.loaded = {}          # start -> (mmap, size, path)

    def region_of(self, addr):
        for s, e, perm, off, path in self.maps:
            if s <= addr < e:
                return (s, e, perm, off, path)
        return None

    def _load(self, reg):
        s, e, perm, off, path = reg
        if s in self.loaded:
            return self.loaded[s]
        size = e - s
        fp = os.path.join(self.tmpdir, "r_%012x.bin" % s)
        if not (os.path.exists(fp) and os.path.getsize(fp) == size):
            skip = s // 4096
            count = size // 4096
            cmd = "%s -s emulator-5554 exec-out \"dd if=/proc/%d/mem bs=4096 skip=%d count=%d 2>/dev/null\" > %s" % (
                self.adb, self.pid, skip, count, fp)
            os.system(cmd)
        if not os.path.exists(fp) or os.path.getsize(fp) != size:
            self.loaded[s] = (None, size, path)
            return self.loaded[s]
        f = open(fp, "rb")
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        self.loaded[s] = (mm, size, path)
        return self.loaded[s]

    def read(self, addr, size):
        reg = self.region_of(addr)
        if not reg:
            return b""
        mm, rsize, _p = self._load(reg)
        if mm is None:
            return b""
        off = addr - reg[0]
        if off < 0 or off + size > rsize:
            return b""
        return mm[off:off + size]

    def q(self, addr):
        d = self.read(addr, 8)
        return struct.unpack("<Q", d)[0] & MASK if len(d) == 8 else 0

    def u8(self, addr):
        d = self.read(addr, 1)
        return d[0] if d else 0


# 兼容别名：等价于 RegionReader。
MemReader = RegionReader
