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
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import driftlib  # noqa: E402
import maincli  # noqa: E402
import tmplib  # noqa: E402
from commands import drift, validate  # noqa: E402

DRIFT_DIR = ".compass/archive/drift"
LOG = f"{DRIFT_DIR}/log.jsonl"
EPOCH = 1_700_000_000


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
    case.addCleanup(tmplib.remove_tree, repo)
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


def commit_at(repo, message, when):
    """Commit everything under `repo` with author and committer time `when`
    seconds after `EPOCH`; return the full sha."""
    git(repo, "add", "-A", "--", ".")
    stamp = f"@{EPOCH + when} +0000"
    done = subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", message],
        capture_output=True, text=True, encoding="utf-8",
        env=dict(os.environ, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp),
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr)
    return git(repo, "rev-parse", "HEAD")


def nested_vault(case):
    """A project repository whose `.compass` vault is a repository of its own
    that the project ignores; return `(project, vault)`."""
    project = new_repo(case)
    write(project, ".gitignore", [".compass/"])
    vault = project / ".compass"
    vault.mkdir()
    git(vault, "init", "-q")
    git(vault, "config", "user.name", "Tester")
    git(vault, "config", "user.email", "tester@example.invalid")
    git(vault, "config", "core.autocrlf", "false")
    git(vault, "config", "commit.gpgsign", "false")
    return project, vault


def doc_lines(cite, git_commit=None):
    head = ["---", 'title: "d"', "type: spec", "status: draft"]
    if git_commit:
        head.append(f'git_commit: "{git_commit}"')
    return head + ["---", "", cite]


def only(records):
    assert len(records) == 1, records
    return records[0]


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


class BaseTests(unittest.TestCase):
    """The base of a reference is the project commit the citing text was
    written against."""

    def test_base_moves_forward_to_the_commit_that_adds_the_cited_path(self):
        """Adversarial where: the vault commit predates the cited file, the
        base stays at a commit without it and the reference is unclassifiable
        for the rest of its life."""
        project, vault = nested_vault(self)
        write(project, "src/other.py", source("O"))
        commit_at(project, "first", 1000)
        write(vault, "specs/s.md", doc_lines("See `src/new.py:3`."))
        commit_at(vault, "doc", 2000)
        write(project, "src/new.py", source("N"))
        added = commit_at(project, "add new", 3000)
        later = source("N")
        later[8] = "N9 edited"
        write(project, "src/new.py", later)
        commit_at(project, "edit below", 4000)
        record = only(driftlib.scan_refs(project, vault))
        self.assertEqual(record["base"], added)
        self.assertEqual(record["class"], "changed-elsewhere")

    def test_base_moves_forward_to_the_first_commit_that_covers_the_range(self):
        """Adversarial where: the cited file exists at the base but is shorter
        than the cited range, which reads as malformed instead of as a file
        that had not yet grown to that line."""
        project, vault = nested_vault(self)
        write(project, "src/new.py", source("N", 2))
        commit_at(project, "short", 1000)
        write(vault, "specs/s.md", doc_lines("See `src/new.py:5`."))
        commit_at(vault, "doc", 2000)
        write(project, "src/new.py", source("N", 4))
        commit_at(project, "grow a little", 3000)
        write(project, "src/new.py", source("N", 8))
        covers = commit_at(project, "covers line 5", 4000)
        record = only(driftlib.scan_refs(project, vault))
        self.assertEqual(record["base"], covers)
        self.assertEqual(record["class"], "unchanged")

    def test_base_moves_forward_in_one_repository_too(self):
        """Adversarial where: the forward move is made only for a nested
        vault, so a document committed before the code it cites stays
        unclassifiable."""
        repo = new_repo(self)
        write(repo, ".compass/specs/s.md", doc_lines("See `src/new.py:3`."))
        commit_at(repo, "doc first", 1000)
        write(repo, "src/new.py", source("N"))
        added = commit_at(repo, "code later", 2000)
        record = only(driftlib.scan_refs(repo, repo / ".compass"))
        self.assertEqual(record["base"], added)
        self.assertEqual(record["class"], "unchanged")

    def test_a_base_that_already_holds_the_range_does_not_move(self):
        """Adversarial where: the forward move fires for every reference and
        hides a real change between the base and HEAD."""
        project, vault = nested_vault(self)
        write(project, "src/new.py", source("N"))
        first = commit_at(project, "add", 1000)
        write(vault, "specs/s.md", doc_lines("See `src/new.py:3`."))
        commit_at(vault, "doc", 2000)
        edited = source("N")
        edited[2] = "N3 edited"
        write(project, "src/new.py", edited)
        commit_at(project, "edit cited line", 3000)
        record = only(driftlib.scan_refs(project, vault))
        self.assertEqual(record["base"], first)
        self.assertEqual(record["class"], "changed")

    def test_frontmatter_git_commit_later_than_the_base_is_the_base(self):
        """Adversarial where: the document names the commit it was written at
        and the base ignores it, so code that changed between the vault
        commit and that commit reads as drift."""
        project, vault = nested_vault(self)
        write(project, "src/new.py", source("N"))
        commit_at(project, "add", 1000)
        edited = source("N")
        edited[2] = "N3 edited"
        write(project, "src/new.py", edited)
        written_at = commit_at(project, "edit cited line", 3000)
        write(vault, "specs/s.md", doc_lines("See `src/new.py:3`.", written_at[:10]))
        commit_at(vault, "doc", 2000)
        record = only(driftlib.scan_refs(project, vault))
        self.assertEqual(record["base"], written_at)
        self.assertEqual(record["class"], "unchanged")

    def test_frontmatter_git_commit_older_than_the_base_is_ignored(self):
        """Adversarial where: an old `git_commit` pulls the base back behind
        the commit the citing line was written against, so every later edit
        of the code reads as drift and an applied rewrite would not hold."""
        project, vault = nested_vault(self)
        write(project, "src/new.py", source("N"))
        old = commit_at(project, "add", 500)
        edited = source("N")
        edited[2] = "N3 edited"
        write(project, "src/new.py", edited)
        current = commit_at(project, "edit cited line", 1000)
        write(vault, "specs/s.md", doc_lines("See `src/new.py:3`.", old[:10]))
        commit_at(vault, "doc", 2000)
        record = only(driftlib.scan_refs(project, vault))
        self.assertEqual(record["base"], current)
        self.assertEqual(record["class"], "unchanged")

    def test_git_commit_that_lacks_the_cited_lines_moves_forward(self):
        """Adversarial where: a document written in a worktree names a commit
        at which the cited file is still shorter than the cited range, and the
        citation reads as malformed for good."""
        project, vault = nested_vault(self)
        write(project, "src/new.py", source("N", 2))
        short = commit_at(project, "short", 100)
        write(project, "src/new.py", source("N", 8))
        grown = commit_at(project, "grown", 200)
        write(vault, "specs/s.md", doc_lines("See `src/new.py:5`.", short[:10]))
        commit_at(vault, "doc", 300)
        record = only(driftlib.scan_refs(project, vault))
        self.assertEqual(record["base"], grown)
        self.assertEqual(record["class"], "unchanged")

    def test_unresolvable_git_commit_falls_back_to_the_base(self):
        """Adversarial where: a `git_commit` naming no commit of the project
        leaves the reference with no base."""
        project, vault = nested_vault(self)
        write(project, "src/new.py", source("N"))
        added = commit_at(project, "add", 1000)
        write(vault, "specs/s.md", doc_lines("See `src/new.py:3`.", "deadbeef"))
        commit_at(vault, "doc", 2000)
        record = only(driftlib.scan_refs(project, vault))
        self.assertEqual(record["base"], added)
        self.assertEqual(record["class"], "unchanged")

    def test_two_references_on_one_line_get_their_own_bases(self):
        """Adversarial where: the forward move is made per citing line, so a
        second reference on the line that needs no move is carried along."""
        project, vault = nested_vault(self)
        write(project, "src/old.py", source("O"))
        first = commit_at(project, "old", 1000)
        write(vault, "specs/s.md", doc_lines("See `src/old.py:3` and `src/new.py:3`."))
        commit_at(vault, "doc", 2000)
        write(project, "src/new.py", source("N"))
        added = commit_at(project, "new", 3000)
        found = {r["ref_path"]: r for r in driftlib.scan_refs(project, vault)}
        self.assertEqual(found["src/old.py"]["base"], first)
        self.assertEqual(found["src/new.py"]["base"], added)


class ForeignPathTests(unittest.TestCase):
    def cite(self, repo, cite):
        write(repo, ".compass/specs/s.md", doc_lines(cite))
        commit(repo, "doc")

    def test_path_absent_everywhere_and_never_in_history_is_foreign(self):
        """Adversarial where: a path of another project, under a folder name
        this repository also has, is reported as unclassifiable for good."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        commit(repo, "code")
        self.cite(repo, "See `src/other_project.py:3`.")
        record = only(driftlib.scan_refs(repo, repo / ".compass"))
        self.assertEqual(record["class"], "foreign")

    def test_foreign_path_is_not_a_finding_of_the_command(self):
        """Adversarial where: the foreign class reaches the report and the
        validate warning."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        commit(repo, "code")
        self.cite(repo, "See `src/other_project.py:3`.")
        self.assertEqual(drift.collect_records(repo, repo / ".compass"), [])
        code, out, _err = run_drift(repo, "--print")
        self.assertEqual(code, 0)
        self.assertIn("clean", out)

    def test_path_deleted_before_the_base_stays_unclassifiable(self):
        """Adversarial where: any path missing at the base and at HEAD is
        called foreign, hiding a citation of code the repository once held."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        write(repo, "src/gone.py", source("G"))
        commit(repo, "code")
        git(repo, "rm", "-q", "src/gone.py")
        commit(repo, "remove")
        self.cite(repo, "See `src/gone.py:3`.")
        record = only(driftlib.scan_refs(repo, repo / ".compass"))
        self.assertEqual(record["class"], "unclassifiable")

    def test_path_present_only_in_the_working_tree_stays_unclassifiable(self):
        """Adversarial where: a cited file that is written but not yet
        committed is taken for another project's file."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        commit(repo, "code")
        self.cite(repo, "See `src/draft.py:3`.")
        write(repo, "src/draft.py", source("D"))
        record = only(driftlib.scan_refs(repo, repo / ".compass"))
        self.assertEqual(record["class"], "unclassifiable")

    def test_path_that_exists_at_head_is_never_foreign(self):
        """Adversarial where: a path added after the document is read as
        foreign before the base moves forward."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        commit(repo, "code")
        self.cite(repo, "See `src/later.py:3`.")
        write(repo, "src/later.py", source("L"))
        commit(repo, "later")
        record = only(driftlib.scan_refs(repo, repo / ".compass"))
        self.assertEqual(record["class"], "unchanged")


def typed_doc(doc_type, cite, git_commit=None):
    head = ["---", 'title: "d"', f"type: {doc_type}", "status: draft",
            'summary: "s"']
    if git_commit:
        head.append(f'git_commit: "{git_commit}"')
    return head + ["---", "", cite]


class RecordOfItsDateTests(unittest.TestCase):
    def changed_repo(self, rel, lines):
        """A repo whose document `rel` cites `src/a.py:3`, a line changed
        after the document was committed."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        write(repo, rel, lines)
        commit_at(repo, "doc and code", 100)
        edited = source("A")
        edited[2] = "A3 edited"
        write(repo, "src/a.py", edited)
        commit_at(repo, "edit", 200)
        return repo

    def klass(self, repo, rel):
        found = [r for r in driftlib.scan_refs(repo, repo / ".compass")
                 if r["file"] == rel]
        return only(found)["class"]

    def test_research_document_is_a_record_of_its_date(self):
        """Adversarial where: a research note that quoted code correctly on
        its day is reported as an open finding once the code moves on."""
        rel = ".compass/specs/r.md"
        repo = self.changed_repo(rel, typed_doc("research", "See `src/a.py:3`."))
        self.assertEqual(self.klass(repo, rel), "record")

    def test_handoff_and_review_types_are_records(self):
        """Adversarial where: only `research` is recognised among the record
        types."""
        for kind in ("handoff", "review"):
            with self.subTest(kind=kind):
                rel = f".compass/specs/{kind}.md"
                repo = self.changed_repo(rel, typed_doc(kind, "See `src/a.py:3`."))
                self.assertEqual(self.klass(repo, rel), "record")

    def test_documents_under_research_and_handoffs_folders_are_records(self):
        """Adversarial where: the folder rule is applied to the first path
        segment only, or only to `research/`."""
        for rel in (".compass/research/topic/r.md", ".compass/handoffs/h.md",
                    ".compass/unit/research/r.md"):
            with self.subTest(rel=rel):
                repo = self.changed_repo(rel, typed_doc("spec", "See `src/a.py:3`."))
                self.assertEqual(self.klass(repo, rel), "record")

    def test_living_documents_are_still_checked_against_today(self):
        """Adversarial where: the record rule widens to every document, so a
        plan or spec citing moved code goes unreported."""
        for kind in ("spec", "plan", "decision"):
            with self.subTest(kind=kind):
                rel = f".compass/specs/{kind}.md"
                repo = self.changed_repo(rel, typed_doc(kind, "See `src/a.py:3`."))
                self.assertEqual(self.klass(repo, rel), "changed")

    def test_a_folder_named_like_a_record_folder_only_by_prefix_is_living(self):
        """Adversarial where: the folder test is a substring match."""
        rel = ".compass/researchers/r.md"
        repo = self.changed_repo(rel, typed_doc("spec", "See `src/a.py:3`."))
        self.assertEqual(self.klass(repo, rel), "changed")

    def test_record_document_is_judged_at_its_git_commit_even_when_older(self):
        """Adversarial where: the written-at commit of a record is dropped
        when it is older than the base, so code that changed between the two
        reads as the record's own drift."""
        project, vault = nested_vault(self)
        write(project, "src/a.py", source("A"))
        old = commit_at(project, "add", 100)
        edited = source("A")
        edited[2] = "A3 edited"
        write(project, "src/a.py", edited)
        commit_at(project, "edit", 200)
        write(vault, "research/r.md", typed_doc("research", "See `src/a.py:3`.", old[:10]))
        commit_at(vault, "doc", 300)
        record = only(driftlib.scan_refs(project, vault))
        self.assertEqual(record["base"], old)
        self.assertEqual(record["class"], "record")

    def test_unchanged_citation_in_a_record_stays_unchanged(self):
        """Adversarial where: every citation of a record is relabelled."""
        rel = ".compass/research/r.md"
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        write(repo, rel, typed_doc("research", "See `src/a.py:3`."))
        commit_at(repo, "doc and code", 100)
        self.assertEqual(self.klass(repo, rel), "unchanged")

    def test_apply_leaves_a_record_document_alone(self):
        """Adversarial where: `--apply` rewrites a shifted reference inside a
        record, falsifying what the document said on its date."""
        rel = ".compass/research/r.md"
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        write(repo, rel, typed_doc("research", "See `src/a.py:5`."))
        commit_at(repo, "doc and code", 100)
        write(repo, "src/a.py", ["new top"] + source("A"))
        commit_at(repo, "shift", 200)
        before = (Path(repo) / rel).read_bytes()
        run_drift(repo, "--apply")
        self.assertEqual((Path(repo) / rel).read_bytes(), before)


class RecordBucketTests(unittest.TestCase):
    def mixed_repo(self):
        """One open finding (a spec) and one record (a research note), both
        citing code edited after they were written."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        write(repo, ".compass/specs/s.md", typed_doc("spec", "See `src/a.py:3`."))
        write(repo, ".compass/research/r.md", typed_doc("research", "See `src/a.py:4`."))
        commit_at(repo, "docs and code", 100)
        edited = source("A")
        edited[2], edited[3] = "A3 edited", "A4 edited"
        write(repo, "src/a.py", edited)
        commit_at(repo, "edit", 200)
        return repo

    def rows(self, repo):
        return [json.loads(line) for line in
                (Path(repo) / LOG).read_text("utf-8").splitlines() if line.strip()]

    def test_records_get_their_own_section_and_are_not_counted_as_findings(self):
        """Adversarial where: the record bucket is folded into the findings
        table or its count."""
        repo = self.mixed_repo()
        code, out, _err = run_drift(repo, "--print")
        self.assertEqual(code, 0)
        self.assertIn("## Counts (1 findings)", out)
        self.assertIn("- record of its date: 1", out)
        self.assertIn("## Record of its date (1)", out)
        findings, _sep, dated = out.partition("## Record of its date")
        self.assertIn(".compass/specs/s.md", findings)
        self.assertNotIn(".compass/research/r.md", findings)
        self.assertIn(".compass/research/r.md", dated)

    def test_log_row_counts_only_open_findings_and_names_the_records(self):
        """Adversarial where: the log row sums the record bucket into the
        counts that `compass validate` reads."""
        repo = self.mixed_repo()
        run_drift(repo)
        row = self.rows(repo)[-1]
        self.assertEqual(sum(row["counts"].values()), 1)
        self.assertEqual(row["record"], 1)
        path = Path(repo) / DRIFT_DIR / row["report"]
        report = path.read_text("utf-8")
        self.assertEqual(len(drift._report_keys(str(path))), 1)
        self.assertIn("Record of its date", report)

    def test_only_records_write_no_report_and_clear_the_validate_warning(self):
        """Adversarial where: a vault whose only drift is in records keeps a
        `drift_open` warning alive."""
        repo = new_repo(self)
        write(repo, "src/a.py", source("A"))
        write(repo, ".compass/research/r.md", typed_doc("research", "See `src/a.py:3`."))
        commit_at(repo, "doc and code", 100)
        edited = source("A")
        edited[2] = "A3 edited"
        write(repo, "src/a.py", edited)
        commit_at(repo, "edit", 200)
        code, out, _err = run_drift(repo)
        self.assertEqual(code, 0)
        self.assertIn("clean", out)
        self.assertEqual(self.rows(repo)[-1]["report"], "clean")
        self.assertEqual(self.rows(repo)[-1]["record"], 1)
        self.assertEqual(list((Path(repo) / DRIFT_DIR).glob("DRIFT-*.md")), [])
        _errors, warnings = validate.check_vault(repo / ".compass")
        self.assertEqual([w for w in warnings if w.startswith("drift_open")], [])

    def test_validate_warning_counts_open_findings_only(self):
        """Adversarial where: the validate warning reads two findings when one
        is open and one is a record."""
        repo = self.mixed_repo()
        run_drift(repo)
        _errors, warnings = validate.check_vault(repo / ".compass")
        found = [w for w in warnings if w.startswith("drift_open")]
        self.assertEqual(len(found), 1)
        self.assertIn("1 finding(s)", found[0])

    def test_an_identical_record_set_does_not_defeat_the_report_dedupe(self):
        """Adversarial where: the record table is read back as findings, so a
        rerun with the same open findings writes a second report."""
        repo = self.mixed_repo()
        run_drift(repo)
        run_drift(repo)
        self.assertEqual(len(list((Path(repo) / DRIFT_DIR).glob("DRIFT-*.md"))), 1)
        self.assertTrue(self.rows(repo)[-1].get("same"))


if __name__ == "__main__":
    unittest.main()
