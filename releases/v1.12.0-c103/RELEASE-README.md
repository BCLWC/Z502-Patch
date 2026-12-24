# Release `v1.12.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.12.0-c103` — 10-in-1 with Still-Photo Custom True Image Area (XPan 65:24 / 2.39:1 / 4:5)

1. **Still-Photo Custom True Image Area (`photo_crop`)**:
   - New bilingual menu **`Photo Image Area+` / `拍照画幅扩展`** in `Photo Shooting Menu (0x01A -> 0x0BC)` right below `Pre-Release Burst`:
     - `Off (Stock)` / `关闭 (默认)` — stock `3:2` / `1:1` / `16:9` untouched
     - `XPan 65:24 (16:9)` — hijacks Still `16:9` (`5568×3128`) into genuine **`5568×2048`** (`crop_y = 840`) Hasselblad XPan 65:24 panoramic output!
     - `2.39:1 Cinema (16:9)` / `2.39:1 电影 (16:9)` — hijacks Still `16:9` into genuine **`5568×2336`** (`crop_y = 696`)!
     - `4:5 Portrait (1:1)` / `4:5 竖幅 (1:1)` — hijacks Still `1:1` (`3712×3712`) into genuine **`2976×3712`** (`crop_x = 1312`)!
   - Hooks all 8 verified callers of Z50II's central ISP crop descriptor builder (`0x410360B4`) in `0x4102xxxx`. Every output dimension is strictly smaller than the stock buffer it replaces (zero DRAM overflow risk), 32/64-px aligned, and 8-px crop-offset aligned (preserving Bayer 2×2 RGGB CFA phase). Persisted in `Word3 (0x0F2C)` bits `11..12`.
2. **Matching Solid Black Viewfinder Mask in Photo Live View (`frame_guides.c`)**:
   - When `Photo Image Area+` is active (and `Video Aspect Crop` is Off), Photo Live View (`LCD` & `EVF`) automatically renders matching solid black letterbox/pillarbox bars for XPan 65:24, 2.39:1, or 4:5!
3. **Includes All 10 Daily-Driver Features**:
   - Custom Electronic Shutter Sound Pro (with 1 s deferred boot SD scan), C15/C30 14-bit RAW Pre-Release Capture + Extended Burst, Still-Photo Custom True Image Area (XPan/2.39:1/4:5), Smooth Battery %/V HUD, Live Lens Focal/Distance HUD, True Video Aspect Crop (Black Mask + H.264 SPS Crop + `tkhd`), On-Camera Shutter Count (`0x2EB`), EXPEED 7 AI AF Model Hot-Switch, Vertical Video Orientation, 200 Hz Hardware Gyroflow (`.MOV` embed / `.gcsv`), and Custom Video Bitrate Control (`0.5x–2.0x`).

## How to Use `Photo Image Area+`

1. Open **`Photo Shooting Menu -> Photo Image Area+` (`拍照画幅扩展`)** and select **`XPan 65:24 (16:9)`** or **`2.39:1 Cinema (16:9)`** (or **`4:5 Portrait (1:1)`**).
2. In Nikon's stock **`Photo Shooting Menu -> Choose image area` (`选择图像区域`)**, select **`16:9 (24×14)`** (for XPan / 2.39:1) or **`1:1 (16×16)`** (for 4:5).
3. Shoot as normal — your camera now crops at the ISP stage to `5568×2048` (XPan), `5568×2336` (2.39:1), or `2976×3712` (4:5) with matching black viewfinder bars!

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `131,442 B` | `3379f4e63d38c953f023d3b39948b49887748e753f9ce15a0247b0b850eb107c` | **Full 10-in-1 + Photo Image Area+ (XPan/2.39:1/4:5) + Video Aspect Crop** (14 bilingual menus, 35 hooks, 0 missing ZH_CN glyphs) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.12.0-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, then power back on before testing.
