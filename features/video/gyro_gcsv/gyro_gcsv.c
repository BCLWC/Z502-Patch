/* z502-patch — Hidden InvenSense ICM-42605 200 Hz Gyroscope + Gyroflow .gcsv Sidecar.
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 * Byte-verified against Nikon Z50II C1.03 (eg2295_0103d0.bi):
 *   - Onboard IMU: InvenSense ICM-42605 at I2C 0x68 (FW_IMU_IS_ICM_VA == 1).
 *     Stock firmware leaves gyroscope & FIFO powered off (accel-only).
 *   - Hook 1 (0x402E2CA8 & 0x402E2F58 -> 0x402E2AA0): latches movie path on
 *     .~OV / .~P4 / .MOV / .MP4 write-open and arms recording (.gcsv sidecar).
 *   - Hook 2 (0x40C8E280 -> 0x40C8C450): runs in stock ~20 Hz IMU poll task.
 *     Wakes ICM-42605 200 Hz gyro-only FIFO (+/-500 dps), drains in <=16 B I2C
 *     chunks into SPSC heap ring, and restores stock accel-only mode on stop.
 *   - Hook 3 (0x40CF1060 -> 0x40CF14EC): Track-1 tkhd writer fires once on
 *     movie stop and signals STOPPING.
 *   - 10 Hz CaptureService tick (z502_gyro_gcsv_tick): creates .gcsv via stock
 *     FILE_CREAT (0x402E2F18, attr 0x20), flushes Gyroflow 1.3 CSV via
 *     DCACHE_CLEAN + FILE_WRITE (0x402E2DCC), and closes cleanly on stop.
 *   - Never modifies a single byte of the stock .MOV / .MP4 video file.
 */
#include <stddef.h>
#include "gyro_gcsv.h"
#include "z502_gate.h"
#include "z502_persist.h"

typedef void    *(*gyro_heap_alloc_fn)(uint32_t bytes, uint32_t pool);
typedef void     (*gyro_dcache_clean_fn)(const void *va, uint64_t len);
typedef int32_t  (*gyro_file_dispatch_fn)(void *req);
typedef int32_t  (*gyro_file_creat_fn)(const char *path, uint32_t attr);
typedef int32_t  (*gyro_file_write_fn)(int32_t fd, const void *src, uint32_t bytes, uint32_t *actual);
typedef int32_t  (*gyro_file_close_fn)(int32_t fd);
typedef int32_t  (*gyro_i2c_lock_fn)(uint32_t handle);
typedef int32_t  (*gyro_i2c_xfer_fn)(uint32_t handle, void *req32);
typedef int32_t  (*gyro_i2c_unlock_fn)(uint32_t handle);
typedef int32_t  (*gyro_imu_write_reg_fn)(uint8_t reg, const uint8_t *data, uint32_t len);
typedef uint64_t (*gyro_imu_stock_read_fn)(void);
typedef uint64_t (*gyro_tkhd_writer_fn)(void *arg);

#define GYRO_HEAP_ALLOC      ((gyro_heap_alloc_fn)(uintptr_t)FW_FN_HEAP_ALLOC)
#define GYRO_DCACHE_CLEAN    ((gyro_dcache_clean_fn)(uintptr_t)FW_FN_DCACHE_CLEAN)
#define GYRO_FILE_DISPATCH   ((gyro_file_dispatch_fn)(uintptr_t)FW_FN_FILE_DISPATCH)
#define GYRO_FILE_CREAT      ((gyro_file_creat_fn)(uintptr_t)FW_FN_FILE_CREAT)
#define GYRO_FILE_WRITE      ((gyro_file_write_fn)(uintptr_t)FW_FN_FILE_WRITE)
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

static inline uint32_t load_enabled(void) {
    return z502_persist_get_field_w2(
        Z502_PERSIST_W2_GYRO_GCSV_SHIFT, Z502_PERSIST_W2_GYRO_GCSV_MASK, 0u) ? 1u : 0u;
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
    ctx->fd = -1;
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

/* Match Nikon movie clip paths: .~OV, .~P4, .MOV, .MP4 (case-insensitive) */
static int is_movie_path(const char *path, uint32_t *out_len) {
    uint32_t len = cstr_len(path, Z502_GYRO_PATH_MAX - 8u);
    if (len < 6u || path[len] != '\0') {
        return 0;
    }
    if (path[len - 4u] != '.') {
        return 0;
    }
    char c1 = to_upper(path[len - 3u]);
    char c2 = to_upper(path[len - 2u]);
    char c3 = to_upper(path[len - 1u]);
    if ((c1 == '~' && c2 == 'O' && c3 == 'V') ||
        (c1 == '~' && c2 == 'P' && c3 == '4') ||
        (c1 == 'M' && c2 == 'O' && c3 == 'V') ||
        (c1 == 'M' && c2 == 'P' && c3 == '4')) {
        *out_len = len;
        return 1;
    }
    return 0;
}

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
    uint8_t intf0 = 0x00u;
    if (icm_read_reg(Z502_ICM_REG_INTF_CFG0, &intf0, 1u)) {
        ctx->intf_cfg0 = intf0;
    } else {
        ctx->intf_cfg0 = 0x00u; /* Z50II stock default: Little-Endian */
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
    (void)icm_write_u8(Z502_ICM_REG_FIFO_CONFIG, 0x00u); /* Bypass */
    (void)icm_write_u8(Z502_ICM_REG_FIFO_CFG1, 0x00u);   /* Disable FIFO gyro */
    (void)icm_write_u8(Z502_ICM_REG_PWR_MGMT0, 0x03u);   /* Stock Accel LN, Gyro OFF */
    (void)icm_write_u8(Z502_ICM_REG_SIG_RESET, 0x02u);   /* FIFO_FLUSH */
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
            uint64_t ts = (now > (uint64_t)rem * step) ? (now - (uint64_t)rem * step) : now;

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

/* ---- Text formatting helpers (freestanding, zero libc) ---- */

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

static void flush_io_buf(z502_gyro_ctx_t *ctx, uint32_t len) {
    if (ctx->fd < 0 || len == 0u) {
        return;
    }
    uint32_t actual = 0u;
    GYRO_DCACHE_CLEAN(ctx->io_buf, (uint64_t)len);
    (void)GYRO_FILE_WRITE(ctx->fd, ctx->io_buf, len, &actual);
}

static void drain_ring_to_sd(z502_gyro_ctx_t *ctx) {
    if (ctx->fd < 0) {
        return;
    }
    uint32_t pos = 0u;
    uint64_t freq = (ctx->freq_hz != 0ull) ? ctx->freq_hz : 24000000ull;

    while (ctx->tail != ctx->head) {
        dmb_ish();
        z502_gyro_sample_t s = ctx->ring[ctx->tail & Z502_GYRO_RING_MASK];
        ctx->tail++;

        if (ctx->t0_ticks == 0ull) {
            ctx->t0_ticks = s.t_ticks;
        }
        uint64_t dt_ticks = (s.t_ticks >= ctx->t0_ticks) ? (s.t_ticks - ctx->t0_ticks) : 0ull;
        uint64_t dt_us = (dt_ticks / freq) * 1000000ull + ((dt_ticks % freq) * 1000000ull) / freq;

        pos = append_u64(ctx->io_buf, pos, dt_us);
        ctx->io_buf[pos++] = ',';
        pos = append_i32(ctx->io_buf, pos, (int32_t)s.gx);
        ctx->io_buf[pos++] = ',';
        pos = append_i32(ctx->io_buf, pos, (int32_t)s.gy);
        ctx->io_buf[pos++] = ',';
        pos = append_i32(ctx->io_buf, pos, (int32_t)s.gz);
        ctx->io_buf[pos++] = '\n';
        ctx->samples_written++;

        if (pos >= (Z502_GYRO_IO_BUF_SIZE - 64u)) {
            flush_io_buf(ctx, pos);
            pos = 0u;
        }
    }
    if (pos > 0u) {
        flush_io_buf(ctx, pos);
    }
}

/* ---- Native Menu Callbacks ---- */

uint32_t z502_gyro_gcsv_menu_get(void) {
    return load_enabled();
}

void z502_gyro_gcsv_menu_pick(uint32_t idx) {
    uint32_t en = (idx != 0u) ? 1u : 0u;
    z502_persist_set_field_w2(
        Z502_PERSIST_W2_GYRO_GCSV_SHIFT, Z502_PERSIST_W2_GYRO_GCSV_MASK, en);
}

/* ---- Direct-BL Hook Wrappers ---- */

int32_t z502_gyro_file_open_wrap(void *req) {
    int32_t fd = GYRO_FILE_DISPATCH(req);
    if (fd < 0 || !z502_gate_allows_features() || !load_enabled()) {
        return fd;
    }
    const uint8_t *r = (const uint8_t *)req;
    uint32_t cmd = *(const uint32_t *)(r + 0x10Cu);
    uint32_t flags = *(const uint32_t *)(r + 0x28u);
    const char *path = *(const char *const *)(r + 0x20u);

    if (!((cmd == 4u && flags != 0u) || cmd == 12u) || path == NULL) {
        return fd;
    }
    uint32_t len = 0u;
    if (!is_movie_path(path, &len)) {
        return fd;
    }
    z502_gyro_ctx_t *ctx = gyro_get_or_alloc_ctx();
    if (!ctx || ctx->state != Z502_GYRO_ST_IDLE) {
        return fd;
    }

    uint32_t base_len = len - 4u;
    for (uint32_t i = 0u; i < base_len; i++) {
        ctx->path[i] = path[i];
    }
    ctx->path[base_len + 0u] = '.';
    ctx->path[base_len + 1u] = 'g';
    ctx->path[base_len + 2u] = 'c';
    ctx->path[base_len + 3u] = 's';
    ctx->path[base_len + 4u] = 'v';
    ctx->path[base_len + 5u] = '\0';

    ctx->head = 0u;
    ctx->tail = 0u;
    ctx->fd = -1;
    ctx->header_written = 0u;
    ctx->samples_written = 0u;
    ctx->dropped = 0u;
    ctx->desyncs = 0u;
    ctx->stop_wait_ticks = 0u;
    ctx->t0_ticks = 0ull;
    ctx->freq_hz = read_cntfrq();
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
    if (st == Z502_GYRO_ST_IDLE) {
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
        if (load_enabled()) {
            (void)gyro_get_or_alloc_ctx();
        }
        return;
    }
    uint32_t st = ctx->state;
    if (st == Z502_GYRO_ST_IDLE) {
        return;
    }

    if (ctx->fd < 0 && (st == Z502_GYRO_ST_RECORDING || st == Z502_GYRO_ST_STOPPING)) {
        int32_t fd = GYRO_FILE_CREAT(ctx->path, 0x20u);
        if (fd >= 0) {
            ctx->fd = fd;
            uint32_t pos = 0u;
            pos = append_bytes(ctx->io_buf, pos, k_gcsv_header_prefix,
                               (uint32_t)(sizeof(k_gcsv_header_prefix) - 1u));
            ctx->io_buf[pos++] = (uint8_t)k_hex_digits[(ctx->intf_cfg0 >> 4) & 0xFu];
            ctx->io_buf[pos++] = (uint8_t)k_hex_digits[ctx->intf_cfg0 & 0xFu];
            pos = append_bytes(ctx->io_buf, pos, k_gcsv_header_cols,
                               (uint32_t)(sizeof(k_gcsv_header_cols) - 1u));
            flush_io_buf(ctx, pos);
            ctx->header_written = 1u;
        }
    }

    drain_ring_to_sd(ctx);

    if (st == Z502_GYRO_ST_STOPPING) {
        if (ctx->imu_active == 0u || ++ctx->stop_wait_ticks >= 5u) {
            drain_ring_to_sd(ctx);
            if (ctx->fd >= 0) {
                (void)GYRO_FILE_CLOSE(ctx->fd);
                ctx->fd = -1;
            }
            dmb_ish();
            ctx->state = Z502_GYRO_ST_IDLE;
        }
    }
}
