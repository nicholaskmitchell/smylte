"""The desk face's type scale (smylted/display/desk.py `ROLES`), held to the
rules it was chosen by and measured on the committed fonts.

The breakage measurement is in `type_breakage.py`, beside these tests: each glyph
of A–Z, a–z and 0–9 at four pen phases, thresholded at 128 with no dither as
the panel's render is, against its own shape at 160px.
"""
from __future__ import annotations

import pytest

from smylted.display import desk

from type_breakage import DIGITS, GLYPHS, breakage

# The most of a role's glyphs that may come apart on the one-bit panel.
MAX_BREAKAGE = 0.02


def test_every_role_is_18px_or_more():
    for role in desk.ROLES.values():
        assert min(role.sizes) >= desk.MIN_PX == 18, role.name


def test_the_optical_size_rules():
    for role in desk.ROLES.values():
        for px in role.sizes:
            opsz = role.opsz(px)
            if role.family != "Newsreader":
                assert opsz is None
                continue
            if px >= desk.LARGE_FROM:
                assert opsz == 36, (role.name, px)
            else:
                # Below 40px: opsz 12 or lower, and 22px or larger unless it is
                # the digits-only 18px numeral at opsz 9.
                assert opsz <= 12, (role.name, px)
                assert px >= 22 or (role.digits_only and px == 18 and opsz == 9), \
                    (role.name, px)


def test_hanken_is_500_at_the_least_and_there_is_no_mono_or_italic():
    for role in desk.ROLES.values():
        assert role.family in ("Newsreader", "Hanken Grotesk")
        if role.family == "Hanken Grotesk":
            assert role.weight >= 500
        assert "Italic" not in role.file(role.sizes[0])


def test_the_headline_steps_through_every_size_from_72_to_28():
    assert desk.ROLES["headline"].sizes == tuple(range(72, 27, -2))
    assert desk.ROLES["date"].sizes[-1] == 52


def test_a_size_off_the_table_is_refused():
    with pytest.raises(ValueError):
        desk._font("item", 16)
    with pytest.raises(ValueError):
        desk._font("headline", 41)


def _cases():
    """Every (role, px) the face can set; the Headline at every size."""
    seen = set()
    for key, role in desk.ROLES.items():
        for px in role.sizes:
            case = (role.file(px), px, role.digits_only)
            if case not in seen:
                seen.add(case)
                yield pytest.param(key, px, id=f"{key}-{px}")


@pytest.mark.parametrize("key,px", list(_cases()))
def test_one_bit_breakage_is_at_most_2_percent(key, px):
    role = desk.ROLES[key]
    share, failed = breakage(role.file(px), px, DIGITS if role.digits_only else GLYPHS)
    assert share <= MAX_BREAKAGE, f"{role.name} {px}px: {share:.1%} ({' '.join(failed)})"
