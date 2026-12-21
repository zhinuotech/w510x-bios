#!/usr/bin/env python3
"""给图形界面程序生成嵌入资源：中文字体子集。

用法: mkassets.py <out_dir> [--font-face N] [--no-gb2312]
  1. 收集字符：ASCII/拉丁补充/常用符号 + gui/src 下源码里出现的非 ASCII 字符 + 固件各模块 HII 字符串包
     （fw121_live/mods）里所有语言的全部字符 + GB2312 一级常用字（兜底，动态字符串不至于缺字）。
  2. 用 fonttools 的 pyftsubset 从 Noto Sans CJK 里抽出这些字形，存成 <out_dir>/font.otf。
  3. 转成 C 数组 <out_dir>/font_data.c（font_otf / font_otf_len），程序直接从 .rodata 读。

fonttools 装在用户目录下，本脚本不要用 python3 -I 跑。
"""
import glob
import os
import re
import subprocess
import sys

ap = sys.argv[1:]
out = ap[0]
face = ap[ap.index("--font-face") + 1] if "--font-face" in ap else "2"       # NotoSansCJK-Regular.ttc 里 SC 的面号
with_gb = "--no-gb2312" not in ap
here = os.path.dirname(os.path.abspath(__file__))
mods = os.path.join(here, "..", "fw121_live", "mods")
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
os.makedirs(out, exist_ok=True)
chars = set(range(0x20, 0x7F)) | set(range(0xA0, 0x100)) | set(range(0x2000, 0x2070)) | set(range(0x3000, 0x3040)) \
    | set(range(0xFF00, 0xFFF0)) | {0x00B0, 0x2103, 0x2190, 0x2191, 0x2192, 0x2193, 0x2195, 0x21BB, 0x25B2, 0x25BC, 0x2715, 0x2713, 0x2699, 0x2693, 0x26A0, 0x23F8, 0x25B6, 0x2022, 0x2500, 0x00D7}

for src in glob.glob(os.path.join(here, "src", "*.[ch]")) + glob.glob(os.path.join(here, "build", "settings_data.c")):   # 界面自己的文案 + 生成的设置表
    chars |= {ord(c) for c in open(src, encoding="utf-8").read() if ord(c) > 0x7F}
extra = os.path.join(here, "strings_extra.txt")
if os.path.exists(extra):
    chars |= {ord(c) for c in open(extra, encoding="utf-8").read() if not c.isspace()}

if os.path.isdir(mods):                                                      # 固件 Setup 的全部文案（HII 字符串包）
    sys.path.insert(0, os.path.join(here, "..", "tools"))
    import ifr_dump
    n = 0
    for m in sorted(os.listdir(mods)):
        b = open(os.path.join(mods, m), "rb").read()
        for o, ln, lang in ifr_dump.scan_packages(b)[0]:
            try:
                _, _, st = ifr_dump.parse_strings(b, o, ln)
            except Exception:
                continue
            n += 1
            for s in st.values():
                chars |= {ord(c) for c in s}
    print("HII 字符串包: %d 个" % n)

if with_gb:                                                                  # GB2312 一级字（按区位表生成）
    for b1 in range(0xB0, 0xD8):
        for b2 in range(0xA1, 0xFF):
            try:
                chars.add(ord(bytes((b1, b2)).decode("gb2312")))
            except UnicodeDecodeError:
                pass

text = "".join(chr(c) for c in sorted(chars) if c >= 0x20)
open(os.path.join(out, "charset.txt"), "w", encoding="utf-8").write(text)
print("字符数: %d（GB2312 一级字兜底: %s）" % (len(text), with_gb))

otf = os.path.join(out, "font.otf")
subprocess.run([os.environ.get("PYFTSUBSET", "pyftsubset"), FONT, "--font-number=" + face,
                "--text-file=" + os.path.join(out, "charset.txt"), "--output-file=" + otf,
                "--layout-features=", "--no-hinting", "--name-IDs=1,4", "--drop-tables+=DSIG"],
               check=True)
data = open(otf, "rb").read()
print("字体子集: %s %d 字节" % (otf, len(data)))

lines = []
for i in range(0, len(data), 32):
    lines.append('    "%s"' % "".join("\\x%02x" % b for b in data[i:i + 32]))
with open(os.path.join(out, "font_data.c"), "w") as f:
    f.write("/* 由 mkassets.py 生成，不要手改：Noto Sans CJK SC 子集（SIL OFL 1.1）*/\n")
    f.write("const unsigned char font_otf[] =\n" + "\n".join(lines) + ";\n")
    f.write("const unsigned int font_otf_len = %d;\n" % len(data))
