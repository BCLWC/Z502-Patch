# Z50II C1.03 True Image Area & Open Gate Feasibility Notes

## 1. Video True Aspect Crop (Implemented in `v1.11.0-c103`, Fixed for Wave521C H.265/H.264 in `v1.12.2-c103`)
- **Live View**: Solid black letterbox/pillarbox mask bars (`color=0x00`) + 1 px inner white border (`0x3A`) via `0x4042B088` + `0x403FF198`, strictly gated to Video Live View (`views 0x17/0x18`, never blacking out Photo Mode `0x15/0x16`), matching exact LCD & EVF active video image areas (`0x448C22F8` / `0x448C2398`).
- **Wave521C Bitstream Hardware Crop (BOTH H.265 10-bit/8-bit & H.264)**: Verified in `Wave5VpuEncInitSeq (0x40C584D0..0x40C584F4)` & validator (`0x40C5AB1C..0x40C5ABA8`, strings `0x41657A73..0x41657B9A`) — Z50II uses Wave521C (`productId == 2`), where `EncOpenParam` (`pop`, verbatim-copied into `EncInfo` at `0x40C44E10`) carries conformance window offsets at:
  - `pop + 0xD0` = `confWinTop`  (`W5_CMD_ENC_SEQ_CONF_WIN_TOP_BOT` reg `0x134[15:0]`, multiple of 2)
  - `pop + 0xD4` = `confWinBot`  (`W5_CMD_ENC_SEQ_CONF_WIN_TOP_BOT` reg `0x134[31:16]`, multiple of 2; additive over stock alignment padding e.g. `+8` on 1080p)
  - `pop + 0xD8` = `confWinLeft` (`W5_CMD_ENC_SEQ_CONF_WIN_LEFT_RIGHT` reg `0x138[15:0]`, multiple of 2)
  - `pop + 0xDC` = `confWinRight` (`W5_CMD_ENC_SEQ_CONF_WIN_LEFT_RIGHT` reg `0x138[31:16]`, multiple of 2)
  - *(Note: `pop+0xB8..0xC8` are legacy CODA9 `EncAvcParam` fields, NOT Wave521C — on Wave521C those offsets hold `losslessEnable / gopPresetIdx / decodingRefreshType`.)*
- **MP4/MOV Container Display Size (H.265 & H.264)**: Verified at `0x40CF1E7C..0x40CF1E94`:
  - `x19 + 0x518` = Track-1 `tkhd` display width (`16.16` fixed-point)
  - `x19 + 0x51C` = Track-1 `tkhd` display height (`16.16` fixed-point), updated only when Wave521C bitstream crop (`video_bitrate`) is linked.

## 2. Still-Photo Custom True Image Area (e.g. XPan 65:24 `5568x2048` / 2.39:1 `5568x2336`)
Verified C1.03 anchors for next milestone (`v1.12.0`):
- **Photo resolution lookup table**: `0x429E4118` (12 entries: DX 3:2 `5568x3712`, 1:1 `3712x3712`, 16:9 `5568x3128`, plus M/S tiers), referenced at `0x405742F4`.
- **Live View image-area table**: `0x448C1E50` (`5568x3712`, `3712x3712`, `5568x3132`) and `0x448C22F8` (720x480 LCD / 608x480 EVF rects).
- **Still-photo ISP crop window**: `0x41036740..0x41036770` computes exact 16:9 crop margins from the raw `5600x3728` readout (`w14=0x15E0, w15=0x0E90` -> `w16=5568, w18=3128, left=16, top=300`).
- **Next step**: Trace all callers of `0x41036740` and JPEG/NEF header writers (`0x44B30D18`) so hijacking the `16:9` slot dynamically outputs aligned `5568x2048` (XPan 65:24) or `5568x2336` (2.39:1) JPG + NEF with native black-bar Live View masking.

## 3. Video 3:2 Open Gate (`5568x3712` / `3840x2560`) Feasibility
- Reference architecture: EXPEED 7 `zr-opengate` (21 hook sites across sensor readout window, ISP scaler clusters, DRAM frame buffer stride, Wave5 encoder dimensions, MP4/MOV muxer words, and **5 AF geometry coordinate-conversion sites** — omitting the AF geometry fix causes immediate Live View freeze when AF boxes exceed 16:9 bounds).
- **Safety requirement**: Must be developed via RAM-only temporary injection (never blind-flashed to SPI NOR) with live camera diagnostic dumps, as a separate experimental research track.
