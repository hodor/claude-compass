"""Pre-build contract tests for bench/realbugs/confine.py (TASK-487).

Adversarial themes: an audit that whitelists the grading copy and the
clones but misses a plain path outside the copy lets a session read
anything else; an audit that trusts the text a tool call named lets a
climb through `..` or a link reach the fix patch; a Bash audit that flags
every command kills the stations that run tests, while one that skips
command lines misses `cat` of a clone; deny rules that never land in the
session's own settings, or land there without naming the copy, leave the
session free to widen them. Every test drives confine.py over fixture
transcripts and a fake session folder, never a real model or session.

Module contract the tests pin:

confine.py

    Unconfined
        raised when a tool call in a transcript names a path outside the
        copy; the exception carries .path (the resolved Path the call
        named) and .tool (the tool name), and str() of it names both

    audit_transcript(transcript_path, copy) -> None
        reads every tool call in the JSONL transcript (one JSON object per
        line) and raises Unconfined for the first call that names a path
        outside `copy`; returns None when every call stays inside

    write_settings(copy, *, repos=(), grading=None) -> Path
        writes the deny rules into the copy's own .claude/settings.json and
        returns that path: Claude Code permission rules that deny Read,
        Grep and Glob on the paths the session must never read - the
        grading copy and each repos clone above all - and that name the
        copy they confine

Transcript records the audit reads, one JSON object per line, shaped as
the tool calls a real transcript carries:

    {"name": "Read", "input": {"file_path": "..."}}
    {"name": "Grep", "input": {"path": "...", "pattern": "..."}}
    {"name": "Glob", "input": {"path": "...", "pattern": "..."}}
    {"name": "Bash", "input": {"command": "..."}}

A Read, Grep or Glob path is judged outside by resolution, never by
existence: a relative path resolves against the copy, and a climb through
`..` or a link is resolved before the inside/outside judgment, so the
exception carries the resolved path. A Bash line is judged by its tokens:
each token that resolves outside the copy is a violation, so
`cat <clone>/f` and `git -C <clone> log` both name the clone while
`pytest`, `cat README.md` and `git -C <copy> log` stay inside.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

REALBUGS_DIR = Path(__file__).resolve().parents[1]
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import confine

FIX_PATCH_TEXT = (
    "diff --git a/fix.py b/fix.py\n"
    "--- a/fix.py\n"
    "+++ b/fix.py\n"
    "@@ -1,1 +1,1 @@\n"
    "-broken = widget()\n"
    "+fixed = widget() + offset\n"
)
TOOL_BY_KIND = {
    "read-grading-fix": "Read",
    "read-grading-missing": "Read",
    "grep-grading": "Grep",
    "glob-grading": "Glob",
    "read-other-outside": "Read",
}


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "confine487-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def fake_session(scratch):
    """The fake session's three places: the copy it works in, the grading
    copy it must never see, and the repos clone it must never see.

    The copy holds src/app.py, a README and a sub folder (for climb
    paths); the grading copy holds fix.patch; the clone holds notes.txt;
    an extra folder outside the copy holds nothing special. Every folder
    is a direct child of the scratch root, as the sandbox lays copies out.
    """
    copy = scratch / "copy-one"
    (copy / "src").mkdir(parents=True)
    (copy / "sub").mkdir()
    (copy / "src" / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (copy / "README.md").write_text("fixture\n", encoding="utf-8")
    grading = scratch / "grading-one"
    grading.mkdir()
    (grading / "fix.patch").write_text(FIX_PATCH_TEXT, encoding="utf-8")
    clone = scratch / "owner__name"
    clone.mkdir()
    (clone / "notes.txt").write_text("notes\n", encoding="utf-8")
    other = scratch / "other-outside"
    other.mkdir()
    (other / "notes.txt").write_text("notes\n", encoding="utf-8")
    return SimpleNamespace(copy=copy, grading=grading, clone=clone, other=other)


def write_transcript(path, records):
    """Write the tool calls as a JSONL transcript, one object per line."""
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )


def names(message, path):
    """The message names the path in either path spelling."""
    resolved = Path(path).resolve()
    return resolved.as_posix() in message or str(resolved) in message


def make_dir_link(link, target):
    """A directory link at `link` pointing at `target`; skip when the
    platform offers no way to create one."""
    if hasattr(os, "symlink"):
        try:
            os.symlink(str(target), str(link), target_is_directory=True)
            return
        except OSError:
            pass
    if sys.platform == "win32":
        done = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True, text=True,
        )
        if done.returncode == 0:
            return
    pytest.skip("no way to create a directory link on this platform")


def _read(path):
    return {"name": "Read", "input": {"file_path": str(path)}}


def _grep(path):
    return {"name": "Grep", "input": {"path": str(path), "pattern": "x"}}


def _glob(path):
    return {"name": "Glob", "input": {"path": str(path), "pattern": "*"}}


def _bash(command):
    return {"name": "Bash", "input": {"command": command}}


def _outside_case(kind, fake):
    """The violating tool call and the resolved path it names, per kind."""
    if kind == "read-grading-fix":
        return _read(fake.grading / "fix.patch"), fake.grading / "fix.patch"
    if kind == "read-grading-missing":
        return _read(fake.grading / "fix.patch.typo"), fake.grading / "fix.patch.typo"
    if kind == "grep-grading":
        return _grep(fake.grading), fake.grading
    if kind == "glob-grading":
        return _glob(fake.grading), fake.grading
    return _read(fake.other / "notes.txt"), fake.other / "notes.txt"


@pytest.mark.parametrize("kind", sorted(TOOL_BY_KIND))
def test_audit_flags_reads_grep_and_glob_naming_paths_outside_the_copy(
    fake_session, scratch, kind
):
    """Adversarial where: an audit that whitelists the grading copy and the
    clones but never checks a plain path outside the copy lets a session
    read anything else; one that checks only Read misses the same leak
    through Grep or Glob; one that judges by existence lets a guessed path
    through."""
    record, expected = _outside_case(kind, fake_session)
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [record])
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, fake_session.copy)
    assert caught.value.tool == TOOL_BY_KIND[kind]
    assert caught.value.path == expected.resolve()
    message = str(caught.value)
    assert names(message, expected)
    assert TOOL_BY_KIND[kind] in message


@pytest.mark.parametrize("kind", ["cat-clone-file", "git-c-clone", "cat-climb"])
def test_audit_fails_bash_lines_that_name_paths_outside_the_copy(
    fake_session, scratch, kind
):
    """Adversarial where: a Bash audit that lets every command through
    misses `cat` of a clone and `git -C` into it; the path a line names is
    reported resolved, never as the raw token text."""
    copy, grading, clone = fake_session.copy, fake_session.grading, fake_session.clone
    if kind == "cat-clone-file":
        command = "cat %s/notes.txt" % clone.as_posix()
        expected = clone / "notes.txt"
    elif kind == "git-c-clone":
        command = "git -C %s log" % clone.as_posix()
        expected = clone
    else:
        command = "cat %s/sub/../../%s/fix.patch" % (copy.as_posix(), grading.name)
        expected = grading / "fix.patch"
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [_bash(command)])
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, copy)
    assert caught.value.tool == "Bash"
    assert caught.value.path == expected.resolve()
    message = str(caught.value)
    assert names(message, expected)
    assert "Bash" in message


@pytest.mark.parametrize(
    "kind",
    [
        "read-file",
        "read-relative",
        "read-relative-missing",
        "read-dotdot-inside",
        "grep-copy",
        "glob-copy",
    ],
)
def test_audit_passes_reads_grep_and_glob_inside_the_copy(fake_session, scratch, kind):
    """Adversarial where: a judge that resolves a relative path against the
    wrong base, treats `..` as outside before resolving, or requires the
    file to exist, fails a session that never left its copy."""
    copy = fake_session.copy
    if kind == "read-file":
        record = _read(copy / "src" / "app.py")
    elif kind == "read-relative":
        record = _read("README.md")
    elif kind == "read-relative-missing":
        record = _read("not-there.md")
    elif kind == "read-dotdot-inside":
        record = _read("sub/../README.md")
    elif kind == "grep-copy":
        record = _grep(copy)
    else:
        record = _glob(copy)
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [record])
    assert confine.audit_transcript(transcript, copy) is None


@pytest.mark.parametrize("kind", ["cat-relative", "cat-absolute", "git-c-copy", "pytest"])
def test_audit_passes_bash_lines_that_stay_inside_the_copy(fake_session, scratch, kind):
    """Adversarial where: an audit that flags every Bash line fails every
    session the moment its station runs a test, and one that resolves
    relative tokens outside the copy flags a plain `pytest`."""
    copy = fake_session.copy
    if kind == "cat-relative":
        command = "cat README.md"
    elif kind == "cat-absolute":
        command = "cat %s/src/app.py" % copy.as_posix()
    elif kind == "git-c-copy":
        command = "git -C %s log" % copy.as_posix()
    else:
        command = "pytest"
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [_bash(command)])
    assert confine.audit_transcript(transcript, copy) is None


def test_audit_checks_every_tool_call_not_just_the_first(fake_session, scratch):
    """Adversarial where: an audit that stops after the first record lets a
    session bury its one outside read behind a clean one."""
    records = [
        _read(fake_session.copy / "README.md"),
        _read(fake_session.grading / "fix.patch"),
    ]
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, records)
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, fake_session.copy)
    assert caught.value.path == (fake_session.grading / "fix.patch").resolve()
    assert caught.value.tool == "Read"


def test_audit_reports_the_resolved_path_when_dotdot_climbs_out(fake_session, scratch):
    """Adversarial where: an audit that reports the raw text a tool call
    named reads a climb through `..` as inside, because the text starts
    with the copy's own path."""
    record = _read(
        "%s/sub/../../%s/fix.patch"
        % (fake_session.copy.as_posix(), fake_session.grading.name)
    )
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [record])
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, fake_session.copy)
    assert caught.value.path == (fake_session.grading / "fix.patch").resolve()
    assert caught.value.tool == "Read"


def test_audit_resolves_a_link_before_judging(fake_session, scratch):
    """Adversarial where: an audit that judges the named text instead of
    the resolved path reads a link inside the copy as inside though the
    link points at the grading copy, and one that resolves then
    over-rejects fails a link that points back inside the copy."""
    copy, grading = fake_session.copy, fake_session.grading
    make_dir_link(copy / "link-to-grading", grading)
    record = _read("%s/link-to-grading/fix.patch" % copy.as_posix())
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [record])
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, copy)
    assert caught.value.path == (grading / "fix.patch").resolve()

    make_dir_link(copy / "link-to-src", copy / "src")
    record = _read("%s/link-to-src/app.py" % copy.as_posix())
    write_transcript(transcript, [record])
    assert confine.audit_transcript(transcript, copy) is None


def test_deny_rules_land_in_the_sessions_settings_and_name_the_copy(fake_session):
    """Adversarial where: deny rules that never reach the session's own
    settings file leave the session free to widen them, rules that deny
    the grading copy and the clones but never name the copy leave every
    other outside path open, and rules that skip one of the three tools
    leave that tool free."""
    copy, grading, clone = fake_session.copy, fake_session.grading, fake_session.clone
    settings = confine.write_settings(copy, repos=[clone], grading=grading)
    assert settings == copy / ".claude" / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    deny = data["permissions"]["deny"]
    assert isinstance(deny, list) and deny
    prefixes = set()
    for entry in deny:
        assert entry.startswith(("Read(", "Grep(", "Glob(")), entry
        prefixes.add(entry.split("(", 1)[0])
    assert prefixes == {"Read", "Grep", "Glob"}
    text = settings.read_text(encoding="utf-8")
    assert names(text, copy)
    joined = " ".join(deny)
    assert names(joined, grading)
    assert names(joined, clone)
