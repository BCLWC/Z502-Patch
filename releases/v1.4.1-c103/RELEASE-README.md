# Release `v1.4.1-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's Fixed in `v1.4.1-c103` (On-Camera Hardware Feedback Hotfix)

1. **Fixed AI Model Hot-Switch Instant Revert (`FW_IPU_POOL_BYTES`)**:
   - Corrected Z50II C1.03 IPU pool end bound from `0x01220000` to the exact stock `desc+0x98` layout end **`0x0134C000`** (`0xAEC000 + 0x860000`, verified in `0x40c9b4cc`), eliminating the false `layout_end > pool_bytes` rejection on real hardware.
2. **Dynamic SD Card Probing for `鸟类检测模型` & `其他检测模型`**:
   - Opening either AI model menu now probes `A:\AI_MODELS\` (fallback `A:\`) on demand and **only lists models actually present on the SD card**.
   - When no SD card or no `.BIN` model files are present, only **`默认`** (`Stock`) is shown.
3. **100% Zero Missing Chinese Glyphs Across All 9 Menus**:
   - Audited every Simplified Chinese menu string against Z50II C1.03's stock 1,206-glyph ZH_CN font subset and replaced all 10 missing characters (`厂`, `徕`, `典`, `胶`, `档`, `百`, `车`, `辆`, `朝`, `倒`) with verified native glyphs (e.g., `默认`, `Leica M`, `标准单反`, `传统单反`, `1 级~5 级`, `电量 (%)`, `人物 + 交通工具`, `手柄向下/向上`, `旋转 180°`).
   - Added permanent automated glyph validation (`PASS 6` in `tests/test_menu_kit.py`).

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `97,726 B` | `a12c3974ba018b13ec468a59bfc8d93a0ecfab0e0421cafecac2f0f085e9424b` | **Full 5-in-1 + Clean ZH/EN Menus** (Shutter Sound Pro + C15/C30 RAW Pre-Release & Burst + Smooth Battery %/V HUD + Dynamic EXPEED 7 AI AF Models + Video Recording Orientation) |
| `Z50II-C103-ai_models.zplugin` | `24,924 B` | `c90f79be584549b69f16f2cb3a42df12574ff642d77817c25f6dbccfd15a1026` | **Standalone Dynamic EXPEED 7 AI AF Model Hot-Switch** |
| `Z50II-C103-video_orient.zplugin` | `13,927 B` | `aa9893ee8a7b9fb6c4ec8bca43ac75e3b835d317cf290c0381d06a2024379c84` | **Standalone Video Recording Orientation** |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** if any plugin is currently installed — **never stack `.zplugin` packages**.
2. Flash only one `.zplugin` above via ZFlashKit and verify write + read-back passes 100%.
3. Power off, **unplug USB**, and power back on before testing.
