"""The pull-request path filter in ci.yml still covers what the client tests read.

`ci.yml`'s `changes` job skips the Windows (`desktop`) and `android` jobs on a
pull request that touches nothing they build or read. Each trigger is a regex
of paths. A client test that starts reading a file elsewhere in the repo (the
Android tests read the page's CSP, its bridge, its tokens and the app icon)
would let a pull request that breaks it skip the job and go green, until the
next push to main ran everything. These tests fail first.
"""

from __future__ import annotations

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
CI = REPO / ".github" / "workflows" / "ci.yml"


def _trigger(name: str) -> re.Pattern[str]:
    wf = yaml.safe_load(CI.read_text(encoding="utf-8"))
    run = "\n".join(str(step.get("run") or "") for step in wf["jobs"]["changes"]["steps"])
    found = re.search(rf"echo \"{name}=\$\(touches '([^']+)'\)\"", run)
    assert found, f"ci.yml's changes job sets no {name}= output from a `touches` regex"
    return re.compile(found.group(1))


def _read_outside(sources: list[pathlib.Path]) -> set[str]:
    """Repo files that `sources` name as `../<path>`, read from a top-level directory."""
    named = set()
    for source in sources:
        for path in re.findall(r'"\.\./([A-Za-z0-9_.-]+/[^"]+)"', source.read_text("utf-8")):
            if (REPO / path).is_file():
                named.add(path)
    return named


def test_the_android_trigger_lists_every_file_its_tests_read() -> None:
    trigger = _trigger("android")
    sources = list((REPO / "android" / "src").rglob("*.kt"))
    assert sources, "no Kotlin sources under android/src"
    read = _read_outside(sources)
    assert read, "the Android tests read no file outside android/ any more? check the filter"
    missing = sorted(path for path in read if not trigger.search(path))
    assert not missing, f"Android tests read {missing}, which ci.yml's android trigger skips"


def test_the_desktop_trigger_covers_what_the_client_builds_from() -> None:
    trigger = _trigger("desktop")
    sources = [
        *(REPO / "desktop").rglob("*.cs"),
        *(REPO / "desktop").rglob("*.csproj"),
    ]
    assert sources, "no C# sources under desktop/"
    missing = sorted(path for path in _read_outside(sources) if not trigger.search(path))
    assert not missing, f"the desktop client reads {missing}, which ci.yml's desktop trigger skips"


def test_the_triggers_still_match_their_own_trees() -> None:
    assert _trigger("android").search("android/app/Main.kt")
    assert _trigger("desktop").search("desktop/Smylte.Desktop/App.cs")
    assert not _trigger("android").search("backend/smylted/app.py")
    assert not _trigger("desktop").search("frontend/src/main.ts")
