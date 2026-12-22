"""Wait for the files of one folder to change while using no processor time.

`DirWatch` blocks on the operating system's own notification: a change
notification handle on Windows, inotify on Linux. Where neither is at hand it
compares the folder's listing every `FALLBACK_SECONDS`. A change made between
two calls of `wait` is kept and answers the next call.

`follow` shares one `DirWatch` among the threads of a process that wait on the
same folder: a `Feed` counts the changes, and each thread waits for the count to
pass the one it read before it looked at the files. The watch lasts while at
least one thread follows the folder.
"""

import contextlib
import ctypes
import ctypes.util
import os
import select
import sys
import threading
import time
from pathlib import Path

FALLBACK_SECONDS = 1.0


class _WindowsWatch:
    """A change notification handle beside an event that ends the wait."""

    _FLAGS = 0x001 | 0x002 | 0x008 | 0x010  # file name, folder name, size, last write
    _INVALID = ctypes.c_void_p(-1).value
    _TIMEOUT = 0x102
    _INFINITE = 0xFFFFFFFF

    def __init__(self, directory):
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.FindFirstChangeNotificationW.restype = wintypes.HANDLE
        kernel.FindFirstChangeNotificationW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD]
        kernel.FindNextChangeNotification.argtypes = [wintypes.HANDLE]
        kernel.FindCloseChangeNotification.argtypes = [wintypes.HANDLE]
        kernel.CreateEventW.restype = wintypes.HANDLE
        kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.SetEvent.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.WaitForMultipleObjects.restype = wintypes.DWORD
        kernel.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
                                                  wintypes.BOOL, wintypes.DWORD]
        self.kernel = kernel
        found = kernel.FindFirstChangeNotificationW(str(directory), False, self._FLAGS)
        if found is None or found == self._INVALID:
            raise OSError(ctypes.get_last_error(), "the folder cannot be watched")
        self.change = found
        self.stopper = kernel.CreateEventW(None, True, False, None)
        self.handles = (wintypes.HANDLE * 2)(self.change, self.stopper)

    def wait(self, timeout):
        millis = self._INFINITE if timeout is None else max(0, int(timeout * 1000))
        found = self.kernel.WaitForMultipleObjects(2, self.handles, False, millis)
        if found == 0:
            self.kernel.FindNextChangeNotification(self.change)
            return True
        if found not in (1, self._TIMEOUT):
            time.sleep(min(FALLBACK_SECONDS, FALLBACK_SECONDS if timeout is None else timeout))
        return False

    def interrupt(self):
        self.kernel.SetEvent(self.stopper)

    def release(self):
        self.kernel.FindCloseChangeNotification(self.change)
        self.kernel.CloseHandle(self.stopper)


class _InotifyWatch:
    """An inotify descriptor beside a pipe that ends the wait."""

    # modify, attribute, close after write, moved from, moved to, create, delete
    _FLAGS = 0x002 | 0x004 | 0x008 | 0x040 | 0x080 | 0x100 | 0x200

    def __init__(self, directory):
        libc = ctypes.CDLL(ctypes.util.find_library("c") or None, use_errno=True)
        self.queue = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.queue < 0:
            raise OSError(ctypes.get_errno(), "inotify is not available")
        if libc.inotify_add_watch(self.queue, os.fsencode(str(directory)), self._FLAGS) < 0:
            error = ctypes.get_errno()
            os.close(self.queue)
            raise OSError(error, "the folder cannot be watched")
        self.read_end, self.write_end = os.pipe()

    def wait(self, timeout):
        ready, _, _ = select.select([self.queue, self.read_end], [], [], timeout)
        if self.queue not in ready:
            return False
        with contextlib.suppress(BlockingIOError):
            while os.read(self.queue, 65536):
                pass
        return True

    def interrupt(self):
        os.write(self.write_end, b"x")

    def release(self):
        for descriptor in (self.queue, self.read_end, self.write_end):
            os.close(descriptor)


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


class _ListingWatch:
    """The folder's names, times and sizes, compared every `FALLBACK_SECONDS`."""

    def __init__(self, directory):
        self.directory = directory
        self.stopper = threading.Event()
        self.seen = read_listing(directory)

    def wait(self, timeout):
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.stopper.is_set():
            now = read_listing(self.directory)
            if now != self.seen:
                self.seen = now
                return True
            left = FALLBACK_SECONDS if deadline is None else min(FALLBACK_SECONDS, deadline - time.monotonic())
            if left <= 0:
                break
            self.stopper.wait(left)
        return False

    def interrupt(self):
        self.stopper.set()

    def release(self):
        pass


def _open_watch(directory):
    native = _WindowsWatch if sys.platform == "win32" else _InotifyWatch if sys.platform.startswith("linux") else None
    if native is not None:
        with contextlib.suppress(OSError, AttributeError):
            return native(directory)
    return _ListingWatch(directory)


class DirWatch:
    """The watch of one folder, waited on by one thread at a time."""

    def __init__(self, directory):
        self._watch = _open_watch(Path(directory))
        self._turn = threading.Lock()
        self._closed = False

    @property
    def is_native(self):
        """Whether the operating system reports the changes."""
        return not isinstance(self._watch, _ListingWatch)

    def wait(self, timeout=None):
        """True when the folder changed since the watch began or since the last
        call that answered True; False after `timeout` seconds without a change,
        or once the watch is closed."""
        with self._turn:
            if self._closed:
                return False
            return self._watch.wait(timeout)

    def close(self):
        """End a wait in progress and give the handles back."""
        if self._closed:
            return
        self._closed = True
        self._watch.interrupt()
        with self._turn:
            self._watch.release()


class Feed:
    """The count of changes of one folder, shared by the threads that follow it."""

    def __init__(self, directory):
        self.count = 0
        self.followers = 0
        self._news = threading.Condition()
        self._watch = DirWatch(directory)
        self._ended = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while not self._ended:
            if self._watch.wait(None):
                self.wake()

    def wake(self):
        """Count one change and release every waiting follower."""
        with self._news:
            self.count += 1
            self._news.notify_all()

    def wait(self, seen, timeout):
        """The count, once it differs from `seen` or `timeout` seconds passed."""
        with self._news:
            self._news.wait_for(lambda: self.count != seen, timeout)
            return self.count

    def end(self):
        self._ended = True
        self._watch.close()
        self.wake()


_feeds = {}
_feeds_lock = threading.Lock()


@contextlib.contextmanager
def follow(directory):
    """The `Feed` of `directory`, shared with every other follower of it."""
    key = os.path.normcase(os.path.abspath(directory))
    with _feeds_lock:
        feed = _feeds.get(key)
        if feed is None:
            feed = _feeds[key] = Feed(directory)
        feed.followers += 1
    try:
        yield feed
    finally:
        with _feeds_lock:
            feed.followers -= 1
            last = feed.followers == 0
            if last:
                del _feeds[key]
        if last:
            feed.end()


def wake(directory):
    """Release the followers of `directory` for news that no file holds."""
    with _feeds_lock:
        feed = _feeds.get(os.path.normcase(os.path.abspath(directory)))
    if feed is not None:
        feed.wake()
