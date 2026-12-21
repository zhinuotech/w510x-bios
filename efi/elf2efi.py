#!/usr/bin/env python3
"""ELF64 (aarch64, gnu-efi 风格 -shared 镜像, 基址 0) -> PE32+ EFI 应用。
- 节按 ELF 虚拟地址原样放入 (RVA = vaddr)，因此 RELA 的 addend 就是目标 RVA
- 把 .rela 里的 R_AARCH64_RELATIVE 写回目标位置并生成 PE 重定位块 (IMAGE_REL_BASED_DIR64)
- JUMP_SLOT 一律解析到本镜像内符号 (用 nm)，同样写回 + 重定位
用法: elf2efi.py flash.so flash.efi [entry_symbol]
"""
import os, struct, subprocess, sys

elf_path, out_path = sys.argv[1], sys.argv[2]
entry_sym = sys.argv[3] if len(sys.argv) > 3 else None
e = open(elf_path, 'rb').read()
assert e[:4] == b'\x7fELF' and e[4] == 2 and struct.unpack_from('<H', e, 18)[0] == 0xB7, "需要 ELF64 aarch64"
e_entry = struct.unpack_from('<Q', e, 24)[0]
e_shoff = struct.unpack_from('<Q', e, 40)[0]
e_shentsize, e_shnum, e_shstrndx = struct.unpack_from('<HHH', e, 58)
shs = []
for i in range(e_shnum):
    s = e_shoff + i * e_shentsize
    name, typ, flags, addr, off, size, link, info, align, entsize = struct.unpack_from('<IIQQQQIIQQ', e, s)
    shs.append(dict(name=name, type=typ, flags=flags, addr=addr, off=off, size=size, link=link, info=info, entsize=entsize))
strtab = e[shs[e_shstrndx]['off']:shs[e_shstrndx]['off'] + shs[e_shstrndx]['size']]
def shname(s):
    n = strtab[s['name']:].index(b'\0'); return strtab[s['name']:s['name'] + n].decode()
for s in shs: s['nm'] = shname(s)
by = {s['nm']: s for s in shs}

# ---- 需要加载的节（保持 ELF 地址）----
load = []
for nm, chars in (('.text', 0x60000020), ('.rodata', 0x40000040), ('.data', 0xC0000040)):
    if nm in by:
        s = by[nm]
        load.append(dict(name=nm, rva=s['addr'], vsize=s['size'], data=bytearray(e[s['off']:s['off'] + s['size']]), chars=chars))
assert load[0]['name'] == '.text'
# 基址必须为 0（addend 即 RVA）
assert all(s['addr'] < 0x100000000 for s in shs), "镜像基址非 0"

# ---- 重定位 ----
def find_section(rva):
    for s in load:
        if s['rva'] <= rva < s['rva'] + s['vsize']: return s, rva - s['rva']
    return None, None
relocs = set()
# 重定位记录要么被 gnu-efi 的链接脚本合并进 .rela，要么被较新的 ld 单独留在 .rela.dyn / .rela.plt 里，
# 所以所有 .rela* 段都要扫（2026-12-03：只认 .rela 时漏掉了字符串指针数组的重定位，上机会乱码）
for rs in [s for s in shs if s['nm'] == '.rela' or s['nm'].startswith('.rela.')]:
    for i in range(rs['size'] // 24):
        off, info, add = struct.unpack_from('<QQq', e, rs['off'] + i * 24)
        rtype, sym = info & 0xffffffff, info >> 32
        sec, delta = find_section(off)
        if sec is None:
            continue  # 不在加载节里（如 .dynamic/.got），忽略
        if rtype == 0x403:      # R_AARCH64_RELATIVE
            struct.pack_into('<Q', sec['data'], delta, add & 0xFFFFFFFFFFFFFFFF)
            relocs.add(off)
        elif rtype in (0x401, 0x402):   # ABS64 / JUMP_SLOT -> 本地符号
            symtab = by['.dynsym']; strd = by['.dynstr']
            st = symtab['off'] + sym * 24
            st_name, st_info, st_other, st_shndx, st_value, st_size = struct.unpack_from('<IBBHQQ', e, st)
            n = strd['off'] + st_name; name = e[n:e.index(b'\0', n)].decode()
            if st_value == 0:
                raise SystemExit("符号 %s 未在镜像内解析" % name)
            struct.pack_into('<Q', sec['data'], delta, (st_value + add) & 0xFFFFFFFFFFFFFFFF)
            relocs.add(off)
        else:
            raise SystemExit("不支持的重定位类型 0x%x @0x%x" % (rtype, off))
relocs = sorted(relocs)
# ---- 生成 PE 重定位块 ----
blocks = bytearray()
pages = {}
for r in relocs: pages.setdefault(r & ~0xFFF, []).append(r & 0xFFF)
for page in sorted(pages):
    ents = pages[page]
    blk = bytearray(struct.pack('<II', page, 8 + 2 * len(ents) + (2 if len(ents) % 2 else 0)))
    for o in ents: blk += struct.pack('<H', (10 << 12) | o)     # IMAGE_REL_BASED_DIR64
    if len(ents) % 2: blk += b'\0\0'
    blocks += blk
reloc_rva = (max(s['rva'] + s['vsize'] for s in load) + 0xFFF) & ~0xFFF
load.append(dict(name='.reloc', rva=reloc_rva, vsize=len(blocks), data=blocks, chars=0x42000040))
print("节:", [(s['name'], hex(s['rva']), hex(s['vsize'])) for s in load], "重定位项:", len(relocs), "块字节:", len(blocks))

# ---- 入口 ----
entry = e_entry
if entry_sym:
    syms = subprocess.run(['nm', elf_path], capture_output=True, text=True).stdout
    for line in syms.splitlines():
        p = line.split()
        if len(p) == 3 and p[2] == entry_sym: entry = int(p[0], 16)
print("入口 RVA = 0x%x" % entry)

# ---- 组 PE ----
FA, SA = 0x200, 0x1000
HDR = 0x400
raw = bytearray(b'\0' * HDR)
sections = []
for s in load:
    off = len(raw)
    raw += s['data']
    raw += b'\0' * ((-len(raw)) % FA)
    sections.append((s['name'], s['rva'], s['vsize'], off, ((s['vsize'] + FA - 1) // FA) * FA, s['chars']))
size_image = (max(s['rva'] + s['vsize'] for s in load) + SA - 1) & ~(SA - 1)
size_code = sum(sz for n, r, v, o, sz, c in sections if n == '.text')
size_data = sum(sz for n, r, v, o, sz, c in sections if n != '.text')
opt = bytearray(240)
struct.pack_into('<H', opt, 0, 0x20B)                 # PE32+
struct.pack_into('<BB', opt, 2, 2, 46)                # linker version
struct.pack_into('<IIII', opt, 4, size_code, size_data, 0, entry)
struct.pack_into('<I', opt, 20, 0x4000)               # BaseOfCode
struct.pack_into('<Q', opt, 24, 0)                    # ImageBase
struct.pack_into('<II', opt, 32, SA, FA)
struct.pack_into('<HHHH', opt, 40, 1, 0, 1, 0)        # OS/Image version
struct.pack_into('<HH', opt, 48, 1, 0)                # Subsystem version
struct.pack_into('<IIII', opt, 52, 0, size_image, HDR, 0)   # Win32Ver, SizeOfImage, SizeOfHeaders, CheckSum
struct.pack_into('<H', opt, 68, 10)                   # Subsystem = EFI application
struct.pack_into('<H', opt, 70, 0)                    # DllCharacteristics
struct.pack_into('<QQQQ', opt, 72, 0, 0, 0, 0)        # stack/heap
struct.pack_into('<I', opt, 104, 0)                   # LoaderFlags
struct.pack_into('<I', opt, 108, 16)                  # NumberOfRvaAndSizes
rl = next(s for s in load if s['name'] == '.reloc')
struct.pack_into('<II', opt, 112 + 5 * 8, rl['rva'], rl['vsize'])   # Base Relocation Directory
coff = bytearray(20)
struct.pack_into('<HHIIIHH', coff, 0, 0xAA64, len(sections), 0, 0, 0, 240, 0x020E)
# DOS 头：沿用 binutils 生成的标准 0x80 字节桩（BFD 的 pei 识别器对它挑剔）。
# pe-stub.efi 由 pe_stub.c 生成：aarch64-linux-gnu-gcc -c -ffreestanding -fno-pic pe_stub.c &&
#   aarch64-linux-gnu-objcopy -O efi-app-aarch64 pe_stub.o pe-stub.efi
stub = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pe-stub.efi')
dos = bytearray(open(stub, 'rb').read()[:0x80])
assert len(dos) == 0x80 and struct.unpack_from('<I', dos, 0x3C)[0] == 0x80
pe = dos + b'PE\0\0' + coff + opt
for n, rva, vsize, off, sz, chars in sections:
    hdr = bytearray(40)
    name = n.encode()[:8]
    hdr[:len(name)] = name
    struct.pack_into('<IIIIIIHH', hdr, 8, vsize, rva, sz, off, 0, 0, 0, 0)
    struct.pack_into('<I', hdr, 36, chars)
    pe += hdr
assert len(pe) <= HDR, hex(len(pe))
raw[:len(pe)] = pe
open(out_path, 'wb').write(raw)
print("OK -> %s (%d bytes), SizeOfImage=0x%x" % (out_path, len(raw), size_image))
