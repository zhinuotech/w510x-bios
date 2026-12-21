#!/bin/bash
# 在 QEMU（virt 机型）+ AAVMF 里跑 w510ui.efi 的自测版：程序启动 2.5 秒后自己截两张图（EZ 页、高级页）、写日志，然后冷复位，
# QEMU 因为 -no-reboot 退出。产物在 build/qemu/：shot0.png / shot1.png（截图）、W510UI_LOG.TXT（运行日志）、serial.log。
# 用法: qemu_test.sh [宽x高]        默认 1920x1080；4K 用 3840x2160
set -e -o pipefail
qemu_rc=0
cd "$(dirname "$0")"
RES=${1:-1920x1080}
W=${RES%x*}; H=${RES#*x}
./build.sh --selftest --debug --emu | tail -2
D=build/qemu
rm -rf $D; mkdir -p $D
truncate -s 120M $D/disk.img      # 4K 下截图缩成 1080p 存，两张 12MB
mkfs.vfat $D/disk.img >/dev/null
mmd -i $D/disk.img ::/EFI ::/EFI/BOOT ::/EFI/ubuntu
# 程序靠 \EFI\ubuntu\grubaa64.efi 认 ESP，测试盘上放个空文件充当
: > $D/grubaa64.efi
mcopy -i $D/disk.img $D/grubaa64.efi ::/EFI/ubuntu/grubaa64.efi
mcopy -i $D/disk.img w510ui.efi ::/EFI/BOOT/BOOTAA64.EFI
cp /usr/share/AAVMF/AAVMF_VARS.fd $D/vars.fd
timeout 150 qemu-system-aarch64 -M virt -cpu cortex-a57 -m 1024 -display none -no-reboot \
    -device virtio-gpu-pci,xres=$W,yres=$H \
    -device virtio-keyboard-pci -device virtio-mouse-pci \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/AAVMF/AAVMF_CODE.fd \
    -drive if=pflash,format=raw,file=$D/vars.fd \
    -drive format=raw,if=virtio,file=$D/disk.img -serial file:$D/serial.log
echo "qemu 退出码: $?"
mcopy -i $D/disk.img -o ::/W510UI_SHOT0.BMP $D/shot0.bmp
mcopy -i $D/disk.img -o ::/W510UI_SHOT1.BMP $D/shot1.bmp
mcopy -i $D/disk.img -o ::/W510UI_LOG.TXT $D/W510UI_LOG.TXT
convert $D/shot0.bmp $D/shot0.png
convert $D/shot1.bmp $D/shot1.png
echo "=== 串口 ==="; tr -d '\r' < $D/serial.log | grep -a -v "^\s*$" | tail -30 | cut -c1-160; echo "=== 运行日志 ==="
cat $D/W510UI_LOG.TXT
echo "=== 截图: $PWD/$D/shot0.png（EZ 页）、shot1.png（高级页）==="
