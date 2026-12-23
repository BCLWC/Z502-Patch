/* Minimal stage-3 test module for WL.PATCH hardware tests (Z50II C1.03).
 *
 * Contract (runtime/z502_module.h):
 *  - position-independent, no writable statics (image pages are mapped RO),
 *  - reaches firmware only through the api struct,
 *  - init() returns 0 on success.
 *
 * Behaviour: allocates a 64-byte heap block, zeroes it, publishes it via
 * api->set_state_va (loader diag -> module_state_va, readable by the PTP probe)
 * and registers one tick that increments the first u32 of that block at 20 Hz.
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
