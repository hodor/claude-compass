"""Tests for TASK-502: `compass conventions --for <path>...`, the fetch
side of the harness-fired convention load.

The `--for` surface does not exist yet. The command is dispatched through
`maincli.main` (never imported directly), so collection never trips on a
missing module: the existing `conventions` command reports an unknown
subcommand for `--for`, which is itself the red result these tests pin
against until the fetch is built.

Fixtures come from the plan text only: one file per convention under
`.compass/conventions/`, with the entry schema TASK-501 defined and the
id written in both the filename and the frontmatter. `CLAUDE_PROJECT_DIR`
points the vault lookup at the throwaway vault so nothing touches this
repository's own store.

Adversarial themes: the answer is the union of every active entry whose
globs cover a path, each entry once, with the rule text; draft and
retired entries never load even when their globs match; a path nothing
covers is an empty answer that exits 0; the fetch answers the absolute,
backslash and dot-prefixed spellings tools report for one file alike.
"""

import io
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
    """A throwaway vault root under `.compass/tmp/`, the plan's fixture
    home. A plain unique directory is used instead of `tempfile.mkdtemp()`
    because some hosts deny child processes any write under a temp-created
    root; the cleanup removes it."""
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
    """Run a `main` entry point, converting a raw SystemExit into the same
    int-or-1 shape a normal return gives."""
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
    while any row failed."""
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


def entry_text(conv_id, status, tier, paths, summary, body, title=None):
    """One convention file's full text in the TASK-501 entry schema, the
    id written in both the filename and the frontmatter."""
    front = {
        "title": title or f"Rule {conv_id}",
        "type": "convention",
        "id": conv_id,
        "status": status,
        "tier": tier,
        "paths": paths,
        "area": "cli",
        "tags": "[naming]",
        "summary": f'"{summary}"',
        "created": "2026-12-05",
        "updated": "2026-12-05",
    }
    lines = "\n".join(f"{key}: {value}" for key, value in front.items())
    return f"---\n{lines}\n---\n\n{body}\n"


# Six entries covering the fetch's matching space: matching and
# non-matching actives, a global active, and matching draft and retired
# entries that must never load.
FOR_STORE = {
    "CONV-901-src.md": entry_text(
        "CONV-901", "active", "mechanical", '[src/**]',
        "name locals snake case", "Local variable names use snake_case.",
    ),
    "CONV-902-docs.md": entry_text(
        "CONV-902", "active", "judgment", '[docs/**]',
        "docs verbs first", "Documentation sentences open with a verb.",
    ),
    "CONV-903-global.md": entry_text(
        "CONV-903", "active", "mechanical", '["**"]',
        "global newline rule", "Every source file ends with one newline.",
    ),
    "CONV-904-tests.md": entry_text(
        "CONV-904", "active", "mechanical", '[tests/**]',
        "test names verb first", "Test names start with test_.",
    ),
    "CONV-905-draft.md": entry_text(
        "CONV-905", "draft", "judgment", '[src/**]',
        "draft naming rule", "Draft rules never load.",
    ),
    "CONV-906-retired.md": entry_text(
        "CONV-906", "retired", "mechanical", '["**"]',
        "retired naming rule", "Retired rules never load.",
    ),
}

# Eight active entries covering one folder, for the no-top-N test.
EIGHT_STORE = {
    f"CONV-92{n}-rule-{n}.md": entry_text(
        f"CONV-92{n}", "active", "mechanical", '[src/**]',
        f"rule number {n}", f"Rule number {n} holds its own sentence.",
    )
    for n in range(1, 9)
}


class ForTests(unittest.TestCase):
    def _store_vault(self, entries):
        root = make_vault(self)
        with_vault_env(self, root)
        for name, text in entries.items():
            write(root, f"conventions/{name}", text)
        return root

    def _check_union_row(self, argv, present, absent, bodies):
        self._store_vault(FOR_STORE)
        code, out, err = run_cli(["conventions", "--for", *argv])
        self.assertEqual(code, 0, err)
        for conv_id in present:
            self.assertIn(conv_id, out)
            self.assertEqual(out.count(conv_id), 1)
        for conv_id in absent:
            self.assertNotIn(conv_id, out)
        for body in bodies:
            self.assertIn(body, out)

    def test_for_returns_every_matching_active_entry_once_as_a_union(self):
        """Adversarial where: `--for` returns the union of every active
        entry whose globs cover a path, each entry once, with the rule
        text. An implementation that answers per path and concatenates,
        that lets a draft or retired match through, or that returns only
        ids breaks the fetch contract."""
        cases = {
            "two governed paths": (
                ["src/main.py", "docs/guide.md"],
                ["CONV-901", "CONV-902", "CONV-903"],
                ["CONV-904", "CONV-905", "CONV-906"],
                [
                    "Local variable names use snake_case.",
                    "Documentation sentences open with a verb.",
                    "Every source file ends with one newline.",
                ],
            ),
            "one path twice": (
                ["src/main.py", "src/main.py"],
                ["CONV-901", "CONV-903"],
                ["CONV-902", "CONV-904", "CONV-905", "CONV-906"],
                [
                    "Local variable names use snake_case.",
                    "Every source file ends with one newline.",
                ],
            ),
        }
        check_rows(
            self,
            {name: (lambda row=row: self._check_union_row(*row)) for name, row in cases.items()},
        )

    def _check_empty_row(self, kind):
        root = make_vault(self)
        with_vault_env(self, root)
        if kind == "src-rule-present":
            write(root, "conventions/CONV-901-src.md", FOR_STORE["CONV-901-src.md"])
        elif kind == "empty-folder":
            (root / "conventions").mkdir()
        code, out, err = run_cli(["conventions", "--for", "docs/guide.md"])
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")

    def test_for_no_match_or_missing_store_is_an_empty_answer(self):
        """Adversarial where: a fetch nothing covers is a normal answer,
        not an error: the command exits 0 and prints nothing for an
        unmatched path, a missing store folder and an empty one. An
        implementation that errors on any of these turns every fresh
        project's first fetch into a failure."""
        cases = {
            "unmatched path": lambda: self._check_empty_row("src-rule-present"),
            "no store folder": lambda: self._check_empty_row(None),
            "empty store folder": lambda: self._check_empty_row("empty-folder"),
        }
        check_rows(self, cases)

    def test_for_returns_every_match_with_no_top_n_cut(self):
        """Adversarial where: matching is mechanical, never a ranked
        subset. Eight active entries all cover one path, so all eight
        must come back, each with its own text; an implementation with a
        top-N or ranking silently drops rules a tagging miss cannot
        afford to hide."""
        self._store_vault(EIGHT_STORE)
        code, out, err = run_cli(["conventions", "--for", "src/main.py"])
        self.assertEqual(code, 0, err)
        for n in range(1, 9):
            self.assertIn(f"CONV-92{n}", out)
            self.assertEqual(out.count(f"CONV-92{n}"), 1)
            self.assertIn(f"Rule number {n} holds its own sentence.", out)

    def test_for_answers_absolute_backslash_and_dot_prefixed_spellings_the_same(self):
        """Adversarial where: `--for` takes paths the way tools report
        them. The absolute Windows spelling, the forward-slash spelling
        and a `./` relative of one file must each return the same union;
        an implementation that matches only one form silently drops the
        governed rules for the others."""
        root = self._store_vault(FOR_STORE)
        governed = root.parent / "src" / "main.py"
        spellings = {
            "backslash absolute": str(governed).replace("/", "\\"),
            "forward-slash absolute": governed.as_posix(),
            "dot-prefixed relative": "./src/main.py",
        }
        for name, spelling in spellings.items():
            with self.subTest(name=name):
                code, out, err = run_cli(["conventions", "--for", spelling])
                self.assertEqual(code, 0, err)
                for conv_id in ("CONV-901", "CONV-903"):
                    self.assertIn(conv_id, out)
                    self.assertEqual(out.count(conv_id), 1)
                for conv_id in ("CONV-902", "CONV-904", "CONV-905", "CONV-906"):
                    self.assertNotIn(conv_id, out)
                for body in (
                    "Local variable names use snake_case.",
                    "Every source file ends with one newline.",
                ):
                    self.assertIn(body, out)


if __name__ == "__main__":
    unittest.main()
