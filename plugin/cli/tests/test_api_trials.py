"""Tests for `compassapi.trials`: keep a trial of a project's own tasks and
compare its runs. Every result is invented, its reading built with the reading
module's own classes; projects, Compass home and worktrees are temporary
folders.

Adversarial themes: a slot that is skipped or repeated, a list of tasks that
changes after a result exists, a comparison that reads a half-finished task or a
rejected run as a result, a chance or verdict computed with the wrong middle,
sign or boundary, and a comparison that carries text a person typed."""

import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from compassapi import parts, privacy, readings, tokens, trials  # noqa: E402

BASE = "ba5e" * 10
START = "0123456789abcdef0123456789abcdef01234567"
PERSON = "invented-person-7421"
EMAIL = "jordan.invented@somecorp-invented.io"  # privacy: fixture
SESSION_ID = "0f8e7d6c-1234-4abc-9def-0123456789ab"
HOME_PATHS = ("C:\\Users\\" + PERSON + "\\notes\\task.md",
              "/home/" + PERSON + "/notes/task.md")
SONNET = "claude-sonnet-5-5"
UNPRICED = "claude-haiku-9-9"
SLOTS = ("with-1", "with-2", "without-1")


@pytest.fixture(autouse=True)
def compass_home(tmp_path, monkeypatch):
    home = tmp_path / "compass-home"
    monkeypatch.setenv("COMPASS_HOME", str(home))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return home


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / ".compass").mkdir(parents=True)
    (root / ".compass" / "index.md").write_text("map\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    return root


# ----- invented readings and results

def request(cost, total, model=SONNET):
    """A request of exactly `total` tokens, every kind present, the 1-hour
    cache writes among them."""
    assert total > 400
    return tokens.Request(
        timestamp=datetime(2026, 12, 1, 12, tzinfo=timezone.utc), model=model,
        kind=tokens.MAIN, agent_type=None, input_tokens=100, output_tokens=50,
        cache_read_tokens=total - 400, cache_write_tokens=100,
        cache_write_1h_tokens=150, cost_usd=cost)


def reading(cost=10.0, total=1000, *, compass=True, unpriced=False,
            partly_unpriced=False):
    """`Reading.as_dict()` of one run. With `compass`, the output tokens are
    Compass text, so its share of cost differs from its share of tokens."""
    requests = [request(None if unpriced else cost, total,
                        UNPRICED if unpriced else SONNET)]
    if partly_unpriced:
        requests.append(request(None, 500, UNPRICED))
    found = tokens.Reading(requests=requests)
    if unpriced or partly_unpriced:
        found.unpriced_models = [UNPRICED]
    for one in requests:
        other = [one.input_tokens, one.output_tokens, one.cache_read_tokens,
                 one.cache_write_tokens + one.cache_write_1h_tokens]
        shares = {}
        if compass:
            shares[parts.Label(parts.GROUP_COMPASS, "rules")] = [
                0, one.output_tokens, 0, 0]
            other[1] = 0
        shares[parts.Label(parts.GROUP_OTHER, "conversation")] = other
        found.add_shares(one, shares)
    return found.as_dict()


def outcome(passed=True):
    return {"exit": 0 if passed else 1, "passed": 3 if passed else 2,
            "failed": 0 if passed else 1, "timed_out": False}


def result(cost=10.0, total=1000, *, passed=True, arm_check="ok",
           compass_changed=False, tests=None, read=None, name="run"):
    return {"tests": tests if tests is not None else outcome(passed),
            "reading": read if read is not None else reading(cost, total),
            "arm_check": arm_check, "compass_changed": compass_changed,
            "patch": name + ".patch", "output": name + ".tests.txt",
            "removed": True}


# ----- driving a trial

def name_of(run):
    return "t%d-%s-a%d" % (run["task"], run["slot"], run["attempt"])


def trial_with(project, tasks, label="first trial"):
    trial_id = trials.new(project, label)
    for number in range(1, tasks + 1):
        trials.add_task(project, trial_id, "task %d" % number,
                        "do thing %d" % number, "python -m pytest -v", START)
    return trial_id


def start_next(project, trial_id):
    run = trials.next_run(trials.load(project, trial_id))
    assert run is not None, "no run left"
    trials.open_run(project, trial_id, run,
                    trials.folder(project, trial_id) / "runs" / name_of(run),
                    BASE)
    return run


def play(project, trial_id, results):
    """Record runs in the trial's own order, `results[(task, slot)]` for each,
    up to the first run that has none."""
    while True:
        run = trials.next_run(trials.load(project, trial_id))
        if run is None or (run["task"], run["slot"]) not in results:
            return
        start_next(project, trial_id)
        trials.record_run(project, trial_id, results[(run["task"], run["slot"])])


def compared(project, costs, passes=None, label="first trial"):
    """A trial of `len(costs)` tasks, compared. `costs[i]` is the cost of the
    three slots of task i+1; None leaves that slot unrecorded (only trailing
    tasks of a slot can be left, the order being slot by slot)."""
    passes = passes or [(True, True, True)] * len(costs)
    trial_id = trial_with(project, len(costs), label)
    results = {}
    for task, (row, passed) in enumerate(zip(costs, passes), 1):
        for slot, cost, ok in zip(SLOTS, row, passed):
            if cost is not None:
                results[(task, slot)] = result(cost, passed=ok)
    play(project, trial_id, results)
    return trials.compare(trials.load(project, trial_id))


def from_ratios(chance, change):
    """Costs of one task with `with-2 / with-1 == chance` and
    `with-1 / without-1 == change`."""
    return (100.0, 100.0 * chance, 100.0 / change)


def trial_file(project, trial_id):
    return trials.folder(project, trial_id) / "trial.json"


def leaves(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(key)
            yield from leaves(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from leaves(item)
    else:
        yield value


def count(value):
    return len(value) if isinstance(value, list) else value


def snapshot_tree(root):
    return {p.relative_to(root).as_posix():
            p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}


# ----- storage

def test_a_new_trial_and_its_task_load_back_key_by_key(project, compass_home):
    """Adversarial where: a prompt with newlines, quotes and non-ASCII text is
    altered, the folder is not under Compass home, or the id is local time
    instead of UTC."""
    prompt = "Fix \"the\" bug\nin caf\u00e9.py \u2713\n\n  keep the indent  "
    command = "python -m pytest -v -k \"a and not b\" 'x y'"
    before = datetime.now(timezone.utc).replace(microsecond=0)
    trial_id = trials.new(project, "x" * 80)
    after = datetime.now(timezone.utc)

    assert re.fullmatch(r"\d{8}-\d{6}(-\d+)?", trial_id)
    made = datetime.strptime(trial_id[:15], "%Y%m%d-%H%M%S").replace(
        tzinfo=timezone.utc)
    assert before <= made <= after
    found = trials.folder(project, trial_id)
    assert found.parent.parent == compass_home / "token-trials"
    assert found.name == trial_id and (found / "trial.json").is_file()
    assert re.fullmatch(r"proj-[0-9a-f]{12}", found.parent.name)

    assert trials.add_task(project, trial_id, "y" * 40, prompt, command,
                           START) == 1
    assert trials.add_task(project, trial_id, "second", "p", "t", START) == 2

    for loaded in (trials.load(project, trial_id), trials.load(project),
                   trials.load(project, "latest")):
        assert loaded["schema"] == 1
        assert loaded["id"] == trial_id
        assert loaded["label"] == "x" * 80
        assert len(loaded["tasks"]) == 2
        first = loaded["tasks"][0]
        assert (first["label"], first["prompt"], first["test"],
                first["start"]) == ("y" * 40, prompt, command, START)
    stored = json.loads(trial_file(project, trial_id).read_text("utf-8"))
    assert (stored["schema"], stored["id"]) == (1, trial_id)
    unlabelled = trials.new(project)
    assert trials.load(project, unlabelled)["label"] is None


def test_the_project_folder_name_is_short_and_tells_whole_paths_apart(
        tmp_path):
    """Adversarial where: the name grows with the project's path, so git
    refuses a run folder below it, or two projects whose folders share a name
    share their trials."""
    names = []
    for parent in ("one", "two"):
        root = tmp_path / parent / ("a very long project name \u00e9 " + "x" * 40)
        (root / ".compass").mkdir(parents=True)
        names.append(trials.folder(root, "20990101-000000").parent.name)
    assert names[0] != names[1]
    for name in names:
        assert re.fullmatch(r"a-very-long-[0-9a-f]{12}", name), name


@pytest.mark.parametrize("label", [
    pytest.param("x" * 81, id="81-characters"),
    pytest.param("caf\u00e9", id="one-non-ascii-character"),
    pytest.param("two\nlines", id="newline"),
    pytest.param("del\x7f", id="delete-character"),
])
def test_a_trial_label_out_of_rule_is_refused_and_makes_no_trial(
        project, label):
    """Adversarial where: the trial folder is made before the label is
    checked, or a control character passes as ASCII."""
    with pytest.raises(readings.ReadingError):
        trials.new(project, label)
    assert trials.listing(project) == []


@pytest.mark.parametrize("label, start", [
    pytest.param("x" * 41, START, id="label-41-characters"),
    pytest.param("caf\u00e9", START, id="label-non-ascii"),
    pytest.param("a\tb", START, id="label-tab"),
    pytest.param("ok", "HEAD", id="start-a-ref-name"),
    pytest.param("ok", START[:7], id="start-short-hash"),
    pytest.param("ok", START[:39], id="start-39-characters"),
    pytest.param("ok", START + "8", id="start-41-characters"),
    pytest.param("ok", "g" + START[1:], id="start-one-non-hex-character"),
    pytest.param("ok", "", id="start-empty"),
])
def test_a_task_out_of_rule_is_refused_and_the_list_is_unchanged(
        project, label, start):
    """Adversarial where: a moving ref or a short hash is stored as the start
    commit, so two runs of a task can begin from different code, or a refused
    task is written anyway."""
    trial_id = trial_with(project, 1)
    before = trial_file(project, trial_id).read_bytes()
    with pytest.raises(trials.TrialError):
        trials.add_task(project, trial_id, label, "p", "t", start)
    assert trial_file(project, trial_id).read_bytes() == before


def test_trials_made_in_one_second_get_numbered_ids(project):
    """Adversarial where: the second trial of a second overwrites the first."""
    for _ in range(5):
        time.sleep(1.01 - time.time() % 1)
        made = [trials.new(project, "n%d" % i) for i in range(3)]
        if len({one[:15] for one in made}) == 1:
            break
    stamp = made[0][:15]
    assert made == [stamp, stamp + "-2", stamp + "-3"]
    assert [trials.load(project, one)["label"] for one in made] == [
        "n0", "n1", "n2"]


def test_latest_is_the_newest_by_number_not_by_spelling(project):
    """Adversarial where: ids are compared as strings, so `-9` reads as newer
    than `-10` and every action goes to the wrong trial."""
    first = trials.new(project, "seed")
    seed = json.loads(trial_file(project, first).read_text("utf-8"))
    for made in ("20990101-000000-9", "20990101-000000-10",
                 "20990101-000000-2", "20990101-000000"):
        target = trials.folder(project, made)
        target.mkdir(parents=True)
        (target / "trial.json").write_text(
            json.dumps(dict(seed, id=made, label=made)), encoding="utf-8")
    assert trials.load(project)["id"] == "20990101-000000-10"


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
         *args], cwd=cwd, check=True, capture_output=True, timeout=60)


@pytest.mark.parametrize("vault_tracked", [
    pytest.param(False, id="worktree-without-a-vault"),
    pytest.param(True, id="worktree-with-its-own-vault"),
])
def test_a_subfolder_and_a_linked_worktree_find_the_same_trial(
        project, tmp_path, vault_tracked):
    """Adversarial where: the project key comes from the folder asked about, so
    `done` run from a subfolder or a worktree finds no trial."""
    git(project, "init", "-q")
    git(project, "add", "src/a.py")
    if vault_tracked:
        git(project, "add", ".compass/index.md")
    git(project, "commit", "-qm", "one")
    linked = tmp_path / "linked"
    git(project, "worktree", "add", "-q", "--detach", str(linked))
    assert (linked / ".compass").exists() == vault_tracked
    trial_id = trial_with(project, 1)

    places = [project / "src", linked]
    if vault_tracked:
        places.append(linked / "src")
    for where in places:
        assert trials.load(where)["id"] == trial_id, where
        assert trials.folder(where, trial_id) == trials.folder(project, trial_id)
    other = tmp_path / "other"
    (other / ".compass").mkdir(parents=True)
    assert trials.listing(other) == []
    with pytest.raises(trials.TrialError):
        trials.load(other)


def test_every_operation_starts_no_process_and_writes_only_in_compass_home(
        project, monkeypatch):
    """Adversarial where: the module asks git about the project, or keeps a
    file in the person's working tree."""
    before = snapshot_tree(project)

    def refuse(*args, **kwargs):
        raise AssertionError("the trials module started a process")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(os, "system", refuse)
    trial_id = trial_with(project, 1)
    start_next(project, trial_id)
    trials.drop_run(project, trial_id)
    play(project, trial_id, {(1, "with-1"): result()})
    trials.leave(project, trial_id, project.parent / "stuck")
    trials.left(trials.load(project, trial_id))
    trials.compare(trials.load(project, trial_id))
    trials.listing(project)
    assert snapshot_tree(project) == before


def test_a_write_that_cannot_be_renamed_leaves_the_trial_as_it_was(
        project, monkeypatch):
    """Adversarial where: `trial.json` is written in place, so a write that
    stops half way loses every recorded result."""
    trial_id = trial_with(project, 1)
    before = trial_file(project, trial_id).read_bytes()

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    monkeypatch.setattr(os, "rename", fail)
    with pytest.raises((OSError, trials.TrialError)):
        trials.add_task(project, trial_id, "two", "p", "t", START)
    assert trial_file(project, trial_id).read_bytes() == before


@pytest.mark.parametrize("content", [
    pytest.param(b'{"schema": 1, "id": "', id="cut-off"),
    pytest.param(b"\xff\xfe\x00garbage", id="not-utf-8"),
    pytest.param(b"[1, 2]", id="a-list"),
])
def test_a_damaged_file_lists_as_damaged_beside_the_good_ones(project, content):
    """Adversarial where: one bad file makes the whole listing raise, or it is
    left out so the person never learns of it."""
    good = trials.new(project, "good")
    bad = trials.new(project, "bad")
    trial_file(project, bad).write_bytes(content)

    rows = {row["id"]: row for row in trials.listing(project)}

    assert set(rows) == {good, bad}
    assert rows[bad]["damaged"] and not rows[good]["damaged"]
    with pytest.raises(trials.TrialError):
        trials.load(project, bad)


def test_a_higher_schema_is_refused_by_name_and_never_rewritten(project):
    """Adversarial where: a trial written by a newer Compass is read as schema
    1 and saved back, losing what the newer one wrote."""
    trial_id = trial_with(project, 1)
    data = json.loads(trial_file(project, trial_id).read_text("utf-8"))
    data.update(schema=4242, extra="from a newer Compass")
    trial_file(project, trial_id).write_text(json.dumps(data), "utf-8")
    before = trial_file(project, trial_id).read_bytes()

    with pytest.raises(trials.TrialError, match="4242"):
        trials.load(project, trial_id)
    with pytest.raises(trials.TrialError, match="4242"):
        trials.add_task(project, trial_id, "two", "p", "t", START)
    assert [row["id"] for row in trials.listing(project)] == [trial_id]
    assert trial_file(project, trial_id).read_bytes() == before


@pytest.mark.parametrize("asked", ["latest", "20990101-000000", "../nothing"])
def test_loading_a_trial_that_is_not_there_is_refused(project, asked):
    """Adversarial where: a missing trial surfaces as a bare file error or an
    index error that the command cannot print as a reason."""
    with pytest.raises(trials.TrialError):
        trials.load(project, asked)


# ----- the order of runs

def test_runs_come_slot_by_slot_over_the_whole_list(project):
    """Adversarial where: the runs go task by task, so the run without Compass
    of the first task comes before the runs with Compass of the others."""
    trial_id = trials.new(project)
    assert trials.next_run(trials.load(project, trial_id)) is None
    for number in (1, 2, 3):
        trials.add_task(project, trial_id, "t%d" % number, "p", "t", START)
    seen = []
    while True:
        run = trials.next_run(trials.load(project, trial_id))
        if run is None:
            break
        assert len(seen) < 9, "more runs than three per task"
        start_next(project, trial_id)
        assert trials.next_run(trials.load(project, trial_id)) == run
        seen.append(run)
        trials.record_run(project, trial_id, result())

    assert seen == [
        {"task": task, "slot": slot, "arm": arm, "attempt": 1}
        for slot, arm in (("with-1", "with"), ("with-2", "with"),
                          ("without-1", "without"))
        for task in (1, 2, 3)]


@pytest.mark.parametrize("endings", [
    pytest.param(["drop"], id="dropped"),
    pytest.param(["Compass text in a run without Compass"],
                 id="rejected-compass-text"),
    pytest.param(["no Compass text in a run with Compass"],
                 id="rejected-no-compass-text"),
    pytest.param(["drop", "no Compass text in a run with Compass", "drop"],
                 id="dropped-rejected-dropped"),
])
def test_a_dropped_or_rejected_run_gives_its_slot_again(project, endings):
    """Adversarial where: the slot is skipped, the next attempt reuses the old
    name (and so the old session folder), the attempt count is shared between
    slots, or a rejected result counts as recorded."""
    trial_id = trial_with(project, 2)
    names = []
    for number, ending in enumerate(endings, 1):
        run = start_next(project, trial_id)
        assert (run["task"], run["slot"], run["attempt"]) == (1, "with-1",
                                                              number)
        names.append(name_of(run))
        if ending == "drop":
            trials.drop_run(project, trial_id)
        else:
            trials.record_run(project, trial_id, result(
                arm_check=ending, name=name_of(run)))

    trial = trials.load(project, trial_id)
    rejected = [ending for ending in endings if ending != "drop"]
    assert len(trial.get("rejected", [])) == len(rejected)
    for kept, reason in zip(trial.get("rejected", []), rejected):
        assert reason in json.dumps(kept)
    assert trials.compare(trial)["runs_done"] == 0
    again = start_next(project, trial_id)
    assert again["attempt"] == len(endings) + 1
    assert name_of(again) not in names
    trials.record_run(project, trial_id, result())
    following = trials.next_run(trials.load(project, trial_id))
    assert following == {"task": 2, "slot": "with-1", "arm": "with",
                         "attempt": 1}


@pytest.mark.parametrize("ending", ["open", "recorded", "rejected", "dropped"])
def test_a_task_cannot_be_added_once_any_run_has_started(project, ending):
    """Adversarial where: only recorded results close the list, so a task is
    added after a run was tried and the order of the runs shifts."""
    trial_id = trial_with(project, 1)
    start_next(project, trial_id)
    if ending == "recorded":
        trials.record_run(project, trial_id, result())
    elif ending == "rejected":
        trials.record_run(project, trial_id, result(arm_check="bad"))
    elif ending == "dropped":
        trials.drop_run(project, trial_id)

    with pytest.raises(trials.TrialError):
        trials.add_task(project, trial_id, "late", "p", "t", START)
    assert len(trials.load(project, trial_id)["tasks"]) == 1


def test_a_result_with_no_open_run_is_refused(project):
    """Adversarial where: a second `done` records the same result against the
    next slot, which was never run."""
    trial_id = trial_with(project, 1)
    with pytest.raises(trials.TrialError):
        trials.record_run(project, trial_id, result())
    start_next(project, trial_id)
    trials.record_run(project, trial_id, result())
    with pytest.raises(trials.TrialError):
        trials.record_run(project, trial_id, result())
    assert trials.compare(trials.load(project, trial_id))["runs_done"] == 1


def test_the_open_run_keeps_its_folder_and_base_commit(project):
    """Adversarial where: a Path given as the folder cannot be written as JSON,
    or the folder or base is not kept and `done` cannot find the run."""
    trial_id = trial_with(project, 1)
    run = start_next(project, trial_id)
    folder = trials.folder(project, trial_id) / "runs" / name_of(run)
    kept = list(leaves(trials.load(project, trial_id)))
    assert str(folder) in kept or folder.as_posix() in kept
    assert BASE in kept


def test_folders_left_behind_are_kept_until_asked_for(project):
    """Adversarial where: a second folder that could not be removed replaces
    the first, which then stays on disk for good."""
    trial_id = trial_with(project, 1)
    assert list(trials.left(trials.load(project, trial_id))) == []
    stuck = [trials.folder(project, trial_id) / "runs" / name
             for name in ("t1-with-1-a1", "t1-with-1-a2")]
    for folder in stuck:
        trials.leave(project, trial_id, folder)
    found = trials.left(trials.load(project, trial_id))
    assert sorted(Path(one) for one in found) == stuck


# ----- the comparison

def test_the_comparison_reports_each_recorded_run_of_each_task(project):
    """Adversarial where: the 1-hour cache writes are left out of the tokens,
    the share of tokens is given for the share of cost, a ratio is computed
    before both its runs exist, or an unrecorded slot reads as a zero run."""
    trial_id = trial_with(project, 2, "my label")
    reads = {(1, "with-1"): reading(10.0, 1000),
             (2, "with-1"): reading(20.0, 2000),
             (1, "with-2"): reading(12.0, 1300),
             (2, "with-2"): reading(30.0, 2100),
             (1, "without-1"): reading(5.0, 800, compass=False)}
    results = {key: result(read=read, passed=key != (1, "with-2"))
               for key, read in reads.items()}
    play(project, trial_id, results)

    found = trials.compare(trials.load(project, trial_id))

    assert (found["kind"], found["schema"], found["id"], found["label"],
            found["measure"]) == ("trial", 1, trial_id, "my label", "cost")
    assert (found["runs_done"], found["runs_needed"]) == (5, 6)
    assert count(found["tasks"]) == 2
    assert count(found["rejected"]) == 0
    first, second = found["per_task"]
    assert (first["task"], first["label"], first["complete"]) == (
        1, "task 1", True)
    assert (second["task"], second["label"], second["complete"]) == (
        2, "task 2", False)
    for (task, slot), read in reads.items():
        entry = found["per_task"][task - 1]["runs"][slot]
        share = read["by_group"][parts.GROUP_COMPASS]
        total = {(1, "with-1"): 1000, (2, "with-1"): 2000,
                 (1, "with-2"): 1300, (2, "with-2"): 2100,
                 (1, "without-1"): 800}[(task, slot)]
        assert entry["tokens"] == total, (task, slot)
        assert entry["cost_usd"] == pytest.approx(read["cost_usd"])
        assert entry["requests"] == 1
        assert entry["compass_share"] == pytest.approx(share["cost_share"])
        assert entry["tests"] == results[(task, slot)]["tests"]
        assert entry["passed"] is ((task, slot) != (1, "with-2"))
    with_compass = reads[(1, "with-1")]["by_group"][parts.GROUP_COMPASS]
    assert with_compass["cost_share"] != pytest.approx(
        with_compass["token_share"])
    assert second["runs"].get("without-1") is None
    assert first["chance_ratio"] == pytest.approx(1.2)
    assert first["compass_ratio"] == pytest.approx(2.0)
    assert second["chance_ratio"] == pytest.approx(1.5)
    assert second["compass_ratio"] is None
    json.dumps(found, allow_nan=False)


def test_a_trial_with_no_recorded_run_compares_without_failing(project):
    """Adversarial where: the middle of an empty list or a ratio over nothing
    raises, so `show` fails on a trial just made."""
    trial_id = trial_with(project, 2)
    start_next(project, trial_id)

    found = trials.compare(trials.load(project, trial_id))

    assert (found["runs_done"], found["runs_needed"]) == (0, 6)
    assert found["measure"] == "cost"
    assert found["verdicts"] == {"cost": "too few tasks",
                                 "tests": "too few tasks"}
    assert found["change"]["p"] is None
    assert [e["complete"] for e in found["per_task"]] == [False, False]
    assert [e["chance_ratio"] for e in found["per_task"]] == [None, None]
    json.dumps(found, allow_nan=False)


@pytest.mark.parametrize("tests, passed", [
    pytest.param({"exit": 0, "passed": None, "failed": None,
                  "timed_out": False}, True, id="exit-0-no-counts"),
    pytest.param({"exit": 1, "passed": 4, "failed": 0, "timed_out": False},
                 False, id="exit-1-with-no-failed-line"),
    pytest.param({"exit": 2, "passed": None, "failed": None,
                  "timed_out": False}, False, id="exit-2"),
    pytest.param({"exit": None, "passed": None, "failed": None,
                  "timed_out": True}, False, id="timed-out-no-exit"),
    pytest.param({"exit": 0, "passed": None, "failed": None,
                  "timed_out": True}, False, id="timed-out-exit-0"),
])
def test_a_run_passes_by_the_exit_code_of_the_test_command(
        project, tests, passed):
    """Adversarial where: the counts decide in place of the exit code, or a
    test command stopped at its time limit reads as passing."""
    trial_id = trial_with(project, 1)
    play(project, trial_id, {(1, "with-1"): result(tests=tests)})
    found = trials.compare(trials.load(project, trial_id))
    assert found["per_task"][0]["runs"]["with-1"]["passed"] is passed


# with-1, with-2, without-1 of one task in cost and in tokens
MEASURE_ROW = {"with-1": (10.0, 1000), "with-2": (12.0, 1300),
               "without-1": (5.0, 800)}


@pytest.mark.parametrize("where, how", [
    pytest.param((1, "with-1"), "unpriced", id="first-run"),
    pytest.param((5, "without-1"), "unpriced", id="last-run"),
    pytest.param((3, "with-2"), "partly_unpriced", id="one-request-of-two"),
    pytest.param((6, "with-2"), "unpriced", id="run-of-an-incomplete-task"),
])
def test_one_model_with_no_price_moves_the_whole_trial_to_tokens(
        project, where, how):
    """Adversarial where: the measure switches only when a run has no cost at
    all, or only for the task holding it, so a partial cost is compared as if
    it were whole."""
    trial_id = trial_with(project, 6)
    results = {}
    for task in range(1, 7):
        for slot, (cost, total) in MEASURE_ROW.items():
            if (task, slot) == (6, "without-1"):
                continue
            extra = {how: True} if (task, slot) == where else {}
            results[(task, slot)] = result(read=reading(cost, total, **extra))
    play(project, trial_id, results)

    found = trials.compare(trials.load(project, trial_id))

    assert found["measure"] == "tokens"
    assert found["chance"]["percent"] == pytest.approx(30, abs=1e-3)
    assert found["change"]["percent"] == pytest.approx(25, abs=1e-3)
    assert any("no price" in w.lower() for w in found["warnings"])
    run = found["per_task"][1]["runs"]["with-1"]
    share = results[(2, "with-1")]["reading"]["by_group"]
    assert run["compass_share"] == pytest.approx(
        share[parts.GROUP_COMPASS]["token_share"])


def test_a_rejected_run_with_no_price_leaves_the_measure_at_cost(project):
    """Adversarial where: rejected results are read as recorded runs, for the
    measure or for the figures."""
    trial_id = trial_with(project, 1)
    start_next(project, trial_id)
    trials.record_run(project, trial_id, result(
        read=reading(999.0, 9000, unpriced=True), arm_check="bad",
        compass_changed=False))
    play(project, trial_id, {(1, "with-1"): result(10.0)})

    found = trials.compare(trials.load(project, trial_id))

    assert found["measure"] == "cost"
    assert found["runs_done"] == 1
    assert count(found["rejected"]) == 1
    assert found["per_task"][0]["runs"]["with-1"]["cost_usd"] == pytest.approx(10)
    assert not any("no price" in w.lower() for w in found["warnings"])


@pytest.mark.parametrize("costs, chance, change", [
    pytest.param([(10, 12, 5)] * 5, 20, 100, id="repeat-dearer"),
    pytest.param([(12, 10, 5)] * 5, 20, 140, id="repeat-cheaper-same-size"),
    pytest.param([(5, 5, 10)] * 5, 0, -50, id="compass-cheaper-is-negative"),
    pytest.param([from_ratios(c, 1) for c in (2, 0.5, 2, 0.5, 1)], 100, 0,
                 id="halving-and-doubling-are-one-size"),
    pytest.param([from_ratios(c, k) for c, k in zip(
        (1, 1, 1.1, 5, 5), (0.5, 0.5, 0.5, 4, 4))], 10, -50,
        id="the-median-not-the-mean"),
    pytest.param([from_ratios(c, k) for c, k in zip(
        (1, 1, 1.2, 1.8, 3, 3), (1, 1, 2, 8, 9, 9))],
        100 * (math.sqrt(1.2 * 1.8) - 1), 300,
        id="even-count-middle-of-the-logs"),
])
def test_the_chance_change_and_compass_change_percents(
        project, costs, chance, change):
    """Adversarial where: signed logs cancel in the chance change, a mean or
    one middle value stands for the median, the Compass change loses its sign,
    or a percent is given as a fraction."""
    found = compared(project, costs)
    assert found["chance"]["percent"] == pytest.approx(chance, abs=1e-3)
    assert found["change"]["percent"] == pytest.approx(change, abs=1e-3)


def test_an_incomplete_task_counts_in_neither_change(project):
    """Adversarial where: the chance change or the flips take every task with
    two runs with Compass, complete or not."""
    costs = [(10, 12, 5)] * 5 + [(10, 1000, None)] * 6
    passes = [(True, True, True)] * 5 + [(True, False, True)] * 6

    found = compared(project, costs, passes)

    assert found["chance"]["percent"] == pytest.approx(20, abs=1e-3)
    assert found["chance"]["flips"] == 0
    assert found["change"]["percent"] == pytest.approx(100, abs=1e-3)
    assert found["verdicts"]["cost"] == "Compass costs more"


MORE, LESS, INSIDE = ("Compass costs more", "Compass costs less",
                      "inside the chance change")


@pytest.mark.parametrize("costs, verdict", [
    pytest.param([(10, 12, 5)] * 5, MORE, id="dearer-than-chance"),
    pytest.param([(5, 6, 10)] * 5, LESS, id="cheaper-than-chance"),
    pytest.param([(12, 10, 10)] * 5, INSIDE, id="dearer-by-exactly-chance"),
    pytest.param([(10, 12, 12)] * 5, INSIDE, id="cheaper-by-exactly-chance"),
    pytest.param([(110, 100, 100)] * 5, INSIDE,
                 id="same-size-one-float-step-apart"),
    pytest.param([(13, 10, 10)] * 5, INSIDE,
                 id="same-size-rounded-upward"),
    pytest.param([(110, 100, 99.99)] * 5, MORE, id="just-past-chance"),
    pytest.param([(10, 10, 10)] * 5, INSIDE, id="no-change-and-no-chance"),
    pytest.param([(10, 10, 9.99)] * 5, MORE, id="any-change-over-no-chance"),
    pytest.param([from_ratios(1.2, k) for k in (2, 2, 1, 0.5, 0.5)], INSIDE,
                 id="large-changes-both-ways"),
])
def test_the_cost_verdict_needs_a_change_larger_than_chance(
        project, costs, verdict):
    """Adversarial where: an equal size one float step apart reads as larger,
    or the middle of the sizes stands for the size of the middle change."""
    assert compared(project, costs)["verdicts"]["cost"] == verdict


def test_four_complete_tasks_give_no_verdict_and_a_fifth_does(project):
    """Adversarial where: the threshold counts tasks listed instead of tasks
    complete, or is off by one."""
    costs = [(10, 12, 5)] * 4 + [(10, 12, None)]
    passes = [(True, True, False)] * 5

    found = compared(project, costs, passes)

    assert found["verdicts"] == {"cost": "too few tasks",
                                 "tests": "too few tasks"}
    trial_id = found["id"]
    play(project, trial_id, {(5, "without-1"): result(5.0, passed=False)})
    whole = trials.compare(trials.load(project, trial_id))
    assert whole["verdicts"]["cost"] == "Compass costs more"
    assert whole["verdicts"]["tests"] != "too few tasks"


# pass or fail of with-1, with-2, without-1
ONLY_WITH = (True, True, False)
ONLY_WITHOUT = (False, False, True)
BOTH = (True, True, True)
FLIPPED_ONLY_WITH = (True, False, False)
FLIPPED_SAME = (True, False, True)


@pytest.mark.parametrize("tasks, with_only, without_only, flips, p, verdict", [
    pytest.param([ONLY_WITH] * 6, 6, 0, 0, 0.03125, "Compass passes more",
                 id="six-to-none"),
    pytest.param([ONLY_WITHOUT] * 6, 0, 6, 0, 0.03125, "Compass passes fewer",
                 id="none-to-six"),
    pytest.param([ONLY_WITH] * 5, 5, 0, 0, 0.0625, "no result",
                 id="five-to-none"),
    pytest.param([ONLY_WITH] * 3 + [ONLY_WITHOUT] * 3, 3, 3, 0, 1.0,
                 "no result", id="three-to-three"),
    pytest.param([ONLY_WITH] * 8 + [ONLY_WITHOUT], 8, 1, 0, 0.0390625,
                 "Compass passes more", id="eight-to-one"),
    pytest.param([ONLY_WITH] * 6 + [ONLY_WITHOUT], 6, 1, 0, 0.125,
                 "no result", id="six-to-one"),
    pytest.param([FLIPPED_ONLY_WITH] * 6, 6, 0, 6, 0.03125, "no result",
                 id="split-equal-to-flips"),
    pytest.param([FLIPPED_ONLY_WITH] * 5 + [ONLY_WITH], 6, 0, 5, 0.03125,
                 "Compass passes more", id="split-one-past-flips"),
    pytest.param([ONLY_WITH] * 6 + [FLIPPED_SAME] * 6, 6, 0, 6, 0.03125,
                 "no result", id="flips-on-other-tasks"),
    pytest.param([ONLY_WITH] * 2 + [BOTH] * 3, 2, 0, 0, 0.5, "no result",
                 id="two-to-none"),
    pytest.param([BOTH] * 5, 0, 0, 0, None, "no result", id="no-split"),
])
def test_the_tests_verdict_needs_a_split_past_the_flips_and_below_chance(
        project, tasks, with_only, without_only, flips, p, verdict):
    """Adversarial where: a one-sided probability, a doubled tail above 1, a
    split equal to the flips read as larger, or the direction taken from the
    size of the split alone."""
    found = compared(project, [(10, 12, 5)] * len(tasks), tasks)
    assert (found["change"]["with_only"], found["change"]["without_only"],
            found["chance"]["flips"]) == (with_only, without_only, flips)
    if p is None:
        assert found["change"]["p"] is None
    else:
        assert found["change"]["p"] == pytest.approx(p, abs=1e-6)
    assert found["verdicts"]["tests"] == verdict


@pytest.mark.parametrize("rejected, changed", [
    pytest.param(0, False, id="clean"),
    pytest.param(2, False, id="two-rejected"),
    pytest.param(0, True, id="compass-updated"),
])
def test_the_warnings_name_what_happened_and_nothing_else(
        project, rejected, changed):
    """Adversarial where: a fixed list of warnings is printed whatever the
    runs did, or a changed Compass or a rejected run goes unsaid."""
    trial_id = trial_with(project, 1)
    for _ in range(rejected):
        start_next(project, trial_id)
        trials.record_run(project, trial_id, result(arm_check="bad"))
    play(project, trial_id, {(1, "with-1"): result(),
                             (1, "with-2"): result(compass_changed=changed),
                             (1, "without-1"): result()})

    found = trials.compare(trials.load(project, trial_id))
    text = "\n".join(found["warnings"]).lower()

    assert "came last" in text
    assert ("2 runs were rejected" in text) == (rejected == 2)
    assert ("rejected" in text) == (rejected > 0)
    assert ("updated itself" in text) == changed
    assert "no price" not in text
    assert count(found["rejected"]) == rejected


def test_the_comparison_holds_no_prompt_command_path_or_session_id(project):
    """Adversarial where: the comparison copies a task or a result whole, so a
    prompt, a test command, a saved file's name or a folder reaches the printed
    text and the page."""
    trial_id = trials.new(project, "plain words")
    prompts, commands = [], []
    for number, path in enumerate(HOME_PATHS, 1):
        prompts.append("read %s, mail %s, resume %s" % (path, EMAIL,
                                                        SESSION_ID))
        commands.append("python %s --owner %s" % (path, EMAIL))
        trials.add_task(project, trial_id, "plain task %d" % number,
                        prompts[-1], commands[-1], START)
    start_next(project, trial_id)
    trials.record_run(project, trial_id, result(
        arm_check="bad", name=PERSON + "-rejected"))
    play(project, trial_id, {
        (task, slot): result(name=PERSON + "-kept")
        for task in (1, 2) for slot in ("with-1", "with-2")})
    start_next(project, trial_id)
    trials.leave(project, trial_id, "C:\\Users\\" + PERSON + "\\stuck")

    found = trials.compare(trials.load(project, trial_id))
    text = json.dumps(found)

    said = [str(leaf) for leaf in leaves(found)]
    for secret in (*prompts, *commands, *HOME_PATHS, PERSON, EMAIL,
                   SESSION_ID, BASE, START):
        assert not any(secret in one for one in said), secret
    denylist = privacy.Denylist(patterns=(re.compile(PERSON),), skipped=0)
    assert privacy.scan_text(text, denylist=denylist, own=()) == []
