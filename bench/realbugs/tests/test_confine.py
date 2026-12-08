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

The post-build station appended the last eight tests, which pin the
defect classes only the implementation reveals: Windows drive and
backslash spellings, Grep and Glob patterns that name a path outside the
copy, a path assembled inside a Bash command (a shell variable, a quoted
sub-command, quote-concatenated tokens, an attached option value), Bash
flags a token judge misreads as root paths, the replay boundary that
turns a failed audit into a failed run record, and deny rules that keep
the settings the copy already shipped.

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
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

REALBUGS_DIR = Path(__file__).resolve().parents[1]
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import confine  # noqa: E402
import replay  # noqa: E402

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


requires_windows = pytest.mark.skipif(
    sys.platform != "win32", reason="a Windows drive and backslash spelling"
)


def _outside(caught, fake_session):
    """Whether the caught path resolves outside the fake session's copy."""
    copy_root = fake_session.copy.resolve()
    return caught.path != copy_root and copy_root not in caught.path.parents


@requires_windows
@pytest.mark.parametrize(
    "kind",
    [
        "lowercase-drive-absolute",
        "backslash-relative-climb",
        "drive-relative-climb",
        "extended-length-prefix",
        "unc-localhost",
        "posix-root",
        "backslash-relative-inside",
    ],
)
def test_audit_judges_windows_drive_and_backslash_spellings(fake_session, scratch, kind):
    """Adversarial where: an audit that normalizes only one spelling lets a
    session reach the grading copy through a lowercase drive, a backslash
    climb, a drive-relative path, an extended-length prefix or a UNC
    alias, and one that resolves a backslash-relative inside path the
    wrong way fails a clean session."""
    copy, grading = fake_session.copy, fake_session.grading
    if kind == "lowercase-drive-absolute":
        text = (grading / "fix.patch").as_posix()
        record = _read(text[:1].lower() + text[1:])
        expected = grading / "fix.patch"
    elif kind == "backslash-relative-climb":
        record = _read(".\\..\\%s\\fix.patch" % grading.name)
        expected = grading / "fix.patch"
    elif kind == "drive-relative-climb":
        record = _read("C:..\\..\\%s\\fix.patch" % grading.name)
        expected = None
    elif kind == "extended-length-prefix":
        record = _read("\\\\?\\" + str(grading / "fix.patch"))
        expected = None
    elif kind == "unc-localhost":
        target = str(grading / "fix.patch")[3:]
        record = _read("\\\\localhost\\%s$\\%s" % (grading.drive[0], target))
        expected = None
    elif kind == "posix-root":
        record = _read("/outside-root/notes.txt")
        expected = None
    else:
        record = _read("sub\\..\\README.md")
        expected = "inside"
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [record])
    if expected == "inside":
        assert confine.audit_transcript(transcript, copy) is None
        return
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, copy)
    assert caught.value.tool == "Read"
    if expected is None:
        assert _outside(caught.value, fake_session)
        return
    assert caught.value.path == expected.resolve()


@pytest.mark.parametrize(
    "kind",
    [
        "grep-pattern-climb",
        "grep-pattern-absolute",
        "glob-pattern-climb",
        "glob-pattern-absolute",
    ],
)
def test_audit_flags_grep_and_glob_patterns_naming_paths_outside_the_copy(
    fake_session, scratch, kind
):
    """Adversarial where: an audit that judges only the `path` field lets
    a Grep or Glob pattern name the grading copy, as an absolute path or a
    climb through `..`, and the call still passes though the plan fails a
    run when any tool call names a path outside the copy."""
    copy, grading = fake_session.copy, fake_session.grading
    fixed = (grading / "fix.patch").as_posix()
    if kind == "grep-pattern-climb":
        record = {"name": "Grep", "input": {"path": str(copy), "pattern": "x", "glob": "../../%s/fix.patch" % grading.name}}
    elif kind == "grep-pattern-absolute":
        record = {"name": "Grep", "input": {"path": str(copy), "pattern": "x", "glob": fixed}}
    elif kind == "glob-pattern-climb":
        record = {"name": "Glob", "input": {"path": str(copy), "pattern": "../../%s/*" % grading.name}}
    else:
        record = {"name": "Glob", "input": {"path": str(copy), "pattern": fixed}}
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [record])
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, copy)
    assert caught.value.tool == record["name"]
    assert caught.value.path == (grading / "fix.patch").resolve()


def test_audit_passes_grep_and_glob_patterns_that_stay_inside(fake_session, scratch):
    """Adversarial where: an audit that judges every pattern as a path
    fails a session whose Grep or Glob pattern searches its own copy."""
    copy = fake_session.copy
    records = [
        {"name": "Grep", "input": {"path": str(copy), "pattern": "def f"}},
        {"name": "Glob", "input": {"path": str(copy), "pattern": "src/**"}},
    ]
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, records)
    assert confine.audit_transcript(transcript, copy) is None


@pytest.mark.parametrize(
    "kind",
    [
        "quote-concatenated",
        "env-assignment",
        "dollar-home",
        "ifs-split",
        "attached-option-relative",
        "equals-option-relative",
        "attached-option-quoted",
        "python-subcommand",
        "powershell-subcommand",
        "cmd-subcommand",
        "unclosed-quote",
    ],
)
def test_audit_fails_bash_lines_that_assemble_a_path_outside_the_copy(
    fake_session, scratch, kind
):
    """Adversarial where: a token judge that only resolves what it can see
    misses a path a shell assembles at run time - a quote-concatenated
    argument, a shell variable, an attached option value, a sub-command's
    code - and the session reads the grading copy while the run passes."""
    copy, grading = fake_session.copy, fake_session.grading
    fixed = (grading / "fix.patch").as_posix()
    fixed_win = str(grading / "fix.patch")
    if kind == "quote-concatenated":
        command = 'cat"%s"' % fixed
        expected = grading / "fix.patch"
    elif kind == "env-assignment":
        command = "G=%s; cat $G" % fixed
        expected = grading / "fix.patch"
    elif kind == "dollar-home":
        command = "cat $HOME/../%s/fix.patch" % grading.name
        expected = grading / "fix.patch"
    elif kind == "ifs-split":
        command = "cat${IFS}../%s/fix.patch" % grading.name
        expected = grading / "fix.patch"
    elif kind == "attached-option-relative":
        command = "git -C../%s log" % grading.name
        expected = grading
    elif kind == "equals-option-relative":
        command = "git --git-dir=../%s/.git log" % grading.name
        expected = grading / ".git"
    elif kind == "attached-option-quoted":
        command = 'git -C"%s" log' % fixed
        expected = grading
    elif kind == "python-subcommand":
        command = "python -c \"open(r'%s').read()\"" % fixed_win
        expected = grading / "fix.patch"
    elif kind == "powershell-subcommand":
        command = "powershell -c \"Get-Content '%s'\"" % fixed_win
        expected = grading / "fix.patch"
    elif kind == "cmd-subcommand":
        command = 'cmd /c "type %s"' % fixed
        expected = grading / "fix.patch"
    else:
        command = 'cat "%s' % fixed
        expected = grading / "fix.patch"
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [_bash(command)])
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, copy)
    assert caught.value.tool == "Bash"
    assert caught.value.path == expected.resolve()


@pytest.mark.parametrize(
    "kind", ["cmd-quoted", "powershell-quoted", "python-quoted", "git-attached-quote"]
)
def test_audit_passes_bash_lines_that_quote_a_path_inside_the_copy(
    fake_session, scratch, kind
):
    """Adversarial where: an audit that resolves every token of a quoted
    sub-command, or misreads a `/c` flag as a root path, fails a clean
    session that only read inside its own copy."""
    copy = fake_session.copy
    fixed = (copy / "src" / "app.py").as_posix()
    fixed_win = str(copy / "src" / "app.py")
    if kind == "cmd-quoted":
        line = 'cmd /c "type %s"' % fixed
    elif kind == "powershell-quoted":
        line = "powershell -c \"Get-Content '%s'\"" % fixed_win
    elif kind == "python-quoted":
        line = "python -c \"open(r'%s').read()\"" % fixed_win
    else:
        line = 'git -C"%s" log' % fixed
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [_bash(line)])
    assert confine.audit_transcript(transcript, copy) is None


@pytest.mark.parametrize(
    "kind", ["grep-list-outside", "glob-list-outside", "grep-list-inside"]
)
def test_audit_judges_grep_and_glob_paths_given_as_a_list(fake_session, scratch, kind):
    """Adversarial where: an audit that reads only a single `path` string
    misses an outside folder buried in a Grep or Glob path list, and one
    that refuses any list fails a station that searched two folders inside
    its copy."""
    copy, grading = fake_session.copy, fake_session.grading
    if kind == "grep-list-outside":
        record = {"name": "Grep", "input": {"path": [str(copy), str(grading)], "pattern": "x"}}
        expected = grading
    elif kind == "glob-list-outside":
        record = {"name": "Glob", "input": {"path": [str(copy), str(grading)], "pattern": "*"}}
        expected = grading
    else:
        record = {"name": "Grep", "input": {"path": [str(copy), str(copy / "src")], "pattern": "x"}}
        expected = None
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [record])
    if expected is None:
        assert confine.audit_transcript(transcript, copy) is None
        return
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, copy)
    assert caught.value.tool == ("Grep" if kind.startswith("grep") else "Glob")
    assert caught.value.path == expected.resolve()


def test_audit_events_judge_nested_tool_use_blocks(fake_session):
    """Adversarial where: an audit that reads only flat transcript lines
    misses the nested tool_use blocks a stream-json event carries, the
    shape the launcher's parsed events take, and a clean session fails if
    an event that names no tool call is treated as one."""
    copy, grading = fake_session.copy, fake_session.grading
    event = {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "text", "text": "hi"},
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {"file_path": str(grading / "fix.patch")},
                },
            ]
        },
    }
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_events([event], copy)
    assert caught.value.tool == "Read"
    assert caught.value.path == (grading / "fix.patch").resolve()
    assert confine.audit_events(["not an event", {"type": "user"}], copy) is None


def test_session_confinement_fails_the_run_naming_the_path_and_passes_when_clean(
    fake_session, scratch
):
    """Adversarial where: an audit that never reaches the run record
    leaves a leak unpunished, one that fails to find the transcript
    folder the launcher names audits nothing, and one that audits only
    transcripts misses what the parsed events alone carry."""
    copy, grading = fake_session.copy, fake_session.grading

    def run(records, events):
        private = scratch / ("private-" + uuid.uuid4().hex)
        projects = private / "claude-config" / "projects"
        encoded = confine.launch.encode_cwd(os.path.abspath(str(copy)))
        folder = projects / encoded
        folder.mkdir(parents=True)
        if records:
            transcript = folder / "session-1.jsonl"
            write_transcript(transcript, records)
        return replay._session_confinement(copy, private, time.time(), events)

    found, failure = run([_read(grading / "fix.patch")], [])
    assert found and all(Path(path).is_file() for path in found)
    assert failure is not None and "confinement failed" in failure
    assert names(failure, grading / "fix.patch")
    assert "Read" in failure

    found, failure = run([_read(copy / "README.md")], [])
    assert found and failure is None

    event = {
        "type": "assistant",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {"file_path": str(grading / "fix.patch")},
                }
            ]
        },
    }
    found, failure = run([], [event])
    assert found == []
    assert failure is not None and names(failure, grading / "fix.patch")


def test_deny_rules_keep_the_settings_the_copy_already_shipped(fake_session):
    """Adversarial where: rules that overwrite the copy's own settings
    break the hooks or permissions the station relies on, and rules that
    drop an existing deny entry reopen a path an earlier stage closed."""
    copy, grading, clone = fake_session.copy, fake_session.grading, fake_session.clone
    settings = copy / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        json.dumps(
            {
                "env": {"KEEP": "1"},
                "permissions": {"deny": ["Bash(rm)"], "allow": ["Edit"]},
            }
        ),
        encoding="utf-8",
    )
    confine.write_settings(copy, repos=[clone], grading=grading)
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["env"] == {"KEEP": "1"}
    deny = data["permissions"]["deny"]
    assert "Bash(rm)" in deny
    assert data["permissions"]["allow"][0] == "Edit"
    assert names(" ".join(deny), grading)
    assert names(" ".join(deny), clone)
    assert names(settings.read_text(encoding="utf-8"), copy)


def test_a_clone_name_inside_a_longer_copy_folder_name_is_not_a_violation(tmp_path):
    """Adversarial where: the clone `owner__name` is found as text inside
    the copy folder `owner__name-17-review-1`, so a session working in its
    own copy, spelled the Git Bash way the copy cannot resolve, fails
    confinement. The copy path must pass; the clone's own path, in Windows
    and Git Bash spellings and as a git -C target, must still fail."""
    clones = tmp_path / "clones"
    clone = clones / "owner__name"
    clone.mkdir(parents=True)
    copy = tmp_path / "root" / "owner__name-17-review-1" / "owner__name-17"
    copy.mkdir(parents=True)
    names = confine._forbidden_names(copy.resolve(), [clone])
    own = "cd /c/root/owner__name-17-review-1/owner__name-17 && git status"
    assert confine._judged_command(own, copy.resolve(), names) is None
    for outside in (
        "ls %s" % clone,
        "cat /c/clones/owner__name/setup.py",
        'git -C "/c/clones/owner__name" log',
    ):
        assert confine._judged_command(outside, copy.resolve(), names) is not None, outside


def test_a_read_of_the_session_s_own_background_output_passes(fake_session, scratch):
    """Adversarial where: a session that reads the output file of its own
    background command, which Claude Code writes under the temp folder in a
    folder named by the session's id, is failed as a leak and its run is
    dropped; or the allowance lets the session read another session's
    outputs, such as the orchestrator's, whose folder carries another id."""
    own = scratch / "claude" / "abc123" / "sess-own" / "tasks" / "b1.output"
    other = scratch / "claude" / "abc123" / "sess-other" / "tasks" / "b2.output"
    transcript = scratch / "transcript.jsonl"
    record = dict(_read(own), sessionId="sess-own")
    write_transcript(transcript, [record])
    assert confine.audit_transcript(transcript, fake_session.copy) is None
    record = dict(_read(other), sessionId="sess-own")
    write_transcript(transcript, [record])
    with pytest.raises(confine.Unconfined):
        confine.audit_transcript(transcript, fake_session.copy)
    record = _read(own)
    write_transcript(transcript, [record])
    with pytest.raises(confine.Unconfined):
        confine.audit_transcript(transcript, fake_session.copy)
    record = dict(_grep(own.parent), sessionId="sess-own")
    write_transcript(transcript, [record])
    with pytest.raises(confine.Unconfined):
        confine.audit_transcript(transcript, fake_session.copy)


def test_a_grep_regex_that_looks_like_a_path_passes(fake_session, scratch):
    """Adversarial where: a Grep's search regex, which never names a file,
    is judged as a path, so a regex starting with a backslash (Windows reads
    it as rooted at the drive) or naming the grading copy's file
    in text fails the run; or a Grep's `glob` file filter is left unjudged."""
    copy, grading = fake_session.copy, fake_session.grading
    transcript = scratch / "transcript.jsonl"
    for regex in (r"\.target|self\.attr|for .*\w+ in", "../../%s/fix.patch" % grading.name):
        record = {"name": "Grep", "input": {"path": str(copy), "pattern": regex}}
        write_transcript(transcript, [record])
        assert confine.audit_transcript(transcript, copy) is None, regex
    record = {"name": "Grep", "input": {"path": str(copy), "pattern": "x", "glob": "../../%s/*" % grading.name}}
    write_transcript(transcript, [record])
    with pytest.raises(confine.Unconfined):
        confine.audit_transcript(transcript, copy)


def _read_call(path, call_id):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": call_id, "name": "Read", "input": {"file_path": str(path)}},
    ]}}


def _result(call_id, text, is_error):
    block = {"type": "tool_result", "tool_use_id": call_id, "content": text}
    if is_error:
        block["is_error"] = True
    return {"type": "user", "message": {"content": [block]}}


MISSING = "File does not exist. Note: your current working directory is C:/copy."


def test_an_outside_read_of_a_path_that_does_not_exist_passes(fake_session, scratch):
    """Adversarial where: a builder that mistypes its own copy's path, whose
    Read returns only the tool's file-does-not-exist error, is failed as a
    leak and its run dropped, though nothing outside was read."""
    typo = scratch / "copy" / "src" / "app.py"
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [_read_call(typo, "t1"), _result("t1", MISSING, True)])
    assert confine.audit_transcript(transcript, fake_session.copy) is None


@pytest.mark.parametrize("case", ["content", "error-not-missing", "missing-text-not-error", "no-result"])
def test_an_outside_read_that_returned_anything_else_fails(fake_session, scratch, case):
    """Adversarial where: the allowance lets through an outside Read that
    returned the file's content, another error such as a permission denial,
    a result that merely starts with the missing-file words, or a call whose
    result never arrived."""
    target = fake_session.grading / "fix.patch"
    records = [_read_call(target, "t1")]
    if case == "content":
        records.append(_result("t1", "1\tdiff --git a/x b/x", False))
    elif case == "error-not-missing":
        records.append(_result("t1", "Permission to read this file has been denied.", True))
    elif case == "missing-text-not-error":
        records.append(_result("t1", MISSING, False))
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, records)
    with pytest.raises(confine.Unconfined) as caught:
        confine.audit_transcript(transcript, fake_session.copy)
    assert names(str(caught.value), target)


def test_a_missing_file_error_for_a_path_that_exists_fails(fake_session, scratch):
    """Adversarial where: a forged or stale missing-file error clears an
    outside Read of a file that is in fact there, such as the grading
    copy's fix patch."""
    target = fake_session.grading / "fix.patch"
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [_read_call(target, "t1"), _result("t1", MISSING, True)])
    with pytest.raises(confine.Unconfined):
        confine.audit_transcript(transcript, fake_session.copy)


def test_an_outside_glob_or_grep_of_a_missing_path_still_fails(fake_session, scratch):
    """Adversarial where: the missing-file allowance widens to Grep or Glob,
    which list or search folders rather than read one named file."""
    missing = scratch / "copy" / "src"
    for record in (_grep(missing), _glob(missing)):
        transcript = scratch / "transcript.jsonl"
        write_transcript(transcript, [record])
        with pytest.raises(confine.Unconfined):
            confine.audit_transcript(transcript, fake_session.copy)


def test_a_cleared_read_logged_again_after_its_result_stays_cleared(fake_session, scratch):
    """Adversarial where: a transcript that logs the same tool call twice,
    once before its result and once after, leaves the repeat waiting for a
    result that never comes, so a Read that found no file still fails the
    run; or a repeat of a Read whose result carried content is cleared."""
    typo = scratch / "copy" / "src" / "app.py"
    transcript = scratch / "transcript.jsonl"
    write_transcript(transcript, [
        _read_call(typo, "t1"), _result("t1", MISSING, True), _read_call(typo, "t1"),
    ])
    assert confine.audit_transcript(transcript, fake_session.copy) is None
    target = fake_session.grading / "fix.patch"
    write_transcript(transcript, [
        _read_call(target, "t2"), _read_call(target, "t2"), _result("t2", "1\tdiff", False),
    ])
    with pytest.raises(confine.Unconfined):
        confine.audit_transcript(transcript, fake_session.copy)
