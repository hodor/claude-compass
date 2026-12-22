"""Wait for files of one or more folders to change while using no processor time.

`FolderWatch` blocks on the operating system's own notification: overlapped
`ReadDirectoryChangesW` reads on one completion port on Windows, one inotify
descriptor on Linux. `wait` returns the `(folder, name)` of each file that
changed, `name` being None when the system dropped names and the whole folder
has to be read again. A change made between two calls of `wait` is kept and
answers the next call. On other systems the folders' listings are compared
every `FALLBACK_SECONDS`.

One thread calls `wait`; `add`, `interrupt` and `close` may be called from any
thread.
"""

import collections
import contextlib
import ctypes
import os
import select
import struct
import sys
import threading
import time

FALLBACK_SECONDS = 1.0
BUFFER_BYTES = 64 * 1024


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

    def open(self, directory):
        """A handle of `directory` for `start`, or None when it cannot be watched."""
        handle = self.kernel.CreateFileW(str(directory), 0x0001, 0x0007, None, 3, 0x02000000 | 0x40000000, None)
        return None if handle is None or handle == self.invalid else handle

    def start(self, key, handle):
        number = len(self.folders) + 1
        if not self.kernel.CreateIoCompletionPort(handle, self.port, number, 0):
            self.kernel.CloseHandle(handle)
            return
        folder = self.folders[number] = (key, handle, ctypes.create_string_buffer(BUFFER_BYTES), _Overlapped())
        self._read(folder)

    def _read(self, folder):
        _, handle, buffer, overlapped = folder
        ctypes.memset(ctypes.byref(overlapped), 0, ctypes.sizeof(overlapped))
        self.kernel.ReadDirectoryChangesW(handle, buffer, BUFFER_BYTES, False, self._FILTER, None,
                                          ctypes.byref(overlapped), None)

    def wait(self, timeout):
        """`[(folder key, name or None)]`, empty on a timeout or a posted wake-up."""
        size, key, overlapped = ctypes.c_uint32(), ctypes.c_size_t(), ctypes.c_void_p()
        millis = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000 + 0.999))
        done = self.kernel.GetQueuedCompletionStatus(self.port, ctypes.byref(size), ctypes.byref(key),
                                                     ctypes.byref(overlapped), millis)
        folder = self.folders.get(key.value)
        if folder is None or (not done and not overlapped.value):
            if not done and ctypes.get_last_error() != self._TIMEOUT:
                time.sleep(FALLBACK_SECONDS)
            return []
        if not done:
            del self.folders[key.value]
            self.kernel.CloseHandle(folder[1])
            return [(folder[0], None)]
        found = []
        raw = folder[2].raw[:size.value]
        offset = 0
        while offset + 12 <= len(raw):
            following, _, length = struct.unpack_from("<III", raw, offset)
            found.append((folder[0], raw[offset + 12:offset + 12 + length].decode("utf-16-le", errors="replace")))
            if not following:
                break
            offset += following
        self._read(folder)
        return found or [(folder[0], None)]

    def post(self):
        self.kernel.PostQueuedCompletionStatus(self.port, 0, self._WAKE, None)

    def release(self):
        for _, handle, _, _ in self.folders.values():
            self.kernel.CancelIoEx(handle, None)
            self.kernel.CloseHandle(handle)
        self.kernel.CloseHandle(self.port)


class _InotifyWatch:
    """One inotify descriptor beside a pipe that ends the wait."""

    # modify, close after write, moved from, moved to, create, delete
    _FLAGS = 0x002 | 0x008 | 0x040 | 0x080 | 0x100 | 0x200
    _OVERFLOW = 0x4000

    def __init__(self):
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.queue = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.queue < 0:
            raise OSError(ctypes.get_errno(), "inotify is not available")
        self.read_end, self.write_end = os.pipe()
        self.folders = {}

    def open(self, directory):
        number = self.libc.inotify_add_watch(self.queue, os.fsencode(str(directory)), self._FLAGS)
        return None if number < 0 else number

    def start(self, key, number):
        self.folders[number] = key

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
                            found += [(key, None) for key in self.folders.values()]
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

    def __init__(self):
        self.posted = threading.Event()
        self.folders = {}

    def open(self, directory):
        return (str(directory), read_listing(directory)) if os.path.isdir(directory) else None

    def start(self, key, held):
        self.folders[key] = list(held)

    def wait(self, timeout):
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            found = []
            for key, held in self.folders.items():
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
        self.closed = False

    def add(self, directory):
        """Watch `directory` too; True when it is watched. A change made after
        this returns is reported."""
        key = folder_key(directory)
        with self._lock:
            if self.closed:
                return False
            if key in self._keys:
                return True
            held = self._watch.open(directory)
            if held is None:
                return False
            self._keys.add(key)
            if self._turn.acquire(blocking=False):
                self._watch.start(key, held)
                self._turn.release()
                return True
            started = threading.Event()
            self._added.append((key, held, started))
            self._watch.post()
        started.wait(FALLBACK_SECONDS * 5)
        return True

    def wait(self, timeout=None):
        """The `(folder key, name or None)` of the changes, empty after
        `timeout` seconds without one, after an `interrupt` or once closed."""
        with self._turn:
            while not self.closed:
                self._start_added()
                found = self._watch.wait(timeout)
                if found or not self._added:
                    self._start_added()
                    return found
            return []

    def _start_added(self):
        while self._added:
            key, held, started = self._added.popleft()
            self._watch.start(key, held)
            started.set()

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
            self._watch.post()
        with self._turn:
            self._start_added()
            self._watch.release()
