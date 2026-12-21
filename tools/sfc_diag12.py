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
    log("SR1=0x%02x (BP 保护下探测，芯片不会真擦写)" % sr())
    def probe(addr):
        s.wr(0x12C, 0x1FF); s.wren()
        s.xfer(0x20, 0x9, addr=addr); s.wait_idle(); time.sleep(0.002); s.wait_wip(2.5)
        raw = s.rd(0x120); wel = bool(s.rdsr() & 2)
        return ("放行" if not wel else "拦截"), bool(raw & 0x20)
    for a in (0x6E0000, 0x6F0000, 0x6FF000, 0x700000, 0x770000, 0x77F000, 0x780000, 0x7FF000, 0x800000, 0x87F000, 0x8FF000, 0x900000):
        r, i = probe(a); log("SE 0x%06x: %s%s" % (a, r, " IACCES" if i else ""))
    # 读对照：带地址读在高地址也正常
    log("读 0x800000: %s" % s.read(0x800000, 8).hex())
    # 4字节地址形态 (CMD_CFG 里可能需要某位表示 4 字节地址) 试探 0xB60000: 用 0x21(4B SE) 命令码
    for ins, cfg in ((0x21, 0x9), (0x21, 0x100009), (0x12, 0x100089)):
        s.wr(0x12C, 0x1FF); s.wren(); s.xfer(ins, cfg, addr=0xB60000, data=b"\x11" if ins==0x12 else None); s.wait_idle(); time.sleep(0.002); s.wait_wip(2.0)
        raw = s.rd(0x120); log("ins=0x%02x cfg=0x%x: WEL消耗=%s INT=0x%x" % (ins, cfg, not (s.rdsr() & 2), raw))
finally:
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    log("SR1=0x%02x" % sr()); s.restore()
