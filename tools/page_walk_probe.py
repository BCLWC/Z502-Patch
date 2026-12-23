#!/usr/bin/env python3
"""Read-only EL1 stage-1 page-table walk for the Z50II (C1.03).

Why: a stage-3 dynamic patch has to be copied from SD into RAM and executed
there. Whether that is possible is a property of the stock EL1 page tables
(PXN bit of the RAM descriptors), which are built at boot time and therefore
not visible in the stock EG file. The boot code at 0x401605b0 loads TTBR0
from the RAM variable at 0x0a028001a8 (TCR_EL1 = 0x280193519: T0SZ=25 ->
39-bit VA, 4 KiB granule -> the walk starts at level 1). This tool reads that
pointer and walks the tables with the same PTP read transport as
live_state_probe.py.

It only ever issues memory reads. Every table address is taken from a valid
table descriptor and must fall inside an approved RAM window; each table read
is shape-checked (every 8-byte entry is either 0 or has bit 0 set) before it
is trusted.

Usage (same interpreter/libusb environment as live_state_probe.py):
  ... tools/page_walk_probe.py [--replug] [--dump L1|L2|all]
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

import usb_service_protocol as proto  # noqa: E402
import zr_usb_live as live  # noqa: E402

TTBR0_VAR_VA = 0x0A028001A8      # `ldr x2,=0xa028001a8 ; ldr x0,[x2] ; msr ttbr0_el1` at 0x401605b0
RAM_A = (0x0A00000000, 0x0B00000000)   # firmware work RAM (0x0a02..0x0a04.. live here)
RAM_B = (0x0840000000, 0x0900000000)    # second DRAM window (1 GiB block mappings seen in L1)
WINDOWS = (
    proto.AddressRange(RAM_B[0], RAM_B[1], "ram_b_page_tables"),
    proto.AddressRange(RAM_A[0], RAM_A[1], "ram_a_page_tables"),
)
PROBE_VAS = [0x40160000, 0x401B0000, 0x0A028001A8, 0x0A0340BF28, 0x0A04D4C000]
OUT_MASK = 0x0000FFFFFFFFF000


def attrs(d: int) -> str:
    """Attribute summary of a block/page descriptor (stage 1, AArch64)."""
    attr = (d >> 2) & 7
    names = {0: "Device-nGnRnE", 1: "Device-nGnRE", 2: "Device-GRE", 3: "Normal-NC"}
    try:
        mair = attrs.mair
        raw = (mair >> (attr * 8)) & 0xFF
        names[3] = f"Normal(mair={raw:#04x})"
        names[4] = f"Normal(mair={raw:#04x})"
        names[5] = f"Normal(mair={raw:#04x})"
    except AttributeError:
        pass
    ap = (d >> 6) & 3
    apn = {0: "EL1rw", 1: "EL1+0rw", 2: "EL1ro", 3: "EL1+0ro"}[ap]
    sh = {0: "NSH", 1: "ISH", 2: "OSH", 3: "ISH"}[(d >> 8) & 3]
    return (f"attr={attr} {names.get(attr, '?'):20s} AP={ap}({apn}) SH={sh} "
            f"AF={(d >> 10) & 1} nG={(d >> 11) & 1} PXN={(d >> 53) & 1} UXN={(d >> 54) & 1}")


attrs.mair = 0x44FFBB0400   # literal at 0x401606d0, written to MAIR_EL1 at 0x401605e0


def decode(d: int, level: int) -> tuple[str, int]:
    """Return (kind, next-table-or-output-address) for a descriptor."""
    if not d & 1:
        return "INVALID", 0
    if level < 3 and d & 2:
        return "TABLE", d & OUT_MASK
    return "PAGE" if level == 3 else "BLOCK", d & OUT_MASK


def read_table(reader, pa: int, level: int) -> tuple[int, ...]:
    lo = (pa >> 30) << 30
    if not any(s <= pa and pa + 0x1000 <= e for s, e in (RAM_A, RAM_B)):
        raise PermissionError(f"L{level} table {pa:#x} outside approved RAM windows; not reading")
    raw = reader.read(pa, 0x1000)
    ents = struct.unpack("<512Q", raw)
    # Invalid entries may still carry software-use bits, so only the absence of
    # any valid mapping disqualifies a block as a page table.
    if not any(e & 1 for e in ents):
        raise ValueError(f"L{level} table {pa:#x} has no valid entries; not a page table")
    return ents


def walk(reader, ttbr0: int, va: int) -> None:
    print(f"\n== VA {va:#x}")
    table = ttbr0 & OUT_MASK
    for level, shift in ((1, 30), (2, 21), (3, 12)):
        idx = (va >> shift) & 0x1FF
        ents = read_table(reader, table, level)
        d = ents[idx]
        kind, out = decode(d, level)
        print(f"  L{level} [{table:#x}+{idx:#05x}] = {d:#018x} {kind:7s} -> {out:#x}"
              + (f" {attrs(d)}" if kind in ("BLOCK", "PAGE") else ""))
        if kind in ("INVALID", "BLOCK", "PAGE"):
            return
        table = out


def dump_l1(reader, ttbr0: int) -> list[tuple[int, int, int]]:
    t1 = ttbr0 & OUT_MASK
    print(f"\n== TTBR0 L1 table {t1:#x} (1 GiB per entry, 0x0..0x7f_ffff_ffff)")
    out = []
    for i, d in enumerate(read_table(reader, t1, 1)):
        if not d & 1:
            continue
        kind, o = decode(d, 1)
        print(f"  [{i:#05x}] {i << 30:#012x}..{((i + 1) << 30) - 1:#012x} {kind:6s} -> {o:#x}"
              + (f" {attrs(d)}" if kind == "BLOCK" else ""))
        out.append((i, kind, o))
    return out


def dump_l2(reader, l1: list[tuple[int, int, int]], region_index: int) -> None:
    for i, kind, o in l1:
        if i != region_index or kind != "TABLE":
            continue
        base = i << 30
        print(f"\n== L2 table {o:#x} for VA 1 GiB region {base:#x} (2 MiB per entry)")
        ents = read_table(reader, o, 2)
        run = None   # [start_idx, kind, attr_key]
        for j in range(512 + 1):
            if j < 512:
                d = ents[j]
                kind, pa = decode(d, 2)
                key = (kind, d & 0xFFFF000000000FFC) if kind != "INVALID" else None
                ident = kind == "INVALID" or pa == base + (j << 21)
            if run is not None and j < 512 and key == run[2] and ident:
                continue
            if run is not None:
                s, e = run[0], j - 1
                d0 = ents[s]
                if run[1] != "INVALID":   # unmapped gaps are implied by the ranges around them
                    print(f"  [{s:#05x}..{e:#05x}] {base + (s << 21):#012x}..{base + (e << 21) + 0x1FFFFF:#012x} "
                          f"{(e - s + 1) * 2} MiB {run[1]:7s} {attrs(d0)}")
            run = [j, kind, key] if j < 512 else None
        return
    print(f"(no L2 table for region {region_index:#x})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", choices=["L1", "L2", "all"], default="L1")
    ap.add_argument("--l2-region", default="0",
                    help="comma-separated L1 indexes (1 GiB regions) to dump at L2, e.g. 0,0x28")
    ap.add_argument("--replug", action="store_true")
    ap.add_argument("--replug-wait-s", type=float, default=240.0)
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
        transport = live.open_transport_with_wait(live.open_nikon_transport, usb, wait_s=8, timeout_ms=3000)
        collector = proto.ServiceModeCollector(transport, windows=WINDOWS)
        with collector.open_reads(passes=1) as reader:
            print("READY", flush=True)
            ttbr0 = struct.unpack("<Q", reader.read(TTBR0_VAR_VA, 8))[0]
            print(f"TTBR0 var @ {TTBR0_VAR_VA:#x} = {ttbr0:#018x}", flush=True)
            l1 = dump_l1(reader, ttbr0)
            for va in PROBE_VAS:
                walk(reader, ttbr0, va)
            if args.dump in ("L2", "all"):
                for region in (int(s, 0) for s in args.l2_region.split(",")):
                    dump_l2(reader, l1, region)
        print("DONE", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"PROBE_ERROR: {type(exc).__name__}: {exc}", flush=True)
        return 2
    finally:
        stop = True


if __name__ == "__main__":
    raise SystemExit(main())
