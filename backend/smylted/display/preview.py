"""The desk face's previews: every view at 800×480, and the real-size print-outs.

    python -m smylted desk-preview --out DIR [--date 2026-11-25]
                                   [--subject ID]

Drawn from the demo day (`demo.py`) through `render.render_frame`, the function
the routes call, so a preview is the face that ships rather than a second
renderer that agrees with it today. The drawing comes from the drawing package
as the desk route takes it (`SmylteService.desk_drawing`): `desk_drawing`, then
`paper.paper_image` at `desk.DRAWING_SIZE`, through `paper.one_bit` for the
one-bit panel, at four levels for the 4-grey one. ID is any subject of the
daily drawing (`ROSTER`, all fourteen); the default is the tree.

What it writes (`files`), with `--subject tree`:

  * `today-0-1bit.png`, `today-half-1bit.png`, `today-all-1bit.png`: Today at
    none, three and all six of the demo's rows done;
  * `today-half-4grey.png`, `now-1bit.png`, `now-4grey.png`,
    `calendar-1bit.png`, `calendar-4grey.png`;
  * `today-half-desk-1bit.png`, `today-half-washing-line-1bit.png`: the other
    two prototype subjects (the files are named after whichever two of
    `SUBJECTS` the `--subject` is not; for a subject outside the three they
    are all three);
  * `today-strip-now-1bit.png`: the panel just after a tap from Today to Now,
    the strip moved and the page not yet redrawn;
  * `type-scale-1bit.png` and `type-scale-real-size.pdf`, the type sheet;
  * `today-real-size.png` (pHYs at the panel's pitch, 0.204 mm) and
    `today-real-size.pdf`: Today, half done, at real size;
  * `sheet.png`, a contact sheet of the PNGs;
  * `drawings-1bit.png`: every subject's one-bit drawing alone, one column
    each, with Today at none, three and all six rows done (`drawings_sheet`),
    outside the contact sheet, as `sheet.png` is.

The PDFs are A4 at five times the panel's pixel pitch, the page scaled by a
whole number with no smoothing, so the panel's area prints at exactly
163.2 × 97.92 mm. Around it: the panel's outline (170.2 × 111.2 mm, its
active area 3.5 mm in from three edges and 9.78 mm from the FPC edge, at the
foot as the Rev E CAD mounts it), crop marks at its corners, and a 100 mm bar
to check the print's scale against.
"""
from __future__ import annotations

import argparse
import io
import os
import sys
from datetime import date

from PIL import Image, ImageDraw

from ..drawing import subjects
from . import demo, desk
from .render import render_frame

# The three subjects the Today previews were first drawn with: `files` names
# the "others" after them. ROSTER is every subject `--subject` takes.
SUBJECTS = ("tree", "desk", "washing-line")
ROSTER = tuple(s.id for s in subjects.ROSTER)

# The panel's pixel pitch, and the print-outs' resolution.
PITCH_MM = 0.204
DPI = 25.4 / PITCH_MM                    # 124.5098…; pHYs 4902 px/m
PDF_SCALE = 5
PDF_DPI = DPI * PDF_SCALE                # 622.549…
_PDF_MM = PITCH_MM / PDF_SCALE           # one PDF pixel, in mm
A4_MM = (210.0, 297.0)
PANEL_MM = (170.2, 111.2)
# The active area's inset from the panel's outline: left, top, right, bottom.
ACTIVE_INSET_MM = (3.5, 3.5, 3.5, 9.78)
PANEL_TOP_MM = 40.0
OUTLINE_MM = 0.2
CROP_MARK_MM = (2.0, 6.0)                # gap from the corner, length
BAR_MM = 100
BAR_BELOW_MM = 20.0
BAR_TICK_MM = (10, 3.0, 5.0)             # every 10 mm; minor and end tick heights
BAR_LABEL = "100 mm"

# Contact sheet: half-size thumbnails under their file names.
_SHEET_COLUMNS = 3
_SHEET_SCALE = 2
_SHEET_GAP = 24
_SHEET_LABEL_H = 28

# The drawings sheet: the drawings at full size, a column to each subject.
_DRAWINGS_GAP = 16
_DRAWINGS_LABEL_W = 56

# What each role is set in on the type sheet: words the face already shows,
# but for the Headline's technical sample, which has the g, a, s and y whose
# shapes break first.
TYPE_SAMPLES = {
    "date": "Nov 25",
    "headline": "glossary",
    "focus": "Analysis essay outline",
    "title": "November 2026",
    "heading": "Wednesday",
    "item": "Finish 18-19 Academics spread",
    "numeral": "26 27 28 29 30 31",
    "tab": "Today",
    "tab_active": "Calendar",
    "label": "Comp I · 45m",
    "small": "9:30 Comp I",
}


def files(subject: str = "tree") -> list[str]:
    """The files `write` writes for `subject`, sorted."""
    others = [s for s in SUBJECTS if s != subject]
    names = [
        "drawings-1bit.png",
        "today-0-1bit.png", "today-half-1bit.png", "today-all-1bit.png",
        "today-half-4grey.png", "now-1bit.png", "now-4grey.png",
        "calendar-1bit.png", "calendar-4grey.png",
        *(f"today-half-{s}-1bit.png" for s in others),
        "today-strip-now-1bit.png",
        "type-scale-1bit.png", "type-scale-real-size.pdf",
        "today-real-size.png", "today-real-size.pdf",
        "sheet.png",
    ]
    return sorted(names)


def drawing_for(frame: dict, day: str, subject: str, palette: str) -> Image.Image | None:
    """The day's drawing for a Today frame, rasterised as the desk takes it."""
    from ..drawing import DayState, desk_drawing, paper

    sketch = desk_drawing(date.fromisoformat(day), demo.SALT,
                          DayState(**desk.day_state(frame)), subject_id=subject)
    if sketch is None:
        return None
    if palette == "mono":
        return paper.one_bit(paper.paper_image(sketch, desk.DRAWING_SIZE[0], levels=2))
    return paper.paper_image(sketch, desk.DRAWING_SIZE[0], levels=4)


def drawings_sheet(day: str) -> Image.Image:
    """Every subject's one-bit drawing alone, at `desk.DRAWING_SIZE`: a column
    to each subject of `ROSTER` under its id, and a row to each of the demo's
    Today frames, none, half and all done, the state named at the left. A cell
    whose subject has no drawing that day stays white."""
    cw, ch = desk.DRAWING_SIZE
    sheet = Image.new("L", (_DRAWINGS_LABEL_W + len(ROSTER) * (cw + _DRAWINGS_GAP),
                            _SHEET_LABEL_H + len(demo.DONE) * (ch + _DRAWINGS_GAP)), 255)
    draw = ImageDraw.Draw(sheet)
    for j, (key, done) in enumerate(demo.DONE.items()):
        frame = demo.frame("habits", done=done, day=day)
        y = _SHEET_LABEL_H + j * (ch + _DRAWINGS_GAP)
        desk._text(draw, "small", (0, y + ch // 2), "none" if key == "0" else key)
        for i, subject in enumerate(ROSTER):
            x = _DRAWINGS_LABEL_W + i * (cw + _DRAWINGS_GAP)
            if j == 0:
                desk._text(draw, "small", (x, _SHEET_LABEL_H - 10), subject)
            drawing = drawing_for(frame, day, subject, "mono")
            if drawing is not None:
                sheet.paste(drawing.convert("L"), (x, y))
    return sheet


def render(frame: dict, *, palette: str, drawing: Image.Image | None = None) -> bytes:
    """A frame's desk-face PNG, from `render_frame` itself."""
    return render_frame(frame, width=desk.WIDTH, height=desk.HEIGHT, fmt="png",
                        face="desk", palette=palette, drawing=drawing)[0]


def _png(img: Image.Image, **params) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True, **params)
    return buf.getvalue()


def _mm(v: float) -> int:
    """mm on the A4 page, as PDF pixels."""
    return round(v / _PDF_MM)


def real_size_pdf(page: Image.Image, path: str) -> None:
    """`page`, an 800×480 one-bit image, on A4 at real size, in the panel's
    outline with crop marks and a 100 mm bar. See the module docstring."""
    canvas = Image.new("1", (_mm(A4_MM[0]), _mm(A4_MM[1])), 1)
    draw = ImageDraw.Draw(canvas)
    left_mm = (A4_MM[0] - PANEL_MM[0]) / 2
    outline = (_mm(left_mm), _mm(PANEL_TOP_MM),
               _mm(left_mm + PANEL_MM[0]), _mm(PANEL_TOP_MM + PANEL_MM[1]))
    origin = (_mm(left_mm + ACTIVE_INSET_MM[0]), _mm(PANEL_TOP_MM + ACTIVE_INSET_MM[1]))
    scaled = page.convert("1").resize((page.width * PDF_SCALE, page.height * PDF_SCALE),
                                      Image.Resampling.NEAREST)
    canvas.paste(scaled, origin)
    draw.rectangle(outline, outline=0, width=_mm(OUTLINE_MM))
    gap, length = (_mm(v) for v in CROP_MARK_MM)
    x0, y0, x1, y1 = outline
    for cx, sx in ((x0, -1), (x1, 1)):
        for cy, sy in ((y0, -1), (y1, 1)):
            draw.line([(cx + sx * gap, cy), (cx + sx * (gap + length), cy)], fill=0,
                      width=_mm(OUTLINE_MM))
            draw.line([(cx, cy + sy * gap), (cx, cy + sy * (gap + length))], fill=0,
                      width=_mm(OUTLINE_MM))
    bar_x = _mm(left_mm)
    bar_y = _mm(PANEL_TOP_MM + PANEL_MM[1] + BAR_BELOW_MM)
    step, minor, major = BAR_TICK_MM
    draw.line([(bar_x, bar_y), (bar_x + _mm(BAR_MM), bar_y)], fill=0, width=_mm(OUTLINE_MM))
    for mm in range(0, BAR_MM + 1, step):
        tick = major if mm in (0, BAR_MM) else minor
        draw.line([(bar_x + _mm(mm), bar_y - _mm(tick)), (bar_x + _mm(mm), bar_y)],
                  fill=0, width=_mm(OUTLINE_MM))
    # The label, set at the panel's own pitch and scaled like the page.
    tile = Image.new("L", (160, 30), desk.PAPER)
    desk._text(ImageDraw.Draw(tile), "small", (0, 22), BAR_LABEL)
    label = tile.point(lambda v: 255 if v >= 128 else 0).convert("1", dither=Image.Dither.NONE)
    label = label.resize((label.width * PDF_SCALE, label.height * PDF_SCALE),
                         Image.Resampling.NEAREST)
    canvas.paste(label, (bar_x + _mm(BAR_MM) + _mm(4), bar_y - label.height + _mm(2)))
    # No creation or modification date, so the same page is the same bytes.
    canvas.save(path, "PDF", resolution=PDF_DPI, creationDate=None, modDate=None)


def contact_sheet(images: list[tuple[str, Image.Image]]) -> Image.Image:
    """The PNGs at half size under their file names, in rows of three."""
    tw, th = desk.WIDTH // _SHEET_SCALE, desk.HEIGHT // _SHEET_SCALE
    rows = -(-len(images) // _SHEET_COLUMNS)
    sheet = Image.new("L", (_SHEET_COLUMNS * (tw + _SHEET_GAP) + _SHEET_GAP,
                            rows * (th + _SHEET_LABEL_H + _SHEET_GAP) + _SHEET_GAP), 255)
    draw = ImageDraw.Draw(sheet)
    for i, (name, img) in enumerate(images):
        x = _SHEET_GAP + (i % _SHEET_COLUMNS) * (tw + _SHEET_GAP)
        y = _SHEET_GAP + (i // _SHEET_COLUMNS) * (th + _SHEET_LABEL_H + _SHEET_GAP)
        desk._text(draw, "small", (x, y + 18), name)
        thumb = img.convert("L").resize((tw, th), Image.Resampling.BOX)
        sheet.paste(thumb, (x, y + _SHEET_LABEL_H))
        draw.rectangle((x - 1, y + _SHEET_LABEL_H - 1, x + tw, y + _SHEET_LABEL_H + th),
                       outline=0)
    return sheet


def write(out_dir: str, *, day: str = demo.DAY, subject: str = "tree") -> list[str]:
    """Write every preview into `out_dir` (created if need be). Returns the
    file names, sorted, which are `files(subject)`."""
    if subject not in ROSTER:
        raise ValueError(f"subject must be one of {ROSTER}")
    date.fromisoformat(day)
    os.makedirs(out_dir, exist_ok=True)
    out: dict[str, bytes] = {}

    today = {k: demo.frame("habits", done=n, day=day) for k, n in demo.DONE.items()}
    for key, frame in today.items():
        out[f"today-{key}-1bit.png"] = render(
            frame, palette="mono", drawing=drawing_for(frame, day, subject, "mono"))
    half = today["half"]
    out["today-half-4grey.png"] = render(
        half, palette="grey4", drawing=drawing_for(half, day, subject, "grey4"))
    for other in (s for s in SUBJECTS if s != subject):
        out[f"today-half-{other}-1bit.png"] = render(
            half, palette="mono", drawing=drawing_for(half, day, other, "mono"))
    for mode, name in (("now", "now"), ("calendar", "calendar")):
        frame = demo.frame(mode, done=demo.DONE["half"], day=day)
        out[f"{name}-1bit.png"] = render(frame, palette="mono")
        out[f"{name}-4grey.png"] = render(frame, palette="grey4")

    # The strip after a tap to Now, over the page it has not redrawn yet.
    page = Image.open(io.BytesIO(out["today-half-1bit.png"]))
    strip = Image.open(io.BytesIO(out["now-1bit.png"]))
    tapped = page.copy()
    y0, y1 = desk.STRIP_ROWS
    tapped.paste(strip.crop((0, y0, desk.WIDTH, y1)), (0, y0))
    out["today-strip-now-1bit.png"] = _png(tapped)

    types = desk.type_sheet(TYPE_SAMPLES)
    out["type-scale-1bit.png"] = _png(types)
    out["today-real-size.png"] = _png(page, dpi=(DPI, DPI))

    for name, body in out.items():
        with open(os.path.join(out_dir, name), "wb") as fh:
            fh.write(body)
    real_size_pdf(types, os.path.join(out_dir, "type-scale-real-size.pdf"))
    real_size_pdf(page, os.path.join(out_dir, "today-real-size.pdf"))

    pngs = sorted(out)
    sheet = contact_sheet([(n, Image.open(io.BytesIO(out[n]))) for n in pngs])
    with open(os.path.join(out_dir, "sheet.png"), "wb") as fh:
        fh.write(_png(sheet))
    with open(os.path.join(out_dir, "drawings-1bit.png"), "wb") as fh:
        fh.write(_png(drawings_sheet(day)))
    written = sorted([*out, "type-scale-real-size.pdf", "today-real-size.pdf", "sheet.png",
                      "drawings-1bit.png"])
    assert written == files(subject), written
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m smylted desk-preview",
        description="Write the desk face's previews and real-size print-outs.")
    parser.add_argument("--out", required=True, help="the folder to write into")
    parser.add_argument("--date", default=demo.DAY, help="the demo day (YYYY-MM-DD)")
    parser.add_argument("--subject", default="tree", choices=ROSTER,
                        help="the drawing on the main Today previews")
    args = parser.parse_args(argv)
    try:
        names = write(args.out, day=args.date, subject=args.subject)
    except ValueError as exc:
        print(f"desk-preview: {exc}", file=sys.stderr)
        return 2
    for name in names:
        print(os.path.join(args.out, name))
    return 0
