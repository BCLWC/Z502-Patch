#ifndef Z502_RAW_PRECAPTURE_H
#define Z502_RAW_PRECAPTURE_H

#include <stdint.h>
#include "fw_api.h"

/* 24-byte lockless RAM state in TEXT_INIT spare slot 0xC3 (0x0A0340BFD8..0x0A0340BFEF),
 * wiped automatically on cold boot / warm resume by z502_gate_boot_clear (204 B). */
#define Z502_RAW_PRECAP_MAGIC 0x5A505243u /* "ZPRC" */

typedef struct {
    uint32_t magic;
    uint32_t enabled;   /* 0 = OFF (stock JPEG passthrough), 1 = ON (C15/C30 14-bit HE RAW) */
    uint32_t mark_cnt;  /* diagnostic: admitted C15/C30 RAW mark count */
    uint32_t keep_cnt;  /* diagnostic: stashed/restored Pool 0x3E raw frame count */
    uint32_t fill_cnt;  /* diagnostic: filled NEF + preview descriptor count */
    uint32_t reserved;
} z502_raw_precap_state_t;

_Static_assert(sizeof(z502_raw_precap_state_t) == 24u, "z502_raw_precap_state_t size");
_Static_assert(sizeof(z502_raw_precap_state_t) <= FW_RAW_PRECAP_STATE_SIZE,
               "raw_precap state exceeds spare slot 0xC3 budget");

static inline volatile z502_raw_precap_state_t *z502_raw_precap_state(void) {
    return (volatile z502_raw_precap_state_t *)(uintptr_t)FW_RAW_PRECAP_STATE_VA;
}

/* Periodic init sync & native Photo Menu (0x01A) callbacks */
void     z502_raw_precap_tick(void);
uint32_t z502_raw_precap_menu_get(void);
void     z502_raw_precap_menu_pick(uint32_t idx);

/* C hook implementations invoked by raw_precapture_tramp.S */
uint64_t z502_raw_precap_mark_c(uint64_t req, uint64_t x1, uint64_t x2);
uint64_t z502_raw_precap_keep_c(uint64_t e, uint64_t r, uint64_t orig_sp);
uint64_t z502_raw_precap_restore_c(uint64_t orig_sp, uint64_t r,
                                   uint64_t x2, uint64_t x3, uint64_t x4,
                                   uint64_t x5, uint64_t x6, uint64_t x7);
uint64_t z502_raw_precap_fill_c(uint64_t w0ret, uint64_t r, uint64_t s);

#endif /* Z502_RAW_PRECAPTURE_H */
