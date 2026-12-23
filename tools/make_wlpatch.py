#!/usr/bin/env python3
"""Generate WL.PATCH v1 test files (valid, deliberately broken, or a compiled stage-3 module).

`--mode module` compiles a position-independent test module (tests/data/test_module.c)
and wraps it in the stage-3 module header + WL.PATCH v1 envelope. The module image
is linked at base 0x20 (right after the 32-byte module header); entry_rva points at
z502_module_init. Any .data/.bss/.got in the module image is rejected (modules run
from read-only alias pages and must not carry writable statics).
"""
from __future__ import annotations

import argparse
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from z502patch import linker as zlink  # noqa: E402

MAGIC = b"Z502WLP\x00"
FORMAT_VERSION = 1
LOADER_ABI = 1
LOADER_ID = 0x5A320001
HEADER_SIZE = 40
MOD_MAGIC = 0x00444D3230355A  # "Z502MD\0"
MOD_ABI = 1
MOD_HEADER_SIZE = 32


def build_patch(payload: bytes, *, fmt: int = FORMAT_VERSION, abi: int = LOADER_ABI,
                lid: int = LOADER_ID, hsize: int = HEADER_SIZE, crc: int | None = None,
                total: int | None = None, trailing: bytes = b"", truncate: int | None = None) -> bytes:
    plen = len(payload)
    crc = (zlib.crc32(payload) & 0xFFFFFFFF) if crc is None else crc
    total = (HEADER_SIZE + plen) if total is None else total
    hdr = MAGIC + struct.pack("<8I", fmt, abi, lid, hsize, plen, crc, total, 0)
    blob = hdr + payload + trailing
    if truncate is not None:
        blob = blob[:truncate]
    return blob


def build_module_image(src: Path, entry_symbol: str = "z502_module_init") -> tuple[bytes, int]:
    """Compile a PIC module and return (image_bytes_from_0x20, entry_rva)."""
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        obj = work / "module.o"
        clang = zlink._tool("Z502_CLANG", ["/usr/bin/clang", "clang"])
        cmd = [clang, "--target=aarch64-none-elf", "-c", "-ffreestanding", "-fno-builtin",
               "-fno-stack-protector", "-mgeneral-regs-only", "-mno-outline-atomics",
               "-fPIC", "-fno-plt", "-O2", "-Wall", "-Wextra", "-Werror",
               f"-I{ROOT / 'runtime'}", f"-I{ROOT / 'firmware' / 'z50ii_c103'}",
               str(src), "-o", str(obj)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise SystemExit(f"module compile failed:\n{res.stdout}\n{res.stderr}")
        ld = work / "module.ld"
        ld.write_text(
            "SECTIONS {\n  . = 0x20;\n  .text : { *(.text*) }\n  .rodata : { *(.rodata*) }\n"
            "  /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) *(.ARM.*) }\n}\n")
        elf = work / "module.elf"
        lld = zlink._tool("Z502_LLD", [
            str(Path.home() / ".rustup/toolchains/stable-x86_64-apple-darwin/lib/rustlib/x86_64-apple-darwin/bin/rust-lld"),
            "rust-lld", "ld.lld"])
        res = subprocess.run([lld, "-flavor", "gnu", "-e", "0", "-T", str(ld), "-o", str(elf), str(obj)],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise SystemExit(f"module link failed:\n{res.stdout}\n{res.stderr}")
        raw = elf.read_bytes()
        secs, _ = zlink._sections(raw)
        shstrndx = struct.unpack_from("<H", raw, 0x3E)[0]
        table = raw[secs[shstrndx][4]:secs[shstrndx][4] + secs[shstrndx][5]]
        named: list[tuple[str, int, bytes]] = []
        for s in secs:
            end = table.find(b"\0", s[0])
            nm = table[s[0]:end].decode()
            if nm and s[5]:
                named.append((nm, s[3], raw[s[4]:s[4] + s[5]]))
        for nm, _va, data in named:
            if nm in (".data", ".bss", ".got", ".data.rel.ro") and data:
                raise SystemExit(f"module has writable section {nm!r}; PIC modules must be RO-only")
        alloc = [(va, data) for nm, va, data in named if nm in (".text", ".rodata") and data]
        if not alloc:
            raise SystemExit("module image has no code")
        base = min(va for va, _ in alloc)
        end_va = max(va + len(d) for va, d in alloc)
        if base != MOD_HEADER_SIZE:
            raise SystemExit(f"module code starts at {base:#x}, expected {MOD_HEADER_SIZE:#x}")
        img = bytearray(end_va - MOD_HEADER_SIZE)
        for va, data in alloc:
            img[va - MOD_HEADER_SIZE:va - MOD_HEADER_SIZE + len(data)] = data
        syms = zlink.parse_symbols(raw)
        if entry_symbol not in syms:
            raise SystemExit(f"module entry symbol {entry_symbol!r} not found")
        return bytes(img), syms[entry_symbol]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, help="output file path")
    ap.add_argument("--payload-len", type=int, default=256)
    ap.add_argument("--mode", default="valid",
                    choices=["valid", "bad-crc", "bad-id", "bad-abi", "bad-magic", "truncated", "trailing", "module"])
    ap.add_argument("--module-src", default=str(ROOT / "tests" / "data" / "test_module.c"))
    a = ap.parse_args()
    if a.mode == "module":
        img, entry = build_module_image(Path(a.module_src))
        mod_hdr = struct.pack("<QIIIIII", MOD_MAGIC, MOD_ABI, MOD_HEADER_SIZE,
                              entry, 0, 0, 0)  # flags + 3 reserved u32
        assert len(mod_hdr) == MOD_HEADER_SIZE
        payload = mod_hdr + img
        blob = build_patch(payload)
    else:
        payload = bytes((i * 37 + 11) & 0xFF for i in range(a.payload_len))
        kw: dict = {}
        if a.mode == "bad-crc":
            kw["crc"] = (zlib.crc32(payload) ^ 0xDEADBEEF) & 0xFFFFFFFF
        elif a.mode == "bad-id":
            kw["lid"] = LOADER_ID + 1
        elif a.mode == "bad-abi":
            kw["abi"] = LOADER_ABI + 1
        elif a.mode == "bad-magic":
            pass
        elif a.mode == "truncated":
            kw["truncate"] = HEADER_SIZE + max(0, a.payload_len // 2)
        elif a.mode == "trailing":
            kw["trailing"] = b"\x00\x01\x02\x03"
        blob = build_patch(payload, **kw)
        if a.mode == "bad-magic":
            blob = b"BADMAGIC" + blob[8:]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    import hashlib
    print(f"{a.mode:9s} {len(blob):6d} B  sha256={hashlib.sha256(blob).hexdigest()[:16]}…  -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
