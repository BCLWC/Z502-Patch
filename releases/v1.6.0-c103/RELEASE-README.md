# Release `v1.6.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.6.0-c103` — Complete Gyroflow Suite: Auto Zero-Drift + Non-Destructive `.MOV`/`.MP4` Protobuf Track Embedding

Building on our **hardware-verified Z50II C1.03 200.67 Hz `ICM-42605` gyroscope capture** (`DSC_4601.GCSV`: 1,184 samples, 0 drops, 0 gaps > 9.2 ms, `INTF_CONFIG0 = 0x22`), `v1.6.0-c103` upgrades `gyro_gcsv` into a full end-to-end Gyroflow solution:

1. **Non-Destructive Gyroflow Protobuf Track Embedding (`内嵌视频 (.MOV)` / `Embed (.MOV)`)**:
   - After recording stops and Nikon finishes renaming `.~OV -> .MOV` (or `.~P4 -> .MP4`), `gyro_embed.c` reads only the first 4 KiB to parse `mvhd` + `trak(vide)` (`width`, `height`, `fps`, `frame count`), seeks to exact 64-bit EOF via `FILE_SEEK64 (0x402E2EA8)`, and appends:
     - a 64-bit `mdat` box of fixed 640-byte `GyroflowProtobuf` v1 samples (pure-integer IEEE-754 encoder, zero FP/NEON regs, Z50II `5568x3712` / `4220 nm` / `1.53x` crop / 4K `21 ms` & 1080p `9 ms` readout metadata), followed by
     - a second top-level `moov` containing a single 382-byte `meta`/`gpmd` `"GyroflowTelemetry"` `trak` with `co64`.
   - **0 bytes modified in the stock video**: stock Nikon in-camera playback stops after the first `moov + mdat` and plays normally, while **Gyroflow 1.7.1+** auto-detects the embedded `GyroflowProtobuf` track when you drag `DSC_xxxx.MOV` straight into Gyroflow (no sidecar file needed!).
   - Automatically deletes the temporary `.gyr` stream (`FILE_UNLINK 0x402E2FBC`) once embedding finishes.
2. **In-Camera Automatic Zero-Drift Bias Calibration**:
   - Evaluates 0.5-second (100-sample) windows on each clip with pan-rejection against trusted session bias memory, automatically subtracting MEMS gyro bias across **both** embedded `.MOV` tracks and `.gcsv` sidecar files (defers the first 0.5 s of `.gcsv` so even clip #1 gets bias-corrected from `t = 0`).
3. **4-Mode Native Bilingual Menu (`Word2 0x0F20` bits `11..12`, 0 missing ZH_CN glyphs)**:
   - Video Recording Menu (`0x105`) -> **`Gyroflow 数据`** / **`Gyroflow Data`**:
     - **`关闭`** (`Off`)
     - **`内嵌视频 (.MOV)`** (`Embed (.MOV)`)
     - **`独立文件 (.gcsv)`** (`Sidecar (.gcsv)`)
     - **`双份记录`** (`Both (.MOV+.gcsv)`)

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `114,396 B` | `e4d6f565b2a2158f66b5aa21ffc02585cedccc06b157f547d904c3a080afd990` | **Full 6-in-1 + Clean ZH/EN Menus** (Shutter Sound Pro + C15/C30 RAW Pre-Release & Burst + Smooth Battery %/V HUD + Dynamic EXPEED 7 AI AF Models + Video Recording Orientation + **Gyroflow 200 Hz Auto Zero-Drift + `.MOV` Protobuf Embed / `.gcsv`**) |
| `Z50II-C103-gyro_gcsv.zplugin` | `27,602 B` | `6640238f7545915892e81ec3a9585825a11a73502ffa97b42677f0a50423e594` | **Standalone Gyroflow 200 Hz Auto Zero-Drift + `.MOV` Protobuf Embed / `.gcsv`** |

## Flashing & Testing Tips

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.6.0-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, and power back on.
3. Recommended first test: pick **`双份记录`** (`Both (.MOV+.gcsv)`) in **视频录制菜单 -> `Gyroflow 数据`**, hold camera still for 1 second at start of clip then move/pan for 5 seconds, stop recording, wait ~1 second for SD activity LED to finish, verify in-camera playback works, then drag just `DSC_xxxx.MOV` directly into **Gyroflow 1.7.1+**!
