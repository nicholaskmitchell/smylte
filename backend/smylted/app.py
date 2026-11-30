"""FastAPI application: HTTP + SSE over the service, plus the background sync loop.

Route reads are pure SQL (via the service); writes go straight through to
Radicale. The app owns one service instance (one DAV client, one SQLite conn, one
engine), created at startup and torn down at shutdown.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import math
import logging
import os
import re
import secrets
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from .access import AccessVerifier
from .auth import Authenticator, HashBudget, RateLimiter, hash_password, limiter_key
from .config import Settings, normalize_dav_url
from .db import store
from .display import frame as frame_mod
from .drawing import drawing_payload
from .display import desk as desk_face
from .display import render
from .notify.rules import TRIGGERS as NOTIFY_TRIGGERS
from .dav.errors import AuthError as DavAuthError
from .dav.errors import DavError
from .dav.errors import NotFound as DavNotFound
from .dav.xml import XML_SAFE_PATTERN_SCALAR, clean_color
from .ical.read import normalize_offset
from .ical import PRIORITY, EventEdit, TaskEdit, rrule_from_spec
from .csp import CSPMiddleware, policy_for_index
from .limits import BodySizeLimitMiddleware
from .mail.redact import redact_exc
from .mail.runtime import build_runtime as build_mail_runtime
from .mail.secrets import SecretStoreError
from .scheduling import SlotTaken
from . import logredact
from . import share as share_mod
from .service import (
    DisplayViewsOff, SmylteService, day_key, priority_from_label,
    # The weekday vocabulary, imported rather than restated. `service._WEEKDAYS`
    # is documented as the ONE place those names and Python's numbering meet, and
    # a copy of the seven strings at this edge is exactly the second mapping that
    # comment forbids — it would drift the first time one of them was touched.
    _WEEKDAYS as _WEEKDAY_NAMES,
)
from .sync.engine import ConflictError

log = logging.getLogger("smylted")


# ── request models ───────────────────────────────────────────────────────────

class Login(BaseModel):
    # Bounded like every other model here. Unbounded, a rejected guess could
    # still make the server hash a multi-megabyte body — and this is the one
    # route an unauthenticated caller can drive.
    username: str = Field(max_length=256)
    password: str = Field(max_length=1024)


# A collection name goes onto the wire as XML text in a PROPPATCH/MKCALENDAR
# body, and lxml refuses what XML cannot carry at assignment time with a bare
# ValueError (or a UnicodeEncodeError) — outside the DavError taxonomy, so it
# escaped every handler and came back as a 500. JSON happily carries them, and
# these names are routinely pasted from other CalDAV clients, so reject them here
# where the client still gets an answer it can act on. Length is bounded like
# every other model.
#
# The character class is dav.xml's, not a copy: the same rule has to hold at this
# edge, in the MCP tool schemas, and in the DAV backstop, and keeping three
# hand-written copies in step is what previously let them drift.
CollectionName = Annotated[
    str,
    Field(min_length=1, max_length=200, pattern=XML_SAFE_PATTERN_SCALAR),
]

# The same rule for item text. A collection name was guarded and a task summary
# was not, so the app could write a SUMMARY its OWN read path cannot parse:
# Radicale copies item bytes verbatim into <C:calendar-data>, and one U+FFFE
# there makes the multistatus unparseable. The sharpest way in is anonymous —
# PublicBook.name and .notes become the booked event's SUMMARY and DESCRIPTION.
# No length bound here: the callers set their own, which differ per field.
XmlSafeText = Annotated[str, Field(pattern=XML_SAFE_PATTERN_SCALAR)]

# An opaque identifier a client hands back — a collection id, a UID, a
# `list\0uid` task key, a day name in a booking link's availability. Bounded
# for one reason that is easy to miss: pydantic refuses a lone surrogate
# (`"\ud800"`) only for a `str` that carries a constraint, because that is what
# routes it through the Rust conversion. A bare `str`, a `list[str]` element or
# a `dict[str, str]` value is accepted verbatim. For the settings blob the write
# then LANDS — the store escapes with `ensure_ascii=True` — and every later GET
# and PUT of /api/settings dies in Starlette's renderer with UnicodeEncodeError
# until the poisoned key is overwritten wholesale. The same class the models
# below guard against for non-finite floats, and the same shape of fix: a
# constraint at the edge. dav/xml.py documents the reliance this makes true.
Id = Annotated[str, Field(min_length=1, max_length=512)]


class CreateList(BaseModel):
    name: CollectionName
    color: str | None = None          # #RRGGBB or #RRGGBBAA


class EditList(BaseModel):
    name: CollectionName | None = None
    color: str | None = None          # explicit null clears the color


# A reorder carries every collection, so the bound is "more lists than anyone
# has". Unbounded, one request made the server resolve AND PROPPATCH once per
# element inside the write lock — the same reason ReorderTasks.items is bounded.
_MAX_REORDER_LISTS = 1_000


class ReorderLists(BaseModel):
    # every shown collection, in the new order
    ids: list[Id] = Field(max_length=_MAX_REORDER_LISTS)


# A reorder carries every task on the account, so the bound is "more tasks than
# anyone has" rather than a page size. It exists so a hand-rolled request can't
# make the server walk an unbounded list inside the write lock.
_MAX_REORDER_TASKS = 20_000


class ReorderEntry(BaseModel):
    list: Id                          # the list id the task lives in
    uid: Id


class ReorderTasks(BaseModel):
    """Every task the client holds, in the order it wants them.

    The whole sequence rather than the moved task alone, and across every list
    rather than one at a time. The tasks pane has no single-list mode — it is
    always the merged view — so a manual order has to be comparable between
    lists, and the client already holds every task of every list. Sending only
    the visible ones would leave a hidden list's rows carrying stale positions
    that interleave arbitrarily the moment it is shown again.

    That also makes positions plain 1..N integers: no fractional midpoints to
    exhaust, no renormalization pass, and nothing left null once a drag lands.
    """

    items: list[ReorderEntry] = Field(max_length=_MAX_REORDER_TASKS)


def _check_color(color: str | None) -> None:
    # One pattern for both directions — see dav/xml.py. The read path used to
    # have no check at all, so the app refused to WRITE what it happily read
    # back and handed to the SPA's inline styles.
    if color is not None and clean_color(color) is None:
        raise HTTPException(422, "color must be #RRGGBB or #RRGGBBAA")


class CreateTask(BaseModel):
    summary: XmlSafeText
    notes: XmlSafeText | None = None
    priority: str | None = None       # none|low|medium|high
    due: str | None = None            # ISO date or datetime
    start: str | None = None
    tags: list[XmlSafeText] | None = None
    parent: Id | None = None          # parent task UID (subtask/checklist item)
    client_id: str | None = None      # idempotency: a replayed create reuses the slug
    # "Notify me this many minutes before." App-only (a sidecar column, not a
    # VALARM — see the schema comment), so it is applied after the wire create
    # rather than carried in the iCalendar body.
    notify_minutes_before: int | None = Field(default=None, ge=0, le=10080)


# The client-supplied creation id becomes the resource's href slug, so it must
# stay in Radicale's canonical URL-safe form (plain hex — see engine.create_task).
#
# `fullmatch`, not `match`. Python's `$` matches at end-of-string OR just before
# a trailing newline, so `re.match(r"^[0-9a-f]{16,64}$", "0"*16 + "\n")` succeeds
# — a validator whose own message says "hex characters" admitting a control byte
# into a URL path. urlsplit then strips the newline, so the two ids address one
# resource while carrying different UIDs. See the pin for where that ends up.
_CLIENT_ID_RE = re.compile(r"[0-9a-f]{16,64}")


def _check_client_id(cid: str | None) -> None:
    if cid is not None and not _CLIENT_ID_RE.fullmatch(cid):
        raise HTTPException(422, "client_id must be 16-64 lowercase hex characters")


def _check_day(day: str) -> str:
    """A day-plan path parameter, or 422.

    `service.day_key` is imported rather than restated as a route-level pattern.
    A pattern could pin the SHAPE but not the day — "2026-02-30" is exactly four
    digits, two digits, two digits, and is not a date — so the calendar check has
    to run in Python regardless, and splitting one rule across a constraint and a
    function is how the edge and the store end up disagreeing about which strings
    name the same day. This string is a primary key; it gets one definition."""
    try:
        return day_key(day)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


# How long a session may live, as the Settings menu offers it. An allowlist
# rather than a range: this is a security-relevant field reachable through
# PUT /api/settings, and a bounds check still lets a hand-edited blob — or an
# older client — ask for a century. "Never" is a very long TTL rather than a
# token without `exp`: an exp-less JWT is immortal, and the revocation sweep
# retires entries by their token's own expiry, so logout would leak forever.
SESSION_TTL_NEVER = 10 * 365 * 24 * 3600
_SESSION_TTLS = frozenset({24 * 3600, 7 * 24 * 3600, 30 * 24 * 3600, SESSION_TTL_NEVER})


def _check_session_ttl(ttl: int | None) -> None:
    # `bool` is an int subclass, and JSON `true` would otherwise read as 1.
    if ttl is None:
        return
    if isinstance(ttl, bool) or ttl not in _SESSION_TTLS:
        raise HTTPException(422, f"session_ttl_s must be one of {sorted(_SESSION_TTLS)}")


class EditTask(BaseModel):
    summary: XmlSafeText | None = None
    notes: XmlSafeText | None = None
    priority: str | None = None
    due: str | None = None
    start: str | None = None
    tags: list[XmlSafeText] | None = None
    status: str | None = None         # NEEDS-ACTION|IN-PROCESS|COMPLETED|CANCELLED
    parent: Id | None = None          # parent task UID; explicit null unparents
    # Why `due` is changing, when it is leaving a deadline that has passed:
    # true when the deadline itself moved, so the task isn't late. Not a
    # property of the task and never on the wire. It decides how
    # `service.edit_task` records the date being left, and does nothing on an
    # edit that leaves no passed deadline.
    deadline_moved: bool | None = None


class Sidecar(BaseModel):
    pinned: bool | None = None
    kanban_column: str | None = None
    # Non-finite floats survive JSON parsing but not JSON *serialization*, so an
    # Infinity stored here 500ed every subsequent read of the whole list — the
    # sidecar is the one thing a cache drop cannot rebuild.
    sort_order: float | None = Field(default=None, allow_inf_nan=False)
    # Bounded for the same reason sort_order is: an integer past SQLite's INTEGER
    # range raises OverflowError inside the write, which is outside the DavError
    # taxonomy every handler is built around, so it surfaced as a 500 instead of
    # a 422. A minute count has no business being astronomical anyway.
    estimated_minutes: int | None = Field(default=None, ge=0, le=100_000_000)
    repeat_from_completion: bool | None = None
    # "Notify me this many minutes before", or -1 to CLEAR. Same sentinel and
    # the same reasoning as PatchDayEntry.estimate_minutes — one spelling for a
    # duration wherever this app takes one — and the clear cannot borrow
    # falsiness because 0 is a real answer ("tell me exactly when it is due").
    # Bounded at a week: past that the reminder is about a different day than
    # the one it names, and an unbounded int reaches SQLite as an OverflowError,
    # outside the taxonomy this module maps.
    notify_minutes_before: int | None = Field(default=None, ge=-1, le=10080)
    # "Forget the deadline this task was moved off." A clear, named as the ACT,
    # rather than a settable `original_due` — and that is the whole shape of the
    # field on purpose. `original_due` is a RECORD of something that happened
    # (see `schema.sql`, and `service._deadline_being_missed`, which is the only
    # thing that writes it); a client that could put an arbitrary date there
    # could write a missed deadline that never existed, and the column would
    # stop being evidence of anything.
    #
    # It still needs to be forgettable, though, or the annotation is a one-way
    # ratchet: correct a date badly once and the task carries "originally due"
    # for the rest of its life with no way to take it back.
    forget_original_due: bool | None = None
    # Say WHY the remembered deadline was left: true when the deadline itself
    # moved, false when the owner was late. Reclassifies the record and cannot
    # create one. The date stays the server's, and on a task with nothing
    # remembered this does nothing, so it can't invent a deadline either way.
    original_due_moved: bool | None = None


class EventReminder(BaseModel):
    """The one app-only field an event carries. Its own model rather than
    `Sidecar`, because every other field there is a task's — a kanban column
    or a manual sort order on an event would be accepted and then mean
    nothing.

    Module-level like every sibling, and not by taste: this file has
    `from __future__ import annotations`, so a route's `body: EventReminder`
    is the STRING "EventReminder", which FastAPI resolves against the
    endpoint's module globals. Defined inside `create_app` it resolved to
    nothing, the parameter silently registered as a required QUERY parameter
    named `body`, and every call to the route — any JSON, any uid — answered
    422 before the handler ran."""
    notify_minutes_before: int | None = Field(default=None, ge=-1, le=10080)


class Repeat(BaseModel):
    # Structured recurrence — translated to an RFC 5545 RRULE server-side.
    repeat: str | None = None         # none|daily|weekly|monthly|yearly
    # Bounded: these go straight into an RRULE. An out-of-range INTERVAL raised
    # on the way to the wire (a 500 rather than a 422), and a zero or negative
    # COUNT wrote a rule that yields nothing — RFC 5545 requires both to be
    # positive, so refuse them here where the client still gets an answer.
    repeat_interval: int = Field(default=1, ge=1, le=1000)
    repeat_until: str | None = None   # ISO date/datetime the series ends on
    repeat_count: int | None = Field(default=None, ge=1, le=10_000)


class CreateEvent(Repeat):
    summary: XmlSafeText
    start: str                        # ISO date (all-day) or datetime
    end: str | None = None
    all_day: bool = False
    location: XmlSafeText | None = None
    description: XmlSafeText | None = None
    tags: list[XmlSafeText] | None = None
    # Does this event consume the owner's time — iCalendar's TRANSP, and what
    # Apple Calendar calls Busy/Free. Omitted means "no opinion", and no TRANSP
    # is written at all: the RFC's default is OPAQUE, so an omitted field and an
    # explicit `true` describe the same event, and not writing the line keeps
    # this app's own resources as terse as they have always been.
    busy: bool | None = None
    client_id: str | None = None      # idempotency: a replayed create reuses the slug
    # "Notify me this many minutes before." App-only (a sidecar column, not a
    # VALARM — see the schema comment), so it is applied after the wire create
    # rather than carried in the iCalendar body.
    notify_minutes_before: int | None = Field(default=None, ge=0, le=10080)


class EditEvent(Repeat):
    summary: XmlSafeText | None = None
    description: XmlSafeText | None = None
    location: XmlSafeText | None = None
    start: str | None = None
    end: str | None = None
    tags: list[XmlSafeText] | None = None
    status: str | None = None         # CONFIRMED|TENTATIVE|CANCELLED
    # TRANSP, as on `CreateEvent`. Tri-state through `model_fields_set` like
    # every other field on this model: an omitted key leaves the property
    # exactly as its author wrote it, and an explicit null removes it.
    busy: bool | None = None
    # Per-occurrence editing (Tier 3): which slice of a recurring series to touch.
    recurrence_id: str | None = None  # the occurrence anchor (original-slot ISO)
    scope: str | None = None          # all|this|thisandfuture (default: all)


class MoveEvent(BaseModel):
    calendar: Id                      # destination calendar id


class MoveTask(BaseModel):
    list: Id                          # destination task list id


class CreateDayEntry(BaseModel):
    """One thing the owner is putting on a day by hand.

    `entry_id` is client-generated, like `client_id` on a task create and for
    the same reason: a POST that is retried after a dropped response has to land
    on the row the first attempt made, not beside it. The service also matches on
    the task (or the note text), so a client that generates a fresh id per
    attempt still cannot double-add.
    """

    entry_id: str = Field(min_length=1, max_length=64)
    kind: Literal["task", "note"]
    # `list` + `uid` name a task; `title` carries a note. Which pair is required
    # follows from `kind`, and the service answers 422 for the wrong shape —
    # both are Optional here only so both shapes parse.
    list: str | None = Field(default=None, max_length=512)
    uid: str | None = Field(default=None, max_length=512)
    # Bounded and XML-safe like the other free text a client sends. A day note
    # lives only in SQLite, so this is not the XML boundary CollectionName
    # defends — it is the cheap bound on what a client may store, applied at the
    # same edge as every other text field so there is one rule to remember.
    title: XmlSafeText | None = Field(default=None, max_length=2000)
    # Minutes, and NOT tri-state: there is no clear sentinel here because there
    # is nothing yet to clear — omitting it is how an entry is created without
    # one. Bounded on both sides like every other duration this app takes; see
    # PatchDayEntry.estimate_minutes for why the ceiling is not cosmetic.
    #
    # A stated estimate wins over the one the task remembers, which is what
    # `add_day_entry` does with it.
    estimate_minutes: int | None = Field(default=None, ge=0, le=1440)


class PatchDay(BaseModel):
    """What the owner says about a day. Every field tri-state: None is "not
    sent", and the falsy values are real — `committed=false` re-opens a day
    begun by mistake, and `capacity_minutes=-1` un-states a capacity."""

    # Minutes, or -1 to CLEAR. Same sentinel, same bounds and the same reasoning
    # as PatchDayEntry.estimate_minutes — one spelling for a duration wherever
    # this app takes one. 0 is a real capacity ("not working today"), which is
    # why the clear cannot borrow falsiness.
    capacity_minutes: int | None = Field(default=None, ge=-1, le=1440)
    committed: bool | None = None
    shutdown: bool | None = None
    # Bounded and XML-safe like every other free text a client sends. Longer than
    # a note because this is prose about a day rather than a line on it, and an
    # emptied one clears rather than storing "" — so "nothing written" has one
    # representation.
    reflection: XmlSafeText | None = Field(default=None, max_length=4000)


class RollEntry(BaseModel):
    """Where an entry is being moved to. A day key, validated by the route's
    `_check_day` like every other one in the path."""

    to: str = Field(min_length=1, max_length=10)


class FocusClock(BaseModel):
    """Move the focus clock. `expect_phase` / `expect_intervals` ride with
    `next` so two windows that both see an interval end cannot advance it
    twice: the server answers the state it has if the expectation is stale,
    and writes nothing. `skip_break` is "keep going" — straight into the next
    interval, the finished one still counted."""

    action: Literal["pause", "resume", "next", "sync", "end"]
    expect_phase: Literal["focus", "break", "long_break"] | None = None
    expect_intervals: int | None = Field(default=None, ge=0, le=100_000)
    skip_break: bool = False


class FocusCursor(BaseModel):
    """Move the focus cursor. `pass` names the row it means to set aside, so a
    second window asking about a row that has already moved on is a no-op
    rather than a skip of the row that came next; `select` names the open row
    to jump to; `again` brings every set-aside row back. Same bound on the id
    as `CreateDayEntry.entry_id`, since it is one."""

    action: Literal["pass", "select", "again"]
    entry_id: str | None = Field(default=None, min_length=1, max_length=64)


class PatchDayEntry(BaseModel):
    # Tri-state on purpose: None means "not sent", and false is a real value
    # (un-tick, un-drop). The service only writes the fields that arrive.
    done: bool | None = None
    dropped: bool | None = None
    # Same guard, same reason, as Sidecar.sort_order: a non-finite float parses
    # out of JSON but cannot be serialized back into it, so one Infinity here
    # would 500 every later read of the whole day.
    position: float | None = Field(default=None, allow_inf_nan=False)
    # Minutes, or -1 to CLEAR. Bounded on both sides and neither bound is
    # cosmetic. The ceiling is a day, because a plan is a plan for one — above
    # that it is a typo, not an intention, and an unbounded int reaches SQLite
    # as an OverflowError, which is outside the taxonomy this module maps and so
    # a 500 rather than a 422 (the rule Sidecar's own ints were given bounds
    # for). The floor is -1 exactly so the clear sentinel is the only negative
    # that can arrive; the service turns it into NULL and nothing else may.
    estimate_minutes: int | None = Field(default=None, ge=-1, le=1440)
    # Whether a focus session stops crediting this row at its estimate. Tri-state
    # like `done`: None is "not sent", and False is a real value ("until it is
    # ticked"). Refused on a day that has run — the service raises, and the
    # route's ValueError arm answers 422.
    capped: bool | None = None


# A habit's `days`: "" (every day) or a comma list of mon,tue,wed,thu,fri,sat,sun.
# The bound is a shape bound only — the VOCABULARY is checked by
# `service.normalize_habit_days`, which also normalises the order and refuses an
# rrule-shaped value by name. That check is not restated as a route-level pattern
# for the reason `_check_day` gives: one rule, one place, or the edge and the
# store end up disagreeing about which strings mean the same schedule.
# Loose rather than exact: the canonical spelling of all seven days is 27
# characters, but `normalize_habit_days` also accepts the same list written with
# spaces and capitals ("Mon, Tue, …"), and a client sending that should get the
# service's own message about the vocabulary rather than a length error about a
# value it is allowed to write.
_HABIT_DAYS_MAX = 64


class CreateHabit(BaseModel):
    """A rule that puts an entry on every day it schedules.

    Bounded and XML-safe like the other free text a client sends. A habit lives
    only in SQLite and never reaches the wire — no PUT, no RRULE — so this is not
    the XML boundary CollectionName defends; it is the same cheap bound applied
    at the same edge as every other text field, so there is one rule to remember.
    The title is COPIED onto each occurrence, which is what makes it worth
    bounding here rather than once it is already in a day.
    """

    title: XmlSafeText = Field(min_length=1, max_length=200)
    days: str = Field(default="", max_length=_HABIT_DAYS_MAX)
    # Same guard, same reason, as Sidecar.sort_order: a non-finite float parses
    # out of JSON but cannot be serialized back into it, so one Infinity here
    # would 500 every later read of the habits list.
    position: float | None = Field(default=None, allow_inf_nan=False)
    # How long one run of this takes, copied onto every occurrence at mint time
    # like the title.
    #
    # `ge=0` and NOT the -1 clear sentinel `EditHabit` takes, for the reason
    # `CreateDayEntry.estimate_minutes` gives: there is nothing to clear on a row
    # that does not exist yet, and omitting the field is already how a habit is
    # created without an estimate. This said `ge=-1` and `create_habit` had no
    # sentinel arm to match it — the only path that advertised the clear and did
    # not implement it — so a -1 was stored VERBATIM and copied onto every
    # occurrence the rule minted, making the day's planned total negative and
    # counting the row as estimated. Refusing it at the edge is the fix; a
    # service-side swallow would leave two spellings of "no estimate" in one
    # column.
    estimate_minutes: int | None = Field(default=None, ge=0, le=1440)


class EditHabit(BaseModel):
    title: XmlSafeText | None = Field(default=None, min_length=1, max_length=200)
    days: str | None = Field(default=None, max_length=_HABIT_DAYS_MAX)
    # Tri-state on purpose, like PatchDayEntry.done: None is "not sent", and
    # false is a real value — resuming a paused habit.
    paused: bool | None = None
    position: float | None = Field(default=None, allow_inf_nan=False)
    estimate_minutes: int | None = Field(default=None, ge=-1, le=1440)


class CreateBookingLink(BaseModel):
    title: XmlSafeText = Field(min_length=1, max_length=200)
    description: XmlSafeText | None = Field(default=None, max_length=2000)
    calendar: Id                                      # calendar id or href
    duration_minutes: int = Field(default=30, ge=5, le=480)
    timezone: str = Field(min_length=1, max_length=64)   # IANA name
    availability: dict[Id, list[Id]] = Field(default_factory=dict)
    show_busy: bool = False
    buffer_minutes: int = Field(default=0, ge=0, le=240)
    min_notice_hours: int = Field(default=24, ge=0, le=720)
    horizon_days: int = Field(default=30, ge=1, le=180)
    enabled: bool = True


class EditBookingLink(BaseModel):
    title: XmlSafeText | None = Field(default=None, min_length=1, max_length=200)
    description: XmlSafeText | None = Field(default=None, max_length=2000)
    calendar: Id | None = None
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    availability: dict[Id, list[Id]] | None = None
    show_busy: bool | None = None
    buffer_minutes: int | None = Field(default=None, ge=0, le=240)
    min_notice_hours: int | None = Field(default=None, ge=0, le=720)
    horizon_days: int | None = Field(default=None, ge=1, le=180)
    enabled: bool | None = None


class CreateDisplay(BaseModel):
    """A screen on a wall. Bounded like every other free text a client sends.

    `name` is the owner's own label for a place — "Hallway" — and never leaves
    the account: no display route echoes it to an unauthenticated caller except
    the frame the display's own token fetches. It is XML-safe anyway, for the
    reason `CreateHabit` gives: one rule at one edge beats a rule per field.
    """

    name: XmlSafeText = Field(min_length=1, max_length=100)
    mode: Literal["calendar", "habits", "now"] = "calendar"
    palette: Literal["color", "eink"] = "color"
    # Allowlists of collection ids. Empty is "everything", the default, and a
    # real value that clears the set — see `_normalize_display_fields`.
    calendars: list[Id] = Field(default_factory=list, max_length=64)
    lists: list[Id] = Field(default_factory=list, max_length=64)
    hide_done_habits: bool = True
    hide_done_tasks: bool = True
    refresh_seconds: int = Field(default=300, ge=60, le=86_400)
    # The panel's own pixels, for the server-rendered image. Null is "the
    # request will say", which is what a browser page never needs to.
    panel_width: int | None = Field(default=None, ge=100, le=4096)
    panel_height: int | None = Field(default=None, ge=100, le=4096)
    rotation: Literal[0, 90, 180, 270] = 0
    enabled: bool = True
    # Whether the desk key may ask this display for its other views. Off, so a
    # URL that reaches one view does not quietly start reaching three.
    switchable: bool = False


class EditDisplay(BaseModel):
    name: XmlSafeText | None = Field(default=None, min_length=1, max_length=100)
    mode: Literal["calendar", "habits", "now"] | None = None
    palette: Literal["color", "eink"] | None = None
    calendars: list[Id] | None = Field(default=None, max_length=64)
    lists: list[Id] | None = Field(default=None, max_length=64)
    hide_done_habits: bool | None = None
    hide_done_tasks: bool | None = None
    refresh_seconds: int | None = Field(default=None, ge=60, le=86_400)
    # `ge=0` with 0 as the CLEAR, not the -1 sentinel the estimates use. Zero is
    # not a real panel size — the service floors a real one at 100 — so it can
    # carry the clear here without the ambiguity that made -1 necessary for a
    # capacity, where 0 is a genuine answer.
    panel_width: int | None = Field(default=None, ge=0, le=4096)
    panel_height: int | None = Field(default=None, ge=0, le=4096)
    rotation: Literal[0, 90, 180, 270] | None = None
    enabled: bool | None = None
    switchable: bool | None = None


class CreateShare(BaseModel):
    """A read-only view for another person. `name` is the owner's label for
    that person and is never sent to them: no public share response carries it.
    """

    name: XmlSafeText = Field(min_length=1, max_length=100)
    # Allowlists of collection ids. EMPTY MEANS NOTHING, the opposite of
    # displays — see `_normalize_share_fields`.
    lists: list[Id] = Field(default_factory=list, max_length=64)
    calendars: list[Id] = Field(default_factory=list, max_length=64)
    show_focus: bool = False
    enabled: bool = True
    # Strict, so JSON `true` is refused here rather than coerced to 1 and read
    # as a one-day horizon. Which values are allowed is the service's to say.
    horizon_days: int = Field(default=share_mod.DEFAULT_HORIZON, strict=True)


class EditShare(BaseModel):
    name: XmlSafeText | None = Field(default=None, min_length=1, max_length=100)
    lists: list[Id] | None = Field(default=None, max_length=64)
    calendars: list[Id] | None = Field(default=None, max_length=64)
    show_focus: bool | None = None
    enabled: bool | None = None
    horizon_days: int | None = Field(default=None, strict=True)


class PublicBook(BaseModel):
    start: str                                        # ISO datetime WITH offset
    name: XmlSafeText = Field(min_length=1, max_length=200)
    # Guarded like name and notes: _EMAIL_RE below rejects neither U+FFFE nor a
    # control byte (it only forbids @ and whitespace), and service.book writes
    # the address verbatim into the event DESCRIPTION — so this is the same
    # anonymous poisoning path, one field over.
    email: XmlSafeText = Field(min_length=3, max_length=320)
    notes: XmlSafeText | None = Field(default=None, max_length=2000)
    client_id: str | None = None                      # idempotency, like event creates


# Deliberately modest — enough to catch typos without embedding RFC 5322.
# `fullmatch` for the same reason as `_CLIENT_ID_RE`: `\s` in the negated classes
# does not save it, because `$` allows the trailing newline to sit OUTSIDE every
# group. The caller's `.strip()` currently hides that, and a caller's cleanup is
# not a property of the validator.
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class TaskGroup(BaseModel):
    # A named, ordered grouping of task lists in the sidebar. Purely a UI
    # construct — lists stay first-class CalDAV collections; the group only
    # records which list ids sit under one collapsible header. `lists` is a
    # membership set (render order still comes from the global list order).
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    lists: list[Id] = Field(default_factory=list)


# ── appearance customization ────────────────────────────────────────────────
# Mirrors frontend/src/appearance.ts. The client validates too, but that guard
# is for the person typing; this one is the boundary — the stored blob is read
# back by a pre-paint script that writes straight into the CSSOM, so a value
# that gets past here reaches a stylesheet on the next page load.

_APPEARANCE_TOKENS = {
    "--bg", "--bg-elev", "--paper",
    "--fg", "--fg-muted", "--fg-faint",
    "--rule", "--rule-faint",
    "--accent", "--warn", "--ok",
    "--pri-high", "--pri-med", "--pri-low",
    "--serif", "--sans", "--mono",
    "--radius", "--fs-scale", "--gutter", "--row-y",
    "--label-case", "--tracking",
}
# url()/image() would let a stored theme beacon out to a third party on every
# load; the punctuation would let it break out of the property it is written
# into. Neither has any business in a color, length or font stack.
_TOKEN_VALUE_BAD = re.compile(
    r"url\(|image\(|expression\(|javascript:|@import|[;{}<>\\]|/\*", re.I
)
_MAX_TOKEN_VALUE = 120
_MAX_THEMES = 24
_MAX_DASHBOARD_MODULES = 40


def _clean_tokens(raw: dict[str, str]) -> dict[str, str]:
    """Drop every override that is not a known token with a safe value."""
    out: dict[str, str] = {}
    for key, value in raw.items():
        if key not in _APPEARANCE_TOKENS or not isinstance(value, str):
            continue
        v = value.strip()
        if not v or len(v) > _MAX_TOKEN_VALUE or _TOKEN_VALUE_BAD.search(v):
            continue
        # `dict[str, str]` values reach here unconstrained, so pydantic has not
        # refused a lone surrogate (see `Id`), and Python `re` matches through
        # one happily. A value that cannot be encoded cannot be rendered back
        # either — it 500ed every later GET /api/settings — and this map filters
        # rather than rejects, so it is dropped like any other unusable token.
        try:
            v.encode("utf-8")
        except UnicodeEncodeError:
            continue
        out[key] = v
    return out


class CustomTheme(BaseModel):
    # A user-authored palette. `light`/`dark` are sparse override maps — only
    # the tokens actually changed — so a theme never has to restate the design.
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    base: Literal["light", "dark"] = "light"
    light: dict[str, str] = Field(default_factory=dict)
    dark: dict[str, str] = Field(default_factory=dict)

    @field_validator("light", "dark")
    @classmethod
    def _validate_tokens(cls, v: dict[str, str]) -> dict[str, str]:
        # Filter rather than reject: a theme written by a newer client that
        # knows a token this build does not should still import what it can.
        return _clean_tokens(v)


class Appearance(BaseModel):
    # `active` is one of three things: null for the shipped Smylte design — the
    # default is not stored as a theme, it is the absence of one, which is what
    # makes reset lossless — `preset:<slug>` for a built-in theme, which is
    # shipped design resolved entirely client-side and so has no palette here
    # either, or the id of a theme in `themes` below.
    #
    # Deliberately not validated as to which. The client re-checks on read and
    # degrades an unresolvable `active` to the default, so the only thing a
    # check here would buy is rejecting a settings blob written by a newer
    # client that ships a preset this build has not heard of.
    active: str | None = Field(default=None, max_length=64)
    themes: list[CustomTheme] = Field(default_factory=list, max_length=_MAX_THEMES)


class DashboardModule(BaseModel):
    # One card on the Home tab's 12-column grid. Bounds mirror dashboard.ts;
    # they exist so a malformed layout cannot ask the client to lay out a
    # module a million rows tall.
    id: str = Field(min_length=1, max_length=64)
    # An ALLOWLIST, and it has to stay in step with `MODULE_SPECS` in
    # dashboard.ts. A kind the client ships and this does not is not a module
    # that quietly fails to render: the whole PUT is refused, so the theme, the
    # tab order and everything else in the same write go down with it (see the
    # note on `_settings_or_422` below). `dashboard.test.ts` reads this list back
    # out of this file and fails when the two disagree.
    kind: Literal[
        "today", "day_plan", "overdue", "upcoming", "mini_calendar",
        "completed", "week", "booking_links", "bookings", "quick_add",
        "suggested", "shares",
    ]
    x: int = Field(ge=0, le=11)
    y: int = Field(ge=0, le=200)
    w: int = Field(ge=1, le=12)
    h: int = Field(ge=1, le=40)


class SettingsPatch(BaseModel):
    # Account-synced UI preferences. Extend with new keys as settings are added.
    theme: Literal["light", "dark"] | None = None
    # Custom appearance: named themes plus which one is active. Absent means the
    # shipped design, which is never stored and so can never be edited away.
    appearance: Appearance | None = None
    # Home tab layout. An empty list is a real value (clears the arrangement
    # back to the stock one), same as the other list-valued settings below.
    dashboard: list[DashboardModule] | None = Field(
        default=None, max_length=_MAX_DASHBOARD_MODULES
    )
    # Top-nav tab strip: the order the tabs sit in, which one the app opens on
    # ("last" reopens wherever the user left off), and that remembered tab.
    # The client sanitizes the order on read — an unknown or missing entry there
    # is a display bug, not a data one — so this only bounds the blob's size.
    #
    # "today" (the fifth tab) has to be accepted here BEFORE the frontend ships
    # it, and the ordering is not a nicety. `sanitizeTabOrder` appends any
    # shipped tab a stored blob lacks (frontend/src/tabs.ts), so the first
    # settings write from a client that knows the Today tab PUTs "today" in
    # `tab_order` whether or not the user has touched the strip. A backend that
    # 422s it does not merely drop that one field: the write is rejected whole,
    # so the theme, the dashboard layout and everything else in the same PUT are
    # lost too — the exact failure `frontend/src/dashboard.ts` (lines ~60-66)
    # records for a module height the server would not take. Backend first,
    # frontend second; the reverse order breaks settings for anyone who deploys
    # them apart.
    tab_order: list[
        Literal["home", "tasks", "calendar", "scheduling", "today"]
    ] | None = Field(default=None, max_length=8)
    start_tab: Literal[
        "home", "tasks", "calendar", "scheduling", "today", "last"
    ] | None = None
    last_tab: Literal["home", "tasks", "calendar", "scheduling", "today"] | None = None
    tasks_view: Literal["list", "day3", "week"] | None = None
    # The app's frame. "sidebar" keeps navigation and the Tasks and Calendar
    # collections in one column down the left; "classic" is the top tab strip
    # the app shipped with, each view carrying its own sidebar. Absent means
    # sidebar, the default since the September 2026 refinement. A Literal, and
    # accepted here before the client sends it, for the reason `tab_order`
    # gives above: an unknown value is a 422 that loses the whole PUT.
    layout: Literal["sidebar", "classic"] | None = None
    # How Today uses a wide window under the sidebar layout: "split" puts the
    # day and the calendar side by side, "centred" keeps the day and its
    # calendar as two columns, centred in the window.
    # Absent means split. A Literal for the reason `layout` gives above.
    today_wide: Literal["split", "centred"] | None = None
    # One flag for whichever sidebar the layout draws: the lists or calendars
    # rail under Classic, the whole app sidebar under the sidebar layout.
    sidebar_collapsed: bool | None = None
    # Ids of calendars the user has hidden in the calendar view. Empty/absent
    # means every calendar is visible (the default) — an empty list is a real
    # value that clears the set, since the store merge only skips None.
    hidden_calendars: list[Id] | None = None
    # Ids of calendars the user has archived: hidden from the calendar view but
    # NOT deleted on the wire (the collection stays intact on Radicale, so its
    # events are still viewable and it can be restored). Like hidden_calendars,
    # an empty list is a real value that clears the set.
    archived_calendars: list[Id] | None = None
    # Ids of task lists hidden from the combined "All lists" view — the tasks
    # analogue of hidden_calendars. A focused single-list view ignores this set;
    # it only filters the merged view. Empty is a real value (all lists shown).
    hidden_lists: list[Id] | None = None
    # Named groupings of task lists shown in the tasks sidebar (see TaskGroup).
    # The whole array is replaced on each write; an empty list clears grouping.
    task_groups: list[TaskGroup] | None = None
    # Ids of task groups the user has collapsed in the sidebar (member lists
    # hidden from the rail until expanded). Empty means every group is expanded.
    collapsed_groups: list[Id] | None = None
    # `taskKey`s — `list\0uid` — of tasks whose subtasks are folded away in the
    # tasks view. Not bare UIDs: a CalDAV UID is unique per COLLECTION, so the
    # same one can live in two lists and each copy folds independently. Bare
    # UIDs written by older clients are still honoured on read and retire as the
    # user toggles them, so this stays a plain list of opaque strings here.
    # Nesting is arbitrarily deep, so this is how a large tree stays readable;
    # empty means everything is expanded. Pruned client-side against the tasks
    # on hand.
    collapsed_tasks: list[Id] | None = None
    # How long a login lasts before it has to be repeated, in seconds. Only the
    # values in _SESSION_TTLS are accepted. Absent means the deployment's own
    # SMYLTE_SESSION_TTL, which is what this used to be the only way to set.
    session_ttl_s: int | None = None
    # Whether completed/cancelled tasks show inline in the main tasks view.
    # Absent means the default (hidden); False is a real value the merge keeps,
    # so an explicit "show" survives. The "View completed" button ignores this.
    show_completed_tasks: bool | None = None
    # Whether ticking the last open step of a checklist also completes the task
    # it is a step of. Absent means ON — a parent with nothing left in it is
    # finished, and leaving it open is how a list accumulates rows nobody can
    # act on.
    #
    # A switch at all, unlike most of this app's opinions, because this is the
    # one preference here that writes to the CALENDAR SERVER on the owner's
    # behalf: the close is a real VTODO completion, visible in Tasks.org, jtx
    # Board and Thunderbird within a sync. A default that reaches other people's
    # clients has to be refusable. It only ever fires on a write made through
    # this app; another client ticking the last child changes nothing here (see
    # `service._close_finished_parents`).
    auto_close_parents: bool | None = None
    # How many days past its deadline a task has to be before the day stops
    # offering it as ordinary work and asks for a decision instead. Absent means
    # 3; 0 turns it off.
    #
    # A DEFAULT rather than a "never said", unlike `day_capacity_minutes` above
    # — so no -1 sentinel, because 0 is not a real threshold here, it is the
    # off switch. Nothing about this invents anything on the owner's behalf: it
    # changes which heading a task is offered under, never whether it exists.
    #
    # A scalar the owner typed, so an out-of-range value RAISES rather than being
    # filtered, per this model's split: a map drops the entry it cannot read
    # because one bad key must not take the theme and the layout down with it,
    # while a number in a field is a mistake worth reporting.
    stale_overdue_days: int | None = Field(default=None, ge=0, le=90)
    # Whether moving an overdue task ONTO THE DAY BEING PLANNED also puts it on
    # that day's plan. Absent means OFF, and `False` is a real value the merge
    # keeps, so an explicit "no" survives a later default changing.
    #
    # OFF by default because the answers in the Today tab's triage strip are
    # about a DEADLINE: pressing "Due today" moves the date and nothing else,
    # which is what keeps the strip's promise that its answers END the lateness
    # rather than re-planning the day. The complaint this switch exists for is
    # the other side of that — a task can be answered and still not be planned,
    # so "today" buys a date rather than a place to do it — and an owner who
    # wants the press to mean both can say so here.
    #
    # ONLY when the new date IS the day being planned. A task moved to Thursday
    # is scheduled, not planned, and there is no day plan to add it to.
    #
    # Read nowhere on this server: a preference about what one gesture in one
    # tab does, stored here only so it follows the owner between browsers. That
    # is the ordinary case for this blob (`stale_overdue_days` has no reader
    # either), not an oversight.
    plan_on_due_today: bool | None = None
    # 12- or 24-hour clock for every time the app renders. Absent means "12h",
    # which is what the app did before this was settable. Only the app's own
    # displays follow it: the public booking page is rendered for visitors who
    # are not this account, so it stays on their own locale.
    time_format: Literal["12h", "24h"] | None = None
    # Which language the app is shown in. Absent means English, which is what
    # every account read before this was settable.
    #
    # A DISPLAY setting and nothing more: the server is not translated and never
    # reads this. Error text still reaches the client in English (the frontend's
    # src/i18n/index.ts says why that is out of scope), and nothing stored —
    # a list's name, a task's summary, a habit's title — is touched by it. The
    # public booking page ignores it too, for the reason `time_format` gives one
    # line up: those visitors are not this account, and the language they read
    # is theirs rather than the link owner's.
    #
    # A `Literal` like the two settings either side, so an unknown tag is a 422
    # rather than a value the client has to defend against on the way back out.
    # Adding a language means adding a catalogue under frontend/src/i18n/ and
    # one entry here.
    language: Literal["en", "de"] | None = None
    # Ids of task lists whose tasks are drawn on the calendar grid. An ALLOWLIST,
    # unlike hidden_calendars/hidden_lists above — those are denylists so a new
    # collection shows by default, which is right for a collection the user just
    # made. Tasks on the calendar are an overlay on a view that did not have
    # them, so nothing appears until a list is opted in. Empty is the default
    # and also a real value (clears the set).
    calendar_task_lists: list[Id] | None = None
    # Whether completed/cancelled tasks stay on the calendar. Absent means the
    # default (hidden), matching show_completed_tasks; False is a real value.
    calendar_show_done_tasks: bool | None = None
    # How the month grid sizes itself. "fixed" splits the pane evenly between the
    # six week rows, so a busy day collapses into "+N more" rather than
    # stretching its whole week; "dynamic" grows each row to its busiest day and
    # scrolls. Absent means dynamic, which is what the grid did before this was
    # settable.
    calendar_fit: Literal["dynamic", "fixed"] | None = None
    # The IANA zone this account authors times in. The app writes non-all-day
    # events as FLOATING local wall time (`DTSTART:20260810T090000`), which
    # names no instant on its own — something has to say which clock it was.
    # The booking busy-set used to assume the *link's* zone, a per-link
    # free-text field, so a link published in another zone read every one of the
    # owner's own events at the wrong instant and offered their busy hours as
    # free. Absent means "assume the link's zone", the old behaviour. An empty
    # string clears it (the store merge only skips None).
    home_timezone: str | None = None
    # How many minutes the owner expects to work on an ordinary day, and the
    # per-weekday exceptions. Absent means "never said", which is a real answer
    # the whole capacity feature turns on: an account that has not stated one is
    # never told it has overcommitted (see service._effective_capacity).
    #
    # The map is SPARSE and keyed by the weekday NAMES habits already use —
    # {"mon": 300, "fri": 180} — never by index. service._WEEKDAYS is documented
    # as the one place those names and Python's numbering meet, and a second
    # mapping is how "wed" comes to mean Wednesday on one path and Thursday on
    # the other. A weekday absent from the map falls through to the default; a
    # key that is not a weekday name is ignored rather than guessed at, because
    # a settings blob is hand-editable.
    #
    # Bounded at a day on both, for the reason every int here is bounded: an
    # unbounded value reaches SQLite as an OverflowError, which is outside the
    # taxonomy this module maps and so a 500 rather than a 422.
    # `ge=-1` because -1 is the CLEAR sentinel, the same one this feature uses
    # on every other surface. It is needed here specifically: `update_settings`
    # merges shallowly and skips None, so without a sentinel an owner who once
    # set a default could never get back to "never said". 0 cannot be the clear
    # — "I do not work today" is a real capacity, and the null case existing at
    # all is what stops the app inventing a working day for people.
    day_capacity_minutes: int | None = Field(default=None, ge=-1, le=1440)
    day_capacity_by_weekday: dict[str, int] | None = Field(default=None, max_length=7)

    # ── focus ─────────────────────────────────────────────────────────────────
    # The pomodoro clock the Focus surface runs: how long an interval, a break
    # and the long break are, how often the long one comes round (0 = never),
    # whether the clock rolls straight into the next phase or waits to be told,
    # whether a row stops at its estimate unless it says otherwise, and the two
    # ways an interval's end reaches the owner. An absent key is the default in
    # `service.FOCUS_DEFAULTS`, which the frontend's `DEFAULT_FOCUS` mirrors. A
    # session freezes the lengths it started with, so changing one here moves
    # the NEXT phase and never the one already running.
    #
    # Bounded for the reason every int in this model is, and the floors are not
    # cosmetic either: a zero-length interval would end the moment it began, and
    # a session left to roll on would spin through the day's rows in a second.
    # No -1 sentinel here — there is nothing to clear, since an absent key
    # already means the default, and a stored value is only ever replaced.
    focus_interval_minutes: int | None = Field(default=None, ge=1, le=180)
    focus_break_minutes: int | None = Field(default=None, ge=1, le=60)
    focus_long_break_minutes: int | None = Field(default=None, ge=1, le=120)
    focus_long_break_every: int | None = Field(default=None, ge=0, le=12)
    focus_auto_continue: bool | None = None
    focus_cap_default: bool | None = None
    focus_chime: bool | None = None
    focus_notify: bool | None = None

    # ── notifications ─────────────────────────────────────────────────────────
    # Which rules are on, as a SPARSE override map: an absent key means that
    # rule's own default (notify/rules.py::trigger_enabled). Not four booleans
    # defaulting true, because a rule added in six months would then be governed
    # by whatever the account's blob happened to contain before it existed.
    #
    # There is deliberately no quiet-hours setting here. Loud and quiet are
    # fixed per rule in code — a booking or a sync failure is always silent — so
    # nothing this app chooses to send can wake anyone at 3am, and a preference
    # to compensate for that would be a preference compensating for a policy
    # mistake. See the notify/rules.py docstring.
    notify_triggers: dict[str, bool] | None = Field(default=None, max_length=16)
    # The hour the daily digest arrives, in the owner's own zone. HH:MM, 24-hour
    # — a stored string rather than two ints because that is what the settings
    # blob already holds for every other time-like value and what a <input
    # type="time"> hands back.
    notify_digest_time: str | None = Field(default=None, max_length=5)
    # How far ahead of a meeting to say something. Floored at 3 in the rule
    # rather than here, because the floor is a property of the pipeline (a 30s
    # CalDAV poll plus a 60s notify tick) and belongs beside the code that knows
    # those numbers; this bound only keeps an absurd value out of the blob.
    notify_event_lead_minutes: int | None = Field(default=None, ge=1, le=120)
    # The hour the EVENING rules fire at. A second wall clock rather than one
    # per rule: every opt-in rule that samples a standing condition fires at
    # either the digest hour or this one, so the whole tier costs two settings.
    notify_evening_time: str | None = Field(default=None, max_length=5)
    # The blanket lead for a task deadline, for owners who turn `task_due_soon`
    # on. Bounded at a day: past that it is not a warning about a deadline, it is
    # a second deadline. Floored at 3 in the rule for the same pipeline reason
    # the event lead is.
    notify_task_lead_minutes: int | None = Field(default=None, ge=1, le=1440)
    # The master switch. Absent means OFF — unlike the per-rule map, whose
    # absent key means "that rule's default", this one has no safe default but
    # off: it is what stands between a deploy that merely has a bot token in its
    # env and one whose owner asked to be messaged.
    notifications_enabled: bool | None = None
    # The signal-bot source token. WRITE-ONLY, and never stored in the settings
    # blob: PUT /settings pops it before the blob is written and puts it in the
    # secret store (smylted/mail/secrets.py), and `_public_settings` reports only
    # whether one is set. Echoing it would put a working credential into the
    # page, into any screenshot of it, and within reach of anything that can
    # read the DOM. '' clears it.
    notify_signal_token: str | None = Field(default=None, max_length=4096)

    @field_validator("notify_signal_token")
    @classmethod
    def _header_safe_token(cls, v: str | None) -> str | None:
        """Stripped; when non-empty, printable ASCII with no spaces.

        Refused rather than stored: the token goes in an HTTP header, and one
        pasted with a space or a control character in it can never send."""
        if v is None:
            return None
        v = v.strip()
        if v and not re.fullmatch(r"[\x21-\x7e]+", v):
            raise ValueError("the token must be printable characters with no spaces")
        return v

    @field_validator("day_capacity_by_weekday")
    @classmethod
    def _check_capacity_map(cls, v: dict[str, int] | None) -> dict[str, int] | None:
        """Keep only real weekday names carrying a sane number of minutes.

        FILTERS rather than rejects, the same call `_clean_tokens` makes for
        appearance tokens and for the same reason: a blob written by a newer
        client that knows something this build does not should still import what
        it can. The alternative — 422 — would reject the whole settings PUT and
        take the theme and the dashboard layout down with it.
        """
        if v is None:
            return None
        out: dict[str, int] = {}
        for name, minutes in v.items():
            if name not in _WEEKDAY_NAMES:
                continue
            # bool is an int subclass, so JSON `true` would otherwise store as
            # one minute — the same guard `_check_session_ttl` applies.
            if isinstance(minutes, bool) or not isinstance(minutes, int):
                continue
            if 0 <= minutes <= 1440:
                out[name] = minutes
        return out

    @field_validator("notify_triggers", mode="before")
    @classmethod
    def _known_triggers(cls, v):
        """Keep only rules this build actually has, carrying a real boolean.

        FILTERS rather than 422s, for the reason `_check_capacity_map` gives: a
        blob written by a client that knows a rule this build does not must not
        reject the whole settings PUT and take the theme down with it. It also
        means retiring a rule cannot strand an account on a write it can never
        make again.

        `mode="before"` is load-bearing, not stylistic. Declared as
        `dict[str, bool]`, pydantic coerces each value BEFORE any validator of
        mine runs — so `{"sync_stalled": "x"}` raised `bool_parsing` and 422'd
        the entire PUT, which is precisely the whole-settings-lost failure this
        docstring claims to prevent. Filtering ahead of coercion makes the claim
        true; the annotation then coerces nothing, because only real bools are
        left.
        """
        if not isinstance(v, dict):
            return None
        return {k: val for k, val in v.items()
                if k in NOTIFY_TRIGGERS and isinstance(val, bool)}

    @field_validator("notify_digest_time", "notify_evening_time")
    @classmethod
    def _wall_clock(cls, v: str | None) -> str | None:
        """HH:MM on a 24-hour clock, or nothing.

        Rejected rather than filtered, unlike the map above: this is one scalar
        the user typed in a time field, so a refusal is a correct, actionable
        error rather than a silently dropped preference.
        """
        if v is None or v == "":
            return v
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError(f"{v!r} is not a time; use HH:MM on a 24-hour clock")
        return v

    @field_validator("home_timezone")
    @classmethod
    def _known_zone(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return v
        try:
            ZoneInfo(v)
        except Exception:  # noqa: BLE001
            raise ValueError(f"unknown timezone {v!r}") from None
        return v


_SCOPES = ("all", "this", "thisandfuture")


def _check_scope(scope: str) -> None:
    if scope not in _SCOPES:
        raise HTTPException(422, f"scope must be one of {', '.join(_SCOPES)}")


def _check_recurrence_id(recurrence_id: str | None, scope: str) -> None:
    """A per-occurrence scope is only meaningful with an anchor to aim it at.

    The service dispatches on ``scope == "this" and recurrence_id``, so a missing
    or empty anchor falls through to the whole-resource branch: a request that
    says "delete this occurrence" would delete the *entire series*, and answer
    204. That is reachable — ``events_in_range`` falls back to the master DTO
    (``is_recurring`` true, ``recurrence_id`` null) whenever expansion fails on
    a resource another CalDAV client wrote, and the UI then offers the scope
    picker with no anchor to send.

    A non-ISO anchor is the other half: it reaches ``date.fromisoformat`` deep in
    the edit path, where the ValueError has no handler and escapes as a 500.
    Reject both here, where the client still gets a usable error.
    """
    if scope not in ("this", "thisandfuture"):
        return
    s = (recurrence_id or "").strip()
    if not s:
        raise HTTPException(422, f"recurrence_id is required for scope={scope}")
    try:
        datetime.fromisoformat(s) if "T" in s else date.fromisoformat(s)
    except ValueError:
        raise HTTPException(422, f"invalid recurrence_id: {s!r}") from None


# RFC 5545 STATUS vocabularies. Anything else would be written verbatim onto the
# wire and confuse other CalDAV clients, so reject it at the edge.
_TASK_STATUS = ("NEEDS-ACTION", "IN-PROCESS", "COMPLETED", "CANCELLED")
_EVENT_STATUS = ("CONFIRMED", "TENTATIVE", "CANCELLED")


def _check_status(value: str | None, allowed: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    v = value.strip().upper()
    if v not in allowed:
        raise HTTPException(422, f"status must be one of {', '.join(allowed)}")
    return v


def _check_priority(value: str | None) -> str | None:
    """The documented `none|low|medium|high`, or 422.

    `priority_from_label` is `PRIORITY.get(label, 0)`, so anything else meant
    "none": a typo on PATCH rewrote a task the owner had marked high to
    PRIORITY:0 on the wire and answered 200. `status` on the same model is
    refused here and the MCP schema pins an enum, so this was the one door that
    accepted junk. Case-folded like `_check_status`, for the same reason."""
    if value is None:
        return None
    v = value.strip().lower()
    if v not in PRIORITY:
        raise HTTPException(422, f"priority must be one of {', '.join(PRIORITY)}")
    return v


def _parse_datelike(s: str | None) -> date | datetime | None:
    if s is None:
        return None
    s = s.strip()
    if not s:
        return None
    try:
        if "T" in s or " " in s:
            return normalize_offset(datetime.fromisoformat(s.replace(" ", "T")))
        return date.fromisoformat(s)
    except ValueError:
        raise HTTPException(422, f"invalid date/datetime: {s!r}") from None


def _edit_from_create(req: CreateTask) -> TaskEdit | None:
    kw: dict = {}
    if req.notes is not None:
        kw["description"] = req.notes
    if req.priority is not None:
        kw["priority"] = priority_from_label(_check_priority(req.priority))
    if req.due is not None:
        kw["due"] = _parse_datelike(req.due)
    if req.start is not None:
        kw["dtstart"] = _parse_datelike(req.start)
    if req.tags is not None:
        kw["categories"] = req.tags
    return TaskEdit(**kw) if kw else None


def _edit_from_patch(req: EditTask) -> TaskEdit:
    fs = req.model_fields_set          # only fields the client actually sent
    kw: dict = {}
    if "summary" in fs:
        kw["summary"] = req.summary
    if "notes" in fs:
        kw["description"] = req.notes
    if "priority" in fs:
        kw["priority"] = priority_from_label(_check_priority(req.priority))
    if "due" in fs:
        kw["due"] = _parse_datelike(req.due)        # explicit null clears it
    if "start" in fs:
        kw["dtstart"] = _parse_datelike(req.start)
    if "tags" in fs:
        kw["categories"] = req.tags
    if "status" in fs:
        kw["status"] = _check_status(req.status, _TASK_STATUS)
    if "parent" in fs:
        kw["related_parent"] = req.parent           # explicit null unparents
    return TaskEdit(**kw)


def _event_dt(s: str | None, all_day: bool, *, required: bool = False) -> date | datetime | None:
    """Parse an event DTSTART/DTEND. ``required`` for DTSTART only: an empty or
    whitespace string is "unset" to ``_parse_datelike``, which is right for a
    cleared DTEND but not for a start — a None DTSTART reaches
    ``icalendar``'s ``add()`` and raises TypeError, which no handler maps, so the
    client sees a 500 where the all-day branch below already answers 422."""
    if s is None:
        if required:
            raise HTTPException(422, "start is required")
        return None
    if not all_day:
        dt = _parse_datelike(s)
        if dt is None and required:
            raise HTTPException(422, f"invalid date/datetime: {s!r}")
        return dt

    try:
        return date.fromisoformat(s.strip())
    except ValueError:
        raise HTTPException(422, f"invalid date: {s!r} (all-day values are YYYY-MM-DD)") from None


def _rrule_from_repeat(req: Repeat) -> dict | None:
    try:
        return rrule_from_spec(
            req.repeat,
            interval=req.repeat_interval,
            until=_parse_datelike(req.repeat_until),
            count=req.repeat_count,
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


def _event_edit_from_create(req: CreateEvent) -> EventEdit | None:
    kw: dict = {}
    if req.description is not None:
        kw["description"] = req.description
    if req.location is not None:
        kw["location"] = req.location
    if req.tags is not None:
        kw["categories"] = req.tags
    if req.busy is not None:
        kw["busy"] = req.busy
    if req.repeat is not None:
        kw["rrule"] = _rrule_from_repeat(req)
    return EventEdit(**kw) if kw else None


def _event_edit_from_patch(req: EditEvent) -> EventEdit:
    fs = req.model_fields_set
    kw: dict = {}
    if "summary" in fs:
        kw["summary"] = req.summary
    if "description" in fs:
        kw["description"] = req.description
    if "location" in fs:
        kw["location"] = req.location
    if "start" in fs:
        kw["dtstart"] = _parse_datelike(req.start)
    if "end" in fs:
        kw["dtend"] = _parse_datelike(req.end)
    if "tags" in fs:
        kw["categories"] = req.tags
    if "status" in fs:
        kw["status"] = _check_status(req.status, _EVENT_STATUS)
    if "busy" in fs:
        kw["busy"] = req.busy
    if "repeat" in fs:
        kw["rrule"] = _rrule_from_repeat(req)
    return EventEdit(**kw)


# ── background sync loop ──────────────────────────────────────────────────────

async def _sync_loop(app: FastAPI) -> None:
    svc: SmylteService = app.state.service
    trigger: asyncio.Event = app.state.sync_trigger
    interval = svc.settings.sync_interval_s
    while True:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(trigger.wait(), timeout=interval)
        trigger.clear()
        try:
            await asyncio.to_thread(svc.sync_all)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("sync loop error: %s", e)


# ── background notification scheduler ─────────────────────────────────────────

def _build_notifier(settings: Settings, svc: SmylteService, secrets):
    """The notifier, or None when notifications are switched off.

    None when `SMYLTE_NOTIFY_ENABLED` is false, and `_notification_loop`
    returns immediately when it finds one, so a deployment that has opted out
    runs no extra task and opens no HTTP client.

    No token at boot is normal. The token lives in the secret store
    (`secrets`, with SMYLTE_SIGNAL_TOKEN overriding it) and can be pasted into
    Settings at any moment, so it is read through a provider on every sweep
    rather than once here.
    """
    if not settings.notify_enabled:
        log.info("notify: disabled by SMYLTE_NOTIFY_ENABLED; no scheduler will run")
        return None
    from .notify.scheduler import Notifier
    from .notify.signal import SignalSender

    # Built whether or not anything is configured yet. The sweep is a no-op
    # until notifications are switched on and a token exists, so an
    # unconfigured deployment pays one idle timer.
    sender = SignalSender(settings.signal_url)
    return Notifier(svc, sender, log=log, token=lambda: secrets.get("signal_token"),
                    interval_s=notify_cadence(settings))



def notify_cadence(settings: Settings) -> float:
    """Seconds between notification sweeps, as the loop actually waits them.

    One function for the loop and the Notifier, because the Notifier sizes the
    "at the time" window from it: a window computed from the raw setting while
    the loop waited something else (it floors at 5 s) could fall between two
    sweeps. A setting that is not a positive finite number takes the default.
    """
    raw = settings.notify_interval_s
    if not math.isfinite(raw) or raw <= 0:
        return 60.0
    return max(5.0, raw)


async def _notification_loop(app: FastAPI) -> None:
    """Sweep the notification rules on a timer, and once at startup.

    The sweep happens BEFORE the first wait, deliberately. A restart is the
    ordinary case for a missed notification — the box came back at 07:32 and the
    digest was due at 07:30 — and a loop that waits first would hold that until
    the next tick. The rules are written as windows that close, so sweeping
    early is safe: anything whose moment has passed simply does not qualify.

    The interval is re-read every iteration rather than snapshotted like
    `_sync_loop` does, so a change to the account settings takes effect without
    a restart.
    """
    notifier = getattr(app.state, "notifier", None)
    if notifier is None:
        return
    svc: SmylteService = app.state.service
    trigger: asyncio.Event = app.state.notify_trigger
    first = True
    while True:
        if not first:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    trigger.wait(), timeout=notify_cadence(svc.settings)
                )
            trigger.clear()
        first = False
        try:
            await asyncio.to_thread(notifier.sweep)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("notification loop error: %s", e)


# ── background mail scan ───────────────────────────────────────────────────────

async def _mail_loop(app: FastAPI) -> None:
    """Scan the mailbox on a timer, once at startup, and whenever poked.

    Scans BEFORE the first wait, like `_notification_loop`: mail that arrived
    while the process was down is read on startup rather than one poll interval
    later. A switched-off deployment or account makes `run_once` a cheap no-op
    (it returns a "skipped" report without touching the mailbox), so the loop
    itself does not need to know about either switch.

    The interval is re-read from the account settings after every scan, and
    `mail_trigger` (set by "Scan now" and by every settings save) cuts the wait
    short, so a changed poll interval or freshly entered credentials take
    effect without a restart. The 30 s floor keeps a bad stored value from
    turning the loop into a busy one.
    """
    rt = getattr(app.state, "mail", None)
    if rt is None:
        return
    trigger: asyncio.Event = app.state.mail_trigger
    while True:
        try:
            await asyncio.to_thread(rt.ingestor.run_once)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("mail loop error: %s", redact_exc(e))
        interval = await asyncio.to_thread(rt.ingestor.poll_interval_s)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(trigger.wait(), timeout=max(30.0, interval))
        trigger.clear()


# ── app factory ───────────────────────────────────────────────────────────────

def create_app(settings: Settings | None = None) -> FastAPI:
    # First, before anything can log: from here on every record from every
    # logger is scrubbed of the mail credentials. See smylted/mail/redact.py.
    from .mail.redact import install_log_redaction

    install_log_redaction()
    # And the access log keeps only the head of a capability token. A filter
    # rather than another record-factory scrub; see smylted/logredact.py.
    logredact.install()
    settings = settings or Settings.from_env()
    if any(os.environ.get(name) for name in (
            "SMYLTE_TELEGRAM_BOT_TOKEN", "SMYLTE_TELEGRAM_CHAT_ID",
            "TASKS_TELEGRAM_BOT_TOKEN", "TASKS_TELEGRAM_CHAT_ID")):
        # Named, never valued: the old bot token is still a credential.
        log.warning(
            "notify: SMYLTE_TELEGRAM_* is no longer read; notifications go through "
            "signal-bot (SMYLTE_SIGNAL_TOKEN, or Settings → Notifications). Remove it "
            "from smylte.env."
        )
    if settings.access_required and not (settings.access_team_domain and settings.access_aud):
        raise RuntimeError(
            "SMYLTE_ACCESS_REQUIRED is set but SMYLTE_ACCESS_TEAM_DOMAIN / SMYLTE_ACCESS_AUD "
            "are not configured — refusing to start unprotected."
        )
    verifier = AccessVerifier(settings)

    # Primary gate: the app's own username/password. Secure-by-default — with auth
    # enabled and no password configured, we refuse to start rather than run open.
    authenticator: Authenticator | None = None
    session_ttl: dict[str, int] = {"value": settings.session_ttl_s}

    def _refresh_session_ttl(stored: dict) -> None:
        """Adopt the stored session length, or fall back to the env default.

        Re-validated on the way in rather than trusted: the settings blob is a
        single JSON document that an older client, a restored backup or a hand
        edit can put anything into, and this one decides how long a login
        survives."""
        value = stored.get("session_ttl_s")
        ok = isinstance(value, int) and not isinstance(value, bool) and value in _SESSION_TTLS
        session_ttl["value"] = value if ok else settings.session_ttl_s
    if settings.auth_enabled:
        password_hash = settings.auth_password_hash
        if not password_hash and settings.auth_password:
            password_hash = hash_password(settings.auth_password)
            log.warning(
                "auth: hashing SMYLTE_AUTH_PASSWORD (plaintext env) at startup. Prefer "
                "SMYLTE_AUTH_PASSWORD_HASH via `python -m smylted hash-password` in production."
            )
        if not password_hash:
            raise RuntimeError(
                "auth enabled but no password set. Generate one with "
                "`python -m smylted hash-password` and set SMYLTE_AUTH_PASSWORD_HASH "
                "(or SMYLTE_AUTH_PASSWORD for dev, or SMYLTE_AUTH_ENABLED=false to run open)."
            )
        session_secret = settings.session_secret or secrets.token_hex(32)
        if not settings.session_secret:
            log.warning(
                "auth: SMYLTE_SESSION_SECRET unset — using an ephemeral secret; sessions "
                "won't survive a restart and every share link switches off on each one. "
                "Set it in production."
            )
        elif len(settings.session_secret) < 32:
            log.warning(
                "auth: SMYLTE_SESSION_SECRET is under 32 bytes — use a longer random secret "
                "(e.g. `python -c 'import secrets;print(secrets.token_hex(32))'`)."
            )
        # The session length is a setting, so the Authenticator reads it
        # through this rather than being handed a number at construction. Held
        # in memory — it is consulted on every authenticated request, and a
        # SQLite read per request to answer "how long is a session" would be a
        # poor trade. Seeded at startup, refreshed on every settings write.
        session_ttl["value"] = settings.session_ttl_s
        authenticator = Authenticator(
            user=settings.auth_user,
            password_hash=password_hash,
            secret=session_secret,
            ttl_s=lambda: session_ttl["value"],
            # The configured credential, not the derived hash: the plaintext dev
            # path re-hashes with a fresh salt every startup, and sessions must
            # survive an ordinary restart while dying on a real change.
            credential_id=settings.auth_password_hash or settings.auth_password,
        )
    elif not settings.access_required:
        # Deliberate dev/test posture, but loud: nothing gates /api at all.
        log.warning(
            "auth: SMYLTE_AUTH_ENABLED=false and SMYLTE_ACCESS_REQUIRED=false — "
            "the entire API is open to anyone who can reach this listener."
        )

    def credential_version() -> str:
        # Read through the Authenticator rather than captured, so a rotation
        # takes effect without rebuilding anything. With auth disabled there are
        # no credentials to bind to and everything carries "" — which then
        # matches, because there is no rotation to detect in that posture.
        # Defined once and handed to both readers, the connector's OAuth server
        # and the shares, so the two cannot disagree about what "the password
        # changed" means.
        return "" if authenticator is None else authenticator.credential_version

    # The Radicale storage hook (POST /internal/changed) is gated by this secret.
    # Never accept the well-known dev default in a real deployment: fall back to an
    # ephemeral secret (fails CLOSED — the hook simply won't authenticate) rather
    # than leaving the endpoint open to anyone who knows the default.
    hook_secret = settings.hook_secret
    if not hook_secret or hook_secret == "dev-hook-secret":
        hook_secret = secrets.token_hex(32)
        log.warning(
            "hook: SMYLTE_HOOK_SECRET is unset or the insecure default — using an "
            "ephemeral secret; the Radicale storage hook won't authenticate until "
            "SMYLTE_HOOK_SECRET (and /etc/smylte/hook-secret) are set to match."
        )

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = SmylteService(settings)
        svc.bind_loop(asyncio.get_running_loop())
        # A share switched on under one password is off under the next.
        svc.credential_version = credential_version
        app.state.service = svc
        app.state.sync_trigger = asyncio.Event()
        app.state.notify_trigger = asyncio.Event()
        app.state.mail_trigger = asyncio.Event()
        # The mail runtime first: it owns the secret store, which is where the
        # notifier reads the signal-bot token.
        app.state.mail = build_mail_runtime(settings, svc)
        app.state.notifier = _build_notifier(settings, svc, app.state.mail.secrets)
        if authenticator is not None:
            # Sessions ended before this process started stay ended.
            authenticator.load_revocations(await asyncio.to_thread(svc.live_revocations))
            _refresh_session_ttl(await asyncio.to_thread(svc.get_settings))
        await asyncio.to_thread(svc.bootstrap)
        loop_task = asyncio.create_task(_sync_loop(app))
        notify_task = asyncio.create_task(_notification_loop(app))
        mail_task = asyncio.create_task(_mail_loop(app))
        try:
            yield
        finally:
            # Every loop goes down BEFORE svc.close(), or the survivor's next
            # iteration writes to a closed SQLite connection and asyncio logs an
            # unretrieved exception on every restart.
            rt = getattr(app.state, "mail", None)
            if rt is not None:
                # Cancelling the task does not stop a scan already running in its
                # worker thread; this asks it to stop after the current message.
                rt.ingestor.request_stop()
            for task in (loop_task, notify_task, mail_task):
                task.cancel()
            for task in (loop_task, notify_task, mail_task):
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if rt is not None:
                # Let that message settle and its cursor save before the
                # connection it writes to is closed under it.
                await asyncio.to_thread(rt.ingestor.wait_idle, 20.0)
            notifier = getattr(app.state, "notifier", None)
            if notifier is not None:
                notifier.close()
            if rt is not None:
                rt.ingestor.jev.close()
            svc.close()

    app = FastAPI(title="smylted", version="0.1.0-phase1", lifespan=lifespan)

    # Ahead of the router, because that is the only place it works: FastAPI
    # buffers a pydantic body before the endpoint (and therefore before the
    # login limiter and the booking throttles) ever runs. See smylted/limits.py.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)

    # Content-Security-Policy. The script hash is derived from the index.html
    # this deployment actually serves rather than written down, so the two
    # cannot drift into a blank page — see smylted/csp.py. Read once, here: a
    # frontend rebuild therefore needs a restart, which docs/DEPLOY.md says.
    if settings.csp_mode != "off":
        index_path = os.path.join(settings.static_dir, "index.html")
        index_html: str | None = None
        try:
            with open(index_path, encoding="utf-8") as fh:
                index_html = fh.read()
        except OSError:
            # No frontend to protect (dev, tests, API-only). The policy still
            # ships for the API and the MCP pages; it just has no script hash.
            log.info("csp: no %s; serving the policy without a script hash", index_path)
        policy = policy_for_index(index_html)
        app.add_middleware(
            CSPMiddleware, policy=policy,
            report_only=settings.csp_mode == "report-only",
        )
        log.info(
            "csp: %s — %s",
            "report-only" if settings.csp_mode == "report-only" else "enforcing",
            policy,
        )

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(request: Request, exc: RequestValidationError):
        # FastAPI's default handler echoes the offending input back in the body.
        # A non-finite float round-trips through json.loads but not json.dumps,
        # so rendering the 422 itself raised and the client got a 500 instead —
        # on a validation failure, of all things. Keep what a client can act on
        # (where it was and what was wrong) and drop the echoed value.
        return JSONResponse(
            status_code=422,
            content={"detail": [
                {"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": e.get("msg")}
                for e in exc.errors()
            ]},
        )

    # Domain exceptions → meaningful statuses. Starlette matches handlers by MRO,
    # so ConflictError/NotFound/AuthError win over the DavError catch-all.
    @app.exception_handler(ConflictError)
    async def _conflict(request: Request, exc: ConflictError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(SlotTaken)
    async def _slot_taken(request: Request, exc: SlotTaken):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(KeyError)
    async def _unknown_item(request: Request, exc: KeyError):
        # The engine raises KeyError for an unknown uid/collection on write paths.
        return JSONResponse(
            status_code=404,
            content={"detail": str(exc.args[0]) if exc.args else "unknown resource"},
        )

    @app.exception_handler(DavNotFound)
    async def _dav_not_found(request: Request, exc: DavNotFound):
        # Logged in full, answered in general terms. `_raise_for` builds every
        # DavError message from `resp.request.url` — the fully resolved INTERNAL
        # URL, carrying the Radicale origin, the account name, the collection
        # UUID and the resource slug — and this was the one DAV handler that put
        # the raw message in the response body.
        #
        # That reaches the unauthenticated booking surface: any DAV round-trip
        # inside `book_slot` that 404s (the target calendar removed by another
        # client inside the sync interval, or the just-written resource deleted
        # between the PUT and the read-back) answered an anonymous visitor with
        # the owner's internal href. It is the sibling of the already-closed
        # "409 with the owner's internal CalDAV href", which was fixed by
        # rewording one ConflictError while this route kept shipping it.
        #
        # It was a poor answer for the owner too: deleting a task on a phone and
        # then ticking it complete in a still-open tab produced a toast reading
        # `GET http://127.0.0.1:5232/testuser/9f3e…/ab12cd.ics -> 404`.
        log.info("Radicale reported a missing resource: %s", exc)
        return JSONResponse(
            status_code=404,
            content={"detail": "that item no longer exists on the calendar server"},
        )

    @app.exception_handler(DavAuthError)
    async def _dav_auth(request: Request, exc: DavAuthError):
        log.error("Radicale rejected our credentials: %s", exc)
        return JSONResponse(
            status_code=502, content={"detail": "calendar server rejected the backend credentials"}
        )

    @app.exception_handler(DavError)
    async def _dav_error(request: Request, exc: DavError):
        log.error("CalDAV error: %s", exc)
        return JSONResponse(
            status_code=502, content={"detail": "calendar server unavailable, try again shortly"}
        )

    async def require_auth(
        session: str | None = Cookie(default=None, alias="smylte_session"),
        cf_token: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
    ) -> None:
        if authenticator is not None and not authenticator.verify_session(session):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication required")
        # Awaited: `verify` does its JWKS work in a thread, because PyJWT's client
        # is a synchronous urlopen with a 30 s default timeout and this is the
        # first thing every /api request touches. No-op unless access_required.
        await verifier.verify(cf_token)

    def _client_ip(request: Request) -> str:
        # The app binds 127.0.0.1 only (uvicorn host + host firewall), so the sole
        # socket peer is Caddy on loopback. Caddy OVERWRITES X-Real-IP with
        # Cloudflare's edge-verified CF-Connecting-IP — see deploy/Caddyfile.snippet:
        # `header_up X-Real-IP {http.request.header.CF-Connecting-IP}` — which
        # replaces any client-sent X-Real-IP, so a remote client cannot spoof it to
        # dodge the login/booking rate limiter. Trust it only when the peer is
        # loopback; otherwise fall back to the peer (defence in depth if the
        # loopback-bind invariant is ever broken).
        peer = request.client.host if request.client else "unknown"
        if peer in ("127.0.0.1", "::1"):
            real = request.headers.get("X-Real-IP")
            if real:
                return real.split(",")[0].strip()
        return peer

    api = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

    def _svc(request: Request) -> SmylteService:
        return request.app.state.service

    async def _run(fn, *a, **kw):
        return await asyncio.to_thread(fn, *a, **kw)

    async def _href(request: Request, list_id: str, *, component: str | None = None) -> str:
        # Threaded like every other service call. `resolve_list` takes the global
        # service lock, which is held across CalDAV I/O (a sync sweep, a write,
        # a PROPPATCH) for as long as the 30 s DAV timeout allows. Called
        # synchronously it blocked the EVENT LOOP rather than a worker thread,
        # so one slow Radicale froze the whole process — /healthz, /api/login,
        # the SSE keepalives and the static SPA included.
        href = await _run(_svc(request).resolve_list, list_id, component=component)
        if href is None:
            kind = {"VTODO": "list", "VEVENT": "calendar"}.get(component or "", "list")
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown {kind} {list_id}")
        return href

    async def _check_parent(request: Request, href: str, parent: str | None,
                            *, uid: str | None = None) -> None:
        """Refuse a parent that names nothing in this collection.

        RELATED-TO goes onto the VTODO verbatim, so an unresolvable value is not
        a display bug a refetch repairs — it is a subtask orphaned in the
        collection for every client that reads it, ours included. That failure
        was silent, which is how it survived long enough to be reported as a UI
        bug. `_children_map` joins within one collection, so that is the scope
        the check uses."""
        if parent is None:
            return
        if uid is not None and parent == uid:
            raise HTTPException(422, "a task cannot be its own parent")
        if not await _run(_svc(request).has_task, href, parent):
            raise HTTPException(422, f"unknown parent task {parent}")

    # -- lists --
    @api.get("/lists")
    async def get_lists(request: Request):
        return await _run(_svc(request).list_lists)

    @api.post("/lists", status_code=201)
    async def post_list(request: Request, body: CreateList):
        _check_color(body.color)
        return await _run(_svc(request).create_list, body.name, color=body.color)

    # -- collection management (shared by task lists and calendars) --
    @api.patch("/lists/{list_id}")
    @api.patch("/calendars/{list_id}")
    async def patch_list(request: Request, list_id: str, body: EditList):
        href = await _href(request, list_id)
        fs = body.model_fields_set
        _check_color(body.color)
        return await _run(
            _svc(request).update_collection, href,
            name=body.name,
            color=body.color,
            clear_color="color" in fs and body.color is None,
        )

    @api.delete("/lists/{list_id}", status_code=204)
    @api.delete("/calendars/{list_id}", status_code=204)
    async def delete_list(request: Request, list_id: str):
        href = await _href(request, list_id)
        await _run(_svc(request).delete_collection, href)
        # A bare Response, never JSONResponse: a 204 carries no body (RFC 9110
        # 6.4.1), and `content=None` renders b"null". uvicorn then aborts with
        # "Response content longer than Content-Length" and tears down the
        # connection, so every delete cost the client its keep-alive socket.
        # TestClient bypasses the protocol layer, which is why the suite is green
        # either way — check against a real server if you touch this.
        return Response(status_code=204)

    @api.post("/lists/reorder")
    @api.post("/calendars/reorder")
    async def reorder_lists(request: Request, body: ReorderLists):
        hrefs = [await _href(request, i) for i in body.ids]
        await _run(_svc(request).reorder_collections, hrefs)
        return {"ok": True}

    # -- tasks --
    @api.get("/lists/{list_id}/tasks")
    async def get_tasks(request: Request, list_id: str, include_done: bool = Query(True)):
        href = await _href(request, list_id, component="VTODO")
        return await _run(_svc(request).list_tasks, href, include_done=include_done)

    @api.post("/lists/{list_id}/tasks", status_code=201)
    async def post_task(request: Request, list_id: str, body: CreateTask):
        href = await _href(request, list_id, component="VTODO")
        _check_client_id(body.client_id)
        await _check_parent(request, href, body.parent)
        task = await _run(
            _svc(request).create_task, href, body.summary,
            edit=_edit_from_create(body), parent_uid=body.parent,
            client_id=body.client_id,
        )
        if body.notify_minutes_before is None or task is None:
            return task
        # After the wire write: the sidecar row is keyed on a uid that does not
        # exist until the create lands.
        return await _run(_svc(request).set_sidecar, href, task["uid"],
                          notify_minutes_before=body.notify_minutes_before) or task

    @api.get("/lists/{list_id}/tasks/{uid}")
    async def get_one_task(request: Request, list_id: str, uid: str):
        href = await _href(request, list_id, component="VTODO")
        dto = await _run(_svc(request).get_task, href, uid)
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown task {uid}")
        return dto

    @api.patch("/lists/{list_id}/tasks/{uid}")
    async def patch_task(request: Request, list_id: str, uid: str, body: EditTask):
        href = await _href(request, list_id, component="VTODO")
        await _check_parent(request, href, body.parent, uid=uid)
        dto = await _run(_svc(request).edit_task, href, uid, _edit_from_patch(body),
                         deadline_moved=bool(body.deadline_moved))
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown task {uid}")
        return dto

    @api.post("/lists/{list_id}/tasks/{uid}/complete")
    async def complete_task(request: Request, list_id: str, uid: str, done: bool = Query(True)):
        href = await _href(request, list_id, component="VTODO")
        return await _run(_svc(request).complete_task, href, uid, done=done)

    @api.post("/lists/{list_id}/tasks/{uid}/cancel")
    async def cancel_task(request: Request, list_id: str, uid: str):
        href = await _href(request, list_id, component="VTODO")
        return await _run(_svc(request).cancel_task, href, uid)

    @api.post("/lists/{list_id}/tasks/{uid}/park")
    async def park_task(request: Request, list_id: str, uid: str,
                        parked: bool = Query(True)):
        # A verb beside /complete and /cancel rather than a field on the sidecar
        # PUT, because parking is a lifecycle act and this is where lifecycle
        # acts live — even though what it writes happens to be a sidecar column
        # (service.park_task says why it has to be).
        href = await _href(request, list_id, component="VTODO")
        # The guard `put_sidecar` carries, for the reason it carries it: this
        # writes the sidecar, `store.set_sidecar` quietly does nothing for a uid
        # `items` does not hold, and without this the route would answer 200
        # with a `null` body where every sibling 404s the same uid.
        if not await _run(_svc(request).has_task, href, uid):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown task {uid}")
        return await _run(_svc(request).park_task, href, uid, parked=parked)

    @api.delete("/lists/{list_id}/tasks/{uid}", status_code=204)
    async def delete_task(request: Request, list_id: str, uid: str):
        href = await _href(request, list_id, component="VTODO")
        await _run(_svc(request).delete_task, href, uid)
        return Response(status_code=204)

    @api.post("/lists/{list_id}/tasks/{uid}/move")
    async def move_task(request: Request, list_id: str, uid: str, body: MoveTask):
        """Move a task, and its subtasks, to another list without deleting it.
        PATCH can't: a list is a CalDAV collection, so this is a copy and a
        delete on the wire (see `service.move_task`)."""
        src = await _href(request, list_id, component="VTODO")
        dst = await _href(request, body.list, component="VTODO")
        dto = await _run(_svc(request).move_task, src, dst, uid)
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown task {uid}")
        return dto

    @api.post("/tasks/reorder")
    async def reorder_tasks(request: Request, body: ReorderTasks):
        # Resolved before the write rather than inside it: an unknown list id is
        # a 404 for the whole request, so a reorder never half-lands.
        svc = _svc(request)
        placed: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        hrefs: dict[str, str] = {}
        for item in body.items:
            href = hrefs.get(item.list)
            if href is None:
                # Threaded, for the reason given on `_href`: this takes the
                # global service lock, and up to _MAX_REORDER_TASKS distinct
                # list ids can reach it in one request.
                resolved = await _run(svc.resolve_list, item.list, component="VTODO")
                if resolved is None:
                    raise HTTPException(
                        status.HTTP_404_NOT_FOUND, f"unknown list {item.list}")
                href = hrefs[item.list] = resolved
            key = (href, item.uid)
            # A uid repeated in the body would get two positions, the last one
            # winning — silently reordering something the user never dragged.
            if key in seen:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    f"{item.uid} listed twice")
            seen.add(key)
            placed.append(key)
        await _run(svc.reorder_tasks, placed)
        return {"ok": True}

    @api.put("/lists/{list_id}/tasks/{uid}/sidecar")
    async def put_sidecar(request: Request, list_id: str, uid: str, body: Sidecar):
        href = await _href(request, list_id, component="VTODO")
        # Check before writing, like every sibling route. This closed two things
        # and now closes one: `store.set_sidecar` used to do INSERT OR IGNORE
        # with no referential check, so an unknown uid answered 200 with a body
        # of `null` AND left a row behind with orphaned_at IS NULL — which
        # orphan_sidecar never sets (it only fires when a *known* item is
        # deleted) and gc_orphans therefore never reclaims.
        #
        # The ROW half now belongs to the store, which carries the same EXISTS
        # guard `set_sort_orders` does — a third door (the day-plan estimate
        # write-through) passed here unguarded and that is where the guard
        # belongs. This stays for the STATUS: without it the route returns
        # `get_task`'s None as a 200 with a `null` body, where every sibling
        # 404s the same uid. test_api.py asserts both halves.
        if not await _run(_svc(request).has_task, href, uid):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown task {uid}")
        fields = {k: v for k, v in body.model_dump().items() if v is not None}
        # Translated here rather than passed through: `store.set_sidecar` writes
        # what it is given and vets the names it accepts, so `forget_original_due`
        # would be refused as an unknown column — which is right. The request
        # names an act; the columns it clears are this layer's business.
        #
        # A false is not a request to remember something (there is nothing this
        # route could remember), so only a true does anything — the same reading
        # `if v is not None` above gives every other field.
        #
        # The why goes with the date: forgetting one forgets both, and a
        # forget sent with a reclassification wins, since there is then
        # nothing left to classify.
        if fields.pop("forget_original_due", False):
            fields["original_due"] = None
            fields["original_due_is_date"] = 0
            fields["original_due_moved"] = 0
        elif "original_due_moved" in fields:
            # Only a record that exists can be reclassified. Dropped rather
            # than refused: the DTO reads the flag through `original_due`
            # anyway, so a stray one would say nothing, and a client that
            # raced a forget gets the task back as it is.
            task = await _run(_svc(request).get_task, href, uid)
            if task and task["original_due"]:
                fields["original_due_moved"] = int(fields["original_due_moved"])
            else:
                del fields["original_due_moved"]
        return await _run(_svc(request).set_sidecar, href, uid, **fields)

    @api.put("/calendars/{cal_id}/events/{uid}/reminder")
    async def put_event_reminder(request: Request, cal_id: str, uid: str,
                                 body: EventReminder):
        """"Notify me N minutes before this event."

        The sidecar, not a VALARM. A VALARM is the interoperable answer and
        would be right if Smylte were the only client, but Tasks.org,
        Thunderbird and Apple Calendar share these collections and would each
        fire their own alarm off the same property — buying interop by
        notifying the owner three times. See the schema comment on the column.

        Keyed on the RESOURCE, so a recurring series has one reminder rather
        than one per occurrence: "twenty minutes before my standup" is a
        statement about the standup, not about next Tuesday's.
        """
        href = await _href(request, cal_id, component="VEVENT")
        # Checked before writing, like the task sidecar route: without it an
        # unknown uid answers 200 with a null body where every sibling 404s.
        if await _run(_svc(request).get_event, href, uid) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown event {uid}")
        fields = {k: v for k, v in body.model_dump().items() if v is not None}
        return await _run(_svc(request).set_event_sidecar, href, uid, **fields)

    # -- day plan (the Today tab) --
    @api.post("/day/{day}/open")
    async def post_day_open(request: Request, day: str):
        """Open a day, building its snapshot the first time. The only route that
        BUILDS a snapshot: GET below is a pure read, so a client prefetching a
        week cannot open six days it never showed anyone, and POST
        /day/{day}/entries puts a row on a day — which is enough to make it
        report planned — without ever deriving one."""
        return await _run(_svc(request).open_day, _check_day(day), create=True)

    @api.get("/day")
    async def get_day_range(
        request: Request,
        # `from` is a Python keyword, so the parameter carries the alias the
        # contract's query string actually uses.
        from_: str = Query(..., alias="from"),
        to: str = Query(...),
    ):
        """Planned days in [from, to) — `to` EXCLUSIVE. Days that were never
        opened are absent, so an empty list means "nothing planned in there",
        and a `to` at or before `from` is an empty range rather than an error.

        The span bound is enforced by the service (`DAY_RANGE_MAX_DAYS`), whose
        ValueError lands as the 422 below; the number lives next to the query it
        protects rather than being written out again here."""
        try:
            return await _run(_svc(request).day_range, _check_day(from_), _check_day(to))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.get("/completed")
    async def get_completed(
        request: Request,
        from_: str = Query(..., alias="from"),
        to: str = Query(...),
    ):
        """How many tasks were finished on each day of [from, to) — `to`
        EXCLUSIVE, like every other window here — and the total.

        A COUNT rather than the rows, because the callers want the number: the
        Home module draws it, the Today header states it, and shipping every
        completed task of a week to say "23" would be the same read the tasks
        pane already did.

        `from`/`to` rather than a week parameter, so the caller decides what a
        week is. The SPA has one convention for that (`weekStartOf`, Monday) and
        the connector has to answer for whatever a person asked about; a week
        baked in here would be a third opinion about where one begins.

        Same span bound and the same 422 as the day range above, from the
        service, for the same reason: this walks every task in every list."""
        try:
            return await _run(
                _svc(request).completed_counts, _check_day(from_), _check_day(to))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.get("/day/{day}")
    async def get_day(request: Request, day: str):
        return await _run(_svc(request).open_day, _check_day(day), create=False)

    @api.patch("/day/{day}")
    async def patch_day(request: Request, day: str, body: PatchDay):
        """What the owner says about a day, as opposed to what is on it.

        A PATCH on the DAY rather than on an entry, because none of these belong
        to any row: they are the day's own facts. Refused on a past day by the
        service, which turns that into the 422 below — a capacity is a plan and a
        shutdown is a boundary, and neither can be performed after the fact."""
        try:
            return await _run(
                _svc(request).set_day_ritual, _check_day(day),
                capacity_minutes=body.capacity_minutes, committed=body.committed,
                shutdown=body.shutdown, reflection=body.reflection,
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.post("/day/{day}/entries", status_code=201)
    async def post_day_entry(request: Request, day: str, body: CreateDayEntry):
        # 422 rather than the 404 the task routes answer for an unknown list.
        # The id is a field of the BODY here, not the path: a 404 on a POST whose
        # path exists would read as "there is no such day", which is never true —
        # every well-formed day exists, planned or not.
        checked = _check_day(day)
        try:
            return await _run(
                _svc(request).add_day_entry, checked,
                entry_id=body.entry_id, kind=body.kind,
                list_id=body.list, uid=body.uid, title=body.title,
                estimate_minutes=body.estimate_minutes,
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.post("/day/{day}/entries/{entry_id}/roll")
    async def post_roll_entry(request: Request, day: str, entry_id: str, body: RollEntry):
        """Move one entry to another day.

        A POST rather than a PATCH because it CREATES: the entry on the target
        day is new, and this one is stamped with where it went. Nothing moves and
        nothing is deleted — see `service.roll_entry`."""
        try:
            dto = await _run(
                _svc(request).roll_entry, _check_day(day), entry_id, _check_day(body.to))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown day entry {entry_id}")
        return dto

    @api.patch("/day/{day}/entries/{entry_id}")
    async def patch_day_entry(request: Request, day: str, entry_id: str, body: PatchDayEntry):
        try:
            dto = await _run(
                _svc(request).patch_day_entry, _check_day(day), entry_id,
                done=body.done, dropped=body.dropped, position=body.position,
                estimate_minutes=body.estimate_minutes, capped=body.capped,
            )
        except ValueError as e:
            # `done` on a TASK entry: a task's doneness is its VTODO STATUS, not
            # a column here. 422 rather than 404 — the entry exists, the field
            # does not apply to it. `capped` on a day that has run lands here
            # too, for the same reason a capacity does on PATCH /day/{day}.
            raise HTTPException(422, str(e)) from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown day entry {entry_id}")
        return dto

    # -- focus (working the day against a clock) --
    #
    # App-only state like the day plan, so SQL under the service lock. `{day}`
    # is the client's, like every /day/{day} route, and for the same reason: the
    # server does not guess "today" for a browser in another zone. Refusals —
    # a day that has run, a day nobody planned, a row that is not open — are the
    # service's ValueErrors and land as 422, exactly as they do on PATCH /day.
    # "No session" is the one 404: the day exists, the session does not.
    @api.get("/focus/{day}")
    async def get_focus(request: Request, day: str):
        """The day's session, ended or not — or null. A pure read."""
        return await _run(_svc(request).get_focus, _check_day(day))

    @api.post("/focus/{day}/start")
    async def post_focus_start(request: Request, day: str):
        try:
            return await _run(_svc(request).start_focus, _check_day(day))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.post("/focus/{day}/clock")
    async def post_focus_clock(request: Request, day: str, body: FocusClock):
        try:
            dto = await _run(
                _svc(request).focus_clock, _check_day(day), body.action,
                expect_phase=body.expect_phase, expect_intervals=body.expect_intervals,
                skip_break=body.skip_break,
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no focus session on {day}")
        return dto

    @api.post("/focus/{day}/cursor")
    async def post_focus_cursor(request: Request, day: str, body: FocusCursor):
        try:
            dto = await _run(
                _svc(request).focus_cursor, _check_day(day), body.action,
                entry_id=body.entry_id,
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no focus session on {day}")
        return dto

    # -- habits (the rules that put entries on a day) --
    #
    # A habit is app-only state and never reaches Radicale, so these four are
    # SQL under the service lock like the day-plan routes above. They are also
    # deliberately NOT under /settings: the service publishes `day_updated` for
    # each of them (App.tsx ignores `settings_updated` for its refetch bump), and
    # a habit belongs to the day plan, not to UI preferences.
    @api.get("/habits")
    async def get_habits(request: Request):
        """Every habit in position order, paused ones included — the paused ones
        are exactly what the screen that resumes them has to show."""
        return await _run(_svc(request).list_habits)

    @api.post("/habits", status_code=201)
    async def post_habit(request: Request, body: CreateHabit):
        try:
            return await _run(
                _svc(request).create_habit,
                title=body.title, days=body.days, position=body.position,
                estimate_minutes=body.estimate_minutes,
            )
        except ValueError as e:
            # An empty title, or a `days` that is not a weekday list — including
            # an rrule-shaped one, whose message names
            # docs/recurrence-findings.md rather than leaving the caller to guess
            # why "FREQ=WEEKLY;BYDAY=MO" is not a schedule this app takes.
            raise HTTPException(422, str(e)) from None

    @api.patch("/habits/{habit_id}")
    async def patch_habit(request: Request, habit_id: str, body: EditHabit):
        # An explicit null is refused rather than ignored, the same way
        # _LINK_NOT_NULL refuses one on a booking link. None is how the service
        # spells "the client did not send this field", so a null would be
        # silently dropped and the caller told its edit landed when nothing was
        # written. There is no field here a null could sensibly mean anything for:
        # "every day" is "", and resuming is paused=false.
        nulled = sorted(k for k in body.model_fields_set if getattr(body, k) is None)
        if nulled:
            raise HTTPException(
                422, f"these fields cannot be null: {', '.join(nulled)}")
        try:
            dto = await _run(
                _svc(request).update_habit, habit_id,
                title=body.title, days=body.days,
                paused=body.paused, position=body.position,
                estimate_minutes=body.estimate_minutes,
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown habit {habit_id}")
        return dto

    @api.delete("/habits/{habit_id}", status_code=204)
    async def delete_habit(request: Request, habit_id: str):
        """Delete the DEFINITION. Every occurrence this habit already put on a
        day stays there, with the title it copied at the time — that is the
        record of what the owner planned, and it is not a rule's to withdraw."""
        if not await _run(_svc(request).delete_habit, habit_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown habit {habit_id}")
        return Response(status_code=204)

    # -- the daily drawing --
    @api.get("/drawing")
    async def get_drawing(
        request: Request,
        # The one spelling the client sends. `date.fromisoformat` alone also
        # takes `20261116` and `2026-W47-1`, which would cache a second copy of
        # the same day under another key.
        day: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
        theme: Literal["light", "dark"] = "light",
        view: Literal["today", "tasks", "calendar", "settings", "month"] = "today",
    ):
        """The drawing for `day` (YYYY-MM-DD): its marks and the conditions
        each shows under, so the client toggles them against the day's state
        without asking again. Seeded by the account's salt, which never leaves
        the server. With view=month, the drawing for `day`'s month (the
        Calendar's page top), named by the month's first day."""
        try:
            d = date.fromisoformat(day)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        salt = await _run(_svc(request).drawing_salt)
        payload = await _run(drawing_payload, d, theme, salt, view=view)
        if payload is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no drawing")
        return JSONResponse(payload, headers={"Cache-Control": "private, max-age=3600"})

    # -- calendars / events --
    @api.get("/calendars")
    async def get_calendars(request: Request):
        return await _run(_svc(request).list_calendars)

    @api.post("/calendars", status_code=201)
    async def post_calendar(request: Request, body: CreateList):
        _check_color(body.color)
        return await _run(_svc(request).create_calendar, body.name, color=body.color)

    @api.get("/calendars/{cal_id}/events")
    async def get_events(request: Request, cal_id: str,
                         start: str = Query(...), end: str = Query(...)):
        href = await _href(request, cal_id, component="VEVENT")
        # 422 on a bad window bound. _parse_datelike reads "" as "unset", which
        # is right for an optional field but not for a required bound — the empty
        # string went straight through to the service and 500ed there.
        for name, value in (("start", start), ("end", end)):
            if _parse_datelike(value) is None:
                raise HTTPException(422, f"{name} is required (YYYY-MM-DD)")
        return await _run(_svc(request).events_in_range, href, start, end)

    @api.post("/calendars/{cal_id}/events", status_code=201)
    async def post_event(request: Request, cal_id: str, body: CreateEvent):
        href = await _href(request, cal_id, component="VEVENT")
        _check_client_id(body.client_id)
        event = await _run(
            _svc(request).create_event, href, body.summary,
            dtstart=_event_dt(body.start, body.all_day, required=True),
            dtend=_event_dt(body.end, body.all_day),
            edit=_event_edit_from_create(body),
            client_id=body.client_id,
        )
        if body.notify_minutes_before is None or event is None:
            return event
        return await _run(_svc(request).set_event_sidecar, href, event["uid"],
                          notify_minutes_before=body.notify_minutes_before) or event

    @api.get("/calendars/{cal_id}/events/{uid}")
    async def get_one_event(request: Request, cal_id: str, uid: str):
        href = await _href(request, cal_id, component="VEVENT")
        dto = await _run(_svc(request).get_event, href, uid)
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown event {uid}")
        return dto

    @api.patch("/calendars/{cal_id}/events/{uid}")
    async def patch_event(request: Request, cal_id: str, uid: str, body: EditEvent):
        href = await _href(request, cal_id, component="VEVENT")
        _check_scope(body.scope or "all")
        _check_recurrence_id(body.recurrence_id, body.scope or "all")
        try:
            dto = await _run(
                _svc(request).edit_event, href, uid, _event_edit_from_patch(body),
                recurrence_id=body.recurrence_id, scope=body.scope or "all",
            )
        except ValueError as e:
            # e.g. a series shift that would switch all-day <-> timed
            raise HTTPException(422, str(e)) from None
        except OverflowError:
            # A boundary date parses fine and only blows up in the arithmetic
            # deep in the edit path. OverflowError is not a ValueError, so it
            # escaped as a 500 — the same trap the public booking route already
            # guards. The rule writer saturates now, so this is the backstop for
            # any other date arithmetic that reaches the edge.
            raise HTTPException(422, "date is out of range") from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown event {uid}")
        return dto

    @api.post("/calendars/{cal_id}/events/{uid}/move")
    async def move_event(request: Request, cal_id: str, uid: str, body: MoveEvent):
        src = await _href(request, cal_id, component="VEVENT")
        dst = await _href(request, body.calendar, component="VEVENT")
        dto = await _run(_svc(request).move_event, src, dst, uid)
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown event {uid}")
        return dto

    @api.delete("/calendars/{cal_id}/events/{uid}", status_code=204)
    async def delete_event(
        request: Request, cal_id: str, uid: str,
        recurrence_id: str | None = Query(default=None),
        scope: str = Query(default="all"),   # all|this|thisandfuture
    ):
        href = await _href(request, cal_id, component="VEVENT")
        _check_scope(scope)
        _check_recurrence_id(recurrence_id, scope)
        try:
            await _run(
                _svc(request).delete_event, href, uid,
                recurrence_id=recurrence_id, scope=scope,
            )
        except ValueError as e:
            # The same mapping `patch_event` has, and for the same reasons — the
            # scoped delete reaches `split_series`, which now refuses an anchor
            # that names no occurrence. Without this the refusal escaped as a 500
            # where the sibling route answers a clean 422.
            raise HTTPException(422, str(e)) from None
        return Response(status_code=204)

    # -- scheduling (booking links; owner side) --
    _LINK_SIMPLE_FIELDS = ("title", "description", "duration_minutes", "timezone",
                           "availability", "show_busy", "buffer_minutes",
                           "min_notice_hours", "horizon_days", "enabled")

    # Every EditBookingLink field is Optional so it can be OMITTED, which makes an
    # explicit `null` indistinguishable from "leave alone" by type — only
    # `model_fields_set` tells them apart. These columns are NOT NULL, so a sent
    # null reached SQLite as an IntegrityError, which no handler maps: a 500, with
    # the fields updated before it already committed. (`description` is nullable;
    # `timezone`/`availability` already answer 422 from _normalize_link_fields;
    # `show_busy`/`enabled` coerce to 0.)
    _LINK_NOT_NULL = ("title", "duration_minutes", "buffer_minutes",
                      "min_notice_hours", "horizon_days")

    @api.get("/scheduling/links")
    async def get_booking_links(request: Request):
        return await _run(_svc(request).list_booking_links)

    @api.post("/scheduling/links", status_code=201)
    async def post_booking_link(request: Request, body: CreateBookingLink):
        fields = {k: getattr(body, k) for k in _LINK_SIMPLE_FIELDS}
        fields["calendar_href"] = await _href(request, body.calendar)
        try:
            return await _run(_svc(request).create_booking_link, fields)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.patch("/scheduling/links/{token}")
    async def patch_booking_link(request: Request, token: str, body: EditBookingLink):
        fs = body.model_fields_set          # only fields the client actually sent
        fields = {k: getattr(body, k) for k in _LINK_SIMPLE_FIELDS if k in fs}
        nulled = [k for k in _LINK_NOT_NULL if k in fields and fields[k] is None]
        if nulled:
            raise HTTPException(
                422, f"these fields cannot be null: {', '.join(sorted(nulled))}")
        if "calendar" in fs:
            fields["calendar_href"] = await _href(request, body.calendar)
        try:
            dto = await _run(_svc(request).update_booking_link, token, fields)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown booking link {token}")
        return dto

    @api.delete("/scheduling/links/{token}", status_code=204)
    async def delete_booking_link(request: Request, token: str):
        if not await _run(_svc(request).delete_booking_link, token):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown booking link {token}")
        return Response(status_code=204)

    @api.get("/scheduling/bookings")
    async def get_bookings(request: Request, link: str | None = Query(default=None)):
        return await _run(_svc(request).list_bookings, link)

    # -- settings (account-synced UI preferences) --
    def _public_settings(stored: dict, token_status) -> dict:
        """The settings blob as the browser may see it.

        The signal-bot token lives in the secret store, never in this blob, and
        this document is fetched on every page load — so no token is ever part
        of it. What the UI needs is two booleans from the store's
        `SecretStatus`: whether a token is set, and whether SMYLTE_SIGNAL_TOKEN
        set it (then Settings cannot change it). `token_status` is None when
        the app has no secret store; both are then False.

        The two keys of the old Telegram transport are dropped if a legacy blob
        still holds them (store.init_db scrubs them at start; this covers a
        blob written back from somewhere else).
        """
        out = dict(stored)
        out.pop("notify_telegram_bot_token", None)
        out.pop("notify_telegram_chat_id", None)
        out.pop("notify_signal_token", None)
        out["notify_signal_token_set"] = bool(token_status is not None and token_status.set)
        out["notify_signal_token_env"] = bool(
            token_status is not None and token_status.source == "env")
        return out

    async def _signal_token_status(request: Request):
        """The token's `SecretStatus`, or None without a secret store. Read
        defensively, like `notify_trigger`: a test may build the app without
        the lifespan. `status` never raises on an unusable store."""
        rt = getattr(request.app.state, "mail", None)
        if rt is None:
            return None
        return await asyncio.to_thread(rt.secrets.status, "signal_token")

    def _desk_query(
        face: str | None, *, palette: str | None = None, w: int | None = None,
        h: int | None = None, rotate: int | None = None,
    ) -> None:
        """Refuse a `face` query the desk face cannot draw, from the query alone.
        Nothing when `face` is None. `w`, `h` and `rotate` are checked only when
        the query gave them; a stored size or rotation is checked by the caller,
        with the same words (`_desk_geometry`)."""
        if face is None:
            return
        if face not in render.FACES:
            raise HTTPException(422, "face must be " + " or ".join(render.FACES))
        if palette is not None:
            raise HTTPException(422, "the desk face is 1-bit only — palette does not apply")
        _desk_geometry(w, h, rotate)

    def _desk_geometry(w: int | None, h: int | None, rotate: int | None) -> None:
        """The desk face's two geometry refusals. `X-Display-Error: desk-face`
        tells a panel the face, not the display, is what was refused, so it can
        ask again without `face`."""
        if (w is not None and w != desk_face.WIDTH) or (h is not None and h != desk_face.HEIGHT):
            raise HTTPException(
                422, f"the desk face is drawn for {desk_face.WIDTH}×{desk_face.HEIGHT}",
                headers={"X-Display-Error": "desk-face"})
        if rotate is not None and rotate not in (0, 180):
            raise HTTPException(
                422, "the desk face is drawn only at rotation 0 and 180",
                headers={"X-Display-Error": "desk-face"})

    # -- displays (the passive screens) --
    #
    # CRUD only. The frame a display actually fetches is the PUBLIC route far
    # below, reached by the display's own token and never by a session — which
    # is the whole reason these two sets of routes are written apart rather than
    # sharing a prefix: everything under `api` is behind `require_auth`, and a
    # screen on a wall has no session to authenticate with.
    @api.get("/displays")
    async def get_displays(request: Request):
        return await _run(_svc(request).list_displays)

    # Registered ABOVE `/displays/{token}` for the reason the public suffix
    # routes are: `{token}` is `[^/]+` and would swallow "preview.png" whole,
    # answering 404 for a display nobody made. That bug has already shipped once
    # in this file.
    @api.api_route("/displays/preview.png", methods=["GET", "HEAD"])
    async def get_display_preview(
        request: Request,
        mode: str = Query(default="calendar"),
        palette: str | None = Query(default=None),
        w: int = Query(default=800, ge=100, le=4096),
        h: int = Query(default=480, ge=100, le=4096),
        rotate: int = Query(default=0),
        hide_done_habits: bool = Query(default=True),
        hide_done_tasks: bool = Query(default=True),
        face: str | None = Query(default=None),
    ):
        """A display rendered for a panel nobody owns yet. Settings → Developer.

        BEHIND THE SESSION, unlike everything else that draws a display, and
        that is the point of it existing at all: checking a layout at eleven
        panel sizes should not require minting eleven live tokens — each one a
        credential that reaches this calendar without a session — and then
        remembering to revoke them.

        It writes nothing: no row, no token, no `last_seen_at`. And it renders
        through exactly the same frame builder and rasterizer the token routes
        use, so what is previewed is what would ship.
        """
        if rotate not in (0, 90, 180, 270):
            raise HTTPException(422, "rotate must be 0, 90, 180 or 270")
        if w * h > render.MAX_PIXELS:
            raise HTTPException(
                422,
                f"{w}×{h} is more than the {render.MAX_PIXELS:,} pixels "
                "a display render may cover")
        _desk_query(face, palette=palette, w=w, h=h, rotate=rotate)
        fields = {
            "name": "Preview", "mode": mode,
            # The desk face is one bit whatever the palette; its frame says eink.
            "palette": "eink" if face else (palette if palette is not None else "color"),
            "rotation": rotate,
            "hide_done_habits": hide_done_habits,
            "hide_done_tasks": hide_done_tasks,
        }
        svc = _svc(request)
        try:
            # `desk` only with a face, so a call without one is the call it was.
            frame = await _run(svc.preview_display_frame, fields,
                               **({"desk": True} if face else {}))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        drawing = await _run(svc.desk_drawing, frame) if face else None
        body, media = await asyncio.to_thread(
            render.render_frame, frame, width=w, height=h,
            rotation=rotate, fmt="png", face=face, drawing=drawing)
        return Response(
            content=body, media_type=media,
            # A preview is the account's own calendar drawn as a picture. It is
            # behind the session and must not sit in a shared cache any more
            # than the token routes' images do.
            headers={"Cache-Control": "no-store, private"})

    @api.get("/displays/preview")
    async def get_display_preview_frame(
        request: Request,
        mode: str = Query(default="calendar"),
        palette: str = Query(default="color"),
        hide_done_habits: bool = Query(default=True),
        hide_done_tasks: bool = Query(default=True),
        refs: bool = Query(default=False),
        name: str = Query(default="Preview", max_length=100),
        face: str | None = Query(default=None),
    ):
        """The same preview as JSON, for the browser face and for reading the
        numbers the picture cannot show — how many items a day carries, what the
        frame capped away.

        Also the frame behind the signed-in display mode, which asks with
        `refs=true` for what its taps and drags write to. Behind the session,
        like everything under `api`; the token routes never carry refs."""
        _desk_query(face)
        try:
            return await _run(_svc(request).preview_display_frame, {
                "name": name, "mode": mode, "palette": palette,
                "hide_done_habits": hide_done_habits,
                "hide_done_tasks": hide_done_tasks,
            }, refs=refs, **({"desk": True} if face else {}))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.post("/displays", status_code=201)
    async def post_display(request: Request, body: CreateDisplay):
        try:
            return await _run(_svc(request).create_display, body.model_dump())
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.patch("/displays/{token}")
    async def patch_display(request: Request, token: str, body: EditDisplay):
        # An explicit null is refused rather than ignored, exactly as
        # `patch_habit` refuses one and for the same reason: None is how the
        # service spells "the client did not send this", so a null would be
        # dropped silently and the caller told an edit landed that never did.
        # The panel dimensions clear with 0, which is why they are not an
        # exception here.
        nulled = sorted(k for k in body.model_fields_set if getattr(body, k) is None)
        if nulled:
            raise HTTPException(
                422, f"these fields cannot be null: {', '.join(nulled)}")
        fields = body.model_dump(exclude_unset=True)
        # 0 is the clear for the panel size — see EditDisplay — and the store
        # holds NULL for "the request will say".
        for key in ("panel_width", "panel_height"):
            if fields.get(key) == 0:
                fields[key] = None
        try:
            dto = await _run(_svc(request).update_display, token, fields)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown display {token}")
        return dto

    @api.post("/displays/{token}/rotate")
    async def post_rotate_display(request: Request, token: str):
        """Re-key a display whose URL got out.

        A separate route rather than a field on PATCH, because it is a separate
        decision: every other edit changes what a screen SHOWS and this one
        changes what reaches it. It also cannot be expressed as a field — the
        token is the primary key, so "set the token" would have to be "set it to
        something the client chose", and a client-chosen bearer credential is
        exactly what `secrets.token_urlsafe` exists to prevent.
        """
        dto = await _run(_svc(request).rotate_display_token, token)
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown display {token}")
        return dto

    @api.delete("/displays/{token}", status_code=204)
    async def delete_display(request: Request, token: str):
        if not await _run(_svc(request).delete_display, token):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown display {token}")
        return Response(status_code=204)

    # -- shares: the owner's side of a view for another person --
    #
    # Keyed by the share's `id`, never its token, so no owner URL, and no line
    # of the access log for one, carries the credential. The token is in the
    # DTO these return, because copying the link is what Settings is for.
    @api.get("/shares")
    async def get_shares(request: Request):
        return await _run(_svc(request).list_shares)

    @api.post("/shares", status_code=201)
    async def post_share(request: Request, body: CreateShare):
        try:
            return await _run(_svc(request).create_share, body.model_dump())
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.get("/shares/{share_id}/preview")
    async def get_share_preview(request: Request, share_id: str):
        """What the person sees, for "See what they see". The payload itself,
        built by the same code as the public route, and written nowhere."""
        view = await _run(_svc(request).preview_share, share_id)
        if view is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown share {share_id}")
        # The owner's data on the owner's session: no shared cache may keep it.
        return JSONResponse(view, headers={"Cache-Control": "no-store, private"})

    @api.patch("/shares/{share_id}")
    async def patch_share(request: Request, share_id: str, body: EditShare):
        # An explicit null is refused rather than ignored, for the reason
        # `patch_display` gives: None is how the service spells "not sent".
        nulled = sorted(k for k in body.model_fields_set if getattr(body, k) is None)
        if nulled:
            raise HTTPException(
                422, f"these fields cannot be null: {', '.join(nulled)}")
        try:
            dto = await _run(_svc(request).update_share, share_id,
                             body.model_dump(exclude_unset=True))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown share {share_id}")
        return dto

    @api.post("/shares/{share_id}/rotate")
    async def post_rotate_share(request: Request, share_id: str):
        """Re-key a share whose URL got out. A separate route for the reason
        `post_rotate_display` gives: a client never chooses a bearer token."""
        dto = await _run(_svc(request).rotate_share_token, share_id)
        if dto is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown share {share_id}")
        return dto

    @api.delete("/shares/{share_id}", status_code=204)
    async def delete_share(request: Request, share_id: str):
        if not await _run(_svc(request).delete_share, share_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown share {share_id}")
        return Response(status_code=204)

    @api.get("/settings")
    async def get_settings(request: Request):
        stored = await _run(_svc(request).get_settings)
        return _public_settings(stored, await _signal_token_status(request))

    @api.put("/settings")
    async def put_settings(request: Request, body: SettingsPatch):
        _check_session_ttl(body.session_ttl_s)
        patch = body.model_dump(exclude_unset=True)
        # Never part of the blob: it goes to the secret store, and BEFORE
        # anything else in the patch is written, so a refused token leaves the
        # whole PUT unapplied rather than half of it.
        token = patch.pop("notify_signal_token", None)
        if token is not None:
            rt = getattr(request.app.state, "mail", None)
            if rt is None:
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    "the secret store is not available")
            held = await asyncio.to_thread(rt.secrets.status, "signal_token")
            if held.source == "env":
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "the token is set by SMYLTE_SIGNAL_TOKEN, which overrides one saved "
                    "here; unset it to manage the token in Settings",
                )
            try:
                # "" deletes it, which SecretStore.set already does.
                await asyncio.to_thread(rt.secrets.set, "signal_token", token)
            except SecretStoreError as e:
                # str() is safe by contract: it never contains a secret.
                raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
        merged = await _run(_svc(request).update_settings, patch)
        # Adopted straight away, so shortening the session takes effect on the
        # next request rather than the next restart.
        _refresh_session_ttl(merged)
        # Wake the scheduler so a changed digest hour or a re-enabled rule takes
        # effect now rather than on the next tick. Read defensively: four test
        # modules build the app without the lifespan and hand-wire app.state, so
        # the attribute may simply not be there.
        notify_trigger = getattr(request.app.state, "notify_trigger", None)
        if notify_trigger is not None:
            notify_trigger.set()
        return _public_settings(merged, await _signal_token_status(request))

    # -- notifications --
    #
    # Read-only, and deliberately so. Everything that CONFIGURES notifications
    # is a preference and goes through PUT /api/settings with the rest; this is
    # the one thing that is not a preference — what the bot has actually been
    # saying — so the owner can audit the channel without opening Signal, and
    # can see what the daily ceiling swallowed (`silent` on a rule that buzzes).
    @api.get("/notifications/recent")
    async def get_recent_notifications(request: Request, limit: int = Query(50, ge=1, le=200)):
        rows = await _run(_svc(request).notifications, store.recent_notifications, limit=limit)
        return {"deliveries": rows, "triggers": list(NOTIFY_TRIGGERS)}

    @api.post("/notifications/test")
    async def post_test_notification(request: Request):
        """Send one message now, to prove the configuration works.

        The whole reason this exists: every way of getting the setup wrong
        fails identically and silently — signal-bot not running, a wrong or
        mistyped token, the Smylte source disabled on the bot all end as
        "nothing arrived". Without a button that reports the actual error, the
        owner's only feedback loop is to wait for tomorrow's digest not to come.

        Deliberately NOT ledgered: it is not an occasion, it is a check, and the
        owner may want to run it twice. It also ignores the daily ceiling and
        the per-rule switches for the same reason — they govern what the app
        decides to say, and this is the owner speaking.
        """
        notifier = getattr(request.app.state, "notifier", None)
        if notifier is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "notifications are disabled for this deployment "
                "(SMYLTE_NOTIFY_ENABLED=false)",
            )
        ok, detail = await asyncio.to_thread(notifier.send_test)
        if not ok:
            # 409 rather than 502: nothing is broken about this server, the
            # configuration does not work yet, and the body says how.
            raise HTTPException(status.HTTP_409_CONFLICT, detail)
        return {"sent": True, "detail": detail}

    # -- tags / search / sync --
    @api.get("/tags")
    async def get_tags(request: Request):
        return await _run(_svc(request).all_tags)

    @api.get("/search")
    async def search(request: Request, q: str = Query(min_length=1)):
        return await _run(_svc(request).search, q)

    @api.post("/sync")
    async def manual_sync(request: Request):
        stats = await _run(_svc(request).sync_all)
        return [{"list": s.collection_href, "upserted": s.upserted, "removed": s.removed,
                 "full_resync": s.full_resync} for s in stats]

    # -- live updates (SSE) --
    @api.get("/events")
    async def events(
        request: Request,
        session: str | None = Cookie(default=None, alias="smylte_session"),
    ):
        svc = _svc(request)
        queue = svc.subscribe()

        def still_authorised() -> bool:
            # require_auth ran once, at connect. This stream then outlives every
            # later check: POST /api/logout is the only thing that makes a stolen
            # cookie stop working, and it never reached a connection already open,
            # so a revoked session kept receiving every create/update/delete for
            # as long as it held the socket. The keepalive already wakes this loop
            # every 15s, so re-checking here retires a revoked — or simply expired
            # — stream within one interval and costs one HMAC verify.
            return authenticator is None or authenticator.session_claims(session) is not None

        async def gen():
            try:
                yield "retry: 3000\n\n"
                yield f"data: {json.dumps({'type': 'hello'})}\n\n"
                while True:
                    if await request.is_disconnected() or not still_authorised():
                        break
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if not still_authorised():
                        break
                    yield f"data: {json.dumps(ev)}\n\n"
            finally:
                svc.unsubscribe(queue)

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # -- email ingestion (settings, tests, scan, suggestions) --
    # Lives in its own module; registered here so it sits behind require_auth
    # with every other /api route.
    from .mail.routes import register as _register_mail

    _register_mail(api)

    app.include_router(api)

    # -- auth (login/logout/me are deliberately NOT behind require_auth) --
    # Caps concurrent password hashes. Per-app (not a module global) so tests
    # don't share it, matching the limiter instances below.
    login_hashes = asyncio.Semaphore(4)
    # ...and caps the RATE, which the semaphore never did. `login_hashes` bounds
    # memory; `authenticator.limiter` bounds one client. Neither bounds the
    # guess budget, because the limiter's key is the caller's own address and a
    # routed /48 supplies 65 536 of them. Shared with the consent screen, which
    # runs the same hash on the same unauthenticated surface — see the semaphore
    # beside it and `HashBudget` for the sizing.
    hash_budget = HashBudget()
    @app.post("/api/login")
    async def login(request: Request, body: Login):
        if authenticator is None:
            return {"authenticated": True, "user": "dev", "auth_enabled": False}
        key = limiter_key(_client_ip(request))   # IPv6 collapses to its /64
        # Reserve the attempt BEFORE the hash, not after the verdict: the hash is
        # awaited, so a read-only check would let every request that arrives
        # during it through on one credit. Same reserve-first shape the public
        # booking routes already use in _throttle.
        if not authenticator.limiter.attempt(key):
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too many attempts, try later",
                headers={"Retry-After": str(authenticator.limiter.retry_after(key))},
            )
        # ...and the global budget, AFTER the per-client one. The order is
        # load-bearing: a client already over its own allowance must be turned
        # away by its own counter rather than spending from the shared pool, or
        # one address could empty the budget for everyone.
        if not hash_budget.take():
            # No hash ran, so this was not a guess: hand the reservation back.
            # Without this a drained bucket charged the caller a failure per
            # refusal, and the bucket is drained by the ATTACKER — ~6 wrong
            # guesses a minute over rotating /64s keep it dry indefinitely.
            # The owner, retrying their CORRECT password as the header told
            # them to, hit their fifth refusal and `attempt()` locked their key
            # for 900 s: the fifteen-minute wall HashBudget exists to prevent,
            # outliving the attacker stopping. `release` is the shape for this
            # (reserve up front, release when the outcome did not happen), and
            # the booking routes already use it that way.
            authenticator.limiter.release(key)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too many attempts, try later",
                headers={"Retry-After": str(hash_budget.retry_after())},
            )
        # scrypt is memory-hard by design (~16 MiB a call), so unbounded
        # concurrency is an unauthenticated memory amplifier — and every other
        # endpoint shares this thread pool.
        async with login_hashes:
            ok = await asyncio.to_thread(
                authenticator.check_credentials, body.username, body.password
            )
        if not ok:
            # The attempt is already recorded by attempt() above.
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid credentials")
        authenticator.limiter.record_success(key)
        # The right answer costs nothing: the budget is a GUESS budget, and the
        # owner logging in must not spend from the same pool their attacker is
        # draining. One token back, not a reset — see HashBudget.give_back.
        hash_budget.give_back()
        resp = JSONResponse({"authenticated": True, "user": authenticator.user})
        resp.set_cookie(
            "smylte_session", authenticator.issue_session(),
            max_age=authenticator.ttl_s, httponly=True,
            secure=settings.cookie_secure, samesite="strict", path="/",
        )
        return resp

    @app.post("/api/logout")
    async def logout(
        request: Request,
        session: str | None = Cookie(default=None, alias="smylte_session"),
    ):
        # Clearing the cookie only asks the browser to forget the token; the
        # token itself stays valid for the rest of its TTL. Withdraw this one by
        # name so a copy of it is refused too — other devices keep their own.
        if authenticator is not None and session:
            claims = authenticator.session_claims(session)
            jti, exp = (claims or {}).get("jti"), (claims or {}).get("exp")
            if jti and exp:
                authenticator.revoke(jti, float(exp))
                await _run(_svc(request).revoke_session, jti, float(exp))
        resp = JSONResponse({"authenticated": False})
        resp.delete_cookie("smylte_session", path="/")
        # And the pre-rename cookie. Nothing reads `tasks_session` any more, so
        # it is inert against this app — but it is a browser holding a still-
        # valid signed token, and clearing credentials is the one thing logout
        # exists to do. Costs a header; removable once no browser can plausibly
        # still be carrying one.
        resp.delete_cookie("tasks_session", path="/")
        return resp

    @app.get("/api/me")
    async def me(session: str | None = Cookie(default=None, alias="smylte_session")):
        if authenticator is None:
            return {"authenticated": True, "user": "dev", "auth_enabled": False}
        if not authenticator.verify_session(session):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not authenticated")
        return {"authenticated": True, "user": authenticator.user, "auth_enabled": True}

    # -- public booking pages (token-gated, deliberately NOT behind require_auth) --
    #
    # The token is the whole secret (token_urlsafe(16) = 128 bits — enumeration
    # is infeasible), and unknown vs disabled links are indistinguishable 404s.
    # Per-app limiter instances (not module globals) so tests don't share state.
    public_get_limiter = RateLimiter(max_fails=120, window_s=300, lockout_s=300)
    public_post_limiter = RateLimiter(max_fails=15, window_s=3600, lockout_s=3600)
    # Second layer for the write path: a per-LINK ceiling. The per-client
    # limiter keys on the /64 (limiter_key), but an attacker with many
    # prefixes/botnet nodes gets a fresh counter each — this cap bounds the
    # total junk-event rate a single link can produce regardless of source.
    # Generous for real clients (30 bookings/h on one personal link).
    #
    # It counts BOOKINGS, not requests. A booking link is meant to be published,
    # so holding the token is not evidence of anything: when every request spent
    # the budget, anyone who received the link could burn it down and — at about
    # one request a minute, within reach of a couple of addresses — keep it
    # locked out permanently, with the owner seeing nothing but 429s. Spending it
    # only on a booking that actually landed keeps the ceiling on what it was
    # written to bound (events written) and takes the denial-of-service away.
    public_post_link_limiter = RateLimiter(max_fails=30, window_s=3600, lockout_s=1800)

    def _gate(
        key: str, limiter: RateLimiter, extra_headers: dict[str, str] | None = None,
    ) -> None:
        """Refuse if the key is already locked out. Spends nothing."""
        if not limiter.allowed(key):
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too many requests, try later",
                headers={**(extra_headers or {}),
                         "Retry-After": str(limiter.retry_after(key))},
            )

    def _throttle(
        key: str, limiter: RateLimiter, extra_headers: dict[str, str] | None = None,
    ) -> None:
        _gate(key, limiter, extra_headers)
        limiter.record_failure(key)   # every request counts: request-rate semantics

    def _public_throttle(request: Request, limiter: RateLimiter) -> None:
        _throttle(limiter_key(_client_ip(request)), limiter)

    @app.get("/api/public/booking/{token}")
    async def public_booking_info(request: Request, token: str):
        _public_throttle(request, public_get_limiter)
        info = await _run(_svc(request).public_link_info, token)
        if info is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown booking link")
        return info

    @app.post("/api/public/booking/{token}/book", status_code=201)
    async def public_booking_book(request: Request, token: str, body: PublicBook):
        _public_throttle(request, public_post_limiter)
        _check_client_id(body.client_id)
        if not _EMAIL_RE.fullmatch(body.email.strip()):
            raise HTTPException(422, "invalid email address")
        if not body.name.strip():
            raise HTTPException(422, "name is required")
        # Reserve the link's credit BEFORE the await, and give it back if
        # nothing landed. A read-only gate here was a check-then-act: book_slot
        # is awaited, so every request that arrived while earlier ones were
        # inside it saw a counter that had not moved, and an arbitrary number
        # passed the ceiling together simply by being sent in parallel. This is
        # the same reserve-first shape the login route uses; `release` is what
        # keeps the other half of the contract, that a request which wrote
        # nothing costs nothing.
        link_key = f"link:{token}"
        if not public_post_link_limiter.attempt(link_key):
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too many requests, try later",
                headers={"Retry-After": str(public_post_link_limiter.retry_after(link_key))},
            )
        try:
            result = await _run(
                _svc(request).book_slot, token,
                start_iso=body.start, name=body.name.strip(),
                email=body.email.strip(), notes=body.notes,
                client_id=body.client_id,
            )
        except OverflowError:
            # A syntactically valid but extreme ISO start (year 9999, year 1)
            # parses fine and only blows up in the tz conversion inside
            # book_slot. OverflowError is not a ValueError, so it escaped as a
            # 500 — on the one route an unauthenticated caller can reach.
            public_post_link_limiter.release(link_key)
            raise HTTPException(422, "start is out of range") from None
        except ValueError as e:
            public_post_link_limiter.release(link_key)
            raise HTTPException(422, str(e)) from None
        except BaseException:
            # SlotTaken (409) included: a refused booking wrote nothing, and the
            # ceiling counts events written.
            public_post_link_limiter.release(link_key)
            raise
        if result is None:
            public_post_link_limiter.release(link_key)
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown booking link")
        result, created = result
        if not created:
            # A replay: the confirmation came from the booking already on the
            # calendar, so no VEVENT was written and the budget is not spent.
            # Charging it made the replay path a denial-of-service against the
            # published link — the exact one this ceiling was rewritten to close.
            public_post_link_limiter.release(link_key)
        return result

    # -- displays: the frame a screen on a wall fetches --
    #
    # Token-gated and deliberately NOT behind require_auth, the same shape the
    # booking pages above take. The difference is what the token reaches, and it
    # is worth being explicit about: a booking link shows a stranger a redacted
    # busy grid, while this shows the owner's actual events and actual habits.
    # It is a bearer credential for private data, living in a Raspberry Pi's
    # autostart file, and the honest mitigations are that it is 32 bytes rather
    # than 16, that it reaches exactly one read-only call, that it can be
    # rotated without rebuilding the display, and that `last_seen_at` makes an
    # abandoned one visible in Settings.
    #
    # Its own limiter, sized for what a display actually does. A screen polls on
    # a timer forever — that is its whole behaviour — so it must never be able
    # to lock itself out. The worst case is the COLOUR floor of 60s, since an
    # eink display cannot be set below 180: ten colour displays behind one NAT
    # address spend 50 requests in a five-minute window against a 300 ceiling,
    # and each may send a HEAD before its GET, which doubles it to 100. Still
    # a third of the ceiling.
    display_limiter = RateLimiter(max_fails=300, window_s=300, lockout_s=300)

    def _display_throttle(request: Request) -> None:
        """Spend this fetch's credit. Stays on the event loop deliberately: the
        limiter is an in-memory counter, and the service call it guards is the
        thing that goes to a worker thread (see `_run`, and the guard in
        tests/test_loop_blocking.py that keeps it that way)."""
        _throttle(limiter_key(_client_ip(request)), display_limiter)

    def _etag_response(body: dict, request: Request, headers: dict[str, str]) -> Response:
        """A JSON body, with the ETag that lets a client skip a repaint.

        This is the one piece of HTTP that matters to an eink screen. A full
        refresh flashes the whole panel black and takes the better part of a
        second, and a display polling every five minutes would do that 288 times
        a day to redraw a month that changed twice. So the body is hashed
        MINUS its `generated_at` — the timestamp is the one field guaranteed to
        differ on every request, and hashing it would make the ETag change every
        time while the screen said the same thing — and a matching
        If-None-Match gets a 304 with no body, which the browser page and a
        firmware alike can treat as "nothing to draw".

        `headers` rides on the 200 and the 304 alike, so a caching rule the
        caller states cannot be lost on the cheap answer.
        """
        stable = {k: v for k, v in body.items() if k != "generated_at"}
        etag = '"' + hashlib.sha256(
            json.dumps(stable, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()[:32] + '"'
        headers = {"ETag": etag, **headers}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
        return JSONResponse(body, headers=headers)

    def _frame_response(frame: dict, request: Request, *, seconds: int) -> Response:
        """A display frame with its ETag; see `_etag_response`."""
        return _etag_response(frame, request, {
            # no-store rather than a max-age: this is private data on a URL with
            # no session, so it must not sit in a proxy that a second device
            # could be handed it from. The panel's own polling interval is in
            # the body, which is the schedule that actually governs.
            "Cache-Control": "no-store, private",
            "X-Display-Refresh-Seconds": str(seconds),
        })

    # GET and HEAD, and the HEAD is not decoration. `@app.get` builds a FastAPI
    # `APIRoute`, which registers `methods={"GET"}` and nothing else — Starlette's
    # plain `Route` derives HEAD from GET, `APIRoute` does not — so a HEAD fell
    # through to the SPA mount and answered a bare JSON 404. That is the same
    # trap `/book/{token}` documents, and it costs more here: a HEAD is exactly
    # how a panel with a few hundred kilobytes of RAM asks "has anything
    # changed?" without pulling a 50KB bitmap down to find out. Starlette drops
    # the body itself; only the route has to exist. The image is still RENDERED
    # for a HEAD, because the ETag is a hash of the bytes and an ETag that did
    # not depend on them would be a lie a panel acts on.
    @app.api_route("/api/public/display/{token}.png", methods=["GET", "HEAD"])
    async def public_display_png(
        request: Request, token: str,
        w: int | None = Query(default=None, ge=100, le=4096),
        h: int | None = Query(default=None, ge=100, le=4096),
        rotate: int | None = Query(default=None),
        # A panel that wants ink-on-paper regardless of what the display is
        # configured as — the honest case being a colour-configured display
        # being checked from a phone, and the reverse.
        palette: str | None = Query(default=None),
        face: str | None = Query(default=None),
    ):
        """The same frame, rasterized. For a panel with no browser.

        Geometry comes from the display's stored `panel_width`/`panel_height`
        and may be overridden per request, because the two are different facts:
        the stored pair is what that screen IS, and the query is what this fetch
        wants — a firmware that knows its own resolution should not have to be
        configured twice.
        """
        return await _display_image(request, token, "png", w, h, rotate, palette, face=face)

    @app.api_route("/api/public/display/{token}.bmp", methods=["GET", "HEAD"])
    async def public_display_bmp(
        request: Request, token: str,
        w: int | None = Query(default=None, ge=100, le=4096),
        h: int | None = Query(default=None, ge=100, le=4096),
        rotate: int | None = Query(default=None),
        palette: str | None = Query(default=None),
        face: str | None = Query(default=None),
    ):
        """The same image as a 1-bit BMP.

        BMP earns its place next to PNG for one reason: the eink libraries that
        ship with these panels — Waveshare's, Inkplate's — read a bitmap into a
        framebuffer and have no decompressor. PNG needs zlib and a line filter
        on a device with a few hundred kilobytes of RAM, and a format that is
        already a packed bit array is what those boards can actually take.
        """
        return await _display_image(request, token, "bmp", w, h, rotate, palette, face=face)

    @app.api_route("/api/public/display/{token}.bin", methods=["GET", "HEAD"])
    async def public_display_raw(
        request: Request, token: str,
        w: int | None = Query(default=None, ge=100, le=4096),
        h: int | None = Query(default=None, ge=100, le=4096),
        rotate: int | None = Query(default=None),
        invert: bool = Query(default=False),
        palette: str | None = Query(default=None),
        mode: str | None = Query(default=None),
        tabs: bool = Query(default=False),
        screen: str | None = Query(default=None),
        face: str | None = Query(default=None),
    ):
        """The packed one-bit framebuffer, and nothing else.

        This is the format a microcontroller actually wants, and the reason it
        exists is that the other two are not reachable from one. PNG is saved
        with `optimize=True`, so libpng picks a filter per row and a decoder
        needs all five unfilters plus zlib — measured on a single 400×300
        render, filter types 1, 2 and 3 all appeared. BMP is a 62-byte
        container, stored bottom-up, with rows padded to four bytes. On a
        Pico-class board both are a decoder you have to write before you can
        see a calendar.

        What comes back here is what the panel takes: eight pixels per byte,
        MSB leftmost, rows of `ceil(width / 8)` — MicroPython's
        `framebuf.MONO_HLSB` stride — and bit 1 = white paper, 0 = black ink,
        which is Waveshare's own convention. At 800×480 it is exactly 48,000
        bytes and the client is `sock.readinto(epd.buffer)`.

        `palette` is accepted only to be REFUSED. On the other two routes the
        one-bit guarantee holds while the display is CONFIGURED as eink — flip
        it to colour and the same URL serves 24-bit BGR, which at 800×480 is
        1,152,054 bytes against the 48,000 a board just allocated. A format
        whose byte width depends on a setting somewhere else is a format that
        overruns a buffer, so this one is one-bit by construction. Declaring the
        parameter and answering 422 is what makes that visible: FastAPI ignores
        a query it was never told about, so leaving it out would let
        `?palette=color` look accepted and do nothing.

        `mode` (`calendar`, `habits` or `now`) draws that view instead of the
        display's stored one. It is for the desk unit's key, and a display
        answers it only when Desk key is on for it in Settings → Displays: any
        other display gets a 422 with `X-Display-Error: views-off`, the stored
        mode included, so a URL that reaches one view does not quietly start
        reaching three. The view it draws reads the allowlists it always read.
        `X-Display-Mode` says which view the bytes are.

        `tabs=1` draws the three-tab strip (Today, Now, Calendar) along the
        panel's bottom edge, with the active view's tab filled, and the page
        above it at the reduced height. Same permission as `mode`. At rotation
        90 and 270 the strip would be a column of the buffer, so the page is
        drawn without one and there is no `X-Display-Tab-Strip`; otherwise that
        header gives the strip's half-open rows in the buffer, `440-480` at
        800×480 and rotation 0.

        `screen` (one of `frame.SCREEN_KINDS`) is a static screen instead of a
        view: the shutdown prompt, the notice that the unit is off, or one of the
        update's. It works on every
        display, switchable or not, reads nothing of the owner's, and cannot be
        combined with `mode` or `tabs` (422). `X-Display-Screen` names it, and
        there is no `X-Display-Mode`.

        `face=desk` (on `.png` and `.bmp` too) draws the Rev E desk unit's
        Field notes face (`display/desk.py`) instead: the same view, from the
        same reads, so it needs no setting of its own, at 800×480 and rotation
        0 or 180 only. Any other size or turn is a 422 with
        `X-Display-Error: desk-face`, so a panel can ask again without it. It
        draws its own strip whatever `tabs` says; with `tabs=1` the strip
        header gives its rows, `436-480` at rotation 0. It cannot be combined
        with `palette` or `screen` (422).

        Every view answer here, 200 and 304, the legacy face's included, says
        which day its bytes were drawn for and how long that day has left:
        `X-Display-Day` (YYYY-MM-DD, the owner's day, `_today`) and
        `X-Display-Day-Ends-In` (whole seconds to the owner's next midnight, 0
        once it has passed). A panel needs both because a view can be the same
        bytes either side of midnight (Now draws no date), and its 304 is then
        the only answer it gets. A screen carries neither.
        """
        if palette is not None:
            raise HTTPException(422, "raw is 1-bit only — palette does not apply")
        return await _display_image(request, token, "raw", w, h, rotate, None,
                                    invert=invert, mode=mode, tabs=tabs,
                                    screen=screen, face=face)

    async def _panel_size(
        request: Request, token: str, w: int | None, h: int | None,
    ) -> tuple[int, int]:
        stored = await _run(_svc(request).list_displays_one, token)
        width = w or (stored or {}).get("panel_width")
        height = h or (stored or {}).get("panel_height")
        if not width or not height:
            # 422 rather than a guessed default. There is no honest default
            # panel size, and inventing one would hand a device a picture that
            # is the wrong shape for its screen with nothing saying why.
            raise HTTPException(
                422,
                "this display has no panel size — set one in Settings, or pass "
                "?w=&h= with the panel's pixels")
        if width * height > render.MAX_PIXELS:
            # Each dimension being bounded is not the area being bounded:
            # 4096×4096 is 16.7 million pixels, and `.bmp` on a colour display
            # is three bytes each — one ~200-byte request came back with
            # 50,331,702 bytes, on a route that by design has no session.
            raise HTTPException(
                422,
                f"{width}×{height} is more than the {render.MAX_PIXELS:,} pixels "
                "a display render may cover")
        return width, height

    async def _display_image(
        request: Request, token: str, fmt: str,
        w: int | None, h: int | None, rotate: int | None, palette: str | None,
        *, invert: bool = False, mode: str | None = None, tabs: bool = False,
        screen: str | None = None, face: str | None = None,
    ) -> Response:
        if rotate is not None and rotate not in (0, 90, 180, 270):
            raise HTTPException(422, "rotate must be 0, 90, 180 or 270")
        if palette is not None and palette not in ("color", "eink"):
            raise HTTPException(422, "palette must be color or eink")
        # The three below look at the query alone, so they come before the
        # throttle: a malformed request costs no credit, and none of them says
        # anything about whether the token is real.
        if mode is not None and mode not in SmylteService._DISPLAY_MODES:
            raise HTTPException(422, "mode must be calendar, habits or now")
        if screen is not None and screen not in frame_mod.SCREEN_KINDS:
            raise HTTPException(
                422, "screen must be one of " + ", ".join(frame_mod.SCREEN_KINDS))
        if screen is not None and (mode is not None or tabs):
            raise HTTPException(422, "screen cannot be combined with mode or tabs")
        if screen is not None and face is not None:
            raise HTTPException(422, "screen cannot be combined with face")
        _desk_query(face, palette=palette, w=w, h=h, rotate=rotate)
        _display_throttle(request)
        extra: dict[str, str] = {}
        if screen is not None:
            info = await _run(_svc(request).display_screen_info, token)
            if info is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown display")
            width, height = await _panel_size(request, token, w, h)
            turn = rotate if rotate is not None else info["display"]["rotation"]
            body, media = await asyncio.to_thread(
                render.render_screen,
                frame_mod.screen_lines(screen, info["language"]),
                width=width, height=height, rotation=turn, invert=invert)
            seconds = max(info["display"]["refresh_seconds"],
                          SmylteService._REFRESH_MIN_EINK_S)
            extra["X-Display-Screen"] = screen
        else:
            try:
                frame = await _run(_svc(request).display_frame, token, mode, tabs,
                                   **({"desk": True} if face else {}))
            except DisplayViewsOff:
                raise HTTPException(
                    422,
                    "this display does not switch views — turn on Desk key in "
                    "Settings → Displays",
                    headers={"X-Display-Error": "views-off"}) from None
            if frame is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown display")
            width, height = await _panel_size(request, token, w, h)
            if palette:
                frame = {**frame, "display": {**frame["display"], "palette": palette}}
            turn = rotate if rotate is not None else frame["display"].get("rotation", 0)
            strip_labels = None
            drawing = None
            if face is not None:
                # The stored size and rotation, now that they are known.
                _desk_geometry(width, height, turn)
                if tabs:
                    y0, y1 = desk_face.strip_rows(turn)
                    extra["X-Display-Tab-Strip"] = f"{y0}-{y1}"
                drawing = await _run(_svc(request).desk_drawing, frame)
            elif tabs and turn in (0, 180):
                # At 90 and 270 the strip would be a column of the buffer, so
                # there is none, and no header to say there is.
                strip_labels = frame_mod.tab_labels(frame["language"])
                y0, y1 = render.tab_strip_rows(height, turn)
                extra["X-Display-Tab-Strip"] = f"{y0}-{y1}"
            if fmt == "raw":
                extra["X-Display-Mode"] = frame["display"]["mode"]
            # Rendering is CPU-bound Pillow work — off the event loop, like every
            # other blocking call in this module.
            body, media = await asyncio.to_thread(
                render.render_frame, frame, width=width, height=height,
                rotation=turn, fmt=fmt, invert=invert, tabs=strip_labels,
                face=face, drawing=drawing)
            # `raw` is a one-bit framebuffer, which is to say an e-ink panel is
            # asking — whatever the display happens to be CONFIGURED as. The stored
            # interval is floored by the palette, so a display left on the default
            # `color` was advising 60 seconds to glass Waveshare rate at 180 and
            # document as damaged beyond repair below it. The firmware carries its
            # own floor precisely because this header is advisory, but a server that
            # advises a number it knows to be unsafe is not much of a defence.
            seconds = frame["display"]["refresh_seconds"]
            if fmt == "raw":
                seconds = max(seconds, SmylteService._REFRESH_MIN_EINK_S)
                # The day these bytes were drawn for, and how long it has left,
                # so a panel can repaint in full at midnight even when the bytes
                # did not change (a 304). Taken after the render, from the
                # frame's own day: past midnight already, it says 0.
                extra["X-Display-Day"] = frame["day"]
                extra["X-Display-Day-Ends-In"] = str(
                    await _run(_svc(request).display_day_ends_in, frame["day"]))
        etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
        headers = {
            "ETag": etag,
            "Cache-Control": "no-store, private",
            "X-Display-Refresh-Seconds": str(seconds),
        }
        if fmt == "raw":
            # What the bytes ARE, so a device can refuse them rather than paint
            # a mis-shaped buffer onto its glass and read the result off the
            # wall. Separate width and height rather than one "800x480": a
            # microcontroller comparing two integers should not first have to
            # split a string.
            headers["X-Display-Width"] = str(width)
            headers["X-Display-Height"] = str(height)
            headers["X-Display-Format"] = (
                render.RAW_FORMAT_INVERTED if invert else render.RAW_FORMAT)
            # RAW ONLY, and that is not tidiness. `ceil(width / 8)` is the packed
            # framebuffer's stride; a BMP's rows are padded to a FOUR-byte
            # boundary instead, so the same header on the .bmp route would be
            # wrong for every width where the two disagree — 296 pixels is 37
            # bytes packed and 40 in a BMP — and a client that trusted it would
            # skew by three bytes more on every row down the panel.
            #
            # It earns its place here because that padding is invisible from the
            # outside: 250 pixels is 32 bytes and not 31.25, and a client that
            # divided rather than asking gets a picture that shears.
            headers["X-Display-Stride"] = str((width + 7) // 8)
        # The desk key's headers: which view or screen these bytes are, and where
        # the strip is. On the 304 as well as the 200, so a client that skips the
        # repaint still learns what it skipped.
        headers.update(extra)
        if request.headers.get("if-none-match") == etag:
            # The one that matters: a panel that got a 304 does not repaint, and
            # an eink panel that does not repaint is a panel that is not
            # flashing at the room every five minutes.
            return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
        return Response(body, media_type=media, headers=headers)

    # LAST of the three, and it has to be. Starlette matches routes in the order
    # they were registered, and `{token}` is `[^/]+` — so registered first it
    # answers `/api/public/display/<tok>.png` with the token `<tok>.png`, which
    # is not a display, and every image request became a 404. The suffix routes
    # are more specific and therefore go above.
    @app.api_route("/api/public/display/{token}", methods=["GET", "HEAD"])
    async def public_display_frame(request: Request, token: str):
        """What this display shows, as data.

        The DIY path, and the reason it exists: a panel that is a microcontroller
        rather than a browser can render this itself, in whatever way suits the
        hardware in front of it, without this app pretending to know what its
        screen looks like. The image routes above are for the ones that would
        rather be handed pixels.
        """
        _display_throttle(request)
        frame = await _run(_svc(request).display_frame, token)
        if frame is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown display")
        return _frame_response(frame, request, seconds=frame["display"]["refresh_seconds"])

    # -- shares: what one person was given, as data --
    #
    # Token-gated like the displays, and read by a person rather than a screen,
    # so everything about the answer is shaped for someone who is not the owner:
    # one 404 for every refusal, with the same body and headers, so a revoked
    # link teaches its holder nothing; never a 401 or 403; and a 500 that says
    # nothing, because an internal error message is internals.
    #
    # Every public share response (200, 304, 404, 429, 500, and the page shell)
    # carries these.
    _SHARE_HEADERS = {
        # No proxy or bfcache copy of someone's day.
        "Cache-Control": "no-store, private, max-age=0",
        "X-Robots-Tag": "noindex, nofollow, noarchive",
        "Referrer-Policy": "no-referrer",          # the token is in the path
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",                 # holds even with SMYLTE_CSP=off
    }
    # 15s polls = 20 per 5 min per tab, plus a phase-end fetch: about 14 tabs
    # behind one address.
    share_limiter = RateLimiter(max_fails=300, window_s=300, lockout_s=300)
    # 404s only: guessing is pointless and an address that keeps missing is
    # refused for an hour. A real viewer stops polling on its first 404
    # (SharePage), so this costs it nothing.
    share_miss_limiter = RateLimiter(max_fails=30, window_s=3600, lockout_s=3600)

    # GET only: a HEAD would build the whole payload to send none of it. Its one
    # sibling is `/drawing` below, a path segment rather than a suffix. A future
    # `{token}.ext` route has to be registered ABOVE this one, for the reason
    # `public_display_frame` is last of its three.
    @app.get("/api/public/share/{token}")
    async def public_share_view(request: Request, token: str):
        key = limiter_key(_client_ip(request))
        _gate(key, share_miss_limiter, _SHARE_HEADERS)
        _throttle(key, share_limiter, _SHARE_HEADERS)
        try:
            view = await _run(_svc(request).share_view, token)
        except Exception:  # noqa: BLE001
            # Everything, not only what the app's handlers would turn into a
            # clean answer: the KeyError one echoes its argument, which can be
            # an href, and nothing internal may reach a stranger.
            log.exception("share view failed")
            raise HTTPException(500, "share unavailable", headers=_SHARE_HEADERS) from None
        if view is None:
            share_miss_limiter.record_failure(key)
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown share", headers=_SHARE_HEADERS)
        return _etag_response(view, request, _SHARE_HEADERS)

    # The GET route's refusal, byte for byte, for every other method. Without
    # it a HEAD, POST or OPTIONS on a share address would fall through to the
    # SPA mount or the app's own 405, and so answer without the privacy headers
    # and differently for a real token than for an unknown one. It touches
    # neither the service nor a limiter: the answer cannot depend on the token.
    @app.api_route(
        "/api/public/share/{token}",
        methods=["HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        include_in_schema=False,
    )
    async def public_share_other(token: str):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown share", headers=_SHARE_HEADERS)

    # The owner's drawing of the day, which the page shows beside the date, for
    # a share that shows their Today. Every rule of the data route holds: the
    # gate (in the service), the one 404 and its headers, both limiters, and a
    # 500 that says nothing. `theme` is the only parameter; the day is the
    # server's and no state is taken. It is a sibling route rather than a key in
    # the polled payload: the drawing is 35-65 KB, the page polls every 15 to 30
    # seconds and hashes the whole body for its ETag each time, and only the
    # viewer knows which theme it wants.
    @app.get("/api/public/share/{token}/drawing")
    async def public_share_drawing(request: Request, token: str, theme: str = "light"):
        key = limiter_key(_client_ip(request))
        _gate(key, share_miss_limiter, _SHARE_HEADERS)
        _throttle(key, share_limiter, _SHARE_HEADERS)
        try:
            payload = await _run(_svc(request).share_drawing, token, theme)
            # Built here, so a payload that cannot be serialised answers
            # through the 500 below with its headers, not Starlette's own.
            answer = None if payload is None else JSONResponse(payload, headers=_SHARE_HEADERS)
        except Exception:  # noqa: BLE001
            # As the data route: nothing internal may reach a stranger.
            log.exception("share drawing failed")
            raise HTTPException(500, "share unavailable", headers=_SHARE_HEADERS) from None
        if answer is None:
            share_miss_limiter.record_failure(key)
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown share", headers=_SHARE_HEADERS)
        return answer

    # The drawing route's refusal for every other method, for the reason the
    # data route has `public_share_other`.
    @app.api_route(
        "/api/public/share/{token}/drawing",
        methods=["HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        include_in_schema=False,
    )
    async def public_share_drawing_other(token: str):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown share", headers=_SHARE_HEADERS)

    # -- internal change hook (localhost only, shared secret; NOT behind Access) --
    @app.post("/internal/changed", status_code=202)
    async def internal_changed(
        request: Request,
        secret: str | None = Header(default=None, alias="X-Smylte-Hook-Secret"),
        # The pre-rename spelling, still accepted. The hook script and this app
        # are installed by different steps of the migration, and this hook is
        # fire-and-forget by design — Radicale never sees the 403 and nothing
        # retries. A mismatch here does not fail loudly, it just means live sync
        # quietly stops and the app falls back to its 30s poll, which looks like
        # "sync feels sluggish" rather than like a broken deploy. Accepting both
        # spellings makes the order of the migration steps stop mattering.
        legacy_secret: str | None = Header(default=None, alias="X-Tasks-Hook-Secret"),
    ):
        # Must return instantly — the Radicale hook fires this while the storage
        # is locked (spec §4). Just wake the sync loop. Constant-time compare so
        # the secret can't be recovered by timing the response; on bytes, since
        # compare_digest raises on non-ASCII str (a stray header byte would 500).
        offered = secret if secret is not None else legacy_secret
        if not (offered and hmac.compare_digest(offered.encode(), hook_secret.encode())):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "bad hook secret")
        request.app.state.sync_trigger.set()
        return {"queued": True}

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    # -- RFC 6764 CalDAV/CardDAV discovery (no auth: it precedes it) ----------
    # Raw CalDAV is published under a path (`/dav`), and a large share of DAV
    # clients cannot be pointed at one. Apple's is the sharp case: macOS and iOS
    # ask for a *Server Address*, accept a host (optionally :port) and nothing
    # else, so `radicale.example.com/dav` is simply untypeable. What they do
    # instead is probe the host root — `/.well-known/caldav` first, then bare
    # DAV verbs on `/` — and follow the redirect they expect to find there.
    # Without these routes both probes land on the SPA mount (405/404) and
    # account setup dead-ends with "cannot verify account settings".
    #
    # In production Caddy answers these before the app ever sees them (see
    # deploy/Caddyfile.snippet); these routes keep discovery working behind any
    # other proxy, and are what the tests exercise. They disclose only the DAV
    # base path, which is public deployment information — the collections behind
    # it still need Radicale credentials.
    dav_base = normalize_dav_url(settings.dav_public_url)
    # 301 per RFC 6764 §6, the code every DAV client in the wild understands;
    # `redirect_slashes` can't help here because the SPA mount at "/" swallows
    # unmatched paths, so the trailing-slash spellings are registered too.
    discovery_methods = ["GET", "HEAD", "OPTIONS", "PROPFIND", "REPORT"]

    async def dav_discovery():
        return RedirectResponse(dav_base, status_code=301)

    for _wk in ("/.well-known/caldav", "/.well-known/caldav/",
                "/.well-known/carddav", "/.well-known/carddav/"):
        app.add_api_route(
            _wk, dav_discovery, methods=discovery_methods, include_in_schema=False
        )

    # Clients that skip well-known and PROPFIND the root for DAV:current-user-
    # principal. Matching on METHOD is what keeps this off the web app: on a DAV
    # verb this route wins because it is registered ahead of the SPA mount, and
    # on GET/HEAD it is only a partial (path-but-not-method) match, which
    # Starlette discards in favour of the mount's full one.
    app.add_api_route(
        "/",
        dav_discovery,
        methods=["OPTIONS", "PROPFIND", "PROPPATCH", "REPORT"],
        include_in_schema=False,
    )

    # -- public booking deep link: serve the SPA shell (StaticFiles only maps
    #    real paths, so /book/<token> needs an explicit route) --
    #
    # HEAD is registered explicitly, and has to be. `@app.get` builds a FastAPI
    # `APIRoute`, which registers `methods={"GET"}` and nothing else — Starlette's
    # plain `Route` derives HEAD from GET, `APIRoute` does not. So HEAD fell
    # through to the SPA mount, which looked for a file called `book/<token>`,
    # did not find one, and answered a bare JSON 404. HEAD is what link
    # checkers, mail-security scanners and chat unfurlers send FIRST, and
    # several treat a 404 as a dead link — so a live booking link got flagged or
    # stripped before any human clicked it, and the owner never heard about it.
    # Starlette drops the body for a HEAD itself; only the route has to exist.
    def _index_response(headers: dict[str, str] | None = None) -> FileResponse:
        """The built SPA shell, for every route that is a page rather than data."""
        index = os.path.join(settings.static_dir, "index.html")
        if not os.path.isfile(index):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, "frontend not built", headers=headers)
        return FileResponse(index, headers=headers)

    @app.api_route("/book/{token}", methods=["GET", "HEAD"], include_in_schema=False)
    async def booking_spa(token: str):
        return _index_response()

    # Both spellings, for the same reason the well-known routes above register
    # theirs: the SPA mount at "/" returns a FULL match for every path, so
    # Starlette hands `/book/<token>/` to the mount inside its route loop and
    # `redirect_slashes` — which only runs when the loop found nothing — never
    # executes. The mount looks for a file called `book/<token>`, does not find
    # one, and raises a bare JSON 404 that reads exactly like a dead link. The
    # SPA's own router accepts the slash (frontend/src/main.tsx), and a path
    # that looks like a folder invites one, typed by hand or added by a mail
    # client.
    app.add_api_route(
        "/book/{token}/", booking_spa, methods=["GET", "HEAD"],
        include_in_schema=False,
    )

    # -- display deep link: the same SPA shell, for the same reason --
    #
    # `/display/<token>` is a real page rather than a redirect to the app,
    # because the device that opens it has no session and never will: the app
    # shell would show it a login screen. main.tsx branches on this path before
    # it mounts, exactly as it does for a booking link, so a panel loads the
    # display page and never the authed app.
    @app.api_route("/display/{token}", methods=["GET", "HEAD"], include_in_schema=False)
    async def display_spa(token: str):
        return _index_response()

    # Both spellings, for the reason the booking route registers both: the SPA
    # mount at "/" full-matches every path, so `redirect_slashes` never runs and
    # a trailing slash would be a bare JSON 404 on a URL someone typed by hand
    # into a kiosk config.
    app.add_api_route(
        "/display/{token}/", display_spa, methods=["GET", "HEAD"],
        include_in_schema=False,
    )

    # -- share deep link: the SPA shell once more, with the share's headers --
    #
    # No token lookup here: the page asks the JSON route, so an unknown link and
    # a revoked one are the same shell and differ nowhere a stranger can see.
    # Both spellings, like the routes above.
    @app.api_route("/share/{token}", methods=["GET", "HEAD"], include_in_schema=False)
    async def share_spa(token: str):
        return _index_response(_SHARE_HEADERS)

    app.add_api_route(
        "/share/{token}/", share_spa, methods=["GET", "HEAD"],
        include_in_schema=False,
    )

    # -- the focus surface: the SPA shell again, for the same mechanical reason --
    #
    # `/focus` is the one full-page route that HAS a session: it is the app,
    # entered with no tab strip, so a second window (the desktop client's
    # floating one) can load it directly. main.tsx does not branch on it — App
    # reads the path and renders the surface inside the authed shell — but the
    # mount below still only maps real files, so without this the URL is a
    # bare JSON 404 on a cold load. Both spellings, like the two above.
    @app.api_route("/focus", methods=["GET", "HEAD"], include_in_schema=False)
    async def focus_spa():
        return _index_response()

    app.add_api_route(
        "/focus/", focus_spa, methods=["GET", "HEAD"], include_in_schema=False,
    )

    # -- remote MCP server + its OAuth authorization server (opt-in) --
    # Registered here, before the static mount, because that mount matches every
    # path and method — anything after it is unreachable. Off unless asked for:
    # this adds publicly reachable OAuth endpoints, and a deploy should never
    # grow an auth surface on its own.
    if settings.mcp_enabled:
        if not settings.public_url:
            raise RuntimeError(
                "SMYLTE_MCP_ENABLED is set but SMYLTE_PUBLIC_URL is not. The OAuth "
                "metadata has to state this deployment's absolute URL (e.g. "
                "https://tasks.example.com) and it cannot be read off the Host "
                "header, which the caller controls — refusing to start."
            )
        if authenticator is None:
            raise RuntimeError(
                "SMYLTE_MCP_ENABLED is set but SMYLTE_AUTH_ENABLED is false. The "
                "connector's consent screen is the app password — with no "
                "password there is nothing to prove you are the owner, and "
                "anyone reaching the server could mint a token. Refusing to start."
            )
        if not settings.session_secret:
            raise RuntimeError(
                "SMYLTE_MCP_ENABLED is set but SMYLTE_SESSION_SECRET is not. "
                "Consent requests are signed with a key derived from it; an "
                "ephemeral one would invalidate every in-flight connection on "
                "restart. Refusing to start."
            )
        from .mcp.routes import register as _register_mcp
        # `login_hashes` is shared, not duplicated: the consent POST runs the
        # same memory-hard scrypt as /api/login, and what the bound protects is
        # this process's memory rather than either endpoint's throughput.
        _register_mcp(app, settings=settings, authenticator=authenticator,
                      client_ip=_client_ip, run=_run, login_hashes=login_hashes,
                      hash_budget=hash_budget, credential_version=credential_version)
        log.info("mcp: remote connector enabled at %s/mcp", settings.public_url)

    # -- static SPA (built frontend), mounted last so /api wins --
    if os.path.isdir(settings.static_dir):
        app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="spa")
    else:
        @app.get("/")
        async def _no_ui():
            return JSONResponse(
                {"detail": f"frontend not built; expected {settings.static_dir}. API is at /api."}
            )

    return app


app = None  # created by uvicorn factory below


def make() -> FastAPI:
    return create_app()
