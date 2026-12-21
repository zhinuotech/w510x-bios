#!/usr/bin/env python3
"""sfc_rdid.py - 不拆机读取 W510x BIOS SPI NOR 的 JEDEC ID（Linux/arm64，root）。

原理：HiSilicon SFC v3xx 控制器（DSDT SFC0 HISI0343 @0x206200000）。主线内核
spi-hisi-sfc-v3xx 只匹配 HISI0341，所以 Linux 不会碰它；开机后它停留在 UEFI
SFCDriver 留下的状态。这里原样复刻 UEFI FUN_0001025c 的 RDID 序列：
    CMD_INS(0x308)=0x9F ; CMD_CFG(0x300)=0x581 ; 等 bit0 清零 ; 读 DATABUF(0x400) 低 24 位
CMD_CFG 位域: bit0 START | bit7 DATA_EN | bit8 RW(写) | bits[16:9]=数据长度-1
0x581 = START | DATA_EN | (2<<9) => 从 CS0 读 3 字节。只读命令，不会写 flash。
"""
import mmap
import os
import struct
import sys
import time

SFC_BASE = 0x206200000
MAP_LEN = 0x1000
CMD_CFG = 0x300
CMD_INS = 0x308
DATABUF0 = 0x400
REG_344 = 0x344  # UEFI 初始化时若 bit0 置位会清掉（疑似 BootROM/IMU 留下的 XIP 模式位）

# 驱动芯片表（SFCDriver .data 0x200b0）里出现的全部 JEDEC ID
KNOWN = {
    0x20BB18: "Micron N25Q128A13 (n25q128mb) 16MB",
    0x20BB21: "Micron N25Q256A (表里第二项误标 n25q128mb) 32MB",
    0x012018: "Spansion/Cypress S25FS128S 16MB",
    0x010221: "Spansion/Cypress S70FS01GS (SEMPER 1Gb) 128MB",
    0x20BA20: "Micron N25Q512A 64MB",
    0xEF6018: "Winbond W25Q128DW (表里标 w25q128fw) 16MB",
    0xC86018: "GigaDevice GD25LQ128C/D 16MB",
    0xC22538: "Macronix MX25U12835F 16MB",
    # 不在表里但常见，读到说明驱动表已被改过或判断有误
    0xEF4018: "Winbond W25Q128FV (不在表里!)",
    0xEF4017: "Winbond W25Q128JV (不在表里!)",
    0xEF4030: "Winbond W25Q128FW (不在表里!)",
    0xC84018: "GigaDevice GD25Q128 (不在表里!)",
    0xC84017: "GigaDevice GD25Q127C (不在表里!)",
    0xC22018: "Macronix MX25L12835F (不在表里!)",
    0xFFFFFF: "无响应/全 FF（控制器未就绪或片选不对）",
    0x000000: "全 00（命令未执行，检查 0x344 位/时钟状态）",
}


def main() -> int:
    if os.geteuid() != 0:
        print("需要 root（访问 /dev/mem）", file=sys.stderr)
        return 2
    fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
    try:
        mm = mmap.mmap(fd, MAP_LEN, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=SFC_BASE)
    finally:
        os.close(fd)

    def rd(off):
        return struct.unpack_from("<I", mm, off)[0]

    def wr(off, val):
        struct.pack_into("<I", mm, off, val)  # 非缓存 MMIO 映射，写入即生效，/dev/mem 不支持 flush

    def wait_idle(timeout=2.0):
        t0 = time.time()
        while rd(CMD_CFG) & 1:
            if time.time() - t0 > timeout:
                return False
            time.sleep(0.0005)
        return True

    print("SFC@0x%08x  VER=0x%03x  CMD_CFG=0x%05x  CMD_INS=0x%02x  reg344=0x%08x"
          % (SFC_BASE, rd(0x1F8) & 0x3FF, rd(CMD_CFG), rd(CMD_INS) & 0xFF, rd(REG_344)))
    if not wait_idle():
        print("控制器忙（CMD_CFG.bit0 一直为 1），放弃", file=sys.stderr)
        return 1

    # 与 UEFI 入口一致：若 0x344.bit0 置位则清掉再发命令
    if rd(REG_344) & 1:
        wr(REG_344, rd(REG_344) & ~1)
        print("已按驱动行为清掉 reg344.bit0")

    wr(CMD_INS, 0x9F)
    wr(CMD_CFG, 0x581)
    if not wait_idle():
        print("RDID 超时（bit0 未清零）", file=sys.stderr)
        return 1
    raw = rd(DATABUF0)
    # DATABUF0 按线上的字节顺序存放：bit[7:0]=厂商, [15:8]=器件, [23:16]=容量代码
    # （驱动 0x10844-0x10858 的比较即 (density<<16)|(dev<<8)|mfr）
    mfr, dev, density = raw & 0xFF, (raw >> 8) & 0xFF, (raw >> 16) & 0xFF
    jid = (mfr << 16) | (dev << 8) | density
    print("DATABUF0 = 0x%08x  ->  JEDEC ID = %02X %02X %02X  (mfr, dev, density)"
          % (raw, mfr, dev, density))
    print("判断: %s" % KNOWN.get(jid, "未知型号，不在驱动表内"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
