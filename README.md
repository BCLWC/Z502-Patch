<p align="right"><b>English</b> | <a href="README.zh-CN.md">简体中文</a></p>

# z502-patch — Modular Native-Menu Firmware Patch Suite for Nikon Z50II (C1.03)

> **Unofficial open-source research project.** Not affiliated with or endorsed by Nikon Corporation.
> **Strictly NO Nikon firmware images, NO encryption/signing keys, and NO decryption or anti-circumvention tools are included or provided.** See [NOTICE.md](NOTICE.md).

`z502-patch` is a clean-room, 4-layer static firmware patch toolchain and pure read-only (`0 B .data`, `0 B .bss`) AArch64 runtime for the **Nikon Z50II (Firmware C1.03)**, modeled on `Wayne-u/z52-patch`. All user-facing features integrate directly into **native Nikon on-camera menus** with power-cycle persistence (`0x0F0B`, CRC-8 protected) and are verified offline via real AArch64 **Unicorn CPU emulation** before packaging into SAPLUGIN v6 `.zplugin` files.

---

## Feature Overview & Verification Status

| Feature | Native On-Camera Menu Location | Capabilities | Verification Status |
| --- | --- | --- | --- |
| **Native Multi-Domain Bilingual UI Engine + Firmware Version Badge** (`fwver` + `menu_kit`) | `Setup Menu -> Firmware version (0x2EB)` + native rows across `Photo (0x01A)`, `Setup (0x297)`, `Camera Sounds (0x2D3)` | Renders `[CF] Z502 C1.03 Menu` on `0x2EB`; domain-isolated leaf sub-pages (`0x0BC`, `0x114`, `0x23F`, `0x2D5`), **automatic Simplified Chinese / English switching** via native `UI_TEXT_STORE_UTF8 (0x403FBBC8)` + stock CJK font (`face=2`, zero external font blobs), and `is_visible_fn` auto-hide | **English UI hardware-verified on C1.03; ZH_CN bilingual mode Unicorn-verified** |
| **Custom Electronic Shutter Sound** (`shutter_sound`) | `Setup Menu -> Camera sounds (0x2D3 -> 0x2D5)` | User-supplied SD card `.wav` only (**0 built-in audio presets**): `Stock (Nikon)` + up to **8 named SD card `.wav` files** (`A:\CUSTOM_SOUND\` or root `A:\`, lag-free UI-thread scan on a single clean menu page), **independent Shutter Volume (`Level 1–5`)**, **instant 1-shot live preview** (Silent-mode aware), 48 kHz stereo/mono + 8–96 kHz integer resampling, power-cycle persistence | **Hardware-verified on Z50II C1.03** |
| **C15 / C30 14-bit RAW Pre-Release Capture + Extended Burst (`V1.2`)** (`raw_precapture`) | `Photo Shooting Menu (0x01A -> 0x0BC)` directly under `RAW recording` | Two native controls: **`Pre-Release RAW`** (`ON (C15/C30 NEF)` outputs 15/30 fps 14-bit TicoRAW HE `.NEF` with full playback zoom previews & native ACR support; `OFF` restores stock JPEG immediately) + **`Pre-Release Burst`** (`Stock 0.3/0.5/1s` / `2x: C15 2s, C30 1.5s` / `Max: C15 3s, C30 2s`, C60/C120 untouched). Persisted across `0x0F0B` & `0x0F20`. | **A2 V1.1 core hardware-verified on C1.03; V1.2 extended burst & combo Unicorn-verified (`hardware_verified: false` pending hardware check)** |
| **In-Camera Still-JPEG Film Grain (`Nikon Zf` Algorithm)** (`film_grain`) | `Photo Shooting Menu (0x01A -> 0x0BC)` directly under `Set Picture Control (HLG)` | Two bilingual controls: **`Film Grain`** (`Off` / `1 (Subtle)` – `6 (Max)`) + **`Grain Size`** (`Small` 3×3 / `Medium` 5×5 / `Large` 9×9). Clean-room pure-integer silver-halide procedural maps + pre-baked `512×256` seamless twisted-torus (`twist_dx=192`) luma-only kernel with exact Zf `[32, 223]` shadow/highlight knees (`Y=0/255` invariant, `Cb/Cr` untouched). Hooks 5 verified still-JPEG callsites (`0x40E4B7B8`) while leaving `.NEF` RAW & Job 2 preview untouched. 0 B heap when Off, 64-pt anti-double-grain dedup, chunked D-cache maintenance, persisted in `Word4 (0x0F4B)`. | **⚠️ UNTESTED on real hardware (do not flash if you are a beginner); Unicorn + QEMU boot/menu verified, still-capture hook pending hardware test** |
| **Still-Photo Custom True Image Area** (`photo_crop`, *experimental standalone*) | `Photo Shooting Menu (0x01A -> 0x0BC)` (standalone `photo_crop` preset only; removed from `combo` in `v1.12.1-c103`) | Experimental ISP crop override (`XPan 65:24` / `2.39:1` / `4:5`). Removed from `combo` pending further camera research so stock still shooting stays 100% untouched. | **Experimental (standalone preset only; removed from default `combo`)** |
| **Smooth Battery Percentage & Voltage HUD** (`battery_pct`) | `Setup Menu (0x297 -> 0x2D5)` directly under `Battery info` | Replaces the 5-bar battery icon across all 4 modes (Photo/Video LCD & EVF) with EMA + hysteresis-smoothed **`Percent (%)`** (`85%`, `100%`) or live **`Voltage (V)`** (`7.8V`), with dark/light/warm theme & `<6.5V` red alert. Uses collision-free `TEXT_INIT` slots `298/299` (`0x12A/0x12B`). | **Upstream v18 core hardware-verified on C1.03; integrated combo build Unicorn-verified (`hardware_verified: false` pending final combo check)** |
| **Live Lens Focal Length & Focus Distance HUD** (`lens_hud`) | `Setup Menu (0x297 -> 0x2D5)` directly under `Battery HUD` | Displays live lens focal length (`50mm`, `16.5mm`) and focus distance (`0.35m`, `2.4m`, `INF`) from C1.03 shooting info RAM (`0x0A03413BB8`) via native `view 0x3B` HUD (`0x40428B74`). Persisted in `Word3 (0x0F2C)` bits `9..10`. | **Unicorn-verified (`hardware_verified: false` pending on-camera check)** |
| **True Video Aspect Crop + Black Viewfinder Mask** (`frame_guides`) | `Video Recording Menu (0x105 -> 0x114)` directly under `Video Bitrate` | Bilingual **`Video Aspect Crop`** menu (`Off` / `9:16 Vertical` / `2.39:1 Cinema` / `2.35:1 Scope` / `1:1 Square` / `4:5 Portrait`). Draws solid black letterbox/pillarbox mask bars + 1 px inner border strictly in **Video Live View** (`views 0x17/0x18`, never blacking out Photo mode), sets Wave521C hardware bitstream `confWin` (`pop+0xD0..0xDC` → regs `0x134`/`0x138`) for **both H.265 & H.264**, and syncs MP4/MOV Track-1 `tkhd` display width/height (`x19+0x518/+0x51C`). Persisted in `Word3 (0x0F2C)` bits `6..8`. | **Unicorn-verified (`hardware_verified: false` pending on-camera check)** |
| **On-Camera Real Shutter Count** (`fwver`) | `Setup Menu -> Firmware version (0x2EB)` | Calls Nikon's native EXIF `0x00A7` getter (`0x40E9190C(0x4905)`) to display total shutter releases (`[CF] Z502 C1.03 Menu \| SC:12345`) directly on the Firmware Version page. | **Unicorn-verified (`hardware_verified: false` pending on-camera check)** |
| **EXPEED 7 AI Subject-Detection Model Hot-Switch** (`ai_models`) | `Photo Shooting Menu (0x01A -> 0x0BC)` directly under `AF/MF subject detection options` | Two bilingual menus: **`Bird AF Model`** (`Stock` / `Optimized V4` / `V3` / `V2` / `V3 CAL`) + **`Other AF Models`** (`Stock` / `All optimized` / `Animal only` / `Airplane only` / `People + Vehicle`). Streams user-supplied `Z8M1`/raw `PCNNP` weights from `A:\AI_MODELS\` (or `A:\`) with CRC32 whitelist, `MTX_IPUSVC` lock, instant ROM rollback & `0x0F20` persistence (**0 bundled weights**). | **Unicorn-verified (`hardware_verified: false` pending on-camera check)** |
| **Multi-Face Priority AF & On-Camera VIP Face Registration** (`face_priority`, *experimental standalone*) | `Photo Shooting Menu (0x01A -> 0x0BC)` (standalone `face_priority` preset only; removed from `combo` in `v1.9.4-c103`) | **`Face Priority`** (`Off` / `Leftmost` / `Rightmost` / `Largest` / **`VIP Face`**) + **`VIP Face Enroll`** (`Z8L5` + `Z8FA` INT8 Re-ID). Paused from `combo` pending higher-res CV frame research so Nikon's native arrow-key face switching remains 100% unencumbered. | **Experimental (standalone preset only; removed from default `combo`)** |
| **Vertical / Rotated Video Recording Orientation** (`video_orient`) | `Video Recording Menu (0x105 -> 0x114)` directly under `Frame size/frame rate` | Bilingual **`Video Orientation`** menu (`Off` / `Auto (Gravity)` / `Vertical 90 CW` / `Vertical 270 CCW` / `Inverted 180`). Writes ISO 14496-12 / QuickTime Track-1 `tkhd` display rotation matrices at `0x40CF1E7C` using Nikon's live gravity posture trio (`0x40C8BFA0 -> 0x40C8BC4C -> 0x40E9C0C4`). Zero transcoding, works across all MP4/MOV codecs, persisted in `0x0F20` bits `8..10`. | **Unicorn-verified (`hardware_verified: false` pending on-camera check)** |
| **200 Hz Hardware Gyroscope + Auto Zero-Drift + `.MOV` Protobuf Embed / `.gcsv`** (`gyro_gcsv`) | `Video Recording Menu (0x105 -> 0x114)` directly under `Video Orientation` | 4-mode bilingual **`Gyroflow Data`** menu (`Off` / `Embed (.MOV)` / `Sidecar (.gcsv)` / `Both (.MOV+.gcsv)`). Wakes Z50II's hidden onboard **InvenSense `ICM-42605`** 200 Hz gyro FIFO (measured `200.67 Hz`, 0 drops, `INTF_CONFIG0=0x22`), auto-calibrates zero-drift bias, and non-destructively appends a standard **Gyroflow Protobuf (`gpmd`)** track to `.MOV`/`.MP4` (0 stock bytes modified; in-camera playback preserved; auto-detected by Gyroflow 1.7.1+) and/or `.gcsv` sidecar. Persisted in `0x0F20` bits `11..12`. | **200 Hz ICM-42605 capture & `.gcsv` hardware-verified on Z50II C1.03; auto zero-drift & `.MOV` Protobuf embed Unicorn-verified (`hardware_verified: false` pending on-camera check)** |
| **Custom H.265 / H.264 Video Bitrate Control** (`video_bitrate`) | `Video Recording Menu (0x105 -> 0x114)` directly under `Gyroflow Data` | 6-tier bilingual **`Video Bitrate`** menu (`Stock 1.0x` / `Low 0.5x` / `Light 0.75x` / `High 1.25x` / `Ultra 1.5x` / `Max 2.0x`). Hooks the unique Wave5 `VPU_EncOpen -> CheckEncOpenParam` site (`0x40C44D8C`) across all H.265 (10-bit N-Log/HLG/SDR, 8-bit) & H.264 modes with a 600 Mbps ceiling + automatic fail-safe stock rollback. Persisted in `Word3 (0x0F2C)` bits `0..2`. | **Unicorn-verified (`hardware_verified: false` pending on-camera check)** |

---

## Prebuilt Releases (Recommended Stable: `v1.12.2-c103`)

Every `.zplugin` under `releases/` is a pure differential SAPLUGIN v6 package containing **zero unmodified stock Nikon firmware bytes and zero third-party AI model weights** — built exclusively from clean-room `AGPL-3.0-or-later` source code in this repository:

- **[`releases/v1.13.0-c103-alpha/`](releases/v1.13.0-c103-alpha/RELEASE-README.md) (Pre-release / Experimental — ⚠️ UNTESTED ON REAL HARDWARE, DO NOT FLASH IF YOU ARE A BEGINNER)**:
  - `Z50II-C103-combo.zplugin` (`116,525 B`): Adds `film_grain` (Nikon Zf luma-only JPEG film grain persisted in `Word4`) and slims down `shutter_sound` (removes all built-in PCM presets and the `SD Sounds 6-14` submenu; up to 8 user SD `.wav` files on one clean page). **Only Unicorn emulation and QEMU boot/menu UI have been verified — the still-JPEG capture hook has NOT been tested on a real Z50II yet. Beginners must NOT flash; use stable `v1.12.2-c103`.**
- **[`releases/v1.12.2-c103/`](releases/v1.12.2-c103/RELEASE-README.md) (Recommended Stable — Deep Audit & Hardening Release, Clean 9-in-1)**:
  - `Z50II-C103-combo.zplugin` (`128,596 B`): Fixes Wave521C H.265/H.264 hardware `confWin` crop (`pop+0xD0..0xDC`), eliminates `0x2EB` vs `ai_other` slot collision (dedicated slots `294/295`), upgrades Gyroflow `.MOV/.MP4` embedder to `DCACHE_CIVAC` + 64-bit streaming box parser (unlimited clip length & EOF `moov`), limits black mask to Video Live View, adds atomic `ldaxr/stlxr` persistence & ZH→EN hot-switch fix (**16/16 Unicorn tests passing**).
- **[`releases/v1.12.1-c103/`](releases/v1.12.1-c103/RELEASE-README.md)**: Clean 9-in-1 with experimental `photo_crop` removed from `combo` (`Z50II-C103-combo.zplugin` `127,030 B`).
- **[`releases/v1.12.0-c103/`](releases/v1.12.0-c103/RELEASE-README.md)**: Experimental 10-in-1 with `photo_crop` (`Z50II-C103-combo.zplugin` `131,442 B`).
- **[`releases/v1.11.0-c103/`](releases/v1.11.0-c103/RELEASE-README.md)**: True Video Aspect Crop + Solid Black Viewfinder Mask (`Z50II-C103-combo.zplugin` `126,982 B`).
- **[`releases/v1.10.0-c103/`](releases/v1.10.0-c103/RELEASE-README.md)**: 9-in-1 Display & Instant-Boot Upgrade (`Z50II-C103-combo.zplugin` `126,101 B`).
- **[`releases/v1.9.4-c103/`](releases/v1.9.4-c103/RELEASE-README.md)**: Clean & Fast 7-in-1 (`Z50II-C103-combo.zplugin` `118,167 B`).
- **[`releases/v1.9.3-c103/`](releases/v1.9.3-c103/RELEASE-README.md)**: Instant Boot Hotfix + Experimental 8-in-1 (`Z50II-C103-combo.zplugin` `146,205 B`, `Z50II-C103-face_priority.zplugin` `38,378 B`).
- **[`releases/v1.9.2-c103/`](releases/v1.9.2-c103/RELEASE-README.md)**: Z8-Style Shoot-to-Enroll VIP Face Registration + Quality Gate (`Z50II-C103-combo.zplugin` `146,012 B`).
- **[`releases/v1.9.1-c103/`](releases/v1.9.1-c103/RELEASE-README.md)**: Anti-jitter 4-frame debounce + 18-frame cooldown + 30-frame manual arrow-key grace (`Z50II-C103-combo.zplugin` `145,690 B`).
- **[`releases/v1.9.0-c103/`](releases/v1.9.0-c103/RELEASE-README.md)**: Initial On-Camera VIP Face Registration & Recognition AF (`Z50II-C103-combo.zplugin` `145,370 B`).
- **[`releases/v1.8.1-c103/`](releases/v1.8.1-c103/RELEASE-README.md)**: Hardware-verified `SubjectSelectService` multi-face priority hotfix (`Z50II-C103-combo.zplugin` `128,290 B`).
- **[`releases/v1.8.0-c103/`](releases/v1.8.0-c103/RELEASE-README.md)**: Initial Hook A1 + hardware-verified 176×118 YUV444 `FACE_PROBE.BIN` probe (`Z50II-C103-combo.zplugin` `127,853 B`).
- **[`releases/v1.7.0-c103/`](releases/v1.7.0-c103/RELEASE-README.md)**: Custom H.265 / H.264 Video Bitrate Control (`0.5x–2.0x`, `Z50II-C103-combo.zplugin` `118,038 B`).
- **[`releases/v1.6.0-c103/`](releases/v1.6.0-c103/RELEASE-README.md)**: Full Gyroflow Suite (auto zero-drift + non-destructive `.MOV` Protobuf track embed, `Z50II-C103-combo.zplugin` `114,396 B`).
- **[`releases/v1.5.1-c103/`](releases/v1.5.1-c103/RELEASE-README.md)**: Hardware-verified 200.67 Hz `.gcsv` capture (`Z50II-C103-combo.zplugin` `104,484 B`).
- **[`releases/v1.5.0-c103/`](releases/v1.5.0-c103/RELEASE-README.md)**: Initial hidden `ICM-42605` 200 Hz gyro module + 23-item menu slot pool expansion.
- **[`releases/v1.4.1-c103/`](releases/v1.4.1-c103/RELEASE-README.md)**: On-camera hotfix (IPU pool bound `0x134C000` + dynamic SD AI model probing + 0 missing ZH_CN glyphs, `Z50II-C103-combo.zplugin` `97,726 B`).
- **[`releases/v1.4.0-c103/`](releases/v1.4.0-c103/RELEASE-README.md)**: Initial 5-in-1 with Vertical / Rotated Video Recording Orientation.
- **[`releases/v1.3.0-c103/`](releases/v1.3.0-c103/RELEASE-README.md)**: Full 4-in-1 with EXPEED 7 AI AF Model Live Hot-Switch (`Z50II-C103-combo.zplugin` `88,236 B`).
- **[`releases/v1.2.0-c103/`](releases/v1.2.0-c103/RELEASE-README.md)**: Bilingual Simplified Chinese / English Native Menus (`Z50II-C103-combo.zplugin` `76,340 B` + `Z50II-C103-shutter_sound.zplugin` `49,801 B`).
- **[`releases/v1.1.0-c103/`](releases/v1.1.0-c103/RELEASE-README.md)**: 256 KiB cave + `Word2 (0x0F20)` persistence + V1.2 `Pre-Release Burst` (`Stock / 2x / Max`), English menus (`Z50II-C103-combo.zplugin`, `74,892 B`).
- **[`releases/v1.0.0-c103/`](releases/v1.0.0-c103/RELEASE-README.md)**: Initial release (`Z50II-C103-shutter_sound.zplugin` `48,297 B` hardware-verified + `Z50II-C103-combo.zplugin` `70,508 B`).

---

## Flashing Tutorial & Safety Rules

> [!CAUTION]
> **READ EVERY WARNING BEFORE FLASHING!**
> 1. **Exact Firmware Version Required**: Only for **Nikon Z50II running stock Firmware C1.03**. Do NOT flash onto any other model or firmware version.
> 2. **NEVER Stack Plugins**: Flashing a new `.zplugin` on top of an already-active plugin can brick or hang the camera. **Always click `Revert` in ZFlashKit first** and confirm the camera returns to clean stock (`state=empty`) before flashing any new `.zplugin`.
> 3. **Full Battery**: Ensure battery charge is above 50% before flashing or reverting.
> 4. **Unplug USB Before Shooting**: While connected to a computer over USB/PTP (especially macOS), Nikon locks the shutter release. Always disconnect USB and power-cycle the camera before testing shooting or menus.
> 5. **At Your Own Risk**: Modifying SPI NOR flash carries inherent risk. See [NOTICE.md](NOTICE.md).

### Step-by-Step Flashing Guide (via ZFlashKit / SAPP)

1. **Check camera firmware version**: On your Z50II, open `Setup Menu -> Firmware version` and confirm it reads **`C 1.03`**.
2. **Prepare ZFlashKit**: Obtain the external flashing tool [ZFlashKit](https://github.com/AnyZcam/ZFlashKit) (`anyz.cam`) and prepare your camera's SAPP access following ZFlashKit's official instructions.
3. **Revert any previous patch (MANDATORY)**:
   - Connect your Z50II to ZFlashKit.
   - If any plugin is currently installed, click **`Revert`** first, wait for completion, and verify status is clean (`empty`).
4. **Flash `.zplugin`**:
   - Select `Z50II-C103-combo.zplugin` (9-in-1 full suite).
   - Verify its SHA-256 against [`releases/v1.12.2-c103/SHA256SUMS.txt`](releases/v1.12.2-c103/SHA256SUMS.txt).
   - Flash via ZFlashKit and wait until write & read-back verification finishes 100%.
5. **Disconnect & Reboot**:
   - Power off the camera, **unplug the USB cable**, and power it back on.
   - Open `Setup Menu -> Firmware version` — you should see **`[CF] Z502 C1.03 Menu`** at the bottom row.

### Using Custom SD Card Shutter WAVs

1. Create a folder named **`CUSTOM_SOUND`** in the root of your SD card (e.g., `SD:/CUSTOM_SOUND/`). *(If `CUSTOM_SOUND` does not exist or has no `.wav` files, the camera automatically falls back to scanning the SD card root.)*
2. Copy up to **8 standard PCM `.wav` files** into `CUSTOM_SOUND/`:
   - Supported formats: **16-bit uncompressed PCM (`audio_fmt=1`)**, **mono or stereo**, **8 kHz – 96 kHz** (automatically resampled to 48 kHz stereo in memory, up to ~1.02 seconds).
   - macOS AppleDouble hidden files (`._*.wav`) and subdirectories are automatically ignored.
   - Use short, clean ASCII filenames (e.g., `M11.wav`, `Hasselblad.wav`, `Nikon_F3.wav`) — the exact filename appears directly in the native Nikon menu!
3. On camera, open **`Setup Menu -> Camera sounds`**:
   - **`Shutter Sound`**: choose `Stock (Nikon)` (default; zero RAM/SD overhead) or any of your up to 8 SD card WAVs on one single page (instant preview plays on selection unless Silent photography is ON).
   - **`Shutter Volume`**: independent `Level 1` – `Level 5 (Max)` with instant preview.

### Using Pre-Release RAW & Battery HUD (`combo` build)

- **Pre-Release RAW**: Open `Photo Shooting Menu -> Pre-Release RAW` (right below `RAW recording`). Default is **`ON (C15/C30 NEF)`**. Switch release mode to **`C15`** or **`C30`** (with Custom Setting `d3` Pre-release burst enabled) to capture 14-bit HE `.NEF` files. Switch to **`OFF (Stock JPEG)`** anytime for stock JPEG bursts.
- **Battery HUD**: Smooth percentage (`85%`, `100%`) appears automatically on Photo & Video LCD/EVF. Open `Setup Menu -> Battery HUD` (right below `Battery info`) to switch between **`Percent (%)`** and **`Voltage (V)`**.
- **Persistence**: All settings (`Shutter Sound`, `Shutter Volume`, `Pre-Release RAW`, `Battery HUD`) are automatically saved when you turn the camera off normally (powered by Nikon's native `0x0F0B` save flow).

### Using VIP Face Registration (`combo` / `face_priority`)

> No model weights are bundled. Download `FACEMDL_A1A.BIN` (required) and `LAND5MDL.BIN` (recommended) yourself from [`YCX81/expeed7-models`](https://github.com/YCX81/expeed7-models) `optimized_models/arm64/`.

1. Copy them to `SD:/FACE_VIP/` (`SD:/AI_MODELS/` or the SD root also work).
2. Open `Photo Shooting Menu -> VIP Face Enroll -> Enroll VIP 1`, exit to Live View, frame the person cleanly, and **press the shutter to take a photo** (a beep confirms; repeat up to 3× per slot for different angles).
3. Set `Face Priority -> VIP Face`. Whenever a registered VIP is in frame, the AF box locks onto them (VIP 1 > VIP 2 > ...). Left/Right still overrides manually.
4. Optional desktop enrollment from photos: `python3 tools/z502_vip_enroll.py enroll --gallery VIP_GAL.BIN --model FACEMDL_A1A.BIN --slot 1 --photo face.jpg`.

### Returning to Stock / Recovery

- To uninstall cleanly: connect to ZFlashKit and click **`Revert`**.
- Because `z502-patch` never modifies the camera bootloader, recovery via ZFlashKit `Revert` remains available if you ever need to restore factory state.

---

## Architecture

```text
z502-patch/
├── patch.py                      CLI builder (--list / --check / --dry-run / --build / --preset)
├── firmware/z50ii_c103/          Layer 1: Z50II C1.03 verified anchors, menu catalog & layout
│   ├── package.json              Stock EG fingerprint (SHA-256) & cave layout
│   ├── symbols.py                Python-side verified addresses, hooks & UI metadata
│   ├── fw_api.h                  C-side header (unit-tested to match symbols.py)
│   └── menu_catalog.py           5 native parent menus + 4 isolated leaf sub-pages + 0x2EB
├── z502patch/                    Layer 2: Target-agnostic host builder & verifier
│   ├── image.py                  Dual-segment (.text/.rodata + .data) checked patch image
│   ├── hooks.py                  AArch64 BL encoders (`call_tail` & `direct_bl`)
│   ├── linker.py                 Freestanding clang + lld fixed-VA linker (-ffixed-x18, pure-RO)
│   ├── menu_gen.py               Data-driven native menu table & trampoline generator
│   ├── builder.py                Feature resolution, cave allocation & build pipeline
│   ├── verify.py                 Independent whitelist, branch & zplugin replay verifier
│   └── zplugin.py                SAPLUGIN v6 differential encoder & CRC-checked replay
├── runtime/                      Layer 3: Pure-RO freestanding camera runtime (zero libc)
│   ├── z502_gate.{c,h}           10 Hz CaptureService tick, ABI v3 state & boot/wake clear
│   ├── z502_persist.{c,h}        0x0F0B CRC-8 persistent settings storage
│   ├── z502_menu_kit.{c,h}       Generic multi-domain native Nikon menu & font engine
│   └── z502_fwver.{c,h}          Setup -> Firmware Version (0x2EB) status line
├── features/                     Layer 4: Modular declarative features
│   ├── audio/shutter_sound/      Custom Shutter Sound Pro (4 presets + 14 SD WAVs + Vol + Preview)
│   ├── photo/raw_precapture/     C15/C30 14-bit TicoRAW HE Pre-Release Capture + Photo Menu toggle
│   ├── display/battery_pct/      All-profile Smooth Battery %/V HUD + Setup Menu selector
│   └── ui/fwver/                 Firmware Version status line
├── tests/                        8 offline & Unicorn AArch64 emulation test suites
└── docs/reference/               Hardware verification records & reverse-engineering notes
```

---

## Building from Source

### Prerequisites

- Python 3.10+ (with `unicorn` and `capstone` for running the AArch64 emulation test suite)
- `clang` supporting `--target=aarch64-none-elf` (e.g., Apple Xcode Clang or LLVM)
- `rust-lld` or `ld.lld` (set `$Z502_LLD` if not on default `PATH`)
- Your own legally obtained stock Z50II C1.03 EG binary (`eg2295_0103d0.bi`, `80,017,781 B`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`). **Not supplied by this repo.**

### Commands

```bash
export Z502_STOCK_EG=/path/to/eg2295_0103d0.bi

# Inspect available features and presets
python3 patch.py --list

# Verify stock EG fingerprint and anchor pre-images
python3 patch.py --check

# Build the 3-in-1 unified combo .zplugin (Shutter Sound Pro + Pre-Release RAW + Battery HUD)
python3 patch.py --preset combo --build

# Or build individual presets: shutter_sound | raw_precapture | battery_pct | gate_only
python3 patch.py --preset shutter_sound --build

# Run the complete offline + Unicorn AArch64 test suite
python3 tests/test_framework.py
python3 tests/test_menu_catalog.py
python3 tests/test_menu_kit.py
python3 tests/test_shutter_sound.py
python3 tests/test_raw_precapture.py
python3 tests/test_battery_pct.py
python3 tests/test_gate_unicorn.py
python3 tests/test_loader.py
```

---

## Acknowledgements & Legal Notice

- Licensed under **`AGPL-3.0-or-later`** ([LICENSE](LICENSE)).
- Full compliance boundaries, anti-circumvention notice, and upstream acknowledgements (`Wayne-u/z52-patch`, `Z50IItset/z502-precapture-c103`, `AnyZcam/ZFlashKit`, `RdWing/z63patch`, `PIPA12344/z8-card-wav`, `QHXWL/zf-burst-precapture`, `Make-Z63-Great-Again/Z63-Ultra`, `Ran-ying`, `XinmiaoZhao/NikonFirmwarePatch`) are documented in **[NOTICE.md](NOTICE.md)**.
