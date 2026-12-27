#!/usr/bin/env python3
"""Unicorn and build tests for still-photo crop modes (XPan 65:24, 2.39:1, 4:5).

Covers standalone preset pure-RO build and hook/menu metadata, Word3 persistence,
stock 16:9 and 1:1 descriptor rewrites, slot mismatches, non-still raw sizes,
null output pointer, and gate-disabled passthrough.
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS  # noqa: E402
from features import resolve_features  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
WORK_VA = 0x70000000
CFG_VA = WORK_VA + 0x1000
OUT_VA = WORK_VA
WORD3_VA = FW_DATA.PERSIST_WORD3_CANDIDATE_VA
GATE_STATE_VA = FW_DATA.GATE_STATE_VA


def _make_uc(elf_bytes: bytes):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
    from unicorn.arm64_const import (
        UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_LR,
        UC_ARM64_REG_PC, UC_ARM64_REG_SP,
    )

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x401B0000, 0x40000)
    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)

    for base, sz in (
        (FW_FUNCS.ISP_CROP_BUILD & ~0xFFF, 0x1000),
        (STOP, 0x1000),
        (0x0A0340B000, 0x2000),
        (0x0A03E6A000, 0x1000),
        (0x60000000, 0x10000),
        (WORK_VA, 0x2000),
    ):
        uc.mem_map(base, sz)
    uc.mem_write(FW_FUNCS.ISP_CROP_BUILD, b"\xC0\x03\x5F\xD6" * 0x40)

    env = {
        "stock_calls": [],
        "stock": (5568, 3128, 5600, 3728, 16, 300),
    }

    def on_code(u, addr, _size, _ud):
        if addr != FW_FUNCS.ISP_CROP_BUILD:
            return
        cfg = u.reg_read(UC_ARM64_REG_X0)
        out = u.reg_read(UC_ARM64_REG_X1)
        env["stock_calls"].append((cfg, out))
        if out:
            w, h, raw_w, raw_h, crop_x, crop_y = env["stock"]
            u.mem_write(out, b"\x00" * 0x50)
            u.mem_write(out + 0x00, struct.pack("<HH", w, h))
            u.mem_write(out + 0x0C, struct.pack("<HH", raw_w, raw_h))
            u.mem_write(out + 0x24, struct.pack("<HHHH", w, w, w, h))
            u.mem_write(out + 0x44, struct.pack("<HH", crop_x, crop_y))
        u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    uc.hook_add(UC_HOOK_CODE, on_code, begin=FW_FUNCS.ISP_CROP_BUILD, end=FW_FUNCS.ISP_CROP_BUILD + 4)

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, val in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, val)
        uc.emu_start(fn_va, STOP, count=2_000_000)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, env, call


def _desc(uc) -> dict[str, int]:
    w, h, raw_w, raw_h, crop_x, crop_y = struct.unpack(
        "<6H", uc.mem_read(OUT_VA, 4) + uc.mem_read(OUT_VA + 0x0C, 4) + uc.mem_read(OUT_VA + 0x44, 4)
    )
    crop_w, crop_h, out_w2, out_h2 = struct.unpack("<4H", uc.mem_read(OUT_VA + 0x24, 8))
    return {
        "w": w, "h": h, "raw_w": raw_w, "raw_h": raw_h,
        "crop_x": crop_x, "crop_y": crop_y,
        "crop_w": crop_w, "crop_h": crop_h, "out_w2": out_w2, "out_h2": out_h2,
    }


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()

    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="photo_crop", out_dir=Path(td) / "solo", dry_run=False)
        assert manifest["features"] == ["gate", "fwver", "photo_crop"]
        assert manifest["verification"]["ok"] is True
        elf_bytes = Path(manifest["_paths"]["elf"]).read_bytes()
        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
        hooks = [h for h in manifest["hooks"] if h["feature"] == "photo_crop"]
        assert len(hooks) == 8 and all(h["kind"] == "direct_bl" for h in hooks)
        assert [m["id"] for m in manifest["menu_items"]] == ["photo_crop"]
        assert manifest["menu_items"][0]["title"] == "Photo Image Area+"
        feat = [f for f in resolve_features(["photo_crop"]) if f.name == "photo_crop"][0]
        spec = {m.id: m for m in feat.menu_items()}["photo_crop"]
        assert spec.title == "Photo Image Area+" and spec.title_zh == "拍照画幅扩展"
        print("PASS build: photo_crop standalone pure-RO, 8 direct_bl hooks, bilingual menu title OK")

        syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}
        uc, env, call = _make_uc(elf_bytes)
        call(syms["z502_gate_tick"])
        uc.mem_write(WORD3_VA, struct.pack("<I", 0x0000005A))
        assert call(syms["z502_photo_crop_menu_get"]) == 0
        for mode in (0, 1, 2, 3, 0):
            call(syms["z502_photo_crop_menu_pick"], mode)
            assert call(syms["z502_photo_crop_menu_get"]) == mode
            w3 = struct.unpack("<I", uc.mem_read(WORD3_VA, 4))[0]
            assert (w3 & 0xFF) == 0x5A
        call(syms["z502_photo_crop_menu_pick"], 99)
        assert call(syms["z502_photo_crop_menu_get"]) == 0
        print("PASS menu: Word3 bits 11..12 four modes, low-byte preservation, out-of-range pick fallback OK")

        env["stock"] = (5568, 3128, 5600, 3728, 16, 300)
        env["stock_calls"].clear()
        call(syms["z502_photo_crop_menu_pick"], 1)
        call(syms["z502_photo_crop_build_wrap"], CFG_VA, OUT_VA)
        d = _desc(uc)
        assert env["stock_calls"] == [(CFG_VA, OUT_VA)]
        assert (d["w"], d["h"], d["raw_w"], d["raw_h"], d["crop_x"], d["crop_y"]) == (5568, 2048, 5600, 3728, 16, 840), d
        assert d["crop_h"] == 2048 and d["out_h2"] == 2048 and d["crop_w"] == 5568 and d["out_w2"] == 5568, d
        call(syms["z502_photo_crop_menu_pick"], 2)
        call(syms["z502_photo_crop_build_wrap"], CFG_VA, OUT_VA)
        d = _desc(uc)
        assert (d["w"], d["h"], d["crop_y"], d["crop_h"], d["out_h2"]) == (5568, 2336, 696, 2336, 2336), d
        call(syms["z502_photo_crop_menu_pick"], 3)
        call(syms["z502_photo_crop_build_wrap"], CFG_VA, OUT_VA)
        d = _desc(uc)
        assert (d["w"], d["h"], d["raw_w"], d["raw_h"], d["crop_x"], d["crop_y"]) == (5568, 3128, 5600, 3728, 16, 300), d

        env["stock"] = (3712, 3712, 5600, 3728, 944, 8)
        call(syms["z502_photo_crop_menu_pick"], 3)
        call(syms["z502_photo_crop_build_wrap"], CFG_VA, OUT_VA)
        d = _desc(uc)
        assert (d["w"], d["h"], d["crop_x"], d["crop_y"]) == (2976, 3712, 1312, 8), d
        assert d["crop_w"] == 2976 and d["out_w2"] == 2976 and d["crop_h"] == 3712 and d["out_h2"] == 3712, d
        for mode in (1, 2):
            call(syms["z502_photo_crop_menu_pick"], mode)
            call(syms["z502_photo_crop_build_wrap"], CFG_VA, OUT_VA)
            d = _desc(uc)
            assert (d["w"], d["h"], d["crop_x"], d["crop_y"]) == (3712, 3712, 944, 8), d

        env["stock"] = (3840, 2160, 3840, 2160, 0, 0)
        call(syms["z502_photo_crop_menu_pick"], 1)
        call(syms["z502_photo_crop_build_wrap"], CFG_VA, OUT_VA)
        d = _desc(uc)
        assert (d["w"], d["h"], d["raw_w"], d["raw_h"]) == (3840, 2160, 3840, 2160), d

        env["stock"] = (5568, 3128, 5600, 3728, 16, 300)
        call(syms["z502_photo_crop_menu_pick"], 1)
        flags = struct.unpack("<I", uc.mem_read(GATE_STATE_VA + 0x10, 4))[0]
        uc.mem_write(GATE_STATE_VA + 0x10, struct.pack("<I", flags | 2))
        call(syms["z502_photo_crop_build_wrap"], CFG_VA, OUT_VA)
        d = _desc(uc)
        assert (d["w"], d["h"], d["crop_y"]) == (5568, 3128, 300), d
        uc.mem_write(GATE_STATE_VA + 0x10, struct.pack("<I", flags))

        env["stock_calls"].clear()
        call(syms["z502_photo_crop_menu_pick"], 1)
        call(syms["z502_photo_crop_build_wrap"], CFG_VA, 0)
        assert env["stock_calls"] == [(CFG_VA, 0)]
        call(syms["z502_photo_crop_menu_pick"], 0)
        call(syms["z502_photo_crop_build_wrap"], CFG_VA, OUT_VA)
        d = _desc(uc)
        assert (d["w"], d["h"], d["crop_y"]) == (5568, 3128, 300), d
        print("PASS runtime: 16:9/1:1 rewrites, slot mismatches, video sizes, null out and gate guard OK")

    print("PHOTO CROP TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())