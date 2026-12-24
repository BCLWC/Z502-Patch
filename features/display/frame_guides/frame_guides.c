/* z502-patch — Viewfinder / Live View Aspect Ratio Frame Guides (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss, integer-only).
 *
 * Draws crisp 2 px aspect-ratio composition guides directly onto Z50II's
 * hardware OSD overlay framebuffer via verified native APIs:
 *   - FW_FN_OSD_DRAW_RECT (0x4042B088): auto-routes LCD (0x403F80A0) / EVF (0x403F8848)
 *   - FW_FN_OSD_FLUSH     (0x403FF198): D-cache clean for LCD/EVF OSD surface
 *
 * Geometry matches verified C1.03 Live View image-area table (0x448C22F8 / 0x448C2398):
 *   - LCD Photo (3:2):  (0,   0) - (720, 480)
 *   - LCD Video (16:9): (0,  38) - (720, 444)
 *   - EVF Photo (3:2):  (56,  0) - (664, 480)
 *   - EVF Video (16:9): (58, 38) - (664, 442)
 *
 * Zero impact on recorded photos or video. Persisted in Word3 (0x0F2C) bits 6..8.
 */
#include "frame_guides.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void (*osd_draw_rect_fn_t)(const int16_t rect[4], uint32_t color);
typedef void (*osd_flush_fn_t)(uint32_t is_evf);

#define OSD_DRAW_RECT ((osd_draw_rect_fn_t)(uintptr_t)FW_FN_OSD_DRAW_RECT)
#define OSD_FLUSH     ((osd_flush_fn_t)(uintptr_t)FW_FN_OSD_FLUSH)

#define FG_LINE_THICK 2

static uint32_t fg_get_mode(void) {
    uint32_t m = z502_persist_get_field_w3(
        Z502_PERSIST_W3_FRAME_GUIDE_SHIFT,
        Z502_PERSIST_W3_FRAME_GUIDE_MASK,
        Z502_FRAME_GUIDE_OFF);
    return (m <= Z502_FRAME_GUIDE_MAX) ? m : Z502_FRAME_GUIDE_OFF;
}

static uint32_t fg_pick_color(void) {
    if (*(const volatile uint8_t *)(uintptr_t)FW_HUD_WARM_MODE_VA == 1u) {
        return 0x35u; /* warm night display */
    }
    return 0x3Au; /* crisp white */
}

static void fg_draw_guides_for_area(uint32_t mode, int32_t ax0, int32_t ay0,
                                    int32_t ax1, int32_t ay1, uint32_t color) {
    int32_t aw = ax1 - ax0;
    int32_t ah = ay1 - ay0;
    if (aw < 64 || ah < 64) {
        return;
    }

    int16_t r0[4];
    int16_t r1[4];

    if (mode == Z502_FRAME_GUIDE_9_16 ||
        mode == Z502_FRAME_GUIDE_1_1 ||
        mode == Z502_FRAME_GUIDE_4_5) {
        /* Pillarboxed vertical / square / portrait guide: 2 vertical lines */
        int32_t num = 9;
        int32_t den = 16;
        if (mode == Z502_FRAME_GUIDE_1_1) {
            num = 1;
            den = 1;
        } else if (mode == Z502_FRAME_GUIDE_4_5) {
            num = 4;
            den = 5;
        }
        int32_t gw = ((ah * num) / den) & ~1;
        if (gw >= aw - 8 || gw < 32) {
            return;
        }
        int32_t gx0 = (ax0 + (aw - gw) / 2) & ~1;
        int32_t gx1 = (gx0 + gw) & ~1;

        r0[0] = (int16_t)gx0;
        r0[1] = (int16_t)ay0;
        r0[2] = (int16_t)(gx0 + FG_LINE_THICK);
        r0[3] = (int16_t)ay1;

        r1[0] = (int16_t)(gx1 - FG_LINE_THICK);
        r1[1] = (int16_t)ay0;
        r1[2] = (int16_t)gx1;
        r1[3] = (int16_t)ay1;
    } else {
        /* Letterboxed widescreen cinema guide (2.39:1 / 2.35:1): 2 horizontal lines */
        int32_t num = (mode == Z502_FRAME_GUIDE_239_1) ? 239 : 235;
        int32_t den = 100;
        int32_t gh = ((aw * den) / num) & ~1;
        if (gh >= ah - 8 || gh < 32) {
            return;
        }
        int32_t gy0 = (ay0 + (ah - gh) / 2) & ~1;
        int32_t gy1 = (gy0 + gh) & ~1;

        r0[0] = (int16_t)ax0;
        r0[1] = (int16_t)gy0;
        r0[2] = (int16_t)ax1;
        r0[3] = (int16_t)(gy0 + FG_LINE_THICK);

        r1[0] = (int16_t)ax0;
        r1[1] = (int16_t)(gy1 - FG_LINE_THICK);
        r1[2] = (int16_t)ax1;
        r1[3] = (int16_t)gy1;
    }

    OSD_DRAW_RECT(r0, color);
    OSD_DRAW_RECT(r1, color);
}

static void fg_render_now(uint32_t mode, uint32_t is_video, uint32_t is_evf) {
    int32_t ax0, ay0, ax1, ay1;
    if (is_evf) {
        if (is_video) {
            ax0 = 58;  ay0 = 38;  ax1 = 664; ay1 = 442;
        } else {
            ax0 = 56;  ay0 = 0;   ax1 = 664; ay1 = 480;
        }
    } else {
        if (is_video) {
            ax0 = 0;   ay0 = 38;  ax1 = 720; ay1 = 444;
        } else {
            ax0 = 0;   ay0 = 0;   ax1 = 720; ay1 = 480;
        }
    }
    fg_draw_guides_for_area(mode, ax0, ay0, ax1, ay1, fg_pick_color());
}

__attribute__((used))
uint32_t z502_frame_guides_menu_get(void) {
    return fg_get_mode();
}

__attribute__((used))
void z502_frame_guides_menu_pick(uint32_t idx) {
    if (idx > Z502_FRAME_GUIDE_MAX) {
        idx = Z502_FRAME_GUIDE_OFF;
    }
    z502_persist_set_field_w3(
        Z502_PERSIST_W3_FRAME_GUIDE_SHIFT,
        Z502_PERSIST_W3_FRAME_GUIDE_MASK,
        idx);
}

__attribute__((used))
void z502_frame_guides_rec_flush_hook(uint32_t is_evf) {
    uint32_t mode = fg_get_mode();
    if (mode != Z502_FRAME_GUIDE_OFF && z502_gate_allows_features()) {
        uint8_t disp = *(const volatile uint8_t *)(uintptr_t)FW_HUD_BG_THEME_VA;
        if (disp != 2u) {
            fg_render_now(mode, 1u, (is_evf != 0u || disp == 1u) ? 1u : 0u);
        }
    }
    OSD_FLUSH(is_evf);
}

__attribute__((used))
void z502_frame_guides_draw(uint32_t view_id) {
    uint32_t mode = fg_get_mode();
    if (mode == Z502_FRAME_GUIDE_OFF || !z502_gate_allows_features()) {
        return;
    }
    uint8_t disp = *(const volatile uint8_t *)(uintptr_t)FW_HUD_BG_THEME_VA;
    if (disp == 2u) {
        return; /* Info display screen, not Live View */
    }
    /* Views 0x15=Photo LCD, 0x16=Photo EVF, 0x17=Video LCD, 0x18=Video EVF */
    uint32_t is_video = (view_id == 0x17u || view_id == 0x18u) ? 1u : 0u;
    uint32_t is_evf = (disp == 1u || view_id == 0x16u || view_id == 0x18u) ? 1u : 0u;
    fg_render_now(mode, is_video, is_evf);
    OSD_FLUSH(is_evf);
}
