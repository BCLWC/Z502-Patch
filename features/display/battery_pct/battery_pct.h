#ifndef Z502_BATTERY_PCT_H
#define Z502_BATTERY_PCT_H

#include <stdint.h>
#include "fw_api.h"

/* Smoothing & display mode state stored inside TEXT_INIT slot 0x12A (298),
 * 8-byte aligned inside its 51-byte buffer (zero overlap with 0xC0..0xC3). */
#define Z502_BATT_STATE_MAGIC 0x5A424154u /* "ZBAT" */

enum {
    Z502_BATT_MODE_PERCENT = 0u, /* default: smooth % (e.g. " 85%", "100%") */
    Z502_BATT_MODE_BARS = 1u,    /* five-bar OSD battery gauge (white foreground, transparent empty cells, low-voltage red pulse) */
};

typedef struct {
    uint32_t magic;
    uint32_t ema_mv_q8;   /* Q24.8 smoothed millivolts */
    uint32_t disp_pct;    /* hysteresis-smoothed percentage 0..100 */
    uint32_t below_cnt;   /* consecutive samples below disp_pct */
    uint32_t above_cnt;   /* consecutive samples >= disp_pct + 8 */
    uint32_t mode;        /* Z502_BATT_MODE_* */
    uint32_t mode_loaded; /* 1 once synced from 0x0F0B */
    uint32_t blink_cnt;   /* Bars-mode low-voltage pulse draw counter */
} z502_batt_state_t;

_Static_assert(sizeof(z502_batt_state_t) == 32u, "z502_batt_state_t size");
_Static_assert(sizeof(z502_batt_state_t) <= 44u, "fits aligned inside 51B TEXT_INIT slot 0x12A");

/* Direct-BL replacement for HUD_ICON_DRAW (0x4041F6C4) on views 0x15..0x18 */
void     z502_battery_pct_draw(uint32_t view_id);

/* Native Setup Menu (0x297 -> 0x2D5) callbacks */
uint32_t z502_battery_pct_menu_get(void);
void     z502_battery_pct_menu_pick(uint32_t idx);

#endif /* Z502_BATTERY_PCT_H */
