/* Negative test module: init() deliberately fails with 7 (rollback path). */
#include "z502_module.h"

__attribute__((visibility("default")))
int z502_module_init(const z502_api_t *api) {
    (void)api;
    return 7;
}
