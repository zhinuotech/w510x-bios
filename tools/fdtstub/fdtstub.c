/* W510FdtStub —— 发布一个最小的设备树配置表（EFI_DTB_TABLE_GUID）：只有根节点和一个空的 /chosen。

为什么需要它：Ubuntu 内核（7.0.0-44 起）的 PE 文件外层是 Canonical 的 stubble，它带着几十棵内嵌的设备树，
固件没有设备树配置表时就按 SMBIOS 硬件 ID 去挑一棵装上。这台机器的"厂商 HUAWEI + SKU C233"和华为 MateBook E
的硬件 ID 相同，于是被装上了 MateBook E Go 的设备树；内核见设备树不是"空壳"就弃用 ACPI，随后在
build_all_zonelists() 里因引导 CPU 没有节点号而崩溃——官方内核"黑屏"的根因（2026-12-03）。
固件发布这张表之后：stubble 不再做硬件 ID 匹配；内核看到只有 /chosen 的设备树，照常走 ACPI。

同一份源码编两种：DXE 驱动（作为 FFS 文件进固件，由 DXE 调度器在开机时执行，不能打印）和
应用程序（APP_MODE，放 ESP 上先验证：装完表就返回，固件接着启动下一项，可在屏幕上提示结果）。
裸机环境：只用 gnu-efi 的 <efi.h>，不链接运行库；拷贝用 Boot Services 的 CopyMem。 */
#include <efi.h>
#include "fdt_stub.h"           /* build.sh 生成：fdtstub.dts -> dtc -> fdt_stub.dtb -> C 数组 */

static const EFI_GUID fdt_table_guid = EFI_DTB_TABLE_GUID;

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *st)
{
    EFI_BOOT_SERVICES *bs = st->BootServices;
    void *fdt;
    EFI_STATUS status;

    (void)image;
#ifdef TEST_REMOVE
    /* 只给 QEMU 测试用（aavmf_test.py 的 repro 用例）：把固件已有的设备树配置表摘掉，模拟"固件不发布设备树"
     * 的本机原厂固件，用来复现 stubble 按硬件 ID 误选设备树的故障。进固件的驱动不带这个宏。 */
    return bs->InstallConfigurationTable((EFI_GUID *)&fdt_table_guid, NULL);
#endif
    /* 运行时数据内存在 ExitBootServices 之后固件不回收、内核也不挪用；配置表和它指向的内容要一直有效 */
    status = bs->AllocatePool(EfiRuntimeServicesData, sizeof(fdt_stub), &fdt);
    if (EFI_ERROR(status))
        return status;
    bs->CopyMem(fdt, (void *)fdt_stub, sizeof(fdt_stub));
    status = bs->InstallConfigurationTable((EFI_GUID *)&fdt_table_guid, fdt);
#ifdef APP_MODE
    if (st->ConOut)
        st->ConOut->OutputString(st->ConOut, EFI_ERROR(status)
                                 ? L"\r\nW510FdtStub: failed to install the device tree table.\r\n"
                                 : L"\r\nW510FdtStub: device tree table installed.\r\n");
#endif
    return status;
}
