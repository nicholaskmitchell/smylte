"""The desk unit's drawing: each subject's 'paper' composition, drawn for ink,
the shared ink style that prints it, and the seed it is drawn from."""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import itertools
import math
from datetime import date, timedelta

import pytest
from PIL import ImageChops, ImageFilter

from smylted import drawing
from smylted.drawing import DayState, Rng, SketchBuilder, desk_drawing, desk_seed, pen, subjects
from smylted.drawing.checks import bounds_errors, crossings, polyline
from smylted.drawing.ink import HATCH_FROM, LEVEL_DARK, LEVEL_INK, LEVEL_LIGHT, LEVEL_PAPER
from smylted.drawing.paper import MIN_WIDTH, REWARD_RING_PX, one_bit, paper_image
from smylted.drawing.schedule import ANCHOR
from smylted.drawing.subjects import assert_declarative, has_paper, joins_of, paper_sketch

DAY = date(2026, 11, 25)
DESK_PX = 224              # the drawing's width on the desk face, 1.4 px per unit
FOUR = {LEVEL_PAPER, LEVEL_LIGHT, LEVEL_DARK, LEVEL_INK}

# The states a panel shows, the hour pinned to noon: nothing planned, none
# done, half done, all done (a short day and a full one), every reward.
NOTHING = DayState(nothing_planned=True)
NONE_DONE = DayState()
HALF = DayState(progress=0.5, rewards=3)
ALL_DONE = DayState(progress=1.0, rewards=6, all_done=True)
FULL = DayState(progress=1.0, rewards=12, all_done=True)
PANEL_STATES = (NOTHING, NONE_DONE, HALF, ALL_DONE, FULL)
SAMPLES = [(DAY + timedelta(days=d), salt) for d in range(5) for salt in ('desk-salt', 'second-salt')]

# The roster subjects still printed from their light composition. Written out
# so that drawing one changes this test.
NOT_YET_ON_PAPER = []


def _paper_params():
    return [pytest.param(s, id=s.id) for s in subjects.ROSTER if has_paper(s)]


def _subject(subject_id):
    return next(s for s in subjects.ROSTER if s.id == subject_id)


def _renders(subject, state):
    for day, salt in SAMPLES:
        yield f"{day} {salt}", desk_drawing(day, salt, state, subject_id=subject.id)


def _ink(img) -> float:
    return img.histogram()[0] / (img.width * img.height)


def _ink_in(img, box) -> float:
    x0, y0, x1, y1 = box
    px = img.load()
    n = sum(1 for y in range(y0, y1) for x in range(x0, x1) if px[x, y] == 0)
    return n / ((x1 - x0) * (y1 - y0))


# -- which subjects draw for paper --------------------------------------------

def test_the_subjects_not_yet_drawn_for_paper():
    """The lead makes this list empty before the desk work leaves draft."""
    assert [s.id for s in subjects.ROSTER if not has_paper(s)] == NOT_YET_ON_PAPER


@dataclasses.dataclass
class _NoPaper:
    """A subject without a paper composition, as the roster's were before they
    drew for ink: its render takes any theme but 'light' for the night."""
    id: str = "test-no-paper"
    since: date = ANCHOR
    until: date | None = None

    def render(self, state, theme, rng):
        b = SketchBuilder(self.id, 'light' if theme == 'light' else 'dark', rng)
        b.line(pen.line((20, 100), (140, 100)))
        if theme != 'light':
            b.glow(pen.circle(80, 60, 20))
        return b.build(state)


def test_a_subject_without_paper_prints_its_light_composition():
    """Never 'paper' to a subject that does not draw it: its render would
    take it for the night."""
    subject = _NoPaper()
    sketch = paper_sketch(subject, NONE_DONE, Rng('fallback'))
    assert sketch.theme == 'light'
    assert sketch.to_json() == subject.render(NONE_DONE, 'light', Rng('fallback')).to_json()


@pytest.mark.parametrize('subject', _paper_params())
def test_a_paper_subject_prints_its_paper_composition(subject):
    sketch = paper_sketch(subject, NONE_DONE, Rng('paper'))
    assert sketch.theme == 'paper'


# -- the paper composition keeps the contract ---------------------------------

@pytest.mark.parametrize('subject', _paper_params())
def test_paper_is_declarative(subject):
    assert_declarative(subject)
    for day, salt in SAMPLES:
        assert_declarative(subject, f'{day}|{salt}')


@dataclasses.dataclass
class _Leaf:
    """A subject with a paper composition that depends on the state."""
    id: str = "test-leaf"
    since: date = ANCHOR
    until: date | None = None
    PAPER = True

    def render(self, state, theme, rng):
        b = SketchBuilder(self.id, theme, rng)
        b.line(pen.line((20, 100), (140, 100)))
        if theme == 'paper' and state.rewards:
            b.shade(pen.circle(80, 60, 20))
        return b.build(state)


def test_declarative_checks_the_paper_composition_too():
    with pytest.raises(AssertionError, match="paper"):
        assert_declarative(_Leaf())


@pytest.mark.parametrize('subject', _paper_params())
def test_paper_has_no_wash_glow_boil_or_ambient(subject):
    for where, sketch in _renders(subject, FULL):
        roles = {m.role for m in sketch.marks}
        assert not roles & {'wash', 'glow'}, f"{subject.id} {where}: {roles}"
        assert sketch.ambient is None, f"{subject.id} {where}"
        assert all(len(m.frames) == 1 for m in sketch.marks), f"{subject.id} {where}: a line boils"


@pytest.mark.parametrize('subject', _paper_params())
def test_paper_holds_every_reward(subject):
    for where, sketch in _renders(subject, FULL):
        rewards = {m.reward for m in sketch.marks if m.reward is not None and m.on}
        assert rewards == set(range(12)), f"{subject.id} {where}: {sorted(rewards)}"


# -- on the panel -------------------------------------------------------------

@pytest.mark.parametrize('subject', _paper_params())
def test_paper_stays_airy_at_desk_size(subject):
    for state in PANEL_STATES:
        for where, sketch in _renders(subject, state):
            img = one_bit(paper_image(sketch, DESK_PX))
            assert img.size == (224, 280)
            assert _ink(img) < 0.30, f"{subject.id} {where} {state}: {_ink(img):.1%} ink"


@pytest.mark.parametrize('subject', _paper_params())
def test_every_paper_reward_is_hatched_or_glinted(subject):
    """The owner's 17 Nov rule on paper: a coral fill 8 units across or more
    is a hatch, never a solid block; a fruit is solid with its glint. Every
    one of the twelve is one or the other; a light card, paper inside its
    outline, counts with the hatches."""
    for where, s in _renders(subject, FULL):
        img = one_bit(paper_image(s, DESK_PX))
        ppu = DESK_PX / s.view_box[2]
        seen = set()
        for m in s.marks:
            if m.role != 'accent' or m.reward is None:
                continue
            pts = polyline(m.frames[0], steps=8)[0]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            bw, bh = max(xs) - min(xs), max(ys) - min(ys)
            if m.paper == 'glint':
                r = min(bw, bh) / 2
                gx = (min(xs) + max(xs)) / 2 - 0.38 * r
                gy = (min(ys) + max(ys)) / 2 - 0.38 * r
                assert img.getpixel((int(gx * ppu), int(gy * ppu))) != 0, (where, m.part, 'no glint')
            else:
                assert max(bw, bh) >= HATCH_FROM, (where, m.part, 'too small to hatch')
                box = (round((min(xs) + 2) * ppu), round((min(ys) + 2) * ppu),
                       round((max(xs) - 2) * ppu), round((max(ys) - 2) * ppu))
                assert _ink_in(img, box) < 0.75, (where, m.part, 'a solid block')
            seen.add(m.reward)
        assert seen == set(range(12)), f"{subject.id} {where}: {sorted(seen)}"


@pytest.mark.parametrize('subject', _paper_params())
def test_four_grey_holds_only_the_four_levels(subject):
    sketch = desk_drawing(DAY, 'desk-salt', FULL, subject_id=subject.id)
    img = paper_image(sketch, DESK_PX, levels=4)
    assert img.mode == 'L' and img.size == (224, 280)
    hist = img.histogram()
    levels = {v for v in range(256) if hist[v]}
    # Nothing between the four levels, and paper and ink always. The desk's
    # notes print light, so it has no dark level; the tree (its pot) and the
    # washing line use all four.
    assert levels <= FOUR and {LEVEL_PAPER, LEVEL_INK} <= levels
    if subject.id in ('tree', 'washing-line'):
        assert levels == FOUR


def test_four_grey_maps_each_role_to_its_level():
    def draw(b):
        b.shade(pen.poly((10, 10), (70, 10), (70, 70), (10, 70)), 'light')
        b.shade(pen.poly((90, 10), (150, 10), (150, 70), (90, 70)), 'mid')
        b.accent(pen.poly((10, 110), (70, 110), (70, 170), (10, 170)))
        b.solid(pen.poly((90, 110), (150, 110), (150, 170), (90, 170)))
    b = SketchBuilder("t", 'paper', Rng("levels"))
    draw(b)
    img = paper_image(b.build(DayState()), 240, levels=4)
    ppu = 1.5
    at = lambda x, y: img.getpixel((round(x * ppu), round(y * ppu)))
    assert at(40, 40) == LEVEL_LIGHT
    assert at(120, 40) == LEVEL_DARK
    assert at(40, 140) == LEVEL_DARK
    assert at(120, 140) == LEVEL_INK
    assert at(80, 90) == LEVEL_PAPER
    hist = img.histogram()
    assert {v for v in range(256) if hist[v]} == FOUR


def test_two_levels_hatch_the_tones():
    """On the 1-bit panel a light tone is the fine pen at a quarter, a mid
    tone the coral fills' hatch, and neither is solid."""
    def draw(b):
        b.shade(pen.poly((10, 10), (70, 10), (70, 70), (10, 70)), 'light')
        b.shade(pen.poly((90, 10), (150, 10), (150, 70), (90, 70)), 'mid')
    b = SketchBuilder("t", 'paper', Rng("tones"))
    draw(b)
    img = one_bit(paper_image(b.build(DayState()), DESK_PX))
    ppu = DESK_PX / 160
    light = _ink_in(img, tuple(round(v * ppu) for v in (16, 16, 64, 64)))
    mid = _ink_in(img, tuple(round(v * ppu) for v in (96, 16, 144, 64)))
    assert 0.18 <= light <= 0.32, light
    assert 0.30 <= mid <= 0.45, mid
    assert light < mid


def test_a_light_fill_is_paper_in_one_bit_and_the_light_tone_in_four_grey():
    b = SketchBuilder("t", 'paper', Rng("light"))
    b.filled(pen.poly((10, 10), (70, 10), (70, 70), (10, 70)), paper='light')
    b.filled(pen.poly((90, 10), (150, 10), (150, 70), (90, 70)))
    sketch = b.build(DayState())
    img = one_bit(paper_image(sketch, DESK_PX))
    ppu = DESK_PX / 160
    light = _ink_in(img, tuple(round(v * ppu) for v in (16, 16, 64, 64)))
    mid = _ink_in(img, tuple(round(v * ppu) for v in (96, 16, 144, 64)))
    assert light == 0 and 0.30 <= mid <= 0.45, (light, mid)
    # Paper inside its ink outline.
    assert _ink_in(img, tuple(round(v * ppu) for v in (8, 8, 12, 72))) > 0.2
    grey = paper_image(sketch, 240, levels=4)
    assert grey.getpixel((60, 60)) == LEVEL_LIGHT
    assert grey.getpixel((180, 60)) == LEVEL_DARK


def test_the_writing_on_a_small_light_card_keeps_the_fine_pen():
    """The 2/3 pen keeps paper round a short detail inside a small solid
    reward; a light card is paper inside already, so its lines keep the fine
    pen however short they are."""
    when = (('reward', 0),)

    def line(card: bool):
        b = SketchBuilder("t", 'paper', Rng("card"))
        if card:
            b.filled(pen.poly((71, 95), (83, 95), (83, 103), (71, 103)), when=when, part='card',
                     paper='light')
        b.line(pen.line((74, 99), (78, 99)), when=when, key='writing', part='card',
               weight='fine')
        return b.build(DayState(rewards=1))

    assert 4 + 2 * pen.WOBBLE < HATCH_FROM
    on_card = line(True)
    card = dataclasses.replace(on_card, marks=tuple(m for m in on_card.marks
                                                    if m.weight != 'fine'))
    written = ImageChops.subtract(_ink_of(_printed(on_card, 2)), _ink_of(_printed(card, 2)))
    alone = _ink_of(_printed(line(False), 2))
    assert written.histogram()[255] == alone.histogram()[255] > 0


def _ink_of(img):
    """255 where a one-bit image or a 4-grey one is not paper."""
    return img.convert('L').point(lambda v: 0 if v == 255 else 255)


def _printed(sketch, levels: int):
    """The drawing as the panel shows it: through `one_bit` at two levels."""
    img = paper_image(sketch, DESK_PX, levels=levels)
    return one_bit(img) if levels == 2 else img


def _ring_clear(fruit, scene, *, px: float = 2.0) -> bool:
    """Whether every pixel within `px` of `fruit`'s ink (255) is paper in
    `scene` or the fruit's own ink: the paper ring round a reward."""
    box = fruit.getbbox()
    if box is None:
        return True
    pad = math.ceil(px)
    x0, y0 = max(0, box[0] - pad), max(0, box[1] - pad)
    x1, y1 = min(fruit.width, box[2] + pad), min(fruit.height, box[3] + pad)
    f, sc = fruit.load(), scene.load()
    inked = [(x, y) for y in range(y0, y1) for x in range(x0, x1) if f[x, y]]
    for y in range(y0, y1):
        for x in range(x0, x1):
            if f[x, y] or not sc[x, y]:
                continue
            if any(math.hypot(x - u, y - v) <= px for u, v in inked if abs(x - u) <= pad
                   and abs(y - v) <= pad):
                return False
    return True


def test_a_reward_keeps_a_ring_of_paper_clear_of_every_tone():
    def sketch(tones: bool):
        b = SketchBuilder("t", 'paper', Rng("ring"))
        b.filled(pen.circle(60, 100, 7), when=(('reward', 0),), paper='glint')
        b.filled(pen.circle(100, 100, 7), when=(('reward', 1),))
        if tones:
            b.shade(pen.poly((20, 60), (80, 60), (80, 140), (20, 140)), 'light')
            b.shade(pen.poly((80, 60), (140, 60), (140, 140), (80, 140)), 'mid')
        return b.build(DayState(rewards=2))

    for levels in (2, 4):
        fruit = _ink_of(_printed(sketch(False), levels))
        full = _printed(sketch(True), levels)
        assert _ring_clear(fruit, _ink_of(full)), levels
        # The tones are there, away from the fruit.
        for box in ((25, 65, 45, 85), (115, 65, 135, 85)):
            assert _ink_of(full).crop(tuple(round(v * 1.4) for v in box)).getbbox(), levels
    # And on the tree, round every fruit, in either palette.
    tree = _subject('tree')
    for where, s in _renders(tree, FULL):
        rewards = dataclasses.replace(s, marks=tuple(m for m in s.marks if m.reward is not None))
        tones = dataclasses.replace(s, marks=tuple(
            m for m in s.marks if m.role == 'shade' or m.reward is not None))
        for levels in (2, 4):
            fruit = _ink_of(_printed(rewards, levels))
            assert _ring_clear(fruit, _ink_of(_printed(tones, levels))), (where, levels)


def test_the_scenes_fine_pen_keeps_clear_of_every_reward():
    """The keep-out round a reward clips the scene's fine pen as it does the
    tones, so a crown's cups never fuse with a fruit."""
    tree = _subject('tree')
    for where, s in _renders(tree, FULL):
        rewards = dataclasses.replace(s, marks=tuple(m for m in s.marks if m.reward is not None))
        fine = dataclasses.replace(s, marks=tuple(
            m for m in s.marks if m.reward is not None or (m.role == 'line' and m.weight == 'fine')))
        assert len(fine.marks) > len(rewards.marks), where
        for levels in (2, 4):
            fruit = _ink_of(_printed(rewards, levels))
            assert _ring_clear(fruit, _ink_of(_printed(fine, levels)), px=REWARD_RING_PX), \
                (where, levels)


def test_in_four_grey_a_glinted_reward_is_ink_with_its_glint():
    sketch = desk_drawing(DAY, 'desk-salt', FULL, subject_id='tree')
    img = paper_image(sketch, DESK_PX, levels=4)
    ppu = DESK_PX / sketch.view_box[2]
    fruit = [m for m in sketch.marks if m.role == 'accent' and m.reward is not None]
    assert len(fruit) == 12 and all(m.paper == 'glint' for m in fruit)
    for m in fruit:
        pts = polyline(m.frames[0], steps=8)[0]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        r = min(max(xs) - min(xs), max(ys) - min(ys)) / 2
        glint = img.getpixel((int((cx - 0.38 * r) * ppu), int((cy - 0.38 * r) * ppu)))
        body = img.getpixel((round((cx + 0.3 * r) * ppu), round((cy + 0.3 * r) * ppu)))
        assert (glint, body) == (LEVEL_PAPER, LEVEL_INK), m.part
    # The pot stays the dark level, under the fruit.
    assert img.histogram()[LEVEL_DARK]


def test_the_trees_paper_crown_has_no_echo():
    """In ink the echo's upturned hook, the fruit and the scallops made the
    crown a face. The light and dark crowns keep it."""
    tree = _subject('tree')
    for where, sketch in _renders(tree, FULL):
        assert not any(m.part == 'echo' for m in sketch.marks), where
    light = tree.render(FULL, 'light', Rng('echo'))
    assert any(m.part == 'echo' for m in light.marks)


def test_the_desks_notes_are_light_with_a_solid_pin_and_tilt_in_turn():
    def tilt(pts) -> float:
        """The card's tilt in degrees: its top edge's, the first two points
        (the others meet the dog-ear)."""
        (x0, y0), (x1, y1) = pts[:2]
        return math.degrees(math.atan2(y1 - y0, x1 - x0))

    for where, sketch in _renders(_subject('desk'), FULL):
        notes = {}
        for m in sketch.marks:
            if m.part.startswith('note:'):
                notes.setdefault(m.reward, []).append(m)
        assert set(notes) == set(range(12)), where
        tilts = []
        for i in range(12):
            kinds = sorted((m.role, m.paper, m.weight) for m in notes[i])
            # The card and its outline, two lines of writing, the pin.
            assert kinds == [('accent', 'light', 'main'), ('line', 'auto', 'fine'),
                             ('line', 'auto', 'fine'), ('line', 'auto', 'main'),
                             ('solid', 'auto', 'main')], (where, i)
            fill = next(m for m in notes[i] if m.role == 'accent')
            tilts.append(tilt(polyline(fill.frames[0], steps=1)[0]))
        # 8–15° each, the other way from the last (the jitter moves the top
        # edge's angle by about 5° at most).
        assert all(3 < abs(t) < 20 for t in tilts), (where, tilts)
        assert all(a * b < 0 for a, b in itertools.pairwise(tilts)), (where, tilts)


def _ink_only(sketch, keep):
    """The one-bit ink (255) of the sketch's marks that `keep` keeps."""
    only = dataclasses.replace(sketch, marks=tuple(m for m in sketch.marks if keep(m)))
    return _ink_of(one_bit(paper_image(only, DESK_PX)))


def test_the_hedge_tone_starts_at_its_line_and_keeps_clear_of_the_tufts():
    for where, sketch in _renders(_subject('washing-line'), FULL):
        tone = [m for m in sketch.marks if m.role == 'shade' and m.part == 'hedge']
        edge = [m for m in sketch.marks if m.role == 'line' and m.part == 'hedge']
        assert len(tone) == 1 and len(edge) == 1, where
        tone_x = min(x for x, _ in polyline(tone[0].frames[0], steps=8)[0])
        edge_x = min(x for path in polyline(edge[0].frames[0], steps=8) for x, _ in path)
        assert tone_x >= edge_x - 2 * pen.WOBBLE, (where, tone_x, edge_x)

        tufts = _ink_only(sketch, lambda m: m.part.startswith('tuft'))
        ring = tufts.filter(ImageFilter.MaxFilter(5))           # 2px every way
        hedge = _ink_only(sketch, lambda m: m.role == 'shade' and m.part == 'hedge')
        assert not ImageChops.multiply(ring, hedge).getbbox(), where


def test_levels_must_be_two_or_four():
    b = SketchBuilder("t", 'paper', Rng("x"))
    b.line(pen.line((20, 100), (140, 100)))
    with pytest.raises(ValueError):
        paper_image(b.build(DayState()), 240, levels=3)
    assert paper_image(b.build(DayState()), MIN_WIDTH - 1, levels=4) is None


@pytest.mark.parametrize('subject', _paper_params())
def test_paper_bytes_are_deterministic(subject):
    first = desk_drawing(DAY, 'desk-salt', HALF, subject_id=subject.id)
    desk_drawing.cache_clear()
    again = desk_drawing(DAY, 'desk-salt', HALF, subject_id=subject.id)
    assert first is not again
    assert first.to_json() == again.to_json()
    for levels in (2, 4):
        assert (paper_image(first, DESK_PX, levels=levels).tobytes()
                == paper_image(again, DESK_PX, levels=levels).tobytes())


# -- the builder keeps paper and the themes apart ------------------------------

@pytest.mark.parametrize('call', [
    lambda b: b.wash(pen.circle(80, 100, 20)),
    lambda b: b.glow(pen.circle(80, 100, 20)),
    lambda b: b.ambient(1.0, (('focus',),), lambda f, c: c.line(pen.line((10, 10), (20, 10)))),
], ids=['wash', 'glow', 'ambient'])
def test_paper_refuses_the_themes_washes_glows_and_loops(call):
    with pytest.raises(ValueError, match="paper"):
        call(SketchBuilder("t", 'paper', Rng("x")))


@pytest.mark.parametrize('theme', ['light', 'dark'])
@pytest.mark.parametrize('call', [
    lambda b: b.shade(pen.circle(80, 100, 20)),
    lambda b: b.shade(pen.circle(80, 100, 20), 'mid'),
    lambda b: b.solid(pen.circle(80, 100, 20)),
    lambda b: b.line(pen.line((10, 10), (90, 10)), weight='fine'),
], ids=['light-shade', 'mid-shade', 'solid', 'fine-line'])
def test_the_themes_refuse_papers_own_marks(theme, call):
    """So a client's JSON never carries them."""
    with pytest.raises(ValueError, match="paper"):
        call(SketchBuilder("t", theme, Rng("x")))


def test_paper_marks_say_their_tone_and_pen():
    b = SketchBuilder("t", 'paper', Rng("x"))
    b.shade(pen.circle(80, 100, 20), 'mid')
    b.line(pen.line((10, 10), (90, 10)), weight='fine')
    b.line(pen.line((10, 30), (90, 30)))
    out = b.build(DayState()).to_json()
    shade, fine, main = out["marks"]
    assert shade["role"] == "shade" and shade["tone"] == "mid"
    assert fine["weight"] == "fine"
    assert "weight" not in main and "tone" not in main


def test_paper_rejects_an_unknown_tone_or_pen():
    b = SketchBuilder("t", 'paper', Rng("x"))
    with pytest.raises(ValueError):
        b.shade(pen.circle(80, 100, 20), 'dark')
    with pytest.raises(ValueError):
        b.line(pen.line((10, 10), (90, 10)), weight='bold')


# -- the seed -------------------------------------------------------------------

def test_the_desk_seed_is_one_way_and_its_own():
    salt = "f00dfeedcafe1234beadfacedeed5678"
    seed = desk_seed(salt)
    assert seed == hmac.new(salt.encode(), b"desk-drawing", hashlib.sha256).hexdigest()[:32]
    assert seed != salt and seed != drawing.share_seed(salt)


def test_the_desk_draws_the_days_subject_from_the_desk_seed():
    for day, salt in SAMPLES:
        subject = drawing.subject_for(day, salt, subjects.ROSTER)
        sketch = desk_drawing(day, salt, HALF)
        assert sketch.subject == subject.id
        rng = Rng.for_day(day, desk_seed(salt), f"subject|{subject.id}")
        assert sketch.to_json() == paper_sketch(subject, HALF, rng).to_json()


def test_a_named_subject_overrides_the_days():
    sketch = desk_drawing(DAY, 'desk-salt', HALF, subject_id='washing-line')
    assert sketch.subject == 'washing-line' and sketch.theme == 'paper'
    with pytest.raises(ValueError):
        desk_drawing(DAY, 'desk-salt', HALF, subject_id='no-such-subject')


# -- every paper subject keeps the light composition's rules -------------------

@pytest.mark.parametrize('subject', _paper_params())
def test_paper_keeps_the_geometry_rules(subject):
    """In its frame, and no line crossing another but where JOINS says, in
    every state the panel shows: test_drawing.py's checks, on paper."""
    for state in PANEL_STATES:
        for where, sketch in _renders(subject, state):
            errors = bounds_errors(sketch)
            assert not errors, (subject.id, where, state, errors[:3])
            found = crossings(sketch, joins_of(subject))
            assert not found, (subject.id, where, state, [(a, b) for a, b, _ in found[:5]])


@pytest.mark.parametrize('subject', _paper_params())
def test_every_paper_reward_keeps_its_ring_of_paper(subject):
    """No tone and none of the scene's fine pen within 2 px of a showing
    reward, in either palette, part done as well as all done (a tone may give
    way to rewards one by one): the tree's check, for every subject."""
    for where, s in (r for state in (HALF, ALL_DONE, FULL) for r in _renders(subject, state)):
        rewards = dataclasses.replace(s, marks=tuple(m for m in s.marks if m.reward is not None))
        # Printed with the rewards, as the panel prints them: their keep-out
        # exists only while they show.
        near = dataclasses.replace(s, marks=tuple(
            m for m in s.marks if m.reward is not None
            or m.role == 'shade' or (m.role == 'line' and m.weight == 'fine')))
        for levels in (2, 4):
            fruit = _ink_of(_printed(rewards, levels))
            # 2 px, the rule (decision 19 M3), not REWARD_RING_PX: a test that
            # read the constant would pass with the ring set to nothing.
            assert _ring_clear(fruit, _ink_of(_printed(near, levels)), px=2.0), \
                (subject.id, where, levels)


# The desk's cards touch at two pairs in these samples: decision 22.4 measured
# and kept them. Every other subject's rewards stay apart.
FUSED_ALLOWED = {'desk': 2}


@pytest.mark.parametrize('subject', _paper_params())
def test_paper_rewards_never_fuse(subject):
    """At twelve, no two rewards' one-bit ink within a pixel of each other."""
    fused = []
    for where, s in _renders(subject, FULL):
        inks = [_ink_only(s, lambda m, i=i: m.reward == i) for i in range(12)]
        grown = [im.filter(ImageFilter.MaxFilter(3)) for im in inks]
        fused += [(where, i, j) for i in range(12) for j in range(i + 1, 12)
                  if ImageChops.multiply(grown[i], inks[j]).getbbox()]
    assert len(fused) <= FUSED_ALLOWED.get(subject.id, 0), (subject.id, fused[:5])


def _specks(img, most: int = 4) -> set:
    """The bounding boxes of the ink components (255, 8-connected) of `most`
    pixels or fewer."""
    px = img.load()
    seen, out = set(), set()
    for y in range(img.height):
        for x in range(img.width):
            if not px[x, y] or (x, y) in seen:
                continue
            stack, pts = [(x, y)], []
            seen.add((x, y))
            while stack:
                cx, cy = stack.pop()
                pts.append((cx, cy))
                for nx in (cx - 1, cx, cx + 1):
                    for ny in (cy - 1, cy, cy + 1):
                        if (0 <= nx < img.width and 0 <= ny < img.height and px[nx, ny]
                                and (nx, ny) not in seen):
                            seen.add((nx, ny))
                            stack.append((nx, ny))
            if len(pts) <= most:
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                out.add((min(xs), min(ys), max(xs), max(ys)))
    return out


# The tree's crown shade is clipped round the fruit and leaves specks on some
# days, and the bicycle's mid tone on two (measured when this test was
# written); no other subject may.
CRUMBS_ALLOWED = {'tree': 15, 'bicycle': 2}


@pytest.mark.parametrize('subject', _paper_params())
def test_no_crumbs_where_rewards_clip_the_scene(subject):
    """A reward's keep-out leaves no speck of the scene behind it: no ink
    component of 4 px or fewer in the print that is in neither the scene
    printed alone nor the rewards printed alone."""
    crumbs = []
    for state in (HALF, FULL):
        for where, s in _renders(subject, state):
            whole = _specks(_ink_only(s, lambda m: True))
            scene = _specks(_ink_only(s, lambda m: m.reward is None))
            rewards = _specks(_ink_only(s, lambda m: m.reward is not None))
            crumbs += [(where, state.rewards, box) for box in whole - scene - rewards]
    assert len(crumbs) <= CRUMBS_ALLOWED.get(subject.id, 0), (subject.id, crumbs[:5])


# -- the eleven drawn after stop (b): what they decided -----------------------

# Tones laid out by `_kit.tone_runs` or a full SHADE_INSET: paper between them
# and every line, on every day.
CLEAR_TONES = [('seedlings', 'window'), ('seedlings', 'pot'), ('kite', 'hill'), ('tidepool', 'rock'),
               ('lighthouse', 'point'), ('lighthouse', 'tower')]


@pytest.mark.parametrize('subject_id,part', CLEAR_TONES, ids=[f'{s}-{p}' for s, p in CLEAR_TONES])
def test_these_tones_keep_paper_from_every_line(subject_id, part):
    for state in (NOTHING, NONE_DONE, FULL):
        for where, s in _renders(_subject(subject_id), state):
            tone = _ink_only(s, lambda m: m.role == 'shade' and m.part == part)
            lines = _ink_only(s, lambda m: m.role in ('line', 'solid') and m.reward is None)
            assert not ImageChops.multiply(lines.filter(ImageFilter.MaxFilter(3)), tone).getbbox(), \
                (subject_id, part, where, state)


def test_round_rewards_print_solid_with_a_glint():
    """A hatched round head reads as a button (the 17 Nov rule): the buds and
    the anemones are glinted, and neither keeps a small coral eye."""
    for subject_id, prefix in (('seedlings', 'bud:'), ('tidepool', 'anemone:')):
        for where, s in _renders(_subject(subject_id), FULL):
            fills = [m for m in s.marks if m.role == 'accent' and m.part.startswith(prefix)]
            assert len(fills) == 12 and all(m.paper == 'glint' for m in fills), (subject_id, where)


def test_the_feeders_opening_is_dark_and_holds_the_heap_when_all_is_done():
    ppu = DESK_PX / 160
    top, heap = (round(86.0 * ppu), round(97.0 * ppu)), (round(86.0 * ppu), round(103.6 * ppu))
    for state, heaped in ((NONE_DONE, False), (HALF, False), (ALL_DONE, True)):
        for where, s in _renders(_subject('feeder'), state):
            img = one_bit(paper_image(s, DESK_PX))
            assert img.getpixel(top) == 0, (where, state)
            assert (img.getpixel(heap) != 0) == heaped, (where, state)


def test_the_kites_grass_gives_way_to_the_grounded_kite():
    """With nothing planned the kite and its slack string lie in the grass, so
    the grass tone is off; the grounded kite keeps two solid quarters."""
    for where, s in _renders(_subject('kite'), NOTHING):
        assert not any(m.on and m.role == 'shade' for m in s.marks), where
        assert sum(m.on and m.role == 'solid' and m.part == 'kite' for m in s.marks) == 2, where
    for where, s in _renders(_subject('kite'), HALF):
        assert any(m.on and m.role == 'shade' and m.part == 'hill' for m in s.marks), where
        assert sum(m.on and m.role == 'solid' and m.part == 'kite' for m in s.marks) == 2, where


# -- vegpatch, tent, pond, bicycle and kitchen ------------------------------

def _marks_of(sketch, reward):
    return sorted((m.role, m.paper) for m in sketch.marks if m.reward == reward)


def _glinted(sketch) -> bool:
    fills = [m for m in sketch.marks if m.role == 'accent' and m.reward is not None]
    return len(fills) == 12 and all(m.paper == 'glint' for m in fills)


def test_the_vegpatchs_soil_is_solid_and_its_tomatoes_glinted():
    for where, sketch in _renders(_subject('vegpatch'), FULL):
        soil = [m for m in sketch.marks if m.role == 'solid' and m.part == 'soil']
        assert [m.when for m in soil] == [(('planned',),), (('nothingPlanned',),)], where
        assert [m.tone for m in sketch.marks if m.role == 'shade' and m.part == 'bed'] == ['light'], where
        assert [m.tone for m in sketch.marks if m.role == 'shade' and m.part == 'basket'] == ['mid'], where
        assert any(m.role == 'solid' and m.part == 'trowel' for m in sketch.marks), where
        assert _glinted(sketch), where


def test_the_tents_doorway_is_dark_and_stops_above_the_boots():
    tent = _subject('tent')
    for where, sketch in _renders(tent, HALF):
        door = [m for m in sketch.marks if m.role == 'solid' and m.part == 'door']
        assert [m.on for m in door] == [True, False], where
    for where, sketch in _renders(tent, FULL):
        door = [m for m in sketch.marks if m.role == 'solid' and m.part == 'door']
        assert [m.on for m in door] == [False, True], where
        boots = [m for m in sketch.marks if m.role == 'solid' and m.part == 'boots']
        assert len(boots) == 2 and all(m.on for m in boots), where
        cut = max(y for _, y in polyline(door[1].frames[0], steps=8)[0])
        tops = min(y for m in boots for _, y in polyline(m.frames[0], steps=8)[0])
        assert cut < tops, (where, cut, tops)
        assert [m.tone for m in sketch.marks if m.role == 'shade' and m.part.startswith('pine')] == ['mid', 'mid']
        assert _glinted(sketch), where


def test_the_ponds_lilies_are_paper_with_a_solid_heart():
    for where, sketch in _renders(_subject('pond'), FULL):
        for i in range(12):
            # The lily and its outline, and its heart.
            assert _marks_of(sketch, i) == [('accent', 'light'), ('line', 'auto'), ('solid', 'auto')], (where, i)
        pads = [m for m in sketch.marks if m.role == 'shade' and m.part.startswith('pad:')]
        assert len(pads) == 6 and {m.tone for m in pads} == {'mid'}, where
        # The frog sits on the largest pad when everything is done: no tone under it.
        assert [m.part for m in pads if not m.on] == ['pad:0'], where
        assert sum(1 for m in sketch.marks if m.role == 'solid' and m.part == 'reed') == 7, where


def test_the_bicycles_flowers_open_out_of_its_ivy():
    for where, sketch in _renders(_subject('bicycle'), HALF):
        cells = [m for m in sketch.marks if m.role == 'shade' and m.part == 'ivy']
        ivy = {m.reward for m in sketch.marks if m.part.startswith('flower:') and m.reward % 2}
        assert sorted(m.when[0][1] for m in cells) == sorted(ivy) == [1, 3, 5, 7, 9, 11], where
        # Half done is three rewards: the first ivy flower's cell has given way.
        assert {m.when[0][1] for m in cells if not m.on} == {1}, where
    for where, sketch in _renders(_subject('bicycle'), FULL):
        for i in range(12):
            # The flower and its outline, its heart, and in the basket's front row its stem.
            flower = [('accent', 'light'), ('line', 'auto'), ('solid', 'auto')]
            stemmed = [('accent', 'light'), ('line', 'auto'), ('line', 'auto'), ('solid', 'auto')]
            assert _marks_of(sketch, i) in (flower, stemmed), (where, i)
        assert sum(1 for m in sketch.marks if m.role == 'solid' and m.part == 'wheel') == 4, where


def test_the_kitchens_rolls_are_paper_and_its_sun_pane_clear():
    for where, sketch in _renders(_subject('kitchen'), FULL):
        for i in range(12):
            # The roll and its outline, and its score.
            assert _marks_of(sketch, i) == [('accent', 'light'), ('line', 'auto'), ('line', 'auto')], (where, i)
        assert sum(1 for m in sketch.marks if m.role == 'shade' and m.part == 'window') == 3, where
        edge = [m for m in sketch.marks if m.role == 'solid' and m.part == 'counter']
        # The towel hangs over the edge's middle piece when everything is done.
        assert [m.on for m in edge] == [True, False, True], where
        assert all(m.weight == 'fine' for m in sketch.marks if m.part == 'panel'), where


# -- the paper suns -----------------------------------------------------------

SUNS_CLEAR = ['desk', 'tree', 'washing-line', 'seedlings', 'feeder', 'bookshelf', 'kite', 'tidepool',
              'lighthouse', 'vegpatch', 'tent', 'pond', 'bicycle', 'kitchen']


@pytest.mark.parametrize('subject_id', SUNS_CLEAR)
def test_the_paper_suns_rays_stand_clear_of_its_disc(subject_id):
    """At one bit a ray touching the sun's ring makes a blot (decision 21.6):
    at most one ray in twenty does, over the samples."""
    touching = total = 0
    for where, s in _renders(_subject(subject_id), NONE_DONE):
        sun = [m for m in s.marks if m.part == 'sun' and m.on]
        ring = _ink_only(dataclasses.replace(s, marks=(sun[0],)), lambda m: True).filter(ImageFilter.MaxFilter(3))
        for ray in sun[1:]:
            total += 1
            touching += bool(ImageChops.multiply(
                ring, _ink_only(dataclasses.replace(s, marks=(ray,)), lambda m: True)).getbbox())
    assert total and touching <= total / 20, (subject_id, touching, total)
