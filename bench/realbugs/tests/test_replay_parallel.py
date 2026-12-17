"""Adversarial tests for replay.py's parallel batch (the replay-speed task).

The pre-build suites drive replay.py through its CLI as a subprocess; this
suite imports the module and monkeypatches the station functions, so the
scheduling itself is what holds or breaks, never a real claude session and
never a real pytest run.

Contract pinned here:

- `_run_tests` gains `-n N` exactly when test_workers is above 1; the
  default 1 runs pytest without `-n`, and the value
  travels from `run` through the station units.
- `run --jobs 1` keeps the exact sequential order: builder, tester-pre,
  builder-review, tester-post, validator, per run index.
- With jobs above 1 a checking station never starts before its run's
  builder record is appended to progress, and a no-change or not-built
  attempt's checks are recorded skipped, never run.
- Concurrent progress appends keep every line whole JSON.
- A UsageLimit in one worker returns EXIT_USAGE_LIMIT, lets the units
  already running finish and starts nothing new; any other worker error
  propagates out of `run`.
- A resumed batch with jobs above 1 skips the done keys and hands each
  check the builder record read back from progress.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

REALBUGS_DIR = Path(__file__).resolve().parent.parent
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import replay  # noqa: E402

CHECKING_STATIONS = replay.CHECKING_STATIONS
STATIONS = replay.STATIONS


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's tmpdir machinery: the
    sandbox this suite can run under denies access to pytest's own dirs.
    """
    base = Path(tempfile.gettempdir()) / "replay-parallel-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def args_for(pool, tasks, root, runs=1, jobs=1, test_workers=1):
    """One `run` argument namespace, the flags a real command line parses."""
    return argparse.Namespace(
        pool=str(pool), tasks=str(tasks), root=str(root), runs=runs, jobs=jobs,
        test_workers=test_workers, repos=None, private_root=None, claude_cmd=None,
        commands_from=None,
    )


def patch_driver(monkeypatch, rows):
    """Wire the plumbing for an in-process run: the pool rows, a no-op sweep
    and root check, resolved sources and task text, and empty progress."""
    monkeypatch.setattr(replay, "_refuse_bad_root", lambda root: None)
    monkeypatch.setattr(replay, "_sweep", lambda root: None)
    monkeypatch.setattr(replay, "_read_pool", lambda pool_path: rows)
    monkeypatch.setattr(replay, "_read_done", lambda pool_path: set())
    monkeypatch.setattr(replay, "_progress_records", lambda pool_path: [])
    monkeypatch.setattr(replay, "_resolve_source", lambda pool_path, row, bug, repos: "/tmp/fake-source")
    monkeypatch.setattr(replay, "_task_text", lambda tasks_dir, bug: "the task body")


def ok_builder_record(scratch, bug, run_index, grade="passes-hidden-test"):
    """A builder record for a graded attempt; its diff is a real file."""
    diff = scratch / ("%s-%d-attempt.diff" % (bug, run_index))
    diff.write_text("attempt for %s run %d\n" % (bug, run_index), encoding="utf-8")
    return {
        "bug": bug, "station": "builder", "run": run_index, "status": "ok",
        "attempt_grade": grade, "attempt_diff": str(diff),
    }


def test_run_tests_gains_n_only_when_test_workers_is_above_one(scratch, monkeypatch):
    """Adversarial where: the -n flag leaks into the default pytest command
    (copies without pytest-xdist would run a different command), or the flag
    never appears when workers are asked for, so the mechanical run stays
    single-threaded. One copy, one test file: test_workers=1 gives an argv
    with no -n and test_workers=4 puts -n 4 right after pytest."""
    copy = scratch / "copy"
    (copy / "tests").mkdir(parents=True)
    (copy / "tests" / "test_a.py").write_text("", encoding="utf-8")
    calls = []

    def run(argv, cwd, *, env=None, timeout=None):
        calls.append(list(argv))
        return 0, ""

    monkeypatch.setattr(replay, "_run", run)
    monkeypatch.setattr(replay, "_test_python", lambda copy: ["fake-python"])
    plain = replay._run_tests(copy, ["tests/test_a.py"])
    parallel = replay._run_tests(copy, ["tests/test_a.py"], test_workers=4)
    assert plain == {"failing": [], "run_errors": []}, plain
    assert parallel == {"failing": [], "run_errors": []}, parallel
    assert len(calls) == 2, calls
    assert calls[0] == [
        "fake-python", "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider",
        "--continue-on-collection-errors", "tests/test_a.py",
    ], calls[0]
    assert calls[1] == [
        "fake-python", "-m", "pytest", "-n", "4", "-q", "-rfE", "-p", "no:cacheprovider",
        "--continue-on-collection-errors", "tests/test_a.py",
    ], calls[1]


def test_jobs_one_keeps_the_exact_sequential_order(scratch, monkeypatch):
    """Adversarial where: the parallel scheduler runs even under jobs=1 and
    moves the tester-pre alongside the builder or reorders the checks, so
    the default batch no longer matches the sequential order the resumed
    runs and the record order were built around. One bug at two runs, the
    stations recorded: builder, tester-pre (run 1 only), review, tester-post,
    validator, per run index, nothing else, with test_workers reaching every
    station."""
    row = {"instance_id": "bug-1", "repo": "owner/name"}
    patch_driver(monkeypatch, [row])
    events = []
    seen_workers = []

    def run_builder(pool_path, row, bug, safe, task_text, run_index, *args, **kwargs):
        events.append(("builder", run_index))
        return ok_builder_record(scratch, bug, run_index)

    def run_station(pool_path, row, bug, safe, task_text, station, run_index, *args, **kwargs):
        events.append((station, run_index))
        seen_workers.append(kwargs.get("test_workers"))

    monkeypatch.setattr(replay, "_run_builder", run_builder)
    monkeypatch.setattr(replay, "_run_station", run_station)
    pool = scratch / "runs" / "pool.jsonl"
    pool.parent.mkdir()
    result = replay.run(
        args_for(pool, scratch / "tasks", scratch / "root", runs=2, jobs=1, test_workers=3)
    )
    assert result == 0, result
    expected = []
    for run_index in (1, 2):
        expected.append(("builder", run_index))
        for station in ("tester-pre", "builder-review", "tester-post", "validator"):
            if station == "tester-pre" and run_index > 1:
                continue
            expected.append((station, run_index))
    assert events == expected, events
    assert seen_workers == [3] * 7, seen_workers


def test_a_checking_station_never_starts_before_its_builder_record_is_appended(scratch, monkeypatch):
    """Adversarial where: the scheduler fires the checks off the builder
    unit's submission instead of its finished record, so a check starts
    while the builder is still running and reads a progress file the record
    is not in yet. Two bugs at one run, jobs=4, builders that pause, append
    their record and return: every check start sees its run's builder
    record already appended, every station unit runs exactly once, and
    test_workers reaches every station unit."""
    rows = [
        {"instance_id": "bug-1", "repo": "owner/one"},
        {"instance_id": "bug-2", "repo": "owner/two"},
    ]
    patch_driver(monkeypatch, rows)
    appended = []
    appended_lock = threading.Lock()
    real_append = replay._append_record

    def append_record(pool_path, record):
        with appended_lock:
            appended.append((record.get("bug"), record.get("station"), record.get("run")))
        real_append(pool_path, record)

    monkeypatch.setattr(replay, "_append_record", append_record)
    started = []
    started_lock = threading.Lock()
    seen_workers = []

    def run_builder(pool_path, row, bug, safe, task_text, run_index, *args, **kwargs):
        with started_lock:
            started.append((bug, "builder", run_index))
        time.sleep(0.2)
        record = ok_builder_record(scratch, bug, run_index)
        replay._append_record(pool_path, record)
        return record

    def run_station(pool_path, row, bug, safe, task_text, station, run_index, *args, **kwargs):
        with started_lock:
            started.append((bug, station, run_index))
            seen_workers.append(kwargs.get("test_workers"))
        if station in CHECKING_STATIONS:
            with appended_lock:
                assert (bug, "builder", run_index) in appended, (
                    "%s run %d started before its builder record was appended" % (station, run_index)
                )
        return {}

    monkeypatch.setattr(replay, "_run_builder", run_builder)
    monkeypatch.setattr(replay, "_run_station", run_station)
    pool = scratch / "runs" / "pool.jsonl"
    pool.parent.mkdir()
    result = replay.run(
        args_for(pool, scratch / "tasks", scratch / "root", runs=1, jobs=4, test_workers=2)
    )
    assert result == 0, result
    want = {(bug, station, 1) for bug in ("bug-1", "bug-2") for station in STATIONS}
    assert len(started) == len(want), started
    assert set(started) == want, started
    assert seen_workers == [2] * 8, seen_workers


def test_a_skipped_builder_grade_never_starts_its_checks(scratch, monkeypatch):
    """Adversarial where: the scheduler launches the checks whenever the
    builder unit ends, so a no-change or not-built attempt gets judged on
    the untouched files. One bug at two runs, jobs=4, one builder grading
    no-change and one not-built: every check records skipped through
    _unrun_check, no check session starts, and the one tester-pre (run 1)
    runs."""
    row = {"instance_id": "bug-1", "repo": "owner/name"}
    patch_driver(monkeypatch, [row])
    events = []
    grades = {1: "no-change", 2: "not-built"}

    def run_builder(pool_path, row, bug, safe, task_text, run_index, *args, **kwargs):
        return {
            "bug": bug, "station": "builder", "run": run_index, "status": "ok",
            "attempt_grade": grades[run_index], "attempt_diff": "",
        }

    def run_station(pool_path, row, bug, safe, task_text, station, run_index, *args, **kwargs):
        if station in CHECKING_STATIONS:
            raise AssertionError("a check ran for a skipped attempt: %s run %d" % (station, run_index))
        events.append((station, run_index, "run"))

    def unrun_check(pool_path, bug, run_index, station, status, reason=None):
        events.append((station, run_index, status))

    monkeypatch.setattr(replay, "_run_builder", run_builder)
    monkeypatch.setattr(replay, "_run_station", run_station)
    monkeypatch.setattr(replay, "_unrun_check", unrun_check)
    pool = scratch / "runs" / "pool.jsonl"
    pool.parent.mkdir()
    result = replay.run(args_for(pool, scratch / "tasks", scratch / "root", runs=2, jobs=4))
    assert result == 0, result
    skipped = sorted(
        (station, run_index) for (station, run_index, status) in events if status == "skipped"
    )
    assert skipped == [
        ("builder-review", 1), ("builder-review", 2),
        ("tester-post", 1), ("tester-post", 2),
        ("validator", 1), ("validator", 2),
    ], skipped
    tester_pres = sorted(
        (station, run_index) for (station, run_index, status) in events if status == "run"
    )
    assert tester_pres == [("tester-pre", 1)], tester_pres


def test_concurrent_progress_appends_keep_every_line_whole_json(scratch):
    """Adversarial where: two workers append at once and one line lands
    inside another, so the resume reads half a record or two fused records.
    Many threads append distinct records through the real _append_record at
    once; every resulting line parses and every record round-trips."""
    pool = scratch / "runs" / "pool.jsonl"
    pool.parent.mkdir()
    records = [
        {"bug": "bug-%d" % index, "station": "validator", "run": index, "payload": "x" * 500}
        for index in range(24)
    ]
    barrier = threading.Barrier(len(records))

    def writer(record):
        barrier.wait()
        replay._append_record(pool, record)

    threads = [threading.Thread(target=writer, args=(record,)) for record in records]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    lines = [
        line for line in (pool.parent / "progress.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    parsed = [json.loads(line) for line in lines]
    assert len(parsed) == len(records), lines
    assert sorted(item["bug"] for item in parsed) == sorted(record["bug"] for record in records)
    assert all(item["payload"] == "x" * 500 for item in parsed)


def test_a_usage_limit_stops_new_starts_and_returns_the_limit_code(scratch, monkeypatch, capsys):
    """Adversarial where: the scheduler keeps feeding units after a limit,
    burns the subscription, or swallows the limit and exits 0. Two bugs at
    one run, jobs=4: bug-1's builder hits the usage limit after a pause
    while bug-2's builder is still running and finishes after the limit.
    The batch returns EXIT_USAGE_LIMIT, the limit is reported, bug-2's
    builder is allowed to finish, and no checking station ever starts."""
    rows = [
        {"instance_id": "bug-1", "repo": "owner/one"},
        {"instance_id": "bug-2", "repo": "owner/two"},
    ]
    patch_driver(monkeypatch, rows)
    started = []
    finished = []
    lock = threading.Lock()
    release = threading.Event()

    def run_builder(pool_path, row, bug, safe, task_text, run_index, *args, **kwargs):
        with lock:
            started.append((bug, "builder", run_index))
        if bug == "bug-1":
            time.sleep(0.3)
            raise replay.UsageLimit("usage limit reached")
        assert release.wait(timeout=10), "the drain did not wait for the running builder"
        with lock:
            finished.append((bug, "builder", run_index))
        return ok_builder_record(scratch, bug, run_index)

    def run_station(pool_path, row, bug, safe, task_text, station, run_index, *args, **kwargs):
        with lock:
            started.append((bug, station, run_index))
        return {}

    monkeypatch.setattr(replay, "_run_builder", run_builder)
    monkeypatch.setattr(replay, "_run_station", run_station)
    timer = threading.Timer(2.5, release.set)
    timer.daemon = True
    timer.start()
    pool = scratch / "runs" / "pool.jsonl"
    pool.parent.mkdir()
    result = replay.run(args_for(pool, scratch / "tasks", scratch / "root", runs=1, jobs=4))
    assert result == replay.EXIT_USAGE_LIMIT, result
    assert "usage limit:" in capsys.readouterr().err
    assert sorted(finished) == [("bug-2", "builder", 1)], finished
    assert set(started) == {
        ("bug-1", "builder", 1), ("bug-1", "tester-pre", 1),
        ("bug-2", "builder", 1), ("bug-2", "tester-pre", 1),
    }, started


def test_a_parallel_resume_skips_the_done_keys_and_reads_the_builder_record_back(scratch, monkeypatch):
    """Adversarial where: a jobs>1 resume redoes the recorded stations or
    runs the checks off a fresh builder instead of the recorded attempt.
    Progress already holds bug-1's builder and tester-pre at run 1 (the
    batch died between the builder and the checks); a jobs=2 run starts no
    builder and no tester-pre and shows the three checks the recorded
    attempt's diff."""
    row = {"instance_id": "bug-1", "repo": "owner/name"}
    pool = scratch / "runs" / "pool.jsonl"
    pool.parent.mkdir()
    diff = scratch / "recorded-attempt.diff"
    diff.write_text("the recorded attempt\n", encoding="utf-8", newline="")
    builder = {
        "bug": "bug-1", "station": "builder", "run": 1, "status": "ok",
        "attempt_grade": "passes-hidden-test", "attempt_diff": str(diff),
    }
    tester_pre = {"bug": "bug-1", "station": "tester-pre", "run": 1, "status": "ok"}
    (pool.parent / "progress.jsonl").write_text(
        json.dumps(builder) + "\n" + json.dumps(tester_pre) + "\n", encoding="utf-8",
    )
    monkeypatch.setattr(replay, "_refuse_bad_root", lambda root: None)
    monkeypatch.setattr(replay, "_sweep", lambda root: None)
    monkeypatch.setattr(replay, "_read_pool", lambda pool_path: [row])
    monkeypatch.setattr(replay, "_resolve_source", lambda pool_path, row, bug, repos: "/tmp/fake-source")
    monkeypatch.setattr(replay, "_task_text", lambda tasks_dir, bug: "the task body")
    started = []
    seen = []

    def run_builder(*args, **kwargs):
        raise AssertionError("a recorded builder ran again")

    def run_station(pool_path, row, bug, safe, task_text, station, run_index, *args, **kwargs):
        started.append((station, run_index))
        if station in CHECKING_STATIONS:
            seen.append(kwargs.get("attempt_diff"))

    monkeypatch.setattr(replay, "_run_builder", run_builder)
    monkeypatch.setattr(replay, "_run_station", run_station)
    result = replay.run(args_for(pool, scratch / "tasks", scratch / "root", runs=1, jobs=2))
    assert result == 0, result
    assert sorted(started) == [("builder-review", 1), ("tester-post", 1), ("validator", 1)], started
    assert seen == ["the recorded attempt\n"] * 3, seen


def test_an_unexpected_worker_error_propagates_out_of_run(scratch, monkeypatch):
    """Adversarial where: a crashed worker is swallowed and the batch exits
    clean with a short progress file, so a harness bug reads as a short
    run. One bug at one run, jobs=2: the builder raises ValueError; `run`
    raises the same error instead of returning."""
    row = {"instance_id": "bug-1", "repo": "owner/name"}
    patch_driver(monkeypatch, [row])

    def run_builder(*args, **kwargs):
        raise ValueError("the builder crashed")

    def run_station(*args, **kwargs):
        return {}

    monkeypatch.setattr(replay, "_run_builder", run_builder)
    monkeypatch.setattr(replay, "_run_station", run_station)
    pool = scratch / "runs" / "pool.jsonl"
    pool.parent.mkdir()
    with pytest.raises(ValueError, match="the builder crashed"):
        replay.run(args_for(pool, scratch / "tasks", scratch / "root", runs=1, jobs=2))


def test_run_tests_gives_each_batch_the_test_timeout(scratch, monkeypatch):
    """Adversarial where: a mechanical test batch runs under the short
    command timeout, so a whole suite under parallel load is cut off and
    every test of the batch reads as a run error. Every batch must run with
    TEST_TIMEOUT, which is longer than COMMAND_TIMEOUT."""
    copy = scratch / "copy"
    (copy / "tests").mkdir(parents=True)
    (copy / "tests" / "test_a.py").write_text("", encoding="utf-8")
    timeouts = []

    def run(argv, cwd, *, env=None, timeout=None):
        timeouts.append(timeout)
        return 0, ""

    monkeypatch.setattr(replay, "_run", run)
    monkeypatch.setattr(replay, "_test_python", lambda copy: ["fake-python"])
    replay._run_tests(copy, ["tests/test_a.py"], test_workers=4)
    assert timeouts == [replay.TEST_TIMEOUT], timeouts
    assert replay.TEST_TIMEOUT > replay.COMMAND_TIMEOUT
