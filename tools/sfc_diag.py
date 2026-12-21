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
    log("GLB_CFG(0x100)=0x%08x  0x104=0x%08x  0x108=0x%08x  0x344=0x%08x  0x50c=0x%08x" % tuple(s.rd(o) for o in (0x100, 0x104, 0x108, 0x344, 0x50c)))
    log("SR1=0x%02x" % sr())
    s.wrsr(0x00); log("解锁后 SR1=0x%02x" % sr())
    s.erase(T, 0x20, 2.5); log("擦除后: %s" % s.read(T, 16).hex())
    d = bytes(range(256))
    try_pp(T, d[:4], 0, "A: n=4 RW=0")
    try_pp(T, d[4:68], 0, "B: n=64 RW=0")
    try_pp(T, d[68:132], 0x100, "C: n=64 RW=1")
    try_pp(T, d[132:196], 0x10, "D: n=64 dummy=1")
    # 写缓冲回读：写完 DATABUF 后直接读回看是否保持
    s.xfer(0x05, 0x181, n=1)  # 清一下
    s.wait_idle()
    struct.pack_into("<4I", s.mm, 0x400, 0x11223344, 0x55667788, 0x99aabbcc, 0xddeeff00)
    log("DATABUF 写后回读: %s" % s.read.__self__.rd(0x400).to_bytes(4, "little").hex())
    log("DATABUF 0x400..0x40f: %s" % b"".join(s.rd(0x400 + 4*i).to_bytes(4, "little") for i in range(4)).hex())
    # 全 256 字节一次
    try_pp(T + 256, d, 0, "E: n=256 RW=0")
    log("当前 SR1=0x%02x" % sr())
finally:
    s.erase(T, 0x20, 2.5)
    log("擦除后全 FF: %s" % (s.read(T, 4096) == b"\xff" * 4096))
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    s.wrsr(0x3C); log("恢复 SR1=0x%02x" % sr())
    s.restore()
