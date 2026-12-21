#!/usr/bin/env python3
"""通过 QEMU 的 QMP 控制接口给 w510ui.efi 注入按键，用纯键盘操作界面（方向键挪指针、回车点击、F12 截图），逐步截图。
由 qemu_click.sh 调用。QEMU 的 AAVMF 没有 USB 鼠标驱动，所以交互测试走键盘；坐标按 1920×1080 的设计稿给。
指针从屏幕中心 (960,540) 出发，每次方向键走 24 像素。"""
import json
import re
import socket
import subprocess
import sys
import time

sock_path, W, H, serial_log = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
s = socket.socket(socket.AF_UNIX)
s.connect(sock_path)
f = s.makefile("rw")
STEP = 24 * max(W / 1920.0, H / 1080.0)      # 缩放比例下的实际步长（屏幕像素）
cx, cy = W / 2, H / 2


def cmd(c, args=None):
    try:
        f.write(json.dumps({"execute": c, "arguments": args or {}}) + "\n")
        f.flush()
        while True:
            r = json.loads(f.readline())
            if "return" in r or "error" in r:
                if "error" in r:
                    print("QMP error:", r["error"])
                return r
    except (BrokenPipeError, OSError) as e:
        # QEMU 已经不在了（界面里点了"重启"，-no-reboot 让它直接退出）
        print("qemu 已退出，停止发键 (%s)" % e.__class__.__name__)
        sys.exit(0)


def wait_serial(text, timeout=60):
    """等程序在串口日志里报出 text。写截图文件时程序是卡住的，期间发的键会堆在固件键盘缓冲里，
    所以截图之后必须等到它报完再继续，否则后面的按键会被挤在同一轮里处理。"""
    t = time.time()
    while time.time() - t < timeout:
        try:
            if text in open(serial_log, "rb").read().decode("utf-8", "replace"):
                return True
        except OSError:
            pass
        time.sleep(0.2)
    print("等串口出现 %r 超时" % text)
    return False


def key(q, times=1):
    for _ in range(times):
        cmd("send-key", {"keys": [{"type": "qcode", "data": q}]})
        time.sleep(0.12)
    time.sleep(0.4)


def goto(x, y):
    """挪到设计坐标附近（取整到步长）"""
    global cx, cy
    tx, ty = x * W / 1920, y * H / 1080
    dx, dy = tx - cx, ty - cy
    key("right" if dx > 0 else "left", int(round(abs(dx) / STEP)))
    key("down" if dy > 0 else "up", int(round(abs(dy) / STEP)))
    cx += (STEP if dx > 0 else -STEP) * int(round(abs(dx) / STEP))
    cy += (STEP if dy > 0 else -STEP) * int(round(abs(dy) / STEP))
    print("pointer at %d,%d" % (cx, cy))


def click():
    key("ret")


SAVED_RE = re.compile(r"shot (-?\d+) saved")


def saved_shots():
    """串口日志里已经出现的"shot k saved"的编号列表。"""
    try:
        return [int(m) for m in SAVED_RE.findall(open(serial_log, "rb").read().decode("utf-8", "replace"))]
    except OSError:
        return []


def shot(n):
    """按 F12 存一张截图，等程序报完，再从盘上取出来存成 shot<n>.bmp。
    程序自己给文件编号；偶尔固件会把一个按键重复投递一次，编号会比这边的步数多，所以以串口里新报的编号为准。"""
    before = len(saved_shots())
    key("f12")
    k, t = None, time.time()
    while time.time() - t < 60:
        now = saved_shots()
        if len(now) > before:
            k = now[-1]
            break
        time.sleep(0.2)
    if k is None:
        print("shot", n, "(没等到保存完成)")
        return
    # 程序报完才去盘上取（只读，QEMU 还开着这块盘也不要紧），后面要靠这张图量按钮位置
    subprocess.run(["mcopy", "-i", sys.argv[6], "-o", "::/W510UI_SHOT%d.BMP" % k, "%s/shot%d.bmp" % (sys.argv[5], n)],
                   capture_output=True)
    subprocess.run(["convert", "%s/shot%d.bmp" % (sys.argv[5], n), "%s/shot%d.png" % (sys.argv[5], n)], capture_output=True)
    print("shot", n, "= 盘上的 SHOT%d" % k)


def k_of():
    return W / 1920.0


def modal_primary(png):
    """在截图中部找对话框主按钮（强调色色块），返回 (x, y, 宽, 高)（屏幕像素）。"""
    # 对话框宽 560、屏幕居中，主按钮（强调色）在它右下角；对话框越高按钮越靠下，所以在屏幕中部一大片里找。
    # 遮罩后面的内容被压暗了 60%，强调色的分段按钮都在两侧，不会落进这块区域。
    k = W / 1920.0
    ox, oy = int(700 * k), int(200 * k)
    out = subprocess.run(["convert", png, "-crop", "%dx%d+%d+%d" % (int(520 * k), int(680 * k), ox, oy), "+repage",
                          # 先把不是强调色的全涂黑（连按钮上的白字也涂黑），再把强调色涂白，这样只剩纯色块
                          "-fuzz", "12%", "-fill", "black", "+opaque", "#1CA8E8", "-fill", "white", "-opaque", "#1CA8E8",
                          "-trim", "-format", "%w %h %X %Y", "info:"], capture_output=True, text=True).stdout
    nums = [int(v) for v in re.findall(r"\d+", out)]
    if len(nums) != 4 or nums[2] < 80 * k:
        print("没找到对话框主按钮:", repr(out))
        return None
    w, h, x, y = nums
    return (ox + x, oy + y, w, h)


def click_modal_primary(n):
    """点开着的对话框的主按钮：按钮位置从第 n 张截图里量出来，再挪到最近的格点上去点。"""
    b = modal_primary("%s/shot%d.bmp" % (sys.argv[5], n))
    if not b:
        return False
    bcx, bcy = b[0] + b[2] // 2, b[1] + b[3] // 2       # 注意别叫 cx/cy：那是记录指针位置的全局变量
    gx = 960 + 24 * round((bcx / k_of() - 960) / 24.0)
    gy = 540 + 24 * round((bcy / k_of() - 540) / 24.0)
    inside = b[0] <= gx * k_of() < b[0] + b[2] and b[1] <= gy * k_of() < b[1] + b[3]
    print("第 %d 张图里的主按钮 %s -> 格点 %d,%d %s" % (n, b, gx, gy, "在按钮内" if inside else "不在按钮内！"))
    if not inside:
        return False
    goto(gx, gy)
    click()
    return True


cmd("qmp_capabilities")
time.sleep(2)
# 指针从屏幕中心出发；下面所有目标都落在格点上：横坐标 = 960 + 24a，纵坐标 = 540 + 24b（1080p 下）
# ---- EZ 模式 ----
goto(1800, 900); click()                    # 等待时间 5 -> 6（直接写 Timeout）
goto(1752, 252); click()                    # 启动顺序：第 2 项上移（写 BootOrder）
# ---- 高级模式 ----
goto(1752, 36); click(); shot(0)            # "高级模式"页签：默认停在"安全"分类
goto(96, 132); click(); shot(1)             # 左栏"启动"分类
goto(1800, 396); click(); shot(2)           # 第 4 行 PXE 设备 -> 打开（无风险，直接写 OemConfig）
goto(1704, 252); click(); time.sleep(0.5); shot(3)   # 第 2 行 USB 端口 -> 关闭（有风险：先弹确认框）
goto(1128, 588); click(); time.sleep(0.5); shot(4)   # 对话框里点"取消"：不应该有写入
goto(1704, 252); click(); time.sleep(0.5)            # 再点一次 USB 端口 -> 关闭
goto(960, 588); click(); shot(5)            # 对话框里点"确定修改"：应该写入
goto(1344, 1044); click(); time.sleep(0.8); shot(6)    # 底栏"恢复出厂设置" -> 列出会改的项
click_modal_primary(6)                                 # 对话框里点"恢复默认"：逐项写回默认值（按钮位置从截图里量）
time.sleep(0.5); shot(7)
# ---- 回 EZ 模式退出 ----
goto(1656, 36); click(); time.sleep(0.5)    # 切回 EZ 模式
goto(1752, 1044); click(); time.sleep(0.8); shot(8)   # "退出" -> 确认对话框
click_modal_primary(8)                                 # 对话框里点"重启" -> 冷复位，QEMU 退出
print("done")
