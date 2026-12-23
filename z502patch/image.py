"""In-memory patched firmware image with pre-image guards and edit journal."""
from __future__ import annotations

import hashlib

from .errors import BuildError


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Image:
    """Byte-addressable view over the stock EG image (.text/.rodata + .data VA <-> file offset)."""

    def __init__(
        self,
        original: bytes,
        base_va: int,
        *,
        data_offset: int | None = None,
        data_va: int | None = None,
        data_bytes: int | None = None,
    ):
        self.original = bytes(original)
        self.base_va = base_va
        self.data_offset = data_offset
        self.data_va = data_va
        self.data_bytes = data_bytes
        self.buf = bytearray(original)
        self.edits: list[tuple[int, int, str]] = []

    def offset(self, va: int) -> int:
        text_limit = self.data_offset if self.data_offset is not None else len(self.buf)
        if self.base_va <= va < self.base_va + text_limit:
            return va - self.base_va
        if (
            self.data_va is not None
            and self.data_offset is not None
            and self.data_bytes is not None
            and self.data_va <= va < self.data_va + self.data_bytes
        ):
            return va - self.data_va + self.data_offset
        raise BuildError(f"VA {va:#x} outside image ({self.base_va:#x}..{self.base_va + text_limit:#x})")

    def _extent(self, va: int, length: int) -> int:
        if length <= 0:
            raise BuildError(f"invalid length {length} at {va:#x}")
        off = self.offset(va)
        end_off = self.offset(va + length - 1)
        if end_off != off + length - 1:
            raise BuildError(f"extent {va:#x}+{length:#x} crosses segment boundary")
        return off

    def read(self, va: int, length: int) -> bytes:
        off = self._extent(va, length)
        return bytes(self.buf[off:off + length])

    def u16(self, va: int) -> int:
        return int.from_bytes(self.read(va, 2), "little")

    def u32(self, va: int) -> int:
        return int.from_bytes(self.read(va, 4), "little")

    def u64(self, va: int) -> int:
        return int.from_bytes(self.read(va, 8), "little")

    def put(self, va: int, data: bytes, why: str, expected: bytes | None = None) -> None:
        """Write bytes; optionally require the current bytes (pre-image) to match `expected`."""
        off = self._extent(va, len(data))
        cur = bytes(self.buf[off:off + len(data)])
        if expected is not None and cur != expected:
            raise BuildError(
                f"pre-image mismatch at {va:#x} ({why}): got {cur[:16].hex()} expected {expected[:16].hex()}"
            )
        self.buf[off:off + len(data)] = data
        self.edits.append((va, len(data), why))

    def finalize(self) -> bytes:
        return bytes(self.buf)

    def changed_offsets(self) -> list[int]:
        return [i for i, (a, b) in enumerate(zip(self.original, self.buf)) if a != b]
