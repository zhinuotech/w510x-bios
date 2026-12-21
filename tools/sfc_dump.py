#!/usr/bin/env python3
"""通过 SFC 控制器只读 dump 整片 BIOS flash（W510x，root，不写 flash）。
用法: sudo python3 -I sfc_dump.py [out=/tmp/w510_flash_dump.bin] [start=0] [len=0x1030000]
"""
import mmap
import os
import struct
import sys
import time
import hashlib

SFC, CMD_CFG, CMD_INS, CMD_ADDR, DBUF = 0x206200000, 0x300, 0x308, 0x30C, 0x400
START, ADDR_EN, DATA_EN, RW = 0x1, 0x8, 0x80, 0x100
out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/w510_flash_dump.bin"
start = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0
length = int(sys.argv[3], 0) if len(sys.argv) > 3 else 0x1030000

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
            raise SystemExit("控制器忙/超时 @0x%x" % addr_now[0])
        time.sleep(0.0002)
def read_flash(addr, n):
    wait()
    wr(CMD_INS, 0x03)
    wr(CMD_ADDR, addr)
    wr(CMD_CFG, START | ADDR_EN | DATA_EN | RW | ((n - 1) << 9))
    wait()
    words = (n + 3) // 4
    return struct.pack("<%dI" % words, *[rd(DBUF + 4 * i) for i in range(words)])[:n]

addr_now = [0]
orig_cfg, orig_ins = rd(CMD_CFG), rd(CMD_INS)
try:
    # 自检：256 字节单次读 vs 4×64 字节读
    a = read_flash(0x800000, 256)
    b = b"".join(read_flash(0x800000 + i * 64, 64) for i in range(4))
    chunk = 256 if a == b else 64
    print("自检: %s  -> 使用 %d 字节块" % ("256B 单次读一致" if a == b else "256B 不一致, 退回 64B", chunk))
    t0 = time.time()
    with open(out, "wb") as f:
        addr = start
        while addr < start + length:
            n = min(chunk, start + length - addr)
            addr_now[0] = addr
            f.write(read_flash(addr, n))
            addr += n
            if (addr - start) % 0x100000 == 0:
                done = addr - start
                rate = done / max(time.time() - t0, 1e-6) / 1024
                print("  0x%06x / 0x%06x  (%.0f KB/s)" % (done, length, rate), flush=True)
    print("dump 完成: %s  用时 %.0fs" % (out, time.time() - t0))
finally:
    wait()
    wr(CMD_INS, orig_ins & 0xFF)
    wr(CMD_CFG, orig_cfg)

# 端到端校验：OEM 头 +0x176 的 SHA-256 应等于对应 Bank 代码区哈希
d = open(out, "rb").read()
for name, base in (("Bank A", 0x800000), ("Bank B", 0xC00000)):
    hdr = base + 0x3F0000
    calc = hashlib.sha256(d[base:base + 0x370000]).digest()
    print("%s: 头部哈希 %s == 计算 %s -> %s" % (name, d[hdr + 0x176:hdr + 0x196].hex(), calc.hex(), "一致" if calc == d[hdr + 0x176:hdr + 0x196] else "不一致!"))
print("整片 SHA-256:", hashlib.sha256(d).hexdigest(), " 版本:", d[0xBF0058:0xBF0068].split(b"\0")[0].decode(errors="replace"))
