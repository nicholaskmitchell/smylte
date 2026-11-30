"""The Rev E desk unit's face: Field notes on an 800×480 one-bit panel.

The legacy faces in `render.py` are a generic wall display, drawn for any panel
size in the app's old editorial type. The desk unit is one panel, the Waveshare
7.5" V2 at 800×480 and about 125 pixels per inch, read at arm's length under a
monitor, and it follows Field notes: Newsreader for anything read, Hanken
Grotesk for the strip and the small print, no mono and no italic, the app's
hand-drawn checks, ticks, wavy strikes and tab underline, a highlighter behind
the next task, and on Today the day's drawing. So it is a face of its own, at a
fixed size, with a fixed grid.

Three things decide most of what is below.

  * **Type is a table.** Every word is set through `_text(role, …)`, and a role
    is a face, a weight and the sizes it may take (`ROLES`). Nothing is under
    18px. Newsreader at 24–38px is the opsz 12 instance, the date and the
    headlines from 40px are opsz 36 (narrower, for width), and the 18px day
    numerals outside the month (digits only) are opsz 9. Each of those was
    measured against the panel's own last step, a threshold at 128 with no
    dither: `tests/test_desk_type.py` holds every role, and every headline size
    from 28 to 72px, to at most 2% of glyphs coming apart.
  * **One bit, with tone where it is drawn on purpose.** Everything is drawn
    anti-aliased into an 8-bit buffer and thresholded once at 128. The only
    tone on the page is the highlighter: in one bit a 25% screen, ink where
    (x − y) mod 4 is 0, inside the app's skewed swipe, kept 2px clear of every
    glyph so the words stay whole; the drawing's own hatches run along the
    other diagonal. At the calendar's 18px the screen breaks the words up, so
    there an all-day title is marked by a 2px solid band under its baseline
    instead, broken round every descender. The 4-grey render, for the
    previews only until the owner picks it, is the same pixels at level 3 with
    every swipe a flat level-1 band.
  * **The strip is pure ink and paper, and only the strip moves between
    views.** It is rows 436–479 (44px, the desk face only: the legacy faces keep
    their 40), a 1px rule, three labels, and the TabInk underline under the
    active one. The panel moves that underline with a partial refresh of those
    rows alone before the page redraws, so the strip never carries a tone, and
    the strips of two views differ only in the two labels' weights and where
    the underline is.

The drawing arrives already rasterised (`drawing.paper.paper_image`, through
`one_bit` for the one-bit panel), 224 × 280: this module never imports the
drawing package. `day_state` is what the drawing is asked to react to.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from PIL import features as pil_features

from . import frame as frame_mod
from . import marks
from . import render as render_mod

# ── the panel and its grid ────────────────────────────────────────────────────

WIDTH, HEIGHT = 800, 480
# The strip: rows 436–479, the bottom 44 of the panel at rotation 0.
STRIP_TOP = 436
STRIP_ROWS = (STRIP_TOP, HEIGHT)
STRIP_HEIGHT = HEIGHT - STRIP_TOP
# The label's centre, and the rows the active label's underline is drawn in
# (inclusive). The label sits 2px above the strip's middle so its descenders
# clear the underline.
TAB_LABEL_Y = 453
UNDERLINE_ROWS = (468, 474)
# The underline's width past the label's, split either side.
UNDERLINE_OVERHANG = 8

MARGIN_X = 24
MARGIN_TOP = 18
PAGE_BOTTOM = STRIP_TOP - 12          # 12px of paper above the strip
LEFT, RIGHT = MARGIN_X, WIDTH - MARGIN_X

# Today's two columns: 232px on the left for the date and the drawing, a 32px
# gutter, 488px on the right for the focus slot and the list.
COL_LEFT = (24, 256)
COL_RIGHT = (288, 776)
WEEKDAY_TOP = MARGIN_TOP
DATE_BASELINE = 106
DRAWING_BOX = (28, 136, 252, 416)     # x0, y0, x1, y1: 224 × 280
DRAWING_SIZE = (DRAWING_BOX[2] - DRAWING_BOX[0], DRAWING_BOX[3] - DRAWING_BOX[1])

# The focus slot (the next row, with the highlighter) and the list under it.
FOCUS_TOP = 22
FOCUS_LINES = 2
FOCUS_PITCH = 40
META_GAP = 32                         # last focus baseline to the meta line's
LIST_TOP = 140
LIST_PITCH = 35
LIST_LINES = 8                        # 140 + 8 × 35 = 420
LIST_BASELINE = 25                    # within a line
MARK_PX = 26                          # a row's check or ring, its box side
MARK_TOP = 4                          # within a line
ROW_TEXT_X = 324                      # 288 + the mark + 10
TALLY_GAP = 12                        # a heading to its tally, in the Label role

# The calendar.
CAL_TITLE_TOP = MARGIN_TOP
CAL_RULE_Y = 56
CAL_WEEKDAY_BASELINE = 74
CAL_GRID_TOP = 80
CAL_ROW_H = 56
CAL_ROWS = 6
CAL_COL_W = (RIGHT - LEFT) / 7
CAL_PAD = 8                           # a cell's text inset, left and right
CAL_NUMBER_BASELINE = 27              # within a row
CAL_EVENT_BASELINE = 48
CAL_MARKER = 10                       # a calendar's treatment mark
CAL_GAP = 6                           # between marker, initial, clock and title
CAL_TITLE_MIN = 48                    # a clock is dropped before the title gets less
# An all-day title's band in one bit: its rows under the baseline (inclusive),
# which leave 3px of paper over the next row's rule.
CAL_BAND_ROWS = (3, 4)
# Today's number is ringed: the ring's margin around the number's ink, and
# how square the ring is (2 an ellipse; above 2 it rounds out the corners, so a
# two-digit number clears it without the ring reaching the column's dots).
TODAY_RING = (4, 4)
TODAY_RING_ROUND = 2.5

# Now.
NOW_RULE_GAP = 12                     # header baseline to its rule
NOW_EYEBROW_H = 30
NOW_EST_H = 30
NOW_NEXT_H = 74
NOW_FOOT_H = 30
NOW_PREVIEW_PITCH = 26
NOW_LINE = 1.24                       # the headline's line pitch, in ems (render.py's)
NOW_MAX_LINES = render_mod.NOW_MAX_LINES
NOW_MARK_PX = 20

# Pens, in px.
PEN_FRAME = 2.0
PEN_TICK = 3.0
PEN_STRIKE = 2.5
PEN_UNDERLINE = 3.0
PEN_RING = 2.0
PEN_TODAY_RING = 3.0
_SUPERSAMPLE = 4

# The highlighter, the app's `.focus-card__mark` (fieldnotes.css) scaled from
# the app's 26px headline: left −4, right −6, bottom 2, 46% of a 1.15 line box,
# skewed −8°.
_SWIPE_FROM_PX = 26
_SWIPE = {"left": 4, "right": 6, "bottom": 2, "height": 0.46, "line": 1.15, "skew": 8}
# The swipe's left overhang never reaches further left than this.
SWIPE_MIN_X = 16
# One bit: a 25% screen, ink where (x − y) mod 4 == 0, kept this far from ink.
SCREEN_PITCH = 4
HALO_PX = 2

# The four levels of the 4-grey render: paper, light, dark, ink.
PAPER, LIGHT, DARK, INK = 255, 0xC0, 0x80, 0
GREY_LEVELS = (PAPER, LIGHT, DARK, INK)
PALETTES = ("mono", "grey4")

# Not words: the separator between a row's list and its estimate (the app's own
# "·", as in its window titles), and the "+N" and "n/m" every face draws.
META_SEP = " · "
# The most rewards the drawing draws (drawing.state.MAX_REWARDS, held equal by a
# test: this module does not import the drawing package).
MAX_REWARDS = 12
# The hour the drawing is asked for: a real one would change the bytes at every
# hour boundary and spend refreshes the data never asked for.
DRAWING_HOUR = 12

# ── type ──────────────────────────────────────────────────────────────────────

_FONT_DIR = os.path.join(os.path.dirname(__file__), "fonts")
# The static instances, by (family, weight, opsz). See dev/build_display_fonts.py.
_FILES = {
    ("Newsreader", 500, 9): "Newsreader-Medium-opsz9.ttf",
    ("Newsreader", 500, 12): "Newsreader-Medium.ttf",
    ("Newsreader", 500, 36): "Newsreader-Medium-opsz36.ttf",
    ("Hanken Grotesk", 500, None): "HankenGrotesk-Medium.ttf",
    ("Hanken Grotesk", 600, None): "HankenGrotesk-SemiBold.ttf",
}
MIN_PX = 18
# Newsreader from this size up is the opsz 36 cut.
LARGE_FROM = 40


@dataclass(frozen=True)
class Role:
    """One line of the type table: a face, a weight and the sizes it may take
    (largest first; a fitted role steps down through them)."""
    name: str
    family: str
    weight: int
    sizes: tuple[int, ...]
    digits_only: bool = False
    # OpenType features the role sets with: the Date and the Title take
    # proportional figures, so "Nov 25" is not spaced as a table is.
    features: tuple[str, ...] = ()

    def opsz(self, px: int) -> int | None:
        if self.family != "Newsreader":
            return None
        if self.digits_only:
            return 9
        return 36 if px >= LARGE_FROM else 12

    def file(self, px: int) -> str:
        return os.path.join(_FONT_DIR, _FILES[(self.family, self.weight, self.opsz(px))])


ROLES: dict[str, Role] = {
    "date": Role("Date", "Newsreader", 500, (60, 58, 56, 54, 52), features=("pnum",)),
    "headline": Role("Headline", "Newsreader", 500, tuple(range(72, 27, -2))),
    "focus": Role("Focus", "Newsreader", 500, (34,)),
    "title": Role("Title", "Newsreader", 500, (32,), features=("pnum",)),
    "heading": Role("Heading", "Newsreader", 500, (26,)),
    "item": Role("Item", "Newsreader", 500, (24,)),
    "numeral": Role("Small numeral", "Newsreader", 500, (18,), digits_only=True),
    "tab": Role("Tab", "Hanken Grotesk", 500, (20,)),
    "tab_active": Role("Tab, active", "Hanken Grotesk", 600, (20,)),
    "label": Role("Label", "Hanken Grotesk", 500, (20,)),
    "small": Role("Small", "Hanken Grotesk", 500, (18,)),
}

# Set to a list to record every (role, px, text) `_text` draws. For the tests.
TRACE: list[tuple[str, int, str]] | None = None

# Pillow sets OpenType features only with its raqm layout, which needs
# libfribidi at run time; without it a `features=` call raises KeyError, so
# the roles that take features set without them (see fonts/README.md).
_RAQM = pil_features.check_feature("raqm")


@lru_cache(maxsize=64)
def _font(role: str, px: int | None = None) -> ImageFont.FreeTypeFont:
    """The face a role sets at `px` (its largest size when None). Refuses a
    size the role does not have, so nothing can be set off the table."""
    spec = ROLES[role]
    px = spec.sizes[0] if px is None else px
    if px not in spec.sizes:
        raise ValueError(f"the {spec.name} role has no {px}px")
    return ImageFont.truetype(spec.file(px), px)


def _features(role: str) -> list[str] | None:
    if not _RAQM:
        return None
    return list(ROLES[role].features) or None


def _len(role: str, s: str, px: int | None = None) -> float:
    return _font(role, px).getlength(render_mod._oneline(s), features=_features(role))


def _top(role: str, px: int | None = None) -> int:
    """From the ink top of a cap or ascender to the baseline."""
    return -_font(role, px).getbbox("Hdlbf", anchor="ls")[1]


def _fit(role: str, s: str, width: float, px: int | None = None) -> str:
    features = _features(role)
    measure = _FeatureMeasure(features) if features else _MEASURE
    return render_mod._fit(measure, s, _font(role, px), int(width))


# A draw context for measuring only (render.py's helpers take one).
_MEASURE = ImageDraw.Draw(Image.new("L", (1, 1), 255))


class _FeatureMeasure:
    """`_MEASURE` for a role with features: render.py's helpers measure through
    `textlength`, which would otherwise measure without them."""

    def __init__(self, features: list[str]) -> None:
        self.features = list(features)

    def textlength(self, s: str, font: ImageFont.FreeTypeFont) -> float:
        return font.getlength(s, features=self.features)


# ── the page ──────────────────────────────────────────────────────────────────

class _Page:
    """What a view draws onto: an 8-bit ink layer, thresholded once at the
    end, and the highlighter swipes, which the palette decides how to print."""

    def __init__(self) -> None:
        self.ink = Image.new("L", (WIDTH, HEIGHT), PAPER)
        self.draw = ImageDraw.Draw(self.ink)
        self.swipes: list[list[tuple[float, float]]] = []
        # The Small role's swipes, printed in 4-grey alone, and the bands that
        # stand for them in one bit (`band`).
        self.grey_swipes: list[list[tuple[float, float]]] = []
        self.bands: list[list[tuple[float, float]]] = []

    def text(self, role: str, xy: tuple[float, float], s: str, *,
             px: int | None = None, anchor: str = "ls") -> float:
        """`_text`: the one place a word is set."""
        return _text(self.draw, role, xy, s, px=px, anchor=anchor)

    def stroke(self, polylines: list[list[tuple[float, float]]], width: float, *,
               fill_closed: bool = False) -> None:
        """Polylines in panel px, drawn with a round pen `width` px wide,
        anti-aliased by supersampling and laid over the ink."""
        pts = [p for line in polylines for p in line]
        if not pts:
            return
        pad = width + 2
        x0 = int(min(x for x, _ in pts) - pad)
        y0 = int(min(y for _, y in pts) - pad)
        x1 = int(max(x for x, _ in pts) + pad) + 1
        y1 = int(max(y for _, y in pts) + pad) + 1
        S = _SUPERSAMPLE
        tile = Image.new("L", ((x1 - x0) * S, (y1 - y0) * S), PAPER)
        d = ImageDraw.Draw(tile)
        r = width * S / 2
        for line in polylines:
            big = [((x - x0) * S, (y - y0) * S) for x, y in line]
            if fill_closed:
                d.polygon(big, fill=INK)
            if len(big) > 1:
                d.line(big, fill=INK, width=max(1, round(width * S)), joint="curve")
            for x, y in big:
                d.ellipse((x - r, y - r, x + r, y + r), fill=INK)
        small = tile.reduce(S)
        box = (x0, y0, x0 + small.width, y0 + small.height)
        self.ink.paste(ImageChops.darker(self.ink.crop(box), small), box)

    def swipe(self, x0: float, x1: float, baseline: float, role: str,
              px: int | None = None) -> None:
        """The highlighter behind one line of `role` text from `x0` to `x1` on
        `baseline`: the app's swipe, in this line's box, its left overhang
        stopped at `SWIPE_MIN_X`. A Small-role swipe prints in 4-grey only: at
        18px the one-bit screen breaks the words up, so one bit draws `band`
        under them instead."""
        font = _font(role, px)
        k = font.size / _SWIPE_FROM_PX
        ascent, descent = font.getmetrics()
        px = font.size
        line = _SWIPE["line"] * px
        box_top = baseline - ascent - (line - (ascent + descent)) / 2
        bottom = box_top + line - _SWIPE["bottom"] * k
        top = bottom - _SWIPE["height"] * line
        left, right = x0 - _SWIPE["left"] * k, x1 + _SWIPE["right"] * k
        # skewX(−8°) about the band's middle: the top edge leans right.
        lean = math.tan(math.radians(_SWIPE["skew"])) * (bottom - top) / 2
        left = max(left, SWIPE_MIN_X + lean)
        poly = [(left + lean, top), (right + lean, top), (right - lean, bottom),
                (left - lean, bottom)]
        (self.grey_swipes if role == "small" else self.swipes).append(poly)

    def band(self, x0: float, x1: float, baseline: float) -> None:
        """The Small role's highlighter in one bit: a solid band in
        `CAL_BAND_ROWS` under `baseline` from `x0` to `x1`, its ends skewed as
        the swipe's are. `_compose` breaks it round every glyph's ink and its
        halo, so it never touches a descender."""
        top, bottom = baseline + CAL_BAND_ROWS[0], baseline + CAL_BAND_ROWS[1]
        lean = math.tan(math.radians(_SWIPE["skew"])) * (bottom - top + 1) / 2
        self.bands.append([(x0 + lean, top), (x1 + lean, top), (x1 - lean, bottom),
                           (x0 - lean, bottom)])


def _text(draw: ImageDraw.ImageDraw, role: str, xy: tuple[float, float], s: str, *,
          px: int | None = None, anchor: str = "ls") -> float:
    """Set `s` in `role` at `xy`, in ink. Every word the desk face and its
    developer sheets draw goes through here, so no size can bypass the table.
    Returns the advance width."""
    font = _font(role, px)
    s = render_mod._oneline(s)
    if TRACE is not None:
        TRACE.append((role, font.size, s))
    features = _features(role)
    if s:
        draw.text(xy, s, font=font, fill=INK, anchor=anchor, features=features)
    return font.getlength(s, features=features)


# ── marks ─────────────────────────────────────────────────────────────────────

def _path(d: str, ox: float, oy: float, sx: float, sy: float | None = None
          ) -> list[list[tuple[float, float]]]:
    sy = sx if sy is None else sy
    return [[(ox + x * sx, oy + y * sy) for x, y in line] for line in marks.flatten(d)]


def _check(page: _Page, x: float, y: float, px: float, seed: int, *, ticked: bool) -> None:
    """The app's CheckInk at `px`: its hand of frame, and the tick when done."""
    hand = marks.hand(seed)
    k = px / marks.CHECK_BOX
    page.stroke(_path(marks.CHECK_FRAMES[hand], x, y, k), PEN_FRAME)
    if ticked:
        page.stroke(_path(marks.CHECK_TICKS[hand], x, y, k), PEN_TICK)


def _ring_start(seed: int) -> float:
    """Where a habit's ring starts, in radians: the today ring's −100°, turned
    by up to 30° either way by the row's seed, so the rings differ from row to
    row as the checks' hands do."""
    return math.radians(-100 + seed % 61 - 30)


def _ring(page: _Page, x: float, y: float, px: float, seed: int, *, filled: bool) -> None:
    """A habit's ring, inside a mark box `px` square, filled once kept. The
    frame's own extent (about 4.5–23.5 of the check's 28 units), drawn as the
    today ring is (`_pen_loop`), from `_ring_start(seed)`."""
    k = px / marks.CHECK_BOX
    r = 9.5 * k
    page.stroke(_pen_loop(x + 14 * k, y + 14 * k, r, r, _ring_start(seed)), PEN_RING,
                fill_closed=filled)


def _strike(page: _Page, role: str, x: float, baseline: float, width: float, seed: int,
            line: int = 0) -> None:
    """The app's wavy strike across one line of text: `wave` of the line's
    box, the line's seed stepped as StrikeInk steps it."""
    ascent, descent = _font(role).getmetrics()
    d = marks.wave(x, baseline - ascent, width, ascent + descent,
                   seed + line * marks.STRIKE["line_seed"])
    page.stroke(_path(d, 0, 0, 1), PEN_STRIKE)


def _today_ring(page: _Page, bbox: tuple[float, float, float, float]) -> None:
    """Today's day number, ringed with the pen: a loop round its ink, an
    ellipse rounded out at the corners (`TODAY_RING_ROUND`), that overruns
    where it closes, as a quick pen does."""
    x0, y0, x1, y1 = bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rx, ry = (x1 - x0) / 2 + TODAY_RING[0], (y1 - y0) / 2 + TODAY_RING[1]
    page.stroke(_pen_loop(cx, cy, rx, ry, math.radians(-100), TODAY_RING_ROUND),
                PEN_TODAY_RING)


def _pen_loop(cx: float, cy: float, rx: float, ry: float, start: float,
              roundness: float = 2) -> list[list[tuple[float, float]]]:
    """A loop drawn by a quick pen: 380° from `start`, so it overruns where
    it closes, its radii drifting 4% out and 5% in on the way round. A
    `roundness` above 2 rounds out an ellipse's corners."""
    steps = 56
    sweep = math.radians(380)

    def round_out(v: float) -> float:
        return math.copysign(abs(v) ** (2 / roundness), v)

    return [[(cx + rx * (1 + 0.04 * (i / steps)) * round_out(math.cos(start + sweep * i / steps)),
              cy + ry * (1 - 0.05 * (i / steps)) * round_out(math.sin(start + sweep * i / steps)))
             for i in range(steps + 1)]]


def _row_seed(row: dict[str, Any]) -> int:
    """The app's hand for a row: `mark_seed` when the frame carries it (the
    task key's seed), else the title's."""
    seed = row.get("mark_seed")
    return marks.seed_of(row.get("text") or "") if seed is None else int(seed)


# ── Today ─────────────────────────────────────────────────────────────────────

def _date_px(date_text: str) -> int:
    """The largest Date size at which the date fits the left column."""
    width = COL_LEFT[1] - COL_LEFT[0]
    for px in ROLES["date"].sizes:
        if _len("date", date_text, px) <= width:
            return px
    return ROLES["date"].sizes[-1]


def _plan_list(block: dict[str, Any], focus: dict[str, Any] | None
               ) -> tuple[list[tuple[str, Any]], int]:
    """Today's list as lines: ("heading", (label, tally)) and ("row", (row,
    habit)), and how many rows did not fit, for the "+N".

    `render._render_habits.section`'s rules, in lines instead of pixels: a
    heading is drawn only over a row that fits, and a section that fills to the
    bottom with anything left behind it gives its last line to the count. The
    focus row is left out: it is shown above, with the highlighter.

    The items carry no id (a uid has no business in a body), so the focus row
    is found by the rule that chose it (`frame.build_habits`): the first open
    row of its kind, skipping untimed habits unless the focus is one itself,
    which happens only when no timed row is open.
    """
    habits, tasks = list(block["habits"]), list(block["tasks"])
    if focus is not None:
        pool = habits if focus.get("kind") == "habit" else tasks
        skip_untimed = not frame_mod.untimed_habit(focus)
        for i, row in enumerate(pool):
            if not row["done"] and not (skip_untimed and frame_mod.untimed_habit(row)):
                del pool[i]
                break
    counts = block["counts"]
    hidden_t = block.get("tasks_hidden", 0)
    sections = (
        (block["heading"], f"{counts['habits_done']}/{counts['habits_total']}", habits,
         True, len(tasks) + hidden_t),
        (block["day_heading"], f"{counts['tasks_done']}/{counts['tasks_total']}", tasks,
         False, 0),
    )
    lines: list[tuple[str, Any]] = []
    missed = block.get("habits_hidden", 0) + hidden_t
    for label, tally, rows, habit, rest in sections:
        if not rows:
            continue
        fits = max(0, LIST_LINES - len(lines) - 1)
        shown = rows[:fits]
        dropped = len(rows) - len(shown)
        if (dropped or rest) and len(shown) == fits:
            shown = shown[:-1]
            dropped += 1
        if not shown:
            missed += len(rows)
            continue
        lines.append(("heading", (label, tally)))
        lines.extend(("row", (row, habit)) for row in shown)
        missed += dropped
    # The count never shares a line with a row: a list that fills to the
    # bottom with rows hidden gives its last row to the count, and a heading
    # left with nothing under it goes too.
    if missed and len(lines) == LIST_LINES:
        lines.pop()
        missed += 1
        if lines[-1][0] == "heading":
            lines.pop()
    return lines, missed


def _today(page: _Page, frame: dict[str, Any]) -> None:
    """Today: the weekday and date over the day's drawing (pasted into
    `DRAWING_BOX` by `_compose`), and on the right the next row with the
    highlighter over the rest of the day."""
    block = frame["habits"]
    lang = frame["language"]
    weekday, date_text = block.get("weekday"), block.get("date")
    if weekday is None or date_text is None:
        weekday, date_text = frame_mod.desk_date(frame["day"], lang)

    # The left column: the weekday, the date, and the drawing under them.
    page.text("heading", (COL_LEFT[0], WEEKDAY_TOP + _top("heading")),
              _fit("heading", weekday, COL_LEFT[1] - COL_LEFT[0]))
    px = _date_px(date_text)
    page.text("date", (COL_LEFT[0], DATE_BASELINE),
              _fit("date", date_text, COL_LEFT[1] - COL_LEFT[0], px), px=px)

    # The right column: the focus slot.
    x0, x1 = COL_RIGHT
    inner = x1 - x0
    counts = block["counts"]
    focus = block.get("next") if block["planned"] else None
    top = FOCUS_TOP
    if not block["planned"]:
        y = top + _top("label")
        for s in (block["preview_text"], block["preview_hint"]):
            rows, _ = render_mod._wrap(_MEASURE, s, _font("label"), inner, 2)
            for row in rows:
                page.text("label", (x0, y), row)
                y += NOW_PREVIEW_PITCH
    elif focus is None:
        done_any = counts["habits_done"] or counts["tasks_done"]
        page.text("focus", (x0, top + _top("focus")),
                  _fit("focus", block["all_done_text"] if done_any else block["empty_text"],
                       inner))
    else:
        lines, _ = render_mod._wrap(_MEASURE, focus["text"], _font("focus"), inner,
                                    FOCUS_LINES)
        base = top + _top("focus")
        for i, line in enumerate(lines):
            b = base + i * FOCUS_PITCH
            w = page.text("focus", (x0, b), line)
            page.swipe(x0, x0 + w, b, "focus")
        last = base + (max(1, len(lines)) - 1) * FOCUS_PITCH
        names = {s["id"]: s["name"] for s in frame["sources"]}
        meta = [p for p in (names.get(focus.get("source")) or "", focus.get("estimate") or "")
                if p]
        if meta:
            page.text("label", (x0, last + META_GAP), _fit("label", META_SEP.join(meta), inner))

    # The list.
    lines, missed = _plan_list(block, focus)
    for i, (kind, value) in enumerate(lines):
        line_top = LIST_TOP + i * LIST_PITCH
        baseline = line_top + LIST_BASELINE
        if kind == "heading":
            label, tally = value
            w = page.text("heading", (x0, baseline), _fit("heading", label, inner / 2))
            page.text("label", (x0 + w + TALLY_GAP, baseline), tally)
            continue
        row, habit = value
        seed = _row_seed(row)
        if habit:
            _ring(page, x0, line_top + MARK_TOP, MARK_PX, seed, filled=row["done"])
        else:
            _check(page, x0, line_top + MARK_TOP, MARK_PX, seed, ticked=row["done"])
        title = _fit("item", row["text"], x1 - ROW_TEXT_X)
        w = page.text("item", (ROW_TEXT_X, baseline), title)
        if row["done"] and title:
            _strike(page, "item", ROW_TEXT_X, baseline, w, seed)
    if missed:
        i = min(len(lines), LIST_LINES - 1)
        page.text("item", (ROW_TEXT_X, LIST_TOP + i * LIST_PITCH + LIST_BASELINE), f"+{missed}")


# ── Now ───────────────────────────────────────────────────────────────────────

def _now(page: _Page, frame: dict[str, Any]) -> None:
    """`render._render_now`'s face and its rules, on the desk's grid and type:
    the header, the current item fitted as large as it fits whole, the next
    item and a count, conceded in the same order when room runs out."""
    block = frame["now"]
    counts = block["counts"]
    current, following = block["current"], block["next"]
    inner = RIGHT - LEFT
    tally = f"{counts['done']}/{counts['total']}"

    head_base = MARGIN_TOP + _top("heading")
    head_h = head_base + NOW_RULE_GAP + 12 - MARGIN_TOP
    prev_h = 0 if block["planned"] else 2 * NOW_PREVIEW_PITCH + 10
    show_head = True
    show_est = bool(current and current["estimate"])
    show_next = following is not None

    def spare_now() -> int:
        return block["remaining"] + (1 if (following and not show_next) else 0)

    def foot_needed() -> bool:
        return spare_now() > 0 or not show_head

    def fixed() -> int:
        return (prev_h + (head_h if show_head else 0) + (NOW_NEXT_H if show_next else 0)
                + (NOW_FOOT_H if foot_needed() else 0)
                + (NOW_EYEBROW_H if current else 0) + (NOW_EST_H if show_est else 0))

    budget = PAGE_BOTTOM - MARGIN_TOP
    floor = ROLES["headline"].sizes[-1]
    for step in ("head", "est", "next"):
        if fixed() + int(floor * NOW_LINE) <= budget:
            break
        if step == "head":
            show_head = False
        elif step == "est":
            show_est = False
        else:
            show_next = False
    spare = spare_now()
    show_foot = foot_needed()

    headline = (current["text"] if current else
                block["all_done_text"] if counts["done"] else block["empty_text"])
    room = max(int(floor * NOW_LINE), budget - fixed())
    size = floor
    rows = render_mod._wrap(_MEASURE, headline, _font("headline", floor), inner,
                            max(1, min(NOW_MAX_LINES, room // int(floor * NOW_LINE))))[0]
    for px in ROLES["headline"].sizes:
        lines = max(1, min(NOW_MAX_LINES, room // int(px * NOW_LINE)))
        wrapped, dropped = render_mod._wrap(_MEASURE, headline, _font("headline", px), inner,
                                            lines)
        if wrapped and not dropped and len(wrapped) * int(px * NOW_LINE) <= room:
            size, rows = px, wrapped
            break
    line_h = int(size * NOW_LINE)

    y = MARGIN_TOP
    if show_head:
        tally_w = _len("heading", tally)
        page.text("heading", (LEFT, head_base),
                  _fit("heading", frame["display"]["name"], inner - tally_w - 12))
        if counts["total"]:
            page.text("heading", (RIGHT, head_base), tally, anchor="rs")
        rule = head_base + NOW_RULE_GAP
        page.draw.line([(LEFT, rule), (RIGHT, rule)], fill=INK, width=1)
        y += head_h
    if not block["planned"]:
        py = y + _top("label")
        page.text("label", (LEFT, py), _fit("label", block["preview_text"], inner))
        page.text("label", (LEFT, py + NOW_PREVIEW_PITCH),
                  _fit("label", block["preview_hint"], inner))
        y += prev_h

    bottom = PAGE_BOTTOM
    if show_foot:
        bottom -= NOW_FOOT_H
    if show_next and following:
        bottom -= NOW_NEXT_H
    stack = ((NOW_EYEBROW_H if current else 0) + len(rows) * line_h
             + (NOW_EST_H if show_est else 0))
    if bottom - y > stack:
        y += (bottom - y - stack) // 2

    if current:
        # The eyebrow, with the item's kind drawn beside it, never ticked: by
        # construction the current item is the first one not done.
        mark_y = y + (_top("label") - NOW_MARK_PX) / 2 + 1
        if current["kind"] == "habit":
            _ring(page, LEFT - 2, mark_y, NOW_MARK_PX, _row_seed(current), filled=False)
        else:
            _check(page, LEFT - 2, mark_y, NOW_MARK_PX, marks.seed_of(current["text"]),
                   ticked=False)
        page.text("label", (LEFT + NOW_MARK_PX + 6, y + _top("label")),
                  _fit("label", block["heading"], inner - NOW_MARK_PX - 6))
        y += NOW_EYEBROW_H
    for row in rows:
        b = y + _top("headline", size)
        w = page.text("headline", (LEFT, b), row, px=size)
        if current and block["planned"]:
            page.swipe(LEFT, LEFT + w, b, "headline", size)
        y += line_h
    if current and show_est:
        page.text("label", (LEFT, y + _top("label") + 4), current["estimate"])
        y += NOW_EST_H

    foot_base = PAGE_BOTTOM - 6
    if show_foot:
        parts = []
        if not show_head and counts["total"]:
            parts.append(tally)
        if spare:
            parts.append(f"+{spare}")
        if parts:
            page.text("item", (LEFT, foot_base), "  ".join(parts))
    if show_next and following:
        base = (foot_base - NOW_FOOT_H if show_foot else PAGE_BOTTOM) - NOW_NEXT_H
        base = max(y + 10, base)
        page.text("label", (LEFT, base + _top("label")),
                  _fit("label", block["next_heading"], inner))
        page.text("heading", (LEFT, base + _top("label") + 34),
                  _fit("heading", following["text"], inner))


# ── Calendar ──────────────────────────────────────────────────────────────────

def compact_clock(stamp: str, time_format: str) -> str:
    """An event's clock as a calendar cell sets it: "9", "9:30" in a 12-hour
    locale (no AM or PM, and the hour alone on the hour, which `fmt_time`
    already leaves it), and the 24-hour clock as it is ("14:00")."""
    if time_format == "24h":
        return stamp
    for suffix in (" AM", " PM"):
        if stamp.endswith(suffix):
            return stamp[: -len(suffix)]
    return stamp


def _plan_event(item: dict[str, Any], source: dict[str, Any], avail: float,
                time_format: str) -> tuple[str, str, str]:
    """One cell's event line: (initial, clock, title). The clock is dropped
    only when the title would be left under `CAL_TITLE_MIN`; ("", "", "")
    when not even an ellipsis fits."""
    initial = source.get("initial") or ""
    if initial:
        avail -= _len("small", initial) + CAL_GAP
    clock = compact_clock(item["time"], time_format) if item["time"] else ""
    clock_w = (_len("small", clock) + CAL_GAP) if clock else 0
    if clock and avail - clock_w < CAL_TITLE_MIN:
        clock, clock_w = "", 0
    title = _fit("small", item["text"], avail - clock_w)
    if not title:
        return "", "", ""
    return initial, clock, title


def _calendar(page: _Page, frame: dict[str, Any]) -> None:
    cal = frame["calendar"]
    treatments = {s["id"]: s for s in frame["sources"]}
    time_format = frame.get("time_format", "12h")

    base = CAL_TITLE_TOP + _top("title")
    title_w = page.text("title", (LEFT, base), _fit("title", cal["title"], (RIGHT - LEFT) * 2 / 3))
    name = _fit("label", frame["display"]["name"], RIGHT - LEFT - title_w - 24)
    page.text("label", (RIGHT, base), name, anchor="rs")
    page.draw.line([(LEFT, CAL_RULE_Y), (RIGHT, CAL_RULE_Y)], fill=INK, width=1)

    for i, label in enumerate(cal["weekday_names"]):
        page.text("small", (LEFT + CAL_COL_W * i + CAL_PAD, CAL_WEEKDAY_BASELINE), label)

    grid_bottom = CAL_GRID_TOP + CAL_ROWS * CAL_ROW_H
    for c in range(1, 7):
        x = int(LEFT + CAL_COL_W * c)
        for py in range(CAL_GRID_TOP, grid_bottom, 3):
            page.draw.point((x, py), fill=INK)
    colors = {"ink": INK, "paper": PAPER}
    for r, week in enumerate(cal["weeks"][:CAL_ROWS]):
        top = CAL_GRID_TOP + r * CAL_ROW_H
        page.draw.line([(LEFT, top), (RIGHT, top)], fill=INK, width=1)
        for c, cell in enumerate(week):
            x = LEFT + CAL_COL_W * c
            nx, nb = x + CAL_PAD, top + CAL_NUMBER_BASELINE
            role = "item" if cell["in_month"] else "numeral"
            page.text(role, (nx, nb), cell["label"])
            if cell["today"]:
                _today_ring(page, _offset(_font(role).getbbox(cell["label"], anchor="ls"),
                                          nx, nb))
            items = cell["items"]
            avail = CAL_COL_W - 2 * CAL_PAD - CAL_MARKER - CAL_GAP
            shown = None
            dropped = 0
            for item in items:
                if shown is not None:
                    dropped += 1
                    continue
                planned = _plan_event(item, treatments.get(item["source"], {}), avail,
                                      time_format)
                if planned[2]:
                    shown = (item, planned)
                else:
                    dropped += 1
            spare = dropped + cell["hidden"]
            if spare:
                page.text("small", (x + CAL_COL_W - CAL_PAD, nb), f"+{spare}", anchor="rs")
            if shown is None:
                continue
            item, (initial, clock, title) = shown
            eb = top + CAL_EVENT_BASELINE
            src = treatments.get(item["source"], {})
            render_mod._marker(page.draw, int(nx), eb - CAL_MARKER - 1, CAL_MARKER,
                               treatment=src.get("treatment", "solid"), color=None,
                               eink=True, colors=colors)
            tx = nx + CAL_MARKER + CAL_GAP
            if initial:
                tx += page.text("small", (tx, eb), initial) + CAL_GAP
            if clock:
                tx += page.text("small", (tx, eb), clock) + CAL_GAP
            w = page.text("small", (tx, eb), title)
            if item["all_day"]:
                page.swipe(tx, tx + w, eb, "small")
                span = _band_span(title, tx)
                if span is not None:
                    page.band(*span, eb)
    # The grid's foot: a closing rule, which the column separators stop above.
    page.draw.line([(LEFT, grid_bottom), (RIGHT, grid_bottom)], fill=INK, width=1)


def _band_span(title: str, x: float) -> tuple[float, float] | None:
    """Where an all-day title set at `x` puts its one-bit band: across the
    title's ink, ending before a closing "…"; None when nothing is left."""
    body = title.removesuffix("…")
    if not body.strip():
        return None
    x0, _, x1, _ = _font("small").getbbox(body, anchor="ls")
    return x + x0, x + x1


def _offset(bbox: tuple[int, int, int, int], x: float, y: float
            ) -> tuple[float, float, float, float]:
    return (bbox[0] + x, bbox[1] + y, bbox[2] + x, bbox[3] + y)


# ── the strip ─────────────────────────────────────────────────────────────────

def _strip(page: _Page, frame: dict[str, Any]) -> None:
    """The tab strip: a 1px rule on row 436, the three view names, and the
    TabInk underline under the active one. Ink and paper only."""
    page.draw.line([(0, STRIP_TOP), (WIDTH - 1, STRIP_TOP)], fill=INK, width=1)
    mode = frame["display"]["mode"]
    active = (frame_mod.TAB_MODES.index(mode) if mode in frame_mod.TAB_MODES else 2)
    for i, label in enumerate(frame_mod.tab_labels(frame["language"])):
        x0, x1 = WIDTH * i // 3, WIDTH * (i + 1) // 3
        role = "tab_active" if i == active else "tab"
        shown = _fit(role, label, (x1 - x0) - 2 * MARGIN_X)
        page.text(role, ((x0 + x1) / 2, TAB_LABEL_Y), shown, anchor="mm")
        if i == active:
            _underline(page, (x0 + x1) / 2, _len(role, shown))


def _underline(page: _Page, cx: float, label_w: float) -> None:
    """TabInk under a label `label_w` wide: its box stretched to the label plus
    `UNDERLINE_OVERHANG`, and its stroke fitted into `UNDERLINE_ROWS`."""
    span = label_w + UNDERLINE_OVERHANG
    sx = span / marks.TAB_BOX[0]
    pts = [p for line in marks.flatten(marks.TAB_UNDERLINE) for p in line]
    lo, hi = min(y for _, y in pts), max(y for _, y in pts)
    # The pen's centre runs between the first row plus half a pen and the last
    # row's far edge minus half a pen.
    top = UNDERLINE_ROWS[0] + PEN_UNDERLINE / 2
    bottom = UNDERLINE_ROWS[1] + 1 - PEN_UNDERLINE / 2
    sy = (bottom - top) / (hi - lo)
    page.stroke(_path(marks.TAB_UNDERLINE, cx - span / 2, top - lo * sy, sx, sy),
                PEN_UNDERLINE)


def strip_rows(rotation: int) -> tuple[int, int]:
    """The desk strip's rows in the raw buffer, half-open (y0, y1)."""
    if rotation == 0:
        return STRIP_ROWS
    if rotation == 180:
        return (0, STRIP_HEIGHT)
    raise ValueError("the desk face is drawn only at rotation 0 and 180")


# ── the drawing's state, and the composition ──────────────────────────────────

def day_state(frame: dict[str, Any]) -> dict[str, Any]:
    """What the day's drawing reacts to, from the frame's own counts, so the
    picture never says what the text does not. The fields of
    `drawing.state.DayState`, as a dict (this module does not import the
    drawing package; the caller builds the DayState).

    `overdue` is 0 (the panel shows no overdue list), `focus_active` false (a
    Start or Pause would cost two refreshes) and `hour` pinned (see
    `DRAWING_HOUR`).
    """
    if "habits" in frame:
        c = frame["habits"]["counts"]
        done = c["habits_done"] + c["tasks_done"]
        total = c["habits_total"] + c["tasks_total"]
    else:
        c = frame["now"]["counts"]
        done, total = c["done"], c["total"]
    return {
        "progress": (done / total) if total else 0.0,
        "rewards": min(done, MAX_REWARDS),
        "focus_active": False,
        "all_done": bool(total) and done == total,
        "nothing_planned": total == 0,
        "overdue": 0,
        "hour": DRAWING_HOUR,
    }


def _check_drawing(drawing: Image.Image | None, palette: str) -> None:
    if drawing is None:
        return
    if drawing.size != DRAWING_SIZE:
        raise ValueError(f"the drawing is {drawing.size}, not {DRAWING_SIZE}")
    if palette == "mono" and drawing.mode != "1":
        raise ValueError("a one-bit page takes a mode '1' drawing (paper.one_bit)")
    if palette == "grey4":
        if drawing.mode != "L":
            raise ValueError("a 4-grey page takes a mode 'L' drawing (levels=4)")
        levels = {v for _, v in drawing.getcolors(256)}
        if not levels <= set(GREY_LEVELS):
            raise ValueError(f"a 4-grey drawing holds only {GREY_LEVELS}")


@lru_cache(maxsize=1)
def _screen() -> Image.Image:
    """The highlighter's one-bit screen over the whole panel: 255 where it
    puts ink, (x − y) mod 4 == 0."""
    rows = [bytes(255 if (x - y) % SCREEN_PITCH == 0 else 0 for x in range(WIDTH))
            for y in range(SCREEN_PITCH)]
    return Image.frombytes("L", (WIDTH, HEIGHT),
                           b"".join(rows[y % SCREEN_PITCH] for y in range(HEIGHT)))


def _mask(polys: list[list[tuple[float, float]]]) -> Image.Image:
    """255 inside any of `polys`, never in the strip, which must stay pure ink
    and paper."""
    mask = Image.new("L", (WIDTH, HEIGHT), 0)
    md = ImageDraw.Draw(mask)
    for poly in polys:
        md.polygon(poly, fill=255)
    mask.paste(0, (0, STRIP_TOP, WIDTH, HEIGHT))
    return mask


def _compose(page: _Page, palette: str, drawing: Image.Image | None) -> Image.Image:
    ink = page.ink.point(lambda v: 255 if v < 128 else 0)          # 255 = ink
    if palette == "mono":
        swipe = _mask(page.swipes)
        halo = ink.filter(ImageFilter.MaxFilter(2 * HALO_PX + 1))
        screen = ImageChops.subtract(ImageChops.multiply(swipe, _screen()), halo)
        band = ImageChops.subtract(_mask(page.bands), halo)
        out = Image.new("L", (WIDTH, HEIGHT), PAPER)
        out.paste(INK, mask=ImageChops.lighter(ImageChops.lighter(ink, screen), band))
        out = out.convert("1", dither=Image.Dither.NONE)
    else:
        swipe = _mask(page.swipes + page.grey_swipes)
        out = Image.new("L", (WIDTH, HEIGHT), PAPER)
        out.paste(LIGHT, mask=swipe)
        out.paste(INK, mask=ink)
    if drawing is not None:
        out.paste(drawing, DRAWING_BOX[:2])
    return out


def render(frame: dict[str, Any], *, palette: str = "mono",
           drawing: Image.Image | None = None) -> Image.Image:
    """The desk face for `frame` at 800×480, rotation 0: a mode '1' image for
    `mono`, a mode 'L' image of exactly `GREY_LEVELS` for `grey4`.

    `drawing` is the day's drawing, already rasterised at `DRAWING_SIZE` (for
    `mono` the `paper.one_bit` result, for `grey4` the four-level 'L' image), or
    None, when the left column shows the weekday and the date alone. Only Today
    shows it; the other views ignore it.
    """
    if palette not in PALETTES:
        raise ValueError(f"palette must be one of {PALETTES}")
    _check_drawing(drawing, palette)
    page = _Page()
    mode = frame["display"]["mode"]
    if mode == "habits":
        _today(page, frame)
    elif mode == "now":
        _now(page, frame)
    else:
        _calendar(page, frame)
    _strip(page, frame)
    return _compose(page, palette, drawing if mode == "habits" else None)


# ── the type sheet ────────────────────────────────────────────────────────────

# What the type sheet sets, by column: (role, px). Every role at its size, and
# the Headline at its two ends and where it changes cut.
TYPE_SHEET = (
    (("date", 60), ("headline", 72), ("headline", 40), ("headline", 28), ("focus", 34)),
    (("title", 32), ("heading", 26), ("item", 24), ("numeral", 18),
     ("tab", 20), ("tab_active", 20), ("label", 20), ("small", 18)),
)
# The two columns' x ranges.
_SHEET_COLUMNS = ((LEFT, 384), (400, RIGHT))
_SHEET_LABEL_H = 24
_SHEET_GAP = 0.2                      # under a sample, in ems
_SHEET_SEP = ", "


def type_label(role: str, px: int) -> str:
    """A role's technical label on the type sheet: its name, face, weight, size
    and optical size."""
    spec = ROLES[role]
    opsz = spec.opsz(px)
    parts = [spec.name, f"{spec.family} {spec.weight}", f"{px} px"]
    if opsz is not None:
        parts.append(f"opsz {opsz}")
    return _SHEET_SEP.join(parts)


def type_sheet(samples: dict[str, str]) -> Image.Image:
    """The desk type scale as a one-bit 800×480 sheet, for the previews and the
    print-out: each role at its size, set in `samples[role]` (`preview.py`'s
    `TYPE_SAMPLES`), under its `type_label`."""
    page = _Page()
    for (x0, x1), column in zip(_SHEET_COLUMNS, TYPE_SHEET):
        y = MARGIN_TOP
        for role, px in column:
            y += _top("small")
            page.text("small", (x0, y), _fit("small", type_label(role, px), x1 - x0))
            y += _SHEET_LABEL_H - _top("small") + _top(role, px)
            page.text(role, (x0, y), _fit(role, samples[role], x1 - x0, px), px=px)
            y += int(px * _SWIPE["line"] - _top(role, px) + px * _SHEET_GAP)
    return _compose(page, "mono", None)
