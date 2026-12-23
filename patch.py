#!/usr/bin/env python3
"""z502-patch host CLI — Z50II C1.03 (z52-patch style layered framework)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from features import ALL_FEATURES, PRESETS  # noqa: E402
from z502patch import builder  # noqa: E402
from z502patch.errors import BuildError  # noqa: E402


def cmd_list() -> int:
    pkg = builder.firmware_package()
    print(f"target : {pkg['model']} {pkg['firmware']}")
    print("\nfeatures:")
    for cls in ALL_FEATURES:
        hooks = cls().hooks()
        print(f"  {cls.name:10s} [{cls.domain}] {cls.description}")
        for h in hooks:
            print(f"      hook {h.target_va:#x} -> bl {h.orig_callee:#x}  fn={h.fn} ({h.kind})")
    print("\npresets:")
    for name, feats in PRESETS.items():
        print(f"  {name:8s} = {', '.join(feats)}")
    return 0


def cmd_check(stock_arg: str | None) -> int:
    pkg = builder.firmware_package()
    path = builder.resolve_stock(pkg, stock_arg)
    print(f"target   : {pkg['model']} {pkg['firmware']}")
    print(f"stock EG : {path}")
    print(f"sha256   : {pkg['eg']['sha256']}")
    print(f"base VA  : {int(pkg['eg']['base_va'], 16):#x}  size: {pkg['eg']['size']}")
    lay = pkg["layout"]
    print(f"cave     : {int(lay['cave_va'], 16):#x} (+{lay['cave_bytes']:#x}); "
          f"hooks {lay['hook_region_bytes']:#x} @ {int(lay['hook_region_va'], 16):#x}; "
          f"payload @ {int(lay['payload_va'], 16):#x}")
    sym = builder.firmware_symbols()
    site, orig = sym.FW_HOOKS.CAPTURE_PERIODIC_TICK
    boot_site, boot_orig = sym.FW_HOOKS.EARLY_BOOT_INIT
    print(f"tick hook: {site:#x} bl {orig:#x} (10 Hz CaptureService task)")
    print(f"boot hook: {boot_site:#x} bl {boot_orig:#x} (EL1 early boot/warm clear)")
    print(f"gate RAM : {sym.FW_DATA.GATE_STATE_VA:#x} ({sym.FW_DATA.GATE_STATE_SIZE} B candidate)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="z502-patch host CLI (Z50II C1.03, z52-style)")
    ap.add_argument("--stock", help="path to stock eg2295_0103d0.bi (or $Z502_STOCK_EG)")
    ap.add_argument("--out", help="output/build directory (default build/<label>)")
    ap.add_argument("--preset", default="base", choices=sorted(PRESETS), help="feature preset (default: base)")
    ap.add_argument("--features", help="comma-separated feature names (overrides --preset)")
    ap.add_argument("--list", action="store_true", help="list features, hooks and presets")
    ap.add_argument("--check", action="store_true", help="verify target/stock/hook anchors only")
    ap.add_argument("--dry-run", action="store_true", help="run the full build checks without writing files")
    ap.add_argument("--build", action="store_true", help="build selected preset and emit .zplugin + manifest")
    args = ap.parse_args()

    try:
        if args.list:
            return cmd_list()
        if not args.build and not args.dry_run:
            return cmd_check(args.stock)
        pkg = builder.firmware_package()
        stock = builder.resolve_stock(pkg, args.stock).read_bytes()
        names = [n.strip() for n in args.features.split(",") if n.strip()] if args.features else None
        label = args.features.replace(",", "+") if args.features else args.preset
        out_dir = Path(args.out) if args.out else (ROOT / "build" / label)
        res = builder.build(stock=stock, preset=args.preset, feature_names=names,
                            out_dir=out_dir, dry_run=args.dry_run,
                            label=(args.features.replace(",", "+") if args.features else None))
        view = {k: v for k, v in res.items() if k != "_paths"}
        print(json.dumps(view, indent=2, ensure_ascii=False))
        if "_paths" in res:
            print(f"\nzplugin : {res['_paths']['zplugin']}")
            print(f"manifest: {res['_paths']['manifest']}")
        else:
            print("\nDRY-RUN: nothing written")
        return 0
    except (BuildError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
