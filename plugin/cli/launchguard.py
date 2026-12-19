"""One gate in front of every window Compass opens.

When the environment variable `COMPASS_NO_LAUNCH` names a file, nothing is
opened: no browser, no Obsidian, no editor and no system handler. Each launch
that would have happened is appended to that file as one line instead. The
test suite sets the variable for itself and for every process it starts.
"""

import os
import tempfile
from pathlib import Path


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
    if os.environ.get("COMPASS_NO_LAUNCH") and argv:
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
    in the file `COMPASS_NO_LAUNCH` names."""
    record = os.environ.get("COMPASS_NO_LAUNCH")
    if not record:
        return False
    try:
        with open(record, "a", encoding="utf-8") as handle:
            handle.write(str(what).replace("\n", " ") + "\n")
    except OSError:
        pass
    return True
