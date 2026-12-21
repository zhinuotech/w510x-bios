#!/usr/bin/env python3
"""Static structural scan of a firmware image: FV headers, PE/TE images,
entropy per block, and tail-region summary. Read-only."""
import sys, math, struct, collections

path = sys.argv[1]
data = open(path, 'rb').read()
n = len(data)
print(f"file={path} size={n} ({n:#x})")

def guid_str(g):
    """16 raw LE bytes -> canonical GUID string."""
    import struct as _s
    d1, d2, d3 = _s.unpack_from('<IHH', g, 0)
    return f"{d1:08x}-{d2:04x}-{d3:04x}-{g[8:10].hex()}-{g[10:16].hex()}"

KNOWN_FFS = {
    '8c8ce578-8a3d-4f1c-9935-896185c32dd3': 'FFS2',
    '5473c07a-3dcb-4dca-bd6f-1e9689e7349a': 'FFS3',
}

def find(sig, start=0):
    out = []
    i = data.find(sig, start)
    while i != -1:
        out.append(i)
        i = data.find(sig, i + 1)
    return out

# ---- FV headers: EFI_FIRMWARE_VOLUME_HEADER has Signature '_FVH' at +0x28 ----
print("\n=== _FVH occurrences (FV base = hit-0x28) ===")
fvhs = find(b'_FVH')
for h in fvhs:
    base = h - 0x28
    if base < 0:
        continue
    zero, fsguid, fvlen, sig, attr, hdrlen, cksum, extoff, rsvd, rev = struct.unpack_from('<16s16sQ4sIHHHBB', data, base)
    print(f"  FV base={base:#010x} len={fvlen:#x} hdrlen={hdrlen:#x} rev={rev} attr={attr:#06x} fsguid={guid_str(fsguid)} {KNOWN_FFS.get(guid_str(fsguid), '')}")

# ---- PE / TE images ----
print("\n=== PE images (MZ + PE\\0\\0) ===")
mz = find(b'MZ')
pe_offs = find(b'PE\x00\x00')
print(f"  MZ count={len(mz)}  PE\\0\\0 count={len(pe_offs)}")
mach = collections.Counter()
valid = []
for p in pe_offs:
    m = struct.unpack_from('<H', data, p + 4)[0]
    mach[m] += 1
    valid.append(p)
for m, c in mach.items():
    name = {0xaa64: 'ARM64', 0x8664: 'X64', 0x1c0: 'ARM', 0x14c: 'I386', 0xe0: 'RISCV64'}.get(m, '?')
    print(f"  machine={m:#06x} {name}: {c}")
# Section names to find .efi sections
print("  first 10 PE offsets:", [hex(x) for x in valid[:10]])

# ---- Entropy per 64 KiB block ----
print("\n=== Entropy per 64KiB block (only non-zero, summarised) ===")
BS = 0x10000
ents = []
for off in range(0, n, BS):
    blk = data[off:off + BS]
    if not blk:
        break
    if blk.count(0) == len(blk):
        ents.append((off, -1.0))  # all zero
        continue
    cnt = collections.Counter(blk)
    e = -sum((c / len(blk)) * math.log2(c / len(blk)) for c in cnt.values())
    ents.append((off, e))
hi = [(o, e) for o, e in ents if e >= 7.5]
lo = [(o, e) for o, e in ents if 0 <= e < 5]
mid = [(o, e) for o, e in ents if 5 <= e < 7.5]
zz = [(o, e) for o, e in ents if e < 0]
print(f"  blocks total={len(ents)}  all-zero={len(zz)}  low(<5)={len(lo)}  mid={len(mid)}  high(>=7.5)={len(hi)}")
# print contiguous high-entropy ranges
def ranges(lst):
    lst = sorted(lst)
    out = []
    for o, e in lst:
        if out and o == out[-1][1]:
            out[-1][1] = o + BS
            out[-1][2] = max(out[-1][2], e)
            out[-1][3] += 1
        else:
            out.append([o, o + BS, e, 1])
    return out
print("  HIGH-entropy (>=7.5) ranges:")
for a, b, e, c in ranges(hi):
    print(f"    {a:#010x}-{b:#010x} ({b-a:#x}) blocks={c} maxH={e:.2f}")
print("  ZERO ranges:")
for a, b, e, c in ranges(zz):
    print(f"    {a:#010x}-{b:#010x} ({b-a:#x}) blocks={c}")

# ---- Tail region ----
print("\n=== Tail region beyond 16MiB (0x1000000) ===")
tail = data[0x1000000:]
print(f"  tail len={len(tail):#x}")
print("  tail head 256:")
for i in range(0, 256, 32):
    print("   ", tail[i:i+32].hex())
print("  tail nonzero bytes:", sum(1 for b in tail if b), "of", len(tail))
# nonzero extents in tail
nz = [i for i, b in enumerate(tail) if b]
if nz:
    print(f"  tail nonzero first={nz[0]:#x} last={nz[-1]:#x}")
    for a, b, e, c in ranges([(0x1000000 + o, 0) for o in nz]):
        print(f"    nonzero range {a:#010x}-{b:#010x}")

# ---- First 0x1000 bytes summary: where does real data start ----
print("\n=== Header region (first 0x1000) ===")
nz = [i for i, b in enumerate(data[:0x1000]) if b]
print(f"  nonzero first={nz[0]:#x} last={nz[-1]:#x} count={len(nz)}")
for a, b, e, c in ranges([(o, 0) for o in nz]):
    print(f"    nonzero range {a:#010x}-{b:#010x} ({b-a:#x})")
