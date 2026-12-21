#!/usr/bin/env python3
"""Block map classifying each 4KiB block as FF-erased / 00-zero / DATA, then
prints contiguous runs. Also compares candidate mirror regions."""
import sys, hashlib

data = open(sys.argv[1], 'rb').read()
BS = 0x1000

def cls(off):
    b = data[off:off+BS]
    if not b: return None
    c = b.count(0)
    if c == len(b): return 'ZERO'
    if b.count(0xFF) == len(b): return 'FF'
    if c > len(b)*0.9: return 'ZERO~'   # mostly zero (headers/tables)
    return 'DATA'

runs = []
for off in range(0, len(data), BS):
    k = cls(off)
    if runs and runs[-1][2] == k:
        runs[-1][1] = off + BS
    else:
        runs.append([off, off + BS, k])

print("=== 4KiB block runs: class  start-end (size) ===")
for a, b, k in runs:
    if k in ('FF',) and b - a >= 0x10000:
        print(f"  {k:6s} {a:#010x}-{b:#010x} ({b-a:#x})")
    elif k != 'FF':
        print(f"  {k:6s} {a:#010x}-{b:#010x} ({b-a:#x})")

def cmp(a, b, n):
    x = data[a:a+n]; y = data[b:b+n]
    same = (x == y)
    diff = sum(1 for i in range(n) if x[i] != y[i])
    print(f"  [{a:#x}..{a+n:#x}) vs [{b:#x}..{b+n:#x}): {'IDENTICAL' if same else 'DIFFER'} diffbytes={diff}")
    if not same:
        # first/last differing offsets
        d = [i for i in range(n) if x[i] != y[i]]
        print(f"      first diff at +{d[0]:#x} (abs {a+d[0]:#x}), last at +{d[-1]:#x}")
        for i in d[:16]:
            print(f"        +{i:#x}: {x[i]:02x} vs {y[i]:02x}")

print("\n=== mirror comparisons ===")
cmp(0x000000, 0x200000, 0x200000)   # IMU image A vs B
cmp(0x800000, 0xC00000, 0x400000)   # UEFI bank A vs B
cmp(0x400000, 0x000000, 0x1000)
print("  sha256 of regions:")
for name, a, n in [("IMU-A", 0, 0x200000), ("IMU-B", 0x200000, 0x200000), ("mid", 0x400000, 0x400000),
                   ("UEFI-A", 0x800000, 0x400000), ("UEFI-B", 0xC00000, 0x400000), ("16M", 0, 0x1000000),
                   ("EC-tail", 0x1000000, len(data)-0x1000000)]:
    print(f"    {name:8s} {hashlib.sha256(data[a:a+n]).hexdigest()}")
