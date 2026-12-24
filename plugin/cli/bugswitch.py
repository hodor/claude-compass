"""The developer switch, and the question only a person at a terminal answers.

The switch is `meta/developer.json` in the Compass home (`COMPASS_HOME`, else
`~/.compass`) and holds `{"vault": "<absolute path of a .compass folder>"}`,
the vault of the project where Compass is developed. For `developer_vault` a
file that is missing, unreadable or of another form, and a vault that is no
folder, mean off. For `asks_before_post` only a file that is known to be
missing means off, so a switch that cannot be used or reached never lets a
public post through unasked.
"""

import json
import os
import sys
from pathlib import Path


def switch_path():
    home = os.environ.get("COMPASS_HOME", "").strip() or Path.home() / ".compass"
    return Path(home) / "meta" / "developer.json"


def _read_field(path, field):
    """The text `field` of the JSON object in the file `path`, else None."""
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    value = body.get(field) if isinstance(body, dict) else None
    return value if isinstance(value, str) else None


def developer_vault():
    """The vault the switch names, or None when the switch is off."""
    vault = _read_field(switch_path(), "vault")
    if vault is None or not os.path.isabs(vault) or not os.path.isdir(vault):
        return None
    return Path(vault)


def asks_before_post():
    """Whether a public post needs a person's yes: something is in the place of
    the switch file, or nobody can tell. The file is known to be missing when
    the nearest folder above it that exists can be read. A drive or a share
    that does not answer has no such folder, and a link that leads to one is
    no folder that can be read."""
    path = Path(os.path.abspath(switch_path()))
    for place in (path, *path.parents):
        try:
            os.lstat(place)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return True
        if place == path:
            return True
        try:
            os.scandir(place).close()
        except OSError:
            return True
        return False
    return True


def holds_source(vault):
    """Whether the project of `vault` holds the source of the Compass plugin."""
    manifest = Path(vault).parent / "plugin" / ".claude-plugin" / "plugin.json"
    return _read_field(manifest, "name") == "compass"


def turn_on(vault):
    path = switch_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"vault": str(vault)}) + "\n", encoding="utf-8", newline="\n")


def turn_off():
    switch_path().unlink(missing_ok=True)


def has_terminal():
    """Whether standard input is a terminal."""
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _drop_typed_input():
    """Empty the terminal's input, so that an answer is typed after the
    question. Whether that was possible; a standard input with no file behind
    it holds nothing to empty."""
    try:
        handle = sys.stdin.fileno()
    except (OSError, ValueError):
        return True
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        try:
            console = os.open("CONIN$", os.O_RDWR)
        except OSError:
            return False
        try:
            return bool(ctypes.windll.kernel32.FlushConsoleInputBuffer(ctypes.c_void_p(msvcrt.get_osfhandle(console))))
        finally:
            os.close(console)
    import termios
    try:
        termios.tcflush(handle, termios.TCIFLUSH)
    except termios.error:
        return False
    return True


def ask(question):
    """Print `question` and read one line typed after it. True when the line is
    `yes`, False for any other line, None when no person can answer: standard
    input is no terminal, its waiting input cannot be emptied, or it ends at
    the question, as the null device of Windows does while it reports a
    terminal."""
    if not has_terminal():
        return None
    sys.stdout.write(question)
    sys.stdout.flush()
    line = sys.stdin.readline() if _drop_typed_input() else ""
    if not line:
        sys.stdout.write("\n")
        return None
    return line.rstrip("\r\n") == "yes"
