"""A test run leaves nothing behind: no temporary file and no process.

The run tests start a test run in a subprocess, whose `TEMP`, `TMP` and
`TMPDIR` name a folder of the test, standing in for the system temp folder. A
pytest run loads the repository's root `conftest.py` as a plugin; a
`python -m unittest` run imports the tests package or a module that calls
`runtmp.install`. A leak is anything in the stand-in folder after the run, a
run folder left in the base, or a process of the run that is still alive.
"""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import proctree
import runtmp
import tmplib

REPO_ROOT = Path(__file__).resolve().parents[3]
PLUGIN_CLI = REPO_ROOT / "plugin" / "cli"

LEAKING_TEST = textwrap.dedent(
    '''
    import os
    import stat
    import subprocess
    import sys
    import tempfile
    from pathlib import Path


    def make_read_only(root):
        for current, folders, files in os.walk(root):
            for name in files:
                os.chmod(os.path.join(current, name), stat.S_IREAD)


    def git(cwd, *args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
            cwd=cwd, check=True, capture_output=True,
        )


    def test_mkdtemp_with_a_git_repository(tmp_path):
        folder = Path(tempfile.mkdtemp())
        (folder / "a.txt").write_text("a", encoding="utf-8")
        git(folder, "init", "-q")
        git(folder, "add", "a.txt")
        git(folder, "commit", "-q", "-m", "first")
        make_read_only(folder / ".git" / "objects")
        assert any((folder / ".git" / "objects").iterdir())


    def test_named_temporary_and_text_helpers():
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            Path(folder, "kept-open.txt").write_text("x", encoding="utf-8")
        handle, name = tempfile.mkstemp()
        os.close(handle)
        assert Path(name).parent == Path(tempfile.gettempdir())


    def test_child_process_writes_into_the_run_folder():
        code = "import tempfile; print(tempfile.mkdtemp())"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
        child = Path(done.stdout.strip())
        assert child.parent == Path(tempfile.gettempdir())


    def test_tmp_path_factory_folder(tmp_path_factory):
        made = tmp_path_factory.mktemp("made")
        assert Path(tempfile.gettempdir()) in made.parents
    '''
)

COLLECTING_ONLY_TEST = "def test_nothing():\n    assert True\n"


def run_environment(system_temp, base, extra=None):
    """The environment of a test run of its own: no setting of the run around
    it, `system_temp` as the system temp folder and `base` for run folders."""
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("PYTEST_", "COMPASS_TEST_", "COMPASS_REAL_TEMP"))
    }
    env.update(
        TEMP=str(system_temp),
        TMP=str(system_temp),
        TMPDIR=str(system_temp),
        COMPASS_TEST_TMP=str(base),
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.update(extra or {})
    return env


def run_session(tmp_path, test_source, extra_env=None, extra_args=(), prepare=None):
    """Run pytest in a subprocess over `test_source`; returns (completed
    process, folder standing in for the system temp, base folder). `prepare`
    is called with the base folder before the session starts."""
    system_temp = tmp_path / "system-temp"
    base = tmp_path / "base"
    work = tmp_path / "work"
    for folder in (system_temp, base, work):
        folder.mkdir()
    (work / "test_session.py").write_text(test_source, encoding="utf-8")
    (work / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    if prepare is not None:
        prepare(base)
    env = run_environment(system_temp, base, {"PYTHONPATH": str(REPO_ROOT), **(extra_env or {})})
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "-q", *extra_args,
         "test_session.py"],
        cwd=work, env=env, capture_output=True, text=True, timeout=300,
    )
    return done, system_temp, base


def list_names(folder):
    return sorted(entry.name for entry in Path(folder).iterdir())


def test_session_leaves_nothing_in_the_system_temp_folder(tmp_path):
    done, system_temp, base = run_session(tmp_path, LEAKING_TEST)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "4 passed" in done.stdout
    assert list_names(system_temp) == []


def test_session_removes_its_run_folder_from_the_base(tmp_path):
    done, system_temp, base = run_session(tmp_path, LEAKING_TEST)
    assert done.returncode == 0, done.stdout + done.stderr
    assert list_names(base) == []


def test_session_with_no_test_run_removes_its_run_folder(tmp_path):
    done, system_temp, base = run_session(tmp_path, COLLECTING_ONLY_TEST, extra_args=("-k", "no_such_test"))
    assert done.returncode == 5, done.stdout + done.stderr
    assert list_names(system_temp) == []
    assert list_names(base) == []


def test_keep_flag_leaves_the_run_folder(tmp_path):
    done, system_temp, base = run_session(tmp_path, LEAKING_TEST, extra_env={"COMPASS_TEST_KEEP": "1"})
    assert done.returncode == 0, done.stdout + done.stderr
    kept = list_names(base)
    assert len(kept) == 1 and kept[0].startswith("run-")
    assert list_names(system_temp) == []


def make_old_run(base, name, age_seconds):
    run = base / f"run-{int(time.time() - age_seconds)}-{name}"
    (run / "repo" / ".git" / "objects").mkdir(parents=True)
    leftover = run / "repo" / ".git" / "objects" / "pack.idx"
    leftover.write_text("x", encoding="utf-8")
    os.chmod(leftover, 0o444)
    return run


def test_run_sweeps_run_folders_older_than_a_day_and_keeps_newer_ones(tmp_path):
    folders = {}

    def prepare(base):
        folders["stale"] = make_old_run(base, "stale", 2 * 24 * 3600)
        folders["recent"] = make_old_run(base, "recent", 3600)
        folders["unrelated"] = base / "not-a-run"
        folders["unrelated"].mkdir()

    done, system_temp, base = run_session(tmp_path, LEAKING_TEST, prepare=prepare)
    assert done.returncode == 0, done.stdout + done.stderr
    assert not folders["stale"].exists()
    assert folders["recent"].exists()
    assert folders["unrelated"].exists()
    assert list_names(base) == sorted([folders["recent"].name, "not-a-run"])


def test_xdist_worker_folder_lives_inside_the_controller_folder_and_is_removed(tmp_path):
    controller = tmp_path / "controller-run"
    controller.mkdir()
    done, system_temp, base = run_session(
        tmp_path, LEAKING_TEST,
        extra_env={"PYTEST_XDIST_WORKER": "gw0", "COMPASS_TEST_RUN_TMP": str(controller)},
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert list_names(controller) == []
    assert list_names(system_temp) == []
    assert list_names(base) == []


CHILD_RUN_THAT_IS_KILLED = textwrap.dedent(
    """
    import os, subprocess, sys


    def test_worker():
        code = "import os, runtmp; runtmp.install(); os._exit(0)"
        subprocess.run([sys.executable, "-c", code], check=True)
    """
)


def test_a_child_process_that_is_killed_leaves_no_run_folder(tmp_path):
    """Adversarial where: a pool worker re-imports the tests package, starts a
    run of its own and is terminated before it can remove its folder."""
    done, _, base = run_session(tmp_path, CHILD_RUN_THAT_IS_KILLED,
                                {"PYTHONPATH": os.pathsep.join([str(REPO_ROOT), str(PLUGIN_CLI)])})

    assert done.returncode == 0, done.stdout + done.stderr
    assert list_names(base) == []


def test_remove_tree_removes_a_folder_of_read_only_files(tmp_path):
    root = tmp_path / "repo"
    (root / ".git" / "objects" / "ab").mkdir(parents=True)
    for path in (root / ".git" / "objects" / "ab" / "cdef", root / ".git" / "HEAD"):
        path.write_text("x", encoding="utf-8")
        os.chmod(path, 0o444)
    assert tmplib.remove_tree(root)
    assert not root.exists()


def test_remove_tree_reports_a_missing_folder_as_gone(tmp_path):
    assert tmplib.remove_tree(tmp_path / "never-made")


def test_scratch_folder_is_removed_when_the_block_raises():
    seen = []
    with pytest.raises(RuntimeError):
        with tmplib.scratch_folder("compass-guard-") as folder:
            seen.append(folder)
            (Path(folder) / "f.txt").write_text("x", encoding="utf-8")
            os.chmod(Path(folder) / "f.txt", 0o444)
            raise RuntimeError("stop")
    assert not Path(seen[0]).exists()


UNITTEST_FORMS = (
    (PLUGIN_CLI, ["tests.test_run_tmp"]),
    (PLUGIN_CLI, ["tests/test_run_tmp.py"]),
    (PLUGIN_CLI, ["discover", "-s", "tests", "-p", "test_run_tmp.py"]),
    (REPO_ROOT, ["discover", "-s", "plugin/cli/tests", "-p", "test_run_tmp.py"]),
    (REPO_ROOT / "bench" / "translation", ["test_detector"]),
)


@pytest.mark.parametrize("cwd, args", UNITTEST_FORMS, ids=[" ".join(args) for _cwd, args in UNITTEST_FORMS])
def test_unittest_run_leaves_nothing_in_the_system_temp_folder(tmp_path, cwd, args):
    system_temp = tmp_path / "system-temp"
    base = tmp_path / "base"
    for folder in (system_temp, base):
        folder.mkdir()
    done = subprocess.run(
        [sys.executable, "-m", "unittest", *args],
        cwd=cwd, env=run_environment(system_temp, base), capture_output=True, text=True, timeout=300,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Ran 0 tests" not in done.stderr
    assert list_names(system_temp) == []
    assert list_names(base) == []


# One child of the test run, and one grandchild whose parent has already
# ended, so no chain of parent ids leads from the run to it.
LEAVE_PROCESSES = textwrap.dedent(
    """
    import subprocess
    import sys
    from pathlib import Path

    SLEEP = "import time; time.sleep(120)"
    QUIET = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    LAUNCHER = (
        "import subprocess, sys; d = subprocess.DEVNULL; "
        "print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], "
        "stdin=d, stdout=d, stderr=d).pid)"
    )


    def leave_processes(record):
        child = subprocess.Popen([sys.executable, "-c", SLEEP], **QUIET)
        launcher = subprocess.run([sys.executable, "-c", LAUNCHER], capture_output=True, text=True, check=True)
        Path(record).write_text(f"{child.pid} {launcher.stdout.strip()}", encoding="utf-8")
    """
)


def assert_reported_and_ended(done, record):
    pids = [int(pid) for pid in record.read_text(encoding="utf-8").split()]
    assert len(pids) == 2
    output = done.stdout + done.stderr
    assert done.returncode != 0, output
    assert "left running" in output
    for pid in pids:
        assert str(pid) in output, output
        assert not runtmp.is_running(pid), f"process {pid} is still running"


ORPHANS_NEED_A_JOB = pytest.mark.skipif(
    sys.platform != "win32", reason="an orphaned grandchild is found through a job object")


@ORPHANS_NEED_A_JOB
def test_session_that_leaves_processes_fails_and_ends_them(tmp_path):
    record = tmp_path / "pids.txt"
    source = LEAVE_PROCESSES + f"\n\ndef test_leaves_processes():\n    leave_processes({str(record)!r})\n"
    done, system_temp, base = run_session(tmp_path, source)
    assert "1 passed" in done.stdout, done.stdout + done.stderr
    assert_reported_and_ended(done, record)
    assert list_names(system_temp) == []
    assert list_names(base) == []


@ORPHANS_NEED_A_JOB
def test_unittest_run_that_leaves_processes_fails_and_ends_them(tmp_path):
    system_temp = tmp_path / "system-temp"
    base = tmp_path / "base"
    work = tmp_path / "work"
    for folder in (system_temp, base, work):
        folder.mkdir()
    record = tmp_path / "pids.txt"
    source = LEAVE_PROCESSES + textwrap.dedent(
        f"""

        import unittest

        sys.path.insert(0, {str(PLUGIN_CLI)!r})
        import runtmp

        runtmp.install()


        class LeavesProcesses(unittest.TestCase):
            def test_leaves_processes(self):
                leave_processes({str(record)!r})
        """
    )
    (work / "test_leaves.py").write_text(source, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "unittest", "test_leaves"],
        cwd=work, env=run_environment(system_temp, base), capture_output=True, text=True, timeout=300,
    )
    assert "Ran 1 test" in done.stderr, done.stdout + done.stderr
    assert_reported_and_ended(done, record)
    assert list_names(system_temp) == []
    assert list_names(base) == []


def test_session_whose_processes_end_within_the_grace_time_passes(tmp_path):
    source = textwrap.dedent(
        """
        import subprocess
        import sys


        def test_starts_a_short_process():
            subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
        """
    )
    done, system_temp, base = run_session(tmp_path, source)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "left running" not in done.stdout + done.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="a job object ends the processes of a killed run")
def test_killed_run_takes_its_processes_with_it(tmp_path):
    record = tmp_path / "pids.txt"
    source = LEAVE_PROCESSES + textwrap.dedent(
        f"""

        import time

        sys.path.insert(0, {str(PLUGIN_CLI)!r})
        import runtmp

        runtmp.install()
        leave_processes({str(record)!r})
        print("ready", flush=True)
        time.sleep(120)
        """
    )
    script = tmp_path / "stays.py"
    script.write_text(source, encoding="utf-8")
    base = tmp_path / "base"
    base.mkdir()
    run = subprocess.Popen(
        [sys.executable, str(script)],
        env=run_environment(tmp_path, base), stdout=subprocess.PIPE, text=True,
    )
    try:
        assert run.stdout.readline().strip() == "ready"
        pids = [int(pid) for pid in record.read_text(encoding="utf-8").split()]
    finally:
        run.kill()
        run.wait(30)
        run.stdout.close()
    deadline = time.monotonic() + 30
    while any(runtmp.is_running(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert [pid for pid in pids if runtmp.is_running(pid)] == []


def test_end_trees_ends_a_process_and_what_it_started(tmp_path):
    record = tmp_path / "grandchild.txt"
    code = (
        "import subprocess, sys, time; from pathlib import Path; "
        "d = subprocess.DEVNULL; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], "
        "stdin=d, stdout=d, stderr=d); "
        f"Path({str(record)!r}).write_text(str(child.pid)); time.sleep(120)"
    )
    running = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
    ended = subprocess.Popen([sys.executable, "-c", "pass"])
    ended.wait(60)
    deadline = time.monotonic() + 60
    while not (record.is_file() and record.read_text()) and time.monotonic() < deadline:
        time.sleep(0.05)
    grandchild = int(record.read_text())
    runtmp.end_trees(running, ended)
    assert running.poll() is not None
    assert running.stdout.closed
    while runtmp.is_running(grandchild) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not runtmp.is_running(grandchild)


def test_the_parent_chain_leaves_out_a_process_older_than_its_listed_parent():
    """An orphan keeps the id of its ended parent, which a process of the run
    can be given later."""
    table = {10: (1, "run.exe"), 20: (10, "child.exe"), 30: (20, "grandchild.exe"), 40: (20, "older.exe")}
    started = {10: 100, 20: 200, 30: 300, 40: 150}
    assert runtmp.find_descendants(table, 10, started.get) == {20, 30}


def test_the_parent_chain_leaves_out_a_process_whose_start_cannot_be_read():
    table = {10: (1, "run.exe"), 20: (10, "child.exe")}
    assert runtmp.find_descendants(table, 10, {10: 100}.get) == set()


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are a Windows mechanism")
def test_a_job_ends_its_own_processes_and_no_other():
    outside = proctree.WindowsJob.create()
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        assert outside.end_member(sleeper.pid) is False
        assert sleeper.poll() is None
        assert outside.assign(sleeper.pid)
        assert outside.end_member(sleeper.pid) is True
        sleeper.wait(30)
    finally:
        runtmp.end_trees(sleeper)
        outside.close()


@pytest.mark.skipif(sys.platform != "win32", reason="process start times are read on Windows")
def test_a_process_with_another_start_time_is_not_terminated():
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        started = proctree.read_start_time(sleeper.pid)
        assert proctree.terminate_pid(sleeper.pid, started + 1) is False
        assert sleeper.poll() is None
        assert proctree.terminate_pid(sleeper.pid, started) is True
        sleeper.wait(30)
    finally:
        runtmp.end_trees(sleeper)


def test_a_run_that_cannot_check_its_processes_exits_one(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    code = (
        f"import sys; sys.path.insert(0, {str(PLUGIN_CLI)!r}); import runtmp; "
        "run = runtmp.install(); run.watch.alive = lambda: 1 / 0"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env=run_environment(tmp_path, base), capture_output=True, text=True, timeout=300,
    )
    assert done.returncode == 1, done.stdout + done.stderr
    assert "ZeroDivisionError" in done.stderr
    assert list_names(base) == []


def test_scratch_folder_names_a_folder_it_cannot_remove(monkeypatch, capsys):
    remove = tmplib.remove_tree
    monkeypatch.setattr(tmplib, "remove_tree", lambda path: False)
    with tmplib.scratch_folder("compass-guard-") as folder:
        pass
    remove(folder)
    assert folder in capsys.readouterr().err


def test_the_default_base_is_outside_every_compass_folder(monkeypatch):
    """The vault lookups read a path under a `.compass` folder as a file of
    that vault."""
    monkeypatch.delenv("COMPASS_TEST_TMP", raising=False)
    assert ".compass" not in runtmp.base_folder().parts
