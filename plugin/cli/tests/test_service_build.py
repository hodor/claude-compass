"""The review service binary `compass-review-service`, built from
`plugin/service/` and spoken to as a process: its `serve` main port over raw
sockets, `--version`, `parity waiting <vault>`, its idle cost, the builds of
`build.py --all`, and the oldest macOS the committed binaries run on.

Adversarial themes: a Host that only looks like the port's own, a limit off by
one byte, a request whose framing two readers would read differently, a loop
that spins on a silent client, a waiting list that agrees with the Python rules
only on plain reviews, and five builds that are not five systems.

Every service runs on a port the system picks, with a scratch home, and is
stopped through its own process handle.
"""

import ctypes
import functools
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pytest

import reviewlib
from tests import servicebin

MB = 1048576
HEAD_LIMIT = 16 * 1024
IDLE_SECONDS = 30
IDLE_CPU_SECONDS = 0.01
IDLE_PRIVATE_BYTES = 5 * MB
BINARY_BYTES = int(1.6 * MB)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TARGETS = ("x86_64-pc-windows-msvc", "x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl",
           "x86_64-apple-darwin", "aarch64-apple-darwin")
CROSS_HOME = Path(r"D:\compass\service-build")


# ----- the service as a process

@pytest.fixture(scope="module", name="binary")
def build_binary():
    return servicebin.build_host_binary()


def free_port():
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port >= 10000:
            return port


@contextmanager
def run_service(binary, scratch):
    """`(port, process)` of `serve` on a scratch home, listening."""
    home = scratch / "compass home é"
    home.mkdir()
    port = free_port()
    log = scratch / "service.log"
    with open(log, "wb") as out:
        process = subprocess.Popen(
            servicebin.build_command(binary) + ["serve", "--home", str(home), "--port", str(port)],
            cwd=str(home), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        try:
            deadline = time.monotonic() + 10
            while True:
                if process.poll() is not None:
                    pytest.fail(f"serve exited {process.returncode}: {log.read_text(errors='replace')}")
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        pytest.fail(f"nothing listens on port {port}: {log.read_text(errors='replace')}")
                    time.sleep(0.05)
            yield port, process
        finally:
            process.kill()
            process.wait()


@pytest.fixture(scope="module", name="port")
def open_port(binary, tmp_path_factory):
    with run_service(binary, tmp_path_factory.mktemp("service")) as (number, _):
        yield number


def send_raw(port, *parts, pause=0.0):
    """Send `parts` on one connection and return `(bytes received, closed)`:
    reading stops when the service closes, or after 3 s of silence."""
    received, closed = b"", False
    with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
        try:
            for part in parts:
                sock.sendall(part)
                time.sleep(pause)
        except OSError:
            pass  # a refused request may be closed before all of it is sent
        try:
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    closed = True
                    break
                received += chunk
        except TimeoutError:
            pass
        except ConnectionError:
            closed = True
    return received, closed


def build_request(*header_lines, target="/ping"):
    return ("\r\n".join([f"GET {target} HTTP/1.1", *header_lines]) + "\r\n\r\n").encode("latin-1")


def read_status(answer):
    assert answer.startswith(b"HTTP/1.1 "), f"no HTTP answer: {answer[:80]!r}"
    return int(answer.split(b" ", 2)[1])


def assert_pings(port):
    """A well-formed `/ping` is answered 200 with the service's name."""
    answer, _ = send_raw(port, build_request(f"Host: 127.0.0.1:{port}", "Connection: close"))
    assert read_status(answer) == 200
    assert json.loads(answer.partition(b"\r\n\r\n")[2]) == {"service": "compass-review"}


# ----- /ping and the Host check

@pytest.mark.parametrize("name", ["127.0.0.1", "localhost", "in pieces"])
def test_ping_answers_200_with_the_service_name(port, name):
    """Adversarial where: only the numeric Host is allowed, so a browser that
    opens `localhost` is refused, or a request that arrives in pieces is read
    as a broken one."""
    host = "127.0.0.1" if name == "in pieces" else name
    whole = build_request(f"Host: {host}:{port}", "Connection: close")
    if name == "in pieces":
        parts = [whole[i:i + 7] for i in range(0, len(whole), 7)]
        answer, _ = send_raw(port, *parts, pause=0.01)
    else:
        answer, _ = send_raw(port, whole)
    assert read_status(answer) == 200
    assert json.loads(answer.partition(b"\r\n\r\n")[2]) == {"service": "compass-review"}


FOREIGN_HOSTS = {
    "another name": "evil.example:{port}",
    "another port": "127.0.0.1:{other}",
    "localhost, another port": "localhost:{other}",
    "no port": "127.0.0.1",
    "localhost, no port": "localhost",
    "allowed name as a prefix": "localhost.evil.example:{port}",
    "allowed host as a prefix": "127.0.0.1:{port}.evil.example",
    "digits after the port": "127.0.0.1:{port}0",
    "userinfo before": "evil.example@127.0.0.1:{port}",
    "any address": "0.0.0.0:{port}",
    "two hosts in one line": "127.0.0.1:{port}, evil.example",
    "empty": "",
    "no Host line": None,
}


@pytest.mark.parametrize("name", list(FOREIGN_HOSTS))
def test_a_foreign_host_is_refused_403(port, name):
    """Adversarial where: the Host is matched by prefix or substring, without
    its port, or only when present, so a rebound web name reaches the
    service."""
    value = FOREIGN_HOSTS[name]
    lines = [] if value is None else ["Host: " + value.format(port=port, other=port + 1)]
    answer, _ = send_raw(port, build_request(*lines, "Connection: close"))
    assert read_status(answer) == 403
    assert b"compass-review\"" not in answer


# ----- the header limits

def build_head(port, size):
    """A `/ping` request whose head, the blank line included, is `size` bytes."""
    lines = [f"Host: 127.0.0.1:{port}", "Connection: close"]
    short = len(build_request(*lines, "X-Fill: "))
    head = build_request(*lines, "X-Fill: " + "a" * (size - short))
    assert len(head) == size
    return head


@pytest.mark.parametrize("name, status", [
    ("exactly 16 KB", 200),
    ("one byte over 16 KB before the blank line", 431),
    ("a long request line", 431),
    ("many short lines", 431),
    ("never ended", 431),
    ("never ended, in pieces", 431),
])
def test_a_head_over_16_kb_gets_431(port, name, status):
    """Adversarial where: the limit is off by one, counts one line instead of
    the head, or is checked only once the blank line has arrived, so a client
    that never sends it grows the buffer without end."""
    host = f"Host: 127.0.0.1:{port}"
    endless = build_request(host)[:-2] + b"X-Fill: " + b"a" * (HEAD_LIMIT + 4096)
    if name == "exactly 16 KB":
        parts = [build_head(port, HEAD_LIMIT)]
    elif name == "one byte over 16 KB before the blank line":
        parts = [build_head(port, HEAD_LIMIT + 5)]
    elif name == "a long request line":
        parts = [build_request(host, target="/ping?" + "a" * HEAD_LIMIT)]
    elif name == "many short lines":
        parts = [build_request(host, *[f"X-{n}: 1" for n in range(2500)])]
    elif name == "never ended":
        parts = [endless]
    else:
        parts = [endless[i:i + 1024] for i in range(0, len(endless), 1024)]
    answer, _ = send_raw(port, *parts)
    assert read_status(answer) == status
    assert_pings(port)


def assert_refused_and_closed(port, lines, status, body=b""):
    """The request is answered `status` once, and a request sent behind it on
    the same connection is not answered."""
    behind = build_request(f"Host: 127.0.0.1:{port}")
    answer, closed = send_raw(port, build_request(f"Host: 127.0.0.1:{port}", *lines) + body + behind)
    assert read_status(answer) == status
    assert answer.count(b"HTTP/1.1 ") == 1, answer
    assert closed, "the connection stays open after a request whose length is unknown"
    assert_pings(port)


@pytest.mark.parametrize("name, lines", [
    ("longer first", ["Content-Length: 5", "Content-Length: 0"]),
    ("shorter first", ["Content-Length: 0", "Content-Length: 5"]),
    ("another letter case", ["content-length: 5", "CONTENT-LENGTH: 4"]),
    ("one of them not a number", ["Content-Length: 5", "Content-Length: five"]),
    ("a third one differs", ["Content-Length: 5", "Content-Length: 5", "Content-Length: 6"]),
])
def test_two_different_content_lengths_get_400(port, name, lines):
    """Adversarial where: the first or the last length wins, so the bytes of
    one request are read as the next one."""
    assert_refused_and_closed(port, lines, 400, body=b"hello")


@pytest.mark.parametrize("name, lines", [
    ("chunked", ["Transfer-Encoding: chunked"]),
    ("identity", ["Transfer-Encoding: identity"]),
    ("another letter case", ["transfer-ENCODING: chunked"]),
    ("beside a Content-Length", ["Content-Length: 5", "Transfer-Encoding: chunked"]),
])
def test_transfer_encoding_gets_501(port, name, lines):
    """Adversarial where: the header is ignored or matched by its exact letters,
    so a chunked body is read as further requests."""
    assert_refused_and_closed(port, lines, 501, body=b"0\r\n\r\n")


@pytest.mark.parametrize("name, lines", [
    ("the same twice", ["Host: {own}", "Host: {own}"]),
    ("own then foreign", ["Host: {own}", "Host: evil.example"]),
    ("foreign then own", ["Host: evil.example", "Host: {own}"]),
    ("both allowed names", ["Host: {own}", "host: localhost:{port}"]),
])
def test_two_host_lines_get_403(port, name, lines):
    """Adversarial where: one of the two lines is checked and the other
    dropped."""
    own = f"127.0.0.1:{port}"
    filled = [line.format(own=own, port=port) for line in lines]
    answer, _ = send_raw(port, build_request(*filled, "Connection: close"))
    assert read_status(answer) == 403
    assert_pings(port)


# ----- --version

def run_git(*args):
    done = subprocess.run(["git", "-C", str(servicebin.REPO), *args], capture_output=True, text=True)
    return done.returncode, done.stdout.strip()


def test_version_prints_the_protocol_number_and_the_code_stamp(binary):
    """Adversarial where: the stamp is a placeholder or the crate's version
    number, lacks the commit or its time, or the protocol number is left out."""
    runs = [subprocess.run(servicebin.build_command(binary) + ["--version"], capture_output=True, timeout=10,
                           creationflags=NO_WINDOW) for _ in range(2)]
    assert [run.returncode for run in runs] == [0, 0]
    assert runs[0].stdout == runs[1].stdout
    out = runs[0].stdout.decode("utf-8")
    commits = [word for word in re.findall(r"(?<![0-9a-f])[0-9a-f]{7,40}(?![0-9a-f])", out)
               if run_git("cat-file", "-e", word + "^{commit}")[0] == 0]
    assert commits, f"no commit of this repository in {out!r}"
    sent = int(run_git("log", "-1", "--format=%ct", commits[0])[1])
    days = [datetime.fromtimestamp(sent, timezone.utc), datetime.fromtimestamp(sent)]
    times = [str(sent)] + [day.strftime(form) for day in days for form in ("%Y-%m-%d", "%Y%m%d")]
    assert any(word in out for word in times), f"no commit time of {commits[0]} in {out!r}"
    numbers = re.findall(r"(?<![\w.+-])(?<!\d:)\d{1,4}(?![\w.:+-])", out)
    assert numbers, f"no protocol number in {out!r}"


# ----- parity waiting

def run_parity_waiting(binary, vault):
    done = subprocess.run(servicebin.build_command(binary) + ["parity", "waiting", str(vault)], capture_output=True,
                          timeout=30, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return json.loads(done.stdout.decode("utf-8"))


class InventedVault:
    """A project's vault with reviews written by `reviewlib`'s writer, the
    answer files beside them written as the service writes them."""

    def __init__(self, project, monkeypatch):
        self.vault = project / ".compass"
        (self.vault / "specs").mkdir(parents=True)
        self.count = 0
        monkeypatch.setattr(reviewlib, "new_id", self._new_id)

    def _new_id(self):
        self.count += 1
        return f"20261110T09{self.count:04d}-abc{self.count:03d}"

    def write_document(self, name, text="# Watering plan\n"):
        path = self.vault / "specs" / name
        path.write_text(text, encoding="utf-8")
        return path

    def send(self, names, title, sent, **kwargs):
        paths = [self.vault / "specs" / name for name in names]
        for path in paths:
            if not path.exists():
                self.write_document(path.name)
        documents = [(path, None) for path in paths] if len(paths) > 1 else None
        request, path = reviewlib.write_request(self.vault, "web", self.vault, paths[0], title=title,
                                                documents=documents, **kwargs)
        os.utime(path, ns=(sent * 10**9, sent * 10**9))
        return request["id"], path

    def write_beside(self, path, suffix, body):
        target = path.with_name(path.name.replace(".request.json", suffix))
        target.write_text(json.dumps(body), encoding="utf-8")


QUESTION = '<fieldset data-answer-id="q1"><input type="radio" value="beans"></fieldset>'


def test_parity_waiting_equals_the_python_rules(binary, tmp_path, monkeypatch):
    """Adversarial where: the list agrees on plain open reviews only, so a
    closed, answered, read-only, replaced or half-written one is listed, a part
    answered one or an open question is dropped, a title keeps its line breaks,
    or the order follows the file names."""
    # The folder name holds a space and a letter outside ASCII.
    made = InventedVault(tmp_path / "jardim de verão", monkeypatch)
    base = 1_790_000_000

    plain, _ = made.send(["beds.md"], "Which beds get beans?", base + 50)
    unnamed, _ = made.send(["compost.md"], None, base + 90)
    blank, _ = made.send(["shed.md"], "  \n ", base + 10)
    spaced, _ = made.send(["rain.md"], "  Café\n\train\u00a0\u00a0barrel\x1fplan \U0001F331 ", base + 70)
    numbered, numbered_path = made.send(["frost.md"], "x", base + 60)
    body = json.loads(numbered_path.read_text(encoding="utf-8"))
    numbered_path.write_text(json.dumps({**body, "title": 42}), encoding="utf-8")
    os.utime(numbered_path, ns=((base + 60) * 10**9,) * 2)
    # Two reviews sent at one instant: the larger id comes first.
    tie_low, _ = made.send(["soil.md"], "Soil test?", base + 30)
    tie_high, _ = made.send(["lime.md"], "Add lime?", base + 30)

    part, part_path = made.send(["paths.md", "gate.md"], "Paths and gate?", base + 80)
    made.write_beside(part_path, ".verdict.1.json", {"id": part, "verdict": "approved", "files": [
        {"index": 0, "file": "specs/paths.md", "read": True, "note": None}]})

    made.write_document("seeds.html", QUESTION)
    asked, asked_path = made.send(["seeds.html"], "Which seeds?", base + 40, revisable=True)
    made.write_beside(asked_path, ".verdict.json", {"id": asked, "verdict": "approved", "files": []})

    made.write_document("tools.html", QUESTION)
    settled, settled_path = made.send(["tools.html"], "Which tools?", base + 41, revisable=True)
    made.write_beside(settled_path, ".verdict.json", {"id": settled, "verdict": "approved", "files": []})
    made.write_beside(settled_path, ".notes.0.json", {"id": settled, "index": 0, "file": "specs/tools.html", "notes": [],
                                                "draft": "", "status": None,
                                                "answers": {"q1": {"choice": "beans", "text": ""}}})

    answered, answered_path = made.send(["fence.md"], "Answered", base + 95)
    made.write_beside(answered_path, ".verdict.json", {"id": answered, "verdict": "changes", "files": []})
    _, closed_path = made.send(["hose.md"], "Closed", base + 96)
    reviewlib.closed_path(closed_path).write_bytes(b"")
    made.send(["map.md"], "To read", base + 97, read_only=True)
    # A newer review of the same page takes its open question over.
    made.write_document("pots.html", QUESTION)
    older, older_path = made.send(["pots.html"], "Pots, first version", base + 20, revisable=True)
    made.write_beside(older_path, ".verdict.json", {"id": older, "verdict": "approved", "files": []})
    newer, _ = made.send(["pots.html"], "Pots, second version", base + 25, revisable=True)
    (reviewlib.review_dir(made.vault) / "20261110T099998-half01.request.json").write_text(
        '{"id": "20261110T099998-half01", "surface": "web", "file": "specs/be', encoding="utf-8")
    # The rules drop a review of no page once a verdict file exists, whole or cut short.
    _, cut_path = made.send(["arch.md"], "Arch?", base + 15)
    cut_path.with_name(cut_path.name.replace(".request.json", ".verdict.json")).write_text(
        '{"id": "', encoding="utf-8")

    rules = reviewlib.list_waiting_reviews(made.vault)
    order = [unnamed, part, spaced, numbered, plain, asked, tie_high, tie_low, newer, blank]
    assert [entry["id"] for entry in rules] == order, "the invented vault lost a class"

    assert run_parity_waiting(binary, made.vault) == rules


@pytest.mark.parametrize("name", ["no vault folder", "no review folder", "an empty review folder"])
def test_parity_waiting_with_no_reviews_is_an_empty_list(binary, tmp_path, name):
    """Adversarial where: a project that never sent a review ends the command
    with an error instead of an empty list."""
    vault = tmp_path / ".compass"
    if name != "no vault folder":
        vault.mkdir()
    if name == "an empty review folder":
        reviewlib.review_dir(vault).mkdir(parents=True)
    assert run_parity_waiting(binary, vault) == []


# ----- idle cost

class _MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t) for name in (
            "peak_working_set", "working_set", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile",
            "peak_pagefile", "private")]


@functools.cache
def measure_cycle_rate():
    """The cycles one busy thread runs in a second, measured once for the run, so
    that two readings of one process differ by its own cycles alone. The highest
    of the samples is the one in which the thread was interrupted least."""
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentThread.restype = wintypes.HANDLE
    kernel.QueryThreadCycleTime.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_uint64)]
    thread, rates = kernel.GetCurrentThread(), []
    before, after = ctypes.c_uint64(), ctypes.c_uint64()
    for _ in range(20):
        start = time.perf_counter()
        kernel.QueryThreadCycleTime(thread, ctypes.byref(before))
        while time.perf_counter() - start < 0.02:
            pass
        kernel.QueryThreadCycleTime(thread, ctypes.byref(after))
        rates.append((after.value - before.value) / (time.perf_counter() - start))
    return max(rates)


def read_windows_counters(pid):
    """`(private bytes, processor seconds)`: the seconds are the process's
    cycles over the cycles one busy thread runs in a second."""
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.QueryProcessCycleTime.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_uint64)]
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    rate = measure_cycle_rate()
    handle = kernel.OpenProcess(0x1000, False, pid)
    assert handle, ctypes.get_last_error()
    try:
        memory = _MemoryCounters()
        memory.cb = ctypes.sizeof(memory)
        cycles = ctypes.c_uint64()
        assert kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.cb)
        assert kernel.QueryProcessCycleTime(handle, ctypes.byref(cycles))
        return memory.private, cycles.value / rate
    finally:
        kernel.CloseHandle(handle)


def read_linux_counters(pid):
    status = Path(f"/proc/{pid}/status").read_text()
    private = int(re.search(r"^RssAnon:\s+(\d+) kB", status, re.M).group(1)) * 1024
    fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    return private, (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


@pytest.mark.skipif(sys.platform not in ("win32", "linux"), reason="process counters are read on Windows and Linux")
def test_an_idle_service_uses_no_processor_time_and_little_memory(binary, tmp_path):
    """Adversarial where: a client that stays silent, stops halfway through a
    request or closes its sending side makes the loop spin, a timer wakes it
    for nothing, or each thread and buffer is kept resident."""
    counters = read_windows_counters if sys.platform == "win32" else read_linux_counters
    with run_service(binary, tmp_path) as (port, process):
        host = f"Host: 127.0.0.1:{port}"
        clients = [socket.create_connection(("127.0.0.1", port), timeout=3) for _ in range(3)]
        try:
            kept, halfway, half_closed = clients
            kept.sendall(build_request(host))
            assert read_status(kept.recv(4096)) == 200
            halfway.sendall(build_request(host)[:-2])
            half_closed.sendall(build_request(host))
            half_closed.shutdown(socket.SHUT_WR)
            time.sleep(1)
            _, start = counters(process.pid)
            time.sleep(IDLE_SECONDS)
            private, end = counters(process.pid)
            assert process.poll() is None, "the service ended while idle"
        finally:
            for client in clients:
                client.close()
        assert_pings(port)
    assert end - start < IDLE_CPU_SECONDS, f"{end - start:.4f} s of processor time in {IDLE_SECONDS} s idle"
    assert private <= IDLE_PRIVATE_BYTES, f"{private / MB:.2f} MB private"


# ----- the builds for five systems

def find_missing_tools():
    """Why this machine cannot build the five targets, or None."""
    if sys.platform != "win32":
        return "the x86_64-pc-windows-msvc target links on Windows only"
    if shutil.which("cargo") is None or shutil.which("rustup") is None:
        return "cargo or rustup is not on PATH"
    installed = subprocess.run(["rustup", "target", "list", "--installed"], cwd=str(servicebin.SERVICE),
                               capture_output=True, text=True).stdout
    absent = [target for target in TARGETS if target not in installed.split()]
    if absent:
        return "Rust targets not installed: " + ", ".join(absent)
    if shutil.which("cargo-zigbuild") is None and not any(CROSS_HOME.glob("*/Scripts/cargo-zigbuild.exe")):
        return f"cargo-zigbuild is neither on PATH nor in a venv under {CROSS_HOME}"
    return None


def read_system(data):
    """`(format, processor)` an executable is built for, with `dynamic` added
    when a Linux one asks for a loader."""
    if data[:2] == b"MZ":
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        machine = struct.unpack_from("<H", data, pe + 4)[0]
        return "windows", {0x8664: "x86_64", 0xAA64: "aarch64"}.get(machine, hex(machine))
    if data[:4] == b"\x7fELF":
        machine = struct.unpack_from("<H", data, 18)[0]
        start = struct.unpack_from("<Q", data, 32)[0]
        size, count = struct.unpack_from("<HH", data, 54)
        loader = any(struct.unpack_from("<I", data, start + i * size)[0] == 3 for i in range(count))
        kind = "linux dynamic" if loader else "linux"
        return kind, {62: "x86_64", 183: "aarch64"}.get(machine, hex(machine))
    if data[:4] == b"\xcf\xfa\xed\xfe":
        cpu = struct.unpack_from("<I", data, 4)[0]
        return "macos", {0x01000007: "x86_64", 0x0100000C: "aarch64"}.get(cpu, hex(cpu))
    return "unknown", data[:4].hex()


def read_macos_minimum(data):
    """The `(major, minor)` of the oldest macOS that a 64-bit Mach-O binary
    says it runs on."""
    assert data[:4] == b"\xcf\xfa\xed\xfe", "not a 64-bit Mach-O file"
    at, found = 32, []
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        command, size = struct.unpack_from("<2I", data, at)
        # `LC_BUILD_VERSION` names the platform before the version, `LC_VERSION_MIN_MACOSX` does not.
        if command in (0x32, 0x24):
            version = struct.unpack_from("<I", data, at + (12 if command == 0x32 else 8))[0]
            found.append((version >> 16, version >> 8 & 0xFF))
        at += size
    assert len(found) == 1, f"one minimum version, not {found}"
    return found[0]


@pytest.mark.parametrize("target", [target for target in TARGETS if "apple" in target])
def test_a_committed_macos_binary_runs_on_macos_11(target):
    """Adversarial where: the cross linker sets its own default, a recent
    release, so the binary does not load on an older Mac."""
    shipped = servicebin.SERVICE / "bin"
    manifest = json.loads((shipped / "manifest.json").read_text(encoding="utf-8"))
    assert read_macos_minimum((shipped / manifest[target]["file"]).read_bytes()) <= (11, 0)


def test_build_all_makes_five_small_binaries():
    """Adversarial where: one host build is reported five times, a Linux build
    needs a loader, the Windows build needs a C runtime the machine may lack, a
    binary is over 1.2 MB, or a printed hash is not the file's."""
    assert servicebin.BUILD_PY.is_file(), f"{servicebin.BUILD_PY} is missing"
    reason = find_missing_tools()
    if reason:
        pytest.skip(reason)
    out = servicebin.run_build("--all", seconds=1800)
    printed = servicebin.find_printed_binaries(out)
    built = {target: [path for path in printed if target in path.parts] for target in TARGETS}
    assert {target: len(paths) for target, paths in built.items()} == {target: 1 for target in TARGETS}, out
    for target, (path,) in built.items():
        data = path.read_bytes()
        system = "windows" if "windows" in target else "linux" if "linux" in target else "macos"
        assert read_system(data) == (system, target.split("-")[0]), target
        assert len(data) <= BINARY_BYTES, f"{target}: {len(data)} bytes"
        assert path.name == "compass-review-service" + (".exe" if system == "windows" else ""), target
        assert hashlib.sha256(data).hexdigest() in out.lower(), f"{target}: its SHA-256 is not printed"
        if system == "windows":
            lower = data.lower()
            assert b"vcruntime140" not in lower and b"api-ms-win-crt" not in lower, "the C runtime is not linked in"
