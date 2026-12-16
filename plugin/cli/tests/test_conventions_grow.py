"""Tests for TASK-507: corrections grow the conventions store.

The growth surface is three write subcommands of `compass conventions`
(`seen`, `add`, `retire`), a 6-line cap on the rule text that validation
enforces, and the capture pass's prose in `plugin/skills/extract-lessons/`.
Commands are dispatched through `maincli.main`, so a command that does not
exist yet fails each test on its own assertion and never at import; skill
text is read inside each test for the same reason.

Fixtures are throwaway vaults under `.compass/tmp/fixtures/`, and
`CLAUDE_PROJECT_DIR` points the vault lookup at them so the repository's own
store stays untouched. Dates come from the clock the commands read, taken
before and after the call so a midnight rollover cannot flake a test.

Adversarial themes: a recurrence must append one date and touch no other
line; the third date escalates once and the fourth stays quiet; the body cap
counts only the rule lines above `Evidence:`; a write that would produce an
entry the validator rejects must not reach disk; retirement keeps the file
and the number; the growth commands write only into the vault the environment
names; and the capture pass's prose keeps the second-sighting rule, the
escalation stop, the routing split and the report line.
"""

import datetime
import hashlib
import io
import os
import re
import shutil
import sys
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import convlib  # noqa: E402
import maincli  # noqa: E402
from commands import sync  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
SKILL_DIR = REPO / "plugin" / "skills" / "extract-lessons"
EM_DASH = "\u2014"
EN_DASH = "\u2013"


def make_vault(test_case):
    """A throwaway project with a minimal vault, so `validate` and `sync`
    stay quiet about everything except the conventions store."""
    base = REPO / ".compass" / "tmp" / "fixtures"
    base.mkdir(parents=True, exist_ok=True)
    project = base / uuid.uuid4().hex
    project.mkdir()
    test_case.addCleanup(shutil.rmtree, project, True)
    root = project / ".compass"
    (root / "meta").mkdir(parents=True)
    (root / "specs").mkdir()
    (root / "lessons").mkdir()
    (root / "index.md").write_text(
        "# Index\n\n## Specs\n\n## Plans\n\n## Research\n\n## Decisions\n\n"
        "## Lessons\n\n## Handoffs\n",
        encoding="utf-8",
    )
    (root / "meta" / "lessons-catalog.yaml").write_text("lessons:\n", encoding="utf-8")
    old = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(project)

    def restore():
        if old is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old

    test_case.addCleanup(restore)
    return root


def run_cli(argv, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
        try:
            code = maincli.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def run_dated(argv, stdin=""):
    """Run the CLI and return `(code, out, err, dates)` where `dates` holds
    today's date before and after the call."""
    before = datetime.date.today().isoformat()
    code, out, err = run_cli(argv, stdin)
    after = datetime.date.today().isoformat()
    return code, out, err, {before, after}


def write_entry(root, conv_id, status="active", seen=None, escalated=None,
                rule_lines=None, evidence=None, record_lines=None,
                summary="name locals snake_case", slug="rule"):
    """One convention file with the task's schema; `seen` is a list of ISO
    dates, `rule_lines` the rule text above `Evidence:`."""
    front = [
        f"title: Rule {conv_id}",
        "type: convention",
        f"id: {conv_id}",
        f"status: {status}",
        "tier: judgment",
        "paths: [plugin/cli/**]",
        "area: cli",
        "tags: [naming]",
        f'summary: "{summary}"',
        "created: 2026-11-01",
        "updated: 2026-11-02",
    ]
    if seen is not None:
        front.append(f"seen: [{', '.join(seen)}]")
    if escalated is not None:
        front.append(f"escalated: {escalated}")
    rule_lines = rule_lines if rule_lines is not None else [f"Rule text of {conv_id}."]
    evidence = evidence if evidence is not None else ["plugin/cli/maincli.py:1 sample"]
    body = "\n".join(rule_lines) + "\n\nEvidence:\n" + "\n".join(f"- {e}" for e in evidence) + "\n"
    if record_lines:
        body += "\n## Record (preserved)\n" + "\n".join(record_lines) + "\n"
    text = "---\n" + "\n".join(front) + "\n---\n\n" + body
    path = root / "conventions" / f"{conv_id}-{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def read_store_snapshot(root):
    """`{filename: bytes}` for every file in the store folder."""
    store = root / "conventions"
    if not store.is_dir():
        return {}
    return {p.name: p.read_bytes() for p in sorted(store.glob("*")) if p.is_file()}


def find_entry_file(root, conv_id):
    matches = sorted((root / "conventions").glob(f"{conv_id}*.md"))
    return matches[0] if matches else None


def parse_entry_file(path):
    entry, error = convlib.parse_entry(path)
    assert error is None, error
    return entry


def read_escalated_value(path):
    match = re.search(r"^escalated:\s*(\S+)\s*$", path.read_text(encoding="utf-8"), re.M)
    return match.group(1) if match else None


def list_lines_without(path, key):
    """The file's lines minus the frontmatter line that starts `key:`."""
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith(f"{key}:")]


def check_rows(test_case, cases):
    """Run every named case as its own subtest, collect each failure, and
    assert the collection is empty so one failing row cannot hide the rest."""
    failures = []
    for name, run in cases.items():
        with test_case.subTest(name=name):
            try:
                run()
            except Exception as exc:  # noqa: BLE001 - collected, not swallowed
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
    test_case.assertEqual(failures, [], "; ".join(failures))


class SeenTests(unittest.TestCase):
    def test_a_recurrence_appends_today_to_seen_and_changes_no_other_line_or_file(self):
        """Adversarial where: `seen` promises to append today and change
        nothing else. An implementation that also bumps `updated`, rewrites
        the body, or writes a second file for the recurrence passes a
        'seen grew' check while corrupting the rule."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-12-01"])
        other = write_entry(root, "CONV-002", seen=["2026-12-02"], slug="other")
        files_before = set(read_store_snapshot(root))
        other_before = other.read_bytes()
        code, out, err, today = run_dated(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        seen = parse_entry_file(path)["seen"]
        self.assertEqual(seen[0], "2026-12-01")
        self.assertEqual(len(seen), 2, seen)
        self.assertIn(seen[1], today)
        self.assertEqual(set(read_store_snapshot(root)), files_before)
        self.assertEqual(other.read_bytes(), other_before)
        self.assertNotIn("escalated", path.read_text(encoding="utf-8"))
        self.assertNotIn("escalated", out)

    def test_a_recurrence_leaves_updated_status_and_body_exactly_as_they_were(self):
        """Adversarial where: the line-level contract of `seen`. Every line
        other than `seen:` must be byte-identical afterwards, which catches
        an implementation that re-renders the whole frontmatter and drops a
        field, reorders tags, or stamps `updated`."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-12-01"])
        before = list_lines_without(path, "seen")
        code, _, err = run_cli(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        self.assertEqual(list_lines_without(path, "seen"), before)

    def test_a_recurrence_on_an_entry_with_no_seen_field_starts_the_list_with_today(self):
        """Adversarial where: boundary of the append, an entry that carries
        no `seen` yet (a mined entry the human approved). An
        implementation that indexes into a missing list crashes or writes
        nothing."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=None)
        code, _, err, today = run_dated(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        seen = parse_entry_file(path)["seen"]
        self.assertEqual(len(seen or []), 1, seen)
        self.assertIn(seen[0], today)

    def test_the_second_date_does_not_escalate(self):
        """Adversarial where: lower boundary of escalation. Two dates are a
        promotion, not a human question; an off-by-one that escalates at two
        asks the human about every new rule."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-12-01"])
        code, out, err = run_cli(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        self.assertIsNone(read_escalated_value(path))
        self.assertNotIn("escalated", out.lower())

    def test_the_third_date_sets_escalated_and_prints_it_exactly_once(self):
        """Adversarial where: the third dated sighting is the one event that
        spends human attention. The flag must land in the file with today's
        date and the command must print the escalation on one line, so the
        pass can report `escalated: CONV-NNN` once; zero prints loses the
        escalation and a double print reports it twice."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-12-01", "2026-12-02"])
        code, out, err, today = run_dated(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        self.assertIn(read_escalated_value(path), today)
        self.assertEqual(len(parse_entry_file(path)["seen"]), 3)
        flagged = [ln for ln in out.splitlines() if "escalated" in ln.lower()]
        self.assertEqual(len(flagged), 1, out)
        self.assertIn("CONV-001", flagged[0])

    def test_a_fourth_date_is_added_while_the_escalated_flag_and_date_stay_and_nothing_prints(self):
        """Adversarial where: a fourth exact repeat does not ask again. An
        implementation that re-sets `escalated` to today moves the date and
        re-prints, so the human is asked on every later recurrence."""
        root = make_vault(self)
        path = write_entry(
            root, "CONV-001",
            seen=["2026-12-01", "2026-12-02", "2026-12-03"], escalated="2026-12-03",
        )
        code, out, err, today = run_dated(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        seen = parse_entry_file(path)["seen"]
        self.assertEqual(len(seen), 4, seen)
        self.assertIn(seen[3], today)
        self.assertEqual(read_escalated_value(path), "2026-12-03")
        self.assertNotIn("escalated", out.lower())

    def test_seen_with_an_unknown_id_or_no_id_exits_1_and_writes_nothing(self):
        """Adversarial where: the pass hands `seen` an id from a stale log.
        An unknown id must fail with exit 1 (never 2, never a created
        file), and a missing id must fail the same way, leaving every store
        file byte-identical."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01"])
        before = read_store_snapshot(root)

        def check(argv, message):
            code, out, err = run_cli(argv)
            self.assertEqual(code, 1, (out, err))
            self.assertIn(message, err)
            self.assertNotIn("unknown subcommand", err)
            self.assertEqual(read_store_snapshot(root), before)

        check_rows(self, {
            "unknown id": lambda: check(
                ["conventions", "seen", "CONV-099"], "unknown convention CONV-099"),
            "no id": lambda: check(["conventions", "seen"], "seen expects one CONV-NNN id"),
        })
        code, out, err = run_cli(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        self.assertNotEqual(read_store_snapshot(root), before)


class BodyCapTests(unittest.TestCase):
    def check_validate(self, filename_id, rule_lines, record_lines=None, evidence=None):
        root = make_vault(self)
        path = write_entry(root, filename_id, rule_lines=rule_lines,
                           record_lines=record_lines, evidence=evidence)
        code, out, err = run_cli(["validate"])
        return path, code, out + err

    def test_six_rule_lines_pass_and_seven_fail_naming_the_file_and_the_cap(self):
        """Adversarial where: the cap's own boundary. Six lines above
        `Evidence:` is the last valid body and seven is the first invalid
        one; an off-by-one in either direction accepts an over-cap rule or
        rejects a full one. The failure must name the file and the number 6
        so the writer knows how far to compress."""
        rows = {}

        def check_six_rule_lines():
            _, code, text = self.check_validate("CONV-020", [f"Rule line {i}." for i in range(6)])
            self.assertEqual(code, 0, text)

        def check_seven_rule_lines():
            path, code, text = self.check_validate("CONV-021", [f"Rule line {i}." for i in range(7)])
            self.assertEqual(code, 1, text)
            line = next((ln for ln in text.splitlines() if path.name in ln), "")
            self.assertTrue(line, text)
            self.assertRegex(line, r"\b6\b")

        rows["six lines"] = check_six_rule_lines
        rows["seven lines"] = check_seven_rule_lines
        check_rows(self, rows)

    def test_evidence_and_the_preserved_record_do_not_count_toward_the_cap(self):
        """Adversarial where: the cap bounds only the rule text. A counter
        that measures the whole body fails every entry with a long evidence
        list, and one that includes the `## Record (preserved)` section
        makes compression impossible: displaced detail has nowhere to go
        without breaking the cap."""
        long_tail = {
            "record_lines": [f"displaced detail {i}" for i in range(30)],
            "evidence": [f"plugin/cli/file{i}.py:{i} sample" for i in range(15)],
        }
        _, code, text = self.check_validate(
            "CONV-022", [f"Rule line {i}." for i in range(6)], **long_tail)
        self.assertEqual(code, 0, text)
        path, code, text = self.check_validate(
            "CONV-024", [f"Rule line {i}." for i in range(7)], **long_tail)
        self.assertEqual(code, 1, text)
        self.assertIn(path.name, text)

    def test_an_over_cap_entry_fails_list_naming_the_file_like_any_schema_error(self):
        """Adversarial where: the cap lives in the shared parser, so every
        reader sees it. A cap enforced only in `validate` lets `list`,
        `--for` and the hook serve a body the validator calls invalid."""
        root = make_vault(self)
        path = write_entry(root, "CONV-023", rule_lines=[f"Rule line {i}." for i in range(7)])
        code, out, err = run_cli(["conventions", "list"])
        self.assertEqual(code, 1, out)
        self.assertIn(path.name, err)


ADD_FLAGS = [
    "--title", "Cite the rule id",
    "--summary", "reviews cite the convention id they apply",
    "--paths", "plugin/cli/**",
    "--tier", "judgment",
    "--area", "cli",
    "--evidence", "plugin/cli/maincli.py:1 and commit abc1234",
]
ADD_BODY = "A review names each applicable convention by its CONV-NNN id.\n"


def build_flags_without(flag):
    """`ADD_FLAGS` with `flag` and its value removed."""
    out, skip = [], False
    for token in ADD_FLAGS:
        if skip:
            skip = False
            continue
        if token == flag:
            skip = True
            continue
        out.append(token)
    return out


def build_flags_with(flag, value):
    out = build_flags_without(flag)
    return out + [flag, value]


class AddTests(unittest.TestCase):
    def test_add_writes_one_active_entry_with_the_next_id_prints_it_and_touches_nothing_else(self):
        """Adversarial where: allocation takes the highest id in the store,
        gaps and non-active entries included. The store holds CONV-001, a
        gap, a draft CONV-007 and a retired CONV-009, so the next id is
        CONV-010; an implementation that counts files (4) or active entries
        (1) reuses a live number, and one that skips retired entries reuses
        a retired number the Data rule keeps."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01"])
        write_entry(root, "CONV-007", status="draft", slug="draft")
        write_entry(root, "CONV-009", status="retired", slug="old")
        before = read_store_snapshot(root)
        code, out, err, today = run_dated(["conventions", "add", *ADD_FLAGS], ADD_BODY)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-010", out)
        after = read_store_snapshot(root)
        new_files = set(after) - set(before)
        self.assertEqual(len(new_files), 1, new_files)
        self.assertTrue(next(iter(new_files)).startswith("CONV-010"))
        for name, data in before.items():
            self.assertEqual(after[name], data, name)
        entry = parse_entry_file(find_entry_file(root, "CONV-010"))
        self.assertEqual(entry["id"], "CONV-010")
        self.assertEqual(entry["status"], "active")
        self.assertEqual(entry["tier"], "judgment")
        self.assertEqual(entry["area"], "cli")
        self.assertEqual(entry["title"], "Cite the rule id")
        self.assertEqual(entry["summary"], "reviews cite the convention id they apply")
        self.assertTrue(set(entry["seen"] or []) & today, entry["seen"])

    def test_add_with_only_a_retired_entry_in_the_store_never_reuses_its_number(self):
        """Adversarial where: the next-id scan ignores retired entries. A
        store whose only member is retired CONV-003 must hand out CONV-004,
        because a retired entry keeps its file and number."""
        root = make_vault(self)
        write_entry(root, "CONV-003", status="retired", slug="old")
        code, out, err = run_cli(["conventions", "add", *ADD_FLAGS], ADD_BODY)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-004", out)
        self.assertIsNotNone(find_entry_file(root, "CONV-004"))

    def test_add_into_a_missing_store_folder_creates_it_and_allocates_conv_001(self):
        """Adversarial where: boundary of the id allocator, a project that
        has never had a convention. A scan over a missing folder that
        raises, or that starts at 0, breaks the first rule a project
        grows."""
        root = make_vault(self)
        self.assertFalse((root / "conventions").exists())
        code, out, err = run_cli(["conventions", "add", *ADD_FLAGS], ADD_BODY)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-001", out)
        self.assertIsNotNone(find_entry_file(root, "CONV-001"))

    def test_add_reads_the_rule_from_stdin_and_puts_the_evidence_below_it(self):
        """Adversarial where: the body comes from stdin and the evidence from
        a flag, in the order the schema fixes (rule, then `Evidence:`). An
        implementation that ignores stdin writes an empty rule; one that
        writes evidence first puts the evidence inside the capped rule
        text."""
        root = make_vault(self)
        code, _, err = run_cli(["conventions", "add", *ADD_FLAGS], ADD_BODY)
        self.assertEqual(code, 0, err)
        text = find_entry_file(root, "CONV-001").read_text(encoding="utf-8")
        rule = ADD_BODY.strip()
        evidence = "plugin/cli/maincli.py:1 and commit abc1234"
        self.assertIn(rule, text)
        self.assertIn(evidence, text)
        self.assertLess(text.index(rule), text.index("Evidence:"))
        self.assertLess(text.index("Evidence:"), text.index(evidence))

    def test_an_added_rule_validates_clean_lists_and_is_fetched_for_a_governed_path(self):
        """Adversarial where: the written file must be readable by every
        consumer. A frontmatter the writer renders slightly off (a paths
        value as a bare string, a quoting slip in the summary) passes the
        write but fails `validate`, poisons `list` for the whole store, or
        never matches a path in `--for`."""
        root = make_vault(self)
        code, out, err = run_cli(["conventions", "add", *ADD_FLAGS], ADD_BODY)
        self.assertEqual(code, 0, err)
        code, out, err = run_cli(["validate"])
        self.assertEqual(code, 0, out + err)
        code, out, err = run_cli(["conventions", "list"])
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-001", out)
        code, out, err = run_cli(["conventions", "--for", "plugin/cli/maincli.py"])
        self.assertEqual(code, 0, err)
        self.assertIn("names each applicable convention", out)
        code, out, err = run_cli(["conventions", "--for", "docs/readme.md"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("CONV-001", out)

    def test_an_add_that_would_write_an_entry_validation_rejects_exits_1_and_writes_no_file(self):
        """Adversarial where: one bad `add` must not poison the store. Each
        row would produce a file `validate` names as an error (unknown tier,
        a 121-character summary, a 7-line rule) or lacks a required field;
        writing it anyway makes every later `list`, `--for` and hook exit 1
        for the whole project."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01"])
        before = read_store_snapshot(root)

        def check(flags, body, message):
            code, out, err = run_cli(["conventions", "add", *flags], body)
            self.assertEqual(code, 1, (out, err))
            self.assertIn(message, err)
            self.assertNotIn("unknown subcommand", err)
            self.assertEqual(read_store_snapshot(root), before)

        seven = "".join(f"Rule line {i}.\n" for i in range(7))
        check_rows(self, {
            "unknown tier": lambda: check(
                build_flags_with("--tier", "fuzzy"), ADD_BODY, "unknown tier"),
            "summary over 120 characters": lambda: check(
                build_flags_with("--summary", "s" * 121), ADD_BODY, "summary over 120 characters"),
            "seven rule lines": lambda: check(ADD_FLAGS, seven, "6-line cap"),
            "no summary": lambda: check(
                build_flags_without("--summary"), ADD_BODY, "missing required flags: --summary"),
            "no paths": lambda: check(
                build_flags_without("--paths"), ADD_BODY, "missing required flags: --paths"),
            "no title": lambda: check(
                build_flags_without("--title"), ADD_BODY, "missing required flags: --title"),
        })
        code, out, err = run_cli(["conventions", "add", *ADD_FLAGS], ADD_BODY)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-002", out)


class RetireTests(unittest.TestCase):
    REASON = "superseded: renamed to snake_case, see #12 (old rule)"

    def test_retire_sets_status_reason_and_updated_and_keeps_the_file_body_and_seen(self):
        """Adversarial where: retirement is a status flip, never a delete or
        a rewrite. The file must keep its path and number, the rule body and
        the `seen` dates, gain `retired_reason` verbatim (colon, comma and
        hash included, which a hand-written frontmatter writer can mangle)
        and move `updated` to today."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-12-01", "2026-12-02"])
        before_entry = parse_entry_file(path)
        files_before = set(read_store_snapshot(root))
        code, out, err, today = run_dated(
            ["conventions", "retire", "CONV-001", "--reason", self.REASON])
        self.assertEqual(code, 0, err)
        self.assertTrue(path.is_file())
        self.assertEqual(set(read_store_snapshot(root)), files_before)
        entry = parse_entry_file(path)
        self.assertEqual(entry["status"], "retired")
        self.assertEqual(entry["retired_reason"], self.REASON)
        self.assertIn(entry["updated"], today)
        self.assertEqual(entry["body"], before_entry["body"])
        self.assertEqual(entry["seen"], before_entry["seen"])
        self.assertEqual(entry["id"], "CONV-001")

    def test_a_retired_entry_leaves_the_default_list_and_stays_in_show_and_status_retired(self):
        """Adversarial where: the three read paths disagree about a retired
        rule. The default list must omit it, `list --status retired` must
        include it alone, and `show` must still print it with its reason;
        an implementation that deletes the entry or that hides it from
        `show` breaks the keep-the-number promise."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01", "2026-12-02"])
        write_entry(root, "CONV-002", slug="keeper")
        code, _, err = run_cli(["conventions", "retire", "CONV-001", "--reason", self.REASON])
        self.assertEqual(code, 0, err)

        def run_default_list():
            code, out, err = run_cli(["conventions", "list"])
            self.assertEqual(code, 0, err)
            self.assertNotIn("CONV-001", out)
            self.assertIn("CONV-002", out)

        def run_retired_list():
            code, out, err = run_cli(["conventions", "list", "--status", "retired"])
            self.assertEqual(code, 0, err)
            self.assertIn("CONV-001", out)
            self.assertNotIn("CONV-002", out)

        def show_retired_entry():
            code, out, err = run_cli(["conventions", "show", "CONV-001"])
            self.assertEqual(code, 0, err)
            self.assertIn(self.REASON, out)
            self.assertIn("retired", out)

        check_rows(self, {"default list": run_default_list, "retired list": run_retired_list, "show": show_retired_entry})

    def test_the_next_sync_drops_the_retired_entrys_identity_line_and_keeps_the_others(self):
        """Adversarial where: retirement must reach the start-here index.
        The generated line for CONV-001 must vanish at the next sync while
        CONV-002's stays; an implementation that edits only the entry leaves
        a retired rule in every agent's start-here file."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01", "2026-12-02"])
        write_entry(root, "CONV-002", slug="keeper")
        sync.sync(root)
        index = root / "conventions" / "index.md"
        self.assertIn("CONV-001", index.read_text(encoding="utf-8"))
        code, _, err = run_cli(["conventions", "retire", "CONV-001", "--reason", self.REASON])
        self.assertEqual(code, 0, err)
        sync.sync(root)
        text = index.read_text(encoding="utf-8")
        self.assertNotIn("CONV-001", text)
        self.assertIn("CONV-002", text)

    def test_retire_without_a_reason_or_for_an_unknown_id_exits_1_and_changes_nothing(self):
        """Adversarial where: a retirement with no reason loses the why the
        Data rule asks every retirement to keep, and an unknown id must not
        create or alter any file. Each row must exit 1 and leave the store
        byte-identical."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01"])
        before = read_store_snapshot(root)

        def check(argv, message):
            code, out, err = run_cli(argv)
            self.assertEqual(code, 1, (out, err))
            self.assertIn(message, err)
            self.assertNotIn("unknown subcommand", err)
            self.assertEqual(read_store_snapshot(root), before)

        check_rows(self, {
            "no reason flag": lambda: check(
                ["conventions", "retire", "CONV-001"], "missing required flags: --reason"),
            "empty reason": lambda: check(
                ["conventions", "retire", "CONV-001", "--reason", ""],
                "--reason expects a nonempty single-line value"),
            "unknown id": lambda: check(
                ["conventions", "retire", "CONV-099", "--reason", "gone"],
                "unknown convention CONV-099"),
            "no id": lambda: check(
                ["conventions", "retire", "--reason", "gone"], "retire expects one CONV-NNN id"),
        })
        code, out, err = run_cli(["conventions", "retire", "CONV-001", "--reason", "gone"])
        self.assertEqual(code, 0, err)
        self.assertIn("retired: CONV-001", out)


class VaultIsolationTests(unittest.TestCase):
    def test_growth_commands_write_only_into_the_vault_the_environment_names(self):
        """Adversarial where: the write commands resolve the vault from the
        working directory instead of `CLAUDE_PROJECT_DIR`, so a test or a
        hook running inside this repository grows the repository's own
        store. The real store is hashed before and after one run of every
        growth command against a fixture vault."""
        real = REPO / ".compass" / "conventions"

        def hash_real_store():
            h = hashlib.sha256()
            for p in sorted(real.glob("*")) if real.is_dir() else []:
                if p.is_file():
                    h.update(p.name.encode())
                    h.update(p.read_bytes())
            return h.hexdigest()

        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01", "2026-12-02"])
        before = hash_real_store()
        results = [
            run_cli(["conventions", "seen", "CONV-001"])[0],
            run_cli(["conventions", "add", *ADD_FLAGS], ADD_BODY)[0],
            run_cli(["conventions", "retire", "CONV-001", "--reason", "gone"])[0],
        ]
        self.assertEqual(hash_real_store(), before)
        self.assertEqual(results, [0, 0, 0])


def read_skill(test_case, name):
    path = SKILL_DIR / name
    test_case.assertTrue(path.is_file(), f"{path} does not exist")
    return path.read_text(encoding="utf-8")


def squash(text):
    return re.sub(r"\s+", " ", text).lower()


class CapturePassSkillTests(unittest.TestCase):
    def test_skill_step_6_hands_the_pass_to_the_conventions_step_file(self):
        """Adversarial where: the step file exists but nothing calls it, so
        the pass never reaches the conventions step. The skill's own step 6
        must name `conventions.md`."""
        skill = read_skill(self, "SKILL.md")
        step6 = re.search(r"### 6\..*?(?=\n### 7\.)", skill, re.S)
        self.assertIsNotNone(step6, "step 6 not found")
        self.assertIn("conventions.md", step6.group(0))

    def test_the_step_judges_recurrence_refinement_or_new_against_the_whole_store(self):
        """Adversarial where: the step judges only against active entries,
        so a rule the human already retired or an escalated draft is
        proposed as new again. The three verdicts and the draft and retired
        reach must all be stated."""
        body = squash(read_skill(self, "conventions.md"))
        for word in ("recurrence", "refinement", "new"):
            self.assertIn(word, body)
        self.assertRegex(body, r"draft.{0,80}retired|retired.{0,80}draft")

    def test_the_step_promotes_only_on_a_second_dated_sighting_and_logs_a_lone_one(self):
        """Adversarial where: one opinion becomes a rule. The step must say
        a new entry needs two dated sightings, that the first is read from
        prior extraction logs, that a lone sighting is logged without an
        entry, and that a review finding with evidence counts as one
        sighting."""
        body = squash(read_skill(self, "conventions.md"))
        self.assertRegex(body, r"second.{0,40}sighting")
        self.assertRegex(body, r"extraction log")
        self.assertRegex(body, r"(lone|single|one) sighting.{0,160}(without|no|not).{0,60}entry|"
                               r"(without|no|not).{0,60}entry.{0,160}(lone|single|one) sighting")
        self.assertRegex(body, r"review finding.{0,120}(one|1) sighting")

    def test_the_step_names_the_three_commands_and_stops_at_an_escalated_entry(self):
        """Adversarial where: the step forgets a command (so the agent
        hand-edits frontmatter) or lets the pass retire or edit an
        escalated entry, which the human alone decides."""
        body = squash(read_skill(self, "conventions.md"))
        for command in ("compass conventions seen", "compass conventions add",
                        "compass conventions retire"):
            self.assertIn(command, body)
        self.assertRegex(body, r"escalated.{0,200}never.{0,80}(retire|edit)|"
                               r"never.{0,80}(retire|edit).{0,120}escalated")

    def test_the_step_refines_in_place_under_the_six_line_cap_and_preserves_displaced_detail(self):
        """Adversarial where: a refinement that passes the cap by deleting
        detail, which the Data rule forbids. The step must state the 6-line
        cap and send displaced text to `## Record (preserved)`."""
        text = read_skill(self, "conventions.md")
        body = squash(text)
        self.assertRegex(body, r"\b6\b.{0,20}lines?|six.{0,20}lines?")
        self.assertIn("## Record (preserved)", text)
        self.assertRegex(body, r"in place")

    def test_the_step_routes_lesson_shaped_findings_to_lesson_write_and_asks_no_question(self):
        """Adversarial where: both stores fill from one candidate, or the
        pass stops to ask the human. The step must keep lesson-shaped
        candidates on `lesson-write` and say no step asks a question."""
        body = squash(read_skill(self, "conventions.md"))
        self.assertIn("lesson-write", body)
        self.assertRegex(body, r"(no|never).{0,40}(ask|question)")

    def test_the_report_line_carries_the_five_conventions_counts_in_order(self):
        """Adversarial where: the counts are reported in another order or
        missing, so the caller cannot tell added from seen. The exact field
        `conventions=<added>/<seen>/<refined>/<retired>/<escalated>` must
        sit in the step 9 line and be explained in the report file."""
        field = "conventions=<added>/<seen>/<refined>/<retired>/<escalated>"
        self.assertIn(field, read_skill(self, "SKILL.md"))
        report = read_skill(self, "report-and-close.md")
        self.assertIn(field, report)
        for word in ("added", "seen", "refined", "retired", "escalated"):
            self.assertRegex(report, rf"`?{word}`?\s*=")

    def test_the_step_file_contains_no_em_or_en_dash(self):
        """Adversarial where: shipped prose slips a dash character in,
        which the plan bans in everything a task writes."""
        text = read_skill(self, "conventions.md")
        self.assertNotIn(EM_DASH, text)
        self.assertNotIn(EN_DASH, text)


if __name__ == "__main__":
    unittest.main()
