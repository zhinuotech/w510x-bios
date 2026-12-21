/* 写文件到 ESP：找文件系统卷的办法和 efi/fwlog.c 一样——优先用本程序自己所在的卷，其次认含 grubaa64.efi 的卷。 */
#include "w510.h"
#include "fsutil.h"

static EFI_GUID sfs_guid = EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID;
static EFI_GUID loaded_image_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;

static EFI_FILE_PROTOCOL *open_root(void)
{
    EFI_LOADED_IMAGE *li = NULL;
    EFI_HANDLE cand[64], *vols = NULL;
    UINTN nc = 0, nv = 0, i;
    EFI_FILE_PROTOCOL *first = NULL;
    if (!EFI_ERROR(BS->HandleProtocol(gImage, &loaded_image_guid, (void **)&li)) && li && li->DeviceHandle) cand[nc++] = li->DeviceHandle;
    if (!EFI_ERROR(BS->LocateHandleBuffer(ByProtocol, &sfs_guid, NULL, &nv, &vols)) && vols) {
        for (i = 0; i < nv && nc < ARRAY_SIZE(cand); i++) cand[nc++] = vols[i];
        BS->FreePool(vols);
    }
    for (i = 0; i < nc; i++) {
        EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs = NULL;
        EFI_FILE_PROTOCOL *root = NULL, *probe = NULL;
        if (EFI_ERROR(BS->HandleProtocol(cand[i], &sfs_guid, (void **)&fs)) || !fs) continue;
        if (EFI_ERROR(fs->OpenVolume(fs, &root)) || !root) continue;
        EFI_STATUS s = root->Open(root, &probe, L"\\EFI\\ubuntu\\grubaa64.efi", EFI_FILE_MODE_READ, 0);
        if (!EFI_ERROR(s) && probe) { probe->Close(probe); return root; }
        if (!first) first = root; else root->Close(root);
    }
    return first;
}

int fs_open_volume_with(const CHAR16 *marker, EFI_HANDLE *vol, EFI_FILE_PROTOCOL **root)
{
    EFI_HANDLE *vols = NULL;
    UINTN nv = 0, i;
    int ok = 0;
    if (EFI_ERROR(BS->LocateHandleBuffer(ByProtocol, &sfs_guid, NULL, &nv, &vols)) || !vols) return 0;
    for (i = 0; i < nv && !ok; i++) {
        EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs = NULL;
        EFI_FILE_PROTOCOL *r = NULL, *probe = NULL;
        if (EFI_ERROR(BS->HandleProtocol(vols[i], &sfs_guid, (void **)&fs)) || !fs) continue;
        if (EFI_ERROR(fs->OpenVolume(fs, &r)) || !r) continue;
        if (!EFI_ERROR(r->Open(r, &probe, (CHAR16 *)(ulong)marker, EFI_FILE_MODE_READ, 0)) && probe) {
            probe->Close(probe);
            *vol = vols[i];
            *root = r;
            ok = 1;
        } else {
            r->Close(r);
        }
    }
    BS->FreePool(vols);
    return ok;
}

int fs_read_file_in(EFI_FILE_PROTOCOL *root, const CHAR16 *path, void *buf, ulong cap, ulong *len)
{
    EFI_FILE_PROTOCOL *f = NULL;
    UINTN n = cap;
    EFI_STATUS s = root->Open(root, &f, (CHAR16 *)(ulong)path, EFI_FILE_MODE_READ, 0);
    if (EFI_ERROR(s)) return 0;
    s = f->Read(f, &n, buf);
    f->Close(f);
    if (EFI_ERROR(s)) return 0;
    *len = (ulong)n;
    return 1;
}

int fs_write_file_in(EFI_FILE_PROTOCOL *root, const CHAR16 *path, const void *data, ulong len)
{
    EFI_FILE_PROTOCOL *old = NULL, *f = NULL;
    /* 已有的同名文件先删掉再新建：直接覆写的话，新内容比旧的短时旧文件的尾巴会留下来 */
    if (!EFI_ERROR(root->Open(root, &old, (CHAR16 *)(ulong)path, EFI_FILE_MODE_READ, 0)) && old) {
        EFI_STATUS d = old->Delete(old);           /* Delete 失败时文件句柄也已经关了 */
        if (EFI_ERROR(d)) logf("fs: delete failed %x", (u64)d);
    }
    EFI_STATUS s = root->Open(root, &f, (CHAR16 *)(ulong)path, EFI_FILE_MODE_READ   /* 协议声明不带 const */ | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_CREATE, 0);
    if (!EFI_ERROR(s)) {
        UINTN n = len;
        s = f->Write(f, &n, (void *)data);
        if (!EFI_ERROR(s) && n != len) s = EFI_BAD_BUFFER_SIZE;
        f->Flush(f);
        f->Close(f);
    }
    if (EFI_ERROR(s)) { logf("fs: write failed %x", (u64)s); return 0; }
    return 1;
}

int fs_write_file(const CHAR16 *path, const void *data, ulong len)
{
    EFI_FILE_PROTOCOL *root = open_root();
    if (!root) { logf("fs: no volume"); return 0; }
    int ok = fs_write_file_in(root, path, data, len);
    root->Close(root);
    return ok;
}
