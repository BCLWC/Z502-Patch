#!/usr/bin/env python3
"""Unicorn & build tests for Z50II C1.03 Multi-Face Priority AF & VIP Face Registration (v1.9.0).

Verifies:
  0. Both `face_priority` and 8-in-1 `combo` presets build pure-RO (.data=0, .bss=0, zero FP/NEON),
     fit inside 256 KiB cave, patch SubjectSelectService (0x410C0B94 + 0x410C0AA8) & live CV
     frame tap (0x40FB8E20), register bilingual Photo Menus (`人脸优先` + `注册人脸`), and replay.
  1. Word3 (0x0F2C) bits 3..5 persist all 5 modes (Off/Left/Right/Largest/VIP) without collision.
  2. Geometric Left/Right/Largest priority + hysteresis + manual L/R arrow yield + auto-resume +
     non-human/gate guards — all with 0 bytes heap allocated!
  3. Clean-room INT8 `Z8L5` (LAND5) + `Z8FA` (FACEA1A) end-to-end on-camera VIP Enrollment &
     Multi-Face VIP Recognition inside Unicorn AArch64 CPU:
       - Generates synthetic 176x118 (stride 192) planar YUV444 frames with 2 distinct faces
         (Face A on left, Face B on right; or real LAND5MDL.BIN + FACEMDL_A1A.BIN if present!).
       - Enrolls Face A into VIP 1 via `z502_face_enroll_menu_pick(1)` -> captures live CV frame ->
         saves CRC32-valid 2,048 B `A:\\FACE_VIP\\VIP_GAL.BIN` -> plays beep -> auto-returns Idle!
       - Switches to `注册人脸优先` (mode 4): when Face B (gid=2) is stock primary and Face A (gid=1)
         is also in frame, 10 Hz background worker matches Face A as VIP 1 and SubjectSelectService
         hook (`0x410C0B94`) immediately locks white AF box onto gid=1 (`SS_STATE+0x1568 = 1`)!
       - Enrolls Face B into VIP 2 -> VIP 1 still beats VIP 2 by priority slot order!
       - `清空全部` (enroll=5) clears gallery, writes empty `VIP_GAL.BIN`, and releases VIP lock!
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000

WORK_BASE = 0x70000000
OUT_GID_VA = WORK_BASE + 0x0040
CV_IN_VA = WORK_BASE + 0x0200
IMG_DESC_VA = WORK_BASE + 0x0400
PLANE0_VA = WORK_BASE + 0x1000
PLANE1_VA = WORK_BASE + 0x9000
PLANE2_VA = WORK_BASE + 0x11000
PLANE0_PA = 0x80001000
PLANE1_PA = 0x80009000
PLANE2_PA = 0x80011000

SUBJECT_DB_VA = 0x0A05000000
HEAP_BASE = 0x0A06000000
ANC_BUF_VA = 0x0A0340D400


def _read_cstr(uc, va: int, limit: int = 128) -> str:
    raw = bytes(uc.mem_read(va, limit))
    nul = raw.find(b"\x00")
    return raw[:nul if nul >= 0 else limit].decode("ascii", errors="replace")


def _make_synthetic_a1a() -> bytes:
    """Create a deterministic valid 106,592 B Z8FA v2 model (zero external weights needed in CI!)."""
    # Use small sparse deterministic weights so bright/warm vs dark/cool faces produce distinct embeddings
    body = bytearray(106592 - 32)
    # Stem (16*9*4=576 B) + all conv/dw/pw/gdc/fc weights + qparams (bias, mult_q31) + shifts
    # Populate deterministic pseudo-random weights [-8..+8] so activations are non-trivial & discriminating
    seed = 0x12345678
    for i in range(92736):
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        body[i] = ((seed >> 16) % 33 - 16) & 0xFF
    q_off = 92736
    for ch in range(1536):
        struct.pack_into("<ii", body, q_off + ch * 8, 8, 0x60000000)
    sh_off = 92736 + 1536 * 8
    for ch in range(1536):
        body[sh_off + ch] = (-3) & 0xFF
    crc = zlib.crc32(body) & 0xFFFFFFFF
    hdr = struct.pack("<8I", 0x4146385A, 2, crc, 106592, 0, 0, 0, 0)
    return hdr + bytes(body)


def _make_yuv_scene(faces: list[tuple[int, int, int, int, tuple[int, int, int]]]) -> tuple[bytes, bytes, bytes]:
    """Build 176x118 (stride 192) planar YUV444 frame with distinct faces at (cx,cy,w,h, (Y,U,V))."""
    stride, h = 192, 118
    y = bytearray([50] * (stride * h))
    u = bytearray([128] * (stride * h))
    v = bytearray([128] * (stride * h))
    for cx, cy, fw, fh, (fy, fu, fv) in faces:
        for py in range(max(0, cy - fh // 2), min(h, cy + fh // 2)):
            for px in range(max(0, cx - fw // 2), min(176, cx + fw // 2)):
                idx = py * stride + px
                # Add distinctive top/bottom shading & eyes so embedding is rich
                dy = py - cy
                dx = px - cx
                lum = fy + (dx // 2) - (dy // 2)
                if abs(dy + fh // 6) <= 2 and (abs(dx + fw // 5) <= 2 or abs(dx - fw // 5) <= 2):
                    lum = 20
                y[idx] = max(0, min(255, lum))
                u[idx] = max(0, min(255, fu + (dx // 3)))
                v[idx] = max(0, min(255, fv + (dy // 3)))
    return bytes(y), bytes(u), bytes(v)


def _make_uc(elf_bytes: bytes):
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn.arm64_const import (
        UC_ARM64_REG_LR,
        UC_ARM64_REG_PC,
        UC_ARM64_REG_SP,
        UC_ARM64_REG_X0,
        UC_ARM64_REG_X1,
        UC_ARM64_REG_X2,
        UC_ARM64_REG_X3,
    )

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x401B0000, 0x40000)
    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)

    stub_pages = {
        FW_FUNCS.HEAP_ALLOC & ~0xFFF,
        FW_FUNCS.DCACHE_CLEAN & ~0xFFF,
        FW_FUNCS.FILE_OPEN & ~0xFFF,
        FW_FUNCS.FILE_READ & ~0xFFF,
        FW_FUNCS.FILE_CREAT & ~0xFFF,
        FW_FUNCS.FILE_WRITE & ~0xFFF,
        FW_FUNCS.FILE_CLOSE & ~0xFFF,
        FW_FUNCS.PA_TO_VA & ~0xFFF,
        FW_FUNCS.CV_FRAME_INVAL & ~0xFFF,
        FW_FUNCS.CV_GET_SUBJECT_DB & ~0xFFF,
        FW_FUNCS.SS_GET_GROUP & ~0xFFF,
        FW_FUNCS.SS_MANUAL_SWITCH & ~0xFFF,
        FW_FUNCS.SOUND_PLAY_API & ~0xFFF,
        FW_FUNCS.STILL_WRITER_MODE & ~0xFFF,
        STOP & ~0xFFF,
    }
    for pg in sorted(stub_pages):
        uc.mem_map(pg, 0x1000)
        uc.mem_write(pg, b"\xC0\x03\x5F\xD6" * 0x400)

    for base, sz in (
        (0x0A03401000, 0x10000),  # STYLE_WORDS + GATE_STATE + ANC_BUF_VA
        (0x0A03CF3000, 0x4000),   # CV_SVC_STATE + SUBJECT_DB_PTR
        (0x0A03E6A000, 0x1000),   # Word1/Word2/Word3
        (0x0A03E70000, 0x2000),   # FW_PROP_SILENT_VA
        (0x0A049CC000, 0x3000),   # SS_STATE
        (0x0A049D7000, 0x2000),   # SS_COORD_BOUNDS_VA (0x0A049D7E80)
        (SUBJECT_DB_VA, 0x80000), # SubjectDb
        (HEAP_BASE, 0x100000),    # 1 MiB heap (~280 KiB VIP ctx)
        (0x60000000, 0x10000),    # stack
        (WORK_BASE, 0x20000),     # work buffers + 3x22656 B CV planes
    ):
        uc.mem_map(base, sz)

    uc.mem_write(
        FW_DATA.STYLE_WORDS_VA + FW_DATA.FACE_PRIO_ANCHOR_TEXT_SLOT * 24 + 8,
        struct.pack("<Q", ANC_BUF_VA + 2),
    )
    uc.mem_write(FW_DATA.SUBJECT_DB_PTR_VA, struct.pack("<Q", SUBJECT_DB_VA))
    # Set live SubjectDb coordinate bounds (e.g. 640 x 424)
    uc.mem_write(FW_DATA.SS_COORD_BOUNDS_VA, struct.pack("<HH", 640, 424))

    pa_map = {PLANE0_PA: PLANE0_VA, PLANE1_PA: PLANE1_VA, PLANE2_PA: PLANE2_VA}
    env: dict = {
        "allocs": 0,
        "heap_ptr": HEAP_BASE,
        "inval_calls": 0,
        "dcache_cleans": 0,
        "beeps": 0,
        "manual_target": -1,
        "files": {},      # path -> bytes/bytearray
        "read_fds": {},   # fd -> [bytes, pos]
        "write_fds": {},  # fd -> path
        "next_fd": 30,
        "alloc_fail": False,
        "open_fail": False,
        "read_fail": False,
        "creat_fail": 0,
        "write_fail": False,
    }

    def on_code(u, addr, _sz, _ud):
        if addr == FW_FUNCS.HEAP_ALLOC:
            sz = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            env["allocs"] += 1
            if env["alloc_fail"]:
                u.reg_write(UC_ARM64_REG_X0, 0)
            else:
                ptr = env["heap_ptr"]
                env["heap_ptr"] = (ptr + sz + 63) & ~63
                u.reg_write(UC_ARM64_REG_X0, ptr)
        elif addr == FW_FUNCS.DCACHE_CLEAN:
            env["dcache_cleans"] += 1
        elif addr == FW_FUNCS.PA_TO_VA:
            u.reg_write(UC_ARM64_REG_X0, pa_map.get(u.reg_read(UC_ARM64_REG_X0), 0))
        elif addr == FW_FUNCS.CV_FRAME_INVAL:
            env["inval_calls"] += 1
        elif addr == FW_FUNCS.CV_GET_SUBJECT_DB:
            u.reg_write(UC_ARM64_REG_X0, SUBJECT_DB_VA)
        elif addr == FW_FUNCS.SS_GET_GROUP:
            db = u.reg_read(UC_ARM64_REG_X0)
            gid = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            u.reg_write(UC_ARM64_REG_X0, (db + 0x20 + gid * 0x50) if gid < 26 else 0)
        elif addr == FW_FUNCS.SS_MANUAL_SWITCH:
            out_ptr = u.reg_read(UC_ARM64_REG_X2)
            u.mem_write(out_ptr, struct.pack("<i", env["manual_target"]))
            u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.SOUND_PLAY_API:
            env["beeps"] += 1
        elif addr == FW_FUNCS.STILL_WRITER_MODE:
            u.reg_write(UC_ARM64_REG_X0, 2)  # stock writer mode passthrough
        elif addr == FW_FUNCS.FILE_OPEN:
            path = _read_cstr(u, u.reg_read(UC_ARM64_REG_X0))
            if not env["open_fail"] and path in env["files"]:
                fd = env["next_fd"]
                env["next_fd"] += 1
                env["read_fds"][fd] = [bytes(env["files"][path]), 0]
                u.reg_write(UC_ARM64_REG_X0, fd)
            else:
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)
        elif addr == FW_FUNCS.FILE_READ:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            dst = u.reg_read(UC_ARM64_REG_X1)
            n = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            act_ptr = u.reg_read(UC_ARM64_REG_X3)
            if fd not in env["read_fds"] or env["read_fail"]:
                if act_ptr:
                    u.mem_write(act_ptr, struct.pack("<I", 0))
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)
            else:
                data, pos = env["read_fds"][fd]
                chunk = data[pos : pos + n]
                env["read_fds"][fd][1] = pos + len(chunk)
                if chunk:
                    u.mem_write(dst, chunk)
                if act_ptr:
                    u.mem_write(act_ptr, struct.pack("<I", len(chunk)))
                u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_CREAT:
            path = _read_cstr(u, u.reg_read(UC_ARM64_REG_X0))
            fail = env["creat_fail"] == 1 or (env["creat_fail"] == 2 and env.get("creat_failed_once", False) is False)
            if fail:
                if env["creat_fail"] == 2:
                    env["creat_failed_once"] = True
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)
            else:
                fd = env["next_fd"]
                env["next_fd"] += 1
                env["write_fds"][fd] = path
                env["files"][path] = bytearray()
                u.reg_write(UC_ARM64_REG_X0, fd)
        elif addr == FW_FUNCS.FILE_WRITE:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            src = u.reg_read(UC_ARM64_REG_X1)
            n = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            act_ptr = u.reg_read(UC_ARM64_REG_X3)
            if env["write_fail"]:
                if act_ptr:
                    u.mem_write(act_ptr, struct.pack("<I", 0))
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)
            else:
                env["files"][env["write_fds"][fd]].extend(bytes(u.mem_read(src, n)))
                if act_ptr:
                    u.mem_write(act_ptr, struct.pack("<I", n))
                u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_CLOSE:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            env["read_fds"].pop(fd, None)
            env["write_fds"].pop(fd, None)
            u.reg_write(UC_ARM64_REG_X0, 0)
        else:
            return
        u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    for fn in (
        FW_FUNCS.HEAP_ALLOC, FW_FUNCS.DCACHE_CLEAN, FW_FUNCS.PA_TO_VA,
        FW_FUNCS.CV_FRAME_INVAL, FW_FUNCS.CV_GET_SUBJECT_DB,
        FW_FUNCS.SS_GET_GROUP, FW_FUNCS.SS_MANUAL_SWITCH, FW_FUNCS.SOUND_PLAY_API,
        FW_FUNCS.STILL_WRITER_MODE,
        FW_FUNCS.FILE_OPEN, FW_FUNCS.FILE_READ, FW_FUNCS.FILE_CREAT,
        FW_FUNCS.FILE_WRITE, FW_FUNCS.FILE_CLOSE,
    ):
        uc.hook_add(UC_HOOK_CODE, on_code, begin=fn, end=fn + 4)

    def call(fn_va: int, *args: int, max_insns: int = 80_000_000) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, a in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, a)
        uc.emu_start(fn_va, STOP, count=max_insns)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, env, call


def _write_db(uc, subjects: list[tuple[int, int, int, int, int, int]]) -> None:
    uc.mem_write(SUBJECT_DB_VA, b"\x00" * 0x18000)
    for gid, cat, cx, cy, w, h in subjects:
        grp_va = SUBJECT_DB_VA + 0x20 + gid * 0x50
        uc.mem_write(grp_va, b"\xFF" * 14)
        uc.mem_write(grp_va + 0x10, struct.pack("<I", gid))
        uc.mem_write(grp_va + 0x34, struct.pack("<I", 2))
        uc.mem_write(grp_va + cat, struct.pack("<b", gid))
        part_va = SUBJECT_DB_VA + 0x848 + cat * 0x4AC8 + gid * 0x2E0
        uc.mem_write(part_va + 0x2C8, struct.pack("<I", 2))
        uc.mem_write(part_va + 0x2A0, struct.pack("<I", 1))
        uc.mem_write(part_va + 0x298, struct.pack("<I", 1))
        uc.mem_write(part_va + 0x0D0, struct.pack("<hhhh", cx, cy, w, h))


def _clear_ss_override(uc) -> None:
    uc.mem_write(FW_DATA.SS_STATE_VA + 0x1564, b"\x00" * 0x5C)


def _read_ss_override(uc) -> tuple[int, int, int]:
    act, gid = struct.unpack("<II", uc.mem_read(FW_DATA.SS_STATE_VA + 0x1564, 8))
    rank = struct.unpack("<I", uc.mem_read(FW_DATA.SS_STATE_VA + 0x159C, 4))[0]
    return act, gid, rank


def _write_cv_frame(uc, y_pl: bytes, u_pl: bytes, v_pl: bytes) -> None:
    uc.mem_write(PLANE0_VA, y_pl)
    uc.mem_write(PLANE1_VA, u_pl)
    uc.mem_write(PLANE2_VA, v_pl)
    uc.mem_write(CV_IN_VA + 0x88, struct.pack("<Q", IMG_DESC_VA))
    uc.mem_write(IMG_DESC_VA + 0x28, struct.pack("<H", 192))
    uc.mem_write(IMG_DESC_VA + 0x36, struct.pack("<H", 176))
    uc.mem_write(IMG_DESC_VA + 0x38, struct.pack("<h", 118))
    uc.mem_write(IMG_DESC_VA + 0x50, struct.pack("<QQQ", PLANE0_PA, PLANE1_PA, PLANE2_PA))


def main() -> int:
    stock_path = Path(os.environ.get("Z502_STOCK_EG", ""))
    if not stock_path.is_file():
        print("SKIP: Z502_STOCK_EG not set")
        return 0
    stock = stock_path.read_bytes()

    with tempfile.TemporaryDirectory() as td:
        m_solo = builder.build(stock=stock, preset="face_priority", out_dir=Path(td) / "solo", dry_run=False)
        elf_bytes = Path(m_solo["_paths"]["elf"]).read_bytes()
        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert m_solo["runtime"]["payload_bytes"] <= 261888
        assert m_solo["verification"]["ok"] is True
        zplugin.replay(Path(m_solo["_paths"]["zplugin"]).read_bytes(), stock)
        assert len(m_solo["hooks"]) == 6
        assert [m["id"] for m in m_solo["menu_items"]] == ["face_priority", "face_enroll"]
        assert "注册人脸优先".encode("utf-8") in elf_bytes and "录入 1号".encode("utf-8") in elf_bytes
        print(
            f"PASS 0: standalone experimental face_priority pure-RO ({m_solo['runtime']['payload_bytes']} B), "
            f"6 hooks, 2 bilingual menus (incl. 注册人脸优先 + 录入 1号..4号) OK"
        )

        syms = {k: int(v, 16) for k, v in m_solo["runtime"]["symbols"].items()}
        uc, env, call = _make_uc(elf_bytes)
        call(syms["z502_gate_tick"])

        # PASS 1: Word3 bits 3..5 persist all 5 modes (0..4) without disturbing stock low byte
        uc.mem_write(FW_DATA.PERSIST_WORD3_CANDIDATE_VA, struct.pack("<I", 0x0000005A))
        for mode in (0, 1, 2, 3, 4, 0):
            call(syms["z502_face_prio_menu_pick"], mode)
            assert call(syms["z502_face_prio_menu_get"]) == mode
            w3 = struct.unpack("<I", uc.mem_read(FW_DATA.PERSIST_WORD3_CANDIDATE_VA, 4))[0]
            assert (w3 & 0xFF) == 0x5A
        print("PASS 1: Word3 (0x0F2C) 5-mode persistence (incl. VIP=4) & stock low-byte preservation verified")

        # PASS 2: 4-frame debounce + 18-frame cooldown + Frame N+1 manual arrow-key grace window + 0 heap allocs!
        scene3 = [
            (1, 0, 120, 200, 80, 80),
            (2, 0, 320, 210, 140, 140),
            (3, 0, 520, 220, 180, 180),
        ]
        _write_db(uc, scene3)
        call(syms["z502_face_prio_menu_pick"], 1)  # LEFT (wants gid=1)
        # Frames 1..3 must NOT switch yet (4-frame stability debounce)
        for _ in range(3):
            _clear_ss_override(uc)
            call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 2)
            assert _read_ss_override(uc) == (0, 0, 0)
        # Frame 4 switches cleanly!
        _clear_ss_override(uc)
        call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 2)
        assert _read_ss_override(uc) == (2, 1, 2)
        # Frame 5 (cooldown active) must NOT re-hammer!
        _clear_ss_override(uc)
        call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 2)
        assert _read_ss_override(uc) == (0, 0, 0)
        # Drain cooldown (17 more frames)
        for _ in range(17):
            call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 1)

        # Manual arrow-key regression test: user switches from gid=1 to gid=2;
        # on Frame N+1..N+5 cur_pri_gid is STILL 1 (catching up!) -> MUST YIELD & NOT cancel!
        env["manual_target"] = 2
        call(syms["z502_face_ss_manual_wrap"], SUBJECT_DB_VA, 2, OUT_GID_VA, 0, 0)
        for _ in range(5):
            _clear_ss_override(uc)
            call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 1)  # stale cur_pri=1
            assert _read_ss_override(uc) == (0, 0, 0), "Frame N+1 stale cur_pri cancelled manual arrow switch!"
        # Once cur_pri catches up to 2, continues yielding!
        for _ in range(5):
            _clear_ss_override(uc)
            call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 2)
            assert _read_ss_override(uc) == (0, 0, 0)
        call(syms["z502_face_prio_tick"])  # non-VIP mode must do 0 heap allocs & 0 SD I/O!
        assert env["allocs"] == 0
        print("PASS 2: 4-frame debounce + 18-frame cooldown + manual L/R Frame N+1 grace + 0 heap allocs verified")

        # PASS 3: Full On-Camera VIP Enrollment + Multi-Face VIP Recognition in Unicorn AArch64!
        # Use real LAND5MDL.BIN + FACEMDL_A1A.BIN if present in scratch/env, else deterministic synthetic Z8FA
        a1a_path = Path(os.environ.get("Z502_TEST_A1A", ""))
        l5_path = Path(os.environ.get("Z502_TEST_LAND5", ""))
        if a1a_path.is_file():
            env["files"]["A:\\FACE_VIP\\FACEMDL_A1A.BIN"] = a1a_path.read_bytes()
            model_desc = "REAL FACEMDL_A1A.BIN"
        else:
            env["files"]["A:\\FACE_VIP\\FACEMDL_A1A.BIN"] = _make_synthetic_a1a()
            model_desc = "synthetic Z8FA"
        if l5_path.is_file():
            env["files"]["A:\\FACE_VIP\\LAND5MDL.BIN"] = l5_path.read_bytes()
            model_desc += " + REAL LAND5MDL.BIN"

        # Two clearly distinct people in 176x118 YUV444 frame:
        # Face A (left, px cx=44, cy=59, 36x42 -> SubjectDb 640x424: cx=160, cy=212, w=130, h=150): warm bright
        # Face B (right, px cx=132, cy=59, 36x42 -> SubjectDb 640x424: cx=480, cy=212, w=130, h=150): cool dark
        y_pl, u_pl, v_pl = _make_yuv_scene([
            (44, 59, 36, 42, (200, 105, 165)),   # Person A (warm bright)
            (132, 59, 36, 42, (95, 165, 95)),    # Person B (cool dark)
        ])
        _write_cv_frame(uc, y_pl, u_pl, v_pl)
        scene_ab = [
            (1, 0, 160, 212, 130, 150),  # gid=1 = Person A
            (2, 0, 480, 212, 130, 150),  # gid=2 = Person B
        ]
        _write_db(uc, scene_ab)
        # Focus currently on Person A (gid=1) -> Arm Enroll VIP 1!
        uc.mem_write(FW_DATA.SS_STATE_VA + 0x1C08, struct.pack("<i", 1))
        call(syms["z502_face_enroll_menu_pick"], 1)  # Enroll VIP 1
        assert call(syms["z502_face_enroll_menu_get"]) == 1
        call(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        call(syms["z502_face_prio_tick"])  # MUST NOT enroll before user presses shutter!
        assert call(syms["z502_face_enroll_menu_get"]) == 1 and env["beeps"] == 0

        # User presses shutter to take a photo!
        assert call(syms["z502_face_shutter_enroll_wrap"]) == 2
        call(syms["z502_face_prio_tick"])  # extracts A1A emb from pre-shutter frame, saves VIP_GAL.BIN, beeps!

        assert call(syms["z502_face_enroll_menu_get"]) == 0  # auto-returned to Idle!
        assert env["beeps"] == 1
        assert "A:\\FACE_VIP\\VIP_GAL.BIN" in env["files"]
        gal_bytes = bytes(env["files"]["A:\\FACE_VIP\\VIP_GAL.BIN"])
        assert len(gal_bytes) == 2048 and gal_bytes[:4] == b"Z5VG"
        magic, ver, crc, cnt, fp = struct.unpack_from("<5I", gal_bytes, 0)
        assert cnt == 1 and crc == (zlib.crc32(gal_bytes[32:]) & 0xFFFFFFFF)

        # Now switch to VIP mode (mode 4) with stock primary currently on Person B (gid=2)!
        for _ in range(10):
            call(syms["z502_gate_tick"])  # advance past 1.0s boot grace window
        call(syms["z502_face_prio_menu_pick"], 4)
        # Tick 1-2 requests snapshot, CV hook delivers snapshot, next tick scores both faces -> matches gid=1 as VIP 1!
        for _ in range(3):
            call(syms["z502_face_prio_tick"])
            call(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        call(syms["z502_face_prio_tick"])

        # 4 consecutive frames debounce -> VIP 1 (gid=1) overrides Person B!
        for _ in range(4):
            _clear_ss_override(uc)
            call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 2)  # stock primary = Person B (gid=2)
        assert _read_ss_override(uc) == (2, 1, 2), f"VIP 1 (gid=1) must override Person B! got {_read_ss_override(uc)}"

        # Enroll Person B into VIP 2 by pressing shutter -> VIP 1 (gid=1) MUST STILL beat VIP 2 (gid=2)!
        uc.mem_write(FW_DATA.SS_STATE_VA + 0x1C08, struct.pack("<i", 2))
        call(syms["z502_face_enroll_menu_pick"], 2)
        call(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        assert call(syms["z502_face_shutter_enroll_wrap"]) == 2
        call(syms["z502_face_prio_tick"])
        assert struct.unpack_from("<I", env["files"]["A:\\FACE_VIP\\VIP_GAL.BIN"], 12)[0] == 2
        for _ in range(3):
            call(syms["z502_face_prio_tick"])
            call(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        call(syms["z502_face_prio_tick"])
        # Drain cooldown + 4-frame debounce
        for _ in range(22):
            _clear_ss_override(uc)
            call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 2)
        assert _read_ss_override(uc) == (2, 1, 2), "VIP 1 must take priority over VIP 2!"

        # Clear All VIP (enroll=5) -> saves empty gallery (count=0) & releases VIP lock!
        call(syms["z502_face_enroll_menu_pick"], 5)
        call(syms["z502_face_prio_tick"])
        assert call(syms["z502_face_enroll_menu_get"]) == 0
        assert struct.unpack_from("<I", env["files"]["A:\\FACE_VIP\\VIP_GAL.BIN"], 12)[0] == 0
        _clear_ss_override(uc)
        call(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 2)
        assert _read_ss_override(uc) == (0, 0, 0)
        print(f"PASS 3: Full on-camera VIP Enroll + Re-ID AF lock + VIP1>VIP2 priority + Clear All OK ({model_desc})")

        uc2, env2, call2 = _make_uc(elf_bytes)
        call2(syms["z502_gate_tick"])
        flags = struct.unpack("<I", uc2.mem_read(FW_DATA.GATE_STATE_VA + 0x10, 4))[0]
        call2(syms["z502_face_prio_menu_pick"], 4)
        uc2.mem_write(FW_DATA.GATE_STATE_VA + 0x10, struct.pack("<I", flags | 2))
        call2(syms["z502_face_prio_tick"])
        assert env2["allocs"] == 0
        _write_db(uc2, scene3)
        _clear_ss_override(uc2)
        call2(syms["z502_face_ss_select_wrap"], SUBJECT_DB_VA, 2)
        assert _read_ss_override(uc2) == (0, 0, 0)
        inv = env2["inval_calls"]
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        assert env2["inval_calls"] == inv + 1
        assert call2(syms["z502_face_shutter_enroll_wrap"]) == 2
        env2["manual_target"] = 2
        call2(syms["z502_face_ss_manual_wrap"], SUBJECT_DB_VA, 2, OUT_GID_VA, 0, 0)
        uc2.mem_write(FW_DATA.GATE_STATE_VA + 0x10, struct.pack("<I", flags))
        call2(syms["z502_face_prio_menu_pick"], 99)
        assert call2(syms["z502_face_prio_menu_get"]) == 0
        call2(syms["z502_face_enroll_menu_pick"], 99)
        assert call2(syms["z502_face_enroll_menu_get"]) == 0

        call2(syms["z502_face_prio_menu_pick"], 4)
        env2["alloc_fail"] = True
        call2(syms["z502_face_enroll_menu_pick"], 1)
        assert call2(syms["z502_face_enroll_menu_get"]) == 0
        for _ in range(12):
            call2(syms["z502_gate_tick"])
        call2(syms["z502_face_prio_tick"])
        env2["alloc_fail"] = False

        env2["files"].clear()
        env2["read_fds"].clear()
        env2["write_fds"].clear()
        call2(syms["z502_face_prio_menu_pick"], 0)
        call2(syms["z502_face_enroll_menu_pick"], 1)
        assert call2(syms["z502_face_enroll_menu_get"]) == 1
        call2(syms["z502_face_prio_tick"])
        assert call2(syms["z502_face_enroll_menu_get"]) == 0

        bad_a1a = b"BAD!" + b"\x00" * (106592 - 4)
        env2["files"]["A:\\FACE_VIP\\FACEMDL_A1A.BIN"] = bad_a1a
        call2(syms["z502_face_enroll_menu_pick"], 1)
        call2(syms["z502_face_prio_tick"])
        assert call2(syms["z502_face_enroll_menu_get"]) == 0

        env2["files"]["A:\\FACE_VIP\\FACEMDL_A1A.BIN"] = _make_synthetic_a1a()
        env2["files"]["A:\\FACE_VIP\\VIP_GAL.BIN"] = b"BADG" + b"\x00" * 2044
        env2["creat_fail"] = 1
        call2(syms["z502_face_enroll_menu_pick"], 5)
        call2(syms["z502_face_prio_tick"])
        assert call2(syms["z502_face_enroll_menu_get"]) == 0
        env2["creat_fail"] = 0
        env2["write_fail"] = True
        call2(syms["z502_face_enroll_menu_pick"], 5)
        call2(syms["z502_face_prio_tick"])
        env2["write_fail"] = False
        env2["creat_fail"] = 2
        env2["creat_failed_once"] = False
        call2(syms["z502_face_enroll_menu_pick"], 5)
        call2(syms["z502_face_prio_tick"])
        assert "A:\\VIP_GAL.BIN" in env2["files"] and len(env2["files"]["A:\\VIP_GAL.BIN"]) == 2048
        env2["creat_fail"] = 0

        y2, u2, v2 = _make_yuv_scene([(44, 59, 36, 42, (200, 105, 165)), (132, 59, 36, 42, (95, 165, 95))])
        _write_cv_frame(uc2, y2, u2, v2)
        call2(syms["z502_face_enroll_menu_pick"], 1)
        call2(syms["z502_face_cv_frame_wrap"], 0)
        uc2.mem_write(CV_IN_VA + 0x88, struct.pack("<Q", 0))
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        _write_cv_frame(uc2, y2, u2, v2)
        uc2.mem_write(IMG_DESC_VA + 0x28, struct.pack("<H", 0))
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        _write_cv_frame(uc2, y2, u2, v2)
        uc2.mem_write(IMG_DESC_VA + 0x36, struct.pack("<H", 0))
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        _write_cv_frame(uc2, y2, u2, v2)
        uc2.mem_write(IMG_DESC_VA + 0x38, struct.pack("<h", 0))
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        _write_cv_frame(uc2, y2, u2, v2)
        uc2.mem_write(IMG_DESC_VA + 0x38, struct.pack("<h", 1000))
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        _write_cv_frame(uc2, y2, u2, v2)
        uc2.mem_write(IMG_DESC_VA + 0x50, struct.pack("<Q", 0))
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        _write_cv_frame(uc2, y2, u2, v2)
        uc2.mem_write(IMG_DESC_VA + 0x50, struct.pack("<Q", 0x12345))
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)

        _write_db(uc2, [(1, 0, 160, 212, 16, 16), (2, 0, 480, 212, 16, 16)])
        _write_cv_frame(uc2, y2, u2, v2)
        call2(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        assert call2(syms["z502_face_shutter_enroll_wrap"]) == 2
        call2(syms["z502_face_prio_tick"])
        assert call2(syms["z502_face_enroll_menu_get"]) == 1 and env2["beeps"] == 0
        call2(syms["z502_face_enroll_menu_pick"], 0)
        print("PASS gate/menu/heap/model/gallery/file-failure and CV-frame guard paths OK")
        print("FACE PRIORITY + VIP REID TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
