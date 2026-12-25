"""`compass capture-bug "<message>" [--command <name>]` - record a Compass bug.

For an agent or human who notices Compass misbehaving (a CLI quirk, a validate
false positive, a skill bug). The same message dedups to one local record. CLI
internal crashes are captured automatically; this is the manual entry point.

`compass capture-bug --developer on|off` sets the developer switch of this
machine (`bugswitch`) after a person at a terminal types yes. With the switch
on, a report made in a folder with no vault is kept in the inbox (`buginbox`),
and `compass capture-bug --inbox` lists the bugs of every project. The listing
holds checked fields alone: no text of a report and no name of a project.
"""

import sys

import bugs
import bugswitch
import vaultlib

USAGE = (
    'usage: compass capture-bug "<message>" [--command <name>]\n'
    "       compass capture-bug --inbox\n"
    "       compass capture-bug --developer on|off\n"
)


def _set_switch(words):
    if words not in (["on"], ["off"]):
        sys.stderr.write(f"compass capture-bug: --developer takes on|off and nothing else\n{USAGE}")
        return 1
    word = words[0]
    settings = bugswitch.find_settings()
    if word == "on":
        vault = bugs.find_main_vault(vaultlib.find_vault_root())
        if not bugswitch.holds_source(vault):
            sys.stderr.write(
                f"compass capture-bug: {vault.parent} does not hold the source of the "
                "Compass plugin, so the developer switch stays as it is\n")
            return 1
        try:
            bugswitch.read_settings(settings)
        except (OSError, ValueError) as exc:
            sys.stderr.write(
                f"compass capture-bug: the developer switch stays as it is, {settings} cannot be used: {exc}\n")
            return 1
        change = (f"write {bugswitch.switch_path()}\n  naming the vault {vault}\n"
                  f"  and set the skill {bugswitch.SKILL} to name-only in {settings}")
    else:
        vault = bugswitch.developer_vault()
        change = f"remove {bugswitch.switch_path()}\n  naming " + (f"the vault {vault}" if vault else "no vault")
        if bugswitch.has_changed_settings():
            change += f"\n  and give the skill {bugswitch.SKILL} its earlier setting back in {settings}"
    answer = bugswitch.ask(
        f"developer switch {word}, for every project on this machine:\n  {change}\ntype yes to do it: ")
    if answer is None:
        sys.stderr.write(
            "compass capture-bug: the developer switch changes only when a person types yes in a terminal\n")
        return 1
    if not answer:
        sys.stdout.write("developer switch unchanged\n")
        return 0
    left = None
    try:
        if word == "on":
            bugswitch.turn_on(vault)
        else:
            left = bugswitch.turn_off()
    except (OSError, ValueError) as exc:
        # A refused move names its target second. A ValueError is about the settings.
        place, reason = settings, exc
        if isinstance(exc, OSError):
            place, reason = exc.filename2 or exc.filename or bugswitch.switch_path(), exc.strerror or exc
        sys.stderr.write(
            f"compass capture-bug: the developer switch stays as it is, {place} cannot be changed: {reason}\n")
        return 1
    sys.stdout.write(f"developer switch {word}\n")
    if left:
        sys.stderr.write(f"compass capture-bug: {left}\n")
        return 1
    return 0


def _list_inbox():
    if bugswitch.developer_vault() is None:
        sys.stderr.write("compass capture-bug: the developer switch is off, so this machine keeps no inbox\n")
        return 1
    import buginbox
    import maincli
    refused = buginbox.sweep()
    try:
        found, unreadable = buginbox.list_bugs(maincli.VALID_COMMANDS)
    except OSError as exc:
        sys.stderr.write(f"compass capture-bug: the inbox cannot be read: {exc.strerror or exc}\n")
        return 1
    for bug in found:
        words = (bug["fingerprint"], str(bug["count"]), bug["state"], bug["command"], bug["crash"])
        sys.stdout.write("  ".join(word for word in words if word) + "\n")
    untold = sum(not bug["is_told"] for bug in found)
    sys.stdout.write(f"{len(found)} recorded, {untold} not yet told\n")
    if refused:
        sys.stderr.write(f"compass capture-bug: {refused} projects or bug records could not be copied to the inbox\n")
    for name in unreadable:
        sys.stderr.write(f"compass capture-bug: the report {name} in the inbox cannot be read\n")
    return 0


def _capture_with_no_vault(command, message):
    """The fingerprint of a report kept in the inbox, None when it cannot be."""
    import buginbox
    try:
        return buginbox.capture_direct(command, message, message)
    except OSError as exc:
        sys.stderr.write(
            "compass capture-bug: the report is not kept, there is no vault here and the inbox "
            f"cannot be written: {exc.strerror or exc}\n")
        return None


def run(args):
    if "-h" in args or "--help" in args:
        sys.stdout.write(USAGE)
        return 0

    if "--developer" in args:
        i = args.index("--developer")
        return _set_switch(args[:i] + args[i + 1:])

    if args == ["--inbox"]:
        return _list_inbox()

    command = "manual"
    if "--command" in args:
        i = args.index("--command")
        command = args[i + 1] if i + 1 < len(args) else "manual"
        message = " ".join(args[:i] + args[i + 2:]).strip()
    else:
        message = " ".join(args).strip()

    if not message:
        sys.stderr.write(USAGE)
        return 1
    if message.startswith("-"):
        # A flag-shaped message is a mistyped invocation; recording it
        # would file the typo itself as a bug.
        sys.stderr.write(f"compass capture-bug: unknown flag {message.split()[0]}\n{USAGE}")
        return 1

    try:
        vault_root = vaultlib.find_vault_root()
    except FileNotFoundError:
        if bugswitch.developer_vault() is None:
            raise
        fp = _capture_with_no_vault(command, message)
        if fp is None:
            return 1
    else:
        fp = bugs.capture(vault_root, command, message, message)
    sys.stdout.write(f"captured bug {fp}\n")
    if bugswitch.developer_vault() is None:
        sys.stdout.write(
            "to make it a public GitHub issue, ask the user first, then run `compass file-bugs`\n")
    return 0
