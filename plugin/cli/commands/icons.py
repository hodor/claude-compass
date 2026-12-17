"""`compass icons` - the meaning list, the icon file check and the build.

Subcommands:

- `list` prints every meaning of the shipped list with its word, icon file
  and terminal character.
- `check [file...]` holds each SVG to the exact template and names every
  failing file; with no file it checks every SVG in the shipped icon folder.
  Exit 1 when any file fails.
- `build` turns the icon folder into every place's format: the web sprite
  and json, the Obsidian add-on's icon region, the VS Code side bar icon and
  card icons. The file check runs first and nothing is written when a file
  fails. `build --check` writes nothing; it names each output that differs
  from the folder and exits 1 when any does.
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
  build [--check]
      Write the sprite, the json, the Obsidian icon region and the VS Code
      icons from the icon folder. With --check, write nothing and exit 1
      when an output no longer matches the folder.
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
        paths = [str(p) for p in iconlib.svg_files(folder)]
        names = {path: f"{iconlib.SVG_FOLDER}/"
                       f"{Path(path).relative_to(folder).as_posix()}"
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


def _build(flags):
    if flags not in ([], ["--check"]):
        sys.stderr.write(f"compass icons build: unknown option "
                         f"{' '.join(flags)}\n{USAGE}")
        return 1
    failures = iconlib.check_folder()
    if failures:
        sys.stdout.write("\n".join(failures) + "\n")
        return 1
    try:
        outputs = iconlib.build_outputs()
    except (iconlib.IconListError, iconlib.IconBuildError) as error:
        sys.stderr.write(f"compass icons build: {error}\n")
        return 1
    if flags:
        stale = iconlib.stale_outputs(outputs)
        for path in stale:
            sys.stdout.write(f"STALE {iconlib.output_name(path)}\n")
        if stale:
            sys.stdout.write(
                f"{len(stale)} of {len(outputs)} outputs differ from the "
                "icon folder; run `compass icons build`\n")
            return 1
        sys.stdout.write(f"{len(outputs)} outputs match the icon folder\n")
        return 0
    try:
        written = iconlib.write_outputs(outputs)
    except iconlib.IconBuildError as error:
        sys.stderr.write(f"compass icons build: {error}\n")
        return 1
    for path in written:
        sys.stdout.write(f"wrote {iconlib.output_name(path)}\n")
    sys.stdout.write(
        f"{len(written)} of {len(outputs)} outputs written\n")
    return 0


def run(args):
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(USAGE)
        return 0 if args else 1
    if args[0] == "list":
        return _list()
    if args[0] == "check":
        return _check(args[1:])
    if args[0] == "build":
        return _build(args[1:])
    sys.stderr.write(f"compass icons: unknown subcommand {args[0]}\n{USAGE}")
    return 1
