# Release `v1.9.1-c103` — Nikon Z50II (Firmware C1.03)

> **Target**: Nikon Z50II running stock Firmware **C1.03** (`eg2295_0103d0.bi`, SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`).
> **Pure differential SAPLUGIN v6 packages**: **0 unmodified stock Nikon firmware bytes**, **0 encryption keys**, **0 third-party AI model weights**.

## What's Fixed in `v1.9.1-c103` — Anti-Jitter Stability & Reliable Manual Arrow-Key Switching (`face_priority`)

Based directly on real Z50II C1.03 on-camera testing:

1. **Eliminated AF Box Floating / Rapid Re-Switching ("发飘")**:
   - Added **4-frame consecutive stability debounce** (`cand_streak >= 4`): a new winning face must hold for 4 consecutive frames before triggering a primary switch, eliminating 1-frame detection glitches.
   - Added **18-frame post-switch cooldown** (~0.3–0.5 s): stops re-injecting `SS_STATE+0x1564 = 2` at 60 fps while `CvAlgorithmService` is still committing the previous switch.
   - Upgraded hysteresis from fixed `8` to **proportional margins**: **5% of frame width** (`coord_w / 20`) for Leftmost/Rightmost and **+20% area** (`cur_area / 5`) for Largest Face.
2. **Fixed Manual Left/Right Arrow-Key Switch Sometimes Being Ignored**:
   - Root cause: on Frame `N+1` (16 ms after pressing the arrow key), Nikon's `cur_pri_gid` (`SS_STATE+0x1C08`) had not yet updated to the newly chosen `manual_gid`, causing `v1.9.0` to immediately clear `manual_gid` and pull the focus box back!
   - Fix: added a **30-frame catch-up grace window** (`manual_grace = 30`, ~0.5–1.0 s) on every arrow-key press + **15-frame brief-occlusion tolerance** (`manual_miss < 15`) once locked, so manual arrow-key face switching works 100% reliably and never fights your input.

## Packages

| File | Size | SHA-256 | Contents |
| --- | --- | --- | --- |
| `Z50II-C103-combo.zplugin` | `145,690 B` | `0d75fe050455bfcb5594d346ed96016230eb0944376f6a2799c052539c8de856` | **Full 8-in-1 + ZH/EN menus (13 native items, 28 hooks)** with anti-jitter & manual-switch hotfix |
| `Z50II-C103-face_priority.zplugin` | `38,007 B` | `01bb52c6d132f7f1bc53569ea4946156d1cd94d7ff1069ade683295ece532e64` | **Standalone multi-face priority + VIP face registration (Hotfix)** |

## Flashing Reminder

1. **Always click `Revert` in ZFlashKit first** before flashing `v1.9.1-c103` — **never stack `.zplugin` packages**.
2. Power off, **unplug USB**, then power back on before testing.
