"""Independent build verification: pre-image guards, whitelist of changed bytes, replay equality."""
from __future__ import annotations

from . import zplugin
from .errors import BuildError
from .hooks import decode_branch


def _va_to_off(
    va: int,
    *,
    base_va: int,
    total_len: int,
    data_offset: int | None,
    data_va: int | None,
    data_bytes: int | None,
) -> int:
    text_limit = data_offset if data_offset is not None else total_len
    if base_va <= va < base_va + text_limit:
        return va - base_va
    if (
        data_va is not None
        and data_offset is not None
        and data_bytes is not None
        and data_va <= va < data_va + data_bytes
    ):
        return va - data_va + data_offset
    raise BuildError(f"allowed VA {va:#x} outside image")


def verify_build(*, stock: bytes, candidate: bytes, base_va: int,
                 zplugin_bytes: bytes | None,
                 allowed_ranges: list[tuple[int, int]], hook_records: list[dict],
                 data_offset: int | None = None, data_va: int | None = None,
                 data_bytes: int | None = None) -> dict:
    """Run independent checks; raise BuildError on the first violation; return a report."""
    if len(stock) != len(candidate):
        raise BuildError("candidate length differs from stock")
    checks: list[str] = []

    # 1. changed bytes must be inside declared ranges (.text/.rodata or .data)
    allowed = bytearray(len(stock))
    for va, length in allowed_ranges:
        if length <= 0:
            raise BuildError(f"invalid allowed range {va:#x}+{length:#x}")
        start = _va_to_off(va, base_va=base_va, total_len=len(stock),
                           data_offset=data_offset, data_va=data_va, data_bytes=data_bytes)
        end = _va_to_off(va + length - 1, base_va=base_va, total_len=len(stock),
                         data_offset=data_offset, data_va=data_va, data_bytes=data_bytes)
        if end != start + length - 1:
            raise BuildError(f"allowed range {va:#x}+{length:#x} crosses segment boundary")
        for off in range(start, start + length):
            allowed[off] = 1
    bad = [i for i, (a, b) in enumerate(zip(stock, candidate)) if a != b and not allowed[i]]
    if bad:
        raise BuildError(f"{len(bad)} changed byte(s) outside allowed ranges, first at offset {bad[0]:#x}")
    checks.append("changed-bytes-in-whitelist")

    # 2. hook sites decode to wrapper VA
    for rec in hook_records:
        site = int(rec["site"], 16)
        wrapper = int(rec["wrapper_va"], 16)
        word = int.from_bytes(candidate[site - base_va:site - base_va + 4], "little")
        dec = decode_branch(word, site)
        if dec is None or dec[0] != wrapper or not dec[1]:
            raise BuildError(f"hook at {site:#x} does not branch to wrapper {wrapper:#x}")
    checks.append("hook-branches")

    # 3. zplugin replay equals candidate
    if zplugin_bytes is not None:
        replayed = zplugin.replay(zplugin_bytes, stock)
        if replayed != candidate:
            raise BuildError("zplugin replay differs from candidate EG")
        checks.append("zplugin-replay-equals-candidate")

    changed = sum(1 for a, b in zip(stock, candidate) if a != b)
    return {"ok": True, "checks": checks, "changed_bytes": changed}
