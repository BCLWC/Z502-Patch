/* D2 — NOOP_TICK: isolate module tick execution through the alias + dispatch
 * context. init() registers a tick that writes nothing. No heap_alloc, no
 * module state. Success is observed via diag.module_ticks growing.
 */
#include "z502_module.h"

static void noop_tick(void *arg) {
    (void)arg;
}

__attribute__((visibility("default")))
int z502_module_init(const z502_api_t *api) {
    if (api->abi_version != Z502_API_ABI_VERSION) return 1;
    if (api->register_tick == 0) return 2;
    if (api->register_tick(noop_tick, 0) != 0) return 3;
    return 0;
}
