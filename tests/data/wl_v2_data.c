/* WL v2 data/bss test: tick updates initialized .data and zeroed .bss. */
#include "z502_wl_v2.h"

static volatile unsigned int initialized = 0x11223344u;
static volatile unsigned int zeroed;

static void tick(void) {
    initialized = initialized + 1u;
    zeroed = zeroed + 1u;
}

int z502_wl_v2_entry(const z502_wl_v2_api_t *api) {
    if (!api || api->abi_version != Z502_WL_V2_API_ABI ||
        api->struct_size != (unsigned int)sizeof(z502_wl_v2_api_t)) {
        return 1;
    }
    if (!api->register_tick) return 2;
    return api->register_tick(tick);
}
