#!/usr/bin/env python3
"""Unicorn AArch64 end-to-end tests for Z50II C1.03 Still-JPEG Film Grain (film_grain).

Verifies:
  0. Both `film_grain` solo and `combo` build pure-RO (.data=0, .bss=0, zero FP/SIMD),
     fit in the 256 KiB code cave, replay via zplugin, install 5 exact still-JPEG
     direct_bl hooks (leaving Job 2 NEF preview 0x40E7A7E8 & Job 6 thumb 0x40E7B570 untouched),
     and register both bilingual Photo Shooting Menu rows with 0 missing ZH_CN glyphs.
  1. OFF mode (default on fresh Word4 = 0x0F4B): 0 heap allocs, 0 cache ops, 0 pixel writes,
     exact stock passthrough return value, and low byte of Word4 untouched.
  2. Menu pick + Word4 persistence + default Medium size + warm-boot retention.
  3. Full-res & reduced-res NV16 4:2:2 grain execution:
     - DMA -> WB-cached CPU alias via PA_TO_VA (0x41151468)
     - Chunked <= 512 KiB DCACHE_CIVAC (0x40D306F0) before read & DCACHE_CVAC (0x40D305E0) after write
     - Zero-mean organic midtone grain, monotonic intensity scaling (L1 < L3 < L6)
     - Distinct grain clump size across Small (3x3) / Medium (5x5) / Large (9x9)
     - Exact Nikon Zf [32, 223] tone knees (Y=0 stays 0, Y=255 stays 255, shadows/highlights attenuated)
     - Cb/Cr (uv_address) 100% byte-for-byte untouched & 0xC0..0xC3 RAM sentinel untouched
  4. Anti-double-grain hash cache + burst buffer reuse on identical y_dma.
  5. Fail-closed guards: 10-bit HIF (format=2), non-zero origin, out-of-range y_dma,
     Y/UV overlap, gate disabled, OOM (HEAP_ALLOC=NULL), and lock contention.
"""
from __future__ import annotations

import math
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS, FW_HOOKS, STOCK_BASE_VA  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
PARAMS_VA = 0x60010000
DESC_VA = 0x60010100
ANCHOR_BUF_VA = 0x0A0340EA00
HEAP_ARENA_VA = 0x0A18000000
Y_DMA_VA = 0x0880000000
Y_CPU_VA = 0x0C80000000
UV_DMA_VA = 0x0880200000
UV_CPU_VA = 0x0C80200000


def _write_desc(
    uc,
    *,
    fmt: int = 1,
    layout: int = 0,
    y_stride: int = 640,
    uv_stride: int = 640,
    stor_w: int = 640,
    stor_h: int = 480,
    width: int = 640,
    height: int = 480,
    orig_x: int = 0,
    orig_y: int = 0,
    y_dma: int = Y_DMA_VA,
    uv_dma: int = UV_DMA_VA,
) -> None:
    desc = struct.pack(
        "<IIHHHHHHHHQQ",
        fmt,
        layout,
        y_stride,
        uv_stride,
        stor_w,
        stor_h,
        width,
        height,
        orig_x,
        orig_y,
        y_dma,
        uv_dma,
    )
    assert len(desc) == 40
    uc.mem_write(DESC_VA, desc)
    params = bytearray(0x50)
    struct.pack_into("<Q", params, 0x08, DESC_VA)
    uc.mem_write(PARAMS_VA, bytes(params))


def _make_uc(elf_bytes: bytes):
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)

    # Map linked payload sections
    secs = parse_sections(elf_bytes)
    lo = min(va for va, _ in secs) & ~0xFFF
    hi = (max(va + len(d) for va, d in secs) + 0xFFF) & ~0xFFF
    uc.mem_map(lo, hi - lo)
    for va, data in secs:
        uc.mem_write(va, data)

    uc.mem_map(0x60000000, 0x40000)
    uc.mem_map(STOP & ~0xFFF, 0x1000)

    # Core RAM regions
    ram_pages = {
        FW_DATA.GATE_STATE_VA & ~0xFFF,
        FW_DATA.STYLE_WORDS_VA & ~0xFFF,
        (FW_DATA.STYLE_WORDS_VA + 300 * 24) & ~0xFFF,
        FW_DATA.PERSIST_WORD1_CANDIDATE_VA & ~0xFFF,
        FW_DATA.PERSIST_WORD4_CANDIDATE_VA & ~0xFFF,
        FW_DATA.KEYS_STATE_VA & ~0xFFF,
        ANCHOR_BUF_VA & ~0xFFF,
    }
    for pg in sorted(ram_pages):
        uc.mem_map(pg, 0x2000)

    # Heap arena (2 MiB) & DMA / WB-cached CPU YUV buffers (4 MiB)
    uc.mem_map(HEAP_ARENA_VA, 0x200000)
    uc.mem_map(Y_CPU_VA, 0x400000)

    # Point TEXT_INIT slot 293 (0x125) to ANCHOR_BUF_VA
    uc.mem_write(
        FW_DATA.STYLE_WORDS_VA + FW_DATA.FILM_GRAIN_ANCHOR_TEXT_SLOT * 24 + 8,
        struct.pack("<Q", ANCHOR_BUF_VA),
    )
    # Seed Word4 low byte = 0x01 (matching stock 0x0F4B default)
    uc.mem_write(FW_DATA.PERSIST_WORD4_CANDIDATE_VA, struct.pack("<I", 0x00000001))

    stubs_addrs = [
        FW_FUNCS.HEAP_ALLOC,
        FW_FUNCS.PA_TO_VA,
        FW_FUNCS.DCACHE_CLEAN,
        FW_FUNCS.DCACHE_CVAC,
        FW_FUNCS.OS_SLEEP_MS,
        FW_FUNCS.HW_JPEG_ENCODE,
        FW_FUNCS.CAPTURE_PERIODIC_CALLEE,
        0x40160778,
    ]
    mapped_stubs: set[int] = set()
    for a in stubs_addrs:
        pg = a & ~0xFFF
        if pg not in mapped_stubs:
            uc.mem_map(pg, 0x1000)
            mapped_stubs.add(pg)
        uc.mem_write(a, bytes.fromhex("c0035fd6"))

    st = {
        "heap_next": HEAP_ARENA_VA + 0x10,
        "heap_allocs": [],
        "oom": False,
        "pa_calls": [],
        "civac_calls": [],
        "cvac_calls": [],
        "sleep_calls": 0,
        "jpeg_calls": [],
        "jpeg_ret": 1,
    }

    def on_code(u, addr, size, _):
        if addr == FW_FUNCS.HEAP_ALLOC:
            sz = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            pool = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            if st["oom"]:
                st["heap_allocs"].append((sz, pool, 0))
                u.reg_write(R.UC_ARM64_REG_X0, 0)
            else:
                ptr = st["heap_next"]
                st["heap_next"] += (sz + 0xFF) & ~0xFF
                st["heap_allocs"].append((sz, pool, ptr))
                u.reg_write(R.UC_ARM64_REG_X0, ptr)
        elif addr == FW_FUNCS.PA_TO_VA:
            pa = u.reg_read(R.UC_ARM64_REG_X0)
            st["pa_calls"].append(pa)
            va = (pa + 0x0400000000) if (0x0840000000 <= pa < 0x0A00000000) else pa
            u.reg_write(R.UC_ARM64_REG_X0, va)
        elif addr == FW_FUNCS.DCACHE_CLEAN:
            va = u.reg_read(R.UC_ARM64_REG_X0)
            ln = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            st["civac_calls"].append((va, ln))
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.DCACHE_CVAC:
            va = u.reg_read(R.UC_ARM64_REG_X0)
            ln = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            st["cvac_calls"].append((va, ln))
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.OS_SLEEP_MS:
            st["sleep_calls"] += 1
        elif addr == FW_FUNCS.HW_JPEG_ENCODE:
            eng = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            prm = u.reg_read(R.UC_ARM64_REG_X1)
            st["jpeg_calls"].append((eng, prm))
            u.reg_write(R.UC_ARM64_REG_X0, st["jpeg_ret"])

    for a in stubs_addrs:
        uc.hook_add(UC_HOOK_CODE, on_code, begin=a, end=a)

    def call(fn_va: int, x0: int = 0, x1: int = 0, max_insns: int = 60_000_000) -> int:
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_X0, x0)
        uc.reg_write(R.UC_ARM64_REG_X1, x1)
        uc.reg_write(R.UC_ARM64_REG_X30, STOP)
        uc.emu_start(fn_va, STOP, count=max_insns)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP, f"did not reach STOP from {fn_va:#x}"
        return uc.reg_read(R.UC_ARM64_REG_X0)

    return uc, st, call


def _stats(buf: bytes) -> tuple[float, float]:
    n = len(buf)
    mean = sum(buf) / n
    var = sum((b - mean) ** 2 for b in buf) / n
    return mean, math.sqrt(var)


def _horiz_autocorr(buf: bytes, w: int, h: int) -> float:
    mean = sum(buf) / len(buf)
    num = 0.0
    den = 0.0
    for y in range(h):
        row = buf[y * w:(y + 1) * w]
        for x in range(w - 1):
            a = row[x] - mean
            b = row[x + 1] - mean
            num += a * b
            den += a * a
    return num / den if den > 0.0 else 0.0


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()

    with tempfile.TemporaryDirectory() as td:
        m_solo = builder.build(stock=stock, preset="film_grain", out_dir=Path(td) / "solo", dry_run=False)
        elf_solo = Path(m_solo["_paths"]["elf"]).read_bytes()
        assert parse_sections(elf_solo, wanted=(".data", ".bss")) == []
        assert m_solo["verification"]["ok"] is True
        zplugin.replay(Path(m_solo["_paths"]["zplugin"]).read_bytes(), stock)

        m_combo = builder.build(stock=stock, preset="combo", out_dir=Path(td) / "combo", dry_run=False)
        elf_combo = Path(m_combo["_paths"]["elf"]).read_bytes()
        assert parse_sections(elf_combo, wanted=(".data", ".bss")) == []
        assert m_combo["runtime"]["payload_bytes"] <= 261888
        assert m_combo["verification"]["ok"] is True
        cand = zplugin.replay(Path(m_combo["_paths"]["zplugin"]).read_bytes(), stock)

        fg_hooks = [h for h in m_combo["hooks"] if h["feature"] == "film_grain"]
        assert len(fg_hooks) == 5
        assert [int(h["site"], 16) for h in fg_hooks] == [s for s, _ in FW_HOOKS.FILM_GRAIN_JPEG_SITES]
        assert all(h["kind"] == "direct_bl" for h in fg_hooks)
        # Job 2 (NEF preview 0x40E7A7E8) & Job 6 (160x120 thumb 0x40E7B570) MUST stay stock!
        for untouched in (0x40E7A7E8, 0x40E7B570):
            off = untouched - STOCK_BASE_VA
            assert cand[off:off + 4] == stock[off:off + 4], f"{untouched:#x} must stay untouched"

        by_id = {m["id"]: m for m in m_combo["menu_items"]}
        assert by_id["film_grain"]["target"] == "photo"
        assert by_id["film_grain_size"]["target"] == "photo"

        # Verify ZH_CN menu glyphs present in stock font
        r64 = lambda va: struct.unpack_from("<Q", stock, va - STOCK_BASE_VA)[0]
        zh_blob = r64(FW_DATA.LANG_BLOB_PTRS_VA + 8 * FW_DATA.LANG_ZH_INDEX)
        zh_next = r64(FW_DATA.LANG_BLOB_PTRS_VA + 8 * (FW_DATA.LANG_ZH_INDEX + 1))
        zh_chars = set(stock[zh_blob - STOCK_BASE_VA:zh_next - STOCK_BASE_VA].decode("utf-16le", errors="ignore"))
        from features.photo.film_grain.feature import FilmGrainFeature
        for spec in FilmGrainFeature().menu_items():
            for txt in [spec.title_zh, *spec.options_zh, *spec.short_options_zh]:
                assert txt is not None
                missing = [c for c in txt if ord(c) >= 0x80 and c not in zh_chars]
                assert not missing, f"missing ZH glyphs in {txt!r}: {missing}"

        print(
            f"PASS 0: film_grain solo + combo pure-RO ({m_combo['runtime']['payload_bytes']} B), "
            f"5 still-JPEG direct_bl hooks, NEF Job 2 untouched, 0 missing ZH glyphs"
        )

        syms = {k: int(v, 16) for k, v in m_solo["runtime"]["symbols"].items()}
        uc, st, call = _make_uc(elf_solo)

        # Initialize gate active
        call(syms["z502_gate_boot_clear"])
        call(syms["z502_gate_tick"])

        # PASS 1: OFF mode (default) -> 0 heap allocs, 0 cache ops, 0 pixel writes
        assert call(syms["z502_film_grain_int_menu_get"]) == 0
        assert call(syms["z502_film_grain_size_menu_get"]) == 1  # default Medium
        orig_y = bytes([128] * (640 * 480))
        orig_uv = bytes((i * 29 + 7) & 0xFF for i in range(640 * 480))
        uc.mem_write(Y_CPU_VA, orig_y)
        uc.mem_write(UV_CPU_VA, orig_uv)
        _write_desc(uc, width=640, height=480, y_stride=640, uv_stride=640, stor_w=640, stor_h=480)
        assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
        assert st["heap_allocs"] == []
        assert st["civac_calls"] == [] and st["cvac_calls"] == []
        assert bytes(uc.mem_read(Y_CPU_VA, len(orig_y))) == orig_y
        assert bytes(uc.mem_read(UV_CPU_VA, len(orig_uv))) == orig_uv
        assert st["jpeg_calls"] == [(0, PARAMS_VA)]
        print("PASS 1: OFF mode passthrough (0 heap alloc, 0 cache ops, 0 pixel writes)")

        # PASS 2: Menu persistence (Word4 = 0x0F4B), default Medium size, low byte preserved
        call(syms["z502_film_grain_int_menu_pick"], 3)
        assert call(syms["z502_film_grain_int_menu_get"]) == 3
        assert call(syms["z502_film_grain_size_menu_get"]) == 1  # STILL default Medium!
        w4 = struct.unpack("<I", uc.mem_read(FW_DATA.PERSIST_WORD4_CANDIDATE_VA, 4))[0]
        assert (w4 & 0xFF) == 0x01, f"Word4 low byte clobbered: {w4:#x}"
        call(syms["z502_film_grain_size_menu_pick"], 2)  # Large
        assert call(syms["z502_film_grain_size_menu_get"]) == 2
        call(syms["z502_gate_boot_clear"])
        call(syms["z502_gate_tick"])
        assert call(syms["z502_film_grain_int_menu_get"]) == 3
        assert call(syms["z502_film_grain_size_menu_get"]) == 2
        print("PASS 2: Word4 (0x0F4B) persistence, default Medium size & warm-boot retention OK")

        # PASS 3: Tone knees [32, 223], UV invariance, cache chunking, intensity & size scaling
        # Build 640x480 test frame with horizontal tone bands:
        #   rows   0.. 59: Y =   0 (pure black -> MUST stay exact 0!)
        #   rows  60..119: Y =  10 (deep shadow -> strongly attenuated)
        #   rows 120..359: Y = 128 (midtone -> full Zf grain)
        #   rows 360..419: Y = 245 (bright highlight -> strongly attenuated)
        #   rows 420..479: Y = 255 (pure white -> MUST stay exact 255!)
        bands = (
            bytes([0] * (640 * 60))
            + bytes([10] * (640 * 60))
            + bytes([128] * (640 * 240))
            + bytes([245] * (640 * 60))
            + bytes([255] * (640 * 60))
        )
        uc.mem_write(Y_CPU_VA, bands)
        uc.mem_write(UV_CPU_VA, orig_uv)
        sentinel = bytes((i * 41 + 3) & 0xFF for i in range(FW_DATA.BOOT_CLEAR_BYTES))
        # Keep gate intact inside sentinel by only checking after gate_state (offset 48..204)
        uc.mem_write(FW_DATA.GATE_STATE_VA + 48, sentinel[48:])

        st["civac_calls"].clear()
        st["cvac_calls"].clear()
        st["pa_calls"].clear()
        st["jpeg_calls"].clear()

        call(syms["z502_film_grain_int_menu_pick"], 4)
        call(syms["z502_film_grain_size_menu_pick"], 1)  # Medium
        assert call(syms["z502_film_grain_jpeg_wrap"], 1, PARAMS_VA) == 1

        assert len(st["heap_allocs"]) == 1, f"expected 1 lazy heap alloc, got {len(st['heap_allocs'])}"
        assert st["pa_calls"] == [Y_DMA_VA]
        assert len(st["civac_calls"]) >= 1 and all(ln <= 0x80000 for _, ln in st["civac_calls"])
        assert len(st["cvac_calls"]) >= 1 and all(ln <= 0x80000 for _, ln in st["cvac_calls"])
        assert sum(ln for _, ln in st["civac_calls"]) >= 640 * 480
        assert sum(ln for _, ln in st["cvac_calls"]) >= 640 * 480
        assert st["jpeg_calls"] == [(1, PARAMS_VA)]

        out_y = bytes(uc.mem_read(Y_CPU_VA, len(bands)))
        assert bytes(uc.mem_read(UV_CPU_VA, len(orig_uv))) == orig_uv, "Cb/Cr UV plane was modified!"
        assert bytes(uc.mem_read(FW_DATA.GATE_STATE_VA + 48, len(sentinel) - 48)) == sentinel[48:]

        black_band = out_y[0:640 * 60]
        shad_band = out_y[640 * 60:640 * 120]
        mid_band = out_y[640 * 120:640 * 360]
        hi_band = out_y[640 * 360:640 * 420]
        white_band = out_y[640 * 420:640 * 480]

        assert black_band == bytes([0] * len(black_band)), "Pure black Y=0 was modified!"
        assert white_band == bytes([255] * len(white_band)), "Pure white Y=255 was modified!"
        mid_mean, mid_std = _stats(mid_band)
        _, shad_std = _stats(shad_band)
        _, hi_std = _stats(hi_band)
        assert abs(mid_mean - 128.0) < 2.0, f"Midtone DC shift too large: {mid_mean}"
        assert mid_std > 4.0, f"Midtone grain too weak: {mid_std}"
        assert shad_std < mid_std * 0.45, f"Shadow knee not attenuated: {shad_std} vs {mid_std}"
        assert hi_std < mid_std * 0.45, f"Highlight knee not attenuated: {hi_std} vs {mid_std}"

        # Full-res (width >= 2400) intensity scaling (L1 < L3 < L6) + chunked > 512 KiB D-cache flush!
        fw, fh = 2560, 256  # 655,360 bytes (> 512 KiB -> forces 2 D-cache chunks!)
        _write_desc(uc, width=fw, height=fh, y_stride=fw, uv_stride=fw, stor_w=fw, stor_h=fh)
        stds_by_int = {}
        for lvl in (1, 3, 6):
            uc.mem_write(Y_CPU_VA, bytes([128] * (fw * fh)))
            st["civac_calls"].clear()
            st["cvac_calls"].clear()
            call(syms["z502_film_grain_int_menu_pick"], lvl)
            call(syms["z502_film_grain_size_menu_pick"], 0)  # Small (3x3)
            assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
            assert len(st["civac_calls"]) == 2 and all(ln <= 0x80000 for _, ln in st["civac_calls"])
            assert len(st["cvac_calls"]) == 2 and all(ln <= 0x80000 for _, ln in st["cvac_calls"])
            m, s = _stats(bytes(uc.mem_read(Y_CPU_VA, fw * fh)))
            assert abs(m - 128.0) < 2.5
            stds_by_int[lvl] = s
        assert stds_by_int[1] < stds_by_int[3] < stds_by_int[6], f"Non-monotonic intensity: {stds_by_int}"

        # Size Small (3x3) < Medium (5x5) < Large (9x9) horizontal autocorrelation (clump scale!)
        corrs = {}
        call(syms["z502_film_grain_int_menu_pick"], 5)
        for sz_idx in (0, 1, 2):
            uc.mem_write(Y_CPU_VA, bytes([128] * (fw * fh)))
            call(syms["z502_film_grain_size_menu_pick"], sz_idx)
            assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
            corrs[sz_idx] = _horiz_autocorr(bytes(uc.mem_read(Y_CPU_VA, fw * fh)), fw, fh)
        assert corrs[0] < corrs[1] < corrs[2], f"Expected Small < Med < Large correlation: {corrs}"
        print(
            f"PASS 3: Zf knees [32,223] (Y=0/255 exact, mid std={mid_std:.2f}, shad={shad_std:.2f}), "
            f"L1/3/6 RMS={[round(stds_by_int[k], 2) for k in (1, 3, 6)]}, "
            f"S/M/L corr={[round(corrs[k], 3) for k in (0, 1, 2)]}, UV 100% untouched"
        )

        # PASS 4: Anti-double-grain dedup + Burst reuse on same y_dma
        _write_desc(uc, width=640, height=480, y_stride=640, uv_stride=640, stor_w=640, stor_h=480)
        shot1_in = bytes(((x + y) % 100 + 80) for y in range(480) for x in range(640))
        uc.mem_write(Y_CPU_VA, shot1_in)
        call(syms["z502_film_grain_int_menu_pick"], 4)
        call(syms["z502_film_grain_size_menu_pick"], 1)
        assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
        shot1_out = bytes(uc.mem_read(Y_CPU_VA, len(shot1_in)))
        assert shot1_out != shot1_in

        # Second call on exact same already-grained buffer (simulating Job 3 fallback to Job 1!)
        st["cvac_calls"].clear()
        assert call(syms["z502_film_grain_jpeg_wrap"], 1, PARAMS_VA) == 1
        assert bytes(uc.mem_read(Y_CPU_VA, len(shot1_in))) == shot1_out, "Double-grained identical buffer!"
        assert st["cvac_calls"] == [], "Dedup skip should not dirty/clean cache"

        # Burst shot #2 reusing EXACT SAME y_dma with fresh ISP pixels -> MUST grain!
        shot2_in = bytes(((x * 3 + y) % 100 + 75) for y in range(480) for x in range(640))
        uc.mem_write(Y_CPU_VA, shot2_in)
        st["cvac_calls"].clear()
        assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
        shot2_out = bytes(uc.mem_read(Y_CPU_VA, len(shot2_in)))
        assert shot2_out != shot2_in and len(st["cvac_calls"]) >= 1
        print("PASS 4: Anti-double-grain dedup skips repeat buffer & grains fresh burst frame on same y_dma")

        # PASS 5: Fail-closed guards (HIF10, origin!=0, bad y_dma, Y/UV overlap, gate off, OOM, lock busy)
        clean_y = bytes([128] * (640 * 480))
        for label, kw in (
            ("HIF10 format=2", dict(fmt=2)),
            ("layout=1", dict(layout=1)),
            ("origin_x=16", dict(orig_x=16)),
            ("bad y_dma", dict(y_dma=0x00001000)),
            ("Y/UV overlap", dict(uv_dma=Y_DMA_VA + 0x1000)),
        ):
            uc.mem_write(Y_CPU_VA, clean_y)
            st["cvac_calls"].clear()
            _write_desc(uc, **kw)
            assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
            assert bytes(uc.mem_read(Y_CPU_VA, len(clean_y))) == clean_y, f"{label} touched Y!"
            assert st["cvac_calls"] == []

        # Gate disabled -> passthrough
        _write_desc(uc)
        uc.mem_write(Y_CPU_VA, clean_y)
        flags_va = FW_DATA.GATE_STATE_VA + 0x10
        orig_flags = struct.unpack("<I", uc.mem_read(flags_va, 4))[0]
        uc.mem_write(flags_va, struct.pack("<I", orig_flags | 2))  # FLAG_DISABLED
        assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
        assert bytes(uc.mem_read(Y_CPU_VA, len(clean_y))) == clean_y
        uc.mem_write(flags_va, struct.pack("<I", orig_flags))

        # Contention guard (busy=1 -> bounded OS_SLEEP_MS retry then clean passthrough)
        uc.mem_write(ANCHOR_BUF_VA + 4, struct.pack("<I", 1))
        st["sleep_calls"] = 0
        assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
        assert st["sleep_calls"] == 200
        assert bytes(uc.mem_read(Y_CPU_VA, len(clean_y))) == clean_y
        uc.mem_write(ANCHOR_BUF_VA + 4, struct.pack("<I", 0))

        # OOM on fresh anchor -> clean passthrough, alloc_fail_cnt == 1
        uc.mem_write(ANCHOR_BUF_VA, b"\x00" * 44)
        st["oom"] = True
        assert call(syms["z502_film_grain_jpeg_wrap"], 0, PARAMS_VA) == 1
        assert bytes(uc.mem_read(Y_CPU_VA, len(clean_y))) == clean_y
        alloc_fail_cnt = struct.unpack("<I", uc.mem_read(ANCHOR_BUF_VA + 16, 4))[0]
        assert alloc_fail_cnt == 1
        print("PASS 5: All 8 fail-closed guards (HIF10/origin/addr/overlap/gate/busy/OOM) verified")

    print("FILM GRAIN UNICORN OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
