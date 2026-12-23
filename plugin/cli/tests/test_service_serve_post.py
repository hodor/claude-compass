"""The review service's request reading, socket loop and command line, spoken to
as a process.

Adversarial themes: a `close` that a later option undoes, a refusal that
carries a body or breaks the framing of the next request, a body limit off by
one byte, pipelined requests left unanswered when a connection's turn ends,
stalled clients that hold up or keep busy the service, and a start that goes on
with arguments or a port it cannot serve.

Every service runs on a port the system picks, with a scratch home, and is
stopped through its own process handle.
"""

import re
import socket
import subprocess
import sys
import threading
import time

import pytest

from tests import servicebin
from tests.test_service_build import (  # noqa: F401  (build_binary and open_port are fixtures)
    IDLE_CPU_SECONDS,
    IDLE_PRIVATE_BYTES,
    MB,
    NO_WINDOW,
    assert_pings,
    build_binary,
    build_request,
    free_port,
    open_port,
    read_linux_counters,
    read_windows_counters,
    run_service,
    send_raw,
)

BODY_LIMIT = MB
STATUS_LINE = re.compile(rb"HTTP/1\.1 (\d{3}) ")


def list_statuses(answer):
    return [int(status) for status in STATUS_LINE.findall(answer)]


@pytest.mark.parametrize("name, version, lines, stays_open", [
    ("close", "1.1", ["Connection: close"], False),
    ("another letter case", "1.1", ["connection: CLOSE"], False),
    ("close after another option", "1.1", ["Connection: Upgrade, close"], False),
    ("keep-alive then close", "1.1", ["Connection: keep-alive, close"], False),
    ("close then keep-alive", "1.1", ["Connection: close, keep-alive"], False),
    ("close on the first of two lines", "1.1", ["Connection: close", "Connection: keep-alive"], False),
    ("a word that only starts with close", "1.1", ["Connection: closed"], True),
    ("no Connection line", "1.1", [], True),
    ("HTTP/1.0 alone", "1.0", [], False),
    ("HTTP/1.0 asking to be kept", "1.0", ["Connection: Keep-Alive"], True),
])
def test_the_connection_closes_when_close_is_asked_anywhere(port, name, version, lines, stays_open):
    """Adversarial where: the last option or line read wins, so a `keep-alive`
    after a `close` holds open a connection whose client waits for its end
    (RFC 9112 section 9.3: `close` anywhere ends the connection)."""
    host = f"Host: 127.0.0.1:{port}"
    first = build_request(host, *lines).replace(b"HTTP/1.1", f"HTTP/{version}".encode(), 1)
    answer, closed = send_raw(port, first + build_request(host, "Connection: close"))
    assert list_statuses(answer) == ([200, 200] if stays_open else [200]), answer
    said = b"Connection: keep-alive" if stays_open else b"Connection: close"
    assert said in answer.split(b"\r\n\r\n")[0]
    assert closed


def build_head_request(port, target="/ping", lines=()):
    return ("\r\n".join([f"HEAD {target} HTTP/1.1", *lines]) + "\r\n\r\n").encode("latin-1")


@pytest.mark.parametrize("name, status", [
    ("the ping path", 405),
    ("an unknown path", 404),
    ("a foreign host", 403),
    ("a header line with no colon", 400),
    ("a body over the limit", 413),
    ("a head over the limit", 431),
    ("a chunked body", 501),
])
def test_a_refused_head_request_gets_no_body(port, name, status):
    """Adversarial where: a refusal of a HEAD request carries a body, so the
    client reads those bytes as the start of the next answer."""
    host = f"Host: 127.0.0.1:{port}"
    lines = {
        "the ping path": [host],
        "an unknown path": [host],
        "a foreign host": ["Host: evil.example"],
        "a header line with no colon": [host, "nonsense"],
        "a body over the limit": [host, f"Content-Length: {BODY_LIMIT + 1}"],
        "a head over the limit": [host, "X-Fill: " + "a" * (17 * 1024)],
        "a chunked body": [host, "Transfer-Encoding: chunked"],
    }[name]
    target = "/nothing" if name == "an unknown path" else "/ping"
    behind = build_request(host, "Connection: close")
    answer, closed = send_raw(port, build_head_request(port, target, lines) + behind)
    head, _, rest = answer.partition(b"\r\n\r\n")
    assert list_statuses(head) == [status], answer
    assert b"Content-Length: 0" in head
    if status in (403, 404, 405):
        assert list_statuses(rest) == [200] and rest.startswith(b"HTTP/1.1 "), rest
    else:
        assert rest == b"", rest
    assert closed


MALFORMED = {
    "a bare LF hiding a Content-Length": "X-Note: a\nContent-Length: 5",
    "a bare CR hiding a Content-Length": "X-Note: a\rContent-Length: 5",
    "a NUL in a value": "X-Note: a\0b",
    "a space before the colon": "Content-Length : 5",
    "a folded line": " Content-Length: 5",
    "a signed length": "Content-Length: +5",
    "a negative length": "Content-Length: -1",
    "an empty length": "Content-Length:",
    "a list of lengths in one line": "Content-Length: 5, 5",
    "a length beyond 64 bits": "Content-Length: 18446744073709551616",
    "an empty header name": ": value",
    "a header name with a space": "Content Length: 5",
}


@pytest.mark.parametrize("name", list(MALFORMED))
def test_a_header_two_readers_could_frame_differently_gets_400(port, name):
    """Adversarial where: the line is skipped or read leniently, so the service
    and another reader place the end of the request at different bytes."""
    host = f"Host: 127.0.0.1:{port}"
    request = build_request(host, MALFORMED[name])
    answer, closed = send_raw(port, request + build_request(host))
    assert list_statuses(answer) == [400], answer
    assert closed
    assert_pings(port)


@pytest.mark.parametrize("name, declared, statuses", [
    ("exactly 1 MB", BODY_LIMIT, [405, 200]),
    ("one byte over 1 MB", BODY_LIMIT + 1, [413]),
    ("the largest 64-bit length", 2**64 - 1, [413]),
])
def test_a_body_of_1_mb_is_taken_and_a_longer_one_gets_413(port, name, declared, statuses):
    """Adversarial where: the body limit is off by one, a huge length overflows
    the sum of head and body, or bytes of a body are read as requests."""
    host = f"Host: 127.0.0.1:{port}"
    inner = build_request(host)
    body = (inner * (min(declared, BODY_LIMIT) // len(inner) + 1))[:min(declared, BODY_LIMIT)]
    head = build_request(host, f"Content-Length: {declared}").replace(b"GET", b"POST", 1)
    behind = build_request(host, "Connection: close")
    answer, closed = send_raw(port, head, body, behind)
    assert list_statuses(answer) == statuses, answer[:600]
    assert closed
    assert_pings(port)


def receive_statuses(sock, count, seconds=20):
    """The statuses read from `sock` until there are `count`, it closes, or
    `seconds` pass."""
    received, deadline = b"", time.monotonic() + seconds
    sock.settimeout(1)
    while time.monotonic() < deadline and received.count(b"HTTP/1.1 ") < count:
        try:
            chunk = sock.recv(65536)
        except TimeoutError:
            continue
        if not chunk:
            break
        received += chunk
    return list_statuses(received)


@pytest.mark.parametrize("name, count, wait", [
    ("one packet, then silence", 100, 0.0),
    ("many, read as they come", 4000, 0.0),
    ("many, read only later", 20000, 1.5),
])
def test_every_pipelined_request_is_answered_in_order(port, name, count, wait):
    """Adversarial where: a connection's turn ends with requests still in its
    buffer, or an answer cannot be sent at once, and nothing wakes the
    connection again."""
    host = f"Host: 127.0.0.1:{port}"
    pair = [build_request(host), build_request(host, target="/nothing")]
    sent = b"".join(pair[n % 2] for n in range(count))
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
        sock.settimeout(30)
        sock.connect(("127.0.0.1", port))
        sender = threading.Thread(target=sock.sendall, args=(sent,), daemon=True)
        sender.start()
        time.sleep(wait)
        statuses = receive_statuses(sock, count)
        sender.join(10)
    assert len(statuses) == count
    assert statuses == [200, 404] * (count // 2)


def open_stalled_reader(port):
    """A connection that pipelines requests and never reads an answer."""
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.connect(("127.0.0.1", port))
    sock.setblocking(False)
    blob = build_request(f"Host: 127.0.0.1:{port}") * 2000
    end = time.monotonic() + 2
    while time.monotonic() < end:
        try:
            sock.send(blob)
        except BlockingIOError:
            time.sleep(0.05)
    return sock


def open_client(port, data=b""):
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    if data:
        sock.sendall(data)
    return sock


def test_stalled_clients_hold_up_no_ping(binary, tmp_path):
    """Adversarial where: the loop blocks on a half-sent request, on a client
    that reads nothing or on a refused one, or only so many connections are
    served, so `/ping` waits behind them."""
    with run_service(binary, tmp_path) as (port, process):
        host = f"Host: 127.0.0.1:{port}"
        clients = [open_stalled_reader(port)]
        try:
            clients += [open_client(port, build_request(host)[:-3]) for _ in range(400)]
            clients += [open_client(port) for _ in range(100)]
            clients += [open_client(port, build_request(host, "nonsense")) for _ in range(20)]
            for _ in range(20):
                start = time.monotonic()
                assert_pings(port)
                assert time.monotonic() - start < 1
            assert process.poll() is None
        finally:
            for client in clients:
                client.close()
        assert_pings(port)


@pytest.mark.skipif(sys.platform not in ("win32", "linux"), reason="process counters are read on Windows and Linux")
def test_a_client_that_never_reads_or_closes_costs_no_processor_time(binary, tmp_path):
    """Adversarial where: a connection with unsent answers, or a refused one
    the client holds open or half closes, is re-armed for ever and spins the
    loop, or its answers pile up in memory."""
    counters = read_windows_counters if sys.platform == "win32" else read_linux_counters
    with run_service(binary, tmp_path) as (port, process):
        refused = build_request(f"Host: 127.0.0.1:{port}", "nonsense")
        clients = [open_stalled_reader(port)]
        try:
            clients += [open_client(port, refused), open_client(port, refused)]
            clients[-1].shutdown(socket.SHUT_WR)
            time.sleep(1)
            _, start = counters(process.pid)
            time.sleep(10)
            private, end = counters(process.pid)
            assert process.poll() is None
        finally:
            for client in clients:
                client.close()
        assert_pings(port)
    assert end - start < IDLE_CPU_SECONDS, f"{end - start:.4f} s of processor time in 10 s"
    assert private <= IDLE_PRIVATE_BYTES, f"{private / MB:.2f} MB private"


@pytest.mark.parametrize("name, args", [
    ("no command", []),
    ("an unknown command", ["stop"]),
    ("serve with no port", ["serve", "--home", "{home}"]),
    ("serve with no home", ["serve", "--port", "{port}"]),
    ("port 0", ["serve", "--home", "{home}", "--port", "0"]),
    ("port over 65535", ["serve", "--home", "{home}", "--port", "65536"]),
    ("a port that is no number", ["serve", "--home", "{home}", "--port", "http"]),
    ("a flag with no value", ["serve", "--home", "{home}", "--port", "{port}", "--home"]),
    ("an unknown flag", ["serve", "--home", "{home}", "--port", "{port}", "--verbose", "1"]),
    ("parity with no vault", ["parity", "waiting"]),
    ("version with an argument", ["--version", "now"]),
])
def test_arguments_it_cannot_use_end_it_with_the_usage(binary, tmp_path, name, args):
    """Adversarial where: a bad or missing value falls back to a default and a
    service starts that nobody asked for."""
    filled = [arg.format(home=tmp_path, port=free_port()) for arg in args]
    done = subprocess.run(servicebin.build_command(binary) + filled, cwd=str(tmp_path), capture_output=True,
                          timeout=10, creationflags=NO_WINDOW)
    assert done.returncode == 2
    assert done.stdout == b""
    assert b"usage: compass-review-service" in done.stderr


@pytest.mark.parametrize("name", ["the port is taken", "the home folder is missing"])
def test_serve_ends_with_an_error_when_it_cannot_serve(binary, tmp_path, name):
    """Adversarial where: the failed bind or working folder is ignored, so the
    process stays up serving nothing, or a second service shares the port."""
    home = tmp_path / "home"
    if name == "the port is taken":
        home.mkdir()
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        if name == "the port is taken":
            holder.listen()
            port = holder.getsockname()[1]
        else:
            holder.close()
            port = free_port()
        done = subprocess.run(
            servicebin.build_command(binary) + ["serve", "--home", str(home), "--port", str(port)],
            cwd=str(tmp_path), capture_output=True, timeout=10, creationflags=NO_WINDOW)
    assert done.returncode == 1
    assert done.stderr.startswith(b"compass-review-service: ")
