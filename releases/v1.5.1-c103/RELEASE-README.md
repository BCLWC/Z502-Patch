# Release `v1.5.1-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's Fixed in `v1.5.1-c103` (On-Camera Hardware Feedback Hotfix for `gyro_gcsv`)

On-camera testing of `v1.5.0-c103` confirmed that `.GCSV` creation, Gyroflow 1.3 header export, movie-stop close, and untouched `.MOV` recording all worked cleanly, while the sample body was empty (0 rows). Root-cause analysis against `eg2295_0103d0.bi` identified and fixed two hardware issues:

1. **Moved `GYRO_IMU_POLL_SITE` from Boot-Only Init (`0x40C8E280`) to Live Periodic IMU Loop (`0x40C8B450 -> 0x40C8C450`)**:
   - `0x40C8E280` only executes once during IMU initialization (`0x40C8B0DC`), whereas `0x40C8B450` is the real ~20 Hz periodic IMU task loop (`OS_SLEEP_MS -> 0x40C8C450`).
2. **Dynamic `INTF_CONFIG0 (0x4C)` Endianness & Record-Count Detection + 50 ms Warmup Skip**:
   - Disassembly of Z50II's stock accel reader (`0x40C8C558`) revealed that Z50II configures `ICM-42605` in **Little-Endian** mode (`INTF_CONFIG0` bit 4/5 = 0).
   - `icm_start_gyro_fifo()` now reads `INTF_CONFIG0 (0x4C)` live from the chip, automatically decodes `FIFO_COUNT` and `(gx, gy, gz)` in the chip's active endianness/record-count mode (and records `intf=0xXX` in the `.gcsv` `note,` line), and skips the first 10 samples (50 ms) after gyro power-on to eliminate the ICM-42605 startup transient.

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `104,484 B` | `4e10e3ca7cb4a678747bcc3cda3cd366ab2b02309456b47d466e8fb6e9496ed9` | **Full 6-in-1 + Clean ZH/EN Menus** (Shutter Sound Pro + C15/C30 RAW Pre-Release & Burst + Smooth Battery %/V HUD + Dynamic EXPEED 7 AI AF Models + Video Recording Orientation + **Fixed 200 Hz Gyroflow `.gcsv` Logger**) |
| `Z50II-C103-gyro_gcsv.zplugin` | `17,362 B` | `b443be3df71db1d673a87ad57ba6bc40fa38b4b301a19685f1eba3812aa77195` | **Standalone Fixed 200 Hz Hardware Gyroscope + Gyroflow `.gcsv` Sidecar Logger** |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.5.1-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, and power back on before recording a test clip.
