"""Smooth Battery Percentage & five-bar HUD feature (v18 port) for Nikon Z50II C1.03."""
from __future__ import annotations

import struct
from pathlib import Path

from firmware.z50ii_c103.symbols import FW_DATA, FW_HOOKS
from z502patch.builder import Feature, PatchBuilder
from z502patch.errors import BuildError
from z502patch.hooks import HookSpec
from z502patch.image import Image
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent

NOP_WORD = 0xD503201F

# Verified 24 (parent_kind13_va, child_kind4_va) battery HUD widget pairs across
# all active photo/video LCD & EVF display profiles (hardware-verified v18).
BATT_PROFILE_PAIRS: tuple[tuple[int, int], ...] = (
    (0x438F2CDC, 0x438F2D64),
    (0x438F2E30, 0x438F2EB8),
    (0x438F2F84, 0x438F300C),
    (0x438F30D8, 0x438F3160),
    (0x438F9ED0, 0x438F9F58),
    (0x4391097C, 0x43910A04),
    (0x43910AD0, 0x43910B58),
    (0x43910C24, 0x43910CAC),
    (0x43910D78, 0x43910E00),
    (0x43917AE8, 0x43917B70),
    (0x4391BC6C, 0x4391BCF4),
    (0x4391BDC0, 0x4391BE48),
    (0x4391BF14, 0x4391BF9C),
    (0x43924C90, 0x43924D18),
    (0x43924DE4, 0x43924E6C),
    (0x43924F38, 0x43924FC0),
    (0x4392A0C4, 0x4392A108),
    (0x4392A14C, 0x4392A190),
    (0x4392A1D4, 0x4392A218),
    (0x43948064, 0x439480EC),
    (0x4394AE40, 0x4394AEC8),
    (0x4394DC1C, 0x4394DCA4),
    (0x4394FF9C, 0x43950024),
    (0x439506C8, 0x4395070C),
)


def _expand_rect(rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if rect == (0, 0, 0, 0):
        return rect
    x0, y0, x1, y1 = rect
    return (x0 - 4, y0 - 4, x1, y1 + 4)


class BatteryPctFeature(Feature):
    name = "battery_pct"
    domain = "display"
    description = (
        "All-profile smooth Battery Percentage / five-bar OSD HUD (photo & video LCD/EVF) "
        "using collision-free TEXT_INIT slots 298/299 + Setup Menu (0x297) selector"
    )
    requires = ("gate",)
    c_sources = (_DIR / "battery_pct.c",)
    ram_bytes = 32  # stored in TEXT_INIT slot 0x12A (298), outside 0xC0..0xC3

    def hooks(self) -> list[HookSpec]:
        return [
            HookSpec(
                target_va=site,
                orig_callee=callee,
                fn="z502_battery_pct_draw",
                kind="direct_bl",
                purpose=f"view {0x15 + idx:#x} battery icon draw -> Charge%/five-bar HUD",
            )
            for idx, (site, callee) in enumerate(FW_HOOKS.BATT_HUD_BL_SITES)
        ]

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="battery_pct",
                title="Battery info display",
                title_zh="电池信息显示",
                options=("Charge(%)", "Bars"),
                options_zh=("电量(%)", "图形"),
                short_options=("%", "Bars"),
                short_options_zh=("电量%", "图形"),
                get_fn="z502_battery_pct_menu_get",
                pick_fn="z502_battery_pct_menu_pick",
                after_stock_row=40,  # directly beneath Battery info in Setup Menu (0x297)
                kind="toggle",
                category="setup",
                target="setup",
            )
        ]

    def apply_patches(
        self,
        pbuild: PatchBuilder,
        image: Image,
        allowed: list[tuple[int, int]],
        data_patches: list[dict],
    ) -> None:
        # 1. Convert 24 battery widget descriptor pairs from icon (13/4) to text (6/2)
        for parent_va, child_va in BATT_PROFILE_PAIRS:
            orig_pb = image.read(parent_va, 68)
            orig_cb = image.read(child_va, 68)
            if struct.unpack_from("<I", orig_pb, 4)[0] != 13:
                raise BuildError(f"battery_pct: unexpected parent kind at {parent_va:#x}")
            if struct.unpack_from("<I", orig_cb, 4)[0] != 4:
                raise BuildError(f"battery_pct: unexpected child kind at {child_va:#x}")
            pb = bytearray(orig_pb)
            cb = bytearray(orig_cb)
            r0 = _expand_rect(struct.unpack_from("<4H", pb, 0x18))
            r1 = _expand_rect(struct.unpack_from("<4H", pb, 0x20))
            struct.pack_into("<I", pb, 4, 6)
            struct.pack_into("<I", pb, 8, 0)
            struct.pack_into("<I", pb, 12, 0)
            struct.pack_into("<4H", pb, 0x18, *r0)
            struct.pack_into("<4H", pb, 0x20, *r1)
            struct.pack_into("<H", pb, 0x30, 6)
            struct.pack_into("<H", pb, 0x34, 6)
            struct.pack_into("<I", pb, 0x40, 0)
            struct.pack_into("<I", cb, 4, 2)
            struct.pack_into("<4H", cb, 0x18, *r0)
            struct.pack_into("<4H", cb, 0x20, *r1)
            struct.pack_into("<H", cb, 0x3E, 0)
            image.put(parent_va, bytes(pb), f"battery_pct: parent widget {parent_va:#x} -> text", expected=orig_pb)
            image.put(child_va, bytes(cb), f"battery_pct: child widget {child_va:#x} -> text", expected=orig_cb)
            allowed.append((parent_va, 68))
            allowed.append((child_va, 68))

        # 2. Bind view 0x15..0x18 item[2]+0x1C text slot IDs -> 0x12B (slot 299, collision-free)
        for slot_va in FW_DATA.BATT_SLOT_ADDRS:
            data_patches.append(
                pbuild.put_u32(
                    slot_va,
                    FW_DATA.BATT_HUD_TEXT_SLOT,
                    f"battery_pct: HUD item[2] text slot -> {FW_DATA.BATT_HUD_TEXT_SLOT:#x} (299)",
                    expected=0,
                )
            )
            allowed.append((slot_va, 4))

        # 3. NOP secondary battery icon draw calls on views 0x15..0x18
        for site_va, expected_word in FW_HOOKS.BATT_HUD_NOP_SITES:
            data_patches.append(
                pbuild.put_u32(
                    site_va,
                    NOP_WORD,
                    f"battery_pct: NOP secondary icon draw at {site_va:#x}",
                    expected=expected_word,
                )
            )
            allowed.append((site_va, 4))

        # 4. EVF composite-container list shift (0xA02834440 len 8 -> 0xA02834444 len 4)
        for va, expected_word, new_word in FW_HOOKS.BATT_EVF_WORD_PATCHES:
            data_patches.append(
                pbuild.put_u32(
                    va,
                    new_word,
                    f"battery_pct: EVF composite list fix at {va:#x}",
                    expected=expected_word,
                )
            )
            allowed.append((va, 4))
