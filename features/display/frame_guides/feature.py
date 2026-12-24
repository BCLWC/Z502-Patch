"""Viewfinder / Live View Aspect Ratio Frame Guides feature for Nikon Z50II C1.03."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class FrameGuidesFeature(Feature):
    name = "frame_guides"
    domain = "display"
    description = (
        "Live View aspect-ratio composition guides (9:16, 2.39:1, 2.35:1, 1:1, 4:5) "
        "on LCD & EVF in Video Recording Menu (0x105 -> 0x114), persisted in Word3 (0x0F2C)"
    )
    requires = ("gate",)
    c_sources = (_DIR / "frame_guides.c",)
    ram_bytes = 0  # pure RO; persisted in Word3 bits 6..8

    def hooks(self) -> list[HookSpec]:
        site, callee = FW_HOOKS.OSD_REC_FLUSH_SITE
        return [
            HookSpec(
                target_va=site,
                orig_callee=callee,
                fn="z502_frame_guides_rec_flush_hook",
                kind="direct_bl",
                purpose="view 0x01 OSD rec-frame flush -> overlay aspect ratio frame guides",
            )
        ]

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="frame_guides",
                title="Video Aspect Crop",
                title_zh="视频画幅裁切",
                options=(
                    "Off",
                    "9:16 Vertical",
                    "2.39:1 Cinema",
                    "2.35:1 Scope",
                    "1:1 Square",
                    "4:5 Portrait",
                ),
                options_zh=(
                    "关闭",
                    "9:16 竖屏",
                    "2.39:1 电影",
                    "2.35:1 宽屏",
                    "1:1 正方形",
                    "4:5 竖幅",
                ),
                short_options=("Off", "9:16", "2.39", "2.35", "1:1", "4:5"),
                short_options_zh=("关", "9:16", "2.39", "2.35", "1:1", "4:5"),
                get_fn="z502_frame_guides_menu_get",
                pick_fn="z502_frame_guides_menu_pick",
                after_stock_row=2,  # under Video Bitrate in Video Recording Menu (0x105)
                kind="choice",
                category="video",
                target="video",
            )
        ]
