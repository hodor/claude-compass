"""The machine's one review service as a client finds, starts and attaches to
it (`start`), and the binary it runs from: the build for this system, and the
copy of it in the Compass home.

`COMPASS_REVIEW_SERVICE=rust` selects this service; otherwise each project has
the Python service of `reviewserve`. `<COMPASS_HOME>/review-service.json`, which
the service writes, names its process, main port and secret. A client holds
`review-service.lock` beside it while it reads that record and starts a service:
across the copy of the binary, the start and the write of the process record.
The main port is `COMPASS_REVIEW_HOME_PORT`, else `HOME_PORT`, else the next
free one below it. A client that cannot attach a project starts that project's
Python service, and `review-service-<YYYY-MM>.log` in the Compass home says why.

A Compass install holds `service/bin/` beside the folder of this module:
`manifest.json`, which names the file and SHA-256 of each target's binary, and
the binary of this system's target. A service runs from
`<COMPASS_HOME>/service/<sha256>/`, so an update of the install never writes a
file that a running service holds. A copy is in use while a process named by a
file `<copy>/pids/<pid>` is alive. A copy is built in a `.new-*` folder beside
the copies, and one left by a client that stopped part way is removed once it is
`STAGING_SECONDS` old.
"""

import contextlib
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

import proctree

BINARY = "compass-review-service"
SERVICE_BIN = Path(__file__).resolve().parent.parent / "service" / "bin"
MANIFEST = "manifest.json"
STAGING_PREFIX = ".new-"
# Far longer than a client takes to write one binary.
STAGING_SECONDS = 3600
# How long a file operation that Windows refuses is tried again.
REFUSED_SECONDS = 2.0

SWITCH = "COMPASS_REVIEW_SERVICE"
HOME_PORT_VARIABLE = "COMPASS_REVIEW_HOME_PORT"
# Below the ports of the project services, which start at `reviewserve.DEFAULT_PORT`.
HOME_PORT = 8769
# How many ports, from the main port downward, a start tries.
HOME_PORT_TRIES = 10
RECORD_NAME = "review-service.json"
LOCK_NAME = "review-service.lock"
# The longest a client waits for the starts before its own.
LOCK_SECONDS = 60
# The longest a service takes to answer an attach, which can wait on the port record.
ATTACH_SECONDS = 30
# How long an attach answered 503, as by a service that is ending, is sent again.
BUSY_SECONDS = 20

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


class _NoService(Exception):
    """The machine's service cannot serve the project; the text says why."""


def find_compass_home():
    return Path(os.environ.get("COMPASS_HOME", "").strip() or Path.home() / ".compass")


def is_selected():
    """Whether `COMPASS_REVIEW_SERVICE` selects the machine's one service."""
    return os.environ.get(SWITCH) == "rust"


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


def retry_while_refused(action):
    """The result of `action`, run again for `REFUSED_SECONDS` while it meets a
    PermissionError: Windows refuses to move a file over one that is open."""
    deadline = time.monotonic() + REFUSED_SECONDS
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.01)


def _write_copy(folder, name, data, digest):
    """Puts an executable `name` holding `data`, whose SHA-256 is `digest`, into
    `folder`. The folder is built under a temporary name and renamed into place.
    Where that rename is refused, the file is moved into the folder, unless the
    folder already holds it, as after another client's write."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=folder.parent))
    try:
        binary = staging / name
        binary.write_bytes(data)
        binary.chmod(0o755)
        try:
            os.rename(staging, folder)
        except OSError:
            folder.mkdir(exist_ok=True)

            def put():
                if not _holds(folder / name, digest):
                    os.replace(binary, folder / name)

            retry_while_refused(put)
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


def _is_own_folder(path):
    """Whether `path` is a folder itself, and no link, junction or other reparse
    point, through which a removal would reach files elsewhere."""
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISDIR(info.st_mode) and not reparse


def _remove_unused_copies(root, kept):
    """Removes under `root` each copy, other than `kept`, that no live process
    uses, and each staging folder older than `STAGING_SECONDS`. A copy is a
    folder named by a SHA-256. Its binary goes first, so where the removal of a
    running binary is refused the copy stays whole."""
    try:
        folders = list(root.iterdir())
    except OSError:
        return
    for folder in folders:
        staging = folder.name.startswith(STAGING_PREFIX)
        if folder.name == kept or not (staging or _DIGEST.fullmatch(folder.name)):
            continue
        try:
            if not _is_own_folder(folder):
                continue
            if staging:
                if time.time() - folder.lstat().st_mtime < STAGING_SECONDS:
                    continue
            elif _is_in_use(folder):
                continue
            else:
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
        root = find_compass_home() / "service"
        folder = root / digest
        if not _holds(folder / path.name, digest):
            _write_copy(folder, path.name, data, digest)
    except (OSError, RuntimeError):
        return None
    _remove_unused_copies(root, digest)
    return folder


def log(message):
    """Append a line to the month's log in the Compass home."""
    now = datetime.datetime.now(datetime.timezone.utc)
    line = " ".join(str(message).splitlines())
    with contextlib.suppress(OSError, RuntimeError):
        home = find_compass_home()
        home.mkdir(parents=True, exist_ok=True)
        with open(home / f"review-service-{now:%Y-%m}.log", "a", encoding="utf-8", errors="backslashreplace") as file:
            file.write(f"{now:%Y-%m-%dT%H:%M:%SZ} {line}\n")


def start_selected(vault):
    """The `serve.json` of the service of the project of the `.compass` folder
    `vault`, started when none answers, or None when none starts: the machine's
    service when it is selected, else the project's Python service."""
    import reviewserve

    if is_selected():
        return start(vault)
    return reviewserve.start_detached(vault, reviewserve.default_port())


def start(vault):
    """The `serve.json` of a service that serves the project of the `.compass`
    folder `vault`, or None when none starts. A live service of the project's
    own that proves its secret keeps the project. Otherwise the project is
    attached to the machine's service, which is started when none answers, and
    where that fails the project's Python service is started. The project is
    listed in `projects.json`."""
    import reviewserve

    info = _find_own_service(vault)
    if info is None:
        try:
            info = _attach(vault)
        except (_NoService, OSError, RuntimeError) as why:
            log(f"{vault}: {why}; starting the project's Python service")
            info = reviewserve.start_detached(vault, reviewserve.default_port())
            if info is None:
                log(f"{vault}: the project's Python service did not start")
    if info is not None:
        _list_project(vault)
    return info


def _find_own_service(vault):
    """The `serve.json` of the project when it names a live process, other than
    the machine's service, that proves the project's secret; else None."""
    import reviewpost
    import reviewserve

    info = reviewserve.read_info(vault)
    if info is None or not reviewpost.is_alive(info["pid"]):
        return None
    record = _read_record()
    if record is not None and record["pid"] == info["pid"]:
        return None
    return info if reviewserve.probe_service(info) else None


def _list_project(vault):
    import reviewprojects

    try:
        reviewprojects.add(vault)
    except (OSError, ValueError, RuntimeError) as error:
        log(f"{vault}: the project is not listed: {error}")


def _read_record():
    """`{pid, port, secret}` of the machine record, or None when there is no
    whole one."""
    import reviewlib

    record = reviewlib.read_json(find_compass_home() / RECORD_NAME)
    if record is None:
        return None
    pid, port, secret = record.get("pid"), record.get("port"), record.get("secret")
    if not (type(pid) is int and pid > 0 and type(port) is int and 0 < port < 65536
            and isinstance(secret, str) and secret):
        return None
    return {"pid": pid, "port": port, "secret": secret}


def _ask_recorded_service():
    """`(record, challenge)` of the service the machine record names; the
    challenge is None unless that process is alive and proves the secret."""
    import reviewpost
    import reviewserve

    record = _read_record()
    if record is None or not reviewpost.is_alive(record["pid"]):
        return record, None
    return record, reviewserve.ask_service_challenge(record)


def _attach(vault):
    """Attach the project of `vault` to the machine's service and return its
    `serve.json`; `_NoService` when it is not attached."""
    import reviewserve

    give_up = None
    while True:
        with reviewserve.hold_file_lock(find_compass_home() / LOCK_NAME, LOCK_SECONDS):
            service, challenge = _ask_recorded_service()
            if challenge is None:
                service, challenge = _start_service()
        if not challenge:
            raise _NoService(f"the review service on port {service['port']} gives no challenge")
        answer = reviewserve.post_call(service, "attach", {"vault": os.path.abspath(vault)}, challenge,
                                       ATTACH_SECONDS)
        if answer is None:
            raise _NoService(f"the review service on port {service['port']} dropped the attach")
        if answer[0] == 200:
            break
        refused = f"the review service on port {service['port']} answered the attach with {answer[0]}"
        if answer[0] != 503:
            raise _NoService(refused)
        give_up = give_up or time.monotonic() + BUSY_SECONDS
        if time.monotonic() > give_up:
            raise _NoService(f"{refused} for {BUSY_SECONDS} s")
        time.sleep(0.2)
    info = reviewserve.read_info(vault)
    if info is None or not reviewserve.probe_service(info):
        raise _NoService("the project was attached and no service proves the secret of its serve.json")
    return info


def _read_main_port():
    value = os.environ.get(HOME_PORT_VARIABLE, "").strip()
    if value.isdigit() and 1 <= int(value) <= 65535:
        return int(value)
    return HOME_PORT


def _is_taken(port):
    import reviewserve

    try:
        reviewserve.open_listener(port).close()
    except OSError:
        return True
    return False


def _start_service():
    """`(record, challenge)` of a service started from the copy of this system's
    binary, its process recorded in the copy. The caller holds the start lock.
    A port that another program holds moves the start one port down."""
    import reviewserve

    folder = code_home()
    if folder is None:
        raise _NoService(find_binary()[1] or "the review service binary cannot be copied into the Compass home")
    binary = os.path.abspath(folder / Path(find_build_file(find_target()[0])).name)
    home = os.path.abspath(find_compass_home())
    first = _read_main_port()
    for port in range(first, max(first - HOME_PORT_TRIES, 0), -1):
        child = reviewserve.spawn_service([binary, "serve", "--home", home, "--port", str(port)], cwd=home)
        record_file = folder / "pids" / str(child.pid)
        try:
            record_file.parent.mkdir(exist_ok=True)
            record_file.write_bytes(b"")
            found = _wait_for_record(child)
        except BaseException:
            _stop(child, record_file)
            raise
        if found is not None:
            return found
        _stop(child, record_file)
        if not _is_taken(port):
            raise _NoService(f"the review service ended with exit code {child.returncode} and gave no record")
    raise _NoService(f"no free main port from {first} down")


def _wait_for_record(child):
    """`(record, challenge)` once the machine record names the process `child`
    and it proves the secret, or None when the process ended first. `_NoService`
    when neither happens in time."""
    import reviewserve

    # An antivirus can take this long to scan a new binary before it first runs.
    deadline = time.monotonic() + reviewserve.DETACH_SECONDS
    while child.poll() is None:
        record = _read_record()
        if record is not None and record["pid"] == child.pid:
            challenge = reviewserve.ask_service_challenge(record)
            if challenge is not None:
                return record, challenge
        if time.monotonic() > deadline:
            raise _NoService(f"the review service gave no record within {reviewserve.DETACH_SECONDS} s")
        time.sleep(0.02)
    return None


def _stop(child, record_file):
    """End the process `child`, which this client started, and remove its
    record."""
    if child.poll() is None:
        child.kill()
    child.wait()
    with contextlib.suppress(OSError):
        record_file.unlink()
