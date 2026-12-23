"""Base runtime gate feature: ABI v3 state contract + native 10 Hz CaptureService periodic tick.

Mirrors z52-patch's features/core/gate/feature.py declaration style: hooks a
stock steady-state periodic BL site (0x40f871e0 -> 0x40fab900) instead of
competing for the stock-owned CyclicTimer table (0x0a0357a420).
"""
from __future__ import annotations

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import ROOT, Feature
from z502patch.hooks import HookSpec


class GateFeature(Feature):
    name = "gate"
    domain = "core"
    description = "Base runtime gate: ABI v3 RAM state + native 10 Hz periodic tick + persist helper"
    c_sources = (
        ROOT / "runtime" / "z502_gate.c",
        ROOT / "runtime" / "z502_persist.c",
    )
    ram_bytes = 51  # declared budget: candidate TEXT_INIT spare slot 0x0a0340bf28 (51 B, borrowed, not an allocator pool yet)
    tick_fn = "z502_gate_tick"  # invoked at 10 Hz via generated z502_modules_tick() from z502_gate_periodic_entry

    def hooks(self) -> list[HookSpec]:
        site, orig = FW_HOOKS.CAPTURE_PERIODIC_TICK
        boot_site, boot_orig = FW_HOOKS.EARLY_BOOT_INIT
        return [
            HookSpec(
                target_va=site,
                orig_callee=orig,
                fn="z502_gate_periodic_entry",
                kind="call_tail",
                purpose="CaptureService 100 ms (10 Hz) task BL hook -> gate periodic dispatch (no shared table)",
            ),
            HookSpec(
                target_va=boot_site,
                orig_callee=boot_orig,
                fn="z502_gate_boot_clear",
                kind="call_tail",
                purpose="early EL1 boot/warm-resume call site: wipe gate state for clean re-init (single-threaded)",
            ),
        ]
