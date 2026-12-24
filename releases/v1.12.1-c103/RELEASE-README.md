# Release `v1.12.1-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's Changed in `v1.12.1-c103` — Clean 9-in-1 (Experimental `photo_crop` Removed from `combo`)

1. **Removed Experimental `photo_crop` from `combo`**:
   - Based on on-camera testing, `photo_crop` (`Photo Image Area+`) has been removed from the default `combo` preset (source code preserved in the repository under the standalone experimental `photo_crop` preset for future iteration).
   - Stock still-photo `3:2` / `1:1` / `16:9` shooting and Photo Live View remain 100% untouched and unencumbered.
2. **Clean 9-in-1 Daily Driver (13 Bilingual Menus, 27 Hooks, 0 Missing ZH_CN Glyphs)**:
   - Custom Electronic Shutter Sound Pro (with 1 s deferred boot SD scan)
   - C15 / C30 14-bit RAW Pre-Release Capture + Extended Burst (`Stock / 2x / Max`)
   - Smooth Battery Percentage & Voltage HUD
   - Live Lens Focal Length & Focus Distance HUD
   - True Video Aspect Crop (`9:16` / `2.39:1` / `2.35:1` / `1:1` / `4:5` Black Mask + H.264 SPS Crop + `tkhd`)
   - On-Camera Real Shutter Count (`Setup -> Firmware version 0x2EB`)
   - EXPEED 7 AI Subject-Detection Model Hot-Switch
   - Vertical / Rotated Video Recording Orientation
   - 200 Hz Hardware Gyroflow (`.MOV` embed / `.gcsv`)
   - Custom H.265 / H.264 Video Bitrate Control (`0.5x–2.0x`)

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `127,030 B` | `774e590bd53f03e60c07903a7c4fd80cdf31ccd3e1ce49c8a3fbf72a43e65b3e` | **Clean 9-in-1 (13 bilingual menus, 27 hooks, 0 missing ZH_CN glyphs)** |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.12.1-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, then power back on before testing.
