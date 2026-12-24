"""Custom Video Encoder Bitrate Control (H.265 / H.264 Wave5 VPU) for Nikon Z50II C1.03."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class VideoBitrateFeature(Feature):
    name = "video_bitrate"
    domain = "video"
    description = (
        "Custom H.265 / H.264 video encoder bitrate scaling (0.5x / 0.75x / 1.0x / 1.25x / "
        "1.5x / 2.0x, safely clamped <= 600 Mbps with fail-safe rollback) in Video Menu (0x105)"
    )
    requires = ("gate",)
    c_sources = (_DIR / "video_bitrate.c",)
    ram_bytes = 0  # stateless; persisted in Word3 (0x0F2C) bits 0..2

    def hooks(self) -> list[HookSpec]:
        site, callee = FW_HOOKS.VIDEO_BITRATE_SITE
        return [
            HookSpec(
                target_va=site,
                orig_callee=callee,
                fn="z502_video_bitrate_check_param",
                kind="direct_bl",
                purpose="Wave5 VPU_EncOpen -> CheckEncOpenParam(pop): scale EncOpenParam+0x90 target bitrate",
            )
        ]

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="video_bitrate",
                title="Video Bitrate",
                title_zh="视频码率",
                options=(
                    "Stock (1.0x)",
                    "Low (0.5x)",
                    "Light (0.75x)",
                    "High (1.25x)",
                    "Ultra (1.5x)",
                    "Max (2.0x)",
                ),
                options_zh=(
                    "默认 (1.0x)",
                    "低码率 (0.5x)",
                    "轻量 (0.75x)",
                    "高画质 (1.25x)",
                    "超高 (1.5x)",
                    "最高 (2.0x)",
                ),
                short_options=("1.0x", "0.5x", "0.75x", "1.25x", "1.5x", "2.0x"),
                short_options_zh=("默认", "0.5x", "0.75x", "1.25x", "1.5x", "2.0x"),
                get_fn="z502_video_bitrate_menu_get",
                pick_fn="z502_video_bitrate_menu_pick",
                after_stock_row=8,  # Video Recording Menu (0x105) right beneath Gyroflow Data
                kind="choice",
                category="video",
                target="video",
            )
        ]
