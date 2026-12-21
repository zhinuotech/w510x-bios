#!/bin/bash
# make_usb_image.sh <目标: 磁盘设备或镜像文件> <文件根目录>
# 把目标整盘重做成：GPT + 一个 FAT32 分区（EFI 系统分区类型，占满整盘），内容取自文件根目录。
# ！！！会清空目标上的全部内容。用于 U 盘 /dev/sda 之前必须先备份。
set -euo pipefail
DEV=$1
ROOT=$2
[[ -b $DEV || -f $DEV ]] || { echo "目标不存在: $DEV" >&2; exit 1; }
[[ -f $ROOT/EFI/BOOT/BOOTAA64.EFI && -f $ROOT/vmlinuz && -f $ROOT/initrd.img ]] || { echo "文件根目录不完整: $ROOT" >&2; exit 1; }

IS_IMG=0
if [[ -f $DEV ]]; then
    IS_IMG=1
    LOOP=$(sudo -n losetup -fP --show "$DEV")
    PART=${LOOP}p1          # loop 设备的分区是 loopXpY
else
    LOOP=$DEV
    PART=${LOOP}1           # 真实磁盘的分区是 sdX1
fi
cleanup() {
    sudo -n umount /mnt/usbmake 2>/dev/null || true
    (( IS_IMG )) && sudo -n losetup -d "$LOOP" 2>/dev/null || true
}
trap cleanup EXIT

# GPT: 保护性 MBR 由 sgdisk 自动写；分区类型 = EFI 系统分区，并设置 ESP 属性位
sudo -n sgdisk -o -n 1:0:0 -t 1:C12A7328-F81F-11D2-BA4B-00A0C93EC93B -A 1:set:2 -c 1:W510_RESCUE "$LOOP" >/dev/null
# 不要用 partprobe / udevadm settle：这台工作站的 udevd 有卡死的 worker（2026-12-03 凌晨起），settle 会永远等下去
(( IS_IMG )) || sudo -n blockdev --rereadpt "$LOOP" 2>/dev/null || true
for i in 1 2 3 4 5 6 7 8 9 10; do [[ -b $PART ]] && break; sleep 1; done
[[ -b $PART ]] || { echo "分区节点 $PART 没有出现" >&2; exit 1; }
sudo -n mkfs.vfat -F 32 -n W510_RESCUE "$PART" >/dev/null
sudo -n mkdir -p /mnt/usbmake
sudo -n mount -o utf8=yes "$PART" /mnt/usbmake
# FAT 不支持 chown/chmod：用 cp -r（rsync -a 会因为改不了属主而报错退出）
sudo -n cp -r "$ROOT"/. /mnt/usbmake/
sync
echo "=== 写入的内容 ==="
sudo -n find /mnt/usbmake -maxdepth 3 -not -path '*/arm64-efi/*' | sort | sed 's|/mnt/usbmake||' | head -40
sudo -n du -sh /mnt/usbmake | awk '{print "合计:", $1}'
sudo -n umount /mnt/usbmake
(( IS_IMG )) && sudo -n losetup -d "$LOOP"
trap - EXIT
echo "完成: $DEV"
