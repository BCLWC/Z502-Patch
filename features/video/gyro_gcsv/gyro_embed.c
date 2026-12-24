/* z502-patch — Non-Destructive Gyroflow Protobuf (.MOV/.MP4) Tail Embedder.
 *
 * Pure-RO freestanding AArch64 C (zero .data, zero .bss, zero FP/NEON instructions
 * so it builds cleanly under -mgeneral-regs-only -Werror).
 *
 * Appends two top-level ISO BMFF / QuickTime boxes strictly AFTER the stock EOF:
 *   [stock ftyp | moov | free | mdat (0 bytes modified!)]
 *   + [mdat (64-bit header, nf * 640 B GyroflowProtobuf v1 samples)]
 *   + [moov (single 382 B meta/gpmd 'GyroflowTelemetry' trak with co64)]
 *
 * Stock Nikon in-camera playback stops after reading the first moov + mdat,
 * while Gyroflow 1.7.1+ / telemetry-parser automatically detects the appended
 * GyroflowProtobuf track (zero sidecar file needed!).
 */
#include <stddef.h>
#include "gyro_gcsv.h"

typedef void    (*emb_dcache_clean_fn)(const void *va, uint64_t len);
typedef void    (*emb_dcache_civac_fn)(const void *va, uint64_t len);
typedef int32_t (*emb_file_open_fn)(const char *path, uint32_t flags, uint32_t mode);
typedef int32_t (*emb_file_read_fn)(int32_t fd, void *dst, uint32_t bytes, uint32_t *actual);
typedef int32_t (*emb_file_write_fn)(int32_t fd, const void *src, uint32_t bytes, uint32_t *actual);
typedef int32_t (*emb_file_seek64_fn)(int32_t fd, int64_t off, uint32_t whence, int64_t *pos);
typedef int32_t (*emb_file_close_fn)(int32_t fd);

#define EMB_DCACHE_CLEAN ((emb_dcache_clean_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)
#define EMB_DCACHE_CIVAC ((emb_dcache_civac_fn)(uintptr_t)FW_FN_DCACHE_CIVAC)
#define EMB_FILE_OPEN    ((emb_file_open_fn)(uintptr_t)FW_FN_FILE_OPEN)
#define EMB_FILE_READ    ((emb_file_read_fn)(uintptr_t)FW_FN_FILE_READ)
#define EMB_FILE_WRITE   ((emb_file_write_fn)(uintptr_t)FW_FN_FILE_WRITE)
#define EMB_FILE_SEEK64  ((emb_file_seek64_fn)(uintptr_t)FW_FN_FILE_SEEK64)
#define EMB_FILE_CLOSE   ((emb_file_close_fn)(uintptr_t)FW_FN_FILE_CLOSE)

#define FOURCC(a, b, c, d) \
    (((uint32_t)(uint8_t)(a) << 24) | ((uint32_t)(uint8_t)(b) << 16) | \
     ((uint32_t)(uint8_t)(c) << 8)  |  (uint32_t)(uint8_t)(d))

/* ---- Pure-integer IEEE-754 float/double encoders (zero FP/NEON regs) ---- */

static uint64_t f64_from_i64(int64_t v) {
    if (v == 0) {
        return 0ull;
    }
    uint64_t sign = (v < 0) ? (1ull << 63) : 0ull;
    uint64_t mag = (v < 0) ? (uint64_t)(-v) : (uint64_t)v;
    int msb = 63 - __builtin_clzll(mag);
    uint64_t exp = (uint64_t)(1023 + msb);
    uint64_t mant;
    if (msb <= 52) {
        mant = (mag << (52 - msb)) & ((1ull << 52) - 1ull);
    } else {
        int sh = msb - 52;
        uint64_t rounded = (mag + (1ull << (sh - 1))) >> sh;
        if (rounded >= (1ull << 53)) {
            rounded >>= 1;
            exp++;
        }
        mant = rounded & ((1ull << 52) - 1ull);
    }
    return sign | (exp << 52) | mant;
}

static uint32_t f32_from_ratio(int64_t num, uint64_t den) {
    if (num == 0 || den == 0ull) {
        return 0u;
    }
    uint32_t sign = (num < 0) ? (1u << 31) : 0u;
    uint64_t a = (num < 0) ? (uint64_t)(-num) : (uint64_t)num;
    int exp = 0;
    while (a >= (den << 1)) {
        if (den < (1ull << 62)) {
            den <<= 1;
        } else {
            a >>= 1;
        }
        exp++;
    }
    while (a < den) {
        if (a < (1ull << 62)) {
            a <<= 1;
        } else {
            den >>= 1;
        }
        exp--;
    }
    a -= den;
    uint32_t mant = 0u;
    for (int i = 0; i < 24; i++) {
        a <<= 1;
        mant <<= 1;
        if (a >= den) {
            a -= den;
            mant |= 1u;
        }
    }
    uint32_t rb = mant & 1u;
    mant >>= 1;
    if (rb) {
        mant++;
        if (mant == (1u << 23)) {
            mant = 0u;
            exp++;
        }
    }
    int biased = exp + 127;
    if (biased <= 0) {
        return sign;
    }
    if (biased >= 255) {
        return sign | 0x7F800000u;
    }
    return sign | ((uint32_t)biased << 23) | (mant & 0x7FFFFFu);
}

/* ---- Big-Endian & Proto3 wire-format helpers ---- */

static uint32_t rd_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8)  |  (uint32_t)p[3];
}

static uint64_t rd_be64(const uint8_t *p) {
    return ((uint64_t)rd_be32(p) << 32) | (uint64_t)rd_be32(p + 4u);
}

static uint8_t *wr_be32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
    return p + 4;
}

static uint8_t *pb_var(uint8_t *p, uint32_t v) {
    while (v >= 0x80u) {
        *p++ = (uint8_t)(v | 0x80u);
        v >>= 7;
    }
    *p++ = (uint8_t)v;
    return p;
}

static uint8_t *pb_u32(uint8_t *p, uint32_t field, uint32_t v) {
    return pb_var(pb_var(p, field << 3), v);
}

static uint8_t *pb_f32_bits(uint8_t *p, uint32_t field, uint32_t bits) {
    p = pb_var(p, (field << 3) | 5u);
    p[0] = (uint8_t)(bits & 0xFFu);
    p[1] = (uint8_t)((bits >> 8) & 0xFFu);
    p[2] = (uint8_t)((bits >> 16) & 0xFFu);
    p[3] = (uint8_t)((bits >> 24) & 0xFFu);
    return p + 4;
}

static uint8_t *pb_f64_bits(uint8_t *p, uint32_t field, uint64_t bits) {
    p = pb_var(p, (field << 3) | 1u);
    for (int i = 0; i < 8; i++) {
        p[i] = (uint8_t)((bits >> (i * 8)) & 0xFFu);
    }
    return p + 8;
}

static uint8_t *pb_str(uint8_t *p, uint32_t field, const char *s) {
    uint32_t len = 0u;
    while (s[len] != '\0') {
        len++;
    }
    p = pb_var(pb_var(p, (field << 3) | 2u), len);
    for (uint32_t i = 0u; i < len; i++) {
        *p++ = (uint8_t)s[i];
    }
    return p;
}

static uint8_t *pb_open(uint8_t *p, uint32_t field) {
    return pb_var(p, (field << 3) | 2u) + 2;
}

static void pb_close(uint8_t *body, uint8_t *end) {
    uint32_t len = (uint32_t)(end - body);
    body[-2] = (uint8_t)((len & 0x7Fu) | 0x80u);
    body[-1] = (uint8_t)(len >> 7);
}

/* ---- Streaming 64-bit MOV/MP4 box parser (supports >4 GB clips, huge stsz, EOF moov!) ---- */

typedef struct {
    uint32_t movie_ts;
    uint32_t movie_dur;
    uint32_t next_tid;
    uint32_t width;
    uint32_t height;
    uint32_t vts;
    uint32_t vdelta;
    uint32_t nf;
} mov_info_t;

static int read_at(int32_t fd, uint64_t off, uint8_t *buf, uint32_t len) {
    if (len == 0u || len > Z502_GYRO_IO_BUF_SIZE) {
        return 0;
    }
    int64_t pos = 0;
    if (EMB_FILE_SEEK64(fd, (int64_t)off, 0u /* SEEK_SET */, &pos) == 0) {
        return 0;
    }
    uint32_t actual = 0u;
    uint32_t clen = (len + 63u) & ~63u;
    if (clen > Z502_GYRO_IO_BUF_SIZE) {
        clen = Z502_GYRO_IO_BUF_SIZE;
    }
    EMB_DCACHE_CIVAC(buf, (uint64_t)clen);
    int32_t rc = EMB_FILE_READ(fd, buf, len, &actual);
    EMB_DCACHE_CIVAC(buf, (uint64_t)clen);
    return (rc >= 0 && actual == len) ? 1 : 0;
}

static int read_box_hdr(int32_t fd, uint64_t at, uint64_t lim, uint8_t *buf,
                        uint32_t *out_ty, uint64_t *out_hdr_sz, uint64_t *out_box_sz) {
    if (at + 8ull > lim) {
        return 0;
    }
    if (!read_at(fd, at, buf, 8u)) {
        return 0;
    }
    uint32_t sz32 = rd_be32(buf);
    uint32_t ty = rd_be32(buf + 4u);
    uint64_t hdr = 8ull;
    uint64_t sz = (uint64_t)sz32;
    if (sz32 == 1u) {
        if (at + 16ull > lim || !read_at(fd, at + 8ull, buf, 8u)) {
            return 0;
        }
        hdr = 16ull;
        sz = rd_be64(buf);
    } else if (sz32 == 0u) {
        sz = lim - at;
    }
    if (sz < hdr || sz > (lim - at)) {
        return 0;
    }
    *out_ty = ty;
    *out_hdr_sz = hdr;
    *out_box_sz = sz;
    return 1;
}

static int find_box_file(int32_t fd, uint64_t from, uint64_t to, uint8_t *buf,
                         uint32_t want, uint64_t *out_pay_off, uint64_t *out_pay_sz) {
    uint64_t at = from;
    for (uint32_t iter = 0u; iter < 64u && at + 8ull <= to; iter++) {
        uint32_t ty = 0u;
        uint64_t hdr = 0ull, sz = 0ull;
        if (!read_box_hdr(fd, at, to, buf, &ty, &hdr, &sz)) {
            return 0;
        }
        if (ty == want) {
            *out_pay_off = at + hdr;
            *out_pay_sz = sz - hdr;
            return 1;
        }
        at += sz;
    }
    return 0;
}

static int parse_stock_mov_hdr(int32_t fd, uint64_t eof_off, uint8_t *buf, mov_info_t *info) {
    info->movie_ts = 0u;
    info->movie_dur = 0u;
    info->next_tid = 0u;
    info->width = 1920u;
    info->height = 1080u;
    info->vts = 0u;
    info->vdelta = 0u;
    info->nf = 0u;

    if (eof_off < 64ull) {
        return 0;
    }
    /* Verify ftyp first, then walk top-level boxes to locate moov (before or after mdat!) */
    uint32_t ty0 = 0u;
    uint64_t hdr0 = 0ull, sz0 = 0ull;
    if (!read_box_hdr(fd, 0ull, eof_off, buf, &ty0, &hdr0, &sz0) ||
        ty0 != FOURCC('f', 't', 'y', 'p')) {
        return 0;
    }
    uint64_t moov_off = 0ull, moov_sz = 0ull;
    if (!find_box_file(fd, sz0, eof_off, buf, FOURCC('m', 'o', 'o', 'v'), &moov_off, &moov_sz)) {
        return 0;
    }

    uint64_t moov_end = moov_off + moov_sz;
    uint64_t at = moov_off;
    for (uint32_t iter = 0u; iter < 64u && at + 8ull <= moov_end; iter++) {
        uint32_t ty = 0u;
        uint64_t hdr = 0ull, sz = 0ull;
        if (!read_box_hdr(fd, at, moov_end, buf, &ty, &hdr, &sz)) {
            break;
        }
        uint64_t pay = at + hdr;
        uint64_t psz = sz - hdr;

        if (ty == FOURCC('m', 'v', 'h', 'd') && psz >= 100ull) {
            uint32_t rlen = (psz >= 112ull) ? 112u : 100u;
            if (read_at(fd, pay, buf, rlen)) {
                uint8_t ver = buf[0];
                if (ver == 0u) {
                    info->movie_ts = rd_be32(buf + 12u);
                    info->movie_dur = rd_be32(buf + 16u);
                    info->next_tid = rd_be32(buf + 96u);
                } else if (ver == 1u && rlen >= 112u) {
                    info->movie_ts = rd_be32(buf + 20u);
                    info->movie_dur = rd_be32(buf + 28u);
                    info->next_tid = rd_be32(buf + 108u);
                }
            }
        } else if (ty == FOURCC('t', 'r', 'a', 'k') && info->nf == 0u) {
            uint64_t md_o = 0ull, md_s = 0ull, hd_o = 0ull, hd_s = 0ull;
            if (find_box_file(fd, pay, pay + psz, buf, FOURCC('m', 'd', 'i', 'a'), &md_o, &md_s) &&
                find_box_file(fd, md_o, md_o + md_s, buf, FOURCC('h', 'd', 'l', 'r'), &hd_o, &hd_s) &&
                hd_s >= 12ull && read_at(fd, hd_o, buf, 12u) &&
                rd_be32(buf + 8u) == FOURCC('v', 'i', 'd', 'e')) {
                uint64_t o = 0ull, s = 0ull, st_o = 0ull, st_s = 0ull;
                if (find_box_file(fd, pay, pay + psz, buf, FOURCC('t', 'k', 'h', 'd'), &o, &s) &&
                    s >= 84ull) {
                    uint32_t rlen = (s >= 96ull) ? 96u : 84u;
                    if (read_at(fd, o, buf, rlen)) {
                        uint32_t wo = (buf[0] == 1u) ? 88u : 76u;
                        if (wo + 8u <= rlen) {
                            uint32_t w = rd_be32(buf + wo) >> 16;
                            uint32_t h = rd_be32(buf + wo + 4u) >> 16;
                            if (w >= 640u && w <= 8192u && h >= 360u && h <= 8192u) {
                                info->width = w;
                                info->height = h;
                            }
                        }
                    }
                }
                if (find_box_file(fd, md_o, md_o + md_s, buf, FOURCC('m', 'd', 'h', 'd'), &o, &s) &&
                    s >= 20ull) {
                    uint32_t rlen = (s >= 24ull) ? 24u : 20u;
                    if (read_at(fd, o, buf, rlen)) {
                        info->vts = (buf[0] == 1u && rlen >= 24u) ? rd_be32(buf + 20u) : rd_be32(buf + 12u);
                    }
                }
                if (find_box_file(fd, md_o, md_o + md_s, buf, FOURCC('m', 'i', 'n', 'f'), &o, &s) &&
                    find_box_file(fd, o, o + s, buf, FOURCC('s', 't', 'b', 'l'), &st_o, &st_s)) {
                    if (find_box_file(fd, st_o, st_o + st_s, buf, FOURCC('s', 't', 't', 's'), &o, &s) &&
                        s >= 16ull && read_at(fd, o, buf, 16u)) {
                        info->vdelta = rd_be32(buf + 12u);
                    }
                    if (find_box_file(fd, st_o, st_o + st_s, buf, FOURCC('s', 't', 's', 'z'), &o, &s) &&
                        s >= 12ull && read_at(fd, o, buf, 12u)) {
                        info->nf = rd_be32(buf + 8u);
                    }
                }
            }
        }
        at += sz;
    }
    return (info->nf >= 1u && info->nf <= 500000u && info->vts > 0u &&
            info->vdelta > 0u && info->next_tid >= 2u);
}

/* ---- Build 382-byte meta/gpmd 'GyroflowTelemetry' trak box ---- */

static uint32_t build_gpmd_trak(uint8_t *dst, const mov_info_t *info, uint64_t data_off) {
    uint8_t *p = dst;
    uint8_t *trak, *mdia, *minf, *stbl, *t, *u, *v;
    uint32_t n = info->nf;
#define BOX_OPEN(var, a, b, c, d) do { (var) = p; p = wr_be32(wr_be32(p, 0u), FOURCC(a, b, c, d)); } while (0)
#define BOX_CLOSE(var)            wr_be32((var), (uint32_t)(p - (var)))

    BOX_OPEN(trak, 't', 'r', 'a', 'k');
    {
        BOX_OPEN(t, 't', 'k', 'h', 'd');
        p = wr_be32(p, 0u); p = wr_be32(p, 0u); p = wr_be32(p, 0u);
        p = wr_be32(p, info->next_tid); p = wr_be32(p, 0u); p = wr_be32(p, info->movie_dur);
        p = wr_be32(p, 0u); p = wr_be32(p, 0u); p = wr_be32(p, 0u); p = wr_be32(p, 0u);
        p = wr_be32(p, 0x00010000u); p = wr_be32(p, 0u); p = wr_be32(p, 0u);
        p = wr_be32(p, 0u); p = wr_be32(p, 0x00010000u); p = wr_be32(p, 0u);
        p = wr_be32(p, 0u); p = wr_be32(p, 0u); p = wr_be32(p, 0x40000000u);
        p = wr_be32(p, 0u); p = wr_be32(p, 0u);
        BOX_CLOSE(t);
    }
    BOX_OPEN(mdia, 'm', 'd', 'i', 'a');
    {
        BOX_OPEN(t, 'm', 'd', 'h', 'd');
        p = wr_be32(p, 0u); p = wr_be32(p, 0u); p = wr_be32(p, 0u);
        p = wr_be32(p, info->vts); p = wr_be32(p, n * info->vdelta);
        p = wr_be32(p, 0x55C40000u);
        BOX_CLOSE(t);

        BOX_OPEN(t, 'h', 'd', 'l', 'r');
        p = wr_be32(p, 0u); p = wr_be32(p, 0u);
        p = wr_be32(p, FOURCC('m', 'e', 't', 'a'));
        p = wr_be32(p, 0u); p = wr_be32(p, 0u); p = wr_be32(p, 0u);
        static const char k_hdlr_name[] = "GyroflowTelemetry";
        for (uint32_t i = 0u; i < (uint32_t)sizeof(k_hdlr_name); i++) {
            *p++ = (uint8_t)k_hdlr_name[i];
        }
        BOX_CLOSE(t);
    }
    BOX_OPEN(minf, 'm', 'i', 'n', 'f');
    {
        BOX_OPEN(t, 'n', 'm', 'h', 'd'); p = wr_be32(p, 0u); BOX_CLOSE(t);
        BOX_OPEN(t, 'd', 'i', 'n', 'f');
        BOX_OPEN(u, 'd', 'r', 'e', 'f'); p = wr_be32(p, 0u); p = wr_be32(p, 1u);
        BOX_OPEN(v, 'u', 'r', 'l', ' '); p = wr_be32(p, 1u); BOX_CLOSE(v);
        BOX_CLOSE(u); BOX_CLOSE(t);
    }
    BOX_OPEN(stbl, 's', 't', 'b', 'l');
    {
        BOX_OPEN(t, 's', 't', 's', 'd'); p = wr_be32(p, 0u); p = wr_be32(p, 1u);
        BOX_OPEN(u, 'g', 'p', 'm', 'd'); p = wr_be32(p, 0u); p = wr_be32(p, 1u); BOX_CLOSE(u);
        BOX_CLOSE(t);
        BOX_OPEN(t, 's', 't', 't', 's'); p = wr_be32(p, 0u); p = wr_be32(p, 1u);
        p = wr_be32(p, n); p = wr_be32(p, info->vdelta); BOX_CLOSE(t);
        BOX_OPEN(t, 's', 't', 's', 'c'); p = wr_be32(p, 0u); p = wr_be32(p, 1u);
        p = wr_be32(p, 1u); p = wr_be32(p, n); p = wr_be32(p, 1u); BOX_CLOSE(t);
        BOX_OPEN(t, 's', 't', 's', 'z'); p = wr_be32(p, 0u);
        p = wr_be32(p, Z502_PROTO_SLOT_BYTES); p = wr_be32(p, n); BOX_CLOSE(t);
        BOX_OPEN(t, 'c', 'o', '6', '4'); p = wr_be32(p, 0u); p = wr_be32(p, 1u);
        p = wr_be32(p, (uint32_t)(data_off >> 32));
        p = wr_be32(p, (uint32_t)(data_off & 0xFFFFFFFFu));
        BOX_CLOSE(t);
    }
    BOX_CLOSE(stbl); BOX_CLOSE(minf); BOX_CLOSE(mdia); BOX_CLOSE(trak);
#undef BOX_OPEN
#undef BOX_CLOSE
    return (uint32_t)(p - dst);
}

/* ---- Streaming .GYR reader ---- */

typedef struct {
    int32_t        fd;
    uint32_t       pos;
    uint32_t       len;
    int            eof;
    int            has_peek;
    z502_gyr_rec_t peek;
    uint8_t       *buf;
} gyr_rdr_t;

static int gyr_peek(gyr_rdr_t *r, z502_gyr_rec_t *out) {
    if (r->has_peek) {
        *out = r->peek;
        return 1;
    }
    if (r->eof) {
        return 0;
    }
    if (r->pos + (uint32_t)sizeof(z502_gyr_rec_t) > r->len) {
        uint32_t actual = 0u;
        EMB_DCACHE_CIVAC(r->buf, Z502_GYRO_IO_BUF_SIZE);
        (void)EMB_FILE_READ(r->fd, r->buf, Z502_GYRO_IO_BUF_SIZE, &actual);
        EMB_DCACHE_CIVAC(r->buf, Z502_GYRO_IO_BUF_SIZE);
        r->pos = 0u;
        r->len = actual & ~15u;
        if (r->len < (uint32_t)sizeof(z502_gyr_rec_t)) {
            r->eof = 1;
            return 0;
        }
    }
    const z502_gyr_rec_t *src = (const z502_gyr_rec_t *)(r->buf + r->pos);
    r->peek = *src;
    r->pos += (uint32_t)sizeof(z502_gyr_rec_t);
    r->has_peek = 1;
    *out = r->peek;
    return 1;
}

static void gyr_consume(gyr_rdr_t *r) {
    r->has_peek = 0;
}

/* ---- Build one fixed 640-byte GyroflowProtobuf v1 sample for frame k ---- */

static void build_proto_slot(uint8_t *slot, const mov_info_t *info, const z502_gyro_ctx_t *ctx,
                             uint32_t k, uint64_t frame_start_us, uint64_t frame_end_win_us,
                             uint32_t readout_us, gyr_rdr_t *rdr) {
    uint8_t *p = slot;
    uint8_t *lim = slot + Z502_PROTO_SLOT_BYTES - 4u;
    uint8_t *b, *f;

    p = pb_str(p, 1u, "GyroflowProtobuf");
    p = pb_u32(p, 2u, 1u);

    if (k == 0u) {
        uint8_t *h = pb_open(p, 3u);
        b = pb_open(h, 1u); /* CameraMetadata */
        p = pb_str(b, 1u, "Nikon");
        p = pb_str(p, 2u, "Z 50II");
        p = pb_str(p, 4u, "C1.03 z502-patch");
        p = pb_u32(p, 7u, Z502_Z50II_PITCH_NM);
        p = pb_u32(p, 8u, Z502_Z50II_PITCH_NM);
        p = pb_u32(p, 9u, Z502_Z50II_SENSOR_W);
        p = pb_u32(p, 10u, Z502_Z50II_SENSOR_H);
        p = pb_f32_bits(p, 11u, f32_from_ratio(153, 100u)); /* crop 1.53 */
        p = pb_str(p, 13u, "XYZ");
        pb_close(b, p);

        b = pb_open(p, 2u); /* ClipMetadata */
        p = pb_u32(b, 1u, info->width);
        p = pb_u32(p, 2u, info->height);
        uint64_t dur_us = ((uint64_t)info->nf * (uint64_t)info->vdelta * 1000000ull) / (uint64_t)info->vts;
        p = pb_f64_bits(p, 3u, f64_from_i64((int64_t)dur_us));
        uint32_t fps_f32 = f32_from_ratio((int64_t)info->vts, (uint64_t)info->vdelta);
        p = pb_f32_bits(p, 4u, fps_f32);
        p = pb_f32_bits(p, 5u, fps_f32);
        p = pb_f32_bits(p, 6u, fps_f32);
        p = pb_u32(p, 8u, 200u);
        p = pb_f64_bits(p, 11u, f64_from_i64((int64_t)readout_us));
        pb_close(b, p);
        pb_close(h, p);
    }

    f = pb_open(p, 4u); /* FrameMetadata */
    p = pb_f64_bits(f, 1u, f64_from_i64((int64_t)frame_start_us));
    p = pb_f64_bits(p, 2u, f64_from_i64((int64_t)(frame_start_us + (uint64_t)readout_us)));
    p = pb_u32(p, 3u, k + 1u);
    p = pb_f32_bits(p, 12u, 0u);
    p = pb_f32_bits(p, 13u, f32_from_ratio(Z502_Z50II_CROP_Y, 1u));
    p = pb_f32_bits(p, 14u, f32_from_ratio(Z502_Z50II_CROP_W, 1u));
    p = pb_f32_bits(p, 15u, f32_from_ratio(Z502_Z50II_CROP_H, 1u));

    /* Emit IMUData (field 17): 24 B payload (tag+len = 3 B -> 27 B total per sample) */
    z502_gyr_rec_t rec;
    while (gyr_peek(rdr, &rec)) {
        if (rec.dt_us >= frame_end_win_us) {
            break;
        }
        gyr_consume(rdr);
        if (p + 27 > lim) {
            continue;
        }
        /* Convert raw LSB to deg/s subtracting clip zero-drift bias:
         * mdps = round(raw * 2000 / 131) - bias_mdps; dps = mdps / 1000 */
        int64_t mdx = ((int64_t)rec.gx * 2000LL) / 131LL - (int64_t)ctx->clip_bias_mdps[0];
        int64_t mdy = ((int64_t)rec.gy * 2000LL) / 131LL - (int64_t)ctx->clip_bias_mdps[1];
        int64_t mdz = ((int64_t)rec.gz * 2000LL) / 131LL - (int64_t)ctx->clip_bias_mdps[2];

        p = pb_var(p, (17u << 3) | 2u);
        p = pb_var(p, 24u); /* 9 (f64 ts) + 3 * 5 (f32 gx/gy/gz) = 24 bytes */
        p = pb_f64_bits(p, 1u, f64_from_i64((int64_t)rec.dt_us));
        p = pb_f32_bits(p, 2u, f32_from_ratio(mdx, 1000u));
        p = pb_f32_bits(p, 3u, f32_from_ratio(mdy, 1000u));
        p = pb_f32_bits(p, 4u, f32_from_ratio(mdz, 1000u));
    }
    pb_close(f, p);

    /* Pad remainder of 640-byte slot with unknown bytes field 100 (skipped by readers) */
    uint32_t rem = (uint32_t)((slot + Z502_PROTO_SLOT_BYTES) - p);
    p = pb_var(p, (100u << 3) | 2u);
    rem -= 2u; /* field 100 tag is 2 bytes (0xA2, 0x06) */
    if (rem - 1u < 128u) {
        *p++ = (uint8_t)(rem - 1u);
        rem -= 1u;
    } else {
        uint32_t plen = rem - 2u;
        *p++ = (uint8_t)((plen & 0x7Fu) | 0x80u);
        *p++ = (uint8_t)(plen >> 7);
        rem = plen;
    }
    while (rem-- > 0u) {
        *p++ = 0u;
    }
}

static int write_all(int32_t fd, uint8_t *buf, uint32_t len) {
    uint32_t actual = 0u;
    EMB_DCACHE_CLEAN(buf, (uint64_t)len);
    (void)EMB_FILE_WRITE(fd, buf, len, &actual);
    return (actual == len) ? 1 : 0;
}

int z502_gyro_embed_mov(z502_gyro_ctx_t *ctx, int32_t mov_fd) {
    /* 1. Determine exact 64-bit EOF first, then stream-parse mvhd + vide trak */
    int64_t eof_pos = 0;
    if (EMB_FILE_SEEK64(mov_fd, 0, 2u /* SEEK_END */, &eof_pos) == 0 || eof_pos < 0x10000) {
        return 0;
    }
    uint64_t eof_off = (uint64_t)eof_pos;

    mov_info_t info;
    if (!parse_stock_mov_hdr(mov_fd, eof_off, ctx->rd_buf, &info)) {
        return 0;
    }

    /* 2. Seek back to exact 64-bit EOF (never modifies any byte of stock clip!) */
    int64_t end_check = 0;
    if (EMB_FILE_SEEK64(mov_fd, (int64_t)eof_off, 0u /* SEEK_SET */, &end_check) == 0) {
        return 0;
    }

    /* 3. Open temporary .GYR binary sample stream for reading */
    int32_t gyr_fd = EMB_FILE_OPEN(ctx->gyr_path, 0u /* O_RDONLY */, 0u);
    if (gyr_fd < 0) {
        return 0;
    }

    gyr_rdr_t rdr;
    rdr.fd = gyr_fd;
    rdr.pos = 0u;
    rdr.len = 0u;
    rdr.eof = 0;
    rdr.has_peek = 0;
    rdr.buf = ctx->rd_buf;

    /* 4. Write 16-byte 64-bit mdat header */
    uint64_t mdat_total = 16ull + (uint64_t)info.nf * (uint64_t)Z502_PROTO_SLOT_BYTES;
    uint8_t *p = ctx->io_buf;
    p = wr_be32(p, 1u);
    p = wr_be32(p, FOURCC('m', 'd', 'a', 't'));
    p = wr_be32(p, (uint32_t)(mdat_total >> 32));
    p = wr_be32(p, (uint32_t)(mdat_total & 0xFFFFFFFFu));
    if (!write_all(mov_fd, ctx->io_buf, 16u)) {
        (void)EMB_FILE_CLOSE(gyr_fd);
        return 0;
    }

    /* 5. Stream nf fixed 640-byte GyroflowProtobuf samples in 3840-byte (6-slot) batches */
    uint32_t readout_us = (info.width >= 3840u) ? Z502_Z50II_READOUT_4K_US : Z502_Z50II_READOUT_HD_US;
    uint32_t io_pos = 0u;
    int ok = 1;

    for (uint32_t k = 0u; k < info.nf; k++) {
        uint64_t f_start = ((uint64_t)k * (uint64_t)info.vdelta * 1000000ull) / (uint64_t)info.vts;
        uint64_t f_next = ((uint64_t)(k + 1u) * (uint64_t)info.vdelta * 1000000ull) / (uint64_t)info.vts;
        if (k + 1u == info.nf) {
            f_next += 20000ull; /* absorb trailing tail sample on final frame */
        }
        build_proto_slot(ctx->io_buf + io_pos, &info, ctx, k, f_start, f_next, readout_us, &rdr);
        io_pos += Z502_PROTO_SLOT_BYTES;
        if (io_pos + Z502_PROTO_SLOT_BYTES > Z502_GYRO_IO_BUF_SIZE) {
            if (!write_all(mov_fd, ctx->io_buf, io_pos)) {
                ok = 0;
                break;
            }
            io_pos = 0u;
        }
    }
    if (ok && io_pos > 0u) {
        if (!write_all(mov_fd, ctx->io_buf, io_pos)) {
            ok = 0;
        }
    }
    (void)EMB_FILE_CLOSE(gyr_fd);
    if (!ok) {
        return 0;
    }

    /* 6. Append second top-level moov containing ONLY our 382-byte gpmd trak */
    uint32_t trak_sz = build_gpmd_trak(ctx->io_buf + 8u, &info, eof_off + 16ull);
    (void)wr_be32(ctx->io_buf, 8u + trak_sz);
    (void)wr_be32(ctx->io_buf + 4u, FOURCC('m', 'o', 'o', 'v'));
    return write_all(mov_fd, ctx->io_buf, 8u + trak_sz);
}
