"""Tests for one `reviewloop.Loop` listening on many ports.

The contract:

    Loop.add_listener(sock, tag)   any thread, while the loop runs
    Loop.remove_listener(tag)      any thread, while the loop runs; the loop
                                   closes that listener's socket
    connection.tag                 the tag of the listener that accepted it

An error on one listener closes that listener only.

Adversarial themes: a listener added while the loop sleeps in its poll, a tag
read from the loop instead of the connection, a blocking socket that stalls the
accept loop, a removed listener that still queues clients, a failed accept that
spins or takes the other listeners down, and sockets left open at the end.
"""

import contextlib
import errno
import socket
import sys
import threading
import time

import pytest

import reviewloop

NO_TAG = "<the connection carries no tag>"


def answer(body):
    data = body.encode("utf-8")
    return (b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(data)) + data


def listening_socket():
    """A blocking listener on an ephemeral port, as `socket.create_server`
    makes it."""
    return socket.create_server(("127.0.0.1", 0))


def port_of(sock):
    return sock.getsockname()[1]


def until(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


class Served:
    """A running `Loop` whose handler answers `<tag of the connection> <path>`.
    `/hold` keeps its connection open; `/add` adds the listener in `waiting`
    from the loop's own thread."""

    def __init__(self, first):
        self.first = first
        self.first_port = port_of(first) if hasattr(first, "getsockname") else None
        self.seen = []
        self.held = []
        self.waiting = None
        self.logged = []
        self.socks = []
        self.loop = reviewloop.Loop(first, self.handle, self.refuse, 5, 1 << 20, log=self.logged.append)
        self.thread = threading.Thread(target=self.loop.run, daemon=True)
        self.thread.start()
        time.sleep(0.2)  # the loop now sleeps in its poll with no timer due

    def handle(self, connection, request):
        tag = getattr(connection, "tag", NO_TAG)
        self.seen.append((tag, request.target))
        if request.target == "/hold":
            connection.hold(lambda: None)
            connection.write(b"HTTP/1.1 200 OK\r\n\r\nheld\n")
            self.held.append(connection)
            return
        if request.target == "/add":
            self.loop.add_listener(*self.waiting)
        connection.write(answer(f"{tag} {request.target}"))

    def refuse(self, connection, status):
        connection.write(b"HTTP/1.1 %d Refused\r\nContent-Length: 0\r\n\r\n" % status)

    def add(self, tag, sock=None):
        sock = sock or listening_socket()
        self.socks.append(sock)
        port = port_of(sock)
        self.loop.add_listener(sock, tag)
        return sock, port

    def end(self):
        self.loop.stop()
        self.thread.join(5)
        for sock in self.socks:
            with contextlib.suppress(OSError):
                sock.close()
        with contextlib.suppress(OSError):
            self.first.close()


@pytest.fixture
def served():
    made = []

    def start(first=None):
        running = Served(first or listening_socket())
        made.append(running)
        return running

    yield start
    for running in made:
        running.end()
        assert not running.thread.is_alive(), "the loop did not stop"


def connect(port):
    return socket.create_connection(("127.0.0.1", port), timeout=4)


def send(client, path):
    client.sendall(f"GET {path} HTTP/1.1\r\nHost: probe\r\n\r\n".encode("ascii"))


def body_of(client):
    received = b""
    while True:
        chunk = client.recv(65536)
        if not chunk:
            return received.partition(b"\r\n\r\n")[2].decode("utf-8")
        received += chunk


def ask(port, path="/x"):
    with connect(port) as client:
        send(client, path)
        return body_of(client)


def test_each_listener_added_while_the_loop_waits_serves_under_its_own_tag(served):
    """Adversarial where: the added listener waits for some other event before
    it is polled, the tag is that of the latest accept instead of the
    connection's own, or a blocking socket stalls the loop in its second
    accept."""
    running = served()
    _, port_a = running.add("a")
    _, port_b = running.add("b")

    assert ask(port_a, "/first") == "a /first"
    assert ask(port_b, "/first") == "b /first"
    with connect(port_a) as early, connect(port_b) as late:
        time.sleep(0.2)
        send(late, "/late")
        assert body_of(late) == "b /late"
        send(early, "/early")
        assert body_of(early) == "a /early", "the connection keeps the tag of the listener that accepted it"
    for round_number in range(5):
        assert ask(port_a, f"/{round_number}") == f"a /{round_number}"
        assert ask(port_b, f"/{round_number}") == f"b /{round_number}"


def test_any_thread_adds_a_listener_while_the_loop_runs(served):
    """Adversarial where: two threads adding at once lose a listener to an
    unguarded poll set, or an add from the loop's own thread deadlocks or is
    dropped."""
    running = served()
    socks = [listening_socket() for _ in range(20)]
    running.socks.extend(socks)
    ports = [port_of(sock) for sock in socks]
    start = threading.Barrier(len(socks))

    errors = []

    def add(index):
        start.wait(5)
        try:
            running.loop.add_listener(socks[index], f"t{index}")
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=add, args=(index,)) for index in range(len(socks))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert errors == []
    for index, port in enumerate(ports):
        assert ask(port) == f"t{index} /x"

    inner = listening_socket()
    running.socks.append(inner)
    inner_port = port_of(inner)
    running.waiting = (inner, "inner")
    ask(ports[0], "/add")
    assert ask(inner_port) == "inner /x"


def test_a_removed_listener_is_closed_and_every_other_still_serves(served):
    """Adversarial where: the removed socket stays listening and queues clients
    nobody answers, the removal takes connections of another listener with it,
    a second removal breaks the loop, or the tag cannot be used again."""
    running = served()
    sock_a, port_a = running.add("a")
    _, port_b = running.add("b")
    assert ask(port_a) == "a /x"

    with connect(port_b) as kept:
        send(kept, "/hold")
        assert kept.recv(4096).endswith(b"held\n")
        running.loop.remove_listener("a")
        assert until(lambda: sock_a.fileno() == -1), "the removed listener's socket is still open"
        running.loop.call(running.held[0].write, b"more\n")
        assert kept.recv(4096) == b"more\n", "a held connection of another listener was lost"

    handled = len(running.seen)
    with contextlib.suppress(OSError):
        with connect(port_a) as refused:
            send(refused, "/gone")
            refused.settimeout(1)
            refused.recv(4096)
    assert len(running.seen) == handled, "the removed listener still reaches the handler"

    running.loop.remove_listener("a")
    running.loop.remove_listener("never-added")
    for _ in range(5):
        assert ask(port_b) == "b /x"
    assert ask(running.first_port).endswith(" /x"), "the listener given to the loop still serves"

    _, port_again = running.add("a")
    assert ask(port_again) == "a /x"


class FailingListener:
    """A real listening socket whose every `accept` raises."""

    def __init__(self):
        self.sock = listening_socket()
        self.port = port_of(self.sock)
        self.accepts = 0
        self.closed = False

    def fileno(self):
        return self.sock.fileno()

    def setblocking(self, flag):
        self.sock.setblocking(flag)

    def getsockname(self):
        return self.sock.getsockname()

    def accept(self):
        self.accepts += 1
        raise OSError(errno.ENOTSOCK, "injected accept failure")

    def close(self):
        self.closed = True
        self.sock.close()


@pytest.mark.parametrize("failing", ["an added listener", "the listener given to the loop"])
def test_a_failed_accept_closes_that_listener_only(served, failing):
    """Adversarial where: the failing listener stays in the poll and is accepted
    on for ever, its error ends the loop or closes the others, or the loop reads
    its own end from the first listener being gone and leaves the rest open."""
    broken = FailingListener()
    if failing == "an added listener":
        running = served()
        running.loop.add_listener(broken, "broken")
        running.socks.append(broken)
    else:
        running = served(broken)
    sock_b, port_b = running.add("b")
    assert ask(port_b) == "b /x"

    with connect(broken.port):
        assert until(lambda: broken.accepts >= 1), "the loop never accepted on the listener"
        assert until(lambda: broken.closed), "the listener whose accept failed was not closed"
        time.sleep(0.3)
    assert broken.accepts <= 2, f"the failed listener was accepted on {broken.accepts} times"
    assert running.thread.is_alive()
    for _ in range(3):
        assert ask(port_b) == "b /x"

    running.loop.stop()
    running.thread.join(5)
    assert not running.thread.is_alive()
    assert sock_b.fileno() == -1, "stopping left a listener open"


def test_stopping_the_loop_gives_every_listening_socket_back(served):
    """Adversarial where: `close` closes only the listener given to the loop, so
    every added port stays held by the process."""
    running = served()
    added = [running.add(tag) for tag in ("a", "b", "c")]
    for tag, (_, port) in zip(("a", "b", "c"), added):
        assert ask(port) == f"{tag} /x"
    running.loop.stop()
    running.thread.join(5)
    assert [sock.fileno() for sock, _ in added] == [-1, -1, -1]
    assert running.first.fileno() == -1


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
