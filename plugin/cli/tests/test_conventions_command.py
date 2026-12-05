"""Tests for TASK-501: the convention artifact and the read surface.

`plugin/cli/convlib.py` and the `conventions` command do not exist yet.
The command is dispatched through `maincli.main` (never imported
directly), so collection never trips on a missing module: maincli
reports "unknown command" for anything it does not recognize, which is
itself the red result these tests pin against until the command is
built. `validate` exists already and is dispatched the same way.

Fixtures come from the plan text only: one file per convention under
`.compass/conventions/`, frontmatter per the task's entry schema with
`id: CONV-NNN` written in both the filename and the frontmatter (the
plan puts the id pattern in its own sentence, outside the frontmatter
list, so a reader cannot tell which the parser reads; writing both
keeps the fixture honest under either derivation). `CLAUDE_PROJECT_DIR`
points the vault lookup at the throwaway vault so nothing touches this
repository's own store.

Adversarial themes: the default list hides retired entries only; the
status and tier flags filter, never append; `--json` swaps the line
format for parseable JSON of the same entries; an empty store is a
normal state that prints exactly one line and exits 0; and every entry
check `validate` gains names the offending file.
"""

import io
import json
import os
import shutil
import sys
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402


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


def with_vault_env(test_case, vault_root):
    old = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(vault_root.parent)

    def restore():
        if old is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old

    test_case.addCleanup(restore)


def call_run(func, args):
    """Run a `main` entry point, converting a raw SystemExit (a stock
    argparse's own exit, which bypasses maincli's `except Exception`
    clamp) into the same int-or-1 shape a normal return gives."""
    try:
        return func(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = call_run(maincli.main, argv)
    return code, out.getvalue(), err.getvalue()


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


def write(root, rel, body):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def entry_body(**overrides):
    """One convention file's full text. Every frontmatter key of the
    task's entry schema defaults to a valid value; pass `key=None` to
    omit a key (a missing-summary row) and any other value to replace
    it (an unknown-status row). `extra` appends optional schema lines
    before the closing delimiter."""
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


# Three entries covering every status and tier value the schema names,
# with summaries distinct enough that a containment check cannot pass
# against the wrong entry.
STORE_ENTRIES = {
    "CONV-001-snake-case.md": entry_body(
        id="CONV-001",
        status="active",
        tier="mechanical",
        paths='[plugin/cli/**]',
        summary='"name locals snake_case"',
    ),
    "CONV-002-verb-first.md": entry_body(
        id="CONV-002",
        status="draft",
        tier="judgment",
        paths='["*.md"]',
        summary='"commit subjects start with a verb"',
    ),
    "CONV-003-global.md": entry_body(
        id="CONV-003",
        status="retired",
        tier="mechanical",
        paths='["**"]',
        summary='"global rule for every file"',
    ),
}


class ListTests(unittest.TestCase):
    def _store_vault(self):
        root = make_vault(self)
        with_vault_env(self, root)
        for name, body in STORE_ENTRIES.items():
            write(root, f"conventions/{name}", body)
        return root

    def test_list_prints_every_non_retired_entry_once_with_id_tier_status_summary(self):
        """Adversarial where: the default list hides only retired
        entries, so a draft rule still reaches its reader; each line
        carries the full identity (id, tier, status, summary) exactly
        once. An implementation that defaults to active-only silently
        drops draft rules from the read surface, and one that repeats
        or truncates the identity fields leaves a reader unable to
        tell which rule a line is."""
        self._store_vault()
        code, out, err = run_cli(["conventions", "list"])
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-001", out)
        self.assertIn("CONV-002", out)
        self.assertNotIn("CONV-003", out)
        line = next(line for line in out.splitlines() if "CONV-001" in line)
        for token in ("mechanical", "active", "name locals snake_case"):
            self.assertIn(token, line)
        self.assertEqual(out.count("CONV-001"), 1)
        self.assertEqual(out.count("CONV-002"), 1)

    def test_list_retired_entries_show_only_when_asked(self):
        """Adversarial where: the status flag filters, it never appends.
        A retired entry must be present under `--status retired` and
        the active entries must not ride along; an implementation that
        prints the default list plus retired rows under the flag fails
        the absence direction, and one that ignores the flag fails the
        presence direction."""
        self._store_vault()
        code, out, err = run_cli(["conventions", "list", "--status", "retired"])
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-003", out)
        self.assertNotIn("CONV-001", out)
        self.assertEqual(out.count("CONV-003"), 1)

    def test_list_tier_filter_shows_only_the_asked_tier(self):
        """Adversarial where: the tier flag filters like the status
        flag, and the retired default still holds beside it. A
        mechanical-only view that prints the judgment rule would force
        every consumer to filter twice, and one that forgets the
        retired default would surface a rule nothing may load."""
        self._store_vault()
        code, out, err = run_cli(["conventions", "list", "--tier", "mechanical"])
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-001", out)
        self.assertNotIn("CONV-002", out)
        self.assertNotIn("CONV-003", out)

    def _check_json_row(self, row):
        code, out, err = run_cli(row["argv"])
        self.assertEqual(code, 0, err)
        text = json.dumps(json.loads(out))
        for conv_id in row["present"]:
            self.assertIn(conv_id, text)
        if row["absent"]:
            self.assertNotIn(row["absent"], text)
        for token in row["tokens"]:
            self.assertIn(token, text)

    def test_list_json_parses_and_carries_the_same_entries(self):
        """Adversarial where: `--json` swaps the line format for JSON
        of the same entries and fields, and keeps the retired default.
        An implementation that half-prints text, or drops the tier,
        status or summary on the way into JSON, fails the "parses"
        promise or loses the identity a downstream reader needs."""
        self._store_vault()
        rows = {
            "default excludes retired": {
                "argv": ["conventions", "list", "--json"],
                "present": ["CONV-001", "CONV-002"],
                "absent": "CONV-003",
                "tokens": ["name locals snake_case", "mechanical", "active"],
            },
            "retired shown when asked": {
                "argv": ["conventions", "list", "--json", "--status", "retired"],
                "present": ["CONV-003"],
                "absent": None,
                "tokens": ["global rule for every file", "retired"],
            },
        }
        check_rows(
            self,
            {name: (lambda row=row: self._check_json_row(row)) for name, row in rows.items()},
        )

    def _check_empty_store_row(self, kind):
        root = make_vault(self)
        with_vault_env(self, root)
        if kind:
            (root / "conventions").mkdir()
        if kind == "index-only":
            (root / "conventions" / "index.md").write_text(
                "# Conventions\n", encoding="utf-8"
            )
        code, out, err = run_cli(["conventions", "list"])
        self.assertEqual(code, 0, err)
        lines = [line for line in out.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertIn("convention", lines[0].lower())

    def test_list_empty_or_missing_store_prints_one_line_and_exits_zero(self):
        """Adversarial where: an empty store is a normal state, not an
        error: the command must exit 0 and print exactly one line that
        says the store is empty, for a project with no conventions
        folder, an empty one, and one holding only its index.md (the
        task's own files list puts an index there, so a list that
        treats the index as an entry misreads every fresh project)."""
        cases = {
            "no store folder": lambda: self._check_empty_store_row(None),
            "empty store folder": lambda: self._check_empty_store_row("empty"),
            "index only": lambda: self._check_empty_store_row("index-only"),
        }
        check_rows(self, cases)


class ShowTests(unittest.TestCase):
    def _store_vault(self):
        root = make_vault(self)
        with_vault_env(self, root)
        for name, body in STORE_ENTRIES.items():
            write(root, f"conventions/{name}", body)
        return root

    def _check_show_row(self, conv_id, summary, tokens):
        code, out, err = run_cli(["conventions", "show", conv_id])
        self.assertEqual(code, 0, err)
        self.assertIn(conv_id, out)
        self.assertIn(summary, out)
        for token in tokens:
            self.assertIn(token, out)
        for other in ("CONV-001", "CONV-002", "CONV-003"):
            if other != conv_id:
                self.assertNotIn(other, out)

    def test_show_prints_the_one_asked_entry_retired_included(self):
        """Adversarial where: `show` takes an id and prints that entry
        alone, retired entries included (a retired entry keeps its file
        and number per the Data rule, so `show` must still reach it).
        An implementation that dumps the whole store under one id, or
        that hides retired entries in `show` the way `list` does, fails
        one of the rows."""
        self._store_vault()
        rows = {
            "active entry": (
                "CONV-001", "name locals snake_case", ["active", "mechanical"],
            ),
            "retired entry": (
                "CONV-003", "global rule for every file", ["retired", "mechanical"],
            ),
        }
        check_rows(
            self,
            {name: (lambda row=row: self._check_show_row(*row)) for name, row in rows.items()},
        )


class ValidateTests(unittest.TestCase):
    def _validate_vault(self):
        """A complete minimal vault so only the convention entry checks
        can fire: index.md and the lessons catalog are what the
        existing vault shape needs to stay quiet, plus one conventions
        folder."""
        root = make_vault(self)
        with_vault_env(self, root)
        (root / "index.md").write_text("# Index\n", encoding="utf-8")
        (root / "meta").mkdir()
        (root / "meta" / "lessons-catalog.yaml").write_text(
            "lessons:\n", encoding="utf-8"
        )
        return root

    def _check_validate_row(self, filename, text, token):
        root = self._validate_vault()
        write(root, f"conventions/{filename}", text)
        code, out, err = run_cli(["validate"])
        self.assertEqual(code, 1)
        self.assertIn(filename, out + err)
        if token:
            self.assertIn(token, out + err)

    def test_validate_names_each_bad_entry_check(self):
        """Adversarial where: every entry check the task names must
        fail validation with exit 1 and name the offending file, plus
        the offending value where one exists. Each row breaks exactly
        one field and leaves the rest well formed, so the check under
        test is the only thing that can fire; a check that is missing
        or silent lets a store with an unreadable rule report clean."""
        rows = {
            "malformed frontmatter": (
                "CONV-009-malformed-frontmatter.md",
                "---\ntitle: [unclosed\n---\n\nbody\n",
                None,
            ),
            "unknown status": (
                "CONV-010-unknown-status.md",
                entry_body(id="CONV-010", status="stale"),
                "stale",
            ),
            "unknown tier": (
                "CONV-011-unknown-tier.md",
                entry_body(id="CONV-011", tier="fuzzy"),
                "fuzzy",
            ),
            "missing summary": (
                "CONV-012-missing-summary.md",
                entry_body(id="CONV-012", summary=None),
                "summary",
            ),
            "paths absent": (
                "CONV-013-no-paths.md",
                entry_body(id="CONV-013", paths=None),
                "paths",
            ),
            "paths empty": (
                "CONV-014-empty-paths.md",
                entry_body(id="CONV-014", paths="[]"),
                "paths",
            ),
        }
        check_rows(
            self,
            {name: (lambda row=row: self._check_validate_row(*row)) for name, row in rows.items()},
        )

    def test_validate_duplicate_id_names_both_files(self):
        """Adversarial where: the duplicate-id check is cross-file, so
        the error must name both files. An implementation that reports
        only the first or second occurrence leaves the human to hunt
        for the other half of the collision."""
        root = self._validate_vault()
        write(root, "conventions/CONV-005-first.md", entry_body(id="CONV-005"))
        write(root, "conventions/CONV-005-second.md", entry_body(id="CONV-005"))
        code, out, err = run_cli(["validate"])
        self.assertEqual(code, 1)
        self.assertIn("CONV-005-first.md", out + err)
        self.assertIn("CONV-005-second.md", out + err)


class PostBuildCommandTests(unittest.TestCase):
    def test_list_names_an_undecodable_store_file_instead_of_a_bare_codec_error(self):
        """Adversarial where: `list` promises to name a store file that
        fails to parse, and a file no UTF-8 reader can decode is such a
        file; the parse_entry OSError catch misses UnicodeDecodeError, so
        the command exits with a bare codec message that names no file and
        the human cannot tell which entry broke the store."""
        root = make_vault(self)
        with_vault_env(self, root)
        write(root, "conventions/CONV-001-good.md", entry_body(id="CONV-001"))
        bad = root / "conventions" / "CONV-040-bad-encoding.md"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_bytes(b"---\ntitle: Bad\n---\nbody \xff\xfe\n")
        code, out, err = run_cli(["conventions", "list"])
        self.assertEqual(code, 1, err)
        self.assertIn(bad.name, err)

    def test_validate_names_an_undecodable_convention_file(self):
        """Adversarial where: the convention checks validate gained promise
        to name the offending file, and an entry no UTF-8 reader can decode
        is the sharpest unreadable entry there is; the UnicodeDecodeError
        surfaces in the artifact scan before check_store runs, so validate
        exits with a bare codec error and names no file."""
        root = ValidateTests._validate_vault(self)
        bad = root / "conventions" / "CONV-041-bad-encoding.md"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_bytes(b"---\ntitle: Bad\n---\nbody \xff\xfe\n")
        code, out, err = run_cli(["validate"])
        self.assertEqual(code, 1)
        self.assertIn(bad.name, out + err)

    def _check_flag_row(self, argv, token):
        code, out, err = run_cli(argv)
        self.assertEqual(code, 1)
        self.assertIn(token, err)
        self.assertNotIn("CONV-001", out)

    def test_list_flag_typos_and_missing_values_fail_loudly(self):
        """Adversarial where: the list flag parser must reject an unknown
        flag and a flag missing its value with exit 1, never print the
        unfiltered store; a parser that skips unknown tokens would turn a
        typo like --statuz into a silent full list."""
        root = make_vault(self)
        with_vault_env(self, root)
        write(root, "conventions/CONV-001-good.md", entry_body(id="CONV-001"))
        cases = {
            "unknown flag": (["conventions", "list", "--statuz", "active"], "unknown flag"),
            "missing flag value": (["conventions", "list", "--status"], "expects a value"),
        }
        check_rows(
            self,
            {
                name: (lambda a=argv, t=token: self._check_flag_row(a, t))
                for name, (argv, token) in cases.items()
            },
        )


if __name__ == "__main__":
    unittest.main()
