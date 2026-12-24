/* z502-patch — Hidden ICM-42605 200 Hz Gyroscope + Gyroflow .gcsv Sidecar Logger. */
#ifndef Z502_GYRO_GCSV_H
#define Z502_GYRO_GCSV_H

#include <stdint.h>
#include "fw_api.h"

#define Z502_GYRO_ANCHOR_MAGIC    0x4759524Fu /* "GYRO" */

#define Z502_GYRO_ST_IDLE         0u
#define Z502_GYRO_ST_ARMED        1u
#define Z502_GYRO_ST_RECORDING    2u
#define Z502_GYRO_ST_STOPPING     3u

#define Z502_GYRO_RING_CAP        1024u       /* 5.12 s buffer at 200 Hz */
#define Z502_GYRO_RING_MASK       (Z502_GYRO_RING_CAP - 1u)
#define Z502_GYRO_IO_BUF_SIZE     4096u
#define Z502_GYRO_PATH_MAX        128u
#define Z502_GYRO_MAX_PKTS_POLL   64u         /* cap per ~50 ms IMU poll */

/* ICM-42605 I2C address & Bank-0 registers (byte-verified against Z50II C1.03 & Z30) */
#define Z502_ICM_I2C_ADDR         0x68u
#define Z502_ICM_REG_FIFO_CONFIG  0x16u       /* 0x40 = Stream-to-FIFO; 0x00 = Bypass */
#define Z502_ICM_REG_FIFO_COUNTH  0x2Eu       /* 2B BE byte count */
#define Z502_ICM_REG_FIFO_DATA    0x30u       /* 8B gyro-only packets */
#define Z502_ICM_REG_SIG_RESET    0x4Bu       /* 0x02 = FIFO_FLUSH */
#define Z502_ICM_REG_INTF_CFG0    0x4Cu       /* bit6=REC, bit5=COUNT_BE, bit4=DATA_BE */
#define Z502_ICM_REG_PWR_MGMT0    0x4Eu       /* 0x0F = Gyro LN + Accel LN; 0x03 = Stock Accel-only */
#define Z502_ICM_REG_GYRO_CFG0    0x4Fu       /* 0x47 = +/-500 dps @ 200 Hz (65.5 LSB/dps) */
#define Z502_ICM_REG_FIFO_CFG1    0x5Fu       /* 0x02 = FIFO_GYRO_EN (8B packets) */
#define Z502_ICM_REG_BANK_SEL     0x76u       /* 0x00 = Bank 0 */
#define Z502_GYRO_WARMUP_SKIP     10u         /* skip first 50 ms startup transient @ 200 Hz */

typedef struct {
    uint64_t t_ticks;
    int16_t  gx;
    int16_t  gy;
    int16_t  gz;
    uint16_t pad;
} z502_gyro_sample_t;

typedef struct {
    volatile uint32_t state;
    volatile uint32_t imu_active;
    volatile uint32_t head;
    volatile uint32_t tail;
    int32_t           fd;
    uint32_t          header_written;
    uint32_t          samples_written;
    uint32_t          dropped;
    uint32_t          desyncs;
    uint32_t          stop_wait_ticks;
    uint32_t          warmup_rem;
    uint8_t           intf_cfg0;
    uint8_t           pad8[3];
    uint64_t          t0_ticks;
    uint64_t          freq_hz;
    char              path[Z502_GYRO_PATH_MAX];
    z502_gyro_sample_t ring[Z502_GYRO_RING_CAP];
    uint8_t           io_buf[Z502_GYRO_IO_BUF_SIZE];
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

#endif /* Z502_GYRO_GCSV_H */
