/* z502-patch — Live Lens Focal Length & Focus Distance HUD (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss, integer-only).
 *
 * Reads verified Live View shooting info at FW_LV_INFO_BASE_VA (0x0A03413BB8):
 *   - +0x316 (u8):  alt focal length flag (if !=0 -> +0x318 u32, else +0x58 u32, 0.1 mm)
 *   - +0x320 (s32): live focus distance in millimeters
 *   - +0x3C1 (u8):  infinity focus flag (==1 -> "INF")
 *
 * Renders into Nikon's native view 0x3B focal-length HUD slot via HUD_TEXT_DRAW
 * (0x4042B620) — 100% null-safe when view 0x3B is hidden, zero flicker.
 * Persisted in Word3 (0x0F2C) bits 9..10.
 */
#include "lens_hud.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void (*hud_text_draw_fn_t)(uint32_t group, uint32_t view_id,
                                   uint32_t item_idx, const char *text,
                                   uint32_t color);

#define HUD_TEXT_DRAW ((hud_text_draw_fn_t)(uintptr_t)FW_FN_HUD_TEXT_DRAW)

static uint32_t lens_hud_get_mode(void) {
    uint32_t m = z502_persist_get_field_w3(
        Z502_PERSIST_W3_LENS_HUD_SHIFT,
        Z502_PERSIST_W3_LENS_HUD_MASK,
        Z502_LENS_HUD_OFF);
    return (m <= Z502_LENS_HUD_MODE_MAX) ? m : Z502_LENS_HUD_OFF;
}

static uint32_t append_u32(char *out, uint32_t pos, uint32_t cap, uint32_t val) {
    char rev[12];
    uint32_t r = 0u;
    if (val == 0u) {
        rev[r++] = '0';
    } else {
        while (val > 0u && r < 10u) {
            rev[r++] = (char)('0' + (val % 10u));
            val /= 10u;
        }
    }
    while (r > 0u && pos + 1u < cap) {
        out[pos++] = rev[--r];
    }
    return pos;
}

static uint32_t append_str(char *out, uint32_t pos, uint32_t cap, const char *s) {
    while (*s != '\0' && pos + 1u < cap) {
        out[pos++] = *s++;
    }
    return pos;
}

static uint32_t fmt_focal(char *out, uint32_t pos, uint32_t cap) {
    uint8_t use_alt = *(const volatile uint8_t *)(uintptr_t)(FW_LV_INFO_BASE_VA + 0x316ull);
    uint32_t focal_10 = use_alt
        ? *(const volatile uint32_t *)(uintptr_t)(FW_LV_INFO_BASE_VA + 0x318ull)
        : *(const volatile uint32_t *)(uintptr_t)(FW_LV_INFO_BASE_VA + 0x58ull);

    if (focal_10 == 0u || focal_10 > 99990u) {
        return append_str(out, pos, cap, "--mm");
    }
    uint32_t whole = focal_10 / 10u;
    uint32_t frac = focal_10 % 10u;
    pos = append_u32(out, pos, cap, whole);
    if (frac != 0u && pos + 2u < cap) {
        out[pos++] = '.';
        out[pos++] = (char)('0' + frac);
    }
    return append_str(out, pos, cap, "mm");
}

static uint32_t fmt_distance(char *out, uint32_t pos, uint32_t cap) {
    uint8_t is_inf = *(const volatile uint8_t *)(uintptr_t)(FW_LV_INFO_BASE_VA + 0x3C1ull);
    int32_t dist_mm = *(const volatile int32_t *)(uintptr_t)(FW_LV_INFO_BASE_VA + 0x320ull);

    if (is_inf == 1u || dist_mm >= 100000 || dist_mm < 0) {
        return append_str(out, pos, cap, "INF");
    }
    if (dist_mm == 0) {
        return append_str(out, pos, cap, "--m");
    }
    uint32_t mm = (uint32_t)dist_mm;
    if (mm < 1000u) {
        /* 0.XXm (2 decimals for close-up < 1 m) */
        uint32_t cm = (mm + 5u) / 10u;
        if (cm >= 100u) {
            return append_str(out, pos, cap, "1.0m");
        }
        pos = append_str(out, pos, cap, "0.");
        if (pos + 2u < cap) {
            out[pos++] = (char)('0' + (cm / 10u));
            out[pos++] = (char)('0' + (cm % 10u));
        }
        return append_str(out, pos, cap, "m");
    }
    if (mm < 10000u) {
        /* X.Ym (1 decimal for 1..9.9 m) */
        uint32_t dm = (mm + 50u) / 100u;
        pos = append_u32(out, pos, cap, dm / 10u);
        if (pos + 2u < cap) {
            out[pos++] = '.';
            out[pos++] = (char)('0' + (dm % 10u));
        }
        return append_str(out, pos, cap, "m");
    }
    /* Integer meters for >= 10 m */
    uint32_t m = (mm + 500u) / 1000u;
    pos = append_u32(out, pos, cap, m);
    return append_str(out, pos, cap, "m");
}

static void lens_hud_format(char out[24], uint32_t mode) {
    uint32_t pos = 0u;
    if (mode == Z502_LENS_HUD_FOCAL) {
        pos = fmt_focal(out, pos, 24u);
    } else if (mode == Z502_LENS_HUD_DIST) {
        pos = fmt_distance(out, pos, 24u);
    } else {
        pos = fmt_focal(out, pos, 24u);
        pos = append_str(out, pos, 24u, " ");
        pos = fmt_distance(out, pos, 24u);
    }
    out[pos] = '\0';
}

static uint32_t lens_hud_color(void) {
    uint32_t color = 0x3Au;
    if (*(const volatile uint8_t *)(uintptr_t)FW_HUD_BG_THEME_VA == 2u) {
        color = 0x1Bu;
    }
    if (*(const volatile uint8_t *)(uintptr_t)FW_HUD_WARM_MODE_VA == 1u) {
        color = 0x35u;
    }
    return color;
}

__attribute__((used))
uint32_t z502_lens_hud_menu_get(void) {
    return lens_hud_get_mode();
}

__attribute__((used))
void z502_lens_hud_menu_pick(uint32_t idx) {
    if (idx > Z502_LENS_HUD_MODE_MAX) {
        idx = Z502_LENS_HUD_OFF;
    }
    z502_persist_set_field_w3(
        Z502_PERSIST_W3_LENS_HUD_SHIFT,
        Z502_PERSIST_W3_LENS_HUD_MASK,
        idx);
}

__attribute__((used))
void z502_lens_hud_draw_hook(uint32_t group, uint32_t view_id,
                             uint32_t item_idx, const char *stock_text,
                             uint32_t color) {
    uint32_t mode = lens_hud_get_mode();
    if (mode == Z502_LENS_HUD_OFF || !z502_gate_allows_features()) {
        HUD_TEXT_DRAW(group, view_id, item_idx, stock_text, color);
        return;
    }
    char buf[24];
    lens_hud_format(buf, mode);
    HUD_TEXT_DRAW(group, view_id, item_idx, buf, color);
}

__attribute__((used))
void z502_lens_hud_refresh(void) {
    uint32_t mode = lens_hud_get_mode();
    if (mode == Z502_LENS_HUD_OFF || !z502_gate_allows_features()) {
        return;
    }
    /* Skip Info display screen (theme == 2) */
    if (*(const volatile uint8_t *)(uintptr_t)FW_HUD_BG_THEME_VA == 2u) {
        return;
    }
    char buf[24];
    lens_hud_format(buf, mode);
    HUD_TEXT_DRAW(0x15u, 0x3Bu, 0u, buf, lens_hud_color());
}
