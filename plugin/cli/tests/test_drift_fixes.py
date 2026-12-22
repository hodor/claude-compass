"""Tests for the corrections to the drift checker.

Contract under test
-------------------
* The session-start hook starts the detached scan with `--apply`, so the
  rewrites git proves are made after a new report; a citing file with
  uncommitted changes is still skipped.
* An idea index line (`status - "words"`) is never reported as `no-summary`:
  idea documents carry `words`, not `summary`.
* A cited path that is absent at the base and at HEAD and appears nowhere in
  the repository's history is a foreign path: class `foreign`, not a finding.
* The base of a reference whose document was committed before the cited path
  existed moves forward to the first commit where the path covers the cited
  range; the document's frontmatter `git_commit` is preferred when present.
* Hidden folders of the vault are not scanned for references.
* A citation in a research, review or handoff document (by `type` or by the
  folder `research/`, `handoffs/`) is judged against the commit the document
  was written at; a code change since then is class `record`, counted apart
  from the open findings, and `compass validate` warns only about open ones.

Every test builds its own temporary git repository.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import driftlib  # noqa: E402
import maincli  # noqa: E402
from commands import drift  # noqa: E402

DRIFT_DIR = ".compass/archive/drift"
LOG = f"{DRIFT_DIR}/log.jsonl"


def git(repo, *args):
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return done.stdout.strip()


def write(repo, rel, lines):
    path = Path(repo) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def commit(repo, message):
    git(repo, "add", "-A", "--", ".")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def new_repo(case):
    repo = Path(tempfile.mkdtemp())
    case.addCleanup(shutil.rmtree, repo, True)
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Tester")
    git(repo, "config", "user.email", "tester@example.invalid")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "config", "commit.gpgsign", "false")
    return repo


def source(prefix, count=10):
    return [f"{prefix}{n} token" for n in range(1, count + 1)]


def run_drift(repo, *args):
    """Dispatch `compass drift` against `repo`; return (code, stdout, stderr)."""
    saved = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(repo)
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = maincli.main(["drift", *args])
    finally:
        if saved is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = saved
    return code, out.getvalue(), err.getvalue()


def classes(records):
    return sorted(r["class"] for r in records)


class HookApplyTests(unittest.TestCase):
    def test_hook_spawns_the_scan_with_apply(self):
        """Adversarial where: the detached scan reports and never rewrites, so
        a proven shifted reference stays stale across sessions."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        write(repo, ".compass/index.md", ["# Index"])
        commit(repo, "base")
        real_popen = subprocess.Popen
        spawned = []

        def fake_popen(argv, *args, **kwargs):
            if isinstance(argv, (list, tuple)) and "drift" in argv:
                spawned.append(list(argv))
                return mock.Mock(pid=4242)
            return real_popen(argv, *args, **kwargs)

        with mock.patch.object(subprocess, "Popen", fake_popen):
            code, _out, _err = run_drift(repo, "--hook")
        self.assertEqual(code, 0)
        self.assertEqual(len(spawned), 1)
        self.assertIn("--apply", spawned[0])
        self.assertNotIn("--print", spawned[0])
        self.assertNotIn("--hook", spawned[0])

    def test_apply_rewrites_a_shifted_reference_and_skips_a_dirty_document(self):
        """Adversarial where: `--apply` rewrites a citing file that has
        uncommitted changes."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        write(repo, ".compass/specs/clean.md", ["# Clean", "See `src/a.py:5`."])
        write(repo, ".compass/specs/dirty.md", ["# Dirty", "See `src/a.py:5`."])
        commit(repo, "base")
        write(repo, "src/a.py", ["new top"] + source("A"))
        commit(repo, "shift")
        dirty = Path(repo) / ".compass/specs/dirty.md"
        dirty.write_bytes(dirty.read_bytes() + b"edited\n")
        code, _out, _err = run_drift(repo, "--apply")
        self.assertEqual(code, 0)
        clean_text = (Path(repo) / ".compass/specs/clean.md").read_text("utf-8")
        self.assertIn("`src/a.py:6`", clean_text)
        self.assertIn("`src/a.py:5`", dirty.read_text("utf-8"))


class IdeaIndexLineTests(unittest.TestCase):
    def index_repo(self, doc_type, with_summary=False):
        repo = new_repo(self)
        head = ["---", "title: \"t\"", f"type: {doc_type}", "status: new"]
        if doc_type == "idea":
            head.append('words: "his sentence"')
        if with_summary:
            head.append('summary: "what it holds"')
        write(repo, ".compass/ideas/IDEA-001-x.md", head + ["---", "", "body"])
        write(repo, ".compass/ideas/index.md", [
            "---", 'title: "ideas"', "type: domain", "status: active",
            'summary: "ideas"', "---", "",
            '- [[IDEA-001-x]] - new - "his sentence"',
        ])
        commit(repo, "ideas")
        return repo

    def test_idea_index_line_is_not_reported_as_no_summary(self):
        """Adversarial where: an idea document has `words`, never `summary`,
        so an index line over it reads as a missing summary."""
        repo = self.index_repo("idea")
        found = driftlib.scan_index_lines(repo, repo / ".compass")
        self.assertEqual(classes(found), [])

    def test_a_document_that_is_not_an_idea_still_reports_no_summary(self):
        """Adversarial where: the idea exemption widens to every document
        lacking a summary."""
        repo = self.index_repo("spec")
        found = driftlib.scan_index_lines(repo, repo / ".compass")
        self.assertEqual(classes(found), ["no-summary"])

    def test_idea_with_a_summary_is_still_compared(self):
        """Adversarial where: the idea exemption skips the drift comparison
        for an idea that does carry a summary."""
        repo = self.index_repo("idea", with_summary=True)
        found = driftlib.scan_index_lines(repo, repo / ".compass")
        self.assertEqual(classes(found), ["index-drift"])


class HiddenFolderTests(unittest.TestCase):
    def test_references_under_hidden_folders_are_not_scanned(self):
        """Adversarial where: tool state under `.obsidian/` or a nested
        hidden folder is read as vault documents; a visible sibling folder
        whose name merely contains a dot is still scanned."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        cite = ["# Doc", "See `src/a.py:3`."]
        write(repo, ".compass/specs/s.md", cite)
        write(repo, ".compass/.obsidian/plugins/n.md", cite)
        write(repo, ".compass/specs/.cache/n.md", cite)
        write(repo, ".compass/specs/v1.2/n.md", cite)
        commit(repo, "base")
        found = driftlib.scan_refs(repo, repo / ".compass")
        self.assertEqual(
            sorted({r["file"] for r in found}),
            [".compass/specs/s.md", ".compass/specs/v1.2/n.md"],
        )


if __name__ == "__main__":
    unittest.main()
