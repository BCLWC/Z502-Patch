/* z502-patch — EXPEED 7 IPU subject-detection model hot-switch (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss). Clean-room
 * implementation of the live-pool slot replacement idea used for Z6III/Z8,
 * re-derived and byte-verified for Z50II C1.03:
 *   pool base ptr  0x0A02F9B8B8   desc ptr 0x0A02F9B938 (= pool + 0x7E0000)
 *   load counter   0x0A02F9B940   MTX_IPUSVC handle 0x0A02F98B88
 *   desc+0x78 entry table {mid, sub, rel, span}, +0x80 pcnnp_off,
 *   +0x88 entry_cnt (10), +0x98 layout_end            (stock 0x40c9b4cc)
 *
 * Safety model (fail closed):
 *   - live slot is resolved from the stock descriptor and both ROM + RAM
 *     PCNNP headers must match the expected model before anything is touched;
 *   - SD files must match a CRC32 whitelist of known model builds and the
 *     first 16 command-stream bytes of the stock payload (pass 1, read-only);
 *   - the payload is written under MTX_IPUSVC (pass 2) and re-verified; any
 *     short read / CRC change restores the immutable ROM payload;
 *   - "Stock" always restores from ROM, no SD access needed.
 */
#include <stddef.h>
#include "ai_models.h"
#include "z502_mem.h"
#include "z502_persist.h"
#include "z502_ui_api.h"

typedef unsigned long (*ai_heap_alloc_fn)(unsigned int bytes, unsigned int pool);
typedef void (*ai_heap_free_fn)(void *p);
typedef int (*ai_file_open_fn)(const char *path, unsigned int flags, unsigned int mode);
typedef int (*ai_file_read_fn)(int fd, void *dst, unsigned int bytes, unsigned int *actual);
typedef int (*ai_file_close_fn)(int fd);
typedef void (*ai_dcache_clean_fn)(uint64_t va, uint32_t len);
typedef uint32_t (*ai_mtx_timedlock_fn)(volatile uint32_t *h, int32_t tmo);
typedef void (*ai_mtx_unlock_fn)(volatile uint32_t *h);
typedef void (*ai_sleep_fn)(uint32_t ms);

#define AI_HEAP_ALLOC   ((ai_heap_alloc_fn)(uintptr_t)FW_FN_HEAP_ALLOC)
#define AI_HEAP_FREE    ((ai_heap_free_fn)(uintptr_t)FW_FN_HEAP_FREE)
#define AI_FILE_OPEN    ((ai_file_open_fn)(uintptr_t)FW_FN_FILE_OPEN)
#define AI_FILE_READ    ((ai_file_read_fn)(uintptr_t)FW_FN_FILE_READ)
#define AI_FILE_CLOSE   ((ai_file_close_fn)(uintptr_t)FW_FN_FILE_CLOSE)
#define AI_DCACHE_CLEAN ((ai_dcache_clean_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)
#define AI_MTX_TRYLOCK  ((ai_mtx_timedlock_fn)(uintptr_t)FW_FN_OS_MTX_TIMEDLOCK)
#define AI_MTX_UNLOCK   ((ai_mtx_unlock_fn)(uintptr_t)FW_FN_OS_MTX_UNLOCK)
#define AI_SLEEP_MS     ((ai_sleep_fn)(uintptr_t)FW_FN_OS_SLEEP_MS)
#define AI_FILE_MODE_RO 0x20u

#define AI_Z8M1_MAGIC      0x314D385Au /* "Z8M1" */
#define AI_Z8M1_VERSION    1u
#define AI_Z8M1_HDR_BYTES  0x40u
#define AI_CMD_HEAD_BYTES  16u
#define AI_MIN_ENTRIES     10u
#define AI_MAX_ENTRIES     32u

typedef struct {
    uint64_t stock_va;
    uint32_t model_id;
    uint32_t hoff;
    uint32_t plen;
    uint32_t stock_crc;
} ai_spec_t;

typedef struct {
    const char *name;   /* file name on SD (A:\AI_MODELS\<name> or A:\<name>) */
    uint32_t    ver;    /* Z8M1 +0x20 model_id_or_ver */
    uint32_t    crc;    /* CRC32 of the PCNNP payload */
} ai_variant_t;

static const ai_spec_t k_spec[Z502_AI_SLOT_COUNT] = {
    { 0x42340000ull, 744u, 0xB0u, 0x178E2Eu, 0xD6A044D5u }, /* Bird */
    { 0x42220000ull, 740u, 0xB0u, 0x11C944u, 0x2ECEB8FCu }, /* Animal */
    { 0x425E0000ull, 754u, 0xB0u, 0x1781C6u, 0xA00B1350u }, /* Airplane */
    { 0x42030000ull, 700u, 0xF0u, 0x13D9ECu, 0xC571F75Au }, /* People */
    { 0x424C0000ull, 750u, 0xB0u, 0x113E7Eu, 0xBA00C504u }, /* Vehicle */
};

/* Bird menu index 1..4 */
static const ai_variant_t k_bird[4] = {
    { "PCNNP744_V4.BIN",     4u, 0xB141D808u },
    { "PCNNP744_V3.BIN",     3u, 0x1EDAC0E6u },
    { "PCNNP744_V2.BIN",     2u, 0x4BAEC45Au },
    { "PCNNP744_V3_CAL.BIN", 3u, 0xEBFCC41Eu },
};

/* Optimized build for slots 1..4 */
static const ai_variant_t k_opt[4] = {
    { "PCNNP740.BIN", 740u, 0xEE2F6617u },
    { "PCNNP754.BIN", 754u, 0xDC47CABDu },
    { "PCNNP700.BIN", 700u, 0x6C6F51CDu },
    { "PCNNP750.BIN", 750u, 0x0EAAFA29u },
};

/* "Other models" preset -> slot mask (bit = slot index) */
static const uint8_t k_other_mask[Z502_AI_OTHER_COUNT] = {
    0x00u,                      /* Stock */
    0x1Eu,                      /* All: animal + airplane + people + vehicle */
    0x02u,                      /* Animal */
    0x04u,                      /* Airplane */
    0x18u,                      /* People + Vehicle */
};

static const char k_dir_models[] = "A:\\AI_MODELS\\";
static const char k_dir_root[]   = "A:\\";

static const uint32_t k_crc_nib[16] = {
    0x00000000u, 0x1DB71064u, 0x3B6E20C8u, 0x26D930ACu,
    0x76DC4190u, 0x6B6B51F4u, 0x4DB26158u, 0x5005713Cu,
    0xEDB88320u, 0xF00F9344u, 0xD6D6A3E8u, 0xCB61B38Cu,
    0x9B64C2B0u, 0x86D3D2D4u, 0xA00AE278u, 0xBDBDF21Cu,
};

/* ------------------------------------------------------------------ utils */

static inline uint32_t rd32(const volatile void *p) {
    const volatile uint8_t *b = (const volatile uint8_t *)p;
    return (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

static inline uint32_t mem32(uint64_t va) { return *(const volatile uint32_t *)(uintptr_t)va; }
static inline uint64_t mem64(uint64_t va) { return *(const volatile uint64_t *)(uintptr_t)va; }

static uint32_t crc_update(uint32_t crc, const volatile uint8_t *p, uint32_t len) {
    crc = ~crc;
    for (uint32_t i = 0u; i < len; i++) {
        crc ^= p[i];
        crc = (crc >> 4) ^ k_crc_nib[crc & 0xFu];
        crc = (crc >> 4) ^ k_crc_nib[crc & 0xFu];
    }
    return ~crc;
}

uint32_t z502_ai_crc32(const void *data, uint32_t len) {
    return crc_update(0u, (const volatile uint8_t *)data, len);
}

static int va_range_ok(uint64_t base, uint64_t size, uint64_t lo, uint64_t hi) {
    if (hi <= lo || base < lo || size > hi - lo) {
        return 0;
    }
    return (base - lo) <= (hi - lo) - size;
}

static void copy_bytes(uint64_t dst, const volatile uint8_t *src, uint32_t len) {
    volatile uint8_t *d = (volatile uint8_t *)(uintptr_t)dst;
    uint32_t i = 0u;
    if ((((uintptr_t)d | (uintptr_t)src) & 7u) == 0u) {
        volatile uint64_t *d8 = (volatile uint64_t *)(uintptr_t)d;
        const volatile uint64_t *s8 = (const volatile uint64_t *)(uintptr_t)src;
        for (; i + 8u <= len; i += 8u) {
            d8[i >> 3] = s8[i >> 3];
        }
    }
    for (; i < len; i++) {
        d[i] = src[i];
    }
}

static int pcnnp_hdr_ok(const volatile uint8_t *h, const ai_spec_t *sp) {
    static const char magic[8] = { 'P', 'C', 'N', 'N', 'P', 0, 0, 0 };
    for (uint32_t i = 0u; i < 8u; i++) {
        if (h[i] != (uint8_t)magic[i]) {
            return 0;
        }
    }
    return rd32(h + 0x18u) == sp->hoff && rd32(h + 0x20u) == sp->plen;
}

/* ------------------------------------------------------------ sync state */

static volatile uint32_t *ai_state(void) {
    return (volatile uint32_t *)(uintptr_t)FW_AI_MODELS_STATE_VA;
}

static uint32_t state_load(void) {
    uint32_t st = *ai_state();
    if ((st & Z502_AI_ST_MAGIC_MASK) != Z502_AI_ST_MAGIC) {
        st = Z502_AI_ST_MAGIC;
        *ai_state() = st;
    }
    return st;
}

static uint32_t bird_sel(void) {
    uint32_t v = z502_persist_get_field_w2(Z502_PERSIST_W2_AI_BIRD_SHIFT, Z502_PERSIST_W2_AI_BIRD_MASK, 0u);
    return (v < Z502_AI_BIRD_COUNT) ? v : 0u;
}

static uint32_t other_sel(void) {
    uint32_t v = z502_persist_get_field_w2(Z502_PERSIST_W2_AI_OTHER_SHIFT, Z502_PERSIST_W2_AI_OTHER_MASK, 0u);
    return (v < Z502_AI_OTHER_COUNT) ? v : 0u;
}

/* Desired variant for a slot, NULL = stock ROM */
static const ai_variant_t *want_variant(uint32_t slot) {
    if (slot == Z502_AI_SLOT_BIRD) {
        uint32_t b = bird_sel();
        return b ? &k_bird[b - 1u] : (const ai_variant_t *)0;
    }
    if (slot >= Z502_AI_SLOT_COUNT) {
        return (const ai_variant_t *)0;
    }
    return ((k_other_mask[other_sel()] >> slot) & 1u) ? &k_opt[slot - 1u] : (const ai_variant_t *)0;
}

/* -------------------------------------------------------- slot resolving */

static int resolve_slot(const ai_spec_t *sp, uint64_t *out_slot_va) {
    uint64_t pool, pool_end, desc, ent_tbl;
    uint32_t pcnnp_off, ent_cnt, layout_end;

    if (mem32(FW_IPU_LOAD_CNT_VA) < FW_IPU_MIN_LOAD_COUNT) {
        return Z502_AI_ERR_NOT_READY;
    }
    pool = mem64(FW_IPU_POOL_BASE_PTR_VA);
    if ((pool & 0xFFFull) != 0ull ||
        !va_range_ok(pool, FW_IPU_POOL_BYTES, FW_IPU_POOL_LO, FW_IPU_POOL_HI)) {
        return Z502_AI_ERR_POOL_RANGE;
    }
    pool_end = pool + FW_IPU_POOL_BYTES;
    desc = mem64(FW_IPU_DESC_PTR_VA);
    if ((desc & 7ull) != 0ull || !va_range_ok(desc, 0xA0ull, pool, pool_end)) {
        return Z502_AI_ERR_DESC_RANGE;
    }
    ent_tbl = mem64(desc + 0x78ull);
    pcnnp_off = mem32(desc + 0x80ull);
    ent_cnt = mem32(desc + 0x88ull);
    layout_end = mem32(desc + 0x98ull);
    if (ent_cnt < AI_MIN_ENTRIES || ent_cnt > AI_MAX_ENTRIES ||
        pcnnp_off >= FW_IPU_POOL_BYTES || layout_end < pcnnp_off ||
        layout_end > FW_IPU_POOL_BYTES || (ent_tbl & 3ull) != 0ull ||
        !va_range_ok(ent_tbl, (uint64_t)ent_cnt * 16ull, pool, pool_end)) {
        return Z502_AI_ERR_ENTRY;
    }
    if (!pcnnp_hdr_ok((const volatile uint8_t *)(uintptr_t)sp->stock_va, sp)) {
        return Z502_AI_ERR_ROM_HDR;
    }
    for (uint32_t i = 0u; i < ent_cnt; i++) {
        uint64_t e = ent_tbl + (uint64_t)i * 16ull;
        if (mem32(e) != sp->model_id || mem32(e + 4ull) != 0u) {
            continue;
        }
        uint32_t rel = mem32(e + 8ull);
        uint32_t span = mem32(e + 12ull);
        uint64_t base = pool + pcnnp_off;
        uint64_t slot_va = base + rel;
        if ((uint64_t)rel > pool_end - base || (slot_va & 0xFull) != 0ull ||
            (uint64_t)sp->hoff + sp->plen > span ||
            !va_range_ok(slot_va, span, base, pool + layout_end)) {
            return Z502_AI_ERR_ENTRY;
        }
        if (!pcnnp_hdr_ok((const volatile uint8_t *)(uintptr_t)slot_va, sp)) {
            return Z502_AI_ERR_SLOT_HDR;
        }
        *out_slot_va = slot_va;
        return Z502_AI_OK;
    }
    return Z502_AI_ERR_ENTRY;
}

/* -------------------------------------------------------------- locking */

static int ipu_lock(void) {
    volatile uint32_t *h = (volatile uint32_t *)(uintptr_t)FW_IPU_MTX_SVC_VA;
    if (*h == 0u) {
        return 0;
    }
    for (uint32_t i = 0u; i < Z502_AI_LOCK_RETRIES; i++) {
        if (AI_MTX_TRYLOCK(h, 0) != 0u) {
            return 1;
        }
        AI_SLEEP_MS(Z502_AI_LOCK_WAIT_MS);
    }
    return 0;
}

static void ipu_unlock(void) {
    AI_MTX_UNLOCK((volatile uint32_t *)(uintptr_t)FW_IPU_MTX_SVC_VA);
}

static void rom_to_slot(const ai_spec_t *sp, uint64_t slot_va) {
    copy_bytes(slot_va + sp->hoff, (const volatile uint8_t *)(uintptr_t)(sp->stock_va + sp->hoff), sp->plen);
    AI_DCACHE_CLEAN(slot_va + sp->hoff, sp->plen);
}

static int restore_stock(const ai_spec_t *sp, uint64_t slot_va) {
    if (!ipu_lock()) {
        return Z502_AI_ERR_BUSY;
    }
    rom_to_slot(sp, slot_va);
    ipu_unlock();
    return Z502_AI_OK;
}

/* ------------------------------------------------------------ file apply */

static int open_model(const char *name) {
    char path[64];
    for (uint32_t d = 0u; d < 2u; d++) {
        uint32_t p = 0u;
        for (const char *s = d ? k_dir_root : k_dir_models; *s && p < 40u; s++) {
            path[p++] = *s;
        }
        for (const char *s = name; *s && p < 63u; s++) {
            path[p++] = *s;
        }
        path[p] = '\0';
        int fd = AI_FILE_OPEN(path, 0u, AI_FILE_MODE_RO);
        if (fd >= 0) {
            return fd;
        }
    }
    return -1;
}

static int read_chunk(int fd, uint8_t *buf, uint32_t *got) {
    *got = 0u;
    z502_mem_dcache_civac(buf, Z502_AI_IO_BUF_BYTES);
    if (AI_FILE_READ(fd, buf, Z502_AI_IO_BUF_BYTES, got) < 0 || *got > Z502_AI_IO_BUF_BYTES) {
        *got = 0u;
        return -1;
    }
    z502_mem_dcache_civac(buf, Z502_AI_IO_BUF_BYTES);
    return 0;
}

/* Returns header length (0x40 for Z8M1, hoff for raw PCNNP) or 0 if rejected. */
static uint32_t check_file_hdr(const uint8_t *h, uint32_t got, const ai_spec_t *sp, const ai_variant_t *v) {
    if (got < AI_Z8M1_HDR_BYTES) {
        return 0u;
    }
    if (rd32(h) == AI_Z8M1_MAGIC) {
        if (rd32(h + 0x04u) != AI_Z8M1_VERSION ||
            crc_update(0u, h, 0x3Cu) != rd32(h + 0x3Cu) ||
            rd32(h + 0x10u) != sp->plen || rd32(h + 0x14u) != v->crc ||
            rd32(h + 0x1Cu) != sp->hoff || rd32(h + 0x20u) != v->ver) {
            return 0u;
        }
        return AI_Z8M1_HDR_BYTES;
    }
    if (got >= sp->hoff && pcnnp_hdr_ok(h, sp)) {
        return sp->hoff;
    }
    return 0u;
}

/* One streaming pass over the file. dst == 0 -> verify only. */
static int file_pass(const ai_spec_t *sp, const ai_variant_t *v, uint8_t *buf, uint64_t dst) {
    const volatile uint8_t *rom_pay = (const volatile uint8_t *)(uintptr_t)(sp->stock_va + sp->hoff);
    uint32_t done = 0u, crc = 0u, got = 0u, hdr_len, off;
    int rc = Z502_AI_OK;
    int fd = open_model(v->name);

    if (fd < 0) {
        return Z502_AI_ERR_NO_FILE;
    }
    if (read_chunk(fd, buf, &got) != 0) {
        rc = Z502_AI_ERR_SHORT_READ;
        goto out;
    }
    hdr_len = check_file_hdr(buf, got, sp, v);
    if (hdr_len == 0u) {
        rc = Z502_AI_ERR_BAD_HDR;
        goto out;
    }
    off = hdr_len;
    for (;;) {
        uint32_t n = got - off;
        if (n > sp->plen - done) {
            rc = Z502_AI_ERR_BAD_HDR; /* trailing bytes after payload */
            goto out;
        }
        if (done < AI_CMD_HEAD_BYTES) {
            for (uint32_t i = 0u; i < n && done + i < AI_CMD_HEAD_BYTES; i++) {
                if (buf[off + i] != rom_pay[done + i]) {
                    rc = Z502_AI_ERR_CMD_MISMATCH;
                    goto out;
                }
            }
        }
        crc = crc_update(crc, buf + off, n);
        if (dst != 0ull) {
            copy_bytes(dst + done, buf + off, n);
        }
        done += n;
        if (read_chunk(fd, buf, &got) != 0) {
            rc = Z502_AI_ERR_SHORT_READ;
            goto out;
        }
        off = 0u;
        if (got == 0u) {
            break;
        }
    }
    if (done != sp->plen) {
        rc = Z502_AI_ERR_SHORT_READ;
    } else if (crc != v->crc) {
        rc = Z502_AI_ERR_BAD_CRC;
    }
out:
    (void)AI_FILE_CLOSE(fd);
    return rc;
}

static int apply_file(const ai_spec_t *sp, const ai_variant_t *v, uint64_t slot_va) {
    unsigned long raw = AI_HEAP_ALLOC(Z502_AI_IO_BUF_BYTES + 64u, FW_HEAP_POOL_DEFAULT);
    uint8_t *buf;
    int rc;

    if (raw == 0ul) {
        raw = AI_HEAP_ALLOC(Z502_AI_IO_BUF_BYTES + 64u, 1u);
    }
    if (raw == 0ul) {
        return Z502_AI_ERR_ALLOC;
    }
    buf = (uint8_t *)((raw + 63ul) & ~63ul);

    rc = file_pass(sp, v, buf, 0ull);          /* pass 1: read-only validation */
    if (rc == Z502_AI_OK) {
        if (!ipu_lock()) {
            rc = Z502_AI_ERR_BUSY;
        } else {
            rc = file_pass(sp, v, buf, slot_va + sp->hoff); /* pass 2: stream into pool */
            if (rc != Z502_AI_OK) {
                rom_to_slot(sp, slot_va);      /* never leave a half-written model */
            } else {
                AI_DCACHE_CLEAN(slot_va + sp->hoff, sp->plen);
            }
            ipu_unlock();
        }
    }
    AI_HEAP_FREE((void *)raw);
    return rc;
}

static int sync_slot(uint32_t slot) {
    const ai_spec_t *sp = &k_spec[slot];
    const ai_variant_t *v = want_variant(slot);
    uint64_t slot_va = 0ull;
    int rc = resolve_slot(sp, &slot_va);
    if (rc != Z502_AI_OK) {
        return rc;
    }
    uint32_t cur = crc_update(0u, (const volatile uint8_t *)(uintptr_t)(slot_va + sp->hoff), sp->plen);
    if (cur == (v ? v->crc : sp->stock_crc)) {
        return Z502_AI_OK;                     /* already in the requested state */
    }
    return v ? apply_file(sp, v, slot_va) : restore_stock(sp, slot_va);
}

/* ------------------------------------------------------------- tick/menu */

void z502_ai_models_tick(void) {
    uint32_t st = state_load();
    uint32_t synced = (st >> Z502_AI_ST_SYNC_SHIFT) & Z502_AI_ALL_SLOTS;

    if (mem32(FW_IPU_LOAD_CNT_VA) < FW_IPU_MIN_LOAD_COUNT) {
        if (synced) {
            *ai_state() = st & ~(Z502_AI_ALL_SLOTS << Z502_AI_ST_SYNC_SHIFT);
        }
        return;
    }
    if (synced == Z502_AI_ALL_SLOTS) {
        return;                                /* steady state: zero work, zero SD I/O */
    }

    uint32_t slot = 0u;
    while (slot < Z502_AI_SLOT_COUNT && ((synced >> slot) & 1u)) {
        slot++;
    }
    uint32_t live = (st >> Z502_AI_ST_LIVE_SHIFT) & Z502_AI_ALL_SLOTS;
    /* Fast boot path: Nikon's IPU loader just populated DRAM from stock ROM.
     * If this slot wants Stock (want_variant == NULL) and wasn't dirtied by a live
     * menu switch, mark synced immediately instead of CRC-scanning 6.7 MB at boot! */
    if (want_variant(slot) == NULL && ((live >> slot) & 1u) == 0u) {
        st |= (1u << slot) << Z502_AI_ST_SYNC_SHIFT;
        *ai_state() = st;
        return;
    }
    int rc = sync_slot(slot);
    st = state_load();
    live = (st >> Z502_AI_ST_LIVE_SHIFT) & Z502_AI_ALL_SLOTS;
    uint32_t retry = (st >> Z502_AI_ST_RETRY_SHIFT) & 0xFu;

    if (rc == Z502_AI_ERR_BUSY && retry < Z502_AI_MAX_BUSY_RETRY) {
        st = (st & ~(0xFu << Z502_AI_ST_RETRY_SHIFT)) | ((retry + 1u) << Z502_AI_ST_RETRY_SHIFT);
        *ai_state() = st;
        return;                                /* try again next tick */
    }
    st &= ~(0xFu << Z502_AI_ST_RETRY_SHIFT);
    st |= (1u << slot) << Z502_AI_ST_SYNC_SHIFT;
    st &= ~((1u << slot) << Z502_AI_ST_LIVE_SHIFT);
    if (rc != Z502_AI_OK) {
        st = (st & ~(0xFu << Z502_AI_ST_ERR_SHIFT)) |
             (((uint32_t)rc & 0xFu) << Z502_AI_ST_ERR_SHIFT);
        if ((live >> slot) & 1u) {
            /* User just picked a model that could not be applied: show "Stock"
             * again in the menu and roll the affected slots back to ROM. */
            if (slot == Z502_AI_SLOT_BIRD) {
                z502_persist_set_field_w2(Z502_PERSIST_W2_AI_BIRD_SHIFT, Z502_PERSIST_W2_AI_BIRD_MASK, 0u);
                st &= ~(1u << Z502_AI_ST_SYNC_SHIFT);
            } else {
                z502_persist_set_field_w2(Z502_PERSIST_W2_AI_OTHER_SHIFT, Z502_PERSIST_W2_AI_OTHER_MASK, 0u);
                st &= ~(Z502_AI_OTHER_SLOTS << Z502_AI_ST_SYNC_SHIFT);
                st &= ~(Z502_AI_OTHER_SLOTS << Z502_AI_ST_LIVE_SHIFT);
            }
        }
    } else {
        st &= ~(0xFu << Z502_AI_ST_ERR_SHIFT);
    }
    *ai_state() = st;
}

static void mark_dirty(uint32_t mask) {
    uint32_t st = state_load();
    st &= ~(mask << Z502_AI_ST_SYNC_SHIFT);
    st |= mask << Z502_AI_ST_LIVE_SHIFT;
    st &= ~(0xFu << Z502_AI_ST_RETRY_SHIFT);
    *ai_state() = st;
}

/* ---- Dynamic SD presence probing (only show models actually on the card) ---- */

static int ai_is_zh(void) {
    return fw_ui_language() == FW_LANG_ZH;
}

static int file_exists_on_sd(const char *name) {
    int fd = open_model(name);
    if (fd >= 0) {
        (void)AI_FILE_CLOSE(fd);
        return 1;
    }
    return 0;
}

static uint32_t bird_avail_mask(void) {
    return (state_load() >> Z502_AI_ST_BAVAIL_SHIFT) & 0xFu;
}

static uint32_t other_avail_mask(void) {
    return (state_load() >> Z502_AI_ST_OAVAIL_SHIFT) & 0xFu;
}

/* Map UI row index (0..N-1) <-> canonical Bird option (0=Stock, 1=V4..4=V3C) */
static uint32_t bird_ui_to_canon(uint32_t ui_idx) {
    if (ui_idx == 0u) return 0u;
    uint32_t mask = bird_avail_mask();
    uint32_t pos = 0u;
    for (uint32_t i = 0u; i < 4u; i++) {
        if ((mask >> i) & 1u) {
            pos++;
            if (pos == ui_idx) return i + 1u;
        }
    }
    return 0u;
}

static uint32_t bird_canon_to_ui(uint32_t canon) {
    if (canon == 0u || canon >= Z502_AI_BIRD_COUNT) return 0u;
    uint32_t mask = bird_avail_mask();
    uint32_t pos = 0u;
    for (uint32_t i = 0u; i < 4u; i++) {
        if ((mask >> i) & 1u) {
            pos++;
            if (i + 1u == canon) return pos;
        }
    }
    return 0u;
}

/* Other preset availability:
 *   1 (All)            needs all 4 files (mask == 0xF)
 *   2 (Animal)         needs bit 0 (740)
 *   3 (Airplane)       needs bit 1 (754)
 *   4 (People+Vehicle) needs bits 2 & 3 (700 & 750) */
static int other_canon_avail(uint32_t canon, uint32_t omask) {
    if (canon == 1u) return (omask & 0xFu) == 0xFu;
    if (canon == 2u) return (omask & 0x1u) != 0u;
    if (canon == 3u) return (omask & 0x2u) != 0u;
    if (canon == 4u) return (omask & 0xCu) == 0xCu;
    return 0;
}

static uint32_t other_ui_to_canon(uint32_t ui_idx) {
    if (ui_idx == 0u) return 0u;
    uint32_t omask = other_avail_mask();
    uint32_t pos = 0u;
    for (uint32_t c = 1u; c < Z502_AI_OTHER_COUNT; c++) {
        if (other_canon_avail(c, omask)) {
            pos++;
            if (pos == ui_idx) return c;
        }
    }
    return 0u;
}

static uint32_t other_canon_to_ui(uint32_t canon) {
    if (canon == 0u || canon >= Z502_AI_OTHER_COUNT) return 0u;
    uint32_t omask = other_avail_mask();
    uint32_t pos = 0u;
    for (uint32_t c = 1u; c < Z502_AI_OTHER_COUNT; c++) {
        if (other_canon_avail(c, omask)) {
            pos++;
            if (c == canon) return pos;
        }
    }
    return 0u;
}

void z502_ai_bird_menu_open(void) {
    uint32_t mask = 0u;
    for (uint32_t i = 0u; i < 4u; i++) {
        if (file_exists_on_sd(k_bird[i].name)) {
            mask |= (1u << i);
        }
    }
    uint32_t st = state_load();
    st = (st & ~(0xFu << Z502_AI_ST_BAVAIL_SHIFT)) | (mask << Z502_AI_ST_BAVAIL_SHIFT);
    *ai_state() = st;
}

uint32_t z502_ai_bird_menu_count(void) {
    uint32_t mask = bird_avail_mask();
    uint32_t cnt = 1u;
    for (uint32_t i = 0u; i < 4u; i++) {
        cnt += (mask >> i) & 1u;
    }
    return cnt;
}

const char *z502_ai_bird_menu_option_label(uint32_t ui_idx) {
    uint32_t c = bird_ui_to_canon(ui_idx);
    if (ai_is_zh()) {
        if (c == 1u) return "\xE4\xBC\x98\xE5\x8C\x96 V4";     /* 优化 V4 */
        if (c == 2u) return "\xE4\xBC\x98\xE5\x8C\x96 V3";     /* 优化 V3 */
        if (c == 3u) return "\xE4\xBC\x98\xE5\x8C\x96 V2";     /* 优化 V2 */
        if (c == 4u) return "\xE4\xBC\x98\xE5\x8C\x96 V3 CAL"; /* 优化 V3 CAL */
        return "\xE9\xBB\x98\xE8\xAE\xA4";                     /* 默认 */
    }
    if (c == 1u) return "Optimized V4";
    if (c == 2u) return "Optimized V3";
    if (c == 3u) return "Optimized V2";
    if (c == 4u) return "Optimized V3 CAL";
    return "Stock";
}

const char *z502_ai_bird_menu_short(uint32_t ui_idx) {
    (void)ui_idx;
    uint32_t c = bird_sel();
    if (c == 1u) return "V4";
    if (c == 2u) return "V3";
    if (c == 3u) return "V2";
    if (c == 4u) return "V3C";
    return ai_is_zh() ? "\xE9\xBB\x98\xE8\xAE\xA4" : "Stock";
}

uint32_t z502_ai_bird_menu_get(void) {
    return bird_canon_to_ui(bird_sel());
}

void z502_ai_bird_menu_pick(uint32_t ui_idx) {
    uint32_t v = bird_ui_to_canon(ui_idx);
    z502_persist_set_field_w2(Z502_PERSIST_W2_AI_BIRD_SHIFT, Z502_PERSIST_W2_AI_BIRD_MASK, v);
    mark_dirty(1u << Z502_AI_SLOT_BIRD);
}

void z502_ai_other_menu_open(void) {
    uint32_t mask = 0u;
    for (uint32_t i = 0u; i < 4u; i++) {
        if (file_exists_on_sd(k_opt[i].name)) {
            mask |= (1u << i);
        }
    }
    uint32_t st = state_load();
    st = (st & ~(0xFu << Z502_AI_ST_OAVAIL_SHIFT)) | (mask << Z502_AI_ST_OAVAIL_SHIFT);
    *ai_state() = st;
}

uint32_t z502_ai_other_menu_count(void) {
    uint32_t omask = other_avail_mask();
    uint32_t cnt = 1u;
    for (uint32_t c = 1u; c < Z502_AI_OTHER_COUNT; c++) {
        if (other_canon_avail(c, omask)) cnt++;
    }
    return cnt;
}

const char *z502_ai_other_menu_option_label(uint32_t ui_idx) {
    uint32_t c = other_ui_to_canon(ui_idx);
    if (ai_is_zh()) {
        if (c == 1u) return "\xE5\x85\xA8\xE9\x83\xA8\xE4\xBC\x98\xE5\x8C\x96"; /* 全部优化 */
        if (c == 2u) return "\xE4\xBB\x85\xE5\x8A\xA8\xE7\x89\xA9";             /* 仅动物 */
        if (c == 3u) return "\xE4\xBB\x85\xE9\xA3\x9E\xE6\x9C\xBA";             /* 仅飞机 */
        if (c == 4u) return "\xE4\xBA\xBA\xE7\x89\xA9 + \xE4\xBA\xA4\xE9\x80\x9A\xE5\xB7\xA5\xE5\x85\xB7"; /* 人物 + 交通工具 */
        return "\xE9\xBB\x98\xE8\xAE\xA4";                                      /* 默认 */
    }
    if (c == 1u) return "All optimized";
    if (c == 2u) return "Animal only";
    if (c == 3u) return "Airplane only";
    if (c == 4u) return "People + Vehicle";
    return "Stock";
}

const char *z502_ai_other_menu_short(uint32_t ui_idx) {
    (void)ui_idx;
    uint32_t c = other_sel();
    if (ai_is_zh()) {
        if (c == 1u) return "\xE5\x85\xA8\xE9\x83\xA8";             /* 全部 */
        if (c == 2u) return "\xE5\x8A\xA8\xE7\x89\xA9";             /* 动物 */
        if (c == 3u) return "\xE9\xA3\x9E\xE6\x9C\xBA";             /* 飞机 */
        if (c == 4u) return "\xE4\xBA\xBA+\xE4\xBA\xA4\xE9\x80\x9A"; /* 人+交通 */
        return "\xE9\xBB\x98\xE8\xAE\xA4";                          /* 默认 */
    }
    if (c == 1u) return "All";
    if (c == 2u) return "Animal";
    if (c == 3u) return "Plane";
    if (c == 4u) return "Ppl+Veh";
    return "Stock";
}

uint32_t z502_ai_other_menu_get(void) {
    return other_canon_to_ui(other_sel());
}

void z502_ai_other_menu_pick(uint32_t ui_idx) {
    uint32_t v = other_ui_to_canon(ui_idx);
    z502_persist_set_field_w2(Z502_PERSIST_W2_AI_OTHER_SHIFT, Z502_PERSIST_W2_AI_OTHER_MASK, v);
    mark_dirty(Z502_AI_OTHER_SLOTS);
}
