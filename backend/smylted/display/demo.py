"""The desk face's demo day, for the previews (`preview.py`). Nothing of the
owner's: his own data reaches the desk face through Settings → Developer.

The four tasks, their lists and "11:59 PM" are the approved Field notes Today
mockup's. Everything the mockup does not name is a visible `[placeholder: …]`,
because every word the owner reads on a preview is either his or marked as not
yet written: the display's name, the two habits and the holiday.

The day is plan-ordered as the mockup lists it, with the habits between the
tasks, so the three previews of Today step through it: nothing done, the first
three rows done (two tasks struck, a habit kept, and the next task under the
highlighter) and all six done. Hide-done is off, so the strikes show; the
owner's own default hides them (`schema.sql`), which the lead says on the
review page rather than here.

The calendar is a month of the same lists around the demo day: the classes on
their weekdays, the mockup's due times, an all-day day, a three-day span and a
day with four events, over four calendars, one per treatment.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import frame as frame_mod

DAY = "2026-11-25"
# The drawing's salt for the demo: it picks nothing but the demo's marks.
SALT = "smylte-desk-demo"
GENERATED_AT_TIME = "T12:00:00Z"
LANGUAGE = "en"
TIME_FORMAT = "12h"

DISPLAY = {
    "name": "[placeholder: display name]",
    "palette": "eink", "refresh_seconds": 300, "rotation": 0,
    # Off, so the previews show the strikes (see the module docstring).
    "hide_done_habits": False, "hide_done_tasks": False,
}

LISTS = (
    {"id": "comp-i", "name": "Comp I", "color": None},
    {"id": "yearbook", "name": "Yearbook", "color": None},
    {"id": "psych", "name": "Psych", "color": None},
)
HOLIDAYS = {"id": "holidays", "name": "[placeholder: holiday calendar]", "color": None}

# The day, in plan order: (kind, title, list, uid, estimate in minutes).
ROWS = (
    ("task", "Annotated bibliography", "comp-i", "demo-1", 45),
    ("task", "Finish 18-19 Academics spread", "yearbook", "demo-2", 90),
    ("habit", "[placeholder: first habit]", None, None, None),
    ("task", "Analysis essay outline", "comp-i", "demo-3", 60),
    ("task", "Psych Unit 5 review", "psych", "demo-4", 30),
    ("habit", "[placeholder: second habit]", None, None, None),
)
# How many of ROWS are done, front first, in each preview of Today.
DONE = {"0": 0, "half": 3, "all": len(ROWS)}


def rows(done: int) -> list[dict[str, Any]]:
    """The day's rows with the first `done` of them done, shaped as the
    service hands them to `frame.build_frame`, plus the list and uid the desk's
    `mark_seed` is computed from."""
    out = []
    for i, (kind, title, list_id, uid, minutes) in enumerate(ROWS):
        row: dict[str, Any] = {
            "kind": kind, "title": title, "done": i < done,
            "source_id": list_id, "estimate_minutes": minutes,
        }
        if list_id is not None:
            row.update({"list": list_id, "uid": uid})
        out.append(row)
    return out


def _event(day: date, summary: str, source: str, *, clock: str | None = None,
           continued: bool = False) -> dict[str, Any]:
    return {
        "day": day.isoformat(),
        "summary": summary,
        "start": day.isoformat() + (f"T{clock}:00" if clock else ""),
        "all_day": clock is None,
        "source": source,
        "continued": continued,
    }


def events(day: str) -> list[dict[str, Any]]:
    """A month of the demo's events around `day`, as `_display_events` shapes
    them (one entry per day an event covers)."""
    anchor = date.fromisoformat(day)
    first = anchor.replace(day=1)
    out = []
    d = first
    while d.month == first.month:
        weekday = d.isoweekday()            # Monday 1 … Sunday 7
        if weekday in (1, 3):
            out.append(_event(d, "Comp I", "comp-i", clock="09:30"))
        if weekday in (2, 4):
            out.append(_event(d, "Psych", "psych", clock="11:00"))
        if weekday == 5:
            out.append(_event(d, "Yearbook", "yearbook", clock="15:30"))
        d += timedelta(days=1)
    # The fourth Thursday: a holiday, all day, on a calendar of its own.
    thursdays = [first + timedelta(days=i) for i in range(28)
                 if (first + timedelta(days=i)).isoweekday() == 4]
    holiday = thursdays[3]
    out = [e for e in out if e["day"] != holiday.isoformat()]
    out.append(_event(holiday, "[placeholder: holiday]", "holidays"))
    # A three-day span from the 18th, and two more on its first day.
    span = first.replace(day=18)
    for i in range(3):
        out.append(_event(span + timedelta(days=i), "Finish 18-19 Academics spread",
                          "yearbook", continued=i > 0))
    out.append(_event(span, "Yearbook", "yearbook", clock="12:00"))
    out.append(_event(span, "Psych Unit 5 review", "psych", clock="16:00"))
    # The mockup's due times, around the demo day.
    out.append(_event(anchor, "Annotated bibliography", "comp-i", clock="23:59"))
    out.append(_event(anchor - timedelta(days=1), "Psych Unit 5 review", "psych"))
    out.append(_event(anchor + timedelta(days=2), "Analysis essay outline", "comp-i",
                      clock="23:59"))
    return out


def frame(mode: str, *, done: int = DONE["half"], day: str = DAY) -> dict[str, Any]:
    """The demo frame for one view, built as the desk route will build it
    (`desk=True`)."""
    if mode in ("habits", "now"):
        return frame_mod.build_frame(
            display={**DISPLAY, "mode": mode}, day=day, generated_at=day + GENERATED_AT_TIME,
            language=LANGUAGE, time_format=TIME_FORMAT, sources=list(LISTS),
            rows=rows(done), planned=True, desk=True)
    return frame_mod.build_frame(
        display={**DISPLAY, "mode": mode}, day=day, generated_at=day + GENERATED_AT_TIME,
        language=LANGUAGE, time_format=TIME_FORMAT, sources=[*LISTS, HOLIDAYS],
        events=events(day), desk=True)
