#!/usr/bin/env python3
"""测试 SFC XIP 窗口(0x204000000 + flash 偏移)是否可写、是否绕过命令引擎的 IACCES 保护。"""
import mmap, os, struct, sys, time
sys.argv = [sys.argv[0], "status"]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sfc_write.py")).read().replace('if __name__ == "__main__":\n    sys.exit(main())', "")
ns = {}; exec(compile(src, "s", "exec"), ns); s = ns["Sfc"]()
def L(msg): print(time.strftime("%H:%M:%S"), msg, flush=True)
XIP = 0x204000000
fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
xip = mmap.mmap(fd, 0x2000000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=XIP); os.close(fd)
try:
    cur = s.read(0x6E0000, 64)
    L("命令接口读 0x6E0000: " + cur[:16].hex(" "))
    L("XIP 窗口读 0x6E0000: " + bytes(xip[0x6E0000:0x6E0010]).hex(" "))
    L("XIP 窗口读 0x800000: " + bytes(xip[0x800000:0x800010]).hex(" "))
    assert s.read(0x6E1000, 4096) == b"\xFF" * 4096, "0x6E1000 非全 FF，中止"
    L("SR1=0x%02x -> 解锁为 0x00" % s.rdsr()); s.wrsr(0x00)
    L("经 XIP 窗口写 0x6E1000 <- W510XIP1")
    xip[0x6E1000:0x6E1008] = b"W510XIP1"
    time.sleep(0.05)
    back = s.read(0x6E1000, 16)
    L("命令接口读回 0x6E1000: %s -> %s  SR1=0x%02x" % (back.hex(" "), "写入成功" if back[:8] == b"W510XIP1" else "未写入", s.rdsr()))
    if back[:8] == b"W510XIP1":
        xip[0x6E1010:0x6E1018] = b"W510XIP2"; time.sleep(0.05)
        back = s.read(0x6E1010, 16)
        L("SR=0 时写 0x6E1010: 读回 %s -> %s" % (back.hex(" "), "成功" if back[:8] == b"W510XIP2" else "失败"))
        if s.read(0xB60000, 4096) == b"\xFF" * 4096:
            L("经 XIP 窗口写受保护区 0xB60000 <- W510XIP3")
            try:
                xip[0xB60000:0xB60008] = b"W510XIP3"; time.sleep(0.05)
                back = s.read(0xB60000, 16)
                L("读回 0xB60000: %s -> %s  SR1=0x%02x" % (back.hex(" "), "*** 绕过保护 ***" if back[:8] == b"W510XIP3" else "未写入", s.rdsr()))
            except Exception as e:
                L("写 0xB60000 异常: %r" % (e,))
        else:
            L("SR1 仍为 0x3C，先解锁再试受保护区")
            s.wrsr(0x00)
            xip[0xB60000:0xB60008] = b"W510XIP3"; time.sleep(0.05)
            back = s.read(0xB60000, 16)
            L("读回 0xB60000: %s -> %s  SR1=0x%02x" % (back.hex(" "), "*** 绕过保护 ***" if back[:8] == b"W510XIP3" else "未写入", s.rdsr()))
finally:
    L("SR1=0x%02x 标记=0x%08x" % (s.rdsr(), ns["marker_state"](s)))
    s.wrsr(0x3C)
    xip.close(); s.restore()
