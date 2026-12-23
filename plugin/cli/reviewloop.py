"""One thread serving many HTTP connections.

`Loop` blocks in one poll of its sockets (`WSAPoll` on Windows, which holds any
number of them, the `selectors` default elsewhere) with no time limit unless a
timer is due. It reads each request whole, hands it to the service on the same
thread, and writes the answer as the socket takes it. A connection the service
holds open costs its socket and a small record. Other threads reach the loop
with `call`.

It accepts on the listener it is made with and on each one `add_listener` adds,
and a connection carries the tag of the listener that accepted it.

An answer closes its connection: the loop ends its side, discards what the
client still sends, and closes once the client has, or after `LINGER_SECONDS`.
"""

import collections
import contextlib
import errno
import heapq
import itertools
import selectors
import signal
import socket
import sys
import threading
import time

HEAD_BYTES = 256 * 1024
LINE_BYTES = 64 * 1024
HEADER_LINES = 100
BACKLOG_BYTES = 16 * 1024 * 1024
LINGER_SECONDS = 5
FILE_CHUNK = 256 * 1024
# A client that takes no byte of a file for this long is closed.
STALL_SECONDS = 300
VERBS = ("GET", "POST", "OPTIONS")
# `accept` errors that pass by themselves, a shortage of the process or host, or
# a fault of the network or a firewall rule met by one waiting client; the
# listener is sound.
PASSING_ERRORS = frozenset(getattr(errno, name) for name in (
    "EMFILE", "ENFILE", "ENOBUFS", "ENOMEM", "EPROTO", "ENETDOWN", "ENETUNREACH", "EHOSTUNREACH",
    "EHOSTDOWN", "ENONET", "ENOPROTOOPT", "EOPNOTSUPP", "EPERM",
    "WSAEMFILE", "WSAENOBUFS", "WSAENETDOWN") if hasattr(errno, name))


class _WsaPoller:
    """`WSAPoll` over one array of sockets, a gap filled by the last entry."""

    _READ, _WRITE, _ERROR = 0x0100, 0x0010, 0x0001 | 0x0002 | 0x0004

    def __init__(self):
        import ctypes

        class Entry(ctypes.Structure):
            _fields_ = [("fd", ctypes.c_size_t), ("events", ctypes.c_short), ("revents", ctypes.c_short)]

        self.ctypes, self.entry = ctypes, Entry
        library = ctypes.WinDLL("ws2_32", use_last_error=True)
        library.WSAPoll.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
        self.wsa_poll = library.WSAPoll
        self.array = (Entry * 16)()
        self.count = 0
        self.places = {}

    def register(self, fd):
        if self.count == len(self.array):
            grown = (self.entry * (self.count * 2))()
            self.ctypes.memmove(grown, self.array, self.ctypes.sizeof(self.array))
            self.array = grown
        entry = self.array[self.count]
        entry.fd, entry.events, entry.revents = fd, self._READ, 0
        self.places[fd] = self.count
        self.count += 1

    def want_write(self, fd, wanted):
        self.array[self.places[fd]].events = self._READ | (self._WRITE if wanted else 0)

    def unregister(self, fd):
        place = self.places.pop(fd)
        self.count -= 1
        if place != self.count:
            last = self.array[self.count]
            entry = self.array[place]
            entry.fd, entry.events, entry.revents = last.fd, last.events, last.revents
            self.places[entry.fd] = place

    def poll(self, timeout):
        millis = -1 if timeout is None else max(0, int(timeout * 1000 + 0.999))
        ready = self.wsa_poll(self.array, self.count, millis)
        if ready < 0:
            raise OSError(self.ctypes.get_last_error(), "the sockets could not be polled")
        found = []
        for place in range(self.count):
            if len(found) >= ready:
                break
            entry = self.array[place]
            if entry.revents:
                found.append((entry.fd, bool(entry.revents & (self._READ | self._ERROR)),
                              bool(entry.revents & self._WRITE)))
        return found

    def close(self):
        pass


class _SelectorPoller:
    def __init__(self):
        self.selector = selectors.DefaultSelector()

    def register(self, fd):
        self.selector.register(fd, selectors.EVENT_READ)

    def want_write(self, fd, wanted):
        self.selector.modify(fd, selectors.EVENT_READ | (selectors.EVENT_WRITE if wanted else 0))

    def unregister(self, fd):
        self.selector.unregister(fd)

    def poll(self, timeout):
        return [(key.fd, bool(events & selectors.EVENT_READ), bool(events & selectors.EVENT_WRITE))
                for key, events in self.selector.select(timeout)]

    def close(self):
        self.selector.close()


class Headers:
    """The header fields of a request, looked up by name in any case."""

    def __init__(self):
        self.fields = {}

    def add(self, name, value):
        self.fields.setdefault(name.lower(), []).append(value)

    def get(self, name, default=None):
        found = self.fields.get(name.lower())
        return found[0] if found else default

    def get_all(self, name, default=None):
        return self.fields.get(name.lower(), default)


class Request:
    """One request: its verb, target and headers, and the body bytes that
    arrived. `timed_out` marks a body the client stopped sending."""

    def __init__(self, method, target, headers):
        self.method = method
        self.target = target
        self.headers = headers
        self.body = b""
        self.timed_out = False
        self.length = 0


def parse_head(head):
    """`(request, None)` of the bytes before the blank line, or `(None, status)`
    with the status that refuses them."""
    lines = head.split(b"\n")
    if len(lines[0]) > LINE_BYTES:
        return None, 414
    words = lines[0].decode("iso-8859-1").rstrip("\r").split()
    if len(words) != 3 or not words[2].startswith("HTTP/"):
        return None, 400
    if len(lines) - 1 > HEADER_LINES or any(len(line) > LINE_BYTES for line in lines[1:]):
        return None, 431
    headers = Headers()
    for line in lines[1:]:
        name, colon, value = line.decode("iso-8859-1").rstrip("\r").partition(":")
        if colon:
            headers.add(name.strip(), value.strip())
    if words[0] not in VERBS:
        return None, 501
    return Request(words[0], words[1], headers), None


class Timer:
    def __init__(self, fn):
        self.fn = fn
        self.cancelled = False

    def cancel(self):
        self.cancelled = True
        self.fn = None


class Connection:
    """One client. `write` queues bytes and `send_file` a file after them; `hold`
    keeps the connection after its request is handled; `finish` closes it once
    the queue is sent. `tag` is that of the listener that accepted it."""

    __slots__ = ("loop", "sock", "fd", "inbox", "outbox", "request", "held", "finishing", "shut", "closed",
                 "timer", "on_close", "on_stop", "writing", "source", "tag")

    def __init__(self, loop, sock, tag):
        self.loop = loop
        self.sock = sock
        self.tag = tag
        self.fd = sock.fileno()
        self.inbox = bytearray()
        self.outbox = bytearray()
        self.request = None
        self.held = self.finishing = self.shut = self.closed = self.writing = False
        self.timer = None
        self.on_close = None
        self.on_stop = None
        self.source = None

    def hold(self, on_close, on_stop=None):
        """Keep the connection open after its request. `on_close` runs when it
        closes, `on_stop` first when the loop ends."""
        self.held = True
        self.on_close = on_close
        self.on_stop = on_stop

    def write(self, data):
        """Queue `data`. A held connection whose client has left
        `BACKLOG_BYTES` unread is closed."""
        if self.closed or self.shut:
            return
        if self.held and len(self.outbox) > BACKLOG_BYTES:
            self.close()
            return
        self.outbox += data
        self.flush()

    def send_file(self, head, source):
        """Queue `head`, then the bytes of `source` (`read(count)`, `close()`),
        read one chunk each time the socket has taken the one before."""
        if self.closed or self.shut:
            source.close()
            return
        self.source = source
        self.write(head)

    def drop_source(self):
        source, self.source = self.source, None
        if source is not None:
            source.close()

    def flush(self):
        try:
            if self.source is not None and not self.outbox:
                self.outbox += self.source.read(FILE_CHUNK)
                if not self.outbox:
                    self.drop_source()
            while self.outbox:
                sent = self.sock.send(self.outbox)
                del self.outbox[:sent]
                if self.source is not None:
                    self.clear_timer()
                    self.timer = self.loop.after(STALL_SECONDS, self.close)
        except BlockingIOError:
            pass
        except OSError:
            self.close()
            return
        wanted = bool(self.outbox) or self.source is not None
        if wanted != self.writing:
            self.writing = wanted
            self.loop.poller.want_write(self.fd, wanted)
        if self.finishing and not wanted and not self.shut:
            self.shut = True
            with contextlib.suppress(OSError):
                self.sock.shutdown(socket.SHUT_WR)
            self.linger()

    def linger(self):
        self.clear_timer()
        self.timer = self.loop.after(LINGER_SECONDS, self.close)

    def clear_timer(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def finish(self):
        if not self.closed and not self.finishing:
            self.finishing = True
            self.clear_timer()
            self.flush()
            if not self.closed and not self.shut and self.source is None:
                self.timer = self.loop.after(self.loop.request_seconds, self.close)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.clear_timer()
        self.drop_source()
        self.loop.drop(self)
        with contextlib.suppress(OSError):
            self.sock.close()
        done, self.on_close = self.on_close, None
        if done is not None:
            done()

    def receive(self):
        try:
            data = self.sock.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            self.close()
            return
        if self.shut:
            if data:
                self.linger()
            else:
                self.close()
            return
        if self.held or self.finishing:
            if not data:
                self.close()
            return
        self.inbox += data
        self.advance(ended=not data)

    def advance(self, ended=False, timed_out=False):
        """Hand the request on once it is whole, or as much of it as will come."""
        if self.request is None:
            end = self.inbox.find(b"\r\n\r\n")
            if end < 0:
                if len(self.inbox) > HEAD_BYTES:
                    self.loop.refuse(self, 431)
                elif ended or timed_out:
                    self.close()
                return
            request, status = parse_head(bytes(self.inbox[:end]))
            del self.inbox[: end + 4]
            if request is None:
                self.loop.refuse(self, status)
                return
            self.request = request
            declared = (request.headers.get("Content-Length") or "").strip()
            if request.method == "POST" and declared.isdigit() and len(declared) <= 15:
                request.length = int(declared) if int(declared) <= self.loop.body_limit else 0
        request = self.request
        if len(self.inbox) < request.length and not ended and not timed_out:
            return
        request.body = bytes(self.inbox)
        request.timed_out = timed_out
        self.inbox = bytearray()
        self.request = None
        self.clear_timer()
        self.loop.handle(self, request)


def describe_error(error):
    """The type and message of `error` on one line."""
    return " ".join(f"{type(error).__name__}: {error}".split())


def write_error(message):
    """Write `message` to stderr, where there is one."""
    with contextlib.suppress(OSError, ValueError, AttributeError):
        sys.stderr.write(f"compass review: {message}\n")


class Loop:
    """The poll loop over `listener`, tagged None, and the listeners added to it;
    `handle(connection, request)` answers each request and `refuse(connection,
    status)` one that cannot be read. `log` gets one line for each callback that
    raises and each listener closed by an error.

    A listener or connection socket closed by someone else does not end the
    loop, which drops it when it meets it."""

    def __init__(self, listener, handle, refuse, request_seconds, body_limit, log=write_error):
        listener.setblocking(False)
        self.on_request = handle
        self.on_refuse = refuse
        self.request_seconds = request_seconds
        self.body_limit = body_limit
        self.log = log
        self.connections = {}
        self.poller = _WsaPoller() if sys.platform == "win32" else _SelectorPoller()
        self.wake_in, self.wake_out = socket.socketpair()
        self.wake_in.setblocking(False)
        self.wake_out.setblocking(False)
        self.listeners = {}
        self.closed_callbacks = {}
        self._listen(listener, None, required=True)
        self.poller.register(self.wake_in.fileno())
        self.calls = collections.deque()
        self.timers = []
        self.order = itertools.count()
        self.stopping = self.closed = False
        self.ended = threading.Event()
        self.thread = None
        self.closing = threading.Lock()

    def call(self, fn, *args):
        """Run `fn(*args)` on the loop's thread."""
        self.calls.append((fn, args))
        with contextlib.suppress(OSError):
            self.wake_out.send(b"x")

    def add_listener(self, sock, tag, on_closed=None):
        """Accept on `sock`, a listening socket that the loop closes from now on,
        and give each of its connections `tag`; for any thread. `on_closed(tag)`
        runs on the loop's thread when an error makes the loop close it."""
        sock.setblocking(False)
        self.call(self._listen, sock, tag, on_closed)
        if self.closed:
            sock.close()

    def remove_listener(self, tag):
        """Close the listeners of `tag`, leaving the connections they accepted;
        for any thread. On the loop's thread they are closed on return. From
        another thread they close when the loop takes the call, which can be
        after the return, and calls take effect in the order they were made."""
        if not self.is_own_thread():
            self.call(self._unlisten_tag, tag)
            return
        for fn, args in list(self.calls):
            if fn == self._listen and args[1] == tag:  # added, not yet taken
                with contextlib.suppress(OSError):
                    args[0].close()
        self._unlisten_tag(tag)

    def _listen(self, sock, tag, on_closed=None, required=False):
        """Poll `sock`. A `required` listener that cannot be polled raises."""
        fd = sock.fileno()
        if fd < 0:  # already closed
            return
        if fd in self.listeners:  # its owner closed it, which freed the number
            self._forget(fd)
        self._close_holder(fd)
        try:
            self.poller.register(fd)
        except OSError as error:
            with contextlib.suppress(OSError):
                sock.close()
            if required:
                raise
            self._report_closed(tag, error, on_closed)
            return
        self.listeners[fd] = (sock, tag)
        self.closed_callbacks[fd] = on_closed

    def _forget(self, fd):
        """Take the listener of `fd` out of the poll set."""
        del self.listeners[fd]
        del self.closed_callbacks[fd]
        self.poller.unregister(fd)

    def _unlisten(self, fd):
        sock, _ = self.listeners[fd]
        self._forget(fd)
        with contextlib.suppress(OSError):
            sock.close()

    def _lose(self, fd, error):
        """Close the listener of `fd`, which `error` made unusable, and report it."""
        tag = self.listeners[fd][1]
        on_closed = self.closed_callbacks[fd]
        self._unlisten(fd)
        self._report_closed(tag, error, on_closed)

    def _report_closed(self, tag, error, on_closed):
        self.log(f"the listener tagged {tag!r} was closed ({describe_error(error)})")
        if on_closed is not None:
            self._guarded(on_closed, tag)

    def _close_holder(self, fd):
        """Close the connection still held under `fd`, a number that a new socket
        has, so someone else closed the connection's socket."""
        held = self.connections.get(fd)
        if held is not None:
            self._guarded(held.close)

    def _unlisten_tag(self, tag):
        for fd, (_, tagged) in list(self.listeners.items()):
            if tagged == tag:
                self._unlisten(fd)

    def after(self, seconds, fn):
        """A `Timer` that runs `fn` once, `seconds` from now; for the loop's
        thread."""
        timer = Timer(fn)
        heapq.heappush(self.timers, (time.monotonic() + seconds, next(self.order), timer))
        return timer

    def is_own_thread(self):
        return self.thread is threading.current_thread()

    def stop(self):
        self.stopping = True
        with contextlib.suppress(OSError):
            self.wake_out.send(b"x")

    def refuse(self, connection, status):
        self.on_refuse(connection, status)
        connection.finish()

    def handle(self, connection, request):
        self.on_request(connection, request)
        if not connection.held:
            connection.finish()

    def drop(self, connection):
        if self.connections.pop(connection.fd, None) is not None:
            self.poller.unregister(connection.fd)

    def _accept(self, fd):
        listener, tag = self.listeners[fd]
        while fd in self.listeners:  # an `on_close` run from here may remove it
            try:
                sock, _ = listener.accept()
            except (BlockingIOError, ConnectionError):  # none waiting, or a client that gave up
                return
            except OSError as error:
                if error.errno not in PASSING_ERRORS:
                    self._lose(fd, error)
                return
            sock.setblocking(False)
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connection = Connection(self, sock, tag)
            # A socket closed by someone else can still be held under the number this client now has.
            if connection.fd in self.listeners:
                self._unlisten(connection.fd)
            self._close_holder(connection.fd)
            self.connections[connection.fd] = connection
            self.poller.register(connection.fd)
            connection.timer = self.after(self.request_seconds,
                                          lambda held=connection: held.advance(timed_out=True))

    def _next_wait(self):
        while self.timers and self.timers[0][2].cancelled:
            heapq.heappop(self.timers)
        return max(0, self.timers[0][0] - time.monotonic()) if self.timers else None

    def _poll(self):
        """The ready sockets. A poll that fails on a socket closed under the loop
        drops that socket and reports none ready."""
        try:
            return self.poller.poll(self._next_wait())
        except OSError as error:
            if not self._drop_closed(error):
                raise
            return []

    def _drop_closed(self, error):
        """Drop each socket that no longer has its number, and return whether it
        dropped one."""
        listeners = [fd for fd, (sock, _) in self.listeners.items() if sock.fileno() != fd]
        for fd in listeners:
            if fd in self.listeners:  # an `on_closed` before it may have removed it
                self._lose(fd, error)
        connections = [held for held in self.connections.values() if held.sock.fileno() != held.fd]
        for connection in connections:
            self._guarded(connection.close)
        return bool(listeners or connections)

    def _guarded(self, fn, *args):
        try:
            fn(*args)
        except Exception as error:  # noqa: BLE001
            self.log(describe_error(error))

    def run(self):
        """Serve until `stop`; a signal wakes the poll when this is the main
        thread."""
        self.thread = threading.current_thread()
        former = None
        if self.thread is threading.main_thread():
            former = signal.set_wakeup_fd(self.wake_out.fileno(), warn_on_full_buffer=False)
        try:
            while not self.stopping:
                for fd, readable, writable in self._poll():
                    if fd in self.listeners:
                        self._accept(fd)
                    elif fd == self.wake_in.fileno():
                        with contextlib.suppress(OSError):
                            while self.wake_in.recv(4096):
                                pass
                    else:
                        connection = self.connections.get(fd)
                        if connection is not None and writable:
                            self._guarded(connection.flush)
                        if connection is not None and readable and not connection.closed:
                            self._guarded(connection.receive)
                while self.calls:
                    fn, args = self.calls.popleft()
                    self._guarded(fn, *args)
                now = time.monotonic()
                due = []
                while self.timers and self.timers[0][0] <= now:
                    due.append(heapq.heappop(self.timers)[2])
                # A timer set by one of these waits for the next poll, so sockets are served between.
                for timer in due:
                    if not timer.cancelled:
                        self._guarded(timer.fn)
        finally:
            if former is not None:
                signal.set_wakeup_fd(former)
            self.close()
            self.ended.set()

    def close(self):
        """Send what is queued, then give every socket back."""
        with self.closing:
            if self.closed:
                return
            self.stopping = True
            for connection in list(self.connections.values()):
                if connection.on_stop is not None:
                    self._guarded(connection.on_stop)
                if connection.outbox:
                    with contextlib.suppress(OSError):
                        connection.sock.settimeout(1.0)
                        connection.sock.sendall(connection.outbox)
                connection.close()
            for fd in list(self.listeners):
                self._unlisten(fd)
            # Set before the queue is drained, so `add_listener` or the drain closes every late socket.
            self.closed = True
            while self.calls:
                fn, args = self.calls.popleft()
                if fn == self._listen:
                    with contextlib.suppress(OSError):
                        args[0].close()
            self.wake_in.close()
            self.wake_out.close()
            self.poller.close()
