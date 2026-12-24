#!/usr/bin/env python3
"""Unicorn & build tests for Z50II C1.03 Multi-Face Priority AF & Live CV Probe (face_priority).

Verifies:
  0. Both `face_priority` and 8-in-1 `combo` presets build pure-RO (.data=0, .bss=0),
     patch Hook A1 (0x40FB8EB8 -> 0x40FC666C) + CV Frame tap (0x40FB8E20 -> 0x40FB8CE0),
     register bilingual Photo Menu (0x01A -> 0x0BC) items (`人脸优先` + `导出测试图`),
     and replay cleanly through zplugin.
  1. Word3 (0x0F2C @ 0x0A03E6A248) bits 3..5 persist modes 0..3 without disturbing
     video_bitrate (bits 0..2) or stock low byte.
  2. Hook A1 (`z502_face_commit_sel_wrap`) multi-face priority promotion across 3 human
     subjects in SubjectDb + SelectionList:
       - OFF: stock primary untouched.
       - LEFT: leftmost face promoted to rank=2, stock primary demoted to winner's old rank.
       - RIGHT: rightmost face promoted to rank=2.
       - LARGEST: largest area face promoted to rank=2 (preserves rank==2 <= 1, rank==1 <= 2).
  3. Safety guards: manual L/R multi-selector override (SS_STATE+0x159C == 2), non-human
     subjects (Animal cat=6 / Vehicle cat=8), and gate FLAG_DISABLED pass through untouched.
  4. One-shot live CV frame probe lifecycle:
       - Idle: zero heap allocs on `z502_face_cv_frame_wrap`, calls stock 0x40FB8CE0.
       - Armed via `z502_face_probe_menu_pick(1)`: records top-2 face boxes on Hook A1,
         snapshots 3 planes via PA_TO_VA on CV frame hook, writes `A:\\FACE_PROBE.BIN` on
         10 Hz `z502_face_prio_tick` with exact `ZFP1` header + 3 planes, and auto-disarms.
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000

WORK_BASE = 0x70000000
COMMIT_CTX_VA = WORK_BASE + 0x0000
CV_IN_VA = WORK_BASE + 0x0200
IMG_DESC_VA = WORK_BASE + 0x0400
PLANE0_VA = WORK_BASE + 0x1000
PLANE1_VA = WORK_BASE + 0x2000
PLANE2_VA = WORK_BASE + 0x3000
PLANE0_PA = 0x80001000
PLANE1_PA = 0x80002000
PLANE2_PA = 0x80003000

SUBJECT_DB_VA = 0x0A05000000
HEAP_BASE = 0x0A06000000
ANC_BUF_VA = 0x0A0340D400  # inside TEXT_INIT buffer region (unaligned test: +2)


def _read_cstr(uc, va: int, limit: int = 128) -> str:
    raw = bytes(uc.mem_read(va, limit))
    nul = raw.find(b"\x00")
    return raw[:nul if nul >= 0 else limit].decode("ascii", errors="replace")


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

    # Stub pages for firmware APIs + STOP
    stub_pages = {
        FW_FUNCS.HEAP_ALLOC & ~0xFFF,
        FW_FUNCS.DCACHE_CLEAN & ~0xFFF,
        FW_FUNCS.FILE_CREAT & ~0xFFF,
        FW_FUNCS.FILE_WRITE & ~0xFFF,
        FW_FUNCS.FILE_CLOSE & ~0xFFF,
        FW_FUNCS.PA_TO_VA & ~0xFFF,
        FW_FUNCS.CV_FRAME_INVAL & ~0xFFF,
        FW_FUNCS.CV_GET_SUBJECT_DB & ~0xFFF,
        FW_FUNCS.CV_COMMIT_SELECTION & ~0xFFF,
        STOP & ~0xFFF,
    }
    for pg in sorted(stub_pages):
        uc.mem_map(pg, 0x1000)
        uc.mem_write(pg, b"\xC0\x03\x5F\xD6" * 0x400)

    # RAM maps
    for base, sz in (
        (0x0A03401000, 0x10000),  # STYLE_WORDS + GATE_STATE + ANC_BUF_VA
        (0x0A03CF3000, 0x4000),   # CV_SVC_STATE + CV_SELECTION_LIST + SUBJECT_DB_PTR
        (0x0A03E6A000, 0x1000),   # Word1/Word2/Word3
        (0x0A049CC000, 0x3000),   # SS_STATE (+0x159C)
        (SUBJECT_DB_VA, 0x80000), # SubjectDb (groups + 14 banks)
        (HEAP_BASE, 0x100000),    # 1 MiB heap for 768 KiB probe buffer
        (0x60000000, 0x10000),    # stack
        (WORK_BASE, 0x10000),     # work buffers + mock CV planes
    ):
        uc.mem_map(base, sz)

    # Populate STYLE_WORDS[0x129].buf = ANC_BUF_VA + 2 (intentionally unaligned to test rounding)
    uc.mem_write(
        FW_DATA.STYLE_WORDS_VA + FW_DATA.FACE_PRIO_ANCHOR_TEXT_SLOT * 24 + 8,
        struct.pack("<Q", ANC_BUF_VA + 2),
    )
    uc.mem_write(FW_DATA.SUBJECT_DB_PTR_VA, struct.pack("<Q", SUBJECT_DB_VA))

    pa_map = {
        PLANE0_PA: PLANE0_VA,
        PLANE1_PA: PLANE1_VA,
        PLANE2_PA: PLANE2_VA,
    }
    env: dict = {
        "allocs": 0,
        "heap_ptr": HEAP_BASE,
        "inval_calls": 0,
        "commit_calls": 0,
        "dcache_cleans": 0,
        "files": {},
        "open_fds": {},
        "next_fd": 30,
    }

    def on_code(u, addr, _sz, _ud):
        if addr == FW_FUNCS.HEAP_ALLOC:
            sz = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            ptr = env["heap_ptr"]
            env["heap_ptr"] = (ptr + sz + 63) & ~63
            env["allocs"] += 1
            u.reg_write(UC_ARM64_REG_X0, ptr)
        elif addr == FW_FUNCS.DCACHE_CLEAN:
            env["dcache_cleans"] += 1
        elif addr == FW_FUNCS.PA_TO_VA:
            pa = u.reg_read(UC_ARM64_REG_X0)
            u.reg_write(UC_ARM64_REG_X0, pa_map.get(pa, 0))
        elif addr == FW_FUNCS.CV_FRAME_INVAL:
            env["inval_calls"] += 1
        elif addr == FW_FUNCS.CV_GET_SUBJECT_DB:
            u.reg_write(UC_ARM64_REG_X0, SUBJECT_DB_VA)
        elif addr == FW_FUNCS.CV_COMMIT_SELECTION:
            env["commit_calls"] += 1
        elif addr == FW_FUNCS.FILE_CREAT:
            path = _read_cstr(u, u.reg_read(UC_ARM64_REG_X0))
            fd = env["next_fd"]
            env["next_fd"] += 1
            env["open_fds"][fd] = path
            env["files"][path] = bytearray()
            u.reg_write(UC_ARM64_REG_X0, fd)
        elif addr == FW_FUNCS.FILE_WRITE:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            src = u.reg_read(UC_ARM64_REG_X1)
            n = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            act_ptr = u.reg_read(UC_ARM64_REG_X3)
            data = bytes(u.mem_read(src, n))
            env["files"][env["open_fds"][fd]].extend(data)
            if act_ptr:
                u.mem_write(act_ptr, struct.pack("<I", n))
            u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_CLOSE:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            env["open_fds"].pop(fd, None)
            u.reg_write(UC_ARM64_REG_X0, 0)
        else:
            return
        u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    for fn in (
        FW_FUNCS.HEAP_ALLOC, FW_FUNCS.DCACHE_CLEAN, FW_FUNCS.PA_TO_VA,
        FW_FUNCS.CV_FRAME_INVAL, FW_FUNCS.CV_GET_SUBJECT_DB, FW_FUNCS.CV_COMMIT_SELECTION,
        FW_FUNCS.FILE_CREAT, FW_FUNCS.FILE_WRITE, FW_FUNCS.FILE_CLOSE,
    ):
        uc.hook_add(UC_HOOK_CODE, on_code, begin=fn, end=fn + 4)

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, a in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, a)
        uc.emu_start(fn_va, STOP, count=2_000_000)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, env, call


def _write_scene(uc, subjects: list[tuple[int, int, int, int, int, int, int]]) -> None:
    """Populate SubjectDb + SelectionList + commit_ctx.

    subjects: list of (gid, cat, rank, cx, cy, w, h)
    """
    uc.mem_write(SUBJECT_DB_VA, b"\x00" * 0x10000)
    uc.mem_write(FW_DATA.CV_SELECTION_LIST_VA, b"\x00" * 0xC00)
    uc.mem_write(COMMIT_CTX_VA + 0x38, struct.pack("<Q", FW_DATA.CV_SELECTION_LIST_VA))
    uc.mem_write(FW_DATA.CV_SELECTION_LIST_VA + 0x00, struct.pack("<i", len(subjects)))

    for i, (gid, cat, rank, cx, cy, w, h) in enumerate(subjects):
        ent_va = FW_DATA.CV_SELECTION_LIST_VA + 4 + i * 0x5C
        uc.mem_write(ent_va + 0x00, struct.pack("<I", 2))       # action_mode = existing
        uc.mem_write(ent_va + 0x04, struct.pack("<i", gid))
        uc.mem_write(ent_va + 0x08, struct.pack("<hhhh", cx, cy, w, h))
        uc.mem_write(ent_va + 0x30, struct.pack("<i", cat))
        uc.mem_write(ent_va + 0x38, struct.pack("<I", rank))

        # Populate SubjectDb group + FaceInd part (cat 0) for human subjects
        grp_va = SUBJECT_DB_VA + 0x20 + gid * 0x50
        uc.mem_write(grp_va, b"\xFF" * 14)
        uc.mem_write(grp_va + 0x34, struct.pack("<I", 2))       # ACTIVE
        part_cat = 0 if cat in (0, 1, 2, 4, 5) else cat
        uc.mem_write(grp_va + part_cat, struct.pack("<b", gid))
        part_va = SUBJECT_DB_VA + 0x848 + part_cat * 0x4AC8 + gid * 0x2E0
        uc.mem_write(part_va + 0x2C8, struct.pack("<I", 2))     # ACTIVE
        uc.mem_write(part_va + 0x2A0, struct.pack("<I", 1))     # pos_src_mode = det (+0xD0)
        uc.mem_write(part_va + 0x298, struct.pack("<I", 1))     # size_src_mode = det (+0xD4)
        uc.mem_write(part_va + 0x0D0, struct.pack("<hhhh", cx, cy, w, h))


def _read_ranks(uc, count: int) -> list[int]:
    ranks = []
    for i in range(count):
        ent_va = FW_DATA.CV_SELECTION_LIST_VA + 4 + i * 0x5C
        ranks.append(struct.unpack("<I", uc.mem_read(ent_va + 0x38, 4))[0])
    return ranks


def main() -> int:
    stock_path = Path(os.environ.get("Z502_STOCK_EG", ""))
    if not stock_path.is_file():
        print("SKIP: Z502_STOCK_EG not set")
        return 0
    stock = stock_path.read_bytes()

    with tempfile.TemporaryDirectory() as td:
        m_solo = builder.build(stock=stock, preset="face_priority", out_dir=Path(td) / "solo", dry_run=False)
        assert not parse_sections(Path(m_solo["_paths"]["elf"]).read_bytes(), wanted=(".data", ".bss"))
        assert m_solo["verification"]["ok"] is True
        zplugin.replay(Path(m_solo["_paths"]["zplugin"]).read_bytes(), stock)

        m_combo = builder.build(stock=stock, preset="combo", out_dir=Path(td) / "combo", dry_run=False)
        elf_bytes = Path(m_combo["_paths"]["elf"]).read_bytes()
        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert m_combo["runtime"]["payload_bytes"] <= 261888
        assert m_combo["verification"]["ok"] is True
        zplugin.replay(Path(m_combo["_paths"]["zplugin"]).read_bytes(), stock)
        assert len(m_combo["hooks"]) == 27
        assert [m["id"] for m in m_combo["menu_items"]] == [
            "shutter_sound", "shutter_sd_more", "shutter_volume",
            "raw_precapture", "raw_precap_burst", "battery_pct",
            "ai_bird", "ai_other", "face_priority", "face_probe",
            "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert "人脸优先".encode("utf-8") in elf_bytes and "导出测试图".encode("utf-8") in elf_bytes
        print(
            f"PASS 0: face_priority + 8-in-1 combo pure-RO ({m_combo['runtime']['payload_bytes']} B), "
            f"27 hooks, 13 bilingual menus (incl. 人脸优先 + 导出测试图), zplugin replay OK"
        )

        syms = {k: int(v, 16) for k, v in m_combo["runtime"]["symbols"].items()}
        uc, env, call = _make_uc(elf_bytes)
        call(syms["z502_gate_tick"])

        # PASS 1: Word3 bits 3..5 persistence without disturbing video_bitrate (bits 0..2) or low byte
        uc.mem_write(FW_DATA.PERSIST_WORD3_CANDIDATE_VA, struct.pack("<I", 0x0000005A))
        call(syms["z502_video_bitrate_menu_pick"], 4)  # 1.5x in bits 0..2
        for mode in (0, 1, 2, 3, 0):
            call(syms["z502_face_prio_menu_pick"], mode)
            assert call(syms["z502_face_prio_menu_get"]) == mode
            assert call(syms["z502_video_bitrate_menu_get"]) == 4
            w3 = struct.unpack("<I", uc.mem_read(FW_DATA.PERSIST_WORD3_CANDIDATE_VA, 4))[0]
            assert (w3 & 0xFF) == 0x5A
        print("PASS 1: Word3 (0x0F2C) bits 3..5 persist 0..3 with zero collision against video_bitrate/stock byte")

        # PASS 2: Hook A1 promotion across 3 human subjects
        # Entry 0 (Left):  gid=1, cat=0 FaceInd, rank=1 (SEC),  cx=120, 80x80   (area 6400)
        # Entry 1 (Mid):   gid=2, cat=4 LEyeInd, rank=2 (PRI),  cx=320, 140x140 (area 19600, stock primary)
        # Entry 2 (Right): gid=3, cat=0 FaceInd, rank=0 (CAND), cx=520, 180x180 (area 32400, largest!)
        scene3 = [
            (1, 0, 1, 120, 200, 80, 80),
            (2, 4, 2, 320, 210, 140, 140),
            (3, 0, 0, 520, 220, 180, 180),
        ]
        # Mode 0 (OFF): unchanged
        call(syms["z502_face_prio_menu_pick"], 0)
        _write_scene(uc, scene3)
        call(syms["z502_face_commit_sel_wrap"], COMMIT_CTX_VA)
        assert _read_ranks(uc, 3) == [1, 2, 0]

        # Mode 1 (LEFT): Entry 0 promoted to 2, Entry 1 demoted to 1 (invariant preserved!)
        call(syms["z502_face_prio_menu_pick"], 1)
        _write_scene(uc, scene3)
        call(syms["z502_face_commit_sel_wrap"], COMMIT_CTX_VA)
        ranks = _read_ranks(uc, 3)
        assert ranks == [2, 1, 0] and ranks.count(2) == 1 and ranks.count(1) <= 2

        # Mode 2 (RIGHT): Entry 2 promoted to 2, Entry 1 demoted to 0
        call(syms["z502_face_prio_menu_pick"], 2)
        _write_scene(uc, scene3)
        call(syms["z502_face_commit_sel_wrap"], COMMIT_CTX_VA)
        ranks = _read_ranks(uc, 3)
        assert ranks == [1, 0, 2] and ranks.count(2) == 1 and ranks.count(1) <= 2

        # Mode 3 (LARGEST): Entry 2 (180x180) promoted to 2, Entry 1 demoted to 0
        call(syms["z502_face_prio_menu_pick"], 3)
        _write_scene(uc, scene3)
        call(syms["z502_face_commit_sel_wrap"], COMMIT_CTX_VA)
        ranks = _read_ranks(uc, 3)
        assert ranks == [1, 0, 2] and ranks.count(2) == 1 and ranks.count(1) <= 2
        assert env["allocs"] == 0, "Normal priority AF must allocate 0 bytes on heap!"
        print("PASS 2: Hook A1 Left/Right/Largest promotion + rank invariants + 0 heap allocs verified")

        # PASS 3: Guards — manual L/R override, non-human subjects, gate FLAG_DISABLED
        call(syms["z502_face_prio_menu_pick"], 1)  # LEFT
        uc.mem_write(FW_DATA.SS_STATE_VA + 0x159C, struct.pack("<I", 2))  # manual L/R switch!
        _write_scene(uc, scene3)
        call(syms["z502_face_commit_sel_wrap"], COMMIT_CTX_VA)
        assert _read_ranks(uc, 3) == [1, 2, 0]
        uc.mem_write(FW_DATA.SS_STATE_VA + 0x159C, struct.pack("<I", 0))

        # Non-human (Animal cat=6 & Vehicle cat=8): untouched
        _write_scene(uc, [(1, 6, 1, 100, 200, 90, 90), (2, 8, 2, 500, 200, 90, 90)])
        call(syms["z502_face_commit_sel_wrap"], COMMIT_CTX_VA)
        assert _read_ranks(uc, 2) == [1, 2]

        # Gate FLAG_DISABLED (+0x10 bit 1): untouched
        fl = struct.unpack("<I", uc.mem_read(FW_DATA.GATE_STATE_VA + 0x10, 4))[0]
        uc.mem_write(FW_DATA.GATE_STATE_VA + 0x10, struct.pack("<I", fl | 2))
        _write_scene(uc, scene3)
        call(syms["z502_face_commit_sel_wrap"], COMMIT_CTX_VA)
        assert _read_ranks(uc, 3) == [1, 2, 0]
        uc.mem_write(FW_DATA.GATE_STATE_VA + 0x10, struct.pack("<I", fl))
        print("PASS 3: Manual L/R override, non-human passthrough, and gate-disabled guards verified")

        # PASS 4: One-shot live CV 3-plane frame probe lifecycle
        stride, height = 64, 32
        plen = stride * height
        p0 = bytes((i & 0xFF) for i in range(plen))
        p1 = bytes(((i * 3 + 17) & 0xFF) for i in range(plen))
        p2 = bytes(((i * 7 + 91) & 0xFF) for i in range(plen))
        uc.mem_write(PLANE0_VA, p0)
        uc.mem_write(PLANE1_VA, p1)
        uc.mem_write(PLANE2_VA, p2)

        uc.mem_write(CV_IN_VA + 0x88, struct.pack("<Q", IMG_DESC_VA))
        uc.mem_write(IMG_DESC_VA + 0x00, struct.pack("<I", 0x12345678))
        uc.mem_write(IMG_DESC_VA + 0x20, struct.pack("<II", 0x00200040, 0xABCD0001))
        uc.mem_write(IMG_DESC_VA + 0x28, struct.pack("<H", stride))
        uc.mem_write(IMG_DESC_VA + 0x34, struct.pack("<I", 0x00000003))
        uc.mem_write(IMG_DESC_VA + 0x38, struct.pack("<h", height))
        uc.mem_write(IMG_DESC_VA + 0x50, struct.pack("<QQQ", PLANE0_PA, PLANE1_PA, PLANE2_PA))

        # Idle: CV frame hook calls stock 0x40FB8CE0 and allocates nothing
        assert call(syms["z502_face_probe_menu_get"]) == 0
        call(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        assert env["inval_calls"] == 1 and env["allocs"] == 0 and not env["files"]

        # Arm probe via menu -> Hook A1 records top-2 face boxes -> CV hook snapshots 3 planes -> tick dumps file
        call(syms["z502_face_probe_menu_pick"], 1)
        assert call(syms["z502_face_probe_menu_get"]) == 1 and env["allocs"] == 1
        _write_scene(uc, scene3)
        call(syms["z502_face_commit_sel_wrap"], COMMIT_CTX_VA)
        call(syms["z502_face_cv_frame_wrap"], CV_IN_VA)
        assert env["inval_calls"] == 2
        call(syms["z502_face_prio_tick"])

        assert call(syms["z502_face_probe_menu_get"]) == 0  # auto-disarmed!
        assert "A:\\FACE_PROBE.BIN" in env["files"]
        blob = bytes(env["files"]["A:\\FACE_PROBE.BIN"])
        assert len(blob) == 48 + 3 * plen
        magic, out_s, out_h, out_plen, n_faces = struct.unpack_from("<IHhII", blob, 0)
        f0 = struct.unpack_from("<4h", blob, 16)
        f1 = struct.unpack_from("<4h", blob, 24)
        rf, rm, rm2, rm3 = struct.unpack_from("<4I", blob, 32)
        assert (magic, out_s, out_h, out_plen, n_faces) == (0x3150465A, stride, height, plen, 2)
        assert f0 == (120, 200, 80, 80) and f1 == (320, 210, 140, 140)
        assert (rf, rm, rm2, rm3) == (0x12345678, 0x00200040, 0xABCD0001, 0x00000003)
        assert blob[48 : 48 + plen] == p0
        assert blob[48 + plen : 48 + 2 * plen] == p1
        assert blob[48 + 2 * plen : 48 + 3 * plen] == p2
        assert env["dcache_cleans"] == 4
        print(f"PASS 4: Live CV frame probe wrote exact A:\\FACE_PROBE.BIN ({len(blob)} B, ZFP1 + 3 planes) & auto-disarmed")
        print("FACE PRIORITY TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
