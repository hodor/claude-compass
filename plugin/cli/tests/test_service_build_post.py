"""`plugin/service/build.py`, and the test helper `servicebin.py` that decides
when to run it.

Adversarial themes: a binary that names the machine that built it in a spelling
the check does not look for, a build of uncommitted sources that claims to be
its commit, and a stale binary under test after what it is built from changed.

The stamp and planted-path builds run on a copy of the crate in a scratch git
repository, with one target folder they all share. The build under a running
service builds the crate itself, in the target folder of the binary under test.
"""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests import servicebin
from tests.test_service_build import run_service

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STAMPED = 1_900_000_000


def load_build():
    spec = importlib.util.spec_from_file_location("compass_service_build", servicebin.BUILD_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ----- the path check

HELD = {
    "the checkout": lambda checkout, home: str(checkout),
    "the checkout with forward slashes": lambda checkout, home: str(checkout).replace("\\", "/"),
    "the checkout in capitals": lambda checkout, home: str(checkout).upper(),
    "the home folder": lambda checkout, home: str(home),
    "the user's name alone": lambda checkout, home: "built by mandacaru",
    "another user's folder": lambda checkout, home: "C:\\Users\\jurema\\.cargo\\registry",  # privacy: fixture
    "another user's folder with forward slashes": lambda checkout, home: "C:/Users/jurema/.cargo/registry",  # privacy: fixture
    "another user's folder on a Mac": lambda checkout, home: "/Users/jurema/.cargo/registry",  # privacy: fixture
}


@pytest.fixture(name="machine")
def invent_machine(tmp_path, monkeypatch):
    """`(build module, checkout, home, private strings)` of an invented
    machine."""
    home = tmp_path / "Users" / "mandacaru"
    checkout = tmp_path / "work" / "canteiro"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    build = load_build()
    return build, checkout, home, build.list_private_strings([checkout])


def write_binary(folder, text):
    path = folder / "compass-review-service"
    path.write_bytes(b"MZ\x90\0" + text.encode("utf-8") + b"\0tail")
    return path


@pytest.mark.parametrize("name", list(HELD))
def test_a_binary_that_names_the_building_machine_fails_the_build(machine, tmp_path, name):
    """Adversarial where: the check looks for one spelling of a path (one
    separator, one letter case) and passes a binary that holds another."""
    build, checkout, home, private = machine
    binary = write_binary(tmp_path, HELD[name](checkout, home))
    with pytest.raises(SystemExit) as stop:
        build.check_private(binary, private)
    assert "holds paths or names of this machine" in str(stop.value)


def test_a_binary_with_only_the_short_names_passes(machine, tmp_path):
    """Adversarial where: a string every binary may hold, such as a short
    folder name or the word Users, fails a clean build."""
    build, _, _, private = machine
    text = "compass\\plugin\\service\\src\\main.rs cargo/registry/mio rust/lib target/release Users of this file"
    build.check_private(write_binary(tmp_path, text), private)


# ----- the stamp of uncommitted sources

def run_git(folder, *args):
    done = subprocess.run(["git", "-C", str(folder), "-c", "user.name=Ana", "-c", "user.email=ana@example.invalid",
                           "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, encoding="utf-8", creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def copy_crate(folder):
    """A committed git repository at `folder` holding a copy of the crate; its
    service folder."""
    service = folder / "plugin" / "service"
    shutil.copytree(servicebin.SERVICE, service, ignore=shutil.ignore_patterns("target", "__pycache__"),
                    copy_function=shutil.copyfile)
    run_git(folder, "init", "--quiet")
    run_git(folder, "add", "--", "plugin")
    run_git(folder, "commit", "--quiet", "-m", "Add the crate")
    return service


def edit(path, addition="\n// edited\n"):
    with open(path, "a", encoding="utf-8", newline="\n") as out:
        out.write(addition)


def change_sources(service, name):
    """Make the change `name` and return the file whose time the stamp takes,
    or None."""
    if name == "a changed source":
        edit(service / "src" / "http.rs")
        return service / "src" / "http.rs"
    if name == "an untracked source":
        (service / "src" / "extra.rs").write_text("// new\n", encoding="utf-8")
        return service / "src" / "extra.rs"
    if name == "a staged change to Cargo.toml":
        edit(service / "Cargo.toml", "\n# edited\n")
        run_git(service, "add", "--", "Cargo.toml")
        return service / "Cargo.toml"
    if name == "a changed link flag file":
        edit(service / ".cargo" / "config.toml", "\n# edited\n")
        return service / ".cargo" / "config.toml"
    if name == "a removed source":
        (service / "src" / "watch.rs").unlink()
    if name == "a file beside the sources":
        (service / "notes.txt").write_text("to read\n", encoding="utf-8")
    return None


@pytest.mark.parametrize("name, edited", [
    ("nothing changed", False),
    ("a file beside the sources", False),
    ("a changed source", True),
    ("an untracked source", True),
    ("a staged change to Cargo.toml", True),
    ("a changed link flag file", True),
    ("a removed source", True),
])
def test_the_stamp_is_edited_only_for_uncommitted_sources(tmp_path, monkeypatch, name, edited):
    """Adversarial where: a build of uncommitted sources reads as a build of its
    commit (an untracked, staged or removed file missed), or any stray file
    marks a clean build edited."""
    build = load_build()
    service = copy_crate(tmp_path)
    monkeypatch.setattr(build, "SERVICE", service)
    changed = change_sources(service, name)
    if changed is not None:
        os.utime(changed, (STAMPED, STAMPED))
    stamp = build.read_code_stamp()
    commit, sent = run_git(tmp_path, "log", "-1", "--format=%H %ct").split()
    assert (stamp["COMPASS_STAMP_COMMIT"], stamp["COMPASS_STAMP_TIME"]) == (commit, sent)
    assert bool(stamp["COMPASS_STAMP_EDITED"]) is edited
    if changed is not None:
        assert stamp["COMPASS_STAMP_EDITED"] == str(STAMPED)


# ----- a whole build

BUILD_WRAPPER = """
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("copied_build", sys.argv[1])
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
home = build.find_build_home()
shared = Path(sys.argv[2]) if home is None else home / "target-copied-crate-@CHECKOUT@"
build.find_target_dir = lambda _: shared
sys.argv = [sys.argv[1], "--host"]
build.main()
""".replace("@CHECKOUT@", hashlib.sha256(str(servicebin.REPO).encode("utf-8")).hexdigest()[:12])


def build_copy(service, tmp_path):
    return subprocess.run(
        [sys.executable, "-c", BUILD_WRAPPER, str(service / "build.py"), str(tmp_path / "target")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, creationflags=NO_WINDOW)


def test_a_built_binary_says_it_is_edited_and_a_planted_path_fails_the_build(tmp_path):
    """Adversarial where: the edited time reaches the build's environment but
    not the binary, or a path the compiler does not rewrite (a manifest folder
    compiled into a string) passes the check."""
    if shutil.which("cargo") is None:
        pytest.fail("cargo is not on PATH, so the review service cannot be built", pytrace=False)
    repo = tmp_path / "copia"
    service = copy_crate(repo)
    main = service / "src" / "main.rs"
    edit(main)
    os.utime(main, (STAMPED, STAMPED))
    done = build_copy(service, tmp_path)
    assert done.returncode == 0, done.stderr[-3000:]
    (binary,) = servicebin.find_printed_binaries(done.stdout)
    version = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=10,
                             creationflags=NO_WINDOW).stdout.splitlines()
    assert f"edited {STAMPED}" in version, version
    assert run_git(repo, "rev-parse", "HEAD") in " ".join(version)

    start = "fn main() -> ExitCode {\n"
    planted = start + ('    if std::env::args_os().len() > 900 {\n'
                       '        let _ = print(env!("CARGO_MANIFEST_DIR"));\n    }\n')
    source = main.read_text(encoding="utf-8")
    assert start in source
    main.write_text(source.replace(start, planted), encoding="utf-8", newline="\n")
    done = build_copy(service, tmp_path)
    assert done.returncode != 0, "a binary holding the crate's folder passed"
    assert "holds paths or names of this machine" in done.stderr, done.stderr[-3000:]


# ----- a build while a service runs

STAMP_WRAPPER = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("restamped_build", sys.argv[1])
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
read = build.read_code_stamp
edited = sys.argv[2]
build.read_code_stamp = lambda: {**read(), "COMPASS_STAMP_EDITED": edited}
sys.argv = [sys.argv[1], "--host"]
build.main()
"""


def test_a_build_with_a_new_stamp_succeeds_while_a_service_of_the_tests_runs(tmp_path):
    """Adversarial where: a test's service runs from the cargo target folder,
    so the link that a new stamp asks for cannot replace the file (Windows
    refuses the removal with access denied)."""
    binary = servicebin.build_host_binary()
    with run_service(binary, tmp_path) as (_, process):
        try:
            done = subprocess.run(
                [sys.executable, "-c", STAMP_WRAPPER, str(servicebin.BUILD_PY), str(STAMPED)],
                cwd=str(servicebin.REPO), capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=servicebin.BUILD_SECONDS, creationflags=NO_WINDOW)
            assert done.returncode == 0, done.stderr[-3000:]
            (linked,) = servicebin.find_printed_binaries(done.stdout)
            version = subprocess.run([str(linked), "--version"], capture_output=True, text=True, timeout=10,
                                     creationflags=NO_WINDOW).stdout.splitlines()
            assert f"edited {STAMPED}" in version, version
            assert process.poll() is None, "the service ended during the build"
        finally:
            servicebin.run_build("--host")


# ----- when the helper builds again

@pytest.fixture(name="helper")
def stand_in_build(tmp_path, monkeypatch):
    """`servicebin` over an invented crate, its build replaced by one that
    writes a stand-in binary; `(crate folder, list of builds run)`."""
    service = tmp_path / "service"
    for name in ("src/main.rs", "Cargo.toml", "Cargo.lock", "rust-toolchain.toml", ".cargo/config.toml",
                 "rustfmt.toml", "build.py"):
        path = service / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name} one\n", encoding="utf-8")
    binary = tmp_path / "out" / "compass-review-service.exe"
    binary.parent.mkdir()
    builds = []

    def build(flag, seconds=None):
        builds.append(flag)
        binary.write_bytes(f"binary {len(builds)}".encode())
        return f"invented: {binary}  9 bytes\n"

    monkeypatch.setattr(servicebin, "SERVICE", service)
    monkeypatch.setattr(servicebin, "BUILD_PY", service / "build.py")
    monkeypatch.setattr(servicebin, "RECORD", service / "target" / "test-build.json")
    monkeypatch.setattr(servicebin, "run_build", build)
    return service, builds


def ask_for_binary(monkeypatch):
    """The binary as a new test run asks for it."""
    monkeypatch.setattr(servicebin, "_built", {})
    return servicebin.build_host_binary()


def change_crate(service, binary, name):
    rewrites = {"a source, same size": "src/main.rs", "Cargo.toml": "Cargo.toml", "Cargo.lock": "Cargo.lock",
                "the link flags in .cargo/config.toml": ".cargo/config.toml",
                "the pinned toolchain": "rust-toolchain.toml",
                "the build script": "build.py", "the format settings": "rustfmt.toml"}
    if name in rewrites:
        path = service / rewrites[name]
        path.write_text(f"{rewrites[name]} two\n", encoding="utf-8")
    elif name == "a new source":
        (service / "src" / "extra.rs").write_text("", encoding="utf-8")
    elif name == "a source touched, same bytes":
        os.utime(service / "src" / "main.rs", (STAMPED, STAMPED))
    elif name == "the binary replaced":
        binary.write_bytes(b"another")
    elif name == "the binary gone":
        binary.unlink()
    elif name == "the record cut short":
        record = service / "target" / "test-build.json"
        record.write_text(json.dumps({"source": "x"})[:-3], encoding="utf-8")


@pytest.mark.parametrize("name, builds_again", [
    ("nothing", False),
    ("a source touched, same bytes", False),
    ("the format settings", False),
    ("a source, same size", True),
    ("a new source", True),
    ("Cargo.toml", True),
    ("Cargo.lock", True),
    ("the binary replaced", True),
    ("the binary gone", True),
    ("the record cut short", True),
    ("the link flags in .cargo/config.toml", True),
    ("the pinned toolchain", True),
    ("the build script", True),
])
def test_the_binary_under_test_is_built_again_only_when_its_inputs_change(helper, monkeypatch, name, builds_again):
    """Adversarial where: the suite runs a binary built from other inputs than
    the ones in the tree, or builds again on every run."""
    service, builds = helper
    binary = ask_for_binary(monkeypatch)
    assert builds == ["--host"]
    change_crate(service, binary, name)
    assert ask_for_binary(monkeypatch) == binary
    assert len(builds) == (2 if builds_again else 1)
