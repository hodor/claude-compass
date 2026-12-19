"""Tests for the shipped icon set: one SVG per meaning, a metadata file
beside each, and Lucide's licence beside them.

Contract pinned here: every meaning of `meanings.yaml` that carries an icon
names a file in the flat `svg` folder that passes the file template; the
folder holds exactly those files plus one `<stem>.json` metadata file each
(keys `tags`, `aliases`, `changes` as lists and `source` as text: the word
`new`, or a Lucide file name with the commit `4efd784`); a drawing that
starts from Lucide matches that commit's shapes unless `changes` says
otherwise; icon files are named for their picture; the review icon is a
check in a circle and differs from the approved icon; `LICENSE-lucide.txt`
is Lucide's licence file at that commit, byte for byte.

Adversarial themes: a file that passes the template but is not listed, a
listed file that is missing or misspelled, a metadata file that cites a
Lucide file that does not exist at the commit, a changed drawing whose
metadata claims no change (and the reverse), two meanings that share one
drawing, an icon named for its use, a licence cut after its first section or
rewritten with other line endings, and a meaning list edited so that a
meaning lost or gained its icon.

Tests that compare against Lucide read a local clone of Lucide at commit
`4efd784` (through `git show`, so line-ending settings of the clone do not
matter) and are skipped when the clone is absent. Nothing is fetched.
"""

import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))

import iconlib  # noqa: E402

REPO_ROOT = CLI_DIR.parent.parent
ICONS_DIR = CLI_DIR / "icons"
SVG_DIR = ICONS_DIR / "svg"
LICENCE_PATH = ICONS_DIR / "LICENSE-lucide.txt"
LAUNCHER = CLI_DIR / "compass"
LUCIDE_CLONE = REPO_ROOT / ".compass" / "tmp" / "research-icon-1" / "repos" / "lucide"
LUCIDE_COMMIT = "4efd784"

ICON_WORDS = {
    "review", "view", "waiting on you", "approved", "needs changes", "note",
    "needs research", "just an idea", "done", "current", "ready",
    "waiting on another task", "intent only", "good", "bad", "resolved",
    "passed", "warning", "failed", "info", "minimize", "select",
    "open in your Markdown editor", "previous slide", "next slide", "what changed",
}
USE_NAMED_STEMS = {
    "review", "view", "waiting-on-you", "approved", "needs-changes", "note",
    "needs-research", "just-an-idea", "done", "current", "ready",
    "waiting-on-another-task", "intent-only", "good", "bad", "resolved",
    "passed", "warning", "failed",
}
METADATA_LIST_KEYS = ("tags", "aliases", "changes")

needs_lucide_clone = pytest.mark.skipif(
    not (LUCIDE_CLONE / ".git").exists(),
    reason="no local Lucide clone at the measured commit")


def load_shipped_entries():
    return iconlib.load(check_files=False)


def list_icon_entries():
    return [e for e in load_shipped_entries() if e.get("icon")]


def list_svg_files():
    return sorted(SVG_DIR.glob("*.svg")) if SVG_DIR.is_dir() else []


def collect_shapes(root):
    shapes = []
    for child in root:
        tag = child.tag.rpartition("}")[2]
        shapes.append((tag, tuple(sorted(child.attrib.items()))))
    return sorted(shapes)


def read_shapes(path):
    """The drawn shapes of an SVG as sorted (tag, attributes) pairs."""
    return collect_shapes(ElementTree.parse(path).getroot())


def read_shapes_of_text(text):
    return collect_shapes(ElementTree.fromstring(text))


def read_metadata(stem):
    path = SVG_DIR / f"{stem}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def read_shipped_licence():
    """Bytes of the shipped licence file; fails the test when it is absent."""
    assert LICENCE_PATH.is_file(), f"missing {LICENCE_PATH.name}"
    return LICENCE_PATH.read_bytes()


def read_lucide_blob(relative):
    """Bytes of a file at the Lucide commit, or None when it does not exist."""
    result = subprocess.run(
        ["git", "-C", str(LUCIDE_CLONE), "show", f"{LUCIDE_COMMIT}:{relative}"],
        capture_output=True, timeout=60)
    return result.stdout if result.returncode == 0 else None


def read_source_name(source):
    """The Lucide icon name a source string cites, or None."""
    names = re.findall(r"([a-z0-9][a-z0-9-]*)\.svg", source)
    return names[-1] if names else None


def test_meanings_with_icons_are_the_listed_twenty_six():
    """Adversarial where: an edit of `meanings.yaml` that drops a meaning's
    icon, adds an icon to a word-only meaning (confidence, read, line marks),
    or renames a word would leave the other tests green on a smaller or
    larger set; the words with an icon must be exactly the twenty-six
    meanings named here, and every word-only meaning keeps `icon: null`."""
    entries = load_shipped_entries()
    with_icon = {e["word"] for e in entries if e.get("icon")}
    assert with_icon == ICON_WORDS
    word_only = [e["id"] for e in entries if not e.get("icon")]
    assert len(word_only) == 7, word_only


def test_every_listed_icon_has_a_passing_file_and_nothing_else_is_there():
    """Adversarial where: a listed icon whose file is missing or spelled in
    another case, a file that fails the template, an SVG on disk that no
    meaning lists, and a metadata file without its drawing (or the reverse)
    each leave a meaning without its icon or ship a stray drawing."""
    entries = list_icon_entries()
    assert len(entries) == 26
    loaded = iconlib.load()
    assert len(loaded) == len(load_shipped_entries())
    listed = {e["icon"] for e in entries}
    on_disk = {p.name for p in list_svg_files()}
    assert on_disk == listed, (
        f"unlisted: {sorted(on_disk - listed)}, "
        f"missing: {sorted(listed - on_disk)}")
    failures = {}
    for name in sorted(listed):
        problems = iconlib.check_svg(SVG_DIR / name)
        if problems:
            failures[name] = problems
    assert not failures
    stems = {Path(name).stem for name in listed}
    metadata_stems = {p.stem for p in SVG_DIR.glob("*.json")}
    assert metadata_stems == stems, (
        f"metadata without a drawing: {sorted(metadata_stems - stems)}, "
        f"drawing without metadata: {sorted(stems - metadata_stems)}")
    other = [p.name for p in SVG_DIR.iterdir()
             if p.suffix not in (".svg", ".json")]
    assert not other, other


def test_icons_check_command_passes_the_shipped_folder():
    """Adversarial where: the entry point `compass icons check` must exit 0
    on the shipped folder both with no argument (it scans the folder) and
    with every file named; a folder the library accepts but the command
    rejects, or the reverse, ships a set whose own check fails. The count is
    pinned so an empty scan cannot pass."""
    files = [str(p) for p in list_svg_files()]
    assert len(files) == 26
    for label, args in (("scan", ["icons", "check"]),
                        ("named", ["icons", "check", *files])):
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert result.returncode == 0, f"{label}: {result.stdout}{result.stderr}"
        assert "26 icon files passed" in result.stdout, label


def test_icon_files_are_named_for_the_picture_not_the_use():
    """Adversarial where: a file named `approved.svg` or `needs-changes.svg`
    ties a drawing to one use and breaks when two meanings later share a
    picture; stems must be lowercase kebab-case, `.svg`, and none may equal
    the id of a meaning that names a use. (`info` names its own picture and
    is allowed.)"""
    problems = []
    for entry in list_icon_entries():
        name = entry["icon"]
        stem, extension = Path(name).stem, Path(name).suffix
        if extension != ".svg":
            problems.append(f"{entry['id']}: {name} is not an .svg file")
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", stem):
            problems.append(f"{entry['id']}: {name} is not lowercase kebab-case")
        if stem in USE_NAMED_STEMS:
            problems.append(f"{entry['id']}: {name} is named for its use")
    assert not problems, problems


def test_no_two_meanings_share_one_drawing():
    """Adversarial where: two meanings pointing at one file, or at two files
    with identical shapes, would show the same picture for different words
    and defeat the one icon per meaning rule; also an icon of zero shapes."""
    seen_files = {}
    seen_shapes = {}
    problems = []
    drawn = 0
    for entry in list_icon_entries():
        name = entry["icon"]
        if name.casefold() in seen_files:
            problems.append(
                f"{entry['id']} and {seen_files[name.casefold()]} share {name}")
        seen_files[name.casefold()] = entry["id"]
        path = SVG_DIR / name
        if not path.is_file():
            continue
        drawn += 1
        shapes = tuple(read_shapes(path))
        if not shapes:
            problems.append(f"{entry['id']}: {name} draws nothing")
        if shapes in seen_shapes:
            problems.append(
                f"{entry['id']} and {seen_shapes[shapes]} draw the same shapes")
        seen_shapes[shapes] = entry["id"]
    assert len(seen_files) == 26
    assert drawn == 26
    assert not problems, problems


def test_review_icon_is_a_check_in_a_circle_and_not_the_approved_icon():
    """Adversarial where: the review panel's icon must be the check in a
    circle, one circle and one path, and must be a different picture from
    approved; reusing the approved drawing for review makes the panel and
    the verdict read as one."""
    by_id = {e["id"]: e for e in list_icon_entries()}
    review = SVG_DIR / by_id["review"]["icon"]
    approved = SVG_DIR / by_id["approved"]["icon"]
    assert review.is_file() and approved.is_file()
    tags = sorted(tag for tag, _ in read_shapes(review))
    assert tags == ["circle", "path"], tags
    assert by_id["review"]["icon"] != by_id["approved"]["icon"]
    assert read_shapes(review) != read_shapes(approved)


def test_each_icon_has_metadata_naming_tags_aliases_changes_and_source():
    """Adversarial where: a metadata file that is missing, is not a JSON
    object, lacks one key, holds a key of the wrong type, or has a `source`
    that names neither `new` nor a Lucide file with the commit leaves the
    drawing without provenance and its licence duty unknowable."""
    problems = []
    for entry in list_icon_entries():
        stem = Path(entry["icon"]).stem
        path = SVG_DIR / f"{stem}.json"
        if not path.is_file():
            problems.append(f"{stem}: no metadata file")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            problems.append(f"{stem}: metadata is not JSON ({error})")
            continue
        if not isinstance(data, dict):
            problems.append(f"{stem}: metadata is not an object")
            continue
        for key in METADATA_LIST_KEYS:
            value = data.get(key)
            if not (isinstance(value, list)
                    and all(isinstance(item, str) for item in value)):
                problems.append(f"{stem}: {key} is not a list of text")
        source = data.get("source")
        if not isinstance(source, str) or not source.strip():
            problems.append(f"{stem}: source is missing or empty")
        elif source.strip().casefold() != "new":
            if LUCIDE_COMMIT not in source:
                problems.append(f"{stem}: source names no commit {LUCIDE_COMMIT}")
            if read_source_name(source) is None:
                problems.append(f"{stem}: source names no Lucide .svg file")
    assert not problems, problems


@needs_lucide_clone
def test_lucide_sources_exist_at_the_commit_and_changes_match_the_drawing():
    """Adversarial where: a source that cites a Lucide file absent at the
    commit (a renamed icon), a drawing edited by hand while `changes` is
    empty, a copied drawing whose `changes` claims an edit, and a `new` icon
    whose own name already exists in Lucide at the commit are each false
    provenance."""
    problems = []
    checked = 0
    for entry in list_icon_entries():
        stem = Path(entry["icon"]).stem
        path = SVG_DIR / f"{stem}.json"
        if not path.is_file():
            continue
        checked += 1
        data = read_metadata(stem)
        source = str(data.get("source", "")).strip()
        drawing = SVG_DIR / entry["icon"]
        if source.casefold() == "new":
            if read_lucide_blob(f"icons/{stem}.svg") is not None:
                problems.append(f"{stem}: marked new but Lucide has {stem}.svg")
            continue
        name = read_source_name(source)
        blob = read_lucide_blob(f"icons/{name}.svg") if name else None
        if blob is None:
            problems.append(f"{stem}: {source!r} is not a Lucide file at the commit")
            continue
        same = read_shapes_of_text(blob.decode("utf-8")) == read_shapes(drawing)
        changes = data.get("changes", [])
        if same and changes:
            problems.append(f"{stem}: copy of {name} but changes are listed")
        if not same and not changes:
            problems.append(f"{stem}: differs from {name} but lists no change")
    assert checked == 26
    assert not problems, problems


def test_licence_file_carries_the_isc_and_feather_mit_terms():
    """Adversarial where: a licence cut after the ISC part (dropping the
    Feather list and the MIT terms the derived icons need), re-saved with a
    byte-order mark, or with CRLF line endings is not Lucide's file
    unchanged; each required passage must be present and the text must be
    plain LF UTF-8."""
    data = read_shipped_licence()
    assert not data.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in data
    text = data.decode("utf-8")
    required = [
        "ISC License",
        "Lucide Icons and Contributors",
        "Permission to use, copy, modify, and/or distribute this software",
        'THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES',
        "The following Lucide icons are derived from the Feather project:",
        "The MIT License (MIT) (for the icons listed above)",
        "Cole Bemis",
        'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND',
    ]
    positions = [text.find(passage) for passage in required]
    assert -1 not in positions, [
        passage for passage, at in zip(required, positions) if at == -1]
    assert positions == sorted(positions)


@needs_lucide_clone
def test_licence_file_is_byte_equal_to_lucides_file_at_the_commit():
    """Adversarial where: a licence retyped or reflowed, a trailing newline
    added or dropped, or taken from another Lucide commit differs from the
    file the drawings were copied under; bytes must equal `LICENSE` at the
    measured commit."""
    expected = read_lucide_blob("LICENSE")
    assert expected is not None
    assert read_shipped_licence() == expected
