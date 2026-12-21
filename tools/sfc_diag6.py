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
    R=lambda o: s.rd(o)
    def uefi_status_read():
        # FUN_0001031c + FUN_00010470: CMD_INS=5, CFG = (CFG & 0xfff1ffff) | 0x100 | dummy1<<4 | DATA_EN | CS0 | START
        s.wait_idle(); s.wr(0x308, 0x05)
        cfg = R(0x300); cfg &= 0xfff1ffff; cfg |= 0x100; cfg &= 0xfff8f | 0xfffffff0  # 清 dummy 位
        cfg = (cfg & ~0x70) | (1 << 4) | 0x80 | 0x1
        s.wr(0x300, cfg); s.wait_idle()
        return R(0x400) & 0xff
    def uefi_wren():
        # FUN_000102b8(cmd=6): CFG = (CFG & ~0x88) | CS0 | START
        s.wait_idle(); s.wr(0x308, 0x06); cfg = (R(0x300) & ~0x88) | 0x1; s.wr(0x300, cfg); s.wait_idle()
    def uefi_se(addr, op=0x20):
        s.wait_idle(); s.wr(0x308, op); s.wr(0x30C, addr & 0x3fffffff)
        cfg = R(0x300); cfg |= 0x100000; cfg &= 0xfff1ffff; cfg |= 0x8; cfg &= ~0x80; cfg |= 0x1
        s.wr(0x300, cfg); s.wait_idle()
        log("  SE 发出时 CFG=0x%08x" % cfg)
    def uefi_pp(addr, data):
        words=(len(data)+3)//4
        for i in range(words): s.wr(0x400+4*i, int.from_bytes(data[i*4:i*4+4].ljust(4,b"\0"),"little"))
        s.wait_idle(); s.wr(0x308, 0x02); s.wr(0x30C, addr & 0x3fffffff)
        cfg = R(0x300); cfg &= 0xfffe00ff; cfg |= 0x100088 | 0x1
        s.wr(0x300, cfg); s.wait_idle()
        log("  PP 发出时 CFG=0x%08x" % cfg)
    s.wrsr(0x00); log("解锁 SR1=0x%02x" % sr())
    st = uefi_status_read(); log("UEFI 式状态读取: 0x%02x  (CFG 现在 0x%08x)" % (st, R(0x300)))
    uefi_wren(); log("UEFI 式 WREN 后 SR1=0x%02x CFG=0x%08x" % (sr(), R(0x300)))
    uefi_se(0xB60000); time.sleep(0.003); s.wait_wip(2.5)
    log("UEFI 式 SE 后 SR1=0x%02x %s" % (sr(), "执行了" if (sr()&2)==0 else "被忽略"))
    uefi_status_read(); uefi_wren(); log("WREN 后 SR1=0x%02x CFG=0x%08x" % (sr(), R(0x300)))
    uefi_pp(0xB60000, bytes.fromhex("1122334455667788")); time.sleep(0.003); s.wait_wip(1.0)
    log("UEFI 式 PP 后 SR1=0x%02x %s  回读=%s" % (sr(), "执行了" if (sr()&2)==0 else "被忽略", s.read(0xB60000, 8).hex()))
    log("INT raw/stat=0x%08x/0x%08x" % (R(0x120), R(0x124)))
    log("SFC+0x200=0x%08x  0x204=0x%08x  0x208=0x%08x  0x210=0x%08x  0x214=0x%08x  0x218=0x%08x  0x21c=0x%08x  0x220=0x%08x  0x224=0x%08x" % tuple(R(o) for o in (0x200,0x204,0x208,0x210,0x214,0x218,0x21c,0x220,0x224)))
    log("SFC+0x300..0x344: " + " ".join("%x=%08x" % (o, R(o)) for o in range(0x300, 0x348, 4)))
    log("0x206162100 附近: " + " ".join("%x=%08x" % (o, struct.unpack("<I", s.mm[0:4])[0]) for o in []))
finally:
    s.erase(T, 0x20, 0x9); time.sleep(0.05); s.wait_wip(2.5)
    log("擦除后: %s SR1=0x%02x" % (s.read(T, 16).hex(), sr()))
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    s.wrsr(0x3C); log("恢复 SR1=0x%02x" % sr())
    s.restore()
