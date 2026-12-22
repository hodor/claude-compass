"""Render tools: run a build command with stdin closed and a time limit, and install Manim and LaTeX under the Compass system folder.

`run` starts a command with its standard input closed, so a prompt reads end
of file instead of waiting, and with a time limit; a run past the limit is
ended together with every process it started. A failure keeps the last lines
of its output (a carriage return ends a line, so progress bars do not hide the
lines before them), the cause and fix of each known failure the output shows
(`renderlib` reads them from `render_traps.json`), and the exit code to
return. `format` turns a `Result` into the text a person or an agent reads.
With `tool="manim"` the command runs inside the Manim environment: the
program is looked up in the environment's folder first, TinyTeX's program
folder follows it on PATH when TinyTeX is installed, and `VIRTUAL_ENV` is set.

`setup_manim` makes the Python environment of the render tools and installs
the pinned Manim into it; `setup_latex` uses the `latex` and `dvisvgm` on PATH
or downloads TinyTeX, a LaTeX distribution that needs no admin rights, and
installs the packages Manim needs, plus any named in `add`. Both live in
`tools/` inside the Compass system folder (`find_tool_folder`), and both take `dry_run=True` to list
what they would download and run while changing nothing. `format_setup` turns
a `SetupResult` into text.

The defaults, 300 seconds and 30 lines, are changed per call or in
`meta/render.json` (`timeout_seconds`, `last_lines`) in the Compass system
folder, `COMPASS_HOME` or `~/.compass`; a call's own value wins.
"""

import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

import renderlib

Runner = Callable[..., renderlib.ProcessResult]


class SetupError(RuntimeError):
    """A setup that cannot proceed or whose install command failed; the
    message says why and, for a failed command, holds its last lines and
    known cause."""


class SetupResult(NamedTuple):
    """What a setup did or would do. `lines` is one text line per folder,
    download and command, or the note that nothing was needed. `changed` is
    True when the setup ran an install, False for a dry run and for a tool
    that was already in place."""

    lines: List[str]
    changed: bool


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


def _get_current_system() -> str:
    """The platform name, `platform.system()`."""
    return platform.system()


def _resolve_tool_command(argv: List[str], tool: str) -> Tuple[List[str], dict]:
    """The command with its program looked up in the tool environment's
    folder first, and the environment to run it in."""
    built = renderlib.build_tool_environment(tool, _get_current_system())
    if built is None:
        raise SetupError(
            f"the {tool} environment is not installed; run "
            "compass code -c \"from compassapi import render; print(render.format_setup(render.setup_manim()))\"")
    env = built
    path_key = next(key for key in env if key.upper() == "PATH")
    found = shutil.which(argv[0], path=env[path_key])
    return ([found, *argv[1:]] if found else argv), env


def _whole_number(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a whole number of at least 1, not {value!r}")
    return value


def _map_exit_status(status: int) -> int:
    """The code to return for a command's exit status: 2 and a negative
    status (a signal) become 1, since no command exits 2."""
    return 1 if status == 2 or status < 0 else status


def run(command: Sequence[str], timeout: Optional[int] = None, lines: Optional[int] = None,
        out: Optional[str] = None, runner: Optional[Runner] = None,
        tool: Optional[str] = None) -> Result:
    """Run `command`, a list of program and arguments, with stdin closed.

    `timeout` is the seconds the run may take and `lines` how many last lines
    a failure keeps; each defaults to `meta/render.json` and then to 300 and
    30. `out` names the file a successful run must have written. `runner` is
    a stand-in for the process runner, `runner(argv, timeout)` returning a
    `renderlib.ProcessResult`; a run with a `tool` also passes `env=`, the
    process environment. `tool` is "manim" to run the command inside the Manim
    environment of the tool folder. Raises ValueError for an empty or text
    command, a number below 1 or an unknown tool, and SetupError when the
    tool's environment is not installed.
    """
    if isinstance(command, (str, bytes)) or not command:
        raise ValueError("command must be a non-empty list of program and arguments")
    settings = renderlib.load_settings()
    timeout = settings["timeout_seconds"] if timeout is None else _whole_number("timeout", timeout)
    lines = settings["last_lines"] if lines is None else _whole_number("lines", lines)
    argv = list(command)
    env = None
    if tool is not None:
        argv, env = _resolve_tool_command(argv, tool)
    process = _call_runner(runner or renderlib.run_process, env)(argv, timeout)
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


def find_tool_folder() -> Path:
    """`tools/` inside the Compass system folder: `COMPASS_HOME` when set,
    else `~/.compass`. Nothing is created."""
    return renderlib.find_tool_folder()


def format_setup(result: SetupResult) -> str:
    """The text of a setup result, one line each."""
    return "".join(line + "\n" for line in result.lines)


def _show(argv: Sequence[str]) -> str:
    """A command as one line, quoting an argument a shell would misread."""
    return " ".join(f'"{a}"' if not a or any(c in a for c in " \t\"'<>|&;()") else a for a in argv)


def _call_runner(runner: Optional[Runner], env: Optional[dict]) -> Optional[Runner]:
    """`runner` taking only `(argv, timeout)`, with `env` passed on to it."""
    if env is None:
        return runner
    run_command = runner or renderlib.run_process
    return lambda argv, timeout: run_command(argv, timeout, env=env)


def _run_install(argv: Sequence[str], runner: Optional[Runner], env: Optional[dict] = None) -> Result:
    """Run one install command with the install time limit and return its
    result; a failure raises SetupError holding the command's last lines and
    known cause."""
    result = run(argv, timeout=renderlib.INSTALL_TIMEOUT_SECONDS, runner=_call_runner(runner, env))
    if result.code != 0:
        raise SetupError(f"{_show(argv)} failed\n{format(result)}".rstrip())
    return result


def _verify_installed(tlmgr: str, packages: Sequence[str], install: Result,
                      runner: Optional[Runner], env: Optional[dict]) -> None:
    """Ask `tlmgr info` whether each of `packages` is installed. tlmgr exits 0
    after an install it refused, so its exit code proves nothing; a package it
    reports as not installed raises SetupError with the known cause found in
    the install output."""
    asked = run([tlmgr, "info", *packages], timeout=renderlib.INSTALL_TIMEOUT_SECONDS,
                runner=_call_runner(runner, env))
    installed, name = set(), None
    for line in asked.output.splitlines():
        found = re.match(r"package:\s+(\S+)", line)
        if found:
            name = found.group(1)
        found = re.match(r"installed:\s+Yes\b", line)
        if found and name:
            installed.add(name)
    missing = [package for package in packages if package not in installed]
    if missing:
        detail = "".join(f"\ncause: {cause}\nfix: {fix}" for _, cause, fix in install.causes)
        raise SetupError(f"tlmgr exited 0 but did not install {', '.join(missing)}{detail}")


def _probe(argv: Sequence[str], runner: Optional[Runner]) -> Optional[str]:
    """The last non-blank output line of a read-only command that exited 0,
    else None."""
    result = run(argv, timeout=60, runner=runner)
    lines = [line.strip() for line in result.output.splitlines() if line.strip()]
    return lines[-1] if result.code == 0 and lines else None


def _list_default_pythons() -> List[str]:
    """The interpreters tried, in order, to make an environment without uv."""
    return [sys.executable, "python3.13", "python3.12", "python3.11", "python3", "python"]


def _find_python(candidates: Sequence[str], runner: Optional[Runner]) -> str:
    """The first of `candidates` that is Python 3.11 or newer."""
    minimum = ".".join(str(part) for part in renderlib.MIN_PYTHON)
    too_old = []
    for candidate in candidates:
        text = _probe([candidate, "-c", renderlib.PYTHON_VERSION_PROBE], runner) or ""
        parts = text.split(".")
        if len(parts) != 2 or not all(part.isdigit() for part in parts):
            continue
        if tuple(int(part) for part in parts) >= renderlib.MIN_PYTHON:
            return candidate
        too_old.append(f"{candidate} is {text}")
    found = "; found " + ", ".join(too_old) if too_old else "; found none"
    raise SetupError(f"Python {minimum} or newer is needed for Manim{found}")


def setup_manim(dry_run: bool = False, runner: Optional[Runner] = None,
                which: Optional[Callable[..., Optional[str]]] = None,
                pythons: Optional[Sequence[str]] = None) -> SetupResult:
    """Install the pinned Manim into the Python environment at
    `tools/venvs/render`.

    With `uv` on PATH the environment is made by `uv venv --python ">=3.11"`
    and filled by `uv pip install --python <interpreter>`. Without `uv` it is made by `-m venv` with the
    first of `pythons` that is 3.11 or newer (the running interpreter and the
    usual names by default) and filled by the environment's own pip. An
    environment whose Manim already has the pinned version is left alone.
    Raises SetupError when no Python is new enough or a command fails.
    """
    which = which or shutil.which
    system = _get_current_system()
    venv = renderlib.find_render_venv()
    interpreter = renderlib.find_venv_interpreter(venv, system)
    pin = f"manim=={renderlib.MANIM_VERSION}"
    if interpreter.exists():
        installed = _probe([str(interpreter), "-c", renderlib.MANIM_VERSION_PROBE], runner)
        if installed == renderlib.MANIM_VERSION:
            return SetupResult([f"manim {installed} is already installed in {venv}"], False)
    steps: List[List[str]] = []
    uv = which("uv")
    if uv:
        if not interpreter.exists():
            steps.append([uv, "venv", "--python", ">=3.11", str(venv)])
        steps.append([uv, "pip", "install", "--python", str(interpreter), pin])
    else:
        if not interpreter.exists():
            steps.append([_find_python(pythons or _list_default_pythons(), runner), "-m", "venv", str(venv)])
        steps.append([str(interpreter), "-m", "pip", "install", pin])
    lines = [f"folder: {venv.parent}"] + [f"run: {_show(step)}" for step in steps]
    if dry_run:
        return SetupResult(lines, False)
    for step in steps:
        _run_install(step, runner)
        if "venv" in step and not interpreter.exists():
            raise SetupError(f"{_show(step)} did not make {interpreter}")
    return SetupResult(lines + [f"manim {renderlib.MANIM_VERSION} is installed in {venv}"], True)


def _merge_extra_packages(extra: Sequence[str]) -> List[str]:
    """Manim's packages followed by the `extra` ones not already among them."""
    return [*renderlib.LATEX_PACKAGES, *(name for name in extra if name not in renderlib.LATEX_PACKAGES)]


def setup_latex(add: Optional[Sequence[str]] = None, dry_run: bool = False,
                runner: Optional[Runner] = None,
                which: Optional[Callable[..., Optional[str]]] = None,
                download: Optional[Callable[[str, Path], None]] = None,
                system: Optional[str] = None, machine: Optional[str] = None) -> SetupResult:
    """Make LaTeX available for Manim, and install the packages named in `add`.

    `latex` and `dvisvgm` already on PATH are used and nothing installs. Else
    the platform's TinyTeX release archive is downloaded into
    `tools/downloads/`, unpacked into `tools/tinytex/` by this function, and TinyTeX's own `tlmgr` adds
    dvisvgm and the packages Manim's documentation lists, then each package of
    `add`, after `tlmgr update --self`; each package is then checked with `tlmgr info`. A TinyTeX with its packages in place is left alone, and `add` then
    installs only the packages it names. A Compass system folder whose path
    holds a space is refused, since TinyTeX does not support such a path.
    `download(url, dest)` and `system`, `machine` (`platform.system()` and
    `platform.machine()`) are stand-ins for tests.
    """
    which = which or shutil.which
    download = download or renderlib.fetch_file
    system = system or _get_current_system()
    machine = machine or platform.machine()
    extra = list(add or [])
    tex_dir = renderlib.find_tinytex_dir()
    marker = tex_dir / renderlib.TINYTEX_MARKER
    tex_bin = renderlib.find_tinytex_bin(tex_dir)
    lines: List[str] = []
    changed = False
    if tex_bin is None:
        latex, dvisvgm = which("latex"), which("dvisvgm")
        if latex and dvisvgm:
            if not extra:
                return SetupResult([f"latex ({latex}) and dvisvgm ({dvisvgm}) are on PATH; nothing installed"], False)
            tlmgr = which("tlmgr")
            if not tlmgr:
                raise SetupError("the LaTeX on PATH has no tlmgr, so Compass cannot add "
                                 f"{', '.join(extra)}; add it with that LaTeX's own package manager")
            command = [tlmgr, "install", *extra]
            lines.append(f"run: {_show(command)}")
            if not dry_run:
                _run_install(command, runner)
            return SetupResult(lines, not dry_run)
        if " " in str(tex_dir):
            raise SetupError(f"TinyTeX does not support a folder path with a space: {tex_dir}; "
                             "set COMPASS_HOME to a folder whose path has none")
        asset = renderlib.find_tinytex_asset(system, machine)
        if asset is None:
            raise SetupError(f"TinyTeX has no release for {system} {machine}; install LaTeX and dvisvgm and put them on PATH")
        name, url = asset
        archive = renderlib.find_tool_folder() / "downloads" / name
        lines += [f"folder: {archive.parent}", f"download: {url} -> {archive}", f"folder: {tex_dir}"]
        if name.endswith(".exe"):
            extraction = [str(archive), "-y", f"-o{tex_dir}"]
            lines.append(f"run: {_show(extraction)}")
        else:
            lines.append(f"unpack: {archive} -> {tex_dir}")
        root, bindir, tlmgr_name = renderlib.TINYTEX_LAYOUT[system]
        tlmgr_path = tex_dir / root / bindir / tlmgr_name
        if not dry_run:
            archive.parent.mkdir(parents=True, exist_ok=True)
            download(url, archive)
            tex_dir.mkdir(parents=True, exist_ok=True)
            if name.endswith(".exe"):
                _run_install(extraction, runner)
            else:
                renderlib.unpack_tar(archive, tex_dir)
            archive.unlink()
            tex_bin = renderlib.find_tinytex_bin(tex_dir)
            if tex_bin is None:
                raise SetupError(f"TinyTeX was unpacked into {tex_dir} but no tlmgr was found in it")
            tlmgr_path = next(tex_bin.glob("tlmgr*"))
        packages = _merge_extra_packages(extra)
        changed = True
    else:
        tlmgr_path = next(tex_bin.glob("tlmgr*"))
        if marker.exists():
            packages = extra
        else:
            packages = _merge_extra_packages(extra)
        if not packages:
            return SetupResult([f"TinyTeX is already installed in {tex_dir}"], False)
    update = [str(tlmgr_path), "update", "--self"]
    command = [str(tlmgr_path), "install", *packages]
    lines += [f"run: {_show(update)}", f"run: {_show(command)}"]
    if dry_run:
        return SetupResult(lines, False)
    env = dict(os.environ)
    path_key = next((key for key in env if key.upper() == "PATH"), "PATH")
    env[path_key] = os.pathsep.join([str(tlmgr_path.parent), env.get(path_key, "")])
    _run_install(update, runner, env)
    installed = _run_install(command, runner, env)
    _verify_installed(str(tlmgr_path), packages, installed, runner, env)
    if not marker.exists():
        marker.write_text(json.dumps({"tinytex": renderlib.TINYTEX_VERSION,
                                      "packages": list(renderlib.LATEX_PACKAGES)}), encoding="utf-8")
    lines.append(f"TinyTeX is installed in {tex_dir}")
    return SetupResult(lines, True)
