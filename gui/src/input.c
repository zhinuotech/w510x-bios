/* 鼠标 + 键盘输入，见 input.h。
 * SimplePointer 的 GetState 返回"自上次调用以来的相对位移 + 当时的按键状态"，返回 EFI_NOT_READY 表示没有新状态。
 * 按下/松开按帧比较：每帧把轮询到的最终按键状态和上一帧比，得到这一帧里的按下沿/松开沿，帧末清零。 */
#include "w510.h"
#include "input.h"
#include "gfx.h"

static EFI_GUID pointer_guid = EFI_SIMPLE_POINTER_PROTOCOL_GUID;
static EFI_GUID textinex_guid = EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL_GUID;
static EFI_SIMPLE_POINTER_PROTOCOL *pointer;
static EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL *tin;
static EFI_EVENT timer;
static int has_mouse;
static int kbd_release;               /* 回车键制造的"点击"：下一轮轮询时把左键松开 */
static char info[128];
static key_t kq[32];
static int kq_head, kq_tail;

mouse_t mouse;
static int prev_btn;

int input_has_mouse(void) { return has_mouse; }
const char *input_info(void) { return info; }

static void set_range(void)           /* 把指针限制在屏幕内 */
{
    mouse.x = CLAMP(mouse.x, 0, gfx_w() - 1);
    mouse.y = CLAMP(mouse.y, 0, gfx_h() - 1);
}

static void drain_mouse(void)
{
    EFI_SIMPLE_POINTER_STATE st;
    while (!EFI_ERROR(pointer->GetState(pointer, &st))) {
        if (st.RelativeMovementX || st.RelativeMovementY) mouse.moved = 1;
        mouse.x += st.RelativeMovementX;
        mouse.y += st.RelativeMovementY;
        mouse.btn = (st.LeftButton ? 1 : 0) | (st.RightButton ? 2 : 0);
    }
    set_range();
}

static void drain_keys(void)
{
    EFI_KEY_DATA kd;
    while (!EFI_ERROR(tin->ReadKeyStrokeEx(tin, &kd))) {
        int next = (kq_head + 1) % (int)ARRAY_SIZE(kq);
        if (next == kq_tail) break;
        kq[kq_head].scan = kd.Key.ScanCode;
        kq[kq_head].ch = kd.Key.UnicodeChar;
        kq_head = next;
    }
}

/* EFI_USB_IO_PROTOCOL 的 GUID（2B2F68D6-…）和布局在 efi/fwlog.c 里对固件模块和 edk2 头核对过 */
static EFI_GUID usbio_guid = { 0x2B2F68D6, 0x0CD2, 0x44CF, { 0x8E, 0x8B, 0xBB, 0xA2, 0x0B, 0x1B, 0x5B, 0x75 } };

/* 把一个 USB 接口的厂商/产品号和接口类记进日志（键盘是 03/01/01，鼠标是 03/01/02，集线器是 09）。
 * EFI_USB_IO_PROTOCOL 取描述符的函数在 +0x30（设备）和 +0x40（接口），布局见 efi/fwlog.c 的核对记录。 */
typedef struct { u8 Length, DescriptorType; u16 BcdUSB; u8 DeviceClass, DeviceSubClass, DeviceProtocol, MaxPacketSize0;
                 u16 IdVendor, IdProduct, BcdDevice; u8 IndexManufacturer, IndexProduct, IndexSerialNumber, NumConfigurations; } usb_dev_desc_t;
typedef struct { u8 Length, DescriptorType, InterfaceNumber, AlternateSetting, NumEndpoints;
                 u8 InterfaceClass, InterfaceSubClass, InterfaceProtocol, Reserved; } usb_if_desc_t;
typedef EFI_STATUS (EFIAPI *usb_get_dev_desc_t)(void *This, usb_dev_desc_t *Desc);
typedef EFI_STATUS (EFIAPI *usb_get_if_desc_t)(void *This, usb_if_desc_t *Desc);
static void usb_desc(EFI_HANDLE handle)
{
    void **usb = NULL;
    usb_dev_desc_t dd;
    usb_if_desc_t id;
    memset(&dd, 0, sizeof(dd));
    memset(&id, 0, sizeof(id));
    if (EFI_ERROR(BS->HandleProtocol(handle, &usbio_guid, (void **)&usb)) || !usb) return;
    usb_get_dev_desc_t get_dev = (usb_get_dev_desc_t)usb[6];
    usb_get_if_desc_t get_if = (usb_get_if_desc_t)usb[8];
    EFI_STATUS a = get_dev(usb, &dd), b = get_if(usb, &id);
    if (!EFI_ERROR(a) && !EFI_ERROR(b))
        logf("usb: %04x:%04x interface %d class %02x/%02x/%02x", (u64)dd.IdVendor, (u64)dd.IdProduct, (u64)id.InterfaceNumber,
             (u64)id.InterfaceClass, (u64)id.InterfaceSubClass, (u64)id.InterfaceProtocol);
}

/* 有的固件（QEMU 的 AAVMF）引导时没把 USB 鼠标驱动连上。先把所有 USB 接口连接一遍（让 UsbMouseDxe/UsbKbDxe 认领），
 * 再把带指针协议的句柄连接一遍（让 ConSplitter 把它们收进来）。对已经连接好的设备是空操作。 */
static void connect_devices(void)
{
    EFI_HANDLE *h = NULL;
    UINTN n = 0, i;
    int before = 0, after = 0;
    if (!EFI_ERROR(BS->LocateHandleBuffer(ByProtocol, &pointer_guid, NULL, &n, &h)) && h) { before = (int)n; BS->FreePool(h); }
    EFI_STATUS us = BS->LocateHandleBuffer(ByProtocol, &usbio_guid, NULL, &n, &h);
    logf("usb: UsbIo handles %d (status %x)", EFI_ERROR(us) ? (s64)-1 : (s64)n, (u64)us);
    if (!EFI_ERROR(us) && h) {
        for (i = 0; i < n; i++) {
            usb_desc(h[i]);
            logf("usb: connecting %d of %d", (s64)i + 1, (s64)n);
#ifdef DIAG
            diag_flush();                /* 诊断版：这段在 QEMU 里跑不到（没有 USB 设备），真机上先落盘再连 */
#endif
            EFI_STATUS cs = BS->ConnectController(h[i], NULL, NULL, FALSE);
            logf("usb: connect %d -> %x", (s64)i + 1, (u64)cs);
#ifdef DIAG
            diag_flush();
#endif
        }
        BS->FreePool(h);
    }
    if (!EFI_ERROR(BS->LocateHandleBuffer(ByProtocol, &pointer_guid, NULL, &n, &h)) && h) {
        after = (int)n;
        logf("input: connecting %d pointer handles", (s64)after);
#ifdef DIAG
        diag_flush();
#endif
        for (i = 0; i < n; i++) BS->ConnectController(h[i], NULL, NULL, FALSE);
        BS->FreePool(h);
#ifdef DIAG
        logf("input: pointer handles connected");
        diag_flush();
#endif
    }
    logf("input: SimplePointer handles %d -> %d", (s64)before, (s64)after);
}

int input_init(void)
{
    connect_devices();
    EFI_STATUS sp = BS->LocateProtocol(&pointer_guid, NULL, (void **)&pointer);
    if (EFI_ERROR(sp)) pointer = NULL;
    EFI_STATUS sk = BS->LocateProtocol(&textinex_guid, NULL, (void **)&tin);
    if (EFI_ERROR(sk)) tin = NULL;
    has_mouse = pointer != NULL;
    if (pointer) pointer->Reset(pointer, FALSE);
    mouse.x = gfx_w() / 2; mouse.y = gfx_h() / 2;
    EFI_STATUS st = BS->CreateEvent(EVT_TIMER, TPL_APPLICATION, (EFI_EVENT_NOTIFY)NULL, NULL, &timer);
    if (!EFI_ERROR(st)) BS->SetTimer(timer, TimerCancel, 0);
    char *s = fmt("input: mouse=%x textinex=%x (%ux%u)", (u64)sp, (u64)sk, (u64)gfx_w(), (u64)gfx_h());
    if (s) { int i; for (i = 0; s[i] && i < (int)sizeof(info) - 1; i++) info[i] = s[i]; info[i] = 0; free(s); }
    return has_mouse;
}

int input_wait(u32 ms)
{
    EFI_EVENT ev[3];
    UINTN n = 0, idx = 0;
    if (pointer) ev[n++] = pointer->WaitForInput;
    if (tin) ev[n++] = tin->WaitForKeyEx;
    ev[n++] = timer;
    if (EFI_ERROR(BS->SetTimer(timer, TimerRelative, (UINT64)ms * 10000ULL))) return 0;
    BS->WaitForEvent(n, ev, &idx);
    return idx != n - 1;
}

/* 回车 = 在指针当前位置点一下左键（纯键盘操作用）。按下沿这一帧立刻生效，松开沿留给下一次轮询。
 * prev_btn 也要置上：边沿是和"上一帧的按键状态"比出来的，不记的话下一轮的松开就被当成没变过。 */
void input_kbd_click(void)
{
    mouse.btn |= 1;
    prev_btn |= 1;
    mouse.down_edge |= 1;
    mouse.press_x = mouse.x;
    mouse.press_y = mouse.y;
    kbd_release = 1;
}

void input_poll(void)
{
    if (kbd_release) { mouse.btn &= ~1; kbd_release = 0; }      /* 上一轮回车的"点击"在这里松开 */
    mouse.down_edge = mouse.up_edge = mouse.moved = 0;
    if (pointer) drain_mouse();
    if (tin) drain_keys();
    mouse.down_edge = mouse.btn & ~prev_btn;
    mouse.up_edge = prev_btn & ~mouse.btn;
    if (mouse.down_edge) { mouse.press_x = mouse.x; mouse.press_y = mouse.y; }
    prev_btn = mouse.btn;
}

void input_flush(void)
{
    EFI_KEY_DATA kd;
    kq_tail = kq_head = 0;
    if (tin) while (!EFI_ERROR(tin->ReadKeyStrokeEx(tin, &kd))) {}
}

int input_key(key_t *k)
{
    if (kq_tail == kq_head) return 0;
    *k = kq[kq_tail];
    kq_tail = (kq_tail + 1) % (int)ARRAY_SIZE(kq);
    return 1;
}

int mouse_down(int b) { return (mouse.down_edge >> b) & 1; }
int mouse_up(int b) { return (mouse.up_edge >> b) & 1; }
int mouse_held(int b) { return (mouse.btn >> b) & 1; }
