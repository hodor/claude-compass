"""Wait for files of one or more folders to change while using no processor time.

`FolderWatch` blocks on the operating system's own notification: overlapped
`ReadDirectoryChangesW` reads on one completion port on Windows, one inotify
descriptor on Linux. `wait` returns the `(folder, name)` of each file that
changed, `name` being None when the system dropped names and the folder has to
be read again, and `folder` None as well when any folder may have changed. A
change made between two calls of `wait` is kept and answers the next call. On
other systems, and for a folder the system will not watch, listings are compared
every `FALLBACK_SECONDS`.

A folder added with `tree` stands for everything under it. Windows watches it
with one handle, so folders inside it can be renamed, removed and made again;
elsewhere each folder added under it is watched by itself.

A watched folder that is removed is named `(folder, None)` once and forgotten;
`add` watches it again. `remove` stops watching one, which on Windows frees the
folders above it to be renamed.

One thread calls `wait`; `add`, `remove`, `interrupt` and `close` may be called
from any thread.

`keep_watching` runs the thread of a watch: a failure is logged, and the watch is
restarted after a pause.
"""

import collections
import contextlib
import ctypes
import itertools
import os
import select
import struct
import sys
import threading
import time

FALLBACK_SECONDS = 1.0
# The pause before a failed watch is restarted; it doubles up to the second figure while failures
# follow each other, and starts over once a watch has run that long without one.
RESTART_SECONDS = 1
RESTART_LIMIT_SECONDS = 30
BUFFER_BYTES = 64 * 1024
# The buffers of reads that never completed, kept alive for the system to write into.
_ABANDONED = []


def read_listing(directory):
    """The name, time and size of each entry of `directory`, sorted, or None
    when it cannot be listed."""
    found = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                with contextlib.suppress(OSError):
                    stat = entry.stat()
                    found.append((entry.name, stat.st_mtime_ns, stat.st_size))
    except OSError:
        return None
    return sorted(found)


def give_back_memory():
    """Return the pages of this process that are not in use to the system
    (Windows), for a process about to sleep; each comes back when it is next
    touched."""
    if sys.platform != "win32":
        return
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.K32EmptyWorkingSet.argtypes = [ctypes.c_void_p]
    kernel.K32EmptyWorkingSet(kernel.GetCurrentProcess())


def folder_key(directory):
    """The name under which `wait` reports `directory`."""
    return os.path.normcase(os.path.abspath(directory))


class _Overlapped(ctypes.Structure):
    _fields_ = [("internal", ctypes.c_void_p), ("internal_high", ctypes.c_void_p), ("offset", ctypes.c_uint32),
                ("offset_high", ctypes.c_uint32), ("event", ctypes.c_void_p)]


class _WindowsWatch:
    """Directory handles bound to one completion port, each with a read of its
    changes pending."""

    _FILTER = 0x001 | 0x002 | 0x008 | 0x010  # file name, folder name, size, last write
    _WAKE = 0  # the completion key of a posted wake-up; folders count from 1
    _TIMEOUT = 258
    trees = True

    def __init__(self):
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateIoCompletionPort.restype = wintypes.HANDLE
        kernel.CreateIoCompletionPort.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.c_size_t, wintypes.DWORD]
        kernel.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL,
                                                 wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        kernel.GetQueuedCompletionStatus.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                                     ctypes.c_void_p, wintypes.DWORD]
        kernel.PostQueuedCompletionStatus.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_size_t,
                                                      ctypes.c_void_p]
        kernel.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel = kernel
        self.invalid = ctypes.c_void_p(-1).value
        self.port = kernel.CreateIoCompletionPort(self.invalid, None, 0, 1)
        if not self.port:
            raise OSError(ctypes.get_last_error(), "no completion port")
        self.folders = {}
        # Stopped watches whose cancelled read has not completed yet.
        self.closing = {}
        self.numbers = itertools.count(1)
        self.dropped = []

    def open(self, directory, tree):
        """What `start` needs to watch `directory`, or None when it cannot be
        watched."""
        handle = self.kernel.CreateFileW(str(directory), 0x0001, 0x0007, None, 3, 0x02000000 | 0x40000000, None)
        if handle is None or handle == self.invalid:
            return None
        return handle, os.path.abspath(directory), tree

    def start(self, key, held):
        handle, directory, tree = held
        number = next(self.numbers)
        if not self.kernel.CreateIoCompletionPort(handle, self.port, number, 0):
            self.kernel.CloseHandle(handle)
            self.dropped.append(key)
            return
        folder = self.folders[number] = (key, handle, ctypes.create_string_buffer(BUFFER_BYTES), _Overlapped(),
                                         directory, tree)
        if not self._read(folder):
            self._drop(number)

    def _read(self, folder):
        _, handle, buffer, overlapped, _, tree = folder
        ctypes.memset(ctypes.byref(overlapped), 0, ctypes.sizeof(overlapped))
        return self.kernel.ReadDirectoryChangesW(handle, buffer, BUFFER_BYTES, tree, self._FILTER, None,
                                                 ctypes.byref(overlapped), None)

    def _drop(self, number):
        """Forget a folder that has no read pending."""
        folder = self.folders.pop(number)
        self.kernel.CloseHandle(folder[1])
        self.dropped.append(folder[0])

    def stop(self, key):
        for number in [n for n, folder in self.folders.items() if folder[0] == key]:
            folder = self.closing[number] = self.folders.pop(number)
            self.kernel.CancelIoEx(folder[1], None)
            self.kernel.CloseHandle(folder[1])

    def _completion(self, millis):
        size, key, overlapped = ctypes.c_uint32(), ctypes.c_size_t(), ctypes.c_void_p()
        done = self.kernel.GetQueuedCompletionStatus(self.port, ctypes.byref(size), ctypes.byref(key),
                                                     ctypes.byref(overlapped), millis)
        return done, size.value, key.value, overlapped.value

    def wait(self, timeout):
        """`[(folder key, name or None)]`, empty on a timeout or a posted wake-up."""
        millis = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000 + 0.999))
        done, size, number, overlapped = self._completion(millis)
        if overlapped:
            self.closing.pop(number, None)
        if not done and not overlapped and ctypes.get_last_error() != self._TIMEOUT:
            raise OSError(ctypes.get_last_error(), "the completion port failed")
        folder = self.folders.get(number)
        if folder is None or (not done and not overlapped):
            return []
        key, _, buffer, _, directory, tree = folder
        if not done or not size or not os.path.isdir(directory):
            # Names were lost, or the folder is gone: watch what the path holds now.
            self._drop(number)
            held = self.open(directory, tree)
            if held is not None:
                self.dropped.remove(key)
                self.start(key, held)
            return [(None if tree else key, None)]
        found = []
        raw = buffer.raw[:size]
        offset = 0
        while offset + 12 <= len(raw):
            following, _, length = struct.unpack_from("<III", raw, offset)
            name = raw[offset + 12:offset + 12 + length].decode("utf-16-le", errors="replace")
            if tree:
                inside, name = os.path.split(name)
                found.append((folder_key(os.path.join(directory, inside)), name))
            else:
                found.append((key, name))
            if not following:
                break
            offset += following
        if not self._read(folder):
            self._drop(number)
            found.append((key, None))
        return found

    def post(self):
        self.kernel.PostQueuedCompletionStatus(self.port, 0, self._WAKE, None)

    def release(self):
        # A buffer lives until the completion of its cancelled read has arrived.
        pending = set(self.folders)
        for number in pending:
            self.kernel.CancelIoEx(self.folders[number][1], None)
        pending |= set(self.closing)
        deadline = time.monotonic() + FALLBACK_SECONDS * 5
        while pending and time.monotonic() < deadline:
            done, _, number, overlapped = self._completion(100)
            if overlapped:
                pending.discard(number)
            elif not done and ctypes.get_last_error() != self._TIMEOUT:
                break
        for folder in self.folders.values():
            self.kernel.CloseHandle(folder[1])
        _ABANDONED.extend({**self.folders, **self.closing}[number] for number in pending
                          if number in self.folders or number in self.closing)
        self.kernel.CloseHandle(self.port)


class _InotifyWatch:
    """One inotify descriptor beside a pipe that ends the wait."""

    # modify, close after write, moved from, moved to, create, delete, delete self, move self
    _FLAGS = 0x002 | 0x008 | 0x040 | 0x080 | 0x100 | 0x200 | 0x400 | 0x800
    _OVERFLOW = 0x4000
    _IGNORED = 0x8000
    _MOVED = 0x800
    trees = False

    def __init__(self):
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.queue = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.queue < 0:
            raise OSError(ctypes.get_errno(), "inotify is not available")
        self.read_end, self.write_end = os.pipe()
        self.folders = {}
        self.dropped = []

    def open(self, directory, tree):
        number = self.libc.inotify_add_watch(self.queue, os.fsencode(str(directory)), self._FLAGS)
        return None if number < 0 else number

    def start(self, key, number):
        self.folders[number] = key

    def stop(self, key):
        for number in [n for n, held in self.folders.items() if held == key]:
            del self.folders[number]
            self.libc.inotify_rm_watch(self.queue, number)

    def wait(self, timeout):
        ready, _, _ = select.select([self.queue, self.read_end], [], [], timeout)
        if self.read_end in ready:
            os.read(self.read_end, 4096)
        found = []
        if self.queue in ready:
            with contextlib.suppress(BlockingIOError):
                while True:
                    raw = os.read(self.queue, BUFFER_BYTES)
                    offset = 0
                    while offset + 16 <= len(raw):
                        number, mask, _, length = struct.unpack_from("iIII", raw, offset)
                        name = os.fsdecode(raw[offset + 16:offset + 16 + length].rstrip(b"\0"))
                        offset += 16 + length
                        if mask & self._OVERFLOW:
                            found.append((None, None))
                        elif mask & self._IGNORED:
                            if number in self.folders:
                                key = self.folders.pop(number)
                                self.dropped.append(key)
                                found.append((key, None))
                        elif mask & self._MOVED:
                            self.libc.inotify_rm_watch(self.queue, number)
                        elif number in self.folders:
                            found.append((self.folders[number], name))
        return found

    def post(self):
        os.write(self.write_end, b"x")

    def release(self):
        for descriptor in (self.queue, self.read_end, self.write_end):
            os.close(descriptor)


class _ListingWatch:
    """Each folder's names, times and sizes, compared every `FALLBACK_SECONDS`."""

    trees = False

    def __init__(self):
        self.posted = threading.Event()
        self.folders = {}
        self.dropped = []

    def open(self, directory, tree=False):
        return (str(directory), read_listing(directory)) if os.path.isdir(directory) else None

    def start(self, key, held):
        self.folders[key] = list(held)

    def stop(self, key):
        self.folders.pop(key, None)

    def wait(self, timeout):
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            found = []
            for key, held in list(self.folders.items()):
                now = read_listing(held[0])
                if now != held[1]:
                    before = {entry[0]: entry for entry in held[1] or ()}
                    after = {entry[0]: entry for entry in now or ()}
                    found += [(key, name) for name in set(before) | set(after) if before.get(name) != after.get(name)]
                    held[1] = now
            left = FALLBACK_SECONDS if deadline is None else min(FALLBACK_SECONDS, deadline - time.monotonic())
            if found or left <= 0 or self.posted.wait(left):
                self.posted.clear()
                return found

    def post(self):
        self.posted.set()

    def release(self):
        pass


def _open_watch():
    native = _WindowsWatch if sys.platform == "win32" else _InotifyWatch if sys.platform.startswith("linux") else None
    if native is not None:
        with contextlib.suppress(OSError, AttributeError):
            return native()
    return _ListingWatch()


class FolderWatch:
    """The watch of a growing set of folders."""

    def __init__(self):
        self._watch = _open_watch()
        self._lock = threading.Lock()
        self._turn = threading.Lock()
        self._added = collections.deque()
        self._keys = set()
        self._trees = set()
        self._refused = _ListingWatch()
        self._restarted = False
        self._closing = threading.Event()
        self.closed = False

    def add(self, directory, tree=False):
        """Watch `directory` too, and with `tree` what is under it; True when
        its changes will be reported. A change made after this returns is."""
        key = folder_key(directory)
        with self._lock:
            if self.closed:
                return False
            if key in self._keys or any(key.startswith(root + os.sep) for root in self._trees):
                return True
            try:
                self._added.remove((key, None, None))
            except ValueError:
                pass
            else:
                self._keys.add(key)
                return True
            held = self._watch.open(directory, tree and self._watch.trees)
            if held is None:
                listed = self._refused.open(directory)
                if listed is None:
                    return False
                self._refused.start(key, listed)
                self._watch.post()
                return True
            self._keys.add(key)
            if tree and self._watch.trees:
                self._trees.add(key)
            if self._turn.acquire(blocking=False):
                self._watch.start(key, held)
                self._turn.release()
                return True
            started = threading.Event()
            self._added.append((key, held, started))
            self._watch.post()
        started.wait(FALLBACK_SECONDS * 5)
        return True

    def remove(self, directory):
        """Stop watching `directory`."""
        key = folder_key(directory)
        with self._lock:
            if self.closed:
                return
            self._keys.discard(key)
            self._trees.discard(key)
            if self._turn.acquire(blocking=False):
                self._stop(key)
                self._turn.release()
            else:
                self._added.append((key, None, None))
                self._watch.post()

    def wait(self, timeout=None):
        """The `(folder key, name or None)` of the changes, empty after
        `timeout` seconds without one, after an `interrupt` or once closed."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._turn:
            while not self.closed:
                if self._restarted:
                    self._restarted = False
                    return [(None, None)]
                self._start_added()
                left = None if deadline is None else max(0, deadline - time.monotonic())
                listed = bool(self._refused.folders)
                if listed:
                    left = FALLBACK_SECONDS if left is None else min(left, FALLBACK_SECONDS)
                found = self._watch.wait(left)
                if listed:
                    self._refused.posted.set()
                    found = found + self._refused.wait(0)
                self._forget_dropped()
                timed_out = deadline is not None and time.monotonic() >= deadline
                if found or (not self._added and (not listed or timed_out)):
                    self._start_added()
                    return found
            return []

    def _forget_dropped(self):
        if self._watch.dropped:
            with self._lock:
                for key in self._watch.dropped:
                    self._keys.discard(key)
                    self._trees.discard(key)
                self._watch.dropped.clear()

    def _stop(self, key):
        """Stop watching `key`; the thread that holds `_turn` calls this."""
        self._refused.stop(key)
        self._watch.stop(key)

    def _start_added(self):
        while self._added:
            key, held, started = self._added.popleft()
            if held is None:
                self._stop(key)
            else:
                self._watch.start(key, held)
                started.set()
        self._forget_dropped()

    def pause(self, seconds):
        """Sleep for `seconds`; True, and at once, when the watch is closed."""
        return self._closing.wait(seconds)

    def restart(self):
        """Watch the same folders with a new native watch, for use after a failed
        `wait`. A folder that is gone is dropped. The next `wait` answers
        `(None, None)`: any folder may have changed."""
        with self._turn:
            old = self._replace_watch()
            if old is not None:
                with contextlib.suppress(Exception):
                    old.release()

    def _replace_watch(self):
        """Put a new native watch of the same folders in place and return the
        former one, or None when closed; the thread that holds `_turn` calls
        this."""
        with self._lock:
            if self.closed:
                return None
            while self._added:
                key, held, started = self._added.popleft()
                if held is None:
                    self._refused.stop(key)
                    continue
                with contextlib.suppress(Exception):
                    self._watch.start(key, held)  # so `release` gives its handle back
                started.set()
            native = [(key, key in self._trees) for key in self._keys]
            listed = list(self._refused.folders)
            old, fresh = self._watch, _open_watch()
            self._watch, self._refused = fresh, _ListingWatch()
            self._keys, self._trees = set(), set()
            for key, tree in native:
                if not os.path.isdir(key):
                    continue
                tree = tree and fresh.trees
                try:
                    held = fresh.open(key, tree)
                    if held is not None:
                        fresh.start(key, held)
                except Exception:  # noqa: BLE001
                    held = None
                if key in fresh.dropped:
                    fresh.dropped.remove(key)
                    held = None
                if held is None:
                    listed.append(key)
                    continue
                self._keys.add(key)
                if tree:
                    self._trees.add(key)
            for key in listed:
                held = self._refused.open(key)
                if held is not None:
                    self._refused.start(key, held)
            self._restarted = True
            return old

    def interrupt(self):
        """End the wait in progress, or the next one."""
        with self._lock:
            if not self.closed:
                self._watch.post()

    def close(self):
        """End the wait in progress and give the handles back."""
        with self._lock:
            if self.closed:
                return
            self.closed = True
            self._closing.set()
            self._watch.post()
        with self._turn:
            self._start_added()
            self._watch.release()


def keep_watching(watch, step, log):
    """Call `step`, which waits on `watch` and hands on what it hears, until the
    watch is closed. When a step or a restart raises, `log` gets one line and the
    watch is restarted after a pause."""
    pause, resumed, failed = RESTART_SECONDS, time.monotonic(), False
    while not watch.closed:
        try:
            if failed:
                watch.restart()
                failed, resumed = False, time.monotonic()
            step()
        except Exception as error:  # noqa: BLE001
            if watch.closed:
                return
            if time.monotonic() - resumed >= RESTART_LIMIT_SECONDS:
                pause = RESTART_SECONDS
            detail = " ".join(f"{type(error).__name__}: {error}".split())
            log(f"the folder watch failed and restarts in {pause:g} s ({detail})")
            if watch.pause(pause):
                return
            pause, resumed, failed = min(pause * 2, RESTART_LIMIT_SECONDS), time.monotonic(), True
