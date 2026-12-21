/* 文字渲染，见 font.h。stb_truetype（公有领域）需要把它用到的几个 libm/libc 函数指到我们自己的实现上。 */
#include "w510.h"
#include "gfx.h"
#include "font.h"
#include "mymath.h"

#define STBTT_ifloor(x)    ((int)m_floorf(x))
#define STBTT_iceil(x)     ((int)m_ceilf(x))
#define STBTT_sqrt(x)      m_sqrtf((float)(x))
#define STBTT_pow(x, y)    m_powf((float)(x), (float)(y))
#define STBTT_fmod(x, y)   m_fmodf((float)(x), (float)(y))
#define STBTT_cos(x)       m_cosf((float)(x))
#define STBTT_acos(x)      m_acosf((float)(x))
#define STBTT_fabs(x)      m_fabsf((float)(x))
#define STBTT_malloc(x, u) ((void)(u), malloc(x))
#define STBTT_free(x, u)   ((void)(u), free(x))
#define STBTT_assert(x)    ((void)0)
#define STBTT_strlen(x)    strlen(x)
#define STBTT_memcpy       memcpy
#define STBTT_memset       memset
#define STBTT_STATIC
#define STB_TRUETYPE_IMPLEMENTATION
#include "../lib/stb_truetype.h"

typedef struct glyph {
    u32 cp;
    u16 q;                       /* 字号，单位 1/4 像素 */
    u16 w, h;
    s16 xo, yo, adv;
    u8 *bits;                    /* 覆盖度，w*h 字节 */
    struct glyph *next;
} glyph_t;

#define GBUCKETS 16384
static glyph_t *cache[GBUCKETS];
static stbtt_fontinfo fnt;
static int ready;

int utf8_next(const char **p)
{
    const u8 *s = (const u8 *)*p;
    if (!*s) return -1;
    u32 cp = *s++;
    int extra = 0;
    if (cp >= 0xF0) { extra = 3; cp &= 0x07; }
    else if (cp >= 0xE0) { extra = 2; cp &= 0x0F; }
    else if (cp >= 0xC0) { extra = 1; cp &= 0x1F; }
    else if (cp >= 0x80) { *p = (const char *)s; return 0xFFFD; }
    while (extra-- && (*s & 0xC0) == 0x80) { cp = (cp << 6) | (*s++ & 0x3F); }
    *p = (const char *)s;
    return (int)cp;
}

int font_init(const unsigned char *data, int len)
{
    int off = stbtt_GetFontOffsetForIndex(data, 0);
    ready = off >= 0 && stbtt_InitFont(&fnt, data, off);
    if (ready) logf("font: ok, %d bytes, %d glyphs", (s64)len, (s64)fnt.numGlyphs);
    else logf("font: init FAILED (offset %d)", (s64)off);
    return ready;
}

static glyph_t *get_glyph(int cp, u16 q)
{
    float px = q * 0.25f;
    if (cp < 0) cp = 0xFFFD;
    u32 hsh = ((u32)cp * 2654435761u) ^ ((u32)q * 0x9E3779B9u);
    glyph_t **b = &cache[hsh & (GBUCKETS - 1)];
    for (glyph_t *g = *b; g; g = g->next)
        if (g->cp == (u32)cp && g->q == q) return g;
    float scale = stbtt_ScaleForMappingEmToPixels(&fnt, px);
    if (!stbtt_FindGlyphIndex(&fnt, cp)) cp = 0x3F;                 /* 缺字用 '?' 顶替 */
    glyph_t *g = zalloc(sizeof(*g));
    if (!g) return NULL;
    int w = 0, h = 0, xo = 0, yo = 0, adv = 0, lsb = 0;
    g->bits = stbtt_GetCodepointBitmapSubpixel(&fnt, scale, scale, 0, 0, cp, &w, &h, &xo, &yo);
    stbtt_GetCodepointHMetrics(&fnt, cp, &adv, &lsb);
    g->cp = cp; g->q = q;
    g->w = (u16)MAX(w, 0); g->h = (u16)MAX(h, 0);
    g->xo = (s16)xo; g->yo = (s16)yo; g->adv = (s16)(adv * scale + 0.5f);
    g->next = *b;
    *b = g;
    return g;
}

int font_draw(int x, int y, const char *s, float px, u32 color, int alpha)
{
    if (!ready) return x;
    u16 q = (u16)(px * 4.0f + 0.5f);
    int base = y + (int)(FONT_BASELINE * px + 0.5f);
    int cp;
    const char *p = s;
    while ((cp = utf8_next(&p)) >= 0) {
        if (cp == ' ') { x += (int)(px * 0.25f + 0.5f); continue; }
        glyph_t *g = get_glyph(cp, q);
        if (!g) continue;
        for (int j = 0; j < g->h; j++) {
            const u8 *row = g->bits + (ulong)j * g->w;
            int yy = base + g->yo + j, xx = x + g->xo;
            for (int i = 0; i < g->w; i++, xx++)
                if (row[i]) gfx_blend(xx, yy, color, alpha >= 255 ? row[i] : (row[i] * alpha + 127) / 255);
        }
        x += g->adv;
    }
    return x;
}

int font_char_width(int cp, float px)
{
    if (!ready) return 0;
    if (cp == ' ') return (int)(px * 0.25f + 0.5f);
    float scale = stbtt_ScaleForMappingEmToPixels(&fnt, px);
    if (!stbtt_FindGlyphIndex(&fnt, cp)) cp = 0x3F;
    int adv = 0, lsb = 0;
    stbtt_GetCodepointHMetrics(&fnt, cp, &adv, &lsb);
    return (int)(adv * scale + 0.5f);
}

int font_text_width(const char *s, float px)
{
    int w = 0, cp;
    const char *p = s;
    while ((cp = utf8_next(&p)) >= 0) w += font_char_width(cp, px);
    return w;
}
