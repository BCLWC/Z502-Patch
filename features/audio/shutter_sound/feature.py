"""Custom electronic shutter sound feature (Pro Menu: 14 named SD WAVs + Volume 1-3 + Live Preview)."""
from __future__ import annotations

from z502patch.builder import ROOT, Feature
from z502patch.menu_gen import MenuItemSpec


class ShutterSoundFeature(Feature):
    name = "shutter_sound"
    domain = "audio"
    description = (
        "Custom electronic shutter sound: 3 built-in PCM presets + up to 14 named SD WAVs "
        "(A:\\CUSTOM_SOUND\\ or A:\\) + electronic shutter volume 1-3 + live preview + 0x0F0B persist"
    )
    c_sources = (
        ROOT / "features" / "audio" / "shutter_sound" / "shutter_sound.c",
    )
    ram_bytes = 40  # fixed 40B anchor in TEXT_INIT spare slot 0xC1 (+ one-time ~206 KiB heap block)
    requires = ("gate",)
    conflicts = ("loader", "persist_probe", "official_map_probe")
    tick_fn = "z502_shutter_sound_tick"

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="shutter_sound",
                title="Electronic shutter sound",
                title_zh="电子快门声音",
                options=(
                    "Normal",
                    "Z8 shutter A",
                    "Leica",
                    "Card sound 1",
                    "Card sound 2",
                    "Card sound 3",
                    "Card sound 4",
                    "Card sound 5",
                ),
                options_zh=(
                    "标准",
                    "Z8 快门 A",
                    "Leica",
                    "存储卡声音 1",
                    "存储卡声音 2",
                    "存储卡声音 3",
                    "存储卡声音 4",
                    "存储卡声音 5",
                ),
                short_options=(
                    "Normal",
                    "Z8 A",
                    "Leica",
                    "Card 1",
                    "Card 2",
                    "Card 3",
                    "Card 4",
                    "Card 5",
                ),
                short_options_zh=(
                    "标准",
                    "Z8 A",
                    "Leica",
                    "卡 1",
                    "卡 2",
                    "卡 3",
                    "卡 4",
                    "卡 5",
                ),
                get_fn="z502_shutter_sound_menu_get",
                pick_fn="z502_shutter_sound_menu_pick",
                on_open_fn="z502_shutter_sound_menu_open",
                get_option_count_fn="z502_shutter_sound_menu_count",
                get_option_label_fn="z502_shutter_sound_menu_option_label",
                get_short_label_fn="z502_shutter_sound_menu_short",
                after_stock_row=2,
                kind="choice",
                category="setup",
                target="camera_sounds",
            ),
            MenuItemSpec(
                id="shutter_sd_more",
                title="More card sounds",
                title_zh="更多存储卡声音",
                options=(
                    "Card sound 6",
                    "Card sound 7",
                    "Card sound 8",
                    "Card sound 9",
                    "Card sound 10",
                    "Card sound 11",
                    "Card sound 12",
                    "Card sound 13",
                    "Card sound 14",
                ),
                options_zh=(
                    "存储卡声音 6",
                    "存储卡声音 7",
                    "存储卡声音 8",
                    "存储卡声音 9",
                    "存储卡声音 10",
                    "存储卡声音 11",
                    "存储卡声音 12",
                    "存储卡声音 13",
                    "存储卡声音 14",
                ),
                short_options=(
                    "More",
                    "More",
                    "More",
                    "More",
                    "More",
                    "More",
                    "More",
                    "More",
                    "More",
                ),
                short_options_zh=(
                    "更多",
                    "更多",
                    "更多",
                    "更多",
                    "更多",
                    "更多",
                    "更多",
                    "更多",
                    "更多",
                ),
                get_fn="z502_shutter_sound_sd2_get",
                pick_fn="z502_shutter_sound_sd2_pick",
                on_open_fn="z502_shutter_sound_sd2_open",
                get_option_count_fn="z502_shutter_sound_sd2_count",
                is_visible_fn="z502_shutter_sound_sd2_visible",
                get_option_label_fn="z502_shutter_sound_sd2_option_label",
                get_short_label_fn="z502_shutter_sound_sd2_short",
                after_stock_row=2,
                kind="choice",
                category="setup",
                target="camera_sounds",
            ),
            MenuItemSpec(
                id="shutter_volume",
                title="Electronic shutter volume",
                title_zh="电子快门音量",
                options=("1", "2", "3"),
                options_zh=("1", "2", "3"),
                short_options=("1", "2", "3"),
                short_options_zh=("1", "2", "3"),
                get_fn="z502_shutter_sound_vol_get",
                pick_fn="z502_shutter_sound_vol_pick",
                after_stock_row=2,
                kind="choice",
                category="setup",
                target="camera_sounds",
            ),
        ]
