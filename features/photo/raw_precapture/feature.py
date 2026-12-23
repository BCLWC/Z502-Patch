"""C15/C30 14-bit TicoRAW HE Pre-Release Capture feature with native Photo Menu toggle."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_DATA, FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class RawPrecaptureFeature(Feature):
    name = "raw_precapture"
    domain = "photo"
    description = (
        "C15/C30 14-bit TicoRAW HE Pre-Release Capture (NEF + full previews + ACR tags) "
        "with native Photo Shooting Menu (0x01A -> 0x0BC) toggle"
    )
    requires = ("gate",)
    c_sources = (
        _DIR / "raw_precapture.c",
        _DIR / "raw_precapture_tramp.S",
    )
    tick_fn = "z502_raw_precap_tick"
    ram_bytes = FW_DATA.RAW_PRECAP_STATE_SIZE  # 24 B in spare slot 0xC3 (0x0A0340BFD8)

    def hooks(self) -> list[HookSpec]:
        specs: list[HookSpec] = []
        for idx, (site, callee) in enumerate(FW_HOOKS.A2_MARK_SITES):
            specs.append(
                HookSpec(
                    target_va=site,
                    orig_callee=callee,
                    fn="z502_raw_precap_mark_wrap",
                    kind="direct_bl",
                    purpose=f"A2 mark site {idx}: admit C15/C30 RAW frame",
                )
            )
        keep_site, keep_callee = FW_HOOKS.A2_KEEP_SITE
        specs.append(
            HookSpec(
                target_va=keep_site,
                orig_callee=keep_callee,
                fn="z502_raw_precap_keep_wrap",
                kind="direct_bl",
                purpose="A2 keep: stash Pool 0x3E raw frame E on caller stack",
            )
        )
        rest_site, rest_callee = FW_HOOKS.A2_RESTORE_SITE
        specs.append(
            HookSpec(
                target_va=rest_site,
                orig_callee=rest_callee,
                fn="z502_raw_precap_restore_wrap",
                kind="direct_bl",
                purpose="A2 restore: restore stashed E to [R+0x540] before stock timer",
            )
        )
        for idx, (site, callee) in enumerate(FW_HOOKS.A2_FILL_SITES):
            specs.append(
                HookSpec(
                    target_va=site,
                    orig_callee=callee,
                    fn="z502_raw_precap_fill_wrap",
                    kind="direct_bl",
                    purpose=f"A2 fill site {idx}: populate HE TicoRAW descriptor, 3 previews, ACR tags",
                )
            )
        for idx, (site, callee) in enumerate(FW_HOOKS.A2_PRE_COUNT_SITES):
            specs.append(
                HookSpec(
                    target_va=site,
                    orig_callee=callee,
                    fn="z502_raw_precap_pre_count_wrap",
                    kind="direct_bl",
                    purpose=f"V1.2 pre_count site {idx}: optional C15/C30 extended pre-release burst length",
                )
            )
        return specs

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="raw_precapture",
                title="Pre-Release RAW",
                title_zh="预拍摄 RAW",
                options=("OFF (Stock JPEG)", "ON (C15/C30 NEF)"),
                options_zh=("关闭 (原厂 JPEG)", "开启 (C15/C30 NEF)"),
                short_options=("OFF", "RAW"),
                short_options_zh=("关", "RAW"),
                get_fn="z502_raw_precap_menu_get",
                pick_fn="z502_raw_precap_menu_pick",
                after_stock_row=13,  # directly beneath RAW recording in Photo Shooting Menu (0x01A)
                kind="toggle",
                category="photo",
                target="photo",
            ),
            MenuItemSpec(
                id="raw_precap_burst",
                title="Pre-Release Burst",
                title_zh="预拍时长扩展",
                options=(
                    "Stock (0.3/0.5/1s)",
                    "2x (C15 2s / C30 1.5s)",
                    "Max (C15 3s / C30 2s)",
                ),
                options_zh=(
                    "原厂 (0.3/0.5/1s)",
                    "2倍 (C15 2s / C30 1.5s)",
                    "最大 (C15 3s / C30 2s)",
                ),
                short_options=("Stock", "2x", "Max"),
                short_options_zh=("原厂", "2倍", "最大"),
                get_fn="z502_raw_precap_burst_menu_get",
                pick_fn="z502_raw_precap_burst_menu_pick",
                after_stock_row=13,  # directly beneath Pre-Release RAW
                kind="choice",
                category="photo",
                target="photo",
            ),
        ]
