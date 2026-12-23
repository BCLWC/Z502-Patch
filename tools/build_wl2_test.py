#!/usr/bin/env python3
"""Build the minimal fixed-address WL v2 no-op tick module."""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import wl_v2  # noqa: E402
from z502patch import linker as zlink  # noqa: E402

def build(src: Path, loader_id: int) -> bytes:
    if loader_id == 0 or loader_id > 0xFFFFFFFF:
        raise ValueError("loader_id must be non-zero uint32")
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        obj = work / "module.o"
        clang = zlink._tool("Z502_CLANG", ["/usr/bin/clang", "clang"])
        res = subprocess.run(
            [
                clang,
                "--target=aarch64-none-elf",
                "-c",
                "-ffreestanding",
                "-fno-builtin",
                "-fno-stack-protector",
                "-fno-pic",
                "-fno-plt",
                "-mcmodel=large",
                "-mgeneral-regs-only",
                "-mno-outline-atomics",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{ROOT / 'runtime'}",
                str(src),
                "-o",
                str(obj),
            ],
            capture_output=True,
            text=True,
        )
        if res.returncode:
            raise SystemExit(f"compile failed:\n{res.stdout}\n{res.stderr}")
        ld = work / "module.ld"
        ld.write_text(
            "SECTIONS {\n"
            f"  . = {wl_v2.CODE_VA:#x};\n"
            "  .text : { *(.text*) }\n"
            "  .rodata : { *(.rodata*) }\n"
            f"  . = {wl_v2.DATA_VA:#x};\n"
            "  .data : { *(.data*) }\n"
            "  .bss : { __wl2_bss_start = .; *(.bss*) *(COMMON) __wl2_bss_end = .; }\n"
            "  /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) *(.ARM.*) }\n"
            "}\n"
        )
        elf = work / "module.elf"
        lld = zlink._tool(
            "Z502_LLD",
            [
                str(
                    Path.home()
                    / ".rustup/toolchains/stable-x86_64-apple-darwin/lib/rustlib/x86_64-apple-darwin/bin/rust-lld"
                ),
                "rust-lld",
                "ld.lld",
            ],
        )
        res = subprocess.run(
            [lld, "-flavor", "gnu", "-e", "z502_wl_v2_entry", "-T", str(ld), "-o", str(elf), str(obj)],
            capture_output=True,
            text=True,
        )
        if res.returncode:
            raise SystemExit(f"link failed:\n{res.stdout}\n{res.stderr}")
        raw = elf.read_bytes()
        syms = zlink.parse_symbols(raw)
        entry = syms["z502_wl_v2_entry"]
        bss_size = syms.get("__wl2_bss_end", 0) - syms.get("__wl2_bss_start", 0)
        secs = zlink.parse_sections(raw, (".text", ".rodata", ".data"))
        code_end = wl_v2.CODE_VA
        data = bytearray()
        for va, payload in secs:
            if wl_v2.CODE_VA <= va < wl_v2.CODE_VA + wl_v2.CODE_MAX:
                code_end = max(code_end, va + len(payload))
            elif wl_v2.DATA_VA <= va < wl_v2.DATA_VA + wl_v2.DATA_MAX:
                data.extend(payload)
        code_len = code_end - wl_v2.CODE_VA
        code = bytearray(code_len)
        for va, payload in secs:
            if wl_v2.CODE_VA <= va < wl_v2.CODE_VA + wl_v2.CODE_MAX:
                off = va - wl_v2.CODE_VA
                code[off:off + len(payload)] = payload
        return wl_v2.pack(
            bytes(code),
            bytes(data),
            entry_va=entry,
            loader_id=loader_id,
            bss_size=bss_size,
            build_tag=b"wl2-noop",
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=ROOT / "tests/data/wl_v2_noop.c")
    ap.add_argument("--out", type=Path, default=ROOT / "build/test_patches/WL2.PATCH")
    ap.add_argument(
        "--loader-manifest",
        type=Path,
        default=ROOT / "build/loader_v2/manifest.json",
    )
    args = ap.parse_args()
    loader_id = wl_v2.loader_id_from_manifest(args.loader_manifest)
    raw = build(args.src, loader_id)
    h, _, _ = wl_v2.unpack(raw)
    wl_v2.write(args.out, raw)
    print(
        f"WL2 {len(raw)} B code={h.code_size} data={h.data_size} entry={h.entry_va:#x} "
        f"loader_id={h.loader_id:#x} sha256={hashlib.sha256(raw).hexdigest()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
