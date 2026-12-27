#!/usr/bin/env python3
"""Offline checks for the diagnostic force_es / force_es_diag presets."""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from features import PRESETS, REGISTRY  # noqa: E402
from firmware.z50ii_c103.symbols import FW_DATA  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402
import test_shutter_sound as tss  # noqa: E402

ES_VA = FW_DATA.PROP_ES_MODE_VA
D6_VA = FW_DATA.PROP_D6_SHUTTER_VA
WORD4_VA = FW_DATA.PERSIST_WORD4_CANDIDATE_VA
SILENT_VA = tss.SILENT_VA
HSFC_VA = tss.HSFC_VA
CAT_VA = tss.CAT_VA
DRIVE_VA = tss.DRIVE_VA
EN_VA = tss.EN_VA


def _map_force_pages(env: dict) -> None:
    uc = env["uc"]
    for va in (ES_VA, D6_VA):
        page = va & ~0xFFF
        try:
            uc.mem_map(page, 0x1000)
        except Exception:
            pass
        uc.mem_write(va, struct.pack("<I", 0))
    # Keep a non-zero stock d6 type so restore is observable.
    env["w32"](D6_VA, 2)
    env["w32"](ES_VA, 1)
    env["w32"](WORD4_VA, 0x0000005A)


def test_presets() -> None:
    assert "force_es" in PRESETS["slim"]
    assert PRESETS["slim"] == (
        "gate", "fwver", "shutter_sound", "force_es", "high_speed_raw", "battery_pct", "ai_models",
    )
    assert "force_es" in PRESETS["force_es_diag"]
    assert "c60_mode" not in PRESETS["force_es_diag"]
    assert "c60_diag" not in PRESETS
    assert "c60_mode" not in REGISTRY
    print("PASS presets: slim includes force_es; force_es_diag remains diagnostic alias; c60 removed")


def test_force_es_runtime() -> None:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="force_es", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == ["gate", "fwver", "shutter_sound", "force_es"]
        assert parse_sections(Path(manifest["_paths"]["elf"]).read_bytes(), wanted=(".data", ".bss")) == []
        zbytes = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(zbytes, stock)
    assert [m["id"] for m in manifest["menu_items"]][-1] == "force_es"
    print("PASS build: force_es preset pure-RO")

    env = tss.make_env(candidate, manifest)
    _map_force_pages(env)
    env["boot_clear"]()
    env["tick"](1)
    assert env["r32"](ES_VA) == 1 and env["r32"](D6_VA) == 2
    print("PASS default: force off leaves stock d6 values untouched")

    pick = manifest["runtime"]["symbols"]["z502_force_es_menu_pick"]
    get = manifest["runtime"]["symbols"]["z502_force_es_menu_get"]
    pick_va = int(pick, 16)
    get_va = int(get, 16)

    def call(fn_va: int, *args: int) -> int:
        uc = env["uc"]
        from unicorn import arm64_const as R
        uc.reg_write(R.UC_ARM64_REG_SP, 0x60008000)
        uc.reg_write(R.UC_ARM64_REG_LR, 0x50000000)
        for i, val in enumerate(args):
            uc.reg_write(R.UC_ARM64_REG_X0 + i, val)
        uc.emu_start(fn_va, 0x50000000, count=2_000_000)
        return uc.reg_read(R.UC_ARM64_REG_X0)

    assert call(get_va) == 0
    call(pick_va, 1)
    assert call(get_va) == 1
    assert env["r32"](ES_VA) == 2 and env["r32"](D6_VA) == 0
    print("PASS enable: writes stock electronic shutter pair and saves originals")

    env["w32"](HSFC_VA, 0)
    env["w32"](CAT_VA, 0)  # single frame; force_es must still enable click
    env["w32"](DRIVE_VA, 0)
    env["menu_pick"](1)  # Z8 A
    env["vol_pick"](2)
    env["tick"](2)
    assert env["r32"](EN_VA) == 1
    print("PASS sound: force on + silent off enables custom electronic click outside C15/C30")

    env["w32"](SILENT_VA, 1)
    env["tick"](2)
    assert env["r32"](EN_VA) == 0
    env["w32"](SILENT_VA, 0)
    env["tick"](2)
    assert env["r32"](EN_VA) == 1
    print("PASS silent: native silent still suppresses custom electronic click")

    ids = [m["id"] for m in manifest["menu_items"]]
    assert "force_es" in ids and not any(item_id.endswith("_diag") for item_id in ids)
    print("PASS menu: force_es toggle present; no diagnostic readout rows")

    env["w32"](CAT_VA, 0)  # single frame with stale HSFC=6 after force_es turns off
    env["w32"](HSFC_VA, 6)
    call(pick_va, 0)
    env["tick"](1)
    assert call(get_va) == 0
    assert env["r32"](ES_VA) == 1 and env["r32"](D6_VA) == 2
    env["tick"](2)
    assert env["r32"](EN_VA) == 0
    print("PASS disable: restores saved d6 values; single frame mutes stale HSFC")

    set_w4 = int(manifest["runtime"]["symbols"]["z502_persist_set_field_w4"], 16)
    call(set_w4, 0, 1, 1)
    env["w32"](ES_VA, 7)
    env["w32"](D6_VA, 9)
    flags = env["r32"](tss.STATE_VA + 0x10)
    env["w32"](tss.STATE_VA + 0x10, flags | 2)
    env["tick"](1)
    assert env["r32"](ES_VA) == 7 and env["r32"](D6_VA) == 9
    env["w32"](tss.STATE_VA + 0x10, flags)
    env["tick"](1)
    assert env["r32"](ES_VA) == 2 and env["r32"](D6_VA) == 0
    call(pick_va, 0)
    assert env["r32"](ES_VA) == 0 and env["r32"](D6_VA) == 0
    print("PASS gate-disabled tick leaves stock d6 pair untouched and resumes on re-enable")

    env["w32"](ES_VA, 3)
    env["w32"](D6_VA, 3)
    call(pick_va, 1)
    assert env["r32"](ES_VA) == 2 and env["r32"](D6_VA) == 0
    call(pick_va, 0)
    assert env["r32"](ES_VA) == 0 and env["r32"](D6_VA) == 0

    env["w32"](ES_VA, 1)
    env["w32"](D6_VA, 2)
    call(set_w4, 1, 3, 3)
    call(set_w4, 3, 3, 3)
    call(set_w4, 5, 1, 1)
    call(set_w4, 0, 1, 0)
    env["tick"](1)
    assert env["r32"](ES_VA) == 0 and env["r32"](D6_VA) == 0
    print("PASS invalid saved d6 values clamp to zero on save and restore")


def test_force_es_diag_build() -> None:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="force_es_diag", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == [
            "gate", "fwver", "shutter_sound", "force_es",
            "high_speed_raw", "battery_pct", "ai_models",
        ]
        assert "c60_mode" not in manifest["features"]
        ids = [m["id"] for m in manifest["menu_items"]]
        assert "force_es" in ids
        assert not any(item_id.endswith("_diag") for item_id in ids)
        for removed_id in (
            "drive_group_diag", "shutter_en_diag", "hsfc_mode_diag",
            "ctx148_diag", "ctx144_diag", "ctx14c_diag", "ctx7a44_diag",
            "es_mode_diag", "d6_type_diag", "shutter_type_diag",
        ):
            assert removed_id not in ids
        by_id = {m["id"]: m for m in manifest["menu_items"]}
        assert by_id["force_es"]["options"] == ("Off", "On") or list(by_id["force_es"]["options"]) == ["Off", "On"]
        assert manifest["verification"]["ok"] is True
    print("PASS clean build: force_es_diag keeps shutter sound and force_es toggle only")


def main() -> int:
    test_presets()
    test_force_es_runtime()
    test_force_es_diag_build()
    print("FORCE_ES OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
