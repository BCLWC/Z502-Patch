/* z502-patch — Generic Native Multi-Domain Menu Kit (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 * Ported from z52-patch's z52_menu_kit.c with Z50II-verified descriptors,
 * widget IDs (0x07FB title, 0x4AB0 value, 0x4AB4 badge), Latin font slot
 * alignment (FW_MENU_FONT_REC_VA = 0x0A0340BF98), and 0x0A0340BFA8 state RAM.
 */
#include "z502_menu_kit.h"

#define Z502_FN(f) ((uint64_t)(uintptr_t)(f))

static inline void menu_dmb(void) {
#if defined(__aarch64__)
    __asm__ volatile("dmb ishst" ::: "memory");
#else
    __asm__ volatile("" ::: "memory");
#endif
}

static void menu_init_state_if_needed(void) {
    volatile z502_menu_state_t *st = z502_menu_state();
    if (st->magic == Z502_MENU_STATE_MAGIC) {
        return;
    }
    st->parent_entry_cnt   = 0u;
    st->parent_refresh_cnt = 0u;
    st->open_custom_cnt    = 0u;
    st->sub_entry_cnt      = 0u;
    st->pick_cnt           = 0u;
    st->active_custom_idx  = 0xFFFFFFFFu;
    st->last_picked_item   = 0xFFFFFFFFu;
    st->last_picked_row    = 0xFFFFFFFFu;
    st->font_apply_cnt     = 0u;
    st->reserved[0]        = 0u;
    st->reserved[1]        = 0u;
    menu_dmb();
    st->magic = Z502_MENU_STATE_MAGIC;
}

/* Internal generic dispatchers invoked by generated trampolines in z502_menu_gen.h */
static uint64_t z502_menu_parent_entry(
    void *window, uint32_t target, uint64_t (*stock_entry)(void *), uint32_t unhide_custom);
static uint64_t z502_menu_parent_refresh(
    void *window, uint32_t target, uint64_t (*stock_refresh)(void *));
static uint64_t z502_menu_sub_entry_domain(
    void *window, uint32_t sub_domain, uint64_t (*stock_entry)(void *));
static void     z502_menu_open_custom(uint32_t item_idx);
void            z502_menu_restore_stock_sub(struct z502_nav *n);
uint32_t        z502_menu_guard_custom(void);
uint32_t        z502_menu_guard_parent(void);
void            z502_menu_pick_custom(struct z502_nav *n);

#include "z502_menu_gen.h"

static const uint64_t k_sub_page_va[Z502_SUB_DOMAIN_COUNT] = {
    FW_SUB_PHOTO_PAGE_VA,   /* Z502_SUB_DOMAIN_PHOTO  (0x0BC) */
    FW_SUB_PAGE_VA,         /* Z502_SUB_DOMAIN_VIDEO  (0x114) */
    FW_SUB_CUSTOM_PAGE_VA,  /* Z502_SUB_DOMAIN_CUSTOM (0x23F) */
    FW_SUB_SETUP_PAGE_VA,   /* Z502_SUB_DOMAIN_SETUP  (0x2D5) */
};

/* Match the native Latin font face, size, and alignment of stock left-column menu labels.
 * Always queries FW_LANG_EN (1) so ASCII labels never collide with CJK glyph slots when
 * the camera UI language is Chinese or Japanese. */
__attribute__((noinline)) void z502_menu_apply_font_slot(uint32_t slot) {
    if (slot < Z502_MENU_SLOT_FONT_FIRST || slot > Z502_MENU_SLOT_FONT_LAST) {
        return;
    }
    uint64_t cache  = fw_ui_font_cache();
    uint64_t record = (uint64_t)FW_MENU_FONT_REC_VA;
    if (cache != FW_FONT_CACHE_VA || record < cache ||
        ((record - cache) & 15u) != 0u || ((record - cache) >> 4) > 0x7FFFFFFFull) {
        return;
    }
    uint32_t lang = FW_LANG_EN;
    uint32_t face = fw_ui_font_face(lang, FW_MENU_REF_LABEL_ID);
    uint32_t size = fw_ui_font_size(lang, FW_MENU_REF_LABEL_ID);
    uint8_t horiz = 0u, vert = 0u;
    fw_ui_font_align(lang, FW_MENU_REF_LABEL_ID, &horiz, &vert);
    if (face >= 24u || !size || size > 64u || !horiz || vert != 100u) {
        return;
    }
    volatile uint64_t *to = (volatile uint64_t *)(uintptr_t)record;
    const volatile uint64_t *from = (const volatile uint64_t *)(uintptr_t)(cache + 4u * 16u);
    uint64_t lo = from[0];
    uint64_t hi = from[1];
    if (lo == 0ULL && hi == 0ULL) {
        return;
    }
    lo = (lo & ~0xFFFFFFull) | (uint64_t)face | ((uint64_t)size << 8) | ((uint64_t)horiz << 16);
    to[0] = lo;
    to[1] = hi;
    menu_dmb();
    *(volatile uint32_t *)(uintptr_t)(FW_STYLE_WORDS_VA + (uint64_t)slot * 24u + 16u) =
        (uint32_t)((record - cache) >> 4);
    z502_menu_state()->font_apply_cnt++;
}

void z502_menu_set_label(const char *text, uint32_t slot) {
    fw_ui_text_store(text, slot, FW_TEXT_STYLE_LABEL);
    z502_menu_apply_font_slot(slot);
}

/* Right-column parent row summary value: native style 0x46 (compact right-aligned) */
void z502_menu_set_value(const char *short_text, uint32_t slot) {
    fw_ui_text_store(short_text, slot, FW_TEXT_STYLE_VALUE);
}

static uint32_t active_option_count(const z502_menu_item_desc_t *desc) {
    uint32_t cnt = desc->get_option_count ? desc->get_option_count() : desc->option_count;
    if (cnt == 0u) cnt = 1u;
    if (cnt > desc->option_count) cnt = desc->option_count;
    return cnt;
}

static uint32_t clamped_value(const z502_menu_item_desc_t *desc) {
    uint32_t cnt = active_option_count(desc);
    uint32_t v = desc->get_value ? desc->get_value() : 0u;
    return (v < cnt) ? v : 0u;
}

void z502_menu_refresh_all_texts(void) {
    for (uint32_t i = 0u; i < Z502_MENU_ITEM_COUNT; i++) {
        const z502_menu_item_desc_t *desc = &k_z502_menu_items[i];
        uint32_t cur = clamped_value(desc);
        const char *short_txt = desc->get_short_label ? desc->get_short_label(cur) : NULL;
        if (!short_txt || short_txt[0] == '\0') {
            short_txt = desc->short_options ? desc->short_options[cur] : desc->options[cur];
        }
        z502_menu_set_label(desc->title, desc->label_slot);
        z502_menu_set_value(short_txt, desc->value_slot);
    }
}

__attribute__((noinline)) static void set_sub_descriptor_for(
    uint32_t sub_domain, uint64_t elements, uint64_t items, uint64_t events, uint16_t count, uint32_t clean_hdr) {
    if (sub_domain >= Z502_SUB_DOMAIN_COUNT) {
        return;
    }
    uint64_t page_va = k_sub_page_va[sub_domain];
    if (clean_hdr) {
        *(volatile uint64_t *)(uintptr_t)(page_va + 0x00ULL) = FW_SUB_HDR_CLEAN_LIST;
    }
    *(volatile uint64_t *)(uintptr_t)(page_va + 0x08ULL) = elements;
    *(volatile uint64_t *)(uintptr_t)(page_va + 0x10ULL) = items;
    *(volatile uint64_t *)(uintptr_t)(page_va + 0x18ULL) = events;
    if (clean_hdr) {
        *(volatile uint64_t *)(uintptr_t)(page_va + 0x20ULL) = FW_SUB_GEOM_CLEAN_20 | (uint64_t)count;
        *(volatile uint64_t *)(uintptr_t)(page_va + 0x28ULL) = FW_SUB_GEOM_CLEAN_28;
        *(volatile uint64_t *)(uintptr_t)(page_va + 0x30ULL) = FW_SUB_GEOM_CLEAN_30;
    } else {
        *(volatile uint16_t *)(uintptr_t)(page_va + 0x20ULL) = count;
    }
    menu_dmb();
}

static int find_active_custom_item_in_domain(uint32_t sub_domain) {
    if (sub_domain >= Z502_SUB_DOMAIN_COUNT) {
        return -1;
    }
    uint64_t page_va   = k_sub_page_va[sub_domain];
    uint64_t cur_items = *(volatile const uint64_t *)(uintptr_t)(page_va + 0x10ULL);
    for (uint32_t i = 0u; i < Z502_MENU_ITEM_COUNT; i++) {
        if (k_z502_menu_items[i].sub_domain == sub_domain &&
            cur_items == (uint64_t)(uintptr_t)k_z502_menu_items[i].sub_items) {
            return (int)i;
        }
    }
    return -1;
}

static void bind_target_rows(void *window, uint32_t target) {
    z502_menu_refresh_all_texts();
    for (uint32_t i = 0u; i < Z502_MENU_ITEM_COUNT; i++) {
        const z502_menu_item_desc_t *desc = &k_z502_menu_items[i];
        if (desc->target != target) {
            continue;
        }
        void *val_w = fw_ui_row_value(window, desc->parent_item_id, FW_MENU_VALUE_WIDGET);
        if (val_w) {
            fw_ui_text_bind(val_w, desc->value_slot);
        }
        if (target == Z502_MENU_TARGET_CUSTOM) {
            void *badge_w = fw_ui_row_value(window, desc->parent_item_id, FW_MENU_BADGE_WIDGET);
            if (badge_w) {
                fw_ui_widget_show(badge_w, 0u);
            }
        }
        void *row_w = fw_ui_widget_find(desc->parent_item_id, (uint8_t *)window + 0x18u);
        if (row_w) {
            fw_ui_text_bind(row_w, 0u);
            fw_ui_text_bind(row_w, desc->label_slot);
            fw_ui_row_enable(row_w, 0u);
        }
        if (desc->on_parent_refresh) {
            desc->on_parent_refresh(window);
        }
    }
}

static void sync_target_visibility(void *window, uint32_t target, uint32_t unhide_default) {
    for (uint32_t i = 0u; i < Z502_MENU_ITEM_COUNT; i++) {
        const z502_menu_item_desc_t *desc = &k_z502_menu_items[i];
        if (desc->target != target) {
            continue;
        }
        if (!unhide_default && !desc->is_visible) {
            continue;
        }
        int32_t ridx = fw_ui_row_index(window, desc->parent_item_id);
        if (ridx >= 0) {
            uint32_t visible = desc->is_visible ? (desc->is_visible() != 0u ? 1u : 0u) : 1u;
            fw_ui_hide_row(window, (uint32_t)ridx, visible ? 0u : 1u);
        }
    }
}

static uint64_t z502_menu_parent_entry(
    void *window, uint32_t target, uint64_t (*stock_entry)(void *), uint32_t unhide_custom) {
    menu_init_state_if_needed();
    z502_menu_state()->parent_entry_cnt++;
    z502_menu_refresh_all_texts();
    uint64_t ret = stock_entry ? stock_entry(window) : 0ULL;
    sync_target_visibility(window, target, unhide_custom);
    bind_target_rows(window, target);
    return ret;
}

static uint64_t z502_menu_parent_refresh(
    void *window, uint32_t target, uint64_t (*stock_refresh)(void *)) {
    menu_init_state_if_needed();
    uint64_t ret = stock_refresh ? stock_refresh(window) : 0ULL;
    z502_menu_state()->parent_refresh_cnt++;
    sync_target_visibility(window, target, 0u);
    bind_target_rows(window, target);
    return ret;
}

static uint64_t z502_menu_sub_entry_domain(
    void *window, uint32_t sub_domain, uint64_t (*stock_entry)(void *)) {
    menu_init_state_if_needed();
    int idx = find_active_custom_item_in_domain(sub_domain);
    if (idx < 0) {
        return stock_entry ? stock_entry(window) : 0ULL;
    }
    const z502_menu_item_desc_t *desc = &k_z502_menu_items[(uint32_t)idx];
    z502_menu_state()->sub_entry_cnt++;

    fw_ui_text_store(desc->title, Z502_SLOT_SUB_TITLE, FW_TEXT_STYLE_TITLE);
    void *title = fw_ui_widget_find(FW_MENU_TITLE_WIDGET, (uint8_t *)window + 0x18u);
    if (title) {
        fw_ui_text_bind(title, Z502_SLOT_SUB_TITLE);
        fw_ui_widget_show(title, 1u);
    }
    uint32_t active_id = desc->opt_item_base + clamped_value(desc);
    if (fw_ui_entry_guard() != 1u) {
        uint64_t w = (uint64_t)(uintptr_t)window;
        *(volatile uint16_t *)(uintptr_t)(w + 0x32u) = 0u;
        *(volatile uint16_t *)(uintptr_t)(w + 0x58u) = 0u;
        fw_ui_set_cursor(window, active_id);
    }
    return fw_ui_set_mark(window, active_id, 1u);
}

/* Restore stock Video sub-page 0x114 descriptor if the stock row is ever opened */
__attribute__((used))
void z502_menu_restore_stock_sub(struct z502_nav *n) {
    (void)n;
    menu_init_state_if_needed();
    z502_menu_state()->active_custom_idx = 0xFFFFFFFFu;
    set_sub_descriptor_for(
        Z502_SUB_DOMAIN_VIDEO,
        FW_STOCK_SUB_ELEMENTS,
        FW_STOCK_SUB_ITEMS,
        FW_STOCK_SUB_EVENTS,
        2u,
        0u
    );
}

/* Generic open callback invoked by generated z502_menu_open_item_<k> trampolines */
static void z502_menu_open_custom(uint32_t item_idx) {
    if (item_idx >= Z502_MENU_ITEM_COUNT) {
        return;
    }
    menu_init_state_if_needed();
    const z502_menu_item_desc_t *desc = &k_z502_menu_items[item_idx];
    volatile z502_menu_state_t *mst = z502_menu_state();
    mst->open_custom_cnt++;
    mst->active_custom_idx = item_idx;

    if (desc->on_open) {
        desc->on_open();
    }

    uint32_t cnt = active_option_count(desc);
    set_sub_descriptor_for(
        desc->sub_domain,
        (uint64_t)(uintptr_t)z502_menu_sub_elements,
        (uint64_t)(uintptr_t)desc->sub_items,
        (uint64_t)(uintptr_t)desc->sub_events,
        (uint16_t)cnt,
        1u
    );
    for (uint32_t i = 0u; i < cnt; i++) {
        const char *lbl = desc->get_option_label ? desc->get_option_label(i) : NULL;
        if (!lbl || lbl[0] == '\0') {
            lbl = desc->options[i];
        }
        z502_menu_set_label(lbl, Z502_SLOT_SUB_OPT_BASE + i);
    }
}

__attribute__((used))
uint32_t z502_menu_guard_custom(void) {
    return 1u;
}

__attribute__((used))
uint32_t z502_menu_guard_parent(void) {
    return fw_ui_parent_guard();
}

/* Shared OK handler for all domain-isolated custom leaf sub-pages */
__attribute__((used))
void z502_menu_pick_custom(struct z502_nav *n) {
    if (!n || !n->window) {
        return;
    }
    menu_init_state_if_needed();
    uint64_t w = (uint64_t)(uintptr_t)n->window;
    uint64_t page_va = *(volatile const uint64_t *)(uintptr_t)(w + 0x50u);

    int sub_domain = -1;
    for (uint32_t d = 0u; d < Z502_SUB_DOMAIN_COUNT; d++) {
        if (page_va == k_sub_page_va[d]) {
            sub_domain = (int)d;
            break;
        }
    }
    if (sub_domain < 0) {
        return;
    }
    int idx = find_active_custom_item_in_domain((uint32_t)sub_domain);
    if (idx < 0) {
        return;
    }
    const z502_menu_item_desc_t *desc = &k_z502_menu_items[(uint32_t)idx];
    uint32_t cnt = active_option_count(desc);
    if (*(volatile const uint16_t *)(uintptr_t)(page_va + 0x20ULL) != (uint16_t)cnt) {
        return;
    }
    uint32_t row = (uint32_t)*(volatile const uint16_t *)(uintptr_t)(w + 0x32u) +
                   (uint32_t)*(volatile const uint16_t *)(uintptr_t)(w + 0x58u);
    if (row >= cnt) {
        return;
    }
    if (desc->sub_items[row][6] != desc->opt_item_base + row) {
        return;
    }

    volatile z502_menu_state_t *mst = z502_menu_state();
    mst->pick_cnt++;
    mst->last_picked_item = (uint32_t)idx;
    mst->last_picked_row  = row;

    if (desc->on_pick) {
        desc->on_pick(row);
    }
    z502_menu_refresh_all_texts();
}
