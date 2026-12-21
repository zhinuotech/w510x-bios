#!/usr/bin/env python3
"""PP 诊断：在演练扇区 0xB60000 上试不同长度/配置的页编程，观察 WEL 是否被消耗与回读。结束时擦除并恢复。"""
import mmap, os, struct, sys, time
sys.argv = [sys.argv[0], "status"]
src = open("/tmp/sfc_write.py").read()
ns = {}
exec(compile(src.replace('if __name__ == "__main__":\n    sys.exit(main())', ''), "sfc_write", "exec"), ns)
Sfc = ns["Sfc"]; log = ns["log"]
s = Sfc()
T = 0xB60000
def sr(): return s.rdsr()
def try_pp(addr, data, cfg_extra=0, label=""):
    s.wren()
    before = sr()
    s.xfer(0x02, 0x1 | 0x8 | 0x80 | ((len(data)-1) << 9) | cfg_extra, addr=addr, data=data)
    time.sleep(0.002)
    s.wait_wip(1.0)
    after = sr()
    back = s.read(addr, len(data))
    log("%-28s len=%3d  SR前=0x%02x SR后=0x%02x  回读=%s %s" % (label, len(data), before, after, back[:8].hex(), "OK" if back == data else "FAIL"))
    return back == data
try:
    def blocked(addr=0xB60000):
        s.wr(0x12C, 0x1FF); s.wren()
        s.xfer(0x20, 0x9, addr=addr); s.wait_idle(); time.sleep(0.002); s.wait_wip(2.5)
        return bool(s.rd(0x120) & 0x20)
    log("SR1=0x%02x 基线 0xB60000 拦截=%s" % (sr(), blocked()))
    skip = set(range(0x000, 0x100)) | set(range(0x120, 0x130)) | {0x1F8, 0x1FC} | set(range(0x200, 0x258)) | set(range(0x300, 0x31C)) | set(range(0x400, 0x600))
    offs = [o for o in range(0x100, 0x400, 4) if o not in skip]
    log("扫描 %d 个偏移: %s" % (len(offs), " ".join("%x" % o for o in offs)))
    found = []
    for o in offs:
        old = s.rd(o)
        for v in (0x00000000, 0xFFFFFFFF, 0x5A5A5A5A):
            if v == old: continue
            try:
                s.wr(o, v); time.sleep(0.0005)
                b = blocked()
            except Exception as e:
                b = "err:%s" % e
            s.wr(o, old)
            if b is False:
                found.append((o, v)); log("  *** %03x = 0x%08x 时 0xB60000 放行 ***" % (o, v))
        if b != True and b is not True: log("  %03x -> 0x%08x : %s" % (o, v, b))
    log("扫描完成，命中: %s" % found)
    log("基线复查 0xB60000 拦截=%s" % blocked())
finally:
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    log("SR1=0x%02x" % sr()); s.restore()
