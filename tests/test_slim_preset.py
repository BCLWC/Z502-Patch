#!/usr/bin/env python3
"""Unicorn & structure smoke tests for the `slim` preset payload.

The single-preset tests build `shutter_sound` / `ai_models` / `battery_pct`,
and the full-feature tests build `combo`; none of them execute the exact
`slim` artifact.  `slim` is the only preset where `battery_pct` links against
two absent display hooks (weak undefined symbols -> zero GOT slots) and where
seven features share the 204-byte TEXT_INIT block 0xC0..0xC3 at once.

What is verified here:
  * `slim` build shape: feature list, pure-RO sections, hook count, menu ids,
    zplugin replay and payload budget.
  * ELF contract: the only undefined symbols are the two weak display hooks,
    their 16-byte .got slots are zero, and every load of a zero slot is
    cbz-guarded with the call relaxed to `bl .+4`.
  * Unicorn run of the exact slim payload: `z502_battery_pct_draw` formats
    and draws with both weak targets resolving to 0 (page 0 stays unmapped)
    and leaves 0xC0..0xC3 untouched.
  * Seven-module coexistence on the real slim dispatcher: one boot_clear and
    one periodic tick drive gate, shutter_sound, force_es, high_speed_raw and ai_models
    together; defaults hold (Stock / RAW OFF / Stock-only AI menu), shutter
    Z8 A apply/restore works, persist Word1 bit fields of shutter and
    high_speed_raw do not clobber each other, and a battery draw while the
    shutter PCM is live leaves the shared state block byte-identical.
"""
from __future__ import annotations

import hashlib
import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs  # noqa: E402
from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM  # noqa: E402
from unicorn import UC_HOOK_CODE  # noqa: E402
from unicorn import arm64_const as R  # noqa: E402

from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402
import test_shutter_sound as tss  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000

STYLE_WORDS_VA = 0x0A034015F8
SLOT_298_BUF_VA = 0x0A0340D442
HUD_TEXT_DRAW_VA = 0x4042B620
BATT_MV_VA = 0x0A03CAF3EC
IPU_GLOBALS_BASE = 0x0A02F98000
AI_BLOCK_BYTES = 204

EXPECTED_FEATURES = [
    "gate", "fwver", "shutter_sound", "force_es", "high_speed_raw", "battery_pct", "ai_models",
]
EXPECTED_MENUS = [
    "shutter_sound", "shutter_sd_more", "shutter_volume", "force_es",
    "high_speed_raw", "high_speed_raw_burst",
    "battery_pct",
    "ai_bird", "ai_other",
]
WEAK_SYMS = {"z502_lens_hud_refresh", "z502_frame_guides_draw"}
PCM_OFFSET = 0x2700
PCM_BYTES = 7680
CRC_Z8A = 0x2F71A739
HIGH_SPEED_RAW_BITS = (0x1 << 11) | (0x1 << 12)


def _parse_elf(data: bytes):
    assert data[:4] == b"\x7fELF" and data[4] == 2 and data[5] == 1, "not ELF64 LE"
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    shoff = struct.unpack_from("<Q", data, 0x28)[0]
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x3A)
    raw = [
        struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * shentsize)
        for i in range(shnum)
    ]
    shstr = data[raw[shstrndx][4]:raw[shstrndx][4] + raw[shstrndx][5]]

    def name(off: int) -> str:
        return shstr[off:shstr.find(b"\0", off)].decode()

    secs = {}
    for s in raw:
        secs[name(s[0])] = {
            "type": s[1], "addr": s[3], "offset": s[4], "size": s[5], "entsize": s[9],
        }
    syms = []
    sym_idx = next((i for i, s in enumerate(raw) if name(s[0]) == ".symtab"), None)
    if sym_idx is not None:
        st = raw[sym_idx]
        str_sec = raw[st[6]]
        strtab = data[str_sec[4]:str_sec[4] + str_sec[5]]
        for i in range(st[5] // st[9]):
            st_name, st_info, _other, st_shndx, st_value, _size = struct.unpack_from(
                "<IBBHQQ", data, st[4] + i * st[9]
            )
            syms.append({
                "name": strtab[st_name:strtab.find(b"\0", st_name)].decode(),
                "info": st_info,
                "shndx": st_shndx,
                "value": st_value,
            })
    return e_type, e_machine, secs, syms


def _extend_env(env: dict):
    """Map the extra firmware RAM / vendor pages that slim's battery_pct and
    ai_models tick touch, and stub the HUD text draw vendor call."""
    uc = env["uc"]
    state_page = tss.STATE_VA & ~0xFFF
    uc.mem_map(0x0A03401000, state_page - 0x0A03401000)      # STYLE_WORDS
    uc.mem_map(state_page + 0x1000, 0xA000)                   # SLOT_298_BUF, HUD theme/warm flags
    uc.mem_map(0x0A03CAF000, 0x1000)                          # BATT_MV_VA
    uc.mem_map(IPU_GLOBALS_BASE, 0x5000)                      # IPU load_cnt=0 -> ai tick early return
    uc.mem_map(0x4042B000, 0x1000)
    uc.mem_write(HUD_TEXT_DRAW_VA, bytes.fromhex("c0035fd6"))
    uc.mem_write(STYLE_WORDS_VA + 0x12A * 24 + 8, struct.pack("<Q", SLOT_298_BUF_VA))

    draws: list[tuple[int, int, int, str, int]] = []

    def on_draw(u, addr, _size, _ud):
        if addr != HUD_TEXT_DRAW_VA:
            return
        grp = u.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF
        vid = u.reg_read(R.UC_ARM64_REG_X1) & 0xFFFFFFFF
        idx = u.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
        txt = tss._read_cstr(u, u.reg_read(R.UC_ARM64_REG_X3))
        col = u.reg_read(R.UC_ARM64_REG_X4) & 0xFFFFFFFF
        draws.append((grp, vid, idx, txt, col))
        u.reg_write(R.UC_ARM64_REG_PC, u.reg_read(R.UC_ARM64_REG_LR))

    uc.hook_add(UC_HOOK_CODE, on_draw, begin=HUD_TEXT_DRAW_VA, end=HUD_TEXT_DRAW_VA + 4)
    return draws


def _make_call(uc):
    def call(fn_va: int, *args: int, limit: int = 5_000_000) -> int:
        uc.reg_write(R.UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(R.UC_ARM64_REG_LR, STOP)
        for i, val in enumerate(args):
            uc.reg_write(R.UC_ARM64_REG_X0 + i, val)
        uc.emu_start(fn_va, STOP, count=limit)
        assert uc.reg_read(R.UC_ARM64_REG_PC) == STOP, f"did not reach STOP from {fn_va:#x}"
        return uc.reg_read(R.UC_ARM64_REG_X0)

    return call


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="slim", out_dir=Path(td), dry_run=False)
        elf_bytes = Path(manifest["_paths"]["elf"]).read_bytes()
        zbytes = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(zbytes, stock)

    assert manifest["features"] == EXPECTED_FEATURES, manifest["features"]
    assert parse_sections(elf_bytes, wanted=(".data", ".bss")) == [], "slim payload must be pure-RO"
    assert manifest["verification"]["ok"] is True
    assert len(manifest["hooks"]) == 19, len(manifest["hooks"])
    assert [m["id"] for m in manifest["menu_items"]] == EXPECTED_MENUS
    assert manifest["runtime"]["payload_bytes"] <= 261888
    assert hashlib.sha256(candidate).hexdigest() == manifest["zplugin"]["result_sha256"]
    print(
        f"PASS build: slim {len(manifest['features'])} features, payload "
        f"{manifest['runtime']['payload_bytes']} B, {len(manifest['hooks'])} hooks, "
        f"{len(manifest['menu_items'])} menus, pure-RO, zplugin replay OK"
    )

    e_type, e_machine, secs, syms = _parse_elf(elf_bytes)
    assert e_type == 2 and e_machine == 183
    undef = [s for s in syms if s["shndx"] == 0 and s["name"]]
    undef_weak = {s["name"] for s in undef if (s["info"] >> 4) == 2}
    undef_other = [s["name"] for s in undef if (s["info"] >> 4) != 2]
    assert undef_other == [], undef_other
    assert undef_weak == WEAK_SYMS, undef_weak

    gsec = secs[".got"]
    got_bytes = elf_bytes[gsec["offset"]:gsec["offset"] + gsec["size"]]
    assert gsec["size"] == 16 and got_bytes == b"\x00" * 16, got_bytes.hex()

    tsec = secs[".text"]
    t0, tend = tsec["addr"], tsec["addr"] + tsec["size"]
    code = elf_bytes[tsec["offset"]:tsec["offset"] + tsec["size"]]
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    insns = list(md.disasm(code, t0))
    assert len(insns) * 4 == len(code)
    relaxed = [ins.address for ins in insns
               if ins.mnemonic == "bl" and ins.operands[0].imm == ins.address + 4]
    zero_va = {gsec["addr"] + i * 8 for i in range(gsec["size"] // 8)}
    assert len(relaxed) == len(zero_va) == 2, [hex(a) for a in relaxed]
    guarded = 0
    reg_page: dict[int, int] = {}
    for i, ins in enumerate(insns):
        if ins.mnemonic == "adrp" and ins.operands[1].type == ARM64_OP_IMM:
            reg_page[ins.operands[0].reg] = ins.operands[1].imm
            continue
        if (ins.mnemonic == "ldr" and ins.operands[1].type == ARM64_OP_MEM
                and ins.operands[1].mem.base in reg_page):
            va = reg_page[ins.operands[1].mem.base] + ins.operands[1].mem.disp
            if va in zero_va:
                nxt = insns[i + 1]
                dst = ins.operands[0].reg
                assert nxt.mnemonic == "cbz" and nxt.operands[0].reg == dst, hex(ins.address)
                body = insns[i + 2:i + 8]
                assert any(b.mnemonic == "bl" and b.operands[0].imm == b.address + 4
                           for b in body), hex(ins.address)
                guarded += 1
    assert guarded == 2, guarded
    print(
        "PASS got-guard: undefined weak = 2 display hooks, .got 16 B all zero, "
        "both load sites cbz-guarded + relaxed bl .+4"
    )

    syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}
    env = tss.make_env(candidate, manifest)
    uc = env["uc"]
    draws = _extend_env(env)
    call = _make_call(uc)

    assert all(lo > 0 for lo, _hi, _perm in uc.mem_regions()), "page 0 must stay unmapped"
    assert bytes(uc.mem_read(gsec["addr"], 16)) == b"\x00" * 16

    # battery_pct weak-null path: both GOT slots are zero, no jump to NULL, state untouched
    sentinel = bytes((i * 37 + 11) & 0xFF for i in range(AI_BLOCK_BYTES))
    uc.mem_write(tss.STATE_VA, sentinel)
    uc.mem_write(BATT_MV_VA, struct.pack("<I", 8200))
    uc.mem_write(SLOT_298_BUF_VA, b"\x00" * 51)
    call(syms["z502_battery_pct_draw"], 0x15)
    assert draws[-1] == (0xC, 0x15, 2, "100%", 0x3A), draws[-1]
    assert bytes(uc.mem_read(tss.STATE_VA, AI_BLOCK_BYTES)) == sentinel
    uc.mem_write(BATT_MV_VA, struct.pack("<I", 7700))
    uc.mem_write(SLOT_298_BUF_VA, b"\x00" * 51)
    call(syms["z502_battery_pct_draw"], 0x15)
    assert draws[-1] == (0xC, 0x15, 2, " 70%", 0x3A), draws[-1]
    print("PASS weak-null: battery_pct draws 100% / 70% with NULL display hooks, 0xC0..0xC3 untouched")

    # Cold boot: boot_clear wipes 204 B, one slim dispatcher tick initialises every module
    env["boot_clear"]()
    assert bytes(uc.mem_read(tss.STATE_VA, AI_BLOCK_BYTES)) == b"\x00" * AI_BLOCK_BYTES
    env["tick"](1)
    anc = env["anchor"]()
    assert anc["magic"] == 0x5A353053 and anc["ver"] == 3 and anc["err"] == 0, anc
    assert anc["mode"] == 0 and anc["applied"] == 0 and anc["ram_va"] == 0, anc
    assert env["alloc_calls"] == []
    sl = env["slots"]()
    assert sl[6] == (tss.STOCK_SLOT7_PTR, tss.STOCK_SLOT7_LEN), sl[6]
    assert all(sl[i] == (0, 0) for i in range(8) if i != 6), sl
    assert (env["r32"](tss.EN_VA), env["r32"](tss.TYPE_VA), env["r32"](tss.VOL_VA)) == (0, 2, 0)
    assert call(syms["z502_high_speed_raw_menu_get"]) == 0, "high-speed RAW default must be OFF"
    call(syms["z502_ai_bird_menu_open"])
    assert call(syms["z502_ai_bird_menu_count"]) == 1
    call(syms["z502_ai_other_menu_open"])
    assert call(syms["z502_ai_other_menu_count"]) == 1
    print(
        "PASS coexist-boot: 204 B wiped, one slim tick drives gate + shutter + high_speed_raw + ai_models, "
        "defaults Stock / RAW OFF / Stock-only AI menu"
    )

    # Shutter Z8 A apply while high_speed_raw state is already live
    env["menu_pick"](1)
    assert env["vol_get"]() == 1  # default Level 2
    env["vol_pick"](2)  # Level 3 = unity gain, bit-exact PCM
    env["tick"](1)
    anc = env["anchor"]()
    assert anc["ram_va"] == 0x0A17180040 and anc["applied"] == 1, anc
    assert len(env["alloc_calls"]) == 1 and env["alloc_calls"][0][1] == 0
    pcm_va = anc["ram_va"] + PCM_OFFSET
    assert all(p == pcm_va and l == PCM_BYTES for p, l in env["slots"]()), env["slots"]()
    assert (env["r32"](tss.EN_VA), env["r32"](tss.TYPE_VA), env["r32"](tss.VOL_VA)) == (1, 0, 3)
    assert (zlib.crc32(bytes(uc.mem_read(pcm_va, PCM_BYTES))) & 0xFFFFFFFF) == CRC_Z8A

    block = bytes(uc.mem_read(tss.STATE_VA, AI_BLOCK_BYTES))
    uc.mem_write(BATT_MV_VA, struct.pack("<I", 8200))
    uc.mem_write(SLOT_298_BUF_VA, b"\x00" * 51)
    call(syms["z502_battery_pct_draw"], 0x15)
    assert draws[-1] == (0xC, 0x15, 2, "100%", 0x3A), draws[-1]
    assert bytes(uc.mem_read(tss.STATE_VA, AI_BLOCK_BYTES)) == block, "battery draw touched 0xC0..0xC3"
    print("PASS coexist-draw: shutter Z8 A live (slots/CRC/controls) and battery draw leaves 204 B intact")

    # Persist Word1 payload lives in bits 8..23; high_speed_raw toggle touches only bits 11..12
    def w1_payload(word: int) -> int:
        return (word >> 8) & 0xFFFF

    w1_before = w1_payload(env["r32"](tss.WORD1_VA))
    call(syms["z502_high_speed_raw_menu_pick"], 1)
    assert call(syms["z502_high_speed_raw_menu_get"]) == 1
    w1_after = w1_payload(env["r32"](tss.WORD1_VA))
    assert (w1_after & ~HIGH_SPEED_RAW_BITS) == (w1_before & ~HIGH_SPEED_RAW_BITS), (
        hex(w1_before), hex(w1_after))
    assert (w1_after & HIGH_SPEED_RAW_BITS) == HIGH_SPEED_RAW_BITS, hex(w1_after)
    env["tick"](1)
    assert env["anchor"]()["applied"] == 1 and env["anchor"]()["mode"] == 1
    assert call(syms["z502_high_speed_raw_menu_get"]) == 1

    env["menu_pick"](0)
    env["tick"](1)
    anc = env["anchor"]()
    assert anc["mode"] == 0 and anc["applied"] == 0 and anc["err"] == 0, anc
    sl = env["slots"]()
    assert sl[6] == (tss.STOCK_SLOT7_PTR, tss.STOCK_SLOT7_LEN), sl[6]
    assert all(sl[i] == (0, 0) for i in range(8) if i != 6), sl
    assert (env["r32"](tss.EN_VA), env["r32"](tss.TYPE_VA), env["r32"](tss.VOL_VA)) == (0, 2, 0)
    w1_restore = w1_payload(env["r32"](tss.WORD1_VA))
    assert (w1_restore & HIGH_SPEED_RAW_BITS) == HIGH_SPEED_RAW_BITS, hex(w1_restore)
    assert call(syms["z502_high_speed_raw_menu_get"]) == 1
    print("PASS coexist-persist: Word1 payload bits 11..12 never clobbered, shutter restore keeps RAW ON")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())