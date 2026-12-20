"""Adversarial tests for the conventions growth commands and the rule-length cap.

Aimed at what the implementation of `seen`, `add`, `retire` and the 6-line cap
does at its edges: which entries a recurrence may touch, what a rewrite keeps
byte for byte, what a rule body can smuggle past the cap, and whether the
repository's own store still loads under the cap.

Fixtures are throwaway vaults built by the helpers of `test_conventions_grow`;
`CLAUDE_PROJECT_DIR` points the vault lookup at them.
"""

import datetime
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import convlib  # noqa: E402
from test_conventions_grow import (  # noqa: E402
    REPO,
    check_rows,
    find_entry_file,
    make_vault,
    parse_entry_file,
    run_cli,
    run_dated,
    read_store_snapshot,
    write_entry,
)

ADD = [
    "conventions", "add", "--title", "Cite the rule id", "--summary", "reviews cite the id",
    "--paths", "plugin/cli/**", "--tier", "judgment", "--area", "cli", "--evidence",
    "plugin/cli/maincli.py:1 sample",
]


def replace_text(path, old, new):
    """Rewrite one file with `old` swapped for `new`, line endings forced to LF."""
    data = path.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(data.replace(old.encode(), new.encode()))


def convert_to_crlf(path):
    """Rewrite one file so every line ends in CRLF, whatever it had before."""
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))


class RepositoryStoreTests(unittest.TestCase):
    def test_every_entry_in_the_repositorys_own_store_loads_under_the_rule_cap(self):
        """Adversarial where: the cap is a validation rule over the whole
        store, so one existing entry with a long table above `Evidence:`
        turns `list`, `show`, `--for` and `validate` into exit 1 for the
        entire store, not just that file. A cap tested only on fixtures
        passes while the real store is unusable."""
        if not (REPO / ".compass" / "conventions").is_dir():
            self.skipTest("the repository's own convention store is not in this checkout")
        entries, errors = convlib.load_store(REPO / ".compass")
        self.assertEqual(errors, [])
        self.assertTrue(entries)
        root = make_vault(self)
        write_entry(root, "CONV-001", rule_lines=[f"line {i}" for i in range(7)])
        _, fixture_errors = convlib.load_store(root)
        self.assertEqual(len(fixture_errors), 1, fixture_errors)
        self.assertIn("6-line cap", fixture_errors[0])


class RetireTests(unittest.TestCase):
    def test_retiring_a_retired_entry_keeps_the_reason_it_already_has(self):
        """Adversarial where: `retire` sets `retired_reason` unconditionally,
        so a second retirement overwrites the first reason and the why is
        lost. The original reason must still
        be in the file whether the command refuses or appends."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-12-01"])
        self.assertEqual(run_cli(["conventions", "retire", "CONV-001", "--reason", "first reason"])[0], 0)
        run_cli(["conventions", "retire", "CONV-001", "--reason", "second reason"])
        self.assertIn("first reason", path.read_text(encoding="utf-8"))

    def test_retire_keeps_unknown_keys_and_the_crlf_line_endings_of_the_file(self):
        """Adversarial where: a rewrite that re-renders frontmatter drops
        keys it does not know and flips CRLF to LF. Every line outside
        `status`, `retired_reason` and `updated` must survive byte for byte."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-12-01"])
        replace_text(path, "area: cli\n", "area: cli\nowner: 'team: core # x'\n")
        convert_to_crlf(path)
        code, out, err = run_cli(["conventions", "retire", "CONV-001", "--reason", "contradicted"])
        self.assertEqual(code, 0, err)
        data = path.read_bytes()
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        self.assertIn(b"owner: 'team: core # x'\r\n", data)
        self.assertEqual(parse_entry_file(path)["status"], "retired")

    def test_a_reason_with_quotes_colons_hashes_and_backslashes_reads_back_unchanged(self):
        """Adversarial where: the reason is written into YAML by the
        command. An unescaped quote, colon or hash either breaks the
        frontmatter (the entry then fails to load) or reads back altered."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01"])
        reason = 'said "no": see C:\\x # note'
        code, out, err = run_cli(["conventions", "retire", "CONV-001", "--reason", reason])
        self.assertEqual(code, 0, err)
        self.assertEqual(parse_entry_file(find_entry_file(root, "CONV-001"))["retired_reason"], reason)

    def test_retire_with_the_id_after_the_flag_exits_1_and_changes_nothing(self):
        """Adversarial where: flag parsing starts at the second argument.
        `--reason x CONV-001` must be refused, not read as a reason-less
        retirement of an unknown id that half-applies."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-12-01"])
        before = read_store_snapshot(root)
        code, out, err = run_cli(["conventions", "retire", "--reason", "gone", "CONV-001"])
        self.assertEqual(code, 1, (out, err))
        self.assertIn("retire expects one CONV-NNN id", err)
        self.assertEqual(read_store_snapshot(root), before)
        code, out, err = run_cli(["conventions", "retire", "CONV-001", "--reason", "gone"])
        self.assertEqual(code, 0, err)
        self.assertNotEqual(read_store_snapshot(root), before)


class SeenTests(unittest.TestCase):
    def test_a_sighting_is_not_recorded_on_a_retired_entry(self):
        """Adversarial where: `seen` looks the id up in the whole store, so
        a retired entry silently gains a date and can even gain `escalated`,
        asking the human about a rule the evidence already contradicted. A
        retired entry must be left byte-identical (refused or no-op)."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", status="retired", seen=["2026-11-01", "2026-11-02"])
        active = write_entry(root, "CONV-002", seen=["2026-11-01"], slug="active")
        before = path.read_bytes()
        code, out, err = run_cli(["conventions", "seen", "CONV-001"])
        self.assertEqual(path.read_bytes(), before)
        self.assertNotIn("unknown subcommand", err)
        self.assertIn("CONV-001", out + err)
        self.assertIn("retired", out + err)
        active_before = active.read_bytes()
        code, out, err = run_cli(["conventions", "seen", "CONV-002"])
        self.assertEqual(code, 0, err)
        self.assertNotEqual(active.read_bytes(), active_before)

    def test_seen_keeps_unknown_keys_block_scalars_and_crlf_endings(self):
        """Adversarial where: the in-place field rewrite walks continuation
        lines of a replaced key. A folded scalar after `seen:` or a quoted
        value with a colon and a hash must survive, and a CRLF file must
        stay CRLF with no bare LF."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-11-01"])
        replace_text(path, "seen: [2026-11-01]\n",
                     "seen: [2026-11-01]\nowner: 'team: core # x'\nnote: >\n  folded\n  text\n")
        convert_to_crlf(path)
        code, out, err = run_cli(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        data = path.read_bytes()
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        self.assertIn(b"owner: 'team: core # x'\r\nnote: >\r\n  folded\r\n  text\r\n", data)
        self.assertEqual(len(parse_entry_file(path)["seen"]), 2)

    def test_seen_on_a_block_list_of_dates_replaces_the_whole_list_and_keeps_later_keys(self):
        """Adversarial where: a `seen:` written as a YAML block list spans
        several lines. Replacing only the first line leaves orphan `- date`
        lines that corrupt the next key or double the dates."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001")
        replace_text(path, "updated: 2026-11-02\n",
                     "updated: 2026-11-02\nseen:\n  - 2026-11-01\n  - 2026-11-05\nowner: core\n")
        code, out, err, today = run_dated(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("  - 2026-11", text)
        self.assertIn("owner: core\n", text)
        seen = parse_entry_file(path)["seen"]
        self.assertEqual(seen[:2], ["2026-11-01", "2026-11-05"])
        self.assertEqual(len(seen), 3)

    def test_duplicate_dates_already_in_seen_collapse_and_do_not_count_toward_escalation(self):
        """Adversarial where: escalation counts distinct dates. Three copies
        of one date plus today is two distinct dates, so the entry must not
        escalate and the stored list holds no repeated date."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", seen=["2026-11-01", "2026-11-01", "2026-11-01"])
        code, out, err, today = run_dated(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("escalated", out)
        self.assertNotIn("escalated", path.read_text(encoding="utf-8"))
        seen = parse_entry_file(path)["seen"]
        self.assertEqual(len(seen), len(set(seen)), seen)
        self.assertEqual(len(seen), 2)

    def test_an_unreadable_or_future_date_already_in_seen_exits_1_and_changes_nothing(self):
        """Adversarial where: the command validates the dates it reads
        before it rewrites them. A hand-edited `seen` with a non-date or a
        future date must stop the command with the file untouched, never be
        silently normalized away."""
        tomorrow = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
        for bad in ("notadate", tomorrow, "2026-02-30"):
            with self.subTest(bad=bad):
                root = make_vault(self)
                write_entry(root, "CONV-001", seen=["2026-11-01", bad])
                before = read_store_snapshot(root)
                code, out, err = run_cli(["conventions", "seen", "CONV-001"])
                self.assertEqual(code, 1, (out, err))
                self.assertIn("invalid seen date", err)
                self.assertIn("CONV-001-rule.md", err)
                self.assertEqual(read_store_snapshot(root), before)

    def test_seen_with_a_second_id_exits_1_and_changes_no_entry(self):
        """Adversarial where: `seen` takes exactly one id. Extra arguments
        silently ignored would record a sighting on the first id while the
        caller believes it recorded two."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-11-01"])
        write_entry(root, "CONV-002", seen=["2026-11-01"], slug="other")
        before = read_store_snapshot(root)
        code, out, err = run_cli(["conventions", "seen", "CONV-001", "CONV-002"])
        self.assertEqual(code, 1, (out, err))
        self.assertIn("seen expects one CONV-NNN id", err)
        self.assertEqual(read_store_snapshot(root), before)
        code, out, err = run_cli(["conventions", "seen", "CONV-001"])
        self.assertEqual(code, 0, err)
        self.assertNotEqual(read_store_snapshot(root), before)

    def test_seen_leaves_no_temporary_file_and_the_same_file_name_in_the_store(self):
        """Adversarial where: the rewrite goes through a temporary file next
        to the entry. A leftover temp file, or a changed file name, breaks
        the one-file-per-number promise of the store."""
        root = make_vault(self)
        write_entry(root, "CONV-001", seen=["2026-11-01"])
        names = set(read_store_snapshot(root))
        self.assertEqual(run_cli(["conventions", "seen", "CONV-001"])[0], 0)
        self.assertEqual(set(read_store_snapshot(root)), names)


class AddTests(unittest.TestCase):
    def test_a_body_that_hides_rule_lines_after_an_evidence_line_still_fails_the_cap(self):
        """Adversarial where: the cap counts lines above the first
        `Evidence:` line. A stdin body whose second line is `Evidence:`
        counts as two lines, and the other eight lines escape the cap once
        the command appends its own evidence below."""
        root = make_vault(self)
        body = "first\nEvidence:\n" + "\n".join(f"hidden {i}" for i in range(8)) + "\n"
        before = read_store_snapshot(root)
        code, out, err = run_cli(ADD, body)
        self.assertEqual(code, 1, (out, err))
        self.assertIn("rule body is rule text only", err)
        self.assertEqual(read_store_snapshot(root), before)

    def test_a_seven_line_body_with_blank_lines_still_counts_every_rule_line(self):
        """Adversarial where: the boundary sits between six and seven rule
        lines when blank lines separate paragraphs. A body of seven text
        lines split into two paragraphs must be refused with no file
        written, and one of six text lines in one paragraph must pass."""
        root = make_vault(self)
        before = read_store_snapshot(root)
        seven = "\n".join(f"line {i}" for i in range(4)) + "\n\n" + "\n".join(f"line {i}" for i in range(4, 7))
        code, out, err = run_cli(ADD, seven)
        self.assertEqual(code, 1, (out, err))
        self.assertIn("6-line cap", err)
        self.assertEqual(read_store_snapshot(root), before)
        six = "\n".join(f"line {i}" for i in range(6))
        code, out, err = run_cli(ADD, six)
        self.assertEqual(code, 0, err)

    def test_whitespace_only_stdin_exits_1_and_writes_no_file(self):
        """Adversarial where: the body is stripped before it is checked. A
        body of blanks and newlines is empty and must not become an active
        entry whose rule text is nothing."""
        root = make_vault(self)
        before = read_store_snapshot(root)
        code, out, err = run_cli(ADD, " \n\n\t\n")
        self.assertEqual(code, 1, (out, err))
        self.assertIn("add expects the rule body on stdin", err)
        self.assertEqual(read_store_snapshot(root), before)
        code, out, err = run_cli(ADD, "rule")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "CONV-001")

    def test_every_malformed_or_future_seen_date_exits_1_and_writes_no_file(self):
        """Adversarial where: `--seen` dates are written into the entry.
        A calendar-impossible, unpadded, trailing-space or future date must
        be refused before any file exists."""
        tomorrow = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
        for bad in ("2026-02-30", "2026-1-1", "2026-11-01 ", "20261101", tomorrow, ""):
            with self.subTest(bad=repr(bad)):
                root = make_vault(self)
                before = read_store_snapshot(root)
                code, out, err = run_cli([*ADD, "--seen", bad], "rule")
                self.assertEqual(code, 1, (out, err))
                self.assertIn("--seen", err)
                self.assertEqual(read_store_snapshot(root), before)

    def test_repeated_equal_and_unsorted_seen_dates_are_stored_sorted_and_unique_with_today(self):
        """Adversarial where: the entry's `seen` is the set of given dates
        plus today. Two equal `--seen` values, one equal to today and an
        out-of-order pair must come out sorted with each date once."""
        root = make_vault(self)
        today = datetime.date.today().isoformat()
        args = [*ADD, "--seen", "2026-11-05", "--seen", "2026-11-01", "--seen", "2026-11-05", "--seen", today]
        code, out, err = run_cli(args, "rule")
        self.assertEqual(code, 0, err)
        seen = parse_entry_file(find_entry_file(root, "CONV-001"))["seen"]
        self.assertEqual(seen, sorted({"2026-11-01", "2026-11-05", today}))

    def test_title_summary_and_evidence_with_yaml_specials_read_back_unchanged(self):
        """Adversarial where: the command writes title and summary into
        YAML. A colon, quote, hash or leading dash breaks the frontmatter or
        reads back changed; the entry must load and return the same text."""
        root = make_vault(self)
        title = 'Use "a: b" # not - [x]'
        summary = "- starts with a dash: and has # a hash"
        args = list(ADD)
        args[args.index("--title") + 1] = title
        args[args.index("--summary") + 1] = summary
        code, out, err = run_cli(args, "rule")
        self.assertEqual(code, 0, err)
        entry = parse_entry_file(find_entry_file(root, "CONV-001"))
        self.assertEqual(entry["title"], title)
        self.assertEqual(entry["summary"], summary)

    def test_a_title_with_no_ascii_letters_still_writes_one_file_with_a_usable_name(self):
        """Adversarial where: the file name is a slug of the title. A title
        of only non-ASCII or punctuation slugs to nothing, and the file must
        still be named `CONV-001-<something>.md`, not `CONV-001-.md`."""
        root = make_vault(self)
        args = list(ADD)
        args[args.index("--title") + 1] = "***"
        code, out, err = run_cli(args, "rule")
        self.assertEqual(code, 0, err)
        names = list(read_store_snapshot(root))
        self.assertEqual(len(names), 1, names)
        self.assertRegex(names[0], r"^CONV-001-[a-z0-9][a-z0-9-]*\.md$")

    def test_paths_trim_spaces_around_commas_and_refuse_an_empty_segment(self):
        """Adversarial where: `--paths` is split on commas. Spaces after a
        comma must not become part of a glob, and `a,,b` or a trailing
        comma must fail rather than store an empty glob that matches
        everything."""
        root = make_vault(self)
        args = list(ADD)
        args[args.index("--paths") + 1] = "plugin/cli/**, bench/*.py"
        code, out, err = run_cli(args, "rule")
        self.assertEqual(code, 0, err)
        self.assertEqual(parse_entry_file(find_entry_file(root, "CONV-001"))["paths"], ["plugin/cli/**", "bench/*.py"])
        for bad in ("a,,b", "a,", ",a", " "):
            with self.subTest(paths=bad):
                before = read_store_snapshot(root)
                args[args.index("--paths") + 1] = bad
                code, out, err = run_cli(args, "rule")
                self.assertEqual(code, 1, (out, err))
                self.assertIn("--paths", err)
                self.assertEqual(read_store_snapshot(root), before)

    def test_add_with_a_repeated_scalar_flag_or_an_unknown_flag_exits_1_and_writes_no_file(self):
        """Adversarial where: the flag parser pairs tokens two at a time. A
        repeated `--title` must not silently keep one, and an unknown flag
        must not be swallowed as a pair."""
        root = make_vault(self)
        before = read_store_snapshot(root)

        def check(argv, message):
            code, out, err = run_cli(argv, "rule")
            self.assertEqual(code, 1, (out, err))
            self.assertIn(message, err)
            self.assertEqual(read_store_snapshot(root), before)

        check_rows(self, {
            "repeated title": lambda: check(
                [*ADD, "--title", "Other"], "--title may only be given once"),
            "unknown flag": lambda: check([*ADD, "--colour", "red"], "unknown flag --colour"),
            "dangling flag": lambda: check([*ADD, "--seen"], "--seen expects a value"),
        })

    def test_the_next_id_follows_the_highest_number_across_gaps_and_two_digit_to_four_digit_ids(self):
        """Adversarial where: the next number is the maximum plus one, read
        as an integer. A store holding CONV-009 and CONV-100 must give
        CONV-101; a string maximum would give CONV-010."""
        root = make_vault(self)
        write_entry(root, "CONV-009")
        write_entry(root, "CONV-100", slug="big")
        code, out, err = run_cli(ADD, "rule")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "CONV-101")

    def test_an_unparseable_entry_elsewhere_in_the_store_does_not_let_add_reuse_its_number(self):
        """Adversarial where: allocation reads the loaded entries. If a
        broken file is skipped instead of stopping the command, its number
        is reused. Either the add refuses (exit 1, nothing written) or the
        new id differs from the broken file's CONV-004."""
        root = make_vault(self)
        write_entry(root, "CONV-001")
        broken = root / "conventions" / "CONV-004-broken.md"
        broken.write_text("---\ntitle: x\ntype: convention\nid: CONV-004\nstatus: bogus\n---\n\nbody\n",
                          encoding="utf-8")
        before = read_store_snapshot(root)
        code, out, err = run_cli(ADD, "rule")
        if code == 0:
            self.assertNotEqual(out.strip(), "CONV-004")
        else:
            self.assertIn("CONV-004-broken.md", err)
            self.assertEqual(read_store_snapshot(root), before)
        self.assertEqual(broken.read_bytes(), before["CONV-004-broken.md"])


class CapTests(unittest.TestCase):
    def test_a_crlf_entry_with_six_rule_lines_and_an_evidence_heading_loads(self):
        """Adversarial where: the cap finds `Evidence:` with a line-anchored
        pattern. A CRLF file whose `\\r` stays on the heading line would not
        match, count the evidence and record lines as rule lines, and reject
        a valid entry."""
        root = make_vault(self)
        path = write_entry(root, "CONV-001", rule_lines=[f"line {i}" for i in range(6)],
                           evidence=[f"e{i}" for i in range(10)])
        convert_to_crlf(path)
        entry, error = convlib.parse_entry(path)
        self.assertIsNone(error)
        self.assertEqual(entry["id"], "CONV-001")
        write_entry(root, "CONV-002", rule_lines=[f"line {i}" for i in range(7)],
                    evidence=[f"e{i}" for i in range(10)], slug="over")
        over = root / "conventions" / "CONV-002-over.md"
        convert_to_crlf(over)
        _, error = convlib.parse_entry(over)
        self.assertIn("6-line cap", error)

    def test_an_evidence_heading_with_trailing_spaces_or_markdown_heading_marks_ends_the_rule(self):
        """Adversarial where: the heading may carry trailing blanks or a
        `##` prefix. Each form must end the rule text so a six-line rule
        above a long evidence list loads."""
        for heading in ("Evidence:   ", "## Evidence:", "### Evidence:\t"):
            with self.subTest(heading=heading):
                root = make_vault(self)
                path = write_entry(root, "CONV-001", rule_lines=[f"line {i}" for i in range(6)],
                                   evidence=[f"e{i}" for i in range(10)])
                replace_text(path, "\nEvidence:\n", f"\n{heading}\n")
                entry, error = convlib.parse_entry(path)
                self.assertIsNone(error, heading)
                replace_text(path, "line 5\n", "line 5\nline 6\n")
                _, error = convlib.parse_entry(path)
                self.assertIn("6-line cap", error or "", heading)


if __name__ == "__main__":
    unittest.main()
