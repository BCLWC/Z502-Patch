/* z502-patch — Nikon Zf Silver-Halide Still-JPEG Film Grain (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 implementation (zero .data, zero .bss,
 * zero floating-point, zero NEON/SIMD, zero external assets on SD card):
 *   - Hooks 5 verified still-JPEG BL callsites to HW_JPEG_ENCODE (0x40E4B7B8):
 *       0x40E79E58 (Job 1 Main), 0x40E7AA68 (Job 3 MPF preview),
 *       0x40E7B0EC (Job 4 Medium), 0x40E7B380 (Job 5 Small),
 *       0x40E7E1EC (Job 7 Alt Main).
 *     Job 2 (0x40E7A7E8, NEF preview) & Job 6 (0x40E7B570, 160x120 thumb)
 *     remain untouched -> .NEF RAW files stay 100% pristine.
 *   - Synthesizes clean-room procedural 83x83 silver-halide noise maps via
 *     pure-integer SplitMix32 + Irwin-Hall n=4 Gaussian approximation.
 *   - Pre-bakes a seamless 512x256 twisted-torus (twist_dx=192) int8 grain
 *     tile per (intensity, size) preset using exact Zf 3x3 binomial, 5x5
 *     Nikon Gaussian, and 9x9 two-stage 5x5->5x5 toroidal blur.
 *   - Applies Zf luminance-weighted grain strictly in-place on 8-bit NV16
 *     luma (Y) with knees [32, 223] (pure black Y=0 and pure white Y=255
 *     strictly invariant; Cb/Cr chroma never touched), with per-shot random
 *     torus origin shift, 64-point anti-double-grain hash cache, and chunked
 *     <= 512 KiB D-cache clean+invalidate (0x40D306F0) / clean (0x40D305E0).
 */
#include <stddef.h>
#include "film_grain.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void    *(*fg_heap_alloc_fn)(uint32_t bytes, uint32_t pool);
typedef void    *(*fg_pa_to_va_fn)(uint64_t pa);
typedef uint64_t (*fg_dcache_fn)(const void *va, uint32_t len);
typedef void     (*fg_sleep_ms_fn)(uint32_t ms);
typedef uint64_t (*fg_hw_jpeg_encode_fn)(uint32_t engine_id, void *params);

#define FG_HEAP_ALLOC      ((fg_heap_alloc_fn)(uintptr_t)FW_FN_HEAP_ALLOC)
#define FG_PA_TO_VA        ((fg_pa_to_va_fn)(uintptr_t)FW_FN_PA_TO_VA)
#define FG_DCACHE_CIVAC    ((fg_dcache_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)   /* 0x40D306F0 */
#define FG_DCACHE_CVAC     ((fg_dcache_fn)(uintptr_t)FW_FN_DCACHE_CVAC)    /* 0x40D305E0 */
#define FG_OS_SLEEP_MS     ((fg_sleep_ms_fn)(uintptr_t)FW_FN_OS_SLEEP_MS)
#define FG_HW_JPEG_ENCODE  ((fg_hw_jpeg_encode_fn)(uintptr_t)FW_FN_HW_JPEG_ENCODE)

#define FG_TILE_PERIOD      5u
#define FG_TILE_STEP        23u
#define FG_IDX_PERIOD       415u          /* 5 * 83 */
#define FG_DCACHE_CHUNK_MAX 0x80000u      /* 512 KiB < 0x88000 stock threshold */
#define FG_MIN_WIDTH        320u
#define FG_MIN_HEIGHT       240u
#define FG_MAX_WIDTH        6000u
#define FG_MAX_HEIGHT       4200u
#define FG_FULL_RES_MIN_W   2400u         /* >= 2400px uses full-res Zf LUT */
#define FG_MAX_Y_SPAN       (32u * 1024u * 1024u)

/* Nikon Zf full-res still LUT (weights Q4, blur kernels {3, 5, 9}) */
static const uint8_t k_full_weights_q4[6] = { 2u, 3u, 7u, 11u, 16u, 16u };
static const uint8_t k_full_blur_sizes[3] = { 3u, 5u, 9u };

/* Reduced-res preview LUT (MPF 1620x1080 embedded preview inside .JPG) */
static const uint8_t k_red_blur_sizes[3] = { 3u, 5u, 5u };
static const uint8_t k_red_weights_q4[3][6] = {
    { 2u, 2u, 4u,  6u,  9u, 12u }, /* Small  (3x3) */
    { 2u, 3u, 6u,  9u, 13u, 16u }, /* Medium (5x5) */
    { 3u, 4u, 7u, 11u, 15u, 16u }, /* Large  (5x5, Level 6 uses map1) */
};

static inline void fg_dmb(void) {
#if defined(__aarch64__)
    __asm__ volatile("dmb ish" ::: "memory");
#else
    __asm__ volatile("" ::: "memory");
#endif
}

static inline uint64_t fg_read_cntpct(void) {
    uint64_t v = 0ull;
#if defined(__aarch64__)
    __asm__ volatile("mrs %0, cntpct_el0" : "=r"(v));
#endif
    return v;
}

static inline int32_t asr_s32(int32_t v, uint32_t shift) {
    uint32_t u = (uint32_t)v;
    uint32_t sign = (v < 0) ? (~0u << (32u - shift)) : 0u;
    return (int32_t)((u >> shift) | sign);
}

static inline int32_t round_sym_s32(int32_t v, uint32_t shift) {
    int32_t half = (int32_t)(1u << (shift - 1u));
    int32_t adj = (v < 0) ? -1 : 0;
    return asr_s32(v + half + adj, shift);
}

static inline int16_t clamp_s16(int32_t v) {
    if (v < -32768) return (int16_t)-32768;
    if (v > 32767) return (int16_t)32767;
    return (int16_t)v;
}

static inline uint32_t xorshift32_step(uint32_t s) {
    s ^= s << 13;
    s ^= s >> 17;
    s ^= s << 5;
    return s;
}

static uint32_t fold_seed(uint64_t seed) {
    uint64_t x = seed ^ 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    x ^= (x >> 31);
    uint32_t s = (uint32_t)(x ^ (x >> 32));
    return s ? s : 0x12345678u;
}

static uint16_t read_le16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t read_le32(const uint8_t *p) {
    return (uint32_t)p[0] |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static uint64_t read_le64(const uint8_t *p) {
    return (uint64_t)read_le32(p) | ((uint64_t)read_le32(p + 4u) << 32);
}

static void zero_bytes(void *dst, uint32_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (uint32_t i = 0u; i < n; ++i) {
        p[i] = 0u;
    }
}

/* ---- Persistence (Word4 = item 0x0F4B @ 0x0A03E6A3D4) ---- */

static uint32_t load_intensity(void) {
    uint32_t v = z502_persist_get_field_w4(
        Z502_PERSIST_W4_GRAIN_INT_SHIFT,
        Z502_PERSIST_W4_GRAIN_INT_MASK,
        Z502_FILM_GRAIN_INT_OFF);
    return (v <= Z502_FILM_GRAIN_INT_MAX) ? v : Z502_FILM_GRAIN_INT_OFF;
}

static uint32_t load_size_idx(void) {
    /* Encoded in Word4 bits 3..4: 0=default(Medium), 1=Small, 2=Medium, 3=Large */
    uint32_t raw = z502_persist_get_field_w4(
        Z502_PERSIST_W4_GRAIN_SIZE_SHIFT,
        Z502_PERSIST_W4_GRAIN_SIZE_MASK,
        0u);
    if (raw == 0u) {
        return Z502_FILM_GRAIN_SIZE_MEDIUM;
    }
    uint32_t idx = raw - 1u;
    return (idx < Z502_FILM_GRAIN_SIZE_COUNT) ? idx : Z502_FILM_GRAIN_SIZE_MEDIUM;
}

/* ---- Validated DRAM range & D-cache helpers (verified 0x41151170..0x4115159C) ---- */

static int dram_dma_ok(uint64_t addr, uint64_t span) {
    if (span == 0ull) return 0;
    /* Z50II C1.03 DMA/uncached DRAM [0x0840000000..0x0A00000000) and RAM [0x0A00000000..0x0A40000000) */
    if (addr >= 0x0840000000ULL && addr < 0x0A40000000ULL && span <= (0x0A40000000ULL - addr)) {
        return 1;
    }
    return 0;
}

static int dram_cpu_ok(uint64_t addr, uint64_t span) {
    if (span == 0ull) return 0;
    /* WB-cached CPU alias (+0x0400000000 from 0x41151468): [0x0C40000000..0x0E40000000) */
    if (addr >= 0x0C40000000ULL && addr < 0x0E40000000ULL && span <= (0x0E40000000ULL - addr)) {
        return 1;
    }
    return dram_dma_ok(addr, span);
}

static void dcache_range_op(fg_dcache_fn fn, uint64_t va, uint64_t span) {
    uint64_t start = va & ~63ULL;
    uint64_t end = (va + span + 63ULL) & ~63ULL;
    uint64_t rem = end - start;
    uint64_t cur = start;
    while (rem > 0ull) {
        uint32_t chunk = (rem > (uint64_t)FG_DCACHE_CHUNK_MAX)
                             ? FG_DCACHE_CHUNK_MAX
                             : (uint32_t)rem;
        (void)fn((const void *)(uintptr_t)cur, chunk);
        cur += (uint64_t)chunk;
        rem -= (uint64_t)chunk;
    }
}

/* ---- Anchor & lazy context allocation (0 B heap while Off) ---- */

static inline volatile z502_film_grain_anchor_t *fg_anchor_ptr(void) {
    uint64_t raw = *(const volatile uint64_t *)(uintptr_t)(
        FW_STYLE_WORDS_VA + (uint64_t)FW_FILM_GRAIN_ANCHOR_SLOT * 24ull + 8ull);
    if (raw == 0ull) {
        return NULL;
    }
    return (volatile z502_film_grain_anchor_t *)(uintptr_t)((raw + 7ull) & ~7ull);
}

static int fg_try_lock(volatile z502_film_grain_anchor_t *anc) {
    /* Bounded sleep-retry trylock (never busy-spins; safe under RTOS preemption). */
    for (uint32_t tries = 0u; tries < 200u; ++tries) {
        if (__atomic_exchange_n(&anc->busy, 1u, __ATOMIC_ACQUIRE) == 0u) {
            return 1;
        }
        FG_OS_SLEEP_MS(1u);
    }
    return 0;
}

static void fg_unlock(volatile z502_film_grain_anchor_t *anc) {
    __atomic_store_n(&anc->busy, 0u, __ATOMIC_RELEASE);
}

/* Clean-room procedural silver-halide map synthesis (SplitMix32 + Irwin-Hall n=4). */
static void synth_grain_map(int16_t *dst, uint32_t seed, int32_t mul, uint32_t shift) {
    uint32_t st = seed;
    int32_t half = (int32_t)(1u << (shift - 1u));
    int32_t sum = 0;

    for (uint32_t i = 0u; i < Z502_FG_MAP_ELEMENTS; ++i) {
        st += 0x9E3779B9u;
        uint32_t z = st;
        z = (z ^ (z >> 16)) * 0x85EBCA6Bu;
        z = (z ^ (z >> 13)) * 0xC2B2AE35u;
        z ^= (z >> 16);

        int32_t g = (int32_t)((z & 0xFFu) + ((z >> 8) & 0xFFu) +
                              ((z >> 16) & 0xFFu) + ((z >> 24) & 0xFFu)) - 510;
        int32_t scaled;
        if (g >= 0) {
            scaled = (int32_t)(((uint32_t)(g * mul + half)) >> shift);
        } else {
            scaled = -(int32_t)(((uint32_t)((-g) * mul + half)) >> shift);
        }
        dst[i] = (int16_t)scaled;
        sum += scaled;
    }

    int32_t n = (int32_t)Z502_FG_MAP_ELEMENTS;
    int32_t dc = (sum >= 0) ? ((sum + (n >> 1)) / n) : -(((-sum) + (n >> 1)) / n);
    if (dc != 0) {
        for (uint32_t i = 0u; i < Z502_FG_MAP_ELEMENTS; ++i) {
            dst[i] = (int16_t)((int32_t)dst[i] - dc);
        }
    }
}

static z502_film_grain_ctx_t *fg_get_or_alloc_ctx(volatile z502_film_grain_anchor_t *anc) {
    if (anc->magic == Z502_FILM_GRAIN_ANCHOR_MAGIC && anc->ctx != NULL) {
        uint64_t cva = (uint64_t)(uintptr_t)anc->ctx;
        if ((cva & 63ull) == 0ull &&
            dram_cpu_ok(cva, (uint64_t)sizeof(z502_film_grain_ctx_t)) &&
            anc->ctx->magic == Z502_FILM_GRAIN_CTX_MAGIC) {
            return anc->ctx;
        }
    }

    void *raw = FG_HEAP_ALLOC((uint32_t)(sizeof(z502_film_grain_ctx_t) + 64u), FW_HEAP_POOL_DEFAULT);
    if (!raw) {
        anc->alloc_fail_cnt++;
        return NULL;
    }
    uintptr_t aligned = ((uintptr_t)raw + 63ull) & ~63ull;
    z502_film_grain_ctx_t *ctx = (z502_film_grain_ctx_t *)aligned;
    zero_bytes(ctx, (uint32_t)offsetof(z502_film_grain_ctx_t, map0));

    /* map0_std: 7/16 * 147.8 ~= 65.0 RMS; map1_hi: 21/32 * 147.8 ~= 97.7 RMS */
    synth_grain_map(ctx->map0, 0x5A384701u, 7, 4u);
    synth_grain_map(ctx->map1, 0x5A384702u, 21, 5u);
    ctx->magic = Z502_FILM_GRAIN_CTX_MAGIC;

    anc->ctx = ctx;
    fg_dmb();
    anc->magic = Z502_FILM_GRAIN_ANCHOR_MAGIC;
    return ctx;
}

/* ---- Seamless 512x256 Twisted-Torus Grain Tile Baker ---- */

static void blur3_s16_row(const int16_t *r0, const int16_t *r1, const int16_t *r2,
                          int16_t *out, uint32_t width) {
    for (uint32_t x = 0u; x < width; ++x) {
        int32_t ix = (int32_t)x;
        int32_t vl = (int32_t)r0[ix - 1] + 2 * (int32_t)r1[ix - 1] + (int32_t)r2[ix - 1];
        int32_t vc = (int32_t)r0[ix]     + 2 * (int32_t)r1[ix]     + (int32_t)r2[ix];
        int32_t vr = (int32_t)r0[ix + 1] + 2 * (int32_t)r1[ix + 1] + (int32_t)r2[ix + 1];
        out[ix] = clamp_s16(round_sym_s32(vl + 2 * vc + vr, 4u));
    }
}

static void blur5_s16_row(const int16_t *r0, const int16_t *r1, const int16_t *r2,
                          const int16_t *r3, const int16_t *r4,
                          int16_t *out, uint32_t width) {
    for (uint32_t x = 0u; x < width; ++x) {
        int32_t ix = (int32_t)x;
        int32_t s0_m2 = r2[ix - 2], s0_m1 = r2[ix - 1], s0_0 = r2[ix],
                s0_p1 = r2[ix + 1], s0_p2 = r2[ix + 2];
        int32_t s1_m2 = (int32_t)r1[ix - 2] + (int32_t)r3[ix - 2];
        int32_t s1_m1 = (int32_t)r1[ix - 1] + (int32_t)r3[ix - 1];
        int32_t s1_0  = (int32_t)r1[ix]     + (int32_t)r3[ix];
        int32_t s1_p1 = (int32_t)r1[ix + 1] + (int32_t)r3[ix + 1];
        int32_t s1_p2 = (int32_t)r1[ix + 2] + (int32_t)r3[ix + 2];
        int32_t s2_m1 = (int32_t)r0[ix - 1] + (int32_t)r4[ix - 1];
        int32_t s2_0  = (int32_t)r0[ix]     + (int32_t)r4[ix];
        int32_t s2_p1 = (int32_t)r0[ix + 1] + (int32_t)r4[ix + 1];

        int32_t acc = 40 * s0_0
                    + 26 * (s0_m1 + s0_p1 + s1_0)
                    + 15 * (s1_m1 + s1_p1)
                    +  7 * (s0_m2 + s0_p2 + s2_0)
                    +  3 * (s1_m2 + s1_p2 + s2_m1 + s2_p1);
        out[ix] = clamp_s16(round_sym_s32(acc, 8u));
    }
}

static void pad_periodic_s16(int16_t *row, uint32_t r) {
    for (uint32_t k = 1u; k <= r; ++k) {
        row[-(int32_t)k] = row[Z502_FG_TILE_W - k];
        row[Z502_FG_TILE_W - 1u + k] = row[k - 1u];
    }
}

static const int16_t *fetch_torus_row(const int16_t *src_row, int32_t sy,
                                      uint32_t r, z502_fg_bake_scratch_t *bs,
                                      uint32_t *twist_slot) {
    if (sy >= 0 && sy < (int32_t)Z502_FG_TILE_H) {
        return src_row;
    }
    uint32_t sx = (sy < 0)
        ? (Z502_FG_TILE_W - Z502_FG_TILE_TWIST)
        : Z502_FG_TILE_TWIST;
    int16_t *dst = bs->twist_buf[*twist_slot] + Z502_FG_ROW_PAD;
    *twist_slot = (*twist_slot + 1u) & 1u;

    uint32_t tail = Z502_FG_TILE_W - sx;
    for (uint32_t x = 0u; x < tail; ++x) {
        dst[x] = src_row[x + sx];
    }
    for (uint32_t x = 0u; x < sx; ++x) {
        dst[tail + x] = src_row[x];
    }
    pad_periodic_s16(dst, r);
    return dst;
}

static void gen_raw_torus_row(const z502_fg_bake_scratch_t *bs, uint32_t ty,
                              int16_t *dst_row, uint32_t r) {
    const int16_t *gm_row = bs->grain_map + (size_t)bs->idx_lut[ty] * Z502_FG_MAP_DIM;
    uint32_t state = bs->row_seed[ty];

    for (uint32_t x = 0u; x < Z502_FG_TILE_W; x += 32u) {
        state = xorshift32_step(state);
        uint32_t bits = state;
        for (uint32_t b = 0u; b < 32u; ++b) {
            int16_t g = gm_row[bs->idx_lut[x + b]];
            dst_row[x + b] = (bits & 1u) ? g : (int16_t)(uint16_t)(0u - (uint16_t)g);
            bits >>= 1;
        }
    }
    if (r > 0u) {
        pad_periodic_s16(dst_row, r);
    }
}

static void blur_torus_row(z502_fg_bake_scratch_t *bs,
                           int16_t (*ring)[Z502_FG_ROW_STRIDE],
                           int32_t center_lin, uint32_t center_ty,
                           uint32_t r, int16_t *dst_row) {
    uint32_t twist_slot = 0u;
    if (r == 1u) {
        const int16_t *a0 = fetch_torus_row(
            ring[(uint32_t)(center_lin - 1 + 10) % 5u] + Z502_FG_ROW_PAD,
            (int32_t)center_ty - 1, 1u, bs, &twist_slot);
        const int16_t *a1 = ring[(uint32_t)(center_lin + 10) % 5u] + Z502_FG_ROW_PAD;
        const int16_t *a2 = fetch_torus_row(
            ring[(uint32_t)(center_lin + 1 + 10) % 5u] + Z502_FG_ROW_PAD,
            (int32_t)center_ty + 1, 1u, bs, &twist_slot);
        blur3_s16_row(a0, a1, a2, dst_row, Z502_FG_TILE_W);
    } else {
        const int16_t *a0 = fetch_torus_row(
            ring[(uint32_t)(center_lin - 2 + 10) % 5u] + Z502_FG_ROW_PAD,
            (int32_t)center_ty - 2, 2u, bs, &twist_slot);
        const int16_t *a1 = fetch_torus_row(
            ring[(uint32_t)(center_lin - 1 + 10) % 5u] + Z502_FG_ROW_PAD,
            (int32_t)center_ty - 1, 2u, bs, &twist_slot);
        const int16_t *a2 = ring[(uint32_t)(center_lin + 10) % 5u] + Z502_FG_ROW_PAD;
        const int16_t *a3 = fetch_torus_row(
            ring[(uint32_t)(center_lin + 1 + 10) % 5u] + Z502_FG_ROW_PAD,
            (int32_t)center_ty + 1, 2u, bs, &twist_slot);
        const int16_t *a4 = fetch_torus_row(
            ring[(uint32_t)(center_lin + 2 + 10) % 5u] + Z502_FG_ROW_PAD,
            (int32_t)center_ty + 2, 2u, bs, &twist_slot);
        blur5_s16_row(a0, a1, a2, a3, a4, dst_row, Z502_FG_TILE_W);
    }
}

static void store_clamped_s8(const int16_t *src, int8_t *dst) {
    for (uint32_t x = 0u; x < Z502_FG_TILE_W; ++x) {
        int32_t v = src[x];
        if (v < -128) v = -128;
        if (v > 127) v = 127;
        dst[x] = (int8_t)v;
    }
}

static void bake_torus_tile(z502_film_grain_ctx_t *ctx,
                            uint32_t blend_w, uint32_t blur_size, uint32_t map_select,
                            uint64_t seed, int8_t *tile_out) {
    z502_fg_bake_scratch_t *bs = &ctx->scratch;
    const int16_t *map_a = map_select ? ctx->map1 : ctx->map0;

    for (uint32_t i = 0u; i < Z502_FG_MAP_ELEMENTS; ++i) {
        int32_t prod = (int32_t)blend_w * (int32_t)map_a[i];
        bs->grain_map[i] = (int16_t)(uint16_t)(uint32_t)asr_s32(prod, 4u);
    }

    for (uint32_t k = 0u; k < FG_IDX_PERIOD; ++k) {
        bs->idx_lut[k] = (uint8_t)(((k / FG_TILE_PERIOD) * FG_TILE_STEP +
                                    (k % FG_TILE_PERIOD)) % Z502_FG_MAP_DIM);
    }
    for (uint32_t k = FG_IDX_PERIOD; k < Z502_FG_TILE_W; ++k) {
        bs->idx_lut[k] = bs->idx_lut[k - FG_IDX_PERIOD];
    }

    uint32_t st = fold_seed(seed);
    for (uint32_t y = 0u; y < Z502_FG_TILE_H; ++y) {
        bs->row_seed[y] = st;
        for (uint32_t blk = 0u; blk < (Z502_FG_TILE_W >> 5); ++blk) {
            st = xorshift32_step(st);
        }
    }

    uint32_t r1 = 0u, r2 = 1u;
    if (blur_size == 3u) {
        r1 = 0u; r2 = 1u;
    } else if (blur_size == 5u) {
        r1 = 0u; r2 = 2u;
    } else {
        r1 = 2u; r2 = 2u; /* blur_size == 9: two-stage 5x5 -> 5x5 */
    }

    int16_t *out_row = bs->out_row + Z502_FG_ROW_PAD;
    if (r1 == 0u) {
        int32_t raw_next = -(int32_t)r2;
        for (uint32_t oy = 0u; oy < Z502_FG_TILE_H; ++oy) {
            while (raw_next <= (int32_t)oy + (int32_t)r2) {
                uint32_t ty = (uint32_t)raw_next & (Z502_FG_TILE_H - 1u);
                int16_t *dst = bs->raw_ring[(uint32_t)(raw_next + 10) % 5u] + Z502_FG_ROW_PAD;
                gen_raw_torus_row(bs, ty, dst, r2);
                raw_next++;
            }
            blur_torus_row(bs, bs->raw_ring, (int32_t)oy, oy, r2, out_row);
            store_clamped_s8(out_row, tile_out + (size_t)oy * Z502_FG_TILE_W);
        }
        return;
    }

    int32_t raw_next = -(int32_t)(r1 + r2);
    int32_t mid_next = -(int32_t)r2;
    for (uint32_t oy = 0u; oy < Z502_FG_TILE_H; ++oy) {
        while (mid_next <= (int32_t)oy + (int32_t)r2) {
            while (raw_next <= mid_next + (int32_t)r1) {
                uint32_t rty = (uint32_t)raw_next & (Z502_FG_TILE_H - 1u);
                int16_t *rdst = bs->raw_ring[(uint32_t)(raw_next + 10) % 5u] + Z502_FG_ROW_PAD;
                gen_raw_torus_row(bs, rty, rdst, r1);
                raw_next++;
            }
            uint32_t mty = (uint32_t)mid_next & (Z502_FG_TILE_H - 1u);
            int16_t *mdst = bs->mid_ring[(uint32_t)(mid_next + 10) % 5u] + Z502_FG_ROW_PAD;
            blur_torus_row(bs, bs->raw_ring, mid_next, mty, r1, mdst);
            pad_periodic_s16(mdst, r2);
            mid_next++;
        }
        blur_torus_row(bs, bs->mid_ring, (int32_t)oy, oy, r2, out_row);
        store_clamped_s8(out_row, tile_out + (size_t)oy * Z502_FG_TILE_W);
    }
}

static const int8_t *ensure_baked_tile(z502_film_grain_ctx_t *ctx,
                                       uint32_t intensity, uint32_t size_idx,
                                       int is_full_res) {
    uint32_t key = (intensity << 8) | (size_idx + 1u);
    if (is_full_res) {
        if (ctx->baked_full_key != key) {
            uint32_t w = k_full_weights_q4[intensity - 1u];
            uint32_t blur = k_full_blur_sizes[size_idx];
            uint32_t msel = (intensity == Z502_FILM_GRAIN_INT_MAX) ? 1u : 0u;
            bake_torus_tile(ctx, w, blur, msel,
                            0x5A35303246554C4CULL ^ (uint64_t)key, ctx->tile_full);
            ctx->baked_full_key = key;
        }
        return ctx->tile_full;
    }

    if (ctx->baked_red_key != key) {
        uint32_t w = k_red_weights_q4[size_idx][intensity - 1u];
        uint32_t blur = k_red_blur_sizes[size_idx];
        uint32_t msel = (intensity == Z502_FILM_GRAIN_INT_MAX &&
                         size_idx == Z502_FILM_GRAIN_SIZE_LARGE) ? 1u : 0u;
        bake_torus_tile(ctx, w, blur, msel,
                        0x5A35303252454431ULL ^ (uint64_t)key, ctx->tile_red);
        ctx->baked_red_key = key;
    }
    return ctx->tile_red;
}

/* ---- 64-point Luma Fingerprint (Anti-Double-Grain + Burst Reuse Safe) ---- */

static uint32_t sample_y_hash(const uint8_t *y_cpu, uint32_t y_stride,
                              uint32_t width, uint32_t height) {
    uint32_t h = 2166136261u;
    uint32_t step_y = height >> 3;
    uint32_t step_x = width >> 3;
    if (step_y == 0u) step_y = 1u;
    if (step_x == 0u) step_x = 1u;

    for (uint32_t gy = 0u; gy < 8u; ++gy) {
        uint32_t ry = gy * step_y + (step_y >> 1);
        if (ry >= height) ry = height - 1u;
        const uint8_t *row = y_cpu + (size_t)ry * y_stride;
        for (uint32_t gx = 0u; gx < 8u; ++gx) {
            uint32_t rx = gx * step_x + (step_x >> 1);
            if (rx >= width) rx = width - 1u;
            h ^= (uint32_t)row[rx];
            h *= 16777619u;
        }
    }
    return h;
}

static int recent_already_grained(const z502_film_grain_ctx_t *ctx,
                                  uint64_t y_dma, uint32_t w_h, uint32_t pre_hash) {
    for (uint32_t i = 0u; i < Z502_FG_RECENT_CAP; ++i) {
        if (ctx->recent[i].y_dma == y_dma &&
            ctx->recent[i].w_h == w_h &&
            ctx->recent[i].post_hash == pre_hash) {
            return 1;
        }
    }
    return 0;
}

static void recent_record(z502_film_grain_ctx_t *ctx,
                          uint64_t y_dma, uint32_t w_h, uint32_t post_hash) {
    uint32_t idx = ctx->recent_pos & (Z502_FG_RECENT_CAP - 1u);
    ctx->recent[idx].y_dma = y_dma;
    ctx->recent[idx].w_h = w_h;
    ctx->recent[idx].post_hash = post_hash;
    ctx->recent_pos++;
}

/* ---- In-Place Luma (Y) Twisted-Torus Application (Zf Knees [32, 223]) ---- */

static inline uint8_t grain_pixel_zf(uint32_t yv, int32_t g) {
    int32_t out_v;
    if ((uint32_t)(yv - 32u) <= 191u) {
        /* Midtone [32..223]: Zf tone curve == 64/64 = 1.0 -> zero multiply */
        out_v = (int32_t)yv + g;
    } else {
        uint32_t t = (yv < 32u) ? (yv << 1) : ((255u - yv) << 1);
        int32_t delta = asr_s32(g * (int32_t)t + 32, 6u);
        out_v = (int32_t)yv + delta;
    }
    if (out_v < 0) return 0u;
    if (out_v > 255) return 255u;
    return (uint8_t)out_v;
}

static void apply_tile_y(uint8_t *y_cpu, uint32_t y_stride,
                         uint32_t width, uint32_t height,
                         const int8_t *tile, uint32_t ox, uint32_t oy) {
    const uint32_t tw_mask = Z502_FG_TILE_W - 1u;
    const uint32_t th_mask = Z502_FG_TILE_H - 1u;

    for (uint32_t row_y = 0u; row_y < height; ++row_y) {
        uint8_t *row = y_cpu + (size_t)row_y * y_stride;
        uint32_t gy = row_y + oy;
        const int8_t *trow = tile + (size_t)(gy & th_mask) * Z502_FG_TILE_W;
        uint32_t tx = (ox + ((gy >> 8) * Z502_FG_TILE_TWIST)) & tw_mask;
        uint32_t x = 0u;
        uint32_t rem = width;

        while (rem > 0u) {
            uint32_t seg = Z502_FG_TILE_W - tx;
            if (seg > rem) seg = rem;

            uint8_t *prow = row + x;
            const int8_t *pg = trow + tx;
            uint32_t i = 0u;
            for (; i + 4u <= seg; i += 4u) {
                prow[i + 0u] = grain_pixel_zf(prow[i + 0u], pg[i + 0u]);
                prow[i + 1u] = grain_pixel_zf(prow[i + 1u], pg[i + 1u]);
                prow[i + 2u] = grain_pixel_zf(prow[i + 2u], pg[i + 2u]);
                prow[i + 3u] = grain_pixel_zf(prow[i + 3u], pg[i + 3u]);
            }
            for (; i < seg; ++i) {
                prow[i] = grain_pixel_zf(prow[i], pg[i]);
            }

            x += seg;
            rem -= seg;
            tx = (tx + seg) & tw_mask;
        }
    }
}

/* ---- Hardware JPEG Encode Direct-BL Wrapper (0x40E4B7B8) ---- */

__attribute__((used))
uint64_t z502_film_grain_jpeg_wrap(uint32_t engine_id, void *params) {
    if (!z502_gate_allows_features() || !params) {
        return FG_HW_JPEG_ENCODE(engine_id, params);
    }

    uint32_t intensity = load_intensity();
    if (intensity == Z502_FILM_GRAIN_INT_OFF) {
        return FG_HW_JPEG_ENCODE(engine_id, params);
    }

    /* params + 0x08 holds pointer to 40-byte source YUV descriptor (verified 0x40C0D540). */
    const uint8_t *pbytes = (const uint8_t *)params;
    uint64_t desc_va = read_le64(pbytes + 0x08u);
    if (desc_va == 0ull || (desc_va & 3ull) != 0ull) {
        return FG_HW_JPEG_ENCODE(engine_id, params);
    }

    const uint8_t *desc = (const uint8_t *)(uintptr_t)desc_va;
    uint32_t fmt      = read_le32(desc + 0x00u);
    uint32_t layout   = read_le32(desc + 0x04u);
    uint32_t y_stride = (uint32_t)read_le16(desc + 0x08u);
    uint32_t uv_stride = (uint32_t)read_le16(desc + 0x0Au);
    uint32_t stor_w   = (uint32_t)read_le16(desc + 0x0Cu);
    uint32_t stor_h   = (uint32_t)read_le16(desc + 0x0Eu);
    uint32_t width    = (uint32_t)read_le16(desc + 0x10u);
    uint32_t height   = (uint32_t)read_le16(desc + 0x12u);
    uint32_t orig_x   = (uint32_t)read_le16(desc + 0x14u);
    uint32_t orig_y   = (uint32_t)read_le16(desc + 0x16u);
    uint64_t y_dma    = read_le64(desc + 0x18u);
    uint64_t uv_dma   = read_le64(desc + 0x20u);

    /* Strict fail-closed validation: 8-bit NV16 (fmt==1, layout==0), zero origin, valid DRAM. */
    if (fmt != 1u || layout != 0u || orig_x != 0u || orig_y != 0u) {
        return FG_HW_JPEG_ENCODE(engine_id, params);
    }
    if (width < FG_MIN_WIDTH || width > FG_MAX_WIDTH || (width & 1u) != 0u ||
        height < FG_MIN_HEIGHT || height > FG_MAX_HEIGHT || (height & 1u) != 0u ||
        width > stor_w || height > stor_h ||
        y_stride < stor_w || y_stride < width || (y_stride & 1u) != 0u) {
        return FG_HW_JPEG_ENCODE(engine_id, params);
    }
    uint64_t y_span = (uint64_t)y_stride * (uint64_t)height;
    if (y_span == 0ull || y_span > (uint64_t)FG_MAX_Y_SPAN ||
        y_dma == 0ull || (y_dma & 15ull) != 0ull || y_dma >= (1ULL << 36) ||
        !dram_dma_ok(y_dma, y_span)) {
        return FG_HW_JPEG_ENCODE(engine_id, params);
    }
    if (uv_dma != 0ull && uv_stride >= width) {
        uint64_t uv_span = (uint64_t)uv_stride * (uint64_t)height;
        if (y_dma < uv_dma + uv_span && uv_dma < y_dma + y_span) {
            return FG_HW_JPEG_ENCODE(engine_id, params);
        }
    }

    uint64_t y_cpu_va = (uint64_t)(uintptr_t)FG_PA_TO_VA(y_dma);
    if (y_cpu_va == 0ull ||
        (y_cpu_va != y_dma && (y_cpu_va < y_dma || (y_cpu_va - y_dma) != 0x0400000000ULL)) ||
        !dram_cpu_ok(y_cpu_va, y_span)) {
        return FG_HW_JPEG_ENCODE(engine_id, params);
    }

    volatile z502_film_grain_anchor_t *anc = fg_anchor_ptr();
    if (!anc || !fg_try_lock(anc)) {
        return FG_HW_JPEG_ENCODE(engine_id, params);
    }

    z502_film_grain_ctx_t *ctx = fg_get_or_alloc_ctx(anc);
    if (ctx != NULL) {
        uint8_t *y_cpu = (uint8_t *)(uintptr_t)y_cpu_va;
        uint32_t w_h = (width << 16) | (height & 0xFFFFu);

        /* 1. Invalidate any stale CPU cache lines before reading ISP-written DRAM. */
        dcache_range_op(FG_DCACHE_CIVAC, y_cpu_va, y_span);

        /* 2. Anti-double-grain check (guards fallback sharing between Job 1 & Job 3
         *    while still graining every fresh burst frame that reuses y_dma). */
        uint32_t pre_hash = sample_y_hash(y_cpu, y_stride, width, height);
        if (recent_already_grained(ctx, y_dma, w_h, pre_hash)) {
            ctx->dedup_skip_cnt++;
        } else {
            uint32_t size_idx = load_size_idx();
            int is_full_res = (width >= FG_FULL_RES_MIN_W) ? 1 : 0;
            const int8_t *tile = ensure_baked_tile(ctx, intensity, size_idx, is_full_res);

            ctx->shot_seq++;
            uint32_t r = fold_seed(fg_read_cntpct() ^ ((uint64_t)ctx->shot_seq << 32) ^ (uint64_t)pre_hash);
            uint32_t ox = r & (Z502_FG_TILE_W - 1u);
            uint32_t oy = (r >> 9) & (Z502_FG_TILE_H - 1u);

            apply_tile_y(y_cpu, y_stride, width, height, tile, ox, oy);

            uint32_t post_hash = sample_y_hash(y_cpu, y_stride, width, height);
            recent_record(ctx, y_dma, w_h, post_hash);
            ctx->applied_cnt++;

            /* 3. Clean modified luma cache lines to DRAM PoC for HW JPEG DMA engine. */
            dcache_range_op(FG_DCACHE_CVAC, y_cpu_va, y_span);
        }
    }

    fg_unlock(anc);
    return FG_HW_JPEG_ENCODE(engine_id, params);
}

/* ---- Native Photo Shooting Menu (0x01A -> 0x0BC) Callbacks ---- */

__attribute__((used))
uint32_t z502_film_grain_int_menu_get(void) {
    return load_intensity();
}

__attribute__((used))
void z502_film_grain_int_menu_pick(uint32_t idx) {
    if (idx >= Z502_FILM_GRAIN_INT_COUNT) {
        idx = Z502_FILM_GRAIN_INT_OFF;
    }
    z502_persist_set_field_w4(
        Z502_PERSIST_W4_GRAIN_INT_SHIFT,
        Z502_PERSIST_W4_GRAIN_INT_MASK,
        idx);
}

__attribute__((used))
uint32_t z502_film_grain_size_menu_get(void) {
    return load_size_idx();
}

__attribute__((used))
void z502_film_grain_size_menu_pick(uint32_t idx) {
    if (idx >= Z502_FILM_GRAIN_SIZE_COUNT) {
        idx = Z502_FILM_GRAIN_SIZE_MEDIUM;
    }
    /* Encode as 1..3 so persisted 0 always means default Medium */
    z502_persist_set_field_w4(
        Z502_PERSIST_W4_GRAIN_SIZE_SHIFT,
        Z502_PERSIST_W4_GRAIN_SIZE_MASK,
        idx + 1u);
}
