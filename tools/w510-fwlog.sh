#!/bin/bash
# 把一个 EFI 程序装到 W510 上，借现成的 GRUB 启动项 "W510 flasher TEST (read-only)" 引导
# （该项 chainload /boot/w510/FLASH_TEST.EFI），所以不改 GRUB 配置、不跑 update-grub。
# 默认装取证程序 efi/fwlog.efi；W510_APP=efi/settimeout.efi 之类的环境变量可以换成别的程序。
# 原来的 FLASH_TEST.EFI 第一次会被备份成 FLASH_TEST.EFI.orig。默认只设置一次性启动项，不重启。
# 用法: [W510_APP=efi/xxx.efi] w510-fwlog.sh [--reboot]   （真机用 W510_HOST=用户名@地址 指定，必须设置）
#
# 启动后程序自己决定停多久、何时冷复位；取证程序的结果文件在 ESP 根目录 /boot/efi/W510_FWLOG.BIN。
set -euo pipefail

HOST=${W510_HOST:-}
[[ -n $HOST ]] || { echo "请先指定真机: export W510_HOST=用户名@地址" >&2; exit 2; }
ROOT=$(cd "$(dirname "$0")/.." && pwd)
ENTRY="W510 flasher TEST (read-only)"
APP=${W510_APP:-$ROOT/efi/fwlog.efi}
[[ $# -eq 0 || ( $# -eq 1 && $1 == --reboot ) ]] || { echo "用法: $0 [--reboot]" >&2; exit 2; }
[[ -f $APP ]] || { echo "缺 $APP（先跑 efi/build_efi.sh <源文件名>）" >&2; exit 1; }
sha=$(sha256sum "$APP" | cut -d' ' -f1)

scp -q "$APP" "$HOST:/tmp/FLASH_TEST.EFI"
ssh "$HOST" "sudo sh -c 'cd /boot/w510 && { [ -e FLASH_TEST.EFI.orig ] || cp -p FLASH_TEST.EFI FLASH_TEST.EFI.orig; } &&
                             install -m 644 /tmp/FLASH_TEST.EFI FLASH_TEST.EFI && rm -f /tmp/FLASH_TEST.EFI && ls -la /boot/w510/'"
[[ "$(ssh "$HOST" 'sha256sum /boot/w510/FLASH_TEST.EFI | cut -d" " -f1')" == "$sha" ]] || { echo "W510 上的 FLASH_TEST.EFI 和本地 $(basename "$APP") 不一致，停止" >&2; exit 1; }
ssh "$HOST" "sudo grub-reboot '$ENTRY' && sudo grub-editenv list"
echo "已就位：下一次重启会先运行 $(basename "$APP")（它自己冷复位），再进默认启动项。"
if [[ ${1:-} == --reboot ]]; then
    ssh "$HOST" 'sudo systemctl reboot'
else
    echo "确认后执行: ssh $HOST sudo systemctl reboot"
fi
