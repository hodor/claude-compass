"""Adversarial tests for conventions_measure.py: what the implementation does
with real commit-subject shapes, undecodable bytes, odd station logs, output
locations, repository shapes and damaged result files.

Every fixture repository lives under pytest's tmp_path.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "conventions_measure.py"
IDENTITY = {
    "GIT_AUTHOR_NAME": "tester", "GIT_AUTHOR_EMAIL": "tester@example.invalid",
    "GIT_COMMITTER_NAME": "tester", "GIT_COMMITTER_EMAIL": "tester@example.invalid",
}


def run_tool(*args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )


def build_plain_env():
    """The parent environment with every Python encoding override removed."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    return env


def make_repo(tmp_path, git, name, subjects=()):
    root = tmp_path / name
    root.mkdir()
    git(root, "init", "-q")
    for subject in subjects:
        git(root, "commit", "--allow-empty", "-q", "-m", subject)
    return root


def measure(repo, out_dir, *extra, env=None):
    out = out_dir / f"{Path(repo).name.replace(' ', '_')}-result.json"
    done = run_tool("measure", "--repo", repo, *extra, "--out", out, env=env)
    result = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    return done, result


def count_rows(value):
    return value if isinstance(value, int) else len(value)


def split_output_lines(done):
    return (done.stdout + done.stderr).strip().splitlines()


def hash_tree(root):
    """Hash of every file under root, the git index included."""
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.mark.parametrize("subject", [
    "TASK-3: Merge duplicate rows in the report",
    "TASK-3: docs-site generator for the API",
    "TASK-3: archive rotation for old logs",
    "TASK-3: sync the cache with the server",
])
def test_a_builder_subject_whose_description_begins_with_a_housekeeping_word_is_still_a_task(
    tmp_path, git, subject
):
    """Adversarial where: housekeeping exclusion is applied to the text after
    the task prefix as well as to the subject start; a real builder commit
    whose description merely opens with merge, docs, archive or sync
    must not vanish from the task count, or the task and its rework go
    unmeasured."""
    repo = make_repo(tmp_path, git, "payload", [subject])
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    assert count_rows(result["tasks"]) == 1, subject
    assert count_rows(result["clean"]) == 1, subject


def test_subjects_that_only_mention_a_task_are_never_counted_as_task_or_untied_commits(tmp_path, git):
    """Adversarial where: revert, tick, merge, tester and fix(...) subjects
    carry a task id but do not begin with `TASK-NNN:`; each must appear in
    neither the task list nor the untied sweep."""
    repo = make_repo(tmp_path, git, "mentions", [
        'Revert "TASK-5: add the parser"',
        "Tick TASK-5 done",
        "Merge TASK-5: the parser",
        "test(TASK-5): cover the parser",
        "fix(TASK-5): wrong boundary",
        "Fix TASK-5 boundary",
    ])
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    assert count_rows(result["tasks"]) == 0
    assert result["untied"] == []
    assert result["share"] is None


def test_task_ids_that_are_prefixes_of_each_other_keep_separate_histories(tmp_path, git):
    """Adversarial where: TASK-12 and TASK-120 share a character prefix; a
    prefix match without the colon would merge their histories and turn a
    clean TASK-120 into rework."""
    repo = make_repo(tmp_path, git, "prefixes", [
        "TASK-12: first", "TASK-120: other", "TASK-12: second",
    ])
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    assert count_rows(result["tasks"]) == 2
    assert count_rows(result["clean"]) == 1
    followups = json.dumps(result["followups"])
    assert "TASK-12: second" in followups
    assert "TASK-120" not in followups


@pytest.mark.parametrize("subject, swept", [
    ("fixture: add sample data", False),
    ("prefix the output with a tag", False),
    ("correctly handle the empty list", False),
    ("repairman visit notes", False),
    ("hotfixes for the release", False),
    ("Fix: handle the empty list", True),
    ("FIX handle the empty list", True),
    ("fix-up the lockfile", True),
    ("Hotfix: restore the build", True),
    ("Repair the index", True),
    ("Correct the typo", True),
])
def test_the_untied_sweep_matches_whole_fix_words_at_the_start_only(tmp_path, git, subject, swept):
    """Adversarial where: the sweep keys on a whole fix word opening the
    subject; a substring match would sweep fixture, prefix or correctly, while a
    case-sensitive match would miss `Fix:` and `FIX`."""
    repo = make_repo(tmp_path, git, "sweepcase", [subject])
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    assert (len(result["untied"]) == 1) is swept, subject


def test_a_fix_subject_that_names_a_task_is_in_neither_list(tmp_path, git):
    """Adversarial where: a fix commit naming a task is tied, so it stays out
    of the untied sweep, and it does not begin with the task prefix, so it
    adds no builder commit to the task either; the task stays clean."""
    repo = make_repo(tmp_path, git, "tied", ["TASK-1: add parser", "fix: TASK-1 boundary"])
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    assert result["untied"] == []
    assert count_rows(result["clean"]) == 1


def test_a_merge_commit_reusing_the_task_subject_does_not_make_the_task_rework(tmp_path, git):
    """Adversarial where: a branch commit and the --no-ff merge commit that
    lands it share the `TASK-7:` subject; the merge is not a second builder
    commit, so the task must stay clean. A default merge subject must not be
    counted either, and no commit is read twice along the two parents."""
    repo = make_repo(tmp_path, git, "merged")
    git(repo, "commit", "--allow-empty", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "feature")
    git(repo, "commit", "--allow-empty", "-q", "-m", "TASK-7: add feature")
    git(repo, "checkout", "-q", "-")
    git(repo, "commit", "--allow-empty", "-q", "-m", "side work")
    git(repo, "merge", "--no-ff", "-q", "feature", "-m", "TASK-7: add feature")
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    assert count_rows(result["tasks"]) == 1
    assert count_rows(result["clean"]) == 1, result["followups"]


def test_a_default_merge_commit_adds_no_task_commit_and_no_commit_is_read_twice(tmp_path, git):
    """Adversarial where: history with two parents reaches the branch commit
    once; counting it along both paths would turn a clean task into rework."""
    repo = make_repo(tmp_path, git, "diamond")
    git(repo, "commit", "--allow-empty", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "feature")
    git(repo, "commit", "--allow-empty", "-q", "-m", "TASK-8: add feature")
    git(repo, "checkout", "-q", "-")
    git(repo, "commit", "--allow-empty", "-q", "-m", "side work")
    git(repo, "merge", "--no-ff", "-q", "feature", "-m", "Merge branch 'feature'")
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    assert count_rows(result["tasks"]) == 1
    assert count_rows(result["clean"]) == 1


def commit_with_raw_message(repo, message_bytes):
    """Create a commit whose message holds bytes that are not UTF-8."""
    message = repo / "message.bin"
    message.write_bytes(message_bytes)
    env = {**os.environ, **IDENTITY}
    tree = subprocess.run(["git", "-C", str(repo), "mktree"], input="", capture_output=True,
                          text=True, env=env, check=True).stdout.strip()
    sha = subprocess.run(["git", "-C", str(repo), "commit-tree", tree, "-F", str(message)],
                         capture_output=True, text=True, env=env, check=True).stdout.strip()
    subprocess.run(["git", "-C", str(repo), "update-ref", "HEAD", sha], env=env, check=True)
    message.unlink()


def test_a_commit_subject_in_a_legacy_encoding_does_not_abort_the_measure(tmp_path, git):
    """Adversarial where: git prints stored message bytes as they are; one
    Latin-1 subject (`caf\\xe9`) in a long history must not turn the whole
    measure into an error exit, since the other tasks' counts are still
    readable."""
    repo = make_repo(tmp_path, git, "latin1")
    commit_with_raw_message(repo, b"TASK-1: caf\xe9 parser\n")
    done = run_tool("measure", "--repo", repo)
    assert done.returncode == 0, done.stderr
    assert "tasks: 1" in done.stdout


def test_a_rework_subject_outside_the_console_code_page_still_prints(tmp_path, git):
    """Adversarial where: follow-up subjects are printed to stdout; with the
    console code page left at its default (cp1252 on Windows), a subject holding
    characters outside it must not crash the report after the count was read."""
    repo = make_repo(tmp_path, git, "unicode", [
        "TASK-1: add 日本語 support", "TASK-1: fix 日本語 → 中文 rendering",
    ])
    done = run_tool("measure", "--repo", repo, env=build_plain_env())
    assert done.returncode == 0, done.stderr
    assert "tasks: 1" in done.stdout


def write_log(vault, text, where=(".compass/meta",)):
    for folder in where:
        target = vault / folder
        target.mkdir(parents=True, exist_ok=True)
        (target / "station-log.jsonl").write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


def measure_one_task(tmp_path, git, name, *extra):
    repo = make_repo(tmp_path, git, name, ["TASK-1: a"])
    return measure(repo, tmp_path, *extra)


def test_a_station_log_with_a_byte_order_mark_still_counts_its_first_row(tmp_path, git):
    """Adversarial where: Windows tools write logs with a UTF-8 byte order
    mark; the first row is then prefixed by U+FEFF, and a reader that does not
    strip it either rejects the whole log or silently drops that row."""
    vault = tmp_path / "vault"
    row = json.dumps({"station": "fix-cycle", "task": "TASK-1"})
    write_log(vault, b"\xef\xbb\xbf" + row.encode() + b"\n" + row.encode() + b"\n")
    done, result = measure_one_task(tmp_path, git, "bom", "--vault", vault)
    assert done.returncode == 0, done.stderr
    assert result["retries"]["TASK-1"] == 2


def test_station_rows_missing_keys_or_with_odd_values_count_nothing_and_do_not_fail(tmp_path, git):
    """Adversarial where: rows without `station`, without `task`, with a null
    or list task, or a non-string station are not fix-cycle rows for a task;
    an unhashable `task` value must not raise out of the counter."""
    vault = tmp_path / "vault"
    rows = [
        {}, {"task": "TASK-1"}, {"station": "fix-cycle"}, {"station": None, "task": "TASK-1"},
        {"station": "fix-cycle", "task": None}, {"station": "fix-cycle", "task": ["TASK-1"]},
        {"station": ["fix-cycle"], "task": "TASK-1"}, {"station": "Fix-Cycle", "task": "TASK-1"},
        {"station": "fix-cycle", "task": "TASK-1"},
    ]
    write_log(vault, "\n".join(json.dumps(r) for r in rows))
    done, result = measure_one_task(tmp_path, git, "oddrows", "--vault", vault)
    assert done.returncode == 0, done.stderr
    assert result["retries"]["TASK-1"] == 1


def test_a_station_log_with_crlf_endings_and_no_final_newline_counts_every_row(tmp_path, git):
    """Adversarial where: CRLF line ends and a last row with no newline are
    ordinary on Windows; each row must still be counted once."""
    vault = tmp_path / "vault"
    row = json.dumps({"station": "fix-cycle", "task": "TASK-1"})
    write_log(vault, (row + "\r\n" + "   \r\n" + row).encode())
    done, result = measure_one_task(tmp_path, git, "crlf", "--vault", vault)
    assert done.returncode == 0, done.stderr
    assert result["retries"]["TASK-1"] == 2


@pytest.mark.parametrize("text", [
    '{"station": "fix-cycle", "task": "TASK-1"}\n{"station": "fix-cy',
    '{"station": "fix-cycle", "task": "TASK-1"}\nnot json at all\n',
    '["fix-cycle", "TASK-1"]\n',
])
def test_a_damaged_station_log_fails_with_one_error_line_and_no_traceback(tmp_path, git, text):
    """Adversarial where: a truncated row, a non-JSON row and a non-object row
    must end the command with exit 1 and a single error line, never a
    traceback and never a silent zero."""
    vault = tmp_path / "vault"
    write_log(vault, text)
    repo = make_repo(tmp_path, git, "damaged", ["TASK-1: a"])
    done = run_tool("measure", "--repo", repo, "--vault", vault)
    assert done.returncode == 1
    assert len(split_output_lines(done)) == 1, done.stderr
    assert "Traceback" not in done.stderr


@pytest.mark.parametrize("log_folder, vault_name", [
    (".compass/meta", "root"), (".compass/meta", "compass"), ("meta", "compass"),
])
def test_the_vault_argument_may_be_the_project_root_or_the_compass_folder(
    tmp_path, git, log_folder, vault_name
):
    """Adversarial where: the log is looked up under both `<vault>/.compass/meta`
    and `<vault>/meta`; each reachable layout must be read from its own single
    copy, so a vault given as the root or as the folder reads the same rows."""
    project = tmp_path / "project"
    write_log(project, json.dumps({"station": "fix-cycle", "task": "TASK-1"}) + "\n",
              where=(log_folder,) if log_folder == ".compass/meta" else (".compass/meta",))
    vault = project if vault_name == "root" else project / ".compass"
    done, result = measure_one_task(tmp_path, git, f"vaultshape-{log_folder.replace('/', '-')}-{vault_name}",
                              "--vault", vault)
    assert done.returncode == 0, done.stderr
    assert result["retries"]["TASK-1"] == 1


def test_the_default_vault_is_the_measured_repository_itself(tmp_path, git):
    """Adversarial where: with no --vault the log is read from the measured
    repository's own `.compass/meta`; ignoring it would report zero retries
    for a repository that logged them."""
    repo = make_repo(tmp_path, git, "ownvault", ["TASK-1: a"])
    write_log(repo, json.dumps({"station": "fix-cycle", "task": "TASK-1"}) + "\n")
    done, result = measure(repo, tmp_path)
    assert done.returncode == 0, done.stderr
    assert result["retries"]["TASK-1"] == 1


@pytest.mark.parametrize("target", [
    "inside.json", "sub/inside.json", ".git/inside.json", "sub/../inside.json", ".compass/inside.json",
])
def test_an_output_path_inside_the_measured_repository_is_refused_and_nothing_is_written(
    tmp_path, git, target
):
    """Adversarial where: the counter must never write into a repository it
    measures, however the path is spelled (plain, nested, inside .git, or with
    `..` segments that resolve back inside)."""
    repo = make_repo(tmp_path, git, "guarded", ["TASK-1: a"])
    (repo / "sub").mkdir()
    (repo / ".compass").mkdir()
    before = hash_tree(repo)
    done = run_tool("measure", "--repo", repo, "--vault", repo / ".compass", "--out", repo / target)
    assert done.returncode == 1
    assert len(split_output_lines(done)) == 1
    assert hash_tree(repo) == before


def test_an_output_path_inside_a_vault_outside_the_repository_is_refused(tmp_path, git):
    """Adversarial where: the supplied vault is protected as well as the
    repository; a result written beside the station log would dirty the
    vault."""
    repo = make_repo(tmp_path, git, "vaultguard", ["TASK-1: a"])
    vault = tmp_path / "vault"
    vault.mkdir()
    done = run_tool("measure", "--repo", repo, "--vault", vault, "--out", vault / "result.json")
    assert done.returncode == 1
    assert not (vault / "result.json").exists()


def test_an_output_beside_the_repository_is_written_and_a_failed_write_leaves_no_temporary_file(tmp_path, git):
    """Adversarial where: the atomic write goes through a temporary file in
    the destination folder; a destination that is a directory, or whose
    folder is missing, must fail with one line and leave no stray file."""
    repo = make_repo(tmp_path, git, "writer", ["TASK-1: a"])
    out_dir = tmp_path / "results"
    out_dir.mkdir()
    ok = run_tool("measure", "--repo", repo, "--out", out_dir / "ok.json")
    assert ok.returncode == 0, ok.stderr
    assert json.loads((out_dir / "ok.json").read_text(encoding="utf-8"))["share"] == 1.0
    (out_dir / "as-directory").mkdir()
    for name, path in (("directory", out_dir / "as-directory"), ("missing folder", out_dir / "nope" / "x.json")):
        done = run_tool("measure", "--repo", repo, "--out", path)
        assert done.returncode == 1, name
        assert len(split_output_lines(done)) == 1, name
    assert sorted(p.name for p in out_dir.iterdir()) == ["as-directory", "ok.json"]


def test_paths_with_spaces_work_for_repository_vault_and_output(tmp_path, git):
    """Adversarial where: a repository, vault and output folder whose paths
    hold spaces must pass through the git invocation and the output guard
    unsplit."""
    repo = make_repo(tmp_path, git, "my repo", ["TASK-1: a", "TASK-1: b"])
    vault = tmp_path / "my vault"
    write_log(vault, json.dumps({"station": "fix-cycle", "task": "TASK-1"}) + "\n")
    out_dir = tmp_path / "out dir"
    out_dir.mkdir()
    done, result = measure(repo, out_dir, "--vault", vault)
    assert done.returncode == 0, done.stderr
    assert count_rows(result["tasks"]) == 1
    assert result["retries"]["TASK-1"] == 1


def test_a_subfolder_of_the_work_tree_measures_the_whole_repository(tmp_path, git):
    """Adversarial where: `--repo` naming a folder inside the work tree must
    resolve to the top level; history is per repository, not per folder."""
    repo = make_repo(tmp_path, git, "toplevel", ["TASK-1: a", "TASK-2: b"])
    (repo / "deep" / "er").mkdir(parents=True)
    done, result = measure(repo / "deep" / "er", tmp_path)
    assert done.returncode == 0, done.stderr
    assert count_rows(result["tasks"]) == 2


def test_a_bare_repository_and_a_file_path_exit_one_with_one_line(tmp_path, git):
    """Adversarial where: a bare repository has history but no work tree, and
    a file is not a folder; both must be refused with one line, not measured
    or crashed."""
    source = make_repo(tmp_path, git, "source", ["TASK-1: a"])
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    for name, path in (("bare", bare), ("file", tmp_path / "file.txt")):
        done = run_tool("measure", "--repo", path)
        assert done.returncode == 1, name
        assert len(split_output_lines(done)) == 1, name
        assert "Traceback" not in done.stderr, name


def test_a_shallow_clone_measures_only_the_commits_it_holds(tmp_path, git):
    """Adversarial where: a depth-1 clone has a grafted root commit whose
    changes are read against the empty tree; the count must cover the visible
    commit only and not fail on the missing parent."""
    source = make_repo(tmp_path, git, "deep", ["TASK-1: a", "TASK-1: b", "TASK-2: c"])
    clone = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", source.as_uri(), str(clone))
    done, result = measure(clone, tmp_path)
    assert done.returncode == 0, done.stderr
    assert count_rows(result["tasks"]) == 1
    assert count_rows(result["clean"]) == 1


def test_a_work_tree_nested_in_another_measures_its_own_history_only(tmp_path, git):
    """Adversarial where: an inner repository inside an outer work tree must
    resolve to the inner top level, so the outer repository's task commits do
    not leak into the inner count."""
    outer = make_repo(tmp_path, git, "outer", ["TASK-1: outer one", "TASK-2: outer two"])
    inner = outer / "vendor" / "inner"
    inner.mkdir(parents=True)
    git(inner, "init", "-q")
    git(inner, "commit", "--allow-empty", "-q", "-m", "TASK-9: inner only")
    done, result = measure(inner, tmp_path)
    assert done.returncode == 0, done.stderr
    assert sorted(result["tasks"]) == ["TASK-9"]


def test_measuring_leaves_index_worktree_and_refs_untouched_with_staged_and_dirty_files(tmp_path, git):
    """Adversarial where: a repository with a staged file, a dirty tracked
    file and an untracked file; any command that refreshes the index, writes
    a ref or touches the work tree would change the byte digest of the whole
    folder, `.git/index` included."""
    repo = make_repo(tmp_path, git, "dirty")
    (repo / "tracked.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "tracked.txt")
    git(repo, "commit", "-q", "-m", "TASK-1: add tracked")
    git(repo, "commit", "--allow-empty", "-q", "-m", "TASK-1: again")
    (repo / "tracked.txt").write_text("two\n", encoding="utf-8")
    (repo / "staged.txt").write_text("s\n", encoding="utf-8")
    git(repo, "add", "staged.txt")
    (repo / "untracked.txt").write_text("u\n", encoding="utf-8")
    before = hash_tree(repo)
    done = run_tool("measure", "--repo", repo)
    assert done.returncode == 0, done.stderr
    assert hash_tree(repo) == before


def write_result_file(tmp_path, name, payload):
    path = tmp_path / name
    path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
    return path


def make_commit_record(subject="TASK-1: a", sha="abc1234", change="0" * 64):
    return {"sha": sha, "subject": subject, "change": change}


def make_result(tasks):
    clean = [t for t, h in tasks.items() if len(h) == 1]
    return {"tasks": tasks, "clean": clean, "share": len(clean) / len(tasks) if tasks else None,
            "followups": {}, "untied": [], "retries": {}}


def test_compare_over_two_results_with_no_tasks_reports_unavailable_instead_of_dividing_by_zero(tmp_path, git):
    """Adversarial where: an empty history and a history with no task commit
    both give a null share; the comparison must say the difference is
    unavailable and exit 0, not raise ZeroDivisionError or print nan."""
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q")
    chores = make_repo(tmp_path, git, "chores", ["chore: tidy"])
    done_a, result_a = measure(empty, tmp_path)
    done_b, result_b = measure(chores, tmp_path)
    assert done_a.returncode == 0 and done_b.returncode == 0
    assert result_a["share"] is None and result_b["share"] is None
    done = run_tool("compare", tmp_path / "empty-result.json", tmp_path / "chores-result.json")
    assert done.returncode == 0, done.stderr
    assert "unavailable" in done.stdout
    assert "nan" not in done.stdout.lower()
    assert "Traceback" not in done.stderr


def test_compare_with_tasks_on_one_side_only_and_none_on_the_other_still_names_them(tmp_path):
    """Adversarial where: one side has no tasks at all; the tasks of the other
    side are named as one-sided and the share difference is unavailable."""
    before = write_result_file(tmp_path, "b.json", make_result({}))
    after = write_result_file(tmp_path, "a.json", make_result({"TASK-1": [make_commit_record()]}))
    done = run_tool("compare", before, after)
    assert done.returncode == 0, done.stderr
    assert "after only: TASK-1" in done.stdout
    assert "unavailable" in done.stdout


def test_compare_separates_the_all_task_difference_from_the_paired_difference(tmp_path):
    """Adversarial where: tasks present only after the first run move the
    all-task share but not the paired one; the two differences must be
    reported separately so a pool change is not read as a convention effect.
    Before: T1 rework, T2 clean (0.5). After: T1 clean, T2 clean, T3 and T4
    rework (0.5). All-task difference 0, paired difference +0.5."""
    rec = make_commit_record
    before = make_result({"TASK-1": [rec("TASK-1: a"), rec("TASK-1: b", "b1")], "TASK-2": [rec("TASK-2: c", "c1")]})
    after = make_result({
        "TASK-1": [rec("TASK-1: a")], "TASK-2": [rec("TASK-2: c", "c2")],
        "TASK-3": [rec("TASK-3: d", "d1"), rec("TASK-3: e", "d2")],
        "TASK-4": [rec("TASK-4: f", "f1"), rec("TASK-4: g", "f2")],
    })
    done = run_tool("compare", write_result_file(tmp_path, "b.json", before), write_result_file(tmp_path, "a.json", after))
    assert done.returncode == 0, done.stderr
    assert re.search(r"all tasks\): \+0\.000000", done.stdout), done.stdout
    assert re.search(r"paired clean-share difference: \+0\.500000", done.stdout), done.stdout
    assert "changed tasks: 1" in done.stdout


def test_a_paired_task_is_unchanged_when_only_commit_hashes_differ_and_changed_when_content_differs(tmp_path, git):
    """Adversarial where: the same builder commit rebuilt at another time has
    another sha but the same subject and file changes, so the task is
    unchanged; the same subject with different file content is changed."""
    def build(name, content, date):
        repo = make_repo(tmp_path, git, name)
        (repo / "f.txt").write_text(content, encoding="utf-8")
        git(repo, "add", "f.txt")
        env = {**os.environ, **IDENTITY, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "TASK-1: write f"], env=env, check=True)
        return repo
    first = build("first", "same\n", "2026-01-01T00:00:00")
    second = build("second", "same\n", "2026-06-01T00:00:00")
    third = build("third", "different\n", "2026-06-01T00:00:00")
    for repo in (first, second, third):
        assert measure(repo, tmp_path)[0].returncode == 0
    same = run_tool("compare", tmp_path / "first-result.json", tmp_path / "second-result.json")
    diff = run_tool("compare", tmp_path / "first-result.json", tmp_path / "third-result.json")
    assert "changed tasks: 0" in same.stdout, same.stdout
    assert "changed tasks: 1" in diff.stdout, diff.stdout


@pytest.mark.parametrize("name, payload", [
    ("empty file", ""),
    ("not json", "{oops"),
    ("a list", "[]"),
    ("null", "null"),
    ("missing clean", {"tasks": {}, "share": None}),
    ("tasks as a list", {"tasks": [], "clean": [], "share": None}),
    ("bad task id", {"tasks": {"task-1": [make_commit_record()]}, "clean": ["task-1"], "share": 1.0}),
    ("empty history", {"tasks": {"TASK-1": []}, "clean": [], "share": 0.0}),
    ("commit without change", {"tasks": {"TASK-1": [{"sha": "a", "subject": "TASK-1: a"}]},
                               "clean": ["TASK-1"], "share": 1.0}),
    ("commit that is a string", {"tasks": {"TASK-1": ["TASK-1: a"]}, "clean": ["TASK-1"], "share": 1.0}),
    ("clean disagrees with histories", {"tasks": {"TASK-1": [make_commit_record()]}, "clean": [], "share": 0.0}),
    ("share disagrees with histories", {"tasks": {"TASK-1": [make_commit_record()]}, "clean": ["TASK-1"], "share": 0.5}),
    ("share is a string", {"tasks": {"TASK-1": [make_commit_record()]}, "clean": ["TASK-1"], "share": "1.0"}),
])
def test_compare_refuses_a_damaged_result_file_with_one_error_line(tmp_path, name, payload):
    """Adversarial where: a result file that is empty, not JSON, the wrong
    shape, or whose recorded counts disagree with its own histories must end
    the comparison with exit 1 and one line, never a traceback and never a
    difference computed from untrusted numbers."""
    bad = write_result_file(tmp_path, "bad.json", payload)
    good = write_result_file(tmp_path, "good.json", make_result({"TASK-1": [make_commit_record()]}))
    for order in ((bad, good), (good, bad)):
        done = run_tool("compare", *order)
        assert done.returncode == 1, name
        assert len(split_output_lines(done)) == 1, f"{name}: {done.stderr}"
        assert "Traceback" not in done.stderr, name


def test_compare_refuses_a_missing_result_file_with_one_error_line(tmp_path):
    """Adversarial where: a path that does not exist is a user error to report
    in one line, not a crash."""
    good = write_result_file(tmp_path, "good.json", make_result({"TASK-1": [make_commit_record()]}))
    done = run_tool("compare", good, tmp_path / "absent.json")
    assert done.returncode == 1
    assert len(split_output_lines(done)) == 1
    assert "Traceback" not in done.stderr


def test_compare_reads_a_result_file_with_a_byte_order_mark(tmp_path):
    """Adversarial where: a result file re-saved by a Windows editor gains a
    byte order mark; refusing it as corrupt would block the paired run over
    harmless bytes."""
    payload = json.dumps(make_result({"TASK-1": [make_commit_record()]}))
    path = tmp_path / "bom.json"
    path.write_bytes(b"\xef\xbb\xbf" + payload.encode("utf-8"))
    done = run_tool("compare", path, path)
    assert done.returncode == 0, done.stderr
