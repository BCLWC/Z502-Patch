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

/* Dynamic text slots reserved strictly below z502_menu_kit (270..299) and well
 * above stock fwver_entry's 0..24 range (and spare RAM slots 192..195). */
#define Z502_FWVER_SLOT_BADGE 268u
#define Z502_FWVER_SLOT_TEXT  269u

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
    fwver_show_widget(
        wlist,
        FW_FWVER_TEXT_WID,
        Z502_FWVER_STATIC_TAG,
        Z502_FWVER_SLOT_TEXT,
        FW_FWVER_STYLE_TEXT,
        FW_FWVER_COLOR_WHITE,
        FW_FWVER_COLOR_BLACK
    );
    return ret;
}
