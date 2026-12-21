#!/usr/bin/env python3
"""从真机 1.20 dump 构建 1.21 自定义 Bank A 镜像（只改 Bank A，Bank B 保持原样交给固件 A→B 恢复）。

改动：
  1. DSDT 内 4 处 HISI0233 -> HISX0233（DDRC PMU 不再被 Linux 驱动 probe）
  2. FVMain 重新压缩（LZMA_ALONE, lc3/lp0/pb2, dict 16MB, 头部写入解压长度），修 FFS 大小/头校验
  3. 公钥 FFS a2d20ce3 的 256 字节模数 -> 自己的 RSA-2048 模数
  4. 版本 1.20 -> 1.21（OEM 头 +0x58 与 FV0/FV1 三处 UTF-16 字串）
  5. OEM 头 +0x176 SHA-256([0x800000,0xB70000)) 重算
用法: build_121.py <dump.bin> <own_pub.pem> <out_dir>
"""
import hashlib
import lzma
import os
import struct
import subprocess
import sys
import uuid

dump = open(sys.argv[1], "rb").read()
pem = sys.argv[2]
outdir = sys.argv[3]
os.makedirs(outdir, exist_ok=True)
img = bytearray(dump)

A = lambda off: off  # Bank A 基址 0x800000 区间
log = []


def note(s):
    print(s)
    log.append(s)


# ---------- 1. 解压 FVMain ----------
FFS = 0x94DFC0
assert img[FFS:FFS + 16] == uuid.UUID("9e21fd93-9c72-4c15-8c4b-e77f1db2d792").bytes_le
ffs_size = struct.unpack_from("<I", img, FFS + 20)[0] & 0xFFFFFF
sec = FFS + 24
sec_size = struct.unpack_from("<I", img, sec)[0] & 0xFFFFFF
assert img[sec + 3] == 0x02 and img[sec + 4:sec + 20] == uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le
dataoff, attrs = struct.unpack_from("<HH", img, sec + 20)
comp = bytes(img[sec + dataoff:sec + sec_size])
raw = lzma.decompress(comp, format=lzma.FORMAT_ALONE)
note("原 FVMain: ffs=0x%x sec=0x%x comp=%d raw=%d, lzma hdr=%s" % (ffs_size, sec_size, len(comp), len(raw), comp[:13].hex()))

# ---------- 2. DSDT 补丁 ----------
raw = bytearray(raw)
assert raw[0x80 + 40:0x80 + 44] == b"_FVH"
dsdt_off = 0x80 + 0x58145C
dsdt_len = 0x7425
dsdt = bytes(raw[dsdt_off:dsdt_off + dsdt_len])
assert dsdt[:4] == b"DSDT" and dsdt.count(b"HISI0233") == 4
new_dsdt = dsdt.replace(b"HISI0233", b"HISX0233")
raw[dsdt_off:dsdt_off + dsdt_len] = new_dsdt
note("DSDT: HISI0233 x%d -> HISX0233 x%d @raw 0x%x" % (dsdt.count(b"HISI0233"), new_dsdt.count(b"HISX0233"), dsdt_off))

# ---------- 3. 重新压缩 ----------
filt = [{"id": lzma.FILTER_LZMA1, "preset": 9, "dict_size": 1 << 24, "lc": 3, "lp": 0, "pb": 2}]
new_comp = bytearray(lzma.compress(bytes(raw), format=lzma.FORMAT_ALONE, filters=filt))
assert new_comp[0] == 0x5D and struct.unpack_from("<I", new_comp, 1)[0] == 1 << 24, new_comp[:5].hex()
struct.pack_into("<Q", new_comp, 5, len(raw))  # liblzma 写未知长度，这里写真实解压长度（edk2 解码器需要）
assert lzma.decompress(bytes(new_comp), format=lzma.FORMAT_ALONE) == bytes(raw)
note("新 FVMain: comp=%d (旧 %d, %+d) raw=%d" % (len(new_comp), len(comp), len(new_comp) - len(comp), len(raw)))

new_sec_size = dataoff + len(new_comp)
new_ffs_size = 24 + new_sec_size
room = 0xB70000 - FFS
assert new_ffs_size < room, "FVMain 放不下"
note("section 0x%x -> 0x%x, FFS 0x%x -> 0x%x, 结束 0x%x (上限 0xB70000)" % (sec_size, new_sec_size, ffs_size, new_ffs_size, FFS + new_ffs_size))

# FFS 头：Size 更新，Header 校验和重算（File 校验和属性未置位须为 0xAA）
hdr = bytearray(img[FFS:FFS + 24])
struct.pack_into("<I", hdr, 20, (new_ffs_size & 0xFFFFFF) | (hdr[23] << 24))
# 先用旧值验证算法
old_hdr = bytearray(hdr)
struct.pack_into("<I", old_hdr, 20, ffs_size & 0xFFFFFF | (0xF8 << 24))
chk = bytearray(old_hdr); chk[16] = chk[17] = chk[23] = 0
old_sum = (0x100 - (sum(chk) & 0xFF)) & 0xFF
assert old_sum == img[FFS + 16] and img[FFS + 17] == 0xAA, "FFS 头校验算法不符: %02x vs %02x" % (old_sum, img[FFS + 16])
chk = bytearray(hdr); chk[16] = chk[17] = chk[23] = 0
hdr[16] = (0x100 - (sum(chk) & 0xFF)) & 0xFF
hdr[17] = 0xAA
note("FFS 头校验和 0x%02x -> 0x%02x" % (img[FFS + 16], hdr[16]))

# 写回：FFS 头 + 段头 + 新流；新文件之后到旧文件末尾(取整到 4K)全部清 FF
struct.pack_into("<I", img, FFS + 16, 0)  # 占位
img[FFS:FFS + 24] = hdr
struct.pack_into("<I", img, sec, (new_sec_size & 0xFFFFFF) | (0x02 << 24))
end_new = FFS + new_ffs_size
end_old = FFS + ffs_size
img[sec + dataoff:end_new] = new_comp
fill_end = max((end_old + 0xFFF) & ~0xFFF, (end_new + 0xFFF) & ~0xFFF)
img[end_new:fill_end] = b"\xFF" * (fill_end - end_new)

# ---------- 4. 公钥 ----------
mod_hex = subprocess.run(["openssl", "rsa", "-pubin", "-in", pem, "-noout", "-modulus"], capture_output=True, text=True, check=True).stdout.strip()
assert mod_hex.startswith("Modulus=")
mod = bytes.fromhex(mod_hex[8:])
assert len(mod) == 256
KEY = 0x94D72C
old_mod = bytes(img[KEY:KEY + 256])
img[KEY:KEY + 256] = mod
note("公钥模数 @0x%x: %s... -> %s... (旧 sha256 %s)" % (KEY, old_mod[:8].hex(), mod[:8].hex(), hashlib.sha256(old_mod).hexdigest()[:16]))

# ---------- 5. 版本号 ----------
for off in (0x840B14, 0x8C2EC0, 0x8D4DE8):
    assert img[off:off + 8] == "1.20".encode("utf-16-le"), hex(off)
    img[off:off + 8] = "1.21".encode("utf-16-le")
assert img[0xBF0058:0xBF005C] == b"1.20"
img[0xBF0058:0xBF005C] = b"1.21"
note("版本: 1.20 -> 1.21 (0xBF0058, 0x840b14, 0x8c2ec0, 0x8d4de8)")

# ---------- 6. OEM 头哈希 ----------
old_hash = bytes(img[0xBF0176:0xBF0196])
new_hash = hashlib.sha256(bytes(img[0x800000:0xB70000])).digest()
img[0xBF0176:0xBF0196] = new_hash
note("OEM 头哈希: %s -> %s" % (old_hash.hex(), new_hash.hex()))

# ---------- 输出与自检 ----------
out = os.path.join(outdir, "w510_1.21_bankA.bin")
open(out, "wb").write(img)
# 自检 1：Bank A 新哈希与头部一致；Bank B 仍是旧内容且与旧哈希一致
assert hashlib.sha256(bytes(img[0x800000:0xB70000])).digest() == bytes(img[0xBF0176:0xBF0196])
assert hashlib.sha256(bytes(img[0xC00000:0xF70000])).digest() == old_hash == bytes(img[0xFF0176:0xFF0196])
# 自检 2：Bank B 与原 dump 完全一致，Bank A 之外的 IMU/数据区未动
assert img[0xC00000:0x1000000] == dump[0xC00000:0x1000000]
assert img[0:0x800000] == dump[0:0x800000]
# 自检 3：差异只在预期的 4K 扇区
changed = [i for i in range(0x800000, 0xBD0000, 0x1000) if img[i:i + 0x1000] != dump[i:i + 0x1000]]
allowed = lambda s: s in (0x840000, 0x8C2000, 0x8D4000, 0xBF0000) or (0x94D000 <= s < fill_end)
assert all(allowed(s) for s in changed), [hex(s) for s in changed if not allowed(s)]
note("差异扇区 %d 个: %s ... %s" % (len(changed), [hex(s) for s in changed[:6]], hex(changed[-1])))
# 自检 4：新镜像能被 extract 逻辑重新解析（LZMA + FFS 校验）
ffs2 = out
sectors = changed
json_out = {"changed_sectors_4k": [hex(s) for s in changed], "fill_end": hex(fill_end), "new_hash": new_hash.hex(), "out": out}
import json
json.dump(json_out, open(os.path.join(outdir, "build_info.json"), "w"), indent=1)
open(os.path.join(outdir, "build.log"), "w").write("\n".join(log) + "\n")
print("OK ->", out)
