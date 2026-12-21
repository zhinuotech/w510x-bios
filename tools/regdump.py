import mmap, os, struct
def dump(base, length, step=4, skipzero=True):
    fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
    mm = mmap.mmap(fd, length, mmap.MAP_SHARED, mmap.PROT_READ, offset=base); os.close(fd)
    out = []
    for o in range(0, length, step):
        v = struct.unpack_from("<I", mm, o)[0]
        if v or not skipzero: out.append((base + o, v))
    mm.close(); return out
print("== SFC 0x206200000-0x206200600 非零寄存器 ==")
for a, v in dump(0x206200000, 0x600): print("  0x%09x = 0x%08x" % (a, v))
print("== SYSCTRL 0x200A0F80000-0x200A0F81000 非零 ==")
for a, v in dump(0x200A0F80000, 0x1000): print("  0x%09x = 0x%08x" % (a, v))
print("== 0x200A0F8E000-0x200A0F90000 非零 ==")
for a, v in dump(0x200A0F8E000, 0x2000): print("  0x%09x = 0x%08x" % (a, v))
