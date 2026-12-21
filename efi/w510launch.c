/* W510 图形界面的引导器：自己被加载之后，由它去加载 ESP 上的 \EFI\w510\W510UI.EFI 并启动，每一步的返回码写进 \W510_LAUNCH.TXT。
 * 背景（2026-12-03）：图形程序带 101 项基址重定位，被 GRUB 的 chainloader 加载时没留下任何文件就回到了菜单；而不带重定位的
 * 旧程序（fwlog、settimeout）经同一条路能跑。这个引导器自己不含任何重定位（放哪都能跑，GRUB 肯定能加载），由它来分辨：
 *   1. 自己是怎么被加载的（GRUB 传进来的设备路径等）
 *   2. 按固件启动项的做法加载目标：拼出它的完整设备路径，LoadImage(TRUE, 自己, 设备路径, NULL, 0) —— 和按 F2 启动时一样
 *      （这一步失败就退一步：把文件读进内存，像 GRUB 那样不带设备路径交给 LoadImage）
 *   3. 查固件有没有给目标做重定位：读目标 .reloc 的前几项，看它们指向的单元里现在是"相对地址"还是"实际地址"
 *   4. StartImage；目标正常跑完会自己冷复位，回来了（出错）就记下返回码
 *   5. 上面走不通（没加载上，或者固件没做重定位）：备用路 —— 自己把文件里的 PE 摊开到新申请的页里、自己做重定位、
 *      直接调用入口（run_manual）
 *   6. 冷复位，机器回到默认启动项
 * 只写 ESP 根目录的 \W510_LAUNCH.TXT，不碰任何变量。
 */
#include <efi.h>

#define TARGET    L"\\EFI\\w510\\W510UI.EFI"
#define LOG_NAME  L"\\W510_LAUNCH.TXT"
#define ESP_MARK  L"\\EFI\\ubuntu\\grubaa64.efi"
#define MAX_IMAGE (4u << 20)

typedef unsigned long long u64;

static EFI_GUID gEfiSfsGuid = EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID;
static EFI_GUID gEfiLoadedImageGuid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
static EFI_GUID gEfiDevicePathGuid = EFI_DEVICE_PATH_PROTOCOL_GUID;

static EFI_SYSTEM_TABLE *gST;
static EFI_BOOT_SERVICES *gBS;
static EFI_RUNTIME_SERVICES *gRT;
static EFI_HANDLE gImg;
static char hdr[16384];
static UINTN hn;
static EFI_FILE_PROTOCOL *logf;       /* 一直开着的 \W510_LAUNCH.TXT */

void *memcpy(void *d, const void *s, UINTN n) { UINT8 *a = d; const UINT8 *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int c, UINTN n) { UINT8 *a = d; while (n--) *a++ = (UINT8)c; return d; }

static UINTN wlen(const CHAR16 *s) { UINTN n = 0; while (s[n]) n++; return n; }
static UINT16 rd16(const UINT8 *p) { return (UINT16)(p[0] | (p[1] << 8)); }
static UINT32 rd32(const UINT8 *p) { return (UINT32)p[0] | ((UINT32)p[1] << 8) | ((UINT32)p[2] << 16) | ((UINT32)p[3] << 24); }
static UINT64 rd64(const UINT8 *p) { return (UINT64)rd32(p) | ((UINT64)rd32(p + 4) << 32); }

/* ---- 文本进缓冲（写文件时整份写出），同时打到屏幕 ---- */
static void emit(char c)
{
    if (hn < sizeof(hdr) - 1) hdr[hn++] = c;
#ifdef LAUNCH_VERBOSE                  /* 默认不打到屏幕（只写文件）：12-03 用户看到进界面前刷了一屏日志，就是这个 */
    if (gST->ConOut) {
        CHAR16 w[3];
        if (c == '\n') { w[0] = L'\r'; w[1] = L'\n'; w[2] = 0; }
        else { w[0] = (CHAR16)(unsigned char)c; w[1] = 0; }
        gST->ConOut->OutputString(gST->ConOut, w);
    }
#endif
}

static void putnum(u64 v, int base, int width)
{
    char b[32]; int n = 0, i;
    do { int d = (int)(v % (u64)base); b[n++] = (char)(d < 10 ? '0' + d : 'a' + d - 10); v /= (u64)base; } while (v);
    for (i = n; i < width; i++) emit('0');
    while (n) emit(b[--n]);
}

/* ASCII printf：%s %d %x %%，宽度可带前导 0。数值一律按 u64 取参，调用处自己转型。 */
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
        case 'd': putnum(__builtin_va_arg(ap, u64), 10, width); break;
        case 'x': putnum(__builtin_va_arg(ap, u64), 16, width); break;
        case '%': emit('%'); break;
        default: break;
        }
    }
    __builtin_va_end(ap);
}

static void flush(void)
{
    UINTN n = hn;
    if (!logf) return;
    if (!EFI_ERROR(logf->SetPosition(logf, 0))) { logf->Write(logf, &n, hdr); logf->Flush(logf); }
}

#define LOG(...)   do { fmt(__VA_ARGS__); flush(); } while (0)

/* 找 ESP：认根目录下有 grubaa64.efi 的卷。成功返回打开的根目录，*vol 是卷句柄 */
static EFI_FILE_PROTOCOL *open_esp(EFI_HANDLE *vol)
{
    EFI_HANDLE *vols = NULL, found = NULL;
    UINTN nv = 0, i;
    EFI_FILE_PROTOCOL *root = NULL;
    if (vol) *vol = NULL;
    if (EFI_ERROR(gBS->LocateHandleBuffer(ByProtocol, &gEfiSfsGuid, NULL, &nv, &vols)) || !vols) return NULL;
    for (i = 0; i < nv && !root; i++) {
        EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs = NULL;
        EFI_FILE_PROTOCOL *probe = NULL;
        if (EFI_ERROR(gBS->HandleProtocol(vols[i], &gEfiSfsGuid, (void **)&fs)) || !fs) continue;
        if (EFI_ERROR(fs->OpenVolume(fs, &root)) || !root) continue;
        if (!EFI_ERROR(root->Open(root, &probe, ESP_MARK, EFI_FILE_MODE_READ, 0)) && probe) { probe->Close(probe); found = vols[i]; }
        else { root->Close(root); root = NULL; }
    }
    gBS->FreePool(vols);                 /* 句柄要先记下来：这块固件释放内存时会填 0xAF（12-03 真机日志里卷句柄成了 afaf…） */
    if (root && vol) *vol = found;
    return root;
}

/* 把一条设备路径逐节点记下来（类型/子类型/长度；文件节点带文件名） */
static void dump_path(const char *what, const EFI_DEVICE_PATH *dp)
{
    const UINT8 *p = (const UINT8 *)dp;
    int n;
    LOG("%s: %x\r\n", what, (u64)(UINTN)dp);
    if (!dp) return;
    for (n = 0; n < 16; n++) {
        UINTN l = rd16(p + 2), k;
        if (l < 4) { LOG("  node %d: bad length %d\r\n", (u64)n, (u64)l); return; }
        if (p[0] == 0x7f) { LOG("  node %d: END\r\n", (u64)n); return; }
        LOG("  node %d: type %02x/%02x len %d", (u64)n, (u64)p[0], (u64)p[1], (u64)l);
        if (p[0] == 0x04 && p[1] == 0x04)
            for (k = 4; k + 1 < l; k += 2) { if (p[k] || p[k + 1]) emit((char)p[k]); }
        emit('\r'); emit('\n'); flush();
        p += l;
    }
}

/* 查一个已加载镜像的重定位情况：读 .reloc 的前几项，看目标单元里是相对地址还是实际地址。
 * 我们自己的镜像链接时基址是 0，所以没做过重定位的话单元里就是相对地址（小于镜像大小）。
 * 返回：1 = 已重定位，0 = 没重定位，-1 = 镜像没有重定位项 */
static int reloc_report(const UINT8 *base, UINTN size)
{
    UINT32 lfa, rva, rsz, size_img;
    UINT16 magic;
    UINT32 nrva;
    const UINT8 *opt, *dir, *b, *end;
    int blocks = 0, entries = 0, checked = 0, raw = 0, done = 0;
    if (size < 0x40 || !base || base[0] != 'M' || base[1] != 'Z') { LOG("reloc: image does not start with MZ\r\n"); return -1; }
    lfa = rd32(base + 0x3c);
    if ((UINTN)lfa + 140 > size || base[lfa] != 'P' || base[lfa + 1] != 'E') { LOG("reloc: no PE signature (lfa %x)\r\n", (u64)lfa); return -1; }
    opt = base + lfa + 24;
    magic = rd16(opt);
    if (magic != 0x20b) { LOG("reloc: not PE32+ (magic %x)\r\n", (u64)magic); return -1; }
    size_img = rd32(opt + 56);
    nrva = rd32(opt + 108);
    dir = opt + 112;
    LOG("reloc: PE32+ ImageBase %x SizeOfImage %x NumberOfRvaAndSizes %d\r\n", rd64(opt + 24), (u64)size_img, (u64)nrva);
    if (nrva < 6) { LOG("reloc: no relocation directory entry\r\n"); return -1; }
    rva = rd32(dir + 5 * 8); rsz = rd32(dir + 5 * 8 + 4);
    LOG("reloc: directory rva=%x size=%d\r\n", (u64)rva, (u64)rsz);
    if (!rsz || (UINTN)rva + rsz > size) { LOG("reloc: image carries no base relocations\r\n"); return -1; }
    b = base + rva; end = b + rsz;
    while (b + 8 <= end) {
        UINT32 va = rd32(b), sb = rd32(b + 4), o;
        if (sb < 8 || b + sb > end) { LOG("reloc: bad block (size %d) after %d blocks\r\n", (u64)sb, (u64)blocks); break; }
        for (o = 8; o + 2 <= sb; o += 2) {
            UINT16 e = rd16(b + o);
            entries++;
            if ((e >> 12) == 10 && checked < 4) {        /* IMAGE_REL_BASED_DIR64：修 8 字节的绝对地址 */
                UINTN at = (UINTN)base + va + (e & 0xfff);
                UINT64 v = rd64((const UINT8 *)at);
                if (v < size_img) { raw++; LOG("reloc: DIR64 at base+%x holds %x: RAW relative address (loader did NOT relocate)\r\n", (u64)(va + (e & 0xfff)), v); }
                else if (v >= (u64)(UINTN)base && v < (u64)(UINTN)base + size_img) { done++; LOG("reloc: DIR64 at base+%x holds %x: real address (relocated)\r\n", (u64)(va + (e & 0xfff)), v); }
                else LOG("reloc: DIR64 at base+%x holds %x: unexpected\r\n", (u64)(va + (e & 0xfff)), v);
                checked++;
            }
        }
        blocks++;
        b += sb;
    }
    LOG("reloc: %d blocks, %d entries scanned, %d checked (%d relocated, %d raw)\r\n", (u64)blocks, (u64)entries, (u64)checked, (u64)done, (u64)raw);
    return checked ? (raw ? 0 : 1) : -1;
}

/* 写完代码之后让指令缓存跟上：数据缓存按行清到内存，再让指令缓存作废（行长读 CTR_EL0） */
static void sync_caches(void *start, UINTN len)
{
    UINT64 dline, iline, p, end = (UINT64)(UINTN)start + len, ctr;
    __asm__ volatile ("mrs %0, ctr_el0" : "=r"(ctr));
    dline = 16ULL << ((ctr >> 16) & 0xf);
    iline = 16ULL << (ctr & 0xf);
    for (p = (UINT64)(UINTN)start & ~(dline - 1); p < end; p += dline) __asm__ volatile ("dc cvac, %0" :: "r"(p) : "memory");
    __asm__ volatile ("dsb ish" ::: "memory");
    for (p = (UINT64)(UINTN)start & ~(iline - 1); p < end; p += iline) __asm__ volatile ("ic ivau, %0" :: "r"(p) : "memory");
    __asm__ volatile ("dsb ish; isb" ::: "memory");
}

/* 备用路：不靠固件的加载器。把文件里的 PE 摊开到新申请的页里（节按 RVA 就位，没写到的部分清零），自己做基址重定位，
 * 然后直接调用入口。只认 PE32+ / ARM64 / DIR64（我们自己的镜像就这一种）。 */
static EFI_STATUS run_manual(EFI_HANDLE image, const UINT8 *file, UINTN fsize)
{
    UINT32 lfa, nsec, optsize, entry, size_img, size_hdr, rva, rsz, o, k;
    const UINT8 *opt, *sec, *b, *end;
    EFI_PHYSICAL_ADDRESS base = 0;
    EFI_STATUS s;
    UINTN pages;
    EFI_HANDLE h = image;

    if (fsize < 0x40 || !file || file[0] != 'M' || file[1] != 'Z') return EFI_LOAD_ERROR;
    lfa = rd32(file + 0x3c);
    if ((UINTN)lfa + 140 > fsize || file[lfa] != 'P' || file[lfa + 1] != 'E' || rd16(file + lfa + 4) != 0xaa64) return EFI_LOAD_ERROR;
    nsec = rd16(file + lfa + 6); optsize = rd16(file + lfa + 20);
    opt = file + lfa + 24;
    if (rd16(opt) != 0x20b || rd32(opt + 108) < 6) return EFI_LOAD_ERROR;
    entry = rd32(opt + 16); size_img = rd32(opt + 56); size_hdr = rd32(opt + 60);
    rva = rd32(opt + 112 + 5 * 8); rsz = rd32(opt + 112 + 5 * 8 + 4);
    if (!size_img || !entry || entry >= size_img) return EFI_LOAD_ERROR;

    pages = EFI_SIZE_TO_PAGES(size_img);
    s = gBS->AllocatePages(AllocateAnyPages, EfiLoaderCode, pages, &base);
    if (EFI_ERROR(s)) { LOG("manual: AllocatePages(%d pages) -> %x\r\n", (u64)pages, (u64)s); return s; }
    memset((void *)(UINTN)base, 0, pages * EFI_PAGE_SIZE);
    memcpy((void *)(UINTN)base, file, size_hdr < fsize ? size_hdr : fsize);
    sec = opt + optsize;
    for (k = 0; k < nsec; k++) {
        const UINT8 *sh = sec + 40 * k;
        UINT32 va = rd32(sh + 12), rawsz = rd32(sh + 16), ptr = rd32(sh + 20);
        if (rawsz && va + rawsz <= size_img && (UINTN)ptr + rawsz <= fsize)
            memcpy((void *)(UINTN)(base + va), file + ptr, rawsz);
    }
    if (rsz) {
        int n = 0;                                  /* 镜像的 ImageBase 是 0，所以每个绝对地址加上新基址就够了 */
        if ((UINTN)rva + rsz > size_img) { LOG("manual: bad reloc directory\r\n"); return EFI_LOAD_ERROR; }
        b = (const UINT8 *)(UINTN)base + rva; end = b + rsz;
        while (b + 8 <= end) {
            UINT32 va = rd32(b), sb = rd32(b + 4);
            if (sb < 8 || b + sb > end) { LOG("manual: bad reloc block\r\n"); return EFI_LOAD_ERROR; }
            for (o = 8; o + 2 <= sb; o += 2) {
                UINT16 e = rd16(b + o);
                if ((e >> 12) == 10) { UINT64 *fix = (UINT64 *)(UINTN)(base + va + (e & 0xfff)); *fix += (UINT64)(UINTN)base; n++; }
                else if ((e >> 12) != 0) { LOG("manual: unsupported reloc type %d\r\n", (u64)(e >> 12)); return EFI_LOAD_ERROR; }
            }
            b += sb;
        }
        LOG("manual: applied %d relocations, base %x\r\n", (u64)n, (u64)base);
    }
    sync_caches((void *)(UINTN)base, size_img);
    /* 子程序拿这个句柄去问"我自己是怎么被加载的"会问不到，这没关系（它认 ESP 不靠这个）；给个干净的空句柄 */
    {
        static EFI_GUID dummy_guid = { 0x6B29FC3A, 0x9647, 0x4C11, { 0x9E, 0x0A, 0x5D, 0x11, 0x44, 0x0B, 0x21, 0x37 } };
        EFI_HANDLE fresh = NULL;
        if (!EFI_ERROR(gBS->InstallProtocolInterface(&fresh, &dummy_guid, EFI_NATIVE_INTERFACE, NULL)) && fresh) h = fresh;
    }
    LOG("manual: calling entry at base+%x with handle %x\r\n", (u64)entry, (u64)(UINTN)h);
    s = ((EFI_STATUS (*)(EFI_HANDLE, EFI_SYSTEM_TABLE *))(UINTN)(base + entry))(h, gST);
    LOG("manual: entry returned %x\r\n", (u64)s);
    return s;
}

/* ---- 固件区（FV2 协议）----
 * EFI_FIRMWARE_VOLUME2_PROTOCOL 的布局照 edk2-stable201903 的 MdePkg/Include/Protocol/FirmwareVolume2.h（gui/edk2_ref/ 有原件）：
 * GetVolumeAttributes / SetVolumeAttributes / ReadFile / ReadSection / WriteFile / GetNextFile / KeySize / ParentHandle / GetInfo / SetInfo
 * GetNextFile 只枚举 FREEFORM 类型的文件（PI 规范如此），所以"枚举到几个"不代表固件区里只有几个；按 GUID 的 ReadFile 什么类型都能读。
 * 12-03 的两个事实：ReadFile(我们的 GUID) 成功（固件区的底层认识这个文件）；LoadImage(光秃秃的 FvFile 节点) 返回 NOT_FOUND。
 * 原 Setup 的启动项 Boot0004 的设备路径是 [MemMap(内层固件区的内存范围)][FvFile(GUID)][End]——这台固件的 LoadImage 要先说明是哪个固件区。 */
typedef struct {
    void *get_attrs, *set_attrs, *read_file, *read_section, *write_file, *get_next_file;
    UINT32 key_size, pad0;
    void *parent, *get_info, *set_info;
} fv2_t;
typedef EFI_STATUS (EFIAPI *fv2_get_attrs_t)(void *This, UINT32 *FvAttributes);
typedef EFI_STATUS (EFIAPI *fv2_next_t)(void *This, void *Key, UINT8 *FileType, EFI_GUID *NameGuid, UINT8 *Attributes, UINTN *Size);
typedef EFI_STATUS (EFIAPI *fv2_read_t)(void *This, const EFI_GUID *NameGuid, void **Buffer, UINTN *BufferSize, UINT8 *FoundType,
                                        UINT8 *FileAttributes, UINT32 *AuthenticationStatus);
/* d0c9c04a-e796-4c48-9d52-9e0ced394f4b = ByoUiApp（原 Setup，和我们的文件在同一个固件区里）；9049f6cc-e001-4297-be1b-2d4bb03a905d = 我们的 */
static const UINT8 guid_byo[16] = {0x4A, 0xC0, 0xC9, 0xD0, 0x96, 0xE7, 0x48, 0x4C, 0x9D, 0x52, 0x9E, 0x0C, 0xED, 0x39, 0x4F, 0x4B};
static const UINT8 guid_ours[16] = {0xCC, 0xF6, 0x49, 0x90, 0x01, 0xE0, 0x97, 0x42, 0xBE, 0x1B, 0x2D, 0x4B, 0xB0, 0x3A, 0x90, 0x5D};
static EFI_HANDLE fv_ours;            /* ReadFile 得出我们文件的那个固件区句柄 */

/* 列出每个固件区：枚举（只有 FREEFORM）、ReadFile(ByoUiApp)、ReadFile(我们)；记下含我们文件的句柄 */
static void fv_diag(void)
{
    static EFI_GUID fv2_guid = { 0x220e73b6, 0x6bdb, 0x4413, { 0x84, 0x05, 0xb9, 0x74, 0xb1, 0x08, 0x61, 0x9a } };
    static UINT8 key[256];
    EFI_HANDLE *hs = NULL;
    UINTN n = 0, i, total, fsize, rs1 = 0, rs2 = 0;
    EFI_STATUS s, s1, s2;
    fv2_t *fv;
    fv_ours = NULL;
    LOG("fvd: FV2 handles -> %x, %d\r\n", (u64)gBS->LocateHandleBuffer(ByProtocol, &fv2_guid, NULL, &n, &hs), (u64)n);
    for (i = 0; hs && i < n && i < 12; i++) {
        EFI_DEVICE_PATH *fdp = NULL;
        fv = NULL;
        if (EFI_ERROR(gBS->HandleProtocol(hs[i], &fv2_guid, (void **)&fv)) || !fv) continue;
        UINT32 attr = 0, auth = 0;
        UINT8 ftype = 0, fattr = 0;
        EFI_GUID g;
        int count = 0;
        ((fv2_get_attrs_t)fv->get_attrs)(fv, &attr);
        for (int k = 0; k < 256; k++) key[k] = 0;
        total = 0;
        while (count < 600) {
            s = ((fv2_next_t)fv->get_next_file)(fv, key, &ftype, &g, &fattr, &fsize);
            if (EFI_ERROR(s)) break;
            count++;
            total += (fsize + 7) & ~(UINTN)7;
        }
        fsize = 0; ftype = 0;
        s1 = ((fv2_read_t)fv->read_file)(fv, (const EFI_GUID *)guid_byo, NULL, &fsize, &ftype, &fattr, &auth); rs1 = fsize;
        fsize = 0; ftype = 0;
        s2 = ((fv2_read_t)fv->read_file)(fv, (const EFI_GUID *)guid_ours, NULL, &fsize, &ftype, &fattr, &auth); rs2 = fsize;
        if (!EFI_ERROR(s2) && !fv_ours) fv_ours = hs[i];
        LOG("fvd: FV#%d handle %x attrs %08x: %d freeform files (%d bytes); ByoUiApp ReadFile -> %x (%d bytes); W510Ui ReadFile -> %x (%d bytes)\r\n",
            (u64)i, (u64)(UINTN)hs[i], (u64)attr, (u64)count, (u64)total, (u64)s1, (u64)rs1, (u64)s2, (u64)rs2);
        if (!EFI_ERROR(gBS->HandleProtocol(hs[i], &gEfiDevicePathGuid, (void **)&fdp)) && fdp) dump_path("fvd:      its device path", fdp);
        else LOG("fvd:      no device path on this handle -> %x\r\n", (u64)gBS->HandleProtocol(hs[i], &gEfiDevicePathGuid, (void **)&fdp));
    }
    if (hs) gBS->FreePool(hs);
}

/* 按原 Setup 启动项的格式拼设备路径：[固件区句柄的设备路径（去掉结束节点）][FvFile(我们的 GUID)][End]。
 * 成功返回 1，*out 是新申请的内存 */
static int build_fv_file_path(UINT8 **out)
{
    EFI_DEVICE_PATH *fdp = NULL;
    const UINT8 *q;
    UINT8 *p = NULL;
    UINTN base = 0;
    *out = NULL;
    if (!fv_ours) return 0;
    if (EFI_ERROR(gBS->HandleProtocol(fv_ours, &gEfiDevicePathGuid, (void **)&fdp)) || !fdp) { LOG("fvpath: the FV handle has no device path\r\n"); return 0; }
    for (q = (const UINT8 *)fdp;; q += rd16(q + 2)) {
        UINTN l = rd16(q + 2);
        if (l < 4 || base + l > 4096) { LOG("fvpath: bad FV device path\r\n"); return 0; }
        if (q[0] == 0x7f) break;
        base += l;
    }
    if (EFI_ERROR(gBS->AllocatePool(EfiLoaderData, base + 24, (void **)&p)) || !p) return 0;
    memset(p, 0, base + 24);
    memcpy(p, fdp, base);
    p[base] = 0x04; p[base + 1] = 0x06; p[base + 2] = 20;      /* MEDIA_DEVICE_PATH / MEDIA_PIWG_FW_FILE_DP，长度 20 */
    memcpy(p + base + 4, guid_ours, 16);
    p[base + 20] = 0x7f; p[base + 21] = 0xff; p[base + 22] = 4;  /* END_ENTIRE_DEVICE_PATH，长度 4 */
    *out = p;
    return 1;
}

/* 把目标文件整个读进内存。成功返回 1 */
static int read_target(UINT8 **buf, UINTN *len)
{
    EFI_FILE_PROTOCOL *root = open_esp(NULL), *f = NULL;
    UINT8 *b = NULL;
    UINTN n = MAX_IMAGE;
    int ok = 0;
    *buf = NULL; *len = 0;
    if (!root) return 0;
    if (!EFI_ERROR(root->Open(root, &f, TARGET, EFI_FILE_MODE_READ, 0)) && f) {
        if (!EFI_ERROR(gBS->AllocatePool(EfiLoaderData, MAX_IMAGE, (void **)&b)) && b) {
            EFI_STATUS s = f->Read(f, &n, b);
            LOG("launcher: read target file -> %x, %d bytes\r\n", (u64)s, (u64)n);
            if (!EFI_ERROR(s) && n) { *buf = b; *len = n; ok = 1; }
        }
        if (!ok && b) gBS->FreePool(b);
        f->Close(f);
    }
    root->Close(root);
    return ok;
}

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *systab)
{
    EFI_FILE_PROTOCOL *root, *old = NULL;
    EFI_HANDLE vol = NULL, child = NULL;
    EFI_LOADED_IMAGE *me = NULL, *ci = NULL;
    EFI_DEVICE_PATH *vdp = NULL, *mydp = NULL;
    const UINT8 *p;
    UINT8 *path = NULL, *tbuf = NULL;
    UINTN vlen = 0, fn, file_node, total, tlen = 0;
    EFI_STATUS s;
    CHAR16 *ed = NULL;
    UINTN es = 0;
    int reloc_state = -1;

    gST = systab; gBS = systab->BootServices; gRT = systab->RuntimeServices; gImg = image;

    /* 1. 找 ESP，打开日志文件（之后每记一行就落盘） */
    root = open_esp(&vol);
    if (root) {
        if (!EFI_ERROR(root->Open(root, &old, LOG_NAME, EFI_FILE_MODE_READ, 0)) && old) old->Delete(old);
        s = root->Open(root, &logf, LOG_NAME, EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_CREATE, 0);
        root->Close(root);
        if (EFI_ERROR(s)) logf = NULL;
    }
    LOG("launcher: entry; esp volume %x, log file %s\r\n", (u64)(UINTN)vol, logf ? "open" : "NOT OPEN");
    s = gBS->HandleProtocol(image, &gEfiLoadedImageGuid, (void **)&me);
    if (!EFI_ERROR(s) && me)
        LOG("launcher: self base=%x size=%x device=%x filepath=%x loadopts=%d\r\n", (u64)(UINTN)me->ImageBase, (u64)me->ImageSize,
            (u64)(UINTN)me->DeviceHandle, (u64)(UINTN)me->FilePath, (u64)me->LoadOptionsSize);
    else LOG("launcher: no LoadedImage for self: %x\r\n", (u64)s);
    if (!EFI_ERROR(gBS->HandleProtocol(image, &gEfiDevicePathGuid, (void **)&mydp)) && mydp) dump_path("launcher: own device path", mydp);
    if (me && me->FilePath) dump_path("launcher: own file path", (EFI_DEVICE_PATH *)me->FilePath);

#ifndef FORCE_MANUAL
    fv_diag();                        /* 先把固件眼里的固件区记下来（12-03：LoadImage(FvFile) 找不到刷进去的文件） */
    /* 2a. 固件区里的图形程序（做进固件的那个 FFS 文件）。设备路径要照原 Setup 启动项的格式：
     *     [固件区的设备路径][FvFile(9049f6cc-e001-4297-be1b-2d4bb03a905d)][End]，光给 FvFile 会 NOT_FOUND（见上面的说明）。
     *     先只验证能不能加载，不启动（DISCOVERY 构建里启动）。 */
    {
        UINT8 *fvp = NULL;
        EFI_LOADED_IMAGE *ci = NULL;
        if (!build_fv_file_path(&fvp)) { s = EFI_NOT_FOUND; LOG("launcher: cannot build an FV path for the firmware copy\r\n"); }
        else {
            dump_path("launcher: firmware copy path", (EFI_DEVICE_PATH *)fvp);
            s = gBS->LoadImage(TRUE, image, (EFI_DEVICE_PATH *)fvp, NULL, 0, &child);
            LOG("launcher: LoadImage(FV path + FvFile) -> %x, handle %x\r\n", (u64)s, (u64)(UINTN)child);
            if (!EFI_ERROR(s) && !EFI_ERROR(gBS->HandleProtocol(child, &gEfiLoadedImageGuid, (void **)&ci)) && ci) {
                LOG("launcher: firmware copy loaded: base=%x size=%x\r\n", (u64)(UINTN)ci->ImageBase, (u64)ci->ImageSize);
                reloc_report((const UINT8 *)ci->ImageBase, ci->ImageSize);
            }
            gBS->FreePool(fvp);
        }
#ifdef DISCOVERY
        if (!EFI_ERROR(s)) {
            LOG("launcher: DISCOVERY: starting the firmware copy\r\n");
            s = gBS->StartImage(child, &es, &ed);
            LOG("launcher: firmware copy returned: %x\r\n", (u64)s);
        }
#endif
        if (!EFI_ERROR(s)) { gBS->UnloadImage(child); child = NULL; s = EFI_NOT_FOUND; }   /* 诊断运行：不启动，继续走 ESP */
    }
    if (EFI_ERROR(s)) {
    /* 2. 目标：拼它的完整设备路径（卷的设备路径去掉结束节点 + 文件节点 + 结束节点），按固件启动项的做法加载 */
    if (!vol || EFI_ERROR(gBS->HandleProtocol(vol, &gEfiDevicePathGuid, (void **)&vdp)) || !vdp) { LOG("launcher: no device path for the ESP volume\r\n"); goto manual; }
    dump_path("launcher: ESP volume path", vdp);
    for (p = (const UINT8 *)vdp;; p += rd16(p + 2)) {
        UINTN l = rd16(p + 2);
        if (l < 4 || vlen + l > 4096) { LOG("launcher: bad volume device path\r\n"); goto manual; }
        if (p[0] == 0x7f) break;
        vlen += l;
    }
    fn = wlen(TARGET) + 1; file_node = 4 + 2 * fn; total = vlen + file_node + 4;
    if (EFI_ERROR(gBS->AllocatePool(EfiLoaderData, total, (void **)&path)) || !path) { LOG("launcher: out of memory\r\n"); goto manual; }
    memset(path, 0, total);
    memcpy(path, vdp, vlen);
    path[vlen] = 0x04; path[vlen + 1] = 0x04;                         /* MEDIA_DEVICE_PATH / MEDIA_FILEPATH_DP */
    path[vlen + 2] = (UINT8)file_node; path[vlen + 3] = (UINT8)(file_node >> 8);
    memcpy(path + vlen + 4, TARGET, 2 * fn);
    path[vlen + file_node] = 0x7f; path[vlen + file_node + 1] = 0xff;  /* END_ENTIRE_DEVICE_PATH，长度 4 */
    path[vlen + file_node + 2] = 4;
    LOG("launcher: target device path %d bytes (volume %d + file node %d)\r\n", (u64)total, (u64)vlen, (u64)file_node);
    dump_path("launcher: target path", (EFI_DEVICE_PATH *)path);

    s = gBS->LoadImage(TRUE, image, (EFI_DEVICE_PATH *)path, NULL, 0, &child);
    LOG("launcher: LoadImage(device path) -> %x, handle %x\r\n", (u64)s, (u64)(UINTN)child);
    if (EFI_ERROR(s) && read_target(&tbuf, &tlen)) {
        /* 退一步：像 GRUB 那样把文件读进内存、不带设备路径交给 LoadImage */
        s = gBS->LoadImage(FALSE, image, NULL, tbuf, tlen, &child);
        LOG("launcher: LoadImage(memory buffer, no device path) -> %x, handle %x\r\n", (u64)s, (u64)(UINTN)child);
    }
    if (EFI_ERROR(s)) goto manual;
    }                               /* 固件区里没有（还没刷进去）：上面从 ESP 加载的结果继续往下走 */

    /* 3. 目标加载进来了：看它被放到了哪、重定位做了没有 */
    s = gBS->HandleProtocol(child, &gEfiLoadedImageGuid, (void **)&ci);
    if (!EFI_ERROR(s) && ci) {
        LOG("launcher: target loaded: base=%x size=%x device=%x filepath=%x\r\n", (u64)(UINTN)ci->ImageBase, (u64)ci->ImageSize,
            (u64)(UINTN)ci->DeviceHandle, (u64)(UINTN)ci->FilePath);
        reloc_state = reloc_report((const UINT8 *)ci->ImageBase, ci->ImageSize);
    } else LOG("launcher: no LoadedImage on target: %x\r\n", (u64)s);

    /* 4. 固件把重定位做对了才让它启动：没做的话启动它只会崩。它正常跑完会自己冷复位；回到这里就是它出错了 */
    if (reloc_state != 0) {
        LOG("launcher: starting target through the firmware\r\n");
        s = gBS->StartImage(child, &es, &ed);
        LOG("launcher: target returned: %x (exit data %d bytes)\r\n", (u64)s, (u64)es);
        if (ed && es) { UINTN k; LOG("launcher: exit text: "); for (k = 0; k + 1 < es; k += 2) emit((char)ed[k]); emit('\r'); emit('\n'); flush(); }
    } else LOG("launcher: firmware did not relocate the target; not starting it through the firmware\r\n");
manual:
#endif

    /* 5. 备用路：自己把目标摊开到内存、自己做重定位、直接调用入口 */
    if (!tbuf && !read_target(&tbuf, &tlen)) LOG("launcher: cannot read the target file\r\n");
    if (tbuf) {
        LOG("launcher: manual path with %d bytes\r\n", (u64)tlen);
        s = run_manual(image, tbuf, tlen);
    }

    /* 6. 收尾：冷复位，机器回到默认启动项 */
    LOG("launcher: done; cold reset\r\n");
    gBS->Stall(2000000);
    gRT->ResetSystem(EfiResetCold, EFI_SUCCESS, 0, NULL);
    gRT->ResetSystem(EfiResetWarm, EFI_SUCCESS, 0, NULL);
    return EFI_SUCCESS;
}
