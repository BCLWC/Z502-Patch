/* z502-patch — Multi-Face Priority AF Engine & Live CV Frame Probe (Z50II C1.03). */
#ifndef Z502_FACE_PRIORITY_H
#define Z502_FACE_PRIORITY_H

#include <stdint.h>
#include "fw_api.h"

#define Z502_FP_ANCHOR_MAGIC      0x46505249u /* "FPRI" */

/* Persisted priority modes (Word3 0x0F2C bits 3..5) */
#define Z502_FP_MODE_OFF          0u
#define Z502_FP_MODE_LEFT         1u          /* Leftmost human face */
#define Z502_FP_MODE_RIGHT        2u          /* Rightmost human face */
#define Z502_FP_MODE_LARGEST      3u          /* Largest / closest human face (max w*h) */
#define Z502_FP_MODE_COUNT        4u

/* EXPEED 7 SubjectDb / SelectionList constants (byte-verified on Z50II C1.03) */
#define Z502_CV_MAX_GROUPS        26u
#define Z502_CV_MAX_SEL_ENTRIES   32u
#define Z502_CV_GROUP_STRIDE      0x50u
#define Z502_CV_BANK_OFF          0x848u
#define Z502_CV_BANK_STRIDE       0x4AC8u
#define Z502_CV_PART_STRIDE       0x2E0u
#define Z502_CV_SEL_ENTRY_STRIDE  0x5Cu

#define Z502_CV_CAT_FACE_IND      0u
#define Z502_CV_CAT_BODY_IND      1u
#define Z502_CV_CAT_HEAD_IND      2u
#define Z502_CV_CAT_LEYE_IND      4u
#define Z502_CV_CAT_REYE_IND      5u

#define Z502_CV_RANK_CANDIDATE    0u
#define Z502_CV_RANK_SECONDARY    1u
#define Z502_CV_RANK_PRIMARY      2u

#define Z502_SS_OFF_MANUAL_REASON 0x159Cu     /* u32 == 2 ONLY on user manual L/R switch */

/* One-shot live CV frame probe dump states */
#define Z502_FP_PROBE_IDLE        0u
#define Z502_FP_PROBE_ARMED       1u
#define Z502_FP_PROBE_READY       2u

/* Max per-plane capture size (256 KiB x 3 planes = 768 KiB lazy heap, only on probe arm!) */
#define Z502_FP_PROBE_MAX_PLANE   (256u * 1024u)

typedef struct {
    uint32_t magic;       /* 0x3150465Au = "ZFP1" */
    uint16_t stride;
    int16_t  height;
    uint32_t plane_bytes; /* actual copied bytes per plane */
    uint32_t n_faces;     /* active FaceInd count on snapshot frame */
    int16_t  face0_cx;
    int16_t  face0_cy;
    int16_t  face0_w;
    int16_t  face0_h;
    int16_t  face1_cx;
    int16_t  face1_cy;
    int16_t  face1_w;
    int16_t  face1_h;
    uint32_t raw_flags;   /* *(u32*)(img + 0x00) / format hint */
    uint32_t raw_meta;    /* *(u32*)(img + 0x20) / width/height hint */
    uint32_t raw_meta2;   /* *(u32*)(img + 0x24) */
    uint32_t raw_meta3;   /* *(u32*)(img + 0x34) */
} z502_fp_probe_hdr_t;

typedef struct {
    volatile uint32_t probe_state;
    uint32_t          promotions;
    uint32_t          last_face_count;
    int16_t           last_faces[2][4]; /* [0..1] = (cx, cy, w, h) */
    z502_fp_probe_hdr_t hdr __attribute__((aligned(64)));
    uint8_t           planes[3u * Z502_FP_PROBE_MAX_PLANE] __attribute__((aligned(64)));
} z502_fp_ctx_t;

typedef struct {
    uint32_t       magic;
    uint32_t       pad;
    z502_fp_ctx_t *ctx;
} z502_fp_anchor_t;

/* Menu callbacks (Photo Shooting Menu 0x01A -> 0x0BC) */
uint32_t z502_face_prio_menu_get(void);
void     z502_face_prio_menu_pick(uint32_t idx);
uint32_t z502_face_probe_menu_get(void);
void     z502_face_probe_menu_pick(uint32_t idx);

/* 10 Hz CaptureService tick (writes A:\FACE_PROBE.BIN when READY) */
void     z502_face_prio_tick(void);

/* Direct-BL hook wrappers */
void     z502_face_cv_frame_wrap(void *cv_in);
void     z502_face_commit_sel_wrap(void *commit_ctx);

#endif /* Z502_FACE_PRIORITY_H */
