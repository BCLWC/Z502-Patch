# Release `v1.8.1-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's Fixed in `v1.8.1-c103` — On-Camera Hotfix for Multi-Face Priority AF (`face_priority`)

1. **Root Cause Found & Fixed via Real Z50II C1.03 Hardware Testing**:
   - In `v1.8.0-c103`, Hook A1 (`0x40FB8EB8`) hooked `CvAlgorithmService`'s `SelectionList`, which on Z50II C1.03 is a **delta command list** (`cnt == 0` on steady frames, `cnt == 1` on switch frames) rather than the full list of detected faces.
   - `v1.8.1-c103` moves the hook directly into **`SubjectSelectService` (`0x410C0B94 -> 0x410C7CC0`)**, which runs on **every live-view frame** and owns the viewfinder white AF box. When 2+ active human groups (`FaceInd` / `HeadInd` / `BodyInd`) exist in `SubjectDb`, it computes the winning face (`Leftmost` / `Rightmost` / `Largest`) with anti-jitter hysteresis (`8px` / `10%` area margin) and injects the exact native primary switch entry into `SS_STATE+0x1564/0x1568/0x159C` (the identical atomic path Nikon uses for arrow-key face switching at `0x410C0AE8 -> 0x410C10EC`).
2. **Instant Manual Arrow-Key Override Yield + Auto-Resume (`0x410C0AA8 -> 0x410CFED4`)**:
   - Hooks `SubjectSelectService`'s manual L/R switch call (`0x410C0AA8`) and tracks `manual_gid` inside `TEXT_INIT` slot `0x129` (**0 B heap allocated** during normal AF).
   - Pressing Left/Right on the multi-selector immediately yields auto priority while your manually chosen person stays in frame, and automatically resumes once that person leaves.
3. **Hardware-Verified 176×118 Planar YUV444 Live CV Frame Probe**:
   - Real-camera `FACE_PROBE.BIN` (`68,016 B`) confirmed Z50II C1.03's live CV frame is **`176 × 118` (`stride = 192`, `22,656 B/plane`) planar YUV 4:4:4** (`Y/U/V`, 100% identical to EXPEED 7 Z8!).
   - Probe heap cap shrunk from `768 KiB` → **`96 KiB`** (`3 × 32 KiB`), and live face boxes are now read directly from `SubjectDb` inside `0x40FB8E20`.

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `128,290 B` | `e17aa1eacce8be71c5f92972f980a1b54ab79ddeeb75798bef3d26a40cea3cdb` | **Full 8-in-1 + Clean ZH/EN Menus (13 native items, 28 hooks)** (Shutter Sound Pro + C15/C30 RAW Pre-Release & Burst + Smooth Battery %/V HUD + Dynamic EXPEED 7 AI AF Models + **Fixed Multi-Face Priority AF & 176×118 YUV Probe** + Video Orientation + Gyroflow 200 Hz `.MOV`/`.gcsv` + Video Bitrate Control) |
| `Z50II-C103-face_priority.zplugin` | `20,607 B` | `c480b5b94282b34fe040482e92fba3052ba17819f2e573623e89c4369c9fd4ed` | **Standalone Multi-Face Priority AF & Live CV Frame Probe (Hotfix)** |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.8.1-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, and power back on before testing `照片拍摄菜单 -> 人脸优先` (`最左人脸` / `最右人脸` / `最大人脸`).
