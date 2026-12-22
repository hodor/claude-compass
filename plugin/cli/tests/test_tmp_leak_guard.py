"""A pytest run leaves nothing in the system temp folder.

Each test runs a small pytest session in a subprocess. The session loads the
repository's root `conftest.py` as a plugin, and its `TEMP`, `TMP` and `TMPDIR`
name a folder of the test, standing in for the system temp folder. A leak is
anything in that folder after the session, or a run folder left in the base.
"""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import tmplib

REPO_ROOT = Path(__file__).resolve().parents[3]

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
        PYTHONPATH=str(REPO_ROOT),
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.update(extra_env or {})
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
