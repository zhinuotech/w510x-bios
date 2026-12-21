/* W510x BIOS 片内刷写工具（UEFI 应用，AArch64，无 gnu-efi 运行时依赖）
 *
 * 由 GRUB chainloader 启动，运行在 UEFI 阶段（ExitBootServices 之前，SoC 写保护尚未上锁），
 * 通过 HiSilicon SFC v3xx 直接擦写 Bank A 的差异扇区，然后：
 *   成功 -> 写标记 0x99AA，冷复位；固件 RecoveryBIOS 把 A(1.21) 复制到 B 并再复位一次
 *   失败 -> 写标记 0x88BB，冷复位；IMU 从完好的 B 启动，RecoveryBIOS 把 B(1.20) 复制回 A（自动恢复）
 * 预检不通过 -> 不写任何东西，10 秒后返回 GRUB。
 *
 * 内嵌载荷（payload.h / payload.o）：
 *   "W510UPD1" | u32 count | count × { u32 offset; u32 len(4096); u8 new[4096]; u8 old[4096] }
 * 每个扇区写前校验当前内容必须是 old（首次）或 new（续写）。
 */
#include <efi.h>
#include "payload.h"

extern const unsigned char payload_bin[];
extern const unsigned char payload_bin_end[];

#define SFC        0x206200000ULL
#define CMD_CFG    0x300
#define CMD_INS    0x308
#define CMD_ADDR   0x30C
#define DBUF       0x400
#define INT_RAW    0x120
#define INT_CLR    0x12C
#define START      0x1u
#define ADDR_EN    0x8u
#define DATA_EN    0x80u
#define RW         0x100u
#define MAGIC      "W510UPD1"

static EFI_SYSTEM_TABLE *gST;
static EFI_BOOT_SERVICES *gBS;
static EFI_RUNTIME_SERVICES *gRT;

typedef unsigned long long u64;

static void out(const CHAR16 *s)
{
    while (*s) {
        CHAR16 c[2];
        c[0] = *s++; c[1] = 0;
        if (c[0] == L'\n') { CHAR16 r[2] = { L'\r', 0 }; gST->ConOut->OutputString(gST->ConOut, r); }
        gST->ConOut->OutputString(gST->ConOut, c);
    }
}

static void putdec(UINTN v, int width)
{
    CHAR16 b[24]; int n = 0, i;
    CHAR16 s[24];
    do { b[n++] = L'0' + (CHAR16)(v % 10); v /= 10; } while (v);
    while (n < width) b[n++] = L'0';
    for (i = 0; i < n; i++) s[i] = b[n - 1 - i];
    s[n] = 0; out(s);
}

static void puthex(u64 v, int width)
{
    CHAR16 b[20]; int n = 0, i;
    CHAR16 s[20];
    do { int d = (int)(v & 15); b[n++] = (CHAR16)(d < 10 ? L'0' + d : L'a' + d - 10); v >>= 4; } while (v);
    while (n < width) b[n++] = L'0';
    for (i = 0; i < n; i++) s[i] = b[n - 1 - i];
    s[n] = 0; out(s);
}

/* 迷你 printf：%x %02x %08x %d %a %r */
static void log(const CHAR16 *fmt, ...)
{
    __builtin_va_list ap;
    __builtin_va_start(ap, fmt);
    while (*fmt) {
        if (*fmt != L'%') { CHAR16 c[2] = { *fmt++, 0 }; out(c); continue; }
        fmt++;
        int width = 0;
        while (*fmt >= L'0' && *fmt <= L'9') { width = width * 10 + (*fmt - L'0'); fmt++; }
        switch (*fmt++) {
        case L'x': puthex(__builtin_va_arg(ap, UINTN), width); break;
        case L'd': putdec(__builtin_va_arg(ap, UINTN), width); break;
        case L'r': puthex(__builtin_va_arg(ap, u64), 8); break;
        case L'a': { const char *a = __builtin_va_arg(ap, const char *); while (*a) { CHAR16 c[2] = { (CHAR16)*a++, 0 }; out(c); } } break;
        case L'%': out(L"%"); break;
        default: break;
        }
    }
    __builtin_va_end(ap);
}

/* 无头运行友好：最多等 10 秒，有按键则立即返回 */
static void pause(void)
{
    EFI_INPUT_KEY k;
    UINTN i;
    log(L"\r\n10 秒后返回 GRUB（按任意键立即返回）...\r\n");
    if (gST->ConIn) gST->ConIn->Reset(gST->ConIn, FALSE);
    for (i = 0; i < 100; i++) {
        if (gST->ConIn && gST->ConIn->ReadKeyStroke(gST->ConIn, &k) == EFI_SUCCESS) return;
        gBS->Stall(100000);
    }
}

void *memcpy(void *d, const void *s, UINTN n) { UINT8 *a = d; const UINT8 *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int c, UINTN n) { UINT8 *a = d; while (n--) *a++ = (UINT8)c; return d; }

static inline UINT32 cntvct32(void) { UINT32 v; __asm__ volatile("mrs %0, cntvct_el0" : "=r"(v) : : "x0"); return v >> 8; }
static inline void put32(UINT8 *p, UINT32 v) { p[0] = (UINT8)v; p[1] = (UINT8)(v >> 8); p[2] = (UINT8)(v >> 16); p[3] = (UINT8)(v >> 24); }

static inline UINT32 rd(UINTN o) { return *(volatile UINT32 *)(SFC + o); }
static inline void wr(UINTN o, UINT32 v) { *(volatile UINT32 *)(SFC + o) = v; }

static int wait_idle(void)
{
    UINTN t = 0;
    while (rd(CMD_CFG) & 1) {
        if (t++ > 3000000) return 0;
        gBS->Stall(10);
    }
    return 1;
}

static void xfer(UINT32 ins, UINT32 cfg, UINT32 addr, int has_addr, const UINT8 *data, UINTN dlen, UINT8 *outb, UINTN n)
{
    UINTN i;
    wait_idle();
    if (data)
        for (i = 0; i < dlen; i += 4) {
            UINT32 v = 0; UINTN k;
            for (k = 0; k < 4 && i + k < dlen; k++) v |= (UINT32)data[i + k] << (8 * k);
            wr(DBUF + i, v);
        }
    wr(CMD_INS, ins);
    if (has_addr) wr(CMD_ADDR, addr);
    wr(CMD_CFG, cfg);
    wait_idle();
    if (outb && n)
        for (i = 0; i < n; i++) outb[i] = (rd(DBUF + (i & ~3)) >> (8 * (i & 3))) & 0xFF;
}

static UINT8 rdsr(void) { UINT8 v; xfer(0x05, START | DATA_EN | RW, 0, 0, NULL, 0, &v, 1); return v; }

static int wait_wip(UINTN timeout_us)
{
    UINTN t = 0;
    while (rdsr() & 1) {
        if (t++ > timeout_us / 100) return 0;
        gBS->Stall(100);
    }
    return 1;
}

static int wren(void)
{
    int i;
    for (i = 0; i < 50; i++) {
        if (!wait_wip(5000000)) return 0;
        xfer(0x06, START, 0, 0, NULL, 0, NULL, 0);
        if (rdsr() & 0x2) return 1;
        gBS->Stall(2000);
    }
    return 0;
}

static int wrsr(UINT8 val)
{
    int i;
    for (i = 0; i < 10; i++) {
        if (!wren()) return 0;
        xfer(0x01, START | DATA_EN, 0, 0, &val, 1, NULL, 0);
        wait_wip(1000000);
        if (rdsr() == val) return 1;
        gBS->Stall(5000);
    }
    return 0;
}

static int se(UINT32 addr)
{
    wr(INT_CLR, 0x1FF);
    if (!wren()) return -1;
    xfer(0x20, START | ADDR_EN, addr, 1, NULL, 0, NULL, 0);
    if (rd(INT_RAW) & 0x20) return -2; /* IACCES：地址受保护 */
    if (!wait_wip(2500000)) return -3;
    return 0;
}

static int pp(UINT32 addr, const UINT8 *d, UINTN n)
{
    wr(INT_CLR, 0x1FF);
    if (!wren()) return -1;
    xfer(0x02, START | ADDR_EN | DATA_EN | ((UINT32)(n - 1) << 9), addr, 1, d, n, NULL, 0);
    if (rd(INT_RAW) & 0x20) return -2;
    if (!wait_wip(1000000)) return -3;
    return 0;
}

static void read_flash(UINT32 addr, UINT8 *buf, UINTN n)
{
    while (n) {
        UINTN k = n > 256 ? 256 : n;
        xfer(0x03, START | ADDR_EN | DATA_EN | RW | ((UINT32)(k - 1) << 9), addr, 1, NULL, 0, buf, k);
        addr += k; buf += k; n -= k;
    }
}

static UINT32 marker(void) { UINT8 b[4]; read_flash(0x780000, b, 4); return b[0] | (b[1] << 8) | (b[2] << 16) | ((UINT32)b[3] << 24); }

static int same(const UINT8 *a, const UINT8 *b, UINTN n) { UINTN i; for (i = 0; i < n; i++) if (a[i] != b[i]) return 0; return 1; }
static int allff(const UINT8 *a, UINTN n) { UINTN i; for (i = 0; i < n; i++) if (a[i] != 0xFF) return 0; return 1; }
static int memcmp_(const void *a, const void *b, UINTN n) { return same((const UINT8 *)a, (const UINT8 *)b, n) ? 0 : 1; }

/* 4KB 扇区：擦 -> 逐页写+回读 -> 整扇区校验；脏页整扇区重擦 */
static int write_sector(UINT32 addr, const UINT8 *data)
{
    static UINT8 cur[4096];
    int attempt, p, t, dirty;
    for (attempt = 0; attempt < 10; attempt++) {
        int r = se(addr);
        if (r == -2) { log(L"IACCES 擦 0x%x：地址受保护\r\n", addr); return -2; }
        if (r) { log(L"SE 0x%x 失败(%d) 重试\r\n", addr, r); continue; }
        read_flash(addr, cur, 4096);
        if (!allff(cur, 4096)) {
            if (same(cur, data, 4096)) return 0;
            log(L"0x%x 擦后非全FF 重擦\r\n", addr); gBS->Stall(50000); continue;
        }
        dirty = 0;
        for (p = 0; p < 16; p++) {
            const UINT8 *d = data + p * 256;
            UINT32 page = addr + p * 256;
            if (allff(d, 256)) continue;
            for (t = 0; t < 12; t++) {
                int pr = pp(page, d, 256);
                if (pr == -2) { log(L"IACCES 写 0x%x：地址受保护\r\n", page); return -2; }
                read_flash(page, cur, 256);
                if (same(cur, d, 256)) break;
                if (!allff(cur, 256)) { log(L"0x%x 页脏，整扇区重擦\r\n", page); dirty = 1; break; }
                gBS->Stall(3000);
            }
            if (dirty || !same(cur, d, 256)) { dirty = 1; break; }
        }
        if (dirty) continue;
        read_flash(addr, cur, 4096);
        if (same(cur, data, 4096)) return 0;
        log(L"0x%x 整扇区校验失败 重擦\r\n", addr);
    }
    return -1;
}

static int set_marker(UINT32 val)
{
    UINT8 m[4] = { val & 0xFF, (val >> 8) & 0xFF, 0, 0 }, c[4];
    int i;
    for (i = 0; i < 8; i++) {
        if (se(0x780000)) { gBS->Stall(20000); continue; }
        gBS->Stall(2000);
        if (pp(0x780000, m, 4)) { gBS->Stall(20000); continue; }
        gBS->Stall(2000);
        read_flash(0x780000, c, 4);
        if (same(c, m, 4)) return 0;
    }
    return -1;
}

typedef struct { UINT32 off, len; const UINT8 *rec; } rec_t;
static rec_t recs[512];
static UINT8 cur[4096];

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *systab);
EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *systab)
{
    UINT8 *buf, *pos, *end;
    UINT32 count, i, done = 0, skipped = 0;
    UINT8 id[3];
    int fail = 0;

    (void)image;
    gST = systab; gBS = systab->BootServices; gRT = systab->RuntimeServices;
    gST->ConOut->ClearScreen(gST->ConOut);
    gST->ConOut->EnableCursor(gST->ConOut, FALSE);
    log(L"==== W510x BIOS flasher (UEFI) ====\r\n");
#ifdef SMOKE
    log(L"SMOKE: PE 加载/重定位/打印正常。payload=%d 字节, 记录数=%d\r\n", (UINT32)(payload_bin_end - payload_bin), (UINT32)(payload_bin[8] | (payload_bin[9] << 8) | (payload_bin[10] << 16) | ((UINT32)payload_bin[11] << 24)));
    pause(); return EFI_SUCCESS;
#endif

    /* ---- 预检 ---- */
    xfer(0x9F, START | DATA_EN | RW | (2u << 9), 0, 0, NULL, 0, id, 3);
    log(L"JEDEC ID = %02x %02x %02x  SR1=0x%02x\r\n", id[0], id[1], id[2], rdsr());
    if (!(id[0] == 0xC2 && id[1] == 0x25 && id[2] == 0x38)) { log(L"芯片不是 MX25U12835F，退出\r\n"); pause(); return EFI_UNSUPPORTED; }
    read_flash(0xBF0058, cur, 4); cur[4] = 0;
    log(L"当前版本串: %a  标记=0x%08x\r\n", (const char *)cur, marker());
    if (!(cur[0] == '1' && cur[1] == '.' && cur[2] == '2' && cur[3] == '0')) { log(L"当前不是 1.20，退出\r\n"); pause(); return EFI_ALREADY_STARTED; }
    read_flash(0x94DFC0 + 20, cur, 3);
    if (!(cur[0] == 0xEE && cur[1] == 0xC4 && cur[2] == 0x16)) { log(L"FVMain FFS 大小不是 1.20 的 0x16C4EE，退出\r\n"); pause(); return EFI_UNSUPPORTED; }

    /* ---- 载荷 ---- */
    buf = (UINT8 *)payload_bin; end = (UINT8 *)payload_bin_end;
    if (end - buf < 12 || memcmp_(buf, MAGIC, 8)) { log(L"载荷魔数错误\r\n"); pause(); return EFI_INVALID_PARAMETER; }
    count = buf[8] | (buf[9] << 8) | (buf[10] << 16) | ((UINT32)buf[11] << 24);
    log(L"载荷 %d 条记录, %d 字节\r\n", count, (UINT32)(end - buf));
    if (count > 512) { log(L"记录数超出上限\r\n"); pause(); return EFI_INVALID_PARAMETER; }
    pos = buf + 12;
    for (i = 0; i < count; i++) {
        UINT32 off, len;
        if (pos + 8 > end) { log(L"载荷截断\r\n"); pause(); return EFI_INVALID_PARAMETER; }
        off = pos[0] | (pos[1] << 8) | (pos[2] << 16) | ((UINT32)pos[3] << 24);
        len = pos[4] | (pos[5] << 8) | (pos[6] << 16) | ((UINT32)pos[7] << 24);
        recs[i].off = off; recs[i].len = len; recs[i].rec = pos + 8;
        pos += 8 + 2 * len;
        if (len != 4096 || pos > end || off < 0x800000 || off >= 0xC00000 || (off >= 0xBD0000 && off != 0xBF0000)) {
            log(L"记录 %d 非法 off=0x%x len=%d\r\n", i, off, len); pause(); return EFI_INVALID_PARAMETER;
        }
    }
    for (i = 0; i < count; i++) {
        read_flash(recs[i].off, cur, 4096);
        if (!same(cur, recs[i].rec + 4096, 4096) && !same(cur, recs[i].rec, 4096)) {
            log(L"0x%x 当前内容既非 old 也非 new，退出\r\n", recs[i].off); pause(); return EFI_COMPROMISED_DATA;
        }
    }
    log(L"预检通过：将写 %d 个扇区（A 区 0x800000-0xBF0FFF），完成后置 0x99AA 并复位。\r\n", count);
#ifdef TESTMODE
    {
        /* 只读探测：锁寄存器、SFC/SYSCTRL 关键寄存器、0xB60000 的 SE 是否 IACCES（6 次 × 2 秒），回执写 0x6E0000 */
        static UINT8 page[256], back[256];
        UINT32 mk; int r, i2; volatile UINT32 *LOCK = (volatile UINT32 *)0x200A0F80480ULL;
        page[0]='W'; page[1]='5'; page[2]='1'; page[3]='0'; page[4]='T'; page[5]='E'; page[6]='S'; page[7]='T'; page[8]='3';
        page[9] = id[0]; page[10] = id[1]; page[11] = id[2]; page[12] = rdsr(); page[13] = (UINT8)count;
        mk = marker(); put32(page + 16, mk);
        put32(page + 20, *LOCK);
        put32(page + 24, *(volatile UINT32 *)0x200A0F80484ULL);
        put32(page + 28, rd(0x200)); put32(page + 32, rd(0x210)); put32(page + 36, rd(0x214)); put32(page + 40, rd(0x218));
        put32(page + 44, rd(0x250)); put32(page + 48, rd(0x254)); put32(page + 52, rd(0x340)); put32(page + 56, rd(0x348));
        put32(page + 60, rd(0x110)); put32(page + 64, rd(0x0FC));
        put32(page + 68, *(volatile UINT32 *)0x200A0F80108ULL); put32(page + 72, *(volatile UINT32 *)0x200A0F802D0ULL);
        put32(page + 76, *(volatile UINT32 *)0x200A0F80354ULL); put32(page + 80, *(volatile UINT32 *)0x200A0F80330ULL);
        for (i2 = 0; i2 < 6; i2++) {
            wr(INT_CLR, 0x1FF);
            if (wren()) { xfer(0x20, START | ADDR_EN, 0xB60000, 1, NULL, 0, NULL, 0); wait_wip(2500000); r = (rd(INT_RAW) & 0x20) ? 1 : 0; }
            else r = 2;
            page[84 + i2 * 4] = (UINT8)r; page[85 + i2 * 4] = rdsr(); put32(page + 86 + i2 * 4, *LOCK);
            log(L"probe %d: IACCES=%d SR1=0x%02x LOCK=0x%08x\r\n", i2, r, page[85 + i2 * 4], *LOCK);
            if (i2 < 5) gBS->Stall(2000000);
        }
        log(L"LOCK=0x%08x 0x484=0x%08x SFC200=0x%08x 210=0x%08x 214=0x%08x 218=0x%08x 250=0x%08x 254=0x%08x\r\n",
            *LOCK, *(volatile UINT32 *)0x200A0F80484ULL, rd(0x200), rd(0x210), rd(0x214), rd(0x218), rd(0x250), rd(0x254));
        if (!wrsr(0x00)) { page[17] = 0xE1; }
        else if ((r = se(0x6E0000)) != 0) { page[17] = 0xE2; page[18] = (UINT8)r; }
        else if ((r = pp(0x6E0000, page, 256)) != 0) { page[17] = 0xE3; page[18] = (UINT8)r; }
        else { read_flash(0x6E0000, back, 256); page[17] = same(back, page, 256) ? 0x00 : 0xE4; }
        log(L"回执写入 0x6E0000: 结果=%02x\r\n", page[17]);
        wrsr(0x3C);
        pause(); return EFI_SUCCESS;
    }
#endif
    {
        volatile UINT32 *LOCK = (volatile UINT32 *)0x200A0F80480ULL;
        log(L"锁寄存器 0x200A0F80480 = 0x%08x\r\n", *LOCK);
        if (*LOCK == 0xAAAAAAAAu || *LOCK == 0x55555555u) {
            log(L"保护已被 IMU 上锁（热重启残留？）。未写入任何内容。请在断电冷启动后再运行本项。\r\n");
            pause(); return EFI_WRITE_PROTECTED;
        }
    }
    log(L"5 秒后开始写入...\r\n");
    gBS->Stall(5000000);

    /* ---- 解锁 + 写入 ---- */
    if (!wrsr(0x00)) { log(L"芯片解锁失败 SR1=0x%02x，退出\r\n", rdsr()); pause(); return EFI_DEVICE_ERROR; }
    for (i = 0; i < count; i++) {
        int r;
        read_flash(recs[i].off, cur, 4096);
        if (same(cur, recs[i].rec, 4096)) { skipped++; continue; }
        r = write_sector(recs[i].off, recs[i].rec);
        if (r == -2) { fail = (done == 0 && skipped == 0) ? 2 : 3; break; }
        if (r) { fail = 1; log(L"扇区 0x%x 写入失败，继续\r\n", recs[i].off); continue; }
        done++;
        if (done % 20 == 0) log(L"  已写 %d/%d\r\n", done, count);
    }
    {
        UINT32 bad = 0;
        for (i = 0; i < count; i++) {
            read_flash(recs[i].off, cur, 4096);
            if (!same(cur, recs[i].rec, 4096)) bad++;
        }
        log(L"写入结束: 新写 %d, 已是目标 %d, 不一致 %d\r\n", done, skipped, bad);
        if (bad) fail = 1;
    }

    /* ---- 结果处理 ---- */
    wrsr(0x3C);
    if (fail == 2) {   /* 尚未写入任何扇区就遇到写保护：A 完好，直接返回 GRUB */
        log(L"UEFI 阶段地址仍受保护（IACCES），未写入任何内容，返回 GRUB。\r\n");
        pause(); return EFI_WRITE_PROTECTED;
    }
    if (fail) {
        log(L"失败(%d)！置 0x88BB：重启后固件用 Bank B 把 A 恢复为 1.20。\r\n", fail);
        if (set_marker(0x88BB)) log(L"标记写入失败！\r\n");
    } else {
        log(L"成功！置 0x99AA：重启后固件把 A(1.21) 复制到 B，并再重启一次。\r\n");
        if (set_marker(0x99AA)) log(L"标记写入失败！IMU 自检稍后也会置位。\r\n");
    }
    log(L"标记区=0x%08x  SR1=0x%02x  5 秒后复位\r\n", marker(), rdsr());
    gBS->Stall(5000000);
    gRT->ResetSystem(EfiResetCold, EFI_SUCCESS, 0, NULL);
    return EFI_SUCCESS;
}
