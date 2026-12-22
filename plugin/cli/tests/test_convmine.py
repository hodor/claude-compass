"""Tests for TASK-504: the miner drafts conventions from code and history.

`plugin/cli/convmine.py` and the `conventions mine` command do not exist
yet. Every test dispatches the command through `maincli.main` and never
imports the missing module, so collection never trips on it: maincli
answers an unknown subcommand with a nonzero exit, which is itself the
red result these tests pin until the command is built.

The contract comes from the plan text only. `conventions mine <repo>`
takes the repository it mines as its argument, writes draft entries under
the project vault's `.compass/conventions/` and its evidence pack under
the vault's scratch. The plan never names a pack file, so the tests read
the pack as the union of what the command prints and every text file the
run writes under `.compass/tmp/`; content assertions search that union,
never a guessed filename. Fixtures are throwaway git repositories planted
under `.compass/tmp/fixtures/`, the plan's own fixture home, and
`CLAUDE_PROJECT_DIR` points the vault lookup at a throwaway project so
drafts and the pack never land in this repository's own store.

Adversarial themes: the dominant identifier case is named with its
measured ratio and survives the one planted outlier; a tied folder is
recorded as "no convention here" and never drafted; rename and style-fix
commits reach the pack with their shas; the mined repository stays
hash-identical and every write lands inside the vault; a repository with
no commits reports itself and drafts nothing; and a mined draft never
loads through `--for`. The implementation-revealed themes add: a git
environment pointing elsewhere must not make the history pass read
another repository; a tracked symlink must not make the tree pass read
outside the named repository; a missing vault must make the run write
nothing anywhere; files the tree pass cannot read or parse are skipped
without failing the run; the consistency threshold and the minimum
sample are judged exactly on their boundaries; a subject naming both
rename and style classifies as rename; and allocated ids never reuse or
renumber an existing entry.
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402


def make_project(test_case):
    """A throwaway pair of directories under `.compass/tmp/fixtures/`: the
    git repository to mine and the project whose vault receives the drafts
    and the pack. A plain unique directory is used instead of
    `tempfile.mkdtemp()` because some hosts deny child processes any write
    under a temp-created root; the cleanup removes it."""
    base = Path(__file__).resolve().parents[3] / ".compass" / "tmp" / "fixtures"
    base.mkdir(parents=True, exist_ok=True)
    root = base / uuid.uuid4().hex
    project = root / "project"
    (project / ".compass").mkdir(parents=True)
    test_case.addCleanup(shutil.rmtree, root, True)
    return root


def with_vault_env(test_case, project):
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


def call_run(func, args):
    """Run a `main` entry point, converting a raw SystemExit (a stock
    argparse's own exit) into the same int-or-1 shape a normal return
    gives."""
    try:
        return func(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = call_run(maincli.main, argv)
    return code, out.getvalue(), err.getvalue()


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


def git_text(repo, *args):
    """A git call whose stdout is the answer, one trimmed line."""
    done = subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def tree_hash(root):
    """One sha256 per file under `root`, keyed by its relative path, with
    the `.git` internals skipped. Comparing two snapshots fails on any
    added, removed or changed file, which is the fixture-hash promise the
    plan's own constraint makes."""
    seen = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if ".git" in rel.parts:
            continue
        seen[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return seen


def frontmatter(path):
    """The parsed frontmatter of one draft entry: key to raw value."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    fields = {}
    for line in text[3:].split("---", 1)[0].splitlines():
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$", line)
        if match:
            fields[match.group(1)] = match.group(2).strip()
    return fields


# src/ plants seven snake_case function names and one camelCase outlier,
# so the measured strength is 7 of 8 whatever the extraction granularity.
A_BODY = (
    "def fetch_data():\n"
    "    return 1\n"
    "\n"
    "def total_rows():\n"
    "    return 2\n"
    "\n"
    "def next_page():\n"
    "    return 3\n"
    "\n"
    "def apply_limit():\n"
    "    return 4\n"
)

A_BODY_STYLED = A_BODY.replace("    return 1\n", "        return 1\n")

B_BODY_V1 = (
    "def load_rows():\n"
    "    return 1\n"
    "\n"
    "def row_count():\n"
    "    return 2\n"
    "\n"
    "def keep_going():\n"
    "    return 3\n"
    "\n"
    "def buildIndex():\n"
    "    return 4\n"
)

B_BODY_V2 = B_BODY_V1.replace("keep_going", "keep_looping")

# split/ ties snake_case and camelCase two apiece, below any consistency
# threshold the task could pick above a half.
C_BODY = (
    "def first_half():\n"
    "    return 1\n"
    "\n"
    "def secondHalf():\n"
    "    return 2\n"
    "\n"
    "def third_half():\n"
    "    return 3\n"
    "\n"
    "def fourthHalf():\n"
    "    return 4\n"
)

STRENGTH_FORMS = ("7 of 8", "7/8", "87.5", "0.875")

GIT_ID = ["-c", "user.name=tester", "-c", "user.email=tester@example.com"]


class FixtureFolderTests(unittest.TestCase):
    def test_fixtures_are_in_the_temp_folder_and_removed_with_read_only_files(self):
        with mock.patch.object(unittest.TestCase, "addCleanup") as register:
            root = make_project(self)
        self.assertTrue(root.is_relative_to(Path(tempfile.gettempdir())), str(root))
        repo = root / "repo"
        repo.mkdir()
        git_quiet(repo, "init", "-q")
        write(repo, "a.txt", "a")
        git_quiet(repo, "add", "-A")
        git_quiet(repo, *GIT_ID, "commit", "-q", "-m", "first")
        remove, *args = register.call_args.args
        remove(*args)
        self.assertFalse(root.exists(), "the fixture folder is left behind")


class MineCommandTests(unittest.TestCase):
    def setUp(self):
        root = make_project(self)
        self.project = root / "project"
        self.vault = self.project / ".compass"
        self.repo = root / "repo"
        self.repo.mkdir()
        with_vault_env(self, self.project)

    def _plant(self):
        """The full fixture: dominant and tied folders, one rename commit
        and one style-fix commit, with the two planted shas recorded."""
        write(self.repo, "src/a.py", A_BODY)
        write(self.repo, "src/b.py", B_BODY_V1)
        write(self.repo, "split/c.py", C_BODY)
        git_quiet(self.repo, "init", "-q")
        git_quiet(self.repo, "add", "-A")
        git_quiet(self.repo, *GIT_ID, "commit", "-q", "-m", "add identifier sample files")
        write(self.repo, "src/b.py", B_BODY_V2)
        git_quiet(self.repo, "add", "-A")
        git_quiet(
            self.repo, *GIT_ID, "commit", "-q", "-m", "rename keep_going to keep_looping"
        )
        write(self.repo, "src/a.py", A_BODY_STYLED)
        git_quiet(self.repo, "add", "-A")
        git_quiet(
            self.repo, *GIT_ID, "commit", "-q", "-m", "style: fix spacing in the sample module"
        )
        self.rename_sha = git_text(self.repo, "rev-parse", "HEAD~1")
        self.style_sha = git_text(self.repo, "rev-parse", "HEAD")

    def _mine(self):
        code, out, err = run_cli(["conventions", "mine", str(self.repo)])
        self.mine_code = code
        self.mine_out = out
        self.mine_err = err
        return code

    def _pack_text(self):
        """The pack's observable surface: what the run printed plus every
        text file the run wrote under the vault's scratch. The plan never
        names a pack file, so the assertions read this union instead of a
        guessed filename."""
        parts = [self.mine_out]
        scratch = self.vault / "tmp"
        if scratch.is_dir():
            for path in sorted(scratch.rglob("*")):
                if path.is_file():
                    try:
                        parts.append(path.read_text(encoding="utf-8"))
                    except UnicodeDecodeError:
                        continue
        return "\n".join(parts)

    def _drafts(self):
        """Every entry file the run wrote under the vault's conventions
        folder, excluding an index sync would own."""
        folder = self.vault / "conventions"
        if not folder.is_dir():
            return []
        return sorted(
            path
            for path in folder.iterdir()
            if path.suffix == ".md" and path.name != "index.md"
        )

    def test_mine_drafts_dominant_identifier_case_with_its_measured_strength(self):
        """Adversarial where: the dominant case is named with the actual
        7-of-8 ratio, not an assumed hundred percent, and the one planted
        outlier does not flip the call; the entry lands as a draft with
        the entry schema's fields and cites the planted files by line. A
        miner that mis-counts the strength, drops the outlier, writes an
        entry without evidence links, or lands it with the wrong status
        fails one of the checks."""
        self._plant()
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        drafts = self._drafts()
        self.assertTrue(drafts, "the run wrote no draft entry at all")
        matches = [d for d in drafts if "snake_case" in d.read_text(encoding="utf-8")]
        self.assertTrue(matches, "no draft names the dominant snake_case convention")
        for path in matches:
            with self.subTest(entry=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn("snake_case", text)
                self.assertTrue(
                    any(form in text for form in STRENGTH_FORMS),
                    f"no 7-of-8 strength rendering in the entry: {text[:200]!r}",
                )
                self.assertRegex(text, r"\b[ab]\.py:\d+", "no file:line evidence link")
                fields = frontmatter(path)
                self.assertEqual(fields.get("type"), "convention")
                self.assertEqual(fields.get("status"), "draft")
                self.assertRegex(fields.get("id", ""), r"^CONV-\d+$")
                paths = fields.get("paths", "").strip().strip("'\"")
                self.assertNotIn(paths, ("", "[]"), "the draft carries no paths")
                self.assertIn("summary", fields)
                self.assertLessEqual(
                    len(fields.get("summary", "").strip().strip("'\"")),
                    120,
                    "summary exceeds the schema's 120 characters",
                )

    def test_mine_split_folder_records_no_convention_here_and_drafts_no_rule(self):
        """Adversarial where: a folder tied between cases is recorded as
        "no convention here" and never drafted, while the dominant folder
        still yields its entry. A miner that invents a majority for the
        tied folder, stays silent about it, or drafts a rule for it anyway
        fails one direction."""
        self._plant()
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        self.assertIn("no convention here", self._pack_text().lower())
        drafts = self._drafts()
        self.assertTrue(drafts, "the dominant folder should still yield a draft")
        for path in drafts:
            with self.subTest(entry=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("split", text)
                self.assertNotIn("secondHalf", text)
                self.assertNotIn("fourthHalf", text)

    def test_mine_pack_carries_the_planted_rename_and_style_fix_commits_with_shas(self):
        """Adversarial where: the evidence pack records the commits that
        renamed an identifier and fixed style, each with its sha, so the
        human's one gate can check a draft's claim against real history.
        A miner that reads only the tree, drops one commit kind, or
        records shas without their kind fails one of the checks."""
        self._plant()
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        pack = self._pack_text()
        self.assertIn(self.rename_sha[:7], pack, "the rename commit's sha is absent")
        self.assertIn(self.style_sha[:7], pack, "the style-fix commit's sha is absent")
        self.assertIn("rename", pack.lower(), "no rename commit is classified")
        self.assertIn("style", pack.lower(), "no style-fix commit is classified")

    def test_mine_pack_run_leaves_the_fixture_repository_untouched_and_writes_inside_the_vault(self):
        """Adversarial where: mining never writes into the repository it
        mines, and every file the run does write lands under the vault's
        drafts or scratch. A miner that plants a cache in the fixture,
        rewrites a planted file, or writes beside the vault fails the hash
        or the confinement check."""
        self._plant()
        before_repo = tree_hash(self.repo)
        before_project = {
            path.relative_to(self.project).as_posix()
            for path in self.project.rglob("*")
            if path.is_file()
        }
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        self.assertEqual(tree_hash(self.repo), before_repo, "the fixture tree changed")
        after = {
            path.relative_to(self.project).as_posix()
            for path in self.project.rglob("*")
            if path.is_file()
        }
        for rel in sorted(after - before_project):
            with self.subTest(path=rel):
                self.assertTrue(
                    rel.startswith(".compass/conventions/")
                    or rel.startswith(".compass/tmp/"),
                    f"wrote outside the vault's drafts and scratch: {rel}",
                )

    def test_mine_repository_without_history_reports_and_drafts_nothing(self):
        """Adversarial where: a repository with no commits is a normal
        empty state, the miner's mirror of the empty conventions store:
        the command says there is no history, exits 0, and writes no draft
        entries. A miner that crashes on a missing HEAD, stays silent, or
        drafts rules from nothing fails one of the checks."""
        git_quiet(self.repo, "init", "-q")
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        self.assertIn("history", self._pack_text().lower(), "the run never says why")
        self.assertEqual(
            self._drafts(), [], "drafted entries from a repository with no history"
        )

    def test_mined_drafts_never_appear_in_for_output(self):
        """Adversarial where: the drafted set reaches no agent before the
        human approves it, because the fetch reads active entries only. A
        fetch that lets a mined draft load returns its id or its summary
        for a path the draft governs, which this test plants and queries
        directly."""
        self._plant()
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        drafts = self._drafts()
        self.assertTrue(drafts, "the run wrote no draft entry to keep hidden")
        ids = [frontmatter(d).get("id", "") for d in drafts]
        summaries = [frontmatter(d).get("summary", "") for d in drafts]
        target = self.repo / "src" / "a.py"
        code, out, err = run_cli(["conventions", "--for", str(target)])
        self.assertEqual(code, 0, err)
        for conv_id in ids:
            with self.subTest(what=f"id {conv_id}"):
                self.assertNotIn(conv_id, out)
        for summary in summaries:
            with self.subTest(what=f"summary {summary}"):
                self.assertNotIn(summary, out)


    def test_mine_reads_only_the_named_repository_when_git_env_points_elsewhere(self):
        """Adversarial where: the process environment carries GIT_DIR and
        GIT_WORK_TREE for some other repository, the way a harness running
        the miner inside a shared worktree can, and the miner's git child
        inherits both. The history pass then reads that other repository's
        commits and the pack for the named repository carries a foreign
        subject, while the named repository's own history never appears.
        A miner that scrubs the git environment or scopes git at the named
        path keeps both out; the leak shows the named repository was not
        the one read."""
        foreign = self.project.parent / "foreign"
        inner = foreign / "inner"
        write(foreign, "mod_b/b.py", "def FirstHalf():\n    return 1\n")
        git_quiet(foreign, "init", "-q")
        git_quiet(foreign, "add", "-A")
        git_quiet(
            foreign, *GIT_ID, "commit", "-q", "-m", "style: FOREIGN_SECRET_MARKER"
        )
        write(inner, "src/a.py", A_BODY)
        git_quiet(inner, "init", "-q")
        git_quiet(inner, "add", "-A")
        git_quiet(inner, *GIT_ID, "commit", "-q", "-m", "rename inner_helper to inner_util")
        inner_sha = git_text(inner, "rev-parse", "HEAD")
        env = {
            "GIT_DIR": (foreign / ".git").resolve().as_posix(),
            "GIT_WORK_TREE": foreign.resolve().as_posix(),
        }
        with mock.patch.dict(os.environ, env):
            code, out, err = run_cli(["conventions", "mine", str(inner)])
        self.mine_code = code
        self.mine_out = out
        self.mine_err = err
        self.assertEqual(code, 0, self.mine_err)
        pack = self._pack_text()
        with self.subTest(what="the foreign repository's history"):
            self.assertNotIn("FOREIGN_SECRET_MARKER", pack)
        with self.subTest(what="the named repository's history"):
            self.assertIn(inner_sha[:7], pack)

    def test_mine_never_reads_a_tracked_symlink_out_of_the_repository(self):
        """Adversarial where: the named repository tracks a symlink whose
        target sits outside it, and the tree pass follows the link and
        parses the outside file, so the measured counts include a file
        the named repository does not hold and its evidence cites the
        outside content. A miner that skips symlinked files or refuses to
        read through them keeps the outside markers out of the pack and
        every draft entry."""
        outside = self.project.parent / "outside"
        secret = write(
            outside,
            "secret.py",
            "# OUTSIDE_SECRET_MARKER\ndef secretOutsideLeak():\n    return 1\n",
        )
        write(self.repo, "src/a.py", A_BODY)
        try:
            os.symlink(str(secret.resolve()), str(self.repo / "src" / "leak.py"))
        except OSError:
            self.skipTest("symlinks cannot be created on this host")
        git_quiet(self.repo, "init", "-q")
        git_quiet(self.repo, "add", "-A")
        git_quiet(self.repo, *GIT_ID, "commit", "-q", "-m", "add identifier sample files")
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        pack = self._pack_text()
        with self.subTest(what="the pack"):
            self.assertNotIn("OUTSIDE_SECRET_MARKER", pack)
            self.assertNotIn("secretOutsideLeak", pack)
        for path in self._drafts():
            with self.subTest(entry=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("OUTSIDE_SECRET_MARKER", text)
                self.assertNotIn("secretOutsideLeak", text)
                self.assertNotIn("leak.py", text)

    def test_mine_with_no_vault_anywhere_writes_nothing_and_exits_one(self):
        """Adversarial where: the run starts in a directory whose ancestry
        holds no .compass vault and the environment names no project, so
        the miner has nowhere to put the pack or the drafts. It must say
        so and exit 1 without falling back to writing beside the mined
        repository or under the current directory; a miner that creates a
        vault out of thin air or writes the pack next to the repo fails
        the hash or the folder checks."""
        self._plant()
        before_repo = tree_hash(self.repo)
        old_cwd = os.getcwd()
        self.addCleanup(os.chdir, old_cwd)
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": ""}):
            os.chdir(tempfile.gettempdir())
            code, out, err = run_cli(["conventions", "mine", str(self.repo)])
        self.assertEqual(code, 1, "a run with no vault must refuse")
        self.assertIn("no .compass vault", err)
        self.assertEqual(tree_hash(self.repo), before_repo, "the fixture tree changed")
        self.assertFalse(
            (self.vault / "tmp").exists(), "a pack landed with no vault to hold it"
        )
        self.assertFalse(
            (self.vault / "conventions").exists(),
            "a draft landed with no vault to hold it",
        )

    def test_mine_skips_files_the_tree_pass_cannot_read_or_parse(self):
        """Adversarial where: the repository holds a Python file in a
        non-utf-8 encoding and one whose syntax does not parse. The tree
        pass must skip both and mine the files it can read; a miner that
        crashes on either, or lets their bytes reach the pack or a draft
        entry, fails one of the checks."""
        write(self.repo, "src/a.py", A_BODY)
        (self.repo / "bad_encoding.py").write_bytes(
            "# UNREADABLE_SECRET\ndef badEncodingName():\n    return 1\n".encode("utf-16")
        )
        write(self.repo, "broken_syntax.py", "# PARSE_SECRET\ndef broken(:\n")
        git_quiet(self.repo, "init", "-q")
        git_quiet(self.repo, "add", "-A")
        git_quiet(self.repo, *GIT_ID, "commit", "-q", "-m", "add sample files")
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        pack = self._pack_text()
        self.assertIn("Tree pass over 1 tracked Python files", pack)
        self.assertNotIn("UNREADABLE_SECRET", pack)
        self.assertNotIn("PARSE_SECRET", pack)
        for path in self._drafts():
            with self.subTest(entry=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("badEncodingName", text)
                self.assertNotIn("broken_syntax", text)

    def test_mine_drafts_exactly_at_the_consistency_threshold_boundary(self):
        """Adversarial where: one folder's verb-first rate sits exactly on
        the consistency threshold and another's one step below it. The
        boundary value must draft and the step below must not, so an
        off-by-one in the comparison flips a call and fails a line."""
        threshold_body = (
            "def fetch_rows():\n"
            "    return 1\n"
            "\n"
            "def load_rows():\n"
            "    return 2\n"
            "\n"
            "def count_rows():\n"
            "    return 3\n"
            "\n"
            "def row_total():\n"
            "    return 4\n"
        )
        below_body = threshold_body.replace("count_rows", "page_anchor")
        write(self.repo, "t1/m.py", threshold_body)
        write(self.repo, "t2/m.py", below_body)
        git_quiet(self.repo, "init", "-q")
        git_quiet(self.repo, "add", "-A")
        git_quiet(self.repo, *GIT_ID, "commit", "-q", "-m", "add sample files")
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        pack = self._pack_text()
        self.assertIn("t1: verb-first (3 of 4, 0.750) - drafted", pack)
        self.assertIn(
            "t2: no convention here (2 of 4 function names start with a verb)", pack
        )

    def test_mine_judges_a_folder_at_the_minimum_sample_boundary(self):
        """Adversarial where: one folder holds exactly the minimum sample
        of three names and another holds two. The three-name folder must
        be judged and the two-name folder recorded as too small, so an
        off-by-one at the sample size drops or invents one side."""
        write(
            self.repo,
            "min3/m.py",
            "def first():\n    return 1\n\ndef second():\n    return 2\n"
            "\ndef third():\n    return 3\n",
        )
        write(
            self.repo,
            "min2/m.py",
            "def first():\n    return 1\n\ndef second():\n    return 2\n",
        )
        git_quiet(self.repo, "init", "-q")
        git_quiet(self.repo, "add", "-A")
        git_quiet(self.repo, *GIT_ID, "commit", "-q", "-m", "add sample files")
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        pack = self._pack_text()
        self.assertIn("min3: snake_case (3 of 3, 1.000) - drafted", pack)
        self.assertIn("min2: no convention here (only 2 names)", pack)

    def test_mine_classifies_a_subject_naming_both_rename_and_style_as_rename(self):
        """Adversarial where: one commit subject carries both the rename
        word and the style word. The classification must settle on rename,
        so the sha lands in the rename section and never opens a style
        section of its own; a classifier that lets the style word win, or
        that drops the commit entirely, fails one direction."""
        write(self.repo, "src/a.py", A_BODY)
        git_quiet(self.repo, "init", "-q")
        git_quiet(self.repo, "add", "-A")
        git_quiet(
            self.repo,
            *GIT_ID,
            "commit",
            "-q",
            "-m",
            "rename helper and style the call site",
        )
        sha = git_text(self.repo, "rev-parse", "HEAD")
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        pack = self._pack_text()
        self.assertIn("## Rename commits", pack)
        self.assertIn(f"- {sha[:7]} rename helper and style the call site", pack)
        self.assertNotIn("## Style-fix commits", pack)

    def test_mine_allocates_fresh_ids_above_existing_store_entries(self):
        """Adversarial where: the store already holds a retired entry with
        a number, and a fresh mine must allocate ids past it. The retired
        file must keep its id and its bytes, and no new draft may reuse
        the number; an allocator that renumbers or reuses existing ids
        fails one of the checks."""
        store = self.vault / "conventions"
        store.mkdir(parents=True)
        retired = store / "CONV-007-retired-style.md"
        retired_text = (
            "---\n"
            "title: retired style rule\n"
            "type: convention\n"
            "status: retired\n"
            "tier: mechanical\n"
            'paths: ["**"]\n'
            "area: code-style\n"
            "tags: [naming]\n"
            "summary: retired entry\n"
            "id: CONV-007\n"
            "created: 2026-01-01\n"
            "updated: 2026-01-01\n"
            "retired_reason: superseded\n"
            "---\n"
            "\n"
            "old rule\n"
        )
        retired.write_text(retired_text, encoding="utf-8")
        self._plant()
        code = self._mine()
        self.assertEqual(code, 0, self.mine_err)
        mined = [path for path in self._drafts() if path != retired]
        self.assertTrue(mined, "the run drafted nothing past the retired entry")
        for path in mined:
            with self.subTest(entry=path.name):
                fields = frontmatter(path)
                conv_id = fields.get("id", "")
                self.assertRegex(conv_id, r"^CONV-\d+$")
                self.assertGreater(
                    int(conv_id.split("-")[1]), 7, "an existing number was reused"
                )
        self.assertEqual(
            retired.read_text(encoding="utf-8"),
            retired_text,
            "the retired entry was rewritten",
        )


if __name__ == "__main__":
    unittest.main()
