# Release `v1.3.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**. Built 100% from clean-room `AGPL-3.0-or-later` source.

## What's New in `v1.3.0-c103`

- **EXPEED 7 AI Subject-Detection Model Live Hot-Switch (`ai_models`)**:
  - Live runtime replacement of EXPEED 7 IPU subject-detection models (`744` Bird, `740` Animal, `754` Airplane, `700` People, `750` Vehicle) directly in the camera's DRAM IPU pool under stock **`MTX_IPUSVC`** (`0x0A02F98B88`) synchronization + `DCACHE_CLEAN (0x40D306F0)`.
  - **Zero bundled third-party weights**: reads user-supplied `.BIN` files from SD card **`A:\AI_MODELS\`** (with fallback to `A:\`), supporting both **`Z8M1`** format (direct from `YCX81/expeed7-models/optimized_models/ipu/`) and raw **`PCNNP`** format:
    - Bird (`744`): `PCNNP744_V4.BIN`, `PCNNP744_V3.BIN`, `PCNNP744_V2.BIN`, `PCNNP744_V3_CAL.BIN`
    - Animal (`740`): `PCNNP740.BIN`
    - Airplane (`754`): `PCNNP754.BIN`
    - People (`700`): `PCNNP700.BIN`
    - Vehicle (`750`): `PCNNP750.BIN`
  - **Two new native bilingual menus in `Photo Shooting Menu (0x01A)`** (right beneath `AF/MF subject detection options`):
    - **`Bird AF Model`** / **`鸟类检测模型`**: `Stock / Optimized V4 / Optimized V3 / Optimized V2 / Optimized V3 CAL`
    - **`Other AF Models`** / **`其他检测模型`**: `Stock / All optimized / Animal only / Airplane only / People + Vehicle`
  - **Fail-closed safety & instant ROM rollback**:
    - Validates `IPU_LOAD_CNT >= 15`, pool/descriptor bounds, ROM & RAM `PCNNP` headers, CRC32 whitelist, and 16-byte command-stream prefix **before** writing a single byte to the live pool.
    - Missing or corrupt SD file automatically reverts the menu pick back to `Stock` without touching the pool; selecting `Stock` restores the immutable stock ROM payload immediately with zero SD access.
    - Persisted in `Word2 (0x0F20)` bits `2..7` (zero collision with `Pre-Release Burst` bits `0..1`); auto-applies once after boot with zero ongoing SD polling.

## Packages

| File | Size | SHA-256 | Contents | Verification |
| --- | --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `88,236 B` | `90dd3233222e7d36b00bfa8d715207a68358e2b0e4db570a819c8652a6f5ee5c` | **Full 4-in-1 + Bilingual Menus** (`Shutter Sound Pro` + `C15/C30 RAW Pre-Release & V1.2 Burst` + `Smooth Battery %/V HUD` + **`EXPEED 7 AI AF Model Hot-Switch`**; 8 bilingual menus + `0x2EB` badge) | 9/9 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending on-camera check) |
| `Z50II-C103-ai_models.zplugin` | `22,244 B` | `252dca2dca1ba1c7e7b8d1c0cd00ef61b5bee0356b703c3458d68b9ac1dea247` | **Standalone EXPEED 7 AI AF Model Hot-Switch** (`鸟类检测模型` / `其他检测模型` in Photo Shooting Menu + `0x2EB` badge) | 9/9 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending on-camera check) |
| `Z50II-C103-shutter_sound.zplugin` | `49,801 B` | `905f1b94d80ceeec7848850940d884bd1e65f9347c76e3acec995070db9fc4e4` | **Standalone Custom Shutter Sound Pro + Bilingual Menus** | 9/9 offline & Unicorn AArch64 test suites passed (`hardware_verified: false` pending ZH UI check) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** if any plugin is currently installed — **never stack `.zplugin` packages**.
2. Flash only one `.zplugin` above via ZFlashKit and verify write + read-back passes 100%.
3. Power off, **unplug USB**, and power back on before testing.
