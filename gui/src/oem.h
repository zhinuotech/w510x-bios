/* OemConfig 变量：原 Setup 的全部 OEM 设置都在这一个变量里（0x3FF 字节，一个设置占一个字节）。
 * 做法：整块读进内存，改的时候只动那一个字节，然后整块写回，属性沿用读到的。 */
#ifndef OEM_H
#define OEM_H
#include "w510.h"

#define OEM_SIZE 0x3FF

int oem_init(void);                   /* 读变量；拿到数据（真机的或模拟环境里的参考副本）返回 1 */
int oem_ok(void);                     /* 没拿到数据时设置页全部只读 */
int oem_live(void);                   /* 1 = 真正的 NVRAM 变量（真机）；0 = 模拟环境里的参考副本 */
u8 oem_get(u16 off);
/* 两步走：先改内存（界面立刻显示新值），一帧送显之后再整块写一次 NVRAM（真机上每次写要一两秒，期间界面会停住） */
int oem_put(u16 off, u8 val, const char *what);      /* 改内存里的一个字节，标记为待写 */
int oem_dirty(void);                                 /* 有没写回的改动 */
int oem_commit(const char *what);                    /* 有改动才写：整块写回；失败返回 0，并把内存改回 NVRAM 里的内容 */
const char *oem_info(void);           /* 给日志用的一句话 */
int oem_changed(void);                /* 和刚读进来时相比，改了几个字节 */

/* ec.c：用户改了"开盖检测"后调用，把新值同步给 EC 并刷新开盖状态（OemConfig[0x3a2]） */
int ec_chassis_sync(int enable);

#endif
