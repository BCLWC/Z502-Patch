#!/usr/bin/env python3
"""Offline checks for the disabled stock-MMU map probe.

The test replaces the stock heap/MMU service with register-level stubs, so it
verifies argument order, call ordering, result handling and rollback. It does
not prove the real MMU; the hardware phase is intentionally separate.
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from z502patch import builder, linker  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
GATE_VA = 0x0A0340BF28
PROBE_VA = 0x0A0340BF5B
EXEC_VA = 0x0A40000000
HEAP_VA = 0x0A10001040

HEAP_ALLOC = 0x40D31130
HEAP_FREE = 0x40D31170
RANGE_UNMAPPED = 0x40172F4C
MAP_EXISTING = 0x4016EB68
TLB_SYNC = 0x4016F178
ICACHE_SYNC = 0x4016F27C
UNMAP_RANGE = 0x40172380

PH_WAIT_READY = 1
PH_MAPPING = 7
PH_CALLED = 11
PH_DONE = 13
ERR_HEAP = 1
ERR_RANGE_BUSY = 3
ERR_MAP_REJECTED = 4
ERR_ENTRY_RESULT = 5
ERR_UNMAP = 6

F_CLAIMED = 0x01
F_MAPPED = 0x04
F_UNMAPPED = 0x08
F_FREED = 0x10
F_TERMINAL = 0x20
F_SUCCESS = 0x40
F_MAP_ATTEMPTED = 0x80

STATE = struct.Struct("<IHBBIIQQQhhhhB2s")
assert STATE.size == 51


def build_probe() -> linker.LinkedImage:
    pkg = builder.firmware_package()
    payload_va = int(pkg["layout"]["payload_va"], 16)
    with tempfile.TemporaryDirectory() as td:
        return linker.compile_and_link(
            [ROOT / "runtime" / "experimental" / "z502_official_map_probe.c"],
            [builder.FIRMWARE_DIR, builder.RUNTIME_DIR],
            Path(td),
            payload_va,
        )


def decode_state(raw: bytes) -> dict:
    vals = STATE.unpack(raw)
    return {
        "magic": vals[0], "abi": vals[1], "phase": vals[2], "error": vals[3],
        "calls": vals[4], "gate_ticks": vals[5], "heap_va": vals[6],
        "page_pa": vals[7], "exec_va": vals[8], "range_rc": vals[9],
        "map_rc": vals[10], "call_rc": vals[11], "unmap_rc": vals[12],
        "flags": vals[13],
    }


def main() -> int:
    from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    linked = build_probe()
    fn = linked.symbols["z502_official_map_probe_host_tick"]

    # The source has no direct page-table or TLB/TTBR instruction. Mapping is by
    # calls through typed function pointers to the audited stock entry points.
    text = b"".join(data for _va, data in linked.sections)
    source_va = min(va for va, _data in linked.sections)
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoded = list(md.disasm(text, source_va))
    assert len(decoded) > 80
    for ins in decoded:
        s = f"{ins.mnemonic} {ins.op_str}".lower()
        assert "tlbi" not in s and "ttbr" not in s and "mrs" not in s, (hex(ins.address), s)

    def make_uc(
        *,
        gate_ticks: int = 40,
        heap_ptr: int = HEAP_VA,
        range_rc: int = 1,
        map_rc: int = 0,
        unmap_rc: int = 0,
        result_value: int = 0x5A,
    ):
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        low = fn & ~0xFFF
        uc.mem_map(low, 0x10000)
        for va, data in linked.sections:
            uc.mem_write(va, data)
        uc.mem_map(STOP, 0x1000)
        uc.mem_map(0x60000000, 0x10000)
        uc.mem_map(GATE_VA & ~0xFFF, 0x1000)
        uc.mem_map(0x0A10000000, 0x4000)
        uc.mem_map(EXEC_VA, 0x1000)

        for address in {
            HEAP_ALLOC, HEAP_FREE, RANGE_UNMAPPED, MAP_EXISTING,
            TLB_SYNC, ICACHE_SYNC, UNMAP_RANGE,
        }:
            page = address & ~0xFFF
            try:
                uc.mem_map(page, 0x1000)
            except Exception:
                pass
            uc.mem_write(address, bytes.fromhex("c0035fd6"))  # ret

        events: list[tuple] = []
        executed: list[int] = []

        def regs(lib, count: int = 5) -> list[int]:
            return [lib.reg_read(R.UC_ARM64_REG_X0 + i) for i in range(count)]

        def service(_uc, address: int, _size: int, _data) -> None:
            x = regs(_uc)
            if address == HEAP_ALLOC:
                events.append(("alloc", x[0] & 0xFFFFFFFF, x[1] & 0xFFFFFFFF))
                _uc.reg_write(R.UC_ARM64_REG_X0, heap_ptr & 0xFFFFFFFFFFFFFFFF)
            elif address == HEAP_FREE:
                events.append(("free", x[0]))
            elif address == RANGE_UNMAPPED:
                events.append(("range", x[0], x[1], x[2], x[3] & 0xFFFFFFFF))
                _uc.reg_write(R.UC_ARM64_REG_X0, range_rc & 0xFFFFFFFFFFFFFFFF)
            elif address == MAP_EXISTING:
                events.append(("map", x[0], x[1], x[2], x[3] & 0xFFFFFFFF))
                if map_rc >= 0:
                    raw = bytes(_uc.mem_read(x[2], 8))
                    first = struct.unpack("<I", raw[:4])[0] & ~0xFFFF
                    patched = first | ((result_value & 0xFFFF) << 5)
                    _uc.mem_write(x[0], struct.pack("<II", patched, 0xD65F03C0))
                _uc.reg_write(R.UC_ARM64_REG_X0, map_rc & 0xFFFFFFFFFFFFFFFF)
            elif address == TLB_SYNC:
                events.append(("tlb", x[0], x[1]))
            elif address == ICACHE_SYNC:
                events.append(("icache", x[0], x[1]))
            elif address == UNMAP_RANGE:
                events.append(("unmap", x[0], x[1], x[2], x[3] & 0xFFFFFFFF, x[4] & 0xFFFFFFFF))
                _uc.reg_write(R.UC_ARM64_REG_X0, unmap_rc & 0xFFFFFFFFFFFFFFFF)

        def mapped_code(_uc, address: int, _size: int, _data) -> None:
            executed.append(address)

        uc.hook_add(UC_HOOK_CODE, service, begin=min(
            HEAP_ALLOC, HEAP_FREE, RANGE_UNMAPPED, MAP_EXISTING,
            TLB_SYNC, ICACHE_SYNC, UNMAP_RANGE,
        ), end=max(
            HEAP_ALLOC, HEAP_FREE, RANGE_UNMAPPED, MAP_EXISTING,
            TLB_SYNC, ICACHE_SYNC, UNMAP_RANGE,
        ))
        uc.hook_add(UC_HOOK_CODE, mapped_code, begin=EXEC_VA, end=EXEC_VA + 0xFFF)

        def set_gate(ticks: int, flags: int = 1) -> None:
            uc.mem_write(
                GATE_VA,
                struct.pack("<12I", 0x5A353032, 3, 48, 51, flags, 0, 1, ticks, ticks, 0, 0, 0),
            )

        def run() -> None:
            uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
            uc.reg_write(R.UC_ARM64_REG_X30, STOP)
            uc.emu_start(fn, STOP, count=2_000_000)
            assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP

        set_gate(gate_ticks)
        return uc, events, executed, set_gate, run

    # Readiness gate: no heap or MMU work before the cyclic contract is healthy.
    uc, events, executed, set_gate, run = make_uc(gate_ticks=39)
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["phase"] == PH_WAIT_READY and not events and s["calls"] == 1, s

    # Success path and warm-session retry.
    uc, events, executed, set_gate, run = make_uc()
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["error"] == 0 and s["phase"] == PH_DONE and s["flags"] == 0x7A, s
    assert s["call_rc"] == 0x5A and executed and executed[0] == EXEC_VA, (s, executed)
    assert events[0] == ("alloc", 0x2000, 0), events
    assert events[1] == ("range", 0x0A04D18E00, EXEC_VA, 0x1000, 0xFFFFFFFF), events
    assert events[2][0] == "map" and events[2][1:] == (EXEC_VA, 0x1000, s["page_pa"], 0xF), events
    assert events[3] == ("tlb", EXEC_VA, 0x1000) and events[4] == ("icache", EXEC_VA, 0x1000), events
    assert events[-4] == ("unmap", 0x0A04D18E00, EXEC_VA, 0x1000, 1, 0xFFFFFFFF), events
    assert events[-3:] == [("tlb", EXEC_VA, 0x1000), ("icache", EXEC_VA, 0x1000), ("free", HEAP_VA)], events
    assert not events[len(events) - 4][0] == "free"
    count = len(events)
    run()
    assert len(events) == count, "terminal probe must not repeat MMU/heap work"

    # Warm wake rewinds Gate ticks; stale terminal state is discarded and the
    # probe can execute once in the new session.
    set_gate(0)
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["phase"] == PH_WAIT_READY and s["flags"] & F_TERMINAL == 0, s
    set_gate(40)
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["flags"] & F_SUCCESS and sum(e[0] == "alloc" for e in events) == 2, s

    # Occupied target: refuse before map and release the untouched heap block.
    uc, events, _executed, _set_gate, run = make_uc(range_rc=0)
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["error"] == ERR_RANGE_BUSY and s["phase"] == PH_DONE, s
    assert [e[0] for e in events] == ["alloc", "range", "free"], events

    # Mapping rejection still attempts the official unmap before freeing.
    uc, events, _executed, _set_gate, run = make_uc(map_rc=-1000)
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["error"] == ERR_MAP_REJECTED and s["flags"] & F_FREED, s
    assert [e[0] for e in events] == ["alloc", "range", "map", "unmap", "tlb", "icache", "free"], events

    # Wrong entry result is a failed diagnostic, but mapping is fully rolled back.
    uc, events, _executed, _set_gate, run = make_uc(result_value=0x5B)
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["error"] == ERR_ENTRY_RESULT and s["flags"] & F_FREED, s
    assert [e[0] for e in events][-1] == "free", events

    # Failed unmap must retain the physical heap page: freeing it would leave a
    # dangling executable alias. The diagnostic goes terminal instead.
    uc, events, _executed, _set_gate, run = make_uc(unmap_rc=-1000)
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["error"] == ERR_UNMAP and s["flags"] & F_TERMINAL, s
    assert not (s["flags"] & F_FREED) and "free" not in [e[0] for e in events], (s, events)

    # Heap failure touches neither MMU range nor target VA.
    uc, events, _executed, _set_gate, run = make_uc(heap_ptr=0)
    run()
    s = decode_state(bytes(uc.mem_read(PROBE_VA, 51)))
    assert s["error"] == ERR_HEAP and [e[0] for e in events] == ["alloc"], (s, events)

    print("OFFICIAL MAP PROBE OK: readiness, stock API order, code call, rollback, no-UAF")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
