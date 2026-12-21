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
    import struct
    def clear_dbuf():
        for i in range(64): s.wr(0x400 + 4*i, 0)
    clear_dbuf(); sr2 = s.xfer(0x35, 0x181, n=4); log("RDSR2(0x35) 清缓冲后: %s" % sr2.hex())
    clear_dbuf(); sr2 = s.xfer(0x15, 0x181, n=4); log("RDSR2(0x15) 清缓冲后: %s" % sr2.hex())
    clear_dbuf(); sf = s.xfer(0x5A, 0x1 | 0x8 | 0x80 | 0x100 | (1 << 4) | (31 << 9), addr=0, n=32)
    log("SFDP 头: %s" % sf.hex(" "))
    clear_dbuf(); rdid = s.xfer(0x9F, 0x581, n=20); log("RDID 20B: %s" % rdid.hex(" "))
    log("SR1=0x%02x" % sr())
    def pp_test(tag, data=bytes.fromhex("a55a1234")):
        s.wren(); b = sr()
        s.xfer(0x02, 0x100089, addr=0xB60000, data=data); s.wait_idle(); time.sleep(0.003); s.wait_wip(2.0)
        a = sr(); log("%-30s SR前=0x%02x SR后=0x%02x %s 回读=%s" % (tag, b, a, "执行了" if (a & 2) == 0 else "被忽略", s.read(0xB60000, 4).hex()))
        return (a & 2) == 0
    s.wrsr(0x00); log("解锁 SR1=0x%02x" % sr())
    pp_test("PP 基线")
    s.xfer(0x30, 0x1); time.sleep(0.05)           # PGM/ERS RESUME
    clear_dbuf(); log("RESUME 后 SR1=0x%02x SR2=%s" % (sr(), s.xfer(0x35, 0x181, n=1).hex()))
    pp_test("PP after RESUME(0x30)")
    s.xfer(0x66, 0x1); s.wait_idle(); s.xfer(0x99, 0x1); time.sleep(0.001)  # RSTEN + RST (0x66/0x99 为 0xB9/... 可能不支持)
    s.xfer(0x66, 0x1); s.wait_idle(); s.xfer(0x99, 0x1)
    time.sleep(0.05)
    clear_dbuf(); log("RESET 后 SR1=0x%02x SR2=%s RDID=%s" % (sr(), s.xfer(0x35, 0x181, n=1).hex(), s.xfer(0x9F, 0x581, n=3).hex()))
    s.wrsr(0x00)
    pp_test("PP after RESET(66/99)")
    # 退出 OTP/安全区域模式 (0xC1) 与 退出连续读 (0xFF) 后再试
    s.xfer(0xC1, 0x1); s.xfer(0xFF, 0x1); time.sleep(0.01)
    pp_test("PP after EXIT OTP(0xC1)+0xFF")
    # 4 字节地址退出 0xE9
    s.xfer(0xE9, 0x1); time.sleep(0.01)
    pp_test("PP after 4B-exit(0xE9)")
    log("读回 0xB60000 16B: %s" % s.read(0xB60000, 16).hex())
finally:
    s.erase(T, 0x20, 0x9); time.sleep(0.05); s.wait_wip(2.5)
    log("擦除后: %s SR1=0x%02x" % (s.read(T, 16).hex(), sr()))
    if ns["marker_state"](s) != 0xFFFFFFFF:
        s.erase(0x780000, 0x20, 2.5); log("标记区清为 0x%08x" % ns["marker_state"](s))
    s.wrsr(0x3C); log("恢复 SR1=0x%02x" % sr())
    s.restore()
