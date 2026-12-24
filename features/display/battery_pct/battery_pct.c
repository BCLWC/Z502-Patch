/* z502-patch — Smooth Battery Percentage & Voltage HUD (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 * Ported from hardware-verified Z50II C1.03 battery v18 (all 4 photo/video
 * LCD/EVF views 0x15..0x18) with collision-free TEXT_INIT slots 0x12A/0x12B
 * (298/299) and native Setup Menu (0x297 -> 0x2D5) Percent/Voltage selector.
 */
#include <stddef.h>
#include "battery_pct.h"
#include "z502_persist.h"

/* Hardware-verified EN-EL25a / Z50II 11-point discharge curve (0..100% in 10% steps) */
static const uint16_t k_z502_batt_lut_mv[11] = {
    6020u, 6800u, 7080u, 7160u, 7230u, 7300u, 7360u, 7530u, 7710u, 7900u, 8150u
};

typedef void (*hud_text_draw_fn_t)(uint32_t group, uint32_t view_id,
                                   uint32_t item_idx, const char *text,
                                   uint32_t color);

#define HUD_TEXT_DRAW ((hud_text_draw_fn_t)(uintptr_t)FW_FN_HUD_TEXT_DRAW)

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
        ? Z502_BATT_MODE_VOLTAGE : Z502_BATT_MODE_PERCENT;
}

static uint32_t pct_from_lut(uint32_t mv) {
    if (mv >= k_z502_batt_lut_mv[10]) {
        return 100u;
    }
    if (mv <= k_z502_batt_lut_mv[0]) {
        return 0u;
    }
    for (uint32_t i = 0u; i < 10u; i++) {
        uint32_t lo = k_z502_batt_lut_mv[i];
        uint32_t hi = k_z502_batt_lut_mv[i + 1u];
        if (mv < hi) {
            return i * 10u + ((mv - lo) * 10u) / (hi - lo);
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

static void fmt_voltage(char out[8], uint32_t mv) {
    uint32_t tenths = (mv + 50u) / 100u;
    if (tenths > 99u) {
        tenths = 99u;
    }
    out[0] = (char)('0' + (tenths / 10u));
    out[1] = '.';
    out[2] = (char)('0' + (tenths % 10u));
    out[3] = 'V';
    out[4] = '\0';
}

static uint32_t pick_hud_color(uint32_t mv) {
    uint32_t color = 0x3Au; /* default white */
    if (*(const volatile uint8_t *)(uintptr_t)FW_HUD_BG_THEME_VA == 2u) {
        color = 0x1Bu; /* light info display background -> dark text */
    }
    if (*(const volatile uint8_t *)(uintptr_t)FW_HUD_WARM_MODE_VA == 1u) {
        color = 0x35u; /* warm/night display mode */
    }
    if (mv < 6500u) {
        color = 0x3Eu; /* critical low battery -> red */
    }
    return color;
}

uint32_t z502_battery_pct_menu_get(void) {
    volatile z502_batt_state_t *st = batt_state_ptr();
    if (st && st->magic == Z502_BATT_STATE_MAGIC && st->mode_loaded) {
        return st->mode ? Z502_BATT_MODE_VOLTAGE : Z502_BATT_MODE_PERCENT;
    }
    return batt_load_mode_persist();
}

void z502_battery_pct_menu_pick(uint32_t idx) {
    uint32_t mode = (idx != 0u) ? Z502_BATT_MODE_VOLTAGE : Z502_BATT_MODE_PERCENT;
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
        mode = st->mode ? Z502_BATT_MODE_VOLTAGE : Z502_BATT_MODE_PERCENT;
    } else {
        mode = batt_load_mode_persist();
    }

    if (mv == 0u || mv > 9999u) {
        buf[0] = '-';
        buf[1] = '-';
        buf[2] = '-';
        buf[3] = (mode == Z502_BATT_MODE_VOLTAGE) ? 'V' : '%';
        buf[4] = '\0';
        HUD_TEXT_DRAW(0xCu, view_id, 2u, buf, 0x3Au);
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
        st->magic       = Z502_BATT_STATE_MAGIC;
    } else {
        if (!st->mode_loaded) {
            st->mode = mode;
            st->mode_loaded = 1u;
        }
        uint32_t prev_mv = st->ema_mv_q8 >> 8;
        uint32_t delta_mv = (mv >= prev_mv) ? (mv - prev_mv) : (prev_mv - mv);
        if (delta_mv > 400u) {
            /* Large step (e.g. battery swapped across standby): re-seed immediately */
            disp_pct      = pct_from_lut(mv);
            st->ema_mv_q8 = mv << 8;
            st->disp_pct  = disp_pct;
            st->below_cnt = 0u;
            st->above_cnt = 0u;
        } else {
            int32_t ema_s = (int32_t)st->ema_mv_q8;
            int32_t target_s = (int32_t)(mv << 8);
            ema_s += (target_s - ema_s) >> 5;
            st->ema_mv_q8 = (uint32_t)ema_s;
            smooth_mv = st->ema_mv_q8 >> 8;

            uint32_t pct = pct_from_lut(smooth_mv);
            disp_pct = st->disp_pct;

            if (mv < 6500u) {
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

    if (mode == Z502_BATT_MODE_VOLTAGE) {
        fmt_voltage(buf, smooth_mv);
    } else {
        fmt_pct(buf, disp_pct);
    }
    HUD_TEXT_DRAW(0xCu, view_id, 2u, buf, pick_hud_color(mv));
    if (z502_lens_hud_refresh) {
        z502_lens_hud_refresh();
    }
    if (z502_frame_guides_draw) {
        z502_frame_guides_draw(view_id);
    }
}
