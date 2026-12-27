/* Z50II C1.03 强制电子快门。
 *
 * 打开后按原厂隐藏 d6 路径写入电子快门设置：
 *   0x0600058B = 2，0x06001526 = 0。
 * 关闭后恢复开启前保存的原厂值。不改静音位，不改 0x02001BBA。
 */
#include "force_es.h"
#include "fw_api.h"
#include "z502_gate.h"
#include "z502_persist.h"

#define FORCE_ES_MODE_ELECTRONIC  2u
#define FORCE_ES_D6_TYPE_FOR_ES   0u
#define FORCE_ES_VALUE_MAX        2u

static void force_es_dmb(void) {
#if defined(__aarch64__)
    __asm__ volatile("dmb ishst" ::: "memory");
#else
    __asm__ volatile("" ::: "memory");
#endif
}

static unsigned int force_es_clamp(unsigned int v) {
    return (v > FORCE_ES_VALUE_MAX) ? 0u : v;
}

/** 读取当前是否打开强制电子快门；持久化无效时视为关闭。 */
unsigned int z502_force_es_is_enabled(void) {
    return z502_persist_get_field_w4(Z502_PERSIST_W4_FORCE_ES_SHIFT,
                                     Z502_PERSIST_W4_FORCE_ES_MASK, 0u) ? 1u : 0u;
}

unsigned int z502_force_es_menu_get(void) {
    return z502_force_es_is_enabled();
}

static void force_es_save_stock_if_needed(void) {
    unsigned int saved = z502_persist_get_field_w4(Z502_PERSIST_W4_FORCE_ES_SAVED_SHIFT,
                                                   Z502_PERSIST_W4_FORCE_ES_SAVED_MASK, 0u);
    volatile unsigned int *p_es = (volatile unsigned int *)(unsigned long)FW_PROP_ES_MODE_VA;
    volatile unsigned int *p_d6 = (volatile unsigned int *)(unsigned long)FW_PROP_D6_SHUTTER_VA;
    if (saved != 0u) {
        return;
    }
    /* 首次打开时记下用户原来的 d6 值，关闭后按原值恢复。 */
    z502_persist_set_field_w4(Z502_PERSIST_W4_SAVE_ES_MODE_SHIFT,
                              Z502_PERSIST_W4_SAVE_ES_MODE_MASK,
                              force_es_clamp(*p_es));
    z502_persist_set_field_w4(Z502_PERSIST_W4_SAVE_D6_TYPE_SHIFT,
                              Z502_PERSIST_W4_SAVE_D6_TYPE_MASK,
                              force_es_clamp(*p_d6));
    z502_persist_set_field_w4(Z502_PERSIST_W4_FORCE_ES_SAVED_SHIFT,
                              Z502_PERSIST_W4_FORCE_ES_SAVED_MASK, 1u);
}

static void force_es_apply_stock_electronic(void) {
    volatile unsigned int *p_es = (volatile unsigned int *)(unsigned long)FW_PROP_ES_MODE_VA;
    volatile unsigned int *p_d6 = (volatile unsigned int *)(unsigned long)FW_PROP_D6_SHUTTER_VA;
    if (*p_es != FORCE_ES_MODE_ELECTRONIC) {
        *p_es = FORCE_ES_MODE_ELECTRONIC;
    }
    if (*p_d6 != FORCE_ES_D6_TYPE_FOR_ES) {
        *p_d6 = FORCE_ES_D6_TYPE_FOR_ES;
    }
    force_es_dmb();
}

static void force_es_restore_stock(void) {
    unsigned int saved = z502_persist_get_field_w4(Z502_PERSIST_W4_FORCE_ES_SAVED_SHIFT,
                                                   Z502_PERSIST_W4_FORCE_ES_SAVED_MASK, 0u);
    volatile unsigned int *p_es = (volatile unsigned int *)(unsigned long)FW_PROP_ES_MODE_VA;
    volatile unsigned int *p_d6 = (volatile unsigned int *)(unsigned long)FW_PROP_D6_SHUTTER_VA;
    unsigned int es_mode;
    unsigned int d6_type;
    if (saved == 0u) {
        return;
    }
    es_mode = force_es_clamp(z502_persist_get_field_w4(Z502_PERSIST_W4_SAVE_ES_MODE_SHIFT,
                                                       Z502_PERSIST_W4_SAVE_ES_MODE_MASK, 0u));
    d6_type = force_es_clamp(z502_persist_get_field_w4(Z502_PERSIST_W4_SAVE_D6_TYPE_SHIFT,
                                                       Z502_PERSIST_W4_SAVE_D6_TYPE_MASK, 0u));
    *p_es = es_mode;
    *p_d6 = d6_type;
    z502_persist_set_field_w4(Z502_PERSIST_W4_FORCE_ES_SAVED_SHIFT,
                              Z502_PERSIST_W4_FORCE_ES_SAVED_MASK, 0u);
    force_es_dmb();
}

void z502_force_es_menu_pick(unsigned int idx) {
    unsigned int on = (idx != 0u) ? 1u : 0u;
    z502_persist_set_field_w4(Z502_PERSIST_W4_FORCE_ES_SHIFT,
                              Z502_PERSIST_W4_FORCE_ES_MASK, on);
    if (on != 0u) {
        force_es_save_stock_if_needed();
        force_es_apply_stock_electronic();
    } else {
        force_es_restore_stock();
    }
}

/** 周期保持强制电子快门设置；关闭后若仍留有备份则恢复原厂 d6。 */
void z502_force_es_tick(void) {
    if (!z502_gate_allows_features()) {
        return;
    }
    if (z502_force_es_is_enabled() != 0u) {
        force_es_save_stock_if_needed();
        force_es_apply_stock_electronic();
        return;
    }
    force_es_restore_stock();
}
