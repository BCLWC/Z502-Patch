#!/usr/bin/env python3
"""Read-only verification of the audited 128 KiB fixed WL v2 window."""
from __future__ import annotations

import argparse
import hashlib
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
    proto.AddressRange(RAM_B[0], RAM_B[1], "ram_b"),
    proto.AddressRange(RAM_A[0], RAM_A[1], "ram_a"),
)

ROX_BASE = 0x408D0000
RW_BASE = 0x0A162D0000
SIZE = 0x20000


def resolve(reader, ttbr0: int, va: int) -> list[tuple[int, int, str, int, str]]:
    table = ttbr0 & 0x0000FFFFFFFFF000
    out = []
    for level, shift in ((1, 30), (2, 21), (3, 12)):
        ents = read_table(reader, table, level)
        d = ents[(va >> shift) & 0x1FF]
        kind, nxt = decode(d, level)
        out.append((level, d, kind, nxt, attrs(d) if kind in ("BLOCK", "PAGE") else ""))
        if kind in ("INVALID", "BLOCK", "PAGE"):
            break
        table = nxt
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replug", action="store_true")
    ap.add_argument("--replug-wait-s", type=float, default=300.0)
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
            print(f"TTBR0={ttbr0:#x}")
            for va in (ROX_BASE, ROX_BASE + 0x1000, RW_BASE):
                print(f"-- VA {va:#x}")
                path = resolve(reader, ttbr0, va)
                for level, d, kind, nxt, desc in path:
                    print(f"  L{level} desc={d:#018x} {kind} -> {nxt:#x} {desc}")
            try:
                data = bytearray()
                for off in range(0, SIZE, 0x4000):
                    data.extend(reader.read(RW_BASE + off, 0x4000))
                nonzero = sum(1 for b in data if b)
                print(
                    f"window bytes={len(data)} nonzero={nonzero} "
                    f"sha256={hashlib.sha256(data).hexdigest()}"
                )
                if nonzero:
                    first = next(i for i, b in enumerate(data) if b)
                    print(f"first_nonzero offset={first:#x} va={RW_BASE + first:#x}")
            except Exception as exc:  # noqa: BLE001
                print(
                    f"WINDOW_READ_DENIED: {type(exc).__name__}: {exc} "
                    "(mapping checks above are still valid)"
                )
        print("DONE", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"PROBE_ERROR: {type(exc).__name__}: {exc}", flush=True)
        return 2
    finally:
        stop = True


if __name__ == "__main__":
    raise SystemExit(main())
