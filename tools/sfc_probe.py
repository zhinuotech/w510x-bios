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
    stale = xfer(0x05, START)[0]              # 无数据阶段：只触发命令，缓冲区不变
    sr1 = xfer(0x05, START | DATA_EN | RW)[0]  # RDSR
    sr2 = xfer(0x35, START | DATA_EN | RW)[0]  # RDSR2（Macronix 第二状态寄存器）
    print("残留字节=0x%02x   SR1=0x%02x   SR2=0x%02x" % (stale, sr1, sr2))
    print("  SR1 解析: WIP=%d WEL=%d BP=%d%d%d%d QE=%d SRP=%d" % (
        sr1 & 1, (sr1 >> 1) & 1, (sr1 >> 5) & 1, (sr1 >> 4) & 1, (sr1 >> 3) & 1, (sr1 >> 2) & 1,
        (sr1 >> 6) & 1, (sr1 >> 7) & 1))
    hdr = read_flash(0x800000, 48)
    print("flash@0x800000:", hdr.hex(" "))
    print("  FV 签名 @+40 =", hdr[40:44], "  FvLength = 0x%x" % struct.unpack_from("<Q", hdr, 32)[0])
    ver = read_flash(0xBF0058, 16)
    print("flash@0xBF0058:", ver.hex(" "), "->", ver.split(b"\0")[0].decode(errors="replace"))
    b = read_flash(0xC00000, 48)
    print("flash@0xC00000 FV 签名 =", b[40:44], "  (Bank B)")
    per = read_flash(0x6D0000, 16)
    print("flash@0x6D0000 (按机保留区):", per.hex(" "))
finally:
    wait()
    wr(CMD_INS, orig_ins & 0xFF)
    wr(CMD_CFG, orig_cfg)  # 恢复 UEFI 留下的状态 (0x04 / 0x100)
