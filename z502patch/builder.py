"""Feature declaration, cave allocation, hook application and the top-level build pipeline."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import verify, zplugin
from .errors import BuildError
from .hooks import CALL_TAIL_SIZE, HookSpec, build_call_wrapper, decode_branch, encode_branch
from .image import Image, sha256
from .linker import LinkedImage, compile_and_link

ROOT = Path(__file__).resolve().parent.parent
FIRMWARE_DIR = ROOT / "firmware" / "z50ii_c103"
RUNTIME_DIR = ROOT / "runtime"


# --------------------------------------------------------------------------- feature model
class Feature:
    """Base class mirroring z52-patch's Feature declaration style (minimal M1 subset)."""

    name: str = ""
    domain: str = ""
    description: str = ""
    c_sources: tuple[Path, ...] = ()
    ram_bytes: int = 0
    requires: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    tick_fn: str | None = None   # C symbol called from the generated z502_modules_tick() dispatcher

    def hooks(self) -> list[HookSpec]:
        return []

    def menu_items(self) -> list:
        return []

    def apply_patches(self, pbuild: PatchBuilder, image: Image,
                      allowed: list[tuple[int, int]], data_patches: list[dict]) -> None:
        return None


# --------------------------------------------------------------------------- allocators
class CaveAllocator:
    def __init__(self, base_va: int, size: int):
        self.base = base_va
        self.size = size
        self.cursor = base_va

    def alloc(self, size: int, align: int = 16) -> int:
        cur = (self.cursor + align - 1) & ~(align - 1)
        if cur + size > self.base + self.size:
            raise BuildError(f"code cave exhausted (need {size} at {cur:#x}, end {self.base + self.size:#x})")
        self.cursor = cur + size
        return cur

    @property
    def used(self) -> int:
        return self.cursor - self.base


# --------------------------------------------------------------------------- target data
def firmware_package() -> dict:
    return json.loads((FIRMWARE_DIR / "package.json").read_text())


def firmware_symbols():
    from firmware.z50ii_c103 import symbols as fw_symbols
    return fw_symbols


def resolve_stock(pkg: dict, explicit: str | None = None) -> Path:
    import os
    eg = pkg["eg"]
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit).expanduser())
    if eg.get("env") and os.environ.get(eg["env"]):
        cands.append(Path(os.environ[eg["env"]]).expanduser())
    cands += [Path(p).expanduser() for p in eg.get("default_paths", [])]
    for p in cands:
        if p.is_file():
            data = p.read_bytes()
            if len(data) != eg["size"]:
                raise BuildError(f"stock EG size mismatch: {p} is {len(data)}, expected {eg['size']}")
            if sha256(data) != eg["sha256"]:
                raise BuildError(f"stock EG sha256 mismatch: {p}")
            return p
    raise BuildError("stock EG not found; pass --stock or set $%s. Tried:\n  %s" % (
        eg.get("env", "Z502_STOCK_EG"), "\n  ".join(str(c) for c in cands)))


# --------------------------------------------------------------------------- patch builder
class PatchBuilder:
    def __init__(self, image: Image):
        self.image = image

    def hook_bl(self, site: int, orig_callee: int, target_va: int, why: str) -> dict:
        expected_word = encode_branch(site, orig_callee, True)
        cur = self.image.read(site, 4)
        if cur != expected_word.to_bytes(4, "little"):
            raise BuildError(
                f"hook pre-image mismatch at {site:#x}: {cur.hex()} != {expected_word.to_bytes(4, 'little').hex()}")
        new_word = encode_branch(site, target_va, True)
        self.image.put(site, new_word.to_bytes(4, "little"), why, expected=expected_word.to_bytes(4, "little"))
        return {
            "site": hex(site),
            "orig_word": hex(expected_word),
            "orig_target": hex(orig_callee),
            "new_word": hex(new_word),
            "new_target": hex(target_va),
        }

    def put_u64(self, va: int, value: int, why: str, *, expected: int | None = None) -> dict:
        exp_bytes = expected.to_bytes(8, "little") if expected is not None else None
        self.image.put(va, value.to_bytes(8, "little"), why, expected=exp_bytes)
        return {
            "va": hex(va),
            "size": 8,
            "orig": hex(expected) if expected is not None else None,
            "new": hex(value),
            "why": why,
        }

    def put_u32(self, va: int, value: int, why: str, *, expected: int | None = None) -> dict:
        exp_bytes = expected.to_bytes(4, "little") if expected is not None else None
        self.image.put(va, value.to_bytes(4, "little"), why, expected=exp_bytes)
        return {
            "va": hex(va),
            "size": 4,
            "orig": hex(expected) if expected is not None else None,
            "new": hex(value),
            "why": why,
        }

    def put_u16(self, va: int, value: int, why: str, *, expected: int | None = None) -> dict:
        exp_bytes = expected.to_bytes(2, "little") if expected is not None else None
        self.image.put(va, value.to_bytes(2, "little"), why, expected=exp_bytes)
        return {
            "va": hex(va),
            "size": 2,
            "orig": hex(expected) if expected is not None else None,
            "new": hex(value),
            "why": why,
        }


@dataclass
class BuildContext:
    image: Image
    linked: LinkedImage
    features: list[Feature]
    hooks: list[dict]


# --------------------------------------------------------------------------- pipeline
def build(*, stock: bytes, preset: str = "base", feature_names: list[str] | None = None,
          out_dir: Path | None = None, dry_run: bool = False, label: str | None = None) -> dict:
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from features import PRESETS, resolve_features  # local import (features imports Feature from here)

    pkg = firmware_package()
    layout = pkg["layout"]
    base_va = int(pkg["eg"]["base_va"], 16)
    payload_va = int(layout["payload_va"], 16)
    cave_va = int(layout["cave_va"], 16)
    cave_bytes = int(layout["cave_bytes"])
    payload_limit = int(layout["payload_limit_bytes"])
    hook_region_va = int(layout["hook_region_va"], 16)
    hook_region_bytes = int(layout["hook_region_bytes"])

    fw_sym = firmware_symbols()
    names = list(feature_names) if feature_names is not None else list(PRESETS[preset])
    features = resolve_features(names)
    feat_name_set = {f.name for f in features}
    has_loader_v2 = "loader_v2" in feat_name_set
    has_official_map_probe = "official_map_probe" in feat_name_set
    has_fwver = "fwver" in feat_name_set
    if "gate" not in feat_name_set:
        raise BuildError("feature 'gate' is mandatory (provides the state contract and tick guard)")

    sources: list[Path] = []
    menu_specs = []
    for feat in features:
        for src in feat.c_sources:
            if src not in sources:
                sources.append(src)
        menu_specs.extend(feat.menu_items())
    if not sources:
        raise BuildError("selected features contribute no C sources")
    ram_total = sum(int(feat.ram_bytes) for feat in features)
    if menu_specs:
        ram_total += int(fw_sym.FW_DATA.MENU_STATE_SIZE) + 16

    if dry_run:
        import tempfile
        work_dir = Path(tempfile.mkdtemp(prefix="z502-dry-"))
    else:
        work_dir = (out_dir or (ROOT / "build" / (label or preset))).resolve()
        work_dir.mkdir(parents=True, exist_ok=True)

    image = Image(
        stock,
        base_va,
        data_offset=fw_sym.STOCK_DATA_OFFSET,
        data_va=fw_sym.STOCK_DATA_VA,
        data_bytes=fw_sym.STOCK_DATA_BYTES,
    )

    include_dirs = [FIRMWARE_DIR, RUNTIME_DIR]
    gen_dir = work_dir / "gen"
    allocated_menu_items: list[dict] = []
    ext_symbols: dict[str, int] | None = None

    if has_fwver or menu_specs or "raw_precapture" in feat_name_set:
        gen_dir.mkdir(parents=True, exist_ok=True)
        include_dirs.append(gen_dir)
        ext_symbols = {
            f"fw_{k.lower()}": getattr(fw_sym.FW_FUNCS, k)
            for k in dir(fw_sym.FW_FUNCS)
            if k.startswith(("UI_", "A2_"))
        }

    if has_fwver:
        tag = "Z502 C1.03 Menu" if menu_specs else "Z502 C1.03 Static"
        (gen_dir / "z502_fwver_meta.h").write_text(
            "/* Auto-generated by z502patch.builder — do not edit. */\n"
            f"#define Z502_FWVER_STATIC_TAG {json.dumps(tag)}\n",
            encoding="utf-8",
        )

    if menu_specs:
        from . import menu_gen
        allocated_menu_items = menu_gen.generate_menu_tables_header(
            image, menu_specs, gen_dir / "z502_menu_gen.h"
        )
        menu_kit_src = RUNTIME_DIR / "z502_menu_kit.c"
        if menu_kit_src not in sources:
            sources.append(menu_kit_src)

    # Global dynamic text-slot collision guard (0..299 TEXT_INIT pool)
    slot_owners: dict[int, str] = {}

    def _claim_slot(slot: int, owner: str) -> None:
        if slot in slot_owners:
            raise BuildError(f"dynamic text slot {slot} collision: '{slot_owners[slot]}' vs '{owner}'")
        slot_owners[slot] = owner

    if menu_specs:
        from . import menu_gen as _mg
        _claim_slot(_mg.MENU_SLOT_SUB_TITLE, "menu:sub_title")
        for _si in range(_mg.MENU_MAX_OPTIONS):
            _claim_slot(_mg.MENU_SLOT_SUB_OPT_BASE + _si, f"menu:sub_opt[{_si}]")
        for _it in allocated_menu_items:
            _claim_slot(int(_it["label_slot"]), f"menu:{_it['id']}:label")
            _claim_slot(int(_it["value_slot"]), f"menu:{_it['id']}:value")
    if has_fwver:
        _claim_slot(int(fw_sym.FW_DATA.FWVER_BADGE_TEXT_SLOT), "fwver:badge")
        _claim_slot(int(fw_sym.FW_DATA.FWVER_TEXT_SLOT), "fwver:text")
    if "gyro_gcsv" in feat_name_set:
        _claim_slot(int(fw_sym.FW_DATA.GYRO_ANCHOR_TEXT_SLOT), "gyro_gcsv:anchor")
    if "face_priority" in feat_name_set:
        _claim_slot(int(fw_sym.FW_DATA.FACE_PRIO_ANCHOR_TEXT_SLOT), "face_priority:anchor")
    if "film_grain" in feat_name_set:
        _claim_slot(int(fw_sym.FW_DATA.FILM_GRAIN_ANCHOR_TEXT_SLOT), "film_grain:anchor")
    if "battery_pct" in feat_name_set:
        _claim_slot(int(fw_sym.FW_DATA.BATT_STATE_TEXT_SLOT), "battery_pct:state")
        _claim_slot(int(fw_sym.FW_DATA.BATT_HUD_TEXT_SLOT), "battery_pct:hud")

    # z52-style generated periodic dispatcher: z502_modules_tick() calls every enabled
    # feature's tick_fn in canonical order. The gate periodic hook invokes it.
    tick_fns = [f.tick_fn for f in features if getattr(f, "tick_fn", None)]
    dispatch = work_dir / "z502_dispatch.c"
    dispatch.write_text(
        "/* AUTO-GENERATED by z502patch.builder — do not edit. */\n"
        "void z502_modules_tick(void);\n"
        "extern int z502_gate_allows_features(void);\n"
        + "".join(f"extern void {fn}(void);\n" for fn in tick_fns)
        + "void z502_modules_tick(void) {\n"
        + "    if (!z502_gate_allows_features()) return;\n"
        + "".join(f"    {fn}();\n" for fn in tick_fns)
        + "}\n"
    )
    linked = compile_and_link(
        sources + [dispatch], include_dirs, work_dir, payload_va, external_symbols=ext_symbols
    )
    if linked.payload_bytes > payload_limit:
        raise BuildError(f"payload {linked.payload_bytes:#x} exceeds limit {payload_limit:#x}")
    loader_v2_info = None
    if has_loader_v2:
        import zlib

        sym_name = "z502_wl_v2_loader_id_const"
        if sym_name not in linked.symbols:
            raise BuildError(f"loader_v2: missing {sym_name}")
        id_va = linked.symbols[sym_name]
        payload = bytearray(linked.payload_bytes)
        for va, data in linked.sections:
            off = va - payload_va
            if off < 0 or off + len(data) > len(payload):
                raise BuildError("loader_v2: section outside payload")
            payload[off:off + len(data)] = data
        pre_crc = zlib.crc32(payload) & 0xFFFFFFFF
        loader_id = 1 if pre_crc == 0 else pre_crc
        found = False
        new_sections: list[tuple[int, bytes]] = []
        for va, data in linked.sections:
            if va <= id_va and id_va + 4 <= va + len(data):
                patched = bytearray(data)
                off = id_va - va
                if patched[off:off + 4] != b"\0\0\0\0":
                    raise BuildError("loader_v2: id constant is not zero before backfill")
                patched[off:off + 4] = loader_id.to_bytes(4, "little")
                data = bytes(patched)
                found = True
            new_sections.append((va, data))
        if not found:
            raise BuildError("loader_v2: id constant not found in linked sections")
        linked.sections = new_sections
        loader_v2_info = {
            "abi_version": 2,
            "api_abi_version": 1,
            "api_struct_size": 64,
            "loader_id": hex(loader_id),
            "pre_backfill_crc32": hex(pre_crc),
            "pre_backfill_sha256": sha256(bytes(payload)),
            "state_va": hex(0x0A162D0000),
            "code_va": hex(0x408D1000),
            "data_va": hex(0x0A162E1000),
            "code_max": 0x10000,
            "data_max": 0x0F000,
        }
    for va, data in linked.sections:
        if va < payload_va or va + len(data) > cave_va + cave_bytes:
            raise BuildError(f"payload section {va:#x}+{len(data):#x} outside cave")

    pbuild = PatchBuilder(image)
    hook_alloc = CaveAllocator(hook_region_va, hook_region_bytes)
    if hook_region_va + hook_region_bytes > payload_va:
        raise BuildError("hook region overlaps payload")
    allowed: list[tuple[int, int]] = []
    hooks_out: list[dict] = []
    data_patches: list[dict] = []

    for feat in features:
        for hook in feat.hooks():
            if hook.fn not in linked.symbols:
                raise BuildError(f"feature {feat.name}: hook symbol {hook.fn!r} not exported by payload")
            fn_va = linked.symbols[hook.fn]
            if hook.kind == "direct_bl":
                target_va = fn_va
            elif hook.kind == "call_tail":
                target_va = hook_alloc.alloc(CALL_TAIL_SIZE, align=16)
                wrapper = build_call_wrapper(target_va, hook.orig_callee, fn_va)
                image.put(target_va, wrapper, f"{feat.name}: wrapper for {hook.fn}",
                          expected=b"\0" * CALL_TAIL_SIZE)
                allowed.append((target_va, CALL_TAIL_SIZE))
            else:
                raise BuildError(f"feature {feat.name}: unsupported hook kind {hook.kind!r}")
            rec = pbuild.hook_bl(hook.target_va, hook.orig_callee, target_va, f"{feat.name}: hook {hook.fn}")
            rec.update({"feature": feat.name, "fn": hook.fn, "fn_va": hex(fn_va),
                        "wrapper_va": hex(target_va), "kind": hook.kind, "purpose": hook.purpose})
            hooks_out.append(rec)
            allowed.append((hook.target_va, 4))

    if has_fwver:
        if "z502_fwver_entry" not in linked.symbols:
            raise BuildError("fwver: missing z502_fwver_entry symbol in payload")
        data_patches.append(
            pbuild.put_u64(
                fw_sym.FW_DATA.FWVER_ENTRY_PTR_VA,
                linked.symbols["z502_fwver_entry"],
                "fwver (0x2EB) entry -> z502_fwver_entry",
                expected=fw_sym.FW_FUNCS.UI_FWVER_ENTRY,
            )
        )
        allowed.append((fw_sym.FW_DATA.FWVER_ENTRY_PTR_VA, 8))

    if menu_specs:
        from . import menu_gen
        menu_gen.apply_menu_hooks(pbuild, linked.symbols, menu_specs, allowed, data_patches)

    for feat in features:
        feat.apply_patches(pbuild, image, allowed, data_patches)

    for va, data in linked.sections:
        image.put(va, data, "payload", expected=b"\0" * len(data))
        allowed.append((va, len(data)))

    candidate = image.finalize()
    z = pkg["zplugin"]
    blob, zinfo = zplugin.build(
        stock, candidate, vendor=z["vendor"], model=z["model"],
        firmware=int(z["firmware"], 0), region=int(z["region"]),
    )
    report = verify.verify_build(
        stock=stock,
        candidate=candidate,
        base_va=base_va,
        zplugin_bytes=blob,
        allowed_ranges=allowed,
        hook_records=hooks_out,
        data_offset=fw_sym.STOCK_DATA_OFFSET,
        data_va=fw_sym.STOCK_DATA_VA,
        data_bytes=fw_sym.STOCK_DATA_BYTES,
    )

    label = label or preset
    name = f"{pkg['model']}-{pkg['firmware'].replace('.', '')}-{label}"
    feat_names = [f.name for f in features]
    non_core = [fn for fn in feat_names if fn not in ("gate", "fwver")]
    if has_official_map_probe:
        stage_text = (
            "stage 3 experimental DISABLED MMU diagnostic: map one heap page, "
            "call 8-byte function, unmap; no module loading"
        )
    elif has_loader_v2:
        stage_text = (
            "stage 3 experimental fixed-memory Loader v2: WL2.PATCH at audited ROX/RW dual view "
            "(no heap, no page-table edits, no TLBI)"
        )
    elif "loader" in feat_names:
        stage_text = (
            "stage 2 stable resident Loader: WL.PATCH validation + SD probe "
            "(validation-only; no payload execution)"
        )
    elif non_core:
        stage_text = (
            f"static pure-RO build ({len(non_core)} feature(s): {', '.join(non_core)}; "
            f"{len(allocated_menu_items)} native bilingual menu(s), {len(hooks_out)} hook(s))"
        )
    elif has_fwver:
        stage_text = "static UI smoke build: gate (10 Hz) + Firmware Version (0x2EB) status line"
    else:
        stage_text = (
            "stage 1 foundation: gate ABI v3 + 10 Hz periodic tick + persist helper "
            "+ early-boot/warm-resume state clear"
        )
    manifest = {
        "name": name,
        "stage": stage_text,
        "target": f"{pkg['model']} {pkg['firmware']}",
        "preset": preset,
        "features": [f.name for f in features],
        "stock_sha256": sha256(stock),
        "runtime": {
            "payload_va": hex(payload_va),
            "payload_bytes": linked.payload_bytes,
            "hook_region_va": hex(hook_region_va),
            "hook_region_used": hook_alloc.used,
            "ram_bytes_declared": ram_total,
            "symbols": {k: hex(v) for k, v in sorted(linked.symbols.items())
                        if v >= payload_va and not k.startswith("$")},
        },
        "abi": {
            "magic": hex(fw_sym.FW_DATA.GATE_MAGIC),
            "abi_version": fw_sym.FW_DATA.GATE_ABI_VERSION,
            "struct_size": fw_sym.FW_DATA.GATE_STRUCT_SIZE,
            "state_va": hex(fw_sym.FW_DATA.GATE_STATE_VA),
            "state_region_size": fw_sym.FW_DATA.GATE_STATE_SIZE,
            "flags": {"CYCLIC": "0x1", "DISABLED": "0x2"},
            "errors": {"CYCLIC_FULL": 2, "CYCLIC_REG": 3},
        },
        "hooks": hooks_out,
        "data_patches": data_patches,
        "menu_items": [
            {
                "id": it["id"],
                "title": it["title"],
                "target": it["target"],
                "sub_domain": it["sub_domain"],
                "parent_item_id": hex(it["parent_item_id"]),
                "opt_item_base": hex(it["opt_item_base"]),
                "label_slot": it["label_slot"],
                "value_slot": it["value_slot"],
                "options": it["options"],
            }
            for it in allocated_menu_items
        ],
        "tick_fns": tick_fns,
        "changed_bytes": report["changed_bytes"],
        "zplugin": zinfo,
        "verification": report,
        "payload_execution": bool(has_loader_v2 or has_official_map_probe),
        "hardware_verified": False,
        "notes": ([
            "EXPERIMENTAL official-map probe: maps exactly one heap page with the stock MMU service, calls a two-instruction function, unmaps and only then frees it. Terminal failure on any mismatch; no SD/module loader or persistent callback.",
            "Call is hosted by the stock input-event worker after Gate reports cyclic ticks>=40. If unmap fails the heap page is intentionally retained until reboot.",
        ] if has_official_map_probe else []) + ([
            "Experimental fixed-memory Loader v2: WL2.PATCH; fixed state/data/code addresses; no heap allocation, no page-table writes and no TLBI.",
            "Audited dual view: ROX 0x40200000..0x415fffff / RW alias +0x09d5a00000; reserved candidate 0x408d0000..0x408effff. Hardware verification pending.",
        ] if has_loader_v2 else []) + ([
            "Stage 2 stable Loader: every ~20 ticks (about 1 s) probe A:\\Z50II\\WL.SKIP then WL.PATCH; stream-validate the 40 B header, length and IEEE CRC32; never execute or register payload code.",
            "Validation-only Loader has no heap use, no page-table edits, no TLBI/cache code and no executable alias. PATCH_OK is terminal for the current boot.",
            "Fail-closed states recorded in gate aux0/aux1: NONE(0), PATCH_OK(1), SKIPPED(2), ERROR(3)+error code; PATCH_OK also records payload_len in aux1.",
            "Hardware evidence for the validation-only four-scenario baseline is recorded in docs/reference/wlpatch-format.md. Stage-3 dynamic execution is archived and disabled after a hardware regression.",
        ] if "loader" in feat_names else []) + [
            "Stage 1 gate contract v3: magic/abi/struct_size/state_region_size validated before use; invalid/old state is reinitialised from scratch.",
            "Periodic source: direct BL hook on CaptureService 100 ms (10 Hz) task at 0x40f871e0 -> 0x40fab900 (docs/reference/periodic-tick.md); no writes to stock CyclicTimer table 0x0a0357a420 (slots 0/1 belong to SD card controller).",
            "FLAG_DISABLED (bit1) makes the periodic entry, tick guard (z502_gate_allows_features) and gate tick inert -> stock pass-through; cyclic_slot=0xffffffff denotes native hook.",
            "Gate state is RAM-only at FW_GATE_STATE_VA (candidate TEXT_INIT slot 0xC0, 51 B declared); version page deferred to menu stage.",
            "Persist helper (z502_persist.c): settings item 0x0F0B (RAM mirror 0x0a03e6a1c4) high 24 bits, z52 layout (magic 0xA000 + CRC8 0x07); persistence relies on stock normal power-off save (hardware-verified via persist_probe).",
            "Early-boot/warm-resume hook: call site 0x40161168 (bl 0x40160778) inside EL1 early init 0x40161144 -> z502_gate_boot_clear wipes the 48-byte state block so the next 10 Hz tick re-initialises cleanly (hardware-verified on cold boot + standby wake).",
            "Do not stack with legacy z502 plugins (same code cave at 0x401b0000).",
        ],
    }
    if loader_v2_info is not None:
        manifest["loader_v2"] = loader_v2_info
    if dry_run:
        import shutil
        shutil.rmtree(work_dir, ignore_errors=True)
        return manifest
    zpath = work_dir / f"{name}.zplugin"
    zpath.write_bytes(blob)
    mpath = work_dir / "manifest.json"
    mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    manifest = dict(manifest)
    manifest["_paths"] = {"zplugin": str(zpath), "manifest": str(mpath),
                          "elf": str(work_dir / "payload.elf")}
    return manifest
