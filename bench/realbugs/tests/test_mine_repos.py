"""Decision tests for the paced repository search of bench/realbugs/mine.py (TASK-488).

The miner's paced search follows one decision, pinned here beside the
checkpointed `test_mine.py` suite: a search across all public Python
repositories hit GitHub's secondary rate limit and its scraping warning on
the first run, so the miner searches a named list of repositories instead:

- `--repos-list FILE` names a JSON object keyed by owner/name, the
  bench/runs/realbugs/live-repos.json shape, and the search runs
  `gh search prs --repo owner/name --merged --created >cutoff` once per
  repository, largest subjects first.
- The pause between queries is `--pause` seconds, default 10; a 403 or
  secondary rate limit reply backs off one pause and retries the query once,
  and a repository that stays rate-limited stops the search, which returns
  what it mined.
- A search that fails for one repository (a rename or a move, for example)
  is written as a skip naming the repository and the gh error, and the next
  repository is still searched; a failure beyond one repository (gh missing,
  gh not logged in, a spent rate limit or a down network) still stops the
  run. The summary line counts stopped and failed repository searches apart.
- `--target N` stops the search once N candidates are kept, and
  `--per-repo-max N` keeps at most N from any one repository so one large
  repository cannot fill the target.
- `verify --commands-from FILE` reads each repository's install and test
  command strings from the same live-repos.json shape; a repository with no
  install command gets the default installs computed from its copy's
  pyproject.toml, and a copy whose `python -m pytest --version` fails is
  skipped rather than rejected.

Every test runs against a fake gh script and fixture git repositories under
a temporary folder, never the network.
"""

import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "plugin" / "cli"))
import tmplib  # noqa: E402

REALBUGS_DIR = Path(__file__).resolve().parents[1]
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import mine  # noqa: E402

# Canned diffs for the candidate row tests. Each carries its own sentinel so
# a swap between patch and test_patch is caught even when both are diff text.
SOURCE_DIFF = (
    "diff --git a/src/app.py b/src/app.py\n"
    "--- a/src/app.py\n"
    "+++ b/src/app.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def f():\n"
    "-    return 0\n"
    "+    return 1  # source-fix-sentinel-repos\n"
)
TEST_DIFF = (
    "diff --git a/tests/test_fix.py b/tests/test_fix.py\n"
    "new file mode 100644\n"
    "--- /dev/null\n"
    "+++ b/tests/test_fix.py\n"
    "@@ -0,0 +1,2 @@\n"
    "+# proving-test-sentinel-repos\n"
    "+assert f() == 1\n"
)

# The fake gh: a Python program the tests install as the gh command. It logs
# every invocation to FAKE_GH_LOG and answers from FAKE_GH_DATA, so the tests
# read GitHub only through this script and never the network. The search
# handler answers per repository from search_by_repo and fails the first
# search_failures[repo] calls with a secondary rate limit reply; the pr,
# issue and files maps are keyed repo/number, so two repositories may carry
# the same pull request number.
FAKE_GH = r'''import json
import os
import sys

args = sys.argv[1:]
log_path = os.environ["FAKE_GH_LOG"]
with open(log_path, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({"argv": args}) + "\n")
data = json.loads(os.environ["FAKE_GH_DATA"])


def emit(value):
    print(json.dumps(value))
    raise SystemExit(0)


def repo_of(argv):
    for index, token in enumerate(argv):
        if token == "--repo" and index + 1 < len(argv):
            return argv[index + 1]
    return None


def number_of(argv):
    for token in argv:
        if token.lstrip("#").isdigit():
            return token.lstrip("#")
    return None


def search_calls_for(repo):
    """Search calls already answered for `repo`, the current call included.

    The log line for the call being answered lands before the check, so a
    repository whose search_failures count is N fails its first N calls.
    """
    calls = 0
    with open(log_path, encoding="utf-8") as handle:
        for line in handle:
            try:
                argv = json.loads(line).get("argv") or []
            except ValueError:
                continue
            if len(argv) >= 2 and argv[:2] == ["search", "prs"] and repo_of(argv) == repo:
                calls += 1
    return calls


if len(args) >= 2 and args[:2] == ["api", "rate_limit"]:
    emit(data.get("rate_limit", {"resources": {"search": {"remaining": 10}}}))
if len(args) >= 2 and args[:2] == ["search", "prs"]:
    repo = repo_of(args)
    failures = data.get("search_failures", {}).get(repo, 0)
    if search_calls_for(repo) <= failures:
        print("HTTP 403: you have exceeded a secondary rate limit", file=sys.stderr)
        raise SystemExit(1)
    error = data.get("search_errors", {}).get(repo)
    if error:
        print(error, file=sys.stderr)
        raise SystemExit(1)
    emit(data.get("search_by_repo", {}).get(repo, []))
if len(args) >= 2 and args[0] == "pr" and args[1] == "view":
    emit(data.get("pr", {}).get(f"{repo_of(args)}/{number_of(args)}", {}))
if len(args) >= 2 and args[0] == "issue" and args[1] == "view":
    if f"{repo_of(args)}/{number_of(args)}" in data.get("issue_failures", []):
        print("GraphQL: Could not resolve to an issue or pull request", file=sys.stderr)
        raise SystemExit(1)
    emit(data.get("issue", {}).get(f"{repo_of(args)}/{number_of(args)}", {}))
if args and args[0] == "api":
    for token in args[1:]:
        if token.startswith("repos/") and token.endswith("/files"):
            parts = token.rstrip("/").split("/")
            emit(data.get("files", {}).get(f"{parts[1]}/{parts[2]}/{parts[-2]}", []))
emit({})
'''


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "mine488-repos-tests"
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


def write(path, text):
    """Write `text` with LF line endings, creating parent folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def write_jsonl(path, rows):
    """Write `rows` as one JSON object per line."""
    write(path, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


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
    proving script that asserts f() == `expected`. Returns (repo, base_sha,
    fix_patch, test_patch), the patches as real `git diff` texts with LF line
    endings, so they apply cleanly on every platform.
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
    write(repo / "src" / "app.py", "def f():\n    return 0\n")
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
    """One linked issue as the fake gh reports it."""
    return {
        "number": number, "title": f"Issue {number}",
        "body": body, "createdAt": created_at,
    }


def search_pr(number, created_at, *, repo, issue=None, files=None):
    """One search row plus its pr-view, issue and files payloads."""
    return {
        "number": number,
        "title": f"PR {number}",
        "repository": {"nameWithOwner": repo},
        "createdAt": created_at,
        "baseRefOid": "b" * 40,
        "closingIssuesReferences": [issue] if issue is not None else [],
        "issue": issue,
        "files": files if files is not None else [],
    }


def kept_pr(number, repo="owner/name", *, issue=None):
    """One pull request that passes every candidate filter."""
    if issue is None:
        issue = gh_issue(
            20 + number, "2026-07-15T08:00:00Z", f"Problem for issue {20 + number}",
        )
    return search_pr(
        number, "2026-07-01T00:00:00Z", repo=repo, issue=issue,
        files=[
            {"filename": "src/app.py", "patch": SOURCE_DIFF},
            {"filename": "tests/test_fix.py", "patch": TEST_DIFF},
        ],
    )


def repos_data(prs_by_repo, *, failures=None, rate_limit=None, errors=None):
    """The fake gh data for the paced search.

    search_by_repo answers each repository's search with its rows; the pr,
    issue and files maps are keyed repo/number, so two repositories may
    carry the same pull request number. search_errors makes a repository's
    search fail with the given stderr text.
    """
    data = {
        "rate_limit": {"resources": {"search": {"remaining": 10}}},
        "search_by_repo": {},
        "search_failures": {},
        "search_errors": {},
        "pr": {},
        "issue": {},
        "files": {},
    }
    for repo, prs in prs_by_repo.items():
        data["search_by_repo"][repo] = prs
        for pr in prs:
            number = str(pr["number"])
            data["pr"][f"{repo}/{number}"] = {
                "baseRefOid": pr["baseRefOid"],
                "closingIssuesReferences": pr["closingIssuesReferences"],
            }
            if pr["issue"] is not None:
                issue = pr["issue"]
                data["issue"][f"{repo}/{issue['number']}"] = issue
            data["files"][f"{repo}/{number}"] = pr["files"]
    if failures is not None:
        data["search_failures"].update(failures)
    if errors is not None:
        data["search_errors"].update(errors)
    if rate_limit is not None:
        data["rate_limit"] = rate_limit
    return data


def run_candidates(scratch, data, monkeypatch, *, repos_list=None, pause=0.0,
                   target=None, per_repo_max=None, sleeps=None, progress=None):
    """Run mine.candidates against the fake gh; returns (rows, skips, log)."""
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    kwargs = {
        "repos_list": repos_list, "pause": pause, "target": target,
        "per_repo_max": per_repo_max,
    }
    if sleeps is not None:
        kwargs["sleep"] = sleeps
    if progress is not None:
        kwargs["progress"] = progress
    rows, skips = mine.candidates([sys.executable, str(script)], **kwargs)
    log = []
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                log.append(json.loads(line))
    return rows, skips, log


def searches(log):
    """The search call argvs, in the order the fake gh answered them."""
    return [
        entry["argv"] for entry in log
        if len(entry["argv"]) >= 2 and entry["argv"][:2] == ["search", "prs"]
    ]


def assert_no_copy_folders(root):
    """Assert that no copy folder remains under the marked root."""
    leftovers = [entry for entry in os.listdir(root) if (root / entry).is_dir()]
    assert not leftovers, f"copy folders left under the marked root: {leftovers}"


def test_the_repos_list_search_runs_one_query_per_repository_largest_first(scratch, monkeypatch):
    """Adversarial where: the paced search still runs one global query, or
    searches the named repositories in file order instead of largest first,
    so the richest sources are mined last and the target stop starves the
    pool. Three repositories with subjects 1, 9 and 5: the search order must
    be 9, 5, 1, one gh search prs --repo call per repository, no global
    --language python query, and each call carries --merged and the
    --created >cutoff filter."""
    repos_list = {
        "owner/small": {"subjects": 1, "install": [], "test": ["pytest -rA"]},
        "owner/big": {"subjects": 9, "install": [], "test": ["pytest -rA"]},
        "owner/mid": {"subjects": 5, "install": [], "test": ["pytest -rA"]},
    }
    rows, skips, log = run_candidates(
        scratch, repos_data({repo: [] for repo in repos_list}), monkeypatch,
        repos_list=repos_list,
    )
    assert not rows and not skips, (
        f"an empty search mined something: rows={rows!r} skips={skips!r}"
    )
    calls = searches(log)
    order = ["owner/big", "owner/mid", "owner/small"]
    assert [call[call.index("--repo") + 1] for call in calls] == order, (
        f"repositories searched out of largest-first order: "
        f"{[call[call.index('--repo') + 1] for call in calls]!r}"
    )
    for call, repo in zip(calls, order):
        assert call == [
            "search", "prs", "--repo", repo, "--merged",
            "--created", ">2026-06-30",
            "--json", "number,title,repository,createdAt", "--limit", "1000",
        ], f"the paced query for {repo} is not the decided search: {call!r}"
    assert not any("--language" in call for call in calls), (
        "a global language-filtered search reached GitHub from the paced mode"
    )
    assert len(log) >= 1 and log[0]["argv"][:2] == ["api", "rate_limit"], (
        "the rate limit pre-check must run before the first search"
    )


def test_the_pause_sleeps_once_between_repository_queries(scratch, monkeypatch):
    """Adversarial where: the pause never sleeps, sleeps before the first
    query, or sleeps after the last, so queries bunch and the secondary rate
    limit returns. Three repositories, pause 0.5: the sleeper must record
    exactly [0.5, 0.5], one pause between each neighbouring pair, and the
    default pause must stay the decided 10 seconds."""
    assert mine.SEARCH_PAUSE == 10.0, "the decided default pause moved"
    repos_list = {
        "owner/a": {"subjects": 3, "install": [], "test": ["pytest"]},
        "owner/b": {"subjects": 2, "install": [], "test": ["pytest"]},
        "owner/c": {"subjects": 1, "install": [], "test": ["pytest"]},
    }
    sleeps = []
    rows, skips, _log = run_candidates(
        scratch, repos_data({repo: [] for repo in repos_list}), monkeypatch,
        repos_list=repos_list, pause=0.5,
        sleeps=lambda seconds: sleeps.append(seconds),
    )
    assert not rows and not skips
    assert sleeps == [0.5, 0.5], f"the pause slept the wrong number of times: {sleeps!r}"


def test_a_rate_limited_search_backs_off_retries_once_then_stops_cleanly(scratch, monkeypatch):
    """Adversarial where: a 403 or secondary rate limit reply is retried
    forever, or treated as a hard failure that throws away the candidates
    already mined. Three repositories: a's first search fails once and its
    retry succeeds with a kept candidate; b's search fails twice and stops
    the run; c is never searched. The run must keep a's row, record b's stop
    naming the rate limit, and return instead of raising; the backoff sleeps
    one pause before each retry."""
    issue_a = gh_issue(21, "2026-07-15T08:00:00Z", "Problem for issue 21")
    repos_list = {
        "owner/a": {"subjects": 3, "install": [], "test": ["pytest"]},
        "owner/b": {"subjects": 2, "install": [], "test": ["pytest"]},
        "owner/c": {"subjects": 1, "install": [], "test": ["pytest"]},
    }
    data = repos_data(
        {
            "owner/a": [kept_pr(1, repo="owner/a", issue=issue_a)],
            "owner/b": [],
            "owner/c": [],
        },
        failures={"owner/a": 1, "owner/b": 2},
    )
    sleeps = []
    rows, skips, log = run_candidates(
        scratch, data, monkeypatch, repos_list=repos_list,
        pause=1.0, sleeps=lambda seconds: sleeps.append(seconds),
    )
    assert [row["instance_id"] for row in rows] == ["owner__a-21"], (
        f"the run threw away the candidates mined before the stop: {rows!r}"
    )
    stops = [skip for skip in skips if skip.get("kind") == "repository"]
    assert len(stops) == 1 and stops[0]["repo"] == "owner/b", f"stops: {stops!r}"
    assert "rate" in str(stops[0]["reason"]).lower(), (
        f"the stop record does not name the rate limit: {stops[0]!r}"
    )
    repos_searched = [call[call.index("--repo") + 1] for call in searches(log)]
    assert repos_searched == ["owner/a", "owner/a", "owner/b", "owner/b"], (
        f"each rate-limited repository gets exactly one retry: {repos_searched!r}"
    )
    assert sleeps == [1.0, 1.0, 1.0], f"the backoff slept the wrong pattern: {sleeps!r}"


def test_a_failed_repository_search_is_skipped_and_the_next_repository_still_runs(
        scratch, monkeypatch):
    """Adversarial where: one repository's search fails because the
    repository was renamed or moved, and the failure ends the whole run so
    the other repositories are never searched. The middle repository fails
    with the rename message; the first and last must still be mined, the
    failed search must be one skip naming the repository and the gh error,
    it must not be retried, and progress must save the skip."""
    issue_a = gh_issue(21, "2026-07-15T08:00:00Z", "Problem for issue 21")
    issue_c = gh_issue(23, "2026-07-15T08:00:00Z", "Problem for issue 23")
    repos_list = {
        "owner/a": {"subjects": 3, "install": [], "test": ["pytest"]},
        "owner/b": {"subjects": 2, "install": [], "test": ["pytest"]},
        "owner/c": {"subjects": 1, "install": [], "test": ["pytest"]},
    }
    error = "GraphQL: The listed users and repositories cannot be searched"
    data = repos_data(
        {
            "owner/a": [kept_pr(1, repo="owner/a", issue=issue_a)],
            "owner/b": [],
            "owner/c": [kept_pr(3, repo="owner/c", issue=issue_c)],
        },
        errors={"owner/b": error},
    )
    saved = []
    rows, skips, log = run_candidates(
        scratch, data, monkeypatch, repos_list=repos_list,
        progress=lambda r, s: saved.append((len(r), len(s))),
    )
    assert [row["instance_id"] for row in rows] == ["owner__a-21", "owner__c-23"], (
        f"the failed search stopped the repositories after it: {rows!r}"
    )
    failures = [skip for skip in skips if skip.get("kind") == "repository-failed"]
    assert len(failures) == 1 and failures[0]["repo"] == "owner/b", (
        f"the failed search was not one skip naming its repository: {skips!r}"
    )
    assert error in str(failures[0]["reason"]), (
        f"the skip does not name the gh error: {failures[0]!r}"
    )
    searched = [call[call.index("--repo") + 1] for call in searches(log)]
    assert searched == ["owner/a", "owner/b", "owner/c"], (
        f"the failed repository must be searched once and the run go on: {searched!r}"
    )
    assert (1, 1) in saved, (
        f"progress did not save the failed search's skip: {saved!r}"
    )


def test_the_candidates_cli_records_and_counts_a_failed_repository_search(
        scratch, monkeypatch, capsys):
    """Adversarial where: the CLI drops the failed search's skip from the
    skips file, or folds it into the pull request count so the summary hides
    that a repository was never read. One failing repository and one good
    one: the CLI must exit 0, write one failed-search skip naming the gh
    error, mine the good repository, and report one failed repository
    search apart from zero stopped ones."""
    issue = gh_issue(61, "2026-07-15T08:00:00Z", "Problem for issue 61")
    repos_file = scratch / "live-repos.json"
    write(repos_file, json.dumps({
        "owner/bad": {"subjects": 2, "install": [], "test": ["pytest"]},
        "owner/good": {"subjects": 1, "install": [], "test": ["pytest"]},
    }, ensure_ascii=False))
    error = "HTTP 404: Not Found (the repository owner/bad was renamed)"
    data = repos_data(
        {"owner/good": [kept_pr(1, repo="owner/good", issue=issue)]},
        errors={"owner/bad": error},
    )
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_LOG", str(scratch / "gh.log"))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    out = scratch / "mined-rows.jsonl"
    skips_path = scratch / "mined-rows.skips.jsonl"
    rc = mine.main([
        "candidates", "--out", str(out), "--repos-list", str(repos_file),
        "--pause", "0", "--gh", sys.executable, str(script),
    ])
    captured = capsys.readouterr()
    assert rc == 0, f"a repository-specific failure failed the CLI: rc={rc} {captured.err!r}"
    rows = [
        json.loads(line)
        for line in out.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert [row["instance_id"] for row in rows] == ["owner__good-61"], (
        f"the good repository was not mined: {rows!r}"
    )
    skips = [
        json.loads(line)
        for line in skips_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(skips) == 1 and skips[0].get("kind") == "repository-failed", (
        f"the skips file: {skips!r}"
    )
    assert skips[0]["repo"] == "owner/bad", f"the skip's repository: {skips[0]!r}"
    assert error in str(skips[0]["reason"]), f"the skip's reason: {skips[0]!r}"
    assert "1 repository searches failed" in captured.out, (
        f"the summary does not count the failed search: {captured.out!r}"
    )
    assert "0 repository searches stopped" in captured.out, (
        f"the summary counts a failed search as a stopped one: {captured.out!r}"
    )
    assert error in captured.err, (
        f"the failed search was not reported to the operator: {captured.err!r}"
    )


def test_a_logged_out_search_failure_stops_the_run(scratch, monkeypatch):
    """Adversarial where: gh not being logged in is recorded as one
    repository's skip, so the run carries on against a gh that can read no
    repository and reports a successful run with every query skipped. The
    first search fails with the gh auth login message: candidates must raise
    RuntimeError naming it and no later repository may be searched."""
    repos_list = {
        "owner/a": {"subjects": 2, "install": [], "test": ["pytest"]},
        "owner/b": {"subjects": 1, "install": [], "test": ["pytest"]},
    }
    data = repos_data(
        {"owner/a": [], "owner/b": []},
        errors={
            "owner/a": "To get started with GitHub CLI, please run: gh auth login",
        },
    )
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    with pytest.raises(RuntimeError) as caught:
        mine.candidates([sys.executable, str(script)], repos_list=repos_list)
    assert "auth login" in str(caught.value), (
        f"the stop does not name the logged-out gh: {caught.value!r}"
    )
    log = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    searched = [
        entry["argv"][entry["argv"].index("--repo") + 1]
        for entry in log
        if len(entry["argv"]) >= 2 and entry["argv"][:2] == ["search", "prs"]
    ]
    assert searched == ["owner/a"], (
        f"the run searched past a logged-out gh: {searched!r}"
    )


def test_a_missing_gh_command_stops_the_run(monkeypatch):
    """Adversarial where: a missing gh binary is recorded as one
    repository's skip and every repository is silently skipped. candidates
    must raise RuntimeError naming the command that cannot be run."""
    repos_list = {"owner/a": {"subjects": 1, "install": [], "test": ["pytest"]}}
    with pytest.raises(RuntimeError) as caught:
        mine.candidates(
            ["definitely-not-a-real-gh-command-for-tests"], repos_list=repos_list,
        )
    assert "cannot be run" in str(caught.value), (
        f"a missing gh was treated as the run's own failure: {caught.value!r}"
    )


def test_the_run_stops_at_the_target_count_of_kept_candidates(scratch, monkeypatch):
    """Adversarial where: the target stop counts searched pull requests
    instead of kept candidates, or is never checked, so the run mines far
    past the number the operator asked for. Two repositories, two kept
    candidates between them, target 1: only the first repository may be
    searched and exactly one row comes back."""
    issue_a = gh_issue(31, "2026-07-15T08:00:00Z", "Problem for issue 31")
    issue_b = gh_issue(32, "2026-07-15T08:00:00Z", "Problem for issue 32")
    repos_list = {
        "owner/a": {"subjects": 2, "install": [], "test": ["pytest"]},
        "owner/b": {"subjects": 1, "install": [], "test": ["pytest"]},
    }
    data = repos_data({
        "owner/a": [kept_pr(1, repo="owner/a", issue=issue_a)],
        "owner/b": [kept_pr(2, repo="owner/b", issue=issue_b)],
    })
    rows, skips, log = run_candidates(
        scratch, data, monkeypatch, repos_list=repos_list, target=1,
    )
    assert len(rows) == 1, f"the run mined past its target: {rows!r}"
    assert rows[0]["repo"] == "owner/a", (
        f"the kept row is not the first repository's: {rows!r}"
    )
    assert not skips, f"the target stop left skip records: {skips!r}"
    repos_searched = [call[call.index("--repo") + 1] for call in searches(log)]
    assert repos_searched == ["owner/a"], (
        f"the search kept going after the target: {repos_searched!r}"
    )


def test_per_repo_max_caps_each_repository_and_leaves_the_others(scratch, monkeypatch):
    """Adversarial where: one large repository fills the whole target, so a
    mining run over a few repositories measures one project only.
    `--per-repo-max 2` over three repositories with five, three and two
    candidates must keep two from each of the first two and both of the
    last, skip the rest with a reason naming the limit, and still search
    every repository."""
    repos_list = {
        "owner/a": {"subjects": 5, "install": [], "test": ["pytest"]},
        "owner/b": {"subjects": 3, "install": [], "test": ["pytest"]},
        "owner/c": {"subjects": 2, "install": [], "test": ["pytest"]},
    }
    data = repos_data({
        "owner/a": [kept_pr(n, repo="owner/a") for n in range(1, 6)],
        "owner/b": [kept_pr(n, repo="owner/b") for n in range(11, 14)],
        "owner/c": [kept_pr(n, repo="owner/c") for n in range(21, 23)],
    })
    rows, skips, log = run_candidates(
        scratch, data, monkeypatch, repos_list=repos_list, per_repo_max=2,
    )
    kept_per_repo = {}
    for row in rows:
        kept_per_repo[row["repo"]] = kept_per_repo.get(row["repo"], 0) + 1
    assert kept_per_repo == {"owner/a": 2, "owner/b": 2, "owner/c": 2}, (
        f"the per-repository cap did not hold: {kept_per_repo!r}"
    )
    assert len(rows) == 6, f"the kept rows: {rows!r}"
    assert any("--per-repo-max" in str(skip.get("reason")) for skip in skips), (
        f"the capped pull requests carry no skip naming the limit: {skips!r}"
    )
    repos_searched = [call[call.index("--repo") + 1] for call in searches(log)]
    assert repos_searched == ["owner/a", "owner/b", "owner/c"], (
        f"a repository was left unsearched after one repository filled its cap: "
        f"{repos_searched!r}"
    )


def test_per_repo_max_zero_or_negative_is_an_error(scratch, capsys):
    """Adversarial where: `--per-repo-max 0` silently keeps nothing, or a
    negative value silently does nothing, so a run looks successful while
    mining no candidate. Both must fail the run naming the option."""
    for value in ("0", "-2"):
        rc = mine.main([
            "candidates", "--out", str(scratch / "rows.jsonl"),
            "--per-repo-max", value,
        ])
        assert rc == 1, f"--per-repo-max {value} did not fail the run: rc={rc}"
        assert "--per-repo-max" in capsys.readouterr().err, (
            f"--per-repo-max {value} failed without naming the option"
        )


def test_a_spent_search_budget_stops_the_paced_search_before_any_query(scratch, monkeypatch):
    """Adversarial where: the paced mode skips the rate limit pre-check and
    searches against a spent budget. The fake gh reports zero search
    remaining: the run must raise RateLimited naming the rate limit, and no
    search call may reach the gh command."""
    repos_list = {"owner/a": {"subjects": 1, "install": [], "test": ["pytest"]}}
    data = repos_data(
        {"owner/a": []},
        rate_limit={"resources": {"search": {"remaining": 0}}},
    )
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    with pytest.raises(mine.RateLimited) as caught:
        mine.candidates([sys.executable, str(script)], repos_list=repos_list)
    assert "rate" in str(caught.value).lower()
    log = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert not any(
        len(entry["argv"]) >= 2 and entry["argv"][:2] == ["search", "prs"]
        for entry in log
    ), f"a search ran against a spent budget: {[entry['argv'] for entry in log]!r}"


def test_a_repos_list_that_is_not_an_object_or_holds_a_bad_key_fails_the_run():
    """Adversarial where: a repos-list holding a JSON list reads as no
    repositories, an empty list mines nothing without a word, or a key
    without a slash is searched as a repository name GitHub cannot resolve,
    so the run silently mines nothing. All three shapes must raise a
    RuntimeError naming the problem."""
    with pytest.raises(RuntimeError) as caught:
        mine._ordered_repositories(["owner/name"])
    assert "JSON object" in str(caught.value)
    with pytest.raises(RuntimeError) as caught:
        mine._ordered_repositories({})
    assert "no repositories" in str(caught.value)
    with pytest.raises(RuntimeError) as caught:
        mine._ordered_repositories({"no-slash": {"subjects": 1}})
    assert "owner/name" in str(caught.value)


def test_the_candidates_cli_reads_the_repos_list_file(scratch, monkeypatch, capsys):
    """Adversarial where: --repos-list parses but never reaches the search,
    so the CLI silently mines nothing while the operator believes the paced
    search ran. One repository with one kept pull request: the CLI must exit
    0, write the row, and log exactly the paced per-repository search."""
    issue = gh_issue(41, "2026-07-15T08:00:00Z", "Problem for issue 41")
    repos_file = scratch / "live-repos.json"
    write(repos_file, json.dumps({
        "owner/a": {"subjects": 1, "install": [], "test": ["pytest -rA"]},
    }, ensure_ascii=False))
    data = repos_data({"owner/a": [kept_pr(1, repo="owner/a", issue=issue)]})
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    log_path = scratch / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log_path))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    out = scratch / "mined-rows.jsonl"
    rc = mine.main([
        "candidates", "--out", str(out), "--repos-list", str(repos_file),
        "--pause", "0", "--gh", sys.executable, str(script),
    ])
    captured = capsys.readouterr()
    assert rc == 0, f"the CLI run failed: rc={rc} stderr={captured.err!r}"
    rows = [
        json.loads(line)
        for line in out.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(rows) == 1 and rows[0]["repo"] == "owner/a", (
        f"the written rows: {rows!r}"
    )
    log = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    calls = [
        entry["argv"] for entry in log
        if len(entry["argv"]) >= 2 and entry["argv"][:2] == ["search", "prs"]
    ]
    assert len(calls) == 1, f"the paced search did not run once: {calls!r}"
    assert calls[0][:6] == [
        "search", "prs", "--repo", "owner/a", "--merged", "--created",
    ]


def test_verify_reads_the_repository_test_command_from_commands_from(scratch):
    """Adversarial where: --commands-from parses but the repository's test
    command never runs, so a row whose proving test would not pass is kept,
    or the command is read from a different file than the repos list. One
    fixture row whose proving test fails on the base commit and passes with
    the fix: the CLI must exit 0, write exactly the kept row, and run the
    install and test strings the commands-from file names."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(
        scratch, "repos/owner__name", 1,
    )
    repos_dir = scratch / "repos"
    row = {
        "instance_id": "owner__name-17",
        "repo": "owner/name",
        "base_commit": base_sha,
        "patch": fix_patch,
        "test_patch": test_patch,
        "problem_statement": "Problem for issue 17",
        "created_at": "2026-07-15T08:00:00Z",
    }
    rows_file = scratch / "rows.jsonl"
    write_jsonl(rows_file, [row])
    commands_file = scratch / "live-repos.json"
    write(commands_file, json.dumps({
        "owner/name": {
            "subjects": 1,
            "install": [f'"{sys.executable}" -m compileall -q src'],
            "test": [f'"{sys.executable}" tests/test_fix.py'],
        },
    }, ensure_ascii=False))
    out_dir = scratch / "mining"
    root = scratch / "mine-root"
    root.mkdir()
    rc = mine.main([
        "verify", "--rows", str(rows_file), "--repos", str(repos_dir),
        "--commands-from", str(commands_file), "--out", str(out_dir),
        "--root", str(root),
    ])
    assert rc == 0, f"the verify run failed: rc={rc}"
    snapshot = [
        json.loads(line)
        for line in (out_dir / "mined.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(snapshot) == 1, f"the kept snapshot: {snapshot!r}"
    assert snapshot[0]["instance_id"] == "owner__name-17", (
        f"the kept row: {snapshot[0]!r}"
    )
    assert not (out_dir / "verify-log.jsonl").read_text(encoding="utf-8").strip(), (
        "a kept row still logged a verdict"
    )
    assert_no_copy_folders(root)


def test_verify_skips_a_repository_with_no_test_command_in_the_commands_file(scratch):
    """Adversarial where: a repository with no test command in the
    commands-from file is verified with a guessed command, so a row the file
    never proved enters the pool. The row's repository must be skipped with
    a reason naming the file, and no kept row may be written."""
    rows_file = scratch / "rows.jsonl"
    write_jsonl(rows_file, [{
        "instance_id": "owner__name-17",
        "repo": "owner/name",
        "base_commit": "b" * 40,
        "patch": SOURCE_DIFF,
        "test_patch": TEST_DIFF,
        "problem_statement": "Problem for issue 17",
        "created_at": "2026-07-15T08:00:00Z",
    }])
    commands_file = scratch / "live-repos.json"
    write(commands_file, json.dumps({
        "owner/name": {"subjects": 1, "install": [], "test": []},
    }, ensure_ascii=False))
    out_dir = scratch / "mining"
    rc = mine.main([
        "verify", "--rows", str(rows_file), "--repos", str(scratch / "repos"),
        "--commands-from", str(commands_file), "--out", str(out_dir),
        "--root", str(scratch / "mine-root"),
    ])
    assert rc == 0, f"the verify run failed: rc={rc}"
    assert not (out_dir / "mined.jsonl").read_text(encoding="utf-8").strip(), (
        "a row without a test command was kept"
    )
    verdicts = [
        json.loads(line)
        for line in (out_dir / "verify-log.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(verdicts) == 1, f"the verdict log: {verdicts!r}"
    assert verdicts[0]["verdict"] == "skipped", f"the verdict: {verdicts[0]!r}"
    assert "owner/name" in str(verdicts[0]["reason"]), (
        f"the skip does not name the repository: {verdicts[0]!r}"
    )
    assert str(commands_file) in str(verdicts[0]["reason"]), (
        f"the skip does not name the commands file: {verdicts[0]!r}"
    )


def test_a_repository_without_an_install_command_defers_to_the_copy_pyproject():
    """Adversarial where: a repository with no install command in the
    live-repos list is installed with a fixed command that knows nothing
    about its pyproject, so its test dependency group never reaches the copy
    and the proving test fails for a missing pytest. A repository with no
    install command must return None for its install list, so the copy
    decides; a missing install key must do the same, and an explicit install
    list must pass through unchanged."""
    install, test = mine._repository_commands(
        {"install": [], "test": ["pytest -rA"]},
    )
    assert install is None, (
        f"a missing install command must defer to the copy: {install!r}"
    )
    assert test == [["pytest", "-rA"]], f"the test command split: {test!r}"
    install, test = mine._repository_commands(
        {"test": ["pytest -q", 'pytest -m "not slow"']},
    )
    assert install is None, (
        f"a missing install key must default the same way: {install!r}"
    )
    assert test == [["pytest", "-q"], ["pytest", "-m", "not slow"]], (
        f"the split: {test!r}"
    )
    install, test = mine._repository_commands({
        "install": ["pip install -e .", "pip install -r requirements-dev.txt"],
        "test": ["pytest"],
    })
    assert install == [
        ["pip", "install", "-e", "."],
        ["pip", "install", "-r", "requirements-dev.txt"],
    ], f"the explicit install commands changed: {install!r}"
    assert mine._repository_commands({"test": []}) is None, "an empty test list must skip"
    assert mine._repository_commands(None) is None, "a missing repository must skip"
    assert mine._repository_commands("not a record") is None, "a non-record must skip"
    with pytest.raises(RuntimeError) as caught:
        mine._repository_commands({"install": [[sys.executable]], "test": ["pytest"]})
    assert "not a command string" in str(caught.value), (
        f"an argv list where a command string belongs must fail: {caught.value!r}"
    )
    with pytest.raises(RuntimeError) as caught:
        mine._repository_commands({"install": [], "test": "pytest -rA"})
    assert "not a list" in str(caught.value), (
        f"a bare string where the command list belongs must fail: {caught.value!r}"
    )


def test_the_default_install_is_computed_from_the_copy_pyproject(scratch):
    """Adversarial where: the default install is one fixed command, so a
    project that declares its test tools in PEP 735 [dependency-groups] or
    in pdm's [tool.pdm.dev-dependencies] never gets pytest and its proving
    test fails for a missing module, a harness failure recorded as a real
    rejection. Each pyproject shape must produce its own command list, and
    an editable or local path pdm entry must stay out of pip's arguments."""
    cases = {
        "test-extra": (
            "[project]\n"
            'name = "demo"\n'
            "[project.optional-dependencies]\n"
            'test = ["pytest>=7"]\n',
            [["pip", "install", "--upgrade", "pip"],
             ["pip", "install", "-e", ".[test]"]],
        ),
        "dependency-groups": (
            "[dependency-groups]\n"
            'lint = ["ruff"]\n'
            'test = ["pytest>=7", {include-group = "lint"}]\n',
            [["pip", "install", "--upgrade", "pip"],
             ["pip", "install", "-e", "."],
             ["pip", "install", "--group", "test"]],
        ),
        "pdm-dev-dependencies": (
            "[tool.pdm.dev-dependencies]\n"
            'test = ["pytest>=7", "-e .", "./localpkg", "mypy"]\n',
            [["pip", "install", "--upgrade", "pip"],
             ["pip", "install", "-e", "."],
             ["pip", "install", "pytest>=7", "mypy"]],
        ),
        "none": (
            "[project]\n"
            'name = "demo"\n',
            [["pip", "install", "--upgrade", "pip"],
             ["pip", "install", "-e", "."]],
        ),
    }
    for name, (pyproject, expected) in cases.items():
        copy = scratch / name
        write(copy / "pyproject.toml", pyproject)
        commands = mine._default_install_commands(copy)
        assert commands == expected, f"the {name} installs: {commands!r}"
    missing = scratch / "no-pyproject"
    missing.mkdir()
    assert mine._default_install_commands(missing) == [
        ["pip", "install", "--upgrade", "pip"],
        ["pip", "install", "-e", "."],
    ], "a copy without a pyproject must still get a plain editable install"


def test_a_copy_without_pytest_is_skipped_with_the_runner_reason(scratch, monkeypatch):
    """Adversarial where: the install commands succeed but never install
    pytest, so the proving test's `No module named pytest` is read as the
    bug not fixing itself and a valid row is rejected. After the install
    commands and before the first test command, `python -m pytest --version`
    fails in the copy's venv: the verdict must be skipped, with a reason
    naming the missing test runner, never rejected."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(
        scratch, "repos/owner__name", 1,
    )
    row = {
        "instance_id": "owner__name-19", "repo": "owner/name",
        "base_commit": base_sha, "patch": fix_patch, "test_patch": test_patch,
    }
    def make_venv(copy):
        venv = Path(copy) / ".venv"
        venv.mkdir()
        return venv

    monkeypatch.setattr(mine, "_make_venv", make_venv)

    def run(command, copy, venv):
        return subprocess.CompletedProcess(
            command, 1, "", "No module named pytest",
        )

    monkeypatch.setattr(mine, "_run", run)
    root = scratch / "mine-root"
    root.mkdir()
    result = mine._verify_procedure(
        row, scratch / "repos", root=root,
        install_commands=[], test_commands=[["pytest", "{tests}"]],
    )
    assert result["verdict"] == "skipped", f"the verdict: {result!r}"
    assert "test runner is not installed" in result["reason"], result
    assert "pytest" in result["reason"], result
    assert_no_copy_folders(root)


def test_an_unreadable_linked_issue_skips_that_pull_request_and_the_search_goes_on(scratch, monkeypatch):
    """Adversarial where: a pull request links an issue number the repository
    cannot resolve (a deleted issue, or another repository's), and the failed
    lookup ends the whole run. Pull request 1 links such an issue and pull
    request 2 is a good candidate: the run keeps 2, records 1 as a skip naming
    its issue, and returns normally."""
    bad_issue = gh_issue(41, "2026-07-15T08:00:00Z", "Problem for issue 41")
    good_issue = gh_issue(42, "2026-07-15T08:00:00Z", "Problem for issue 42")
    repos_list = {"owner/a": {"subjects": 1, "install": [], "test": ["pytest"]}}
    data = repos_data({
        "owner/a": [
            kept_pr(1, repo="owner/a", issue=bad_issue),
            kept_pr(2, repo="owner/a", issue=good_issue),
        ],
    })
    data["issue_failures"] = ["owner/a/41"]
    rows, skips, log = run_candidates(scratch, data, monkeypatch, repos_list=repos_list)
    assert len(rows) == 1 and "issue 42" in rows[0]["problem_statement"], (
        f"the good pull request was not kept: {rows!r}"
    )
    assert len(skips) == 1 and "#41" in json.dumps(skips[0]), (
        f"the unreadable issue was not recorded as one skip naming it: {skips!r}"
    )


def test_a_network_fault_is_retried_and_a_lasting_one_skips_only_its_pull_request(scratch, monkeypatch):
    """Adversarial where: one TLS timeout on a pull request's lookup ends the
    whole run and loses every candidate mined so far. A gh call failing with a
    network fault is retried; when the fault outlasts the retries, only that
    pull request is skipped, the next one is still kept, and the progress
    callback has saved the rows after the repository."""
    issue_a = gh_issue(51, "2026-07-15T08:00:00Z", "Problem for issue 51")
    issue_b = gh_issue(52, "2026-07-15T08:00:00Z", "Problem for issue 52")
    repos_list = {"owner/a": {"subjects": 1, "install": [], "test": ["pytest"]}}
    data = repos_data({
        "owner/a": [
            kept_pr(1, repo="owner/a", issue=issue_a),
            kept_pr(2, repo="owner/a", issue=issue_b),
        ],
    })
    real_run = mine.subprocess.run
    calls = {"pr1": 0}

    def flaky_run(argv, *args, **kwargs):
        if "pr" in argv and "view" in argv and "1" in argv:
            calls["pr1"] += 1
            return subprocess.CompletedProcess(
                argv, 1, "", 'Post "https://api.github.com/graphql": net/http: TLS handshake timeout',
            )
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(mine.subprocess, "run", flaky_run)
    monkeypatch.setattr(mine, "NETWORK_BACKOFF_SECONDS", 0)
    saved = []
    script = scratch / "fake-gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_LOG", str(scratch / "gh.log"))
    monkeypatch.setenv("FAKE_GH_DATA", json.dumps(data))
    rows, skips = mine.candidates(
        [sys.executable, str(script)], repos_list=repos_list, pause=0.0,
        progress=lambda r, s: saved.append((len(r), len(s))),
    )
    assert calls["pr1"] == mine.NETWORK_RETRIES + 1, (
        f"the network fault was not retried: {calls['pr1']} calls"
    )
    assert len(rows) == 1 and "issue 52" in rows[0]["problem_statement"], (
        f"the run did not go on past the failed pull request: {rows!r}"
    )
    assert any("TLS handshake" in json.dumps(skip) for skip in skips), (
        f"the failed pull request is not a skip naming the fault: {skips!r}"
    )
    assert saved and saved[-1] == (1, len(skips)), (
        f"progress did not save the rows after the repository: {saved!r}"
    )


def test_install_and_test_commands_run_inside_the_copys_own_virtual_environment(scratch):
    """Adversarial where: verify runs `pip install` with whatever Python is on
    PATH, installing the bug's project into the machine's own Python. The
    install command records which interpreter ran it; that interpreter must
    sit in a virtual environment inside the copy, never be sys.executable."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(
        scratch, "repos/owner__name", 1,
    )
    record = scratch / "which-python.txt"
    row = {
        "instance_id": "owner__name-18", "repo": "owner/name",
        "base_commit": base_sha, "patch": fix_patch, "test_patch": test_patch,
        "problem_statement": "Problem for issue 18",
        "created_at": "2026-07-15T08:00:00Z",
    }
    rows_file = scratch / "rows.jsonl"
    write_jsonl(rows_file, [row])
    commands_file = scratch / "live-repos.json"
    install = "python -c \"import sys,pathlib; pathlib.Path(r'%s').write_text(sys.executable)\"" % record
    write(commands_file, json.dumps({
        "owner/name": {"subjects": 1, "install": [install], "test": ["python tests/test_fix.py"]},
    }))
    root = scratch / "mine-root"
    root.mkdir()
    rc = mine.main([
        "verify", "--rows", str(rows_file), "--repos", str(scratch / "repos"),
        "--commands-from", str(commands_file), "--out", str(scratch / "mining"),
        "--root", str(root),
    ])
    assert rc == 0, f"the verify run failed: rc={rc}"
    used = Path(record.read_text(encoding="utf-8").strip())
    assert used.resolve() != Path(sys.executable).resolve(), (
        f"the install ran in the machine's own Python: {used}"
    )
    assert ".venv" in used.parts, f"the install ran outside the copy's environment: {used}"
    kept = (scratch / "mining" / "mined.jsonl").read_text(encoding="utf-8").strip()
    assert "owner__name-18" in kept, "the row was not kept when its test ran in the environment"


def test_a_tests_token_runs_only_the_test_files_the_test_patch_touches():
    """Adversarial where: `{tests}` is passed through literally, or expands to
    every file the patch names including deleted ones, so a run executes the
    whole suite or a missing file. Only the added or changed test files of the
    patch replace the token, in patch order, once each."""
    patch = (
        "diff --git a/tests/test_a.py b/tests/test_a.py\n"
        "--- a/tests/test_a.py\n+++ b/tests/test_a.py\n@@ -1 +1 @@\n-x\n+y\n"
        "diff --git a/tests/test_new.py b/tests/test_new.py\n"
        "--- /dev/null\n+++ b/tests/test_new.py\n@@ -0,0 +1 @@\n+z\n"
        "diff --git a/tests/test_gone.py b/tests/test_gone.py\n"
        "--- a/tests/test_gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-w\n"
    )
    files = mine._patch_test_files(patch)
    assert files == ["tests/test_a.py", "tests/test_new.py"], files
    assert mine._expand_tests(["pytest", "-rA", "{tests}"], files) == [
        "pytest", "-rA", "tests/test_a.py", "tests/test_new.py",
    ]
    assert mine._expand_tests(["pytest", "-rA"], files) == ["pytest", "-rA"]


def test_hunk_only_diffs_as_github_sends_them_gain_file_headers_git_apply_accepts(scratch):
    """Adversarial where: the pull request files list's `patch` field, which
    GitHub sends as bare hunks with no `diff --git`, `---` or `+++` lines, is
    stored as is, so `git apply` rejects every mined bug. A modified, an added
    and a removed file each come back as a diff that applies to a real repository."""
    repo = scratch / "applyrepo"
    repo.mkdir()
    git(repo, "init", "-q")
    write(repo / "src" / "app.py", "a = 1\nb = 2\n")
    write(repo / "old.py", "gone\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", "base")
    diffs = [
        mine._file_diff({"status": "modified"}, "src/app.py", "@@ -1,2 +1,2 @@\n a = 1\n-b = 2\n+b = 3"),
        mine._file_diff({"status": "added"}, "tests/test_new.py", "@@ -0,0 +1 @@\n+x = 1"),
        mine._file_diff({"status": "removed"}, "old.py", "@@ -1 +0,0 @@\n-gone"),
    ]
    patch = scratch / "all.patch"
    patch.write_text("".join(diffs), encoding="utf-8", newline="\n")
    done = subprocess.run(["git", "apply", "--check", str(patch)], cwd=str(repo),
                          capture_output=True, text=True)
    assert done.returncode == 0, f"git apply rejected the mined diff: {done.stderr}"
    assert mine._file_diff({"status": "modified"}, "x.py", "diff --git a/x.py b/x.py\n@@") == (
        "diff --git a/x.py b/x.py\n@@\n"
    ), "a diff that already carries its header was rewritten"


def test_verify_keeps_each_outcome_when_a_later_row_stops_the_run(scratch, monkeypatch):
    """Adversarial where: outcomes are held in memory until the run ends,
    so a run stopped partway loses every row it had already decided. The
    first row is kept and the second rejected; the third row's verification
    raises. Both earlier outcomes must already be on disk when it does."""
    rows = [
        {"instance_id": f"owner__name-{n}", "repo": "owner/name"}
        for n in (1, 2, 3)
    ]
    rows_file = scratch / "rows.jsonl"
    write_jsonl(rows_file, rows)
    commands_file = scratch / "live-repos.json"
    write(commands_file, json.dumps({
        "owner/name": {"subjects": 3, "install": [], "test": ["pytest"]},
    }, ensure_ascii=False))

    def procedure(row, repos_dir, **kwargs):
        if row["instance_id"].endswith("-3"):
            raise RuntimeError("stopped partway")
        if row["instance_id"].endswith("-1"):
            return {"verdict": "kept"}
        return {"verdict": "rejected", "reason": "proving test passes on base"}

    monkeypatch.setattr(mine, "_verify_procedure", procedure)
    out_dir = scratch / "mining"
    rc = mine.main([
        "verify", "--rows", str(rows_file), "--repos", str(scratch / "repos"),
        "--commands-from", str(commands_file), "--out", str(out_dir),
        "--root", str(scratch / "mine-root"),
    ])
    assert rc == 1, f"the stopped run did not report failure: rc={rc}"
    kept = (out_dir / "mined.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["instance_id"] for line in kept] == ["owner__name-1"], (
        f"the kept row was not saved before the stop: {kept!r}"
    )
    logged = (out_dir / "verify-log.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["instance_id"] for line in logged] == ["owner__name-2"], (
        f"the rejected verdict was not saved before the stop: {logged!r}"
    )


def test_verify_carries_on_from_outcomes_already_on_disk(scratch, monkeypatch):
    """Adversarial where: a restarted run verifies every row again, or drops
    the earlier outcomes from the snapshot it rewrites at the end. Rows 1
    and 2 already have outcomes on disk; only row 3 may be verified, and the
    final files must hold all three outcomes exactly once."""
    rows = [
        {"instance_id": f"owner__name-{n}", "repo": "owner/name"}
        for n in (1, 2, 3)
    ]
    rows_file = scratch / "rows.jsonl"
    write_jsonl(rows_file, rows)
    commands_file = scratch / "live-repos.json"
    write(commands_file, json.dumps({
        "owner/name": {"subjects": 3, "install": [], "test": ["pytest"]},
    }, ensure_ascii=False))
    out_dir = scratch / "mining"
    out_dir.mkdir()
    write_jsonl(out_dir / "mined.jsonl", [rows[0]])
    write_jsonl(out_dir / "verify-log.jsonl", [{
        "instance_id": "owner__name-2", "repo": "owner/name",
        "verdict": "rejected", "reason": "earlier run",
    }])
    verified = []

    def procedure(row, repos_dir, **kwargs):
        verified.append(row["instance_id"])
        return {"verdict": "kept"}

    monkeypatch.setattr(mine, "_verify_procedure", procedure)
    rc = mine.main([
        "verify", "--rows", str(rows_file), "--repos", str(scratch / "repos"),
        "--commands-from", str(commands_file), "--out", str(out_dir),
        "--root", str(scratch / "mine-root"),
    ])
    assert rc == 0, f"the resumed run failed: rc={rc}"
    assert verified == ["owner__name-3"], f"rows verified again: {verified!r}"
    kept = [
        json.loads(line)["instance_id"]
        for line in (out_dir / "mined.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert kept == ["owner__name-1", "owner__name-3"], f"the kept rows: {kept!r}"
    logged = [
        json.loads(line)
        for line in (out_dir / "verify-log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["instance_id"] for entry in logged] == ["owner__name-2"], (
        f"the verdict log: {logged!r}"
    )
    assert logged[0]["reason"] == "earlier run", f"the earlier verdict changed: {logged!r}"


def test_test_tokens_split_test_modules_from_data_files_run_by_name():
    """Adversarial where: a functional test's data files (its source, its
    .rc options and .txt expected output) are handed to pytest as paths, so
    pytest exits "not found" after the fix and a real bug is rejected; or a
    command whose token expands to nothing runs with no files, so the whole
    suite runs. `{tests}` takes only test_*.py and *_test.py files,
    `{stems}` one -k expression of the other files' stems, each once, and a
    command whose token has nothing returns None."""
    files = [
        "tests/test_self.py",
        "tests/functional/n/name/name_typing.py",
        "tests/functional/n/name/name_typing.rc",
        "tests/functional/n/name/name_typing.txt",
        "tests/functional/d/deprecated/deprecated_py314.txt",
        "tests/checkers/base_test.py",
    ]
    assert mine._expand_tests(["pytest", "{tests}"], files) == [
        "pytest", "tests/test_self.py", "tests/checkers/base_test.py",
    ]
    assert mine._expand_tests(
        ["pytest", "tests/test_functional.py", "-k", "{stems}"], files,
    ) == [
        "pytest", "tests/test_functional.py", "-k",
        "name_typing or deprecated_py314",
    ]
    data_only = files[1:5]
    assert mine._expand_tests(["pytest", "{tests}"], data_only) is None
    assert mine._expand_tests(["pytest", "-k", "{stems}"], ["tests/test_a.py"]) is None
    assert mine._expand_tests(["pytest", "-rA"], []) == ["pytest", "-rA"]


def test_a_row_whose_test_commands_all_expand_to_nothing_is_skipped(scratch, monkeypatch):
    """Adversarial where: with every test command dropped for want of files
    the row runs no test at all, so "no failure before the fix" is never
    observed and the row is graded on nothing. It must be skipped, naming
    the touched files."""
    row = {
        "instance_id": "owner__name-9", "repo": "owner/name",
        "base_commit": "b" * 40, "patch": SOURCE_DIFF,
        "test_patch": (
            "diff --git a/docs/notes.txt b/docs/notes.txt\n"
            "--- a/docs/notes.txt\n+++ b/docs/notes.txt\n@@ -1 +1 @@\n-x\n+y\n"
        ),
    }
    ran = []
    monkeypatch.setattr(mine, "_run", lambda command, copy, venv: ran.append(command))
    result = mine._verify_procedure(
        row, scratch / "repos", root=scratch / "root",
        install_commands=[], test_commands=[["pytest", "{tests}"]],
    )
    assert result["verdict"] == "skipped", f"the verdict: {result!r}"
    assert "docs/notes.txt" in result["reason"], f"the reason: {result!r}"
    assert not ran, f"a command ran with no test to run: {ran!r}"
    assert not (scratch / "root").exists(), "a copy was prepared for a row with no test to run"


def test_a_repository_s_own_test_file_globs_decide_what_tests_passes(scratch, monkeypatch):
    """Adversarial where: pytest's default file globs are applied to a
    repository whose python_files setting is *test_*.py, so its
    unittest_*.py modules are sent to {stems} as a -k name that selects
    nothing and the bug is rejected. The repository's test_files globs from
    the commands file must reach the expansion, through the verify CLI."""
    rows_file = scratch / "rows.jsonl"
    write_jsonl(rows_file, [{"instance_id": "owner__name-5", "repo": "owner/name"}])
    commands_file = scratch / "live-repos.json"
    write(commands_file, json.dumps({
        "owner/name": {
            "subjects": 1, "install": [], "test": ["pytest {tests}"],
            "test_files": ["*test_*.py"],
        },
    }, ensure_ascii=False))
    seen = {}

    def procedure(row, repos_dir, **kwargs):
        seen["patterns"] = kwargs.get("test_patterns")
        return {"verdict": "kept"}

    monkeypatch.setattr(mine, "_verify_procedure", procedure)
    rc = mine.main([
        "verify", "--rows", str(rows_file), "--repos", str(scratch / "repos"),
        "--commands-from", str(commands_file), "--out", str(scratch / "mining"),
        "--root", str(scratch / "mine-root"),
    ])
    assert rc == 0, f"the verify run failed: rc={rc}"
    assert tuple(seen["patterns"]) == ("*test_*.py",), seen
    files = ["tests/lint/unittest_expand_modules.py", "tests/functional/a/abc.txt"]
    assert mine._expand_tests(["pytest", "{tests}"], files, ("*test_*.py",)) == [
        "pytest", "tests/lint/unittest_expand_modules.py",
    ]
    assert mine._expand_tests(["pytest", "-k", "{stems}"], files, ("*test_*.py",)) == [
        "pytest", "-k", "abc",
    ]
    assert mine._expand_tests(["pytest", "{tests}"], files) is None, (
        "pytest's default globs must not match unittest_*.py"
    )


@pytest.mark.parametrize("code", [3, 4, 5])
@pytest.mark.parametrize("stage", ["before", "after"])
def test_a_pytest_run_that_tests_nothing_is_skipped_not_graded(scratch, monkeypatch, stage, code):
    """Adversarial where: pytest's exit codes 3, 4 and 5 (internal error,
    usage error such as a conftest import failure, no tests collected) count
    as a failing proving test, so a run that tested nothing marks the bug as
    shown before the fix or as unfixed after it. Either way the row must be
    skipped with a reason naming the command."""
    repo, base_sha, fix_patch, test_patch = build_fixture_repo(
        scratch, "repos/owner__name", 1,
    )
    row = {
        "instance_id": "owner__name-21", "repo": "owner/name",
        "base_commit": base_sha, "patch": fix_patch, "test_patch": test_patch,
    }
    calls = []

    def run(command, copy, venv):
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, "pytest 8.0.0", "")
        calls.append(command)
        if stage == "before" or len(calls) > 1:
            return subprocess.CompletedProcess(command, code, "no tests ran", "")
        return subprocess.CompletedProcess(command, 1, "1 failed", "")

    monkeypatch.setattr(mine, "_run", run)
    root = scratch / "mine-root"
    root.mkdir()
    result = mine._verify_procedure(
        row, scratch / "repos", root=root,
        install_commands=[], test_commands=[["pytest", "{tests}"]],
    )
    assert result["verdict"] == "skipped", f"the verdict: {result!r}"
    assert mine.PYTEST_NOT_RUN[code] in result["reason"], result
    assert "pytest" in result["reason"], result
    assert ("after the fix" in result["reason"]) == (stage == "after"), result
