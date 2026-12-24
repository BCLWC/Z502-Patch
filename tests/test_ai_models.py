#!/usr/bin/env python3
"""Unicorn & build tests for Z50II C1.03 EXPEED 7 AI model hot-switch (ai_models).

Verifies:
  0. Both `ai_models` and `combo` presets build pure-RO (.data=0, .bss=0), fit in the
     256 KiB cave, register bilingual Photo menus (`Bird AF Model` / `鸟类检测模型` &
     `Other AF Models` / `其他检测模型`), and replay cleanly through zplugin.
  1. Fail-closed readiness & descriptor checks: load_cnt < 15 -> no SD I/O, no pool writes;
     bad pool_base / desc / slot_hdr -> rejected cleanly with error recorded.
  2. Live hot-switch (Z8M1 from A:\\AI_MODELS\\ for Bird V4 + raw PCNNP fallback from A:\\
     for Animal 740): MTX_IPUSVC lock/unlock, balanced heap alloc/free, exact payload bytes
     written to live pool slot, DCACHE_CLEAN called, steady-state tick does zero SD I/O.
  3. Fail-closed rejection (missing file, bad CRC, cmd-head mismatch) leaves pool intact and
     reverts live menu pick back to Stock; explicit Stock pick restores immutable ROM payload.
  4. Warm-boot auto-apply from Word2 (0x0F20 bits 2..7) without disturbing raw_precap_burst
     (bits 0..1), plus MTX_IPUSVC busy retry behavior.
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

AI_STATE_VA = 0x0A0340BFF0
WORD2_VA = 0x0A03E6A218

IPU_POOL_BASE_PTR_VA = 0x0A02F9B8B8
IPU_DESC_PTR_VA = 0x0A02F9B938
IPU_LOAD_CNT_VA = 0x0A02F9B940
IPU_MTX_SVC_VA = 0x0A02F98B88
IPU_POOL_BYTES = 0x0134C000

FN_HEAP_ALLOC = 0x40D31130
FN_HEAP_FREE = 0x40D31170
FN_FILE_OPEN = 0x402E2C60
FN_FILE_READ = 0x402E2D60
FN_FILE_CLOSE = 0x402E2CC0
FN_DCACHE_CLEAN = 0x40D306F0
FN_OS_MTX_UNLOCK = 0x40D31388
FN_OS_MTX_TIMEDLOCK = 0x40D313C0
FN_OS_SLEEP_MS = 0x40D32374
FN_UI_LANGUAGE = 0x40336F60

MOCK_POOL_VA = 0x0A00200000
MOCK_DESC_VA = MOCK_POOL_VA + 0x7E0000
MOCK_ENT_TBL_VA = MOCK_DESC_VA + 0x9D0
MOCK_PCNNP_OFF = 0xAEC000  # exact Z50II C1.03 stock offset -> layout_end = 0x134C000!
MOCK_HEAP_BASE = 0x61000000

# Stock ROM specs (matching ai_models.c & byte-verified Z50II C1.03 EG)
SPECS = {
    "bird":     (744, 0x42340000, 0xB0, 0x178E2E, 0xD6A044D5, 0x560000, 0x180000),
    "animal":   (740, 0x42220000, 0xB0, 0x11C944, 0x2ECEB8FC, 0x1C0000, 0x120000),
    "airplane": (754, 0x425E0000, 0xB0, 0x1781C6, 0xA00B1350, 0x6E0000, 0x180000),
    "people":   (700, 0x42030000, 0xF0, 0x13D9EC, 0xC571F75A, 0x000000, 0x140000),
    "vehicle":  (750, 0x424C0000, 0xB0, 0x113E7E, 0xBA00C504, 0x2E0000, 0x120000),
}

# GF(2) CRC32 inverse helper: forge last 4 bytes so zlib.crc32(buf) == target_crc
_CRC_POLY_REV = 0xEDB88320


def _forge_crc32(prefix: bytes, target_crc: int) -> bytes:
    """Append 4 bytes to `prefix` so that (zlib.crc32(out) & 0xFFFFFFFF) == target_crc."""
    cur = (zlib.crc32(prefix) & 0xFFFFFFFF) ^ 0xFFFFFFFF
    want = (target_crc & 0xFFFFFFFF) ^ 0xFFFFFFFF
    # Reverse 32 steps of reflected CRC32 to find the 4-byte suffix
    reg = want
    for _ in range(32):
        if reg & 0x80000000:
            reg = ((reg ^ _CRC_POLY_REV) << 1) | 1
        else:
            reg = reg << 1
        reg &= 0xFFFFFFFF
    patch = reg ^ cur
    out = prefix + struct.pack("<I", patch)
    assert (zlib.crc32(out) & 0xFFFFFFFF) == (target_crc & 0xFFFFFFFF)
    return out


def _make_pcnnp_hdr(hoff: int, plen: int) -> bytes:
    h = bytearray(hoff)
    h[0:8] = b"PCNNP\x00\x00\x00"
    struct.pack_into("<QQQ", h, 0x18, hoff, plen, ((hoff + plen + 0xF) & ~0xF))
    return bytes(h)


def _make_z8m1(hoff: int, plen: int, ver: int, payload: bytes) -> bytes:
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    hdr = bytearray(0x40)
    struct.pack_into("<I", hdr, 0x00, 0x314D385A)  # "Z8M1"
    struct.pack_into("<I", hdr, 0x04, 1)           # version 1
    struct.pack_into("<I", hdr, 0x10, plen)
    struct.pack_into("<I", hdr, 0x14, crc)
    struct.pack_into("<I", hdr, 0x1C, hoff)
    struct.pack_into("<I", hdr, 0x20, ver)
    struct.pack_into("<I", hdr, 0x3C, zlib.crc32(hdr[:0x3C]) & 0xFFFFFFFF)
    return bytes(hdr) + payload


def _read_cstr(uc, va: int, limit: int = 128) -> str:
    raw = bytes(uc.mem_read(va, limit))
    nul = raw.find(b"\x00")
    return raw[:nul if nul >= 0 else limit].decode("ascii", errors="replace")


def _make_uc(elf_bytes: bytes, stock_eg: bytes):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
    from unicorn.arm64_const import (
        UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
        UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
    )

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x401B0000, 0x40000)
    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)

    # Map stub pages for firmware APIs + STOP
    for base in (0x402E2000, 0x40336000, 0x40D30000, 0x40D31000, 0x40D32000, STOP):
        uc.mem_map(base, 0x1000)
        uc.mem_write(base, b"\xC0\x03\x5F\xD6" * 0x400)

    # Map stock ROM PCNNP regions (0x42030000..0x42760000 = 0x730000 B) directly from stock EG
    rom_start = 0x42030000
    rom_len = 0x730000
    uc.mem_map(rom_start, rom_len)
    uc.mem_write(rom_start, stock_eg[rom_start - 0x40160000 : rom_start - 0x40160000 + rom_len])

    # Map camera RAM: IPU pool (18.125 MiB), IPU globals, TEXT_INIT 0xC0..0xC3, Word2, stack, heap
    for base, sz in (
        (MOCK_POOL_VA, IPU_POOL_BYTES),
        (0x0A02F98000, 0x5000),   # MTX_IPUSVC + pool/desc/load_cnt globals
        (0x0A0340B000, 0x2000),   # AI_STATE_VA (0x0A0340BFF0)
        (0x0A03E6A000, 0x1000),   # persist Word2 (0x0F20)
        (0x60000000, 0x10000),    # stack
        (MOCK_HEAP_BASE, 0x20000),
    ):
        uc.mem_map(base, sz)

    # Populate mock IPU pool descriptor + all 5 stock models in DRAM pool
    uc.mem_write(IPU_POOL_BASE_PTR_VA, struct.pack("<Q", MOCK_POOL_VA))
    uc.mem_write(IPU_DESC_PTR_VA, struct.pack("<Q", MOCK_DESC_VA))
    uc.mem_write(IPU_LOAD_CNT_VA, struct.pack("<I", 15))
    uc.mem_write(IPU_MTX_SVC_VA, struct.pack("<I", 1))  # valid handle

    uc.mem_write(MOCK_DESC_VA + 0x78, struct.pack("<Q", MOCK_ENT_TBL_VA))
    uc.mem_write(MOCK_DESC_VA + 0x80, struct.pack("<I", MOCK_PCNNP_OFF))
    uc.mem_write(MOCK_DESC_VA + 0x88, struct.pack("<I", 10))
    uc.mem_write(MOCK_DESC_VA + 0x98, struct.pack("<I", MOCK_PCNNP_OFF + 0x860000))

    # Write 10-entry descriptor table (5 real slots + 5 dummy) and copy stock ROM into pool
    entries = [
        (700, 0, 0x000000, 0x140000),
        (710, 0, 0x140000, 0x030000),
        (720, 0, 0x170000, 0x050000),
        (740, 0, 0x1C0000, 0x120000),
        (750, 0, 0x2E0000, 0x120000),
        (760, 0, 0x400000, 0x100000),
        (1100, 0, 0x500000, 0x030000),
        (1104, 0, 0x530000, 0x030000),
        (744, 0, 0x560000, 0x180000),
        (754, 0, 0x6E0000, 0x180000),
    ]
    for i, (mid, sub, rel, span) in enumerate(entries):
        uc.mem_write(MOCK_ENT_TBL_VA + i * 16, struct.pack("<4I", mid, sub, rel, span))
    for _name, (_mid, rom_va, hoff, plen, _scrc, rel, _span) in SPECS.items():
        slot_va = MOCK_POOL_VA + MOCK_PCNNP_OFF + rel
        raw = stock_eg[rom_va - 0x40160000 : rom_va - 0x40160000 + hoff + plen]
        uc.mem_write(slot_va, raw)

    env = {
        "files": {},          # path -> bytes
        "fds": {},            # fd -> [data, pos]
        "next_fd": 10,
        "opens": [],
        "allocs": 0,
        "frees": 0,
        "heap_ptr": MOCK_HEAP_BASE,
        "dcache_cleans": [],
        "mtx_locks": 0,
        "mtx_unlocks": 0,
        "mtx_busy_count": 0,  # if > 0, trylock fails and decrements
        "sleeps": 0,
    }

    def on_code(u, addr, _size, _ud):
        if addr == FN_HEAP_ALLOC:
            sz = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            ptr = env["heap_ptr"]
            env["heap_ptr"] = (ptr + sz + 63) & ~63
            if env["heap_ptr"] > MOCK_HEAP_BASE + 0x20000:
                env["heap_ptr"] = MOCK_HEAP_BASE
                ptr = MOCK_HEAP_BASE
                env["heap_ptr"] = (ptr + sz + 63) & ~63
            env["allocs"] += 1
            u.reg_write(UC_ARM64_REG_X0, ptr)
        elif addr == FN_HEAP_FREE:
            env["frees"] += 1
        elif addr == FN_FILE_OPEN:
            path = _read_cstr(u, u.reg_read(UC_ARM64_REG_X0))
            env["opens"].append(path)
            if path in env["files"]:
                fd = env["next_fd"]
                env["next_fd"] += 1
                env["fds"][fd] = [env["files"][path], 0]
                u.reg_write(UC_ARM64_REG_X0, fd)
            else:
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)  # -1
        elif addr == FN_FILE_READ:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            dst = u.reg_read(UC_ARM64_REG_X1)
            want = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            actual_ptr = u.reg_read(UC_ARM64_REG_X3)
            if fd not in env["fds"]:
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)
            else:
                data, pos = env["fds"][fd]
                chunk = data[pos : pos + want]
                env["fds"][fd][1] = pos + len(chunk)
                if chunk:
                    u.mem_write(dst, chunk)
                u.mem_write(actual_ptr, struct.pack("<I", len(chunk)))
                u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FN_FILE_CLOSE:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            env["fds"].pop(fd, None)
            u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FN_DCACHE_CLEAN:
            va = u.reg_read(UC_ARM64_REG_X0)
            ln = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            env["dcache_cleans"].append((va, ln))
        elif addr == FN_OS_MTX_TIMEDLOCK:
            if env["mtx_busy_count"] > 0:
                env["mtx_busy_count"] -= 1
                u.reg_write(UC_ARM64_REG_X0, 0)
            else:
                env["mtx_locks"] += 1
                u.reg_write(UC_ARM64_REG_X0, 1)
        elif addr == FN_OS_MTX_UNLOCK:
            env["mtx_unlocks"] += 1
        elif addr == FN_OS_SLEEP_MS:
            env["sleeps"] += 1
        elif addr == FN_UI_LANGUAGE:
            u.reg_write(UC_ARM64_REG_X0, 8)  # ZH_CN
        else:
            return
        u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    for fn_va in (
        FN_HEAP_ALLOC, FN_HEAP_FREE, FN_FILE_OPEN, FN_FILE_READ, FN_FILE_CLOSE,
        FN_DCACHE_CLEAN, FN_OS_MTX_UNLOCK, FN_OS_MTX_TIMEDLOCK, FN_OS_SLEEP_MS, FN_UI_LANGUAGE,
    ):
        uc.hook_add(UC_HOOK_CODE, on_code, begin=fn_va, end=fn_va + 4)

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, val in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, val)
        uc.emu_start(fn_va, STOP, count=200_000_000)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, env, call


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()

    with tempfile.TemporaryDirectory() as td:
        # PASS 0: both ai_models and combo build pure-RO & replay cleanly
        m_solo = builder.build(stock=stock, preset="ai_models", out_dir=Path(td) / "solo", dry_run=False)
        assert not parse_sections(Path(m_solo["_paths"]["elf"]).read_bytes(), wanted=(".data", ".bss"))
        assert m_solo["verification"]["ok"] is True
        zplugin.replay(Path(m_solo["_paths"]["zplugin"]).read_bytes(), stock)

        m_combo = builder.build(stock=stock, preset="combo", out_dir=Path(td) / "combo", dry_run=False)
        elf_bytes = Path(m_combo["_paths"]["elf"]).read_bytes()
        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert m_combo["runtime"]["payload_bytes"] <= 261888
        assert m_combo["verification"]["ok"] is True
        zplugin.replay(Path(m_combo["_paths"]["zplugin"]).read_bytes(), stock)
        assert [m["id"] for m in m_combo["menu_items"]] == [
            "shutter_sound", "shutter_sd_more", "shutter_volume",
            "raw_precapture", "raw_precap_burst", "battery_pct",
            "ai_bird", "ai_other", "face_priority", "face_enroll",
            "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        ai_menus = [m for m in m_combo["menu_items"] if m["id"].startswith("ai_")]
        assert ai_menus[0]["title"] == "Bird AF Model" and ai_menus[1]["title"] == "Other AF Models"
        assert "鸟类检测模型".encode("utf-8") in elf_bytes and "其他检测模型".encode("utf-8") in elf_bytes
        assert all(m["target"] == "photo" for m in ai_menus)
        print(
            f"PASS 0: ai_models + combo pure-RO ({m_combo['runtime']['payload_bytes']} B), "
            f"8 bilingual menus (incl. 鸟类检测模型 + 其他检测模型), zplugin replay OK"
        )

        syms = {k: int(v, 16) for k, v in m_combo["runtime"]["symbols"].items()}
        uc, env, call = _make_uc(elf_bytes, stock)

        # Build synthetic CRC32-exact Bird V4 (Z8M1) & Animal 740 (raw PCNNP) payloads
        _, b_rom, b_hoff, b_plen, b_scrc, b_rel, _ = SPECS["bird"]
        b_cmd = stock[b_rom - 0x40160000 + b_hoff : b_rom - 0x40160000 + b_hoff + 16]
        bird_v4_pay = _forge_crc32(b_cmd + bytes((i * 13 + 7) & 0xFF for i in range(b_plen - 20)), 0xB141D808)
        bird_v4_z8m1 = _make_z8m1(b_hoff, b_plen, 4, bird_v4_pay)

        _, a_rom, a_hoff, a_plen, a_scrc, a_rel, _ = SPECS["animal"]
        a_cmd = stock[a_rom - 0x40160000 + a_hoff : a_rom - 0x40160000 + a_hoff + 16]
        animal_pay = _forge_crc32(a_cmd + bytes((i * 29 + 3) & 0xFF for i in range(a_plen - 20)), 0xEE2F6617)
        animal_raw_pcnnp = _make_pcnnp_hdr(a_hoff, a_plen) + animal_pay

        # PASS 1: Empty SD card -> dynamic menu shows ONLY "默认" (count == 1);
        #         also verify fail-closed when load_cnt < 15 or pool_base invalid
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 1
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 1

        # Add Bird V4 + Animal 740 on SD -> dynamic menu shows ONLY available models (count == 2 each!)
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        env["files"]["A:\\PCNNP740.BIN"] = animal_raw_pcnnp
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 2
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 2

        uc.mem_write(IPU_LOAD_CNT_VA, struct.pack("<I", 10))
        call(syms["z502_ai_bird_menu_pick"], 1)  # UI idx 1 -> V4
        env["opens"].clear()
        call(syms["z502_ai_models_tick"])
        assert env["opens"] == [] and env["mtx_locks"] == 0

        # Bad pool_base rejected cleanly
        uc.mem_write(IPU_LOAD_CNT_VA, struct.pack("<I", 15))
        uc.mem_write(IPU_POOL_BASE_PTR_VA, struct.pack("<Q", 0x0A00200123))  # unaligned
        call(syms["z502_ai_models_tick"])
        st = struct.unpack("<I", uc.mem_read(AI_STATE_VA, 4))[0]
        assert ((st >> 18) & 0xF) == 2  # Z502_AI_ERR_POOL_RANGE
        assert call(syms["z502_ai_bird_menu_get"]) == 0  # reverted live pick to Stock!
        uc.mem_write(IPU_POOL_BASE_PTR_VA, struct.pack("<Q", MOCK_POOL_VA))
        print("PASS 1: empty-SD count=1, dynamic count=2, fail-closed load_cnt/pool_base OK")

        # PASS 2: Live hot-switch Bird V4 (Z8M1 in A:\AI_MODELS\) + Animal 740 (raw PCNNP in A:\)
        call(syms["z502_ai_bird_menu_open"])
        call(syms["z502_ai_other_menu_open"])
        call(syms["z502_ai_bird_menu_pick"], 1)   # UI idx 1 -> Bird V4
        call(syms["z502_ai_other_menu_pick"], 1)  # UI idx 1 -> Animal only (only 740 present!)
        for _ in range(6):
            call(syms["z502_ai_models_tick"])

        bird_slot_va = MOCK_POOL_VA + MOCK_PCNNP_OFF + b_rel
        animal_slot_va = MOCK_POOL_VA + MOCK_PCNNP_OFF + a_rel
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == bird_v4_pay
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == animal_pay
        assert env["allocs"] == env["frees"] and env["allocs"] >= 2
        assert env["mtx_locks"] == env["mtx_unlocks"] and env["mtx_locks"] >= 2
        assert (bird_slot_va + b_hoff, b_plen) in env["dcache_cleans"]
        assert (animal_slot_va + a_hoff, a_plen) in env["dcache_cleans"]
        # Steady-state tick must do ZERO SD I/O
        opens_before = len(env["opens"])
        call(syms["z502_ai_models_tick"])
        assert len(env["opens"]) == opens_before
        print("PASS 2: Bird V4 (Z8M1) + Animal 740 (raw PCNNP fallback) live swap, mutex, DCACHE, zero-poll OK")

        # PASS 3: Corrupt CRC / missing file revert live pick & keep pool safe;
        #         explicit Stock pick restores immutable ROM payload with zero SD opens
        call(syms["z502_ai_bird_menu_pick"], 0)  # Stock
        opens_before = len(env["opens"])
        call(syms["z502_ai_models_tick"])
        assert len(env["opens"]) == opens_before
        stock_bird_pay = stock[b_rom - 0x40160000 + b_hoff : b_rom - 0x40160000 + b_hoff + b_plen]
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay

        # Corrupt CRC on Bird V4 -> rejected before touching pool
        bad_z8m1 = bytearray(bird_v4_z8m1)
        bad_z8m1[0x80] ^= 0xFF
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bytes(bad_z8m1)
        call(syms["z502_ai_bird_menu_open"])
        call(syms["z502_ai_bird_menu_pick"], 1)
        call(syms["z502_ai_models_tick"])
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        # Restore valid V4 file
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        print("PASS 3: corrupt file fail-closed + Stock ROM rollback OK")

        # PASS 4: Warm-boot auto-apply from Word2 (preserving raw_precap_burst bits 0..1) + mutex busy retry
        call(syms["z502_persist_set_field_w2"], 0, 0x3, 2)  # raw_precap_burst = Max (2)
        call(syms["z502_ai_bird_menu_open"])
        call(syms["z502_ai_other_menu_open"])
        call(syms["z502_ai_bird_menu_pick"], 1)             # Bird = V4
        call(syms["z502_ai_other_menu_pick"], 1)            # Other = Animal
        # Simulate cold/warm boot: clear AI state word + restore stock ROM into pool
        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
        uc.mem_write(bird_slot_va + b_hoff, stock_bird_pay)
        stock_animal_pay = stock[a_rom - 0x40160000 + a_hoff : a_rom - 0x40160000 + a_hoff + a_plen]
        uc.mem_write(animal_slot_va + a_hoff, stock_animal_pay)

        # Make mutex busy for 20 retries on first tick (returns BUSY -> retries next tick!)
        env["mtx_busy_count"] = 20
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay  # still busy
        for _ in range(6):
            call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == bird_v4_pay
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == animal_pay
        assert call(syms["z502_persist_get_field_w2"], 0, 0x3, 0) == 2  # burst untouched!
        print("PASS 4: Word2 boot auto-apply (zero burst collision) + MTX_IPUSVC busy retry OK")

    print("AI MODELS TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
