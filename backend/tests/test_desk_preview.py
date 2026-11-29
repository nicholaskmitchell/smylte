"""`python -m smylted desk-preview` (smylted/display/preview.py): the desk face's
previews and real-size print-outs, written from the demo day.

Pinned: the exact file list, the sizes and pixel formats, the real-size PNG's
pHYs at the panel's pitch, the PDFs' A4 MediaBox, the same bytes on every run,
and that a preview is `render_frame`'s own output for the same frame.
"""
from __future__ import annotations

import io
import re
import struct

import pytest
from PIL import Image

from smylted.__main__ import main as smylted_main
from smylted.display import demo, desk, preview
from smylted.display.render import render_frame

FILES = [
    "calendar-1bit.png", "calendar-4grey.png", "drawings-1bit.png", "now-1bit.png",
    "now-4grey.png", "sheet.png",
    "today-0-1bit.png", "today-all-1bit.png", "today-half-1bit.png",
    "today-half-4grey.png", "today-half-desk-1bit.png",
    "today-half-washing-line-1bit.png", "today-real-size.pdf", "today-real-size.png",
    "today-strip-now-1bit.png", "type-scale-1bit.png", "type-scale-real-size.pdf",
]


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    folder = tmp_path_factory.mktemp("previews")
    assert preview.write(str(folder)) == FILES
    return folder


def _png(out, name) -> Image.Image:
    return Image.open(out / name)


def test_the_file_list_is_exact(out):
    assert sorted(p.name for p in out.iterdir()) == FILES
    assert preview.files("tree") == FILES


def test_another_subject_names_the_other_two(tmp_path):
    names = preview.files("desk")
    assert "today-half-tree-1bit.png" in names
    assert "today-half-washing-line-1bit.png" in names
    assert "today-half-desk-1bit.png" not in names
    assert len(names) == len(FILES)
    with pytest.raises(ValueError):
        preview.write(str(tmp_path), subject="no-such-subject")


def test_any_roster_subject_is_one_and_the_others_are_the_three_prototypes():
    assert preview.SUBJECTS == ("tree", "desk", "washing-line")
    assert len(preview.ROSTER) == 14 and set(preview.SUBJECTS) < set(preview.ROSTER)
    names = preview.files("kite")
    assert {n for n in names if n.startswith("today-half-") and n.endswith("-1bit.png")} == {
        "today-half-1bit.png", "today-half-tree-1bit.png", "today-half-desk-1bit.png",
        "today-half-washing-line-1bit.png"}
    assert len(names) == len(FILES) + 1


def test_sizes_and_pixel_formats(out):
    for name in FILES:
        if not name.endswith(".png") or name in ("sheet.png", "drawings-1bit.png"):
            continue
        img = _png(out, name)
        assert img.size == (800, 480), name
        values = {v for _, v in img.convert("L").getcolors(256)}
        if name.endswith("-4grey.png"):
            assert img.mode == "L", name
            assert values <= set(desk.GREY_LEVELS), name
        else:
            assert img.mode == "1", name
            assert values == {0, 255}, name
    # The 4-grey Today, with its drawing, uses all four levels.
    four = _png(out, "today-half-4grey.png")
    assert {v for _, v in four.getcolors(256)} == set(desk.GREY_LEVELS)
    sheet = _png(out, "sheet.png")
    assert sheet.width > 800 and sheet.height > 480


def _phys(data: bytes) -> tuple[int, int, int]:
    i = data.index(b"pHYs")
    return struct.unpack(">IIB", data[i + 4:i + 13])


def test_the_real_size_png_carries_the_panels_pitch(out):
    assert _phys((out / "today-real-size.png").read_bytes()) == (4902, 4902, 1)
    # 800 px at 4902 px/m is the panel's 163.2 mm.
    assert 800 / 4902 * 1000 == pytest.approx(163.2, abs=0.01)
    # The half-done Today, pixel for pixel; only the pHYs differs.
    assert _png(out, "today-real-size.png").tobytes() == \
        _png(out, "today-half-1bit.png").tobytes()


@pytest.mark.parametrize("name", ["today-real-size.pdf", "type-scale-real-size.pdf"])
def test_the_pdfs_are_a4_at_real_size(out, name):
    data = (out / name).read_bytes()
    assert data.startswith(b"%PDF-")
    box = re.search(rb"/MediaBox \[ ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) \]", data)
    assert box is not None
    x0, y0, x1, y1 = (float(v) for v in box.groups())
    assert (x0, y0) == (0, 0)
    # A4 is 595.28 × 841.89 pt; the page is a whole number of PDF pixels.
    assert x1 == pytest.approx(595.2688, abs=0.01)
    assert y1 == pytest.approx(841.8421, abs=0.01)
    assert b"/CCITTFaxDecode" in data
    assert b"CreationDate" not in data and b"ModDate" not in data
    # The panel's 800 px at five times its pitch is 163.2 mm.
    assert 800 * preview.PDF_SCALE / preview.PDF_DPI * 25.4 == pytest.approx(163.2)


def test_the_same_run_writes_the_same_bytes(out, tmp_path):
    preview.write(str(tmp_path))
    for name in FILES:
        assert (tmp_path / name).read_bytes() == (out / name).read_bytes(), name


def _render(frame, **kw) -> bytes:
    return render_frame(frame, width=800, height=480, face="desk", **kw)[0]


def test_the_previews_are_render_frames_own_bytes(out):
    for key, done in demo.DONE.items():
        frame = demo.frame("habits", done=done)
        drawing = preview.drawing_for(frame, demo.DAY, "tree", "mono")
        name = f"today-{key}-1bit.png"
        assert (out / name).read_bytes() == _render(frame, fmt="png", drawing=drawing)
        # And the panel's raw buffer is those pixels.
        assert _render(frame, fmt="raw", drawing=drawing) == _png(out, name).tobytes()
    half = demo.frame("habits", done=demo.DONE["half"])
    grey = preview.drawing_for(half, demo.DAY, "tree", "grey4")
    assert (out / "today-half-4grey.png").read_bytes() == _render(
        half, fmt="png", palette="grey4", drawing=grey)
    for subject in ("desk", "washing-line"):
        drawing = preview.drawing_for(half, demo.DAY, subject, "mono")
        assert (out / f"today-half-{subject}-1bit.png").read_bytes() == _render(
            half, fmt="png", drawing=drawing)
    for mode in ("now", "calendar"):
        frame = demo.frame(mode)
        assert (out / f"{mode}-1bit.png").read_bytes() == _render(frame, fmt="png")
        assert _render(frame, fmt="raw") == _png(out, f"{mode}-1bit.png").tobytes()
        assert (out / f"{mode}-4grey.png").read_bytes() == _render(
            frame, fmt="png", palette="grey4")


def test_the_strip_preview_is_todays_page_under_nows_strip(out):
    tapped = _png(out, "today-strip-now-1bit.png")
    page = _png(out, "today-half-1bit.png")
    now = _png(out, "now-1bit.png")
    y0, y1 = desk.STRIP_ROWS
    assert tapped.crop((0, 0, 800, y0)).tobytes() == page.crop((0, 0, 800, y0)).tobytes()
    assert tapped.crop((0, y0, 800, y1)).tobytes() == now.crop((0, y0, 800, y1)).tobytes()
    assert tapped.tobytes() != page.tobytes()


def test_the_drawings_sheet_has_a_column_to_each_subject_and_a_row_to_each_state(out):
    cw, ch = desk.DRAWING_SIZE
    sheet = _png(out, "drawings-1bit.png")
    assert (sheet.width - 56) / (cw + 16) == len(preview.ROSTER) == 14
    assert (sheet.height - 28) / (ch + 16) == len(demo.DONE) == 3
    assert sheet.tobytes() == preview.drawings_sheet(demo.DAY).tobytes()
    # A cell is that subject's one-bit drawing, in its column and its row.
    for i, subject in ((0, "tree"), (13, "kitchen")):
        for j, done in enumerate(demo.DONE.values()):
            frame = demo.frame("habits", done=done)
            drawing = preview.drawing_for(frame, demo.DAY, subject, "mono")
            x, y = 56 + i * (cw + 16), 28 + j * (ch + 16)
            assert sheet.crop((x, y, x + cw, y + ch)).tobytes() == drawing.convert("L").tobytes(), \
                (subject, done)
    assert preview.ROSTER[0] == "tree" and preview.ROSTER[-1] == "kitchen"


def test_the_type_sheet_is_desks(out):
    assert _png(out, "type-scale-1bit.png").tobytes() == \
        desk.type_sheet(preview.TYPE_SAMPLES).tobytes()


def test_the_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["smylted", "desk-preview", "--out", str(tmp_path)])
    assert smylted_main() == 0
    printed = capsys.readouterr().out.split()
    assert [p.rsplit("/", 1)[1] for p in printed] == FILES
    assert sorted(p.name for p in tmp_path.iterdir()) == FILES
    assert preview.main(["--out", str(tmp_path), "--date", "2026-02-30"]) == 2
