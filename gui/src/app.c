/* W510x 图形设置界面 —— 入口、主循环、EZ 模式页面。
 * 由 GRUB chainload（或以后由 F2 热键）启动，运行在退出启动服务之前。
 * 原型阶段只做只读展示 + 启动顺序/等待时间两项可改；"退出"= 冷复位。
 * 编译时加 -DSELFTEST：启动 2.5 秒后自动存一张截图和运行日志，然后冷复位（QEMU 配合 -no-reboot 用）。 */
#include "w510.h"
#include "gfx.h"
#include "font.h"
#include "input.h"
#include "ui.h"
#include "info.h"
#include "settings.h"
#include "oem.h"
#include "f2entry.h"

enum { MODE_EZ, MODE_ADV };
static int mode = MODE_EZ;
static int confirm;                  /* 0 无；1 退出确认 */
static u64 t_start;
static int shot_no;
static u64 frame_ms_sum, present_ms_sum;
static int frames, perfs_done;
#ifdef SELFTEST
static int st_phase;                  /* 自测进度：0 未开始；1 已存 EZ 页截图、正要画高级页；2 结束 */
#endif
#if defined(DIAG) && !defined(SELFTEST)
#error "DIAG 依赖 SELFTEST 的主循环，build.sh --diag 会一起加上"
#endif

#ifdef DIAG
#include "fsutil.h"
/* 诊断版（build.sh --diag，和 --selftest 一起用）。第一次上真机时自测版没留下任何文件就退回了 GRUB：初始化或第一帧里的
 * 某一步在真机上出了事，而日志要等到 2.5 秒后截屏时才写盘。诊断版改成：日志文件一启动就打开并一直开着，每走一步就把
 * 整份日志从头写一遍（日志只增不减，不会留下旧尾巴）。哪一步出事，盘上的日志就停在那一步的前一行。
 * 送显先用 Blt（QEMU 里验过的路），两张截图存完后再单独试直写帧缓冲（见 diag_tail）。 */
static EFI_FILE_PROTOCOL *diag_file;  /* ESP 根目录下的 \W510UI_LOG.TXT，启动时打开一次 */
static u64 diag_t;
static int diag_frames0;

void diag_flush(void)
{
    if (!diag_file) return;
    char *s = log_buffer();
    UINTN n = strlen(s);
    if (EFI_ERROR(diag_file->SetPosition(diag_file, 0))) return;
    diag_file->Write(diag_file, &n, s);
    diag_file->Flush(diag_file);
}

#define DIAG_MARK(...)   do { logf(__VA_ARGS__); diag_flush(); } while (0)

static void diag_open_log(void)
{
    static CHAR16 lp[] = L"\\W510UI_LOG.TXT";
    static const CHAR16 marker[] = L"\\EFI\\ubuntu\\grubaa64.efi";
    EFI_HANDLE vol;
    EFI_FILE_PROTOCOL *root = NULL, *old = NULL;
    if (!fs_open_volume_with(marker, &vol, &root) || !root) { logf("diag: no volume with grubaa64.efi (ESP not found)"); return; }
    /* 上次留下的同名文件先删掉，日志里不能有旧的尾巴 */
    if (!EFI_ERROR(root->Open(root, &old, lp, EFI_FILE_MODE_READ, 0)) && old) old->Delete(old);
    EFI_STATUS s = root->Open(root, &diag_file, lp, EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_CREATE, 0);
    root->Close(root);
    if (EFI_ERROR(s) || !diag_file) { diag_file = NULL; logf("diag: cannot create log file: %x", (u64)s); }
}

/* 两张截图存完之后：试直写帧缓冲，再让画面停留一会儿给人看，最后冷复位。 */
static void diag_tail(void)
{
    if (st_phase < 2) return;
    if (st_phase == 2) {
        int cap = gfx_direct_capable();
        DIAG_MARK("diag: direct test: capable=%d %s", (s64)cap, gfx_format_detail());
        if (cap) { DIAG_MARK("diag: enabling direct framebuffer writes"); gfx_set_direct(1); ui_invalidate(); st_phase = 3; }
        else st_phase = 4;
        diag_t = now_ms(); diag_frames0 = frames;
        return;
    }
    if (st_phase == 3 && now_ms() - diag_t > 1500) {
        DIAG_MARK("diag: direct writes survived: %d frames in %d ms", (s64)(frames - diag_frames0), (s64)(now_ms() - diag_t));
        st_phase = 4; diag_t = now_ms();
        return;
    }
    if (st_phase == 4 && now_ms() - diag_t > 10000) {
        DIAG_MARK("diag: done; resetting");
        BS->Stall(200000);
        reset_cold();
    }
}
#endif

static void save_shot(void)
{
    CHAR16 name[64], lp[64];
    char *a = fmt("\\W510UI_SHOT%d.BMP", (u64)shot_no);
    utf8_to_utf16(a, name, (int)ARRAY_SIZE(name));
    free(a);
    u64 t0 = now_ms();
    int ok = gfx_save_bmp(name, 1920);
    logf("shot %d saved in %d ms", (s64)(ok ? shot_no : -1), (s64)(now_ms() - t0));     /* 测试脚本靠这一行判断可以继续发键 */
    if (ok) shot_no++;
#ifndef DIAG                    /* 诊断版的日志文件一直开着（diag_flush 负责写），这里不能再删了重建 */
    utf8_to_utf16("\\W510UI_LOG.TXT", lp, (int)ARRAY_SIZE(lp));
    fs_write_file(lp, log_buffer(), strlen(log_buffer()));
#else
    (void)lp;
#endif
}

static void toggle_mode(void) { mode = mode == MODE_EZ ? MODE_ADV : MODE_EZ; }

/* 把运行日志写到 ESP 根目录的 \W510UI_LOG.TXT（正式版在第一帧画完时写一次，自测/诊断版由截图流程写） */
static void log_to_disk(void)
{
    CHAR16 lp[64];
    utf8_to_utf16("\\W510UI_LOG.TXT", lp, (int)ARRAY_SIZE(lp));
    fs_write_file(lp, log_buffer(), strlen(log_buffer()));
}

static void handle_key(key_t k)
{
    if (k.scan == SCAN_F7) toggle_mode();
    else if (k.scan == SCAN_F12) save_shot();
    else if (k.ch == '\r' || k.ch == '\n' || k.ch == ' ') {
        logf("kbd click at %d,%d", (s64)mouse.x, (s64)mouse.y);
        input_kbd_click();
    }   /* 回车没有扫描码（UEFI 的 0x000D 是 F3），只报字符 13 */
    else if (k.scan == SCAN_F10 || k.scan == SCAN_ESC) confirm = 1;
    else if (k.scan == SCAN_UP || k.scan == SCAN_DOWN || k.scan == SCAN_LEFT || k.scan == SCAN_RIGHT) {
        /* 方向键挪指针（没有鼠标时用） */
        int step = S(24), nx = mouse.x + (k.scan == SCAN_LEFT ? -step : k.scan == SCAN_RIGHT ? step : 0);
        int ny = mouse.y + (k.scan == SCAN_UP ? -step : k.scan == SCAN_DOWN ? step : 0);
        ui_cursor_at(DS(nx), DS(ny));
        mouse.moved = 1;
    }
    logf("key scan=%04x ch=%04x", (u64)k.scan, (u64)k.ch);
}

/* ---------- 顶栏 / 底栏 ---------- */
static void top_bar(void)
{
    int DW = ui_design_w();
    ui_text(64, 18, "W510", 32, COL_ACCENT_HI);
    ui_text(64 + ui_text_w("W510", 32) + 16, 30, "UEFI 设置工具", 17, COL_TEXT_DIM);
    static const char *const tabs[] = {"EZ 模式", "高级模式"};
    int sel = mode;
    rect_t pill = {DW - 64 - 372, 16, 372, 44};
    if (ui_segment(&mode, pill, tabs, 2, &sel)) mode = sel;
    ui_text_r(DW - 64 - 372 - 20, 30, "简体中文", 15, COL_TEXT_DIM);
}

/* 把两段文字拼进一个静态缓冲区（给提示框用；下次调用会覆盖） */
static const char *join2(const char *a, const char *b)
{
    static char buf[256];
    char *t = fmt("%s%s", a, b);
    int i;
    for (i = 0; t && t[i] && i < (int)sizeof(buf) - 1; i++) buf[i] = t[i];
    buf[i] = 0;
    free(t);
    return buf;
}

static int restore_ask;                /* "恢复出厂设置"的确认框开着（定义和用法在后面） */
static int f2_ask, orig_ask;           /* "F2 设置"、"原 Setup 界面"的确认框开着 */
static void setting_apply(int i, int v);

static void bottom_bar(void)
{
    static const char *const hint_adv = "F7 切换模式    F10 保存并重启    F12 截图    Esc 退出";
    static const char *const hint_ez = "F7  切换 EZ / 高级模式      F10  保存并重启      F12  截图      Esc  退出";
    int DW = ui_design_w(), DH = ui_design_h(), gap = 12, x = DW - 64;
    gfx_hline(S(0), S(DW), S(DH - 84), COL_BORDER, 200);
    /* 右侧按钮组从右往左排，位置都相对右边缘算。"原 Setup 界面"和"F2 设置"原来写死的是 1920 宽度下的位置，
     * 12-03 真机在 800×600 下它们和右对齐的按钮撞在了一起。 */
    rect_t quit = {x -= 150, DH - 66, 150, 44};
    rect_t save = {x -= gap + 190, DH - 66, 190, 44};
    rect_t restore = {x -= gap + 170, DH - 66, 170, 44};
    rect_t f2 = {x -= gap + 110, DH - 66, 110, 44};
    rect_t orig = {x -= gap + 150, DH - 66, 150, 44};
    int group_left = mode == MODE_ADV ? x : save.x;      /* 按钮组的左缘 */
    if (mode == MODE_ADV) {             /* 先画靠左的：万一挤到一起，常用按钮盖在上面 */
        if (ui_button("origsetup", orig, "原 Setup 界面", BTN_GHOST)) orig_ask = 1;
        if (ui_button("f2setup", f2, "F2 设置", BTN_GHOST)) f2_ask = 1;
        if (oem_ok() && ui_button("restore", restore, "恢复出厂设置", BTN_GHOST)) restore_ask = 1;
    }
    if (oem_dirty()) ui_text(64, DH - 49, "正在写入设置，请稍候…", 15, COL_ACCENT_HI);
    else if (oem_changed()) {
        char *t = fmt("已修改 %d 项，重启后生效", (s64)oem_changed());
        if (t) ui_text(64, DH - 49, t, 15, COL_ACCENT_HI);
        free(t);
    }
    if (ui_button("quit", quit, "退出", BTN_NORMAL)) confirm = 1;
    if (ui_button("save", save, "保存并重启", BTN_ACCENT)) confirm = 1;
    /* 热键提示最后画，放得下才画（窄屏放不下就不画，按钮要紧） */
    if (mode == MODE_ADV) {
        if (340 + ui_text_w(hint_adv, 14) < group_left - 24) ui_text(340, DH - 49, hint_adv, 14, COL_TEXT_DIM);
    } else {
        int w = ui_text_w(hint_ez, 15);
        if (DW / 2 + w / 2 < save.x - 24) ui_text_c(DW / 2, DH - 56, hint_ez, 15, COL_TEXT_DIM);
        else if (64 + w < save.x - 24) ui_text(64, DH - 56, hint_ez, 15, COL_TEXT_DIM);
    }
}

/* ---------- EZ 模式 ---------- */
static int tile_w = 600;                /* 信息栏一栏的宽度（设计像素），page_ez 每帧按面板宽度设置 */
static void tile(int x, int y, const char *label, const char *value)
{
    ui_text(x, y, label, 14, COL_TEXT_FAINT);
    ui_text_clip(x, y + 24, tile_w, value && *value ? value : "—", 18, COL_TEXT);   /* 值太长（比如很长的固件名）不能压到右边的栏目 */
}

static void page_ez(void)
{
    int DW = ui_design_w(), DH = ui_design_h();
    int left_w = DW * 56 / 100 - 64;
    rect_t A = {64, 104, left_w, DH - 104 - 104}, B = {64 + left_w + 24, 104, DW - 64 - (64 + left_w + 24), A.h};
    ui_panel(A);
    ui_panel(B);
    ui_text(A.x + 32, A.y + 24, "系统信息", 22, COL_TEXT);

    int colw = (A.w - 64) / 2, x0 = A.x + 32, y0 = A.y + 86, rowh = 78;
    tile_w = colw - 16;
    char *mem = fmt("%d MB", (s64)info.mem_mb), *cores = NULL;
    if (info.cores || info.threads) cores = fmt("%d 核 / %d 线程", (s64)info.cores, (s64)info.threads);
    tile(x0, y0, "BIOS 版本", info_firmware());
    tile(x0 + colw, y0, "构建日期", info.bios_date);
    tile(x0, y0 + rowh, "处理器", info.cpu);
    tile(x0 + colw, y0 + rowh, "内存", mem);
    tile(x0, y0 + 2 * rowh, "主板", info.board);
    tile(x0 + colw, y0 + 2 * rowh, "型号", info.product);
    tile(x0, y0 + 3 * rowh, "序列号", info.serial);
    tile(x0 + colw, y0 + 3 * rowh, "处理器规模", cores);
    free(mem); free(cores);

    ui_text(B.x + 32, B.y + 24, "启动顺序", 22, COL_TEXT);
    int n = info.boot_n;
    for (int i = 0; i < n && i < 8; i++) {
        rect_t row = {B.x + 24, B.y + 76 + i * 54, B.w - 48, 46};
        ui_row(&info.boot_desc[i], row);
        char *num = fmt("%d", (s64)(i + 1));
        if (num) { ui_text_c(row.x + 26, row.y + 13, num, 16, COL_ACCENT_HI); free(num); }
        ui_text_clip(row.x + 56, row.y + 13, row.w - 92 - 16 - 56, info.boot_desc[i], 16, COL_TEXT);   /* 名字再长也不能压到右边的按钮 */
        if (i > 0 && ui_button((char *)&info.boot_desc[i] + 1, (rect_t){row.x + row.w - 92, row.y + 5, 36, 36}, "↑", BTN_GHOST))
            info_boot_move(i, i - 1);
        if (i < n - 1 && ui_button((char *)&info.boot_desc[i] + 2, (rect_t){row.x + row.w - 48, row.y + 5, 36, 36}, "↓", BTN_GHOST))
            info_boot_move(i, i + 1);
    }
    int sy = B.y + B.h - 92;
    ui_text(B.x + 32, sy + 12, "启动等待时间", 16, COL_TEXT);
    if (ui_stepper(&info.timeout, (rect_t){B.x + B.w - 32 - 230, sy, 230, 40}, &info.timeout, 1, 0, 60)) {
        if (!info_set_timeout(info.timeout)) logf("set timeout failed");
    }
}

/* ---------- 高级模式（占位） ---------- */
/* ---------- 高级模式：左侧分类，右侧是这一类的全部设置项（数据来自固件真实表单，见 gen_settings.py） ---------- */
static int adv_cat = SCAT_SECURITY;
static int risk_idx = -1, risk_val;    /* 等待确认的改动：设置项下标、新值 */
static const char *notice;             /* "没有修改"的说明，非空时弹对话框 */

/* 恢复出厂设置：把适用的设置项改回表单默认值。返回会改几项；list 非空时把"名称：现值 → 默认值"逐行拼进去 */
static char *append_str(char *p, char *end, const char *s)
{
    while (*s && p < end - 1) *p++ = *s++;
    *p = 0;
    return p;
}

static int restore_plan(char *list, int cap)
{
    int n = 0;
    char *p = list, *end = list + cap;
    if (list) *p = 0;
    for (int i = 0; i < settings_n; i++) {
        const setting_t *s = &settings[i];
        if ((s->flags & SF_READONLY) || !setting_applicable(s) || s->defval > 3 || oem_get(s->off) == s->defval) continue;
        if (list) {
            char *t = fmt("%s：%s → %s\n", s->label, setting_opts[s->opt0 + setting_opt_index(s, oem_get(s->off))].label,
                          setting_opts[s->opt0 + setting_opt_index(s, s->defval)].label);
            if (t) p = append_str(p, end, t);
            free(t);
        }
        n++;
    }
    return n;
}

static void restore_apply(void)
{
    int n = 0;
    for (int i = 0; i < settings_n; i++) {
        const setting_t *s = &settings[i];
        if ((s->flags & SF_READONLY) || !setting_applicable(s) || s->defval > 3 || oem_get(s->off) == s->defval) continue;
        setting_apply(i, s->defval);
        n++;
    }
    logf("restore defaults: %d items", (s64)n);
}

/* 标签：小圆角框 + 12 号字 */
static void tag(int x, int y, const char *text, u32 color)
{
    int w = ui_text_w(text, 12) + 14;
    ui_round_border((rect_t){x, y, w, 22}, 11, 1, color, 200);
    ui_text(x + 7, y + 5, text, 12, color);
}

/* 有回调的设置项：原 Setup 除了写变量还会同步给 EC。成功返回 1 */
static int setting_sync(const setting_t *s, int v);

static int sync_pending = -1;          /* 提交之后要同步给 EC 的"开盖检测"新值，-1 = 没有 */

static void setting_apply(int i, int v)
{
    const setting_t *s = &settings[i];
    if (!oem_put(s->off, (u8)v, s->label)) { notice = "设置数据不可用，这一项没有改动。"; return; }
    if (s->flags & SF_CALLBACK) sync_pending = v;
}

/* 一帧画完送显之后调用：真正写 NVRAM（慢），然后做 EC 同步。做了事返回 1 */
static int oem_flush(void)
{
    int did = 0;
    if (oem_dirty()) {
        did = 1;
        if (!oem_commit("settings")) notice = "写入设置失败：NVRAM 没有接受，界面上的值已经改回。";
    }
    if (sync_pending >= 0) {
        did = 1;
        int v = sync_pending;
        sync_pending = -1;
        ec_chassis_sync(v);                       /* 开盖检测：把新值同步给 EC；它可能再改 0x3a2，那就再提交一次 */
        if (oem_dirty()) oem_commit("开盖检测状态");
    }
    if (did) input_flush();                       /* 写入期间（真机上要一两秒）按的键不该在之后冒出来当点击 */
    return did;
}

/* 目前只有"开盖检测"带回调：把新值同步给 EC 并刷新开盖状态（见 ec.c） */
static int setting_sync(const setting_t *s, int v)
{
    (void)s;
    return ec_chassis_sync(v);
}

static void page_adv(void)
{
    int DW = ui_design_w(), DH = ui_design_h();
    int top = 72, bottom = DH - 84 - 24;           /* 顶栏下面、底栏上面 */
    rect_t nav = {48, top + 4, 216, bottom - top};
    for (int c = 0; c < SETTING_CAT_N; c++) {
        rect_t it = {nav.x, nav.y + c * 50, nav.w - 8, 44};
        if (c == adv_cat) {
            ui_round_rect(it, 6, COL_ACCENT, 48);
            ui_round_rect((rect_t){it.x, it.y + 10, 4, 24}, 2, COL_ACCENT, 255);
        } else if (ui_hit(it)) ui_round_rect(it, 6, COL_PANEL_HI, 200);
        ui_text(it.x + 22, it.y + 11, setting_cat_names[c], 17, c == adv_cat ? COL_TEXT : COL_TEXT_DIM);
        if (ui_click_region((char *)&adv_cat + c, it)) adv_cat = c;
    }
    rect_t body = {nav.x + nav.w + 16, top + 4, DW - 48 - (nav.x + nav.w + 16), bottom - top};
    ui_panel(body);
    ui_text(body.x + 28, body.y + 22, setting_cat_names[adv_cat], 22, COL_TEXT);
    if (!oem_ok()) ui_text_r(body.x + body.w - 28, body.y + 30, "读不到设置数据，以下只读", 15, COL_DANGER);
    else if (!oem_live()) ui_text_r(body.x + body.w - 28, body.y + 30, "模拟环境里的参考数据", 14, COL_TEXT_FAINT);
    int y = body.y + 74;
    for (int i = 0; i < settings_n; i++) {
        const setting_t *s = &settings[i];
        if (s->cat != adv_cat) continue;
        rect_t row = {body.x + 16, y, body.w - 32, 66};
        if (ui_hit(row)) ui_round_rect(row, 6, COL_ACCENT, 24);
        ui_text(row.x + 12, row.y + 9, s->label, 18, oem_ok() ? COL_TEXT : COL_TEXT_DIM);
        int tx = row.x + 12 + ui_text_w(s->label, 18) + 12;
        if (s->flags & SF_RESET) { tag(tx, row.y + 11, "需重启", COL_ACCENT_HI); tx += ui_text_w("需重启", 12) + 26; }
        if (s->flags & SF_HIDDEN) tag(tx, row.y + 11, "原界面隐藏", COL_TEXT_FAINT);
        if (s->desc) ui_text(row.x + 12, row.y + 37, s->desc, 14, COL_TEXT_FAINT);
        /* 右侧：分段按钮，每个选项固定 96 宽（键盘挪指针每步 24，好对齐） */
        int ro = (s->flags & SF_READONLY) || !oem_ok() || !setting_applicable(s);
        const char *labels[4];
        int val = oem_get(s->off), sel = 0;
        for (int j = 0; j < s->n_opts; j++) {
            labels[j] = setting_opts[s->opt0 + j].label;
            if (setting_opts[s->opt0 + j].val == val) sel = j;
        }
        rect_t ctl = {row.x + row.w - 12 - 96 * s->n_opts, row.y + 15, 96 * s->n_opts, 36};
        if (ro) {
            ui_text_r(ctl.x + ctl.w, ctl.y + 10, labels[sel], 16, (s->flags & SF_READONLY) && val ? COL_DANGER : COL_TEXT_FAINT);
            if (oem_ok() && !(s->flags & SF_READONLY)) ui_text(ctl.x, row.y + 37, "当前状态下不适用", 14, COL_TEXT_FAINT);
        }
        else if (ui_segment((void *)s, ctl, labels, s->n_opts, &sel)) {
            int v = setting_opts[s->opt0 + sel].val;
            if (SF_IS_RISK(s->flags, v)) { risk_idx = i; risk_val = v; }   /* 有风险：先弹确认框，确认了才生效 */
            else setting_apply(i, v);
        }
        ui_hline(row.x, row.x + row.w, row.y + 66, COL_BORDER, 110);
        y += 72;
    }
}

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *st)
{
    u64 t0;
    ST = st; BS = st->BootServices; RT = st->RuntimeServices; gImage = image;
#ifdef DIAG
    /* 第一件事：除了系统表什么外部的东西都还没碰，先落一行盘。盘上有这一行 = 程序拿到了控制权，ESP 找得到也写得进 */
    logf("diag: entry sp=%x conout=%x conin=%x fwrev=%x", (u64)(ulong)__builtin_frame_address(0), (u64)(ulong)st->ConOut,
         (u64)(ulong)st->ConIn, (u64)st->FirmwareRevision);
    diag_open_log();
    diag_flush();
    t0 = now_ms();
    DIAG_MARK("diag: timer ok");
    {
        static const ulong mb[] = {1, 8, 32, 64, 256};
        static EFI_GUID li_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
        EFI_LOADED_IMAGE *li = NULL;
        int i;
        if (!EFI_ERROR(BS->HandleProtocol(image, &li_guid, (void **)&li)) && li)
            DIAG_MARK("diag: image base=%x size=%x device=%x filepath=%x loadopts=%u", (u64)(ulong)li->ImageBase, (u64)li->ImageSize,
                      (u64)(ulong)li->DeviceHandle, (u64)(ulong)li->FilePath, (u64)li->LoadOptionsSize);
        for (i = 0; i < (int)ARRAY_SIZE(mb); i++) {       /* 后台缓冲要一次要好几 MB：看这块固件一次给不给得了 */
            u64 a = now_ms();
            void *p = malloc(mb[i] << 20);
            DIAG_MARK("diag: pool %d MB -> %s (%d ms)", (s64)mb[i], p ? "ok" : "FAIL", (s64)(now_ms() - a));
            free(p);
        }
    }
#else
    t0 = now_ms();
#endif
    if (!gfx_init()) {
#ifdef DIAG
        DIAG_MARK("diag: gfx_init FAILED; resetting in 3 s");
        BS->Stall(3000000);
        reset_cold();
#else
        /* 没有可用的显示（这台固件在冷启动之前显卡常常不在总线上，见 display.c）：把原因打到固件控制台，
         * 等几秒冷复位回系统，别停在 GRUB 菜单里让人以为死机。固件控制台画不了中文，用英文。 */
        if (ST->ConOut)
            ST->ConOut->OutputString(ST->ConOut, L"\r\n\r\nW510 setup UI: no display output (the video card is not on the bus).\r\n"
                                           L"Power off, then power on, and try again. Rebooting in 5 seconds...\r\n");
        BS->Stall(5000000);
        reset_cold();
#endif
        if (ST->ConOut) ST->ConOut->OutputString(ST->ConOut, L"\r\nW510 UI: no GOP, exiting.\r\n");
        return EFI_SUCCESS;
    }
    /* 显卡默认给的是 800×600（12-03 真机实测），有不超过 1920×1080 的更大模式就切过去；切不了就保持现状 */
#ifdef GFX_KEEP_MODE
    logf("mode: keeping %s", gfx_mode_info());          /* 测试用：不动分辨率，看小屏/非 16:9 下的排版 */
#else
    logf("mode: %s %s", gfx_set_mode(1920, 1080) ? "switched:" : "keeping:", gfx_mode_info());
#endif
#ifdef DIAG
    DIAG_MARK("diag: %s", gfx_format_detail());
    DIAG_MARK("diag: %s", gfx_mode_list());
    gfx_set_direct(0);
    DIAG_MARK("diag: gop ok; presenting with Blt for now");
#endif
    font_init(font_otf, font_otf_len);
#ifdef DIAG
    DIAG_MARK("diag: font ok");
#endif
    input_init();
#ifdef DIAG
    DIAG_MARK("diag: input ok: %s", input_info());
#endif
    ui_init();
    info_init();
#ifdef DIAG
    DIAG_MARK("diag: info ok");
#endif
    oem_init();
    logf("%s", oem_info());
    logf("settings: %d items", (s64)settings_n);
    f2_log_image_path();
    logf("f2: current target: %d", (s64)f2_current());
#ifdef DIAG
    DIAG_MARK("diag: init complete");
#endif
#ifdef F2_SETUP_ONLY                 /* 只做一件事：把 F2 指向本界面，然后冷复位（QEMU 测试用） */
    if (f2_install()) logf("f2 setup: done"); else logf("f2 setup: failed");
    logf("f2: current target now: %d", (s64)f2_current());
    log_to_disk();                    /* 结果写到 ESP 上的 \W510UI_LOG.TXT：真机上失败在哪一步要看得见（12-03 就因为没写盘白跑一次） */
    BS->Stall(1000000);
    reset_cold();
#endif
#ifdef F2_RESTORE_ONLY               /* 只做一件事：把 F2 恢复成备份里的内容，然后冷复位（QEMU 测试用） */
    if (f2_restore()) logf("f2 restore: done"); else logf("f2 restore: failed");
    logf("f2: current target now: %d", (s64)f2_current());
    log_to_disk();
    BS->Stall(1000000);
    reset_cold();
#endif
    t_start = now_ms();
#ifdef IDLE_RESET_MS
    u64 idle_t = t_start;               /* 最后一次有输入的时刻 */
#endif
    logf("init done in %d ms; %s", (s64)(t_start - t0), input_info());

    for (;;) {
        input_wait(20);
        input_poll();
        key_t k;
        while (input_key(&k)) handle_key(k);
        int draw = ui_frame_begin();
#ifdef IDLE_RESET_MS
        /* 测试版的保险：这么久没有任何输入就冷复位，什么改动都不写。远程让机器进界面而人不在跟前时，机器自己回系统 */
        if (draw) idle_t = now_ms();
        else if (now_ms() - idle_t > IDLE_RESET_MS && !oem_dirty()) { logf("idle reset"); reset_cold(); }
#endif
#ifdef SELFTEST
        if (st_phase == 0 && now_ms() - t_start > 2500) { st_phase = 1; save_shot(); mode = MODE_ADV; }   /* 第一张：EZ 页，然后切到高级页 */
        draw = 1;                      /* 自测模式每帧都重画，顺带把性能数据量出来 */
#endif
        if (!draw) continue;
        u64 fa = now_ms();
        ui_background();
        top_bar();
        if (mode == MODE_EZ) page_ez(); else page_adv();
        bottom_bar();
        static const char *const btns[] = {"重启", "取消"};
        if (confirm) {
            int r = ui_modal("退出并重启计算机？", "修改都已经写入，重启后生效。", btns, 2);
            if (r == 0) { logf("exit: cold reset"); save_shot(); BS->Stall(200000); reset_cold(); }
            if (r >= 0) confirm = 0;
        }
        /* 风险确认：选了有风险的取值时先问一句；点"确定修改"才真正写入 */
        if (risk_idx >= 0) {
            static const char *const rb[] = {"确定修改", "取消"};
            const setting_t *s = &settings[risk_idx];
            char title[96], *t = fmt("%s：%s", s->label, setting_opts[s->opt0 + setting_opt_index(s, risk_val)].label);
            int i; for (i = 0; t && t[i] && i < (int)sizeof(title) - 1; i++) title[i] = t[i];
            title[i] = 0; free(t);
            int r = ui_modal(title, setting_risk_text(risk_idx, risk_val), rb, 2);
            if (r == 0) setting_apply(risk_idx, risk_val);
            if (r >= 0) risk_idx = -1;
        }
        /* 恢复出厂设置：确认框里逐项列出会改什么，点了才写入 */
        if (restore_ask) {
            static const char *const fb[] = {"恢复默认", "取消"};
            static char list[1024];
            int n = restore_plan(list, sizeof(list));
            char *t = n ? fmt("以下 %d 项将改回固件默认值，重启后生效：\n%s", (s64)n, list)
                        : fmt("没有需要恢复的项：所有设置都已经是固件默认值。");
            int r = ui_modal("恢复出厂设置？", t ? t : "", fb, 2);
            free(t);
            if (r == 0) restore_apply();
            if (r >= 0) restore_ask = 0;
        }
        /* F2 指向：在本界面和原 Setup 之间切换（改的是 Key0001，原 Setup 的启动项不动） */
        if (f2_ask) {
            static const char *const fb[] = {"改为本界面", "改回原 Setup", "取消"};
            int cur = f2_current();
            if (cur < 0) { notice = "读不到 F2 的热键变量（Key0001），这台机器的固件可能不支持。"; f2_ask = 0; }
            else {
                int r = ui_modal("开机按 F2 进入哪个界面？",
                                 cur == 1 ? "现在开机按 F2 进入的是本界面。要改回原来的 Setup 界面吗？"
                                          : "现在开机按 F2 进入的是原 Setup 界面。改成进入本界面之后：\n"
                                            "· 要在启动等待的那几秒内按 F2\n· 原 Setup 界面仍然可以从这里进入\n· 随时能改回来",
                                 fb, 3);
                if (r == 0 || r == 1) {
                    int ok = r == 0 ? f2_install() : f2_restore();
                    logf("f2 %s -> %d", r == 0 ? "install" : "restore", (s64)ok);
                    if (ok) notice = r == 0 ? "已设置：开机按 F2 进入本界面。原 Setup 界面仍然可以从这里进入，随时能改回来。"
                                            : "已恢复：开机按 F2 进入原来的 Setup 界面。";
                    else notice = join2("没有改动。", f2_error());
                }
                if (r >= 0) f2_ask = 0;
            }
        }
        if (orig_ask) {
            static const char *const ob[] = {"进入原 Setup", "取消"};
            int r = ui_modal("进入原 Setup 界面？", "接下来是固件自带的文字界面。从原 Setup 退出时计算机会重启。", ob, 2);
            if (r == 0) {
                logf("enter original setup");
                save_shot();
                if (!f2_start_original_setup()) notice = join2("没能启动原 Setup：", f2_error());
                else {
                    logf("original setup exited -> reset");
                    reset_cold();
                }
            }
            if (r >= 0) orig_ask = 0;
        }
        if (notice) {
            static const char *const okb[] = {"知道了"};
            if (ui_modal("提示", notice, okb, 1) >= 0) notice = NULL;
        }
        ui_frame_end();
        u64 pa = now_ms();
        gfx_present();
        u64 pb = now_ms();
#ifdef SELFTEST
        if (st_phase == 1) { st_phase = 2; logf("selftest: done"); save_shot();
#ifdef DIAG
                             diag_flush();       /* 诊断版不在这里复位：接着试直写帧缓冲，见 diag_tail */
#else
                             BS->Stall(200000); reset_cold();
#endif
                           }   /* 第二张：高级页 */
#ifdef DIAG
        diag_tail();
#endif
#endif
        if (oem_flush()) ui_invalidate();           /* 写完了：把"正在写入"换成"已修改 N 项" */
        if (frames == 0) {
            logf("first frame: draw %d ms present %d ms", (s64)(pa - fa), (s64)(pb - pa));
#ifdef DIAG
            DIAG_MARK("diag: first frame drawn and presented");
#elif !defined(SELFTEST)
            log_to_disk();          /* 正式版不往屏幕打日志，但启动阶段的结果要留在盘上：第一帧画完时写一次 */
#endif
        }
        frame_ms_sum += pa - fa; present_ms_sum += pb - pa; frames++;
        if (frames == 30 && !perfs_done) {
            perfs_done = 1;
            logf("perf(%d frames): draw %d.%d ms, present %d.%d ms per frame, %d.%d MB presented", (s64)frames,
                 (s64)(frame_ms_sum * 10 / frames / 10), (s64)(frame_ms_sum * 10 / frames % 10),
                 (s64)(present_ms_sum * 10 / frames / 10), (s64)(present_ms_sum * 10 / frames % 10),
                 (s64)(gfx_present_bytes() >> 20), (s64)(gfx_present_bytes() % 1048576 * 10 / 1048576));
        }
    }
}
