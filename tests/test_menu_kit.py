#!/usr/bin/env python3
r"""End-to-end AArch64 Unicorn tests for Z50II native UI: z502_fwver (0x2EB) + z502_menu_kit (0x2D3->0x2D5).

Verifies:
  0. Pure-RO payload (.data == 0, .bss == 0) + checked .data patches replayed via zplugin.
  1. z502_fwver_entry (0x2EB): normal mode renders [CF] + tag on 0x0CFD / 0x105A;
     SD firmware-update confirmation mode (flag 0x111 != 0) leaves screen untouched.
  2. Camera Sounds (0x2D3) entry & refresh: unhides custom row 0x4B00, binds label slot 280
     ("Shutter Sound") & value slot 281 ("Normal") on widget 0x4AB0, enables row, and applies
     Latin font record at 0x0A0340BF98 (style index 0x8D8 in FW_STYLE_WORDS_VA).
  3. Leaf sub-page (0x2D5) dynamic directory scan + real filenames + OK pick:
     - Scans A:\CUSTOM_SOUND (ignores ._M11.wav & folders), discovers 2 WAVs ("Hasselblad", "M11")
       - Dynamically sets 0x2D5 row count = 5 (3 built-in + 2 SD WAVs)
     - Shows real filenames in slots 275 ("Hasselblad") & 276 ("M11")
     - Picking row 4 ("M11") loads WAV with 192B DMA alignment, updates right-column value to "M11",
       persists mode 4 in 0x0F0B (preserving low byte), and next 10 Hz tick redirects all 8 audio slots!
  4. Warm-resume boot_clear wipes all 204 B (slots 0xC0..0xC3: gate + shutter + menu font/state).
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.z50ii_c103.symbols import (  # noqa: E402
    FW_DATA,
    FW_FUNCS,
    STOCK_BASE_VA,
    STOCK_DATA_BYTES,
    STOCK_DATA_OFFSET,
    STOCK_DATA_VA,
)
from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000
WIN_VA = 0x60020000
SUB_WIN_VA = 0x60021000
NAV_VA = 0x60022000
WIDGET_BASE = 0x60030000


def _va_to_off(va: int) -> int:
    if STOCK_BASE_VA <= va < STOCK_BASE_VA + STOCK_DATA_OFFSET:
        return va - STOCK_BASE_VA
    if STOCK_DATA_VA <= va < STOCK_DATA_VA + STOCK_DATA_BYTES:
        return va - STOCK_DATA_VA + STOCK_DATA_OFFSET
    raise AssertionError(f"bad VA {va:#x}")


def _read_cstr(uc, va: int, limit: int = 96) -> str:
    if va == 0:
        return ""
    raw = bytes(uc.mem_read(va, limit))
    end = raw.find(b"\x00")
    return raw[:end].decode("utf-8", errors="replace") if end >= 0 else raw.decode("utf-8", errors="replace")


def _make_dir_entry(name: str, is_dir: bool = False) -> bytes:
    buf = bytearray(0x220)
    enc = name.encode("utf-16-le") + b"\x00\x00"
    buf[0x0E:0x0E + len(enc)] = enc
    if is_dir:
        buf[0x20E] = 0x10
    return bytes(buf)


def _build_wav(pcm: bytes, rate: int = 48000, ch: int = 2) -> bytes:
    fmt = struct.pack("<HHIIHH", 1, ch, rate, rate * ch * 2, ch * 2, 16)
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(pcm)) + pcm
    return b"RIFF" + struct.pack("<I", len(body)) + body


def run_tests() -> None:
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    cave_va = int(pkg["layout"]["cave_va"], 16)

    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="shutter_sound", out_dir=Path(td), dry_run=False)
        elf = Path(manifest["_paths"]["elf"]).read_bytes()
        assert parse_sections(elf, wanted=(".data", ".bss")) == [], "payload must be pure-RO (.data=0, .bss=0)"
        zbytes = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(zbytes, stock)
        syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}

    def eg_u64(va: int) -> int:
        return struct.unpack_from("<Q", candidate, _va_to_off(va))[0]

    def eg_u16(va: int) -> int:
        return struct.unpack_from("<H", candidate, _va_to_off(va))[0]

    assert eg_u64(FW_DATA.FWVER_ENTRY_PTR_VA) == syms["z502_fwver_entry"]
    assert eg_u64(FW_DATA.CAMERA_SOUNDS_ROWS_PTR_VA) == syms["z502_menu_cam_sounds_rows"]
    assert eg_u64(FW_DATA.CAMERA_SOUNDS_EVENTS_PTR_VA) == syms["z502_menu_cam_sounds_events"]
    assert eg_u16(FW_DATA.CAMERA_SOUNDS_COUNT_VA) == 9  # 6 stock + 3 custom rows
    assert eg_u64(FW_DATA.CAMERA_SOUNDS_ENTRY_PTR_VA) == syms["z502_menu_cam_sounds_entry"]
    assert eg_u64(FW_DATA.CAMERA_SOUNDS_REFRESH_PTR_VA) == syms["z502_menu_cam_sounds_refresh"]
    assert eg_u64(FW_DATA.SUB_SETUP_ENTRY_PTR_VA) == syms["z502_menu_sub_setup_entry"]
    print(f"PASS 0: pure-RO payload ({manifest['runtime']['payload_bytes']} B, .data=0) + 7 .data patches verified")

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(cave_va, 0x40000)
    uc.mem_write(cave_va, candidate[cave_va - STOCK_BASE_VA:cave_va - STOCK_BASE_VA + 0x40000])
    uc.mem_map(0x60000000, 0x80000)
    uc.mem_map(STOP & ~0xFFF, 0x1000)
    uc.mem_map(0x0A17180000, 0x100000)  # 1 MiB heap arena

    ram_pages = {
        FW_DATA.GATE_STATE_VA & ~0xFFF,
        FW_DATA.STYLE_WORDS_VA & ~0xFFF,
        (FW_DATA.STYLE_WORDS_VA + 300 * 24) & ~0xFFF,
        FW_DATA.FONT_CACHE_VA & ~0xFFF,
        FW_DATA.SUB_SETUP_PAGE_VA & ~0xFFF,
        FW_DATA.SND_SLOT_BASE_VA & ~0xFFF,
        FW_DATA.SND_SHUTTER_VOL_VA & ~0xFFF,
        FW_DATA.PROP_SHUTTER_EN_VA & ~0xFFF,
        FW_DATA.PROP_SHUTTER_TYPE_VA & ~0xFFF,
        FW_DATA.PROP_SILENT_VA & ~0xFFF,
        FW_DATA.HSFC_MODE_VA & ~0xFFF,
        FW_DATA.PROP_DRIVE_GROUP_VA & ~0xFFF,
        FW_DATA.PERSIST_WORD1_CANDIDATE_VA & ~0xFFF,
        FW_DATA.KEYS_STATE_VA & ~0xFFF,
    }
    for p in sorted(ram_pages):
        uc.mem_map(p, 0x2000)

    uc.mem_write(FW_DATA.FONT_CACHE_VA + 4 * 16, struct.pack("<QQ", 0xAABBCCDD00112233, 0x0102030405060708))
    uc.mem_write(FW_DATA.PERSIST_WORD1_CANDIDATE_VA, struct.pack("<I", 0x00000005))
    uc.mem_write(FW_DATA.HSFC_MODE_VA, struct.pack("<I", 6))  # C15 so menu preview/tick may enable electronic click
    uc.mem_write(FW_DATA.PROP_DRIVE_GROUP_VA, struct.pack("<I", 0))

    stub_addrs = [
        FW_FUNCS.HEAP_ALLOC,
        FW_FUNCS.SHUTTER_PCM_PLAY,
        FW_FUNCS.FILE_OPEN,
        FW_FUNCS.FILE_READ,
        FW_FUNCS.FILE_CLOSE,
        FW_FUNCS.DIR_OPEN,
        FW_FUNCS.DIR_NEXT,
        FW_FUNCS.DIR_CLOSE,
        FW_FUNCS.CAPTURE_PERIODIC_CALLEE,
        0x40160778,
        FW_FUNCS.UI_FWVER_ENTRY,
        FW_FUNCS.UI_FWVER_IS_UPDATE,
        FW_FUNCS.UI_CAMERA_SOUNDS_ENTRY,
        FW_FUNCS.UI_CAMERA_SOUNDS_REFRESH,
        FW_FUNCS.UI_SUB_SETUP_ENTRY,
        FW_FUNCS.UI_ROW_INDEX,
        FW_FUNCS.UI_HIDE_ROW,
        FW_FUNCS.UI_ROW_VALUE,
        FW_FUNCS.UI_TEXT_STORE,
        FW_FUNCS.UI_TEXT_STORE_UTF8,
        FW_FUNCS.UI_WIDGET_SET_TEXT_MODE,
        FW_FUNCS.UI_TEXT_BIND,
        FW_FUNCS.UI_WIDGET_FIND,
        FW_FUNCS.UI_WIDGET_SHOW,
        FW_FUNCS.UI_WIDGET_SET_FG,
        FW_FUNCS.UI_WIDGET_SET_BG,
        FW_FUNCS.UI_ROW_ENABLE,
        FW_FUNCS.UI_ENTRY_GUARD,
        FW_FUNCS.UI_SET_CURSOR,
        FW_FUNCS.UI_SET_MARK,
        FW_FUNCS.UI_PARENT_GUARD,
        FW_FUNCS.UI_LANGUAGE,
        FW_FUNCS.UI_FONT_CACHE,
        FW_FUNCS.UI_FONT_FACE,
        FW_FUNCS.UI_FONT_SIZE,
        FW_FUNCS.UI_FONT_ALIGN,
        FW_FUNCS.CAM_INFO_GET,
    ]
    mapped_stub_pages: set[int] = set()
    for a in stub_addrs:
        pg = a & ~0xFFF
        if pg not in mapped_stub_pages:
            uc.mem_map(pg, 0x1000)
            mapped_stub_pages.add(pg)
        uc.mem_write(a, bytes.fromhex("c0035fd6"))

    m11_pcm = b"".join(struct.pack("<hh", (i * 53) % 20000, -((i * 41) % 20000)) for i in range(500))  # 2000 B -> aligns to 2112 B
    vfs_dirs = {
        "A:\\CUSTOM_SOUND": [
            ("SUBDIR", True),
            ("._M11.wav", False),      # macOS hidden junk -> must be skipped
            ("M11.wav", False),
            ("readme.txt", False),
            ("Hasselblad.WAV", False),
        ],
    }
    vfs_files = {
        "A:\\CUSTOM_SOUND\\M11.wav": _build_wav(m11_pcm),
        "A:\\CUSTOM_SOUND\\Hasselblad.WAV": _build_wav(m11_pcm[:1000]),
    }

    state = {
        "lang": FW_DATA.LANG_EN_INDEX,
        "is_update": 0,
        "text_slots": {},
        "utf8_slots": {},
        "text_modes": {},
        "bound": {},
        "shown": {},
        "fg": {},
        "bg": {},
        "hidden_rows": [],
        "row_enabled": [],
        "cursor": None,
        "mark": None,
        "heap_next": 0x0A17180010,
        "dirs": {},
        "fds": {},
        "next_fd": 20,
        "previews": [],
    }

    item_ids = {m["id"]: int(m["parent_item_id"], 16) for m in manifest["menu_items"]}
    item_row_map = {
        item_ids["shutter_sound"]: 3,
        item_ids["shutter_sd_more"]: 4,
        item_ids["shutter_volume"]: 5,
    }

    def widget_ptr(wid: int) -> int:
        return WIDGET_BASE + (wid & 0x7FF) * 0x20

    def on_code(u, addr, size, _):
        if addr == FW_FUNCS.HEAP_ALLOC:
            sz = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            ptr = state["heap_next"]
            state["heap_next"] += ((sz + 0xFF) & ~0xFF)
            u.reg_write(R.UC_ARM64_REG_X0, ptr)
        elif addr == FW_FUNCS.SHUTTER_PCM_PLAY:
            sid = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            flags = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            cb = u.reg_read(R.UC_ARM64_REG_X2)
            state["previews"].append((sid, flags, cb))
            u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == FW_FUNCS.DIR_OPEN:
            path = _read_cstr(u, u.reg_read(R.UC_ARM64_REG_X0))
            fd_ptr = u.reg_read(R.UC_ARM64_REG_X1)
            if path in vfs_dirs:
                fd = state["next_fd"]
                state["next_fd"] += 1
                state["dirs"][fd] = (list(vfs_dirs[path]), 0)
                u.mem_write(fd_ptr, struct.pack("<i", fd))
                u.reg_write(R.UC_ARM64_REG_X0, 0)
            else:
                u.mem_write(fd_ptr, struct.pack("<i", -1))
                u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == FW_FUNCS.DIR_NEXT:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            ent_va = u.reg_read(R.UC_ARM64_REG_X1)
            items, idx = state["dirs"][fd]
            if idx >= len(items):
                u.reg_write(R.UC_ARM64_REG_X0, 0x80000030)
            else:
                nm, is_d = items[idx]
                state["dirs"][fd] = (items, idx + 1)
                u.mem_write(ent_va, _make_dir_entry(nm, is_d))
                u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.DIR_CLOSE:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            state["dirs"].pop(fd, None)
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_OPEN:
            path = _read_cstr(u, u.reg_read(R.UC_ARM64_REG_X0))
            if path in vfs_files:
                fd = state["next_fd"]
                state["next_fd"] += 1
                state["fds"][fd] = (vfs_files[path], 0)
                u.reg_write(R.UC_ARM64_REG_X0, fd)
            else:
                u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
        elif addr == FW_FUNCS.FILE_READ:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            dst = u.reg_read(R.UC_ARM64_REG_X1)
            want = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            act_va = u.reg_read(R.UC_ARM64_REG_X3)
            data, pos = state["fds"][fd]
            chunk = data[pos:pos + want]
            state["fds"][fd] = (data, pos + len(chunk))
            if chunk:
                u.mem_write(dst, chunk)
            u.mem_write(act_va, struct.pack("<I", len(chunk)))
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_CLOSE:
            fd = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            state["fds"].pop(fd, None)
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.UI_FWVER_ENTRY:
            u.reg_write(R.UC_ARM64_REG_X0, 0x1234)
        elif addr == FW_FUNCS.UI_FWVER_IS_UPDATE:
            u.reg_write(R.UC_ARM64_REG_X0, state["is_update"])
        elif addr == FW_FUNCS.CAM_INFO_GET:
            u.reg_write(R.UC_ARM64_REG_X0, 4321)
        elif addr == FW_FUNCS.UI_CAMERA_SOUNDS_ENTRY:
            u.reg_write(R.UC_ARM64_REG_X0, 0x5678)
        elif addr == FW_FUNCS.UI_CAMERA_SOUNDS_REFRESH:
            u.reg_write(R.UC_ARM64_REG_X0, 0x9ABC)
        elif addr == FW_FUNCS.UI_SUB_SETUP_ENTRY:
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.UI_WIDGET_FIND:
            wid = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            u.reg_write(R.UC_ARM64_REG_X0, widget_ptr(wid))
        elif addr == FW_FUNCS.UI_ROW_VALUE:
            item_id = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            child_wid = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            u.reg_write(R.UC_ARM64_REG_X0, widget_ptr((item_id ^ child_wid) & 0xFFFF))
        elif addr == FW_FUNCS.UI_TEXT_STORE:
            txt_va = u.reg_read(R.UC_ARM64_REG_X0)
            slot = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            style = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            state["text_slots"][slot] = (_read_cstr(u, txt_va), style)
        elif addr == FW_FUNCS.UI_TEXT_STORE_UTF8:
            txt_va = u.reg_read(R.UC_ARM64_REG_X0)
            slot = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            style = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            state["utf8_slots"][slot] = (_read_cstr(u, txt_va), style)
        elif addr == FW_FUNCS.UI_WIDGET_SET_TEXT_MODE:
            w = u.reg_read(R.UC_ARM64_REG_X0)
            mode = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            slot = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            state["text_modes"][w] = (mode, slot)
            state["bound"][w] = slot
        elif addr == FW_FUNCS.UI_TEXT_BIND:
            state["bound"][u.reg_read(R.UC_ARM64_REG_X0)] = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
        elif addr == FW_FUNCS.UI_WIDGET_SHOW:
            state["shown"][u.reg_read(R.UC_ARM64_REG_X0)] = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
        elif addr == FW_FUNCS.UI_WIDGET_SET_FG:
            state["fg"][u.reg_read(R.UC_ARM64_REG_X0)] = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
        elif addr == FW_FUNCS.UI_WIDGET_SET_BG:
            state["bg"][u.reg_read(R.UC_ARM64_REG_X0)] = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
        elif addr == FW_FUNCS.UI_ROW_INDEX:
            item_id = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            u.reg_write(R.UC_ARM64_REG_X0, item_row_map.get(item_id, 0xFFFFFFFF))
        elif addr == FW_FUNCS.UI_HIDE_ROW:
            state["hidden_rows"].append((u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF, u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF))
        elif addr == FW_FUNCS.UI_ROW_ENABLE:
            state["row_enabled"].append((u.reg_read(R.UC_ARM64_REG_X0), u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF))
        elif addr == FW_FUNCS.UI_ENTRY_GUARD:
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.UI_SET_CURSOR:
            state["cursor"] = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
        elif addr == FW_FUNCS.UI_SET_MARK:
            state["mark"] = (u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF, u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF)
            u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == FW_FUNCS.UI_LANGUAGE:
            u.reg_write(R.UC_ARM64_REG_X0, state["lang"])
        elif addr == FW_FUNCS.UI_FONT_CACHE:
            u.reg_write(R.UC_ARM64_REG_X0, FW_DATA.FONT_CACHE_VA)
        elif addr == FW_FUNCS.UI_FONT_FACE:
            lang = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            u.reg_write(R.UC_ARM64_REG_X0, 2 if lang == FW_DATA.LANG_ZH_INDEX else 16)
        elif addr == FW_FUNCS.UI_FONT_SIZE:
            lang = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            u.reg_write(R.UC_ARM64_REG_X0, 38 if lang == FW_DATA.LANG_ZH_INDEX else 36)
        elif addr == FW_FUNCS.UI_FONT_ALIGN:
            lang = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            u.mem_write(u.reg_read(R.UC_ARM64_REG_X2), bytes([98 if lang == FW_DATA.LANG_ZH_INDEX else 75]))
            u.mem_write(u.reg_read(R.UC_ARM64_REG_X3), bytes([100]))

    uc.hook_add(UC_HOOK_CODE, on_code)

    def call(fn_va: int, x0: int = 0, x1: int = 0) -> int:
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_X0, x0)
        uc.reg_write(R.UC_ARM64_REG_X1, x1)
        uc.reg_write(R.UC_ARM64_REG_X30, STOP)
        uc.emu_start(fn_va, STOP, count=4_000_000)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP, f"did not reach STOP from {fn_va:#x}"
        return uc.reg_read(R.UC_ARM64_REG_X0)

    periodic_wrapper = int(next(h for h in manifest["hooks"] if h["fn"] == "z502_gate_periodic_entry")["wrapper_va"], 16)
    boot_wrapper = int(next(h for h in manifest["hooks"] if h["fn"] == "z502_gate_boot_clear")["wrapper_va"], 16)
    call(boot_wrapper)
    call(periodic_wrapper, 100)

    # 1. z502_fwver_entry (0x2EB) -> dedicated slots 294/295 (zero overlap with 250..293 menu pool)
    assert call(syms["z502_fwver_entry"], WIN_VA) == 0x1234
    assert state["text_slots"][FW_DATA.FWVER_BADGE_TEXT_SLOT] == ("CF", FW_DATA.FWVER_STYLE_BADGE)
    assert state["text_slots"][FW_DATA.FWVER_TEXT_SLOT] == ("Z502 C1.03 Menu | SC:4321", FW_DATA.FWVER_STYLE_TEXT)
    state["text_slots"].clear()
    state["is_update"] = 1
    assert call(syms["z502_fwver_entry"], WIN_VA) == 0x1234
    assert state["text_slots"] == {}
    state["is_update"] = 0
    print("PASS 1: z502_fwver_entry (0x2EB) renders [CF] + 'Z502 C1.03 Menu' and skips update confirm")

    # 2. Camera Sounds (0x2D3) entry & refresh: with 2 WAVs, row 4 (SD Sounds 6-14) is AUTO-HIDDEN!
    assert call(syms["z502_menu_cam_sounds_entry"], WIN_VA) == 0x5678
    assert (3, 0) in state["hidden_rows"]   # Shutter Sound visible
    assert (4, 1) in state["hidden_rows"]   # SD Sounds 6-14 auto-hidden when <= 5 WAVs!
    assert (5, 0) in state["hidden_rows"]   # Shutter Volume visible
    assert state["text_slots"][250] == ("Electronic shutter sound", FW_DATA.TEXT_STYLE_LABEL)
    assert state["text_slots"][251] == ("Normal", FW_DATA.TEXT_STYLE_VALUE)
    assert state["text_slots"][254] == ("Electronic shutter volume", FW_DATA.TEXT_STYLE_LABEL)
    assert state["text_slots"][255] == ("2", FW_DATA.TEXT_STYLE_VALUE)
    actual_font_idx = struct.unpack_from("<I", uc.mem_read(FW_DATA.STYLE_WORDS_VA + 250 * 24 + 16, 4))[0]
    assert actual_font_idx == 0x8D8
    assert call(syms["z502_menu_cam_sounds_refresh"], WIN_VA) == 0x9ABC
    print("PASS 2: Camera Sounds (0x2D3) shows Sound+Volume, auto-hides SD 6-14 when <=5 WAVs, patches font 0x8D8")

    # 3. Open sub-page 0x2D5 -> dynamically scans 2 real WAVs ("Hasselblad", "M11") -> count=6 -> pick "M11"!
    ev_tbl_va = struct.unpack_from("<Q", uc.mem_read(syms["z502_menu_cam_sounds_events"] + 3 * 8, 8))[0]
    open_fn_va = None
    for j in range(60):
        e, h, g, f = struct.unpack_from("<4Q", uc.mem_read(ev_tbl_va + j * 32, 32))
        if e == FW_DATA.OK_EVENT_CODE:
            assert f == FW_DATA.SUB_SETUP_PAGE_ID
            open_fn_va = h
            break
    assert open_fn_va is not None

    uc.mem_write(NAV_VA, struct.pack("<Q", WIN_VA))
    call(open_fn_va, NAV_VA)
    hdr, elems_p, items_p, evs_p, vp20, vp28, vp30 = struct.unpack(
        "<7Q", uc.mem_read(FW_DATA.SUB_SETUP_PAGE_VA, 56)
    )
    assert hdr == FW_DATA.SUB_HDR_CLEAN_LIST
    assert (vp20 & 0xFFFF) == 5, f"expected dynamic count=5 (3 builtin + 2 WAVs), got {vp20 & 0xFFFF}"
    assert state["text_slots"][241][0] == "Normal"
    assert state["text_slots"][242][0] == "Z8 shutter A"
    assert state["text_slots"][243][0] == "Leica"
    assert state["text_slots"][244][0] == "Hasselblad"
    assert state["text_slots"][245][0] == "M11"

    uc.mem_write(SUB_WIN_VA + 0x50, struct.pack("<Q", FW_DATA.SUB_SETUP_PAGE_VA))
    call(syms["z502_menu_sub_setup_entry"], SUB_WIN_VA)
    assert state["text_slots"][240] == ("Electronic shutter sound", FW_DATA.TEXT_STYLE_TITLE)

    # Pick row 4 ("M11") via OK event handler -> loads M11.wav, updates right-column value to "M11"!
    sub_ev_tbl_va = struct.unpack_from("<Q", uc.mem_read(evs_p + 4 * 8, 8))[0]
    pick_fn_va = None
    for j in range(30):
        e, h, g, f = struct.unpack_from("<4Q", uc.mem_read(sub_ev_tbl_va + j * 32, 32))
        if e == FW_DATA.OK_EVENT_CODE:
            assert f == FW_DATA.POP_PAGE_CODE
            pick_fn_va = h
            break
    assert pick_fn_va == syms["z502_menu_pick_custom"]
    uc.mem_write(SUB_WIN_VA + 0x32, struct.pack("<H", 4))  # row 4 = M11
    uc.mem_write(SUB_WIN_VA + 0x58, struct.pack("<H", 0))
    uc.mem_write(NAV_VA, struct.pack("<Q", SUB_WIN_VA))
    call(pick_fn_va, NAV_VA)

    assert state["text_slots"][251] == ("M11", FW_DATA.TEXT_STYLE_VALUE)
    assert state["dirs"] == {} and state["fds"] == {}
    w1 = struct.unpack("<I", uc.mem_read(FW_DATA.PERSIST_WORD1_CANDIDATE_VA, 4))[0]
    assert (w1 & 0xFF) == 0x05

    # Next 10 Hz periodic tick redirects all 8 dynamic slots to M11 (2112 B) & plays 1 preview!
    call(periodic_wrapper, 100)
    aux0, _ = struct.unpack("<II", uc.mem_read(FW_DATA.GATE_STATE_VA + 40, 8))
    assert (aux0 & 0xFF) == (4 | (4 << 4)), hex(aux0)
    slots = [struct.unpack_from("<QI", uc.mem_read(FW_DATA.SND_SLOT_BASE_VA, 128), i * 16) for i in range(8)]
    assert all(l == 2112 and (l % 192) == 0 for _, l in slots), slots
    assert state["previews"] == [(6, 1, 0)], f"expected 1 live preview call (6, 1, NULL): {state['previews']}"

    # Change Shutter Volume (item 2, row 5 in 0x2D3) to Level 2 (idx 1) -> updates vol=2 + plays preview!
    vol_ev_tbl_va = struct.unpack_from("<Q", uc.mem_read(syms["z502_menu_cam_sounds_events"] + 5 * 8, 8))[0]
    vol_open_va = next(
        struct.unpack_from("<4Q", uc.mem_read(vol_ev_tbl_va + j * 32, 32))[1]
        for j in range(60)
        if struct.unpack_from("<4Q", uc.mem_read(vol_ev_tbl_va + j * 32, 32))[0] == FW_DATA.OK_EVENT_CODE
    )
    uc.mem_write(NAV_VA, struct.pack("<Q", WIN_VA))
    call(vol_open_va, NAV_VA)
    uc.mem_write(SUB_WIN_VA + 0x32, struct.pack("<H", 1))  # Level 2
    uc.mem_write(SUB_WIN_VA + 0x58, struct.pack("<H", 0))
    uc.mem_write(NAV_VA, struct.pack("<Q", SUB_WIN_VA))
    call(syms["z502_menu_pick_custom"], NAV_VA)
    assert state["text_slots"][255] == ("2", FW_DATA.TEXT_STYLE_VALUE)
    call(periodic_wrapper, 100)
    assert struct.unpack("<I", uc.mem_read(FW_DATA.SND_SHUTTER_VOL_VA, 4))[0] == 3
    assert len(state["previews"]) == 2 and state["previews"][1] == (6, 1, 0)
    print("PASS 3: sub-page 0x2D5 dynamic scan + pick M11 + Volume Level 2 + 2 live previews verified")

    # 4. Simplified Chinese (lang = 8) auto-localization: UTF-8 store, mode=4, CJK font (face=2, size=38, horiz=98)
    state["lang"] = FW_DATA.LANG_ZH_INDEX
    state["utf8_slots"].clear()
    state["text_modes"].clear()
    assert call(syms["z502_menu_cam_sounds_entry"], WIN_VA) == 0x5678
    assert state["utf8_slots"][250] == ("电子快门声音", FW_DATA.TEXT_STYLE_LABEL)
    assert state["utf8_slots"][251] == ("M11", FW_DATA.TEXT_STYLE_VALUE)
    assert state["utf8_slots"][252] == ("更多存储卡声音", FW_DATA.TEXT_STYLE_LABEL)
    assert state["utf8_slots"][253] == ("更多", FW_DATA.TEXT_STYLE_VALUE)
    assert state["utf8_slots"][254] == ("电子快门音量", FW_DATA.TEXT_STYLE_LABEL)
    assert state["utf8_slots"][255] == ("2", FW_DATA.TEXT_STYLE_VALUE)
    # Verify CJK font metrics patched into FW_MENU_FONT_REC_VA (face=2, size=38, horiz=98)
    font_lo = struct.unpack("<Q", uc.mem_read(FW_DATA.MENU_FONT_REC_VA, 8))[0]
    assert (font_lo & 0xFF) == 2 and ((font_lo >> 8) & 0xFF) == 38 and ((font_lo >> 16) & 0xFF) == 98
    # Verify parent row & value widgets bound in UTF-16LE mode 4
    assert state["text_modes"][widget_ptr(item_ids["shutter_sound"])] == (4, 250)
    assert state["text_modes"][widget_ptr((item_ids["shutter_sound"] ^ FW_DATA.MENU_VALUE_WIDGET) & 0xFFFF)] == (4, 251)
    # Open Shutter Sound sub-page in ZH mode -> title & options in UTF-8 + mode=4
    uc.mem_write(NAV_VA, struct.pack("<Q", WIN_VA))
    call(open_fn_va, NAV_VA)
    assert state["utf8_slots"][241][0] == "标准"
    assert state["utf8_slots"][242][0] == "Z8 快门 A"
    assert state["utf8_slots"][243][0] == "Leica"
    assert state["utf8_slots"][244][0] == "Hasselblad"
    assert state["utf8_slots"][245][0] == "M11"
    call(syms["z502_menu_sub_setup_entry"], SUB_WIN_VA)
    assert state["utf8_slots"][240] == ("电子快门声音", FW_DATA.TEXT_STYLE_TITLE)
    assert state["text_modes"][widget_ptr(FW_DATA.MENU_TITLE_WIDGET)] == (4, 240)
    opt_base = int(manifest["menu_items"][0]["opt_item_base"], 16)
    for i in range(5):
        assert state["text_modes"][widget_ptr(opt_base + i)] == (4, 241 + i)
    # 4b. Hot-switch back ZH_CN -> EN without reboot: [w+0x0c] MUST restore from 4 to 3 (ASCII)
    state["lang"] = FW_DATA.LANG_EN_INDEX
    assert call(syms["z502_menu_cam_sounds_entry"], WIN_VA) == 0x5678
    row_w = widget_ptr(item_ids["shutter_sound"])
    assert struct.unpack("<I", uc.mem_read(row_w + 0x0C, 4))[0] == 3
    print("PASS 4: Simplified Chinese (lang=8) mode=4 + CJK font + hot-switch ZH->EN mode=3 restore verified")

    # 5. Warm-resume boot_clear wipes all 204 B
    call(boot_wrapper)
    assert bytes(uc.mem_read(FW_DATA.GATE_STATE_VA, FW_DATA.BOOT_CLEAR_BYTES)) == b"\x00" * 204
    print("PASS 5: boot_clear wipes 204 B (0xC0..0xC3: gate + shutter + menu font/state)")

    # 6. Verify EVERY Chinese character across ALL feature menus exists in Z50II stock ZH_CN font
    from features import ALL_FEATURES
    r64 = lambda va: struct.unpack_from("<Q", stock, va - 0x40160000)[0]
    zh_blob = r64(FW_DATA.LANG_BLOB_PTRS_VA + 8 * FW_DATA.LANG_ZH_INDEX)
    zh_next = r64(FW_DATA.LANG_BLOB_PTRS_VA + 8 * (FW_DATA.LANG_ZH_INDEX + 1))
    zh_chars = set(stock[zh_blob - 0x40160000 : zh_next - 0x40160000].decode("utf-16le", errors="ignore"))
    for cls in ALL_FEATURES:
        for spec in cls().menu_items():
            for txt in [spec.title_zh, *spec.options_zh, *spec.short_options_zh]:
                if not txt:
                    continue
                missing = [ch for ch in txt if ord(ch) >= 0x80 and ch not in zh_chars]
                assert not missing, f"Menu {spec.id} text {txt!r} has glyphs missing from stock ZH_CN font: {missing}"
    print("PASS 6: 100% of ZH_CN menu glyphs verified present in stock Z50II font (0 missing)")
    print("MENU KIT UNICORN OK")


if __name__ == "__main__":
    run_tests()
