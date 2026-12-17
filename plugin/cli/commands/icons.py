"""`compass icons` - the meaning list and the icon file check.

Subcommands:

- `list` prints every meaning of the shipped list with its word, icon file
  and terminal character.
- `check [file...]` holds each SVG to the exact template and names every
  failing file; with no file it checks every SVG in the shipped icon folder.
  Exit 1 when any file fails.
"""

import sys
from pathlib import Path

import iconlib

USAGE = """\
usage: compass icons <subcommand> [file ...]

  list
      Print every meaning with its word, icon file and terminal character.
  check [file ...]
      Hold each SVG to the 24 px template (root attributes, allowed shapes,
      no style, no transform, no colour but currentColor). With no file,
      checks every SVG in the shipped icon folder. Exit 1 on any failure.
"""


def _terminal_text(terminal):
    if not terminal:
        return "-"
    return f"{terminal.get('char', '')} (plain: {terminal.get('fallback', '')})"


def _list():
    try:
        entries = iconlib.load(check_files=False)
    except iconlib.IconListError as error:
        sys.stderr.write(f"compass icons list: {error}\n")
        return 1
    for entry in entries:
        sys.stdout.write(
            f"{entry['id']}: {entry['word']} | icon {entry.get('icon') or '-'}"
            f" | terminal {_terminal_text(entry.get('terminal'))}\n")
    return 0


def _check(paths):
    if not paths:
        folder = iconlib.ICONS_DIR / iconlib.SVG_FOLDER
        paths = sorted(str(p) for p in folder.glob("*.svg"))
        names = {path: f"{iconlib.SVG_FOLDER}/{Path(path).name}"
                 for path in paths}
    else:
        names = {path: path for path in paths}
    failed = 0
    for path in paths:
        problems = iconlib.check_svg(Path(path))
        for problem in problems:
            sys.stdout.write(f"FAIL {names[path]}: {problem}\n")
        failed += bool(problems)
    if failed:
        sys.stdout.write(f"{failed} of {len(paths)} icon files failed\n")
        return 1
    sys.stdout.write(f"{len(paths)} icon files passed\n")
    return 0


def run(args):
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(USAGE)
        return 0 if args else 1
    if args[0] == "list":
        return _list()
    if args[0] == "check":
        return _check(args[1:])
    sys.stderr.write(f"compass icons: unknown subcommand {args[0]}\n{USAGE}")
    return 1
