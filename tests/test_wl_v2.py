#!/usr/bin/env python3
"""Offline contract tests for fixed-memory WL v2 modules."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import wl_v2  # noqa: E402


def main() -> int:
    code = bytes(range(4, 68))
    data = bytes(range(16))
    raw = wl_v2.pack(
        code,
        data,
        entry_va=wl_v2.CODE_VA + 8,
        loader_id=0x12345678,
        bss_size=0x100,
        build_tag=b"test",
    )
    h, got_code, got_data = wl_v2.unpack(raw)
    assert got_code == code and got_data == data
    assert h.code_va == wl_v2.CODE_VA
    assert h.data_va == wl_v2.DATA_VA
    assert h.bss_size == 0x100

    for mutate in (
        lambda b: b"BAD!" + b[4:],
        lambda b: b[:8] + bytes(4) + b[12:],
        lambda b: b[:-1] + bytes([b[-1] ^ 1]),
    ):
        try:
            wl_v2.unpack(mutate(raw))
        except ValueError:
            pass
        else:
            raise AssertionError("negative WL v2 case accepted")

    for kwargs in (
        dict(entry_va=wl_v2.CODE_VA + len(code)),
        dict(entry_va=wl_v2.CODE_VA + 2),
        dict(entry_va=wl_v2.CODE_VA, loader_id=0),
        dict(entry_va=wl_v2.CODE_VA, bss_size=wl_v2.DATA_MAX + 1),
    ):
        args = dict(entry_va=wl_v2.CODE_VA, loader_id=1)
        args.update(kwargs)
        try:
            wl_v2.pack(code, data, **args)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid WL v2 pack accepted: {kwargs}")

    print("PASS WL v2: fixed addresses, header size, bounds, CRC negatives")
    print("WL V2 OFFLINE TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
