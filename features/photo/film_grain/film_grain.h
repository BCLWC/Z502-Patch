/* z502-patch — Nikon Zf Silver-Halide Still-JPEG Film Grain (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss, zero FP/SIMD).
 * Operates strictly on 8-bit NV16 luma (Y) inside the hardware JPEG encode
 * pipeline (5 still-JPEG callsites -> 0x40E4B7B8); Cb/Cr chroma and .NEF RAW
 * files are 100% untouched, and 0 bytes of heap are allocated while Off.
 */
#ifndef Z502_FILM_GRAIN_H
#define Z502_FILM_GRAIN_H

#include <stdint.h>
#include "fw_api.h"

#define Z502_FILM_GRAIN_INT_OFF         0u
#define Z502_FILM_GRAIN_INT_MAX         6u
#define Z502_FILM_GRAIN_INT_COUNT       7u  /* 0=Off, 1..6 */

#define Z502_FILM_GRAIN_SIZE_SMALL      0u  /* menu idx 0 -> Zf Size 1 (3x3) */
#define Z502_FILM_GRAIN_SIZE_MEDIUM     1u  /* menu idx 1 -> Zf Size 2 (5x5, default) */
#define Z502_FILM_GRAIN_SIZE_LARGE      2u  /* menu idx 2 -> Zf Size 3 (9x9) */
#define Z502_FILM_GRAIN_SIZE_COUNT      3u

#define Z502_FILM_GRAIN_ANCHOR_MAGIC    0x5A354647u /* "Z5FG" */
#define Z502_FILM_GRAIN_CTX_MAGIC       0x47524E31u /* "GRN1" */

#define Z502_FG_MAP_DIM                 83u
#define Z502_FG_MAP_ELEMENTS            6889u       /* 83 * 83 */
#define Z502_FG_TILE_W                  512u
#define Z502_FG_TILE_H                  256u
#define Z502_FG_TILE_TWIST              192u
#define Z502_FG_TILE_BYTES              131072u     /* 512 * 256 int8_t */
#define Z502_FG_ROW_PAD                 16u
#define Z502_FG_ROW_STRIDE              544u        /* 16 + 512 + 16 */
#define Z502_FG_RECENT_CAP              4u

typedef struct z502_fg_recent {
    uint64_t y_dma;
    uint32_t w_h;
    uint32_t post_hash;
} z502_fg_recent_t;

typedef struct z502_fg_bake_scratch {
    int16_t  grain_map[6896];
    uint8_t  idx_lut[Z502_FG_TILE_W];
    uint32_t row_seed[Z502_FG_TILE_H];
    int16_t  raw_ring[5][Z502_FG_ROW_STRIDE];
    int16_t  mid_ring[5][Z502_FG_ROW_STRIDE];
    int16_t  twist_buf[2][Z502_FG_ROW_STRIDE];
    int16_t  out_row[Z502_FG_ROW_STRIDE];
} z502_fg_bake_scratch_t;

/* Single lazily heap-allocated runtime context (~314 KiB; 0 B when Off). */
typedef struct z502_film_grain_ctx {
    uint32_t               magic;
    uint32_t               shot_seq;
    uint32_t               baked_full_key;  /* (intensity << 8) | size; 0 = unbaked */
    uint32_t               baked_red_key;   /* (intensity << 8) | size; 0 = unbaked */
    uint32_t               recent_pos;
    uint32_t               applied_cnt;
    uint32_t               dedup_skip_cnt;
    uint32_t               bypass_cnt;
    z502_fg_recent_t       recent[Z502_FG_RECENT_CAP];
    int16_t                map0[Z502_FG_MAP_ELEMENTS];
    int16_t                map1[Z502_FG_MAP_ELEMENTS];
    int8_t                 tile_full[Z502_FG_TILE_BYTES];
    int8_t                 tile_red[Z502_FG_TILE_BYTES];
    z502_fg_bake_scratch_t scratch;
} z502_film_grain_ctx_t;

/* 24-byte anchor stored in TEXT_INIT slot 293 (0x125, 51 B static buffer). */
typedef struct z502_film_grain_anchor {
    uint32_t               magic;
    uint32_t               busy;            /* atomic trylock (0=free, 1=held) */
    z502_film_grain_ctx_t *ctx;
    uint32_t               alloc_fail_cnt;
    uint32_t               reserved;
} z502_film_grain_anchor_t;

_Static_assert(sizeof(z502_film_grain_anchor_t) <= 44u,
               "z502_film_grain_anchor_t must fit inside 8B-aligned 51B TEXT_INIT slot");

/* Direct-BL wrapper for HW_JPEG_ENCODE (0x40E4B7B8) at the 5 still-JPEG callsites. */
uint64_t z502_film_grain_jpeg_wrap(uint32_t engine_id, void *params);

/* Native Photo Shooting Menu (0x01A -> 0x0BC) callbacks. */
uint32_t z502_film_grain_int_menu_get(void);
void     z502_film_grain_int_menu_pick(uint32_t idx);
uint32_t z502_film_grain_size_menu_get(void);
void     z502_film_grain_size_menu_pick(uint32_t idx);

#endif /* Z502_FILM_GRAIN_H */
