/* 控件层：立即模式（每帧把界面上所有东西重新调一遍，控件函数自己画自己并返回"这一帧有没有被点"）。
 * 页面代码只用设计坐标：以 1920×1080 为基准，内部按 ui_scale() 换算成屏幕像素，所以分辨率自适应。
 * 配色是深色底 + 青蓝强调色，照华硕主板的 UEFI 风格。 */
#ifndef UI_H
#define UI_H
#include "w510.h"
#include "gfx.h"
#include "input.h"

#define C(r, g, b) (0xFF000000u | ((u32)(r) << 16) | ((u32)(g) << 8) | (u32)(b))
#define COL_TEXT        C(0xE8, 0xEC, 0xF0)
#define COL_TEXT_DIM    C(0x98, 0xA1, 0xAD)
#define COL_TEXT_FAINT  C(0x5E, 0x68, 0x74)
#define COL_ACCENT      C(0x1C, 0xA8, 0xE8)
#define COL_ACCENT_DK   C(0x0E, 0x6C, 0x9C)
#define COL_ACCENT_HI   C(0x5A, 0xC6, 0xF6)
#define COL_PANEL       C(0x15, 0x19, 0x1F)
#define COL_PANEL_HI    C(0x22, 0x28, 0x31)
#define COL_BORDER      C(0x35, 0x3D, 0x48)
#define COL_DANGER      C(0xE5, 0x53, 0x3D)
#define COL_OK          C(0x3C, 0xC3, 0x7A)
#define COL_BG          C(0x0A, 0x0C, 0x10)

enum { BTN_NORMAL, BTN_ACCENT, BTN_DANGER, BTN_GHOST };

int ui_init(void);                     /* 背景、光标；成功返回 1 */
float ui_scale(void);
int S(int v);                          /* 设计像素 → 屏幕像素 */
int DS(int v);                         /* 屏幕像素 → 设计像素 */
int ui_design_w(void), ui_design_h(void);

int ui_frame_begin(void);              /* 每帧开始；返回这一帧是否要重画（有输入或动画在走） */
void ui_frame_end(void);               /* 画弹出层和光标 */
void ui_background(void);              /* 把背景铺满 */
int ui_animating(void);                /* 有动画在跑（需要连续重画） */
void ui_invalidate(void);              /* 数据变了，下一帧重画 */

int ui_blocked(void);                  /* 弹出层/对话框打开时，底下的控件不该响应 */
int ui_hit(rect_t r);                  /* 设计坐标 */
void ui_round_rect(rect_t r, int radius, u32 color, int alpha);            /* 圆角矩形，设计坐标 */
void ui_round_border(rect_t r, int radius, int width, u32 color, int alpha);
void ui_hline(int x1, int x2, int y, u32 color, int alpha);
void ui_panel(rect_t r);               /* 圆角面板，设计坐标 */
int ui_button(void *id, rect_t r, const char *text, int style);
int ui_toggle(void *id, rect_t r, int *value);                 /* 开关；值变了返回 1 */
int ui_stepper(void *id, rect_t r, int *value, int step, int lo, int hi);
int ui_dropdown(void *id, rect_t r, const char *const *opts, int n, int *sel);
int ui_row(void *id, rect_t r);                              /* 可点的列表行；被点返回 1；悬停有高亮 */
int ui_click_region(void *id, rect_t r);                      /* 只判定"按下并在这个区域里松开"，不画任何东西 */
int ui_segment(void *id, rect_t r, const char *const *labels, int n, int *sel);   /* 分段切换；选项变了返回 1 */

void ui_text(int x, int y, const char *s, int px, u32 color);
void ui_text_c(int cx, int y, const char *s, int px, u32 color);  /* 水平居中 */
void ui_text_r(int rx, int y, const char *s, int px, u32 color);  /* 右对齐 */
void ui_text_v(int x, int y, const char *s, int px, u32 color, int alpha);
int ui_text_w(const char *s, int px);                             /* 设计坐标下的宽度 */
void ui_text_clip(int x, int y, int w, const char *s, int px, u32 color);   /* 超过宽度 w 就截断加省略号 */
int ui_text_wrap(int x, int y, int w, const char *s, int px, u32 color, int line_h);   /* 段落折行，返回高度 */

int ui_modal(const char *title, const char *text, const char *const *buttons, int n);
                                       /* 每帧调一次；对话框还开着返回 -1，否则返回被点的按钮序号 */
int ui_modal_open(void);
void ui_cursor_at(int x, int y);        /* 没鼠标时用键盘把"指针"挪到设计坐标 (x,y) */

#endif
