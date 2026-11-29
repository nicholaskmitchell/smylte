"""The drawing as the desk unit prints it: ink on paper and nothing else.

Lines are the pen, in ink. The wash and the glow are dropped, because paper has
no tones to give them. A coral fill (an `accent` mark) is not solid ink when it
is large: a fill 8 units or more across becomes a pen hatch at about the
coral's 40% tone, always inside its ink outline, so a big fill (a garment)
never turns into a black block. A smaller fill stays solid ink.

A round reward marked paper='glint' (a fruit) stays solid at any size, with a
spot of paper left in it so it reads as round and shiny: the owner's choice
was "small ones like fruit stay solid with a paper glint", and a disc with a
glint reads as fruit where a hatched disc reads as a button. The glint marks
the tree's and the vegetable patch's fruit, the tent's cones, the seedlings'
buds and the tidepool's anemones. A fill marked paper='light' (a note, a
flower, a lily, a roll) prints as paper inside its ink outline on the 1-bit
panel and in the light tone on the 4-grey one, at any size, so it never reads
as a ticked box.

Every reward fill that is showing keeps a ring of paper `REWARD_RING_PX` wide
round its outline: no tone or shade of the scene is drawn there, nor any of
the scene's fine pen, so neither a hatch nor a texture runs into a fruit.

There is no boil here: every mark is drawn from its first frame, and the focus
loop from its first frame while it runs.

A subject's own 'paper' composition (drawn for ink, never converted) adds the
shared ink style's tones, solids and fine pen (`ink.py`): a `shade` prints as a
light or mid hatch, a `solid` in ink, a fine `line` in the fine pen. The same
sketch prints in 4-grey with `levels=4`, the tones and coral fills flat.

The result follows the desk unit's own way of working: everything is drawn
anti-aliased into an 8-bit canvas (255 paper, 0 ink) that the caller can paste
into its own, and the threshold to one bit happens once, at the very end. Ink
and paper are the integers 255 and 0, never colours.
"""
from __future__ import annotations

from PIL import Image, ImageChops, ImageDraw

from . import ink
from .checks import polyline
from .ink import HATCH_FROM, pen_px
from .scene import Mark, Sketch

__all__ = ["HATCH_FROM", "INK", "LEVELS", "MIN_WIDTH", "PAPER", "REWARD_RING_PX", "SUPERSAMPLE",
           "one_bit", "paper_image", "pen_px"]

MIN_WIDTH = 160            # no drawing on a panel narrower than this (px)
SUPERSAMPLE = 4
REWARD_RING_PX = 2         # paper round a reward's outline, clear of every tone (px)

PAPER = ink.LEVEL_PAPER
INK = ink.LEVEL_INK
LEVELS = (2, 4)

_STEPS = 8
_SMALL_REWARD = 16.0
_FILL_INSET = 0.5          # `SketchBuilder.filled` draws a fill this far inside its outline


def one_bit(img: Image.Image) -> Image.Image:
    """The desk unit's own final step: threshold at 128 with no dither, mode '1'."""
    return img.point(lambda v: 255 if v >= 128 else 0).convert('1', dither=Image.Dither.NONE)


def _marks(sketch: Sketch) -> list[Mark]:
    marks = [m for m in sketch.marks if m.on]
    if sketch.ambient is not None and sketch.ambient.frames:
        marks += [m for m in sketch.ambient.frames[0] if m.on]
    return [m for m in marks if m.role in ('shade', 'accent', 'solid', 'line')]


def _hatch(canvas: Image.Image, poly: list[tuple[float, float]], pen: int, *, width: int,
           pitch: int, keep_out: Image.Image | None = None) -> None:
    """Fill the polygon with paper and strokes `width` wide (supersampled
    pixels) every `pitch` device pixels, at 45 degrees, lower-left to
    upper-right (direction (1, -1) in image coordinates). The highlighter
    elsewhere uses the opposite diagonal. Whatever was under the polygon is
    covered, but for where `keep_out` is set."""
    S = SUPERSAMPLE
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    left, top = max(0, int(min(xs))), max(0, int(min(ys)))
    right = min(canvas.width, int(max(xs)) + 2)
    bottom = min(canvas.height, int(max(ys)) + 2)
    if right <= left or bottom <= top:
        return
    size = (right - left, bottom - top)
    mask = Image.new('L', size, 0)
    ImageDraw.Draw(mask).polygon([(x - left, y - top) for x, y in poly], fill=255)
    if keep_out is not None:
        mask = ImageChops.subtract(mask, keep_out.crop((left, top, right, bottom)))
    layer = Image.new('L', size, PAPER)
    draw = ImageDraw.Draw(layer)
    pitch = pitch * S
    # The lines lie along x + y = c; the perpendicular gap between two of them
    # is the step in c over the square root of two. Anchored to the canvas, so
    # neighbouring fills share one hatch.
    step = pitch * 2 ** 0.5
    base = left + top
    n = int((base - pen * S) // step)
    while n * step <= base + size[0] + size[1] + pen * S:
        c = n * step - base
        draw.line([(c - size[1], size[1]), (c, 0)], fill=INK, width=width)
        n += 1
    canvas.paste(layer, (left, top), mask)


def _flat(canvas: Image.Image, poly: list[tuple[float, float]], level: int) -> None:
    """Fill the polygon with one flat level, covering whatever was under it."""
    ImageDraw.Draw(canvas).polygon(poly, fill=level)


def _clear(canvas: Image.Image, poly: list[tuple[float, float]]) -> None:
    """Paper inside the polygon: what a fill covers on the ink plate."""
    ImageDraw.Draw(canvas).polygon(poly, fill=PAPER)


def _keep_out(size: tuple[int, int], polys: list[list[tuple[float, float]]],
              reach: float) -> Image.Image | None:
    """255 inside every polygon and within `reach` (supersampled pixels) of
    it: where the scene's tones stay paper. None when there are none."""
    if not polys:
        return None
    mask = Image.new('L', size, 0)
    draw = ImageDraw.Draw(mask)
    for poly in polys:
        draw.polygon(poly, fill=255)
        draw.line(poly + poly[:1], fill=255, width=round(2 * reach))
        for x, y in poly:
            draw.ellipse((x - reach, y - reach, x + reach, y + reach), fill=255)
    return mask


def _glint(canvas, poly, gx: float, gy: float, radius: float) -> None:
    """Leave a spot of paper inside the fill after the ink has been drawn."""
    left, top = max(0, int(gx - radius)), max(0, int(gy - radius))
    right = min(canvas.width, int(gx + radius) + 1)
    bottom = min(canvas.height, int(gy + radius) + 1)
    if left >= right or top >= bottom:
        return
    size = (right - left, bottom - top)
    fill = Image.new('L', size)
    ImageDraw.Draw(fill).polygon([(x - left, y - top) for x, y in poly], fill=PAPER)
    spot = Image.new('L', size)
    ImageDraw.Draw(spot).ellipse((gx - radius - left, gy - radius - top,
                                  gx + radius - left, gy + radius - top), fill=PAPER)
    canvas.paste(PAPER, (left, top, right, bottom), ImageChops.darker(fill, spot))


def paper_image(sketch: Sketch, width_px: int, *, levels: int = 2) -> Image.Image | None:
    """The drawing as the desk unit prints it, width_px wide and
    round(width_px * h / w) high, or None below MIN_WIDTH.

    levels=2, the 1-bit panel: mode 'L', 255 paper and 0 ink, anti-aliased for
    `one_bit` to threshold; tones and large coral fills are pen hatches, and
    the paper='light' fills paper inside their outlines.
    levels=4, the 4-grey panel: mode 'L' holding exactly the four levels of
    `ink.py` (255, 0xC0, 0x80, 0): the light tone and the paper='light' fills
    0xC0, the mid tone and the other coral fills 0x80, the glinted rewards,
    lines and solids 0, already thresholded."""
    if levels not in LEVELS:
        raise ValueError(f"levels must be one of {LEVELS}, not {levels!r}")
    if width_px < MIN_WIDTH:
        return None
    x0, y0, w, h = sketch.view_box
    ppu = width_px / w
    height_px = round(width_px * h / w)
    S = SUPERSAMPLE
    pen = pen_px(ppu)
    fine_pen = ink.fine_px(ppu)
    grey = levels == 4
    # The ink plate: every line and solid, and on the 1-bit panel every tone
    # and fill too, as hatches. The 4-grey panel's tones and fills go on a
    # plate of their own, flat and never anti-aliased, so no edge between two
    # levels makes a fifth.
    canvas = Image.new('L', (width_px * S, height_px * S), PAPER)
    tones = Image.new('L', canvas.size, PAPER) if grey else None
    draw = ImageDraw.Draw(canvas)
    k = ppu * S

    def to_px(p: tuple[float, float]) -> tuple[float, float]:
        return ((p[0] - x0) * k, (p[1] - y0) * k)

    def fill(poly, *, level: int, width: int, pitch: int, keep_out=None) -> None:
        if grey and keep_out is not None:
            mask = Image.new('L', canvas.size, 0)
            ImageDraw.Draw(mask).polygon(poly, fill=255)
            mask = ImageChops.subtract(mask, keep_out)
            tones.paste(level, (0, 0, *canvas.size), mask)
            canvas.paste(PAPER, (0, 0, *canvas.size), mask)
        elif grey:
            _flat(tones, poly, level)
            _clear(canvas, poly)
        else:
            _hatch(canvas, poly, pen, width=width, pitch=pitch, keep_out=keep_out)

    def solid(poly, *, level: int) -> None:
        if grey:
            _flat(tones, poly, level)
            _clear(canvas, poly)
        else:
            draw.polygon(poly, fill=INK)

    glints = []

    def paint(marks: list[Mark], keep_out=None) -> None:
        # The fine pen goes on a plate of its own, so the keep-out can be
        # cleared from it before its ink joins the canvas; the main pen is not.
        plate = Image.new('L', canvas.size, PAPER) if keep_out is not None else None
        fine_draw = ImageDraw.Draw(plate) if plate is not None else draw
        for mark in marks:
            if mark.role != 'shade':
                continue
            subpaths = polyline(mark.frames[0], steps=_STEPS)
            if not subpaths or len(subpaths[0]) < 3:
                continue
            tone = ink.TONES[mark.tone]
            width, pitch = ink.tone_px(tone, ppu)
            fill([to_px(p) for p in subpaths[0]], level=ink.TONE_LEVELS[mark.tone],
                 width=width * S, pitch=pitch, keep_out=keep_out)

        small_rewards = set()
        for mark in marks:
            if mark.role != 'accent':
                continue
            subpaths = polyline(mark.frames[0], steps=_STEPS)
            if not subpaths or len(subpaths[0]) < 3:
                continue
            pts = subpaths[0]
            xs, ys = zip(*pts)
            bw, bh = max(xs) - min(xs), max(ys) - min(ys)
            poly = [to_px(p) for p in pts]
            fine = mark.reward is not None and max(bw, bh) < _SMALL_REWARD
            # A light fill prints paper inside, so a detail in it needs no
            # thinner pen to keep paper round it.
            if fine and mark.paper != 'light':
                small_rewards.add((mark.reward, mark.part))
            if mark.paper == 'light' and not grey:
                _clear(canvas, poly)
            elif mark.paper == 'light':
                width, pitch = ink.tone_px(ink.LIGHT, ppu)
                fill(poly, level=ink.LEVEL_LIGHT, width=width * S, pitch=pitch,
                     keep_out=keep_out)
            elif mark.paper == 'glint' or max(bw, bh) < HATCH_FROM:
                glinted = mark.paper == 'glint' and mark.reward is not None
                solid(poly, level=ink.GLINT_LEVEL if glinted else ink.ACCENT_LEVEL)
                if mark.paper == 'glint':
                    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
                    r = min(bw, bh) / 2
                    gx, gy = to_px((cx - 0.38 * r, cy - 0.38 * r))
                    glints.append((poly, gx, gy, max(1.0, 0.25 * r * k)))
            else:
                width, pitch = ink.tone_px(ink.MID, ppu)
                fill(poly, level=ink.ACCENT_LEVEL,
                     width=round(width * S * 0.8) if fine else width * S, pitch=pitch,
                     keep_out=keep_out)

        for mark in marks:
            if mark.role != 'solid':
                continue
            subpaths = polyline(mark.frames[0], steps=_STEPS)
            if subpaths and len(subpaths[0]) >= 3:
                draw.polygon([to_px(p) for p in subpaths[0]], fill=INK)

        for mark in marks:
            if mark.role != 'line':
                continue
            d = mark.frames[0]
            pen_draw = fine_draw if mark.weight == 'fine' else draw
            for path in polyline(d, steps=_STEPS):
                width = (fine_pen if mark.weight == 'fine' else pen) * S
                if (mark.reward, mark.part) in small_rewards and not d.endswith(' Z'):
                    xs, ys = zip(*path)
                    if max(max(xs) - min(xs), max(ys) - min(ys)) < HATCH_FROM:
                        # A short detail, such as a pine cone's scales, needs paper around it.
                        width = round(width * 2 / 3)
                pts = [to_px(p) for p in path]
                if len(pts) > 1:
                    pen_draw.line(pts, fill=INK, width=width)
                half = width / 2
                # Pillow has neither round caps nor round joins.
                for x, y in pts:
                    pen_draw.ellipse((x - half, y - half, x + half, y + half), fill=INK)
        if plate is not None:
            plate.paste(PAPER, (0, 0, *canvas.size), keep_out)
            canvas.paste(ImageChops.darker(canvas, plate))

    marks = _marks(sketch)
    # The paper round every reward fill showing, its outline's half pen and
    # `REWARD_RING_PX` out from the fill, which is drawn in from the outline,
    # and half a pixel more for where the outline's edge falls in a pixel.
    rewards = []
    for mark in marks:
        if mark.role == 'accent' and mark.reward is not None:
            subpaths = polyline(mark.frames[0], steps=_STEPS)
            if subpaths and len(subpaths[0]) >= 3:
                rewards.append([to_px(p) for p in subpaths[0]])
    keep_out = _keep_out(canvas.size, rewards,
                         (_FILL_INSET * ppu + pen / 2 + REWARD_RING_PX + 0.5) * S)
    # An earned mark sits over the scene's ink, such as a bow tied to the kite tail.
    paint([m for m in marks if m.reward is None], keep_out)
    paint([m for m in marks if m.reward is not None])
    for location in glints:
        _glint(canvas, *location)
        if grey:
            _glint(tones, *location)

    if not grey:
        return canvas.reduce(S)
    # Each plate comes down to the panel's own pixels on its own terms: the
    # ink thresholded as `one_bit` does it, the flat levels by their middle
    # sample, so neither makes a level the four do not have.
    out = tones.resize((width_px, height_px), Image.Resampling.NEAREST)
    inked = canvas.reduce(S).point(lambda v: 255 if v < 128 else 0)
    out.paste(INK, (0, 0, width_px, height_px), inked)
    return out
