#!/bin/bash
# 本地交叉构建 efi/fwlog.c -> efi/fwlog.efi。不依赖 /tmp：
# gnu-efi aarch64 的头文件和链接脚本在 efi/gnu-efi-arm64/root/usr（从 Ubuntu 的 gnu-efi_4.0.0-1_arm64.deb 解出），
# elf2efi.py 需要的 PE 头桩是 efi/pe-stub.efi（由 pe_stub.c 用 objcopy -O efi-app-aarch64 生成）。
set -e
cd "$(dirname "$0")"
EFI=$PWD/gnu-efi-arm64/root/usr
CC=${CROSS_COMPILE:-aarch64-linux-gnu-}gcc
LD=${CROSS_COMPILE:-aarch64-linux-gnu-}ld
CFLAGS="-fno-pic -ffreestanding -nostdlib -fno-builtin -fshort-wchar -O2 -Wall $EXTRA_CFLAGS -I$EFI/include/efi -I$EFI/include/efi/aarch64"
LDFLAGS="-nostdlib -shared -Bsymbolic -T $EFI/lib/elf_aarch64_efi.lds -e efi_main"
SRC=${1:-fwlog}; OUT=${SRC}.efi
mkdir -p build
$CC $CFLAGS -c $SRC.c -o build/$SRC.o
$LD $LDFLAGS build/$SRC.o -o build/$SRC.so
python3 -I elf2efi.py build/$SRC.so $OUT
ls -la $OUT
