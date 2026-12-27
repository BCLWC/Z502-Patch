"""Force-electronic-shutter toggle for Z50II C1.03."""
from __future__ import annotations

from pathlib import Path

from z502patch.builder import Feature
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class ForceEsFeature(Feature):
    name = "force_es"
    domain = "photo"
    description = (
        "Force electronic shutter: write stock d6 electronic mode "
        "0x0600058B=2 / 0x06001526=0 while enabled; default OFF; Word4 persist"
    )
    requires = ("gate",)
    c_sources = (_DIR / "force_es.c",)
    tick_fn = "z502_force_es_tick"
    ram_bytes = 0

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="force_es",
                title="Force electronic shutter",
                title_zh="强制电子快门",
                options=("Off", "On"),
                options_zh=("关闭", "开启"),
                short_options=("Off", "On"),
                short_options_zh=("关闭", "开启"),
                get_fn="z502_force_es_menu_get",
                pick_fn="z502_force_es_menu_pick",
                after_stock_row=2,
                kind="choice",
                category="setup",
                target="camera_sounds",
            )
        ]
