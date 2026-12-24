"""Multi-Face Priority AF & VIP Face Registration Engine for Nikon Z50II C1.03."""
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
        "Multi-face priority AF & on-camera VIP face registration engine: SubjectSelectService "
        "primary override (0x410C0B94) + manual L/R yield (0x410C0AA8) + live 176x118 YUV444 "
        "frame tap (0x40FB8E20) + clean-room pure-integer INT8 LAND5 + FACEA1A Re-ID & 8-VIP gallery"
    )
    requires = ("gate",)
    c_sources = (_DIR / "face_reid.c", _DIR / "face_priority.c")
    tick_fn = "z502_face_prio_tick"
    ram_bytes = 0  # anchor uses TEXT_INIT slot 0x129; Re-ID workspace lazily allocated only on VIP/Enroll

    def hooks(self) -> list[HookSpec]:
        cv_site, cv_callee = FW_HOOKS.FACE_CV_FRAME_SITE
        ss_site, ss_callee = FW_HOOKS.FACE_SS_SELECT_SITE
        man_site, man_callee = FW_HOOKS.FACE_SS_MANUAL_SITE
        sh_site, sh_callee = FW_HOOKS.FACE_SHUTTER_ENROLL_SITE
        return [
            HookSpec(
                target_va=cv_site,
                orig_callee=cv_callee,
                fn="z502_face_cv_frame_wrap",
                kind="direct_bl",
                purpose="Live CV 176x118 planar YUV444 frame tap (0x40FB8E20 -> 0x40FB8CE0) for async VIP Re-ID",
            ),
            HookSpec(
                target_va=ss_site,
                orig_callee=ss_callee,
                fn="z502_face_ss_select_wrap",
                kind="direct_bl",
                purpose="SubjectSelectService auto primary face & VIP lock override (0x410C0B94 -> 0x410C7CC0)",
            ),
            HookSpec(
                target_va=man_site,
                orig_callee=man_callee,
                fn="z502_face_ss_manual_wrap",
                kind="direct_bl",
                purpose="SubjectSelectService manual L/R arrow switch tracker (0x410C0AA8 -> 0x410CFED4)",
            ),
            HookSpec(
                target_va=sh_site,
                orig_callee=sh_callee,
                fn="z502_face_shutter_enroll_wrap",
                kind="direct_bl",
                purpose="Still-photo shutter trigger (0x40E7CAC4 -> 0x40881834) for shoot-to-enroll VIP",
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
                    "VIP Face",
                ),
                options_zh=(
                    "关闭",
                    "最左人脸",
                    "最右人脸",
                    "最大人脸",
                    "注册人脸优先",
                ),
                short_options=("Off", "Left", "Right", "Max", "VIP"),
                short_options_zh=("关", "左", "右", "大", "注册"),
                get_fn="z502_face_prio_menu_get",
                pick_fn="z502_face_prio_menu_pick",
                after_stock_row=22,  # Photo Shooting Menu (0x01A) below Other AF Models
                kind="choice",
                category="af",
                target="photo",
            ),
            MenuItemSpec(
                id="face_enroll",
                title="VIP Face Enroll",
                title_zh="注册人脸",
                options=(
                    "Idle",
                    "Enroll VIP 1",
                    "Enroll VIP 2",
                    "Enroll VIP 3",
                    "Enroll VIP 4",
                    "Clear All VIP",
                ),
                options_zh=(
                    "待机",
                    "录入 1号",
                    "录入 2号",
                    "录入 3号",
                    "录入 4号",
                    "清空全部",
                ),
                short_options=("Idle", "VIP1", "VIP2", "VIP3", "VIP4", "Clear"),
                short_options_zh=("待机", "1号", "2号", "3号", "4号", "清空"),
                get_fn="z502_face_enroll_menu_get",
                pick_fn="z502_face_enroll_menu_pick",
                after_stock_row=22,  # directly beneath Face Priority
                kind="choice",
                category="af",
                target="photo",
            ),
        ]
