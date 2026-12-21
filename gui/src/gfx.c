/* 画布与绘制，见 gfx.h。
 * 刷屏：这台机器的 GOP（AMD AtomBIOS 的 ARM64 驱动）Blt 是纯 CPU 逐像素循环，且帧缓冲行距按 64 像素对齐
 * （PixelsPerScanLine 不等于水平分辨率）。所以默认按 PixelsPerScanLine 直接写帧缓冲，格式对不上才退回 Blt。 */
#include "w510.h"
#include "gfx.h"
#include "mymath.h"

static EFI_GRAPHICS_OUTPUT_PROTOCOL *gop;
static canvas_t back;
static rect_t clips[32];
static int nclip;
static rect_t dirty;
static u32 *fb;
static int fb_pitch, fb_fmt, fb_mode;  /* fb_fmt: 1 = BGRX（和后台缓冲同序），2 = RGBX（要换通道），0 = 别的格式，只能 Blt；
                                         * fb_mode: 0 = 用 Blt 送显，非 0 = 按 fb_fmt 直写帧缓冲 */
static u64 presented;
static char mode_info[160];
static EFI_GUID gop_guid = EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID;
static ulong back_cap;                 /* back.px 里已分配的像素数 */

static int gfx_init_mode(void);

canvas_t *gfx_back(void) { return &back; }
int gfx_w(void) { return back.w; }
int gfx_h(void) { return back.h; }
rect_t gfx_screen(void) { return (rect_t){0, 0, back.w, back.h}; }
u64 gfx_present_bytes(void) { return presented; }
const char *gfx_mode_info(void) { return mode_info; }

rect_t rect_and(rect_t a, rect_t b)
{
    int x0 = MAX(a.x, b.x), y0 = MAX(a.y, b.y), x1 = MIN(a.x + a.w, b.x + b.w), y1 = MIN(a.y + a.h, b.y + b.h);
    if (x1 <= x0 || y1 <= y0) return (rect_t){0, 0, 0, 0};
    return (rect_t){x0, y0, x1 - x0, y1 - y0};
}

static void touch(rect_t r)
{
    r = rect_and(r, gfx_screen());
    if (r.w <= 0 || r.h <= 0) return;
    if (dirty.w <= 0) { dirty = r; return; }
    int x1 = MAX(dirty.x + dirty.w, r.x + r.w), y1 = MAX(dirty.y + dirty.h, r.y + r.h);
    dirty.x = MIN(dirty.x, r.x); dirty.y = MIN(dirty.y, r.y);
    dirty.w = x1 - dirty.x; dirty.h = y1 - dirty.y;
}

static rect_t cur_clip(void) { return nclip ? clips[nclip - 1] : gfx_screen(); }

void gfx_clip_push(rect_t r)
{
    if (nclip >= (int)ARRAY_SIZE(clips)) return;
    clips[nclip] = nclip ? rect_and(r, clips[nclip - 1]) : rect_and(r, gfx_screen());
    nclip++;
}

void gfx_clip_pop(void) { if (nclip > 0) nclip--; }

static inline int inside(int x, int y, rect_t c) { return x >= c.x && y >= c.y && x < c.x + c.w && y < c.y + c.h; }

void gfx_blend(int x, int y, u32 c, int a)
{
    if (!inside(x, y, cur_clip())) return;
    u32 *p = &back.px[(ulong)y * back.w + x];
    if (a >= 255) { *p = c; return; }
    if (a <= 0) return;
    u32 d = *p;
    u32 r = (((c >> 16) & 255) * (u32)a + ((d >> 16) & 255) * (u32)(255 - a));
    u32 g = (((c >> 8) & 255) * (u32)a + ((d >> 8) & 255) * (u32)(255 - a));
    u32 b = ((c & 255) * (u32)a + (d & 255) * (u32)(255 - a));
    *p = 0xFF000000u | (((r + (r >> 8)) & 0xFF00u) << 8) | ((g + (g >> 8)) & 0xFF00u) | ((b + (b >> 8)) >> 8);
}

void gfx_fill_a(rect_t rect, u32 color, int alpha)
{
    touch(rect);
    rect_t r = rect_and(rect, cur_clip());
    if (r.w <= 0 || r.h <= 0 || alpha <= 0) return;
    if (alpha >= 255) {
        for (int y = r.y; y < r.y + r.h; y++) {
            u32 *px = &back.px[(ulong)y * back.w + r.x];
            for (int x = 0; x < r.w; x++) px[x] = color;
        }
        return;
    }
    for (int y = r.y; y < r.y + r.h; y++) {
        u32 *p = &back.px[(ulong)y * back.w + r.x];
        for (int x = 0; x < r.w; x++, p++) {
            u32 d = *p;
            u32 cr = (((color >> 16) & 255) * (u32)alpha + ((d >> 16) & 255) * (u32)(255 - alpha));
            u32 cg = (((color >> 8) & 255) * (u32)alpha + ((d >> 8) & 255) * (u32)(255 - alpha));
            u32 cb = ((color & 255) * (u32)alpha + (d & 255) * (u32)(255 - alpha));
            *p = 0xFF000000u | (((cr + (cr >> 8)) & 0xFF00u) << 8) | ((cg + (cg >> 8)) & 0xFF00u) | ((cb + (cb >> 8)) >> 8);
        }
    }
}

void gfx_fill(rect_t r, u32 color) { gfx_fill_a(r, color, 255); }

void gfx_circle(int cx, int cy, int radius, u32 color)
{
    if (radius <= 0) return;
    rect_t r = {cx - radius - 1, cy - radius - 1, 2 * radius + 3, 2 * radius + 3};
    touch(r);
    rect_t c = rect_and(r, cur_clip());
    float fr = (float)radius;
    for (int y = c.y; y < c.y + c.h; y++)
        for (int x = c.x; x < c.x + c.w; x++) {
            float dx = x + 0.5f - cx, dy = y + 0.5f - cy;
            int a = (int)((0.5f - (m_sqrtf(dx * dx + dy * dy) - fr)) * 255.0f + 0.5f);
            if (a > 0) gfx_blend(x, y, color, MIN(a, 255));
        }
}

void gfx_hline(int x0, int x1, int y, u32 color, int alpha)
{
    if (x1 < x0) { int t = x0; x0 = x1; x1 = t; }
    gfx_fill_a((rect_t){x0, y, x1 - x0 + 1, 1}, color, alpha);
}

/* 圆角矩形的有符号距离（px,py 相对矩形中心）：d<0 在内部，d=0 在边界 */
static inline float sdf_round(float px, float py, float hw, float hh, float rad)
{
    float qx = m_fabsf(px) - (hw - rad), qy = m_fabsf(py) - (hh - rad);
    float ax = qx > 0 ? qx : 0, ay = qy > 0 ? qy : 0;
    float m = qx > qy ? qx : qy;
    return m_sqrtf(ax * ax + ay * ay) + (m < 0 ? m : 0) - rad;
}

static inline int coverage(float d, int alpha)
{
    float c = (0.5f - d) * (float)alpha + 0.5f;
    return c <= 0 ? 0 : c >= (float)alpha ? alpha : (int)c;
}

static int clamp_radius(rect_t r, int radius)
{
    if (radius <= 0) return 0;
    int m = MIN(r.w, r.h) / 2;
    return radius > m ? m : radius;
}

void gfx_round_rect(rect_t rect, int radius, u32 color, int alpha)
{
    touch(rect);
    rect_t r = rect_and(rect, gfx_screen());
    if (r.w <= 0 || r.h <= 0) return;
    int rad = clamp_radius(r, radius);
    if (rad <= 0) { gfx_fill_a(rect, color, alpha); return; }
    /* 中间十字区域整块填，只有四个角逐像素算覆盖度 */
    gfx_fill_a((rect_t){r.x + rad, r.y, r.w - 2 * rad, r.h}, color, alpha);
    gfx_fill_a((rect_t){r.x, r.y + rad, rad, r.h - 2 * rad}, color, alpha);
    gfx_fill_a((rect_t){r.x + r.w - rad, r.y + rad, rad, r.h - 2 * rad}, color, alpha);
    float cx = r.x + r.w * 0.5f, cy = r.y + r.h * 0.5f, hw = r.w * 0.5f, hh = r.h * 0.5f;
    rect_t clip = cur_clip();
    for (int pass = 0; pass < 4; pass++) {
        int x0 = (pass & 1) ? r.x + r.w - rad : r.x, y0 = (pass & 2) ? r.y + r.h - rad : r.y;
        for (int y = MAX(y0, clip.y); y < MIN(y0 + rad, clip.y + clip.h); y++)
            for (int x = MAX(x0, clip.x); x < MIN(x0 + rad, clip.x + clip.w); x++) {
                int a = coverage(sdf_round(x + 0.5f - cx, y + 0.5f - cy, hw, hh, (float)rad), alpha);
                if (a > 0) gfx_blend(x, y, color, a);
            }
    }
}

void gfx_round_border(rect_t rect, int radius, int border, u32 color, int alpha)
{
    touch(rect);
    rect_t r = rect_and(rect, gfx_screen());
    if (r.w <= 0 || r.h <= 0 || border <= 0) return;
    int rad = clamp_radius(r, radius);
    if (rad <= 0) {
        gfx_fill_a((rect_t){r.x, r.y, r.w, border}, color, alpha);
        gfx_fill_a((rect_t){r.x, r.y + r.h - border, r.w, border}, color, alpha);
        gfx_fill_a((rect_t){r.x, r.y + border, border, r.h - 2 * border}, color, alpha);
        gfx_fill_a((rect_t){r.x + r.w - border, r.y + border, border, r.h - 2 * border}, color, alpha);
        return;
    }
    /* 外轮廓和内轮廓（向内缩 border 像素）各算一次覆盖度，差值就是边框 */
    int radi = rad - border > 0 ? rad - border : 0;
    float cx = r.x + r.w * 0.5f, cy = r.y + r.h * 0.5f, hw = r.w * 0.5f, hh = r.h * 0.5f;
    float hwi = hw - border, hhi = hh - border;
    rect_t clip = cur_clip();
    for (int y = MAX(r.y, clip.y); y < MIN(r.y + r.h, clip.y + clip.h); y++) {
        int full = (y < r.y + border) || (y >= r.y + r.h - border);
        int xa = full ? r.x : r.x + r.w - rad - 1, xb = full ? r.x + r.w : r.x + r.w;
        xa = MAX(xa, clip.x); xb = MIN(xb, clip.x + clip.w);
        int xl0 = full ? -1 : MAX(r.x, clip.x), xl1 = full ? -1 : MIN(r.x + rad + 1, clip.x + clip.w);
        for (int seg = 0; seg < 2; seg++) {
            int x0 = seg ? xa : xl0, x1 = seg ? xb : xl1;
            for (int x = x0; x < x1; x++) {
                float px = x + 0.5f - cx, py = y + 0.5f - cy;
                int co = coverage(sdf_round(px, py, hw, hh, (float)rad), 255);
                if (co <= 0) continue;
                int ci = coverage(sdf_round(px, py, hwi, hhi, (float)radi), 255);
                int a = co - ci;
                if (a > 0) { a = (a * alpha + 127) / 255; if (a > 0) gfx_blend(x, y, color, a); }
            }
        }
    }
}

void gfx_copy(const canvas_t *src, int dx, int dy)
{
    rect_t r = rect_and((rect_t){dx, dy, src->w, src->h}, cur_clip());
    if (r.w <= 0 || r.h <= 0) return;
    touch(r);
    for (int y = 0; y < r.h; y++)
        memcpy(&back.px[(ulong)(r.y + y) * back.w + r.x], &src->px[(ulong)(r.y + y - dy) * src->w + (r.x - dx)], (ulong)r.w * 4);
}

int gfx_set_mode(int w, int h)
{
    if (!gop) return 0;
    UINT32 best = gop->Mode->Mode, bw = 0, bh = 0;
    for (UINT32 m = 0; m < gop->Mode->MaxMode; m++) {
        EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info = NULL;
        UINTN sz = 0;
        if (EFI_ERROR(gop->QueryMode(gop, m, &sz, &info)) || !info) continue;
        UINT32 mw = info->HorizontalResolution, mh = info->VerticalResolution;
        BS->FreePool(info);
        if (mw <= (UINT32)w && mh <= (UINT32)h && (ulong)mw * mh > (ulong)bw * bh) { best = m; bw = mw; bh = mh; }
    }
    if (best == gop->Mode->Mode) return 1;
    EFI_STATUS s = gop->SetMode(gop, best);
    return EFI_ERROR(s) ? 0 : (gfx_init_mode(), 1);
}

void gfx_present(void)
{
    if (dirty.w <= 0) return;
    rect_t r = dirty;
    dirty.w = 0;
    presented += (ulong)r.w * r.h * 4;
    if (fb_mode) {
        for (int y = r.y; y < r.y + r.h; y++) {
            u32 *dst = fb + (ulong)y * fb_pitch + r.x, *src = &back.px[(ulong)y * back.w + r.x];
            if (fb_mode == 1) memcpy(dst, src, (ulong)r.w * 4);
            else for (int x = 0; x < r.w; x++) { u32 c = src[x]; dst[x] = 0xFF000000u | ((c & 0xFF) << 16) | (c & 0xFF00) | ((c >> 16) & 0xFF); }
        }
        return;
    }
    gop->Blt(gop, (EFI_GRAPHICS_OUTPUT_BLT_PIXEL *)back.px, EfiBltBufferToVideo, r.x, r.y, r.x, r.y, r.w, r.h, back.w * 4);
}

int gfx_init_mode(void)
{
    EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info = gop->Mode->Info;
    back.w = info->HorizontalResolution;
    back.h = info->VerticalResolution;
    fb_pitch = info->PixelsPerScanLine;
    fb = (u32 *)(ulong)gop->Mode->FrameBufferBase;
    fb_fmt = info->PixelFormat == PixelBlueGreenRedReserved8BitPerColor ? 1 :
             info->PixelFormat == PixelRedGreenBlueReserved8BitPerColor ? 2 : 0;
    fb_mode = fb && fb_fmt ? fb_fmt : 0;
    ulong need = (ulong)back.w * back.h;
    if (back_cap < need) {                       /* 换到更大的模式要重新分配 */
        if (back.px) free(back.px);
        back.px = malloc(need * 4);
        back_cap = back.px ? need : 0;
    }
    if (!back.px) return 0;
    const char *pf = info->PixelFormat == PixelBlueGreenRedReserved8BitPerColor ? "BGRX" :
                     info->PixelFormat == PixelRedGreenBlueReserved8BitPerColor ? "RGBX" :
                     info->PixelFormat == PixelBitMask ? "BitMask" : "BltOnly";
    char *s = fmt("GOP %ux%u %s PixelsPerScanLine=%u FrameBuffer=0x%x/%x mode=%u/%u 直写=%d", (u64)back.w, (u64)back.h,
                  pf, (u64)info->PixelsPerScanLine, (u64)gop->Mode->FrameBufferBase, (u64)gop->Mode->FrameBufferSize,
                  (u64)gop->Mode->Mode, (u64)gop->Mode->MaxMode, (s64)fb_mode);
    if (s) { int i; for (i = 0; s[i] && i < (int)sizeof(mode_info) - 1; i++) mode_info[i] = s[i]; mode_info[i] = 0; free(s); }
    memset(back.px, 0, (ulong)back.w * back.h * 4);
    dirty = gfx_screen();
    return 1;
}

int gfx_init(void)
{
    EFI_STATUS s = BS->LocateProtocol(&gop_guid, NULL, (void **)&gop);
#ifdef GOP_MISSING_TEST
    gop = NULL; s = EFI_NOT_FOUND;          /* 测试用：QEMU 里 GOP 永远有，装作没有，把 gfx_bringup 那条路走一遍 */
#endif
    if (EFI_ERROR(s) || !gop) {
        logf("GOP not found: %x", (u64)s);
        gop = gfx_bringup();                  /* 这块固件不一定有现成的 GOP：查清情况再试一次，见 display.c */
    }
    if (!gop) return 0;
    if (!gfx_init_mode()) { logf("GOP init failed (no backbuffer)"); return 0; }
    logf("%s", gfx_mode_info());
    return 1;
}

/* ---- 直写帧缓冲的开关和细节（诊断用） ---- */
int gfx_direct_capable(void)            /* 有线性帧缓冲、且像素格式认得，才能直写 */
{
    return gop && gop->Mode && gop->Mode->Info && gop->Mode->FrameBufferBase && fb_fmt;
}

int gfx_direct_mode(void) { return fb_mode; }

void gfx_set_direct(int on)
{
    fb_mode = on && fb && fb_fmt ? fb_fmt : 0;
    dirty = gfx_screen();               /* 换了送显办法：整屏重刷一次 */
}

const char *gfx_format_detail(void)    /* 像素格式和通道掩码，放在静态缓冲里，下次调用会覆盖 */
{
    static char buf[200];
    if (!gop || !gop->Mode || !gop->Mode->Info) return "gop: none";
    EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info = gop->Mode->Info;
    char *s = fmt("PixelFormat=%d masks r=%x g=%x b=%x x=%x res=%u px=%u psl=%u fb=%x size=%x capable=%d", (s64)info->PixelFormat,
                  (u64)info->PixelInformation.RedMask, (u64)info->PixelInformation.GreenMask, (u64)info->PixelInformation.BlueMask,
                  (u64)info->PixelInformation.ReservedMask, (u64)info->HorizontalResolution, (u64)info->VerticalResolution,
                  (u64)info->PixelsPerScanLine, (u64)gop->Mode->FrameBufferBase, (u64)gop->Mode->FrameBufferSize, (s64)gfx_direct_capable());
    buf[0] = 0;
    if (s) { int i; for (i = 0; s[i] && i < (int)sizeof(buf) - 1; i++) buf[i] = s[i]; buf[i] = 0; free(s); }
    return buf;
}

const char *gfx_mode_list(void)         /* 固件给出的全部显示模式："modes: 0:1920x1080/1 1:…"，放在静态缓冲里，下次调用会覆盖 */
{
    static char buf[1024];
    buf[0] = 0;
    if (!gop || !gop->Mode) return buf;
    char *text = fmt("modes:");
    for (UINT32 m = 0; gop->Mode && m < gop->Mode->MaxMode && text; m++) {
        EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *mi = NULL;
        UINTN sz = 0;
        if (EFI_ERROR(gop->QueryMode(gop, m, &sz, &mi)) || !mi) continue;
        char *t = fmt("%s %u:%ux%u/%u", text, (u64)m, (u64)mi->HorizontalResolution, (u64)mi->VerticalResolution, (u64)mi->PixelFormat);
        BS->FreePool(mi);
        free(text);
        text = t;
    }
    if (!text) return buf;
    int i;
    for (i = 0; text[i] && i < (int)sizeof(buf) - 1; i++) buf[i] = text[i];
    buf[i] = 0;
    free(text);
    return buf;
}

static void put32(u8 *p, u32 v) { p[0] = (u8)v; p[1] = (u8)(v >> 8); p[2] = (u8)(v >> 16); p[3] = (u8)(v >> 24); }
static void put16(u8 *p, u32 v) { p[0] = (u8)v; p[1] = (u8)(v >> 8); }

/* 存成 24 位 BMP。max_w 非零且画面比它宽时按整数倍抽样缩小（4K 存成 1080p，文件小 4 倍）：截图是用来看清界面的，
 * 而 ESP 上未必放得下一张 25MB 的原图。 */
int gfx_save_bmp(const CHAR16 *path, int max_w)
{
    int step = max_w > 0 && back.w > max_w ? (back.w + max_w - 1) / max_w : 1;
    int w = back.w / step, h = back.h / step;
    int row = (w * 3 + 3) & ~3;
    u32 size = 54 + (u32)row * (u32)h;
    u8 *buf = zalloc(size);
    if (!buf) return 0;
    buf[0] = 'B'; buf[1] = 'M';
    put32(buf + 2, size); put32(buf + 10, 54); put32(buf + 14, 40);
    put32(buf + 18, (u32)w); put32(buf + 22, (u32)h);
    put16(buf + 26, 1); put16(buf + 28, 24); put32(buf + 34, (u32)row * (u32)h);
    for (int y = 0; y < h; y++) {
        u8 *o = buf + 54 + (ulong)(h - 1 - y) * row;
        const u32 *p = &back.px[(ulong)(y * step) * back.w];
        for (int x = 0; x < w; x++, o += 3) { u32 c = p[x * step]; o[0] = (u8)c; o[1] = (u8)(c >> 8); o[2] = (u8)(c >> 16); }
    }
    int ok = fs_write_file(path, buf, size);
    free(buf);
    return ok;
}
