#!/usr/bin/env python3
"""由 w510_1.21_bankA.bin 生成整片 16MB 刷写镜像：Bank B = Bank A 的镜像（与 RecoveryBIOS 的 A→B 复制一致），
B 的 OEM 头版本/哈希、DMI 都与 A 相同；IMU 分区、0x400000-0x7FFFFF、按机数据区保持 dump 原样。
用法: build_full.py <bankA.bin> <dump.bin> <out.bin>"""
import hashlib, struct, sys

a = bytearray(open(sys.argv[1], "rb").read()[:0x1000000])
d = open(sys.argv[2], "rb").read()[:0x1000000]
assert len(a) == 0x1000000 and len(d) == 0x1000000

# B 代码+NVRAM+（到 OEM 头之前）= A 的对应区域
a[0xC00000:0xFF0000] = a[0x800000:0xBF0000]
# B 的 OEM 头 = A 的头（版本 1.21；哈希字段针对 B 代码，与 A 代码相同故一致）
a[0xFF0000:0xFF0FFF] = a[0xBF0000:0xBF0FFF]
# B 的 DMI = A 的 DMI（RecoveryBIOS 也是这样覆盖的）
a[0xFFF000:0x1000000] = a[0xBFF000:0xC00000]

# 自检
hA = hashlib.sha256(bytes(a[0x800000:0xB70000])).digest()
hB = hashlib.sha256(bytes(a[0xC00000:0xF70000])).digest()
assert hA == bytes(a[0xBF0176:0xBF0196]) == hB == bytes(a[0xFF0176:0xFF0196]), "哈希不一致"
assert a[0x800000:0xBF0000] == a[0xC00000:0xFF0000]
assert a[0xBF0000:0xBF1000] == a[0xFF0000:0xFF1000]
assert a[0xBFF000:0xC00000] == a[0xFFF000:0x1000000]
assert a[0:0x800000] == d[0:0x800000], "IMU/数据区被动了"
assert a[0xBF0058:0xBF005C] == b'1.21' and a[0xFF0058:0xFF005C] == b'1.21'
assert a[0x780000:0x780004] == b'\xff\xff\xff\xff', "标记区应为空"
# DSDT 补丁与公钥在两份 Bank 里都在
assert a[0x94D72C:0x94D82C] == a[0xD4D72C:0xD4D82C]
out = sys.argv[3]
open(out, 'wb').write(a)
print("OK ->", out, "sha256:", hashlib.sha256(bytes(a)).hexdigest())
print("Bank A/B 代码哈希:", hA.hex())
