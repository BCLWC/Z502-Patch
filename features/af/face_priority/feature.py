"""Multi-Face Priority AF Engine (Hook A1) & Live CV Frame Probe for Nikon Z50II C1.03."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class FacePriorityFeature(Feature):
    name = "face_priority"
    domain = "af"
    description = (
        "Multi-face priority AF selection (Hook A1 at 0x40FB8EB8 -> 0x40FC666C: Leftmost / "
        "Rightmost / Largest face with manual L/R override guard) + one-shot live CV 3-plane "
        "frame snapshot probe (0x40FB8E20 -> 0x40FB8CE0) for VIP face registration Phase 2"
    )
    requires = ("gate",)
    c_sources = (_DIR / "face_priority.c",)
    tick_fn = "z502_face_prio_tick"
    ram_bytes = 0  # anchor uses TEXT_INIT slot 0x129; probe buffer lazily allocated only on arm

    def hooks(self) -> list[HookSpec]:
        cv_site, cv_callee = FW_HOOKS.FACE_CV_FRAME_SITE
        a1_site, a1_callee = FW_HOOKS.FACE_COMMIT_SEL_SITE
        return [
            HookSpec(
                target_va=cv_site,
                orig_callee=cv_callee,
                fn="z502_face_cv_frame_wrap",
                kind="direct_bl",
                purpose="Live CV 3-plane input frame tap (0x40FB8E20 -> 0x40FB8CE0) for one-shot probe",
            ),
            HookSpec(
                target_va=a1_site,
                orig_callee=a1_callee,
                fn="z502_face_commit_sel_wrap",
                kind="direct_bl",
                purpose="Hook A1 (0x40FB8EB8 -> 0x40FC666C): multi-face SelectionList rank promotion",
            ),
        ]

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="face_priority",
                title="Face Priority",
                title_zh="人脸优先",
                options=(
                    "Off",
                    "Leftmost Face",
                    "Rightmost Face",
                    "Largest Face",
                ),
                options_zh=(
                    "关闭",
                    "最左人脸",
                    "最右人脸",
                    "最大人脸",
                ),
                short_options=("Off", "Left", "Right", "Max"),
                short_options_zh=("关", "左", "右", "大"),
                get_fn="z502_face_prio_menu_get",
                pick_fn="z502_face_prio_menu_pick",
                after_stock_row=22,  # Photo Shooting Menu (0x01A) below Other AF Models
                kind="choice",
                category="af",
                target="photo",
            ),
            MenuItemSpec(
                id="face_probe",
                title="Face Frame Probe",
                title_zh="导出测试图",
                options=("Idle", "Capture Once"),
                options_zh=("待机", "记录一次"),
                short_options=("Idle", "Arm"),
                short_options_zh=("待机", "开启"),
                get_fn="z502_face_probe_menu_get",
                pick_fn="z502_face_probe_menu_pick",
                after_stock_row=22,  # directly beneath Face Priority
                kind="toggle",
                category="af",
                target="photo",
            ),
        ]
