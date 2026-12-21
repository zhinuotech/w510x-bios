#!/bin/bash
# 交叉编译 fdtstub.c → w510fdtstub.efi（DXE 驱动，PE 子系统 0x0B）和 w510fdtstub-app.efi（应用程序，子系统 0x0A）。
# 复用 efi/ 里的 gnu-efi 头、链接脚本和 elf2efi.py（同 gui/build.sh）；设备树用 dtc 编成 .dtb 再转成 C 数组。
# 用法: build.sh [--test-remove]   DTC=... 可指定 dtc 的路径（默认用系统里的 dtc）
#   --test-remove = 额外编一个只给 QEMU 测试用的 build/w510fdtstub-remove.efi（摘掉设备树配置表，复现故障用）
set -e
cd "$(dirname "$0")"
ROOT=$PWD/../..
EFI=$ROOT/efi/gnu-efi-arm64/root/usr
DTC=${DTC:-dtc}
CC=${CROSS_COMPILE:-aarch64-linux-gnu-}gcc
LD=${CROSS_COMPILE:-aarch64-linux-gnu-}ld
NM=${CROSS_COMPILE:-aarch64-linux-gnu-}nm
CFLAGS="-std=gnu11 -fno-pic -ffreestanding -nostdlib -fno-builtin -fno-tree-loop-distribute-patterns -fno-stack-protector -fshort-wchar -O2 -Wall -Wextra -I build -I $EFI/include/efi -I $EFI/include/efi/aarch64"
LDFLAGS="-nostdlib -shared -Bsymbolic -T $EFI/lib/elf_aarch64_efi.lds -e efi_main"

mkdir -p build
"$DTC" -I dts -O dtb -o build/fdt_stub.dtb fdtstub.dts 2>&1 | grep -v "unit address" || true
python3 -I - <<'EOF'
blob = open('build/fdt_stub.dtb', 'rb').read()
with open('build/fdt_stub.h', 'w') as f:
    f.write('/* 由 build.sh 从 fdtstub.dts 生成，别手改 */\nstatic const unsigned char fdt_stub[] = {\n')
    for i in range(0, len(blob), 12):
        f.write('    ' + ' '.join('0x%02x,' % b for b in blob[i:i + 12]) + '\n')
    f.write('};\n')
print("fdt_stub.dtb: %d 字节" % len(blob))
EOF

link() {   # link <输出 .efi> <子系统 0x0A|0x0B> [额外宏]
    local out=$1 sub=$2; shift 2
    local defs=""
    for d in "$@"; do defs="$defs -D$d"; done
    mkdir -p build/$out.d
    $CC $CFLAGS $defs -c fdtstub.c -o build/$out.d/fdtstub.o
    $LD $LDFLAGS build/$out.d/fdtstub.o -o build/$out.d/fdtstub.so
    # 共享链接不报未定义符号，得自己查：这里应该一个都没有
    local undef
    undef=$($NM -u build/$out.d/fdtstub.so | grep -v "^$" | grep -v " _end\| _edata\| _text\| _data\| ImageBase\| _DYNAMIC" || true)
    if [[ -n $undef ]]; then echo "$out: 有未定义的符号，上机会崩：" >&2; echo "$undef" >&2; exit 1; fi
    python3 -I $ROOT/efi/elf2efi.py build/$out.d/fdtstub.so $out >/dev/null
    python3 -I - "$out" "$sub" <<'EOF'
import struct, sys
path, sub = sys.argv[1], int(sys.argv[2], 0)
pe = bytearray(open(path, 'rb').read())
lfanew = struct.unpack_from('<I', pe, 0x3C)[0]
opt = lfanew + 4 + 20
assert pe[lfanew:lfanew + 4] == b'PE\0\0' and struct.unpack_from('<H', pe, lfanew + 4)[0] == 0xAA64, '不是 arm64 PE'
assert struct.unpack_from('<H', pe, opt)[0] == 0x20B, '不是 PE32+'
assert struct.unpack_from('<H', pe, opt + 68)[0] == 10, 'elf2efi.py 输出的子系统不是应用程序（10），布局和预期不符'
struct.pack_into('<H', pe, opt + 68, sub)
open(path, 'wb').write(pe)
print("%s: %d 字节，子系统 %#x，入口 RVA %#x" % (path, len(pe), sub, struct.unpack_from('<I', pe, opt + 16)[0]))
EOF
}
link w510fdtstub-app.efi 0x0A APP_MODE
link w510fdtstub.efi 0x0B
[[ " $* " == *" --test-remove "* ]] && link build/w510fdtstub-remove.efi 0x0B TEST_REMOVE
sha256sum w510fdtstub.efi w510fdtstub-app.efi | cut -c1-16,65-
