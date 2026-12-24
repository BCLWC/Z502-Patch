#!/usr/bin/env python3
"""Clean-room PC companion tool to create/inspect Z50II VIP_GAL.BIN (Z5VG v1, 2,048 B).

SPDX-License-Identifier: AGPL-3.0-or-later

Allows optional desktop enrollment of up to 8 VIPs (3 photos/angles per VIP) using the
user's own FACEMDL_A1A[_V2].BIN (and optional LAND5MDL[_V2].BIN). Note that Z50II v1.9.0+
also supports one-click on-camera enrollment with zero PC needed!
"""
from __future__ import annotations

import argparse
import math
import struct
import zlib
from pathlib import Path

GAL_MAGIC = 0x4756355A  # "Z5VG"
GAL_VERSION = 1
MAX_PERSONS = 8
MAX_SAMPLES = 3
EMB_DIM = 64
PERSON_SIZE = 252
GAL_SIZE = 2048


def _qrdmulh_s32(a: int, b: int) -> int:
    if a == -0x80000000 and b == -0x80000000:
        return 0x7FFFFFFF
    ab = a * b
    nudge = (1 << 30) if ab >= 0 else (1 - (1 << 30))
    return (ab + nudge) >> 31


def _rshl_s32(x: int, sh: int) -> int:
    if sh >= 0:
        return x << sh
    r = -sh
    return (x + (1 << (r - 1))) >> r


def _requant(acc: int, bias: int, mult: int, sh: int, relu: bool, clamp8: bool = True) -> int:
    v = _rshl_s32(_qrdmulh_s32(acc + bias, mult), sh)
    if not clamp8:
        return v
    lo = 0 if relu else -127
    return lo if v < lo else (127 if v > 127 else v)


def _unpack_a1a(buf: bytes):
    assert len(buf) == 106592 and buf[:4] == b"Z8FA"
    assert (zlib.crc32(buf[32:]) & 0xFFFFFFFF) == struct.unpack_from("<I", buf, 8)[0]
    w_specs = [
        16 * 9 * 4, 9 * 16, 32 * 16, 9 * 32, 32 * 32, 9 * 32, 64 * 32,
        96 * 64, 9 * 96, 64 * 96, 9 * 64, 128 * 64, 144 * 128, 9 * 144,
        128 * 144, 9 * 128, 128 * 128, 16 * 128, 64 * 128,
    ]
    q_counts = [16, 16, 32, 32, 32, 32, 64, 96, 96, 64, 64, 128, 144, 144, 128, 128, 128, 128, 64]
    off = 32
    ws = []
    for cnt in w_specs:
        ws.append(struct.unpack_from(f"<{cnt}b", buf, off))
        off += cnt
    qps = []
    for c in q_counts:
        arr = struct.unpack_from(f"<{c * 2}i", buf, off)
        qps.append([(arr[2 * i], arr[2 * i + 1]) for i in range(c)])
        off += c * 8
    shs = []
    for c in q_counts:
        shs.append(struct.unpack_from(f"<{c}b", buf, off))
        off += c
    return struct.unpack_from("<I", buf, 8)[0], ws, qps, shs


def _run_a1a(ws, qps, shs, in64: list[int]) -> list[int]:
    def conv_s2(inp, H, W, Cin, Cout, w, qp, sh):
        oH, oW = H // 2, W // 2
        out = [0] * (oH * oW * Cout)
        for oy in range(oH):
            for ox in range(oW):
                bo = (oy * oW + ox) * Cout
                for oc in range(Cout):
                    acc = 0
                    w_oc = oc * 9 * Cin
                    for ky in range(3):
                        iy = oy * 2 + ky - 1
                        if 0 <= iy < H:
                            for kx in range(3):
                                ix = ox * 2 + kx - 1
                                if 0 <= ix < W:
                                    bi = (iy * W + ix) * Cin
                                    bw = w_oc + (ky * 3 + kx) * Cin
                                    acc += inp[bi] * w[bw] + inp[bi + 1] * w[bw + 1] + inp[bi + 2] * w[bw + 2]
                    b, m = qp[oc]
                    out[bo + oc] = _requant(acc, b, m, sh[oc], True)
        return out, oH, oW

    def dw3(inp, H, W, C, st, w, qp, sh):
        oH, oW = H // st, W // st
        out = [0] * (oH * oW * C)
        for oy in range(oH):
            for ox in range(oW):
                bo = (oy * oW + ox) * C
                for c in range(C):
                    acc = 0
                    for ky in range(3):
                        iy = oy * st + ky - 1
                        if 0 <= iy < H:
                            for kx in range(3):
                                ix = ox * st + kx - 1
                                if 0 <= ix < W:
                                    acc += inp[(iy * W + ix) * C + c] * w[(ky * 3 + kx) * C + c]
                    b, m = qp[c]
                    out[bo + c] = _requant(acc, b, m, sh[c], True)
        return out, oH, oW

    def pw1(inp, N, Cin, Cout, w, qp, sh, relu, res=None):
        out = [0] * (N * Cout)
        for p in range(N):
            bi, bo = p * Cin, p * Cout
            for oc in range(Cout):
                acc = 0
                bw = oc * Cin
                for ic in range(Cin):
                    acc += inp[bi + ic] * w[bw + ic]
                b, m = qp[oc]
                v = _requant(acc, b, m, sh[oc], relu)
                if res is not None:
                    v = max(-127, min(127, v + res[bo + oc]))
                out[bo + oc] = v
        return out

    x, h, w = conv_s2(in64, 64, 64, 4, 16, ws[0], qps[0], shs[0])
    x, h, w = dw3(x, h, w, 16, 2, ws[1], qps[1], shs[1])
    r1 = pw1(x, 256, 16, 32, ws[2], qps[2], shs[2], True)
    x, h, w = dw3(r1, h, w, 32, 1, ws[3], qps[3], shs[3])
    x = pw1(x, 256, 32, 32, ws[4], qps[4], shs[4], False, r1)
    x, h, w = dw3(x, h, w, 32, 2, ws[5], qps[5], shs[5])
    r2 = pw1(x, 64, 32, 64, ws[6], qps[6], shs[6], True)
    x = pw1(r2, 64, 64, 96, ws[7], qps[7], shs[7], True)
    x, h, w = dw3(x, h, w, 96, 1, ws[8], qps[8], shs[8])
    x = pw1(x, 64, 96, 64, ws[9], qps[9], shs[9], False, r2)
    x, h, w = dw3(x, h, w, 64, 2, ws[10], qps[10], shs[10])
    r3a = pw1(x, 16, 64, 128, ws[11], qps[11], shs[11], True)
    x = pw1(r3a, 16, 128, 144, ws[12], qps[12], shs[12], True)
    x, h, w = dw3(x, h, w, 144, 1, ws[13], qps[13], shs[13])
    r3b = pw1(x, 16, 144, 128, ws[14], qps[14], shs[14], False, r3a)
    x, h, w = dw3(r3b, h, w, 128, 1, ws[15], qps[15], shs[15])
    x = pw1(x, 16, 128, 128, ws[16], qps[16], shs[16], False, r3b)
    gdc = [0] * 128
    for c in range(128):
        acc = sum(x[p * 128 + c] * ws[17][p * 128 + c] for p in range(16))
        b, m = qps[17][c]
        gdc[c] = _requant(acc, b, m, shs[17][c], False)
    raw = [0] * 64
    for oc in range(64):
        acc = sum(gdc[ic] * ws[18][oc * 128 + ic] for ic in range(128))
        b, m = qps[18][oc]
        raw[oc] = _requant(acc, b, m, shs[18][oc], False, clamp8=False)
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [max(-127, min(127, int(round(v * 127.0 / norm)))) for v in raw]


def _seal(buf: bytearray) -> bytes:
    cnt = sum(1 for s in range(MAX_PERSONS) if buf[32 + s * PERSON_SIZE] and buf[32 + s * PERSON_SIZE + 2])
    struct.pack_into("<I", buf, 12, cnt)
    crc = zlib.crc32(buf[32:]) & 0xFFFFFFFF
    struct.pack_into("<I", buf, 8, crc)
    return bytes(buf)


def inspect_gallery(path: Path) -> None:
    raw = path.read_bytes()
    assert len(raw) == GAL_SIZE
    magic, ver, crc, cnt, fp = struct.unpack_from("<5I", raw, 0)
    ok = (zlib.crc32(raw[32:]) & 0xFFFFFFFF) == crc
    print(f"File: {path} ({len(raw)} B) magic={raw[:4]!r} v{ver} crc_ok={ok} count={cnt} model_fp={fp:#x}")
    for s in range(MAX_PERSONS):
        off = 32 + s * PERSON_SIZE
        valid, en, ns, nxt = struct.unpack_from("<4B", raw, off)
        label = raw[off + 196 : off + 212].split(b"\x00", 1)[0].decode("ascii", errors="replace")
        if valid:
            print(f"  VIP {s + 1}: label={label!r} enabled={en} samples={ns} next={nxt}")


def enroll_photo(gal_path: Path, model_path: Path, slot: int, img_path: Path, label: str) -> None:
    from PIL import Image

    fp, ws, qps, shs = _unpack_a1a(model_path.read_bytes())
    if gal_path.is_file() and gal_path.stat().st_size == GAL_SIZE:
        buf = bytearray(gal_path.read_bytes())
    else:
        buf = bytearray(GAL_SIZE)
        struct.pack_into("<5I", buf, 0, GAL_MAGIC, GAL_VERSION, 0, 0, fp)

    img = Image.open(img_path).convert("RGB")
    w, h = img.size
    side = min(w, h)
    img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2)).resize((64, 64))
    in64 = []
    for r, g, b in img.getdata():
        in64.extend((r - 128, g - 128, b - 128, 0))

    emb = _run_a1a(ws, qps, shs, in64)
    off = 32 + (slot - 1) * PERSON_SIZE
    valid, en, ns, nxt = struct.unpack_from("<4B", buf, off)
    idx = nxt if nxt < MAX_SAMPLES else 0
    struct.pack_into("<64b", buf, off + 4 + idx * EMB_DIM, *emb)
    ns = min(MAX_SAMPLES, ns + 1)
    nxt = (idx + 1) % MAX_SAMPLES
    struct.pack_into("<4B", buf, off, 1, 1, ns, nxt)
    lbl = label.encode("ascii", errors="ignore")[:15]
    buf[off + 196 : off + 212] = lbl + b"\x00" * (16 - len(lbl))
    struct.pack_into("<I", buf, 16, fp)
    gal_path.parent.mkdir(parents=True, exist_ok=True)
    gal_path.write_bytes(_seal(buf))
    print(f"Enrolled {img_path.name} -> VIP {slot} ({label!r}, sample {ns}/{MAX_SAMPLES}) in {gal_path}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Z50II VIP_GAL.BIN companion enrollment tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_in = sub.add_parser("inspect", help="Inspect an existing VIP_GAL.BIN")
    p_in.add_argument("gallery", type=Path)
    p_en = sub.add_parser("enroll", help="Enroll a square/cropped portrait photo into VIP 1..8")
    p_en.add_argument("--gallery", type=Path, required=True)
    p_en.add_argument("--model", type=Path, required=True, help="Path to FACEMDL_A1A[_V2].BIN")
    p_en.add_argument("--slot", type=int, choices=range(1, 9), required=True)
    p_en.add_argument("--photo", type=Path, required=True)
    p_en.add_argument("--label", default="")
    args = ap.parse_args()
    if args.cmd == "inspect":
        inspect_gallery(args.gallery)
    else:
        enroll_photo(args.gallery, args.model, args.slot, args.photo, args.label or f"VIP{args.slot}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
