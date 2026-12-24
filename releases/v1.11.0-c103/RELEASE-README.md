# Release `v1.11.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.11.0-c103` — True Video Aspect Crop + Solid Black Masking

Upgrades `v1.10.0-c103`'s viewfinder lines into **true Video Aspect Crop (`Video Aspect Crop` / `视频画幅裁切`)**:

1. **True Solid Black Letterbox / Pillarbox Viewfinder Masking (`frame_guides.c`)**:
   - Draws solid black mask bars (`color=0x00`) + crisp 1 px white inner borders (`color=0x3A`) on LCD & EVF (`0x4042B088` + `0x403FF198`) for `9:16 Vertical`, `2.39:1 Cinema`, `2.35:1 Scope`, `1:1 Square`, and `4:5 Portrait` — giving a genuine cropped viewfinder look while automatically skipping Info display screens.
2. **True Cropped Video Output (Zero Sensor/ISP/DMA Risk)**:
   - **H.264/AVC Hardware Bitstream Crop** (`video_bitrate.c` -> `CheckEncOpenParam 0x40C414B8`): writes verified Wave5 `frameCropFlag=1` (`pop+0xB8`) and even-pixel `frameCropLeft/Right/Top/Bottom` (`pop+0xBC..0xC8`), so the hardware encoder emits a standards-compliant cropped H.264 SPS (`3840×1604` for 2.39:1, `3840×1632` for 2.35:1, `1216×2160` for 9:16, `2160×2160` for 1:1, `1728×2160` for 4:5), with automatic fail-safe rollback.
   - **Universal MP4/MOV `tkhd` Display Size** (`video_orient.c` -> `0x40CF1E7C`): updates Track-1 `tkhd` display width/height (`x19+0x518/+0x51C`) for **both H.265 (10-bit N-Log/HLG/SDR & 8-bit) and H.264** recordings.
3. **Research Notes Added (`docs/reference/image-area-and-opengate.md`)**:
   - Documents verified C1.03 still-photo ISP crop anchors (`0x41036740`, `0x429E4118`) for upcoming custom photo image areas (XPan 65:24 / 2.39:1) and 3:2 Open Gate feasibility.

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `126,982 B` | `96d6fe2d450d2e6f6b26ac8268bc90d1a1ce18db0ac654a8fb1b654535e017e6` | **Full 9-in-1 + True Video Aspect Crop (Black Mask + H.264 SPS Crop + `tkhd`)** (13 bilingual menus, 27 hooks, 0 missing ZH_CN glyphs) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.11.0-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, then power back on before testing.
