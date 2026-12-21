/* 文字渲染：stb_truetype 光栅化 + 字形缓存。字号按 em 像素计（同 CSS 的 font-size：一个汉字大约占满这个高度）。 */
#ifndef FONT_H
#define FONT_H
#include "w510.h"

int font_init(const unsigned char *data, int len);                 /* 成功返回 1 */
int font_draw(int x, int y, const char *s, float px, u32 color, int alpha);   /* (x,y) 是行顶左角；返回结束位置 x */
int font_text_width(const char *s, float px);                      /* 前进宽度 */
int font_char_width(int cp, float px);                              /* 单个字符的前进宽度 */
int utf8_next(const char **p);                                     /* 解一个 UTF-8 字符，指针前移；到结尾返回 -1 */
extern const unsigned char font_otf[];
extern const unsigned int font_otf_len;

#define FONT_BASELINE 0.87f                /* 基线 = 行顶 + 0.87 × 字号（按思源黑体的汉字位置调） */

#endif
