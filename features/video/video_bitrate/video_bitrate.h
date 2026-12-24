/* z502-patch — Custom Video Encoder Bitrate Control (H.265 / H.264 Wave5 VPU). */
#ifndef Z502_VIDEO_BITRATE_H
#define Z502_VIDEO_BITRATE_H

#include <stdint.h>
#include "fw_api.h"

#define Z502_VBR_STOCK  0u   /* 1.00x (stock Nikon bitrate) */
#define Z502_VBR_LOW    1u   /* 0.50x (card saver / longer runtime) */
#define Z502_VBR_LIGHT  2u   /* 0.75x (light compression savings) */
#define Z502_VBR_HIGH   3u   /* 1.25x (high quality) */
#define Z502_VBR_ULTRA  4u   /* 1.50x (ultra quality) */
#define Z502_VBR_MAX    5u   /* 2.00x (max quality, safely clamped <= 600 Mbps) */
#define Z502_VBR_COUNT  6u

/* Wave5 EncOpenParam offsets (byte-verified against Z50II C1.03 @ 0x40C414B8 & 0x40C5C22C) */
#define Z502_VPU_OFF_FORMAT     0x0Cu /* u32 bitstreamFormat: 0=H.264/AVC, 0xC=H.265/HEVC */
#define Z502_VPU_OFF_FRAMERATE  0x24u /* u32 frameRateInfo */
#define Z502_VPU_OFF_BITRATE    0x90u /* u32 target bitRate (bps -> W5_CMD_ENC_SEQ_RC_TARGET_RATE 0xF00) */
#define Z502_VPU_OFF_RC_ENABLE  0x9Cu /* u32 rcEnable (1 = rate control active) */

/* Safety clamps: Wave5 hard cap in 0x40C41694 is 700,000,000 bps (0x29B92700) */
#define Z502_VBR_MIN_ORIG_BPS   1000000u
#define Z502_VBR_MAX_ORIG_BPS   700000000u
#define Z502_VBR_MIN_OUT_BPS    2000000u
#define Z502_VBR_MAX_OUT_BPS    600000000u

/* Menu callbacks (Video Recording Menu 0x105 -> 0x114) */
uint32_t z502_video_bitrate_menu_get(void);
void     z502_video_bitrate_menu_pick(uint32_t idx);

/* Direct-BL hook at 0x40C44D8C (VPU_EncOpen -> CheckEncOpenParam 0x40C414B8) */
uint32_t z502_video_bitrate_check_param(void *pop);

#endif /* Z502_VIDEO_BITRATE_H */
