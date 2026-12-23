#!/usr/bin/env python3
"""Offline verification of Z50II C1.03 native menu catalog & UI symbols against stock EG."""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.z50ii_c103.menu_catalog import (  # noqa: E402
    FWVER_PAGE_META,
    MENU_ITEM_ID_BASE,
    MENU_SUB_DOMAINS,
    MENU_TARGET_META,
    MENU_VALID_TARGETS,
)
from firmware.z50ii_c103.symbols import (  # noqa: E402
    FW_DATA,
    FW_FUNCS,
    STOCK_BASE_VA,
    STOCK_DATA_BYTES,
    STOCK_DATA_OFFSET,
    STOCK_DATA_VA,
)
from z502patch import builder  # noqa: E402


def _va_to_off(va: int) -> int:
    if STOCK_BASE_VA <= va < STOCK_BASE_VA + STOCK_DATA_OFFSET:
        return va - STOCK_BASE_VA
    if STOCK_DATA_VA <= va < STOCK_DATA_VA + STOCK_DATA_BYTES:
        return va - STOCK_DATA_VA + STOCK_DATA_OFFSET
    raise AssertionError(f"VA {va:#x} outside Z50II EG address space")


def _u16(eg: bytes, va: int) -> int:
    return struct.unpack_from("<H", eg, _va_to_off(va))[0]


def _u32(eg: bytes, va: int) -> int:
    return struct.unpack_from("<I", eg, _va_to_off(va))[0]


def _u64(eg: bytes, va: int) -> int:
    return struct.unpack_from("<Q", eg, _va_to_off(va))[0]


def _read_events(eg: bytes, va: int) -> list[tuple[int, int, int, int]]:
    out = []
    for i in range(120):
        rec = struct.unpack_from("<4Q", eg, _va_to_off(va + i * 32))
        out.append(rec)
        if rec[0] == FW_DATA.EVENT_TERM_CODE:
            return out
    raise AssertionError(f"Unterminated event table at {va:#x}")


def test_menu_header_sync() -> None:
    header = (builder.FIRMWARE_DIR / "fw_api.h").read_text(encoding="utf-8")
    defs = dict(re.findall(r"#define\s+(\w+)\s+([0-9A-Za-z_x]+)", header))

    data_pairs = (
        ("FW_PHOTO_PAGE_VA", "PHOTO_PAGE_VA"),
        ("FW_SUB_PHOTO_PAGE_VA", "SUB_PHOTO_PAGE_VA"),
        ("FW_VIDEO_PAGE_VA", "VIDEO_PAGE_VA"),
        ("FW_SUB_PAGE_VA", "SUB_PAGE_VA"),
        ("FW_CUSTOM_LIST_PAGE_VA", "CUSTOM_LIST_PAGE_VA"),
        ("FW_SUB_CUSTOM_PAGE_VA", "SUB_CUSTOM_PAGE_VA"),
        ("FW_SETUP_PAGE_VA", "SETUP_PAGE_VA"),
        ("FW_CAMERA_SOUNDS_PAGE_VA", "CAMERA_SOUNDS_PAGE_VA"),
        ("FW_SUB_SETUP_PAGE_VA", "SUB_SETUP_PAGE_VA"),
        ("FW_STOCK_SUB_ELEMENTS", "STOCK_SUB_ELEMENTS"),
        ("FW_STOCK_SUB_ITEMS", "STOCK_SUB_ITEMS"),
        ("FW_STOCK_SUB_EVENTS", "STOCK_SUB_EVENTS"),
        ("FW_SUB_HDR_CLEAN_LIST", "SUB_HDR_CLEAN_LIST"),
        ("FW_SUB_GEOM_CLEAN_20", "SUB_GEOM_CLEAN_20"),
        ("FW_SUB_GEOM_CLEAN_28", "SUB_GEOM_CLEAN_28"),
        ("FW_SUB_GEOM_CLEAN_30", "SUB_GEOM_CLEAN_30"),
        ("FW_STYLE_WORDS_VA", "STYLE_WORDS_VA"),
        ("FW_FONT_CACHE_VA", "FONT_CACHE_VA"),
        ("FW_MENU_TITLE_WIDGET", "MENU_TITLE_WIDGET"),
        ("FW_MENU_VALUE_WIDGET", "MENU_VALUE_WIDGET"),
        ("FW_MENU_CHEVRON_WIDGET", "MENU_CHEVRON_WIDGET"),
        ("FW_MENU_BADGE_WIDGET", "MENU_BADGE_WIDGET"),
        ("FW_LANG_EN", "LANG_EN_INDEX"),
        ("FW_MENU_REF_LABEL_ID", "MENU_REF_LABEL_ID"),
        ("FW_TEXT_STYLE_TITLE", "TEXT_STYLE_TITLE"),
        ("FW_TEXT_STYLE_LABEL", "TEXT_STYLE_LABEL"),
        ("FW_TEXT_STYLE_VALUE", "TEXT_STYLE_VALUE"),
        ("FW_FWVER_PAGE_VA", "FWVER_PAGE_VA"),
        ("FW_FWVER_ENTRY_PTR_VA", "FWVER_ENTRY_PTR_VA"),
        ("FW_FWVER_BADGE_WID", "FWVER_BADGE_WID"),
        ("FW_FWVER_TEXT_WID", "FWVER_TEXT_WID"),
        ("FW_FWVER_STYLE_BADGE", "FWVER_STYLE_BADGE"),
        ("FW_FWVER_STYLE_TEXT", "FWVER_STYLE_TEXT"),
        ("FW_FWVER_PROP_UPDATE", "FWVER_PROP_UPDATE"),
        ("FW_FWVER_COLOR_BLACK", "FWVER_COLOR_BLACK"),
        ("FW_FWVER_COLOR_WHITE", "FWVER_COLOR_WHITE"),
    )
    for c_name, py_name in data_pairs:
        val = int(defs[c_name].rstrip("ULLu"), 0)
        assert val == getattr(FW_DATA, py_name), f"{c_name} ({val:#x}) != FW_DATA.{py_name}"

    fn_names = [k for k in dir(FW_FUNCS) if k.startswith("UI_")]
    assert len(fn_names) >= 40
    for py_name in fn_names:
        c_name = f"FW_FN_{py_name}"
        val = int(defs[c_name].rstrip("ULL"), 16)
        assert val == getattr(FW_FUNCS, py_name), f"{c_name} ({val:#x}) != FW_FUNCS.{py_name}"
    print(f"PASS menu_header_sync: {len(data_pairs)} data + {len(fn_names)} UI fn constants match fw_api.h")


def test_menu_catalog_against_stock_eg() -> None:
    pkg = builder.firmware_package()
    eg = builder.resolve_stock(pkg).read_bytes()
    assert STOCK_DATA_OFFSET + STOCK_DATA_BYTES == len(eg)

    # 1. Parent targets
    for target in MENU_VALID_TARGETS:
        meta = MENU_TARGET_META[target]
        pid = meta["page_id"]
        ent = FW_DATA.UI_PAGE_TABLE_VA + (pid - 1) * FW_DATA.UI_PAGE_STRIDE
        assert (_u64(eg, ent) >> 16) == pid, f"{target}: page table ident mismatch"
        assert _u64(eg, ent + 0x28) == meta["entry_ptr_va"], f"{target}: handler ptr mismatch"
        assert _u64(eg, ent + 0x50) == meta["page_va"], f"{target}: desc ptr mismatch"
        assert _u64(eg, meta["rows_ptr_va"]) == meta["stock_rows"], f"{target}: rows ptr mismatch"
        assert _u64(eg, meta["events_ptr_va"]) == meta["stock_events"], f"{target}: events ptr mismatch"
        assert _u16(eg, meta["count_va"]) == meta["stock_count"], f"{target}: stock_count mismatch"
        assert _u64(eg, meta["entry_ptr_va"]) == meta["fw_entry_va"], f"{target}: entry fn mismatch"
        assert _u64(eg, meta["refresh_ptr_va"]) == meta["fw_refresh_va"], f"{target}: refresh fn mismatch"

        tpl_idx = meta["tpl_row_idx"]
        tpl_ev_va = _u64(eg, meta["stock_events"] + tpl_idx * 8)
        tr = _read_events(eg, tpl_ev_va)
        opens = [r for r in tr if r[3] == meta["tpl_open_page"]]
        assert len(opens) >= 3, f"{target}: template row {tpl_idx} does not open {meta['tpl_open_page']:#x}"
        assert any(r[2] == FW_FUNCS.UI_PARENT_GUARD for r in opens), f"{target}: missing UI_PARENT_GUARD"

        for row_idx, expected_item_id in meta.get("reuse_hidden_items", ()):
            actual_item_id = _u32(eg, meta["stock_rows"] + row_idx * 44 + 24)
            assert actual_item_id == expected_item_id, (
                f"{target}: reuse row {row_idx} item {actual_item_id:#x} != {expected_item_id:#x}"
            )

    # 2. Domain leaf sub-pages
    for dom, dm in MENU_SUB_DOMAINS.items():
        pid = dm["page_id"]
        ent = FW_DATA.UI_PAGE_TABLE_VA + (pid - 1) * FW_DATA.UI_PAGE_STRIDE
        assert (_u64(eg, ent) >> 16) == pid, f"sub-domain {dom}: ident mismatch"
        assert _u64(eg, ent + 0x28) == dm["entry_ptr_va"], f"sub-domain {dom}: handler mismatch"
        assert _u64(eg, ent + 0x50) == dm["page_va"], f"sub-domain {dom}: desc mismatch"
        assert _u64(eg, dm["entry_ptr_va"]) == dm["fw_entry_va"], f"sub-domain {dom}: entry fn mismatch"

    # 3. Canonical leaf sub-page 0x114 structure
    assert _u64(eg, FW_DATA.SUB_PAGE_VA) == FW_DATA.SUB_HDR_CLEAN_LIST
    assert _u64(eg, FW_DATA.SUB_ELEMENTS_VA) == FW_DATA.STOCK_SUB_ELEMENTS
    assert _u64(eg, FW_DATA.SUB_ITEMS_VA) == FW_DATA.STOCK_SUB_ITEMS
    assert _u64(eg, FW_DATA.SUB_EVENTS_VA) == FW_DATA.STOCK_SUB_EVENTS
    assert _u16(eg, FW_DATA.SUB_COUNT_VA) == FW_DATA.STOCK_SUB_COUNT
    assert (_u64(eg, FW_DATA.SUB_COUNT_VA) & ~0xFFFF) == FW_DATA.SUB_GEOM_CLEAN_20
    assert _u64(eg, FW_DATA.SUB_PAGE_VA + 0x28) == FW_DATA.SUB_GEOM_CLEAN_28
    assert _u64(eg, FW_DATA.SUB_PAGE_VA + 0x30) == FW_DATA.SUB_GEOM_CLEAN_30

    elems = [struct.unpack_from("<17I", eg, _va_to_off(FW_DATA.STOCK_SUB_ELEMENTS + i * 68)) for i in range(4)]
    title_elems = [e for e in elems if e[1] == 1]
    assert len(title_elems) == 1 and title_elems[0][14] == FW_DATA.MENU_TITLE_WIDGET

    sub_tr = _read_events(eg, _u64(eg, FW_DATA.STOCK_SUB_EVENTS))
    ok_rows = [r for r in sub_tr if r[0] in (0x2B2, 0x2B7, 0x2DA)]
    assert len(ok_rows) == 3
    for r in ok_rows:
        assert r[1] == FW_FUNCS.UI_SUB_OK and r[3] == FW_DATA.POP_PAGE_CODE

    # 4. Firmware Version page (0x2EB) + bottom-row widget rects
    pid = FWVER_PAGE_META["page_id"]
    ent = FW_DATA.UI_PAGE_TABLE_VA + (pid - 1) * FW_DATA.UI_PAGE_STRIDE
    assert (_u64(eg, ent) >> 16) == pid
    assert _u64(eg, ent + 0x28) == FWVER_PAGE_META["entry_ptr_va"]
    assert _u64(eg, ent + 0x50) == FWVER_PAGE_META["page_va"]
    assert _u64(eg, FWVER_PAGE_META["entry_ptr_va"]) == FWVER_PAGE_META["fw_entry_va"]
    assert _u64(eg, FWVER_PAGE_META["refresh_ptr_va"]) == FWVER_PAGE_META["fw_refresh_va"]
    assert _u64(eg, FWVER_PAGE_META["page_va"] + 0x08) == FWVER_PAGE_META["elements_va"]

    found_rects: dict[int, tuple[int, int, int, int]] = {}
    for i in range(64):
        w = struct.unpack_from("<17I", eg, _va_to_off(FWVER_PAGE_META["elements_va"] + i * 68))
        if not any(w):
            break
        wid = w[14]
        found_rects[wid] = (w[6] & 0xFFFF, w[6] >> 16, w[7] & 0xFFFF, w[7] >> 16)
    assert found_rects[FW_DATA.FWVER_BADGE_WID] == (143, 254, 183, 290)
    assert found_rects[FW_DATA.FWVER_TEXT_WID] == (236, 262, 652, 290)

    # 5. MENU_ITEM_ID_BASE collision-free check across all 1,742 pages
    used_ids: set[int] = set()
    for p in range(1, FW_DATA.UI_PAGE_COUNT + 1):
        pe = FW_DATA.UI_PAGE_TABLE_VA + (p - 1) * FW_DATA.UI_PAGE_STRIDE
        desc = _u64(eg, pe + 0x50)
        if not (STOCK_DATA_VA <= desc < STOCK_DATA_VA + STOCK_DATA_BYTES):
            continue
        rows = _u64(eg, desc + 0x10)
        cnt = _u16(eg, desc + 0x20)
        if STOCK_BASE_VA <= rows < STOCK_BASE_VA + STOCK_DATA_OFFSET and 0 < cnt < 500:
            for i in range(cnt):
                used_ids.add(_u32(eg, rows + i * 44 + 24))
    for iid in range(MENU_ITEM_ID_BASE, MENU_ITEM_ID_BASE + 256):
        assert iid not in used_ids, f"Custom menu item ID {iid:#x} collides with stock!"

    print("PASS menu_catalog: 5 parent pages + 4 leaf sub-pages + 0x2EB fwver + 256 free item IDs verified against stock EG")


def main() -> int:
    test_menu_header_sync()
    test_menu_catalog_against_stock_eg()
    print("MENU CATALOG OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
