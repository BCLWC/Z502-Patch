/* z502-patch — gate runtime service (ABI v3 state contract + native 10 Hz tick).
 *
 * Freestanding AArch64 code (no libc, no writable globals, pure RO payload).
 *
 * Tick model (docs/reference/periodic-tick.md):
 *   - Stock CaptureService owns a dedicated 100 ms (10 Hz) timer (0x0a03ce8238)
 *     that posts event bit 19 to its single-threaded worker task (0x40fa1088),
 *     which invokes 0x40f871d0 -> `bl 0x40fab900` at 0x40f871e0.
 *   - Our call_tail wrapper at 0x40f871e0 runs stock 0x40fab900(100) and then
 *     calls z502_gate_periodic_entry() in that normal RTOS task context.
 *   - No shared CyclicTimer table (0x0a0357a420) is touched — stock owns all 7
 *     slots (slots 0/1 belong to the SD card controller).
 *
 * Safety:
 *   - every entry validates magic/abi/struct_size/state_region_size first;
 *     invalid, old-ABI or garbage state is wiped and reinitialised cleanly;
 *   - FLAG_DISABLED makes both the periodic entry, dispatcher guard and gate
 *     tick inert (stock pass-through);
 *   - payload stays pure RO in NOR (no .data/.bss; read-only .got is packed).
 */
#include "z502_gate.h"
#include "z502_mem.h"

int z502_gate_state_valid(const volatile z502_gate_state_t *s) {
    return s->magic == Z502_GATE_MAGIC &&
           s->abi_version == (unsigned int)Z502_GATE_ABI_VERSION &&
           s->struct_size == (unsigned int)sizeof(z502_gate_state_t) &&
           s->struct_size == (unsigned int)Z502_GATE_STRUCT_SIZE &&
           s->state_region_size == (unsigned int)Z502_GATE_STATE_SIZE &&
           s->struct_size <= s->state_region_size;
}

static void gate_state_init(volatile z502_gate_state_t *s) {
    z502_zero_vol((volatile unsigned char *)(unsigned long)Z502_GATE_STATE_VA,
                  (unsigned int)sizeof(z502_gate_state_t));
    s->magic = Z502_GATE_MAGIC;
    s->abi_version = (unsigned int)Z502_GATE_ABI_VERSION;
    s->struct_size = (unsigned int)sizeof(z502_gate_state_t);
    s->state_region_size = (unsigned int)Z502_GATE_STATE_SIZE;
    s->flags = Z502_GATE_FLAG_CYCLIC;
    s->error = Z502_GATE_ERR_NONE;
    s->boots = 1u;
    s->cyclic_slot = Z502_GATE_SLOT_NATIVE;
    __asm__ volatile("dmb ishst" ::: "memory");
}

int z502_gate_allows_features(void) {
    volatile z502_gate_state_t *s = z502_gate_state();
    if (!z502_gate_state_valid(s)) gate_state_init(s);
    return (s->flags & Z502_GATE_FLAG_DISABLED) == 0u;
}

/* Early boot / warm-resume state clear (hooked in EL1 early init path 0x40161144,
 * call site 0x40161168). Unconditional: wipes both TEXT_INIT spare slots 0xC0
 * (gate state) and 0xC1 (feature anchor, e.g. shutter_sound) so cold boot and
 * warm resume never see stale RAM or heap pointers. Runs single-threaded. */
__attribute__((used))
void z502_gate_boot_clear(void) {
    volatile unsigned char *p = (volatile unsigned char *)(unsigned long)Z502_GATE_STATE_VA;
    unsigned int i;
    for (i = 0u; i < (unsigned int)FW_BOOT_CLEAR_BYTES; ++i) p[i] = 0u;
    __asm__ volatile("dmb ishst" ::: "memory");
}

/* Direct BL hook entry from CaptureService 100 ms (10 Hz) task (0x40f871e0). */
__attribute__((used))
void z502_gate_periodic_entry(void) {
    volatile z502_gate_state_t *s = z502_gate_state();
    if (!z502_gate_state_valid(s)) gate_state_init(s);
    if ((s->flags & Z502_GATE_FLAG_DISABLED) != 0u) return;  /* inert: stock pass-through */
    s->flags = s->flags | Z502_GATE_FLAG_CYCLIC;
    s->error = Z502_GATE_ERR_NONE;
    s->cyclic_slot = Z502_GATE_SLOT_NATIVE;
    z502_modules_tick();
}

/* Core gate tick called via z502_modules_tick() once per 100 ms periodic tick. */
__attribute__((used))
void z502_gate_tick(void) {
    volatile z502_gate_state_t *s = z502_gate_state();
    if (!z502_gate_state_valid(s)) gate_state_init(s);
    if ((s->flags & Z502_GATE_FLAG_DISABLED) != 0u) return;  /* inert: stock pass-through */
    s->ticks = s->ticks + 1u;
    s->last_ticks = s->ticks;
}
