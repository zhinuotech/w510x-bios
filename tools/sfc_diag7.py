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
    fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
    soc = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=0x200A0F80000); os.close(fd)
    struct.pack_into("<I", soc, 0x480, 0xAAAAAAAA); log("锁寄存器已恢复为 0x%08x" % struct.unpack_from("<I", soc, 0x480)[0])
    def probe(label, fn):
        s.rd(0x120); s.wr(0x12C, 0x1FF)   # 清中断
        s.wren(); b = sr()
        fn(); s.wait_idle(); time.sleep(0.003); s.wait_wip(2.5)
        a = sr(); raw = s.rd(0x120)
        log("%-36s SR前=0x%02x SR后=0x%02x %-6s INT=0x%03x %s" % (label, b, a, "执行" if (a & 2) == 0 else "忽略", raw, "IACCES" if raw & 0x20 else ""))
    probe("SE 0x6E0000 (UEFI 区外)", lambda: s.xfer(0x20, 0x9, addr=0x6E0000))
    probe("SE 0xB60000 (UEFI 区内)", lambda: s.xfer(0x20, 0x9, addr=0xB60000))
    probe("WREN(无地址) 对照", lambda: s.xfer(0x06, 0x1))
    probe("RDSR 对照(无地址读)", lambda: s.xfer(0x05, 0x181, n=1))
    probe("READ 0xB60000 对照(带地址读)", lambda: s.xfer(0x03, 0x1 | 0x8 | 0x80 | 0x100 | (15 << 9), addr=0xB60000, n=16))
    probe("PP 0x6E0000 4B (区外)", lambda: s.xfer(0x02, 0x100089, addr=0x6E0000, data=bytes.fromhex("11223344")))
    log("0x6E0000 读回: %s" % s.read(0x6E0000, 8).hex())
    log("SFC regs 0x000-0x0fc: " + " ".join("%03x=%08x" % (o, s.rd(o)) for o in range(0, 0x100, 8) if s.rd(o)))
    log("SFC regs 0x100-0x1fc: " + " ".join("%03x=%08x" % (o, s.rd(o)) for o in range(0x100, 0x200, 4)))
    log("SFC regs 0x200-0x2fc: " + " ".join("%03x=%08x" % (o, s.rd(o)) for o in range(0x200, 0x300, 4) if s.rd(o)))
    log("SFC regs 0x300-0x400: " + " ".join("%03x=%08x" % (o, s.rd(o)) for o in range(0x300, 0x400, 4) if s.rd(o)))
finally:
    s.erase(T, 0x20, 0x9); time.sleep(0.05); s.wait_wip(2.5)
    log("0xB60000 擦后: %s" % s.read(T, 8).hex())
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    s.wrsr(0x3C); log("恢复 SR1=0x%02x" % sr()); s.restore()
