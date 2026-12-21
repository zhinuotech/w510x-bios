#!/usr/bin/env python3
"""列出 16MB flash 镜像里 NVRAM 变量区的 UEFI 变量（只读）。
用法: nvram_dump.py <16M.bin> [--base 0xBD0000] [--size 0x10000] [--live] [--name 子串] [--data] [--dp]
默认 Bank A 变量区 0xBD0000 起 64KB（后一个 64KB 是 FTW 备份区；Bank B 对应 0xFD0000）。
--live 只列状态为"已添加"的条目（变量改写是追加新条目，旧条目标删除；同名取最后一个 live 的）。
--data 打印数据十六进制；--dp 把数据当设备路径列表解码（ConIn/ConOut/ErrOut/BootXXXX）。
条目格式是 edk2 非认证变量头（StartId 0x55AA）0x20 字节 + 名字(UTF-16) + 数据，4 字节对齐。"""
import argparse
import re
import struct
import sys
import uuid

STATES = {0x3f: 'ADDED', 0x7f: 'HDR-VALID', 0xfd: 'DELETED', 0xfe: 'DEL-TRANS', 0xff: 'ERASED'}

GUIDS = {
    '8be4df61-93ca-11d2-aa0d-00e098032b8c': 'gEfiGlobalVariableGuid',
    'ddcf3616-3275-4164-98b6-fe85707ffe7d': 'gEfiVariableGuid',
    '387477c2-69c7-11d2-8e39-00a0c969723b': 'SimpleTextOut',
    'e0c14753-f9be-11d2-9a0c-0090273fc14d': 'PcAnsi',
    'dfa66065-b419-11d3-9a2d-0090273fc14d': 'VT100',
    '7baec70b-57e0-4c76-8e87-2f9e28088343': 'VT100+',
    'ad15a0d6-8bec-4acf-a073-d01de44e8f3f': 'VTUTF8',
    '42927b59-58fc-41be-8f59-d17c021a7013': 'OemConfig',
}

TYP = {0x01: 'HW', 0x02: 'ACPI', 0x03: 'MSG', 0x04: 'MEDIA', 0x05: 'BIOS', 0x7f: 'END'}
SUB = {(0x01, 0x01): 'PCI', (0x01, 0x03): 'MemMapped', (0x01, 0x04): 'VenHw', (0x01, 0x05): 'Controller',
       (0x02, 0x01): 'HID', (0x02, 0x02): 'HIDEx', (0x02, 0x03): 'ADR',
       (0x03, 0x01): 'UART', (0x03, 0x02): 'USB', (0x03, 0x0a): 'VenMsg', (0x03, 0x0b): 'Mac', (0x03, 0x0c): 'IPv4',
       (0x03, 0x0d): 'IPv6', (0x03, 0x0e): 'UARTx', (0x03, 0x0f): 'USBClass', (0x03, 0x10): 'USBWWID', (0x03, 0x12): 'SATA',
       (0x04, 0x01): 'VenMedia', (0x04, 0x02): 'FilePath', (0x04, 0x04): 'FvFile', (0x04, 0x05): 'Fv',
       (0x05, 0x01): 'BootSpec', (0x7f, 0xff): 'EndEntire', (0x7f, 0x01): 'EndInstance'}


def guid(b):
    return str(uuid.UUID(bytes_le=b))


def eisa(u):
    return ''.join(chr(((u >> s) & 0x1f) + 0x40) for s in (26, 21, 16)) + f"{u & 0xffff:04X}"


def node(t, s, body):
    name = SUB.get((t, s), f'sub-{s:02x}')
    if t == 0x02 and s == 0x01:
        hid, uid = struct.unpack_from('<II', body)
        return f"HID({eisa(hid)},{uid})"
    if t == 0x01 and s == 0x01:
        return f"PCI({body[1]:02x}:{body[0]:02x})"
    if t == 0x02 and s == 0x03:
        return f"ADR(0x{struct.unpack_from('<I', body)[0]:08x})"
    if t == 0x03 and s == 0x0e and len(body) == 15:
        # Byosoft 私有变体: Reserved u32, BaudRate u32, u32, DataBits, Parity, StopBits
        _r, baud, _x, db, par, sb = struct.unpack_from('<IIIBBB', body)
        return f"UART({baud},{db}{'DNEMOS'[par] if par < 6 else '?'}{'1' if sb == 1 else sb})"
    if t == 0x03 and s == 0x0f:
        vid, pid, cls, sub, proto = struct.unpack_from('<HHBBB', body)
        kind = {1: 'keyboard', 2: 'mouse'}.get(proto, '') if cls == 3 else ''
        return f"USBClass({vid:04x}:{pid:04x} class={cls:02x} sub={sub} proto={proto}{'' if cls != 3 else ' HID'} {kind})".rstrip()
    if t == 0x03 and s == 0x01:
        _res, baud, db, par, sb, fc = struct.unpack_from('<IIBBBB', body)
        return f"UART({baud},{db},{par},{sb},flow={fc})"
    if t == 0x04 and s == 0x02:
        return "FilePath(" + body.decode('utf-16-le', 'replace').rstrip('\0') + ")"
    if (t == 0x01 and s == 0x04) or (t == 0x03 and s == 0x0a) or (t == 0x04 and s in (0x01, 0x04, 0x05)):
        g = guid(body[:16])
        return f"{name}({g}{' ' + GUIDS[g] if g in GUIDS else ''})"
    return f"{name}[{body.hex()}]"


def decode_dp(data):
    out, cur, off = [], [], 0
    while off + 4 <= len(data):
        t, s, ln = data[off], data[off + 1], struct.unpack_from('<H', data, off + 2)[0]
        if ln < 4 or off + ln > len(data):
            cur.append(f"BAD-DP@{off}")
            break
        if t == 0x7f:
            if s == 0xff:
                out.append(' / '.join(cur))
                cur = []
            off += ln
            continue
        cur.append(node(t, s, data[off + 4:off + ln]))
        off += ln
    if cur:
        out.append(' / '.join(cur) + ' (unterminated)')
    return out


def variables(region, base):
    """依次产出 (镜像偏移, 状态, 属性, GUID, 名字, 数据)。"""
    off = 0x40
    while off + 0x20 <= len(region):
        if region[off:off + 2] == b'\xaa\x55':
            state, _r, _a, nsize, dsize = struct.unpack_from('<BBIII', region, off + 2)
            if state in STATES and 2 <= nsize <= 4096 and off + 0x20 + nsize + dsize <= len(region):
                break
        off += 2
    while off + 0x20 <= len(region):
        if region[off:off + 2] != b'\xaa\x55':
            break
        state, _r, attr, nsize, dsize = struct.unpack_from('<BBIII', region, off + 2)
        if off + 0x20 + nsize + dsize > len(region):
            print(f"!! 0x{base + off:x} 头部尺寸越界，停止", file=sys.stderr)
            break
        name = region[off + 0x20:off + 0x20 + nsize].decode('utf-16-le', 'replace').rstrip('\0')
        data = region[off + 0x20 + nsize:off + 0x20 + nsize + dsize]
        yield base + off, state, attr, guid(region[off + 0x10:off + 0x20]), name, data
        off = (off + 0x20 + nsize + dsize + 3) & ~3


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('image')
    ap.add_argument('--base', type=lambda x: int(x, 0), default=0xBD0000)
    ap.add_argument('--size', type=lambda x: int(x, 0), default=0x10000)
    ap.add_argument('--live', action='store_true', help='只列 ADDED 状态')
    ap.add_argument('--name', help='名字含该子串')
    ap.add_argument('--data', action='store_true')
    ap.add_argument('--dp', action='store_true')
    a = ap.parse_args()
    img = open(a.image, 'rb').read()
    for off, state, attr, g, name, data in variables(img[a.base:a.base + a.size], a.base):
        if a.live and state != 0x3f:
            continue
        if a.name and a.name not in name:
            continue
        print(f"0x{off:07x} {STATES.get(state, hex(state)):9s} attr=0x{attr:08x} {g} {name!r} size=0x{len(data):x}")
        if a.dp and re.match(r'^Boot[0-9A-Fa-f]{4}$', name) and len(data) > 6:
            # EFI_LOAD_OPTION: Attributes u32, FilePathListLength u16, 描述(UTF-16), 设备路径, 可选数据
            ln = struct.unpack_from('<H', data, 4)[0]
            end = next(i for i in range(6, len(data) - 1, 2) if data[i:i + 2] == b'\0\0')
            desc = data[6:end].decode('utf-16-le', 'replace')
            dstart = end + 2
            print(f"       LOAD_OPTION attr=0x{struct.unpack_from('<I', data)[0]:x} desc={desc!r} dp_len=0x{ln:x} extra=0x{len(data) - dstart - ln:x}")
            data = data[dstart:dstart + ln]
        if a.dp:
            for p in decode_dp(data):
                print('      ', p)
        elif a.data:
            for i in range(0, min(len(data), 256), 16):
                print(f"        {i:04x}: {data[i:i + 16].hex(' ')}")
            if len(data) > 256:
                print(f"        ... ({len(data) - 256} more bytes)")


if __name__ == '__main__':
    main()
