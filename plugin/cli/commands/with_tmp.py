"""`compass with-tmp -- <command>` - run a command with a temp folder of the project.

The command runs with `TEMP`, `TMP` and `TMPDIR` set to a new run folder in the
project temp folder, `.compass-test-runs/<name>/` beside the project, and the
run folder is removed when the command ends. The project root is the nearest
folder holding `.git`, else the folder of the vault, else the current folder.
The exit code is the command's. `compass with-tmp --folder` prints the project
temp folder, for a file that has to outlast one command.

Every argument after the command name reaches the command unchanged. A batch
file, which npm and npx are on Windows, runs through `cmd.exe` with each
argument quoted; an argument holding a double quote cannot be passed to one.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import runtmp
import tmplib
import vaultlib

SYNOPSIS = "usage: compass with-tmp -- <command> [args...] | --folder\n"
NOT_STARTED = 127


def project_root(start):
    for folder in [start, *start.parents]:
        if folder.name != ".compass" and (folder / ".git").exists():
            return folder
    try:
        return vaultlib.find_vault_root(start).parent
    except FileNotFoundError:
        return start


def _quoted(argument):
    """`argument` in double quotes, its trailing backslashes doubled so the
    closing quote stays a quote for the program that reads it."""
    trailing = len(argument) - len(argument.rstrip("\\"))
    return f'"{argument}{chr(92) * trailing}"'


def command_line(program, arguments):
    """What `subprocess` starts for `program` with `arguments`. Raises
    ValueError for a batch file given an argument holding a double quote."""
    if os.name != "nt" or Path(program).suffix.lower() not in (".cmd", ".bat"):
        return [program, *arguments]
    if any('"' in argument for argument in arguments):
        raise ValueError("a batch file cannot take an argument holding a double quote")
    line = " ".join(_quoted(argument) for argument in [program, *arguments])
    return f'{os.environ.get("COMSPEC", "cmd.exe")} /d /s /c "{line}"'


def _wait(process):
    """The exit code of `process`. Ctrl-C reaches the command as well, which
    ends in its own time."""
    while True:
        try:
            return process.wait()
        except KeyboardInterrupt:
            continue


def run(args):
    if args[:1] in (["-h"], ["--help"]):
        sys.stdout.write(SYNOPSIS)
        return 0
    if args == ["--folder"]:
        base = tmplib.project_temp(project_root(Path.cwd()))
        base.mkdir(parents=True, exist_ok=True)
        print(base)
        return 0
    command = args[1:] if args[:1] == ["--"] else args
    if not command:
        sys.stderr.write(SYNOPSIS)
        return 1
    folder = runtmp.new_run_folder(tmplib.project_temp(project_root(Path.cwd())))
    environment = dict(os.environ)
    runtmp.point_temp_at(folder, environment)
    program = shutil.which(command[0]) or command[0]
    try:
        line = command_line(program, command[1:])
        code = _wait(subprocess.Popen(line, env=environment))
    except (OSError, ValueError) as error:
        sys.stderr.write(f"compass with-tmp: could not run {command[0]}: {error}\n")
        return NOT_STARTED
    finally:
        if not tmplib.remove_tree(folder):
            sys.stderr.write(f"compass with-tmp: could not remove {folder}\n")
    return code if code >= 0 else 1
