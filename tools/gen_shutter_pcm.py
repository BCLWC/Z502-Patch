#!/usr/bin/env python3
"""Generate built-in 48 kHz 16-bit stereo PCM shutter sound presets for Z50II C1.03.

The Nikon Z8 electronic shutter A preset uses the verified 40 ms rebuilt clip
(1,920 stereo frames, 7,680 B PCM). The synthesized Leica M clip is 7,712 bytes
(1,928 stereo frames, ~40.17 ms). Both stay 192-byte DMA aligned, and the Leica
preset loudness is matched to the Z8 A preset with soft limiting so both stay
balanced at the shared electronic shutter volume setting.

Can also ingest custom user WAV files via --z8a/--leica.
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
DMA_ALIGN = 192
DEFAULT_Z8A_WAV = Path(r"D:\0_prj\prj_Z502Firmware\Z8_sounds\Z8_shutter_40ms_rebuild_gaps.wav")
Z8A_MAX_MS = 40
Z8A_MAX_FRAMES = SAMPLE_RATE * Z8A_MAX_MS // 1000
Z8A_FADE_MS = 2.0
LOUDNESS_BLOCK_MS = 10.0
LEICA_LIMIT_THRESHOLD = 0.5
LEICA_LIMIT_CEILING = 0.985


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
    """Preset 2: Leica M — warm, damped mechanical cloth-curtain 'thwip-tock'."""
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


def load_wav_as_pcm(path: Path, *, keep_full: bool = False) -> bytes:
    """Load an uncompressed WAV and resample linearly to 48 kHz stereo PCM16.

    keep_full=False pads/trims to 7,712 B (legacy short presets).
    keep_full=True keeps the whole clip and pads to 192-byte DMA alignment.
    """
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
    ratio = sr / SAMPLE_RATE
    frames_out = FRAMES if not keep_full else max(1, int(round(len(src) / ratio)))
    raw_bytes = frames_out * CHANNELS * 2
    if keep_full:
        aligned = (raw_bytes + DMA_ALIGN - 1) // DMA_ALIGN * DMA_ALIGN
    else:
        aligned = PCM_BYTES
        frames_out = FRAMES
    out = bytearray(aligned)
    for i in range(frames_out):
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


def trim_pcm16le(pcm: bytes, max_frames: int, fade_ms: float) -> bytes:
    """Cap stereo PCM16LE to max_frames and fade the tail to avoid a cutoff pop."""
    max_bytes = max_frames * CHANNELS * 2
    if len(pcm) <= max_bytes:
        return pcm
    buf = bytearray(pcm[:max_bytes])
    fade_frames = min(int(round(SAMPLE_RATE * fade_ms / 1000.0)), max_frames)
    if fade_frames > 1:
        for i in range(fade_frames):
            frame = max_frames - fade_frames + i
            gain = (fade_frames - 1 - i) / (fade_frames - 1)
            for ch in range(CHANNELS):
                off = frame * CHANNELS * 2 + ch * 2
                val = struct.unpack_from("<h", buf, off)[0]
                struct.pack_into("<h", buf, off, _clamp16(val * gain))
    return bytes(buf)


def _pcm_loudness(pcm: bytes) -> tuple[float, float]:
    """Return whole-clip RMS dBFS and loudest 10 ms window RMS dBFS for stereo PCM16LE."""
    frames = len(pcm) // 4
    mono = [struct.unpack_from("<h", pcm, i * 4)[0] / 32768.0 for i in range(frames)]
    if not mono:
        return -120.0, -120.0
    rms = math.sqrt(sum(x * x for x in mono) / len(mono))
    block = max(1, int(round(SAMPLE_RATE * LOUDNESS_BLOCK_MS / 1000.0)))
    peak_block = 0.0
    for start in range(0, len(mono), block):
        seg = mono[start:start + block]
        if not seg:
            break
        seg_rms = math.sqrt(sum(x * x for x in seg) / len(seg))
        if seg_rms > peak_block:
            peak_block = seg_rms
    return 20.0 * math.log10(max(rms, 1e-6)), 20.0 * math.log10(max(peak_block, 1e-6))


def _soft_limit_pcm(pcm: bytes, gain_db: float, threshold: float, ceiling: float) -> bytes:
    """Apply linear gain then a smooth tanh soft limiter so peaks stay below ceiling."""
    gain = 10.0 ** (gain_db / 20.0)
    out = bytearray(len(pcm))
    for off in range(0, len(pcm), 4):
        for ch in range(CHANNELS):
            raw = struct.unpack_from("<h", pcm, off + ch * 2)[0] / 32768.0
            val = raw * gain
            mag = abs(val)
            if mag > threshold:
                span = ceiling - threshold
                val = math.copysign(threshold + span * math.tanh((mag - threshold) / span), val)
            struct.pack_into("<h", out, off + ch * 2, _clamp16(val * 32767.0))
    return bytes(out)


def match_pcm_loudness(pcm: bytes, reference: bytes) -> bytes:
    """Soft-limit a preset so the mean of RMS and 10 ms peak loudness matches the reference."""
    ref_rms, ref_peak = _pcm_loudness(reference)
    target = 0.5 * (ref_rms + ref_peak)
    lo, hi = 0.0, 12.0
    best = pcm
    for _ in range(32):
        mid = 0.5 * (lo + hi)
        candidate = _soft_limit_pcm(pcm, mid, LEICA_LIMIT_THRESHOLD, LEICA_LIMIT_CEILING)
        rms, peak = _pcm_loudness(candidate)
        score = 0.5 * (rms + peak)
        best = candidate
        if score < target:
            lo = mid
        else:
            hi = mid
    out_rms, out_peak = _pcm_loudness(best)
    print(
        f"  loudness match: Leica RMS {out_rms:.2f} dBFS, 10 ms peak {out_peak:.2f} dBFS; "
        f"Z8 A RMS {ref_rms:.2f} dBFS, 10 ms peak {ref_peak:.2f} dBFS"
    )
    return best


def emit_header(presets: list[tuple[str, str, bytes]], out_path: Path) -> None:
    max_bytes = max(len(blob) for _m, _s, blob in presets)
    lines = [
        "/* Auto-generated by tools/gen_shutter_pcm.py -- do not edit manually. */",
        "#ifndef Z502_SHUTTER_PCM_H",
        "#define Z502_SHUTTER_PCM_H",
        "",
        f"#define Z502_SHUTTER_PCM_RATE     {SAMPLE_RATE}u",
        f"#define Z502_SHUTTER_PCM_FRAMES   {FRAMES}u",
        f"#define Z502_SHUTTER_PCM_BYTES    {PCM_BYTES}u",
        f"#define Z502_SHUTTER_PRESET_MAX_BYTES {max_bytes}u",
        f"#define Z502_SHUTTER_PRESET_COUNT {len(presets)}u",
        "",
    ]
    for macro, _sym, blob in presets:
        crc = zlib.crc32(blob) & 0xFFFFFFFF
        lines.append(f"#define Z502_SHUTTER_CRC_{macro:<8s} 0x{crc:08X}u")
        lines.append(f"#define Z502_SHUTTER_BYTES_{macro:<6s} {len(blob)}u")
    lines.append("")
    for macro, sym, blob in presets:
        lines.append(f"/* Preset: {macro} ({len(blob)} B, 48 kHz stereo PCM16LE) */")
        lines.append(f"_Alignas(16) static const unsigned char {sym}[{len(blob)}] = {{")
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
    lines.append("static const unsigned int k_z502_shutter_preset_bytes[Z502_SHUTTER_PRESET_COUNT] = {")
    for macro, _sym, blob in presets:
        lines.append(f"    Z502_SHUTTER_BYTES_{macro},")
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
    ap.add_argument("--z8a", type=Path, default=DEFAULT_Z8A_WAV, help="WAV for preset 1 (Nikon Z8 shutter A)")
    ap.add_argument("--leica", type=Path, help="optional custom WAV for preset 2 (Leica M)")
    ap.add_argument("--out", type=Path, default=OUT_HEADER)
    args = ap.parse_args()
    if not args.z8a.is_file():
        raise SystemExit(f"Z8 shutter A WAV not found: {args.z8a}")
    p1 = trim_pcm16le(load_wav_as_pcm(args.z8a, keep_full=True), Z8A_MAX_FRAMES, Z8A_FADE_MS)
    p2 = load_wav_as_pcm(args.leica) if args.leica else match_pcm_loudness(synth_leica_m(), p1)
    emit_header([
        ("Z8A", "k_z502_shutter_pcm_z8a", p1),
        ("LEICA", "k_z502_shutter_pcm_leica", p2),
    ], args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
