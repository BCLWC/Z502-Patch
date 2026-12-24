# Release `v1.4.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**. Built 100% from clean-room `AGPL-3.0-or-later` source.

## What's New in `v1.4.0-c103`

- **Vertical / Rotated Video Recording Orientation (`video_orient`)**:
  - Hooks the unique MP4/MOV video-track (`Track 1`) `tkhd` 36-byte transformation matrix copy at **`0x40CF1E7C` (`bl 0x40CE61F8`)**, writing standard ISO 14496-12 / QuickTime Big-Endian display rotation matrices (`90° CW` / `270° CCW` / `180°`).
  - **Zero transcoding, zero quality loss, works on all MP4 & MOV formats** (H.264 / H.265 / 8-bit / 10-bit / N-Log / HLG). Native vertical playback across iOS, Android, macOS, Windows, CapCut/剪映, Premiere Pro, DaVinci Resolve, Xiaohongshu, and TikTok/Douyin.
  - **Live Gravity-Sensor Auto Mode**: queries Nikon's exact stock EXIF `0x0112` posture trio (`0x40C8BFA0 -> 0x40C8BC4C -> 0x40E9C0C4`) so landscape shots stay `0°` and vertical shots automatically record `90° CW` or `270° CCW` (with stock overhead/nadir dead-zone protection).
  - **New native bilingual menu in `Video Recording Menu (0x105 -> 0x114)`** directly beneath `Frame size/frame rate`:
    - **`Video Orientation`** / **`视频记录方向`**: `Off (Landscape)` / `Auto (Gravity)` / `Vertical 90 CW` / `Vertical 270 CCW` / `Inverted 180` (`关闭 (原厂横屏)` / `自动 (跟随重力)` / `竖拍 90° (手柄朝下)` / `竖拍 270° (手柄朝上)` / `倒置 180°`).
  - Persisted in `Word2 (0x0F20)` bits `8..10` (zero collision with `Pre-Release Burst` bits `0..1` or `AI Models` bits `2..7`).

## Packages

| File | Size | SHA-256 | Contents | Verification |
| --- | --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `95,342 B` | `300f732b895cf5bb8bd46f16a2d83f4250bb83c73c92d7b0fcc5141c7b72d0e4` | **Full 5-in-1 + Bilingual Menus** (`Shutter Sound Pro` + `C15/C30 RAW Pre-Release & V1.2 Burst` + `Smooth Battery %/V HUD` + `EXPEED 7 AI AF Model Hot-Switch` + **`Video Recording Orientation`**; 9 bilingual menus across Photo/Video/Setup/CameraSounds + `0x2EB` badge) | 10/10 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending on-camera check) |
| `Z50II-C103-video_orient.zplugin` | `13,927 B` | `9b63886ba038e5a46bdefa475be43dabd37531c8716bbe7e6f709e951fcf2ab5` | **Standalone Video Recording Orientation** (`视频记录方向` in Video Recording Menu + `0x2EB` badge) | 10/10 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending on-camera check) |
| `Z50II-C103-ai_models.zplugin` | `22,244 B` | `252dca2dca1ba1c7e7b8d1c0cd00ef61b5bee0356b703c3458d68b9ac1dea247` | **Standalone EXPEED 7 AI AF Model Hot-Switch** | 10/10 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending on-camera check) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** if any plugin is currently installed — **never stack `.zplugin` packages**.
2. Flash only one `.zplugin` above via ZFlashKit and verify write + read-back passes 100%.
3. Power off, **unplug USB**, and power back on before testing.
