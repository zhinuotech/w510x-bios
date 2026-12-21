#!/usr/bin/env python3
"""把定稿的 16MB 镜像做成官方在带升级格式的自签 Firmware.bin。纯本地操作，不碰真机。
用法: make_update.py <in16M.bin> <out_Firmware.bin> [--key w510_own_rsa.pem] [--layout official|slim]

规则（接管文档 §5.6，来自 UpdateFirmware 1.20 逆向，在带路径尚未真机测试）:
 - OEM 头 +0xC9 == 0xEC 表示"带 EC 固件段，到新镜像 +0x1000000 取 0x30000"。自签包不带 EC 段，
   A/B 两份头的 +0xC9 都置 0。头在 Bank 哈希区间之外，不用重算哈希。
 - 文件尾 256 字节 = RSA-2048 PKCS#1 v1.5 签名，对 [0, size-0x100) 做 SHA-256（验签失败回退 SHA-1）。
 - 官方包布局是 16MB + 0x30100 + 256B，接管文档写的是 16MB + 256B。--layout official（默认）把 body
   补到 0x1030100，补齐部分填 0xFF（+0xC9=0 时固件不读），这样固件对文件大小的任何检查都能过；
   --layout slim 就是 16MB body。
写片前先跑本脚本的前置断言：两份头一致、Bank 哈希对、A=B 代码、平台串在、片内公钥就是这把私钥。
"""
import argparse
import hashlib
import os
import subprocess
import sys
import tempfile

ap = argparse.ArgumentParser()
ap.add_argument("src"); ap.add_argument("dst")
ap.add_argument("--key", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "w510_own_rsa.pem"))
ap.add_argument("--layout", choices=("official", "slim"), default="official")
a = ap.parse_args()
here = os.path.dirname(os.path.abspath(__file__))
pub = os.path.join(os.path.dirname(a.key), "w510_own_pub.pem")

img = bytearray(open(a.src, "rb").read())
assert len(img) == 0x1000000, "必须是整片 16MB"
A_HDR, B_HDR, PUBKEY = 0xBF0000, 0xFF0000, 0x94D72C

# ---- 前置检查（接管文档 §5.5 里和在带路径相关的几条）----
assert img[0x800000:0xBF0000] == img[0xC00000:0xFF0000], "Bank B 不是 A 的镜像（先跑 finalize_image.py）"
assert img[A_HDR:A_HDR + 0x1000] == img[B_HDR:B_HDR + 0x1000], "A/B 头不一致"
for base, hdr in ((0x800000, A_HDR), (0xC00000, B_HDR)):
    assert hashlib.sha256(bytes(img[base:base + 0x370000])).digest() == bytes(img[hdr + 0x176:hdr + 0x196]), \
        "0x%x 处的 Bank 哈希不对" % hdr
assert img[A_HDR + 0x88:A_HDR + 0x91] == b"ARM1620s\0" and img[A_HDR + 0xA8:A_HDR + 0xAD] == b"PANGU", "平台串被动过"
mod = subprocess.run(["openssl", "rsa", "-pubin", "-in", pub, "-noout", "-modulus"],
                     capture_output=True, text=True, check=True).stdout.strip()
assert bytes.fromhex(mod.split("=", 1)[1]) == bytes(img[PUBKEY:PUBKEY + 0x100]), \
    "片内公钥（A @0x94D72C）不是 --key 对应的公钥"
assert bytes(img[PUBKEY:PUBKEY + 0x100]) == bytes(img[PUBKEY + 0x400000:PUBKEY + 0x400100]), "B 的公钥和 A 不一致"

# ---- 置 +0xC9（A/B 两份）----
for hdr in (A_HDR, B_HDR):
    assert img[hdr + 0xC9] in (0xEC, 0x00), "头 +0xC9 是 0x%02x，不是预期的 0xEC/0x00" % img[hdr + 0xC9]
    img[hdr + 0xC9] = 0
body = bytes(img) + (b"\xff" * (0x1030100 - 0x1000000) if a.layout == "official" else b"")

# ---- 签名 + 用公钥回验 ----
sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", a.key], input=body, capture_output=True, check=True).stdout
assert len(sig) == 0x100, "签名长度 0x%x" % len(sig)
with tempfile.NamedTemporaryFile(delete=False) as f:
    f.write(sig); sigfile = f.name
try:
    r = subprocess.run(["openssl", "dgst", "-sha256", "-verify", pub, "-signature", sigfile], input=body,
                       capture_output=True)
finally:
    os.unlink(sigfile)
out_verify = r.stdout.decode(errors="replace").strip()
assert out_verify == "Verified OK", "回验失败: %s %s" % (out_verify, r.stderr.decode(errors="replace").strip())

out = body + sig
open(a.dst, "wb").write(out)
chk = open(a.dst, "rb").read()
assert chk[:-0x100] == body and chk[-0x100:] == sig
print("OK ->", a.dst)
print("  布局", a.layout, "body", hex(len(body)), "+ 签名 0x100 =", hex(len(out)))
print("  版本", bytes(img[A_HDR + 0x58:A_HDR + 0x68]).split(b"\0")[0].decode(), " 日期",
      bytes(img[A_HDR + 0x68:A_HDR + 0x74]).split(b"\0")[0].decode())
print("  body sha256", hashlib.sha256(body).hexdigest())
print("  整包 sha256", hashlib.sha256(out).hexdigest())
