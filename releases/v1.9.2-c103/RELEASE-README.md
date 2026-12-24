# Release `v1.9.2-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.9.2-c103` — Z8-Style Shoot-to-Enroll VIP Face Registration (`face_priority`)

1. **Press the Shutter to Enroll a VIP Face (`0x40E7CAC4 -> 0x40881834`)**:
   - Selecting `Photo Shooting Menu -> VIP Face Enroll -> Enroll VIP 1..4` (`注册人脸 -> 录入 1号..4号`) no longer grabs a face the instant you exit the menu!
   - Instead, exit to Live View, compose calmly, make sure the white AF box is on your VIP subject, and **take a real photo by pressing the shutter** (works across Mechanical shutter, Electronic shutter, Silent photography ON/OFF, JPEG/NEF/HEIF).
   - At shutter release, the camera captures the exact pre-shutter live CV frame (`176×118` YUV444) + focused face box, checks minimum face size (`>= 14×14 px` quality gate), extracts the 64-D Q7 embedding (`LAND5` + `FACEMDL_A1A`), saves `A:\FACE_VIP\VIP_GAL.BIN`, plays a confirmation beep (unless Silent), and automatically returns to `Idle` (`待机`)!
   - If the photo had no face or the face was too small/far, it stays armed so you can simply step closer and take another shot.
2. **Includes all `v1.9.1-c103` Anti-Jitter & Manual Switch Improvements**:
   - 4-frame stability debounce + 18-frame post-switch cooldown + proportional hysteresis (5% width / +20% area) + 30-frame manual arrow-key catch-up grace window.

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `146,012 B` | `cdc971c30fc0dbd6d8a3d7b50aac7b43d9988ee5a68eb143a1fbcd7f8c411774` | **Full 8-in-1 + ZH/EN menus (13 native items, 29 hooks)** with shoot-to-enroll VIP face registration |
| `Z50II-C103-face_priority.zplugin` | `38,322 B` | `80fe20b2c638fd07b2fc942d7e971f43ed7a372bf3b0d120d9ccf74417344fe6` | **Standalone multi-face priority + shoot-to-enroll VIP face registration** |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.9.2-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, then power back on before testing.
