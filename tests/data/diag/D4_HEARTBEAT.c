/* D4 — HEARTBEAT: full acceptance module (only after D1/D2/D3 all safe).
 * init() allocates 64 B, zeroes it, publishes it, registers one tick that
 * increments the first u32 of the buffer (~20 Hz). Acceptance: keys/shutter
 * normal, gate ticks ~20 Hz, diag LOADED+ALIAS_ON, module_ticks growing,
 * module_state_va non-zero, counter ~ +20/s.
 */
#include "z502_module.h"

typedef unsigned char u8;
typedef unsigned int u32;

static void tm_tick(void *arg) {
    (*(volatile u32 *)arg) = (*(volatile u32 *)arg) + 1u;
}

__attribute__((visibility("default")))
int z502_module_init(const z502_api_t *api) {
    u8 *st;
    u32 i;
    if (api->abi_version != Z502_API_ABI_VERSION) return 1;
    if (api->struct_size != (unsigned int)sizeof(z502_api_t)) return 2;
    if (api->heap_alloc == 0 || api->register_tick == 0 || api->set_state_va == 0) return 3;
    st = (u8 *)api->heap_alloc(64u, 0u);
    if (st == 0) return 4;
    for (i = 0u; i < 64u; ++i) st[i] = 0u;
    api->set_state_va(st);
    if (api->register_tick(tm_tick, st) != 0) return 5;
    return 0;
}
