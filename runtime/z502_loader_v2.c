/* Fixed-memory Loader v2 for Z50II C1.03 (experimental preset only).
 *
 * Uses the stock dual-view code region:
 *   ROX 0x408d1000..0x408e0fff
 *   RW  0xa162d1000..0xa162e0fff
 * plus a fixed Loader state/API page and fixed data/bss region.
 *
 * No heap, no stage-1 page-table writes, no TLBI, no executable heap pages.
 */
#include "z502_wl_v2.h"
#include "z502_gate.h"
#include "z502_mem.h"

typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef int s32;

typedef s32 (*file_open_fn)(const char *, u32, u32);
typedef s32 (*file_read_fn)(s32, void *, u32, u32 *);
typedef s32 (*file_close_fn)(s32);

#define FILE_OPEN  ((file_open_fn)(unsigned long)FW_FN_FILE_OPEN)
#define FILE_READ  ((file_read_fn)(unsigned long)FW_FN_FILE_READ)
#define FILE_CLOSE ((file_close_fn)(unsigned long)FW_FN_FILE_CLOSE)

#define PATH_SKIP  "A:\\Z50II\\WL2.SKIP"
#define PATH_PATCH "A:\\Z50II\\WL2.PATCH"
#define PATH_PAT83 "A:\\Z50II\\WL2.PAT"

#define MODE_RO       0x20u
#define READ_CHUNK    128u
#define PROBE_START   20u
#define PROBE_RETRY   20u

/* Build-time patched. Non-zero in every released loader_v2 package. */
#ifndef Z502_WL_V2_LOADER_ID_VALUE
#define Z502_WL_V2_LOADER_ID_VALUE 0u
#endif

__attribute__((used, aligned(4)))
const volatile u32 z502_wl_v2_loader_id_const = Z502_WL_V2_LOADER_ID_VALUE;

#define STATE_PTR ((volatile z502_wl_v2_state_t *)(unsigned long)Z502_WL_V2_STATE_VA)
#define API_VA    (Z502_WL_V2_STATE_VA + 0xf00ull)
#define API_PTR   ((z502_wl_v2_api_t *)(unsigned long)API_VA)

_Static_assert(
    (Z502_WL_V2_CODE_VA + Z502_WL_V2_RW_OFFSET) == 0xa162d1000ull,
    "code RW alias mismatch");

static void publish_aux(volatile z502_wl_v2_state_t *st) {
    volatile z502_gate_state_t *g = z502_gate_state();
    g->aux0 = (st->last_status & 0xffu) |
              ((st->loaded & 1u) << 8) |
              ((st->tick_count & 0xffu) << 16) |
              ((st->done & 1u) << 24);
    g->aux1 = st->probe_ticks;
}

static void state_reset(volatile z502_wl_v2_state_t *st) {
    z502_zero_vol((volatile u8 *)(unsigned long)Z502_WL_V2_STATE_VA,
                  Z502_WL_V2_STATE_SIZE);
    st->abi_version = Z502_WL_V2_ABI_VERSION;
    st->last_status = Z502_WL_V2_ST_IDLE;
    st->loader_id = z502_wl_v2_loader_id_const;
    st->last_gate_tick = z502_gate_state()->ticks;
    publish_aux(st);
    __asm__ volatile("dmb ishst" ::: "memory");
    st->magic = Z502_WL_V2_STATE_MAGIC;
}

static void state_ensure(volatile z502_wl_v2_state_t *st) {
    volatile z502_gate_state_t *g = z502_gate_state();
    if (st->magic != Z502_WL_V2_STATE_MAGIC ||
        st->abi_version != Z502_WL_V2_ABI_VERSION ||
        g->ticks < st->last_gate_tick) {
        state_reset(st);
    }
    st->last_gate_tick = g->ticks;
}

static u32 crc32_update(u32 crc, const u8 *p, u32 n) {
    u32 i, b;
    for (i = 0u; i < n; ++i) {
        crc ^= p[i];
        for (b = 0u; b < 8u; ++b) {
            crc = (crc >> 1u) ^ ((crc & 1u) ? 0xEDB88320u : 0u);
        }
    }
    return crc;
}

static int read_exact(s32 fd, void *dst, u32 bytes) {
    u8 *out = (u8 *)dst;
    u32 total = 0u;
    while (total < bytes) {
        u32 want = bytes - total;
        u32 got = 0u;
        if (want > READ_CHUNK) want = READ_CHUNK;
        if (FILE_READ(fd, out + total, want, &got) < 0 || got == 0u || got > want) {
            return 0;
        }
        total += got;
    }
    return 1;
}

static u32 check_header(const u8 *raw, u32 file_len) {
    z502_wl_v2_header_t h;
    u32 i;
    u8 *hp = (u8 *)&h;
    for (i = 0u; i < sizeof(h); ++i) hp[i] = raw[i];
    if (h.magic != Z502_WL_V2_MAGIC) return Z502_WL_V2_ST_BAD_HDR;
    if (h.abi_version != Z502_WL_V2_ABI_VERSION) return Z502_WL_V2_ST_BAD_ABI;
    if (h.loader_id == 0u || h.loader_id != z502_wl_v2_loader_id_const) {
        return Z502_WL_V2_ST_BAD_ID;
    }
    if (h.code_va != Z502_WL_V2_CODE_VA || h.data_va != Z502_WL_V2_DATA_VA) {
        return Z502_WL_V2_ST_BAD_HDR;
    }
    if (h.code_size == 0u || h.code_size > Z502_WL_V2_CODE_SIZE || (h.code_size & 3u) != 0u) {
        return Z502_WL_V2_ST_BAD_HDR;
    }
    if ((h.data_size & 3u) != 0u || h.data_size > Z502_WL_V2_DATA_SIZE) {
        return Z502_WL_V2_ST_BAD_HDR;
    }
    if (h.bss_size > Z502_WL_V2_DATA_SIZE - h.data_size) {
        return Z502_WL_V2_ST_BAD_HDR;
    }
    if (h.entry_va < h.code_va || h.entry_va >= h.code_va + h.code_size ||
        (h.entry_va & 3u) != 0u) {
        return Z502_WL_V2_ST_BAD_HDR;
    }
    if ((u64)sizeof(h) + (u64)h.code_size + (u64)h.data_size != (u64)file_len) {
        return Z502_WL_V2_ST_BAD_HDR;
    }
    return Z502_WL_V2_ST_OK;
}

static int register_tick_cb(z502_v2_tick_cb_t fn) {
    volatile z502_wl_v2_state_t *st = STATE_PTR;
    u32 n;
    if (!fn || st->magic != Z502_WL_V2_STATE_MAGIC ||
        st->load_in_progress == 0u || st->loaded != 0u) return -1;
    n = st->tick_count;
    if (n >= Z502_V2_MAX_TICKS) return -1;
    st->ticks[n] = fn;
    __asm__ volatile("dmb ishst" ::: "memory");
    st->tick_count = n + 1u;
    return 0;
}

static void fill_api(volatile z502_wl_v2_state_t *st) {
    z502_wl_v2_api_t *api = API_PTR;
    u32 i;
    for (i = 0u; i < sizeof(*api); ++i) ((volatile u8 *)api)[i] = 0u;
    api->abi_version = Z502_WL_V2_API_ABI;
    api->struct_size = sizeof(*api);
    api->loader_id = st->loader_id;
    api->max_ticks = Z502_V2_MAX_TICKS;
    api->state = st;
    api->register_tick = register_tick_cb;
    __asm__ volatile("dmb ishst" ::: "memory");
}

static void clear_registrations(volatile z502_wl_v2_state_t *st) {
    u32 i;
    for (i = 0u; i < Z502_V2_MAX_TICKS; ++i) st->ticks[i] = 0;
    st->tick_count = 0u;
    __asm__ volatile("dmb ishst" ::: "memory");
}

static void sync_icache(void *va_rw, u32 len) {
    u64 p = (u64)(unsigned long)va_rw & ~63ull;
    u64 end = (u64)(unsigned long)va_rw + len;
    while (p < end) {
        __asm__ volatile("dc cvac, %0" :: "r"(p) : "memory");
        p += 64ull;
    }
    __asm__ volatile(
        "dsb ish\n"
        "ic ialluis\n"
        "dsb ish\n"
        "isb\n"
        ::: "memory");
}

static void finish_error(volatile z502_wl_v2_state_t *st, u32 status) {
    clear_registrations(st);
    st->loaded = 0u;
    st->last_status = status;
    st->done = 1u;
    st->load_in_progress = 0u;
    publish_aux(st);
}

static void try_load(volatile z502_wl_v2_state_t *st) {
    u8 raw_hdr[Z502_WL_V2_HEADER_SIZE];
    z502_wl_v2_header_t h;
    z502_wl_v2_api_t *api = API_PTR;
    z502_wl_v2_entry_t entry;
    u8 *code_rw = (u8 *)(unsigned long)(Z502_WL_V2_CODE_VA + Z502_WL_V2_RW_OFFSET);
    u32 *data_rw = (u32 *)(unsigned long)Z502_WL_V2_DATA_VA;
    s32 fd;
    u32 i, crc, extra;
    int rc;

    if (__atomic_exchange_n(&st->load_in_progress, 1u, __ATOMIC_ACQ_REL) != 0u) return;
    clear_registrations(st);
    st->loaded = 0u;

    fd = FILE_OPEN(PATH_SKIP, 0u, MODE_RO);
    if (fd >= 0) {
        (void)FILE_CLOSE(fd);
        st->last_status = Z502_WL_V2_ST_SKIPPED;
        st->done = 1u;
        st->load_in_progress = 0u;
        publish_aux(st);
        return;
    }

    fd = FILE_OPEN(PATH_PATCH, 0u, MODE_RO);
    if (fd < 0) fd = FILE_OPEN(PATH_PAT83, 0u, MODE_RO);
    if (fd < 0) {
        st->last_status = Z502_WL_V2_ST_NO_FILE;
        st->load_in_progress = 0u;
        publish_aux(st);
        return;
    }

    if (!read_exact(fd, raw_hdr, sizeof(raw_hdr))) {
        (void)FILE_CLOSE(fd);
        finish_error(st, Z502_WL_V2_ST_READ_ERR);
        return;
    }
    for (i = 0u; i < sizeof(h); ++i) ((u8 *)&h)[i] = raw_hdr[i];

    if (h.code_size == 0u || h.code_size > Z502_WL_V2_CODE_SIZE ||
        h.data_size > Z502_WL_V2_DATA_SIZE || h.bss_size > Z502_WL_V2_DATA_SIZE ||
        h.code_size + h.data_size > Z502_WL_V2_CODE_SIZE + Z502_WL_V2_DATA_SIZE) {
        (void)FILE_CLOSE(fd);
        finish_error(st, Z502_WL_V2_ST_BAD_HDR);
        return;
    }
    rc = (int)check_header(raw_hdr, (u32)sizeof(h) + h.code_size + h.data_size);
    if (rc != Z502_WL_V2_ST_OK) {
        (void)FILE_CLOSE(fd);
        finish_error(st, (u32)rc);
        return;
    }
    if (!read_exact(fd, code_rw, h.code_size) ||
        !read_exact(fd, data_rw, h.data_size)) {
        (void)FILE_CLOSE(fd);
        finish_error(st, Z502_WL_V2_ST_READ_ERR);
        return;
    }
    extra = 1u;
    rc = FILE_READ(fd, raw_hdr, 1u, &extra);
    (void)FILE_CLOSE(fd);
    if (rc >= 0 && extra != 0u) {
        finish_error(st, Z502_WL_V2_ST_BAD_HDR);
        return;
    }

    crc = 0xFFFFFFFFu;
    crc = crc32_update(crc, code_rw, h.code_size);
    crc = crc32_update(crc, (const u8 *)data_rw, h.data_size) ^ 0xFFFFFFFFu;
    if (crc != h.crc32) {
        finish_error(st, Z502_WL_V2_ST_BAD_CRC);
        return;
    }
    for (i = 0u; i < h.bss_size; ++i) ((volatile u8 *)data_rw)[h.data_size + i] = 0u;
    __asm__ volatile("dmb ishst" ::: "memory");

    if (*(volatile u32 *)(unsigned long)h.code_va != *(volatile u32 *)(unsigned long)code_rw) {
        finish_error(st, Z502_WL_V2_ST_BAD_HDR);
        return;
    }
    sync_icache(code_rw, h.code_size);

    st->loader_id = h.loader_id;
    st->code_size = h.code_size;
    st->data_size = h.data_size;
    st->bss_size = h.bss_size;
    st->code_crc32 = h.crc32;
    st->feature_mask = h.feature_mask;
    fill_api(st);

    entry = (z502_wl_v2_entry_t)(unsigned long)h.entry_va;
    rc = entry(api);
    if (rc != 0) {
        st->init_result = (u32)rc;
        finish_error(st, Z502_WL_V2_ST_INIT_FAIL);
        return;
    }
    st->init_result = 0u;
    __asm__ volatile("dmb ishst" ::: "memory");
    st->loaded = 1u;
    st->last_status = Z502_WL_V2_ST_OK;
    st->done = 1u;
    st->load_in_progress = 0u;
    publish_aux(st);
}

void z502_loader_v2_tick(void) {
    volatile z502_wl_v2_state_t *st = STATE_PTR;
    u32 n, i;

    state_ensure(st);
    st->probe_ticks = st->probe_ticks + 1u;
    publish_aux(st);

    if (st->loaded != 0u) {
        n = st->tick_count;
        if (n > Z502_V2_MAX_TICKS) n = Z502_V2_MAX_TICKS;
        for (i = 0u; i < n; ++i) {
            z502_v2_tick_cb_t fn = st->ticks[i];
            if (fn) fn();
        }
        return;
    }
    if (st->done != 0u) return;

    if (st->probe_ticks >= PROBE_START &&
        ((st->probe_ticks - PROBE_START) % PROBE_RETRY) == 0u) {
        try_load(st);
    }
}
