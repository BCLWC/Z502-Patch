/* z502-patch — Custom Video Encoder Bitrate Control (H.265 / H.264 Wave5 VPU).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss, 0 B RAM).
 * Byte-verified against Nikon Z50II C1.03 (eg2295_0103d0.bi):
 *   - 0x40C44D70 (VPU_EncOpen) calls 0x40C414B8 (CheckEncOpenParam(pop)) at
 *     unique call site 0x40C44D8C, then copies the 0x470-byte EncOpenParam struct
 *     into the Wave5 CodecInst (0x40C44E10) and writes pop+0x90 directly to
 *     Wave5 RC_TARGET_RATE register 0xF00 (0x40C5C22C).
 *   - Handles ALL H.265 (10-bit N-Log/HLG/SDR, 8-bit) and H.264 video modes.
 *   - Fail-safe: if stock CheckEncOpenParam rejects a scaled bitrate for any
 *     edge-case mode, automatically restores the original stock bitrate and
 *     retries CheckEncOpenParam so recording can never fail.
 */
#include <stddef.h>
#include "video_bitrate.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef uint32_t (*vbr_check_fn_t)(void *pop);

#define VBR_STOCK_CHECK ((vbr_check_fn_t)(uintptr_t)FW_FN_VPU_CHECK_ENC_PARAM)

extern uint32_t z502_frame_guides_crop_dims(uint32_t pic_w, uint32_t pic_h,
                                            uint32_t *out_w, uint32_t *out_h,
                                            uint32_t *out_left, uint32_t *out_right,
                                            uint32_t *out_top, uint32_t *out_bot)
    __attribute__((weak));

static const uint8_t k_scale_num[Z502_VBR_COUNT] = { 4u, 2u, 3u, 5u, 6u, 8u };
/* Effective multipliers (num / 4): 1.00x, 0.50x, 0.75x, 1.25x, 1.50x, 2.00x */

static uint32_t load_mode(void) {
    uint32_t m = z502_persist_get_field_w3(
        Z502_PERSIST_W3_VIDEO_BITRATE_SHIFT, Z502_PERSIST_W3_VIDEO_BITRATE_MASK, Z502_VBR_STOCK);
    return (m < Z502_VBR_COUNT) ? m : Z502_VBR_STOCK;
}

uint32_t z502_video_bitrate_menu_get(void) {
    return load_mode();
}

void z502_video_bitrate_menu_pick(uint32_t idx) {
    uint32_t m = (idx < Z502_VBR_COUNT) ? idx : Z502_VBR_STOCK;
    z502_persist_set_field_w3(
        Z502_PERSIST_W3_VIDEO_BITRATE_SHIFT, Z502_PERSIST_W3_VIDEO_BITRATE_MASK, m);
}

static uint32_t scale_bitrate(uint32_t orig_bps, uint32_t fps_info, uint32_t mode) {
    uint64_t scaled = ((uint64_t)orig_bps * (uint64_t)k_scale_num[mode]) >> 2;
    uint64_t min_bps = (uint64_t)Z502_VBR_MIN_OUT_BPS;
    /* Keep strictly above frameRateInfo (checked at 0x40C5AEF0: bitRate > frameRate) */
    uint64_t fps_floor = (uint64_t)fps_info + 100000ull;
    if (fps_floor > min_bps && fps_floor <= (uint64_t)Z502_VBR_MAX_OUT_BPS) {
        min_bps = fps_floor;
    }
    if (scaled < min_bps) {
        scaled = min_bps;
    }
    if (scaled > (uint64_t)Z502_VBR_MAX_OUT_BPS) {
        scaled = (uint64_t)Z502_VBR_MAX_OUT_BPS;
    }
    return (uint32_t)scaled;
}

uint32_t z502_video_bitrate_check_param(void *pop) {
    if (pop == NULL || !z502_gate_allows_features()) {
        return VBR_STOCK_CHECK(pop);
    }

    uint8_t *p = (uint8_t *)pop;
    uint32_t fmt = *(const uint32_t *)(p + Z502_VPU_OFF_FORMAT);
    uint32_t orig_br = *(const uint32_t *)(p + Z502_VPU_OFF_BITRATE);
    uint32_t fps_info = *(const uint32_t *)(p + Z502_VPU_OFF_FRAMERATE);

    /* Only modify real H.264 (0x0) or H.265 (0xC) video encoder opens with valid stock bitrate */
    if ((fmt != 0u && fmt != 0xCu) ||
        orig_br < Z502_VBR_MIN_ORIG_BPS || orig_br > Z502_VBR_MAX_ORIG_BPS) {
        return VBR_STOCK_CHECK(pop);
    }

    /* 1. Optional custom bitrate scaling */
    uint32_t mode = load_mode();
    if (mode != Z502_VBR_STOCK) {
        *(uint32_t *)(p + Z502_VPU_OFF_BITRATE) = scale_bitrate(orig_br, fps_info, mode);
    }

    /* 2. Optional Wave521C hardware conformance window crop (H.265 & H.264!)
     *    Byte-verified at 0x40C584D0..0x40C584F4 & 0x40C5AB1C..0x40C5ABA8:
     *    pop+0xD0..0xDC (confWinTop/Bot/Left/Right, multiples of 2) feed
     *    W5_CMD_ENC_SEQ_CONF_WIN_TOP_BOT (0x134) & LEFT_RIGHT (0x138) for
     *    both W_HEVC_ENC (fmt=0xC) and W_AVC_ENC (fmt=0x0). Add on top of
     *    stock alignment padding (e.g. +8 bottom on 1080p). */
    uint32_t crop_applied = 0u;
    uint32_t orig_ct = 0u, orig_cb = 0u, orig_cl = 0u, orig_cr = 0u;
    if (z502_frame_guides_crop_dims) {
        uint32_t pic_w = *(const uint32_t *)(p + Z502_VPU_OFF_PIC_WIDTH);
        uint32_t pic_h = *(const uint32_t *)(p + Z502_VPU_OFF_PIC_HEIGHT);
        uint32_t cl = 0u, cr = 0u, ct = 0u, cb = 0u;
        if (z502_frame_guides_crop_dims(pic_w, pic_h, NULL, NULL, &cl, &cr, &ct, &cb)) {
            orig_ct = *(const uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_TOP);
            orig_cb = *(const uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_BOT);
            orig_cl = *(const uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_LEFT);
            orig_cr = *(const uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_RIGHT);
            uint32_t new_ct = orig_ct + ct;
            uint32_t new_cb = orig_cb + cb;
            uint32_t new_cl = orig_cl + cl;
            uint32_t new_cr = orig_cr + cr;
            if (((new_ct | new_cb | new_cl | new_cr) & 1u) == 0u &&
                new_ct <= 0xFFFEu && new_cb <= 0xFFFEu &&
                new_cl <= 0xFFFEu && new_cr <= 0xFFFEu &&
                new_ct + new_cb < pic_h && new_cl + new_cr < pic_w) {
                *(uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_TOP)   = new_ct;
                *(uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_BOT)   = new_cb;
                *(uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_LEFT)  = new_cl;
                *(uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_RIGHT) = new_cr;
                crop_applied = 1u;
            }
        }
    }

    uint32_t rc = VBR_STOCK_CHECK(pop);
    if (rc != 0u && crop_applied) {
        /* Two-stage fail-safe rollback: first drop crop while preserving custom bitrate */
        *(uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_TOP)   = orig_ct;
        *(uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_BOT)   = orig_cb;
        *(uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_LEFT)  = orig_cl;
        *(uint32_t *)(p + Z502_VPU_OFF_CONF_WIN_RIGHT) = orig_cr;
        rc = VBR_STOCK_CHECK(pop);
    }
    if (rc != 0u && mode != Z502_VBR_STOCK) {
        /* Second stage: restore stock bitrate so recording can never be blocked */
        *(uint32_t *)(p + Z502_VPU_OFF_BITRATE) = orig_br;
        rc = VBR_STOCK_CHECK(pop);
    }
    return rc;
}
