#ifndef Z502_VIDEO_ORIENT_H
#define Z502_VIDEO_ORIENT_H

#include <stdint.h>
#include "fw_api.h"

/* Video Recording Orientation (MP4/MOV tkhd rotation matrix) for Z50II C1.03.
 *
 * Hooks the unique Track-1 (video) tkhd 36-byte transformation matrix copy at
 * 0x40CF1E7C (bl 0x40CE61F8). Zero transcoding, zero quality loss, works across
 * MP4 & MOV (H.264 / H.265 / 8-bit / 10-bit / N-Log / HLG).
 */
enum {
    Z502_VORIENT_OFF   = 0u, /* Stock 0 deg landscape */
    Z502_VORIENT_AUTO  = 1u, /* Follow live camera gravity sensor (0 / 90 / 270) */
    Z502_VORIENT_90    = 2u, /* Fixed 90 deg CW (grip down / EXIF 6) */
    Z502_VORIENT_270   = 3u, /* Fixed 270 deg CW / 90 deg CCW (grip up / EXIF 8) */
    Z502_VORIENT_180   = 4u, /* Fixed 180 deg (inverted mount) */
    Z502_VORIENT_COUNT = 5u,
};

/* Direct-BL replacement for 0x40CF1E7C (bl 0x40CE61F8) */
void    *z502_video_orient_tkhd_matrix(void *dst, const void *src, uint32_t len);

/* Native Video Recording Menu (0x105 -> 0x114) callbacks */
uint32_t z502_video_orient_menu_get(void);
void     z502_video_orient_menu_pick(uint32_t idx);

#endif /* Z502_VIDEO_ORIENT_H */
