"""The Rev E desk face (smylted/display/desk.py), drawn through `render_frame`.

What is pinned:

  * the picture is 800×480 and holds exactly ink and paper in one bit, and only
    the four levels in 4-grey;
  * the strip is rows 436–479 on the desk face alone (the legacy faces keep their
    40px, held by test_displays.py), pure ink and paper in either palette, and
    the strips of two views differ only in the two labels and the underline;
  * nothing is set under 18px, every locale's longest date fits its column at
    52px or more, the calendar's clocks are the compact ones, and Today's list
    holds the demo day's eight lines with no "+N";
  * the desk-only frame keys appear only with `desk=True`, the uid never enters
    a frame, and with `desk=False` a token frame and every legacy render are the
    bytes they were before the desk face existed.
"""
from __future__ import annotations

import hashlib
import io
import itertools
import json
import math
from datetime import date, timedelta

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from smylted.display import demo, desk, marks
from smylted.display import frame as F
from smylted.display import render as R

MODES = ("habits", "now", "calendar")


def _image(frame, *, palette="mono", drawing=None) -> Image.Image:
    body, media = R.render_frame(frame, width=800, height=480, fmt="png", face="desk",
                                 palette=palette, drawing=drawing)
    assert media == "image/png"
    return Image.open(io.BytesIO(body))


def _drawing(frame, palette):
    from smylted.display import preview

    return preview.drawing_for(frame, demo.DAY, "tree", palette)


def _values(img: Image.Image) -> set[int]:
    return {v for _, v in img.convert("L").getcolors(256)}


def _trace(monkeypatch) -> list[tuple[str, int, str]]:
    trace: list[tuple[str, int, str]] = []
    monkeypatch.setattr(desk, "TRACE", trace)
    return trace


# ── sizes and pixel values ────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", MODES)
def test_one_bit_is_800_by_480_and_exactly_ink_and_paper(mode):
    frame = demo.frame(mode)
    drawing = _drawing(frame, "mono") if mode == "habits" else None
    img = _image(frame, drawing=drawing)
    assert (img.mode, img.size) == ("1", (800, 480))
    assert _values(img) == {0, 255}
    raw, media = R.render_frame(frame, width=800, height=480, fmt="raw", face="desk",
                                drawing=drawing)
    assert len(raw) == 48_000
    assert raw == img.tobytes()


@pytest.mark.parametrize("mode", MODES)
def test_4_grey_holds_only_the_four_levels(mode):
    frame = demo.frame(mode)
    drawing = _drawing(frame, "grey4") if mode == "habits" else None
    img = _image(frame, palette="grey4", drawing=drawing)
    assert (img.mode, img.size) == ("L", (800, 480))
    values = _values(img)
    assert values <= set(desk.GREY_LEVELS)
    # Ink, paper and the highlighter's light band are on every view; the dark
    # level is the drawing's, so it is on Today's.
    assert {desk.INK, desk.PAPER, desk.LIGHT} <= values
    if mode == "habits":
        assert values == set(desk.GREY_LEVELS)


# ── the strip ─────────────────────────────────────────────────────────────────

def test_the_desk_strip_is_rows_436_to_479_and_the_legacy_one_stays_40():
    assert desk.STRIP_ROWS == (436, 480) and desk.STRIP_HEIGHT == 44
    assert desk.strip_rows(0) == (436, 480)
    assert desk.strip_rows(180) == (0, 44)
    for rotation in (90, 270):
        with pytest.raises(ValueError):
            desk.strip_rows(rotation)
    # Decision 6: 44px is the desk face's alone.
    assert R.tab_strip_rows(480, 0) == (440, 480)
    assert R.strip_height(480) == 40


@pytest.mark.parametrize("palette", ["mono", "grey4"])
def test_the_strip_is_pure_ink_and_paper_with_a_rule_on_row_436(palette):
    for mode in MODES:
        frame = demo.frame(mode)
        drawing = _drawing(frame, palette) if mode == "habits" else None
        img = _image(frame, palette=palette, drawing=drawing).convert("L")
        strip = img.crop((0, 436, 800, 480))
        assert _values(strip) == {0, 255}, mode
        assert _values(img.crop((0, 436, 800, 437))) == {0}, mode


def _strip(img: Image.Image) -> Image.Image:
    return img.convert("L").crop((0, 436, 800, 480))


def _cell(i: int) -> tuple[int, int]:
    return 800 * i // 3, 800 * (i + 1) // 3


@pytest.mark.parametrize("palette", ["mono", "grey4"])
def test_strips_differ_only_in_the_labels_and_the_underline(palette):
    strips = {}
    for mode in MODES:
        frame = demo.frame(mode)
        drawing = _drawing(frame, palette) if mode == "habits" else None
        strips[mode] = _strip(_image(frame, palette=palette, drawing=drawing))
    # The data under a view does not reach its strip.
    for done in demo.DONE.values():
        frame = demo.frame("habits", done=done)
        img = _image(frame, palette=palette, drawing=_drawing(frame, palette))
        assert _strip(img).tobytes() == strips["habits"].tobytes()
    for a in MODES:
        for b in MODES:
            if a == b:
                continue
            ia, ib = F.TAB_MODES.index(a), F.TAB_MODES.index(b)
            for i in range(3):
                x0, x1 = _cell(i)
                same = (strips[a].crop((x0, 0, x1, 44)).tobytes()
                        == strips[b].crop((x0, 0, x1, 44)).tobytes())
                # A cell changes only when it is the tab that lit or went out.
                assert same == (i not in (ia, ib)), (a, b, i)


def test_the_underline_is_in_rows_468_to_474_under_the_active_label_alone():
    for mode in MODES:
        img = _image(demo.frame(mode)).convert("L")
        px = img.load()
        active = F.TAB_MODES.index(mode)
        for i in range(3):
            x0, x1 = _cell(i)
            rows = {y for y in range(437, 480) if any(px[x, y] == 0 for x in range(x0, x1))}
            label = {y for y in rows if y < desk.UNDERLINE_ROWS[0]}
            under = rows - label
            # The label's descenders clear the underline by a row at least.
            assert label and max(label) < desk.UNDERLINE_ROWS[0] - 1, (mode, i)
            if i == active:
                assert under == set(range(468, 475)), (mode, i)
            else:
                assert not under, (mode, i)


def test_at_180_the_strip_is_the_first_44_rows_of_the_buffer():
    frame = demo.frame("now")
    upright = _image(frame)
    raw, _ = R.render_frame(frame, width=800, height=480, rotation=180, fmt="raw",
                            face="desk")
    turned = upright.rotate(180)
    assert raw == turned.tobytes()
    y0, y1 = desk.strip_rows(180)
    assert raw[y0 * 100:y1 * 100] == turned.crop((0, y0, 800, y1)).tobytes()


# ── type ──────────────────────────────────────────────────────────────────────

def test_no_text_is_set_under_18px_on_any_view_or_the_type_sheet(monkeypatch):
    from smylted.display import preview

    trace = _trace(monkeypatch)
    for mode in MODES:
        for done in demo.DONE.values():
            _image(demo.frame(mode, done=done))
    for mode in ("habits", "now"):
        _image(F.build_frame(
            display={**demo.DISPLAY, "mode": mode}, day=demo.DAY,
            generated_at="t", language="en", time_format="12h", sources=list(demo.LISTS),
            rows=demo.rows(0), planned=False, desk=True))
    desk.type_sheet(preview.TYPE_SAMPLES)
    assert trace
    for role, px, text in trace:
        assert px >= 18, (role, px, text)
        assert px in desk.ROLES[role].sizes, (role, px, text)
        if desk.ROLES[role].digits_only:
            assert text.replace(" ", "").isdigit(), (role, text)


def test_the_item_role_is_24px_at_opsz_12():
    item = desk.ROLES["item"]
    assert item.sizes == (24,) and item.opsz(24) == 12
    assert desk.type_label("item", 24) == "Item, Newsreader 500, 24 px, opsz 12"


@pytest.mark.parametrize("language", sorted(F._MONTHS_SHORT))
def test_every_locales_longest_date_fits_its_column_at_52px_or_more(language):
    width = desk.COL_LEFT[1] - desk.COL_LEFT[0]
    day = date(2028, 1, 1)                # a leap year, so 29 February is in it
    widest = (0.0, "")
    while day.year == 2028:
        weekday, text = F.desk_date(day.isoformat(), language)
        px = desk._date_px(text)
        assert px >= 52, text
        assert desk._len("date", text, px) <= width, (text, px)
        assert desk._len("heading", weekday) <= width, weekday
        widest = max(widest, (desk._len("date", text), text))
        day += timedelta(days=1)
    assert widest[1]


def test_a_german_march_date_is_fitted_down_and_an_english_one_is_not():
    assert desk._date_px("28. März") < 60
    assert desk._date_px("May 31") == 60


def test_the_date_and_the_title_set_proportional_figures():
    for role in ("date", "title"):
        assert desk.ROLES[role].features == ("pnum",)
        # Newsreader's default figures are tabular: a "1" takes a "0"'s width.
        assert desk._len(role, "11") < desk._font(role).getlength("11")
        assert desk._fit(role, "Nov 11", desk._len(role, "Nov 11")) == "Nov 11"
    assert not any(spec.features for key, spec in desk.ROLES.items()
                   if key not in ("date", "title"))


def test_raqm_is_there_to_set_the_desk_faces_features():
    assert desk._RAQM, ("Pillow has no raqm layout here, so the desk face sets with no kerning "
                        "and tabular figures: install libfribidi0 (Debian, Raspberry Pi OS)")


def test_without_raqm_today_and_the_calendar_set_in_basic_layout(monkeypatch):
    """Basic layout refuses `features=`, so with no raqm the Date and the
    Title set without them, measured and drawn alike."""
    def basic(role: str, px: int | None = None) -> ImageFont.FreeTypeFont:
        spec = desk.ROLES[role]
        px = spec.sizes[0] if px is None else px
        return ImageFont.truetype(spec.file(px), px, layout_engine=ImageFont.Layout.BASIC)

    monkeypatch.setattr(desk, "_RAQM", False)
    monkeypatch.setattr(desk, "_font", basic)
    assert desk._features("date") is None and desk._features("title") is None
    assert desk._fit("date", "Nov 11", desk._len("date", "Nov 11")) == "Nov 11"
    for mode in ("habits", "calendar"):
        frame = demo.frame(mode)
        img = _image(frame, drawing=_drawing(frame, "mono") if mode == "habits" else None)
        assert img.size == (800, 480)


# ── the calendar ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("stamp,time_format,clock", [
    ("9 AM", "12h", "9"),
    ("9:30 AM", "12h", "9:30"),
    ("3:30 PM", "12h", "3:30"),
    ("12 PM", "12h", "12"),
    ("14:00", "24h", "14:00"),
    ("09:30", "24h", "09:30"),
])
def test_the_calendar_clock_is_compact(stamp, time_format, clock):
    assert desk.compact_clock(stamp, time_format) == clock


def test_the_demo_calendar_keeps_a_clock_only_where_the_title_keeps_48px(monkeypatch):
    trace = _trace(monkeypatch)
    _image(demo.frame("calendar"))
    small = [text for role, _, text in trace if role == "small"]
    # "11 Psych" keeps its compact clock; "9:30" and "3:30" give way, so the
    # Mon and Wed chips read "Comp I" rather than "9:30 C…".
    assert {"11", "Psych", "Comp I"} <= set(small)
    assert not {"9:30", "3:30"} & set(small)
    assert not any(t.endswith(("AM", "PM")) for t in small)


def test_a_clock_is_dropped_only_before_the_title_gets_under_48px():
    assert desk.CAL_TITLE_MIN == 48
    item = {"time": "9:30 AM", "text": "Comp I"}
    clock_w = desk._len("small", "9:30") + desk.CAL_GAP
    roomy = desk._plan_event(item, {}, clock_w + desk.CAL_TITLE_MIN, "12h")
    assert roomy[1] == "9:30" and roomy[2]
    tight = desk._plan_event(item, {}, clock_w + desk.CAL_TITLE_MIN - 1, "12h")
    assert tight[1] == "" and tight[2]


def _calendar_page() -> desk._Page:
    frame = demo.frame("calendar")
    page = desk._Page()
    desk._calendar(page, frame)
    desk._strip(page, frame)
    return page


def test_an_all_day_title_is_marked_by_a_band_that_never_touches_a_glyph():
    page = _calendar_page()
    # At 18px there is no screen behind the words in one bit, only the band.
    assert not page.swipes and page.grey_swipes
    assert len(page.bands) == len(page.grey_swipes)
    with_band = desk._compose(page, "mono", None).convert("L")
    page.bands = []
    without = desk._compose(page, "mono", None).convert("L")
    band = ImageChops.subtract(without, with_band)        # 255 where only the band inks
    assert band.getbbox()
    # No band pixel within the glyphs' halo: skip-ink round every descender.
    glyphs = without.point(lambda v: 255 - v)
    halo = glyphs.filter(ImageFilter.MaxFilter(2 * desk.HALO_PX + 1))
    assert not ImageChops.multiply(band, halo).getbbox()
    # Two rows, 3 and 4 under the event baseline, so 3px of paper are left
    # over the next row's rule.
    rows = {y for y, on in enumerate(band.getprojection()[1]) if on}
    tops = [desk.CAL_GRID_TOP + r * desk.CAL_ROW_H for r in range(desk.CAL_ROWS)]
    assert rows <= {top + desk.CAL_EVENT_BASELINE + d for top in tops for d in (3, 4)}
    assert desk.CAL_EVENT_BASELINE + 4 + 3 == desk.CAL_ROW_H - 1


def _set(s: str) -> Image.Image:
    img = Image.new("L", (300, 40), 255)
    desk._text(ImageDraw.Draw(img), "small", (100, 30), s)
    return img.point(lambda v: 255 if v < 128 else 0)          # 255 = ink


def test_the_band_ends_before_a_titles_ellipsis():
    for title in ("Finish 1…", "Psych U…", "[placeh…", "Yearbo…"):
        x0, x1 = desk._band_span(title, 100)
        # The ellipsis's own ink: the title's less its body's.
        dots = ImageChops.subtract(_set(title), _set(title[:-1])).getbbox()
        assert 100 <= x0 < x1 < dots[0], title
    assert desk._band_span("Comp I", 100)[1] == pytest.approx(
        100 + desk._font("small").getbbox("Comp I", anchor="ls")[2])
    assert desk._band_span("…", 100) is None


def test_the_calendar_grid_closes_with_a_rule_the_separators_stop_above():
    img = _image(demo.frame("calendar")).convert("L")
    px = img.load()
    foot = desk.CAL_GRID_TOP + desk.CAL_ROWS * desk.CAL_ROW_H
    assert foot == 416
    assert all(px[x, foot] == 0 for x in range(desk.LEFT, desk.RIGHT + 1))
    assert all(px[x, y] == 255 for y in range(foot + 1, desk.STRIP_TOP) for x in range(800))


def test_the_calendar_day_numbers_are_the_item_and_small_numeral_roles(monkeypatch):
    trace = _trace(monkeypatch)
    frame = demo.frame("calendar")
    _image(frame)
    labels = {(cell["label"], cell["in_month"])
              for week in frame["calendar"]["weeks"] for cell in week}
    numbers = {(text, role) for role, _, text in trace if role in ("item", "numeral")}
    for label, in_month in labels:
        assert (label, "item" if in_month else "numeral") in numbers


# ── Today ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key,lines", [("0", 7), ("half", 7), ("all", 8)])
def test_today_holds_the_demo_day_with_no_count(monkeypatch, key, lines):
    frame = demo.frame("habits", done=demo.DONE[key])
    block = frame["habits"]
    planned, missed = desk._plan_list(block, block.get("next"))
    assert missed == 0
    assert len(planned) == lines <= desk.LIST_LINES == 8
    assert desk.LIST_PITCH == 35
    assert desk.LIST_TOP + desk.LIST_LINES * desk.LIST_PITCH == 420 <= desk.PAGE_BOTTOM
    trace = _trace(monkeypatch)
    img = _image(frame, drawing=_drawing(frame, "mono")).convert("L")
    assert not any(text.startswith("+") for _, _, text in trace)
    # The focus row is above the list, not in it.
    items = [text for role, _, text in trace if role == "item"]
    if block.get("next"):
        assert block["next"]["text"] not in items
    # The list ends above the page's foot: nothing drawn in the right column's
    # 12px over the strip.
    px = img.load()
    assert all(px[x, y] == 255 for x in range(*desk.COL_RIGHT)
               for y in range(desk.PAGE_BOTTOM, desk.STRIP_TOP))


def test_a_tally_is_the_label_role_12px_after_its_heading(monkeypatch):
    assert desk.TALLY_GAP == 12
    frame = demo.frame("habits")
    counts = frame["habits"]["counts"]
    trace = _trace(monkeypatch)
    _image(frame)
    for tally in (f"{counts['habits_done']}/{counts['habits_total']}",
                  f"{counts['tasks_done']}/{counts['tasks_total']}"):
        assert ("label", 20, tally) in trace
        assert ("item", 24, tally) not in trace


def test_a_habit_ring_is_the_today_rings_loop_turned_by_the_rows_seed():
    for seed in (0, 30, 60, 61, 4_000_000_000):
        assert desk._ring_start(seed) == pytest.approx(math.radians(-130 + seed % 61))

    def ring(seed: int, filled: bool = False) -> bytes:
        page = desk._Page()
        desk._ring(page, 100, 100, desk.MARK_PX, seed, filled=filled)
        return page.ink.tobytes()

    assert ring(7) == ring(7 + 61) and ring(7, True) == ring(7 + 61, True)
    assert ring(7) != ring(8) and ring(7, True) != ring(8, True)
    # The loop overruns where it closes, its radii drifting as the today
    # ring's do, so its ends do not meet.
    loop = desk._pen_loop(0, 0, 10, 10, desk._ring_start(7))[0]
    assert math.dist(loop[0], loop[-1]) > 1
    # The demo's habits carry no uid, so each turns by its title's seed.
    frame = demo.frame("habits", done=0)
    seeds = [desk._row_seed(r) for r in frame["habits"]["habits"]]
    assert seeds == [marks.seed_of(r["text"]) for r in frame["habits"]["habits"]]


def test_the_highlighter_never_reaches_left_of_x_16():
    assert desk.SWIPE_MIN_X == 16
    frame = demo.frame("now")
    page = desk._Page()
    desk._now(page, frame)
    # The Now headline's swipe, which would start at about x 10.
    assert min(x for poly in page.swipes for x, _ in poly) == pytest.approx(16)
    img = _image(frame).convert("L")
    assert all(img.getpixel((x, y)) == 255 for x in range(16) for y in range(desk.STRIP_TOP))


def test_a_day_longer_than_the_list_ends_in_a_count(monkeypatch):
    rows = [{"kind": "habit", "title": f"Habit {i}", "done": False} for i in range(2)]
    rows += [{"kind": "task", "title": f"Task {i}", "done": False, "source_id": "comp-i",
              "estimate_minutes": None} for i in range(10)]
    frame = F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=list(demo.LISTS), rows=rows,
        planned=True, desk=True)
    planned, missed = desk._plan_list(frame["habits"], frame["habits"]["next"])
    assert missed and len(planned) < desk.LIST_LINES
    trace = _trace(monkeypatch)
    _image(frame)
    assert ("item", 24, f"+{missed}") in trace


def test_the_count_takes_the_line_after_the_last_row(monkeypatch):
    """A focus task, five habits and three more tasks: the tasks' heading
    would get one row with the count over it, so the count takes that line."""
    rows = [{"kind": "habit", "title": f"Habit {i}", "done": True} for i in range(5)]
    rows += [{"kind": "task", "title": f"Task {i}", "done": False, "source_id": "comp-i",
              "estimate_minutes": None} for i in range(4)]
    frame = F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=list(demo.LISTS), rows=rows,
        planned=True, desk=True)
    block = frame["habits"]
    assert block["next"]["text"] == "Task 0"
    planned, missed = desk._plan_list(block, block["next"])
    assert missed == 3
    assert [kind for kind, _ in planned] == ["heading"] + ["row"] * 5
    trace = _trace(monkeypatch)
    _image(frame)
    items = [text for role, _, text in trace if role == "item"]
    assert items == [f"Habit {i}" for i in range(5)] + ["+3"]


def _list_block(habits: int, tasks: int, habits_hidden: int, tasks_hidden: int) -> dict:
    return {
        "heading": "Habits", "day_heading": "Today",
        "habits": [{"text": f"Habit {i}", "kind": "habit", "done": False} for i in range(habits)],
        "tasks": [{"text": f"Task {i}", "kind": "task", "done": False} for i in range(tasks)],
        "habits_hidden": habits_hidden, "tasks_hidden": tasks_hidden,
        "counts": {"habits_done": 0, "habits_total": habits + habits_hidden,
                   "tasks_done": 0, "tasks_total": tasks + tasks_hidden},
    }


def test_the_count_never_shares_a_line_and_counts_every_row_left_out():
    for habits, tasks, on, hh, th in itertools.product(
            range(10), range(10), ("habit", "task", None), range(3), range(3)):
        if (on == "habit" and not habits) or (on == "task" and not tasks):
            continue
        block = _list_block(habits, tasks, hh, th)
        focus = {"kind": on} if on else None
        lines, missed = desk._plan_list(block, focus)
        case = (habits, tasks, on, hh, th)
        assert len(lines) <= desk.LIST_LINES, case
        # The count is drawn on the line after the last: never over a row.
        if missed:
            assert len(lines) < desk.LIST_LINES, case
        assert not lines or lines[-1][0] == "row", case
        shown = sum(kind == "row" for kind, _ in lines)
        assert shown + missed == habits + tasks + hh + th - (on is not None), case


def test_a_long_row_title_is_cut_to_the_row(monkeypatch):
    title = "Annotated bibliography for the Comp I research paper, with every source"
    rows = [{"kind": "task", "title": "Analysis essay outline", "done": False},
            {"kind": "task", "title": title, "done": True}]
    frame = F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=list(demo.LISTS), rows=rows,
        planned=True, desk=True)
    trace = _trace(monkeypatch)
    _image(frame)
    cut = [text for role, _, text in trace if role == "item" and text.endswith("…")]
    assert len(cut) == 1 and title.startswith(cut[0][:-1])
    assert desk._len("item", cut[0]) <= desk.COL_RIGHT[1] - desk.ROW_TEXT_X


# Decision 3: a done row the display's hide-done settings hide is never drawn.
@pytest.mark.parametrize("hide_habits,hide_tasks", list(itertools.product((False, True), repeat=2)))
@pytest.mark.parametrize("done", range(len(demo.ROWS) + 1))
def test_today_on_the_desk_draws_no_done_row_its_settings_hide(monkeypatch, done, hide_habits,
                                                                hide_tasks):
    display = {**demo.DISPLAY, "mode": "habits", "hide_done_habits": hide_habits,
               "hide_done_tasks": hide_tasks}
    rows = demo.rows(done)
    frame = F.build_frame(display=display, day=demo.DAY, generated_at="t", language="en",
                          time_format="12h", sources=list(demo.LISTS), rows=rows,
                          planned=True, desk=True)
    trace = _trace(monkeypatch)
    R.render_frame(frame, width=800, height=480, fmt="raw", face="desk")
    drawn = {text for role, _, text in trace if role in ("item", "focus")}
    for row in rows:
        if not row["done"]:
            continue
        hidden = hide_habits if row["kind"] == "habit" else hide_tasks
        # Hidden: not drawn. Not hidden: drawn, so the setting and not the
        # layout is what took it away.
        assert (row["title"] in drawn) is not hidden, (row["title"], hidden)


# ── the frame's desk keys, and mark_seed ──────────────────────────────────────

def test_mark_seed_is_the_apps_task_key_seed_and_the_uid_stays_out():
    frame = demo.frame("habits", done=0)
    rows = {r["text"]: r for r in frame["habits"]["habits"] + frame["habits"]["tasks"]}
    for kind, title, list_id, uid, _ in demo.ROWS:
        row = rows[title]
        if uid is None:
            assert "mark_seed" not in row
            assert desk._row_seed(row) == marks.seed_of(title)
        else:
            assert row["mark_seed"] == marks.seed_of(f"{list_id}\u0000{uid}")
            assert desk._row_seed(row) == row["mark_seed"]
    body = json.dumps(frame)
    assert '"uid"' not in body and '"list"' not in body
    assert not any(uid and uid in body for *_, uid, _ in demo.ROWS)


def _habit_day(habit_minutes) -> list[dict]:
    return [
        {"kind": "habit", "title": "Water the plants", "done": False,
         "estimate_minutes": habit_minutes},
        {"kind": "task", "title": "Write report", "done": False, "source_id": "comp-i",
         "estimate_minutes": 30},
    ]


def _desk_habits(rows: list[dict]) -> dict:
    return F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=list(demo.LISTS), rows=rows,
        planned=True, desk=True)["habits"]


@pytest.mark.parametrize("minutes", [None, 0])
def test_the_desk_next_skips_an_untimed_habit(minutes):
    assert F.untimed_habit(_habit_day(minutes)[0])
    block = _desk_habits(_habit_day(minutes))
    assert block["next"]["text"] == "Write report"
    # The habit is still listed: only the "next" pick leaves it out.
    assert [h["text"] for h in block["habits"]] == ["Water the plants"]


def test_the_desk_next_can_be_a_timed_habit():
    rows = _habit_day(20)
    assert not F.untimed_habit(rows[0])
    assert _desk_habits(rows)["next"]["text"] == "Water the plants"


def test_the_desk_next_is_the_first_timed_row_and_the_list_draws_the_rest(monkeypatch):
    """An untimed habit first in the plan, then a timed habit, then a task: the
    next is the timed habit, and the list draws the other two rows — the focus
    row once, in the slot, and not again in the list."""
    rows = [
        {"kind": "habit", "title": "Water the plants", "done": False,
         "estimate_minutes": None},
        {"kind": "habit", "title": "Read", "done": False, "estimate_minutes": 20},
        {"kind": "task", "title": "Write report", "done": False, "source_id": "comp-i",
         "estimate_minutes": 30},
    ]
    frame = F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=list(demo.LISTS), rows=rows,
        planned=True, desk=True)
    block = frame["habits"]
    assert block["next"]["text"] == "Read"
    planned, missed = desk._plan_list(block, block["next"])
    assert missed == 0
    assert [v[0]["text"] for kind, v in planned if kind == "row"] == [
        "Water the plants", "Write report"]
    trace = _trace(monkeypatch)
    _image(frame)
    assert [t for role, _, t in trace if role == "item"] == ["Water the plants", "Write report"]
    assert [t for role, _, t in trace if role == "focus"] == ["Read"]


def test_the_desk_next_falls_back_to_an_untimed_habit_left_open(monkeypatch):
    """With nothing timed open, the untimed habit is the last thing left: it is
    the next, and the slot does not say the day is done."""
    rows = [
        {"kind": "habit", "title": "Water the plants", "done": False,
         "estimate_minutes": None},
        {"kind": "task", "title": "Write report", "done": True, "source_id": "comp-i",
         "estimate_minutes": 30},
    ]
    frame = F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=list(demo.LISTS), rows=rows,
        planned=True, desk=True)
    block = frame["habits"]
    assert block["next"]["text"] == "Water the plants"
    trace = _trace(monkeypatch)
    _image(frame)
    focus = [t for role, _, t in trace if role == "focus"]
    assert focus == ["Water the plants"]
    assert block["all_done_text"] not in focus
    # And the list does not draw it a second time.
    assert "Water the plants" not in [t for role, _, t in trace if role == "item"]


def test_the_desk_next_is_an_only_untimed_habit_not_the_empty_text(monkeypatch):
    rows = [{"kind": "habit", "title": "Water the plants", "done": False,
             "estimate_minutes": 0}]
    frame = F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=list(demo.LISTS), rows=rows,
        planned=True, desk=True)
    block = frame["habits"]
    assert block["next"]["text"] == "Water the plants"
    trace = _trace(monkeypatch)
    _image(frame)
    focus = [t for role, _, t in trace if role == "focus"]
    assert focus == ["Water the plants"]
    assert block["empty_text"] not in focus


def test_untimed_habit_means_a_habit_with_no_time_only():
    assert F.untimed_habit({"kind": "habit"})
    assert not F.untimed_habit({"kind": "habit", "estimate_minutes": 5})
    assert not F.untimed_habit({"kind": "task", "estimate_minutes": None})
    assert not F.untimed_habit({"kind": "note", "estimate_minutes": 0})


@pytest.mark.parametrize("minutes", [None, 0])
def test_the_wall_now_face_still_includes_an_untimed_habit(minutes):
    """`build_now` is the wall's Now face and stays as it was: legacy wall frames
    are byte-identical, so an untimed habit first in the plan is still the one
    it is on."""
    now = F.build_now(rows=_habit_day(minutes), planned=True, language="en")
    assert now["current"]["text"] == "Water the plants"


def test_the_keys_of_a_frame_without_desk_are_unchanged_by_untimed_habits():
    rows = _habit_day(None)
    plain = F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=list(demo.LISTS), rows=rows,
        planned=True)
    assert "next" not in plain["habits"]


def test_the_desk_keys_are_opt_in():
    kwargs = dict(day=demo.DAY, generated_at="t", language="en", time_format="12h",
                  sources=list(demo.LISTS), rows=demo.rows(3), planned=True)
    display = {**demo.DISPLAY, "mode": "habits"}
    plain = F.build_frame(display=display, **kwargs)
    deskf = F.build_frame(display=display, desk=True, **kwargs)
    for key in ("next", "weekday", "date"):
        assert key not in plain["habits"]
    assert not any("mark_seed" in r for r in plain["habits"]["tasks"])
    # The desk's next mirrors the app's focus card, which skips untimed habits.
    assert deskf["habits"]["next"] == F.build_now(
        rows=[r for r in demo.rows(3) if not F.untimed_habit(r)], planned=True,
        language="en")["current"]
    assert (deskf["habits"]["weekday"], deskf["habits"]["date"]) == ("Wednesday", "Nov 25")
    assert F.desk_date("2026-11-25", "de") == ("Mittwoch", "25. Nov.")


# Decision 16: with `desk=False` a token frame is the body and ETag it was. Taken
# from the frame code before the desk keys were added (rows carry list and uid,
# which the token route does not pass yet, to show they change nothing).
_TOKEN_FRAMES = {
    "habits": ("cedc62f7cbb4af1d0ad61386680b2948c7a4e4480334d9f423f8ff58b3f089cc",
               "2a9036be72df6f09b8e8a4df6cd15864"),
    "now": ("7973334d2b20226f58af3c07afce9c958914002b182db8e62a497ec6c8e61e8c",
            "9f33450362d29df91c318083ada201eb"),
    "calendar": ("8c19b8fadf387a9ac9ea96ea9b6cf28f07d8d50872bcfe83ba8d6e5a2799c1a7",
                 "470b495ee74cbbcff9cef0cc91cbc605"),
}


def _token_frame(mode, **desk_kw):
    display = {"name": "Hallway", "mode": mode, "palette": "eink",
               "refresh_seconds": 300, "rotation": 0,
               "hide_done_habits": False, "hide_done_tasks": True}
    rows = [
        {"kind": "task", "title": "Invoice", "done": True, "source_id": "work",
         "estimate_minutes": 30, "list": "work", "uid": "u-1"},
        {"kind": "habit", "title": "Stretch", "done": False, "source_id": None,
         "estimate_minutes": None},
        {"kind": "task", "title": "Call the bank", "done": False, "source_id": "work",
         "estimate_minutes": 90, "list": "work", "uid": "u-2"},
    ]
    return F.build_frame(
        display=display, day="2026-11-25", generated_at="2026-11-25T12:00:00Z",
        language="de", time_format="12h",
        sources=[{"id": "work", "name": "Work", "color": None}],
        events=[{"day": "2026-11-25", "summary": "Standup", "start": "2026-11-25T09:30:00",
                 "all_day": False, "source": "work", "continued": False}],
        rows=rows, planned=True, **desk_kw)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("desk_kw", [{}, {"desk": False}])
def test_a_token_frame_is_the_bytes_and_etag_it_was(mode, desk_kw):
    frame = _token_frame(mode, **desk_kw)
    # The body as JSONResponse writes it, and the ETag as app._etag_response
    # computes it.
    body = json.dumps(frame, ensure_ascii=False, allow_nan=False, indent=None,
                      separators=(",", ":")).encode()
    stable = {k: v for k, v in frame.items() if k != "generated_at"}
    etag = hashlib.sha256(
        json.dumps(stable, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]
    assert (hashlib.sha256(body).hexdigest(), etag) == _TOKEN_FRAMES[mode]


# Every legacy face, palette and format, by hash, as rendered before the desk
# face was added to render_frame. A Pillow or FreeType upgrade that moves a glyph
# moves these too; regenerate them from that upgrade's commit, never from a
# change to the display code.
_LEGACY = {
    "calendar/eink/png/0/-/0": "1819f87a7762f535",
    "calendar/eink/raw/0/-/0": "c998f70e8644c155",
    "calendar/eink/bmp/90/-/0": "1de32a79ecad92a0",
    "calendar/eink/raw/180/tabs/0": "dd8bd71bf8731bb1",
    "calendar/eink/png/0/tabs/0": "423cc5f9c8c1a8fc",
    "calendar/eink/raw/270/-/1": "5ccfc585db3e6374",
    "calendar/color/png/0/-/0": "37f72e25c690ebb0",
    "calendar/color/raw/0/-/0": "c998f70e8644c155",
    "calendar/color/bmp/90/-/0": "38c5312f4399d117",
    "calendar/color/raw/180/tabs/0": "dd8bd71bf8731bb1",
    "calendar/color/png/0/tabs/0": "b0d8c695b12952c5",
    "calendar/color/raw/270/-/1": "5ccfc585db3e6374",
    "habits/eink/png/0/-/0": "452a955f1e5268af",
    "habits/eink/raw/0/-/0": "f25f3c96359fb945",
    "habits/eink/bmp/90/-/0": "96de0eeec7af2caa",
    "habits/eink/raw/180/tabs/0": "9bf7157e5f2d1a79",
    "habits/eink/png/0/tabs/0": "0a88be33c39c94ab",
    "habits/eink/raw/270/-/1": "dccb25670f7a04b1",
    "habits/color/png/0/-/0": "d24e23606af56939",
    "habits/color/raw/0/-/0": "f25f3c96359fb945",
    "habits/color/bmp/90/-/0": "d502e90de53db509",
    "habits/color/raw/180/tabs/0": "9bf7157e5f2d1a79",
    "habits/color/png/0/tabs/0": "fd230af0ade58fd0",
    "habits/color/raw/270/-/1": "dccb25670f7a04b1",
    "now/eink/png/0/-/0": "d08a4a838206c36e",
    "now/eink/raw/0/-/0": "8c23ba9514fbb996",
    "now/eink/bmp/90/-/0": "622cdfb95b933907",
    "now/eink/raw/180/tabs/0": "053a0eefd9407735",
    "now/eink/png/0/tabs/0": "1c7293d8cb92d24a",
    "now/eink/raw/270/-/1": "c6e18a56b5ba8e74",
    "now/color/png/0/-/0": "e70c6075f1d469b8",
    "now/color/raw/0/-/0": "8c23ba9514fbb996",
    "now/color/bmp/90/-/0": "9fa53c0c6b4a007e",
    "now/color/raw/180/tabs/0": "053a0eefd9407735",
    "now/color/png/0/tabs/0": "2209d9e7335bf35d",
    "now/color/raw/270/-/1": "c6e18a56b5ba8e74",
}
_LEGACY_CASES = (
    ("png", 0, None, False), ("raw", 0, None, False), ("bmp", 90, None, False),
    ("raw", 180, "tabs", False), ("png", 0, "tabs", False), ("raw", 270, None, True),
)


def _legacy_frame(mode, palette):
    day = "2026-11-25"
    display = {"name": "Hallway", "mode": mode, "palette": palette,
               "refresh_seconds": 300, "rotation": 0,
               "hide_done_habits": False, "hide_done_tasks": False}
    rows = [
        {"kind": "habit", "title": "Stretch", "done": True},
        {"kind": "task", "title": "Invoice the March work", "done": True,
         "source_id": "a", "estimate_minutes": 30},
        {"kind": "task", "title": "Renew the buildings insurance", "done": False,
         "source_id": "a", "estimate_minutes": 90},
        {"kind": "habit", "title": "Read", "done": False},
    ]
    events = [
        {"day": day, "summary": "Standup", "start": f"{day}T09:00:00",
         "all_day": False, "source": "a", "continued": False},
        {"day": "2026-11-26", "summary": "Holiday", "start": "2026-11-26",
         "all_day": True, "source": "b", "continued": False},
    ]
    return F.build_frame(
        display=display, day=day, generated_at="t", language="en", time_format="12h",
        sources=[{"id": "a", "name": "Work", "color": "#3B82F6"},
                 {"id": "b", "name": "Home", "color": "#10B981"}],
        events=events, rows=rows, planned=True)


def test_every_legacy_render_is_the_bytes_it_was():
    got = {}
    for mode in MODES:
        for palette in ("eink", "color"):
            frame = _legacy_frame(mode, palette)
            for fmt, rotation, tabs, invert in _LEGACY_CASES:
                body, _ = R.render_frame(
                    frame, width=800, height=480, rotation=rotation, fmt=fmt,
                    invert=invert, tabs=F.tab_labels("en") if tabs else None)
                key = f"{mode}/{palette}/{fmt}/{rotation}/{tabs or '-'}/{int(invert)}"
                got[key] = hashlib.sha256(body).hexdigest()[:16]
    assert len(got) == 36
    assert got == _LEGACY


# ── render_frame's desk face, and its refusals ────────────────────────────────

@pytest.mark.parametrize("kwargs", [
    {"palette": "mono"},
    {"drawing": Image.new("1", desk.DRAWING_SIZE, 1)},
    {"face": "wall"},
    {"face": "desk", "width": 640, "height": 384},
    {"face": "desk", "rotation": 90},
    {"face": "desk", "rotation": 270},
    {"face": "desk", "tabs": ("Today", "Now", "Calendar")},
    {"face": "desk", "palette": "grey4", "fmt": "raw"},
    {"face": "desk", "palette": "color"},
    {"face": "desk", "invert": True},
    {"face": "desk", "fmt": "gif"},
    {"face": "desk", "drawing": Image.new("L", desk.DRAWING_SIZE, 255)},
    {"face": "desk", "drawing": Image.new("1", (200, 280), 1)},
    {"face": "desk", "palette": "grey4", "drawing": Image.new("1", desk.DRAWING_SIZE, 1)},
    {"face": "desk", "palette": "grey4", "drawing": Image.new("L", desk.DRAWING_SIZE, 100)},
])
def test_render_frame_refuses_what_the_desk_face_does_not_draw(kwargs):
    args = {"width": 800, "height": 480, "fmt": "png", **kwargs}
    with pytest.raises(ValueError):
        R.render_frame(demo.frame("habits"), **args)


def test_render_frame_refuses_a_today_frame_built_without_the_desk_keys():
    def today(**desk_kw):
        return F.build_frame(
            display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
            language="en", time_format="12h", sources=list(demo.LISTS),
            rows=[{"kind": "task", "title": "Task", "done": False}], planned=True, **desk_kw)

    with pytest.raises(ValueError, match="desk=True"):
        R.render_frame(today(), width=800, height=480, fmt="png", face="desk")
    R.render_frame(today(desk=True), width=800, height=480, fmt="png", face="desk")


def test_invert_flips_the_desk_raw_as_it_does_the_legacy_one():
    frame = demo.frame("now")
    raw = R.render_frame(frame, width=800, height=480, fmt="raw", face="desk")[0]
    inverted = R.render_frame(frame, width=800, height=480, fmt="raw", face="desk",
                              invert=True)[0]
    assert inverted == bytes(b ^ 0xFF for b in raw)


def test_the_same_frame_is_the_same_bytes():
    frame = demo.frame("habits")
    drawing = _drawing(frame, "mono")
    a = R.render_frame(frame, width=800, height=480, fmt="png", face="desk",
                       drawing=drawing)
    b = R.render_frame(demo.frame("habits"), width=800, height=480, fmt="png",
                       face="desk", drawing=_drawing(frame, "mono"))
    assert a == b


# ── the drawing's state ───────────────────────────────────────────────────────

def test_day_state_reads_the_frames_own_counts():
    from smylted.drawing import DayState
    from smylted.drawing.state import MAX_REWARDS

    assert desk.MAX_REWARDS == MAX_REWARDS
    half = desk.day_state(demo.frame("habits", done=3))
    assert half == {"progress": 0.5, "rewards": 3, "focus_active": False, "all_done": False,
                    "nothing_planned": False, "overdue": 0, "hour": desk.DRAWING_HOUR}
    DayState(**half)
    done = desk.day_state(demo.frame("habits", done=6))
    assert done["all_done"] and done["progress"] == 1.0 and done["rewards"] == 6
    empty = F.build_frame(
        display={**demo.DISPLAY, "mode": "habits"}, day=demo.DAY, generated_at="t",
        language="en", time_format="12h", sources=[], rows=[], planned=True, desk=True)
    assert desk.day_state(empty)["nothing_planned"]
    assert desk.day_state(demo.frame("now", done=3))["progress"] == 0.5
