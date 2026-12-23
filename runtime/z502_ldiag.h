#ifndef Z502_LDIAG_H
#define Z502_LDIAG_H

#include "fw_api.h"

/* ---------------------------------------------------------------------------
 * Stage-3 loader diagnostic block, fixed at TEXT_INIT spare slot 0xC1
 * (FW_LOADER_DIAG_VA, 51 B, RW RAM, never written by stock - see
 * docs/battery-pct-hud evidence: stock TEXT_INIT initialises slots <= 94 only).
 *
 * This is the only loader-owned fixed RAM besides the gate state block, so it
 * doubles as the indirection for loader "thunk" services (the api heap block
 * address is dynamic, the diagnostic address is not).
 *
 * 48 of 51 bytes used; never grows beyond 51.
 * ------------------------------------------------------------------------- */
#define Z502_LDIAG_MAGIC        0x31444C5Au  /* "ZLD1" little-endian */
#define Z502_LDIAG_ABI          1u
#define Z502_LDIAG_STRUCT_SIZE  48u

#define Z502_LDIAG_F_LOADED     0x00000001u  /* module loaded and init() returned 0 */
#define Z502_LDIAG_F_ABANDON    0x00000002u  /* load failed; stop retrying until reboot */
#define Z502_LDIAG_F_ALIAS_ON   0x00000004u  /* alias L1 entry currently installed */

typedef struct z502_ldiag {
    unsigned int magic;             /* +0x00 */
    unsigned short abi;             /* +0x04 */
    unsigned short struct_size;     /* +0x06 */
    unsigned int flags;             /* +0x08 (4 bytes padding follow) */
    unsigned long payload_va;       /* +0x10 heap buffer holding the module image */
    unsigned long api_va;           /* +0x18 loader api/tick-table heap block */
    unsigned long module_state_va;  /* +0x20 set by the module via api->set_state_va */
    unsigned int module_ticks;      /* +0x28 dispatched module tick rounds */
    unsigned int module_result;     /* +0x2C module init() return / last detail */
} z502_ldiag_t;                     /* 48 bytes */

_Static_assert(sizeof(z502_ldiag_t) == Z502_LDIAG_STRUCT_SIZE,
               "z502_ldiag_t layout must match Z502_LDIAG_STRUCT_SIZE");
_Static_assert(sizeof(z502_ldiag_t) <= FW_LOADER_DIAG_SIZE,
               "loader diag must fit the 51-byte TEXT_INIT slot 0xC1");

static inline volatile z502_ldiag_t *z502_ldiag(void) {
    return (volatile z502_ldiag_t *)(unsigned long)FW_LOADER_DIAG_VA;
}

/* Zero the block and write magic/abi/size. Idempotent; called on loader first use. */
void z502_ldiag_init(void);

/* Validate magic/abi/struct_size (0 on ok). Stale/garbage => caller re-inits. */
int z502_ldiag_valid(void);

#endif /* Z502_LDIAG_H */
