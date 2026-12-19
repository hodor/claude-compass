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
- `sheet` writes one self-contained page showing every icon beside its word
  at the sizes the places draw, in a light and a dark half with the contrast
  of icon against background under each, and opens it in the browser.
  `--guess` hides the words, shuffles the icons and offers an input per
  icon; `--sizes` replaces the sizes, each at 1x and 2x. Without `--out` the
  page lands in the project's `.compass/tmp/` folder.
- `probe` prints every candidate terminal character between two bars, one
  line each, so a host can be checked by eye.
- `guesses <file>` reads the answers file a guess page downloads, checks
  every answer against the icon list and stores it as one new file under the
  project's `.compass/meta/icon-guesses/`. A damaged file exits 1 and stores
  nothing.
"""

import json
import sys
import tempfile
import webbrowser
from pathlib import Path

import iconlib
import launchguard
import vaultlib

GUESSES_FOLDER = ("meta", "icon-guesses")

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
  sheet [--guess] [--sizes 10,12] [--out FILE] [--no-open]
      Write one page with every icon beside its word, light and dark, and
      open it in the browser. --guess hides the words, shuffles the icons
      and offers an input for each. --sizes replaces the sizes (whole
      numbers), each shown at 1x and 2x. --out names the page. --no-open
      leaves the browser alone. Without --out the page is written under
      .compass/tmp/ of the project.
  probe
      Print every candidate terminal character between two bars, one line
      each, to see how this terminal draws them.
  guesses <file>
      Store the answers file a guess page downloaded (icon-guesses-*.json)
      under .compass/meta/icon-guesses/, one file per sitting, after
      checking every answer against the icon list. Exit 1 and store nothing
      when the file is damaged.
"""

SHEET_OPTIONS = {"--out", "--sizes"}
SHEET_SWITCHES = {"--guess", "--no-open"}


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


def _parse_sizes(text):
    sizes = []
    for part in text.split(","):
        part = part.strip()
        if not part.isascii() or not part.isdigit() or int(part) < 1:
            raise ValueError(
                f"sizes must be whole numbers of 1 or more, separated by "
                f"commas; got {text!r}")
        sizes.append(int(part))
    return sizes


def _scratch_folder():
    """The project's `.compass/tmp` folder, or the system temp folder when
    the working directory is in no project."""
    try:
        return vaultlib.find_vault_root() / "tmp"
    except FileNotFoundError:
        return Path(tempfile.gettempdir())


def _guesses(args):
    if len(args) != 1 or args[0].startswith("--"):
        sys.stderr.write(f"compass icons guesses: give the one answers file "
                         f"to store\n{USAGE}")
        return 1
    path = Path(args[0])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        sys.stderr.write(f"compass icons guesses: {path}: cannot be read as "
                         f"an answers file ({error})\n")
        return 1
    answers = data.get("answers") if isinstance(data, dict) else data
    try:
        vault = vaultlib.find_vault_root()
        stored = iconlib.save_guesses(vault.joinpath(*GUESSES_FOLDER),
                                      answers)
    except (FileNotFoundError, ValueError, TypeError, OSError,
            iconlib.IconListError, iconlib.IconBuildError) as error:
        sys.stderr.write(f"compass icons guesses: {path}: {error}\n")
        return 1
    sys.stdout.write(f"stored {len(answers)} answers in {stored}\n")
    return 0


def _sheet(args):
    options, switches = {}, set()
    position = 0
    while position < len(args):
        flag = args[position]
        if flag in SHEET_SWITCHES:
            switches.add(flag)
            position += 1
        elif flag in SHEET_OPTIONS:
            value = args[position + 1] if position + 1 < len(args) else None
            if value is None or value.startswith("--"):
                sys.stderr.write(f"compass icons sheet: {flag} needs a "
                                 f"value\n{USAGE}")
                return 1
            options[flag] = value
            position += 2
        else:
            sys.stderr.write(f"compass icons sheet: unknown option "
                             f"{flag}\n{USAGE}")
            return 1
    guess = "--guess" in switches
    try:
        sizes = (_parse_sizes(options["--sizes"])
                 if "--sizes" in options else None)
        page = iconlib.build_sheet(guess=guess, sizes=sizes)
    except (ValueError, iconlib.IconListError, iconlib.IconBuildError,
            OSError) as error:
        sys.stderr.write(f"compass icons sheet: {error}\n")
        return 1
    name = "compass-icon-guess.html" if guess else "compass-icon-sheet.html"
    target = Path(options.get("--out")
                  or _scratch_folder() / name).resolve()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(page.encode("utf-8"))
    except OSError as error:
        sys.stderr.write(f"compass icons sheet: {error}\n")
        return 1
    sys.stdout.write(f"wrote {target}\n")
    if "--no-open" not in switches and not launchguard.blocked_browser(target.as_uri()) \
            and not webbrowser.open(target.as_uri()):
        sys.stderr.write(f"compass icons sheet: no browser opened; open "
                         f"{target} yourself\n")
    return 0


def _probe():
    for line in iconlib.probe_lines():
        sys.stdout.write(line + "\n")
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
    if args[0] == "sheet":
        return _sheet(args[1:])
    if args[0] == "probe":
        return _probe()
    if args[0] == "guesses":
        return _guesses(args[1:])
    sys.stderr.write(f"compass icons: unknown subcommand {args[0]}\n{USAGE}")
    return 1
