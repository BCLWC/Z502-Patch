"""Feature registry, canonical FEATURE_ORDER, presets, and conflict-checked dependency resolver.

Modeled after z52-patch's features/__init__.py. M1 registers only `gate`;
new features are added as modules under features/<domain>/<name>/feature.py.
"""
from __future__ import annotations

from z502patch.builder import Feature

from .audio.shutter_sound.feature import ShutterSoundFeature
from .af.ai_models.feature import AiModelsFeature
from .af.face_priority.feature import FacePriorityFeature
from .core.gate.feature import GateFeature
from .core.loader.feature import LoaderFeature
from .core.official_map_probe.feature import OfficialMapProbeFeature
from .core.persist_probe.feature import PersistProbeFeature
from .display.battery_pct.feature import BatteryPctFeature
from .display.frame_guides.feature import FrameGuidesFeature
from .display.lens_hud.feature import LensHudFeature
from .photo.force_es.feature import ForceEsFeature
from .photo.photo_crop.feature import PhotoCropFeature
from .photo.high_speed_raw.feature import HighSpeedRawFeature
from .ui.fwver.feature import FwVerFeature
from .video.gyro_gcsv.feature import GyroGcsvFeature
from .video.video_bitrate.feature import VideoBitrateFeature
from .video.video_orient.feature import VideoOrientFeature

ALL_FEATURES: tuple[type[Feature], ...] = (
    GateFeature,
    FwVerFeature,
    LoaderFeature,
    ShutterSoundFeature,
    ForceEsFeature,
    HighSpeedRawFeature,
    PhotoCropFeature,
    BatteryPctFeature,
    LensHudFeature,
    FrameGuidesFeature,
    AiModelsFeature,
    FacePriorityFeature,
    VideoOrientFeature,
    GyroGcsvFeature,
    VideoBitrateFeature,
    PersistProbeFeature,
    OfficialMapProbeFeature,
)

FEATURE_ORDER: tuple[str, ...] = tuple(cls.name for cls in ALL_FEATURES)
REGISTRY: dict[str, type[Feature]] = {cls.name: cls for cls in ALL_FEATURES}

PRESETS: dict[str, tuple[str, ...]] = {
    "gate_only": ("gate",),  # minimal static gate (10 Hz periodic tick + boot clear + persist helper; no SD I/O)
    "fwver_only": ("gate", "fwver"),  # minimal UI smoke build: gate + Firmware Version (0x2EB) status line
    "shutter_sound": ("gate", "fwver", "shutter_sound"),  # static shutter sound + native Camera Sounds (0x2D3->0x2D5) menu + 0x2EB badge
    "high_speed_raw": ("gate", "fwver", "high_speed_raw"),  # static C15/C30 14-bit high-speed RAW + native Photo menu (0x01A->0x0BC) + 0x2EB badge
    "photo_crop": ("gate", "fwver", "photo_crop"),  # Still-photo custom true image area (XPan 65:24 / 2.39:1 / 4:5) + Photo menu (0x01A) + 0x2EB badge
    "battery_pct": ("gate", "fwver", "battery_pct"),  # smooth Battery %/V HUD + native Setup menu (0x297->0x2D5) + 0x2EB badge
    "lens_hud": ("gate", "fwver", "lens_hud"),  # Live View focal length (mm) & focus distance (m) HUD + Setup menu (0x297) + 0x2EB badge
    "frame_guides": ("gate", "fwver", "frame_guides"),  # Live View 9:16 / 2.39:1 / 2.35:1 / 1:1 / 4:5 guides + Video menu (0x105) + 0x2EB badge
    "ai_models": ("gate", "fwver", "ai_models"),  # SD-card EXPEED 7 AI model hot-switch + native Photo menu (0x01A) + 0x2EB badge
    "face_priority": ("gate", "fwver", "face_priority"),  # Multi-face priority AF (Hook A1) + live CV frame probe + Photo menu (0x01A) + 0x2EB badge
    "video_orient": ("gate", "fwver", "video_orient"),  # Vertical/rotated MP4/MOV tkhd display matrix + native Video menu (0x105) + 0x2EB badge
    "gyro_gcsv": ("gate", "fwver", "gyro_gcsv"),  # Hidden ICM-42605 200 Hz gyro wakeup + Gyroflow .MOV/.gcsv + Video menu (0x105) + 0x2EB badge
    "video_bitrate": ("gate", "fwver", "video_bitrate"),  # Wave5 H.265/H.264 custom bitrate scaling (0.5x..2.0x) + Video menu (0x105) + 0x2EB badge
    "combo": ("gate", "fwver", "shutter_sound", "high_speed_raw", "battery_pct", "lens_hud", "frame_guides", "ai_models", "video_orient", "gyro_gcsv", "video_bitrate"),  # unified 9-in-1 build: Photo + Video + Setup + Camera Sounds + 0x2EB badge (with Shutter Count)
    "slim": ("gate", "fwver", "shutter_sound", "force_es", "high_speed_raw", "battery_pct", "ai_models"),  # user slim build: shutter + force electronic shutter + high-speed RAW + battery HUD + AI models
    "force_es": ("gate", "fwver", "shutter_sound", "force_es"),  # diagnostic force electronic shutter + custom electronic sound
    "force_es_diag": ("gate", "fwver", "shutter_sound", "force_es", "high_speed_raw", "battery_pct", "ai_models"),  # slim + force electronic shutter diagnostic; not part of slim
    "base": ("gate", "loader"),  # stable stage 2: validation/probe only, never executes payload
    "full": ("gate", "loader"),  # placeholder until concrete features are ported
    "loader": ("gate", "loader"),  # explicit alias for the validation-only Loader
    "persist_probe": ("gate", "persist_probe"),  # diagnostic-only experiment (no loader; uses aux0/aux1)
    # Explicit experimental diagnostic; never part of base/full/loader. It maps
    # one heap page as executable, calls an 8-byte function, then unmaps it.
    "official_map_probe": ("gate", "official_map_probe"),
}


def resolve_features(
    requested: list[str],
    *,
    registry: dict[str, type[Feature]] | None = None,
    feature_order: tuple[str, ...] | None = None,
) -> list[Feature]:
    """Expand requires, reject conflicts/cycles/unknown names, emit canonical order."""
    reg = registry if registry is not None else REGISTRY
    order = feature_order if feature_order is not None else tuple(reg.keys())
    rank = {name: i for i, name in enumerate(order)}

    selected: set[str] = set()
    visiting: set[str] = set()

    def expand(name: str) -> None:
        if name in selected:
            return
        if name in visiting:
            raise ValueError(f"Circular feature dependency involving '{name}'")
        if name not in reg:
            raise ValueError(f"Unknown feature '{name}'. Available: {', '.join(reg)}")
        visiting.add(name)
        for dep in reg[name].requires:
            expand(dep)
        visiting.remove(name)
        selected.add(name)

    for name in requested:
        expand(name)

    for name in sorted(selected, key=lambda n: rank.get(n, len(rank))):
        for conflict in reg[name].conflicts:
            if conflict in selected:
                raise ValueError(f"Conflicting features selected: '{name}' conflicts with '{conflict}'")

    ordered: list[str] = []
    emitted: set[str] = set()

    def emit(name: str) -> None:
        if name in emitted:
            return
        for dep in sorted(reg[name].requires, key=lambda n: rank.get(n, len(rank))):
            emit(dep)
        emitted.add(name)
        ordered.append(name)

    for name in sorted(selected, key=lambda n: rank.get(n, len(rank))):
        emit(name)

    return [reg[name]() for name in ordered]
