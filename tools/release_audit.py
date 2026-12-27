#!/usr/bin/env python3
"""Offline release audit for a Z50II C1.03 plugin preset.

Builds the selected preset twice into fresh temporary directories, compares every
emitted file byte-for-byte, validates the manifest, ELF shape, menu contract, hook
records, replay hash and forbidden-symbol exclusion, and optionally publishes the
audited build into a requested output directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from features import PRESETS, resolve_features  # noqa: E402
from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

FORBIDDEN_RELEASE_FEATURES = {
    "c60_mode", "c60_diag", "persist_probe", "official_map_probe",
    "loader_v2", "raw_precapture",
}

FORBIDDEN_SYMBOL_MARKERS = (
    "c60", "persist_probe", "official_map", "loader_v2", "raw_precapture",
)

EXPECTED_SLIM_MENUS = {
    "shutter_sound": ("Electronic shutter sound", ["Normal", "Z8 shutter A", "Leica"]),
    "shutter_sd_more": ("More card sounds", ["Card sound 6", "Card sound 14"]),
    "shutter_volume": ("Electronic shutter volume", ["1", "2", "3"]),
    "force_es": ("Force electronic shutter", ["Off", "On"]),
    "high_speed_raw": ("(C15/C30)RAW Saving", ["Off", "On"]),
    "high_speed_raw_burst": ("Pre-release duration", ["0.3/0.5/1.0 s", "C15 2 s / C30 1.5 s", "C15 3 s / C30 2 s"]),
    "battery_pct": ("Battery info display", ["Charge(%)", "Bars"]),
    "ai_bird": ("Bird detection", ["Normal", "V4", "V5.1", "TRUNK1"]),
    "ai_other": ("Other subject detection", ["Normal", "All", "Animal", "Airplanes", "People+Vehicle"]),
}

EXPECTED_SLIM_HOOK_SITES = {
    ("gate", "0x40f871e0", "z502_gate_periodic_entry"),
    ("gate", "0x40161168", "z502_gate_boot_clear"),
    ("high_speed_raw", "0x40f510c4", "z502_high_speed_raw_mark_wrap"),
    ("high_speed_raw", "0x40f514b4", "z502_high_speed_raw_mark_wrap"),
    ("high_speed_raw", "0x40f5698c", "z502_high_speed_raw_mark_wrap"),
    ("high_speed_raw", "0x40f56ae0", "z502_high_speed_raw_mark_wrap"),
    ("high_speed_raw", "0x40f5733c", "z502_high_speed_raw_mark_wrap"),
    ("high_speed_raw", "0x40f57480", "z502_high_speed_raw_mark_wrap"),
    ("high_speed_raw", "0x40f60398", "z502_high_speed_raw_mark_wrap"),
    ("high_speed_raw", "0x40e74760", "z502_high_speed_raw_keep_wrap"),
    ("high_speed_raw", "0x40e7476c", "z502_high_speed_raw_restore_wrap"),
    ("high_speed_raw", "0x40e7ca3c", "z502_high_speed_raw_fill_wrap"),
    ("high_speed_raw", "0x40e7cf58", "z502_high_speed_raw_fill_wrap"),
    ("high_speed_raw", "0x40f62c40", "z502_high_speed_raw_pre_count_wrap"),
    ("high_speed_raw", "0x40f64db8", "z502_high_speed_raw_pre_count_wrap"),
    ("battery_pct", "0x404241b0", "z502_battery_pct_draw"),
    ("battery_pct", "0x404243a8", "z502_battery_pct_draw"),
    ("battery_pct", "0x40424594", "z502_battery_pct_draw"),
    ("battery_pct", "0x40424740", "z502_battery_pct_draw"),
}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_manifest(manifest: dict) -> dict:
    return {k: v for k, v in manifest.items() if k != "_paths"}


def _audit_one(manifest: dict, preset: str, stock: bytes, pkg: dict) -> dict:
    checks = []
    errors = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append(f"{name}: {detail}")

    expected_names = [f.name for f in resolve_features(list(PRESETS[preset]))]
    check("preset-features", manifest.get("features") == expected_names,
          f"got={manifest.get('features')} expected={expected_names}")
    selected = set(manifest.get("features", []))
    forbidden_selected = sorted(selected & FORBIDDEN_RELEASE_FEATURES)
    check("no-forbidden-features", not forbidden_selected, f"forbidden={forbidden_selected}")

    target_ok = (manifest.get("target") == f"{pkg['model']} {pkg['firmware']}"
                 and manifest.get("stock_sha256") == pkg["eg"]["sha256"])
    check("target-and-stock", target_ok,
          f"target={manifest.get('target')} stock={manifest.get('stock_sha256')}")

    elf_path = Path(manifest["_paths"]["elf"])
    elf_bytes = elf_path.read_bytes()
    ro = parse_sections(elf_bytes, wanted=(".data", ".bss"))
    check("pure-ro", ro == [], f"non-empty sections={[(len(d)) for _v, d in ro]}")

    payload_bytes = manifest["runtime"]["payload_bytes"]
    payload_limit = int(pkg["layout"]["payload_limit_bytes"])
    check("payload-budget", payload_bytes <= payload_limit,
          f"{payload_bytes}/{payload_limit} bytes")

    hook_used = manifest["runtime"]["hook_region_used"]
    hook_limit = int(pkg["layout"]["hook_region_bytes"])
    check("hook-region-budget", hook_used <= hook_limit, f"{hook_used}/{hook_limit} bytes")

    hooks = manifest.get("hooks", [])
    hook_sites = [h["site"] for h in hooks]
    check("unique-hook-sites", len(hook_sites) == len(set(hook_sites)),
          f"hooks={len(hooks)} unique={len(set(hook_sites))}")

    verification = manifest.get("verification", {})
    need_checks = {"changed-bytes-in-whitelist", "hook-branches", "zplugin-replay-equals-candidate"}
    check("build-verification", verification.get("ok") is True and need_checks <= set(verification.get("checks", [])),
          f"ok={verification.get('ok')} checks={verification.get('checks')}")

    zplugin_path = Path(manifest["_paths"]["zplugin"])
    blob = zplugin_path.read_bytes()
    zsha = hashlib.sha256(blob).hexdigest()
    check("zplugin-sha", zsha == manifest["zplugin"]["zplugin_sha256"],
          f"file={zsha} manifest={manifest['zplugin']['zplugin_sha256']}")
    replay = zplugin.replay(blob, stock)
    replay_sha = hashlib.sha256(replay).hexdigest()
    check("replay-hash", replay_sha == manifest["zplugin"]["result_sha256"],
          f"replay={replay_sha} manifest={manifest['zplugin']['result_sha256']}")

    menu_items = manifest.get("menu_items", [])
    menu_ids = [m["id"] for m in menu_items]
    check("unique-menu-ids", len(menu_ids) == len(set(menu_ids)), f"ids={menu_ids}")
    menu_ok = all(m.get("title") and m.get("options") and all(str(x) for x in m["options"])
                  for m in menu_items)
    check("menu-content-nonempty", menu_ok, f"menus={len(menu_items)}")

    symbols = sorted(manifest["runtime"]["symbols"].keys())
    hits = [s for s in symbols if any(marker in s.lower() for marker in FORBIDDEN_SYMBOL_MARKERS)]
    check("no-forbidden-symbols", not hits, f"hits={hits}")

    if preset == "slim":
        got_menus = {m["id"]: m for m in menu_items}
        check("slim-menu-ids", set(got_menus) == set(EXPECTED_SLIM_MENUS),
              f"got={sorted(got_menus)} expected={sorted(EXPECTED_SLIM_MENUS)}")
        for menu_id, (title, required_options) in EXPECTED_SLIM_MENUS.items():
            item = got_menus.get(menu_id)
            if not item:
                check(f"menu-{menu_id}", False, "missing")
                continue
            missing = [opt for opt in required_options if opt not in item["options"]]
            check(f"menu-{menu_id}", item["title"] == title and not missing,
                  f"title={item['title']!r} options={item['options']} missing={missing}")
        got_hooks = {(h["feature"], h["site"], h["fn"]) for h in hooks}
        check("slim-hooks", got_hooks == EXPECTED_SLIM_HOOK_SITES,
              f"got={len(got_hooks)} expected={len(EXPECTED_SLIM_HOOK_SITES)} missing={sorted(EXPECTED_SLIM_HOOK_SITES - got_hooks)} extra={sorted(got_hooks - EXPECTED_SLIM_HOOK_SITES)}")
        check("slim-tick-fns", manifest.get("tick_fns") == [
            "z502_gate_tick", "z502_shutter_sound_tick", "z502_force_es_tick",
            "z502_high_speed_raw_tick", "z502_ai_models_tick",
        ], f"tick_fns={manifest.get('tick_fns')}")

    return {
        "checks": checks,
        "errors": errors,
        "ok": not errors,
        "zplugin_path": str(zplugin_path),
        "zplugin_size": len(blob),
        "zplugin_sha256": zsha,
        "candidate_sha256": replay_sha,
        "payload_bytes": payload_bytes,
        "payload_limit": payload_limit,
        "hook_region_used": hook_used,
        "hook_region_limit": hook_limit,
        "hooks": len(hooks),
        "menus": len(menu_items),
        "data_patches": len(manifest.get("data_patches", [])),
        "symbols": len(symbols),
        "zplugin_records": manifest["zplugin"].get("records"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline release audit and reproducible build check")
    ap.add_argument("--preset", default="slim")
    ap.add_argument("--stock", default=None)
    ap.add_argument("--json", default=str(ROOT / "build" / "release_audit" / "release_audit.json"))
    ap.add_argument("--report", default=str(ROOT / "build" / "release_audit" / "release_audit.md"))
    ap.add_argument("--publish-dir", default=None, help="optionally replace this directory with the audited build")
    args = ap.parse_args()

    pkg = builder.firmware_package()
    stock_path = builder.resolve_stock(pkg, args.stock)
    stock = stock_path.read_bytes()

    with tempfile.TemporaryDirectory(prefix="z502-release-audit-a-") as td_a, \
         tempfile.TemporaryDirectory(prefix="z502-release-audit-b-") as td_b:
        dir_a, dir_b = Path(td_a), Path(td_b)
        manifest_a = builder.build(stock=stock, preset=args.preset, out_dir=dir_a, dry_run=False)
        manifest_b = builder.build(stock=stock, preset=args.preset, out_dir=dir_b, dry_run=False)

        files_a = sorted(p.relative_to(dir_a) for p in dir_a.rglob("*") if p.is_file())
        files_b = sorted(p.relative_to(dir_b) for p in dir_b.rglob("*") if p.is_file())
        comparisons = []
        reproducibility_ok = files_a == files_b
        for rel in sorted(set(files_a) | set(files_b)):
            pa, pb = dir_a / rel, dir_b / rel
            if not pa.is_file() or not pb.is_file():
                comparisons.append({"file": str(rel), "same": False, "detail": "missing in one build"})
                reproducibility_ok = False
                continue
            same = pa.read_bytes() == pb.read_bytes()
            comparisons.append({
                "file": str(rel),
                "same": same,
                "size": pa.stat().st_size if same else None,
                "sha256": _sha256_file(pa) if same else None,
            })
            if not same:
                reproducibility_ok = False

        canonical_same = _canonical_manifest(manifest_a) == _canonical_manifest(manifest_b)

        audit_a = _audit_one(manifest_a, args.preset, stock, pkg)
        audit_b = _audit_one(manifest_b, args.preset, stock, pkg)

        published = None
        if args.publish_dir:
            publish_dir = Path(args.publish_dir).resolve()
            if publish_dir.exists():
                shutil.rmtree(publish_dir)
            publish_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(dir_a, publish_dir)
            published = {
                "dir": str(publish_dir),
                "zplugin": str(publish_dir / Path(audit_a["zplugin_path"]).name),
                "sha256": _sha256_file(publish_dir / Path(audit_a["zplugin_path"]).name),
            }

        report = {
            "preset": args.preset,
            "target": f"{pkg['model']} {pkg['firmware']}",
            "stock_path": str(stock_path),
            "stock_sha256": pkg["eg"]["sha256"],
            "reproducible": reproducibility_ok,
            "canonical_manifest_same": canonical_same,
            "build_a": audit_a,
            "build_b": audit_b,
            "file_comparisons": comparisons,
            "published": published,
        }

    report["ok"] = bool(
        reproducibility_ok and canonical_same and audit_a["ok"] and audit_b["ok"]
    )

    json_path = Path(args.json)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    artifact_label = published["zplugin"] if published else f"{Path(audit_a['zplugin_path']).name} (temp build)"
    lines = [
        "# Z50II 插件发布前离线审计报告",
        "",
        "## 结论",
        "",
        f"- 预设：`{args.preset}`",
        f"- 目标：`{report['target']}`",
        f"- 审计结果：{'通过' if report['ok'] else '未通过'}",
        f"- 两次全新目录构建逐字节一致：{'是' if reproducibility_ok else '否'}",
        f"- 规范化 manifest 一致：{'是' if canonical_same else '否'}",
        f"- 产物：`{artifact_label}`",
        f"- 产物大小：{audit_a['zplugin_size']} B",
        f"- zplugin SHA-256：`{audit_a['zplugin_sha256']}`",
        f"- 重放候选镜像 SHA-256：`{audit_a['candidate_sha256']}`",
        f"- 功能：{', '.join(manifest_a['features'])}",
        f"- 载荷：{audit_a['payload_bytes']} / {audit_a['payload_limit']} B",
        f"- hook 区：{audit_a['hook_region_used']} / {audit_a['hook_region_limit']} B，{audit_a['hooks']} 个 hook",
        f"- 菜单：{audit_a['menus']} 个，数据补丁：{audit_a['data_patches']} 个，符号：{audit_a['symbols']} 个，zplugin 记录：{audit_a['zplugin_records']} 个",
        "",
        "## 审计检查项",
        "",
        "| 检查项 | 结果 | 详情 |",
        "| --- | --- | --- |",
    ]
    for item in audit_a["checks"]:
        detail = item["detail"].replace("|", "\\|")
        lines.append(f"| {item['name']} | {'通过' if item['ok'] else '失败'} | {detail} |")
    lines += ["", "## 文件逐字节比对", "", "| 文件 | 一致 | 大小 | SHA-256 |", "| --- | --- | ---: | --- |"]
    for item in comparisons:
        sha = f"`{item['sha256']}`" if item.get("sha256") else item.get("detail", "")
        lines.append(f"| {item['file']} | {'是' if item['same'] else '否'} | {item.get('size') or ''} | {sha} |")
    if published:
        lines += ["", "## 已发布候选目录", "", f"- 目录：`{published['dir']}`", f"- 插件：`{published['zplugin']}`", f"- SHA-256：`{published['sha256']}`"]
    lines.append("")
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"RELEASE AUDIT {'OK' if report['ok'] else 'FAILED'}: {args.preset} "
          f"sha256={audit_a['zplugin_sha256']} size={audit_a['zplugin_size']} "
          f"reports={report_path}")
    if not report["ok"]:
        for item in audit_a["errors"]:
            print("ERROR:", item)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())