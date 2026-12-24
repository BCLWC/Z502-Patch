/* z502-patch — Video Recording Orientation (MP4/MOV tkhd rotation matrix).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 * Byte-verified against Z50II C1.03 (eg2295_0103d0.bi):
 *   - 0x40CF14EC writes Track-1 (video) tkhd for both MP4 and MOV;
 *   - 0x40CF1E7C calls 0x40CE61F8(x19 + 0x12C, sp + 0x20, 0x24) to copy the
 *     36-byte Big-Endian ISO 14496-12 / QuickTime 3x3 display matrix;
 *   - Live camera posture is read via the exact stock EXIF orientation trio:
 *       0x40C8BFA0(vec[3]) -> 0x40C8BC4C() -> 0x40E9C0C4(id, vec)
 *     which returns 0 (0 deg), 1 (270 deg CW / EXIF 8), 2 (90 deg CW / EXIF 6).
 */
#include <stddef.h>
#include "video_orient.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void    *(*vo_mux_memcpy_fn)(void *dst, const void *src, uint32_t len);
typedef void     (*vo_posture_vec_fn)(uint32_t vec[3]);
typedef uint32_t (*vo_posture_id_fn)(void);
typedef uint32_t (*vo_posture_orient_fn)(uint32_t id, const uint32_t vec[3]);

#define VO_MUX_MEMCPY        ((vo_mux_memcpy_fn)(uintptr_t)FW_FN_MUX_MEMCPY)
#define VO_POSTURE_GET_VEC   ((vo_posture_vec_fn)(uintptr_t)FW_FN_POSTURE_GET_VEC)
#define VO_POSTURE_GET_ID    ((vo_posture_id_fn)(uintptr_t)FW_FN_POSTURE_GET_ID)
#define VO_POSTURE_TO_ORIENT ((vo_posture_orient_fn)(uintptr_t)FW_FN_POSTURE_TO_ORIENT)

extern uint32_t z502_frame_guides_crop_dims(uint32_t pic_w, uint32_t pic_h,
                                            uint32_t *out_w, uint32_t *out_h,
                                            uint32_t *out_left, uint32_t *out_right,
                                            uint32_t *out_top, uint32_t *out_bot)
    __attribute__((weak));
extern uint32_t z502_video_bitrate_check_param(void *pop) __attribute__((weak));

/* Standard ISO 14496-12 / QuickTime 3x3 Big-Endian display matrices (36 B each):
 *   [a, b, u, c, d, v, x, y, w] with 1.0 = 0x00010000, -1.0 = 0xFFFF0000, w = 0x40000000 */

/* 90 deg CW (EXIF 6, grip down): a=0, b=+1, c=-1, d=0 */
static const uint8_t k_mat_90_cw[36] = {
    0x00, 0x00, 0x00, 0x00,  0x00, 0x01, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,
    0xFF, 0xFF, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,  0x40, 0x00, 0x00, 0x00,
};

/* 270 deg CW / 90 deg CCW (EXIF 8, grip up): a=0, b=-1, c=+1, d=0 */
static const uint8_t k_mat_270_cw[36] = {
    0x00, 0x00, 0x00, 0x00,  0xFF, 0xFF, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,
    0x00, 0x01, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,  0x40, 0x00, 0x00, 0x00,
};

/* 180 deg (inverted mount): a=-1, b=0, c=0, d=-1 */
static const uint8_t k_mat_180[36] = {
    0xFF, 0xFF, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00,  0xFF, 0xFF, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00,  0x00, 0x00, 0x00, 0x00,  0x40, 0x00, 0x00, 0x00,
};

static uint32_t load_mode(void) {
    uint32_t m = z502_persist_get_field_w2(
        Z502_PERSIST_W2_VIDEO_ORIENT_SHIFT, Z502_PERSIST_W2_VIDEO_ORIENT_MASK, Z502_VORIENT_OFF);
    return (m < Z502_VORIENT_COUNT) ? m : Z502_VORIENT_OFF;
}

uint32_t z502_video_orient_menu_get(void) {
    return load_mode();
}

void z502_video_orient_menu_pick(uint32_t idx) {
    uint32_t m = (idx < Z502_VORIENT_COUNT) ? idx : Z502_VORIENT_OFF;
    z502_persist_set_field_w2(
        Z502_PERSIST_W2_VIDEO_ORIENT_SHIFT, Z502_PERSIST_W2_VIDEO_ORIENT_MASK, m);
}

static const uint8_t *select_matrix(const void *stock_src) {
    uint32_t mode = load_mode();
    if (mode == Z502_VORIENT_OFF) {
        return (const uint8_t *)stock_src;
    }
    if (mode == Z502_VORIENT_90) {
        return k_mat_90_cw;
    }
    if (mode == Z502_VORIENT_270) {
        return k_mat_270_cw;
    }
    if (mode == Z502_VORIENT_180) {
        return k_mat_180;
    }
    /* Auto mode: query live camera gravity posture (same trio as stock EXIF 0x0112) */
    uint32_t vec[3];
    vec[0] = 0u;
    vec[1] = 0u;
    vec[2] = 0u;
    VO_POSTURE_GET_VEC(vec);
    uint32_t pid = VO_POSTURE_GET_ID();
    uint32_t orient = VO_POSTURE_TO_ORIENT(pid, vec);
    if (orient == 1u) {
        return k_mat_270_cw; /* EXIF 8: 270 deg CW / 90 deg CCW (grip up) */
    }
    if (orient == 2u) {
        return k_mat_90_cw;  /* EXIF 6: 90 deg CW (grip down) */
    }
    return (const uint8_t *)stock_src;
}

void *z502_video_orient_tkhd_matrix(void *dst, const void *src, uint32_t len) {
    const void *chosen = src;
    if (len == 36u && z502_gate_allows_features()) {
        chosen = (const void *)select_matrix(src);
        /* Sync Track-1 tkhd display width/height (x19+0x518/+0x51C where dst==x19+0x12C)
         * ONLY when Wave5 bitstream confWin cropping (video_bitrate) is also linked so
         * tkhd never squashes an uncropped bitstream in standalone builds. */
        if (z502_frame_guides_crop_dims && z502_video_bitrate_check_param &&
            (uintptr_t)dst >= 0x0A00000000ull) {
            uint8_t *x19 = (uint8_t *)dst - 0x12Cu;
            uint32_t raw_w = *(const uint32_t *)(x19 + 0x518u);
            uint32_t raw_h = *(const uint32_t *)(x19 + 0x51Cu);
            if ((raw_w & 0xFFFFu) == 0u && (raw_h & 0xFFFFu) == 0u) {
                uint32_t pw = raw_w >> 16;
                uint32_t ph = raw_h >> 16;
                uint32_t cw = 0u, ch = 0u;
                if (pw >= 640u && pw <= 8192u && ph >= 360u && ph <= 8192u &&
                    z502_frame_guides_crop_dims(pw, ph, &cw, &ch, NULL, NULL, NULL, NULL)) {
                    *(uint32_t *)(x19 + 0x518u) = cw << 16;
                    *(uint32_t *)(x19 + 0x51Cu) = ch << 16;
                }
            }
        }
    }
    return VO_MUX_MEMCPY(dst, chosen, len);
}
