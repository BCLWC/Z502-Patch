/* z502-patch — Firmware Version page (0x2EB) bottom-row status line.
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 * Hooks 0x2EB's .data entry handler pointer (FW_FWVER_ENTRY_PTR_VA = 0x0A028EFAD0)
 * directly in EG without using any .text BL hook site.
 */
#include "z502_fwver.h"
#include "z502_gate.h"
#include "z502_ui_api.h"

#if defined(__has_include)
#  if __has_include("z502_fwver_meta.h")
#    include "z502_fwver_meta.h"
#  endif
#endif

#ifndef Z502_FWVER_STATIC_TAG
#  define Z502_FWVER_STATIC_TAG "Z502 C1.03 Static"
#endif

/* Dynamic text slots dedicated to 0x2EB (strictly above z502_menu_kit's
 * 240..293 pool and below gyro/face/battery 296..299 — zero collisions). */
#define Z502_FWVER_SLOT_BADGE FW_FWVER_BADGE_TEXT_SLOT
#define Z502_FWVER_SLOT_TEXT  FW_FWVER_TEXT_SLOT

typedef uint32_t (*z502_cam_info_get_fn)(uint32_t id);

static void fwver_format_status(char out[48]) {
    const char *tag = Z502_FWVER_STATIC_TAG;
    uint32_t n = 0u;
    while (tag[n] != '\0' && n < 24u) {
        out[n] = tag[n];
        ++n;
    }

    z502_cam_info_get_fn get_info = (z502_cam_info_get_fn)(uintptr_t)FW_FN_CAM_INFO_GET;
    uint32_t sc = get_info(FW_CAM_INFO_SHUTTER_COUNT);
    if (sc != 0x80000000u && sc < 100000000u) {
        /* Append " | SC: <decimal>" (fits easily in 416px wide widget 0x105A) */
        static const char k_sep[] = " | SC:";
        uint32_t i;
        for (i = 0u; k_sep[i] != '\0' && n < 36u; ++i) {
            out[n++] = k_sep[i];
        }
        char rev[12];
        uint32_t r = 0u;
        if (sc == 0u) {
            rev[r++] = '0';
        } else {
            while (sc > 0u && r < 10u) {
                rev[r++] = (char)('0' + (sc % 10u));
                sc /= 10u;
            }
        }
        while (r > 0u && n < 47u) {
            out[n++] = rev[--r];
        }
    }
    out[n] = '\0';
}

static void fwver_show_widget(
    void *wlist,
    uint32_t wid,
    const char *text,
    uint32_t slot,
    uint32_t style,
    uint32_t fg,
    uint32_t bg) {
    void *w = fw_ui_widget_find(wid, wlist);
    if (!w) {
        return;
    }
    fw_ui_text_store(text, slot, style);
    fw_ui_text_bind(w, slot);
    fw_ui_widget_set_fg(w, 0u, fg);
    fw_ui_widget_set_bg(w, 0u, bg);
    fw_ui_widget_show(w, 1u);
}

__attribute__((used))
uint64_t z502_fwver_entry(void *window) {
    uint64_t ret = fw_ui_fwver_entry(window);
    if (!window) {
        return ret;
    }
    if (!z502_gate_allows_features()) {
        return ret;
    }

    /* Preserve official SD firmware-update confirmation screen untouched */
    if (fw_ui_fwver_is_update(FW_FWVER_PROP_UPDATE) != 0u) {
        return ret;
    }

    void *wlist = (uint8_t *)window + 0x18u;
    fwver_show_widget(
        wlist,
        FW_FWVER_BADGE_WID,
        "CF",
        Z502_FWVER_SLOT_BADGE,
        FW_FWVER_STYLE_BADGE,
        FW_FWVER_COLOR_BLACK,
        FW_FWVER_COLOR_WHITE
    );
    char status_line[48];
    fwver_format_status(status_line);
    fwver_show_widget(
        wlist,
        FW_FWVER_TEXT_WID,
        status_line,
        Z502_FWVER_SLOT_TEXT,
        FW_FWVER_STYLE_TEXT,
        FW_FWVER_COLOR_WHITE,
        FW_FWVER_COLOR_BLACK
    );
    return ret;
}
