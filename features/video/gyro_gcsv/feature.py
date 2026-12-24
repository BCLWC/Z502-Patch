"""Hidden ICM-42605 200 Hz Gyroscope + Auto Zero-Drift + Gyroflow .MOV/.gcsv Exporter."""
from __future__ import annotations

from pathlib import Path

from firmware.z50ii_c103.symbols import FW_HOOKS
from z502patch.builder import Feature
from z502patch.hooks import HookSpec
from z502patch.menu_gen import MenuItemSpec

_DIR = Path(__file__).resolve().parent


class GyroGcsvFeature(Feature):
    name = "gyro_gcsv"
    domain = "video"
    description = (
        "Wake hidden onboard InvenSense ICM-42605 200 Hz gyroscope FIFO during video recording, "
        "auto-calibrate zero-drift bias, and non-destructively embed Gyroflow Protobuf tracks "
        "into .MOV/.MP4 clips and/or export .gcsv sidecar files"
    )
    requires = ("gate",)
    c_sources = (_DIR / "gyro_gcsv.c", _DIR / "gyro_embed.c")
    tick_fn = "z502_gyro_gcsv_tick"
    ram_bytes = 0  # anchor uses TEXT_INIT slot 0x128; ring/DMA bufs lazily allocated on heap

    def hooks(self) -> list[HookSpec]:
        imu_site, imu_callee = FW_HOOKS.GYRO_IMU_POLL_SITE
        open_site, open_callee = FW_HOOKS.GYRO_FILE_OPEN_SITE
        creat_site, creat_callee = FW_HOOKS.GYRO_FILE_CREAT_SITE
        stop_site, stop_callee = FW_HOOKS.GYRO_MOVIE_STOP_SITE
        return [
            HookSpec(
                target_va=imu_site,
                orig_callee=imu_callee,
                fn="z502_gyro_imu_poll_wrap",
                kind="direct_bl",
                purpose="Live IMU task loop (0x40C8B450) -> ICM-42605 200 Hz FIFO wakeup/drain/restore",
            ),
            HookSpec(
                target_va=open_site,
                orig_callee=open_callee,
                fn="z502_gyro_file_open_wrap",
                kind="direct_bl",
                purpose="FILE_OPEN dispatch -> latch movie clip path (.MOV/.gcsv)",
            ),
            HookSpec(
                target_va=creat_site,
                orig_callee=creat_callee,
                fn="z502_gyro_file_open_wrap",
                kind="direct_bl",
                purpose="FILE_CREAT dispatch -> latch movie clip path (.MOV/.gcsv)",
            ),
            HookSpec(
                target_va=stop_site,
                orig_callee=stop_callee,
                fn="z502_gyro_movie_stop_wrap",
                kind="direct_bl",
                purpose="Track-1 tkhd writer at movie stop -> finalize bias, embed .MOV & restore IMU",
            ),
        ]

    def menu_items(self) -> list[MenuItemSpec]:
        return [
            MenuItemSpec(
                id="gyro_gcsv",
                title="Gyroflow Data",
                title_zh="Gyroflow 数据",
                options=(
                    "Off",
                    "Embed (.MOV)",
                    "Sidecar (.gcsv)",
                    "Both (.MOV+.gcsv)",
                ),
                options_zh=(
                    "关闭",
                    "内嵌视频 (.MOV)",
                    "独立文件 (.gcsv)",
                    "双份记录",
                ),
                short_options=("Off", "MOV", "gcsv", "Both"),
                short_options_zh=("关", "内嵌", "文件", "双份"),
                get_fn="z502_gyro_gcsv_menu_get",
                pick_fn="z502_gyro_gcsv_menu_pick",
                after_stock_row=8,  # Video Recording Menu (0x105) beneath Video Orientation
                kind="choice",
                category="video",
                target="video",
            )
        ]
