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
    def se_probe(addr=0xB60000):
        s.wr(0x12C, 0x1FF); s.wren()
        s.xfer(0x20, 0x9, addr=addr); s.wait_idle(); time.sleep(0.002); s.wait_wip(2.5)
        raw = s.rd(0x120); wel = bool(s.rdsr() & 2)
        return (not wel), bool(raw & 0x20), raw
    ok, iacc, raw = se_probe(); log("基线 0xB60000: 执行=%s IACCES=%s" % (ok, iacc))
    ok, iacc, raw = se_probe(0x6E0000); log("基线 0x6E0000: 执行=%s IACCES=%s" % (ok, iacc))
    tests = [(0x250, 0x00000000), (0x254, 0xFFFFFFFF), (0x214, 0x00000000), (0x218, 0x00000000), (0x340, 0x00000000), (0x348, 0xFFFFFFFF), (0x110, 0x00000000), (0x200, 0x80800300), (0x200, 0xC0800300 & ~0x80000000)]
    for reg, val in tests:
        old = s.rd(reg); s.wr(reg, val); time.sleep(0.001)
        ok, iacc, raw = se_probe()
        log("写 %03x=0x%08x (原 0x%08x) -> 0xB60000: 执行=%s IACCES=%s INT=0x%x %s" % (reg, val, old, ok, iacc, raw, "*** 解除 ***" if (ok and not iacc) else ""))
        s.wr(reg, old); time.sleep(0.001)
        if ok and not iacc: break
    ok, iacc, raw = se_probe(); log("恢复后基线: 执行=%s IACCES=%s" % (ok, iacc))
    log("regs now: " + " ".join("%03x=%08x" % (o, s.rd(o)) for o in (0x200,0x210,0x214,0x218,0x250,0x254,0x340,0x348,0x110)))
finally:
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    log("SR1=0x%02x" % sr()); s.restore()
