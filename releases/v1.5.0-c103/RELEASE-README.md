# Release `v1.5.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.5.0-c103` — Hidden `ICM-42605` 200 Hz Hardware Gyroscope + Gyroflow `.gcsv` Sidecar Export (`gyro_gcsv`)

1. **Onboard 6-Axis IMU Hardware Discovery & Wakeup (`ICM-42605` @ I2C `0x68`)**:
   - Reverse-engineered Z50II C1.03's onboard IMU driver (`0x40C8AD60..0x40C8E288`, `FW_IMU_IS_ICM_VA = 0x0A02F5FD74`) and confirmed Z50II ships with a full **InvenSense `ICM-42605` 6-axis IMU** whose gyroscope & 2048 B hardware FIFO are left powered off by stock firmware.
   - During video recording, `gyro_gcsv` wakes the `ICM-42605` gyroscope at **200 Hz (±500 deg/s, `65.5 LSB/(deg/s)`)** with 8-byte gyro-only hardware FIFO packets, drains FIFO in `<= 16 B` I2C chunks inside the ~20 Hz IMU poll task (`0x40C8E280 -> 0x40C8C450`) with automatic header desync recovery, and immediately restores stock low-power accel-only mode (`PWR_MGMT0 = 0x03`) when recording stops.
2. **Non-Destructive Gyroflow 1.3 `.gcsv` Sidecar Export**:
   - Latches movie clip paths via `FILE_OPEN` (`0x402E2CA8`) & `FILE_CREAT` (`0x402E2F58`) and movie stop via Track-1 `tkhd` writer (`0x40CF1060 -> 0x40CF14EC`).
   - Streams standard **Gyroflow 1.3 `.gcsv`** sidecar files (`DSC_xxxx.gcsv`) right beside the recorded `.MOV`/`.MP4` via the 10 Hz `CaptureService` thread (`FILE_CREAT 0x402E2F18` + `DCACHE_CLEAN` + `FILE_WRITE 0x402E2DCC`), **never modifying a single byte of the stock video file**.
   - Directly drag both `.MOV`/`.MP4` and `.gcsv` into **[Gyroflow](https://gyroflow.xyz/)** for post-stabilization on Z50II!
3. **Native Bilingual Menu + Menu Slot Pool Expansion (`9 -> 23` menus)**:
   - Added **`Gyroflow Data`** / **`Gyroflow 数据`** (`Off` / `On (.gcsv)`, `关闭` / `开启 (.gcsv)`) in **Video Recording Menu (`0x105 -> 0x114`)**, persisted in `Word2 (0x0F20)` bit `11`, 100% verified against Z50II's stock 1,206-glyph ZH_CN font (0 missing glyphs).
   - Expanded dynamic text slot pool from `270..297` to **`240..295`** (byte-verified unused by stock Z50II), increasing native menu capacity from 9 to **23 items** (`combo` now ships **10 native bilingual menus** with 13 slots still free!).

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `104,115 B` | `e60c91b2c08119b1dd93e75614bde5b9a26c55deecec2f659103b7cdf905b684` | **Full 6-in-1 + Clean ZH/EN Menus** (Shutter Sound Pro + C15/C30 RAW Pre-Release & Burst + Smooth Battery %/V HUD + Dynamic EXPEED 7 AI AF Models + Video Recording Orientation + **200 Hz Gyroflow `.gcsv` Logger**) |
| `Z50II-C103-gyro_gcsv.zplugin` | `16,985 B` | `afe93844019e863736c27642dc84a9f697ed69d14d991a7521239cd244849bbc` | **Standalone 200 Hz Hardware Gyroscope + Gyroflow `.gcsv` Sidecar Logger** |
| `Z50II-C103-ai_models.zplugin` | `24,924 B` | `65a6387fd065e38ebf079e8ac58b0603844af5b412cd149d423f1d90df962b4e` | **Standalone Dynamic EXPEED 7 AI AF Model Hot-Switch** |
| `Z50II-C103-video_orient.zplugin` | `13,927 B` | `6fb5cabe55b07b95697fa69433c12ec26d3ce3a23b774a3478ae85aff726ef3c` | **Standalone Video Recording Orientation** |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** if any plugin is currently installed — **never stack `.zplugin` packages**.
2. Flash only one `.zplugin` above via ZFlashKit and verify write + read-back passes 100%.
3. Power off, **unplug USB**, and power back on before testing.
4. Note: `gyro_gcsv` is Unicorn-verified (`hardware_verified: false`); initial Gyroflow axis orientation (`XYZ`) can be adjusted in Gyroflow if your rig requires axis remapping (e.g., `YxZ` / `xYZ`).
