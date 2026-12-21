/* EC（ITE8320）机箱开盖检测的同步。
 *
 * 地址和序列照抄原 Setup 里"开盖检测"的回调（PlatformSetupDxe.pe 的 0x9f88，2026-12-03 逐条核对过反汇编）：
 *   命令寄存器 0x94190000 + 命令号，写 1 触发；
 *   0x94110000 / 0x94110004 的 bit0 是握手门控（读-改-写）；
 *   0x94100050 bit21 = 开盖侵入状态；0x94100004 bit21 = 它的锁存位。
 * 原程序的延时参数是 10 / 5 / 1000（按参数×100 个计数器节拍算），这里每一处都等得比它久，只长不短。
 * 回调自己不看用户选的值，而是回读 OemConfig[0x3a1]，所以调用前要先把新值提交进变量（见 app.c 的 oem_flush）。
 * 这里改 0x3a2 只动内存，调用方负责再提交一次。
 */
#include "w510.h"
#include "oem.h"

#define EC_CMD_BASE     0x94190000u
#define EC_GATE         0x94110000u
#define EC_GATE2        0x94110004u
#define EC_IRQ_LATCH    0x94100004u
#define EC_STATUS       0x94100050u
#define EC_BIT_INTRUDE  0x200000u

static u32 ec_read(u32 addr) { return *(volatile u32 *)(ulong)addr; }
static void ec_write(u32 addr, u32 v) { *(volatile u32 *)(ulong)addr = v; }
static void wait_ms(u32 ms) { BS->Stall((UINTN)ms * 1000); }
static void ec_cmd(u32 cmd) { ec_write(EC_CMD_BASE + cmd, 1); wait_ms(2); }

/* 用户改了"开盖检测"之后调用：enable = 新值。同时刷新 OemConfig[0x3a2]（开盖检测状态）。 */
int ec_chassis_sync(int enable)
{
#ifdef EMULATED_NVRAM
    logf("ec: emulated, chassis sync skipped");        /* 模拟器里没有这片地址，访问会让 CPU 异常 */
    return 1;
#else
    if (!enable) {
        ec_cmd(0x44);
        ec_write(EC_GATE2, ec_read(EC_GATE2) | 1u); wait_ms(2);
        ec_write(EC_GATE, ec_read(EC_GATE) | 1u); wait_ms(2);
        wait_ms(100);
        ec_write(EC_GATE, ec_read(EC_GATE) & ~1u); wait_ms(2);
        oem_put(0x3a2, 0, "开盖检测状态");
    }
    ec_cmd(0x18);
    ec_write(EC_IRQ_LATCH, ec_read(EC_IRQ_LATCH) & ~EC_BIT_INTRUDE); wait_ms(2);
    u32 st = ec_read(EC_STATUS);
    if (enable && (st & EC_BIT_INTRUDE)) oem_put(0x3a2, 1, "开盖检测状态");
    logf("ec: chassis sync enable=%d, status bit=%d", (s64)enable, (s64)((st >> 21) & 1));
    return 1;
#endif
}
