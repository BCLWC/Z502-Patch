/* z502-patch — Hidden InvenSense ICM-42605 200 Hz Gyroscope + Auto Zero-Drift +
 * Non-Destructive Gyroflow Protobuf (.MOV/.MP4) & .gcsv Sidecar Exporter.
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 * Hardware-verified on Nikon Z50II C1.03 (200.67 Hz, 0 drops, INTF_CONFIG0=0x22):
 *   - Hook 1 (0x402E2CA8 & 0x402E2F58 -> 0x402E2AA0): latches movie clip path on
 *     .~OV / .~P4 / .MOV / .MP4 write-open and arms recording.
 *   - Hook 2 (0x40C8B450 -> 0x40C8C450): live ~20 Hz IMU poll loop. Wakes
 *     ICM-42605 200 Hz gyro FIFO (+/-500 dps), reads INTF_CONFIG0 (0x4C) for
 *     dynamic endianness, drains <=16 B chunks into SPSC ring, skips 50 ms
 *     startup transient, and restores stock accel-only mode on stop.
 *   - Hook 3 (0x40CF1060 -> 0x40CF14EC): Track-1 tkhd writer at movie stop.
 *   - 10 Hz CaptureService tick (z502_gyro_gcsv_tick): runs 0.5 s window auto
 *     zero-drift bias estimator, writes bias-corrected .gcsv and/or .gyr temp
 *     stream, then post-stop appends GyroflowProtobuf track onto .MOV/.MP4 via
 *     z502_gyro_embed_mov() and unlinks temporary .gyr.
 */
#include <stddef.h>
#include "gyro_gcsv.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void    *(*gyro_heap_alloc_fn)(uint32_t bytes, uint32_t pool);
typedef void     (*gyro_dcache_clean_fn)(const void *va, uint64_t len);
typedef int32_t  (*gyro_file_open_fn)(const char *path, uint32_t flags, uint32_t mode);
typedef int32_t  (*gyro_file_dispatch_fn)(void *req);
typedef int32_t  (*gyro_file_creat_fn)(const char *path, uint32_t attr);
typedef int32_t  (*gyro_file_write_fn)(int32_t fd, const void *src, uint32_t bytes, uint32_t *actual);
typedef int32_t  (*gyro_file_unlink_fn)(const char *path);
typedef int32_t  (*gyro_file_close_fn)(int32_t fd);
typedef int32_t  (*gyro_i2c_lock_fn)(uint32_t handle);
typedef int32_t  (*gyro_i2c_xfer_fn)(uint32_t handle, void *req32);
typedef int32_t  (*gyro_i2c_unlock_fn)(uint32_t handle);
typedef int32_t  (*gyro_imu_write_reg_fn)(uint8_t reg, const uint8_t *data, uint32_t len);
typedef uint64_t (*gyro_imu_stock_read_fn)(void);
typedef uint64_t (*gyro_tkhd_writer_fn)(void *arg);

#define GYRO_HEAP_ALLOC      ((gyro_heap_alloc_fn)(uintptr_t)FW_FN_HEAP_ALLOC)
#define GYRO_DCACHE_CLEAN    ((gyro_dcache_clean_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)
#define GYRO_FILE_OPEN       ((gyro_file_open_fn)(uintptr_t)FW_FN_FILE_OPEN)
#define GYRO_FILE_DISPATCH   ((gyro_file_dispatch_fn)(uintptr_t)FW_FN_FILE_DISPATCH)
#define GYRO_FILE_CREAT      ((gyro_file_creat_fn)(uintptr_t)FW_FN_FILE_CREAT)
#define GYRO_FILE_WRITE      ((gyro_file_write_fn)(uintptr_t)FW_FN_FILE_WRITE)
#define GYRO_FILE_UNLINK     ((gyro_file_unlink_fn)(uintptr_t)FW_FN_FILE_UNLINK)
#define GYRO_FILE_CLOSE      ((gyro_file_close_fn)(uintptr_t)FW_FN_FILE_CLOSE)
#define GYRO_I2C_LOCK        ((gyro_i2c_lock_fn)(uintptr_t)FW_FN_I2C_LOCK)
#define GYRO_I2C_XFER        ((gyro_i2c_xfer_fn)(uintptr_t)FW_FN_I2C_XFER)
#define GYRO_I2C_UNLOCK      ((gyro_i2c_unlock_fn)(uintptr_t)FW_FN_I2C_UNLOCK)
#define GYRO_IMU_WRITE_REG   ((gyro_imu_write_reg_fn)(uintptr_t)FW_FN_IMU_WRITE_REG)
#define GYRO_IMU_STOCK_READ  ((gyro_imu_stock_read_fn)(uintptr_t)FW_FN_IMU_STOCK_READ)
#define GYRO_TKHD_WRITER     ((gyro_tkhd_writer_fn)(uintptr_t)FW_FN_VIDEO_TKHD_WRITER)

typedef struct {
    uint32_t       flags;
    uint16_t       addr;
    uint16_t       pad;
    const uint8_t *tx;
    uint8_t       *rx;
    uint32_t       tx_len;
    uint32_t       rx_len;
} gyro_i2c_req_t;

static const char k_gcsv_header_prefix[] =
    "GYROFLOW IMU LOG\n"
    "version,1.3\n"
    "id,Nikon_Z50II_z502patch\n"
    "orientation,XYZ\n"
    "tscale,0.000001\n"
    "gscale,0.000266462\n"
    "note,ICM-42605 200Hz +/-500dps intf=0x";

static const char k_gcsv_header_cols[] = "\nt,gx,gy,gz\n";
static const char k_hex_digits[] = "0123456789ABCDEF";

static inline void dmb_ish(void) {
    __asm__ volatile("dmb ish" ::: "memory");
}

static inline uint64_t read_cntpct(void) {
    uint64_t v = 0ull;
    __asm__ volatile("mrs %0, cntpct_el0" : "=r"(v));
    return v;
}

static inline uint64_t read_cntfrq(void) {
    uint64_t v = 0ull;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(v));
    return (v != 0ull) ? v : 24000000ull;
}

static inline uint32_t load_mode(void) {
    uint32_t m = z502_persist_get_field_w2(
        Z502_PERSIST_W2_GYRO_GCSV_SHIFT, Z502_PERSIST_W2_GYRO_GCSV_MASK, Z502_GYRO_MODE_OFF);
    return (m < Z502_GYRO_MODE_COUNT) ? m : Z502_GYRO_MODE_OFF;
}

static inline int mode_wants_gcsv(uint32_t m) {
    return (m == Z502_GYRO_MODE_GCSV || m == Z502_GYRO_MODE_BOTH);
}

static inline int mode_wants_embed(uint32_t m) {
    return (m == Z502_GYRO_MODE_EMBED || m == Z502_GYRO_MODE_BOTH);
}

static inline volatile z502_gyro_anchor_t *gyro_anchor_ptr(void) {
    uint64_t raw = *(const volatile uint64_t *)(uintptr_t)(
        FW_STYLE_WORDS_VA + (uint64_t)FW_GYRO_ANCHOR_TEXT_SLOT * 24ull + 8ull);
    if (raw == 0ull) {
        return NULL;
    }
    return (volatile z502_gyro_anchor_t *)(uintptr_t)((raw + 7ull) & ~7ull);
}

static z502_gyro_ctx_t *gyro_get_ctx(void) {
    volatile z502_gyro_anchor_t *anc = gyro_anchor_ptr();
    if (!anc || anc->magic != Z502_GYRO_ANCHOR_MAGIC) {
        return NULL;
    }
    return anc->ctx;
}

static void zero_bytes(void *dst, uint32_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (uint32_t i = 0u; i < n; i++) {
        p[i] = 0u;
    }
}

static z502_gyro_ctx_t *gyro_get_or_alloc_ctx(void) {
    volatile z502_gyro_anchor_t *anc = gyro_anchor_ptr();
    if (!anc) {
        return NULL;
    }
    if (anc->magic == Z502_GYRO_ANCHOR_MAGIC && anc->ctx != NULL) {
        return anc->ctx;
    }
    void *raw = GYRO_HEAP_ALLOC((uint32_t)(sizeof(z502_gyro_ctx_t) + 64u), FW_HEAP_POOL_DEFAULT);
    if (!raw) {
        return NULL;
    }
    uintptr_t aligned = ((uintptr_t)raw + 63ull) & ~63ull;
    z502_gyro_ctx_t *ctx = (z502_gyro_ctx_t *)aligned;
    zero_bytes(ctx, (uint32_t)sizeof(z502_gyro_ctx_t));
    ctx->gcsv_fd = -1;
    ctx->gyr_fd = -1;
    ctx->freq_hz = read_cntfrq();
    anc->ctx = ctx;
    dmb_ish();
    anc->magic = Z502_GYRO_ANCHOR_MAGIC;
    return ctx;
}

static char to_upper(char c) {
    return (c >= 'a' && c <= 'z') ? (char)(c - ('a' - 'A')) : c;
}

static uint32_t cstr_len(const char *s, uint32_t max_len) {
    uint32_t n = 0u;
    while (n < max_len && s[n] != '\0') {
        n++;
    }
    return n;
}

/* Match Nikon movie clip paths: .~OV / .MOV -> 1, .~P4 / .MP4 -> 2, else 0 */
static int classify_movie_path(const char *path, uint32_t *out_len) {
    uint32_t len = cstr_len(path, Z502_GYRO_PATH_MAX - 8u);
    if (len < 6u || path[len] != '\0' || path[len - 4u] != '.') {
        return 0;
    }
    char c1 = to_upper(path[len - 3u]);
    char c2 = to_upper(path[len - 2u]);
    char c3 = to_upper(path[len - 1u]);
    if ((c1 == '~' && c2 == 'O' && c3 == 'V') || (c1 == 'M' && c2 == 'O' && c3 == 'V')) {
        *out_len = len;
        return 1; /* MOV */
    }
    if ((c1 == '~' && c2 == 'P' && c3 == '4') || (c1 == 'M' && c2 == 'P' && c3 == '4')) {
        *out_len = len;
        return 2; /* MP4 */
    }
    return 0;
}

static void build_path_ext(char *dst, const char *src, uint32_t base_len, const char *ext) {
    for (uint32_t i = 0u; i < base_len; i++) {
        dst[i] = src[i];
    }
    uint32_t j = 0u;
    while (ext[j] != '\0') {
        dst[base_len + j] = ext[j];
        j++;
    }
    dst[base_len + j] = '\0';
}

/* ---- Auto Zero-Drift Bias Calibration ---- */

static void cal_set_clip_bias(z502_gyro_ctx_t *ctx, const int32_t mdps[3], int save_session) {
    for (int a = 0; a < 3; a++) {
        ctx->clip_bias_mdps[a] = mdps[a];
        int64_t lsb = ((int64_t)mdps[a] * 131LL + (mdps[a] >= 0 ? 1000LL : -1000LL)) / 2000LL;
        ctx->clip_bias_lsb[a] = (int32_t)lsb;
        if (save_session) {
            ctx->session_bias_mdps[a] = mdps[a];
        }
    }
    if (save_session) {
        ctx->session_bias_valid = 1u;
    }
    ctx->clip_bias_locked = 1u;
}

static void cal_eval_window(z502_gyro_ctx_t *ctx, int force) {
    if (ctx->clip_bias_locked) {
        return;
    }
    uint32_t n = ctx->cal_n;
    if (n >= 20u) {
        int still = 1;
        int64_t vmax = 0;
        int32_t mean_mdps[3];
        int64_t n64 = (int64_t)n;
        int64_t n2 = n64 * n64;

        for (int a = 0; a < 3; a++) {
            int64_t s1 = ctx->cal_sum[a];
            int64_t q = n64 * ctx->cal_sq[a] - s1 * s1;
            int64_t var = (q > 0) ? (q / n2) : 0;
            if (var > Z502_GYRO_STILL_VAR_LSB2) {
                still = 0;
            }
            if (var > vmax) {
                vmax = var;
            }
            int64_t num = s1 * 2000LL;
            int64_t den = n64 * 131LL;
            mean_mdps[a] = (int32_t)((num >= 0 ? (num + den / 2) : (num - den / 2)) / den);
            if (ctx->session_bias_valid) {
                int32_t diff = mean_mdps[a] - ctx->session_bias_mdps[a];
                if (diff > Z502_GYRO_AGREE_MDPS || diff < -Z502_GYRO_AGREE_MDPS) {
                    still = 0;
                }
            }
        }
        ctx->cal_wins++;
        if (still) {
            cal_set_clip_bias(ctx, mean_mdps, 1);
            return;
        }
        if (!ctx->cal_have_best || vmax < ctx->cal_best_var) {
            ctx->cal_have_best = 1u;
            ctx->cal_best_var = vmax;
            for (int a = 0; a < 3; a++) {
                ctx->cal_best_mdps[a] = mean_mdps[a];
            }
        }
    }

    if (ctx->session_bias_valid && (ctx->cal_wins >= 1u || force)) {
        cal_set_clip_bias(ctx, ctx->session_bias_mdps, 0);
        return;
    }
    if (ctx->cal_wins >= Z502_GYRO_CAL_MAX_WINS || force) {
        if (ctx->cal_have_best && ctx->cal_best_var <= Z502_GYRO_QUIET_VAR_LSB2) {
            cal_set_clip_bias(ctx, ctx->cal_best_mdps, 0);
        } else {
            int32_t zero[3] = { 0, 0, 0 };
            cal_set_clip_bias(ctx, zero, 0);
        }
        return;
    }
    ctx->cal_n = 0u;
    for (int a = 0; a < 3; a++) {
        ctx->cal_sum[a] = 0;
        ctx->cal_sq[a] = 0;
    }
}

static void cal_feed(z502_gyro_ctx_t *ctx, int16_t gx, int16_t gy, int16_t gz) {
    if (ctx->clip_bias_locked) {
        return;
    }
    int64_t v[3] = { (int64_t)gx, (int64_t)gy, (int64_t)gz };
    for (int a = 0; a < 3; a++) {
        ctx->cal_sum[a] += v[a];
        ctx->cal_sq[a] += v[a] * v[a];
    }
    ctx->cal_n++;
    if (ctx->cal_n >= Z502_GYRO_CAL_WIN_N) {
        cal_eval_window(ctx, 0);
    }
}

/* ---- ICM-42605 I2C helpers ---- */

static int icm_write_u8(uint8_t reg, uint8_t val) {
    return (GYRO_IMU_WRITE_REG(reg, &val, 1u) != 0) ? 1 : 0;
}

static int icm_read_reg(uint8_t reg, uint8_t *dst, uint32_t len) {
    uint32_t handle = *(const volatile uint32_t *)(uintptr_t)FW_IMU_I2C_HANDLE_VA;
    if (GYRO_I2C_LOCK(handle) != 0) {
        return 0;
    }
    gyro_i2c_req_t req;
    req.flags = 1u;
    req.addr = Z502_ICM_I2C_ADDR;
    req.pad = 0u;
    req.tx = &reg;
    req.rx = dst;
    req.tx_len = 1u;
    req.rx_len = len;
    int32_t rc = GYRO_I2C_XFER(handle, &req);
    GYRO_I2C_UNLOCK(handle);
    return (rc == 0) ? 1 : 0;
}

static int icm_start_gyro_fifo(z502_gyro_ctx_t *ctx) {
    if (!icm_write_u8(Z502_ICM_REG_BANK_SEL, 0x00u)) {
        return 0;
    }
    uint8_t intf0 = 0x22u; /* Z50II stock default: BE count, LE sensor data */
    if (icm_read_reg(Z502_ICM_REG_INTF_CFG0, &intf0, 1u)) {
        ctx->intf_cfg0 = intf0;
    } else {
        ctx->intf_cfg0 = 0x22u;
    }
    if (!icm_write_u8(Z502_ICM_REG_GYRO_CFG0, 0x47u)) { /* +/-500 dps @ 200 Hz */
        return 0;
    }
    if (!icm_write_u8(Z502_ICM_REG_FIFO_CONFIG, 0x40u)) { /* Stream-to-FIFO */
        return 0;
    }
    if (!icm_write_u8(Z502_ICM_REG_FIFO_CFG1, 0x02u)) { /* Gyro-only 8B packets */
        return 0;
    }
    if (!icm_write_u8(Z502_ICM_REG_PWR_MGMT0, 0x0Fu)) { /* Gyro LN + Accel LN */
        return 0;
    }
    (void)icm_write_u8(Z502_ICM_REG_SIG_RESET, 0x02u);  /* FIFO_FLUSH */
    ctx->warmup_rem = Z502_GYRO_WARMUP_SKIP;
    return 1;
}

static void icm_stop_gyro_fifo(void) {
    (void)icm_write_u8(Z502_ICM_REG_BANK_SEL, 0x00u);
    (void)icm_write_u8(Z502_ICM_REG_FIFO_CONFIG, 0x00u);
    (void)icm_write_u8(Z502_ICM_REG_FIFO_CFG1, 0x00u);
    (void)icm_write_u8(Z502_ICM_REG_PWR_MGMT0, 0x03u); /* Stock Accel LN, Gyro OFF */
    (void)icm_write_u8(Z502_ICM_REG_SIG_RESET, 0x02u);
}

static void icm_drain_fifo(z502_gyro_ctx_t *ctx) {
    uint8_t cnt_buf[2];
    if (!icm_read_reg(Z502_ICM_REG_FIFO_COUNTH, cnt_buf, 2u)) {
        return;
    }
    uint8_t intf0 = ctx->intf_cfg0;
    uint32_t raw_cnt = (intf0 & 0x20u)
        ? (((uint32_t)cnt_buf[0] << 8) | (uint32_t)cnt_buf[1])
        : (((uint32_t)cnt_buf[1] << 8) | (uint32_t)cnt_buf[0]);
    uint32_t pkts = (intf0 & 0x40u) ? raw_cnt : (raw_cnt >> 3);
    if (pkts == 0u) {
        return;
    }
    if (pkts > Z502_GYRO_MAX_PKTS_POLL) {
        pkts = Z502_GYRO_MAX_PKTS_POLL;
    }

    uint64_t now = read_cntpct();
    uint64_t step = ctx->freq_hz / 200ull;
    uint32_t done = 0u;
    uint8_t raw[16];
    int data_be = ((intf0 & 0x10u) != 0u);

    while (done < pkts) {
        uint32_t batch = ((pkts - done) >= 2u) ? 2u : 1u;
        if (!icm_read_reg(Z502_ICM_REG_FIFO_DATA, raw, batch * 8u)) {
            break;
        }
        int desync = 0;
        for (uint32_t i = 0u; i < batch; i++) {
            const uint8_t *p = &raw[i * 8u];
            if ((p[0] & 0xFCu) != 0x20u) {
                ctx->desyncs++;
                (void)icm_write_u8(Z502_ICM_REG_SIG_RESET, 0x02u);
                desync = 1;
                break;
            }
            if (ctx->warmup_rem > 0u) {
                ctx->warmup_rem--;
                continue;
            }
            int16_t gx, gy, gz;
            if (data_be) {
                gx = (int16_t)(((uint16_t)p[1] << 8) | (uint16_t)p[2]);
                gy = (int16_t)(((uint16_t)p[3] << 8) | (uint16_t)p[4]);
                gz = (int16_t)(((uint16_t)p[5] << 8) | (uint16_t)p[6]);
            } else {
                gx = (int16_t)(((uint16_t)p[2] << 8) | (uint16_t)p[1]);
                gy = (int16_t)(((uint16_t)p[4] << 8) | (uint16_t)p[3]);
                gz = (int16_t)(((uint16_t)p[6] << 8) | (uint16_t)p[5]);
            }
            uint32_t rem = pkts - 1u - (done + i);
            uint64_t ts;
            if (now > (uint64_t)rem * step) {
                ts = now - (uint64_t)rem * step;
                if (ctx->last_ticks != 0ull && ts <= ctx->last_ticks) {
                    ts = ctx->last_ticks + 1ull;
                }
            } else {
                ts = ctx->last_ticks + step;
            }
            ctx->last_ticks = ts;

            uint32_t h = ctx->head;
            uint32_t t = ctx->tail;
            if ((h - t) >= Z502_GYRO_RING_CAP) {
                ctx->dropped++;
            } else {
                z502_gyro_sample_t *slot = &ctx->ring[h & Z502_GYRO_RING_MASK];
                slot->t_ticks = ts;
                slot->gx = gx;
                slot->gy = gy;
                slot->gz = gz;
                slot->pad = 0u;
                dmb_ish();
                ctx->head = h + 1u;
            }
        }
        if (desync) {
            break;
        }
        done += batch;
    }
}

/* ---- Text formatting & SD flush helpers ---- */

static uint32_t append_bytes(uint8_t *buf, uint32_t pos, const char *s, uint32_t n) {
    for (uint32_t i = 0u; i < n; i++) {
        buf[pos + i] = (uint8_t)s[i];
    }
    return pos + n;
}

static uint32_t append_u64(uint8_t *buf, uint32_t pos, uint64_t v) {
    char tmp[24];
    uint32_t n = 0u;
    if (v == 0ull) {
        buf[pos++] = '0';
        return pos;
    }
    while (v != 0ull && n < 24u) {
        tmp[n++] = (char)('0' + (v % 10ull));
        v /= 10ull;
    }
    while (n > 0u) {
        buf[pos++] = (uint8_t)tmp[--n];
    }
    return pos;
}

static uint32_t append_i32(uint8_t *buf, uint32_t pos, int32_t v) {
    uint64_t mag;
    if (v < 0) {
        buf[pos++] = '-';
        mag = (uint64_t)(-(int64_t)v);
    } else {
        mag = (uint64_t)v;
    }
    return append_u64(buf, pos, mag);
}

static void flush_fd_buf(int32_t fd, uint8_t *buf, uint32_t len) {
    if (fd < 0 || len == 0u) {
        return;
    }
    uint32_t actual = 0u;
    GYRO_DCACHE_CLEAN(buf, (uint64_t)len);
    (void)GYRO_FILE_WRITE(fd, buf, len, &actual);
}

static uint32_t fmt_gcsv_line(uint8_t *buf, uint32_t pos, const z502_gyro_ctx_t *ctx,
                              const z502_gyr_rec_t *r) {
    int32_t bx = ctx->clip_bias_locked ? ctx->clip_bias_lsb[0] : (ctx->session_bias_valid ? (int32_t)(((int64_t)ctx->session_bias_mdps[0] * 131LL) / 2000LL) : 0);
    int32_t by = ctx->clip_bias_locked ? ctx->clip_bias_lsb[1] : (ctx->session_bias_valid ? (int32_t)(((int64_t)ctx->session_bias_mdps[1] * 131LL) / 2000LL) : 0);
    int32_t bz = ctx->clip_bias_locked ? ctx->clip_bias_lsb[2] : (ctx->session_bias_valid ? (int32_t)(((int64_t)ctx->session_bias_mdps[2] * 131LL) / 2000LL) : 0);

    pos = append_u64(buf, pos, r->dt_us);
    buf[pos++] = ',';
    pos = append_i32(buf, pos, (int32_t)r->gx - bx);
    buf[pos++] = ',';
    pos = append_i32(buf, pos, (int32_t)r->gy - by);
    buf[pos++] = ',';
    pos = append_i32(buf, pos, (int32_t)r->gz - bz);
    buf[pos++] = '\n';
    return pos;
}

static void flush_gcsv_deferred(z502_gyro_ctx_t *ctx) {
    if (ctx->gcsv_defer_done || ctx->gcsv_fd < 0) {
        return;
    }
    ctx->gcsv_defer_done = 1u;
    uint32_t pos = 0u;
    for (uint32_t i = 0u; i < ctx->gcsv_defer_n; i++) {
        pos = fmt_gcsv_line(ctx->io_buf, pos, ctx, &ctx->gcsv_defer[i]);
        ctx->samples_written++;
        if (pos >= (Z502_GYRO_IO_BUF_SIZE - 64u)) {
            flush_fd_buf(ctx->gcsv_fd, ctx->io_buf, pos);
            pos = 0u;
        }
    }
    if (pos > 0u) {
        flush_fd_buf(ctx->gcsv_fd, ctx->io_buf, pos);
    }
    ctx->gcsv_defer_n = 0u;
}

static void drain_ring_to_sd(z502_gyro_ctx_t *ctx) {
    uint64_t freq = (ctx->freq_hz != 0ull) ? ctx->freq_hz : 24000000ull;
    uint32_t gcsv_pos = 0u;
    uint32_t gyr_pos = 0u;
    int do_gcsv = (ctx->gcsv_fd >= 0);
    int do_gyr = (ctx->gyr_fd >= 0);

    while (ctx->tail != ctx->head) {
        dmb_ish();
        z502_gyro_sample_t s = ctx->ring[ctx->tail & Z502_GYRO_RING_MASK];
        ctx->tail++;

        if (ctx->t0_ticks == 0ull) {
            ctx->t0_ticks = s.t_ticks;
        }
        uint64_t dt_ticks = (s.t_ticks >= ctx->t0_ticks) ? (s.t_ticks - ctx->t0_ticks) : 0ull;
        uint64_t dt_us = (dt_ticks / freq) * 1000000ull + ((dt_ticks % freq) * 1000000ull) / freq;

        cal_feed(ctx, s.gx, s.gy, s.gz);

        z502_gyr_rec_t rec;
        rec.dt_us = dt_us;
        rec.gx = s.gx;
        rec.gy = s.gy;
        rec.gz = s.gz;
        rec.pad = 0u;

        if (do_gyr) {
            z502_gyr_rec_t *dst = (z502_gyr_rec_t *)(ctx->rd_buf + gyr_pos);
            *dst = rec;
            gyr_pos += (uint32_t)sizeof(z502_gyr_rec_t);
            ctx->gyr_samples++;
            if (gyr_pos >= Z502_GYRO_IO_BUF_SIZE) {
                flush_fd_buf(ctx->gyr_fd, ctx->rd_buf, gyr_pos);
                gyr_pos = 0u;
            }
        }

        if (do_gcsv) {
            if (!ctx->gcsv_defer_done && !ctx->clip_bias_locked && !ctx->session_bias_valid &&
                ctx->gcsv_defer_n < Z502_GYRO_GCSV_DEFER_MAX) {
                ctx->gcsv_defer[ctx->gcsv_defer_n++] = rec;
                if (ctx->clip_bias_locked || ctx->gcsv_defer_n >= Z502_GYRO_GCSV_DEFER_MAX) {
                    flush_gcsv_deferred(ctx);
                }
            } else {
                if (!ctx->gcsv_defer_done) {
                    flush_gcsv_deferred(ctx);
                }
                gcsv_pos = fmt_gcsv_line(ctx->io_buf, gcsv_pos, ctx, &rec);
                ctx->samples_written++;
                if (gcsv_pos >= (Z502_GYRO_IO_BUF_SIZE - 64u)) {
                    flush_fd_buf(ctx->gcsv_fd, ctx->io_buf, gcsv_pos);
                    gcsv_pos = 0u;
                }
            }
        }
    }

    if (do_gyr && gyr_pos > 0u) {
        flush_fd_buf(ctx->gyr_fd, ctx->rd_buf, gyr_pos);
    }
    if (do_gcsv && gcsv_pos > 0u) {
        flush_fd_buf(ctx->gcsv_fd, ctx->io_buf, gcsv_pos);
    }
}

/* ---- Native Menu Callbacks ---- */

uint32_t z502_gyro_gcsv_menu_get(void) {
    return load_mode();
}

void z502_gyro_gcsv_menu_pick(uint32_t idx) {
    uint32_t m = (idx < Z502_GYRO_MODE_COUNT) ? idx : Z502_GYRO_MODE_OFF;
    z502_persist_set_field_w2(
        Z502_PERSIST_W2_GYRO_GCSV_SHIFT, Z502_PERSIST_W2_GYRO_GCSV_MASK, m);
}

/* ---- Direct-BL Hook Wrappers ---- */

int32_t z502_gyro_file_open_wrap(void *req) {
    int32_t fd = GYRO_FILE_DISPATCH(req);
    uint32_t mode = load_mode();
    if (fd < 0 || mode == Z502_GYRO_MODE_OFF || !z502_gate_allows_features()) {
        return fd;
    }
    const uint8_t *r = (const uint8_t *)req;
    uint32_t cmd = *(const uint32_t *)(r + 0x10Cu);
    uint32_t flags = *(const uint32_t *)(r + 0x28u);
    const char *path = *(const char *const *)(r + 0x20u);

    /* Only latch write-create of a new movie clip (not flags==2 O_RDWR embed open!) */
    if (!((cmd == 4u && flags != 0u && flags != 2u) || cmd == 12u) || path == NULL) {
        return fd;
    }
    uint32_t len = 0u;
    int kind = classify_movie_path(path, &len);
    if (kind == 0) {
        return fd;
    }
    z502_gyro_ctx_t *ctx = gyro_get_or_alloc_ctx();
    if (!ctx || ctx->state != Z502_GYRO_ST_IDLE) {
        return fd;
    }

    uint32_t base_len = len - 4u;
    build_path_ext(ctx->gcsv_path, path, base_len, ".gcsv");
    build_path_ext(ctx->gyr_path, path, base_len, ".gyr");
    build_path_ext(ctx->mov_path, path, base_len, (kind == 1) ? ".MOV" : ".MP4");

    ctx->clip_mode = mode;
    ctx->head = 0u;
    ctx->tail = 0u;
    ctx->gcsv_fd = -1;
    ctx->gyr_fd = -1;
    ctx->header_written = 0u;
    ctx->samples_written = 0u;
    ctx->gyr_samples = 0u;
    ctx->dropped = 0u;
    ctx->desyncs = 0u;
    ctx->stop_wait_ticks = 0u;
    ctx->mov_wait_ticks = 0u;
    ctx->embed_ok = 0u;
    ctx->t0_ticks = 0ull;
    ctx->last_ticks = 0ull;
    ctx->freq_hz = read_cntfrq();

    /* Reset per-clip calibration (preserving session_bias_mdps across clips!) */
    ctx->clip_bias_locked = 0u;
    ctx->cal_n = 0u;
    ctx->cal_wins = 0u;
    ctx->cal_have_best = 0u;
    ctx->cal_best_var = 0;
    for (int a = 0; a < 3; a++) {
        ctx->clip_bias_mdps[a] = 0;
        ctx->clip_bias_lsb[a] = 0;
        ctx->cal_sum[a] = 0;
        ctx->cal_sq[a] = 0;
        ctx->cal_best_mdps[a] = 0;
    }
    ctx->gcsv_defer_n = 0u;
    ctx->gcsv_defer_done = 0u;

    dmb_ish();
    ctx->state = Z502_GYRO_ST_ARMED;
    return fd;
}

uint64_t z502_gyro_imu_poll_wrap(void) {
    uint64_t ret = GYRO_IMU_STOCK_READ();
    if (!z502_gate_allows_features()) {
        return ret;
    }
    z502_gyro_ctx_t *ctx = gyro_get_ctx();
    if (!ctx) {
        return ret;
    }
    uint32_t st = ctx->state;
    if (st == Z502_GYRO_ST_IDLE || st == Z502_GYRO_ST_WAIT_MOV) {
        if (ctx->imu_active) {
            icm_stop_gyro_fifo();
            ctx->imu_active = 0u;
        }
        return ret;
    }
    if (*(const volatile uint8_t *)(uintptr_t)FW_IMU_IS_ICM_VA != 1u) {
        return ret;
    }

    if (st == Z502_GYRO_ST_ARMED) {
        if (!ctx->imu_active) {
            if (icm_start_gyro_fifo(ctx)) {
                ctx->imu_active = 1u;
                dmb_ish();
                ctx->state = Z502_GYRO_ST_RECORDING;
            }
        } else {
            ctx->state = Z502_GYRO_ST_RECORDING;
        }
        return ret;
    }
    if (st == Z502_GYRO_ST_RECORDING) {
        if (ctx->imu_active) {
            icm_drain_fifo(ctx);
        }
        return ret;
    }
    if (st == Z502_GYRO_ST_STOPPING) {
        if (ctx->imu_active) {
            icm_drain_fifo(ctx);
            icm_stop_gyro_fifo();
            dmb_ish();
            ctx->imu_active = 0u;
        }
    }
    return ret;
}

uint64_t z502_gyro_movie_stop_wrap(void *arg) {
    uint64_t ret = GYRO_TKHD_WRITER(arg);
    z502_gyro_ctx_t *ctx = gyro_get_ctx();
    if (ctx && (ctx->state == Z502_GYRO_ST_ARMED || ctx->state == Z502_GYRO_ST_RECORDING)) {
        dmb_ish();
        ctx->state = Z502_GYRO_ST_STOPPING;
    }
    return ret;
}

/* ---- 10 Hz CaptureService Periodic Tick ---- */

void z502_gyro_gcsv_tick(void) {
    if (!z502_gate_allows_features()) {
        return;
    }
    z502_gyro_ctx_t *ctx = gyro_get_ctx();
    if (!ctx) {
        if (load_mode() != Z502_GYRO_MODE_OFF) {
            (void)gyro_get_or_alloc_ctx();
        }
        return;
    }
    uint32_t st = ctx->state;
    if (st == Z502_GYRO_ST_IDLE) {
        return;
    }

    if (st == Z502_GYRO_ST_WAIT_MOV) {
        ctx->mov_wait_ticks++;
        /* Wait >= 300 ms for Nikon stock recorder to close & rename .~OV -> .MOV */
        if (ctx->mov_wait_ticks >= 3u) {
            int32_t mov_fd = GYRO_FILE_OPEN(ctx->mov_path, 2u /* O_RDWR */, 0u);
            if (mov_fd >= 0) {
                ctx->embed_ok = (uint8_t)z502_gyro_embed_mov(ctx, mov_fd);
                (void)GYRO_FILE_CLOSE(mov_fd);
                (void)GYRO_FILE_UNLINK(ctx->gyr_path);
                dmb_ish();
                ctx->state = Z502_GYRO_ST_IDLE;
                return;
            }
        }
        if (ctx->mov_wait_ticks >= 50u) { /* 5 s safety timeout */
            (void)GYRO_FILE_UNLINK(ctx->gyr_path);
            dmb_ish();
            ctx->state = Z502_GYRO_ST_IDLE;
        }
        return;
    }

    if (st == Z502_GYRO_ST_RECORDING || st == Z502_GYRO_ST_STOPPING) {
        if (mode_wants_gcsv(ctx->clip_mode) && ctx->gcsv_fd < 0) {
            int32_t fd = GYRO_FILE_CREAT(ctx->gcsv_path, 0x20u);
            if (fd >= 0) {
                ctx->gcsv_fd = fd;
                uint32_t pos = 0u;
                pos = append_bytes(ctx->io_buf, pos, k_gcsv_header_prefix,
                                   (uint32_t)(sizeof(k_gcsv_header_prefix) - 1u));
                ctx->io_buf[pos++] = (uint8_t)k_hex_digits[(ctx->intf_cfg0 >> 4) & 0xFu];
                ctx->io_buf[pos++] = (uint8_t)k_hex_digits[ctx->intf_cfg0 & 0xFu];
                pos = append_bytes(ctx->io_buf, pos, k_gcsv_header_cols,
                                   (uint32_t)(sizeof(k_gcsv_header_cols) - 1u));
                flush_fd_buf(ctx->gcsv_fd, ctx->io_buf, pos);
                ctx->header_written = 1u;
            }
        }
        if (mode_wants_embed(ctx->clip_mode) && ctx->gyr_fd < 0) {
            ctx->gyr_fd = GYRO_FILE_CREAT(ctx->gyr_path, 0x20u);
        }
    }

    drain_ring_to_sd(ctx);

    if (st == Z502_GYRO_ST_STOPPING) {
        if (ctx->imu_active == 0u || ++ctx->stop_wait_ticks >= 5u) {
            drain_ring_to_sd(ctx);
            cal_eval_window(ctx, 1); /* force finalize clip zero-drift bias */
            if (ctx->gcsv_fd >= 0) {
                flush_gcsv_deferred(ctx);
                (void)GYRO_FILE_CLOSE(ctx->gcsv_fd);
                ctx->gcsv_fd = -1;
            }
            if (ctx->gyr_fd >= 0) {
                (void)GYRO_FILE_CLOSE(ctx->gyr_fd);
                ctx->gyr_fd = -1;
            }
            if (mode_wants_embed(ctx->clip_mode) && ctx->gyr_samples > 0u) {
                ctx->mov_wait_ticks = 0u;
                dmb_ish();
                ctx->state = Z502_GYRO_ST_WAIT_MOV;
            } else {
                if (mode_wants_embed(ctx->clip_mode)) {
                    (void)GYRO_FILE_UNLINK(ctx->gyr_path);
                }
                dmb_ish();
                ctx->state = Z502_GYRO_ST_IDLE;
            }
        }
    }
}
