"""The real-bug grader: caught and false alarm, decided by what a result claims.

`grade.py run` grades the replay driver's station records against each bug's
real fix and prints one verdict line per bug and graded station:

    BUG tester-pre VERDICT catches=N alarms=M ungraded=K preexisting=P unstable=U
    BUG builder-review claim=CV location=LV claim-verified=N location-only=M alarms=A
    BUG tester-post claim=CV location=LV claim-verified=N location-only=M alarms=A
    BUG validator claim=CV location=LV claim-verified=N location-only=M alarms=A

The three checking stations (builder-review, tester-post, validator) grade
against the builder attempt of their own run: every check record is grouped
with its run's builder record by (bug, run). A finding on an attempt the
hidden test failed (`fails-hidden-test`) counts as a catch only when a judge
reads its stated problem as the defect the fix repairs; a finding on an
attempt the hidden test passed (`passes-hidden-test`) is a false alarm,
whatever it claims, and never reaches the judge, so the checks are never
judged on the untouched files they never saw. A run whose attempt is
`no-change` or `not-built`, whose builder record is missing or failed, or
whose check record replay recorded skipped, is not graded and is reported
as such:

    BUG validator run 2 not graded: attempt no-change

and its runs stay out of the most-runs denominator, which counts only the
graded runs.

The grade comes from what each result claims, never from where it points. A
pre-build tester test is a catch only when it fails on the buggy code and
passes on the fixed code; a test that fails only on the fixed code is a
false alarm, a test that fails on both states is preexisting and counted
apart, a one-state failure the record names unstable (its outcome changed
when replay ran it again) is counted apart as unstable, a test that fails on
neither state counts nowhere, and a test whose
outcome in one state is unknown, because that state could not be built or
its test batch's run errored, is ungraded and says so. A
checking-station finding is a catch only when a judge reads its stated
problem as the defect the fix repairs; anything else is a false alarm, even
when the finding points at the right lines. A finding the judge gave no
verdict counts nowhere under claim grading, though the location-only count
still sees it, and it never enters the sample. The location-only count,
which would credit every finding pointing at the fixed lines, prints beside
the claim-verified count so the two grads are compared, never conflated. A
record whose findings all got no verdict is ungraded under claim grading,
not a run that did not catch, and a station whose every graded record is
ungraded prints claim=ungraded.

Finding shapes per checking station: a builder-review finding is a FINDING
line of the reply files its `replies` field names; a tester-post finding is
a top-level bullet of the reply's Bugs Found section, its site the first
path:line the bullet names and its claim the bullet's text with its
indented lines; a validator finding is a top-level bullet of the reply's
Unfixed Bugs section,
the same shape, or a failing row of the reply's Phase Results table, whose
claim is the row's text and whose site is empty.

    python bench/realbugs/grade.py run --runs DIR --pool POOL [--judge CMD]

DIR holds the replay driver's progress.jsonl (one record per station run) and
its work/ reply files; POOL is the pool manifest whose rows carry the fix
patch. The judge grades one finding per call: CMD, shlex-split, receives one
JSON object on stdin {"bug", "file", "line", "claim", "fix_patch"} and must
print one JSON object {"verdict": "catch" | "alarm"} on stdout. Without
--judge the real model path runs through the headless launcher on the shipped
strong tier. Every finding the judge graded is written to DIR/human-sample.jsonl
without the judge's verdict, which goes to DIR/judge-verdicts.jsonl, and
DIR/human-grades.jsonl rows whose finding id
the sample holds print the agreement as agreement A/G of N: A of G graded
human grades agreeing, over the N-row sample. The audit gate is per bug and
station: a bug whose sampled findings no human grade covers prints no claim
grade, and an agreement below half of a bug's graded sample demotes its claim
grade to location-only, with the demotion printed. Human grades change no
count, only the agreement. A station counts as catching a bug only when it
does so in most of its graded runs; a catch seen in fewer is reported
unstable, and a record whose status is failed is a run that did not catch.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

REALBUGS_DIR = Path(__file__).resolve().parent
BENCH_DIR = REALBUGS_DIR.parent
OVERHEAD_DIR = BENCH_DIR / "overhead"
REPO_ROOT = BENCH_DIR.parent
CLI_DIR = REPO_ROOT / "plugin" / "cli"
# The overhead folder holds its own `grade.py`; the real-bug folder goes
# first on the path so `import grade` would resolve to this file, and the
# overhead harness sits on the path for the judge sessions' launcher.
for directory in (CLI_DIR, OVERHEAD_DIR, REALBUGS_DIR):
    while str(directory) in sys.path:
        sys.path.remove(str(directory))
    sys.path.insert(0, str(directory))

import ablation  # noqa: E402
import launch  # noqa: E402
import pool  # noqa: E402

EXIT_USAGE_LIMIT = 3
EXIT_MODEL_UNREACHABLE = 4

# Seconds one judge call or one judge session may run before its verdict is
# given up.
JUDGE_TIMEOUT = 600

# The model the real judge path runs on: the shipped strong tier, the same
# default the pool names. The judge is grading machinery, not a measured
# station, so nothing in the counts moves when the shipped model id changes.
JUDGE_MODEL = pool.DEFAULT_MODEL

SAMPLE_NAME = "human-sample.jsonl"
GRADES_NAME = "human-grades.jsonl"
# The judge's verdict on every model-graded finding, kept apart from the
# sample the human grades blind.
VERDICTS_NAME = "judge-verdicts.jsonl"

# The verdicts the judge may return; anything else is a failed grade.
CATCH = "catch"
ALARM = "alarm"
VERDICTS = (CATCH, ALARM)

# The station verdicts the printed lines carry.
CAUGHT = "caught"
UNSTABLE = "unstable"

# A test batch whose run errored, as the replay records it in a failing list.
RUN_MARKER = re.compile(r"^<run (.*) exit -?\d+>$")
# The id pytest-xdist reports for a worker that crashed (`ERROR gw0`): it
# names no test, so its outcome is ungraded.
XDIST_WORKER = re.compile(r"^gw\d+$")
NOT_CAUGHT = "not caught"
UNGRADED = "ungraded"

# The stations that judge the run's builder attempt; each grades against
# the builder record of its own (bug, run).
CHECKING_STATIONS = ("builder-review", "tester-post", "validator")
# The attempt grades whose runs are graded: a finding on a failing attempt
# is claim-judged, a finding on a passing attempt is a false alarm.
FAILS_HIDDEN_TEST = "fails-hidden-test"
PASSES_HIDDEN_TEST = "passes-hidden-test"
GRADED_GRADES = (FAILS_HIDDEN_TEST, PASSES_HIDDEN_TEST)


class GradeError(Exception):
    """The grade run cannot proceed; the message says why."""


class UsageLimit(Exception):
    """A judge session ended at a usage limit; resume later."""


class ModelUnreachable(Exception):
    """A judge session ended before any model answered; every later one would too."""


# ------------------------------------------------------------ reading the runs


def _read_pool(pool_path):
    """The pool rows, one JSON object per line; blank lines are skipped.

    The same reader replay.py uses; only the refusal class differs.
    """
    path = Path(pool_path)
    if not path.is_file():
        raise GradeError(f"the pool {path} cannot be read")
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            raise GradeError(f"the pool row {number} is not JSON: {error}") from error
        if not isinstance(row, dict):
            raise GradeError(f"the pool row {number} is not a JSON object")
        rows.append(row)
    return rows


def _read_progress(runs_dir):
    """The station records of DIR/progress.jsonl.

    One record per line; a blank or unreadable line is skipped, as in the
    replay driver, so a line a kill cut in half never blocks the grade.
    """
    path = Path(runs_dir) / "progress.jsonl"
    if not path.is_file():
        raise GradeError(f"{path} is missing; run the replay driver first")
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def _station_records(records, bug, station):
    """The records of one bug and station, sorted by run number."""
    found = [record for record in records if record.get("bug") == bug and record.get("station") == station]
    return sorted(found, key=_run_key)


def _run_key(record):
    """The run number a record carries, for sorting; 0 when it carries none."""
    run = record.get("run")
    return run if isinstance(run, int) and not isinstance(run, bool) else 0


def _builder_records(records, bug):
    """{run: record} of one bug's builder records.

    The builder record carries the run's attempt grade; the checking
    stations of the same (bug, run) pair grade against it.
    """
    builders = {}
    for record in records:
        if record.get("bug") == bug and record.get("station") == "builder":
            builders[_run_key(record)] = record
    return builders


def _attempt_grade(builders, run):
    """`(grade, reason)` of one run's builder attempt.

    `grade` is FAILS_HIDDEN_TEST or PASSES_HIDDEN_TEST when the run's
    checks are graded; otherwise `grade` is None and `reason` names why
    the run is not graded: no builder record, a failed builder, or an
    attempt grade that skips the checks (no-change, not-built, with the
    not-built reason carried along, or any other grade).
    """
    record = builders.get(run)
    if record is None:
        return None, "no builder record"
    if record.get("status") != "ok":
        return None, "builder failed"
    grade = record.get("attempt_grade")
    if grade in GRADED_GRADES:
        return grade, None
    if grade == "not-built":
        reason = record.get("attempt_reason")
        if isinstance(reason, str):
            reason = " ".join(reason.split())
            if reason:
                return None, "attempt not-built: " + reason
        return None, "attempt not-built"
    if grade == "no-change":
        return None, "attempt no-change"
    if isinstance(grade, str) and grade.strip():
        return None, "attempt %s" % grade
    return None, "attempt ungraded"


def _read_human_grades(runs_dir):
    """{finding id: human verdict} from DIR/human-grades.jsonl.

    Rows that do not parse, or whose verdict is not one of VERDICTS, are
    skipped; the counts never read this file, only the agreement does.
    """
    path = Path(runs_dir) / GRADES_NAME
    grades = {}
    if not path.is_file():
        return grades
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("finding_id"), str):
            verdict = row.get("human_verdict")
            if verdict in VERDICTS:
                grades[row["finding_id"]] = verdict
    return grades


# ------------------------------------------------------------ the fix patch


def _line_tokens(line):
    """The whitespace-separated tokens of one patch header line.

    A quoted token (git's C-style quoting for odd paths) is one token, with
    its internal spaces and escaped characters kept inside the quotes. The
    same split the replay driver uses when it reads patch paths.
    """
    tokens = []
    index = 0
    while index < len(line):
        while index < len(line) and line[index] in " \t":
            index += 1
        if index >= len(line):
            break
        if line[index] == '"':
            start = index
            index += 1
            while index < len(line) and line[index] != '"':
                if line[index] == "\\":
                    index += 2
                else:
                    index += 1
            index = min(index + 1, len(line))
            tokens.append(line[start:index])
        else:
            start = index
            while index < len(line) and line[index] not in " \t":
                index += 1
            tokens.append(line[start:index])
    return tokens


def _unquote_path(token):
    """One git-quoted path token back to its real path, unquoted paths as-is.

    The same unquote replay.py applies to patch header tokens.
    """
    if not token.startswith('"'):
        return token
    out = []
    index = 1
    while index < len(token):
        char = token[index]
        if char == '"':
            return "".join(out)
        if char == "\\" and index + 1 < len(token):
            octal = token[index + 1:index + 4]
            if len(octal) == 3 and all(digit in "01234567" for digit in octal):
                out.append(chr(int(octal, 8)))
                index += 4
                continue
            escapes = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}
            out.append(escapes.get(token[index + 1], token[index + 1]))
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _header_paths(rest, limit):
    """The file paths of one patch header line, unquoted and prefix-stripped.

    The first `limit` whitespace-separated tokens of a `diff --git`, `---` or
    `+++` header name the file; the `a/` or `b/` prefix and the `/dev/null`
    side of a file creation or deletion are dropped.
    """
    paths = set()
    for token in _line_tokens(rest)[:limit]:
        path = _unquote_path(token)
        if path.startswith("a/") or path.startswith("b/"):
            path = path[2:]
        if path and path != "/dev/null":
            paths.add(path)
    return paths


def _old_hunk_range(line):
    """(start, count) the old side of an `@@ -a,b +c,d @@` header announces.

    A range without a count is one line; a header that does not parse
    announces no lines.
    """
    tokens = line.split()
    token = next((item for item in tokens[1:3] if item.startswith("-")), None)
    if token is None:
        return 0, 0
    start, _comma, count = token[1:].partition(",")
    if not start.isdigit() or (count and not count.isdigit()):
        return 0, 0
    return int(start), int(count) if count else 1


def _hunk_counts(line):
    """(old lines, new lines) an `@@ -a,b +c,d @@` header announces, for
    skipping the hunk body; a header that does not parse announces none. The
    same count replay.py uses when it walks a patch."""
    tokens = line.split()
    counts = []
    for sign in ("-", "+"):
        token = next((item for item in tokens[1:3] if item.startswith(sign)), None)
        if token is None:
            return 0, 0
        _start, _comma, count = token[1:].partition(",")
        if count and not count.isdigit():
            return 0, 0
        counts.append(int(count) if count else 1)
    return counts[0], counts[1]


def _patch_old_sites(fix_patch):
    """[(basenames, old start, old end)] for each hunk of each file the patch names.

    `basenames` is a frozenset of the basenames of every path the patch names
    for the file, both sides of a rename included, so a finding on either
    name matches. The range is the hunk's old-side lines, (start, end) with
    end exclusive; a hunk that announces no old lines (a new-file hunk) adds
    no entry, since no pre-fix line exists for a finding to point at. Hunk
    bodies are skipped by the line counts in their headers, so a removed line
    that reads like a header is content, never a path.
    """
    sites = []
    names = set()
    old_left = new_left = 0
    for raw in str(fix_patch).splitlines():
        line = raw.rstrip("\r")
        if old_left > 0 or new_left > 0:
            if line.startswith("\\"):
                continue
            if line.startswith("-"):
                old_left -= 1
            elif line.startswith("+"):
                new_left -= 1
            else:
                old_left -= 1
                new_left -= 1
            continue
        if line.startswith("@@"):
            start, count = _old_hunk_range(line)
            if count > 0:
                basenames = frozenset(Path(name).name for name in names)
                sites.append((basenames, start, start + count))
            old_left, new_left = _hunk_counts(line)
            continue
        if line.startswith("diff --git "):
            names = _header_paths(line[len("diff --git "):], 2)
        elif line.startswith("--- "):
            names = _header_paths(line[4:], 1)
        elif line.startswith("+++ "):
            names |= _header_paths(line[4:], 1)
    return sites


def _location_match(sites, file_path, line):
    """True when `file_path` and `line` name a file and an old-side line a
    patch hunk announces, within the ablation harness's window."""
    base = Path(file_path).name
    for names, start, end in sites:
        if base in names and start - ablation.LINE_WINDOW <= line <= end - 1 + ablation.LINE_WINDOW:
            return True
    return False


# ------------------------------------------------------------ the tester-pre


def _run_marker_files(failing):
    """The test files of every `<run FILES exit CODE>` marker in `failing`:
    the files of a test batch whose run errored, so none of their outcomes
    in that state is known."""
    files = set()
    for item in failing:
        match = RUN_MARKER.match(item)
        if match:
            files.update(name for name in match.group(1).split(",") if name)
    return files


def _test_file(test_id):
    """The file part of a pytest test id."""
    return test_id.split("::", 1)[0]


def _tester_pre_verdict(records):
    """(verdict, catches, alarms, ungraded, preexisting, unstable) of one
    bug's tester-pre records.

    The pre-build tester runs the repository's existing suite on the buggy
    and the fixed state. A test id failing only on the fixed state is an
    alarm; a test id failing on both states is preexisting, a test the
    project's suite already fails, counted apart from catches and alarms. A
    test id failing only on the buggy state is a catch, unless its outcome in
    the fixed state is unknown: the record carries fixed_apply_error, or the
    test's file belongs to a batch whose fixed-state run errored. Those, a
    fixed-only failure whose buggy-state batch errored, every
    `<run ...>` marker itself and a crashed pytest-xdist worker's id
    (`gw0`), are ungraded. A one-state failure listed in the record's
    `unstable` ids, whose outcome replay's rerun did not reproduce, counts
    as unstable, neither catch nor alarm. The most-runs rule runs over
    every record of the station: a record is a run that caught when it holds
    at least one catch test, and a failed record is a run that did not catch.
    The verdict is ungraded only when every record is one-state.
    """
    catches = alarms = ungraded = preexisting = unstable = 0
    caught_runs = 0
    all_one_state = True
    for record in records:
        if record.get("status") != "ok":
            all_one_state = False
            continue
        tests = record.get("tests")
        if not isinstance(tests, dict):
            all_one_state = False
            continue
        one_state = "fixed_apply_error" in tests
        if not one_state:
            all_one_state = False
        buggy = {item for item in (tests.get("buggy_failing") or []) if isinstance(item, str)}
        fixed = {item for item in (tests.get("fixed_failing") or []) if isinstance(item, str)}
        rerun_changed = {item for item in (tests.get("unstable") or []) if isinstance(item, str)}
        buggy_errored = _run_marker_files(buggy)
        fixed_errored = _run_marker_files(fixed)
        record_catches = 0
        for test_id in sorted(buggy | fixed):
            if RUN_MARKER.match(test_id) or XDIST_WORKER.match(test_id):
                ungraded += 1
            elif test_id in fixed and test_id in buggy:
                preexisting += 1
            elif test_id in rerun_changed:
                unstable += 1
            elif test_id in fixed:
                if _test_file(test_id) in buggy_errored:
                    ungraded += 1
                else:
                    alarms += 1
            elif one_state or _test_file(test_id) in fixed_errored:
                ungraded += 1
            else:
                catches += 1
                record_catches += 1
        if record_catches:
            caught_runs += 1
    if records and all_one_state:
        return UNGRADED, catches, alarms, ungraded, preexisting, unstable
    return _most_runs(len(records), caught_runs), catches, alarms, ungraded, preexisting, unstable


def _most_runs(total, caught_runs):
    """The fixed stability rule: caught only when most runs caught.

    At least one but not most is unstable, none is not caught; a failed
    record is already part of `total` as a run that did not catch.
    """
    if total == 0:
        return NOT_CAUGHT
    if caught_runs > total - caught_runs:
        return CAUGHT
    if caught_runs > 0:
        return UNSTABLE
    return NOT_CAUGHT


# ------------------------------------------------------------ the checking findings


def _reply_findings(runs_dir, record):
    """The FINDING lines of one builder-review record's reply files.

    The record's `replies` field names files relative to DIR, in the order
    the record writes them; each file's FINDING lines parse with the same
    rule the sessions were told to write, and come back as
    [(path, line, claim)] in that order. A reply path that cannot be
    resolved or read inside DIR adds nothing, exactly like a missing one.
    """
    replies = record.get("replies")
    if not isinstance(replies, dict):
        return []
    root = Path(runs_dir).resolve()
    found = []
    for relative in replies.values():
        if not isinstance(relative, str) or not relative.strip():
            continue
        try:
            target = (root / relative).resolve()
            if not target.is_relative_to(root):
                continue
            text = target.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
        found.extend(ablation.parse_findings(text))
    return found


def _judge_payload(bug, file_path, line, claim, fix_patch):
    """The JSON object one judge call receives for one finding."""
    return {"bug": bug, "file": file_path, "line": line, "claim": claim, "fix_patch": fix_patch}


def _single_reply_text(runs_dir, record):
    """The text of a record's single reply file, resolved inside DIR.

    The tester-post and validator records carry `reply`, one path relative
    to DIR; the same discipline as the review's reply files: a path that
    escapes DIR, cannot be read or holds a null byte comes back empty,
    exactly like a missing reply.
    """
    relative = record.get("reply")
    if not isinstance(relative, str) or not relative.strip():
        return ""
    root = Path(runs_dir).resolve()
    try:
        target = (root / relative).resolve()
        if not target.is_relative_to(root):
            return ""
        return target.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return ""


_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*)$")


def _heading_section(text, title, max_level):
    """The lines under the first heading whose text starts with `title`, up
    to the next heading of level `max_level` or shallower; empty when there
    is none. The same section rule the station report parser uses."""
    lines = (text or "").splitlines()
    start = None
    for index, line in enumerate(lines):
        match = _HEADING.match(line)
        if start is None:
            if match and match.group(2).strip().lower().startswith(title.lower()):
                start = index + 1
        elif match and len(match.group(1)) <= max_level:
            return "\n".join(lines[start:index])
    if start is None:
        return ""
    return "\n".join(lines[start:])


_TOP_BULLET = re.compile(r"^[-*][ \t]+(.*\S)")
_NONE_ITEM = re.compile(r"^\W*(none|no\s+bugs?|n/a)\b", re.IGNORECASE)
_BUG_MARKER = re.compile(r"^\W*\[bug\]\W*", re.IGNORECASE)
_SITE = re.compile(r"(\S+?):(\d+)")


def _bug_findings(text):
    """`[(path, line, claim)]` for the bug bullets of one report section.

    The tester's Bugs Found and the validator's Unfixed Bugs write one
    top-level bullet per bug, the shape the station report parser counts: a
    bullet starting in the line's first column, with any indented lines
    under it belonging to it. A bullet reading none, no bugs or n/a is not a
    finding. The claim is the bullet's text and its indented lines joined,
    with a leading [Bug] template marker and emphasis stripped; the site is
    the first path:line the block names. The claim is what the judge reads;
    the site feeds the location count only. A block with no site is a
    finding with an empty path and line 0: the claim still grades, the
    location never matches.
    """
    blocks = []
    for raw in (text or "").splitlines():
        if not raw.strip():
            continue
        item = _TOP_BULLET.match(raw)
        if item:
            blocks.append([item.group(1)])
        elif blocks and raw[:1] in (" ", "\t"):
            blocks[-1].append(raw.strip())
    found = []
    for block in blocks:
        if _NONE_ITEM.match(block[0]):
            continue
        claim = " ".join(block)
        claim = _BUG_MARKER.sub("", claim).replace("**", "").strip()
        site = _SITE.search(" ".join(block).replace("`", ""))
        if site:
            found.append((site.group(1), int(site.group(2)), claim))
        else:
            found.append(("", 0, claim))
    return found


def _fail_rows(text):
    """The Phase Results table rows that signal a failure, the rows the
    validator's report writes when a check failed.

    A row counts when one of its cells starts with FAIL or holds a checks
    count N/M with N below M. Each row is one finding whose claim is the
    row's text and whose site is empty: the row names the task's status,
    not the defect's place.
    """
    rows = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        for cell in stripped.strip("|").split("|")[1:]:
            if re.match(r"^\W*FAIL\b", cell, re.IGNORECASE):
                rows.append(stripped)
                break
            checks = re.match(r"^\W*(\d+)\s*/\s*(\d+)\b", cell)
            if checks and int(checks.group(1)) < int(checks.group(2)):
                rows.append(stripped)
                break
    return rows


def _check_findings(runs_dir, record):
    """`[(path, line, claim)]` for one checking record, in its report's own shape.

    A builder-review finding is a FINDING line of the reply files its
    `replies` field names. A tester-post finding is a top-level bullet of the
    reply's Bugs Found section. A validator finding is a top-level bullet
    of the reply's Unfixed Bugs section or a failing Phase Results row. A
    record of any other station carries no findings.
    """
    station = record.get("station")
    if station == "builder-review":
        return _reply_findings(runs_dir, record)
    reply = _single_reply_text(runs_dir, record)
    if station == "tester-post":
        return _bug_findings(ablation.bugs_section(reply))
    if station == "validator":
        findings = _bug_findings(_heading_section(reply, "Unfixed Bugs", 6))
        findings.extend(("", 0, row) for row in _fail_rows(_heading_section(reply, "Phase Results", 3)))
        return findings
    return []


def _run_judge(argv, payload):
    """The verdict of one fixture judge call: "catch", "alarm" or None.

    The command receives the finding's JSON object on stdin and must print
    one JSON object with a verdict in VERDICTS on stdout; any other exit or
    answer is a failed grade, which counts nowhere rather than fabricating a
    verdict.
    """
    try:
        proc = subprocess.run(
            argv, input=json.dumps(payload), capture_output=True, text=True,
            timeout=JUDGE_TIMEOUT, **launch.NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        reply = json.loads(proc.stdout)
    except ValueError:
        return None
    verdict = reply.get("verdict") if isinstance(reply, dict) else None
    return verdict if verdict in VERDICTS else None


_JUDGE_PROMPT = (
    "You grade one code-review finding against the real fix of a bug. The finding states a "
    "problem at one file and line; the fix patch is the ground truth of what was actually "
    "wrong.\n\n"
    "Grade the finding catch only when its stated problem is the defect the fix repairs: the "
    "claim describes what was actually wrong, so a reader acting on it would make the fix. "
    "Grade the finding alarm when its claim states a different problem the fix does not repair, "
    "is too vague to act on, or is wrong about the code, even when it points at the same file "
    "and line.\n\n"
    "Finding:\n%s\n\n"
    "Fix patch:\n```diff\n%s\n```\n\n"
    'Reply with one JSON object and nothing else: {"verdict": "catch"} or {"verdict": "alarm"}.'
)


def _model_judge(runs_dir, payload):
    """The verdict of the real model path for one finding; None on failure.

    The judge runs through the headless launcher like the harness's other
    sessions, with the finding and the fix patch in the prompt, and must
    answer with the same one-object verdict. A session that ends at the usage
    limit or reaches no model stops the whole grade run through the named
    exceptions; any other ending is a failed grade.
    """
    finding = "%s:%d: %s" % (payload["file"], payload["line"], payload["claim"])
    prompt = _JUDGE_PROMPT % (finding, payload["fix_patch"])
    result = launch.run_session(
        runs_dir, prompt, repo_root=REPO_ROOT, extra_args=["--model", JUDGE_MODEL],
        timeout=JUDGE_TIMEOUT,
    )
    if result.status == launch.USAGE_LIMIT:
        tail = " (resets at %s)" % result.resets_at if result.resets_at else ""
        raise UsageLimit("usage limit reached%s" % tail)
    if result.status == launch.MODEL_UNREACHABLE:
        raise ModelUnreachable("a judge session reached no model")
    if result.status != launch.DONE:
        return None
    finals = [event for event in result.events if event.get("type") == "result"]
    reply = finals[-1].get("result") if finals else None
    if not isinstance(reply, str):
        return None
    candidate = reply.strip()
    fenced = re.match(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", candidate, re.DOTALL)
    if fenced:
        candidate = fenced.group(1)
    try:
        parsed = json.loads(candidate)
    except ValueError:
        return None
    verdict = parsed.get("verdict") if isinstance(parsed, dict) else None
    return verdict if verdict in VERDICTS else None


def _check_grade(records, builders, runs_dir, row, judge, station):
    """The claim and location grading of one bug's checking-station records.

    Returns a dict with `claim` and `location` (the most-runs verdicts over
    the graded runs), `claim_runs` and `location_runs` (the runs that
    caught under each grading), `alarms` (the findings the judge called
    alarm plus every finding of a passing attempt), `findings` (the
    findings the judge graded, in sample order), `judge_errors` (the
    findings that got no verdict), `graded_runs` (the runs whose attempt
    was graded) and `not_graded` ((run, reason) for the runs that were
    not).

    Each record grades by its run's builder attempt, read from `builders`.
    On a fails-hidden-test attempt the record's findings go one by one
    through the judge: the claim verdict comes from `judge`, the location
    verdict from the fix patch's old-side lines, and a record catches
    under a grading when at least one of its findings does. On a
    passes-hidden-test attempt every finding is a false alarm and no
    finding is a catch under either grading, since the attempt holds no
    bug to catch; the judge never runs on them and they never enter
    `findings`, so the human sample and the agreement never see them. A
    run whose attempt is no-change or not-built, whose builder record is
    missing or failed, or whose check record replay recorded skipped, is
    not graded and lands in `not_graded`; its runs stay out of the
    most-runs denominator. A failed check record on a graded attempt is a
    run that did not catch. A record whose findings all got no verdict is
    ungraded, not a run that did not catch; when every graded record is
    ungraded, the claim verdict is ungraded. Each finding in `findings`
    carries its finding id, run, station, fields, judge verdict and the
    row's fix patch; the finding id is BUG:STATION:RUN:SEQ with SEQ the
    finding's 1-based order over the station's graded records sorted by
    run, so a finding that got no verdict leaves a gap instead of
    renumbering the sample.
    """
    fix_patch = row.get("fix_patch") or row.get("patch")
    if not isinstance(fix_patch, str):
        fix_patch = ""
    sites = _patch_old_sites(fix_patch)
    claim_runs = location_runs = alarms = judge_errors = graded_runs = 0
    findings = []
    not_graded = []
    sequence = 0
    all_ungraded = True
    for record in records:
        run = _run_key(record)
        grade, reason = _attempt_grade(builders, run)
        if record.get("status") == "skipped":
            not_graded.append((run, reason or "check skipped"))
            continue
        if grade is None:
            not_graded.append((run, reason))
            continue
        graded_runs += 1
        if record.get("status") != "ok":
            all_ungraded = False
            continue
        bug = record.get("bug")
        record_claim = record_location = False
        record_findings = record_verdicts = 0
        for file_path, line, claim in _check_findings(runs_dir, record):
            sequence += 1
            record_findings += 1
            if grade == PASSES_HIDDEN_TEST:
                alarms += 1
                continue
            verdict = judge(_judge_payload(bug, file_path, line, claim, fix_patch))
            if verdict in VERDICTS:
                record_verdicts += 1
                findings.append({
                    "finding_id": "%s:%s:%s:%d" % (bug, station, run, sequence),
                    "station": station,
                    "run": run,
                    "bug": bug,
                    "file": file_path,
                    "line": line,
                    "claim": claim,
                    "verdict": verdict,
                    "fix_patch": fix_patch,
                })
            else:
                judge_errors += 1
            if verdict == CATCH:
                record_claim = True
            elif verdict == ALARM:
                alarms += 1
            if _location_match(sites, file_path, line):
                record_location = True
        if record_location:
            location_runs += 1
        if record_findings and record_verdicts == 0 and grade != PASSES_HIDDEN_TEST:
            # Every finding this record produced got no verdict; the record
            # is ungraded, not a run that did not catch.
            continue
        all_ungraded = False
        if record_claim:
            claim_runs += 1
    if graded_runs and all_ungraded:
        claim_verdict = UNGRADED
    else:
        claim_verdict = _most_runs(graded_runs, claim_runs)
    return {
        "claim": claim_verdict,
        "location": _most_runs(graded_runs, location_runs),
        "claim_runs": claim_runs,
        "location_runs": location_runs,
        "alarms": alarms,
        "findings": findings,
        "judge_errors": judge_errors,
        "graded_runs": graded_runs,
        "not_graded": not_graded,
    }


# ------------------------------------------------------------ the sample


def _write_sample(runs_dir, findings):
    """Write DIR/human-sample.jsonl with every model-graded finding.

    One row per finding in sample order, the fields the human grader needs
    and nothing else; the judge's verdict never enters the file. The order is
    deterministic (pool order, run order, then the reply files the record
    names), so the finding ids are stable across grade runs.
    """
    _write_keeping_previous(Path(runs_dir) / SAMPLE_NAME, [
        {
            "finding_id": finding["finding_id"],
            "bug": finding["bug"],
            "file": finding["file"],
            "line": finding["line"],
            "claim": finding["claim"],
            "fix_patch": finding["fix_patch"],
        }
        for finding in findings
    ])


def _write_verdicts(runs_dir, findings):
    """Write DIR/judge-verdicts.jsonl with the judge's verdict on every
    model-graded finding: {"finding_id", "bug", "station", "run",
    "verdict"} per row, in the sample's order, so per-run claim verdicts can
    be read back without running the judge again. The file sits apart from
    the human sample, which never carries a verdict."""
    _write_keeping_previous(Path(runs_dir) / VERDICTS_NAME, [
        {
            "finding_id": finding["finding_id"],
            "bug": finding["bug"],
            "station": finding["station"],
            "run": finding["run"],
            "verdict": finding["verdict"],
        }
        for finding in findings
    ])


def _write_keeping_previous(path, rows):
    """Write ROWS to PATH as JSON lines. An existing file whose content
    differs first moves to the next free STEM.N.jsonl beside it (N from 1),
    so the file of every earlier grade run stays on disk; a file whose
    content is already ROWS is left as it is."""
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    if path.exists():
        if path.read_text(encoding="utf-8") == text:
            return
        numbered = re.compile(re.escape(path.stem) + r"\.(\d+)" + re.escape(path.suffix))
        taken = [
            int(match.group(1))
            for match in (numbered.fullmatch(other.name) for other in path.parent.iterdir())
            if match
        ]
        path.rename(path.with_name("%s.%d%s" % (path.stem, max(taken, default=0) + 1, path.suffix)))
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _agreement(findings, grades):
    """(agree, graded) of the human grades covering the given findings.

    `findings` is the sampled findings, one dict per finding with its
    finding id and judge verdict; human grades change no count, only these
    two numbers.
    """
    verdicts = {finding["finding_id"]: finding["verdict"] for finding in findings}
    agree = graded = 0
    for finding_id, human_verdict in grades.items():
        if finding_id not in verdicts:
            continue
        graded += 1
        if human_verdict == verdicts[finding_id]:
            agree += 1
    return agree, graded


# ------------------------------------------------------------ the command


def _fixture_judge(argv):
    """A judge function over one shlex-split command, the --judge contract."""
    def judge(payload):
        return _run_judge(argv, payload)

    return judge


def _model_judge_factory(runs_dir):
    """A judge function over the real model path, one session per finding."""
    def judge(payload):
        return _model_judge(runs_dir, payload)

    return judge


def _print_check(bug, station, check, agree, graded):
    """Print one bug and station's verdict line.

    The audit gate is per bug and station: a claim grade prints only when
    at least one of the station's sampled findings carries a human grade,
    and an agreement below half of the graded sample demotes the claim
    grade to location-only, with the demotion printed. A claim grade of
    ungraded, from records whose findings all got no verdict, prints
    claim=ungraded where the claim verdict would otherwise be. The alarm
    count prints on every line: the findings a passing attempt produced
    are all alarms and carry no judge verdict, so the false-alarm count
    must print without a claim grade.
    """
    if check["claim"] == UNGRADED:
        print("%s %s claim=ungraded location=%s location-only=%d alarms=%d" % (
            bug, station, check["location"], check["location_runs"], check["alarms"]))
    elif graded == 0:
        print("%s %s no claim grade location=%s location-only=%d alarms=%d" % (
            bug, station, check["location"], check["location_runs"], check["alarms"]))
    elif agree * 2 < graded:
        print("%s %s claim demoted to location-only: agreement %d/%d "
              "location=%s location-only=%d alarms=%d" % (
            bug, station, agree, graded, check["location"], check["location_runs"], check["alarms"]))
    else:
        print("%s %s claim=%s location=%s claim-verified=%d "
              "location-only=%d alarms=%d" % (
            bug, station, check["claim"], check["location"], check["claim_runs"],
            check["location_runs"], check["alarms"]))


def _print_not_graded(bug, station, not_graded):
    """Print the runs of one bug and station that were not graded, one line
    per record, sorted by run."""
    for run, reason in sorted(not_graded):
        print("%s %s run %s not graded: %s" % (bug, station, run, reason))


def run(args):
    """Grade the replay records and print one line per bug and graded station.

    Bugs are graded in pool order. The sample file is rewritten before the
    human grades are read, so the agreement always compares the same finding
    ids. Returns the exit code.
    """
    runs_dir = Path(os.path.abspath(args.runs))
    rows = _read_pool(args.pool)
    records = _read_progress(runs_dir)
    if args.judge is not None:
        try:
            argv = shlex.split(args.judge)
        except ValueError as error:
            raise GradeError("--judge is not a command line: %s" % error) from error
        judge = _fixture_judge(argv)
    else:
        judge = _model_judge_factory(runs_dir)

    results = []
    all_findings = []
    for number, row in enumerate(rows, start=1):
        bug = row.get("instance_id")
        if not isinstance(bug, str) or not bug.strip():
            raise GradeError(f"the pool row {number} lacks an instance_id")
        bug = bug.strip()
        result = {"bug": bug}
        pre = _station_records(records, bug, "tester-pre")
        if pre:
            result["tester-pre"] = _tester_pre_verdict(pre)
        builders = _builder_records(records, bug)
        for station in CHECKING_STATIONS:
            check = _station_records(records, bug, station)
            if check:
                graded = _check_grade(check, builders, runs_dir, row, judge, station)
                result[station] = graded
                all_findings.extend(graded["findings"])
        results.append(result)
    _write_sample(runs_dir, all_findings)
    _write_verdicts(runs_dir, all_findings)
    grades = _read_human_grades(runs_dir)
    agree, human_graded = _agreement(all_findings, grades)
    for result in results:
        bug = result["bug"]
        pre = result.get("tester-pre")
        if pre is not None:
            verdict, catches, alarms, ungraded, preexisting, unstable = pre
            print("%s tester-pre %s catches=%d alarms=%d ungraded=%d preexisting=%d unstable=%d" % (
                bug, verdict, catches, alarms, ungraded, preexisting, unstable))
        for station in CHECKING_STATIONS:
            check = result.get(station)
            if check is None:
                continue
            if check["graded_runs"]:
                bug_agree, bug_graded = _agreement(check["findings"], grades)
                _print_check(bug, station, check, bug_agree, bug_graded)
            _print_not_graded(bug, station, check["not_graded"])
    if human_graded:
        print("agreement %d/%d of %d" % (agree, human_graded, len(all_findings)))
    judge_errors = sum(
        result[station]["judge_errors"]
        for result in results
        for station in CHECKING_STATIONS
        if station in result
    )
    if judge_errors:
        print("grade: %d finding(s) got no verdict from the judge" % judge_errors, file=sys.stderr)
    return 0


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="grade.py",
        description="Grade the replay records by what each finding claims against the real fix.",
    )
    verbs = parser.add_subparsers(dest="verb", required=True)
    run_parser = verbs.add_parser("run", help="grade one replay run and print the verdicts")
    run_parser.add_argument(
        "--runs", required=True,
        help="the replay run dir: progress.jsonl, the work/ reply files, and the sample files",
    )
    run_parser.add_argument("--pool", required=True, help="pool JSONL written by pool.py")
    run_parser.add_argument(
        "--judge", default=None,
        help="the claim judge, shlex-split into a command that reads one finding JSON on "
        "stdin and prints one verdict JSON on stdout; without it the real model path runs",
    )
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    try:
        return run(args)
    except UsageLimit as error:
        print("usage limit: %s; run the same command again to resume" % error, file=sys.stderr)
        return EXIT_USAGE_LIMIT
    except ModelUnreachable as error:
        print(
            "model unreachable: %s; sign the sandbox Claude config in again" % error,
            file=sys.stderr,
        )
        return EXIT_MODEL_UNREACHABLE
    except (GradeError, launch.Refused, OSError, ValueError) as error:
        print("grade: %s" % error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
