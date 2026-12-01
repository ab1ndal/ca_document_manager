"""The fixed highlight palette (ids, names, Excel fills) shared with the frontend copy."""
from __future__ import annotations

import re

from backend.highlight_palette import PALETTE, PALETTE_IDS, color_or_gray


def test_palette_ids_in_order():
    assert [c[0] for c in PALETTE] == ["red", "orange", "amber", "green", "teal", "blue",
                                       "purple", "gray"]
    assert PALETTE_IDS == frozenset(c[0] for c in PALETTE)


def test_palette_names_and_argb():
    for cid, name, argb in PALETTE:
        assert name == cid.capitalize()
        assert re.fullmatch(r"FF[0-9A-F]{6}", argb), (cid, argb)
    # Tailwind v4 -100 shades (oklch converted to sRGB), the same hex as highlightPalette.js
    assert dict((c[0], c[2]) for c in PALETTE) == {
        "red": "FFFFE2E2", "orange": "FFFFEDD4", "amber": "FFFEF3C6", "green": "FFDCFCE7",
        "teal": "FFCBFBF1", "blue": "FFDBEAFE", "purple": "FFF3E8FF", "gray": "FFF3F4F6"}


def test_color_or_gray():
    assert color_or_gray("pink") == "gray"
    assert color_or_gray(None) == "gray"
    assert color_or_gray("teal") == "teal"
