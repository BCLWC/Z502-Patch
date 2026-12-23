#!/usr/bin/env python3
"""Static audit of the stock Z50II C1.03 services used by the stage-3 redesign.

This reads the user-supplied EG and checks the machine-code facts recorded in
docs/reference/stage3-redesign.md §8. It performs no camera operation.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from z502patch import builder  # noqa: E402


def main() -> int:
    from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
    from capstone.arm64_const import ARM64_OP_IMM

    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    base = int(pkg["eg"]["base_va"], 16)
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True

    def insns(va: int, size: int):
        return list(md.disasm(stock[va - base:va - base + size], va))

    def has_branch(va: int, size: int, target: int, mnemonic: str | None = None) -> bool:
        for ins in insns(va, size):
            if mnemonic is not None and ins.mnemonic != mnemonic:
                continue
            if ins.mnemonic not in ("b", "bl"):
                continue
            if ins.operands and ins.operands[0].type == ARM64_OP_IMM and ins.operands[0].imm == target:
                return True
        return False

    # Stock executable-code remap sequence: flags=0x0f, map, range TLBI, range
    # I-cache maintenance. This is the model for the new stage-3 mapping path.
    code_copy = insns(0x41152660, 0x48)
    assert any(i.mnemonic == "mov" and i.op_str == "w3, #0xf" for i in code_copy)
    assert has_branch(0x41152660, 0x48, 0x4016EB68, "bl")
    assert has_branch(0x41152660, 0x48, 0x4016F178, "bl")
    assert has_branch(0x41152660, 0x48, 0x4016F27C, "b")

    # 0x4016eb68 forwards (va,size,pa,flags) into the mapping context engine;
    # it is not a loader-local PTE writer.
    assert has_branch(0x4016EB68, 0x40, 0x40172B88, "b")

    # The input scan handler is installed by a child event-worker task.
    setup = insns(0x40D297A4, 0x60)
    assert any(i.mnemonic == "mov" and i.op_str == "x1, #0x9800" for i in setup)
    assert any(i.mnemonic == "movk" and i.op_str == "x1, #0x40d2, lsl #16" for i in setup)
    assert has_branch(0x40D297A4, 0x60, 0x40C0020C, "bl")

    register = insns(0x40C0020C, 0x60)
    assert any(i.mnemonic == "mov" and i.op_str == "x1, #0x264" for i in register)
    assert any(i.mnemonic == "movk" and i.op_str == "x1, #0x40c0, lsl #16" for i in register)
    assert has_branch(0x40C0020C, 0x60, 0x40D321B8, "b")

    worker = insns(0x40C00264, 0xE0)
    assert any(i.mnemonic == "ldr" and i.op_str == "w1, [x19, #0x50]" for i in worker)
    assert any(i.mnemonic == "bl" and i.op_str == "#0x40d30a5c" for i in worker)
    assert any(i.mnemonic == "ldr" and i.op_str == "x8, [x19, #0x48]" for i in worker)
    assert any(i.mnemonic == "blr" and i.op_str == "x8" for i in worker)

    print("PASS stock ROX mapping sequence: 0x4016eb68 -> 0x4016f178 -> 0x4016f27c (flags=0x0f)")
    print("PASS input handler 0x40d29800 runs under event-worker task 0x40c00264")
    print("STATIC AUDIT ONLY: real mapping and execution require a separate confirmed hardware phase")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
