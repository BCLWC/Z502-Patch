/* Minimal fixed-memory WL v2 module: register one no-op tick, no data/bss. */
#include "z502_wl_v2.h"

static void noop_tick(void) {}

int z502_wl_v2_entry(const z502_wl_v2_api_t *api) {
    if (!api || api->abi_version != Z502_WL_V2_API_ABI ||
        api->struct_size != (unsigned int)sizeof(z502_wl_v2_api_t)) {
        return 1;
    }
    if (!api->register_tick) return 2;
    return api->register_tick(noop_tick);
}
