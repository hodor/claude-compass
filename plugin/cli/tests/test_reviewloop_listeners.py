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


def knock(port):
    """A client that has tried to connect to a listener that may close before
    `connect` returns, which resets the connection."""
    client = socket.socket()
    client.settimeout(4)
    with contextlib.suppress(ConnectionError):
        client.connect(("127.0.0.1", port))
    return client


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

    with knock(broken.port):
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


def on_loop(running, fn):
    """The result of `fn()` run on the loop's thread."""
    done = threading.Event()
    results, errors = [], []

    def run():
        try:
            results.append(fn())
        except Exception as error:
            errors.append(error)
        finally:
            done.set()

    running.loop.call(run)
    assert done.wait(3), "the loop never ran the call"
    if errors:
        raise errors[0]
    return results[0]


def loop_is_idle(running):
    """Whether the loop's thread sleeps while no client talks to it."""
    before = on_loop(running, time.thread_time)
    time.sleep(0.5)
    return on_loop(running, time.thread_time) - before < 0.2


def port_is_free(port):
    try:
        socket.create_server(("127.0.0.1", port)).close()
    except OSError:
        return False
    return True


def as_the_socket_raises(name):
    """The error `accept` raises for the errno `name`; a Winsock code reaches
    `OSError` as a Windows error."""
    code = getattr(errno, name)
    if sys.platform == "win32" and name.startswith("WSA"):
        return OSError(0, f"injected {name}", None, code)
    return OSError(code, f"injected {name}")


class ScriptedListener(FailingListener):
    """A real listening socket whose `accept` raises the scripted errors, one a
    call, and then accepts."""

    def __init__(self, errors):
        super().__init__()
        self.errors = list(errors)

    def accept(self):
        self.accepts += 1
        if self.errors:
            raise self.errors.pop(0)
        return self.sock.accept()


ABORTS = ["ECONNABORTED", "ECONNRESET", "WSAECONNABORTED", "WSAECONNRESET"]
PASSING = ["EMFILE", "ENFILE", "ENOBUFS", "ENOMEM", "EPROTO", "ENETDOWN", "ENETUNREACH", "EHOSTUNREACH",
           "EHOSTDOWN", "ENONET", "ENOPROTOOPT", "EOPNOTSUPP", "EPERM",
           "WSAEMFILE", "WSAENOBUFS", "WSAENETDOWN"]


@pytest.mark.parametrize("name", [name for name in ABORTS + PASSING
                                  if hasattr(errno, name) and (sys.platform == "win32" or not name.startswith("WSA"))])
def test_an_accept_error_that_passes_leaves_the_port_open(served, name):
    """Adversarial where: a client that gave up, or a shortage or network fault,
    is read as a broken listener, so one such error takes a project's port
    away until the process ends."""
    running = served()
    listener = ScriptedListener([as_the_socket_raises(name) for _ in range(3)])
    running.socks.append(listener)
    running.loop.add_listener(listener, "a")

    assert ask(listener.port) == "a /x", "the client that waited through the errors was not served"
    assert ask(listener.port) == "a /x"
    assert listener.errors == [], "the loop did not meet every scripted error"
    assert not listener.closed
    assert running.logged == []


@pytest.mark.parametrize("when", ["after the loop ended", "after closing a loop that never ran",
                                  "while the loop closes"])
def test_a_listener_added_to_a_closed_loop_is_closed(served, when):
    """Adversarial where: the call waits in a queue nobody drains, so the socket
    stays listening and its port stays held while clients queue unanswered."""
    late = listening_socket()
    port = port_of(late)
    try:
        if when == "after closing a loop that never ran":
            first = listening_socket()
            loop = reviewloop.Loop(first, None, None, 5, 1 << 20)
            loop.close()
            loop.add_listener(late, "late")
        else:
            running = served()
            if when == "after the loop ended":
                running.loop.stop()
                running.thread.join(5)
                running.loop.add_listener(late, "late")
            else:
                with connect(running.first_port) as kept:
                    send(kept, "/hold")
                    assert kept.recv(4096).endswith(b"held\n")
                    on_loop(running, lambda: setattr(running.held[0], "on_stop",
                                                    lambda: running.loop.add_listener(late, "late")))
                    running.loop.stop()
                    running.thread.join(5)
                    assert running.logged == []
        assert late.fileno() == -1, "the socket given to a closed loop is still open"
        assert port_is_free(port)
    finally:
        late.close()


def test_a_socket_closed_before_the_loop_registers_it_is_dropped(served):
    """Adversarial where: the number -1 of a closed socket goes into the poll
    set, so the call raises on the loop's thread or the loop polls a dead entry
    for ever."""
    running = served()
    gone = [listening_socket(), listening_socket()]
    ports = [port_of(sock) for sock in gone]

    def add_then_close():
        for sock in gone:
            running.loop.add_listener(sock, "gone")
            sock.close()

    on_loop(running, add_then_close)
    _, port_b = running.add("b")
    assert ask(port_b) == "b /x"
    assert sorted(tag or "" for _, tag in on_loop(running, lambda: list(running.loop.listeners.values()))) == ["", "b"]
    assert loop_is_idle(running)
    running.loop.remove_listener("gone")
    assert ask(port_b, "/after") == "b /after"
    assert running.logged == []
    assert all(port_is_free(port) for port in ports)


@pytest.mark.parametrize("closed, closed_from", [
    ("an added listener", "another thread"),
    ("an added listener", "the loop's thread"),
    ("the listener given to the loop", "the loop's thread"),
])
def test_a_listener_closed_by_its_owner_does_not_end_the_loop(served, closed, closed_from):
    """Adversarial where: the poll reports the dead socket and the loop raises
    out of `run`, spins on it, or lets its entry hide the sockets behind it."""
    running = served()
    sock_a, _ = running.add("a")
    _, port_b = running.add("b")
    assert ask(port_b) == "b /x"
    victim = sock_a if closed == "an added listener" else running.first

    if closed_from == "another thread":
        victim.close()
    else:
        on_loop(running, victim.close)

    for _ in range(3):
        assert ask(port_b) == "b /x"
    assert running.thread.is_alive()
    assert loop_is_idle(running)
    running.loop.remove_listener("a")
    assert ask(port_b, "/after") == "b /after"
    running.loop.stop()
    running.thread.join(5)
    assert not running.thread.is_alive()


def test_the_first_listener_closed_as_the_poll_starts_does_not_end_the_loop(served):
    """Adversarial where: the owner of the listener given to the loop closes it
    while the loop goes into its poll, and the failed poll ends `run`, which
    closes every other port of the process. One attempt meets the race most of
    the time, so twenty meet it."""
    for attempt in range(20):
        running = served()
        _, port_b = running.add("b")
        assert ask(port_b) == "b /x"
        inside, go = threading.Event(), threading.Event()
        running.loop.call(lambda: (inside.set(), go.wait(3)))
        assert inside.wait(3)
        running.loop.call(lambda: None)  # the next poll returns at once
        go.set()
        running.first.close()
        running.thread.join(0.2)
        assert running.thread.is_alive(), f"the loop ended at attempt {attempt}"
        assert ask(port_b) == "b /x"


def test_a_client_that_takes_a_closed_listeners_number_is_served(served):
    """Adversarial where: the listener its owner closed is still held under the
    number the new client gets, so the client's bytes go to `accept` and the
    client is never answered."""
    running = served()
    for attempt in range(20):
        old, _ = running.add(f"old{attempt}")
        _, probe_port = running.add(f"probe{attempt}")
        assert ask(probe_port) == f"probe{attempt} /x"
        client = socket.socket()  # takes its own number before the listener's is free
        client.settimeout(4)
        with client:
            number = on_loop(running, lambda: (old.fileno(), old.close())[0])
            client.connect(("127.0.0.1", running.first_port))
            send(client, "/hold")
            assert client.recv(4096).endswith(b"held\n"), "the client was not served"
            connection = on_loop(running, lambda: running.held[-1])
            if connection.fd != number:
                continue
            running.loop.call(connection.write, b"more\n")
            assert client.recv(4096) == b"more\n"
            assert all(sock is not old for sock, _ in on_loop(running, lambda: list(running.loop.listeners.values())))
        assert ask(probe_port) == f"probe{attempt} /x"
        assert loop_is_idle(running)
        return
    pytest.skip("the system never gave a client the closed listener's number")


def hold_a_connection(running, client):
    """The `Connection` the loop holds for `client`."""
    send(client, "/hold")
    assert client.recv(4096).endswith(b"held\n"), "the client was not served"
    return on_loop(running, lambda: running.held[-1])


def test_a_client_that_takes_the_number_of_a_connection_closed_elsewhere_is_served(served):
    """Adversarial where: the connection whose socket someone else closed is
    still held under the number the new client gets, so the poll set refuses
    the number and ends the loop, or the old connection takes the new one with
    it when it closes."""
    running = served()
    _, port = running.add("a")
    for _ in range(20):
        with connect(port) as old, socket.socket() as client:  # the client takes its own number first
            client.settimeout(4)
            stale = hold_a_connection(running, old)

            def replace():
                number = stale.sock.fileno()
                stale.sock.close()
                client.connect(("127.0.0.1", port))  # accepted by the next poll
                return number

            number = on_loop(running, replace)
            connection = hold_a_connection(running, client)
            if connection.fd != number:
                continue
            assert stale.closed
            running.loop.call(connection.write, b"more\n")
            assert client.recv(4096) == b"more\n"
            assert loop_is_idle(running)
        assert ask(port) == "a /x"
        assert running.logged == []
        return
    pytest.skip("the system never gave a client the closed connection's number")


def test_a_listener_that_takes_the_number_of_a_connection_closed_elsewhere_serves(served):
    """Adversarial where: the dead connection's poll entry survives under the new
    listener, which is then never polled, or removing it leaves an entry that
    keeps the loop awake."""
    running = served()
    _, port = running.add("a")
    for attempt in range(20):
        with connect(port) as old:
            stale = hold_a_connection(running, old)

            def replace():
                number = stale.sock.fileno()
                stale.sock.close()
                new = listening_socket()
                running.add(f"new{attempt}", new)
                return new, new.fileno() == number

            new, took_the_number = on_loop(running, replace)
            if not took_the_number:
                running.loop.remove_listener(f"new{attempt}")
                continue
            assert ask(port_of(new)) == f"new{attempt} /x"
            assert stale.closed
        running.loop.remove_listener(f"new{attempt}")
        assert loop_is_idle(running)
        assert ask(port) == "a /x"
        assert running.logged == []
        return
    pytest.skip("the system never gave a new listener the closed connection's number")


def test_a_bind_queued_after_a_removal_gets_the_port(served):
    """Adversarial where: calls run out of the order they were made in, so the
    one way to take a removed listener's port again fails."""
    running = served()
    _, port = running.add("a")
    assert ask(port) == "a /x"

    def remove_and_queue_bind():
        running.loop.remove_listener("a")
        running.loop.call(lambda: running.add("again", socket.create_server(("127.0.0.1", port))))

    on_loop(running, remove_and_queue_bind)
    on_loop(running, lambda: None)  # runs after the queued bind
    assert ask(port) == "again /x"
    assert running.logged == []


def test_a_removed_listener_port_binds_again_at_once(served):
    """Adversarial where: a process that releases a project and attaches it
    again in one callback finds the port in use and moves the project to
    another address."""
    running = served()
    _, port = running.add("a")
    assert ask(port) == "a /x"

    def remove_and_bind():
        running.loop.remove_listener("a")
        return port_is_free(port)

    assert on_loop(running, remove_and_bind), "the port is still in use after remove_listener returned"


def test_a_listener_added_and_removed_in_one_callback_is_closed_at_once(served):
    """Adversarial where: the removal on the loop's thread runs ahead of the add
    still in the queue, so the listener the caller removed starts serving."""
    running = served()
    late = listening_socket()
    running.socks.append(late)
    port = port_of(late)

    def add_and_remove():
        running.loop.add_listener(late, "a")
        running.loop.remove_listener("a")
        return port_is_free(port)

    assert on_loop(running, add_and_remove), "the port is still in use after remove_listener returned"
    assert [tag for _, tag in on_loop(running, lambda: list(running.loop.listeners.values()))] == [None]
    assert running.logged == []


def test_the_service_learns_which_listener_an_error_closed(served):
    """Adversarial where: a process holding many ports loses one and keeps
    serving that project's record as if its port answered."""
    running = served()
    broken = FailingListener()
    running.socks.append(broken)
    told = []

    def record_closed(tag):
        told.append((tag, threading.current_thread(), broken.sock.fileno()))

    running.loop.add_listener(broken, "project-7", record_closed)
    with knock(broken.port):
        assert until(lambda: told), "nothing told the service that the listener closed"
    assert told == [("project-7", running.thread, -1)]
    assert any("project-7" in line for line in running.logged), f"nothing names the listener: {running.logged}"


def test_a_listener_that_takes_a_closed_listeners_number_leaves_nothing_behind(served):
    """Adversarial where: the dead listener's poll entry survives under the new
    one. Removing the new listener leaves a dead entry that starves every socket
    registered after it (`WSAPoll`), or the new listener is never registered
    (`selectors`)."""
    running = served()

    def replace(old):
        number = old.fileno()
        old.close()
        new = listening_socket()
        running.add("new", new)
        return new, new.fileno() == number

    for attempt in range(20):
        old, _ = running.add(f"old{attempt}")
        assert ask(running.first_port).endswith(" /x")
        new, took_the_number = on_loop(running, lambda: replace(old))
        if took_the_number:
            break
        running.loop.remove_listener("new")
    else:
        pytest.skip("the system never gave a new listener the closed one's number")
    assert ask(port_of(new)) == "new /x"

    later = listening_socket()
    with socket.socket() as client:  # both take their numbers before the new listener's is free
        client.settimeout(2)
        running.loop.remove_listener("new")
        assert until(lambda: new.fileno() == -1)
        running.add("later", later)
        client.connect(("127.0.0.1", port_of(later)))
        send(client, "/x")
        assert body_of(client) == "later /x"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
