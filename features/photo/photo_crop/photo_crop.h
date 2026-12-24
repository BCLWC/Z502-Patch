#ifndef Z502_PHOTO_CROP_H
#define Z502_PHOTO_CROP_H

#include <stdint.h>
#include "fw_api.h"

#define Z502_PHOTO_CROP_OFF     0u /* Stock 3:2 / 1:1 / 16:9 untouched */
#define Z502_PHOTO_CROP_XPAN    1u /* 16:9 slot -> XPan 65:24 (5568x2048, crop_y=840) */
#define Z502_PHOTO_CROP_239_1   2u /* 16:9 slot -> 2.39:1 Cinema (5568x2336, crop_y=696) */
#define Z502_PHOTO_CROP_4_5     3u /* 1:1 slot  -> 4:5 Portrait (2976x3712, crop_x=1312) */
#define Z502_PHOTO_CROP_MAX     3u

uint32_t z502_photo_crop_menu_get(void);
void     z502_photo_crop_menu_pick(uint32_t idx);
void     z502_photo_crop_build_wrap(const void *cfg, void *out_struct);

#endif /* Z502_PHOTO_CROP_H */
