#!/usr/bin/env python3
"""Unicorn tests for the fixed-memory WL v2 Loader path."""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from build_wl2_test import build as build_wl2  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
OPEN_FN, READ_FN, CLOSE_FN = 0x402E2C60, 0x402E2D60, 0x402E2CC0
GATE_VA = 0x0A0340BF28
STATE_VA = 0x0A162D0000
CODE_RW_VA = 0x0A162D1000
CODE_ROX_VA = 0x408D1000
DATA_RW_VA = 0x0A162E1000
PATH_SKIP = r"A:\Z50II\WL2.SKIP"
PATH_PATCH = r"A:\Z50II\WL2.PATCH"
PATH_PAT83 = r"A:\Z50II\WL2.PAT"

MAGIC = 0x5A353032
ST_OK, ST_BAD_ID, ST_BAD_CRC = 1, 6, 7


def main() -> int:
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    from features import REGISTRY
    if "loader_v2" not in REGISTRY:
        print("SKIP: experimental loader_v2 feature is archived/unregistered")
        return 0
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(
            stock=stock, feature_names=["gate", "loader_v2"], label="loader_v2",
            out_dir=Path(td), dry_run=False,
        )
        candidate = zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
    assert manifest["features"] == ["gate", "loader_v2"]
    assert manifest["payload_execution"] is True
    syms = manifest["runtime"]["symbols"]
    syms = {k: int(v, 16) for k, v in syms.items()}
    assert "z502_loader_v2_tick" in syms
    for forbidden in ("z502_alias_map", "z502_ldiag_init", "z502_loader_crc32"):
        assert forbidden not in syms

    base = int(pkg["eg"]["base_va"], 16)
    cave = int(pkg["layout"]["cave_va"], 16)
    # Binary audit: the experimental Loader must not reach the stock heap,
    # page-table builder, TTBR or TLBI helpers.
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    from capstone.arm64_const import ARM64_OP_IMM

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    md.skipdata = True
    forbidden_targets = {0x40D31130, 0x40D31170, 0x40161514, 0x401617B0}
    decoded = 0
    for ins in md.disasm(candidate[cave - base:cave - base + 0x2000], cave):
        if ins.id == 0:
            continue
        decoded += 1
        text = f"{ins.mnemonic} {ins.op_str}"
        assert "tlbi" not in text and "ttbr" not in text, (hex(ins.address), text)
        if ins.mnemonic in ("bl", "b") and ins.operands and ins.operands[0].type == ARM64_OP_IMM:
            assert ins.operands[0].imm not in forbidden_targets, (hex(ins.address), text)
    assert decoded > 1000

    loader_id = int(manifest["loader_v2"]["loader_id"], 0)
    assert loader_id != 0 and loader_id != 0x5A320002
    id_const = int.from_bytes(
        candidate[syms["z502_wl_v2_loader_id_const"] - base:
                  syms["z502_wl_v2_loader_id_const"] - base + 4],
        "little",
    )
    assert id_const == loader_id
    module = build_wl2(ROOT / "tests/data/wl_v2_noop.c", loader_id)
    assert len(module) == 140

    def run(files: dict[str, bytes]):
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.mem_map(cave, 0x10000)
        uc.mem_write(cave, candidate[cave - base:cave - base + 0x10000])
        uc.mem_map(STOP & ~0xFFF, 0x1000)
        uc.mem_map(0x60000000, 0x10000)
        uc.mem_map(GATE_VA & ~0xFFF, 0x1000)
        uc.mem_map(STATE_VA, 0x1000)
        uc.mem_map(CODE_RW_VA, 0x10000)
        uc.mem_map(DATA_RW_VA, 0x10000)
        uc.mem_map(CODE_ROX_VA, 0x10000)
        uc.mem_map(0x402E2000, 0x1000)
        for a in (OPEN_FN, READ_FN, CLOSE_FN):
            uc.mem_write(a, bytes.fromhex("c0035fd6"))
        uc.mem_write(
            GATE_VA,
            struct.pack("<12I", MAGIC, 3, 48, 51, 1, 0, 1, 1, 1, 0, 0, 0),
        )

        fds: dict[int, list] = {}
        opened: list[str] = []
        nxt = [10]

        def cstr(addr: int) -> str:
            out = bytearray()
            for k in range(128):
                b = uc.mem_read(addr + k, 1)[0]
                if b == 0:
                    break
                out.append(b)
            return out.decode("ascii", "replace")

        def hook(u, address, _size, _data):
            x = [u.reg_read(R.UC_ARM64_REG_X0 + i) for i in range(4)]
            if address == OPEN_FN:
                p = cstr(x[0])
                opened.append(p)
                if p in files:
                    fd = nxt[0]
                    nxt[0] += 1
                    fds[fd] = [p, 0]
                    u.reg_write(R.UC_ARM64_REG_X0, fd)
                else:
                    u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
            elif address == READ_FN:
                fd, dst, count, actual = x[0] & 0xFFFFFFFF, x[1], x[2], x[3]
                if fd not in fds:
                    u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
                    return
                path, pos = fds[fd]
                chunk = files[path][pos:pos + count]
                u.mem_write(dst, chunk)
                if CODE_RW_VA <= dst < CODE_RW_VA + 0x10000:
                    u.mem_write(CODE_ROX_VA + (dst - CODE_RW_VA), chunk)
                u.mem_write(actual, struct.pack("<I", len(chunk)))
                fds[fd][1] = pos + len(chunk)
                u.reg_write(R.UC_ARM64_REG_X0, 0)
            elif address == CLOSE_FN:
                fds.pop(x[0] & 0xFFFFFFFF, None)
                u.reg_write(R.UC_ARM64_REG_X0, 0)

        uc.hook_add(UC_HOOK_CODE, hook, begin=0x402E2000, end=0x402E2FFF)

        def tick(n: int = 1) -> None:
            for _ in range(n):
                uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
                uc.reg_write(R.UC_ARM64_REG_X30, STOP)
                uc.emu_start(syms["z502_loader_v2_tick"], STOP, count=20_000_000)
                assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP

        def state() -> dict:
            raw = bytes(uc.mem_read(STATE_VA, 80))
            vals = struct.unpack_from("<16I", raw)
            return {
                "magic": vals[0], "abi": vals[1], "loaded": vals[2], "status": vals[3],
                "loader_id": vals[4], "code_size": vals[5], "data_size": vals[6],
                "bss_size": vals[7], "crc": vals[8], "feature_mask": vals[9],
                "tick_count": vals[10], "in_progress": vals[11], "probes": vals[12],
                "done": vals[13], "init_result": vals[14],
            }

        return uc, tick, state, opened, fds

    uc, tick, state, opened, fds = run({PATH_PATCH: module})
    tick(20)
    s = state()
    assert s["loaded"] == 1 and s["status"] == ST_OK and s["tick_count"] == 1, s
    assert s["code_size"] == 76 and s["crc"] != 0, s
    aux0, aux1 = struct.unpack("<II", bytes(uc.mem_read(GATE_VA + 40, 8)))
    assert aux0 == 0x01010101 and aux1 == 20, (hex(aux0), aux1)
    assert bytes(uc.mem_read(CODE_ROX_VA, 4)) == bytes(uc.mem_read(CODE_RW_VA, 4))
    assert len(opened) == 2 and opened[0] == PATH_SKIP and opened[1] == PATH_PATCH, opened
    assert not fds
    probe_before = s["probes"]
    tick(5)
    s2 = state()
    assert s2["loaded"] == 1 and s2["probes"] == probe_before + 5, s2
    _, aux1 = struct.unpack("<II", bytes(uc.mem_read(GATE_VA + 40, 8)))
    assert aux1 == 25, aux1
    # Simulate a warm resume where Gate ticks restart below the stored epoch.
    old_state_bytes = bytes(uc.mem_read(STATE_VA, 4))
    uc.mem_write(GATE_VA + 7 * 4, struct.pack("<I", 50))
    tick(1)
    uc.mem_write(GATE_VA + 7 * 4, struct.pack("<I", 1))
    tick(20)
    s3 = state()
    assert s3["loaded"] == 1 and s3["probes"] == 20 and s3["tick_count"] == 1, s3
    assert old_state_bytes == struct.pack("<I", 0x5A32564C)
    print("PASS WL v2 S1: fixed RW load -> CRC -> fixed ROX entry -> tick registered/dispatched")

    badcrc = bytearray(module)
    badcrc[-1] ^= 1
    _, tick, state, _, _ = run({PATH_PATCH: bytes(badcrc)})
    tick(20)
    s = state()
    assert s["loaded"] == 0 and s["status"] == ST_BAD_CRC and s["done"] == 1, s
    print("PASS WL v2 S2: bad CRC fail-closed")

    badid = bytearray(module)
    struct.pack_into("<I", badid, 8, 0x12345678)
    _, tick, state, _, _ = run({PATH_PATCH: bytes(badid)})
    tick(20)
    s = state()
    assert s["loaded"] == 0 and s["status"] == ST_BAD_ID and s["done"] == 1, s
    print("PASS WL v2 S3: loader_id mismatch fail-closed")

    _, tick, state, opened, _ = run({PATH_SKIP: b"", PATH_PATCH: module})
    tick(20)
    s = state()
    assert s["loaded"] == 0 and s["status"] == 9 and opened == [PATH_SKIP], (s, opened)
    print("PASS WL v2 S4: WL2.SKIP bypass")

    data_module = build_wl2(ROOT / "tests/data/wl_v2_data.c", loader_id)
    uc, tick, state, _, _ = run({PATH_PATCH: data_module})
    tick(20)
    s = state()
    assert s["loaded"] == 1 and s["data_size"] >= 4 and s["bss_size"] >= 4, s
    assert struct.unpack("<I", bytes(uc.mem_read(DATA_RW_VA, 4)))[0] == 0x11223344
    assert struct.unpack("<I", bytes(uc.mem_read(DATA_RW_VA + s["data_size"], 4)))[0] == 0
    tick(5)
    assert struct.unpack("<I", bytes(uc.mem_read(DATA_RW_VA, 4)))[0] == 0x11223349
    assert struct.unpack("<I", bytes(uc.mem_read(DATA_RW_VA + s["data_size"], 4)))[0] == 5
    print("PASS WL v2 S5: fixed .data initialized, .bss zeroed, module tick writes RW data")

    fail_module = build_wl2(ROOT / "tests/data/wl_v2_fail.c", loader_id)
    _, tick, state, _, _ = run({PATH_PATCH: fail_module})
    tick(20)
    s = state()
    assert s["loaded"] == 0 and s["status"] == 8 and s["tick_count"] == 0, s
    assert s["init_result"] == 7 and s["done"] == 1, s
    print("PASS WL v2 S6: non-zero init result -> registrations cleared + fail-closed")

    print("LOADER V2 OFFLINE TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
