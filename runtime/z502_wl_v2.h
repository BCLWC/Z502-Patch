#ifndef Z502_WL_V2_H
#define Z502_WL_V2_H

#include <stdint.h>

/*
 * Z50II C1.03 fixed-memory dynamic module ABI (WL v2, experimental).
 *
 * The stock boot path already provides a fixed dual view:
 *   0x40200000..0x415fffff  ROX, Normal WB, EL1 read-only, executable
 *   0xa15c00000..0xa16fffffff RW identity alias (RW = ROX + 0x09d5a00000)
 *
 * We reserve the first 128 KiB of the zero-filled gap at ROX 0x408d0000:
 *   +0x00000..+0x00fff  state/API page, accessed only through the RW alias
 *   +0x01000..+0x10fff  module code/rodata, 64 KiB, linked at ROX code_va
 *   +0x11000..+0x1ffff  module data/bss, 60 KiB, linked at RW data_va
 *
 * No heap allocation, page-table mutation, TLBI or executable-page mapping is
 * performed by this ABI.
 */
#define Z502_WL_V2_EXEC_ROX_BASE  0x408d0000u
#define Z502_WL_V2_RW_ALIAS_BASE  0xa162d0000ull
#define Z502_WL_V2_RW_OFFSET      0x09d5a00000ull

#define Z502_WL_V2_STATE_VA       0xa162d0000ull
#define Z502_WL_V2_STATE_SIZE     0x1000u
#define Z502_WL_V2_CODE_VA        0x408d1000u
#define Z502_WL_V2_CODE_SIZE      0x10000u
#define Z502_WL_V2_DATA_VA        0xa162e1000ull
#define Z502_WL_V2_DATA_SIZE      0x0f000u

#define Z502_WL_V2_RESERVED_END   (Z502_WL_V2_EXEC_ROX_BASE + 0x20000u)

_Static_assert(Z502_WL_V2_STATE_VA ==
                   Z502_WL_V2_EXEC_ROX_BASE + Z502_WL_V2_RW_OFFSET,
               "state page dual-view relation");
_Static_assert(Z502_WL_V2_CODE_VA ==
                   Z502_WL_V2_EXEC_ROX_BASE + Z502_WL_V2_STATE_SIZE,
               "code starts after state page");
_Static_assert(Z502_WL_V2_CODE_VA + Z502_WL_V2_CODE_SIZE ==
                   Z502_WL_V2_DATA_VA - Z502_WL_V2_RW_OFFSET,
               "code and data pages must be disjoint");
_Static_assert(Z502_WL_V2_DATA_VA + Z502_WL_V2_DATA_SIZE ==
                   Z502_WL_V2_RW_ALIAS_BASE + 0x20000u,
               "data region ends at the end of the reserved cave");
_Static_assert(Z502_WL_V2_RESERVED_END == 0x408f0000u,
               "reserved cave boundary");

#define Z502_WL_V2_MAGIC          0x32303557u /* "W502" */
#define Z502_WL_V2_ABI_VERSION    2u
#define Z502_WL_V2_HEADER_SIZE    64u

#define Z502_WL_V2_FLAG_AUTO_ARM  (1u << 0)

typedef struct z502_wl_v2_header {
    uint32_t magic;          /* +0x00: Z502_WL_V2_MAGIC */
    uint32_t abi_version;    /* +0x04: must be 2 */
    uint32_t loader_id;      /* +0x08: non-zero resident Loader identity */
    uint32_t flags;          /* +0x0c: Z502_WL_V2_FLAG_* */
    uint32_t code_va;        /* +0x10: must equal Z502_WL_V2_CODE_VA */
    uint32_t entry_va;       /* +0x14: inside [code_va, code_va+code_size) */
    uint64_t data_va;        /* +0x18: must equal Z502_WL_V2_DATA_VA */
    uint32_t code_size;      /* +0x20: 4-byte aligned, <= 64 KiB */
    uint32_t data_size;      /* +0x24: 4-byte aligned */
    uint32_t bss_size;       /* +0x28: data_size+bss_size <= 60 KiB */
    uint32_t crc32;          /* +0x2c: IEEE CRC32 over code||data */
    uint32_t feature_mask;   /* +0x30: module-owned feature bits */
    char     build_tag[12];  /* +0x34: NUL-terminated build label */
} z502_wl_v2_header_t;

_Static_assert(sizeof(z502_wl_v2_header_t) == Z502_WL_V2_HEADER_SIZE,
               "WL v2 header must be 64 bytes");

#define Z502_WL_V2_ST_IDLE        0u
#define Z502_WL_V2_ST_OK          1u
#define Z502_WL_V2_ST_NO_FILE     2u
#define Z502_WL_V2_ST_READ_ERR    3u
#define Z502_WL_V2_ST_BAD_HDR     4u
#define Z502_WL_V2_ST_BAD_ABI     5u
#define Z502_WL_V2_ST_BAD_ID      6u
#define Z502_WL_V2_ST_BAD_CRC     7u
#define Z502_WL_V2_ST_INIT_FAIL   8u
#define Z502_WL_V2_ST_SKIPPED     9u

#define Z502_V2_MAX_TICKS         16u
#define Z502_V2_MAX_HOOK_SLOTS    64u

typedef void (*z502_v2_tick_cb_t)(void);

/*
 * Fixed Loader state page. The first 64 bytes are reserved as a stable status
 * prefix; registration arrays stay inside the same fixed 4 KiB page.
 */
typedef struct z502_wl_v2_state {
    uint32_t magic;             /* "L2Z5" */
    uint32_t abi_version;
    uint32_t loaded;            /* only set after full validation + init */
    uint32_t last_status;
    uint32_t loader_id;
    uint32_t code_size;
    uint32_t data_size;
    uint32_t bss_size;
    uint32_t code_crc32;
    uint32_t feature_mask;
    uint32_t tick_count;
    uint32_t load_in_progress;
    uint32_t probe_ticks;
    uint32_t done;
    uint32_t init_result;
    uint32_t last_gate_tick;
    z502_v2_tick_cb_t ticks[Z502_V2_MAX_TICKS];
    uint32_t reserved1[64];
} z502_wl_v2_state_t;

#define Z502_WL_V2_STATE_MAGIC    0x5a32564cU /* "LV2Z" */

_Static_assert(sizeof(z502_wl_v2_state_t) <= Z502_WL_V2_STATE_SIZE,
               "Loader v2 state must fit one fixed page");

#define Z502_WL_V2_API_ABI        1u

typedef struct z502_wl_v2_api {
    uint32_t abi_version;       /* +0x00: Z502_WL_V2_API_ABI */
    uint32_t struct_size;       /* +0x04: sizeof(z502_wl_v2_api_t) == 64 */
    uint32_t loader_id;         /* +0x08 */
    uint32_t max_ticks;         /* +0x0c: Z502_V2_MAX_TICKS */
    volatile z502_wl_v2_state_t *state; /* +0x10 fixed state page */
    int (*register_tick)(z502_v2_tick_cb_t fn); /* +0x18 */
    uint64_t reserved[4];       /* +0x20..0x3f must be zero */
} z502_wl_v2_api_t;

_Static_assert(sizeof(z502_wl_v2_api_t) == 64u, "WL v2 API must be 64 bytes");

typedef int (*z502_wl_v2_entry_t)(const z502_wl_v2_api_t *api);

#endif /* Z502_WL_V2_H */
