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
        regs = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4)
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

    # Mode 2 (2.39:1 Cinema) on LCD Photo (0x15: 0..720, 0..480 -> gh=300 -> y=90..390)
    call("z502_frame_guides_menu_pick", 2)
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_draw", 0x15)
    assert len(rect_calls) == 4, rect_calls
    assert rect_calls[0] == (0, 0, 720, 90, 0x00), rect_calls
    assert rect_calls[1] == (0, 390, 720, 480, 0x00), rect_calls
    assert rect_calls[2] == (0, 90, 720, 91, 0x3A), rect_calls
    assert rect_calls[3] == (0, 389, 720, 390, 0x3A), rect_calls

    # Info display screen (theme == 2) -> must NOT draw!
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x02")
    rect_calls.clear()
    call("z502_frame_guides_draw", 0x15)
    assert len(rect_calls) == 0

    # Rec-frame flush hook (view 0x01) on EVF -> draws black masks + borders then flushes EVF (1)
    uc.mem_write(FW_DATA.HUD_BG_THEME_VA, b"\x01")
    rect_calls.clear()
    flush_calls.clear()
    call("z502_frame_guides_rec_flush_hook", 1)
    assert len(rect_calls) == 4 and flush_calls == [1], (rect_calls, flush_calls)
    assert rect_calls[0][0] == 58 and rect_calls[0][2] == 664 and rect_calls[0][4] == 0x00, rect_calls

    # Verify true video crop math (3840x2160 -> 3840x1604/1608 for 2.39:1, 1216x2160 for 9:16)
    out_va = 0x0A03700000
    call("z502_frame_guides_menu_pick", 2)  # 2.39:1
    uc.reg_write(UC_ARM64_REG_SP, STACK_VA)
    uc.reg_write(UC_ARM64_REG_LR, SENTINEL)
    # test via H.264 CheckEncOpenParam & tkhd display size directly!
    # Stub VPU_CHECK_ENC_PARAM (0x40C414B8) & MUX_MEMCPY (0x40CE61F8) to return 0
    for a in (FW_FN.VPU_CHECK_ENC_OPEN_PARAM, FW_FN.MUX_MEMCPY):
        uc.mem_write(a, struct.pack("<II", 0xD2800000, 0xD65F03C0))  # mov x0, #0; ret
    pop_va = 0x0A03710000
    uc.mem_write(pop_va, b"\x00" * 0x100)
    uc.mem_write(pop_va + 0x0C, struct.pack("<I", 0))         # fmt = H.264
    uc.mem_write(pop_va + 0x14, struct.pack("<II", 3840, 2160))
    uc.mem_write(pop_va + 0x20, struct.pack("<I", 30))        # fps (Z502_VPU_OFF_FRAMERATE)
    uc.mem_write(pop_va + 0x90, struct.pack("<I", 100000000)) # bitrate 100 Mbps (Z502_VPU_OFF_BITRATE)
    assert call("z502_video_bitrate_check_param", pop_va) == 0
    cf, cl, cr, ct, cb = struct.unpack("<5I", uc.mem_read(pop_va + 0xB8, 20))
    assert cf == 1 and cl == 0 and cr == 0 and ct == 278 and cb == 278, (cf, cl, cr, ct, cb)

    # Verify tkhd display width/height update (x19+0x518/+0x51C when dst = x19+0x12C)
    x19_va = 0x0A03720000
    uc.mem_write(x19_va, b"\x00" * 0x600)
    uc.mem_write(x19_va + 0x518, struct.pack("<II", 3840 << 16, 2160 << 16))
    call("z502_video_orient_tkhd_matrix", x19_va + 0x12C, x19_va + 0x400, 36)
    tw, th = struct.unpack("<II", uc.mem_read(x19_va + 0x518, 8))
    assert (tw >> 16, th >> 16) == (3840, 1604), (tw >> 16, th >> 16)
    print("PASS 3: Video Aspect Crop (Black Mask + H.264 SPS frameCrop + MP4/MOV tkhd 3840x1604) OK")

    # ---- PASS 4: Still-Photo Custom True Image Area (XPan 65:24 / 2.39:1 / 4:5) ----
    uc.mem_write(FW_FN.ISP_CROP_BUILD, struct.pack("<I", 0xD65F03C0))  # RET
    out_s = 0x0A03730000

    def seed_16_9() -> None:
        buf = bytearray(0x70)
        struct.pack_into("<HH", buf, 0x00, 5568, 3128)
        struct.pack_into("<HH", buf, 0x0C, 5600, 3728)
        struct.pack_into("<HH", buf, 0x24, 5568, 3128)
        struct.pack_into("<HH", buf, 0x28, 5568, 3128)
        struct.pack_into("<HH", buf, 0x44, 16, 300)
        uc.mem_write(out_s, bytes(buf))

    def seed_1_1() -> None:
        buf = bytearray(0x70)
        struct.pack_into("<HH", buf, 0x00, 3712, 3712)
        struct.pack_into("<HH", buf, 0x0C, 5600, 3728)
        struct.pack_into("<HH", buf, 0x24, 3712, 3712)
        struct.pack_into("<HH", buf, 0x28, 3712, 3712)
        struct.pack_into("<HH", buf, 0x44, 944, 8)
        uc.mem_write(out_s, bytes(buf))

    # XPan 65:24 -> 5568x2048, crop_y=840
    call("z502_photo_crop_menu_pick", 1)
    assert call("z502_photo_crop_menu_get") == 1
    seed_16_9()
    call("z502_photo_crop_build_wrap", 0, out_s)
    ow, oh = struct.unpack("<HH", uc.mem_read(out_s + 0x00, 4))
    cx, cy = struct.unpack("<HH", uc.mem_read(out_s + 0x44, 4))
    assert (ow, oh, cx, cy) == (5568, 2048, 16, 840), (ow, oh, cx, cy)

    # 2.39:1 Cinema -> 5568x2336, crop_y=696
    call("z502_photo_crop_menu_pick", 2)
    seed_16_9()
    call("z502_photo_crop_build_wrap", 0, out_s)
    ow, oh = struct.unpack("<HH", uc.mem_read(out_s + 0x00, 4))
    cx, cy = struct.unpack("<HH", uc.mem_read(out_s + 0x44, 4))
    assert (ow, oh, cx, cy) == (5568, 2336, 16, 696), (ow, oh, cx, cy)

    # 4:5 Portrait -> hijacks 1:1 -> 2976x3712, crop_x=1312
    call("z502_photo_crop_menu_pick", 3)
    seed_1_1()
    call("z502_photo_crop_build_wrap", 0, out_s)
    ow, oh = struct.unpack("<HH", uc.mem_read(out_s + 0x00, 4))
    cx, cy = struct.unpack("<HH", uc.mem_read(out_s + 0x44, 4))
    assert (ow, oh, cx, cy) == (2976, 3712, 1312, 8), (ow, oh, cx, cy)
    print("PASS 4: Photo Image Area+ (XPan 5568x2048 / 2.39:1 5568x2336 / 4:5 2976x3712) OK")

    print("\nALL DISPLAY EXTRAS TESTS PASSED!")


if __name__ == "__main__":
    main()
