"""Tests for conventions_measure.py: the clean-task count by rule on git history.

Adversarial themes: what counts as a task commit (the `TASK-NNN:` subject
prefix, never a body line, never a longer id sharing the prefix), what is
excluded (tester and housekeeping subjects), the untied-fix sweep kept apart
from the per-task count, the station-log retry count kept apart from the clean
share, the read-only guarantee, and the recorded before side.

Interface the tests pin (run as `python bench/overhead/conventions_measure.py`)
------------------------------------------------------------------------------
    measure --repo PATH [--vault PATH] [--out FILE]
        Prints the task count, the clean count, the share and each task's
        follow-up subjects. `--out` writes a JSON object with the keys
        `tasks`, `clean`, `share`, `followups`, `untied` and `retries`. `tasks`
        and `clean` are a count or a collection of task ids (the tests read
        either); `followups` maps a task id to its follow-up subjects;
        `untied` lists the commits of the sweep with short sha and subject;
        `retries` maps a task id to its `fix-cycle` row count. An empty
        history prints `no history` and exits 0; a path that is not a git work
        tree exits 1 with one line.
    compare BEFORE AFTER
        Reads two `--out` results, prints the clean-share difference, the
        count of paired tasks that changed, and the task ids present on one
        side only.
The station log is read from `<vault>/.compass/meta/station-log.jsonl`; the
fixtures also write `<vault>/meta/station-log.jsonl` so a vault argument that
names either the project root or the `.compass` folder reads the same rows.
"""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "conventions_measure.py"
BASELINE = Path(__file__).resolve().parents[1] / "conventions-baseline.md"
KINDS = {"functional fix", "balance retune", "test update", "style", "docs", "refactor"}
SHA_TOKEN = re.compile(r"\b[0-9a-f]{7,40}\b")


def make_repo(tmp_path, git, name, commits):
    """A throwaway repository under tmp_path; `commits` are subjects or (subject, body)."""
    root = tmp_path / name
    root.mkdir()
    git(root, "init", "-q")
    for item in commits:
        subject, body = item if isinstance(item, tuple) else (item, None)
        args = ["commit", "--allow-empty", "-q", "-m", subject]
        if body:
            args += ["-m", body]
        git(root, *args)
    return root


def run_tool(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True, text=True,
    )


def measure(repo, out_dir, *extra):
    """Run `measure`; return (completed process, parsed `--out` JSON or None)."""
    out = out_dir / f"{Path(repo).name}-result.json"
    done = run_tool("measure", "--repo", repo, *extra, "--out", out)
    result = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    return done, result


def count_rows(value):
    return value if isinstance(value, int) else len(value)


def write_station_log(vault, rows, trailing_blank=False):
    text = "\n".join(json.dumps(row) for row in rows) + "\n"
    if trailing_blank:
        text = text.replace("\n", "\n\n")
    for folder in (vault / ".compass" / "meta", vault / "meta"):
        folder.mkdir(parents=True)
        (folder / "station-log.jsonl").write_text(text, encoding="utf-8")


def compute_tree_fingerprint(root):
    """Hash of every file outside .git, plus HEAD, every ref and every object file name."""
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(".git/"):
            if relative == ".git/index" or relative.endswith(".lock"):
                continue
            digest.update(relative.encode())
            if not relative.startswith(".git/objects/"):
                digest.update(path.read_bytes())
        else:
            digest.update(relative.encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


COUNT_ROWS = [
    ("one builder commit", ["TASK-001: add the parser"], 1, 1),
    ("builder plus tester commit", ["TASK-001: add the parser", "test(TASK-001): cover the parser"], 1, 1),
    ("chore subject naming the task", ["TASK-001: add the parser", "chore(TASK-001): bump the lockfile"], 1, 1),
    ("docs subject naming the task", ["TASK-001: add the parser", "docs: describe TASK-001"], 1, 1),
    ("sync subject naming the task", ["TASK-001: add the parser", "sync: TASK-001 vault state"], 1, 1),
    ("archive subject naming the task", ["TASK-001: add the parser", "archive: TASK-001 done"], 1, 1),
    ("merge subject naming the task", ["TASK-001: add the parser", "Merge TASK-001: the parser"], 1, 1),
    ("two builder commits", ["TASK-001: add the parser", "TASK-001: fix the parser"], 1, 0),
    ("id without colon is no task commit", ["TASK-001: add the parser", "TASK-002 no colon here"], 1, 1),
    (
        "task id only in a body is no task commit",
        ["TASK-001: add the parser", ("Update the notes", "TASK-001: pretend builder line")],
        1, 1,
    ),
    ("longer id sharing the prefix is its own task", ["TASK-001: first", "TASK-0010: second"], 2, 2),
    (
        "two clean and one rework",
        ["TASK-001: a", "TASK-002: b", "TASK-002: b again", "TASK-003: c"],
        3, 2,
    ),
]


def test_clean_tasks_are_those_with_exactly_one_builder_commit(tmp_path, git):
    """Adversarial where: a task counts clean when its history holds exactly one
    `TASK-NNN:` subject after tester and housekeeping subjects are excluded; a
    prefix match on the bare id, a body line, a sibling id such as TASK-0010, or
    a housekeeping commit counted as a second builder commit all shift the
    clean share this measure exists to report."""
    for name, commits, tasks, clean in COUNT_ROWS:
        slug = re.sub(r"\W+", "-", name)
        repo = make_repo(tmp_path, git, slug, commits)
        done, result = measure(repo, tmp_path)
        assert done.returncode == 0, f"{name}: {done.stderr}"
        assert count_rows(result["tasks"]) == tasks, name
        assert count_rows(result["clean"]) == clean, name
        assert result["share"] == pytest.approx(clean / tasks), name


def test_a_rework_task_prints_every_one_of_its_builder_subjects_as_follow_ups(tmp_path, git):
    """Adversarial where: a task with two builder commits must list both
    subjects under its follow-ups, on stdout and in the result, while a clean
    task lists none; dropping the first commit or listing a clean task's only
    commit as a follow-up would misstate what the rework was."""
    repo = make_repo(
        tmp_path, git, "rework",
        ["TASK-001: lone builder commit", "TASK-002: first attempt", "TASK-002: second attempt"],
    )
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    followups = json.dumps(result["followups"])
    assert "TASK-002: first attempt" in followups
    assert "TASK-002: second attempt" in followups
    assert "lone builder commit" not in followups
    assert "first attempt" in done.stdout and "second attempt" in done.stdout


def test_untied_fixes_are_swept_apart_from_the_task_count(tmp_path, git):
    """Adversarial where: a commit opening with a fix word and naming no task
    belongs to the untied sweep only; merged into a task's follow-ups, or into
    the task and clean counts, it would blur the task boundary against the
    pull-request boundary. A subject that merely begins with the letters of a
    fix word (`fixture`) is no fix commit."""
    repo = make_repo(
        tmp_path, git, "sweep",
        [
            "TASK-001: add the parser",
            "fix: handle the empty list",
            "hotfix: restore the build",
            "repair the broken fixture",
            "correct the typo in the readme",
            "fixture: add sample data",
            "fix(TASK-001): wrong boundary",
        ],
    )
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    untied = json.dumps(result["untied"])
    for subject in ("handle the empty list", "restore the build", "repair the broken fixture", "correct the typo"):
        assert subject in untied, subject
        assert subject not in json.dumps(result["followups"]), subject
    assert "add sample data" not in untied
    assert "wrong boundary" not in untied
    sha = subprocess.run(
        ["git", "-C", str(repo), "log", "--format=%h", "--grep=handle the empty list"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert sha[:7] in untied
    assert count_rows(result["tasks"]) == 1
    assert count_rows(result["clean"]) == 1
    assert result["share"] == pytest.approx(1.0)


def test_a_repository_with_no_history_reports_no_history_and_exits_zero(tmp_path, git):
    """Adversarial where: `git log` on an empty repository fails; the counter
    must turn that into the one `no history` result with exit 0, not a crash
    and not a share of 0 over 0 tasks."""
    root = tmp_path / "empty"
    root.mkdir()
    git(root, "init", "-q")
    done = run_tool("measure", "--repo", root)
    assert done.returncode == 0, done.stderr
    assert "no history" in done.stdout


def test_a_path_that_is_not_a_work_tree_exits_one_with_one_line(tmp_path):
    """Adversarial where: a plain folder and a missing folder both fail the
    work-tree check; either must exit 1 with a single line, never a traceback
    (exit 1 with many lines) or a silent exit 0 over zero tasks."""
    plain = tmp_path / "plain"
    plain.mkdir()
    for name, path in (("plain folder", plain), ("missing folder", tmp_path / "absent")):
        done = run_tool("measure", "--repo", path)
        assert done.returncode == 1, name
        lines = (done.stdout + done.stderr).strip().splitlines()
        assert len(lines) == 1, f"{name}: {lines}"


def test_measuring_leaves_the_repository_byte_identical(tmp_path, git):
    """Adversarial where: the counter reads git and the station log only; a
    stray `git gc`, checkout, note or written report inside the measured
    repository would change history the paired after run depends on."""
    repo = make_repo(tmp_path, git, "readonly", ["TASK-001: a", "fix: b", "TASK-002: c", "TASK-002: d"])
    (repo / "notes.txt").write_text("keep\n", encoding="utf-8")
    vault = tmp_path / "vault"
    write_station_log(vault, [{"station": "fix-cycle", "task": "TASK-002"}])
    before = compute_tree_fingerprint(repo)
    done, _ = measure(repo, tmp_path, "--vault", vault)
    assert done.returncode == 0, done.stderr
    assert compute_tree_fingerprint(repo) == before


def test_retries_count_fix_cycle_rows_per_task_and_stay_out_of_the_share(tmp_path, git):
    """Adversarial where: only rows with `station: fix-cycle` count, per task;
    a task with no row reads 0; other stations, other tasks and blank lines do
    not leak into a count; and the retries never change the clean share, since
    in-session rework is reported beside the share, not folded into it."""
    repo = make_repo(tmp_path, git, "retries", ["TASK-001: a", "TASK-002: b", "TASK-003: c"])
    vault = tmp_path / "vault"
    rows = [
        {"station": "fix-cycle", "task": "TASK-001", "cycle": 0},
        {"station": "builder", "task": "TASK-001", "verdict": "pass"},
        {"station": "fix-cycle", "task": "TASK-001", "cycle": 1},
        {"station": "fix-cycle", "task": "TASK-001", "cycle": 2},
        {"station": "fix-cycle", "task": "TASK-002", "cycle": 0},
        {"station": "tester-pre", "task": "TASK-003"},
        {"station": "fix-cycle", "task": "TASK-0099", "cycle": 0},
    ]
    write_station_log(vault, rows, trailing_blank=True)
    done, result = measure(repo, tmp_path, "--vault", vault)
    assert done.returncode == 0, done.stderr
    assert result["retries"]["TASK-001"] == 3
    assert result["retries"]["TASK-002"] == 1
    assert result["retries"]["TASK-003"] == 0
    assert count_rows(result["clean"]) == 3
    assert result["share"] == pytest.approx(1.0)


def test_retries_read_zero_for_every_task_when_there_is_no_station_log(tmp_path, git):
    """Adversarial where: a missing log (vault folder without the file, or no
    `--vault` at all) is the common case for an old repository and must read as
    zero retries, not an error and not a missing key."""
    repo = make_repo(tmp_path, git, "nolog", ["TASK-001: a", "TASK-002: b"])
    bare_vault = tmp_path / "bare-vault"
    bare_vault.mkdir()
    for name, extra in (("vault without a log", ("--vault", bare_vault)), ("no vault argument", ())):
        done, result = measure(repo, tmp_path, *extra)
        assert done.returncode == 0, f"{name}: {done.stderr}"
        assert result["retries"]["TASK-001"] == 0, name
        assert result["retries"]["TASK-002"] == 0, name


def test_compare_prints_the_share_difference_changed_count_and_one_sided_tasks(tmp_path, git):
    """Adversarial where: tasks pair by id; the difference is the clean share of
    the after side minus the before side, the changed count covers only paired
    tasks whose commit history changed, and a task on one side only is named,
    never silently paired or dropped. The fixture's paired-task share equals its
    all-task share on each side, so the difference is the same over either set."""
    before = make_repo(
        tmp_path, git, "before",
        [
            "TASK-001: a",
            "TASK-002: b", "TASK-002: b again",
            "TASK-007: g", "TASK-007: g again",
            "TASK-003: c",
            "TASK-004: d", "TASK-004: d again",
            "TASK-008: h", "TASK-008: h again",
        ],
    )
    after = make_repo(
        tmp_path, git, "after",
        ["TASK-001: a", "TASK-002: b", "TASK-007: g", "TASK-005: e", "TASK-006: f", "TASK-009: i"],
    )
    done_before, _ = measure(before, tmp_path)
    done_after, _ = measure(after, tmp_path)
    assert done_before.returncode == 0 and done_after.returncode == 0
    result = run_tool(
        "compare", tmp_path / "before-result.json", tmp_path / "after-result.json",
    )
    assert result.returncode == 0, result.stderr
    assert re.search(r"0\.66|0\.67|66\.|67\.", result.stdout), result.stdout
    assert re.search(r"\b2\b", result.stdout), result.stdout
    for only_before in ("TASK-003", "TASK-004", "TASK-008"):
        assert only_before in result.stdout
    for only_after in ("TASK-005", "TASK-006", "TASK-009"):
        assert only_after in result.stdout


def split_baseline_cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def test_the_recorded_baseline_holds_fifteen_classified_follow_ups_that_match_its_totals():
    """Adversarial where: the before side is a hand-classified table; fewer or
    more than 15 rows, a row with no sha or subject, a kind outside the
    paper's fixed set, a duplicated sha, or a per-kind total that disagrees
    with the rows it summarises all make the recorded baseline unusable for the
    paired after run."""
    assert BASELINE.exists(), f"{BASELINE} is missing"
    rows = []
    totals = {}
    for line in BASELINE.read_text(encoding="utf-8").splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = split_baseline_cells(line)
        kinds = [c.lower() for c in cells if c.lower() in KINDS]
        if any(SHA_TOKEN.fullmatch(c) for c in cells):
            rows.append((cells, kinds))
        elif len(kinds) == 1 and len(cells) == 2 and cells[1].isdigit():
            totals[kinds[0]] = int(cells[1])
    assert len(rows) == 15, f"{len(rows)} classification rows"
    shas = [next(c for c in cells if SHA_TOKEN.fullmatch(c)) for cells, _ in rows]
    assert len(set(shas)) == 15
    tally = {}
    for cells, kinds in rows:
        assert len(kinds) == 1, f"row needs exactly one kind from the fixed set: {cells}"
        assert len([c for c in cells if c]) >= 3, f"row needs a sha, a subject and a kind: {cells}"
        tally[kinds[0]] = tally.get(kinds[0], 0) + 1
    assert totals, "no per-kind totals recorded"
    assert totals == tally
    assert sum(totals.values()) == 15
