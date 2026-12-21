/* OemConfig 变量的读写。变量布局来自固件 Setup 模块的表单（见 gen_settings.py），GUID 用小端字节写死。 */
#include "w510.h"
#include "settings.h"
#include "oem.h"

static EFI_GUID oem_guid = { 0x42927B59, 0x58FC, 0x41BE, { 0x8F, 0x59, 0xD1, 0x7C, 0x02, 0x1A, 0x70, 0x13 } };
static u8 oem[OEM_SIZE], oem_orig[OEM_SIZE];     /* oem_orig：刚读进来时的样子，用来数改了几项 */
static int oem_dirty_f;
static u32 oem_attrs;
static int oem_loaded, oem_is_live;
static char oem_info_s[96];

int oem_init(void)
{
    UINTN n = sizeof(oem);
    EFI_STATUS s = RT->GetVariable(L"OemConfig", &oem_guid, &oem_attrs, &n, oem);
    if (!EFI_ERROR(s) && n == OEM_SIZE) {
        oem_loaded = oem_is_live = 1;
        char *t = fmt("OemConfig: live, attrs %x", (u64)oem_attrs);
        int i; for (i = 0; t && t[i] && i < (int)sizeof(oem_info_s) - 1; i++) oem_info_s[i] = t[i];
        oem_info_s[i] = 0; free(t);
        memcpy(oem_orig, oem, OEM_SIZE);
        return 1;
    }
    logf("OemConfig: GetVariable -> %x, size %d", (u64)s, (s64)n);
    (void)oem_attrs;
#ifdef EMULATED_NVRAM
    /* 模拟环境（QEMU）里没有这个变量：拿真机读数的副本当起点，写操作会落到模拟的 NVRAM 里 */
    memcpy(oem, oemconfig_ref, OEM_SIZE);
    oem_attrs = EFI_VARIABLE_NON_VOLATILE | EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS;
    oem_loaded = 1; oem_is_live = 0;
    char *t = "OemConfig: reference copy (emulated)";
    int i; for (i = 0; t[i] && i < (int)sizeof(oem_info_s) - 1; i++) oem_info_s[i] = t[i];
    oem_info_s[i] = 0;
    memcpy(oem_orig, oem, OEM_SIZE);
    return 1;
#else
    oem_info_s[0] = 0;
    return 0;
#endif
}

int oem_ok(void) { return oem_loaded; }
int oem_live(void) { return oem_is_live; }
u8 oem_get(u16 off) { return oem_loaded && off < OEM_SIZE ? oem[off] : 0; }

int oem_put(u16 off, u8 val, const char *what)
{
    if (!oem_loaded || off >= OEM_SIZE) return 0;
    if (oem[off] != val) {
        logf("OemConfig+0x%x %d->%d (%s)", (s64)off, (s64)oem[off], (s64)val, what);
        oem[off] = val;
        oem_dirty_f = 1;
    }
    return 1;
}

int oem_dirty(void) { return oem_dirty_f; }

int oem_commit(const char *what)
{
    if (!oem_loaded || !oem_dirty_f) return 1;
    oem_dirty_f = 0;
    u64 t0 = now_ms();
    EFI_STATUS s = RT->SetVariable(L"OemConfig", &oem_guid, oem_attrs, sizeof(oem), oem);
    logf("SetVariable OemConfig (%s): %x, %d ms", what, (u64)s, (s64)(now_ms() - t0));
    if (EFI_ERROR(s)) {
        /* 没写进去：内存回到 NVRAM 里的内容，界面显示的才和实际一致（模拟环境里没有真实变量，就保持原样） */
        UINTN n = sizeof(oem);
        if (!EFI_ERROR(RT->GetVariable(L"OemConfig", &oem_guid, NULL, &n, oem)) && n == OEM_SIZE) oem_dirty_f = 0;
        return 0;
    }
    return 1;
}

const char *oem_info(void) { return oem_info_s; }

int oem_changed(void)
{
    int n = 0;
    for (int i = 0; i < OEM_SIZE; i++) n += oem[i] != oem_orig[i];
    return n;
}

const char *setting_risk_text(int i, int v)
{
    if (i < 0 || i >= settings_n) return NULL;
    const setting_rng_t r = setting_risk_rng[i];
    for (int k = r.lo; k < r.hi; k++)
        if (setting_risks[k].val == v) return setting_risks[k].text;
    return NULL;
}

int setting_applicable(const setting_t *s)
{
    if (!s->cap_off) return 1;
    int equal = oem_get(s->cap_off) == s->cap_val;
    return s->cap_neg ? equal : !equal;              /* 原界面：equal（或 NOT equal）时隐藏 */
}

int setting_opt_index(const setting_t *s, int v)
{
    for (int k = 0; k < s->n_opts; k++)
        if (setting_opts[s->opt0 + k].val == v) return k;
    return 0;
}
