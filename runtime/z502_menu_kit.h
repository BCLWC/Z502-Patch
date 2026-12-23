#ifndef Z502_MENU_KIT_H
#define Z502_MENU_KIT_H

#include <stddef.h>
#include <stdint.h>
#include "fw_api.h"
#include "z502_ui_api.h"

/* Menu item kinds */
#define Z502_MENU_KIND_CHOICE       0u
#define Z502_MENU_KIND_TOGGLE       1u

/* Target native Nikon menu pages */
#define Z502_MENU_TARGET_PHOTO      0u /* Photo Shooting Menu (0x01A) */
#define Z502_MENU_TARGET_VIDEO      1u /* Video Recording Menu (0x105) */
#define Z502_MENU_TARGET_SETUP      2u /* Setup Menu (0x297) */
#define Z502_MENU_TARGET_CUSTOM     3u /* Custom Settings Menu a..g (0x18A) */
#define Z502_MENU_TARGET_CAM_SOUNDS 4u /* Setup -> Camera Sounds (0x2D3) */
#define Z502_MENU_TARGET_COUNT      5u

/* Domain-isolated leaf sub-page domains (sidebar icon follows Page ID range) */
#define Z502_SUB_DOMAIN_PHOTO       0u /* 0x0BC */
#define Z502_SUB_DOMAIN_VIDEO       1u /* 0x114 (canonical clean list layout) */
#define Z502_SUB_DOMAIN_CUSTOM      2u /* 0x23F */
#define Z502_SUB_DOMAIN_SETUP       3u /* 0x2D5 */
#define Z502_SUB_DOMAIN_COUNT       4u

#define Z502_MENU_STATE_MAGIC       0x5A35304Du /* "Z50M" */

/* Nikon UI navigation context passed to transition & OK handlers */
struct z502_nav {
    void *window;
};

/* Static read-only descriptor generated per MenuItemSpec in gen/z502_menu_gen.h */
typedef struct z502_menu_item_desc {
    const char         *title;
    const char         *title_zh;
    const char *const  *options;
    const char *const  *options_zh;
    const char *const  *short_options;
    const char *const  *short_options_zh;
    uint32_t            option_count;
    uint32_t            kind;
    uint32_t            target;
    uint32_t            sub_domain;
    uint32_t            parent_item_id;
    uint32_t            opt_item_base;
    uint32_t            label_slot;
    uint32_t            value_slot;
    const uint32_t    (*sub_items)[11];
    const uint64_t     *sub_events;
    uint32_t          (*get_value)(void);
    void              (*on_pick)(uint32_t idx);
    void              (*on_open)(void);
    uint32_t          (*get_option_count)(void);
    uint32_t          (*is_visible)(void);
    const char       *(*get_option_label)(uint32_t idx);
    const char       *(*get_short_label)(uint32_t idx);
    void              (*on_parent_refresh)(void *window);
} z502_menu_item_desc_t;

/* Runtime diagnostic state kept in TEXT_INIT spare slots 0xC2+0xC3 (48 B, wiped at boot) */
typedef struct z502_menu_state {
    uint32_t magic;             /* +0x00: Z502_MENU_STATE_MAGIC */
    uint32_t parent_entry_cnt;  /* +0x04 */
    uint32_t parent_refresh_cnt;/* +0x08 */
    uint32_t open_custom_cnt;   /* +0x0C */
    uint32_t sub_entry_cnt;     /* +0x10 */
    uint32_t pick_cnt;          /* +0x14 */
    uint32_t active_custom_idx; /* +0x18: 0xFFFFFFFF when stock */
    uint32_t last_picked_item;  /* +0x1C */
    uint32_t last_picked_row;   /* +0x20 */
    uint32_t font_apply_cnt;    /* +0x24 */
    uint32_t reserved[2];       /* +0x28..+0x2F */
} z502_menu_state_t;

_Static_assert(sizeof(z502_menu_state_t) == FW_MENU_STATE_SIZE,
               "z502_menu_state_t size must match FW_MENU_STATE_SIZE");
_Static_assert(((FW_MENU_FONT_REC_VA - FW_FONT_CACHE_VA) & 15u) == 0u,
               "FW_MENU_FONT_REC_VA must be 16-byte aligned relative to FW_FONT_CACHE_VA");
_Static_assert(FW_MENU_FONT_REC_VA > FW_FONT_CACHE_VA,
               "FW_MENU_FONT_REC_VA must lie above FW_FONT_CACHE_VA");

static inline volatile z502_menu_state_t *z502_menu_state(void) {
    return (volatile z502_menu_state_t *)(uintptr_t)FW_MENU_STATE_VA;
}

void z502_menu_apply_font_slot(uint32_t slot);
void z502_menu_set_label(const char *text, uint32_t slot);
void z502_menu_set_value(const char *short_text, uint32_t slot);
void z502_menu_refresh_all_texts(void);

#endif /* Z502_MENU_KIT_H */
