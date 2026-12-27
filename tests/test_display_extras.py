"""Unicorn AArch64 emulation test for v1.10.0 display extras:
  - Item 6: Shutter Count in Setup -> Firmware Version (0x2EB)
  - Item 5: Live Lens Focal Length & Focus Distance HUD (lens_hud)
  - Item 2: Live View Aspect Ratio Frame Guides (frame_guides)
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm64_const import (
    UC_ARM64_REG_LR,
    UC_ARM64_REG_SP,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X2,
    UC_ARM64_REG_X3,
    UC_ARM64_REG_X4,
    UC_ARM64_REG_X5,
    UC_ARM64_REG_X6,
    UC_ARM64_REG_X7,
)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from features import resolve_features
from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS as FW_FN
from z502patch import builder, zplugin

CODE_BASE = 0x401B0000
CODE_SIZE = 0x00100000
STUB_BASE = 0x40000000
STUB_SIZE = 0x02000000
RAM_BASE  = 0x0A03000000
RAM_SIZE  = 0x01000000
STACK_VA  = 0x0A03F00000
SENTINEL  = 0x401A0000


def _build_combo() -> tuple[bytes, dict[str, int]]:
    import tempfile
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="combo", out_dir=Path(td), dry_run=False)
        cand = zplugin.replay(Path(manifest["_paths"]["zplugin"]).read_bytes(), stock)
    payload_off = 0x401B0100 - 0x40160000
    payload_len = manifest["runtime"]["payload_bytes"]
    syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}
    return cand[payload_off : payload_off + payload_len], syms


def main() -> None:
    payload, syms = _build_combo()
    print(f"combo built: {len(payload)} B pure-RO")

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(STUB_BASE, STUB_SIZE)
    uc.mem_map(RAM_BASE, RAM_SIZE)
    uc.mem_write(CODE_BASE + 0x100, payload)

    # Zero-initialized gate state (valid magic, features enabled)
    gate_va = FW_DATA.GATE_STATE_VA
    uc.mem_write(gate_va, struct.pack("<IIII", FW_DATA.GATE_MAGIC, FW_DATA.GATE_ABI_VERSION, FW_DATA.GATE_STRUCT_SIZE, 0))

    # Stubs
    hud_calls: list[tuple[int, int, int, str, int]] = []
    rect_calls: list[tuple[int, int, int, int, int]] = []
    flush_calls: list[int] = []
    fwver_texts: list[tuple[int, str]] = []
    shutter_count_ret = [12345]

    def read_cstr(va: int) -> str:
        raw = uc.mem_read(va, 64)
        nul = raw.find(b"\x00")
        return raw[:nul].decode("ascii", "replace") if nul >= 0 else raw.decode("ascii", "replace")

    stub_addrs = {
        FW_FN.HUD_TEXT_DRAW,
        FW_FN.OSD_DRAW_RECT,
        FW_FN.OSD_FLUSH,
        FW_FN.CAM_INFO_GET,
        FW_FN.UI_FWVER_ENTRY,
        FW_FN.UI_FWVER_IS_UPDATE,
        FW_FN.UI_WIDGET_FIND,
        FW_FN.UI_TEXT_STORE,
        FW_FN.UI_TEXT_BIND,
        FW_FN.UI_WIDGET_SET_FG,
        FW_FN.UI_WIDGET_SET_BG,
        FW_FN.UI_WIDGET_SHOW,
    }
    # Place RET (0xD65F03C0) at every stub
    for a in stub_addrs:
        uc.mem_write(a, struct.pack("<I", 0xD65F03C0))

    def on_code(u: Uc, addr: int, size: int, _ud: object) -> None:
        if addr == FW_FN.HUD_TEXT_DRAW:
            g = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            v = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            idx = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            txt = read_cstr(u.reg_read(UC_ARM64_REG_X3))
            col = u.reg_read(UC_ARM64_REG_X4) & 0xFFFFFFFF
            hud_calls.append((g, v, idx, txt, col))
        elif addr == FW_FN.OSD_DRAW_RECT:
            rva = u.reg_read(UC_ARM64_REG_X0)
            x0, y0, x1, y1 = struct.unpack("<4h", u.mem_read(rva, 8))
            col = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            rect_calls.append((x0, y0, x1, y1, col))
        elif addr == FW_FN.OSD_FLUSH:
            flush_calls.append(u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF)
        elif addr == FW_FN.CAM_INFO_GET:
            cid = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            assert cid == 0x4905, f"unexpected cam_info id {cid:#x}"
            u.reg_write(UC_ARM64_REG_X0, shutter_count_ret[0])
        elif addr == FW_FN.UI_FWVER_ENTRY:
            u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FW_FN.UI_FWVER_IS_UPDATE:
            u.reg_write(UC_ARM64_REG_X0, 0)
        elif addr == FW_FN.UI_WIDGET_FIND:
            u.reg_write(UC_ARM64_REG_X0, 0x0A03500000)
        elif addr == FW_FN.UI_TEXT_STORE:
            txt = read_cstr(u.reg_read(UC_ARM64_REG_X0))
            slot = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            fwver_texts.append((slot, txt))

    for a in stub_addrs:
        uc.hook_add(UC_HOOK_CODE, on_code, begin=a, end=a)

    def call(fn_name: str, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_VA)
        uc.reg_write(UC_ARM64_REG_LR, SENTINEL)
        regs = (
            UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
            UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X6, UC_ARM64_REG_X7,
        )
        for r, v in zip(regs, args):
            uc.reg_write(r, v)
        uc.emu_start(syms[fn_name], SENTINEL, count=200000)
        return uc.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF

    # ---- PASS 1: Item 6 (Shutter Count in Firmware Version 0x2EB) ----
    fwver_texts.clear()
    call("z502_fwver_entry", 0x0A03600000)
    assert any("SC:12345" in t for _, t in fwver_texts), f"missing SC:12345 in {fwver_texts}"
    fwver_texts.clear()
    shutter_count_ret[0] = 0x80000000  # error sentinel -> clean fallback
    call("z502_fwver_entry", 0x0A03600000)
    assert all("SC:" not in t for _, t in fwver_texts), f"unexpected SC on error: {fwver_texts}"
    print("PASS 1: Firmware Version (0x2EB) displays real Shutter Count (SC:12345) & falls back on error")

    # ---- PASS 2: Item 5 (Lens Focal Length & Focus Distance HUD) ----
    lv = FW_DATA.LV_INFO_BASE_VA
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x00")
    uc.mem_write(lv + 0x316, b"\x00")
    uc.mem_write(lv + 0x58, struct.pack("<I", 500))    # 50.0mm
    uc.mem_write(lv + 0x320, struct.pack("<i", 2400))  # 2.4m
    uc.mem_write(lv + 0x3C1, b"\x00")

    # Mode 0 (Off) -> no draw on refresh
    call("z502_lens_hud_menu_pick", 0)
    assert call("z502_lens_hud_menu_get") == 0
    hud_calls.clear()
    call("z502_lens_hud_refresh")
    assert len(hud_calls) == 0

    # Mode 1 (Focal only): 50mm
    call("z502_lens_hud_menu_pick", 1)
    assert call("z502_lens_hud_menu_get") == 1
    hud_calls.clear()
    call("z502_lens_hud_refresh")
    assert len(hud_calls) == 1 and hud_calls[0][1] == 0x3B and hud_calls[0][3] == "50mm", hud_calls

    # Mode 3 (Focal + Distance): 16.5mm 0.35m, then INF
    uc.mem_write(lv + 0x316, b"\x01")
    uc.mem_write(lv + 0x318, struct.pack("<I", 165))   # 16.5mm
    uc.mem_write(lv + 0x320, struct.pack("<i", 350))   # 0.35m
    call("z502_lens_hud_menu_pick", 3)
    hud_calls.clear()
    call("z502_lens_hud_refresh")
    assert hud_calls[0][3] == "16.5mm 0.35m", hud_calls

    uc.mem_write(lv + 0x3C1, b"\x01")  # infinity
    hud_calls.clear()
    call("z502_lens_hud_refresh")
    assert hud_calls[0][3] == "16.5mm INF", hud_calls
    print("PASS 2: Lens HUD formats 50mm / 16.5mm 0.35m / 16.5mm INF via view 0x3B + Word3 persist")

    # ---- PASS 3: Item 2 (Viewfinder Frame Guides) ----
    # Mode 0 (Off) -> 0 rects
    call("z502_frame_guides_menu_pick", 0)
    assert call("z502_frame_guides_menu_get") == 0
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_draw", 0x17)
    assert len(rect_calls) == 0 and len(flush_calls) == 0

    # Mode 1 (9:16 Vertical) on LCD Video (0x17: 0..720, 38..444, h=406 -> gw=228 -> x=246..474)
    # Now draws 2 solid black pillarbox masks (0x00) + 2 crisp 1px white inner borders (0x3A)
    call("z502_frame_guides_menu_pick", 1)
    assert call("z502_frame_guides_menu_get") == 1
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_draw", 0x17)
    assert len(rect_calls) == 4 and flush_calls == [0], (rect_calls, flush_calls)
    assert rect_calls[0] == (0, 38, 246, 444, 0x00), rect_calls
    assert rect_calls[1] == (474, 38, 720, 444, 0x00), rect_calls
    assert rect_calls[2] == (246, 38, 247, 444, 0x3A), rect_calls
    assert rect_calls[3] == (473, 38, 474, 444, 0x3A), rect_calls

    # Mode 2 (2.39:1 Cinema) on Photo LCD/EVF (0x15/0x16) -> MUST NOT draw black bars!
    call("z502_frame_guides_menu_pick", 2)
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_draw", 0x15)
    call("z502_frame_guides_draw", 0x16)
    assert len(rect_calls) == 0 and len(flush_calls) == 0, (rect_calls, flush_calls)

    # Mode 2 (2.39:1 Cinema) on LCD Video (0x17: 0..720, 38..444 -> gh=300 -> y=91..391 -> aligned 90..390)
    call("z502_frame_guides_draw", 0x17)
    assert len(rect_calls) == 4 and flush_calls == [0], (rect_calls, flush_calls)
    assert rect_calls[0][4] == 0x00 and rect_calls[1][4] == 0x00
    assert rect_calls[2][4] == 0x3A and rect_calls[3][4] == 0x3A

    # Info display screen (theme == 2) -> must NOT draw!
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x02")
    rect_calls.clear()
    call("z502_frame_guides_draw", 0x17)
    assert len(rect_calls) == 0

    # Rec-frame flush hook (view 0x01) on EVF -> draws black masks + borders then flushes EVF (1)
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x01")
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_rec_flush_hook", 1)
    assert len(rect_calls) == 4 and flush_calls == [1], (rect_calls, flush_calls)
    assert rect_calls[0][0] == 58 and rect_calls[0][2] == 664 and rect_calls[0][4] == 0x00, rect_calls

    # Verify Wave521C confWin (pop+0xD0..0xDC) for BOTH H.265 (fmt=0xC) AND H.264 (fmt=0x0)
    # without ever touching CODA9 pop+0xB8..0xC8!
    for a in (FW_FN.VPU_CHECK_ENC_OPEN_PARAM, FW_FN.MUX_MEMCPY):
        uc.mem_write(a, struct.pack("<II", 0xD2800000, 0xD65F03C0))  # mov x0, #0; ret
    pop_va = 0x0A03710000

    # 3a. H.265 4K 2.39:1 -> confWinTop=278, confWinBot=278, left=0, right=0; 0xB8..0xC8 untouched!
    call("z502_frame_guides_menu_pick", 2)  # 2.39:1
    uc.mem_write(pop_va, b"\x00" * 0x100)
    uc.mem_write(pop_va + 0x0C, struct.pack("<I", 0x0C))      # fmt = H.265 / HEVC
    uc.mem_write(pop_va + 0x14, struct.pack("<II", 3840, 2160))
    uc.mem_write(pop_va + 0x24, struct.pack("<I", 30))
    uc.mem_write(pop_va + 0x90, struct.pack("<I", 100000000))
    uc.mem_write(pop_va + 0xC0, struct.pack("<I", 2))         # Wave5 decodingRefreshType sentinel
    assert call("z502_video_bitrate_check_param", pop_va) == 0
    assert struct.unpack("<5I", uc.mem_read(pop_va + 0xB8, 20)) == (0, 0, 2, 0, 0)
    ct, cb, cl, cr = struct.unpack("<4I", uc.mem_read(pop_va + 0xD0, 16))
    assert (ct, cb, cl, cr) == (278, 278, 0, 0), (ct, cb, cl, cr)

    # 3b. H.264 1080p 9:16 (cw = (1080*9//16)&~3 = 604 -> dx=1316 -> left/right=658) + stock orig_bot=8
    call("z502_frame_guides_menu_pick", 1)  # 9:16
    uc.mem_write(pop_va, b"\x00" * 0x100)
    uc.mem_write(pop_va + 0x0C, struct.pack("<I", 0x00))      # fmt = H.264 / AVC
    uc.mem_write(pop_va + 0x14, struct.pack("<II", 1920, 1080))
    uc.mem_write(pop_va + 0x24, struct.pack("<I", 30))
    uc.mem_write(pop_va + 0x90, struct.pack("<I", 50000000))
    uc.mem_write(pop_va + 0xD4, struct.pack("<I", 8))         # stock 1088-1080 alignment bot=8
    assert call("z502_video_bitrate_check_param", pop_va) == 0
    ct, cb, cl, cr = struct.unpack("<4I", uc.mem_read(pop_va + 0xD0, 16))
    assert (ct, cb, cl, cr) == (0, 8, 658, 658), (ct, cb, cl, cr)

    # 3c. Verify tkhd display width/height sync (x19+0x518/+0x51C when dst = x19+0x12C)
    call("z502_frame_guides_menu_pick", 2)  # 2.39:1
    x19_va = 0x0A03720000
    uc.mem_write(x19_va, b"\x00" * 0x600)
    uc.mem_write(x19_va + 0x518, struct.pack("<II", 3840 << 16, 2160 << 16))
    call("z502_video_orient_tkhd_matrix", x19_va + 0x12C, x19_va + 0x400, 36)
    tw, th = struct.unpack("<II", uc.mem_read(x19_va + 0x518, 8))
    assert (tw >> 16, th >> 16) == (3840, 1604), (tw >> 16, th >> 16)
    print("PASS 3: Video Aspect Crop (Video-only Mask + Wave5 H.265/H.264 confWin + tkhd 3840x1604) OK")

    # lens HUD boundary formatting, draw hook, theme/warm color, invalid pick and gate guard
    hud_calls.clear()
    call("z502_lens_hud_menu_pick", 7)
    assert call("z502_lens_hud_menu_get") == 0
    call("z502_lens_hud_menu_pick", 0)
    uc.mem_write(0x0A03F81000, b"STOCK\x00")
    call("z502_lens_hud_draw_hook", 0x15, 0x3B, 0, 0x0A03F81000, 0x12)
    assert hud_calls[0][3] == "STOCK" and hud_calls[0][4] == 0x12
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x00")
    uc.mem_write(FW_DATA.HUD_WARM_MODE_VA, b"\x00")
    uc.mem_write(lv + 0x316, b"\x00")
    uc.mem_write(lv + 0x58, struct.pack("<I", 500))
    uc.mem_write(lv + 0x320, struct.pack("<i", 2400))
    uc.mem_write(lv + 0x3C1, b"\x00")
    call("z502_lens_hud_menu_pick", 1)
    hud_calls.clear()
    call("z502_lens_hud_draw_hook", 0x15, 0x3B, 0, 0x0A03F81000, 0x12)
    assert hud_calls[-1][3] == "50mm" and hud_calls[-1][4] == 0x12
    for focal_val, expected in ((0, "--mm"), (100000, "--mm"), (99990, "9999mm")):
        uc.mem_write(lv + 0x316, b"\x00")
        uc.mem_write(lv + 0x58, struct.pack("<I", focal_val))
        hud_calls.clear()
        call("z502_lens_hud_refresh")
        assert hud_calls[-1][3] == expected, (focal_val, hud_calls)
    uc.mem_write(lv + 0x316, b"\x01")
    uc.mem_write(lv + 0x318, struct.pack("<I", 12345))
    hud_calls.clear()
    call("z502_lens_hud_refresh")
    assert hud_calls[-1][3] == "1234.5mm", hud_calls
    uc.mem_write(lv + 0x58, struct.pack("<I", 500))
    call("z502_lens_hud_menu_pick", 2)
    for dist_mm, inf_flag, expected in (
        (0, 0, "--m"), (-5, 0, "INF"), (100000, 0, "INF"),
        (999, 0, "1.0m"), (9999, 0, "10.0m"), (10000, 0, "10m"),
    ):
        uc.mem_write(lv + 0x3C1, bytes([inf_flag]))
        uc.mem_write(lv + 0x320, struct.pack("<i", dist_mm))
        hud_calls.clear()
        call("z502_lens_hud_refresh")
        assert hud_calls[-1][3] == expected, (dist_mm, inf_flag, hud_calls)
    uc.mem_write(FW_DATA.HUD_WARM_MODE_VA, b"\x01")
    hud_calls.clear()
    call("z502_lens_hud_refresh")
    assert hud_calls[-1][4] == 0x35, hud_calls
    uc.mem_write(FW_DATA.HUD_WARM_MODE_VA, b"\x00")
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x02")
    hud_calls.clear()
    call("z502_lens_hud_refresh")
    assert hud_calls == []
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x00")
    call("z502_lens_hud_menu_pick", 1)
    uc.mem_write(lv + 0x316, b"\x00")
    uc.mem_write(lv + 0x58, struct.pack("<I", 500))
    gate_flags = struct.unpack("<I", uc.mem_read(gate_va + 0x10, 4))[0]
    uc.mem_write(gate_va + 0x10, struct.pack("<I", gate_flags | 2))
    hud_calls.clear()
    call("z502_lens_hud_refresh")
    assert hud_calls == []
    call("z502_lens_hud_draw_hook", 0x15, 0x3B, 0, 0x0A03F81000, 0x12)
    assert hud_calls[-1][3] == "STOCK" and hud_calls[-1][4] == 0x12
    uc.mem_write(gate_va + 0x10, struct.pack("<I", gate_flags))
    print("PASS lens HUD edge formats, draw hook, warm/Info theme, invalid pick and gate guard OK")

    # frame guides remaining modes, crop_dims boundaries, rec hook paths and gate guard
    uc.mem_write(FW_DATA.HUD_WARM_MODE_VA, b"\x01")
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x00")
    expected_boxes = {
        3: (72000 // 235 & ~1, 38 + (406 - (72000 // 235 & ~1)) // 2 & ~1),
        4: (406 & ~1, (720 - (406 & ~1)) // 2 & ~1),
        5: ((406 * 4 // 5) & ~1, (720 - ((406 * 4 // 5) & ~1)) // 2 & ~1),
    }
    for fg_mode in (3, 4, 5):
        call("z502_frame_guides_menu_pick", fg_mode)
        assert call("z502_frame_guides_menu_get") == fg_mode
        rect_calls.clear()
        flush_calls.clear()
        call("z502_frame_guides_draw", 0x17)
        assert len(rect_calls) == 4 and flush_calls == [0], (fg_mode, rect_calls, flush_calls)
        assert rect_calls[0][4] == 0 and rect_calls[1][4] == 0
        assert rect_calls[2][4] == 0x35 and rect_calls[3][4] == 0x35, (fg_mode, rect_calls)
        if fg_mode in (4, 5):
            assert rect_calls[0][0] == 0 and rect_calls[0][2] == expected_boxes[fg_mode][1], (fg_mode, rect_calls)
        else:
            assert rect_calls[0][1] == 38 and rect_calls[0][3] == expected_boxes[fg_mode][1], (fg_mode, rect_calls)
    uc.mem_write(FW_DATA.HUD_WARM_MODE_VA, b"\x00")
    call("z502_frame_guides_menu_pick", 6)
    assert call("z502_frame_guides_menu_get") == 0
    call("z502_persist_set_field_w3", 6, 7, 6)
    assert call("z502_frame_guides_menu_get") == 0
    scratch = 0x0A03F80000
    uc.mem_write(scratch, b"\x00" * 0x40)
    call("z502_frame_guides_menu_pick", 2)
    assert call("z502_frame_guides_crop_dims", 3840, 2160, scratch, scratch + 4, scratch + 8, scratch + 12, scratch + 16, scratch + 20) == 1
    assert struct.unpack("<6I", uc.mem_read(scratch, 24)) == (3840, 1604, 0, 0, 278, 278)
    call("z502_frame_guides_menu_pick", 5)
    assert call("z502_frame_guides_crop_dims", 3840, 2160, scratch, scratch + 4, scratch + 8, scratch + 12, scratch + 16, scratch + 20) == 1
    assert struct.unpack("<6I", uc.mem_read(scratch, 24)) == (1728, 2160, 1056, 1056, 0, 0)
    call("z502_frame_guides_menu_pick", 3)
    assert call("z502_frame_guides_crop_dims", 3840, 2160, 0, 0, 0, 0, 0, 0) == 1
    call("z502_frame_guides_menu_pick", 4)
    assert call("z502_frame_guides_crop_dims", 3840, 2160, scratch, scratch + 4, scratch + 8, scratch + 12, scratch + 16, scratch + 20) == 1
    assert struct.unpack("<6I", uc.mem_read(scratch, 24)) == (2160, 2160, 840, 840, 0, 0)
    for w, h in ((255, 1080), (1920, 255), (1921, 1080), (1920, 1081)):
        assert call("z502_frame_guides_crop_dims", w, h, 0, 0, 0, 0, 0, 0) == 0, (w, h)
    call("z502_frame_guides_menu_pick", 1)
    assert call("z502_frame_guides_crop_dims", 256, 2000, 0, 0, 0, 0, 0, 0) == 0
    call("z502_frame_guides_menu_pick", 2)
    assert call("z502_frame_guides_crop_dims", 256, 1080, 0, 0, 0, 0, 0, 0) == 0
    assert call("z502_frame_guides_crop_dims", 3840, 200, 0, 0, 0, 0, 0, 0) == 0
    call("z502_frame_guides_menu_pick", 0)
    assert call("z502_frame_guides_crop_dims", 3840, 2160, 0, 0, 0, 0, 0, 0) == 0
    call("z502_frame_guides_menu_pick", 1)
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x00")
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_rec_flush_hook", 0)
    assert len(rect_calls) == 4 and flush_calls == [0], (rect_calls, flush_calls)
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x02")
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_rec_flush_hook", 1)
    assert rect_calls == [] and flush_calls == [1]
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x00")
    uc.mem_write(gate_va + 0x10, struct.pack("<I", gate_flags | 2))
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_draw", 0x17)
    assert rect_calls == [] and flush_calls == []
    call("z502_frame_guides_rec_flush_hook", 1)
    assert rect_calls == [] and flush_calls == [1]
    uc.mem_write(gate_va + 0x10, struct.pack("<I", gate_flags))
    call("z502_frame_guides_menu_pick", 0)
    print("PASS frame-guide modes 2.35:1/1:1/4:5, crop_dims guards, rec hook paths, invalid pick/persist and gate guard OK")

    print("\nALL DISPLAY EXTRAS TESTS PASSED!")


if __name__ == "__main__":
    main()
