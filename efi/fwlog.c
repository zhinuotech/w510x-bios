/* W510x 固件取证程序（UEFI 应用，AArch64，无 gnu-efi 运行时依赖）
 *
 * 由 GRUB chainloader 启动，运行在 UEFI 阶段（退出启动服务之前）。只读硬件和内存，
 * 只往 ESP 根目录写一个文件 \W510_FWLOG.BIN，屏幕停留 20 秒后冷复位，机器回到默认启动项。
 *
 * \W510_FWLOG.BIN = "W510FWLOG1" + 文本摘要 + "=====RAM 0x42000000=====" + 原样拷贝的 [0x42000000, 0x42800000)。
 * 文本摘要回答"固件把 USB 枚举到哪一步了"：
 *   - PCI 上看到的 USB 控制器（总线:设备.功能、厂商:设备、命令寄存器、BAR0）
 *   - 绑定了 EFI_USB2_HC_PROTOCOL 的句柄数（XhciDxe/EhciDxe 有没有启动）
 *   - 已枚举的 USB 接口（VID/PID、设备类、接口类；HID 03/01/01 = boot 键盘）
 *   - SimpleTextIn / SimpleTextInEx 句柄数，ConIn/ConOut/ErrOut 变量长度
 *   - OemConfig 里 USB 相关的几项
 * 内存镜像来自 SerialDxe 的 OemSerialLogDxeInit 建的 DFX 日志区（头在 0x42000000，magic 0x55AA）。
 */
#include <efi.h>

#define LOG_BASE   0x42000000ULL
#define LOG_SIZE   0x800000ULL
#define CHUNK      0x10000

#define OUT_NAME   L"\\W510_FWLOG.BIN"
#define ESP_MARK   L"\\EFI\\ubuntu\\grubaa64.efi"
#ifndef WAIT_SEC
#define WAIT_SEC   20          /* 写完后在屏幕上停留的秒数，然后热复位 */
#endif

/* 这几个 GUID gnu-efi 4.0 的头里没有；前两个已对固件模块里的字节核对过 */
static EFI_GUID gEfiUsbIoGuid    = { 0x2B2F68D6, 0x0CD2, 0x44CF, { 0x8E, 0x8B, 0xBB, 0xA2, 0x0B, 0x1B, 0x5B, 0x75 } };
static EFI_GUID gEfiUsb2HcGuid   = { 0x3E745226, 0x9818, 0x45B6, { 0xA2, 0xAC, 0xD7, 0xCD, 0x0E, 0x8B, 0xA2, 0xBC } };
static EFI_GUID gEfiGlobalVarGuid = { 0x8BE4DF61, 0x93CA, 0x11D2, { 0xAA, 0x0D, 0x00, 0xE0, 0x98, 0x03, 0x2B, 0x8C } };
static EFI_GUID gOemConfigGuid   = { 0x42927B59, 0x58FC, 0x41BE, { 0x8F, 0x59, 0xD1, 0x7C, 0x02, 0x1A, 0x70, 0x13 } };
static EFI_GUID gEfiSfsGuid      = EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID;
static EFI_GUID gEfiLoadedImageGuid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
static EFI_GUID gEfiPciIoGuid    = EFI_PCI_IO_PROTOCOL_GUID;
static EFI_GUID gEfiTextInGuid   = EFI_SIMPLE_TEXT_INPUT_PROTOCOL_GUID;
static EFI_GUID gEfiTextInExGuid = EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL_GUID;

typedef unsigned long long u64;

/* EFI_USB_IO_PROTOCOL 的成员布局照 edk2 MdePkg/Include/Protocol/UsbIo.h（gnu-efi 4.0 的头里没有）；
 * 2026-12-02 用 AAVMF 实测：13 个成员，[4][5][11] 是返回 EFI_UNSUPPORTED 的桩 */
typedef struct {
    UINT8 Length, DescriptorType; UINT16 BcdUSB; UINT8 DeviceClass, DeviceSubClass, DeviceProtocol, MaxPacketSize0;
    UINT16 IdVendor, IdProduct, BcdDevice; UINT8 IndexManufacturer, IndexProduct, IndexSerialNumber, NumConfigurations;
} USB_DEV_DESC;
typedef struct {
    UINT8 Length, DescriptorType, InterfaceNumber, AlternateSetting, NumEndpoints;
    UINT8 InterfaceClass, InterfaceSubClass, InterfaceProtocol, Reserved;
} USB_IF_DESC;
typedef struct _EFI_USB_IO_PROTOCOL EFI_USB_IO_PROTOCOL;
typedef EFI_STATUS (*USB_GET_DEV_DESC)(EFI_USB_IO_PROTOCOL *This, USB_DEV_DESC *Desc);
typedef EFI_STATUS (*USB_GET_IF_DESC)(EFI_USB_IO_PROTOCOL *This, USB_IF_DESC *Desc);
struct _EFI_USB_IO_PROTOCOL {
    void *UsbControlTransfer, *UsbBulkTransfer, *UsbAsyncInterruptTransfer, *UsbSyncInterruptTransfer;
    void *UsbIsochronousTransfer, *UsbAsyncIsochronousTransfer;   /* 两个桩，返回 EFI_UNSUPPORTED */
    USB_GET_DEV_DESC UsbGetDeviceDescriptor;                      /* +0x30 */
    void *UsbGetConfigDescriptor;
    USB_GET_IF_DESC UsbGetInterfaceDescriptor;                    /* +0x40 */
    void *UsbGetEndpointDescriptor, *UsbGetStringDescriptor, *UsbGetSupportedLanguages, *UsbPortReset;
};

static EFI_SYSTEM_TABLE *gST;
static EFI_BOOT_SERVICES *gBS;
static EFI_RUNTIME_SERVICES *gRT;
static char hdr[16384];
static UINTN hn;
static UINT8 chunk[CHUNK];

void *memcpy(void *d, const void *s, UINTN n) { UINT8 *a = d; const UINT8 *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int c, UINTN n) { UINT8 *a = d; while (n--) *a++ = (UINT8)c; return d; }

/* ---- 文本同时进摘要缓冲和屏幕 ---- */
static void emit(char c)
{
    if (hn < sizeof(hdr) - 1) hdr[hn++] = c;
    if (gST->ConOut) {
        CHAR16 w[3];
        if (c == '\n') { w[0] = L'\r'; w[1] = L'\n'; w[2] = 0; }
        else { w[0] = (CHAR16)(unsigned char)c; w[1] = 0; }
        gST->ConOut->OutputString(gST->ConOut, w);
    }
}

static void putnum(u64 v, int base, int width)
{
    char b[32]; int n = 0, i;
    do { int d = (int)(v % (u64)base); b[n++] = (char)(d < 10 ? '0' + d : 'a' + d - 10); v /= (u64)base; } while (v);
    for (i = n; i < width; i++) emit('0');
    while (n) emit(b[--n]);
}

/* ASCII printf：%s %c %d %x %%，宽度可带前导 0（%02x %04x %08x）。数值一律按 u64 取参，调用处自己转型。 */
static void fmt(const char *f, ...)
{
    __builtin_va_list ap;
    __builtin_va_start(ap, f);
    while (*f) {
        int width = 0;
        if (*f != '%') { emit(*f++); continue; }
        f++;
        while (*f >= '0' && *f <= '9') { width = width * 10 + (*f - '0'); f++; }
        switch (*f++) {
        case 's': { const char *s = __builtin_va_arg(ap, const char *); while (*s) emit(*s++); } break;
        case 'c': emit((char)__builtin_va_arg(ap, int)); break;
        case 'd': putnum(__builtin_va_arg(ap, u64), 10, width); break;
        case 'x': putnum(__builtin_va_arg(ap, u64), 16, width); break;
        case '%': emit('%'); break;
        default: break;
        }
    }
    __builtin_va_end(ap);
}

/* ---- 找 ESP：优先认含 \EFI\ubuntu\grubaa64.efi 的卷，退而求其次用第一个能打开的卷。返回已打开的根目录 ---- */
static EFI_FILE_PROTOCOL *open_volume(EFI_HANDLE image)
{
    EFI_LOADED_IMAGE *li = NULL;
    EFI_HANDLE cand[64], *vols = NULL;
    UINTN nc = 0, nv = 0, i;
    EFI_FILE_PROTOCOL *first = NULL;
    EFI_STATUS s = gBS->HandleProtocol(image, &gEfiLoadedImageGuid, (void **)&li);
    if (!EFI_ERROR(s) && li && li->DeviceHandle) cand[nc++] = li->DeviceHandle;
    if (!EFI_ERROR(gBS->LocateHandleBuffer(ByProtocol, &gEfiSfsGuid, NULL, &nv, &vols)) && vols) {
        for (i = 0; i < nv && nc < 64; i++) cand[nc++] = vols[i];
        gBS->FreePool(vols);
    }
    for (i = 0; i < nc; i++) {
        EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs = NULL;
        EFI_FILE_PROTOCOL *root = NULL, *probe = NULL;
        if (EFI_ERROR(gBS->HandleProtocol(cand[i], &gEfiSfsGuid, (void **)&fs)) || !fs) continue;
        if (EFI_ERROR(fs->OpenVolume(fs, &root)) || !root) continue;
        s = root->Open(root, &probe, ESP_MARK, EFI_FILE_MODE_READ, 0);
        if (!EFI_ERROR(s) && probe) { probe->Close(probe); return root; }
        if (!first) first = root; else root->Close(root);
    }
    return first;
}

static UINTN var_len(CHAR16 *name)
{
    UINTN n = 0;
    gRT->GetVariable(name, &gEfiGlobalVarGuid, NULL, &n, NULL);
    return n;
}

static UINTN count_handles(EFI_GUID *guid)
{
    EFI_HANDLE *h = NULL; UINTN n = 0;
    if (EFI_ERROR(gBS->LocateHandleBuffer(ByProtocol, guid, NULL, &n, &h))) return 0;
    if (h) gBS->FreePool(h);
    return n;
}

static void usb_state(void)
{
    EFI_HANDLE *h = NULL; UINTN n = 0, i, got = 0x3FF;
    EFI_STATUS s2;
    UINT8 oem[0x3FF];
    EFI_STATUS s;

    fmt("PCI devices with PciIo:\r\n");
    s = gBS->LocateHandleBuffer(ByProtocol, &gEfiPciIoGuid, NULL, &n, &h);
    if (!EFI_ERROR(s) && h) {
        for (i = 0; i < n; i++) {
            EFI_PCI_IO_PROTOCOL *pci = NULL;
            UINTN seg = 0, bus = 0, dev = 0, fn = 0;
            UINT32 cls = 0, bar0 = 0;
            UINT16 vid = 0, did = 0, cmd = 0;
            if (EFI_ERROR(gBS->HandleProtocol(h[i], &gEfiPciIoGuid, (void **)&pci)) || !pci) continue;
            pci->GetLocation(pci, &seg, &bus, &dev, &fn);
            pci->Pci.Read(pci, EfiPciIoWidthUint16, 0x00, 1, &vid);
            pci->Pci.Read(pci, EfiPciIoWidthUint16, 0x02, 1, &did);
            pci->Pci.Read(pci, EfiPciIoWidthUint16, 0x04, 1, &cmd);
            pci->Pci.Read(pci, EfiPciIoWidthUint32, 0x08, 1, &cls);
            pci->Pci.Read(pci, EfiPciIoWidthUint32, 0x10, 1, &bar0);
            fmt("  %02x:%02x.%x %04x:%04x class %02x%02x%02x cmd=%04x bar0=%08x%s\r\n",
                (u64)bus, (u64)dev, (u64)fn, (u64)vid, (u64)did, (u64)(cls >> 24), (u64)((cls >> 16) & 0xff),
                (u64)((cls >> 8) & 0xff), (u64)cmd, (u64)bar0, (cls >> 24) == 0x0c ? "  <-- USB" : "");
        }
        fmt("  total %d\r\n", (u64)n);
        gBS->FreePool(h); h = NULL;
    } else fmt("  none (status %x)\r\n", (u64)s);

    fmt("USB host controllers (EFI_USB2_HC_PROTOCOL): %d\r\n", (u64)count_handles(&gEfiUsb2HcGuid));

    fmt("USB interfaces (EFI_USB_IO_PROTOCOL):\r\n");
    s = gBS->LocateHandleBuffer(ByProtocol, &gEfiUsbIoGuid, NULL, &n, &h);
    if (!EFI_ERROR(s) && h) {
        for (i = 0; i < n; i++) {
            EFI_USB_IO_PROTOCOL *usb = NULL;
            USB_DEV_DESC dd; USB_IF_DESC id;
            memset(&dd, 0, sizeof(dd)); memset(&id, 0, sizeof(id));
            if (EFI_ERROR(gBS->HandleProtocol(h[i], &gEfiUsbIoGuid, (void **)&usb)) || !usb) continue;
            s = usb->UsbGetDeviceDescriptor(usb, &dd);
            s2 = usb->UsbGetInterfaceDescriptor(usb, &id);
            fmt("  %04x:%04x devclass %02x bcdUSB %04x | if %d class %02x/%02x/%02x%s  (status %x/%x)\r\n",
                (u64)dd.IdVendor, (u64)dd.IdProduct, (u64)dd.DeviceClass, (u64)dd.BcdUSB,
                (u64)id.InterfaceNumber, (u64)id.InterfaceClass, (u64)id.InterfaceSubClass, (u64)id.InterfaceProtocol,
                (id.InterfaceClass == 3 && id.InterfaceSubClass == 1 && id.InterfaceProtocol == 1) ? "  <-- HID boot keyboard" :
                (id.InterfaceClass == 9) ? "  <-- hub" : "", (u64)s, (u64)s2);
        }
        fmt("  total %d\r\n", (u64)n);
        gBS->FreePool(h);
    } else fmt("  none\r\n");

    fmt("SimpleTextIn handles: %d   SimpleTextInEx handles: %d\r\n",
        (u64)count_handles(&gEfiTextInGuid), (u64)count_handles(&gEfiTextInExGuid));
    fmt("ConIn=%d ConOut=%d ErrOut=%d bytes\r\n",
        (u64)var_len(L"ConIn"), (u64)var_len(L"ConOut"), (u64)var_len(L"ErrOut"));
    s = gRT->GetVariable(L"OemConfig", &gOemConfigGuid, NULL, &got, oem);
    if (!EFI_ERROR(s) && got >= 0x3b4)
        fmt("OemConfig: 0x3a6 USB端口=%d (1=打开)  0x3a7 HDD设备=%d  0x3b3 仅支持USB键鼠光驱=%d (1=打开)  0x3a5 显示输出=%d  0x39e 安全启动=%d\r\n",
            (u64)oem[0x3a6], (u64)oem[0x3a7], (u64)oem[0x3b3], (u64)oem[0x3a5], (u64)oem[0x39e]);
    else fmt("OemConfig: not readable (status %x, %d bytes)\r\n", (u64)s, (u64)got);
}

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *systab);

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *systab)
{
    EFI_FILE_PROTOCOL *root, *f = NULL;
    UINTN size, i, total = 0, pos = 0;
    EFI_STATUS s;
    const UINT8 *mem = (const UINT8 *)LOG_BASE;
    CHAR16 *vendor;
    EFI_INPUT_KEY key;

    gST = systab; gBS = systab->BootServices; gRT = systab->RuntimeServices;
    gST->ConOut->Reset(gST->ConOut, FALSE);
    gST->ConOut->ClearScreen(gST->ConOut);

    hn = 0;
    fmt("W510FWLOG1\r\nFirmware: ");
    for (vendor = (CHAR16 *)systab->FirmwareVendor; vendor && *vendor; vendor++) emit((char)*vendor);
    fmt(" rev %08x\r\n", (u64)systab->FirmwareRevision);

    usb_state();

    fmt("RAM 0x42000000 first 64 bytes:");
    for (i = 0; i < 64; i++) { if (i % 16 == 0) fmt("\r\n  "); fmt("%02x ", (u64)mem[i]); }
    fmt("\r\n=====RAM 0x42000000=====\r\n");
    hdr[hn] = 0;

    root = open_volume(image);
    if (!root) {
        fmt("!! no volume with SimpleFileSystem, nothing written\r\n");
    } else {
        s = root->Open(root, &f, OUT_NAME, EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_CREATE, 0);
        if (EFI_ERROR(s)) {
            fmt("!! open \\W510_FWLOG.BIN failed: %x\r\n", (u64)s);
        } else {
            size = hn;
            s = f->Write(f, &size, hdr); total += size;
            while (pos < LOG_SIZE && !EFI_ERROR(s)) {
                UINTN c = LOG_SIZE - pos; if (c > CHUNK) c = CHUNK;
                memcpy(chunk, mem + pos, c);
                size = c; s = f->Write(f, &size, chunk); total += size; pos += c;
            }
            f->Flush(f); f->Close(f);
            fmt("written %d bytes to \\W510_FWLOG.BIN (last status %x)\r\n", (u64)total, (u64)s);
        }
        root->Close(root);
    }

    gST->ConIn->Reset(gST->ConIn, FALSE);
    for (i = WAIT_SEC; i > 0; i--) {
        if (gST->ConIn->ReadKeyStroke(gST->ConIn, &key) == EFI_SUCCESS) break;
        if (i == WAIT_SEC || i % 5 == 0 || i == 1) fmt("%d s to cold reset (any key = now)\r\n", (u64)i);
        gBS->Stall(1000000);
    }
    /* 冷复位优先：旧刷写程序在这台机器上验证过的是冷复位，热复位没试过 */
    gRT->ResetSystem(EfiResetCold, EFI_SUCCESS, 0, NULL);
    gRT->ResetSystem(EfiResetWarm, EFI_SUCCESS, 0, NULL);
    return EFI_SUCCESS;
}
