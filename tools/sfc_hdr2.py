#!/usr/bin/env python3
"""只读探测：RDSR/SR2 状态寄存器 + 带地址读 flash 头（验证读路径），不写 flash。

CMD_CFG 位域（= 主线 spi-hisi-sfc-v3xx）：bit0 START | bits[2:1] CS | bit3 ADDR_EN |
bits[6:4] DUMMY_CNT | bit7 DATA_EN | bit8 RW(1=读入) | bits[16:9] 数据长度-1
"""
import mmap
import os
import struct
import time

SFC, CMD_CFG, CMD_INS, CMD_ADDR, DBUF = 0x206200000, 0x300, 0x308, 0x30C, 0x400
START, ADDR_EN, DATA_EN, RW = 0x1, 0x8, 0x80, 0x100

fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
mm = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=SFC)
os.close(fd)
rd = lambda o: struct.unpack_from("<I", mm, o)[0]
def wr(o, v):
    struct.pack_into("<I", mm, o, v)
def wait():
    t = time.time()
    while rd(CMD_CFG) & 1:
        if time.time() - t > 3:
            raise SystemExit("控制器忙/超时")
        time.sleep(0.0005)
def xfer(ins, cfg, addr=None, n=None):
    """发一条命令；n=None 时仍读回 DATABUF 前 4 字节（供残留对比）"""
    wait()
    wr(CMD_INS, ins)
    if addr is not None:
        wr(CMD_ADDR, addr)
    wr(CMD_CFG, cfg)
    wait()
    words = ((n or 1) + 3) // 4
    b = struct.pack("<%dI" % words, *[rd(DBUF + 4 * i) for i in range(words)])
    return b[:n] if n is not None else b
def read_flash(addr, n):
    return xfer(0x03, START | ADDR_EN | DATA_EN | RW | ((n - 1) << 9), addr=addr, n=n)


orig_cfg, orig_ins = rd(CMD_CFG), rd(CMD_INS)
try:
    def readn(addr, n):
        out = b""
        while len(out) < n:
            out += read_flash(addr + len(out), min(64, n - len(out)))
        return out
    def dump(name, addr, n):
        b = readn(addr, n); print("== %s @0x%x" % (name, addr))
        for i in range(0, n, 32):
            c = b[i:i+32]; print("  %06x: %s  %s" % (addr+i, c.hex(" "), "".join(chr(x) if 32<=x<127 else "." for x in c)))
        return b
    dump("Bank A OEM 头", 0xBF0000, 0x60)
    dump("Bank A OEM 头 +0xC0", 0xBF00C0, 0x40)
    dump("FV1 头 0x8A0000", 0x8A0000, 0x48)
    dump("FVMain 压缩文件头 0x94DFC0", 0x94DFC0, 0x40)
    dump("EC 区头 0x1000000", 0x1000000, 0xC0)
    dump("0x1000400", 0x1000400, 0x40)
    dump("EC 区尾 0x102FF00", 0x102FF00, 0x100)
finally:
    wait()
    wr(CMD_INS, orig_ins & 0xFF); wr(CMD_CFG, orig_cfg)
