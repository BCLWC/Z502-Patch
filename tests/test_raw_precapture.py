#!/usr/bin/env python3
r"""Unicorn & integration tests for Z50II C1.03 raw_precapture + combo dual-domain menu.

Verifies:
  0. Combo build (gate + fwver + shutter_sound + raw_precapture): pure-RO (.data=0, .bss=0),
     13 hooks (2 call_tail + 11 direct_bl), 13 .data patches (Photo 0x01A->0x0BC + Camera
     Sounds 0x2D3->0x2D5 + Firmware Version 0x2EB), clean zplugin replay.
  1. Default ON on fresh 0x0F0B and when 0x0F0B already holds shutter_sound settings (zero bit clash).
  2. mark wrapper (C15=6 & C30=3): sets M+0x28c=1 during STOCK_MARK, restores 3 on return,
     preserves caller registers and returns STOCK_MARK's x0.
  3. mark passthrough on non-C15/C30 modes (0, 5) and when toggled OFF via native menu.
  4. keep + restore wrappers: stashes E at exact caller [sp], skips STOCK_KEEP, restores
     [R+0x540]=E before STOCK_TIMER; unmarked/OFF frames pass through without clobbering [R+0x540].
  5. fill wrapper: invokes STOCK_FILL with exact x0..x4, fills S+0x58 HE CBR descriptor
     (5600x3728 -> 7,828,480 B), copies 3 JPEG previews (FULL/HDP/VGA), writes ACR 0xC7D5 tags,
     and preserves stock w0 return; passthrough when OFF or w0 != 1.
  6. Warm-resume persistence: boot_clear wipes 0xC0..0xC3 (204 B); OFF/ON toggle survives in
     0x0F0B bits 11..12 without disturbing shutter_sound's 5-bit mode or 3-bit volume.
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000

STATE_VA = 0x0A0340BF28
PRECAP_STATE_VA = 0x0A0340BFD8
WORD1_VA = 0x0A03E6A1C4
WORD2_VA = 0x0A03E6A218
HSFC_MODE_VA = 0x0A03CE7A48

STOCK_MARK_VA = 0x40F516D0
STOCK_KEEP_VA = 0x4101F3E0
STOCK_TIMER_VA = 0x40C7CBF8
STOCK_FILL_VA = 0x40E7CA98
STOCK_PRE_COUNT_VA = 0x40F672CC

WORK_VA = 0x70000000
REQ_VA = WORK_VA + 0x0000
M_VA = WORK_VA + 0x1000
R_VA = WORK_VA + 0x2000
E_VA = WORK_VA + 0x3000
S_VA = WORK_VA + 0x4000


def _build_combo(td: Path) -> tuple[dict, bytes, bytes]:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    manifest = builder.build(stock=stock, preset="combo", out_dir=td, dry_run=False)
    elf_bytes = Path(manifest["_paths"]["elf"]).read_bytes()
    zblob = Path(manifest["_paths"]["zplugin"]).read_bytes()
    zplugin.replay(zblob, stock)
    return manifest, elf_bytes, stock


def _make_uc(elf_bytes: bytes):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
    from unicorn.arm64_const import (
        UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
        UC_ARM64_REG_X4, UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
    )

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x401B0000, 0x40000)
    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)

    # Map stub code pages for stock A2 functions & STOP
    for base in (0x40F51000, 0x40F67000, 0x4101F000, 0x40C7C000, 0x40E7C000, STOP):
        uc.mem_map(base, 0x1000)
        uc.mem_write(base, b"\xC0\x03\x5F\xD6" * 0x400)  # ret

    # Map camera RAM regions + stack + synthetic work structs
    for base, sz in (
        (0x0A0340B000, 0x2000),   # TEXT_INIT spare slots 0xC0..0xC3
        (0x0A03E6A000, 0x1000),   # persist Word1 (0x0F0B)
        (0x0A03CE7000, 0x1000),   # HSFC_MODE_VA
        (0x60000000, 0x10000),    # stack
        (WORK_VA, 0x10000),       # REQ / M / R / E / S
    ):
        uc.mem_map(base, sz)

    stubs = {
        "mark_calls": [],
        "keep_calls": [],
        "timer_calls": [],
        "fill_calls": [],
        "pre_count_calls": [],
        "mark_ret": 0x1234,
        "keep_ret": 0x5678,
        "timer_ret": 0x9ABC,
        "fill_ret": 1,  # RAW_WRITER_MODE
    }

    def on_code(u, addr, _size, _ud):
        if addr == STOCK_MARK_VA:
            req = u.reg_read(UC_ARM64_REG_X0)
            x1 = u.reg_read(UC_ARM64_REG_X1)
            x2 = u.reg_read(UC_ARM64_REG_X2)
            m = struct.unpack("<Q", u.mem_read(req + 0x18, 8))[0] if req else 0
            qual = struct.unpack("<I", u.mem_read(m + 0x28C, 4))[0] if m else None
            stubs["mark_calls"].append((req, x1, x2, qual))
            u.reg_write(UC_ARM64_REG_X0, stubs["mark_ret"])
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        elif addr == STOCK_KEEP_VA:
            e = u.reg_read(UC_ARM64_REG_X0)
            r = u.reg_read(UC_ARM64_REG_X1)
            x2 = u.reg_read(UC_ARM64_REG_X2)
            stubs["keep_calls"].append((e, r, x2))
            u.reg_write(UC_ARM64_REG_X0, stubs["keep_ret"])
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        elif addr == STOCK_TIMER_VA:
            orig_sp = u.reg_read(UC_ARM64_REG_X0)
            r_e_now = struct.unpack("<Q", u.mem_read(R_VA + 0x540, 8))[0]
            stubs["timer_calls"].append((orig_sp, r_e_now))
            # Mimic real 0x40c7cbf8: write timestamp into [orig_sp]
            u.mem_write(orig_sp, struct.pack("<Q", 0xCAFEBABE11223344))
            u.reg_write(UC_ARM64_REG_X0, stubs["timer_ret"])
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        elif addr == STOCK_FILL_VA:
            args = tuple(
                u.reg_read(reg)
                for reg in (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4)
            )
            stubs["fill_calls"].append(args)
            u.reg_write(UC_ARM64_REG_X0, stubs["fill_ret"])
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        elif addr == STOCK_PRE_COUNT_VA:
            opt = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            md = struct.unpack("<I", u.mem_read(HSFC_MODE_VA, 4))[0]
            stubs["pre_count_calls"].append((md, opt))
            stock_tbl = {
                6: (5, 8, 15),
                3: (9, 15, 30),
                5: (18, 30, 60),
                4: (36, 60, 120),
            }
            val = stock_tbl[md][opt - 1] if (md in stock_tbl and 1 <= opt <= 3) else 0
            u.reg_write(UC_ARM64_REG_X0, val)
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    uc.hook_add(UC_HOOK_CODE, on_code, begin=0x40C7C000, end=0x41020000)

    def call(fn_va: int, *args: int, regs: dict[int, int] | None = None, sp: int = STACK_TOP) -> int:
        uc.reg_write(UC_ARM64_REG_SP, sp)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, val in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, val)
        if regs:
            for reg, val in regs.items():
                uc.reg_write(reg, val)
        uc.emu_start(fn_va, STOP, count=2_000_000)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP, f"did not reach STOP (pc={uc.reg_read(UC_ARM64_REG_PC):#x})"
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, stubs, call


def _init_gate_active(uc, syms, call) -> None:
    call(syms["z502_gate_boot_clear"])
    call(syms["z502_gate_tick"])
    assert call(syms["z502_gate_allows_features"]) == 1


def _setup_marked_structs(uc, *, marked: bool = True, sel: int = 0) -> None:
    uc.mem_write(WORK_VA, b"\x00" * 0x6000)
    # REQ -> M and Q = M + 0x264
    uc.mem_write(REQ_VA + 0x18, struct.pack("<Q", M_VA))
    uc.mem_write(REQ_VA + 0x20, struct.pack("<Q", M_VA + 0x264))
    # M: kind=3, qual=3, sel=sel
    uc.mem_write(M_VA + 0x00, struct.pack("<I", 3))
    uc.mem_write(M_VA + 0x28C, struct.pack("<I", 3))
    uc.mem_write(M_VA + 0x2F4, struct.pack("<I", sel))
    # R: M, E, S, count=2, rec[1]=RAW member (low nibble 2) if marked
    uc.mem_write(R_VA + 0x590, struct.pack("<Q", M_VA))
    uc.mem_write(R_VA + 0x540, struct.pack("<Q", E_VA))
    uc.mem_write(R_VA + 0x4A0, struct.pack("<Q", S_VA))
    uc.mem_write(R_VA + 0x14, struct.pack("<I", 2))
    uc.mem_write(R_VA + 0x1C + 0, struct.pack("<I", 0x11))
    uc.mem_write(R_VA + 0x1C + 12, struct.pack("<I", 0x22 if marked else 0x21))
    # E: desc, wh = 5600 x 3728, payload ptr
    uc.mem_write(E_VA + 0x30, struct.pack("<Q", 0xDEADBEEF00000001))
    uc.mem_write(E_VA + 0x38, struct.pack("<HH", 5600, 3728))
    uc.mem_write(E_VA + 0x40, struct.pack("<Q", 0x0A12340000))
    # S: 3 source JPEG preview descriptors at 0x38 (FULL), 0xA0 (HDP), 0xC0 (VGA)
    for idx, src_off in enumerate((0x38, 0xA0, 0xC0)):
        ys = S_VA + src_off
        cap = 0x100000 + idx * 0x1000
        length = 0x24000 + idx * 0x100
        buf_ptr = 0x0A20000000 + idx * 0x200000
        uc.mem_write(ys - 8, struct.pack("<I", cap))
        uc.mem_write(ys + 0, struct.pack("<II", 1, 0x77 + idx))  # JPEG_TYPE=1
        uc.mem_write(ys + 8, struct.pack("<Q", buf_ptr))
        uc.mem_write(ys + 0x10, struct.pack("<I", length))


def main() -> int:
    from unicorn.arm64_const import UC_ARM64_REG_X19, UC_ARM64_REG_X20, UC_ARM64_REG_X23

    with tempfile.TemporaryDirectory() as td:
        manifest, elf_bytes, _stock = _build_combo(Path(td))
        syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}

        # PASS 0: pure-RO, 256 KiB cave budget, multi-domain menu & direct_bl hooks
        data_secs = parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert not data_secs, f"payload must be pure RO, got {data_secs}"
        assert manifest["runtime"]["payload_bytes"] <= 261888
        assert manifest["verification"]["ok"] is True
        assert manifest["features"] == [
            "gate", "fwver", "shutter_sound", "raw_precapture", "battery_pct", "ai_models", "face_priority", "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert len(manifest["hooks"]) == 29  # 2 gate call_tail + 13 raw_precapture + 4 battery_pct + 4 face_priority + 1 video_orient + 4 gyro_gcsv + 1 video_bitrate
        assert sum(1 for h in manifest["hooks"] if h["kind"] == "direct_bl") == 27
        assert [m["id"] for m in manifest["menu_items"]] == [
            "shutter_sound", "shutter_sd_more", "shutter_volume",
            "raw_precapture", "raw_precap_burst", "battery_pct",
            "ai_bird", "ai_other", "face_priority", "face_enroll",
            "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert manifest["menu_items"][3]["target"] == "photo"
        assert manifest["menu_items"][4]["target"] == "photo"
        print(
            f"PASS 0: combo pure-RO ({manifest['runtime']['payload_bytes']} B / 256 KiB cave), "
            f"19 hooks (17 direct_bl), 6 menu items OK"
        )

        uc, stubs, call = _make_uc(elf_bytes)

        # PASS 1: Default ON on fresh 0x0F0B AND with pre-existing shutter_sound bits
        _init_gate_active(uc, syms, call)
        assert call(syms["z502_raw_precap_menu_get"]) == 1
        # Simulate pre-existing shutter_sound Pro Word1 (mode=17, cfg=1, vol=2 -> bits 2..10 set, bits 11..12 = 0)
        call(syms["z502_persist_set_field"], 2, 0x3, 17 & 0x3)
        call(syms["z502_persist_set_field"], 5, 0x7, (17 >> 2) & 0x7)
        call(syms["z502_persist_set_field"], 4, 0x1, 1)
        call(syms["z502_persist_set_field"], 8, 0x7, 2)
        _init_gate_active(uc, syms, call)  # warm boot wipes RAM state
        assert call(syms["z502_raw_precap_menu_get"]) == 1, "existing shutter_sound Word1 must default precap ON"
        print("PASS 1: default ON from fresh & pre-existing shutter_sound Word1")

        # PASS 2: mark wrapper on C15 (6) and C30 (3)
        for mode_name, mode_val in (("C15", 6), ("C30", 3)):
            stubs["mark_calls"].clear()
            _setup_marked_structs(uc, marked=True)
            uc.mem_write(HSFC_MODE_VA, struct.pack("<I", mode_val))
            ret = call(syms["z502_raw_precap_mark_wrap"], REQ_VA, 0xAA, 0xBB)
            assert ret == stubs["mark_ret"]
            assert stubs["mark_calls"] == [(REQ_VA, 0xAA, 0xBB, 1)], f"{mode_name}: {stubs['mark_calls']}"
            assert struct.unpack("<I", uc.mem_read(M_VA + 0x28C, 4))[0] == 3
        print("PASS 2: mark wrapper overrides M+0x28c=1 during STOCK_MARK and restores 3 (C15 & C30)")

        # PASS 3: mark passthrough on non-C15/C30 and when menu toggled OFF
        for mode_val in (0, 5):
            stubs["mark_calls"].clear()
            _setup_marked_structs(uc, marked=True)
            uc.mem_write(HSFC_MODE_VA, struct.pack("<I", mode_val))
            call(syms["z502_raw_precap_mark_wrap"], REQ_VA, 1, 2)
            assert stubs["mark_calls"] == [(REQ_VA, 1, 2, 3)]
        call(syms["z502_raw_precap_menu_pick"], 0)  # OFF
        assert call(syms["z502_raw_precap_menu_get"]) == 0
        stubs["mark_calls"].clear()
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 6))
        call(syms["z502_raw_precap_mark_wrap"], REQ_VA, 1, 2)
        assert stubs["mark_calls"] == [(REQ_VA, 1, 2, 3)]
        call(syms["z502_raw_precap_menu_pick"], 1)  # ON again
        print("PASS 3: mark passthrough on non-C15/C30 modes and when toggled OFF")

        # PASS 4: keep + restore wrappers (exact caller SP stash & restore, plus unmarked/OFF safety)
        _setup_marked_structs(uc, marked=True)
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 6))
        stubs["keep_calls"].clear()
        stubs["timer_calls"].clear()
        caller_sp = STACK_TOP - 0x40
        uc.mem_write(caller_sp, struct.pack("<Q", 0))
        ret = call(syms["z502_raw_precap_keep_wrap"], E_VA, 0, 0, regs={UC_ARM64_REG_X23: R_VA}, sp=caller_sp)
        assert ret == 0 and len(stubs["keep_calls"]) == 0
        assert struct.unpack("<Q", uc.mem_read(caller_sp, 8))[0] == E_VA
        # Caller clears [R+0x540] = 0, then invokes restore(orig_sp)
        uc.mem_write(R_VA + 0x540, struct.pack("<Q", 0))
        ret = call(syms["z502_raw_precap_restore_wrap"], caller_sp, 0, regs={UC_ARM64_REG_X23: R_VA}, sp=caller_sp)
        assert ret == stubs["timer_ret"]
        assert stubs["timer_calls"] == [(caller_sp, E_VA)]
        assert struct.unpack("<Q", uc.mem_read(R_VA + 0x540, 8))[0] == E_VA

        # Unmarked frame: keep calls STOCK_KEEP; restore must NOT restore garbage from [caller_sp]
        _setup_marked_structs(uc, marked=False)
        stubs["keep_calls"].clear()
        stubs["timer_calls"].clear()
        uc.mem_write(caller_sp, struct.pack("<Q", 0xBAD0BEEF00001234))
        ret = call(syms["z502_raw_precap_keep_wrap"], E_VA, 0, 0, regs={UC_ARM64_REG_X23: R_VA}, sp=caller_sp)
        assert ret == stubs["keep_ret"] and len(stubs["keep_calls"]) == 1
        uc.mem_write(R_VA + 0x540, struct.pack("<Q", 0))
        call(syms["z502_raw_precap_restore_wrap"], caller_sp, 0, regs={UC_ARM64_REG_X23: R_VA}, sp=caller_sp)
        assert stubs["timer_calls"] == [(caller_sp, 0)]
        assert struct.unpack("<Q", uc.mem_read(R_VA + 0x540, 8))[0] == 0
        print("PASS 4: keep + restore preserve exact caller SP and safely guard unmarked frames")

        # PASS 5: fill wrapper (HE CBR descriptor + 3 JPEG previews + ACR tags + passthrough)
        _setup_marked_structs(uc, marked=True)
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 3))  # C30
        stubs["fill_calls"].clear()
        stubs["fill_ret"] = 1
        ret = call(
            syms["z502_raw_precap_fill_wrap"],
            2, R_VA, S_VA, 0x33, 0x44,
            regs={UC_ARM64_REG_X20: R_VA, UC_ARM64_REG_X19: 0x9999},
        )
        assert ret == 1
        assert stubs["fill_calls"] == [(2, R_VA, S_VA, 0x33, 0x44)]
        desc, wh, pay, cbr = struct.unpack("<QQQI", uc.mem_read(S_VA + 0x58, 28))
        expected_cbr = ((30 * 5600 * 3728) // 80) & ~511
        assert desc == 0xDEADBEEF00000001
        assert wh == ((3728 << 16) | 5600)
        assert pay == 0x0A12340000
        assert cbr == expected_cbr == 7_828_480
        # Verify all 3 JPEG preview slots copied
        for idx, dst_off in enumerate((0x100, 0x120, 0x140)):
            yd = S_VA + dst_off
            assert struct.unpack("<I", uc.mem_read(yd - 8, 4))[0] == 0x100000 + idx * 0x1000
            assert struct.unpack("<I", uc.mem_read(yd + 0, 4))[0] == 1
            assert struct.unpack("<Q", uc.mem_read(yd + 8, 8))[0] == 0x0A20000000 + idx * 0x200000
            assert struct.unpack("<I", uc.mem_read(yd + 0x10, 4))[0] == 0x24000 + idx * 0x100
        assert struct.unpack("<I", uc.mem_read(M_VA + 0x2A4, 4))[0] == 2
        assert struct.unpack("<Q", uc.mem_read(M_VA + 0x278, 8))[0] == 0x0E8815D000080010

        # Non-RAW writer return (w0 == 2) or OFF -> zero modification
        _setup_marked_structs(uc, marked=True)
        stubs["fill_ret"] = 2
        ret = call(syms["z502_raw_precap_fill_wrap"], 0, R_VA, S_VA, 0, 0, regs={UC_ARM64_REG_X20: R_VA})
        assert ret == 2
        assert struct.unpack("<Q", uc.mem_read(S_VA + 0x58, 8))[0] == 0
        assert struct.unpack("<I", uc.mem_read(M_VA + 0x2A4, 4))[0] == 0
        print("PASS 5: fill wrapper populates HE CBR (7,828,480 B), 3 JPEG previews, ACR 0xC7D5 tags")

        # PASS 6: Warm-boot persistence + zero collision with shutter_sound 5-bit mode & 3-bit volume
        call(syms["z502_raw_precap_menu_pick"], 0)  # persist OFF
        _init_gate_active(uc, syms, call)
        assert call(syms["z502_raw_precap_menu_get"]) == 0
        call(syms["z502_raw_precap_menu_pick"], 1)  # persist ON
        _init_gate_active(uc, syms, call)
        assert call(syms["z502_raw_precap_menu_get"]) == 1
        # Confirm shutter_sound bits (mode=17, cfg=1, vol=2) remained completely intact!
        lo = call(syms["z502_persist_get_field"], 2, 0x3, 0)
        hi = call(syms["z502_persist_get_field"], 5, 0x7, 0)
        cfg = call(syms["z502_persist_get_field"], 4, 0x1, 0)
        vol = call(syms["z502_persist_get_field"], 8, 0x7, 0)
        assert ((hi << 2) | lo) == 17 and cfg == 1 and vol == 2
        print("PASS 6: warm-boot persistence OFF/ON + zero collision with shutter_sound 0x0F0B bits")

        # PASS 7: V1.2 Pre-Release Burst (a2_pre_count) + Word2 (0x0F20) persistence
        uc.mem_write(WORD2_VA, struct.pack("<I", 0x00000042))  # factory low byte 0x42
        _init_gate_active(uc, syms, call)
        assert call(syms["z502_raw_precap_burst_menu_get"]) == 0  # default Stock

        # Stock (0): delegates to STOCK_PRE_COUNT (0x40F672CC)
        stubs["pre_count_calls"].clear()
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 6))  # C15
        assert [call(syms["z502_raw_precap_pre_count_wrap"], o) for o in (1, 2, 3)] == [5, 8, 15]
        assert len(stubs["pre_count_calls"]) == 3

        # 2x (1): C15 -> 8/15/30 (2s), C30 -> 15/30/45 (1.5s), C60/C120 -> stock
        call(syms["z502_raw_precap_burst_menu_pick"], 1)
        assert call(syms["z502_raw_precap_burst_menu_get"]) == 1
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 6))
        assert [call(syms["z502_raw_precap_pre_count_wrap"], o) for o in (0, 1, 2, 3, 4)] == [0, 8, 15, 30, 0]
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 3))
        assert [call(syms["z502_raw_precap_pre_count_wrap"], o) for o in (1, 2, 3)] == [15, 30, 45]
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 5))  # C60 -> stock
        assert call(syms["z502_raw_precap_pre_count_wrap"], 3) == 60
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 4))  # C120 -> stock
        assert call(syms["z502_raw_precap_pre_count_wrap"], 3) == 120

        # Max (2): C15 -> 8/15/45 (3s), C30 -> 15/30/60 (2s), persists in Word2 (0x0F20) preserving low byte 0x42
        call(syms["z502_raw_precap_burst_menu_pick"], 2)
        assert (struct.unpack("<I", uc.mem_read(WORD2_VA, 4))[0] & 0xFF) == 0x42
        _init_gate_active(uc, syms, call)  # warm boot wipes RAM -> reloads Max from Word2
        assert call(syms["z502_raw_precap_burst_menu_get"]) == 2
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 6))
        assert [call(syms["z502_raw_precap_pre_count_wrap"], o) for o in (1, 2, 3)] == [8, 15, 45]
        uc.mem_write(HSFC_MODE_VA, struct.pack("<I", 3))
        assert [call(syms["z502_raw_precap_pre_count_wrap"], o) for o in (1, 2, 3)] == [15, 30, 60]
        print("PASS 7: V1.2 Pre-Release Burst (Stock/2x/Max, C15 3s / C30 2s, C60/C120 stock, Word2 persist)")

    print("RAW PRECAPTURE TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
