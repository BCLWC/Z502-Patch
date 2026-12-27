#!/usr/bin/env python3
"""Unicorn & build tests for Z50II C1.03 Video Recording Orientation (video_orient).

Verifies:
  0. Both `video_orient` and `combo` presets build pure-RO (.data=0, .bss=0), fit in the
     256 KiB cave, patch the unique Track-1 tkhd matrix site (0x40CF1E7C -> 0x40CE61F8),
     register the bilingual Video Menu (0x105 -> 0x114) item (`Video Orientation` / `视频记录方向`),
     and replay cleanly through zplugin.
  1. Off (default) mode passes through the stock 0-deg identity matrix untouched.
  2. Fixed modes (90 CW, 270 CCW, 180) write exact ISO 14496-12 / QuickTime Big-Endian
     36-byte display matrices into dst and preserve VO_MUX_MEMCPY's dst return value.
  3. Auto (Gravity) mode invokes the stock posture trio (0x40C8BFA0 -> 0x40C8BC4C ->
     0x40E9C0C4): orient=0 -> stock 0 deg, orient=1 -> 270 CW (EXIF 8), orient=2 -> 90 CW
     (EXIF 6), orient=3 -> stock 0 deg.
  4. Gate disabled (FLAG_DISABLED) forces stock passthrough; Word2 (0x0F20 bits 8..10)
     persistence does not disturb Pre-Release Burst (bits 0..1) or AI models (bits 2..7).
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

GATE_STATE_VA = 0x0A0340BF28
WORD2_VA = 0x0A03E6A218

FN_MUX_MEMCPY = 0x40CE61F8
FN_POSTURE_GET_VEC = 0x40C8BFA0
FN_POSTURE_GET_ID = 0x40C8BC4C
FN_POSTURE_TO_ORIENT = 0x40E9C0C4

WORK_VA = 0x70000000
DST_VA = WORK_VA + 0x0000
SRC_VA = WORK_VA + 0x0100

MAT_0   = struct.pack(">9I", 0x00010000, 0, 0,  0, 0x00010000, 0,  0, 0, 0x40000000)
MAT_90  = struct.pack(">9I", 0, 0x00010000, 0,  0xFFFF0000, 0, 0,  0, 0, 0x40000000)
MAT_270 = struct.pack(">9I", 0, 0xFFFF0000, 0,  0x00010000, 0, 0,  0, 0, 0x40000000)
MAT_180 = struct.pack(">9I", 0xFFFF0000, 0, 0,  0, 0xFFFF0000, 0,  0, 0, 0x40000000)


def _make_uc(elf_bytes: bytes):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
    from unicorn.arm64_const import (
        UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
        UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
    )

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x401B0000, 0x40000)
    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)

    for base in (0x40CE6000, 0x40C8B000, 0x40E9C000, STOP):
        uc.mem_map(base, 0x1000)
        uc.mem_write(base, b"\xC0\x03\x5F\xD6" * 0x400)

    for base, sz in (
        (0x0A0340B000, 0x2000),  # gate state
        (0x0A03E6A000, 0x1000),  # Word2
        (0x0A03700000, 0x10000), # tkhd / display dimension workspace
        (0x60000000, 0x10000),   # stack
        (WORK_VA, 0x1000),       # dst / src buffers
    ):
        uc.mem_map(base, sz)

    uc.mem_write(SRC_VA, MAT_0)

    env = {"posture_id": 0, "orient": 0, "vec_calls": 0, "memcpy_calls": 0}

    def on_code(u, addr, _size, _ud):
        if addr == FN_MUX_MEMCPY:
            dst = u.reg_read(UC_ARM64_REG_X0)
            src = u.reg_read(UC_ARM64_REG_X1)
            ln = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            u.mem_write(dst, bytes(u.mem_read(src, ln)))
            env["memcpy_calls"] += 1
            u.reg_write(UC_ARM64_REG_X0, dst)
        elif addr == FN_POSTURE_GET_VEC:
            out_va = u.reg_read(UC_ARM64_REG_X0)
            u.mem_write(out_va, struct.pack("<3I", 0x1111, 0x2222, 0x3333))
            env["vec_calls"] += 1
        elif addr == FN_POSTURE_GET_ID:
            u.reg_write(UC_ARM64_REG_X0, env["posture_id"])
        elif addr == FN_POSTURE_TO_ORIENT:
            u.reg_write(UC_ARM64_REG_X0, env["orient"])
        else:
            return
        u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    for fn_va in (FN_MUX_MEMCPY, FN_POSTURE_GET_VEC, FN_POSTURE_GET_ID, FN_POSTURE_TO_ORIENT):
        uc.hook_add(UC_HOOK_CODE, on_code, begin=fn_va, end=fn_va + 4)

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, val in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, val)
        uc.emu_start(fn_va, STOP, count=2_000_000)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, env, call


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()

    with tempfile.TemporaryDirectory() as td:
        # PASS 0: both video_orient and combo build pure-RO & replay cleanly
        m_solo = builder.build(stock=stock, preset="video_orient", out_dir=Path(td) / "solo", dry_run=False)
        assert not parse_sections(Path(m_solo["_paths"]["elf"]).read_bytes(), wanted=(".data", ".bss"))
        assert m_solo["verification"]["ok"] is True
        zplugin.replay(Path(m_solo["_paths"]["zplugin"]).read_bytes(), stock)

        m_combo = builder.build(stock=stock, preset="combo", out_dir=Path(td) / "combo", dry_run=False)
        elf_bytes = Path(m_combo["_paths"]["elf"]).read_bytes()
        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert m_combo["runtime"]["payload_bytes"] <= 261888
        assert m_combo["verification"]["ok"] is True
        zplugin.replay(Path(m_combo["_paths"]["zplugin"]).read_bytes(), stock)
        by_id = {m["id"]: m for m in m_combo["menu_items"]}
        assert "video_orient" in by_id and "gyro_gcsv" in by_id
        vo_menu = by_id["video_orient"]
        assert vo_menu["target"] == "video" and vo_menu["value_slot"] == vo_menu["label_slot"] + 1
        assert "视频记录方向".encode("utf-8") in elf_bytes
        print(
            f"PASS 0: video_orient + combo pure-RO ({m_combo['runtime']['payload_bytes']} B), "
            f"{len(by_id)} bilingual menus (incl. 视频记录方向 + Gyroflow 数据), zplugin replay OK"
        )

        syms = {k: int(v, 16) for k, v in m_combo["runtime"]["symbols"].items()}
        uc, env, call = _make_uc(elf_bytes)

        # PASS 1: Off (default) -> stock 0-deg matrix
        assert call(syms["z502_video_orient_menu_get"]) == 0
        ret = call(syms["z502_video_orient_tkhd_matrix"], DST_VA, SRC_VA, 36)
        assert ret == DST_VA and bytes(uc.mem_read(DST_VA, 36)) == MAT_0
        assert env["vec_calls"] == 0
        print("PASS 1: default Off passes stock 0-deg matrix untouched")

        # PASS 2: Fixed 90 CW, 270 CCW, 180
        for idx, expected in ((2, MAT_90), (3, MAT_270), (4, MAT_180)):
            call(syms["z502_video_orient_menu_pick"], idx)
            assert call(syms["z502_video_orient_menu_get"]) == idx
            uc.mem_write(DST_VA, b"\x00" * 36)
            ret = call(syms["z502_video_orient_tkhd_matrix"], DST_VA, SRC_VA, 36)
            assert ret == DST_VA and bytes(uc.mem_read(DST_VA, 36)) == expected
        print("PASS 2: fixed 90 CW / 270 CCW / 180 matrices verified byte-for-byte")

        # PASS 3: Auto (Gravity) mode -> follows live posture trio
        call(syms["z502_video_orient_menu_pick"], 1)  # Auto
        for orient_val, expected in ((0, MAT_0), (1, MAT_270), (2, MAT_90), (3, MAT_0)):
            env["orient"] = orient_val
            uc.mem_write(DST_VA, b"\x00" * 36)
            ret = call(syms["z502_video_orient_tkhd_matrix"], DST_VA, SRC_VA, 36)
            assert ret == DST_VA and bytes(uc.mem_read(DST_VA, 36)) == expected
        assert env["vec_calls"] == 4
        print("PASS 3: Auto (Gravity) mode maps orient 0/1/2/3 -> 0/270/90/0 deg OK")

        # PASS 4: Word2 bit isolation (burst bits 0..1, ai_bird bits 2..4, ai_other bits 5..7)
        call(syms["z502_persist_set_field_w2"], 0, 0x3, 2)  # burst = Max
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 4)  # ai_bird = V3_CAL
        call(syms["z502_persist_set_field_w2"], 5, 0x7, 3)  # ai_other = Airplane
        call(syms["z502_video_orient_menu_pick"], 3)        # 270 CCW
        assert call(syms["z502_persist_get_field_w2"], 0, 0x3, 0) == 2
        assert call(syms["z502_persist_get_field_w2"], 2, 0x7, 0) == 4
        assert call(syms["z502_persist_get_field_w2"], 5, 0x7, 0) == 3
        assert call(syms["z502_video_orient_menu_get"]) == 3
        print("PASS 4: Word2 (0x0F20) bits 8..10 persist with zero collision")

        call(syms["z502_video_orient_menu_pick"], 3)
        uc.mem_write(DST_VA, b"\x00" * 36)
        env["vec_calls"] = 0
        ret = call(syms["z502_video_orient_tkhd_matrix"], DST_VA, SRC_VA, 35)
        assert ret == DST_VA and bytes(uc.mem_read(DST_VA, 35)) == MAT_0[:35]
        assert env["vec_calls"] == 0
        call(syms["z502_video_orient_menu_pick"], 9)
        assert call(syms["z502_video_orient_menu_get"]) == 0
        call(syms["z502_persist_set_field_w2"], 8, 7, 5)
        assert call(syms["z502_video_orient_menu_get"]) == 0
        uc.mem_write(DST_VA, b"\x00" * 36)
        ret = call(syms["z502_video_orient_tkhd_matrix"], DST_VA, SRC_VA, 36)
        assert ret == DST_VA and bytes(uc.mem_read(DST_VA, 36)) == MAT_0
        call(syms["z502_video_orient_menu_pick"], 3)
        gate_va = GATE_STATE_VA
        flags = struct.unpack("<I", uc.mem_read(gate_va + 0x10, 4))[0]
        uc.mem_write(gate_va + 0x10, struct.pack("<I", flags | 2))
        uc.mem_write(DST_VA, b"\x00" * 36)
        env["vec_calls"] = 0
        ret = call(syms["z502_video_orient_tkhd_matrix"], DST_VA, SRC_VA, 36)
        assert ret == DST_VA and bytes(uc.mem_read(DST_VA, 36)) == MAT_0
        assert env["vec_calls"] == 0
        uc.mem_write(gate_va + 0x10, struct.pack("<I", flags))
        print("PASS length guard, invalid index/persisted value and gate-disabled passthrough OK")

        x19_va = 0x0A03708000
        dst_tkhd = x19_va + 0x12C
        call(syms["z502_video_orient_menu_pick"], 2)
        call(syms["z502_frame_guides_menu_pick"], 2)
        uc.mem_write(x19_va, b"\x00" * 0x600)
        uc.mem_write(x19_va + 0x518, struct.pack("<II", 3840 << 16, 2160 << 16))
        uc.mem_write(dst_tkhd, b"\x00" * 36)
        ret = call(syms["z502_video_orient_tkhd_matrix"], dst_tkhd, SRC_VA, 36)
        assert ret == dst_tkhd and bytes(uc.mem_read(dst_tkhd, 36)) == MAT_90
        tw, th = struct.unpack("<II", uc.mem_read(x19_va + 0x518, 8))
        assert (tw >> 16, th >> 16) == (3840, 1604)
        uc.mem_write(x19_va + 0x518, struct.pack("<II", (3840 << 16) | 1, 2160 << 16))
        call(syms["z502_video_orient_tkhd_matrix"], dst_tkhd, SRC_VA, 36)
        tw, th = struct.unpack("<II", uc.mem_read(x19_va + 0x518, 8))
        assert tw == (3840 << 16) | 1 and th == 2160 << 16
        for pw, ph in ((639, 2160), (9000, 2160), (3840, 359), (3840, 9000)):
            uc.mem_write(x19_va + 0x518, struct.pack("<II", pw << 16, ph << 16))
            call(syms["z502_video_orient_tkhd_matrix"], dst_tkhd, SRC_VA, 36)
            tw, th = struct.unpack("<II", uc.mem_read(x19_va + 0x518, 8))
            assert (tw >> 16, th >> 16) == (pw, ph)
        call(syms["z502_frame_guides_menu_pick"], 0)
        uc.mem_write(x19_va + 0x518, struct.pack("<II", 3840 << 16, 2160 << 16))
        call(syms["z502_video_orient_tkhd_matrix"], dst_tkhd, SRC_VA, 36)
        tw, th = struct.unpack("<II", uc.mem_read(x19_va + 0x518, 8))
        assert (tw >> 16, th >> 16) == (3840, 2160)
        print("PASS tkhd crop dimension sync and its address/low-bit/range/crop guards OK")

    print("VIDEO ORIENT TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
