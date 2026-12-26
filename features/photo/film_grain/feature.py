"""Nikon Zf Silver-Halide Still-JPEG Film Grain feature with native Photo Menu controls."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class FilmGrainFeature(Feature):
    name = "film_grain"
    domain = "photo"
    description = (
        "Nikon Zf clean-room silver-halide still-JPEG film grain (6 intensities x 3 grain sizes, "
        "seamless 512x256 twisted-torus luma-only kernel, Zf [32,223] tone knees, 0 B RAM when Off, "
        ".NEF RAW strictly untouched) with native bilingual Photo Shooting Menu (0x01A -> 0x0BC)"
    )
    requires = ("gate",)
    c_sources = (_DIR / "film_grain.c",)
    ram_bytes = 0  # Anchor lives in unused TEXT_INIT slot 293 (0x125); context is lazily heap-allocated

    def hooks(self) -> list[HookSpec]:
        specs: list[HookSpec] = []
        labels = (
            "Job 1 Main full-res JPEG",
            "Job 3 Secondary MPF preview",
            "Job 4 Medium JPEG",
            "Job 5 Small JPEG",
            "Job 7 Alternate/single Main JPEG",
        )
        for idx, (site, callee) in enumerate(FW_HOOKS.FILM_GRAIN_JPEG_SITES):
            specs.append(
                HookSpec(
                    target_va=site,
                    orig_callee=callee,
                    fn="z502_film_grain_jpeg_wrap",
                    kind="direct_bl",
                    purpose=f"Film grain still-JPEG wrap ({labels[idx]})",
                )
            )
        return specs

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="film_grain",
                title="Film Grain",
                title_zh="Zf 噪点质感",
                options=(
                    "Off",
                    "1 (Subtle)",
                    "2 (Light)",
                    "3 (Medium)",
                    "4 (Strong)",
                    "5 (Heavy)",
                    "6 (Max)",
                ),
                options_zh=(
                    "关闭",
                    "1级 (微弱)",
                    "2级 (轻微)",
                    "3级 (标准)",
                    "4级 (中等)",
                    "5级 (较强)",
                    "6级 (最强)",
                ),
                short_options=("Off", "1", "2", "3", "4", "5", "6"),
                short_options_zh=("关", "1级", "2级", "3级", "4级", "5级", "6级"),
                get_fn="z502_film_grain_int_menu_get",
                pick_fn="z502_film_grain_int_menu_pick",
                after_stock_row=18,  # directly beneath "Set Picture Control (HLG)" in Photo Menu (0x01A)
                kind="choice",
                category="photo",
                target="photo",
            ),
            MenuItemSpec(
                id="film_grain_size",
                title="Grain Size",
                title_zh="Zf 噪点尺寸",
                options=("Small", "Medium", "Large"),
                options_zh=("小 (细)", "中 (标准)", "大 (粗)"),
                short_options=("Small", "Med", "Large"),
                short_options_zh=("小", "中", "大"),
                get_fn="z502_film_grain_size_menu_get",
                pick_fn="z502_film_grain_size_menu_pick",
                after_stock_row=18,  # directly beneath "Film Grain"
                kind="choice",
                category="photo",
                target="photo",
            ),
        ]
