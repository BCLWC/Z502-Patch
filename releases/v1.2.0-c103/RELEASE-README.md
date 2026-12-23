# Release `v1.2.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party binary weights**. Built 100% from clean-room `AGPL-3.0-or-later` source.

## What's New in `v1.2.0-c103`

- **Automatic Native Bilingual Menus (Simplified Chinese + English)**:
  - Uses Nikon Z50II's built-in `UI_TEXT_STORE_UTF8 (0x403FBBC8)`, UTF-16LE widget text mode (`mode=4`), and native Simplified Chinese font (`face=2, size=38, horiz=98`) — **zero external font blobs** (+1.4 KiB only!).
  - Automatically renders Simplified Chinese when camera language is `ZH_CN` (`lang=8`) and switches back to English seamlessly on non-Chinese languages.
  - Localized menus (preserving technical acronyms, brands & units):
    - `Setup -> Camera Sounds`: **`自定义快门声`** (`原厂 (Nikon)` / `徕卡 M` / `经典单反` / `胶片单反` + SD real WAV names), **`SD 快门声 6-14`**, **`快门声量`** (`1 档` ~ `5 档 (最大)`)
    - `Photo Shooting Menu`: **`预拍摄 RAW`** (`关闭 (原厂 JPEG)` / `开启 (C15/C30 NEF)`), **`预拍时长扩展`** (`原厂` / `2倍` / `最大`)
    - `Setup Menu`: **`电量显示`** (`百分比 (%)` / `电压 (V)`)

## Packages

| File | Size | SHA-256 | Contents | Verification |
| --- | --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `76,340 B` | `3c3ae0bdafd2fa505bfb26163a9e39979698045231b26c3cd88683193a9ae3e7` | **Full 3-in-1 + V1.2 Burst + Bilingual Chinese/English Menus** (256 KiB cave, `Word1 0x0F0B` + `Word2 0x0F20`, 6 native menus + `0x2EB` badge) | 8/8 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending on-camera check) |
| `Z50II-C103-shutter_sound.zplugin` | `49,801 B` | `905f1b94d80ceeec7848850940d884bd1e65f9347c76e3acec995070db9fc4e4` | **Standalone Custom Shutter Sound Pro + Bilingual Chinese/English Menus** (`自定义快门声` / `SD 快门声 6-14` / `快门声量` + instant preview + `0x2EB` badge) | 8/8 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending ZH UI check) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** if any plugin is currently installed — **never stack `.zplugin` packages**.
2. Flash only one `.zplugin` above via ZFlashKit and verify write + read-back passes 100%.
3. Power off, **unplug USB**, and power back on before testing.
