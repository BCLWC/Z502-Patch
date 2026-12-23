#!/usr/bin/env python3
"""ARCHIVED stage-3 prototype tests — not part of the stable suite.

These tests model the alias window by hand and therefore did not catch the
hardware regression. They remain as incident evidence only. The default build
intentionally no longer exposes the stage-3 Loader symbols they require.

Unicorn tests for the stage-3 module load path: alias mapping, module init, tick dispatch, rollback.

Heap functions are replaced by compiled ARM64 stubs (tests/data/heap_stub.c) whose
behaviour is driven by a table in emulated RAM - no code hooks on the heap path.
File I/O stays hooked (that path is proven stable by test_loader.py).
"""
from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from make_wlpatch import MOD_ABI, MOD_HEADER_SIZE, MOD_MAGIC, build_module_image, build_patch  # noqa: E402
from z502patch import builder, linker as zlink, zplugin  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
MAGIC = b"Z502WLP\x00"
LOADER_ID = 0x5A320001
OPEN_FN, READ_FN, CLOSE_FN = 0x402E2C60, 0x402E2D60, 0x402E2CC0
HEAP_ALLOC, HEAP_FREE = 0x40D31130, 0x40D31170
SKIP_PATH = r"A:\Z50II\WL.SKIP"
PATCH_PATH = r"A:\Z50II\WL.PATCH"

OK, ERR_LEN, ERR_CRC = 0, 6, 7
ERR_HEAP, ERR_ALIAS, ERR_MOD_HDR, ERR_MOD_INIT = 9, 10, 11, 12
ST_NONE, ST_OK, ST_SKIPPED, ST_ERROR = 0, 1, 2, 3

GATE_STATE_VA = 0x0A0340BF28
LDIAG_VA = 0x0A0340BF5B
TTBR0_VAR_VA = 0x0A028001A8
L1_VA = 0x0A04D4C000
L1_SLOT = 0x029
ALIAS_BASE = 0x0A40000000
ALIAS_MASK = 0x3FFFF000
HEAP_BASE = 0x0A03300000          # fake heap pool (identity RAM)
BUF_VA = HEAP_BASE + 0x10040      # deliberately not page-aligned
TABLES_VA = HEAP_BASE + 0x20000
API_VA = HEAP_BASE + 0x30400
MOD_STATE_VA = HEAP_BASE + 0x31000  # handed to the module's own heap_alloc
HEAP_TBL_VA = HEAP_BASE + 0x3FF00   # stub table: [0..3] ptrs, [6] alloc idx, [7] free count

PAGE_FLAGS = 0x78D  # AF|SH=3|AP=EL1RO|attr3|valid


def alias_va_of(va: int) -> int:
    return ALIAS_BASE + (va & ALIAS_MASK) + (va & 0xFFF)


def make_mod_patch(img: bytes, entry: int) -> bytes:
    hdr = struct.pack("<QIIIIII", MOD_MAGIC, MOD_ABI, MOD_HEADER_SIZE, entry, 0, 0, 0)
    return build_patch(hdr + img)


def build_heap_stub() -> dict:
    """Compile tests/data/heap_stub.c at the stock heap addresses; return sections."""
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        obj = work / "heap_stub.o"
        clang = zlink._tool("Z502_CLANG", ["/usr/bin/clang", "clang"])
        res = subprocess.run([clang, "--target=aarch64-none-elf", "-c", "-ffreestanding",
                              "-fno-builtin", "-fno-stack-protector", "-O2", "-Wall", "-Wextra", "-Werror",
                              str(ROOT / "tests" / "data" / "heap_stub.c"), "-o", str(obj)],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise SystemExit(f"heap stub compile failed:\n{res.stdout}\n{res.stderr}")
        ld = work / "heap_stub.ld"
        ld.write_text(
            "SECTIONS {\n"
            "  .text.alloc 0x40d31130 : { *(.text.alloc) }\n"
            "  .text.free  0x40d31170 : { *(.text.free) }\n"
            "  /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) *(.ARM.*) }\n"
            "}\n")
        elf = work / "heap_stub.elf"
        lld = zlink._tool("Z502_LLD", [
            str(Path.home() / ".rustup/toolchains/stable-x86_64-apple-darwin/lib/rustlib/x86_64-apple-darwin/bin/rust-lld"),
            "rust-lld", "ld.lld"])
        res = subprocess.run([lld, "-flavor", "gnu", "-e", "0", "-T", str(ld), "-o", str(elf), str(obj)],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise SystemExit(f"heap stub link failed:\n{res.stdout}\n{res.stderr}")
        syms = zlink.parse_symbols(elf.read_bytes())
        assert syms.get("z502t_heap_alloc") == HEAP_ALLOC and syms.get("z502t_heap_free") == HEAP_FREE, syms
        # parse_sections() filters on exact ".text"/".rodata" names; the stub uses
        # ".text.alloc"/".text.free", so collect allocated sections manually.
        secs, _ = zlink._sections(elf.read_bytes())
        shstrndx = struct.unpack_from("<H", elf.read_bytes(), 0x3E)[0]
        table = elf.read_bytes()[secs[shstrndx][4]:secs[shstrndx][4] + secs[shstrndx][5]]
        sections = []
        for s in secs:
            end = table.find(b"\0", s[0])
            nm = table[s[0]:end].decode()
            if nm.startswith(".text") and s[5]:
                sections.append((s[3], elf.read_bytes()[s[4]:s[4] + s[5]]))
        assert sections, "heap stub has no code sections"
        return {"sections": sections, "symbols": syms}


def main() -> int:
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R
    

    pkg = builder.firmware_package()
    sym = builder.firmware_symbols()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="base", out_dir=Path(td), dry_run=False)
        candidate = zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
    assert manifest["features"] == ["gate", "loader"]
    syms = manifest["runtime"]["symbols"]
    base = int(pkg["eg"]["base_va"], 16)
    cave_va = int(pkg["layout"]["cave_va"], 16)

    mod_img, mod_entry = build_module_image(ROOT / "tests" / "data" / "test_module.c")
    fail_img, fail_entry = build_module_image(ROOT / "tests" / "data" / "test_module_fail.c")
    mod_patch = make_mod_patch(mod_img, mod_entry)
    fail_patch = make_mod_patch(fail_img, fail_entry)
    nomod_patch = build_patch(b"\x11" * 128)          # valid WL.PATCH, no module header
    badcrc_patch = bytearray(build_patch(bytes(64)))
    badcrc_patch[44] ^= 0xFF

    stub = build_heap_stub()
    alias_page = 0x0A40000000 + ((BUF_VA & ALIAS_MASK) & ~0xFFF)

    def new_uc():
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.mem_map(cave_va, 0x10000)
        uc.mem_write(cave_va, candidate[cave_va - base:cave_va - base + 0x10000])
        uc.mem_map(STOP & ~0xFFF, 0x1000)
        uc.mem_map(0x60000000, 0x10000)
        uc.mem_map(GATE_STATE_VA & ~0xFFF, 0x1000)     # gate state + diag block
        uc.mem_map(TTBR0_VAR_VA & ~0xFFF, 0x1000)
        uc.mem_map(L1_VA, 0x1000)
        uc.mem_map(HEAP_BASE, 0x40000)                  # fake heap pool
        uc.mem_map(alias_page, 0x3000)                  # alias window (host-side stand-in for the MMU)
        uc.mem_map(0x402E2000, 0x1000)
        uc.mem_map(0x40D31000, 0x1000)
        for a in (OPEN_FN, READ_FN, CLOSE_FN):
            uc.mem_write(a, bytes.fromhex("c0035fd6"))
        for va, data in stub["sections"]:
            uc.mem_write(va, data)
        uc.mem_write(TTBR0_VAR_VA, struct.pack("<Q", L1_VA))
        return uc

    def call(uc, name: str, *args: int) -> int:
        for i, a in enumerate(args):
            uc.reg_write(R.UC_ARM64_REG_X0 + i, a & 0xFFFFFFFFFFFFFFFF)
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_X30, STOP)
        uc.emu_start(int(syms[name], 16), STOP, count=5_000_000)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP
        return uc.reg_read(R.UC_ARM64_REG_X0)

    def init_state(uc) -> None:
        uc.mem_write(GATE_STATE_VA, struct.pack("<12I", 0x5A353032, 3, 48, 51, 0, 0, 1, 0, 0, 0, 0, 0))
        uc.mem_write(LDIAG_VA, b"\0" * 51)
        uc.mem_write(L1_VA, b"\0" * 0x1000)

    def scenario(files: dict[str, bytes], *, heap_ok: bool = True, occupied: bool = False):
        u = new_uc()
        init_state(u)
        if occupied:
            u.mem_write(L1_VA + L1_SLOT * 8, struct.pack("<Q", 0xDEAD0003))
        fds: dict[int, list] = {}
        opened: list[str] = []
        nxt = [10]
        ptrs = [BUF_VA, TABLES_VA, API_VA, MOD_STATE_VA] if heap_ok else [0, 0, 0, 0]
        u.mem_write(HEAP_TBL_VA, struct.pack("<8Q", *ptrs, 0, 0, 0, 0))

        def cstr(addr: int) -> str:
            out = bytearray()
            for k in range(256):
                b = u.mem_read(addr + k, 1)[0]
                if b == 0:
                    break
                out.append(b)
            return out.decode("ascii", "replace")

        def hook(_uc, address: int, _size: int, _data) -> None:
            x = [_uc.reg_read(R.UC_ARM64_REG_X0 + i) for i in range(4)]
            if address == OPEN_FN:
                p = cstr(x[0])
                opened.append(p)
                if p in files:
                    fd = nxt[0]
                    nxt[0] += 1
                    fds[fd] = [p, 0]
                    _uc.reg_write(R.UC_ARM64_REG_X0, fd)
                else:
                    _uc.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
            elif address == READ_FN:
                fd, dst, count, act = x[0] & 0xFFFFFFFF, x[1], x[2], x[3]
                if fd in fds:
                    p, pos = fds[fd]
                    chunk = files[p][pos:pos + count]
                    _uc.mem_write(dst, bytes(chunk))
                    # unicorn has no MMU: keep the read-only alias window in sync.
                    # Only payload reads into the fake heap need mirroring (the 40 B
                    # header lands on the emulated stack and is not aliased).
                    if HEAP_BASE <= dst < HEAP_BASE + 0x40000:
                        _uc.mem_write(alias_va_of(dst), bytes(chunk))
                    _uc.mem_write(act, struct.pack("<I", len(chunk)))
                    fds[fd][1] = pos + len(chunk)
                    _uc.reg_write(R.UC_ARM64_REG_X0, 0)
                else:
                    _uc.mem_write(act, struct.pack("<I", 0))
                    _uc.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
            elif address == CLOSE_FN:
                fds.pop(x[0] & 0xFFFFFFFF, None)
                _uc.reg_write(R.UC_ARM64_REG_X0, 0)

        u.hook_add(UC_HOOK_CODE, hook, begin=0x402E2000, end=0x402E2FFF)

        def pump(n: int) -> None:
            for _ in range(n):
                call(u, "z502_loader_tick")

        def status() -> tuple[int, int, int, int]:
            st = struct.unpack("<12I", bytes(u.mem_read(GATE_STATE_VA, 48)))
            a0, a1 = st[10], st[11]
            return a0 & 0xFF, (a0 >> 8) & 0xFF, (a0 >> 16) & 0xFFFF, a1

        def diag() -> dict:
            raw = bytes(u.mem_read(LDIAG_VA, 48))
            magic, abi, size, flags = struct.unpack_from("<IHHI", raw, 0)
            pva, ava, sva, ticks, result = struct.unpack_from("<QQQII", raw, 16)
            return {"magic": magic, "abi": abi, "size": size, "flags": flags,
                    "payload_va": pva, "api_va": ava, "state_va": sva,
                    "ticks": ticks, "result": result}

        def l1slot() -> int:
            return struct.unpack("<Q", bytes(u.mem_read(L1_VA + L1_SLOT * 8, 8)))[0]

        def heap() -> tuple[int, int]:
            t = struct.unpack("<8Q", bytes(u.mem_read(HEAP_TBL_VA, 64)))
            return int(t[6]), int(t[7])

        return {"uc": u, "pump": pump, "status": status, "diag": diag, "l1slot": l1slot,
                "heap": heap, "opened": opened, "fds": fds}

    # ---------- S1: real module loads, init runs through the alias, ticks dispatch ----------
    s = scenario({PATCH_PATH: mod_patch})
    s["pump"](20)                                   # throttle pass -> probe -> PATCH_OK
    assert s["status"]() == (ST_OK, 0, 0, len(mod_patch) - 40), s["status"]()
    s["pump"](1)                                    # load tick: heap + re-read + alias + init
    d = s["diag"]()
    assert s["status"]()[0] == ST_OK, s["status"]()
    assert d["magic"] == 0x31444C5A and d["abi"] == 1 and d["size"] == 48, d
    assert d["flags"] & 0x1 and d["payload_va"] == BUF_VA and d["api_va"] == API_VA, d
    assert d["state_va"] == MOD_STATE_VA, "module must publish its state pointer"
    assert s["l1slot"]() == TABLES_VA | 3, hex(s["l1slot"]())
    l2 = struct.unpack("<512Q", bytes(s["uc"].mem_read(TABLES_VA, 0x1000)))
    l2idx = (BUF_VA >> 21) & 0x1FF
    l3sel = TABLES_VA + (0x1000 if ((BUF_VA >> 21) & 1) == 0 else 0x2000)
    l3 = struct.unpack("<512Q", bytes(s["uc"].mem_read(l3sel, 0x1000)))
    l3idx = (BUF_VA >> 12) & 0x1FF
    assert l2[l2idx] == l3sel | 3, hex(l2[l2idx])
    assert l3[l3idx] == (BUF_VA & ~0xFFF) | PAGE_FLAGS, hex(l3[l3idx])
    payload = mod_patch[40:]
    alias_bytes = bytes(s["uc"].mem_read(alias_va_of(BUF_VA), len(payload)))
    assert alias_bytes == payload, "alias window must show the loaded module image"
    # registration contract: the dispatch will read tick_count/ticks[]/args[] from
    # the api heap block. (Unicorn in this environment stops emulating a blr into
    # the translated alias page after one instruction across emu_start calls, so
    # live module-tick dispatch is verified on hardware instead: the module
    # counter sits at diag.module_state_va, readable via the PTP probe.)
    api_raw = bytes(s["uc"].mem_read(API_VA, 0xC8))
    tick_count = struct.unpack_from("<I", api_raw, 0x80)[0]
    fn = struct.unpack_from("<Q", api_raw, 0x88)[0]        # ticks[0]
    arg = struct.unpack_from("<Q", api_raw, 0xA8)[0]       # tick_args[0]
    assert tick_count == 1, tick_count
    assert alias_va_of(BUF_VA) <= fn < alias_va_of(BUF_VA) + len(payload), hex(fn)
    assert arg == MOD_STATE_VA, hex(arg)
    assert s["fds"] == {}
    assert s["heap"]() == (4, 0), s["heap"]()
    print("PASS stage3 S1: module loads through RO-exec alias; init ran via api; tick registered")

    # ---------- S2: init() failure -> rollback, everything freed, alias removed ----------
    s = scenario({PATCH_PATH: fail_patch})
    s["pump"](21)
    st = s["status"]()
    assert st[:2] == (ST_ERROR, ERR_MOD_INIT), st
    assert s["diag"]()["result"] == 7, s["diag"]()
    assert s["diag"]()["flags"] & 0x2, "ABANDON must be set"
    assert s["l1slot"]() == 0, hex(s["l1slot"]())
    assert s["heap"]() == (3, 3), s["heap"]()
    s["pump"](40)
    assert len(s["opened"]) == 5, "ABANDON must stop all further I/O after the retry probe"
    assert s["heap"]() == (3, 3), "no further heap activity after ABANDON"
    print("PASS stage3 S2: init()=7 -> ERROR 12, full rollback (alias off, heap freed), abandoned")

    # ---------- S3: heap exhausted -> ERROR 9, nothing allocated ----------
    s = scenario({PATCH_PATH: mod_patch}, heap_ok=False)
    s["pump"](21)
    assert s["status"]()[:2] == (ST_ERROR, ERR_HEAP), s["status"]()
    assert s["l1slot"]() == 0
    assert s["heap"]() == (3, 0), s["heap"]()   # 3 alloc attempts served NULL, no frees
    print("PASS stage3 S3: heap alloc fails -> ERROR 9, no alias, clean")

    # ---------- S4: alias L1 slot occupied -> ERROR 10, rollback ----------
    s = scenario({PATCH_PATH: mod_patch}, occupied=True)
    s["pump"](21)
    assert s["status"]()[:2] == (ST_ERROR, ERR_ALIAS), s["status"]()
    assert s["diag"]()["result"] == 3, s["diag"]()   # Z502_ALIAS_ERR_OCCUPIED
    assert s["heap"]() == (3, 3), s["heap"]()
    assert s["l1slot"]() == 0xDEAD0003, "foreign L1 entry must be left untouched"
    print("PASS stage3 S4: occupied alias slot -> ERROR 10, foreign entry untouched, freed")

    # ---------- S5: valid WL.PATCH without module header -> ERROR 11 ----------
    s = scenario({PATCH_PATH: nomod_patch})
    s["pump"](21)
    assert s["status"]()[:2] == (ST_ERROR, ERR_MOD_HDR), s["status"]()
    assert s["heap"]() == (3, 3), s["heap"]()
    print("PASS stage3 S5: payload without module header -> ERROR 11, fail-closed")

    # ---------- S6: bad payload CRC -> ERROR 7 at the streaming probe, heap untouched ----------
    s = scenario({PATCH_PATH: bytes(badcrc_patch)})
    s["pump"](21)
    assert s["status"]()[:2] == (ST_ERROR, ERR_CRC), s["status"]()
    assert s["heap"]() == (0, 0), s["heap"]()
    print("PASS stage3 S6: bad CRC rejected at the probe; no heap activity")

    # ---------- S7: misaligned tables heap block -> alias aligns inside the block ----------
    s = scenario({PATCH_PATH: mod_patch})
    s["uc"].mem_write(HEAP_TBL_VA, struct.pack("<8Q", BUF_VA, TABLES_VA + 0x120, API_VA, MOD_STATE_VA, 0, 0, 0, 0))
    s["pump"](21)
    assert s["status"]()[:2] == (ST_OK, 0), s["status"]()
    d = s["diag"]()
    assert d["flags"] & 0x1, d
    l2p = (TABLES_VA + 0x120 + 0xFFF) & ~0xFFF
    assert s["l1slot"]() == l2p | 3, hex(s["l1slot"]())
    l2 = struct.unpack("<512Q", bytes(s["uc"].mem_read(l2p, 0x1000)))
    l3sel = l2p + (0x1000 if ((BUF_VA >> 21) & 1) == 0 else 0x2000)
    l3 = struct.unpack("<512Q", bytes(s["uc"].mem_read(l3sel, 0x1000)))
    assert l2[(BUF_VA >> 21) & 0x1FF] == l3sel | 3, hex(l2[(BUF_VA >> 21) & 0x1FF])
    assert l3[(BUF_VA >> 12) & 0x1FF] == (BUF_VA & ~0xFFF) | PAGE_FLAGS, hex(l3[(BUF_VA >> 12) & 0x1FF])
    assert s["diag"]()["api_va"] == API_VA
    print("PASS stage3 S7: misaligned tables block -> tables aligned inside the block, module loads")

    print("STAGE3 LOADER TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
