"""SAPLUGIN v6 (.zplugin) builder + replay, self-contained host implementation.

Wire format: 256-byte header + N * 32-byte records + contiguous literal bytes.
"""
from __future__ import annotations

import hashlib
import struct
import zlib

MAGIC = b"ZPLUGIN\x00"
VERSION = 6
HEADER = struct.Struct("<8s4H4I32s32s4Q32s32s32s32s")
RECORD = struct.Struct("<IIQQII")


def _runs(stock: bytes, patched: bytes, coalesce_gap: int = 64) -> list[tuple[int, int]]:
    if len(stock) != len(patched):
        raise ValueError("stock and patched EG differ in length")
    runs: list[tuple[int, int]] = []
    i, n = 0, len(stock)
    while i < n:
        if stock[i] == patched[i]:
            i += 1
            continue
        start = i
        while i < n and stock[i] != patched[i]:
            i += 1
        if runs and start - (runs[-1][0] + runs[-1][1]) <= coalesce_gap:
            runs[-1] = (runs[-1][0], i - runs[-1][0])
        else:
            runs.append((start, i - start))
    return runs


def build(stock: bytes, patched: bytes, *, vendor: str = "Nikon", model: str = "Z50II",
          firmware: int = 0x00010003, region: int = 1, coalesce_gap: int = 64) -> tuple[bytes, dict]:
    """Diff patched against stock and emit a verified SAPLUGIN v6 package."""
    runs = _runs(stock, patched, coalesce_gap)
    if not runs:
        raise ValueError("no differences between stock and patched EG")
    table_off = HEADER.size
    data_off = table_off + len(runs) * RECORD.size
    records = bytearray()
    literals = bytearray()
    cursor = data_off
    for off, length in runs:
        orig = memoryview(stock)[off:off + length]
        new = memoryview(patched)[off:off + length]
        records += RECORD.pack(region, length, off, cursor,
                               zlib.crc32(orig) & 0xFFFFFFFF, zlib.crc32(new) & 0xFFFFFFFF)
        literals += new
        cursor += length
    body = bytes(records) + bytes(literals)
    header = HEADER.pack(
        MAGIC, VERSION, HEADER.size, RECORD.size, 0,
        len(runs), region, firmware, 0,
        vendor.encode("ascii").ljust(32, b"\0"), model.encode("ascii").ljust(32, b"\0"),
        len(stock), table_off, data_off, cursor,
        bytes(32), hashlib.sha256(stock).digest(), hashlib.sha256(patched).digest(),
        hashlib.sha256(body).digest(),
    )
    blob = header + body
    if replay(blob, stock) != patched:
        raise RuntimeError("zplugin replay self-check failed")
    info = {
        "records": len(runs),
        "literal_bytes": len(literals),
        "changed_bytes": sum(length for _, length in runs),
        "coalesce_gap": coalesce_gap,
        "affected_units_64k": sorted({off // 0x10000 for off, _ in runs}),
        "zplugin_bytes": len(blob),
        "zplugin_sha256": hashlib.sha256(blob).hexdigest(),
        "result_sha256": hashlib.sha256(patched).hexdigest(),
    }
    return blob, info


def replay(plugin: bytes, stock: bytes) -> bytes:
    """Reconstruct the patched EG from a v6 package and stock, verifying every CRC."""
    fields = HEADER.unpack_from(plugin, 0)
    (magic, version, hdr_size, rec_size, _r0, count, region, _fw, _r1,
     _vendor, _model, eg_len, table_off, data_off, data_end, _r2,
     _orig_sha, _res_sha, _body_sha) = fields
    if magic != MAGIC or version != VERSION or hdr_size != HEADER.size or rec_size != RECORD.size:
        raise ValueError("not a SAPLUGIN v6 package")
    if region != 1 or eg_len != len(stock):
        raise ValueError("package region or EG size mismatch")
    out = bytearray(stock)
    for idx in range(count):
        r_region, length, off, ptr, orig_crc, new_crc = RECORD.unpack_from(
            plugin, table_off + idx * RECORD.size)
        if r_region != 1 or ptr < data_off or ptr + length > data_end:
            raise ValueError("bad record")
        lit = memoryview(plugin)[ptr:ptr + length]
        if zlib.crc32(lit) & 0xFFFFFFFF != new_crc:
            raise ValueError("literal CRC mismatch")
        if zlib.crc32(memoryview(stock)[off:off + length]) & 0xFFFFFFFF != orig_crc:
            raise ValueError("stock pre-image CRC mismatch")
        out[off:off + length] = lit
    return bytes(out)
