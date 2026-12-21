#!/usr/bin/env python3
"""在当前在片镜像的基础上补 BL31 的 MPAM 初始化，版本号升一级，整理成可刷写的 16MB 镜像。纯本地操作，不碰真机。

背景：鲲鹏 920（Hi1620）的 CPU 支持 MPAM（内存分区与监控），但原厂固件的 BL31 没有把 MPAM3_EL3 的使能位
（MPAMEN，bit 63）置起来。按 ARM 的规定这一步由 EL3 固件负责；没做的话，Linux 6.13 起的内核（编了
CONFIG_ARM64_MPAM）在极早期访问 MPAM 寄存器就会掉进未处理的 EL3 异常，只能靠内核参数 arm64.nompam 绕开。
做法照 https://github.com/dixyes/d920s10 的 patch_bl.c（同平台固件，思路相同，补丁位置由本脚本自己在镜像里找）：
  - BL31 在 FIP 包（0xBA0000，魔数 0x12345678AA640001）里，条目 UUID 47d4086d-4cfe-9846-9b95-2950cbdd5a00
  - EL3 初始化序列 `msr DAIFClr,#4 ; mov x0,#0 ; msr CPTR_EL3,x0` 有两处（冷启动入口、热启动入口各一处），
    把其中的 `mov x0,#0` 换成 `bl <stub>`
  - stub 放在 BL31 里一段用不着的只读文本上（"Unhandled Interrupt Exception in EL3.\\n"）：
        mov x0, #0x8000 ; lsl x0, x0, #48        -> x0 = 0x8000000000000000
        msr MPAM3_EL3, x0                        -> MPAMEN = 1
        isb ; mov x0, #0 ; ret                   -> 回到原流程，x0 仍是原来的 0
用法: build_124.py <base16M.bin> <out16M.bin> --version 1.24 [--app-version-from 1.23] [--build-date ...] [--build-time ...]
      base 用最近一次在片整片读数。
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
import time
import uuid

FFS = 0x94DFC0
FFS_GUID = uuid.UUID("9e21fd93-9c72-4c15-8c4b-e77f1db2d792").bytes_le
SEC_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le
BANK = 0x400000
A_HDR = 0xBF0000
PEI_STRINGS = (0x840B14, 0x8C2EC0, 0x8D4DE8)
PEI_BDATE, PEI_BTIME = 0x8C2EAB, 0x8C2EB7
PEI_SECTORS = {0x840000, 0x8C2000, 0x8D4000}
FIP = 0xBA0000                                    # Bank A 里的 FIP 包；Bank B 的由定稿脚本镜像
FIP_MAGIC = 0x12345678AA640001
BL31_UUID = uuid.UUID("47d4086d-4cfe-9846-9b95-2950cbbd5a00").bytes       # FIP 条目里的 UUID 是原样字节序（不是小端混合序）
INIT_SEQ = bytes.fromhex("ff4403d5" "000080d2" "40111ed5")    # msr DAIFClr,#4 ; mov x0,#0 ; msr CPTR_EL3,x0
STUB_TEXT = (bytes.fromhex("000090d2")            # mov x0, #0x8000
             + bytes.fromhex("003c50d3")          # lsl x0, x0, #48
             + bytes.fromhex("00a51ed5")          # msr S3_6_C10_C5_0 (MPAM3_EL3), x0
             + bytes.fromhex("df3f03d5")          # isb
             + bytes.fromhex("000080d2")          # mov x0, #0
             + bytes.fromhex("c0035fd6"))         # ret
STUB_HOME = b"Unhandled Interrupt Exception in EL3.\n"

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


def find_bl31(img):
    """按 FIP 头找 BL31：(FIP 绝对偏移, BL31 绝对偏移, 大小)"""
    assert struct.unpack_from("<Q", img, FIP)[0] == FIP_MAGIC, "0x%x 处没有 FIP 头（魔数不对）" % FIP
    for n in range(16):
        uuid_, off, size, _flags = struct.unpack_from("<16sQQQ", img, FIP + 16 + 40 * n)
        if uuid_ == b"\0" * 16:
            break
        if uuid_ == BL31_UUID:
            return FIP + off, size
    raise AssertionError("FIP 里没有 BL31 条目")


def patch_bl31(img):
    """就地给 Bank A 的 BL31 打 MPAM 使能补丁。返回改动说明（供自检）"""
    bl31, size = find_bl31(img)
    blob = bytes(img[bl31:bl31 + size])
    sites = [m.start() for m in re.finditer(re.escape(INIT_SEQ), blob)]
    assert len(sites) == 2, "BL31 里找到 %d 处初始化序列，预期 2 处" % len(sites)
    homes = [m.start() for m in re.finditer(re.escape(STUB_HOME), blob)]
    assert len(homes) == 1, "BL31 里找到 %d 处存放补丁的文本，预期 1 处" % len(homes)
    home = homes[0] & ~3                     # 对齐到 4 字节
    assert home + len(STUB_TEXT) <= homes[0] + len(STUB_HOME) + 8, "存放补丁的文本不够长"
    patched = bytearray(blob)
    for s in sites:
        assert s + 4 + 4 <= len(blob)
        off = (home - (s + 4)) // 4
        assert (home - (s + 4)) % 4 == 0 and -(1 << 25) <= off < (1 << 25), "bl 跳转距离超范围"
        ins = 0x94000000 | (off & 0x3FFFFFF)
        struct.pack_into("<I", patched, s + 4, ins)
    patched[home:home + len(STUB_TEXT)] = STUB_TEXT
    img[bl31:bl31 + size] = patched
    diff = [i for i in range(size) if patched[i] != blob[i]]
    allowed = set(range(home, home + len(STUB_TEXT)))
    for s in sites:
        allowed |= set(range(s + 4, s + 8))
    assert set(diff) <= allowed, "BL31 里有补丁范围之外的改动"
    print("BL31 @0x%x 大小 0x%x：初始化序列在 +0x%x、+0x%x；补丁 %d 字节放在 +0x%x（原文本 %.40r）；共改 %d 字节" % (
        bl31, size, sites[0], sites[1], len(STUB_TEXT), home, blob[homes[0]:homes[0] + 37], len(diff)))
    return bl31, size, sites, home


ap = argparse.ArgumentParser()
ap.add_argument("src")
ap.add_argument("dst")
ap.add_argument("--version", required=True, help="如 1.24（必须比在片的新，VersionCheck 要求严格大于）")
ap.add_argument("--old", help="要替换的旧版本串，默认自动识别")
ap.add_argument("--build-date", help="写进固件的构建日期，如 'Dec 03 2026'（Mon DD YYYY）；不给则取构建当天")
ap.add_argument("--build-time", help="写进固件的构建时间 HH:MM:SS；不给则取构建时刻")
a = ap.parse_args()

new = a.version
assert re.fullmatch(VER_RE, new), "版本串必须是 4 个字符（N.NN），否则没法等长替换"
new_u16 = new.encode("utf-16-le")
build_date = a.build_date or time.strftime("%b %d %Y")
build_time = a.build_time or time.strftime("%H:%M:%S")
assert re.fullmatch(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [0-3]\d (19|20)\d\d", build_date), "--build-date 的格式不对"
assert re.fullmatch(r"[0-2]\d:[0-5]\d:[0-5]\d", build_time), "--build-time 的格式不对"
a.date = time.strftime("%Y.%m.%d", time.strptime(build_date, "%b %d %Y"))

base = open(a.src, "rb").read()
assert len(base) == 0x1000000, "必须是整片 16MB"
img = bytearray(base)

# ---------- 1. 解压 FVMain，改版本串 ----------
ffs_size, sec, sec_size, dataoff, raw0 = unpack_fvmain(img)
hdr_old = bytes(img[FFS:FFS + 24])
assert ffs_checksum(hdr_old) == img[FFS + 16] and img[FFS + 17] == 0xAA, "FFS 头校验算法与底片不符"
print("FVMain: FFS 0x%x..0x%x  压缩 %d 字节，解压 %d 字节" % (FFS, FFS + ffs_size, sec_size - dataoff, len(raw0)))
raw = bytearray(raw0)
windows, curs = [], []
for name, (mod, anchor) in TARGETS.items():
    hits = [m.end() for m in re.finditer(re.escape(anchor) + rb"(?=(?:..){4}\0\0)", raw0)]
    assert len(hits) == 1, "%s: 上下文命中 %d 次，预期 1 次" % (mod, len(hits))
    off = hits[0]
    cur = raw0[off:off + 8].decode("utf-16-le")
    assert re.fullmatch(VER_RE, cur), "%s: 0x%x 处不是版本串: %r" % (mod, off, cur)
    raw[off:off + 8] = new_u16
    windows.append((off, off + 8))
    curs.append(cur)
    print("  %-16s 解压流 0x%06x  L\"%s\" -> L\"%s\"" % (mod, off, cur, new))
old = curs[0]
assert len(set(curs)) == 1 and old != new, "两处旧版本不一致或没有变化: %s" % curs
assert a.old in (None, old), "旧版本是 %s，不是 --old %s" % (old, a.old)

# ---------- 2. 重压 FVMain ----------
new_comp = bytearray(lzma.compress(bytes(raw), format=lzma.FORMAT_ALONE, filters=FILTER))
assert new_comp[0] == 0x5D and struct.unpack_from("<I", new_comp, 1)[0] == 1 << 24, "LZMA 头与原流参数不符"
struct.pack_into("<Q", new_comp, 5, len(raw))      # liblzma 写未知长度；edk2 解码器需要真实长度
assert lzma.decompress(bytes(new_comp), format=lzma.FORMAT_ALONE) == bytes(raw)
new_sec_size = dataoff + len(new_comp)
new_ffs_size = 24 + new_sec_size
assert FFS + new_ffs_size <= 0xB70000, "FVMain 放不下"
print("重压: %d -> %d 字节 (%+d)  FFS 末尾 0x%x -> 0x%x" % (sec_size - dataoff, len(new_comp),
      len(new_comp) - (sec_size - dataoff), FFS + ffs_size, FFS + new_ffs_size))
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

# ---------- 3. BL31 的 MPAM 使能补丁（只改 Bank A，定稿脚本会把 Bank B 做成 A 的镜像）----------
assert base[FIP + 16:FIP + 16 + 40 * 3] == base[FIP + BANK + 16:FIP + BANK + 16 + 40 * 3], "底片里两份 Bank 的 FIP 条目表不一致"
bl31, bl31_size, sites, home = patch_bl31(img)

# ---------- 4. 构建日期/时间（只改 Bank A，定稿脚本会把 Bank B 做成 A 的镜像）----------
assert re.fullmatch(rb"[A-Z][a-z]{2} [0-3]\d (19|20)\d\d\0", base[PEI_BDATE:PEI_BDATE + 12]), "底片里的日期串不在预期位置"
img[PEI_BDATE:PEI_BDATE + 11] = build_date.encode()
img[PEI_BTIME:PEI_BTIME + 8] = build_time.encode()
print("构建日期时间: \"%s\" \"%s\"" % (build_date, build_time))

# ---------- 5. 定稿 ----------
here = os.path.dirname(os.path.abspath(__file__))
with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f:
    f.write(img)
    tmp = f.name
try:
    cmd = [sys.executable, "-I", os.path.join(here, "finalize_image.py"), tmp, a.dst, "--version", new, "--pei-strings", "--date", a.date]
    subprocess.run(cmd, check=True)
finally:
    os.unlink(tmp)

# ---------- 6. 自检 ----------
out = open(a.dst, "rb").read()
_, _, _, _, raw2 = unpack_fvmain(out)
assert raw2 == bytes(raw), "新镜像重新解压的结果与预期不符"
diffs = [i for i in range(len(raw2)) if raw2[i] != raw0[i]]
assert all(any(lo <= i < hi for lo, hi in windows) for i in diffs), "压缩流里有目标串以外的改动"
assert out[FIP + BANK:FIP + BANK + 0x10000] == out[FIP:FIP + 0x10000], "Bank B 的 FIP/BL31 不是 A 的镜像"
# BL31：反着验证——把补丁撤掉必须还原成底片
chk = bytearray(out[bl31:bl31 + bl31_size])
for s in sites:
    struct.pack_into("<I", chk, s + 4, 0xD2800000)
chk[home:home + len(STUB_HOME)] = STUB_HOME + b"\0" * (len(STUB_TEXT) - len(STUB_HOME))
assert bytes(chk) == base[bl31:bl31 + bl31_size], "撤销补丁后和底片不一致：BL31 里有补丁范围之外的改动"
# 补丁自身的正确性：两条 bl 的目标就是补丁；补丁的字节就是设计的那几条指令
for s in sites:
    ins = struct.unpack_from("<I", out, bl31 + s + 4)[0]
    assert ins >> 26 == 0b100101, "不是 bl 指令"
    imm = ins & 0x3FFFFFF
    if imm & (1 << 25):
        imm -= 1 << 26
    assert bl31 + s + 4 + imm * 4 == bl31 + home, "bl 的目标不是补丁"
assert out[bl31 + home:bl31 + home + len(STUB_TEXT)] == STUB_TEXT, "补丁字节不对"

assert out[0:0x800000] == base[0:0x800000], "IMU/数据区被动了"
assert out[0xBD0000:A_HDR] == base[0xBD0000:A_HDR] and out[0xBFF000:0xC00000] == base[0xBFF000:0xC00000], "Bank A 的 NVRAM/DMI 被动了"
assert out[A_HDR:A_HDR + 0x1000] == out[A_HDR + BANK:A_HDR + BANK + 0x1000], "两份 OEM 头不一致"
assert out[A_HDR + 0x58:A_HDR + 0x68].split(b"\0")[0].decode() == new
assert out[0x800000:A_HDR] == out[0x800000 + BANK:A_HDR + BANK] and out[0xBFF000:0xC00000] == out[0xBFF000 + BANK:0xC00000 + BANK], "Bank B 不是 A 的镜像"
for hdr in (A_HDR, A_HDR + BANK):
    assert bank_hash(out, hdr) == out[hdr + 0x176:hdr + 0x196], "0x%x 处的 Bank 哈希不对" % hdr
for off in PEI_STRINGS:
    assert out[off:off + 8] == new_u16 and out[off + BANK:off + 8 + BANK] == new_u16, "0x%x 处的 UTF-16 串没改到" % off
assert out[PEI_BDATE:PEI_BDATE + 11] == build_date.encode() and out[PEI_BTIME:PEI_BTIME + 8] == build_time.encode()
assert out[A_HDR + 0x68:A_HDR + 0x74].split(b"\0")[0].decode() == a.date, "OEM 头日期和构建日期不是同一天"

bl_sectors = {s & ~0xFFF for s in (bl31 + sites[0], bl31 + sites[1], bl31 + home)}
allowed_a = PEI_SECTORS | {A_HDR} | set(range(0x94D000, fill_end, 0x1000)) | bl_sectors
changed = [s for s in range(0x800000, 0x1000000, 0x1000) if out[s:s + 0x1000] != base[s:s + 0x1000]]
b_follow = [s for s in changed if s >= 0xC00000 and (0xBD0000 <= s - BANK < A_HDR + 0x1000 or s >= 0xFFF000)]
bad = [hex(s) for s in changed if s not in b_follow and not (s in allowed_a or s - BANK in allowed_a)]
assert not bad, "预期之外的差异扇区: %s" % bad
print("自检通过: 解压流改动 %d 字节，全在版本串窗口内；BL31 改动 %d 字节，涉及扇区 %s（Bank B 同步镜像）" % (
    len(diffs), sum(1 for i in range(bl31_size) if out[bl31 + i] != base[bl31 + i]), " ".join(hex(s) for s in sorted(bl_sectors))))
print("  版本 %s -> %s；Bank 哈希 %s；整片 sha256 %s" % (old, new, bank_hash(out, A_HDR).hex(), hashlib.sha256(out).hexdigest()))
