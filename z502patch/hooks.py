"""Hook declarations and AArch64 branch/trampoline helpers.

M1 supports the `call_tail` kind: a BL call site inside a stock function is
redirected to a generated trampoline that replays the original call, invokes
our hook function, and returns to the instruction after the call site.
"""
from __future__ import annotations

from dataclasses import dataclass

from .errors import BuildError


def encode_branch(src: int, dst: int, link: bool = True) -> int:
    delta = dst - src
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise BuildError(f"branch out of range: {src:#x} -> {dst:#x}")
    return (0x94000000 if link else 0x14000000) | ((delta >> 2) & 0x03FFFFFF)


def decode_branch(word: int, src: int) -> tuple[int, bool] | None:
    """Return (target, is_link) for a B/BL instruction, else None."""
    if (word & 0xFC000000) not in (0x94000000, 0x14000000):
        return None
    imm = word & 0x03FFFFFF
    if imm & 0x02000000:
        imm -= 0x04000000
    return (src + imm * 4) & 0xFFFFFFFFFFFFFFFF, (word & 0xFC000000) == 0x94000000


@dataclass(frozen=True)
class HookSpec:
    target_va: int          # BL call site inside stock code
    orig_callee: int        # original branch target (pre-image guard)
    fn: str                 # C symbol to invoke after replaying the original call
    kind: str = "call_tail" # trampoline kind (only call_tail in M1)
    purpose: str = ""

    def expected_word(self) -> int:
        if self.kind not in ("call_tail", "direct_bl"):
            raise BuildError(f"unsupported hook kind {self.kind!r}")
        return encode_branch(self.target_va, self.orig_callee, link=True)


STP_X29_X30_PRE = 0xA9BF7BFD   # stp x29, x30, [sp, #-0x10]!
LDP_X29_X30_POST = 0xA8C17BFD  # ldp x29, x30, [sp], #0x10
RET = 0xD65F03C0
CALL_TAIL_SIZE = 20


def build_call_wrapper(wrapper_va: int, orig_callee: int, fn_va: int) -> bytes:
    """stp x29,x30,[sp,#-0x10]! ; bl orig_callee ; bl fn_va ; ldp x29,x30,[sp],#0x10 ; ret

    The wrapper is entered via BL from the call site, so x30 holds return-to-site+4.
    AAPCS: fn_va (C) must preserve x19..x28, x29, sp; x0..x18 are caller-saved and the
    wrapped stock call site already treats them as clobbered by the original callee.
    """
    words = (
        STP_X29_X30_PRE,
        encode_branch(wrapper_va + 4, orig_callee, link=True),
        encode_branch(wrapper_va + 8, fn_va, link=True),
        LDP_X29_X30_POST,
        RET,
    )
    return b"".join(w.to_bytes(4, "little") for w in words)
