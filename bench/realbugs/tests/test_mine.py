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
        shutil.rmtree(path, ignore_errors=True)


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
