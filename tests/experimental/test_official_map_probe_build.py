#!/usr/bin/env python3
"""Build/replay checks for the explicit, non-default official_map_probe preset."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from features import PRESETS, resolve_features  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402


def main() -> int:
    from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

    assert PRESETS["base"] == ("gate", "loader")
    assert PRESETS["full"] == ("gate", "loader")
    assert PRESETS["loader"] == ("gate", "loader")
    assert PRESETS["official_map_probe"] == ("gate", "official_map_probe")
    assert [f.name for f in resolve_features(["official_map_probe"])] == ["gate", "official_map_probe"]

    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(
            stock=stock,
            preset="official_map_probe",
            out_dir=Path(td),
            dry_run=False,
        )
        assert manifest["features"] == ["gate", "official_map_probe"]
        assert manifest["tick_fns"] == ["z502_gate_tick"]
        assert manifest["payload_execution"] is True
        assert manifest["hardware_verified"] is False
        assert manifest["verification"]["ok"] is True
        assert len(manifest["hooks"]) == 3
        probe_hook = manifest["hooks"][2]
        assert probe_hook["feature"] == "official_map_probe"
        assert probe_hook["site"] == "0x40d29ae0"
        assert probe_hook["orig_target"] == "0x40d29428"
        assert probe_hook["fn"] == "z502_official_map_probe_host_tick"
        assert "z502_official_map_probe_host_tick" in manifest["runtime"]["symbols"]

        blob = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(blob, stock)
        payload_bytes = manifest["runtime"]["payload_bytes"]
        assert len(blob) > 4500
        print(
            f"OFFICIAL MAP PROBE BUILD OK: {len(blob)} B, "
            f"zplugin sha256 {manifest['zplugin']['zplugin_sha256']}"
        )

    # Binary-level guard: generated machine code contains no direct system-register
    # or TLB instruction; all real mapping is reached through the audited stock
    # function pointers in fw_api.h.
    base = int(pkg["eg"]["base_va"], 16)
    cave = int(pkg["layout"]["cave_va"], 16)
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.skipdata = True
    for ins in md.disasm(candidate[cave - base:cave - base + payload_bytes], cave):
        if ins.id == 0:
            continue
        text = f"{ins.mnemonic} {ins.op_str}".lower()
        assert "ttbr" not in text and "tlbi" not in text and "mrs" not in text, (hex(ins.address), text)

    print("PASS build isolation: default presets unchanged; probe never runs from cyclic dispatcher")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
