/* ESP（FAT 卷）上的文件读写。找卷的办法和 efi/fwlog.c 一样：优先本程序所在的卷，其次认含 \EFI\ubuntu\grubaa64.efi 的卷。 */
#ifndef FSUTIL_H
#define FSUTIL_H
#include "w510.h"

int fs_write_file(const CHAR16 *path, const void *data, ulong len);
/* 找到根目录下有 marker 这个文件的卷：成功返回 1，*vol 是卷句柄，*root 是打开的根目录（用完要 Close） */
int fs_open_volume_with(const CHAR16 *marker, EFI_HANDLE *vol, EFI_FILE_PROTOCOL **root);
int fs_read_file_in(EFI_FILE_PROTOCOL *root, const CHAR16 *path, void *buf, ulong cap, ulong *len);     /* 最多读 cap 字节 */
int fs_write_file_in(EFI_FILE_PROTOCOL *root, const CHAR16 *path, const void *data, ulong len);

#endif
