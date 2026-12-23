/* D1 — ALIAS_ONLY: isolate alias_map + TLBI + cache maintenance + init fetch
 * through the read-only executable alias.
 *
 * init() only validates the api contract and returns 0. It does NOT call
 * heap_alloc, does NOT register a tick, does NOT touch module state. Any
 * hang in this stage points at page-table construction / TLBI / dc-cv ac +
 * ic ialluis / fetch-via-alias, not at nested heap calls or tick dispatch.
 */
#include "z502_module.h"

__attribute__((visibility("default")))
int z502_module_init(const z502_api_t *api) {
    if (api->abi_version != Z502_API_ABI_VERSION) return 1;
    if (api->struct_size != (unsigned int)sizeof(z502_api_t)) return 2;
    return 0;
}
