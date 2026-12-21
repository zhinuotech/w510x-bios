/* 让开机按 F2 进本界面，以及从本界面进原 Setup（固件里的 ByoUiApp）。 */
#ifndef F2ENTRY_H
#define F2ENTRY_H
#include "w510.h"

/* 当前 F2 指向：1 = 本界面；0 = 别的（原 Setup）；-1 = 读不到 */
int f2_current(void);
/* 把 F2 改成指向本界面：新建隐藏启动项 Boot#### → \EFI\w510\W510UI.EFI，改 Key0001（先备份到 ESP）。成功返回 1 */
int f2_install(void);
/* 恢复 Key0001 为备份的内容，并删掉我们建的启动项。成功返回 1 */
int f2_restore(void);
/* 启动固件里的原 Setup（ByoUiApp）。它返回了才回来：返回 1，调用方应冷复位；失败返回 0 */
int f2_start_original_setup(void);
const char *f2_error(void);            /* 上一次失败的原因（成功时是空串） */
void f2_log_image_path(void);          /* 把本程序自己是从哪条设备路径启动的记进日志 */

#endif
