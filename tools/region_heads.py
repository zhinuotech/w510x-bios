#!/usr/bin/env python3
"""Dump the header at the start of data (skipping 0xFF / 0x00 padding) for a
list of region starts, and look for Cortex-M style vector tables and the
0x14004000 sign-header magic throughout the file."""
import sys, struct

data = open(sys.argv[1], 'rb').read()
starts = [int(x, 0) for x in sys.argv[2:]]

def hexdump(off, n):
    for i in range(0, n, 32):
        chunk = data[off+i:off+i+32]
        asc = ''.join(chr(c) if 32 <= c < 127 else '.' for c in chunk)
        print(f"    {off+i:08x}: {chunk.hex()}  {asc}")

for s in starts:
    # skip padding 0xFF / 0x00
    p = s
    while p < len(data) and data[p] in (0xFF, 0x00):
        p += 1
    # back up to 4-byte alignment
    q = p
    while q > s and data[q-1] in (0xFF, 0x00):
        q -= 1
    print(f"\n=== region start {s:#x}: first data byte at {p:#x} (aligned {q:#x}) ===")
    hexdump(q, 160)
    # u32 view of the first 16 words
    print("    u32 LE:", ' '.join(f"{struct.unpack_from('<I', data, q+4*i)[0]:08x}" for i in range(16)))
    print("    u32 BE:", ' '.join(f"{struct.unpack_from('>I', data, q+4*i)[0]:08x}" for i in range(16)))

# search for sign-header magic 0x14004000 anywhere
print("\n=== occurrences of LE magic 0x14004000 ===")
i = data.find(b'\x00\x40\x00\x14')
while i != -1:
    print(f"  {i:#x}", end='')
    i = data.find(b'\x00\x40\x00\x14', i+1)
print()
