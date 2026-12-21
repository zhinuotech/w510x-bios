/* 显示接通。这块固件正常启动时不一定有 GOP（2026-12-03 真机：热重启后经 GRUB 启动的程序里 LocateProtocol(GOP) 是 NOT_FOUND，
 * 取证数据里总线上也没有显卡 01:00.0）。固件启动 GRUB 之前本来就连过一遍所有设备（BdsDxe 的 ConnectAll），所以这里不是替它
 * "补连接"，而是把情况查清楚再试一次：
 *   1. 总线上有哪些 PCI 设备，显卡（class 03、01:00.0）在不在；
 *   2. SoC 寄存器 0x201120050 的 bit27 —— 固件的 IoInitDxe 用它决定要不要初始化 x16 插槽的 PCIe 链路，为 0 就整段跳过；
 *   3. 再做一轮"连接所有句柄"，看 GOP 会不会出现。
 * 链路没初始化的时候显卡根本不在总线上，这是任何引导阶段程序都补不了的，只能记录下来。 */
#include "w510.h"
#include "gfx.h"

static EFI_GUID gop_guid = EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID;
static EFI_GUID pciio_guid = EFI_PCI_IO_PROTOCOL_GUID;
static EFI_GUID rootbridge_guid = EFI_PCI_ROOT_BRIDGE_IO_PROTOCOL_GUID;
static EFI_GUID textout_guid = EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL_GUID;

#ifdef DIAG
#define SAY(...)   do { logf(__VA_ARGS__); diag_flush(); } while (0)     /* 诊断版：每记一行就落盘 */
#else
#define SAY(...)   do { logf(__VA_ARGS__); } while (0)
#endif

/* 总线上的 PCI 设备一览。返回显示类（class 03）设备的个数 */
static int pci_scan(void)
{
    EFI_HANDLE *h = NULL;
    UINTN n = 0, i;
    int vga = 0, bus1 = 0;
    EFI_STATUS s = BS->LocateHandleBuffer(ByProtocol, &pciio_guid, NULL, &n, &h);
    if (EFI_ERROR(s) || !h) { SAY("pci: no PciIo handles (status %x)", (u64)s); return 0; }
    for (i = 0; i < n; i++) {
        EFI_PCI_IO_PROTOCOL *pci = NULL;
        UINTN seg = 0, bus = 0, dev = 0, fn = 0;
        UINT32 cls = 0;
        UINT16 vid = 0, did = 0;
        if (EFI_ERROR(BS->HandleProtocol(h[i], &pciio_guid, (void **)&pci)) || !pci) continue;
        if (EFI_ERROR(pci->GetLocation(pci, &seg, &bus, &dev, &fn))) continue;
        pci->Pci.Read(pci, EfiPciIoWidthUint16, 0x00, 1, &vid);
        pci->Pci.Read(pci, EfiPciIoWidthUint16, 0x02, 1, &did);
        pci->Pci.Read(pci, EfiPciIoWidthUint32, 0x08, 1, &cls);
        if ((cls >> 24) == 0x03) vga++;
        if (bus == 1 && dev == 0 && fn == 0) bus1 = 1;
        SAY("pci: %02x:%02x.%x %04x:%04x class %02x%02x%02x", (u64)bus, (u64)dev, (u64)fn, (u64)vid, (u64)did,
            (u64)(cls >> 24), (u64)((cls >> 16) & 0xff), (u64)((cls >> 8) & 0xff));
    }
    BS->FreePool(h);
    SAY("pci: %d devices, %d display class, 01:00.0 %s", (u64)n, (u64)vga, bus1 ? "present" : "ABSENT");
    return vga;
}

static int count_handles(EFI_GUID *guid)
{
    EFI_HANDLE *h = NULL;
    UINTN n = 0;
    if (EFI_ERROR(BS->LocateHandleBuffer(ByProtocol, guid, NULL, &n, &h))) return 0;
    if (h) BS->FreePool(h);
    return (int)n;
}

/* 对当前所有句柄各做一次递归连接，和固件启动 GRUB 之前的做法一样。返回成功的个数 */
static int connect_all(void)
{
    EFI_HANDLE *h = NULL;
    UINTN n = 0, i;
    int ok = 0;
    if (EFI_ERROR(BS->LocateHandleBuffer(AllHandles, NULL, NULL, &n, &h)) || !h) return 0;
    for (i = 0; i < n; i++)
        if (!EFI_ERROR(BS->ConnectController(h[i], NULL, NULL, TRUE))) ok++;
    BS->FreePool(h);
    return ok;
}

/* SoC 寄存器 0x201120050：bit27 是固件判断 x16 插槽有没有卡/链路起没起的那个位。放最后读，万一没映射会出异常 */
static void soc_slot_status(void)
{
    u32 v = *(volatile u32 *)0x201120050UL;
    SAY("soc: 0x201120050 = %08x, bit27 = %d (firmware skips x16 slot link init when 0)", (u64)v, (s64)((v >> 27) & 1));
}

EFI_GRAPHICS_OUTPUT_PROTOCOL *gfx_bringup(void)
{
    EFI_GRAPHICS_OUTPUT_PROTOCOL *gop = NULL;
    EFI_STATUS s;
    SAY("display: no GOP yet; probing");
    SAY("display: %d PCI root bridges, %d SimpleTextOut handles", (s64)count_handles(&rootbridge_guid), (s64)count_handles(&textout_guid));
    pci_scan();
    if (ST->ConsoleOutHandle && !EFI_ERROR(BS->HandleProtocol(ST->ConsoleOutHandle, &gop_guid, (void **)&gop)) && gop) {
        SAY("display: the console handle carries a GOP");
        return gop;
    }
    SAY("display: connecting all handles (recursive)");
    { int ok = connect_all(); SAY("display: connect pass finished (%d ok)", (s64)ok); }
    s = BS->LocateProtocol(&gop_guid, NULL, (void **)&gop);
    SAY("display: LocateProtocol(GOP) after connecting -> %x", (u64)s);
    if (!EFI_ERROR(s) && gop) return gop;
    pci_scan();
    soc_slot_status();
    return NULL;
}
