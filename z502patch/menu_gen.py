"""Generic data-driven native menu table & leaf sub-page generator for Z50II C1.03.

Modeled on z52-patch's menu_gen.py:
- All target-firmware UI metadata lives in firmware/z50ii_c103/menu_catalog.py.
- Features declare MenuItemSpec objects via Feature.menu_items().
- Emits build-time gen/z502_menu_gen.h (pure-RO const tables + trampolines) and
  applies checked .data descriptor/handler patches via PatchBuilder.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from firmware.z50ii_c103.menu_catalog import (
    MENU_ITEM_ID_BASE,
    MENU_SUB_DOMAINS,
    MENU_TARGET_CODES,
    MENU_TARGET_META,
    MENU_VALID_TARGETS,
)
from firmware.z50ii_c103.symbols import FW_DATA, FW_FUNCS

from .errors import BuildError
from .image import Image

if TYPE_CHECKING:
    from .builder import PatchBuilder

# Nikon EXPEED 7 dynamic text slot pool (0..299 total; 240..299 verified unused by stock Z50II)
MENU_SLOT_SUB_TITLE = 240
MENU_SLOT_SUB_OPT_BASE = 241   # 241..249: shared across leaf sub-pages (max 9 options)
MENU_MAX_OPTIONS = 9
MENU_SLOT_ITEM_BASE = 250      # 250..291: dynamically allocated by TextSlotAllocator (21 menus)
MENU_SLOT_MAX = 291            # 292=spare, 293=film_grain, 294..295=fwver, 296=gyro_gcsv, 297=face_priority, 298..299=battery_pct HUD

MENU_VALID_KINDS = ("choice", "toggle")
MENU_KIND_CODES = {
    "choice": "Z502_MENU_KIND_CHOICE",
    "toggle": "Z502_MENU_KIND_TOGGLE",
}

# Map catalog target/domain keys to C external symbol names (resolved via PROVIDE)
_ENTRY_C_SYMS = {
    "photo": "fw_ui_photo_entry",
    "video": "fw_ui_video_entry",
    "custom": "fw_ui_custom_list_entry",
    "setup": "fw_ui_setup_entry",
    "camera_sounds": "fw_ui_camera_sounds_entry",
}
_REFRESH_C_SYMS = {
    "photo": "fw_ui_photo_refresh",
    "video": "fw_ui_video_refresh",
    "custom": "fw_ui_custom_list_refresh",
    "setup": "fw_ui_setup_refresh",
    "camera_sounds": "fw_ui_camera_sounds_refresh",
}
_SUB_ENTRY_C_SYMS = {
    "photo": "fw_ui_sub_photo_entry",
    "video": "fw_ui_sub_entry",
    "custom": "fw_ui_sub_custom_entry",
    "setup": "fw_ui_sub_setup_entry",
}


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise BuildError(reason)


class TextSlotAllocator:
    """Bump allocator for Nikon's 250..293 dynamic menu text slot pool."""

    def __init__(self, start: int = MENU_SLOT_ITEM_BASE, limit: int = MENU_SLOT_MAX) -> None:
        self.start = start
        self.limit = limit
        self.cursor = start
        self.allocations: list[dict] = []

    def reserve(self, owner: str, count: int) -> int:
        _require(count > 0, f"TextSlotAllocator.reserve({owner!r}) requires count > 0")
        first = self.cursor
        last = first + count - 1
        _require(
            last <= self.limit,
            f"Dynamic text slot pool exhausted by '{owner}': need {count} at {first}..{last} (max {self.limit})",
        )
        self.cursor = last + 1
        self.allocations.append({"owner": owner, "start": first, "count": count})
        return first


def read_event_table(img: Image, at: int) -> list[tuple[int, int, int, int]]:
    """Read a 0x3F7-terminated 32-byte-per-entry Nikon menu event transition table."""
    out: list[tuple[int, int, int, int]] = []
    for i in range(120):
        r = struct.unpack("<4Q", img.read(at + i * 32, 32))
        out.append(r)
        if r[0] == FW_DATA.EVENT_TERM_CODE:
            return out
    raise BuildError(f"Unterminated event table at {at:#x}")


def read_page_rows_events(
    img: Image, rows_va: int, events_va: int, count: int
) -> tuple[list[tuple[int, ...]], list[int]]:
    rows = [struct.unpack("<11I", img.read(rows_va + i * 44, 44)) for i in range(count)]
    events = list(struct.unpack(f"<{count}Q", img.read(events_va, count * 8)))
    return rows, events


def fmt_c_row(vals: Iterable[int]) -> str:
    return "{" + ", ".join(f"{v:#x}u" for v in vals) + "}"


def emit_c_event_table(
    name: str,
    trans: list[tuple[int, int, int, int]],
    replace_handlers: dict[int, str],
) -> list[str]:
    guard_2ae = FW_FUNCS.UI_EVENT_GUARD_2AE
    out = [f"static const uint64_t {name}[{len(trans)}][4] = {{"]
    for e, h, g, f in trans:
        h_expr = f"((uint64_t)(uintptr_t)({replace_handlers[h]}))" if h in replace_handlers else f"{h:#x}ull"
        g_expr = f"{guard_2ae:#x}ull" if e == 0x2AE else f"{g:#x}ull"
        out.append(f"    {{{e:#x}ull, {h_expr}, {g_expr}, {f:#x}ull}},")
    out.append("};")
    return out


@dataclass(frozen=True)
class MenuItemSpec:
    """Declarative native Multi-Domain Menu row + leaf sub-page specification."""

    id: str
    title: str
    options: tuple[str, ...]
    get_fn: str
    pick_fn: str
    after_stock_row: int = 2
    kind: str = "choice"
    category: str = "setup"
    target: str = "camera_sounds"
    short_options: tuple[str, ...] = ()
    title_zh: str | None = None
    options_zh: tuple[str, ...] = ()
    short_options_zh: tuple[str, ...] = ()
    on_open_fn: str | None = None
    get_option_count_fn: str | None = None
    is_visible_fn: str | None = None
    get_option_label_fn: str | None = None
    get_short_label_fn: str | None = None
    on_parent_refresh_fn: str | None = None

    def __post_init__(self) -> None:
        _require(bool(self.id), "MenuItemSpec.id must not be empty")
        _require(bool(self.title), f"MenuItemSpec '{self.id}' title must not be empty")
        _require(self.kind in MENU_VALID_KINDS, f"MenuItemSpec '{self.id}' invalid kind: {self.kind!r}")
        _require(self.target in MENU_VALID_TARGETS, f"MenuItemSpec '{self.id}' invalid target: {self.target!r}")
        _require(
            1 <= len(self.options) <= MENU_MAX_OPTIONS,
            f"MenuItemSpec '{self.id}' must have 1..{MENU_MAX_OPTIONS} options",
        )
        if self.short_options:
            _require(
                len(self.short_options) == len(self.options),
                f"MenuItemSpec '{self.id}' short_options length mismatch",
            )
        if self.options_zh:
            _require(
                len(self.options_zh) == len(self.options),
                f"MenuItemSpec '{self.id}' options_zh length mismatch",
            )
        if self.short_options_zh:
            _require(
                len(self.short_options_zh) == len(self.options),
                f"MenuItemSpec '{self.id}' short_options_zh length mismatch",
            )
        if self.kind == "toggle":
            _require(len(self.options) == 2, f"MenuItemSpec '{self.id}' toggle must have 2 options")
        _require(self.get_fn.isidentifier(), f"MenuItemSpec '{self.id}' invalid get_fn")
        _require(self.pick_fn.isidentifier(), f"MenuItemSpec '{self.id}' invalid pick_fn")
        for opt_cb in (
            self.on_open_fn, self.get_option_count_fn, self.is_visible_fn, self.get_option_label_fn,
            self.get_short_label_fn, self.on_parent_refresh_fn,
        ):
            if opt_cb is not None:
                _require(opt_cb.isidentifier(), f"MenuItemSpec '{self.id}' invalid callback {opt_cb!r}")


def allocate_menu_items(
    specs: list[MenuItemSpec],
    slot_allocator: TextSlotAllocator | None = None,
) -> list[dict]:
    """Deterministically allocate globally unique item IDs (0x4B00+) and text slots (250..293)."""
    _require(len(specs) > 0, "allocate_menu_items called with no menu specs")

    alloc_pool = slot_allocator if slot_allocator is not None else TextSlotAllocator()
    seen_ids: set[str] = set()
    next_item_id = MENU_ITEM_ID_BASE
    hidden_cursor: dict[str, int] = {t: 0 for t in MENU_VALID_TARGETS}
    allocated: list[dict] = []

    for idx, spec in enumerate(specs):
        _require(spec.id not in seen_ids, f"Duplicate MenuItemSpec id: '{spec.id}'")
        seen_ids.add(spec.id)

        meta = MENU_TARGET_META[spec.target]
        _require(
            0 <= spec.after_stock_row < meta["stock_count"],
            f"Invalid after_stock_row {spec.after_stock_row} for {spec.id} "
            f"(target='{spec.target}' has {meta['stock_count']} stock rows)",
        )

        label_slot = alloc_pool.reserve(f"menu:{spec.id}", 2)
        value_slot = label_slot + 1

        reuse_pool = meta.get("reuse_hidden_items", ())
        r_idx = hidden_cursor[spec.target]
        reused_stock_row: int | None = None
        if r_idx < len(reuse_pool):
            reused_stock_row, parent_id = reuse_pool[r_idx]
            hidden_cursor[spec.target] = r_idx + 1
            opt_base = next_item_id
            next_item_id = opt_base + len(spec.options)
        else:
            parent_id = next_item_id
            opt_base = parent_id + 1
            next_item_id = opt_base + len(spec.options)

        short_opts = list(spec.short_options) if spec.short_options else list(spec.options)
        opts_zh = list(spec.options_zh) if spec.options_zh else []
        sopts_zh = list(spec.short_options_zh) if spec.short_options_zh else []
        allocated.append(
            {
                "index": idx,
                "id": spec.id,
                "title": spec.title,
                "title_zh": spec.title_zh,
                "kind": spec.kind,
                "category": spec.category,
                "target": spec.target,
                "sub_domain": meta["sub_domain"],
                "options": list(spec.options),
                "options_zh": opts_zh,
                "short_options": short_opts,
                "short_options_zh": sopts_zh,
                "after_stock_row": spec.after_stock_row,
                "reused_stock_row": reused_stock_row,
                "parent_item_id": parent_id,
                "opt_item_base": opt_base,
                "label_slot": label_slot,
                "value_slot": value_slot,
                "get_fn": spec.get_fn,
                "pick_fn": spec.pick_fn,
                "on_open_fn": spec.on_open_fn,
                "get_option_count_fn": spec.get_option_count_fn,
                "is_visible_fn": spec.is_visible_fn,
                "get_option_label_fn": spec.get_option_label_fn,
                "get_short_label_fn": spec.get_short_label_fn,
                "on_parent_refresh_fn": spec.on_parent_refresh_fn,
            }
        )
    return allocated


def active_sub_domains(specs: Iterable[MenuItemSpec]) -> list[str]:
    seen: list[str] = []
    for spec in specs:
        dom = MENU_TARGET_META[spec.target]["sub_domain"]
        if dom not in seen:
            seen.append(dom)
    return seen


def generate_menu_tables_header(
    img: Image,
    specs: list[MenuItemSpec],
    out_path: Path,
    slot_allocator: TextSlotAllocator | None = None,
) -> list[dict]:
    """Extract stock menu tables from EG and emit build-time gen/z502_menu_gen.h."""
    _require(len(specs) > 0, "generate_menu_tables_header called with no menu specs")

    # Validate canonical clean leaf sub-page 0x114
    _require(img.u64(FW_DATA.SUB_ELEMENTS_VA) == FW_DATA.STOCK_SUB_ELEMENTS, "Unexpected SUB_ELEMENTS")
    _require(img.u64(FW_DATA.SUB_ITEMS_VA) == FW_DATA.STOCK_SUB_ITEMS, "Unexpected SUB_ITEMS")
    _require(img.u64(FW_DATA.SUB_EVENTS_VA) == FW_DATA.STOCK_SUB_EVENTS, "Unexpected SUB_EVENTS")
    _require(img.u16(FW_DATA.SUB_COUNT_VA) == FW_DATA.STOCK_SUB_COUNT, "Unexpected SUB_COUNT")
    _require(img.u64(FW_DATA.SUB_ENTRY_PTR_VA) == FW_FUNCS.UI_SUB_ENTRY, "Unexpected SUB_ENTRY")

    elements = [struct.unpack("<17I", img.read(FW_DATA.STOCK_SUB_ELEMENTS + i * 68, 68)) for i in range(4)]
    _require(sum(1 for e in elements if e[1] == 1) == 1, "Expected exactly 1 title element in SUB_ELEMENTS")
    sub_item0 = struct.unpack("<11I", img.read(FW_DATA.STOCK_SUB_ITEMS, 44))

    allocated = allocate_menu_items(specs, slot_allocator=slot_allocator)

    by_target: dict[str, list[dict]] = {t: [] for t in MENU_VALID_TARGETS}
    for item in allocated:
        by_target[item["target"]].append(item)

    used_domains = active_sub_domains(specs)

    target_stock_tables: dict[str, tuple[list[tuple[int, ...]], list[int], list[tuple[int, int, int, int]]]] = {}
    for target in MENU_VALID_TARGETS:
        if not by_target[target]:
            continue
        meta = MENU_TARGET_META[target]
        _require(img.u64(meta["rows_ptr_va"]) == meta["stock_rows"], f"Unexpected {target} ROWS pointer")
        _require(img.u64(meta["events_ptr_va"]) == meta["stock_events"], f"Unexpected {target} EVENTS pointer")
        _require(img.u16(meta["count_va"]) == meta["stock_count"], f"Unexpected {target} COUNT")
        _require(img.u64(meta["entry_ptr_va"]) == meta["fw_entry_va"], f"Unexpected {target} ENTRY handler")
        _require(img.u64(meta["refresh_ptr_va"]) == meta["fw_refresh_va"], f"Unexpected {target} REFRESH handler")

        t_rows, t_events = read_page_rows_events(
            img, meta["stock_rows"], meta["stock_events"], meta["stock_count"]
        )
        tpl_idx = meta["tpl_row_idx"]
        tpl_trans = read_event_table(img, t_events[tpl_idx])
        tpl_open_page = meta["tpl_open_page"]
        _require(
            any(r[3] == tpl_open_page for r in tpl_trans),
            f"Template row {tpl_idx} in {target} has no transitions to {tpl_open_page:#x}",
        )
        target_stock_tables[target] = (t_rows, t_events, tpl_trans)

    for dom in used_domains:
        dm = MENU_SUB_DOMAINS[dom]
        _require(img.u64(dm["entry_ptr_va"]) == dm["fw_entry_va"], f"Unexpected {dom} sub-page entry handler")

    sub_ev0 = img.u64(FW_DATA.STOCK_SUB_EVENTS)
    canonical_sub_tr = read_event_table(img, sub_ev0)
    canonical_ok_fn = FW_FUNCS.UI_SUB_OK
    _require(
        any(r[0] == FW_DATA.OK_EVENT_CODE and r[1] == canonical_ok_fn for r in canonical_sub_tr),
        f"Expected stock OK handler {canonical_ok_fn:#x} on canonical sub-page 0x114",
    )

    guard_2ae = FW_FUNCS.UI_EVENT_GUARD_2AE
    parent_guard = FW_FUNCS.UI_PARENT_GUARD

    def fmt_parent_trans(
        tpl_trans: list[tuple[int, int, int, int]],
        tpl_open_page: int,
        target_sub_page: int,
        open_fn: str,
        g0: str,
        gp: str,
    ) -> list[str]:
        out = []
        for e, h, g, f in tpl_trans:
            is_open = (f == tpl_open_page)
            h_expr = f"Z502_FN({open_fn})" if is_open else f"{h:#x}ull"
            f_val = target_sub_page if is_open else f
            if e == 0x2AE:
                g_expr = f"{guard_2ae:#x}ull"
            elif is_open:
                g_expr = gp if g else g0
            else:
                g_expr = f"{g:#x}ull"
            out.append(f"    {{{e:#x}ull, {h_expr}, {g_expr}, {f_val:#x}ull}},")
        return out

    lines: list[str] = [
        "/* Auto-generated at build time from stock eg2295_0103d0.bi. Do not edit. */",
        "#ifndef Z502_MENU_GEN_H",
        "#define Z502_MENU_GEN_H",
        "",
        f"#define Z502_MENU_ITEM_COUNT      {len(allocated)}u",
        f"#define Z502_SLOT_SUB_TITLE       {MENU_SLOT_SUB_TITLE}u",
        f"#define Z502_SLOT_SUB_OPT_BASE    {MENU_SLOT_SUB_OPT_BASE}u",
        f"#define Z502_MENU_SLOT_FONT_FIRST {MENU_SLOT_SUB_TITLE}u",
        f"#define Z502_MENU_SLOT_FONT_LAST  {MENU_SLOT_MAX}u",
    ]
    for target in MENU_VALID_TARGETS:
        meta = MENU_TARGET_META[target]
        has_t = 1 if by_target[target] else 0
        reused_cnt = sum(1 for it in by_target[target] if it["reused_stock_row"] is not None)
        total_t = meta["stock_count"] + len(by_target[target]) - reused_cnt
        lines.append(f"#define {meta['has_macro']:<28} {has_t}u")
        lines.append(f"#define {meta['total_macro']:<28} {total_t}u")

    lines.extend(["", "/* Feature menu callbacks */"])
    declared_cbs: set[str] = set()
    for item in allocated:
        if item["get_fn"] not in declared_cbs:
            declared_cbs.add(item["get_fn"])
            lines.append(f"extern uint32_t    {item['get_fn']}(void);")
        if item["pick_fn"] not in declared_cbs:
            declared_cbs.add(item["pick_fn"])
            lines.append(f"extern void        {item['pick_fn']}(uint32_t idx);")
        if item["on_open_fn"] and item["on_open_fn"] not in declared_cbs:
            declared_cbs.add(item["on_open_fn"])
            lines.append(f"extern void        {item['on_open_fn']}(void);")
        if item["get_option_count_fn"] and item["get_option_count_fn"] not in declared_cbs:
            declared_cbs.add(item["get_option_count_fn"])
            lines.append(f"extern uint32_t    {item['get_option_count_fn']}(void);")
        if item["is_visible_fn"] and item["is_visible_fn"] not in declared_cbs:
            declared_cbs.add(item["is_visible_fn"])
            lines.append(f"extern uint32_t    {item['is_visible_fn']}(void);")
        if item["get_option_label_fn"] and item["get_option_label_fn"] not in declared_cbs:
            declared_cbs.add(item["get_option_label_fn"])
            lines.append(f"extern const char *{item['get_option_label_fn']}(uint32_t idx);")
        if item["get_short_label_fn"] and item["get_short_label_fn"] not in declared_cbs:
            declared_cbs.add(item["get_short_label_fn"])
            lines.append(f"extern const char *{item['get_short_label_fn']}(uint32_t idx);")
        if item["on_parent_refresh_fn"] and item["on_parent_refresh_fn"] not in declared_cbs:
            declared_cbs.add(item["on_parent_refresh_fn"])
            lines.append(f"extern void        {item['on_parent_refresh_fn']}(void *window);")

    lines.extend(["", "/* Per-item open trampoline declarations */"])
    for item in allocated:
        lines.append(f"static void z502_menu_open_item_{item['index']}(struct z502_nav *n);")

    lines.extend(["", "/* Parent transition tables (strictly domain-isolated) */"])
    for target in MENU_VALID_TARGETS:
        if not by_target[target]:
            continue
        meta = MENU_TARGET_META[target]
        if meta.get("restore_stock_sub_row") is not None:
            _, _, tpl_trans = target_stock_tables[target]
            dm = MENU_SUB_DOMAINS[meta["sub_domain"]]
            lines.extend([
                f"static const uint64_t z502_menu_trans_stock_{target}[{len(tpl_trans)}][4] = {{",
                *fmt_parent_trans(
                    tpl_trans,
                    meta["tpl_open_page"],
                    dm["page_id"],
                    "z502_menu_restore_stock_sub",
                    "0ull",
                    f"{parent_guard:#x}ull",
                ),
                "};",
            ])

    for item in allocated:
        idx = item["index"]
        target = item["target"]
        meta = MENU_TARGET_META[target]
        dm = MENU_SUB_DOMAINS[item["sub_domain"]]
        _, _, tpl_trans = target_stock_tables[target]
        lines.extend([
            f"static const uint64_t z502_menu_trans_item_{idx}[{len(tpl_trans)}][4] = {{",
            *fmt_parent_trans(
                tpl_trans,
                meta["tpl_open_page"],
                dm["page_id"],
                f"z502_menu_open_item_{idx}",
                "Z502_FN(z502_menu_guard_custom)",
                "Z502_FN(z502_menu_guard_parent)",
            ),
            "};",
        ])

    for target in MENU_VALID_TARGETS:
        t_items = by_target[target]
        if not t_items:
            continue
        meta = MENU_TARGET_META[target]
        t_rows, t_events, _ = target_stock_tables[target]
        row_tpl = t_rows[meta["tpl_row_idx"]]
        r10 = meta.get("force_r10", row_tpl[10])
        restore_row = meta.get("restore_stock_sub_row")
        consumed_rows = {it["reused_stock_row"] for it in t_items if it["reused_stock_row"] is not None}
        total_rows = meta["stock_count"] + len(t_items) - len(consumed_rows)

        inserts_after: dict[int, list[dict]] = {}
        for item in t_items:
            inserts_after.setdefault(item["after_stock_row"], []).append(item)

        lines.extend([
            "",
            f"/* Expanded {total_rows}-row {meta['label']} table */",
            f"__attribute__((used)) const uint32_t {meta['rows_sym']}[{total_rows}][11] = {{",
        ])
        for i, r in enumerate(t_rows):
            if i not in consumed_rows:
                lines.append(f"    {fmt_c_row(r)}, /* stock {i} */")
            for item in inserts_after.get(i, ()):
                custom_row = (
                    item["label_slot"],
                    0xFFFF,
                    0xFFFF,
                    row_tpl[3],
                    row_tpl[4] | 0x200 | 0x0D,  # dynamic label slot + right-column value widget
                    item["value_slot"],
                    item["parent_item_id"],
                    row_tpl[7],
                    row_tpl[8],
                    row_tpl[9],
                    r10,
                )
                lines.append(f"    {fmt_c_row(custom_row)}, /* custom: {item['id']} */")
        lines.append("};")
        lines.append(f'_Static_assert(sizeof({meta["rows_sym"]}) == {total_rows}u * 44u, "{target} row table size");')

        lines.extend([
            "",
            f"/* Expanded {total_rows}-entry {meta['label']} event-table pointer array */",
            f"__attribute__((used)) const uint64_t {meta['events_sym']}[{total_rows}] = {{",
        ])
        for i, ev in enumerate(t_events):
            if i not in consumed_rows:
                if restore_row is not None and i == restore_row:
                    lines.append(f"    Z502_FN(z502_menu_trans_stock_{target}), /* stock {i} */")
                else:
                    lines.append(f"    {ev:#x}ull, /* stock {i} */")
            for item in inserts_after.get(i, ()):
                lines.append(f"    Z502_FN(z502_menu_trans_item_{item['index']}), /* custom: {item['id']} */")
        lines.append("};")

    lines.extend([
        "",
        "/* Canonical leaf sub-page OK transition table (0x2b2/0x2b7/0x2da -> z502_menu_pick_custom -> 0x6cf) */",
        *emit_c_event_table("z502_menu_ok_trans", canonical_sub_tr, {canonical_ok_fn: "z502_menu_pick_custom"}),
        "",
        "/* Shared clean leaf sub-page visual elements (title bound to Z502_SLOT_SUB_TITLE) */",
        "static const uint32_t z502_menu_sub_elements[4][17] = {",
    ])
    for e in elements:
        patched = (MENU_SLOT_SUB_TITLE if e[1] == 1 else e[0], 2 if e[1] == 1 else e[1], *e[2:])
        lines.append(f"    {fmt_c_row(patched)},")
    lines.append("};")

    for item in allocated:
        idx = item["index"]
        n_opt = len(item["options"])
        lines.append("")
        lines.append(
            f"/* Custom item {idx}: {item['id']} "
            f"(target={item['target']}, domain={item['sub_domain']}, kind={item['kind']}) */"
        )
        lines.append(f"static const uint32_t z502_menu_items_item_{idx}[{n_opt}][11] = {{")
        for oi in range(n_opt):
            opt_row = (
                MENU_SLOT_SUB_OPT_BASE + oi,
                sub_item0[1],
                sub_item0[2],
                sub_item0[3],
                sub_item0[4] | 0x200,
                sub_item0[5],
                item["opt_item_base"] + oi,
                sub_item0[7],
                sub_item0[8],
                sub_item0[9],
                sub_item0[10],
            )
            lines.append(f"    {fmt_c_row(opt_row)},")
        lines.append("};")
        lines.append(f"static const uint64_t z502_menu_events_item_{idx}[{n_opt}] = {{")
        for _ in range(n_opt):
            lines.append("    Z502_FN(z502_menu_ok_trans),")
        lines.append("};")
        lines.append(f"static const char *const z502_menu_opt_labels_{idx}[{n_opt}] = {{")
        for opt in item["options"]:
            lines.append(f"    {json.dumps(opt)},")
        lines.append("};")
        lines.append(f"static const char *const z502_menu_short_labels_{idx}[{n_opt}] = {{")
        for sopt in item["short_options"]:
            lines.append(f"    {json.dumps(sopt)},")
        lines.append("};")
        if item["options_zh"]:
            lines.append(f"static const char *const z502_menu_opt_labels_zh_{idx}[{n_opt}] = {{")
            for opt in item["options_zh"]:
                lines.append(f"    {json.dumps(opt, ensure_ascii=False)},")
            lines.append("};")
        if item["short_options_zh"]:
            lines.append(f"static const char *const z502_menu_short_labels_zh_{idx}[{n_opt}] = {{")
            for sopt in item["short_options_zh"]:
                lines.append(f"    {json.dumps(sopt, ensure_ascii=False)},")
            lines.append("};")

    lines.extend([
        "",
        "/* Master descriptor table for all registered custom menu items */",
        f"static const z502_menu_item_desc_t k_z502_menu_items[{len(allocated)}] = {{",
    ])
    for item in allocated:
        idx = item["index"]
        title_zh_expr = json.dumps(item["title_zh"], ensure_ascii=False) if item["title_zh"] else "NULL"
        opts_zh_expr = f"z502_menu_opt_labels_zh_{idx}" if item["options_zh"] else "NULL"
        sopts_zh_expr = f"z502_menu_short_labels_zh_{idx}" if item["short_options_zh"] else "NULL"
        lines.extend([
            "    {",
            f"        .title             = {json.dumps(item['title'])},",
            f"        .title_zh          = {title_zh_expr},",
            f"        .options           = z502_menu_opt_labels_{idx},",
            f"        .options_zh        = {opts_zh_expr},",
            f"        .short_options     = z502_menu_short_labels_{idx},",
            f"        .short_options_zh  = {sopts_zh_expr},",
            f"        .option_count      = {len(item['options'])}u,",
            f"        .kind              = {MENU_KIND_CODES[item['kind']]},",
            f"        .target            = {MENU_TARGET_CODES[item['target']]},",
            f"        .sub_domain        = {MENU_SUB_DOMAINS[item['sub_domain']]['code']},",
            f"        .parent_item_id    = {item['parent_item_id']}u,",
            f"        .opt_item_base     = {item['opt_item_base']}u,",
            f"        .label_slot        = {item['label_slot']}u,",
            f"        .value_slot        = {item['value_slot']}u,",
            f"        .sub_items         = z502_menu_items_item_{idx},",
            f"        .sub_events        = z502_menu_events_item_{idx},",
            f"        .get_value         = {item['get_fn']},",
            f"        .on_pick           = {item['pick_fn']},",
            f"        .on_open           = {item['on_open_fn'] or 'NULL'},",
            f"        .get_option_count  = {item['get_option_count_fn'] or 'NULL'},",
            f"        .is_visible        = {item['is_visible_fn'] or 'NULL'},",
            f"        .get_option_label  = {item['get_option_label_fn'] or 'NULL'},",
            f"        .get_short_label   = {item['get_short_label_fn'] or 'NULL'},",
            f"        .on_parent_refresh = {item['on_parent_refresh_fn'] or 'NULL'},",
            "    },",
        ])
    lines.append("};")
    lines.append("")

    lines.append("/* Active parent menu entry/refresh trampolines */")
    for target in MENU_VALID_TARGETS:
        if not by_target[target]:
            continue
        meta = MENU_TARGET_META[target]
        t_macro = MENU_TARGET_CODES[target]
        unhide_flag = 1 if meta.get("unhide_custom_on_entry") else 0
        lines.append(
            f"__attribute__((used)) uint64_t {meta['hook_entry_sym']}(void *window) "
            f"{{ return z502_menu_parent_entry(window, {t_macro}, {_ENTRY_C_SYMS[target]}, {unhide_flag}u); }}"
        )
        lines.append(
            f"__attribute__((used)) uint64_t {meta['hook_refresh_sym']}(void *window) "
            f"{{ return z502_menu_parent_refresh(window, {t_macro}, {_REFRESH_C_SYMS[target]}); }}"
        )

    lines.append("")
    lines.append("/* Active domain leaf sub-page entry trampolines */")
    for dom in used_domains:
        dm = MENU_SUB_DOMAINS[dom]
        lines.append(
            f"__attribute__((used)) uint64_t {dm['hook_entry_sym']}(void *window) "
            f"{{ return z502_menu_sub_entry_domain(window, {dm['code']}, {_SUB_ENTRY_C_SYMS[dom]}); }}"
        )

    lines.append("")
    for item in allocated:
        idx = item["index"]
        lines.append(
            f"static void z502_menu_open_item_{idx}(struct z502_nav *n) "
            f"{{ (void)n; z502_menu_open_custom({idx}u); }}"
        )
    lines.append("")
    lines.append("#endif /* Z502_MENU_GEN_H */")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return allocated


def apply_menu_hooks(
    pbuild: PatchBuilder,
    symbols: dict[str, int],
    menu_specs: list[MenuItemSpec],
    allowed: list[tuple[int, int]],
    data_patches: list[dict],
) -> None:
    """Install checked .data menu descriptor & handler patches for all active targets & domains."""
    if not menu_specs:
        return
    counts_by_target = {t: 0 for t in MENU_VALID_TARGETS}
    for spec in menu_specs:
        counts_by_target[spec.target] += 1

    for target in MENU_VALID_TARGETS:
        added = counts_by_target[target]
        if added == 0:
            continue
        meta = MENU_TARGET_META[target]
        reused = min(added, len(meta.get("reuse_hidden_items", ())))
        total_rows = meta["stock_count"] + added - reused

        for va, new_val, expected_val, desc in (
            (meta["rows_ptr_va"], symbols[meta["rows_sym"]], meta["stock_rows"],
             f"{target} rows ptr -> {meta['rows_sym']} ({total_rows} rows)"),
            (meta["events_ptr_va"], symbols[meta["events_sym"]], meta["stock_events"],
             f"{target} events ptr -> {meta['events_sym']} ({total_rows} rows)"),
            (meta["entry_ptr_va"], symbols[meta["hook_entry_sym"]], meta["fw_entry_va"],
             f"{target} entry -> {meta['hook_entry_sym']}"),
            (meta["refresh_ptr_va"], symbols[meta["hook_refresh_sym"]], meta["fw_refresh_va"],
             f"{target} refresh -> {meta['hook_refresh_sym']}"),
        ):
            data_patches.append(pbuild.put_u64(va, new_val, desc, expected=expected_val))
            allowed.append((va, 8))

        if total_rows != meta["stock_count"]:
            data_patches.append(
                pbuild.put_u16(
                    meta["count_va"],
                    total_rows,
                    f"{target} row count {meta['stock_count']} -> {total_rows}",
                    expected=meta["stock_count"],
                )
            )
            allowed.append((meta["count_va"], 2))

    for dom in active_sub_domains(menu_specs):
        dm = MENU_SUB_DOMAINS[dom]
        data_patches.append(
            pbuild.put_u64(
                dm["entry_ptr_va"],
                symbols[dm["hook_entry_sym"]],
                f"{dom} leaf sub-page {dm['page_id']:#x} entry -> {dm['hook_entry_sym']}",
                expected=dm["fw_entry_va"],
            )
        )
        allowed.append((dm["entry_ptr_va"], 8))
