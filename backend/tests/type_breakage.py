"""How often a face's glyphs come apart on a one-bit panel. For test_desk_type.py.

Each glyph is drawn anti-aliased at four pen phases (0, .25, .5 and .75 px),
thresholded at 128 with no dither, which is the desk face's own last step, and
its topology (8-connected parts of ink, 4-connected holes in it) is compared
with the same glyph drawn at 160px. A glyph whose stroke breaks gains a part; a
bowl that closes or opens changes its holes. The share of (glyph, phase) pairs
that differ is the breakage.

Kept fast enough for CI: the components are counted over runs of a row rather
than pixel by pixel, so a sweep of every Headline size takes a few seconds.
"""
from __future__ import annotations

import re
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
DIGITS = "0123456789"
PHASES = (0.0, 0.25, 0.5, 0.75)
REFERENCE_PX = 160
THRESHOLD = 128
_MARGIN = 3
_LUT = [1 if v < THRESHOLD else 0 for v in range(256)]
_INK_RUN = re.compile(rb"\x01+")
_PAPER_RUN = re.compile(rb"\x00+")


@lru_cache(maxsize=64)
def _font(path: str, px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, px)


def bitmap(path: str, px: int, ch: str, phase: float = 0.0) -> tuple[int, int, bytes]:
    """`ch` at `px`, offset by `phase`, thresholded: (width, height, one byte
    per pixel, 1 for ink), with a margin of paper all round."""
    font = _font(path, px)
    left, top, right, bottom = font.getbbox(ch)
    w, h = right - left + 2 * _MARGIN, bottom - top + 2 * _MARGIN
    img = Image.new("L", (w, h), 255)
    ImageDraw.Draw(img).text((_MARGIN - left + phase, _MARGIN - top + phase), ch,
                             font=font, fill=0)
    return w, h, img.point(_LUT).tobytes()


def _components(w: int, h: int, data: bytes, run: re.Pattern, diagonal: bool) -> int:
    parent: list[int] = []

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    reach = 1 if diagonal else 0
    above: list[tuple[int, int, int]] = []
    for y in range(h):
        row = data[y * w:(y + 1) * w]
        here = []
        for m in run.finditer(row):
            a, b = m.span()
            node = len(parent)
            parent.append(node)
            for c, d, other in above:
                if c < b + reach and a < d + reach:
                    ra, rb = find(node), find(other)
                    if ra != rb:
                        parent[ra] = rb
            here.append((a, b, node))
        above = here
    return sum(1 for i in range(len(parent)) if find(i) == i)


def topology(w: int, h: int, data: bytes) -> tuple[int, int]:
    """(parts of ink, holes in it). The margin makes the outside one piece of
    paper, which is not a hole."""
    return (_components(w, h, data, _INK_RUN, True),
            _components(w, h, data, _PAPER_RUN, False) - 1)


@lru_cache(maxsize=4096)
def reference(path: str, ch: str) -> tuple[int, int]:
    return topology(*bitmap(path, REFERENCE_PX, ch))


def breakage(path: str, px: int, glyphs: str = GLYPHS) -> tuple[float, list[str]]:
    """The share of (glyph, phase) pairs at `px` whose topology differs from
    the glyph's own at 160px, and which they were ("g@0.25")."""
    failed = []
    for ch in glyphs:
        ref = reference(path, ch)
        for phase in PHASES:
            if topology(*bitmap(path, px, ch, phase)) != ref:
                failed.append(f"{ch}@{phase:g}")
    return len(failed) / (len(glyphs) * len(PHASES)), failed
