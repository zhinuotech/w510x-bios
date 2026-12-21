OBJCOPY ?= objcopy
EFI_INC := -I/usr/include/efi -I/usr/include/efi/aarch64
CFLAGS := -fno-pic -ffreestanding -nostdlib -fno-builtin -fshort-wchar -O2 -Wall $(EFI_INC)
LDFLAGS := -nostdlib -shared -Bsymbolic -T /usr/lib/elf_aarch64_efi.lds -e efi_main
all: flash.so
payload.o: payload.bin
	$(OBJCOPY) -I binary -O elf64-littleaarch64 -B aarch64 \
	  --redefine-sym _binary_payload_bin_start=payload_bin \
	  --redefine-sym _binary_payload_bin_end=payload_bin_end \
	  --redefine-sym _binary_payload_bin_size=payload_bin_size payload.bin payload.o
flash.o: flash.c payload.h
	$(CC) $(CFLAGS) -c flash.c -o flash.o
flash.so: flash.o payload.o
	$(LD) $(LDFLAGS) flash.o payload.o -o flash.so
test: flash_test.so flash_smoke.so
flash_test.so: flash.c payload.h payload.o
	$(CC) $(CFLAGS) -DTESTMODE -c flash.c -o flash_test.o
	$(LD) $(LDFLAGS) flash_test.o payload.o -o flash_test.so
flash_smoke.so: flash.c payload.h payload.o
	$(CC) $(CFLAGS) -DSMOKE -c flash.c -o flash_smoke.o
	$(LD) $(LDFLAGS) flash_smoke.o payload.o -o flash_smoke.so
clean:
	rm -f flash.o flash_test.o flash_smoke.o payload.o flash.so flash_test.so flash_smoke.so
