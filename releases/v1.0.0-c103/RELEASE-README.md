# Release `v1.0.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party binary weights**. Built 100% from clean-room `AGPL-3.0-or-later` source in this repository.

## Packages

| File | Size | SHA-256 | Contents | Verification |
| --- | --- | --- | --- | --- |
| `Z50II-C103-shutter_sound.zplugin` | `48,297 B` | `b1f9e3ae641894c59b6b0ede0856f155e4821fff66f7da6fef634185d9c183dc` | Native `0x2EB` badge + **Custom Shutter Sound Pro** (4 presets, up to 14 named SD WAVs, independent Volume 1–5, instant live preview, `0x0F0B` persist) | **Hardware-verified on Z50II C1.03** (2026-12-23) |
| `Z50II-C103-combo.zplugin` | `70,508 B` | `fe4135e31f238e3c7b9024b152cd997d2ff01605be5e3300367eb14ff1554105` | **3-in-1 Unified Build**: **Custom Shutter Sound Pro** + **C15/C30 14-bit RAW Pre-Release Capture** (`Photo Menu -> Pre-Release RAW`) + **Smooth Battery %/V HUD** (`Setup Menu -> Battery HUD`) + `0x2EB` badge | **8/8 Unicorn & replay test suites passed** (individual cores hardware-verified on C1.03; final combo hardware check in progress) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** if any plugin is currently installed — **never stack `.zplugin` packages**.
2. Flash only one `.zplugin` above via ZFlashKit and verify write + read-back passes 100%.
3. Power off, **unplug the USB cable**, and power back on before testing menus or shutter release.
4. See root [README.md](../../README.md) / [README.zh-CN.md](../../README.zh-CN.md) for full instructions and [NOTICE.md](../../NOTICE.md) for legal & safety boundaries.
