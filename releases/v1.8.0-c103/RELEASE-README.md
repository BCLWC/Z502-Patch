# Release `v1.8.0-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's New in `v1.8.0-c103` — Multi-Face Priority AF Engine & Live CV Frame Probe (`face_priority`, VIP Face Registration Phase 1)

1. **Multi-Face Priority AF Selection Engine (Hook A1: `0x40FB8EB8 -> 0x40FC666C`)**:
   - Hooks `CvAlgorithmService -> CV_COMMIT_SELECTION` (`0x40FB8EB8`) directly after `SubjectSelectService` builds `SelectionList` (`0x0A03CF3EA0`) and before ranks are committed into `SubjectDb` (`*0x0A03CF5258`).
   - Adds **`人脸优先` / `Face Priority`** in **Photo Shooting Menu (`0x01A`)** directly under `Other AF Models`:
     - `关闭` (`Off`): Stock Nikon face selection (zero overhead).
     - `最左人脸` (`Leftmost Face`): Automatically locks primary AF onto the leftmost person in a multi-person frame.
     - `最右人脸` (`Rightmost Face`): Automatically locks primary AF onto the rightmost person.
     - `最大人脸` (`Largest Face`): Automatically locks primary AF onto the largest / closest face (`w * h`).
   - **Full Manual Override & Safety Invariants**:
     - Instantly yields whenever the user manually presses Left/Right on the multi-selector to switch faces (`SS_STATE + 0x159C == 2`).
     - Only re-ranks human subject categories (`FaceInd / BodyInd / HeadInd / LEyeInd / REyeInd`); Animals, Birds, Vehicles, and Airplanes pass through 100% untouched.
     - Strictly preserves EXPEED 7's `0x40FC666C` invariants (`count(rank==2) <= 1, count(rank==1) <= 2`) and allocates **0 bytes of heap** during normal AF operation.
   - Persisted in **`Word3 (0x0F2C)` bits `3..5`** (zero collision with `video_bitrate` bits `0..2`).
2. **One-Shot Live CV Frame Probe (`0x40FB8E20 -> 0x40FB8CE0`) — Preparing Phase 2 VIP Face Registration**:
   - Adds **`导出测试图` / `Face Frame Probe`** (`待机` / `记录一次` — `Idle` / `Capture Once`) directly beneath `人脸优先` (`Face Priority`).
   - When armed once, the next live CV frame after `CV_FRAME_INVAL (0x40FB8CE0)` snapshots the 3-plane CV input buffer (`*(cv_in + 0x88)`) and top-2 detected face bounding boxes into memory; the 10 Hz `CaptureService` thread safely writes **`A:\FACE_PROBE.BIN`** (`ZFP1` 48-byte header + 3 raw planes) to SD and auto-disarms.
   - This probe verifies the exact live CV pixel layout & dimensions on real Z50II C1.03 hardware so Phase 2 (`v1.9.0-c103`: `LAND5.BIN` + `FACEA1A.BIN` + 8-person `FACEGAL2.BIN` VIP Face Registration) locks in cleanly on the first try!
3. **Zero Missing Chinese Glyphs Across All 13 Native Menus** (`PASS 6` verified; all 9 Unicorn & framework regression suites passing).

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `127,853 B` | `e8f29a0012493c04f7f76d0ac12f209b4200fab243cfcae49dd08ac56906941e` | **Full 8-in-1 + Clean ZH/EN Menus (13 native items)** (Shutter Sound Pro + C15/C30 RAW Pre-Release & Burst + Smooth Battery %/V HUD + Dynamic EXPEED 7 AI AF Models + **Multi-Face Priority AF & CV Probe** + Video Orientation + Gyroflow 200 Hz `.MOV`/`.gcsv` + Video Bitrate Control) |
| `Z50II-C103-face_priority.zplugin` | `20,171 B` | `32d62bb67263e4f73aabcb499039b8f4173b417cecfaa95a4011989e83fa7f16` | **Standalone Multi-Face Priority AF & Live CV Frame Probe** |

## Flashing & On-Camera Verification Steps

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.8.0-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, and power back on before testing.
3. Open **Photo Shooting Menu -> `人脸优先` (`Face Priority`)**: set to **`最左人脸` (`Leftmost Face`)** or **`最右人脸` (`Rightmost Face`)**, point at 2+ faces (or 2 portraits on screen) with People subject detection enabled, and verify the primary AF box automatically locks onto the selected side (and still lets you press Left/Right on the multi-selector to switch manually!).
4. *(Optional, for Phase 2 VIP Face Registration)*: Open **`导出测试图` (`Face Frame Probe`) -> `记录一次` (`Capture Once`)**, exit menu to Live View pointing at 1–2 faces for 2 seconds, then power off and inspect **`FACE_PROBE.BIN`** in the root of your SD card.
