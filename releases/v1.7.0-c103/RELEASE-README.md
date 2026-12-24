# Release `v1.7.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.7.0-c103` — Custom H.265 / H.264 Video Encoder Bitrate Control (`video_bitrate`)

1. **Universal Wave5 Hardware Encoder Bitrate Scaling (`0x40C44D8C -> 0x40C414B8`)**:
   - Hooks the unique `VPU_EncOpen -> CheckEncOpenParam(EncOpenParam *pop)` call site (`0x40C44D8C`) right before the Wave5 encoder copies `pop` (`0x470 B`) into `CodecInst` and programs `W5_CMD_ENC_SEQ_RC_TARGET_RATE (0xF00)` (`pop + 0x90`).
   - Works across **all H.265 (10-bit N-Log / HLG / SDR & 8-bit) and H.264 video modes** (MOV & MP4, 4K & 1080p) with **0 B RAM** and pure-RO `.text/.rodata`.
   - **6 Live Tiers** (in **Video Recording Menu `0x105` -> `视频码率` / `Video Bitrate`**):
     - `默认 (1.0x)` (`Stock`): 4K30 `180 Mbps` / 4K60 `360 Mbps` / 1080p30 `45 Mbps`
     - `低码率 (0.5x)` (`Low`): 4K30 `90 Mbps` / 4K60 `180 Mbps` / 1080p30 `22.5 Mbps` (2× recording time, cooler body)
     - `轻量 (0.75x)` (`Light`): 4K30 `135 Mbps` / 4K60 `270 Mbps` / 1080p30 `33.75 Mbps`
     - `高画质 (1.25x)` (`High`): 4K30 `225 Mbps` / 4K60 `450 Mbps` / 1080p30 `56.25 Mbps`
     - `超高 (1.5x)` (`Ultra`): 4K30 `270 Mbps` / 4K60 `540 Mbps` / 1080p30 `67.5 Mbps`
     - `最高 (2.0x)` (`Max`): 4K30 `360 Mbps` / 4K60 safely clamped at **`600 Mbps`** (100 Mbps headroom below Wave5's `700 Mbps` hardware cap!) / 1080p30 `90 Mbps`
   - **Automatic Fail-Safe Rollback**: If Wave5's own validator (`0x40C414B8`) ever rejects a scaled rate on an edge-case mode, the wrapper immediately restores the original stock bitrate and retries so recording never fails.
2. **New `Word3 (0x0F2C @ 0x0A03E6A248)` SNOR Persistence Cell**:
   - Unlocks **+13 additional persistent bits** (identical `type=0, len=1` 1-byte-in-u32 cell to `Word1`/`Word2`, CRC-8 protected) — `video_bitrate` uses bits `0..2`, leaving 10 bits free for upcoming video features!
3. **Zero Missing Chinese Glyphs Across All 11 Native Menus** (`PASS 6` verified).

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `118,038 B` | `3fb5290fc922ae893ff0c78655337bab2321a896886b63b4b96bca717f527805` | **Full 7-in-1 + Clean ZH/EN Menus (11 native items)** (Shutter Sound Pro + C15/C30 RAW Pre-Release & Burst + Smooth Battery %/V HUD + Dynamic EXPEED 7 AI AF Models + Video Orientation + Gyroflow 200 Hz `.MOV`/`.gcsv` + **Video Bitrate Control**) |
| `Z50II-C103-video_bitrate.zplugin` | `13,543 B` | `662fbbd92686b9e4dbce850f559fe2aa3b304a2aa459db5965407ac9325864fb` | **Standalone Custom H.265/H.264 Video Bitrate Control** |

## Flashing & SD Card Note

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.7.0-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, and power back on before testing.
3. For **`1.5x` / `2.0x`** in 4K 60p (`540–600 Mbps` ≈ `68–75 MB/s`), use a **V60 or V90 UHS-II SD card**; standard V30 cards (`30 MB/s = 240 Mbps` sustained) work best up to `1.25x` in 4K 30p (`225 Mbps`) or `0.5x–1.0x` in 4K 60p.
