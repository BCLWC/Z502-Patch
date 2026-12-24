/* z502-patch — Multi-Face Priority AF Engine & Live CV Frame Probe (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss, 0 B static RAM).
 * Byte-verified against Nikon Z50II C1.03 (eg2295_0103d0.bi):
 *   - Hook 1 (0x410C0B94 -> 0x410C7CC0, SubjectSelectService case 0/7/8 auto path):
 *     runs every live-view frame when a subject is locked and no manual button is pressed.
 *     Scans all 26 active human groups in SubjectDb (FaceInd/HeadInd/BodyInd verified via
 *     0x410CDA68 jt_w3_human), applies hysteresis, and injects the exact native primary
 *     switch entry at SS_STATE+0x1564/0x1568/0x159C (same atomic path as Nikon's own
 *     manual switch at 0x410C0AE8 -> 0x410C10EC) so both the EVF/LCD white AF box and
 *     CvAlgorithmService SubjectDb update immediately on the next frame.
 *   - Hook 2 (0x410C0AA8 -> 0x410CFED4, SubjectSelectService manual L/R switch):
 *     records manual_gid in TEXT_INIT slot 0x129 anchor so auto priority immediately yields
 *     while the user's manually chosen person stays in frame.
 *   - Hook 3 (0x40FB8E20 -> 0x40FB8CE0, hardware-verified on Z50II C1.03):
 *     snapshots the live 176x118 (stride 192) planar YUV444 CV frame on one-shot probe arm
 *     and writes A:\FACE_PROBE.BIN from the 10 Hz CaptureService thread.
 */
#include <stddef.h>
#include "face_priority.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void    *(*fp_heap_alloc_fn)(uint32_t bytes, uint32_t pool);
typedef void     (*fp_dcache_clean_fn)(const void *va, uint64_t len);
typedef int32_t  (*fp_file_creat_fn)(const char *path, uint32_t attr);
typedef int32_t  (*fp_file_write_fn)(int32_t fd, const void *src, uint32_t bytes, uint32_t *actual);
typedef int32_t  (*fp_file_close_fn)(int32_t fd);
typedef void    *(*fp_pa_to_va_fn)(uint64_t pa);
typedef void     (*fp_cv_frame_inval_fn)(void *cv_in);
typedef void    *(*fp_get_subject_db_fn)(void);
typedef void    *(*fp_ss_get_group_fn)(void *db, int32_t gid);
typedef int32_t  (*fp_ss_manual_switch_fn)(void *db, uint32_t dir, int32_t *out_gid, void *a3, void *a4);

#define FP_HEAP_ALLOC      ((fp_heap_alloc_fn)(uintptr_t)FW_FN_HEAP_ALLOC)
#define FP_DCACHE_CLEAN    ((fp_dcache_clean_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)
#define FP_FILE_CREAT      ((fp_file_creat_fn)(uintptr_t)FW_FN_FILE_CREAT)
#define FP_FILE_WRITE      ((fp_file_write_fn)(uintptr_t)FW_FN_FILE_WRITE)
#define FP_FILE_CLOSE      ((fp_file_close_fn)(uintptr_t)FW_FN_FILE_CLOSE)
#define FP_PA_TO_VA        ((fp_pa_to_va_fn)(uintptr_t)FW_FN_PA_TO_VA)
#define FP_CV_FRAME_INVAL  ((fp_cv_frame_inval_fn)(uintptr_t)FW_FN_CV_FRAME_INVAL)
#define FP_GET_SUBJECT_DB  ((fp_get_subject_db_fn)(uintptr_t)FW_FN_CV_GET_SUBJECT_DB)
#define FP_SS_GET_GROUP    ((fp_ss_get_group_fn)(uintptr_t)FW_FN_SS_GET_GROUP)
#define FP_SS_MANUAL_SW    ((fp_ss_manual_switch_fn)(uintptr_t)FW_FN_SS_MANUAL_SWITCH)

static const char k_probe_path[] = "A:\\FACE_PROBE.BIN";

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
        anc->promotions = 0u;
        anc->pad = 0u;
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
    ctx->probe_state = Z502_FP_PROBE_IDLE;
    ctx->pad = 0u;
    anc->ctx = ctx;
    dmb_ish();
    return ctx;
}

/* Extract center (cx, cy) and size (w, h) from SubjectPart (verified via 0x410D02AC). */
static int read_part_box(const uint8_t *db, uint32_t cat, int8_t slot,
                         int16_t *cx, int16_t *cy, int16_t *w, int16_t *h) {
    if (!db || cat >= 14u || slot < 0 || (uint32_t)slot >= Z502_CV_MAX_GROUPS) {
        return 0;
    }
    const uint8_t *part = db + Z502_CV_BANK_OFF +
                          cat * Z502_CV_BANK_STRIDE +
                          (uint32_t)slot * Z502_CV_PART_STRIDE;
    uint32_t st = *(const uint32_t *)(part + 0x2C8u);
    if (st != 2u) { /* ACTIVE */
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
        /* Fallback to last detected size if size_src_mode == 0 (tracked) */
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

/* Return 1 iff group `gid` is an ACTIVE human subject (FaceInd -> HeadInd -> BodyInd). */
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
        anc->manual_gid = -1; /* changing mode clears any stale manual lock */
    }
}

uint32_t z502_face_probe_menu_get(void) {
    z502_fp_ctx_t *ctx = fp_get_ctx();
    if (!ctx) {
        return 0u;
    }
    return (ctx->probe_state != Z502_FP_PROBE_IDLE) ? 1u : 0u;
}

void z502_face_probe_menu_pick(uint32_t idx) {
    if (idx == 0u) {
        z502_fp_ctx_t *ctx = fp_get_ctx();
        if (ctx) {
            ctx->probe_state = Z502_FP_PROBE_IDLE;
        }
        return;
    }
    z502_fp_ctx_t *ctx = fp_get_or_alloc_ctx();
    if (ctx && ctx->probe_state == Z502_FP_PROBE_IDLE) {
        dmb_ish();
        ctx->probe_state = Z502_FP_PROBE_ARMED;
    }
}

/* ---- Direct-BL Hook 1: SubjectSelectService Auto Primary Select (0x410C0B94 -> 0x410C7CC0) ---- */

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
    if (anc && anc->manual_gid >= 0) {
        if (anc->manual_gid == cur_pri_gid) {
            return grp; /* User manually switched to this person: respect override! */
        }
        anc->manual_gid = -1; /* User's manually chosen person left frame: resume auto */
    }

    const uint8_t *db_bytes = (const uint8_t *)db;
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
        return grp;
    }

    /* Small anti-jitter hysteresis when current primary is also human */
    if (cur_is_human) {
        int32_t margin = (mode == Z502_FP_MODE_LARGEST) ? (cur_metric / 10) : 8;
        if (best_metric <= cur_metric + margin) {
            return grp;
        }
    }

    /* Native atomic primary switch (identical to Nikon's manual switch at 0x410C0AE8 -> 0x410C10EC) */
    *(volatile uint32_t *)(uintptr_t)(FW_SS_STATE_VA + Z502_SS_OFF_OVR_GID) = (uint32_t)win_gid;
    *(volatile uint32_t *)(uintptr_t)(FW_SS_STATE_VA + Z502_SS_OFF_OVR_ACTION) = 2u;
    *(volatile uint32_t *)(uintptr_t)(FW_SS_STATE_VA + Z502_SS_OFF_OVR_RANK) = 2u;
    if (anc) {
        anc->promotions++;
    }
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
            }
        }
    }
    return rc;
}

/* ---- Direct-BL Hook 3: Live CV Frame Snapshot (0x40FB8E20 -> 0x40FB8CE0) ---- */

static void copy_bytes(uint8_t *dst, const uint8_t *src, uint32_t n) {
    for (uint32_t i = 0u; i < n; i++) {
        dst[i] = src[i];
    }
}

static void zero_bytes(uint8_t *dst, uint32_t n) {
    for (uint32_t i = 0u; i < n; i++) {
        dst[i] = 0u;
    }
}

void z502_face_cv_frame_wrap(void *cv_in) {
    FP_CV_FRAME_INVAL(cv_in);
    if (!cv_in || !z502_gate_allows_features()) {
        return;
    }
    z502_fp_ctx_t *ctx = fp_get_ctx();
    if (!ctx || ctx->probe_state != Z502_FP_PROBE_ARMED) {
        return;
    }

    const uint8_t *in = (const uint8_t *)cv_in;
    const uint8_t *img = *(const uint8_t *const *)(in + 0x88u);
    if (!img) {
        return;
    }
    uint16_t stride = *(const uint16_t *)(img + 0x28u);
    int16_t height = *(const int16_t *)(img + 0x38u);
    if (stride == 0u || height <= 0) {
        return;
    }
    uint32_t total = (uint32_t)stride * (uint32_t)height;
    if (total == 0u) {
        return;
    }
    uint32_t copy_n = (total <= Z502_FP_PROBE_MAX_PLANE) ? total : Z502_FP_PROBE_MAX_PLANE;

    uint64_t pa0 = *(const uint64_t *)(img + 0x50u);
    uint64_t pa1 = *(const uint64_t *)(img + 0x58u);
    uint64_t pa2 = *(const uint64_t *)(img + 0x60u);
    if (pa0 == 0ull) {
        return;
    }
    const uint8_t *va0 = (const uint8_t *)FP_PA_TO_VA(pa0);
    if (!va0) {
        return;
    }
    const uint8_t *va1 = (pa1 != 0ull) ? (const uint8_t *)FP_PA_TO_VA(pa1) : NULL;
    const uint8_t *va2 = (pa2 != 0ull) ? (const uint8_t *)FP_PA_TO_VA(pa2) : NULL;

    /* Snapshot up to 2 active human face boxes directly from SubjectDb */
    const uint8_t *db = (const uint8_t *)FP_GET_SUBJECT_DB();
    int16_t fbox[2][4] = { { 0, 0, 0, 0 }, { 0, 0, 0, 0 } };
    uint32_t nf = 0u;
    if (db) {
        for (uint32_t gid = 0u; gid < Z502_CV_MAX_GROUPS && nf < 2u; gid++) {
            int16_t cx, cy, w, h;
            if (get_human_group_box(db, gid, &cx, &cy, &w, &h)) {
                fbox[nf][0] = cx;
                fbox[nf][1] = cy;
                fbox[nf][2] = w;
                fbox[nf][3] = h;
                nf++;
            }
        }
    }

    ctx->hdr.magic = 0x3150465Au; /* "ZFP1" */
    ctx->hdr.stride = stride;
    ctx->hdr.height = height;
    ctx->hdr.plane_bytes = copy_n;
    ctx->hdr.raw_flags = *(const uint32_t *)(img + 0x00u);
    ctx->hdr.raw_meta = *(const uint32_t *)(img + 0x20u);
    ctx->hdr.raw_meta2 = *(const uint32_t *)(img + 0x24u);
    ctx->hdr.raw_meta3 = *(const uint32_t *)(img + 0x34u);
    ctx->hdr.n_faces = nf;
    ctx->hdr.face0_cx = fbox[0][0];
    ctx->hdr.face0_cy = fbox[0][1];
    ctx->hdr.face0_w = fbox[0][2];
    ctx->hdr.face0_h = fbox[0][3];
    ctx->hdr.face1_cx = fbox[1][0];
    ctx->hdr.face1_cy = fbox[1][1];
    ctx->hdr.face1_w = fbox[1][2];
    ctx->hdr.face1_h = fbox[1][3];

    copy_bytes(&ctx->planes[0u], va0, copy_n);
    if (va1) {
        copy_bytes(&ctx->planes[Z502_FP_PROBE_MAX_PLANE], va1, copy_n);
    } else {
        zero_bytes(&ctx->planes[Z502_FP_PROBE_MAX_PLANE], copy_n);
    }
    if (va2) {
        copy_bytes(&ctx->planes[2u * Z502_FP_PROBE_MAX_PLANE], va2, copy_n);
    } else {
        zero_bytes(&ctx->planes[2u * Z502_FP_PROBE_MAX_PLANE], copy_n);
    }

    dmb_ish();
    ctx->probe_state = Z502_FP_PROBE_READY;
}

/* ---- 10 Hz CaptureService Tick (SD dump of A:\FACE_PROBE.BIN) ---- */

void z502_face_prio_tick(void) {
    if (!z502_gate_allows_features()) {
        return;
    }
    z502_fp_ctx_t *ctx = fp_get_ctx();
    if (!ctx || ctx->probe_state != Z502_FP_PROBE_READY) {
        return;
    }
    int32_t fd = FP_FILE_CREAT(k_probe_path, 0x20u);
    if (fd >= 0) {
        uint32_t actual = 0u;
        uint32_t hlen = (uint32_t)sizeof(z502_fp_probe_hdr_t);
        FP_DCACHE_CLEAN(&ctx->hdr, (uint64_t)hlen);
        (void)FP_FILE_WRITE(fd, &ctx->hdr, hlen, &actual);

        uint32_t plen = ctx->hdr.plane_bytes;
        if (plen > 0u && plen <= Z502_FP_PROBE_MAX_PLANE) {
            for (uint32_t p = 0u; p < 3u; p++) {
                uint8_t *src = &ctx->planes[p * Z502_FP_PROBE_MAX_PLANE];
                FP_DCACHE_CLEAN(src, (uint64_t)plen);
                (void)FP_FILE_WRITE(fd, src, plen, &actual);
            }
        }
        (void)FP_FILE_CLOSE(fd);
    }
    dmb_ish();
    ctx->probe_state = Z502_FP_PROBE_IDLE;
}
