# Release `v1.9.4-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's Changed in `v1.9.4-c103` — Clean & Fast 7-in-1 (Experimental `face_priority` Removed from `combo`)

1. **Removed Experimental `face_priority` from `combo`**:
   - Based on real-camera testing on Z50II C1.03, VIP face registration (`face_priority`) is still too rough for daily shooting and has been moved out of the default `combo` preset while we research higher-resolution CV frame sources (`[cv_in + 0xA0]` etc.).
   - All `face_priority` source code and unit tests remain intact in the repository under the standalone experimental `face_priority` preset for future iteration.
2. **100% Native Arrow-Key Face Switching Preserved**:
   - Without `face_priority`'s `SubjectSelectService` hooks, Nikon's native multi-face detection and **Left/Right arrow-key face switching** run at full stock responsiveness with zero interference or jitter.
3. **Lightweight, Instant-Boot 7-in-1**:
   - Retains the `v1.9.3-c103` startup optimization (eliminating the 6.68 MB bit-by-bit boot CRC32 scan in `ai_models.c`).
   - Slimmer pure-RO payload: **`111,464 B / 256 KiB`** (`118,167 B` `.zplugin`, **11 bilingual native menus**, **25 hooks**, 0 missing ZH_CN glyphs).
   - Includes all 7 daily-driver modules:
     1. Custom Electronic Shutter Sound Pro (`shutter_sound`)
     2. C15 / C30 14-bit RAW Pre-Release Capture + Extended Burst (`raw_precapture`)
     3. Smooth Battery Percentage & Voltage HUD (`battery_pct`)
     4. EXPEED 7 AI Subject-Detection Model Hot-Switch (`ai_models`)
     5. Vertical / Rotated Video Recording Orientation (`video_orient`)
     6. 200 Hz Hardware Gyroscope + Auto Zero-Drift + `.MOV` Protobuf Embed / `.gcsv` (`gyro_gcsv`)
     7. Custom H.265 / H.264 Video Bitrate Control (`video_bitrate`)

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `118,167 B` | `4d4b020cc57303bb0d22b2c0b05ba758ba17fac45a807d823b14798598da22ed` | **Clean 7-in-1 + Instant Boot + Native Arrow-Key Face Switch** (11 bilingual menus, 25 hooks) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.9.4-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, then power back on before testing.
