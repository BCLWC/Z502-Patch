"""EXPEED 7 AI subject-detection model hot-switch (SD-card weights, native Photo menu)."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_DATA
from z502patch.builder import Feature
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class AiModelsFeature(Feature):
    name = "ai_models"
    domain = "af"
    description = (
        "Live hot-switch of EXPEED 7 IPU subject-detection models from user-supplied "
        "A:\\AI_MODELS\\*.BIN files: Bird models are discovered on the SD card from an "
        "8-model registry (V4, V5.1, V3 CAL, V2, V3, V5-384, RADAR1, TRUNK1); Animal, "
        "Airplane, People and Vehicle stay fixed-slot; CRC32 whitelist, MTX_IPUSVC locking "
        "and instant ROM rollback; no weights bundled"
    )
    requires = ("gate",)
    c_sources = (_DIR / "ai_models.c",)
    tick_fn = "z502_ai_models_tick"
    ram_bytes = FW_DATA.AI_MODELS_STATE_SIZE  # u32 sync word in last 4 B of slot 0xC3

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="ai_bird",
                title="Bird detection",
                title_zh="鸟类侦测",
                options=("Normal", "V4", "V5.1", "V3 CAL", "V2", "V3", "V5-384", "RADAR1", "TRUNK1"),
                options_zh=("标准", "V4", "V5.1", "V3 CAL", "V2", "V3", "V5-384", "RADAR1", "TRUNK1"),
                short_options=("Normal", "V4", "V5.1", "V3C", "V2", "V3", "V5-384", "RADAR1", "TRUNK1"),
                short_options_zh=("标准", "V4", "V5.1", "V3C", "V2", "V3", "V5-384", "RADAR1", "TRUNK1"),
                get_fn="z502_ai_bird_menu_get",
                pick_fn="z502_ai_bird_menu_pick",
                on_open_fn="z502_ai_bird_menu_open",
                get_option_count_fn="z502_ai_bird_menu_count",
                get_option_label_fn="z502_ai_bird_menu_option_label",
                get_short_label_fn="z502_ai_bird_menu_short",
                after_stock_row=37,  # directly beneath "AF/MF subject detection options"
                kind="choice",
                category="photo",
                target="photo",
            ),
            MenuItemSpec(
                id="ai_other",
                title="Other subject detection",
                title_zh="其他拍摄对象侦测",
                options=("Normal", "All", "Animal", "Airplanes", "People+Vehicle"),
                options_zh=("标准", "全部", "动物", "飞机", "人物+交通工具"),
                short_options=("Normal", "All", "Animal", "Plane", "Ppl+Veh"),
                short_options_zh=("标准", "全部", "动物", "飞机", "人+CAR"),
                get_fn="z502_ai_other_menu_get",
                pick_fn="z502_ai_other_menu_pick",
                on_open_fn="z502_ai_other_menu_open",
                get_option_count_fn="z502_ai_other_menu_count",
                get_option_label_fn="z502_ai_other_menu_option_label",
                get_short_label_fn="z502_ai_other_menu_short",
                after_stock_row=37,
                kind="choice",
                category="photo",
                target="photo",
            ),
        ]
