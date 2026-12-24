#ifndef Z502_LENS_HUD_H
#define Z502_LENS_HUD_H

#include <stdint.h>
#include "fw_api.h"

#define Z502_LENS_HUD_OFF        0u
#define Z502_LENS_HUD_FOCAL      1u
#define Z502_LENS_HUD_DIST       2u
#define Z502_LENS_HUD_BOTH       3u
#define Z502_LENS_HUD_MODE_MAX   3u

/* Native menu callbacks */
uint32_t z502_lens_hud_menu_get(void);
void     z502_lens_hud_menu_pick(uint32_t idx);

/* Live View focal-length HUD hook (0x40428B74 -> 0x4042B620) & periodic HUD refresh */
void     z502_lens_hud_draw_hook(uint32_t group, uint32_t view_id,
                                 uint32_t item_idx, const char *stock_text,
                                 uint32_t color);
void     z502_lens_hud_refresh(void);

#endif /* Z502_LENS_HUD_H */
