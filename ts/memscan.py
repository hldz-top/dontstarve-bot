"""tag-aware 内存扫描：按类指针找 C# 对象实例。

**坑（2026-12-02 踩了很久）**：本游戏的 il2cpp 指针带 ARM memory tag，
对象 +0 的 8 字节是 `0xb4000071ed658240` 这种形式，高字节是 `0xb4`。
`gamestate.Il2Cpp._scan()` 用**原始 8 字节精确比较**，所以按类指针找实例
永远 0 命中（连已知的 PlayerSelf 都找不到）——之前的"扫不到"全是假阴性。

这里先 mask 掉高 8 位再比较，同一个类可以找到多个实例。
"""
import struct


TAG_MASK = 0x00FFFFFFFFFFFFFF      # 保留低 56 位，抹掉 ARM tag 字节


def scan_pointers(pid, value, regions, page=None, chunk=None, tag_mask=True,
                  max_hits=32, read_mem=None):
    """在 regions 里找等于 value 的 8 字节值（默认忽略 tag 字节）。

    regions: [(start, end, path), ...]
    返回命中地址列表。
    """
    import gamestate as G
    read_mem = read_mem or G.read_mem
    page = page or G.PAGE
    chunk = chunk or G.THROTTLE_CHUNK
    want = value & TAG_MASK if tag_mask else value
    hits = []
    step = max(1, chunk // page)
    for s, e, _path in regions:
        npg = (e - s) // page
        for k in range(0, npg, step):
            n = min(step, npg - k)
            d = read_mem(pid, s + k * page, n * page)
            if len(d) != n * page:
                continue
            base = s + k * page
            for i in range(0, len(d) - 8, 8):
                v = struct.unpack_from("<Q", d, i)[0]
                if tag_mask:
                    v &= TAG_MASK
                if v == want:
                    hits.append(base + i)
                    if len(hits) >= max_hits:
                        return hits
    return hits


def regions_anon(maps, min_mb=1):
    """无路径的匿名区（游戏对象堆），按大小降序。"""
    out = []
    for s, e, perm, off, path in maps:
        if "rw" not in perm or e - s < min_mb * 1048576:
            continue
        if path:
            continue
        out.append((s, e, path))
    out.sort(key=lambda r: -(r[1] - r[0]))
    return out
