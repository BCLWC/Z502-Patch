/* z502-patch — Smooth Battery Percentage & Five-Bar HUD (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 * Ported from hardware-verified Z50II C1.03 battery v18 (all 4 photo/video
 * LCD/EVF views 0x15..0x18) with collision-free TEXT_INIT slots 0x12A/0x12B
 * (298/299) and native Setup Menu (0x297 -> 0x2D5) Charge(%)/Bars selector.
 *
 * Charge(%) mode draws the smoothed percentage text in the stock battery widget.
 * Bars mode clears that text widget and paints a bordered battery icon directly
 * on the hardware OSD overlay. The icon right edge aligns with the stock i-key
 * HUD widget right edge (64x48 at 652..716 on view 0x15, also the battery item
 * x1), since the battery item rectangle is 88 px wide and left-padded. Normal
 * foreground is white with transparent empty cells; below 6500 mV the
 * foreground pulses red/white.
 */
#include <stddef.h>
#include "battery_pct.h"
#include "z502_persist.h"

/* EN-EL25a loaded-voltage curve for Z50II live view, 5% steps.
 * 100% sits near 8.20 V because live view sags below the 8.40 V rest voltage.
 * Mid-range spacing is wider than the old 10% table so 50%~70% no longer jumps. */
static const uint16_t k_z502_batt_lut_mv[21] = {
    6150u, 6380u, 6580u, 6760u, 6920u, 7050u, 7160u, 7250u, 7330u, 7400u, 7460u,
    7520u, 7580u, 7640u, 7700u, 7760u, 7830u, 7900u, 7980u, 8080u, 8200u
};

typedef void (*hud_text_draw_fn_t)(uint32_t group, uint32_t view_id,
                                   uint32_t item_idx, const char *text,
                                   uint32_t color);
typedef void (*osd_draw_rect_fn_t)(const int16_t rect[4], uint32_t color);
typedef void (*osd_flush_fn_t)(uint32_t is_evf);

#define HUD_TEXT_DRAW ((hud_text_draw_fn_t)(uintptr_t)FW_FN_HUD_TEXT_DRAW)
#define OSD_DRAW_RECT ((osd_draw_rect_fn_t)(uintptr_t)FW_FN_OSD_DRAW_RECT)
#define OSD_FLUSH     ((osd_flush_fn_t)(uintptr_t)FW_FN_OSD_FLUSH)

#define BATT_BARS_COUNT       5u
#define BATT_BAR_W            8   /* 单格竖条宽度（px），与百分比及 i 键宽度协调 */
#define BATT_BAR_H            24  /* 单格竖条高度（px） */
#define BATT_BAR_GAP          3   /* 竖条间距（px），5 格总宽 52 px */
#define BATT_BAR_TOTAL_W      ((int32_t)BATT_BARS_COUNT * BATT_BAR_W + \
                               ((int32_t)BATT_BARS_COUNT - 1) * BATT_BAR_GAP)
#define BATT_FRAME_BORDER     2   /* 外框线宽（px） */
#define BATT_FRAME_GAP        1   /* 外框内沿与竖条间距（px） */
#define BATT_NUB_W            3   /* 正极凸起宽度（px） */
#define BATT_NUB_H            12  /* 正极凸起高度（px） */
#define BATT_FRAME_W          (BATT_BAR_TOTAL_W + 2 * (BATT_FRAME_BORDER + BATT_FRAME_GAP))
#define BATT_FRAME_H          (BATT_BAR_H + 2 * (BATT_FRAME_BORDER + BATT_FRAME_GAP))
#define BATT_ICON_W           (BATT_FRAME_W + BATT_NUB_W)
#define BATT_ICON_H           BATT_FRAME_H
#define BATT_LOW_MV           6500u
#define BATT_LOW_COLOR        0x37u /* pure red palette index for low-voltage pulse */
#define BATT_BLINK_HALF_FRAMES 12u  /* draw calls per red/white pulse phase */

extern void z502_lens_hud_refresh(void) __attribute__((weak));
extern void z502_frame_guides_draw(uint32_t view_id) __attribute__((weak));

static inline volatile z502_batt_state_t *batt_state_ptr(void) {
    uint64_t raw = *(const volatile uint64_t *)(uintptr_t)(
        FW_STYLE_WORDS_VA + (uint64_t)FW_BATT_STATE_TEXT_SLOT * 24ull + 8ull);
    if (raw == 0ull) {
        return NULL;
    }
    return (volatile z502_batt_state_t *)(uintptr_t)((raw + 7ull) & ~7ull);
}

static uint32_t batt_load_mode_persist(void) {
    return z502_persist_get_field(
        Z502_PERSIST_BATT_MODE_SHIFT, Z502_PERSIST_BATT_MODE_MASK, Z502_BATT_MODE_PERCENT)
        ? Z502_BATT_MODE_BARS : Z502_BATT_MODE_PERCENT;
}

static uint32_t hud_theme(void) {
    return *(const volatile uint8_t *)(uintptr_t)FW_HUD_BG_THEME_VA;
}

static uint32_t pct_from_lut(uint32_t mv) {
    if (mv >= k_z502_batt_lut_mv[20]) {
        return 100u;
    }
    if (mv <= k_z502_batt_lut_mv[0]) {
        return 0u;
    }
    for (uint32_t i = 0u; i < 20u; i++) {
        uint32_t lo = k_z502_batt_lut_mv[i];
        uint32_t hi = k_z502_batt_lut_mv[i + 1u];
        if (mv < hi) {
            return i * 5u + ((mv - lo) * 5u) / (hi - lo);
        }
    }
    return 100u;
}

static void fmt_pct(char out[8], uint32_t pct) {
    out[0] = ' ';
    out[1] = ' ';
    out[2] = ' ';
    out[3] = '%';
    out[4] = '\0';
    if (pct >= 100u) {
        out[0] = '1';
        out[1] = '0';
        out[2] = '0';
        return;
    }
    uint32_t tens = pct / 10u;
    uint32_t ones = pct % 10u;
    if (tens != 0u) {
        out[1] = (char)('0' + tens);
    }
    out[2] = (char)('0' + ones);
}

static uint32_t base_hud_color(void) {
    uint32_t color = 0x3Au; /* default white */
    if (hud_theme() == 2u) {
        color = 0x1Bu; /* light info display background -> dark text */
    }
    if (*(const volatile uint8_t *)(uintptr_t)FW_HUD_WARM_MODE_VA == 1u) {
        color = 0x35u; /* warm/night display mode */
    }
    return color;
}

static uint32_t pick_hud_color(uint32_t mv) {
    uint32_t color = base_hud_color();
    if (mv < BATT_LOW_MV) {
        color = BATT_LOW_COLOR; /* critical low battery -> pure red */
    }
    return color;
}

static uint32_t pick_bars_foreground(volatile z502_batt_state_t *st, uint32_t mv) {
    uint32_t normal = base_hud_color();
    if (mv == 0u || mv >= BATT_LOW_MV) {
        if (st && st->magic == Z502_BATT_STATE_MAGIC) {
            st->blink_cnt = 0u;
        }
        return normal;
    }
    if (!st || st->magic != Z502_BATT_STATE_MAGIC) {
        return BATT_LOW_COLOR;
    }
    uint32_t phase = st->blink_cnt / BATT_BLINK_HALF_FRAMES;
    st->blink_cnt++;
    if (st->blink_cnt >= BATT_BLINK_HALF_FRAMES * 2u) {
        st->blink_cnt = 0u;
    }
    return (phase & 1u) ? normal : BATT_LOW_COLOR;
}

/* Reads the runtime battery item rectangle for the active view and theme.
 * Theme 0/1 uses the normal rect at item[2]+0x04; theme 2 uses item[2]+0x14,
 * matching stock HUD_ICON_DRAW's selection. */
static uint32_t batt_fetch_rect(uint32_t view_id, int16_t out[4]) {
    uint32_t vid = view_id & 0xFFu;
    if (vid < 0x15u || vid > 0x18u) {
        return 0u;
    }
    uint64_t view_entry = *(const volatile uint64_t *)(uintptr_t)(
        FW_HUD_VIEW_TABLE_VA + (uint64_t)vid * 8ull);
    if (view_entry == 0ull) {
        return 0u;
    }
    uint64_t items = *(const volatile uint64_t *)(uintptr_t)(view_entry + 8ull);
    if (items == 0ull) {
        return 0u;
    }
    uint32_t theme = hud_theme();
    uint64_t rect_off = 2ull * 0x50ull + ((theme == 2u) ? 0x14ull : 0x04ull);
    const volatile uint16_t *r =
        (const volatile uint16_t *)(uintptr_t)(items + rect_off);
    int32_t x0 = (int16_t)r[0];
    int32_t y0 = (int16_t)r[1];
    int32_t x1 = (int16_t)r[2];
    int32_t y1 = (int16_t)r[3];
    int32_t w = x1 - x0;
    int32_t h = y1 - y0;
    if (w < BATT_ICON_W || h < BATT_ICON_H) {
        return 0u;
    }
    out[0] = (int16_t)x0;
    out[1] = (int16_t)y0;
    out[2] = (int16_t)x1;
    out[3] = (int16_t)y1;
    return 1u;
}

static uint32_t bars_filled_from_pct(uint32_t pct) {
    if (pct > 100u) {
        pct = 100u;
    }
    return (pct + 19u) / 20u;
}

static void batt_draw_bars(uint32_t view_id, uint32_t filled, uint32_t mv) {
    int16_t area[4];
    if (!batt_fetch_rect(view_id, area)) {
        return;
    }
    int32_t area_y0 = area[1];
    int32_t area_h = (int32_t)area[3] - area_y0;
    /* 右边界与上方 i 键（64x48，右边界 x1=716）及电池项 x1 对齐；垂直居中 */
    int32_t icon_x = (int32_t)area[2] - BATT_ICON_W;
    int32_t icon_y = area_y0 + (area_h - BATT_ICON_H) / 2;
    int32_t frame_x1 = icon_x + BATT_FRAME_W;
    int32_t frame_y1 = icon_y + BATT_FRAME_H;
    volatile z502_batt_state_t *st = batt_state_ptr();
    uint32_t fg_color = pick_bars_foreground(st, mv);
    int16_t part[4];

    part[0] = (int16_t)icon_x;
    part[1] = (int16_t)icon_y;
    part[2] = (int16_t)frame_x1;
    part[3] = (int16_t)(icon_y + BATT_FRAME_BORDER);
    OSD_DRAW_RECT(part, fg_color);

    part[0] = (int16_t)icon_x;
    part[1] = (int16_t)(frame_y1 - BATT_FRAME_BORDER);
    part[2] = (int16_t)frame_x1;
    part[3] = (int16_t)frame_y1;
    OSD_DRAW_RECT(part, fg_color);

    part[0] = (int16_t)icon_x;
    part[1] = (int16_t)(icon_y + BATT_FRAME_BORDER);
    part[2] = (int16_t)(icon_x + BATT_FRAME_BORDER);
    part[3] = (int16_t)(frame_y1 - BATT_FRAME_BORDER);
    OSD_DRAW_RECT(part, fg_color);

    part[0] = (int16_t)(frame_x1 - BATT_FRAME_BORDER);
    part[1] = (int16_t)(icon_y + BATT_FRAME_BORDER);
    part[2] = (int16_t)frame_x1;
    part[3] = (int16_t)(frame_y1 - BATT_FRAME_BORDER);
    OSD_DRAW_RECT(part, fg_color);

    int32_t nub_y = icon_y + (BATT_FRAME_H - BATT_NUB_H) / 2;
    part[0] = (int16_t)frame_x1;
    part[1] = (int16_t)nub_y;
    part[2] = (int16_t)(frame_x1 + BATT_NUB_W);
    part[3] = (int16_t)(nub_y + BATT_NUB_H);
    OSD_DRAW_RECT(part, fg_color);

    int32_t x_start = icon_x + BATT_FRAME_BORDER + BATT_FRAME_GAP;
    int32_t y_start = icon_y + BATT_FRAME_BORDER + BATT_FRAME_GAP;

    for (uint32_t i = 0u; i < BATT_BARS_COUNT; i++) {
        if (i >= filled) {
            continue;
        }
        int16_t bar[4];
        int32_t bx = x_start + (int32_t)i * (BATT_BAR_W + BATT_BAR_GAP);
        bar[0] = (int16_t)bx;
        bar[1] = (int16_t)y_start;
        bar[2] = (int16_t)(bx + BATT_BAR_W);
        bar[3] = (int16_t)(y_start + BATT_BAR_H);
        OSD_DRAW_RECT(bar, fg_color);
    }
    OSD_FLUSH((hud_theme() == 1u) ? 1u : 0u);
}

uint32_t z502_battery_pct_menu_get(void) {
    volatile z502_batt_state_t *st = batt_state_ptr();
    if (st && st->magic == Z502_BATT_STATE_MAGIC && st->mode_loaded) {
        return st->mode ? Z502_BATT_MODE_BARS : Z502_BATT_MODE_PERCENT;
    }
    return batt_load_mode_persist();
}

void z502_battery_pct_menu_pick(uint32_t idx) {
    uint32_t mode = (idx != 0u) ? Z502_BATT_MODE_BARS : Z502_BATT_MODE_PERCENT;
    volatile z502_batt_state_t *st = batt_state_ptr();
    if (st && st->magic == Z502_BATT_STATE_MAGIC) {
        st->mode = mode;
        st->mode_loaded = 1u;
    }
    z502_persist_set_field(Z502_PERSIST_BATT_MODE_SHIFT, Z502_PERSIST_BATT_MODE_MASK, mode);
}

void z502_battery_pct_draw(uint32_t view_id) {
    char buf[8];
    uint32_t mv = *(const volatile uint32_t *)(uintptr_t)FW_BATT_MV_VA;
    volatile z502_batt_state_t *st = batt_state_ptr();

    uint32_t mode = Z502_BATT_MODE_PERCENT;
    if (st && st->magic == Z502_BATT_STATE_MAGIC && st->mode_loaded) {
        mode = st->mode ? Z502_BATT_MODE_BARS : Z502_BATT_MODE_PERCENT;
    } else {
        mode = batt_load_mode_persist();
    }

    if (mv == 0u || mv > 9999u) {
        if (mode == Z502_BATT_MODE_BARS) {
            HUD_TEXT_DRAW(0xCu, view_id, 2u, "", 0x3Au);
            batt_draw_bars(view_id, 0u, mv);
        } else {
            buf[0] = '-';
            buf[1] = '-';
            buf[2] = '-';
            buf[3] = '%';
            buf[4] = '\0';
            HUD_TEXT_DRAW(0xCu, view_id, 2u, buf, 0x3Au);
        }
        if (z502_lens_hud_refresh) {
            z502_lens_hud_refresh();
        }
        if (z502_frame_guides_draw) {
            z502_frame_guides_draw(view_id);
        }
        return;
    }

    uint32_t disp_pct;
    uint32_t smooth_mv = mv;

    if (!st) {
        disp_pct = pct_from_lut(mv);
    } else if (st->magic != Z502_BATT_STATE_MAGIC) {
        disp_pct        = pct_from_lut(mv);
        st->ema_mv_q8   = mv << 8;
        st->disp_pct    = disp_pct;
        st->below_cnt   = 0u;
        st->above_cnt   = 0u;
        st->mode        = mode;
        st->mode_loaded = 1u;
        st->blink_cnt   = 0u;
        st->magic       = Z502_BATT_STATE_MAGIC;
    } else {
        if (!st->mode_loaded) {
            st->mode = mode;
            st->mode_loaded = 1u;
        }
        uint32_t prev_mv = st->ema_mv_q8 >> 8;
        /* 仅大幅向上跳（如外接 USB-C 供电/充电）才立即重种；
         * 向下负载压降（连拍/对焦/防抖内阻压降）一律走慢速 EMA + 迟滞，避免 80~90% 瞬间掉到 40~50% */
        if (mv > prev_mv && (mv - prev_mv) > 500u) {
            disp_pct      = pct_from_lut(mv);
            st->ema_mv_q8 = mv << 8;
            st->disp_pct  = disp_pct;
            st->below_cnt = 0u;
            st->above_cnt = 0u;
        } else {
            int32_t ema_s = (int32_t)st->ema_mv_q8;
            int32_t target_s = (int32_t)(mv << 8);
            /* 电压回升快跟，负载压降慢跟，避免录像/连拍瞬间把百分比打下去 */
            if (target_s >= ema_s) {
                ema_s += (target_s - ema_s) >> 3;
            } else {
                ema_s += (target_s - ema_s) >> 6;
            }
            st->ema_mv_q8 = (uint32_t)ema_s;
            smooth_mv = st->ema_mv_q8 >> 8;

            uint32_t pct = pct_from_lut(smooth_mv);
            disp_pct = st->disp_pct;

            if (smooth_mv < BATT_LOW_MV) {
                if (pct < disp_pct) {
                    disp_pct = pct;
                    st->disp_pct = disp_pct;
                }
                st->below_cnt = 0u;
                st->above_cnt = 0u;
            } else if (pct < disp_pct) {
                st->below_cnt++;
                st->above_cnt = 0u;
                if (st->below_cnt >= 6u) {
                    st->below_cnt = 0u;
                    disp_pct--;
                    st->disp_pct = disp_pct;
                }
            } else if (pct > disp_pct) {
                st->below_cnt = 0u;
                st->above_cnt++;
                if ((pct - disp_pct) >= 8u && st->above_cnt >= 32u) {
                    st->above_cnt = 0u;
                    disp_pct = pct;
                    st->disp_pct = disp_pct;
                }
            } else {
                st->below_cnt = 0u;
                st->above_cnt = 0u;
            }
        }
    }

    if (mode == Z502_BATT_MODE_BARS) {
        HUD_TEXT_DRAW(0xCu, view_id, 2u, "", 0x3Au);
        batt_draw_bars(view_id, bars_filled_from_pct(disp_pct), smooth_mv);
    } else {
        fmt_pct(buf, disp_pct);
        HUD_TEXT_DRAW(0xCu, view_id, 2u, buf, pick_hud_color(smooth_mv));
    }
    if (z502_lens_hud_refresh) {
        z502_lens_hud_refresh();
    }
    if (z502_frame_guides_draw) {
        z502_frame_guides_draw(view_id);
    }
}