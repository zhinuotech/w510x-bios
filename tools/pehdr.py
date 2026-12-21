import struct, sys
for n in sys.argv[1:]:
    d=open(n,'rb').read()
    pe=struct.unpack_from('<I',d,0x3c)[0]; opt=pe+0x18
    ep=struct.unpack_from('<I',d,opt+0x10)[0]; base=struct.unpack_from('<Q',d,opt+0x18)[0]
    print(f"{n}: PE@{pe:#x} magic={struct.unpack_from('<H',d,opt)[0]:#x} entry_rva={ep:#x} imagebase={base:#x}")
