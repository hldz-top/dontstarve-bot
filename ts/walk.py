import sys
sys.path.insert(0,'pylib')
import emu
uc=emu.build()
def dec(oid):
    r,err=emu.call(uc, 0x4e82f8, [oid])
    if err or not r: return None
    try: raw=emu.rd(uc, r, 300)
    except Exception: return None
    return raw.split(b'\0')[0]
def walk(start, n=25, label=''):
    print(f'\n=== 从 {start:#x} 顺序走 {label} ===')
    off=start
    for i in range(n):
        s=dec(off)
        if s is None:
            print(f'  {off:#07x}  <fail>'); off+=1; continue
        try: t=s.decode('utf-8')
        except Exception: t=s.decode('latin-1')
        print(f'  {off:#07x} len={len(s):3d}  {t!r}')
        off += 2 + len(s)
for seed,lab in ((0x723,'已知 TracerPid'),(0x4,'最小 ID'),(0x0,'池起点')):
    walk(seed, 18, lab)
