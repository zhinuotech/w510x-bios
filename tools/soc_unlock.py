import mmap, os, struct, sys, time
sys.argv = [sys.argv[0], "status"]
src = open("/tmp/sfc_write.py").read()
ns = {}; exec(compile(src.replace('if __name__ == "__main__":\n    sys.exit(main())', ''), "sfc_write", "exec"), ns)
Sfc = ns["Sfc"]; log = ns["log"]
LOCK = 0x200A0F80480
fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
soc = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=LOCK & ~0xFFF); os.close(fd)
rd = lambda: struct.unpack_from("<I", soc, LOCK & 0xFFF)[0]
wr = lambda v: struct.pack_into("<I", soc, LOCK & 0xFFF, v)
s = Sfc(); T = 0xB60000
def se_ok():
    s.wren(); s.xfer(0x20, 0x9, addr=T); s.wait_idle(); time.sleep(0.003); s.wait_wip(2.5)
    iacc = bool(s.rd(0x120) & 0x20); wel = bool(s.rdsr() & 2)
    return (not wel), iacc
try:
    log("锁寄存器初值 = 0x%08x" % rd())
    s.wrsr(0x00); log("芯片解锁 SR1=0x%02x" % s.rdsr())
    ok, iacc = se_ok(); log("基线 SE: 执行=%s IACCES=%s 锁=0x%08x" % (ok, iacc, rd()))
    for magic in (0x55555555, 0x5555AAAA, 0xAAAA5555, 0x00000000, 0x5A5A5A5A, 0xA5A5A5A5, 0xFFFFFFFF, 0x55AA55AA, 0xAA55AA55):
        wr(magic); v = rd()
        ok, iacc = se_ok()
        log("写 0x%08x -> 回读 0x%08x  SE: 执行=%s IACCES=%s" % (magic, v, ok, iacc))
        if ok:
            log("*** 命中解锁魔数 0x%08x ***" % magic); break
finally:
    log("结束前锁寄存器 = 0x%08x" % rd())
    s.erase(T, 0x20, 0x9); time.sleep(0.05); s.wait_wip(2.5)
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    s.wrsr(0x3C); log("恢复 SR1=0x%02x" % s.rdsr()); s.restore()
