/* z502-patch — Clean-Room Pure-Integer ARM64 INT8 Face Re-ID & 5-Pt Aligner.
 *
 * SPDX-License-Identifier: AGPL-3.0-or-later
 *
 * Zero FP, zero NEON (-mgeneral-regs-only), zero .data, zero .bss.
 * Compatible with public Z8L5 (29,984 B) and Z8FA v2 (106,592 B) weight blobs.
 */
#include "face_reid.h"

/* ---- Pure-Integer Math Helpers ---- */

uint32_t z502_reid_crc32(const uint8_t *buf, uint32_t len) {
    uint32_t crc = 0xFFFFFFFFu;
    for (uint32_t i = 0u; i < len; i++) {
        crc ^= (uint32_t)buf[i];
        for (uint32_t b = 0u; b < 8u; b++) {
            uint32_t mask = -(crc & 1u);
            crc = (crc >> 1) ^ (0xEDB88320u & mask);
        }
    }
    return ~crc;
}

static uint32_t rd_u32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline int32_t qrdmulh_s32(int32_t a, int32_t b) {
    if (a == (int32_t)0x80000000u && b == (int32_t)0x80000000u) {
        return 0x7FFFFFFF;
    }
    int64_t ab = (int64_t)a * (int64_t)b;
    int64_t nudge = (ab >= 0) ? (1LL << 30) : (1LL - (1LL << 30));
    return (int32_t)((ab + nudge) >> 31);
}

static inline int32_t rshl_s32(int32_t x, int8_t sh) {
    if (sh >= 0) {
        return (int32_t)((uint32_t)x << (uint32_t)sh);
    }
    int32_t r = -(int32_t)sh;
    int64_t rounded = (int64_t)x + (1LL << (r - 1));
    return (int32_t)(rounded >> r);
}

static inline int8_t clamp_i8(int32_t v, int relu) {
    int32_t lo = relu ? 0 : -127;
    if (v < lo) return (int8_t)lo;
    if (v > 127) return 127;
    return (int8_t)v;
}

static inline int32_t requant_s32(int32_t acc, const z502_qparam_t *qp, int8_t sh) {
    return rshl_s32(qrdmulh_s32(acc + qp->bias, qp->mult_q31), sh);
}

static uint32_t isqrt64(uint64_t n) {
    if (n == 0ull) return 0u;
    uint64_t x = n;
    uint64_t y = (x + 1ull) >> 1;
    while (y < x) {
        x = y;
        y = (x + n / x) >> 1;
    }
    return (uint32_t)x;
}

/* ---- Core INT8 Tensor Operators (NHWC, Pure Integer) ---- */

static void op_conv3x3_s2_c4(
    const int8_t *in, int32_t h, int32_t w, int32_t cout,
    const int8_t *wt, const z502_qparam_t *qp, const int8_t *sh,
    int8_t *out)
{
    int32_t oh = h >> 1;
    int32_t ow = w >> 1;
    for (int32_t oy = 0; oy < oh; oy++) {
        for (int32_t ox = 0; ox < ow; ox++) {
            int8_t *dst = out + (oy * ow + ox) * cout;
            for (int32_t oc = 0; oc < cout; oc++) {
                const int8_t *w_oc = wt + oc * 36;
                int32_t acc = 0;
                for (int32_t ky = 0; ky < 3; ky++) {
                    int32_t iy = (oy << 1) + ky - 1;
                    if (iy < 0 || iy >= h) continue;
                    for (int32_t kx = 0; kx < 3; kx++) {
                        int32_t ix = (ox << 1) + kx - 1;
                        if (ix < 0 || ix >= w) continue;
                        const int8_t *ip = in + (iy * w + ix) * 4;
                        const int8_t *wp = w_oc + (ky * 3 + kx) * 4;
                        acc += (int32_t)ip[0] * (int32_t)wp[0] +
                               (int32_t)ip[1] * (int32_t)wp[1] +
                               (int32_t)ip[2] * (int32_t)wp[2];
                    }
                }
                dst[oc] = clamp_i8(requant_s32(acc, &qp[oc], sh[oc]), 1);
            }
        }
    }
}

static void op_dw3x3(
    const int8_t *in, int32_t h, int32_t w, int32_t ch, int32_t stride,
    const int8_t *wt, const z502_qparam_t *qp, const int8_t *sh,
    int8_t *out)
{
    int32_t oh = (stride == 2) ? (h >> 1) : h;
    int32_t ow = (stride == 2) ? (w >> 1) : w;
    for (int32_t oy = 0; oy < oh; oy++) {
        for (int32_t ox = 0; ox < ow; ox++) {
            int8_t *dst = out + (oy * ow + ox) * ch;
            for (int32_t c = 0; c < ch; c++) {
                int32_t acc = 0;
                for (int32_t ky = 0; ky < 3; ky++) {
                    int32_t iy = oy * stride + ky - 1;
                    if (iy < 0 || iy >= h) continue;
                    for (int32_t kx = 0; kx < 3; kx++) {
                        int32_t ix = ox * stride + kx - 1;
                        if (ix < 0 || ix >= w) continue;
                        acc += (int32_t)in[(iy * w + ix) * ch + c] *
                               (int32_t)wt[(ky * 3 + kx) * ch + c];
                    }
                }
                dst[c] = clamp_i8(requant_s32(acc, &qp[c], sh[c]), 1);
            }
        }
    }
}

static void op_pw1x1(
    const int8_t *in, int32_t pixels, int32_t cin, int32_t cout,
    const int8_t *wt, const z502_qparam_t *qp, const int8_t *sh,
    int relu, const int8_t *res, int8_t *out)
{
    for (int32_t p = 0; p < pixels; p++) {
        const int8_t *ip = in + p * cin;
        int8_t *dst = out + p * cout;
        const int8_t *rp = res ? (res + p * cout) : NULL;
        for (int32_t oc = 0; oc < cout; oc++) {
            const int8_t *wp = wt + oc * cin;
            int32_t acc = 0;
            for (int32_t ic = 0; ic < cin; ic += 4) {
                acc += (int32_t)ip[ic]     * (int32_t)wp[ic] +
                       (int32_t)ip[ic + 1] * (int32_t)wp[ic + 1] +
                       (int32_t)ip[ic + 2] * (int32_t)wp[ic + 2] +
                       (int32_t)ip[ic + 3] * (int32_t)wp[ic + 3];
            }
            int32_t v = (int32_t)clamp_i8(requant_s32(acc, &qp[oc], sh[oc]), relu);
            if (rp) {
                v += (int32_t)rp[oc];
                v = (int32_t)clamp_i8(v, 0);
            }
            dst[oc] = (int8_t)v;
        }
    }
}

static void op_gdc4x4(
    const int8_t *in, int32_t ch,
    const int8_t *wt, const z502_qparam_t *qp, const int8_t *sh,
    int8_t *out)
{
    for (int32_t c = 0; c < ch; c++) {
        int32_t acc = 0;
        for (int32_t p = 0; p < 16; p++) {
            acc += (int32_t)in[p * ch + c] * (int32_t)wt[p * ch + c];
        }
        out[c] = clamp_i8(requant_s32(acc, &qp[c], sh[c]), 0);
    }
}

static void op_fc_s32(
    const int8_t *in, int32_t cin, int32_t cout,
    const int8_t *wt, const z502_qparam_t *qp, const int8_t *sh,
    int32_t *out)
{
    for (int32_t oc = 0; oc < cout; oc++) {
        const int8_t *wp = wt + oc * cin;
        int32_t acc = 0;
        for (int32_t ic = 0; ic < cin; ic++) {
            acc += (int32_t)in[ic] * (int32_t)wp[ic];
        }
        out[oc] = requant_s32(acc, &qp[oc], sh[oc]);
    }
}

/* ---- Model Validation ---- */

int z502_land5_validate(const uint8_t *blob, uint32_t len) {
    if (!blob || len != Z502_LAND5_BYTES) return 0;
    if (rd_u32(blob + 0u) != Z502_LAND5_MAGIC) return 0;
    if (rd_u32(blob + 4u) != Z502_LAND5_VERSION) return 0;
    if (rd_u32(blob + 12u) != Z502_LAND5_BYTES) return 0;
    return (z502_reid_crc32(blob + 32u, len - 32u) == rd_u32(blob + 8u)) ? 1 : 0;
}

int z502_a1a_validate(const uint8_t *blob, uint32_t len) {
    if (!blob || len != Z502_A1A_BYTES) return 0;
    if (rd_u32(blob + 0u) != Z502_A1A_MAGIC) return 0;
    if (rd_u32(blob + 4u) != Z502_A1A_VERSION) return 0;
    if (rd_u32(blob + 12u) != Z502_A1A_BYTES) return 0;
    return (z502_reid_crc32(blob + 32u, len - 32u) == rd_u32(blob + 8u)) ? 1 : 0;
}

/* ---- Z8L5 (29,984 B) 5-Point Facial Landmark Inference ---- */

void z502_land5_infer(const uint8_t *blob, const int8_t *in48,
                      int8_t *scratch, int32_t out_pts_q12[10])
{
    /* Weight offsets matching Z8L5 v1 binary ABI (25,824 B weights starting @ +32) */
    const int8_t *w_base = (const int8_t *)(blob + 32u);
    const int8_t *w_stem   = w_base + 0u;
    const int8_t *w_s1_dw  = w_base + 288u;
    const int8_t *w_s1_pw  = w_base + 368u;   /* +72 + 8 align pad */
    const int8_t *w_s2_dw1 = w_base + 496u;
    const int8_t *w_s2_pw1 = w_base + 640u;
    const int8_t *w_s2_dw2 = w_base + 1152u;
    const int8_t *w_s2_pw2 = w_base + 1440u;
    const int8_t *w_s3_dw1 = w_base + 2464u;
    const int8_t *w_s3_pw1 = w_base + 2752u;
    const int8_t *w_s3_dw2 = w_base + 4800u;
    const int8_t *w_s3_pw2 = w_base + 5376u;
    const int8_t *w_s3_red = w_base + 9472u;
    const int8_t *w_fc1    = w_base + 11520u;
    const int8_t *w_fc2    = w_base + 25344u;

    const z502_qparam_t *q = (const z502_qparam_t *)(blob + 32u + 25824u);
    const int8_t *s = (const int8_t *)(blob + 32u + 25824u + 458u * 8u);

    int8_t *buf_a = scratch;
    int8_t *buf_b = scratch + 8192u;
    int8_t *buf_r = scratch + 16384u;

    /* 48x48x4 -> 24x24x8 -> 12x12x8 -> 12x12x16 */
    op_conv3x3_s2_c4(in48, 48, 48, 8, w_stem, q + 0, s + 0, buf_a);
    op_dw3x3(buf_a, 24, 24, 8, 2, w_s1_dw, q + 8, s + 8, buf_b);
    op_pw1x1(buf_b, 144, 8, 16, w_s1_pw, q + 16, s + 16, 1, NULL, buf_a);

    /* -> 6x6x16 -> 6x6x32 (+res) */
    op_dw3x3(buf_a, 12, 12, 16, 2, w_s2_dw1, q + 32, s + 32, buf_b);
    op_pw1x1(buf_b, 36, 16, 32, w_s2_pw1, q + 48, s + 48, 1, NULL, buf_r);
    op_dw3x3(buf_r, 6, 6, 32, 1, w_s2_dw2, q + 80, s + 80, buf_a);
    op_pw1x1(buf_a, 36, 32, 32, w_s2_pw2, q + 112, s + 112, 0, buf_r, buf_b);

    /* -> 3x3x32 -> 3x3x64 (+res) -> 3x3x32 */
    op_dw3x3(buf_b, 6, 6, 32, 2, w_s3_dw1, q + 144, s + 144, buf_a);
    op_pw1x1(buf_a, 9, 32, 64, w_s3_pw1, q + 176, s + 176, 1, NULL, buf_r);
    op_dw3x3(buf_r, 3, 3, 64, 1, w_s3_dw2, q + 240, s + 240, buf_a);
    op_pw1x1(buf_a, 9, 64, 64, w_s3_pw2, q + 304, s + 304, 0, buf_r, buf_b);
    op_pw1x1(buf_b, 9, 64, 32, w_s3_red, q + 368, s + 368, 1, NULL, buf_a);

    /* FC1: 288 -> 48 (ReLU) */
    int32_t fc1_raw[48];
    op_fc_s32(buf_a, 288, 48, w_fc1, q + 400, s + 400, fc1_raw);
    for (int32_t i = 0; i < 48; i++) {
        buf_b[i] = clamp_i8(fc1_raw[i], 1);
    }

    /* FC2: 48 -> 10 Q12 coordinates */
    op_fc_s32(buf_b, 48, 10, w_fc2, q + 448, s + 448, out_pts_q12);
}

/* ---- Z8FA v2 (106,592 B) MobileFaceNet-MBConv-128 Inference ---- */

void z502_a1a_infer(const uint8_t *blob, const int8_t *in64,
                    int8_t *scratch, int8_t out_emb[64])
{
    const int8_t *w_base = (const int8_t *)(blob + 32u);
    const int8_t *w_stem    = w_base + 0u;
    const int8_t *w_s1_dw1  = w_base + 576u;
    const int8_t *w_s1_pw1  = w_base + 720u;
    const int8_t *w_s1_dw2  = w_base + 1232u;
    const int8_t *w_s1_pw2  = w_base + 1520u;
    const int8_t *w_s2_dw1  = w_base + 2544u;
    const int8_t *w_s2_pw1  = w_base + 2832u;
    const int8_t *w_s2a_exp = w_base + 4880u;
    const int8_t *w_s2a_dw  = w_base + 11024u;
    const int8_t *w_s2a_prj = w_base + 11888u;
    const int8_t *w_s3_dw1  = w_base + 18032u;
    const int8_t *w_s3_pw1  = w_base + 18608u;
    const int8_t *w_s3a_exp = w_base + 26800u;
    const int8_t *w_s3a_dw  = w_base + 45232u;
    const int8_t *w_s3a_prj = w_base + 46528u;
    const int8_t *w_s3b_dw  = w_base + 64960u;
    const int8_t *w_s3b_pw  = w_base + 66112u;
    const int8_t *w_gdc     = w_base + 82496u;
    const int8_t *w_fc      = w_base + 84544u;

    const z502_qparam_t *q = (const z502_qparam_t *)(blob + 32u + 92736u);
    const int8_t *s = (const int8_t *)(blob + 32u + 92736u + 1536u * 8u);

    int8_t *buf_a = scratch;          /* 16 KiB */
    int8_t *buf_b = scratch + 16384u; /* 16 KiB */
    int8_t *buf_r = scratch + 32768u; /*  8 KiB */

    /* Stem + Stage 1: 64x64x4 -> 32x32x16 -> 16x16x32 (+res1) */
    op_conv3x3_s2_c4(in64, 64, 64, 16, w_stem, q + 0, s + 0, buf_a);
    op_dw3x3(buf_a, 32, 32, 16, 2, w_s1_dw1, q + 16, s + 16, buf_b);
    op_pw1x1(buf_b, 256, 16, 32, w_s1_pw1, q + 32, s + 32, 1, NULL, buf_r);
    op_dw3x3(buf_r, 16, 16, 32, 1, w_s1_dw2, q + 64, s + 64, buf_a);
    op_pw1x1(buf_a, 256, 32, 32, w_s1_pw2, q + 96, s + 96, 0, buf_r, buf_b);

    /* Stage 2: -> 8x8x64 + MBConv(64->96->64, +res2) */
    op_dw3x3(buf_b, 16, 16, 32, 2, w_s2_dw1, q + 128, s + 128, buf_a);
    op_pw1x1(buf_a, 64, 32, 64, w_s2_pw1, q + 160, s + 160, 1, NULL, buf_r);
    op_pw1x1(buf_r, 64, 64, 96, w_s2a_exp, q + 224, s + 224, 1, NULL, buf_a);
    op_dw3x3(buf_a, 8, 8, 96, 1, w_s2a_dw, q + 320, s + 320, buf_b);
    op_pw1x1(buf_b, 64, 96, 64, w_s2a_prj, q + 416, s + 416, 0, buf_r, buf_a);

    /* Stage 3: -> 4x4x128 + MBConv(128->144->128, +res3a) + DW/PW(+res3b) */
    op_dw3x3(buf_a, 8, 8, 64, 2, w_s3_dw1, q + 480, s + 480, buf_b);
    op_pw1x1(buf_b, 16, 64, 128, w_s3_pw1, q + 544, s + 544, 1, NULL, buf_r);
    op_pw1x1(buf_r, 16, 128, 144, w_s3a_exp, q + 672, s + 672, 1, NULL, buf_a);
    op_dw3x3(buf_a, 4, 4, 144, 1, w_s3a_dw, q + 816, s + 816, buf_b);
    op_pw1x1(buf_b, 16, 144, 128, w_s3a_prj, q + 960, s + 960, 0, buf_r, buf_a);
    /* Save res3b into buf_r (2,048 B) */
    for (uint32_t i = 0u; i < 2048u; i++) {
        buf_r[i] = buf_a[i];
    }
    op_dw3x3(buf_r, 4, 4, 128, 1, w_s3b_dw, q + 1088, s + 1088, buf_a);
    op_pw1x1(buf_a, 16, 128, 128, w_s3b_pw, q + 1216, s + 1216, 0, buf_r, buf_b);

    /* Head: GDC 4x4 -> 128, Linear FC 128 -> 64, Pure-Integer L2 Norm -> Q7 */
    op_gdc4x4(buf_b, 128, w_gdc, q + 1344, s + 1344, buf_a);
    int32_t raw[64];
    op_fc_s32(buf_a, 128, 64, w_fc, q + 1472, s + 1472, raw);

    uint64_t sum_sq = 0ull;
    for (int32_t i = 0; i < 64; i++) {
        int64_t v = (int64_t)raw[i];
        sum_sq += (uint64_t)(v * v);
    }
    uint32_t norm = isqrt64(sum_sq);
    if (norm == 0u) {
        for (int32_t i = 0; i < 64; i++) out_emb[i] = 0;
        return;
    }
    for (int32_t i = 0; i < 64; i++) {
        int64_t num = (int64_t)raw[i] * 127LL;
        int64_t half = (int64_t)(norm >> 1);
        int32_t q7 = (int32_t)((num >= 0) ? ((num + half) / (int64_t)norm)
                                          : ((num - half) / (int64_t)norm));
        out_emb[i] = clamp_i8(q7, 0);
    }
}

/* ---- Pure-Integer Planar YUV444 -> RGB0 Bilinear Crop & 5-Pt Similarity Warp ---- */

static inline int32_t clamp_i32(int32_t v, int32_t lo, int32_t hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static inline void sample_yuv444_rgb0_q12(
    const uint8_t *yp, const uint8_t *up, const uint8_t *vp,
    int32_t img_w, int32_t img_h, int32_t stride,
    int32_t sx_q12, int32_t sy_q12, int8_t dst4[4])
{
    int32_t max_x = (img_w - 1) << 12;
    int32_t max_y = (img_h - 1) << 12;
    sx_q12 = clamp_i32(sx_q12, 0, max_x);
    sy_q12 = clamp_i32(sy_q12, 0, max_y);

    int32_t x0 = sx_q12 >> 12;
    int32_t y0 = sy_q12 >> 12;
    int32_t x1 = (x0 + 1 < img_w) ? (x0 + 1) : x0;
    int32_t y1 = (y0 + 1 < img_h) ? (y0 + 1) : y0;
    int32_t fx = (sx_q12 >> 4) & 0xFF; /* Q8 [0..255] */
    int32_t fy = (sy_q12 >> 4) & 0xFF;
    int32_t w00 = (256 - fx) * (256 - fy);
    int32_t w10 = fx * (256 - fy);
    int32_t w01 = (256 - fx) * fy;
    int32_t w11 = fx * fy;

    int32_t i00 = y0 * stride + x0;
    int32_t i10 = y0 * stride + x1;
    int32_t i01 = y1 * stride + x0;
    int32_t i11 = y1 * stride + x1;

    int32_t Y = (w00 * yp[i00] + w10 * yp[i10] + w01 * yp[i01] + w11 * yp[i11] + 32768) >> 16;
    int32_t U = ((w00 * up[i00] + w10 * up[i10] + w01 * up[i01] + w11 * up[i11] + 32768) >> 16) - 128;
    int32_t V = ((w00 * vp[i00] + w10 * vp[i10] + w01 * vp[i01] + w11 * vp[i11] + 32768) >> 16) - 128;

    /* BT.601 fixed-point (Q10): R = Y + 1.402*V, G = Y - 0.344*U - 0.714*V, B = Y + 1.772*U */
    int32_t R = clamp_i32(Y + ((1436 * V + 512) >> 10), 0, 255) - 128;
    int32_t G = clamp_i32(Y - ((352 * U + 731 * V + 512) >> 10), 0, 255) - 128;
    int32_t B = clamp_i32(Y + ((1815 * U + 512) >> 10), 0, 255) - 128;
    dst4[0] = (int8_t)R;
    dst4[1] = (int8_t)G;
    dst4[2] = (int8_t)B;
    dst4[3] = 0;
}

static void crop_box_yuv444(
    const uint8_t *yp, const uint8_t *up, const uint8_t *vp,
    int32_t img_w, int32_t img_h, int32_t stride,
    int32_t x0_q12, int32_t y0_q12, int32_t side_q12,
    int32_t out_n, int8_t *out_rgb0)
{
    int32_t step = side_q12 / out_n;
    int32_t half = step >> 1;
    for (int32_t oy = 0; oy < out_n; oy++) {
        int32_t sy = y0_q12 + oy * step + half;
        for (int32_t ox = 0; ox < out_n; ox++) {
            int32_t sx = x0_q12 + ox * step + half;
            sample_yuv444_rgb0_q12(yp, up, vp, img_w, img_h, stride,
                                   sx, sy, out_rgb0 + (oy * out_n + ox) * 4);
        }
    }
}

/* Pure-integer 2D Umeyama similarity transform: dst (64x64 ArcFace template) -> src (img Q12).
 * Returns 1 on valid similarity warp, 0 if landmarks are degenerate. */
static int warp_sim5_yuv444(
    const uint8_t *yp, const uint8_t *up, const uint8_t *vp,
    int32_t img_w, int32_t img_h, int32_t stride,
    const int32_t src_x_q12[5], const int32_t src_y_q12[5],
    int8_t *out64)
{
    /* Standard 64x64 ArcFace 5-point reference template in Q8 pixels (mean=(32.0, 41.0)) */
    static const int32_t dst_x[5] = { 5588, 10796,  8192,  6056, 10328 }; /* 21.83, 42.17, 32.00, 23.66, 40.34 */
    static const int32_t dst_y[5] = { 7548,  7548, 10476, 13496, 13496 }; /* 29.48, 29.48, 40.92, 52.72, 52.72 */

    /* Sanity check: eye separation >= 2 pixels in source image */
    int32_t edx = (src_x_q12[1] - src_x_q12[0]) >> 8;
    int32_t edy = (src_y_q12[1] - src_y_q12[0]) >> 8;
    if (edx * edx + edy * edy < (32 * 32)) {
        return 0;
    }

    int64_t mx_d = 0, my_d = 0, mx_s = 0, my_s = 0;
    for (int i = 0; i < 5; i++) {
        mx_d += dst_x[i];
        my_d += dst_y[i];
        mx_s += src_x_q12[i];
        my_s += src_y_q12[i];
    }
    mx_d /= 5; my_d /= 5;
    mx_s /= 5; my_s /= 5;

    /* Solve src = [a -b; b a] * (dst - m_d) + m_s */
    int64_t var_d = 0, num_a = 0, num_b = 0;
    for (int i = 0; i < 5; i++) {
        int64_t dx = dst_x[i] - mx_d;
        int64_t dy = dst_y[i] - my_d;
        int64_t sx = src_x_q12[i] - mx_s;
        int64_t sy = src_y_q12[i] - my_s;
        var_d += dx * dx + dy * dy;
        num_a += dx * sx + dy * sy;
        num_b += dx * sy - dy * sx;
    }
    if (var_d <= 0) return 0;

    /* a_q12, b_q12 map 1 dst pixel (=256 in Q8) -> Q12 source pixel shift:
     * step_x = (num_a * 256) / var_d */
    int32_t a_q12 = (int32_t)((num_a * 256LL) / var_d);
    int32_t b_q12 = (int32_t)((num_b * 256LL) / var_d);

    /* Reject extreme scale/collapse (< 0.1x or > 6.0x per dst pixel) */
    int64_t sc2 = (int64_t)a_q12 * a_q12 + (int64_t)b_q12 * b_q12;
    if (sc2 < (400LL * 400LL) || sc2 > (24576LL * 24576LL)) {
        return 0;
    }

    int32_t tx_q12 = (int32_t)(mx_s - ((int64_t)a_q12 * mx_d - (int64_t)b_q12 * my_d) / 256LL);
    int32_t ty_q12 = (int32_t)(my_s - ((int64_t)b_q12 * mx_d + (int64_t)a_q12 * my_d) / 256LL);

    for (int32_t oy = 0; oy < 64; oy++) {
        int32_t row_x = tx_q12 - b_q12 * oy + (a_q12 >> 1) - (b_q12 >> 1);
        int32_t row_y = ty_q12 + a_q12 * oy + (b_q12 >> 1) + (a_q12 >> 1);
        for (int32_t ox = 0; ox < 64; ox++) {
            sample_yuv444_rgb0_q12(yp, up, vp, img_w, img_h, stride,
                                   row_x + a_q12 * ox, row_y + b_q12 * ox,
                                   out64 + (oy * 64 + ox) * 4);
        }
    }
    return 1;
}

int z502_reid_extract_yuv444(
    const uint8_t *y_plane, const uint8_t *u_plane, const uint8_t *v_plane,
    int32_t img_w, int32_t img_h, int32_t stride,
    int32_t cx, int32_t cy, int32_t bw, int32_t bh,
    const uint8_t *land5_blob, const uint8_t *a1a_blob,
    int8_t *ws_in48, int8_t *ws_in64, int8_t *ws_scratch,
    int8_t out_emb[64])
{
    if (!y_plane || !u_plane || !v_plane || !a1a_blob || !ws_in64 || !ws_scratch || !out_emb) {
        return 0;
    }
    if (img_w < 16 || img_h < 16 || stride < img_w || bw <= 0 || bh <= 0) {
        return 0;
    }

    /* Square expanded ROI (1.4x max(bw, bh)) for Land5 / fallback crop */
    int32_t side = (bw > bh) ? bw : bh;
    int32_t roi_q12 = (side * 5734); /* ~1.40 * 4096 */
    if (roi_q12 < (8 << 12)) roi_q12 = (8 << 12);
    int32_t x0_q12 = (cx << 12) - (roi_q12 >> 1);
    int32_t y0_q12 = (cy << 12) - (roi_q12 >> 1);

    int aligned = 0;
    if (land5_blob && ws_in48) {
        crop_box_yuv444(y_plane, u_plane, v_plane, img_w, img_h, stride,
                        x0_q12, y0_q12, roi_q12, 48, ws_in48);
        int32_t pts[10];
        z502_land5_infer(land5_blob, ws_in48, ws_scratch, pts);

        int valid_pts = 1;
        int32_t sx[5], sy[5];
        for (int i = 0; i < 5; i++) {
            int32_t px = pts[i * 2];
            int32_t py = pts[i * 2 + 1];
            if (px < -1024 || px > 5120 || py < -1024 || py > 5120) {
                valid_pts = 0;
                break;
            }
            sx[i] = x0_q12 + (int32_t)(((int64_t)px * (int64_t)roi_q12) >> 12);
            sy[i] = y0_q12 + (int32_t)(((int64_t)py * (int64_t)roi_q12) >> 12);
        }
        if (valid_pts) {
            aligned = warp_sim5_yuv444(y_plane, u_plane, v_plane, img_w, img_h, stride,
                                       sx, sy, ws_in64);
        }
    }

    if (!aligned) {
        crop_box_yuv444(y_plane, u_plane, v_plane, img_w, img_h, stride,
                        x0_q12, y0_q12, roi_q12, 64, ws_in64);
    }

    z502_a1a_infer(a1a_blob, ws_in64, ws_scratch, out_emb);
    return 1;
}

/* ---- Cosine Similarity & VIP Gallery ---- */

int32_t z502_reid_cosine_q15(const int8_t a[64], const int8_t b[64]) {
    int32_t dot = 0;
    uint32_t na2 = 0u, nb2 = 0u;
    for (int i = 0; i < 64; i++) {
        int32_t va = (int32_t)a[i];
        int32_t vb = (int32_t)b[i];
        dot += va * vb;
        na2 += (uint32_t)(va * va);
        nb2 += (uint32_t)(vb * vb);
    }
    uint64_t prod = (uint64_t)na2 * (uint64_t)nb2;
    uint32_t denom = isqrt64(prod);
    if (denom == 0u) return 0;
    int64_t val = ((int64_t)dot * 32768LL) / (int64_t)denom;
    return clamp_i32((int32_t)val, -32768, 32767);
}

void z502_vip_gal_init(z502_vip_gallery_t *gal, uint32_t model_fp) {
    if (!gal) return;
    uint8_t *p = (uint8_t *)gal;
    for (uint32_t i = 0u; i < (uint32_t)sizeof(*gal); i++) p[i] = 0u;
    gal->magic = Z502_VIP_GAL_MAGIC;
    gal->version = Z502_VIP_GAL_VERSION;
    gal->model_fp = model_fp;
    z502_vip_gal_seal(gal);
}

void z502_vip_gal_seal(z502_vip_gallery_t *gal) {
    if (!gal) return;
    uint32_t cnt = 0u;
    for (uint32_t i = 0u; i < Z502_VIP_MAX_PERSONS; i++) {
        if (gal->persons[i].valid && gal->persons[i].n_samples > 0u) {
            cnt++;
        }
    }
    gal->count = cnt;
    gal->crc32 = z502_reid_crc32((const uint8_t *)gal + 32u,
                                 (uint32_t)sizeof(*gal) - 32u);
}

int z502_vip_gal_verify(const z502_vip_gallery_t *gal) {
    if (!gal) return 0;
    if (gal->magic != Z502_VIP_GAL_MAGIC || gal->version != Z502_VIP_GAL_VERSION) {
        return 0;
    }
    uint32_t calc = z502_reid_crc32((const uint8_t *)gal + 32u,
                                    (uint32_t)sizeof(*gal) - 32u);
    return (calc == gal->crc32) ? 1 : 0;
}

int z502_vip_gal_enroll(z502_vip_gallery_t *gal, uint32_t slot, const int8_t emb[64]) {
    if (!gal || !emb || slot >= Z502_VIP_MAX_PERSONS) return 0;
    z502_vip_person_t *per = &gal->persons[slot];
    uint32_t idx = (per->next_slot < Z502_VIP_MAX_SAMPLES) ? per->next_slot : 0u;
    for (uint32_t i = 0u; i < Z502_VIP_EMB_DIM; i++) {
        per->emb[idx][i] = emb[i];
    }
    per->valid = 1u;
    per->enabled = 1u;
    if (per->n_samples < Z502_VIP_MAX_SAMPLES) {
        per->n_samples++;
    }
    per->next_slot = (uint8_t)((idx + 1u) % Z502_VIP_MAX_SAMPLES);
    per->label[0] = 'V';
    per->label[1] = 'I';
    per->label[2] = 'P';
    per->label[3] = (char)('1' + slot);
    per->label[4] = '\0';
    z502_vip_gal_seal(gal);
    return 1;
}

int z502_vip_gal_match(const z502_vip_gallery_t *gal, const int8_t emb[64],
                       int32_t threshold_q15, int32_t *out_score_q15)
{
    if (!gal || !emb) return -1;
    int best_slot = -1;
    int32_t best_score = threshold_q15 - 1;
    for (uint32_t s = 0u; s < Z502_VIP_MAX_PERSONS; s++) {
        const z502_vip_person_t *per = &gal->persons[s];
        if (!per->valid || !per->enabled || per->n_samples == 0u) continue;
        uint32_t ns = (per->n_samples <= Z502_VIP_MAX_SAMPLES) ? per->n_samples : Z502_VIP_MAX_SAMPLES;
        int32_t person_best = -32768;
        for (uint32_t k = 0u; k < ns; k++) {
            int32_t sc = z502_reid_cosine_q15(emb, per->emb[k]);
            if (sc > person_best) person_best = sc;
        }
        if (person_best > best_score) {
            best_score = person_best;
            best_slot = (int)s;
        }
    }
    if (out_score_q15) {
        *out_score_q15 = (best_slot >= 0) ? best_score : 0;
    }
    return best_slot;
}
