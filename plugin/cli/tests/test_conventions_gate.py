"""Tests for `compass conventions gate`, the check that fails a task whose
review never cites an applicable convention.

The gate reads the changed files from `git diff --name-only REF`, fetches
every active rule whose globs cover one of them, and exits 1 naming each
rule id the review never mentions. A rule with `enforced_by` is exempt
because the tool listed there gates it, draft and retired rules never
apply, an ungoverned changed file requires nothing, and an id counts only
when it appears as a whole `CONV-NNN` token. Each run with at least one
applicable rule appends one row to `.compass/tmp/conventions-gate.jsonl`
carrying the miss counts.

Every fixture is a throwaway git repository and vault under the test temp
dir, never inside this repository. `CLAUDE_PROJECT_DIR` points the vault
lookup at the fixture, so the store and the gate log never reach this
repository's own vault.

Adversarial themes: a cited rule and a cited finding both count; a longer
id never satisfies a shorter rule; an ungoverned change writes no row; a
missing review and a bad diff ref each fail with one line; and a fault
inside the gate exits 1, never 2.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import convlib  # noqa: E402
import maincli  # noqa: E402
import tmplib  # noqa: E402

GIT_ID = ["-c", "user.name=tester", "-c", "user.email=tester@example.com"]

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
TEMPLATE_NAMES = ("builder.md", "reviewer.md", "validator.md")


def write(root, rel, body):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def git_quiet(repo, *args):
    """A git call whose output does not matter; a failure raises."""
    subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True, check=True
    )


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


def with_project_env(test_case, project):
    """Point the vault lookup at the throwaway project for this test, and
    restore the previous value afterwards."""
    old = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(project)

    def restore():
        if old is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old

    test_case.addCleanup(restore)


def make_repo(test_case, changed):
    """A git repository under the test temp dir with a base commit and a
    second commit holding the named changed files. The repository holds its
    own `.compass` folder, so the gate reads the store beside it."""
    root = Path(tempfile.gettempdir()) / f"compass-gate-{uuid.uuid4().hex}"
    root.mkdir()
    test_case.addCleanup(tmplib.remove_tree, root)
    repo = root / "repo"
    (repo / ".compass" / "conventions").mkdir(parents=True)
    write(repo, "base.txt", "base\n")
    git_quiet(repo, "init", "-q")
    git_quiet(repo, "add", "base.txt")
    git_quiet(repo, *GIT_ID, "commit", "-q", "-m", "base")
    for rel, body in changed.items():
        write(repo, rel, body)
    git_quiet(repo, "add", "-A")
    git_quiet(repo, *GIT_ID, "commit", "-q", "-m", "change")
    return repo


def entry_text(conv_id, status="active", tier="judgment", paths="[src/**]",
               summary=None, enforced_by=None):
    """One convention file's full text in the entry schema, the id written
    in both the filename and the frontmatter."""
    front = {
        "title": f"Rule {conv_id}",
        "type": "convention",
        "id": conv_id,
        "status": status,
        "tier": tier,
        "paths": paths,
        "area": "cli",
        "tags": "[naming]",
        "summary": f'"{summary or f"rule {conv_id} summary"}"',
        "created": "2026-12-05",
        "updated": "2026-12-05",
    }
    if enforced_by is not None:
        front["enforced_by"] = enforced_by
    lines = "\n".join(f"{key}: {value}" for key, value in front.items())
    return f"---\n{lines}\n---\n\n{summary or f'rule {conv_id}'} in body form.\n"


def store(repo, entries):
    """Write each named entry under the repository's convention store."""
    for name, text in entries.items():
        write(repo, f".compass/conventions/{name}", text)


def write_review(repo, text):
    """Write the style review file the gate reads."""
    return write(repo, ".compass/tmp/style-review-sample.md", text)


def gate_rows(repo):
    """Every row the gate appended to its log, parsed."""
    path = repo / ".compass" / "tmp" / "conventions-gate.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def run_gate(repo, ref="HEAD~1", review=None):
    return run_cli([
        "conventions", "gate", "--diff", ref, "--review", str(review),
    ])


class GateCitationTests(unittest.TestCase):
    def setUp(self):
        self.changed = {"src/main.py": "value = 1\n", "docs/guide.md": "# Guide\n"}

    def _world(self, entries, changed=None):
        repo = make_repo(self, changed or self.changed)
        store(repo, entries)
        with_project_env(self, repo)
        return repo

    def test_gate_passes_when_review_cites_every_applicable_rule(self):
        """A review naming both applicable rules exits 0 and appends one
        row carrying the diff ref and the miss count."""
        repo = self._world({
            "CONV-001-src.md": entry_text("CONV-001"),
            "CONV-002-src.md": entry_text("CONV-002"),
        })
        review = write_review(repo, "CONV-001: clean\nCONV-002: clean\n")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 0, err)
        rows = gate_rows(repo)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["missing"], 0)
        self.assertEqual(row["applicable"], 2)
        self.assertEqual(row["cited"], 2)
        self.assertEqual(row["diff"], "HEAD~1")
        self.assertIn("at", row)

    def test_gate_fails_and_names_the_missing_rule_and_the_file_that_made_it_apply(self):
        """A review citing one of two applicable rules exits 1, names the
        missing id and the changed file whose globs made that rule apply,
        and records the miss."""
        repo = self._world({
            "CONV-001-src.md": entry_text("CONV-001"),
            "CONV-002-src.md": entry_text("CONV-002"),
        })
        review = write_review(repo, "CONV-001: finding src/main.py:1 unused value\n")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 1)
        text = out + err
        self.assertIn("CONV-002", text)
        self.assertIn("src/main.py", text)
        rows = gate_rows(repo)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["missing"], 1)
        self.assertEqual(rows[0]["applicable"], 2)

    def test_gate_requires_a_rule_covering_a_new_file_not_yet_committed(self):
        """A file created after the last commit and never added is still a
        change: a rule covering it applies, and a review that omits the rule
        fails naming that file."""
        repo = self._world({
            "CONV-003-lib.md": entry_text("CONV-003", paths="[lib/**]"),
        })
        write(repo, "lib/new_module.py", "value = 2\n")
        review = write_review(repo, "No convention findings.\n")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 1, out + err)
        self.assertIn("CONV-003", err)
        self.assertIn("lib/new_module.py", err)

    def test_gate_given_a_commit_range_ignores_files_never_committed(self):
        """A range `A..B` names what those commits changed: an untracked file
        lying in the working tree is no part of it, so a rule covering only
        that file does not apply."""
        repo = self._world({
            "CONV-003-lib.md": entry_text("CONV-003", paths="[lib/**]"),
        })
        write(repo, "lib/new_module.py", "value = 2\n")
        review = write_review(repo, "No convention findings.\n")
        code, out, err = run_gate(repo, ref="HEAD~1..HEAD", review=review)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("lib/new_module.py", out + err)

    def test_gate_does_not_require_a_rule_the_tooling_enforces(self):
        """A rule carrying `enforced_by` is exempt, because the tool listed
        there gates it, so an empty review passes."""
        repo = self._world({
            "CONV-001-src.md": entry_text(
                "CONV-001", enforced_by="command:python check.py"
            ),
        })
        review = write_review(repo, "No convention findings.\n")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 0, err)

    def test_gate_still_requires_a_judgment_rule_beside_an_enforced_one(self):
        """Exempting the enforced rule must not exempt the judgment rule
        covering the same file: a review that omits the judgment rule
        exits 1 naming it."""
        repo = self._world({
            "CONV-001-src.md": entry_text(
                "CONV-001", enforced_by="command:python check.py"
            ),
            "CONV-002-src.md": entry_text("CONV-002"),
        })
        review = write_review(repo, "CONV-001 is handled by the linter.\n")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 1)
        self.assertIn("CONV-002", out + err)

    def test_gate_ignores_draft_and_retired_rules(self):
        """Draft and retired rules never apply, and an active rule whose
        globs cover no changed file is not required, so an empty review of
        a governed file passes."""
        repo = self._world({
            "CONV-001-draft.md": entry_text("CONV-001", status="draft"),
            "CONV-002-retired.md": entry_text("CONV-002", status="retired"),
            "CONV-003-tests.md": entry_text("CONV-003", paths="[tests/**]"),
        })
        review = write_review(repo, "No convention findings.\n")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 0, err)

    def test_gate_writes_no_row_when_no_rule_covers_a_changed_file(self):
        """A run with no applicable rule exits 0 and appends no gate row,
        so a project without conventions records nothing."""
        repo = self._world(
            {"CONV-001-src.md": entry_text("CONV-001")},
            changed={"docs/guide.md": "# Guide\n"},
        )
        review = write_review(repo, "No convention findings.\n")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 0, err)
        self.assertEqual(gate_rows(repo), [])

    def test_gate_counts_a_whole_word_id_and_not_one_inside_a_longer_id(self):
        """An id counts anywhere in the review as a whole `CONV-NNN`
        token, so prose works, while `CONV-0010` never satisfies
        `CONV-001`."""
        repo = self._world({"CONV-001-src.md": entry_text("CONV-001")})
        review = write_review(repo, "Checked CONV-0010 for comparison.\n")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 1)
        self.assertIn("CONV-001", out + err)
        review.write_text("This change is clean per CONV-001.\n", encoding="utf-8")
        code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 0, err)

    def test_gate_missing_review_file_exits_one_with_one_line(self):
        """A review path that does not exist fails the gate with one line,
        so the reader knows which file to write."""
        repo = self._world({"CONV-001-src.md": entry_text("CONV-001")})
        missing = repo / ".compass" / "tmp" / "absent-review.md"
        code, out, err = run_gate(repo, review=missing)
        self.assertEqual(code, 1)
        lines = (out + err).strip().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("absent-review.md", lines[0])

    def test_gate_bad_diff_ref_exits_one_with_one_line(self):
        """A diff ref git cannot resolve fails the gate with one line, not
        a traceback across many lines."""
        repo = self._world({"CONV-001-src.md": entry_text("CONV-001")})
        review = write_review(repo, "CONV-001: clean\n")
        code, out, err = run_gate(repo, ref="does-not-exist-ref", review=review)
        self.assertEqual(code, 1)
        lines = (out + err).strip().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("does-not-exist-ref", lines[0])

    def test_gate_fault_exits_one_never_two(self):
        """A fault raised inside the gate is reported as exit 1, never 2,
        because a hook-shaped caller treats exit 2 as a blocked write."""
        repo = self._world({"CONV-001-src.md": entry_text("CONV-001")})
        review = write_review(repo, "CONV-001: clean\n")
        with unittest.mock.patch.object(
            convlib, "matching_paths", side_effect=RuntimeError("boom")
        ):
            code, out, err = run_gate(repo, review=review)
        self.assertEqual(code, 1)
        self.assertNotEqual(code, 2)


class MatchingPathsTests(unittest.TestCase):
    def test_matching_paths_returns_covered_paths_in_the_order_given(self):
        """`matching_paths` reports exactly the touched paths an entry's
        globs cover, each once, in the caller's order."""
        entry = {"paths": ["src/**", "docs/*.md"]}
        paths = ["docs/guide.md", "src/main.py", "README.md", "src/main.py"]
        self.assertEqual(
            convlib.matching_paths(entry, paths),
            ["docs/guide.md", "src/main.py"],
        )

    def test_matching_paths_returns_nothing_when_no_glob_covers(self):
        """A path outside every glob is absent from the answer."""
        entry = {"paths": ["src/**"]}
        self.assertEqual(convlib.matching_paths(entry, ["tests/test_a.py"]), [])


class AgentTemplateTests(unittest.TestCase):
    def test_builder_reviewer_and_validator_name_the_fetch_citation_and_gate(self):
        """Each agent that checks a task against the store names the fetch
        command, the `CONV-NNN` citation form and the gate command, so the
        agent can run the check without guessing its shape."""
        cases = {}
        for name in TEMPLATE_NAMES:
            text = (TEMPLATES / "agents" / name).read_text(encoding="utf-8")

            def run(text=text, name=name):
                for token in (
                    "compass conventions --for",
                    "compass conventions gate",
                    "CONV-NNN",
                ):
                    self.assertIn(token, text, f"{name} does not name {token!r}")

            cases[name] = run
        check_rows(self, cases)


if __name__ == "__main__":
    unittest.main()
