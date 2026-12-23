# Release `v1.1.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 package**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party binary weights**. Built 100% from clean-room `AGPL-3.0-or-later` source.

## What's New in `v1.1.0-c103`

- **256 KiB ROX Code Cave (`0x401b0000..0x401effff`)**: Expanded from 64 KiB to 256 KiB (leaving ~193 KiB free for future video/display/LUT features).
- **Word2 (`0x0F20`) Persistence Cell**: Added a second CRC-8 protected 13-bit settings cell (`0x0A03E6A218`) alongside `0x0F0B` (`Word1`), preserving factory low bytes.
- **V1.2 Pre-Release Burst Duration Control (`Photo Shooting Menu -> Pre-Release Burst`)**:
  - `Stock (0.3/0.5/1s)` (default): 100% stock frame counts (`C15: 5/8/15`, `C30: 9/15/30`).
  - `2x (C15 2s / C30 1.5s)`: `C15: 8/15/30`, `C30: 15/30/45`.
  - `Max (C15 3s / C30 2s)`: `C15: 8/15/45`, `C30: 15/30/60`.
  - C60 & C120 remain 100% stock passthrough.

## Package

| File | Size | SHA-256 | Verification |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `74,892 B` | `b67e79c52f0f8e1ae93fa88c3b2394b3aa8434b7a294b380d34ead340d804b0b` | 8/8 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending on-camera check of V1.2 burst & 256 KiB span) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** if any plugin is currently installed — **never stack `.zplugin` packages**.
2. Flash `Z50II-C103-combo.zplugin` via ZFlashKit and verify write + read-back passes 100%.
3. Power off, **unplug USB**, and power back on before testing.
