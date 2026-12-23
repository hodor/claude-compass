"""Failures of `reviewmachine.code_home()` and of the service install that come
from how they write files: a client that dies between two writes, a file that
Windows will not replace, a copy folder that is a link, and one project folder
installed for two systems.
"""

import hashlib
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import hostlib
import reviewmachine
from commands import self_update
from tests.test_reviewmachine_binary import (
    LINUX_X64, MACHINE_PY, NO_WINDOW, TARGETS, WINDOWS, binary_name, host_target,
    invent_builds, load_machine, pretend_system, write_build)
from tests.test_self_update import make_plugin_tree

LONG_AGO = 1_600_000_000


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(name="home")
def scratch_home(tmp_path, monkeypatch):
    home = tmp_path / "oficina é"
    monkeypatch.setenv("COMPASS_HOME", str(home))
    return home


def install_host_build(project, mark="held"):
    """A project holding an invented binary for this system, the module that
    reads it, and the binary's bytes."""
    target = host_target()
    contents = invent_builds(mark)
    write_build(project / ".claude" / "service" / "bin", contents, present=[target])
    return load_machine(project), contents[target], binary_name(target)


DIE_BEFORE_THE_RENAME = """
import importlib.util, os, sys
sys.path.insert(0, sys.argv[1])
spec = importlib.util.spec_from_file_location("dying_reviewmachine", sys.argv[2])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
os.rename = lambda *args: os._exit(7)
module.code_home()
"""


def leave_a_killed_clients_folder(machine):
    done = subprocess.run(
        [sys.executable, "-c", DIE_BEFORE_THE_RENAME, str(MACHINE_PY.parent), machine.__file__],
        capture_output=True, timeout=60, creationflags=NO_WINDOW)
    assert done.returncode == 7, done.stderr.decode(errors="replace")


def test_the_folder_of_a_killed_client_is_removed_later(tmp_path, home):
    """Adversarial where: a client killed between writing its temporary folder
    and renaming it leaves a binary-sized folder that no later start removes,
    so the Compass home grows with each such stop."""
    machine, _, _ = install_host_build(tmp_path / "project")
    leave_a_killed_clients_folder(machine)
    service = home / "service"
    left = list(service.glob(".new-*"))
    assert len(left) == 1, "the killed client left no temporary folder"
    for path in [*left[0].iterdir(), left[0]]:
        os.utime(path, (LONG_AGO, LONG_AGO))

    assert machine.code_home() is not None
    assert [path.name for path in service.glob(".new-*")] == [], "the abandoned folder is still there"


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace a file that is open")
@pytest.mark.parametrize("held_seconds", [0.05, 0.5])
def test_a_damaged_copy_is_repaired_while_another_client_reads_it(tmp_path, home, held_seconds):
    """Adversarial where: another client is hashing the damaged copy when this
    one replaces it, the refused replace is not tried again, and a system with a
    good binary is told it has none."""
    machine, data, name = install_host_build(tmp_path / "project")
    copy = home / "service" / digest(data) / name
    copy.parent.mkdir(parents=True)
    copy.write_bytes(data[:100])

    reader = open(copy, "rb")
    release = threading.Timer(held_seconds, reader.close)
    release.start()
    try:
        folder = machine.code_home()
    finally:
        release.cancel()
        reader.close()
    assert folder is not None, "no copy, although the reader let go of the file"
    assert copy.read_bytes() == data


def link_folder(link, target):
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_the_cleanup_removes_nothing_through_a_linked_folder(tmp_path, home):
    """Adversarial where: a folder under `service/` named like a copy is a link
    (a junction on Windows, which `is_symlink` does not report) and the cleanup
    deletes the binary in the folder it points to."""
    machine, _, name = install_host_build(tmp_path / "project")
    elsewhere = tmp_path / "kept build"
    elsewhere.mkdir()
    (elsewhere / name).write_bytes(b"invented build kept by hand\n")
    (home / "service").mkdir(parents=True)
    link_folder(home / "service" / ("0" * 64), elsewhere)

    assert machine.code_home() is not None
    assert (elsewhere / name).is_file(), "the cleanup deleted a file outside the Compass home"


def make_project(tmp_path, monkeypatch):
    """A project whose plugin source lies inside it, so that an update installs
    from that source with no network."""
    def refuse_network(*args, **kwargs):
        raise AssertionError("network path must not run")

    monkeypatch.setattr(self_update, "_ls_remote", refuse_network)
    monkeypatch.setattr(self_update, "_clone", refuse_network)
    monkeypatch.setattr(hostlib, "dsh_available", lambda: False)
    project = tmp_path / "olaria"
    vault = project / ".compass"
    (vault / "meta").mkdir(parents=True)
    source = make_plugin_tree(project / "plugin", version="0.9.0")
    (vault / "meta" / "plugin.yaml").write_text(
        f"plugin:\n  name: compass\n  version: 0.9.0\n  source: {source}\n", encoding="utf-8")
    return project, source / "service" / "bin"


def test_an_update_that_cannot_write_the_binary_keeps_a_usable_one(tmp_path, monkeypatch):
    """Adversarial where: the new manifest is written before the binary, the
    binary write is refused, and the old binary, which worked, no longer matches
    its manifest. The update records itself as done, so nothing retries."""
    project, source_bin = make_project(tmp_path, monkeypatch)
    host = host_target()

    def update(mark):
        write_build(source_bin, invent_builds(mark), present=TARGETS)
        result = self_update.perform(project / ".compass", force=True, apply_models=False)
        assert result["status"] == "applied-local", result

    update("first")
    held = project / ".claude" / "service" / "bin" / host / binary_name(host)
    mode = held.stat().st_mode
    os.chmod(held, stat.S_IREAD)
    try:
        update("second")
        assert (project / ".claude" / "settings.json").is_file(), "the update stopped early"
        found, reason = load_machine(project).find_binary()
    finally:
        os.chmod(held, mode | stat.S_IWRITE)
    assert found is not None, f"the project has no usable binary after the update: {reason}"


def test_two_systems_installed_into_one_project_each_keep_their_binary(tmp_path, monkeypatch):
    """Adversarial where: a project folder used from Windows and from Linux is
    installed by one after the other, and the second install removes or
    overwrites the first one's binary."""
    plugin = tmp_path / "plugin"
    write_build(plugin / "service" / "bin", invent_builds(), present=TARGETS)
    project = tmp_path / "project"
    systems = {WINDOWS: ("win32", "Windows", "AMD64"), LINUX_X64: ("linux", "Linux", "x86_64")}
    for system in systems.values():
        with pretend_system(monkeypatch, *system):
            assert self_update.install_service(
                ["--install-service", str(plugin), str(project / ".claude" / "service")]) == 0
    machine = load_machine(project)
    for target, system in systems.items():
        with pretend_system(monkeypatch, *system):
            found, reason = machine.find_binary()
        assert reason is None and Path(found).parent.name == target, f"{target}: {reason}"


def test_an_install_step_that_cannot_run_says_so_and_keeps_the_earlier_install(tmp_path, capsys):
    """Adversarial where: a wrong plugin path or a plugin with no builds exits
    quietly, raises, or empties what an earlier install put in the project."""
    good = tmp_path / "plugin"
    write_build(good / "service" / "bin", invent_builds(), present=TARGETS)
    dest = tmp_path / "project" / ".claude" / "service"
    assert self_update.run(["--install-service", str(good), str(dest)]) == 0

    def snapshot():
        return {path.relative_to(dest).as_posix(): path.read_bytes() for path in dest.rglob("*") if path.is_file()}

    installed = snapshot()
    empty = tmp_path / "plugin with no builds"
    empty.mkdir()
    rows = {
        "no destination": (["--install-service", str(good)], 1),
        "no such plugin": (["--install-service", str(tmp_path / "absent"), str(dest)], 1),
        "a plugin with no builds": (["--install-service", str(empty), str(dest)], 0),
    }
    for name, (args, code) in rows.items():
        capsys.readouterr()
        assert self_update.run(args) == code, name
        said = capsys.readouterr()
        assert (said.err if code else said.out).strip(), f"{name}: nothing was said"
        assert snapshot() == installed, name


def refuse_renames_onto(monkeypatch, path):
    """Makes each rename onto `path` raise the error of a file held open, and
    ends the wait for such a file early."""
    real = os.replace

    def replace(source, target, *args, **kwargs):
        if Path(target) == path:
            raise PermissionError(13, "Access is denied", str(source), None, str(target))
        return real(source, target, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(reviewmachine, "REFUSED_SECONDS", 0.05)


def test_an_update_that_cannot_write_the_binary_says_so_and_names_no_folder(tmp_path, monkeypatch):
    """Adversarial where: the version is unchanged, so the update says nothing,
    or the notice carries the machine's folders into the session's context."""
    project, source_bin = make_project(tmp_path, monkeypatch)
    host = host_target()

    def update(mark):
        write_build(source_bin, invent_builds(mark), present=TARGETS)
        return self_update.perform(project / ".compass", force=True, apply_models=False)

    assert "review service" not in (update("first")["notice"] or "")
    held = project / ".claude" / "service" / "bin" / host / binary_name(host)
    refuse_renames_onto(monkeypatch, held)
    notice = update("second")["notice"]
    assert notice, "the update said nothing"
    assert f"review service binary not installed: Access is denied: {held.name}" in notice, notice
    assert "compass self-update --force" in notice, notice
    for spelling in (str(tmp_path), tmp_path.as_posix(), str(os.getpid()) + ".new"):
        assert spelling not in notice, notice


def test_a_refused_manifest_rename_puts_the_earlier_binary_back(tmp_path, monkeypatch, capsys):
    """Adversarial where: the new binary is in place when the manifest rename is
    refused, so the earlier manifest no longer matches it, or a draft file stays
    in the project."""
    plugin = tmp_path / "plugin"
    dest = tmp_path / "project" / ".claude" / "service"
    args = ["--install-service", str(plugin), str(dest)]
    write_build(plugin / "service" / "bin", invent_builds("first"), present=TARGETS)
    assert self_update.run(args) == 0

    def snapshot():
        return {path.relative_to(dest).as_posix(): path.read_bytes() for path in dest.rglob("*") if path.is_file()}

    installed = snapshot()
    write_build(plugin / "service" / "bin", invent_builds("second"), present=TARGETS)
    refuse_renames_onto(monkeypatch, dest / "bin" / "manifest.json")
    capsys.readouterr()
    assert self_update.run(args) == 1
    assert "Access is denied" in capsys.readouterr().err
    assert snapshot() == installed
