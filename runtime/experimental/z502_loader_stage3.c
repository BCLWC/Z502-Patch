/* ARCHIVED EXPERIMENT — not part of the default build.
 *
 * z502-patch stage-3 prototype that allocated module/API/table blocks in the
 * 20 Hz cyclic callback and dynamically edited stage-1 page tables. A hardware
 * test with the heartbeat module caused loss of input and severe lag. Do not
 * compile or flash this file; it is retained only as incident evidence while
 * the fixed-memory Loader is redesigned from z52-patch.
 *
 * z502-patch — stage-2/3 resident Loader: WL.PATCH v1 validation + SD probe + module load.
 *
 * Pure-RO freestanding code. Called at 20 Hz from the generated dispatcher.
 * Fail-closed everywhere: any validation, allocation, mapping or init() failure
 * frees everything, unmaps the alias and records ERROR; the camera stays on the
 * stock path. Mutable state lives in fixed RAM only (gate aux + diag block) and
 * in stock-heap blocks; the loader image itself has no writable globals.
 */
#include "z502_loader.h"
#include "z502_alias.h"
#include "z502_ldiag.h"
#include "z502_module.h"

typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long u64;
typedef unsigned long usize;
typedef int s32;

typedef s32 (*z502_open_fn)(const char *path, u32 a, u32 mode);
typedef s32 (*z502_read_fn)(s32 fd, void *dst, u32 bytes, u32 *actual);
typedef s32 (*z502_close_fn)(s32 fd);
typedef void *(*z502_heap_alloc_fn)(u32 bytes, u32 pool);
typedef void (*z502_heap_free_fn)(void *p);

#define LN_OPEN   ((z502_open_fn)(usize)FW_FN_FILE_OPEN)
#define LN_READ   ((z502_read_fn)(usize)FW_FN_FILE_READ)
#define LN_CLOSE  ((z502_close_fn)(usize)FW_FN_FILE_CLOSE)
#define LN_HALLOC ((z502_heap_alloc_fn)(usize)FW_FN_HEAP_ALLOC)
#define LN_HFREE  ((z502_heap_free_fn)(usize)FW_FN_HEAP_FREE)

#define LN_READ_CHUNK   128u
#define LN_RETRY_TICKS  20u    /* 20 Hz tick -> ~1 s between SD probes */
#define LN_MODE_RO      0x20u

/* Per-loader heap block handed to modules (api + tick table). */
typedef struct z502_ram_api {
    z502_api_t api;                                   /* +0x00 exposed to the module */
    u32 tick_count;                                   /* +0x80 */
    u32 _pad;
    z502_module_tick_fn ticks[Z502_MAX_MODULE_TICKS]; /* +0x88 */
    void *tick_args[Z502_MAX_MODULE_TICKS];           /* +0xA8 */
} z502_ram_api_t;                                     /* 0xC8 bytes, heap-allocated 256 */

static const char ln_path_skip[]  = "A:\\Z50II\\WL.SKIP";
static const char ln_path_patch[] = "A:\\Z50II\\WL.PATCH";

static u32 ld32le(const u8 *p) {
    return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24);
}

static u64 ld64le(const u8 *p) {
    return (u64)ld32le(p) | ((u64)ld32le(p + 4) << 32);
}

u32 z502_loader_crc32_update(u32 crc, const u8 *data, u32 len) {
    u32 i, b;
    for (i = 0u; i < len; ++i) {
        crc ^= (u32)data[i];
        for (b = 0u; b < 8u; ++b) {
            crc = (crc >> 1u) ^ ((crc & 1u) ? 0xEDB88320u : 0u);
        }
    }
    return crc;
}

u32 z502_loader_crc32(const u8 *data, u32 len) {
    return z502_loader_crc32_update(0xFFFFFFFFu, data, len) ^ 0xFFFFFFFFu;
}

u32 z502_loader_check_header(const u8 *hdr) {
    u32 format, abi, lid, hsize, plen, total;
    if (ld64le(hdr) != (u64)Z502_WLP_MAGIC) return Z502_LOADER_ERR_MAGIC;
    format = ld32le(hdr + 8);
    abi = ld32le(hdr + 12);
    lid = ld32le(hdr + 16);
    hsize = ld32le(hdr + 20);
    plen = ld32le(hdr + 24);
    total = ld32le(hdr + 32);
    if (format != (u32)Z502_WLP_FORMAT_VERSION) return Z502_LOADER_ERR_FORMAT;
    if (abi != (u32)Z502_LOADER_ABI_VERSION) return Z502_LOADER_ERR_ABI;
    if (lid != (u32)Z502_LOADER_ID) return Z502_LOADER_ERR_ID;
    if (hsize != (u32)Z502_WLP_HEADER_SIZE) return Z502_LOADER_ERR_HDR_SIZE;
    if (plen > (u32)Z502_WLP_MAX_PAYLOAD) return Z502_LOADER_ERR_TOO_BIG;
    if (total != hsize + plen) return Z502_LOADER_ERR_LEN;
    return Z502_LOADER_OK;
}

u32 z502_loader_validate(const u8 *image, u32 image_len) {
    u32 err, plen, total, crc_want;
    if (image_len < (u32)Z502_WLP_HEADER_SIZE) return Z502_LOADER_ERR_LEN;
    err = z502_loader_check_header(image);
    if (err != Z502_LOADER_OK) return err;
    plen = ld32le(image + 24);
    total = ld32le(image + 32);
    crc_want = ld32le(image + 28);
    if (image_len != total) return Z502_LOADER_ERR_LEN;
    if (z502_loader_crc32(image + Z502_WLP_HEADER_SIZE, plen) != crc_want) return Z502_LOADER_ERR_CRC;
    return Z502_LOADER_OK;
}

static void ln_set_status(volatile z502_gate_state_t *s, u32 state, u32 error, u32 payload_len) {
    s->aux0 = (state & 0xFFu) | ((error & 0xFFu) << 8);
    s->aux1 = payload_len;
}

void z502_loader_record(u32 state, u32 error, u32 payload_len) {
    ln_set_status(z502_gate_state(), state, error, payload_len);
}

static int ln_read_exact(s32 fd, u8 *dst, u32 bytes) {
    u32 total = 0u;
    while (total < bytes) {
        u32 want = bytes - total;
        u32 got = 0u;
        if (want > LN_READ_CHUNK) want = LN_READ_CHUNK;
        if (LN_READ(fd, dst + total, want, &got) < 0 || got == 0u || got > want) return 0;
        total += got;
    }
    return 1;
}

/* ---- stage-3 api thunks (reach the heap api block through the fixed diag VA) ---- */

static int ln_api_register_tick(z502_module_tick_fn fn, void *arg) {
    volatile z502_ram_api_t *ra;
    if (!z502_ldiag_valid()) return -1;
    ra = (volatile z502_ram_api_t *)(usize)z502_ldiag()->api_va;
    if (ra == 0 || fn == 0) return -1;
    if (ra->tick_count >= Z502_MAX_MODULE_TICKS) return -2;
    ra->ticks[ra->tick_count] = fn;
    ra->tick_args[ra->tick_count] = arg;
    ra->tick_count++;
    return 0;
}

static void ln_api_set_state_va(void *p) {
    if (z502_ldiag_valid()) z502_ldiag()->module_state_va = (u64)(usize)p;
}

static void *ln_api_heap_alloc(u32 bytes, u32 pool) { return LN_HALLOC(bytes, pool); }
static void ln_api_heap_free(void *p) { LN_HFREE(p); }
static int ln_api_fs_open(const char *path, u32 a, u32 mode) { return LN_OPEN(path, a, mode); }
static int ln_api_fs_read(s32 fd, void *dst, u32 bytes, u32 *actual) { return LN_READ(fd, dst, bytes, actual); }
static int ln_api_fs_close(s32 fd) { return LN_CLOSE(fd); }
static void ln_api_dcache_civac(void *va, u32 len) {
    u64 p = (u64)(usize)va & ~63ull, end = (u64)(usize)va + len;
    for (; p < end; p += 64ull) __asm__ volatile("dc cvac, %0" :: "r"(p) : "memory");
    __asm__ volatile("dsb ish" ::: "memory");
}

static void ln_fill_api(z502_ram_api_t *ra) {
    volatile z502_ldiag_t *d = z502_ldiag();
    u32 i;
    for (i = 0u; i < sizeof(z502_ram_api_t); ++i) ((volatile u8 *)ra)[i] = 0u;
    ra->api.abi_version = Z502_API_ABI_VERSION;
    ra->api.struct_size = (u32)sizeof(z502_api_t);
    ra->api.loader_id = Z502_LOADER_ID;
    ra->api.max_ticks = Z502_MAX_MODULE_TICKS;
    ra->api.gate = z502_gate_state();
    ra->api.diag = z502_ldiag();
    ra->api.register_tick = ln_api_register_tick;
    ra->api.set_state_va = ln_api_set_state_va;
    ra->api.heap_alloc = ln_api_heap_alloc;
    ra->api.heap_free = ln_api_heap_free;
    ra->api.fs_open = ln_api_fs_open;
    ra->api.fs_read = ln_api_fs_read;
    ra->api.fs_close = ln_api_fs_close;
    ra->api.dcache_civac = ln_api_dcache_civac;
    (void)d;
}

/* Flush D-cache for the freshly copied image (dc cvac over the RW alias of the
 * buffer), then invalidate the whole I-cache (stock precedent 0x40160478 uses
 * ic ialluis at boot) and barrier before the first fetch through the alias. */
static void ln_sync_code(u64 buf_va, u32 len) {
    u64 p = buf_va & ~63ull, end = buf_va + len;
    for (; p < end; p += 64ull) __asm__ volatile("dc cvac, %0" :: "r"(p) : "memory");
    __asm__ volatile("dsb ish\n\tic ialluis\n\tdsb sy\n\tisb" ::: "memory");
}

/* ---- stage-3 module load (runs once per boot after PATCH_OK validation) ---- */

static u32 ln_check_module_header(const u8 *pl, u32 plen) {
    u32 abi, hsize, entry;
    if (plen < (u32)Z502_MODULE_HEADER_SIZE + 4u) return Z502_LOADER_ERR_MOD_HDR;
    if (ld64le(pl) != (u64)Z502_MODULE_MAGIC) return Z502_LOADER_ERR_MOD_HDR;
    abi = ld32le(pl + 8);
    hsize = ld32le(pl + 12);
    entry = ld32le(pl + 16);
    if (abi != (u32)Z502_MODULE_ABI_VERSION) return Z502_LOADER_ERR_MOD_HDR;
    if (hsize != (u32)Z502_MODULE_HEADER_SIZE) return Z502_LOADER_ERR_MOD_HDR;
    if (entry < (u32)Z502_MODULE_HEADER_SIZE || entry >= plen || (entry & 3u) != 0u) {
        return Z502_LOADER_ERR_MOD_HDR;
    }
    return Z502_LOADER_OK;
}

static void ln_load_fail(volatile z502_gate_state_t *s, u32 err, u32 detail,
                         void *buf, void *tables, void *api_blk) {
    if ((z502_ldiag()->flags & Z502_LDIAG_F_ALIAS_ON) != 0u) z502_alias_unmap();
    if (api_blk) LN_HFREE(api_blk);
    if (tables) LN_HFREE(tables);
    if (buf) LN_HFREE(buf);
    z502_ldiag()->flags |= Z502_LDIAG_F_ABANDON;
    z502_ldiag()->flags &= ~Z502_LDIAG_F_ALIAS_ON;
    z502_ldiag()->payload_va = 0u;
    z502_ldiag()->api_va = 0u;
    z502_ldiag()->module_state_va = 0u;
    z502_ldiag()->module_result = detail;
    ln_set_status(s, Z502_LOADER_ST_ERROR, err, 0u);
}

static void ln_try_load(volatile z502_gate_state_t *s) {
    volatile z502_ldiag_t *d = z502_ldiag();
    u8 hdr[Z502_WLP_HEADER_SIZE];
    u32 plen = s->aux1, err;
    u8 *buf = 0;
    u8 *tables = 0;
    z502_ram_api_t *api_blk = 0;
    s32 fd;

    if (!z502_ldiag_valid()) z502_ldiag_init();
    if (plen == 0u || plen > (u32)Z502_WLP_MAX_PAYLOAD) {
        ln_load_fail(s, Z502_LOADER_ERR_LEN, 0u, 0, 0, 0);
        return;
    }

    buf = (u8 *)LN_HALLOC(plen, FW_HEAP_POOL_DEFAULT);
    tables = (u8 *)LN_HALLOC(Z502_ALIAS_TABLES_BYTES, FW_HEAP_POOL_DEFAULT);
    api_blk = (z502_ram_api_t *)LN_HALLOC(256u, FW_HEAP_POOL_DEFAULT);
    if (buf == 0 || tables == 0 || api_blk == 0) {
        ln_load_fail(s, Z502_LOADER_ERR_HEAP, 0u, buf, tables, api_blk);
        return;
    }
    ln_fill_api(api_blk);
    d->payload_va = (u64)(usize)buf;
    d->api_va = (u64)(usize)api_blk;

    /* Re-read the whole patch into RAM and re-validate (SD contents may have
     * changed since the streaming CRC pass; the buffer copy is authoritative). */
    fd = LN_OPEN(ln_path_patch, 0u, LN_MODE_RO);
    if (fd < 0) { ln_load_fail(s, Z502_LOADER_ERR_LEN, 1u, buf, tables, api_blk); return; }
    if (!ln_read_exact(fd, hdr, (u32)Z502_WLP_HEADER_SIZE) ||
        z502_loader_check_header(hdr) != Z502_LOADER_OK ||
        ld32le(hdr + 24) != plen ||
        !ln_read_exact(fd, buf, plen)) {
        (void)LN_CLOSE(fd);
        ln_load_fail(s, Z502_LOADER_ERR_LEN, 2u, buf, tables, api_blk);
        return;
    }
    (void)LN_CLOSE(fd);
    /* The buffer holds the payload only; compare its CRC against the header
     * we just read (equivalent to z502_loader_validate on the whole file). */
    if (z502_loader_crc32(buf, plen) != ld32le(hdr + 28)) {
        ln_load_fail(s, Z502_LOADER_ERR_CRC, 0u, buf, tables, api_blk);
        return;
    }

    err = ln_check_module_header(buf, plen);
    if (err != Z502_LOADER_OK) { ln_load_fail(s, err, 0u, buf, tables, api_blk); return; }

    err = z502_alias_map((usize)tables, (usize)buf, plen);
    if (err != Z502_ALIAS_ERR_OK) {
        ln_load_fail(s, Z502_LOADER_ERR_ALIAS, err, buf, tables, api_blk);
        return;
    }
    d->flags |= Z502_LDIAG_F_ALIAS_ON;

    ln_sync_code((usize)buf, plen);

    {
        z502_module_init_fn init =
            (z502_module_init_fn)(usize)(z502_alias_va_of((usize)buf) + ld32le(buf + 16));
        int r = init(&api_blk->api);
        if (r != 0) {
            ln_load_fail(s, Z502_LOADER_ERR_MOD_INIT, (u32)r, buf, tables, api_blk);
            return;
        }
    }

    d->flags |= Z502_LDIAG_F_LOADED;
    d->module_result = 0u;
    ln_set_status(s, Z502_LOADER_ST_PATCH_OK, 0u, plen);
}

static void ln_probe(volatile z502_gate_state_t *s) {
    s32 fd;
    u8 hdr[Z502_WLP_HEADER_SIZE];
    u8 buf[LN_READ_CHUNK];
    u32 err, plen, want_crc, crc, remaining;

    /* WL.SKIP present -> explicit bypass, stock behaviour */
    fd = LN_OPEN(ln_path_skip, 0u, LN_MODE_RO);
    if (fd >= 0) {
        (void)LN_CLOSE(fd);
        ln_set_status(s, Z502_LOADER_ST_SKIPPED, 0u, 0u);
        return;
    }

    fd = LN_OPEN(ln_path_patch, 0u, LN_MODE_RO);
    if (fd < 0) {
        ln_set_status(s, Z502_LOADER_ST_NONE, 0u, 0u); /* no patch: normal stock path */
        return;
    }

    if (!ln_read_exact(fd, hdr, (u32)Z502_WLP_HEADER_SIZE)) {
        (void)LN_CLOSE(fd);
        ln_set_status(s, Z502_LOADER_ST_ERROR, Z502_LOADER_ERR_LEN, 0u);
        return;
    }
    err = z502_loader_check_header(hdr);
    if (err != Z502_LOADER_OK) {
        (void)LN_CLOSE(fd);
        ln_set_status(s, Z502_LOADER_ST_ERROR, err, 0u);
        return;
    }
    plen = ld32le(hdr + 24);
    want_crc = ld32le(hdr + 28);
    crc = 0xFFFFFFFFu;
    remaining = plen;
    while (remaining > 0u) {
        u32 want = remaining > LN_READ_CHUNK ? LN_READ_CHUNK : remaining;
        u32 got = 0u;
        if (LN_READ(fd, buf, want, &got) < 0 || got == 0u || got > want) {
            (void)LN_CLOSE(fd);
            ln_set_status(s, Z502_LOADER_ST_ERROR, Z502_LOADER_ERR_LEN, 0u);
            return;
        }
        crc = z502_loader_crc32_update(crc, buf, got);
        remaining -= got;
    }
    crc ^= 0xFFFFFFFFu;
    {   /* file must not contain trailing bytes beyond total_len */
        u32 extra = 1u;
        if (LN_READ(fd, buf, 1u, &extra) >= 0 && extra != 0u) {
            (void)LN_CLOSE(fd);
            ln_set_status(s, Z502_LOADER_ST_ERROR, Z502_LOADER_ERR_LEN, 0u);
            return;
        }
    }
    (void)LN_CLOSE(fd);
    if (crc != want_crc) {
        ln_set_status(s, Z502_LOADER_ST_ERROR, Z502_LOADER_ERR_CRC, 0u);
        return;
    }
    ln_set_status(s, Z502_LOADER_ST_PATCH_OK, 0u, plen);
}

static void ln_dispatch_module_ticks(volatile z502_gate_state_t *s) {
    volatile z502_ldiag_t *d = z502_ldiag();
    volatile z502_ram_api_t *ra;
    u32 n, i;
    if (!z502_ldiag_valid()) return;
    ra = (volatile z502_ram_api_t *)(usize)d->api_va;
    if (ra == 0) return;
    n = ra->tick_count;
    if (n > Z502_MAX_MODULE_TICKS) return;
    for (i = 0u; i < n; ++i) {
        z502_module_tick_fn fn = ra->ticks[i];
        void *arg = ra->tick_args[i];
        if (fn) fn(arg);
    }
    d->module_ticks = d->module_ticks + 1u;
    (void)s;
}

void z502_loader_tick(void) {
    volatile z502_gate_state_t *s = z502_gate_state();
    volatile z502_ldiag_t *d;
    u32 a0 = s->aux0;
    u32 state = a0 & 0xFFu;
    u32 retry;

    if (!z502_ldiag_valid()) z502_ldiag_init();
    d = z502_ldiag();

    if (state == (u32)Z502_LOADER_ST_PATCH_OK) {
        if ((d->flags & Z502_LDIAG_F_LOADED) != 0u) {
            ln_dispatch_module_ticks(s);   /* 20 Hz; no SD I/O */
        } else if ((d->flags & Z502_LDIAG_F_ABANDON) == 0u) {
            ln_try_load(s);                /* once per tick until loaded or abandoned */
        }
        return;
    }
    if (state == (u32)Z502_LOADER_ST_SKIPPED) return;

    retry = ((a0 >> 16) & 0xFFFFu) + 1u;
    if (retry < (u32)LN_RETRY_TICKS) {
        s->aux0 = (a0 & 0xFFFFu) | (retry << 16);
        return;
    }
    s->aux0 = a0 & 0xFFFFu;  /* reset retry counter, then probe */
    ln_probe(s);
}
