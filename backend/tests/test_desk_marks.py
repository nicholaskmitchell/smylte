"""The desk face's copy of the app's marks, held to the app's source.

`smylted/display/marks.json` copies the CheckInk frames and ticks, the TabInk
underline and the StrikeInk constants out of frontend/src/components/Marks.tsx,
normalised for a Python parser. These tests parse Marks.tsx and fail on any
difference, so the panel cannot quietly keep drawing a hand the app changed.
"""
from __future__ import annotations

import pathlib
import re

import pytest

from smylted.display import marks as M

MARKS_TSX = (pathlib.Path(__file__).resolve().parents[2]
             / "frontend" / "src" / "components" / "Marks.tsx")


@pytest.fixture(scope="module")
def tsx() -> str:
    return MARKS_TSX.read_text(encoding="utf-8")


def _array(src: str, name: str) -> list[str]:
    found = re.search(r"const %s = \[(.*?)\n\]" % name, src, re.S)
    assert found, f"{name} is not where the drift test looks for it"
    return re.findall(r"'([^']*)'", found.group(1))


def _function(src: str, head: str) -> str:
    """The source of the function that starts with `head`, up to its closing
    brace at column 0, whitespace collapsed."""
    start = src.index(head)
    end = src.index("\n}\n", start) + 2
    return " ".join(src[start:end].split())


def test_the_check_frames_and_ticks_are_the_apps():
    src = MARKS_TSX.read_text(encoding="utf-8")
    assert [M.normalise(d) for d in _array(src, "FRAMES")] == list(M.CHECK_FRAMES)
    assert [M.normalise(d) for d in _array(src, "TICKS")] == list(M.CHECK_TICKS)
    assert len(M.CHECK_FRAMES) == len(M.CHECK_TICKS) == 3
    assert 'viewBox="0 0 28 28"' in src and M.CHECK_BOX == 28
    # The app's hand rule, which `marks.hand` ports.
    assert "const hand = seedOf(seed) % FRAMES.length" in src


def test_the_tab_underline_is_the_apps(tsx):
    tab = _function(tsx, "export function TabInk")
    path = re.search(r'd="([^"]+)"', tab)
    assert path and M.normalise(path.group(1)) == M.TAB_UNDERLINE
    assert 'viewBox="0 0 34 6"' in tab and tuple(M.TAB_BOX) == (34, 6)


# The app's `seedOf` and `wave`, as they read when marks.json was taken, with
# the strike's constants left as fields. Any edit to either function, or to the
# constants, changes the text and fails here; marks.json and marks.py are then
# brought back in step with the app, never the other way round.
SEED_OF = (
    "export function seedOf(text: string): number { let h = 2166136261 "
    "for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i) "
    "h = Math.imul(h, 16777619) } return h >>> 0 }")
WAVE = (
    "export function wave(l: Line, seed: number): string {{ "
    "const y = l.y + l.h * {baseline:g} const amp = {amp:g} "
    "const steps = Math.max({min_steps:g}, Math.round(l.w / {step:g})) "
    "const step = (l.w + {span:g}) / steps "
    "let d = `M${{(l.x - {overhang:g}).toFixed(1)}} ${{y.toFixed(1)}}` "
    "for (let i = 0; i < steps; i++) {{ const x0 = l.x - {overhang:g} + i * step "
    "const lift = ((seed >> (i % {bit_period:g})) & 1 ? 1 : -1) * amp * "
    "({lift_base:g} + ((seed >> ((i + {bit_offset:g}) % {bit_period:g})) & {lift_mask:g}) "
    "/ {lift_div:g}) "
    "d += ` C${{(x0 + step / 3).toFixed(1)}} ${{(y - lift).toFixed(1)}} "
    "${{(x0 + (2 * step) / 3).toFixed(1)}} ${{(y + lift).toFixed(1)}} "
    "${{(x0 + step).toFixed(1)}} ${{y.toFixed(1)}}` }} return d }}")


def test_seed_of_and_wave_are_the_apps_functions(tsx):
    assert _function(tsx, "export function seedOf") == SEED_OF
    expected = WAVE.format(span=2 * M.STRIKE["overhang"], **M.STRIKE)
    assert _function(tsx, "export function wave") == expected
    # One stroke per line, each line's seed stepped by the same prime.
    assert f"wave(l, s + i * {M.STRIKE['line_seed']:g})" in tsx


def test_the_port_reproduces_the_cross_language_vectors():
    """frontend/src/desk-marks-vectors.test.ts holds the app's functions to the
    same vectors."""
    vectors = M.MARKS["vectors"]
    assert vectors["seed_of"] and vectors["wave"]
    for v in vectors["seed_of"]:
        assert M.seed_of(v["text"]) == v["seed"], v["text"]
    for v in vectors["wave"]:
        line = v["line"]
        assert M.wave(line["x"], line["y"], line["w"], line["h"], v["seed"]) == v["d"]


def test_seed_of_walks_utf16_code_units():
    # A character outside the BMP is two code units to `charCodeAt`.
    assert M.seed_of("\U0001F642") == M.seed_of("🙂".encode(
        "utf-16-le", "surrogatepass").decode("utf-16-le"))
    assert M.seed_of("") == 2166136261


def test_to_fixed_rounds_the_exact_double_as_js_does():
    assert M._fixed1(0.25) == "0.3"       # an exact half, away from zero
    assert M._fixed1(-1.75) == "-1.8"
    assert M._fixed1(1.05) == "1.1"       # 1.05 is a little over 1.05
    assert M._fixed1(1.45) == "1.4"       # 1.45 is a little under 1.45
    assert M._fixed1(-0.0) == "0.0"
    assert M._fixed1(-0.04) == "-0.0"
    assert M._js_round(2.5) == 3 and M._js_round(0.49999999999999994) == 0


def test_normalise_refuses_what_it_cannot_copy_exactly():
    assert M.normalise("M5.2 4.6C10 4.1 18.4 4.3 23.1 5.2Z") == \
        "M 5.2 4.6 C 10 4.1 18.4 4.3 23.1 5.2 Z"
    for bad in ("m5 4c1 1 2 2 3 3", "M1 1H4", "M1 1 Q2 2 3 3"):
        with pytest.raises(ValueError):
            M.normalise(bad)


def test_hand_and_flatten():
    assert M.hand(M.seed_of("a")) == M.seed_of("a") % 3
    polys = M.flatten(M.CHECK_FRAMES[0])
    assert len(polys) == 1 and polys[0][0] == polys[0][-1]   # closed
    xs = [x for x, _ in polys[0]]
    assert 4 < min(xs) and max(xs) < 24
