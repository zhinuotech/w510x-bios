/* W510x 图形设置界面 —— 公共定义。
 * 裸机环境：只用编译器自带的 <stdarg.h> 和 gnu-efi 的 <efi.h>，其余运行库在 minilib.c 里。
 * 协议结构以 edk2-stable201903 的头为准（gui/edk2_ref/ 里有原件），gnu-efi 没有的在这里照抄。 */
#ifndef W510_H
#define W510_H
#include <efi.h>
#include <stdarg.h>

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef signed char s8;
typedef short s16;
typedef int s32;
typedef long long s64;
typedef unsigned long ulong;

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define CLAMP(v, lo, hi) ((v) < (lo) ? (lo) : (v) > (hi) ? (hi) : (v))

extern EFI_SYSTEM_TABLE *ST;
extern EFI_BOOT_SERVICES *BS;
extern EFI_RUNTIME_SERVICES *RT;
extern EFI_HANDLE gImage;

/* ---- minilib.c ---- */
void *memcpy(void *d, const void *s, ulong n);
void *memset(void *d, int c, ulong n);
void *memmove(void *d, const void *s, ulong n);
int memcmp(const void *a, const void *b, ulong n);
ulong strlen(const char *s);
int strcmp(const char *a, const char *b);
int strncmp(const char *a, const char *b, ulong n);
void *malloc(ulong n);
void *zalloc(ulong n);
void free(void *p);
char *fmt(const char *f, ...);                  /* 返回 malloc 的字符串：%s %d %u %x %X %%，宽度可带前导 0。
                                                   * 数值一律按 64 位取参（AAPCS64 变参不保证高位干净），调用处必须自己转型：
                                                   * fmt("%d %x", (s64)n, (u64)v) */
int utf8_to_utf16(const char *s, CHAR16 *out, int max);
char *utf16_to_utf8_alloc(const CHAR16 *s);
u64 now_ms(void);
u64 now_us(void);                     /* 架构定时器，微秒；以第一次调用为 0 点 */
void logf(const char *f, ...);                  /* 运行日志攒在内存里，写文件时取出；取参规则同 fmt */
char *log_buffer(void);
void reset_cold(void);

/* ---- fsutil.c ---- */
int fs_write_file(const CHAR16 *path, const void *data, ulong len);   /* 写到 ESP 根目录，成功返回 1 */

/* ---- app.c，诊断版（--diag） ---- */
#ifdef DIAG
void diag_flush(void);                   /* 把运行日志整份写到 ESP 上已经打开的日志文件里（在 app.c 里定义） */
#endif

#endif
