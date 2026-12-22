"""The `compass turn --hook` of a tool call inside a turn already recorded as
running: the record's time is all that changes, so only the record is written.
The module imports only what the interpreter has built in or already holds.

`touch(data)` takes the hook event read from stdin and returns True when it has
done the whole work of the hook; any other event, and any record that says
something else than a running turn of a live process, is for `commands.turn`.
"""

import os
import time
from _json import make_scanner

import reviewpost

TOOL_EVENTS = ("PreToolUse", "PostToolUse")


class _Decoding:
    strict = False
    object_hook = None
    object_pairs_hook = None
    parse_float = float
    parse_int = int
    parse_constant = float


def _loads(text):
    """The value the JSON `text` starts with."""
    return make_scanner(_Decoding)(text, 0)[0]


def touch(data):
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if not project:
        return False
    try:
        event = _loads(data.decode("utf-8", errors="replace").lstrip())
        session = event.get("session_id")
        if event.get("hook_event_name") not in TOOL_EVENTS or not isinstance(session, str):
            return False
        if not (session.isascii() and session.replace("-", "").replace("_", "").isalnum() and len(session) <= 100):
            return False
        temporary = os.path.join(project, ".compass", "tmp")
        if not os.path.isdir(os.path.join(temporary, "review")):
            return False
        path = os.path.join(temporary, "turns", session + ".json")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        record = _loads(text)
        pid = record.get("pid")
        if record.get("state") != "running" or type(pid) is not int or pid <= 0 or not reviewpost.is_alive(pid):
            return False
        start = text.index('"at": ') + len('"at": ')
        end = text.index(",", start)
        draft = f"{path}.{os.getpid()}.tmp"
        with open(draft, "w", encoding="utf-8", newline="") as handle:
            handle.write(f"{text[:start]}{time.time()!r}{text[end:]}")
        os.replace(draft, path)
    except (OSError, ValueError, AttributeError, StopIteration):
        return False
    return True
