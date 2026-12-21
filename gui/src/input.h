/* 鼠标 + 键盘输入。鼠标用相对位移（SimplePointer），键盘用增强输入协议（能拿到 F 键和方向键的扫描码）。 */
#ifndef INPUT_H
#define INPUT_H
#include "w510.h"

typedef struct {                       /* x,y 是屏幕像素 */
    int x, y;
    int btn;                           /* 当前按着的键：位 0 = 左键，位 1 = 右键 */
    int down_edge, up_edge;            /* 这一帧里按下过/松开过的键（位图），每次 input_poll 更新 */
    int press_x, press_y;              /* 按下那一刻的位置 */
    int moved;                         /* 这一帧里指针动过 */
} mouse_t;
typedef struct { u16 scan; u16 ch; } key_t;

extern mouse_t mouse;

int input_init(void);
int input_wait(u32 ms);                 /* 等到有输入或超时（最多 ms 毫秒） */
void input_poll(void);                  /* 读一轮输入并更新这一帧的边沿标志 */
void input_kbd_click(void);             /* 回车 = 在指针当前位置点一下左键（纯键盘操作用） */
void input_flush(void);                 /* 丢掉积压的按键（界面卡住一阵之后，这期间按的键不该再生效） */
int input_key(key_t *k);                /* 取一个按键，没有返回 0 */
int mouse_down(int b);                  /* 这一帧里是否按下过 */
int mouse_up(int b);                    /* 这一帧里是否松开过 */
int mouse_held(int b);                  /* 现在是否按着 */
int input_has_mouse(void);
const char *input_info(void);

#endif
