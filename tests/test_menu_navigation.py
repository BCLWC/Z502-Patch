#!/usr/bin/env python3
r"""Full slim 9-menu Unicorn navigation test for z502_menu_kit."""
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

SUB_PAGE_BY_DOMAIN = {
    "setup": FW_DATA.SUB_SETUP_PAGE_VA,
    "photo": FW_DATA.SUB_PHOTO_PAGE_VA,
}
SUB_WRAPPER_BY_DOMAIN = {
    "setup": "z502_menu_sub_setup_entry",
    "photo": "z502_menu_sub_photo_entry",
}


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


def run_tests() -> None:
    from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn import arm64_const as R

    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    cave_va = int(pkg["layout"]["cave_va"], 16)

    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="slim", out_dir=Path(td), dry_run=False)
        elf = Path(manifest["_paths"]["elf"]).read_bytes()
        assert parse_sections(elf, wanted=(".data", ".bss")) == [], "payload must be pure-RO"
        zbytes = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(zbytes, stock)
        syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}

    menu_items = manifest["menu_items"]
    assert len(menu_items) == 9

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(cave_va, 0x40000)
    uc.mem_write(cave_va, candidate[cave_va - STOCK_BASE_VA:cave_va - STOCK_BASE_VA + 0x40000])
    uc.mem_map(0x60000000, 0x80000)
    uc.mem_map(STOP & ~0xFFF, 0x1000)
    uc.mem_map(0x0A17180000, 0x100000)
    uc.mem_map(0x0A02F90000, 0x20000)

    page_requests = [
        (FW_DATA.GATE_STATE_VA, 0x2000),
        (FW_DATA.STYLE_WORDS_VA, 0x4000),
        (FW_DATA.FONT_CACHE_VA, 0x2000),
        (FW_DATA.SUB_SETUP_PAGE_VA, 0x2000),
        (FW_DATA.SUB_PHOTO_PAGE_VA, 0x2000),
        (FW_DATA.SUB_PAGE_VA, 0x2000),
        (FW_DATA.SUB_CUSTOM_PAGE_VA, 0x2000),
        (FW_DATA.SND_SLOT_BASE_VA, 0x2000),
        (FW_DATA.SND_SHUTTER_VOL_VA, 0x2000),
        (FW_DATA.PROP_SHUTTER_EN_VA, 0x2000),
        (FW_DATA.PROP_SHUTTER_TYPE_VA, 0x2000),
        (FW_DATA.PROP_SILENT_VA, 0x2000),
        (FW_DATA.HSFC_MODE_VA, 0x2000),
        (FW_DATA.PROP_DRIVE_GROUP_VA, 0x2000),
        (FW_DATA.PERSIST_WORD1_CANDIDATE_VA, 0x2000),
        (FW_DATA.PERSIST_WORD2_CANDIDATE_VA, 0x2000),
        (FW_DATA.PERSIST_WORD3_CANDIDATE_VA, 0x2000),
        (FW_DATA.PERSIST_WORD4_CANDIDATE_VA, 0x2000),
        (FW_DATA.KEYS_STATE_VA, 0x2000),
        (FW_DATA.AI_MODELS_STATE_VA, 0x2000),
    ]
    mapped: list[tuple[int, int]] = []
    for va, size in page_requests:
        base = va & ~0xFFF
        end = base + size
        if any(base < e and end > b for b, e in mapped):
            continue
        uc.mem_map(base, size)
        mapped.append((base, end))

    uc.mem_write(FW_DATA.FONT_CACHE_VA + 64, struct.pack("<QQ", 0x1122334455667788, 0x99AABBCCDDEEFF00))
    uc.mem_write(FW_DATA.HSFC_MODE_VA, struct.pack("<I", 6))
    uc.mem_write(FW_DATA.PROP_DRIVE_GROUP_VA, struct.pack("<I", 0))

    stub_addrs = [v for k, v in vars(FW_FUNCS).items() if not k.startswith("_") and isinstance(v, int)]
    stub_addrs.append(0x40160778)
    mapped_stub_pages: set[int] = set()
    for a in stub_addrs:
        pg = a & ~0xFFF
        if pg not in mapped_stub_pages:
            uc.mem_map(pg, 0x1000)
            mapped_stub_pages.add(pg)
        uc.mem_write(a, bytes.fromhex("c0035fd6"))

    item_ids = {m["id"]: int(m["parent_item_id"], 16) for m in menu_items}
    item_row_map = {item_ids[m["id"]]: i + 3 for i, m in enumerate(menu_items)}

    state = {
        "lang": FW_DATA.LANG_EN_INDEX,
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
        "widget_find_null": False,
        "row_value_null": False,
        "row_index_neg": False,
        "entry_guard": 0,
        "parent_guard": 42,
        "font_cache": FW_DATA.FONT_CACHE_VA,
        "font_face_override": None,
        "font_size_override": None,
        "font_align_override": None,
    }

    def widget_ptr(wid: int) -> int:
        return WIDGET_BASE + (wid & 0x7FF) * 0x20

    def on_code(u, addr, size, _):
        if addr == FW_FUNCS.HEAP_ALLOC:
            sz = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            ptr = state["heap_next"]
            state["heap_next"] += ((sz + 0xFF) & ~0xFF)
            u.reg_write(R.UC_ARM64_REG_X0, ptr)
        elif addr == FW_FUNCS.HEAP_FREE:
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.SHUTTER_PCM_PLAY:
            state["previews"].append((u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF,
                                      u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF,
                                      u.reg_read(R.UC_ARM64_REG_X2)))
            u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == FW_FUNCS.DIR_OPEN:
            fd_ptr = u.reg_read(R.UC_ARM64_REG_X1)
            u.mem_write(fd_ptr, struct.pack("<i", -1))
            u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == FW_FUNCS.DIR_NEXT:
            u.reg_write(R.UC_ARM64_REG_X0, 0x80000030)
        elif addr == FW_FUNCS.DIR_CLOSE:
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_OPEN:
            u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF)
        elif addr == FW_FUNCS.FILE_READ:
            act_va = u.reg_read(R.UC_ARM64_REG_X3)
            if act_va:
                u.mem_write(act_va, struct.pack("<I", 0))
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.FILE_CLOSE:
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.UI_PHOTO_ENTRY:
            u.reg_write(R.UC_ARM64_REG_X0, 0x1101)
        elif addr == FW_FUNCS.UI_PHOTO_REFRESH:
            u.reg_write(R.UC_ARM64_REG_X0, 0x1102)
        elif addr == FW_FUNCS.UI_SETUP_ENTRY:
            u.reg_write(R.UC_ARM64_REG_X0, 0x2201)
        elif addr == FW_FUNCS.UI_SETUP_REFRESH:
            u.reg_write(R.UC_ARM64_REG_X0, 0x2202)
        elif addr == FW_FUNCS.UI_CAMERA_SOUNDS_ENTRY:
            u.reg_write(R.UC_ARM64_REG_X0, 0x3301)
        elif addr == FW_FUNCS.UI_CAMERA_SOUNDS_REFRESH:
            u.reg_write(R.UC_ARM64_REG_X0, 0x3302)
        elif addr in (FW_FUNCS.UI_SUB_SETUP_ENTRY, FW_FUNCS.UI_SUB_PHOTO_ENTRY):
            u.reg_write(R.UC_ARM64_REG_X0, 0)
        elif addr == FW_FUNCS.UI_WIDGET_FIND:
            wid = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            u.reg_write(R.UC_ARM64_REG_X0, 0 if state["widget_find_null"] else widget_ptr(wid))
        elif addr == FW_FUNCS.UI_ROW_VALUE:
            item_id = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
            child_wid = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            u.reg_write(R.UC_ARM64_REG_X0, 0 if state["row_value_null"] else widget_ptr((item_id ^ child_wid) & 0xFFFF))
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
            u.reg_write(R.UC_ARM64_REG_X0, 0xFFFFFFFF if state["row_index_neg"] else item_row_map.get(item_id, 0xFFFFFFFF))
        elif addr == FW_FUNCS.UI_HIDE_ROW:
            state["hidden_rows"].append((u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF,
                                         u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF))
        elif addr == FW_FUNCS.UI_ROW_ENABLE:
            state["row_enabled"].append((u.reg_read(R.UC_ARM64_REG_X0),
                                         u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF))
        elif addr == FW_FUNCS.UI_ENTRY_GUARD:
            u.reg_write(R.UC_ARM64_REG_X0, state["entry_guard"])
        elif addr == FW_FUNCS.UI_SET_CURSOR:
            state["cursor"] = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
        elif addr == FW_FUNCS.UI_SET_MARK:
            state["mark"] = (u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF, u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF)
            u.reg_write(R.UC_ARM64_REG_X0, 1)
        elif addr == FW_FUNCS.UI_PARENT_GUARD:
            u.reg_write(R.UC_ARM64_REG_X0, state["parent_guard"])
        elif addr == FW_FUNCS.UI_LANGUAGE:
            u.reg_write(R.UC_ARM64_REG_X0, state["lang"])
        elif addr == FW_FUNCS.UI_FONT_CACHE:
            u.reg_write(R.UC_ARM64_REG_X0, state["font_cache"])
        elif addr == FW_FUNCS.UI_FONT_FACE:
            lang = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            val = state["font_face_override"]
            if val is None:
                val = 2 if lang == FW_DATA.LANG_ZH_INDEX else 16
            u.reg_write(R.UC_ARM64_REG_X0, val)
        elif addr == FW_FUNCS.UI_FONT_SIZE:
            lang = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            val = state["font_size_override"]
            if val is None:
                val = 38 if lang == FW_DATA.LANG_ZH_INDEX else 36
            u.reg_write(R.UC_ARM64_REG_X0, val)
        elif addr == FW_FUNCS.UI_FONT_ALIGN:
            lang = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
            override = state["font_align_override"]
            if override is None:
                horiz = 98 if lang == FW_DATA.LANG_ZH_INDEX else 75
                vert = 100
            else:
                horiz, vert = override
            u.mem_write(u.reg_read(R.UC_ARM64_REG_X2), bytes([horiz]))
            u.mem_write(u.reg_read(R.UC_ARM64_REG_X3), bytes([vert]))
        elif addr == FW_FUNCS.CAM_INFO_GET:
            u.reg_write(R.UC_ARM64_REG_X0, 4321)
        else:
            return
        u.reg_write(R.UC_ARM64_REG_X0, u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFFFFFFFFFF)

    uc.hook_add(UC_HOOK_CODE, on_code)

    def call(fn_va: int, x0: int = 0, x1: int = 0) -> int:
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_X0, x0)
        uc.reg_write(R.UC_ARM64_REG_X1, x1)
        uc.reg_write(R.UC_ARM64_REG_X30, STOP)
        uc.emu_start(fn_va, STOP, count=8_000_000)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP, f"did not reach STOP from {fn_va:#x}"
        return uc.reg_read(R.UC_ARM64_REG_X0)

    def call_guard(fn_va: int, x0: int, x1: int, x2: int, x3: int) -> int:
        uc.reg_write(R.UC_ARM64_REG_X2, x2)
        uc.reg_write(R.UC_ARM64_REG_X3, x3)
        return call(fn_va, x0, x1)

    for name, expected in (("photo", 0x1101), ("setup", 0x2201), ("cam_sounds", 0x3301)):
        assert call(syms[f"z502_menu_{name}_entry"], WIN_VA) == expected
    for name, expected in (("photo", 0x1102), ("setup", 0x2202), ("cam_sounds", 0x3302)):
        assert call(syms[f"z502_menu_{name}_refresh"], WIN_VA) == expected
    assert all(slot in state["text_slots"] for slot in (250, 252, 254, 256, 258, 260))
    print("PASS 1: slim parent entry/refresh for photo/setup/camera_sounds cover all 9 menu rows")

    assert call(syms["z502_menu_guard_custom"]) == 1
    assert call(syms["z502_menu_guard_parent"]) == state["parent_guard"]
    call(syms["z502_menu_restore_stock_sub"], 0)
    print("PASS 2: menu guard helpers and stock sub-page restore")

    state["row_index_neg"] = True
    assert call(syms["z502_menu_photo_refresh"], WIN_VA) == 0x1102
    state["row_index_neg"] = False
    state["row_value_null"] = True
    assert call(syms["z502_menu_setup_refresh"], WIN_VA) == 0x2202
    state["row_value_null"] = False
    state["widget_find_null"] = True
    state["lang"] = FW_DATA.LANG_ZH_INDEX
    assert call(syms["z502_menu_photo_refresh"], WIN_VA) == 0x1102
    assert call(syms["z502_menu_sub_photo_entry"], SUB_WIN_VA) == 0
    assert call(syms["z502_menu_sub_setup_entry"], SUB_WIN_VA) == 0
    state["widget_find_null"] = False
    state["lang"] = FW_DATA.LANG_EN_INDEX
    print("PASS 3: null widget/value/row-index and inactive sub-page fallback branches")

    for idx, item in enumerate(menu_items):
        state["text_slots"].clear()
        state["utf8_slots"].clear()
        state["text_modes"].clear()
        uc.mem_write(NAV_VA, struct.pack("<Q", WIN_VA))
        call(syms[f"z502_menu_open_item_{idx}"], NAV_VA)
        assert state["text_slots"][241][0] == item["options"][0], item["id"]
        domain = item["sub_domain"]
        page_va = SUB_PAGE_BY_DOMAIN[domain]
        hdr, elems, items, events, vp20, _, _ = struct.unpack("<7Q", uc.mem_read(page_va, 56))
        assert hdr == FW_DATA.SUB_HDR_CLEAN_LIST
        assert items != 0 and events != 0 and elems != 0
        special_count = {"shutter_sound": 3, "shutter_sd_more": 1, "ai_bird": 1, "ai_other": 1}
        expected_count = special_count.get(item["id"], len(item["options"]))
        assert (vp20 & 0xFFFF) == expected_count, f"{item['id']} count {vp20 & 0xFFFF} != {expected_count}"

        call(syms[SUB_WRAPPER_BY_DOMAIN[domain]], SUB_WIN_VA)
        assert state["text_slots"][240][0] == item["title"], item["id"]
        state["entry_guard"] = 1
        call(syms[SUB_WRAPPER_BY_DOMAIN[domain]], SUB_WIN_VA)
        state["entry_guard"] = 0

        uc.mem_write(SUB_WIN_VA + 0x50, struct.pack("<Q", page_va))
        uc.mem_write(SUB_WIN_VA + 0x32, struct.pack("<H", 0))
        uc.mem_write(SUB_WIN_VA + 0x58, struct.pack("<H", 0))
        uc.mem_write(NAV_VA, struct.pack("<Q", SUB_WIN_VA))
        state["previews"].clear()
        call(syms["z502_menu_pick_custom"], NAV_VA)
        picked_item, picked_row = struct.unpack("<II", uc.mem_read(FW_DATA.MENU_STATE_VA + 0x1C, 8))
        assert picked_item == idx and picked_row == 0, (item["id"], picked_item, picked_row)
        assert state["text_slots"][item["value_slot"]][0], item["id"]

        if expected_count > 1:
            uc.mem_write(SUB_WIN_VA + 0x32, struct.pack("<H", 1))
            state["text_slots"].clear()
            call(syms["z502_menu_pick_custom"], NAV_VA)
            picked_item, picked_row = struct.unpack("<II", uc.mem_read(FW_DATA.MENU_STATE_VA + 0x1C, 8))
            assert picked_item == idx and picked_row == 1, (item["id"], picked_item, picked_row)
            assert state["text_slots"][item["value_slot"]][0], item["id"]
            uc.mem_write(SUB_WIN_VA + 0x32, struct.pack("<H", 0))
            call(syms["z502_menu_pick_custom"], NAV_VA)
    print("PASS 4: all 9 slim menus open, render sub-page, pick option rows, and invoke handlers")

    state["lang"] = FW_DATA.LANG_ZH_INDEX
    uc.mem_write(NAV_VA, struct.pack("<Q", WIN_VA))
    call(syms["z502_menu_open_item_0"], NAV_VA)
    call(syms["z502_menu_sub_setup_entry"], SUB_WIN_VA)
    assert 240 in state["utf8_slots"] and 241 in state["utf8_slots"]
    state["lang"] = FW_DATA.LANG_EN_INDEX
    print("PASS 5: Chinese sub-page entry renders UTF-8 title/options on slim preset")

    high_speed_idx = next(i for i, item in enumerate(menu_items) if item["id"] == "high_speed_raw")
    uc.mem_write(NAV_VA, struct.pack("<Q", WIN_VA))
    call(syms[f"z502_menu_open_item_{high_speed_idx}"], NAV_VA)
    page_va = FW_DATA.SUB_PHOTO_PAGE_VA
    items_ptr = struct.unpack("<Q", uc.mem_read(page_va + 0x10, 8))[0]
    count = struct.unpack("<H", uc.mem_read(page_va + 0x20, 2))[0]
    assert count == 2
    uc.mem_write(SUB_WIN_VA + 0x50, struct.pack("<Q", page_va))
    uc.mem_write(NAV_VA, struct.pack("<Q", SUB_WIN_VA))

    call(syms["z502_menu_pick_custom"], 0)
    uc.mem_write(NAV_VA, struct.pack("<Q", 0))
    call(syms["z502_menu_pick_custom"], NAV_VA)
    uc.mem_write(NAV_VA, struct.pack("<Q", SUB_WIN_VA))
    uc.mem_write(SUB_WIN_VA + 0x50, struct.pack("<Q", 0x123456))
    call(syms["z502_menu_pick_custom"], NAV_VA)

    uc.mem_write(SUB_WIN_VA + 0x50, struct.pack("<Q", page_va))
    saved_items = struct.unpack("<Q", uc.mem_read(page_va + 0x10, 8))[0]
    uc.mem_write(page_va + 0x10, struct.pack("<Q", 0))
    call(syms["z502_menu_pick_custom"], NAV_VA)
    uc.mem_write(page_va + 0x10, struct.pack("<Q", saved_items))

    saved_count_word = bytes(uc.mem_read(page_va + 0x20, 8))
    uc.mem_write(page_va + 0x20, struct.pack("<H", count + 1))
    call(syms["z502_menu_pick_custom"], NAV_VA)
    uc.mem_write(page_va + 0x20, saved_count_word)

    uc.mem_write(SUB_WIN_VA + 0x32, struct.pack("<H", count))
    uc.mem_write(SUB_WIN_VA + 0x58, struct.pack("<H", 0))
    call(syms["z502_menu_pick_custom"], NAV_VA)
    uc.mem_write(SUB_WIN_VA + 0x32, struct.pack("<H", 0))

    row0_item_va = items_ptr + 24
    saved_item_word = bytes(uc.mem_read(row0_item_va, 4))
    uc.mem_write(row0_item_va, struct.pack("<I", 0))
    call(syms["z502_menu_pick_custom"], NAV_VA)
    uc.mem_write(row0_item_va, saved_item_word)

    call(syms["z502_menu_open_item_0"], NAV_VA)
    print("PASS 6: menu pick/open defensive branches exercised")

    font_slot = 250
    call(syms["z502_menu_apply_font_slot"], 0)
    call(syms["z502_menu_apply_font_slot"], 999)
    state["font_cache"] = FW_DATA.FONT_CACHE_VA ^ 8
    call(syms["z502_menu_apply_font_slot"], font_slot)
    state["font_cache"] = FW_DATA.FONT_CACHE_VA
    state["font_face_override"] = 24
    call(syms["z502_menu_apply_font_slot"], font_slot)
    state["font_face_override"] = 16
    state["font_size_override"] = 0
    call(syms["z502_menu_apply_font_slot"], font_slot)
    state["font_size_override"] = 65
    call(syms["z502_menu_apply_font_slot"], font_slot)
    state["font_size_override"] = 36
    state["font_align_override"] = (0, 100)
    call(syms["z502_menu_apply_font_slot"], font_slot)
    state["font_align_override"] = (75, 99)
    call(syms["z502_menu_apply_font_slot"], font_slot)
    state["font_align_override"] = None
    uc.mem_write(FW_DATA.FONT_CACHE_VA + 64, struct.pack("<QQ", 0, 0))
    call(syms["z502_menu_apply_font_slot"], font_slot)
    uc.mem_write(FW_DATA.FONT_CACHE_VA + 64, struct.pack("<QQ", 0x1122334455667788, 0x99AABBCCDDEEFF00))
    call(syms["z502_menu_apply_font_slot"], font_slot)
    print("PASS 7: font slot validation and font cache early-return branches")

    assert call_guard(syms["z502_menu_sub_setup_entry"], SUB_WIN_VA, 0, 0, 0) in (0, 1)
    print("MENU NAVIGATION UNICORN OK")


if __name__ == "__main__":
    run_tests()