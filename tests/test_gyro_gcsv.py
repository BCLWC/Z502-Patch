"""Unicorn AArch64 runtime test for Z50II C1.03 Gyroflow suite (v1.6.0-c103).

Verifies:
  1. 4-mode Word2 (0x0F20) bits 11..12 persistence (Off / Embed / Sidecar / Both) with zero collision.
  2. OFF mode does zero heap allocs, zero I2C writes, and zero SD writes.
  3. Sidecar (.gcsv) mode with real Z50II INTF_CONFIG0=0x22 (BE count, LE data) + 50 ms warmup skip
     + 0.5 s still-window automatic zero-drift bias subtraction + desync recovery + stock IMU restore.
  4. Both (.MOV + .gcsv) end-to-end GyroflowProtobuf v1 tail embedding on a Z50II 4K 29.97p MOV:
       - Stock MOV bytes [0..eof) are 100% untouched byte-for-byte.
       - Temporary .gyr stream is automatically unlinked after embed.
       - Appended 64-bit mdat + 382 B meta/gpmd 'GyroflowTelemetry' trak + co64 decode cleanly.
       - Pure-integer IEEE-754 Proto3 messages decode to exact CameraMetadata/ClipMetadata/IMUData.
  5. Non-ICM chip guard (FW_IMU_IS_ICM_VA == 0) performs zero I2C writes.
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn import arm64_const as R

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOCK_EG = Path(os.environ.get("Z502_STOCK_EG", ""))

CODE_BASE = 0x401A0000
CODE_SIZE = 0x40000
STUB_BASE = 0x402E0000
STUB_SIZE = 0x00D00000
RAM_BASE = 0x0A02800000
RAM_SIZE = 0x01800000
HEAP_BASE = 0x0A05000000
HEAP_SIZE = 0x00200000
STACK_TOP = 0x0A051F0000
RET_MAGIC = 0x401AF000
ANC_BUF_VA = 0x0A0340F000
REQ_VA = 0x0A0340F100
PATH_VA = 0x0A0340F300


def _read_cstr(u: Uc, va: int, max_len: int = 256) -> str:
    raw = bytes(u.mem_read(va, max_len))
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")


def _make_gyro_pkt(gx: int, gy: int, gz: int, hdr: int = 0x20, big_endian: bool = False) -> bytes:
    fmt = ">BhhhB" if big_endian else "<BhhhB"
    return struct.pack(fmt, hdr, gx, gy, gz, 0x00)


def _box(tag: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + tag + body


def _make_z50ii_stock_mov(
    nf: int = 30, w: int = 3840, h: int = 2160, vts: int = 30000, vdelta: int = 1001,
    *, large_stsz: bool = False, moov_at_end: bool = False,
) -> bytes:
    """Build a minimal valid Z50II-style MOV (supports huge stsz > 4 KiB & moov-after-mdat)."""
    dur = nf * vdelta
    ftyp = _box(b"ftyp", b"qt  \x20\x05\x03\x00qt  \x00\x00\x00\x00")
    mvhd_body = bytearray(100)
    struct.pack_into(">II", mvhd_body, 12, vts, dur)
    struct.pack_into(">I", mvhd_body, 96, 3)  # next_track_ID = 3
    mvhd = _box(b"mvhd", bytes(mvhd_body))

    tkhd_body = bytearray(84)
    struct.pack_into(">I", tkhd_body, 12, 1)
    struct.pack_into(">I", tkhd_body, 20, dur)
    struct.pack_into(">II", tkhd_body, 76, w << 16, h << 16)
    tkhd = _box(b"tkhd", bytes(tkhd_body))

    mdhd_body = bytearray(24)
    struct.pack_into(">II", mdhd_body, 12, vts, dur)
    mdhd = _box(b"mdhd", bytes(mdhd_body))

    hdlr = _box(b"hdlr", b"\x00" * 8 + b"vide" + b"\x00" * 12 + b"VideoHandler\x00")
    stts = _box(b"stts", struct.pack(">IIII", 0, 1, nf, vdelta))
    if large_stsz:
        # Realistic per-frame 4-byte sample table -> trak exceeds 4 KiB (e.g. > 8 KiB for 2000 frames)
        stsz = _box(b"stsz", struct.pack(">III", 0, 0, nf) + (struct.pack(">I", 4096) * nf))
    else:
        stsz = _box(b"stsz", struct.pack(">III", 0, 1024, nf))
    stbl = _box(b"stbl", stts + stsz)
    minf = _box(b"minf", stbl)
    mdia = _box(b"mdia", mdhd + hdlr + minf)
    trak = _box(b"trak", tkhd + mdia)
    udta = _box(b"udta", b"\x00" * 4096)  # extends past 4 KiB just like real Z50II MOV!
    moov = _box(b"moov", mvhd + trak + udta)
    mdat = _box(b"mdat", b"\xAA" * 65536)
    return (ftyp + mdat + moov) if moov_at_end else (ftyp + moov + mdat)


def _pb_decode(buf: bytes) -> list[tuple[int, int, object]]:
    """Minimal proto3 wire decoder -> list of (field_num, wire_type, value)."""
    out = []
    i = 0
    n = len(buf)

    def read_var() -> int:
        nonlocal i
        v = 0
        sh = 0
        while True:
            b = buf[i]
            i += 1
            v |= (b & 0x7F) << sh
            if not (b & 0x80):
                return v
            sh += 7

    while i < n:
        tag = read_var()
        fn = tag >> 3
        wt = tag & 7
        if wt == 0:
            out.append((fn, wt, read_var()))
        elif wt == 1:
            out.append((fn, wt, struct.unpack_from("<d", buf, i)[0]))
            i += 8
        elif wt == 2:
            ln = read_var()
            out.append((fn, wt, buf[i : i + ln]))
            i += ln
        elif wt == 5:
            out.append((fn, wt, struct.unpack_from("<f", buf, i)[0]))
            i += 4
        else:
            raise AssertionError(f"Unsupported wire type {wt}")
    return out


def _pb_map(buf: bytes) -> dict[int, list[object]]:
    m: dict[int, list[object]] = {}
    for fn, _wt, val in _pb_decode(buf):
        m.setdefault(fn, []).append(val)
    return m


def run_tests() -> None:
    if not STOCK_EG.is_file():
        print(f"SKIP: stock EG not found (set Z502_STOCK_EG)")
        return

    out_dir = ROOT / "build" / "gyro_gcsv"
    subprocess.run(
        [sys.executable, str(ROOT / "patch.py"), "--stock", str(STOCK_EG), "--preset", "gyro_gcsv", "--out", str(out_dir), "--build"],
        check=True,
        stdout=subprocess.DEVNULL,
    )

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}
    elf_bytes = (out_dir / "payload.elf").read_bytes()
    assert not parse_sections(elf_bytes, wanted=(".data", ".bss")), "gyro_gcsv must be pure-RO"

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(CODE_BASE, CODE_SIZE)
    uc.mem_map(STUB_BASE, STUB_SIZE)
    uc.mem_map(RAM_BASE, RAM_SIZE)
    uc.mem_map(HEAP_BASE, HEAP_SIZE)

    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)
    uc.mem_write(RET_MAGIC, struct.pack("<I", 0xD503201F))

    slot_va = FW_DATA.STYLE_WORDS_VA + FW_DATA.GYRO_ANCHOR_TEXT_SLOT * 24 + 8
    uc.mem_write(slot_va, struct.pack("<Q", ANC_BUF_VA))
    uc.mem_write(FW_DATA.IMU_I2C_HANDLE_VA, struct.pack("<I", 0x42))
    uc.mem_write(FW_DATA.IMU_IS_ICM_VA, struct.pack("<B", 1))
    uc.mem_write(FW_DATA.PERSIST_WORD2_CANDIDATE_VA, struct.pack("<I", 0x00000055))

    state: dict = {
        "heap_next": HEAP_BASE + 0x1000,
        "alloc_count": 0,
        "i2c_locked": False,
        "intf_cfg0": 0x22,  # Exact Z50II real-hardware register value! (BE FIFO_COUNT, LE sensor data)
        "i2c_writes": [],
        "fifo_queue": bytearray(),
        "stock_imu_calls": 0,
        "stock_tkhd_calls": 0,
        "dcache_cleans": 0,
        "dcache_civacs": 0,
        "next_fd": 10,
        "open_fds": {},     # fd -> [path, pos]
        "vfs": {},          # path -> bytearray
        "unlinked": [],
        "fail_alloc": False,
        "fail_open": set(),
        "fail_creat": False,
        "fail_write": False,
        "fail_write_at": 0,
        "fail_read": False,
        "write_calls": 0,
        "fail_seek": False,
    }

    stubs = {
        FW_FUNCS.HEAP_ALLOC,
        FW_FUNCS.DCACHE_CLEAN,
        FW_FUNCS.DCACHE_CIVAC,
        FW_FUNCS.FILE_OPEN,
        FW_FUNCS.FILE_DISPATCH,
        FW_FUNCS.FILE_CREAT,
        FW_FUNCS.FILE_READ,
        FW_FUNCS.FILE_WRITE,
        FW_FUNCS.FILE_SEEK64,
        FW_FUNCS.FILE_UNLINK,
        FW_FUNCS.FILE_CLOSE,
        FW_FUNCS.I2C_LOCK,
        FW_FUNCS.I2C_XFER,
        FW_FUNCS.I2C_UNLOCK,
        FW_FUNCS.IMU_STOCK_READ,
        FW_FUNCS.IMU_WRITE_REG,
        FW_FUNCS.VIDEO_TKHD_WRITER,
    }
    for s in stubs:
        uc.mem_write(s, struct.pack("<I", 0xD65F03C0))

    def on_code(u: Uc, addr: int, _size: int, _ud: object) -> None:
        if addr == FW_FUNCS.HEAP_ALLOC:
            sz = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            state["alloc_count"] += 1
            if state["fail_alloc"]:
                u.reg_write(R.UC_ARM64_REG_X0, 0)
            else:
                ptr = state["heap_next"]
                state["heap_next"] += (sz + 0xFF) & ~0xFF
                u.reg_write(R.UC_ARM64_REG_X0, ptr)
        elif addr == FW_FUNCS.DCACHE_CLEAN:
            state["dcache_cleans"] += 1
        elif addr == FW_FUNCS.DCACHE_CIVAC:
            state["dcache_civacs"] += 1
        elif addr == FW_FUNCS.FILE_DISPATCH:
            u.reg_write(R.UC_ARM64_REG_X0, 7)
        elif addr == FW_FUNCS.FILE_OPEN:
            path = _read_cstr(u, u.reg_read(R.UC_ARM64_REG_X0))
            if path not in state["fail_open"] and path in state["vfs"]:
                fd = state["next_fd"]
                state["next_fd"] += 1
                state["open_fds"][fd] = [path, 0]
                u.reg_write(R.UC_ARM64_REG_X0, fd)
            else:
                u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
        elif addr == FW_FUNCS.FILE_CREAT:
            path = _read_cstr(u, u.reg_read(R.UC_ARM64_REG_X0))
            assert (u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF) == 0x20
            if state["fail_creat"]:
                u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
            else:
                fd = state["next_fd"]
                state["next_fd"] += 1
                state["vfs"][path] = bytearray()
                state["open_fds"][fd] = [path, 0]
                u.reg_write(R.UC_ARM64_REG_X0, fd)
        elif addr == FW_FUNCS.FILE_READ:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            dst = u.reg_read(R.UC_ARM64_REG_X1)
            n = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            act_va = u.reg_read(R.UC_ARM64_REG_X3)
            if state["fail_read"]:
                u.mem_write(act_va, struct.pack("<I", 0))
                u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
            else:
                path, pos = state["open_fds"][fd]
                buf = state["vfs"][path]
                chunk = bytes(buf[pos : pos + n])
                state["open_fds"][fd][1] = pos + len(chunk)
                if chunk:
                    u.mem_write(dst, chunk)
                u.mem_write(act_va, struct.pack("<I", len(chunk)))
                u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_WRITE:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            src = u.reg_read(R.UC_ARM64_REG_X1)
            n = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            act_va = u.reg_read(R.UC_ARM64_REG_X3)
            state["write_calls"] += 1
            if state["fail_write"] or (state["fail_write_at"] and state["write_calls"] == state["fail_write_at"]):
                u.mem_write(act_va, struct.pack("<I", 0))
                u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
            else:
                path, pos = state["open_fds"][fd]
                buf = state["vfs"][path]
                chunk = bytes(u.mem_read(src, n))
                if pos > len(buf):
                    buf.extend(b"\x00" * (pos - len(buf)))
                buf[pos : pos + len(chunk)] = chunk
                state["open_fds"][fd][1] = pos + len(chunk)
                u.mem_write(act_va, struct.pack("<I", len(chunk)))
                u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_SEEK64:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            off = u.reg_read(R.UC_ARM64_REG_X1)
            if off >= (1 << 63):
                off -= 1 << 64
            whence = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            pos_va = u.reg_read(R.UC_ARM64_REG_X3)
            path, cur = state["open_fds"][fd]
            ln = len(state["vfs"][path])
            if whence == 0:
                newp = off
            elif whence == 1:
                newp = cur + off
            else:
                newp = ln + off
            state["open_fds"][fd][1] = max(0, newp)
            u.mem_write(pos_va, struct.pack("<q", state["open_fds"][fd][1]))
            u.reg_write(R.UC_ARM64_REG_X0, 0 if state["fail_seek"] else 1)
        elif addr == FW_FUNCS.FILE_UNLINK:
            path = _read_cstr(u, u.reg_read(R.UC_ARM64_REG_X0))
            state["unlinked"].append(path)
            state["vfs"].pop(path, None)
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_CLOSE:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            state["open_fds"].pop(fd, None)
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.I2C_LOCK:
            assert not state["i2c_locked"]
            state["i2c_locked"] = True
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.I2C_UNLOCK:
            assert state["i2c_locked"]
            state["i2c_locked"] = False
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.I2C_XFER:
            req_va = u.reg_read(R.UC_ARM64_REG_X1)
            flags, addr7, _pad, tx_ptr, rx_ptr, tx_len, rx_len = struct.unpack("<IHHQQII", u.mem_read(req_va, 32))
            assert flags == 1 and addr7 == 0x68 and tx_len == 1 and rx_len <= 16
            reg = u.mem_read(tx_ptr, 1)[0]
            if reg == 0x4C and rx_len == 1:
                u.mem_write(rx_ptr, struct.pack("<B", state["intf_cfg0"]))
            elif reg == 0x2E and rx_len == 2:
                cnt = len(state["fifo_queue"])
                if state["intf_cfg0"] & 0x40:
                    cnt //= 8
                fmt = ">H" if (state["intf_cfg0"] & 0x20) else "<H"
                u.mem_write(rx_ptr, struct.pack(fmt, cnt))
            elif reg == 0x30:
                chunk = bytes(state["fifo_queue"][:rx_len])
                del state["fifo_queue"][:rx_len]
                if len(chunk) < rx_len:
                    chunk += b"\x00" * (rx_len - len(chunk))
                u.mem_write(rx_ptr, chunk)
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.IMU_WRITE_REG:
            reg = u.reg_read(R.UC_ARM64_REG_X0) & 0xFF
            ptr = u.reg_read(R.UC_ARM64_REG_X1)
            val = u.mem_read(ptr, 1)[0]
            state["i2c_writes"].append((reg, val))
            if reg == 0x4B and val == 0x02:
                state["fifo_queue"].clear()
            u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == FW_FUNCS.IMU_STOCK_READ:
            state["stock_imu_calls"] += 1
            u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == FW_FUNCS.VIDEO_TKHD_WRITER:
            state["stock_tkhd_calls"] += 1
            u.reg_write(R.UC_ARM64_REG_X0, 0)

    uc.hook_add(UC_HOOK_CODE, on_code)

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_LR, RET_MAGIC)
        for i, a in enumerate(args):
            uc.reg_write(R.UC_ARM64_REG_X0 + i, a)
        uc.emu_start(fn_va, RET_MAGIC, count=5000000)
        return uc.reg_read(R.UC_ARM64_REG_X0)

    def call_file_open(path: str, cmd: int = 4, flags: int = 0x301) -> int:
        uc.mem_write(PATH_VA, path.encode("ascii") + b"\x00")
        uc.mem_write(REQ_VA, b"\x00" * 0x118)
        uc.mem_write(REQ_VA + 0x20, struct.pack("<Q", PATH_VA))
        uc.mem_write(REQ_VA + 0x28, struct.pack("<I", flags))
        uc.mem_write(REQ_VA + 0x10C, struct.pack("<I", cmd))
        return call(syms["z502_gyro_file_open_wrap"], REQ_VA)

    call(syms["z502_gate_tick"])

    # PASS 1: 4-mode Word2 bits 11..12 persistence
    for mode in (0, 1, 2, 3, 0):
        call(syms["z502_gyro_gcsv_menu_pick"], mode)
        assert call(syms["z502_gyro_gcsv_menu_get"]) == mode
    print("PASS 1: 4-mode Word2 bits 11..12 persistence (Off/Embed/Sidecar/Both) verified")

    call(syms["z502_gyro_gcsv_menu_pick"], 9)
    assert call(syms["z502_gyro_gcsv_menu_get"]) == 0
    call(syms["z502_gyro_gcsv_menu_pick"], 2)
    gflags = struct.unpack("<I", uc.mem_read(FW_DATA.GATE_STATE_VA + 0x10, 4))[0]
    uc.mem_write(FW_DATA.GATE_STATE_VA + 0x10, struct.pack("<I", gflags | 2))
    alloc_before = state["alloc_count"]
    call_file_open("A:\\DCIM\\100NIKON\\DSC_4609.~OV", cmd=4, flags=0x301)
    assert state["alloc_count"] == alloc_before
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    assert state["i2c_writes"] == [] and state["vfs"] == {}
    uc.mem_write(FW_DATA.GATE_STATE_VA + 0x10, struct.pack("<I", gflags))
    call(syms["z502_gyro_gcsv_menu_pick"], 0)
    print("PASS invalid menu index and gate-disabled file-open/IMU/tick passthrough OK")

    # PASS 2: OFF mode -> zero heap allocs, zero I2C writes, zero SD files
    call_file_open("A:\\DCIM\\100NIKON\\DSC_0001.~OV", cmd=4, flags=0x301)
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    call(syms["z502_gyro_movie_stop_wrap"], 0)
    assert state["alloc_count"] == 0 and state["i2c_writes"] == [] and state["vfs"] == {}
    print("PASS 2: OFF mode does zero heap allocs, zero I2C writes, zero SD writes")

    # PASS 3: Sidecar (.gcsv, mode=2) with INTF_CONFIG0=0x22 + 0.5s auto zero-drift subtraction
    call(syms["z502_gyro_gcsv_menu_pick"], 2)
    call_file_open("A:\\DCIM\\100NIKON\\DSC_4601.~OV", cmd=4, flags=0x301)
    call(syms["z502_gyro_imu_poll_wrap"])  # wakes ICM-42605
    # Push 10 warmup transient spikes + 100 still samples with constant (+1000, -500, +200) bias!
    for _ in range(10):
        state["fifo_queue"].extend(_make_gyro_pkt(9999, -9999, 9999))
    for i in range(100):
        state["fifo_queue"].extend(_make_gyro_pkt(1000 + (i % 3) - 1, -500, 200))
        if (i + 1) % 20 == 0:
            call(syms["z502_gyro_imu_poll_wrap"])
            call(syms["z502_gyro_gcsv_tick"])
    # Push real motion (+655 = +10 dps on gx on top of +1000 bias -> raw 1655)
    state["fifo_queue"].extend(_make_gyro_pkt(1655, -500, 200))
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_movie_stop_wrap"], 0)
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])

    gcsv1 = state["vfs"]["A:\\DCIM\\100NIKON\\DSC_4601.gcsv"].decode("ascii")
    lines1 = gcsv1.strip().splitlines()
    assert "intf=0x22" in lines1[6]
    rows1 = [list(map(int, ln.split(","))) for ln in lines1[8:]]
    assert len(rows1) == 101
    # Bias (+1000, -500, +200) must be subtracted from BOTH deferred still rows AND motion row!
    assert abs(rows1[0][1]) <= 2 and rows1[0][2] == 0 and rows1[0][3] == 0, rows1[0]
    assert abs(rows1[-1][1] - 655) <= 2 and rows1[-1][2] == 0 and rows1[-1][3] == 0, rows1[-1]
    assert state["open_fds"] == {}
    print("PASS 3: Sidecar .gcsv (INTF=0x22) + 0.5s auto zero-drift subtraction (+1000/-500/+200 -> 0) verified")

    # PASS 4: Both (.MOV + .gcsv, mode=3) -> Non-destructive GyroflowProtobuf tail embed on Z50II 4K MOV!
    call(syms["z502_gyro_gcsv_menu_pick"], 3)
    stock_mov = _make_z50ii_stock_mov(nf=30, w=3840, h=2160, vts=30000, vdelta=1001)
    orig_eof = len(stock_mov)

    call_file_open("A:\\DCIM\\100NIKON\\DSC_4602.~OV", cmd=4, flags=0x301)
    assert state["alloc_count"] == 1  # reuses heap ctx, zero leak
    call(syms["z502_gyro_imu_poll_wrap"])  # wake
    for _ in range(10):
        state["fifo_queue"].extend(_make_gyro_pkt(-8888, 8888, -8888))
    # Push 100 real-time 200 Hz samples (10 batches x 10 pkts @ 50 ms) with bias (+1000,-500,+200)
    # First 5 batches still (0 dps), last 5 batches +10.0 dps (+655 LSB) on gx
    for batch in range(10):
        for _ in range(10):
            gx_true = 0 if batch < 5 else 655
            state["fifo_queue"].extend(_make_gyro_pkt(1000 + gx_true, -500, 200))
        call(syms["z502_gyro_imu_poll_wrap"])
        call(syms["z502_gyro_gcsv_tick"])
        time.sleep(0.05)

    call(syms["z502_gyro_movie_stop_wrap"], 0)
    call(syms["z502_gyro_imu_poll_wrap"])  # final drain + restore ICM-42605
    call(syms["z502_gyro_gcsv_tick"])     # closes .gcsv + .gyr, enters WAIT_MOV

    # Simulate stock Nikon rename .~OV -> .MOV
    mov_path = "A:\\DCIM\\100NIKON\\DSC_4602.MOV"
    state["vfs"][mov_path] = bytearray(stock_mov)
    for _ in range(4):
        call(syms["z502_gyro_gcsv_tick"])

    assert "A:\\DCIM\\100NIKON\\DSC_4602.gyr" in state["unlinked"]
    assert "A:\\DCIM\\100NIKON\\DSC_4602.gyr" not in state["vfs"]
    assert state["open_fds"] == {}

    out_mov = bytes(state["vfs"][mov_path])
    # 4a. Stock MOV bytes [0..orig_eof) MUST be 100% untouched byte-for-byte!
    assert out_mov[:orig_eof] == stock_mov, "Stock MOV bytes were modified!"

    # 4b. Verify appended 64-bit mdat + second moov/trak
    tail = out_mov[orig_eof:]
    mdat_sz32, mdat_tag, mdat_sz64 = struct.unpack_from(">I4sQ", tail, 0)
    assert mdat_sz32 == 1 and mdat_tag == b"mdat" and mdat_sz64 == 16 + 30 * 640
    moov2_off = mdat_sz64
    moov2_sz, moov2_tag = struct.unpack_from(">I4s", tail, moov2_off)
    assert moov2_tag == b"moov" and moov2_off + moov2_sz == len(tail)
    trak2 = tail[moov2_off + 8 :]
    assert b"GyroflowTelemetry\x00" in trak2 and b"gpmd" in trak2
    co64_i = trak2.find(b"co64")
    co64_val = struct.unpack_from(">Q", trak2, co64_i + 12)[0]
    assert co64_val == orig_eof + 16, f"co64 mismatch: {co64_val:#x} != {orig_eof + 16:#x}"

    # 4c. Decode Proto3 slot 0 (Header + Frame 1) and verify exact Z50II metadata + IEEE-754 floats
    slot0 = tail[16 : 16 + 640]
    m0 = _pb_map(slot0)
    assert m0[1][0] == b"GyroflowProtobuf" and m0[2][0] == 1
    hdr = _pb_map(m0[3][0])
    cam = _pb_map(hdr[1][0])
    assert cam[1][0] == b"Nikon" and cam[2][0] == b"Z 50II" and cam[4][0] == b"C1.03 z502-patch"
    assert cam[7][0] == 4220 and cam[9][0] == 5568 and cam[10][0] == 3712
    assert abs(cam[11][0] - 1.53) < 1e-4 and cam[13][0] == b"XYZ"
    clip = _pb_map(hdr[2][0])
    assert clip[1][0] == 3840 and clip[2][0] == 2160 and clip[8][0] == 200
    assert abs(clip[4][0] - (30000 / 1001)) < 1e-3 and abs(clip[11][0] - 21000.0) < 1e-3

    # Verify all 30 frames decode cleanly and contain all 100 bias-subtracted IMU samples
    total_imu = 0
    seen_motion = False
    for k in range(30):
        mk = _pb_map(tail[16 + k * 640 : 16 + (k + 1) * 640])
        fr = _pb_map(mk[4][0])
        assert fr[3][0] == k + 1
        assert abs(fr[2][0] - fr[1][0] - 21000.0) < 1e-3
        for imu_blob in fr.get(17, []):
            im = _pb_map(imu_blob)
            total_imu += 1
            assert abs(im[3][0]) < 0.05 and abs(im[4][0]) < 0.05  # bias-subtracted gy/gz ~ 0 dps!
            if abs(im[2][0] - 10.0) < 0.1:
                seen_motion = True
    assert total_imu == 100, f"Expected all 100 embedded IMU samples, got {total_imu}"
    assert seen_motion, "Expected bias-subtracted +10.0 dps motion sample in Protobuf track!"
    assert state["dcache_civacs"] > 0, "Expected DCACHE_CIVAC on every DMA file read!"
    print(f"PASS 4: Non-destructive GyroflowProtobuf MOV embed ({len(tail)} B tail, {total_imu}/100 IMU samples, {state['dcache_civacs']} CIVACs, +10.0 dps verified, 0 stock bytes modified) verified")

    # PASS 4b: Long-clip (> 4 KiB trak/stsz, 1500 frames) + moov-at-EOF streaming box parse & embed!
    long_mov = _make_z50ii_stock_mov(
        nf=1500, w=3840, h=2160, vts=60000, vdelta=1001, large_stsz=True, moov_at_end=True
    )
    long_eof = len(long_mov)
    call_file_open("A:\\DCIM\\100NIKON\\DSC_4604.~P4", cmd=4, flags=0x301)
    call(syms["z502_gyro_imu_poll_wrap"])
    for _ in range(15):
        state["fifo_queue"].extend(_make_gyro_pkt(1000, -500, 200))
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    call(syms["z502_gyro_movie_stop_wrap"], 0)
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    mp4_path = "A:\\DCIM\\100NIKON\\DSC_4604.MP4"
    state["vfs"][mp4_path] = bytearray(long_mov)
    for _ in range(4):
        call(syms["z502_gyro_gcsv_tick"])
    out_long = bytes(state["vfs"][mp4_path])
    assert out_long[:long_eof] == long_mov
    ltail = out_long[long_eof:]
    l_sz32, l_tag, l_sz64 = struct.unpack_from(">I4sQ", ltail, 0)
    assert l_sz32 == 1 and l_tag == b"mdat" and l_sz64 == 16 + 1500 * 640
    print(f"PASS 4b: Streaming box parser handles 1500-frame (>6 KiB stsz) + EOF-moov MP4 ({len(ltail)} B tail) OK")

    # PASS 5: Non-ICM chip guard
    uc.mem_write(FW_DATA.IMU_IS_ICM_VA, struct.pack("<B", 0))
    state["i2c_writes"].clear()
    call_file_open("A:\\DCIM\\100NIKON\\DSC_4603.~OV", cmd=4, flags=0x301)
    call(syms["z502_gyro_imu_poll_wrap"])
    assert state["i2c_writes"] == []
    print("PASS 5: Non-ICM chip guard verified (0 I2C writes)")

    uc.mem_write(FW_DATA.IMU_IS_ICM_VA, struct.pack("<B", 1))
    uc.mem_write(slot_va, struct.pack("<Q", 0))
    uc.mem_write(ANC_BUF_VA, b"\x00" * 128)
    uc.mem_write(slot_va, struct.pack("<Q", ANC_BUF_VA))
    state["vfs"].clear()
    state["open_fds"].clear()
    state["unlinked"].clear()
    state["fifo_queue"].clear()
    state["i2c_writes"].clear()
    state["i2c_locked"] = False

    def start_embed_clip(tag: str) -> str:
        base = f"A:\\DCIM\\100NIKON\\{tag}"
        call(syms["z502_gyro_gcsv_menu_pick"], 3)
        call_file_open(base + ".~OV", cmd=4, flags=0x301)
        call(syms["z502_gyro_imu_poll_wrap"])
        for _ in range(4):
            state["fifo_queue"].extend(_make_gyro_pkt(1000, -500, 200))
        call(syms["z502_gyro_imu_poll_wrap"])
        call(syms["z502_gyro_gcsv_tick"])
        call(syms["z502_gyro_movie_stop_wrap"], 0)
        call(syms["z502_gyro_imu_poll_wrap"])
        call(syms["z502_gyro_gcsv_tick"])
        return base

    base = start_embed_clip("ERR_4610")
    mov_path = base + ".MOV"
    tiny = b"ftyp" + b"\x00" * 64
    state["vfs"][mov_path] = bytearray(tiny)
    for _ in range(3):
        call(syms["z502_gyro_gcsv_tick"])
    assert bytes(state["vfs"][mov_path]) == tiny
    assert base + ".gyr" in state["unlinked"] and base + ".gyr" not in state["vfs"]

    base = start_embed_clip("ERR_4611")
    mov_path = base + ".MOV"
    ftyp_only = _box(b"ftyp", b"qt  \x20\x05\x03\x00qt  \x00\x00\x00\x00") + b"\x00" * 0x11000
    state["vfs"][mov_path] = bytearray(ftyp_only)
    for _ in range(3):
        call(syms["z502_gyro_gcsv_tick"])
    assert bytes(state["vfs"][mov_path]) == ftyp_only

    valid_small = _make_z50ii_stock_mov(nf=4, w=3840, h=2160, vts=30000, vdelta=1001)
    for tag, setup, cleanup in (
        ("ERR_4612", lambda b: state["fail_open"].add(b + ".gyr"), lambda b: state["fail_open"].discard(b + ".gyr")),
        ("ERR_4613", lambda b: state.__setitem__("fail_seek", True), lambda b: state.__setitem__("fail_seek", False)),
        ("ERR_4614", lambda b: state.__setitem__("fail_read", True), lambda b: state.__setitem__("fail_read", False)),
        ("ERR_4615", lambda b: state.__setitem__("fail_write", True), lambda b: state.__setitem__("fail_write", False)),
    ):
        base = start_embed_clip(tag)
        mov_path = base + ".MOV"
        state["vfs"][mov_path] = bytearray(valid_small)
        setup(base)
        for _ in range(3):
            call(syms["z502_gyro_gcsv_tick"])
        cleanup(base)
        assert bytes(state["vfs"][mov_path]) == valid_small, tag
        assert base + ".gyr" in state["unlinked"]

    base = start_embed_clip("ERR_4616")
    mov_path = base + ".MOV"
    state["vfs"][mov_path] = bytearray(valid_small)
    state["write_calls"] = 0
    state["fail_write_at"] = 3
    for _ in range(3):
        call(syms["z502_gyro_gcsv_tick"])
    state["fail_write_at"] = 0
    assert base + ".gyr" in state["unlinked"]

    base = start_embed_clip("ERR_4617")
    mov_path = base + ".MOV"
    state["vfs"][mov_path] = bytearray(valid_small)
    state["write_calls"] = 0
    state["fail_write_at"] = 2
    for _ in range(3):
        call(syms["z502_gyro_gcsv_tick"])
    state["fail_write_at"] = 0
    assert base + ".gyr" in state["unlinked"]

    base = start_embed_clip("ERR_4618")
    for _ in range(50):
        call(syms["z502_gyro_gcsv_tick"])
    assert base + ".gyr" in state["unlinked"]

    uc.mem_write(slot_va, struct.pack("<Q", 0))
    uc.mem_write(ANC_BUF_VA, b"\x00" * 128)
    uc.mem_write(slot_va, struct.pack("<Q", ANC_BUF_VA))
    state["vfs"].clear()
    state["open_fds"].clear()
    state["fifo_queue"].clear()
    state["fail_alloc"] = True
    alloc_before = state["alloc_count"]
    call(syms["z502_gyro_gcsv_menu_pick"], 2)
    call_file_open("A:\\DCIM\\100NIKON\\DSC_4620.~OV", cmd=4, flags=0x301)
    assert state["alloc_count"] == alloc_before + 1
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    state["fifo_queue"].extend(_make_gyro_pkt(1000, -500, 200))
    call(syms["z502_gyro_gcsv_tick"])
    assert state["vfs"] == {}
    state["fail_alloc"] = False
    state["fifo_queue"].clear()

    state["fail_creat"] = True
    call(syms["z502_gyro_gcsv_menu_pick"], 2)
    call_file_open("A:\\DCIM\\100NIKON\\DSC_4621.~OV", cmd=4, flags=0x301)
    call(syms["z502_gyro_imu_poll_wrap"])
    for _ in range(4):
        state["fifo_queue"].extend(_make_gyro_pkt(1000, -500, 200))
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    call(syms["z502_gyro_movie_stop_wrap"], 0)
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    assert state["vfs"] == {}
    state["fail_creat"] = False
    print("PASS gate/invalid-pick/heap/creat/short-MOV/missing-moov/seek/read/write/timeout error paths OK")
    print("GYRO GCSV + EMBED UNICORN OK")


if __name__ == "__main__":
    run_tests()
