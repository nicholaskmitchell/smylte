"""Field notes' hand-drawn marks, for the desk face. A copy of the app's, held.

The app draws its checks, ticks, strikes and the tab underline in
`frontend/src/components/Marks.tsx`. The desk face (`desk.py`) prints the same
marks on its one-bit panel, so it needs the same shapes and the same hands, and
the app's source is TypeScript a Python renderer cannot import.

So the shapes live here twice, on purpose and under guard: `marks.json` holds
the check frames and ticks, the tab underline and the strike's constants,
normalised to space-separated absolute M, L, C and Z (valid SVG, and a form a
twenty-line parser reads), and `tests/test_desk_marks.py` parses Marks.tsx and
fails on any difference between the two. The JSON also carries cross-language
vectors for `seed_of` and `wave`, which this module and the app's own functions
must both reproduce (`frontend/src/desk-marks-vectors.test.ts` checks the app's
side), so a port that drifts in behaviour rather than in constants is caught
too.

Which hand a row gets is the app's rule: `seed_of` of the app's task key,
`list + "\\0" + uid` (`order.ts::taskKey`), modulo the number of hands. The uid
never reaches the public frame, so `frame.py` computes that seed server-side and
the frame carries only the integer (`mark_seed`).
"""
from __future__ import annotations

import json
import math
import os
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

_PATH = os.path.join(os.path.dirname(__file__), "marks.json")

with open(_PATH, encoding="utf-8") as _fh:
    MARKS: dict[str, Any] = json.load(_fh)

CHECK_BOX: float = MARKS["check"]["box"]            # the check's viewBox side, units
CHECK_FRAMES: tuple[str, ...] = tuple(MARKS["check"]["frames"])
CHECK_TICKS: tuple[str, ...] = tuple(MARKS["check"]["ticks"])
TAB_BOX: tuple[float, float] = tuple(MARKS["tab"]["box"])   # (width, height), units
TAB_UNDERLINE: str = MARKS["tab"]["underline"]
STRIKE: dict[str, float] = MARKS["strike"]

# Path commands the normalised form keeps. The marks are drawn in absolute
# coordinates already; a relative or shorthand command is refused rather than
# guessed at, because the copy has to be the app's shape exactly.
_COMMANDS = "MLCZ"
_TOKEN = re.compile(r"[A-Za-z]|-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


def seed_of(text: str) -> int:
    """The app's `seedOf`: FNV-1a over UTF-16 code units, as an unsigned 32-bit
    integer. Over code units rather than code points because that is what
    `charCodeAt` walks: a character outside the BMP is two of them."""
    h = 2166136261
    data = text.encode("utf-16-le")
    for i in range(0, len(data), 2):
        h ^= data[i] | (data[i + 1] << 8)
        # `Math.imul` keeps the low 32 bits of the product.
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def hand(seed: int) -> int:
    """Which of the check's hands a seed draws: `seedOf(seed) % FRAMES.length`."""
    return seed % len(CHECK_FRAMES)


def _int32(n: int) -> int:
    """ToInt32, which every JS bitwise operator applies to its left operand."""
    n &= 0xFFFFFFFF
    return n - (1 << 32) if n >= (1 << 31) else n


def _js_round(x: float) -> int:
    """`Math.round`: to the nearest integer, a tie going towards +infinity."""
    f = math.floor(x)
    return int(f) + (1 if x - f >= 0.5 else 0)


def _fixed1(x: float) -> str:
    """`Number.prototype.toFixed(1)`: the double's EXACT decimal value rounded
    to one place, an exact half away from zero. A negative zero prints as
    "0.0", and a negative value that rounds to zero as "-0.0", as JS does."""
    if x == 0:
        return "0.0"
    return str(Decimal(x).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def wave(x: float, y: float, w: float, h: float, seed: int) -> str:
    """The app's `wave(l, seed)`: the wavy strike across one line box, as the
    SVG path string the app builds, character for character.

    The arithmetic is the app's in the app's order, so every double comes out
    the same; `seed` is read through ToInt32, as `>>` reads it, so the app's
    `s + i * 7919` past 2**32 shifts the same bits here.
    """
    k = STRIKE
    yy = y + h * k["baseline"]
    amp = k["amp"]
    steps = max(k["min_steps"], _js_round(w / k["step"]))
    step = (w + 2 * k["overhang"]) / steps
    s = _int32(seed)
    period = k["bit_period"]
    d = f"M{_fixed1(x - k['overhang'])} {_fixed1(yy)}"
    for i in range(steps):
        x0 = x - k["overhang"] + i * step
        sign = 1 if (s >> (i % period)) & 1 else -1
        bits = (s >> ((i + k["bit_offset"]) % period)) & k["lift_mask"]
        lift = sign * amp * (k["lift_base"] + bits / k["lift_div"])
        d += (f" C{_fixed1(x0 + step / 3)} {_fixed1(yy - lift)}"
              f" {_fixed1(x0 + (2 * step) / 3)} {_fixed1(yy + lift)}"
              f" {_fixed1(x0 + step)} {_fixed1(yy)}")
    return d


def normalise(d: str) -> str:
    """A compact SVG path (`M5.2 4.6C10 4.1…`) as space-separated tokens
    (`M 5.2 4.6 C 10 4.1 …`). The numbers keep their own spelling. Refuses any
    command but absolute M, L, C and Z."""
    tokens = _TOKEN.findall(d)
    if "".join(tokens) != re.sub(r"[\s,]", "", d):
        raise ValueError(f"not a path this reads: {d!r}")
    for t in tokens:
        if t.isalpha() and t not in _COMMANDS:
            raise ValueError(f"path command {t!r} is not absolute M, L, C or Z")
    return " ".join(tokens)


def flatten(d: str, *, steps: int = 12) -> list[list[tuple[float, float]]]:
    """A path as polylines, one per subpath, each cubic cut into `steps`
    straight pieces. A closed subpath ends on its first point."""
    tokens = normalise(d).split()
    out: list[list[tuple[float, float]]] = []
    i = 0
    cur = (0.0, 0.0)
    start = cur

    def num(j: int) -> float:
        return float(tokens[j])

    while i < len(tokens):
        cmd = tokens[i]
        i += 1
        if cmd == "M":
            cur = start = (num(i), num(i + 1))
            i += 2
            out.append([cur])
        elif cmd == "L":
            cur = (num(i), num(i + 1))
            i += 2
            out[-1].append(cur)
        elif cmd == "C":
            p0 = cur
            p1, p2, p3 = ((num(i), num(i + 1)), (num(i + 2), num(i + 3)),
                          (num(i + 4), num(i + 5)))
            i += 6
            for n in range(1, steps + 1):
                t = n / steps
                u = 1 - t
                out[-1].append((
                    u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1],
                ))
            cur = p3
        elif cmd == "Z":
            out[-1].append(start)
            cur = start
        else:  # a bare number: normalise() has already refused anything else
            raise ValueError(f"unexpected token {cmd!r} in {d!r}")
    return out
