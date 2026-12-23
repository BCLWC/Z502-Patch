#ifndef Z502_FWVER_H
#define Z502_FWVER_H

#include <stdint.h>

/* Setup -> Firmware Version (0x2EB) entry hook: renders a bottom-row status line
 * using verified unused widgets 0x0CFD (badge) and 0x105A (416px text line). */
uint64_t z502_fwver_entry(void *window);

#endif /* Z502_FWVER_H */
