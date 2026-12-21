#!/bin/bash
# 把 gui/w510ui.efi 装到 W510 的 ESP 上：\EFI\w510\W510UI.EFI（固件的启动管理器只能从 ESP 上启动程序，GRUB 那条路不算）。
# 只拷文件并两端核对 sha256：不改 NVRAM、不重启。F2 的指向要在新界面的高级模式里点"F2 设置"才会改，见接管文档 §11.11。
# 用法: [W510_HOST=...] w510-ui-install.sh [要装的 .efi]        默认 gui/w510ui.efi（交互版，不带 --selftest/--emu）
set -euo pipefail

HOST=${W510_HOST:-}
[[ -n $HOST ]] || { echo "请先指定真机: export W510_HOST=用户名@地址" >&2; exit 2; }
ROOT=$(cd "$(dirname "$0")/.." && pwd)
APP=${1:-$ROOT/gui/w510ui.efi}
[[ -f $APP ]] || { echo "缺 $APP（先跑 gui/build.sh）" >&2; exit 1; }
sha=$(sha256sum "$APP" | cut -d' ' -f1)

scp -q "$APP" "$HOST:/tmp/W510UI.EFI"
# 末尾的 sync 不能省：固件是从 FAT 目录里直接读文件的，不落盘的话重启后它读到的可能还是旧内容（12-03 13:49 那次切换程序白跑，很可能就是这个原因）
ssh "$HOST" 'sudo install -d -m 755 /boot/efi/EFI/w510 && sudo install -m 644 /tmp/W510UI.EFI /boot/efi/EFI/w510/W510UI.EFI && rm -f /tmp/W510UI.EFI && sync'
[[ "$(ssh "$HOST" 'sudo sha256sum /boot/efi/EFI/w510/W510UI.EFI | cut -d" " -f1')" == "$sha" ]] || { echo "W510 上的文件和本地不一致，停止" >&2; exit 1; }
echo "已装到 ESP：/boot/efi/EFI/w510/W510UI.EFI（$(stat -c %s "$APP") 字节，sha256 $sha）"
echo "没有改 NVRAM，也没有重启。若 F2 已指向固件里的这份界面（12-03 起），开机直接按 F2 即可；要改 F2 的指向用 EXTRA_DEFS=-DF2_TARGET_FV 的一次性程序（见接管文档 §11.12）。"
