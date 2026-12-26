"""The motif: 11 by 11 stitches, the same in its eight directions, as on an embroidered shirt.

One eighth of it is free, 21 stitches, and that is the number kept: bit after bit, whether each is sewn. What
a page draws is made from the number: a path for a pen one unit wide, a run of stitches at a time.
"""

from __future__ import annotations

import secrets
from functools import lru_cache

SIDE, HALF = 11, 5
BOX = "-1 -1.5 13 13"  # an empty stitch all round; a row's middle is a whole number, where the pen goes
# the free stitches (counted from the middle: so far one way, no further the other), and how many of the 121 each one is
FREE = [(i, j) for i in range(HALF + 1) for j in range(i + 1)]
TIMES = [1 if i == 0 else 4 if j in (0, i) else 8 for i, j in FREE]
FULL = range(48, 73)  # stitches sewn: from two in five to three in five, neither bare nor a block
# How alike two motifs may be: they differ in at least so many of the 121 stitches. A stitch is under two
# pixels at 24 px, so one moved, or one and its mirrors (4 or 8), is overlooked; 16 is two of them moved in all eight
# directions, an eighth of the motif, and seen side by side at that size.
APART = 16
# White on each has a contrast of 4.5:1 or more.
COLOURS = ("#1f5fbf", "#12704a", "#a8480a", "#8e2540", "#5b3f9b", "#0f6a78", "#7a5210", "#a02f86", "#3e5a24", "#2b3d63",
           "#b3261e", "#515c66")  # fmt: skip


def sewn(motif: int) -> int:
    """How many of its stitches are sewn (of two motifs' difference: in how many they differ)."""
    return sum(n for bit, n in enumerate(TIMES) if motif >> bit & 1)


def new() -> int:
    """A motif from the system's own randomness. Every other stitch is likelier, for the look of cross-stitch."""
    while True:
        motif = sum((secrets.randbelow(100) < (38 if (i + j) % 2 else 62)) << bit for bit, (i, j) in enumerate(FREE))
        if sewn(motif) in FULL:
            return motif


def _alike() -> tuple[int, ...]:
    """The differences too small to tell: every choice of stitches that together are fewer than APART."""
    found = [0]
    for bit, n in enumerate(TIMES):
        found += [d | 1 << bit for d in found if sewn(d) + n < APART]
    return tuple(found)


ALIKE = _alike()  # 572 of them: so few that the database is asked about each, however many motifs it holds


def alike(motif: int) -> list[int]:
    """The motif itself and all that could be taken for it."""
    return [motif ^ d for d in ALIKE]


@lru_cache(4096)
def path(motif: int) -> str:
    """Its stitches for a pen one unit wide, row by row."""
    out = []
    for y in range(SIDE):
        at, start = 0, True  # where the pen is; whether the row begins
        x = 0
        while x < SIDE:
            if not _is_sewn(motif, x, y):
                x += 1
                continue
            end = x
            while end < SIDE and _is_sewn(motif, end, y):
                end += 1
            out.append(f"M{x} {y}h{end - x}" if start else f"m{x - at} 0h{end - x}")
            at, start, x = end, False, end
    return "".join(out)


def _is_sewn(motif: int, x: int, y: int) -> bool:
    a, b = abs(x - HALF), abs(y - HALF)
    return bool(motif >> _BIT[max(a, b), min(a, b)] & 1)


_BIT = {at: bit for bit, at in enumerate(FREE)}


def icon(motif: int, colour: int) -> dict[str, str]:
    """As people.icons gives it (nest_auth.icons_beside)."""
    return {"box": BOX, "colour": COLOURS[colour % len(COLOURS)], "path": path(motif)}
