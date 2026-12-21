#!/usr/bin/env python3
"""在当前在片镜像的基础上，改掉 LZMA 压缩的 FVMain 里写死的版本串，整理成可刷写的 16MB 镜像。纯本地操作，不碰真机。

背景：finalize_image.py --pei-strings 只改得到 OEM 头和未压缩的 FV0/FV1。Setup 显示的版本取自压缩 FVMain 里的
字面量：SmbiosMiscDxe（SMBIOS 类型 0 字符串表）和 PlatformSetupDxe（Setup 模块的数据区）。这两处必须解压后改。

用法: build_122.py <base16M.bin> <out16M.bin> --version 1.22 [--date 2026.12.03] [--skip smbios,setup]
      base 用最近一次在片整片读数（接管文档 §5.1：以后一律以当前在片内容为底）。

步骤:
  1. 解压 Bank A 的 FVMain（FFS 9e21fd93 @0x94DFC0，GUID 段 ee4e5898，LZMA_ALONE）
  2. 在解压流里按上下文定位旧版本串，等长替换（新旧都必须是 4 个字符）
  3. 按原参数重压，头里写真实解压长度；更新段/FFS 大小和 FFS 头校验和；新流末尾到旧末尾（取整到 4K）填 FF
  4. 调 finalize_image.py：OEM 头版本/日期、FV0/FV1 的 3 处 UTF-16 串、Bank B = A、重算 Bank 哈希
  5. 自检：新镜像重新解压 == 改过的解压流；压缩流里改动的字节全部落在目标串窗口内；IMU 未动；
     与底片不同的 4K 扇区都在预期范围内
"""
import argparse
import hashlib
import lzma
import os
import re
import struct
import subprocess
import sys
import tempfile
import uuid

FFS = 0x94DFC0
FFS_GUID = uuid.UUID("9e21fd93-9c72-4c15-8c4b-e77f1db2d792").bytes_le
SEC_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le
FVMAIN_LIMIT = 0xB70000          # NVRAM 区起点；OEM 头哈希也只覆盖到这里
BANK = 0x400000                  # Bank B 相对 A 的偏移
A_HDR, NVRAM = 0xBF0000, 0xBD0000
PEI_STRINGS = (0x840B14, 0x8C2EC0, 0x8D4DE8)      # FV0/FV1 里未压缩的 3 处 UTF-16 串（finalize_image.py 负责改）
PEI_SECTORS = {0x840000, 0x8C2000, 0x8D4000}

# 目标串用"紧挨在前面的上下文"定位，不靠偏移
TARGETS = {
    "smbios": ("SmbiosMiscDxe", "Byosoft".encode("utf-16-le") + b"\0\0"),
    "setup": ("PlatformSetupDxe", b"Sha256UpdateEC\0"),
}
FILTER = [{"id": lzma.FILTER_LZMA1, "preset": 9, "dict_size": 1 << 24, "lc": 3, "lp": 0, "pb": 2}]
VER_RE = r"\d\.\d\d"


def unpack_fvmain(img):
    """返回 (ffs_size, sec, sec_size, dataoff, raw)；不满足预期的布局直接断言失败"""
    assert img[FFS:FFS + 16] == FFS_GUID, "0x%x 处不是 FVMain FFS" % FFS
    ffs_size = struct.unpack_from("<I", img, FFS + 20)[0] & 0xFFFFFF
    sec = FFS + 24
    sec_size = struct.unpack_from("<I", img, sec)[0] & 0xFFFFFF
    assert img[sec + 3] == 0x02 and img[sec + 4:sec + 20] == SEC_GUID, "FVMain 的段头不是 LZMA GUID 段"
    assert ffs_size == sec_size + 24, "FFS 里不止一个段，流程不适用"
    dataoff = struct.unpack_from("<H", img, sec + 20)[0]
    comp = bytes(img[sec + dataoff:sec + sec_size])
    raw = lzma.decompress(comp, format=lzma.FORMAT_ALONE)
    assert struct.unpack_from("<Q", comp, 5)[0] == len(raw), "LZMA 头里的解压长度不符"
    return ffs_size, sec, sec_size, dataoff, raw


def ffs_checksum(hdr):
    """EFI_FFS_FILE_HEADER 头校验和：计算时 File 头两个字节和 State 按 0 算"""
    chk = bytearray(hdr)
    chk[16] = chk[17] = chk[23] = 0
    return (0x100 - (sum(chk) & 0xFF)) & 0xFF


def bank_hash(img, hdr):
    base = 0x800000 if hdr == A_HDR else 0x800000 + BANK
    return hashlib.sha256(img[base:base + 0x370000]).digest()


ap = argparse.ArgumentParser()
ap.add_argument("src")
ap.add_argument("dst")
ap.add_argument("--version", required=True, help="如 1.22（必须比在片的新，VersionCheck 要求严格大于）")
ap.add_argument("--old", help="要替换的旧版本串，默认自动识别")
ap.add_argument("--date", help="如 2026.12.03；不给则保留原日期")
ap.add_argument("--skip", default="", help="不改的目标，逗号分隔：smbios,setup")
a = ap.parse_args()

new = a.version
assert re.fullmatch(VER_RE, new), "版本串必须是 4 个字符（N.NN），否则没法等长替换"
new_u16 = new.encode("utf-16-le")
skipped = {s for s in a.skip.split(",") if s}
assert skipped <= set(TARGETS), "--skip 只认 %s" % sorted(TARGETS)

base = open(a.src, "rb").read()
assert len(base) == 0x1000000, "必须是整片 16MB"
img = bytearray(base)

# ---------- 1. 解压 ----------
ffs_size, sec, sec_size, dataoff, raw0 = unpack_fvmain(img)
hdr_old = bytes(img[FFS:FFS + 24])
assert ffs_checksum(hdr_old) == img[FFS + 16] and img[FFS + 17] == 0xAA, "FFS 头校验算法与底片不符"
print("FVMain: FFS 0x%x..0x%x  压缩 %d 字节，解压 %d 字节" % (FFS, FFS + ffs_size, sec_size - dataoff, len(raw0)))

# ---------- 2. 替换 ----------
raw = bytearray(raw0)
windows, curs = [], []
for name, (mod, anchor) in TARGETS.items():
    if name in skipped:
        continue
    hits = [m.end() for m in re.finditer(re.escape(anchor) + rb"(?=(?:..){4}\0\0)", raw0)]
    assert len(hits) == 1, "%s: 上下文命中 %d 次，预期 1 次" % (mod, len(hits))
    off = hits[0]
    cur = raw0[off:off + 8].decode("utf-16-le")
    assert re.fullmatch(VER_RE, cur), "%s: 0x%x 处不是版本串: %r" % (mod, off, cur)
    raw[off:off + 8] = new_u16
    windows.append((off, off + 8))
    curs.append(cur)
    print("  %-16s 解压流 0x%06x  L\"%s\" -> L\"%s\"" % (mod, off, cur, new))
assert windows, "没有可改的目标（--skip 把两个都跳过了）"
assert len(set(curs)) == 1, "两处旧版本不一致: %s" % curs
old = curs[0]
assert a.old in (None, old), "旧版本是 %s，不是 --old %s" % (old, a.old)

# ---------- 3. 重压 ----------
new_comp = bytearray(lzma.compress(bytes(raw), format=lzma.FORMAT_ALONE, filters=FILTER))
assert new_comp[0] == 0x5D and struct.unpack_from("<I", new_comp, 1)[0] == 1 << 24, "LZMA 头与原流参数不符"
struct.pack_into("<Q", new_comp, 5, len(raw))      # liblzma 写未知长度；edk2 解码器需要真实长度
assert lzma.decompress(bytes(new_comp), format=lzma.FORMAT_ALONE) == bytes(raw)
new_sec_size = dataoff + len(new_comp)
new_ffs_size = 24 + new_sec_size
assert FFS + new_ffs_size <= FVMAIN_LIMIT, "FVMain 放不下"
print("重压: %d -> %d 字节 (%+d)  FFS 末尾 0x%x -> 0x%x (上限 0x%x)" % (
    sec_size - dataoff, len(new_comp), len(new_comp) - (sec_size - dataoff),
    FFS + ffs_size, FFS + new_ffs_size, FVMAIN_LIMIT))

hdr = bytearray(hdr_old)
struct.pack_into("<I", hdr, 20, (new_ffs_size & 0xFFFFFF) | (hdr[23] << 24))
hdr[16] = ffs_checksum(hdr)
hdr[17] = 0xAA
img[FFS:FFS + 24] = hdr
struct.pack_into("<I", img, sec, (new_sec_size & 0xFFFFFF) | (img[sec + 3] << 24))
end_new, end_old = FFS + new_ffs_size, FFS + ffs_size
img[sec + dataoff:end_new] = new_comp
fill_end = max((end_old + 0xFFF) & ~0xFFF, (end_new + 0xFFF) & ~0xFFF)
img[end_new:fill_end] = b"\xFF" * (fill_end - end_new)

# ---------- 4. 定稿 ----------
here = os.path.dirname(os.path.abspath(__file__))
with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f:
    f.write(img)
    tmp = f.name
try:
    cmd = [sys.executable, "-I", os.path.join(here, "finalize_image.py"), tmp, a.dst, "--version", new, "--pei-strings"]
    if a.date:
        cmd += ["--date", a.date]
    subprocess.run(cmd, check=True)
finally:
    os.unlink(tmp)

# ---------- 5. 自检 ----------
out = open(a.dst, "rb").read()
_, _, _, _, raw2 = unpack_fvmain(out)
assert raw2 == bytes(raw), "新镜像重新解压的结果与预期不符"
diffs = [i for i in range(len(raw2)) if raw2[i] != raw0[i]]
assert all(any(lo <= i < hi for lo, hi in windows) for i in diffs), "压缩流里有目标串以外的改动"
assert bytes(raw2).count(old.encode("utf-16-le")) == len(skipped & set(TARGETS)), "压缩流里旧版本串的剩余数量不对"

assert out[0:0x800000] == base[0:0x800000], "IMU/数据区被动了"
assert out[NVRAM:A_HDR] == base[NVRAM:A_HDR] and out[0xBFF000:0xC00000] == base[0xBFF000:0xC00000], \
    "Bank A 的 NVRAM/DMI 被动了（只有 OEM 头页该变）"
assert out[A_HDR:A_HDR + 0x1000] == out[A_HDR + BANK:A_HDR + BANK + 0x1000], "两份 OEM 头不一致"
assert out[A_HDR + 0x58:A_HDR + 0x68].split(b"\0")[0].decode() == new
assert out[0x800000:A_HDR] == out[0x800000 + BANK:A_HDR + BANK] and out[0xBFF000:0xC00000] == out[0xBFF000 + BANK:0xC00000 + BANK], \
    "Bank B 不是 A 的镜像"
for hdr in (A_HDR, A_HDR + BANK):
    assert bank_hash(out, hdr) == out[hdr + 0x176:hdr + 0x196], "0x%x 处的 Bank 哈希不对" % hdr
for off in PEI_STRINGS:
    assert out[off:off + 8] == new_u16 and out[off + BANK:off + 8 + BANK] == new_u16, "0x%x 处的 UTF-16 串没改到" % off

# Bank A 只允许这些扇区变：3 处 UTF-16 串、FVMain（含末尾取整）、OEM 头页。Bank B 整体是 A 的镜像，它的
# NVRAM/DMI 会跟着 A 变（在片时只有 A 的 NVRAM 在被固件更新），这些单列出来看。
allowed_a = PEI_SECTORS | {A_HDR} | set(range(0x94D000, fill_end, 0x1000))
changed = [s for s in range(0x800000, 0x1000000, 0x1000) if out[s:s + 0x1000] != base[s:s + 0x1000]]
b_follow = [s for s in changed if s >= 0xC00000 and (NVRAM <= s - BANK < A_HDR + 0x1000 or s >= 0xFFF000)]
bad = [hex(s) for s in changed if s not in b_follow and not (s in allowed_a or s - BANK in allowed_a)]
assert not bad, "预期之外的差异扇区: %s" % bad
b_follow = [hex(s) for s in b_follow]
print("自检通过: 解压流改动 %d 字节，全在目标串窗口 %s 内" % (len(diffs), [(hex(lo), hex(hi)) for lo, hi in windows]))
print("  与底片不同的 4K 扇区 %d 个: %s .. %s%s" % (len(changed), hex(changed[0]), hex(changed[-1]),
      ("；其中 Bank B 的 NVRAM/DMI 跟随 A 镜像而变: %s" % b_follow) if b_follow else ""))
print("  版本 %s -> %s；Bank 哈希 %s；整片 sha256 %s" % (old, new, bank_hash(out, A_HDR).hex(), hashlib.sha256(out).hexdigest()))
