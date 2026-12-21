# 华为擎云 W510x BIOS 项目 —— 完整接管文档

> **仓库版说明**：本仓库只收录文档、我们自己写的源码和必需的工具文件。签名密钥、各版本 BIOS 镜像与读回文件、固件解包目录、编译产物都没有入库（原因和清单见 `README.md`）。文中带 `$W510_HOST` 的命令要先把 `W510_HOST` 设成你自己的 `用户名@真机地址`。接手前先读 `docs/接手指南.md`。

> 写于 2026-12-02 22:55。给下一位接手的工程师/模型。所有路径均为真实存在的文件；所有偏移均已在真机镜像上验证过，除非标注"未验证"。
> 项目目录（持久）：`~/w510x-bios/`。**两台机器的 /tmp 都会被清空，任何产物都放这里。**

---

## 0. 一句话现状

- 真机 BIOS 现为 **1.22**（DSDT 去 DDRC PMU + 自己的签名公钥 + 所有版本串 1.22）：12-02 用编程器刷 1.21，**12-03 00:46 经在带自签升级刷成 1.22，整片读回核对通过**，Setup 主页显示 1.22。内核参数 `initcall_blacklist=hisi_ddrc_pmu_module_init` 已去掉并重启验证通过（w510 内核）。见 §11.9。
- 原版 Ubuntu 内核 7.0.0-44-generic 一次性启动测试**没有起来**（回落到 w510 内核），首要怀疑 `CONFIG_ARM64_MPAM=y`（w510 内核专门禁用了 MPAM）。见 §9.1。
- 启动阶段键盘：固件能枚举键盘（§11.8），进不去 Setup 的直接原因是 `Timeout`=0；**12-03 已把 `Timeout` 改成 5 秒**（§11.9），待用户确认启动时 F2 是否可用。在确认之前，启动切换仍靠 `grub-reboot` 和默认项。见 §9.3。
- 图形设置界面原型已完成（`gui/`，EZ 模式 + 高级模式全部 18 项 + 开机按 F2 直接进本界面的集成），QEMU 里全流程通过，**还没上真机**；上真机步骤见 §11.11。
- CMOS 电池被抠掉测量后**还没装回**，RTC 每次开机复位到 2026-09-16 22:55:31。先装回去。

---

## 1. 机器与环境

| 项目 | 值 |
|---|---|
| 主机 | 华为擎云 W510x，SoC Hi1622S（鲲鹏 920 家族，项目名 "Pangu"），`lscpu` 型号 TaiShan-v110，**24 核**（6 簇×4，cluster0=CPU0-3；固件 PowerDownClusterDxe 关掉了 cluster 6/7） |
| 固件 | Byosoft UEFI（edk2-stable201903 + edk2-platforms dcce9cb，ATF 2.2，OpenSSL 1.1.1c），OEM 头平台串 `ARM1620s` / `PANGU` |
| BIOS 芯片 | Macronix **MX25U12835F**（JEDEC `C2 25 38`，16MB，**1.8V**，WSON-8 8×6mm），位置：**主板背面**（正面 VRM 区两颗带 "D" 标的 SOP-8 是电源监控 IC，不是它） |
| EC | ITE8320（IT83201 V1.00 E05 20190730），EC 固件不在 BIOS 片内（官方包 `+0x1000000` 的 0x30000 经 KBC 灌入） |
| RTC | RX8900（I2C4 @0x32，DSDT `RTC0`） |
| 调试串口 | PL011 **0x94080000**，IRQ 141，ACPI HID `ARMH0011`（DSDT `COM0`）；系统里存在 `ARMH0011:00` 平台设备，ACPI 表里**有 SPCR** |
| Wi-Fi/蓝牙 | Hi1103 板载模块：PCIe `04:00.0 [19e5:1103]`（已枚举）+ ACPI 平台设备 `WIFI` HID `HISI1103`（7 个 GPIO + 2 个 GpioInt）；主线无驱动 |
| 网卡 | HiSilicon HNS GE/10GE/25GE `7d:00.0 [19e5:a222]`（hns3） |
| 访问 | 局域网 ssh，下文写作 `$W510_HOST`（= `用户名@真机地址`，按自己的环境设置；密钥登录，sudo 免密），Ubuntu，内核 `7.0.0-28-generic-w510`（社区适配内核，不是 deb 包） |
| 工作站 | 本机（x86_64），项目目录 `~/w510x-bios/` |

---

## 2. Flash 布局（16MB，单芯片双 Bank）

| 范围 | 内容 |
|---|---|
| 0x000000–0x3FFFFF | IMU 分区 0/1（BootROM 加载的 MCU 固件；**绝对不要动**，BootROM 对其校验未知） |
| 0x400000–0x47FFFF | NIC 固件 |
| 0x480000–0x5FFFFF | 数据区 |
| 0x600000–0x68FFFF | 表 |
| 0x6D0000–0x6DFFFF | 按机保留区 64KB（官方升级时从在片回填） |
| 0x6E0000 | 11-30 我们的 EFI 测试程序写的回执 `W510TEST3`（257 字节，无害） |
| 0x6F0000–0x6FFFFF | 受保护 |
| **0x780000**（4KB） | 标记：`0x99AA` / `0x88BB`（**不受保护**，Linux/UEFI 应用可写） |
| 0x7B0000 | 失败计数扇区（RecoveryBIOS 用，首字节 ≤3 才执行） |
| **0x800000–0xBFFFFF** | **UEFI Bank A**：FV0/FV1 明文 0x800000–；FVMain（LZMA 压缩）FFS @0x94DFC0，上限 0xB70000；NVRAM 0xBD0000–0xBFFFFF；OEM 头 0xBF0000–0xBF0FFF；DMI 0xBFF000–0xBFFFFF |
| **0xC00000–0xFFFFFF** | **UEFI Bank B**：同构镜像，B 头 0xFF0000，B NVRAM 0xFD0000–0xFEFFFF，B DMI 0xFFF000 |

### 2.1 OEM 头字段（A @0xBF0000，B @0xFF0000，两份必须一致）

| 偏移 | 内容 |
|---|---|
| +0x58 (16B) | 版本串 ASCII，`1.21` |
| +0x68 (12B) | 日期串 |
| +0x88 (9B) | `ARM1620s\0`（PlatformCheck 用） |
| +0xA8 (5B) | `PANGU`（PlatformCheck 用） |
| +0xC5 | `==0x55('U')` 时 PlatformCheck 跳过 |
| +0xC6 | 版本检查模式，2 = 新版本必须**严格大于** |
| +0xC9 | `0xEC` = 官方包含 EC 固件段（取新镜像 +0x1000000 的 0x30000）；自签升级时必须置 0 |
| **+0x176 (32B)** | **SHA-256(Bank 代码 [bank_base, bank_base+0x370000))**，即 A 算 [0x800000,0xB70000)，B 算 [0xC00000,0xF70000)。无签名保护，可重算 |

### 2.2 双 Bank 的真实语义（反汇编 UpdateFirmware.pe 1.20 回调 0xc0fc 确认）

- IMU **永远从 Bank A 启动**，除非 `*(u32*)0x780000 == 0x88BB`。
- IMU 任务：开机 45s 后每 500ms 比较 `SHA256(B[0xC00000,0xF70000))` 与 A 头 +0x176，不等则在 0x780000 写 `0x99AA`。
- RecoveryBIOS（ReadyToBoot 回调）：读 0x780000 4KB；失败计数须 ≤3 或 0xFF；标记 `0x99AA` → ReadMainBIOS(A) 写到 B；`0x88BB` → ReadBackUpBIOSAndDmI(B+DMI) 写到 A；擦标记；复位。
- **这不是故障转移**：A 起不来就到不了 ReadyToBoot，没人写 0x88BB → 只能编程器。B 只是 A 的镜像备份。
- 官方升级只改 A（NVRAM/DMI/0x6D0000 等 19 条 Reserved 记录从在片回填），B 在后续启动中被 IMU/RecoveryBIOS 同步。
- 邮箱 0x2010040040 命令 2 = 擦 0x780000/0x1000 并写 0x88BB（谁会触发未知，可能是 EC 的自动故障转移，**未验证**；可在飞线还在时做破坏性实验：故意写坏 A 的 FVMain 连续开机 4 次看是否从 B 起）。

### 2.3 写保护（为什么第一次必须编程器）

SFCDriver 的 ExitBootServices 回调、以及 BdsDxe 启动任何 Description≠`L"ByoUiApp"` 的引导项前，向 `0x200A0F80480` 写 `0xAAAAAAAA`；IMU `flashlock` 任务发现后把 SFC 寄存器复制到安全别名 `0x216200500..`，置 `0x216200558=1` 使能保护，回写 `0x55555555`。之后对 `[0x800000,0x1000000)` 和 `[0x6F0000,0x700000)` 的擦/写报 IACCES（INT_RAW 0x120 bit5）。AP 侧（Linux、UEFI 应用）无法解除；官方升级走 ReadyToBoot 回调，在上锁之前。

---

## 3. 文件清单（全部在 `~/w510x-bios/`）

```
w510_own_rsa.pem          RSA-2048 私钥（chmod 600）—— 务必备份，丢了以后不能再自签升级
w510_own_pub.pem          公钥（模数写入固件 0x94D72C）
images/
  w510_1.22_full16M.bin            12-03 在带升级刷入的 1.22 定稿镜像（C9 仍为 EC，给编程器用）
                                   sha256 c573f5d8dfdd88d0f44fb699370fcf0f84255f65172e1bf371edec34a5a53ae5
  w510_machine_1.22_sfc_20261203.bin   **当前在片内容**：12-03 00:50 刷后从 Linux 整片读回（下一个版本的底片）
                                   sha256 87bd6ac3fd8738667bd93b38985e42c9462216c8c1aadc314575dbcfc81c1e73
  w510_machine_1.21_sfc_20261203.bin   12-03 00:24 刷前的 1.21 在片读数
                                   sha256 d3c5c45985cf5a7789236680b74769b35ed3656b28065a8fa031c8a532c74d0a
  update/Firmware_1.22.bin         12-03 实际刷入的签名升级包（0x1030200）
                                   sha256 cb8fdd08d58718dae938f848e64268d8605ea7261faa5141c90a00a9b179d96d
  update/Firmware_1.22_noop.bin    内容零变化的 1.22 测试包（没用到）
  w510_1.21_full16M.bin            12-02 用编程器刷入的 1.21（历史）sha256 64934f8035bcd4dc06da87397e95a8ae9486ffad0f7cc1eccfea1b377ec9bf3b
  w510_1.21_bankA.bin              仅 A 改动版    sha256 3363426f6693067faee49e2fd3faf99e5f6cf2726ed43f21d9ab48708f43251b
  w510_machine_1.20_chip_20261202.bin  12-02 RT809H 在板读出的原片（刷前）
                                   sha256 df8730ccbd70b29318ebad43ff8d73d50dd58974d1237d0063ad8a98debc1c89
  w510_machine_1.20_backup_0x1030000.bin  11-30 SoC 侧 SFC dump（16MB + 0x30000 EC 段）
                                   整文件 sha256 ddbd1cb48ee37825d6a2a2cfba34f71152cdfdb960acb30f8ebf516945575f3f
                                   前 16MB sha256 6159609e36ec6b4c6a3ba06619e378ff94c2a4858fececd98c370faaa0f1e3de
  old_1130/                        11-30 构建的旧 1.21（以旧 dump 为底）sha256 ab01f644382081d65b99b3619bc30acbc099a40c95f3e4ae3f05a452f6dd65c3b
  dsdt_1.20.dsl                    iasl 反编译的 DSDT（228KB，HIP08 服务器模板）
  README-刷写说明.txt              编程器刷写步骤与哈希
  w510_flash_wiring.svg/.png       飞线接线图
  w510_1.21_build.log              构建日志
tools/
  build_122.py        出新版本镜像：<在片读数> <出16M> --version N.NN（解压 FVMain、等长改版本串、重压、调 finalize、自检）
  verify_image.py     刷片前验证清单 + 刷后读回核对（--expect <升级包>），见 §5.0/§5.5
  make_update.py      <定稿16M> <Firmware.bin>：A/B 头 +0xC9 置 0、前置断言、RSA-SHA256 签名并回验
  w510-update.sh      <Firmware.bin> [--reboot]：scp → 两端 sha256 → 写 ESP 上的 Firmware.bin + updateflag.txt（&UF&）
  sfc_dump.py         在 W510 上经 /dev/mem 整片读 flash（只读，约 19s）：sudo python3 -I - <出文件> <起> <长>（脚本从 stdin 送）
  nvram_dump.py       列 NVRAM 变量（含已删除的历史版本）：nvram_dump.py <bin> --base <绝对偏移> [--size] [--name 子串] [--data]
  w510-fwlog.sh       把一个 EFI 程序装成 /boot/w510/FLASH_TEST.EFI 并设一次性 GRUB 启动项 [W510_APP=efi/xxx.efi] [--reboot]
  build_121.py        历史：从 1.20 dump 构建 1.21（DSDT/重压/公钥/版本/哈希），重压流程的出处
  build_full.py       Bank A → 整片 16MB（B=A 镜像）
  finalize_image.py   设版本/日期、B=A、重算两份哈希、断言（build_122.py 会调用它）
  extract_fv.py       <16M.bin> <outdir>：解压 FVMain、解析 DXE FV → mods/*.pe + modmap.json
  ifr_dump.py         解析 Setup 模块的 HII 字符串/IFR 表单
  sfc_write.py        Sfc 类（xfer/rdsr/wren/wrsr/erase/pp/read）+ status/dryrun/phase1/verify/phase2
  sfc_rdid.py / sfc_probe.py / soc_unlock.py / ...   各种 SFC 诊断脚本
  verify_sig.py       验证签名文件格式
  modstrings.py pehdr.py map_boot.py region_heads.py ...  分析辅助
efi/
  settimeout.c/.efi   把 EFI 变量 Timeout 设成 5 秒（结果写 \W510_SETVAR.TXT，然后冷复位）；-DTIMEOUT=0 改回
  fwlog.c/.efi        固件取证程序（USB 枚举状态 + 0x42000000 起 8MB 日志 → \W510_FWLOG.BIN）
  build_efi.sh        本地交叉编译：<源文件名>（EXTRA_CFLAGS=-DWAIT_SEC=2 之类）；gnu-efi-arm64/、pe-stub.efi、elf2efi.py 是依赖
  flash.c 等          旧的 EFI 刷写应用（已被编程器和在带升级取代，留作参考）
gui/                华硕风格图形设置界面（独立 EFI 程序，不刷固件），见 §11.11
  build.sh           编译 → w510ui.efi；--selftest 自动截图+写日志+冷复位（不写变量）；--emu 给 QEMU 用参考设置数据
  qemu_test.sh       QEMU 自测出图：[宽x高]，产物 build/qemu/shot0.png（EZ 页）、shot1.png（高级页）
  qemu_click.sh      QEMU 交互测试（键盘驱动，约 2 分钟）：改设置、风险确认、恢复默认、退出冷复位全流程
  qemu_f2.sh         QEMU 验证"开机按 F2 进本界面"整条链（五遍：基线/安装/按F2/恢复/回到基线）
  w510-ui-install.sh 把 w510ui.efi 拷到真机 ESP 的 \EFI\w510\（只拷文件，不改 NVRAM）
  gen_settings.py    从 PlatformSetupDxe.pe 的真实表单生成设置表 build/settings_data.c（分类/说明/风险提示在 ANN 里手写）
  mkassets.py        字体子集化（Noto Sans CJK，约 841KB）；必须先跑 gen_settings.py
  w510-ui-fetch.sh   真机跑完后取回 ESP 根目录的截图和日志到 gui/real/
  data/oemconfig_live.bin   真机当前有效的 OemConfig（0x3FF 字节）
  edk2_ref/          edk2-stable201903 头文件，写协议结构时对照
  src/               app.c 页面与主循环；oem.c OemConfig 读写；ec.c 开盖检测 EC 同步；f2entry.c F2 指向与进原 Setup；ui/gfx/font/input/info/fsutil 控件与底层
fw120/mods/ fw121/mods/ fw121_live/mods/   1.20 / 1.21 镜像 / 1.21 在片读数解出的模块（129 个 .pe，文件偏移 == RVA）
fwlog/                取证转储和日志文本、12-03 改完 Timeout 后的 NVRAM A 读数
kernels/              44 内核的 vmlinuz/config/System.map、解压的 Image、相关源码
W510x-BIOS-接管文档.md  本文
```

W510 机器侧：`~/w510-backup/grub-20261202/`（改 GRUB 前全部原文件）、`~/w510-tools/`（SFC 脚本副本，可能已被清，必要时从 tools/ 重新 scp）、`/boot/w510/FLASH.EFI`、`FLASH_TEST.EFI`（旧 EFI 刷写器，现在无用，可删）。

---

## 4. 已完成的工作（按时间）

### 4.1 DDRC PMU 根因与修复
- DSDT 是 HIP08 服务器模板，声明了 4 个不存在的 DDRC PMU 设备（`HISI0233`，0x94D20000–0x94D5FFFF，无 `_STA`）。Linux ≥4.19 内建 `hisi_ddrc_pmu` 按 HID 匹配，probe 第一行 `readl(base+0x710)` 读死地址 → 总线挂死 → 新发行版装不上（博客问题）。
- 修法：DSDT 内 4 处 `HISI0233` 原位改成等长 `HISX0233`（表长不变、ACPI 头校验和只覆盖 36 字节头，不用重算）。内核不再创建匹配设备。代价为零（这些 PMU 本来就不存在）。
- 真机验证：`grep -c HISI0233 /sys/firmware/acpi/tables/DSDT` = 0，`HISX0233` = 4；平台设备 `HISX0233:00–03` 存在但无驱动绑定；perf 事件源只有 `armv8_pmuv3`；去掉 `initcall_blacklist` 后 w510 内核正常启动。
- **别用 devmem2 探 0x94D2xxxx**，那是让内核挂死的同一类访问。

### 4.2 公钥替换
- 公钥 FFS `a2d20ce3` 在未压缩的 FV1：A raw @0x94D6F8（0x18 头 `{1,0,0xd,0,0x100,0x200}` + 模数 @0x94D72C 0x100 字节 + 0）；B 在 0xD4D6F8/0xD4D72C。两份 Bank 都换。与 1.00.22 字节相同（华为同一把密钥）。
- 模数取法：`openssl rsa -pubin -in w510_own_pub.pem -noout -modulus`，去掉 `Modulus=`，hex 解码 256 字节。
- **没有**打验签旁路（1.20 UpdateFirmware 的 0xaecc `40 fb ff 54` → `1f 20 03 d5` 是可用的 NOP 点，刻意没用：保留验签 = 固件会拒收损坏的升级文件）。

### 4.3 版本号 1.20 → 1.21
- 0xBF0058 / 0xFF0058 ASCII 16 字节；UTF-16 三处 0x840B14 / 0x8C2EC0 / 0x8D4DE8（SMBIOS/Setup 显示；在哈希区间内）。B 的对应位置由镜像覆盖自动一致。

### 4.4 1.21 构建结果（以 12-02 芯片读数为底）
- FVMain：解压 11398528 字节；DSDT 在解压流 raw 0x5814DC（=0x80+0x58145C），长 0x7425；重压后 1485448（原 1492158，-6710）；段 0x16C4D6→0x16AAA0；FFS 0x16C4EE→0x16AAB8；结束 0xAB8A78（上限 0xB70000）；FFS 头校验 0xFA→0x4A。
- Bank 哈希 429b5d0a…→`48e7c486c1c31a35f47362d0b9f568560d66a432d836be511065fbf10121ae0e`。
- 相对芯片原内容差异：A 的 0x840000 / 0x8C2000 / 0x8D4000（版本串）、0x94D000–0xABAFFF（FVMain+公钥）、0xBF0000（头）；B 的镜像 0xC40000 / 0xCC2000 / 0xCD4000 / 0xD4D000–0xEBAFFF / 0xFD0000（NVRAM 镜像）/ 0xFF0000 / 0xFFF000–0xFFFFFF（DMI）。NVRAM A 与 0x6D0000–0x700000 未动。

### 4.5 在板读取与刷写（RT809H）
- 芯片在主板背面。用万用表认芯片：断电、抠电池，**只有 4 脚对地响**（GND），斜对角 8 脚有 1.8V 电轨特征，1↔8 ≈10kΩ（CS# 上拉），3↔8、7↔8 0–10kΩ（WP#/HOLD# 上拉）。4 脚定了，同侧另一端就是 1 脚。
- 板上有测试点，测试点到引脚之间约 30Ω（SoC 侧串阻），可直接用。
- 飞线 6 根：CS#(1) SO(2) SI(5) SCK(6) VCC(8) GND(4 或板地)；WP#/HOLD# 不接。接线图 `docs/w510_flash_wiring.svg`。
- RT809H 选型 **MX25U12835F（1.8V）**，绝不能选 MX25L12835F（3.3V 烧芯片）。线 ≤20cm 编程没问题；**主板上电前必须拔掉编程器线**（XIP 总线上开路短截线 >3cm 会随机启动失败）。
- 只读验证流程：ID `C2 25 38` → 整片读两次一致 → 与基准比对。12-02 读数与 11-30 SoC 侧 dump 比对：IMU/代码/表/头/DMI 逐字节一致，差异只有 NVRAM（后续启动的变量回收）和 0x6E0000 回执 → 飞线可靠。
- 可替换的芯片（固件表里 1.8V 16MB）：MX25U12835F、W25Q128DW/FW（EF 60 18）、GD25LQ128（C8 60 18）、N25Q128A11E（20 BB 18）、S25FL127S（01 20 18）。

### 4.6 真机验证 1.21（12-02 22:20）
- `dmidecode -s bios-version` = 1.21，Vendor Byosoft，Release 05/21/2020。`cat /proc/cmdline` 已无 `initcall_blacklist`，重启后正常进入 w510 内核。

---

## 5. 如何打包新的 BIOS 固件（完整流程）

### 5.0 一键流程（12-03 真机跑通的就是这一套，照抄、改两个变量即可）

```bash
cd ~/w510x-bios
BASE=images/w510_machine_1.22_sfc_20261203.bin      # 底片 = 最近一次在片整片读数（§5.1）
VER=1.23                                            # 新版本：N.NN 四个字符，必须严格大于在片的 1.22

# 1. 出镜像（只改版本号）
python3 -I tools/build_122.py $BASE images/w510_${VER}_full16M.bin --version $VER

# 2. 刷片前验证，必须"全部通过"（退出码 0）
python3 -I tools/verify_image.py images/w510_${VER}_full16M.bin $BASE --version $VER

# 3. 签名升级包
python3 -I tools/make_update.py images/w510_${VER}_full16M.bin images/update/Firmware_${VER}.bin

# 4. 放到 ESP + 写升级标志（先不重启）。会打印两端 sha256、flag 内容、GRUB 的一次性启动项
tools/w510-update.sh images/update/Firmware_${VER}.bin
#    确认机器空闲、期间不会断电之后再重启（约 1 分钟后回来）：
ssh $W510_HOST sudo systemctl reboot
#    机器本来就空闲的话，第 4 步直接带 --reboot 一步到位。

# 5. 回到系统后核对
ssh $W510_HOST 'cat /sys/class/dmi/id/bios_version'                     # 应为 $VER
ssh $W510_HOST 'sudo python3 -I - /tmp/rb.bin 0 0x1000000' < tools/sfc_dump.py   # 整片读回，约 19 秒
scp $W510_HOST:/tmp/rb.bin images/w510_machine_${VER}_sfc_$(date +%Y%m%d).bin
python3 -I tools/verify_image.py images/w510_machine_${VER}_sfc_$(date +%Y%m%d).bin $BASE --version $VER \
    --expect images/update/Firmware_${VER}.bin        # 在片内容与升级包的差异只允许在 Bank A 的 NVRAM
```

注意：
- 第 1 步**只改版本号**。要改 DSDT、公钥、模块代码，得先照 §5.3 把改动做进底片的 FVMain（`build_122.py` 里的 `unpack_fvmain()` 和重压段可以直接复用），再走第 2 步起。
- 第 4 步之后、重启之前，**任何一次重启都会触发升级**；升级期间断电只能编程器救（§5.6 第 6 条）。
- 升级成功时固件不留 `UpdateResult.txt`，`\Huawei\` 目录是空的、版本号变了，就是走完了（§11.9）。
- 真机上的 `/tmp/rb.bin` 一重启就没了，读完及时 scp 回来。
- 用编程器刷：第 1–2 步相同，第 3–5 步换成 §5.6 路径 A，刷 `images/w510_${VER}_full16M.bin`。

### 5.1 选择底版
- 以后一律以**当前在片内容**为底：现在用 `images/w510_machine_1.22_sfc_20261203.bin`（12-03 00:50 刷后整片读数），或者先用 RT809H/`tools/sfc_dump.py` 重新整片读一份（NVRAM 会因启动而变，这是正常的；比对时代码区必须一致）。
- 只改 **Bank A**（0x800000–0xBFFFFF），然后让 `finalize_image.py` 把 B 做成 A 的镜像。**不碰 0x800000 以下**。

### 5.2 可改什么、在哪改
| 想改的东西 | 位置 | 方法 |
|---|---|---|
| DSDT/ACPI 表 | FVMain 内解压流 raw 0x5814DC 起 0x7425 字节（DSDT） | 必须走 build_121.py 的"解压→改→重压→修 FFS"流程（§5.3）。只做等长原位替换最安全；改长度需重算 DSDT 校验和与 FFS |
| 公钥 | 0x94D72C 256B（B 自动镜像） | 直接改字节 |
| 版本/日期 | 头 +0x58/+0x68；UTF-16 五处：未压缩的 0x840B14/0x8C2EC0/0x8D4DE8 + 压缩流里的 `SmbiosMiscDxe`（解压流 0x5004AC）/`PlatformSetupDxe`（解压流 0xA1BA1E，Setup 主页显示的就是它） | `tools/build_122.py <在片读数16M> <出16M> --version N.NN`（解压→等长替换→重压→finalize 一步到位，见 §11.9）。只改未压缩三处用 `finalize_image.py --pei-strings` |
| 模块代码（DXE 驱动、Setup IFR、UpdateFirmware 等） | 解压后的 DXE FV（`extract_fv.py` 得到 `mods/*.pe`） | 改完必须重新组装进 DXE FV 并重压 FVMain。DXE FV 已满（0xADED80/0xACFC00），**加模块要扩 FV**；我们压缩后 FVMain 到 0xAB8A78，距 0xB70000 还有约 750KB |
| Setup 隐藏项 | PlatformSetupDxe.pe 内 HII FORMS 包 @0x52DB7（长 0x84C） | 把 `SUPPRESS_IF TRUE`（`0A 82 46 02`）改成 `SUPPRESS_IF FALSE`（`0A 82 47 02`）即可显示（未验证，HII 包无校验和） |
| 防回滚 | 头 0xBF00C6（=2 严格大于） | 置 0 可关版本检查；或 Setup 的 OemConfig[0x3a3] |

### 5.3 FVMain 重压流程（build_121.py 的核心，照抄即可）
`build_122.py` 里的 `unpack_fvmain()` 和"重压"一段就是下面流程的函数版，写新脚本时直接复用，不用再抄。
```
FFS = 0x94DFC0            # GUID 9e21fd93-9c72-4c15-8c4b-e77f1db2d792，24 字节头，Size 在 +20（低 24 位）
sec = FFS + 24            # 段类型 0x02 GUID 定义段，GUID ee4e5898-3914-4259-9d6e-dc7bd79403cf
dataoff, attrs = u16 @sec+20, u16 @sec+22
comp = img[sec+dataoff : sec+sec_size]
raw = lzma.decompress(comp, format=lzma.FORMAT_ALONE)      # 11398528 字节；头 5D 00 00 00 01 + 8 字节解压长度
... 修改 raw ...
new_comp = lzma.compress(raw, format=FORMAT_ALONE,
          filters=[{"id":FILTER_LZMA1,"preset":9,"dict_size":1<<24,"lc":3,"lp":0,"pb":2}])
struct.pack_into("<Q", new_comp, 5, len(raw))              # liblzma 写的是"未知长度"，edk2 解码器需要真实长度
new_sec_size = dataoff + len(new_comp); new_ffs_size = 24 + new_sec_size
# FFS 头：Size 更新；Header 校验 = (0x100 - sum(头[16]=0,头[17]=0,头[23]=0])) & 0xFF；头[17](File) 必须为 0xAA
# 写回：FFS 头 + 段头(类型|大小) + 新流；新流末尾到旧末尾按 4K 对齐全部填 0xFF
```
验证：`lzma.decompress(new_comp) == raw`；`extract_fv.py` 能解析输出文件（DXE FV 130 文件）；FFS 头校验和重算用旧值先验证算法。

### 5.4 定稿：`finalize_image.py`
```
python3 ~/w510x-bios/tools/finalize_image.py <改好A的16M.bin> <out16M.bin> --version 1.22 [--date 2026.12.02] [--pei-strings]
```
做的事：两份头写版本/日期；可选改 3 处 UTF-16；`B[0xC00000:0xFF0000]=A[0x800000:0xBF0000]`，`B头=A头`，`B DMI=A DMI`；重算 0xBF0176/0xFF0176；断言 A/B 代码一致、头一致、平台串存在。版本必须比在片版本大（VersionCheck 模式 2）。

### 5.5 离线验证清单（写片前必须全过）
1. 文件 16,777,216 字节；`extract_fv.py` 能解出 FVMain 和 130 个模块。
2. `SHA256(img[0x800000:0xB70000]) == img[0xBF0176:0xBF0196]`，B 同理。
3. `img[0x800000:0xBF0000] == img[0xC00000:0xFF0000]`。
4. 与底版按 4K 扇区比较，差异只落在预期区间。
5. 头 +0x88 `ARM1620s\0`、+0xA8 `PANGU` 未动；0x780000 为 FF。

一键跑完（另加公钥、版本串普查、IMU 未动、解包对比）：`python3 -I tools/verify_image.py <镜像> <底片> --version N.NN`

### 5.6 两条写入路径

**路径 A：编程器（已验证可行）** — RT809H 在板飞线，流程同 §4.5；写 `out16M.bin` → 校验 → 整片读回两次 → sha256 相等才上电。

**路径 B：官方在带升级（公钥已是我们的；12-03 已按 `UpdateFirmware.pe` 逆向核对下列细节，并在真机上成功一次：1.21→1.22，见 §11.9）**
1. `tools/make_update.py <定稿16M.bin> <Firmware.bin>`：A/B 头 +0xC9 置 0（否则固件会去新镜像 +0x1000000 取 EC 段），再对 body 签名。头在 Bank 哈希区间之外，但**在升级包的签名区间之内**，所以必须先置 C9 再签。
2. 文件要求（偏移均为 `UpdateFirmware.pe`）：只要求 FileSize > 0xFFFFFF（0xa920–0xa92c），没有上限、没有等值检查、文件开头没有魔数检查；整个文件一次读进内存。签名 = 文件尾 256 字节，RSA-2048 PKCS#1 v1.5，对 `[0, FileSize-0x100)` 做 SHA-256（0xbe2c–0xbf0c），失败回退 SHA-1。默认 official 布局 16MB + 0x30100（填 FF）+ 签名 = 0x1030200。
3. `tools/w510-update.sh <Firmware.bin> [--reboot]`：scp → 两端 sha256 核对 → 写 `/boot/efi/Huawei/Firmware.bin` 和 `updateflag.txt`（内容恰为 4 字节 `&UF&`），默认不重启。
4. 固件在 ReadyToBoot 回调里（0xc0bc → 主流程 0xa650）：读在片 16MB → 验签（片内公钥文件 a2d20ce3）→ PlatformCheck → VersionCheck → 把 19 条 Reserved 区（OEM 头 +0xCB 起的 7 条记录 + 12 条固定记录）从在片读数回填进新镜像 → 写片 FUN_0xa38c：从地址 0 起按 64KB 块，先读在片块比较，**相同就跳过**，不同才擦 → 写 → 回读校验（失败重试 5 次，仍失败记状态 13，不回滚）→ +0xC9==0xEC 才做 EC 更新 → 写 `\Huawei\UpdateResult.txt` → 删 flag 和镜像 → 冷复位。下一次开机 IMU 发现 B≠A 写 0x99AA，再一次开机 RecoveryBIOS 把 A 同步到 B。
5. 结果码：验签失败 7；读在片失败 2；PlatformCheck 失败 10；VersionCheck 失败 11；写片失败 13；EC 失败 14（成功码未确认，表在 .bss）。所有这些路径最后都会删 flag + 镜像并冷复位，**不会无限重启**；只有文件不存在/打不开时直接返回继续引导。
6. 风险：第一个被擦写的块是 0x840000（Bank A 的 SEC/PEI 启动区），擦写那几秒内断电就只能编程器救。第一次测试时飞线/编程器必须在手边，升级期间别碰电源。
7. 别用 +0xC9=0xEC 配 0x1030200 布局：EC 段长度 = FileSize − 0x1000100 = 0x30100，不满足 FUN_0x9a78 的 0x400 对齐要求，会在 16MB 写完之后报 EC 失败（14）。真官方包按这个约束推断应是 0x1030100，未核实。

---

## 6. 固件内部知识速查（1.20，偏移均为 UpdateFirmware.pe 文件偏移 = RVA）

| 项 | 值 |
|---|---|
| 入口 / 回调 | entry 0xc92c；ReadyToBoot 回调 0xc0bc（升级）/ 0xc0fc（恢复 RecoveryBIOS） |
| 主流程 | 0xa650；公钥查找 FUN_0000ec54（GUID 字面量 @0x1ae14）；RSA_verify FUN_0000fd7c；SHA-256 验签调用 @0xaec4；SHA-1 回退 0xaef8–0xaf1c；**旁路 NOP 点 0xaecc**（未用） |
| 检查 | PlatformCheck 0xb03c（头 +0xC5=='U' 跳过；需 `ARM1620s`/`PANGU`）；VersionCheck 0xb088→0xb2fc（模式 2，仅 OemConfig[0x5d]==1 时比较 +0x58，新版本必须严格大于） |
| 写片 | Reserved 复制 FUN_000091a4 @0xb0c8–0xb5d4；写片 FUN_0000a38c @0xb25c；EC 更新 @0xbabc/0xbae0；结果码 @0x354f4 |
| 标记处理 | 0xc338/0xc340/0xc41c/0xc424/0xc6a8 处比较 0x99AA/0x88BB；失败计数门限 ≤3；读 0x780000 最多重试 5 次 |
| 日志串 | "BIOS read biaoji", "FlashFailtimes = 0x%x", "start repire BIOS !", "Reserved 0x%x - 0x%x to 0x%x - 0x%x" |
| 源码路径 | /home/huawei/CI_Pangu/BIOS/… HwPkg/UEFI/Products/Common/Drivers/UpdateFirmware |

### SFCDriver（芯片识别/QE）
- 芯片表 .data 0x200E8 起 8 项×0x38：`{idx u32@0, name* u64@8, mfr/ext/dev/density @0x10, flags @0x14, size @0x1C, sector @0x20, page @0x24, 操作码 @0x28}`。
- 8 项：`n25q128mb` 20 BB 18；`S25FS128S` 01 20 18；`n25q128mb` 20 BB 21（1Gbit，idx 0x102）；`S70FS01GS` 01 02 21（QE 不认）；`N25Q512A` 20 BA 20（无操作码，QE 不认）；`25u12835fv` C2 25 38；`w25q128fw` EF 60 18（与 W25Q128DW 同 ID）；`gd25lq128d` C8 60 18。
- 匹配循环 0x123b8（`cmp w0, #8`），识别/QE 函数 0x107a4 认 20 BB 18 / 20 BB 21 / 01 20 18 / EF 60 18 / C8 60 18 / C2 25 38，其余返回 0x8000000000000012 不启动。IMU 分区有一份同样的表（文件 0x1ea70，无引用）。

### SFC 控制器（Linux 经 /dev/mem 可读整片）
- 基址 **0x206200000**（9 位，0x20620000 是内存，别写错）。CMD_CFG 0x300：bit0 START、[2:1] CS、bit3 ADDR_EN、[6:4] dummy、bit7 DATA_EN、bit8 RW（1=读）、[16:9] 长度-1；CMD_INS 0x308；CMD_ADDR 0x30C；DATABUF 0x400（小端字，bit[7:0] 为线上第一字节）；INT_RAW 0x120（bit0 完成，bit5 IACCES）；INT_CLR 0x12C。
- 读：INS 0x03，CFG = START|ADDR_EN|DATA_EN|RW|(n-1)<<9，≤256B/次。RDSR 0x05 CFG 0x181；RDID 0x9F CFG 0x581（DATABUF 低 24 位 = density<<16|dev<<8|mfr）。WREN 0x06；WRSR 0x01 CFG 0x81 写 1 字节；PP 0x02；SE 0x20；BE 0xD8。
- 退出 UEFI 时 SR1=0x3C（BP 全保护、QE=0）；写前 WREN→WRSR 0x00，写完恢复 0x3C。XIP 窗口 0x204000000（32MB）镜像 flash，对未保护区 mmap 写即编程。
- 脚本：`tools/sfc_dump.py <out>`（约 19s）、`tools/sfc_rdid.py`、`tools/sfc_write.py`。在 W510 上用 sudo 跑，脚本先 scp 过去。

### ACPI / DSDT 要点（HIP08 模板，335 个设备）
- `COM0` PL011 0x94080000 IRQ141（ARMH0011）；`UART` PNP0501 @0x3F00003F8；`WIFI` HISI1103（GpioIo 输出 GPOA 0x19/0x18/0x1A/0x1B/0x1C、NGPO 0x04/0x0C；GpioInt NGPO 0x1D 低有效、GPOA 0x13 高有效）；`COM1` I2C0 SC16IS750@0x4D；`COM2` SPI0 _CID SC16IS750；`RTC0` RX8900 I2C4@0x32；I2C0–4 HISI02A2；SPI0 HISI0173；GPIO GPOA/GPO0/NGPO HISI0181；SFC0 HISI0343；SCMI HISI0351 mailbox 8/0x40；PCIe 根端口 PCI0–9/PCIA/B；POE0–3；L300–L307/MB30–MB3D 由 PSTA 隐藏；CPU0–9 仅 `_HID/_UID`（**无 _CPC**）；`HISX0233`×4。
- 系统里已有：ACPI 表 APIC DSDT FACP FACS GTDT IORT MCFG PCCT PPTT **SPCR** SSDT VFCT；平台设备 HISI0152×12、HISI0173、HISI0181×3、HISI0192、HISI0197、HISI0213×6、HISI0243×2、HISI02A2×5、HISI0311、HISI0343、HISI0351、HISI1103、HISX0233×4、ARMH0011、PCCT、sbsa-gwdt.0。
- `_OSC` 只放行 AER；IORT 无 SMMUv3；无 _OSI。

### 值得关注的固件模块（`fw120/mods/`）
| 模块 | 能力 | 开关/线索 |
|---|---|---|
| ConsolePrefDxe | 变量 `ConsolePref`（"Console Preference Selection"），ReadyToBoot 时按它 `RemoveSpcrTable`/`RemoveDtStdoutPath` | 串口控制台重定向（SPCR）是内置的 |
| SerialDxe | PL011 驱动；`OemSerialLogDxeInit`、`OEM_LogStringToMem`、PeiSerialLogHob | 固件日志走串口 |
| HwDfxCreateLog / HwDfxWarmbootCreateLog / HwDfxMaintainDxe | 把固件启动日志写成文件到 ESP（目录 BIOS_DFX_DIR_BIOS / BIOS_DFX_DIR_ARM），热重启时落上次日志；EC 挂死检测 `HWECGetHangStatus`、蜂鸣 `HwSendECSpkAlarm` | 变量 `HwDfxLogSerialVaribale`、`HwDfxCauseLogVaribale`、`HwWarmbootDfxLogSerialVaribale`（注意拼写） |
| HwMfgModeConfigDriver | 工厂模式（EC 命令判断，"NOT MFG"） | Setup 的 MFG 默认库 |
| PowerDownClusterDxe | "Power down skt%d cluster 6/7" / "cluster 4&5&6&7" | 24 核/16 核 SKU 判定点 |
| PowerSavingConfig | Totem 互连降 1GHz、关未用模块时钟门控、DdrMode | 硬编码常量 |
| CppcInitDxe | InstallAcpiTableForCppc、CPPC SRAM 区 | 但 DSDT CPU 设备无 _CPC，系统无 cpufreq |
| SecureBootConfigDxe（376KB） | 完整 edk2 PK/KEK/db/dbx 管理（"Are you sure you want to delete PK?"） | 主菜单只有"安全启动 开/关"，可用 REF 把它的 FormSet 挂进菜单 |
| USB：EhciDxe、XhciDxe、UsbBusDxe、UsbKbDxe、UsbMouseDxe、UsbMassStorageDxe、UsbCfgDxe、PcieSwitchUsb、SetupMouse | **没有 OhciDxe** → UEFI 下只有挂在 XHCI 控制器上的口能用键盘 | 键盘问题的第一嫌疑 |
| ByoUiApp | BootNext、启动等待按键时间、启动类型排序、无启动设备自动重启、RamDisk | |
| tftpDynamicCommand | 有 tftp 命令但没有 Shell | 扩 FV 可加 Shell |

### Setup（PlatformSetupDxe）隐藏项（`ifr_dump.py` 实证）
VARSTORE `OemConfig` GUID 42927b59-58fc-41be-8f59-d17c021a7013 size 0x3FF；主表单 af5b0619-4d15-404b-8ee0-318e05761279 "主画面"。
| OemConfig 偏移 | 选项 | 状态 |
|---|---|---|
| 0x399 | 语言（0 英文 / 1 简体中文，默认中文） | SUPPRESS_IF TRUE |
| 0x39d | 仅内置硬盘启动 | 条件隐藏 |
| 0x39e | 安全启动 开/关（默认开） | 可见 |
| 0x39f / 0x3b0 / 0x39c / 0x3b2 | 无名 ONE_OF | SUPPRESS_IF TRUE |
| 0x3a0 | 安全芯片 开/关 | 无 TPM 时隐藏 |
| 0x3a1 / 0x3a2 | 开盖检测（默认开）/ 状态 | 可见 |
| **0x3a3** | **BIOS 防止回滚** 开/关（默认开；"Enable 后不允许升级为旧版本"） | 仅当标志 [0x3ae]≠0 才显示 |
| 0x3a4 | 显示能力标志 | — |
| **0x3a5** | **显示输出 集显/独显/双显**（默认独显） | 仅当 0x3a4≠0 才显示 |
| 0x3a6/0x3a7 | USB 端口 / HDD 设备（开） | 可见 |
| 0x3a8 | PXE 设备（关） | 可见 |
| 0x3a9 | 声卡 开/关 | SUPPRESS_IF TRUE |
| 0x3aa | BIOS 升级配置保持不变（开） | 可见 |
| 0x3ab | 网络唤醒（关） | 可见 |
| 0x3b3 | 仅支持 USB 键盘/鼠标/光驱（关） | 可见 |
| 0x3b4 | 板载网卡（0=开 1=关） | 可见 |
| 0x3b5 | 板载优先 | SUPPRESS_IF TRUE |
| 0xb7 | 电源上电策略（关机/上次状态/开机） | 可见 |
| ACTION 8199 | 固件升级（触发 \Huawei\Firmware.bin 流程） | 可见 |

---

## 7. SFC/flash 在 Linux 里验证在片内容

```
scp ~/w510x-bios/tools/sfc_dump.py $W510_HOST:~/w510-tools/
ssh $W510_HOST 'sudo python3 ~/w510-tools/sfc_dump.py /tmp/now16M.bin'
# 期望：SHA256(now[0x800000:0xB70000]) == now[0xBF0176:0xBF0196] == 48e7c486…（1.21）
#      now[0x800000:0xB70000] == now[0xC00000:0xF70000]；IMU 区 == 刷前读数；0x780000 为 FF
```
NVRAM（0xBD0000–0xBE0000）会随启动变化，正常。

---

## 8. W510 系统侧现状（2026-12-02 22:50）

### 8.1 GRUB
- `/etc/default/grub`：`GRUB_CMDLINE_LINUX_DEFAULT="libata.force=2.00:disable console=tty0 arm64.nompam efi=novamap,noruntime"`（已去掉 initcall_blacklist），`GRUB_DEFAULT=0`。
- `/etc/default/grub.d/98-w510-rescue.cfg`：GRUB_DEFAULT=0、菜单显示、timeout 8、recordfail 8。`99-w510-safe.cfg`：cmdline `arm64.nompam efi=novamap,noruntime`。`kdump-tools.cfg`：crashkernel。
- `/etc/grub.d/08_w510_default`：生成第一项 "W510 verified default kernel 7.0.0-28-generic-w510"（版本来自 `/etc/default/w510-kernel` 的 `W510_DEFAULT_RELEASE`，命令行硬编码在脚本里）。`09_w510_rescue`："W510 known-good rescue kernel 7.0.0-14"（`/boot/w510-rescue/`）。`10_w510_adapted`：适配内核的测试项。`40_custom`：两条旧 EFI 刷写器项（可删）。
- 原版内核在子菜单：id `gnulinux-<内核版本>-advanced-<本机 machine-id 后缀>`。一次性启动：`sudo grub-reboot <id>`（已验证会被消费；若该内核起不来，断电重开即回默认项）。
- 改动前原文件全部备份在 W510 `~/w510-backup/grub-20261202/`。

### 8.2 内核
- 已装原版：7.0.0-14/28/38/42/43/44-generic（linux-image-generic-hwe-26.04 → 44）；`/boot/vmlinuz`、`initrd.img` 软链指向 44。
- 运行中：`7.0.0-28-generic-w510`，由 `/usr/local/sbin/w510-adapt-latest-kernel` 构建（非 deb）。
- **w510 内核配置缺少**：SERIAL_AMBA_PL011、ACPI_CPPC_CPUFREQ、ARM_SBSA_WATCHDOG、HISI_THERMAL、SPI_HISI_SFC_V3XX → 所以现在没有 ttyAMA0、没有 cpufreq、没有温度。
- **原版 44 配置**：ARM64_MPAM=y、HISI_PMU=m、HISI_PCIE_PMU=m、SERIAL_AMBA_PL011=y、ACPI_CPPC_CPUFREQ=m、HISI_THERMAL=m、ARM_SBSA_WATCHDOG=m、KVM=y、QCOM_SCM=y。镜像为 EFI zboot PE32+，zstd 载荷在文件偏移 0x624af8（W510 的 `/tmp/v44` 是 root 文件副本，用 sudo 删）。
- 适配器做的事：基于 `/usr/local/share/w510/kernel-config-7.0.0-14-generic`（sha256 426f567e…），禁用 ARM64_MPAM、HISI_PMU、HISI_PCIE_PMU、QCOMTEE、QCOM_TZMEM_MODE_SHMBRIDGE；内建 NVMe/HNS3/HID/XHCI/USB 存储/FAT/ext4/SAS/AHCI 等；给 arch/arm64/kernel/cpuinfo.c 打 MPAM 补丁并加 `arm64.nompam` 早期参数别名（原版内核不认 `arm64.nompam`）；LOCALVERSION `-w510`；状态目录 `/var/lib/w510-kernel-adapter/`，日志 `/var/log/w510-kernel-adapter-*.log`。**预检要求运行中命令行同时含 `arm64.nompam` 和 `initcall_blacklist=hisi_ddrc_pmu_module_init`（脚本 117–120 行），现在已不满足，复用前先改。**
- 其他观察：`/dev/kvm` 存在；`dmesg` 需 sudo；i2c-tools 未装；ACPI 表里有 SPCR；dmesg 有 IORT 的 UBSAN 警告（无害）；journal 每次启动时间都是 2026-09-16 22:55:31（RTC 复位，装回电池）。
- USB 拓扑：键盘 Logitech G512 (046d:c33c) 挂在总线 003（HiSilicon XHCI 7a:02.0）→ RTS5411 hub → 端口 3；Realtek USB 音频在总线 002（EHCI）；Goodix 指纹在总线 005（Renesas PCIe xHCI 卡）。

---

## 9. 待办（按优先级）

### 9.1 原版内核启动问题
1. 解压 44 的 zstd 载荷（偏移 0x624af8），`strings | grep -i -E "nompam|id_aa64pfr0"` 看它认不认禁用 MPAM 的参数。
2. 不认就编译：取 `/usr/lib/src/linux-source-7.0.0`？→ 实际路径 `/var/lib/w510-kernel-adapter/*/source/linux-source-7.0.0`（7.0.0-28 的源；44 需 `apt source`/linux-source-7.0.0），配置 = `/boot/config-7.0.0-44-generic` + `CONFIG_ARM64_MPAM=n`（不要用 7.0.0-14 的旧配置，否则串口/cpufreq 又没了），装成 `7.0.0-44-generic-nompam` 之类。
3. 用 `grub-reboot` 一次性测试；起不来就断电重开回 w510 内核（没有键盘，只能这样回退）。
4. 成功后再决定是否把默认项换成它（改 `/etc/default/w510-kernel` 或删除/重命名 08_w510_default）。

### 9.2 串口控制台（价值最高）
- PL011 @0x94080000：在板上找 TX/RX 测试点（SoC 附近，电平大概 1.8V）。原版/w510 新内核有 PL011 驱动后用 `earlycon=pl011,mmio,0x94080000 console=ttyAMA0,115200`。
- 固件侧：研究 ConsolePrefDxe 的 `ConsolePref` 变量取值（变量 GUID 需反汇编 0x1000–0x2000 段），让 ReadyToBoot 不删 SPCR、Setup 走串口——这也是无键盘进 Setup 的出路。

### 9.3 BIOS 阶段无键盘
- 已查明的线索：键盘在固件里已枚举，`Timeout` 变量 = 0，固件打印 F2 提示后立刻引导（§11.8）。**12-03 已把 `Timeout` 改成 5 秒**（§11.9），待用户确认启动时 F2 能否进 Setup、GRUB 方向键是否可用。
- 嫌疑：固件无 OhciDxe，只有 XHCI 口能用；G512 游戏键盘经 RTS5411 hub、1000Hz 轮询。先用最普通的 wired 键盘直插主板 XHCI 口冷启动试；或把键盘轮询率降到 125Hz（piper/libratbag）。
- 长期：串口控制台进 Setup；或固件补 OhciDxe/调整 UsbCfgDxe（有风险，需编程器兜底）。

### 9.4 其它
- 装回 CMOS 电池。
- 打开 DFX 日志落盘（变量 `HwDfxLogSerialVaribale` 等），零硬件拿固件日志。
- 第一次在带自签升级：**已完成**，12-03 用 `Firmware_1.22.bin` 成功（1.21→1.22），流程和核对见 §5.6、§11.9。以后再走这条路：出镜像 → `verify_image.py` 全过 → `make_update.py` → `w510-update.sh`，刷完用 `sfc_dump.py` 整片读回核对。
- Setup 隐藏项：关防回滚、显示输出、语言、SecureBootConfigDxe 菜单（§5.2）。
- Wi-Fi：移植 `liuwang97/linux-l410` 的 `drivers/staging/hi110x`（L410 是设备树平台，W510x 是 ACPI，需按 `HISI1103` 补匹配）+ 固件 blob（UOS/麒麟镜像）。
- 温度/电压：EC（ITE8320）与 VRM PMBus 需 DSDT PRP0001 节点 + 驱动；hisi_thermal 只有 DT 绑定。
- CPPC：DSDT CPU 设备无 _CPC，CppcInitDxe 装的表需核对；或研究 SoC 固定频率。
- 核心：PowerDownClusterDxe 关 cluster 6/7，eFuse 是否允许未知——高风险实验，仅在编程器可用时做。
- 清理：`/etc/grub.d/40_custom` 的两条 flasher 项、`/boot/w510/`、W510 `/tmp/v44`。
- 可选：ESP32-S3 常驻编程器（电平转换 74AVC8T245 + 理想二极管给 1.8V 轨供电 + 板子关机检测互锁）；golden-B + GRUB 写 0x88BB 恢复；自动故障转移实验（§2.2）。

---

## 10. 纪律与坑

1. **万万不能变砖**：不动 IMU 分区（0x0–0x3FFFFF）；两 Bank 一致且哈希正确；NVRAM/DMI/按机区非必要不动；写片前离线验证全过；第一次在带升级时编程器在手边。
2. `/tmp` 会被清；产物放 `~/w510x-bios/`。`/tmp/w510/fw120` 已丢过一次，模块已重新解到 `~/w510x-bios/fw120/mods`。
3. `.pe` 文件偏移 == RVA；objdump 用 `aarch64-linux-gnu-objdump -D -b binary -m aarch64 --adjust-vma=0`。系统 objdump 不支持 aarch64。
4. ImageMagick 渲染 SVG 不出中文和折线，用 cairosvg。
5. 没有键盘 → 任何启动测试都要保证"失败后断电重开能回默认项"。
6. 改 GRUB 五处命令行：`/etc/default/grub`、`/etc/default/grub.d/99-w510-safe.cfg`、`/etc/grub.d/08_w510_default`、`09_w510_rescue`、`10_w510_adapted`，然后 `update-grub`。
7. 别用 devmem2 探 0x94D2xxxx；别选 MX25L12835F（3.3V）；编程器线在上电前拔掉。
8. 机器 headless，用户有显示器和相机可拍屏幕；屏幕照片很有价值。
9. 当时用的会话记忆文件不在本仓库里；结论以本文档和 `docs/接手指南.md` 为准。

---

## 11. 接管后核实与更正（2026-12-02 23:10–24:00）

本节只写核实过的事实；标注"子智能体"的是它逆向后本人抽查过字符串/调用点，其余是本人直接读到的。

### 11.1 更正 §8.2 / §9.1：原版 44 内核认 `arm64.nompam`
- 机器上 `/usr/src/linux-source-7.0.0/linux-source-7.0.0.tar.bz2`（7.0.0-44.44）的 `arch/arm64/kernel/pi/idreg-override.c:251`：`{ "arm64.nompam", "id_aa64pfr0.mpam=0 id_aa64pfr1.mpam_frac=0" }`；`id_aa64pfr0` 有 `mpam` 字段（130 行）。本机副本在 `kernels/src-7.0.0/`。镜像里也有该串（`kernels/Image-7.0.0-44-generic` 文件偏移 0x317bdc2）。
- 所以"原版内核不认 `arm64.nompam`"只对适配脚本当初基于的旧版本成立。现在 grub.cfg 里 44 的启动项命令行已经带 `arm64.nompam`；如果上次那次一次性启动用的就是它，那 **MPAM 就不是原因或不是唯一原因，也不需要为它自编内核**。缺的是一次看得见的启动（串口，或屏幕照片）。
- 取证材料：`kernels/` 下 vmlinuz/config/System.map（44）和解压后的 Image。解法 `tail -c +$((0x624af8+1)) vmlinuz-7.0.0-44-generic | zstd -d > Image`，zstd 结尾报 `unsupported format` 可忽略（帧尾有附加数据）。Image 文件偏移 = RVA；PE 节表 .text 0x10000+0x3040000、.data 0x3050000+0x13b8a00。`cpu_enable_mpam`（0x5fae8）前两条有效指令就是写 MPAM0_EL1/MPAM1_EL1。
- `tools/kernel_setup_params.py --refs` 可用；它的启动参数表部分在 7.0 镜像上读出来指针全零，**不可用**。

### 11.2 NVRAM 工具与本机控制台现状
- `tools/nvram_dump.py <16M.bin> [--base 0xBD0000|0xFD0000] [--live] [--name 子串] [--data|--dp]`：列变量（含已删除的历史版本）、解码设备路径和 Boot#### 负载选项。变量区格式：FV 头 0x48 + FFS 头（文件名 gEfiVariableGuid）→ 条目 = 0x20 字节非认证头 + UTF-16 名 + 数据，4 字节对齐；State 0x3f=有效，0x3c/0x3d=已删除。
- 本机（以 `images/w510_1.21_full16M.bin` 的 0xBD0000 为准）：`ConIn` = 任意 USB HID 键盘（`03 0f 0b 00 ff ff ff ff 03 01 01`）；`ConOut`/`ErrOut` = 显卡（`ACPI(BPC41D0)/PCI(0,0)/PCI(0,0)/ADR(0x80010303)`）；**串口不在控制台里**。`ConsolePref`（GUID 2d2358b4-e96c-484d-b2dd-7c2edfc7d56f，NV|BS，u32）= 1。Boot0001 = "UEFI Ubuntu Grub Boot(WDC…)"，Boot0004 = ByoUiApp（Setup），Boot0003 = BootManagerMenuApp。

### 11.3 固件自带串口终端，但现在每次启动都被摘掉
- 历史版本的 `ConIn`(0x4e)/`ConOut`(0x63)/`ErrOut`(0x63) 里带串口实例 `VenHw(d3987d4b-971a-435f-8caf-4967eb627241) / UARTx(115200,8N1) / VenMsg(7d916d80-5bb1-458c-a48f-e25fdd51ef94)`（TtyTerm；UART 节点是私有格式 `03 0e 13 00`，19 字节）。
- `BdsDxe.pe:0x9e34/0x9e40/0x9e4c` 无条件把该实例追加进 ConIn/ConOut/ErrOut（数据在 0x3ed00；`UpdateConsoleVariable` 在 0x4214，只做追加，不查设备是否存在）。
- 随后 `BdsDxe.pe:0x4478–0x4568` 对控制台变量里的每个实例做 `LocateDevicePath(控制台协议)`，找不到的用 `UpdateConsoleVariable(type, NULL, 实例)` 删掉。现在串口每次都被摘 → 那一刻串口终端设备没连上；历史上至少有一次是连上的（有一版 `ConOut` 只剩串口）。
- 三件套是配套的（本人核对）：`SerialDxe.pe:0x5040` 是它装在自己句柄上的设备路径模板 `VenHw(d3987d4b…)/UART(运行时填值)/End`；`TerminalDxe.pe:0xa1ac` 有 TtyTerm 的 GUID，给终端句柄装 SimpleTextIn/InEx/Out（`TerminalDxe.pe:0x6be8`，子智能体）；SetupBrowser 读 `gST->ConIn`、显示走 `gST->ConOut`（`SetupBrowser.pe:0x18718/0x1877c/0xb6b8`，子智能体）。所以串口实例只要留在 ConIn/ConOut 里，Setup 就能在串口上显示和按键（鼠标不行）。
- 串口参数 **115200 8N1**：`SerialDxe.pe:0x31c8–0x31f8` 写 Baud=0x1C200、DataBits=8、Parity=1、StopBits=1；EFI 里 Parity 枚举 1 = No Parity（0=Default，2=Even）。子智能体报告写的"8E1"是读错枚举，以这里为准。接收 FIFO 32、发送 FIFO 8。
- `ConsolePref`（子智能体逆向，变量名位置本人核对 `ConsolePrefDxe.pe:0x4c78`）：**不是控制台路由**。ReadyToBoot 回调（`ConsolePrefDxe.pe:0x3674`）：1 = Serial，保留 SPCR 和 DT stdout-path（默认值，变量缺失时写 1，`0x3c48`）；0 = Graphical，有 GOP 时删掉它们。不碰 ConIn/ConOut。PlatformSetupDxe 的 IFR 里没有串口/日志/DFX 选项；选择表单在 ConsolePrefDxe 自己的 formset（Device Manager 里）。
- **未解**：NVRAM 里自最后一次摘除（0xbd438c/0xbd43e0/0xbd441c，之后只有一条 MemoryTypeInformation）再没有 ConIn/ConOut 记录，而这之后机器至少启动过十几次。说明 0x9e34 的追加在这些启动里没有产生写入——要么那段代码在正常启动里不执行，要么 SetVariable 没落盘。要固件启动日志才能判。
- DFX 日志落盘：开关变量 `HwDfxLogSerialVaribale` 等在 `HwDfxCreateLog.pe:0x143d0/0x1440e/0x148b0`，取值在 `0x125b4–0x125d8` 解析（≤9），具体含义未确定（子智能体）；日志路径 `\Arm\BIOS\BiosDfxSerialLog` 等。

### 11.4 键盘路径（子智能体逆向，字符串本人抽查属实）
- 热键 F2=Setup、F12=启动菜单（`BdsDxe.pe:0x3e420/0x3e44b`），用 SimpleTextInEx 的 `RegisterKeyNotify`（串 `0x3bc00`），受 `BootOptionSupport` 变量门控（`0x20a30`）。
- 不按键进 Setup：`OsIndications` BootToFwUI（`BdsDxe.pe:0xa34c`）或 BootNext 指向 Boot0004。GRUB 菜单已有 "UEFI Firmware Settings" 项（`fwsetup`），`grub-reboot uefi-firmware` 应可一次性进入；进去后仍需输入设备。
- USB 栈是标准 edk2 模块 + 平台 `UsbCfgDxe`（Hi1620 USB PHY/端口初始化、按 socket 做 XHCI 复位，不读 Setup 变量）。`UsbKbDxe` 同时装 SimpleTextIn 和 SimpleTextInEx；没有平台代码把 USB 键盘排除出 ConIn。OemConfig 0x3b3 只限制 USB 大容量存储（`UsbMassStorageDxe.pe:0x3988`）。
- 断点较可能在 XHCI 控制器 → RTS5411 hub 这一层（子智能体判断，无直接证据）。最快办法是拿到固件 USB 枚举日志（串口或 DFX 日志落盘）。
- GRUB 2.14（arm64）在这台机器上没有 xhci/ehci/usbhid 模块，键盘只能靠固件的 ConIn；有 `efifwsetup`、`serial`、`terminfo` 模块。

### 11.5 工具与产物
- `tools/make_update.py <定稿16M.bin> <Firmware.bin> [--key …] [--layout official|slim]`：A/B 头 +0xC9 置 0；前置断言（两份头一致、Bank 哈希对、A=B 代码、平台串在、片内公钥就是这把私钥的公钥）；RSA-SHA256 签名后用公钥回验。默认 `official` 布局：body 0x1030100（16MB + 0x30000 + 0x100，补齐部分填 FF）+ 256B 签名 = 0x1030200；`slim` 是 16MB + 256B。固件对文件大小的要求 12-03 已逆向核实（只要 ≥16MB，见 §5.6）；**12-03 真机测试成功（1.21→1.22）**，过程和核对见 §11.9。
- `tools/w510-update.sh <Firmware.bin> [--reboot]`：scp → 两端 sha256 核对 → 写 `/boot/efi/Huawei/Firmware.bin` 和 `updateflag.txt`（`&UF&`），默认不重启。标志写上后任何一次重启都会触发升级。
- **`tools/finalize_image.py` 交接到手时有 3 处语法错误**（47/50/51 行少 `]`，按原样从未跑通过），已修并实测。
- 现成产物 `images/update/`：`w510_1.22_noop16M.bin` = 在片 1.21 只把 OEM 头版本串改成 1.22（与 1.21 镜像只差 0xBF0000/0xFF0000 两个扇区，Bank 哈希仍是 48e7c486…）；`Firmware_1.22_noop.bin`（sha256 3dc0c583503a6c65884d0ce2115d18c13db9f8ff17ed0c686e5fcaff4733a724）。内容零变化，适合做第一次在带自签升级的测试包。
- 本工作站的 `grep` 是 ugrep，对二进制文件按字节模式 `-c -o -P` 循环会静默输出空；搜模块里的 GUID/字节用 Python `bytes.count()`。

### 11.6 待用户确认
- W510 的 `~/` 下有 5 个误落的源码文件（`idreg-override.c init.h cpuinfo.c cpufeature.c init_main.c`，12-02 23:28，取源码时重定向写错位置；本机 `kernels/src-7.0.0/` 有副本），待确认后删除。
- `/tmp/v44` 已随重启清掉；`linux-source-7.0.0` 已装（7.0.0-44.44）。

### 11.7 启动阶段键盘不可用：现状与取证工具（12-02 深夜 – 12-03）
用户补充的现象：**启动阶段键盘连灯都不亮**，BIOS 和 GRUB 阶段都无效，进系统后才可用。

- **拓扑**（Linux 实测）：SoC 的 xHCI `7a:02.0 [19e5:a238]` **只有 1 个物理口**，接到 RTS5411 hub（`0bda:5411`/`0bda:0411`，4 口）；G512 在 hub 的 3 号口，全速 12M。另有 EHCI `7a:01.0 [19e5:a239]` + OHCI `7a:00.0 [19e5:a23b]`（两个 USB2 口；EHCI 上是 Realtek 音频 `0bda:49ab`）。PCIe 卡 Renesas uPD720202 `05:00.0` 要靠 Linux 灌固件，UEFI 阶段不可用。
  → 固件没有 OhciDxe，两个 USB2 口对全速/低速键盘必然不行；所有 USB3 口都依赖"xHCI → hub → 全速设备（TT）"这条链。换口没用，原因就在这里。
- **Setup 当前值**（NVRAM 实读 + `fw120/ifr_PlatformSetupDxe.txt` 的选项表）：`+0x3a6 USB端口`=1（打开，默认）；`+0x3a7`=1；`+0x3b3 仅支持USB键盘/鼠标/光驱`=1（**打开**，非默认；打开=1、关闭=0）；`+0x3b4 板载网卡`=0（打开）；`+0x3a8 PXE`=0；`+0x39e 安全启动`=0。不是"USB 端口被关"。0x3b3 的落点按子智能体逆向只在 UsbMassStorageDxe（把 U 盘限制成光驱），未复核。
- 固件日志的内存镜像从 Linux 读不到：`/dev/mem` 被内核挡住（`dd` rc=1）。
- **取证工具 `efi/fwlog.efi`**（`efi/fwlog.c`，sha256 `f321ad156ed71b6e9501da9f3714e5d9e91b07483fd2d7c93129fed53f38c073`，89088 字节，QEMU+AAVMF 冒烟通过，真机未跑）：由 GRUB chainloader 启动，把"固件把 USB 枚举到哪一步"列成文本（PCI 上的 USB 控制器及命令寄存器/BAR0、绑定了 `EFI_USB2_HC_PROTOCOL` 的句柄数、已枚举的 USB 接口、SimpleTextIn/Ex 句柄数、ConIn/ConOut/ErrOut 长度、OemConfig 几项），再把 `[0x42000000,0x42800000)` 原样追加，写到 **ESP 根目录 `\W510_FWLOG.BIN`**；屏幕显示同样内容，停留 20 秒后冷复位。只读硬件/内存，只写这一个文件。
  部署：`tools/w510-fwlog.sh [--reboot]`（装成 `/boot/w510/FLASH_TEST.EFI`，借用现成启动项 "W510 flasher TEST (read-only)"，原文件备份为 `.orig`，不改 GRUB）。读回：`ssh … 'sudo cat /boot/efi/W510_FWLOG.BIN' > fwlog.bin`，先看开头文本，再对后面部分 `strings | grep -i -E "usb|xhc|hub|kbd"`。
  预期：若 `USB host controllers` 为 0 或 PCI 上 USB 控制器 `cmd` 的内存位没置 → XhciDxe/UsbCfgDxe 没把控制器跑起来；若 HC=2 但接口里没有 hub → hub 枚举失败；若有 hub 没键盘 → 全速设备/TT 这一步。
- **EFI 本地构建已持久化**：`efi/gnu-efi-arm64/`（Ubuntu `gnu-efi_4.0.0-1_arm64.deb` 解出，deb sha256 `d990ce97…`）、`efi/pe-stub.efi`（`elf2efi.py` 借用的 PE 头，由 `pe_stub.c` 经 `objcopy -O efi-app-aarch64` 生成）、`efi/build_efi.sh [源文件名]`（`EXTRA_CFLAGS=-DWAIT_SEC=2` 可缩短冒烟测试的等待）。`elf2efi.py` 不再依赖 `/tmp/w510`；旧的 `build_local.sh` 还指向 `/tmp`，且刷写程序的 payload 生成脚本也没留下。
- 写这类程序时核对过的事实：`EFI_USB_IO_PROTOCOL` 共 13 个成员（照 edk2 `MdePkg/Include/Protocol/UsbIo.h`），`UsbGetDeviceDescriptor` 在 +0x30、`UsbGetInterfaceDescriptor` 在 +0x40，[4][5][11] 是返回 `EFI_UNSUPPORTED` 的桩；`gEfiUsb2HcProtocolGuid` = `3E745226-9818-45B6-A2AC-D7CD0E8BA2BC`（凭记忆写的两处都错过，以固件模块/官方头为准）。

### 11.8 取证结果（12-03 00:04–00:25）
**取证程序真机运行成功。** 结果 `fwlog/W510_FWLOG_20261203.bin`（sha256 `8b570849…`，8.39MB；开头 3042 字节文本摘要，其后是 0x42000000 起 8MB；日志文本已单独存成 `fwlog/fwlog_text_20261203.txt`，521 行）。日志区头在 0x42000000：偏移 2 处 u16 `0x55AA`，偏移 12 处 u32 = 文本长度（31971），文本从 +0x10 起。

- **键盘在固件里是枚举出来的**（GRUB 阶段的状态）：xHCI `7a:02.0` `cmd=0006`；`EFI_USB2_HC_PROTOCOL` 句柄 3 个；已枚举接口 12 个，其中有 RTS5411 hub 和 `046d:c33c`（if 0 class 03/01/01 = HID boot keyboard）；`SimpleTextIn`/`SimpleTextInEx` 句柄各 2 个（ConSplitter + UsbKbDxe）；`ConIn` 15 字节（USB 键盘路径）。固件日志里 USB 枚举全是 "Device Connect/Disconnect Normally"（442–462 行）。**"灯不亮"是因为 UEFI 的 UsbKbDxe 不发 LED 报告，不代表没枚举。**
- **进不去 Setup 的原因线索：`Timeout` 变量 = 0**（NVRAM 0xbd2980，u16）。日志 499–500 行打印 "Press F2 go to Setup"/"Press F12 go to Boot Menu"，517 行立刻 "[Bds]Booting …"，固件不等。F2 只能落在键盘驱动启动到引导之间的极短窗口。用户 12-03 冷复位后的那次启动进了 Setup（怎么按的待确认）。
- 那一刻 `ConOut`=0、`ErrOut`=0：这是变量 `ConOut`/`ErrOut` 的数据长度为 0（系统表里的 `ConOut` 指针本身非空，12-03 11:49 真机日志 `conout=397af460`），即固件没有登记任何显示控制台——与 §11.11 "显卡不一定在总线上" 是同一件事。
- **Setup 里显示 1.20 的原因**：显示用的字面量没改。Setup 主页的版本栏是 `PlatformSetupDxe.pe` 自己的 HII 串 0x14，运行时由字面量 `L"1.20"`（`@0x34d76`）拼成 "Byosoft 1.20"；它在 LZMA 压缩的 FVMain 里，1.21 构建只改了其中的 DSDT 和公钥。压缩流里另一处 `L"1.20"` 在 `SmbiosMiscDxe.pe @0x78e4`，只被解析成 SMBIOS 的主/次版本号字节，不是 `dmidecode` 显示的 BIOS Version（那个来自 `VersionInfoPeim`）。详见 §11.9。
- 日志里其它非致命报错：`Tcg2Dxe` start failed Unsupported；`[SaveMemoryConfigDxeEntry][80]NvramSHA256 mismatch`；`HwEcCheck … Device Error / HWCommonCommand interface fail / HWECGetShutDownWakeUpCause fail 7`（EC 查询关机/唤醒原因失败，出现两次）；`HwRtcAbnormalWarning`（RTC 电池没装）；`Pangu: Power down skt0 cluster 6/7`。
- W510 上 `/boot/w510/FLASH_TEST.EFI` 现在是取证程序，原文件在 `FLASH_TEST.EFI.orig`；GRUB 项名字还叫 "W510 flasher TEST (read-only)"，名不副实，之后恢复或改名。`\W510_FWLOG.BIN`（8MB）还在 ESP 根目录，可删。

**整片在片读数（12-03 00:24，SFC 只读 dump）**：`images/w510_machine_1.21_sfc_20261203.bin`，sha256 `d3c5c45985cf5a7789236680b74769b35ed3656b28065a8fa031c8a532c74d0a`。
- **公钥是我们的**：A @0x94D72C、B @0xD4D72C 模数都 = `w510_own_pub.pem`（`b06265b8…bda58cbb`，e=65537），两者相同，≠ 华为原 key（`be4d539d…`）。全片只有这两处是我们的模数；引用公钥文件 GUID a2d20ce3 的只有 `UpdateFirmware.pe` 和 `PlatformSetupDxe.pe`，模块内不内嵌模数。
- 华为原模数还出现在 `0x1018 0x2018 0x201018 0x202018`——都在 IMU 分区 0/1 的密钥表里（MCU/BootROM 自己的验签），IMU 区与原片逐字节相同，我们没动也不该动。
- 与刷入的 `w510_1.21_full16M.bin` 比只有 16 个 4K 扇区不同：NVRAM A 的 0xbd3000–0xbd7000（启动会变），以及 0x600000–0x689000 里 12 个扇区（"表"区，和原始 1.20 芯片读数也不同，是固件运行时自己写的数据）。代码区、FVMain、IMU、标记区（0x780000、0x7B0000 全 FF）全部一致。

### 11.9 版本号修正：1.22 镜像与在带升级包（12-03 00:30–00:50）
用户要求修正 Setup 显示 1.20 的问题，并问修好后能否直接用脚本刷入。镜像和升级包已做好并离线验证通过，**尚未部署**（等用户确认，见下）。

**版本串到底在哪**（子智能体逆向；`PlatformSetupDxe` 的两处引用和 `SmbiosMiscDxe` 的解析循环本人对过反汇编）

| 显示位置 | 来源 | 1.21 时 | 1.22 的改法 |
|---|---|---|---|
| Setup 主页“BIOS版本”栏 | `PlatformSetupDxe.pe` 自己的 HII 串 0x14：初始化函数 0x8bcc 调 `UpdateBiosVersionInfo`（0x4e3c），`HiiGetString(0x15)`="Byosoft" + 字面量 `L"1.20"` @0x34d76 拼成 "Byosoft 1.20"（取串 0x4e90、写回 0x4ef0）。同一字面量在 `HWECGetVersion`（0x1bb54）失败时还被写成 EC 版本栏 0x17 的兜底（0x8dd8） | 1.20 | 改成 1.22。副作用：取不到 EC 版本时 EC 栏也显示 1.22 |
| `dmidecode` 的 BIOS Version | `VersionInfoPeim`（FV1，未压缩，FFS 0x8C08E8）建的 Version Info HOB（GUID 0e13a14c-859c-4f22-82bd-180ee14212bf）+0x28 处的 UTF-16 串，`SmbiosMiscDxe.pe:0x51d0` 取用；HOB 没有就返回 NOT_FOUND，不用静态串兜底 | 1.21 | `--pei-strings` 改 0x8C2EC0 |
| SMBIOS SystemBiosMajor/MinorRelease | `SmbiosMiscDxe.pe` 的 `L"1.20"` @0x78e4，被 0x537c 起的循环逐字符解析成数字 | 1.20 | 改成 1.22 |
| OEM 头 +0x58（VersionCheck 和升级程序读） | ASCII | 1.21 | `finalize_image.py` |
| 另两处 UTF-16：0x840B14（FV0 的 SEC/PEI 核心，FFS c536bbfe）、0x8D4DE8（Tcg2Pei） | 未追用途，各模块自带的字面量 | 1.21 | `--pei-strings` |

- `PlatformSetupDxe` 的 `L"1.20"` 全模块只有上述两处引用，都是 `HiiSetString` 的入参，不参与哈希/签名/版本比较/密码。紧随其后的 GUID a2d20ce3 是另一份数据（0x712c 引用，固件更新处理时按 GUID 从 FV 取公钥文件），与版本串无关。

**构建与验证**
- `tools/build_122.py <在片读数16M> <出16M> --version N.NN [--date …] [--skip smbios,setup]`：解压 FVMain → 按“紧挨在前面的上下文”（`L"Byosoft"`、`Sha256UpdateEC`）定位字面量、等长替换 → 按原参数重压（写真实解压长度、修段/FFS 大小和头校验和、尾部补 FF）→ 调 `finalize_image.py --version … --pei-strings` → 自检（解压流的改动必须全落在目标串窗口内、IMU 未动、Bank 哈希、A=B、差异扇区在预期范围）。新旧版本都必须是 `N.NN` 四个字符。
- `tools/verify_image.py <镜像> <底片> --version N.NN`：§5.5 的 5 条 + 公钥、版本串普查、IMU 未动、解包对比（列出哪些模块变了、差在哪）。
- 修了 `finalize_image.py --pei-strings` 的 bug：原来拿前 6 个字节去跟 4 字符的串比，恒失败；这条分支之前没真正跑过。
- 产物（底片 = 12-03 00:24 在片读数）：`images/w510_1.22_full16M.bin`（sha256 `c573f5d8dfdd88d0f44fb699370fcf0f84255f65172e1bf371edec34a5a53ae5`，Bank 哈希 `72b2d8092ad3f2e3a204d01aee59fc64cc31f2b78fbcd41359fb8bef50e92e0e`）；`images/update/Firmware_1.22.bin`（0x1030200，sha256 `cb8fdd08d58718dae938f848e64268d8605ea7261faa5141c90a00a9b179d96d`，已用公钥独立回验）。
- 验证结果：130 个模块里只有 `PlatformSetupDxe.pe`（0x34d7c）和 `SmbiosMiscDxe.pe`（0x78ea）各差 1 字节（`'0'`→`'2'`）；全片 UTF-16/ASCII 版本串只剩 1.22（压缩流 2 处、未压缩 3 处、OEM 头 1 处）。与在片读数不同的扇区：A/B 各自的 0x840000、0x8C2000、0x8D4000、0x94D000–0xAB9000、OEM 头页，外加 B 的 NVRAM 0xFD3000–0xFD6000（在片时只有 A 的 NVRAM 被固件更新，finalize 把 A 的内容镜像过去）。IMU、A 的 NVRAM/DMI 未动。

**在带刷入（升级程序的行为已逆向补全，写在 §5.6；仍未真机测试）**
- 预计擦写 36 个 64KB 块（约 2.3MB）：A 的 0x840000、0x8C0000、0x8D0000、0x940000、0x9F0000–0xAB0000（13 块）、0xBF0000；B 同位置 +0x400000。IMU 区没有差异块。第一个被擦写的是 0x840000。
- 步骤：`tools/w510-update.sh images/update/Firmware_1.22.bin --reboot`（或去掉 `--reboot`，确认后手动重启）→ 机器自己重启 1–2 次 → 系统里看 `sudo cat /boot/efi/Huawei/UpdateResult.txt` 和 `cat /sys/class/dmi/id/bios_version`（应为 1.22）→ 进 Setup 看主页是否 “Byosoft 1.22”。
- 部署前：编程器/飞线在手边（纪律第 1 条）；升级期间不断电、不按键。ESP 当前 1.1G 可用，`\Huawei\` 目录还不存在，没有残留的标志。
- `UpdateFirmware` 的结果码：验签失败 7、读在片失败 2、PlatformCheck 失败 10、VersionCheck 失败 11、写片失败 13、EC 失败 14；成功码未确认（表在 .bss）。所有路径最后都删 flag + 镜像并冷复位，不会无限重启。

**`Timeout`=0 怎么改**：变量是 u16、属性 NV|BS|RT、值 0（`nvram_dump.py --name Timeout --data`）。但系统内核命令行带 `efi=novamap,noruntime`，efivarfs 是空的，`efibootmgr` 报 “ESP fallback loader is active”——**在 Linux 里改不了 EFI 变量**。只能在引导阶段用一个 EFI 程序 `SetVariable`（复用 `efi/build_efi.sh` 和 `w510-fwlog.sh` 的部署方式），或者进 Setup 改。→ 已用 `efi/settimeout.c` 做了，结果见下。

**执行结果（12-03 00:46–00:53，用户确认后执行）**
- **在带升级成功**：`tools/w510-update.sh images/update/Firmware_1.22.bin`（先放文件核对，再手动重启）。00:46:16 重启，机器自己完成升级并回到系统；固件删掉了 `\Huawei\Firmware.bin` 和 `updateflag.txt`，**没有留下 `UpdateResult.txt`**（逆向说成功路径也会写，实际没写；成功与否以版本号为准）。
- **整片读回核对**（`images/w510_machine_1.22_sfc_20261203.bin`，sha256 `87bd6ac3fd8738667bd93b38985e42c9462216c8c1aadc314575dbcfc81c1e73`，刷后从 Linux 用 `sfc_dump.py` 读，19 秒）：与升级包里的 16MB 只差 2977 个字节，全在 NVRAM A 的 0xBD6000–0xBD8000（升级后启动的正常变量变化，说明 NVRAM 确实按 Reserved 区保留了在片内容）。IMU、数据区、标记区与刷之前逐字节相同；Bank A 和 Bank B 的代码都已是 1.22（升级程序连 B 一起写了，所以没走 RecoveryBIOS 同步）；OEM 头 +0xC9 现为 0（A/B）；DMI 未动。
- 用户在 Setup 里看到：主页 “BIOS版本 Byosoft 1.22”，“EC版本 1.20”。EC 是 ITE8320，固件独立、不在 BIOS 片内，自签包不带 EC 段，所以不变；这也说明 `HWECGetVersion` 在 Setup 里是成功的（失败的话兜底文字会显示 1.22）。
- **`Timeout` 已改为 5**：`efi/settimeout.c` → `settimeout.efi`（sha256 `33d03ec19b9d8a9241d2616ae738e0fb66f3f758043438ea3b839c76922b7ba5`，8704 字节；QEMU+AAVMF 冒烟通过）。部署：`W510_APP=efi/settimeout.efi tools/w510-fwlog.sh --reboot`。结果文件 `\W510_SETVAR.TXT`：`before=0 (status 0, 2 bytes) / set to 5: status 0 / read back: 5`。之后从 Linux 读回 NVRAM（0xBD0000 起 0x30000）：旧条目 0xBD2980 已标删除，新条目 0xBD7DD8 值 `05 00`，且经过一次启动没被改回。整个重启周期 88 秒。**待用户确认：下次启动时 F2 提示是否停留约 5 秒、按 F2 能否进 Setup、GRUB 菜单方向键是否有反应。**
- 要改回：`efi/build_efi.sh` 加 `EXTRA_CFLAGS=-DTIMEOUT=0` 重新编译，再部署一次。
- 真机上的残留（待用户确认后清理）：ESP 根目录 `\W510_FWLOG.BIN`（8.4MB）、`\W510_SETVAR.TXT`；`/boot/w510/FLASH_TEST.EFI` 现在是 settimeout.efi（原件在 `.orig`）；W510 的 `/tmp/w510_122_readback.bin`、`/tmp/w510_nvram.bin`；`~/` 下 5 个误落源码文件。

### 11.10 固件界面结构、能加什么、模拟验证的边界（12-03 01:00 查证，未动手改）
用户问：现有 BIOS 能加什么功能、Setup 页面太丑能否美化、能否用 QEMU 模拟验证。

**Setup 是怎么画出来的**
- 标准 edk2 HII 表单浏览器（Byosoft 改的）：`ByoUiApp`（入口）+ `SetupBrowser`（表单逻辑）+ `DisplayEngine`（画框和文字）+ `GraphicsConsoleDxe`（把字符画到 GOP 上）+ `UnicodeFontDxe`（中文字形）+ `ConSplitterDxe`/`Arm64Gop`；另有 `SetupMouse`（固件本来就支持鼠标）。**是文字界面**，不是图形界面。语言包：en-US / fr-FR / zh-Hans（`PlatformSetupDxe` 14 个字符串包共 16KB、3 个表单包共 3KB）。
- 模块里没有标准的 HII 图片包；图片是 4 个独立的 RAW 文件（BMP），已转成 PNG 存在 `images/fw_graphics/`：
  | FFS 文件 | 图 | 尺寸 |
  |---|---|---|
  | RAW_7bb28b99.raw | 开机 HUAWEI logo（白字黑底） | 388×388 24bpp，451686 字节 |
  | RAW_7bb18b92.raw | 升级时的大温度计图标 | 360×360 24bpp，388856 字节 |
  | RAW_03122c8a.raw | “BIOS 升级中，请勿断电电源”横幅 | 336×35 8bpp，12838 字节 |
  | RAW_c76552f1.raw | "Ensure that the computer stays connected to an AC power supply…" | 600×100 1bpp，7662 字节 |
  另两个 RAW 是 ACPI 表（`IORT` HIP08 1424 字节、`SSDT` HIP07 58730 字节），`RAW_fc510ee7.raw` 是 16 字节的 GUID 数据。
- 隐藏的 Setup 选项见 §6 的表（语言、防回滚、显示输出、声卡、板载优先等 6 项是 `SUPPRESS_IF TRUE`）。Setup 里本来就有"固件升级"动作（ACTION 8199，触发 `\Huawei\Firmware.bin` 流程）。
- DXE FV 是满的（`len=0xaded00`，最后一个文件正好结束在末尾），**加新模块要先做一个重排 FV 的工具**；外层压缩后的 FVMain 还有约 750KB 余量。

**能做什么（按风险从低到高）**
1. 低：把隐藏选项放出来（IFR 里 `SUPPRESS_IF TRUE`→`FALSE`，§5.2）；换开机 logo 和升级画面（同格式 BMP，不超过原文件大小可原位替换）；改提示文字（等长或变短可原位改，变长要重建字符串包）。
2. 中：文字界面换配色（`DisplayEngine.pe` 的边框/标题/帮助栏属性常量 + `GraphicsConsoleDxe.pe` 的 16 色 RGB 表），需要先逆向定位；加 UEFI Shell 入口（不用改固件，GRUB 菜单 chainload 即可）。
3. 中高：写一个自己的图形界面 EFI 程序（GOP + 鼠标 + 键盘），只管常用设置，读写 `OemConfig`/全局变量；可以先挂在 GRUB 菜单里，**不动固件就能在真机上跑**；要做成按 F2 进的默认界面才需要换掉 `ByoUiApp`。带回调的选项（固件升级动作、密码、安全启动开关）不能简单写变量字节，仍交给原 Setup。
4. 高：加 `OhciDxe` 让两个 USB2 口能用键盘（要先扩 FV，且需要平台 glue）；串口控制台进 Setup（§9.2，要飞线）；ACPI/DSDT 层的功能（CPPC `_CPC`、温度/风扇、传感器、开放 cluster 6/7）。

**QEMU 能验证什么、不能验证什么**
- **整机模拟不行**：本机 `qemu-system-aarch64 -M help` 没有任何海思机型，上游也没有 Hi1620S/鲲鹏 920 的机型；固件的 SEC/PEI 直接依赖 SoC 的地址映射、GIC、串口、SFC。
- 能验证：我们自己写的 EFI 程序（`efi/build_efi.sh` + AAVMF，`fwlog`、`settimeout` 都是先冒烟再上真机）；图形界面程序的全部逻辑和大部分画面（`virt` 机型的 GOP，分辨率和字形细节要上真机确认）；升级包签名与镜像结构（离线脚本）。
- 只能上真机：Setup 本体改动的效果（颜色、字体、文案、隐藏项）、USB/键盘/EC/SFC 这些硬件相关的东西。刷写来回约 2 分钟（在带升级 + 读回核对），失败靠编程器。

### 11.11 华硕风格图形设置界面（12-03 01:00–12:10：原型完成，QEMU 全流程通过；真机 11:49 第一次出画面，见本节末尾的"真机实测"）
用户的要求：做成华硕/微星那样的图形界面；偏向华硕风格、包含全部设置项、分辨率自适应、默认全中文。

**是什么**
- 独立的 EFI 程序 `gui/w510ui.efi`（约 1.07MB），**不刷固件、不改 NVRAM 里的启动项**，先借 GRUB 一次性启动项运行。深色底 + 青蓝强调色、圆角面板、中文（Noto Sans CJK 子集，841KB / 4275 字）。按 1920×1080 设计坐标画，按分辨率自适应（QEMU 里 1080p、4K 都验证过）。
- 两个页签：**EZ 模式**（系统信息、启动顺序、启动等待时间）和**高级模式**（左栏分类 安全 / 启动 / 高级 / 电源 / 系统，右侧是这一类的全部设置项，共 18 项）。鼠标可点；没有鼠标时方向键挪指针、回车点击。F7 切页签、F10 保存并重启、F12 截图、Esc 退出（都要确认框）。

**目录 `gui/`**
| 文件 | 作用 |
|---|---|
| `build.sh [--selftest] [--debug] [--emu]` | 交叉编译出 `w510ui.efi`。`--selftest`：启动 2.5 秒后自动截两张图（EZ 页、高级页；高于 1080p 的缩成 1080p 存）、写 `\W510UI_LOG.TXT`、冷复位，**不写任何变量**。`--debug`：日志同时打到串口。`--emu`：给 QEMU 用，没有真实 `OemConfig` 变量时用参考副本 |
| `qemu_test.sh [宽x高]` | QEMU + AAVMF 跑自测版，出 `build/qemu/shot0.png`（EZ 页）、`shot1.png`（高级页）、日志 |
| `qemu_click.sh` | 交互测试（键盘驱动，约 2 分钟一轮）：切页签、改等待时间、调启动顺序、高级模式切分类、改设置、风险确认框先取消后确认、恢复出厂设置、退出确认、冷复位。产物 `build/click/shot0..9.png`、`serial.log` |
| `gen_settings.py` | **从固件真实表单生成设置表** `build/settings_data.c`：解析 `fw121_live/mods/PlatformSetupDxe.pe` 主画面表单（表单集 af5b0619-…），取偏移、选项文字和取值、默认值、标志、按标志隐藏的条件。分类、说明、风险提示手写在同文件的 `ANN`；表单和标注对不上就报错停下。同时生成 `build/oemconfig_ref.c`（真机读数的副本，只给模拟环境） |
| `mkassets.py` | 字体子集化 → `build/font_data.c`（要收 `build/settings_data.c` 的汉字，所以必须先跑 gen_settings；build.sh 已保证） |
| `data/oemconfig_live.bin` | 真机当前有效的 `OemConfig`（0x3FF 字节，12-03 00:54 读数提取） |
| `edk2_ref/` | edk2-stable201903 的头文件（IFR、HII、GOP、SMBIOS 等），写协议结构时对照用，别凭记忆 |
| `src/` | `gfx`（画布、圆角、裁剪、脏区送显、BMP）、`font`（stb_truetype + 字形缓存）、`input`（SimplePointer + SimpleTextInEx，回车=点击）、`ui`（立即模式控件、对话框）、`info`（SMBIOS、Timeout、BootOrder）、`oem`（OemConfig 读写）、`ec`（开盖检测的 EC 同步）、`settings.h`（设置表结构）、`app.c`（页面和主循环） |
| `w510-ui-fetch.sh` | 真机跑完后取回 ESP 根目录的截图和日志到 `gui/real/`（只读） |

**设置怎么生效**
- 全部 OEM 设置都在 NVRAM 变量 `OemConfig`（GUID `42927b59-58fc-41be-8f59-d17c021a7013`，0x3FF 字节，属性 7，一个设置占一个字节）。界面整块读入，改动先落在内存并立刻显示"正在写入"，一帧送显之后整块 `SetVariable` 一次（恢复出厂 7 项也只写 1 次），写完丢掉期间积压的按键。失败时内存回到 NVRAM 里的内容并提示。
- 依据：固件自己（`BdsDxe.pe:0x12d0`）每次启动就把整块 0x3FF、属性 7 直接写回；各模块都是现读变量，没有校验和、魔数（子智能体逆向；与 `ifr_dump.py`、真机读数一致）。原 Setup 的保存走 HII 浏览器 → RouteConfig，最后也是同样的 SetVariable。
- **有风险的取值先弹确认框**：安全启动→打开、USB 端口→关闭、HDD 设备→关闭、板载网卡→关闭、仅内置硬盘启动→打开、防回滚→打开、显示输出→改动。确认框文字在 `gen_settings.py` 的 `ANN`。
- "原界面按标志隐藏"的项，在对应状态下显示为只读并注明"当前状态下不适用"（依据直接来自表单里的 SUPPRESS_IF 条件）：安全芯片（`0x39f==0` 时）、BIOS 防止回滚（`0x3ae==0` 时，**本机就是不适用**）、仅内置硬盘启动（`0x39c!=2` 时）、显示输出（`0x3a4!=0` 时；本机恒隐藏项）。
- **恢复出厂设置** = 把适用的项改回表单默认值（对应原 Setup 的 8194：只装默认值，不动 Boot####）。确认框逐项列出。注意本机现值和默认值不同的有 4 项：安全启动、安全芯片、开盖检测（现值关、默认开）、板载优先（现值关、默认开）——恢复默认会把安全启动打开，现有系统可能起不来，确认框里看清楚再点。

**18 个设置项**（偏移 / 名称 / 选项 / 默认 / 真机现值；"隐"= 原界面恒隐藏）
安全：`0x39e` 安全启动 打开=1/关闭=0 / 默认 1 / 现 0；`0x3a0` 安全芯片 1/0 / 1 / 0；`0x3a1` 开盖检测 1/0 / 1 / 0（需重启、有回调）；`0x3a2` 开盖检测状态 正常=0/被侵入=1（只读）；`0x3a3` BIOS 防止回滚 0/1 / 1 / 1（本机不适用）。
启动：`0x39d` 仅内置硬盘启动 1/0 / 0 / 0；`0x3a6` USB 端口 0/1 / 1 / 1；`0x3a7` HDD 设备 0/1 / 1 / 1；`0x3a8` PXE 设备 0/1 / 0 / 0；`0x3b4` 板载网卡 关闭=1/打开=0 / 0 / 0；`0x3b3` 仅支持 USB 键盘/鼠标/光驱 1/0 / 0 / 1；`0x3ab` 网络唤醒 0/1 / 0 / 0；`0x3b5` 板载优先 打开=0/关闭=1 / 0 / 1（隐，需重启）。
高级：`0x3a5` 显示输出 集显=0/独显=1/双显=2 / 1 / 1（隐）；`0x3a9` 声卡 0/1 / 1 / 1（隐）；`0x3aa` BIOS 升级配置保持不变 0/1 / 1 / 1。
电源：`0xb7` 电源上电策略 开机=2/上次状态=1/关机=0 / 0 / 0。系统：`0x399` 语言 英文=0/简体中文=1 / 1 / 1（隐，需重启）。
不进表的内部状态字节：`0x39c`(=2)、`0x39f`(=1)、`0x3af`(=1)、`0x3b0`、`0x3b2`，整块写回时原样保留。

**开盖检测的回调**（`PlatformSetupDxe.pe:0x9f88`，本人逐条核对过反汇编）：先让 `0x3a1` 的新值生效；关闭时发 EC 命令 0x44（写 `0x94190044`=1），再对 `0x94110004`、`0x94110000` 的 bit0 做读-改-写握手，状态字节 `0x3a2` 清 0；然后无论开关都发命令 0x18（写 `0x94190018`=1）并清 `0x94100004` bit21；打开且读到 `0x94100050` bit21 为 1 则 `0x3a2`=1。实现在 `src/ec.c`，延时比原程序长（原参数 10/5/1000，换算是参数×100 个计数器节拍）；模拟环境里跳过。

**逆向更正与补充**（子智能体查，关键处本人核对）
- RouteConfig 末尾调用的 `0xa384` **不是"重写 OemConfig"，是"清除开盖状态"**（之前记错）。
- 隐藏标志字节：`0x3b1` = 一次性 Setup 锁（非 0 时界面变灰；`BdsDxe` 每次启动清 0）；`0x3a4` = 显示输出相关能力标志；`0x3ae` = 防回滚能力标志（`BootManagerMenuApp` 读它）；`0x39f` = 安全芯片相关标志；`0x3b0` 被 `Tcg2Dxe` 判 `==1`（疑 TPM 存在）。`0x39c`、`0x3b2` 含义未定。
- 动作项处理函数：8194 恢复出厂 = 只把 HII 默认值装进浏览器内存（保存时才落盘，不动 Boot####，不重启）；8196 开盖状态清除 `0xa0a8`；8197 安全信息清除 `0x2910` = 确认后写变量 `Tcg2PhysicalPresence`（byte0=5）；密码三项走 `SysPassword` 协议 `55d662ce-2ec6-4451-a305-ba06b50786c5`；8199 固件升级 `0x2d7c` = 先保存再进 FileExplorer，处理函数 `0x6a84`。
- UEFI 运行时服务表偏移：`GetVariable` +0x48、`SetVariable` +0x58、`ResetSystem` +0x68（我之前记错过；代码用的是 gnu-efi 结构体，不受影响）。
- 这套固件的表单是老式编码：字符串编号是 u16、VARSTORE = Id u16 / GUID / 属性 u32 / 大小 u16 / ASCII 名；带作用域的表达式操作码（`EQ_ID_VAL` 0x86）里面的 `NOT` 属于同一个表达式。`gen_settings.py` 的遍历照此实现。

**QEMU 的边界**
- AAVMF 没有 USB 鼠标驱动：USB 鼠标能枚举（0627:0001，类 03/01/02），但不产生 SimplePointer。**鼠标只能在真机验证**；交互测试靠键盘。
- AAVMF 的 GOP 是 BltOnly（帧缓冲地址 0），程序走 Blt 回退；真机的直写帧缓冲路径（按 PixelsPerScanLine 做行距、BGRX/RGBX）只能上真机验证。

**交互测试抓到并已修掉的问题**（教训）：对话框的"待返回按钮号"是静态变量、初值 0 被当成"点了重启"→ 点"退出"直接冷复位；点中按钮后下一帧没有鼠标边沿、不重画，结果没人取；USB 键盘的回车没有扫描码只报字符 13；回车合成的点击"松开沿"被轮询吞掉；`ui_modal` 的对话框越高按钮越靠下，测试坐标要从截图里量。

**下一步**
1. **上真机（需要重启一次，先征得用户同意）**：`cd gui && ./build.sh --selftest && cp w510ui.efi w510ui-selftest.efi`，然后 `W510_APP=gui/w510ui-selftest.efi tools/w510-fwlog.sh --reboot`。这一版只截屏、写日志、冷复位，不写任何变量；回来后 `gui/w510-ui-fetch.sh` 取 `\W510UI_SHOT0.BMP`、`\W510UI_SHOT1.BMP`、`\W510UI_LOG.TXT`，看 GOP 模式/行距/像素格式、有没有鼠标、绘制耗时、`OemConfig` 是否读到（应出现 `OemConfig: live, attrs 7`）。画面和日志没问题再上可交互版（`gui/w510ui.efi`，不带 `--selftest`/`--emu`）。
2. 没做：固件升级入口（可复用 §5.6 的在带升级流程）、三种密码、TPM 清除、开盖状态清除、CPU 温度（要走 `PlatformSetupDxe` 内部读 EC 的函数）、英文界面、时间/日期设置。
3. F2 集成已经做好并在 QEMU 验证（做法和真机步骤见本节末尾的"F2 集成"）；在真机上执行之前先问用户。
**F2 集成：让开机按 F2 直接进本界面**（12-03 03:00–03:40；QEMU 五遍验证通过，尚未上真机）
- **做法**：不动 `Boot0004`（原 Setup）。新建一个隐藏的应用类启动项 `Boot####`（属性 0x109，描述"W510 设置界面"，设备路径 = ESP 所在卷的设备路径 + `File(\EFI\w510\W510UI.EFI)`），只把 `Key0001`（F2）的指向和校验值改掉。校验值 = 该启动项整块数据的 CRC-32（已用真机数据核实 F2、F12 两个热键都符合），程序按**回读到的数据**用 `gBS->CalculateCrc32` 算。顺序：建启动项 → 回读算校验 → 备份 `Key0001`（4 字节属性 + 原始内容，存 `\EFI\w510\Key0001.orig`）并回读核对 → 最后才改 `Key0001`。前面任何一步失败，F2 都不变。代码在 `src/f2entry.c`。
- **界面**：高级模式底栏多了两个按钮。**"F2 设置"**：在本界面和原 Setup 之间切换；**"原 Setup 界面"**：拿 `Boot0004` 自己的设备路径 `LoadImage` + `StartImage` 启动固件里的 ByoUiApp，它返回后冷复位——密码、固件升级这些没重做的功能都还能用。
- **真机固件每次启动会怎样**（`BdsDxe.pe:0x19418` 的 `EfiBootManagerAddKeyOptionVariable`；`0x19698`–`0x196f8`、`0x1e6a0`–`0x1e6e0`、`0x19614`–`0x19660` 三段本人核对过反汇编）：每次启动都执行 F2、F12 的登记，但只在"找不到键定义相同的热键变量"时才写——比较的只有 KeyData 和键码，**不比较指向的启动项和校验值**。另外校验值和所指向启动项数据不符的热键会被丢弃、重新登记。所以：键定义不变 + 校验值正确 → 改动一直保持；万一我们建的启动项坏了 → F2 自动回到原 Setup，不会进不了设置。NVRAM 里 Key0000/Key0001/Boot0004 各只有一条记录，和"平时不重写"一致。
- **纠错**：ByoUiApp 的 FFS GUID 是 `d0c9c04a-e796-4c48-9d52-9e0ced394f4b`（`fw121_live/modmap.json`；之前摘要把小端字节当大端读成了"4ac0c9d0-…"）。
- **真机上的步骤**（都要先征得同意）：`gui/w510-ui-install.sh` 把 `gui/w510ui.efi` 拷到 ESP 的 `\EFI\w510\W510UI.EFI`（只拷文件，两端核对 sha256）→ `W510_APP=efi/w510launch.efi tools/w510-fwlog.sh --reboot` 经引导器启动一次本界面（直接经 GRUB 启动不了，见本节末尾的"真机实测"） → 高级模式点"F2 设置" →"改为本界面"。恢复：同一个按钮 →"改回原 Setup"。前提是 `Timeout` ≥ 1（现在是 5）。
- **测试**：`gui/qemu_f2.sh`，五遍连跑约 75 秒：原装状态下按 F2 的基线 → 安装 → 按下 F2 固件启动 `\EFI\w510\W510UI.EFI` → 恢复 → 再按 F2 和基线一致。测试固件里原 Setup 是 Boot0001，所以测试构建带 `-DF2_ORIGINAL_SETUP_BOOT=1`（真机默认 4）。
- **测试固件（edk2 2025.11）的变量规则**（对照实验实测）：全局变量 GUID 下不许建规范之外的名字；`Key####` 必须是 10+4n 字节；`Boot####` 的内容必须像样的启动项；覆盖已有变量时属性必须一致。真机固件（2019 版）是否同样严格不知道，以真机日志为准。
- **这一轮测试抓到并修掉的问题**：`EFI_KEY_OPTION` 结构体被编译器补了 2 字节尾填充，写出去成了 16 字节；设备路径把文件节点接在了卷自带的结束节点之后、末尾的结束节点还漏写了长度；找空闲启动项编号的循环写错；判断"是不是我们的启动项"时区间算错（"原 Setup"的解析同理）。
- **教训**：`gui/` 不在 git 里，我删代码时范围划大过一次，三个函数只能凭记忆重写。现在每次大改后往 `gui_backup/` 打一份源码包；**建议把 `gui/` 纳入版本控制（等用户点头再提交）**。

**真机实测（12-03 10:25–12:10）—— 11:49 第一次出了画面**

- **上真机的做法变了：先过一个零重定位的引导器。** 图形程序带 101 项基址重定位，经 GRUB 的 `chainloader` 启动不了（三次尝试连诊断版的第一行日志都没写出来，机器没重启、直接回菜单）；而之前经这条路跑成功的程序（`fwlog`、`settimeout`、`flash`）重定位目录全是空的。所以用 `efi/w510launch.c`（`efi/build_efi.sh w510launch`，约 26KB，零重定位）：`gui/w510-ui-install.sh gui/w510ui.efi` → `W510_APP=efi/w510launch.efi tools/w510-fwlog.sh --reboot`。引导器按启动项的方式 `LoadImage(设备路径)` 加载 ESP 上的 `\EFI\w510\W510UI.EFI`，检查固件有没有做重定位（**真机实测：做了**），没做才自己摊开、自己重定位、直接调用入口；每步写 ESP 根目录的 `\W510_LAUNCH.TXT`。**部署任何 EFI 程序到 GRUB 之前先看构建输出里的"重定位项: N"**，N 不为 0 的经 GRUB 启动不了。
- **显卡不一定在总线上。** 当天 10:25、10:54、11:12 三次热重启后，经 GRUB 启动的程序里 `LocateProtocol(GOP)` 返回 `EFI_NOT_FOUND`，取证数据里也没有显卡 01:00.0；用户 11:44 冷启动（系统日志 `poweroff.target`）之后，11:49 的热重启就有显卡了。固件串口日志里那几次有 4 条 `all_pwrseq_done err!`。逆向结论（子智能体查，本人核对了反汇编）：固件启动 GRUB 之前本来就会 `ConnectAll`（`BdsDxe.pe:0x46b4`，对所有句柄递归 `ConnectController`，由启动函数 `0x1074c` 调用）；`IoInitDxe.pe:0x5294` 读 SoC 寄存器 `0x201120050`，`bit27` 为 0 就跳过 x16 插槽的链路初始化，显卡整次开机都不在总线上，引导阶段的程序补不了。bit27 的确切含义、什么操作会让它再变 0，都不知道；固件自带的 Setup 同样受影响。图形程序找不到 GOP 时走 `gui/src/display.c`：把总线上的 PCI 设备、bit27、再连一遍的结果记进日志；正式版没有显示时在固件控制台打一行英文、5 秒后冷复位（别停在 GRUB 菜单里）。
- **11:49 那次的真机数据**（`gui/real/`）：GOP 默认 800×600、`PixelFormat=1`（BGRX）、`PixelsPerScanLine=832`（按 64 像素对齐）、显存 `0x80000000000`、大小 `0x1e7800`，模式表 11 个（含 1920×1080，序号 7）；直接写显存 46 帧正常，**用户确认显示器上画面正确、没有变色花屏**；`OemConfig: live, attrs 7`；SMBIOS 3.2（Byosoft 1.22 05/21/2020，Kunpeng920 3211K，24 核/24 线程，32800 MB）；USB 接口 14 个，逐个 `ConnectController` 都返回 `EFI_NOT_FOUND`（没有对应驱动，无害）；内存一次分配 256MB 正常；固件按设备路径 `LoadImage` 时做了重定位。
- **截图暴露并已修的问题**：底栏"原 Setup 界面""F2 设置"写死的是 1920 宽度下的位置，在 800×600（设计宽度 1440）下和右对齐的按钮重叠 → 改成从右往左相对排，热键提示放得下才画；EZ 页启动项名字太长压到按钮 → `ui_text_clip` 截断加省略号（系统信息的值同理）；启动时 `gfx_set_mode(1920,1080)` 切到不超过 1920×1080 的最大模式（`EXTRA_DEFS="-DGFX_KEEP_MODE"` 可关掉，配合 QEMU `xres=1024,yres=768` 看小屏排版）。QEMU 的 1024×768 下排版验证过。
- **还没在真机上验证的**：鼠标、键盘、真实写设置（`OemConfig`/`BootOrder`/`Timeout`）、开盖检测的 EC 同步、F2 启用、切到 1920×1080。
- **踩到的坑**：固件往释放的内存里填 0xAF（引导器里卷句柄要先存下来再 `FreePool`，否则读到 `afaf…`）；GRUB 每次开机显示 8 秒菜单，用户在菜单里按了键会选到别的项（有一次引导器因此没运行，一次性启动项照样被消耗）；诊断版带 `--debug` 会把日志文字打到屏幕上盖住界面，上真机的交互版不要带它；QEMU 有三个盲区——没有线性帧缓冲、没有 USB 设备、GOP 永远存在（"没有 GOP"那条路要靠 `EXTRA_DEFS="-DGOP_MISSING_TEST"` 装作没有来测）。

### 11.12 把图形设置界面做进固件（12-03 12:10–14:15：1.23 已在带刷入，开机按 F2 已切到新界面）

**用户选的是"真烧进固件"（B 方案）。** 分两步：先只把图形程序作为文件加进固件、不改任何行为；确认固件能加载它之后，再把 F2 指过去（只改变量）。第二步没做。

**镜像（`tools/build_123.py`，在 1.22 在片读回的基础上）**
- 解压 FVMain（FFS `9e21fd93` @0x94DFC0，LZMA_ALONE）→ 解压流 = [type 0x19 段 0x7c 字节][type 0x17 固件区映像段，内容是内层 FV @解压流 0x80]。内层 FV 原来是满的（131 个 FFS 文件，最后一个顶到 0xADED00），所以**加长**：追加 FFS 文件（type 0x09 应用程序 = PE32 段 + UI 段 `W510Ui`，GUID `9049f6cc-e001-4297-be1b-2d4bb03a905d`，State 0xF8、属性 0、文件校验 0xAA、头校验按 24 字节头算）@0xADED00，填 0xFF 到 0x40 的整数倍；改 FvLength（0xADED00→0xBF0140）、块表块数（178100→195589，块长 0x40）、头校验（头内 16 位字求和为 0）；改 0x17 段大小；按原参数重压（LZMA1 preset 9 dict 16MB lc3 lp0 pb2，头里写真实解压长度）。压缩流 1485464→2147868 字节，FFS 末尾 0xAB8A88→0xB5A60C，**离上限 0xB70000 只剩 88564 字节**（图形程序再长大就塞不下）。
- 版本 1.22→1.23（两处 UTF-16，同 build_122.py）；构建日期时间：PEI 里 0x8C2EAB `May 21 2020`→`Dec 03 2026`、0x8C2EB7 `09:21:59`→`12:38:13`（SMBIOS 发布日期和开机日志 "built at" 都是 VersionInfoPeim 运行时从它们换算的，整片再没有别的日期串；0xBFF051 的 `Type1_UUID=2020…` 是 UUID 不是日期）。然后 finalize_image.py。
- `verify_image.py` 加了 `--extra-mod W510Ui.pe`（不加时行为不变）。验证：脚本自检 + verify_image 全过 + 第三方解析器（RE 工具的 UEFI 固件解析，子智能体跑的）逐条一致。升级包 `images/build_123/Firmware_1.23.bin`（sha256 `41b7c02e…`）。
- **刷入结果**：12:42 触发，约 20 分钟后回到系统（关机慢 + 固件自己重启几次）。在片读回 `images/w510_machine_1.23_sfc_20261203.bin`（sha256 `5b673003…`），与升级包只差 7 个 NVRAM 扇区。OEM 头两份都是 1.23 / 2026.12.03，开机日志 `built at 12/03/2026  12:38`，dmidecode 1.23 / 12/03/2026。**以后出镜像以这份读回为底，版本要大于 1.23。** 刷前完整备份 `images/w510_machine_1.22_sfc_before_123.bin`。

**没解决的问题：固件运行时按 GUID 找不到这个文件**
- 引导器 `LoadImage` 一个 `FvFile(9049f6cc…)` 设备路径，返回 `EFI_NOT_FOUND`，于是退回加载 ESP 上的副本（13:08 那次界面就是这么出来的）。同一台机器上 `FvFile(d0c9c04a…)`（ByoUiApp，和我们的文件在同一个内层 FV 里）是能加载的。
- 已排除：文件不在片上（读回核对过、第三方解析器抽出来哈希一致）；固件不接受加长的 FV（开机日志里 FV HOB 是 0x3EFDC080–0x3FBCC1BF = 0xBF0140，刷前是 0x3F0EE080–0x3FBCCD7F = 0xADED00）；设备路径节点写法（和 ByoUiApp 的一样：`04 06 14 00` + GUID 小端 + `7F FF 04 00`）。
- 下一步：引导器加了 `fv_diag()`——枚举每个 FV2 协议实例的文件（GetNextFile）、看枚举到哪停、ReadFile(ByoUiApp)/ReadFile(W510Ui) 的返回（EFI_FIRMWARE_VOLUME2_PROTOCOL 的成员顺序以 `gui/edk2_ref/FirmwareVolume2.h` 为准：GetVolumeAttributes/SetVolumeAttributes/ReadFile/ReadSection/WriteFile/GetNextFile/KeySize/ParentHandle/GetInfo/SetInfo——凭记忆写的会多出 GetFileName 之类，是错的）。QEMU 里验证过能枚举，真机还没跑。
- 引导器现在的顺序：先 FvFile，找不到再 ESP 的 `\EFI\w510\W510UI.EFI`，再不行自己摊开加重定位。默认不往屏幕打日志（`EXTRA_CFLAGS=-DLAUNCH_VERBOSE` 才打）。

**Setup 页面的"构建时间"**：子智能体逆向的结论——原生 Setup 主页没有构建日期这一项，只有 BIOS 版本（PlatformSetupDxe 的 `L"1.23"`）；"构建日期"是**新界面** EZ 页的格子，读 SMBIOS Type 0，刷 1.23 后应显示 12/03/2026。用户说"版本 1.23 但构建时间还是旧的"时看到的具体是哪一行，没对上，待用户给出原文（可能是 Setup 里的系统日期时间——这台机器的 RTC 在固件阶段读出来是 2020-01-01）。

**显卡驱动卡住一次**：12:10 那次交互版把显示切到 1920×1080 后冷复位，随后那次 Ubuntu 开机 7 分钟后 amdgpu `ring gfx timeout`、复位卡死（前四次开机零报错）。当时机器上在跑用显卡的程序，因果没定。要盯：用了界面之后系统里 amdgpu 是否再卡；确认有关就去掉 `gfx_set_mode` 重做一版。

**残留**：W510 的 `/tmp/w510_rb_before123.bin`（root，16MB，刷前读回的临时文件，已拷回本地，可删）；ESP 上 `\EFI\w510\W510UI.EFI` 现在是带 10 分钟无操作重启的交互版；`/boot/w510/FLASH_TEST.EFI` 是引导器。

**续（12-03 13:30–14:15）：问题查清，F2 已切换，用户确认"可以了"**
- **固件运行时找不到文件的原因**：这台固件的 `LoadImage` 要先指明是哪个固件区。原 Setup 的启动项 Boot0004（1.23 之后固件重新编过号，现在是 **Boot0002**；BootManagerMenuApp 是 Boot0000）的设备路径是 `[HW_MEMMAP(内层固件区的内存范围)][FvFile(GUID)][End]`，光给 `FvFile(GUID)` 返回 `EFI_NOT_FOUND`。按 GUID 的 `Fv->ReadFile` 不用指明固件区，所以诊断里"读得到"而"加载不到"。设备路径前面带上固件区句柄自己的设备路径（`HandleProtocol(fv, DevicePath)`，就是那个 01/03 长 24 的节点）之后，`LoadImage` 成功、重定位正常（引导器日志 `launcher: LoadImage(FV path + FvFile) -> 0`）。
- **F2 切换**：`gui/src/f2entry.c` 加了 `F2_TARGET_FV` 构建开关（目标 = 固件里的 FFS 文件；认 ESP 的标记文件换成 grubaa64.efi；`is_ours` 看 FvFile 节点里的 GUID）。一次性程序 `EXTRA_DEFS=-DF2_TARGET_FV ./build.sh --f2setup` → `gui/w510ui-f2setup-fv.efi`，经引导器从 ESP 启动（引导器在非 DISCOVERY 构建里对固件区那份只验证加载、不启动，接着加载 ESP 上的文件）。14:04 那次成功：新建 Boot0005"W510 设置界面"（属性 0x109，路径同 Boot0002 的格式、GUID 换成 9049f6cc…），Key0001 → Boot0005、CRC faba3035，原指向备份在 `\EFI\w510\Key0001.orig`（18 字节 = 属性 7 + 原来的 14 字节，指回 Boot0002）。本人读回整片独立核对：Key0001 里的校验值 = Boot0005 整块数据的 CRC-32。恢复程序 `gui/w510ui-f2restore-fv.efi`（`--f2restore`）。
- **13:49 第一次为什么白跑**：没有任何改动，日志没落盘看不到原因。最可能是 `gui/w510-ui-install.sh` 拷完文件没 `sync` 就重启，固件读到旧文件。脚本已加 `sync`；一次性程序现在也把日志写到 `\W510UI_LOG.TXT`。
- **用户确认**：14:14 重启后按 F2 进了新界面（"可以了"）。还没做的核对：机器回到系统后看 `\W510UI_LOG.TXT` 里 `image path:` 是不是 `FvFile(9049f6cc…)`、以及这次 amdgpu 有没有再卡住。
- **注意**：固件里那份没有"无操作自动重启"，会一直等人操作；Boot0005 的内存映射范围是这次固件的内层固件区位置，**以后重做固件、固件区大小变了就要重新跑一次切换程序**（或者到时把 `F2_TARGET_FV` 设为默认编进固件，用界面里的"F2 设置"刷新）。
- 引导器 `efi/w510launch.c` 里 `fv_diag()` 保留了（枚举 FV2 实例、对照 ReadFile），`DISCOVERY` 构建会真的启动固件区那份。

### 11.13 MPAM / RTC0 / PCCT：用户要"彻底修复而不是屏蔽"（12-03 14:20–15:10；1.24 镜像已做好未刷）

起因：用户看到 https://github.com/dixyes/d920s10（同为 Hi1620 平台固件的补丁集，README 写明支持 W510 固件），问能不能在 BIOS 里把 MPAM、RTC0、PCCT 彻底修好。

**MPAM（已做好：`tools/build_124.py` → `images/build_124/w510_1.24_full16M.bin`，整片 sha256 `d991b4e6…`）**
- 问题：原厂 BL31 没把 `MPAM3_EL3` 的使能位 MPAMEN（bit 63）置起来（ARM 规定由 EL3 固件做）；编了 `CONFIG_ARM64_MPAM` 的内核（6.13 起）在极早期访问 MPAM 寄存器就掉进未处理的 EL3 异常，只能用内核参数 `arm64.nompam` 绕开。
- 补丁（照 d920s10 的 `patch_bl.c`，位置由脚本自己在镜像里找）：BL31 在 FIP 包 0xBA0000（魔数 0x12345678AA640001；条目 UUID 是**原样字节序** 47d4086d-4cfe-9846-9b95-2950cbbd5a00，不能用 bytes_le）里，0xBA3235 起 0xD205 字节；初始化序列 `msr DAIFClr,#4 ; mov x0,#0 ; msr CPTR_EL3,x0` 有两处（BL31+0x54 冷入口、+0x16C 热入口），把 `mov x0,#0` 换成 `bl +0xBA08`；+0xBA08 原是文本 "Unhandled Interrupt Exception in EL3.\n"，改放 6 条指令：`mov x0,#0x8000 ; lsl x0,x0,#48 ; msr MPAM3_EL3,x0 ; isb ; mov x0,#0 ; ret`。共 32 字节，Bank B 由定稿脚本镜像。
- 核对：反汇编逐条对（objdump 把 0xD51EA500 认成 `msr mpam3_el3`）；`verify_image.py` 全过；**把 d920s10 的原版 patch_bl 编译出来对 1.23 打补丁，结果与本脚本逐字节一致**。
- 升级会写入这一段：升级程序的区域表（OEM 头 +0xCB 起 19 条、每条 9 字节 {u32 起点, u32 长度, u8 标志}，0x55 = 用新镜像，0xAA = 保留在片；子智能体解出、本人核对了表和 #12）里 0xBA0000–0xBD0000 是 0x55。保留在片的只有 0x6D0000（64KB）、NVRAM 主区 0xBD0000–0xBDE000、DMI 0xBFF000。
- 注意：用户当前的定制内核 `.config` 是 `# CONFIG_ARM64_MPAM is not set`，`nompam` 参数对它本来没作用；这个补丁的意义在于能跑编了 MPAM 的通用内核。
- `verify_image.py` 的模块清单判断改了：底片已含"额外模块"时（底片是 1.23）清单 = 底片清单 ∪ 额外模块；原用法结果不变。

**RTC0（结论：不是固件能修的，Linux 侧的事）**
- DSDT：`Device(RTC0)` 在 `\_SB.I2C4` 下，只有 `_CID "RX8900"` 没有 `_HID`，`_CRS` 是 I2CSerialBus 地址 0x32。
- Linux 已经枚举出它（ACPI 设备 `RX8900:00`，I2C 设备 `i2c-RX8900:00` 在 i2c-4 上），但 `drivers/rtc/rtc-rv8803.c`（`CONFIG_RTC_DRV_RV8803=m`）**只有 i2c_device_id 和 of_match_id，没有 acpi_device_id 表**，所以永远绑不上 → 没有 `/dev/rtc0`，开机时间靠 NTP，硬件时钟没人更新（固件阶段读到 2020 年）。
- 固件里补 `_HID`（d920s10 的做法）对 Linux 没用，那是给 Windows 用的。Linux 的正路：给驱动加 ACPI 匹配表（三行），或临时用 `/sys/bus/i2c/devices/i2c-4/new_device` 手动实例化（需先删掉 ACPI 建的那个同地址设备；重启失效）。芯片本身在走（固件日志的 RTC 时间戳在递增，只是日期没设过）。没在真机试过手动绑定。

**PCCT（结论：表是好的，不需要修；我中途判断错了）**
- 用途：CPU 调频。SSDT 里 128 个 CPU 的 `_CPC`（CPPC v2，21 项）里 15 个寄存器全在 PCC 地址空间；PCCT 告诉操作系统共享内存和门铃在哪。固件 `CppcInitDxe`（子智能体逆向，本人核对了表字节）：用 DXE Services 在固定地址 0x44000000 建 64KB 共享内存，写 SCTRL 0x200A0F80330，共享内存头是 "PCC" 签名 + command/status，之后 128 个 100 字节的槽（每核一个：当前频率 kHz、400000 等），把基址和长度写进 PCCT（+0x38、+0x40），重算校验和后安装。门铃 0x202010008（写 1）落在 DSDT `\_SB.SCMI`（HID HISI0351）的邮箱区里，BIOS 里没有代码引用它——响应者在 BIOS 之外（SCP/SCMI 固件或硬件，未定论）。
- **表头是 48 字节**（36 + flags u32 + reserved u64），**类型 2 子表是紧凑排列 90 字节**：type/len(2) platform_interrupt u32@2 flags u8@6 reserved u8@7 base_address@8 length@16 doorbell GAS@24 preserve@36 write@44 latency@52 rate@56 turnaround u16@60 ack GAS@62 ack_preserve@74 ack_write@82。以 Linux 6.12 的 `include/acpi/actbl2.h` 为准。我先前按 44 字节表头 + 58 字节子表去读，得出"表是乱的"的结论，是错的；d920s10 README 说的 "PCCT table is corrupt" 对应的是它 tablesfix.c 里只在 Windows 且某条件下卸表的处理，不适用于 Linux。
- 实际值：base 0x44000000、length 0x10000、doorbell SystemMemory/32 位/0x202010008、preserve 0、write 1、latency 40、rate 0、turnaround 10、ACK 同门铃。唯一不合规范处：表头 reserved = 0xCB（应为 0），Linux 忽略。
- 没有 PCCT 会失去什么：操作系统的 CPPC 通道（这台固件 DSDT/SSDT 没有 `_PSS`/`_PCT`，所以是唯一的调频手段）。但用户当前内核 `.config` 是 `# CONFIG_ACPI_CPPC_CPUFREQ is not set`、`# CONFIG_ARM_SCMI_PROTOCOL is not set`，所以现在没有调频是内核配置造成的，和这张表无关。要调频：内核打开 `CONFIG_ACPI_CPPC_CPUFREQ`，再上真机验证门铃有没有人应（未验证）。

**用户的内核源码树**：工作站 `~/w510-linux-7.0.0-14/`（.config 如上）。

**续（12-03 15:10–15:30）：用户选了三件都做**
- **1.24 已在带刷入成功**（15:19 触发，220 秒后回到系统）。在片读回 `images/w510_machine_1.24_sfc_20261203.bin`（sha256 `11518ef7…`），`verify_image.py --expect` 全过，差异只在 NVRAM；BL31 区域与升级包逐字节相同、Bank B 镜像相同；`dmidecode` 1.24 / 12/03/2026；该次启动 amdgpu 零报错。**以后出镜像以这份读回为底，版本号要大于 1.24**；刷前备份 `images/w510_machine_1.23_sfc_before_124.bin`。固件日志里内层 FV 的 HOB 仍是 0x3EFDC080–0x3FBCC1BF（和 1.23 一样），所以 Boot0005 里的内存范围没过期，F2 理论上照常进新界面（待用户按 F2 确认）。
- **RTC 手动绑定走不通**：这个内核里 I2C 核心给 ACPI 枚举出的设备起名 `i2c-<ACPI 设备名>`（`i2c-RX8900:00` 就是 I2C client，占着 0x32），`delete_device` 只管探测出来的设备（"Can't find device in list"），`new_device` 同地址报 EBUSY，`drivers/.../bind` 要先过匹配规则（ENODEV）。用 ctypes 走 I2C_RDWR 原始事务能读到芯片寄存器（秒 0x23、月 0x20、年 0x5A，电压低标志置位——从没设过时间），**芯片是好的**。
- **内核改动**（树 `~/w510-linux-7.0.0-14/`，不是 git；原件备份、补丁、配置差异、编译日志都在 `kernel_backup/20261203_7.0.0-14/`）：`drivers/rtc/rtc-rv8803.c` 加 `acpi_device_id` 表（RV8803/RX8804/RX8803/RX8900）和 `.acpi_match_table`；`.config` 打开 `ACPI_CPPC_CPUFREQ=y`（自动带上 ACPI_CPPC_LIB、ACPI_CPPC_CPUFREQ_FIE），`LOCALVERSION` 改成 `-14-generic-mod`。编译通过（32 核 2 分钟，零错误）：`arch/arm64/boot/Image`（45.6MB，版本串 `7.0.0-14-generic-mod`），调频驱动编在内核里，`rtc-rv8803.ko` 的 ACPI 别名 4 个。**没有安装。** 注意：这棵树是 Ubuntu 7.0.0-14 的源码，机器上在跑的是 `7.0.0-28-generic-w510`；两份配置除 LOCALVERSION 外完全一样，所以在跑的内核是用同样的配置对 7.0.0-28 源码编的，那份源码不在工作站上。新 RTC 模块的 vermagic 和在跑内核不同，不能直接塞进去用。

### 11.14 官方 Ubuntu 内核起不来：两个叠加的根因都已修（12-03 15:40 – 12-04 00:10）

**用户问能不能不用补丁内核、直接用最新的官方 Ubuntu 内核。**
- 机器上装了官方 `7.0.0-44-generic`（`linux-image` + `linux-modules`，没有 `modules-extra`，但 arm64 上 amdgpu/hns3/nvme 的模块都在 `linux-modules` 里）。GRUB 菜单顺序：`W510 verified default kernel 7.0.0-28-generic-w510`（默认，由 `/etc/grub.d/08_w510_default` 生成，版本在 `/etc/default/w510-kernel`）→ 诊断启动（见下）→ `W510 known-good rescue kernel 7.0.0-14`（`09_w510_rescue`）→ `Ubuntu`（官方 -44）→ 子菜单。`/etc/default/grub.d/99-w510-safe.cfg` 把 `GRUB_CMDLINE_LINUX_DEFAULT` 改成 `libata.force=2.00:disable console=tty0 arm64.nompam efi=novamap,noruntime`；`98-w510-rescue.cfg` 让菜单显示 8 秒。
- **现象不是黑屏卡死，是极早期 panic**。官方内核自带 `earlycon=efifb`，启动参数加上 `earlycon=efifb console=tty0 ignore_loglevel` 就能把最早的日志画在屏幕上（不用串口、不用重编）。用户拍到的照片：`start_kernel → mm_core_init → build_all_zonelists+0x30 → nr_free_zone_pages+0x40`，读地址 0x2808，`x2 = -1`，**`Hardware name: Matebook E Go (DT)`**，`Kernel panic - not syncing: Attempted to kill the idle task!`。固件带 SPCR 表（PL011，0x9408000000），内核没有 `console=` 时控制台会发往那个串口，所以要显式写 `console=tty0`。
- **根因（已闭合）**：
  1. 官方 `7.0.0-44-generic` 的 vmlinuz PE 外层不是内核自带的 EFI 引导桩，是 Canonical 的 **stubble**（github.com/ubuntu/stubble，`.sbat` 里 `stubble.ubuntu,1,Canonical,stubble,9-1`）。PE 里有 32 个 `.dtbauto` 节（内嵌设备树）、`.hwids` 节（501 条硬件 ID → 40 棵树）、`.uname`。官方 -14 的 PE 只有 `.text/.data` 两节，所以一直正常。
  2. stubble `pe.c pe_locate_sections()`：**只有固件没有 EFI 设备树配置表（`EFI_DTB_TABLE_GUID`）时**才按 SMBIOS 硬件 ID 选一棵内嵌的树装上（`if (!firmware_devicetree_exists()) chid_match(...)`）。本机原厂/自建固件是纯 ACPI 平台，不发布这张表。
  3. 硬件 ID（`chid.c get_chid`）= SHA-1(命名空间 `12d8ff70-7f4c-4c7d` 的内存字节 + 字段以 UTF-16LE 的 `&` 连接)，取前 16 字节、前三段换回小端、置版本/变体位；字段取自 SMBIOS 类型 1/2 和 EDID，按 `{EXTRA+2, EXTRA+1, EXTRA+0, 3, 6, 8, 10, 4, 5, 7, 9}` 的优先级逐个比。本机 SMBIOS：厂商 `HUAWEI`、SKU `C233`、Product `HUAWEI PGU-WBY0`、Family `HUAWEI`。**CHID("HUAWEI"&"C233") = `3bb7a87e bb2c2b56 aecc7f0f 64c42630`，正好在 `huawei,gaokun3`（"HUAWEI MateBook E"，骁龙 8cx）那组 13 个 ID 里**——两个产品的 SMBIOS 字符串撞了。
  4. 于是装上了 MateBook E Go 的设备树 → 内核 `arch/arm64/kernel/acpi.c acpi_boot_table_init()`：`if (param_acpi_off || (!param_acpi_on && !param_acpi_force && !dt_is_stub())) goto done;` → DT 不是"只有 /chosen 的空壳" → 弃用 ACPI、按 DT 启动 → 这棵树里没有引导 CPU（MPIDR 0x18000000）对应的 cpu 节点 → `early_map_cpu_to_node(0, …)` 没被调用 → `cpu_to_node_map[0]` = `NUMA_NO_NODE`(-1) → `early_numa_node_init()` 把每 CPU 的 `numa_node` 设成 -1 → `nr_free_zone_pages()` 里 `node_data[-1]` 越界读出 0，再 `+0x2800` 读 `0x2808` → panic。-44 的 `nr_free_zone_pages` 反汇编与照片里的 Code 字节逐字节一致。官方 -14 走 ACPI，无 SRAT 时 `early_map_cpu_to_node` 回落到节点 0，正常。
- **MPAM 不是根因**（12-03 20:00 之前的判断"嫌疑 MPAM/PL011/伪 NMI"作废）：官方 -14 开着 MPAM 在 1.24 上能启动，说明 1.24 的 BL31 补丁有效；7.0 内核里也已经没有 `arm64.nompam` 参数。两份官方配置在 ACPI/NUMA/EFI/SMP 上没有差别；MADT 的 24 个 GICC 全部 enabled、无 SRAT，都与此无关。实验 K1（`7.0.0-14-mpam-w510`）、K2、实验 B（`7.0.14-44-generic-nompam`）全部作废；`kernel_backup/.../dotconfig.before` 根本不是能启动内核的配置；工作站 `~/w510-linux-7.0.0-14/` 那棵树被前一会话打过 MPAM 屏蔽补丁，不是原样的 7.0.0。
- **OS 侧绕过**：启动参数 `acpi=on`（DT 非空壳时仍用 ACPI）。`stubble.dtb_override=false` 不行，它只关 compatible 匹配，硬件 ID 匹配照做。
- **固件修法（BIOS 1.25）**：新增 DXE 驱动 `W510FdtStub`（`tools/fdtstub/`），发布一张最小的设备树配置表（`fdtstub.dts`：根 + 空 `/chosen`，dtc 编出 147 字节；`EFI_DTB_TABLE_GUID = b1b621d5-f19c-41a5-830b-d9152c69aae0`）。stubble 见固件有设备树就跳过硬件 ID 匹配（空树没有 compatible 也匹配不上），内核见只有 /chosen 仍走 ACPI。不动 NVRAM/DMI（SKU 在 NVRAM 的 DMI 数据里，没改）。
  - FFS 文件：type 0x07，PE32 + UI 两段，**不带 DEPEX**（驱动只用 Boot Services，DXE 第一轮就执行）。曾试"DEPEX 等 SimpleFileSystem"想让驱动晚点跑，作废：edk2 调度器只在新固件区出现时才重新评估没满足的 DEPEX，协议后来装上不会重跑调度器，第一轮没满足就永远不执行（AAVMF 里能跑是因为它自带 FvSimpleFileSystemDxe）。
  - **FFS 文件头必须 8 字节对齐**。第一版 QEMU 测试没对齐：启动到 BDS 之后 DxeCore 读空指针崩（`Synchronous Exception at 0x477E63D0`），这个要是刷到真机就是变砖。`build_125.py` 现在先补 0xFF 到 8 的倍数再追加。
  - `tools/build_125.py <在片读数> <出> --driver tools/fdtstub/w510fdtstub.efi --version 1.25`（build_123 的推广：去掉内层 FV 尾部填充 → 对齐 → 追加 → 加长 → 重压；日期串从 1.23 起已不是原厂值，只核对格式）。产物 `images/build_125/w510_1.25_full16M.bin`（底片 `w510_machine_1.24_sfc_20261203.bin`；W510FdtStub 文件 2616 字节 @内层 FV 0xbf0130，FV 0xbf0140 → 0xbf0b80，压缩 +323 字节，余 88612；整片 sha256 `afde59b9…`）。`verify_image.py <img> <base> --version 1.25 --extra-mod W510Ui.pe,W510FdtStub.pe` 全部通过（原有模块只有版本串那两个字节不同）。`make_update.py` → `images/build_125/Firmware_1.25.bin`（sha256 `becaaaaa…`，openssl 验签 OK）。**都还没刷。**
  - PE 细节：`efi/elf2efi.py` 固定写子系统 0x0A（应用程序），DXE 驱动必须是 0x0B，`build.sh` 里改；链接脚本把 `.text` 放 RVA 0x2000、`.data` 0x10000、`.rodata` 0x12000，SizeOfImage 0x13000，无重定位。
- **QEMU/AAVMF 实测**（`tools/fdtstub/aavmf_test.py`，不碰真机）：把驱动按同样的 FFS 格式追加进 `/usr/share/AAVMF/AAVMF_CODE.fd` 的 DXE 固件区，GRUB + 官方 -44 内核，`-smbios type=1,manufacturer=HUAWEI,sku=C233` 仿本机，initramfs 里的脚本打印标记后关机。AAVMF 本身也不发布设备树表，所以：**原版固件** → 内核 `Machine model: Matebook E Go`、`Hardware name: Matebook E Go (DT)`、极早期 panic（真机现象复现）；**加驱动后** → `psci: probing for conduit method from ACPI`，启动到 init，4 核在线，`sku C233`，`/sys/firmware/devicetree` 不存在，设备树表就是驱动发布的那张（`#address-cells/#size-cells` 仍是 2），内核 EFI 引导桩只往 `/chosen` 里加了 `bootargs` 和 `linux,uefi-*`。QEMU 上的崩溃点在 PSCI 的 SMC 调用（QEMU 没有 EL3），比真机早一步：真机是引导 CPU 的 MPIDR 0x18000000 对不上那棵树的 cpu@0 才在 build_all_zonelists 崩，QEMU 的引导 CPU MPIDR 是 0（`-M virt,virtualization=on` 时反而能一直往下走）。
  - 测试环境的坑：签名的 GRUB 没有 `serial` 终端，但固件 ConOut 含串口，配置里用 `echo` 回显即可；MateBook 的树里没有 PL011 节点，内核参数要写 `earlycon=pl011,mmio32,0x09000000 keep_bootcon` 才看得见；cpio newc 的魔数是 6 字节 ASCII `070701`；`pkill -f` 的模式会匹配到自己的 shell，停 QEMU 要按 PID。
- **续（12-03 21:18 起）：1.25 已在带刷入；热重启后 initramfs 等不到盘的问题待解**
- **1.25 在带刷入成功**：21:18:14 触发（`tools/w510-update.sh images/build_125/Firmware_1.25.bin` 再重启），固件日志显示之后几次启动都是 1.25（built at 12/03/2026 21:06），`\Huawei\` 目录被固件清空。刷前备份 `images/w510_machine_1.24_sfc_before_125.bin`（sha256 `92240bc1…`，与出镜像的底片只差 NVRAM）；在片读回 `images/w510_machine_1.25_sfc_20261203.bin`（sha256 `3b292dfc…`）：代码区与升级包逐字节一致，Bank 哈希/模块清单/版本/公钥全过；`verify_image.py --expect` 报一条失败——Bank B 的 NVRAM 0xFD3222–0xFD7855 与升级包不同（固件自己写的，A/B 的 NVRAM 本来就不同），不影响启动。**以后出镜像以这份读回为底，版本要大于 1.25。**
- 内层 FV 的 HOB：基址不变 0x3EFDC080，末尾 0x3FBCC1BF → 0x3FBCCBFF（长度加 0xA40）。Boot0005（F2）的设备路径里内存映射节点的末地址很可能因此对不上，要重跑 `gui/w510ui-f2setup-fv.efi`（待做，需一次重启）。
- **官方内核第一次验证**（21:46，一次性启动项 `w510-test125-official`，参数 = 官方项 + `console=tty0 panic=20`）：**不再 panic**——amdgpu 初始化成功、systemd 开始起服务；但卡在等 EFI 分区设备（`3F75-F4D7`）→ dracut 超时 → 应急 shell（键盘无效），用户冷启动回默认内核。要重做（冷启动之后用 grub-reboot 一次性进官方项）。
- **热重启后在 initramfs 里等不到盘**：刷后第一次开机（热）定制内核等不到根分区和 ESP；官方内核那次（`systemctl reboot` 热重启）同样等不到；三次冷启动都正常。固件日志（`fwlog/dfx_after125/`，5 次启动）逐行相同，只差时间戳/开机计数/USB 端口时序；失败那次的内核日志只在内存里，没落盘。下午 K1 那次卡在 GRUB 读 initramfs（BIOS 1.24、热重启）是同类现象，所以不一定是 1.25 带来的。今天留下记录的 6 次启动（都是定制内核）NVMe 都在 1.5 秒内就位、零 I/O 错误、USB 零错误。硬盘 WD PC SN730 SDBPNTY-512G-1027（固件 11110000），APST 开着（`nvme_core.default_ps_max_latency_us=100000`），链路 ASPM Disabled。USB 上有：Realtek RTS5411 集线器×2、USB Audio、罗技 G512 键盘、Silicon Motion U 盘、Goodix 指纹。待测：拔掉 U 盘和键盘后热重启；`nvme_core.default_ps_max_latency_us=0`；再不行用 netconsole（要 initramfs 带 hns3 和 dracut 的 netconsole 模块）或串口线取现场日志。
- 官方 Ubuntu 的 initramfs 也是 dracut 做的（`initrd.img-7.0.0-44-generic` 里有 dracut-* 服务），所以 dracut 画面分不出是哪个内核。initramfs 的 systemd 会按 fstab 为 `/boot/efi` 生成设备等待作业，ESP 的 by-uuid 链接不出来就卡住。
- `efibootmgr` 在机器上被包了一层（`/usr/bin/efibootmgr` 是脚本，真程序 `/usr/bin/efibootmgr.distrib`）：内核参数 `efi=noruntime` 下 EFI 变量不可用，包装脚本把这个错误吞成一句提示。要在 Linux 里读 Boot#### 得去掉 `noruntime`，或者用 EFI 程序读。
- `/etc/modules-load.d/` 里有 `w510-redroid-binder.conf`（binder_linux）和 `w510-amdgpu.conf`（amdgpu）；官方内核那次 `systemd-modules-load.service` FAILED 多半是 binder_linux 在官方内核里没有。

**真机验证步骤（每一步都先问用户）**：① 刷前整片备份 `sfc_dump.py` → `images/w510_machine_1.24_sfc_before_125.bin`；② `tools/w510-update.sh` 在带升级 1.25，读回核对（`verify_image.py --expect`）；③ `grub-reboot` 一次性启动官方 -44（不带任何参数），确认进系统；可选的保守做法是先用 `acpi=on panic=20` 启动官方 -44 确认 OS 侧判断。清理：K1/K2 的内核、initrd 和模块目录，`/etc/grub.d/09_w510_diag_official`、`09_w510_earlycon_official`，然后 `update-grub`（删前先问）。
- 定制内核 `7.0.0-28-generic-w510` 和 `7.0.0-14-generic` 都是工作站 `~/w510-linux-7.0.0-14/` 那套配置编出来的（两者配置只差 LOCALVERSION），**不是** Ubuntu 官方 generic 的配置；运行中的 `-28-generic-w510` 的 `/proc/version_signature` 是 "Ubuntu 7.0.0-14.14-generic 7.0.0"。
- **Hi1103**：机器里有 `19e5:1103` 网络控制器（PCI 04:00.0），四个内核和源码树里都没有它的驱动；openEuler 内核树的 wireless 目录里也没有；用户说 UOS 有——需要 UOS 的镜像或装了 UOS 的机器来取驱动（二进制模块只能对 UOS 内核版本用，移植需要源码）。不在固件可修范围。
- KVM 在定制内核里可用（QEMU `-accel kvm` 跑自测程序，初始化 135ms vs 纯软件 775ms）；系统里"虚拟化不可用"只是工具认不出 ARM 的虚拟化。CPU 显示 TaiShan-v110 是鲲鹏 920 核心代号；温度不可用是因为固件 ACPI 没有温度区、内核也没有对应 SCMI 的驱动；最大频率不可用是没编调频驱动。

**续（12-03 23:50 – 12-04 00:10）：官方内核进不了系统的第二个根因找到并修复——`/etc/modprobe.d/w510-builtins.conf`**
- **经过**：BIOS 1.25 刷入后官方 `-44` 不再 panic，但在 initramfs 里等不到根分区/ESP。这一段我连续十几次重启真机、每轮一个猜测（U 盘热重启、SMMU、缺 nvme 模块、网卡通道……）全错，让用户反复拍屏幕、按电源键，被严厉批评。用户念来的一行屏幕信息定了方向：`/sys/bus/pci/devices/0000:03:00.0/driver` 不存在、`irq=255`——NVMe 控制器在总线上但**没有任何驱动绑定**，dmesg 里也没有 nvme 的消息。
- **根因**：`/etc/modprobe.d/w510-builtins.conf`（2026-07-31 适配脚本生成，333 行 `install <模块> /bin/true`）。名单是定制内核里内建的全部驱动（nvme、nvme-core、nvme-auth、nvme-keyring、xhci-pci、xhci-hcd、ehci-pci、usbhid、usb-storage、vfat、ext4、hns3/hclge/hnae3、overlay、ahci、sd_mod、loop……），本意是定制内核里 modprobe 按名字找不到 .ko 时不报错。它不分内核版本，dracut 生成 initramfs 时原样拷进去（`unmkinitramfs` 后能在 `etc/modprobe.d/` 里看到）：官方内核里这些都是模块，udev 按设备 ID 自动加载时执行的是 `/bin/true`。所以：盘不出现（`/proc/partitions` 全空）、USB 键盘失灵（应急 shell "点不了"）、官方内核从装上起就没在这台机器上启动过。模块别名表本身正常：`modprobe -d <initramfs 展开目录> -C /dev/null -n -v nvme` 能正确解析出 nvme-auth → nvme-keyring → nvme-core → nvme 的依赖链。
- **排除掉的**：内核、模块、initramfs 都是原版（`dpkg -V linux-image-7.0.0-44-generic` 0 项不一致；`linux-modules` 只少一个标记文件 `/usr/lib/modules/<ver>/initrd`；`/boot/vmlinuz-7.0.0-44-generic` sha256 `7944104d…` 与我分析用的副本相同；initrd 生成于 2026-11-30 14:01，当天没人动过）；IORT 表里没有任何 SMMU 节点（1 个 ITS 组、1 个 PCI 根复合体、18 个命名组件），"官方内核开 SMMU"的猜测不成立；U 盘对官方内核的失败不起作用（插不插都失败）。内核在解析 IORT 时报的 `UBSAN: shift-out-of-bounds in iort.c:2150` 来自命名组件的 `memory_address_limit = 0`（`DMA_BIT_MASK(0)` 移位 64），无害。
- **修法（已做）**：① 把每一行改成 `install X /sbin/modprobe -q --ignore-install X || :`（这个内核里有 X 的 .ko 就真正加载，没有就静默退出；对定制内核行为不变，`modprobe nvme` 退出码仍是 0），备份 `/root/w510-builtins.conf.bak-20261204`；② `dracut -f` 重建 `initrd.img-7.0.0-44-generic`（85916980 → 85927317 字节）和 `initrd.img-7.0.0-14-generic`（备份 `/boot/*.w510-bak-20261204`，日志 `/root/dracut-*-20261204.log`），重建后里面是条件写法、nvme 模块在；③ 12-04 00:04 验证：官方 `7.0.0-44-generic` 完整启动——根分区和 ESP 都挂上、网络通、gdm/docker/containerd/ssh/NetworkManager/libvirtd 全 active、0 个失败服务、内核 `psci: probing for conduit method from ACPI`、`nvme nvme0: pci function 0000:03:00.0`。
- **验证方法（以后可复用）**：先用 GRUB 第二个 `initrd` 附加一个 795 字节的 cpio.gz，里面放一个空的 `etc/modprobe.d/w510-builtins.conf`，解包时覆盖官方 initramfs 里那份——只对那一次启动生效、不改硬盘。注意覆盖只到 switch_root 为止，进了真正的系统硬盘上的文件重新生效（第一次验证因此没网络、docker 起不来）。测试启动一律带 `rd.shell=0 rd.emergency=reboot`（dracut 110），失败自己回默认内核。
- **临时文件已清理**：`/etc/grub.d/09_w510_test125_official`、`09_w510_earlycon_official`（副本在 `/root/*.removed-20261204`）、`/boot/w510-diag-save.cpio.gz`；K1/K2 实验内核（`vmlinuz-/initrd.img-/usr/lib/modules/7.0.0-14-{mpam,k2}-w510`）已删；`update-grub` 后菜单三项：默认定制内核、救援内核、Ubuntu。GRUB 配置备份：`/root/grub.cfg.bak-20261204-cleanup`、`/boot/grub/grub.cfg.bak-20261203-*`。
- **官方内核下的小问题**：`hisi_sec2 0000:76:00.0`（华为加密引擎）`failed to reset device memory … Failed to init SEC QM (-110)`，之后设备从总线消失（libvirtd 报"设备 0000:76:00.0 的未知的 PCI 标头类型 127"），不影响使用，可 `blacklist hisi_sec2`；`ata2: synchronous SCSI scan failed … switching to async`（定制内核用 `libata.force=2.00:disable` 规避）；GRUB 的"Ubuntu"项参数里没有 `console=tty0`，内核控制台走 SPCR 指定的串口，开机屏幕是黑的——用户最初描述的"黑屏"有一部分是这个；默认启动项仍是定制内核 `7.0.0-28-generic-w510`。
- **仍未解决**：热重启后 ESP 的 by-uuid 链接偶尔出不来 → systemd 进维护模式、停掉 sshd（ping 通但 22 端口拒绝，12-03 23:45 发生过一次；21:22 那次是根分区和 ESP 都没出来），冷启动至今都正常；打算给 `/boot/efi` 加 `nofail`/超时，未做。F2 的 Boot0005 设备路径末址问题待重跑 f2setup。
- **取现场日志的经验**：官方 initramfs 里没有 `wc/cut/tail/sort`（有 `cat/ls/grep/dmesg/sleep/insmod/modprobe/kmod`），钩子输出要写到 `/dev/console`；netconsole + hns3 在故障现场只发得出十几行；busybox 的 `nc -u` 推送一个字节都没到；屏幕是唯一可靠的通道。
