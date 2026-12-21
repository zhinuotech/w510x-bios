/* 画布与绘制。后台缓冲 32 位（内存字节序 B,G,R,X，即 u32 的 0x00RRGGBB），整帧画完后只把变过的矩形刷到屏幕。 */
#ifndef GFX_H
#define GFX_H
#include "w510.h"

typedef struct { u32 *px; int w, h; } canvas_t;        /* 行距 = w */
typedef struct { int x, y, w, h; } rect_t;

int gfx_init(void);                                     /* 找 GOP，建后台缓冲；失败返回 0。没有现成的 GOP 时先走 gfx_bringup */
EFI_GRAPHICS_OUTPUT_PROTOCOL *gfx_bringup(void);        /* display.c：查总线/插槽状态并再连一遍，拿到 GOP 才返回非空 */
canvas_t *gfx_back(void);
int gfx_w(void);
int gfx_h(void);
rect_t gfx_screen(void);
rect_t rect_and(rect_t a, rect_t b);
int gfx_set_mode(int w, int h);                         /* 选不超过 w×h 的最大模式；成功返回 1 */

void gfx_clip_push(rect_t r);
void gfx_clip_pop(void);
void gfx_fill(rect_t r, u32 color);
void gfx_fill_a(rect_t r, u32 color, int alpha);
void gfx_blend(int x, int y, u32 color, int alpha);     /* 单像素混合，受裁剪约束 */
void gfx_round_rect(rect_t r, int radius, u32 color, int alpha);
void gfx_round_border(rect_t r, int radius, int border, u32 color, int alpha);
void gfx_copy(const canvas_t *src, int dx, int dy);     /* 不透明拷贝 */
void gfx_hline(int x0, int x1, int y, u32 color, int alpha);
void gfx_circle(int cx, int cy, int radius, u32 color);            /* 抗锯齿实心圆 */

void gfx_present(void);                                 /* 把脏区刷到屏幕 */
u64 gfx_present_bytes(void);                            /* 累计刷屏字节数（测性能用） */
int gfx_save_bmp(const CHAR16 *path, int max_w);        /* 后台缓冲存成 24 位 BMP；比 max_w 宽就按整数倍缩小 */
const char *gfx_mode_info(void);                        /* 当前模式的文字描述（诊断用） */
int gfx_direct_capable(void);                           /* 能直写帧缓冲：有线性的帧缓冲地址，且像素格式认得 */
int gfx_direct_mode(void);                              /* 现在怎么送显：0 = Blt，1 = BGRX 直写，2 = RGBX 直写 */
void gfx_set_direct(int on);                            /* 打开/关闭直写（诊断时先走验过的 Blt，再单独试直写） */
const char *gfx_format_detail(void);                    /* 像素格式和通道掩码，放在静态缓冲里，下次调用会覆盖 */
const char *gfx_mode_list(void);                        /* 全部显示模式，放在静态缓冲里，下次调用会覆盖 */

#endif
