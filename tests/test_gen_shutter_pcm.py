#!/usr/bin/env python3
"""Offline unit tests for built-in shutter PCM loudness matching helpers."""
from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import gen_shutter_pcm as gen  # noqa: E402


def _sine_pcm(freq: float, amp: float, frames: int) -> bytes:
    out = bytearray(frames * 4)
    for i in range(frames):
        val = int(round(math.sin(2.0 * math.pi * freq * i / gen.SAMPLE_RATE) * amp * 32767.0))
        struct.pack_into("<hh", out, i * 4, val, val)
    return bytes(out)


def _peak(pcm: bytes) -> float:
    mx = 0
    for off in range(0, len(pcm), 2):
        v = abs(struct.unpack_from("<h", pcm, off)[0])
        mx = max(mx, v)
    return mx / 32768.0


def main() -> int:
    full_sine = _sine_pcm(1000.0, 1.0, 480)
    rms, peak_block = gen._pcm_loudness(full_sine)
    assert abs(rms - (-3.01)) < 0.05, rms
    assert abs(peak_block - (-3.01)) < 0.05, peak_block

    silent = gen._pcm_loudness(b"\x00" * 1920)
    assert silent == (-120.0, -120.0), silent

    loud = _sine_pcm(1000.0, 0.8, 480)
    limited = gen._soft_limit_pcm(loud, 6.0, 0.5, 0.985)
    assert len(limited) == len(loud)
    assert _peak(limited) <= 0.986, _peak(limited)
    lrms, _ = gen._pcm_loudness(limited)
    in_rms, _ = gen._pcm_loudness(loud)
    assert lrms > in_rms, (lrms, in_rms)

    ref = _sine_pcm(430.0, 0.7, 1920)
    leica = gen.synth_leica_m()
    matched = gen.match_pcm_loudness(leica, ref)
    assert len(matched) == len(leica) == 7712, (len(matched), len(leica))
    assert _peak(matched) <= 0.986, _peak(matched)
    ref_rms, ref_peak = gen._pcm_loudness(ref)
    out_rms, out_peak = gen._pcm_loudness(matched)
    assert abs(0.5 * (out_rms + out_peak) - 0.5 * (ref_rms + ref_peak)) < 0.2, (out_rms, out_peak, ref_rms, ref_peak)
    assert matched != leica

    print("PASS: shutter PCM loudness metrics, soft limiter and Leica matching helpers OK")
    print("GEN SHUTTER PCM TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())