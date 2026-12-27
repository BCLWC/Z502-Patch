#!/usr/bin/env python3
"""Unicorn & build tests for Z50II C1.03 EXPEED 7 AI model hot-switch (ai_models).

Verifies:
  0. Both `ai_models` and `combo` presets build pure-RO (.data=0, .bss=0), fit in the
     256 KiB cave, register bilingual Photo menus (`Bird AF Model` / `鸟类检测模型` &
     `Other AF Models` / `其他检测模型`), and replay cleanly through zplugin.
  1. Fail-closed readiness & descriptor checks: load_cnt < 15 -> no SD I/O, no pool writes;
     bad pool_base / desc / slot_hdr -> rejected cleanly with error recorded.
  2. Live hot-switch (Z8M1 from A:\\AI_MODELS\\ for Bird V4 + raw PCNNP fallback from A:\\
     for Animal 740): MTX_IPUSVC lock/unlock, balanced heap alloc/free, exact payload bytes
     written to live pool slot, DCACHE_CLEAN called, steady-state tick does zero SD I/O.
  3. Fail-closed rejection (missing file, bad CRC, cmd-head mismatch) leaves pool intact and
     reverts live menu pick back to Stock; explicit Stock pick restores immutable ROM payload.
  4. Warm-boot auto-apply from Word2 (0x0F20 bits 2..7) without disturbing high_speed_raw_burst
     (bits 0..1), plus MTX_IPUSVC busy retry behavior.
"""
from __future__ import annotations

import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000

AI_STATE_VA = 0x0A0340BFF0
GATE_STATE_VA = 0x0A0340BF28
MENU_FLAGS_VA = 0x0A0340BFD4
WORD2_VA = 0x0A03E6A218
WORD4_VA = 0x0A03E6A3D4

IPU_POOL_BASE_PTR_VA = 0x0A02F9B8B8
IPU_DESC_PTR_VA = 0x0A02F9B938
IPU_LOAD_CNT_VA = 0x0A02F9B940
IPU_MTX_SVC_VA = 0x0A02F98B88
IPU_POOL_BYTES = 0x0134C000

FN_HEAP_ALLOC = 0x40D31130
FN_HEAP_FREE = 0x40D31170
FN_FILE_OPEN = 0x402E2C60
FN_FILE_READ = 0x402E2D60
FN_FILE_CLOSE = 0x402E2CC0
FN_DIR_OPEN = 0x402E5F4C
FN_DIR_NEXT = 0x402E5FFC
FN_DIR_CLOSE = 0x402E604C
DIR_END = 0x80000030
FN_DCACHE_CLEAN = 0x40D306F0
FN_OS_MTX_UNLOCK = 0x40D31388
FN_OS_MTX_TIMEDLOCK = 0x40D313C0
FN_OS_SLEEP_MS = 0x40D32374
FN_UI_LANGUAGE = 0x40336F60

MOCK_POOL_VA = 0x0A00200000
MOCK_DESC_VA = MOCK_POOL_VA + 0x7E0000
MOCK_ENT_TBL_VA = MOCK_DESC_VA + 0x9D0
MOCK_PCNNP_OFF = 0xAEC000  # exact Z50II C1.03 stock offset -> layout_end = 0x134C000!
MOCK_HEAP_BASE = 0x61000000

# Stock ROM specs (matching ai_models.c & byte-verified Z50II C1.03 EG)
SPECS = {
    "bird":     (744, 0x42340000, 0xB0, 0x178E2E, 0xD6A044D5, 0x560000, 0x180000),
    "animal":   (740, 0x42220000, 0xB0, 0x11C944, 0x2ECEB8FC, 0x1C0000, 0x120000),
    "airplane": (754, 0x425E0000, 0xB0, 0x1781C6, 0xA00B1350, 0x6E0000, 0x180000),
    "people":   (700, 0x42030000, 0xF0, 0x13D9EC, 0xC571F75A, 0x000000, 0x140000),
    "vehicle":  (750, 0x424C0000, 0xB0, 0x113E7E, 0xBA00C504, 0x2E0000, 0x120000),
}

# GF(2) CRC32 inverse helper: forge last 4 bytes so zlib.crc32(buf) == target_crc
_CRC_POLY_REV = 0xEDB88320


def _forge_crc32(prefix: bytes, target_crc: int) -> bytes:
    """Append 4 bytes to `prefix` so that (zlib.crc32(out) & 0xFFFFFFFF) == target_crc."""
    cur = (zlib.crc32(prefix) & 0xFFFFFFFF) ^ 0xFFFFFFFF
    want = (target_crc & 0xFFFFFFFF) ^ 0xFFFFFFFF
    # Reverse 32 steps of reflected CRC32 to find the 4-byte suffix
    reg = want
    for _ in range(32):
        if reg & 0x80000000:
            reg = ((reg ^ _CRC_POLY_REV) << 1) | 1
        else:
            reg = reg << 1
        reg &= 0xFFFFFFFF
    patch = reg ^ cur
    out = prefix + struct.pack("<I", patch)
    assert (zlib.crc32(out) & 0xFFFFFFFF) == (target_crc & 0xFFFFFFFF)
    return out


def _make_pcnnp_hdr(hoff: int, plen: int) -> bytes:
    h = bytearray(hoff)
    h[0:8] = b"PCNNP\x00\x00\x00"
    struct.pack_into("<QQQ", h, 0x18, hoff, plen, ((hoff + plen + 0xF) & ~0xF))
    return bytes(h)


def _make_z8m1(hoff: int, plen: int, ver: int, payload: bytes) -> bytes:
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    hdr = bytearray(0x40)
    struct.pack_into("<I", hdr, 0x00, 0x314D385A)  # "Z8M1"
    struct.pack_into("<I", hdr, 0x04, 1)           # version 1
    struct.pack_into("<I", hdr, 0x10, plen)
    struct.pack_into("<I", hdr, 0x14, crc)
    struct.pack_into("<I", hdr, 0x1C, hoff)
    struct.pack_into("<I", hdr, 0x20, ver)
    struct.pack_into("<I", hdr, 0x3C, zlib.crc32(hdr[:0x3C]) & 0xFFFFFFFF)
    return bytes(hdr) + payload


def _read_cstr(uc, va: int, limit: int = 128) -> str:
    raw = bytes(uc.mem_read(va, limit))
    nul = raw.find(b"\x00")
    return raw[:nul if nul >= 0 else limit].decode("utf-8", errors="replace")


def _dir_entry_raw(name, attr: int = 0, wide: bool = True) -> bytes:
    raw = bytearray(0x220)
    if wide:
        data = name if isinstance(name, bytes) else name.encode("utf-16le")
        raw[0x0E : 0x0E + min(len(data), 0x1FE)] = data[:0x1FE]
    raw[0x20E] = attr & 0xFF
    return bytes(raw)


def _make_uc(elf_bytes: bytes, stock_eg: bytes):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, arm64_const as R
    from unicorn.arm64_const import (
        UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
        UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
    )

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x401B0000, 0x40000)
    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)

    # Map stub pages for firmware APIs + STOP
    for base, sz in (
        (0x402E2000, 0x1000), (0x402E5000, 0x2000), (0x40336000, 0x1000),
        (0x40D30000, 0x1000), (0x40D31000, 0x1000), (0x40D32000, 0x1000), (STOP, 0x1000),
    ):
        uc.mem_map(base, sz)
        uc.mem_write(base, b"\xC0\x03\x5F\xD6" * (sz // 4))

    # Map stock ROM PCNNP regions (0x42030000..0x42760000 = 0x730000 B) directly from stock EG
    rom_start = 0x42030000
    rom_len = 0x730000
    uc.mem_map(rom_start, rom_len)
    uc.mem_write(rom_start, stock_eg[rom_start - 0x40160000 : rom_start - 0x40160000 + rom_len])

    # Map camera RAM: IPU pool (18.125 MiB), IPU globals, TEXT_INIT 0xC0..0xC3, Word2, stack, heap
    for base, sz in (
        (MOCK_POOL_VA, IPU_POOL_BYTES),
        (0x0A02F98000, 0x5000),   # MTX_IPUSVC + pool/desc/load_cnt globals
        (0x0A0340B000, 0x2000),   # AI_STATE_VA (0x0A0340BFF0)
        (0x0A03E6A000, 0x1000),   # persist Word2 (0x0F20)
        (0x60000000, 0x10000),    # stack
        (MOCK_HEAP_BASE, 0x20000),
    ):
        uc.mem_map(base, sz)

    # Populate a valid gate heartbeat past the boot grace window; grace tests reset it explicitly.
    uc.mem_write(GATE_STATE_VA, struct.pack(
        "<12I", 0x5A353032, 3, 48, 51, 1, 0, 1, 100, 100, 0xFFFFFFFF, 0, 0))

    # Populate mock IPU pool descriptor + all 5 stock models in DRAM pool
    uc.mem_write(IPU_POOL_BASE_PTR_VA, struct.pack("<Q", MOCK_POOL_VA))
    uc.mem_write(IPU_DESC_PTR_VA, struct.pack("<Q", MOCK_DESC_VA))
    uc.mem_write(IPU_LOAD_CNT_VA, struct.pack("<I", 15))
    uc.mem_write(IPU_MTX_SVC_VA, struct.pack("<I", 1))  # valid handle

    uc.mem_write(MOCK_DESC_VA + 0x78, struct.pack("<Q", MOCK_ENT_TBL_VA))
    uc.mem_write(MOCK_DESC_VA + 0x80, struct.pack("<I", MOCK_PCNNP_OFF))
    uc.mem_write(MOCK_DESC_VA + 0x88, struct.pack("<I", 10))
    uc.mem_write(MOCK_DESC_VA + 0x98, struct.pack("<I", MOCK_PCNNP_OFF + 0x860000))

    # Write 10-entry descriptor table (5 real slots + 5 dummy) and copy stock ROM into pool
    entries = [
        (700, 0, 0x000000, 0x140000),
        (710, 0, 0x140000, 0x030000),
        (720, 0, 0x170000, 0x050000),
        (740, 0, 0x1C0000, 0x120000),
        (750, 0, 0x2E0000, 0x120000),
        (760, 0, 0x400000, 0x100000),
        (1100, 0, 0x500000, 0x030000),
        (1104, 0, 0x530000, 0x030000),
        (744, 0, 0x560000, 0x180000),
        (754, 0, 0x6E0000, 0x180000),
    ]
    for i, (mid, sub, rel, span) in enumerate(entries):
        uc.mem_write(MOCK_ENT_TBL_VA + i * 16, struct.pack("<4I", mid, sub, rel, span))
    for _name, (_mid, rom_va, hoff, plen, _scrc, rel, _span) in SPECS.items():
        slot_va = MOCK_POOL_VA + MOCK_PCNNP_OFF + rel
        raw = stock_eg[rom_va - 0x40160000 : rom_va - 0x40160000 + hoff + plen]
        uc.mem_write(slot_va, raw)

    env = {
        "files": {},          # path -> bytes
        "fds": {},            # fd -> [data, pos, path]
        "next_fd": 10,
        "dirs": {},           # dir fd -> [names, next index]
        "next_dir_fd": 100,
        "dir_opens": [],
        "dir_next_calls": 0,
        "dir_extra": {},      # path -> list of raw 0x220 entry bytes or names
        "dir_fail_paths": set(),
        "dir_bad_fd_paths": set(),
        "dir_next_fail": False,
        "fail_read_paths": set(),
        "read_overflow_paths": set(),
        "heap_fail": False,
        "heap_fail_pools": set(),
        "lang": 8,
        "reg_checks": 0,
        "opens": [],
        "reads": [],
        "allocs": 0,
        "alloc_attempts": 0,
        "frees": 0,
        "heap_ptr": MOCK_HEAP_BASE,
        "dcache_cleans": [],
        "mtx_locks": 0,
        "mtx_unlocks": 0,
        "mtx_busy_count": 0,  # if > 0, trylock fails and decrements
        "sleeps": 0,
    }

    def on_code(u, addr, _size, _ud):
        if addr == FN_HEAP_ALLOC:
            sz = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            pool = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            env["alloc_attempts"] += 1
            if env["heap_fail"] or pool in env["heap_fail_pools"]:
                u.reg_write(UC_ARM64_REG_X0, 0)
            else:
                ptr = env["heap_ptr"]
                env["heap_ptr"] = (ptr + sz + 63) & ~63
                if env["heap_ptr"] > MOCK_HEAP_BASE + 0x20000:
                    env["heap_ptr"] = MOCK_HEAP_BASE
                    ptr = MOCK_HEAP_BASE
                    env["heap_ptr"] = (ptr + sz + 63) & ~63
                env["allocs"] += 1
                u.reg_write(UC_ARM64_REG_X0, ptr)
        elif addr == FN_HEAP_FREE:
            env["frees"] += 1
        elif addr == FN_FILE_OPEN:
            path = _read_cstr(u, u.reg_read(UC_ARM64_REG_X0))
            env["opens"].append(path)
            key = path if path in env["files"] else None
            if key is None:
                lower = path.lower()
                key = next((k for k in env["files"] if k.lower() == lower), None)
            if key is not None:
                fd = env["next_fd"]
                env["next_fd"] += 1
                env["fds"][fd] = [env["files"][key], 0, key]
                u.reg_write(UC_ARM64_REG_X0, fd)
            else:
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)  # -1
        elif addr == FN_FILE_READ:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            dst = u.reg_read(UC_ARM64_REG_X1)
            want = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            actual_ptr = u.reg_read(UC_ARM64_REG_X3)
            env["reads"].append((env["fds"][fd][2] if fd in env["fds"] else None, want))
            if fd not in env["fds"]:
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)
            elif env["fds"][fd][2].lower() in env["fail_read_paths"]:
                u.reg_write(UC_ARM64_REG_X0, 0xFFFFFFFFFFFFFFFF)
            elif env["fds"][fd][2].lower() in env["read_overflow_paths"]:
                u.mem_write(actual_ptr, struct.pack("<I", want + 1))
                u.reg_write(UC_ARM64_REG_X0, 0)
            else:
                data, pos, _path = env["fds"][fd]
                chunk = data[pos : pos + want]
                env["fds"][fd][1] = pos + len(chunk)
                if chunk:
                    u.mem_write(dst, chunk)
                u.mem_write(actual_ptr, struct.pack("<I", len(chunk)))
                u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FN_FILE_CLOSE:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            env["fds"].pop(fd, None)
            u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FN_DIR_OPEN:
            path = _read_cstr(u, u.reg_read(UC_ARM64_REG_X0))
            fd_ptr = u.reg_read(UC_ARM64_REG_X1)
            env["dir_opens"].append(path)
            if path == "A:\\":
                prefix = "A:\\"
            elif path == "A:\\AI_MODELS\\":
                prefix = "A:\\AI_MODELS\\"
            else:
                prefix = None
            if prefix is None or path in env["dir_fail_paths"]:
                u.mem_write(fd_ptr, struct.pack("<i", -1))
                u.reg_write(UC_ARM64_REG_X0, 1)
            elif path in env["dir_bad_fd_paths"]:
                u.mem_write(fd_ptr, struct.pack("<i", -1))
                u.reg_write(UC_ARM64_REG_X0, 0)
            else:
                names = []
                for p in env["files"]:
                    if p.startswith(prefix):
                        rest = p[len(prefix):]
                        if rest and "\\" not in rest:
                            names.append(rest)
                items = sorted(names) + list(env["dir_extra"].get(path, []))
                fd = env["next_dir_fd"]
                env["next_dir_fd"] += 1
                env["dirs"][fd] = [items, 0]
                u.mem_write(fd_ptr, struct.pack("<i", fd))
                u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FN_DIR_NEXT:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            entry_va = u.reg_read(UC_ARM64_REG_X1)
            env["dir_next_calls"] += 1
            state = env["dirs"].get(fd)
            if state is None:
                u.reg_write(UC_ARM64_REG_X0, 1)
            elif env["dir_next_fail"]:
                u.reg_write(UC_ARM64_REG_X0, 1)
            elif state[1] >= len(state[0]):
                u.reg_write(UC_ARM64_REG_X0, DIR_END)
            else:
                item = state[0][state[1]]
                state[1] += 1
                if isinstance(item, (bytes, bytearray)):
                    raw = bytes(item)
                else:
                    raw = bytearray(0x220)
                    for i, ch in enumerate(item.encode("ascii")[:48]):
                        raw[0x0E + 2 * i] = ch
                        raw[0x0F + 2 * i] = 0
                    raw = bytes(raw)
                u.mem_write(entry_va, raw)
                u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FN_DIR_CLOSE:
            fd = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            env["dirs"].pop(fd, None)
            u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FN_DCACHE_CLEAN:
            va = u.reg_read(UC_ARM64_REG_X0)
            ln = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            env["dcache_cleans"].append((va, ln))
        elif addr == FN_OS_MTX_TIMEDLOCK:
            if env["mtx_busy_count"] > 0:
                env["mtx_busy_count"] -= 1
                u.reg_write(UC_ARM64_REG_X0, 0)
            else:
                env["mtx_locks"] += 1
                u.reg_write(UC_ARM64_REG_X0, 1)
        elif addr == FN_OS_MTX_UNLOCK:
            env["mtx_unlocks"] += 1
        elif addr == FN_OS_SLEEP_MS:
            env["sleeps"] += 1
        elif addr == FN_UI_LANGUAGE:
            u.reg_write(UC_ARM64_REG_X0, env["lang"])
        else:
            return
        u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    for fn_va in (
        FN_HEAP_ALLOC, FN_HEAP_FREE, FN_FILE_OPEN, FN_FILE_READ, FN_FILE_CLOSE,
        FN_DIR_OPEN, FN_DIR_NEXT, FN_DIR_CLOSE,
        FN_DCACHE_CLEAN, FN_OS_MTX_UNLOCK, FN_OS_MTX_TIMEDLOCK, FN_OS_SLEEP_MS, FN_UI_LANGUAGE,
    ):
        uc.hook_add(UC_HOOK_CODE, on_code, begin=fn_va, end=fn_va + 4)

    guarded_regs = [getattr(R, f"UC_ARM64_REG_X{i}") for i in range(18, 30)]
    guard_sentinels = [0x1111000000000000 | (i << 8) | 0xA5 for i in range(len(guarded_regs))]

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for reg, sentinel in zip(guarded_regs, guard_sentinels):
            uc.reg_write(reg, sentinel)
        for i, val in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, val)
        uc.emu_start(fn_va, STOP, count=200_000_000)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP
        assert uc.reg_read(UC_ARM64_REG_SP) == STACK_TOP, f"SP clobbered by {fn_va:#x}"
        for reg, sentinel in zip(guarded_regs, guard_sentinels):
            got = uc.reg_read(reg)
            assert got == sentinel, f"callee-saved reg clobbered by {fn_va:#x}: {got:#x} != {sentinel:#x}"
        env["reg_checks"] += 1
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, env, call


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()

    with tempfile.TemporaryDirectory() as td:
        # PASS 0: both ai_models and combo build pure-RO & replay cleanly
        m_solo = builder.build(stock=stock, preset="ai_models", out_dir=Path(td) / "solo", dry_run=False)
        assert not parse_sections(Path(m_solo["_paths"]["elf"]).read_bytes(), wanted=(".data", ".bss"))
        assert m_solo["verification"]["ok"] is True
        zplugin.replay(Path(m_solo["_paths"]["zplugin"]).read_bytes(), stock)

        m_combo = builder.build(stock=stock, preset="combo", out_dir=Path(td) / "combo", dry_run=False)
        elf_bytes = Path(m_combo["_paths"]["elf"]).read_bytes()
        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert m_combo["runtime"]["payload_bytes"] <= 261888
        assert m_combo["verification"]["ok"] is True
        zplugin.replay(Path(m_combo["_paths"]["zplugin"]).read_bytes(), stock)
        menu_ids = [m["id"] for m in m_combo["menu_items"]]
        assert "ai_bird" in menu_ids and "ai_other" in menu_ids
        ai_menus = [m for m in m_combo["menu_items"] if m["id"].startswith("ai_")]
        assert ai_menus[0]["title"] == "Bird detection" and ai_menus[1]["title"] == "Other subject detection"
        assert "鸟类侦测".encode("utf-8") in elf_bytes and "其他拍摄对象侦测".encode("utf-8") in elf_bytes
        assert all(m["target"] == "photo" for m in ai_menus)
        bird_menu = next(m for m in ai_menus if m["id"] == "ai_bird")
        other_menu = next(m for m in ai_menus if m["id"] == "ai_other")
        assert list(bird_menu["options"]) == ["Normal", "V4", "V5.1", "V3 CAL", "V2", "V3", "V5-384", "RADAR1", "TRUNK1"]
        assert len(bird_menu["options"]) == 9 and len(other_menu["options"]) == 5
        from features.af.ai_models.feature import AiModelsFeature
        bird_spec = next(s for s in AiModelsFeature().menu_items() if s.id == "ai_bird")
        assert tuple(bird_spec.options_zh) == ("标准", "V4", "V5.1", "V3 CAL", "V2", "V3", "V5-384", "RADAR1", "TRUNK1")
        assert tuple(bird_spec.short_options) == ("Normal", "V4", "V5.1", "V3C", "V2", "V3", "V5-384", "RADAR1", "TRUNK1")
        assert tuple(bird_spec.short_options_zh) == ("标准", "V4", "V5.1", "V3C", "V2", "V3", "V5-384", "RADAR1", "TRUNK1")
        print(
            f"PASS 0: ai_models + combo pure-RO ({m_combo['runtime']['payload_bytes']} B), "
            f"{len(menu_ids)} bilingual menus (incl. 鸟类侦测 + 其他拍摄对象侦测), zplugin replay OK"
        )

        syms = {k: int(v, 16) for k, v in m_combo["runtime"]["symbols"].items()}
        uc, env, call = _make_uc(elf_bytes, stock)

        # Build synthetic CRC32-exact Bird V4 (Z8M1) & Animal 740 (raw PCNNP) payloads
        _, b_rom, b_hoff, b_plen, b_scrc, b_rel, _ = SPECS["bird"]
        b_cmd = stock[b_rom - 0x40160000 + b_hoff : b_rom - 0x40160000 + b_hoff + 16]
        bird_v4_pay = _forge_crc32(b_cmd + bytes((i * 13 + 7) & 0xFF for i in range(b_plen - 20)), 0xB141D808)
        bird_v4_z8m1 = _make_z8m1(b_hoff, b_plen, 4, bird_v4_pay)

        def _make_bird_variant(ver: int, crc: int, seed: int):
            pay = _forge_crc32(
                b_cmd + bytes((i * 13 + seed + i * 7) & 0xFF for i in range(b_plen - 20)), crc
            )
            return pay, _make_z8m1(b_hoff, b_plen, ver, pay)

        v51_pay, v51_z8m1 = _make_bird_variant(6, 0x73091AFE, 0x51)
        v3_pay, v3_z8m1 = _make_bird_variant(3, 0x1EDAC0E6, 0x03)
        v3cal_pay, v3cal_z8m1 = _make_bird_variant(3, 0xEBFCC41E, 0x31)

        _, a_rom, a_hoff, a_plen, a_scrc, a_rel, _ = SPECS["animal"]
        a_cmd = stock[a_rom - 0x40160000 + a_hoff : a_rom - 0x40160000 + a_hoff + 16]
        animal_pay = _forge_crc32(a_cmd + bytes((i * 29 + 3) & 0xFF for i in range(a_plen - 20)), 0xEE2F6617)
        animal_raw_pcnnp = _make_pcnnp_hdr(a_hoff, a_plen) + animal_pay

        bird_slot_va = MOCK_POOL_VA + MOCK_PCNNP_OFF + b_rel
        animal_slot_va = MOCK_POOL_VA + MOCK_PCNNP_OFF + a_rel
        stock_bird_pay = stock[b_rom - 0x40160000 + b_hoff : b_rom - 0x40160000 + b_hoff + b_plen]

        def _st() -> int:
            return struct.unpack("<I", uc.mem_read(AI_STATE_VA, 4))[0]

        def _set_gate_ticks(n: int) -> None:
            uc.mem_write(GATE_STATE_VA, struct.pack(
                "<12I", 0x5A353032, 3, 48, 51, 1, 0, 1, n, n, 0xFFFFFFFF, 0, 0))

        def _boot_reset() -> None:
            uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
            uc.mem_write(MENU_FLAGS_VA, struct.pack("<I", 0))

        # PASS 0.5: boot/warm-resume grace window, parent-menu scan deferral, cold-skip sync,
        #           32 KiB read chunks, Normal-selection zero SD I/O
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 1)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 0)
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        call(syms["z502_gate_boot_clear"])
        assert bytes(uc.mem_read(GATE_STATE_VA, 204)) == b"\x00" * 204
        _set_gate_ticks(14)
        env["opens"].clear()
        env["dir_opens"].clear()
        assert call(syms["z502_ai_bird_menu_count"]) == 9
        assert call(syms["z502_ai_bird_menu_get"]) == 1
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_short"], 1)) == "V4"
        assert call(syms["z502_ai_other_menu_count"]) == 1
        assert call(syms["z502_ai_other_menu_get"]) == 0
        assert env["opens"] == [] and env["dir_opens"] == [], "boot parent menu must not scan SD"
        st = _st()
        assert (st & 0xE0000000) == 0xA0000000 and (st & 0x10000000), hex(st)
        env["reads"].clear()
        env["opens"].clear()
        call(syms["z502_ai_models_tick"])
        assert env["reads"] == [] and env["opens"] == [], "tick 14 must stay inside grace window"
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        _set_gate_ticks(15)
        env["reads"].clear()
        env["opens"].clear()
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == bird_v4_pay
        assert _st() & 0x1
        assert env["opens"] == ["A:\\AI_MODELS\\PCNNP744_V4.BIN"] * 2
        assert env["reads"] and all(want == 32768 for _path, want in env["reads"])
        assert len(env["reads"]) <= 100, len(env["reads"])
        for _ in range(4):
            call(syms["z502_ai_models_tick"])
        st = _st()
        assert ((st >> 0) & 0x1F) == 0x1F
        assert (st & 0x10000000) == 0, "fresh_boot must clear once all slots are synced"

        # Normal selection: boot sync marks all slots with zero SD I/O or allocation
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        uc.mem_write(bird_slot_va + b_hoff, stock_bird_pay)
        call(syms["z502_gate_boot_clear"])
        _set_gate_ticks(15)
        env["opens"].clear()
        env["reads"].clear()
        env["dir_opens"].clear()
        alloc_before, mtx_before = env["allocs"], env["mtx_locks"]
        for _ in range(5):
            call(syms["z502_ai_models_tick"])
        assert ((_st() >> 0) & 0x1F) == 0x1F
        assert (_st() & 0x10000000) == 0
        assert env["opens"] == [] and env["reads"] == [] and env["dir_opens"] == []
        assert env["allocs"] == alloc_before and env["mtx_locks"] == mtx_before

        # Warm resume after sleep: same 204 B clear and same 1.5 s grace before SD sync
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 1)
        call(syms["z502_gate_boot_clear"])
        _set_gate_ticks(14)
        env["opens"].clear()
        env["reads"].clear()
        call(syms["z502_ai_models_tick"])
        assert env["opens"] == [] and env["reads"] == []
        _set_gate_ticks(15)
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == bird_v4_pay

        # Clean up synthetic boot state before PASS 1
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        call(syms["z502_persist_set_field_w2"], 5, 0x7, 0)
        uc.mem_write(bird_slot_va + b_hoff, stock_bird_pay)
        env["files"].clear()
        env["opens"].clear()
        env["reads"].clear()
        env["dir_opens"].clear()
        env["dcache_cleans"].clear()
        env["allocs"] = env["frees"] = 0
        env["mtx_locks"] = env["mtx_unlocks"] = 0
        call(syms["z502_gate_boot_clear"])
        _set_gate_ticks(100)
        print("PASS 0.5: boot/warm grace, deferred menu scan, cold-skip sync 32 KiB, Normal zero-I/O OK")

        # PASS 1: Empty SD card -> dynamic menu shows ONLY "标准" (count == 1);
        #         also verify fail-closed when load_cnt < 15 or pool_base invalid
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 1
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 1

        # Add Bird V4 + Animal 740 on SD -> dynamic menu shows ONLY available models (count == 2 each!)
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        env["files"]["A:\\PCNNP740.BIN"] = animal_raw_pcnnp
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 2
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 2

        uc.mem_write(IPU_LOAD_CNT_VA, struct.pack("<I", 10))
        call(syms["z502_ai_bird_menu_pick"], 1)  # UI idx 1 -> V4
        env["opens"].clear()
        call(syms["z502_ai_models_tick"])
        assert env["opens"] == [] and env["mtx_locks"] == 0

        # Bad pool_base rejected cleanly
        uc.mem_write(IPU_LOAD_CNT_VA, struct.pack("<I", 15))
        uc.mem_write(IPU_POOL_BASE_PTR_VA, struct.pack("<Q", 0x0A00200123))  # unaligned
        call(syms["z502_ai_models_tick"])
        st = struct.unpack("<I", uc.mem_read(AI_STATE_VA, 4))[0]
        assert ((st >> 22) & 0xF) == 2  # Z502_AI_ERR_POOL_RANGE
        assert call(syms["z502_ai_bird_menu_get"]) == 0  # reverted live pick to Stock!
        uc.mem_write(IPU_POOL_BASE_PTR_VA, struct.pack("<Q", MOCK_POOL_VA))
        print("PASS 1: empty-SD count=1, dynamic count=2, fail-closed load_cnt/pool_base OK")

        # PASS 2: Live hot-switch Bird V4 (Z8M1 in A:\AI_MODELS\) + Animal 740 (raw PCNNP in A:\)
        call(syms["z502_ai_bird_menu_open"])
        call(syms["z502_ai_other_menu_open"])
        call(syms["z502_ai_bird_menu_pick"], 1)   # UI idx 1 -> Bird V4
        call(syms["z502_ai_other_menu_pick"], 1)  # UI idx 1 -> Animal only (only 740 present!)
        for _ in range(6):
            call(syms["z502_ai_models_tick"])

        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == bird_v4_pay
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == animal_pay
        assert env["allocs"] == env["frees"] and env["allocs"] >= 2
        assert env["mtx_locks"] == env["mtx_unlocks"] and env["mtx_locks"] >= 2
        assert (bird_slot_va + b_hoff, b_plen) in env["dcache_cleans"]
        assert (animal_slot_va + a_hoff, a_plen) in env["dcache_cleans"]
        # Steady-state tick must do ZERO SD I/O
        opens_before = len(env["opens"])
        call(syms["z502_ai_models_tick"])
        assert len(env["opens"]) == opens_before
        print("PASS 2: Bird V4 (Z8M1) + Animal 740 (raw PCNNP fallback) live swap, mutex, DCACHE, zero-poll OK")

        # PASS 3: Corrupt CRC / missing file revert live pick & keep pool safe;
        #         explicit Stock pick restores immutable ROM payload with zero SD opens
        # Failed pick while a previous custom payload is live must still restore ROM next tick
        bad_v51 = bytearray(v51_z8m1)
        bad_v51[0x80] ^= 0xFF
        env["files"]["A:\\AI_MODELS\\PCNNP744_V5_1.BIN"] = bytes(bad_v51)
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 3
        call(syms["z502_ai_bird_menu_pick"], 2)  # V5.1 with corrupt payload
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 2
        call(syms["z502_ai_models_tick"])
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == bird_v4_pay  # untouched
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        env["files"].pop("A:\\AI_MODELS\\PCNNP744_V5_1.BIN")

        call(syms["z502_ai_bird_menu_pick"], 0)  # Stock
        opens_before = len(env["opens"])
        call(syms["z502_ai_models_tick"])
        assert len(env["opens"]) == opens_before
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        print("PASS 3: corrupt file fail-closed + Stock ROM rollback OK")

        # PASS 4: Warm-boot auto-apply from Word4 (preserving W2 high_speed_raw_burst bits 0..1)
        #         + mutex busy retry behavior
        call(syms["z502_persist_set_field_w2"], 0, 0x3, 2)  # high_speed_raw_burst = Max (2)
        call(syms["z502_ai_bird_menu_open"])
        call(syms["z502_ai_other_menu_open"])
        call(syms["z502_ai_bird_menu_pick"], 1)             # Bird = V4
        call(syms["z502_ai_other_menu_pick"], 1)            # Other = Animal
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 1
        # Simulate cold/warm boot: clear AI state word + restore stock ROM into pool
        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
        uc.mem_write(bird_slot_va + b_hoff, stock_bird_pay)
        stock_animal_pay = stock[a_rom - 0x40160000 + a_hoff : a_rom - 0x40160000 + a_hoff + a_plen]
        uc.mem_write(animal_slot_va + a_hoff, stock_animal_pay)

        # Make mutex busy for 20 retries on first tick (returns BUSY -> retries next tick!)
        env["mtx_busy_count"] = 20
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay  # still busy
        for _ in range(6):
            call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == bird_v4_pay
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == animal_pay
        assert call(syms["z502_persist_get_field_w2"], 0, 0x3, 0) == 2  # burst untouched!
        print("PASS 4: Word4 boot auto-apply (zero burst collision) + MTX_IPUSVC busy retry OK")

        # PASS 5: Directory scan discovers multiple registered builds across both dirs,
        #         hides unknown/corrupt files, persists Word4 id, migrates legacy Word2 id
        env["files"]["A:\\PCNNP744_V5_1.BIN"] = v51_z8m1
        env["files"]["A:\\AI_MODELS\\PCNNP744_V3.BIN"] = v3_z8m1
        env["files"]["A:\\AI_MODELS\\PCNNP744_V3_CAL.BIN"] = v3cal_z8m1
        env["files"]["A:\\AI_MODELS\\PCNNP744_UNKNOWN.BIN"] = bird_v4_z8m1
        env["files"]["A:\\AI_MODELS\\PCNNP744_V5_384.BIN"] = b"corrupt-header"
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 5
        labels = [
            _read_cstr(uc, call(syms["z502_ai_bird_menu_option_label"], i))
            for i in range(5)
        ]
        assert labels == ["标准", "V4", "V5.1", "V3 CAL", "V3"], labels

        call(syms["z502_ai_bird_menu_pick"], 2)  # V5.1 (registry id 2)
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 2
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == v51_pay
        assert call(syms["z502_ai_bird_menu_get"]) == 2
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_short"], 2)) == "V5.1"

        # Warm boot with persisted Word4 id restores V5.1 without needing menu_open
        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
        uc.mem_write(bird_slot_va + b_hoff, stock_bird_pay)
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == v51_pay
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_get"]) == 2

        # Legacy Word2 code 2 (V3) migrates to registry id 5 and clears the old field
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 2)
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_get"]) == 4  # UI 4 -> V3
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 5
        assert call(syms["z502_persist_get_field_w2"], 2, 0x7, 0) == 0
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == v3_pay
        print("PASS 5: dual-dir scan, unknown/corrupt hidden, Word4 persist, legacy Word2 migration OK")

        # PASS 6: edge/branch coverage, persist isolation, ABI callee-saved/SP guard
        v2_pay, v2_z8m1 = _make_bird_variant(2, 0x4BAEC45A, 0x02)
        v5_384_pay, v5_384_z8m1 = _make_bird_variant(5, 0x4E8F4BCE, 0x38)
        radar_pay, radar_z8m1 = _make_bird_variant(6, 0x8C00D73F, 0x7A)
        trunk_pay, trunk_z8m1 = _make_bird_variant(8, 0x3BDC278F, 0x81)
        wrong_cmd = bytes([b_cmd[0] ^ 0xFF]) + b_cmd[1:]
        wrong_cmd_pay = _forge_crc32(
            wrong_cmd + bytes((i * 11 + 0x66) & 0xFF for i in range(b_plen - 20)), 0x1EDAC0E6
        )
        wrong_cmd_z8m1 = _make_z8m1(b_hoff, b_plen, 3, wrong_cmd_pay)

        # 6.1 all 8 builds, lowercase/duplicate names, malformed raw dir entries, labels, legacy map
        env["files"].clear()
        env["dir_extra"].clear()
        env["fail_read_paths"].clear()
        env["dir_fail_paths"].clear()
        env["dir_bad_fd_paths"].clear()
        env["dir_next_fail"] = False
        env["heap_fail"] = False
        env["lang"] = 8
        env["opens"].clear()
        env["dir_opens"].clear()
        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 0)

        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        env["files"]["A:\\AI_MODELS\\pcnnp744_v5_1.bin"] = v51_z8m1
        env["files"]["A:\\AI_MODELS\\PCNNP744_V3_CAL.BIN"] = v3cal_z8m1
        env["files"]["A:\\AI_MODELS\\PCNNP744_V5_384.BIN"] = v5_384_z8m1
        env["files"]["A:\\AI_MODELS\\PCNNP744_RADAR1.BIN"] = radar_z8m1
        env["files"]["A:\\PCNNP744_V2.BIN"] = v2_z8m1
        env["files"]["A:\\PCNNP744_V3.BIN"] = v3_z8m1
        env["files"]["A:\\PCNNP744_TRUNK1.BIN"] = trunk_z8m1
        env["files"]["A:\\PCNNP744_V5_1.BIN"] = v51_z8m1
        env["files"]["A:\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        env["dir_extra"]["A:\\AI_MODELS\\"] = [
            _dir_entry_raw(b"", wide=False),
            _dir_entry_raw(".PCNNP744_V4.BIN"),
            *[_dir_entry_raw(f"PCNNP744_{ch}V4.BIN") for ch in "/\\:*?\"<>|"],
            _dir_entry_raw("PCNNP744_\x01_V4.BIN"),
            _dir_entry_raw("PCNNP744_中_V4.BIN"),
            _dir_entry_raw("PCNNP744_" + "X" * 70 + ".BIN"),
            _dir_entry_raw("PCNNP744_V4.B"),
            _dir_entry_raw("PCNNP744_V40.BIN"),
            _dir_entry_raw("PCNNP744_UNKNOWN.BIN"),
            _dir_entry_raw("PCNNP744_V4.BIN", attr=0x10),
        ]
        alloc_before, free_before = env["allocs"], env["frees"]
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_opens"] == ["A:\\AI_MODELS\\", "A:\\"], env["dir_opens"]
        assert env["dirs"] == {}
        assert env["allocs"] - alloc_before == 1 and env["frees"] - free_before == 1
        assert call(syms["z502_ai_bird_menu_count"]) == 9
        assert ((_st() >> 10) & 0xFF) == 0xFF
        exp_labels = ["标准", "V4", "V5.1", "V3 CAL", "V2", "V3", "V5-384", "RADAR1", "TRUNK1"]
        exp_shorts = ["标准", "V4", "V5.1", "V3C", "V2", "V3", "V5-384", "RADAR1", "TRUNK1"]
        assert [_read_cstr(uc, call(syms["z502_ai_bird_menu_option_label"], i)) for i in range(9)] == exp_labels
        assert [_read_cstr(uc, call(syms["z502_ai_bird_menu_short"], i)) for i in range(9)] == exp_shorts
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_option_label"], 99)) == "标准"
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_short"], 99)) == "标准"
        env["lang"] = 1
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_option_label"], 0)) == "Normal"
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_short"], 0)) == "Normal"
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_option_label"], 1)) == "V4"
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_short"], 99)) == "Normal"
        env["lang"] = 8
        assert env["opens"].count("A:\\AI_MODELS\\PCNNP744_V4.BIN") == 1
        assert env["opens"].count("A:\\AI_MODELS\\PCNNP744_V5_1.BIN") == 1
        for legacy_code, mapped_id in ((1, 1), (2, 5), (3, 4), (4, 3)):
            call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
            call(syms["z502_persist_set_field_w2"], 2, 0x7, legacy_code)
            assert call(syms["z502_ai_bird_menu_get"]) == mapped_id
            assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == mapped_id
            assert call(syms["z502_persist_get_field_w2"], 2, 0x7, 0) == 0
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 5)
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 0
        assert call(syms["z502_persist_get_field_w2"], 2, 0x7, 0) == 5
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 9)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 0)
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 9)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 3)
        assert call(syms["z502_ai_bird_menu_get"]) == 4
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 4
        # Boot-cleared availability mask shows persisted custom bird build in the
        # parent-row summary without touching SD; submenu open performs the scan once.
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 8)
        _boot_reset()
        env["dir_opens"].clear()
        env["opens"].clear()
        assert call(syms["z502_ai_bird_menu_count"]) == 9
        assert call(syms["z502_ai_bird_menu_get"]) == 8
        assert _read_cstr(uc, call(syms["z502_ai_bird_menu_short"], 8)) == "TRUNK1"
        assert env["dir_opens"] == [] and env["opens"] == [], (
            "parent-row refresh must not scan SD after boot"
        )
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_opens"] == ["A:\\AI_MODELS\\", "A:\\"]
        assert call(syms["z502_ai_bird_menu_count"]) == 9
        assert call(syms["z502_ai_bird_menu_get"]) == 8
        env["dir_opens"].clear()
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_opens"] == ["A:\\AI_MODELS\\", "A:\\"], "each submenu open rescans SD"
        env["files"].clear()
        _boot_reset()
        env["dir_opens"].clear()
        env["opens"].clear()
        assert call(syms["z502_ai_bird_menu_count"]) == 9
        assert call(syms["z502_ai_bird_menu_get"]) == 8
        assert env["dir_opens"] == [] and env["opens"] == []
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_opens"] == ["A:\\AI_MODELS\\", "A:\\"]
        assert call(syms["z502_ai_bird_menu_count"]) == 1
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        _boot_reset()
        opens_before = len(env["opens"])
        assert call(syms["z502_ai_bird_menu_count"]) == 1
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        assert len(env["opens"]) == opens_before
        print("PASS 6.1: 8-model menu, case/duplicate scan, malformed entries, ZH/EN labels, legacy map OK")

        # 6.2 scan/probe error branches, dir/heap failures, iteration cap, mask clearing
        env["files"].clear()
        env["dir_extra"].clear()
        env["fail_read_paths"].clear()
        env["dir_fail_paths"].clear()
        env["dir_bad_fd_paths"].clear()
        env["dir_next_fail"] = False
        env["heap_fail"] = False
        env["opens"].clear()
        env["dir_opens"].clear()
        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
        env["dir_extra"]["A:\\AI_MODELS\\"] = [
            _dir_entry_raw("PCNNP744_V4.BIN"),
            _dir_entry_raw("PCNNP744_UNKNOWN.BIN"),
        ]
        env["files"]["A:\\AI_MODELS\\PCNNP744_V2.BIN"] = b"A" * 80
        env["files"]["A:\\AI_MODELS\\PCNNP744_V3.BIN"] = wrong_cmd_z8m1
        env["files"]["A:\\AI_MODELS\\PCNNP744_V5_384.BIN"] = b"short"
        env["files"]["A:\\AI_MODELS\\PCNNP744_RADAR1.BIN"] = radar_z8m1
        env["fail_read_paths"].add("a:\\ai_models\\pcnnp744_radar1.bin")
        env["files"]["A:\\AI_MODELS\\PCNNP744_V5_1.BIN"] = v51_z8m1
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 2
        assert [_read_cstr(uc, call(syms["z502_ai_bird_menu_option_label"], i)) for i in range(2)] == ["标准", "V5.1"]
        assert ((_st() >> 10) & 0xFF) == 0x02

        env["dir_next_fail"] = True
        env["dir_opens"].clear()
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 1
        assert env["dir_opens"] == ["A:\\AI_MODELS\\", "A:\\"]
        assert env["dirs"] == {}
        env["dir_next_fail"] = False

        env["dir_fail_paths"].add("A:\\AI_MODELS\\")
        env["files"].clear()
        env["dir_extra"].clear()
        env["files"]["A:\\PCNNP744_V5_1.BIN"] = v51_z8m1
        env["dir_opens"].clear()
        alloc_before = env["allocs"]
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_opens"] == ["A:\\AI_MODELS\\", "A:\\"]
        assert call(syms["z502_ai_bird_menu_count"]) == 2
        assert env["allocs"] - alloc_before == 1
        env["dir_fail_paths"].clear()

        env["dir_bad_fd_paths"].update({"A:\\AI_MODELS\\", "A:\\"})
        env["dir_opens"].clear()
        attempts_before = env["alloc_attempts"]
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_opens"] == ["A:\\AI_MODELS\\", "A:\\"]
        assert env["alloc_attempts"] == attempts_before
        assert call(syms["z502_ai_bird_menu_count"]) == 1
        env["dir_bad_fd_paths"].clear()

        env["files"].clear()
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        env["heap_fail"] = True
        env["dir_opens"].clear()
        attempts_before, free_before = env["alloc_attempts"], env["frees"]
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_opens"] == ["A:\\AI_MODELS\\"]
        assert env["alloc_attempts"] - attempts_before == 2
        assert env["frees"] == free_before
        assert env["dirs"] == {}
        assert call(syms["z502_ai_bird_menu_count"]) == 1
        env["heap_fail"] = False

        env["files"].clear()
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        env["heap_fail_pools"].add(0)
        env["dir_opens"].clear()
        attempts_before, alloc_before, free_before = env["alloc_attempts"], env["allocs"], env["frees"]
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_opens"] == ["A:\\AI_MODELS\\", "A:\\"]
        assert env["alloc_attempts"] - attempts_before == 2
        assert env["allocs"] - alloc_before == 1 and env["frees"] - free_before == 1
        assert call(syms["z502_ai_bird_menu_count"]) == 2
        env["heap_fail_pools"].clear()

        env["files"].clear()
        env["dir_extra"].clear()
        env["dir_extra"]["A:\\AI_MODELS\\"] = [_dir_entry_raw("x") for _ in range(130)]
        env["dir_next_calls"] = 0
        call(syms["z502_ai_bird_menu_open"])
        assert env["dir_next_calls"] == 129, env["dir_next_calls"]
        assert env["dirs"] == {}
        env["dir_extra"].clear()

        env["files"]["A:\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 2
        env["files"].clear()
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 1
        assert ((_st() >> 10) & 0xFF) == 0
        print("PASS 6.2: probe open/read/header/cmd/short failures, dir/heap fails, 128-iter cap, mask clear OK")

        # 6.3 absent persisted id / out-of-range pick mapping
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        call(syms["z502_ai_bird_menu_open"])
        assert call(syms["z502_ai_bird_menu_count"]) == 2
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 7)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 0)
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        call(syms["z502_ai_bird_menu_pick"], 99)
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 0
        assert call(syms["z502_persist_get_field_w2"], 2, 0x7, 0) == 0
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 9)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 0)
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 3)
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 4
        assert call(syms["z502_persist_get_field_w2"], 2, 0x7, 0) == 0
        call(syms["z502_ai_bird_menu_pick"], 1)
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 1
        call(syms["z502_ai_bird_menu_pick"], 0)
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 0
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        print("PASS 6.3: absent persisted id, invalid pick, legacy invalid preserved, pick(0) OK")

        # 6.4 load_cnt early exit, busy retry exhaustion, boot failure rollback
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 0)
        uc.mem_write(bird_slot_va + b_hoff, stock_bird_pay)
        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
        uc.mem_write(IPU_LOAD_CNT_VA, struct.pack("<I", 10))
        st_magic = 0xA0000000 | 0x1F | (3 << 10)
        uc.mem_write(AI_STATE_VA, struct.pack("<I", st_magic))
        call(syms["z502_ai_models_tick"])
        assert (_st() & 0x1F) == 0
        assert ((_st() >> 10) & 0xFF) == 3
        uc.mem_write(IPU_LOAD_CNT_VA, struct.pack("<I", 15))

        call(syms["z502_ai_bird_menu_pick"], 1)
        env["mtx_busy_count"] = 1000
        for expected_retry in (1, 2, 3):
            call(syms["z502_ai_models_tick"])
            assert ((_st() >> 26) & 0x3) == expected_retry
            assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 1
            assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        call(syms["z502_ai_models_tick"])
        st_now = _st()
        assert ((st_now >> 26) & 0x3) == 0
        assert ((st_now >> 22) & 0xF) == 12
        assert ((st_now >> 5) & 0x1F) & 1 == 1
        assert ((st_now >> 0) & 0x1F) & 1 == 0
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 0
        env["mtx_busy_count"] = 0
        call(syms["z502_ai_models_tick"])
        st_now = _st()
        assert ((st_now >> 22) & 0xF) == 0
        assert ((st_now >> 5) & 0x1F) == 0
        assert ((st_now >> 0) & 0x1F) & 1 == 1

        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
        env["files"].clear()
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 5)
        call(syms["z502_persist_set_field_w2"], 2, 0x7, 4)
        call(syms["z502_ai_models_tick"])
        st_now = _st()
        assert ((st_now >> 22) & 0xF) == 7
        assert ((st_now >> 5) & 0x1F) & 1 == 1
        assert ((st_now >> 0) & 0x1F) & 1 == 0
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 0
        assert call(syms["z502_persist_get_field_w2"], 2, 0x7, 0) == 0
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        call(syms["z502_ai_models_tick"])
        st_now = _st()
        assert ((st_now >> 22) & 0xF) == 0
        assert ((st_now >> 0) & 0x1F) & 1 == 1
        assert call(syms["z502_ai_bird_menu_get"]) == 0

        env["files"].clear()
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        env["fail_read_paths"].clear()
        env["read_overflow_paths"].clear()
        env["heap_fail_pools"].clear()
        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0))
        uc.mem_write(bird_slot_va + b_hoff, stock_bird_pay)
        call(syms["z502_ai_bird_menu_open"])
        call(syms["z502_ai_bird_menu_pick"], 1)
        env["fail_read_paths"].add("a:\\ai_models\\pcnnp744_v4.bin")
        call(syms["z502_ai_models_tick"])
        assert ((_st() >> 22) & 0xF) == 11
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 0
        env["fail_read_paths"].clear()
        call(syms["z502_ai_models_tick"])
        call(syms["z502_ai_bird_menu_pick"], 1)
        env["read_overflow_paths"].add("a:\\ai_models\\pcnnp744_v4.bin")
        call(syms["z502_ai_models_tick"])
        assert ((_st() >> 22) & 0xF) == 11
        env["read_overflow_paths"].clear()
        call(syms["z502_ai_models_tick"])
        call(syms["z502_ai_bird_menu_pick"], 1)
        env["heap_fail_pools"].add(0)
        call(syms["z502_ai_models_tick"])
        assert ((_st() >> 22) & 0xF) == 0
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 1
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == bird_v4_pay
        env["heap_fail_pools"].clear()
        call(syms["z502_ai_bird_menu_pick"], 0)
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        call(syms["z502_ai_bird_menu_pick"], 1)
        env["heap_fail_pools"].update({0, 1})
        call(syms["z502_ai_models_tick"])
        st_now = _st()
        assert ((st_now >> 22) & 0xF) == 13
        assert ((st_now >> 5) & 0x1F) & 1 == 1
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 0
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        env["heap_fail_pools"].clear()
        call(syms["z502_ai_models_tick"])
        assert ((_st() >> 22) & 0xF) == 0
        print("PASS 6.4: load_cnt early clear, busy retry cap -> BUSY rollback, missing-file boot rollback, read/heap error paths OK")

        # 6.5 Word4 force_es bits isolated from Bird id; Word2 non-AI fields preserved
        call(syms["z502_persist_set_field_w4"], 0, 1, 1)
        call(syms["z502_persist_set_field_w4"], 1, 3, 2)
        call(syms["z502_persist_set_field_w4"], 3, 3, 1)
        call(syms["z502_persist_set_field_w4"], 5, 1, 1)
        call(syms["z502_persist_set_field_w2"], 0, 3, 2)
        call(syms["z502_persist_set_field_w2"], 5, 7, 4)
        call(syms["z502_persist_set_field_w2"], 8, 7, 5)
        call(syms["z502_persist_set_field_w2"], 11, 3, 3)
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        call(syms["z502_persist_set_field_w2"], 2, 7, 3)
        assert call(syms["z502_ai_bird_menu_get"]) == 0
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 4
        assert call(syms["z502_persist_get_field_w4"], 0, 0x3F, 0) == 0x2D
        assert call(syms["z502_persist_get_field_w2"], 0, 3, 0) == 2
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 4
        assert call(syms["z502_persist_get_field_w2"], 8, 7, 0) == 5
        assert call(syms["z502_persist_get_field_w2"], 11, 3, 0) == 3
        assert call(syms["z502_persist_get_field_w2"], 2, 7, 0) == 0
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 8)
        assert call(syms["z502_persist_get_field_w4"], 0, 0x3F, 0) == 0x2D
        assert call(syms["z502_persist_get_field_w4"], 6, 0x7F, 0) == 8
        print("PASS 6.5: Word4 force_es bits 0..5 isolated from AI bird id 6..12, Word2 neighbors preserved OK")

        # 6.6 Other-preset menu bits after state layout change + exported CRC32
        env["files"].clear()
        env["dir_extra"].clear()
        env["files"]["A:\\PCNNP740.BIN"] = b"x"
        uc.mem_write(animal_slot_va + a_hoff, stock_animal_pay)
        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0xA0000001))  # magic + bird synced
        call(syms["z502_persist_set_field_w2"], 5, 7, 0)
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 2
        call(syms["z502_ai_other_menu_pick"], 1)
        env["files"].clear()
        call(syms["z502_ai_models_tick"])
        st_now = _st()
        assert ((st_now >> 22) & 0xF) == 7
        assert ((st_now >> 18) & 0xF) == 0x01
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 0
        assert call(syms["z502_ai_other_menu_get"]) == 0
        assert (((st_now >> 5) & 0x1F) & 0x1E) == 0x1E
        assert ((st_now >> 0) & 0x1F) & 0x1 == 1
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == stock_animal_pay

        uc.mem_write(AI_STATE_VA, struct.pack("<I", 0xA0000001))
        call(syms["z502_persist_set_field_w2"], 5, 7, 2)
        call(syms["z502_ai_models_tick"])
        st_now = _st()
        assert ((st_now >> 22) & 0xF) == 7
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 0
        assert ((st_now >> 0) & 0x1F) & 0x1E == 0
        assert (((st_now >> 5) & 0x1F) & 0x1E) == 0x1E

        env["files"].clear()
        env["dir_extra"].clear()
        env["files"]["A:\\PCNNP754.BIN"] = b"a"
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 2
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_option_label"], 1)) == "飞机"
        env["files"].clear()
        env["files"]["A:\\PCNNP700.BIN"] = b"a"
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 1
        env["files"]["A:\\PCNNP750.BIN"] = b"a"
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 2
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_option_label"], 1)) == "人物+交通工具"

        env["files"].clear()
        env["dir_extra"].clear()
        env["files"]["A:\\PCNNP740.BIN"] = b"a"
        env["files"]["A:\\PCNNP754.BIN"] = b"a"
        env["files"]["A:\\PCNNP700.BIN"] = b"a"
        env["files"]["A:\\PCNNP750.BIN"] = b"a"
        call(syms["z502_ai_other_menu_open"])
        assert call(syms["z502_ai_other_menu_count"]) == 5
        assert ((_st() >> 18) & 0xF) == 0xF
        assert [_read_cstr(uc, call(syms["z502_ai_other_menu_option_label"], i)) for i in range(5)] == [
            "标准", "全部", "动物", "飞机", "人物+交通工具"
        ]
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_option_label"], 99)) == "标准"
        env["lang"] = 1
        assert [_read_cstr(uc, call(syms["z502_ai_other_menu_option_label"], i)) for i in range(5)] == [
            "Normal", "All", "Animal", "Airplanes", "People+Vehicle"
        ]
        env["lang"] = 8
        for canon, zh_short, en_short in (
            (0, "标准", "Normal"), (1, "全部", "All"), (2, "动物", "Animal"),
            (3, "飞机", "Plane"), (4, "人+CAR", "Ppl+Veh"),
        ):
            call(syms["z502_persist_set_field_w2"], 5, 7, canon)
            ui = call(syms["z502_ai_other_menu_get"])
            assert _read_cstr(uc, call(syms["z502_ai_other_menu_short"], ui)) == zh_short
            env["lang"] = 1
            assert _read_cstr(uc, call(syms["z502_ai_other_menu_short"], ui)) == en_short
            env["lang"] = 8
        call(syms["z502_ai_other_menu_pick"], 1)
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 1
        assert call(syms["z502_ai_other_menu_get"]) == 1
        for ui_idx in (2, 3, 4):
            call(syms["z502_ai_other_menu_pick"], ui_idx)
            assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == ui_idx
            assert call(syms["z502_ai_other_menu_get"]) == ui_idx
        call(syms["z502_ai_other_menu_pick"], 99)
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 0

        env["files"].clear()
        env["dir_extra"].clear()
        call(syms["z502_persist_set_field_w2"], 5, 7, 4)
        _boot_reset()
        env["opens"].clear()
        assert call(syms["z502_ai_other_menu_count"]) == 5
        assert call(syms["z502_ai_other_menu_get"]) == 4
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_short"], 4)) == "人+CAR"
        assert env["opens"] == [], "other parent row must not scan SD after boot"
        call(syms["z502_ai_other_menu_open"])
        assert len(env["opens"]) > 0
        assert call(syms["z502_ai_other_menu_count"]) == 1
        assert call(syms["z502_ai_other_menu_get"]) == 0
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_short"], 0)) == "标准"
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 0
        st_now = _st()
        assert (((st_now >> 5) & 0x1F) & 0x1E) == 0x1E

        env["files"]["A:\\PCNNP700.BIN"] = b"a"
        env["files"]["A:\\PCNNP750.BIN"] = b"a"
        call(syms["z502_persist_set_field_w2"], 5, 7, 4)
        _boot_reset()
        env["opens"].clear()
        assert call(syms["z502_ai_other_menu_count"]) == 5
        assert call(syms["z502_ai_other_menu_get"]) == 4
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_short"], 4)) == "人+CAR"
        assert env["opens"] == []
        call(syms["z502_ai_other_menu_open"])
        assert len(env["opens"]) > 0
        assert call(syms["z502_ai_other_menu_count"]) == 2
        assert call(syms["z502_ai_other_menu_get"]) == 1
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_short"], 1)) == "人+CAR"
        env["opens"].clear()
        call(syms["z502_ai_other_menu_open"])
        assert len(env["opens"]) > 0, "each submenu open rescans available files"

        # PASS 6.6: Other-subject partial-apply failure rollback (boot auto-sync & live pick)
        stock_animal_pay = stock[a_rom - 0x40160000 + a_hoff : a_rom - 0x40160000 + a_hoff + a_plen]
        # Case A: boot auto-sync with persisted All (1); Animal succeeds, Airplane missing ->
        #         must clear Word2 AI_OTHER, revert outer summary to Normal, and restore Animal slot to stock ROM!
        env["files"].clear()
        env["dir_extra"].clear()
        env["files"]["A:\\PCNNP740.BIN"] = animal_raw_pcnnp
        uc.mem_write(animal_slot_va + a_hoff, stock_animal_pay)
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        call(syms["z502_persist_set_field_w2"], 5, 7, 1)  # All
        _boot_reset()
        _set_gate_ticks(15)
        call(syms["z502_ai_models_tick"])  # slot 0 (Bird Stock fast path)
        call(syms["z502_ai_models_tick"])  # slot 1 (Animal custom applied)
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, 32)) == animal_pay[:32]
        call(syms["z502_ai_models_tick"])  # slot 2 (Airplane missing -> triggers rollback)
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 0, "boot failure must clear Word2 AI_OTHER"
        assert call(syms["z502_ai_other_menu_get"]) == 0
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_short"], 0)) == "标准"
        st_rb = _st()
        assert (st_rb & 0x10000000) == 0, "rollback must clear fresh_boot bit"
        assert (((st_rb >> 5) & 0x1F) & 0x1E) == 0x1E, "rollback must set live bits on OTHER_SLOTS"
        for _ in range(4):
            call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == stock_animal_pay, (
            "Animal slot written before Airplane failure must be restored to stock ROM"
        )
        assert (_st() & 0x1F) == 0x1F and ((_st() >> 5) & 0x1F) == 0

        # Case B: live menu pick All with Airplane missing -> Animal slot must also be rolled back to stock ROM
        env["files"].clear()
        env["files"]["A:\\PCNNP740.BIN"] = animal_raw_pcnnp
        env["files"]["A:\\PCNNP754.BIN"] = b"x"
        env["files"]["A:\\PCNNP700.BIN"] = b"x"
        env["files"]["A:\\PCNNP750.BIN"] = b"x"
        call(syms["z502_ai_other_menu_open"])
        call(syms["z502_ai_other_menu_pick"], 1)  # All
        del env["files"]["A:\\PCNNP754.BIN"]  # Airplane vanishes before tick
        call(syms["z502_ai_models_tick"])  # slot 1 Animal custom written
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, 32)) == animal_pay[:32]
        call(syms["z502_ai_models_tick"])  # slot 2 Airplane fails -> triggers full OTHER rollback
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 0
        for _ in range(4):
            call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == stock_animal_pay, (
            "live pick mid-failure must restore already-written Animal slot to stock ROM"
        )
        assert (_st() & 0x1F) == 0x1F and ((_st() >> 5) & 0x1F) == 0

        # Case C: stock rollback itself fails (bad pool_base) -> must terminate without infinite retry loop
        uc.mem_write(IPU_POOL_BASE_PTR_VA, struct.pack("<Q", 0))
        call(syms["z502_ai_other_menu_pick"], 0)  # Stock (marks OTHER_SLOTS live=1)
        for _ in range(4):
            call(syms["z502_ai_models_tick"])
        assert (_st() & 0x1F) == 0x1F and ((_st() >> 5) & 0x1F) == 0, "failed stock restore must not loop forever"
        uc.mem_write(IPU_POOL_BASE_PTR_VA, struct.pack("<Q", MOCK_POOL_VA))
        print("PASS 6.6: Other-subject boot/live partial-apply failure rollback & no-loop guard OK")

        # PASS 6.7: Rollback-stage BUSY retries indefinitely with non-blocking single trylock (0 sleeps)
        # 6.7a: boot auto-sync All -> Animal written, Airplane missing -> BUSY for 6 ticks -> release -> restored
        env["files"].clear()
        env["dir_extra"].clear()
        env["files"]["A:\\PCNNP740.BIN"] = animal_raw_pcnnp
        uc.mem_write(animal_slot_va + a_hoff, stock_animal_pay)
        call(syms["z502_persist_set_field_w4"], 6, 0x7F, 0)
        call(syms["z502_persist_set_field_w2"], 5, 7, 1)  # All
        _boot_reset()
        _set_gate_ticks(15)
        call(syms["z502_ai_models_tick"])  # slot 0 Bird stock fast path
        call(syms["z502_ai_models_tick"])  # slot 1 Animal custom written
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, 32)) == animal_pay[:32]
        call(syms["z502_ai_models_tick"])  # slot 2 Airplane missing -> enters rollback
        assert call(syms["z502_persist_get_field_w2"], 5, 7, 0) == 0
        assert _read_cstr(uc, call(syms["z502_ai_other_menu_short"], 0)) == "标准"
        env["mtx_busy_count"] = 100
        sleeps_before = env["sleeps"]
        for _ in range(6):
            call(syms["z502_ai_models_tick"])
            st_b = _st()
            assert ((st_b >> 22) & 0xF) == 12, f"expected BUSY(12), got {(st_b >> 22) & 0xF}"
            assert ((st_b >> 0) & 0x1F) & 0x2 == 0, "Animal slot must stay unsynced while rollback BUSY"
            assert ((st_b >> 5) & 0x1F) & 0x2 == 0x2, "Animal slot must keep live=1 while rollback BUSY"
        assert env["sleeps"] == sleeps_before, "rollback trylock must NEVER sleep/block CaptureService"
        # Release lock -> Animal restores to stock ROM and remaining slots sync cleanly
        env["mtx_busy_count"] = 0
        for _ in range(4):
            call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == stock_animal_pay
        assert (_st() & 0x1F) == 0x1F and ((_st() >> 5) & 0x1F) == 0 and ((_st() >> 22) & 0xF) == 0

        # 6.7b: live menu pick All mid-failure -> BUSY for 5 ticks (0 sleeps) -> release -> restored
        env["files"].clear()
        env["files"]["A:\\PCNNP740.BIN"] = animal_raw_pcnnp
        env["files"]["A:\\PCNNP754.BIN"] = b"x"
        env["files"]["A:\\PCNNP700.BIN"] = b"x"
        env["files"]["A:\\PCNNP750.BIN"] = b"x"
        call(syms["z502_ai_other_menu_open"])
        call(syms["z502_ai_other_menu_pick"], 1)  # All
        del env["files"]["A:\\PCNNP754.BIN"]
        call(syms["z502_ai_models_tick"])  # slot 1 Animal custom written
        call(syms["z502_ai_models_tick"])  # slot 2 Airplane fails -> enters rollback
        env["mtx_busy_count"] = 100
        sleeps_before = env["sleeps"]
        for _ in range(5):
            call(syms["z502_ai_models_tick"])
            assert ((_st() >> 0) & 0x2) == 0 and ((_st() >> 5) & 0x2) == 0x2
        assert env["sleeps"] == sleeps_before
        env["mtx_busy_count"] = 0
        for _ in range(4):
            call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(animal_slot_va + a_hoff, a_plen)) == stock_animal_pay
        assert (_st() & 0x1F) == 0x1F and ((_st() >> 5) & 0x1F) == 0

        # 6.7c: Bird rollback BUSY retry (including mtx handle==0 -> BUSY) -> release -> restored
        env["files"].clear()
        env["files"]["A:\\AI_MODELS\\PCNNP744_V4.BIN"] = bird_v4_z8m1
        call(syms["z502_ai_bird_menu_open"])
        call(syms["z502_ai_bird_menu_pick"], 1)  # V4
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, 32)) == bird_v4_pay[:32]
        # Switch to Stock while lock handle is 0, then lock busy -> must keep retrying without sleep
        uc.mem_write(IPU_MTX_SVC_VA, struct.pack("<I", 0))
        call(syms["z502_ai_bird_menu_pick"], 0)  # Stock (sync=0, live=1)
        sleeps_before = env["sleeps"]
        call(syms["z502_ai_models_tick"])
        assert ((_st() >> 22) & 0xF) == 12 and ((_st() >> 0) & 1) == 0 and ((_st() >> 5) & 1) == 1
        uc.mem_write(IPU_MTX_SVC_VA, struct.pack("<I", 1))
        env["mtx_busy_count"] = 100
        for _ in range(5):
            call(syms["z502_ai_models_tick"])
            assert ((_st() >> 0) & 1) == 0 and ((_st() >> 5) & 1) == 1
        assert env["sleeps"] == sleeps_before
        env["mtx_busy_count"] = 0
        call(syms["z502_ai_models_tick"])
        assert bytes(uc.mem_read(bird_slot_va + b_hoff, b_plen)) == stock_bird_pay
        assert (_st() & 0x1F) == 0x1F and ((_st() >> 5) & 0x1F) == 0 and ((_st() >> 22) & 0xF) == 0
        print("PASS 6.7: Rollback non-blocking trylock BUSY continuous retry (boot/live/Bird, 0 sleeps) OK")

        uc.mem_write(MOCK_HEAP_BASE, b"123456789")
        assert call(syms["z502_ai_crc32"], MOCK_HEAP_BASE, 9) == 0xCBF43926
        assert env["reg_checks"] > 100
        print(
            f"PASS 6: edge branches, persist isolation, Other-preset state bits, CRC32, "
            f"x18..x29/SP guard across {env['reg_checks']} calls OK"
        )

    print("AI MODELS TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
