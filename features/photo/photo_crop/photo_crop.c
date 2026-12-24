/* z502-patch — Still-Photo Custom True Image Area (XPan 65:24 / 2.39:1 / 4:5).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss, 0 B RAM).
 *
 * Byte-verified against Nikon Z50II C1.03 (eg2295_0103d0.bi):
 *   - 0x410360B4(const void *cfg, void *out_struct) populates the central
 *     ISP crop descriptor for still photos (called from 8 BL sites in 0x4102xxxx):
 *       * Still 16:9 (0x41036740): raw=5600x3728, out=5568x3128, crop_x=16, crop_y=300
 *       * Still 1:1  (0x410366D4): raw=5600x3728, out=3712x3712, crop_x=944, crop_y=8
 *   - Every custom image area is strictly smaller than the stock buffer it replaces
 *     (zero DRAM overflow risk), 32/64-px aligned, and 8-px crop-offset aligned
 *     (preserving Bayer 2x2 RGGB CFA phase 100% intact).
 *   - Persisted in Word3 (0x0F2C) bits 11..12.
 */
#include <stddef.h>
#include "photo_crop.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void (*isp_crop_build_fn_t)(const void *cfg, void *out_struct);

#define STOCK_ISP_CROP_BUILD ((isp_crop_build_fn_t)(uintptr_t)FW_FN_ISP_CROP_BUILD)

static uint32_t photo_crop_get_mode(void) {
    uint32_t m = z502_persist_get_field_w3(
        Z502_PERSIST_W3_PHOTO_CROP_SHIFT,
        Z502_PERSIST_W3_PHOTO_CROP_MASK,
        Z502_PHOTO_CROP_OFF);
    return (m <= Z502_PHOTO_CROP_MAX) ? m : Z502_PHOTO_CROP_OFF;
}

__attribute__((used))
uint32_t z502_photo_crop_menu_get(void) {
    return photo_crop_get_mode();
}

__attribute__((used))
void z502_photo_crop_menu_pick(uint32_t idx) {
    if (idx > Z502_PHOTO_CROP_MAX) {
        idx = Z502_PHOTO_CROP_OFF;
    }
    z502_persist_set_field_w3(
        Z502_PERSIST_W3_PHOTO_CROP_SHIFT,
        Z502_PERSIST_W3_PHOTO_CROP_MASK,
        idx);
}

__attribute__((used))
void z502_photo_crop_build_wrap(const void *cfg, void *out_struct) {
    STOCK_ISP_CROP_BUILD(cfg, out_struct);
    if (out_struct == NULL) {
        return;
    }
    uint32_t mode = photo_crop_get_mode();
    if (mode == Z502_PHOTO_CROP_OFF || !z502_gate_allows_features()) {
        return;
    }

    uint16_t *o = (uint16_t *)out_struct;
    uint16_t out_w  = o[0x00u / 2u];
    uint16_t out_h  = o[0x02u / 2u];
    uint16_t raw_w  = o[0x0Cu / 2u];
    uint16_t raw_h  = o[0x0Eu / 2u];
    uint16_t crop_x = o[0x44u / 2u];
    uint16_t crop_y = o[0x46u / 2u];

    if (raw_w != 5600u || raw_h != 3728u) {
        return; /* Never touch video or non-still sensor modes */
    }

    if ((mode == Z502_PHOTO_CROP_XPAN || mode == Z502_PHOTO_CROP_239_1) &&
        out_w == 5568u && out_h == 3128u && crop_x == 16u && crop_y == 300u) {
        /* Still 16:9 slot -> XPan 65:24 (5568x2048) or Cinema 2.39:1 (5568x2336) */
        uint16_t new_h = (mode == Z502_PHOTO_CROP_XPAN) ? 2048u : 2336u;
        uint16_t new_y = (uint16_t)((3728u - new_h) / 2u); /* 840 or 696 (8-px aligned!) */
        o[0x02u / 2u] = new_h; /* out_h */
        o[0x26u / 2u] = new_h; /* crop_h */
        o[0x2Au / 2u] = new_h; /* out_h2 */
        o[0x46u / 2u] = new_y; /* crop_y */
    } else if (mode == Z502_PHOTO_CROP_4_5 &&
               out_w == 3712u && out_h == 3712u && crop_x == 944u && crop_y == 8u) {
        /* Still 1:1 slot -> 4:5 Portrait (2976x3712, crop_x=1312, 32-px aligned!) */
        const uint16_t new_w = 2976u;
        const uint16_t new_x = 1312u; /* (5600 - 2976) / 2 */
        o[0x00u / 2u] = new_w; /* out_w */
        o[0x24u / 2u] = new_w; /* crop_w */
        o[0x28u / 2u] = new_w; /* out_w2 */
        o[0x44u / 2u] = new_x; /* crop_x */
    }
}
