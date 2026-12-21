#!/usr/bin/env python3
"""Scan extracted UEFI modules (ASCII + UTF-16LE) for security/update related
keywords and report per-module hits. Read-only."""
import sys, os, re, json

base = sys.argv[1]
modmap = json.load(open(os.path.join(base, 'modmap.json')))
kw = re.compile(r'(?i)(updateflag|&UF&|UF&|Firmware\.bin|\.bin\b|Huawei|HUAWEI|PGH|rollback|roll|downgrade|version|sign|verif|sha|rsa|efuse|fuse|secure|pangu|product|board|boardid|board_id|manufact|mfg|flashhead|flash head|head\b|checksum|crc32|integrity|hash|key\b|cert|lock|protect|tpm|tcg|measur|bios|ec\b|ite|capsule|update|upgrade|recover|backup|bank|mirror|golden|0x1400|14004000|magic)')

def strings(data, minlen=5):
    # ASCII
    for m in re.finditer(rb'[\x20-\x7e]{%d,}' % minlen, data):
        yield m.start(), m.group().decode('ascii', 'replace'), 'A'
    # UTF-16LE
    for m in re.finditer(rb'(?:[\x20-\x7e]\x00){%d,}' % minlen, data):
        yield m.start(), m.group().decode('utf-16-le', 'replace'), 'U'

interesting = {}
for name, rel in sorted(modmap.items()):
    p = os.path.join(base, rel)
    data = open(p, 'rb').read()
    hits = []
    for off, s, kind in strings(data):
        if kw.search(s) and len(s) < 160:
            hits.append((off, kind, s))
    if hits:
        interesting[name] = hits

# Focus list first
focus = ['UpdateFirmware', 'HwFlashHeadDxe', 'VersionInfoPeim', 'VariableOpAfterUpdateFw', 'BdsDxe', 'SpiInitPeim', 'SFCDriver', 'FlashFvbDxe', 'HwMfgModeConfigDriver', 'AcRecovery', 'PeiCore', 'SecurityStubDxe', 'Tcg2Pei', 'SysPassword']
for name in focus:
    if name not in interesting:
        print(f"\n### {name}: no keyword strings"); continue
    print(f"\n### {name} ({len(interesting[name])} hits)")
    for off, kind, s in interesting[name][:80]:
        print(f"  {off:#08x} {kind} {s}")

print("\n\n=== other modules with update/sign/verify/hash/secure/efuse keyword strings ===")
for name, hits in sorted(interesting.items()):
    if name in focus: continue
    sel = [(o, k, s) for o, k, s in hits if re.search(r'(?i)(updateflag|&UF&|Firmware\.bin|sign|verif|sha|rsa|efuse|secure|hash|rollback|version|product|board|mfg|flash|head|lock|protect|backup|bank|bios)', s)]
    if sel:
        print(f"\n### {name}")
        for off, kind, s in sel[:25]:
            print(f"  {off:#08x} {kind} {s}")
