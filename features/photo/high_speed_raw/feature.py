"""C15/C30 14-bit TicoRAW HE High-Speed RAW Capture feature with native Photo Menu toggle."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_DATA, FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class HighSpeedRawFeature(Feature):
    name = "high_speed_raw"
    domain = "photo"
    description = (
        "C15/C30 14-bit TicoRAW HE High-Speed RAW Capture (NEF + full previews + ACR tags) "
        "with native Photo Shooting Menu (0x01A -> 0x0BC) toggle"
    )
    requires = ("gate",)
    c_sources = (
        _DIR / "high_speed_raw.c",
        _DIR / "high_speed_raw_tramp.S",
    )
    tick_fn = "z502_high_speed_raw_tick"
    ram_bytes = FW_DATA.HIGH_SPEED_RAW_STATE_SIZE  # 24 B in spare slot 0xC3 (0x0A0340BFD8)

    def hooks(self) -> list[HookSpec]:
        specs: list[HookSpec] = []
        for idx, (site, callee) in enumerate(FW_HOOKS.A2_MARK_SITES):
            specs.append(
                HookSpec(
                    target_va=site,
                    orig_callee=callee,
                    fn="z502_high_speed_raw_mark_wrap",
                    kind="direct_bl",
                    purpose=f"A2 mark site {idx}: admit C15/C30 RAW frame",
                )
            )
        keep_site, keep_callee = FW_HOOKS.A2_KEEP_SITE
        specs.append(
            HookSpec(
                target_va=keep_site,
                orig_callee=keep_callee,
                fn="z502_high_speed_raw_keep_wrap",
                kind="direct_bl",
                purpose="A2 keep: stash Pool 0x3E raw frame E on caller stack",
            )
        )
        rest_site, rest_callee = FW_HOOKS.A2_RESTORE_SITE
        specs.append(
            HookSpec(
                target_va=rest_site,
                orig_callee=rest_callee,
                fn="z502_high_speed_raw_restore_wrap",
                kind="direct_bl",
                purpose="A2 restore: restore stashed E to [R+0x540] before stock timer",
            )
        )
        for idx, (site, callee) in enumerate(FW_HOOKS.A2_FILL_SITES):
            specs.append(
                HookSpec(
                    target_va=site,
                    orig_callee=callee,
                    fn="z502_high_speed_raw_fill_wrap",
                    kind="direct_bl",
                    purpose=f"A2 fill site {idx}: populate HE TicoRAW descriptor, 3 previews, ACR tags",
                )
            )
        for idx, (site, callee) in enumerate(FW_HOOKS.A2_PRE_COUNT_SITES):
            specs.append(
                HookSpec(
                    target_va=site,
                    orig_callee=callee,
                    fn="z502_high_speed_raw_pre_count_wrap",
                    kind="direct_bl",
                    purpose=f"V1.2 pre_count site {idx}: optional C15/C30 extended pre-release burst length",
                )
            )
        return specs

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="high_speed_raw",
                title="(C15/C30)RAW Saving",
                title_zh="(C15/C30)RAW存储",
                options=("Off", "On"),
                options_zh=("关闭", "开启"),
                short_options=("Off", "On"),
                short_options_zh=("关闭", "开启"),
                get_fn="z502_high_speed_raw_menu_get",
                pick_fn="z502_high_speed_raw_menu_pick",
                after_stock_row=13,  # directly beneath RAW recording in Photo Shooting Menu (0x01A)
                kind="toggle",
                category="photo",
                target="photo",
            ),
            MenuItemSpec(
                id="high_speed_raw_burst",
                title="Pre-release duration",
                title_zh="预拍摄时长扩展",
                options=(
                    "0.3/0.5/1.0 s",
                    "C15 2 s / C30 1.5 s",
                    "C15 3 s / C30 2 s",
                ),
                options_zh=(
                    "0.3/0.5/1.0秒",
                    "C15 2秒 / C30 1.5秒",
                    "C15 3秒 / C30 2秒",
                ),
                short_options=("Normal", "2 s", "3 s"),
                short_options_zh=("标准", "2秒", "3秒"),
                get_fn="z502_high_speed_raw_burst_menu_get",
                pick_fn="z502_high_speed_raw_burst_menu_pick",
                after_stock_row=13,  # directly beneath Pre-Release RAW
                kind="choice",
                category="photo",
                target="photo",
            ),
        ]
