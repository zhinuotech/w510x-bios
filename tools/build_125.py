#!/usr/bin/env python3
"""在当前在片镜像的基础上，把 W510FdtStub（一个 DXE 驱动：发布最小设备树配置表）作为一个 FFS 文件加进 LZMA 压缩的
FVMain，版本号升一级，整理成可刷写的 16MB 镜像。纯本地操作，不碰真机。

这是 build_123.py 的推广：1.23 那次加的是应用程序（type 0x09，由启动管理器加载），这次加的是 DXE 驱动
（type 0x07，开机时由 DXE 调度器自动执行）。1.23 把内层 FV 加长到了块大小（0x40）的整数倍，末尾可能有 0xFF 填充，
所以这次先去掉尾部填充，再追加文件，然后重新对齐。

用法: build_125.py <base16M.bin> <out16M.bin> --driver tools/fdtstub/w510fdtstub.efi --version 1.25 [--date 2026.12.03]
      base 用最近一次在片整片读数。

步骤:
  1. 解压 Bank A 的 FVMain：解压流 = [type 0x19 段 0x7c 字节][type 0x17 固件区映像段，内容是内层 FV]
  2. 解压流里按上下文定位版本串，等长替换（同 build_122.py）
  3. 内层 FV 原有文件末尾追加 FFS 文件（type 0x07 驱动 = PE32 段 + UI 段，不带 DEPEX：DXE 调度器第一轮就执行它），填 0xFF
     到 0x40 的整数倍，改 FV 长度/块表/头校验
  4. 按原参数重压，头里写真实解压长度；更新段/FFS 大小和 FFS 头校验和；新流末尾到旧末尾（取整到 4K）填 FF
  5. 调 finalize_image.py：OEM 头版本/日期、FV0/FV1 的 3 处 UTF-16 串、Bank B = A、重算 Bank 哈希
  6. 自检：重新解压 == 预期；逐段、逐文件和原来的比对（原有文件只有版本串那两个窗口不同）；
     新文件的 PE 内容就是给定的 .efi，PE 头的子系统是 0x0B（DXE 驱动），只有 PE32 和 UI 两段；FV 头校验、块表都对；
     IMU 未动；与底片不同的 4K 扇区都在预期范围内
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
FVMAIN_LIMIT = 0xB70000          # NVRAM 区起点；OEM 头哈希也只覆盖到这里
BANK = 0x400000                  # Bank B 相对 A 的偏移
A_HDR, NVRAM = 0xBF0000, 0xBD0000
PEI_STRINGS = (0x840B14, 0x8C2EC0, 0x8D4DE8)      # FV0/FV1 里未压缩的 3 处 UTF-16 串（finalize_image.py 负责改）
PEI_SECTORS = {0x840000, 0x8C2000, 0x8D4000}
# 构建日期和时间的源头：PEI 模块里编译器写死的 __DATE__ "May 21 2020" 和 __TIME__ "09:21:59"（等长替换）。
# Setup 和 SMBIOS 显示的 05/21/2020、开机日志里的 "built at" 都是固件运行时从它们换算的；镜像里再没有别的日期串。
PEI_BDATE, PEI_BTIME = 0x8C2EAB, 0x8C2EB7

# 驱动在固件里的身份：FFS 文件的 GUID 和 UI 段里的名字（extract_fv.py 按名字归档，verify_image.py 用它认这个模块）
DRV_GUID = uuid.UUID("b1d1151a-5be6-40f4-8868-f9be998eb358").bytes_le
DRV_NAME = "W510FdtStub"
DRV_FILE_TYPE = 0x07              # EFI_FV_FILETYPE_DRIVER
DRV_SUBSYSTEM = 0x0B              # EFI_IMAGE_SUBSYSTEM_EFI_BOOT_SERVICE_DRIVER；0x0A 是应用程序，调度器不会执行
DRV_STATE = 0xF8                  # 和这个 FV 里现有文件的写法一致（擦除极性 1 时有效状态位取反）
# 不带 DEPEX。试过"DEPEX 等 SimpleFileSystem"想让驱动晚点执行，但 edk2 的调度器只在新的固件区出现时才重新评估没满足的
# DEPEX，某个协议后来装上了并不会重跑调度器：第一轮里这个协议要是还没有，驱动就永远不执行（QEMU/AAVMF 里能跑是因为
# AAVMF 自带把固件区暴露成 SimpleFileSystem 的驱动）。驱动只用 Boot Services（分配内存、装配置表），DXE 一开始就能跑，
# 所以干脆不带 DEPEX。QEMU 实测见 tools/fdtstub/aavmf_test.py。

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


def section(payload, stype):
    assert len(payload) + 4 < 0xFFFFFF and (len(payload) + 4) % 4 == 0, "段大小必须是 4 的倍数且小于 16MB"
    return (len(payload) + 4).to_bytes(3, "little") + bytes([stype]) + payload


def pe_subsystem(pe):
    """读 PE32+ 头里的 Subsystem；不是 arm64 PE 就断言失败"""
    lfanew = struct.unpack_from("<I", pe, 0x3C)[0]
    opt = lfanew + 4 + 20
    assert pe[:2] == b"MZ" and pe[lfanew:lfanew + 4] == b"PE\0\0" and struct.unpack_from("<H", pe, lfanew + 4)[0] == 0xAA64, \
        "不是 arm64 的 PE 文件"
    assert struct.unpack_from("<H", pe, opt)[0] == 0x20B, "不是 PE32+"
    return struct.unpack_from("<H", pe, opt + 68)[0]


def make_driver_file(pe):
    """驱动的 FFS 文件：type 0x07 驱动，PE32 段 + UI 段（和这个 FV 里的文件一样不带文件校验和）"""
    assert len(pe) % 4 == 0, "PE 大小不是 4 的倍数"
    assert pe_subsystem(pe) == DRV_SUBSYSTEM, "PE 的子系统不是 DXE 驱动（0x0B），调度器不会执行它"
    ui = DRV_NAME.encode("utf-16-le") + b"\0\0"
    ui += b"\0" * (-len(ui) % 4)
    body = section(pe, 0x10) + section(ui, 0x15)
    hdr = bytearray(24)
    hdr[0:16] = DRV_GUID
    hdr[17] = 0xAA                                   # 属性里没有"带校验和"，这一字节必须是 0xAA
    hdr[18] = DRV_FILE_TYPE
    hdr[19] = 0x00
    hdr[20:23] = (24 + len(body)).to_bytes(4, "little")[:3]
    hdr[23] = DRV_STATE
    hdr[16] = ffs_checksum(hdr)
    return bytes(hdr) + body


def fv_split(raw):
    """解压流 → (前导段们, 内层 FV 映像段头偏移)。这里只认 [一个 0x19 段][一个 0x17 段] 这种布局"""
    o = 0
    first = []
    while o + 4 <= len(raw):
        size = struct.unpack_from("<I", raw, o)[0] & 0xFFFFFF
        stype = raw[o + 3]
        if stype == 0x17:
            assert o + size == len(raw), "0x17 段不是解压流的最后一段"
            return b"".join(first), o
        assert size >= 4 and stype == 0x19, "解压流开头不是预期的 0x19 段"
        first.append(bytes(raw[o:o + ((size + 3) & ~3)]))
        o = (o + size + 3) & ~3
    raise AssertionError("解压流里没有 0x17 固件区映像段")


def fv_files(fv):
    """走一遍 FV 里的文件：返回 [(偏移, 大小, 类型, GUID 字节)]"""
    flen = struct.unpack_from("<Q", fv, 32)[0]
    hdrlen = struct.unpack_from("<H", fv, 48)[0]
    assert fv[40:44] == b"_FVH", "内层 FV 签名不对"
    assert sum(struct.unpack_from("<%dH" % (hdrlen // 2), fv[:hdrlen])) & 0xFFFF == 0, "内层 FV 头校验不对"
    off, out = hdrlen, []
    while off + 24 <= flen:
        if fv[off:off + 24] == b"\xff" * 24:
            break
        size = struct.unpack_from("<I", fv, off + 20)[0] & 0xFFFFFF
        assert size >= 24 and off + size <= flen, "0x%x 处的文件大小异常" % off
        out.append((off, size, fv[off + 18], bytes(fv[off:off + 16])))
        off = (off + size + 7) & ~7
    return out, flen


def bank_hash(img, hdr):
    base = 0x800000 if hdr == A_HDR else 0x800000 + BANK
    return hashlib.sha256(img[base:base + 0x370000]).digest()


ap = argparse.ArgumentParser()
ap.add_argument("src")
ap.add_argument("dst")
ap.add_argument("--driver", required=True, help="要加进固件的 DXE 驱动（.efi，子系统 0x0B）")
ap.add_argument("--version", required=True, help="如 1.25（必须比在片的新，VersionCheck 要求严格大于）")
ap.add_argument("--date", help="如 2026.12.03；不给则取 --build-date 同一天")
ap.add_argument("--build-date", help="写进固件的构建日期，如 'Dec 03 2026'（Mon DD YYYY）；不给则取构建当天")
ap.add_argument("--build-time", help="写进固件的构建时间 HH:MM:SS；不给则取构建时刻")
a = ap.parse_args()
build_date = a.build_date or time.strftime("%b %d %Y")
build_time = a.build_time or time.strftime("%H:%M:%S")
assert re.fullmatch(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [0-3]\d (19|20)\d\d", build_date), "--build-date 的格式不对"
assert re.fullmatch(r"[0-2]\d:[0-5]\d:[0-5]\d", build_time), "--build-time 的格式不对"
a.date = a.date or time.strftime("%Y.%m.%d", time.strptime(build_date, "%b %d %Y"))

new = a.version
assert re.fullmatch(VER_RE, new), "版本串必须是 4 个字符（N.NN），否则没法等长替换"
new_u16 = new.encode("utf-16-le")
pe = open(a.driver, "rb").read()
assert len(pe) % 4 == 0 and len(pe) < 0xF00000, "驱动不是 PE 文件，或大小不是 4 的倍数"
drv_sha = hashlib.sha256(pe).hexdigest()

base = open(a.src, "rb").read()
assert len(base) == 0x1000000, "必须是整片 16MB"
img = bytearray(base)

# ---------- 1. 解压 ----------
ffs_size, sec, sec_size, dataoff, raw0 = unpack_fvmain(img)
hdr_old = bytes(img[FFS:FFS + 24])
assert ffs_checksum(hdr_old) == img[FFS + 16] and img[FFS + 17] == 0xAA, "FFS 头校验算法与底片不符"
lead0, fvo0 = fv_split(raw0)
fv0 = bytes(raw0[fvo0 + 4:])
files0, flen0 = fv_files(fv0)
print("FVMain: FFS 0x%x..0x%x  压缩 %d 字节，解压 %d 字节；内层 FV @解压流 0x%x，长度 0x%x，文件 %d 个" % (
    FFS, FFS + ffs_size, sec_size - dataoff, len(raw0), fvo0, flen0, len(files0)))
end0 = files0[-1][0] + files0[-1][1]                 # 原有文件的末尾；到 FV 末尾只能是对齐用的 0xFF
assert end0 <= flen0 and flen0 - end0 < 0x40 and set(fv0[end0:flen0]) <= {0xFF}, \
    "内层 FV 末尾不只有 0xFF 填充，和预期的布局不同"
print("内层 FV 末尾原有文件结束于 0x%x，其后 %d 字节填充" % (end0, flen0 - end0))
print("FVMain 之后到 0x%x 的空位 %d 字节，全空 = %s" % (FVMAIN_LIMIT, FVMAIN_LIMIT - FFS - ffs_size,
      set(img[FFS + ffs_size:FVMAIN_LIMIT]) == {0xFF}))

# ---------- 2. 版本串 ----------
fv = bytearray(fv0)
windows, curs = [], []
for name, (mod, anchor) in TARGETS.items():
    hits = [m.end() for m in re.finditer(re.escape(anchor) + rb"(?=(?:..){4}\0\0)", fv0)]
    assert len(hits) == 1, "%s: 上下文命中 %d 次，预期 1 次" % (mod, len(hits))
    off = hits[0]
    cur = fv0[off:off + 8].decode("utf-16-le")
    assert re.fullmatch(VER_RE, cur), "%s: 0x%x 处不是版本串: %r" % (mod, off, cur)
    fv[off:off + 8] = new_u16
    windows.append((off, off + 8))
    curs.append(cur)
    print("  %-16s 解压流 0x%06x  L\"%s\" -> L\"%s\"" % (mod, off + fvo0 + 4, cur, new))
old = curs[0]
assert len(set(curs)) == 1, "两处旧版本不一致: %s" % curs
assert old != new, "版本串没有变化"

# ---------- 3. 追加文件并加长 FV ----------
drv_file = make_driver_file(pe)
hdrlen0 = struct.unpack_from("<H", fv, 48)[0]
num_blocks_old, block = struct.unpack_from("<II", fv, 56)
assert hdrlen0 == 72 and struct.unpack_from("<II", fv, 64) == (0, 0) and num_blocks_old * block == flen0, \
    "内层 FV 的块表不是预期的\"一项 + 结束符\""
pad = -end0 % 8                             # FFS 文件头必须 8 字节对齐（不对齐时固件区解析器会把文件头读错位，QEMU 里实测会崩）
fv = fv[:end0] + b"\xff" * pad + drv_file   # 去掉尾部填充，新文件紧接在原有文件后面
drv_off = end0 + pad
assert drv_off % 8 == 0, "新文件没有落在 8 字节边界上"
new_flen = (len(fv) + block - 1) // block * block
fv += b"\xff" * (new_flen - len(fv))
struct.pack_into("<Q", fv, 32, new_flen)
struct.pack_into("<I", fv, 56, new_flen // block)
struct.pack_into("<H", fv, 50, 0)                   # 头校验：头内 16 位字求和为 0
struct.pack_into("<H", fv, 50, (0x10000 - (sum(struct.unpack_from("<%dH" % (hdrlen0 // 2), fv, 0)) & 0xFFFF)) & 0xFFFF)
raw = bytearray(lead0)
raw += (4 + new_flen).to_bytes(3, "little") + b"\x17" + fv
print("追加 %s: 文件 %d 字节（PE %d，sha256 %s..）@内层 FV 0x%x；FV 长度 0x%x -> 0x%x，块数 %d -> %d" % (
    DRV_NAME, len(drv_file), len(pe), drv_sha[:16], drv_off, flen0, new_flen, num_blocks_old, new_flen // block))

# ---------- 4. 重压 ----------
new_comp = bytearray(lzma.compress(bytes(raw), format=lzma.FORMAT_ALONE, filters=FILTER))
assert new_comp[0] == 0x5D and struct.unpack_from("<I", new_comp, 1)[0] == 1 << 24, "LZMA 头与原流参数不符"
struct.pack_into("<Q", new_comp, 5, len(raw))      # liblzma 写未知长度；edk2 解码器需要真实长度
assert lzma.decompress(bytes(new_comp), format=lzma.FORMAT_ALONE) == bytes(raw)
new_sec_size = dataoff + len(new_comp)
new_ffs_size = 24 + new_sec_size
assert FFS + new_ffs_size <= FVMAIN_LIMIT, "FVMain 放不下（0x%x > 0x%x）" % (FFS + new_ffs_size, FVMAIN_LIMIT)
print("重压: %d -> %d 字节 (%+d)  FFS 末尾 0x%x -> 0x%x (上限 0x%x，余 %d)" % (
    sec_size - dataoff, len(new_comp), len(new_comp) - (sec_size - dataoff),
    FFS + ffs_size, FFS + new_ffs_size, FVMAIN_LIMIT, FVMAIN_LIMIT - FFS - new_ffs_size))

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

# ---------- 4b. 构建日期/时间（只改 Bank A，定稿脚本会把 Bank B 做成 A 的镜像）----------
# 底片从 1.23 起这两个串已经是改过的日期（原厂是 "May 21 2020" "09:21:59"），所以只核对格式，不核对具体值
assert re.fullmatch(rb"[A-Z][a-z]{2} [0-3]\d (19|20)\d\d\0", base[PEI_BDATE:PEI_BDATE + 12]) and \
    re.fullmatch(rb"[0-2]\d:[0-5]\d:[0-5]\d\0", base[PEI_BTIME:PEI_BTIME + 9]), "底片里的日期/时间串不在预期位置"
old_bdate, old_btime = base[PEI_BDATE:PEI_BDATE + 11].decode(), base[PEI_BTIME:PEI_BTIME + 8].decode()
img[PEI_BDATE:PEI_BDATE + 11] = build_date.encode()
img[PEI_BTIME:PEI_BTIME + 8] = build_time.encode()
print("构建日期时间: \"%s\" \"%s\" -> \"%s\" \"%s\"（0x%x/0x%x）" % (old_bdate, old_btime, build_date, build_time, PEI_BDATE, PEI_BTIME))

# ---------- 5. 定稿 ----------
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

# ---------- 6. 自检 ----------
out = open(a.dst, "rb").read()
_, _, _, _, raw2 = unpack_fvmain(out)
assert raw2 == bytes(raw), "新镜像重新解压的结果与预期不符"
lead2, fvo2 = fv_split(raw2)
assert lead2 == lead0 and fvo2 == fvo0, "0x17 段之前的内容被动了"
fv2 = bytes(raw2[fvo2 + 4:])
files2, flen2 = fv_files(fv2)
assert flen2 == new_flen and len(files2) == len(files0) + 1, "内层 FV 的长度或文件数不对"
for (o1, s1, t1, g1), (o2, s2, t2, g2) in zip(files0, files2[:-1]):
    assert (o1, s1, t1, g1) == (o2, s2, t2, g2), "原有文件 0x%x 的头变了" % o1
    d = [i for i in range(s1) if fv0[o1 + i] != fv2[o2 + i]]
    assert all(any(lo <= o1 + i < hi for lo, hi in windows) for i in d), "原有文件 0x%x 有版本串以外的改动" % o1
assert flen2 // block == struct.unpack_from("<I", fv2, 56)[0] and flen2 == struct.unpack_from("<Q", fv2, 32)[0], "块表和长度对不上"
diffs = [i for i in range(len(fv2)) if i >= len(fv0) or fv2[i] != fv0[i]]
hdr_fields = [(32, 40), (50, 52), (56, 60)]       # FvLength、头校验、块表的块数
assert all(any(lo <= i < hi for lo, hi in windows + hdr_fields) or i >= drv_off for i in diffs), "内层 FV 有预期之外的改动"
assert all(any(lo <= i < hi for lo, hi in hdr_fields) for i in diffs if i < 72), "FV 头里改了长度/校验/块数以外的地方"

o2, s2, t2, g2 = files2[-1]
assert o2 == drv_off and g2 == DRV_GUID and t2 == DRV_FILE_TYPE and fv2[o2 + 17] == 0xAA and fv2[o2 + 23] == DRV_STATE
assert ffs_checksum(fv2[o2:o2 + 24]) == fv2[o2 + 16], "新文件的头校验和不对"
xo = o2 + 24
assert fv2[xo + 3] == 0x10, "驱动文件的第一段不是 PE32（不带 DEPEX 时 PE32 必须在前）"
psize = struct.unpack_from("<I", fv2, xo)[0] & 0xFFFFFF
assert psize == 4 + len(pe), "PE32 段的大小不对"
assert hashlib.sha256(fv2[xo + 4:xo + psize]).hexdigest() == drv_sha, "PE32 段的内容不是给定的驱动"
assert pe_subsystem(fv2[xo + 4:xo + psize]) == DRV_SUBSYSTEM, "镜像里驱动的子系统不是 DXE 驱动"
so = xo
uo = so + psize
usize = struct.unpack_from("<I", fv2, uo)[0] & 0xFFFFFF
assert fv2[uo + 3] == 0x15 and fv2[uo + 4:uo + usize].decode("utf-16-le").rstrip("\0") == DRV_NAME, "UI 段不对"
assert uo + usize == o2 + s2, "驱动文件里 PE32、UI 两段之外还有别的段"
assert set(fv2[o2 + s2:]) <= {0xFF}, "新文件后面不是全 0xFF"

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
assert out[PEI_BDATE:PEI_BDATE + 11] == build_date.encode() and out[PEI_BTIME:PEI_BTIME + 8] == build_time.encode(), "日期/时间串没改到"
assert out[PEI_BDATE + BANK:PEI_BDATE + 11 + BANK] == build_date.encode() and out[PEI_BTIME + BANK:PEI_BTIME + 8 + BANK] == build_time.encode(), \
    "Bank B 的日期/时间串没跟着变"
assert out[A_HDR + 0x68:A_HDR + 0x74].split(b"\0")[0].decode() == a.date, "OEM 头日期和构建日期不是同一天"

allowed_a = PEI_SECTORS | {A_HDR} | set(range(0x94D000, fill_end, 0x1000))
changed = [s for s in range(0x800000, 0x1000000, 0x1000) if out[s:s + 0x1000] != base[s:s + 0x1000]]
b_follow = [s for s in changed if s >= 0xC00000 and (NVRAM <= s - BANK < A_HDR + 0x1000 or s >= 0xFFF000)]
bad = [hex(s) for s in changed if s not in b_follow and not (s in allowed_a or s - BANK in allowed_a)]
assert not bad, "预期之外的差异扇区: %s" % bad
print("自检通过: 内层 FV %d 个文件，原有 %d 个只在版本串窗口 %s 内不同" % (len(files2), len(files0), [(hex(lo), hex(hi)) for lo, hi in windows]))
print("  %s @内层 FV 0x%x，FFS GUID %s" % (DRV_NAME, drv_off, str(uuid.UUID(bytes_le=DRV_GUID))))
print("  与底片不同的 4K 扇区 %d 个: 0x%x .. 0x%x" % (len(changed), changed[0], changed[-1]))
print("  版本 %s -> %s；Bank 哈希 %s；整片 sha256 %s" % (old, new, bank_hash(out, A_HDR).hex(), hashlib.sha256(out).hexdigest()))
