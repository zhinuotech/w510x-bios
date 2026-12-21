import mmap, os, struct, sys
base = int(sys.argv[1], 16)
fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
try:
    mm = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=base)
    for o in (0x0FC, 0x1F8, 0x1FC, 0x100, 0x200, 0x210, 0x300, 0x480, 0x4F8, 0x500, 0x508, 0x510, 0x518, 0x520, 0x528, 0x530, 0x538, 0x540, 0x548, 0x550, 0x554, 0x558, 0x55C):
        v = struct.unpack_from("<I", mm, o)[0]
        print("  %s+%03x = 0x%08x" % (hex(base), o, v), flush=True)
    mm.close()
except Exception as e:
    print("  异常:", repr(e), flush=True)
finally:
    os.close(fd)
