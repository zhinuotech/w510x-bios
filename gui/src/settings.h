/* 设置项数据表：build/settings_data.c 由 gen_settings.py 从固件 Setup 模块的真实表单生成，这里放两边共用的类型。
 * 每个设置项 = OemConfig 变量里的一个字节；偏移、选项文字和取值、默认值、标志、显示条件都来自表单。 */
#ifndef SETTINGS_H
#define SETTINGS_H
#include "w510.h"

enum { SCAT_SECURITY, SCAT_BOOT, SCAT_ADVANCED, SCAT_POWER, SCAT_SYSTEM, SETTING_CAT_N };

#define SF_RESET     0x0001u                 /* 原表单带"需重启"标志 */
#define SF_HIDDEN    0x0002u                 /* 在原 Setup 界面里恒隐藏 */
#define SF_CALLBACK  0x0004u                 /* 原 Setup 改它时有回调：除了写变量还要做别的（例如同步给 EC） */
#define SF_READONLY  0x0008u                 /* 只读：只显示现值 */
#define SF_RISK(v)   ((u16)(0x0100u << (v))) /* 取值 v 有风险：选中后先弹确认框，位 8+v */
#define SF_IS_RISK(f, v) ((int)(((f) >> (8 + (v))) & 1u))

typedef struct {
    u16 qid;            /* 原表单里的 QuestionId，日志对照用 */
    u16 off;            /* 在 OemConfig 变量里的字节偏移 */
    u8 cat;             /* SCAT_* */
    u8 n_opts;          /* 选项个数（最多 4） */
    u8 opt0;            /* 第一个选项在 setting_opts 里的下标，这一项的选项连着放 */
    u8 defval;          /* 表单里的默认值（没有标准默认就取出厂默认；0xFF = 都没有） */
    u16 flags;          /* SF_* */
    u16 cap_off;        /* 0 = 没有条件；否则原界面在 oem[cap_off] == cap_val（cap_neg 为真时是不等于）时隐藏这一项 */
    u8 cap_val;
    u8 cap_neg;
    const char *label;  /* 中文名 */
    const char *desc;   /* 一句说明，没有就 NULL */
} setting_t;

typedef struct { const char *label; u8 val; } sopt_t;
typedef struct { u16 qid; u8 val; const char *text; } setting_risk_t;
typedef struct { u8 lo, hi; } setting_rng_t;     /* 这一项的风险条目是 setting_risks 的 [lo, hi) */

extern const sopt_t setting_opts[];
extern const setting_t settings[];
extern const int settings_n;                        /* 设置项个数 */
extern const char *const setting_cat_names[SETTING_CAT_N];
extern const setting_risk_t setting_risks[];
extern const setting_rng_t setting_risk_rng[];
extern const unsigned char oemconfig_ref[0x3FF];    /* 真机 OemConfig 的参考副本，只在模拟环境用 */

/* 表里下标为 i 的设置项取值 v 时的风险提示文字；没有风险返回 NULL */
const char *setting_risk_text(int i, int v);
/* 取值 v 是这一项的第几个选项；找不到返回 0 */
int setting_opt_index(const setting_t *s, int v);
/* 这一项在当前状态下是否适用（原界面此时会不会显示它） */
int setting_applicable(const setting_t *s);

#endif
