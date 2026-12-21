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
        log("%-40s SR前=0x%02x SR后=0x%02x %s" % (label, b, a, "执行了" if (a & 2) == 0 else "被忽略"))
        return a
    # SE 变体
    for cfg, name in ((0x9, "SE cfg=0x9"), (0x100009, "SE cfg=0x9|bit20"), (0x109, "SE cfg=0x9|RW"), (0x100109, "SE cfg=0x9|RW|bit20"),
                      (0x100009|0x40, "SE cfg=0x9|bit20|dummy1"), (0x200009, "SE cfg=0x9|bit21"), (0x9|0x2, "SE cfg=0x9|bit1(CS1)")):
        probe(name, lambda cfg=cfg: s.xfer(0x20, cfg, addr=0xB60000))
        if (sr() & 2) == 0:
            log("  -> 命中！cfg=0x%x  读回: %s" % (cfg, s.read(0xB60000, 8).hex())); break
    log("--- PP 变体 ---")
    for cfg, name in ((0x110089, "PP cfg=0x89|bit16|bit20"), (0x100089|0x100000, "PP 同上"), (0x100081, "PP 1B cfg=0x81|bit16"),
                      (0x100081|0x100000, "PP 1B cfg=0x81|bit16|bit20"), (0x1000089, "PP cfg=0x89|bit20"), (0x110089|0x2, "PP ...|CS1")):
        probe(name, lambda cfg=cfg: s.xfer(0x02, cfg, addr=0xB60000, data=bytes.fromhex("a55a1234")))
        if (sr() & 2) == 0:
            log("  -> 命中！cfg=0x%x  读回: %s" % (cfg, s.read(0xB60000, 16).hex())); break
    log("读回 0xB60000 32B: %s" % s.read(0xB60000, 32).hex())
    # 也试一下 0x20 扇区擦使用 PP 同款 bit16
    probe("SE cfg=0x9|bit16", lambda: s.xfer(0x20, 0x9 | 0x10000, addr=0xB60000))
finally:
    s.erase(T, 0x20, 2.5); time.sleep(0.05); s.wait_wip(2.5)
    s.erase(T, 0x20, 0x100009); time.sleep(0.05); s.wait_wip(2.5)
    log("擦除后: %s SR1=0x%02x" % (s.read(T, 16).hex(), sr()))
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    s.wrsr(0x3C); log("恢复 SR1=0x%02x" % sr())
    s.restore()
