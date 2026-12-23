"""The review service builds the plugin carries, and the one Compass runs on a
system: `plugin/service/bin/` with its `manifest.json`, `build.py --ship`,
`reviewmachine.find_binary()` and `reviewmachine.code_home()`, and what
`self-update` installs.

The contract:

    manifest.json   {target: {file, size, sha256, protocol,
                              stamp: {commit, time, edited}}}
                    `file` is `<target>/<binary name>` under the manifest's
                    folder; `time` and `edited` are seconds since the epoch,
                    `edited` empty for committed sources
    install         `.claude/service/bin/` holds `manifest.json` and this
                    system's `<target>/<binary name>`; `self-update
                    --install-service <plugin root> <dest>` writes
                    `<dest>/bin/` the same way, and the setup and update
                    skills run it
    find_binary()   `(path, None)` or `(None, reason)`, from `../service/bin`
                    beside the folder that holds `reviewmachine.py`
    code_home()     the folder `<COMPASS_HOME>/service/<sha256>/`, holding a
                    copy of the binary; None when `find_binary` gives none
    in use          a copy stays while a process named by a file
                    `<copy>/pids/<pid>` is alive
    build.py        `--all --ship` gives the four binaries for Linux and macOS
                    git mode 100755; `--host --ship` exits 2 with the reason

Adversarial themes: a system mapped to another system's build, a binary that is
not the one the manifest names, an update that a running service blocks, a
cleanup that removes what a service runs from, and binaries left behind by a
change of the source.
"""

import contextlib
import hashlib
import importlib.util
import itertools
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

import hostlib
import vaultlib
from commands import self_update
from tests import servicebin
from tests.test_self_update import make_plugin_tree
from tests.test_service_build import TARGETS, find_missing_tools, read_system
from tests.test_service_build_post import copy_crate, load_build

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MACHINE_PY = servicebin.REPO / "plugin" / "cli" / "reviewmachine.py"
BIN = servicebin.SERVICE / "bin"
WINDOWS, LINUX_X64, LINUX_ARM, MACOS_X64, MACOS_ARM = TARGETS
LOADS = itertools.count()


def binary_name(target):
    return "compass-review-service" + (".exe" if "windows" in target else "")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def invent_builds(mark="first"):
    """Five stand-in binaries, one per target, no two alike."""
    return {target: f"invented {mark} build of {target}\n".encode() * 50 for target in TARGETS}


def write_build(folder, contents, present):
    """A `bin` folder whose manifest names every build of `contents` and which
    holds the binaries of the targets in `present`."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for target, data in contents.items():
        manifest[target] = {"file": f"{target}/{binary_name(target)}", "size": len(data), "sha256": sha256(data),
                            "protocol": 7, "stamp": {"commit": "a" * 40, "time": 1_700_000_000, "edited": None}}
        if target in present:
            path = folder / target / binary_name(target)
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load_machine(project):
    """`reviewmachine` as a project's install holds it, at
    `.claude/cli/reviewmachine.py`."""
    if not MACHINE_PY.is_file():
        pytest.fail(f"{MACHINE_PY} is missing: Compass cannot find the review service binary", pytrace=False)
    path = project / ".claude" / "cli" / "reviewmachine.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(MACHINE_PY, path)
    name = f"installed_reviewmachine_{next(LOADS)}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@contextlib.contextmanager
def pretend_system(monkeypatch, sys_platform, system, machine):
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", sys_platform)
        patch.setattr(platform, "system", lambda: system)
        patch.setattr(platform, "machine", lambda: machine)
        yield


def host_target():
    return load_build().find_host_target()


# ----- the build of a system

@pytest.mark.parametrize("sys_platform, system, machine, target", [
    pytest.param("win32", "Windows", "AMD64", WINDOWS, id="Windows x64"),
    pytest.param("win32", "Windows", "ARM64", WINDOWS, id="Windows on Arm runs the x64 build"),
    pytest.param("linux", "Linux", "x86_64", LINUX_X64, id="Linux x86_64"),
    pytest.param("linux", "Linux", "aarch64", LINUX_ARM, id="Linux aarch64"),
    pytest.param("darwin", "Darwin", "x86_64", MACOS_X64, id="macOS x86_64"),
    pytest.param("darwin", "Darwin", "arm64", MACOS_ARM, id="macOS arm64"),
    pytest.param("linux", "Linux", "armv7l", None, id="32-bit Arm Linux"),
    pytest.param("linux", "Linux", "riscv64", None, id="RISC-V Linux"),
    pytest.param("win32", "Windows", "x86", None, id="32-bit Windows"),
    pytest.param("freebsd14", "FreeBSD", "amd64", None, id="FreeBSD"),
])
def test_find_binary_gives_the_build_of_this_system(tmp_path, monkeypatch, sys_platform, system, machine, target):
    """Adversarial where: a processor that is not Arm is taken for x86_64, an
    Arm name one system spells `arm64` and another `aarch64` is missed, or an
    unknown system gets a binary it cannot run."""
    project = tmp_path / "project"
    write_build(project / ".claude" / "service" / "bin", invent_builds(),
                present=[target] if target else TARGETS)
    installed = load_machine(project)
    with pretend_system(monkeypatch, sys_platform, system, machine):
        found, reason = installed.find_binary()
    if target is None:
        assert found is None
        assert isinstance(reason, str) and reason.strip(), "no reason given"
    else:
        assert reason is None, reason
        expected = project / ".claude" / "service" / "bin" / target / binary_name(target)
        assert Path(found).resolve() == expected.resolve()


def _edit_manifest(folder, change):
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    change(manifest)
    path.write_text(json.dumps(manifest), encoding="utf-8")


def _flip_one_byte(data):
    return data[:-1] + bytes([data[-1] ^ 1])


DAMAGE = {
    "one byte changed": lambda folder, binary: binary.write_bytes(_flip_one_byte(binary.read_bytes())),
    "the last byte cut off": lambda folder, binary: binary.write_bytes(binary.read_bytes()[:-1]),
    "one byte added": lambda folder, binary: binary.write_bytes(binary.read_bytes() + b"\0"),
    "the binary missing": lambda folder, binary: binary.unlink(),
    "the manifest missing": lambda folder, binary: (folder / "manifest.json").unlink(),
    "the manifest cut mid-way": lambda folder, binary: (folder / "manifest.json").write_bytes(
        (folder / "manifest.json").read_bytes()[:120]),
    "the manifest a list": lambda folder, binary: (folder / "manifest.json").write_text("[1]", encoding="utf-8"),
    "no entry for this system": lambda folder, binary: _edit_manifest(folder, lambda m: m.pop(LINUX_X64)),
    "an entry without a SHA-256": lambda folder, binary: _edit_manifest(
        folder, lambda m: m[LINUX_X64].pop("sha256")),
    "an entry whose SHA-256 is null": lambda folder, binary: _edit_manifest(
        folder, lambda m: m[LINUX_X64].update(sha256=None)),
    "an entry that is a string": lambda folder, binary: _edit_manifest(
        folder, lambda m: m.update({LINUX_X64: "compass-review-service"})),
}


@pytest.mark.parametrize("name", list(DAMAGE))
def test_a_binary_the_manifest_does_not_vouch_for_is_refused(tmp_path, monkeypatch, name):
    """Adversarial where: a changed or half-copied binary is run, or a damaged
    manifest raises out of `find_binary` where the caller expects a reason."""
    folder = tmp_path / "project" / ".claude" / "service" / "bin"
    write_build(folder, invent_builds(), present=[LINUX_X64])
    DAMAGE[name](folder, folder / LINUX_X64 / binary_name(LINUX_X64))
    installed = load_machine(tmp_path / "project")
    with pretend_system(monkeypatch, "linux", "Linux", "x86_64"):
        found, reason = installed.find_binary()
    assert found is None, f"gave {found}"
    assert isinstance(reason, str) and reason.strip(), "no reason given"


# ----- what an update installs

def test_an_update_installs_the_build_of_this_system_and_no_other(tmp_path, monkeypatch):
    """Adversarial where: the whole service folder is copied (five binaries and
    the Rust source in every project), a later update keeps the old binary
    under the new manifest, or a system with no build, or a source that lacks
    one binary, stops the update."""
    def refuse_network(*args, **kwargs):
        raise AssertionError("network path must not run")

    monkeypatch.setattr(self_update, "_ls_remote", refuse_network)
    monkeypatch.setattr(self_update, "_clone", refuse_network)
    monkeypatch.setattr(hostlib, "dsh_available", lambda: False)

    def make_project(name):
        project = tmp_path / name
        vault = project / ".compass"
        (vault / "meta").mkdir(parents=True)
        source = make_plugin_tree(project / "plugin", version="0.9.0")
        for relative in ("src/main.rs", "Cargo.toml", "Cargo.lock", "build.py", ".cargo/config.toml"):
            path = source / "service" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("invented\n", encoding="utf-8")
        write_build(source / "service" / "bin", invent_builds(), present=TARGETS)
        (vault / "meta" / "plugin.yaml").write_text(
            f"plugin:\n  name: compass\n  version: 0.9.0\n  source: {source}\n", encoding="utf-8")
        return project, source / "service" / "bin"

    def update(project):
        result = self_update.perform(project / ".compass", force=True, apply_models=False)
        assert result["status"] == "applied-local", result
        assert (project / ".claude" / "settings.json").is_file(), "the update stopped early"
        service = project / ".claude" / "service"
        return {path.relative_to(service).as_posix() for path in service.rglob("*")
                if path.is_file() and path.name != ".compass-shipped"}

    project, _ = make_project("no-build")
    with monkeypatch.context() as patch:
        patch.setattr(platform, "machine", lambda: "riscv64")
        assert update(project) <= {"bin/manifest.json"}

    project, source_bin = make_project("canteiro")
    host = host_target()
    held = f"bin/{host}/{binary_name(host)}"
    for mark in ("first", "second"):
        contents = invent_builds(mark)
        write_build(source_bin, contents, present=TARGETS)
        assert update(project) == {"bin/manifest.json", held}, mark
        assert (project / ".claude" / "service" / held).read_bytes() == contents[host], mark
        assert (project / ".claude" / "service" / "bin" / "manifest.json").read_bytes() == (
            source_bin / "manifest.json").read_bytes(), mark
        assert not list((project / ".claude").rglob("*.rs")), mark
    found, reason = load_machine(project).find_binary()
    assert reason is None and Path(found).resolve() == (project / ".claude" / "service" / held).resolve(), reason

    project, source_bin = make_project("partial")
    (source_bin / host / binary_name(host)).unlink()
    update(project)


def test_install_service_copies_the_manifest_and_this_systems_binary(tmp_path, monkeypatch):
    """Adversarial where: the step the setup and update skills run copies all
    five binaries or the source, keeps an old binary under a new manifest, or
    fails on a system with no build and stops the skill."""
    def refuse_update(*args, **kwargs):
        raise AssertionError("an install step ran a whole update")

    def refuse_vault(*args, **kwargs):
        raise RuntimeError("an install step needs no vault")

    monkeypatch.setattr(self_update, "perform", refuse_update)
    monkeypatch.setattr(vaultlib, "find_vault_root", refuse_vault)
    plugin = tmp_path / "plugin casa é"
    (plugin / "service" / "src").mkdir(parents=True)
    (plugin / "service" / "src" / "main.rs").write_text("invented\n", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    dest = project / ".claude" / "service"

    def install_service():
        code = self_update.run(["--install-service", str(plugin), ".claude/service"])
        assert code == 0
        return {path.relative_to(dest).as_posix() for path in dest.rglob("*")
                if path.is_file() and path.name != ".compass-shipped"}

    write_build(plugin / "service" / "bin", invent_builds(), present=TARGETS)
    with monkeypatch.context() as patch:
        patch.setattr(platform, "machine", lambda: "riscv64")
        assert install_service() <= {"bin/manifest.json"}
    host = host_target()
    held = f"bin/{host}/{binary_name(host)}"
    for mark in ("first", "second"):
        contents = invent_builds(mark)
        write_build(plugin / "service" / "bin", contents, present=TARGETS)
        assert install_service() == {"bin/manifest.json", held}, mark
        assert (dest / held).read_bytes() == contents[host], mark
        assert (dest / "bin" / "manifest.json").read_bytes() == (
            plugin / "service" / "bin" / "manifest.json").read_bytes(), mark


def find_install_service_steps(skill):
    """The lines of the skill `skill` that install the service binary into the
    project."""
    text = (servicebin.REPO / "plugin" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    return [line for line in text.splitlines()
            if "self-update --install-service" in line and line.rstrip().endswith(".claude/service")]


@pytest.mark.parametrize("skill", ["setup", "update"])
def test_the_skill_installs_the_service_binary(skill):
    """Adversarial where: a project set up or updated by hand copies the CLI
    and no binary, because the skill's own copy steps never name it."""
    assert find_install_service_steps(skill), (
        f"the {skill} skill has no step that runs self-update --install-service into .claude/service")


# ----- the copy in the code home

def install(project, data, target):
    """An install of `data` as this system's binary."""
    contents = invent_builds()
    contents[target] = data
    write_build(project / ".claude" / "service" / "bin", contents, present=[target])
    return project / ".claude" / "service" / "bin" / target / binary_name(target)


@pytest.fixture(name="home")
def scratch_home(tmp_path, monkeypatch):
    home = tmp_path / "casa é"
    monkeypatch.setenv("COMPASS_HOME", str(home))
    return home


def list_copies(home):
    return sorted(path.name for path in (home / "service").iterdir())


def test_the_code_home_copy_is_made_once_and_made_again_when_lost(tmp_path, home):
    """Adversarial where: each start writes the copy again (a running service
    makes that fail on Windows), a folder whose binary is gone is handed out,
    a copy cannot be executed, or a refused binary is copied all the same."""
    target = host_target()
    data = invent_builds("held")[target]
    installed = install(tmp_path / "project", data, target)
    machine = load_machine(tmp_path / "project")

    folder = Path(machine.code_home())
    assert folder.resolve() == (home / "service" / sha256(data)).resolve()
    copy = folder / binary_name(target)
    assert copy.read_bytes() == data
    assert list_copies(home) == [sha256(data)], "a temporary folder is left"
    if os.name != "nt":
        assert os.access(copy, os.X_OK), "the copy cannot be run"

    old = 1_600_000_000
    os.utime(copy, (old, old))
    assert Path(machine.code_home()) == Path(folder)
    assert int(copy.stat().st_mtime) == old, "the copy was written again"

    copy.unlink()
    remade = Path(machine.code_home())
    assert (remade, copy.read_bytes()) == (folder, data), "the lost binary was not copied again"

    installed.write_bytes(data[:-1])
    assert machine.code_home() is None
    assert list_copies(home) in ([], [sha256(data)]), "a refused binary was copied"


CHILD = """
import importlib.util, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
spec = importlib.util.spec_from_file_location("installed_reviewmachine", sys.argv[2])
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
Path(sys.argv[4]).write_text("ready", encoding="utf-8")
deadline = time.monotonic() + 60
while not Path(sys.argv[3]).exists() and time.monotonic() < deadline:
    time.sleep(0.002)
print(module.code_home())
"""


def test_clients_that_start_at_once_share_one_copy(tmp_path, home):
    """Adversarial where: the second rename onto the finished folder raises,
    two clients write one temporary file, or one client removes the folder
    another is building."""
    target = host_target()
    data = os.urandom(4 * 1048576)
    install(tmp_path / "project", data, target)
    machine = load_machine(tmp_path / "project")
    go = tmp_path / "go"
    ready = [tmp_path / f"ready-{number}" for number in range(8)]
    environment = dict(os.environ, PYTHONIOENCODING="utf-8")
    clients = [subprocess.Popen(
        [sys.executable, "-c", CHILD, str(MACHINE_PY.parent), machine.__file__, str(go), str(mark)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment, encoding="utf-8",
        errors="replace", creationflags=NO_WINDOW) for mark in ready]
    try:
        deadline = time.monotonic() + 30
        while not all(mark.exists() for mark in ready):
            assert time.monotonic() < deadline and all(c.poll() is None for c in clients), "a client never began"
            time.sleep(0.01)
        go.write_text("go", encoding="utf-8")
        answers = [client.communicate(timeout=60) for client in clients]
    finally:
        for client in clients:
            if client.poll() is None:
                client.kill()
                client.communicate()
    failed = [err[-1500:] for client, (_, err) in zip(clients, answers) if client.returncode]
    assert not failed, failed[0]
    folders = {Path(out.strip()).resolve() for out, _ in answers}
    assert folders == {(home / "service" / sha256(data)).resolve()}
    assert (home / "service" / sha256(data) / binary_name(target)).read_bytes() == data
    assert list_copies(home) == [sha256(data)]


def free_port():
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port >= 10000:
            return port


@contextlib.contextmanager
def serve_from(binary, scratch):
    """The service run from `binary`, listening, and stopped by its handle."""
    scratch.mkdir()
    port = free_port()
    process = subprocess.Popen(
        [str(binary), "serve", "--home", str(scratch), "--port", str(port)], cwd=str(scratch),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        deadline = time.monotonic() + 20
        while True:
            assert process.poll() is None, f"serve exited {process.returncode}"
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                assert time.monotonic() < deadline, f"nothing listens on port {port}"
                time.sleep(0.05)
        yield process
    finally:
        process.kill()
        process.wait()


@pytest.mark.parametrize("recorded", [
    pytest.param(True, id="its pid is recorded"),
    pytest.param(False, id="no pid is recorded and Windows refuses the removal", marks=pytest.mark.skipif(
        sys.platform != "win32", reason="only Windows refuses to remove a running binary")),
])
def test_a_copy_a_service_runs_from_stays_and_unused_copies_go(tmp_path, home, recorded):
    """Adversarial where: an update cannot write the installed binary because
    the service holds it (run in place, or a hard link), a refused removal
    raises or leaves half a copy, the copy of a stopped service is kept for
    ever, or the cleanup removes what else the Compass home holds."""
    real = servicebin.build_host_binary().read_bytes()
    target = host_target()
    installed = install(tmp_path / "project", real, target)
    machine = load_machine(tmp_path / "project")
    used = Path(machine.code_home())
    assert used.name == sha256(real)
    asset = used / "assets" / "page.html"
    asset.parent.mkdir()
    asset.write_text("<p>invented</p>\n", encoding="utf-8")
    projects = home / "projects.json"
    projects.write_text('{"projects": {}}\n', encoding="utf-8")
    unused = home / "service" / ("0" * 64)
    unused.mkdir()
    (unused / binary_name(target)).write_bytes(b"an older build\n")

    newer = invent_builds("newer")[target]
    with serve_from(used / binary_name(target), tmp_path / "run") as process:
        if recorded:
            record_process(used, process.pid)
        update = tmp_path / "update"
        update.write_bytes(newer)
        shutil.copy2(update, installed)
        install(tmp_path / "project", newer, target)
        fresh = Path(machine.code_home())
        assert fresh.name == sha256(newer)
        assert (fresh / binary_name(target)).read_bytes() == newer
        assert not unused.exists(), "a copy no service runs from was kept"
        assert (used / binary_name(target)).read_bytes() == real, "the running copy was touched"
        assert asset.is_file(), "a file of the running copy was removed"
        assert process.poll() is None
    assert projects.read_text(encoding="utf-8") == '{"projects": {}}\n'

    deadline = time.monotonic() + 10
    while used.exists() and time.monotonic() < deadline:
        machine.code_home()
        time.sleep(0.1)
    assert list_copies(home) == [sha256(newer)], "the copy of the stopped service was kept"


def record_process(copy, pid):
    (copy / "pids").mkdir(exist_ok=True)
    (copy / "pids" / str(pid)).write_text(str(pid), encoding="utf-8")


@contextlib.contextmanager
def waiting_process():
    """A process that runs until it is stopped by its handle."""
    process = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        yield process
    finally:
        process.kill()
        process.wait()
        process.stdin.close()


# name: (what the copy's `pids` folder records, whether the copy stays)
PID_ROWS = {
    "a live process": (["live"], True),
    "a stopped process": (["stopped"], False),
    "a stopped process and a live one": (["stopped", "live"], True),
    "a file that names no process, beside a live one": (["notes.txt", "live"], True),
    "a file that names no process": (["notes.txt"], False),
    "an empty pids folder": ([], False),
    "no pids folder": (None, False),
}


def test_a_copy_is_kept_while_a_recorded_process_is_alive(tmp_path, home):
    """Adversarial where: only the first record is read, a stopped process
    counts as alive, a stray file raises, asking whether a process is alive
    stops it, or a kept copy loses files. No copy here runs its own binary, so
    nothing but its record keeps it."""
    target = host_target()
    data = invent_builds("current")[target]
    install(tmp_path / "project", data, target)
    machine = load_machine(tmp_path / "project")
    current = sha256(data)
    copies = {name: home / "service" / f"{number:064x}" for number, name in enumerate(PID_ROWS)}
    held = (binary_name(target), "assets/page.html")

    with waiting_process() as stopped:
        pass
    with waiting_process() as live:
        pids = {"live": str(live.pid), "stopped": str(stopped.pid), "notes.txt": "notes.txt"}
        for name, (records, _) in PID_ROWS.items():
            for relative in held:
                path = copies[name] / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"invented\n")
            if records is not None:
                (copies[name] / "pids").mkdir()
                for record in records:
                    (copies[name] / "pids" / pids[record]).write_text(pids[record], encoding="utf-8")

        assert Path(machine.code_home()).name == current
        kept = {name for name, folder in copies.items() if folder.exists()}
        assert kept == {name for name, (_, stays) in PID_ROWS.items() if stays}
        assert set(list_copies(home)) == {current} | {copies[name].name for name in kept}
        for name in kept:
            assert all((copies[name] / relative).is_file() for relative in held), f"{name}: the copy lost a file"
        assert live.poll() is None, "asking about the process stopped it"

    machine.code_home()
    assert list_copies(home) == [current], "a copy outlived its processes"


# ----- the committed builds

SOURCE_PATHS = ("src", "Cargo.toml", "Cargo.lock")


def git(folder, *args, when=None):
    environment = dict(os.environ)
    if when is not None:
        environment.update(GIT_COMMITTER_DATE=f"{when} +0000", GIT_AUTHOR_DATE=f"{when} +0000")
    return subprocess.run(
        ["git", "-C", str(folder), "-c", "user.name=Ana", "-c", "user.email=ana@example.invalid",
         "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=environment, creationflags=NO_WINDOW)


def read_git(folder, *args):
    done = git(folder, *args)
    assert done.returncode == 0, done.stderr
    return done.stdout


def find_newer_sources(service):
    """The source files of the crate at `service` that are newer than the
    oldest stamp of its manifest. An uncommitted file is as new as its
    modification time. A committed one is as new as its commit, and is covered
    when the manifest is committed with it or after it, so that the times a
    checkout gives its files do not count."""
    manifest = json.loads((service / "bin" / "manifest.json").read_text(encoding="utf-8"))
    stamp = min(max(int(entry["stamp"]["time"]), int(entry["stamp"].get("edited") or 0))
                for entry in manifest.values())
    top = Path(read_git(service, "rev-parse", "--show-toplevel").strip())
    newer = []
    status = read_git(service, "status", "--porcelain", "-z", "--untracked-files=all", "--", *SOURCE_PATHS)
    entries = iter(status.split("\0"))
    for entry in entries:
        if not entry:
            continue
        if entry[0] in "RC":
            next(entries)
        path = top / entry[3:]
        seen = path
        while not seen.exists():
            seen = seen.parent
        if int(seen.stat().st_mtime) > stamp:
            newer.append(entry[3:])
    last = read_git(service, "log", "-1", "--format=%H %ct", "--", *SOURCE_PATHS).split()
    if last and int(last[1]) > stamp:
        shipped = read_git(service, "log", "-1", "--format=%H", "--", "bin/manifest.json").strip()
        changed = read_git(service, "status", "--porcelain", "--", "bin/manifest.json").strip()
        if changed or not shipped or git(service, "merge-base", "--is-ancestor", last[0], shipped).returncode:
            newer.append(f"commit {last[0][:10]}")
    return newer


BUILT_AT = 1_600_000_000


def make_shipped_crate(folder):
    """A repository whose sources are committed, then a manifest stamped with
    that commit."""
    service = folder / "plugin" / "service"
    for name in ("src/main.rs", "Cargo.toml", "Cargo.lock"):
        path = service / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name}\n", encoding="utf-8")
    read_git(folder, "init", "--quiet")
    read_git(folder, "add", "--", "plugin")
    assert git(folder, "commit", "--quiet", "-m", "Add the crate", when=BUILT_AT).returncode == 0
    ship(service, time=BUILT_AT, edited=None)
    read_git(folder, "add", "--", "plugin")
    assert git(folder, "commit", "--quiet", "-m", "Ship the builds", when=BUILT_AT + 10).returncode == 0
    return service


def ship(service, time, edited):
    manifest = write_build(service / "bin", invent_builds(), present=[])
    for entry in manifest.values():
        entry["stamp"] = {"commit": "a" * 40, "time": time, "edited": edited}
    (service / "bin" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def touch(path, when):
    with open(path, "a", encoding="utf-8", newline="\n") as out:
        out.write("// changed\n")
    os.utime(path, (when, when))


def commit_all(service, when):
    read_git(service, "add", "--all", "--", ".")
    assert git(service, "commit", "--quiet", "-m", "Change the crate", when=when).returncode == 0


def fresh_checkout(service):
    for name in ("src/main.rs", "Cargo.toml", "Cargo.lock"):
        os.utime(service / name, (BUILT_AT + 9000, BUILT_AT + 9000))


def commit_after_the_ship(service):
    touch(service / "src" / "main.rs", BUILT_AT - 100)
    commit_all(service, BUILT_AT + 500)


def build_then_commit_together(service):
    touch(service / "src" / "main.rs", BUILT_AT + 100)
    ship(service, time=BUILT_AT, edited=BUILT_AT + 100)
    commit_all(service, BUILT_AT + 500)


def ship_one_system_late(service):
    touch(service / "src" / "main.rs", BUILT_AT + 50)
    ship(service, time=BUILT_AT, edited=BUILT_AT + 50)
    _edit_manifest(service / "bin", lambda m: m[MACOS_ARM]["stamp"].update(edited=None))


STALE_ROWS = [
    ("as shipped", lambda s: None, False),
    ("a fresh checkout, every file time later than the stamp", fresh_checkout, False),
    ("built from uncommitted sources, then committed with them", build_then_commit_together, False),
    ("an edited source file", lambda s: touch(s / "src" / "main.rs", BUILT_AT + 1), True),
    ("an edited Cargo.toml", lambda s: touch(s / "Cargo.toml", BUILT_AT + 1), True),
    ("an edited Cargo.lock", lambda s: touch(s / "Cargo.lock", BUILT_AT + 1), True),
    ("a new source file", lambda s: (s / "src" / "extra.rs").write_text("// new\n", encoding="utf-8"), True),
    ("a removed source file", lambda s: (s / "src" / "main.rs").unlink(), True),
    ("a source committed after the ship, with an old file time", commit_after_the_ship, True),
    ("one system's build older than the other four", ship_one_system_late, True),
]


def test_the_manifest_is_no_older_than_the_sources(tmp_path):
    """Adversarial where: a changed source ships no new binary and nothing
    fails, or the check reads file times alone and fails on every clone."""
    for number, (name, change, stale) in enumerate(STALE_ROWS):
        service = make_shipped_crate(tmp_path / str(number))
        change(service)
        assert bool(find_newer_sources(service)) is stale, f"{name}: {find_newer_sources(service)}"
    assert (BIN / "manifest.json").is_file(), f"{BIN / 'manifest.json'} is missing: no build is shipped"
    assert find_newer_sources(servicebin.SERVICE) == [], (
        "the shipped binaries are older than their source: run python plugin/service/build.py --all --ship")


def read_version(binary):
    """`--version` as `(protocol, commit, time, edited)`."""
    done = subprocess.run([str(binary), "--version"], capture_output=True, text=True, encoding="utf-8",
                          timeout=10, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr
    fields = dict(line.split(" ", 1) for line in done.stdout.splitlines()[1:])
    commit, stamped = fields["commit"].split()
    return int(fields["protocol"]), commit, int(stamped), int(fields.get("edited") or 0)


def check_shipped(folder):
    """Fails unless `folder` holds the five binaries its manifest names, each
    built for the system of its folder, and no other file. Returns the
    manifest."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert sorted(manifest) == sorted(TARGETS)
    held = {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()}
    assert held == {"manifest.json"} | {f"{target}/{binary_name(target)}" for target in TARGETS}
    for target, entry in manifest.items():
        assert entry["file"] == f"{target}/{binary_name(target)}", target
        data = (folder / entry["file"]).read_bytes()
        assert (entry["size"], entry["sha256"]) == (len(data), sha256(data)), target
        system = "windows" if "windows" in target else "linux" if "linux" in target else "macos"
        assert read_system(data) == (system, target.split("-")[0]), target
    return manifest


POSIX_TARGETS = tuple(target for target in TARGETS if target != WINDOWS)


def read_posix_modes(repo):
    """The git mode of each Linux and macOS binary in the index of `repo`, or
    None for one the index does not hold."""
    listing = read_git(repo, "ls-files", "-s", "--", "plugin/service/bin")
    modes = {line.split("\t")[1]: line.split()[0] for line in listing.splitlines()}
    return {target: modes.get(f"plugin/service/bin/{target}/{binary_name(target)}") for target in POSIX_TARGETS}


def read_stamp(entry):
    stamp = entry["stamp"]
    return entry["protocol"], stamp["commit"], int(stamp["time"]), int(stamp.get("edited") or 0)


def test_the_committed_binaries_are_the_ones_the_manifest_names():
    """Adversarial where: a binary was rebuilt without its manifest entry, one
    system's build is from another source than the rest, the manifest stamps a
    time the binary does not carry, it names a folder of the build machine, or
    a Linux or macOS binary is committed with no executable bit."""
    assert (BIN / "manifest.json").is_file(), f"{BIN / 'manifest.json'} is missing: no build is shipped"
    manifest = check_shipped(BIN)
    assert len({read_stamp(entry) for entry in manifest.values()}) == 1, "the five builds differ in stamp"
    host = host_target()
    assert read_version(BIN / manifest[host]["file"]) == read_stamp(manifest[host])
    text = (BIN / "manifest.json").read_text(encoding="utf-8")
    for private in ("Users", "\\\\", servicebin.REPO.as_posix()):
        assert private not in text, f"the manifest holds {private!r}"
    assert read_posix_modes(servicebin.REPO) == dict.fromkeys(POSIX_TARGETS, "100755")


def test_ship_is_refused_with_host(tmp_path):
    """Adversarial where: `--host --ship` builds and writes one system's binary
    into the shipped set, which leaves the other four stale."""
    service = tmp_path / "plugin" / "service"
    service.mkdir(parents=True)
    shutil.copyfile(servicebin.BUILD_PY, service / "build.py")
    done = subprocess.run([sys.executable, str(service / "build.py"), "--host", "--ship"], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120, creationflags=NO_WINDOW)
    assert done.returncode == 2, done.stderr
    assert "--ship" in done.stderr and "unrecognized" not in done.stderr, done.stderr
    assert [path.name for path in service.iterdir()] == ["build.py"]


EDITED_AT = 1_900_000_000

BUILD_WRAPPER = """
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("copied_build", sys.argv[1])
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
home = build.find_build_home()
shared = Path(sys.argv[2]) if home is None else home / "target-copied-crate-@CHECKOUT@"
build.find_target_dir = lambda _: shared
sys.argv = [sys.argv[1], *sys.argv[3:]]
build.main()
""".replace("@CHECKOUT@", hashlib.sha256(str(servicebin.REPO).encode("utf-8")).hexdigest()[:12])


def test_ship_writes_the_five_binaries_and_the_manifest(tmp_path):
    """Adversarial where: the host binary is shipped five times, the manifest's
    stamp is read apart from the one compiled in (an edited build stamped as
    its commit), a first ship leaves the untracked Linux and macOS binaries
    with no executable bit, or a build without `--ship` overwrites the shipped
    files."""
    reason = find_missing_tools()
    if reason:
        pytest.skip(reason)
    repo = tmp_path / "copia"
    service = copy_crate(repo)
    read_git(repo, "rm", "-r", "--quiet", "--ignore-unmatch", "plugin/service/bin")
    read_git(repo, "commit", "--quiet", "--allow-empty", "-m", "Ship no build")
    main = service / "src" / "main.rs"
    touch(main, EDITED_AT)

    def build(*flags):
        done = subprocess.run(
            [sys.executable, "-c", BUILD_WRAPPER, str(service / "build.py"), str(tmp_path / "target"), *flags],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
            creationflags=NO_WINDOW)
        assert done.returncode == 0, f"build.py {' '.join(flags)}: {done.stderr[-3000:]}"

    build("--all", "--ship")
    manifest = check_shipped(service / "bin")
    assert read_posix_modes(repo) == dict.fromkeys(POSIX_TARGETS, "100755")
    commit, committed = read_git(repo, "log", "-1", "--format=%H %ct").split()
    expected = (commit, int(committed), EDITED_AT)
    assert {target: read_stamp(entry)[1:] for target, entry in manifest.items()} == dict.fromkeys(TARGETS, expected)
    host = host_target()
    assert read_version(service / "bin" / manifest[host]["file"]) == read_stamp(manifest[host])

    def snapshot():
        return {path.relative_to(service).as_posix(): sha256(path.read_bytes())
                for path in (service / "bin").rglob("*") if path.is_file()}

    shipped = snapshot()
    touch(main, EDITED_AT + 60)
    build("--host")
    assert snapshot() == shipped, "a build without --ship changed the shipped files"
