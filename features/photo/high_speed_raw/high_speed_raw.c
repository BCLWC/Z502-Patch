/* z502-patch — C15/C30 14-bit TicoRAW HE High-Speed RAW Capture (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 * Ported from hardware-verified Z50II C1.03 A2 table-free 4-role pipeline
 * (z502-precapture-c103 V1.1) and integrated with z502-patch's native
 * Photo Shooting Menu (0x01A -> 0x0BC) toggle and 0x0F0B persistence.
 */
#include "high_speed_raw.h"
#include "z502_gate.h"
#include "z502_persist.h"

#define C15_MODE          6u
#define C30_MODE          3u
#define A2_RAW_MODE       1u
#define M_KIND_OK         3u
#define M_Q_OFF           0x264ull
#define M_QUAL_OFF        0x28cull
#define M_TAGD_OFF        0x2a4ull
#define M_CROPBOX_OFF     0x278ull
#define M_SEL_OFF         0x2f4ull
#define R_E_OFF           0x540ull
#define R_M_OFF           0x590ull
#define R_CNT_OFF         0x14ull
#define R_REC_OFF         0x1cull
#define REC_STRIDE        12u
#define RAW_MEMBER_ID     2u
#define E_DESC_OFF        0x30ull
#define E_WH_OFF          0x38ull
#define E_PAY_OFF         0x40ull
#define S_DESC_OFF        0x58ull
#define S_PV_FULL         0x100ull
#define S_PV_HDP          0x120ull
#define S_PV_VGA          0x140ull
#define S_SRC_FULL        0x38ull
#define S_SRC_HDP         0xa0ull
#define S_SRC_VGA         0xc0ull
#define JPEG_TYPE         1u
#define HE_NUM            30ull
#define HE_DEN            80ull
#define HE_ALIGN          (~511ull)
#define DIM_MAX           9000u
#define RAW_WRITER_MODE   1u
#define ACR_CROPBOX_VAL   0x0e8815d000080010ull

static inline uint32_t ld32(uint64_t a) { return *(volatile uint32_t *)(uintptr_t)a; }
static inline uint64_t ld64(uint64_t a) { return *(volatile uint64_t *)(uintptr_t)a; }
static inline void     st32(uint64_t a, uint32_t v) { *(volatile uint32_t *)(uintptr_t)a = v; }
static inline void     st64(uint64_t a, uint64_t v) { *(volatile uint64_t *)(uintptr_t)a = v; }

static inline void high_speed_raw_dmb(void) {
#if defined(__aarch64__)
    __asm__ volatile("dmb ishst" ::: "memory");
#else
    __asm__ volatile("" ::: "memory");
#endif
}

typedef uint64_t (*mark_fn_t)(uint64_t, uint64_t, uint64_t);
typedef uint64_t (*keep_fn_t)(uint64_t, uint64_t, uint64_t);
typedef uint64_t (*timer_fn_t)(uint64_t, uint64_t, uint64_t, uint64_t,
                               uint64_t, uint64_t, uint64_t, uint64_t);
typedef uint32_t (*pre_count_fn_t)(uint32_t);

#define STOCK_MARK      ((mark_fn_t)(uintptr_t)FW_FN_A2_STOCK_MARK)
#define STOCK_KEEP      ((keep_fn_t)(uintptr_t)FW_FN_A2_STOCK_KEEP)
#define STOCK_TIMER     ((timer_fn_t)(uintptr_t)FW_FN_A2_STOCK_TIMER)
#define STOCK_PRE_COUNT ((pre_count_fn_t)(uintptr_t)FW_FN_A2_STOCK_PRE_COUNT)

static void high_speed_raw_init_if_needed(void) {
    volatile z502_high_speed_raw_state_t *st = z502_high_speed_raw_state();
    if (st->magic == Z502_HIGH_SPEED_RAW_MAGIC) {
        return;
    }
    uint32_t cfg = z502_persist_get_field(
        Z502_PERSIST_HIGH_SPEED_RAW_CFG_SHIFT, Z502_PERSIST_HIGH_SPEED_RAW_CFG_MASK, 0u);
    uint32_t en = 0u; /* default OFF until user explicitly toggles ON */
    if (cfg != 0u) {
        en = z502_persist_get_field(
            Z502_PERSIST_HIGH_SPEED_RAW_SHIFT, Z502_PERSIST_HIGH_SPEED_RAW_MASK, 0u) ? 1u : 0u;
    }
    uint32_t bmode = z502_persist_get_field_w2(
        Z502_PERSIST_W2_HIGH_SPEED_RAW_BURST_SHIFT, Z502_PERSIST_W2_HIGH_SPEED_RAW_BURST_MASK, Z502_HIGH_SPEED_RAW_BURST_STOCK);
    if (bmode >= Z502_HIGH_SPEED_RAW_BURST_COUNT) {
        bmode = Z502_HIGH_SPEED_RAW_BURST_STOCK;
    }
    st->enabled    = en;
    st->mark_cnt   = 0u;
    st->keep_cnt   = 0u;
    st->fill_cnt   = 0u;
    st->burst_mode = bmode;
    high_speed_raw_dmb();
    st->magic = Z502_HIGH_SPEED_RAW_MAGIC;
}

void z502_high_speed_raw_tick(void) {
    high_speed_raw_init_if_needed();
}

uint32_t z502_high_speed_raw_menu_get(void) {
    high_speed_raw_init_if_needed();
    return z502_high_speed_raw_state()->enabled ? 1u : 0u;
}

void z502_high_speed_raw_menu_pick(uint32_t idx) {
    high_speed_raw_init_if_needed();
    uint32_t en = (idx != 0u) ? 1u : 0u;
    z502_high_speed_raw_state()->enabled = en;
    high_speed_raw_dmb();
    z502_persist_set_field(Z502_PERSIST_HIGH_SPEED_RAW_SHIFT, Z502_PERSIST_HIGH_SPEED_RAW_MASK, en);
    z502_persist_set_field(Z502_PERSIST_HIGH_SPEED_RAW_CFG_SHIFT, Z502_PERSIST_HIGH_SPEED_RAW_CFG_MASK, 1u);
}

uint32_t z502_high_speed_raw_burst_menu_get(void) {
    high_speed_raw_init_if_needed();
    uint32_t m = z502_high_speed_raw_state()->burst_mode;
    return (m < Z502_HIGH_SPEED_RAW_BURST_COUNT) ? m : Z502_HIGH_SPEED_RAW_BURST_STOCK;
}

void z502_high_speed_raw_burst_menu_pick(uint32_t idx) {
    high_speed_raw_init_if_needed();
    uint32_t m = (idx < Z502_HIGH_SPEED_RAW_BURST_COUNT) ? idx : Z502_HIGH_SPEED_RAW_BURST_STOCK;
    z502_high_speed_raw_state()->burst_mode = m;
    high_speed_raw_dmb();
    z502_persist_set_field_w2(Z502_PERSIST_W2_HIGH_SPEED_RAW_BURST_SHIFT, Z502_PERSIST_W2_HIGH_SPEED_RAW_BURST_MASK, m);
}

/** 读取释放模式类别：单张=0，连拍（含 C15/C30）=1，自拍=4。 */
static uint32_t high_speed_raw_drive_category(void) {
    return ld32(FW_DRIVE_CATEGORY_VA);
}

static int high_speed_raw_gate_ok(void) {
    if (!z502_gate_allows_features()) {
        return 0;
    }
    high_speed_raw_init_if_needed();
    if (!z502_high_speed_raw_state()->enabled) {
        return 0;
    }
    /* HSFC 在单张/自拍会残留 3/6，先用释放模式类别限定为连拍。 */
    if (high_speed_raw_drive_category() != FW_DRIVE_CATEGORY_CONTINUOUS) {
        return 0;
    }
    uint32_t md = ld32(FW_HSFC_MODE_VA);
    return (md == C15_MODE || md == C30_MODE) ? 1 : 0;
}

static int gate_m(uint64_t m) {
    return m != 0ull && ld32(m) == M_KIND_OK;
}

/* is_marked(R): M valid, M kind 3, M+0x28c == 3, and a RAW member (low nibble 2). */
static int is_marked(uint64_t r) {
    if (r == 0ull) return 0;
    uint64_t m = ld64(r + R_M_OFF);
    if (!gate_m(m)) return 0;
    if (ld32(m + M_QUAL_OFF) != 3u) return 0;
    uint32_t cnt = ld32(r + R_CNT_OFF);
    for (uint32_t i = 0u; i < cnt; i++) {
        uint64_t rec = r + R_REC_OFF + (uint64_t)i * REC_STRIDE;
        if ((ld32(rec) & 0xfu) == RAW_MEMBER_ID) return 1;
    }
    return 0;
}

/* Role 1 (mark): admitted C15/C30 frame -> temporarily M+0x28c = 1, call stock, restore 3. */
uint64_t z502_high_speed_raw_mark_c(uint64_t req, uint64_t x1, uint64_t x2) {
    if (high_speed_raw_gate_ok() && req != 0ull) {
        uint64_t m = ld64(req + 0x18ull);
        uint64_t q = ld64(req + 0x20ull);
        if (gate_m(m) && q == m + M_Q_OFF && ld32(m + M_QUAL_OFF) == 3u) {
            st32(m + M_QUAL_OFF, A2_RAW_MODE);
            uint64_t ret = STOCK_MARK(req, x1, x2);
            st32(m + M_QUAL_OFF, 3u);
            z502_high_speed_raw_state()->mark_cnt++;
            return ret;
        }
    }
    return STOCK_MARK(req, x1, x2);
}

/* Role 2 (keep): marked frame with [R+0x540] == E -> stash E at [orig_sp], skip early free. */
uint64_t z502_high_speed_raw_keep_c(uint64_t e, uint64_t r, uint64_t orig_sp) {
    if (high_speed_raw_gate_ok() && e != 0ull && is_marked(r) && ld64(r + R_E_OFF) == e) {
        st64(orig_sp, e);
        z502_high_speed_raw_state()->keep_cnt++;
        return 0ull;
    }
    return STOCK_KEEP(e, r, orig_sp);
}

/* Role 3 (restore): put stashed E back into [R+0x540] if cleared, then call stock timer. */
uint64_t z502_high_speed_raw_restore_c(uint64_t orig_sp, uint64_t r,
                                   uint64_t x2, uint64_t x3, uint64_t x4,
                                   uint64_t x5, uint64_t x6, uint64_t x7) {
    if (high_speed_raw_gate_ok() && is_marked(r)) {
        uint64_t e = ld64(orig_sp);
        if (e != 0ull && ld64(r + R_E_OFF) == 0ull) {
            st64(r + R_E_OFF, e);
        }
    }
    return STOCK_TIMER(orig_sp, r, x2, x3, x4, x5, x6, x7);
}

/* Copy one JPEG preview descriptor (FULL / HDP / VGA) into empty NEF preview slot. */
static uint32_t pv_one(uint64_t s, uint32_t src_off, uint32_t dst_off) {
    uint64_t ys = s + src_off;
    uint64_t yd = s + dst_off;
    if (ld64(yd - 8ull) | ld64(yd) | ld64(yd + 8ull) | ld64(yd + 0x10ull)) return 0u;
    uint32_t len = ld32(ys + 0x10ull);
    uint32_t cap = ld32(ys - 8ull);
    if (ld32(ys) != JPEG_TYPE) return 0u;
    if (len == 0u || len > cap) return 0u;
    st64(yd, ld64(ys));
    st32(yd - 8ull, cap);
    st32(yd + 0x10ull, len);
    st64(yd + 8ull, ld64(ys + 8ull));
    return 1u;
}

/* Role 4 (fill post-call): populate HE TicoRAW descriptor, 3 JPEG previews, and ACR tags. */
uint64_t z502_high_speed_raw_fill_c(uint64_t w0ret, uint64_t r, uint64_t s) {
    if (high_speed_raw_gate_ok() && r != 0ull && s != 0ull &&
        (uint32_t)w0ret == RAW_WRITER_MODE && is_marked(r)) {
        uint64_t e = ld64(r + R_E_OFF);
        uint64_t m = ld64(r + R_M_OFF);
        if (e != 0ull && ld32(m + M_SEL_OFF) != 1u && ld32(s + S_DESC_OFF) == 0u) {
            uint32_t wh = ld32(e + E_WH_OFF);
            uint32_t w = wh & 0xffffu;
            uint32_t h = wh >> 16;
            if (w != 0u && h != 0u && w <= DIM_MAX && h <= DIM_MAX) {
                uint64_t cbr = ((HE_NUM * (uint64_t)w * (uint64_t)h) / HE_DEN) & HE_ALIGN;
                st64(s + S_DESC_OFF, ld64(e + E_DESC_OFF));
                st64(s + S_DESC_OFF + 8ull, (uint64_t)wh);
                st64(s + S_DESC_OFF + 0x10ull, ld64(e + E_PAY_OFF));
                st32(s + S_DESC_OFF + 0x18ull, (uint32_t)cbr);
                pv_one(s, S_SRC_FULL, S_PV_FULL);
                pv_one(s, S_SRC_HDP, S_PV_HDP);
                pv_one(s, S_SRC_VGA, S_PV_VGA);
                if (ld32(m + M_TAGD_OFF) == 0u) st32(m + M_TAGD_OFF, 2u);
                if (ld64(m + M_CROPBOX_OFF) == 0ull) st64(m + M_CROPBOX_OFF, ACR_CROPBOX_VAL);
                z502_high_speed_raw_state()->fill_cnt++;
            }
        }
    }
    return w0ret;
}

/* Role 5 (V1.2 pre_count): override C15/C30 d3 pre-release frame counts when enabled.
 *   Stock (0): pass through to stock 0x40F672CC (C15: 5/8/15, C30: 9/15/30).
 *   2x    (1): C15 -> 8/15/30 (0.5/1.0/2.0s), C30 -> 15/30/45 (0.5/1.0/1.5s).
 *   Max   (2): C15 -> 8/15/45 (0.5/1.0/3.0s), C30 -> 15/30/60 (0.5/1.0/2.0s).
 * C60 (5) & C120 (4) always delegate to stock 0x40F672CC untouched. */
uint32_t z502_high_speed_raw_pre_count_c(uint32_t opt) {
    if (!z502_gate_allows_features()) {
        return STOCK_PRE_COUNT(opt);
    }
    high_speed_raw_init_if_needed();
    uint32_t bmode = z502_high_speed_raw_state()->burst_mode;
    if (bmode == Z502_HIGH_SPEED_RAW_BURST_STOCK || bmode >= Z502_HIGH_SPEED_RAW_BURST_COUNT) {
        return STOCK_PRE_COUNT(opt);
    }
    if (opt == 0u || opt > 3u) {
        return 0u;
    }
    uint32_t md = ld32(FW_HSFC_MODE_VA);
    if (md == C15_MODE) {
        if (opt == 1u) return 8u;
        if (opt == 2u) return 15u;
        return (bmode == Z502_HIGH_SPEED_RAW_BURST_MAX) ? 45u : 30u;
    }
    if (md == C30_MODE) {
        if (opt == 1u) return 15u;
        if (opt == 2u) return 30u;
        return (bmode == Z502_HIGH_SPEED_RAW_BURST_MAX) ? 60u : 45u;
    }
    return STOCK_PRE_COUNT(opt);
}
