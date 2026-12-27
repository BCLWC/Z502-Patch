#!/usr/bin/env python3
"""Unicorn tests: gate ABI v3 state contract, native 10 Hz CaptureService hook,
disable pass-through, persist API golden vectors, and early-boot/warm-resume clear.

Run with a Python that has unicorn:
  <venv>/bin/python tests/test_gate_unicorn.py
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from z502patch import builder, zplugin  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
LEGACY_REG_FN = 0x40D6995C
LEGACY_CYCLIC_TABLE = 0x0A0357A420
MAGIC = 0x5A353032
ABI = 3
SIZEOF = 48
REGION = 51
SLOT_NATIVE = 0xFFFFFFFF
KEYS = ("magic", "abi", "size", "region", "flags", "error", "boots", "ticks", "last", "slot", "aux0", "aux1")


def pack_state(**kw) -> bytes:
    d = {"magic": MAGIC, "abi": ABI, "size": SIZEOF, "region": REGION, "flags": 1, "error": 0,
         "boots": 1, "ticks": 0, "last": 0, "slot": SLOT_NATIVE, "aux0": 0, "aux1": 0}
    d.update(kw)
    return struct.pack("<12I", *[d[k] for k in KEYS])


def unpack_state(raw: bytes) -> dict:
    return dict(zip(KEYS, struct.unpack("<12I", raw[:48])))


def make(candidate: bytes, manifest: dict, *, preload: bytes | None = None) -> dict:
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    pkg = builder.firmware_package()
    sym = builder.firmware_symbols()
    base = int(pkg["eg"]["base_va"], 16)
    cave_va = int(pkg["layout"]["cave_va"], 16)
    hook = next(h for h in manifest["hooks"] if h["fn"] == "z502_gate_periodic_entry")
    wrapper_va = int(hook["wrapper_va"], 16)
    orig_va = int(hook["orig_target"], 16)
    boot_hook = next(h for h in manifest["hooks"] if h["fn"] == "z502_gate_boot_clear")
    boot_wrapper_va = int(boot_hook["wrapper_va"], 16)
    boot_orig_va = int(boot_hook["orig_target"], 16)
    syms = manifest["runtime"]["symbols"]
    entry_va = int(syms["z502_gate_periodic_entry"], 16)
    tick_va = int(syms["z502_gate_tick"], 16)
    mod_va = int(syms["z502_modules_tick"], 16)
    boot_va = int(syms["z502_gate_boot_clear"], 16)
    allows_va = int(syms["z502_gate_allows_features"], 16)
    valid_va = int(syms["z502_gate_state_valid"], 16)
    state_va, state_size = sym.FW_DATA.GATE_STATE_VA, sym.FW_DATA.GATE_STATE_SIZE

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(cave_va, 0x10000)
    uc.mem_write(cave_va, candidate[cave_va - base:cave_va - base + 0x10000])
    uc.mem_map(orig_va & ~0xFFF, 0x1000)
    uc.mem_write(orig_va, bytes.fromhex("c0035fd6"))       # stock 0x40fab900 stub: ret
    uc.mem_map(boot_orig_va & ~0xFFF, 0x1000)
    uc.mem_write(boot_orig_va, bytes.fromhex("c0035fd6"))  # stock 0x40160778 stub: ret
    uc.mem_map(0x60000000, 0x10000)
    uc.mem_map(STOP & ~0xFFF, 0x1000)
    uc.mem_map(state_va & ~0xFFF, 0x1000)
    uc.mem_write(state_va, preload if preload is not None else b"\xff" * state_size)

    # Deliberately keep LEGACY_REG_FN and LEGACY_CYCLIC_TABLE UNMAPPED so any
    # accidental touch of the stock-owned CyclicTimer table immediately faults!
    hits: list[int] = []
    orig_w0_seen: list[int] = []

    def hook_cb(uc_: Uc, address: int, _size: int, _data) -> None:
        hits.append(address)
        if address == orig_va:
            orig_w0_seen.append(uc_.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF)

    uc.hook_add(UC_HOOK_CODE, hook_cb)

    def state() -> dict:
        return unpack_state(bytes(uc.mem_read(state_va, 48)))

    def call_at(va: int, *, x0: int = 0x64, count: int = 20000) -> int:
        hits.clear()
        sentinels = {R.UC_ARM64_REG_X19 + i: 0x11110000 + i for i in range(10)}
        for reg, val in sentinels.items():
            uc.reg_write(reg, val)
        uc.reg_write(R.UC_ARM64_REG_X0, x0)
        uc.reg_write(R.UC_ARM64_REG_X29, 0x70000000)
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_X30, STOP)
        uc.emu_start(va, STOP, count=count)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP
        for reg, val in sentinels.items():
            assert uc.reg_read(reg) == val, "callee-saved register clobbered"
        assert uc.reg_read(R.UC_ARM64_REG_X29) == 0x70000000
        assert uc.reg_read(R.UC_ARM64_REG_SP) == STACK_TOP
        return uc.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF

    def run_wrapper(*, expect_dispatch: bool = True) -> None:
        call_at(wrapper_va, x0=0x64)
        assert hits[0] == wrapper_va and orig_va in hits and entry_va in hits
        assert hits.index(orig_va) < hits.index(entry_va) < len(hits) - 1
        assert orig_w0_seen[-1] == 0x64, "stock 0x40fab900 must receive untouched w0=100"
        if expect_dispatch:
            assert mod_va in hits and tick_va in hits
            assert hits.index(entry_va) < hits.index(mod_va) < hits.index(tick_va)
        else:
            assert mod_va not in hits and tick_va not in hits

    def run_modules() -> None:
        call_at(mod_va, count=5000)

    def run_boot_clear() -> None:
        call_at(boot_wrapper_va, count=5000)
        assert hits[0] == boot_wrapper_va and boot_orig_va in hits and boot_va in hits
        assert hits.index(boot_orig_va) < hits.index(boot_va) < len(hits) - 1

    return {"run_wrapper": run_wrapper, "run_modules": run_modules,
            "run_boot_clear": run_boot_clear, "state": state, "uc": uc,
            "state_va": state_va, "boot_wrapper_va": boot_wrapper_va,
            "boot_orig_va": boot_orig_va, "boot_va": boot_va,
            "call_at": call_at, "entry_va": entry_va, "tick_va": tick_va,
            "allows_va": allows_va, "valid_va": valid_va}


def persist_api_tests(candidate: bytes, manifest: dict) -> None:
    from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    pkg = builder.firmware_package()
    base = int(pkg["eg"]["base_va"], 16)
    cave_va = int(pkg["layout"]["cave_va"], 16)
    syms = manifest["runtime"]["symbols"]
    word1_va = 0x0A03E6A1C4
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(cave_va, 0x10000)
    uc.mem_write(cave_va, candidate[cave_va - base:cave_va - base + 0x10000])
    uc.mem_map(STOP & ~0xFFF, 0x1000)
    uc.mem_map(0x60000000, 0x10000)
    uc.mem_map(word1_va & ~0xFFF, 0x1000)
    out_va = 0x60009000

    def call(name: str, *args: int) -> int:
        va = int(syms[name], 16)
        for i, a in enumerate(args):
            uc.reg_write(R.UC_ARM64_REG_X0 + i, a & 0xFFFFFFFFFFFFFFFF)
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_X30, STOP)
        uc.emu_start(va, STOP, count=20000)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP
        return uc.reg_read(R.UC_ARM64_REG_X0)

    def r32(va: int) -> int:
        return int.from_bytes(uc.mem_read(va, 4), "little")

    # Golden vectors captured on real hardware (0x0F0B low byte = 0x01)
    assert call("z502_persist_encode_word", 0x01, 0xA001) == 0x7CA00101
    assert call("z502_persist_encode_word", 0x01, 0xA002) == 0x43A00201
    # decode valid
    for word, want in ((0x7CA00101, 0xA001), (0x43A00201, 0xA002)):
        uc.mem_write(out_va, b"\0" * 4)
        assert call("z502_persist_decode_word", word, out_va) == 1
        assert int.from_bytes(uc.mem_read(out_va, 2), "little") == want
    # decode rejects empty / bad magic / bad crc
    for bad in (0x00000001, 0x7C200101, 0x7DA00101):
        assert call("z502_persist_decode_word", bad, out_va) == 0, hex(bad)

    # field get/set roundtrip on the RAM mirror
    uc.mem_write(word1_va, (0x01).to_bytes(4, "little"))  # stock word: low byte 1, high bytes zero
    assert call("z502_persist_get_field", 0, 1, 0) == 0
    call("z502_persist_set_field", 0, 1, 1)               # GATE_OFF bit -> payload 0xA001
    assert r32(word1_va) == 0x7CA00101
    assert call("z502_persist_get_field", 0, 1, 0) == 1
    call("z502_persist_set_field", 2, 3, 2)               # bits2..3=2 -> payload 0xA009
    w = r32(word1_va)
    assert w == call("z502_persist_encode_word", 0x01, 0xA009), hex(w)
    assert call("z502_persist_get_field", 2, 3, 0) == 2
    assert call("z502_persist_get_field", 0, 1, 0) == 1
    call("z502_persist_set_field", 0, 1, 0)               # clear bit0, keep bits2..3
    w = r32(word1_va)
    assert w == call("z502_persist_encode_word", 0x01, 0xA008), hex(w)
    assert (w & 0xFF) == 0x01, "stock low byte must be preserved"
    assert call("z502_persist_read_word1", out_va) == 1
    assert int.from_bytes(uc.mem_read(out_va, 2), "little") == 0xA008

    # Word2 (0x0F20 at 0x0a03e6a218): independent 13-bit cell preserving stock low byte
    word2_va = 0x0A03E6A218
    uc.mem_write(word2_va, (0x55).to_bytes(4, "little"))
    assert call("z502_persist_read_word2", out_va) == 0
    assert call("z502_persist_get_field_w2", 0, 3, 0) == 0
    call("z502_persist_set_field_w2", 0, 3, 2)
    w2 = r32(word2_va)
    assert (w2 & 0xFF) == 0x55, "Word2 stock low byte must be preserved"
    assert call("z502_persist_get_field_w2", 0, 3, 0) == 2
    assert call("z502_persist_read_word2", out_va) == 1
    assert int.from_bytes(uc.mem_read(out_va, 2), "little") == 0xA002
    assert r32(word1_va) == w, "Word2 writes must not disturb Word1"
    print("PASS persist: golden hw vectors + Word1 (0x0F0B) & Word2 (0x0F20) isolation verified")


def gate_validation_tests(candidate: bytes, manifest: dict) -> None:
    valid = pack_state()
    malformed = {
        "magic": pack_state(magic=0xDEADBEEF),
        "abi": pack_state(abi=2),
        "size": pack_state(size=40),
        "region": pack_state(region=50),
    }

    s = make(candidate, manifest, preload=valid)
    uc = s["uc"]
    state_va = s["state_va"]
    call_at = s["call_at"]

    uc.mem_write(state_va, valid)
    assert call_at(s["valid_va"], x0=state_va) == 1, "valid state must pass validation"
    for name, raw in malformed.items():
        uc.mem_write(state_va, raw)
        assert call_at(s["valid_va"], x0=state_va) == 0, f"state_valid must reject bad {name}"

    assert call_at(s["allows_va"]) == 1, "clean re-init state must allow features"
    assert s["state"]()["ticks"] == 0
    for name, raw in malformed.items():
        uc.mem_write(state_va, raw)
        assert call_at(s["allows_va"]) == 1, f"allows_features must reinit after bad {name}"
        st = s["state"]()
        assert (st["magic"], st["abi"], st["size"], st["region"], st["flags"], st["ticks"], st["boots"]) == (
            MAGIC, ABI, SIZEOF, REGION, 1, 0, 1
        ), (name, st)

    for name, raw in malformed.items():
        uc.mem_write(state_va, raw)
        call_at(s["entry_va"])
        st = s["state"]()
        assert (st["magic"], st["abi"], st["ticks"], st["flags"]) == (MAGIC, ABI, 1, 1), (name, st)

    for name, raw in malformed.items():
        uc.mem_write(state_va, raw)
        call_at(s["tick_va"])
        st = s["state"]()
        assert (st["magic"], st["abi"], st["ticks"], st["flags"]) == (MAGIC, ABI, 1, 1), (name, st)

    disabled = pack_state(flags=2, ticks=7, last=7)
    uc.mem_write(state_va, disabled)
    assert call_at(s["allows_va"]) == 0, "disabled state must block features"
    uc.mem_write(state_va, disabled)
    call_at(s["entry_va"])
    assert s["state"]() == unpack_state(disabled), "disabled periodic entry must stay inert"
    uc.mem_write(state_va, disabled)
    call_at(s["tick_va"])
    assert s["state"]() == unpack_state(disabled), "disabled tick must stay inert"
    print("PASS 5: per-field state validation, direct allows/entry/tick reinit, disabled direct tick inert")


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="gate_only", out_dir=Path(td), dry_run=False)
        candidate = zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)

    # 1. cold garbage -> clean v3 init -> 10 Hz ticks increment strictly +1 per call;
    #    legacy CyclicTimer table/register remain unmapped (zero touch proven).
    s = make(candidate, manifest)
    s["run_wrapper"]()
    st = s["state"]()
    assert (st["magic"], st["abi"], st["size"], st["region"]) == (MAGIC, ABI, SIZEOF, REGION), st
    assert (st["flags"], st["error"], st["boots"], st["ticks"], st["last"], st["slot"]) == (
        1, 0, 1, 1, 1, SLOT_NATIVE
    ), st
    s["run_wrapper"]()
    s["run_wrapper"]()
    st = s["state"]()
    assert (st["ticks"], st["last"], st["flags"], st["error"], st["slot"]) == (3, 3, 1, 0, SLOT_NATIVE), st
    print("PASS 1: garbage -> v3 init, native 10 Hz wrapper bumps ticks 1->2->3, zero CyclicTimer touch")

    # 2. DISABLED flag -> inert: periodic entry and dispatcher guard both skip feature ticks
    pre = pack_state(flags=2, ticks=7, last=7, boots=1, slot=SLOT_NATIVE)
    s = make(candidate, manifest, preload=pre)
    s["run_wrapper"](expect_dispatch=False)
    want = unpack_state(pre)
    assert s["state"]() == want, (s["state"](), want)
    s["run_modules"]()
    assert s["state"]() == want, "disabled dispatcher must not run feature ticks"
    print("PASS 2: DISABLED -> periodic entry and dispatcher inert, state untouched")

    # 3. wrong ABI/struct_size -> wiped & reinitialised (even if DISABLED was set in the bad block)
    bad = pack_state(abi=2, size=40, flags=2, ticks=99, slot=3)
    s = make(candidate, manifest, preload=bad)
    s["run_wrapper"]()
    st = s["state"]()
    assert (st["magic"], st["abi"], st["size"], st["region"]) == (MAGIC, ABI, SIZEOF, REGION), st
    assert (st["flags"], st["error"], st["boots"], st["ticks"], st["last"], st["slot"]) == (
        1, 0, 1, 1, 1, SLOT_NATIVE
    ), st
    print("PASS 3: bad ABI/struct_size -> reinitialised cleanly with slot=native")

    # 4. early-boot / warm-resume clear -> wipes 48 B -> next periodic tick cleanly restarts at ticks=1
    s = make(candidate, manifest, preload=pack_state(flags=3, error=2, boots=1, ticks=77, last=77, slot=0, aux0=5, aux1=6))
    s["run_boot_clear"]()
    wiped = bytes(s["uc"].mem_read(s["state_va"], 48))
    assert wiped == b"\0" * 48, "boot clear must wipe the whole 48-byte gate state block"
    s["run_wrapper"]()
    st = s["state"]()
    assert (st["magic"], st["abi"], st["ticks"], st["flags"], st["slot"], st["aux0"], st["aux1"]) == (
        MAGIC, ABI, 1, 1, SLOT_NATIVE, 0, 0
    ), st
    print(f"PASS 4: boot-clear ({s['boot_wrapper_va']:#x} -> orig {s['boot_orig_va']:#x} -> {s['boot_va']:#x}) + clean restart at ticks=1")

    gate_validation_tests(candidate, manifest)
    persist_api_tests(candidate, manifest)

    print("GATE UNICORN OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
