"""The review service binary: the build for this system, and the copy of it in
the Compass home that a service runs from.

A Compass install holds `service/bin/` beside the folder of this module:
`manifest.json`, which names the file and SHA-256 of each target's binary, and
the binary of this system's target. A service runs from
`<COMPASS_HOME>/service/<sha256>/`, so an update of the install never writes a
file that a running service holds. A copy is in use while a process named by a
file `<copy>/pids/<pid>` is alive.
"""

import hashlib
import json
import os
import platform
import re
import shutil
import sys
import tempfile
from pathlib import Path

import proctree

BINARY = "compass-review-service"
SERVICE_BIN = Path(__file__).resolve().parent.parent / "service" / "bin"
MANIFEST = "manifest.json"

_WINDOWS = "x86_64-pc-windows-msvc"
# The target of each pair of `sys.platform` and `platform.machine()` in lower
# case. Windows on Arm runs the x64 binary.
TARGETS = {
    ("win32", "amd64"): _WINDOWS,
    ("win32", "arm64"): _WINDOWS,
    ("linux", "x86_64"): "x86_64-unknown-linux-musl",
    ("linux", "aarch64"): "aarch64-unknown-linux-musl",
    ("darwin", "x86_64"): "x86_64-apple-darwin",
    ("darwin", "arm64"): "aarch64-apple-darwin",
}

_DIGEST = re.compile(r"[0-9a-f]{64}")
_PID = re.compile(r"[1-9][0-9]{0,8}")


def find_target():
    """`(target, None)` for the build this system runs, or `(None, reason)`."""
    system, processor = sys.platform, platform.machine()
    target = TARGETS.get((system, processor.lower()))
    if target is None:
        return None, f"no review service build for {system} on {processor or 'an unknown processor'}"
    return target, None


def find_build_file(target):
    """The path of `target`'s binary inside `service/bin`, with a forward
    slash."""
    return f"{target}/{BINARY}{'.exe' if 'windows' in target else ''}"


def _read_build():
    """`(path, bytes, SHA-256, None)` of this system's installed binary, or
    `(None, None, None, reason)`."""
    try:
        target, reason = find_target()
        if target is None:
            return None, None, None, reason
        manifest = SERVICE_BIN / MANIFEST
        try:
            entry = json.loads(manifest.read_text(encoding="utf-8"))[target]
            name, digest = entry["file"], entry["sha256"]
        except (OSError, ValueError, KeyError, TypeError) as error:
            return None, None, None, f"{manifest} gives no entry for {target}: {type(error).__name__}"
        if name != find_build_file(target) or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            return None, None, None, f"{manifest} names no file and SHA-256 of the {target} binary"
        binary = SERVICE_BIN / name
        data = binary.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            return None, None, None, f"{binary} differs from the SHA-256 in {manifest}"
        return binary, data, digest, None
    except Exception as error:  # a caller gets a reason, never a raise
        return None, None, None, f"the review service binary cannot be read: {error}"


def find_binary():
    """`(path, None)` of this system's installed binary, whose bytes match the
    manifest's SHA-256, or `(None, reason)`."""
    path, _, _, reason = _read_build()
    return path, reason


def _holds(binary, digest):
    try:
        return hashlib.sha256(binary.read_bytes()).hexdigest() == digest
    except OSError:
        return False


def _write_copy(folder, name, data, digest):
    """Puts an executable `name` holding `data`, whose SHA-256 is `digest`, into
    `folder`. The folder is built under a temporary name and renamed into place.
    Where that rename is refused, the file is moved into the folder, unless the
    folder already holds it."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".new-", dir=folder.parent))
    try:
        binary = staging / name
        binary.write_bytes(data)
        binary.chmod(0o755)
        try:
            os.rename(staging, folder)
        except OSError:
            if not _holds(folder / name, digest):
                folder.mkdir(exist_ok=True)
                try:
                    os.replace(binary, folder / name)
                except OSError:
                    # Windows refuses to replace a file that another client,
                    # which has just put it there, is reading.
                    if not _holds(folder / name, digest):
                        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _is_live(record):
    return bool(_PID.fullmatch(record)) and proctree.is_running(int(record))


def _is_in_use(folder):
    try:
        records = [entry.name for entry in (folder / "pids").iterdir()]
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return any(_is_live(record) for record in records)


def _remove_unused_copies(root, kept):
    """Removes each copy under `root`, other than `kept`, that no live process
    uses. A copy is a folder named by a SHA-256. Its binary goes first, so where
    the removal of a running binary is refused the copy stays whole."""
    try:
        folders = list(root.iterdir())
    except OSError:
        return
    for folder in folders:
        if folder.name == kept or not _DIGEST.fullmatch(folder.name):
            continue
        try:
            if folder.is_symlink() or not folder.is_dir() or _is_in_use(folder):
                continue
            for name in (BINARY, BINARY + ".exe"):
                (folder / name).unlink(missing_ok=True)
        except OSError:
            continue
        shutil.rmtree(folder, ignore_errors=True)


def code_home():
    """The folder `<COMPASS_HOME>/service/<sha256>/` holding a copy of this
    system's binary, made when absent, or None when there is no binary to copy
    or the copy cannot be made. Copies that no live process uses are removed."""
    path, data, digest, _ = _read_build()
    if path is None:
        return None
    try:
        home = os.environ.get("COMPASS_HOME", "").strip() or Path.home() / ".compass"
        root = Path(home) / "service"
        folder = root / digest
        if not _holds(folder / path.name, digest):
            _write_copy(folder, path.name, data, digest)
    except (OSError, RuntimeError):
        return None
    _remove_unused_copies(root, digest)
    return folder
