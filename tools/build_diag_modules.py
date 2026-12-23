#!/usr/bin/env python3
"""Build the D1-D4 stage-3 diagnostic modules into WL.PATCH files and print a
host-side verification table (sizes, entry_rva, SHA-256, section/RO checks).

Only the CURRENT module should be renamed to WL.PATCH on the SD card; the
others are emitted under their distinct D* names and never loaded by the
Loader (it only probes A:\\Z50II\\WL.PATCH / WL.SKIP).

Run with the libusb venv python (needs clang + rust-lld only; no unicorn).
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from make_wlpatch import build_module_image, build_patch  # noqa: E402

MODULES = (
    ("D1_ALIAS_ONLY", ROOT / "tests" / "data" / "diag" / "D1_ALIAS_ONLY.c"),
    ("D2_NOOP_TICK", ROOT / "tests" / "data" / "diag" / "D2_NOOP_TICK.c"),
    ("D3_HEAP_INIT", ROOT / "tests" / "data" / "diag" / "D3_HEAP_INIT.c"),
    ("D4_HEARTBEAT", ROOT / "tests" / "data" / "diag" / "D4_HEARTBEAT.c"),
)


def main() -> int:
    out_dir = ROOT / "build" / "test_patches"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"{'module':14s} {'entry_rva':9s} {'img':>5s} {'patch':>6s}  sha256 (first 16)")
    for name, src in MODULES:
        img, entry = build_module_image(src)          # raises if .data/.bss/.got present
        patch = build_patch(img[:0] + img)            # module header prepended below
        # build_module_image returns code bytes from 0x20; header is 32 B.
        mod_hdr = int(0).to_bytes(0, "little")  # placeholder
        # reuse make_wlpatch's header layout
        import struct
        mod_hdr = struct.pack("<QIIIIII", 0x00444D3230355A, 1, 32, entry, 0, 0, 0)
        payload = mod_hdr + img
        blob = build_patch(payload)
        path = out_dir / f"{name}.PATCH"
        path.write_bytes(blob)
        sha = hashlib.sha256(blob).hexdigest()
        print(f"{name:14s} {entry:#08x}   {len(img):5d} {len(blob):6d}  {sha[:16]}…  -> {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
