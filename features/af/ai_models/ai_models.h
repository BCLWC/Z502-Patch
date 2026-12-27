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
 *   bits 10..17  bird_avail  : SD presence bitmask for the 8 known Bird model builds
 *   bits 18..21  other_avail : SD presence bitmask for Animal/Airplane/People/Vehicle
 *   bits 22..25  last error  (Z502_AI_ERR_*)
 *   bits 26..27  busy retry counter (0..3)
 *   bit  28      fresh_boot  : automatic post-boot sync may trust stock pool contents
 *   bits 29..31  magic top bits (0xA pattern, shared with legacy state word)
 */
#define Z502_AI_ST_MAGIC        0xA0000000u
#define Z502_AI_ST_MAGIC_MASK   0xE0000000u
#define Z502_AI_ST_FRESH_BIT    0x10000000u
#define Z502_AI_ST_SYNC_SHIFT   0u
#define Z502_AI_ST_LIVE_SHIFT   5u
#define Z502_AI_ST_BAVAIL_SHIFT 10u
#define Z502_AI_ST_BAVAIL_MASK  0xFFu
#define Z502_AI_ST_OAVAIL_SHIFT 18u
#define Z502_AI_ST_OAVAIL_MASK  0xFu
#define Z502_AI_ST_ERR_SHIFT    22u
#define Z502_AI_ST_ERR_MASK     0xFu
#define Z502_AI_ST_RETRY_SHIFT  26u
#define Z502_AI_ST_RETRY_MASK   0x3u
#define Z502_AI_ALL_SLOTS       0x1Fu
#define Z502_AI_OTHER_SLOTS     0x1Eu
#define Z502_AI_MAX_BUSY_RETRY  3u

#define Z502_AI_BIRD_KNOWN_COUNT 8u /* registered Bird model builds, id 1..8 */
#define Z502_AI_BIRD_OPTIONS_MAX 9u /* Stock + 8 registered builds (menu cap) */
#define Z502_AI_OTHER_COUNT     5u /* Stock, All, Animal, Airplane, People+Vehicle */

_Static_assert(Z502_AI_ST_SYNC_SHIFT == 0u, "AI state layout: sync");
_Static_assert(Z502_AI_ST_SYNC_SHIFT + 5u == Z502_AI_ST_LIVE_SHIFT, "AI state layout: live");
_Static_assert(Z502_AI_ST_LIVE_SHIFT + 5u == Z502_AI_ST_BAVAIL_SHIFT, "AI state layout: bird_avail");
_Static_assert(Z502_AI_ST_BAVAIL_SHIFT + 8u == Z502_AI_ST_OAVAIL_SHIFT, "AI state layout: other_avail");
_Static_assert(Z502_AI_ST_OAVAIL_SHIFT + 4u == Z502_AI_ST_ERR_SHIFT, "AI state layout: error");
_Static_assert(Z502_AI_ST_ERR_SHIFT + 4u == Z502_AI_ST_RETRY_SHIFT, "AI state layout: retry");
_Static_assert(Z502_AI_ST_RETRY_SHIFT + 2u == 28u, "AI state layout: magic");
_Static_assert((Z502_AI_ST_MAGIC & Z502_AI_ST_MAGIC_MASK) == Z502_AI_ST_MAGIC,
               "AI state layout: magic value");
_Static_assert((Z502_AI_ST_MAGIC_MASK & Z502_AI_ST_FRESH_BIT) == 0u,
               "AI state layout: fresh bit outside magic mask");
_Static_assert(Z502_AI_MAX_BUSY_RETRY <= Z502_AI_ST_RETRY_MASK,
               "AI busy retry must fit in state bits");
_Static_assert(Z502_AI_BIRD_KNOWN_COUNT + 1u <= Z502_AI_BIRD_OPTIONS_MAX,
               "Bird menu registry must fit option cap");

#define Z502_AI_BOOT_GRACE_TICKS 15u   /* 10 Hz ticks (1.5 s) off the boot/wake display path */
#define Z502_AI_IO_BUF_BYTES    32768u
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
