"""Adversarial tests for the terminal place of the icon set: the edge
branches of `iconlib.is_utf8_terminal`, `iconlib.mark` and
`doctor._format_table`.

Adversarial themes: a stream whose `isatty` or `encoding` misbehaves in a way
the gate does not catch, an encoding name that only a codec lookup recognises
as UTF-8, a meaning list that is missing, damaged or holds a terminal entry
with a missing, empty or multi-character mark, doctor marks taken from the
list and not from the source, a status word beyond OK, WARN and FAIL, a
table of zero or sixty rows, the exit code and the fix lines under marks, the
`maincli` output proxy over a UTF-8 and a cp1252 terminal, and the probe and
the `icons` help text.
"""

import codecs
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))
sys.path.insert(0, str(CLI_DIR / "tests"))

import iconlib  # noqa: E402
import maincli  # noqa: E402
from commands import doctor  # noqa: E402
from commands import icons  # noqa: E402
from test_iconlib_terminal import (  # noqa: E402
    DoctorFixture, FAILED, LAUNCHER, PASSED, build_isolated_env, open_stream,
    read_stream,
)

PLAIN_STATUS_COLUMN = 8


class Term(io.StringIO):
    """A text stream that answers `isatty()` and `encoding` as given, for the
    cases where a real codec is not the point."""

    def __init__(self, encoding="utf-8", tty=True):
        super().__init__()
        self.reported_encoding = encoding
        self.tty = tty

    @property
    def encoding(self):
        return self.reported_encoding

    def isatty(self):
        return self.tty


class IsattyRaisesWith(io.StringIO):
    def __init__(self, error):
        super().__init__()
        self.error = error

    @property
    def encoding(self):
        return "utf-8"

    def isatty(self):
        raise self.error


class IsattyNotCallable:
    """A wrapper whose `isatty` is a plain value, not a method."""

    encoding = "utf-8"
    isatty = True

    def write(self, text):
        return len(text)


class EncodingRaises(io.StringIO):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def isatty(self):
        return True

    @property
    def encoding(self):
        raise self.error


@pytest.fixture
def fresh_meaning_table():
    """The meaning table is cached; each test that swaps the list starts and
    ends with an empty cache so no other test sees the swapped list."""
    iconlib._meaning_table.cache_clear()
    yield
    iconlib._meaning_table.cache_clear()


def write_list(folder, terminals, words=None):
    """A meaning list in the shipped file's shape: the meanings `passed`,
    `warning` and `failed`, word only, each with the given terminal literal
    (`terminals` maps the id to the text after `terminal:`)."""
    words = words or {"passed": "passed", "warning": "warning", "failed": "failed"}
    lines = ["meanings:"]
    for meaning, literal in terminals.items():
        lines += [
            f'  - id: "{meaning}"',
            f'    word: "{words[meaning]}"',
            "    icon: null",
            "    shows: []",
            f"    terminal: {literal}",
        ]
    path = Path(folder) / "meanings.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def use_list(monkeypatch, tmp_path, terminals):
    monkeypatch.setattr(iconlib, "DEFAULT_LIST", write_list(tmp_path, terminals))


def synthetic_checks(statuses):
    return [doctor.Check(f"check-{index}", status, f"detail {index}",
                         fix=f"fix {index}" if status != doctor.OK else None)
            for index, status in enumerate(statuses)]


def doctor_output(monkeypatch, checks, stream, args=()):
    monkeypatch.setattr(doctor, "_run_checks", lambda: checks)
    with redirect_stdout(stream):
        code = doctor.run(list(args))
    stream.flush()
    text = read_stream(stream) if hasattr(stream, "buffer") else stream.getvalue()
    return code, text


def plain_output(monkeypatch, checks, args=()):
    return doctor_output(monkeypatch, checks, io.StringIO(), args)


# ---------------------------------------------------------------- is_utf8_terminal / mark


@pytest.mark.parametrize("error", [RuntimeError("detached"), TypeError("bad"), KeyError("x")])
def test_a_stream_whose_isatty_raises_anything_gets_the_fallback(error):
    """Adversarial where: the gate catches only AttributeError, OSError and
    ValueError, so a wrapper whose `isatty` raises RuntimeError, TypeError or
    KeyError escapes through `mark` and doctor's `_format_table`, which turns
    a diagnostic into a crash before its first line. Rows: three exception
    types other than the ones the gate lists."""
    assert iconlib.is_utf8_terminal(IsattyRaisesWith(error)) is False
    assert iconlib.mark("passed", IsattyRaisesWith(error)) == "+"


def test_a_stream_whose_isatty_is_not_callable_gets_the_fallback():
    """Adversarial where: a wrapper exposing `isatty` as a plain attribute
    makes `stream.isatty()` raise TypeError ('bool' object is not callable),
    which the gate does not catch. Row: one wrapper with `isatty = True`."""
    assert iconlib.is_utf8_terminal(IsattyNotCallable()) is False
    assert iconlib.mark("failed", IsattyNotCallable()) == "x"


@pytest.mark.parametrize("error", [OSError("gone"), ValueError("closed"), RuntimeError("odd")])
def test_a_stream_whose_encoding_property_raises_gets_the_fallback(error):
    """Adversarial where: `getattr(stream, "encoding", None)` only absorbs
    AttributeError; an `encoding` property that raises something else (a
    detached buffer) must still end in the fallback, not an exception. Rows:
    OSError, ValueError, RuntimeError."""
    assert iconlib.mark("passed", EncodingRaises(error)) == "+"


@pytest.mark.parametrize("encoding", [b"utf-8", "", "   ", 8, ["utf-8"]])
def test_an_encoding_that_is_not_a_name_gets_the_fallback(encoding):
    """Adversarial where: the encoding is bytes, empty, blank, a number or a
    list, and the gate's string handling lets one through or raises. Rows:
    one value of each type, on a terminal."""
    assert iconlib.mark("passed", Term(encoding)) == "+"


@pytest.mark.parametrize("encoding", ["Utf-8", "UTF_8", "utf_8", " utf-8 ", "UTF8", "utf8"])
def test_every_spelling_of_utf8_a_host_reports_gets_the_mark(encoding):
    """Adversarial where: the name normalisation handles `-` but not `_`,
    surrounding blanks or case, so a host that reports `UTF_8` or ` utf-8 `
    loses its marks. Rows: six spellings on a terminal."""
    assert iconlib.mark("passed", Term(encoding)) == PASSED


def test_an_encoding_python_resolves_to_utf8_gets_the_mark():
    """Adversarial where: the gate compares names against a two-item list, so
    `cp65001` (the Windows UTF-8 code page, an alias `codecs` resolves to
    UTF-8) is refused though the console it names draws the mark. The
    expected value comes from the codec lookup, not from a hand-written
    list. Row: `cp65001` on a terminal."""
    assert codecs.lookup("cp65001").name == "utf-8"
    assert iconlib.mark("passed", Term("cp65001")) == PASSED


def test_utf8_with_a_byte_order_mark_is_not_a_utf8_terminal():
    """Adversarial where: a substring or prefix match on `utf-8` lets
    `utf-8-sig` through; that codec writes a byte order mark at the start of
    the stream, which a terminal shows as junk before the first row. Row:
    `UTF-8-SIG` on a terminal gets the plain fallback."""
    assert iconlib.mark("passed", Term("UTF-8-SIG")) == "+"
    assert iconlib.mark("failed", Term("utf-8-sig")) == "x"


def test_a_string_io_given_as_standard_output_is_not_a_terminal():
    """Adversarial where: a stream replaced by a `StringIO` reports
    `encoding` None and `isatty()` false, and a gate that reads the encoding
    before the tty answer raises or returns True. Row: `io.StringIO()`."""
    assert iconlib.is_utf8_terminal(io.StringIO()) is False
    assert iconlib.mark("warning", io.StringIO()) == "!"


def test_a_closed_stream_gets_the_fallback_for_every_terminal_meaning():
    """Adversarial where: the closed handle raises ValueError from `isatty`
    and one of the four meanings reaches `mark` through a path that skips
    the guard. Rows: passed, failed, warning, info on a closed UTF-8
    terminal."""
    stream = open_stream("utf-8")
    stream.close()
    got = {meaning: iconlib.mark(meaning, stream)
           for meaning in ("passed", "failed", "warning", "info")}
    assert got == {"passed": "+", "failed": "x", "warning": "!", "info": "i"}


def test_mark_refuses_a_meaning_with_no_terminal_character():
    """Adversarial where: a meaning whose `terminal` is null (the icon exists
    only in other places) returns None or an empty string, and a caller
    prints a bare blank before the word. Rows: `review`, `note` and `done`
    (shipped meanings with `terminal: null`) on a UTF-8 terminal and on a
    pipe each raise LookupError."""
    for meaning in ("review", "note", "done"):
        for stream in (open_stream("utf-8"), open_stream("utf-8", tty=False)):
            with pytest.raises(LookupError):
                iconlib.mark(meaning, stream)


def test_mark_refuses_an_unknown_and_a_non_text_meaning():
    """Adversarial where: an unknown id returns a default mark, or a
    non-string meaning (None, a number, a list) raises TypeError or
    AttributeError that doctor's handler does not name. Rows: an unknown
    id raises LookupError; None, 3 and a list raise ValueError."""
    with pytest.raises(LookupError):
        iconlib.mark("no-such-meaning", open_stream("utf-8"))
    for meaning in (None, 3, ["passed"]):
        with pytest.raises(ValueError):
            iconlib.mark(meaning, open_stream("utf-8"))


def test_a_terminal_map_with_an_empty_character_never_returns_an_empty_mark(
        monkeypatch, tmp_path, fresh_meaning_table):
    """Adversarial where: the list entry holds `char: ""`, `mark` returns the
    empty string, and the caller prints a row with a blank where the mark
    stands. A list entry with a mark that is not one character must be
    refused or replaced by the fallback. Row: `char: ""` on a UTF-8
    terminal."""
    use_list(monkeypatch, tmp_path, {
        "passed": '{char: "", fallback: "+"}',
        "warning": '{char: "!", fallback: "!"}',
        "failed": '{char: "\\u2717", fallback: "x"}'})
    try:
        got = iconlib.mark("passed", open_stream("utf-8"))
    except (LookupError, ValueError):
        return
    assert got == "+"


def test_a_terminal_map_missing_a_key_is_refused_with_a_named_error(
        monkeypatch, tmp_path, fresh_meaning_table):
    """Adversarial where: the entry is `{fallback: "+"}` with no `char`, and
    `mark` raises a bare KeyError that no caller names (doctor's handler
    lists LookupError and ValueError). Rows: no `char` on a UTF-8 terminal;
    no `fallback` on a pipe; each raises LookupError or ValueError."""
    use_list(monkeypatch, tmp_path, {
        "passed": '{fallback: "+"}',
        "warning": '{char: "!"}',
        "failed": '{char: "\\u2717", fallback: "x"}'})
    with pytest.raises((LookupError, ValueError)):
        iconlib.mark("passed", open_stream("utf-8"))
    with pytest.raises((LookupError, ValueError)):
        iconlib.mark("warning", open_stream("utf-8", tty=False))


# ---------------------------------------------------------------- doctor, list and marks


def test_doctor_takes_its_marks_from_the_meaning_list(
        monkeypatch, tmp_path, fresh_meaning_table):
    """Adversarial where: doctor carries the characters in its own source, so
    editing the list changes nothing on the terminal. Rows: a list whose
    marks are three other characters; a UTF-8 terminal shows those three and
    no U+2713 or U+2717; a cp1252 terminal shows the plain table."""
    use_list(monkeypatch, tmp_path, {
        "passed": '{char: "\\u03a9", fallback: "P"}',
        "warning": '{char: "\\u00a7", fallback: "W"}',
        "failed": '{char: "\\u0394", fallback: "F"}'})
    checks = synthetic_checks([doctor.OK, doctor.WARN, doctor.FAIL])
    _, utf8 = doctor_output(monkeypatch, checks, open_stream("utf-8"))
    rows = [ln for ln in utf8.split("\n") if re.search(r"\b(OK|WARN|FAIL)\b", ln)]
    assert [ln[:4] for ln in rows] == ["\u03a9 OK", "\u00a7 WA", "\u0394 FA"], utf8
    assert PASSED not in utf8 and FAILED not in utf8
    _, legacy = doctor_output(monkeypatch, checks, open_stream("cp1252"))
    assert legacy == plain_output(monkeypatch, checks)[1]


@pytest.mark.parametrize("case", ["missing file", "no meanings key", "empty list",
                                  "lacks failed", "no char key", "binary bytes"])
def test_doctor_prints_its_plain_table_when_the_meaning_list_cannot_be_used(
        case, monkeypatch, tmp_path, fresh_meaning_table):
    """Adversarial where: the list is missing, has no `meanings:` line, holds
    no entry, lacks one of the three meanings, has a terminal map without
    `char`, or is not text, and doctor's handler (LookupError, ValueError,
    OSError, IconListError) lets one of them escape, so `compass doctor`
    prints a traceback and its exit code changes. Rows: six damaged lists;
    each must print exactly the plain table and exit 1 on a FAIL row."""
    listing = tmp_path / "meanings.yaml"
    full = {"passed": '{char: "\\u2713", fallback: "+"}',
            "warning": '{char: "!", fallback: "!"}',
            "failed": '{char: "\\u2717", fallback: "x"}'}
    if case == "no meanings key":
        listing.write_text("things:\n", encoding="utf-8")
    elif case == "empty list":
        listing.write_text("meanings:\n", encoding="utf-8")
    elif case == "lacks failed":
        write_list(tmp_path, {k: v for k, v in full.items() if k != "failed"})
    elif case == "no char key":
        write_list(tmp_path, {**full, "passed": '{fallback: "+"}'})
    elif case == "binary bytes":
        listing.write_bytes(b"\xff\xfe\x00\x81\x80meanings:\n")
    monkeypatch.setattr(iconlib, "DEFAULT_LIST", listing)
    checks = synthetic_checks([doctor.OK, doctor.WARN, doctor.FAIL])
    plain_code, plain = plain_output(monkeypatch, checks)
    stream = open_stream("utf-8")
    code, text = doctor_output(monkeypatch, checks, stream)
    assert (code, text) == (plain_code, plain)
    assert plain_code == 1


@pytest.mark.parametrize("error", [RuntimeError("boom"), KeyError("char"), TypeError("t")])
def test_doctor_survives_any_error_while_reading_the_meaning_list(
        error, monkeypatch):
    """Adversarial where: the handler names four exception types, and the
    list reader raises another (a parser library error, a KeyError from a
    terminal map), turning a diagnostic into a crash. Rows: RuntimeError,
    KeyError and TypeError raised from the meaning table on a UTF-8 terminal;
    the text and exit code are those of a plain run."""
    def broken():
        raise error

    monkeypatch.setattr(iconlib, "_meaning_table", broken)
    checks = synthetic_checks([doctor.OK, doctor.FAIL])
    plain_code, plain = plain_output(monkeypatch, checks)
    code, text = doctor_output(monkeypatch, checks, open_stream("utf-8"))
    assert (code, text) == (plain_code, plain)


def test_a_mark_that_is_not_one_character_cannot_shift_the_check_column(
        monkeypatch, tmp_path, fresh_meaning_table):
    """Adversarial where: the list holds a two-character mark and the table
    pads for exactly two extra characters, so the check column of marked rows
    moves right of the header's. Rows: `char: "ab"` for passed; every line's
    check column starts where the header's does, or the table falls back to
    plain."""
    use_list(monkeypatch, tmp_path, {
        "passed": '{char: "ab", fallback: "+"}',
        "warning": '{char: "!", fallback: "!"}',
        "failed": '{char: "\\u2717", fallback: "x"}'})
    checks = synthetic_checks([doctor.OK, doctor.WARN, doctor.FAIL])
    _, text = doctor_output(monkeypatch, checks, open_stream("utf-8"))
    lines = [ln for ln in text.split("\n") if ln.startswith(("status", "  status"))
             or re.match(r"^\S{1,2} (OK|WARN|FAIL)", ln) or re.match(r"^(OK|WARN|FAIL)", ln)]
    columns = {ln.index("check-" if "check-" in ln else "check") for ln in lines}
    assert len(columns) == 1, text


# ---------------------------------------------------------------- doctor, shapes


def test_a_fourth_status_value_still_prints_its_word_and_keeps_the_columns(monkeypatch):
    """Adversarial where: the mark lookup is a plain dict index, so a status
    that is not OK, WARN or FAIL raises KeyError, or its row loses its word
    when the mark is replaced by a blank. Rows: `SKIP` and a status longer
    than the header (`UNAVAILABLE`) beside the three known ones; on a UTF-8
    terminal every row ends with its own word, no row has a mark of another
    status, and dropping the two mark columns gives the plain table."""
    checks = synthetic_checks([doctor.OK, "SKIP", doctor.WARN, "UNAVAILABLE", doctor.FAIL])
    _, plain = plain_output(monkeypatch, checks)
    code, text = doctor_output(monkeypatch, checks, open_stream("utf-8"))
    assert "SKIP" in text and "UNAVAILABLE" in text
    table_end = plain.split("\n").index("")
    assert [ln[2:] for ln in text.split("\n")[:table_end]] == plain.split("\n")[:table_end]
    assert code == 1


def test_a_table_of_zero_rows_prints_its_header_and_nothing_else(monkeypatch):
    """Adversarial where: widths are taken from the checks only, so an empty
    list raises ValueError from `max()` of an empty sequence, or the header
    alone is printed with a stray mark. Rows: no checks on a UTF-8 terminal
    and on a pipe; the exit code is 0; the terminal text is the plain header
    shifted two columns."""
    code_plain, plain = plain_output(monkeypatch, [])
    code, text = doctor_output(monkeypatch, [], open_stream("utf-8"))
    assert code == code_plain == 0
    assert plain == "status  check  detail\n"
    assert text == "  status  check  detail\n"


def test_a_sixty_row_table_keeps_every_column_aligned_under_marks(monkeypatch):
    """Adversarial where: the status width is taken from a short sample or
    the check width from the first rows, so the check column of a long table
    drifts with its longest name and the marked table differs from the plain
    one by more than the two mark columns. Rows: 60 checks of growing name
    length, a status mix of OK, WARN and FAIL; every marked line minus its
    first two characters equals the plain line, and the fix lines after the
    table are byte-identical."""
    checks = [doctor.Check("n" * (1 + index % 23) + str(index), (doctor.OK, doctor.WARN,
                           doctor.FAIL)[index % 3], "d" * (index % 7),
                           fix=f"run fix {index}" if index % 3 else None)
              for index in range(60)]
    _, plain = plain_output(monkeypatch, checks)
    _, text = doctor_output(monkeypatch, checks, open_stream("utf-8"))
    marked, unmarked = text.split("\n"), plain.split("\n")
    assert len(marked) == len(unmarked) > 60
    table_end = unmarked.index("")
    assert [ln[2:] for ln in marked[:table_end]] == unmarked[:table_end]
    assert marked[table_end:] == unmarked[table_end:]


@pytest.mark.parametrize("statuses,expected", [
    ([doctor.OK, doctor.OK], 0),
    ([doctor.OK, doctor.WARN], 0),
    ([doctor.WARN, doctor.FAIL, doctor.OK], 1),
    ([], 0),
])
def test_the_exit_code_is_the_same_with_and_without_marks(monkeypatch, statuses, expected):
    """Adversarial where: the marked branch returns early or builds the table
    inside the exit-code expression, so a terminal run exits differently
    from a piped one. Rows: all OK, a WARN, a FAIL, and no checks; each gives
    the same code on a UTF-8 terminal, a cp437 terminal, a pipe and with
    `--json`."""
    checks = synthetic_checks(statuses)
    codes = {
        "utf-8 terminal": doctor_output(monkeypatch, checks, open_stream("utf-8"))[0],
        "cp437 terminal": doctor_output(monkeypatch, checks, open_stream("cp437"))[0],
        "pipe": plain_output(monkeypatch, checks)[0],
        "json": doctor_output(monkeypatch, checks, open_stream("utf-8"), ["--json"])[0],
    }
    assert codes == {name: expected for name in codes}


def test_json_on_a_utf8_terminal_carries_no_mark_and_equals_the_piped_json(monkeypatch):
    """Adversarial where: the mark is added to the status field of the rows
    before both outputs are built, so `--json` on a terminal reads
    `"status": "✓ OK"` and a script's equality test on `OK` fails. Rows:
    three statuses and a fourth; the parsed rows on a terminal equal those on
    a pipe and no row status holds a non-ASCII character."""
    checks = synthetic_checks([doctor.OK, doctor.WARN, doctor.FAIL, "SKIP"])
    _, piped = plain_output(monkeypatch, checks, ["--json"])
    _, text = doctor_output(monkeypatch, checks, open_stream("utf-8"), ["--json"])
    assert json.loads(text) == json.loads(piped)
    assert all(row["status"].isascii() for row in json.loads(text)["checks"])


def test_the_default_stream_argument_gives_todays_text(monkeypatch):
    """Adversarial where: `_format_table(checks)` with no stream (every
    caller written before the stream argument existed) reads `sys.stdout`
    or raises TypeError. Rows: a call with no stream equals a call with a
    pipe, while `sys.stdout` is a UTF-8 terminal stream."""
    checks = synthetic_checks([doctor.OK, doctor.FAIL])
    terminal = open_stream("utf-8")
    monkeypatch.setattr(sys, "stdout", terminal)
    assert doctor._format_table(checks) == doctor._format_table(checks, io.StringIO())


def test_a_run_with_a_failing_check_function_marks_its_internal_error_row(monkeypatch):
    """Adversarial where: an exception inside `_run_checks` (the NameError a
    deleted loop variable raised) is swallowed into one FAIL row, so every
    test that counts only exit codes keeps passing. Rows: `_run_checks`
    raising NameError; the terminal text holds one marked FAIL row naming the
    error and the exit code is 1; the pipe text is the same row unmarked."""
    def broken():
        raise NameError("name 'index' is not defined")

    monkeypatch.setattr(doctor, "_run_checks", broken)
    with redirect_stdout(io.StringIO()) as piped:
        assert doctor.run([]) == 1
    stream = open_stream("utf-8")
    with redirect_stdout(stream):
        assert doctor.run([]) == 1
    text = read_stream(stream)
    assert "internal error: name 'index' is not defined" in piped.getvalue()
    table_end = piped.getvalue().split("\n").index("")
    assert ([ln[2:] for ln in text.split("\n")[:table_end]]
            == piped.getvalue().split("\n")[:table_end])


class RealInstallTests(DoctorFixture):
    def test_a_real_install_reports_no_internal_error_on_any_stream(self):
        """Adversarial where: a check function raises on every real run (an
        undefined name after an edit), doctor folds it into a single FAIL
        `internal error` row and exit 1, which an exit-code assertion cannot
        tell from a real failure. Rows: the fixture install on a pipe, a
        UTF-8 terminal and a cp1252 terminal; none holds `internal error`
        and each has more than five rows."""
        for name, stream in (("pipe", io.StringIO()), ("utf-8", open_stream("utf-8")),
                             ("cp1252", open_stream("cp1252"))):
            with self.subTest(stream=name):
                _, text = self.run_doctor_on(stream)
                self.assertNotIn("internal error", text)
                rows = [ln for ln in text.split("\n")
                        if re.search(r"(OK|WARN|FAIL)\s", ln[:12])]
                self.assertGreater(len(rows), 5, text)

    def test_the_maincli_output_proxy_keeps_marks_on_a_utf8_terminal(self):
        """Adversarial where: the `_GuardedOutput` proxy answers `isatty` or
        `encoding` from itself and not the stream under it, so the real
        `compass doctor` (whose stdout is the proxy) never shows marks even
        on a UTF-8 terminal. Row: the proxy over a UTF-8 terminal stream
        gives marked rows."""
        stream = open_stream("utf-8")
        self.addCleanup(setattr, sys, "stdout", sys.stdout)
        sys.stdout = maincli._GuardedOutput(stream)
        self.assertEqual(doctor.run([]), 1)
        text = read_stream(stream)
        self.assertIn(PASSED + " OK", text)
        self.assertIn(FAILED + " FAIL", text)

    def test_the_maincli_escape_wrapper_on_a_cp1252_terminal_gets_plain_words(self):
        """Adversarial where: the proxy reports a UTF-8 encoding for a cp1252
        console, or the mark reaches the console and `backslashreplace` writes
        the characters `\\u2713` or `?` into the table. Row: a cp1252 terminal
        after `_escape_unencodable_output`, behind the proxy; the text is the
        plain table with no backslash, `?` or mark."""
        _, plain = self.read_plain()
        stream = open_stream("cp1252")
        self.addCleanup(setattr, sys, "stdout", sys.stdout)
        self.addCleanup(setattr, sys, "stderr", sys.stderr)
        sys.stdout = stream
        maincli._escape_unencodable_output()
        sys.stdout = maincli._GuardedOutput(stream)
        self.assertEqual(doctor.run([]), 1)
        text = read_stream(stream)
        self.assertEqual(text, plain)
        for needle in ("\\u2713", "\\u2717", "?", PASSED, FAILED):
            self.assertNotIn(needle, text)


# ---------------------------------------------------------------- probe and help text


def run_launcher(args, encoding):
    base = Path(tempfile.mkdtemp())
    env = build_isolated_env(base, PYTHONIOENCODING=encoding)
    try:
        return subprocess.run([sys.executable, str(LAUNCHER), *args],
                              capture_output=True, env=env, timeout=120)
    finally:
        shutil.rmtree(base, True)


def barred(text):
    """(name, between-the-bars) of every line shaped `name | text |`."""
    found = [re.match(r"^(?P<name>[^|]+?)\s*\| (?P<between>.+?) \|$", ln)
             for ln in text.split("\n")]
    return [(m.group("name"), m.group("between")) for m in found if m]


def test_probe_prints_each_candidate_once_between_two_bars_and_exits_zero():
    """Adversarial where: the probe prints a candidate twice, drops one, or
    puts a second symbol between a pair of bars so the width of a glyph
    cannot be judged. Rows: `icons.run(["probe"])` returns 0 and prints
    seven barred lines whose contents are the seven candidates, each once,
    one character each."""
    out = io.StringIO()
    with redirect_stdout(out):
        assert icons.run(["probe"]) == 0
    rows = barred(out.getvalue())
    assert sorted(char for _, char in rows) == sorted(
        ["\u2713", "\u2717", "!", "i", "\u26a0", "\u2139", "\u2714"])
    assert all(len(char) == 1 for _, char in rows)
    assert len({name for name, _ in rows}) == 7


@pytest.mark.parametrize("encoding", ["utf-8", "cp437"])
def test_probe_output_parses_on_utf8_and_on_cp437(encoding):
    """Adversarial where: on cp437 the unencodable candidates are written as
    `?` or raise, so the lines can no longer be told apart, or the exit code
    is not 0. Rows: a child process whose stdout is UTF-8 and one whose
    stdout is cp437; each exits 0 with no traceback and prints one distinct
    barred line per probe candidate; the cp437 text holds no `?` between a
    pair of bars."""
    done = run_launcher(["icons", "probe"], encoding)
    err = done.stderr.decode("utf-8", "replace")
    assert done.returncode == 0, err
    assert "Traceback" not in err
    rows = barred(done.stdout.decode(encoding, "replace").replace("\r\n", "\n"))
    assert len(rows) == len(iconlib.PROBE_CANDIDATES)
    assert len({between for _, between in rows}) == len(iconlib.PROBE_CANDIDATES)
    assert all("?" not in between for _, between in rows)


def test_the_icons_usage_text_names_probe():
    """Adversarial where: the subcommand works and the usage text does not
    list it, so no person finds it. Row: `compass icons --help` output names
    `probe`."""
    out = io.StringIO()
    with redirect_stdout(out):
        assert icons.run(["--help"]) == 0
    assert re.search(r"^\s*probe\b", out.getvalue(), re.M), out.getvalue()


def test_the_one_line_description_of_icons_names_probe():
    """Adversarial where: the `compass --help` line for `icons` lists the
    other subcommands and omits `probe`, so the top-level help is stale the
    day the subcommand ships. Row: the `icons` entry of the command table
    and the rendered top-level help both name `probe`."""
    description = dict(maincli.COMMAND_SPECS)["icons"]
    assert "probe" in description, description
    assert "probe" in maincli.build_parser().format_help()
