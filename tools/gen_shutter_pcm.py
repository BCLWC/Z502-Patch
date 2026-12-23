#!/usr/bin/env python3
"""Generate built-in 48 kHz 16-bit stereo PCM shutter sound presets for Z50II C1.03.

Each preset is 7,712 bytes (1,928 stereo frames, ~40.17 ms), matching the EXPEED 7
dynamic shutter slot format and short enough for C15/C30 burst playback without buildup.

Can also ingest custom user WAV files via --leica/--dslr/--film.
"""
from __future__ import annotations

import argparse
import math
import random
import struct
import wave
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_HEADER = ROOT / "features" / "audio" / "shutter_sound" / "shutter_pcm.h"

SAMPLE_RATE = 48_000
CHANNELS = 2
FRAMES = 1_928
PCM_BYTES = FRAMES * CHANNELS * 2  # 7,712 B


def _clamp16(v: float) -> int:
    iv = int(round(v))
    return -32768 if iv < -32768 else (32767 if iv > 32767 else iv)


def _finalize_mono(buf: list[float], peak: float = 0.94) -> bytes:
    """Remove DC offset, apply short tail fade-out, normalize, and pack stereo PCM16LE."""
    mean = sum(buf) / len(buf)
    buf = [x - mean for x in buf]
    # Smooth 4 ms fade-out at end to prevent speaker pop
    fade_n = min(192, len(buf) // 4)
    for i in range(fade_n):
        buf[len(buf) - 1 - i] *= (i / fade_n)
    mx = max((abs(x) for x in buf), default=1.0)
    scale = (32767.0 * peak) / mx if mx > 1e-9 else 0.0
    out = bytearray(PCM_BYTES)
    for i, x in enumerate(buf[:FRAMES]):
        s = _clamp16(x * scale)
        struct.pack_into("<hh", out, i * 4, s, s)
    return bytes(out)


def synth_leica_m() -> bytes:
    """Preset 1: Leica M — warm, damped mechanical cloth-curtain 'thwip-tock'."""
    rng = random.Random(0x5A503201)
    buf = [0.0] * FRAMES
    lp1 = 0.0
    for i in range(FRAMES):
        t = i / SAMPLE_RATE
        # Soft cloth-curtain release transient at 0 ms + warm brass body thump (~420 Hz / 1.1 kHz)
        env1 = math.exp(-t / 0.0055)
        n = rng.uniform(-1.0, 1.0)
        lp1 = 0.72 * lp1 + 0.28 * n
        s1 = env1 * (0.55 * math.sin(2.0 * math.pi * 430.0 * t)
                     + 0.35 * math.sin(2.0 * math.pi * 1180.0 * t)
                     + 0.40 * lp1)
        # Second curtain damped latch at 16 ms
        s2 = 0.0
        if t >= 0.016:
            dt = t - 0.016
            env2 = math.exp(-dt / 0.0065)
            s2 = env2 * (0.48 * math.sin(2.0 * math.pi * 560.0 * dt)
                         + 0.25 * math.sin(2.0 * math.pi * 1520.0 * dt)
                         + 0.25 * lp1)
        buf[i] = s1 + s2
    return _finalize_mono(buf, peak=0.92)


def synth_mech_dslr() -> bytes:
    """Preset 2: Mech DSLR — punchy mirror slap + crisp dual-curtain 'ka-chak'."""
    rng = random.Random(0x5A503202)
    buf = [0.0] * FRAMES
    prev = 0.0
    for i in range(FRAMES):
        t = i / SAMPLE_RATE
        n = rng.uniform(-1.0, 1.0)
        hp = n - 0.65 * prev
        prev = n
        # Sharp mirror slap at 0 ms (strong low-mid body + bright metallic snap)
        e1 = math.exp(-t / 0.0042)
        s1 = e1 * (0.75 * math.sin(2.0 * math.pi * 290.0 * t)
                   + 0.55 * math.sin(2.0 * math.pi * 1850.0 * t)
                   + 0.45 * math.sin(2.0 * math.pi * 3400.0 * t)
                   + 0.65 * hp)
        # Curtain return snap at 18 ms
        s2 = 0.0
        if t >= 0.018:
            dt = t - 0.018
            e2 = math.exp(-dt / 0.0050)
            s2 = e2 * (0.65 * math.sin(2.0 * math.pi * 360.0 * dt)
                       + 0.50 * math.sin(2.0 * math.pi * 2350.0 * dt)
                       + 0.55 * hp)
        buf[i] = s1 + s2
    return _finalize_mono(buf, peak=0.96)


def synth_film_click() -> bytes:
    """Preset 3: Film Click — crisp, high-definition metallic rangefinder leaf-shutter 'snick'."""
    rng = random.Random(0x5A503203)
    buf = [0.0] * FRAMES
    prev = 0.0
    for i in range(FRAMES):
        t = i / SAMPLE_RATE
        n = rng.uniform(-1.0, 1.0)
        hp = n - 0.80 * prev
        prev = n
        # Fast metallic click at 0 ms (bright 2.8 kHz + 4.9 kHz chime)
        e1 = math.exp(-t / 0.0026)
        s1 = e1 * (0.60 * math.sin(2.0 * math.pi * 2850.0 * t)
                   + 0.45 * math.sin(2.0 * math.pi * 4900.0 * t)
                   + 0.30 * math.sin(2.0 * math.pi * 1250.0 * t)
                   + 0.70 * hp)
        # Crisp metallic escapement click at 11 ms
        s2 = 0.0
        if t >= 0.011:
            dt = t - 0.011
            e2 = math.exp(-dt / 0.0032)
            s2 = e2 * (0.55 * math.sin(2.0 * math.pi * 3300.0 * dt)
                       + 0.35 * math.sin(2.0 * math.pi * 5600.0 * dt)
                       + 0.45 * hp)
        buf[i] = s1 + s2
    return _finalize_mono(buf, peak=0.95)


def load_wav_as_pcm(path: Path) -> bytes:
    """Load an uncompressed WAV, resample linearly to 48 kHz stereo PCM16, pad/trim to 7,712 B."""
    with wave.open(str(path), "rb") as wf:
        ch, sw, sr, nf, comp = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes(), wf.getcomptype()
        if comp != "NONE" or sw not in (1, 2):
            raise ValueError(f"{path}: only uncompressed 8/16-bit PCM WAV supported")
        raw = wf.readframes(nf)
    stride = ch * sw
    src: list[tuple[float, float]] = []
    for i in range(len(raw) // stride):
        off = i * stride
        if sw == 1:
            l = (raw[off] - 128.0) / 128.0
            r = (raw[off + 1] - 128.0) / 128.0 if ch >= 2 else l
        else:
            l = struct.unpack_from("<h", raw, off)[0] / 32768.0
            r = struct.unpack_from("<h", raw, off + 2)[0] / 32768.0 if ch >= 2 else l
        src.append((l, r))
    if not src:
        raise ValueError(f"{path}: empty WAV")
    out = bytearray(PCM_BYTES)
    ratio = sr / SAMPLE_RATE
    for i in range(FRAMES):
        pos = i * ratio
        idx = int(pos)
        if idx >= len(src):
            l = r = 0.0
        else:
            frac = pos - idx
            l0, r0 = src[idx]
            l1, r1 = src[min(idx + 1, len(src) - 1)]
            l = l0 + (l1 - l0) * frac
            r = r0 + (r1 - r0) * frac
        struct.pack_into("<hh", out, i * 4, _clamp16(l * 32767.0), _clamp16(r * 32767.0))
    return bytes(out)


def emit_header(presets: list[tuple[str, str, bytes]], out_path: Path) -> None:
    lines = [
        "/* Auto-generated by tools/gen_shutter_pcm.py — do not edit manually. */",
        "#ifndef Z502_SHUTTER_PCM_H",
        "#define Z502_SHUTTER_PCM_H",
        "",
        f"#define Z502_SHUTTER_PCM_RATE     {SAMPLE_RATE}u",
        f"#define Z502_SHUTTER_PCM_FRAMES   {FRAMES}u",
        f"#define Z502_SHUTTER_PCM_BYTES    {PCM_BYTES}u",
        f"#define Z502_SHUTTER_PRESET_COUNT {len(presets)}u",
        "",
    ]
    for macro, _sym, blob in presets:
        crc = zlib.crc32(blob) & 0xFFFFFFFF
        lines.append(f"#define Z502_SHUTTER_CRC_{macro:<8s} 0x{crc:08X}u")
    lines.append("")
    for macro, sym, blob in presets:
        assert len(blob) == PCM_BYTES
        lines.append(f"/* Preset: {macro} ({len(blob)} B, 48 kHz stereo PCM16LE) */")
        lines.append(f"_Alignas(16) static const unsigned char {sym}[{PCM_BYTES}] = {{")
        for off in range(0, len(blob), 16):
            chunk = ", ".join(f"0x{b:02X}u" for b in blob[off:off + 16])
            lines.append(f"    {chunk},")
        lines.append("};")
        lines.append("")
    lines.append("static const unsigned char * const k_z502_shutter_presets[Z502_SHUTTER_PRESET_COUNT] = {")
    for _macro, sym, _blob in presets:
        lines.append(f"    {sym},")
    lines.append("};")
    lines.append("")
    lines.append("#endif /* Z502_SHUTTER_PCM_H */")
    lines.append("")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines))
    for macro, _sym, blob in presets:
        crc = zlib.crc32(blob) & 0xFFFFFFFF
        print(f"  {macro:6s}: {len(blob)} B, crc32=0x{crc:08X}")
    print(f"Wrote {out_path}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--leica", type=Path, help="optional custom WAV for preset 1 (Leica)")
    ap.add_argument("--dslr", type=Path, help="optional custom WAV for preset 2 (DSLR)")
    ap.add_argument("--film", type=Path, help="optional custom WAV for preset 3 (Film)")
    ap.add_argument("--out", type=Path, default=OUT_HEADER)
    args = ap.parse_args()
    p1 = load_wav_as_pcm(args.leica) if args.leica else synth_leica_m()
    p2 = load_wav_as_pcm(args.dslr) if args.dslr else synth_mech_dslr()
    p3 = load_wav_as_pcm(args.film) if args.film else synth_film_click()
    emit_header([
        ("LEICA", "k_z502_shutter_pcm_leica", p1),
        ("DSLR", "k_z502_shutter_pcm_dslr", p2),
        ("FILM", "k_z502_shutter_pcm_film", p3),
    ], args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
