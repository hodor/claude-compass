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

A client replaces the running service when its own install is later: a higher
protocol number, or the same with a later code stamp, as the install's
`manifest.json` and the machine record give them. It asks the service to hand
its projects over (`/handover`), waits for the process to end, and starts its
own copy, which serves each of them again on its port. A process that has handed
them over and still writes a save is left to end by itself. A process is stopped
by its recorded id alone, and only once it is seen to run a service binary of the
code home. A service has ended once its process is gone or no longer runs that
binary. A copy takes over only after its binary ran `--version`, and a failure
note that names it holds further automatic replacements back for
`HOLD_BACK_SECONDS`, or until that binary starts.

A send waits for the machine's service while its process runs and is on its way:
`DETACH_SECONDS` of `reviewserve` for one that starts, `MACHINE_SECONDS` for one
that runs and does not answer, `ATTACH_SECONDS` for an attach and the first
answer of the project's port, `BUSY_SECONDS` for one that refuses for now. After
`TELL_SECONDS` one line says that the command waits. The Python service is for a
program that is missing, does not run, has ended, refuses the project or stays
silent past its limit, and the log and one line on stderr say which. A send of a
project whose Python service does not answer within `SILENT_SECONDS` stays with
that one. A start that fails is written to `review-service.failure`, so the sends
that waited for it on the lock, and would start the same binary, start nothing
themselves. A list and a stop, which start no second service beside one that runs,
wait `SILENT_SECONDS` for it and `SHORT_LOCK_SECONDS` for the lock, say nothing
meanwhile, and leave no failure note for a service that is silent.
A project held by a live Python service stays with it:
the machine's service releases a project for a Python service that took it while
it was being attached and that answers, and until it confirms the release
`serve.json` names it. A service is the project's own when its `serve.json` names
it and it serves this folder (`reviewserve.is_kept_for_another`): a copied
project folder brings the `serve.json` of its source, which is removed before
the copy is attached.

A Compass install holds `service/bin/` beside the folder of this module:
`manifest.json`, which names the file and SHA-256 of each target's binary, and
the binary of this system's target. A service runs from
`<COMPASS_HOME>/service/<sha256>/`, so an update of the install never writes a
file that a running service holds. A copy is in use while a process named by a
file `<copy>/pids/<pid>` is alive. A copy is built in a `.new-*` folder beside
the copies, and one left by a client that stopped part way is removed once it is
`STAGING_SECONDS` old. `service/assets/` of the install holds the scripts, styles
and words that the service shows. A client places them in
`<COMPASS_HOME>/service/assets/<digest>/` and names that folder in
`<COMPASS_HOME>/service/assets.json`, which a running service reads for each page.
"""

import contextlib
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import proctree

BINARY = "compass-review-service"
SERVICE_BIN = Path(__file__).resolve().parent.parent / "service" / "bin"
# The scripts, styles and words that the service shows, as `web.write_assets`
# writes them.
SERVICE_ASSETS = SERVICE_BIN.with_name("assets")
# `{"digest", "stamp"}` of the assets beside it; in the Compass home, of those
# the service shows.
ASSETS_RECORD = "assets.json"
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
# `{id, why, build}` of the last start that failed.
FAILURE_NAME = "review-service.failure"
# How long a service that runs and does not answer is asked again.
SILENT_SECONDS = 10
# The same for the machine's service by a send or a start, which would start a second one: a loaded
# machine can keep it from answering.
MACHINE_SECONDS = 30
# The longest a client waits for the starts before its own: longer than one takeover, which asks the
# service that runs, tries the new binary, ends the service and starts the next.
LOCK_SECONDS = 120
# The same for a list and a stop.
SHORT_LOCK_SECONDS = 60
# The longest a service takes to answer an attach, which can wait on the port record, and then to
# answer on the project's port.
ATTACH_SECONDS = 30
# The longest a service takes to give the list of every project's reviews.
LIST_SECONDS = 30
# How long an attach answered 503, as by a service that is ending, is sent again to one service, and
# likewise one that a service that runs dropped or that met a service being replaced.
BUSY_SECONDS = 20
# How long a command waits before it says so.
TELL_SECONDS = 2
# How long a service has to end after it answered a handover, before it is stopped.
HANDOVER_SECONDS = 5
# How long the recorded project folders have to say whether a service serves them.
LOOK_SECONDS = 8
# How long a binary that failed is not tried again in place of a service that runs.
HOLD_BACK_SECONDS = 3600
# The pause before a process image that could not be told is looked at again.
SECOND_LOOK_SECONDS = 0.1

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


class _NoBuild(_NoService):
    """This install gives no binary to start."""


class _Silent(_NoService):
    """The recorded service runs and does not answer, whatever the install."""


class _Again(_NoService):
    """The service, process `pid`, is ending, was replaced, or runs and did not
    take the attach, so the attach is sent again."""

    def __init__(self, why, pid):
        super().__init__(why)
        self.pid = pid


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


def _write_copy(folder, files, mode):
    """Puts `files`, `{name: bytes}`, into `folder` with the mode `mode`. The
    folder is built under a temporary name and renamed into place. Where that
    rename is refused, each file is moved into the folder, unless the folder
    already holds it, as after another client's write."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=folder.parent))
    try:
        for name, data in files.items():
            (staging / name).write_bytes(data)
            (staging / name).chmod(mode)
        try:
            os.rename(staging, folder)
        except OSError:
            folder.mkdir(exist_ok=True)

            def put(name, data):
                if not _holds(folder / name, hashlib.sha256(data).hexdigest()):
                    os.replace(staging / name, folder / name)

            for name, data in files.items():
                retry_while_refused(lambda name=name, data=data: put(name, data))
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
    """Removes under `root` each copy, of a binary or of the assets, that is not
    in `kept` and no live process uses, and each staging folder older than
    `STAGING_SECONDS`. A copy is a folder named by a SHA-256. A binary goes first,
    so where the removal of a running binary is refused the copy stays whole."""
    try:
        folders = list(root.iterdir())
    except OSError:
        return
    for folder in folders:
        staging = folder.name.startswith(STAGING_PREFIX)
        if folder.name in kept or not (staging or _DIGEST.fullmatch(folder.name)):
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


def _place_copy():
    """The folder `<COMPASS_HOME>/service/<sha256>/` holding a copy of this
    system's binary, made when absent, or None when there is no binary to copy
    or the copy cannot be made."""
    path, data, digest, _ = _read_build()
    if path is None:
        return None
    try:
        folder = find_compass_home() / "service" / digest
        if not _holds(folder / path.name, digest):
            _write_copy(folder, {path.name: data}, 0o755)
    except (OSError, RuntimeError):
        return None
    return folder


def code_home():
    """`_place_copy`, with the copies that no live process uses removed. The
    caller holds the start lock."""
    folder = _place_copy()
    if folder is not None:
        _remove_unused_copies(folder.parent, {folder.name})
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


def start_selected(vault, on_silent=None):
    """The `serve.json` of the service of the project of the `.compass` folder
    `vault`, started when none answers, or None when none starts: the machine's
    service when it is selected, else the project's Python service. `on_silent`
    is as `start` takes it."""
    import reviewserve

    if is_selected():
        return start(vault, on_silent)
    return reviewserve.start_detached(vault, reviewserve.default_port())


def start(vault, on_silent=None):
    """The `serve.json` of a service that serves the project of the `.compass`
    folder `vault`, or None when none starts. A live service of the project's
    own that proves its secret keeps the project. Otherwise the project is
    attached to the machine's service, which is started when none answers, and
    where that fails the project's Python service is started. The project is
    listed in `projects.json`. `on_silent` is called with the `serve.json` of a
    service of the project's own that keeps it and does not answer."""
    import reviewserve

    info = _find_own_service(vault, on_silent)
    if info is None:
        try:
            reviewserve.drop_copied_info(vault)
            with _tell_wait():
                info = _attach(vault, on_silent)
        except (_NoService, OSError, RuntimeError) as why:
            # An older release's service is seen here by its fixed proof, and then keeps the project.
            info = _find_own_service(vault, on_silent, takes_fixed=True)
            if info is None:
                log(f"{vault}: {why}; starting the project's Python service")
                sys.stderr.write(f"compass review: {why}; starting a service of the project's own\n")
                info = reviewserve.start_detached(vault, reviewserve.default_port())
                if info is None:
                    log(f"{vault}: the project's Python service did not start")
            else:
                log(f"{vault}: {why}; the send stays with the project's own service on port {info['port']}")
    if info is not None:
        _list_project(vault)
    return info


@contextlib.contextmanager
def _tell_wait():
    """While the block runs, one line on stderr after `TELL_SECONDS` says what the
    command waits for."""
    timer = threading.Timer(TELL_SECONDS, sys.stderr.write,
                            ["compass review: waiting for the review service of this machine\n"])
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def _find_own_service(vault, on_silent, takes_fixed=False):
    """The `serve.json` of the project when it names a live service of its own,
    other than the machine's: one that proves the project's secret, or one that
    runs and does not answer; else None. `takes_fixed` is as `ping_service`
    takes it."""
    import reviewserve

    info = reviewserve.read_own_info(vault, waits=True)
    record = _read_record()
    if info is None or (record is not None and record["pid"] == info["pid"]):
        return None
    state = reviewserve.wait_for_service(info, SILENT_SECONDS, may_be_service, takes_fixed=takes_fixed)[0]
    if state == reviewserve.SILENT:
        log(f"{vault}: the project's service, process {info['pid']}, does not answer on port {info['port']}; "
            "the send stays with it")
        if on_silent is not None:
            on_silent(info)
    # A service that was too slow to say whose it is has answered by now.
    if state == reviewserve.ABSENT or state == reviewserve.PROVED and reviewserve.is_kept_for_another(vault, info):
        return None
    return info


def _list_project(vault):
    import reviewprojects

    try:
        reviewprojects.add(vault)
    except (OSError, ValueError, RuntimeError) as error:
        log(f"{vault}: the project is not listed: {error}")


def _read_record_file():
    """The object the machine record holds, or None. A read that meets the file
    being replaced is made again."""
    import reviewserve

    try:
        path = find_compass_home() / RECORD_NAME
        record = json.loads(reviewserve.retry_while_open(lambda: path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, RuntimeError):
        return None
    return record if isinstance(record, dict) else None


def _read_record():
    """`{pid, port, secret, protocol, stamp, handing_over}` of the machine
    record, or None when its first three are not whole. The other three are as
    the record holds them."""
    record = _read_record_file()
    if record is None:
        return None
    pid, port, secret = record.get("pid"), record.get("port"), record.get("secret")
    if not (type(pid) is int and pid > 0 and type(port) is int and 0 < port < 65536
            and isinstance(secret, str) and secret):
        return None
    return {"pid": pid, "port": port, "secret": secret, "protocol": record.get("protocol"),
            "stamp": record.get("stamp"), "handing_over": record.get("ending") is True}


def _read_order(held):
    """`(protocol, time, commit, edited)` of a manifest entry or a machine
    record, or None when it does not give all of them; `edited` is 0 for
    committed sources."""
    stamp = held.get("stamp") if isinstance(held, dict) else None
    if not isinstance(stamp, dict) or type(held.get("protocol")) is not int:
        return None
    commit, at, edited = stamp.get("commit"), stamp.get("time"), stamp.get("edited")
    if edited == "":
        edited = 0
    if not (isinstance(commit, str) and type(at) is int and type(edited) is int):
        return None
    return held["protocol"], at, commit, edited


def _read_copy_order():
    """`_read_order` of this install's entry for this system, or None."""
    try:
        entry = json.loads((SERVICE_BIN / MANIFEST).read_text(encoding="utf-8"))[find_target()[0]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return _read_order(entry)


def _is_later(mine, theirs):
    """Whether the copy `mine` takes the place of the service `theirs`, each as
    `_read_order` gives it: a higher protocol, else a later commit time, else
    later edits of one commit. Two commits of one time are neither later."""
    if mine is None or theirs is None:
        return False
    (protocol, at, commit, edited), (their_protocol, their_at, their_commit, their_edited) = mine, theirs
    if protocol != their_protocol:
        return protocol > their_protocol
    if at != their_at:
        return at > their_at
    return commit == their_commit and edited > their_edited


def compute_assets_digest(files):
    """The hex SHA-256 over the assets `files`, `{name: bytes}`, but their
    record: for each, by name, the line `<name> <size>` and its bytes."""
    digest = hashlib.sha256()
    for name in sorted(set(files) - {ASSETS_RECORD}):
        digest.update(f"{name} {len(files[name])}\n".encode("utf-8"))
        digest.update(files[name])
    return digest.hexdigest()


def _read_assets_record(path):
    """`(digest, order, bytes)` of the `assets.json` at `path`, the order as
    `_is_later` takes it, or None when it cannot be read or names no folder."""
    try:
        data = path.read_bytes()
        held = json.loads(data)
        digest, order = held["digest"], _read_order({"protocol": 0, "stamp": held["stamp"]})
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if order is None or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        return None
    return digest, order, data


def _place_assets():
    """Puts this install's assets into `<COMPASS_HOME>/service/assets/<digest>/`
    and names that folder in `<COMPASS_HOME>/service/assets.json`, when none is
    named there, the one named is gone or this install's are later. The caller
    holds the start lock. The folder named before stays, for the pages that show
    it; older ones go. Assets that cannot be placed leave the ones that are, and
    the log says why."""
    mine = _read_assets_record(SERVICE_ASSETS / ASSETS_RECORD)
    if mine is None:
        return
    digest, order, record = mine
    try:
        service = find_compass_home() / "service"
        root, pointer = service / "assets", service / ASSETS_RECORD
        held = _read_assets_record(pointer)
        if held is not None and (root / held[0]).is_dir() and not _is_later(order, held[1]):
            return
        # A name that starts with a dot is the install's own list of what it copied.
        files = {path.name: path.read_bytes() for path in SERVICE_ASSETS.iterdir()
                 if path.is_file() and not path.name.startswith(".")}
        if compute_assets_digest(files) != digest:
            log(f"{SERVICE_ASSETS}: the files differ from the digest in {ASSETS_RECORD}")
            return
        _write_copy(root / digest, files, 0o644)
        draft = pointer.with_name(f"{pointer.name}.{os.getpid()}.new")
        try:
            draft.write_bytes(record)
            retry_while_refused(lambda: os.replace(draft, pointer))
        finally:
            draft.unlink(missing_ok=True)
    except (OSError, RuntimeError) as error:
        log(f"the scripts and words of the review service cannot be placed: {error}")
        return
    _remove_unused_copies(root, {digest, held[0] if held else digest})


def _find_image(pid):
    """The path of the program the process `pid` runs, or "" when it cannot be
    read."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                      ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        # PROCESS_QUERY_LIMITED_INFORMATION
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ""
        try:
            text = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(text))
            return text.value if kernel.QueryFullProcessImageNameW(handle, 0, text, ctypes.byref(size)) else ""
        finally:
            kernel.CloseHandle(handle)
    try:
        if os.path.isdir("/proc"):
            return os.readlink(f"/proc/{pid}/exe")
        return subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _is_service_process(pid):
    """Whether the process `pid` runs a review service binary of a copy in the
    code home."""
    image = Path(_find_image(pid))
    if not image.name.startswith(BINARY):
        return False
    try:
        return os.path.samefile(image.parent.parent, find_compass_home() / "service")
    except OSError:
        return False


def may_be_service(info, answered):
    """Whether the live process `info` names can be a project's service that is
    slow to answer: nothing answered, the process runs Python or the review
    service binary, and its port is taken."""
    return not answered and runs_service_program(info["pid"]) and _is_taken(info["port"])


def runs_service_program(pid):
    """Whether the process `pid` runs Python or the review service binary."""
    name = Path(_find_image(pid)).name
    return name.lower().startswith("python") or name.startswith(BINARY)


def _ask_recorded_service(seconds=SILENT_SECONDS):
    """`(record, challenge)` of the service the machine record names; the
    challenge is None when no such service runs, or one that has handed over and
    ends. `_Silent` when the recorded process runs the service's binary and does
    not prove the secret within `seconds`."""
    import reviewserve

    record = _read_record()
    if record is None:
        return None, None
    state, challenge = reviewserve.wait_for_service(record, seconds,
                                                    lambda info, answered: _is_service_process(info["pid"])
                                                    and not _has_handed_over(info))
    if state == reviewserve.SILENT:
        raise _Silent(f"the review service, process {record['pid']}, does not answer on port {record['port']}")
    return record, challenge


def _has_ended(pid, was_service):
    """Whether the process `pid` is gone, or, for one that ran the service
    binary (`was_service`), no longer runs it, as a process that has ended and
    waits for its parent to take its exit code."""
    if not proctree.is_running(pid):
        return True
    if not was_service or _is_service_process(pid):
        return False
    # One look that cannot tell the image is not taken for the end.
    time.sleep(SECOND_LOOK_SECONDS)
    return not proctree.is_running(pid) or not _is_service_process(pid)


def wait_for_end(pid, was_service, seconds):
    """Whether the process `pid` ended within `seconds`, as `_has_ended` says."""
    deadline = time.monotonic() + seconds
    while not _has_ended(pid, was_service):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def _kill_service(pid):
    """Stop the process `pid` alone, when it runs a review service binary of the
    code home; whether it was told to stop."""
    # The start time, read first, keeps the stop from a later process of the same id.
    started = proctree.read_start_time(pid) if sys.platform == "win32" else None
    if not _is_service_process(pid):
        return False
    if sys.platform == "win32":
        return proctree.terminate_pid(pid, started)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return False
    return True


def _serves(service, vault):
    """The port on which the live service `service` serves the project of
    `vault`, or None. The project's `serve.json` is its own, names the process,
    and its port proves the secret or, taken, gives no answer. A stopped project
    keeps its `serve.json`, and its port is free."""
    import reviewserve

    info = reviewserve.read_info(vault, waits=True)
    if (info is None or info["pid"] != service["pid"] or not _is_taken(info["port"])
            or reviewserve.is_kept_for_another(vault, info)):
        return None
    answered, challenge = reviewserve.ping_service(info)
    # A look at a free port of another thread takes the port for a moment.
    is_served = challenge is not None or not answered and _is_taken(info["port"])
    return info["port"] if is_served else None


def _list_served(service):
    """`[vault, port]` of each project of the port record that the live service
    `service` serves (`_serves`). The caller holds the start lock, so the folders
    are read side by side, and one that does not answer within `LOOK_SECONDS`, as
    on a share that is away, is left out."""
    import reviewserve

    try:
        recorded = reviewserve.read_ports(reviewserve.ports_path())
    except (OSError, ValueError):
        return []
    ports = {}

    def look(vault):
        with contextlib.suppress(OSError, ValueError, RuntimeError):
            ports[vault] = _serves(service, Path(vault))

    looks = [threading.Thread(target=look, args=(vault,), daemon=True) for vault in recorded]
    deadline = time.monotonic() + LOOK_SECONDS
    for one in looks:
        one.start()
    for one in looks:
        one.join(max(0, deadline - time.monotonic()))
    found = dict(ports)
    for vault in recorded:
        if vault not in found:
            log(f"{vault}: not handed to the next review service: its folder did not answer or cannot be read")
    return [[vault, found[vault]] for vault in recorded if found.get(vault) is not None]


def _hand_on(service, projects):
    """Name `projects` in the machine record of the ended service `service`, for
    the next one to serve, when that record names none itself."""
    held = _read_record_file()
    if projects and held and held.get("pid") == service["pid"] and not held.get("handover"):
        with contextlib.suppress(OSError):
            _write_record({**held, "handover": projects})


def _has_handed_over(service):
    """Whether the service `service` has given its projects and its main port away:
    its machine record says that it ends, and the port is free."""
    record = _read_record()
    return (record is not None and record["pid"] == service["pid"] and record["handing_over"]
            and not _is_taken(service["port"]))


def _end_service(service, challenge):
    """Have the service `service`, which gave `challenge` with its proof, hand
    its projects over and end; whether another can take its place. One that knows
    no handover (404) is stopped, and its projects are handed on for it. One that
    accepts it and does not end within `HANDOVER_SECONDS` is stopped, unless it has
    handed over and stays for a save it writes (`_has_handed_over`). One that
    gives no other answer is waited for and left running."""
    import reviewserve

    pid = service["pid"]
    was_service = _is_service_process(pid)
    answer = reviewserve.post_call(service, "handover", {}, challenge, HANDOVER_SECONDS)
    status = None if answer is None else answer[0]
    served = _list_served(service) if status == 404 else []
    ended = status != 404 and wait_for_end(pid, was_service, HANDOVER_SECONDS)
    if not ended and status == 200 and _has_handed_over(service):
        log(f"the review service, process {pid}, handed its projects over and ends once its last save is written")
        return True
    if not ended and status in (200, 404):
        ended = (_kill_service(pid) and wait_for_end(pid, was_service, HANDOVER_SECONDS)) or _has_ended(pid, was_service)
    if ended:
        _hand_on(service, served)
    log(f"the review service, process {pid}, " + ("ended for a handover" if ended else "did not end"))
    return ended


def _check_copy():
    """Why this install's binary cannot take over, or None: it is copied into
    the code home and run with `--version`."""
    import reviewserve

    folder = _place_copy()
    if folder is None:
        return find_binary()[1] or "the review service binary cannot be copied into the Compass home"
    binary = os.path.abspath(folder / Path(find_build_file(find_target()[0])).name)
    try:
        # An antivirus can take this long to scan a new binary before it first runs.
        done = subprocess.run([binary, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=reviewserve.DETACH_SECONDS,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        return f"{binary} cannot run: {error}"
    return None if done.returncode == 0 else f"{binary} --version ended with exit code {done.returncode}"


def stop_listed(vault):
    """`--serve --stop` of a project that no service answers for and the machine
    record hands on: a service that runs is given the project and told to stop
    it, and with none running it is taken off the list. None when there was
    nothing to stop, else the exit status."""
    import reviewserve

    folder = str(Path(vault).resolve())

    def is_other(entry):
        return not (isinstance(entry, list) and entry and os.path.normcase(str(entry[0])) == os.path.normcase(folder))

    if _read_record_file() is None:
        return None
    try:
        # A replacement holds the lock from the handover to the start.
        with reviewserve.hold_file_lock(find_compass_home() / LOCK_NAME, SHORT_LOCK_SECONDS):
            held = _read_record_file()
            listed = held.get("handover") if held else None
            if not isinstance(listed, list) or all(map(is_other, listed)):
                return None
            record, challenge = _ask_recorded_service()
            if challenge is None:
                held["handover"] = [entry for entry in listed if is_other(entry)]
                _write_record(held)
                return None
    except (_NoService, OSError, RuntimeError) as why:
        sys.stderr.write(f"compass review: {why}\n")
        return 1
    answer = challenge and reviewserve.post_call(record, "attach", {"vault": folder}, challenge, ATTACH_SECONDS)
    # 409: another service has the project, the one its `serve.json` names.
    if answer and answer[0] in (200, 409):
        info = reviewserve.read_own_info(vault)
        outcome = None if info is None else reviewserve.stop_service_of(info)
        if outcome is not None:
            return outcome
    sys.stderr.write("compass review: the project still waits for the review service, which may serve it again\n")
    return 1


def _write_record(held):
    """Replace the machine record, which holds the machine secret, with `held`,
    readable by its owner alone."""
    import reviewserve

    target = find_compass_home() / RECORD_NAME
    draft = target.with_name(f"{target.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            json.dump(held, file, indent=2)
        reviewserve.retry_while_open(lambda: os.replace(draft, target))
    finally:
        draft.unlink(missing_ok=True)


@_tell_wait()
def restart():
    """Replace the machine's service with one of this install's copy, or start
    one when none runs: None, or why it cannot be done."""
    import reviewserve

    # The binary is tried before the lock, which other sends wait for.
    why = _check_copy()
    try:
        with reviewserve.hold_file_lock(find_compass_home() / LOCK_NAME, LOCK_SECONDS):
            service, challenge = _ask_recorded_service(MACHINE_SECONDS)
            if challenge is not None:
                if why:
                    raise _NoBuild(why)
                if not challenge or not _end_service(service, challenge):
                    raise _NoService(f"the review service, process {service['pid']}, did not end")
            _start_service()
    except (_NoService, OSError, RuntimeError) as why:
        log(f"restart: {why}")
        return str(why)
    return None


def stop_all():
    """End the machine's service with every project it serves; the next start
    serves them again. `(was running, None)`, or `(True, reason)` when it cannot
    be ended."""
    import reviewserve

    try:
        with reviewserve.hold_file_lock(find_compass_home() / LOCK_NAME, SHORT_LOCK_SECONDS):
            service, challenge = _ask_recorded_service()
            if challenge is None:
                return False, None
            if not challenge or not _end_service(service, challenge):
                return True, f"the review service, process {service['pid']}, did not end"
    except (_NoService, OSError, RuntimeError) as why:
        return True, str(why)
    return True, None


def _read_failure():
    import reviewlib

    return reviewlib.read_json(find_compass_home() / FAILURE_NAME)


def _note_failure(why, build, replacing=False):
    """Note that `build` failed to start, or, with `replacing`, to take over from
    a service that still runs."""
    import reviewserve

    with contextlib.suppress(OSError):
        reviewserve.write_ports(find_compass_home() / FAILURE_NAME,
                                {"id": os.urandom(8).hex(), "why": str(why), "build": build, "replacing": replacing,
                                 "at": time.time()})


def _is_held_back(failed, build):
    """Whether the failure note `failed` keeps `build` from being tried in place
    of a service that runs."""
    if failed is None or failed.get("build") != build:
        return False
    at = failed.get("at")
    return isinstance(at, (int, float)) and 0 <= time.time() - at < HOLD_BACK_SECONDS


def _name_build(digest):
    """What a failed start is kept under: the SHA-256 of the binary a send
    starts, or this install, which gives none."""
    return digest or f"no build in {SERVICE_BIN}"


def _reach_service(is_list=False):
    """`(record, challenge)` of the machine's service, started when none runs,
    and replaced first when this install is later than it, under the start
    lock. This install's assets are placed first, under the same lock. A start
    that failed while this call waited for the lock is its failure too, when this
    call would start the same binary. With `is_list` the caller asks for the list
    alone and waits as a list does."""
    import reviewserve

    limit = SILENT_SECONDS if is_list else MACHINE_SECONDS
    seen = _read_failure()
    build = _name_build(_read_build()[2])
    # The binary that would take over is tried before the lock, which other sends
    # wait for.
    checked, record = None, _read_record()
    if record and not _is_held_back(seen, build) and _is_later(_read_copy_order(), _read_order(record)):
        checked = (_check_copy(),)
    with reviewserve.hold_file_lock(find_compass_home() / LOCK_NAME, SHORT_LOCK_SECONDS if is_list else LOCK_SECONDS):
        failed = _read_failure()
        if (failed is not None and failed != seen and not failed.get("replacing")
                and failed.get("build") in (None, build)):
            raise _NoService(f"the start this send waited for failed: {failed.get('why')}")
        _place_assets()
        try:
            service, challenge = _ask_recorded_service(limit)
            if (challenge and not _is_held_back(failed, build)
                    and _is_later(_read_copy_order(), _read_order(service))):
                why = checked[0] if checked else _check_copy()
                if why:
                    log(f"the review service, process {service['pid']}, stays: {why}")
                    _note_failure(why, build, replacing=True)
                elif _end_service(service, challenge):
                    challenge = None
                else:
                    service, challenge = _ask_recorded_service(limit)
            if challenge is None:
                service, challenge = _start_service()
        except (_NoService, OSError, RuntimeError) as why:
            # A send behind this list waits longer for the silent service.
            if not (is_list and isinstance(why, _Silent)):
                _note_failure(why, None if isinstance(why, _Silent)
                              else _name_build(None) if isinstance(why, _NoBuild) else build)
            raise
    return service, challenge


def read_home_list():
    """`(list, None)`: the reviews of every project of `projects.json`, as the
    machine's service gives them on `/home/<page token>/list`. The service is
    started when none answers. `(None, reason)` when none gives the list. The list:

        {"projects": [{"key", "path", "name", "state",
                       "waiting": [{"id", "question", "sent"}],
                       "ended": [{"id", "question", "answered_at"}],
                       "tasks": [{"date", "text"}],
                       "answered": <int>}]}

    `sent` and `answered_at` are in seconds since the epoch, and `answered` counts
    the answered reviews that are not over and do not wait."""
    import http.client

    why = None
    # A service that was replaced meanwhile leaves its request to the next one.
    for _ in range(2):
        try:
            service, _ = _reach_service(is_list=True)
        except (_NoService, OSError, RuntimeError) as error:
            why = str(error)
            break
        try:
            return _ask_home_list(service), None
        except (OSError, ValueError, http.client.HTTPException) as error:
            why = f"the review service on port {service['port']} gives no list: {error or type(error).__name__}"
    log(f"list: {why}")
    return None, why


def _ask_home_list(service):
    """The list that the service `service` names gives; ValueError when it gives
    none."""
    import http.client

    import reviewserve

    token = reviewserve.token_for(service["secret"], "home\0compass-review")
    connection = http.client.HTTPConnection(reviewserve.HOST, service["port"], timeout=LIST_SECONDS)
    try:
        connection.request("GET", f"/home/{token}/list")
        response = connection.getresponse()
        body = response.read()
    finally:
        connection.close()
    if response.status != 200:
        raise ValueError(f"it answered {response.status}")
    return json.loads(body)


def read_python_info(vault):
    """`{port, pid, secret}` of the Python service `serve-python.json` records
    for the project, or None."""
    import reviewlib
    import reviewserve

    held = reviewlib.read_json(reviewserve.build_python_info_path(vault))
    # A copied project folder brings the file of its source.
    if held is None or held.get("vault") != str(Path(vault).resolve()):
        return None
    port, pid, secret = held.get("port"), held.get("pid"), held.get("secret")
    if not (type(port) is int and 0 < port < 65536 and type(pid) is int and pid > 0 and isinstance(secret, str)):
        return None
    return {"port": port, "pid": pid, "secret": secret}


def _find_python_service(vault, attached):
    """The `{port, pid, secret}` of a Python service of the project, other than
    the machine's service that `attached` names, that proves its secret; else
    None."""
    import reviewserve

    info = read_python_info(vault)
    if info is None or info["port"] == attached["port"] or info["pid"] == attached["pid"]:
        return None
    state = reviewserve.wait_for_service(info, SILENT_SECONDS, may_be_service)[0]
    return info if state == reviewserve.PROVED else None


def _give_back(vault, attached, python):
    """Have the machine's service release the project it serves as `attached`
    names, and then name the Python service `python` in `serve.json`; whether it
    confirmed the release. With no confirmation `serve.json` keeps naming the
    machine's service, so the next send attaches and asks for the release
    again."""
    import reviewserve

    challenge = reviewserve.ask_service_challenge(attached)
    answer = reviewserve.post_call(attached, "stop", {}, challenge,
                                   reviewserve.STOP_ANSWER_SECONDS) if challenge else None
    if answer is None or answer[0] != 200:
        log(f"{vault}: a Python service holds the project on port {python['port']}, and the machine service did not "
            "confirm its release")
        return False
    try:
        reviewserve.retry_while_open(lambda: reviewserve.write_info(vault, python))
        reviewserve.reserve_port(vault, python["port"])
    except OSError as error:
        log(f"{vault}: serve.json cannot name the Python service: {error}")
    log(f"{vault}: a Python service holds the project on port {python['port']}; the machine service released it")
    return True


def _was_replaced(service):
    """Whether the service `service` names has handed over or given its place
    to another, as the record says once a replacement under way is over."""
    import reviewserve

    with contextlib.suppress(OSError), reviewserve.hold_file_lock(find_compass_home() / LOCK_NAME, LOCK_SECONDS):
        record = _read_record()
        return record is not None and (record["pid"] != service["pid"] or record["handing_over"])
    return False


def _attach(vault, on_silent):
    """Attach the project of `vault` to the machine's service and return its
    `serve.json`; `_NoService` when it is not attached."""
    # No row of services that each take their time holds the command for longer.
    last = time.monotonic() + LOCK_SECONDS
    asked = give_up = None
    while True:
        try:
            return _attach_once(vault, on_silent)
        except _Again as why:
            # Each service has its own time: the next one may have taken long to start.
            if why.pid != asked:
                asked, give_up = why.pid, min(last, time.monotonic() + BUSY_SECONDS)
            if time.monotonic() > give_up:
                raise _NoService(f"{why} for {BUSY_SECONDS} s") from why
            time.sleep(0.2)


def _refuse_attach(service, why, is_busy):
    """What is raised for an attach that `service` did not take: `_Again` when it
    can take the next one (`is_busy`) or was replaced, else `_NoService`."""
    return _Again(why, service["pid"]) if is_busy or _was_replaced(service) else _NoService(why)


def _attach_once(vault, on_silent):
    """`_attach`, with `_Again` for a service that is ending, was replaced, or runs
    and dropped the attach or its project."""
    import reviewserve

    begun, repeats = None, 2
    while True:
        service, challenge = _reach_service()
        if not challenge:
            raise _NoService(f"the review service on port {service['port']} gives no challenge")
        sent = time.monotonic()
        begun = begun or sent
        answer = reviewserve.post_call(service, "attach", {"vault": os.path.abspath(vault)}, challenge,
                                       ATTACH_SECONDS)
        if answer is not None and answer[0] == 409:
            # Another service has the project, perhaps an older release's: the send stays with that one.
            own = _find_own_service(vault, on_silent, takes_fixed=True)
            if own is not None:
                return own
        if answer is None or answer[0] != 200:
            busy = answer is not None and answer[0] == 503
            if answer is not None:
                refused = f"answered the attach with {answer[0]}"
            elif time.monotonic() - sent >= ATTACH_SECONDS:
                refused = f"did not answer the attach within {ATTACH_SECONDS} s"
            else:
                refused, busy = "dropped the attach", _is_service_process(service["pid"])
            raise _refuse_attach(service, f"the review service on port {service['port']} {refused}", busy)
        # A scan can hold the file that the service has just written.
        info = reviewserve.read_info(vault, waits=True)
        # A service that bound meanwhile wrote over `serve.json`: an attach writes it again.
        if info is None or info["pid"] == service["pid"] or not repeats:
            break
        repeats -= 1
    if info is None:
        state = reviewserve.ABSENT
    elif info["pid"] == service["pid"]:
        left = max(0, begun + ATTACH_SECONDS - time.monotonic())
        state = reviewserve.wait_for_service(info, left, may_be_service, ping_past_end=False)[0]
    else:
        state = reviewserve.wait_for_service(info, SILENT_SECONDS, may_be_service)[0]
    if state == reviewserve.ABSENT:
        raise _refuse_attach(service, "the project was attached and no service proves the secret of its serve.json",
                             _is_service_process(service["pid"]))
    if state == reviewserve.SILENT:
        silent = f"process {info['pid']} does not answer on port {info['port']}"
        if info["pid"] == service["pid"]:
            raise _NoService(f"the project was attached, and the review service, {silent}")
        log(f"{vault}: the project was attached, and {silent}; the send stays with it")
        if on_silent is not None:
            on_silent(info)
        return info
    python = _find_python_service(vault, info)
    if python is not None and _give_back(vault, info, python):
        return python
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
        raise _NoBuild(find_binary()[1] or "the review service binary cannot be copied into the Compass home")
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
            note = _read_failure()
            # The copy's folder is named as the build is.
            if note is not None and note.get("build") == folder.name:
                with contextlib.suppress(OSError):
                    (find_compass_home() / FAILURE_NAME).unlink(missing_ok=True)
            return found
        _stop(child, record_file)
        if not _is_taken(port):
            raise _NoService(f"the review service ended with exit code {child.returncode} and gave no record")
        service, challenge = _ask_recorded_service()
        if challenge:
            return service, challenge
    raise _NoService(f"no free main port from {first} down")


def _wait_for_record(child):
    """`(record, challenge)` once the machine record names the process `child`
    and it proves the secret, or None when the process ended first. `_NoService`
    when neither happens in time."""
    import reviewserve

    deadline = time.monotonic() + reviewserve.DETACH_SECONDS
    while child.poll() is None:
        record = _read_record()
        is_recorded = record is not None and record["pid"] == child.pid
        if is_recorded:
            challenge = reviewserve.ask_service_challenge(record)
            if challenge is not None:
                return record, challenge
        if time.monotonic() > deadline:
            raise _NoService(f"the review service, process {child.pid}, started and "
                             + (f"did not answer on port {record['port']}" if is_recorded else "gave no record")
                             + f" within {reviewserve.DETACH_SECONDS} s")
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
