#!/bin/bash
# 在 QEMU 里验证"开机按 F2 进本界面"的整条链（见 src/f2entry.c）：
#   第一遍：默认路径上放的是"安装程序"（--f2setup 构建），启动后把 F2 指向盘上的 \EFI\w510\W510UI.EFI，然后冷复位；
#   第二遍：沿用同一份模拟 NVRAM 重启，在启动等待期间反复发 F2 —— 固件应该去启动 \EFI\w510\W510UI.EFI（自测版），
#           而不是默认路径上的安装程序。两个程序都会自己冷复位，QEMU 因 -no-reboot 退出。
#   第三遍：默认路径上换成"恢复程序"，把 F2 恢复成备份；第四遍再按 F2，应该回到原来的启动项。
# 产物：build/f2/serial1.log、serial2.log。看 serial2.log：有 "image path" 且路径里有 w510\W510UI.EFI 就是通了。
# AAVMF 里原 Setup 是 Boot0001（EFI Firmware Setup），所以测试构建用 -DF2_ORIGINAL_SETUP_BOOT=1。
set -e -o pipefail
cd "$(dirname "$0")"
D=build/f2
rm -rf $D; mkdir -p $D
export EXTRA_DEFS="-DF2_ORIGINAL_SETUP_BOOT=1"
./build.sh --f2setup --emu --debug | tail -1; cp w510ui.efi $D/installer.efi
./build.sh --selftest --emu --debug | tail -1; cp w510ui.efi $D/w510ui.efi
./build.sh --f2restore --emu --debug | tail -1; cp w510ui.efi $D/restorer.efi
truncate -s 120M $D/disk.img
mkfs.vfat $D/disk.img >/dev/null
mmd -i $D/disk.img ::/EFI ::/EFI/BOOT ::/EFI/ubuntu ::/EFI/w510
: > $D/grubaa64.efi
mcopy -i $D/disk.img $D/grubaa64.efi ::/EFI/ubuntu/grubaa64.efi
mcopy -i $D/disk.img $D/installer.efi ::/EFI/BOOT/BOOTAA64.EFI
mcopy -i $D/disk.img $D/w510ui.efi ::/EFI/w510/W510UI.EFI
cp /usr/share/AAVMF/AAVMF_VARS.fd $D/vars.fd

boot_qemu() {       # $1 = 串口日志文件名；$2 = yes 表示注入 F2
    timeout 150 qemu-system-aarch64 -M virt -cpu cortex-a57 -m 1024 -display none -no-reboot \
        -device virtio-gpu-pci,xres=1920,yres=1080 -device qemu-xhci -device usb-kbd \
        -drive if=pflash,format=raw,readonly=on,file=/usr/share/AAVMF/AAVMF_CODE.fd \
        -drive if=pflash,format=raw,file=$D/vars.fd \
        -drive format=raw,if=virtio,file=$D/disk.img -serial file:$D/$1 \
        -qmp unix:$D/qmp.sock,server,nowait &
    local qpid=$!
    if [[ $2 == yes ]]; then
        python3 - "$D/qmp.sock" <<'PY'
import json, socket, sys, time
s = socket.socket(socket.AF_UNIX)
for _ in range(100):                 # QEMU 在后台刚起来，机器忙时 socket 要过一会儿才建出来（12-03 就撞上过一次）
    try:
        s.connect(sys.argv[1]); break
    except (FileNotFoundError, ConnectionRefusedError):
        time.sleep(0.1)
else:
    sys.exit("QMP socket 一直没出现")
f = s.makefile("rw")
def cmd(c, a=None):
    f.write(json.dumps({"execute": c, "arguments": a or {}}) + "\n"); f.flush()
    while True:
        r = json.loads(f.readline())
        if "return" in r or "error" in r: return
cmd("qmp_capabilities")
time.sleep(2)
for i in range(40):                 # 从第 2 秒起每 0.4 秒按一次 F2，持续约 16 秒，总有一次落在启动等待的那几秒里
    try:
        if s.fileno() < 0: break
        cmd("send-key", {"keys": [{"type": "qcode", "data": "f2"}]})
    except (BrokenPipeError, OSError):
        break
    time.sleep(0.4)
PY
    fi
    if [[ ${3:-} == killonboot ]]; then     # 看到 BdsDxe starting 就收掉 QEMU（原 Setup 会一直等着不退出）
        for i in $(seq 1 150); do grep -a -q "BdsDxe: starting" $D/$1 2>/dev/null && break; sleep 1; done
        sleep 3
        kill $qpid 2>/dev/null
    fi
    wait $qpid || true
}

echo "=== 第零遍：原装状态下按 F2 启动的是谁（基线）==="
boot_qemu serial0.log yes killonboot
BASE=$(tr -d '\r' < $D/serial0.log | grep -a "BdsDxe: starting" | head -1 | sed 's/.*starting //')
echo "基线：$BASE"
cp /usr/share/AAVMF/AAVMF_VARS.fd $D/vars.fd          # 换回没动过的模拟 NVRAM，第一遍从干净状态开始

echo "=== 第一遍：安装 F2 指向 ==="
boot_qemu serial1.log no
tr -d '\r' < $D/serial1.log | grep -a "f2:\|image path" | cut -c1-170
grep -a -q "f2: installed" $D/serial1.log || { echo "第一遍没有装上"; exit 1; }

echo "=== 第二遍：启动等待期间按 F2 ==="
boot_qemu serial2.log yes
tr -d '\r' < $D/serial2.log | grep -a "f2:\|image path\|selftest\|BdsDxe: starting" | cut -c1-170
if tr -d '\r' < $D/serial2.log | grep -a "image path" | grep -a -q -F 'File(\EFI\w510\W510UI.EFI)'; then     # 固定字符串匹配，别让 grep 解释反斜杠
    echo "通过：F2 启动的是 \\EFI\\w510\\W510UI.EFI"
else
    echo "没通过：看上面第二遍启动的是谁（有 f2: already 说明又跑了默认路径上的安装程序）"
    exit 1
fi

echo "=== 第三遍：恢复 F2（默认路径上换成"恢复程序"）==="
mcopy -i $D/disk.img -o $D/restorer.efi ::/EFI/BOOT/BOOTAA64.EFI
boot_qemu serial3.log no
tr -d '\r' < $D/serial3.log | grep -a "f2:\|f2 restore" | cut -c1-170
grep -a -q "f2: restored" $D/serial3.log || { echo "第三遍没有恢复成功"; exit 1; }

echo "=== 第四遍：再按 F2，应该回到原来的（AAVMF 的 EFI Firmware Setup）==="
boot_qemu serial4.log yes killonboot
tr -d '\r' < $D/serial4.log | grep -a "BdsDxe: starting" | cut -c1-170
NOW=$(tr -d '\r' < $D/serial4.log | grep -a "BdsDxe: starting" | head -1 | sed 's/.*starting //')
echo "恢复后：$NOW"
if [[ -n $BASE && $NOW == "$BASE" ]]; then
    echo "通过：F2 回到了原装状态（和基线一致）"
else
    echo "没通过：第四遍按 F2 启动的不是原来的 Boot0001"
    exit 1
fi
