/* W510x：把 EFI 全局变量 Timeout 改成指定值（默认 5 秒），让固件启动时等一下 F2 再引导。
 *
 * 由 GRUB chainloader 启动，运行在退出启动服务之前。只做三件事：读旧值、写新值、回读。
 * 结果写到 ESP 根目录 \W510_SETVAR.TXT（这台机器在 GRUB 阶段固件的显示控制台可能是空的，屏幕上未必看得见），
 * 停留十几秒后冷复位，回到默认启动项。要改回去：-DTIMEOUT=0 再跑一次。
 *
 * Timeout 是 UINT16（edk2 IntelFrameworkPkg BdsLibGetTimeout），这台机器上属性 NV|BS|RT、值 0。
 * 系统 Linux 带 efi=noruntime，改不了 EFI 变量，所以只能在引导阶段写。
 */
#include <efi.h>

#define OUT_NAME   L"\\W510_SETVAR.TXT"
#define ESP_MARK   L"\\EFI\\ubuntu\\grubaa64.efi"
#define VAR_NAME   L"Timeout"
#ifndef TIMEOUT
#define TIMEOUT    5           /* 秒；0 = 不等 */
#endif
#ifndef WAIT_SEC
#define WAIT_SEC   15
#endif

static EFI_GUID gEfiGlobalVarGuid = { 0x8BE4DF61, 0x93CA, 0x11D2, { 0xAA, 0x0D, 0x00, 0xE0, 0x98, 0x03, 0x2B, 0x8C } };
static EFI_GUID gEfiSfsGuid = EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID;
static EFI_GUID gEfiLoadedImageGuid = EFI_LOADED_IMAGE_PROTOCOL_GUID;

static EFI_SYSTEM_TABLE *gST;
static EFI_BOOT_SERVICES *gBS;
static EFI_RUNTIME_SERVICES *gRT;
static char hdr[4096];
static UINTN hn;

typedef unsigned long long u64;

void *memcpy(void *d, const void *s, UINTN n) { UINT8 *a = d; const UINT8 *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int c, UINTN n) { UINT8 *a = d; while (n--) *a++ = (UINT8)c; return d; }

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

static void putnum(u64 v, int base)
{
    char b[32]; int n = 0;
    do { int d = (int)(v % (u64)base); b[n++] = (char)(d < 10 ? '0' + d : 'a' + d - 10); v /= (u64)base; } while (v);
    while (n) emit(b[--n]);
}

/* ASCII printf：%s %d %x %%；数值一律按 u64 取参，调用处自己转型（同 fwlog.c） */
static void fmt(const char *f, ...)
{
    __builtin_va_list ap;
    __builtin_va_start(ap, f);
    while (*f) {
        if (*f != '%') { emit(*f++); continue; }
        f++;
        switch (*f++) {
        case 's': { const char *s = __builtin_va_arg(ap, const char *); while (*s) emit(*s++); } break;
        case 'd': putnum(__builtin_va_arg(ap, u64), 10); break;
        case 'x': putnum(__builtin_va_arg(ap, u64), 16); break;
        case '%': emit('%'); break;
        default: break;
        }
    }
    __builtin_va_end(ap);
}

/* 找 ESP：优先认含 \EFI\ubuntu\grubaa64.efi 的卷（同 fwlog.c） */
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

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *systab);

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *systab)
{
    EFI_FILE_PROTOCOL *root, *f = NULL;
    UINTN size, i;
    UINT32 attrs = EFI_VARIABLE_NON_VOLATILE | EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS;
    UINT16 before = 0, after = 0, value = TIMEOUT;
    UINT8 before_size = 0, after_size = 0;
    EFI_STATUS s, s0, s1, s2;

    gST = systab; gBS = systab->BootServices; gRT = systab->RuntimeServices;
    if (gST->ConOut) { gST->ConOut->Reset(gST->ConOut, FALSE); gST->ConOut->ClearScreen(gST->ConOut); }

    /* 1. 旧值（变量不存在就按上面的默认属性新建） */
    size = sizeof(before);
    s0 = gRT->GetVariable(VAR_NAME, &gEfiGlobalVarGuid, &attrs, &size, &before);
    if (!EFI_ERROR(s0)) before_size = (UINT8)size;

    /* 2. 写新值，沿用原有属性 */
    s1 = gRT->SetVariable(VAR_NAME, &gEfiGlobalVarGuid, attrs, sizeof(value), &value);

    /* 3. 回读 */
    size = sizeof(after);
    s2 = gRT->GetVariable(VAR_NAME, &gEfiGlobalVarGuid, &attrs, &size, &after);
    if (!EFI_ERROR(s2)) after_size = (UINT8)size;

    hn = 0;
    fmt("W510SETVAR1\r\nTimeout: before=%d (status %x, %d bytes)\r\nset to %d: status %x\r\nread back: %d (status %x, %d bytes, attrs %x)\r\n",
        (u64)before, (u64)s0, (u64)before_size, (u64)value, (u64)s1, (u64)after, (u64)s2, (u64)after_size, (u64)attrs);
    hdr[hn] = 0;

    root = open_volume(image);
    if (!root) {
        fmt("!! no volume with SimpleFileSystem, result not written\r\n");
    } else {
        s = root->Open(root, &f, OUT_NAME, EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_CREATE, 0);
        if (EFI_ERROR(s)) {
            fmt("!! open \\W510_SETVAR.TXT failed: %x\r\n", (u64)s);
        } else {
            size = hn;
            s = f->Write(f, &size, hdr);
            f->Flush(f); f->Close(f);
            fmt("written %d bytes to \\W510_SETVAR.TXT (status %x)\r\n", (u64)size, (u64)s);
        }
        root->Close(root);
    }

    if (gST->ConIn) gST->ConIn->Reset(gST->ConIn, FALSE);
    for (i = WAIT_SEC; i > 0; i--) {
        EFI_INPUT_KEY key;
        if (gST->ConIn->ReadKeyStroke(gST->ConIn, &key) == EFI_SUCCESS) break;
        if (i == WAIT_SEC || i % 5 == 0 || i == 1) fmt("%d s to cold reset\r\n", (u64)i);
        gBS->Stall(1000000);
    }
    gRT->ResetSystem(EfiResetCold, EFI_SUCCESS, 0, NULL);
    gRT->ResetSystem(EfiResetWarm, EFI_SUCCESS, 0, NULL);
    return EFI_SUCCESS;
}
