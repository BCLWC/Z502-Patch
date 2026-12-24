"""Unicorn AArch64 runtime test for hidden ICM-42605 200 Hz gyro wakeup & Gyroflow .gcsv logger.

Verifies:
  1. Menu OFF/ON persistence in Word2 (0x0F20) bit 11 without disturbing other Word2 fields.
  2. OFF mode performs zero heap allocs, zero I2C writes, and zero SD file creations.
  3. Full clip lifecycle (FILE_OPEN .~OV -> IMU wakeup -> 200 Hz FIFO drain + desync recovery
     -> 10 Hz tick FILE_CREAT/DCACHE_CLEAN/FILE_WRITE -> movie stop 0x40CF14EC -> stock
     ICM-42605 low-power restore -> FILE_CLOSE -> IDLE) produces valid Gyroflow 1.3 .gcsv.
  4. Second clip via FILE_CREAT (.~P4 -> .gcsv) reuses heap context cleanly (zero leak).
  5. Non-ICM chip guard (FW_IMU_IS_ICM_VA == 0) performs zero I2C writes.
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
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
STUB_SIZE = 0x00D00000  # covers 0x402E0000..0x40FE0000
RAM_BASE = 0x0A02800000
RAM_SIZE = 0x01800000   # covers 0x0A02800000..0x0A03FFFFFF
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


def run_tests() -> None:
    if not STOCK_EG.exists():
        print(f"SKIP: stock EG not found at {STOCK_EG}")
        return

    out_dir = ROOT / "build" / "gyro_gcsv"
    cmd = [
        sys.executable,
        str(ROOT / "patch.py"),
        "--stock",
        str(STOCK_EG),
        "--preset",
        "gyro_gcsv",
        "--out",
        str(out_dir),
        "--build",
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}
    elf_bytes = (out_dir / "payload.elf").read_bytes()

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(CODE_BASE, CODE_SIZE)
    uc.mem_map(STUB_BASE, STUB_SIZE)
    uc.mem_map(RAM_BASE, RAM_SIZE)
    uc.mem_map(HEAP_BASE, HEAP_SIZE)

    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)
    uc.mem_write(RET_MAGIC, struct.pack("<I", 0xD503201F))

    # Populate STYLE_WORDS[FW_GYRO_ANCHOR_TEXT_SLOT] + 8 with ANC_BUF_VA
    slot_va = FW_DATA.STYLE_WORDS_VA + FW_DATA.GYRO_ANCHOR_TEXT_SLOT * 24 + 8
    uc.mem_write(slot_va, struct.pack("<Q", ANC_BUF_VA))
    # Initialize ICM-42605 chip presence & I2C handle
    uc.mem_write(FW_DATA.IMU_I2C_HANDLE_VA, struct.pack("<I", 0x42))
    uc.mem_write(FW_DATA.IMU_IS_ICM_VA, struct.pack("<B", 1))
    # Seed Word2 with existing video_orient=2 (bits 8..10) + ai_bird=1 (bits 2..4)
    uc.mem_write(FW_DATA.PERSIST_WORD2_CANDIDATE_VA, struct.pack("<I", 0x00000055))

    state: dict = {
        "heap_next": HEAP_BASE + 0x1000,
        "alloc_count": 0,
        "i2c_locked": False,
        "intf_cfg0": 0x00,  # Z50II stock default: Little-Endian FIFO_COUNT & sensor data
        "i2c_writes": [],
        "i2c_reads": [],
        "fifo_queue": bytearray(),
        "stock_imu_calls": 0,
        "stock_tkhd_calls": 0,
        "dcache_cleans": 0,
        "next_fd": 10,
        "files": {},       # fd -> (path, bytearray, closed)
        "by_path": {},     # path -> bytearray
    }

    stubs = {
        FW_FUNCS.HEAP_ALLOC,
        FW_FUNCS.DCACHE_CLEAN,
        FW_FUNCS.FILE_DISPATCH,
        FW_FUNCS.FILE_CREAT,
        FW_FUNCS.FILE_WRITE,
        FW_FUNCS.FILE_CLOSE,
        FW_FUNCS.I2C_LOCK,
        FW_FUNCS.I2C_XFER,
        FW_FUNCS.I2C_UNLOCK,
        FW_FUNCS.IMU_STOCK_READ,
        FW_FUNCS.IMU_WRITE_REG,
        FW_FUNCS.VIDEO_TKHD_WRITER,
    }
    for s in stubs:
        uc.mem_write(s, struct.pack("<I", 0xD65F03C0))  # RET

    def on_code(u: Uc, addr: int, _size: int, _ud: object) -> None:
        if addr == FW_FUNCS.HEAP_ALLOC:
            sz = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            ptr = state["heap_next"]
            state["heap_next"] += (sz + 0xFF) & ~0xFF
            state["alloc_count"] += 1
            u.reg_write(R.UC_ARM64_REG_X0, ptr)
        elif addr == FW_FUNCS.DCACHE_CLEAN:
            state["dcache_cleans"] += 1
        elif addr == FW_FUNCS.FILE_DISPATCH:
            u.reg_write(R.UC_ARM64_REG_X0, 7)  # mock movie fd
        elif addr == FW_FUNCS.FILE_CREAT:
            path = _read_cstr(u, u.reg_read(R.UC_ARM64_REG_X0))
            attr = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            assert attr == 0x20, f"Unexpected FILE_CREAT attr: {attr:#x}"
            fd = state["next_fd"]
            state["next_fd"] += 1
            buf = bytearray()
            state["files"][fd] = [path, buf, False]
            state["by_path"][path] = buf
            u.reg_write(R.UC_ARM64_REG_X0, fd)
        elif addr == FW_FUNCS.FILE_WRITE:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            src = u.reg_read(R.UC_ARM64_REG_X1)
            n = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            act_va = u.reg_read(R.UC_ARM64_REG_X3)
            chunk = bytes(u.mem_read(src, n))
            state["files"][fd][1].extend(chunk)
            u.mem_write(act_va, struct.pack("<I", len(chunk)))
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_CLOSE:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            state["files"][fd][2] = True
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.I2C_LOCK:
            assert (u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF) == 0x42
            assert not state["i2c_locked"], "Double I2C lock!"
            state["i2c_locked"] = True
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.I2C_UNLOCK:
            assert state["i2c_locked"], "Unlock without lock!"
            state["i2c_locked"] = False
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.I2C_XFER:
            assert state["i2c_locked"], "I2C_XFER without lock!"
            req_va = u.reg_read(R.UC_ARM64_REG_X1)
            flags, addr7, _pad, tx_ptr, rx_ptr, tx_len, rx_len = struct.unpack(
                "<IHHQQII", u.mem_read(req_va, 32)
            )
            assert flags == 1 and addr7 == 0x68 and tx_len == 1
            assert rx_len <= 16, f"I2C read chunk too large ({rx_len} B > 16 B)"
            reg = u.mem_read(tx_ptr, 1)[0]
            state["i2c_reads"].append((reg, rx_len))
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
            n = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            val = bytes(u.mem_read(ptr, n))
            state["i2c_writes"].append((reg, val[0]))
            if reg == 0x4B and val[0] == 0x02:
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
        uc.emu_start(fn_va, RET_MAGIC, count=500000)
        return uc.reg_read(R.UC_ARM64_REG_X0)

    def call_file_open(path: str, cmd: int = 4, flags: int = 0x301) -> int:
        uc.mem_write(PATH_VA, path.encode("ascii") + b"\x00")
        uc.mem_write(REQ_VA, b"\x00" * 0x118)
        uc.mem_write(REQ_VA + 0x20, struct.pack("<Q", PATH_VA))
        uc.mem_write(REQ_VA + 0x28, struct.pack("<I", flags))
        uc.mem_write(REQ_VA + 0x10C, struct.pack("<I", cmd))
        return call(syms["z502_gyro_file_open_wrap"], REQ_VA)

    # Enable gate state so z502_gate_allows_features() == 1
    call(syms["z502_gate_tick"])

    # PASS 1: Menu OFF/ON persistence in Word2 bit 11
    assert call(syms["z502_gyro_gcsv_menu_get"]) == 0
    call(syms["z502_gyro_gcsv_menu_pick"], 1)
    assert call(syms["z502_gyro_gcsv_menu_get"]) == 1
    call(syms["z502_gyro_gcsv_menu_pick"], 0)
    assert call(syms["z502_gyro_gcsv_menu_get"]) == 0
    print("PASS 1: Word2 bit 11 menu OFF/ON persistence verified")

    # PASS 2: OFF mode -> zero heap alloc, zero I2C writes, zero SD files
    assert call_file_open("A:\\DCIM\\100NCZ50\\DSC_0001.~OV", cmd=4, flags=0x301) == 7
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    call(syms["z502_gyro_movie_stop_wrap"], 0)
    assert state["alloc_count"] == 0
    assert state["i2c_writes"] == []
    assert state["by_path"] == {}
    assert state["stock_imu_calls"] == 1 and state["stock_tkhd_calls"] == 1
    print("PASS 2: OFF mode does zero heap allocs, zero I2C writes, zero SD writes")

    # PASS 3: Full 200 Hz clip lifecycle (ON) + desync recovery + Gyroflow 1.3 .gcsv output
    call(syms["z502_gyro_gcsv_menu_pick"], 1)
    # Playback read (flags=0) and non-movie write (.NEF) must be ignored
    call_file_open("A:\\DCIM\\100NCZ50\\DSC_0001.MOV", cmd=4, flags=0)
    call_file_open("A:\\DCIM\\100NCZ50\\DSC_0001.NEF", cmd=4, flags=0x301)
    call(syms["z502_gyro_imu_poll_wrap"])
    assert state["i2c_writes"] == []

    # Start movie clip (. ~OV)
    call_file_open("A:\\DCIM\\100NCZ50\\DSC_0042.~OV", cmd=4, flags=0x301)
    assert state["alloc_count"] == 1

    # First IMU poll wakes ICM-42605 200 Hz FIFO
    call(syms["z502_gyro_imu_poll_wrap"])
    assert state["i2c_writes"] == [
        (0x76, 0x00),
        (0x4F, 0x47),
        (0x16, 0x40),
        (0x5F, 0x02),
        (0x4E, 0x0F),
        (0x4B, 0x02),
    ], f"Unexpected wakeup sequence: {state['i2c_writes']}"
    state["i2c_writes"].clear()

    # Push 10 warmup transient packets (must be skipped!) + 3 valid Little-Endian 8B packets
    for _ in range(10):
        state["fifo_queue"].extend(_make_gyro_pkt(9999, -9999, 9999, big_endian=False))
    state["fifo_queue"].extend(_make_gyro_pkt(100, -250, 32767, big_endian=False))
    state["fifo_queue"].extend(_make_gyro_pkt(-100, 0, -32768, big_endian=False))
    state["fifo_queue"].extend(_make_gyro_pkt(42, 84, -126, big_endian=False))
    call(syms["z502_gyro_imu_poll_wrap"])
    assert len(state["fifo_queue"]) == 0

    # 10 Hz tick creates .gcsv, writes Gyroflow 1.3 header + 3 samples
    call(syms["z502_gyro_gcsv_tick"])
    gcsv_path = "A:\\DCIM\\100NCZ50\\DSC_0042.gcsv"
    assert gcsv_path in state["by_path"]
    assert state["dcache_cleans"] >= 2

    # Inject a desync packet (hdr=0xFF) -> must flush FIFO (0x4B=0x02) cleanly without crash
    state["fifo_queue"].extend(_make_gyro_pkt(1, 2, 3, hdr=0xFF, big_endian=False))
    state["fifo_queue"].extend(_make_gyro_pkt(9, 9, 9, hdr=0x20, big_endian=False))
    call(syms["z502_gyro_imu_poll_wrap"])
    assert (0x4B, 0x02) in state["i2c_writes"]
    assert len(state["fifo_queue"]) == 0
    state["i2c_writes"].clear()

    # Push 1 final packet, trigger movie stop, drain + restore ICM-42605, close file
    state["fifo_queue"].extend(_make_gyro_pkt(7, -8, 9, big_endian=False))
    call(syms["z502_gyro_movie_stop_wrap"], 0)
    call(syms["z502_gyro_imu_poll_wrap"])
    assert state["i2c_writes"] == [
        (0x76, 0x00),
        (0x16, 0x00),
        (0x5F, 0x00),
        (0x4E, 0x03),
        (0x4B, 0x02),
    ], f"Unexpected restore sequence: {state['i2c_writes']}"
    call(syms["z502_gyro_gcsv_tick"])
    assert state["files"][10][2] is True  # closed

    txt = state["by_path"][gcsv_path].decode("ascii")
    lines = txt.strip().splitlines()
    assert lines[0] == "GYROFLOW IMU LOG"
    assert lines[1] == "version,1.3"
    assert lines[2] == "id,Nikon_Z50II_z502patch"
    assert lines[3] == "orientation,XYZ"
    assert lines[4] == "tscale,0.000001"
    assert lines[5] == "gscale,0.000266462"
    assert lines[6] == "note,ICM-42605 200Hz +/-500dps intf=0x00"
    assert lines[7] == "t,gx,gy,gz"
    data_rows = [ln.split(",") for ln in lines[8:]]
    assert len(data_rows) == 4, f"Expected 4 samples, got {data_rows}"
    assert data_rows[0][1:] == ["100", "-250", "32767"]
    assert data_rows[1][1:] == ["-100", "0", "-32768"]
    assert data_rows[2][1:] == ["42", "84", "-126"]
    assert data_rows[3][1:] == ["7", "-8", "9"]
    print("PASS 3: Full 200 Hz Little-Endian clip lifecycle + warmup skip + desync recovery verified")

    # PASS 4: Second clip via FILE_CREAT (.~P4 -> .gcsv) in Big-Endian + REC mode (INTF_CONFIG0=0x70)
    state["intf_cfg0"] = 0x70
    state["i2c_writes"].clear()
    call_file_open("A:\\DCIM\\100NCZ50\\DSC_0043.~P4", cmd=12, flags=0)
    assert state["alloc_count"] == 1
    call(syms["z502_gyro_imu_poll_wrap"])
    for _ in range(10):
        state["fifo_queue"].extend(_make_gyro_pkt(1111, 2222, 3333, big_endian=True))
    state["fifo_queue"].extend(_make_gyro_pkt(-11, 22, -33, big_endian=True))
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_movie_stop_wrap"], 0)
    call(syms["z502_gyro_imu_poll_wrap"])
    call(syms["z502_gyro_gcsv_tick"])
    gcsv2 = "A:\\DCIM\\100NCZ50\\DSC_0043.gcsv"
    assert gcsv2 in state["by_path"]
    txt2 = state["by_path"][gcsv2].decode("ascii")
    assert "intf=0x70" in txt2 and "-11,22,-33" in txt2 and "1111,2222,3333" not in txt2
    assert state["files"][11][2] is True
    print("PASS 4: Second clip via FILE_CREAT (.~P4 -> .gcsv) Big-Endian+REC mode & zero leak verified")

    # PASS 5: Non-ICM chip (IMU_IS_ICM_VA == 0) does zero I2C writes
    uc.mem_write(FW_DATA.IMU_IS_ICM_VA, struct.pack("<B", 0))
    state["i2c_writes"].clear()
    call_file_open("A:\\DCIM\\100NCZ50\\DSC_0044.~OV", cmd=4, flags=0x301)
    call(syms["z502_gyro_imu_poll_wrap"])
    assert state["i2c_writes"] == []
    print("PASS 5: Non-ICM chip guard verified (0 I2C writes)")
    print("GYRO GCSV UNICORN OK")


if __name__ == "__main__":
    run_tests()
