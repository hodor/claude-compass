"""`compass render` - tools for building a presentation's pictures and motion.

`render run [--timeout S] [--lines N] [--out FILE] -- <command...>` runs a
build command with its standard input closed and a time limit, and reports
the result in a form an agent can act on. See `renderlib` for the run itself,
the settings file and the known failures.
"""

import os
import sys

import renderlib

HELP = """\
usage: compass render <subcommand>

  render run [--timeout S] [--lines N] [--out FILE] -- <command...>
      Run the command with standard input closed and a time limit
      (default 300 seconds; meta/render.json "timeout_seconds" in the Compass
      system folder changes it). Exit 0 prints the --out file and its size.
      Any other exit prints the last lines of output (default 30;
      "last_lines" changes it), the cause and fix of each known failure the
      output shows, and the command's exit code, and returns that code; a
      code of 2 or below 0 returns 1. A run past the time limit is ended
      with every process it started.
"""

RUN_FLAGS = ("--timeout", "--lines", "--out")


def _fail(message):
    sys.stderr.write(f"compass render run: {message}\n")
    return 1


def _parse_run(args):
    """Split `args` at `--` into flags and the command. Returns
    `(flags, command)` where `flags` maps a flag name to its text; raises
    ValueError naming the problem."""
    if "--" not in args:
        raise ValueError("give the command after --")
    cut = args.index("--")
    options, command = args[:cut], args[cut + 1:]
    if not command:
        raise ValueError("give the command after --")
    flags = {}
    index = 0
    while index < len(options):
        item = options[index]
        name, equals, value = item.partition("=")
        if name not in RUN_FLAGS:
            raise ValueError(f"unknown option {item}")
        if not equals:
            index += 1
            if index >= len(options):
                raise ValueError(f"{name} needs a value")
            value = options[index]
        flags[name] = value
        index += 1
    return flags, command


def _parse_whole_number(name, text):
    try:
        number = int(text)
    except ValueError:
        raise ValueError(f"{name} takes a whole number, not {text!r}") from None
    if number < 1:
        raise ValueError(f"{name} must be at least 1")
    return number


def _map_exit_status(status):
    """The code `render run` returns for a command's exit status: 2 and a
    negative status (a signal) become 1, since no command exits 2."""
    return 1 if status == 2 or status < 0 else status


def _report_failure(result, lines, timeout):
    out = sys.stdout
    for line in renderlib.take_last_lines(result.output, lines):
        out.write(line + "\n")
    for _, cause, fix in renderlib.match_traps(result.output):
        out.write(f"cause: {cause}\n")
        out.write(f"fix: {fix}\n")
    if result.timed_out:
        out.write(f"timed out after {timeout} seconds; the command and everything it started were ended\n")
        return 1
    out.write(f"exit code: {result.returncode}\n")
    return _map_exit_status(result.returncode)


def _report_success(out_file):
    if out_file is None:
        sys.stdout.write("ok\n")
        return 0
    try:
        size = os.path.getsize(out_file)
    except OSError:
        return _fail(f"the command exited 0 but {out_file} does not exist")
    if size == 0:
        return _fail(f"the command exited 0 but {out_file} is empty")
    sys.stdout.write(f"{out_file} ({size} bytes)\n")
    return 0


def _run_run(args, runner):
    try:
        flags, command = _parse_run(args)
        settings = renderlib.load_settings()
        timeout = settings["timeout_seconds"]
        lines = settings["last_lines"]
        if "--timeout" in flags:
            timeout = _parse_whole_number("--timeout", flags["--timeout"])
        if "--lines" in flags:
            lines = _parse_whole_number("--lines", flags["--lines"])
    except ValueError as exc:
        return _fail(str(exc))
    result = (runner or renderlib.run_process)(command, timeout)
    if result.timed_out or result.returncode != 0:
        return _report_failure(result, lines, timeout)
    return _report_success(flags.get("--out"))


def run(args, runner=None):
    """Entry point. `runner(argv, timeout)` returns a `renderlib.ProcessResult`
    and defaults to `renderlib.run_process`. The command a `--` introduces is
    never read as help."""
    before_command = args[:args.index("--")] if "--" in args else args
    if any(arg in ("-h", "--help") for arg in before_command):
        sys.stdout.write(HELP)
        return 0
    if args and args[0] == "run":
        return _run_run(args[1:], runner)
    sys.stderr.write(HELP)
    return 1
