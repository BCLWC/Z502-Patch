"""Diagnostic-only feature (not part of base/full): SNOR word1 persistence experiment.

Writes an encoded counter (z52 persist layout: stock low byte + 0xA000 magic + CRC8)
into settings item 0x0F0B's RAM mirror once per boot, without calling any flush.
Next cold boot revealing count+1 proves stock persists the full word by itself.
"""
from __future__ import annotations

from z502patch.builder import ROOT, Feature


class PersistProbeFeature(Feature):
    name = "persist_probe"
    domain = "core"
    description = "Diagnostic: write z52-style counter payload to word 0x0F0B high 24 bits once per boot (no flush)"
    c_sources = (ROOT / "runtime" / "z502_persist_probe.c",)
    ram_bytes = 0
    requires = ("gate",)
    tick_fn = "z502_persist_probe_tick"

    def hooks(self):
        return []
