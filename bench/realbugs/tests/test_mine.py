"""Pre-build contract tests for bench/realbugs/mine.py (TASK-488).

Adversarial themes: a cutoff check that keeps a pull request or issue from
inside the training window; a file filter that counts every changed file
as a test, or keeps a pull request that changes only source or only
tests; a row builder that swaps the fix patch with its proving test, so
grading measures the wrong artifact; a verification that keeps a row
whose proving test passes on the buggy base commit, skips an unbuildable
environment without naming the reason, or keeps a row whose test still
fails after the fix; a throwaway copy left behind by a killed run that
the next run works beside; a source repository the verification writes
into; a miner that writes to GitHub through the gh CLI, or keeps
searching a spent rate limit; and a snapshot the pool cannot read back.
Every test runs against a fake gh script and fixture git repositories
under a temporary folder, never the network.

Module contract the tests pin:

mine.py

    CUTOFF = date(2026, 6, 30)
        the mining cutoff: 2026-06-30, the latest training cutoff among the
        measured models. A pull request or issue opened on or
        before this date is skipped.

    RateLimited
        raised when the gh CLI reports the search rate limit is exhausted;
        str() of it names the rate limit. No search call is made.

    candidates(gh_command, *, cutoff=CUTOFF) -> (rows, skips)
        reads GitHub only through gh_command, a list of argv tokens naming
        the gh CLI (production: ["gh"]; the tests pass
        [sys.executable, fake_gh_script]). rows: one row per merged pull
        request that passes every filter, carrying the pool snapshot
        fields: instance_id (names the linked issue gh reported), repo (the
        pull request's owner/name), base_commit (the pull request's base
        commit), patch (only the source-file changes), test_patch (only the
        test-file changes), problem_statement (the linked issue's text) and
        created_at (the linked issue's opening date, ISO 8601 UTC, as gh
        reported it). skips: one dict per skipped pull request whose
        non-empty reason names the pull request and why it was skipped.
        A pull request opened on or before the cutoff, one closing no
        issue, an issue opened on or before the cutoff, and a pull request
        whose changed files include no test file or no source file are
        skipped. A changed file under a tests/ folder is a test file; every
        other changed file is a source file. The pinned gh calls, all
        read-only: gh api rate_limit (checked before anything else);
        gh search prs --merged --language python --json ...;
        gh pr view --repo OWNER/NAME NUMBER --json baseRefOid,closingIssuesReferences;
        gh issue view --repo OWNER/NAME NUMBER --json number,title,body,createdAt;
        gh api repos/OWNER/NAME/pulls/NUMBER/files. Nothing is ever written
        to GitHub.

    verify(row, repos_dir, *, root, install_command, test_command) -> dict
        verifies one candidate's proving test in a throwaway copy: clones
        the fixture repository repos_dir/OWNER__NAME (row["repo"] with /
        mapped to __) at row["base_commit"] under root, a marked root,
        applies test_patch, runs install_command then test_command (argv
        token lists, run with the copy as the working directory). Returns
        {"verdict": "kept" | "rejected" | "skipped", "reason": str or
        None}. A test that passes on the base commit is rejected as not
        proving the fix; a test that still fails with the fix applied is
        rejected; a failing install_command is skipped with its reason; a
        test that fails before and passes after is kept. The copy is
        removed before returning, the source repository is never modified,
        and at the start every direct-child copy folder under root with no
        live progress entry is deleted, so a killed run leaves nothing for
        the next.

    write_snapshot(rows, out_dir) -> Path
        writes rows in the pool's snapshot format, one JSON object per
        line, to out_dir/mined.jsonl and returns that path, so
        pool.py build reads them.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "plugin" / "cli"))
import tmplib  # noqa: E402

REALBUGS_DIR = Path(__file__).resolve().parents[1]
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import mine  # noqa: E402

POOL_PY = REALBUGS_DIR / "pool.py"
POOL_MODEL = "claude-opus-5-5"  # pool.py cutoff 2026-06-30; the mined rows must be included against it
INSTALL_COMMAND = [sys.executable, "-m", "compileall", "-q", "src"]
TEST_COMMAND = [sys.executable, "tests/test_fix.py"]

# Canned diffs for the field-mapping tests. Each carries its own sentinel so
# a swap between patch and test_patch is caught even when both are diff text.
SOURCE_DIFF = (
    "diff --git a/src/app.py b/src/app.py\n"
    "--- a/src/app.py\n"
    "+++ b/src/app.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def f():\n"
    "-    return 0\n"
    "+    return 1  # source-fix-sentinel-488\n"
)
TEST_DIFF = (
    "diff --git a/tests/test_fix.py b/tests/test_fix.py\n"
    "new file mode 100644\n"
    "--- /dev/null\n"
    "+++ b/tests/test_fix.py\n"
    "@@ -0,0 +1,2 @@\n"
    "+# proving-test-sentinel-488\n"
    "+assert f() == 1\n"
)

# The fake gh: a Python program the tests install as the gh command. It logs
# every invocation to FAKE_GH_LOG and answers from FAKE_GH_DATA, so the tests
# read GitHub only through this script and never the network.
FAKE_GH = r'''import json
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as handle:
    handle.write(json.dumps({"argv": args}) + "\n")
data = json.loads(os.environ["FAKE_GH_DATA"])


def emit(value):
    print(json.dumps(value))
    raise SystemExit(0)


def gh_number(tokens):
    for token in tokens:
        if token.lstrip("#").isdigit():
            return token.lstrip("#")
    return None


if len(args) >= 2 and args[:2] == ["api", "rate_limit"]:
    emit(data.get("rate_limit", {"resources": {"search": {"remaining": 10}}}))
if len(args) >= 2 and args[:2] == ["search", "prs"]:
    emit(data.get("search", []))
if len(args) >= 2 and args[0] == "pr" and args[1] == "view":
    emit(data.get("pr", {}).get(gh_number(args) or "", {}))
if len(args) >= 2 and args[0] == "issue" and args[1] == "view":
    emit(data.get("issue", {}).get(gh_number(args) or "", {}))
if args and args[0] == "api":
    for token in args[1:]:
        if token.startswith("repos/") and token.endswith("/files"):
            number = token.rsplit("/", 1)[0].rsplit("/", 1)[1]
            emit(data.get("files", {}).get(number, []))
emit({})
'''


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "mine488-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        gone = tmplib.remove_tree(path)
        try:
            base.rmdir()
        except OSError:
            pass
        assert gone, "scratch folder left behind: %s" % path


def git(cwd, *args):
    """Run git in `cwd` with a fixed identity; return stripped stdout."""
    command = [
        "git", "-c", "user.name=tester", "-c", "user.email=tester@example.invalid",
        "-c", "commit.gpgsign=false", *args,
    ]
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def git_diff(cwd, base_sha, fix_sha, pathspec):
    """The diff between two commits as git printed it, trailing newline kept.

    A patch text stripped of its final newline is a corrupt patch to
    `git apply`, so this helper never strips.
    """
    command = [
        "git", "-c", "user.name=tester", "-c", "user.email=tester@example.invalid",
        "-c", "commit.gpgsign=false", "diff", base_sha, fix_sha, "--", pathspec,
    ]
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout


def write(path, text):
    """Write `text` with LF line endings, creating parent folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def proving_script(expected):
    """The fixture project's proving test: a script asserting f() == expected."""
    return (
        "import os\n"
        "import sys\n"
        "\n"
        "sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
        "from src.app import f\n"
        "\n"
        f"assert f() == {expected}, f\"proving test: f() == {{f()!r}}, expected {expected}\"\n"
    )


def build_fixture_repo(root, name, expected):
    """A committed repository whose pre-fix commit carries the bug and whose
    fix commit repairs it and adds the proving test.

    src/app.py returns 1 on the initial commit, then 0 on the pre-fix commit,
    and 1 again on the fix commit, which also adds tests/test_fix.py, a
    proving script that asserts f() == `expected`. The pre-fix return is
    written `00`, same value, different length, so the fix changes the file
    size and a stale bytecode cache can never serve the buggy code after the
    fix applies. Returns (repo, base_sha, fix_patch, test_patch), the patches
    as real `git diff` texts with LF line endings, so they apply cleanly on
    every platform.
    """
    repo = root / name
    write(repo / "src" / "__init__.py", "")
    write(repo / "src" / "app.py", "def f():\n    return 1\n")
    write(repo / "tests" / "__init__.py", "")
    write(repo / "README.md", "fixture\n")
    git(repo, "init", "-q")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "initial")
    write(repo / "src" / "app.py", "def f():\n    return 00\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "pre-fix: the bug lives here")
    base_sha = git(repo, "rev-parse", "HEAD")
    write(repo / "src" / "app.py", "def f():\n    return 1\n")
    write(repo / "tests" / "test_fix.py", proving_script(expected))
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "fix: repair the bug and add the proving test")
    fix_sha = git(repo, "rev-parse", "HEAD")
    fix_patch = git_diff(repo, base_sha, fix_sha, "src")
    test_patch = git_diff(repo, base_sha, fix_sha, "tests")
    return repo, base_sha, fix_patch, test_patch


def gh_issue(number, created_at, body):
    """One linked issue as gh reports it."""
    return {"number": number, "title": f"Issue {number}", "body": body, "createdAt": created_at}


def gh_pr(number, created_at, *, repo="owner/name", issue=None, base_ref=None):
    """One pull request as gh reports it: the search row plus the pr-view fields."""
    return {
        "number": number,
        "title": f"PR {number}",
        "repository": {"nameWithOwner": repo},
        "createdAt": created_at,
        "mergedAt": "2099-01-01T00:00:00Z",
        "baseRefOid": base_ref if base_ref is not None else ("b" * 40),
        "closingIssuesReferences": [issue] if issue is not None else [],
    }


def gh_files(source_patch, test_patch):
    """The changed files of one pull request, as `gh api .../files` reports them."""
    return [
        {"filename": "src/app.py", "patch": source_patch},
        {"filename": "tests/test_fix.py", "patch": test_patch},
    ]


def gh_payload(prs):
    """The fake gh data for `prs`, a list of (pr_row, issue_row, files) tuples.

    `issue_row` may be None for a pull request that closes no issue.
    """
    data = {
        "rate_limit": {"resources": {"search": {"remaining": 10}}},
        "search": [],
        "pr": {},
        "issue": {},
        "files": {},
    }
    for pr_row, issue_row, files in prs:
        number = str(pr_row["number"])
        data["search"].append(pr_row)
        data["pr"][number] = {
            "baseRefOid": pr_row["baseRefOid"],
            "closingIssuesReferences": pr_row["closingIssuesReferences"],
        }
        if issue_row is not None:
            data["issue"][str(issue_row["number"])] = issue_row
        data["files"][number] = files
    return data


def run_candidates(scratch, data, monkeypatch):
    """Run mine.candidates against the fake gh; returns (rows, skips, log)."""
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    rows, skips = mine.candidates([sys.executable, str(script)])
    log = []
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                log.append(json.loads(line))
    return rows, skips, log


def make_row(base_sha, fix_patch, test_patch):
    """One candidate row, as candidates() returns them."""
    return {
        "instance_id": "owner__name-17",
        "repo": "owner/name",
        "base_commit": base_sha,
        "patch": fix_patch,
        "test_patch": test_patch,
        "problem_statement": "Problem for issue 17",
        "created_at": "2026-07-15T08:00:00Z",
    }


def skip_reasons(skips):
    """The joined reasons of the skipped pull requests."""
    return [str(skip.get("reason")) for skip in skips]


def assert_no_copy_folders(root):
    """Assert that no copy folder remains under the marked root."""
    leftovers = [entry for entry in os.listdir(root) if (root / entry).is_dir()]
    assert not leftovers, f"copy folders left under the marked root: {leftovers}"


def worktree_bytes(repo):
    """{(relative posix path): bytes} for every file under `repo`, .git excluded."""
    snapshot = {}
    for path in sorted(Path(repo).rglob("*")):
        if path.is_file() and ".git" not in path.parts:
            snapshot[path.relative_to(repo).as_posix()] = path.read_bytes()
    return snapshot


def test_the_mining_cutoff_is_the_measured_models_training_cutoff():
    """Adversarial where: the mining cutoff drifts from the date the plan
    names, so the mined pool silently admits bugs from inside a measured
    model's training window, or stops collecting bugs no model memorized.
    The cutoff is 2026-06-30, the latest training cutoff among the models
    the measurement ships."""
    assert mine.CUTOFF == date(2026, 6, 30)


def test_pr_opened_on_or_before_the_cutoff_is_skipped(scratch, monkeypatch):
    """Adversarial where: the cutoff check keeps a pull request the measured
    models may have memorized, or drops one opened exactly on the cutoff day
    only when the comparison is off by one. Three rows: opened before the
    cutoff, opened exactly on it, and opened one day after; the first two
    must be skipped with a reason naming the pull request, the last kept."""
    issue = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    data = gh_payload([
        (gh_pr(41, "2026-06-29T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
        (gh_pr(42, "2026-06-30T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
        (gh_pr(43, "2026-07-01T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
    ])
    rows, skips, _log = run_candidates(scratch, data, monkeypatch)
    assert len(rows) == 1, f"expected only the post-cutoff pull request, got {rows!r}"
    assert "17" in rows[0]["instance_id"]
    reasons = skip_reasons(skips)
    assert len(skips) == 2, f"expected two skipped pull requests, got {skips!r}"
    assert any("41" in reason for reason in reasons), f"PR 41 skipped without naming itself: {reasons!r}"
    assert any("42" in reason for reason in reasons), f"PR 42 skipped without naming itself: {reasons!r}"


def test_pr_touching_no_test_file_is_skipped(scratch, monkeypatch):
    """Adversarial where: the file filter counts every changed file as a
    test, or never checks the source side, so a pull request whose changes
    cannot prove anything is mined into a row that can never be graded.
    Three rows: only source files, only a test file, and both; the first
    two must be skipped with a reason, the last kept."""
    issue = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    data = gh_payload([
        (
            gh_pr(51, "2026-07-01T00:00:00Z", issue=issue), issue,
            [{"filename": "src/app.py", "patch": SOURCE_DIFF}],
        ),
        (
            gh_pr(52, "2026-07-01T00:00:00Z", issue=issue), issue,
            [{"filename": "tests/test_fix.py", "patch": TEST_DIFF}],
        ),
        (gh_pr(53, "2026-07-01T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
    ])
    rows, skips, _log = run_candidates(scratch, data, monkeypatch)
    assert len(rows) == 1, f"expected only the pull request touching both, got {rows!r}"
    assert "17" in rows[0]["instance_id"]
    reasons = skip_reasons(skips)
    assert len(skips) == 2, f"expected two skipped pull requests, got {skips!r}"
    assert any("51" in reason for reason in reasons), f"PR 51 skipped without naming itself: {reasons!r}"
    assert any("52" in reason for reason in reasons), f"PR 52 skipped without naming itself: {reasons!r}"


def test_pr_closing_no_issue_or_a_pre_cutoff_issue_is_skipped(scratch, monkeypatch):
    """Adversarial where: the issue filter keeps a pull request whose linked
    issue predates the cutoff, or one closing no issue at all, so the mined
    problem statement comes from a trained-on bug or from nothing. Three
    rows: no closing issue, an issue opened exactly on the cutoff, and an
    issue opened after it; the first two must be skipped with a reason, and
    the last kept with created_at carrying the issue's opening date."""
    issue_pre = gh_issue(18, "2026-06-30T00:00:00Z", "Problem for issue 18")
    issue_post = gh_issue(19, "2026-07-01T00:00:00Z", "Problem for issue 19")
    data = gh_payload([
        (
            gh_pr(61, "2026-07-01T00:00:00Z"), None,
            gh_files(SOURCE_DIFF, TEST_DIFF),
        ),
        (
            gh_pr(62, "2026-07-01T00:00:00Z", issue=issue_pre), issue_pre,
            gh_files(SOURCE_DIFF, TEST_DIFF),
        ),
        (
            gh_pr(63, "2026-07-01T00:00:00Z", issue=issue_post), issue_post,
            gh_files(SOURCE_DIFF, TEST_DIFF),
        ),
    ])
    rows, skips, _log = run_candidates(scratch, data, monkeypatch)
    assert len(rows) == 1, f"expected only the post-cutoff issue row, got {rows!r}"
    assert "19" in rows[0]["instance_id"], f"the kept row does not name issue 19: {rows[0]!r}"
    assert rows[0]["created_at"] == "2026-07-01T00:00:00Z", (
        f"created_at must be the issue's opening date, got {rows[0]['created_at']!r}"
    )
    reasons = skip_reasons(skips)
    assert len(skips) == 2, f"expected two skipped pull requests, got {skips!r}"
    assert any("61" in reason for reason in reasons), f"PR 61 skipped without naming itself: {reasons!r}"
    assert any("62" in reason for reason in reasons), f"PR 62 skipped without naming itself: {reasons!r}"


def test_source_and_test_changes_land_in_the_right_fields(scratch, monkeypatch):
    """Adversarial where: the fix patch and its proving test are swapped or
    merged, so grading applies the test as the fix and measures the wrong
    artifact. One kept candidate: patch must be exactly the source-file
    diff, test_patch exactly the test-file diff, problem_statement the
    issue text, base_commit the pull request's base commit, and created_at
    the issue's opening date."""
    issue = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    data = gh_payload([
        (gh_pr(71, "2026-07-01T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
    ])
    rows, skips, _log = run_candidates(scratch, data, monkeypatch)
    assert not skips, f"the fixture candidate was skipped: {skips!r}"
    assert len(rows) == 1, f"expected one kept row, got {rows!r}"
    row = rows[0]
    assert row["repo"] == "owner/name", f"repo not mapped: {row!r}"
    assert "17" in row["instance_id"], f"instance_id does not name the issue: {row!r}"
    assert row["base_commit"] == "b" * 40, f"base_commit not the base commit: {row!r}"
    assert row["problem_statement"] == "Problem for issue 17", f"problem_statement not the issue text: {row!r}"
    assert row["created_at"] == "2026-07-15T08:00:00Z", f"created_at not the issue date: {row!r}"
    assert row["patch"] == SOURCE_DIFF, f"patch is not the source-file diff: {row['patch']!r}"
    assert row["test_patch"] == TEST_DIFF, f"test_patch is not the test-file diff: {row['test_patch']!r}"
    assert "proving-test-sentinel-488" not in row["patch"], "the proving test leaked into patch"
    assert "source-fix-sentinel-488" not in row["test_patch"], "the fix leaked into test_patch"


VERIFY_CASES = [
    ("pass-on-base", 0, "rejected", None),
    ("fail-then-pass", 1, "kept", None),
    ("fail-then-fail", 2, "rejected", None),
    ("install-fails", 1, "skipped", [sys.executable, "-c", "import sys; sys.exit(7)"]),
]


@pytest.mark.parametrize(
    "name, expected, verdict, install",
    VERIFY_CASES,
    ids=[case[0] for case in VERIFY_CASES],
)
def test_verify_grades_each_proving_outcome(scratch, name, expected, verdict, install):
    """Adversarial where: the verification keeps a row whose proving test
    passes on the buggy base commit, or whose test still fails with the fix
    applied, or skips an environment it cannot build without naming the
    reason, so unproven rows enter the pool. One row per outcome: a test
    that passes on the base commit is rejected as not proving the fix; a
    test that fails before and passes after is kept; a test that fails on
    both states is rejected; a failing install command is skipped with a
    reason."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(
        scratch, f"repos-{name}/owner__name", expected)
    repos_dir = scratch / f"repos-{name}"
    root = scratch / f"mine-root-{name}"
    root.mkdir()
    row = make_row(base_sha, fix_patch, test_patch)
    install_command = install if install is not None else INSTALL_COMMAND
    result = mine.verify(
        row, repos_dir, root=root, install_command=install_command, test_command=TEST_COMMAND)
    assert result["verdict"] == verdict, f"verdict {result!r} for case {name}"
    if name == "pass-on-base":
        reason = result.get("reason")
        assert isinstance(reason, str) and "not proving" in reason, (
            f"a pass on the base commit must be rejected as not proving the fix: {result!r}")
    if verdict == "kept":
        assert result.get("reason") is None, f"a kept row carries a reason: {result!r}"
    else:
        reason = result.get("reason")
        assert isinstance(reason, str) and reason.strip(), (
            f"a {verdict} verdict without a reason: {result!r}")
    assert_no_copy_folders(root)


def test_a_killed_verification_leaves_no_copy_for_the_next_start(scratch):
    """Adversarial where: a verification killed mid-run leaves its copy
    under the marked root and the next verification starts beside it, so
    buggy code escapes the throwaway discipline and two verifications share
    a root. The test plants a leftover copy, then runs a verification; the
    planted copy and the run's own copy must both be gone afterwards."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(scratch, "repos/owner__name", 1)
    repos_dir = scratch / "repos"
    root = scratch / "mine-root"
    root.mkdir()
    leftover = root / "leftover-copy"
    write(leftover / "src" / "app.py", "def f():\n    return 0\n")
    git(leftover, "init", "-q")
    git(leftover, "add", ".")
    git(leftover, "commit", "-q", "-m", "a killed run left me")
    row = make_row(base_sha, fix_patch, test_patch)
    result = mine.verify(
        row, repos_dir, root=root, install_command=INSTALL_COMMAND, test_command=TEST_COMMAND)
    assert result["verdict"] == "kept", f"verification failed: {result!r}"
    assert not leftover.exists(), "the killed run's copy survived the next start"
    assert_no_copy_folders(root)


def test_verification_never_modifies_the_source_repository(scratch):
    """Adversarial where: the verification applies the patches to the source
    repository itself, or writes state beside it, so buggy code or the fix
    touches the project's own files and the harness's untouched discipline
    is broken. The source repository's worktree bytes, git metadata
    excluded, must be identical after a kept verification."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(scratch, "repos/owner__name", 1)
    repos_dir = scratch / "repos"
    before = worktree_bytes(repo)
    root = scratch / "mine-root"
    root.mkdir()
    row = make_row(base_sha, fix_patch, test_patch)
    result = mine.verify(
        row, repos_dir, root=root, install_command=INSTALL_COMMAND, test_command=TEST_COMMAND)
    assert result["verdict"] == "kept", f"verification failed: {result!r}"
    after = worktree_bytes(repo)
    assert after == before, (
        f"the source repository changed: "
        f"files differ at {sorted(set(before) ^ set(after))}"
    )


def test_github_is_read_only_through_the_gh_command(scratch, monkeypatch):
    """Adversarial where: the miner writes to GitHub through the gh CLI, or
    reads GitHub through a channel other than gh, so a mining run can
    change the repositories it measures. The fake gh records every
    invocation: the run must use only the pinned read calls and never a
    write verb."""
    issue = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    data = gh_payload([
        (gh_pr(71, "2026-07-01T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
    ])
    rows, skips, log = run_candidates(scratch, data, monkeypatch)
    assert len(rows) == 1 and not skips, f"the fixture run failed: rows={rows!r} skips={skips!r}"
    write_verbs = {
        "create", "comment", "close", "reopen", "merge", "review", "label", "delete",
        "edit", "lock", "pin",
    }
    for entry in log:
        argv = entry["argv"]
        assert argv, f"empty gh invocation: {entry!r}"
        assert argv[0] in {"api", "search", "pr", "issue"}, f"unexpected gh verb: {entry!r}"
        assert not (set(argv) & write_verbs), f"a write verb reached GitHub: {entry!r}"
        if argv[0] == "api":
            assert "-X" not in argv, f"an api method override reached GitHub: {entry!r}"
    assert any(entry["argv"][:2] == ["api", "rate_limit"] for entry in log)
    assert any(
        entry["argv"][:2] == ["search", "prs"]
        and "--merged" in entry["argv"] and "--language" in entry["argv"]
        and "python" in entry["argv"]
        for entry in log
    )
    assert any(entry["argv"][:2] == ["pr", "view"] for entry in log)
    assert any(entry["argv"][:2] == ["issue", "view"] for entry in log)
    assert any(
        entry["argv"][0] == "api" and len(entry["argv"]) > 1
        and entry["argv"][1].startswith("repos/") and entry["argv"][1].endswith("/files")
        for entry in log
    )


def test_exhausted_search_rate_limit_stops_the_run_before_searching(scratch, monkeypatch):
    """Adversarial where: the miner keeps searching after GitHub reports the
    search budget spent, hammering a rate-limited endpoint, or reads the
    limit only after the damage is done. The fake gh reports zero search
    remaining: candidates must raise RateLimited naming the rate limit, and
    no search call may reach the gh command."""
    issue = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    data = gh_payload([
        (gh_pr(71, "2026-07-01T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
    ])
    data["rate_limit"] = {"resources": {"search": {"remaining": 0}}}
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    with pytest.raises(mine.RateLimited) as caught:
        mine.candidates([sys.executable, str(script)])
    message = str(caught.value)
    assert "rate" in message.lower(), f"the exception does not name the rate limit: {message!r}"
    log = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert any(entry["argv"][:2] == ["api", "rate_limit"] for entry in log)
    assert not any(entry["argv"][:2] == ["search", "prs"] for entry in log), (
        "a search call was made after the rate limit was read: "
        f"{[entry['argv'] for entry in log]!r}"
    )


def test_kept_row_reads_back_through_pool_build_as_included(scratch, monkeypatch):
    """Adversarial where: the mined snapshot is written in a shape pool.py
    cannot read, or with a created_at the cutoff check excludes, so a bug
    the miner verified never reaches the measurement. The full chain runs:
    candidates through the fake gh, verify on the fixture repository,
    write_snapshot, then pool.py build on the written snapshot; the row
    must come back with cutoff included and the fix and test patches
    intact."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(scratch, "repos/owner__name", 1)
    repos_dir = scratch / "repos"
    issue = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    data = gh_payload([
        (
            gh_pr(81, "2026-07-01T00:00:00Z", issue=issue, base_ref=base_sha),
            issue,
            gh_files(fix_patch, test_patch),
        ),
    ])
    rows, skips, _log = run_candidates(scratch, data, monkeypatch)
    assert len(rows) == 1, f"expected one candidate, got rows={rows!r} skips={skips!r}"
    assert not skips
    row = rows[0]
    root = scratch / "mine-root"
    root.mkdir()
    verdict = mine.verify(
        row, repos_dir, root=root, install_command=INSTALL_COMMAND, test_command=TEST_COMMAND)
    assert verdict["verdict"] == "kept", f"verification failed: {verdict!r}"
    snapshot_dir = scratch / "snapshot"
    snapshot_dir.mkdir()
    written = mine.write_snapshot([row], snapshot_dir)
    assert written.is_file(), f"write_snapshot did not write a file: {written!r}"
    manifest = scratch / "pool.jsonl"
    done = subprocess.run(
        [sys.executable, str(POOL_PY), "build", "--snapshot", str(snapshot_dir),
         "--model", POOL_MODEL, "--out", str(manifest)],
        capture_output=True, text=True,
    )
    assert done.returncode == 0, f"pool build failed: rc={done.returncode} stderr={done.stderr!r}"
    manifest_rows = [
        json.loads(line)
        for line in manifest.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(manifest_rows) == 1, f"expected one manifest row, got {manifest_rows!r}"
    kept = manifest_rows[0]
    assert kept["cutoff"] == "included", f"the mined row was not included: {kept!r}"
    assert kept["patch"] == fix_patch, "the fix patch did not round-trip through the pool"
    assert kept["test_patch"] == test_patch, "the test patch did not round-trip through the pool"
    assert kept["problem_statement"] == "Problem for issue 17", (
        f"the problem statement did not round-trip: {kept!r}"
    )


# ---------------------------------------------------------------------------
# Post-build tests: defect classes only the implementation reveals. Everything
# above this line is the pre-build contract suite; these functions are the
# post-build station's additions and do not modify it.
# ---------------------------------------------------------------------------


def test_changed_file_without_a_readable_filename_is_never_counted_as_source(scratch, monkeypatch):
    """Adversarial where: a changed file whose filename is missing, None,
    empty or not text is read as `str(None)` and classified as a source
    change, so the proving test leaks into patch and grading applies the
    wrong artifact. One row per unreadable filename shape, each pull request
    carrying a real source and test file beside the unlabeled entry; every
    pull request must be skipped with a reason naming it, and no kept row
    may carry the proving-test sentinel in its patch."""
    shapes = {
        81: "no filename key",
        82: "filename None",
        83: "empty filename",
        84: "numeric filename",
    }
    payloads = []
    for number, label in shapes.items():
        issue = gh_issue(20 + number - 81 + 1, "2026-07-15T08:00:00Z", f"Problem {label}")
        if label == "no filename key":
            bad = {"patch": TEST_DIFF}
        elif label == "filename None":
            bad = {"filename": None, "patch": TEST_DIFF}
        elif label == "empty filename":
            bad = {"filename": "", "patch": TEST_DIFF}
        else:
            bad = {"filename": 123, "patch": TEST_DIFF}
        files = [
            {"filename": "src/app.py", "patch": SOURCE_DIFF},
            {"filename": "tests/test_x.py", "patch": TEST_DIFF},
            bad,
        ]
        payloads.append((gh_pr(number, "2026-07-01T00:00:00Z", issue=issue), issue, files))
    rows, skips, _log = run_candidates(scratch, gh_payload(payloads), monkeypatch)
    assert not rows, (
        f"a pull request with an unlabeled changed file was kept: {rows!r}; "
        "no kept row may carry a diff whose file cannot be classified"
    )
    assert not any(
        "proving-test-sentinel-488" in row["patch"] for row in rows
    ), "the proving test leaked into a kept row's patch"
    reasons = skip_reasons(skips)
    assert len(skips) == 4, f"expected four skipped pull requests, got {skips!r}"
    for number in shapes:
        assert any(str(number) in reason for reason in reasons), (
            f"PR {number} skipped without naming itself: {reasons!r}"
        )


def test_offset_timestamps_are_judged_by_their_utc_instant(scratch, monkeypatch):
    """Adversarial where: a timestamp with an offset is judged by its
    wall-clock date, so an issue opened 2026-07-01T01:00+02:00 (still
    2026-06-30 in UTC) sneaks past the cutoff, or one opened
    2026-06-30T23:00-02:00 (already 2026-07-01 in UTC) is dropped. Four
    rows: a pull request and an issue on each side of the offset line; the
    two pre-cutoff instants must be skipped, the two post-cutoff instants
    kept, and created_at must stay as gh reported it."""
    issue_plain = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    issue_pre = gh_issue(18, "2026-07-01T01:00:00+02:00", "Problem for issue 18")
    issue_post = gh_issue(19, "2026-06-30T23:00:00-02:00", "Problem for issue 19")
    payloads = [
        (
            gh_pr(91, "2026-07-01T01:00:00+02:00", issue=issue_plain), issue_plain,
            gh_files(SOURCE_DIFF, TEST_DIFF),
        ),
        (
            gh_pr(92, "2026-06-30T23:00:00-02:00", issue=issue_plain), issue_plain,
            gh_files(SOURCE_DIFF, TEST_DIFF),
        ),
        (
            gh_pr(93, "2026-07-01T00:00:00Z", issue=issue_pre), issue_pre,
            gh_files(SOURCE_DIFF, TEST_DIFF),
        ),
        (
            gh_pr(94, "2026-07-01T00:00:00Z", issue=issue_post), issue_post,
            gh_files(SOURCE_DIFF, TEST_DIFF),
        ),
    ]
    rows, skips, _log = run_candidates(scratch, gh_payload(payloads), monkeypatch)
    kept_ids = {row["instance_id"] for row in rows}
    assert kept_ids == {"owner__name-17", "owner__name-19"}, (
        f"kept rows: {kept_ids}; the pre-cutoff instants must be skipped"
    )
    post_row = next(row for row in rows if "19" in row["instance_id"])
    assert post_row["created_at"] == "2026-06-30T23:00:00-02:00", (
        f"created_at must stay as gh reported it: {post_row['created_at']!r}"
    )
    reasons = skip_reasons(skips)
    assert len(skips) == 2, f"expected two skipped pull requests, got {skips!r}"
    assert any("91" in reason for reason in reasons), f"PR 91 skipped without naming itself: {reasons!r}"
    assert any("18" in reason for reason in reasons), f"issue 18 skipped without naming itself: {reasons!r}"


def test_verification_refuses_a_root_inside_a_git_work_tree_before_writing(scratch):
    """Adversarial where: verify creates and marks the root without the
    sandbox's work-tree refusal, so a root passed inside a repository writes
    the marker into the project's own files, and a root at the work tree's
    top would hand its folders to the orphan sweep. A root under a fixture
    git repository must be refused before anything is written, leaving the
    repository byte-identical."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(scratch, "repos/owner__name", 1)
    repos_dir = scratch / "repos"
    inside = repo / "sub-root"
    before = worktree_bytes(repo)
    row = make_row(base_sha, fix_patch, test_patch)
    with pytest.raises(mine.sandbox.Refused):
        mine.verify(
            row, repos_dir, root=inside,
            install_command=INSTALL_COMMAND, test_command=TEST_COMMAND,
        )
    assert worktree_bytes(repo) == before, (
        "the repository changed under a verification whose root sits inside it"
    )


def test_verification_never_deletes_the_source_clones_under_its_root(scratch):
    """Adversarial where: the orphan sweep treats the --repos folder as an
    abandoned copy when it sits under the marked root, deleting the local
    clones the verification reads from and then blaming a missing clone. The
    verification must either refuse the layout or keep the row, and the
    clones must stay byte-identical either way."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(scratch, "repos/owner__name", 1)
    root = scratch / "mine-root"
    root.mkdir()
    clones = root / "clones"
    shutil.copytree(scratch / "repos" / "owner__name", clones / "owner__name")
    before = worktree_bytes(clones / "owner__name")
    row = make_row(base_sha, fix_patch, test_patch)
    refused = False
    try:
        result = mine.verify(
            row, clones, root=root,
            install_command=INSTALL_COMMAND, test_command=TEST_COMMAND,
        )
    except mine.sandbox.Refused:
        refused = True
        result = None
    assert (clones / "owner__name").exists(), (
        "the verification deleted the source clone it reads from"
    )
    assert worktree_bytes(clones / "owner__name") == before, (
        "the source clone changed under the verification"
    )
    if not refused:
        assert result["verdict"] == "kept", (
            f"the clone survived but the row was not kept: {result!r}"
        )


def test_a_killed_verification_leaves_no_transient_patch_file_for_the_next_start(scratch):
    """Adversarial where: the transient patch file _apply_patch writes beside
    the copy holds the fix text, and a killed run leaves it on disk because
    the startup sweep removes only copy folders. A planted <copy>.apply.patch
    sibling under the marked root must be gone after the next verification
    starts, so the fix never outlives its run."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(scratch, "repos/owner__name", 1)
    repos_dir = scratch / "repos"
    root = scratch / "mine-root"
    root.mkdir()
    leftover = root / "verify-deadbeef.apply.patch"
    write(leftover, fix_patch)
    row = make_row(base_sha, fix_patch, test_patch)
    result = mine.verify(
        row, repos_dir, root=root,
        install_command=INSTALL_COMMAND, test_command=TEST_COMMAND,
    )
    assert result["verdict"] == "kept", f"verification failed: {result!r}"
    assert not leftover.exists(), (
        "the killed run's transient patch file survived the next start"
    )
    assert_no_copy_folders(root)


def failing_gh_source():
    """The fake gh program for the failing-call tests: the call named by the
    FAKE_GH_FAIL environment variable exits 22 with stderr before answering,
    so a failed call is never read as an empty answer."""
    return (
        "import json\n"
        "import os\n"
        "import sys\n"
        "\n"
        "args = sys.argv[1:]\n"
        "data = json.loads(os.environ['FAKE_GH_DATA'])\n"
        "fail = os.environ['FAKE_GH_FAIL']\n"
        "\n"
        "\n"
        "def emit(value):\n"
        "    print(json.dumps(value))\n"
        "    raise SystemExit(0)\n"
        "\n"
        "\n"
        "if len(args) >= 2 and args[:2] == ['api', 'rate_limit']:\n"
        "    if fail == 'rate_limit':\n"
        "        print('boom: rate limit refused', file=sys.stderr)\n"
        "        raise SystemExit(22)\n"
        "    emit(data.get('rate_limit', {'resources': {'search': {'remaining': 10}}}))\n"
        "if len(args) >= 2 and args[:2] == ['search', 'prs']:\n"
        "    if fail == 'search':\n"
        "        print('boom: search refused', file=sys.stderr)\n"
        "        raise SystemExit(22)\n"
        "    emit(data.get('search', []))\n"
        "emit({})\n"
    )


@pytest.mark.parametrize("fail", ["rate_limit", "search"], ids=["rate-limit", "search"])
def test_a_failing_gh_call_fails_the_run_with_a_named_error(scratch, monkeypatch, fail):
    """Adversarial where: a gh call that exits nonzero is read as an empty
    answer, so a failed search silently yields an empty pool or a failed
    rate-limit read lets the run search anyway. Either failure must raise a
    RuntimeError naming the call and its stderr before any result is
    returned."""
    issue = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    pr = gh_pr(71, "2026-07-01T00:00:00Z", issue=issue)
    data = gh_payload([(pr, issue, gh_files(SOURCE_DIFF, TEST_DIFF))])
    script = scratch / f"fake-gh-fail-{fail}.py"
    script.write_text(failing_gh_source(), encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    monkeypatch.setenv("FAKE_GH_FAIL", fail)
    with pytest.raises(RuntimeError) as caught:
        mine.candidates([sys.executable, str(script)])
    message = str(caught.value)
    assert "boom" in message, f"the failure did not carry the gh stderr: {message!r}"
    assert "rate_limit" in message if fail == "rate_limit" else "search prs" in message, (
        f"the failure does not name the failing call: {message!r}"
    )


def test_exhausted_rate_limit_exits_two_and_writes_no_candidate_file(scratch, monkeypatch, capsys):
    """Adversarial where: the RateLimited stop surfaces as a success or a
    generic failure, so the batch wrapper cannot tell a spent budget from a
    mined pool, or an empty out file overwrites an earlier pool. The CLI
    must exit 2, name the rate limit on stderr, and leave the out file
    unwritten."""
    data = {"rate_limit": {"resources": {"search": {"remaining": 0}}}}
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    out = scratch / "rl-rows.jsonl"
    rc = mine.main(["candidates", "--out", str(out), "--gh", sys.executable, str(script)])
    captured = capsys.readouterr()
    assert rc == 2, f"expected exit 2 for a spent rate limit, got {rc}"
    assert "rate" in captured.err.lower(), f"stderr does not name the rate limit: {captured.err!r}"
    assert not out.exists(), "an empty candidates file was written despite the rate limit"


def test_cli_cutoff_is_honored_at_the_exact_boundary(scratch, monkeypatch):
    """Adversarial where: the --cutoff flag is parsed but never used, so the
    CLI silently mines against the shipped default while the operator
    believes a different window. Two rows against --cutoff 2026-08-01: a
    pull request opened exactly on the day is skipped and one opened the day
    after is kept."""
    issue = gh_issue(17, "2026-08-15T08:00:00Z", "Problem for issue 17")
    data = gh_payload([
        (gh_pr(91, "2026-08-01T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
        (gh_pr(92, "2026-08-02T00:00:00Z", issue=issue), issue, gh_files(SOURCE_DIFF, TEST_DIFF)),
    ])
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    out = scratch / "cutoff-rows.jsonl"
    rc = mine.main([
        "candidates", "--out", str(out), "--cutoff", "2026-08-01",
        "--gh", sys.executable, str(script),
    ])
    assert rc == 0, f"the CLI run failed: rc={rc}"
    rows = [
        json.loads(line)
        for line in out.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(rows) == 1, f"expected only the post-cutoff pull request, got {rows!r}"
    assert "17" in rows[0]["instance_id"]
    skips_path = Path(str(out)).with_suffix(".skips.jsonl")
    skips = [
        json.loads(line)
        for line in skips_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert any("91" in str(skip.get("reason")) for skip in skips), (
        f"the boundary-day pull request was not skipped: {skips!r}"
    )


def test_a_test_command_writing_non_utf8_bytes_does_not_crash_the_verification(scratch):
    """Adversarial where: the proving test writes bytes outside UTF-8 to
    stderr and the capture decodes strictly, so a verifier crash on a
    binary-stderr project skips a valid candidate or kills the batch. The
    verification must complete with a rejected verdict and a text reason
    carrying replacement characters, never a decode error."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(scratch, "repos/owner__name", 1)
    repos_dir = scratch / "repos"
    root = scratch / "mine-root"
    root.mkdir()
    row = make_row(base_sha, fix_patch, test_patch)
    bad_test = [
        sys.executable, "-c",
        "import sys; sys.stderr.buffer.write(bytes([0xff, 0xfe])); sys.exit(3)",
    ]
    result = mine.verify(
        row, repos_dir, root=root,
        install_command=INSTALL_COMMAND, test_command=bad_test,
    )
    assert result["verdict"] == "rejected", f"verdict: {result!r}"
    reason = result["reason"]
    assert isinstance(reason, str) and reason.strip(), f"a rejected verdict without a reason: {result!r}"
    assert "\ufffd" in reason, f"the reason kept the raw bytes: {reason!r}"
    assert_no_copy_folders(root)


def test_a_patch_file_keeps_its_lf_line_endings_on_disk(scratch, monkeypatch):
    """Adversarial where: the patch text is written in text mode, so on
    Windows every LF becomes CRLF and the patch no longer matches the copy's
    LF files. The file git apply reads must hold the patch's own bytes."""
    seen = {}

    def fake_git(cwd, *args, **kwargs):
        seen["bytes"] = Path(args[-1]).read_bytes()

    monkeypatch.setattr(mine.sandbox, "_git", fake_git)
    copy = scratch / "copy"
    copy.mkdir()
    mine._apply_patch(copy, "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n")
    assert seen["bytes"] == b"--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n", seen


@pytest.mark.parametrize("count", [2, 3])
def test_an_issue_closed_by_several_pull_requests_is_dropped_whole(scratch, monkeypatch, count):
    """Adversarial where: the first pull request seen for an issue is kept
    and later ones skipped, so a follow-up fix solving a different problem
    is graded against the issue's text. Every pull request closing the
    shared issue must be skipped, naming the issue, and no row for it
    kept, while a pull request closing a different issue is still kept."""
    shared = gh_issue(17, "2026-07-15T08:00:00Z", "Problem for issue 17")
    other = gh_issue(18, "2026-07-15T08:00:00Z", "Problem for issue 18")
    entries = [
        (gh_pr(80 + n, "2026-07-01T00:00:00Z", issue=shared), shared,
         gh_files(SOURCE_DIFF, TEST_DIFF))
        for n in range(count)
    ]
    entries.append(
        (gh_pr(90, "2026-07-01T00:00:00Z", issue=other), other, gh_files(SOURCE_DIFF, TEST_DIFF)),
    )
    rows, skips, _log = run_candidates(scratch, gh_payload(entries), monkeypatch)
    assert [row["instance_id"] for row in rows] == ["owner__name-18"], (
        f"the shared issue was kept or the other issue lost: {rows!r}"
    )
    assert rows[0]["pull_request"] == 90, f"the row does not name its pull request: {rows!r}"
    reasons = skip_reasons(skips)
    assert len(skips) == count, f"expected one skip per pull request: {skips!r}"
    for n in range(count):
        assert any(str(80 + n) in reason and "#17" in reason for reason in reasons), (
            f"PR {80 + n} skipped without naming itself and the issue: {reasons!r}"
        )


def test_verify_default_root_is_apart_from_the_replay_root():
    """Adversarial where: verify's startup sweep shares the replay's root and
    deletes a replay copy created a moment before its progress line."""
    args = mine._build_parser().parse_args(
        ["verify", "--rows", "r.jsonl", "--repos", "repos", "--commands-from", "c.json", "--out", "o"])
    root = Path(args.root)
    default_root = mine.sandbox.DEFAULT_ROOT
    assert root != default_root
    assert default_root not in root.parents and root not in default_root.parents
