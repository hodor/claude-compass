"""Tests for TASK-501's `convlib`, the one-file-per-convention parser
and validator behind the `conventions` command.

`plugin/cli/convlib.py` does not exist yet. Each test imports it at
call time, so the module's absence shows up as a per-test import error
(the red baseline this file pins until the lib lands) instead of a
whole-file collection error.

The pinned contract follows the repo's own parser shape
(`vaultlib.parse_frontmatter` returns `(data, error)`, visible in the
suite's demote tests): `convlib.parse_entry(path)` returns
`(entry, error)` - entry is a dict of the task's schema fields plus
the body, error is None for a valid file and a message naming the file
and the offending value otherwise. Ids are the file's `CONV-NNN`
prefix; the fixtures also carry `id:` in the frontmatter because the
plan's id sentence sits outside the frontmatter field list, so either
derivation reads the same value.

Adversarial themes: the parser hands the command every schema field,
optional ones included; frontmatter that fails to parse surfaces as an
error naming the file, never as an empty entry; and an enum value
outside the named set is rejected by name.
"""

import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load_convlib():
    import convlib

    return convlib


def make_vault(test_case):
    """A throwaway vault root. Fixtures live under `.compass/tmp/`, the
    plan's own fixture home, and a plain unique directory is used
    instead of `tempfile.mkdtemp()` because some hosts deny child
    processes any write under a temp-created root; the cleanup removes
    it."""
    base = Path(__file__).resolve().parents[3] / ".compass" / "tmp" / "fixtures"
    base.mkdir(parents=True, exist_ok=True)
    project = base / uuid.uuid4().hex
    project.mkdir()
    (project / ".compass").mkdir()
    test_case.addCleanup(shutil.rmtree, project, True)
    return project / ".compass"


def write(root, rel, body):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def entry_body(**overrides):
    """One convention file's full text. Every frontmatter key of the
    task's entry schema defaults to a valid value; pass `key=None` to
    omit a key and any other value to replace it. `extra` appends
    optional schema lines before the closing delimiter."""
    front = {
        "title": "Snake case names",
        "type": "convention",
        "id": "CONV-001",
        "status": "active",
        "tier": "mechanical",
        "paths": '[plugin/cli/**]',
        "area": "cli",
        "tags": "[naming]",
        "summary": '"name locals snake_case"',
        "created": "2026-12-05",
        "updated": "2026-12-05",
        "extra": "",
    }
    front.update(overrides)
    extra = front.pop("extra")
    lines = "\n".join(
        f"{key}: {value}" for key, value in front.items() if value is not None
    )
    if extra:
        lines += "\n" + extra
    return f"---\n{lines}\n---\n\nName locals snake_case; see maincli.py:1.\n"


def check_rows(test_case, cases):
    """Run every named case as its own subtest, collecting each row's
    failure message, and assert the collection is empty afterwards. One
    failing row cannot hide the rest, and the test method itself fails
    while any row failed, because pytest's SUBFAILED summary lines
    carry no status the checkpoint parser reads."""
    failures = []
    for name, run in cases.items():
        with test_case.subTest(name=name):
            try:
                run()
            except Exception as exc:  # noqa: BLE001 - collected, not swallowed
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
    test_case.assertEqual(failures, [], "; ".join(failures))


class ParseEntryTests(unittest.TestCase):
    def _check_parse_row(self, name, case):
        root = make_vault(self)
        conv_id = "CONV-001" if name.startswith("minimal") else "CONV-002"
        path = write(
            root,
            f"conventions/{conv_id}-{name.replace(' ', '-')}.md",
            case["body"],
        )
        entry, error = load_convlib().parse_entry(path)
        self.assertIsNone(error, error)
        self.assertEqual(entry["id"], conv_id)
        self.assertEqual(entry["type"], "convention")
        self.assertEqual(entry["status"], "active")
        self.assertEqual(entry["tier"], "mechanical")
        self.assertEqual(entry["area"], "cli")
        self.assertEqual(entry["tags"], ["naming"])
        self.assertEqual(entry["summary"], "name locals snake_case")
        self.assertEqual(entry["created"], "2026-12-05")
        self.assertEqual(entry["updated"], "2026-12-05")
        for key, want in case["expect"].items():
            if want is None:
                self.assertIsNone(entry.get(key))
            else:
                self.assertEqual(entry[key], want)
        self.assertIn("Name locals snake_case", entry["body"])
        self.assertIn("maincli.py:1", entry["body"])

    def test_parse_entry_returns_every_schema_field(self):
        """Adversarial where: the parser must hand the command every
        field the entry schema names, optional ones included. A parser
        that reads only the fields `list` and `show` need would
        silently drop `enforced_by` and `retired_reason` that other
        tasks read, and one that stops at the frontmatter would lose
        the rule text itself."""
        cases = {
            "minimal entry": {
                "body": entry_body(id="CONV-001"),
                "expect": {
                    "paths": ["plugin/cli/**"],
                    "seen": None,
                    "enforced_by": None,
                    "retired_reason": None,
                    "supersedes": None,
                },
            },
            "entry with every optional field": {
                "body": entry_body(
                    id="CONV-002",
                    paths='["plugin/cli/**", "*.md"]',
                    extra=(
                        'seen: ["2026-12-01", "2026-12-03"]\n'
                        'enforced_by: "config:ruff.toml N802"\n'
                        'retired_reason: "superseded by the formatter"\n'
                        "supersedes: CONV-001\n"
                    ),
                ),
                "expect": {
                    "paths": ["plugin/cli/**", "*.md"],
                    "seen": ["2026-12-01", "2026-12-03"],
                    "enforced_by": "config:ruff.toml N802",
                    "retired_reason": "superseded by the formatter",
                    "supersedes": "CONV-001",
                },
            },
        }
        check_rows(
            self,
            {name: (lambda n=name, c=case: self._check_parse_row(n, c)) for name, case in cases.items()},
        )

    def test_parse_entry_rejects_malformed_frontmatter_naming_file(self):
        """Adversarial where: frontmatter that fails to parse must
        surface as an error naming the file, never as an empty entry.
        A parser that swallows the YAML error would let `validate`
        report a clean store over a file whose rule nobody can read."""
        convlib = load_convlib()
        root = make_vault(self)
        path = write(
            root,
            "conventions/CONV-001-broken.md",
            "---\ntitle: [unclosed\n---\n\nbody\n",
        )
        entry, error = convlib.parse_entry(path)
        self.assertIsNone(entry)
        self.assertTrue(error)
        self.assertIn(path.name, error)

    def _check_unknown_enum_row(self, name, overrides, bad_value):
        root = make_vault(self)
        path = write(
            root,
            f"conventions/CONV-001-{name.replace(' ', '-')}.md",
            entry_body(**overrides),
        )
        entry, error = load_convlib().parse_entry(path)
        self.assertIsNone(entry)
        self.assertTrue(error)
        self.assertIn(path.name, error)
        self.assertIn(bad_value, error)

    def test_parse_entry_rejects_unknown_status_or_tier_naming_file_and_value(self):
        """Adversarial where: an enum value outside the named set must
        be rejected by name - the file and the offending value - so the
        human fixing the entry sees which field is wrong without
        opening the file. Accepting `stale` or `fuzzy` would grow the
        status set by typo."""
        cases = {
            "unknown status": ({"status": "stale"}, "stale"),
            "unknown tier": ({"tier": "fuzzy"}, "fuzzy"),
        }
        check_rows(
            self,
            {
                name: (lambda n=name, o=overrides, b=bad_value: self._check_unknown_enum_row(n, o, b))
                for name, (overrides, bad_value) in cases.items()
            },
        )


class PostBuildAdversarialTests(unittest.TestCase):
    def test_parse_entry_undecodable_file_returns_error_naming_file(self):
        """Adversarial where: a store file that is not valid UTF-8 must come
        back as (None, error) naming the file, the parse_entry contract for
        every failing file. A UnicodeDecodeError is a ValueError, so it
        escapes the OSError catch around read_vault_text and one bad entry
        crashes every reader that walks the store instead of being named."""
        convlib = load_convlib()
        root = make_vault(self)
        path = root / "conventions" / "CONV-030-bad-encoding.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"---\ntitle: Bad\n---\nbody \xff\xfe\n")
        try:
            entry, error = convlib.parse_entry(path)
        except UnicodeDecodeError as exc:
            self.fail(f"parse_entry raised instead of naming the file: {exc}")
        self.assertIsNone(entry)
        self.assertTrue(error)
        self.assertIn(path.name, error)

    def test_parse_entry_rejects_a_summary_that_parses_as_a_list(self):
        """Adversarial where: the summary is the identity line, a scalar, so
        a summary YAML reads as a non-empty list (say `summary: [sic]`) must
        fail naming the file the way the empty list does. Only `[]` is
        refused today; any other list sails through and list, show and
        --json then print a Python repr where the identity line belongs."""
        convlib = load_convlib()
        root = make_vault(self)
        path = write(
            root,
            "conventions/CONV-031-list-summary.md",
            entry_body(id="CONV-031", summary="[sic]"),
        )
        entry, error = convlib.parse_entry(path)
        self.assertIsNone(entry)
        self.assertTrue(error)
        self.assertIn(path.name, error)

    def _check_cap_row(self, length, over):
        convlib = load_convlib()
        root = make_vault(self)
        path = write(
            root,
            f"conventions/CONV-032-cap-{length}.md",
            entry_body(id="CONV-032", summary='"' + ("x" * length) + '"'),
        )
        entry, error = convlib.parse_entry(path)
        if over:
            self.assertIsNone(entry)
            self.assertTrue(error)
            self.assertIn(path.name, error)
            self.assertIn("120", error)
        else:
            self.assertIsNone(error, error)
            self.assertEqual(len(entry["summary"]), 120)

    def test_parse_entry_summary_cap_cuts_at_the_120_character_boundary(self):
        """Adversarial where: the task's identity-line cap of 120 characters
        must cut exactly at the boundary: 120 parses and 121 fails naming
        the file, so an off-by-one in the > comparison cannot admit a
        121-character summary into the read surface."""
        cases = {
            "summary of exactly 120 characters parses": (120, False),
            "summary of 121 characters fails naming the file": (121, True),
        }
        check_rows(
            self,
            {
                name: (lambda l=length, o=over: self._check_cap_row(l, o))
                for name, (length, over) in cases.items()
            },
        )

    def _check_id_row(self, filename, overrides, token):
        convlib = load_convlib()
        root = make_vault(self)
        path = write(root, f"conventions/{filename}", entry_body(**overrides))
        entry, error = convlib.parse_entry(path)
        self.assertIsNone(entry)
        self.assertTrue(error)
        self.assertIn(path.name, error)
        self.assertIn(token, error)

    def test_parse_entry_id_derivation_branches_name_the_file(self):
        """Adversarial where: the id derivation has three rejection branches
        the task never enumerated (no id anywhere, a frontmatter id that
        contradicts the filename, an id outside the CONV-NNN shape), and
        each must name the file; a silent fallback would let one file carry
        two identities into the store."""
        cases = {
            "no id in filename or frontmatter": (
                "no-prefix.md", {"id": None}, "missing id",
            ),
            "frontmatter id contradicts the filename": (
                "CONV-034-mismatch.md", {"id": "CONV-999"}, "does not match",
            ),
            "id outside the CONV shape": (
                "CONV-035-weird.md", {"id": "9"}, "unknown id",
            ),
        }
        check_rows(
            self,
            {
                name: (lambda f=filename, o=overrides, t=token: self._check_id_row(f, o, t))
                for name, (filename, overrides, token) in cases.items()
            },
        )

    def _check_guard_row(self, overrides, expect_error):
        convlib = load_convlib()
        root = make_vault(self)
        path = write(
            root,
            "conventions/CONV-036-guard.md",
            entry_body(id="CONV-036", **overrides),
        )
        entry, error = convlib.parse_entry(path)
        if expect_error:
            self.assertIsNone(entry)
            self.assertTrue(error)
            self.assertIn(path.name, error)
            self.assertIn("paths", error)
        else:
            self.assertIsNone(error, error)
            self.assertEqual(entry["summary"], "[sic] rule text")

    def test_parse_entry_unclosed_inline_list_guard_names_field_and_spares_prose(self):
        """Adversarial where: the unclosed-inline-list guard the parser adds
        must fire on a list value the lenient frontmatter reader would half
        read (an unclosed paths list) and must spare the scalar shape the
        vault writes (a quoted summary that starts with a bracket), so the
        guard catches the split it exists for and nothing else."""
        cases = {
            "unclosed inline paths list": ({"paths": "[plugin/cli/**"}, True),
            "quoted summary that starts with a bracket": (
                {"summary": '"[sic] rule text"'}, False,
            ),
        }
        check_rows(
            self,
            {
                name: (lambda o=overrides, e=expect: self._check_guard_row(o, e))
                for name, (overrides, expect) in cases.items()
            },
        )


if __name__ == "__main__":
    unittest.main()
