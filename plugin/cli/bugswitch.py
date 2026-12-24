"""The developer switch, and the question only a person at a terminal answers.

The switch is `meta/developer.json` in the Compass home (`COMPASS_HOME`, else
`~/.compass`) and holds `{"vault": "<absolute path of a .compass folder>"}`,
the vault of the project where Compass is developed. For `developer_vault` a
file that is missing, unreadable or of another form, and a vault that is no
folder, mean off. For `asks_before_post` only a file that is known to be
missing means off, so a switch that cannot be used or reached never lets a
public post through unasked.

While the switch is on, the user's Claude Code settings hold
`skillOverrides: {"report-bug": "name-only"}`. The switch file keeps under
`settings` what `turn_off` needs to undo that:

    file          the settings file
    own           the skill's setting from before, as written there, or null
    is_new_file   whether `turn_on` made the file
    is_new_object whether `turn_on` added `skillOverrides`

`turn_on` and `turn_off` change only the text of that one setting, so every
other byte of the file stays. Each holds one lock from its first read to its
last write, and stops or begins again when another program has written the
settings in between. First they remove the drafts of commands that ended part
way, since a draft is a copy of the settings.
"""

import contextlib
import json
import os
import re
import stat
import sys
from pathlib import Path


# The skill that a switched-on machine shows by its name alone, and the JSON
# text of that setting.
SKILL = "report-bug"
SKILL_SETTING = '"name-only"'
SKILL_MEMBER = f'"{SKILL}": {SKILL_SETTING}'
# How long a switch command waits for another one.
LOCK_SECONDS = 10
# How often `turn_off` begins again when another program writes the settings.
TRIES = 5


def switch_path():
    home = os.environ.get("COMPASS_HOME", "").strip() or Path.home() / ".compass"
    return Path(home) / "meta" / "developer.json"


def _read_field(path, field, kind=str):
    """The `field` of the JSON object in the file `path` when it is a `kind`,
    else None."""
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    value = body.get(field) if isinstance(body, dict) else None
    return value if isinstance(value, kind) else None


def developer_vault(is_local_only=False):
    """The vault the switch names, or None when the switch is off. With
    `is_local_only` a vault that is not on a disk of this machine gives None
    and is not looked at, since a share that is away answers after many
    seconds."""
    vault = _read_field(switch_path(), "vault")
    if vault is None or not os.path.isabs(vault):
        return None
    if is_local_only:
        import reviewserve
        if not reviewserve.is_local_path(vault):
            return None
    if not os.path.isdir(vault):
        return None
    return Path(vault)


def asks_before_post():
    """Whether a public post needs a person's yes: something is in the place of
    the switch file, or nobody can tell. The file is known to be missing when
    the nearest folder above it that exists can be read. A drive or a share
    that does not answer has no such folder, and a link that leads to one is
    no folder that can be read."""
    path = Path(os.path.abspath(switch_path()))
    for place in (path, *path.parents):
        try:
            os.lstat(place)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return True
        if place == path:
            return True
        try:
            os.scandir(place).close()
        except OSError:
            return True
        return False
    return True


def holds_source(vault):
    """Whether the project of `vault` holds the source of the Compass plugin."""
    manifest = Path(vault).parent / "plugin" / ".claude-plugin" / "plugin.json"
    return _read_field(manifest, "name") == "compass"


def find_settings():
    """The settings file that the switch has changed, else the user's Claude
    Code settings, in `CLAUDE_CONFIG_DIR` or `~/.claude`."""
    kept = _read_field(switch_path(), "settings", dict) or {}
    if isinstance(kept.get("file"), str):
        return Path(kept["file"])
    folder = os.environ.get("CLAUDE_CONFIG_DIR", "").strip() or Path.home() / ".claude"
    return Path(os.path.abspath(folder)) / "settings.json"


def has_changed_settings():
    """Whether the switch file tells how to undo a change of the settings."""
    return _read_field(switch_path(), "settings", dict) is not None


def _skip_space(text, at):
    while text[at] in " \t\r\n":
        at += 1
    return at


def _find_members(text, start):
    """`{name: (start, start of the value, end)}` of the JSON object that opens
    at `start` in `text`, which is valid JSON. Of a repeated name the last
    counts, as in `json.loads`; the one before it is under `(name, start)`."""
    decoder, members = json.JSONDecoder(), {}
    at = _skip_space(text, start + 1)
    while text[at] != "}":
        name, colon = decoder.raw_decode(text, at)
        value = _skip_space(text, _skip_space(text, colon) + 1)
        end = decoder.raw_decode(text, value)[1]
        if name in members:
            members[name, members[name][0]] = members[name]
        members[name] = (at, value, end)
        at = _skip_space(text, end)
        if text[at] == ",":
            at = _skip_space(text, at + 1)
    return members


def _read_bytes(path):
    """The content of the file `path`, None when there is no file."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def read_settings(path):
    """The text of the settings file `path`, a byte order mark included, None
    when there is no file. ValueError when it holds no JSON object, or a
    `skillOverrides` that is none."""
    content = _read_bytes(path)
    if content is None:
        return None
    text = content.decode("utf-8")
    try:
        body = json.loads(text.removeprefix("\ufeff"))
    except RecursionError:
        raise ValueError("it is nested too deep") from None
    if not isinstance(body, dict):
        raise ValueError("it holds no JSON object")
    if not isinstance(body.get("skillOverrides", {}), dict):
        raise ValueError("its skillOverrides is no JSON object")
    return text


def _find_setting(text):
    """`(members of the settings, members of skillOverrides or None)`."""
    members = _find_members(text, text.index("{"))
    overrides = members.get("skillOverrides")
    return members, None if overrides is None else _find_members(text, overrides[1])


def _add_member(text, start, member):
    """`text` with `member` as the first of the object that opens at `start`."""
    first = _skip_space(text, start + 1)
    space = text[start + 1:first]
    added = member if text[first] == "}" else f"{space}{member},"
    return text[:start + 1] + added + text[start + 1:]


def _remove_member(text, members, name):
    """`text` without the member `name`, the inverse of `_add_member`."""
    start, _value, end = members[name]
    later = [other[0] for other in members.values() if other[0] > start]
    if later:
        return text[:start] + text[min(later):]
    before = [other[2] for other in members.values() if other[2] < start]
    return text[:max(before, default=start)] + text[end:]


def _hide_skill(text):
    """`(text of the settings with the skill set to name-only, what `undo`
    needs)`. `text` is None when there is no file."""
    undo = {"own": None, "is_new_file": text is None, "is_new_object": False}
    if text is None:
        text = "{}\n"
    members, overrides = _find_setting(text)
    if overrides is None:
        undo["is_new_object"] = True
        return _add_member(text, text.index("{"), f'"skillOverrides": {{{SKILL_MEMBER}}}'), undo
    if SKILL not in overrides:
        return _add_member(text, members["skillOverrides"][1], SKILL_MEMBER), undo
    _start, value, end = overrides[SKILL]
    undo["own"] = text[value:end]
    return text[:value] + SKILL_SETTING + text[end:], undo


def _show_skill(text, undo):
    """The text of the settings with the skill's setting from before, None when
    nothing is left of a file that `turn_on` made."""
    members, overrides = _find_setting(text)
    _start, value, end = overrides[SKILL]
    if isinstance(undo.get("own"), str):
        return text[:value] + undo["own"] + text[end:]
    if len(overrides) > 1 or not undo.get("is_new_object"):
        return _remove_member(text, overrides, SKILL)
    if len(members) == 1 and undo.get("is_new_file"):
        return None
    return _remove_member(text, members, "skillOverrides")


def _is_hidden(text):
    """Whether the settings `text` hold the setting that `turn_on` makes."""
    if text is None:
        return False
    body = json.loads(text.removeprefix("\ufeff"))
    return body.get("skillOverrides", {}).get(SKILL) == json.loads(SKILL_SETTING)


class Changed(ValueError):
    """Another program has written the file since it was read."""


def _put(path, content, expected):
    """Write the bytes `content` as the file `path`, whole, or remove it for
    None. `Changed` when the file does not hold the bytes `expected`, None for
    no file, right before that. A link keeps its place and its file is
    written."""
    import bugs
    path = Path(os.path.realpath(path))

    def check():
        if _read_bytes(path) != expected:
            raise Changed("another program changed it at the same moment")

    if content is None:
        check()
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        mode = 0o600
    bugs.put_file(path, content, mode=mode, check=check)


def _encode(text):
    return None if text is None else text.encode("utf-8")


@contextlib.contextmanager
def _hold_switch():
    """The lock of the switch commands, with the drafts of ended ones gone."""
    import reviewserve
    path = switch_path()
    with reviewserve.hold_file_lock(path.parent.parent / "bug-locks" / "switch.lock", LOCK_SECONDS):
        for changed in (path, find_settings()):
            _drop_old_drafts(Path(os.path.realpath(changed)))
        yield


def _drop_old_drafts(path):
    """Remove the drafts of the file `path` whose processes are gone. Each has a
    name that `bugs.name_draft` gives."""
    import bugs
    import proctree
    with contextlib.suppress(OSError):
        for draft in list(path.parent.iterdir()):
            pid = next(iter(re.findall(r"[0-9]{1,9}(?=\.tmp\Z)", draft.name)), None)
            if pid and draft == bugs.name_draft(path, pid) and not proctree.is_running(int(pid)):
                bugs.drop_draft(draft)


def turn_on(vault):
    """Switch on, naming `vault`, and set the skill `report-bug` to name-only in
    the user's settings. OSError or ValueError when one of the two files cannot
    be changed, and then both are as before."""
    with _hold_switch():
        path, settings = switch_path(), find_settings()
        text = read_settings(settings)
        undo = _read_field(path, "settings", dict)
        changed = text
        if undo is None or not _is_hidden(text):
            changed, undo = _hide_skill(text)
            undo["file"] = str(settings)
        before = _read_bytes(path)
        # The switch file comes first: it holds the way back.
        switch = (json.dumps({"vault": str(vault), "settings": undo}) + "\n").encode("utf-8")
        _put(path, switch, before)
        try:
            if changed != text:
                _put(settings, _encode(changed), _encode(text))
        except (OSError, ValueError):
            with contextlib.suppress(OSError, ValueError):
                _put(path, before, switch)
            raise


def turn_off():
    """Switch off and give the skill `report-bug` its setting from before,
    unless the person has changed it since. OSError when the switch file cannot
    be removed, and then both files are as before. Returns None, or a sentence
    on the skill's setting when that could not be given back."""
    with _hold_switch():
        settings, undo = find_settings(), _read_field(switch_path(), "settings", dict)
        hidden = shown = left = None
        if undo is not None:
            try:
                hidden, shown = _give_back(settings, undo)
            except (OSError, ValueError) as exc:
                own = undo.get("own")
                wanted = f"set it to {own}" if isinstance(own, str) else "remove it"
                left = (f"{settings} cannot be changed ({exc}), so skillOverrides there may still hold "
                        f"{SKILL_MEMBER}: {wanted} by hand")
        try:
            switch_path().unlink(missing_ok=True)
        except OSError:
            if hidden is not None:
                with contextlib.suppress(OSError, ValueError):
                    _put(settings, _encode(hidden), _encode(shown))
            raise
    return left


def _give_back(settings, undo):
    """Write the settings with the skill's setting from before. `(text before,
    text after)`, both None when the person has changed the setting since."""
    for tries_left in reversed(range(TRIES)):
        hidden = read_settings(settings)
        if not _is_hidden(hidden):
            return None, None
        shown = _show_skill(hidden, undo)
        try:
            _put(settings, _encode(shown), _encode(hidden))
        except Changed:
            if not tries_left:
                raise
        else:
            return hidden, shown


def has_terminal():
    """Whether standard input is a terminal."""
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _drop_typed_input():
    """Empty the terminal's input, so that an answer is typed after the
    question. Whether that was possible; a standard input with no file behind
    it holds nothing to empty."""
    try:
        handle = sys.stdin.fileno()
    except (OSError, ValueError):
        return True
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        try:
            console = os.open("CONIN$", os.O_RDWR)
        except OSError:
            return False
        try:
            return bool(ctypes.windll.kernel32.FlushConsoleInputBuffer(ctypes.c_void_p(msvcrt.get_osfhandle(console))))
        finally:
            os.close(console)
    import termios
    try:
        termios.tcflush(handle, termios.TCIFLUSH)
    except termios.error:
        return False
    return True


def ask(question):
    """Print `question` and read one line typed after it. True when the line is
    `yes`, False for any other line, None when no person can answer: standard
    input is no terminal, its waiting input cannot be emptied, or it ends at
    the question, as the null device of Windows does while it reports a
    terminal."""
    if not has_terminal():
        return None
    sys.stdout.write(question)
    sys.stdout.flush()
    line = sys.stdin.readline() if _drop_typed_input() else ""
    if not line:
        sys.stdout.write("\n")
        return None
    return line.rstrip("\r\n") == "yes"
