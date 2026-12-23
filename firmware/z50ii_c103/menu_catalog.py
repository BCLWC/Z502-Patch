"""Pure Nikon Z50II (C1.03) native menu target & leaf sub-page catalog.

Contains ONLY target-firmware UI metadata verified against stock eg2295_0103d0.bi
(no feature or business logic). Modeled on z52-patch's data-driven menu catalog so
runtime/z502_menu_kit.c and z502patch/menu_gen.py stay target-agnostic.
"""
from __future__ import annotations

from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS

MENU_VALID_TARGETS = ("photo", "video", "setup", "custom", "camera_sounds")

MENU_TARGET_CODES = {
    "photo": "Z502_MENU_TARGET_PHOTO",
    "video": "Z502_MENU_TARGET_VIDEO",
    "setup": "Z502_MENU_TARGET_SETUP",
    "custom": "Z502_MENU_TARGET_CUSTOM",
    "camera_sounds": "Z502_MENU_TARGET_CAM_SOUNDS",
}

MENU_ITEM_ID_BASE = FW_DATA.MENU_ITEM_ID_BASE  # 0x4B00 (19200), zero collisions across all 1,742 pages

# Domain-isolated unused leaf sub-pages (sidebar icon is determined by Page ID range)
MENU_SUB_DOMAINS: dict[str, dict] = {
    "photo": {
        "code": "Z502_SUB_DOMAIN_PHOTO",
        "page_id": FW_DATA.SUB_PHOTO_PAGE_ID,         # 0x0BC
        "page_va": FW_DATA.SUB_PHOTO_PAGE_VA,         # 0x0A028D1618
        "entry_ptr_va": FW_DATA.SUB_PHOTO_ENTRY_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_SUB_PHOTO_ENTRY,   # 0x4060B6EC
        "fw_ok_va": FW_FUNCS.UI_SUB_PHOTO_OK,         # 0x4060B700
        "hook_entry_sym": "z502_menu_sub_photo_entry",
    },
    "video": {
        "code": "Z502_SUB_DOMAIN_VIDEO",
        "page_id": FW_DATA.OPEN_SUBPAGE,              # 0x114 (canonical clean list layout)
        "page_va": FW_DATA.SUB_PAGE_VA,               # 0x0A028C1E48
        "entry_ptr_va": FW_DATA.SUB_ENTRY_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_SUB_ENTRY,         # 0x40579CE8
        "fw_ok_va": FW_FUNCS.UI_SUB_OK,               # 0x40579D54
        "hook_entry_sym": "z502_menu_sub_entry",
    },
    "custom": {
        "code": "Z502_SUB_DOMAIN_CUSTOM",
        "page_id": FW_DATA.SUB_CUSTOM_PAGE_ID,        # 0x23F
        "page_va": FW_DATA.SUB_CUSTOM_PAGE_VA,        # 0x0A028BC8A8
        "entry_ptr_va": FW_DATA.SUB_CUSTOM_ENTRY_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_SUB_CUSTOM_ENTRY,  # 0x40543DC4
        "fw_ok_va": FW_FUNCS.UI_SUB_CUSTOM_OK,        # 0x40524B24
        "hook_entry_sym": "z502_menu_sub_custom_entry",
    },
    "setup": {
        "code": "Z502_SUB_DOMAIN_SETUP",
        "page_id": FW_DATA.SUB_SETUP_PAGE_ID,         # 0x2D5 (Z5 II was 0x2D7)
        "page_va": FW_DATA.SUB_SETUP_PAGE_VA,         # 0x0A028CCBB8
        "entry_ptr_va": FW_DATA.SUB_SETUP_ENTRY_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_SUB_SETUP_ENTRY,   # 0x405B6028
        "fw_ok_va": FW_FUNCS.UI_SUB_SETUP_OK,         # 0x405B60AC
        "hook_entry_sym": "z502_menu_sub_setup_entry",
    },
}

# Supported parent menu tables where features can declaratively insert MenuItemSpec rows
MENU_TARGET_META: dict[str, dict] = {
    "photo": {
        "label": "Photo Shooting Menu (0x01A)",
        "page_id": FW_DATA.PHOTO_PAGE_ID,
        "page_va": FW_DATA.PHOTO_PAGE_VA,
        "sub_domain": "photo",
        "stock_count": FW_DATA.STOCK_PHOTO_COUNT,
        "rows_ptr_va": FW_DATA.PHOTO_ROWS_PTR_VA,
        "events_ptr_va": FW_DATA.PHOTO_EVENTS_PTR_VA,
        "count_va": FW_DATA.PHOTO_COUNT_VA,
        "stock_rows": FW_DATA.STOCK_PHOTO_ROWS,
        "stock_events": FW_DATA.STOCK_PHOTO_EVENTS,
        "entry_ptr_va": FW_DATA.PHOTO_ENTRY_PTR_VA,
        "refresh_ptr_va": FW_DATA.PHOTO_REFRESH_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_PHOTO_ENTRY,
        "fw_refresh_va": FW_FUNCS.UI_PHOTO_REFRESH,
        "tpl_row_idx": 9,          # Tone mode (str=0x6A2, item=0x2C6A, flags=0x10104D, opens 0x2C)
        "tpl_open_page": 0x2C,
        "unhide_custom_on_entry": False,
        "rows_sym": "z502_menu_photo_rows",
        "events_sym": "z502_menu_photo_events",
        "hook_entry_sym": "z502_menu_photo_entry",
        "hook_refresh_sym": "z502_menu_photo_refresh",
        "has_macro": "Z502_MENU_HAS_PHOTO",
        "total_macro": "Z502_MENU_PHOTO_TOTAL_ROWS",
    },
    "video": {
        "label": "Video Recording Menu (0x105)",
        "page_id": FW_DATA.VIDEO_PAGE_ID,
        "page_va": FW_DATA.VIDEO_PAGE_VA,
        "sub_domain": "video",
        "stock_count": FW_DATA.STOCK_VIDEO_COUNT,
        "rows_ptr_va": FW_DATA.VIDEO_ROWS_PTR_VA,
        "events_ptr_va": FW_DATA.VIDEO_EVENTS_PTR_VA,
        "count_va": FW_DATA.VIDEO_COUNT_VA,
        "stock_rows": FW_DATA.STOCK_VIDEO_ROWS,
        "stock_events": FW_DATA.STOCK_VIDEO_EVENTS,
        "entry_ptr_va": FW_DATA.VIDEO_ENTRY_PTR_VA,
        "refresh_ptr_va": FW_DATA.VIDEO_REFRESH_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_VIDEO_ENTRY,
        "fw_refresh_va": FW_FUNCS.UI_VIDEO_REFRESH,
        "tpl_row_idx": 9,          # Stock hidden row (item=0x2FF8, flags=0x10104D, opens 0x114)
        "tpl_open_page": FW_DATA.OPEN_SUBPAGE,
        "restore_stock_sub_row": 9,
        "unhide_custom_on_entry": False,
        "rows_sym": "z502_menu_video_rows",
        "events_sym": "z502_menu_video_events",
        "hook_entry_sym": "z502_menu_video_entry",
        "hook_refresh_sym": "z502_menu_video_refresh",
        "has_macro": "Z502_MENU_HAS_VIDEO",
        "total_macro": "Z502_MENU_VIDEO_TOTAL_ROWS",
    },
    "custom": {
        "label": "Custom Settings Menu a..g (0x18A)",
        "page_id": FW_DATA.CUSTOM_LIST_PAGE_ID,
        "page_va": FW_DATA.CUSTOM_LIST_PAGE_VA,
        "sub_domain": "custom",
        "stock_count": FW_DATA.STOCK_CUSTOM_LIST_COUNT,
        "rows_ptr_va": FW_DATA.CUSTOM_LIST_ROWS_PTR_VA,
        "events_ptr_va": FW_DATA.CUSTOM_LIST_EVENTS_PTR_VA,
        "count_va": FW_DATA.CUSTOM_LIST_COUNT_VA,
        "stock_rows": FW_DATA.STOCK_CUSTOM_LIST_ROWS,
        "stock_events": FW_DATA.STOCK_CUSTOM_LIST_EVENTS,
        "entry_ptr_va": FW_DATA.CUSTOM_LIST_ENTRY_PTR_VA,
        "refresh_ptr_va": FW_DATA.CUSTOM_LIST_REFRESH_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_CUSTOM_LIST_ENTRY,
        "fw_refresh_va": FW_FUNCS.UI_CUSTOM_LIST_REFRESH,
        "tpl_row_idx": 87,         # Brightness information display (item=0x3498, flags=0x101849, r7=0x130013, opens 0x220)
        "tpl_open_page": 0x220,
        # Relocate stock hidden g-category placeholder (row 76, item 0x3434, cat=7 in 0x429D5884)
        "reuse_hidden_items": ((76, 0x3434),),
        "unhide_custom_on_entry": True,
        "hide_badge_on_refresh": True,
        "rows_sym": "z502_menu_custom_rows",
        "events_sym": "z502_menu_custom_events",
        "hook_entry_sym": "z502_menu_custom_entry",
        "hook_refresh_sym": "z502_menu_custom_refresh",
        "has_macro": "Z502_MENU_HAS_CUSTOM",
        "total_macro": "Z502_MENU_CUSTOM_TOTAL_ROWS",
    },
    "camera_sounds": {
        "label": "Setup -> Camera Sounds (0x2D3)",
        "page_id": FW_DATA.CAMERA_SOUNDS_PAGE_ID,
        "page_va": FW_DATA.CAMERA_SOUNDS_PAGE_VA,
        "sub_domain": "setup",
        "stock_count": FW_DATA.STOCK_CAMERA_SOUNDS_COUNT,
        "rows_ptr_va": FW_DATA.CAMERA_SOUNDS_ROWS_PTR_VA,
        "events_ptr_va": FW_DATA.CAMERA_SOUNDS_EVENTS_PTR_VA,
        "count_va": FW_DATA.CAMERA_SOUNDS_COUNT_VA,
        "stock_rows": FW_DATA.STOCK_CAMERA_SOUNDS_ROWS,
        "stock_events": FW_DATA.STOCK_CAMERA_SOUNDS_EVENTS,
        "entry_ptr_va": FW_DATA.CAMERA_SOUNDS_ENTRY_PTR_VA,
        "refresh_ptr_va": FW_DATA.CAMERA_SOUNDS_REFRESH_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_CAMERA_SOUNDS_ENTRY,
        "fw_refresh_va": FW_FUNCS.UI_CAMERA_SOUNDS_REFRESH,
        "tpl_row_idx": 2,          # Stock hidden Shutter sound type (item=0x39AB, flags=0x10104D, opens 0x2D5)
        "tpl_open_page": FW_DATA.SUB_SETUP_PAGE_ID,
        "force_r10": 0x2,          # Match Beep on/off row height/style (stock row 2 has r10=0x3A)
        "unhide_custom_on_entry": True,
        "rows_sym": "z502_menu_cam_sounds_rows",
        "events_sym": "z502_menu_cam_sounds_events",
        "hook_entry_sym": "z502_menu_cam_sounds_entry",
        "hook_refresh_sym": "z502_menu_cam_sounds_refresh",
        "has_macro": "Z502_MENU_HAS_CAM_SOUNDS",
        "total_macro": "Z502_MENU_CAM_SOUNDS_TOTAL_ROWS",
    },
    "setup": {
        "label": "Setup Menu (0x297)",
        "page_id": FW_DATA.SETUP_PAGE_ID,
        "page_va": FW_DATA.SETUP_PAGE_VA,
        "sub_domain": "setup",
        "stock_count": FW_DATA.STOCK_SETUP_COUNT,
        "rows_ptr_va": FW_DATA.SETUP_ROWS_PTR_VA,
        "events_ptr_va": FW_DATA.SETUP_EVENTS_PTR_VA,
        "count_va": FW_DATA.SETUP_COUNT_VA,
        "stock_rows": FW_DATA.STOCK_SETUP_ROWS,
        "stock_events": FW_DATA.STOCK_SETUP_EVENTS,
        "entry_ptr_va": FW_DATA.SETUP_ENTRY_PTR_VA,
        "refresh_ptr_va": FW_DATA.SETUP_REFRESH_PTR_VA,
        "fw_entry_va": FW_FUNCS.UI_SETUP_ENTRY,
        "fw_refresh_va": FW_FUNCS.UI_SETUP_REFRESH,
        "tpl_row_idx": 29,         # Camera sounds (str=0x764, item=0x3797, opens 0x2D3)
        "tpl_open_page": FW_DATA.CAMERA_SOUNDS_PAGE_ID,
        "unhide_custom_on_entry": False,
        "rows_sym": "z502_menu_setup_rows",
        "events_sym": "z502_menu_setup_events",
        "hook_entry_sym": "z502_menu_setup_entry",
        "hook_refresh_sym": "z502_menu_setup_refresh",
        "has_macro": "Z502_MENU_HAS_SETUP",
        "total_macro": "Z502_MENU_SETUP_TOTAL_ROWS",
    },
}

# Setup -> Firmware Version (0x2EB) page metadata for status-line injection (z502_fwver)
FWVER_PAGE_META: dict[str, int | str] = {
    "label": "Setup -> Firmware Version (0x2EB)",
    "page_id": FW_DATA.FWVER_PAGE_ID,
    "page_va": FW_DATA.FWVER_PAGE_VA,
    "entry_ptr_va": FW_DATA.FWVER_ENTRY_PTR_VA,
    "refresh_ptr_va": FW_DATA.FWVER_REFRESH_PTR_VA,
    "fw_entry_va": FW_FUNCS.UI_FWVER_ENTRY,
    "fw_refresh_va": FW_FUNCS.UI_FWVER_REFRESH,
    "elements_va": FW_DATA.FWVER_ELEMENTS_VA,
    "badge_wid": FW_DATA.FWVER_BADGE_WID,       # 0x0CFD: (143,254)-(183,290)
    "text_wid": FW_DATA.FWVER_TEXT_WID,         # 0x105A: (236,262)-(652,290) 416x28
    "style_badge": FW_DATA.FWVER_STYLE_BADGE,
    "style_text": FW_DATA.FWVER_STYLE_TEXT,
    "prop_update": FW_DATA.FWVER_PROP_UPDATE,
    "color_black": FW_DATA.FWVER_COLOR_BLACK,
    "color_white": FW_DATA.FWVER_COLOR_WHITE,
}
