#!/usr/bin/env python3
"""写片前离线验证（接管文档 §5.5 的 5 条 + 在带升级相关的几条）。纯本地，只读。
用法: verify_image.py <img16M.bin> <base16M.bin> --version 1.22 [--ref-mods fw121_live/mods]
                    [--expect images/update/Firmware_1.22.bin]

  base 是底版（通常是最近一次在片整片读数）；"哪些模块变了"是相对它说的（默认现解一份，也可用 --ref-mods 指定）。
  刷完从真机读回的整片也用本脚本核对：img 换成读回文件、base 仍是刷前的底片，再加 --expect <升级包或定稿镜像>。
检查项:
  1. 文件 16MB；extract_fv.py 能解出 FVMain 和 130 个模块
  2. SHA256(Bank A [0x800000,0xB70000)) == 头 +0x176，B 同理
  3. Bank A 代码区 == Bank B 代码区；两份 OEM 头一致；DMI 一致（读回核对时 A/B 的 NVRAM 可以不同）
  4. 与底版按 4K 扇区比较，差异区间列出来（由人对照预期）
  5. 头 +0x88 ARM1620s、+0xA8 PANGU；0x780000 处没有未处理的同步标记
  6. 片内公钥 == w510_own_pub.pem 的模数（两份）
  7. 版本串普查：解压流和未压缩区里所有 UTF-16 / ASCII 的 x.yy 版本串
  8. IMU/数据区 [0,0x800000) 与底版逐字节相同
  9. （仅 --expect）与对照文件的差异只允许落在 Bank A 的 NVRAM [0xBD0000,0xBF0000)——固件按 Reserved 区保留在片 NVRAM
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

A_HDR, B_HDR = 0xBF0000, 0xFF0000
NVRAM = 0xBD0000
BANK = 0x400000
FFS, PUBKEY = 0x94DFC0, 0x94D72C
here = os.path.dirname(os.path.abspath(__file__))
root = os.path.dirname(here)

ap = argparse.ArgumentParser()
ap.add_argument("img"); ap.add_argument("base")
ap.add_argument("--version", required=True)
ap.add_argument("--ref-mods", help="参照模块目录；不给就从 base 现解一份")
ap.add_argument("--expect", help="读回核对：给定升级包或定稿镜像，与它的差异只允许落在 Bank A 的 NVRAM")
ap.add_argument("--extra-mod", default="", help="镜像里比底片多出来的模块（extract_fv.py 起的文件名，逗号分隔），如 W510Ui.pe")
a = ap.parse_args()
EXTRA = [e for e in a.extra_mod.split(",") if e]
img = open(a.img, "rb").read()
base = open(a.base, "rb").read()
ok = True


def check(cond, msg):
    global ok
    ok &= bool(cond)
    print("  [%s] %s" % ("通过" if cond else "失败", msg))


def fvmain_raw(im):
    sec = FFS + 24
    sec_size = struct.unpack_from("<I", im, sec)[0] & 0xFFFFFF
    dataoff = struct.unpack_from("<H", im, sec + 20)[0]
    return lzma.decompress(im[sec + dataoff:sec + sec_size], format=lzma.FORMAT_ALONE)


def ranges(sectors):
    out = []
    for s in sectors:
        if out and out[-1][1] == s:
            out[-1][1] = s + 0x1000
        else:
            out.append([s, s + 0x1000])
    return ["0x%x-0x%x" % tuple(r) for r in out]


print("1. 结构")
check(len(img) == 0x1000000, "文件 %d 字节" % len(img))
with tempfile.TemporaryDirectory() as td:
    p = subprocess.run([sys.executable, "-I", os.path.join(here, "extract_fv.py"), a.img, td], capture_output=True, text=True)
    m = re.search(r"DXE FV 模块数: (\d+)", p.stdout)
    check(p.returncode == 0 and m and int(m.group(1)) == 130 + len(EXTRA),
          "extract_fv.py 解析: %s（底片 130 个 + 额外 %d 个）" % ((m.group(0)) if m else p.stderr.strip()[-200:], len(EXTRA)))
    mods = os.path.join(td, "mods")
    ref = a.ref_mods
    if ref is None:      # 没指定参照就从底片现解一份，"变了的模块"才是相对底片说的
        pb = subprocess.run([sys.executable, "-I", os.path.join(here, "extract_fv.py"), a.base, os.path.join(td, "base")],
                            capture_output=True, text=True)
        if pb.returncode == 0:
            ref = os.path.join(td, "base", "mods")
    if ref and os.path.isdir(ref) and os.path.isdir(mods):
        names = sorted(os.listdir(mods))
        refnames = sorted(os.listdir(ref))
        # 底片本身可能已经带着"额外模块"（比如底片是 1.23、里面已经有图形程序）：清单应当等于底片清单 ∪ 额外模块
        check(names == sorted(set(refnames) | set(EXTRA)),
              "模块清单 = 底片的 %d 个 ∪ 额外模块 %s（共 %d 个）" % (len(refnames), EXTRA or "无", len(names)))
        for n in names:
            if n in EXTRA and n not in refnames:
                print("        新增的模块: %-28s %d 字节" % (n, os.path.getsize(os.path.join(mods, n))))
                continue
            x, y = open(os.path.join(mods, n), "rb").read(), open(os.path.join(ref, n), "rb").read()
            if x != y:
                d = [i for i in range(min(len(x), len(y))) if x[i] != y[i]]
                print("        变了的模块: %-28s %d 字节不同 @ %s%s" % (
                    n, len(d), ",".join(hex(i) for i in d[:6]), " ..." if len(d) > 6 else ""))

print("2. Bank 哈希")
for hdr in (A_HDR, B_HDR):
    b = hdr - A_HDR + 0x800000
    check(hashlib.sha256(img[b:b + 0x370000]).digest() == img[hdr + 0x176:hdr + 0x196], "%s 头 +0x176 == SHA256(0x%x, 0x%x)" % ("A" if hdr == A_HDR else "B", b, b + 0x370000))

print("3. 两个 Bank")
check(img[0x800000:NVRAM] == img[0xC00000:NVRAM + BANK], "A 代码区 == B 代码区（到 NVRAM 之前）")
nv_same = img[NVRAM:A_HDR] == img[NVRAM + BANK:B_HDR]
if a.expect:
    print("        A/B 的 NVRAM %s（真机在片时只有 A 的 NVRAM 被固件更新，不同属正常）" % ("相同" if nv_same else "不同"))
else:
    check(nv_same, "A NVRAM == B NVRAM")
check(img[A_HDR:A_HDR + 0x1000] == img[B_HDR:B_HDR + 0x1000], "A 头 == B 头")
check(img[0xBFF000:0xC00000] == img[0xFFF000:0x1000000], "A DMI == B DMI")

print("4. 与底版的差异（4K 扇区）")
chg = [s for s in range(0, 0x1000000, 0x1000) if img[s:s + 0x1000] != base[s:s + 0x1000]]
print("        %d 个扇区: %s" % (len(chg), " ".join(ranges(chg))))

print("5. 头部与标记")
check(img[A_HDR + 0x88:A_HDR + 0x91] == b"ARM1620s\0" and img[A_HDR + 0xA8:A_HDR + 0xAD] == b"PANGU", "平台串 ARM1620s / PANGU")
check(img[0x780000:0x780010] in (b"\xff" * 0x10, base[0x780000:0x780010]), "0x780000 处 %s（底版 %s）" % (
    img[0x780000:0x780008].hex(), base[0x780000:0x780008].hex()))
ver = img[A_HDR + 0x58:A_HDR + 0x68].split(b"\0")[0].decode()
check(ver == a.version, "头版本 %s（日期 %s）" % (ver, img[A_HDR + 0x68:A_HDR + 0x74].split(b"\0")[0].decode()))
base_ver = base[A_HDR + 0x58:A_HDR + 0x68].split(b"\0")[0].decode()
check(tuple(map(int, ver.split("."))) > tuple(map(int, base_ver.split("."))), "新版本 %s 严格大于在片版本 %s" % (ver, base_ver))

print("6. 公钥")
p = subprocess.run(["openssl", "rsa", "-pubin", "-in", os.path.join(root, "w510_own_pub.pem"), "-noout", "-modulus"],
                   capture_output=True, text=True)
mod = bytes.fromhex(p.stdout.strip().split("=", 1)[1]) if p.returncode == 0 else b""
check(mod == img[PUBKEY:PUBKEY + 0x100] == img[PUBKEY + BANK:PUBKEY + BANK + 0x100], "片内公钥 == w510_own_pub.pem（A/B 相同）")

print("7. 版本串普查")
raw = fvmain_raw(img)
U16 = re.compile(rb"[0-9]\x00\.\x00[0-9]\x00[0-9]\x00\x00\x00")          # UTF-16 "N.NN" 带终止符
ASC = re.compile(rb"(?<![0-9.])[0-9]\.[0-9]{2}(?![0-9.])")


def census(blob, rx, decode):
    found = {}
    for m in rx.finditer(blob):
        found.setdefault(decode(m.group(0)), []).append(m.start())
    return found


def show(name, found):
    for v in sorted(found):
        offs = found[v]
        print("        %-30s %-5s x%-3d @ %s%s" % (name, v, len(offs), " ".join(hex(o) for o in offs[:6]), " ..." if len(offs) > 6 else ""))


u16raw = census(raw, U16, lambda b: b.decode("utf-16-le").rstrip("\0"))
show("解压流 UTF-16", u16raw)
show("解压流 ASCII", census(raw, ASC, lambda b: b.decode()))
show("未压缩区 0x800000-0x94D000 UTF-16", {v: [o + 0x800000 for o in l] for v, l in
      census(img[0x800000:0x94D000], U16, lambda b: b.decode("utf-16-le").rstrip("\0")).items()})
show("OEM 头 A ASCII", {v: [o + A_HDR for o in l] for v, l in census(img[A_HDR:A_HDR + 0x200], ASC, lambda b: b.decode()).items()})
other = {v: len(l) for v, l in u16raw.items() if v != a.version}
check(not other, "解压流里没有 %s 以外的 UTF-16 版本串 %s" % (a.version, other or ""))

print("8. IMU/数据区")
check(img[0:0x800000] == base[0:0x800000], "[0,0x800000) 与底版逐字节相同")

if a.expect:
    print("9. 读回核对")
    exp = open(a.expect, "rb").read()[:0x1000000]
    check(len(exp) == 0x1000000, "对照文件 %s（取前 16MB）" % a.expect)
    d = [s for s in range(0, 0x1000000, 0x1000) if img[s:s + 0x1000] != exp[s:s + 0x1000]]
    bad = [hex(s) for s in d if not (NVRAM <= s < A_HDR)]
    check(not bad, "与对照文件的差异只在 Bank A 的 NVRAM：差异扇区 %d 个 %s%s" % (
        len(d), " ".join(ranges(d)) or "（无）", ("；范围外: %s" % bad) if bad else ""))
print("结论:", "全部通过" if ok else "有失败项", " 整片 sha256", hashlib.sha256(img).hexdigest())
sys.exit(0 if ok else 1)
