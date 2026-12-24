/* z502-patch — Multi-Face Priority AF & VIP Face Registration Engine (Z50II C1.03).
 *
 * SPDX-License-Identifier: AGPL-3.0-or-later
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss, 0 B static RAM).
 * Hardware-verified hooks on Nikon Z50II C1.03:
 *   - Hook 1 (0x410C0B94 -> 0x410C7CC0): SubjectSelectService auto primary selection
 *     (Leftmost / Rightmost / Largest / Registered VIP Face) with anti-jitter hysteresis.
 *   - Hook 2 (0x410C0AA8 -> 0x410CFED4): SubjectSelectService manual L/R arrow tracker
 *     so auto priority immediately yields while the user's manually chosen face stays in frame.
 *   - Hook 3 (0x40FB8E20 -> 0x40FB8CE0): Hardware-verified 176x118 (stride 192) planar
 *     YUV444 live CV frame tap (< 0.1 ms copy only when requested by the 10 Hz worker).
 *   - 10 Hz CaptureService worker (`z502_face_prio_tick`): lazily loads SD models
 *     (FACEMDL_A1A[_V2].BIN + optional LAND5MDL[_V2].BIN) and VIP_GAL.BIN ONLY when VIP
 *     mode or on-camera Enroll is active (zero boot lag!), runs pure-integer INT8 face
 *     recognition asynchronously without blocking Live View, and handles one-click VIP
 *     enrollment directly on-camera.
 */
#include <stddef.h>
#include "face_priority.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void    *(*fp_heap_alloc_fn)(uint32_t bytes, uint32_t pool);
typedef void     (*fp_dcache_clean_fn)(const void *va, uint64_t len);
typedef int32_t  (*fp_file_open_fn)(const char *path, uint32_t flags);
typedef int32_t  (*fp_file_read_fn)(int32_t fd, void *dst, uint32_t bytes, uint32_t *actual);
typedef int32_t  (*fp_file_creat_fn)(const char *path, uint32_t attr);
typedef int32_t  (*fp_file_write_fn)(int32_t fd, const void *src, uint32_t bytes, uint32_t *actual);
typedef int32_t  (*fp_file_close_fn)(int32_t fd);
typedef void    *(*fp_pa_to_va_fn)(uint64_t pa);
typedef void     (*fp_cv_frame_inval_fn)(void *cv_in);
typedef void    *(*fp_get_subject_db_fn)(void);
typedef void    *(*fp_ss_get_group_fn)(void *db, int32_t gid);
typedef int32_t  (*fp_ss_manual_switch_fn)(void *db, uint32_t dir, int32_t *out_gid, void *a3, void *a4);
typedef void     (*fp_sound_play_fn)(uint32_t sound_id, void *cb);
typedef uint32_t (*fp_still_writer_mode_fn)(void);

#define FP_HEAP_ALLOC      ((fp_heap_alloc_fn)(uintptr_t)FW_FN_HEAP_ALLOC)
#define FP_DCACHE_CLEAN    ((fp_dcache_clean_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)
#define FP_FILE_OPEN       ((fp_file_open_fn)(uintptr_t)FW_FN_FILE_OPEN)
#define FP_FILE_READ       ((fp_file_read_fn)(uintptr_t)FW_FN_FILE_READ)
#define FP_FILE_CREAT      ((fp_file_creat_fn)(uintptr_t)FW_FN_FILE_CREAT)
#define FP_FILE_WRITE      ((fp_file_write_fn)(uintptr_t)FW_FN_FILE_WRITE)
#define FP_FILE_CLOSE      ((fp_file_close_fn)(uintptr_t)FW_FN_FILE_CLOSE)
#define FP_PA_TO_VA        ((fp_pa_to_va_fn)(uintptr_t)FW_FN_PA_TO_VA)
#define FP_CV_FRAME_INVAL  ((fp_cv_frame_inval_fn)(uintptr_t)FW_FN_CV_FRAME_INVAL)
#define FP_GET_SUBJECT_DB  ((fp_get_subject_db_fn)(uintptr_t)FW_FN_CV_GET_SUBJECT_DB)
#define FP_SS_GET_GROUP    ((fp_ss_get_group_fn)(uintptr_t)FW_FN_SS_GET_GROUP)
#define FP_SS_MANUAL_SW    ((fp_ss_manual_switch_fn)(uintptr_t)FW_FN_SS_MANUAL_SWITCH)
#define FP_SOUND_PLAY      ((fp_sound_play_fn)(uintptr_t)FW_FN_SOUND_PLAY_API)
#define FP_STILL_MODE      ((fp_still_writer_mode_fn)(uintptr_t)FW_FN_STILL_WRITER_MODE)

/* SD card search paths (priority order: A:\FACE_VIP\, A:\AI_MODELS\, A:\) */
static const char k_a1a_p0[] = "A:\\FACE_VIP\\FACEMDL_A1A_V2.BIN";
static const char k_a1a_p1[] = "A:\\FACE_VIP\\FACEMDL_A1A.BIN";
static const char k_a1a_p2[] = "A:\\AI_MODELS\\FACEMDL_A1A_V2.BIN";
static const char k_a1a_p3[] = "A:\\AI_MODELS\\FACEMDL_A1A.BIN";
static const char k_a1a_p4[] = "A:\\FACEMDL_A1A_V2.BIN";
static const char k_a1a_p5[] = "A:\\FACEMDL_A1A.BIN";

static const char k_l5_p0[]  = "A:\\FACE_VIP\\LAND5MDL_V2.BIN";
static const char k_l5_p1[]  = "A:\\FACE_VIP\\LAND5MDL.BIN";
static const char k_l5_p2[]  = "A:\\AI_MODELS\\LAND5MDL_V2.BIN";
static const char k_l5_p3[]  = "A:\\AI_MODELS\\LAND5MDL.BIN";
static const char k_l5_p4[]  = "A:\\LAND5MDL_V2.BIN";
static const char k_l5_p5[]  = "A:\\LAND5MDL.BIN";

static const char k_gal_p0[] = "A:\\FACE_VIP\\VIP_GAL.BIN";
static const char k_gal_p1[] = "A:\\VIP_GAL.BIN";

static inline void dmb_ish(void) {
    __asm__ volatile("dmb ish" ::: "memory");
}

static uint32_t load_mode(void) {
    uint32_t m = z502_persist_get_field_w3(
        Z502_PERSIST_W3_FACE_PRIO_SHIFT, Z502_PERSIST_W3_FACE_PRIO_MASK, Z502_FP_MODE_OFF);
    return (m < Z502_FP_MODE_COUNT) ? m : Z502_FP_MODE_OFF;
}

static inline volatile z502_fp_anchor_t *fp_anchor_ptr(void) {
    uint64_t raw = *(const volatile uint64_t *)(uintptr_t)(
        FW_STYLE_WORDS_VA + (uint64_t)FW_FACE_PRIO_ANCHOR_SLOT * 24ull + 8ull);
    if (raw == 0ull) {
        return NULL;
    }
    return (volatile z502_fp_anchor_t *)(uintptr_t)((raw + 7ull) & ~7ull);
}

static volatile z502_fp_anchor_t *fp_anchor_init(void) {
    volatile z502_fp_anchor_t *anc = fp_anchor_ptr();
    if (!anc) {
        return NULL;
    }
    if (anc->magic != Z502_FP_ANCHOR_MAGIC) {
        anc->manual_gid = -1;
        anc->vip_target_gid = -1;
        anc->vip_target_slot = -1;
        anc->manual_grace = 0u;
        anc->manual_miss = 0u;
        anc->switch_cooldown = 0u;
        anc->cand_streak = 0u;
        anc->cand_gid = -1;
        anc->promotions = 0u;
        anc->ctx = NULL;
        dmb_ish();
        anc->magic = Z502_FP_ANCHOR_MAGIC;
    }
    return anc;
}

static z502_fp_ctx_t *fp_get_ctx(void) {
    volatile z502_fp_anchor_t *anc = fp_anchor_ptr();
    if (!anc || anc->magic != Z502_FP_ANCHOR_MAGIC) {
        return NULL;
    }
    return anc->ctx;
}

static void fp_reset_gid_cache(z502_fp_ctx_t *ctx) {
    for (uint32_t i = 0u; i < Z502_CV_MAX_GROUPS; i++) {
        ctx->gid_vip[i] = -1;
        ctx->gid_ttl[i] = 0u;
        ctx->gid_score[i] = 0;
    }
}

static z502_fp_ctx_t *fp_get_or_alloc_ctx(void) {
    volatile z502_fp_anchor_t *anc = fp_anchor_init();
    if (!anc) {
        return NULL;
    }
    if (anc->ctx != NULL) {
        return anc->ctx;
    }
    void *raw = FP_HEAP_ALLOC((uint32_t)(sizeof(z502_fp_ctx_t) + 64u), FW_HEAP_POOL_DEFAULT);
    if (!raw) {
        return NULL;
    }
    uintptr_t aligned = ((uintptr_t)raw + 63ull) & ~63ull;
    z502_fp_ctx_t *ctx = (z502_fp_ctx_t *)aligned;
    ctx->snap_state = Z502_FP_SNAP_IDLE;
    ctx->enroll_cmd = Z502_FP_ENROLL_IDLE;
    ctx->enroll_shutter_fired = 0u;
    ctx->cv_div = 0u;
    ctx->tick_div = 0u;
    ctx->face_rr = 0u;
    ctx->land5_loaded = 0u;
    ctx->a1a_loaded = 0u;
    ctx->gal_loaded = 0u;
    ctx->models_checked = 0u;
    ctx->snap_n_faces = 0u;
    ctx->snap_pri_gid = -1;
    fp_reset_gid_cache(ctx);
    z502_vip_gal_init(&ctx->gal, 0u);
    dmb_ish();
    anc->ctx = ctx;
    return ctx;
}

/* ---- SubjectDb Human Box Extraction ---- */

static int read_part_box(const uint8_t *db, uint32_t cat, int8_t slot,
                         int16_t *cx, int16_t *cy, int16_t *w, int16_t *h) {
    if (!db || cat >= 14u || slot < 0 || (uint32_t)slot >= Z502_CV_MAX_GROUPS) {
        return 0;
    }
    const uint8_t *part = db + Z502_CV_BANK_OFF +
                          cat * Z502_CV_BANK_STRIDE +
                          (uint32_t)slot * Z502_CV_PART_STRIDE;
    uint32_t st = *(const uint32_t *)(part + 0x2C8u);
    if (st != 2u) {
        return 0;
    }
    uint32_t pm = *(const uint32_t *)(part + 0x2A0u);
    uint32_t sm = *(const uint32_t *)(part + 0x298u);
    int16_t x, y, pw, ph;
    if (pm == 1u) {
        x = *(const int16_t *)(part + 0x0D0u);
        y = *(const int16_t *)(part + 0x0D2u);
    } else if (pm == 2u) {
        x = *(const int16_t *)(part + 0x260u);
        y = *(const int16_t *)(part + 0x262u);
    } else {
        x = *(const int16_t *)(part + 0x234u);
        y = *(const int16_t *)(part + 0x236u);
    }
    if (sm == 1u) {
        pw = *(const int16_t *)(part + 0x0D4u);
        ph = *(const int16_t *)(part + 0x0D6u);
    } else if (sm == 2u) {
        pw = *(const int16_t *)(part + 0x264u);
        ph = *(const int16_t *)(part + 0x266u);
    } else {
        pw = *(const int16_t *)(part + 0x0D4u);
        ph = *(const int16_t *)(part + 0x0D6u);
        if (pw <= 0 || ph <= 0) {
            pw = *(const int16_t *)(part + 0x230u);
            ph = *(const int16_t *)(part + 0x232u);
        }
    }
    if (pw <= 0 || ph <= 0) {
        return 0;
    }
    *cx = x;
    *cy = y;
    *w = pw;
    *h = ph;
    return 1;
}

static int get_human_group_box(const uint8_t *db, uint32_t gid,
                               int16_t *cx, int16_t *cy, int16_t *w, int16_t *h) {
    if (!db || gid >= Z502_CV_MAX_GROUPS) {
        return 0;
    }
    const uint8_t *grp = db + 0x20u + gid * Z502_CV_GROUP_STRIDE;
    if (*(const uint32_t *)(grp + 0x34u) != 2u) {
        return 0;
    }
    int8_t face_slot = *(const int8_t *)(grp + Z502_CV_CAT_FACE_IND);
    if (read_part_box(db, Z502_CV_CAT_FACE_IND, face_slot, cx, cy, w, h)) {
        return 1;
    }
    int8_t head_slot = *(const int8_t *)(grp + Z502_CV_CAT_HEAD_IND);
    if (read_part_box(db, Z502_CV_CAT_HEAD_IND, head_slot, cx, cy, w, h)) {
        return 1;
    }
    int8_t body_slot = *(const int8_t *)(grp + Z502_CV_CAT_BODY_IND);
    if (read_part_box(db, Z502_CV_CAT_BODY_IND, body_slot, cx, cy, w, h)) {
        return 1;
    }
    return 0;
}

/* ---- SD File Helpers (Background 10 Hz Thread Only) ---- */

static int read_exact_file(const char *path, uint8_t *dst, uint32_t exact_len) {
    int32_t fd = FP_FILE_OPEN(path, 0u);
    if (fd < 0) {
        return 0;
    }
    uint32_t got = 0u;
    while (got < exact_len) {
        uint32_t chunk = exact_len - got;
        if (chunk > 32768u) chunk = 32768u;
        uint32_t actual = 0u;
        if (FP_FILE_READ(fd, dst + got, chunk, &actual) != 0 || actual == 0u) {
            break;
        }
        got += actual;
    }
    (void)FP_FILE_CLOSE(fd);
    return (got == exact_len) ? 1 : 0;
}

static int save_gallery_file(const z502_vip_gallery_t *gal) {
    int32_t fd = FP_FILE_CREAT(k_gal_p0, 0x20u);
    if (fd < 0) {
        fd = FP_FILE_CREAT(k_gal_p1, 0x20u);
    }
    if (fd < 0) {
        return 0;
    }
    uint32_t len = (uint32_t)sizeof(z502_vip_gallery_t);
    uint32_t actual = 0u;
    FP_DCACHE_CLEAN(gal, (uint64_t)len);
    int32_t rc = FP_FILE_WRITE(fd, gal, len, &actual);
    (void)FP_FILE_CLOSE(fd);
    return (rc == 0 && actual == len) ? 1 : 0;
}

static void ensure_models_and_gallery_loaded(z502_fp_ctx_t *ctx) {
    if (!ctx || ctx->models_checked) {
        return;
    }
    ctx->models_checked = 1u;

    /* 1. Load FACEMDL_A1A_V2.BIN / FACEMDL_A1A.BIN (required for VIP) */
    const char *a1a_paths[6] = {
        k_a1a_p0, k_a1a_p1, k_a1a_p2, k_a1a_p3, k_a1a_p4, k_a1a_p5
    };
    for (uint32_t i = 0u; i < 6u; i++) {
        if (read_exact_file(a1a_paths[i], ctx->a1a_blob, Z502_A1A_BYTES) &&
            z502_a1a_validate(ctx->a1a_blob, Z502_A1A_BYTES)) {
            ctx->a1a_loaded = 1u;
            break;
        }
    }

    /* 2. Load optional LAND5MDL_V2.BIN / LAND5MDL.BIN (5-pt alignment) */
    const char *l5_paths[6] = {
        k_l5_p0, k_l5_p1, k_l5_p2, k_l5_p3, k_l5_p4, k_l5_p5
    };
    for (uint32_t i = 0u; i < 6u; i++) {
        if (read_exact_file(l5_paths[i], ctx->land5_blob, Z502_LAND5_BYTES) &&
            z502_land5_validate(ctx->land5_blob, Z502_LAND5_BYTES)) {
            ctx->land5_loaded = 1u;
            break;
        }
    }

    /* 3. Load VIP_GAL.BIN (or initialize clean empty gallery) */
    uint32_t fp = ctx->a1a_loaded ? *(const uint32_t *)(ctx->a1a_blob + 8u) : 0u;
    if ((read_exact_file(k_gal_p0, (uint8_t *)&ctx->gal, (uint32_t)sizeof(ctx->gal)) ||
         read_exact_file(k_gal_p1, (uint8_t *)&ctx->gal, (uint32_t)sizeof(ctx->gal))) &&
        z502_vip_gal_verify(&ctx->gal)) {
        ctx->gal_loaded = 1u;
    } else {
        z502_vip_gal_init(&ctx->gal, fp);
        ctx->gal_loaded = 1u;
    }
}

/* ---- Native Menu Callbacks ---- */

uint32_t z502_face_prio_menu_get(void) {
    return load_mode();
}

void z502_face_prio_menu_pick(uint32_t idx) {
    uint32_t m = (idx < Z502_FP_MODE_COUNT) ? idx : Z502_FP_MODE_OFF;
    z502_persist_set_field_w3(
        Z502_PERSIST_W3_FACE_PRIO_SHIFT, Z502_PERSIST_W3_FACE_PRIO_MASK, m);
    volatile z502_fp_anchor_t *anc = fp_anchor_init();
    if (anc) {
        anc->manual_gid = -1;
        anc->manual_grace = 0u;
        anc->manual_miss = 0u;
        anc->switch_cooldown = 0u;
        anc->cand_streak = 0u;
        anc->cand_gid = -1;
        if (m != Z502_FP_MODE_VIP) {
            anc->vip_target_gid = -1;
            anc->vip_target_slot = -1;
        } else if (anc->ctx) {
            /* Allow fresh SD model probe if user re-enters VIP mode after inserting card */
            if (!anc->ctx->a1a_loaded) {
                anc->ctx->models_checked = 0u;
            }
        }
    }
}

uint32_t z502_face_enroll_menu_get(void) {
    z502_fp_ctx_t *ctx = fp_get_ctx();
    if (!ctx) {
        return Z502_FP_ENROLL_IDLE;
    }
    uint32_t cmd = ctx->enroll_cmd;
    return (cmd < Z502_FP_ENROLL_COUNT) ? cmd : Z502_FP_ENROLL_IDLE;
}

void z502_face_enroll_menu_pick(uint32_t idx) {
    if (idx == Z502_FP_ENROLL_IDLE || idx >= Z502_FP_ENROLL_COUNT) {
        z502_fp_ctx_t *ctx = fp_get_ctx();
        if (ctx) {
            ctx->enroll_cmd = Z502_FP_ENROLL_IDLE;
            ctx->enroll_shutter_fired = 0u;
            ctx->snap_state = Z502_FP_SNAP_IDLE;
        }
        return;
    }
    z502_fp_ctx_t *ctx = fp_get_or_alloc_ctx();
    if (!ctx) {
        return;
    }
    if (!ctx->a1a_loaded) {
        ctx->models_checked = 0u; /* re-probe SD on explicit user enroll pick */
    }
    ctx->enroll_shutter_fired = 0u;
    ctx->snap_n_faces = 0u;
    ctx->enroll_cmd = idx;
    if (idx >= Z502_FP_ENROLL_VIP1 && idx <= Z502_FP_ENROLL_VIP4) {
        dmb_ish();
        ctx->snap_state = Z502_FP_SNAP_WANT;
    }
}

/* ---- Direct-BL Hook 1: SubjectSelectService Auto Primary Select (0x410C0B94 -> 0x410C7CC0) ---- */

static void fp_try_debounced_switch(volatile z502_fp_anchor_t *anc, int32_t win_gid) {
    if (!anc || win_gid < 0 || win_gid >= (int32_t)Z502_CV_MAX_GROUPS) {
        return;
    }
    if ((int32_t)anc->cand_gid == win_gid) {
        if (anc->cand_streak < 255u) {
            anc->cand_streak++;
        }
    } else {
        anc->cand_gid = (int8_t)win_gid;
        anc->cand_streak = 1u;
    }
    if (anc->cand_streak < 4u) {
        return; /* Wait for 4 consecutive stable frames before switching */
    }
    *(volatile uint32_t *)(uintptr_t)(FW_SS_STATE_VA + Z502_SS_OFF_OVR_GID) = (uint32_t)win_gid;
    *(volatile uint32_t *)(uintptr_t)(FW_SS_STATE_VA + Z502_SS_OFF_OVR_ACTION) = 2u;
    *(volatile uint32_t *)(uintptr_t)(FW_SS_STATE_VA + Z502_SS_OFF_OVR_RANK) = 2u;
    anc->switch_cooldown = 18u; /* ~0.3-0.5s cooldown: prevents 60fps hammering & floating */
    anc->cand_streak = 0u;
    anc->cand_gid = -1;
    anc->promotions++;
}

void *z502_face_ss_select_wrap(void *db, int32_t cur_pri_gid) {
    void *grp = FP_SS_GET_GROUP(db, cur_pri_gid);
    if (!grp || !db || cur_pri_gid < 0 || !z502_gate_allows_features()) {
        return grp;
    }
    if (*(const uint32_t *)((const uint8_t *)grp + 0x34u) != 2u) {
        return grp;
    }
    uint32_t mode = load_mode();
    if (mode == Z502_FP_MODE_OFF) {
        return grp;
    }

    volatile z502_fp_anchor_t *anc = fp_anchor_init();
    if (!anc) {
        return grp;
    }

    /* 1. Manual L/R arrow override with 30-frame catch-up grace + 15-frame miss tolerance!
     *    Fixes the Frame N+1 race where cur_pri_gid hasn't updated to manual_gid yet. */
    if (anc->manual_gid >= 0) {
        if (anc->manual_gid == cur_pri_gid) {
            anc->manual_grace = 0u;
            anc->manual_miss = 0u;
            anc->cand_streak = 0u;
            return grp;
        }
        if (anc->manual_grace > 0u) {
            anc->manual_grace--;
            anc->cand_streak = 0u;
            return grp; /* Wait for Nikon to finish committing manual arrow switch */
        }
        if (anc->manual_miss < 15u) {
            anc->manual_miss++;
            anc->cand_streak = 0u;
            return grp; /* Brief occlusion tolerance before releasing manual lock */
        }
        anc->manual_gid = -1;
        anc->manual_miss = 0u;
    }

    /* 2. Post-switch cooldown: let CvAlgorithmService settle after any auto switch */
    if (anc->switch_cooldown > 0u) {
        anc->switch_cooldown--;
        anc->cand_streak = 0u;
        return grp;
    }

    const uint8_t *db_bytes = (const uint8_t *)db;

    /* 3. Mode 4: Registered VIP Face Priority (< 5 us lookup from async worker result) */
    if (mode == Z502_FP_MODE_VIP) {
        int32_t vip_gid = anc->vip_target_gid;
        if (vip_gid < 0 || (uint32_t)vip_gid >= Z502_CV_MAX_GROUPS || vip_gid == cur_pri_gid) {
            anc->cand_streak = 0u;
            return grp;
        }
        int16_t cx, cy, w, h;
        if (!get_human_group_box(db_bytes, (uint32_t)vip_gid, &cx, &cy, &w, &h)) {
            anc->cand_streak = 0u;
            return grp;
        }
        fp_try_debounced_switch(anc, vip_gid);
        return grp;
    }

    /* 4. Modes 1..3: Geometric multi-face priority (Leftmost / Rightmost / Largest) */
    int32_t win_gid = -1;
    int32_t best_metric = 0;
    int32_t cur_metric = 0;
    int cur_is_human = 0;
    uint32_t human_cnt = 0u;

    for (uint32_t gid = 0u; gid < Z502_CV_MAX_GROUPS; gid++) {
        int16_t cx, cy, w, h;
        if (!get_human_group_box(db_bytes, gid, &cx, &cy, &w, &h)) {
            continue;
        }
        human_cnt++;
        int32_t metric;
        if (mode == Z502_FP_MODE_LEFT) {
            metric = -(int32_t)cx;
        } else if (mode == Z502_FP_MODE_RIGHT) {
            metric = (int32_t)cx;
        } else {
            metric = (int32_t)w * (int32_t)h;
        }
        if ((int32_t)gid == cur_pri_gid) {
            cur_is_human = 1;
            cur_metric = metric;
        }
        if (win_gid < 0 || metric > best_metric) {
            win_gid = (int32_t)gid;
            best_metric = metric;
        }
    }

    if (human_cnt < 2u || win_gid < 0 || win_gid == cur_pri_gid) {
        anc->cand_streak = 0u;
        return grp;
    }

    /* Proportional anti-jitter hysteresis: 5% frame width for L/R, +20% area for Largest */
    if (cur_is_human) {
        int32_t coord_w = (int32_t)*(const volatile uint16_t *)(uintptr_t)(FW_SS_COORD_BOUNDS_VA + 0u);
        int32_t lr_margin = (coord_w >= 160) ? (coord_w / 20) : 24;
        int32_t margin = (mode == Z502_FP_MODE_LARGEST) ? (cur_metric / 5) : lr_margin;
        if (best_metric <= cur_metric + margin) {
            anc->cand_streak = 0u;
            return grp;
        }
    }

    fp_try_debounced_switch(anc, win_gid);
    return grp;
}

/* ---- Direct-BL Hook 2: SubjectSelectService Manual L/R Switch (0x410C0AA8 -> 0x410CFED4) ---- */

int32_t z502_face_ss_manual_wrap(void *db, uint32_t dir, int32_t *out_gid, void *a3, void *a4) {
    int32_t rc = FP_SS_MANUAL_SW(db, dir, out_gid, a3, a4);
    if (out_gid && z502_gate_allows_features()) {
        int32_t chosen = *out_gid;
        if (chosen >= 0 && (uint32_t)chosen < Z502_CV_MAX_GROUPS) {
            volatile z502_fp_anchor_t *anc = fp_anchor_init();
            if (anc) {
                anc->manual_gid = chosen;
                anc->manual_grace = 30u; /* ~0.5-1.0s grace so Frame N+1 never cancels arrow key! */
                anc->manual_miss = 0u;
                anc->cand_streak = 0u;
                anc->cand_gid = -1;
            }
        }
    }
    return rc;
}

/* ---- Direct-BL Hook 3: Live CV Frame Snapshot Tap (0x40FB8E20 -> 0x40FB8CE0) ---- */

static void copy_bytes_fast(uint8_t *dst, const uint8_t *src, uint32_t n) {
    uint32_t i = 0u;
    for (; i + 8u <= n; i += 8u) {
        *(uint64_t *)(dst + i) = *(const uint64_t *)(src + i);
    }
    for (; i < n; i++) {
        dst[i] = src[i];
    }
}

void z502_face_cv_frame_wrap(void *cv_in) {
    FP_CV_FRAME_INVAL(cv_in);
    if (!cv_in || !z502_gate_allows_features()) {
        return;
    }
    z502_fp_ctx_t *ctx = fp_get_ctx();
    if (!ctx) {
        return;
    }
    /* In photo-enroll mode (enroll_cmd 1..4), continuously refresh the latest pre-shutter
     * live frame (~5-10 Hz) until user presses the shutter; once shutter fires, freeze buffer! */
    int enroll_armed = (ctx->enroll_cmd >= Z502_FP_ENROLL_VIP1 &&
                        ctx->enroll_cmd <= Z502_FP_ENROLL_VIP4);
    if (enroll_armed) {
        if (ctx->enroll_shutter_fired != 0u) {
            return; /* Frozen for background thread to extract & save! */
        }
        ctx->cv_div++;
        if (ctx->snap_state == Z502_FP_SNAP_READY && (ctx->cv_div & 3u) != 0u) {
            return; /* Refresh cached pre-shutter frame every 4th CV frame (~7-15 Hz) */
        }
    } else if (ctx->snap_state != Z502_FP_SNAP_WANT) {
        return;
    }

    const uint8_t *db = (const uint8_t *)FP_GET_SUBJECT_DB();
    if (!db) {
        return;
    }

    const uint8_t *in = (const uint8_t *)cv_in;
    const uint8_t *img = *(const uint8_t *const *)(in + 0x88u);
    if (!img) {
        return;
    }
    uint16_t stride = *(const uint16_t *)(img + 0x28u);
    uint16_t width  = *(const uint16_t *)(img + 0x36u);
    int16_t  height = *(const int16_t *)(img + 0x38u);
    if (stride == 0u || height <= 0) {
        return;
    }
    if (width == 0u || width > stride) {
        width = stride;
    }
    uint32_t plen = (uint32_t)stride * (uint32_t)height;
    if (plen == 0u || plen > Z502_FP_MAX_PLANE_BYTES) {
        return;
    }

    /* Read live SubjectDb coordinate bounds written by Nikon at 0x410D06E4 */
    int32_t coord_w = (int32_t)*(const volatile uint16_t *)(uintptr_t)(FW_SS_COORD_BOUNDS_VA + 0u);
    int32_t coord_h = (int32_t)*(const volatile uint16_t *)(uintptr_t)(FW_SS_COORD_BOUNDS_VA + 2u);
    if (coord_w < 64) coord_w = (int32_t)width;
    if (coord_h < 64) coord_h = (int32_t)height;

    /* Collect up to 4 active human faces in CV pixel coordinates */
    uint16_t nf = 0u;
    for (uint32_t gid = 0u; gid < Z502_CV_MAX_GROUPS && nf < Z502_FP_MAX_SNAP_FACES; gid++) {
        int16_t cx, cy, bw, bh;
        if (!get_human_group_box(db, gid, &cx, &cy, &bw, &bh)) {
            continue;
        }
        int32_t px_cx = ((int32_t)cx * (int32_t)width) / coord_w;
        int32_t px_cy = ((int32_t)cy * (int32_t)height) / coord_h;
        int32_t px_w  = ((int32_t)bw * (int32_t)width) / coord_w;
        int32_t px_h  = ((int32_t)bh * (int32_t)height) / coord_h;
        if (px_w < 4) px_w = 4;
        if (px_h < 4) px_h = 4;
        ctx->snap_faces[nf].gid = (int32_t)gid;
        ctx->snap_faces[nf].px_cx = (int16_t)px_cx;
        ctx->snap_faces[nf].px_cy = (int16_t)px_cy;
        ctx->snap_faces[nf].px_w = (int16_t)px_w;
        ctx->snap_faces[nf].px_h = (int16_t)px_h;
        nf++;
    }
    if (nf == 0u) {
        return; /* Wait until at least 1 human face is visible in frame */
    }

    uint64_t pa0 = *(const uint64_t *)(img + 0x50u);
    uint64_t pa1 = *(const uint64_t *)(img + 0x58u);
    uint64_t pa2 = *(const uint64_t *)(img + 0x60u);
    if (pa0 == 0ull || pa1 == 0ull || pa2 == 0ull) {
        return;
    }
    const uint8_t *va0 = (const uint8_t *)FP_PA_TO_VA(pa0);
    const uint8_t *va1 = (const uint8_t *)FP_PA_TO_VA(pa1);
    const uint8_t *va2 = (const uint8_t *)FP_PA_TO_VA(pa2);
    if (!va0 || !va1 || !va2) {
        return;
    }

    copy_bytes_fast(&ctx->planes[0u], va0, plen);
    copy_bytes_fast(&ctx->planes[Z502_FP_MAX_PLANE_BYTES], va1, plen);
    copy_bytes_fast(&ctx->planes[2u * Z502_FP_MAX_PLANE_BYTES], va2, plen);

    ctx->snap_w = width;
    ctx->snap_h = (uint16_t)height;
    ctx->snap_stride = stride;
    ctx->snap_n_faces = nf;
    ctx->snap_pri_gid = *(const volatile int32_t *)(uintptr_t)(FW_SS_STATE_VA + Z502_SS_OFF_CUR_PRI_GID);

    dmb_ish();
    ctx->snap_state = Z502_FP_SNAP_READY;
}

/* ---- Direct-BL Hook 4: Still Photo Shutter Trigger (0x40E7CAC4 -> 0x40881834) ---- */

uint32_t z502_face_shutter_enroll_wrap(void) {
    uint32_t rc = FP_STILL_MODE();
    if (!z502_gate_allows_features()) {
        return rc;
    }
    z502_fp_ctx_t *ctx = fp_get_ctx();
    if (ctx &&
        ctx->enroll_cmd >= Z502_FP_ENROLL_VIP1 &&
        ctx->enroll_cmd <= Z502_FP_ENROLL_VIP4 &&
        ctx->enroll_shutter_fired == 0u &&
        ctx->snap_state == Z502_FP_SNAP_READY &&
        ctx->snap_n_faces > 0u) {
        dmb_ish();
        ctx->enroll_shutter_fired = 1u;
    }
    return rc;
}

/* ---- 10 Hz CaptureService Worker: Lazy Load, Async VIP Recognition & On-Camera Enroll ---- */

void z502_face_prio_tick(void) {
    if (!z502_gate_allows_features()) {
        return;
    }
    uint32_t mode = load_mode();
    z502_fp_ctx_t *ctx = fp_get_ctx();
    uint32_t enroll_cmd = ctx ? ctx->enroll_cmd : Z502_FP_ENROLL_IDLE;

    /* Zero boot lag & zero heap allocation unless VIP mode or Enroll is active!
     * Also defer automatic boot-time VIP SD model load by 1.0 s (10 ticks) so
     * power-on Live View & UI come up instantaneously. */
    if (mode != Z502_FP_MODE_VIP && enroll_cmd == Z502_FP_ENROLL_IDLE) {
        return;
    }
    if (enroll_cmd == Z502_FP_ENROLL_IDLE && z502_gate_state()->ticks < 10u) {
        return;
    }

    if (!ctx) {
        ctx = fp_get_or_alloc_ctx();
        if (!ctx) return;
    }
    volatile z502_fp_anchor_t *anc = fp_anchor_init();
    if (!anc) return;

    ensure_models_and_gallery_loaded(ctx);

    /* 1. Handle Clear All VIP command immediately */
    if (ctx->enroll_cmd == Z502_FP_ENROLL_CLEAR) {
        uint32_t fp = ctx->a1a_loaded ? *(const uint32_t *)(ctx->a1a_blob + 8u) : 0u;
        z502_vip_gal_init(&ctx->gal, fp);
        (void)save_gallery_file(&ctx->gal);
        fp_reset_gid_cache(ctx);
        anc->vip_target_gid = -1;
        anc->vip_target_slot = -1;
        ctx->enroll_cmd = Z502_FP_ENROLL_IDLE;
        ctx->snap_state = Z502_FP_SNAP_IDLE;
        return;
    }

    /* If FACEMDL_A1A is not present on SD, abort enroll cleanly & stay idle */
    if (!ctx->a1a_loaded) {
        if (ctx->enroll_cmd != Z502_FP_ENROLL_IDLE) {
            ctx->enroll_cmd = Z502_FP_ENROLL_IDLE;
            ctx->snap_state = Z502_FP_SNAP_IDLE;
        }
        anc->vip_target_gid = -1;
        anc->vip_target_slot = -1;
        return;
    }

    const uint8_t *l5_ptr = ctx->land5_loaded ? ctx->land5_blob : NULL;
    const uint8_t *y_pl = &ctx->planes[0u];
    const uint8_t *u_pl = &ctx->planes[Z502_FP_MAX_PLANE_BYTES];
    const uint8_t *v_pl = &ctx->planes[2u * Z502_FP_MAX_PLANE_BYTES];

    /* 2. Handle Shutter-Triggered VIP Enrollment (1..4):
     *    User frames the VIP calmly and presses the shutter to take a photo;
     *    0x40E7CAC4 sets enroll_shutter_fired = 1 on the exact pre-shutter CV frame! */
    if (ctx->enroll_cmd >= Z502_FP_ENROLL_VIP1 && ctx->enroll_cmd <= Z502_FP_ENROLL_VIP4) {
        if (ctx->enroll_shutter_fired == 0u || ctx->snap_state != Z502_FP_SNAP_READY ||
            ctx->snap_n_faces == 0u) {
            return; /* Wait patiently until user presses shutter to take a photo! */
        }
        /* Pick currently focused primary face if present in snapshot, else largest face */
        int best_i = 0;
        int32_t best_area = -1;
        for (uint16_t i = 0u; i < ctx->snap_n_faces; i++) {
            if (ctx->snap_faces[i].gid == ctx->snap_pri_gid) {
                best_i = (int)i;
                break;
            }
            int32_t area = (int32_t)ctx->snap_faces[i].px_w * (int32_t)ctx->snap_faces[i].px_h;
            if (area > best_area) {
                best_area = area;
                best_i = (int)i;
            }
        }
        const z502_fp_snap_face_t *sf = &ctx->snap_faces[best_i];
        /* Quality gate: require face >= 14x14 px in 176x118 frame so tiny background faces don't enroll */
        if (sf->px_w < 14 || sf->px_h < 14) {
            ctx->enroll_shutter_fired = 0u;
            dmb_ish();
            ctx->snap_state = Z502_FP_SNAP_WANT;
            return;
        }
        int8_t emb[Z502_VIP_EMB_DIM];
        if (z502_reid_extract_yuv444(
                y_pl, u_pl, v_pl,
                (int32_t)ctx->snap_w, (int32_t)ctx->snap_h, (int32_t)ctx->snap_stride,
                (int32_t)sf->px_cx, (int32_t)sf->px_cy, (int32_t)sf->px_w, (int32_t)sf->px_h,
                l5_ptr, ctx->a1a_blob,
                ctx->ws_in48, ctx->ws_in64, ctx->ws_scratch, emb)) {
            uint32_t slot = ctx->enroll_cmd - 1u;
            ctx->gal.model_fp = *(const uint32_t *)(ctx->a1a_blob + 8u);
            (void)z502_vip_gal_enroll(&ctx->gal, slot, emb);
            (void)save_gallery_file(&ctx->gal);
            fp_reset_gid_cache(ctx);
            /* Play gentle confirmation beep unless Silent photography is enabled */
            uint32_t silent = *(const volatile uint32_t *)(uintptr_t)FW_PROP_SILENT_VA;
            if (silent == 0u) {
                FP_SOUND_PLAY(0x00000001u, NULL);
            }
        }
        ctx->enroll_cmd = Z502_FP_ENROLL_IDLE;
        ctx->enroll_shutter_fired = 0u;
        dmb_ish();
        ctx->snap_state = Z502_FP_SNAP_IDLE;
        return;
    }

    /* 3. Background VIP Recognition (mode == VIP, 5 Hz snapshot cadence) */
    if (mode != Z502_FP_MODE_VIP || ctx->gal.count == 0u) {
        anc->vip_target_gid = -1;
        anc->vip_target_slot = -1;
        return;
    }

    /* Decay per-group TTLs (10 Hz -> 20 ticks = 2.0 s persistence on brief occlusion) */
    for (uint32_t g = 0u; g < Z502_CV_MAX_GROUPS; g++) {
        if (ctx->gid_ttl[g] > 0u) {
            ctx->gid_ttl[g]--;
            if (ctx->gid_ttl[g] == 0u) {
                ctx->gid_vip[g] = -1;
                ctx->gid_score[g] = 0;
            }
        }
    }

    if (ctx->snap_state == Z502_FP_SNAP_READY) {
        /* Infer up to 2 faces per tick to keep worker latency low (~20-25 ms max) */
        uint16_t nf = ctx->snap_n_faces;
        uint32_t budget = (nf < 2u) ? (uint32_t)nf : 2u;
        for (uint32_t k = 0u; k < budget; k++) {
            uint16_t idx = (uint16_t)((ctx->face_rr + k) % nf);
            const z502_fp_snap_face_t *sf = &ctx->snap_faces[idx];
            if (sf->gid < 0 || (uint32_t)sf->gid >= Z502_CV_MAX_GROUPS) continue;
            int8_t emb[Z502_VIP_EMB_DIM];
            if (z502_reid_extract_yuv444(
                    y_pl, u_pl, v_pl,
                    (int32_t)ctx->snap_w, (int32_t)ctx->snap_h, (int32_t)ctx->snap_stride,
                    (int32_t)sf->px_cx, (int32_t)sf->px_cy, (int32_t)sf->px_w, (int32_t)sf->px_h,
                    l5_ptr, ctx->a1a_blob,
                    ctx->ws_in48, ctx->ws_in64, ctx->ws_scratch, emb)) {
                int32_t sc = 0;
                int matched = z502_vip_gal_match(&ctx->gal, emb, Z502_VIP_MATCH_THR_Q15, &sc);
                ctx->gid_vip[sf->gid] = (int8_t)matched;
                ctx->gid_score[sf->gid] = (int16_t)sc;
                ctx->gid_ttl[sf->gid] = (matched >= 0) ? 20u : 5u;
            }
        }
        ctx->face_rr = (ctx->face_rr + budget) % (nf ? nf : 1u);
        dmb_ish();
        ctx->snap_state = Z502_FP_SNAP_IDLE;
    }

    /* Recompute highest-priority (lowest slot 0..7) active VIP in SubjectDb */
    const uint8_t *db = (const uint8_t *)FP_GET_SUBJECT_DB();
    int32_t best_gid = -1;
    int32_t best_slot = 99;
    int32_t best_sc = -32768;
    if (db) {
        for (uint32_t g = 0u; g < Z502_CV_MAX_GROUPS; g++) {
            int8_t vs = ctx->gid_vip[g];
            if (vs < 0 || ctx->gid_ttl[g] == 0u) continue;
            int16_t cx, cy, w, h;
            if (!get_human_group_box(db, g, &cx, &cy, &w, &h)) continue;
            if ((int32_t)vs < best_slot ||
                ((int32_t)vs == best_slot && (int32_t)ctx->gid_score[g] > best_sc)) {
                best_slot = (int32_t)vs;
                best_sc = (int32_t)ctx->gid_score[g];
                best_gid = (int32_t)g;
            }
        }
    }
    anc->vip_target_gid = best_gid;
    anc->vip_target_slot = (best_gid >= 0) ? best_slot : -1;

    /* Request next snapshot at 5 Hz (every 200 ms) */
    ctx->tick_div++;
    if (ctx->snap_state == Z502_FP_SNAP_IDLE && (ctx->tick_div & 1u) == 0u) {
        dmb_ish();
        ctx->snap_state = Z502_FP_SNAP_WANT;
    }
}
