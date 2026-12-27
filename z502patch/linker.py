"""Compile freestanding C sources and link them at a fixed payload VA; parse ELF symbols/sections."""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .errors import BuildError


@dataclass
class LinkedImage:
    sections: list[tuple[int, bytes]]
    symbols: dict[str, int]
    payload_bytes: int


def _tool(env: str, candidates: list[str | None]) -> str:
    for name in (os.environ.get(env), *candidates):
        if name and (Path(name).is_file() or shutil.which(name)):
            return name
    raise BuildError(f"tool not found ({env}); set ${env}")


def _run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise BuildError("command failed: %s\n%s\n%s" % (" ".join(cmd), res.stdout, res.stderr))


def _sections(d: bytes):
    shoff = struct.unpack_from("<Q", d, 0x28)[0]
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, 0x3A)
    secs = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shentsize) for i in range(shnum)]
    return secs, shstrndx


def parse_symbols(d: bytes) -> dict[str, int]:
    secs, _ = _sections(d)
    out: dict[str, int] = {}
    for s in secs:
        if s[1] != 2:  # SHT_SYMTAB
            continue
        strtab = secs[s[6]]
        names = d[strtab[4]:strtab[4] + strtab[5]]
        entsize = s[9] or 24
        for o in range(s[4], s[4] + s[5], entsize):
            nm, _info, _other, _shndx, value, _size = struct.unpack_from("<IBBHQQ", d, o)
            end = names.find(b"\0", nm)
            name = names[nm:end].decode()
            if name and value:
                out[name] = value
    return out


def parse_sections(d: bytes, wanted: tuple[str, ...] = (".text", ".rodata", ".data", ".got")) -> list[tuple[int, bytes]]:
    secs, shstrndx = _sections(d)
    names_sec = secs[shstrndx]
    table = d[names_sec[4]:names_sec[4] + names_sec[5]]
    out: list[tuple[int, bytes]] = []
    for s in secs:
        name_end = table.find(b"\0", s[0])
        name = table[s[0]:name_end].decode()
        if name in wanted and s[5]:
            out.append((s[3], d[s[4]:s[4] + s[5]]))
    return out


def compile_and_link(
    sources: list[Path],
    include_dirs: list[Path],
    out_dir: Path,
    payload_va: int,
    external_symbols: dict[str, int] | None = None,
) -> LinkedImage:
    clang = _tool("Z502_CLANG", ["/usr/bin/clang", shutil.which("clang")])
    lld = _tool("Z502_LLD", [
        os.environ.get("Z502_RUST_LLD"),
        str(Path.home() / ".rustup/toolchains/stable-x86_64-apple-darwin/lib/rustlib/x86_64-apple-darwin/bin/rust-lld"),
        shutil.which("rust-lld"), shutil.which("ld.lld"),
    ])
    out_dir.mkdir(parents=True, exist_ok=True)
    objs: list[Path] = []
    for idx, src in enumerate(sources):
        obj = out_dir / f"src{idx:02d}_{src.stem}.o"
        if src.suffix == ".S":
            cmd = [
                clang, "--target=aarch64-none-elf", "-c", "-x", "assembler-with-cpp",
                "-ffreestanding", "-fno-pic", "-ffixed-x18",
            ]
        else:
            cmd = [
                clang, "--target=aarch64-none-elf", "-c",
                "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-fno-pic",
                "-ffixed-x18",
                "-fno-asynchronous-unwind-tables", "-fno-unwind-tables",
                "-mgeneral-regs-only", "-mno-outline-atomics", "-O2", "-Wall", "-Wextra", "-Werror",
            ]
        for inc in include_dirs:
            cmd.append(f"-I{inc}")
        cmd += [str(src), "-o", str(obj)]
        _run(cmd)
        objs.append(obj)
    ld = out_dir / "payload.ld"
    provides = ""
    if external_symbols:
        provides = "".join(
            f"PROVIDE({name} = {hex(addr)});\n"
            for name, addr in sorted(external_symbols.items())
        )
    ld.write_text(
        provides
        + f"SECTIONS {{\n  . = {hex(payload_va)};\n  .text : {{ *(.text*) }}\n"
        "  .rodata : { *(.rodata*) }\n  .data : { *(.data*) }\n"
        "  /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) *(.ARM.*) }\n}\n"
    )
    elf_path = out_dir / "payload.elf"
    _run([lld, "-flavor", "gnu", "-e", "0", "-T", str(ld), "-o", str(elf_path), *[str(o) for o in objs]])
    raw = elf_path.read_bytes()
    sections = parse_sections(raw)
    if not sections:
        raise BuildError("linked payload has no allocated sections")
    end = max(va + len(data) for va, data in sections)
    symbols = {
        k: v for k, v in parse_symbols(raw).items()
        if not k.startswith("$") and payload_va <= v < end
    }
    return LinkedImage(sections=sections, symbols=symbols, payload_bytes=end - payload_va)
