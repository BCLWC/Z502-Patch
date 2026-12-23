#!/usr/bin/env python3
"""Read-only L1/L2/L3 ownership audit for the Z50II C1.03 boot map.

This probe only issues service-mode memory reads. It walks the live TTBR0
translation tables, prints unmapped L1 slots, and expands selected 1 GiB
regions down to 4 KiB pages so candidate fixed virtual windows can be chosen
from observed mappings rather than guesses.

Run with the Nikon libusb venv:
  ... tools/boot_memory_probe.py --replug --replug-wait-s 300
"""
from __future__ import annotations

import argparse
import os
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

ZR = Path(os.environ.get("Z502_ZR_OPENGATE", "../zr-opengate")).expanduser()
sys.path.insert(0, str(ZR / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import usb_service_protocol as proto  # noqa: E402
import zr_usb_live as live  # noqa: E402
from page_walk_probe import attrs, decode, read_table, RAM_A, RAM_B  # noqa: E402

TTBR0_VAR_VA = 0x0A028001A8
WINDOWS = (
    proto.AddressRange(RAM_B[0], RAM_B[1], "ram_b_page_tables"),
    proto.AddressRange(RAM_A[0], RAM_A[1], "ram_a_page_tables"),
)


def attr_key(d: int, kind: str) -> tuple[int, int, int, int, int, int]:
    return (
        (d >> 2) & 7,
        (d >> 6) & 3,
        (d >> 8) & 3,
        (d >> 10) & 1,
        (d >> 53) & 1,
        (d >> 54) & 1,
    )


def print_zero_runs(values: list[int]) -> None:
    start = None
    for i, value in enumerate(values + [1]):
        if value == 0 and start is None:
            start = i
        elif value != 0 and start is not None:
            end = i - 1
            print(f"  zero [{start:#05x}..{end:#05x}] 1GiB slots={end - start + 1}")
            start = None


def dump_l2_region(reader, l1_entries: list[int], region: int) -> None:
    d1 = l1_entries[region]
    if not (d1 & 1) or not (d1 & 2):
        print(f"\nL1[{region:#x}] is not a table: {d1:#018x}")
        return
    l2_pa = d1 & 0x0000FFFFFFFFF000
    l2 = read_table(reader, l2_pa, 2)
    base = region << 30
    print(f"\n== L1[{region:#x}] VA {base:#012x} L2={l2_pa:#x} ==")
    for j, d2 in enumerate(l2):
        kind2, out2 = decode(d2, 2)
        if kind2 == "INVALID":
            continue
        va2 = base + (j << 21)
        if kind2 == "BLOCK":
            print(
                f"  L2[{j:#05x}] {va2:#012x}..{va2 + 0x1fffff:#012x} "
                f"BLOCK -> {out2:#x} {attrs(d2)}"
            )
            continue
        if kind2 != "TABLE":
            print(f"  L2[{j:#05x}] {va2:#012x} {kind2} -> {out2:#x}")
            continue
        l3 = read_table(reader, out2, 3)
        print(
            f"  L2[{j:#05x}] {va2:#012x}..{va2 + 0x1fffff:#012x} "
            f"TABLE -> {out2:#x}"
        )
        run_start = None
        run_key = None
        run_out = None
        for p in range(513):
            if p < 512:
                d3 = l3[p]
                kind3, out3 = decode(d3, 3)
                key = (kind3,) + attr_key(d3, kind3) if kind3 == "PAGE" else (kind3,)
            else:
                key = None
                out3 = 0
            contiguous = (
                p < 512
                and key == run_key
                and (key[0] != "PAGE" or out3 == run_out + (p - run_start) * 0x1000)
            )
            if run_start is not None and contiguous:
                run_out = out3
                continue
            if run_start is not None:
                va_start = va2 + (run_start << 12)
                va_end = va2 + (p << 12) - 1
                if run_key[0] == "PAGE":
                    first_d = l3[run_start]
                    print(
                        f"    pages [{run_start:#05x}..{p - 1:#05x}] "
                        f"{va_start:#012x}..{va_end:#012x} "
                        f"PA {run_out - (p - 1 - run_start) * 0x1000:#x} {attrs(first_d)}"
                    )
                else:
                    print(
                        f"    {run_key[0]} [{run_start:#05x}..{p - 1:#05x}] "
                        f"{va_start:#012x}..{va_end:#012x}"
                    )
            if p < 512 and key and key[0] != "INVALID":
                run_start, run_key, run_out = p, key, out3
            else:
                run_start = run_key = run_out = None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replug", action="store_true")
    ap.add_argument("--replug-wait-s", type=float, default=300.0)
    ap.add_argument("--regions", default="1,0x28")
    args = ap.parse_args()

    stop = False

    def killer() -> None:
        while not stop:
            subprocess.run(["pkill", "-9", "ptpcamerad"], capture_output=True)
            time.sleep(0.15)

    threading.Thread(target=killer, daemon=True).start()
    try:
        usb = live._load_usb()
        if args.replug:
            print("WAITING_FOR_UNPLUG", flush=True)
            if not live.wait_for_replug(live.find_nikon_devices, usb, wait_s=args.replug_wait_s):
                print("NO_REPLUG", flush=True)
                return 3
            print("REPLUG_SEEN", flush=True)
            time.sleep(0.8)
        transport = live.open_transport_with_wait(
            live.open_nikon_transport, usb, wait_s=8, timeout_ms=3000
        )
        collector = proto.ServiceModeCollector(transport, windows=WINDOWS)
        with collector.open_reads(passes=1) as reader:
            print("READY", flush=True)
            ttbr0 = struct.unpack("<Q", reader.read(TTBR0_VAR_VA, 8))[0]
            l1_pa = ttbr0 & 0x0000FFFFFFFFF000
            print(f"TTBR0 var={ttbr0:#x} L1={l1_pa:#x}")
            l1 = read_table(reader, l1_pa, 1)
            present = [(i, d) for i, d in enumerate(l1) if d & 1]
            print(f"present L1 entries={len(present)}")
            for i, d in present:
                kind, out = decode(d, 1)
                print(
                    f"  L1[{i:#05x}] {i << 30:#012x}..{((i + 1) << 30) - 1:#012x} "
                    f"{kind:6s} -> {out:#x}"
                )
            print_zero_runs(list(l1))
            for text in args.regions.split(","):
                dump_l2_region(reader, l1, int(text, 0))
        print("DONE", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"PROBE_ERROR: {type(exc).__name__}: {exc}", flush=True)
        return 2
    finally:
        stop = True


if __name__ == "__main__":
    raise SystemExit(main())
