# z502-patch `v1.13.0-c103-alpha` — Experimental Film Grain + Slim Shutter Sound (Pre-release)

> [!CAUTION]
> **⚠️ 重要警告：本版本未经实机测试，禁止小白刷入！**
> **⚠️ WARNING: UNTESTED ON REAL HARDWARE — BEGINNERS MUST NOT FLASH!**
>
> - 本版本目前**仅完成 Unicorn 指令级仿真与 QEMU Z50II 模拟器开机/菜单 UI 验证**（开机无崩溃、无粉紫花屏，`Film Grain` 与 `Grain Size` 菜单显示与切换正常）。
> - **核心的机内静态 JPEG 胶片颗粒拍摄钩子（`0x40E4B7B8`）尚未在真实 Z50II 实机上测试，也尚未在模拟器中跑通按快门出图验证。**
> - **普通用户与新手请勿刷入本测试版**，请继续使用推荐稳定版 [`v1.12.2-c103`](https://github.com/BCLWC/Z502-Patch/releases/tag/v1.12.2-c103)。
> - 刷入本实验版可能存在**拍摄死机、崩溃、出图异常或需要救砖/还原**的风险，仅限熟悉 ZFlashKit `Revert` 与故障恢复流程的高级用户自行承担风险测试。
> - English: Only Unicorn CPU emulation and QEMU Z50II boot/menu UI have been checked (boots cleanly with no crash or pink screen; `Film Grain` and `Grain Size` menus render cleanly). **The in-camera still-JPEG film grain shooting hook (`0x40E4B7B8`) has NOT been tested on a real Z50II yet.** Beginners and everyday users must use [`v1.12.2-c103`](https://github.com/BCLWC/Z502-Patch/releases/tag/v1.12.2-c103) instead. Flashing this pre-release carries risk of freeze, crash, or image corruption and is strictly for experienced users who know how to `Revert` / recover via ZFlashKit.

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`).
> **Compliance**: Pure differential SAPLUGIN v6 package built exclusively from clean-room `AGPL-3.0-or-later` source code — contains **0 unmodified Nikon firmware bytes, 0 keys, and 0 third-party AI model weights**.

## What's Changed vs `v1.12.2-c103`

1. **Added `film_grain` — In-Camera Still-JPEG Film Grain (`Nikon Zf` Algorithm)** *(UNTESTED on hardware)*:
   - Two native bilingual controls under `Photo Shooting Menu (0x01A -> 0x0BC)` directly below `Set Picture Control (HLG)`:
     - **`Film Grain` / `Zf 噪点质感`**: `Off` / `1 (Subtle)` – `6 (Max)`
     - **`Grain Size` / `Zf 噪点尺寸`**: `Small` (3×3) / `Medium` (5×5) / `Large` (9×9)
   - Clean-room pure-integer silver-halide procedural maps + pre-baked `512×256` seamless twisted-torus (`twist_dx=192`) luma-only kernel with Zf `[32, 223]` shadow/highlight knees (`Y=0/255` invariant, `Cb/Cr` untouched).
   - Hooks 5 still-JPEG callsites (`0x40E4B7B8`) while leaving `.NEF` RAW & Job 2 preview untouched; 0 B heap when Off, 64-pt anti-double-grain dedup, chunked D-cache maintenance, persisted in `Word4 (0x0F4B)`.
2. **Slimmed Down `shutter_sound`**:
   - Removed all built-in PCM shutter sound presets and removed the `SD Sounds 6-14` submenu.
   - Now pure user-supplied SD card `.wav` only (`Stock (Nikon)` + up to **8 named `.wav` files** on one clean menu page).
   - Total `.zplugin` size reduced from `128,596 B` to **`116,525 B`**.

## Verification Status

- `verification.ok`: `true` (`changed-bytes-in-whitelist`, `hook-branches`, `zplugin-replay-equals-candidate`)
- `hardware_verified`: **`false`** (**未经实机测试，禁止小白刷入**)
- QEMU Z50II boot & menu check: boots cleanly with no crash or pink screen; `Film Grain` / `Grain Size` menus display and respond normally.
- Not yet tested: real-camera shooting with `Film Grain` enabled (still-JPEG capture hook `0x40E4B7B8`).

## Artifact

- **File**: `Z50II-C103-combo.zplugin` (`116,525 B`, pure-RO `109,576 B / 256 KiB`, `32` hooks, `14` bilingual menus)
- **SHA-256**: `2b81efe9acb86d9ede8f68536b79946fcf4d211d04375349790133ab758e27f4`

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing (never stack `.zplugin` packages).
2. Ensure battery > 50% and target firmware is exactly **Z50II C1.03**.
3. Power off and **unplug the USB cable** before testing menus or shooting.
4. Keep a clean backup plan ready to `Revert` via ZFlashKit if anything behaves unexpectedly.
