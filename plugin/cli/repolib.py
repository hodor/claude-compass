"""Find the git repository that holds a file.

A project and its `.compass` vault are one repository, or two: the vault can
be a repository of its own nested in the project folder, which the project's
repository ignores. Asking git from the project root about a vault file then
answers from the wrong repository, or from none. `locate` asks from the file's
own folder, so git picks the nearest repository whatever the nesting.
"""

import subprocess
from pathlib import Path


def _top_and_prefix(folder):
    """`(top, prefix)` git reports for `folder`: the repository's top
    directory and the folder's path from it with a trailing slash, or None
    outside a repository or without git."""
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), "rev-parse", "--show-toplevel", "--show-prefix"],
            capture_output=True)
    except OSError:
        return None
    if done.returncode != 0:
        return None
    lines = done.stdout.decode("utf-8", errors="replace").splitlines()
    if not lines or not lines[0]:
        return None
    return lines[0], lines[1] if len(lines) > 1 else ""


def locate(path):
    """`(top, relative)` for `path`: the top directory of the repository whose
    work tree holds the file's folder, and the file's path from it, forward
    slashes. None when the folder is in no repository or git cannot run."""
    path = Path(path)
    found = _top_and_prefix(path.parent)
    if found is None:
        return None
    return found[0], found[1] + path.name


def top_of(folder):
    """The top directory of the repository whose work tree holds `folder`, or
    None."""
    found = _top_and_prefix(folder)
    return None if found is None else found[0]
