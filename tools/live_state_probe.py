#!/usr/bin/env python3
"""Read-only live probe for the Z50II gate state block (0x0a0340bf28).

Uses the zr-opengate PTP read transport (the same tooling used by earlier
SndPak/CardWav probes). Samples the state block while idle and prints only changes.

Usage:
  DYLD_LIBRARY_PATH=<venv>/lib <venv>/bin/python tools/live_state_probe.py --seconds 30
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

WINDOWS = (proto.AddressRange(0x0A03341000, 0x0A03E7E000, "z50ii_live_runtime"),)

LDIAG_VA = 0x0A0340BF5B  # stage-3 loader diag block (TEXT_INIT spare slot 0xC1)


def decode_ldiag(raw: bytes, reader) -> str:
    """Decode the 48-byte stage-3 loader diag block and follow module_state_va."""
    if len(raw) < 48:
        return ""
    magic, abi, size, flags = struct.unpack_from("<IHHI", raw, 0)
    pva, ava, sva, ticks, result = struct.unpack_from("<QQQII", raw, 16)
    out = (f"ldiag magic={magic:#010x} abi={abi} size={size} flags={flags:#x} "
           f"(LOADED={bool(flags & 1)} ABANDON={bool(flags & 2)} ALIAS_ON={bool(flags & 4)}) "
           f"payload={pva:#x} api={ava:#x} state={sva:#x} mod_ticks={ticks} result={result:#x}")
    if magic == 0x31444C5A and sva:
        try:
            cnt = struct.unpack("<I", reader.read(sva, 4))[0]
            out += f" mod_counter={cnt}"
        except Exception as exc:  # noqa: BLE001
            out += f" mod_counter=?({type(exc).__name__})"
    return out


def decode(raw: bytes) -> str:
    if len(raw) < 48:
        return ""
    (magic, abi, size, region, flags, error, boots, ticks, last, slot, aux0, aux1) = \
        struct.unpack_from("<12I", raw, 0)
    slot_str = "native" if slot == 0xFFFFFFFF else str(slot)
    return (f"magic={magic:#08x} abi={abi} size={size} region={region} flags={flags:#x} "
            f"err={error} boots={boots} ticks={ticks} last={last} slot={slot_str} "
            f"aux={aux0:#x}/{aux1:#x}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--addr", default="0x0a0340bf28")
    ap.add_argument("--size", type=lambda s: int(s, 0), default=48)
    ap.add_argument("--seconds", type=float, default=20.0)
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--extra-addr", default=None, help="optional second address to read 4 bytes every sample (e.g. 0x0a03e6a1c4)")
    ap.add_argument("--diag", action="store_true", help="also read the stage-3 loader diag block (0x0a0340bf5b) and follow module_state_va")
    ap.add_argument("--shutter", action="store_true", help="also read shutter_sound anchor, slot 6/7, and 0x220A/type/vol/silent controls")
    ap.add_argument("--replug", action="store_true", help="wait for a physical USB unplug/replug before reading")
    ap.add_argument("--replug-wait-s", type=float, default=120.0)
    args = ap.parse_args()
    addr = int(args.addr, 0)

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
            t0 = time.monotonic()
            last = None
            while time.monotonic() - t0 < args.seconds:
                raw = reader.read(addr, args.size)
                extra_text = ""
                if args.extra_addr:
                    ex = reader.read(int(args.extra_addr, 0), 4)
                    extra_text = f" word[{args.extra_addr}]={ex.hex()} (0x{int.from_bytes(ex, 'little'):08x})"
                if args.diag:
                    lraw = reader.read(LDIAG_VA, 48)
                    extra_text += " | " + decode_ldiag(lraw, reader)
                if args.shutter:
                    araw = reader.read(0x0A0340BF60, 40)
                    amagic, aver, aram, amode, aapp, aac, arc, aks, aerr = struct.unpack("<IIQIIIIII", araw)
                    s6p, s6l = struct.unpack("<QI", reader.read(0x0A03A203C0, 12))
                    s7p, s7l = struct.unpack("<QI", reader.read(0x0A03A203D0, 12))
                    en = struct.unpack("<I", reader.read(0x0A03E7CD88, 4))[0]
                    ty = struct.unpack("<I", reader.read(0x0A03E70D28, 4))[0]
                    si = struct.unpack("<I", reader.read(0x0A03E70D08, 4))[0]
                    vo = struct.unpack("<I", reader.read(0x0A03A20254, 4))[0]
                    sd_st = (aks >> 16) & 0xF
                    sd_names = {0: "idle", 1: "pend", 2: "ok", 3: "none", 4: "err"}
                    extra_text += (
                        f" | snd magic={amagic:#x} ram={aram:#x} mode={amode}/{aapp} "
                        f"sd={sd_names.get(sd_st, str(sd_st))} "
                        f"apply={aac} rest={arc} err={aerr} "
                        f"slot6={s6p:#x}/{s6l} slot7={s7p:#x}/{s7l} "
                        f"en={en} type={ty} vol={vo} silent={si}"
                    )
                key = (raw, extra_text)
                if key != last:
                    el = time.monotonic() - t0
                    print(f"{el:6.2f}s {raw.hex()} {decode(raw)}{extra_text}", flush=True)
                    last = key
                time.sleep(args.interval)
            print("DONE", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"PROBE_ERROR: {type(exc).__name__}: {exc}", flush=True)
        return 2
    finally:
        stop = True


if __name__ == "__main__":
    raise SystemExit(main())
