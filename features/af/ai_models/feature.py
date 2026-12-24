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
        "Live hot-switch of EXPEED 7 IPU subject-detection models (Bird V2/V3/V4, Animal, "
        "Airplane, People, Vehicle) from user-supplied A:\\AI_MODELS\\*.BIN files with "
        "CRC32 whitelist, MTX_IPUSVC locking and instant ROM rollback; no weights bundled"
    )
    requires = ("gate",)
    c_sources = (_DIR / "ai_models.c",)
    tick_fn = "z502_ai_models_tick"
    ram_bytes = FW_DATA.AI_MODELS_STATE_SIZE  # u32 sync word in last 4 B of slot 0xC3

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="ai_bird",
                title="Bird AF Model",
                title_zh="鸟类检测模型",
                options=("Stock", "Optimized V4", "Optimized V3", "Optimized V2", "Optimized V3 CAL"),
                options_zh=("默认", "优化 V4", "优化 V3", "优化 V2", "优化 V3 CAL"),
                short_options=("Stock", "V4", "V3", "V2", "V3C"),
                short_options_zh=("默认", "V4", "V3", "V2", "V3C"),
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
                title="Other AF Models",
                title_zh="其他检测模型",
                options=("Stock", "All optimized", "Animal only", "Airplane only", "People + Vehicle"),
                options_zh=("默认", "全部优化", "仅动物", "仅飞机", "人物 + 交通工具"),
                short_options=("Stock", "All", "Animal", "Plane", "Ppl+Veh"),
                short_options_zh=("默认", "全部", "动物", "飞机", "人+交通"),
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
