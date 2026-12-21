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
    log("SR1=0x%02x" % sr())
    s.wrsr(0x00); log("解锁后 SR1=0x%02x" % sr())
    def probe(label, fn):
        s.wren(); b = sr()
        fn(); s.wait_idle(); time.sleep(0.003); s.wait_wip(2.5)
        a = sr()
        ints = tuple(s.rd(o) for o in (0x120, 0x124, 0x128))
        log("%-34s SR前=0x%02x SR后=0x%02x %s  INT raw/stat/mask=%s" % (label, b, a, "执行了" if (a & 2) == 0 else "被忽略", "%08x/%08x/%08x" % ints))
        return a
    probe("SE 0xB60000 (cfg 0x9)", lambda: s.xfer(0x20, 0x9, addr=0xB60000))
    probe("SE 0xB60000 (cfg 0x9|bit16)", lambda: s.xfer(0x20, 0x9 | 0x10000, addr=0xB60000))
    probe("BE 0xB60000 (cfg 0x9)", lambda: s.xfer(0xD8, 0x9, addr=0xB60000))
    probe("PP 1B @0xB60000 (0x81|ADDR)", lambda: s.xfer(0x02, 0x81 | 0x8, addr=0xB60000, data=b"\x5a"))
    probe("PP 1B @0xB60000 (0x81|ADDR|bit16)", lambda: s.xfer(0x02, 0x81 | 0x8 | 0x10000, addr=0xB60000, data=b"\x5a"))
    probe("PP 4B @0xB60000 (0x10089)", lambda: s.xfer(0x02, 0x10089, addr=0xB60000, data=bytes.fromhex("11223344")))
    log("读回 0xB60000: %s" % s.read(0xB60000, 16).hex())
    # 先 RDSR 再 PP 的时序是否重要？连续两次 RDSR 后 PP
    s.rdsr(); s.rdsr()
    probe("PP 4B after 2xRDSR", lambda: s.xfer(0x02, 0x10089, addr=0xB60000, data=bytes.fromhex("aabbccdd")))
    log("读回 0xB60000: %s" % s.read(0xB60000, 16).hex())
    # 控制器其它寄存器快照
    log("regs: " + " ".join("%03x=%08x" % (o, s.rd(o)) for o in (0x1f8, 0x100, 0x104, 0x108, 0x10c, 0x110, 0x114, 0x118, 0x11c, 0x300, 0x304, 0x308, 0x30c, 0x310, 0x314, 0x318, 0x31c, 0x320, 0x344, 0x50c)))
finally:
    s.erase(T, 0x20, 2.5)
    log("擦除后全 FF: %s  SR1=0x%02x" % (s.read(T, 4096) == b"\xff" * 4096, sr()))
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    s.wrsr(0x3C); log("恢复 SR1=0x%02x" % sr())
    s.restore()
