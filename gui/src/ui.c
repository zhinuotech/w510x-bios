/* 控件层，见 ui.h。 */
#include "w510.h"
#include "ui.h"
#include "font.h"
#include "mymath.h"

static float scale = 1.0f;
static canvas_t bg;
static u8 *cur_fill, *cur_edge;
static int cur_w, cur_h, cur_scale_q = -1;
static int mx, my;                              /* 指针的设计坐标 */
static void *active_id;
static int invalidated = 1, animating;
static u32 frame_no;
static int kbd_cursor;                          /* 没有鼠标时用方向键挪一个指针 */

static struct { void *owner; int open; u32 open_frame; rect_t r; const char *const *opts; int n; int *sel; } popup;
/* pending = 已经点中、等下一次调用交回的按钮序号；-1 = 没有。静态变量默认是 0，这里必须显式初始化，
 * 否则第一次调用就会被当成"点了第 0 个按钮"（2026-12-03 交互测试抓到：点"退出"直接冷复位） */
static struct { int open, pending; const char *title, *text; const char *const *btns; int n; } modal = { 0, -1, NULL, NULL, NULL, 0 };

float ui_scale(void) { return scale; }
int S(int v) { return (int)((float)v * scale + 0.5f); }
int DS(int v) { return (int)((float)v / scale + 0.5f); }
int ui_design_w(void) { return DS(gfx_w()); }
int ui_design_h(void) { return DS(gfx_h()); }
int ui_blocked(void) { return popup.open || modal.open; }
void ui_invalidate(void) { invalidated = 1; }
int ui_animating(void) { return animating; }
int ui_modal_open(void) { return modal.open || modal.pending >= 0; }
void ui_cursor_at(int x, int y) { mouse.x = S(x); mouse.y = S(y); mx = x; my = y; kbd_cursor = 1; }

static rect_t RS(rect_t r) { return (rect_t){S(r.x), S(r.y), S(r.w), S(r.h)}; }
static int pt_in(int x, int y, rect_t r) { return x >= r.x && y >= r.y && x < r.x + r.w && y < r.y + r.h; }
int ui_hit(rect_t r) { return !ui_blocked() && pt_in(mx, my, r); }

/* ---------- 背景：深色底 + 右上青蓝柔光 + 左下暗蓝柔光 + 暗角 ---------- */
static void make_background(void)
{
    int w = gfx_w(), h = gfx_h();
    if (bg.px && (bg.w != w || bg.h != h)) { free(bg.px); bg.px = NULL; }
    if (!bg.px) bg.px = malloc((ulong)w * h * 4);
    if (!bg.px) return;
    bg.w = w; bg.h = h;
    float W = (float)w, H = (float)h;
    float g1x = 0.82f * W, g1y = 0.02f * H, g1r = 1.15f * H;
    float g2x = 0.04f * W, g2y = 1.04f * H, g2r = 0.95f * H;
    float cx = 0.5f * W, cy = 0.5f * H, vr = 0.75f * m_sqrtf(W * W + H * H);
    for (int y = 0; y < h; y++) {
        u32 *row = &bg.px[(ulong)y * w];
        for (int x = 0; x < w; x++) {
            float dx = (x - g1x) / g1r, dy = (y - g1y) / g1r, d = m_sqrtf(dx * dx + dy * dy);
            float a1 = 1.0f - d; a1 = a1 <= 0 ? 0 : a1 * a1 * a1 * a1;
            dx = (x - g2x) / g2r; dy = (y - g2y) / g2r; d = m_sqrtf(dx * dx + dy * dy);
            float a2 = 1.0f - d; a2 = a2 <= 0 ? 0 : a2 * a2 * a2 * a2;
            dx = (x - cx) / vr; dy = (y - cy) / vr;
            float v = 1.0f - 0.38f * (dx * dx + dy * dy);
            float r = (0x0A + a1 * 0x0C + a2 * 0x06) * v, g = (0x0C + a1 * 0x30 + a2 * 0x10) * v, b = (0x10 + a1 * 0x50 + a2 * 0x24) * v;
            row[x] = C((int)r, (int)g, (int)b);
        }
    }
}

/* ---------- 光标：箭头多边形，白身黑边，4×4 超采样抗锯齿 ---------- */
static const float ARROW[][2] = {{0, 0}, {0, 17}, {4.2, 13.1}, {7.4, 20.1}, {9.9, 19.0}, {6.7, 12.2}, {12.6, 12.2}};
#define NARROW ((int)(sizeof(ARROW) / sizeof(ARROW[0])))

static int in_poly(float x, float y)
{
    int inside = 0;
    for (int i = 0, j = NARROW - 1; i < NARROW; j = i++) {
        float xi = ARROW[i][0] * scale, yi = ARROW[i][1] * scale, xj = ARROW[j][0] * scale, yj = ARROW[j][1] * scale;
        if ((yi > y) != (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
}

static float edge_dist(float x, float y)
{
    float best = 1e9f;
    for (int i = 0, j = NARROW - 1; i < NARROW; j = i++) {
        float ax = ARROW[j][0] * scale, ay = ARROW[j][1] * scale, bx = ARROW[i][0] * scale, by = ARROW[i][1] * scale;
        float vx = bx - ax, vy = by - ay, t = ((x - ax) * vx + (y - ay) * vy) / (vx * vx + vy * vy);
        t = t < 0 ? 0 : t > 1 ? 1 : t;
        float dx = x - (ax + t * vx), dy = y - (ay + t * vy), d = m_sqrtf(dx * dx + dy * dy);
        if (d < best) best = d;
    }
    return best;
}

static void make_cursor(void)
{
    int q = (int)(scale * 8.0f + 0.5f);
    if (cur_fill && q == cur_scale_q) return;
    cur_scale_q = q;
    cur_w = S(15) + 6; cur_h = S(24) + 6;
    if (cur_fill) { free(cur_fill); free(cur_edge); }
    cur_fill = zalloc((ulong)cur_w * cur_h);
    cur_edge = zalloc((ulong)cur_w * cur_h);
    if (!cur_fill || !cur_edge) return;
    float ow = 1.15f * scale;
    for (int y = 0; y < cur_h; y++)
        for (int x = 0; x < cur_w; x++) {
            int f = 0, e = 0;
            for (int j = 0; j < 4; j++)
                for (int i = 0; i < 4; i++) {
                    float px = x + (i + 0.5f) * 0.25f + 1, py = y + (j + 0.5f) * 0.25f + 1;
                    int ins = in_poly(px, py);
                    f += ins;
                    e += ins || edge_dist(px, py) <= ow;
                }
            cur_fill[(ulong)y * cur_w + x] = (u8)(f * 255 / 16);
            cur_edge[(ulong)y * cur_w + x] = (u8)(e * 255 / 16);
        }
}

static void blit_mask(const u8 *mask, int dx, int dy, u32 color)
{
    rect_t c = rect_and((rect_t){dx, dy, cur_w, cur_h}, gfx_screen());
    for (int y = c.y; y < c.y + c.h; y++)
        for (int x = c.x; x < c.x + c.w; x++) {
            int a = mask[(ulong)(y - dy) * cur_w + (x - dx)];
            if (a) gfx_blend(x, y, color, a);
        }
}

int ui_init(void)
{
    float s = (float)gfx_w() / 1920.0f, t = (float)gfx_h() / 1080.0f;
    s = s < t ? s : t;
    scale = s < 0.6f ? 0.6f : s > 3.0f ? 3.0f : s;
    make_background();
    make_cursor();
    kbd_cursor = !input_has_mouse();
    return bg.px != NULL;
}

/* ---------- 文字 ---------- */
int ui_text_w(const char *s, int px) { return DS(font_text_width(s, (float)px * scale) + 0.5f); }
/* 放不下（设计坐标下超过 w）就截断加省略号，比如 EZ 页里很长的启动项名字。放在静态缓冲里，下次调用会覆盖 */
void ui_text_clip(int x, int y, int w, const char *s, int px, u32 color)
{
    static char buf[512];
    float maxw = (float)w * scale, dotw = font_text_width("\xE2\x80\xA6", (float)px * scale), total = 0;   /* … */
    const char *p = s;
    int n = 0;
    if (ui_text_w(s, px) <= w) { ui_text(x, y, s, px, color); return; }
    for (;;) {
        const char *cs = p;
        int cp = utf8_next(&p);
        float adv;
        if (cp < 0) break;
        adv = (float)font_char_width(cp, (float)px * scale);
        if (total + adv + dotw > maxw || n + (int)(p - cs) > (int)sizeof(buf) - 4) break;
        while (cs < p) buf[n++] = *cs++;                /* 这个字放得下：收进来 */
        total += adv;
    }
    buf[n++] = (char)0xE2; buf[n++] = (char)0x80; buf[n++] = (char)0xA6; buf[n] = 0;
    ui_text(x, y, buf, px, color);
}
void ui_text(int x, int y, const char *s, int px, u32 color) { font_draw(S(x), S(y), s, (float)px * scale, color, 255); }
void ui_text_v(int x, int y, const char *s, int px, u32 color, int alpha) { font_draw(S(x), S(y), s, (float)px * scale, color, alpha); }
void ui_text_c(int cx, int y, const char *s, int px, u32 color) { font_draw(S(cx) - (int)(font_text_width(s, (float)px * scale) * 0.5f + 0.5f), S(y), s, (float)px * scale, color, 255); }
void ui_text_r(int rx, int y, const char *s, int px, u32 color) { font_draw(S(rx) - font_text_width(s, (float)px * scale), S(y), s, (float)px * scale, color, 255); }

static int is_no_head(int cp)                    /* 行首禁则：这些标点不放在行首 */
{
    switch (cp) {
    case 0xFF0C: case 0x3002: case 0x3001: case 0xFF1B: case 0xFF1A: case 0xFF01: case 0xFF1F:
    case 0xFF09: case 0x300B: case 0x300D: case 0xFF05: case ',': case '.': case ';': case ':': case '!': case '?': case ')':
        return 1;
    default:
        return 0;
    }
}

/* 段落折行：逐字累加宽度，放不下就断行（中文逐字断，行首避开标点）。返回占用高度（设计像素）。 */
int ui_text_wrap(int x, int y, int w, const char *s, int px, u32 color, int line_h)
{
    static char buf[4096];
    /* 这两张表放静态区不放栈上：两个数组共 24KB，真机上程序是被 GRUB 链式加载的，栈是固件给的，未必有余量。
     * 本函数不重入（下面的绘制不会再调回来），放静态区是安全的。 */
    static const char *starts[2048];
    static float widths[2048];
    int n = 0, lines = 0, cp;
    const char *line_start = s, *p = s;
    float maxw = (float)w * scale, fpx = (float)px * scale, total = 0;
    for (;;) {
        const char *cs = p;
        cp = utf8_next(&p);
        if (cp < 0 || cp == '\n') {
            ulong len = (ulong)(cs - line_start);
            if (len >= sizeof(buf)) len = sizeof(buf) - 1;
            memcpy(buf, line_start, len); buf[len] = 0;
            font_draw(S(x), S(y + lines * line_h), buf, fpx, color, 255);
            lines++;
            if (cp < 0) break;
            line_start = p; n = 0; total = 0;
            continue;
        }
        float adv = (float)font_char_width(cp, fpx);
        starts[n] = cs; widths[n] = adv; n++;
        if (total + adv > maxw && n > 1) {
            int cut = n - 1;                    /* 当前这个字放到下一行 */
            if (is_no_head(cp) && cut > 1) cut--;
            ulong len = (ulong)(starts[cut] - line_start);
            if (len >= sizeof(buf)) len = sizeof(buf) - 1;
            memcpy(buf, line_start, len); buf[len] = 0;
            font_draw(S(x), S(y + lines * line_h), buf, fpx, color, 255);
            lines++;
            float rest = 0;
            for (int i = cut; i < n; i++) { starts[i - cut] = starts[i]; widths[i - cut] = widths[i]; rest += widths[i]; }
            n -= cut; total = rest; line_start = starts[0];
        } else total += adv;
        if (n >= (int)ARRAY_SIZE(starts)) break;
    }
    return lines * line_h;
}

/* ---------- 帧循环 ---------- */
int ui_frame_begin(void)
{
    if (!kbd_cursor) { mx = DS(mouse.x); my = DS(mouse.y); }
    int redraw = invalidated || mouse.moved || mouse.down_edge || mouse.up_edge || animating || popup.open;
    invalidated = 0;
    animating = 0;
    frame_no++;
    return redraw;
}

void ui_frame_end(void)
{
    /* 有过按下/松开的这一帧之后必须再画一帧：控件在"松开"那一帧才改状态，有些结果（比如对话框选了哪个按钮）
     * 要等下一次调用才交回，而下一帧没有鼠标边沿，不强制重画就没人来取了（2026-12-03 交互测试抓到） */
    if (mouse.down_edge || mouse.up_edge) invalidated = 1;
    /* 下拉弹出层：画在所有控件之上；点选项选中，点别处关闭 */
    if (popup.open) {
        rect_t r = popup.r;
        gfx_fill_a(RS((rect_t){r.x + 2, r.y + 3, r.w, r.h}), 0xFF000000u, 110);
        gfx_round_rect(RS(r), S(8), COL_PANEL_HI, 255);
        gfx_round_border(RS(r), S(8), 1, COL_BORDER, 255);
        for (int i = 0; i < popup.n; i++) {
            rect_t row = {r.x + 4, r.y + 4 + i * 36, r.w - 8, 36};
            if (row.y + row.h > r.y + r.h) break;
            int hov = pt_in(mx, my, row);
            if (hov) gfx_round_rect(RS(row), S(5), COL_ACCENT, 40);
            ui_text(row.x + 12, row.y + 7, popup.opts[i], 15, i == *popup.sel ? COL_ACCENT_HI : COL_TEXT);
            if (i == *popup.sel) ui_text_r(row.x + row.w - 12, row.y + 7, "✓", 15, COL_ACCENT_HI);
            if (hov && mouse_down(0)) { *popup.sel = i; popup.open = 0; }
        }
        if (mouse_down(0) && frame_no != popup.open_frame && !pt_in(mx, my, r)) popup.open = 0;
    }
    /* 指针 */
    if (!kbd_cursor || input_has_mouse()) {
        int cx = mouse.x - S(1), cy = mouse.y - S(1);
        blit_mask(cur_edge, cx, cy, 0xFF000000u);
        blit_mask(cur_fill, cx, cy, 0xFFFFFFFFu);
    } else {
        gfx_round_border((rect_t){mouse.x - S(10), mouse.y - S(10), S(20), S(20)}, S(10), 2, COL_ACCENT_HI, 255);
    }
}

void ui_background(void) { if (bg.px) gfx_copy(&bg, 0, 0); }

/* ---------- 面板与文字控件 ---------- */
void ui_panel(rect_t r)
{
    gfx_fill_a(RS((rect_t){r.x + 1, r.y + 4, r.w, r.h}), 0xFF000000u, 90);      /* 投影 */
    gfx_round_rect(RS(r), S(10), COL_PANEL, 242);
    gfx_round_border(RS(r), S(10), 1, COL_BORDER, 255);
}

static void button_face(rect_t r, int style, int hover, int pressed)
{
    u32 c = style == BTN_ACCENT ? (pressed ? COL_ACCENT_HI : hover ? COL_ACCENT_HI : COL_ACCENT) :
            style == BTN_DANGER ? (pressed ? C(0xF0, 0x78, 0x64) : hover ? C(0xEE, 0x6A, 0x54) : COL_DANGER) :
            style == BTN_GHOST ? (hover ? COL_PANEL_HI : COL_PANEL) :
            (pressed ? C(0x2E, 0x36, 0x40) : hover ? C(0x2A, 0x31, 0x3B) : COL_PANEL_HI);
    gfx_round_rect(RS(r), S(6), c, style == BTN_GHOST ? 200 : 255);
    if (style == BTN_NORMAL || style == BTN_GHOST) gfx_round_border(RS(r), S(6), 1, hover ? COL_ACCENT : COL_BORDER, 255);
}

int ui_button(void *id, rect_t r, const char *text, int style)
{
    int hover = ui_hit(r);
    if (hover && mouse_down(0)) active_id = id;
    int clicked = 0;
    if (active_id == id && mouse_up(0)) { active_id = NULL; clicked = pt_in(mx, my, r); }
    int pressed = active_id == id && mouse_held(0);
    button_face(r, style, hover, pressed);
    ui_text_c(r.x + r.w / 2, r.y + (r.h - 16) / 2, text, 16, style == BTN_NORMAL || style == BTN_GHOST ? COL_TEXT : 0xFFFFFFFFu);
    return clicked;
}

/* 页面直接画的几种形状：设计坐标进，内部换算 */
void ui_round_rect(rect_t r, int radius, u32 color, int alpha) { gfx_round_rect(RS(r), S(radius), color, alpha); }
void ui_round_border(rect_t r, int radius, int width, u32 color, int alpha) { gfx_round_border(RS(r), S(radius), width, color, alpha); }
void ui_hline(int x1, int x2, int y, u32 color, int alpha) { gfx_hline(S(x1), S(x2), S(y), color, alpha); }

int ui_click_region(void *id, rect_t r)
{
    if (ui_hit(r) && mouse_down(0)) active_id = id;
    if (active_id == id && mouse_up(0)) { active_id = NULL; return pt_in(mx, my, r); }
    return 0;
}

int ui_row(void *id, rect_t r)
{
    int hover = ui_hit(r);
    if (hover) gfx_round_rect(RS(r), S(6), COL_ACCENT, 38);
    if (hover && mouse_down(0)) active_id = id;
    int clicked = 0;
    if (active_id == id && mouse_up(0)) { active_id = NULL; clicked = pt_in(mx, my, r); }
    return clicked;
}

int ui_toggle(void *id, rect_t r, int *value)
{
    int hover = ui_hit(r);
    if (hover && mouse_down(0)) active_id = id;
    int clicked = 0;
    if (active_id == id && mouse_up(0)) { active_id = NULL; clicked = pt_in(mx, my, r); }
    int on = *value != 0;
    if (clicked) { *value = !on; on = !on; }
    u32 track = on ? (hover ? COL_ACCENT_HI : COL_ACCENT) : COL_BORDER;
    gfx_round_rect(RS(r), S(r.h / 2), track, 255);
    int kx = on ? r.x + r.w - r.h / 2 : r.x + r.h / 2;
    gfx_circle(S(kx), S(r.y + r.h / 2), S(r.h / 2 - 3), 0xFFFFFFFFu);
    return clicked;
}

int ui_stepper(void *id, rect_t r, int *value, int step, int lo, int hi)
{
    int before = *value;
    char *s = fmt("%d", (s64)*value);
    int half = r.h;
    if (ui_button((char *)id + 1, (rect_t){r.x, r.y, half, r.h}, "−", BTN_NORMAL)) *value = CLAMP(*value - step, lo, hi);
    if (ui_button((char *)id + 2, (rect_t){r.x + r.w - half, r.y, half, r.h}, "+", BTN_NORMAL)) *value = CLAMP(*value + step, lo, hi);
    rect_t mid = {r.x + half + 8, r.y, r.w - 2 * half - 16, r.h};
    gfx_round_rect(RS(mid), S(6), COL_PANEL, 255);
    gfx_round_border(RS(mid), S(6), 1, COL_BORDER, 255);
    if (s) { ui_text_c(mid.x + mid.w / 2, mid.y + (mid.h - 16) / 2, s, 16, COL_TEXT); free(s); }
    return *value != before;
}

int ui_dropdown(void *id, rect_t r, const char *const *opts, int n, int *sel)
{
    if (*sel < 0) *sel = 0;
    if (*sel >= n) *sel = n - 1;
    int hover = ui_hit(r);
    if (popup.open && popup.owner == id) { popup.r = (rect_t){r.x, r.y + r.h + 4, r.w, MIN(n, 8) * 36 + 8}; popup.opts = opts; popup.n = n; popup.sel = sel; }
    if (hover && mouse_down(0)) {
        if (popup.open) popup.open = 0;
        else { popup.owner = id; popup.open = 1; popup.open_frame = frame_no + 1; popup.r = (rect_t){r.x, r.y + r.h + 4, r.w, MIN(n, 8) * 36 + 8}; popup.opts = opts; popup.n = n; popup.sel = sel; }
        active_id = NULL;
    }
    gfx_round_rect(RS(r), S(6), hover ? COL_PANEL_HI : COL_PANEL, 255);
    gfx_round_border(RS(r), S(6), 1, popup.open && popup.owner == id ? COL_ACCENT : COL_BORDER, 255);
    if (n > 0) ui_text(r.x + 14, r.y + (r.h - 16) / 2, opts[*sel], 16, COL_TEXT);
    ui_text_r(r.x + r.w - 14, r.y + (r.h - 18) / 2, popup.open ? "▴" : "▾", 17, COL_TEXT_DIM);
    return 0;
}

/* 分段切换（顶栏的模式开关）：返回 1 表示选中项变了 */
int ui_segment(void *id, rect_t r, const char *const *labels, int n, int *sel)
{
    int changed = 0;
    gfx_round_rect(RS(r), S(r.h / 2), COL_PANEL, 225);
    gfx_round_border(RS(r), S(r.h / 2), 1, COL_BORDER, 255);
    int seg = r.w / n;
    for (int i = 0; i < n; i++) {
        rect_t b = {r.x + i * seg + 3, r.y + 3, seg - 6, r.h - 6};
        int hover = ui_hit(b);
        if (i == *sel) gfx_round_rect(RS(b), S(b.h / 2), COL_ACCENT, 255);
        else if (hover) gfx_round_rect(RS(b), S(b.h / 2), COL_PANEL_HI, 255);
        if (hover && mouse_down(0)) active_id = (char *)id + i;
        if (active_id == (void *)((char *)id + i) && mouse_up(0)) {
            active_id = NULL;
            if (pt_in(mx, my, b) && *sel != i) { *sel = i; changed = 1; }
        }
        ui_text_c(b.x + b.w / 2, b.y + (b.h - 16) / 2, labels[i], 16, i == *sel ? 0xFFFFFFFFu : COL_TEXT_DIM);
    }
    (void)changed;
    return changed;
}

/* ---------- 对话框：盖住整屏，底层控件被 ui_blocked() 挡住 ---------- */
int ui_modal(const char *title, const char *text, const char *const *buttons, int n)
{
    if (modal.pending >= 0) { int r = modal.pending; modal.pending = -1; modal.open = 0; invalidated = 1; return r; }
    modal.open = 1;
    modal.title = title; modal.text = text; modal.btns = buttons; modal.n = n;
    gfx_fill_a(gfx_screen(), 0xFF000000u, 150);
    int W = 560, dw = ui_design_w(), dh = ui_design_h();
    int text_h = ui_text_wrap(0, -10000, W - 64, text, 16, COL_TEXT_DIM, 26);       /* 先量一遍高度 */
    int H = 72 + text_h + 28 + 40 + 28;
    rect_t r = {(dw - W) / 2, (dh - H) / 2, W, H};
    ui_panel(r);
    ui_text(r.x + 32, r.y + 26, title, 22, COL_TEXT);
    ui_text_wrap(r.x + 32, r.y + 72, W - 64, text, 16, COL_TEXT_DIM, 26);
    int bw = 150, bx = r.x + W - 32 - (bw + 12) * n + 12, by = r.y + H - 28 - 40;
    for (int i = 0; i < n; i++) {
        rect_t b = {bx + i * (bw + 12), by, bw, 40};
        int hover = pt_in(mx, my, b);
        void *bid = (char *)&modal.btns + i;
        if (hover && mouse_down(0)) { active_id = bid; logf("modal: press %d at %d,%d", (s64)i, (s64)mx, (s64)my); }
        int clicked = 0;
        if (active_id == bid && mouse_up(0)) { active_id = NULL; clicked = pt_in(mx, my, b); }
        if (clicked) { modal.pending = i; logf("modal: click %d", (s64)i); }
        button_face(b, i == 0 ? BTN_ACCENT : BTN_NORMAL, hover, 0);
        ui_text_c(b.x + b.w / 2, b.y + 12, buttons[i], 16, i == 0 ? 0xFFFFFFFFu : COL_TEXT);
    }
    return -1;
}
