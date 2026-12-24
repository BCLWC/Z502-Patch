"""Still-Photo Custom True Image Area (XPan 65:24 / 2.39:1 / 4:5) for Nikon Z50II C1.03."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class PhotoCropFeature(Feature):
    name = "photo_crop"
    domain = "photo"
    description = (
        "Still-photo custom true image area (XPan 65:24 5568x2048, Cinema 2.39:1 5568x2336, "
        "4:5 Portrait 2976x3712) via ISP crop builder 0x410360B4 + Photo Menu (0x01A)"
    )
    requires = ("gate",)
    c_sources = (_DIR / "photo_crop.c",)
    ram_bytes = 0  # pure RO; persisted in Word3 bits 11..12

    def hooks(self) -> list[HookSpec]:
        return [
            HookSpec(
                target_va=site,
                orig_callee=callee,
                fn="z502_photo_crop_build_wrap",
                kind="direct_bl",
                purpose=f"still ISP crop builder caller {idx} -> XPan / 2.39:1 / 4:5",
            )
            for idx, (site, callee) in enumerate(FW_HOOKS.PHOTO_CROP_SITES)
        ]

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="photo_crop",
                title="Photo Image Area+",
                title_zh="拍照画幅扩展",
                options=(
                    "Off (Stock)",
                    "XPan 65:24 (16:9)",
                    "2.39:1 Cinema (16:9)",
                    "4:5 Portrait (1:1)",
                ),
                options_zh=(
                    "关闭 (默认)",
                    "XPan 65:24 (16:9)",
                    "2.39:1 电影 (16:9)",
                    "4:5 竖幅 (1:1)",
                ),
                short_options=("Off", "XPan", "2.39", "4:5"),
                short_options_zh=("关", "XPan", "2.39", "4:5"),
                get_fn="z502_photo_crop_menu_get",
                pick_fn="z502_photo_crop_menu_pick",
                after_stock_row=5,  # under Pre-Release RAW/Burst in Photo Shooting Menu (0x01A)
                kind="choice",
                category="photo",
                target="photo",
            )
        ]
