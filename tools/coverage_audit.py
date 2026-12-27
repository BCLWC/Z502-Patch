#!/usr/bin/env python3
"""Offline instruction and conditional-branch coverage audit for Z50II Unicorn tests.

The tool runs every default tests/test_*.py in an isolated worker process. The worker
instruments z502patch.builder.build to capture the linked ELF and object files, then
wraps unicorn's Uc so Unicorn block execution and block transitions are recorded.
Capstone disassembles the object text sections, which are laid out identically in the
linked payload, and attributes every instruction and conditional branch to a module,
object, function, and function-relative offset. Coverage keys are independent of the
payload address, so results from solo and combined presets are merged without double
counting.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import runpy
import struct
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODULE_MAP = {
    "z502_gate": "gate",
    "z502_persist": "persist",
    "z502_fwver": "fwver",
    "z502_menu_kit": "menu_kit",
    "z502_dispatch": "dispatch",
    "high_speed_raw_tramp": "high_speed_raw",
    "face_reid": "face_priority",
    "gyro_embed": "gyro_gcsv",
    "z502_loader": "loader",
    "z502_alias": "loader",
    "z502_ldiag": "loader",
    "z502_loader_v2": "loader_v2",
    "z502_persist_probe": "persist_probe",
    "z502_official_map_probe": "official_map_probe",
}

SHARED_MODULES = {"gate", "persist", "fwver", "menu_kit", "dispatch"}
FEATURE_MODULES = {
    "shutter_sound", "high_speed_raw", "photo_crop", "force_es", "battery_pct",
    "lens_hud", "frame_guides", "ai_models", "face_priority", "video_orient",
    "gyro_gcsv", "video_bitrate", "loader", "loader_v2", "persist_probe",
}


def _parse_elf(path: Path) -> dict:
    data = path.read_bytes()
    shoff = struct.unpack_from("<Q", data, 0x28)[0]
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x3A)
    raw = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * shentsize) for i in range(shnum)]
    shstr = raw[shstrndx]
    strtab = data[shstr[4]:shstr[4] + shstr[5]]

    def section_name(off: int) -> str:
        end = strtab.find(b"\0", off)
        return strtab[off:end].decode("utf-8", errors="replace")

    sections = []
    for idx, sec in enumerate(raw):
        sections.append({
            "index": idx,
            "name": section_name(sec[0]),
            "type": sec[1],
            "flags": sec[2],
            "addr": sec[3],
            "offset": sec[4],
            "size": sec[5],
            "link": sec[6],
            "info": sec[7],
            "align": sec[8] or 1,
            "entsize": sec[9],
        })

    symbols = []
    for sec in sections:
        if sec["type"] != 2:
            continue
        str_sec = sections[sec["link"]]
        names = data[str_sec["offset"]:str_sec["offset"] + str_sec["size"]]
        entsize = sec["entsize"] or 24
        for off in range(sec["offset"], sec["offset"] + sec["size"], entsize):
            st_name, st_info, st_other, st_shndx, st_value, st_size = struct.unpack_from(
                "<IBBHQQ", data, off
            )
            end = names.find(b"\0", st_name)
            name = names[st_name:end].decode("utf-8", errors="replace") if st_name else ""
            symbols.append({
                "name": name,
                "type": st_info & 0xF,
                "bind": st_info >> 4,
                "other": st_other,
                "shndx": st_shndx,
                "value": st_value,
                "size": st_size,
            })
    return {"path": str(path), "sections": sections, "symbols": symbols, "data": data}


def _object_stem(obj_path: Path) -> str:
    match = re.match(r"src\d+_(.+)\.o$", obj_path.name)
    if not match:
        raise RuntimeError(f"unexpected object filename: {obj_path.name}")
    return match.group(1)


def _object_sort_key(obj_path: Path) -> int:
    match = re.match(r"src(\d+)_", obj_path.name)
    if not match:
        raise RuntimeError(f"unexpected object filename: {obj_path.name}")
    return int(match.group(1))


def _is_conditional_branch(mnemonic: str) -> bool:
    if mnemonic.startswith("b."):
        return mnemonic not in ("b.al", "b.nv")
    return mnemonic in ("cbz", "cbnz", "tbz", "tbnz")


def _build_metadata(manifest: dict) -> dict:
    from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
    from capstone.arm64_const import ARM64_OP_IMM

    elf_path = Path(manifest["_paths"]["elf"])
    work_dir = elf_path.parent
    elf = _parse_elf(elf_path)
    text_sections = [s for s in elf["sections"] if s["name"] == ".text"]
    if len(text_sections) != 1:
        raise RuntimeError(f"{elf_path}: expected one .text section")
    linked_text = text_sections[0]
    text_bytes = elf["data"][linked_text["offset"]:linked_text["offset"] + linked_text["size"]]
    text_sha = __import__("hashlib").sha256(text_bytes).hexdigest()

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    objects = sorted(work_dir.glob("src*.o"), key=_object_sort_key)
    if not objects:
        raise RuntimeError(f"{work_dir}: no object files found")

    linked_funcs_by_addr = {}
    linked_text_idx = linked_text["index"]
    for sym in elf["symbols"]:
        if (sym["type"] == 2 and sym["shndx"] == linked_text_idx and sym["name"]
                and not sym["name"].startswith("$")):
            linked_funcs_by_addr[sym["value"]] = sym

    cursor = linked_text["addr"]
    addr_to_key = {}
    branch_by_addr = {}
    branch_meta = {}
    static_insns = set()
    unattributed = 0
    module_stats = defaultdict(lambda: {"insns": 0, "branches": 0})
    functions = set()

    for obj_path in objects:
        stem = _object_stem(obj_path)
        module = MODULE_MAP.get(stem, stem)
        obj = _parse_elf(obj_path)
        for sec in obj["sections"]:
            if not sec["name"].startswith(".text"):
                continue
            align = sec["align"] or 4
            cursor = (cursor + align - 1) & ~(align - 1)
            base = cursor
            func_ranges = []
            for sym in obj["symbols"]:
                if (sym["type"] == 2 and sym["shndx"] == sec["index"] and sym["name"]
                        and sym["size"] > 0):
                    func_start = base + sym["value"]
                    func_ranges.append((func_start, sym["size"], sym["name"]))
                    linked = linked_funcs_by_addr.get(func_start)
                    if linked is None or linked["name"] != sym["name"]:
                        actual = linked["name"] if linked else "<missing>"
                        raise RuntimeError(
                            f"{obj_path.name}: linked symbol mismatch at {func_start:#x}: "
                            f"{sym['name']} vs {actual}"
                        )
            func_ranges.sort()
            sec_bytes = obj["data"][sec["offset"]:sec["offset"] + sec["size"]]
            insns = list(md.disasm(sec_bytes, base))
            if len(insns) * 4 != len(sec_bytes):
                raise RuntimeError(f"{obj_path.name}: failed to decode all instructions in {sec['name']}")
            func_idx = 0
            for ins in insns:
                while func_idx < len(func_ranges) and ins.address >= func_ranges[func_idx][0] + func_ranges[func_idx][1]:
                    func_idx += 1
                if func_idx < len(func_ranges) and func_ranges[func_idx][0] <= ins.address < func_ranges[func_idx][0] + func_ranges[func_idx][1]:
                    func_start, _func_size, func_name = func_ranges[func_idx]
                    offset = ins.address - func_start
                else:
                    func_name = "<unattributed>"
                    offset = ins.address - base
                    unattributed += 1
                key = f"{module}|{stem}|{func_name}|{offset:x}"
                addr_to_key[ins.address] = key
                static_insns.add(key)
                module_stats[module]["insns"] += 1
                functions.add((module, stem, func_name))
                if _is_conditional_branch(ins.mnemonic):
                    target = None
                    if ins.operands and ins.operands[-1].type == ARM64_OP_IMM:
                        target = ins.operands[-1].imm
                    if target is None:
                        raise RuntimeError(f"cannot decode target of {obj_path.name} {ins.address:#x} {ins.mnemonic}")
                    branch_by_addr[ins.address] = (key, target, ins.address + 4)
                    branch_meta[key] = {
                        "module": module,
                        "object": stem,
                        "function": func_name,
                        "offset": f"{offset:x}",
                        "mnemonic": ins.mnemonic,
                        "op_str": ins.op_str,
                        "target_delta": target - ins.address,
                        "fallthrough_delta": 4,
                    }
                    module_stats[module]["branches"] += 1
            cursor = base + sec["size"]

    expected_end = linked_text["addr"] + linked_text["size"]
    if cursor != expected_end:
        raise RuntimeError(
            f"{elf_path}: object text end {cursor:#x} != linked .text end {expected_end:#x}"
        )

    return {
        "preset": manifest.get("preset"),
        "features": manifest.get("features", []),
        "payload_va": int(manifest["runtime"]["payload_va"], 16),
        "payload_bytes": manifest["runtime"]["payload_bytes"],
        "text_sha": text_sha,
        "text_bytes": text_bytes,
        "addr_to_key": addr_to_key,
        "branch_by_addr": branch_by_addr,
        "branch_meta": branch_meta,
        "static_insns": static_insns,
        "module_stats": dict(module_stats),
        "functions": len(functions),
        "unattributed": unattributed,
    }


def _run_worker(test_path: str, out_path: str) -> int:
    import unicorn
    import z502patch.builder as builder_mod

    real_uc = unicorn.Uc
    uc_hook_block = unicorn.UC_HOOK_BLOCK

    builds_by_sha = {}
    build_list = []
    static_insns = set()
    static_branches = set()
    branch_meta = {}
    tracked_ucs = []

    def register_build(result: dict) -> None:
        if not result.get("_paths"):
            return
        try:
            meta = _build_metadata(result)
        except Exception as exc:
            print(f"[coverage] metadata error for {result.get('preset')}: {exc}", file=sys.stderr)
            raise
        sha = meta["text_sha"]
        if sha not in builds_by_sha:
            builds_by_sha[sha] = meta
            static_insns.update(meta["static_insns"])
            for key, info in meta["branch_meta"].items():
                branch_meta.setdefault(key, info)
                static_branches.add(key)
        build_list.append({
            "preset": meta["preset"],
            "features": meta["features"],
            "text_sha": sha,
            "payload_bytes": meta["payload_bytes"],
        })

    original_build = builder_mod.build

    def wrapped_build(*args, **kwargs):
        result = original_build(*args, **kwargs)
        if not kwargs.get("dry_run", False):
            register_build(result)
        return result

    builder_mod.build = wrapped_build

    import subprocess as subprocess_mod

    original_subprocess_run = subprocess_mod.run

    def wrapped_subprocess_run(cmd, *args, **kwargs):
        result = original_subprocess_run(cmd, *args, **kwargs)
        if result.returncode == 0 and isinstance(cmd, (list, tuple)) and "--build" in cmd:
            text_cmd = [str(x) for x in cmd]
            if any(x.endswith("patch.py") for x in text_cmd) and "--out" in text_cmd:
                out_idx = text_cmd.index("--out")
                if out_idx + 1 < len(text_cmd):
                    out_dir = Path(text_cmd[out_idx + 1])
                    manifest_path = out_dir / "manifest.json"
                    elf_path = out_dir / "payload.elf"
                    zplugins = sorted(out_dir.glob("*.zplugin"))
                    if manifest_path.is_file() and elf_path.is_file() and zplugins:
                        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                        manifest["_paths"] = {
                            "elf": str(elf_path),
                            "zplugin": str(zplugins[0]),
                            "manifest": str(manifest_path),
                        }
                        register_build(manifest)
        return result

    subprocess_mod.run = wrapped_subprocess_run

    def find_build_for_write(address: int, data: bytes):
        if not builds_by_sha or not data:
            return None
        for meta in builds_by_sha.values():
            payload_va = meta["payload_va"]
            text_len = len(meta["text_bytes"])
            if address <= payload_va and address + len(data) >= payload_va + min(text_len, 16):
                off = payload_va - address
                if off + text_len <= len(data) and data[off:off + text_len] == meta["text_bytes"]:
                    return meta
        return None

    class TrackedUc:
        def __init__(self, arch, mode):
            self._uc = real_uc(arch, mode)
            self._build = None
            self._blocks = set()
            self._edges = set()
            self._last_block = None
            self._unknown_edges = 0
            self._uc.hook_add(uc_hook_block, self._on_block)
            tracked_ucs.append(self)

        def __getattr__(self, name):
            return getattr(self._uc, name)

        def mem_write(self, address, data):
            if self._build is None and isinstance(data, (bytes, bytearray)):
                found = find_build_for_write(address, bytes(data))
                if found is not None:
                    self._build = found
            return self._uc.mem_write(address, data)

        def emu_start(self, begin, until=1, timeout=0, count=0, *args, **kwargs):
            self._last_block = None
            return self._uc.emu_start(begin, until, timeout, count, *args, **kwargs)

        def _on_block(self, _uc, address, size, _user_data):
            self._blocks.add((address, size))
            if self._last_block is not None:
                prev_addr, prev_size = self._last_block
                self._edges.add((prev_addr, prev_size, address))
            self._last_block = (address, size)

    unicorn.Uc = TrackedUc

    ok = False
    exit_code = 0
    error = None
    try:
        runpy.run_path(test_path, run_name="__main__")
        ok = True
    except SystemExit as exc:
        if exc.code in (None, 0):
            ok = True
        else:
            exit_code = int(exc.code) if isinstance(exc.code, int) else 1
            error = f"SystemExit({exc.code})"
    except BaseException:
        import traceback
        traceback.print_exc()
        exit_code = 1
        error = "exception"

    covered_insns = set()
    covered_branches = set()
    unbound_ucs = 0
    unknown_branch_edges = 0
    uc_count = 0
    for uc in tracked_ucs:
        uc_count += 1
        meta = uc._build
        if meta is None:
            unbound_ucs += 1
            continue
        addr_to_key = meta["addr_to_key"]
        branch_by_addr = meta["branch_by_addr"]
        for start, size in uc._blocks:
            for address in range(start, start + max(size, 0), 4):
                key = addr_to_key.get(address)
                if key is not None:
                    covered_insns.add(key)
        for prev_start, prev_size, next_start in uc._edges:
            last_address = prev_start + prev_size - 4
            branch = branch_by_addr.get(last_address)
            if branch is None:
                continue
            base_key, target, fallthrough = branch
            if next_start == target:
                covered_branches.add(base_key + "|T")
            elif next_start == fallthrough:
                covered_branches.add(base_key + "|F")
            else:
                unknown_branch_edges += 1
                uc._unknown_edges += 1

    payload = {
        "test": Path(test_path).name,
        "ok": ok,
        "error": error,
        "builds": build_list,
        "static_insns": sorted(static_insns),
        "covered_insns": sorted(covered_insns),
        "static_branches": sorted(static_branches),
        "covered_branches": sorted(covered_branches),
        "branch_meta": branch_meta,
        "uc_count": uc_count,
        "unbound_ucs": unbound_ucs,
        "unknown_branch_edges": unknown_branch_edges,
    }
    Path(out_path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return exit_code if not ok else 0


def _module_kind(module: str) -> str:
    if module in SHARED_MODULES:
        return "shared"
    if module in FEATURE_MODULES:
        return "feature"
    return "aux"


def _load_results(paths: list[Path]) -> dict:
    static_insns = set()
    covered_insns = set()
    static_branches = set()
    covered_branches = set()
    branch_meta = {}
    tests = []
    builds = {}
    unbound_ucs = 0
    unknown_branch_edges = 0
    total_ucs = 0

    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        tests.append({
            "test": data["test"],
            "ok": data["ok"],
            "uc_count": data["uc_count"],
            "unbound_ucs": data["unbound_ucs"],
            "covered_insns": len(data["covered_insns"]),
            "covered_branches": len(data["covered_branches"]),
        })
        static_insns.update(data["static_insns"])
        covered_insns.update(data["covered_insns"])
        static_branches.update(data["static_branches"])
        covered_branches.update(data["covered_branches"])
        for key, info in data["branch_meta"].items():
            branch_meta.setdefault(key, info)
        for build in data["builds"]:
            builds[build["text_sha"]] = build
        unbound_ucs += data["unbound_ucs"]
        unknown_branch_edges += data["unknown_branch_edges"]
        total_ucs += data["uc_count"]

    modules = defaultdict(lambda: {
        "static_insns": set(),
        "covered_insns": set(),
        "branches": set(),
        "covered_outcomes": set(),
    })
    for key in static_insns:
        module = key.split("|", 1)[0]
        modules[module]["static_insns"].add(key)
    for key in covered_insns:
        module = key.split("|", 1)[0]
        if key in static_insns:
            modules[module]["covered_insns"].add(key)
    for key in static_branches:
        module = key.split("|", 1)[0]
        modules[module]["branches"].add(key)
    for key in covered_branches:
        base, outcome = key.rsplit("|", 1)
        if outcome in ("T", "F") and base in static_branches:
            module = base.split("|", 1)[0]
            modules[module]["covered_outcomes"].add(key)

    summary = {}
    for module, data in sorted(modules.items()):
        total_i = len(data["static_insns"])
        covered_i = len(data["covered_insns"])
        branches = data["branches"]
        covered_outcomes = data["covered_outcomes"]
        executed_br = sum(1 for b in branches if b + "|T" in covered_outcomes or b + "|F" in covered_outcomes)
        full_br = sum(1 for b in branches if b + "|T" in covered_outcomes and b + "|F" in covered_outcomes)
        missing_outcomes = []
        partial_br = []
        for b in sorted(branches):
            missing = [side for side in ("T", "F") if b + "|" + side not in covered_outcomes]
            if missing:
                if len(missing) == 1:
                    partial_br.append({"key": b, "missing": missing, "meta": branch_meta.get(b)})
                else:
                    missing_outcomes.append({"key": b, "missing": missing, "meta": branch_meta.get(b)})
        functions = defaultdict(lambda: {"static_insns": 0, "covered_insns": 0})
        for key in data["static_insns"]:
            parts = key.split("|")
            fkey = "|".join(parts[:3])
            functions[fkey]["static_insns"] += 1
            if key in data["covered_insns"]:
                functions[fkey]["covered_insns"] += 1
        uncovered_funcs = []
        for fkey, fdata in sorted(functions.items()):
            missing = fdata["static_insns"] - fdata["covered_insns"]
            if missing:
                uncovered_funcs.append({
                    "function": fkey,
                    "missing_insns": missing,
                    "total_insns": fdata["static_insns"],
                })
        uncovered_funcs.sort(key=lambda x: (-x["missing_insns"], x["function"]))

        summary[module] = {
            "kind": _module_kind(module),
            "static_insns": total_i,
            "covered_insns": covered_i,
            "insn_pct": round(covered_i * 100.0 / total_i, 2) if total_i else 100.0,
            "cond_branches": len(branches),
            "executed_branches": executed_br,
            "fully_covered_branches": full_br,
            "branch_outcomes_total": len(branches) * 2,
            "branch_outcomes_covered": len(covered_outcomes),
            "branch_outcome_pct": round(len(covered_outcomes) * 100.0 / (len(branches) * 2), 2) if branches else 100.0,
            "partial_branches": partial_br,
            "missed_branches": missing_outcomes,
            "uncovered_functions": uncovered_funcs,
        }

    totals = {
        "modules": len(summary),
        "static_insns": sum(m["static_insns"] for m in summary.values()),
        "covered_insns": sum(m["covered_insns"] for m in summary.values()),
        "cond_branches": sum(m["cond_branches"] for m in summary.values()),
        "branch_outcomes_total": sum(m["branch_outcomes_total"] for m in summary.values()),
        "branch_outcomes_covered": sum(m["branch_outcomes_covered"] for m in summary.values()),
    }
    totals["insn_pct"] = round(totals["covered_insns"] * 100.0 / totals["static_insns"], 2) if totals["static_insns"] else 100.0
    totals["branch_outcome_pct"] = round(
        totals["branch_outcomes_covered"] * 100.0 / totals["branch_outcomes_total"], 2
    ) if totals["branch_outcomes_total"] else 100.0

    return {
        "tests": tests,
        "totals": totals,
        "modules": summary,
        "builds": sorted(builds.values(), key=lambda b: (b["preset"] or "", b["text_sha"])),
        "instrumentation": {
            "uc_instances": total_ucs,
            "unbound_ucs": unbound_ucs,
            "unknown_branch_edges": unknown_branch_edges,
        },
    }


def _render_markdown(report: dict) -> str:
    lines = ["# Z50II 插件离线仿真覆盖率审计报告", ""]
    totals = report["totals"]
    lines += [
        "## 汇总",
        "",
        f"- 默认测试文件：{len(report['tests'])} 个，全部通过：{all(t['ok'] for t in report['tests'])}",
        f"- 去重后的构建指纹：{len(report['builds'])} 个",
        f"- 指令覆盖：{totals['covered_insns']} / {totals['static_insns']}（{totals['insn_pct']}%）",
        f"- 条件分支结果覆盖：{totals['branch_outcomes_covered']} / {totals['branch_outcomes_total']}（{totals['branch_outcome_pct']}%），条件分支指令 {totals['cond_branches']} 条",
        f"- Unicorn 实例：{report['instrumentation']['uc_instances']}，未绑定构建的实例：{report['instrumentation']['unbound_ucs']}，未知分支跳转：{report['instrumentation']['unknown_branch_edges']}",
        "",
        "统计口径：指令覆盖按对象文件函数偏移去重后统计；条件分支覆盖按每条条件分支的 T/F 两个结果统计；共享运行时代码单列。",
        "",
        "## 模块覆盖率",
        "",
        "| 模块 | 类型 | 指令覆盖 | 指令覆盖率 | 已执行条件分支 | 条件分支结果覆盖 | 结果覆盖率 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    order = {"feature": 0, "shared": 1, "aux": 2}
    for module, data in sorted(report["modules"].items(), key=lambda kv: (order.get(kv[1]["kind"], 9), kv[0])):
        lines.append(
            f"| {module} | {data['kind']} | {data['covered_insns']}/{data['static_insns']} | {data['insn_pct']}% | "
            f"{data['executed_branches']}/{data['cond_branches']} | "
            f"{data['branch_outcomes_covered']}/{data['branch_outcomes_total']} | {data['branch_outcome_pct']}% |"
        )
    lines += ["", "## 未完全覆盖的条件分支", ""]
    any_missing = False
    for module, data in sorted(report["modules"].items(), key=lambda kv: (order.get(kv[1]["kind"], 9), kv[0])):
        entries = []
        for item in data["missed_branches"] + data["partial_branches"]:
            meta = item.get("meta") or {}
            entries.append((item["key"], item["missing"], meta))
        if not entries:
            continue
        any_missing = True
        lines.append(f"### {module}")
        lines.append("")
        for key, missing, meta in entries[:80]:
            func = meta.get("function", "?")
            off = meta.get("offset", "?")
            mnemonic = meta.get("mnemonic", "?")
            op_str = meta.get("op_str", "")
            lines.append(f"- `{func}+0x{off}` `{mnemonic} {op_str}` 缺少结果: {', '.join(missing)}")
        if len(entries) > 80:
            lines.append(f"- 其余 {len(entries) - 80} 条见 JSON 报告")
        lines.append("")
    if not any_missing:
        lines.append("无。")
        lines.append("")
    lines += ["## 未覆盖指令较多的函数", ""]
    for module, data in sorted(report["modules"].items(), key=lambda kv: (order.get(kv[1]["kind"], 9), kv[0])):
        if not data["uncovered_functions"]:
            continue
        lines.append(f"### {module}")
        lines.append("")
        for item in data["uncovered_functions"][:8]:
            lines.append(
                f"- `{item['function']}` 未覆盖 {item['missing_insns']}/{item['total_insns']} 条指令"
            )
        if len(data["uncovered_functions"]) > 8:
            lines.append(f"- 其余 {len(data['uncovered_functions']) - 8} 个函数见 JSON 报告")
        lines.append("")
    lines += ["## 参与统计的构建指纹", "", "| 预设 | 功能数 | 载荷字节 | text sha256 前缀 |", "| --- | ---: | ---: | --- |"]
    for build in report["builds"]:
        lines.append(
            f"| {build['preset']} | {len(build['features'])} | {build['payload_bytes']} | {build['text_sha'][:12]} |"
        )
    lines += ["", "## 测试执行明细", "", "| 测试 | 通过 | Unicorn 实例 | 未绑定实例 | 覆盖指令键 | 覆盖分支结果 |", "| --- | --- | ---: | ---: | ---: | ---: |"]
    for test in report["tests"]:
        lines.append(
            f"| {test['test']} | {'是' if test['ok'] else '否'} | {test['uc_count']} | {test['unbound_ucs']} | "
            f"{test['covered_insns']} | {test['covered_branches']} |"
        )
    lines.append("")
    return "\n".join(lines)


def _run_parent(tests: list[Path], work_dir: Path, json_out: Path, report_out: Path) -> int:
    work_dir.mkdir(parents=True, exist_ok=True)
    result_paths = []
    failures = []
    for test in tests:
        result_path = work_dir / (test.stem + ".json")
        if result_path.exists():
            result_path.unlink()
        cmd = [sys.executable, str(Path(__file__).resolve()), "--worker", str(test), str(result_path)]
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
        if proc.returncode != 0:
            failures.append((test.name, proc.returncode, proc.stdout[-4000:], proc.stderr[-4000:]))
            print(f"FAIL {test.name} rc={proc.returncode}")
        else:
            result_paths.append(result_path)
            print(f"PASS {test.name}")
    if failures:
        for name, rc, out, err in failures:
            print(f"\n--- {name} rc={rc} ---\nSTDOUT:\n{out}\nSTDERR:\n{err}")
        return 1
    report = _load_results(result_paths)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(_render_markdown(report), encoding="utf-8")
    totals = report["totals"]
    print(
        f"COVERAGE OK: insns {totals['covered_insns']}/{totals['static_insns']} "
        f"({totals['insn_pct']}%), branch outcomes {totals['branch_outcomes_covered']}/"
        f"{totals['branch_outcomes_total']} ({totals['branch_outcome_pct']}%), "
        f"unbound_ucs={report['instrumentation']['unbound_ucs']}, "
        f"unknown_edges={report['instrumentation']['unknown_branch_edges']}"
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline Unicorn instruction and branch coverage audit")
    ap.add_argument("--worker", nargs=2, metavar=("TEST_PY", "OUT_JSON"), help=argparse.SUPPRESS)
    ap.add_argument("--work-dir", default=str(ROOT / "build" / "coverage_audit"))
    ap.add_argument("--json", default=str(ROOT / "build" / "coverage_audit" / "coverage.json"))
    ap.add_argument("--report", default=str(ROOT / "build" / "coverage_audit" / "coverage_report.md"))
    ap.add_argument("tests", nargs="*", help="test files to run (default: tests/test_*.py)")
    args = ap.parse_args()
    if args.worker:
        return _run_worker(args.worker[0], args.worker[1])
    tests = [Path(t) for t in args.tests] if args.tests else sorted((ROOT / "tests").glob("test_*.py"))
    return _run_parent(tests, Path(args.work_dir), Path(args.json), Path(args.report))


if __name__ == "__main__":
    raise SystemExit(main())