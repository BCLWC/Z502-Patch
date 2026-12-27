#!/usr/bin/env python3
"""Unicorn & build tests for Z50II C1.03 Video Bitrate Control (video_bitrate).

Verifies:
  0. Both `video_bitrate` and 7-in-1 `combo` presets build pure-RO (.data=0, .bss=0),
     patch the unique Wave5 VPU_EncOpen -> CheckEncOpenParam site (0x40C44D8C -> 0x40C414B8),
     register bilingual Video Menu (0x105 -> 0x114) item (`Video Bitrate` / `视频码率`),
     and replay cleanly through zplugin.
  1. Word3 (0x0F2C @ 0x0A03E6A248) bits 0..2 persist all 6 tiers (0..5) preserving stock byte.
  2. H.265 4K30 (180 Mbps), 4K60 (360 Mbps -> 600 Mbps clamp), and H.264 1080p30 (45 Mbps)
     scale bit-exact across 0.5x / 0.75x / 1.0x / 1.25x / 1.5x / 2.0x.
  3. Fail-safe rollback: if stock CheckEncOpenParam rejects a scaled rate (rc != 0),
     wrapper restores original stock bitrate and retries so recording never fails.
  4. Non-video format, zero bitrate (still HEIF), and gate FLAG_DISABLED pass through untouched.
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
POP_VA = 0x70000000


def _make_uc(elf_bytes: bytes):
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn.arm64_const import (
        UC_ARM64_REG_LR,
        UC_ARM64_REG_SP,
        UC_ARM64_REG_X0,
    )

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x401B0000, 0x40000)
    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)

    for base in (0x40C41000, STOP):
        uc.mem_map(base, 0x1000)
        uc.mem_write(base, b"\xC0\x03\x5F\xD6" * 0x400)

    for base, sz in (
        (0x0A0340B000, 0x2000),  # gate state
        (0x0A03E6A000, 0x1000),  # Word1/Word2/Word3
        (0x60000000, 0x10000),   # stack
        (POP_VA, 0x1000),        # EncOpenParam struct
    ):
        uc.mem_map(base, sz)

    env = {"calls": [], "reject_above": 700_000_000, "reject_crop": False}

    def on_code(u, addr, _sz, _ud):
        if addr == FW_FUNCS.VPU_CHECK_ENC_OPEN_PARAM:
            pop = u.reg_read(UC_ARM64_REG_X0)
            if pop == 0:
                env["calls"].append(None)
                u.reg_write(UC_ARM64_REG_X0, 0)
                return
            br = struct.unpack("<I", u.mem_read(pop + 0x90, 4))[0]
            crop_words = struct.unpack("<4I", u.mem_read(pop + 0xD0, 16))
            env["calls"].append(br)
            rc = 3 if br > env["reject_above"] else 0
            if env["reject_crop"] and any(crop_words):
                rc = 7
            u.reg_write(UC_ARM64_REG_X0, rc)

    uc.hook_add(UC_HOOK_CODE, on_code)

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, a in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, a)
        uc.emu_start(fn_va, STOP, count=200000)
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, env, call


def main() -> int:
    stock_path = Path(os.environ.get("Z502_STOCK_EG", ""))
    if not stock_path.is_file():
        print("SKIP: Z502_STOCK_EG not set")
        return 0
    stock = stock_path.read_bytes()

    with tempfile.TemporaryDirectory() as td:
        m_solo = builder.build(stock=stock, preset="video_bitrate", out_dir=Path(td) / "solo", dry_run=False)
        assert not parse_sections(Path(m_solo["_paths"]["elf"]).read_bytes(), wanted=(".data", ".bss"))
        assert m_solo["verification"]["ok"] is True
        zplugin.replay(Path(m_solo["_paths"]["zplugin"]).read_bytes(), stock)

        m_combo = builder.build(stock=stock, preset="combo", out_dir=Path(td) / "combo", dry_run=False)
        elf_bytes = Path(m_combo["_paths"]["elf"]).read_bytes()
        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert m_combo["runtime"]["payload_bytes"] <= 261888
        assert m_combo["verification"]["ok"] is True
        zplugin.replay(Path(m_combo["_paths"]["zplugin"]).read_bytes(), stock)
        menu_ids = [m["id"] for m in m_combo["menu_items"]]
        assert "video_bitrate" in menu_ids
        assert "视频码率".encode("utf-8") in elf_bytes
        print(
            f"PASS 0: video_bitrate + combo pure-RO ({m_combo['runtime']['payload_bytes']} B), "
            f"{len(menu_ids)} bilingual menus (incl. 视频码率), zplugin replay OK"
        )

        syms = {k: int(v, 16) for k, v in m_combo["runtime"]["symbols"].items()}
        uc, env, call = _make_uc(elf_bytes)
        call(syms["z502_gate_tick"])
        uc.mem_write(FW_DATA.PERSIST_WORD3_CANDIDATE_VA, struct.pack("<I", 0x00000055))

        # PASS 1: Word3 persistence across all 6 tiers preserving low byte 0x55
        for mode in (0, 1, 2, 3, 4, 5, 0):
            call(syms["z502_video_bitrate_menu_pick"], mode)
            assert call(syms["z502_video_bitrate_menu_get"]) == mode
            w3 = struct.unpack("<I", uc.mem_read(FW_DATA.PERSIST_WORD3_CANDIDATE_VA, 4))[0]
            assert (w3 & 0xFF) == 0x55
        print("PASS 1: Word3 (0x0F2C) 6-tier persistence & stock low-byte preservation verified")

        def run_open(fmt: int, fps: int, br: int) -> tuple[int, int]:
            env["calls"].clear()
            uc.mem_write(POP_VA, b"\x00" * 0x470)
            uc.mem_write(POP_VA + 0x0C, struct.pack("<I", fmt))
            uc.mem_write(POP_VA + 0x24, struct.pack("<I", fps))
            uc.mem_write(POP_VA + 0x90, struct.pack("<I", br))
            uc.mem_write(POP_VA + 0x9C, struct.pack("<I", 1))
            rc = call(syms["z502_video_bitrate_check_param"], POP_VA)
            out_br = struct.unpack("<I", uc.mem_read(POP_VA + 0x90, 4))[0]
            return rc, out_br

        # PASS 2: Exact bitrate scaling (H.265 4K30, H.265 4K60 clamped <= 600 Mbps, H.264 1080p30)
        expected_4k30 = [180_000_000, 90_000_000, 135_000_000, 225_000_000, 270_000_000, 360_000_000]
        expected_4k60 = [360_000_000, 180_000_000, 270_000_000, 450_000_000, 540_000_000, 600_000_000]
        expected_1080 = [45_000_000, 22_500_000, 33_750_000, 56_250_000, 67_500_000, 90_000_000]
        for mode in range(6):
            call(syms["z502_video_bitrate_menu_pick"], mode)
            assert run_open(0xC, 30, 180_000_000) == (0, expected_4k30[mode])
            assert run_open(0xC, 60, 360_000_000) == (0, expected_4k60[mode])
            assert run_open(0x0, 30, 45_000_000) == (0, expected_1080[mode])
        print("PASS 2: H.265 4K30/4K60 (600 Mbps clamp) & H.264 1080p30 scaling verified across all 6 tiers")

        # PASS 3: Fail-safe rollback if Wave5 rejects scaled rate
        call(syms["z502_video_bitrate_menu_pick"], 5)  # 2.0x -> 360 Mbps
        env["reject_above"] = 250_000_000
        rc, out_br = run_open(0xC, 30, 180_000_000)
        assert rc == 0 and out_br == 180_000_000 and env["calls"] == [360_000_000, 180_000_000]
        env["reject_above"] = 700_000_000
        print("PASS 3: Fail-safe rollback restores stock bitrate if Wave5 validator rejects scaled rate")

        # PASS 4: Guards (non-video format, zero bitrate, gate disabled)
        assert run_open(0x5, 30, 180_000_000) == (0, 180_000_000)
        assert run_open(0xC, 30, 0) == (0, 0)
        # Set FLAG_DISABLED (bit 1) in gate state (+0x10)
        fl = struct.unpack("<I", uc.mem_read(FW_DATA.GATE_STATE_VA + 0x10, 4))[0]
        uc.mem_write(FW_DATA.GATE_STATE_VA + 0x10, struct.pack("<I", fl | 2))
        assert run_open(0xC, 30, 180_000_000) == (0, 180_000_000)
        uc.mem_write(FW_DATA.GATE_STATE_VA + 0x10, struct.pack("<I", fl))
        print("PASS 4: Non-video, zero-bitrate & gate-disabled passthrough guards verified")

        def run_open_ex(fmt, fps, br, pw=0, ph=0, conf=(0, 0, 0, 0)):
            env["calls"].clear()
            uc.mem_write(POP_VA, b"\x00" * 0x470)
            uc.mem_write(POP_VA + 0x0C, struct.pack("<I", fmt))
            uc.mem_write(POP_VA + 0x14, struct.pack("<I", pw))
            uc.mem_write(POP_VA + 0x18, struct.pack("<I", ph))
            uc.mem_write(POP_VA + 0x24, struct.pack("<I", fps))
            uc.mem_write(POP_VA + 0x90, struct.pack("<I", br))
            uc.mem_write(POP_VA + 0x9C, struct.pack("<I", 1))
            uc.mem_write(POP_VA + 0xD0, struct.pack("<4I", *conf))
            rc = call(syms["z502_video_bitrate_check_param"], POP_VA)
            out_br = struct.unpack("<I", uc.mem_read(POP_VA + 0x90, 4))[0]
            out_conf = struct.unpack("<4I", uc.mem_read(POP_VA + 0xD0, 16))
            return rc, out_br, out_conf

        env["calls"].clear()
        assert call(syms["z502_video_bitrate_check_param"], 0) == 0
        assert env["calls"] == [None]
        call(syms["z502_video_bitrate_menu_pick"], 9)
        assert call(syms["z502_video_bitrate_menu_get"]) == 0
        call(syms["z502_persist_set_field_w3"], 0, 7, 6)
        assert call(syms["z502_video_bitrate_menu_get"]) == 0
        call(syms["z502_video_bitrate_menu_pick"], 1)
        rc, out_br, _conf = run_open_ex(0xC, 30, 1_000_000)
        assert rc == 0 and out_br == 2_000_000
        rc, out_br, _conf = run_open_ex(0xC, 3_000_000, 1_000_000)
        assert rc == 0 and out_br == 3_100_000
        rc, out_br, _conf = run_open_ex(0xC, 600_000_000, 1_000_000)
        assert rc == 0 and out_br == 2_000_000
        print("PASS NULL pop, invalid menu/persisted tier, minimum bitrate and fps-floor clamps OK")

        call(syms["z502_video_bitrate_menu_pick"], 5)
        call(syms["z502_frame_guides_menu_pick"], 2)
        rc, out_br, conf = run_open_ex(0xC, 30, 180_000_000, 3840, 2160)
        assert (rc, out_br, conf) == (0, 360_000_000, (278, 278, 0, 0)), (rc, out_br, conf)
        for conf_in, pw, ph, expected in (
            ((1, 0, 0, 0), 3840, 2160, (1, 0, 0, 0)),
            ((0xFFFE, 0, 0, 0), 3840, 2160, (0xFFFE, 0, 0, 0)),
            ((0, 0xFFFE, 0, 0), 3840, 2160, (0, 0xFFFE, 0, 0)),
            ((1000, 0, 0, 0), 1920, 1080, (1000, 0, 0, 0)),
        ):
            rc, out_br, out_conf = run_open_ex(0xC, 30, 180_000_000, pw, ph, conf_in)
            assert rc == 0 and out_br == 360_000_000 and out_conf == expected, (conf_in, out_conf)
        call(syms["z502_frame_guides_menu_pick"], 1)
        for conf_in, expected in (
            ((0, 0, 0xFFFE, 0), (0, 0, 0xFFFE, 0)),
            ((0, 0, 0, 0xFFFE), (0, 0, 0, 0xFFFE)),
            ((0, 0, 700, 0), (0, 0, 700, 0)),
        ):
            rc, out_br, out_conf = run_open_ex(0xC, 30, 180_000_000, 1920, 1080, conf_in)
            assert rc == 0 and out_br == 360_000_000 and out_conf == expected, (conf_in, out_conf)
        print("PASS crop conformance guards reject odd, overflow and oversized margins untouched")

        call(syms["z502_frame_guides_menu_pick"], 2)
        env["reject_crop"] = True
        rc, out_br, out_conf = run_open_ex(0xC, 30, 180_000_000, 3840, 2160)
        assert rc == 0 and out_br == 360_000_000 and out_conf == (0, 0, 0, 0)
        assert env["calls"] == [360_000_000, 360_000_000]
        env["reject_crop"] = False
        env["reject_above"] = 250_000_000
        rc, out_br, out_conf = run_open_ex(0xC, 30, 180_000_000, 3840, 2160)
        assert rc == 0 and out_br == 180_000_000 and out_conf == (0, 0, 0, 0)
        assert env["calls"] == [360_000_000, 360_000_000, 180_000_000]
        env["reject_above"] = 700_000_000
        print("PASS two-stage crop then bitrate rollback restores stock parameters")

        elf_solo = Path(m_solo["_paths"]["elf"]).read_bytes()
        syms_solo = {k: int(v, 16) for k, v in m_solo["runtime"]["symbols"].items()}
        uc_solo, env_solo, call_solo = _make_uc(elf_solo)
        assert "z502_frame_guides_crop_dims" not in syms_solo
        call_solo(syms_solo["z502_gate_tick"])
        call_solo(syms_solo["z502_video_bitrate_menu_pick"], 5)
        uc_solo.mem_write(POP_VA, b"\x00" * 0x470)
        uc_solo.mem_write(POP_VA + 0x0C, struct.pack("<I", 0xC))
        uc_solo.mem_write(POP_VA + 0x24, struct.pack("<I", 30))
        uc_solo.mem_write(POP_VA + 0x90, struct.pack("<I", 180_000_000))
        assert call_solo(syms_solo["z502_video_bitrate_check_param"], POP_VA) == 0
        assert struct.unpack("<I", uc_solo.mem_read(POP_VA + 0x90, 4))[0] == 360_000_000
        print("PASS standalone video_bitrate weak-null crop hook path OK")

        print("VIDEO BITRATE TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
