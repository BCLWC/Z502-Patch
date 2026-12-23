#ifndef Z502_RAM_H
#define Z502_RAM_H

#include "fw_api.h"

/* Candidate gate state block: TEXT_INIT spare slot 0xC0 (51 B), RAM-only.
 * Kept in one place; future Loader-managed state RAM will replace this. */
#define Z502_GATE_STATE_VA    FW_GATE_STATE_VA
#define Z502_GATE_STATE_SIZE  FW_GATE_STATE_SIZE

#endif /* Z502_RAM_H */
