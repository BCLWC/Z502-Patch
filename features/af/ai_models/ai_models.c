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
#include "z502_gate.h"
#include "z502_menu_kit.h"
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
typedef uint32_t (*ai_dir_open_fn)(const char *path, int32_t *fd);
typedef uint32_t (*ai_dir_next_fn)(int32_t fd, void *entry);
typedef uint32_t (*ai_dir_close_fn)(int32_t fd);

#define AI_HEAP_ALLOC   ((ai_heap_alloc_fn)(uintptr_t)FW_FN_HEAP_ALLOC)
#define AI_HEAP_FREE    ((ai_heap_free_fn)(uintptr_t)FW_FN_HEAP_FREE)
#define AI_FILE_OPEN    ((ai_file_open_fn)(uintptr_t)FW_FN_FILE_OPEN)
#define AI_FILE_READ    ((ai_file_read_fn)(uintptr_t)FW_FN_FILE_READ)
#define AI_FILE_CLOSE   ((ai_file_close_fn)(uintptr_t)FW_FN_FILE_CLOSE)
#define AI_DCACHE_CLEAN ((ai_dcache_clean_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)
#define AI_MTX_TRYLOCK  ((ai_mtx_timedlock_fn)(uintptr_t)FW_FN_OS_MTX_TIMEDLOCK)
#define AI_MTX_UNLOCK   ((ai_mtx_unlock_fn)(uintptr_t)FW_FN_OS_MTX_UNLOCK)
#define AI_SLEEP_MS     ((ai_sleep_fn)(uintptr_t)FW_FN_OS_SLEEP_MS)
#define AI_DIR_OPEN     ((ai_dir_open_fn)(uintptr_t)FW_FN_DIR_OPEN)
#define AI_DIR_NEXT     ((ai_dir_next_fn)(uintptr_t)FW_FN_DIR_NEXT)
#define AI_DIR_CLOSE    ((ai_dir_close_fn)(uintptr_t)FW_FN_DIR_CLOSE)
#define AI_FILE_MODE_RO 0x20u

#define AI_Z8M1_MAGIC      0x314D385Au /* "Z8M1" */
#define AI_Z8M1_VERSION    1u
#define AI_Z8M1_HDR_BYTES  0x40u
#define AI_CMD_HEAD_BYTES  16u
#define AI_MIN_ENTRIES     10u
#define AI_MAX_ENTRIES     32u
#define AI_DIR_ENTRY_BYTES 0x220u
#define AI_DIR_NAME_OFF    0x0Eu
#define AI_DIR_ATTR_OFF    0x20Eu
#define AI_DIR_FOLDER_BIT  0x10u
#define AI_DIR_END         0x80000030u
#define AI_DIR_MAX_ITERS   128u
#define AI_PROBE_BYTES     128u
#define AI_SCAN_BUF_BYTES  (AI_DIR_ENTRY_BYTES + 64u)
#define AI_BIRD_NAME_MAX   64u
#define AI_MENU_FLAG_MAGIC 0xB17D5C00u
#define AI_MENU_FLAG_MASK  0xFFFFFC00u
#define AI_SCAN_DONE_BIRD  0x1u
#define AI_SCAN_DONE_OTHER 0x2u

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

typedef struct {
    ai_variant_t v;
    const char *label;
    const char *short_label;
} ai_bird_known_t;

/* Bird registry id 1..8, ordered by preference. The SD scan enables only the
 * builds actually present and header-verified on the card; Word4 stores the id. */
static const ai_bird_known_t k_bird_known[Z502_AI_BIRD_KNOWN_COUNT] = {
    { { "PCNNP744_V4.BIN",      4u, 0xB141D808u }, "V4",     "V4"     },
    { { "PCNNP744_V5_1.BIN",    6u, 0x73091AFEu }, "V5.1",   "V5.1"   },
    { { "PCNNP744_V3_CAL.BIN",  3u, 0xEBFCC41Eu }, "V3 CAL", "V3C"    },
    { { "PCNNP744_V2.BIN",      2u, 0x4BAEC45Au }, "V2",     "V2"     },
    { { "PCNNP744_V3.BIN",      3u, 0x1EDAC0E6u }, "V3",     "V3"     },
    { { "PCNNP744_V5_384.BIN",  5u, 0x4E8F4BCEu }, "V5-384", "V5-384" },
    { { "PCNNP744_RADAR1.BIN",  6u, 0x8C00D73Fu }, "RADAR1", "RADAR1" },
    { { "PCNNP744_TRUNK1.BIN",  8u, 0x3BDC278Fu }, "TRUNK1", "TRUNK1" },
};

/* Legacy Word2 bird codes (1=V4, 2=V3, 3=V2, 4=V3_CAL) -> registry ids */
static const uint8_t k_bird_legacy_map[4] = { 1u, 5u, 4u, 3u };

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

static void state_store(uint32_t st) {
    if (((st >> Z502_AI_ST_SYNC_SHIFT) & Z502_AI_ALL_SLOTS) == Z502_AI_ALL_SLOTS) {
        st &= ~Z502_AI_ST_FRESH_BIT;
    }
    *ai_state() = st;
}

static uint32_t state_load(void) {
    uint32_t st = *ai_state();
    if ((st & Z502_AI_ST_MAGIC_MASK) != Z502_AI_ST_MAGIC) {
        st = Z502_AI_ST_MAGIC | Z502_AI_ST_FRESH_BIT;
        state_store(st);
    }
    return st;
}

static uint32_t bird_sel(void) {
    uint32_t id = z502_persist_get_field_w4(
        Z502_PERSIST_W4_AI_BIRD_ID_SHIFT, Z502_PERSIST_W4_AI_BIRD_ID_MASK, 0u);
    if (id >= 1u && id <= Z502_AI_BIRD_KNOWN_COUNT) {
        return id;
    }
    uint32_t legacy = z502_persist_get_field_w2(
        Z502_PERSIST_W2_AI_BIRD_SHIFT, Z502_PERSIST_W2_AI_BIRD_MASK, 0u);
    if (legacy >= 1u && legacy <= 4u) {
        uint32_t mapped = k_bird_legacy_map[legacy - 1u];
        z502_persist_set_field_w4(
            Z502_PERSIST_W4_AI_BIRD_ID_SHIFT, Z502_PERSIST_W4_AI_BIRD_ID_MASK, mapped);
        z502_persist_set_field_w2(
            Z502_PERSIST_W2_AI_BIRD_SHIFT, Z502_PERSIST_W2_AI_BIRD_MASK, 0u);
        uint32_t st = state_load();
        st &= ~(1u << Z502_AI_ST_SYNC_SHIFT);
        state_store(st);
        return mapped;
    }
    return 0u;
}

static void bird_clear_sel(void) {
    z502_persist_set_field_w4(
        Z502_PERSIST_W4_AI_BIRD_ID_SHIFT, Z502_PERSIST_W4_AI_BIRD_ID_MASK, 0u);
    z502_persist_set_field_w2(
        Z502_PERSIST_W2_AI_BIRD_SHIFT, Z502_PERSIST_W2_AI_BIRD_MASK, 0u);
}

static uint32_t other_sel(void) {
    uint32_t v = z502_persist_get_field_w2(Z502_PERSIST_W2_AI_OTHER_SHIFT, Z502_PERSIST_W2_AI_OTHER_MASK, 0u);
    return (v < Z502_AI_OTHER_COUNT) ? v : 0u;
}

/* Desired variant for a slot, NULL = stock ROM */
static const ai_variant_t *want_variant(uint32_t slot) {
    if (slot == Z502_AI_SLOT_BIRD) {
        uint32_t b = bird_sel();
        return b ? &k_bird_known[b - 1u].v : (const ai_variant_t *)0;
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

/** 单次非阻塞尝试获取 IPU 互斥锁，供回滚恢复原厂路径使用，不阻塞 CaptureService。 */
static int ipu_trylock(void) {
    volatile uint32_t *h = (volatile uint32_t *)(uintptr_t)FW_IPU_MTX_SVC_VA;
    if (*h == 0u) {
        return 0;
    }
    return (AI_MTX_TRYLOCK(h, 0) != 0u) ? 1 : 0;
}

static void ipu_unlock(void) {
    AI_MTX_UNLOCK((volatile uint32_t *)(uintptr_t)FW_IPU_MTX_SVC_VA);
}

static void rom_to_slot(const ai_spec_t *sp, uint64_t slot_va) {
    copy_bytes(slot_va + sp->hoff, (const volatile uint8_t *)(uintptr_t)(sp->stock_va + sp->hoff), sp->plen);
    AI_DCACHE_CLEAN(slot_va + sp->hoff, sp->plen);
}

/** 回滚/切回标准时使用单次非阻塞加锁恢复原厂 ROM，避免 BUSY 阻塞 CaptureService。 */
static int restore_stock(const ai_spec_t *sp, uint64_t slot_va) {
    if (!ipu_trylock()) {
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

static int sync_slot(uint32_t slot, int skip_cur_crc) {
    const ai_spec_t *sp = &k_spec[slot];
    const ai_variant_t *v = want_variant(slot);
    uint64_t slot_va = 0ull;
    int rc = resolve_slot(sp, &slot_va);
    if (rc != Z502_AI_OK) {
        return rc;
    }
    if (skip_cur_crc) {
        return v ? apply_file(sp, v, slot_va) : Z502_AI_OK;
    }
    uint32_t cur = crc_update(0u, (const volatile uint8_t *)(uintptr_t)(slot_va + sp->hoff), sp->plen);
    if (cur == (v ? v->crc : sp->stock_crc)) {
        return Z502_AI_OK;                     /* already in the requested state */
    }
    return v ? apply_file(sp, v, slot_va) : restore_stock(sp, slot_va);
}

/* ------------------------------------------------------------- tick/menu */

void z502_ai_models_tick(void) {
    if (z502_gate_state()->ticks < Z502_AI_BOOT_GRACE_TICKS) {
        return;
    }
    uint32_t st = state_load();
    uint32_t synced = (st >> Z502_AI_ST_SYNC_SHIFT) & Z502_AI_ALL_SLOTS;

    if (mem32(FW_IPU_LOAD_CNT_VA) < FW_IPU_MIN_LOAD_COUNT) {
        if (synced) {
            state_store(st & ~(Z502_AI_ALL_SLOTS << Z502_AI_ST_SYNC_SHIFT));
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
    uint32_t slot_live = (live >> slot) & 1u;
    uint32_t fresh = (st & Z502_AI_ST_FRESH_BIT) != 0u ? 1u : 0u;
    const ai_variant_t *want = want_variant(slot);
    /* Fast boot path: Nikon's IPU loader just populated DRAM from stock ROM.
     * If this slot wants Stock (want == NULL) and wasn't dirtied by a live
     * menu switch or rollback, mark synced immediately instead of CRC-scanning! */
    if (want == NULL && slot_live == 0u) {
        st |= (1u << slot) << Z502_AI_ST_SYNC_SHIFT;
        state_store(st);
        return;
    }
    int is_rollback = (want == NULL) ? 1 : 0;
    int rc = sync_slot(slot, fresh && slot_live == 0u);
    st = state_load();
    uint32_t retry = (st >> Z502_AI_ST_RETRY_SHIFT) & Z502_AI_ST_RETRY_MASK;

    if (rc == Z502_AI_OK) {
        st &= ~(Z502_AI_ST_RETRY_MASK << Z502_AI_ST_RETRY_SHIFT);
        st |= (1u << slot) << Z502_AI_ST_SYNC_SHIFT;
        st &= ~((1u << slot) << Z502_AI_ST_LIVE_SHIFT);
        st &= ~(Z502_AI_ST_ERR_MASK << Z502_AI_ST_ERR_SHIFT);
        state_store(st);
        return;
    }

    if (is_rollback) {
        /* 回滚/切回标准阶段：BUSY 保持 sync=0 且 live=1，下拍非阻塞继续尝试；
         * 池范围/描述符/槽头等不可恢复结构错误则标为已同步并终止重试，避免死循环。 */
        st &= ~(Z502_AI_ST_RETRY_MASK << Z502_AI_ST_RETRY_SHIFT);
        st = (st & ~(Z502_AI_ST_ERR_MASK << Z502_AI_ST_ERR_SHIFT)) |
             (((uint32_t)rc & Z502_AI_ST_ERR_MASK) << Z502_AI_ST_ERR_SHIFT);
        if (rc != Z502_AI_ERR_BUSY) {
            st |= (1u << slot) << Z502_AI_ST_SYNC_SHIFT;
            st &= ~((1u << slot) << Z502_AI_ST_LIVE_SHIFT);
        }
        state_store(st);
        return;
    }

    if (rc == Z502_AI_ERR_BUSY && retry < Z502_AI_MAX_BUSY_RETRY) {
        st = (st & ~(Z502_AI_ST_RETRY_MASK << Z502_AI_ST_RETRY_SHIFT)) |
             ((retry + 1u) << Z502_AI_ST_RETRY_SHIFT);
        state_store(st);
        return;                                /* try again next tick */
    }
    st &= ~(Z502_AI_ST_RETRY_MASK << Z502_AI_ST_RETRY_SHIFT);
    st = (st & ~(Z502_AI_ST_ERR_MASK << Z502_AI_ST_ERR_SHIFT)) |
         (((uint32_t)rc & Z502_AI_ST_ERR_MASK) << Z502_AI_ST_ERR_SHIFT);
    if (slot == Z502_AI_SLOT_BIRD) {
        /* 鸟类自定义模型同步失败：清零选择并进入回滚待恢复状态（sync=0, live=1） */
        bird_clear_sel();
        st &= ~(1u << Z502_AI_ST_SYNC_SHIFT);
        st |= (1u << Z502_AI_ST_LIVE_SHIFT);
        st &= ~Z502_AI_ST_FRESH_BIT;
    } else {
        /* 其他对象自定义模型同步失败（含开机自动同步与菜单切换）：
         * 清零 Word2 并令全部 OTHER_SLOTS 进入回滚待恢复状态，确保已写入槽位恢复回原厂 ROM。 */
        z502_persist_set_field_w2(Z502_PERSIST_W2_AI_OTHER_SHIFT, Z502_PERSIST_W2_AI_OTHER_MASK, 0u);
        st &= ~(Z502_AI_OTHER_SLOTS << Z502_AI_ST_SYNC_SHIFT);
        st |= (Z502_AI_OTHER_SLOTS << Z502_AI_ST_LIVE_SHIFT);
        st &= ~Z502_AI_ST_FRESH_BIT;
    }
    state_store(st);
}

static void mark_dirty(uint32_t mask) {
    uint32_t st = state_load();
    st &= ~(mask << Z502_AI_ST_SYNC_SHIFT);
    st |= mask << Z502_AI_ST_LIVE_SHIFT;
    st &= ~(Z502_AI_ST_RETRY_MASK << Z502_AI_ST_RETRY_SHIFT);
    st &= ~Z502_AI_ST_FRESH_BIT;
    state_store(st);
}

/* ---- Dynamic SD discovery (Bird: scan dirs + header-verify registered builds) ---- */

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

static uint32_t ascii_lower(uint32_t c) {
    return (c >= 'A' && c <= 'Z') ? (c + 32u) : c;
}

static int name_eq_nocase(const char *a, const char *b) {
    while (*a && *b) {
        if (ascii_lower((uint8_t)*a) != ascii_lower((uint8_t)*b)) {
            return 0;
        }
        a++;
        b++;
    }
    return *a == '\0' && *b == '\0';
}

static int forbidden_name_char(uint32_t c) {
    return c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' ||
           c == '"' || c == '<' || c == '>' || c == '|';
}

/* Registry names are all longer than 13 chars, so exFAT emits wide LFN entries. */
static int parse_dir_entry_name(const uint8_t *entry, char out_name[AI_BIRD_NAME_MAX]) {
    uint32_t i;
    if (entry[AI_DIR_NAME_OFF] == 0u && entry[AI_DIR_NAME_OFF + 1u] == 0u) {
        return 0;
    }
    for (i = 0u; i < AI_BIRD_NAME_MAX; i++) {
        uint32_t c = (uint32_t)entry[AI_DIR_NAME_OFF + 2u * i] |
                     ((uint32_t)entry[AI_DIR_NAME_OFF + 2u * i + 1u] << 8u);
        if (c == 0u) {
            out_name[i] = '\0';
            return (i != 0u && out_name[0] != '.');
        }
        if (c < 32u || c > 126u || forbidden_name_char(c) || i == AI_BIRD_NAME_MAX - 1u) {
            return 0;
        }
        out_name[i] = (char)c;
    }
    return 0;
}

static int bird_registry_index(const char *name) {
    for (uint32_t i = 0u; i < Z502_AI_BIRD_KNOWN_COUNT; i++) {
        if (name_eq_nocase(k_bird_known[i].v.name, name)) {
            return (int)i;
        }
    }
    return -1;
}

/* Lightweight header check for menu discovery: Z8M1 header + 16-byte cmd prefix. */
static int probe_bird_header(const ai_spec_t *sp, const ai_variant_t *v, uint8_t *buf) {
    const volatile uint8_t *rom_pay =
        (const volatile uint8_t *)(uintptr_t)(sp->stock_va + sp->hoff);
    uint32_t got = 0u;
    int fd = open_model(v->name);
    if (fd < 0) {
        return 0;
    }
    z502_zero_vol((volatile unsigned char *)buf, AI_PROBE_BYTES);
    z502_mem_dcache_civac(buf, AI_PROBE_BYTES);
    int rr = AI_FILE_READ(fd, buf, AI_Z8M1_HDR_BYTES + AI_CMD_HEAD_BYTES, &got);
    z502_mem_dcache_civac(buf, AI_PROBE_BYTES);
    (void)AI_FILE_CLOSE(fd);
    if (rr < 0 || got < AI_Z8M1_HDR_BYTES + AI_CMD_HEAD_BYTES) {
        return 0;
    }
    if (check_file_hdr(buf, got, sp, v) != AI_Z8M1_HDR_BYTES) {
        return 0;
    }
    for (uint32_t i = 0u; i < AI_CMD_HEAD_BYTES; i++) {
        if (buf[AI_Z8M1_HDR_BYTES + i] != rom_pay[i]) {
            return 0;
        }
    }
    return 1;
}

static void scan_bird_fd(int32_t fd, uint32_t *mask,
                         uint8_t *entry_buf, const ai_spec_t *sp) {
    for (uint32_t iter = 0u; iter < AI_DIR_MAX_ITERS; iter++) {
        char cand[AI_BIRD_NAME_MAX];
        z502_zero_vol((volatile unsigned char *)entry_buf, AI_DIR_ENTRY_BYTES);
        z502_mem_dcache_civac(entry_buf, AI_DIR_ENTRY_BYTES);
        uint32_t status = AI_DIR_NEXT(fd, entry_buf);
        z502_mem_dcache_civac(entry_buf, AI_DIR_ENTRY_BYTES);
        if (status == AI_DIR_END || status != 0u) {
            break;
        }
        if ((entry_buf[AI_DIR_ATTR_OFF] & AI_DIR_FOLDER_BIT) != 0u) {
            continue;
        }
        if (!parse_dir_entry_name(entry_buf, cand)) {
            continue;
        }
        int idx = bird_registry_index(cand);
        if (idx < 0 || ((*mask >> (uint32_t)idx) & 1u) != 0u) {
            continue;
        }
        if (probe_bird_header(sp, &k_bird_known[idx].v, entry_buf)) {
            *mask |= (1u << (uint32_t)idx);
        }
    }
}

/* ---- Inventory / mapping ---- */

static uint32_t bird_avail_mask(void) {
    return (state_load() >> Z502_AI_ST_BAVAIL_SHIFT) & Z502_AI_ST_BAVAIL_MASK;
}

static uint32_t ai_menu_flags(void) {
    uint32_t v = z502_menu_state()->reserved[1];
    return ((v & AI_MENU_FLAG_MASK) == AI_MENU_FLAG_MAGIC) ? (v & ~AI_MENU_FLAG_MASK) : 0u;
}

static void ai_menu_flag_set(uint32_t bit) {
    uint32_t f = ai_menu_flags() | bit;
    z502_menu_state()->reserved[1] = AI_MENU_FLAG_MAGIC | f;
}

static uint32_t ai_scan_done(uint32_t bit) {
    return (ai_menu_flags() & bit) != 0u;
}

static uint32_t other_avail_mask(void) {
    return (state_load() >> Z502_AI_ST_OAVAIL_SHIFT) & Z502_AI_ST_OAVAIL_MASK;
}

/* Map UI row index (0=Stock, 1..N=available registry builds) <-> registry id 1..8 */
static uint32_t bird_ui_to_id(uint32_t ui_idx) {
    if (ui_idx == 0u) return 0u;
    uint32_t mask = bird_avail_mask();
    if (mask == 0u) {
        if (!ai_scan_done(AI_SCAN_DONE_BIRD)) {
            return (ui_idx <= Z502_AI_BIRD_KNOWN_COUNT) ? ui_idx : 0u;
        }
        return 0u;
    }
    uint32_t pos = 0u;
    for (uint32_t i = 0u; i < Z502_AI_BIRD_KNOWN_COUNT; i++) {
        if ((mask >> i) & 1u) {
            pos++;
            if (pos == ui_idx) return i + 1u;
        }
    }
    return 0u;
}

static uint32_t bird_id_to_ui(uint32_t id) {
    if (id == 0u || id > Z502_AI_BIRD_KNOWN_COUNT) return 0u;
    uint32_t mask = bird_avail_mask();
    if (mask == 0u) {
        return ai_scan_done(AI_SCAN_DONE_BIRD) ? 0u : id;
    }
    uint32_t pos = 0u;
    for (uint32_t i = 0u; i < Z502_AI_BIRD_KNOWN_COUNT; i++) {
        if ((mask >> i) & 1u) {
            pos++;
            if (i + 1u == id) return pos;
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
    if (omask == 0u) {
        if (!ai_scan_done(AI_SCAN_DONE_OTHER)) {
            return (ui_idx < Z502_AI_OTHER_COUNT) ? ui_idx : 0u;
        }
        return 0u;
    }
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
    if (omask == 0u) {
        return ai_scan_done(AI_SCAN_DONE_OTHER) ? 0u : canon;
    }
    uint32_t pos = 0u;
    for (uint32_t c = 1u; c < Z502_AI_OTHER_COUNT; c++) {
        if (other_canon_avail(c, omask)) {
            pos++;
            if (c == canon) return pos;
        }
    }
    return 0u;
}

static void bird_scan_store(void) {
    uint32_t mask = 0u;
    unsigned long raw = 0ul;
    uint8_t *buf = (uint8_t *)0;
    const ai_spec_t *sp = &k_spec[Z502_AI_SLOT_BIRD];

    for (uint32_t d = 0u; d < 2u; d++) {
        int32_t fd = -1;
        const char *dir_path = d ? k_dir_root : k_dir_models;
        if (AI_DIR_OPEN(dir_path, &fd) != 0u || fd < 0) {
            continue;
        }
        if (raw == 0ul) {
            raw = AI_HEAP_ALLOC(AI_SCAN_BUF_BYTES, FW_HEAP_POOL_DEFAULT);
            if (raw == 0ul) {
                raw = AI_HEAP_ALLOC(AI_SCAN_BUF_BYTES, 1u);
            }
            if (raw == 0ul) {
                (void)AI_DIR_CLOSE(fd);
                break;
            }
            buf = (uint8_t *)((raw + 63ul) & ~63ul);
        }
        scan_bird_fd(fd, &mask, buf, sp);
        (void)AI_DIR_CLOSE(fd);
    }
    if (raw != 0ul) {
        AI_HEAP_FREE((void *)raw);
    }
    uint32_t st = state_load();
    st = (st & ~(Z502_AI_ST_BAVAIL_MASK << Z502_AI_ST_BAVAIL_SHIFT)) |
         (mask << Z502_AI_ST_BAVAIL_SHIFT);
    state_store(st);
    ai_menu_flag_set(AI_SCAN_DONE_BIRD);
}

void z502_ai_bird_menu_open(void) {
    bird_scan_store();
}

uint32_t z502_ai_bird_menu_count(void) {
    uint32_t mask = bird_avail_mask();
    if (mask == 0u && !ai_scan_done(AI_SCAN_DONE_BIRD) && bird_sel() != 0u) {
        return Z502_AI_BIRD_OPTIONS_MAX;
    }
    uint32_t cnt = 1u;
    for (uint32_t i = 0u; i < Z502_AI_BIRD_KNOWN_COUNT; i++) {
        cnt += (mask >> i) & 1u;
    }
    return cnt;
}

const char *z502_ai_bird_menu_option_label(uint32_t ui_idx) {
    uint32_t id = bird_ui_to_id(ui_idx);
    if (id >= 1u && id <= Z502_AI_BIRD_KNOWN_COUNT) {
        return k_bird_known[id - 1u].label;
    }
    return ai_is_zh() ? "\xE6\xA0\x87\xE5\x87\x86" : "Normal"; /* 标准 */
}

const char *z502_ai_bird_menu_short(uint32_t ui_idx) {
    uint32_t id = bird_ui_to_id(ui_idx);
    if (id >= 1u && id <= Z502_AI_BIRD_KNOWN_COUNT) {
        return k_bird_known[id - 1u].short_label;
    }
    return ai_is_zh() ? "\xE6\xA0\x87\xE5\x87\x86" : "Normal"; /* 标准 */
}

uint32_t z502_ai_bird_menu_get(void) {
    uint32_t id = bird_sel();
    uint32_t mask = bird_avail_mask();
    if (mask == 0u) {
        return ai_scan_done(AI_SCAN_DONE_BIRD) ? 0u : id;
    }
    return bird_id_to_ui(id);
}

void z502_ai_bird_menu_pick(uint32_t ui_idx) {
    uint32_t id = bird_ui_to_id(ui_idx);
    z502_persist_set_field_w4(
        Z502_PERSIST_W4_AI_BIRD_ID_SHIFT, Z502_PERSIST_W4_AI_BIRD_ID_MASK, id);
    z502_persist_set_field_w2(
        Z502_PERSIST_W2_AI_BIRD_SHIFT, Z502_PERSIST_W2_AI_BIRD_MASK, 0u);
    mark_dirty(1u << Z502_AI_SLOT_BIRD);
}

static void other_scan_store(void) {
    uint32_t mask = 0u;
    for (uint32_t i = 0u; i < 4u; i++) {
        if (file_exists_on_sd(k_opt[i].name)) {
            mask |= (1u << i);
        }
    }
    uint32_t st = state_load();
    st = (st & ~(Z502_AI_ST_OAVAIL_MASK << Z502_AI_ST_OAVAIL_SHIFT)) |
         (mask << Z502_AI_ST_OAVAIL_SHIFT);
    state_store(st);
    ai_menu_flag_set(AI_SCAN_DONE_OTHER);
    uint32_t sel = other_sel();
    if (sel != 0u && !other_canon_avail(sel, mask)) {
        z502_persist_set_field_w2(
            Z502_PERSIST_W2_AI_OTHER_SHIFT, Z502_PERSIST_W2_AI_OTHER_MASK, 0u);
        mark_dirty(Z502_AI_OTHER_SLOTS);
    }
}

void z502_ai_other_menu_open(void) {
    other_scan_store();
}

uint32_t z502_ai_other_menu_count(void) {
    uint32_t omask = other_avail_mask();
    if (omask == 0u && !ai_scan_done(AI_SCAN_DONE_OTHER) && other_sel() != 0u) {
        return Z502_AI_OTHER_COUNT;
    }
    uint32_t cnt = 1u;
    for (uint32_t c = 1u; c < Z502_AI_OTHER_COUNT; c++) {
        if (other_canon_avail(c, omask)) cnt++;
    }
    return cnt;
}

const char *z502_ai_other_menu_option_label(uint32_t ui_idx) {
    uint32_t c = other_ui_to_canon(ui_idx);
    if (ai_is_zh()) {
        if (c == 1u) return "\xE5\x85\xA8\xE9\x83\xA8";             /* 全部 */
        if (c == 2u) return "\xE5\x8A\xA8\xE7\x89\xA9";             /* 动物 */
        if (c == 3u) return "\xE9\xA3\x9E\xE6\x9C\xBA";             /* 飞机 */
        if (c == 4u) return "\xE4\xBA\xBA\xE7\x89\xA9+\xE4\xBA\xA4\xE9\x80\x9A\xE5\xB7\xA5\xE5\x85\xB7"; /* 人物+交通工具 */
        return "\xE6\xA0\x87\xE5\x87\x86";                          /* 标准 */
    }
    if (c == 1u) return "All";
    if (c == 2u) return "Animal";
    if (c == 3u) return "Airplanes";
    if (c == 4u) return "People+Vehicle";
    return "Normal";
}

const char *z502_ai_other_menu_short(uint32_t ui_idx) {
    uint32_t c = other_ui_to_canon(ui_idx);
    if (ai_is_zh()) {
        if (c == 1u) return "\xE5\x85\xA8\xE9\x83\xA8";             /* 全部 */
        if (c == 2u) return "\xE5\x8A\xA8\xE7\x89\xA9";             /* 动物 */
        if (c == 3u) return "\xE9\xA3\x9E\xE6\x9C\xBA";             /* 飞机 */
        if (c == 4u) return "\xE4\xBA\xBA+CAR"; /* 人+CAR: 车 missing from stock ZH_CN font */
        return "\xE6\xA0\x87\xE5\x87\x86";                          /* 标准 */
    }
    if (c == 1u) return "All";
    if (c == 2u) return "Animal";
    if (c == 3u) return "Plane";
    if (c == 4u) return "Ppl+Veh";
    return "Normal";
}

uint32_t z502_ai_other_menu_get(void) {
    return other_canon_to_ui(other_sel());
}

void z502_ai_other_menu_pick(uint32_t ui_idx) {
    uint32_t v = other_ui_to_canon(ui_idx);
    z502_persist_set_field_w2(Z502_PERSIST_W2_AI_OTHER_SHIFT, Z502_PERSIST_W2_AI_OTHER_MASK, v);
    mark_dirty(Z502_AI_OTHER_SLOTS);
}
