"""Measure clean tasks, untied fixes and station retries from local history.

Task commits have a TASK-NNN: subject prefix and a single parent. Tester
subjects and the exact check-off subject are excluded, including those
inside that prefix; other housekeeping subjects are recognised by how the
whole subject starts. A clean task has exactly one remaining commit. Follow-up groups retain every builder
subject so the initial submission can be inspected with its revisions.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


TASK_PREFIX = re.compile(r"^(TASK-\d+):\s*(.*)$")
TASK_ID = re.compile(r"\bTASK-\d+\b")
TESTER_PREFIX = re.compile(r"^(?:test\(|(?:pre|post)-build\b.*\btests?\b)", re.I)
HOUSEKEEPING_PREFIX = re.compile(r"^(?:chore|docs|sync|archive|merge)\b", re.I)
CHECK_OFF_SUBJECT = re.compile(r"^check off in plan and active(?:\.md)?$", re.I)
FIX_PREFIX = re.compile(r"^(?:fix|hotfix|repair|correct)\b", re.I)


class MeasureError(Exception):
    """The requested measurement cannot be read or written safely."""


def run_git(repo, *args):
    """Read the selected repository with process-local ownership trust."""
    environment = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        return subprocess.run(
            ["git", "--no-pager", "-c", f"safe.directory={repo.as_posix()}",
             "-c", "core.quotepath=true", "-C", str(repo), *args],
            capture_output=True, text=True, encoding="utf-8", env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        raise MeasureError("cannot run git") from error


def read_work_tree(repo):
    """Resolve a work tree and reject missing, bare or non-repository paths."""
    repo = Path(repo).resolve()
    check = run_git(repo, "rev-parse", "--is-inside-work-tree")
    if check.returncode or check.stdout.strip() != "true":
        raise MeasureError("not a git work tree")
    root = run_git(repo, "rev-parse", "--show-toplevel")
    if root.returncode:
        raise MeasureError("cannot resolve the git work tree")
    return Path(root.stdout.strip()).resolve()


def read_commits(repo):
    """Read HEAD's reachable commits in oldest-first topological order."""
    head = run_git(repo, "rev-parse", "--verify", "--quiet", "HEAD")
    if head.returncode == 1:
        branch = run_git(repo, "symbolic-ref", "--quiet", "HEAD")
        if branch.returncode == 0:
            reference = run_git(repo, "show-ref", "--verify", "--quiet", branch.stdout.strip())
            if reference.returncode == 1:
                return []
        raise MeasureError("cannot read git HEAD")
    if head.returncode:
        raise MeasureError("cannot read git HEAD")
    history = run_git(repo, "log", "--reverse", "--topo-order", "--no-notes",
                      "--no-show-signature", "--format=%h%x00%p%x00%s")
    if history.returncode:
        raise MeasureError("cannot read git history")
    commits = []
    for line in history.stdout.split("\n"):
        if line:
            sha, parents, subject = line.split("\0", 2)
            commits.append({"sha": sha, "subject": subject, "merge": len(parents.split()) > 1})
    return commits


def read_change(repo, sha):
    """Fingerprint changed file modes and blobs independently of commit ancestry."""
    change = run_git(
        repo, "show", "--format=", "--raw", "--no-abbrev", "--no-renames",
        "--no-ext-diff", "--no-textconv", "--no-notes", "--no-show-signature",
        "--root", "--first-parent", sha,
    )
    if change.returncode:
        raise MeasureError("cannot read commit changes")
    return hashlib.sha256(change.stdout.encode("utf-8")).hexdigest()


def check_excluded_subject(subject):
    """Recognize tester and check-off subjects before or after a task id and housekeeping words at the start."""
    task = TASK_PREFIX.match(subject)
    payload = task[2] if task else subject
    return bool(TESTER_PREFIX.match(payload) or CHECK_OFF_SUBJECT.match(payload)
                or HOUSEKEEPING_PREFIX.match(subject))


def read_retries(vault, tasks):
    """Count fix-cycle rows for measured tasks and report log availability."""
    retries = dict.fromkeys(tasks, 0)
    vault = Path(vault)
    candidates = (vault / ".compass" / "meta" / "station-log.jsonl",
                  vault / "meta" / "station-log.jsonl")
    log = next((path for path in candidates if path.is_file()), None)
    if log is None:
        return retries, False
    try:
        with log.open(encoding="utf-8-sig") as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError as error:
                    raise MeasureError(f"invalid station log row {line_number}") from error
                if not isinstance(row, dict):
                    raise MeasureError(f"invalid station log row {line_number}")
                task = row.get("task")
                if row.get("station") == "fix-cycle" and isinstance(task, str) and task in retries:
                    retries[task] += 1
    except (OSError, UnicodeError) as error:
        raise MeasureError("cannot read station log") from error
    return retries, True


def measure_repository(repo, vault=None):
    """Return task histories and separate fix and retry measures."""
    root = read_work_tree(repo)
    commits = read_commits(root)
    tasks = {}
    untied = []
    for commit in commits:
        subject = commit["subject"]
        task = TASK_PREFIX.match(subject)
        is_merge = commit.pop("merge")
        if task and not is_merge and not check_excluded_subject(subject):
            commit["change"] = read_change(root, commit["sha"])
            tasks.setdefault(task[1], []).append(commit)
        if FIX_PREFIX.match(subject) and not TASK_ID.search(subject):
            untied.append(commit)
    tasks = dict(sorted(tasks.items()))
    clean = [task for task, history in tasks.items() if len(history) == 1]
    followups = {
        task: [commit["subject"] for commit in history]
        for task, history in tasks.items() if len(history) > 1
    }
    retries, available = read_retries(vault if vault is not None else root, tasks)
    return {
        "tasks": tasks, "clean": clean,
        "share": len(clean) / len(tasks) if tasks else None,
        "followups": followups, "untied": untied, "retries": retries,
        "station_log_available": available, "has_history": bool(commits),
    }


def render_measurement(result):
    """Format counts, grouped builder subjects, untied fixes and retries."""
    lines = []
    if not result["has_history"]:
        lines.append("no history")
    lines += [f"tasks: {len(result['tasks'])}", f"clean: {len(result['clean'])}"]
    share = result["share"]
    lines.append("share: unavailable (no tasks)" if share is None
                 else f"share: {share:.6f} ({share:.1%})")
    lines.append("followups (all builder subjects for tasks with rework):")
    for task, subjects in result["followups"].items():
        lines.append(f"  {task}:")
        lines.extend(f"    {subject}" for subject in subjects)
    if not result["followups"]:
        lines.append("  none")
    lines.append("untied fixes:")
    lines.extend(f"  {commit['sha']} {commit['subject']}" for commit in result["untied"])
    if not result["untied"]:
        lines.append("  none")
    availability = "available" if result["station_log_available"] else "absent; counts default to zero"
    lines.append(f"station log: {availability}")
    lines.append(f"retries: {sum(result['retries'].values())}")
    lines.extend(f"  {task}: {count}" for task, count in result["retries"].items())
    return "\n".join(lines)


def write_result(path, result, repo, vault=None):
    """Write a JSON snapshot outside the measured work tree and its metadata."""
    destination = Path(path).resolve()
    root = read_work_tree(repo)
    protected = [root]
    if vault is not None:
        protected.append(Path(vault).resolve())
    for option in ("--git-dir", "--git-common-dir"):
        metadata = run_git(root, "rev-parse", "--path-format=absolute", option)
        if metadata.returncode:
            raise MeasureError("cannot resolve git metadata")
        protected.append(Path(metadata.stdout.strip()).resolve())
    if any(destination.is_relative_to(folder) for folder in protected):
        raise MeasureError("output must be outside the measured repository and vault")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(result, indent=2, ensure_ascii=True) + "\n")
        os.replace(temporary, destination)
    except OSError as error:
        raise MeasureError("cannot write result file") from error
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def read_result(path):
    """Validate a saved measurement, including counts and subject histories."""
    try:
        result = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise MeasureError("cannot read result JSON") from error
    if not isinstance(result, dict):
        raise MeasureError("result must be a JSON object")
    tasks = result.get("tasks")
    clean = result.get("clean")
    if not isinstance(tasks, dict) or not isinstance(clean, list):
        raise MeasureError("result must contain task histories and clean task ids")
    for task, history in tasks.items():
        if not TASK_ID.fullmatch(task) or not isinstance(history, list) or not history:
            raise MeasureError("invalid task history in result")
        if any(not isinstance(commit, dict) or not isinstance(commit.get("subject"), str)
               or not isinstance(commit.get("sha"), str)
               or not isinstance(commit.get("change"), str) for commit in history):
            raise MeasureError("invalid commit in result")
    expected_clean = [task for task, history in tasks.items() if len(history) == 1]
    expected_share = len(expected_clean) / len(tasks) if tasks else None
    if clean != expected_clean or result.get("share") != expected_share:
        raise MeasureError("result counts disagree with task histories")
    return result


def render_comparison(before, after):
    """Compare clean shares and ordered builder work for paired task ids."""
    before_tasks, after_tasks = before["tasks"], after["tasks"]
    paired = sorted(before_tasks.keys() & after_tasks.keys())
    changed = [
        task for task in paired
        if [(commit["subject"], commit["change"]) for commit in before_tasks[task]]
        != [(commit["subject"], commit["change"]) for commit in after_tasks[task]]
    ]
    lines = []
    if before["share"] is None or after["share"] is None:
        lines.append("clean-share difference (after - before): unavailable (no tasks)")
    else:
        difference = after["share"] - before["share"]
        lines.append(f"clean-share difference (after - before, all tasks): {difference:+.6f} "
                     f"({difference * 100:+.2f} percentage points)")
    if paired:
        difference = (sum(len(after_tasks[task]) == 1 for task in paired)
                      - sum(len(before_tasks[task]) == 1 for task in paired)) / len(paired)
        lines.append(f"paired clean-share difference: {difference:+.6f} "
                     f"({difference * 100:+.2f} percentage points)")
    else:
        lines.append("paired clean-share difference: unavailable (no paired tasks)")
    lines += [f"paired tasks: {len(paired)}", f"changed tasks: {len(changed)}"]
    lines.extend(f"  {task}" for task in changed)
    for label, tasks in (("before only", before_tasks.keys() - after_tasks.keys()),
                         ("after only", after_tasks.keys() - before_tasks.keys())):
        lines.append(f"{label}: {', '.join(sorted(tasks)) or 'none'}")
    return "\n".join(lines)


def write_console(text, stream):
    """Print a line to a stream as UTF-8, replacing characters the stream cannot carry."""
    stream.flush()
    buffer = getattr(stream, "buffer", None)
    if buffer is None:
        stream.write(text + "\n")
        stream.flush()
        return
    buffer.write((text + "\n").encode("utf-8", errors="replace"))
    buffer.flush()


def run_cli(argv=None):
    """Run a read-only measurement or compare two saved measurements."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    measure = commands.add_parser("measure", help="count tasks in a git work tree")
    measure.add_argument("--repo", required=True)
    measure.add_argument("--vault", help="project root or .compass folder holding the station log")
    measure.add_argument("--out", help="JSON destination outside the measured repository and vault")
    compare = commands.add_parser("compare", help="compare two saved measurement results")
    compare.add_argument("before")
    compare.add_argument("after")
    args = parser.parse_args(argv)
    try:
        if args.command == "measure":
            result = measure_repository(args.repo, args.vault)
            if args.out:
                write_result(args.out, result, args.repo, args.vault)
            text = render_measurement(result)
        else:
            text = render_comparison(read_result(args.before), read_result(args.after))
    except (MeasureError, OSError, UnicodeError) as error:
        message = str(error) if isinstance(error, MeasureError) else "cannot read measurement input"
        write_console(f"error: {message}", sys.stderr)
        return 1
    write_console(text, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
