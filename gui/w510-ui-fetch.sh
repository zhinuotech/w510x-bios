#!/bin/bash
# 取回 w510ui 在真机上留下的截图和日志（ESP 根目录），存到 gui/real/，BMP 转成 PNG。只读，不改真机上的任何东西。
# 用法: [W510_HOST=...] w510-ui-fetch.sh        （真机用 W510_HOST=用户名@地址 指定，必须设置）
set -euo pipefail
HOST=${W510_HOST:-}
[[ -n $HOST ]] || { echo "请先指定真机: export W510_HOST=用户名@地址" >&2; exit 2; }
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=$ROOT/gui/real
mkdir -p $OUT
for f in W510UI_SHOT0.BMP W510UI_SHOT1.BMP W510UI_LOG.TXT; do
    if ssh "$HOST" "sudo test -f /boot/efi/$f"; then
        ssh "$HOST" "sudo cat /boot/efi/$f" > $OUT/$f
        echo "取回 $f（$(stat -c %s $OUT/$f) 字节）"
    else
        echo "真机的 ESP 根目录没有 $f"
    fi
done
for b in $OUT/W510UI_SHOT*.BMP; do
    [[ -s $b ]] && convert "$b" "${b%.BMP}.png" && echo "→ ${b%.BMP}.png"
done
if [[ -s $OUT/W510UI_LOG.TXT ]]; then
    echo "=== 日志（去掉按键行）==="; grep -a -v "key scan" $OUT/W510UI_LOG.TXT | cut -c1-170
fi
