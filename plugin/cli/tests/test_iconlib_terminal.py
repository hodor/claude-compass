"""Tests for the terminal place of the icon set: `iconlib.mark`, the status
column of `compass doctor`, and `compass icons probe`.

Contract pinned here (TASK-616):

- `iconlib.mark(meaning, stream)` returns the meaning's terminal character
  only when `stream` is a terminal (`isatty()` is true) and its `encoding` is
  UTF-8; in every other case it returns the meaning's plain fallback. The
  characters are passed U+2713, failed U+2717, warning `!`, info `i`; the
  fallbacks are `+`, `x`, `!`, `i`. The mark is one character and carries no
  colour code, so `NO_COLOR` has nothing to strip and does not remove it.
- `compass doctor` prints a mark before its status word (OK is passed, WARN
  is warning, FAIL is failed) when its output goes to a terminal in UTF-8.
  Everywhere else the text is exactly what doctor printed before: status
  words padded to 8 columns, no mark. `--json` output never carries a mark.
  No output line carries a mark without its word.
- `compass icons probe` prints every candidate character between two bars,
  one line per candidate, so a host can be checked by eye.

A person's terminal is faked with a text stream whose `isatty()` is true and
whose `encoding` is a real codec, so a mark the encoding cannot hold is
visible in the bytes the stream received.

Adversarial themes: a mark gated on the process's own stdout instead of the
stream given, a gate that reads the encoding name case-sensitively or by
substring, a mark that leaks into a pipe or a legacy code page, a stream with
no `isatty`, no `encoding` or a closed handle, a mark that drops under
`NO_COLOR` or when `TERM` is unset (Windows Terminal sets none), a colour
code in a marked row, a mark that shifts the check column, a mark that
replaces its word, a mark that reaches `--json`, and a probe that crashes on a
code page lacking the candidates.
"""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))
sys.path.insert(0, str(CLI_DIR / "tests"))

import iconlib  # noqa: E402
from commands import doctor  # noqa: E402
from commands import icons  # noqa: E402
from test_doctor import (  # noqa: E402
    build_complete_install, make_project, with_env, with_project_env,
)

LAUNCHER = CLI_DIR / "compass"

PASSED = "\u2713"
FAILED = "\u2717"
CHARACTERS = {"passed": PASSED, "failed": FAILED, "warning": "!", "info": "i"}
FALLBACKS = {"passed": "+", "failed": "x", "warning": "!", "info": "i"}
PROBE_CANDIDATES = {
    "passed": PASSED, "failed": FAILED, "warning": "!", "info": "i",
    "warning sign": "\u26a0", "info sign": "\u2139", "heavy check": "\u2714",
}
MARK_FOR_WORD = {"OK": PASSED, "WARN": "!", "FAIL": FAILED}

STATUS_ROW = re.compile(r"^(?P<mark>[^\sA-Za-z]?)\s*(?P<word>OK|WARN|FAIL)(?=\s)")
PLAIN_STATUS_ROW = re.compile(r"^(?:OK {6}|WARN {4}|FAIL {4})(?=\S)")
ANY_MARK = re.compile(r"^(?:[\u2713\u2717]|[+x!i])\s*(?=(?:OK|WARN|FAIL)\s)")


class TtyBytes(io.BytesIO):
    """A byte buffer that answers `isatty()` with a chosen value."""

    def __init__(self, tty):
        super().__init__()
        self.tty = tty

    def isatty(self):
        if self.closed:
            raise ValueError("I/O operation on closed file")
        return self.tty


def open_stream(encoding, tty=True):
    """A text stream over bytes: a real codec, a chosen `isatty()`, and an
    escape for a character the codec cannot hold."""
    return io.TextIOWrapper(
        TtyBytes(tty), encoding=encoding, errors="backslashreplace", newline="\n")


def read_stream(stream):
    """The text the stream received, decoded with the stream's own codec."""
    stream.flush()
    return stream.buffer.getvalue().decode(stream.encoding)


class TtyWithoutEncoding(io.StringIO):
    """A terminal-like stream whose `encoding` is None."""

    def isatty(self):
        return True


class TtyWithoutEncodingAttribute:
    """A terminal-like writer with `isatty()` but no `encoding` attribute."""

    def write(self, text):
        return len(text)

    def isatty(self):
        return True


class WriterWithNoTerminalApi:
    """A writer with neither `isatty` nor `encoding`."""

    def write(self, text):
        return len(text)


class IsattyRaises(io.StringIO):
    """A stream whose `isatty()` raises, as a detached handle can."""

    @property
    def encoding(self):
        return "utf-8"

    def isatty(self):
        raise OSError("not a terminal handle")


def open_closed_stream():
    stream = open_stream("utf-8", tty=True)
    stream.close()
    return stream


def fallback_rows():
    """Streams that are not a person's UTF-8 terminal, each by name."""
    return {
        "piped utf-8": lambda: open_stream("utf-8", tty=False),
        "terminal cp1252": lambda: open_stream("cp1252"),
        "terminal cp437": lambda: open_stream("cp437"),
        "terminal ascii": lambda: open_stream("ascii"),
        "terminal latin-1": lambda: open_stream("latin-1"),
        "terminal utf-16": lambda: open_stream("utf-16"),
        "terminal with encoding None": lambda: TtyWithoutEncoding(),
        "terminal with no encoding attribute": lambda: TtyWithoutEncodingAttribute(),
        "writer with no terminal api": lambda: WriterWithNoTerminalApi(),
        "isatty raises": lambda: IsattyRaises(),
        "closed utf-8 terminal": open_closed_stream,
        "no stream at all": lambda: None,
    }


def test_mark_gives_the_character_to_a_utf8_terminal(monkeypatch):
    """Adversarial where: the gate compares the encoding name with `==
    "utf-8"` and so refuses the spellings a host reports (`UTF-8`, `utf8`,
    `UTF8`), or maps one meaning to another's character. Rows: each spelling
    of UTF-8 against each of the four meanings, all on a terminal."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    problems = []
    for encoding in ("utf-8", "UTF-8", "utf8", "UTF8"):
        for meaning, expected in CHARACTERS.items():
            got = iconlib.mark(meaning, open_stream(encoding))
            if got != expected:
                problems.append(f"{encoding!r} {meaning}: expected {expected!r}, got {got!r}")
    assert not problems, "\n".join(problems)


def test_mark_gives_the_plain_fallback_to_every_other_stream(monkeypatch):
    """Adversarial where: the mark reaches a pipe, a legacy code page, a
    stream with no encoding, or a handle that has no `isatty`, no `encoding`
    or is closed (the checks raise or are skipped), so an agent or an old
    console receives a symbol it cannot read. Rows: a pipe in UTF-8; ASCII,
    cp1252, cp437, latin-1 and UTF-16 terminals; a terminal with `encoding`
    None; writers lacking `isatty` or `encoding`; `isatty` raising; a closed
    handle; no stream."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    problems = []
    for name, make_stream in fallback_rows().items():
        for meaning, expected in FALLBACKS.items():
            try:
                got = iconlib.mark(meaning, make_stream())
            except Exception as error:
                problems.append(f"{name} {meaning}: raised {error!r}")
                continue
            if got != expected:
                problems.append(f"{name} {meaning}: expected {expected!r}, got {got!r}")
    assert not problems, "\n".join(problems)


def test_mark_judges_the_stream_it_is_given_not_standard_output(monkeypatch):
    """Adversarial where: the gate asks `sys.stdout` instead of the stream
    argument, so a UTF-8 terminal handed in while stdout is piped gets the
    fallback, and a pipe handed in while stdout is a terminal gets the
    symbol. Rows: terminal argument under a piped stdout; piped argument
    under a UTF-8 terminal stdout."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    problems = []
    with redirect_stdout(open_stream("utf-8", tty=False)):
        got = iconlib.mark("passed", open_stream("utf-8", tty=True))
        if got != PASSED:
            problems.append(f"terminal argument under piped stdout: {got!r}")
    with redirect_stdout(open_stream("utf-8", tty=True)):
        got = iconlib.mark("passed", open_stream("utf-8", tty=False))
        if got != "+":
            problems.append(f"piped argument under terminal stdout: {got!r}")
    assert not problems, "\n".join(problems)


def test_mark_is_one_character_and_survives_no_color(monkeypatch):
    """Adversarial where: `NO_COLOR` is read as "plain output" and drops the
    mark (the mark is a character, not a colour), or the mark is wrapped in a
    colour code that `NO_COLOR` was meant to remove. Rows: `NO_COLOR` unset,
    set empty, set to 1, set to a word; each must return exactly U+2713 for a
    UTF-8 terminal."""
    problems = []
    for value in (None, "", "1", "anything"):
        if value is None:
            monkeypatch.delenv("NO_COLOR", raising=False)
        else:
            monkeypatch.setenv("NO_COLOR", value)
        got = iconlib.mark("passed", open_stream("utf-8"))
        if got != PASSED:
            problems.append(f"NO_COLOR={value!r}: expected {PASSED!r}, got {got!r}")
    assert not problems, "\n".join(problems)


def build_plain_doctor_text(payload):
    """The text doctor printed before marks existed, rebuilt from its JSON
    rows: a header, one row per check with the status padded to 8 columns and
    the check padded to the longest name plus 2, then a blank line, `fixes:`
    and one indented line per row that has a fix."""
    rows = payload["checks"]
    width = max(len(row["check"]) for row in rows) + 2
    lines = [f"{'status':<8}{'check':<{width}}detail"]
    lines += [f"{row['status']:<8}{row['check']:<{width}}{row['detail']}" for row in rows]
    fixes = [f"  {row['check']}: {row['fix']}" for row in rows if row.get("fix")]
    if fixes:
        lines += ["", "fixes:", *fixes]
    return "\n".join(lines) + "\n"


@contextmanager
def collecting(problems, name):
    """Run one row of a table: an assertion that fails is recorded under the
    row's name and the next row still runs."""
    try:
        yield
    except AssertionError as error:
        problems.append(f"{name}: {str(error)[:400]}")


def list_status_rows(text):
    """The (mark, word) of every line that carries a doctor status word."""
    rows = []
    for line in text.split("\n"):
        found = STATUS_ROW.match(line)
        if found:
            rows.append((found.group("mark"), found.group("word")))
    return rows


def drop_mark(line):
    """The line without a leading mark that stands before a status word."""
    return ANY_MARK.sub("", line)


def split_tokens(text):
    """Each line as its whitespace-separated words, so a column shift is not
    a difference."""
    return [line.split() for line in text.split("\n")]


class DoctorFixture(unittest.TestCase):
    """A complete install with its plugin.yaml removed, so one run holds OK,
    WARN and FAIL rows and exits 1."""

    def setUp(self):
        self.project = make_project(self)
        with_project_env(self, self.project)
        build_complete_install(self.project)
        (self.project / ".compass" / "meta" / "plugin.yaml").unlink()
        self.addCleanup(restore_env, "NO_COLOR", os.environ.get("NO_COLOR"))
        self.addCleanup(restore_env, "TERM", os.environ.get("TERM"))
        os.environ.pop("NO_COLOR", None)
        with_env(self, "TERM", "xterm-256color")

    def run_doctor_on(self, stream, args=()):
        with redirect_stdout(stream):
            code = doctor.run(list(args))
        stream.flush()
        if isinstance(stream, io.StringIO):
            return code, stream.getvalue()
        return code, read_stream(stream)

    def read_plain(self, args=()):
        return self.run_doctor_on(io.StringIO(), args)

    def read_names(self):
        """The check names in doctor's own order, from `--json`."""
        _, out = self.read_plain(["--json"])
        return [row["check"] for row in json.loads(out)["checks"]]


def restore_env(name, value):
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


class DoctorTerminalRowTests(DoctorFixture):
    def test_a_utf8_terminal_shows_each_status_word_after_its_mark(self):
        """Adversarial where: marks are mapped to the wrong word (OK given
        the failed cross), a mark is printed without its word or in place of
        it, or a row keeps no mark at all. The fixture holds OK, WARN and FAIL
        rows; every row line must read mark, then its own word, and no mark
        character may stand elsewhere in the text."""
        _, plain = self.read_plain()
        self.assertEqual({word for _, word in list_status_rows(plain)},
                         {"OK", "WARN", "FAIL"}, "fixture lacks one status")
        stream = open_stream("utf-8")
        _, text = self.run_doctor_on(stream)
        rows = list_status_rows(text)
        wrong = [(mark, word) for mark, word in rows if mark != MARK_FOR_WORD[word]]
        self.assertEqual(wrong, [], text)
        self.assertEqual(len(rows), len(list_status_rows(plain)))
        marks_in_text = text.count(PASSED) + text.count(FAILED)
        marks_on_rows = sum(1 for mark, _ in rows if mark in (PASSED, FAILED))
        self.assertEqual(marks_in_text, marks_on_rows, text)

    def test_a_utf8_terminal_changes_nothing_but_the_marks(self):
        """Adversarial where: the marked table drops a row, reorders rows,
        rewrites a detail, loses the fix list under the table, or changes the
        exit code. Rows: every line, once its mark is removed and spaces
        are ignored, equals the plain line; the exit code equals the plain
        one."""
        plain_code, plain = self.read_plain()
        code, text = self.run_doctor_on(open_stream("utf-8"))
        self.assertEqual(code, plain_code)
        self.assertTrue(all(mark for mark, _ in list_status_rows(text)), text)
        got = [split_tokens(drop_mark(line))[0] for line in text.split("\n")]
        want = split_tokens(plain)
        self.assertEqual(got, want)

    def test_a_utf8_terminal_keeps_the_check_column_in_line(self):
        """Adversarial where: the mark is glued on without padding the other
        rows, so the check names start at different columns in rows of
        different status and the table no longer reads as columns. Rows: the
        start of the check name in every status row of the marked table."""
        names = self.read_names()
        _, text = self.run_doctor_on(open_stream("utf-8"))
        lines = [line for line in text.split("\n") if STATUS_ROW.match(line)]
        self.assertEqual(len(lines), len(names))
        self.assertTrue(all(mark for mark, _ in list_status_rows(text)), text)
        starts = {name: line.find(name) for name, line in zip(names, lines)}
        self.assertEqual(len(set(starts.values())), 1, starts)

    def test_json_on_a_utf8_terminal_is_the_plain_json(self):
        """Adversarial where: the mark is applied to the `status` field of
        the machine-readable rows, or the JSON is indented differently on a
        terminal, so a program that reads it sees `\u2713 OK` or fails to
        parse. Rows: `--json` text from a UTF-8 terminal equals the text
        from a non-terminal, byte for byte."""
        plain_code, plain = self.read_plain(["--json"])
        code, text = self.run_doctor_on(open_stream("utf-8"), ["--json"])
        self.assertEqual(code, plain_code)
        self.assertEqual(text, plain)
        self.assertEqual({row["status"] for row in json.loads(text)["checks"]},
                         {"OK", "WARN", "FAIL"})


class DoctorPlainStreamTests(DoctorFixture):
    def test_a_stream_that_is_not_a_terminal_gets_todays_text_exactly(self):
        """Adversarial where: a pipe in UTF-8 (`compass doctor | cat`, what an
        agent reads) gets marks because the encoding alone was checked, or
        the plain table moves a column. Rows: a piped UTF-8 stream and a
        piped cp1252 stream give the same bytes as an in-memory capture, the
        text equals the table rebuilt from the JSON rows, every status row is
        the word padded to 8 columns, and no mark character is present."""
        _, baseline = self.read_plain()
        problems = []
        for name, encoding in (("piped utf-8", "utf-8"), ("piped cp1252", "cp1252")):
            with collecting(problems, name):
                stream = open_stream(encoding, tty=False)
                _, text = self.run_doctor_on(stream)
                self.assertEqual(text, baseline)
        self.assertEqual(problems, [])
        _, as_json = self.read_plain(["--json"])
        self.assertEqual(baseline, build_plain_doctor_text(json.loads(as_json)))
        rows = [line for line in baseline.split("\n") if re.match(r"^(OK|WARN|FAIL)\b", line)]
        self.assertTrue(rows)
        for line in rows:
            self.assertRegex(line, PLAIN_STATUS_ROW)
        self.assertNotIn(PASSED, baseline)
        self.assertNotIn(FAILED, baseline)

    def test_a_terminal_in_a_legacy_code_page_gets_no_unicode_mark(self):
        """Adversarial where: the old console (cp437, cp1252) or an ASCII
        terminal receives U+2713 or U+2717, which it clips, replaces with
        another character or escapes as `\\u2713`. Rows: terminals in cp437,
        cp1252 and ascii; the text holds neither character nor its escape,
        every row still has its word, and apart from an ASCII mark before the
        word the lines equal the plain lines."""
        plain_code, plain = self.read_plain()
        problems = []
        for encoding in ("cp437", "cp1252", "ascii"):
            with collecting(problems, encoding):
                code, text = self.run_doctor_on(open_stream(encoding))
                self.assertEqual(code, plain_code)
                for needle in (PASSED, FAILED, "\\u2713", "\\u2717"):
                    self.assertNotIn(needle, text)
                got = [split_tokens(drop_mark(line))[0] for line in text.split("\n")]
                self.assertEqual(got, split_tokens(plain))
        self.assertEqual(problems, [])


class DoctorEnvironmentTests(DoctorFixture):
    def test_no_color_keeps_the_marks_and_adds_no_colour_code(self):
        """Adversarial where: `NO_COLOR` switches the marks off (the mark is a
        character, not a colour), or a marked row is wrapped in a colour code
        that `NO_COLOR` must suppress. Rows: `NO_COLOR` set to 1, to empty and
        to a word on a UTF-8 terminal; each keeps U+2713 on OK rows and holds
        no escape character."""
        problems = []
        for value in ("1", "", "anything"):
            with collecting(problems, f"NO_COLOR={value!r}"):
                with_env(self, "NO_COLOR", value)
                _, text = self.run_doctor_on(open_stream("utf-8"))
                self.assertNotIn("\x1b", text)
                ok_marks = {mark for mark, word in list_status_rows(text) if word == "OK"}
                self.assertEqual(ok_marks, {PASSED})
        self.assertEqual(problems, [])

    def test_a_missing_term_is_a_terminal_that_gets_marks(self):
        """Adversarial where: the gate reads `TERM` and treats an unset value
        as "not a terminal"; Windows Terminal and the old console set no
        `TERM`, so the one place the marks were measured shows none. Rows:
        `TERM` unset on a UTF-8 terminal; OK rows carry U+2713."""
        os.environ.pop("TERM", None)
        _, text = self.run_doctor_on(open_stream("utf-8"))
        ok_marks = {mark for mark, word in list_status_rows(text) if word == "OK"}
        self.assertEqual(ok_marks, {PASSED})

    def test_term_dumb_keeps_every_row_word_and_adds_no_colour_code(self):
        """Adversarial where: under `TERM=dumb` the marked table breaks a row,
        drops a word or emits an escape sequence. Rows: `TERM=dumb` on a
        UTF-8 terminal; whether or not a mark is shown, the lines equal the
        plain lines apart from the mark, and no escape character is
        present."""
        os.environ["TERM"] = "dumb"
        plain_code, plain = self.read_plain()
        code, text = self.run_doctor_on(open_stream("utf-8"))
        self.assertEqual(code, plain_code)
        self.assertNotIn("\x1b", text)
        got = [split_tokens(drop_mark(line))[0] for line in text.split("\n")]
        self.assertEqual(got, split_tokens(plain))


def build_isolated_env(base_dir, **extra):
    """The environment of a child run: no private home, no Python I/O
    override, and the given variables."""
    env = dict(os.environ)
    for name in ("PYTHONIOENCODING", "PYTHONUTF8", "NO_COLOR", "TERM", "PYTHONLEGACYWINDOWSSTDIO"):
        env.pop(name, None)
    home = Path(base_dir) / "home"
    config = Path(base_dir) / "cfg"
    home.mkdir(exist_ok=True)
    config.mkdir(exist_ok=True)
    (config / "settings.json").write_text(
        json.dumps({"cleanupPeriodDays": 3650}), encoding="utf-8")
    env.update({"HOME": str(home), "USERPROFILE": str(home),
                "CLAUDE_CONFIG_DIR": str(config)})
    env.update({name: value for name, value in extra.items() if value is not None})
    return env


class DoctorSubprocessTests(DoctorFixture):
    def run_child(self, args, **env_extra):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        env = build_isolated_env(base, CLAUDE_PROJECT_DIR=str(self.project), **env_extra)
        return subprocess.run(
            [sys.executable, str(LAUNCHER), *args], capture_output=True,
            cwd=str(self.project), env=env, timeout=300)

    def test_a_child_whose_output_is_captured_prints_plain_words(self):
        """Adversarial where: the gate passes in-process with a fake stream but
        the real `compass doctor` process, whose stdout is a pipe, prints
        marks (the stream is read from the wrong place, or `isatty` is never
        asked). Rows: a pipe under a UTF-8 Python, a pipe under the default
        Windows code page, and a pipe with `NO_COLOR` set and `TERM=dumb`;
        each exits 1 for the fixture without a traceback, prints no mark and
        no escape, and pads every status word to 8 columns."""
        rows = {
            "utf-8 pipe": {"PYTHONIOENCODING": "utf-8"},
            "default code page pipe": {},
            "no colour, dumb terminal": {
                "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1", "TERM": "dumb"},
        }
        problems = []
        for name, env_extra in rows.items():
            with collecting(problems, name):
                done = self.run_child(["doctor"], **env_extra)
                text = done.stdout.decode("utf-8", errors="replace")
                self.assertEqual(done.returncode, 1, done.stderr.decode("utf-8", "replace"))
                self.assertNotIn("Traceback", done.stderr.decode("utf-8", "replace"))
                for needle in (PASSED, FAILED, "\\u2713", "\\u2717", "\x1b", "\ufffd"):
                    self.assertNotIn(needle, text)
                lines = [ln for ln in text.split("\n") if re.match(r"^(OK|WARN|FAIL)\b", ln)]
                self.assertGreater(len(lines), 5)
                for line in lines:
                    self.assertRegex(line, PLAIN_STATUS_ROW)
        self.assertEqual(problems, [])


class ProbeTests(unittest.TestCase):
    def test_probe_prints_every_candidate_between_two_bars(self):
        """Adversarial where: the probe prints only the four chosen marks and
        leaves out the three symbols the research measured and rejected, or
        prints a candidate without its bars so a clipped or widened glyph
        cannot be seen against them. Rows: the seven candidates (U+2713,
        U+2717, `!`, `i`, U+26A0, U+2139, U+2714) each appear between two
        `|` on a line; the exit code is 0."""
        out = io.StringIO()
        with redirect_stdout(out):
            code = icons.run(["probe"])
        self.assertEqual(code, 0)
        shown = [item for line in out.getvalue().split("\n")
                 for item in re.findall(r"\|\s*([^|\s]+)\s*\|", line)]
        missing = [name for name, char in PROBE_CANDIDATES.items()
                   if not any(char in item for item in shown)]
        self.assertEqual(missing, [], out.getvalue())

    def test_probe_survives_a_code_page_that_lacks_the_candidates(self):
        """Adversarial where: run on the old console (cp437 holds none of the
        symbols) the probe dies with `UnicodeEncodeError` before it prints a
        line, which is the host a person most needs it on. Rows: a child
        process whose stdout is cp437; exit 0, no traceback, and one barred
        line per candidate."""
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        env = build_isolated_env(base, PYTHONIOENCODING="cp437")
        done = subprocess.run(
            [sys.executable, str(LAUNCHER), "icons", "probe"], capture_output=True,
            env=env, timeout=120)
        err = done.stderr.decode("utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, err)
        self.assertNotIn("Traceback", err)
        lines = done.stdout.decode("cp437", errors="replace").split("\n")
        barred = [ln for ln in lines if re.search(r"\|.+\|", ln)]
        self.assertGreaterEqual(len(barred), len(PROBE_CANDIDATES))


if __name__ == "__main__":
    pytest.main([__file__])
