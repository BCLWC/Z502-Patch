# Release `v1.9.3-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's Fixed in `v1.9.3-c103` — Instant Boot Hotfix (Eliminates 1–2 s Startup Freeze)

1. **Eliminated 6.68 MB Bit-by-Bit Boot CRC32 Scan (`ai_models.c`)**:
   - Root cause: on every cold/warm boot, `z502_ai_models_tick()` ran a bit-by-bit software CRC32 scan across all 5 stock IPU model slots (`6.68 MB` ≈ `53.4M` loop iterations) inside `CaptureService` even when every slot was set to `Stock` (`默认`), causing a ~1–2 s startup freeze.
   - Fix: slots set to `Stock` (`want_variant == NULL`) that were not dirtied by a live menu switch now mark synced in **0.001 ms** (zero DRAM scan); live rollback from custom models back to Stock still verifies and restores from ROM identically.
2. **Deferred Automatic VIP SD Model Load (`face_priority.c`)**:
   - When `VIP Face` (`注册人脸优先`) is persisted across reboot, one-time SD loading of `FACEMDL_A1A.BIN` + `LAND5MDL.BIN` is deferred by `1.0 s` (`ticks >= 10`) so Live View and menus come up instantaneously on power-on.
3. **Includes All `v1.9.2-c103` Features**:
   - Z8-style shoot-to-enroll VIP face registration (`0x40E7CAC4` shutter trigger + `>= 14×14 px` quality gate) + 4-frame debounce + 18-frame cooldown + 30-frame manual arrow-key grace.

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `146,205 B` | `7c51766f601615abcf04f6233a2cbd787f87872f5a2bb48cb89219aa6afcfb81` | **Full 8-in-1 + Instant Boot + Shoot-to-Enroll VIP + Anti-Jitter AF** (13 bilingual menus, 29 hooks) |
| `Z50II-C103-face_priority.zplugin` | `38,378 B` | `939ee29042a8938756be32cf9d513a93ed4e98a2a23f7ef252a5c1df0272cf2d` | **Standalone multi-face priority + shoot-to-enroll VIP (Instant Boot)** |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.9.3-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, then power back on before testing.
