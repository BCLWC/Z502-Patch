"""Live Lens Focal Length & Focus Distance HUD feature for Nikon Z50II C1.03."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class LensHudFeature(Feature):
    name = "lens_hud"
    domain = "display"
    description = (
        "Live View lens focal length (mm) & focus distance (m / INF) HUD "
        "in Setup Menu (0x297 -> 0x2D5), persisted in Word3 (0x0F2C)"
    )
    requires = ("gate",)
    c_sources = (_DIR / "lens_hud.c",)
    ram_bytes = 0  # pure RO; persisted in Word3 bits 9..10

    def hooks(self) -> list[HookSpec]:
        site, callee = FW_HOOKS.LENS_FOCAL_HUD_SITE
        return [
            HookSpec(
                target_va=site,
                orig_callee=callee,
                fn="z502_lens_hud_draw_hook",
                kind="direct_bl",
                purpose="view 0x3B focal-length HUD -> focal/distance custom format",
            )
        ]

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="lens_hud",
                title="Lens Info HUD",
                title_zh="镜头信息显示",
                options=(
                    "Off",
                    "Focal Length (mm)",
                    "Focus Distance (m)",
                    "Focal + Distance",
                ),
                options_zh=(
                    "关闭",
                    "焦距 (mm)",
                    "对焦距离 (m)",
                    "焦距 + 距离",
                ),
                short_options=("Off", "mm", "m", "mm+m"),
                short_options_zh=("关", "焦距", "距离", "全部"),
                get_fn="z502_lens_hud_menu_get",
                pick_fn="z502_lens_hud_menu_pick",
                after_stock_row=40,  # right under Battery HUD in Setup Menu (0x297)
                kind="choice",
                category="setup",
                target="setup",
            )
        ]
