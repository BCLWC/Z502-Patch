# Release `v1.10.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.10.0-c103` — 9-in-1 Display & Instant-Boot Upgrade

1. **Viewfinder / Live View Aspect Ratio Frame Guides (`frame_guides`)**:
   - New bilingual menu **`Frame Guides` / `构图参考线`** in `Video Recording Menu (0x105 -> 0x114)`:
     `Off` / `9:16 Vertical` / `2.39:1 Cinema` / `2.35:1 Scope` / `1:1 Square` / `4:5 Portrait` (`关闭` / `9:16 竖屏` / `2.39:1 电影` / `2.35:1 宽屏` / `1:1 正方形` / `4:5 竖幅`).
   - Draws crisp 2 px aspect-ratio guides directly on Z50II's hardware OSD overlay (`0x4042B088` + `0x403FF198`) matching exact LCD & EVF active image areas (`0x448C22F8` / `0x448C2398`), automatically skipping Info display screens (`theme == 2`) and re-drawing cleanly across Rec-Frame flushes (`0x40422210`). Zero impact on recorded photos/videos. Persisted in `Word3 (0x0F2C)` bits `6..8`.
2. **Live Lens Focal Length & Focus Distance HUD (`lens_hud`)**:
   - New bilingual menu **`Lens Info HUD` / `镜头信息显示`** in `Setup Menu (0x297 -> 0x2D5)` right below `Battery HUD`:
     `Off` / `Focal Length (mm)` / `Focus Distance (m)` / `Focal + Distance` (`关闭` / `焦距 (mm)` / `对焦距离 (m)` / `焦距 + 距离`).
   - Reads live lens focal length (`0.1 mm`) and focus distance (`mm` + infinity flag `INF`) from verified C1.03 shooting info RAM (`0x0A03413BB8`) and formats them cleanly (`50mm`, `16.5mm`, `0.35m`, `2.4m`, `15m`, `INF`) via Nikon's native `view 0x3B` HUD slot (`0x40428B74 -> 0x4042B620`). Persisted in `Word3 (0x0F2C)` bits `9..10`.
3. **On-Camera Shutter Count Display (`fwver`)**:
   - Reads Nikon's native EXIF `0x00A7` Total Shutter Releases counter via `0x40E9190C(0x4905)` and displays it directly in `Setup Menu -> Firmware version (0x2EB)` as `[CF] Z502 C1.03 Menu | SC:<count>` (gracefully falls back if unavailable).
4. **Zero-Hitch Instant Boot for SD Shutter Sounds (`shutter_sound`)**:
   - Defers automatic boot-time SD card WAV catalog scan/load by `1.0 s` (`10` ticks) so Live View and menus come up immediately at stock speed even when an SD card `.wav` shutter sound is active.

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `126,101 B` | `4e38d062335cb8e3b976943c04af02a33816ee8b0a783c777b223bb5d4bb5827` | **Full 9-in-1 + Shutter Count + Lens HUD + Frame Guides + Instant Boot** (13 bilingual menus, 27 hooks, 0 missing ZH_CN glyphs) |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.10.0-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, then power back on before testing.
