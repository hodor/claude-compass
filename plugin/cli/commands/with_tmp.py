"""`compass with-tmp -- <command>` - run a command with a temp folder inside the project.

The command runs with `TEMP`, `TMP` and `TMPDIR` set to a new run folder under
`.tmp-tests/` at the project root, which is removed when the command ends. The
project root is the nearest folder holding `.git`, else the folder of the
vault, else the current folder. The exit code is the command's.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import runtmp
import tmplib
import vaultlib

USAGE = "usage: compass with-tmp -- <command> [args...]\n"
NOT_STARTED = 127


def project_root(start):
    for folder in tmplib.below_project_temp([start, *start.parents]):
        if (folder / ".git").exists():
            return folder
    try:
        return vaultlib.find_vault_root(start).parent
    except FileNotFoundError:
        return start


def run(args):
    command = args[1:] if args[:1] == ["--"] else args
    if not command:
        sys.stderr.write(USAGE)
        return 1
    folder = runtmp.new_run_folder(tmplib.project_temp(project_root(Path.cwd())))
    environment = dict(os.environ)
    runtmp.point_temp_at(folder, environment)
    program = shutil.which(command[0]) or command[0]
    try:
        code = subprocess.call([program, *command[1:]], env=environment)
    except OSError as error:
        sys.stderr.write(f"compass with-tmp: could not run {command[0]}: {error}\n")
        return NOT_STARTED
    finally:
        if not tmplib.remove_tree(folder):
            sys.stderr.write(f"compass with-tmp: could not remove {folder}\n")
    return code if code >= 0 else 1
