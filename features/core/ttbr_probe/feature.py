"""Experimental read-only TTBR0/CPU context probe for CyclicTimer."""
from __future__ import annotations

from z502patch.builder import ROOT, Feature


class TtbrProbeFeature(Feature):
    name = "ttbr_probe"
    domain = "core"
    description = "Read-only CyclicTimer context probe: TTBR0_EL1 + MPIDR -> Gate aux0/aux1"
    c_sources = (ROOT / "runtime" / "z502_ttbr_probe.c",)
    ram_bytes = 0
    requires = ("gate",)
    conflicts = ("loader", "loader_v2")
    tick_fn = "z502_ttbr_probe_tick"
