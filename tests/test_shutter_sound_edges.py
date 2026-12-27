#!/usr/bin/env python3
r"""Edge-case Unicorn tests for Z50II shutter_sound SD scanner, WAV loader, DMA reader and periodic tick."""
from __future__ import annotations

import gc
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_shutter_sound import (  # noqa: E402
    ANCHOR_VA,
    build_wav,
    make_env,
    _read_cstr,
)
from z502patch import builder, zplugin  # noqa: E402


def riff(body: bytes) -> bytes:
    return b"RIFF" + struct.pack("<I", len(body)) + body


def chunk(cid: bytes, declared: int, payload: bytes = b"", pad: bool | None = None) -> bytes:
    if pad is None:
        pad = bool(declared & 1)
    out = cid + struct.pack("<I", declared) + payload
    if pad:
        out += b"\x00"
    return out


def fmt_body(audio_fmt: int = 1, channels: int = 2, rate: int = 48000,
             bits: int = 16) -> bytes:
    block = channels * (bits // 8)
    return struct.pack("<HHIIHH", audio_fmt, channels, rate, rate * block, block, bits)


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="shutter_sound", out_dir=Path(td), dry_run=False)
        zbytes = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(zbytes, stock)

    def new_env(dirs=None, files=None, **kwargs):
        return make_env(candidate, manifest, vfs_dirs=dirs, vfs_files=files, **kwargs)

    def load_status(payload: bytes, name: str = "Bad.wav") -> tuple[int, dict]:
        files = {f"A:\\{name}": payload} if payload is not None else {}
        env = new_env(dirs={"A:\\": [(name, False)]}, files=files)
        env["tick"](1)
        env["set_mode"](3, 1)
        anc = env["anchor"]()
        status = anc["sd_status"]
        slots = env["slots"]()
        ram_va = anc["ram_va"]
        uc = env["uc"]
        del env
        gc.collect()
        return status, {"slots": slots, "ram_va": ram_va, "uc": uc}

    pcm600 = struct.pack("<hh", 1200, -2400) * 150
    fmt16 = fmt_body()
    fmt_chunk = chunk(b"fmt ", 16, fmt16)
    data_chunk = chunk(b"data", len(pcm600), pcm600)

    bad_cases = {
        "short RIFF": b"RIFF",
        "bad RIFF magic": b"RIFX" + struct.pack("<I", 4) + b"WAVE",
        "bad WAVE tag": b"RIFF" + struct.pack("<I", 4) + b"AVI ",
        "no chunk bytes": riff(b"WAVE"),
        "fmt size below 16": riff(b"WAVE" + b"fmt " + struct.pack("<I", 14) + fmt16[:14]),
        "fmt size above max": riff(b"WAVE" + b"fmt " + struct.pack("<I", 65553)),
        "fmt body truncated": riff(b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt16[:8]),
        "fmt extra above max": riff(b"WAVE" + b"fmt " + struct.pack("<I", 65553) + fmt16),
        "invalid audio format": build_wav(pcm600, audio_fmt=3),
        "invalid bits per sample": build_wav(pcm600, bits=8),
        "invalid channels": build_wav(pcm600, channels=3),
        "rate below range": build_wav(pcm600, rate=7999),
        "rate above range": build_wav(pcm600, rate=96001),
        "data before fmt": riff(b"WAVE" + data_chunk),
        "data size below 4": riff(b"WAVE" + fmt_chunk + chunk(b"data", 2, b"\x00\x00")),
        "unknown chunk above max": riff(b"WAVE" + fmt_chunk + chunk(b"JUNK", 70000)),
        "unknown chunk skip EOF": riff(b"WAVE" + fmt_chunk + b"JUNK" + struct.pack("<I", 10) + b"abc"),
        "fmt then EOF": riff(b"WAVE" + fmt_chunk),
        "data 4 bytes below min": riff(b"WAVE" + fmt_chunk + chunk(b"data", 4, b"\x00" * 4)),
        "stereo declared 12000 truncated 40": riff(
            b"WAVE" + fmt_chunk + b"data" + struct.pack("<I", 12000) + b"\x00" * 40
        ),
        "resampler declared 4000 truncated 12": riff(
            b"WAVE" + chunk(b"fmt ", 16, fmt_body(channels=2, rate=44100))
            + b"data" + struct.pack("<I", 4000) + b"\x00" * 12
        ),
        "thirty one junk chunks then no data": riff(
            b"WAVE" + fmt_chunk + (b"JUNK" + struct.pack("<I", 0)) * 31
        ),
    }
    for name, payload in bad_cases.items():
        status, info = load_status(payload)
        assert status == 4, f"{name}: expected BAD_WAV(4), got {status}"

    status, info = load_status(None)
    assert status == 3, f"missing file expected NOT_FOUND(3), got {status}"

    status, info = load_status(build_wav(b"\x00" * 64))
    assert status == 2 and info["slots"][0][1] == 192, (status, info["slots"])

    status, info = load_status(build_wav(b"\x00" * 67))
    assert status == 2 and info["slots"][0][1] == 192, (status, info["slots"])

    fmt18 = fmt16 + b"\xaa\xbb"
    status, info = load_status(riff(b"WAVE" + chunk(b"fmt ", 18, fmt18) + data_chunk))
    assert status == 2, status

    fmt19 = fmt16 + b"\xaa\xbb\xcc"
    status, info = load_status(riff(b"WAVE" + chunk(b"fmt ", 19, fmt19) + data_chunk))
    assert status == 2, status

    print("PASS 1: malformed WAV matrix and header/container edge branches fail closed or load")

    pcm_12000 = b"".join(
        struct.pack("<hh", (i * 17) % 12000 - 6000, -((i * 23) % 12000 - 6000))
        for i in range(1500)
    )
    env_stream = new_env(
        dirs={"A:\\CUSTOM_SOUND": [("Big.wav", False)]},
        files={"A:\\CUSTOM_SOUND\\Big.wav": build_wav(pcm_12000, rate=48000, channels=2)},
    )
    env_stream["tick"](1)
    env_stream["vol_pick"](2)
    env_stream["set_mode"](3, 1)
    anc = env_stream["anchor"]()
    assert anc["sd_status"] == 2 and anc["applied"] == 3, anc
    expected_len = ((len(pcm_12000) + 191) // 192) * 192
    pcm_va = anc["ram_va"] + 0x2700
    assert all(p == pcm_va and l == expected_len for p, l in env_stream["slots"]())
    assert bytes(env_stream["uc"].mem_read(pcm_va, len(pcm_12000))) == pcm_12000
    assert bytes(env_stream["uc"].mem_read(pcm_va + len(pcm_12000), expected_len - len(pcm_12000))) == b"\x00" * (expected_len - len(pcm_12000))
    del env_stream
    gc.collect()

    pcm_cap = b"".join(struct.pack("<hh", (i % 257) - 128, -((i % 251) - 125)) for i in range(50000))
    env_cap = new_env(
        dirs={"A:\\CUSTOM_SOUND": [("Cap.wav", False)]},
        files={"A:\\CUSTOM_SOUND\\Cap.wav": build_wav(pcm_cap, rate=48000, channels=2)},
    )
    env_cap["tick"](1)
    env_cap["vol_pick"](2)
    env_cap["set_mode"](3, 1)
    anc = env_cap["anchor"]()
    assert anc["sd_status"] == 2 and anc["applied"] == 3, anc
    cap_len = 196608
    assert env_cap["slots"]()[0][1] == cap_len and env_cap["anchor"]()["ram_va"] >= 0x0A17180000
    pcm_va = anc["ram_va"] + 0x2700
    assert bytes(env_cap["uc"].mem_read(pcm_va, cap_len)) == pcm_cap[:cap_len]
    del env_cap
    gc.collect()
    print("PASS 2: streaming WAV across 8 KiB DMA refills and 192 KiB PCM buffer cap")

    mono8k = struct.pack("<100h", *[(i * 31) % 2000 - 1000 for i in range(100)])
    env_8k = new_env(
        dirs={"A:\\": [("LowRate.wav", False)]},
        files={"A:\\LowRate.wav": build_wav(mono8k, rate=8000, channels=1)},
    )
    env_8k["tick"](1)
    env_8k["vol_pick"](2)
    env_8k["set_mode"](3, 1)
    anc = env_8k["anchor"]()
    assert anc["sd_status"] == 2 and anc["applied"] == 3, anc
    out_len = env_8k["slots"]()[0][1]
    assert out_len > 64 and out_len % 192 == 0, out_len
    pcm_va = anc["ram_va"] + 0x2700
    first_sample = struct.unpack("<h", mono8k[:2])[0]
    first_l, first_r = struct.unpack("<hh", env_8k["uc"].mem_read(pcm_va, 4))
    assert first_l == first_r == first_sample, (first_l, first_r, first_sample)
    for off in range(0, 64, 4):
        l, r = struct.unpack("<hh", env_8k["uc"].mem_read(pcm_va + off, 4))
        assert l == r
    del env_8k
    gc.collect()

    mono44 = struct.pack("<200h", *[(i * 13) % 3000 - 1500 for i in range(200)])
    env_m44 = new_env(
        dirs={"A:\\": [("Mono44.wav", False)]},
        files={"A:\\Mono44.wav": build_wav(mono44, rate=44100, channels=1)},
    )
    env_m44["tick"](1)
    env_m44["vol_pick"](2)
    env_m44["set_mode"](3, 1)
    anc = env_m44["anchor"]()
    assert anc["sd_status"] == 2 and anc["applied"] == 3, anc
    out_len = env_m44["slots"]()[0][1]
    assert out_len > 64 and out_len % 192 == 0
    first_l, first_r = struct.unpack("<hh", env_m44["uc"].mem_read(anc["ram_va"] + 0x2700, 4))
    assert first_l == first_r == (0 * 13) % 3000 - 1500
    del env_m44
    gc.collect()
    print("PASS 3: low-rate mono resampling covers large index steps and channel duplication")

    many_names = [
        "Zeta.wav", "Omega.wav", "Psi.wav", "Chi.wav", "Phi.wav", "Upsilon.wav",
        "Tau.wav", "Sigma.wav", "Rho.wav", "Pi.wav", "Omicron.wav", "Xi.wav",
        "Nu.wav", "Mu.wav", "Lambda.wav", "Kappa.wav", "Iota.wav", "Theta.wav",
        "Eta.wav", "Gamma.wav", "Epsilon.wav", "Delta.wav", "Beta.wav",
        "alpha.WAV", "alpha.wav", "._hidden.wav", "SUBDIR", "notes.txt", "bad*nm.wav",
    ]
    entries = []
    for nm in many_names:
        if nm == "SUBDIR":
            entries.append((nm, True))
        else:
            entries.append((nm, False))
    files_cat = {}
    for nm, is_d in entries:
        if not is_d and nm.lower().endswith(".wav") and not nm.startswith("._") and "*" not in nm:
            files_cat[f"A:\\CUSTOM_SOUND\\{nm}"] = build_wav(struct.pack("<hh", 10, -10) * 32)
    env_cat = new_env(dirs={"A:\\CUSTOM_SOUND": entries}, files=files_cat)
    env_cat["tick"](1)
    env_cat["menu_open"]()
    assert env_cat["menu_count"]() == 8 and env_cat["sd2_count"]() == 9
    expected14 = [
        "alpha", "Beta", "Chi", "Delta", "Epsilon", "Eta", "Gamma",
        "Iota", "Kappa", "Lambda", "Mu", "Nu", "Omega", "Omicron",
    ]
    for i, name in enumerate(expected14[:5]):
        assert env_cat["menu_opt"](3 + i) == name, (i, env_cat["menu_opt"](3 + i))
    for i, name in enumerate(expected14[5:]):
        assert env_cat["sd2_opt"](i) == name, (i, env_cat["sd2_opt"](i))
    del env_cat
    gc.collect()

    env_fb = new_env(
        dirs={"A:\\CUSTOM_SOUND": [("only.txt", False), ("DIR", True)], "A:\\": [("Rooty.wav", False)]},
        files={"A:\\Rooty.wav": build_wav(struct.pack("<hh", 100, -100) * 64)},
    )
    env_fb["tick"](1)
    env_fb["menu_open"]()
    assert env_fb["menu_count"]() == 4 and env_fb["menu_opt"](3) == "Rooty"
    env_fb["vol_pick"](2)
    env_fb["menu_pick"](3)
    env_fb["tick"](1)
    assert env_fb["anchor"]()["sd_status"] == 2 and env_fb["anchor"]()["applied"] == 3
    assert any(rec == "OPEN:A:\\Rooty.wav" for rec in env_fb["io_log"]), env_fb["io_log"][-8:]
    del env_fb
    gc.collect()
    print("PASS 4: catalog cap/sort/replacement, duplicates and empty custom dir root fallback")

    valid_pcm = struct.pack("<hh", 900, -900) * 100
    env_tick = new_env(
        dirs={"A:\\CUSTOM_SOUND": [("Tick.wav", False)]},
        files={"A:\\CUSTOM_SOUND\\Tick.wav": build_wav(valid_pcm, rate=48000, channels=2)},
    )
    env_tick["tick"](1)
    env_tick["vol_pick"](2)
    env_tick["set_mode"](3, 1)
    anc = env_tick["anchor"]()
    ram_va = anc["ram_va"]

    env_tick["set_keys"](0x00002000, 0x00002000)
    env_tick["w32"](ram_va + 0xD0, 3)
    env_tick["w32"](ram_va + 0x28, 1)
    env_tick["tick"](1)
    assert env_tick["r32"](ram_va + 0xD0) == 2
    assert (env_tick["anchor"]()["key_state"] & 0xFF) == 0, "sd_busy tick must skip hotkey polling"
    env_tick["w32"](ram_va + 0x28, 0)
    env_tick["tick"](1)
    assert env_tick["r32"](ram_va + 0xD0) == 1
    assert (env_tick["anchor"]()["key_state"] & 0xFF) == 1
    env_tick["set_keys"](0x00020000, 0)
    env_tick["tick"](1)
    assert (env_tick["anchor"]()["key_state"] & 0x1FF) == 0

    anchor_raw = env_tick["r32"](ANCHOR_VA + 0x20)
    vol_now = (anchor_raw >> 20) & 0xF
    new_vol = 2 if vol_now != 2 else 3
    env_tick["w32"](ANCHOR_VA + 0x20, (anchor_raw & ~(0xF << 20)) | (new_vol << 20))
    env_tick["tick"](1)
    anc = env_tick["anchor"]()
    assert anc["sd_status"] == 2 and anc["applied"] == 3, anc

    env_tick["files"]["A:\\CUSTOM_SOUND\\Tick.wav"] = b"BROKEN"
    anchor_raw = env_tick["r32"](ANCHOR_VA + 0x20)
    vol_now = (anchor_raw >> 20) & 0xF
    bad_vol = 2 if vol_now != 2 else 3
    env_tick["w32"](ANCHOR_VA + 0x20, (anchor_raw & ~(0xF << 20)) | (bad_vol << 20))
    env_tick["tick"](1)
    anc = env_tick["anchor"]()
    assert anc["sd_status"] == 4 and anc["applied"] == 3, anc
    env_tick["tick"](1)
    anc = env_tick["anchor"]()
    assert anc["applied"] == 0 and anc["restore_cnt"] >= 1, anc
    del env_tick
    gc.collect()

    env_boot = new_env(
        dirs={"A:\\CUSTOM_SOUND": [("Boot.wav", False)]},
        files={"A:\\CUSTOM_SOUND\\Boot.wav": build_wav(valid_pcm)},
    )
    env_boot["tick"](1)
    env_boot["vol_pick"](2)
    env_boot["set_mode"](3, 1)
    saved_w1 = env_boot["r32"](0x0A03E6A1C4)
    env_boot["files"].pop("A:\\CUSTOM_SOUND\\Boot.wav", None)
    env_boot["boot_clear"]()
    env_boot["w32"](0x0A03E6A1C4, saved_w1)
    env_boot["tick"](60)
    anc = env_boot["anchor"]()
    assert anc["mode"] == 3 and anc["sd_status"] == 3, anc
    io_mark = len(env_boot["io_log"])
    env_boot["tick"](30)
    assert len(env_boot["io_log"]) == io_mark, "retry budget must stop SD polling after MAX_TRIES"
    del env_boot
    gc.collect()
    print("PASS 5: tick busy guard, volume reload success/failure, stock restore and boot retry budget")

    env_prev = new_env()
    env_prev["tick"](1)
    env_prev["menu_pick"](1)
    env_prev["tick"](1)
    env_prev["menu_pick"](0)
    env_prev["tick"](1)
    assert env_prev["anchor"]()["applied"] == 0 and env_prev["anchor"]()["ram_va"] != 0
    env_prev["w32"](ANCHOR_VA + 0x20, 1 << 24)
    env_prev["tick"](1)
    assert (env_prev["anchor"]()["key_state"] & (1 << 24)) == 0
    env_prev["menu_pick"](1)
    env_prev["tick"](1)
    anc = env_prev["anchor"]()
    ram_va = anc["ram_va"]
    env_prev["w32"](ram_va + 0x08, 0)
    env_prev["w32"](ram_va + 0x18, 0)
    anchor_raw = env_prev["r32"](ANCHOR_VA + 0x20)
    env_prev["w32"](ANCHOR_VA + 0x20, anchor_raw | (1 << 24))
    env_prev["tick"](1)
    assert (env_prev["anchor"]()["key_state"] & (1 << 24)) != 0
    env_prev["w32"](ANCHOR_VA + 0x10, 99)
    env_prev["tick"](1)
    assert env_prev["anchor"]()["applied"] == 0
    print("PASS 6: preview hold/clear branches and out-of-range mode fallback")

    print("SHUTTER SOUND EDGES UNICORN OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())