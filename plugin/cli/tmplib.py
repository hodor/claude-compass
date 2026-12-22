"""Scratch folders that always go away.

`scratch_folder` makes a temporary folder and removes it when the block ends.
`remove_tree` removes a folder tree that may hold read-only files: on Windows
the object files of a git repository are read-only, and a plain
`shutil.rmtree(path, ignore_errors=True)` leaves such a folder behind without a
word. Here every failed removal clears the read-only bit of the path and runs
again, and a folder a process still holds is tried a few times before the
function returns False.

A project keeps its temporary files in one folder of its own,
`project_temp`: `.compass-test-runs/<name>/` beside the project's outermost git
work tree. It lies in no work tree and below none of the project's files, so
git, the vault lookups and tools that read the memory files above their folder
see nothing of the project from inside it.
"""

import contextlib
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

ATTEMPTS = 5
PAUSE_SECONDS = 0.2
TEST_RUNS = ".compass-test-runs"


def project_temp(root):
    """The temp folder of the project at `root`. A worktree or repository
    nested in another shares the folder of the outermost one; a repository at
    the home folder or above counts for no project."""
    outermost = Path(root).resolve()
    home = Path.home().resolve()
    for folder in outermost.parents:
        if folder == home or folder.parent == folder:
            break
        if (folder / ".git").exists():
            outermost = folder
    return outermost.parent / TEST_RUNS / outermost.name


def _make_writable(path):
    """Clear the read-only bit of `path` and give its folder write access."""
    try:
        mode = os.lstat(path).st_mode
        if not stat.S_ISLNK(mode):
            extra = stat.S_IEXEC if stat.S_ISDIR(mode) else 0
            os.chmod(path, mode | stat.S_IWRITE | stat.S_IREAD | extra)
    except OSError:
        pass
    try:
        parent = os.path.dirname(path)
        os.chmod(parent, os.lstat(parent).st_mode | stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass


def _retry_after_clearing_read_only(function, path, *_error):
    """The `shutil.rmtree` error handler: clear the read-only bit of `path`
    and run the failed operation once more."""
    _make_writable(path)
    try:
        function(path)
    except OSError:
        pass


def remove_tree(path):
    """Remove the folder `path` with everything in it. Returns whether it is
    gone; a folder that does not exist counts as gone."""
    path = Path(path)
    for attempt in range(ATTEMPTS):
        if not path.exists():
            return True
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_retry_after_clearing_read_only)
        else:
            shutil.rmtree(path, onerror=_retry_after_clearing_read_only)
        if not path.exists():
            return True
        if attempt + 1 < ATTEMPTS:
            time.sleep(PAUSE_SECONDS)
    return not path.exists()


@contextlib.contextmanager
def scratch_folder(prefix="compass-"):
    """A new temporary folder, removed with everything in it when the block
    ends. Yields its path as a string. A folder that stays, because a process
    holds it, is named on stderr."""
    folder = tempfile.mkdtemp(prefix=prefix)
    try:
        yield folder
    finally:
        if not remove_tree(folder):
            sys.stderr.write(f"compass: could not remove the scratch folder {folder}\n")
