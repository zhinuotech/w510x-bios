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
    socfd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
    soc = mmap.mmap(socfd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=0x200A0F80000); os.close(socfd)
    srd = lambda o: struct.unpack_from("<I", soc, o)[0]
    swr = lambda o, v: struct.pack_into("<I", soc, o, v)
    def se_probe(addr=0xB60000):
        s.wr(0x12C, 0x1FF); s.wren()
        s.xfer(0x20, 0x9, addr=addr); s.wait_idle(); time.sleep(0.002); s.wait_wip(2.5)
        raw = s.rd(0x120); wel = bool(s.rdsr() & 2)
        return (not wel), bool(raw & 0x20)
    ok, iacc = se_probe(); log("基线 0xB60000: 执行=%s IACCES=%s" % (ok, iacc))
    cands = [(0x108,), (0x2d0,), (0x330,), (0x354,), (0x1f0,), (0x1f4,), (0x2e4,), (0x2e8,), (0x2dc,), (0x310,), (0x348,), (0x110,), (0x120,), (0x350,), (0x0f0,), (0x1d0,),
             ("SFC",0x0fc), ("SFC",0x218), ("SFC",0x214), ("SFC",0x250), ("SFC",0x254), ("SFC",0x340), ("SFC",0x348), ("SFC",0x314), ("SFC",0x318)]
    for c in cands:
        if c[0] == "SFC":
            reg = c[1]; old = s.rd(reg); vals = (0, 0xFFFFFFFF)
            for v in vals:
                s.wr(reg, v); time.sleep(0.001); ok, iacc = se_probe(); s.wr(reg, old)
                log("SFC %03x: 0x%08x->0x%08x  执行=%s IACCES=%s" % (reg, old, v, ok, iacc))
                if ok and not iacc: log("*** 解除 ***"); break
        else:
            reg = c[0]; old = srd(reg); vals = (0, 0x5a5a5a5a, 0xFFFFFFFF)
            for v in vals:
                swr(reg, v); time.sleep(0.001); ok, iacc = se_probe(); swr(reg, old)
                log("SYS 0x%03x: 0x%08x->0x%08x  执行=%s IACCES=%s 回读原值=0x%08x" % (reg, old, v, ok, iacc, srd(reg)))
                if ok and not iacc: log("*** 解除 ***"); break
        if ok and not iacc: break
    ok, iacc = se_probe(); log("结束基线: 执行=%s IACCES=%s" % (ok, iacc))
finally:
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    log("SR1=0x%02x" % sr()); s.restore()
