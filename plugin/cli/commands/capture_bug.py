"""`compass capture-bug "<message>" [--command <name>]` - record a Compass bug.

For an agent or human who notices Compass misbehaving (a CLI quirk, a validate
false positive, a skill bug). The same message dedups to one local record. CLI
internal crashes are captured automatically; this is the manual entry point.

`compass capture-bug --developer on|off` sets the developer switch of this
machine (`bugswitch`) after a person at a terminal types yes.
"""

import os
import re
import sys

import bugs
import bugswitch
import vaultlib


def _version(vault_root):
    path = vault_root / "meta" / "plugin.yaml"
    if path.is_file():
        match = re.search(r"^\s*version:\s*(\S+)", path.read_text(encoding="utf-8"), re.MULTILINE)
        if match:
            return match.group(1)
    return None


USAGE = (
    'usage: compass capture-bug "<message>" [--command <name>]\n'
    "       compass capture-bug --developer on|off\n"
)


def _set_switch(words):
    if words not in (["on"], ["off"]):
        sys.stderr.write(f"compass capture-bug: --developer takes on|off and nothing else\n{USAGE}")
        return 1
    word = words[0]
    if word == "on":
        vault = os.path.abspath(vaultlib.find_vault_root())
        if not bugswitch.holds_source(vault):
            sys.stderr.write(
                f"compass capture-bug: {os.path.dirname(vault)} does not hold the source of the "
                "Compass plugin, so the developer switch stays as it is\n")
            return 1
        change = f"write {bugswitch.switch_path()}\n  naming the vault {vault}"
    else:
        vault = bugswitch.developer_vault()
        change = f"remove {bugswitch.switch_path()}\n  naming " + (f"the vault {vault}" if vault else "no vault")
    answer = bugswitch.ask(
        f"developer switch {word}, for every project on this machine:\n  {change}\ntype yes to do it: ")
    if answer is None:
        sys.stderr.write(
            "compass capture-bug: the developer switch changes only when a person types yes in a terminal\n")
        return 1
    if not answer:
        sys.stdout.write("developer switch unchanged\n")
        return 0
    if word == "on":
        bugswitch.turn_on(vault)
    else:
        bugswitch.turn_off()
    sys.stdout.write(f"developer switch {word}\n")
    return 0


def run(args):
    if "-h" in args or "--help" in args:
        sys.stdout.write(USAGE)
        return 0

    if "--developer" in args:
        i = args.index("--developer")
        return _set_switch(args[:i] + args[i + 1:])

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

    vault_root = vaultlib.find_vault_root()
    fp = bugs.capture(vault_root, command, message, message, _version(vault_root))
    sys.stdout.write(f"captured bug {fp}\n")
    if bugswitch.developer_vault() is None:
        sys.stdout.write(
            "to make it a public GitHub issue, ask the user first, then run `compass file-bugs`\n")
    return 0
