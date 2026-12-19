"""`compass code` - run a short Python script against the Compass API.

`compass code -c "<python>"` runs the given text, `compass code <file.py>`
runs a file, and `compass code` with a script on standard input (or `-`)
runs that. The API is the package folder `compassapi/`, one module per
capability area; a script imports what it needs, for example
`from compassapi import shot`. `compass code --list` prints each module's
name and one-line summary, read from the module files, and `compass code
--where` prints the folder to read.

The script's own output passes through. A script that raises prints one line
on standard error and the command exits 1; `sys.exit(n)` exits with n.
"""

import ast
import sys
from pathlib import Path

import cdplib
import shotlib

API_DIR = Path(__file__).resolve().parent.parent / "compassapi"

USAGE = """\
usage: compass code -c "<python>"
       compass code <file.py>
       compass code < script.py
       compass code --list
       compass code --where

Run a Python script against the Compass API, a folder of modules. Import what
the script needs: `from compassapi import shot`.

  --list    print each API module's name and one-line summary
  --where   print the API folder; read a module's file to see its functions

A script's output passes through. An error prints one line on stderr and the
command exits 1.
"""

KNOWN_ERRORS = (shotlib.ShotError, cdplib.CdpError, FileNotFoundError)


def _fail(message, usage=False):
    sys.stderr.write(f"compass code: {message}\n")
    if usage:
        sys.stderr.write(USAGE)
    return 1


def _one_line(error):
    """The error as one line: its message alone for the failures the API
    reports in words, `Type: message` for any other exception."""
    text = " ".join(str(error).split()) or type(error).__name__
    if isinstance(error, KNOWN_ERRORS):
        return text
    return f"{type(error).__name__}: {text}"


def list_modules():
    """`[(name, summary)]` for each module file of the API folder, the
    summary being the first line of the module's docstring."""
    found = []
    for path in sorted(API_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        doc = ast.get_docstring(tree) or ""
        found.append((path.stem, doc.strip().splitlines()[0] if doc else ""))
    return found


def _print_list():
    modules = list_modules()
    width = max((len(name) for name, _ in modules), default=0)
    for name, summary in modules:
        sys.stdout.write(f"{name:<{width}}  {summary}\n")
    return 0


def _read_script(args):
    """`(source, filename)`, or a string naming the problem."""
    if not args:
        if sys.stdin.isatty():
            return "give -c \"<python>\", a file, or a script on stdin"
        return sys.stdin.read(), "<stdin>"
    if args[0] == "-c":
        if len(args) != 2:
            return "-c takes exactly one script"
        return args[1], "<string>"
    if len(args) != 1:
        return "give one script file"
    if args[0] == "-":
        return sys.stdin.read(), "<stdin>"
    path = Path(args[0])
    try:
        return path.read_text(encoding="utf-8"), str(path)
    except OSError as error:
        return f"cannot read {args[0]}: {error.strerror or error}"


def run(args):
    if args == ["--list"]:
        return _print_list()
    if args == ["--where"]:
        sys.stdout.write(f"{API_DIR}\n")
        return 0
    script = _read_script(args)
    if isinstance(script, str):
        return _fail(script, usage=True)
    source, filename = script
    try:
        tree = ast.parse(source, filename)
        exec(compile(tree, filename, "exec"), {"__name__": "__main__"})
    except SystemExit as stop:
        if stop.code is None or stop.code == 0:
            return 0
        if isinstance(stop.code, int):
            return 1  # exit 2 would block a vault write, so any failure is 1
        return _fail(str(stop.code))
    except SyntaxError as error:
        return _fail(f"SyntaxError: {error.msg} ({error.filename}, line "
                     f"{error.lineno})")
    except Exception as error:  # a script's failure is reported, not raised
        return _fail(_one_line(error))
    return 0
