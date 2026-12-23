#!/usr/bin/env python3
"""Host-side WL v2 header validation and packing for Z50II fixed-memory modules."""
from __future__ import annotations

import struct
import json
import zlib
from dataclasses import dataclass
from pathlib import Path

MAGIC = 0x32303557  # "W502"
ABI_VERSION = 2
HEADER_SIZE = 64

STATE_VA = 0xA162D0000
STATE_SIZE = 0x1000
CODE_VA = 0x408D1000
CODE_MAX = 0x10000
DATA_VA = 0xA162E1000
DATA_MAX = 0xF000
RW_OFFSET = 0x09D5A00000

HEADER = struct.Struct("<6IQ5I12s")
assert HEADER.size == HEADER_SIZE


@dataclass(frozen=True)
class WlV2Header:
    magic: int
    abi_version: int
    loader_id: int
    flags: int
    code_va: int
    entry_va: int
    data_va: int
    code_size: int
    data_size: int
    bss_size: int
    crc32: int
    feature_mask: int
    build_tag: bytes


def loader_id_from_manifest(path: Path) -> int:
    doc = json.loads(path.read_text())
    info = doc.get("loader_v2")
    if not isinstance(info, dict):
        raise ValueError("manifest has no loader_v2 identity block")
    if info.get("abi_version") != 2 or info.get("api_abi_version") != 1:
        raise ValueError("unsupported loader_v2 ABI/API in manifest")
    if info.get("api_struct_size") != 64:
        raise ValueError("unsupported loader_v2 API struct size")
    if info.get("state_va") != hex(STATE_VA) or info.get("code_va") != hex(CODE_VA):
        raise ValueError("manifest loader_v2 address mismatch")
    if info.get("data_va") != hex(DATA_VA):
        raise ValueError("manifest loader_v2 data address mismatch")
    lid = int(str(info.get("loader_id", "0")), 0)
    if lid == 0 or lid > 0xFFFFFFFF:
        raise ValueError("manifest loader_id is not a non-zero uint32")
    return lid


def pack(
    code: bytes,
    data: bytes,
    *,
    entry_va: int,
    loader_id: int,
    bss_size: int = 0,
    flags: int = 0,
    feature_mask: int = 0,
    build_tag: bytes = b"z502-wlv2",
) -> bytes:
    if len(code) == 0 or len(code) > CODE_MAX or len(code) % 4:
        raise ValueError(f"code size must be 1..{CODE_MAX}, 4-byte aligned")
    if len(data) > DATA_MAX or len(data) % 4:
        raise ValueError(f"data size must be <= {DATA_MAX}, 4-byte aligned")
    if len(data) + bss_size > DATA_MAX:
        raise ValueError("data + bss exceeds fixed data region")
    if not (CODE_VA <= entry_va < CODE_VA + len(code)) or entry_va % 4:
        raise ValueError("entry_va outside code or unaligned")
    if loader_id == 0 or loader_id > 0xFFFFFFFF:
        raise ValueError("loader_id must be non-zero uint32")
    tag = bytes(build_tag)[:12].ljust(12, b"\0")
    crc = zlib.crc32(code + data) & 0xFFFFFFFF
    hdr = HEADER.pack(
        MAGIC,
        ABI_VERSION,
        loader_id,
        flags,
        CODE_VA,
        entry_va,
        DATA_VA,
        len(code),
        len(data),
        bss_size,
        crc,
        feature_mask,
        tag,
    )
    return hdr + code + data


def unpack(raw: bytes) -> tuple[WlV2Header, bytes, bytes]:
    if len(raw) < HEADER_SIZE:
        raise ValueError("WL v2 image shorter than header")
    vals = HEADER.unpack_from(raw)
    h = WlV2Header(*vals)
    if h.magic != MAGIC:
        raise ValueError("bad WL v2 magic")
    if h.abi_version != ABI_VERSION:
        raise ValueError("bad WL v2 ABI")
    if h.loader_id == 0:
        raise ValueError("zero loader_id")
    if h.code_va != CODE_VA or h.data_va != DATA_VA:
        raise ValueError("wrong fixed load addresses")
    if h.code_size == 0 or h.code_size > CODE_MAX or h.code_size % 4:
        raise ValueError("bad code_size")
    if h.data_size > DATA_MAX or h.data_size % 4:
        raise ValueError("bad data_size")
    if h.data_size + h.bss_size > DATA_MAX:
        raise ValueError("data+bss exceeds region")
    if not (CODE_VA <= h.entry_va < CODE_VA + h.code_size) or h.entry_va % 4:
        raise ValueError("bad entry_va")
    expected = HEADER_SIZE + h.code_size + h.data_size
    if len(raw) != expected:
        raise ValueError("file length mismatch")
    code = raw[HEADER_SIZE:HEADER_SIZE + h.code_size]
    data = raw[HEADER_SIZE + h.code_size:]
    if zlib.crc32(code + data) & 0xFFFFFFFF != h.crc32:
        raise ValueError("CRC mismatch")
    return h, code, data


def write(path: Path, raw: bytes) -> None:
    unpack(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
