"""One gate in front of every window Compass opens.

When the environment variable `COMPASS_NO_LAUNCH` names a file, nothing is
opened: no browser, no Obsidian, no editor and no system handler. Each launch
that would have happened is appended to that file as one line instead. The
test suite sets the variable for itself and for every process it starts.
"""

import os


def blocked(what):
    """True when launches are turned off; the launch `what` is then recorded
    in the file `COMPASS_NO_LAUNCH` names."""
    record = os.environ.get("COMPASS_NO_LAUNCH")
    if not record:
        return False
    try:
        with open(record, "a", encoding="utf-8") as handle:
            handle.write(str(what).replace("\n", " ") + "\n")
    except OSError:
        pass
    return True
