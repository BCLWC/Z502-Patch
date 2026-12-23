/* Nikon Z50II C1.03 verified native UI & font engine C declarations.
 *
 * Resolved at link time by z502patch/linker.py via PROVIDE(...) from
 * firmware/z50ii_c103/symbols.py (FW_FUNCS.UI_*), emitting direct 4-byte
 * AArch64 BL calls into stock firmware without indirect pointer stubs.
 */
#ifndef Z502_UI_API_H
#define Z502_UI_API_H

#include <stdint.h>
#include "fw_api.h"

/* Native menu page handlers */
extern uint64_t fw_ui_photo_entry(void *window);
extern uint64_t fw_ui_photo_refresh(void *window);
extern uint64_t fw_ui_sub_photo_entry(void *window);
extern uint64_t fw_ui_video_entry(void *window);
extern uint64_t fw_ui_video_refresh(void *window);
extern uint64_t fw_ui_sub_entry(void *window);
extern uint64_t fw_ui_custom_list_entry(void *window);
extern uint64_t fw_ui_custom_list_refresh(void *window);
extern uint64_t fw_ui_sub_custom_entry(void *window);
extern uint64_t fw_ui_setup_entry(void *window);
extern uint64_t fw_ui_setup_refresh(void *window);
extern uint64_t fw_ui_camera_sounds_entry(void *window);
extern uint64_t fw_ui_camera_sounds_refresh(void *window);
extern uint64_t fw_ui_sub_setup_entry(void *window);
extern uint64_t fw_ui_fwver_entry(void *window);

/* Core UI widget, row, cursor & property APIs */
extern int32_t  fw_ui_row_index(void *window, uint32_t item_id);
extern void     fw_ui_hide_row(void *window, uint32_t row_idx, uint32_t hide);
extern void     fw_ui_menu_set_item_disabled(void *window, uint32_t item_id, uint32_t disabled);
extern uint32_t fw_ui_prop_get(uint32_t prop_id);
extern void     fw_ui_prop_set(uint32_t prop_id, uint32_t val);
extern uint32_t fw_ui_fwver_is_update(uint32_t flag_id);
extern void    *fw_ui_row_value(void *window, uint32_t item_id, uint32_t child_wid);
extern void     fw_ui_text_store(const char *text, uint32_t slot, uint32_t style);
extern void     fw_ui_text_store_u16(const uint16_t *text_u16, uint32_t slot, uint32_t style);
extern void     fw_ui_text_store_utf8(const char *text_utf8, uint32_t slot, uint32_t style);
extern void     fw_ui_widget_set_text_mode(void *widget, uint32_t mode, uint32_t id);
extern void     fw_ui_text_bind(void *widget, uint32_t slot);
extern void    *fw_ui_widget_find(uint32_t wid, void *wlist);
extern void     fw_ui_widget_show(void *widget, uint32_t on);
extern void     fw_ui_widget_set_fg(void *widget, uint32_t idx, uint32_t color);
extern void     fw_ui_widget_set_bg(void *widget, uint32_t idx, uint32_t color);
extern void     fw_ui_widget_clear_text(void *widget);
extern void     fw_ui_row_enable(void *row, uint32_t disabled);
extern uint32_t fw_ui_entry_guard(void);
extern void     fw_ui_set_cursor(void *window, uint32_t item_id);
extern uint64_t fw_ui_set_mark(void *window, uint32_t item_id, uint32_t on);
extern uint32_t fw_ui_parent_guard(void);

/* Native language & font engine APIs */
extern uint32_t fw_ui_language(void);
extern uint64_t fw_ui_font_cache(void);
extern uint32_t fw_ui_font_face(uint32_t language, uint32_t label_id);
extern uint32_t fw_ui_font_size(uint32_t language, uint32_t label_id);
extern void     fw_ui_font_align(uint32_t language, uint32_t label_id, uint8_t *h, uint8_t *v);

#endif /* Z502_UI_API_H */
