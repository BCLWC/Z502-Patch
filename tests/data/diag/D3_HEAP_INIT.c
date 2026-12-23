/* D3 — HEAP_INIT: isolate the module calling the stock heap allocator from
 * inside init() (which runs in the cyclic-timer callback). init() allocates
 * 64 B, zeroes it, publishes it via set_state_va, and returns 0. No tick.
 */
#include "z502_module.h"

typedef unsigned char u8;
typedef unsigned int u32;

__attribute__((visibility("default")))
int z502_module_init(const z502_api_t *api) {
    u8 *st;
    u32 i;
    if (api->abi_version != Z502_API_ABI_VERSION) return 1;
    if (api->heap_alloc == 0 || api->set_state_va == 0) return 2;
    st = (u8 *)api->heap_alloc(64u, 0u);
    if (st == 0) return 3;
    for (i = 0u; i < 64u; ++i) st[i] = 0u;
    api->set_state_va(st);
    return 0;
}
