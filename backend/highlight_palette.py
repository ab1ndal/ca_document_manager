"""The fixed highlight palette: ids (in picker order), names and Excel fills.

The Python copy of `frontend/src/lib/highlightPalette.js` (ids and Excel ARGB only; chip and
marker shades live in the frontend). `excel_argb` is the Tailwind v4 `-100` shade as
`FFRRGGBB`. The store validates rule colors against `PALETTE_IDS`; readers render an unknown
id as gray.
"""
from __future__ import annotations

# (id, name, excel_argb)
PALETTE: tuple[tuple[str, str, str], ...] = (
    ("red", "Red", "FFFFE2E2"),
    ("orange", "Orange", "FFFFEDD4"),
    ("amber", "Amber", "FFFEF3C6"),
    ("green", "Green", "FFDCFCE7"),
    ("teal", "Teal", "FFCBFBF1"),
    ("blue", "Blue", "FFDBEAFE"),
    ("purple", "Purple", "FFF3E8FF"),
    ("gray", "Gray", "FFF3F4F6"),
)
PALETTE_IDS: frozenset[str] = frozenset(c[0] for c in PALETTE)
FALLBACK_COLOR = "gray"


def color_or_gray(color) -> str:
    """`color` when it is a palette id, else gray (a stored color no longer known)."""
    return color if color in PALETTE_IDS else FALLBACK_COLOR
