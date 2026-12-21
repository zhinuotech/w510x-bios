#!/bin/bash
# 交叉编译 gui/ → gui/w510ui.efi。复用 efi/ 里的 gnu-efi 头、链接脚本和 elf2efi.py。
# 用法: build.sh [--selftest] [--debug]
#   --selftest = 启动 2.5 秒后自动截图并冷复位（给 QEMU 自测用）；--debug = 日志同时打到固件控制台
#   --emu = 给 QEMU 用：没有真实的 OemConfig 变量时，拿真机读数的副本当设置数据
#   --f2setup = 启动后只把 F2 指向本界面然后冷复位（QEMU 测试 F2 链路用）
#   --f2restore = 启动后只把 F2 恢复成备份的内容然后冷复位（同上）
#   --diag = 诊断版（含 --selftest）：每走一步就把运行日志写到 ESP，先用 Blt 送显、最后单独试直写帧缓冲；见 app.c 的 DIAG 段
#   --poison = 测试用：堆分配先填满脏数据（真机的堆是脏的，QEMU 里恰好是 0）
set -e
cd "$(dirname "$0")"
EFI=$PWD/../efi/gnu-efi-arm64/root/usr
CC=${CROSS_COMPILE:-aarch64-linux-gnu-}gcc
LD=${CROSS_COMPILE:-aarch64-linux-gnu-}ld
EXTRA=""
[[ " $* " == *" --selftest "* ]] && EXTRA="$EXTRA -DSELFTEST"
[[ " $* " == *" --debug "* ]] && EXTRA="$EXTRA -DDEBUG_SERIAL"
[[ " $* " == *" --emu "* ]] && EXTRA="$EXTRA -DEMULATED_NVRAM"
[[ " $* " == *" --f2setup "* ]] && EXTRA="$EXTRA -DF2_SETUP_ONLY"
[[ " $* " == *" --f2restore "* ]] && EXTRA="$EXTRA -DF2_RESTORE_ONLY"
[[ " $* " == *" --poison "* ]] && EXTRA="$EXTRA -DHEAP_POISON"
[[ " $* " == *" --diag "* ]] && EXTRA="$EXTRA -DDIAG -DSELFTEST"     # 诊断版：自测流程 + 每一步都把日志写盘（上真机查问题用）
EXTRA="$EXTRA $EXTRA_DEFS"           # 测试用的额外宏，例如 EXTRA_DEFS="-DF2_ORIGINAL_SETUP_BOOT=1"

# -fno-math-errno：sqrt 才会内联成 fsqrt 指令（裸机没有 libm）；-fno-stack-protector：Ubuntu 的 gcc 默认开栈保护
# -fno-tree-loop-distribute-patterns：免得编译器把我们的拷贝循环改写成对 memcpy 的调用
CFLAGS="-std=gnu11 -fno-pic -ffreestanding -nostdlib -fno-builtin -fno-tree-loop-distribute-patterns -fno-math-errno -fno-stack-protector -fshort-wchar -O2 -Wall -Wextra -Wno-unused-parameter -Wno-unused-function -I src -I lib -I $EFI/include/efi -I $EFI/include/efi/aarch64 $EXTRA"
LDFLAGS="-nostdlib -shared -Bsymbolic -T $EFI/lib/elf_aarch64_efi.lds -e efi_main"

# 设置表要先于字体子集生成：字体要把设置表里的汉字也收进去
python3 -I gen_settings.py | tail -1
python3 mkassets.py build | tail -2
mkdir -p build/obj
OBJS=""
for s in src/*.c build/font_data.c build/settings_data.c build/oemconfig_ref.c; do
    o=build/obj/$(basename "$s" .c).o
    $CC $CFLAGS -c "$s" -o "$o"
    OBJS="$OBJS $o"
done
$LD $LDFLAGS $OBJS -o build/w510ui.so
# 共享链接不报未定义符号，得自己查：这里应该一个都没有
UNDEF=$(${CROSS_COMPILE:-aarch64-linux-gnu-}nm -u build/w510ui.so | grep -v "^$" | grep -v " _end\| _edata\| _text\| _data\| ImageBase\| _DYNAMIC" || true)
if [[ -n $UNDEF ]]; then echo "有未定义的符号，上机会崩：" >&2; echo "$UNDEF" >&2; exit 1; fi
python3 -I ../efi/elf2efi.py build/w510ui.so w510ui.efi
ls -la w510ui.efi
sha256sum w510ui.efi | cut -c1-16
