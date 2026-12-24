#ifndef Z502_AI_MODELS_H
#define Z502_AI_MODELS_H

#include <stdint.h>
#include "fw_api.h"

/* EXPEED 7 IPU subject-detection model hot-switch (Z50II C1.03).
 *
 * Stock ROM PCNNP models (byte-identical header/size/CRC32 to Z6III/Z8):
 *   744 Bird    @0x42340000 hoff 0xB0 plen 0x178E2E
 *   740 Animal  @0x42220000 hoff 0xB0 plen 0x11C944
 *   754 Airplane@0x425E0000 hoff 0xB0 plen 0x1781C6
 *   700 People  @0x42030000 hoff 0xF0 plen 0x13D9EC
 *   750 Vehicle @0x424C0000 hoff 0xB0 plen 0x113E7E
 *
 * The stock IPU loader copies each model into the DRAM pool once at boot.
 * We replace only the payload of the live pool slot (under MTX_IPUSVC) with a
 * user-supplied, CRC32-whitelisted file from A:\AI_MODELS\ (or A:\), and can
 * always roll back by re-copying the immutable ROM payload. No model weights
 * are contained in this patch.
 */

enum {
    Z502_AI_SLOT_BIRD = 0,
    Z502_AI_SLOT_ANIMAL = 1,
    Z502_AI_SLOT_AIRPLANE = 2,
    Z502_AI_SLOT_PEOPLE = 3,
    Z502_AI_SLOT_VEHICLE = 4,
    Z502_AI_SLOT_COUNT = 5,
};

enum {
    Z502_AI_OK = 0,
    Z502_AI_ERR_NOT_READY = 1,
    Z502_AI_ERR_POOL_RANGE = 2,
    Z502_AI_ERR_DESC_RANGE = 3,
    Z502_AI_ERR_ENTRY = 4,
    Z502_AI_ERR_ROM_HDR = 5,
    Z502_AI_ERR_SLOT_HDR = 6,
    Z502_AI_ERR_NO_FILE = 7,
    Z502_AI_ERR_BAD_HDR = 8,
    Z502_AI_ERR_BAD_CRC = 9,
    Z502_AI_ERR_CMD_MISMATCH = 10,
    Z502_AI_ERR_SHORT_READ = 11,
    Z502_AI_ERR_BUSY = 12,
    Z502_AI_ERR_ALLOC = 13,
    Z502_AI_ERR_INVALID = 14,
};

/* u32 sync word at FW_AI_MODELS_STATE_VA (boot/resume-cleared by stock TEXT_INIT):
 *   bits  0.. 4  synced      : slot matches the persisted selection (no work)
 *   bits  5.. 9  live        : user just picked from menu -> revert selection on failure
 *   bits 10..13  bird_avail  : SD presence bitmask for Bird V4/V3/V2/V3_CAL (probed on menu open)
 *   bits 14..17  other_avail : SD presence bitmask for Animal/Airplane/People/Vehicle
 *   bits 18..21  last error  (Z502_AI_ERR_*)
 *   bits 22..25  busy retry counter
 *   bits 26..27  reserved
 *   bits 28..31  magic 0xA
 */
#define Z502_AI_ST_MAGIC        0xA0000000u
#define Z502_AI_ST_MAGIC_MASK   0xF0000000u
#define Z502_AI_ST_SYNC_SHIFT   0u
#define Z502_AI_ST_LIVE_SHIFT   5u
#define Z502_AI_ST_BAVAIL_SHIFT 10u
#define Z502_AI_ST_OAVAIL_SHIFT 14u
#define Z502_AI_ST_ERR_SHIFT    18u
#define Z502_AI_ST_RETRY_SHIFT  22u
#define Z502_AI_ALL_SLOTS       0x1Fu
#define Z502_AI_OTHER_SLOTS     0x1Eu
#define Z502_AI_MAX_BUSY_RETRY  15u

#define Z502_AI_BIRD_COUNT      5u /* Stock, V4, V3, V2, V3 CAL */
#define Z502_AI_OTHER_COUNT     5u /* Stock, All, Animal, Airplane, People+Vehicle */

#define Z502_AI_IO_BUF_BYTES    8192u
#define Z502_AI_LOCK_RETRIES    20u
#define Z502_AI_LOCK_WAIT_MS    10u

void        z502_ai_models_tick(void);
void        z502_ai_bird_menu_open(void);
uint32_t    z502_ai_bird_menu_count(void);
const char *z502_ai_bird_menu_option_label(uint32_t ui_idx);
const char *z502_ai_bird_menu_short(uint32_t ui_idx);
uint32_t    z502_ai_bird_menu_get(void);
void        z502_ai_bird_menu_pick(uint32_t ui_idx);
void        z502_ai_other_menu_open(void);
uint32_t    z502_ai_other_menu_count(void);
const char *z502_ai_other_menu_option_label(uint32_t ui_idx);
const char *z502_ai_other_menu_short(uint32_t ui_idx);
uint32_t    z502_ai_other_menu_get(void);
void        z502_ai_other_menu_pick(uint32_t ui_idx);
uint32_t    z502_ai_crc32(const void *data, uint32_t len);

#endif /* Z502_AI_MODELS_H */
