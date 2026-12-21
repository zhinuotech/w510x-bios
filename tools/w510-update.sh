#!/bin/bash
# 把自签的 Firmware.bin 放到 W510 的 ESP 并写升级标志。默认不重启。
# 用法: w510-update.sh <Firmware.bin> [--reboot]        （真机用 W510_HOST=用户名@地址 指定，必须设置）
#
# 固件在下一次启动的 ReadyToBoot 阶段（上锁之前）验签、写片，结果写 \Huawei\UpdateResult.txt，
# 然后自己复位。再下一次开机 IMU 发现 B≠A 写 0x99AA，再一次开机 RecoveryBIOS 把 A 同步到 B。
# !! 标志一旦写上，之后任何一次重启都会触发升级。第一次测试时编程器/飞线必须在手边（接管文档 §5.6）。
set -euo pipefail

HOST=${W510_HOST:-}
[[ -n $HOST ]] || { echo "请先指定真机: export W510_HOST=用户名@地址" >&2; exit 2; }
[[ $# -eq 1 || ( $# -eq 2 && $2 == --reboot ) ]] || { echo "用法: $0 <Firmware.bin> [--reboot]" >&2; exit 2; }
FW=$1; REBOOT=${2:-}
[[ $(stat -c %s "$FW") -ge $((0x1000100)) ]] || { echo "$FW 小于 16MB+256B，不像升级包" >&2; exit 1; }
sha=$(sha256sum "$FW" | cut -d' ' -f1)

scp -q "$FW" "$HOST:/tmp/Firmware.bin"
# 顺手看一眼：ESP 剩余空间（要放得下 17MB），以及 GRUB 有没有残留的一次性启动项
ssh "$HOST" 'df -m /boot/efi | tail -1; echo "grub-editenv: $(sudo grub-editenv list 2>/dev/null | tr "\n" " ")"'
# 旧的标志和结果文件先清掉，免得把上一次的结果当成这次的
ssh "$HOST" 'sudo mkdir -p /boot/efi/Huawei && sudo rm -f /boot/efi/Huawei/UpdateResult.txt /boot/efi/Huawei/updateflag.txt
             sudo install -m 644 /tmp/Firmware.bin /boot/efi/Huawei/Firmware.bin && rm -f /tmp/Firmware.bin && sync'
remote_sha=$(ssh "$HOST" 'sha256sum /boot/efi/Huawei/Firmware.bin | cut -d" " -f1')
[[ "$remote_sha" == "$sha" ]] || { echo "W510 上的 Firmware.bin（$remote_sha）和本地（$sha）不一致，没写升级标志" >&2; exit 1; }

ssh "$HOST" 'printf "&UF&" | sudo tee /boot/efi/Huawei/updateflag.txt >/dev/null && sync && ls -la /boot/efi/Huawei/ && echo "flag 内容: $(cat -v /boot/efi/Huawei/updateflag.txt)"'
if [[ $REBOOT == --reboot ]]; then
    echo "3 秒后重启并开始刷写：期间不要断电、不要按键，机器会自己重启 1–2 次。"; sleep 3
    ssh "$HOST" 'sudo systemctl reboot'
else
    echo "升级标志已写上：W510 下一次重启就会刷写（结果看 /boot/efi/Huawei/UpdateResult.txt）。"
    echo "确认编程器在手边后执行: ssh $HOST sudo systemctl reboot"
fi
