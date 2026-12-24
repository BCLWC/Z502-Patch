/* z502-patch — Multi-Face Priority AF & VIP Face Registration Engine (Z50II C1.03). */
#ifndef Z502_FACE_PRIORITY_H
#define Z502_FACE_PRIORITY_H

#include <stdint.h>
#include "fw_api.h"
#include "face_reid.h"

#define Z502_FP_ANCHOR_MAGIC      0x46505232u /* "FPR2" */

/* Persisted priority modes (Word3 0x0F2C bits 3..5) */
#define Z502_FP_MODE_OFF          0u
#define Z502_FP_MODE_LEFT         1u          /* Leftmost human face */
#define Z502_FP_MODE_RIGHT        2u          /* Rightmost human face */
#define Z502_FP_MODE_LARGEST      3u          /* Largest / closest human face (max w*h) */
#define Z502_FP_MODE_VIP          4u          /* Registered VIP face priority (VIP 1..8) */
#define Z502_FP_MODE_COUNT        5u

/* VIP Enroll menu commands (Photo Shooting Menu -> 注册人脸) */
#define Z502_FP_ENROLL_IDLE       0u
#define Z502_FP_ENROLL_VIP1       1u
#define Z502_FP_ENROLL_VIP2       2u
#define Z502_FP_ENROLL_VIP3       3u
#define Z502_FP_ENROLL_VIP4       4u
#define Z502_FP_ENROLL_CLEAR      5u
#define Z502_FP_ENROLL_COUNT      6u

/* EXPEED 7 SubjectDb & SubjectSelectService constants (byte-verified on Z50II C1.03) */
#define Z502_CV_MAX_GROUPS        26u
#define Z502_CV_GROUP_STRIDE      0x50u
#define Z502_CV_BANK_OFF          0x848u
#define Z502_CV_BANK_STRIDE       0x4AC8u
#define Z502_CV_PART_STRIDE       0x2E0u

/* SubjectGroup part_slot[0..5] verified via 0x410CDA68 jt_w3_human */
#define Z502_CV_CAT_FACE_IND      0u
#define Z502_CV_CAT_HEAD_IND      1u
#define Z502_CV_CAT_BODY_IND      2u

/* SubjectSelectService (0x0A049CC430) primary override entry offsets (verified 0x410C0AE8) */
#define Z502_SS_OFF_OVR_ACTION    0x1564u     /* u32: 2 = EXISTING override */
#define Z502_SS_OFF_OVR_GID       0x1568u     /* u32: target group_id (0..25) */
#define Z502_SS_OFF_OVR_RANK      0x159Cu     /* u32: 2 = PRIMARY (0x1564 + 0x38) */
#define Z502_SS_OFF_CUR_PRI_GID   0x1C08u     /* i32: current primary group_id */

/* Async CV snapshot handshake states */
#define Z502_FP_SNAP_IDLE         0u
#define Z502_FP_SNAP_WANT         1u
#define Z502_FP_SNAP_READY        2u

/* Hardware-verified Z50II CV frame is 176x118 (stride 192 = 22,656 B/plane); 32 KiB cap */
#define Z502_FP_MAX_PLANE_BYTES   (32u * 1024u)
#define Z502_FP_MAX_SNAP_FACES    4u

typedef struct {
    int32_t gid;
    int16_t px_cx;
    int16_t px_cy;
    int16_t px_w;
    int16_t px_h;
} z502_fp_snap_face_t;

/* Lazily allocated heap workspace (~280 KiB) — ONLY allocated when VIP mode or Enroll is used! */
typedef struct {
    volatile uint32_t snap_state;
    volatile uint32_t enroll_cmd;           /* 0=idle, 1..4=enroll VIP1..4, 5=clear all */
    volatile uint32_t enroll_shutter_fired; /* set to 1 by 0x40E7CAC4 when user takes a photo */
    uint32_t          cv_div;               /* throttle live enroll preview caching */
    uint32_t          tick_div;
    uint32_t          face_rr;              /* round-robin cursor across snap_faces */
    uint8_t           land5_loaded;
    uint8_t           a1a_loaded;
    uint8_t           gal_loaded;
    uint8_t           models_checked;

    uint16_t          snap_w;
    uint16_t          snap_h;
    uint16_t          snap_stride;
    uint16_t          snap_n_faces;
    int32_t           snap_pri_gid;
    z502_fp_snap_face_t snap_faces[Z502_FP_MAX_SNAP_FACES];

    /* Per-group VIP recognition cache (refreshed asynchronously at 5 Hz) */
    int8_t            gid_vip[Z502_CV_MAX_GROUPS];   /* -1 = unknown/non-VIP, 0..7 = VIP slot */
    uint8_t           gid_ttl[Z502_CV_MAX_GROUPS];   /* remaining validity ticks (10 Hz) */
    int16_t           gid_score[Z502_CV_MAX_GROUPS]; /* last Q15 cosine score */

    /* Models, Gallery & Pure-Integer Inference Scratchpads (64B DMA-aligned) */
    z502_vip_gallery_t gal __attribute__((aligned(64)));
    uint8_t           land5_blob[Z502_LAND5_BYTES + 32u] __attribute__((aligned(64)));
    uint8_t           a1a_blob[Z502_A1A_BYTES + 32u] __attribute__((aligned(64)));
    int8_t            ws_in48[Z502_REID_IN48_BYTES] __attribute__((aligned(64)));
    int8_t            ws_in64[Z502_REID_IN64_BYTES] __attribute__((aligned(64)));
    int8_t            ws_scratch[Z502_REID_SCRATCH_BYTES] __attribute__((aligned(64)));
    uint8_t           planes[3u * Z502_FP_MAX_PLANE_BYTES] __attribute__((aligned(64)));
} z502_fp_ctx_t;

/* Stored inside TEXT_INIT slot 0x129 (51 B, 8B-aligned -> 44 B usable). 0 B heap when OFF/L/R/Max! */
typedef struct {
    uint32_t       magic;
    int32_t        manual_gid;      /* >= 0 when user manually switched with L/R arrow; -1 = auto */
    volatile int32_t vip_target_gid;/* highest-priority matched VIP group_id, or -1 */
    volatile int32_t vip_target_slot;
    uint8_t        manual_grace;    /* grace frames after arrow press before cur_pri catches up */
    uint8_t        manual_miss;     /* consecutive frames cur_pri != manual_gid before release */
    uint8_t        switch_cooldown; /* post-switch cooldown frames (prevents 60fps hammering) */
    uint8_t        cand_streak;     /* consecutive frames cand_gid won (debounce >= 4) */
    int8_t         cand_gid;        /* candidate winning gid being debounced */
    uint8_t        _pad[3];
    uint32_t       promotions;
    z502_fp_ctx_t *ctx;             /* lazily allocated ONLY when VIP mode or Enroll is active */
} z502_fp_anchor_t;

_Static_assert(sizeof(z502_fp_anchor_t) <= 40u, "anchor must fit in 8B-aligned 51B slot 0x129");

/* Menu callbacks (Photo Shooting Menu 0x01A -> 0x0BC) */
uint32_t z502_face_prio_menu_get(void);
void     z502_face_prio_menu_pick(uint32_t idx);
uint32_t z502_face_enroll_menu_get(void);
void     z502_face_enroll_menu_pick(uint32_t idx);

/* 10 Hz CaptureService background worker (lazy model load, VIP Re-ID, on-camera enroll) */
void     z502_face_prio_tick(void);

/* Direct-BL hook wrappers */
void    *z502_face_ss_select_wrap(void *db, int32_t cur_pri_gid);
int32_t  z502_face_ss_manual_wrap(void *db, uint32_t dir, int32_t *out_gid, void *a3, void *a4);
void     z502_face_cv_frame_wrap(void *cv_in);
uint32_t z502_face_shutter_enroll_wrap(void);

#endif /* Z502_FACE_PRIORITY_H */
