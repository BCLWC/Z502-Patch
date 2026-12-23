"""Setup -> Firmware Version (0x2EB) status line feature."""
from __future__ import annotations

from z502patch.builder import ROOT, Feature


class FwVerFeature(Feature):
    name = "fwver"
    domain = "ui"
    description = (
        "Setup -> Firmware Version (0x2EB) bottom-row status badge & text line "
        "(widgets 0x0CFD / 0x105A; preserves official SD update confirm screen)"
    )
    c_sources = (
        ROOT / "runtime" / "z502_fwver.c",
    )
    ram_bytes = 0  # pure RO; uses dynamic text slots 268..269
    requires = ("gate",)
    conflicts = ()
