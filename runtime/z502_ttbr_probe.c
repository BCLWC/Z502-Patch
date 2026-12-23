/* Read-only task-context probe: publish TTBR0_EL1 + current CPU in Gate aux. */
#include "z502_gate.h"

typedef unsigned int u32;
typedef unsigned long long u64;

void z502_ttbr_probe_tick(void) {
    volatile z502_gate_state_t *g = z502_gate_state();
    u64 ttbr0, mpidr;
    __asm__ volatile("mrs %0, ttbr0_el1" : "=r"(ttbr0));
    __asm__ volatile("mrs %0, mpidr_el1" : "=r"(mpidr));
    g->aux0 = (u32)ttbr0;
    g->aux1 = (u32)(ttbr0 >> 32) | (((u32)mpidr & 0xffu) << 24);
    __asm__ volatile("dmb ishst" ::: "memory");
}
