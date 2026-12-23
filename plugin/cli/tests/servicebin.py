"""The review service binary of the crate at `plugin/service/`, for tests.

`build_host_binary()` returns the binary for this system. It runs
`plugin/service/build.py --host` once per test run, and only when the hash of
`src/`, `Cargo.toml`, `Cargo.lock`, `.cargo/config.toml`,
`rust-toolchain.toml` and `build.py` differs from the one the last build
recorded, or the recorded binary is missing or changed since. The binary's path
is read from the build's output, which prints it as a whole path on one line.
A build that cannot run fails the test with the reason.

`build_command(binary)` runs a copy of the binary in a scratch folder of the
run. On Windows the file of a running program cannot be replaced, so a service
started from the cargo target folder would fail the next link there.
"""

import atexit
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SERVICE = REPO / "plugin" / "service"
BUILD_PY = SERVICE / "build.py"
BUILD_INPUTS = ("Cargo.toml", "Cargo.lock", ".cargo/config.toml", "rust-toolchain.toml", "build.py")
RECORD = SERVICE / "target" / "test-build.json"
BINARY_NAME = re.compile(r"compass-review-service(?:\.exe)?(?![\w.-])")
PATH_START = re.compile(r"[A-Za-z]:[\\/]|/")
BUILD_SECONDS = 900

_built = {}
_copies = {}


def compute_source_hash():
    """The hash of every file under `src/` and of each other file a build
    reads."""
    files = sorted(p for p in (SERVICE / "src").rglob("*") if p.is_file())
    files += [SERVICE / name for name in BUILD_INPUTS]
    digest = hashlib.sha256()
    for path in files:
        data = path.read_bytes() if path.is_file() else b""
        digest.update(f"{path.relative_to(SERVICE).as_posix()} {len(data)}\n".encode())
        digest.update(data)
    return digest.hexdigest()


def find_printed_binaries(output):
    """The existing service binaries whose whole paths `output` prints, in the
    order printed."""
    found = []
    for line in output.splitlines():
        for name in BINARY_NAME.finditer(line):
            for start in PATH_START.finditer(line, 0, name.start()):
                path = Path(line[start.start():name.end()])
                if path.is_absolute() and path.is_file():
                    if path not in found:
                        found.append(path)
                    break
    return found


def run_build(flag, seconds=BUILD_SECONDS):
    """The output of `build.py <flag>`; fails the test when it does not exit 0."""
    if not BUILD_PY.is_file():
        pytest.fail(f"{BUILD_PY} is missing: the review service has no build script", pytrace=False)
    try:
        done = subprocess.run([sys.executable, str(BUILD_PY), flag], cwd=str(REPO), capture_output=True,
                              timeout=seconds)
    except subprocess.TimeoutExpired:
        pytest.fail(f"build.py {flag} did not end within {seconds} s", pytrace=False)
    out = done.stdout.decode("utf-8", "replace")
    if done.returncode:
        err = done.stderr.decode("utf-8", "replace")
        pytest.fail(f"build.py {flag} exited {done.returncode}:\n{out[-2000:]}\n{err[-4000:]}", pytrace=False)
    return out


def _file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _recorded(source):
    try:
        record = json.loads(RECORD.read_text(encoding="utf-8"))
        path = Path(record["binary"])
        if record["source"] == source and _file_hash(path) == record["sha256"]:
            return path
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _build():
    if shutil.which("cargo") is None:
        pytest.fail("cargo is not on PATH, so the review service cannot be built "
                    "(install the toolchain that plugin/service/rust-toolchain.toml names)", pytrace=False)
    if not BUILD_PY.is_file():
        pytest.fail(f"{BUILD_PY} is missing: the review service has no build script", pytrace=False)
    source = compute_source_hash()
    held = _recorded(source)
    if held is not None:
        return held
    out = run_build("--host")
    found = find_printed_binaries(out)
    if not found:
        pytest.fail("build.py --host printed no path of an existing compass-review-service binary:\n"
                    + out[-2000:], pytrace=False)
    path = found[-1]
    # A build writes Cargo.lock when it is absent, so the hash is taken again.
    RECORD.parent.mkdir(parents=True, exist_ok=True)
    RECORD.write_text(json.dumps({"source": compute_source_hash(), "binary": str(path), "sha256": _file_hash(path)}),
                      encoding="utf-8")
    return path


def build_host_binary():
    """The service binary for this system, built at most once per run; a build
    that failed fails every later caller with the same reason."""
    if not _built:
        try:
            _built["path"] = _build()
        except pytest.fail.Exception as failure:
            _built["failure"] = str(failure.msg)
    if "failure" in _built:
        pytest.fail(_built["failure"], pytrace=False)
    return _built["path"]


def build_command(binary):
    """The start of the command line that runs `binary`: its copy in a scratch
    folder, made at the first call and the same one for the rest of the run."""
    if binary not in _copies:
        folder = Path(tempfile.mkdtemp(prefix="compass-test-service-"))
        atexit.register(shutil.rmtree, folder, True)
        _copies[binary] = Path(shutil.copy2(binary, folder))
    return [str(_copies[binary])]
