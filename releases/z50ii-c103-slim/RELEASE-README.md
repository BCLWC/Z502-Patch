# Z50II-C103-slim — Z50II Plugin Slim Build

> **Target**: Nikon Z50II stock firmware **C1.03**.
> **Package**: pure differential SAPLUGIN v6 artifact, built from clean-room `AGPL-3.0-or-later` source — contains no Nikon firmware bytes, keys, or third-party model weights.

## Artifact

- **File**: `Z50II-C103-slim.zplugin`
- **Size**: `91,305 B`
- **SHA-256**: `2de041e63bb71534961b60db522fa6ed8894eba7c8d0d566082f857b31539b7f`
- **Replay result SHA-256**: `096d596f74f8714e0bee4c8d7ec6bb8dc6447cf8276ae49c363cbe4a4ef7457e`
- **Payload**: `84,984 / 261,888 B` pure read-only, `19` hooks, `9` native bilingual menus

## Included Features

- `gate` + `fwver`: native menu gate, firmware page status badge and shutter count
- `shutter_sound`: custom electronic shutter sounds with trimmed, loudness-matched built-in presets, SD WAV scanning and shutter volume
- `force_es`: forced electronic shutter
- `high_speed_raw`: `(C15/C30)RAW Saving` and pre-release duration extension
- `battery_pct`: battery percentage / bars HUD
- `ai_models`: dynamic SD bird model scanning and other subject detection models

The experimental C60/C120 high-speed burst path was abandoned and is not included.

## Verification

- All 22 offline simulation tests passed, including the new shutter PCM generator and loudness checks; release audit passed with a byte-identical rebuilt package.
- Flashed over COM10 from a clean stock state via `check -> install -> status`; camera reported `archive=present`, `durable_phase=ACTIVE`, and the same forward SHA-256.
- User confirmed after power-off/restart on Z50II C1.03 on 2026-12-27 that menu display, trimmed built-in shutter sounds, loudness matching, electronic shutter volume levels, forced electronic shutter, and the rest of the slim suite work normally.

## Flashing Reminder

1. Confirm the camera runs **Z50II C1.03**.
2. Always revert any active plugin first; never stack `.zplugin` packages.
3. Keep battery above 50%, flash, power off, unplug USB, then power on and verify.