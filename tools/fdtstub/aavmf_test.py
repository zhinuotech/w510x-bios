#!/usr/bin/env python3
"""在 QEMU + AAVMF 里验证 W510FdtStub（纯本地，不碰真机）。

三个用例都走 固件 → GRUB（U 盘镜像，NVMe 接入）→ Ubuntu 官方 7.0.0-44 内核（PE 外层是 stubble，带 .dtbauto/.hwids 节）
→ initramfs 里的脚本，SMBIOS 设成本机的"厂商 HUAWEI + SKU C233"。AAVMF 本身不发布设备树配置表，和原厂 W510 固件一样：
  stock  原版 AAVMF：没有设备树表 → stubble 按硬件 ID 选中"华为 MateBook E"的设备树 → 内核弃用 ACPI、按设备树启动，
         那棵树里没有本机 CPU 节点 → 极早期 panic（Attempted to kill the idle task）。这就是真机现象的复现（对照：说明问题
         只取决于固件有没有设备树表，和下面怎么往固件区里加文件无关）。崩溃点比真机早一步：QEMU 没有 EL3，停在 PSCI 的
         SMC 调用；真机有 EL3，引导 CPU 的 MPIDR 0x18000000 对不上那棵树的 cpu@0，才在 build_all_zonelists 崩。
  repro  AAVMF + 测试驱动 W510FdtStub(TEST_REMOVE)：摘掉设备树配置表再装回去一个最小的。本来是用来在"会发布设备树的
         固件"上复现故障的，AAVMF 用不上，结果应与 stock 相同。
  fix    AAVMF + W510FdtStub：发布最小的设备树表（根 + 空 /chosen）→ stubble 见固件有设备树就跳过硬件 ID 匹配 →
         预期内核按 ACPI 启动到 init，设备树表只有 /chosen，/sys/firmware/devicetree 不存在。
驱动做成和 build_125.py 相同的 FFS 文件（PE32 + UI，不带 DEPEX），追加到 AAVMF_CODE.fd 里压缩的 DXE 固件区末尾
（解压 → 去掉末尾 0xFF → 补齐到 8 字节 → 追加 → 加长 → 重压 → 改段/文件大小和校验和），由 DXE 调度器在第一轮执行。
内核参数带显式地址的 earlycon：走错设备树时没有 PL011 节点，不加这个就什么都看不到。

用法: aavmf_test.py [--tests stock,repro,fix] [--out DIR] [--kernel vmlinuz] [--timeout 1500] [--cpu cortex-a57]
"""
import argparse
import gzip
import lzma
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
AAVMF_CODE = "/usr/share/AAVMF/AAVMF_CODE.fd"
AAVMF_VARS = "/usr/share/AAVMF/AAVMF_VARS.fd"
BUSYBOX = os.path.join(ROOT, "rescue_usb", "work", "busybox_static", "usr", "bin", "busybox")
GRUB_ROOT = os.path.join(ROOT, "rescue_usb", "usb_root")          # 只要它的 EFI/ 和 boot/grub/（引导程序和模块）
QEMU = "qemu-system-aarch64"

FVMAIN_FILE_GUID = uuid.UUID("9e21fd93-9c72-4c15-8c4b-e77f1db2d792").bytes_le
LZMA_SECTION_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf").bytes_le
DRV_GUID = uuid.UUID("b1d1151a-5be6-40f4-8868-f9be998eb358").bytes_le
DEPEX_PROTOCOL = uuid.UUID("964e5b22-6459-11d2-8e39-00a0c969723b").bytes_le   # gEfiSimpleFileSystemProtocolGuid
DEPEX_FS = b"\x02" + DEPEX_PROTOCOL + b"\x08"
FILTER = [{"id": lzma.FILTER_LZMA1, "preset": 9, "dict_size": 1 << 24, "lc": 3, "lp": 0, "pb": 2}]
SMBIOS = "type=1,manufacturer=HUAWEI,product=HUAWEI PGU-WBY0,version=P2040,sku=C233,family=HUAWEI"
APPEND = "console=ttyAMA0 earlycon=pl011,mmio32,0x09000000 panic=10 rdinit=/init loglevel=7"   # 不要 keep_bootcon：ACPI 启动时 ttyAMA0 注册后会和 earlycon 重复打印

INIT = r"""#!/bin/busybox sh
/bin/busybox --install -s /bin
mkdir -p /proc /sys /dev /tmp
mount -t proc proc /proc; mount -t sysfs sysfs /sys; mount -t devtmpfs devtmpfs /dev 2>/dev/null
echo "### TEST-MARK begin"
echo "### uname: $(uname -r)"
echo "### cmdline: $(cat /proc/cmdline)"
echo "### smbios: $(cat /sys/class/dmi/id/sys_vendor) / sku $(cat /sys/class/dmi/id/product_sku)"
echo "### fdt size: $(stat -c %s /sys/firmware/fdt 2>&1)"
echo "### fdt hex begin"
hexdump -C /sys/firmware/fdt 2>&1 | head -c 20000
echo "### fdt hex end"
echo "### devicetree sysfs: $(ls /sys/firmware/devicetree/base 2>&1 | tr '\n' ' ')"
echo "### acpi tables: $(ls /sys/firmware/acpi/tables 2>&1 | tr '\n' ' ')"
echo "### acpi devices: $(ls /sys/bus/acpi/devices 2>/dev/null | wc -l)"
echo "### cpus online: $(cat /sys/devices/system/cpu/online)"
echo "### meminfo: $(head -1 /proc/meminfo)"
echo "### TEST-MARK end"
poweroff -f
sleep 5
"""

GRUB_CFG = """# aavmf_test.py 生成：直接启动测试内核
echo "### main grub.cfg loaded, prefix=$prefix root=$root"
set timeout=0
set default=0
menuentry "W510FdtStub QEMU test" {
    echo "### menuentry: loading kernel"
    linux /vmlinuz %s
    echo "### menuentry: kernel loaded, loading initrd"
    initrd /initrd.img
    echo "### menuentry: booting"
    boot
}
""" % APPEND

# 签名的 GRUB 从自己所在目录读 grub.cfg；原版重定向配置不出声，这里每一步都回显（固件的控制台包含串口）。echo 走 GRUB 的 console 终端，
# 它通过 EFI ConOut 输出，所以能出现在串口上；"terminal_output serial" 这个签名镜像里没有，不要加。
GRUB_REDIRECT = """echo "### GRUB redirect: looking for /.disk/info"
search --no-floppy --file --set=root /.disk/info
echo "### GRUB redirect: root=$root"
set prefix=($root)/boot/grub
configfile $prefix/grub.cfg
"""


def section(payload, stype):
    assert len(payload) + 4 < 0xFFFFFF and (len(payload) + 4) % 4 == 0
    return (len(payload) + 4).to_bytes(3, "little") + bytes([stype]) + payload


def ffs_checksum(hdr):
    chk = bytearray(hdr)
    chk[16] = chk[17] = chk[23] = 0
    return (0x100 - (sum(chk) & 0xFF)) & 0xFF


def make_ffs(pe, name, depex=DEPEX_FS):
    """type 0x07 驱动：<DEPEX> + PE32 + UI。depex=None 不带 DEPEX 段；默认等 SimpleFileSystem（同 build_125.py）"""
    lfanew = struct.unpack_from("<I", pe, 0x3C)[0]
    assert pe[:2] == b"MZ" and struct.unpack_from("<H", pe, lfanew + 4 + 20 + 68)[0] == 0x0B, "不是 DXE 驱动"
    parts = []
    if depex is not None:
        depex = bytes(depex)
        depex += b"\0" * (-len(depex) % 4)   # END 之后补零到 4 字节对齐（同 build_125.py）
        parts.append(section(depex, 0x13))
    ui = name.encode("utf-16-le") + b"\0\0"
    ui += b"\0" * (-len(ui) % 4)
    body = b"".join(parts) + section(pe, 0x10) + section(ui, 0x15)
    hdr = bytearray(24)
    hdr[0:16] = DRV_GUID
    hdr[17] = 0xAA
    hdr[18] = 0x07
    hdr[20:23] = (24 + len(body)).to_bytes(4, "little")[:3]
    hdr[23] = 0xF8
    hdr[16] = ffs_checksum(hdr)
    return bytes(hdr) + body


def patch_aavmf(d, ffs_file):
    """把 ffs_file 追加到 AAVMF_CODE.fd 里 FVMAIN_COMPACT 的 DXE 固件区末尾"""
    fv_off = 0x1000
    assert d[fv_off + 40:fv_off + 44] == b"_FVH", "0x1000 处不是 FV"
    flen = struct.unpack_from("<Q", d, fv_off + 32)[0]
    hdrlen = struct.unpack_from("<H", d, fv_off + 48)[0]
    off, files = hdrlen, []
    while off + 24 <= flen and d[fv_off + off:fv_off + off + 24] != b"\xff" * 24:
        size = struct.unpack_from("<I", d, fv_off + off + 20)[0] & 0xFFFFFF
        files.append((off, size, d[fv_off + off + 18], d[fv_off + off:fv_off + off + 16], d[fv_off + off + 23]))
        off = (off + size + 7) & ~7
    f_off, f_size, f_type, f_guid, f_state = files[-1]
    assert f_guid == FVMAIN_FILE_GUID and f_type == 0x0B and f_state == 0xF8, "最后一个文件不是 FVMAIN，流程不适用"

    so = fv_off + f_off + 24
    s_size = struct.unpack_from("<I", d, so)[0] & 0xFFFFFF
    assert d[so + 3] == 0x02 and d[so + 4:so + 20] == LZMA_SECTION_GUID, "FVMAIN 里不是 LZMA 的 GUID 定义段"
    s_dataoff, s_attrs = struct.unpack_from("<HH", d, so + 20)
    hdr17 = d[fv_off + f_off + 17]
    comp = bytes(d[so + s_dataoff:so + s_size])
    assert struct.unpack_from("<I", comp, 1)[0] == FILTER[0]["dict_size"], "LZMA 字典大小与原流不符"
    raw = lzma.decompress(comp, format=lzma.FORMAT_ALONE)

    o, first = 0, []
    while True:
        size, stype = struct.unpack_from("<I", raw, o)[0] & 0xFFFFFF, raw[o + 3]
        if stype == 0x17:
            assert o + size == len(raw), "0x17 段不是最后一段"
            fvo = o
            break
        assert stype == 0x19, "解压流开头不是 0x19 段"
        first.append(raw[o:o + ((size + 3) & ~3)])
        o = (o + size + 3) & ~3
    fv = raw[fvo + 4:]
    iflen, ihdrlen = struct.unpack_from("<Q", fv, 32)[0], struct.unpack_from("<H", fv, 48)[0]
    nb, blk = struct.unpack_from("<II", fv, 56)
    assert fv[40:44] == b"_FVH" and ihdrlen == 72 and struct.unpack_from("<II", fv, 64) == (0, 0) and nb * blk == iflen
    o, nfiles, last_end = ihdrlen, 0, 0
    while o + 24 <= iflen and fv[o:o + 24] != b"\xff" * 24:
        size = struct.unpack_from("<I", fv, o + 20)[0] & 0xFFFFFF
        nfiles += 1
        last_end = o + size
        o = (o + size + 7) & ~7
    assert 0 <= iflen - last_end < blk and set(fv[last_end:iflen]) <= {0xFF}, "DXE FV 末尾不只是 0xFF 填充"
    state_ref = fv[ihdrlen + 23]

    fv = fv[:last_end] + b"\xff" * (-last_end % 8) + ffs_file   # FFS 文件头必须 8 字节对齐
    new_len = (len(fv) + blk - 1) // blk * blk
    fv += b"\xff" * (new_len - len(fv))
    fv = bytearray(fv)
    struct.pack_into("<Q", fv, 32, new_len)
    struct.pack_into("<I", fv, 56, new_len // blk)
    struct.pack_into("<H", fv, 50, 0)
    struct.pack_into("<H", fv, 50, (0x10000 - (sum(struct.unpack_from("<36H", fv, 0)) & 0xFFFF)) & 0xFFFF)

    new_raw = b"".join(first) + section(bytes(fv), 0x17)
    new_comp = bytearray(lzma.compress(new_raw, format=lzma.FORMAT_ALONE, filters=FILTER))
    struct.pack_into("<Q", new_comp, 5, len(new_raw))
    assert lzma.decompress(bytes(new_comp), format=lzma.FORMAT_ALONE) == new_raw
    new_sec = bytearray(d[so:so + s_dataoff])
    struct.pack_into("<I", new_sec, 0, (s_dataoff + len(new_comp)) | 0x02000000)
    new_sec += new_comp
    fhdr = bytearray(d[fv_off + f_off:so])
    struct.pack_into("<I", fhdr, 20, (24 + len(new_sec)) | (fhdr[23] << 24))
    fhdr[16] = ffs_checksum(fhdr)
    assert fhdr[17] == hdr17 == 0xAA, "FVMAIN 文件头不是预期的无文件校验和写法"
    new_file = bytes(fhdr) + bytes(new_sec)

    end_old, end_new = fv_off + f_off + f_size, fv_off + f_off + len(new_file)
    assert end_new <= fv_off + flen, "改后的 FVMAIN 超出固件区"
    out = bytearray(d[:fv_off + f_off] + new_file + b"\xff" * max(0, end_old - end_new) + d[max(end_old, end_new):])
    assert len(out) == len(d)
    return bytes(out), {"dxe_files": nfiles + 1, "dxe_fv_len": (iflen, new_len), "comp": (len(comp), len(new_comp)),
                        "ffs_state_ref": state_ref}


def cpio_newc(entries):
    """entries: [(name, mode, data)]；Linux newc 格式，结尾加 TRAILER!!!"""
    out = b""
    ino = 100
    for name, mode, data in entries:
        ino += 1
        nb = name.encode() + b"\0"
        # newc：6 字节 ASCII 魔数 + 13 个 8 位十六进制字段（ino mode uid gid nlink mtime filesize devmajor devminor rdevmajor rdevminor namesize check）
        fields = [ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nb), 0]
        out += b"070701" + b"".join(b"%08X" % f for f in fields) + nb
        out += b"\0" * ((-len(out)) % 4)
        out += data
        out += b"\0" * ((-len(out)) % 4)
    return out + b"070701" + b"00000000" * 11 + b"0000000B" + b"00000000" + b"TRAILER!!!\0"


def rmtree_ro(path):
    """删掉整棵目录，先去掉只读目录位（GRUB 文件来源里 boot/grub/arm64-efi、fonts 是 r-xr-xr-x，普通用户删不了里面的东西）。"""
    if not os.path.isdir(path):
        return
    for d, _, _ in os.walk(path):
        os.chmod(d, 0o755)
    shutil.rmtree(path)


def make_disk(path, kernel, initrd):
    """GPT + 一个 FAT32 分区：EFI/BOOT/BOOTAA64.EFI（Ubuntu 签名的 GRUB）+ 模块 + 测试内核和 initramfs。不需要 root。"""
    stage = os.path.join(os.path.dirname(path), "usb_root")
    rmtree_ro(stage)
    shutil.copytree(os.path.join(GRUB_ROOT, "EFI"), os.path.join(stage, "EFI"))
    shutil.copytree(os.path.join(GRUB_ROOT, "boot"), os.path.join(stage, "boot"))
    open(os.path.join(stage, "EFI", "BOOT", "grub.cfg"), "w").write(GRUB_REDIRECT)
    os.makedirs(os.path.join(stage, ".disk"))
    open(os.path.join(stage, ".disk", "info"), "w").write("aavmf_test.py test stick\n")
    open(os.path.join(stage, "boot", "grub", "grub.cfg"), "w").write(GRUB_CFG)
    shutil.copyfile(kernel, os.path.join(stage, "vmlinuz"))
    shutil.copyfile(initrd, os.path.join(stage, "initrd.img"))
    fat = path + ".fat"
    with open(fat, "wb") as f:
        f.truncate(96 << 20)
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    subprocess.run(["mkfs.vfat", "-F", "32", "-n", "W510TEST", fat], check=True, capture_output=True, env=env)
    for item in ("EFI", "boot", ".disk", "vmlinuz", "initrd.img"):
        subprocess.run(["mcopy", "-i", fat, "-s", os.path.join(stage, item), "::"], check=True, capture_output=True, env=env)
    fat_sectors = os.path.getsize(fat) // 512
    start, end = 2048, 2048 + fat_sectors - 1
    with open(path, "wb") as f:
        f.truncate((end + 2048 + 1) * 512)
    subprocess.run(["sgdisk", "-Z", "-n", "1:%d:%d" % (start, end), "-t", "1:EF00", "-c", "1:ESP", path],
                   check=True, capture_output=True)
    with open(fat, "rb") as src, open(path, "r+b") as dst:
        dst.seek(start * 512)
        shutil.copyfileobj(src, dst, length=1 << 20)
    os.unlink(fat)
    rmtree_ro(stage)


def run_case(case, a, paths):
    out = paths[case]
    code = paths[case + "_code"]
    log = os.path.join(out, "serial.log")
    cmd = [QEMU, "-M", "virt", "-cpu", a.cpu, "-smp", "4", "-m", "2048",
           "-drive", f"if=pflash,file={code},format=raw,readonly=on",
           "-drive", f"if=pflash,file={os.path.join(out, 'vars.fd')},format=raw",
           "-drive", f"file={a.disk},if=none,id=d0,format=raw,readonly=on", "-device", "nvme,drive=d0,serial=usbstick",
           "-smbios", SMBIOS, "-display", "none", "-serial", f"file:{log}", "-monitor", "none",
           "-nic", "none", "-no-reboot"]
    t0 = time.time()
    with open(os.path.join(out, "qemu.err"), "wb") as err:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=err, stderr=err)
        try:
            p.wait(timeout=a.timeout)
            how = "QEMU 自己退出（返回码 %d）" % p.returncode
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            how = "超过 %d 秒，已杀掉" % a.timeout
    with open(log, "rb") as f:
        text = f.read().decode(errors="replace")
    return case, how, time.time() - t0, text, log


def fdt_nodes(text):
    """从串口里的 hexdump 还原 /sys/firmware/fdt，解析成 {节点路径: [属性名]}（FDT 结构块：1 BEGIN_NODE 2 END_NODE 3 PROP 4 NOP 9 END）。"""
    m = re.search(r"### fdt hex begin\r?\n(.*?)### fdt hex end", text, flags=re.S)
    if not m:
        return None
    data = bytearray()
    for line in m.group(1).splitlines():
        mm = re.match(r"^[0-9a-f]{8}  ((?:[0-9a-f]{2}\s+){1,16})", line)   # busybox hexdump -C：8 字节一组，组间两个空格
        if mm:
            data += bytes.fromhex(mm.group(1).replace(" ", ""))
    if len(data) < 40 or data[:4] != b"\xd0\x0d\xfe\xed":
        return None
    off_struct, off_strings = struct.unpack_from(">II", data, 8)
    o, path, nodes = off_struct, [], {}
    while o + 4 <= len(data):
        tok = struct.unpack_from(">I", data, o)[0]
        o += 4
        if tok == 1:
            e = data.index(b"\0", o)
            path.append(data[o:e].decode(errors="replace"))
            o = (e + 4) & ~3
        elif tok == 2:
            if path:
                path.pop()
        elif tok == 3:
            ln, nm = struct.unpack_from(">II", data, o)
            o += 8 + ((ln + 3) & ~3)
            key = "/" + "/".join(p for p in path if p)
            e = data.find(b"\0", off_strings + nm)
            if e < 0:
                return None                   # hexdump 被截断或串扰，解析不了就当没有
            nodes.setdefault(key, []).append(data[off_strings + nm:e].decode(errors="replace"))
        elif tok == 9:
            break
    return nodes


def verdict(case, text):
    keys = ["Machine model:", "Hardware name:", "psci: probing for conduit method", "ACPI: Core revision",
            "NUMA: Faking", "Call trace:", "nr_free_zone_pages", "Kernel panic", "Attempted to kill the idle task"]
    found = {}
    for line in text.splitlines():
        for k in keys:
            if k in line and k not in found:
                found[k] = line.strip()[:150]
    marks = {}
    for line in text.splitlines():
        for k in ("### uname:", "### smbios:", "### fdt size:", "### devicetree sysfs:", "### acpi tables:",
                  "### acpi devices:", "### cpus online:", "### meminfo:"):
            if line.startswith(k):
                marks[k] = line
    to_init = "### TEST-MARK begin" in text and "### TEST-MARK end" in text
    nodes = fdt_nodes(text)
    marks["### fdt nodes:"] = "### fdt nodes: " + "; ".join("%s{%s}" % (k, ",".join(v)) for k, v in (nodes or {}).items())
    if case in ("stock", "repro"):
        # QEMU 上崩在 PSCI 的 SMC 调用（没有 EL3），比真机早一步；真机是引导 CPU 的 MPIDR 0x18000000 对不上那棵树的 cpu@0，
        # 才在 build_all_zonelists 崩。这里只要求"选错树 + 极早期 panic"。
        summary = {"用的是 MateBook 的设备树": "Matebook" in text or "MateBook" in text,
                   "内核极早期 panic（Attempted to kill the idle task）": "Attempted to kill the idle task" in text}
        marks["### 崩溃点:"] = "### 崩溃点: " + ("build_all_zonelists（与真机相同）" if "nr_free_zone_pages" in text else
            "PSCI 的 SMC 调用（QEMU 没有 EL3，比真机早一步；真机是引导 CPU 的 MPIDR 0x18000000 对不上那棵树的 cpu@0）")
    else:
        summary = {"启动到了 init": to_init,
                   "按 ACPI 启动": "ACPI: Core revision" in text and "conduit method from ACPI" in text,
                   "设备树表只有 /chosen（内核把它当空壳）": nodes is not None and "/chosen" in nodes and set(nodes) <= {"/", "/chosen"},
                   "没有暴露 /sys/firmware/devicetree": "No such file" in marks.get("### devicetree sysfs:", ""),
                   "厂商/SKU 仿本机（硬件 ID 匹配的条件成立）": "sku C233" in marks.get("### smbios:", "")}
    return found, marks, summary


ap = argparse.ArgumentParser()
ap.add_argument("--tests", default="stock,repro,fix")
ap.add_argument("--out", default=os.path.join(HERE, "build", "qemu"))
ap.add_argument("--kernel", default=os.path.join(ROOT, "kernels", "vmlinuz-7.0.0-44-generic"))
ap.add_argument("--timeout", type=int, default=1500)
ap.add_argument("--cpu", default="cortex-a57")
a = ap.parse_args()
# 用例: PE 文件（"drv" = W510FdtStub，"remove" = 测试版摘表驱动，None = 不加文件）, DEPEX（None = 不带 DEPEX 段）
#   另有打包对照实验：rep 只重打包（验证打包逻辑）、plain/nodepex（不同 DEPEX 写法），不在默认用例里
CASES = {"stock": None, "repro": ("remove", None), "fix": ("drv", None),
         "rep": (None, None), "plain": ("drv", None), "nodepex": ("drv", b"\x08"), "fsdepex": ("drv", DEPEX_FS)}
tests = [t for t in a.tests.split(",") if t]
assert set(tests) <= set(CASES), "用例名不对"
for p in (a.kernel, BUSYBOX, AAVMF_CODE, AAVMF_VARS, os.path.join(GRUB_ROOT, "EFI", "BOOT", "BOOTAA64.EFI")):
    assert os.path.isfile(p), "找不到 %s" % p
drv = os.path.join(HERE, "w510fdtstub.efi")
drv_remove = os.path.join(HERE, "build", "w510fdtstub-remove.efi")
if "fix" in tests:
    assert os.path.isfile(drv), "缺 %s（先跑 build.sh）" % drv
if "repro" in tests:
    assert os.path.isfile(drv_remove), "缺 %s（先跑 build.sh --test-remove）" % drv_remove

# initramfs（/init 脚本 + 静态 busybox）和 U 盘镜像
os.makedirs(a.out, exist_ok=True)
a.initrd = os.path.join(a.out, "initrd.cpio.gz")
with open(a.initrd, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as f:
    f.write(cpio_newc([("init", 0o100755, INIT.encode()), ("bin", 0o040755, b""), ("bin/busybox", 0o100755, open(BUSYBOX, "rb").read()),
                       ("proc", 0o040755, b""), ("sys", 0o040755, b""), ("dev", 0o040755, b""), ("tmp", 0o041777, b"")]))
a.disk = os.path.join(a.out, "test.img")
make_disk(a.disk, a.kernel, a.initrd)
print("U 盘镜像 %s：%d 字节" % (a.disk, os.path.getsize(a.disk)))

# 固件：原版、+ 摘表的测试驱动、+ W510FdtStub
code0 = open(AAVMF_CODE, "rb").read()
paths = {}
for case in tests:
    out = os.path.join(a.out, case)
    os.makedirs(out, exist_ok=True)
    paths[case] = out
    shutil.copyfile(AAVMF_VARS, os.path.join(out, "vars.fd"))
    if case == "stock":
        paths["stock_code"] = AAVMF_CODE
        print("固件[stock] 原版")
        continue
    efi, depex = CASES[case]
    if efi == "drv":
        efi = drv
    elif efi == "remove":
        efi = drv_remove
    ffs = b"" if efi is None else make_ffs(open(efi, "rb").read(), "W510FdtStub", depex)
    new, info = patch_aavmf(code0, ffs)
    paths[case + "_code"] = os.path.join(out, "AAVMF_CODE.fd")
    open(paths[case + "_code"], "wb").write(new)
    print("固件[%s] +%s（DEPEX %s）：DXE 区文件 %d 个，长度 0x%x -> 0x%x，压缩 %d -> %d 字节，现有文件状态字节 %#x" % (
        case, os.path.basename(efi) if efi else "无", depex.hex() if depex is not None else "无", info["dxe_files"],
        info["dxe_fv_len"][0], info["dxe_fv_len"][1], info["comp"][0], info["comp"][1], info["ffs_state_ref"]))

results = {}
threads = [threading.Thread(target=lambda c=c: results.__setitem__(c, run_case(c, a, paths))) for c in tests]
for t in threads:
    t.start()
for t in threads:
    t.join()

print()
for case in tests:
    _, how, secs, text, log = results[case]
    found, marks, summary = verdict(case, text)
    print("=== %s：%s，用时 %.0f 秒，串口日志 %d 行 ===" % (case, how, secs, text.count("\n")))
    for k, v in summary.items():
        print("  [%s] %s" % ("通过" if v else "失败", k))
    for v in found.values():
        print("      " + v)
    for k in ("### uname:", "### smbios:", "### fdt size:", "### fdt nodes:", "### devicetree sysfs:", "### acpi tables:",
              "### acpi devices:", "### cpus online:", "### meminfo:"):
        if k in marks:
            print("      " + marks[k][:300])
    if not any(summary.values()) or case in ("rep", "plain", "nodepex", "fsdepex"):
        print("      串口最后 12 行：")
        for l in [l for l in text.splitlines() if l.strip()][-12:]:
            print("        " + l[:150])
    print("      日志：%s" % log)
