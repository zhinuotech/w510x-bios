import mmap, os, struct
fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
mm = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=0x200A0F80000); os.close(fd)
for o in range(0x400, 0x600, 4):
    print("0x200A0F80%03x = 0x%08x" % (o, struct.unpack_from("<I", mm, o)[0]))
