# z502-patch `v1.12.2-c103` — Deep Codebase Audit & Hardening Release (Clean 9-in-1)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`).
> **Compliance**: Pure differential SAPLUGIN v6 package built exclusively from clean-room `AGPL-3.0-or-later` source code — contains **0 unmodified Nikon firmware bytes, 0 keys, and 0 third-party AI model weights**.

## What's Fixed in `v1.12.2-c103`

### P0 Hardware & Correctness Fixes
1. **Wave521C True Bitstream Crop Fixed for BOTH H.265 & H.264 (`video_bitrate` + `video_orient`)**:
   - Disassembly of `Wave5VpuEncInitSeq (0x40C584D0..0x40C584F4)` & validator (`0x40C5AB1C`) confirmed Z50II uses Wave521C (`productId == 2`), where conformance window offsets live at **`pop + 0xD0..0xDC`** (`confWinTop/Bot/Left/Right` → regs `0x134`/`0x138`) for **both H.265 (10-bit N-Log/HLG/SDR & 8-bit) and H.264**, NOT legacy CODA9 `pop + 0xB8..0xC8`.
   - Eliminates Wave5 parameter corruption/rollback on H.264 and eliminates H.265 aspect squashing; preserves stock alignment padding (e.g. `+8` bottom on 1080p) and uses two-stage rollback (drops crop first while preserving custom bitrate).
   - `video_orient` now updates Track-1 `tkhd` display size strictly when Wave5 bitstream crop is also linked.
2. **Firmware Version Page (`0x2EB`) vs Menu Text Slot Collision Eliminated (`z502_fwver` + `menu_gen` + `builder`)**:
   - Moved `0x2EB` `[CF]` badge & Shutter Count status line from colliding slots `268/269` (which overlapped the 10th menu item `ai_other`) to dedicated slots **`294/295`** (`MENU_SLOT_MAX = 293`), and added a build-time global slot collision guard in `builder.py`.
3. **Gyroflow `.MOV/.MP4` Tail Embedder Hardened (`gyro_embed` + `gyro_gcsv`)**:
   - Switched all `FILE_READ` cache maintenance from `DCACHE_CLEAN` (`0x40D306F0`) to **`DCACHE_CIVAC` (`0x40D3070C`)** so DMA reads into `ctx->rd_buf` never see stale CPU L1/L2 cache lines on real hardware.
   - Replaced the 4 KiB header buffer parser with a **64-bit streaming ISO BMFF box walker** (`EMB_FILE_SEEK64`), fixing silent failure on clips longer than ~12–25 s (`stsz > 4 KiB`) and supporting `moov`-after-`mdat` layouts up to 500,000 frames.
   - Expanded `.gcsv` initial zero-drift defer buffer to 2.0 s (`400` samples) to eliminate mid-clip bias step discontinuities.

### P1 Stability, UX & Concurrency Fixes
4. **Video-Only Aspect Mask (`frame_guides`)**: Solid black mask bars now draw strictly in Video Live View (`views 0x17/0x18`) and never black out Photo Live View (`views 0x15/0x16`).
5. **ZH_CN → EN Language Hot-Switch (`z502_menu_kit`)**: Restores widget text mode `[w+0x0c] = 3` (ASCII) cleanly when switching from Simplified Chinese back to English without rebooting.
6. **Atomic Cross-Thread Persistence (`z502_persist`)**: Replaced plain read-modify-write on `Word1/Word2/Word3` with an AArch64 `ldaxr`/`stlxr` atomic CAS loop.
7. **Shutter Sound Safety (`shutter_sound`)**: Guarded boot/hotkey SD WAV operations with `sd_busy` against UI-thread `io_buf` races and prevented 32-bit length wraparound on malformed WAV chunks.
8. **HUD Resilience (`battery_pct`)**: Transient `0 mV` / `>9999 mV` readings (e.g. dummy battery) no longer skip `lens_hud` or `frame_guides` refresh.
9. **16/16 Verification Tests Passing**: Updated stale combo assertions, eliminated Python 3.12 escape warnings, added Unicorn coverage for Wave5 H.265/H.264 `confWin`, 1500-frame EOF-`moov` gyro embed + `DCACHE_CIVAC`, and ZH→EN hot-switch.

## Artifact

- **File**: `Z50II-C103-combo.zplugin` (`128,596 B`, pure-RO `121,824 B / 256 KiB`, 27 hooks, 13 bilingual menus, 0 missing ZH_CN glyphs)
- **SHA-256**: `74dd15607d7ecd51602f8721aaa9a7955f3d7cbf5c5187a46b94423f526a4305`

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing (never stack `.zplugin` packages).
2. Ensure battery > 50% and target firmware is exactly **Z50II C1.03**.
3. Power off and **unplug the USB cable** before testing menus or shooting.
