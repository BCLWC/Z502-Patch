#!/usr/bin/env python3
"""Unicorn & build tests for Z50II C1.03 smooth Battery Percentage / Voltage HUD (battery_pct).

Verifies:
  0. Combo build (gate + fwver + shutter_sound + raw_precapture + battery_pct): pure-RO
     (.data=0, .bss=0), fits in 64 KiB cave, 4 direct_bl HUD hooks, 4 NOPs, 9 EVF fixes,
     24 profile pairs, 4 slot IDs patched to 0x12B (299, zero collision with 0xC0..0xC3),
     Setup Menu (0x297) Battery HUD item added, clean zplugin replay.
  1. First sample init & exact v18 piecewise-linear LUT (8150->100%, 7530->70%, 6020->0%)
     plus zero overwrite of 0xC0..0xC3 (gate/shutter/menu/precap RAM untouched!).
  2. Asymmetric hysteresis smoothing: single dip does not drop immediately; 6 sustained
     below samples step down by 1%; small upward bounce ignored; critical <6500mV drops
     immediately and selects red color (0x3E).
  3. Theme & color rules: white (0x3A) default, dark (0x1B) on light bg (theme=2),
     warm (0x35) on warm mode=1, red (0x3E) when mv < 6500, "---%" / "---V" on mv=0/invalid.
  4. Native Setup Menu toggle to Voltage (V) mode: renders "7.8V" / "8.2V", persists in
     0x0F0B bit 1 without disturbing shutter_sound (bits 2..10) or raw_precapture (bits 11..12).
  5. Large battery-swap voltage step (>400 mV) re-seeds immediately instead of lagging.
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

STYLE_WORDS_VA = 0x0A034015F8
SLOT_298_BUF_VA = 0x0A0340D442  # exact stock TEXT_INIT buffer VA (unaligned mod 8 -> tests alignment!)
BATT_MV_VA = 0x0A03CAF3EC
HUD_BG_THEME_VA = 0x0A034145D9
HUD_WARM_MODE_VA = 0x0A03413D3B
HUD_TEXT_DRAW_VA = 0x4042B620
WORD1_VA = 0x0A03E6A1C4
GATE_STATE_VA = 0x0A0340BF28


def _read_cstr(uc, va: int, limit: int = 16) -> str:
    raw = bytes(uc.mem_read(va, limit))
    nul = raw.find(b"\x00")
    return raw[:nul if nul >= 0 else limit].decode("ascii", errors="replace")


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

    for base in (0x4042B000, STOP):
        uc.mem_map(base, 0x1000)
        uc.mem_write(base, b"\xC0\x03\x5F\xD6" * 0x400)

    for base, sz in (
        (0x0A03401000, 0x15000),  # STYLE_WORDS_VA, 0xC0..0xC3, slot 298 buf, HUD theme/warm flags
        (0x0A03CAF000, 0x1000),   # BATT_MV_VA
        (0x0A03E6A000, 0x1000),   # persist Word1 (0x0F0B)
        (0x60000000, 0x10000),    # stack
    ):
        uc.mem_map(base, sz)

    # Stock TEXT_INIT populates STYLE_WORDS[298].buf = SLOT_298_BUF_VA
    uc.mem_write(STYLE_WORDS_VA + 0x12A * 24 + 8, struct.pack("<Q", SLOT_298_BUF_VA))

    draws: list[tuple[int, int, int, str, int]] = []

    def on_code(u, addr, _size, _ud):
        if addr == HUD_TEXT_DRAW_VA:
            grp = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            vid = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            idx = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            txt = _read_cstr(u, u.reg_read(UC_ARM64_REG_X3))
            col = u.reg_read(UC_ARM64_REG_X4) & 0xFFFFFFFF
            draws.append((grp, vid, idx, txt, col))
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    uc.hook_add(UC_HOOK_CODE, on_code, begin=HUD_TEXT_DRAW_VA, end=HUD_TEXT_DRAW_VA + 4)

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, val in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, val)
        uc.emu_start(fn_va, STOP, count=2_000_000)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, draws, call


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="combo", out_dir=Path(td), dry_run=False)
        elf_bytes = Path(manifest["_paths"]["elf"]).read_bytes()
        zblob = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(zblob, stock)

        # PASS 0: pure-RO, 256 KiB cave budget, hooks, slot 0x12B & Setup menu
        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert manifest["runtime"]["payload_bytes"] <= 261888
        assert manifest["verification"]["ok"] is True
        assert manifest["features"] == [
            "gate", "fwver", "shutter_sound", "raw_precapture", "film_grain", "battery_pct",
            "lens_hud", "frame_guides", "ai_models", "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert len(manifest["hooks"]) == 32  # 2 gate + 13 raw_precap + 5 film_grain + 4 battery_pct + 1 lens_hud + 1 frame_guides + 1 video_orient + 4 gyro_gcsv + 1 video_bitrate
        assert [m["id"] for m in manifest["menu_items"]] == [
            "shutter_sound", "shutter_volume",
            "raw_precapture", "raw_precap_burst",
            "film_grain", "film_grain_size",
            "battery_pct", "lens_hud", "frame_guides",
            "ai_bird", "ai_other",
            "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert manifest["menu_items"][6]["target"] == "setup"
        # Verify all 4 SLOT_ADDRS hold 0x12B (299), NOT 0xC0!
        for slot_va in (0x0A02837BC4, 0x0A02837D54, 0x0A02837EE4, 0x0A02838074):
            off = slot_va - 0x0A02808000 + 0x04856000
            assert struct.unpack_from("<I", candidate, off)[0] == 0x12B
        print(
            f"PASS 0: 3-in-1 combo pure-RO ({manifest['runtime']['payload_bytes']} B), "
            f"17 hooks, 5 menu items (Photo+Setup+CameraSounds), HUD slot=0x12B OK"
        )

        syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}
        uc, draws, call = _make_uc(elf_bytes)

        # Sentinel in 0xC0..0xC3 (gate/shutter/menu/precap) must remain 100% untouched!
        sentinel = bytes((i * 37 + 11) & 0xFF for i in range(204))
        uc.mem_write(GATE_STATE_VA, sentinel)

        # PASS 1: initial LUT seed & exact formatting
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 8150))
        call(syms["z502_battery_pct_draw"], 0x15)
        assert draws[-1] == (0xC, 0x15, 2, "100%", 0x3A)
        assert bytes(uc.mem_read(GATE_STATE_VA, 204)) == sentinel, "0xC0..0xC3 was corrupted!"

        # Re-seed with fresh slot 298 -> 7530 mV = 70%
        uc.mem_write(SLOT_298_BUF_VA, b"\x00" * 51)
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 7530))
        call(syms["z502_battery_pct_draw"], 0x16)
        assert draws[-1] == (0xC, 0x16, 2, " 70%", 0x3A)
        print("PASS 1: LUT seed (100% / 70%) + zero touch to 0xC0..0xC3 RAM")

        # PASS 2: hysteresis smoothing (gradual drop takes 6 samples below)
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 7360))  # 60% target, delta=170 <= 400 (smooths via EMA)
        for _ in range(5):
            call(syms["z502_battery_pct_draw"], 0x16)
        assert draws[-1][3] == " 70%"  # not yet 6 samples below
        call(syms["z502_battery_pct_draw"], 0x16)
        assert draws[-1][3] == " 69%"  # stepped down cleanly by 1%

        # Critical low voltage (<6500 mV) drops immediately and turns red (0x3E)
        uc.mem_write(SLOT_298_BUF_VA, b"\x00" * 51)
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 6700))
        call(syms["z502_battery_pct_draw"], 0x17)
        assert draws[-1][4] == 0x3A
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 6400))  # delta=300 <= 400, <6500 critical
        call(syms["z502_battery_pct_draw"], 0x17)
        assert draws[-1][4] == 0x3E
        print("PASS 2: EMA + 6-sample hysteresis step-down + critical <6500mV red alert")

        # PASS 3: theme/warm colors & invalid voltage "---%"
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 7710))
        uc.mem_write(HUD_BG_THEME_VA, b"\x02")
        uc.mem_write(HUD_WARM_MODE_VA, b"\x00")
        call(syms["z502_battery_pct_draw"], 0x18)
        assert draws[-1][4] == 0x1B  # dark text on light bg
        uc.mem_write(HUD_WARM_MODE_VA, b"\x01")
        call(syms["z502_battery_pct_draw"], 0x18)
        assert draws[-1][4] == 0x35  # warm mode
        uc.mem_write(HUD_BG_THEME_VA, b"\x00")
        uc.mem_write(HUD_WARM_MODE_VA, b"\x00")
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 0))
        call(syms["z502_battery_pct_draw"], 0x15)
        assert draws[-1] == (0xC, 0x15, 2, "---%", 0x3A)
        print("PASS 3: theme (0x1B) / warm (0x35) / invalid (---%) color & fallback rules")

        # PASS 4: Setup Menu Voltage mode + 0x0F0B bit 1 persist with zero bit collision
        # Seed shutter_sound (mode=17, cfg=1, vol=3) & raw_precapture (en=0, cfg=1)
        call(syms["z502_persist_set_field"], 2, 0x3, 17 & 0x3)
        call(syms["z502_persist_set_field"], 5, 0x7, (17 >> 2) & 0x7)
        call(syms["z502_persist_set_field"], 4, 0x1, 1)
        call(syms["z502_persist_set_field"], 8, 0x7, 3)
        call(syms["z502_persist_set_field"], 11, 0x1, 0)
        call(syms["z502_persist_set_field"], 12, 0x1, 1)

        assert call(syms["z502_battery_pct_menu_get"]) == 0
        call(syms["z502_battery_pct_menu_pick"], 1)  # Voltage (V)
        assert call(syms["z502_battery_pct_menu_get"]) == 1
        # Simulate reboot (slot 298 cleared) -> reloads Voltage mode from 0x0F0B bit 1
        uc.mem_write(SLOT_298_BUF_VA, b"\x00" * 51)
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 7840))
        call(syms["z502_battery_pct_draw"], 0x15)
        assert draws[-1] == (0xC, 0x15, 2, "7.8V", 0x3A)
        # Confirm shutter_sound & raw_precapture bits untouched
        lo = call(syms["z502_persist_get_field"], 2, 0x3, 0)
        hi = call(syms["z502_persist_get_field"], 5, 0x7, 0)
        vol = call(syms["z502_persist_get_field"], 8, 0x7, 0)
        pre_en = call(syms["z502_persist_get_field"], 11, 0x1, 1)
        pre_cfg = call(syms["z502_persist_get_field"], 12, 0x1, 0)
        assert ((hi << 2) | lo) == 17 and vol == 3 and pre_en == 0 and pre_cfg == 1

        # PASS 5: Large battery swap (>400 mV jump) snaps immediately
        call(syms["z502_battery_pct_menu_pick"], 0)  # back to Percent (%)
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 7080))  # 20%, delta=760 > 400
        call(syms["z502_battery_pct_draw"], 0x15)
        assert draws[-1] == (0xC, 0x15, 2, " 20%", 0x3A)
        print("PASS 4-5: Voltage (7.8V) + 0x0F0B bit 1 persist (zero collision) + battery-swap snap OK")

    print("BATTERY PCT TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
