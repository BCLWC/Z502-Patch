#!/usr/bin/env python3
r"""Unicorn tests for Z50II C1.03 static shutter_sound + Named SD Card WAV directory scanner.

Verifies:
  0. Pure-RO payload (.data == 0, .bss == 0) and clean zplugin replay.
  1. Cold boot default Stock (Normal): no custom PCM, stock slots and silent
     electronic shutter controls stay untouched; picking Z8 A then redirects slots.
  2. Silent mode (0x06001BB2=1) suppresses 0x220A to 0 and restores it when silent=0.
  3. Late Audio Manager slot revert is detected and re-applied within VERIFY_DIV ticks.
  4. Hotkey cycle (AE-L + REC without half-press): ignores when half-pressed, cycles
     1->2(Leica)->0(Stock) when no SD WAVs scanned, full stock restore on 0.
  5. Warm-resume boot_clear wipes 0xC0..0xC3 (204 B) and reloads persisted Leica (mode 2).
  6. Fail-closed when heap_alloc returns NULL (both pool 0 and pool 1).
  7. Named SD WAVs in A:\CUSTOM_SOUND: ignores ._ AppleDouble & folders, sorts alphabetically,
     exposes exact display/short labels ("Hasselblad", "M11"), bit-exact 48kHz stereo load
     aligned to 192 B, ZERO ongoing SD I/O in 10 Hz tick, 4-bit persist (mode=5) survives warm boot!
  8. Fallback to SD root A:\ with 48 kHz MONO WAV -> expanded to stereo (L=R) & 192B aligned.
  9. 44.1 kHz stereo WAV -> pure-integer linear resampler to 48 kHz stereo (192B aligned).
 10. Corrupt WAV -> "WAV Err" fail-closed restore to Stock & zero background retry spam.
"""
from __future__ import annotations

import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
HEAP_ALLOC_VA = 0x40D31130
FILE_OPEN_VA = 0x402E2C60
FILE_READ_VA = 0x402E2D60
FILE_CLOSE_VA = 0x402E2CC0
DIR_OPEN_VA = 0x402E5F4C
DIR_NEXT_VA = 0x402E5FFC
DIR_CLOSE_VA = 0x402E604C
SOUND_PLAY_VA = 0x40E2C590  # SHUTTER_PCM_PLAY (w0=sound_id, w1=flags, x2=cb)
UI_LANGUAGE_VA = 0x40336F60
SLOTS_VA = 0x0A03A20360
VOL_VA = 0x0A03A20254
EN_VA = 0x0A03E7CD88
TYPE_VA = 0x0A03E70D28
SILENT_VA = 0x0A03E70D08
HSFC_VA = 0x0A03CE7A48
CAT_VA = 0x0A03CE79FC  # release-mode category: 0=single, 1=continuous incl. C15/C30, 4=self-timer
DRIVE_VA = 0x0A03E64E48  # setting 0x06000502 live release-mode group; 3=C15/C30
ES_MODE_VA = 0x0A03E6506C  # setting 0x0600058B electronic shutter mode (2=electronic)
WORD4_VA = 0x0A03E6A3D4  # item 0x0F4B persist Word4 (bit0 = force_es)
WORD1_VA = 0x0A03E6A1C4
KEYS_VA = 0x0A0334166C
ANCHOR_VA = 0x0A0340BF60
STATE_VA = 0x0A0340BF28
PCM_BYTES = 7680
PCM_OFFSET = 0x2700  # __builtin_offsetof(z502_shutter_ram_t, custom_pcm)

CRC_Z8A = 0x2F71A739
CRC_LEICA = 0xC04A2A42

STOCK_SLOT7_PTR = 0x0A1BC60F54
STOCK_SLOT7_LEN = 4800


def build_wav(samples_pcm: bytes, *, rate: int = 48000, channels: int = 2,
              bits: int = 16, audio_fmt: int = 1, extra_chunks: list[tuple[bytes, bytes]] = ()) -> bytes:
    fmt_body = struct.pack("<HHIIHH", audio_fmt, channels, rate,
                           rate * channels * (bits // 8), channels * (bits // 8), bits)
    body = bytearray(b"WAVE")
    for cid, cdata in extra_chunks:
        body += cid + struct.pack("<I", len(cdata)) + cdata
        if len(cdata) & 1:
            body += b"\x00"
    body += b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body
    body += b"data" + struct.pack("<I", len(samples_pcm)) + samples_pcm
    return b"RIFF" + struct.pack("<I", len(body)) + bytes(body)


def make_dir_entry(name: str, is_dir: bool = False) -> bytes:
    buf = bytearray(0x220)
    enc = name.encode("utf-16-le") + b"\x00\x00"
    buf[0x0E:0x0E + len(enc)] = enc
    if is_dir:
        buf[0x20E] = 0x10
    return bytes(buf)


def _persist_encode_word(payload: int) -> int:
    p = (payload & 0x1FFF) | 0xA000
    crc = 0
    for i in range(2):
        crc ^= (p >> (i * 8)) & 0xFF
        for _bit in range(8):
            crc = (((crc << 1) ^ 0x07) if (crc & 0x80) else (crc << 1)) & 0xFF
    return (p << 8) | (crc << 24)


def _read_cstr(uc, va: int, limit: int = 96) -> str:
    if va == 0:
        return ""
    raw = bytes(uc.mem_read(va, limit))
    end = raw.find(b"\x00")
    return raw[:end].decode("ascii", errors="replace") if end >= 0 else raw.decode("ascii", errors="replace")


def make_env(candidate: bytes, manifest: dict, *, alloc_returns: list[int] | None = None,
             word1_init: int = 0x00000001, vfs_dirs: dict[str, list[tuple[str, bool]]] | None = None,
             vfs_files: dict[str, bytes] | None = None) -> dict:
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    pkg = builder.firmware_package()
    base = int(pkg["eg"]["base_va"], 16)
    cave_va = int(pkg["layout"]["cave_va"], 16)
    cave_bytes = int(pkg["layout"]["cave_bytes"])
    hook = next(h for h in manifest["hooks"] if h["fn"] == "z502_gate_periodic_entry")
    wrapper_va = int(hook["wrapper_va"], 16)
    orig_va = int(hook["orig_target"], 16)
    boot_hook = next(h for h in manifest["hooks"] if h["fn"] == "z502_gate_boot_clear")
    boot_wrapper_va = int(boot_hook["wrapper_va"], 16)
    boot_orig_va = int(boot_hook["orig_target"], 16)
    syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(cave_va, cave_bytes)
    uc.mem_write(cave_va, candidate[cave_va - base:cave_va - base + cave_bytes])
    mapped_code: set[int] = set()
    for a in (orig_va, boot_orig_va, HEAP_ALLOC_VA, FILE_OPEN_VA, FILE_READ_VA, FILE_CLOSE_VA,
              DIR_OPEN_VA, DIR_NEXT_VA, DIR_CLOSE_VA, SOUND_PLAY_VA, UI_LANGUAGE_VA):
        page = a & ~0xFFF
        if page not in mapped_code:
            uc.mem_map(page, 0x1000)
            mapped_code.add(page)
        uc.mem_write(a, bytes.fromhex("c0035fd6"))

    uc.mem_map(0x60000000, 0x10000)
    uc.mem_map(STOP & ~0xFFF, 0x1000)

    for page in sorted({
        STATE_VA & ~0xFFF, SLOTS_VA & ~0xFFF, VOL_VA & ~0xFFF,
        EN_VA & ~0xFFF, TYPE_VA & ~0xFFF, SILENT_VA & ~0xFFF,
        HSFC_VA & ~0xFFF, CAT_VA & ~0xFFF, DRIVE_VA & ~0xFFF, ES_MODE_VA & ~0xFFF, WORD1_VA & ~0xFFF, KEYS_VA & ~0xFFF,
    }):
        uc.mem_map(page, 0x1000)

    uc.mem_map(0x0A17180000, 0x100000)  # 1 MiB heap arena

    uc.mem_write(STATE_VA, b"\xff" * 204)
    uc.mem_write(SLOTS_VA, b"\x00" * 128)
    uc.mem_write(SLOTS_VA + 0x60, struct.pack("<QII", STOCK_SLOT7_PTR, STOCK_SLOT7_LEN, 0))
    uc.mem_write(EN_VA, struct.pack("<I", 0))
    uc.mem_write(TYPE_VA, struct.pack("<I", 2))
    uc.mem_write(SILENT_VA, struct.pack("<I", 0))
    uc.mem_write(HSFC_VA, struct.pack("<I", 6))  # C15 electronic, custom click allowed
    uc.mem_write(CAT_VA, struct.pack("<I", 1))  # continuous release category defaults to C15 for tests
    uc.mem_write(DRIVE_VA, struct.pack("<I", 0))  # old disproven group setting; verify it no longer affects click
    uc.mem_write(VOL_VA, struct.pack("<I", 0))
    uc.mem_write(WORD1_VA, struct.pack("<I", word1_init))
    uc.mem_write(KEYS_VA, struct.pack("<III", 0x00020000, 0, 0))

    alloc_q = list(alloc_returns if alloc_returns is not None else [0x0A17180010, 0x0A171D0010])
    alloc_calls: list[tuple[int, int]] = []
    dirs = dict(vfs_dirs or {})
    files = dict(vfs_files or {})
    open_dirs: dict[int, tuple[list[tuple[str, bool]], int]] = {}
    open_fds: dict[int, tuple[bytes, int]] = {}
    io_log: list[str] = []
    previews: list[tuple[int, int, int]] = []
    next_fd = [10]

    def on_code(u, addr, size, _):
        if addr == HEAP_ALLOC_VA:
            sz = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            pool = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            alloc_calls.append((sz, pool))
            ret = alloc_q.pop(0) if alloc_q else 0
            u.reg_write(R.UC_ARM64_REG_X0, ret)
        elif addr == DIR_OPEN_VA:
            path = _read_cstr(u, u.reg_read(R.UC_ARM64_REG_X0))
            fd_ptr = u.reg_read(R.UC_ARM64_REG_X1)
            io_log.append(f"DIR:{path}")
            if path in dirs:
                fd = next_fd[0]
                next_fd[0] += 1
                open_dirs[fd] = (list(dirs[path]), 0)
                u.mem_write(fd_ptr, struct.pack("<i", fd))
                u.reg_write(R.UC_ARM64_REG_X0, 0)
            else:
                u.mem_write(fd_ptr, struct.pack("<i", -1))
                u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == DIR_NEXT_VA:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            ent_va = u.reg_read(R.UC_ARM64_REG_X1)
            items, idx = open_dirs[fd]
            if idx >= len(items):
                u.reg_write(R.UC_ARM64_REG_X0, 0x80000030)
            else:
                nm, is_d = items[idx]
                open_dirs[fd] = (items, idx + 1)
                u.mem_write(ent_va, make_dir_entry(nm, is_d))
                u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == DIR_CLOSE_VA:
            open_dirs.pop(u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF, None)
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FILE_OPEN_VA:
            path = _read_cstr(u, u.reg_read(R.UC_ARM64_REG_X0))
            io_log.append(f"OPEN:{path}")
            if path in files:
                fd = next_fd[0]
                next_fd[0] += 1
                open_fds[fd] = (files[path], 0)
                u.reg_write(R.UC_ARM64_REG_X0, fd)
            else:
                u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
        elif addr == FILE_READ_VA:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            dst = u.reg_read(R.UC_ARM64_REG_X1)
            want = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            act_va = u.reg_read(R.UC_ARM64_REG_X3)
            data, pos = open_fds[fd]
            chunk = data[pos:pos + want]
            open_fds[fd] = (data, pos + len(chunk))
            if chunk:
                u.mem_write(dst, chunk)
            u.mem_write(act_va, struct.pack("<I", len(chunk)))
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FILE_CLOSE_VA:
            open_fds.pop(u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF, None)
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == SOUND_PLAY_VA:
            previews.append((
                u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF,
                u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF,
                u.reg_read(R.UC_ARM64_REG_X2),
            ))
            u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == UI_LANGUAGE_VA:
            u.reg_write(R.UC_ARM64_REG_X0, 1)

    uc.hook_add(UC_HOOK_CODE, on_code)

    def call_fn(fn_va: int, x0: int = 0, x1: int = 0, limit: int = 5_000_000) -> int:
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_X0, x0)
        uc.reg_write(R.UC_ARM64_REG_X1, x1)
        uc.reg_write(R.UC_ARM64_REG_X30, STOP)
        uc.emu_start(fn_va, STOP, count=limit)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP, f"did not reach STOP from {fn_va:#x}"
        return uc.reg_read(R.UC_ARM64_REG_X0)

    def boot_clear() -> None:
        call_fn(boot_wrapper_va)

    def tick(n: int = 1) -> None:
        for _ in range(n):
            call_fn(wrapper_va, 100)

    def r32(va: int) -> int:
        return struct.unpack("<I", uc.mem_read(va, 4))[0]

    def w32(va: int, v: int) -> None:
        uc.mem_write(va, struct.pack("<I", v))

    def set_keys(sw0: int, sw1: int) -> None:
        uc.mem_write(KEYS_VA, struct.pack("<III", sw0, sw1, 0))

    def anchor() -> dict:
        raw = uc.mem_read(ANCHOR_VA, 40)
        m, ver, ram, mode, app, ac, rc, ks, err = struct.unpack("<IIQIIIIII", raw)
        return {
            "magic": m, "ver": ver, "ram_va": ram, "mode": mode, "applied": app,
            "apply_cnt": ac, "restore_cnt": rc, "key_state": ks,
            "sd_status": (ks >> 16) & 0xF, "err": err,
        }

    def slots() -> list[tuple[int, int]]:
        raw = uc.mem_read(SLOTS_VA, 128)
        return [struct.unpack_from("<QI", raw, i * 16) for i in range(8)]

    def gate_aux() -> tuple[int, int]:
        return struct.unpack("<II", uc.mem_read(STATE_VA + 40, 8))

    return {
        "uc": uc, "tick": tick, "boot_clear": boot_clear, "r32": r32, "w32": w32,
        "set_keys": set_keys, "anchor": anchor, "slots": slots, "gate_aux": gate_aux,
        "alloc_calls": alloc_calls, "dirs": dirs, "files": files, "open_dirs": open_dirs,
        "open_fds": open_fds, "io_log": io_log, "previews": previews,
        "menu_open": lambda: call_fn(syms["z502_shutter_sound_menu_open"]),
        "menu_count": lambda: call_fn(syms["z502_shutter_sound_menu_count"]),
        "menu_opt": lambda i: _read_cstr(uc, call_fn(syms["z502_shutter_sound_menu_option_label"], i)),
        "menu_short": lambda i: _read_cstr(uc, call_fn(syms["z502_shutter_sound_menu_short"], i)),
        "menu_pick": lambda i: call_fn(syms["z502_shutter_sound_menu_pick"], i),
        "sd2_vis": lambda: call_fn(syms["z502_shutter_sound_sd2_visible"]),
        "sd2_count": lambda: call_fn(syms["z502_shutter_sound_sd2_count"]),
        "sd2_opt": lambda i: _read_cstr(uc, call_fn(syms["z502_shutter_sound_sd2_option_label"], i)),
        "sd2_short": lambda i: _read_cstr(uc, call_fn(syms["z502_shutter_sound_sd2_short"], i)),
        "sd2_pick": lambda i: call_fn(syms["z502_shutter_sound_sd2_pick"], i),
        "vol_get": lambda: call_fn(syms["z502_shutter_sound_vol_get"]),
        "vol_pick": lambda i: call_fn(syms["z502_shutter_sound_vol_pick"], i),
        "menu_get": lambda: call_fn(syms["z502_shutter_sound_menu_get"]),
        "sd2_open": lambda: call_fn(syms["z502_shutter_sound_sd2_open"]),
        "sd2_get": lambda: call_fn(syms["z502_shutter_sound_sd2_get"]),
        "set_mode": lambda m, save: call_fn(syms["z502_shutter_sound_set_mode"], m, save),
    }


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="shutter_sound", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == ["gate", "fwver", "shutter_sound"]
        elf = Path(manifest["_paths"]["elf"]).read_bytes()
        assert parse_sections(elf, wanted=(".data", ".bss")) == [], "shutter_sound payload must be pure-RO"
        zbytes = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(zbytes, stock)
    print(f"PASS 0: build + pure-RO (.data=0) + zplugin replay ({len(zbytes)} B)")

    # 1. Cold boot -> default Stock (Normal / 标准): electronic shutter stays silent
    env = make_env(candidate, manifest)
    env["boot_clear"]()
    env["tick"](1)
    anc = env["anchor"]()
    assert anc["magic"] == 0x5A353053 and anc["ver"] == 3 and anc["err"] == 0, anc
    assert anc["mode"] == 0 and anc["applied"] == 0, anc
    assert anc["ram_va"] == 0 and len(env["alloc_calls"]) == 0
    sl = env["slots"]()
    assert sl[6] == (STOCK_SLOT7_PTR, STOCK_SLOT7_LEN), sl[6]
    assert all(sl[i] == (0, 0) for i in range(8) if i != 6), sl
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    print("PASS 1: cold boot default Stock, stock slots kept, electronic shutter silent")

    # 1b. User picks Z8 A -> allocate PCM, redirect slots, enable electronic click
    env["menu_pick"](1)
    assert env["vol_get"]() == 1  # default Level 2
    env["vol_pick"](2)  # Level 3 = unity gain, bit-exact PCM
    env["tick"](1)
    assert env["previews"][-1] == (6, 1, 0), env["previews"]
    anc = env["anchor"]()
    assert anc["ram_va"] == 0x0A17180040 and (anc["ram_va"] & 63) == 0, hex(anc["ram_va"])
    assert len(env["alloc_calls"]) == 1 and env["alloc_calls"][0][1] == 0
    pcm_va = anc["ram_va"] + PCM_OFFSET
    assert (pcm_va & 63) == 0
    assert all(p == pcm_va and l == PCM_BYTES for p, l in env["slots"]()), env["slots"]()
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    # Preview keeps controls forced briefly for async SOUND_PLAY_API, then restores in single mode
    env["w32"](CAT_VA, 0)
    env["w32"](HSFC_VA, 0)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    env["tick"](3)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](CAT_VA, 1)
    env["w32"](HSFC_VA, 6)
    env["tick"](1)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    pcm_crc = zlib.crc32(bytes(env["uc"].mem_read(pcm_va, PCM_BYTES))) & 0xFFFFFFFF
    assert pcm_crc == CRC_Z8A, hex(pcm_crc)
    aux0, aux1 = env["gate_aux"]()
    assert aux0 == (1 | (1 << 4) | (0xFF << 8) | (1 << 16)), hex(aux0)
    assert aux1 == CRC_Z8A, hex(aux1)
    print("PASS 1b: pick Z8 A -> 1x heap_alloc (64B aligned), 8 slots redirected, controls synced")

    # 2. Silent mode suppresses 0x220A and recovers when Silent OFF
    env["w32"](SILENT_VA, 1)
    env["tick"](5)
    assert env["r32"](EN_VA) == 0
    env["w32"](SILENT_VA, 0)
    env["tick"](5)
    assert env["r32"](EN_VA) == 1 and env["r32"](VOL_VA) == 3
    print("PASS 2: Silent mode respected (0x220A=0 when silent, restored to 1 when silent off)")

    # 2b. Electronic click requires release category continuous AND HSFC C15/C30
    env["w32"](CAT_VA, 0)
    env["w32"](HSFC_VA, 0)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](CAT_VA, 1)  # continuous category, but normal continuous modes are not C15/C30
    for hsfc in (0, 1, 2):
        env["w32"](HSFC_VA, hsfc)
        env["tick"](2)
        assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](HSFC_VA, 6)  # C15
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    env["w32"](HSFC_VA, 3)  # C30
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    env["w32"](CAT_VA, 0)  # single frame with stale HSFC=3 must stay mechanical
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](HSFC_VA, 6)  # single frame with stale HSFC=6 must stay mechanical
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](CAT_VA, 4)  # self-timer with stale HSFC=3/6 must stay mechanical
    env["w32"](HSFC_VA, 3)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](HSFC_VA, 6)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](DRIVE_VA, 3)  # disproven group setting must not override category
    env["w32"](CAT_VA, 0)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](DRIVE_VA, 0)
    env["w32"](CAT_VA, 1)
    env["w32"](HSFC_VA, 6)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    print("PASS 2b: C15/C30 electronic click gated by release category; single/self-timer stale HSFC muted")

    # Stock d6 electronic shutter mode and persistent force_es each bypass the C15/C30-only gate
    env["w32"](CAT_VA, 0)
    env["w32"](HSFC_VA, 0)
    env["w32"](ES_MODE_VA, 2)
    env["w32"](WORD4_VA, 0)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    env["w32"](ES_MODE_VA, 1)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](ES_MODE_VA, 0)
    env["w32"](WORD4_VA, _persist_encode_word(0x0001))
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    env["w32"](WORD4_VA, 0)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    env["w32"](CAT_VA, 1)
    env["w32"](HSFC_VA, 6)
    env["tick"](2)
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (1, 0, 3)
    print("PASS: ES_MODE==2 and persistent FORCE_ES allow single-frame electronic click; off restores mechanical")

    # 3. Late Audio Manager overwrite of slot 6 -> auto re-applied within 5 ticks
    env["uc"].mem_write(SLOTS_VA + 0x60, struct.pack("<QII", STOCK_SLOT7_PTR, STOCK_SLOT7_LEN, 0))
    prev_applies = env["anchor"]()["apply_cnt"]
    env["tick"](5)
    assert env["anchor"]()["apply_cnt"] == prev_applies + 1
    assert all(p == pcm_va and l == PCM_BYTES for p, l in env["slots"]())
    print("PASS 3: late slot revert automatically detected and re-applied")

    # 4. Hotkey cycle (no SD WAVs -> cycles 1->2(Leica)->0(Stock))
    env["set_keys"](0x80002000, 0x00002000)
    env["tick"](6)
    assert env["anchor"]()["applied"] == 1

    env["set_keys"](0x00002000, 0x00002000)
    env["tick"](4)
    assert env["anchor"]()["applied"] == 2 and env["gate_aux"]()[1] == CRC_LEICA
    assert (env["r32"](WORD1_VA) & 0xFF) == 0x01
    env["tick"](4)
    assert env["anchor"]()["applied"] == 2
    saved_word1_leica = env["r32"](WORD1_VA)

    env["set_keys"](0x00020000, 0)
    env["tick"](1)
    env["set_keys"](0x00002000, 0x00002000)
    env["tick"](4)
    assert env["anchor"]()["mode"] == 0 and env["anchor"]()["applied"] == 0 and env["gate_aux"]()[1] == 0
    sl = env["slots"]()
    assert sl[6] == (STOCK_SLOT7_PTR, STOCK_SLOT7_LEN), sl[6]
    assert all(sl[i] == (0, 0) for i in range(8) if i != 6), sl
    assert (env["r32"](EN_VA), env["r32"](TYPE_VA), env["r32"](VOL_VA)) == (0, 2, 0)
    print("PASS 4: hotkey cycle (half-press guard, latch, Leica->Stock full restore, 0x0F0B persist)")

    # 5. Warm-resume boot_clear wipes 0xC0..0xC3 (204 B) & reloads persisted Leica (mode 2)
    env["w32"](WORD1_VA, saved_word1_leica)
    env["set_keys"](0x00020000, 0)
    env["boot_clear"]()
    assert bytes(env["uc"].mem_read(STATE_VA, 204)) == b"\x00" * 204
    env["tick"](1)
    assert env["anchor"]()["applied"] == 2 and env["gate_aux"]()[1] == CRC_LEICA
    assert env["anchor"]()["ram_va"] == 0x0A171D0040
    print("PASS 5: boot_clear wipes 204 B (0xC0..0xC3) -> warm resume reloads persisted Leica preset")

    # 6. Fail-closed on heap_alloc == NULL (both pool 0 and pool 1)
    env_oom = make_env(candidate, manifest, alloc_returns=[0, 0])
    env_oom["boot_clear"]()
    env_oom["tick"](1)
    env_oom["menu_pick"](1)  # Stock default does not allocate; custom Z8 A does
    env_oom["tick"](1)
    anc_oom = env_oom["anchor"]()
    assert anc_oom["err"] == 1 and anc_oom["applied"] == 0 and anc_oom["ram_va"] == 0
    assert env_oom["slots"]()[6] == (STOCK_SLOT7_PTR, STOCK_SLOT7_LEN)
    assert (env_oom["r32"](EN_VA), env_oom["r32"](TYPE_VA), env_oom["r32"](VOL_VA)) == (0, 2, 0)
    print("PASS 6: heap_alloc NULL -> fail-closed (err=1, stock slots & controls untouched)")

    # 7. Named SD WAVs in A:\CUSTOM_SOUND -> sorted display names, 192B DMA align, ZERO ongoing SD I/O, warm persist!
    stereo_pcm = b"".join(struct.pack("<hh", (i * 37) % 30000 - 15000, -((i * 29) % 30000 - 15000)) for i in range(600))
    wav_m11 = build_wav(stereo_pcm, rate=48000, channels=2,
                        extra_chunks=[(b"JUNK", b"abc"), (b"LIST", b"INFOtest1234")])
    env_sd = make_env(
        candidate, manifest, word1_init=0x00000007,
        vfs_dirs={
            "A:\\CUSTOM_SOUND": [
                ("SUBDIR", True),
                ("._M11.wav", False),
                ("M11.wav", False),
                ("Hasselblad.wav", False),
                ("notes.txt", False),
            ],
        },
        vfs_files={
            "A:\\CUSTOM_SOUND\\M11.wav": wav_m11,
            "A:\\CUSTOM_SOUND\\Hasselblad.wav": build_wav(stereo_pcm[:1000]),
        },
    )
    env_sd["boot_clear"]()
    env_sd["tick"](1)
    env_sd["vol_pick"](2)  # Level 3 = unity gain, bit-exact PCM
    env_sd["menu_open"]()
    assert env_sd["menu_count"]() == 5
    assert env_sd["menu_opt"](3) == "Hasselblad" and env_sd["menu_opt"](4) == "M11"
    env_sd["menu_pick"](3)  # pick Hasselblad
    assert env_sd["menu_short"](3) == "Hasselbla"
    env_sd["menu_pick"](4)  # pick M11 (mode 4)
    assert env_sd["menu_short"](4) == "M11"
    env_sd["tick"](1)
    anc_sd = env_sd["anchor"]()
    assert anc_sd["mode"] == 4 and anc_sd["applied"] == 4 and anc_sd["sd_status"] == 2
    assert env_sd["open_dirs"] == {} and env_sd["open_fds"] == {}
    sd_pcm_va = anc_sd["ram_va"] + PCM_OFFSET
    expected_len = ((len(stereo_pcm) + 191) // 192) * 192  # 2400 -> 2496
    assert all(p == sd_pcm_va and l == expected_len for p, l in env_sd["slots"]())
    assert bytes(env_sd["uc"].mem_read(sd_pcm_va, len(stereo_pcm))) == stereo_pcm
    assert bytes(env_sd["uc"].mem_read(sd_pcm_va + len(stereo_pcm), expected_len - len(stereo_pcm))) == b"\x00" * (expected_len - len(stereo_pcm))
    assert (env_sd["r32"](WORD1_VA) & 0xFF) == 0x07

    # Zero SD I/O during steady-state 10 Hz ticks!
    io_before = len(env_sd["io_log"])
    env_sd["tick"](20)
    assert len(env_sd["io_log"]) == io_before, "steady-state tick must do ZERO SD I/O"

    # Warm boot preserves mode 4, defers SD I/O by 1.0 s (10 ticks)
    # for zero startup hitch, then auto-reloads M11 on tick 11!
    saved_w1 = env_sd["r32"](WORD1_VA)
    env_sd["boot_clear"]()
    env_sd["w32"](WORD1_VA, saved_w1)
    io_boot = len(env_sd["io_log"])
    env_sd["tick"](10)
    assert len(env_sd["io_log"]) == io_boot, "first 10 boot ticks must defer SD scan"
    env_sd["tick"](1)
    assert env_sd["anchor"]()["mode"] == 4 and env_sd["anchor"]()["applied"] == 4
    assert env_sd["menu_opt"](4) == "M11"
    print("PASS 7: A:\\CUSTOM_SOUND named scan ('Hasselblad','M11'), 192B DMA align, zero tick I/O, 1s deferred boot SD reload")

    # 8. Fallback to SD root A:\ with 48 kHz MONO WAV -> stereo L=R
    mono_samples = [1000, -2000, 3000, -4000] * 100
    mono_pcm = struct.pack(f"<{len(mono_samples)}h", *mono_samples)
    env_mono = make_env(
        candidate, manifest,
        vfs_dirs={"A:\\": [("F3_Click.wav", False)]},
        vfs_files={"A:\\F3_Click.wav": build_wav(mono_pcm, rate=48000, channels=1)},
    )
    env_mono["boot_clear"]()
    env_mono["tick"](1)
    env_mono["vol_pick"](2)  # Level 3 = unity gain, bit-exact PCM
    env_mono["menu_open"]()
    assert env_mono["menu_count"]() == 4 and env_mono["menu_opt"](3) == "F3_Click"
    env_mono["menu_pick"](3)
    env_mono["tick"](1)
    anc_m = env_mono["anchor"]()
    assert anc_m["applied"] == 3 and anc_m["sd_status"] == 2
    expected_stereo = b"".join(struct.pack("<hh", s, s) for s in mono_samples)
    m_va = anc_m["ram_va"] + PCM_OFFSET
    assert bytes(env_mono["uc"].mem_read(m_va, len(expected_stereo))) == expected_stereo
    assert (env_mono["slots"]()[6][1] % 192) == 0
    print("PASS 8: fallback A:\\ root 48kHz MONO WAV ('F3_Click') expanded to stereo + 192B aligned")

    # 9. 44.1 kHz stereo WAV -> integer linear resampler to 48 kHz stereo
    in_frames = 441
    pcm_441 = b"".join(struct.pack("<hh", int(i * 40), int(-i * 40)) for i in range(in_frames))
    env_rs = make_env(
        candidate, manifest,
        vfs_dirs={"A:\\": [("NikonFM2.wav", False)]},
        vfs_files={"A:\\NikonFM2.wav": build_wav(pcm_441, rate=44100, channels=2)},
    )
    env_rs["boot_clear"]()
    env_rs["tick"](1)
    env_rs["menu_open"]()
    env_rs["menu_pick"](3)
    env_rs["tick"](1)
    assert env_rs["anchor"]()["applied"] == 3 and env_rs["anchor"]()["sd_status"] == 2
    out_len = env_rs["slots"]()[6][1]
    assert (out_len % 192) == 0 and 1920 <= out_len <= 2112
    print(f"PASS 9: 44.1kHz stereo WAV linearly resampled to 48kHz ({out_len} B, 192B aligned)")

    # 10. Corrupt WAV -> "WAV Err" fail-closed restore to Stock & zero background retry spam
    env_err = make_env(
        candidate, manifest,
        vfs_dirs={"A:\\": [("broken.wav", False)]},
        vfs_files={"A:\\broken.wav": b"NOT_A_VALID_WAV_HEADER"},
    )
    env_err["boot_clear"]()
    env_err["tick"](1)
    env_err["menu_open"]()
    env_err["menu_pick"](3)
    env_err["tick"](1)
    assert env_err["anchor"]()["sd_status"] == 4 and env_err["menu_short"](3) == "Error"
    assert env_err["anchor"]()["applied"] == 0
    io_after = len(env_err["io_log"])
    env_err["tick"](25)
    assert len(env_err["io_log"]) == io_after, "corrupt WAV must NEVER spam background retries"
    print("PASS 10: corrupt WAV -> 'WAV Err' fail-closed Stock restore + zero retry spam")

    # 11. Independent Electronic shutter volume (1..3) + live preview (suppressed in Silent mode) + warm-boot persist
    env_vol = make_env(candidate, manifest, word1_init=0x00000003)
    env_vol["boot_clear"]()
    env_vol["tick"](1)
    env_vol["menu_pick"](1)  # apply Z8 A so volume scaling has active PCM
    env_vol["tick"](1)
    assert env_vol["vol_get"]() == 1 and env_vol["r32"](VOL_VA) == 3  # default Level 2
    pcm_va_vol = env_vol["anchor"]()["ram_va"] + PCM_OFFSET
    pcm_l2 = bytes(env_vol["uc"].mem_read(pcm_va_vol, 64))
    nprev = len(env_vol["previews"])
    env_vol["vol_pick"](2)  # Level 3 (idx 2)
    env_vol["tick"](1)
    assert env_vol["vol_get"]() == 2 and env_vol["r32"](VOL_VA) == 3
    pcm_l3 = bytes(env_vol["uc"].mem_read(pcm_va_vol, 64))
    assert pcm_l2 != pcm_l3, "Level 3 must scale PCM above Level 2"
    assert len(env_vol["previews"]) == nprev + 1 and env_vol["previews"][-1] == (6, 1, 0)
    # Silent mode ON suppresses preview play
    env_vol["w32"](SILENT_VA, 1)
    env_vol["vol_pick"](0)  # Level 1
    env_vol["tick"](1)
    assert len(env_vol["previews"]) == nprev + 1, "Silent mode ON must suppress preview"
    saved_w1_vol = env_vol["r32"](WORD1_VA)
    assert (saved_w1_vol & 0xFF) == 0x03
    env_vol["boot_clear"]()
    env_vol["w32"](WORD1_VA, saved_w1_vol)
    env_vol["w32"](SILENT_VA, 0)
    env_vol["tick"](1)
    assert env_vol["vol_get"]() == 0 and env_vol["r32"](VOL_VA) == 3
    print("PASS 11: Electronic shutter volume Level 1..3 + live preview (Silent-aware) + 0x0F0B warm-boot persist")

    # 12. 14 named SD WAVs (bank1 1..5 + bank2 6..14 auto-visible + mode 16 warm-boot persist!)
    wav14_dirs = {"A:\\CUSTOM_SOUND": [(f"Snd{i:02d}.wav", False) for i in range(1, 15)]}
    wav14_files = {
        f"A:\\CUSTOM_SOUND\\Snd{i:02d}.wav": build_wav(
            struct.pack("<hh", i * 100, -i * 100) * 64, rate=48000, channels=2
        )
        for i in range(1, 15)
    }
    env_14 = make_env(candidate, manifest, word1_init=0x00000009, vfs_dirs=wav14_dirs, vfs_files=wav14_files)
    env_14["boot_clear"]()
    env_14["tick"](1)
    assert env_14["sd2_vis"]() == 1
    assert env_14["menu_count"]() == 8 and env_14["sd2_count"]() == 9
    assert env_14["menu_opt"](7) == "Snd05" and env_14["sd2_opt"](0) == "Snd06" and env_14["sd2_opt"](8) == "Snd14"
    env_14["sd2_pick"](8)  # picks Snd14 (mode 16!)
    env_14["tick"](1)
    assert env_14["anchor"]()["mode"] == 16 and env_14["anchor"]()["applied"] == 16
    assert env_14["menu_short"](0) == "Snd14" and env_14["sd2_short"](8) == "Snd14"
    assert env_14["previews"] == [(6, 1, 0)]
    # Warm-boot preserves 5-bit mode 16 (Snd14) & stock low byte 0x09!
    saved_w1_14 = env_14["r32"](WORD1_VA)
    assert (saved_w1_14 & 0xFF) == 0x09
    env_14["boot_clear"]()
    env_14["w32"](WORD1_VA, saved_w1_14)
    env_14["tick"](11)
    assert env_14["anchor"]()["mode"] == 16 and env_14["anchor"]()["applied"] == 16
    print("PASS 12: 14 named SD WAVs (Snd01..Snd14) + auto-visible bank2 + 5-bit mode 16 warm-boot persist")

    assert env_14["menu_get"]() == 0 and env_14["sd2_get"]() == 8
    env_14["sd2_pick"](20)
    assert env_14["anchor"]()["mode"] == 16
    env_14["sd2_open"]()
    assert env_14["menu_count"]() == 8 and env_14["sd2_count"]() == 9
    env_14["set_mode"](16, 0)
    assert env_14["anchor"]()["mode"] == 16 and env_14["anchor"]()["applied"] == 16
    env_14["menu_pick"](99)
    assert env_14["anchor"]()["mode"] == 0 and env_14["menu_get"]() == 0
    env_14["set_mode"](99, 1)
    assert env_14["anchor"]()["mode"] == 0
    env_14["vol_pick"](99)
    assert env_14["vol_get"]() == 1
    env["menu_open"]()
    assert env["sd2_vis"]() == 0 and env["sd2_count"]() == 1 and env["sd2_get"]() == 0
    print("PASS bank2 cursor fallback, out-of-range menu/SD2/mode/volume clamps, direct set_mode and empty-catalog paths OK")

    print("SHUTTER SOUND UNICORN OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
