#!/usr/bin/env python3
"""Framework tests (no emulator needed): target sync, feature resolver, build pipeline, zplugin, verify."""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from features import PRESETS, resolve_features  # noqa: E402
from z502patch import builder, verify, zplugin  # noqa: E402
from z502patch.errors import BuildError  # noqa: E402
from z502patch.hooks import decode_branch  # noqa: E402


def test_target_consistency() -> None:
    pkg = builder.firmware_package()
    sym = builder.firmware_symbols()
    assert pkg["eg"]["size"] == sym.STOCK_SIZE
    assert pkg["eg"]["sha256"] == sym.STOCK_SHA256
    assert int(pkg["eg"]["base_va"], 16) == sym.STOCK_BASE_VA
    assert pkg["model"] == sym.MODEL and pkg["firmware"] == sym.FIRMWARE
    assert int(pkg["ram"]["gate_state_va"], 16) == sym.FW_DATA.GATE_STATE_VA
    header = (builder.FIRMWARE_DIR / "fw_api.h").read_text()
    defs = dict(re.findall(r"#define\s+(\w+)\s+([0-9A-Za-z_x]+)", header))
    assert int(defs["FW_GATE_STATE_VA"].rstrip("ULL"), 16) == sym.FW_DATA.GATE_STATE_VA
    assert int(defs["FW_HOOK_CAPTURE_PERIODIC_SITE"].rstrip("ULL"), 16) == sym.FW_HOOKS.CAPTURE_PERIODIC_TICK[0]
    assert int(defs["FW_HOOK_CAPTURE_PERIODIC_CALLEE"].rstrip("ULL"), 16) == sym.FW_HOOKS.CAPTURE_PERIODIC_TICK[1]
    assert int(defs["FW_FN_CAPTURE_PERIODIC_HANDLER"].rstrip("ULL"), 16) == sym.FW_FUNCS.CAPTURE_PERIODIC_HANDLER
    assert int(defs["FW_FN_CAPTURE_PERIODIC_CALLEE"].rstrip("ULL"), 16) == sym.FW_FUNCS.CAPTURE_PERIODIC_CALLEE
    assert int(defs["FW_HOOK_KEY_SCAN_TICK_SITE"].rstrip("ULL"), 16) == sym.FW_HOOKS.KEY_SCAN_TICK[0]
    assert int(defs["FW_GATE_MAGIC"].rstrip("u"), 16) == sym.FW_DATA.GATE_MAGIC
    assert int(defs["FW_GATE_ABI_VERSION"].rstrip("u")) == sym.FW_DATA.GATE_ABI_VERSION
    assert int(defs["FW_GATE_STRUCT_SIZE"].rstrip("u")) == sym.FW_DATA.GATE_STRUCT_SIZE
    assert int(defs["FW_GATE_STATE_SIZE"].rstrip("u")) == sym.FW_DATA.GATE_STATE_SIZE
    assert int(defs["FW_BOOT_CLEAR_BYTES"].rstrip("u")) == sym.FW_DATA.BOOT_CLEAR_BYTES
    assert int(defs["FW_SND_SHUTTER_VOL_VA"].rstrip("ULL"), 16) == sym.FW_DATA.SND_SHUTTER_VOL_VA
    assert int(defs["FW_SND_BEEP_VOL_VA"].rstrip("ULL"), 16) == sym.FW_DATA.SND_BEEP_VOL_VA
    assert int(defs["FW_SHUTTER_ANCHOR_VA"].rstrip("ULL"), 16) == sym.FW_DATA.SHUTTER_ANCHOR_VA
    assert int(defs["FW_SHUTTER_ANCHOR_SIZE"].rstrip("u")) == sym.FW_DATA.SHUTTER_ANCHOR_SIZE
    assert int(defs["FW_HIGH_SPEED_RAW_STATE_VA"].rstrip("ULL"), 16) == sym.FW_DATA.HIGH_SPEED_RAW_STATE_VA
    assert int(defs["FW_HIGH_SPEED_RAW_STATE_SIZE"].rstrip("u")) == sym.FW_DATA.HIGH_SPEED_RAW_STATE_SIZE
    assert int(defs["FW_HSFC_MODE_VA"].rstrip("ULL"), 16) == sym.FW_DATA.HSFC_MODE_VA
    assert int(defs["FW_DRIVE_CATEGORY_VA"].rstrip("ULL"), 16) == sym.FW_DATA.DRIVE_CATEGORY_VA
    assert int(defs["FW_DRIVE_CATEGORY_CONTINUOUS"].rstrip("u")) == sym.FW_DATA.DRIVE_CATEGORY_CONTINUOUS
    assert int(defs["FW_PROP_DRIVE_GROUP_VA"].rstrip("ULL"), 16) == sym.FW_DATA.PROP_DRIVE_GROUP_VA
    assert int(defs["FW_DRIVE_GROUP_C15C30"].rstrip("u")) == sym.FW_DATA.DRIVE_GROUP_C15C30
    assert int(defs["FW_BATT_MV_VA"].rstrip("ULL"), 16) == sym.FW_DATA.BATT_MV_VA
    assert int(defs["FW_HUD_BG_THEME_VA"].rstrip("ULL"), 16) == sym.FW_DATA.HUD_BG_THEME_VA
    assert int(defs["FW_HUD_WARM_MODE_VA"].rstrip("ULL"), 16) == sym.FW_DATA.HUD_WARM_MODE_VA
    assert int(defs["FW_HUD_VIEW_TABLE_VA"].rstrip("ULL"), 16) == sym.FW_DATA.HUD_VIEW_TABLE_VA
    assert int(defs["FW_BATT_STATE_TEXT_SLOT"].rstrip("u"), 0) == sym.FW_DATA.BATT_STATE_TEXT_SLOT
    assert int(defs["FW_BATT_HUD_TEXT_SLOT"].rstrip("u"), 0) == sym.FW_DATA.BATT_HUD_TEXT_SLOT
    for c_name, py_name in (
        ("FW_FN_A2_STOCK_MARK", "A2_STOCK_MARK"),
        ("FW_FN_A2_STOCK_KEEP", "A2_STOCK_KEEP"),
        ("FW_FN_A2_STOCK_TIMER", "A2_STOCK_TIMER"),
        ("FW_FN_A2_STOCK_FILL", "A2_STOCK_FILL"),
        ("FW_FN_A2_STOCK_PRE_COUNT", "A2_STOCK_PRE_COUNT"),
        ("FW_FN_HUD_ICON_DRAW", "HUD_ICON_DRAW"),
        ("FW_FN_HUD_TEXT_DRAW", "HUD_TEXT_DRAW"),
        ("FW_FN_DCACHE_CLEAN", "DCACHE_CLEAN"),
        ("FW_FN_OS_MTX_UNLOCK", "OS_MTX_UNLOCK"),
        ("FW_FN_OS_MTX_LOCK", "OS_MTX_LOCK"),
        ("FW_FN_OS_MTX_TIMEDLOCK", "OS_MTX_TIMEDLOCK"),
        ("FW_FN_OS_SLEEP_MS", "OS_SLEEP_MS"),
        ("FW_FN_MUX_MEMCPY", "MUX_MEMCPY"),
        ("FW_FN_POSTURE_GET_VEC", "POSTURE_GET_VEC"),
        ("FW_FN_POSTURE_GET_ID", "POSTURE_GET_ID"),
        ("FW_FN_POSTURE_TO_ORIENT", "POSTURE_TO_ORIENT"),
        ("FW_FN_PA_TO_VA", "PA_TO_VA"),
        ("FW_FN_CV_FRAME_INVAL", "CV_FRAME_INVAL"),
        ("FW_FN_CV_GET_SUBJECT_DB", "CV_GET_SUBJECT_DB"),
        ("FW_FN_CV_COMMIT_SELECTION", "CV_COMMIT_SELECTION"),
        ("FW_FN_SS_GET_GROUP", "SS_GET_GROUP"),
        ("FW_FN_SS_MANUAL_SWITCH", "SS_MANUAL_SWITCH"),
        ("FW_FN_STILL_WRITER_MODE", "STILL_WRITER_MODE"),
    ):
        assert int(defs[c_name].rstrip("ULL"), 16) == getattr(sym.FW_FUNCS, py_name)
    for c_name, py_name in (
        ("FW_AI_MODELS_STATE_VA", "AI_MODELS_STATE_VA"),
        ("FW_IPU_POOL_BASE_PTR_VA", "IPU_POOL_BASE_PTR_VA"),
        ("FW_IPU_DESC_PTR_VA", "IPU_DESC_PTR_VA"),
        ("FW_IPU_LOAD_CNT_VA", "IPU_LOAD_CNT_VA"),
        ("FW_IPU_MTX_SVC_VA", "IPU_MTX_SVC_VA"),
        ("FW_IPU_POOL_LO", "IPU_POOL_LO"),
        ("FW_IPU_POOL_HI", "IPU_POOL_HI"),
    ):
        assert int(defs[c_name].rstrip("ULL"), 16) == getattr(sym.FW_DATA, py_name)
    assert int(defs["FW_IPU_POOL_BYTES"].rstrip("u"), 16) == sym.FW_DATA.IPU_POOL_BYTES
    assert int(defs["FW_IPU_MIN_LOAD_COUNT"].rstrip("u")) == sym.FW_DATA.IPU_MIN_LOAD_COUNT
    assert int(defs["FW_HOOK_EARLY_BOOT_SITE"].rstrip("ULL"), 16) == sym.FW_HOOKS.EARLY_BOOT_INIT[0]
    assert int(defs["FW_HOOK_EARLY_BOOT_CALLEE"].rstrip("ULL"), 16) == sym.FW_HOOKS.EARLY_BOOT_INIT[1]
    assert int(defs["FW_LOADER_DIAG_VA"].rstrip("ULL"), 16) == sym.FW_DATA.LOADER_DIAG_VA
    assert int(defs["FW_LOADER_DIAG_SIZE"].rstrip("u")) == sym.FW_DATA.LOADER_DIAG_SIZE
    assert int(defs["FW_MMU_TTBR0_VAR_VA"].rstrip("ULL"), 16) == sym.FW_DATA.MMU_TTBR0_VAR_VA
    assert int(defs["FW_MMU_ALIAS_VA_BASE"].rstrip("ULL"), 16) == sym.FW_DATA.MMU_ALIAS_VA_BASE
    assert int(defs["FW_MMU_ALIAS_L1_SLOT"].rstrip("u"), 0) == sym.FW_DATA.MMU_ALIAS_L1_SLOT
    assert int(defs["FW_MMU_ALIAS_OFF_MASK"].rstrip("ULL"), 16) == sym.FW_DATA.MMU_ALIAS_OFF_MASK
    assert int(defs["FW_MMU_MAP_CONTEXT_VA"].rstrip("ULL"), 16) == sym.FW_DATA.MMU_MAP_CONTEXT_VA
    assert int(defs["FW_MMU_FRESH_VA_CANDIDATE"].rstrip("ULL"), 16) == sym.FW_DATA.MMU_FRESH_VA_CANDIDATE
    for c_name, py_name in (
        ("FW_FN_MMU_RANGE_UNMAPPED", "MMU_RANGE_UNMAPPED"),
        ("FW_FN_MMU_MAP_EXISTING", "MMU_MAP_EXISTING"),
        ("FW_FN_TLB_INVALIDATE_RANGE", "TLB_INVALIDATE_RANGE"),
        ("FW_FN_ICACHE_SYNC_RANGE", "ICACHE_SYNC_RANGE"),
        ("FW_FN_MMU_UNMAP_RANGE", "MMU_UNMAP_RANGE"),
    ):
        assert int(defs[c_name].rstrip("ULL"), 16) == getattr(sym.FW_FUNCS, py_name)
    assert sym.FW_DATA.GATE_ABI_VERSION == 3 and sym.FW_DATA.GATE_STRUCT_SIZE == 48
    assert sym.FW_DATA.LOADER_DIAG_VA == sym.FW_DATA.GATE_STATE_VA + 0x33  # adjacent TEXT_INIT slots
    assert sym.FW_DATA.MMU_ALIAS_L1_SLOT == 0x029
    print("PASS target: package.json <-> symbols.py <-> fw_api.h consistent (gate ABI v3 + stage-3 addrs)")


def test_feature_resolver() -> None:
    assert [f.name for f in resolve_features(["gate"])] == ["gate"]
    assert [f.name for f in resolve_features(list(PRESETS["gate_only"]))] == ["gate"]
    assert [f.name for f in resolve_features(list(PRESETS["full"]))] == ["gate", "loader"]
    assert [f.name for f in resolve_features(list(PRESETS["base"]))] == ["gate", "loader"]
    try:
        resolve_features(["nope"])
    except ValueError:
        pass
    else:
        raise AssertionError("unknown feature must raise")
    print("PASS features: resolver + presets")


def test_build_and_verify() -> dict:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="base", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == ["gate", "loader"] and manifest["preset"] == "base"
        assert manifest["verification"]["ok"] is True
        abi = manifest["abi"]
        assert int(abi["magic"], 16) == 0x5A353032
        assert (abi["abi_version"], abi["struct_size"], abi["state_region_size"]) == (3, 48, 51)
        assert abi["state_va"] == hex(0x0A0340BF28)
        assert manifest["runtime"]["ram_bytes_declared"] == 51
        assert manifest["tick_fns"] == ["z502_gate_tick", "z502_loader_tick"]
        assert manifest["payload_execution"] is False
        assert "z502_alias_map" not in manifest["runtime"]["symbols"]
        assert "z502_ldiag_init" not in manifest["runtime"]["symbols"]
        assert "z502_gate_cyclic_cb" not in manifest["runtime"]["symbols"]
        assert "z502_gate_periodic_entry" in manifest["runtime"]["symbols"]
        assert len(manifest["hooks"]) == 2
        assert [h["fn"] for h in manifest["hooks"]] == ["z502_gate_periodic_entry", "z502_gate_boot_clear"]
        h = manifest["hooks"][0]
        site, orig, wrapper = int(h["site"], 16), int(h["orig_target"], 16), int(h["new_target"], 16)
        assert (site, orig) == (0x40F871E0, 0x40FAB900)
        h2 = manifest["hooks"][1]
        assert (int(h2["site"], 16), int(h2["orig_target"], 16)) == (0x40161168, 0x40160778)
        zpath = Path(manifest["_paths"]["zplugin"])
        blob = zpath.read_bytes()
        candidate = zplugin.replay(blob, stock)
        base = int(pkg["eg"]["base_va"], 16)
        word = int.from_bytes(candidate[site - base:site - base + 4], "little")
        dec = decode_branch(word, site)
        assert dec and dec[0] == wrapper and dec[1]
        # tampered literal rejected
        bad = bytearray(blob)
        data_off = zplugin.HEADER.unpack_from(bad, 0)[13]
        bad[data_off] ^= 0xFF
        try:
            zplugin.replay(bytes(bad), stock)
        except ValueError:
            pass
        else:
            raise AssertionError("corrupted literal must fail CRC")
        # verify_build rejects unlisted change
        tampered = bytearray(stock)
        tampered[0x1000] ^= 0xFF
        try:
            verify.verify_build(stock=stock, candidate=bytes(tampered), base_va=base,
                                zplugin_bytes=None, allowed_ranges=[], hook_records=[])
        except BuildError:
            pass
        else:
            raise AssertionError("changed byte outside whitelist must be rejected")
    print("PASS build: zplugin emit + replay + 10Hz periodic hook branch + CRC/whitelist negatives")
    return manifest


def test_build_gate_only_preset() -> None:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="gate_only", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == ["gate"]
        assert manifest["tick_fns"] == ["z502_gate_tick"]
        assert [h["fn"] for h in manifest["hooks"]] == ["z502_gate_periodic_entry", "z502_gate_boot_clear"]
        assert manifest["verification"]["ok"] is True
        zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
    print("PASS gate_only preset builds & replays")


def test_build_shutter_sound_preset() -> None:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="shutter_sound", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == ["gate", "fwver", "shutter_sound"]
        assert manifest["tick_fns"] == ["z502_gate_tick", "z502_shutter_sound_tick"]
        assert [m["id"] for m in manifest["menu_items"]] == [
            "shutter_sound", "shutter_sd_more", "shutter_volume"
        ]
        assert all(m["target"] == "camera_sounds" for m in manifest["menu_items"])
        assert len(manifest["data_patches"]) == 7  # 1 fwver + 5 cam_sounds + 1 sub_setup
        assert manifest["verification"]["ok"] is True
        zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="fwver_only", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == ["gate", "fwver"]
        assert len(manifest["data_patches"]) == 1
        assert manifest["verification"]["ok"] is True
        zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
    try:
        resolve_features(["gate", "loader", "shutter_sound"])
    except ValueError:
        pass
    else:
        raise AssertionError("loader and shutter_sound must conflict")
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="combo", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == [
            "gate", "fwver", "shutter_sound", "high_speed_raw", "battery_pct",
            "lens_hud", "frame_guides", "ai_models", "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert manifest["tick_fns"] == [
            "z502_gate_tick", "z502_shutter_sound_tick", "z502_high_speed_raw_tick", "z502_ai_models_tick", "z502_gyro_gcsv_tick",
        ]
        assert [m["id"] for m in manifest["menu_items"]] == [
            "shutter_sound", "shutter_sd_more", "shutter_volume",
            "high_speed_raw", "high_speed_raw_burst", "battery_pct",
            "lens_hud", "frame_guides",
            "ai_bird", "ai_other", "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert manifest["verification"]["ok"] is True
        zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
    print("PASS shutter_sound + fwver_only + combo presets build, replay & enforce conflict")


def test_build_persist_probe_preset() -> None:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="persist_probe", out_dir=Path(td), dry_run=False)
        assert manifest["features"] == ["gate", "persist_probe"]
        assert manifest["tick_fns"] == ["z502_gate_tick", "z502_persist_probe_tick"]
        assert manifest["verification"]["ok"] is True
        zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)

        from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
        from unicorn.arm64_const import (
            UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
        )
        from firmware.z50ii_c103.symbols import FW_DATA  # noqa: F401
        from z502patch.linker import parse_sections

        def crc8_16(payload: int) -> int:
            crc = 0
            for i in range(2):
                crc ^= (payload >> (i * 8)) & 0xFF
                for _ in range(8):
                    crc = ((crc << 1) ^ (0x07 if crc & 0x80 else 0)) & 0xFF
            return crc

        syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.mem_map(0x401B0000, 0x40000)
        for va, data in parse_sections(Path(manifest["_paths"]["elf"]).read_bytes()):
            uc.mem_write(va, data)
        uc.mem_map(0x0A0340B000, 0x2000)
        uc.mem_map(0x0A03E6A000, 0x1000)
        uc.mem_map(0x60000000, 0x10000)
        stop = 0x50000000
        uc.mem_map(stop, 0x1000)
        uc.mem_write(stop, b"\xC0\x03\x5F\xD6" * 0x40)
        word_va = FW_DATA.PERSIST_WORD1_CANDIDATE_VA
        gate_va = FW_DATA.GATE_STATE_VA

        def tick() -> None:
            uc.reg_write(UC_ARM64_REG_SP, 0x60008000)
            uc.reg_write(UC_ARM64_REG_LR, stop)
            uc.emu_start(syms["z502_persist_probe_tick"], stop, count=200000)
            assert uc.reg_read(UC_ARM64_REG_PC) == stop

        def word() -> int:
            return int.from_bytes(uc.mem_read(word_va, 4), "little")

        def aux() -> tuple[int, int]:
            return (int.from_bytes(uc.mem_read(gate_va + 0x28, 4), "little"),
                    int.from_bytes(uc.mem_read(gate_va + 0x2C, 4), "little"))

        uc.mem_write(gate_va, b"\x00" * 0x30)
        uc.mem_write(word_va, (0x5A).to_bytes(4, "little"))
        tick()
        p1 = 0xA001
        assert aux() == (1, 1)
        assert word() == 0x5A | (p1 << 8) | (crc8_16(p1) << 24)
        saved = word()
        tick()
        assert word() == saved and aux() == (1, 1)

        uc.mem_write(gate_va + 0x28, b"\x00" * 8)
        tick()
        p2 = 0xA002
        assert aux() == (1, 2)
        assert word() == 0x5A | (p2 << 8) | (crc8_16(p2) << 24)

        uc.mem_write(gate_va + 0x28, b"\x00" * 8)
        uc.mem_write(word_va, (0x11 | (0xA005 << 8) | (0x00 << 24)).to_bytes(4, "little"))
        tick()
        p1 = 0xA001
        assert aux() == (1, 1)
        assert word() == 0x11 | (p1 << 8) | (crc8_16(p1) << 24)

        uc.mem_write(gate_va + 0x28, b"\x00" * 8)
        uc.mem_write(word_va, (0x77).to_bytes(4, "little"))
        tick()
        assert aux() == (1, 1) and (word() & 0xFF) == 0x77

        uc.mem_write(gate_va + 0x28, b"\x00" * 8)
        uc.mem_write(word_va, (0x22 | (0x1234 << 8)).to_bytes(4, "little"))
        tick()
        assert aux() == (1, 1) and (word() & 0xFF) == 0x22

        uc.mem_write(gate_va + 0x28, b"\x00" * 8)
        uc.mem_write(word_va, (0x33 | ((0xA000 | 0x1FFF) << 8) | (crc8_16(0xA000 | 0x1FFF) << 24)).to_bytes(4, "little"))
        tick()
        assert aux() == (1, 0)
        assert word() == 0x33 | (0xA000 << 8) | (crc8_16(0xA000) << 24)
    print("PASS persist_probe preset builds/replays and runtime tick decodes, increments, wraps and guards once-per-boot OK")


def test_dry_run_writes_nothing() -> None:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        builder.build(stock=stock, preset="base", out_dir=Path(td), dry_run=True)
        assert not any(Path(td).iterdir())
    print("PASS dry-run: no files written")


def main() -> int:
    test_target_consistency()
    test_feature_resolver()
    test_build_and_verify()
    test_build_gate_only_preset()
    test_build_shutter_sound_preset()
    test_build_persist_probe_preset()
    test_dry_run_writes_nothing()
    print("FRAMEWORK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
