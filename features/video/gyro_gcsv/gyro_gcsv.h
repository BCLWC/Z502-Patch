/* z502-patch — Hidden ICM-42605 200 Hz Gyroscope + Auto Zero-Drift +
 * Non-Destructive Gyroflow Protobuf (.MOV/.MP4) & .gcsv Sidecar Exporter. */
#ifndef Z502_GYRO_GCSV_H
#define Z502_GYRO_GCSV_H

#include <stdint.h>
#include "fw_api.h"

#define Z502_GYRO_ANCHOR_MAGIC    0x4759524Fu /* "GYRO" */

/* Persisted user modes (Word2 bits 11..12) */
#define Z502_GYRO_MODE_OFF        0u
#define Z502_GYRO_MODE_EMBED      1u          /* Non-destructive GyroflowProtobuf track in .MOV/.MP4 */
#define Z502_GYRO_MODE_GCSV       2u          /* Gyroflow 1.3 .gcsv sidecar file */
#define Z502_GYRO_MODE_BOTH       3u          /* Both embedded .MOV track and .gcsv sidecar */
#define Z502_GYRO_MODE_COUNT      4u

/* Recording state machine */
#define Z502_GYRO_ST_IDLE         0u
#define Z502_GYRO_ST_ARMED        1u
#define Z502_GYRO_ST_RECORDING    2u
#define Z502_GYRO_ST_STOPPING     3u
#define Z502_GYRO_ST_WAIT_MOV     4u          /* waiting for stock rename .~OV -> .MOV */

#define Z502_GYRO_RING_CAP        1024u       /* 5.12 s buffer at 200 Hz */
#define Z502_GYRO_RING_MASK       (Z502_GYRO_RING_CAP - 1u)
#define Z502_GYRO_IO_BUF_SIZE     4096u       /* 64B-aligned DMA read/write buffer */
#define Z502_GYRO_PATH_MAX        128u
#define Z502_GYRO_MAX_PKTS_POLL   64u         /* cap per ~50 ms IMU poll */

/* ICM-42605 I2C address & Bank-0 registers (hardware-verified on Z50II C1.03) */
#define Z502_ICM_I2C_ADDR         0x68u
#define Z502_ICM_REG_FIFO_CONFIG  0x16u       /* 0x40 = Stream-to-FIFO; 0x00 = Bypass */
#define Z502_ICM_REG_FIFO_COUNTH  0x2Eu       /* 2B count (endianness per INTF_CONFIG0 bit 5) */
#define Z502_ICM_REG_FIFO_DATA    0x30u       /* 8B gyro-only packets */
#define Z502_ICM_REG_SIG_RESET    0x4Bu       /* 0x02 = FIFO_FLUSH */
#define Z502_ICM_REG_INTF_CFG0    0x4Cu       /* Z50II stock = 0x22 (BE count, LE sensor data) */
#define Z502_ICM_REG_PWR_MGMT0    0x4Eu       /* 0x0F = Gyro LN + Accel LN; 0x03 = Stock Accel-only */
#define Z502_ICM_REG_GYRO_CFG0    0x4Fu       /* 0x47 = +/-500 dps @ 200 Hz (65.5 LSB/dps) */
#define Z502_ICM_REG_FIFO_CFG1    0x5Fu       /* 0x02 = FIFO_GYRO_EN (8B packets) */
#define Z502_ICM_REG_BANK_SEL     0x76u       /* 0x00 = Bank 0 */
#define Z502_GYRO_WARMUP_SKIP     10u         /* skip first 50 ms startup transient @ 200 Hz */

/* Auto zero-drift calibration constants (0.5 s = 100 samples @ 200 Hz) */
#define Z502_GYRO_CAL_WIN_N       100u        /* 0.5 s window */
#define Z502_GYRO_CAL_MAX_WINS    4u          /* inspect up to first 2.0 s of clip */
#define Z502_GYRO_GCSV_DEFER_MAX  (Z502_GYRO_CAL_WIN_N * Z502_GYRO_CAL_MAX_WINS) /* 2.0 s full-cal defer */
#define Z502_GYRO_STILL_VAR_LSB2  17161LL     /* (2.0 dps * 65.5 LSB/dps)^2 */
#define Z502_GYRO_QUIET_VAR_LSB2  68644LL     /* (4.0 dps * 65.5 LSB/dps)^2 fallback cap */
#define Z502_GYRO_AGREE_MDPS      3000        /* 3.0 dps pan-rejection band vs session bias */

/* Protobuf embed constants (Z50II APS-C 20.9 MP sensor: 5568 x 3712, 4.22 um pitch) */
#define Z502_PROTO_SLOT_BYTES     640u        /* fixed gpmd sample size (fits Header + 10+ IMU samples) */
#define Z502_Z50II_PITCH_NM       4220u
#define Z502_Z50II_SENSOR_W       5568u
#define Z502_Z50II_SENSOR_H       3712u
#define Z502_Z50II_CROP_Y         290u        /* 16:9 crop top = (3712 - 3132) / 2 */
#define Z502_Z50II_CROP_W         5568u
#define Z502_Z50II_CROP_H         3132u
#define Z502_Z50II_READOUT_4K_US  21000u
#define Z502_Z50II_READOUT_HD_US  9000u

typedef struct {
    uint64_t t_ticks;
    int16_t  gx;
    int16_t  gy;
    int16_t  gz;
    uint16_t pad;
} z502_gyro_sample_t;

/* Compact 16-byte record streamed to temporary .GYR file for post-stop MOV embedding */
typedef struct {
    uint64_t dt_us;
    int16_t  gx;
    int16_t  gy;
    int16_t  gz;
    uint16_t pad;
} z502_gyr_rec_t;

typedef struct {
    volatile uint32_t state;
    volatile uint32_t imu_active;
    volatile uint32_t head;
    volatile uint32_t tail;
    uint32_t          clip_mode;       /* latched Z502_GYRO_MODE_* for current clip */
    int32_t           gcsv_fd;
    int32_t           gyr_fd;
    uint32_t          header_written;
    uint32_t          samples_written;
    uint32_t          gyr_samples;
    uint32_t          dropped;
    uint32_t          desyncs;
    uint32_t          stop_wait_ticks;
    uint32_t          mov_wait_ticks;
    uint32_t          warmup_rem;
    uint8_t           intf_cfg0;
    uint8_t           embed_ok;
    uint8_t           pad8[2];
    uint64_t          t0_ticks;
    uint64_t          last_ticks;
    uint64_t          freq_hz;

    /* Auto zero-drift calibration state (current clip + trusted session memory) */
    int32_t           session_bias_mdps[3];
    uint32_t          session_bias_valid;
    int32_t           clip_bias_mdps[3];
    int32_t           clip_bias_lsb[3];
    uint32_t          clip_bias_locked;
    int64_t           cal_sum[3];
    int64_t           cal_sq[3];
    uint32_t          cal_n;
    uint32_t          cal_wins;
    int32_t           cal_best_mdps[3];
    int64_t           cal_best_var;
    uint32_t          cal_have_best;

    /* Deferred 2.0 s initial buffer so .gcsv waits for finalized zero-drift bias */
    uint32_t          gcsv_defer_n;
    uint32_t          gcsv_defer_done;
    z502_gyr_rec_t    gcsv_defer[Z502_GYRO_GCSV_DEFER_MAX];

    char              gcsv_path[Z502_GYRO_PATH_MAX];
    char              gyr_path[Z502_GYRO_PATH_MAX];
    char              mov_path[Z502_GYRO_PATH_MAX];

    z502_gyro_sample_t ring[Z502_GYRO_RING_CAP];

    /* 64-byte aligned DMA buffers (ctx itself is 64B-aligned) */
    uint8_t           io_buf[Z502_GYRO_IO_BUF_SIZE] __attribute__((aligned(64)));
    uint8_t           rd_buf[Z502_GYRO_IO_BUF_SIZE] __attribute__((aligned(64)));
} z502_gyro_ctx_t;

typedef struct {
    uint32_t         magic;
    uint32_t         pad;
    z502_gyro_ctx_t *ctx;
} z502_gyro_anchor_t;

/* Menu callbacks (Video Recording Menu 0x105 -> 0x114) */
uint32_t z502_gyro_gcsv_menu_get(void);
void     z502_gyro_gcsv_menu_pick(uint32_t idx);

/* 10 Hz CaptureService periodic tick */
void     z502_gyro_gcsv_tick(void);

/* Direct-BL hook wrappers */
uint64_t z502_gyro_imu_poll_wrap(void);
int32_t  z502_gyro_file_open_wrap(void *req);
uint64_t z502_gyro_movie_stop_wrap(void *arg);

/* Non-destructive GyroflowProtobuf tail embedder (gyro_embed.c) */
int      z502_gyro_embed_mov(z502_gyro_ctx_t *ctx, int32_t mov_fd);

#endif /* Z502_GYRO_GCSV_H */
