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
    log("GLB_CFG(0x100)=0x%08x  SR1=0x%02x" % (s.rd(0x100), sr()))
    s.wrsr(0x00); log("解锁后 SR1=0x%02x" % sr())
    s.erase(T, 0x20, 2.5); log("擦除后: %s" % s.read(T, 16).hex())
    # 精确复刻 UEFI: DATABUF0=字, INS=2, ADDR, CFG=START|ADDR_EN|DATA_EN|bit16
    def uefi_word(addr, word):
        s.wren()
        s.wait_idle(); struct.pack_into("<I", s.mm, 0x400, word)
        s.wr(0x308, 2); s.wr(0x30C, addr & 0x3fffffff); s.wr(0x300, 0x1 | 0x8 | 0x80 | 0x10000)
        s.wait_idle(); s.wait_wip(1.0)
    try_pp(T, bytes.fromhex("11223344"), 0x10000 - ((4-1) << 9), "F: n=4 cfg=0x10089(UEFI式)")
    log("  T 处 16 字节: %s  SR1=0x%02x" % (s.read(T, 16).hex(), sr()))
    try_pp(T + 16, bytes.fromhex("5566778899aabbcc"), 0x10000 - ((8-1) << 9), "G: n=8 cfg=0x10089")
    log("  T+16 处 16 字节: %s  SR1=0x%02x" % (s.read(T + 16, 16).hex(), sr()))
    try_pp(T + 64, bytes(16), 0x10000 - ((16-1) << 9), "H: n=16 cfg=0x10089")
    log("  T+64 处 32 字节: %s  SR1=0x%02x" % (s.read(T + 64, 32).hex(), sr()))
    try_pp(T + 128, bytes(range(1, 65)), 0x10000 | (0x40 << 9) - ((64-1) << 9), "I: n=64 cfg=0x8089(count=64)")
    log("  T+128 处 80 字节: %s  SR1=0x%02x" % (s.read(T + 128, 80).hex(), sr()))
finally:
    s.erase(T, 0x20, 2.5)
    log("擦除后全 FF: %s" % (s.read(T, 4096) == b"\xff" * 4096))
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    s.wrsr(0x3C); log("恢复 SR1=0x%02x" % sr())
    s.restore()
