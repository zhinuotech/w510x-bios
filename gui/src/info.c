/* 数据层，见 info.h。SMBIOS 直接解析系统表里的入口（ConfigurationTable 的 gEfiSmbios3TableGuid 或 gEfiSmbiosTableGuid）。 */
#include "w510.h"
#include "info.h"

/* EFI_SMBIOS_PROTOCOL 及其 GUID 原样取自 edk2-stable201903 MdePkg/Include/Protocol/Smbios.h（gui/edk2_ref/ 里有原件）。
 * 字段偏移对照 IndustryStandard/SmBios.h：结构头 4 字节（类型、长度、句柄），然后是格式区，再后面是字符串集。 */
typedef struct _EFI_SMBIOS_PROTOCOL EFI_SMBIOS_PROTOCOL;
typedef EFI_STATUS (EFIAPI *EFI_SMBIOS_GET_NEXT)(const EFI_SMBIOS_PROTOCOL *This, u16 *SmbiosHandle, const u8 *Type,
                                                 const u8 **Record, EFI_HANDLE *ProducerHandle);
struct _EFI_SMBIOS_PROTOCOL {
    void *Add, *UpdateString, *Remove;
    EFI_SMBIOS_GET_NEXT GetNext;
    u8 MajorVersion, MinorVersion;
};
static EFI_GUID smbios_proto_guid = { 0x3583ff6, 0xcb36, 0x4940, { 0x94, 0x7e, 0xb9, 0xb3, 0x9f, 0x4a, 0xfa, 0xf7 } };
static EFI_GUID global_guid = { 0x8BE4DF61, 0x93CA, 0x11D2, { 0xAA, 0x0D, 0x00, 0xE0, 0x98, 0x03, 0x2B, 0x8C } };

sysinfo_t info;

/* 结构的字符串集：index 从 1 起；0 表示没有 */
static const char *smbios_str(const u8 *strset, const u8 *end, int index)
{
    if (index == 0) return "";
    for (int i = 1; i < index; i++) {
        while (strset < end && *strset++) {}
    }
    return strset < end ? (const char *)strset : "";
}


int info_init(void)
{
    EFI_SMBIOS_PROTOCOL *smbios = NULL;
    EFI_STATUS ss = BS->LocateProtocol(&smbios_proto_guid, NULL, (void **)&smbios);
    if (EFI_ERROR(ss) || !smbios) logf("smbios: protocol not found %x", (u64)ss);
    else {
        u16 handle = 0xFFFE;                       /* SMBIOS_HANDLE_PI_RESERVED：从头开始 */
        const u8 *p;
        int records = 0;
        while (!EFI_ERROR(smbios->GetNext(smbios, &handle, NULL, &p, NULL)) && ++records < 512) {
            u8 type = p[0], len = p[1];
            if (len < 4) continue;
            const u8 *strset = p + len, *e = strset;
            while (!(e[0] == 0 && e[1] == 0)) e++;
            e++;
            if (type == 0 && len >= 0x13) { info.bios_vendor = smbios_str(strset, e, p[4]); info.bios_version = smbios_str(strset, e, p[5]); info.bios_date = smbios_str(strset, e, p[8]); }
            else if (type == 1 && len >= 0x19) { info.sys_vendor = smbios_str(strset, e, p[4]); info.product = smbios_str(strset, e, p[5]); info.serial = smbios_str(strset, e, p[7]); }
            else if (type == 2 && len >= 0x08) { info.board = smbios_str(strset, e, p[5]); }
            else if (type == 4 && len >= 0x26) {
                info.cpu = smbios_str(strset, e, p[0x10]);
                if (p[0x23]) info.cores = p[0x23];
                if (p[0x25]) info.threads = p[0x25];
            } else if (type == 16 && len >= 0x13) {   /* 物理内存阵列：容量在 +0x07（KB），0x80000000 表示改用 +0x0F 的 64 位值（MB） */
                u32 cap = (u32)p[7] | ((u32)p[8] << 8) | ((u32)p[9] << 16) | ((u32)p[10] << 24);
                u64 mb = cap == 0x80000000u ? ((u64)p[0x0F] | ((u64)p[0x10] << 8) | ((u64)p[0x11] << 16) | ((u64)p[0x12] << 24)) : (u64)cap / 1024;
                if (mb > (u64)info.mem_mb) info.mem_mb = (int)mb;
            } else if (type == 17 && len >= 0x15) {
                u16 sz = (u16)(p[0x0C] | (p[0x0D] << 8));
                u64 mb = 0;
                if (sz != 0 && sz != 0xFFFF) mb = (sz & 0x8000) ? (u64)(sz & 0x7FFF) : ((u64)sz / 1024);   /* 单位 KB；带 0x8000 位时单位是 MB */
                else if (sz == 0x7FFF && len >= 0x24) mb = ((u64)p[0x20] | ((u64)p[0x21] << 8) | ((u64)p[0x22] << 16)) & 0x7FFFFFFF;   /* ExtendedSize，MB */
                info.mem_mb += (int)mb;
            }
        }
        logf("smbios %d.%d: %d records; %s %s %s, cpu %s x%d/%d, %d MB", (s64)smbios->MajorVersion, (s64)smbios->MinorVersion, (s64)records,
             info.bios_vendor, info.bios_version, info.bios_date, info.cpu, (s64)info.cores, (s64)info.threads, (s64)info.mem_mb);
    }

    UINTN n = sizeof(info.timeout);
    info.timeout_ok = !EFI_ERROR(RT->GetVariable(L"Timeout", &global_guid, NULL, &n, &info.timeout));
    n = sizeof(info.boot_order);
    if (!EFI_ERROR(RT->GetVariable(L"BootOrder", &global_guid, NULL, &n, info.boot_order))) {
        info.boot_n = (int)(n / 2);
        for (int i = 0; i < info.boot_n && i < (int)ARRAY_SIZE(info.boot_order); i++) {
            CHAR16 name[16];
            u8 buf[2048];
            UINTN m = sizeof(buf);
            char *a = fmt("Boot%04X", (u64)info.boot_order[i]);
            utf8_to_utf16(a, name, (int)ARRAY_SIZE(name));
            free(a);
            if (!EFI_ERROR(RT->GetVariable(name, &global_guid, NULL, &m, buf)) && m > 6) {
                /* EFI_LOAD_OPTION：属性 u32 + 设备路径长度 u16，然后是以 0 结尾的 UTF-16 描述 */
                info.boot_desc[i] = utf16_to_utf8_alloc((const CHAR16 *)(buf + 6));
                if (i < 2) logf("boot %04X size %d: %x %x %x %x %x %x %x %x %x %x %x %x desc=%s", (u64)info.boot_order[i], (s64)m,
                                 (u64)buf[0], (u64)buf[1], (u64)buf[2], (u64)buf[3], (u64)buf[4], (u64)buf[5], (u64)buf[6], (u64)buf[7], (u64)buf[8], (u64)buf[9],
                                 (u64)buf[10], (u64)buf[11], info.boot_desc[i]);
            } else info.boot_desc[i] = fmt("Boot%04X", (u64)info.boot_order[i]);
        }
    }
    logf("vars: timeout=%d(%d) boot entries=%d", (s64)(info.timeout_ok ? info.timeout : -1), (s64)info.timeout_ok, (s64)info.boot_n);
    return 1;
}

const char *info_firmware(void)
{
    static char buf[96];
    char *t = fmt("%s %s", info.bios_vendor ? info.bios_vendor : "UEFI", info.bios_version ? info.bios_version : "");
    if (t) { int i; for (i = 0; t[i] && i < (int)sizeof(buf) - 1; i++) buf[i] = t[i]; buf[i] = 0; free(t); }
    return buf;
}

int info_set_timeout(int v)
{
    u16 val = (u16)CLAMP(v, 0, 65535);
    EFI_STATUS s = RT->SetVariable(L"Timeout", &global_guid, EFI_VARIABLE_NON_VOLATILE | EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS, 2, &val);
    if (!EFI_ERROR(s)) { info.timeout = val; info.timeout_ok = 1; }
    logf("SetVariable Timeout=%d -> %x", (s64)val, (u64)s);
    return !EFI_ERROR(s);
}

int info_boot_move(int from, int to)
{
    if (from < 0 || from >= info.boot_n || to < 0 || to >= info.boot_n) return 0;
    u16 v = info.boot_order[from];
    char *d = info.boot_desc[from];
    if (to < from) for (int i = from; i > to; i--) { info.boot_order[i] = info.boot_order[i - 1]; info.boot_desc[i] = info.boot_desc[i - 1]; }
    else for (int i = from; i < to; i++) { info.boot_order[i] = info.boot_order[i + 1]; info.boot_desc[i] = info.boot_desc[i + 1]; }
    info.boot_order[to] = v; info.boot_desc[to] = d;
    EFI_STATUS s = RT->SetVariable(L"BootOrder", &global_guid, EFI_VARIABLE_NON_VOLATILE | EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS,
                                   (UINTN)info.boot_n * 2, info.boot_order);
    logf("SetVariable BootOrder moved %d->%d: %x", (s64)from, (s64)to, (u64)s);
    return !EFI_ERROR(s);
}
