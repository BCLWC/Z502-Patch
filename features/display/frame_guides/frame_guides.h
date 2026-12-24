#ifndef Z502_FRAME_GUIDES_H
#define Z502_FRAME_GUIDES_H

#include <stdint.h>
#include "fw_api.h"

#define Z502_FRAME_GUIDE_OFF     0u
#define Z502_FRAME_GUIDE_9_16    1u
#define Z502_FRAME_GUIDE_239_1   2u
#define Z502_FRAME_GUIDE_235_1   3u
#define Z502_FRAME_GUIDE_1_1     4u
#define Z502_FRAME_GUIDE_4_5     5u
#define Z502_FRAME_GUIDE_MAX     5u

/* Native menu callbacks */
uint32_t z502_frame_guides_menu_get(void);
void     z502_frame_guides_menu_pick(uint32_t idx);

/* Live View OSD draw hooks:
 *  - z502_frame_guides_rec_flush_hook: wraps 0x40422210 -> 0x403FF198 (view 0x01)
 *  - z502_frame_guides_draw:           called on Live View HUD redraw (views 0x15..0x18) */
void     z502_frame_guides_rec_flush_hook(uint32_t is_evf);
void     z502_frame_guides_draw(uint32_t view_id);

/* Compute true cropped video dimensions & even-pixel margins for active mode.
 * Returns 1 if a crop mode is active and valid, 0 if Off or no crop needed. */
uint32_t z502_frame_guides_crop_dims(uint32_t pic_w, uint32_t pic_h,
                                     uint32_t *out_w, uint32_t *out_h,
                                     uint32_t *out_left, uint32_t *out_right,
                                     uint32_t *out_top, uint32_t *out_bot);

#endif /* Z502_FRAME_GUIDES_H */
