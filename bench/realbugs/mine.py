"""Fresh bugs mined from GitHub for the real-bug pool.

The snapshot pools built from SWE-bench-Live stop before the measured
models' training cutoff, so they hold no bug the measured models could not
have memorized. `mine.py` closes that gap: it reads GitHub through the `gh`
CLI, collects merged pull requests that were opened after the mining cutoff,
close a linked issue opened after the cutoff, and change both source and test
files, verifies each candidate's proving test in a throwaway copy (the test
fails on the base commit and passes with the fix applied), and writes the
survivors in the pool's snapshot format. Nothing is ever written to GitHub.

The search runs one repository at a time, `gh search prs --repo owner/name
--merged --created >cutoff`, largest repositories first, with a pause
between queries and one backoff and retry on a 403 or secondary rate limit
reply; a repository that stays rate-limited stops the search and the run
keeps what it mined. Any other failed search belongs to that one repository:
it is written as a skip naming the repository and the gh error, and the next
repository is searched. A failure beyond one repository (gh missing, gh not
logged in, a spent rate limit or a down network) still stops the run. Without
a repository list the miner falls back to one global search across public
Python repositories.

    python bench/realbugs/mine.py candidates \\
        --repos-list bench/runs/realbugs/live-repos.json \\
        --out bench/runs/realbugs/mined-rows.jsonl
    python bench/realbugs/mine.py verify \\
        --rows bench/runs/realbugs/mined-rows.jsonl \\
        --repos bench/external/clones \\
        --commands-from bench/runs/realbugs/live-repos.json \\
        --out bench/runs/realbugs/mining/

The verification copy lives under a marked root and is deleted before the
run moves on; at startup every copy a killed run left under the root is
deleted first, so buggy code never outlives its run and never touches a
project's own files.
"""

import argparse
import fnmatch
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from datetime import date
from pathlib import Path, PurePosixPath

import pool
import sandbox

# The same date reading pool.py uses for its cutoff verdicts, so a row the
# miner keeps post-cutoff is judged post-cutoff by the pool build too.
_parse_created = pool._parse_created

# The mining cutoff: the measured models' training cutoff. A pull request or
# issue opened on or before this date may sit inside a measured model's
# training window and is skipped.
CUTOFF = date(2026, 6, 30)

# The gh CLI command a run uses when none is named. The tests replace it with
# a fake gh script, so every GitHub read in this file goes through it.
DEFAULT_GH_COMMAND = ["gh"]

# The most pull requests one search query returns. The search budget is
# checked before the query runs, and the limit keeps one query inside the
# gh CLI's own ceiling.
SEARCH_LIMIT = 1000

# How a gh call that fails on a network fault is retried: the number of
# retries, and the base pause in seconds, which grows with each retry.
NETWORK_RETRIES = 3
NETWORK_BACKOFF_SECONDS = 15
NETWORK_MARKERS = (
    "timeout", "timed out", "connection reset", "connection refused",
    "no such host", "eof", "temporary failure", "tls handshake",
    "502 bad gateway", "503 service", "504 gateway",
)

# Seconds slept between one repository's search and the next, and the
# backoff before the single retry of a rate-limited search.
SEARCH_PAUSE = 10.0

# The stderr markers of a failed repository search that is not that one
# repository's problem: gh cannot authenticate, the search budget is spent,
# or the network itself is down. Such a failure stops the run; any other
# failure belongs to the one repository and is recorded as a skip.
GLOBAL_SEARCH_FAILURE_MARKERS = (
    "authentication", "authenticate", "auth login", "gh auth",
    "not logged in", "logged into", "bad credentials", "http 401",
    "unauthorized", "gh_token", "403", "rate limit",
) + NETWORK_MARKERS

# The dependency group names a project keeps its test tools under, in the
# order the default installs try them. PEP 735 [dependency-groups] and pdm's
# [tool.pdm.dev-dependencies] both key their groups by name.
DEV_GROUP_NAMES = ("test", "tests", "testing", "dev")

# The first default install step: an old pip cannot read --group.
PIP_UPGRADE_COMMAND = ["pip", "install", "--upgrade", "pip"]

# The last default install step, run when the project's own installs still
# leave pytest out of the copy.
PYTEST_INSTALL_COMMAND = ["pip", "install", "pytest"]

# The probe run after the install commands: a copy without a test runner is
# skipped instead of rejected for a failure the runner never saw.
PYTEST_VERSION_COMMAND = ["python", "-m", "pytest", "--version"]


class RateLimited(Exception):
    """GitHub's search budget is spent; the run stopped before searching."""


class SearchRateLimited(Exception):
    """One repository's search got a 403 or secondary rate limit reply."""


def _is_network_reply(stderr):
    """True when a failed gh call's stderr names a network fault (a timeout,
    a reset or refused connection, a failed name lookup), which a retry can
    clear."""
    text = str(stderr or "").lower()
    return any(marker in text for marker in NETWORK_MARKERS)


def _gh_run(gh_command, *tokens, sleep=time.sleep):
    """One read-only gh call; the CompletedProcess.

    A call that fails on a network fault is retried after a growing pause, up
    to NETWORK_RETRIES times; any other result returns at once. RuntimeError
    when the command itself cannot be run. The returncode and stderr stay on
    the result for the callers that must read them.
    """
    for attempt in range(NETWORK_RETRIES + 1):
        try:
            done = subprocess.run(
                [*gh_command, *tokens],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
        except OSError as error:
            raise RuntimeError(f"the gh command cannot be run: {error}") from error
        if done.returncode == 0 or not _is_network_reply(done.stderr):
            return done
        if attempt < NETWORK_RETRIES:
            sleep(NETWORK_BACKOFF_SECONDS * (attempt + 1))
    return done


def _gh_json(gh_command, *tokens, default):
    """One read-only gh call's output as JSON; RuntimeError on any failure."""
    done = _gh_run(gh_command, *tokens)
    if done.returncode != 0:
        raise RuntimeError(
            f"gh {' '.join(str(token) for token in tokens)} failed: "
            f"{done.stderr.strip()}"
        )
    text = done.stdout.strip()
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError as error:
        raise RuntimeError(
            f"gh {' '.join(str(token) for token in tokens)} returned "
            f"unreadable JSON: {error}"
        ) from error


def _is_rate_limit_reply(stderr):
    """True when a failed gh call's stderr is a 403 or secondary limit reply."""
    text = str(stderr or "").lower()
    return "403" in text or "secondary rate limit" in text


def _search_repository(gh_command, repo, cutoff):
    """The merged post-cutoff pull requests of one repository.

    Runs `gh search prs --repo REPO --merged --created >CUTOFF`, the paced
    query the miner runs once per repository. A 403 or secondary rate limit
    reply raises SearchRateLimited; any other failure raises RuntimeError
    naming the call; an empty reply reads as no pull requests.
    """
    tokens = (
        "search", "prs", "--repo", repo, "--merged",
        "--created", f">{cutoff.isoformat()}",
        "--json", "number,title,repository,createdAt",
        "--limit", str(SEARCH_LIMIT),
    )
    done = _gh_run(gh_command, *tokens)
    if done.returncode != 0:
        if _is_rate_limit_reply(done.stderr):
            raise SearchRateLimited(
                f"the search of repository {repo} got a 403 or secondary "
                f"rate limit reply: {done.stderr.strip()}"
            )
        raise RuntimeError(
            f"gh search prs --repo {repo} failed: {done.stderr.strip()}"
        )
    text = done.stdout.strip()
    if not text:
        return []
    try:
        payload = json.loads(text)
    except ValueError as error:
        raise RuntimeError(
            f"gh search prs --repo {repo} returned unreadable JSON: {error}"
        ) from error
    if not isinstance(payload, list):
        raise RuntimeError(
            f"gh search prs --repo {repo} returned no pull request list"
        )
    return payload


def _search_exhausted(gh_command):
    """True when gh reports no search budget left, read before anything else."""
    payload = _gh_json(gh_command, "api", "rate_limit", default={})
    if not isinstance(payload, dict):
        return False
    try:
        remaining = payload["resources"]["search"]["remaining"]
    except (KeyError, TypeError):
        return False
    return isinstance(remaining, int) and remaining <= 0


def _file_diff(changed, filename, patch_text):
    """One changed file as a unified diff `git apply` accepts.

    GitHub's pull request files list gives each file's hunks without the
    `diff --git`, `---` and `+++` lines that name the file, so they are
    written here from the file's name, its previous name on a rename, and
    its status: an added file diffs from /dev/null, a removed one to it.
    Diff text that already opens with its `diff --git` line is kept as is.
    """
    if patch_text.startswith("diff --git "):
        return patch_text if patch_text.endswith("\n") else patch_text + "\n"
    status = changed.get("status")
    old_name = changed.get("previous_filename") or filename
    lines = [f"diff --git a/{old_name} b/{filename}"]
    if status == "added":
        lines += ["new file mode 100644", "--- /dev/null", f"+++ b/{filename}"]
    elif status == "removed":
        lines += ["deleted file mode 100644", f"--- a/{old_name}", "+++ /dev/null"]
    else:
        lines += [f"--- a/{old_name}", f"+++ b/{filename}"]
    body = patch_text if patch_text.endswith("\n") else patch_text + "\n"
    return "\n".join(lines) + "\n" + body


def _is_test_file(filename):
    """True when a changed file lives under a tests folder.

    gh reports changed paths with forward slashes; PurePosixPath splits on
    "/" on every platform, so a different path separator can never hide a
    tests folder. Every other changed file is a source file.
    """
    return "tests" in PurePosixPath(str(filename)).parts


def _skip(pr_number, repo, reason):
    """One skip record; the reason always names the pull request first."""
    return {
        "pr": pr_number, "repo": repo,
        "reason": f"pull request #{pr_number}: {reason}",
    }


def _ordered_repositories(repos_list):
    """Repository names ordered largest first: most subjects, then name.

    The live-repos list carries each repository's subject count from
    SWE-bench-Live's rows; the miner searches the repositories that gave the
    most subjects first, so the target count fills from the richest sources.
    A key that is not an owner/name fails the run instead of searching a
    repository GitHub cannot resolve.
    """
    if not isinstance(repos_list, dict):
        raise RuntimeError("the repository list does not hold a JSON object")
    if not repos_list:
        raise RuntimeError("the repository list holds no repositories")
    entries = []
    for repo, record in repos_list.items():
        if not isinstance(repo, str) or "/" not in repo:
            raise RuntimeError(
                f"the repository list holds a key {repo!r} that is not an "
                f"owner/name"
            )
        subjects = record.get("subjects") if isinstance(record, dict) else None
        size = subjects if isinstance(subjects, int) else 0
        entries.append((size, repo))
    entries.sort(key=lambda pair: (-pair[0], pair[1]))
    return [repo for _size, repo in entries]


def _pause_between_queries(sleep, pause):
    """Sleep `pause` seconds when a positive pause is configured."""
    if pause is not None and pause > 0:
        sleep(pause)


def _repository_stop(repo, error):
    """One stop record for a repository whose search stayed rate-limited."""
    return {
        "kind": "repository",
        "repo": repo,
        "reason": f"repository {repo}: the search stayed rate-limited after "
                  f"one backoff and retry ({error}), so the miner stopped "
                  f"and kept the candidates already mined",
    }


def _repository_failure(repo, error):
    """One skip record for a repository whose search failed."""
    return {
        "kind": "repository-failed",
        "repo": repo,
        "reason": f"repository {repo}: its search failed ({error}), so the "
                  f"miner skipped it and searched the next repository",
    }


def _is_global_search_failure(error):
    """True when a failed search names a failure beyond one repository.

    A missing gh, a logged-out gh, a spent search budget or a down network
    stops the run; every other failure is recorded against its repository.
    """
    text = str(error or "").lower()
    return any(marker in text for marker in GLOBAL_SEARCH_FAILURE_MARKERS)


def _skip_failed_search(repo, error, skips):
    """Record a failed search of one repository as a skip; None.

    A failure that is not that repository's own raises instead, so the run
    stops rather than reporting success over repositories it never read.
    """
    if _is_global_search_failure(error):
        raise error
    skips.append(_repository_failure(repo, error))
    return None


def _mine_pull_requests(gh_command, search, cutoff, seen_issues, rows, skips, target,
                        per_repo_max=None):
    """Mine the pull requests of one search into rows and skips.

    Runs the per-pull-request filters: a pull request opened on or before
    the cutoff, one closing no issue or a pre-cutoff issue, one changing no
    test file or no source file, one carrying a changed file whose diff has
    no readable filename, and an issue an earlier pull request already mined
    are each skipped with a reason naming the pull request; every survivor
    becomes one row. With `per_repo_max`, a pull request from a repository
    that already holds that many rows is skipped too, so one large
    repository cannot fill the target. Returns True when `target` names a
    count and the kept rows reached it, so the caller stops before its next
    query.
    """
    for pr in search:
        if target is not None and len(rows) >= target:
            return True
        if not isinstance(pr, dict):
            continue
        number = pr.get("number")
        repository = pr.get("repository")
        repo = repository.get("nameWithOwner") if isinstance(repository, dict) else None
        if not repo:
            skips.append(_skip(number, repo, "carries no readable repository"))
            continue
        if per_repo_max is not None and sum(
            1 for row in rows if row.get("repo") == repo
        ) >= per_repo_max:
            skips.append(_skip(
                number, repo,
                f"repository {repo} already kept {per_repo_max} candidates, "
                f"its --per-repo-max limit",
            ))
            continue
        opened = _parse_created(pr.get("createdAt"))
        if opened is None:
            skips.append(_skip(
                number, repo,
                f"carries an unreadable createdAt {pr.get('createdAt')!r}, "
                f"so its post-cutoff status cannot be checked",
            ))
            continue
        if opened <= cutoff:
            skips.append(_skip(
                number, repo,
                f"opened {opened.isoformat()}, on or before the mining "
                f"cutoff {cutoff.isoformat()}",
            ))
            continue
        try:
            detail = _gh_json(
                gh_command, "pr", "view", "--repo", repo, str(number),
                "--json", "baseRefOid,closingIssuesReferences", default={},
            )
        except RuntimeError as error:
            if _is_rate_limit_reply(str(error)):
                raise
            skips.append(_skip(number, repo, f"cannot be read: {error}"))
            continue
        if not isinstance(detail, dict):
            detail = {}
        base_commit = detail.get("baseRefOid")
        if not base_commit:
            skips.append(_skip(number, repo, "carries no base commit to check out"))
            continue
        closing = detail.get("closingIssuesReferences") or []
        if not isinstance(closing, list) or not closing:
            skips.append(_skip(
                number, repo, "closes no issue, so it has no problem statement to mine",
            ))
            continue
        reference = closing[0] if isinstance(closing[0], dict) else {}
        issue_number = reference.get("number")
        if not issue_number:
            skips.append(_skip(
                number, repo, "closes an issue reference without a number",
            ))
            continue
        try:
            issue = _gh_json(
                gh_command, "issue", "view", "--repo", repo, str(issue_number),
                "--json", "number,title,body,createdAt", default={},
            )
        except RuntimeError as error:
            if _is_rate_limit_reply(str(error)):
                raise
            skips.append(_skip(
                number, repo,
                f"its linked issue #{issue_number} cannot be read: {error}",
            ))
            continue
        if not isinstance(issue, dict):
            issue = {}
        issue_opened = _parse_created(issue.get("createdAt"))
        if issue_opened is None:
            skips.append(_skip(
                number, repo,
                f"its linked issue #{issue_number} carries an unreadable "
                f"createdAt {issue.get('createdAt')!r}",
            ))
            continue
        if issue_opened <= cutoff:
            skips.append(_skip(
                number, repo,
                f"its linked issue #{issue_number} opened "
                f"{issue_opened.isoformat()}, on or before the mining "
                f"cutoff {cutoff.isoformat()}",
            ))
            continue
        try:
            files = _gh_json(
                gh_command, "api", f"repos/{repo}/pulls/{number}/files", default=[],
            )
        except RuntimeError as error:
            if _is_rate_limit_reply(str(error)):
                raise
            skips.append(_skip(number, repo, f"its changed files cannot be read: {error}"))
            continue
        if not isinstance(files, list):
            files = []
        source_patches = []
        test_patches = []
        unreadable_filename = False
        for changed in files:
            if not isinstance(changed, dict):
                continue
            # A changed file without diff text (a binary file) contributes
            # no patch, so it cannot count toward either side of the filter.
            patch_text = changed.get("patch")
            if not isinstance(patch_text, str) or not patch_text:
                continue
            filename = changed.get("filename")
            # A diff whose file has no readable filename cannot be put on
            # the source or the test side; a proving test misfiled as source
            # would reach grading as the fix. The pull request is skipped.
            if not isinstance(filename, str) or not filename:
                unreadable_filename = True
                break
            file_diff = _file_diff(changed, filename, patch_text)
            if _is_test_file(filename):
                test_patches.append(file_diff)
            else:
                source_patches.append(file_diff)
        if unreadable_filename:
            skips.append(_skip(
                number, repo,
                f"carries a changed file whose diff has no readable "
                f"filename ({filename!r}), so it cannot be classified as a "
                f"source or test change",
            ))
            continue
        if not source_patches:
            skips.append(_skip(number, repo, "changes no source file"))
            continue
        if not test_patches:
            skips.append(_skip(
                number, repo, "changes no test file, so no test can prove its fix",
            ))
            continue
        instance_id = f"{repo.replace('/', '__')}-{issue_number}"
        if instance_id in seen_issues:
            # Several merged pull requests closing one issue leave the
            # issue's text describing more than any single fix: a follow-up
            # fix can close the issue while solving a different problem
            # than the one the issue reports. The issue is dropped whole.
            for kept in [row for row in rows if row["instance_id"] == instance_id]:
                rows.remove(kept)
                skips.append(_skip(
                    kept.get("pull_request"), repo,
                    f"its linked issue #{issue_number} is also closed by pull "
                    f"request #{number}, so no single fix answers the issue",
                ))
            skips.append(_skip(
                number, repo,
                f"its linked issue #{issue_number} is also closed by another "
                f"mined pull request, so no single fix answers the issue",
            ))
            continue
        seen_issues.add(instance_id)
        rows.append({
            "instance_id": instance_id,
            "pull_request": number,
            "repo": repo,
            "base_commit": base_commit,
            "patch": "".join(source_patches),
            "test_patch": "".join(test_patches),
            "problem_statement": issue.get("body") or "",
            "created_at": issue.get("createdAt"),
        })
    return False


def candidates(gh_command, *, cutoff=CUTOFF, repos_list=None,
               pause=SEARCH_PAUSE, target=None, per_repo_max=None,
               sleep=None, progress=None):
    """Mine merged post-cutoff pull requests that close a post-cutoff issue.

    Reads GitHub only through `gh_command`, a list of argv tokens naming the
    gh CLI: `gh api rate_limit` is checked before anything else (a spent
    search budget raises RateLimited before any search call). With
    `repos_list`, a mapping of owner/name to repository records in the
    live-repos.json shape, the miner runs `gh search prs --repo owner/name
    --merged --created >cutoff` once per repository, largest repositories
    first, sleeping `pause` seconds between queries; `sleep` replaces
    time.sleep, so a test can pass its own sleeper. A 403 or secondary rate
    limit reply backs off one pause and retries the query once; a repository
    that stays rate-limited stops the search, its `kind: repository` skip
    record names it, and the run keeps what it mined. Any other failed search
    is that one repository's problem: it is recorded as a `kind:
    repository-failed` skip naming the repository and the gh error, and the
    search moves on to the next repository. A failure beyond one repository
    (gh missing, gh not logged in, a spent rate limit or a down network)
    still stops the run with RuntimeError. `progress`, when
    given, is called with the rows and skips so far after each repository,
    so a run cut short keeps what it mined. A pull request whose detail,
    issue or files cannot be read is a skip naming the failure. The search stops as
    soon as `target` kept candidates exist. With `per_repo_max`, at most that
    many candidates are kept from any one repository, so one large repository
    cannot fill `target`; the rest of its pull requests are skipped with a
    reason naming the limit, and the other repositories are still searched.
    Without `repos_list` one global
    search across public Python repositories runs instead. Each pull request
    then takes `gh pr view` for the base commit and the closing issue
    references, `gh issue view` for the issue text and opening date, and the
    pull request files API for the changed files. Nothing is ever written to
    GitHub.

    Returns `(rows, skips)`. Each row is one merged pull request that passed
    every filter: `instance_id` (owner__name-issue, naming the linked issue
    gh reported), `pull_request` (the fixing pull request's number), `repo`
    (the owner/name), `base_commit`, `patch` (only the
    source-file changes), `test_patch` (only the test-file changes),
    `problem_statement` (the linked issue's text) and `created_at` (the
    issue's opening date as gh reported it). Each skip is a dict whose
    non-empty reason names what was skipped and why: a pull request opened
    on or before the cutoff, closing no issue, closing an issue opened on or
    before the cutoff, changing no test file or no source file, carrying a
    changed file whose diff has no readable filename, or an issue an earlier
    pull request already mined; a repository stop record carries
    `kind: repository`, and a repository whose search failed carries
    `kind: repository-failed`.
    """
    if sleep is None:
        sleep = time.sleep
    if per_repo_max is not None and per_repo_max < 1:
        raise ValueError("--per-repo-max must be at least 1 when given")
    rows = []
    skips = []
    if _search_exhausted(gh_command):
        raise RateLimited(
            "GitHub search rate limit exhausted: gh api rate_limit reports "
            "no search budget left, so no search ran; wait for the limit to "
            "reset and run the miner again"
        )
    seen_issues = set()
    if repos_list is None:
        search = _gh_json(
            gh_command, "search", "prs", "is:public", "--merged",
            "--language", "python", "--sort", "created", "--order", "desc",
            "--json", "number,title,repository,createdAt",
            "--limit", str(SEARCH_LIMIT),
            default=[],
        )
        if not isinstance(search, list):
            raise RuntimeError("gh search prs returned no pull request list")
        _mine_pull_requests(
            gh_command, search, cutoff, seen_issues, rows, skips, target,
            per_repo_max,
        )
        return rows, skips
    for index, repo in enumerate(_ordered_repositories(repos_list)):
        if target is not None and len(rows) >= target:
            break
        if index:
            _pause_between_queries(sleep, pause)
        try:
            search = _search_repository(gh_command, repo, cutoff)
        except SearchRateLimited as error:
            _pause_between_queries(sleep, pause)
            try:
                search = _search_repository(gh_command, repo, cutoff)
            except SearchRateLimited:
                skips.append(_repository_stop(repo, error))
                break
            except RuntimeError as failure:
                search = _skip_failed_search(repo, failure, skips)
        except RuntimeError as failure:
            search = _skip_failed_search(repo, failure, skips)
        if search is None:
            if progress is not None:
                progress(rows, skips)
            continue
        reached = _mine_pull_requests(
            gh_command, search, cutoff, seen_issues, rows, skips, target,
            per_repo_max,
        )
        if progress is not None:
            progress(rows, skips)
        if reached:
            break
    return rows, skips


def _tail(text, limit=400):
    """The end of command output, trimmed for a verdict reason."""
    text = (text or "").strip()
    return text if len(text) <= limit else text[-limit:]


def _verdict(verdict, reason):
    """One verification outcome: kept, rejected, or skipped with its reason."""
    return {"verdict": verdict, "reason": reason}


def _run(command, cwd, venv=None):
    """Run `command` with `cwd` as the working directory; the CompletedProcess.

    With `venv`, the copy's own virtual environment, a leading `python`,
    `pip` or `pytest` runs from that environment and the environment's
    scripts folder leads PATH, so nothing installs into the Python that runs
    this file.
    """
    env = None
    if venv is not None:
        command = _in_venv(command, venv)
        env = dict(os.environ)
        env["VIRTUAL_ENV"] = str(venv)
        env["PATH"] = str(_venv_scripts(venv)) + os.pathsep + env.get("PATH", "")
        env.pop("PYTHONHOME", None)
    try:
        return subprocess.run(
            command, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", env=env,
        )
    except OSError as error:
        raise RuntimeError(f"{command!r} cannot be run: {error}") from error


def _venv_scripts(venv):
    """The folder holding a virtual environment's executables."""
    return Path(venv) / ("Scripts" if os.name == "nt" else "bin")


def _venv_python(venv):
    """A virtual environment's own interpreter."""
    return _venv_scripts(venv) / ("python.exe" if os.name == "nt" else "python")


def _in_venv(command, venv):
    """`command` with a leading python, pip or pytest pointed at `venv`."""
    if not command:
        return command
    head = Path(str(command[0])).name.lower()
    if head.endswith(".exe"):
        head = head[:-4]
    python = str(_venv_python(venv))
    if head in ("python", "python3"):
        return [python, *command[1:]]
    if head in ("pip", "pip3"):
        return [python, "-m", "pip", *command[1:]]
    if head == "pytest":
        return [python, "-m", "pytest", *command[1:]]
    return list(command)


def _make_venv(copy):
    """A fresh virtual environment inside the copy, removed with it."""
    venv = Path(copy) / ".venv"
    done = subprocess.run(
        [sys.executable, "-m", "venv", str(venv)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if done.returncode != 0 or not _venv_python(venv).is_file():
        raise RuntimeError(
            f"the virtual environment cannot be made: {_tail(done.stderr)}"
        )
    return venv


def _patch_test_files(test_patch):
    """The test files a test patch adds or changes, as repository paths.

    Read from the patch's `+++ b/<path>` lines; a deleted file is left out,
    since there is nothing to run.
    """
    paths = []
    for line in str(test_patch or "").splitlines():
        if line.startswith("+++ b/"):
            path = line[len("+++ b/"):].strip()
            if path and path not in paths:
                paths.append(path)
    return paths


DEFAULT_TEST_PATTERNS = ("test_*.py", "*_test.py")


def _is_test_module(path, patterns=DEFAULT_TEST_PATTERNS):
    """True when the file's name matches one of `patterns`, the file-name
    globs pytest collects; pytest's own default is test_*.py and *_test.py,
    and a repository's python_files setting replaces it."""
    name = PurePosixPath(path).name
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def _expand_tests(command, test_files, patterns=DEFAULT_TEST_PATTERNS):
    """`command` with its test tokens replaced, or None when a token it
    carries expands to nothing, so the command has no test to run.

    `{tests}` becomes the touched files whose names match `patterns`, the
    files pytest collects, one argument each. `{stems}` becomes one `-k` expression, the file stems of
    every other touched file joined with " or ": the data files a repository
    runs through one parametrised test module, such as a functional test's
    source and expected-output files, select their cases by name.
    """
    modules = [path for path in test_files if _is_test_module(path, patterns)]
    stems = []
    for path in test_files:
        if _is_test_module(path, patterns):
            continue
        stem = PurePosixPath(path).name.split(".")[0]
        if stem and stem not in stems:
            stems.append(stem)
    expanded = []
    for token in command:
        if token == "{tests}":
            if not modules:
                return None
            expanded.extend(modules)
        elif token == "{stems}":
            if not stems:
                return None
            expanded.append(" or ".join(stems))
        else:
            expanded.append(token)
    return expanded


def _clear_bytecode(copy):
    """Remove compiled caches from the copy so the next test run reads the
    patched sources. Python and pytest reuse a cached module when the
    source's size and modification second match the cache, which a same-size
    fix applied within the same second does. The copy's own virtual
    environment is left alone: its caches belong to installed packages."""
    venv = (Path(copy) / ".venv").resolve()
    for name in ("__pycache__", ".pytest_cache"):
        for cache in Path(copy).rglob(name):
            if venv in cache.resolve().parents:
                continue
            if cache.is_dir() and not cache.is_symlink():
                shutil.rmtree(cache, ignore_errors=True)


def _apply_patch(copy, patch_text):
    """Apply one patch to the copy's worktree with git apply.

    The patch text sits in a transient file inside the copy's own folder,
    so a killed run leaves it where the startup sweep removes it with the
    copy, and the file is gone before the call returns. The text is written
    byte for byte, its line endings unchanged, to match the copy's files.
    """
    patch_path = copy / (copy.name + ".apply.patch")
    try:
        patch_path.write_text(str(patch_text), encoding="utf-8", newline="")
    except OSError as error:
        raise RuntimeError(f"the patch file cannot be written: {error}") from error
    try:
        sandbox._git(copy, "apply", "--whitespace=nowarn", str(patch_path))
    finally:
        try:
            patch_path.unlink()
        except OSError:
            pass


def _sweep_patch_files(root):
    """Delete stray transient patch files directly under `root`.

    The patch file lives inside its copy, so the orphan sweep removes it
    with the copy; a stray patch file directly under `root` is removed here
    too, so the fix text never outlives its run. Refuses a root without the
    marker before touching anything.
    """
    root = Path(root)
    if not (root / sandbox.MARKER).is_file():
        raise sandbox.Refused(f"{root} is not a marked root")
    for stray in root.glob("*.apply.patch"):
        if not stray.is_file():
            continue
        try:
            stray.unlink()
        except OSError:
            pass


def _command_label(total, index, name):
    """`the install command` for one command, `install command i of n` for many."""
    if total == 1:
        return f"the {name} command"
    return f"{name} command {index + 1} of {total}"


PYTEST_NOT_RUN = {
    3: "pytest failed internally",
    4: "pytest could not start, a usage or conftest import error",
    5: "the test command collected no tests",
}


def _runs_pytest(command):
    """True when the command runs pytest, whose runner must be installed."""
    return any("pytest" in str(part) for part in command)


def _not_run(command, done):
    """The reason a pytest command ran no test, or None when it did.

    Exit codes 3, 4 and 5 are pytest's internal error, usage error (a
    conftest that fails to import lands here) and no tests collected: the
    run tested nothing, so its exit says nothing about the bug.
    """
    if not _runs_pytest(command):
        return None
    return PYTEST_NOT_RUN.get(done.returncode)


def _pytest_version_failure(copy, venv):
    """Why `python -m pytest --version` failed in `venv`, or None when it ran.

    The probe the verification runs after the install commands, so a copy
    without a test runner is skipped rather than rejected for a failure the
    runner never saw.
    """
    try:
        done = _run(PYTEST_VERSION_COMMAND, copy, venv)
    except RuntimeError as error:
        return str(error)
    if done.returncode == 0:
        return None
    detail = _tail((done.stdout or "") + (done.stderr or ""))
    return detail or f"exit code {done.returncode}"


def _verify_procedure(row, repos_dir, *, root, install_commands, test_commands,
                      test_patterns=DEFAULT_TEST_PATTERNS):
    """Run one candidate's verification with each repository command list.

    At the start, every direct-child copy folder under `root` with no live
    progress entry is deleted, so a killed run leaves nothing for the next,
    and stray transient patch files beside the copies are removed too;
    `root` is a marked root, created and marked here when it does not exist.
    Refuses, before anything is written, a root inside a git work tree and a
    clones folder inside the root, which the startup sweep would delete.
    Then the row's repository is cloned from `repos_dir` (the row's `repo`
    with "/" mapped to "__") at `base_commit`, the test patch is applied,
    every install command must pass, the test commands run with the copy as
    the working directory (any failing command is the bug showing), the fix
    patch is applied, and every test command must pass after it. An
    `install_commands` of None means the repository named none: the installs
    are computed from the copy's pyproject.toml by
    `_default_install_commands`, and pytest is installed when they leave it
    out. After the installs, a test command that runs pytest is preceded by
    `python -m pytest --version`; a copy where that fails is skipped with a
    reason naming the missing test runner, never rejected. A test that
    passes on the base commit is rejected as not proving the fix; a test
    that still fails with the fix applied is rejected; an environment that
    cannot be built is skipped with its reason; a test that fails before and
    passes after is kept. The copy is removed before returning and the
    source repository is never modified.

    `test_patterns` are the file-name globs that mark a touched file as a
    test module for the `{tests}` token; every other touched file's stem
    goes to `{stems}`.

    Returns {"verdict": "kept" | "rejected" | "skipped", "reason": str or
    None}.
    """
    test_files = _patch_test_files(row.get("test_patch"))
    test_commands = [
        expanded for expanded in (
            _expand_tests(command, test_files, test_patterns)
            for command in test_commands
        )
        if expanded is not None
    ]
    if not test_commands:
        return _verdict(
            "skipped",
            "the test patch touches no test the repository's test "
            f"commands can run: {', '.join(test_files) or 'no files'}",
        )
    root = Path(os.path.abspath(root))
    if sandbox._inside_git_work_tree(root):
        raise sandbox.Refused(f"{root} is inside a git work tree")
    root_real = Path(os.path.normcase(os.path.realpath(str(root))))
    clones_real = Path(os.path.normcase(os.path.realpath(os.path.abspath(repos_dir))))
    if root_real == clones_real or root_real in clones_real.parents:
        raise sandbox.Refused(
            f"the clones folder {repos_dir} sits inside the marked root "
            f"{root}, where the startup sweep would delete it"
        )
    root.mkdir(parents=True, exist_ok=True)
    if not (root / sandbox.MARKER).is_file():
        (root / sandbox.MARKER).write_text(
            "Copies under this folder are blind throwaway real-bug copies.\n",
            encoding="utf-8",
        )
    sandbox.cleanup_orphans(root)
    _sweep_patch_files(root)
    copy = root / (
        f"verify-{sandbox._safe_name(str(row.get('instance_id', 'bug')))}"
        f"-{secrets.token_hex(4)}"
    )
    try:
        source = Path(repos_dir) / str(row.get("repo", "")).replace("/", "__")
        if not source.is_dir():
            return _verdict(
                "skipped",
                f"the local clone {source} is missing, so the environment "
                f"cannot be built",
            )
        base_commit = row.get("base_commit")
        if not base_commit:
            return _verdict("skipped", "the row carries no base commit to check out")
        try:
            sandbox._clone_blind(source, base_commit, copy)
        except (RuntimeError, OSError) as error:
            return _verdict(
                "skipped",
                f"the clone at base commit {base_commit!r} failed: {error}",
            )
        try:
            _apply_patch(copy, row.get("test_patch"))
        except RuntimeError as error:
            return _verdict(
                "skipped",
                f"the proving test patch does not apply on the base commit: {error}",
            )
        try:
            venv = _make_venv(copy)
        except RuntimeError as error:
            return _verdict("skipped", str(error))
        default_install = install_commands is None
        if default_install:
            try:
                install_commands = _default_install_commands(copy)
            except RuntimeError as error:
                return _verdict("skipped", str(error))
        for index, install_command in enumerate(install_commands):
            label = _command_label(len(install_commands), index, "install")
            try:
                installed = _run(install_command, copy, venv)
            except RuntimeError as error:
                return _verdict("skipped", f"{label} cannot run: {error}")
            if installed.returncode != 0:
                return _verdict(
                    "skipped",
                    f"{label} failed with exit code "
                    f"{installed.returncode}: {_tail(installed.stderr)}",
                )
        runner_failure = None
        if default_install:
            runner_failure = _pytest_version_failure(copy, venv)
            if runner_failure is not None:
                label = "the pytest install command"
                try:
                    installed = _run(PYTEST_INSTALL_COMMAND, copy, venv)
                except RuntimeError as error:
                    return _verdict("skipped", f"{label} cannot run: {error}")
                if installed.returncode != 0:
                    return _verdict(
                        "skipped",
                        f"{label} failed with exit code "
                        f"{installed.returncode}: {_tail(installed.stderr)}",
                    )
                runner_failure = _pytest_version_failure(copy, venv)
        if any(_runs_pytest(command) for command in test_commands):
            if not default_install:
                runner_failure = _pytest_version_failure(copy, venv)
            if runner_failure is not None:
                return _verdict(
                    "skipped",
                    f"the test runner is not installed: python -m pytest "
                    f"--version failed in the copy's virtual environment: "
                    f"{runner_failure}",
                )
        before_failed = False
        for test_command in test_commands:
            try:
                before = _run(test_command, copy, venv)
            except RuntimeError as error:
                return _verdict("skipped", f"the proving test cannot run: {error}")
            not_run = _not_run(test_command, before)
            if not_run:
                return _verdict(
                    "skipped",
                    f"{not_run}: {' '.join(test_command)}: "
                    f"{_tail((before.stdout or '') + (before.stderr or ''))}",
                )
            if before.returncode != 0:
                before_failed = True
                break
        if not before_failed:
            return _verdict(
                "rejected",
                "the proving test passes on the base commit before the fix, "
                "so it is not proving the fix",
            )
        try:
            _apply_patch(copy, row.get("patch"))
        except RuntimeError as error:
            return _verdict(
                "skipped", f"the fix patch does not apply on the base commit: {error}",
            )
        _clear_bytecode(copy)
        for test_command in test_commands:
            try:
                after = _run(test_command, copy, venv)
            except RuntimeError as error:
                return _verdict(
                    "skipped", f"the proving test cannot run after the fix: {error}",
                )
            not_run = _not_run(test_command, after)
            if not_run:
                return _verdict(
                    "skipped",
                    f"{not_run} after the fix: {' '.join(test_command)}: "
                    f"{_tail((after.stdout or '') + (after.stderr or ''))}",
                )
            if after.returncode != 0:
                return _verdict(
                    "rejected",
                    f"the proving test still fails after the fix applies (exit code "
                    f"{after.returncode}): "
                    f"{_tail((after.stdout or '') + (after.stderr or ''))}",
                )
        return _verdict("kept", None)
    finally:
        if copy.exists():
            try:
                sandbox.discard(copy, root=root)
            except (OSError, sandbox.Refused):
                sandbox._remove_tree(copy)


def verify(row, repos_dir, *, root, install_command, test_command):
    """Verify one candidate's proving test in a throwaway copy.

    `install_command` and `test_command` are single argv token lists, run
    with the copy as the working directory. The root discipline, the verdict
    rules and the cleanup are `_verify_procedure`'s; the CLI calls it with
    every install and test command the repository's live-repos entry names.
    Returns {"verdict": "kept" | "rejected" | "skipped", "reason": str or
    None}.
    """
    return _verify_procedure(
        row, repos_dir, root=root,
        install_commands=[install_command], test_commands=[test_command],
    )


def write_snapshot(rows, out_dir):
    """Write `rows` in the pool's snapshot format and return the file path.

    One JSON object per line at out_dir/mined.jsonl, so `pool.py build
    --snapshot out_dir` reads the mined bugs as the Live collection.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "mined.jsonl"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def _read_jsonl(path):
    """The JSON objects of one JSONL file, one per line."""
    rows = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError as error:
                raise RuntimeError(
                    f"{path}:{number}: unreadable JSON: {error}",
                ) from error
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _write_jsonl(path, rows):
    """Write `rows` as one JSON object per line, creating the parent folder."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _read_json_object(path):
    """One JSON object file; RuntimeError when it is unreadable or not an object."""
    with open(path, encoding="utf-8") as handle:
        try:
            payload = json.load(handle)
        except ValueError as error:
            raise RuntimeError(f"{path}: unreadable JSON: {error}") from error
    if not isinstance(payload, dict):
        raise RuntimeError(f"{path} does not hold a JSON object")
    return payload


def _split_commands(commands):
    """One argv list per shell command string.

    `commands` is a live-repos list's `install` or `test` entry: a list of
    shell command strings. A missing entry reads as no commands; a blank
    string drops; any other shape fails the run naming the entry, so a
    command the file never meant is never run and one the file did mean is
    never silently dropped.
    """
    if commands is None:
        return []
    if not isinstance(commands, list):
        raise RuntimeError(
            f"the command list {commands!r} is not a list of command strings"
        )
    argv_lists = []
    for command in commands:
        if not isinstance(command, str):
            raise RuntimeError(
                f"the command entry {command!r} is not a command string"
            )
        if not command.strip():
            continue
        try:
            argv_lists.append(shlex.split(command))
        except ValueError as error:
            raise RuntimeError(
                f"the command {command!r} is not splittable: {error}"
            ) from error
    return argv_lists


def _read_pyproject(copy):
    """The copy's parsed pyproject.toml; {} when the file is absent.

    RuntimeError when the file exists but cannot be read as TOML, so a
    project whose test tools cannot be found is skipped with that reason
    rather than installed as if it declared nothing.
    """
    path = Path(copy) / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as handle:
            return tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise RuntimeError(f"the pyproject.toml cannot be read: {error}") from error


def _table(parent, key):
    """One nested table of a parsed TOML document; {} when it is absent."""
    value = parent.get(key) if isinstance(parent, dict) else None
    return value if isinstance(value, dict) else {}


def _has_test_extra(pyproject):
    """True when [project.optional-dependencies] declares a test extra."""
    extras = _table(_table(pyproject, "project"), "optional-dependencies")
    return "test" in extras


def _is_local_requirement(requirement):
    """True when a requirement string is editable or names a local path.

    A throwaway copy already holds the project and its local packages, so
    pip install has no need of either and an editable install can leave the
    copy with a link to a path it never had.
    """
    text = str(requirement).strip()
    if not text:
        return True
    if text == "-e" or text.startswith("-e ") or text.startswith("--editable"):
        return True
    if text.startswith((".", "/", "\\", "~", "file:")):
        return True
    return bool(re.match(r"^[A-Za-z]:[\\/]", text))


def _pdm_requirements(group):
    """The installable requirement strings of one pdm dev group.

    A group holds requirement strings; a non-string entry and an editable or
    local path entry are left out.
    """
    if not isinstance(group, list):
        return []
    requirements = []
    for value in group:
        if not isinstance(value, str):
            continue
        requirement = value.strip()
        if _is_local_requirement(requirement):
            continue
        if requirement not in requirements:
            requirements.append(requirement)
    return requirements


def _default_install_commands(copy):
    """The install commands a repository with no install command runs.

    Computed from the copy's pyproject.toml: pip is upgraded first, because
    the --group option the dependency groups need is younger than many
    environments' pip; then an editable install with the test extra when
    the project declares one, else a plain editable install; then every
    dependency group named test, tests, testing or dev from PEP 735
    [dependency-groups], installed through pip so an {include-group = ...}
    entry is resolved by pip itself; then the same groups from pdm's
    [tool.pdm.dev-dependencies], whose requirement strings go to pip
    install. The caller installs pytest when these leave it out.
    """
    pyproject = _read_pyproject(copy)
    commands = [list(PIP_UPGRADE_COMMAND)]
    if _has_test_extra(pyproject):
        commands.append(["pip", "install", "-e", ".[test]"])
    else:
        commands.append(["pip", "install", "-e", "."])
    dependency_groups = _table(pyproject, "dependency-groups")
    for name in DEV_GROUP_NAMES:
        if name in dependency_groups:
            commands.append(["pip", "install", "--group", name])
    pdm_dev = _table(_table(_table(pyproject, "tool"), "pdm"), "dev-dependencies")
    for name in DEV_GROUP_NAMES:
        requirements = _pdm_requirements(pdm_dev.get(name))
        if requirements:
            commands.append(["pip", "install", *requirements])
    return commands


def _repository_commands(record):
    """One repository's argv command lists, or None when it names no test command.

    The live-repos list carries `install` and `test` as lists of shell
    command strings; each is split into an argv list. A repository with no
    install command returns None for its install list, so verification
    computes the default installs from the copy's own pyproject.toml.
    """
    if not isinstance(record, dict):
        return None
    install = _split_commands(record.get("install")) or None
    test = _split_commands(record.get("test"))
    if not test:
        return None
    return install, test


def _verify_rows(rows_path, repos_dir, commands_path, root,
                 kept_path=None, verdicts_path=None):
    """Verify every candidate row; returns (kept rows, non-kept verdict records).

    With `kept_path` and `verdicts_path` given, each outcome is appended to
    its file the moment it is decided, and a row whose instance id already
    appears in either file is not verified again: its earlier outcome is
    read back into the returned lists. A run stopped partway keeps every
    outcome decided so far, and the next run carries on from there.

    `commands_path` is the live-repos list, read through `--commands-from`:
    each repository's `install` and `test` command strings become argv lists
    by `_repository_commands`, every install command must pass and every
    test command runs in order, and a row whose repository names no test
    command is skipped with its reason. A repository that names no install
    command gets None for its install list, so the copy's own
    pyproject.toml decides the default installs.
    """
    commands = _read_json_object(commands_path)
    kept = []
    verdicts = []
    if kept_path is not None and Path(kept_path).is_file():
        kept = _read_jsonl(kept_path)
    if verdicts_path is not None and Path(verdicts_path).is_file():
        verdicts = _read_jsonl(verdicts_path)
    decided = {entry.get("instance_id") for entry in kept + verdicts}

    def record(path, entry):
        if path is None:
            return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    for row in _read_jsonl(rows_path):
        instance_id = row.get("instance_id")
        repo = row.get("repo")
        if instance_id in decided:
            continue
        resolved = _repository_commands(commands.get(repo))
        if resolved is None:
            entry = {
                "instance_id": instance_id, "repo": repo, "verdict": "skipped",
                "reason": f"no test command is mapped for {repo!r} in "
                          f"{commands_path}",
            }
            verdicts.append(entry)
            record(verdicts_path, entry)
            continue
        install_commands, test_commands = resolved
        patterns = commands[repo].get("test_files") or DEFAULT_TEST_PATTERNS
        result = _verify_procedure(
            row, repos_dir, root=root,
            install_commands=install_commands, test_commands=test_commands,
            test_patterns=tuple(patterns),
        )
        if result["verdict"] == "kept":
            kept.append(row)
            record(kept_path, row)
        else:
            entry = {"instance_id": instance_id, "repo": repo, **result}
            verdicts.append(entry)
            record(verdicts_path, entry)
    return kept, verdicts


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="mine.py",
        description="Mine fresh post-cutoff bugs from GitHub for the real-bug pool.",
    )
    verbs = parser.add_subparsers(dest="verb", required=True)
    candidates_parser = verbs.add_parser(
        "candidates", help="mine candidate rows from GitHub through the gh CLI",
    )
    candidates_parser.add_argument(
        "--out", required=True, help="JSONL file the candidate rows are written to",
    )
    candidates_parser.add_argument(
        "--skips", default=None,
        help="JSONL file the skip records are written to (default: <out>.skips.jsonl)",
    )
    candidates_parser.add_argument(
        "--gh", nargs="+", default=DEFAULT_GH_COMMAND,
        help="the gh CLI command (default: %(default)s)",
    )
    candidates_parser.add_argument(
        "--cutoff", default=CUTOFF.isoformat(),
        help="mining cutoff, YYYY-MM-DD (default: %(default)s)",
    )
    candidates_parser.add_argument(
        "--repos-list", default=None,
        help="JSON file keyed by owner/name with each repository's subjects "
             "count, the live-repos.json shape; when given, the miner "
             "searches one repository at a time, largest first, with "
             "--pause seconds between queries (default: one global search)",
    )
    candidates_parser.add_argument(
        "--pause", type=float, default=SEARCH_PAUSE,
        help="seconds slept between repository queries (default: %(default)s)",
    )
    candidates_parser.add_argument(
        "--target", type=int, default=None,
        help="stop after keeping this many candidates (default: no limit)",
    )
    candidates_parser.add_argument(
        "--per-repo-max", type=int, default=None,
        help="keep at most this many candidates from any one repository, so "
             "one large repository cannot fill --target (default: no limit)",
    )
    verify_parser = verbs.add_parser(
        "verify",
        help="verify candidate rows in throwaway copies and write the kept snapshot",
    )
    verify_parser.add_argument(
        "--rows", required=True, help="candidate rows JSONL written by `candidates`",
    )
    verify_parser.add_argument(
        "--repos", required=True,
        help="folder of local clones; owner/name lives at DIR/owner__name",
    )
    verify_parser.add_argument(
        "--commands-from", required=True,
        help="JSON file keyed by owner/name with each repository's install "
             "and test command strings, the live-repos.json shape; a "
             "repository with no install command gets the default installs "
             "computed from its copy's pyproject.toml; an optional test_files "
             "list of file-name globs, the repository's pytest python_files, "
             "names the files {tests} passes to pytest (default: test_*.py, "
             "*_test.py)",
    )
    verify_parser.add_argument(
        "--out", required=True,
        help="snapshot directory; kept rows are written to out/mined.jsonl, "
             "each as soon as it is decided; a row already in out/mined.jsonl "
             "or the verdicts file is not verified again",
    )
    verify_parser.add_argument(
        "--verdicts", default=None,
        help="JSONL file receiving every rejected or skipped verdict "
             "(default: <out>/verify-log.jsonl)",
    )
    verify_parser.add_argument(
        "--root", default=str(sandbox.VERIFY_ROOT),
        help="marked root holding the throwaway copies (default: %(default)s)",
    )
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    try:
        if args.verb == "candidates":
            cutoff = date.fromisoformat(args.cutoff)
            if args.target is not None and args.target < 1:
                raise ValueError("--target must be at least 1 when given")
            if args.per_repo_max is not None and args.per_repo_max < 1:
                raise ValueError("--per-repo-max must be at least 1 when given")
            repos_list = None
            if args.repos_list:
                repos_list = _read_json_object(args.repos_list)
            skips_path = (
                Path(args.skips)
                if args.skips else Path(args.out).with_suffix(".skips.jsonl")
            )

            def save(rows_so_far, skips_so_far):
                _write_jsonl(args.out, rows_so_far)
                _write_jsonl(skips_path, skips_so_far)

            rows, skips = candidates(
                args.gh, cutoff=cutoff, repos_list=repos_list,
                pause=args.pause, target=args.target,
                per_repo_max=args.per_repo_max, progress=save,
            )
            save(rows, skips)
            pull_skips = sum(
                1 for skip in skips
                if skip.get("kind") not in ("repository", "repository-failed")
            )
            repo_stops = sum(1 for skip in skips if skip.get("kind") == "repository")
            repo_failures = sum(
                1 for skip in skips if skip.get("kind") == "repository-failed"
            )
            print(
                f"mine: {len(rows)} candidates kept, {pull_skips} pull "
                f"requests skipped, {repo_stops} repository searches stopped, "
                f"{repo_failures} repository searches failed; "
                f"rows in {args.out}, skips in {skips_path}"
            )
            for skip in skips:
                if skip.get("kind") in ("repository", "repository-failed"):
                    print(f"mine: {skip['reason']}", file=sys.stderr)
            return 0
        verdicts_path = (
            Path(args.verdicts)
            if args.verdicts else Path(args.out) / "verify-log.jsonl"
        )
        kept, verdicts = _verify_rows(
            args.rows, args.repos, args.commands_from, args.root,
            kept_path=Path(args.out) / "mined.jsonl",
            verdicts_path=verdicts_path,
        )
        written = write_snapshot(kept, args.out)
        _write_jsonl(verdicts_path, verdicts)
        for record in verdicts:
            print(
                f"mine: {record['instance_id']}: {record['verdict']}: "
                f"{record['reason']}"
            )
        print(
            f"mine: verified {len(kept)} rows into {written}, logged "
            f"{len(verdicts)} non-kept verdicts in {verdicts_path}"
        )
        return 0
    except RateLimited as error:
        print(f"mine: {error}", file=sys.stderr)
        return 2
    except (RuntimeError, OSError, sandbox.Refused, ValueError) as error:
        print(f"mine: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
