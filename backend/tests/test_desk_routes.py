"""The desk face on the display routes, and the day headers on `.bin`."""
from __future__ import annotations

import io
import time
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from PIL import Image
from test_day_plan import DAY, LIST_A, NEXT, _seed_task
from test_displays import _bin, _switchable, api, svc  # noqa: F401  (fixtures)

from smylted import service as service_mod
from smylted.display import desk
from smylted.display import frame as F
from smylted.display import marks
from smylted.display import render as R
from smylted.drawing import DayState, desk_drawing, paper
from smylted.service import SmylteService

DESK = "&face=desk"


def _display(api, **over):
    return api.post("/api/displays", json={
        "name": "Desk", "palette": "eink", "panel_width": 800, "panel_height": 480,
        **over}).json()["token"]


def _expected(svc, frame, *, fmt="raw", rotation=0, invert=False):
    drawing = None
    if frame["display"]["mode"] == "habits":
        sketch = desk_drawing(date.fromisoformat(frame["day"]), svc.drawing_salt(),
                              DayState(**desk.day_state(frame)))
        drawing = paper.one_bit(paper.paper_image(sketch, desk.DRAWING_SIZE[0], levels=2))
    return R.render_frame(frame, width=800, height=480, rotation=rotation, fmt=fmt,
                          invert=invert, face="desk", drawing=drawing)[0]


# ── face=desk on .bin, .png and .bmp ─────────────────────────────────────────

@pytest.mark.parametrize("m", ["habits", "now", "calendar"])
def test_face_desk_is_the_desk_render_of_the_stored_view(api, m):
    svc = api.app.state.service
    token = _display(api, mode=m)
    r = _bin(api, token, DESK)
    assert r.status_code == 200 and len(r.content) == 48_000
    assert r.headers["x-display-format"] == "mono-hlsb"
    assert r.headers["x-display-mode"] == m
    assert r.content == _expected(svc, svc.display_frame(token, desk=True))
    assert r.content != _bin(api, token).content
    png = api.get(f"/api/public/display/{token}.png?face=desk")
    img = Image.open(io.BytesIO(png.content))
    assert png.status_code == 200 and img.size == (800, 480) and img.mode == "1"
    assert png.content == _expected(svc, svc.display_frame(token, desk=True), fmt="png")
    bmp = api.get(f"/api/public/display/{token}.bmp?face=desk")
    assert bmp.status_code == 200 and bmp.headers["content-type"] == "image/bmp"


def test_a_desk_today_carries_the_days_drawing_from_the_desk_seed(api, monkeypatch):
    svc = api.app.state.service
    token = _display(api, mode="habits")
    seen = []
    real = service_mod.drawing_mod.desk_drawing

    def spy(day, salt, state, **kw):
        seen.append((day, salt, state))
        return real(day, salt, state, **kw)

    monkeypatch.setattr(service_mod.drawing_mod, "desk_drawing", spy)
    body = _bin(api, token, DESK).content
    frame = svc.display_frame(token, desk=True)
    assert seen == [(date.fromisoformat(DAY), svc.drawing_salt(),
                     DayState(**desk.day_state(frame)))]
    assert seen[0][2].hour == desk.DRAWING_HOUR
    bare = R.render_frame(frame, width=800, height=480, fmt="raw", face="desk")[0]
    assert body != bare
    # Only Today draws one.
    for m in ("now", "calendar"):
        seen.clear()
        _bin(api, _display(api, mode=m), DESK)
        assert seen == []


def test_face_desk_reads_no_more_than_the_stored_view(api):
    # No Desk key needed for the stored view; mode and tabs still need it.
    svc = api.app.state.service
    token = _display(api, mode="now")
    r = _bin(api, token, DESK)
    assert r.status_code == 200
    assert r.content == _expected(svc, svc.display_frame(token, desk=True))
    for q in ("&mode=now", "&tabs=1"):
        r = _bin(api, token, DESK + q)
        assert r.status_code == 422 and r.headers["x-display-error"] == "views-off"


@pytest.mark.parametrize("rotation,rows", [(0, "436-480"), (180, "0-44")])
def test_desk_tabs_report_the_desk_strip(api, rotation, rows):
    token = _switchable(api, rotation=rotation)
    r = _bin(api, token, DESK + "&mode=habits&tabs=1")
    assert r.status_code == 200 and r.headers["x-display-tab-strip"] == rows
    plain = _bin(api, token, DESK + "&mode=habits")
    assert "x-display-tab-strip" not in plain.headers
    # The desk face always draws its strip; tabs only says where it is.
    assert plain.content == r.content
    svc = api.app.state.service
    assert r.content == _expected(svc, svc.display_frame(token, mode="habits", desk=True),
                                  rotation=rotation)


def test_desk_invert_flips_every_bit(api):
    svc = api.app.state.service
    token = _display(api, mode="now")
    plain = _bin(api, token, DESK).content
    assert plain == _expected(svc, svc.display_frame(token, desk=True))
    flipped = _bin(api, token, DESK + "&invert=1")
    assert flipped.content == bytes(b ^ 0xFF for b in plain)
    assert flipped.headers["x-display-format"] == "mono-hlsb-inverted"


# ── the refusals ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("suffix", [".bin", ".png", ".bmp"])
def test_the_desk_face_refuses_a_panel_it_is_not_drawn_for(api, suffix):
    small = _display(api, panel_width=640, panel_height=384)
    url = f"/api/public/display/{small}{suffix}?face=desk"
    r = api.get(url)
    assert r.status_code == 422 and r.json()["detail"] == "the desk face is drawn for 800×480"
    assert r.headers["x-display-error"] == "desk-face"
    assert api.get(url + "&w=800&h=480").status_code == 200
    upright = _display(api)
    for q in ("&w=640", "&h=384"):
        r = api.get(f"/api/public/display/{upright}{suffix}?face=desk{q}")
        assert r.status_code == 422 and r.headers["x-display-error"] == "desk-face"
    turned = _display(api, rotation=90)
    r = api.get(f"/api/public/display/{turned}{suffix}?face=desk")
    assert r.status_code == 422
    assert r.json()["detail"] == "the desk face is drawn only at rotation 0 and 180"
    assert r.headers["x-display-error"] == "desk-face"
    assert api.get(f"/api/public/display/{turned}{suffix}?face=desk&rotate=180").status_code == 200
    r = api.get(f"/api/public/display/{upright}{suffix}?face=desk&rotate=270")
    assert r.status_code == 422 and r.headers["x-display-error"] == "desk-face"


@pytest.mark.parametrize("suffix", [".bin", ".png", ".bmp"])
def test_face_must_be_desk(api, suffix):
    token = _display(api)
    for bad in ("wall", "", "Desk"):
        r = api.get(f"/api/public/display/{token}{suffix}?face={bad}")
        assert r.status_code == 422 and r.json()["detail"] == "face must be desk", bad
        assert "x-display-error" not in r.headers


def test_the_desk_face_refuses_a_palette_and_a_screen(api):
    token = _display(api)
    for suffix in (".png", ".bmp"):
        r = api.get(f"/api/public/display/{token}{suffix}?face=desk&palette=eink")
        assert r.status_code == 422
        assert r.json()["detail"] == "the desk face is 1-bit only — palette does not apply"
    r = _bin(api, token, DESK + "&palette=eink")
    assert r.status_code == 422 and "1-bit" in r.text
    r = _bin(api, token, DESK + "&screen=off")
    assert r.status_code == 422 and r.json()["detail"] == "screen cannot be combined with face"


def test_a_bad_desk_query_is_refused_before_it_spends_throttle_credit(api):
    token = _switchable(api)
    api.cookies.clear()
    for query in ("&face=wall", "&face=desk&rotate=90", "&face=desk&screen=off",
                  "&face=desk&w=640"):
        for _ in range(100):
            assert api.get(f"/api/public/display/{token}.bin?h=480{query}").status_code == 422
    assert _bin(api, token, DESK).status_code == 200


@pytest.mark.parametrize("path, geometry", [
    ("nope.bin?face=desk&w=640", True), ("nope.bin?face=desk&h=384", True),
    ("nope.bin?face=desk&rotate=90", True), ("nope.bin?face=desk&rotate=270", True),
    ("nope.bin?face=desk&screen=off", False), ("nope.png?face=desk&palette=eink", False),
    ("nope.bmp?face=desk&w=640", True), ("nope.bin?face=wall", False)])
def test_a_bad_desk_query_is_refused_before_the_token_is_looked_up(api, path, geometry):
    # A check that has moved after the token lookup answers 404 here.
    r = api.get(f"/api/public/display/{path}")
    assert r.status_code == 422, path
    if geometry:
        assert r.headers["x-display-error"] == "desk-face", path


# ── the day headers ──────────────────────────────────────────────────────────

def _at(monkeypatch, stamp: str):
    moment = datetime.fromisoformat(stamp)
    monkeypatch.setattr(service_mod, "_display_now", lambda: moment)
    monkeypatch.setattr(service_mod, "_stamp", lambda: service_mod._stamp_at(moment))


def test_every_bin_view_says_its_day_and_how_long_it_has(api, monkeypatch):
    api.put("/api/settings", json={"home_timezone": "Europe/Berlin"})
    # DAY is 2026-08-21; Berlin's midnight is 22:00 UTC (summer time).
    _at(monkeypatch, "2026-08-21T20:30:00+00:00")
    switch = _switchable(api, mode="now")
    plain = _display(api, mode="calendar")
    for token, q in ((plain, ""), (plain, DESK), (switch, "&mode=habits&tabs=1"),
                     (switch, DESK + "&mode=now&tabs=1")):
        r = _bin(api, token, q)
        assert r.status_code == 200
        assert r.headers.get_list("x-display-day") == [DAY], q
        assert r.headers.get_list("x-display-day-ends-in") == ["5400"], q
        again = api.get(r.request.url, headers={"If-None-Match": r.headers["etag"]})
        assert again.status_code == 304
        assert again.headers["x-display-day"] == DAY
        assert again.headers["x-display-day-ends-in"] == "5400"
    for kind in F.SCREEN_KINDS:
        r = _bin(api, switch, f"&screen={kind}")
        assert "x-display-day" not in r.headers and "x-display-day-ends-in" not in r.headers
    for suffix in ("", ".png", ".bmp"):
        r = api.get(f"/api/public/display/{plain}{suffix}?w=800&h=480")
        assert "x-display-day" not in r.headers, suffix


def test_the_desk_bytes_move_with_the_day_not_the_clock(api, monkeypatch):
    api.put("/api/settings", json={"home_timezone": "Europe/Berlin"})
    token = _display(api, mode="habits")
    _at(monkeypatch, "2026-08-21T07:00:00+00:00")
    morning = _bin(api, token, DESK)
    _at(monkeypatch, "2026-08-21T19:59:59+00:00")
    evening = _bin(api, token, DESK)
    assert morning.headers["etag"] == evening.headers["etag"]
    assert morning.headers["x-display-day-ends-in"] == "54000"
    assert evening.headers["x-display-day-ends-in"] == "7201"
    # Past midnight with the frame still on the old day: 0, never a negative.
    _at(monkeypatch, "2026-08-21T22:00:01+00:00")
    assert _bin(api, token, DESK).headers["x-display-day-ends-in"] == "0"
    monkeypatch.setattr(SmylteService, "_today", lambda self: NEXT)
    assert _bin(api, token, DESK).headers["etag"] != morning.headers["etag"]


def test_a_304_across_midnight_still_says_the_new_day(api, monkeypatch):
    # Now draws no date, so an unchanged day queue is the same bytes either side
    # of midnight: the header is all that tells the panel the day turned.
    token = _display(api, mode="now")
    first = _bin(api, token, DESK)
    monkeypatch.setattr(SmylteService, "_today", lambda self: NEXT)
    again = api.get(first.request.url, headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and again.headers["x-display-day"] == NEXT


@pytest.mark.parametrize("zone,day,length", [
    ("Europe/Berlin", "2026-03-29", 23 * 3600),
    ("Europe/Berlin", "2026-10-25", 25 * 3600),
    ("Europe/Berlin", "2026-11-28", 24 * 3600),
    ("America/Santiago", "2026-09-05", 24 * 3600),   # the 6th starts at 01:00
    ("America/Santiago", "2026-04-04", 25 * 3600),
    ("Asia/Kolkata", "2026-11-28", 24 * 3600),
    ("UTC", "2026-11-28", 24 * 3600),
])
def test_day_ends_in_counts_real_seconds_across_summer_time(zone, day, length):
    tz = ZoneInfo(zone)
    start = datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=tz)
    assert F.day_ends_in(day, tz, start.astimezone(timezone.utc)) == length
    end = datetime.fromtimestamp(start.timestamp() + length, timezone.utc)
    assert end.astimezone(tz).date() > date.fromisoformat(day)
    assert F.day_ends_in(day, tz, datetime.fromtimestamp(end.timestamp() - 0.4, timezone.utc)) == 1
    assert F.day_ends_in(day, tz, end) == 0
    assert F.day_ends_in(day, tz, datetime.fromtimestamp(end.timestamp() + 5, timezone.utc)) == 0


def test_day_ends_in_without_a_zone_takes_the_process_zone(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        start = datetime(2026, 10, 25, tzinfo=ZoneInfo("Europe/Berlin"))
        got = F.day_ends_in("2026-10-25", None, start)
    finally:
        monkeypatch.undo()
        time.tzset()
    assert got == 25 * 3600


# ── the preview routes ───────────────────────────────────────────────────────

def test_the_preview_draws_the_desk_face(api):
    r = api.get("/api/displays/preview.png?face=desk&mode=habits")
    img = Image.open(io.BytesIO(r.content))
    assert r.status_code == 200 and img.size == (800, 480) and img.mode == "1"
    assert r.content != api.get("/api/displays/preview.png?mode=habits&palette=eink").content
    svc = api.app.state.service
    frame = svc.preview_display_frame({"name": "Preview", "mode": "habits", "palette": "eink"},
                                      desk=True)
    assert r.content == _expected(svc, frame, fmt="png")
    turned = api.get("/api/displays/preview.png?face=desk&mode=now&rotate=180")
    assert turned.status_code == 200
    for q, detail in (("&w=640&h=384", "the desk face is drawn for 800×480"),
                      ("&rotate=90", "the desk face is drawn only at rotation 0 and 180"),
                      ("&palette=eink", "the desk face is 1-bit only — palette does not apply")):
        r = api.get("/api/displays/preview.png?face=desk" + q)
        assert r.status_code == 422 and r.json()["detail"] == detail, q
    assert api.get("/api/displays/preview.png?face=wall").status_code == 422
    # Without a face it is the preview it was, palette default included.
    assert api.get("/api/displays/preview.png").content == \
        api.get("/api/displays/preview.png?palette=color").content


def test_the_json_preview_carries_the_desk_keys_only_with_the_face(api):
    plain = api.get("/api/displays/preview?mode=habits").json()
    deskf = api.get("/api/displays/preview?mode=habits&face=desk").json()
    for key in ("next", "weekday", "date"):
        assert key not in plain["habits"] and key in deskf["habits"]
    assert api.get("/api/displays/preview?face=wall").status_code == 422


# ── the uid, internally ──────────────────────────────────────────────────────

def test_a_desk_frame_seeds_task_marks_from_the_apps_task_key(svc):
    _seed_task(svc._conn, LIST_A, "t1", "Invoice", due=DAY)
    svc.open_day(DAY, create=True)
    token = svc.create_display({"name": "Desk", "mode": "habits"})["token"]
    row = svc.display_frame(token, desk=True)["habits"]["tasks"][0]
    assert row["mark_seed"] == marks.seed_of("work\u0000t1")
    plain = svc.display_frame(token)
    import json as _json
    body = _json.dumps(plain)
    assert "mark_seed" not in body and '"uid"' not in body and '"list"' not in body
    assert "uid" not in row and "list" not in row


# ── decision 3: the hide-done settings, end to end ───────────────────────────

def test_the_desk_route_draws_no_done_row_the_display_hides(api, monkeypatch):
    from smylted.dav.client import CollectionInfo
    from smylted.db import store
    svc = api.app.state.service
    store.upsert_collection(svc._conn, CollectionInfo(href=LIST_A, displayname="Work",
                                                      components={"VTODO"}))
    _seed_task(svc._conn, LIST_A, "t1", "Invoice", due=DAY)
    _seed_task(svc._conn, LIST_A, "t2", "Book train", due=DAY)
    svc.open_day(DAY, create=True)
    svc._conn.execute("UPDATE items SET status='COMPLETED' WHERE uid='t2'")
    trace: list = []
    monkeypatch.setattr(desk, "TRACE", trace)
    hiding = _display(api, mode="habits")
    assert _bin(api, hiding, DESK).status_code == 200
    drawn = {text for role, _, text in trace if role in ("item", "focus")}
    assert "Book train" not in drawn and "Invoice" in drawn
    trace.clear()
    showing = _display(api, mode="habits", hide_done_tasks=False)
    _bin(api, showing, DESK)
    assert "Book train" in {text for role, _, text in trace if role == "item"}
