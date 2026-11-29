"""A potted tree.

Day: the tree fills the picture, as the mockup's does: a full canopy on a sage
wash, one trunk with a fork or two, a pot on a short sill. Each finished task
hangs a coral fruit in it; Start shakes a few leaves loose from the crown;
everything done brings a bird to its shoulder; a day with nothing planned has
a watering can by the pot; overdue work drops a leaf or two by the pot. The
sun crosses the sky with the hour; late at night it is an ink moon.

Night: the same tree under the moon, its crown still sage, lit from the moon's
side. A lantern hangs under the crown, a pale light. The rewards are fireflies
about the crown, each a coral spark in a soft glow; Start shakes leaves loose
as by day; everything done fills the lantern's glass coral; overdue work drops
a leaf or two by the pot, as by day.

Paper (the desk unit, drawn for ink): the same tree at midday, without the
crown's echo. The crown's underside away from the sun is a light tone and its
lit side carries leaf scallops in the fine pen; the trunk is a solid stroke that tapers into the
crown; the pot is a mid tone and the sill's front edge a light one. The fruit
are solid with a glint; the bird that comes with everything done is a solid
silhouette, and the watering can of a day with nothing planned a light tone.
"""
from __future__ import annotations

import math
from datetime import date

from ..pen import PEN, WOBBLE, curve, line, loop, poly
from ..rng import Rng
from ..scene import Sketch, SketchBuilder
from ..state import Composition, DayState
from . import _kit as k

SILL = 190.0
MOON_R = 6.0
FRUIT_R = 7.0
FLY_R = 6.0


class PottedTree:
    id = 'tree'
    since = date(2026, 1, 1)
    until = None
    PAPER = True
    JOINS = frozenset(frozenset(p) for p in (
        ('trunk', 'canopy'), ('trunk', 'branch'), ('branch', 'canopy'), ('trunk', 'soil'),
        ('pot', 'soil'), ('pot', 'rim'), ('pot', 'sill'), ('can', 'sill'), ('fallen', 'sill'),
        ('bird', 'canopy'), ('stir', 'canopy'), ('echo', 'canopy'),
        ('hanger', 'canopy'), ('hanger', 'lantern'), ('rim', 'trunk'), ('rim', 'soil'), ('branch',),
        ('leaves', 'fruit'),
    ))

    def render(self, state: DayState, theme: Composition, rng: Rng) -> Sketch:
        b = SketchBuilder(self.id, theme, rng)
        s = _structure(rng.fork('scene'))
        if theme == 'light':
            _day(b, s, rng.fork('day'))
        elif theme == 'paper':
            _paper(b, s, rng.fork('paper'))
        else:
            _night(b, s, rng.fork('night'))
        return b.build(state)


def _structure(r: Rng) -> dict:
    """What both compositions share, so the night is the same tree after dark."""
    lean = r.uniform(-4, 4)
    pot_w, pot_h = r.uniform(50, 56), r.uniform(32, 36)
    top = SILL - pot_h
    cx, cy = 80 + lean * 0.6, r.uniform(68, 72)
    rx, ry = r.uniform(62, 65), r.uniform(54, 57)
    canopy = k.blob(cx, cy, rx, ry, r.fork('canopy'), n=11, wobble=0.07)

    # One trunk, an S from the soil into the crown, and a fork or two off it.
    crown = (80 + lean * 0.6, cy + ry * 0.5)
    trunk_pts = [(80.0, top + 3), (80 + lean * 0.3 + 1.4, top - (top - crown[1]) * 0.35),
                 (80 + lean * 0.6 - 1.4, top - (top - crown[1]) * 0.7), crown]
    trunk = curve(*trunk_pts)
    forks = []
    sides = [-1, 1] if r.random() < 0.5 else [1, -1]
    for i in range(r.randint(1, 2)):
        side = sides[i]
        t = r.uniform(0.62, 0.8)
        sx = trunk_pts[0][0] + (crown[0] - trunk_pts[0][0]) * t + side * 0.6
        sy = trunk_pts[0][1] + (crown[1] - trunk_pts[0][1]) * t
        ex, ey = sx + side * r.uniform(15, 20), sy - r.uniform(16, 22)
        forks.append(curve((sx, sy), ((sx + ex) / 2 + side * 1.5, (sy + ey) / 2 + 2.5), (ex, ey)))

    # One contour echo inside the crown's lower side, as the mockup draws.
    mirror = -1 if r.random() < 0.5 else 1
    echo = curve(*[(cx + mirror * u * rx, cy + v * ry)
                   for u, v in ((-0.18, 0.16), (-0.5, 0.3), (-0.78, 0.12), (-0.8, -0.2))])

    ink = [*k.samples(trunk), *(p for f in forks for p in k.samples(f)), *k.samples(echo),
           *k.samples(canopy)]
    rim = []                                      # leaves that come loose when Start runs
    # On the crown's sides only, so they fall outside it, clear of the fruit.
    for a in (r.uniform(172, 192), r.uniform(146, 160), r.uniform(-14, 6)):
        rad = math.radians(a)
        rim.append((cx + rx * 0.96 * math.cos(rad), cy + ry * 0.96 * math.sin(rad), rad))

    # Everything keeps clear of the leaves that fall from the crown's sides
    # while Start runs: every place each leaf passes, as far as its tip reaches.
    falls = []
    for rx_, ry_, ra in rim:
        out = 1 if math.cos(ra) >= 0 else -1
        for f in range(6):
            a = ra + 0.5 * f
            falls.append((rx_ + out * 2.6 * f + 5.5 * math.cos(a), ry_ + 3.2 * f - 2 + 5.5 * math.sin(a), 7.0))

    # Clear of every line by two pens and a gap, and of the bird when it comes:
    # its own ink, not a circle round it, which left its legs and tail within
    # a pen of the fruit below.
    bird_at = (cx + rx * 0.5, cy - ry * 0.86 + 0.5)
    bird_facing = -1 if lean > 0 else 1
    bird_ink = [p for st in k.bird_strokes(*bird_at, facing=bird_facing) for p in k.samples(st, step=1.0)]
    avoid = (*((x, y, FRUIT_R + 4.5) for x, y in ink),
             *((x, y, FRUIT_R + PEN + 2 * WOBBLE) for x, y in bird_ink),
             *((x, y, r_ + FRUIT_R + 3.0) for x, y, r_ in falls))
    # The fruit and the fireflies are placed only by the composition that draws
    # them (fruit by day, fireflies at night), so a render pays for one. Each
    # comes from its own fork of this stream, so placing it later, or not at
    # all, changes nothing else.
    def fruit() -> list:
        pts = k.scatter_all(r.fork('fruit'), k.REWARDS, cx, cy - 4, rx * 0.86, ry * 0.8, 19.0, avoid=avoid,
                            floor=k.apart(FRUIT_R))
        return k.spread(pts, (cx, cy - ry))

    # Where the lantern hangs under the crown, away from the trunk; the
    # fireflies keep clear of it.
    lx = cx - rx * 0.52 * (1 if lean >= 0 else -1)
    # Hung from the crown's own ink, not from the ellipse it was drawn round:
    # the blob wanders up to 7% off that, and a lantern placed on the ellipse
    # had the crown's line running through its crossbar and glass. This is the
    # lowest the crown's line comes over the lantern's width; only the hanger
    # crosses it, starting a little above where the line passes right over it,
    # so it always reaches the crown however the line slopes there.
    crown = k.samples(canopy, step=0.5)
    lantern_y = max(y for x, y in crown if abs(x - lx) <= 6.0)
    hook_y = max(y for x, y in crown if abs(x - lx) <= 0.5) - 3.0
    moon_spot = r.choice([(16.0, 16.0), (144.0, 16.0)])
    fly_avoid = (*((x, y, FLY_R + 5.0) for x, y in ink),
                 *((x, y, r_ + FLY_R + 3.0) for x, y, r_ in falls),
                 (lx, lantern_y + 12, 19.0), (lx, lantern_y - 2, 13.0),
                 *((lx, y, FLY_R + 5.0) for y in _span(hook_y, lantern_y + 5.0)),
                 (*moon_spot, MOON_R + FLY_R + 5.0))
    def flies() -> list:
        pts = k.scatter_all(r.fork('flies'), k.REWARDS, cx, cy - 2, rx * 1.16, ry * 1.04, 18.0,
                            avoid=fly_avoid, ok=lambda p: 15 < p[0] < 145 and 15 < p[1] < top - 12,
                            floor=k.apart(FLY_R))
        return k.spread(pts, (cx, cy - ry))

    return {
        'lean': lean, 'pot': r.choice(['belly', 'taper', 'band']), 'pot_w': pot_w, 'top': top,
        'cx': cx, 'cy': cy, 'rx': rx, 'ry': ry, 'canopy': canopy, 'trunk': trunk, 'forks': forks,
        'echo': echo, 'fruit': fruit, 'flies': flies, 'rim': rim, 'lantern': (lx, lantern_y, hook_y),
        'can_side': r.choice([-1, 1]),
        'moon_spot': moon_spot, 'bird_at': bird_at, 'bird_facing': bird_facing,
    }


def _span(y0: float, y1: float, step: float = 1.0) -> list[float]:
    """Heights from y0 to y1 about `step` apart, both ends included."""
    n = max(1, math.ceil((y1 - y0) / step))
    return [y0 + (y1 - y0) * i / n for i in range(n + 1)]


def _pot(b: SketchBuilder, s: dict) -> None:
    w, top = s['pot_w'], s['top']
    x0, x1 = 80 - w / 2, 80 + w / 2
    # The rim runs a little past the pot each side, as the mockup's does.
    b.line(line((x0 - 3, top), (x1 + 3, top + 0.4)), part='rim')
    if s['pot'] == 'belly':
        b.line(curve((x0, top), (x0 - 3, top + (SILL - top) * 0.45), (x0 + 7, SILL), (x1 - 7, SILL),
                     (x1 + 3, top + (SILL - top) * 0.45), (x1, top), corners=(2, 3)), part='pot')
    elif s['pot'] == 'taper':
        b.line(line((x0, top), (x0 + 6, SILL), (x1 - 6, SILL), (x1, top)), part='pot')
    else:
        b.line(line((x0 + 1, top), (x0 + 3, SILL), (x1 - 3, SILL), (x1 - 1, top)), part='pot')
        band = top + (SILL - top) * 0.3
        b.line(line((x0 + 1.6, band), (x1 - 1.6, band)), part='pot')
    b.line(curve((x0 + 6, top + 2.2), (80, top + 4.4), (x1 - 6, top + 2.2)), part='soil')


def _tree(b: SketchBuilder, s: dict) -> None:
    b.line(s['trunk'], part='trunk')
    for i, f in enumerate(s['forks']):
        b.line(f, part=f'branch:{i}')
    b.line(s['canopy'], part='canopy')
    b.line(s['echo'], part='echo')


def _sill(b: SketchBuilder, s: dict) -> None:
    half = s['pot_w'] / 2 + 46
    b.line(line((80 - half, SILL), (80 + half, SILL + 0.5)), part='sill')


def _can(b: SketchBuilder, s: dict, *, when: tuple) -> None:
    """A watering can by the pot, resting: nothing to do yet, and that is fine."""
    side = s['can_side']
    x = 80 + side * (s['pot_w'] / 2 + 22)
    b.line(poly((x - 9, SILL), (x + 9, SILL), (x + 8, SILL - 16), (x - 8, SILL - 16)), when=when, part='can')
    b.line(line((x + side * 8, SILL - 10), (x + side * 18, SILL - 21)), when=when, part='can')
    b.line(curve((x - side * 7, SILL - 16), (x - side * 3, SILL - 25), (x + side * 4, SILL - 16)),
           when=when, part='can')


def _fallen(b: SketchBuilder, s: dict) -> None:
    """Overdue work, gently: a leaf down by the pot per level, resting on the
    sill (never cut by it), strewn rather than in a row."""
    side = -s['can_side']
    base = 80 + side * (s['pot_w'] / 2 + 9)
    for level, (dx, deg) in enumerate(((0, -8), (side * 15, 172), (side * 30, -3)), start=1):
        a = math.radians(deg)
        length = 10.5
        cx = base + dx - 0.5 * length * math.cos(a)          # placed by its middle
        k.draw_leaf(b, cx, SILL - 1.4 - k.leaf_low(length, a), length, a,
                    when=(('overdue', level),), part=f'fallen:{level}')


def _stir(s: dict):
    """Start: three leaves come loose from the crown and drift down and out."""
    def draw(frame: int, child: SketchBuilder) -> None:
        for i, (x, y, a) in enumerate(s['rim']):
            out = 1 if math.cos(a) >= 0 else -1
            f = (frame + i * 2) % 6
            k.draw_leaf(child, x + out * 2.6 * f, y + 3.2 * f - 2, 11, a + 0.5 * f, part='stir')
    return draw


def _sky(b: SketchBuilder, s: dict, r: Rng) -> None:
    """The hour, day composition: the sun crosses, and late on an ink moon."""
    k.sun(b, r.fork('sun-m'), 17, 18, 5.0, when=(k.MORNING,))
    # Far enough right that the bird on the crown's shoulder, beak or tail
    # toward it, never reaches its rays.
    k.sun(b, r.fork('sun-n'), 148, 16, 5.4, when=(k.MIDDAY,))
    k.sun(b, r.fork('sun-a'), 145, 132, 5.0, when=(k.AFTERNOON,))
    k.sun(b, r.fork('sun-d'), 18, 140, 4.6, when=(k.DUSK,), rays=5)
    x, y = s['moon_spot']
    k.moon(b, x, y, 6.0, glow=False, clouds=0, when=(k.LATE,))
    bird = (s['cx'] + s['rx'] * 0.5, s['cy'] - s['ry'] * 0.86 - 6)
    k.stars(b, r.fork('late-stars'), 3, (6, 6, 154, 40), avoid=((x, y, 18), (*bird, 18)),
            ok=lambda p: not _in_crown(s, p, 1.12), when=(k.LATE,), part='late-star')


def _in_crown(s: dict, p, grow: float) -> bool:
    return ((p[0] - s['cx']) / (s['rx'] * grow)) ** 2 + ((p[1] - s['cy']) / (s['ry'] * grow)) ** 2 <= 1


def _day(b: SketchBuilder, s: dict, r: Rng) -> None:
    b.wash(k.wash_of(s['canopy']), part='canopy')
    _sky(b, s, r)
    _sill(b, s)
    _pot(b, s)
    _tree(b, s)
    _fallen(b, s)
    _can(b, s, when=(('nothingPlanned',),))
    k.bird(b, *s['bird_at'], when=(('allDone',),), facing=s['bird_facing'])
    for i, (x, y) in enumerate(s['fruit']()):
        k.fruit(b, x, y, FRUIT_R, when=(('reward', i),), part=f'fruit:{i}')
        b.anchor(i, x, y - FRUIT_R)
    b.ambient(1.0, (('focus',),), _stir(s))


def _night(b: SketchBuilder, s: dict, r: Rng) -> None:
    x, y = s['moon_spot']
    side = -1 if x < 80 else 1
    # The crown in moonlight: its sage falls toward the moon, not away from it
    # as the day's does.
    b.wash(k.wash_of(s['canopy'], dx=4.0 * side, dy=-4.0), part='canopy')
    # No overdue cloud: the crown fills the top of the picture and leaves no
    # room for one that reads. Overdue work drops leaves by the pot, as by day.
    k.moon(b, x, y, MOON_R, clouds=0)
    placed = s['flies']()
    flies = tuple((fx, fy, FLY_R + 6) for fx, fy in placed)
    k.stars(b, r.fork('stars'), 4, (6, 4, 154, 34),
            avoid=((x, y + 7, 26), *flies),
            ok=lambda p: not _in_crown(s, p, 1.14), part='star')
    _sill(b, s)
    _pot(b, s)
    _tree(b, s)
    _fallen(b, s)
    _can(b, s, when=(('nothingPlanned',),))
    # A lantern hangs under the crown every night, a pale light; everything
    # done fills its glass coral.
    lx, rim, hook = s['lantern']
    done = (('allDone',),)
    b.glow(k.ring(lx, rim + 13, 15, 12), part='lantern')
    b.glow(k.ring(lx, rim + 13, 5, 9), part='lantern')
    b.line(line((lx, hook), (lx, rim + 5)), part='hanger')     # through the crown's line, to the crossbar
    b.line(line((lx - 4.6, rim + 6), (lx + 4.6, rim + 6.2)), part='lantern')
    body = loop((lx - 3.6, rim + 7), (lx + 3.6, rim + 7), (lx + 4.6, rim + 13), (lx + 3.4, rim + 19),
                (lx - 3.4, rim + 19), (lx - 4.6, rim + 13), corners=(0, 1, 3, 4))
    b.line(body, when=(('notAllDone',),), part='lantern')
    b.filled(body, when=done, part='lantern', paper='glint')
    b.line(line((lx - 3.6, rim + 20.4), (lx + 3.6, rim + 20.4)), part='lantern')
    for i, (fx, fy) in enumerate(placed):
        k.glow_dot(b, fx, fy, FLY_R, halo=14, when=(('reward', i),), part=f'fly:{i}', glass=False)
        b.anchor(i, fx, fy)
    b.ambient(1.0, (('focus',),), _stir(s))


# ── paper: the desk unit's composition, drawn for ink ───────────────────────

TRUNK_BASE = 2.7          # the solid trunk's half-width at the soil
TRUNK_TOP = 1.5           # and where it enters the crown
SHADE_INSET = 4.0         # a tone keeps this far inside the line round it
SHADE_DEPTH = 0.36        # the crown's shade at its widest, a share of the radius
SHADE_CUPS = 3            # leaf scallops along the shade's inner edge
CLUSTERS = 6              # clusters of leaf scallops on the lit side
CUP_W = 5.0               # one scallop's width
CUP_DIP = 2.8             # and depth


def _shade_side(s: dict) -> int:
    """The crown's shade is on the side away from its echo (-1 left, 1 right),
    clear of the trunk and the forks; the sun is over the other side."""
    return -1 if s['echo'].points[-1][0] > s['cx'] else 1


def _crown_shade(s: dict) -> tuple[list, list]:
    """The crown's shade side: a crescent inside its line, from high on that
    side to low, short of the bottom where the trunk comes in: its outer edge
    and its inner edge, which is a row of leaf scallops."""
    cx, cy = s['cx'], s['cy']
    side = _shade_side(s)
    edge = k.samples(s['canopy'], step=0.5)
    # Bearings in image terms (0 to the right, 90 down), mirrored for the left.
    a0, a1 = math.radians(-40), math.radians(72)
    n = SHADE_CUPS * 6
    outer, inner = [], []
    for i in range(n + 1):
        u = i / n
        a = a0 + (a1 - a0) * u
        a = a if side > 0 else math.pi - a
        ex, ey = min(edge, key=lambda p: abs(math.remainder(math.atan2(p[1] - cy, p[0] - cx) - a,
                                                            2 * math.pi)))
        d = math.hypot(ex - cx, ey - cy)
        depth = SHADE_DEPTH * math.sin(math.pi * u) ** 0.7
        cup = 0.12 * abs(math.sin(math.pi * SHADE_CUPS * u)) * math.sin(math.pi * u)
        out_r = (d - SHADE_INSET) / d
        in_r = out_r * (1 - depth + cup)
        outer.append((cx + (ex - cx) * out_r, cy + (ey - cy) * out_r))
        inner.append((cx + (ex - cx) * in_r, cy + (ey - cy) * in_r))
    return outer, inner


def _clusters(s: dict, r: Rng, shade: list) -> list:
    """Where the clusters of leaf scallops go on the crown's lit side: clear
    of the crown's line, the trunk and its forks, the echo, the shade and the
    bird. Not of the fruit: a fruit hangs in front of the leaves, and its fill
    covers what is behind it."""
    reach = 1.5 * CUP_W + 4.5
    ink = [*k.samples(s['trunk']), *(p for f in s['forks'] for p in k.samples(f)),
           *k.samples(s['echo']), *k.samples(s['canopy']), *shade]
    bird = [p for st in k.bird_strokes(*s['bird_at'], facing=s['bird_facing']) for p in k.samples(st)]
    avoid = (*((x, y, reach) for x, y in ink), *((x, y, reach) for x, y in bird))
    out: list = []
    for _ in range(600):
        if len(out) == CLUSTERS:
            break
        a = r.uniform(0, 2 * math.pi)
        d = math.sqrt(r.random())
        p = (s['cx'] + s['rx'] * 0.92 * d * math.cos(a), s['cy'] + s['ry'] * 0.92 * d * math.sin(a))
        if k.clear_of(p, avoid) and all(math.dist(p, q) >= 4 * CUP_W for q in out):
            out.append(p)
    return out


def _cups(x: float, y: float, r: Rng):
    """Three leaf scallops side by side, a little uneven, in one stroke."""
    pts, corners = [], []
    xx = x - 1.5 * CUP_W
    for i in range(3):
        w = CUP_W * r.uniform(0.85, 1.1)
        corners.append(len(pts))
        pts.append((xx, y + r.uniform(-0.4, 0.4)))
        pts.append((xx + w / 2, y + CUP_DIP * r.uniform(0.85, 1.15)))
        xx += w
    corners.append(len(pts))
    pts.append((xx, y + r.uniform(-0.4, 0.4)))
    return curve(*pts, corners=corners)


def _trunk_solid(s: dict):
    """The trunk as one tapering stroke of ink, soil to crown."""
    pts = s['trunk'].points
    left, right = [], []
    for i, (x, y) in enumerate(pts):
        a = pts[max(i - 1, 0)]
        c = pts[min(i + 1, len(pts) - 1)]
        dx, dy = c[0] - a[0], c[1] - a[1]
        n = math.hypot(dx, dy)
        w = TRUNK_BASE + (TRUNK_TOP - TRUNK_BASE) * i / (len(pts) - 1)
        left.append((x - dy / n * w, y + dx / n * w))
        right.append((x + dy / n * w, y - dx / n * w))
    m = len(pts)
    return loop(*left, *reversed(right), corners=(0, m - 1, m, 2 * m - 1))


def _pot_shade(s: dict):
    """The pot's body under its soil, in from its line."""
    w, top = s['pot_w'], s['top']
    x0, x1 = 80 - w / 2, 80 + w / 2
    y0, y1 = top + 7.5, SILL - SHADE_INSET
    if s['pot'] == 'belly':
        return loop((x0 + 2, y0), (x1 - 2, y0), (x1 - 0.5, top + (SILL - top) * 0.45),
                    (x1 - 9, y1), (x0 + 9, y1), (x0 + 0.5, top + (SILL - top) * 0.45),
                    corners=(0, 1, 3, 4))
    if s['pot'] == 'taper':
        t0, t1 = (y0 - top) / (SILL - top), (y1 - top) / (SILL - top)
        return poly((x0 + 6 * t0 + SHADE_INSET, y0), (x1 - 6 * t0 - SHADE_INSET, y0),
                    (x1 - 6 * t1 - SHADE_INSET, y1), (x0 + 6 * t1 + SHADE_INSET, y1))
    band = top + (SILL - top) * 0.3 + SHADE_INSET
    return poly((x0 + 1.5 + SHADE_INSET, band), (x1 - 1.5 - SHADE_INSET, band),
                (x1 - 3 - SHADE_INSET, y1), (x0 + 3 + SHADE_INSET, y1))


def _paper(b: SketchBuilder, s: dict, r: Rng) -> None:
    """The day at midday, drawn for ink: tone where the tree has mass, no
    wash, no boil, no ambient (the desk unit pins the hour to noon)."""
    side = _shade_side(s)
    # Over the lit side; the bird keeps to the right shoulder, clear of either.
    k.sun(b, r.fork('sun-n'), 148 if side < 0 else 16, 16, 4.4, when=(k.MIDDAY,),
          ray_gap=4.4, ray_len=3.0)
    outer, inner = _crown_shade(s)
    b.shade(poly(*outer, *reversed(inner)), 'light', part='canopy')
    b.shade(_pot_shade(s), 'mid', part='pot')
    # The sill's front edge, a light tone the width of the sill.
    half = s['pot_w'] / 2 + 46
    b.shade(poly((80 - half + 2, SILL + 3.2), (80 + half - 2, SILL + 3.6),
                 (80 + half - 4, SILL + 7.4), (80 - half + 4, SILL + 7.0)), 'light', part='sill')
    _sill(b, s)
    _pot(b, s)
    b.solid(_trunk_solid(s), part='trunk')
    for i, f in enumerate(s['forks']):
        b.line(f, part=f'branch:{i}')
    # No echo: in ink, with the fruit and the scallops, its upturned hook made
    # the crown a smiling face. It still decides the shade's side.
    b.line(s['canopy'], part='canopy')
    fruit = s['fruit']()
    leaves = r.fork('leaves')
    for j, (x, y) in enumerate(_clusters(s, leaves.fork('spots'), outer + inner)):
        b.line(_cups(x, y, leaves.fork(f'cups{j}')), part='leaves', weight='fine')
    _fallen(b, s)
    idle = (('nothingPlanned',),)
    can_x = 80 + s['can_side'] * (s['pot_w'] / 2 + 22)
    inset = SHADE_INSET * 0.8
    b.shade(poly((can_x - 9 + inset, SILL - inset), (can_x + 9 - inset, SILL - inset),
                 (can_x + 8 - inset, SILL - 16 + inset), (can_x - 8 + inset, SILL - 16 + inset)),
            'light', when=idle, part='can')
    _can(b, s, when=idle)
    # Everything done: the bird on the crown's shoulder, a solid silhouette.
    strokes = k.bird_strokes(*s['bird_at'], facing=s['bird_facing'])
    done = (('allDone',),)
    for st in strokes[:2]:
        b.solid(st, when=done, part='bird')
    for st in strokes[2:]:
        b.line(st, when=done, part='bird')
    for i, (x, y) in enumerate(fruit):
        k.fruit(b, x, y, FRUIT_R, when=(('reward', i),), part=f'fruit:{i}')
        b.anchor(i, x, y - FRUIT_R)
