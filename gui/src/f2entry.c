/* 开机按 F2 进本界面 / 从本界面进原 Setup。
 *
 * 固件的做法（2026-12-03 从真机 NVRAM 读数核实，两个热键都对得上）：
 *   Key0001 = {KeyData 0x40000000, BootOptionCrc, BootOption = 4, Keys = [F2(0x000C)]}，
 *   BootOptionCrc 等于 Boot0004 整块数据的标准 CRC-32；Boot0004 是"应用类、隐藏"的启动项（属性 0x109），
 *   设备路径是 FvFile(ByoUiApp d0c9c04a-e796-4c48-9d52-9e0ced394f4b)。
 *
 * 这里的做法：不动 Boot0004。新建一个同样属性的 Boot#### 指向 ESP 上的 \EFI\w510\W510UI.EFI，
 * 只把 Key0001 改成指向它。改之前把 Key0001 的原始内容备份到 \EFI\w510\Key0001.orig，恢复时原样写回。
 * 顺序是：先建启动项 → 回读算校验值 → 备份 Key0001 并回读核对 → 最后才改 Key0001。
 * 前面任何一步失败，F2 的指向都没变。
 */
#include "w510.h"
#include "fsutil.h"
#include "f2entry.h"

#ifndef F2_ORIGINAL_SETUP_BOOT
#define F2_ORIGINAL_SETUP_BOOT 4          /* 原 Setup（ByoUiApp）所在的启动项编号；QEMU 测试时用 -D 改成 1 */
#endif
#define F2_APP_FILE      L"\\EFI\\w510\\W510UI.EFI"
#define F2_BACKUP_FILE   L"\\EFI\\w510\\Key0001.orig"
#define F2_SCAN_F2       0x000Cu
#define BOOT_ATTRS       0x109u           /* ACTIVE | HIDDEN | CATEGORY_APP：和原机的 Boot0004 一样，不出现在启动菜单里 */
#define VAR_ATTRS        (EFI_VARIABLE_NON_VOLATILE | EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS)
#define KEY_MAX          64               /* EFI_KEY_OPTION 可能带多个键，按最多 64 字节留余量 */

static EFI_GUID gv_guid = EFI_GLOBAL_VARIABLE;
static EFI_GUID dp_guid = EFI_DEVICE_PATH_PROTOCOL_GUID;
static EFI_GUID li_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
static CHAR16 boot_desc[] = L"W510 设置界面";
static CHAR16 key_name[] = L"Key0001";

#ifdef F2_TARGET_FV
/* 目标是做进固件的那份（FFS 文件 W510Ui，GUID 9049f6cc-e001-4297-be1b-2d4bb03a905d）。
 * 这台固件的 LoadImage 要先说明是哪个固件区：原 Setup 的 Boot0004 设备路径是
 * [MemMap(内层固件区的内存范围)][FvFile(GUID)][End]（12-03 从 NVRAM 核实），光给 FvFile 会返回 NOT_FOUND。
 * 所以启动项照这个格式拼：按 GUID 找到读得出这个文件的固件区句柄，取它的设备路径，接上 FvFile。
 * EFI_FIRMWARE_VOLUME2_PROTOCOL 的布局照 edk2-stable201903 的 MdePkg/Include/Protocol/FirmwareVolume2.h（gui/edk2_ref/ 有原件）。
 * MemMap 里的地址是这一次开机固件区在内存里的位置；固件重做、固件区大小变了它就过期了，到时重新"改为本界面"一次。 */
static const u8 fv_app_guid[16] = {0xCC, 0xF6, 0x49, 0x90, 0x01, 0xE0, 0x97, 0x42, 0xBE, 0x1B, 0x2D, 0x4B, 0xB0, 0x3A, 0x90, 0x5D};
static EFI_GUID fv2_guid = { 0x220E73B6, 0x6BDB, 0x4413, { 0x84, 0x05, 0xB9, 0x74, 0xB1, 0x08, 0x61, 0x9A } };
typedef struct {                       /* 函数指针之后是 KeySize（4 字节 + 4 字节对齐）、ParentHandle、GetInfo、SetInfo */
    void *get_attrs, *set_attrs, *read_file, *read_section, *write_file, *get_next_file;
    u32 key_size, pad0;
    void *parent, *get_info, *set_info;
} fv2_t;
typedef EFI_STATUS (EFIAPI *fv2_read_t)(void *This, const EFI_GUID *NameGuid, void **Buffer, UINTN *BufferSize,
                                        u8 *FoundType, u8 *FileAttributes, u32 *AuthenticationStatus);
#define ESP_MARK L"\\EFI\\ubuntu\\grubaa64.efi"     /* 备份文件放 ESP：认 ESP 不靠 W510UI.EFI（做进固件的那份不需要它） */
#else
#define ESP_MARK F2_APP_FILE
#endif

/* 热键变量 EFI_KEY_OPTION 的单键形式（14 字节） */
/* 必须 packed：不加的话编译器会在末尾补 2 字节，sizeof 变成 16，固件会拒收（Key#### 只能是 10+4n 字节） */
typedef struct __attribute__((packed)) { u32 key_data, crc; u16 boot_option; u16 scan, ch; } key_opt_t;
_Static_assert(sizeof(key_opt_t) == 14, "EFI_KEY_OPTION 单键形式是 14 字节");

static char errbuf[160];

enum { FE_BUILD = 1, FE_PATH, FE_MEM, FE_NO_FREE, FE_WRITE_BOOT, FE_READ_BACK, FE_OPEN_ESP, FE_BACKUP,
       FE_RESTORE_NOBACKUP, FE_RESTORE_BAD, FE_RESTORE_DEL, FE_RESTORE_WRITE, FE_RESTORE_VERIFY,
       FE_ORIG_READ, FE_ORIG_FORMAT, FE_ORIG_LOAD, FE_WRITE_KEY };

/* 串口控制台显示不了中文，日志里带上 ASCII 代号 */
static void ferr(int code, const char *text)
{
    int i;
    for (i = 0; text[i] && i < (int)sizeof(errbuf) - 1; i++) errbuf[i] = text[i];
    errbuf[i] = 0;
    logf("f2: fail[%d]: %s", (s64)code, text);
}

/* 文字 + 状态码 */
static void ferrf(int code, u64 status, const char *text)
{
    ferr(code, text);
    logf("f2: fail[%d]: status %x", (s64)code, status);
}

const char *f2_error(void) { return errbuf; }

static u16 get16(const u8 *p) { return (u16)(p[0] | (p[1] << 8)); }
static u32 get32(const u8 *p) { return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24); }
static void put16(u8 *p, u16 v) { p[0] = (u8)v; p[1] = (u8)(v >> 8); }
static void put32(u8 *p, u32 v) { put16(p, (u16)v); put16(p + 2, (u16)(v >> 16)); }
static int wlen(const CHAR16 *s) { int n = 0; while (s[n]) n++; return n; }

/* "Boot0005" 这样的变量名：ASCII 一份给日志和错误信息用，宽字符一份给固件 */
static void var_name(char *ascii, CHAR16 *wide, u16 num)
{
    char *a = fmt("Boot%04X", (u64)num);
    int i;
    for (i = 0; a && a[i] && i < 15; i++) { ascii[i] = a[i]; wide[i] = (CHAR16)a[i]; }
    ascii[i] = 0;
    wide[i] = 0;
    free(a);
}

/* 读一个全局变量到 malloc 的内存 */
static int read_var(const CHAR16 *name, u8 **data, ulong *len)
{
    UINTN n = 0;
    CHAR16 *nm = (CHAR16 *)(ulong)name;          /* 协议声明不带 const */
    EFI_STATUS s = RT->GetVariable(nm, &gv_guid, NULL, &n, NULL);
    if (s != EFI_BUFFER_TOO_SMALL || n == 0 || n > 0x10000) return 0;
    u8 *buf = zalloc((ulong)n);
    s = RT->GetVariable(nm, &gv_guid, NULL, &n, buf);
    if (EFI_ERROR(s)) { free(buf); return 0; }
    *data = buf;
    *len = (ulong)n;
    return 1;
}

/* 读 Key0001 的原始内容和属性。变量存在就返回 1（哪怕内容比 10 字节短） */
static int read_key_raw(u8 *buf, ulong cap, ulong *len, u32 *attrs)
{
    UINTN n = cap;
    u32 a = 0;
    EFI_STATUS s = RT->GetVariable((CHAR16 *)(ulong)key_name, &gv_guid, &a, &n, buf);
    if (EFI_ERROR(s)) { *len = 0; return 0; }
    *len = (ulong)n;
    *attrs = a;
    return 1;
}

/* 写 Key0001。变量驱动规定：覆盖已有变量时属性必须和原来的一样，否则返回 EFI_INVALID_PARAMETER，
 * 所以属性不同就先删再建。 */
static int write_key(const void *data, ulong len, u32 attrs, int code)
{
    u8 cur[KEY_MAX];
    ulong clen;
    u32 cattrs = 0;
    EFI_STATUS s;
    if (read_key_raw(cur, sizeof(cur), &clen, &cattrs) && cattrs != attrs) {
        s = RT->SetVariable((CHAR16 *)(ulong)key_name, &gv_guid, 0, 0, NULL);
        if (EFI_ERROR(s) && s != EFI_NOT_FOUND) { ferrf(code, (u64)s, "删除 Key0001 失败"); return 0; }
        logf("f2: Key0001 attrs %x -> %x: recreated", (u64)cattrs, (u64)attrs);
    }
    logf("f2: writing Key0001: %d bytes, attrs %x (existing attrs %x)", (s64)len, (u64)attrs, (u64)cattrs);
    s = RT->SetVariable((CHAR16 *)(ulong)key_name, &gv_guid, attrs, (UINTN)len, (void *)data);
    if (EFI_ERROR(s)) {
        /* 直接写被拒：再试一次"先删再建"（有的固件对已有的热键变量另有讲究） */
        logf("f2: direct write refused (%x), trying delete + recreate", (u64)s);
        EFI_STATUS d = RT->SetVariable((CHAR16 *)(ulong)key_name, &gv_guid, 0, 0, NULL);
        logf("f2: delete -> %x", (u64)d);
        if (!EFI_ERROR(d) || d == EFI_NOT_FOUND)
            s = RT->SetVariable((CHAR16 *)(ulong)key_name, &gv_guid, attrs, (UINTN)len, (void *)data);
        logf("f2: recreate -> %x", (u64)s);
    }
    if (EFI_ERROR(s)) { ferrf(code, (u64)s, "改 Key0001 失败"); return 0; }
    return 1;
}

/* 这块启动项数据（EFI_LOAD_OPTION）的设备路径是不是指向"我们"：ESP 目标看有没有那个文件节点，固件目标看有没有那个 FvFile 节点。
 * 布局：属性 u32、FilePathListLength u16、描述（UTF-16，0 结尾）、设备路径（FilePathListLength 字节）、可选数据 */
static int boot_points_to(const u8 *boot, ulong len)
{
    if (len < 6) return 0;
    ulong fpll = get16(boot + 4), dl = 0;
    if (fpll == 0) return 0;
    while (6 + dl + 2 <= len && get16(boot + 6 + dl) != 0) dl += 2;      /* 描述：UTF-16，0 结尾 */
    dl += 2;
    if (6 + dl + fpll > len) return 0;                                   /* 数据不完整 */
    const u8 *dp = boot + 6 + dl, *end = dp + fpll;
#ifdef F2_TARGET_FV
    for (const u8 *p = dp; p + 20 <= end; p++)
        if (p[0] == 0x04 && p[1] == 0x06 && get16(p + 2) == 20 && memcmp(p + 4, fv_app_guid, 16) == 0) return 1;
    return 0;
#else
    int n = wlen(F2_APP_FILE);
    for (const u8 *p = dp; p + 2 * (ulong)n <= end; p += 2)
        if (memcmp(p, F2_APP_FILE, (ulong)n * 2) == 0) return 1;
    return 0;
#endif
}

/* 启动项 opt 存在且指向我们的文件 */
static int is_ours(u16 opt, u8 **data, ulong *len)
{
    char an[16];
    CHAR16 wn[16];
    var_name(an, wn, opt);
    if (!read_var(wn, data, len)) return 0;
    if (!boot_points_to(*data, *len)) { free(*data); return 0; }
    return 1;
}

int f2_current(void)
{
    u8 key[KEY_MAX];
    ulong klen;
    u32 kattrs;
    if (!read_key_raw(key, sizeof(key), &klen, &kattrs) || klen < 10) return -1;
    u8 *boot;
    ulong blen;
    int ours = is_ours(get16(key + 8), &boot, &blen);
    if (ours) free(boot);
    return ours;
}

/* 新启动项数据里"设备路径"之前的部分算好了之后，由这里拼成整块：属性 0x109、描述、设备路径、结尾节点。
 * path 里已经放好 base 字节的前缀，后面接一个 node_len 字节的节点（node 指向它的头 4 字节之后的内容） */
static int assemble_boot_option(u8 **out, ulong *len, const u8 *prefix, ulong base, u8 type, u8 subtype, const void *node, ulong node_len)
{
    ulong path_len = base + 4 + node_len + 4;
    ulong desc_len = 2 * (ulong)(wlen(boot_desc) + 1);
    u8 *boot = zalloc(6 + desc_len + path_len), *path = boot + 6 + desc_len;
    if (!boot) { ferr(FE_MEM, "内存不够"); return 0; }
    memcpy(path, prefix, base);
    path[base] = type; path[base + 1] = subtype;
    put16(path + base + 2, (u16)(4 + node_len));
    memcpy(path + base + 4, node, node_len);
    path[base + 4 + node_len] = 0x7f; path[base + 4 + node_len + 1] = 0xff;   /* END_ENTIRE_DEVICE_PATH，长度 4 */
    put16(path + base + 4 + node_len + 2, 4);
    put32(boot, BOOT_ATTRS);
    put16(boot + 4, (u16)path_len);
    memcpy(boot + 6, boot_desc, desc_len);
    *out = boot;
    *len = 6 + desc_len + path_len;
    return 1;
}

#ifdef F2_TARGET_FV
/* 组出新启动项的数据：设备路径 = 固件区句柄的设备路径（去掉结束节点）+ FvFile(我们的 GUID) + End，同原 Setup 的 Boot0004 */
static int build_boot_option(u8 **out, ulong *len)
{
    EFI_HANDLE *hs = NULL, fv = NULL;
    EFI_DEVICE_PATH *dp = NULL;
    UINTN n = 0, i;
    if (EFI_ERROR(BS->LocateHandleBuffer(ByProtocol, &fv2_guid, NULL, &n, &hs)) || !hs) { ferr(FE_BUILD, "固件里没有固件区协议"); return 0; }
    for (i = 0; i < n && !fv; i++) {               /* 按 GUID 读得出这个文件的那个固件区 */
        fv2_t *f = NULL;
        UINTN sz = 0;
        u8 t = 0, a = 0;
        u32 auth = 0;
        if (!EFI_ERROR(BS->HandleProtocol(hs[i], &fv2_guid, (void **)&f)) && f &&
            !EFI_ERROR(((fv2_read_t)f->read_file)(f, (const EFI_GUID *)fv_app_guid, NULL, &sz, &t, &a, &auth))) fv = hs[i];
    }
    BS->FreePool(hs);
    if (!fv) { ferr(FE_BUILD, "固件区里找不到做进固件的图形程序（W510Ui）"); return 0; }
    if (EFI_ERROR(BS->HandleProtocol(fv, &dp_guid, (void **)&dp)) || !dp) { ferr(FE_PATH, "取不到固件区的设备路径"); return 0; }
    ulong base = 0;
    for (const u8 *p = (const u8 *)dp;; p += get16(p + 2)) {
        ulong l = get16(p + 2);
        if (l < 4 || base + l > 4096) { ferr(FE_PATH, "固件区设备路径异常"); return 0; }
        if (p[0] == 0x7f) break;                                        /* 固件区自带的结束节点不要：后面还要接 FvFile 节点 */
        base += l;
    }
    if (!assemble_boot_option(out, len, (const u8 *)dp, base, 0x04, 0x06, fv_app_guid, 16)) return 0;   /* MEDIA_DEVICE_PATH / MEDIA_PIWG_FW_FILE_DP */
    logf("f2: boot option built: %d bytes (firmware copy), FV path %d bytes", (s64)*len, (s64)base);
    return 1;
}
#else
/* 组出新启动项的数据：属性 0x109、描述、设备路径 = 目标文件所在卷的设备路径 + File(\EFI\w510\W510UI.EFI) + End */
static int build_boot_option(u8 **out, ulong *len)
{
    EFI_HANDLE vol;
    EFI_FILE_PROTOCOL *root;
    EFI_DEVICE_PATH *dp = NULL;
    if (!fs_open_volume_with(F2_APP_FILE, &vol, &root)) { ferr(FE_BUILD, "ESP 上没有 \\EFI\\w510\\W510UI.EFI，先把它装到 ESP 上"); return 0; }
    root->Close(root);
    if (EFI_ERROR(BS->HandleProtocol(vol, &dp_guid, (void **)&dp)) || !dp) { ferr(FE_PATH, "取不到 ESP 的设备路径"); return 0; }
    ulong base = 0;
    for (const u8 *p = (const u8 *)dp;; p += get16(p + 2)) {
        ulong l = get16(p + 2);
        if (l < 4 || base + l > 4096) { ferr(FE_PATH, "ESP 设备路径异常"); return 0; }
        if (p[0] == 0x7f) break;                                        /* 卷自带的结束节点不要：后面还要接文件节点 */
        base += l;
    }
    int n = wlen(F2_APP_FILE) + 1;
    if (!assemble_boot_option(out, len, (const u8 *)dp, base, 0x04, 0x04, F2_APP_FILE, 2 * (ulong)n)) return 0;   /* MEDIA_DEVICE_PATH / MEDIA_FILEPATH_DP */
    logf("f2: boot option built: %d bytes, volume path %d bytes", (s64)*len, (s64)base);
    return 1;
}
#endif

int f2_install(void)
{
    errbuf[0] = 0;
    if (f2_current() == 1) { logf("f2: already points to this program"); return 1; }
    u8 *boot;
    ulong blen;
    if (!build_boot_option(&boot, &blen)) return 0;

    /* 1. 选编号：已有指向我们文件的启动项就复用，否则取第一个空闲的 */
    u16 opt;
    u8 *old;
    ulong olen;
    for (opt = 5; opt < 0xffff; opt++) {
        char an[16];
        CHAR16 wn[16];
        var_name(an, wn, opt);
        if (is_ours(opt, &old, &olen)) { free(old); break; }      /* 已有指向我们文件的启动项：复用 */
        int have = read_var(wn, &old, &olen);
        if (have) free(old);
        if (!have) break;                                          /* 第一个空闲编号 */
    }
    if (opt == 0xffff) { free(boot); ferr(FE_NO_FREE, "没有空闲的启动项编号"); return 0; }
    logf("f2: using Boot%04X, option data %d bytes", (u64)opt, (s64)blen);

    /* 2. 写启动项，回读，按固件实际存下来的数据算校验值 */
    char an[16];
    CHAR16 wn[16];
    var_name(an, wn, opt);
    EFI_STATUS s = RT->SetVariable((CHAR16 *)(ulong)wn, &gv_guid, VAR_ATTRS, (UINTN)blen, boot);
    free(boot);
    logf("f2: SetVariable(Boot%04X) -> %x", (u64)opt, (u64)s);
    if (EFI_ERROR(s)) { ferrf(FE_WRITE_BOOT, (u64)s, "写启动项失败"); return 0; }
    u8 *rboot;
    ulong rblen;
    u32 crc = 0;
    if (!read_var(wn, &rboot, &rblen) || EFI_ERROR(BS->CalculateCrc32(rboot, (UINTN)rblen, &crc))) {
        ferr(FE_READ_BACK, "读不回刚写的启动项");
        return 0;
    }
    free(rboot);
    logf("f2: read back Boot%04X (%d bytes), crc %x", (u64)opt, (s64)rblen, (u64)crc);

    /* 3. 备份 Key0001（4 字节属性 + 原始内容；原来没有这个变量就只存一个 0），回读核对 */
    u8 backup[4 + KEY_MAX], rb[4 + KEY_MAX];
    ulong klen, rlen;
    u32 kattrs = 0;
    EFI_HANDLE vol;
    EFI_FILE_PROTOCOL *root;
    int have_key = read_key_raw(backup + 4, KEY_MAX, &klen, &kattrs);
    put32(backup, have_key ? kattrs : 0);
    klen = have_key ? 4 + klen : 4;
    if (!fs_open_volume_with(ESP_MARK, &vol, &root)) { ferr(FE_OPEN_ESP, "打不开 ESP，没有改动 F2"); return 0; }
    int ok = fs_write_file_in(root, F2_BACKUP_FILE, backup, klen) &&
             fs_read_file_in(root, F2_BACKUP_FILE, rb, sizeof(rb), &rlen) && rlen == klen && memcmp(rb, backup, klen) == 0;
    root->Close(root);
    if (!ok) { ferr(FE_BACKUP, "备份 Key0001 到 ESP 失败，没有改动 F2"); return 0; }

    /* 4. 改 Key0001：键的定义沿用原来的（原来没有就用 F2 的标准值），只换指向和校验值 */
    key_opt_t key;
    memset(&key, 0, sizeof(key));
    klen -= 4;
    if (klen == 0) { key.key_data = 0x40000000u; key.scan = F2_SCAN_F2; }
    else {
        memcpy(&key, backup + 4, klen < sizeof(key) ? klen : sizeof(key));
        key.scan = F2_SCAN_F2;
        key.ch = 0;
    }
    key.crc = crc;
    key.boot_option = opt;
    if (!write_key(&key, sizeof(key), VAR_ATTRS, FE_WRITE_KEY)) return 0;
    ulong vlen;
    u32 vattrs = 0;
    if (!read_key_raw(rb, sizeof(rb), &vlen, &vattrs) || vlen != sizeof(key) || memcmp(rb, &key, sizeof(key)) != 0 || vattrs != VAR_ATTRS) {
        ferr(FE_READ_BACK, "Key0001 写入后回读不一致");
        return 0;
    }
    logf("f2: installed: Key0001 -> Boot%04X (crc %x, attrs %x), backup %d bytes", (u64)opt, (u64)crc, (u64)VAR_ATTRS, (s64)klen);
    return 1;
}

int f2_restore(void)
{
    errbuf[0] = 0;
    u8 backup[4 + KEY_MAX], prev[KEY_MAX];
    ulong blen, plen = 0;
    u32 pattrs = 0;
    EFI_HANDLE vol;
    EFI_FILE_PROTOCOL *root;
    if (!fs_open_volume_with(ESP_MARK, &vol, &root)) { ferr(FE_OPEN_ESP, "打不开 ESP"); return 0; }
    int ok = fs_read_file_in(root, F2_BACKUP_FILE, backup, sizeof(backup), &blen);
    root->Close(root);
    if (!ok || blen < 4) { ferr(FE_RESTORE_NOBACKUP, "ESP 上没有 Key0001 的备份文件，不能自动恢复"); return 0; }
    int have_prev = read_key_raw(prev, sizeof(prev), &plen, &pattrs);     /* 改之前先记下现在的指向，之后好删我们建的启动项 */
    u32 attrs = get32(backup);
    if (blen == 4) {
        /* 原来就没有 Key0001：现在删掉 */
        EFI_STATUS s = RT->SetVariable((CHAR16 *)(ulong)key_name, &gv_guid, 0, 0, NULL);
        if (EFI_ERROR(s) && s != EFI_NOT_FOUND) { ferrf(FE_RESTORE_DEL, (u64)s, "删除 Key0001 失败"); return 0; }
    } else {
        if (blen - 4 < 10 || blen - 4 > sizeof(key_opt_t)) { ferr(FE_RESTORE_BAD, "备份文件的大小不对，不敢写回"); return 0; }
        if (!write_key(backup + 4, blen - 4, attrs ? attrs : VAR_ATTRS, FE_RESTORE_WRITE)) return 0;
        u8 now[KEY_MAX];
        ulong nlen;
        u32 nattrs = 0;
        if (!read_key_raw(now, sizeof(now), &nlen, &nattrs) || nlen != blen - 4 || memcmp(now, backup + 4, blen - 4) != 0) {
            ferr(FE_RESTORE_VERIFY, "Key0001 恢复后回读不一致");
            return 0;
        }
    }
    /* 删掉我们建的那个启动项（只删确实指向我们文件的） */
    if (have_prev && plen >= 10) {
        char an[16];
        CHAR16 wn[16];
        u8 *boot;
        ulong blen2;
        u16 was = get16(prev + 8);
        var_name(an, wn, was);
        if (is_ours(was, &boot, &blen2)) {
            free(boot);
            RT->SetVariable((CHAR16 *)(ulong)wn, &gv_guid, VAR_ATTRS, 0, NULL);
            logf("f2: deleted our Boot%04X", (u64)was);
        }
    }
    logf("f2: restored: Key0001 back to backup (%d bytes)", (s64)(blen - 4));
    return 1;
}

int f2_start_original_setup(void)
{
    errbuf[0] = 0;
    char an[16];
    CHAR16 wn[16];
    u8 *boot;
    ulong blen;
    var_name(an, wn, F2_ORIGINAL_SETUP_BOOT);
    if (!read_var(wn, &boot, &blen) || blen < 6) { ferr(FE_ORIG_READ, "读不到原 Setup 的启动项"); return 0; }
    ulong fpll = get16(boot + 4), dl = 0;
    if (fpll == 0) { ferr(FE_ORIG_FORMAT, "原 Setup 启动项格式异常"); free(boot); return 0; }
    while (6 + dl + 2 <= blen && get16(boot + 6 + dl) != 0) dl += 2;   /* 描述：UTF-16，0 结尾 */
    dl += 2;
    if (6 + dl + fpll > blen) { ferr(FE_ORIG_FORMAT, "原 Setup 启动项格式异常"); free(boot); return 0; }
    EFI_HANDLE h = NULL;
    EFI_STATUS s = BS->LoadImage(TRUE, NULL, (EFI_DEVICE_PATH *)(boot + 6 + dl + 2), NULL, 0, &h);
    logf("f2: LoadImage(original setup, Boot%04X): %x", (u64)F2_ORIGINAL_SETUP_BOOT, (u64)s);
    free(boot);
    if (EFI_ERROR(s) || !h) { ferrf(FE_ORIG_LOAD, (u64)s, "加载原 Setup 失败"); return 0; }
    s = BS->StartImage(h, NULL, NULL);
    logf("f2: original setup returned: %x", (u64)s);
    BS->UnloadImage(h);
    return 1;
}

/* 把本程序自己是从哪条设备路径启动的记进日志：文件节点输出路径文字，其它节点只输出类型/子类型。
 * 串口控制台显示不了中文，所以文件路径用 ASCII 输出（路径本身是 ASCII）。 */
void f2_log_image_path(void)
{
    EFI_LOADED_IMAGE *li = NULL;
    if (EFI_ERROR(BS->HandleProtocol(gImage, &li_guid, (void **)&li)) || !li || !li->FilePath) { logf("image path: (none)"); return; }
    const u8 *p = (const u8 *)li->FilePath;
    char *text = fmt("image path:");                 /* 用 fmt 一段段拼（路径很短，重复拼接无所谓） */
    for (int guard = 0; guard < 32 && text; guard++) {
        ulong l = get16(p + 2);
        char *t;
        if (l < 4) { t = fmt("%s BADLEN", text); }
        else if (p[0] == 0x7f) { t = fmt("%s END", text); free(text); logf("%s", t); free(t); return; }
        else if (p[0] == 0x04 && p[1] == 0x04) {
            char *s = utf16_to_utf8_alloc((const CHAR16 *)(p + 4));       /* 文件节点：输出路径文字 */
            t = fmt("%s File(%s)", text, s ? s : "?");
            free(s);
        } else if (p[0] == 0x04 && p[1] == 0x06) {
            const u8 *g = p + 4;                     /* FvFile 节点：按标准顺序打印 GUID */
            t = fmt("%s FvFile(%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x)", text,
                    (u64)g[3], (u64)g[2], (u64)g[1], (u64)g[0], (u64)g[5], (u64)g[4], (u64)g[7], (u64)g[6],
                    (u64)g[8], (u64)g[9], (u64)g[10], (u64)g[11], (u64)g[12], (u64)g[13], (u64)g[14], (u64)g[15]);
        } else {
            t = fmt("%s %02x%02x", text, (u64)p[0], (u64)p[1]);           /* 其它节点：类型/子类型 */
        }
        free(text);
        text = t;
        if (l < 4) break;
        p += l;
    }
    if (text) { logf("%s", text); free(text); }
}
