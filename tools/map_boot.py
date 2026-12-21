#!/usr/bin/env python3
"""Fine-grained map of the boot-chain region (first 8 MiB): per-4KiB non-zero
extents, header bytes of each extent, known magic search, and a strings pass.
Read-only."""
import sys, struct, collections, re

data = open(sys.argv[1], 'rb').read()
END = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0x800000
print(f"mapping [0, {END:#x})")

# ---- 4KiB-block extents of non-zero data ----
BS = 0x1000
ext = []
cur = None
for off in range(0, END, BS):
    blk = data[off:off+BS]
    nz = blk.count(0) != len(blk)
    if nz and cur is None:
        cur = off
    elif not nz and cur is not None:
        ext.append((cur, off)); cur = None
    elif not nz and cur is None and off + BS >= END:
        pass
if cur is not None:
    ext.append((cur, END))

print("\n=== non-zero extents (4KiB granularity) ===")
for a, b in ext:
    hd = data[a:a+64]
    # printable summary
    asc = ''.join(chr(c) if 32 <= c < 127 else '.' for c in hd)
    print(f"  {a:#09x}-{b:#09x} size={b-a:#9x}  head: {hd[:32].hex()}")
    print(f"  {'':27s}  asc: {asc}")

# ---- magic search ----
print("\n=== known magics ===")
magics = {
    'ATF FIP (AA550001)': b'\xaa\x55\x00\x01',
    'ATF TOC "___TOC"': b'__TOC',
    '"BL1"': b'BL1\x00', '"BL2"': b'BL2\x00', '"BL31"': b'BL31', '"BL32"': b'BL32', '"BL33"': b'BL33',
    '"SCP"': b'SCP\x00', '"scp"': b'scp\x00', 'BL33': b'BL33',
    'Hisilicon "HI" hdr': b'HI\x02', '"FIP"': b'FIP\x00',
    'LZMA (5d 00 00)': b'\x5d\x00\x00', 'LZMA alone hdr': b'\x5d\x00\x00\x80\x00',
    'uImage (27051956)': b'\x27\x05\x19\x56',
    'FIT/FDT (d00dfeed)': b'\xd0\x0d\xfe\xed',
    'Android boot (and!)': b'AND!',
    'RSA DER SEQ (3082010a|30820122|30820220)': None,
    'PE MZ': b'MZ', 'TE VZ': b'VZ', 'EFI_FFS pad': b'\xff'*24,
    'EFI GUIDed sec LZMA': b'\xee\x4e\x58\x48',
    'EFI GUIDed sec LZMA F86': b'\x00\x49\x4f\x00' ,
    'CRT/CSR "Huawei"': b'Huawei',
    '"Pangu"': b'Pangu', '"pangu"': b'pangu',
    '"UOS"': b'UOS', '"Kylin"': b'Kylin',
    '"updateflag"': b'updateflag', '"Firmware.bin"': b'Firmware.bin', '"&UF&"': b'&UF&',
    'UTF16 "Huawei"': 'Huawei'.encode('utf-16-le'),
    'UTF16 "Firmware.bin"': 'Firmware.bin'.encode('utf-16-le'),
    'UTF16 "updateflag"': 'updateflag'.encode('utf-16-le'),
    'UTF16 "&UF&"': '&UF&'.encode('utf-16-le'),
    'UTF16 "Pangu"': 'Pangu'.encode('utf-16-le'),
    '"secure"': b'secure', '"Secure"': b'Secure', 'UTF16 "Secure"': 'Secure'.encode('utf-16-le'),
    '"rollback"': b'rollback', 'UTF16 "Version"': 'Version'.encode('utf-16-le'),
    '"HUAWEI"': b'HUAWEI',
}
for name, sig in magics.items():
    if sig is None:
        # RSA modulus DER headers: RSA-2048 PUB KEY SEQ 3082010a / 30820122 ; RSA-4096 30820220/30820222
        cnt = 0; offs = []
        for m in (b'\x30\x82\x01\x0a\x02\x82\x01\x01\x00', b'\x30\x82\x01\x22\x02\x82\x01\x01\x00',
                  b'\x30\x82\x02\x20\x02\x82\x02\x01\x00', b'\x30\x82\x02\x22\x02\x82\x02\x01\x00'):
            i = data.find(m, 0, END)
            while i != -1:
                offs.append(i); cnt += 1
                i = data.find(m, i+1, END)
        print(f"  {name:45s} count={cnt} offs={[hex(o) for o in offs[:12]]}")
        continue
    offs = []
    i = data.find(sig, 0, END)
    while i != -1:
        offs.append(i); i = data.find(sig, i+1, END)
    if offs:
        print(f"  {name:45s} count={len(offs)} offs={[hex(o) for o in offs[:12]]}{' ...' if len(offs)>12 else ''}")

# ---- strings in first 8MiB (ASCII, len>=6) ----
print("\n=== notable ASCII strings in [0, END) ===")
pat = re.compile(rb'[\x20-\x7e]{6,}')
seen = collections.OrderedDict()
kw = re.compile(rb'(?i)(bl1|bl2|bl31|bl32|bl33|scp|boot|rom|sign|rsa|sha|secure|verif|hash|key|cert|pangu|hi1620|huawei|hisilicon|version|fail|error|load|fip|toc|check|crc|aes|mbed|ssl|auth|lock|otp|efuse|jtag|debug|uart|ddr|training|trust|tz|optee|tee|atf|arm)')
for m in pat.finditer(data[:END]):
    s = m.group()
    if kw.search(s) and len(s) <= 120:
        seen.setdefault(s, m.start())
items = list(seen.items())
print(f"  total {len(items)} keyword strings; showing up to 200")
for s, o in items[:200]:
    print(f"  {o:#09x}: {s.decode('ascii', 'replace')}")
