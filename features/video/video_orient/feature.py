"""Video Recording Orientation (MP4/MOV tkhd rotation metadata) for Nikon Z50II C1.03."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class VideoOrientFeature(Feature):
    name = "video_orient"
    domain = "video"
    description = (
        "Vertical / rotated video recording metadata (ISO MP4/MOV Track-1 tkhd display matrix) "
        "with live gravity-sensor Auto mode + fixed 90/270/180 deg locks in Video Menu (0x105)"
    )
    requires = ("gate",)
    c_sources = (_DIR / "video_orient.c",)
    ram_bytes = 0  # stateless; persisted in Word2 (0x0F20) bits 8..10

    def hooks(self) -> list[HookSpec]:
        site, callee = FW_HOOKS.VIDEO_TKHD_MATRIX_SITE
        return [
            HookSpec(
                target_va=site,
                orig_callee=callee,
                fn="z502_video_orient_tkhd_matrix",
                kind="direct_bl",
                purpose="MP4/MOV video track (Track 1) tkhd 36-byte display matrix -> vertical rotation",
            )
        ]

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="video_orient",
                title="Video Orientation",
                title_zh="视频记录方向",
                options=(
                    "Off (Landscape)",
                    "Auto (Gravity)",
                    "Vertical 90 CW",
                    "Vertical 270 CCW",
                    "Inverted 180",
                ),
                options_zh=(
                    "关闭 (默认横屏)",
                    "自动 (跟随重力)",
                    "竖拍 90° (手柄向下)",
                    "竖拍 270° (手柄向上)",
                    "旋转 180°",
                ),
                short_options=("Off", "Auto", "90°", "270°", "180°"),
                short_options_zh=("关", "自动", "90°", "270°", "180°"),
                get_fn="z502_video_orient_menu_get",
                pick_fn="z502_video_orient_menu_pick",
                after_stock_row=8,  # directly beneath Frame size/frame rate in Video Menu (0x105)
                kind="choice",
                category="video",
                target="video",
            )
        ]
