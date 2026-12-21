#!/usr/bin/env python3
"""W510x BIOS 片内擦写工具（HiSilicon SFC v3xx @0x206200000，MX25U12835F）。

子命令:
  status            只读：SR1、标记区、失败计数、控制器状态、与基准镜像比对摘要
  dryrun            在空闲扇区 0xB60000 做 写→回读→擦除→校验FF 演练（结束时清掉 IMU 可能打上的 0x99AA 标记）
  phase1 <img>      只写 Bank A 代码区差异扇区 [0x800000,0xBD0000)，不动 OEM 头 0xBF0000
  verify <img>      只读比对 Bank A [0x800000,0xC00000) 与 <img>
  phase2 <img>      写 OEM 头扇区 0xBF0000（版本+哈希），确认 0x99AA 标记（IMU 自检会打；没有就自己打），恢复写保护
IMU 共用这组命令寄存器且每 500ms 校验 Bank B：我们擦写期间它读到垃圾会去擦 0x780000 写 0x99AA。
因此每条命令前等 WIP=0，WREN 后核对 WEL，每页回读，脏页整扇区重擦，最后整区校验。
"""
import hashlib
import mmap
import os
import struct
import sys
import time

SFC, CMD_CFG, CMD_INS, CMD_ADDR, DBUF = 0x206200000, 0x300, 0x308, 0x30C, 0x400
START, ADDR_EN, DATA_EN, RW = 0x1, 0x8, 0x80, 0x100
REG_344 = 0x344
LOG = None


def log(msg):
    line = time.strftime("%H:%M:%S") + " " + msg
    print(line, flush=True)
    if LOG:
        LOG.write(line + "\n"); LOG.flush()


class Sfc:
    def __init__(self):
        fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
        self.mm = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=SFC)
        os.close(fd)
        self.rd = lambda o: struct.unpack_from("<I", self.mm, o)[0]
        self.orig_cfg, self.orig_ins = self.rd(CMD_CFG), self.rd(CMD_INS)

    def wr(self, o, v):
        struct.pack_into("<I", self.mm, o, v)

    def wait_idle(self, timeout=3.0):
        t = time.time()
        while self.rd(CMD_CFG) & 1:
            if time.time() - t > timeout:
                raise RuntimeError("控制器忙超时 CMD_CFG=0x%x" % self.rd(CMD_CFG))
            time.sleep(0.0002)

    def xfer(self, ins, cfg, addr=None, data=None, n=None):
        self.wait_idle()
        if data is not None:
            words = (len(data) + 3) // 4
            struct.pack_into("<%dI" % words, self.mm, DBUF, *[int.from_bytes(data[i:i + 4], "little") for i in range(0, len(data), 4)])
        self.wr(CMD_INS, ins)
        if addr is not None:
            self.wr(CMD_ADDR, addr)
        self.wr(CMD_CFG, cfg)
        self.wait_idle()
        if n:
            words = (n + 3) // 4
            b = struct.pack("<%dI" % words, *[self.rd(DBUF + 4 * i) for i in range(words)])
            return b[:n]
        return None

    # ---- flash 命令 ----
    def rdsr(self):
        return self.xfer(0x05, START | DATA_EN | RW, n=1)[0]

    def wait_wip(self, timeout):
        t = time.time()
        while True:
            if (self.rdsr() & 1) == 0:
                return True
            if time.time() - t > timeout:
                return False
            time.sleep(0.001)

    def wren(self, tries=20):
        for _ in range(tries):
            self.wait_wip(5.0)
            self.xfer(0x06, START)
            if self.rdsr() & 0x2:
                return True
            time.sleep(0.002)
        raise RuntimeError("WREN 失败：WEL 未置位 (SR1=0x%02x)" % self.rdsr())

    def wrsr(self, val, timeout=1.0):
        for _ in range(10):
            self.wren()
            self.xfer(0x01, START | DATA_EN, data=bytes([val]))
            self.wait_wip(timeout)
            if self.rdsr() == val:
                return True
            time.sleep(0.005)
        raise RuntimeError("WRSR 0x%02x 失败 SR1=0x%02x" % (val, self.rdsr()))

    def erase(self, addr, op, timeout):
        self.wren()
        self.xfer(op, START | ADDR_EN, addr=addr)
        return self.wait_wip(timeout)

    def pp(self, addr, data):
        assert 0 < len(data) <= 256 and addr % 256 + len(data) <= 256
        self.wren()
        self.xfer(0x02, START | ADDR_EN | DATA_EN | ((len(data) - 1) << 9), addr=addr, data=data)
        return self.wait_wip(1.0)

    def read(self, addr, n):
        out = b""
        while len(out) < n:
            k = min(256, n - len(out))
            out += self.xfer(0x03, START | ADDR_EN | DATA_EN | RW | ((k - 1) << 9), addr=addr + len(out), n=k)
        return out

    def restore(self):
        try:
            self.wait_idle()
            self.wr(CMD_INS, self.orig_ins & 0xFF)
            self.wr(CMD_CFG, self.orig_cfg)
        except Exception as e:
            log("恢复寄存器状态失败: %s" % e)


def write_sector(s, addr, data, stats):
    """4KB 扇区：擦 → 逐页写+回读 → 整扇区校验；脏页则整扇区重擦。返回 True/False"""
    FF = b"\xFF" * 4096
    for attempt in range(8):
        self_ = s
        if not self_.erase(addr, 0x20, 2.5):
            log("  SE 0x%x 超时，重试" % addr); continue
        cur = self_.read(addr, 4096)
        if cur != FF:
            if cur == data:
                return True
            log("  0x%x 擦除后非全 FF（第 %d 次），重擦" % (addr, attempt + 1)); time.sleep(0.05); continue
        dirty = False
        for p in range(16):
            d = data[p * 256:(p + 1) * 256]
            if d == b"\xFF" * 256:
                continue
            page = addr + p * 256
            for t in range(10):
                self_.pp(page, d)
                cur = self_.read(page, 256)
                if cur == d:
                    break
                stats["pp_retry"] += 1
                if cur != b"\xFF" * 256:
                    log("  0x%x 页脏 (读到 %s…)，整扇区重擦" % (page, cur[:8].hex()))
                    dirty = True
                    break
                time.sleep(0.003)
            if dirty or cur != d:
                dirty = True
                break
        if dirty:
            continue
        if self_.read(addr, 4096) == data:
            return True
        log("  0x%x 整扇区校验失败（第 %d 次），重擦" % (addr, attempt + 1))
    return False


def marker_state(s):
    v = struct.unpack("<I", s.read(0x780000, 4))[0]
    return v


def cmd_status(s, img):
    sr = s.rdsr()
    log("SR1=0x%02x (WIP=%d WEL=%d BP=%d%d%d%d QE=%d)  标记=0x%08x  失败计数=0x%02x  CMD_CFG=0x%05x CMD_INS=0x%02x reg344=0x%x" % (
        sr, sr & 1, (sr >> 1) & 1, (sr >> 5) & 1, (sr >> 4) & 1, (sr >> 3) & 1, (sr >> 2) & 1, (sr >> 6) & 1,
        marker_state(s), s.read(0x7B0000, 1)[0], s.rd(CMD_CFG), s.rd(CMD_INS) & 0xFF, s.rd(REG_344)))
    if img:
        # 当前 Bank A 头部哈希与实际代码是否一致（判断当前是否处于干净的 1.20 状态）
        hdr_hash = s.read(0xBF0176, 32)
        calc = hashlib.sha256(s.read(0x800000, 0x370000)).digest()
        log("Bank A: 头部哈希 %s… 计算 %s… %s" % (hdr_hash.hex()[:16], calc.hex()[:16], "一致" if hdr_hash == calc else "不一致!"))
        log("Bank A 版本串: %r  FVMain FFS size=0x%x" % (s.read(0xBF0058, 4), struct.unpack("<I", s.read(0x94DFD4, 3) + b"\0")[0]))


def cmd_dryrun(s, img):
    T = 0xB60000
    assert s.read(T, 4096) == b"\xFF" * 4096, "演练扇区 0xB60000 非空，中止"
    log("解锁写保护…"); s.wrsr(0x00); log("SR1=0x%02x" % s.rdsr())
    stats = {"pp_retry": 0}
    pat = bytes(((i * 7 + 0x5A) & 0xFF) for i in range(4096))
    t0 = time.time()
    ok = write_sector(s, T, pat, stats)
    log("演练写入 4KB: %s，用时 %.1fs，页重试 %d 次" % ("成功" if ok else "失败", time.time() - t0, stats["pp_retry"]))
    log("擦除演练扇区…")
    s.erase(T, 0x20, 2.5)
    back = s.read(T, 4096)
    log("擦除后全 FF: %s" % (back == b"\xFF" * 4096))
    log("标记区现在 = 0x%08x（IMU 可能已因读垃圾打了 0x99AA）" % marker_state(s))
    if marker_state(s) != 0xFFFFFFFF:
        log("清掉演练期间 IMU 打的标记/垃圾…"); s.erase(0x780000, 0x20, 2.5); log("标记区 = 0x%08x" % marker_state(s))
    log("恢复写保护 SR1=0x3C…"); s.wrsr(0x3C); log("SR1=0x%02x" % s.rdsr())
    return ok and back == b"\xFF" * 4096


def cmd_phase1(s, img):
    if s.read(0xBF0058, 4) != b"1.20":
        log("当前版本串不是 1.20，中止"); return False
    cur_hash = hashlib.sha256(s.read(0x800000, 0x370000)).digest()
    if cur_hash != s.read(0xBF0176, 32):
        log("Bank A 当前代码与头部哈希不一致（不是干净的 1.20），中止"); return False
    sectors = [i for i in range(0x800000, 0xBD0000, 0x1000) if img[i:i + 0x1000] != s.read(i, 0x1000)]
    log("待写扇区 %d 个: %s … %s" % (len(sectors), [hex(x) for x in sectors[:4]], hex(sectors[-1]) if sectors else "-"))
    if not sectors:
        log("无差异，无需写入"); return True
    for x in sectors:
        assert x < 0xBD0000
    log("解锁写保护…"); s.wrsr(0x00); log("SR1=0x%02x" % s.rdsr())
    stats = {"pp_retry": 0}
    t0 = time.time(); bad = []
    for n, x in enumerate(sectors):
        if not write_sector(s, x, img[x:x + 0x1000], stats):
            bad.append(x); log("扇区 0x%x 写入失败，继续后面的扇区" % x)
        if n % 20 == 0 or n == len(sectors) - 1:
            log("进度 %d/%d  当前 0x%x  用时 %.0fs  页重试 %d" % (n + 1, len(sectors), x, time.time() - t0, stats["pp_retry"]))
    # 整区校验
    mism = [i for i in range(0x800000, 0xBD0000, 0x1000) if img[i:i + 0x1000] != s.read(i, 0x1000)]
    log("Phase1 完成：失败扇区 %d，整区校验不一致扇区 %d %s" % (len(bad), len(mism), [hex(x) for x in mism[:8]]))
    log("标记区 = 0x%08x（0x99AA 为 IMU 自检所打，属预期）" % marker_state(s))
    log("恢复写保护 SR1=0x3C…"); s.wrsr(0x3C); log("SR1=0x%02x" % s.rdsr())
    return not mism


def cmd_verify(s, img):
    mism = [i for i in range(0x800000, 0xC00000, 0x1000) if img[i:i + 0x1000] != s.read(i, 0x1000)]
    calc = hashlib.sha256(s.read(0x800000, 0x370000)).digest()
    log("Bank A 与目标镜像不一致扇区: %d %s" % (len(mism), [hex(x) for x in mism[:12]]))
    log("Bank A 代码哈希 %s… 头部 %s…" % (calc.hex()[:16], s.read(0xBF0176, 32).hex()[:16]))
    calcB = hashlib.sha256(s.read(0xC00000, 0x370000)).digest()
    log("Bank B 代码哈希 %s… 头部 %s…  版本 A=%r B=%r  标记=0x%08x" % (calcB.hex()[:16], s.read(0xFF0176, 32).hex()[:16], s.read(0xBF0058, 4), s.read(0xFF0058, 4), marker_state(s)))
    return not mism


def cmd_phase2(s, img):
    if s.read(0xBF0058, 4) != b"1.20":
        log("当前版本串不是 1.20，可能已做过 phase2，中止"); return False
    mism = [i for i in range(0x800000, 0xBD0000, 0x1000) if img[i:i + 0x1000] != s.read(i, 0x1000)]
    if mism:
        log("Phase1 尚未完成（%d 个扇区不一致），先完成 phase1" % len(mism)); return False
    log("解锁写保护…"); s.wrsr(0x00)
    stats = {"pp_retry": 0}
    ok = write_sector(s, 0xBF0000, img[0xBF0000:0xBF1000], stats)
    log("OEM 头扇区写入: %s  版本=%r" % ("成功" if ok else "失败", s.read(0xBF0058, 4)))
    if not ok:
        s.wrsr(0x3C); return False
    log("等待 IMU 自检打 0x99AA 标记（最多 15s）…")
    t = time.time()
    while marker_state(s) != 0x99AA and time.time() - t < 15:
        time.sleep(0.5)
    if marker_state(s) != 0x99AA:
        log("IMU 未打标记，自己写…")
        s.erase(0x780000, 0x20, 2.5)
        s.pp(0x780000, b"\xAA\x99\x00\x00")
        time.sleep(0.2)
    log("标记区 = 0x%08x" % marker_state(s))
    log("恢复写保护 SR1=0x3C…"); s.wrsr(0x3C); log("SR1=0x%02x" % s.rdsr())
    log("Phase2 完成。请重启：IMU 照常从 A 启动，UEFI RecoveryBIOS 看到 0x99AA 会把 A(1.21) 复制到 B 并再重启一次。")
    return marker_state(s) == 0x99AA


def main():
    global LOG
    if os.geteuid() != 0:
        print("需要 root", file=sys.stderr); return 2
    cmd = sys.argv[1]
    img = None
    if len(sys.argv) > 2:
        img = open(sys.argv[2], "rb").read()
        assert len(img) == 0x1000000, "镜像必须是 16MB"
        assert img[0x800000 + 40:0x800000 + 44] == b"_FVH"
    LOG = open("/tmp/sfc_write.log", "a")
    log("==== %s 开始 ====" % cmd)
    s = Sfc()
    try:
        if cmd == "status": cmd_status(s, img)
        elif cmd == "dryrun": rc = cmd_dryrun(s, img)
        elif cmd == "phase1": rc = cmd_phase1(s, img)
        elif cmd == "verify": rc = cmd_verify(s, img)
        elif cmd == "phase2": rc = cmd_phase2(s, img)
        else: print(__doc__); return 2
        if cmd in ("dryrun", "phase1", "verify", "phase2"):
            log("==== %s 结束: %s ====" % (cmd, "OK" if rc else "FAIL"))
            return 0 if rc else 1
    except Exception as e:
        import traceback
        log("异常: %s\n%s" % (e, traceback.format_exc()))
        return 1
    finally:
        s.restore()
        LOG.close()


if __name__ == "__main__":
    sys.exit(main())
