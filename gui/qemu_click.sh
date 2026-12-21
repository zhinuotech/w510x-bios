#!/bin/bash
# 交互测试：在 QEMU 里跑 w510ui.efi，用 QMP 注入按键走一遍界面（见 qemu_click.py）：EZ 模式改等待时间和启动顺序，
# 高级模式切分类、改设置、走风险确认框，最后经退出确认框冷复位。
# 产物在 build/click/：shot0..9.png、serial.log。
# 用法: qemu_click.sh [宽x高]
set -o pipefail
cd "$(dirname "$0")"
RES=${1:-1920x1080}
W=${RES%x*}; H=${RES#*x}
./build.sh --debug --emu | tail -1 || exit 1
D=build/click
rm -rf $D; mkdir -p $D
truncate -s 200M $D/disk.img      # 每张截图 6.2MB，32M 不够
mkfs.vfat $D/disk.img >/dev/null
mmd -i $D/disk.img ::/EFI ::/EFI/BOOT ::/EFI/ubuntu
: > $D/grubaa64.efi
mcopy -i $D/disk.img $D/grubaa64.efi ::/EFI/ubuntu/grubaa64.efi
mcopy -i $D/disk.img w510ui.efi ::/EFI/BOOT/BOOTAA64.EFI
cp /usr/share/AAVMF/AAVMF_VARS.fd $D/vars.fd
timeout 180 qemu-system-aarch64 -M virt -cpu cortex-a57 -m 1024 -display none -no-reboot \
    -device virtio-gpu-pci,xres=$W,yres=$H -device qemu-xhci -device usb-kbd -device usb-mouse \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/AAVMF/AAVMF_CODE.fd \
    -drive if=pflash,format=raw,file=$D/vars.fd \
    -drive format=raw,if=virtio,file=$D/disk.img -serial file:$D/serial.log \
    -qmp unix:$D/qmp.sock,server,nowait &
QPID=$!
# 等程序画出第一帧
for i in $(seq 1 90); do
    grep -a -q "first frame" $D/serial.log 2>/dev/null && break
    sleep 1
done
grep -a -q "first frame" $D/serial.log || { echo "程序没起来"; kill $QPID 2>/dev/null; exit 1; }
python3 qemu_click.py $D/qmp.sock $W $H $PWD/$D/serial.log $PWD/$D $D/disk.img || { echo "注入脚本失败"; kill $QPID 2>/dev/null; exit 1; }
# 等它自己冷复位退出（最多 60 秒），不然就收掉
for i in $(seq 1 60); do kill -0 $QPID 2>/dev/null || break; sleep 1; done
kill $QPID 2>/dev/null; wait $QPID 2>/dev/null
echo "qemu 已结束"
for n in 0 1 2 3 4 5 6 7 8 9; do
    mcopy -i $D/disk.img -o ::/W510UI_SHOT$n.BMP $D/shot$n.bmp 2>/dev/null && convert $D/shot$n.bmp $D/shot$n.png && echo "截图 $n: $D/shot$n.png"
done
mcopy -i $D/disk.img -o ::/W510UI_LOG.TXT $D/W510UI_LOG.TXT 2>/dev/null
echo "=== 串口里的关键行 ==="
tr -d '\r' < $D/serial.log | grep -a -E "input:|SetVariable|key |exit:|first frame|perf" | cut -c1-150
