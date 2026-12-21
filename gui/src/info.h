/* 数据层：SMBIOS 里的系统信息、EFI 全局变量（Timeout、BootOrder、Boot####）。 */
#ifndef INFO_H
#define INFO_H
#include "w510.h"

typedef struct {
    const char *bios_vendor, *bios_version, *bios_date;
    const char *sys_vendor, *product, *board, *serial;
    const char *cpu;
    int cores, threads, mem_mb;
    int timeout;                     /* Timeout 变量，秒 */
    int timeout_ok;
    u16 boot_order[64];              /* 当前启动顺序里的 Boot#### 编号 */
    int boot_n;
    char *boot_desc[64];             /* 对应的描述（UTF-8） */
} sysinfo_t;

extern sysinfo_t info;

int info_init(void);
int info_set_timeout(int v);        /* 写 Timeout 变量；成功返回 1 */
int info_boot_move(int from, int to);   /* 调整启动顺序并写回 BootOrder；成功返回 1 */
const char *info_firmware(void);    /* 固件厂商/版本一行 */

#endif
