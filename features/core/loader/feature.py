"""Stable stage-2 Loader: WL.PATCH validation and fail-closed SD probing.

This feature intentionally has no heap use, page-table edits, executable
aliases, payload execution or dynamic registration. Those experimental
stage-3 paths are archived under runtime/experimental and are not selectable.
"""
from __future__ import annotations

from z502patch.builder import ROOT, Feature


class LoaderFeature(Feature):
    name = "loader"
    domain = "core"
    description = ("Stable stage-2 Loader: WL.PATCH validation + 1 Hz SD probe; "
                   "validation-only, fail-closed, no dynamic code execution")
    c_sources = (ROOT / "runtime" / "z502_loader.c",)
    ram_bytes = 0  # status is kept in gate aux0/aux1
    requires = ("gate",)
    tick_fn = "z502_loader_tick"  # 20 Hz; probes and validates about once per second
