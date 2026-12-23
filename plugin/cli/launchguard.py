"""One gate in front of every window Compass opens.

When the environment variable `COMPASS_NO_LAUNCH` names a file, or the process
holds one through `hold_launches`, nothing is opened: no browser, no Obsidian,
no editor and no system handler. Each launch that would have happened is
appended to that file as one line instead. The test suite does both: the
variable reaches every process it starts, and the hold covers its own process
while another thread has the environment emptied, as `mock.patch.dict` does
when it restores it.
"""

import os
import tempfile
from pathlib import Path


_held_record = None


def hold_launches(record):
    """Turn launches off for the rest of this process, whatever its environment
    holds, recording each in the file `record`. Raises ValueError when `record`
    names no file."""
    global _held_record
    if not record:
        raise ValueError("hold_launches needs the file that records refused launches")
    _held_record = str(record)


def find_launch_record():
    """The file that records refused launches: the one `COMPASS_NO_LAUNCH`
    names, else the one the process holds; None when launches are on."""
    return os.environ.get("COMPASS_NO_LAUNCH") or _held_record


def _test_stand_in(program):
    """True when `program` sits in the temporary folder, where a test keeps
    the stand-in editor it launches; such a program opens no window."""
    try:
        return Path(str(program)).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    except (OSError, ValueError):
        return False


def blocked_program(argv, what):
    """`blocked(what)` for a launch that runs the argument list `argv` (or one
    program); a test's stand-in in the temporary folder, or a Python script
    there run by this interpreter, is never blocked."""
    argv = [argv] if isinstance(argv, (str, os.PathLike)) else list(argv)
    if find_launch_record() and argv:
        if _test_stand_in(argv[0]):
            return False
        if len(argv) > 1 and Path(str(argv[0])).name.lower().startswith("python") and _test_stand_in(argv[1]):
            return False
    return blocked(what)


def blocked_browser(url):
    """`blocked(url)` for a page handed to `webbrowser.open`; when a test has
    put its own stand-in in place of `webbrowser.open`, the stand-in decides,
    so nothing is blocked here."""
    import webbrowser

    opener = webbrowser.open
    if getattr(opener, "__module__", None) != "webbrowser" or getattr(opener, "__qualname__", None) != "open":
        return False
    return blocked(url)


def blocked(what):
    """True when launches are turned off; the launch `what` is then recorded
    in the file `find_launch_record` names."""
    record = find_launch_record()
    if not record:
        return False
    try:
        with open(record, "a", encoding="utf-8") as handle:
            handle.write(str(what).replace("\n", " ") + "\n")
    except OSError:
        pass
    return True
