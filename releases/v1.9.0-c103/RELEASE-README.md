# Release `v1.9.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.9.0-c103` — On-Camera VIP Face Registration & Recognition AF (`face_priority`)

1. **New `Face Priority` mode: `注册人脸优先` / `VIP Face`**
   - A 10 Hz background worker recognizes every visible person against up to **8 registered VIPs**. When a VIP is in frame, the `SubjectSelectService` hook (`0x410C0B94`) moves the white AF box onto them using the same native switch path as v1.8.1.
   - Lower VIP slots win (VIP 1 > VIP 2 > …). Pressing Left/Right still overrides it manually.
2. **New menu `注册人脸` / `VIP Face Enroll`**: `待机` / `录入 1号..4号` / `清空全部`
   - Point the camera at a person (the currently focused face is used, otherwise the largest one) and pick `录入 N号`. The camera grabs a live 176×118 YUV444 frame, extracts a 64‑D embedding and saves `A:\FACE_VIP\VIP_GAL.BIN` (2,048 B, CRC32). It beeps unless Silent mode is on, then goes back to `待机`.
   - You can repeat enrollment up to 3 times per slot (different angles or lighting). `清空全部` wipes the gallery.
3. **Clean-room pure-integer INT8 inference engine** (`face_reid.c`, `AGPL-3.0-or-later`)
   - Zero FP, zero NEON, zero `.data`/`.bss`. It reads the public `Z8L5` (5-point landmarks, 29,984 B) and `Z8FA` v2 (64‑D MobileFaceNet, 106,592 B) weight formats, with CRC32 checks on load.
   - It does a 5-point similarity alignment to a 64×64 ArcFace template, and falls back to a box crop if the landmarks look degenerate.
4. **No boot lag from this module**: models and the gallery load from SD **only** when VIP mode or Enroll is used. The other modes (Off, Left, Right, Largest) allocate 0 B of heap and do 0 SD I/O.

## Required SD Card Files (NOT bundled — get them yourself)

Download from the public community repo [`YCX81/expeed7-models`](https://github.com/YCX81/expeed7-models) (`optimized_models/arm64/`) and copy them to the SD card:

```text
SD:/FACE_VIP/FACEMDL_A1A.BIN     (required, 106,592 B; or FACEMDL_A1A_V2.BIN)
SD:/FACE_VIP/LAND5MDL.BIN        (recommended, 29,984 B; or LAND5MDL_V2.BIN)
```

`A:\AI_MODELS\` and the SD root are also searched. Without `FACEMDL_A1A`, VIP mode and Enroll quietly do nothing.

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `145,370 B` | `df70bef77bb6ca280507406f9a72ed336ccc5cc12cbc474a8d38752a01145203` | **Full 8-in-1 + ZH/EN menus (13 native items, 28 hooks)**, now including VIP face registration |
| `Z50II-C103-face_priority.zplugin` | `37,679 B` | `d210b1dbfae506beb6f0179cfc19bce3fa2bf0b983fa2a457b3b1c6052938f9a` | **Standalone multi-face priority + VIP face registration** |

## Verification Status

- Unicorn AArch64 emulation with the **real** `FACEMDL_A1A.BIN` + `LAND5MDL.BIN` passes these checks: enroll → `VIP_GAL.BIN`, VIP lock overrides the stock primary face, VIP 1 beats VIP 2, and Clear All works. All regression suites pass, with 0 missing ZH_CN glyphs.
- **`hardware_verified: false`**. These are still unconfirmed on real hardware: the SubjectDb→CV pixel coordinate scale (`0x0A049D7E80`), the beep sound ID, and recognition accuracy in real light.

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first**. Never stack `.zplugin` packages.
2. Power off, **unplug USB**, then power back on before testing.
