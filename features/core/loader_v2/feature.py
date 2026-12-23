"""Experimental fixed-memory Loader v2. Not part of base/full presets."""
from __future__ import annotations

from z502patch.builder import ROOT, Feature


class LoaderV2Feature(Feature):
    name = "loader_v2"
    domain = "core"
    description = (
        "Experimental fixed-memory Loader v2: stock ROX/RW dual view, WL2.PATCH, "
        "no heap, no page-table edits, no TLBI"
    )
    c_sources = (ROOT / "runtime" / "z502_loader_v2.c",)
    ram_bytes = 0  # fixed state page is carved from the audited copied-code gap
    requires = ("gate",)
    conflicts = ("loader",)
    tick_fn = "z502_loader_v2_tick"
