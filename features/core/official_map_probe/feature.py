"""Disabled-by-default one-shot probe for the stock Z50II MMU mapping service."""
from __future__ import annotations

from z502patch.builder import ROOT, Feature
from z502patch.hooks import HookSpec


class OfficialMapProbeFeature(Feature):
    name = "official_map_probe"
    domain = "core"
    description = (
        "EXPERIMENTAL one-shot single-page mapping diagnostic in the input-event "
        "worker; no module loading or persistent callback"
    )
    c_sources = (ROOT / "runtime" / "experimental" / "z502_official_map_probe.c",)
    ram_bytes = 51  # existing diagnostic slot 0x0a0340bf5b; not an allocator pool
    requires = ("gate",)
    conflicts = ("loader", "loader_v2", "persist_probe", "ttbr_probe")

    def hooks(self) -> list[HookSpec]:
        return [
            HookSpec(
                target_va=0x40D29AE0,
                orig_callee=0x40D29428,
                fn="z502_official_map_probe_host_tick",
                kind="call_tail",
                purpose=(
                    "after the existing Gate hook in the bit-0 input path: host the "
                    "one-shot stock-MMU map/unmap diagnostic in the event worker task"
                ),
            )
        ]
