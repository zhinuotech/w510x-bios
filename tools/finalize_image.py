#!/usr/bin/env python3
"""把一个 16MB 整片镜像整理成可刷写状态：设置版本/日期、Bank B 与 A 镜像一致、重算两个 Bank 的 OEM 头哈希。
用法: finalize_image.py <in16M.bin> <out16M.bin> --version 1.22 [--date 2026.12.02] [--pei-strings]

规则（来自固件逆向）:
 - OEM 头 A @0xBF0000, B @0xFF0000; 版本串 @+0x58 (16 字节, '1.21'), 日期 @+0x68 (12 字节)
 - 哈希 @+0x176 = SHA-256(Bank 代码 [0x800000,0xB70000) / [0xC00000,0xF70000))
 - 头(0xBF0000-0xBF0FFF) 在哈希区间之外，可随意改；Bank B 代码区+NVRAM = Bank A 的镜像，DMI 同
 - --pei-strings 同时改 FV0/FV1 里 3 处 UTF-16 版本串（它们在哈希区间内，会触发重算）
"""
import argparse, hashlib, re

ap = argparse.ArgumentParser()
ap.add_argument("src"); ap.add_argument("dst")
ap.add_argument("--version", help="如 1.22（必须比当前新，VersionCheck 要求严格大于）")
ap.add_argument("--date", help="如 2026.12.02")
ap.add_argument("--pei-strings", action="store_true", help="同时改 3 处 UTF-16 版本串（SMBIOS/Setup 显示）")
a = ap.parse_args()

img = bytearray(open(a.src, "rb").read())
assert len(img) == 0x1000000, "必须是整片 16MB"
A_HDR, B_HDR = 0xBF0000, 0xFF0000

def put(off, text, size):
    b = text.encode()[:size]
    img[off:off + size] = b + b"\0" * (size - len(b))

if a.version:
    put(A_HDR + 0x58, a.version, 16); put(B_HDR + 0x58, a.version, 16)
if a.date:
    put(A_HDR + 0x68, a.date, 12); put(B_HDR + 0x68, a.date, 12)
if a.pei_strings and a.version:
    v = a.version.encode("utf-16-le")
    for off in (0x840B14, 0x8C2EC0, 0x8D4DE8):
        cur = bytes(img[off:off + 10])
        assert re.fullmatch(r"\d\.\d\d", cur[:8].decode("utf-16-le", "replace")) and cur[8:] == b"\0\0", \
            "0x%x 处不是版本串: %r" % (off, cur)
        img[off:off + len(v) + 2] = v + b"\0\0"

# Bank B = Bank A（代码+NVRAM 到头之前），B 头 = A 头，B 的 DMI = A 的 DMI（RecoveryBIOS 同样如此）
img[0xC00000:0xFF0000] = img[0x800000:0xBF0000]
img[B_HDR:B_HDR + 0x1000] = img[A_HDR:A_HDR + 0x1000]
img[0xFFF000:0x1000000] = img[0xBFF000:0xC00000]

hA = hashlib.sha256(bytes(img[0x800000:0xB70000])).digest()
img[A_HDR + 0x176:A_HDR + 0x196] = hA
img[B_HDR + 0x176:B_HDR + 0x196] = hashlib.sha256(bytes(img[0xC00000:0xF70000])).digest()
img[B_HDR:B_HDR + 0x1000] = img[A_HDR:A_HDR + 0x1000]   # 头在哈希区间外，直接整体镜像

assert hashlib.sha256(bytes(img[0x800000:0xB70000])).digest() == bytes(img[A_HDR + 0x176:A_HDR + 0x196])
assert hashlib.sha256(bytes(img[0xC00000:0xF70000])).digest() == bytes(img[B_HDR + 0x176:B_HDR + 0x196])
assert img[0x800000:0xBF0000] == img[0xC00000:0xFF0000]
assert img[A_HDR:A_HDR + 0x1000] == img[B_HDR:B_HDR + 0x1000]
assert img[A_HDR + 0x88:A_HDR + 0x91] == b"ARM1620s\0" and img[A_HDR + 0xA8:A_HDR + 0xAD] == b"PANGU"
open(a.dst, "wb").write(img)
print("OK ->", a.dst, "版本", bytes(img[A_HDR + 0x58:A_HDR + 0x68]).split(b"\0")[0].decode(),
      "A/B 哈希", hA.hex()[:16], "整片 sha256", hashlib.sha256(bytes(img)).hexdigest()[:16])
