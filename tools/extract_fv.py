#!/usr/bin/env python3
"""从整片 dump 中解出 Bank A 的 FVMain（LZMA）并解析 DXE FV 的全部 FFS 模块。
用法: extract_fv.py <dump.bin> <outdir>
输出: <outdir>/fvmain_dxe.fv, <outdir>/mods/<UIName>.pe, <outdir>/modmap.json
"""
import json
import lzma
import os
import struct
import sys
import uuid

dump = open(sys.argv[1], "rb").read()
outdir = sys.argv[2]
os.makedirs(os.path.join(outdir, "mods"), exist_ok=True)


def guid_str(b):
    return str(uuid.UUID(bytes_le=b))


def parse_sections(data, base=0):
    """yield (offset, size, type, payload)"""
    off = 0
    while off + 4 <= len(data):
        size = struct.unpack_from("<I", data, off)[0] & 0xFFFFFF
        stype = data[off + 3]
        if size < 4:
            break
        yield off, size, stype, data[off + 4:off + size]
        off = (off + size + 3) & ~3


# 1. 找 Bank A FV1 里的 FVMain FFS（type 0x0b，GUID 9e21fd93）
target = uuid.UUID("9e21fd93-9c72-4c15-8c4b-e77f1db2d792").bytes_le
pos = dump.find(target, 0x8A0000, 0xBF0000)
assert pos > 0, "FVMain FFS not found"
ffs_size = struct.unpack_from("<I", dump, pos + 20)[0] & 0xFFFFFF
print("FVMain FFS @0x%x size=0x%x type=0x%02x" % (pos, ffs_size, dump[pos + 18]))
ffs = dump[pos + 24:pos + ffs_size]
for soff, ssize, stype, payload in parse_sections(ffs):
    if stype != 0x02:
        continue
    sg = guid_str(payload[0:16])
    dataoff, attrs = struct.unpack_from("<HH", payload, 16)
    print("  GUID-defined section: %s dataoff=0x%x attrs=0x%x" % (sg, dataoff, attrs))
    comp = payload[dataoff - 4:ssize - 4]
    raw = lzma.decompress(comp, format=lzma.FORMAT_ALONE)
    print("  解压后 0x%x 字节 (声明 0x%x)" % (len(raw), struct.unpack_from("<Q", comp, 5)[0]))
    for soff2, ssize2, stype2, payload2 in parse_sections(raw):
        print("    内层 section type=0x%02x size=0x%x" % (stype2, ssize2))
        if stype2 == 0x17:
            dxe = payload2
            open(os.path.join(outdir, "fvmain_dxe.fv"), "wb").write(dxe)

# 2. 解析 DXE FV
fv_len = struct.unpack_from("<Q", dxe, 32)[0]
hdr_len = struct.unpack_from("<H", dxe, 48)[0]
print("DXE FV len=0x%x hdr=0x%x sig=%s" % (fv_len, hdr_len, dxe[40:44]))
modmap = {}
off = hdr_len
while off + 24 <= fv_len:
    if dxe[off:off + 24] == b"\xff" * 24:
        break
    name = guid_str(dxe[off:off + 16])
    ftype = dxe[off + 18]
    size = struct.unpack_from("<I", dxe, off + 20)[0] & 0xFFFFFF
    if size < 24:
        break
    ui, pe, depex = None, None, None
    for soff, ssize, stype, payload in parse_sections(dxe[off + 24:off + size]):
        if stype == 0x15:
            ui = payload.decode("utf-16-le", "ignore").rstrip("\0")
        elif stype == 0x10:
            pe = payload
        elif stype == 0x12:
            pe = payload
        elif stype in (0x02, 0x19):
            pass
    key = ui or ("RAW_" + name[:8])
    path = None
    if pe is not None:
        path = os.path.join(outdir, "mods", key + ".pe")
        open(path, "wb").write(pe)
    elif ftype == 0x02:
        path = os.path.join(outdir, "mods", key + ".raw")
        for soff, ssize, stype, payload in parse_sections(dxe[off + 24:off + size]):
            if stype == 0x19:
                open(path, "wb").write(payload)
    modmap[key] = {"guid": name, "type": "0x%02x" % ftype, "size": size, "fv_off": off, "ui": ui, "path": path}
    off = (off + size + 7) & ~7
print("DXE FV 模块数:", len(modmap), " 最后文件结束 0x%x / 0x%x" % (off, fv_len))
json.dump(modmap, open(os.path.join(outdir, "modmap.json"), "w"), indent=1)
