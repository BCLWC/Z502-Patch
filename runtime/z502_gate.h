#ifndef Z502_GATE_H
#define Z502_GATE_H

#include "z502_ram.h"

/* ---------------------------------------------------------------------------
 * Stage-1 gate state contract, ABI v3 (RAM-only candidate slot, 48 of 51 B).
 *
 * Contract fields that MUST match on every access:
 *   magic              FW_GATE_MAGIC ("Z502")
 *   abi_version        FW_GATE_ABI_VERSION (3)
 *   struct_size        sizeof(z502_gate_state_t) == FW_GATE_STRUCT_SIZE
 *   state_region_size  FW_GATE_STATE_SIZE (51) and struct_size <= state_region_size
 * Any mismatch, foreign magic or garbage state => reinitialise the block from
 * scratch (fail-safe clean init; no stale fields carried over).
 *
 * flags:
 *   bit0 CYCLIC    steady-state 10 Hz CaptureService periodic hook is active
 *   bit1 DISABLED  inert / stock pass-through: periodic entry, tick guard and gate tick do nothing
 *
 * cyclic_slot:
 *   Z502_GATE_SLOT_NATIVE (0xFFFFFFFF) — direct BL hook on stock CaptureService
 *   100 ms task (0x40f871e0 -> 0x40fab900); no shared CyclicTimer table slot used.
 *
 * error (retained in ABI v3 for compatibility; 0 under native periodic hook):
 *   0 none, 2 legacy cyclic table full, 3 legacy registration not confirmed
 * ------------------------------------------------------------------------- */
#define Z502_GATE_MAGIC         FW_GATE_MAGIC
#define Z502_GATE_ABI_VERSION   FW_GATE_ABI_VERSION
#define Z502_GATE_STRUCT_SIZE   FW_GATE_STRUCT_SIZE

#define Z502_GATE_FLAG_CYCLIC    0x00000001u
#define Z502_GATE_FLAG_DISABLED  0x00000002u

#define Z502_GATE_ERR_NONE         0u
#define Z502_GATE_ERR_CYCLIC_FULL  2u
#define Z502_GATE_ERR_CYCLIC_REG   3u

#define Z502_GATE_SLOT_NATIVE      0xFFFFFFFFu

typedef struct z502_gate_state {
    unsigned int magic;              /* +0x00 */
    unsigned int abi_version;        /* +0x04 */
    unsigned int struct_size;        /* +0x08 */
    unsigned int state_region_size;  /* +0x0C */
    unsigned int flags;              /* +0x10 */
    unsigned int error;              /* +0x14 */
    unsigned int boots;              /* +0x18 1 = initialised this cold boot */
    unsigned int ticks;              /* +0x1C heartbeat (10 Hz periodic ticks) */
    unsigned int last_ticks;         /* +0x20 snapshot */
    unsigned int cyclic_slot;        /* +0x24 0xFFFFFFFF = direct native 10 Hz hook */
    unsigned int aux0;               /* +0x28 shared scratch */
    unsigned int aux1;               /* +0x2C shared scratch */
} z502_gate_state_t;                 /* 48 bytes of 51 available */

_Static_assert(sizeof(z502_gate_state_t) == Z502_GATE_STRUCT_SIZE,
               "gate state layout must match FW_GATE_STRUCT_SIZE");
_Static_assert(sizeof(z502_gate_state_t) <= Z502_GATE_STATE_SIZE,
               "gate state must fit the candidate RAM slot");
_Static_assert((Z502_GATE_STATE_VA & 3u) == 0u,
               "gate state must be 4-byte aligned");

static inline volatile z502_gate_state_t *z502_gate_state(void) {
    return (volatile z502_gate_state_t *)(unsigned long)Z502_GATE_STATE_VA;
}

/* Contract validation (magic + abi + struct_size + region size). */
int z502_gate_state_valid(const volatile z502_gate_state_t *s);

/* Tick guard used by the generated dispatcher: validates/initialises the state
 * block and returns 0 when FLAG_DISABLED is set (stock pass-through). */
int z502_gate_allows_features(void);

/* Entry from the CaptureService 100 ms (10 Hz) BL hook at 0x40f871e0:
 * validates/initialises gate state, marks native periodic active, and invokes
 * z502_modules_tick() unless FLAG_DISABLED is set. */
void z502_gate_periodic_entry(void);

/* Core gate tick invoked by z502_modules_tick(): increments heartbeat ticks. */
void z502_gate_tick(void);

/* Early boot / warm-resume state clear (hooked at 0x40161168). */
void z502_gate_boot_clear(void);

/* Auto-generated dispatcher (build/z502_dispatch.c): calls every enabled feature's tick_fn. */
void z502_modules_tick(void);

#endif /* Z502_GATE_H */
