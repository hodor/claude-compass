"""`compass shot` - a page screenshot from one shared headless browser.

`compass shot <url-or-file> <out.png> [--width W] [--height H]
[--wait-ms N] [--full-page]` opens the page in the one shared headless
Chrome or Edge and writes a PNG. The first call starts that browser with no
window; later calls attach to it, reuse its one tab and start nothing. The
browser's port, process id and profile are recorded in
`<COMPASS_HOME or ~/.compass>/shot.json`. A dead process or a silent port is
replaced on the next call, and two calls at once take turns.

`compass shot --stop` ends the shared browser.

With `COMPASS_NO_LAUNCH` set the browser is not started: the start is
recorded in the file that variable names and the command exits 1.
"""

import re
import sys
from pathlib import Path

import cdplib
import shotlib

USAGE = """\
usage: compass shot <url-or-file> <out.png> [--width W] [--height H]
                    [--wait-ms N] [--full-page]
       compass shot --stop

Take a screenshot with the one shared headless browser. The first call
starts it (no window); later calls reuse it. <url-or-file> is a URL or a
path to a file on disk.

  --width W      viewport width in pixels (default 1400)
  --height H     viewport height in pixels (default 900)
  --wait-ms N    pause after the page loads, in milliseconds (default 300)
  --full-page    capture the whole page height, up to 16384 pixels
  --stop         end the shared browser

Environment: COMPASS_HOME moves the state folder from ~/.compass;
COMPASS_SHOT_BROWSER names the Chrome or Edge executable to start.
"""

URL_START = re.compile(r"^(https?|file|data|about):", re.IGNORECASE)
NUMBER_OPTIONS = {"--width": "width", "--height": "height",
                  "--wait-ms": "wait_ms"}


def _fail(message, usage=False):
    sys.stderr.write(f"compass shot: {message}\n")
    if usage:
        sys.stderr.write(USAGE)
    return 1


class _UsageError(ValueError):
    """A call the command line cannot take; the message names the cause."""


def _parse(args):
    """`(options, positional)`; options holds only the flags given."""
    options = {}
    positional = []
    position = 0
    while position < len(args):
        arg = args[position]
        if arg in ("--full-page", "--stop"):
            options[arg[2:].replace("-", "_")] = True
            position += 1
        elif arg in NUMBER_OPTIONS:
            raw = args[position + 1] if position + 1 < len(args) else None
            if raw is None or not (raw.isascii() and raw.isdigit()):
                raise _UsageError(f"{arg} needs a whole number")
            number = int(raw)
            if number == 0 and arg != "--wait-ms":
                raise _UsageError(f"{arg} must be more than 0")
            options[NUMBER_OPTIONS[arg]] = number
            position += 2
        elif arg.startswith("--"):
            raise _UsageError(f"unknown option {arg}")
        else:
            positional.append(arg)
            position += 1
    return options, positional


def _resolve_url(target):
    """The URL for `target`: itself when it is a URL, else the file's
    `file://` address."""
    if URL_START.match(target):
        return target
    path = Path(target)
    if not path.is_file():
        raise shotlib.ShotError(f"no such file: {target}")
    return path.resolve().as_uri()


def run(args):
    try:
        options, positional = _parse(args)
    except _UsageError as error:
        return _fail(str(error), usage=True)
    try:
        if options.get("stop"):
            if positional or set(options) != {"stop"}:
                return _fail("--stop takes no other argument", usage=True)
            pid = shotlib.stop()
            sys.stdout.write(f"stopped browser pid {pid}\n" if pid
                             else "no shared browser running\n")
            return 0
        if len(positional) != 2:
            return _fail("give a url-or-file and an output png", usage=True)
        shot = shotlib.take_shot(
            _resolve_url(positional[0]), positional[1],
            width=options.get("width", shotlib.DEFAULT_WIDTH),
            height=options.get("height", shotlib.DEFAULT_HEIGHT),
            wait_ms=options.get("wait_ms", shotlib.DEFAULT_WAIT_MS),
            full_page=options.get("full_page", False))
    except (shotlib.ShotError, cdplib.CdpError, OSError) as error:
        return _fail(str(error))
    sys.stdout.write(
        f"wrote {Path(shot['out']).resolve()} ({shot['bytes']} bytes; "
        f"browser pid {shot['pid']} port {shot['port']} "
        f"{'started' if shot['started'] else 'reused'})\n")
    return 0
