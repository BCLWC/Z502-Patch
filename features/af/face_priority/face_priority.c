/* z502-patch — Multi-Face Priority AF Engine (Hook A1) & Live CV Frame Probe.
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss, 0 B static RAM).
 * Byte-verified against Nikon Z50II C1.03 (eg2295_0103d0.bi):
 *   - Hook 1 (0x40FB8E20 -> 0x40FB8CE0): calls stock CV frame cache-inval helper
 *     first; when one-shot probe is armed, snapshots the 3-plane CV input image
 *     (*(cv_in + 0x88): stride@+0x28, height@+0x38, PA planes@+0x50/+0x58/+0x60)
 *     into a lazily allocated heap buffer so the 10 Hz CaptureService thread can
 *     write A:\FACE_PROBE.BIN with zero SD I/O inside CvAlgorithmService.
 *   - Hook 2 (0x40FB8EB8 -> 0x40FC666C, Hook A1): runs right after SubjectSelectService
 *     fills SelectionList (0x0A03CF3EA0) and before CvAlgorithmService commits ranks
 *     to SubjectDb (*0x0A03CF5258). Respects manual L/R switch (SS_STATE+0x159C == 2)
 *     and strictly preserves 0x40FC666C invariants: count(rank==2) <= 1, count(rank==1) <= 2.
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
typedef void     (*fp_commit_sel_fn)(void *commit_ctx);

#define FP_HEAP_ALLOC      ((fp_heap_alloc_fn)(uintptr_t)FW_FN_HEAP_ALLOC)
#define FP_DCACHE_CLEAN    ((fp_dcache_clean_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)
#define FP_FILE_CREAT      ((fp_file_creat_fn)(uintptr_t)FW_FN_FILE_CREAT)
#define FP_FILE_WRITE      ((fp_file_write_fn)(uintptr_t)FW_FN_FILE_WRITE)
#define FP_FILE_CLOSE      ((fp_file_close_fn)(uintptr_t)FW_FN_FILE_CLOSE)
#define FP_PA_TO_VA        ((fp_pa_to_va_fn)(uintptr_t)FW_FN_PA_TO_VA)
#define FP_CV_FRAME_INVAL  ((fp_cv_frame_inval_fn)(uintptr_t)FW_FN_CV_FRAME_INVAL)
#define FP_GET_SUBJECT_DB  ((fp_get_subject_db_fn)(uintptr_t)FW_FN_CV_GET_SUBJECT_DB)
#define FP_COMMIT_SEL      ((fp_commit_sel_fn)(uintptr_t)FW_FN_CV_COMMIT_SELECTION)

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

static z502_fp_ctx_t *fp_get_ctx(void) {
    volatile z502_fp_anchor_t *anc = fp_anchor_ptr();
    if (!anc || anc->magic != Z502_FP_ANCHOR_MAGIC) {
        return NULL;
    }
    return anc->ctx;
}

static z502_fp_ctx_t *fp_get_or_alloc_ctx(void) {
    volatile z502_fp_anchor_t *anc = fp_anchor_ptr();
    if (!anc) {
        return NULL;
    }
    if (anc->magic == Z502_FP_ANCHOR_MAGIC && anc->ctx != NULL) {
        return anc->ctx;
    }
    void *raw = FP_HEAP_ALLOC((uint32_t)(sizeof(z502_fp_ctx_t) + 64u), FW_HEAP_POOL_DEFAULT);
    if (!raw) {
        return NULL;
    }
    uintptr_t aligned = ((uintptr_t)raw + 63ull) & ~63ull;
    z502_fp_ctx_t *ctx = (z502_fp_ctx_t *)aligned;
    ctx->probe_state = Z502_FP_PROBE_IDLE;
    ctx->promotions = 0u;
    ctx->last_face_count = 0u;
    anc->ctx = ctx;
    dmb_ish();
    anc->magic = Z502_FP_ANCHOR_MAGIC;
    return ctx;
}

static int is_human_cat(int32_t cat) {
    return (cat == (int32_t)Z502_CV_CAT_FACE_IND ||
            cat == (int32_t)Z502_CV_CAT_BODY_IND ||
            cat == (int32_t)Z502_CV_CAT_HEAD_IND ||
            cat == (int32_t)Z502_CV_CAT_LEYE_IND ||
            cat == (int32_t)Z502_CV_CAT_REYE_IND);
}

/* Extract (cx, cy, w, h) from SubjectPart (+0x2A0 pos_src_mode, +0x298 size_src_mode) */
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
    if (pm == 1u) {
        *cx = *(const int16_t *)(part + 0x0D0u);
        *cy = *(const int16_t *)(part + 0x0D2u);
    } else if (pm == 2u) {
        *cx = *(const int16_t *)(part + 0x260u);
        *cy = *(const int16_t *)(part + 0x262u);
    } else {
        *cx = *(const int16_t *)(part + 0x234u);
        *cy = *(const int16_t *)(part + 0x236u);
    }
    if (sm == 1u) {
        *w = *(const int16_t *)(part + 0x0D4u);
        *h = *(const int16_t *)(part + 0x0D6u);
    } else if (sm == 2u) {
        *w = *(const int16_t *)(part + 0x264u);
        *h = *(const int16_t *)(part + 0x266u);
    } else {
        *w = *(const int16_t *)(part + 0x230u);
        *h = *(const int16_t *)(part + 0x232u);
    }
    return (*w > 0 && *h > 0) ? 1 : 0;
}

static int get_entry_face_box(const uint8_t *db, const uint8_t *entry,
                              int16_t *cx, int16_t *cy, int16_t *w, int16_t *h) {
    int32_t gid = *(const int32_t *)(entry + 0x04u);
    int32_t cat = *(const int32_t *)(entry + 0x30u);
    if (db && gid >= 0 && (uint32_t)gid < Z502_CV_MAX_GROUPS) {
        const uint8_t *grp = db + 0x20u + (uint32_t)gid * Z502_CV_GROUP_STRIDE;
        if (*(const uint32_t *)(grp + 0x34u) == 2u) {
            int8_t face_slot = *(const int8_t *)(grp + Z502_CV_CAT_FACE_IND);
            if (read_part_box(db, Z502_CV_CAT_FACE_IND, face_slot, cx, cy, w, h)) {
                return 1;
            }
            if (cat >= 0 && cat < 14) {
                int8_t pslot = *(const int8_t *)(grp + (uint32_t)cat);
                if (read_part_box(db, (uint32_t)cat, pslot, cx, cy, w, h)) {
                    return 1;
                }
            }
        }
    }
    /* Fallback to SelectionEntry rect (+0x08..+0x0F) */
    int16_t rx = *(const int16_t *)(entry + 0x08u);
    int16_t ry = *(const int16_t *)(entry + 0x0Au);
    int16_t rw = *(const int16_t *)(entry + 0x0Cu);
    int16_t rh = *(const int16_t *)(entry + 0x0Eu);
    if (rw > 0 && rh > 0) {
        *cx = rx;
        *cy = ry;
        *w = rw;
        *h = rh;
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

/* ---- Direct-BL Hook 1: Live CV Frame Snapshot (0x40FB8E20 -> 0x40FB8CE0) ---- */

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

    ctx->hdr.magic = 0x3150465Au; /* "ZFP1" */
    ctx->hdr.stride = stride;
    ctx->hdr.height = height;
    ctx->hdr.plane_bytes = copy_n;
    ctx->hdr.raw_flags = *(const uint32_t *)(img + 0x00u);
    ctx->hdr.raw_meta = *(const uint32_t *)(img + 0x20u);
    ctx->hdr.raw_meta2 = *(const uint32_t *)(img + 0x24u);
    ctx->hdr.raw_meta3 = *(const uint32_t *)(img + 0x34u);
    ctx->hdr.n_faces = ctx->last_face_count;
    ctx->hdr.face0_cx = ctx->last_faces[0][0];
    ctx->hdr.face0_cy = ctx->last_faces[0][1];
    ctx->hdr.face0_w = ctx->last_faces[0][2];
    ctx->hdr.face0_h = ctx->last_faces[0][3];
    ctx->hdr.face1_cx = ctx->last_faces[1][0];
    ctx->hdr.face1_cy = ctx->last_faces[1][1];
    ctx->hdr.face1_w = ctx->last_faces[1][2];
    ctx->hdr.face1_h = ctx->last_faces[1][3];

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

/* ---- Direct-BL Hook 2: Multi-Face Priority Commit (Hook A1: 0x40FB8EB8 -> 0x40FC666C) ---- */

void z502_face_commit_sel_wrap(void *commit_ctx) {
    if (!commit_ctx || !z502_gate_allows_features()) {
        FP_COMMIT_SEL(commit_ctx);
        return;
    }

    uint8_t *cctx = (uint8_t *)commit_ctx;
    uint8_t *sl = *(uint8_t **)(cctx + 0x38u);
    if (!sl) {
        FP_COMMIT_SEL(commit_ctx);
        return;
    }
    int32_t cnt = *(const int32_t *)(sl + 0x00u);
    if (cnt <= 0 || cnt > (int32_t)Z502_CV_MAX_SEL_ENTRIES) {
        FP_COMMIT_SEL(commit_ctx);
        return;
    }

    const uint8_t *db = (const uint8_t *)FP_GET_SUBJECT_DB();
    z502_fp_ctx_t *ctx = fp_get_ctx();

    /* Record top-2 detected face boxes for probe metadata even if mode == OFF */
    if (ctx && ctx->probe_state == Z502_FP_PROBE_ARMED) {
        uint32_t nf = 0u;
        for (int32_t i = 0; i < cnt && nf < 2u; i++) {
            uint8_t *ent = sl + 4u + (uint32_t)i * Z502_CV_SEL_ENTRY_STRIDE;
            uint32_t act = *(const uint32_t *)(ent + 0x00u);
            int32_t cat = *(const int32_t *)(ent + 0x30u);
            if (act == 2u && is_human_cat(cat)) {
                int16_t cx, cy, w, h;
                if (get_entry_face_box(db, ent, &cx, &cy, &w, &h)) {
                    ctx->last_faces[nf][0] = cx;
                    ctx->last_faces[nf][1] = cy;
                    ctx->last_faces[nf][2] = w;
                    ctx->last_faces[nf][3] = h;
                    nf++;
                }
            }
        }
        ctx->last_face_count = nf;
    }

    uint32_t mode = load_mode();
    if (mode == Z502_FP_MODE_OFF || cnt < 2) {
        FP_COMMIT_SEL(commit_ctx);
        return;
    }

    /* Respect user manual Left/Right multi-selector override (SS_STATE+0x159C == 2) */
    uint32_t manual_reason = *(const volatile uint32_t *)(uintptr_t)(FW_SS_STATE_VA + Z502_SS_OFF_MANUAL_REASON);
    if (manual_reason == 2u) {
        FP_COMMIT_SEL(commit_ctx);
        return;
    }

    int32_t pri_idx = -1;
    int32_t win_idx = -1;
    int32_t best_metric = 0;
    uint32_t human_cnt = 0u;

    for (int32_t i = 0; i < cnt; i++) {
        uint8_t *ent = sl + 4u + (uint32_t)i * Z502_CV_SEL_ENTRY_STRIDE;
        uint32_t act = *(const uint32_t *)(ent + 0x00u);
        uint32_t rank = *(const uint32_t *)(ent + 0x38u);
        if (act == 0u) {
            continue;
        }
        if (rank == Z502_CV_RANK_PRIMARY) {
            pri_idx = i;
        }
        int32_t cat = *(const int32_t *)(ent + 0x30u);
        if (act != 2u || !is_human_cat(cat)) {
            continue;
        }
        int16_t cx, cy, w, h;
        if (!get_entry_face_box(db, ent, &cx, &cy, &w, &h)) {
            continue;
        }
        human_cnt++;
        int32_t metric;
        if (mode == Z502_FP_MODE_LEFT) {
            metric = -(int32_t)cx; /* smaller cx wins */
        } else if (mode == Z502_FP_MODE_RIGHT) {
            metric = (int32_t)cx;  /* larger cx wins */
        } else {
            metric = (int32_t)w * (int32_t)h; /* larger area wins */
        }
        if (win_idx < 0 || metric > best_metric) {
            win_idx = i;
            best_metric = metric;
        }
    }

    if (human_cnt >= 2u && win_idx >= 0 && win_idx != pri_idx) {
        uint8_t *win_ent = sl + 4u + (uint32_t)win_idx * Z502_CV_SEL_ENTRY_STRIDE;
        uint32_t win_old_rank = *(uint32_t *)(win_ent + 0x38u);
        if (pri_idx >= 0) {
            uint8_t *pri_ent = sl + 4u + (uint32_t)pri_idx * Z502_CV_SEL_ENTRY_STRIDE;
            *(uint32_t *)(pri_ent + 0x38u) = win_old_rank;
        }
        *(uint32_t *)(win_ent + 0x38u) = Z502_CV_RANK_PRIMARY;
        if (ctx) {
            ctx->promotions++;
        }
    }

    FP_COMMIT_SEL(commit_ctx);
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
