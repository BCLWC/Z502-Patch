#!/usr/bin/env python3
"""Unicorn tests for the stage-2 minimal Loader: header/CRC core + SD probe tick."""
from __future__ import annotations

import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from z502patch import builder, zplugin  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
BUF = 0x60001000
MAGIC = b"Z502WLP\x00"
LOADER_ID = 0x5A320001
ABI = 1
HDR = 40
MAX_PAYLOAD = 1024 * 1024
OPEN_FN, READ_FN, CLOSE_FN = 0x402E2C60, 0x402E2D60, 0x402E2CC0
HEAP_ALLOC, HEAP_FREE = 0x40D31130, 0x40D31170
TTBR0_VAR_VA = 0x0A028001A8
FAKE_L1_VA = 0x0A04D4C000
SKIP_PATH = r"A:\Z50II\WL.SKIP"
PATCH_PATH = r"A:\Z50II\WL.PATCH"

OK, ERR_MAGIC, ERR_FORMAT, ERR_ABI, ERR_ID, ERR_HDR_SIZE, ERR_LEN, ERR_CRC, ERR_TOO_BIG = range(9)
ST_NONE, ST_OK, ST_SKIPPED, ST_ERROR = 0, 1, 2, 3


def make_patch(payload: bytes, *, magic: bytes = MAGIC, fmt: int = 1, abi: int = ABI,
               lid: int = LOADER_ID, hsize: int = HDR, plen: int | None = None,
               crc: int | None = None, total: int | None = None, flags: int = 0) -> bytes:
    plen = len(payload) if plen is None else plen
    crc = (zlib.crc32(payload) & 0xFFFFFFFF) if crc is None else crc
    total = hsize + plen if total is None else total
    hdr = magic + struct.pack("<8I", fmt, abi, lid, hsize, plen, crc, total, flags)
    assert len(hdr) == HDR
    return hdr + payload


def main() -> int:
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    pkg = builder.firmware_package()
    sym = builder.firmware_symbols()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="loader", out_dir=Path(td), dry_run=False)
        candidate = zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
    assert manifest["features"] == ["gate", "loader"] and manifest["verification"]["ok"]
    assert manifest["tick_fns"] == ["z502_gate_tick", "z502_loader_tick"], manifest["tick_fns"]
    syms = manifest["runtime"]["symbols"]
    for fn in ("z502_loader_crc32", "z502_loader_check_header", "z502_loader_validate",
               "z502_loader_record", "z502_loader_tick"):
        assert fn in syms, fn
    base = int(pkg["eg"]["base_va"], 16)
    cave_va = int(pkg["layout"]["cave_va"], 16)
    state_va = sym.FW_DATA.GATE_STATE_VA

    def new_uc():
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.mem_map(cave_va, 0x10000)
        uc.mem_write(cave_va, candidate[cave_va - base:cave_va - base + 0x10000])
        uc.mem_map(STOP & ~0xFFF, 0x1000)
        uc.mem_map(0x60000000, 0x10000)
        uc.mem_map(state_va & ~0xFFF, 0x1000)
        uc.mem_map(0x402E2000, 0x1000)
        uc.mem_map(0x40D31000, 0x1000)
        uc.mem_map(TTBR0_VAR_VA & ~0xFFF, 0x1000)
        uc.mem_map(FAKE_L1_VA, 0x1000)
        uc.mem_write(TTBR0_VAR_VA, struct.pack("<Q", FAKE_L1_VA))
        for a in (OPEN_FN, READ_FN, CLOSE_FN):
            uc.mem_write(a, bytes.fromhex("c0035fd6"))   # plain RET; the hook sets X0
        for a in (HEAP_ALLOC, HEAP_FREE):
            uc.mem_write(a, bytes.fromhex("e0031faac0035fd6"))  # mov x0,xzr ; ret -> NULL
        return uc

    def call(uc, name: str, *args: int) -> int:
        for i, a in enumerate(args):
            uc.reg_write(R.UC_ARM64_REG_X0 + i, a & 0xFFFFFFFFFFFFFFFF)
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_X30, STOP)
        uc.emu_start(int(syms[name], 16), STOP, count=2_000_000)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP
        return uc.reg_read(R.UC_ARM64_REG_X0)

    # ---------- pure validation core ----------
    uc = new_uc()
    uc.mem_write(BUF, b"123456789")
    assert call(uc, "z502_loader_crc32", BUF, 9) == 0xCBF43926

    payload = b"Z502 stage2 validation-only payload " * 3
    good = make_patch(payload)
    uc.mem_write(BUF, good)
    assert call(uc, "z502_loader_check_header", BUF) == OK
    assert call(uc, "z502_loader_validate", BUF, len(good)) == OK
    assert call(uc, "z502_loader_validate", BUF, len(good) + 1) == ERR_LEN
    assert call(uc, "z502_loader_validate", BUF, len(good) - 1) == ERR_LEN
    assert call(uc, "z502_loader_validate", BUF, 8) == ERR_LEN
    neg = [
        ("magic", make_patch(payload, magic=b"BADMAGIC"), ERR_MAGIC),
        ("format", make_patch(payload, fmt=2), ERR_FORMAT),
        ("abi", make_patch(payload, abi=2), ERR_ABI),
        ("loader_id", make_patch(payload, lid=LOADER_ID + 1), ERR_ID),
        ("header_size", make_patch(payload, hsize=44), ERR_HDR_SIZE),
        ("total_len", make_patch(payload, total=HDR + len(payload) + 4), ERR_LEN),
        ("too_big", make_patch(payload, plen=MAX_PAYLOAD + 1, total=HDR + MAX_PAYLOAD + 1), ERR_TOO_BIG),
    ]
    for name, blob, want in neg:
        uc.mem_write(BUF, blob)
        assert call(uc, "z502_loader_check_header", BUF) == want, name
        assert call(uc, "z502_loader_validate", BUF, len(blob)) == want, name
    bad = bytearray(good)
    bad[HDR + 5] ^= 0x5A
    uc.mem_write(BUF, bytes(bad))
    assert call(uc, "z502_loader_check_header", BUF) == OK
    assert call(uc, "z502_loader_validate", BUF, len(bad)) == ERR_CRC
    print("PASS loader core: crc32 vector, valid accept, fail-closed matrix")

    # ---------- status record layout ----------
    def init_state(uc) -> None:
        uc.mem_write(state_va, struct.pack("<12I", 0x5A353032, 3, 48, 51, 0, 0, 1, 0, 0, 0, 0, 0))

    init_state(uc)
    call(uc, "z502_loader_record", ST_OK, 0, len(payload))
    st = struct.unpack("<12I", bytes(uc.mem_read(state_va, 48)))
    assert st[10] == ST_OK and st[11] == len(payload), (hex(st[10]), st[11])
    call(uc, "z502_loader_record", ST_ERROR, ERR_CRC, 0)
    st = struct.unpack("<12I", bytes(uc.mem_read(state_va, 48)))
    assert st[10] == (ST_ERROR | (ERR_CRC << 8)) and st[11] == 0, hex(st[10])
    print("PASS loader status record layout (state|err<<8|retry<<16 ; payload_len)")

    # ---------- SD probe tick emulation ----------
    def scenario(files: dict[str, bytes]):
        u = new_uc()
        init_state(u)
        fds: dict[int, list] = {}
        opened: list[str] = []
        nxt = [10]

        def cstr(addr: int) -> str:
            out = bytearray()
            for k in range(256):
                b = u.mem_read(addr + k, 1)[0]
                if b == 0:
                    break
                out.append(b)
            return out.decode("ascii", "replace")

        def hook(_uc, address: int, _size: int, _data) -> None:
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
                    u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)  # s32 -1 (w0)
            elif address == READ_FN:
                fd, dst, count, act = x[0] & 0xFFFFFFFF, x[1], x[2], x[3]
                if fd in fds:
                    p, pos = fds[fd]
                    chunk = files[p][pos:pos + count]
                    u.mem_write(dst, bytes(chunk))
                    u.mem_write(act, struct.pack("<I", len(chunk)))
                    fds[fd][1] = pos + len(chunk)
                    u.reg_write(R.UC_ARM64_REG_X0, 0)
                else:
                    u.mem_write(act, struct.pack("<I", 0))
                    u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
            elif address == CLOSE_FN:
                fds.pop(x[0] & 0xFFFFFFFF, None)
                u.reg_write(R.UC_ARM64_REG_X0, 0)

        u.hook_add(UC_HOOK_CODE, hook, begin=0x402E2000, end=0x402E2FFF)

        def pump(n: int) -> None:
            for _ in range(n):
                call(u, "z502_loader_tick")

        def status() -> tuple[int, int, int, int]:
            st = struct.unpack("<12I", bytes(u.mem_read(state_va, 48)))
            a0, a1 = st[10], st[11]
            return a0 & 0xFF, (a0 >> 8) & 0xFF, (a0 >> 16) & 0xFFFF, a1

        return {"pump": pump, "status": status, "opened": opened, "fds": fds}

    # A. valid patch: throttled probe -> PATCH_OK. The stable stage-2 Loader is
    #    validation-only, so PATCH_OK is terminal and never enters module loading.
    s = scenario({PATCH_PATH: good})
    s["pump"](19)
    assert s["status"]() == (ST_NONE, 0, 19, 0), s["status"]()
    assert s["opened"] == [], s["opened"]
    s["pump"](1)
    assert s["status"]() == (ST_OK, 0, 0, len(payload)), s["status"]()
    assert s["opened"] == [SKIP_PATH, PATCH_PATH], s["opened"]
    assert s["fds"] == {}, "fd leak after successful probe"
    s["pump"](30)
    assert s["status"]() == (ST_OK, 0, 0, len(payload)), s["status"]()
    assert len(s["opened"]) == 2, s["opened"]   # no further I/O after PATCH_OK
    assert s["fds"] == {}
    print("PASS tick A: valid WL.PATCH -> PATCH_OK; terminal validation-only path, no execution, fd closed")

    # B. WL.SKIP present -> SKIPPED, patch never opened
    s = scenario({SKIP_PATH: b"1", PATCH_PATH: good})
    s["pump"](20)
    assert s["status"]() == (ST_SKIPPED, 0, 0, 0), s["status"]()
    assert s["opened"] == [SKIP_PATH], s["opened"]
    print("PASS tick B: WL.SKIP -> SKIPPED, pass-through, WL.PATCH not opened")

    # C. no files -> NONE (normal), retries every 20 ticks, never an error
    s = scenario({})
    s["pump"](20)
    assert s["status"]() == (ST_NONE, 0, 0, 0) and s["opened"] == [SKIP_PATH, PATCH_PATH]
    s["pump"](20)
    assert s["status"]() == (ST_NONE, 0, 0, 0) and len(s["opened"]) == 4
    print("PASS tick C: missing patch -> NONE, repoll every ~1 s, no error")

    # D. corrupted payload -> ERROR / CRC
    bad_crc = bytearray(good)
    bad_crc[HDR + 3] ^= 0xFF
    s = scenario({PATCH_PATH: bytes(bad_crc)})
    s["pump"](20)
    assert s["status"]() == (ST_ERROR, ERR_CRC, 0, 0), s["status"]()
    assert s["fds"] == {}
    print("PASS tick D: bad payload CRC -> ERROR 7")

    # E. wrong loader_id / wrong ABI / bad magic at file level
    for blob, err in ((make_patch(payload, lid=LOADER_ID + 1), ERR_ID),
                      (make_patch(payload, abi=2), ERR_ABI),
                      (make_patch(payload, magic=b"BADMAGIC"), ERR_MAGIC)):
        s = scenario({PATCH_PATH: blob})
        s["pump"](20)
        assert s["status"]() == (ST_ERROR, err, 0, 0), (err, s["status"]())
    print("PASS tick E: wrong loader_id / ABI / magic -> ERROR 4/3/1")

    # F. truncated payload & trailing bytes -> ERROR / LEN
    for blob in (good[:HDR + 10], good + b"\x00"):
        s = scenario({PATCH_PATH: blob})
        s["pump"](20)
        assert s["status"]() == (ST_ERROR, ERR_LEN, 0, 0), s["status"]()
    print("PASS tick F: truncated / trailing bytes -> ERROR 6")

    # G. after an error: throttled retry (~20 ticks), fd not leaked
    s = scenario({PATCH_PATH: bytes(bad_crc)})
    s["pump"](20)
    assert s["status"]()[:2] == (ST_ERROR, ERR_CRC) and len(s["opened"]) == 2
    s["pump"](19)
    assert len(s["opened"]) == 2, "must throttle after failure"
    s["pump"](1)
    assert len(s["opened"]) == 4 and s["status"]()[:2] == (ST_ERROR, ERR_CRC)
    print("PASS tick G: failure retried every ~1 s, throttled in between")

    print("LOADER TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
