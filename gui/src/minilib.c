/* 裸机最小运行库。编译参数里有 -ffreestanding -fno-builtin，结构体拷贝等地方编译器仍可能生成对
 * memcpy/memset/memmove/memcmp 的调用，所以这四个必须有；拷贝和填充按 8 字节走，背景整屏复制才够快。 */
#include "w510.h"

EFI_SYSTEM_TABLE *ST;
EFI_BOOT_SERVICES *BS;
EFI_RUNTIME_SERVICES *RT;
EFI_HANDLE gImage;

void *memcpy(void *d, const void *s, ulong n)
{
    u8 *a = d;
    const u8 *b = s;
    while (n && ((ulong)a & 7)) { *a++ = *b++; n--; }
    if (!((ulong)b & 7)) {
        u64 *aw = (u64 *)a;
        const u64 *bw = (const u64 *)b;
        ulong w = n >> 3;
        while (w--) *aw++ = *bw++;
        a = (u8 *)aw; b = (const u8 *)bw; n &= 7;
    }
    while (n--) *a++ = *b++;
    return d;
}

void *memset(void *d, int c, ulong n)
{
    u8 *a = d;
    u64 v = (u8)c;
    v |= v << 8; v |= v << 16; v |= v << 32;
    while (n && ((ulong)a & 7)) { *a++ = (u8)c; n--; }
    {
        u64 *aw = (u64 *)a;
        ulong w = n >> 3;
        while (w--) *aw++ = v;
        a = (u8 *)aw; n &= 7;
    }
    while (n--) *a++ = (u8)c;
    return d;
}

void *memmove(void *d, const void *s, ulong n)
{
    u8 *a = d;
    const u8 *b = s;
    if (a < b || a >= b + n) return memcpy(d, s, n);
    a += n; b += n;
    while (n--) *--a = *--b;
    return d;
}

int memcmp(const void *a, const void *b, ulong n)
{
    const u8 *x = a, *y = b;
    for (; n--; x++, y++)
        if (*x != *y) return *x - *y;
    return 0;
}

ulong strlen(const char *s)
{
    ulong n = 0;
    while (s[n]) n++;
    return n;
}

int strcmp(const char *a, const char *b)
{
    while (*a && *a == *b) { a++; b++; }
    return (u8)*a - (u8)*b;
}

int strncmp(const char *a, const char *b, ulong n)
{
    for (; n--; a++, b++) {
        if (*a != *b) return (u8)*a - (u8)*b;
        if (!*a) return 0;
    }
    return 0;
}

void *malloc(ulong n)
{
    void *p = NULL;
    if (n > 0x40000000 || EFI_ERROR(BS->AllocatePool(EfiLoaderData, n, &p))) return NULL;
#ifdef HEAP_POISON
    memset(p, 0xA5, n);               /* 测试用：真机的堆是脏的（刚跑过操作系统），QEMU 的堆恰好是 0；填上脏数据看谁没初始化就在用 */
#endif
    return p;
}

void *zalloc(ulong n)
{
    void *p = malloc(n);
    if (p) memset(p, 0, n);
    return p;
}

void free(void *p)
{
    if (p) BS->FreePool(p);
}

/* ---- fmt：先量长度再写，结果放堆上，调用者 free ---- */
static ulong emit_num(char *out, u64 v, int base, int width, char pad, int upper)
{
    char b[24];
    int n = 0;
    do { int d = (int)(v % (u64)base); b[n++] = (char)(d < 10 ? '0' + d : (upper ? 'A' : 'a') + d - 10); v /= (u64)base; } while (v);
    ulong w = 0;
    for (; n < width; width--) { if (out) out[w] = pad; w++; }
    while (n) { if (out) out[w] = b[--n]; else n--; w++; }
    return w;
}

static ulong vf(char *out, const char *f, va_list ap)
{
    ulong w = 0;
    while (*f) {
        if (*f != '%') { if (out) out[w] = *f; w++; f++; continue; }
        f++;
        int width = 0, zero = 0, neg = 0;
        if (*f == '0') { zero = 1; f++; }
        while (*f >= '0' && *f <= '9') { width = width * 10 + (*f - '0'); f++; }
        switch (*f++) {
        case 's': { const char *s = va_arg(ap, const char *); if (!s) s = "(null)"; while (*s) { if (out) out[w] = *s; w++; s++; } } break;
        case 'd': { s64 v = va_arg(ap, s64); u64 u; if (v < 0) { neg = 1; u = (u64)(-(v + 1)) + 1; } else u = (u64)v;
                    if (neg) { if (out) out[w] = '-'; w++; if (width) width--; }
                    w += emit_num(out ? out + w : NULL, u, 10, width, zero ? '0' : ' ', 0); } break;
        case 'u': w += emit_num(out ? out + w : NULL, va_arg(ap, u64), 10, width, zero ? '0' : ' ', 0); break;
        case 'x': w += emit_num(out ? out + w : NULL, va_arg(ap, u64), 16, width, zero ? '0' : ' ', 0); break;
        case 'X': w += emit_num(out ? out + w : NULL, va_arg(ap, u64), 16, width, zero ? '0' : ' ', 1); break;
        case '%': if (out) out[w] = '%'; w++; break;
        default: break;
        }
    }
    return w;
}

char *fmt(const char *f, ...)
{
    va_list ap;
    va_start(ap, f);
    ulong n = vf(NULL, f, ap);
    va_end(ap);
    char *buf = malloc(n + 1);
    if (!buf) return NULL;
    va_start(ap, f);
    vf(buf, f, ap);
    va_end(ap);
    buf[n] = 0;
    return buf;
}

int utf8_to_utf16(const char *s, CHAR16 *out, int max)
{
    int n = 0;
    while (*s && n < max - 1) {
        u32 cp = (u8)*s++;
        int extra = 0;
        if (cp >= 0xF0) { extra = 3; cp &= 0x07; }
        else if (cp >= 0xE0) { extra = 2; cp &= 0x0F; }
        else if (cp >= 0xC0) { extra = 1; cp &= 0x1F; }
        while (extra-- && (*s & 0xC0) == 0x80) { cp = (cp << 6) | (*s++ & 0x3F); }
        if (cp > 0xFFFF) cp = 0xFFFD;
        out[n++] = (CHAR16)cp;
    }
    out[n] = 0;
    return n;
}

char *utf16_to_utf8_alloc(const CHAR16 *s)
{
    ulong n = 0;
    for (const CHAR16 *p = s; *p; p++) n += *p < 0x80 ? 1 : *p < 0x800 ? 2 : 3;
    char *out = malloc(n + 1), *o = out;
    if (!out) return NULL;
    for (; *s; s++) {
        u32 c = *s;
        if (c < 0x80) *o++ = (char)c;
        else if (c < 0x800) { *o++ = (char)(0xC0 | (c >> 6)); *o++ = (char)(0x80 | (c & 0x3F)); }
        else { *o++ = (char)(0xE0 | (c >> 12)); *o++ = (char)(0x80 | ((c >> 6) & 0x3F)); *o++ = (char)(0x80 | (c & 0x3F)); }
    }
    *o = 0;
    return out;
}

u64 now_us(void)
{
    /* 直接读 ARM 架构定时器（CNTPCT_EL0 计数、CNTFRQ_EL0 频率）。固件的 GetNextMonotonicCount 在 AAVMF 上不走，不依赖它。 */
    static u64 base, freq;
    u64 c, f;
    if (!freq) {
        __asm__ volatile ("mrs %0, cntfrq_el0" : "=r"(f));
        if (!f) return 0;
        freq = f;
        __asm__ volatile ("mrs %0, cntpct_el0" : "=r"(base));
    }
    __asm__ volatile ("mrs %0, cntpct_el0" : "=r"(c));
    return c > base ? (c - base) * 1000000ULL / freq : 0;
}

u64 now_ms(void) { return now_us() / 1000; }

/* ---- 运行日志：固定 32KB，写满就停；编译时加 -DDEBUG_SERIAL 则同时打到固件控制台（QEMU 里就是串口） ---- */
#ifdef DEBUG_SERIAL
static void serial_print(const char *s)
{
    CHAR16 w[2];
    if (!ST || !ST->ConOut) return;
    w[1] = 0;
    for (; *s; s++) {
        if (*s == '\n') { ST->ConOut->OutputString(ST->ConOut, L"\r\n"); continue; }
        w[0] = (CHAR16)(u8)*s;
        ST->ConOut->OutputString(ST->ConOut, w);
    }
}
#else
static void serial_print(const char *s) { (void)s; }
#endif

static char logbuf[32768];
static ulong loglen;

void logf(const char *f, ...)
{
    va_list ap, ap2;
    va_start(ap, f);
    va_copy(ap2, ap);
    ulong n = vf(NULL, f, ap);
    va_end(ap);
    if (loglen + n + 1 < sizeof(logbuf) - 1) {
        vf(logbuf + loglen, f, ap2);
        serial_print(logbuf + loglen);
        serial_print("\n");
        loglen += n;
        logbuf[loglen++] = '\n';
        logbuf[loglen] = 0;
    }
    va_end(ap2);
}

char *log_buffer(void)
{
    logbuf[sizeof(logbuf) - 1] = 0;
    return logbuf;
}

void reset_cold(void)
{
    if (RT) {
        RT->ResetSystem(EfiResetCold, EFI_SUCCESS, 0, NULL);
        RT->ResetSystem(EfiResetWarm, EFI_SUCCESS, 0, NULL);
    }
    BS->Stall(5000000);
}
