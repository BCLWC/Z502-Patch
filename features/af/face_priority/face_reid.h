/* z502-patch — Clean-Room Pure-Integer ARM64 INT8 Face Re-ID & 5-Pt Aligner (Z50II C1.03).
 *
 * SPDX-License-Identifier: AGPL-3.0-or-later
 *
 * Implements a freestanding, zero-FP, zero-NEON (-mgeneral-regs-only), pure-RO
 * (.data=0, .bss=0) INT8 inference engine compatible with the public Z8L5 (29,984 B)
 * 5-point landmark model and Z8FA v2 (106,592 B) MobileFaceNet embedding model formats,
 * plus the Z5VG v1 8-person VIP gallery format (2,048 B, CRC32 protected).
 */
#ifndef Z502_FACE_REID_H
#define Z502_FACE_REID_H

#include <stddef.h>
#include <stdint.h>

/* Public binary model format identifiers & exact sizes */
#define Z502_LAND5_MAGIC        0x354C385Au /* "Z8L5" */
#define Z502_LAND5_VERSION      1u
#define Z502_LAND5_BYTES        29984u

#define Z502_A1A_MAGIC          0x4146385Au /* "Z8FA" */
#define Z502_A1A_VERSION        2u
#define Z502_A1A_BYTES          106592u

/* Workspace sizes (caller/heap-backed; never on stack or static SRAM) */
#define Z502_REID_IN48_BYTES    (48u * 48u * 4u)   /*  9,216 B */
#define Z502_REID_IN64_BYTES    (64u * 64u * 4u)   /* 16,384 B */
#define Z502_REID_SCRATCH_BYTES 40960u             /* 16K buf_a + 16K buf_b + 8K res */

/* Z50II VIP Face Gallery format ("Z5VG" v1, 2,048 B, 8 VIP slots x 3 samples) */
#define Z502_VIP_GAL_MAGIC      0x4756355Au /* "Z5VG" */
#define Z502_VIP_GAL_VERSION    1u
#define Z502_VIP_MAX_PERSONS    8u
#define Z502_VIP_MAX_SAMPLES    3u
#define Z502_VIP_EMB_DIM        64u

/* Cosine similarity threshold in Q15 (18022 / 32768 = 0.550) */
#define Z502_VIP_MATCH_THR_Q15  18022

typedef struct {
    int32_t bias;
    int32_t mult_q31;
} z502_qparam_t;

typedef struct {
    uint8_t valid;
    uint8_t enabled;
    uint8_t n_samples;    /* 0..3 */
    uint8_t next_slot;    /* ring write cursor 0..2 */
    int8_t  emb[Z502_VIP_MAX_SAMPLES][Z502_VIP_EMB_DIM]; /* 192 B */
    char    label[16];
    uint8_t reserved[40];
} z502_vip_person_t; /* 252 B */

typedef struct {
    uint32_t magic;       /* Z502_VIP_GAL_MAGIC ("Z5VG") */
    uint32_t version;     /* 1 */
    uint32_t crc32;       /* IEEE CRC32 over bytes [32 .. sizeof-1] */
    uint32_t count;       /* number of valid VIP persons (0..8) */
    uint32_t model_fp;    /* FACEMDL_A1A model_fingerprint (0 = any) */
    uint32_t reserved[3];
    z502_vip_person_t persons[Z502_VIP_MAX_PERSONS]; /* 8 * 252 = 2,016 B */
} z502_vip_gallery_t; /* 32 + 2,016 = 2,048 B */

_Static_assert(sizeof(z502_vip_person_t) == 252u, "vip_person must be 252 B");
_Static_assert(sizeof(z502_vip_gallery_t) == 2048u, "vip_gallery must be 2048 B");

/* IEEE 802.3 CRC32 (bit-by-bit, 0 B table in .rodata) */
uint32_t z502_reid_crc32(const uint8_t *buf, uint32_t len);

/* Validate loaded binary models (magic, version, total_bytes, IEEE CRC32) */
int z502_land5_validate(const uint8_t *blob, uint32_t len);
int z502_a1a_validate(const uint8_t *blob, uint32_t len);

/* Run 48x48x4 INT8 -> 10 Q12 landmarks [Lx,Ly, Rx,Ry, Nx,Ny, MLx,MLy, MRx,MRy] */
void z502_land5_infer(const uint8_t *blob, const int8_t *in48,
                      int8_t *scratch, int32_t out_pts_q12[10]);

/* Run 64x64x4 INT8 -> 64-D L2-normalized Q7 embedding [-127..127] */
void z502_a1a_infer(const uint8_t *blob, const int8_t *in64,
                    int8_t *scratch, int8_t out_emb[64]);

/* Extract 64-D Q7 embedding from a planar YUV444 frame + face box (in pixel coords).
 * If land5_blob != NULL, runs 5-pt alignment first; falls back to box crop if degenerate. */
int z502_reid_extract_yuv444(
    const uint8_t *y_plane, const uint8_t *u_plane, const uint8_t *v_plane,
    int32_t img_w, int32_t img_h, int32_t stride,
    int32_t cx, int32_t cy, int32_t bw, int32_t bh,
    const uint8_t *land5_blob, const uint8_t *a1a_blob,
    int8_t *ws_in48, int8_t *ws_in64, int8_t *ws_scratch,
    int8_t out_emb[64]);

/* Q15 cosine similarity in [-32768..32767] between two Q7 L2-normalized vectors */
int32_t z502_reid_cosine_q15(const int8_t a[64], const int8_t b[64]);

/* Gallery helpers */
void z502_vip_gal_init(z502_vip_gallery_t *gal, uint32_t model_fp);
void z502_vip_gal_seal(z502_vip_gallery_t *gal);
int  z502_vip_gal_verify(const z502_vip_gallery_t *gal);
int  z502_vip_gal_enroll(z502_vip_gallery_t *gal, uint32_t slot, const int8_t emb[64]);
int  z502_vip_gal_match(const z502_vip_gallery_t *gal, const int8_t emb[64],
                        int32_t threshold_q15, int32_t *out_score_q15);

#endif /* Z502_FACE_REID_H */
