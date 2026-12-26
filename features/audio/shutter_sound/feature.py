"""User-supplied custom electronic shutter sound (up to 8 named SD WAVs + Volume 1-5 + Live Preview)."""
from __future__ import annotations

from z502patch.builder import ROOT, Feature
from z502patch.menu_gen import MenuItemSpec


class ShutterSoundFeature(Feature):
    name = "shutter_sound"
    domain = "audio"
    description = (
        "Custom electronic shutter sound: Stock (Nikon) + up to 8 user-supplied named SD WAVs "
        "(A:\\CUSTOM_SOUND\\ or A:\\) + independent Volume 1-5 + live preview + 0x0F0B persist"
    )
    c_sources = (
        ROOT / "features" / "audio" / "shutter_sound" / "shutter_sound.c",
    )
    ram_bytes = 40  # fixed 40B anchor in TEXT_INIT spare slot 0xC1 (+ lazy ~205 KiB heap block on SD use)
    requires = ("gate",)
    conflicts = ("loader", "persist_probe", "official_map_probe")
    tick_fn = "z502_shutter_sound_tick"

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="shutter_sound",
                title="Shutter Sound",
                title_zh="自定义快门声",
                options=(
                    "Stock (Nikon)",
                    "SD WAV 1",
                    "SD WAV 2",
                    "SD WAV 3",
                    "SD WAV 4",
                    "SD WAV 5",
                    "SD WAV 6",
                    "SD WAV 7",
                    "SD WAV 8",
                ),
                options_zh=(
                    "默认 (Nikon)",
                    "SD WAV 1",
                    "SD WAV 2",
                    "SD WAV 3",
                    "SD WAV 4",
                    "SD WAV 5",
                    "SD WAV 6",
                    "SD WAV 7",
                    "SD WAV 8",
                ),
                short_options=(
                    "Stock",
                    "SD 1",
                    "SD 2",
                    "SD 3",
                    "SD 4",
                    "SD 5",
                    "SD 6",
                    "SD 7",
                    "SD 8",
                ),
                short_options_zh=(
                    "默认",
                    "SD 1",
                    "SD 2",
                    "SD 3",
                    "SD 4",
                    "SD 5",
                    "SD 6",
                    "SD 7",
                    "SD 8",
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
                id="shutter_volume",
                title="Shutter Volume",
                title_zh="快门声量",
                options=("Level 1", "Level 2", "Level 3", "Level 4", "Level 5 (Max)"),
                options_zh=("1 级", "2 级", "3 级", "4 级", "5 级 (最大)"),
                short_options=("1", "2", "3", "4", "5"),
                short_options_zh=("1级", "2级", "3级", "4级", "5级"),
                get_fn="z502_shutter_sound_vol_get",
                pick_fn="z502_shutter_sound_vol_pick",
                after_stock_row=2,
                kind="choice",
                category="setup",
                target="camera_sounds",
            ),
        ]
