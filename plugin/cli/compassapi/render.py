"""Build runner: run a build command with stdin closed and a time limit, and read a failure's last lines and known cause.

`run` starts a command with its standard input closed, so a prompt reads end
of file instead of waiting, and with a time limit; a run past the limit is
ended together with every process it started. A failure keeps the last lines
of its output (a carriage return ends a line, so progress bars do not hide the
lines before them), the cause and fix of each known failure the output shows
(`renderlib` reads them from `render_traps.json`), and the exit code to
return. `format` turns a `Result` into the text a person or an agent reads.

The defaults, 300 seconds and 30 lines, are changed per call or in
`meta/render.json` (`timeout_seconds`, `last_lines`) in the Compass system
folder, `COMPASS_HOME` or `~/.compass`; a call's own value wins.
"""

import os
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

import renderlib

Runner = Callable[[Sequence[str], int], renderlib.ProcessResult]


class Result(NamedTuple):
    """One finished run. `code` is the exit code a caller returns: 0 for a
    run that succeeded, the command's own exit code for a failure, and 1 for
    a timeout, an exit code of 2, a signal (a negative status) or a missing
    `out` file. `status` is the command's own exit status. `output` is the
    whole merged output and `tail` its last lines. `causes` holds one
    `(id, cause, fix)` for each known failure the output shows. `out` and
    `size` name the output file and its size in bytes when the run asked for
    one. `error` is a sentence for a run that exited 0 without its output
    file, else None."""

    code: int
    status: int
    output: str
    tail: List[str]
    causes: List[Tuple[str, str, str]]
    timed_out: bool
    timeout: int
    out: Optional[str] = None
    size: Optional[int] = None
    error: Optional[str] = None


def _whole_number(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a whole number of at least 1, not {value!r}")
    return value


def _map_exit_status(status: int) -> int:
    """The code to return for a command's exit status: 2 and a negative
    status (a signal) become 1, since no command exits 2."""
    return 1 if status == 2 or status < 0 else status


def run(command: Sequence[str], timeout: Optional[int] = None, lines: Optional[int] = None,
        out: Optional[str] = None, runner: Optional[Runner] = None) -> Result:
    """Run `command`, a list of program and arguments, with stdin closed.

    `timeout` is the seconds the run may take and `lines` how many last lines
    a failure keeps; each defaults to `meta/render.json` and then to 300 and
    30. `out` names the file a successful run must have written. `runner` is
    a stand-in for the process runner, `runner(argv, timeout)` returning a
    `renderlib.ProcessResult`. Raises ValueError for an empty or text
    command, or a number below 1.
    """
    if isinstance(command, (str, bytes)) or not command:
        raise ValueError("command must be a non-empty list of program and arguments")
    settings = renderlib.load_settings()
    timeout = settings["timeout_seconds"] if timeout is None else _whole_number("timeout", timeout)
    lines = settings["last_lines"] if lines is None else _whole_number("lines", lines)
    process = (runner or renderlib.run_process)(list(command), timeout)
    output = process.output
    failed = process.timed_out or process.returncode != 0
    tail = renderlib.take_last_lines(output, lines) if failed else []
    causes = renderlib.match_traps(output) if failed else []
    if failed:
        code = 1 if process.timed_out else _map_exit_status(process.returncode)
        return Result(code, process.returncode, output, tail, causes, process.timed_out, timeout)
    if out is None:
        return Result(0, 0, output, tail, causes, False, timeout)
    try:
        size = os.path.getsize(out)
    except OSError:
        return Result(1, 0, output, tail, causes, False, timeout, out, None,
                      f"the command exited 0 but {out} does not exist")
    if size == 0:
        return Result(1, 0, output, tail, causes, False, timeout, out, 0,
                      f"the command exited 0 but {out} is empty")
    return Result(0, 0, output, tail, causes, False, timeout, out, size)


def format(result: Result) -> str:
    """The text for a result. A failure prints its last lines, a `cause:` and
    `fix:` line for each known failure, then `timed out after S seconds` or
    `exit code: N`. A success prints `ok`, or the output file and its size."""
    if result.error:
        return result.error + "\n"
    if result.code == 0:
        if result.out is None:
            return "ok\n"
        return f"{result.out} ({result.size} bytes)\n"
    parts = [line + "\n" for line in result.tail]
    for _, cause, fix in result.causes:
        parts.append(f"cause: {cause}\n")
        parts.append(f"fix: {fix}\n")
    if result.timed_out:
        parts.append(f"timed out after {result.timeout} seconds; the command and everything it started were ended\n")
    else:
        parts.append(f"exit code: {result.status}\n")
    return "".join(parts)
