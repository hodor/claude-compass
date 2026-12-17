"""Routing policy: the cost order, the enabled set, the CLI and model-policy
host per model family, the per-task climb ceiling, and the reason a family
was chosen.

The shipped order is DeepSeek, Kimi, Gemini, ChatGPT, Claude, cheapest first.
The shipped enabled set is DeepSeek and Claude. Kimi, Gemini and ChatGPT are
named in the order but switched off. The clearance table determines which
families may run work that writes, so a family is a name in the order, not a
promise to run work there. A project changes either list by writing a
`routing:` block in
`.compass/meta/models.yaml`, so the default the project ships is data one
line can change:

    routing:
      order: [deepseek, kimi, gemini, chatgpt, claude]
      enabled: [deepseek, claude]

A task's size letter never picks where it starts; it caps how far up the
order the task may climb. Every task starts on the cheapest enabled family
present on this machine, and the letter says how many further families the
walk may reach: small (XS or S) none, medium (M) one, large (L) two. The cap
is a ceiling, not a target: a task moves up only when the family it sits on
fails, so the walk below the ceiling is the list a launcher may step
through, and a small task with both attempts spent goes to the human rather
than to a dearer family.

Family detection is the machine's truth, never a question. A family is
present when its CLI is on `PATH`; an enabled family whose CLI is absent is
left out of the choice with a warning, so the printed choice never offers a
family this machine cannot run. DeepSeek is the one family with two ways to
be present: a `dsh` binary on `PATH`, or a harness home at `$DSH_HOME` (or
`~/.dsh`) holding the harness entry script, run as `node <entry script>`
(SPEC-006 D-05, see `hostlib.dsh_home`). `launch_command` returns the argv
prefix a launcher uses for the family, so the two ways stay one answer. Only
the model policy's own table names a
model: `resolve_model` calls the same resolver that names every agent's
model today, on the host the family stands for, and a family the table does
not name resolves to `inherit`, the CLI's own default.

Nothing here asks a question or raises. A malformed `routing:` block falls
back to the shipped policy with one warning, an unknown family name in the
order or the enabled set is skipped with a warning naming it, and an empty
enabled set resolves to Claude alone, so a broken policy degrades to today
rather than to nothing.

The clearance table records whether a family may run work that writes and
the protection that permits it. Claude uses the guard as an automatic step;
DeepSeek uses the dispatcher's scope check. The table is shipped data, not a
project setting: a project may change the order and the enabled set, while
clearance is determined by the protection recorded in `CLEARANCE`
(ADR-026 D-01).
"""

import re
import shutil
from pathlib import Path

import hostlib
import modelslib
import vaultlib

# Every model family this build knows. The shipped order below is the
# shipped sequence of them, cheapest first.
FAMILIES = frozenset({"deepseek", "kimi", "gemini", "chatgpt", "claude"})

# The shipped cost order, cheapest first, and the shipped enabled set.
SHIPPED_ORDER = ("deepseek", "kimi", "gemini", "chatgpt", "claude")
SHIPPED_ENABLED = ("deepseek", "claude")

# The CLI that runs a family, and the model-policy host that family stands
# for. A host absent from `modelslib.HOST_CATALOGS` resolves every tier to
# `inherit`, which is the CLI's own default model.
FAMILY_CLI = {
    "deepseek": "dsh",
    "kimi": "kimi",
    "gemini": "gemini",
    "chatgpt": "codex",
    "claude": "claude",
}
FAMILY_HOST = {
    "deepseek": "dsh",
    "kimi": "kimi-code",
    "gemini": "gemini-cli",
    "chatgpt": "codex",
    "claude": "claude-code",
}

# The clearance table (ADR-026 D-01): whether a family may run a task that
# writes, behind the Data rule's guard, and the one-line reason. It is
# shipped data, not a project setting: a project changes the order and the
# enabled set above, never which families are cleared. Claude Code installs
# the guard as an automatic step and judges its subagent calls. DeepSeek's
# dsh materializes the same command, but the generated entry drops the
# manifest's agent-identity pre-filter, so a dispatched child is bounded by
# the dispatcher's scope check instead: after a child exits, every changed,
# renamed and deleted path in its worktree is compared with the task's
# declared files, and any deletion under `.compass/` fails the run. Codex
# accepts a project `.codex/hooks.json`, but its PreToolUse event carries no
# agent identity for the guard to judge, and Kimi has no project-level hooks
# file at all, so neither can rely on a denial and neither is cleared.
# Compass installs no automatic step for Gemini, and no probe has shown the
# guard denying a call there. A task that writes nothing may still go to an
# uncleared family.
CLEARANCE = {
    "deepseek": (
        True,
        "the dispatcher's scope check compares every changed, renamed and "
        "deleted path with the task's declared files, so a dispatched run is "
        "measured even where the guard's agent identity is unproven",
    ),
    "kimi": (
        False,
        "the kimi CLI offers no project-level automatic step, so the guard "
        "cannot run there and no task that writes may be sent to it",
    ),
    "gemini": (
        False,
        "Compass installs no automatic step for the gemini CLI and no probe "
        "has shown the guard denying a call there, so no task that writes "
        "may be sent to it",
    ),
    "chatgpt": (
        False,
        "the codex CLI accepts a Compass automatic step, but its PreToolUse "
        "event carries no agent identity for the guard to judge, so the guard "
        "allows the call and no task that writes may be sent to it",
    ),
    "claude": (
        True,
        "Claude Code installs the guard as an automatic step and the guard "
        "judges a subagent tool call before it runs",
    ),
}

# How many families past the start a task of each size may reach. The size
# letter caps the walk; it never moves the start.
CLIMB_CEILING = {"XS": 0, "S": 0, "M": 1, "L": 2}

# The dsh harness entry script, relative to the harness home. A machine that
# installed dsh as a harness home rather than a binary on PATH runs this with
# `node` (SPEC-006 D-05).
DSH_HARNESS_ENTRY = (
    Path("profiles") / "node_modules" / "@deepseek-ai" / "dsh" / "lib"
    / "bin.js")

# The letter a task with no readable size is treated as.
MEDIUM_LETTER = "M"

# The shipped policy's one malformed-block warning.
_MALFORMED = (
    "routing: the block in models.yaml is malformed, so the shipped policy "
    "applies (order " + ", ".join(SHIPPED_ORDER) + "; enabled "
    + ", ".join(SHIPPED_ENABLED) + ")"
)

# The warning for a block written indented under another key.
_MISPLACED = (
    "routing: a block must start at the first column of models.yaml, so this "
    "indented one is ignored and the shipped policy applies"
)

_ROUTING_HEAD = re.compile(r"^routing:(?:\s+(.*))?$")
_ITEM = re.compile(r"^-(?:\s+(.*))?$")
_PAIR = re.compile(r"^([A-Za-z0-9_-]+):(?:\s+(.*))?$")

_SIZE_WORDS = {"XS": "small", "S": "small", "M": "medium", "L": "large"}
_COUNT_WORDS = {1: "one", 2: "two", 3: "three"}


def shipped_policy():
    """The policy a project with no `routing:` block gets."""
    return {
        "order": list(SHIPPED_ORDER),
        "enabled": list(SHIPPED_ENABLED),
        "source": "shipped",
    }


def _indent(line):
    """The count of leading spaces, which is how the block parser nests."""
    return len(line) - len(line.lstrip(" "))


def _strip_comment(value):
    """`value` with a trailing ` #` comment removed, quotes respected. A `#`
    that opens the value is a comment too, since the whitespace before it was
    consumed with the key."""
    quote = None
    for index, char in enumerate(value):
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == "#" and (index == 0 or value[index - 1] in " \t"):
            return value[:index].rstrip()
    return value


def _routing_block(text):
    """`(block lines or None, problem)` for the top-level `routing:` block.

    A block is the run of indented lines after a `routing:` line at column
    zero; blank lines and comment lines inside it are skipped, and a line at
    column zero ends it. `problem` is `"malformed"` for a `routing:` line
    carrying an inline value, since only a nested block is read, and
    `"misplaced"` for a lone `routing:` header indented under another key,
    which is ignored rather than half-read.
    """
    lines = text.split("\n")
    misplaced = False
    for index, raw in enumerate(lines):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        match = _ROUTING_HEAD.match(raw.rstrip())
        if not match:
            if _indent(raw) > 0 and raw.strip() == "routing:":
                misplaced = True
            continue
        if _strip_comment(match.group(1) or "").strip():
            return None, "malformed"
        block = []
        for follow in lines[index + 1:]:
            if not follow.strip() or follow.lstrip().startswith("#"):
                continue
            if _indent(follow) == 0:
                break
            block.append(follow)
        return block, None
    return None, "misplaced" if misplaced else None


def _items(value):
    """The list a `routing:` field carries: an inline `[a, b]` value or a
    bare comma-separated one. Raises ValueError on an unclosed or stray
    bracket, which the caller reads as a malformed block."""
    value = value.strip()
    if value.startswith("["):
        if not value.endswith("]"):
            raise ValueError("unclosed list")
        return list(vaultlib._split_inline_list(value[1:-1]))
    if "[" in value or "]" in value:
        raise ValueError("stray bracket")
    return [vaultlib._scalar(part) for part in value.split(",") if part.strip()]


def _block_values(block):
    """`{field: [names]}` from the lines of a `routing:` block. Raises
    ValueError on an unknown or repeated field, an unparseable line, or a
    list item outside a field."""
    values = {}
    current = None
    for raw in block:
        line = raw.strip()
        item = _ITEM.match(line)
        if item:
            if current is None:
                raise ValueError("item outside a field")
            name = _strip_comment(item.group(1) or "").strip()
            if not name:
                raise ValueError("empty item")
            values[current].append(vaultlib._scalar(name))
            continue
        pair = _PAIR.match(line)
        if not pair:
            raise ValueError("unparseable line")
        key = pair.group(1)
        if key not in ("order", "enabled"):
            raise ValueError(f"unknown field {key}")
        if key in values:
            raise ValueError(f"repeated field {key}")
        value = _strip_comment(pair.group(2) or "").strip()
        values[key] = _items(value) if value else []
        current = key
    return values


def _known_families(names, field, warnings):
    """The known families of `names`, in the order given, each unknown name
    named in a warning. A repeated name keeps its first position."""
    known = []
    for name in names:
        family = str(name).strip().lower()
        if family in FAMILIES:
            if family not in known:
                known.append(family)
        else:
            warnings.append(
                f"routing: unknown family '{name}' in the {field} of "
                f"models.yaml skipped")
    return known


def parse_routing(text):
    """Parse a `.compass/meta/models.yaml` text into `(policy, warnings)`.

    See the module docstring for the `routing:` shape and the fallbacks. A
    malformed block yields the shipped policy and exactly one warning. Never
    raises, whatever the text holds.
    """
    if not isinstance(text, str):
        return shipped_policy(), list()
    block, problem = _routing_block(text)
    if problem == "malformed":
        return shipped_policy(), [_MALFORMED]
    if problem == "misplaced":
        return shipped_policy(), [_MISPLACED]
    if block is None:
        return shipped_policy(), list()
    try:
        values = _block_values(block)
    except (ValueError, TypeError):
        return shipped_policy(), [_MALFORMED]
    if not values:
        return shipped_policy(), list()

    warnings = []
    if "order" in values:
        order = _known_families(values["order"], "order", warnings)
        if not order:
            warnings.append(
                "routing: the order in models.yaml names no family this "
                "build knows, so the shipped order applies")
            order = list(SHIPPED_ORDER)
    else:
        order = list(SHIPPED_ORDER)

    if "enabled" in values:
        enabled = _known_families(values["enabled"], "enabled", warnings)
    else:
        enabled = list(SHIPPED_ENABLED)
    if not enabled:
        warnings.append(
            "routing: no family is enabled in models.yaml, so only claude "
            "is; a broken policy degrades to today rather than to nothing")
        enabled = ["claude"]
    for family in [name for name in enabled if name not in order]:
        warnings.append(
            f"routing: enabled family '{family}' is not in the order; skipped")
    enabled = [family for family in enabled if family in order]
    if not enabled:
        warnings.append(
            "routing: no enabled family is in the order, so only claude is")
        enabled = ["claude"]
        if "claude" not in order:
            order.append("claude")
            warnings.append(
                "routing: claude is appended last to the order as the "
                "fallback family")
    enabled = [family for family in order if family in enabled]
    return {"order": order, "enabled": enabled, "source": "project"}, warnings


def load_policy(vault_root=None, text=None):
    """The project's routing policy and warnings.

    Reads `.compass/meta/models.yaml` unless `vault_root` names a project or
    `text` carries the file's content. No vault and no file yield the
    shipped policy with no warnings; an unreadable file yields the shipped
    policy with a warning. Never raises.
    """
    if text is not None:
        return parse_routing(text)
    try:
        root = Path(vault_root) if vault_root else vaultlib.find_vault_root()
    except Exception:
        return shipped_policy(), list()
    path = root / "meta" / "models.yaml"
    if not path.is_file():
        return shipped_policy(), list()
    try:
        text = vaultlib.read_vault_text(path)
    except Exception as exc:
        return shipped_policy(), [
            f"models.yaml unreadable ({exc}); the shipped routing policy "
            f"applies"]
    return parse_routing(text)


def dsh_harness_entry():
    """The dsh harness entry script under `hostlib.dsh_home()`, whether or
    not this machine holds it."""
    return hostlib.dsh_home() / DSH_HARNESS_ENTRY


def _found(finder, name):
    """Whether `finder` finds `name`, a broken finder reading as absent."""
    try:
        return finder(name) is not None
    except Exception:
        return False


def _harness_entry_if_present():
    """The harness entry script when it exists, else None."""
    try:
        entry = dsh_harness_entry()
        return entry if entry.is_file() else None
    except Exception:
        return None


def launch_command(family, which=None):
    """The argv prefix that launches `family` on this machine, or None when
    the family cannot run here.

    DeepSeek is present when `dsh` is on `PATH` (`["dsh"]`), or when `node`
    is on `PATH` and the harness entry script exists under the harness home
    (`["node", "<entry script>"]`). Every other family is present when its
    CLI is on `PATH` (`["<cli>"]`)."""
    finder = which or shutil.which
    if family == "deepseek":
        if _found(finder, "dsh"):
            return ["dsh"]
        entry = _harness_entry_if_present()
        if entry is not None and _found(finder, "node"):
            return ["node", str(entry)]
        return None
    command = FAMILY_CLI.get(family)
    if not command:
        return None
    return [command] if _found(finder, command) else None


def cli_path(family, which=None):
    """The path of the executable that launches the family, or None when the
    family names no CLI or cannot run here."""
    command = launch_command(family, which)
    if not command:
        return None
    try:
        return (which or shutil.which)(command[0])
    except Exception:
        return None


def _missing_for_deepseek(which=None):
    """What this machine lacks for an absent DeepSeek: the binary, the
    harness entry script, or the `node` that runs it."""
    finder = which or shutil.which
    missing = []
    if not _found(finder, "dsh"):
        missing.append("'dsh' on PATH")
    entry = _harness_entry_if_present()
    if entry is None:
        try:
            missing.append(f"the harness entry script at {dsh_harness_entry()}")
        except Exception:
            missing.append("the harness entry script")
    if not _found(finder, "node"):
        missing.append("'node' on PATH")
    return missing


def _english(items):
    """`items` joined the way a sentence joins them."""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _absent_warning(family, which=None):
    """The warning naming what is missing for an enabled, absent family."""
    if family != "deepseek":
        return (
            f"{family} is enabled but "
            f"'{FAMILY_CLI.get(family, 'its CLI')}' is not on PATH; it is "
            f"left out of this machine's choice")
    missing = _missing_for_deepseek(which)
    if not missing:
        missing = ["its command"]
    verb = "is" if len(missing) == 1 else "are"
    return (
        f"deepseek is enabled but {_english(missing)} {verb} missing; it is "
        f"left out of this machine's choice")


def _need(family):
    """What a family needs to run here, for the printed reason."""
    if family == "deepseek":
        try:
            entry = dsh_harness_entry()
        except Exception:
            entry = DSH_HARNESS_ENTRY
        return ("dsh on PATH, or node on PATH with the harness entry script "
                f"at {entry}")
    return FAMILY_CLI.get(family, "its CLI")


def cleared(family):
    """Whether `family` may run a task that writes, per the shipped
    clearance table. A family this build does not know, or a value no table
    key can name, is not cleared."""
    try:
        entry = CLEARANCE.get(family)
    except TypeError:
        return False
    return bool(entry and entry[0])


def clearance_reason(family):
    """The one-line reason `family` is cleared or not. A family this build
    does not know reads as uncleared, never as an absent reason."""
    try:
        entry = CLEARANCE.get(family)
    except TypeError:
        entry = None
    if entry is None:
        return ("this build ships no clearance for it, so it is not cleared "
                "for a task that writes")
    return entry[1]


# The event fields a guard may use to tell a work agent's tool call from the
# main agent's. The guard judges no call that carries neither.
PROBE_IDENTITY_FIELDS = ("agent_id", "agent_type")


def probe_verdict(family, event, guard_ran, denied):
    """The evidence a hook probe yields, as a dict.

    Keys: `family`, `event` (the hook event name), `identity` (the event
    carries `agent_id` or `agent_type`), `guard_ran`, `denied` (a delete
    under `.compass/` was refused), `cleared` and a one-line `reason`. A
    family is cleared only when the guard ran, the event named an agent, and
    the delete was denied. Never raises, whatever it is handed.
    """
    record = event if isinstance(event, dict) else {}
    identity = any(record.get(field) for field in PROBE_IDENTITY_FIELDS)
    ran = bool(guard_ran)
    blocked = bool(denied)
    known = isinstance(family, str) and family in FAMILIES
    if not known:
        reason = ("this build knows no such model family, so the evidence "
                  "cannot clear anything")
    elif not ran:
        reason = ("the compass guard command did not run, so the delete was "
                  "not judged")
    elif not identity:
        reason = ("the PreToolUse event carries no agent_id or agent_type, so "
                  "the guard allows the call")
    elif not blocked:
        reason = ("the PreToolUse event carries an agent identity but the "
                  "guard did not deny the delete")
    else:
        reason = ("the PreToolUse event carries an agent identity and the "
                  "guard denied the delete")
    requested = record.get("hook_event_name")
    return {
        "family": family,
        "event": requested if isinstance(requested, str) and requested
        else "PreToolUse",
        "identity": identity,
        "guard_ran": ran,
        "denied": blocked,
        "cleared": bool(known and ran and identity and blocked),
        "reason": reason,
    }


def clearance_rows(policy=None, which=None):
    """One row per family in `policy`'s cost order, cheapest first.

    Keys: `family`, `cli` (the executable path, or None when the family
    cannot run here), `enabled` (the project enables it), `cleared` and
    `reason`. Read-only and never raises, whatever policy or finder it is
    handed.
    """
    try:
        order, enabled = _normalized(policy)
    except Exception:
        order, enabled = list(SHIPPED_ORDER), list(SHIPPED_ENABLED)
    rows = []
    for family in order:
        try:
            cli = cli_path(family, which=which)
        except Exception:
            cli = None
        rows.append({
            "family": family,
            "cli": cli,
            "enabled": family in enabled,
            "cleared": cleared(family),
            "reason": clearance_reason(family),
        })
    return rows


def _normalized(policy):
    """`(order, enabled)` from a policy of any shape.

    A missing or wrongly shaped field falls back to the shipped policy, an
    order keeps only family names this build knows, and an enabled set keeps
    only families the order names. A policy that leaves nothing enabled
    falls back to Claude alone, as a parsed empty enabled set does.
    """
    policy = policy if isinstance(policy, dict) else {}
    order = policy.get("order")
    if not isinstance(order, (list, tuple)):
        order = SHIPPED_ORDER
    order = [family for family in order if family in FAMILIES]
    if not order:
        order = list(SHIPPED_ORDER)
    names = policy.get("enabled")
    if not isinstance(names, (list, tuple, set, frozenset)):
        names = SHIPPED_ENABLED
    enabled = [family for family in order if family in names]
    if not enabled:
        enabled = ["claude"] if "claude" in order else [order[0]]
    return order, enabled


def available_families(policy, which=None, warnings=None):
    """The enabled families that can run on this machine, cheapest first. An
    enabled family that is absent is left out and named in `warnings` when a
    list is given."""
    order, enabled = _normalized(policy)
    present = []
    for family in order:
        if family not in enabled:
            continue
        if launch_command(family, which) is None:
            if warnings is not None:
                warnings.append(_absent_warning(family, which))
            continue
        present.append(family)
    return present


def climb_ceiling(letter):
    """How many families past the start a task of this size may reach: XS and
    S none, M one, L two. An absent or unknown letter reads as medium."""
    key = letter.strip().upper() if isinstance(letter, str) else ""
    return CLIMB_CEILING.get(key, CLIMB_CEILING[MEDIUM_LETTER])


def resolve_model(agent, family, config=None, environ=None, warnings=None):
    """`(model, host)`: the model the model policy resolves for `agent` on
    `family`'s host. A host the policy table does not name resolves to
    `inherit`, the CLI's own default."""
    host = FAMILY_HOST.get(family, modelslib.DEFAULT_HOST)
    name = agent if isinstance(agent, str) else ""
    model, _effort, _source = modelslib.resolve(
        name, config=config, environ=environ, host=host, warnings=warnings)
    return model, host


def _reason(task, letter, letter_source, enabled, walk):
    """The one-sentence reason the printed choice carries: what the size
    letter allows, where the task starts, and what happens when an attempt
    is spent. `walk` is the families the ceiling allows, so its tail is
    exactly what a spent attempt may climb to."""
    if not walk:
        needs = ", ".join(
            f"{family} needs {_need(family)}" for family in enabled)
        return (
            f"no enabled family's command is present on this machine "
            f"({needs}), so nothing can run this task.")
    if letter_source:
        sized = f"{task} is sized {letter} ({letter_source})"
    else:
        sized = (
            f"no plan names this task's size and none was given, so {task} "
            f"is treated as {letter}")
    start = walk[0]
    head = (
        f"{sized}, so it starts on {start}, the cheapest enabled family "
        f"present here")
    climb = walk[1:]
    if climb:
        word = _COUNT_WORDS.get(len(climb), str(len(climb)))
        families = "family" if len(climb) == 1 else "families"
        return f"{head}, and may climb {word} {families} to {' then '.join(climb)}."
    if climb_ceiling(letter) == 0:
        return (
            f"{head}; a {_SIZE_WORDS[letter]} task may not leave it, so a "
            f"spent attempt goes to you.")
    return (
        f"{head}; no other enabled family is present here, so a spent "
        f"attempt goes to you.")


def choose(agent, task, letter, policy=None, config=None, environ=None,
           which=None, letter_source=None, warnings=None):
    """The route for one task, as a dict.

    Keys: `agent`, `task`, `letter` (the size used), `ceiling` (families the
    task may climb), `enabled` (enabled families present on this machine,
    cheapest first), `walk` (the families the task may reach, capped by the
    ceiling), `family` (the start, or None when nothing is present), `host`,
    `model`, and `reason`. An unknown size reads as medium with a warning.
    Never raises.
    """
    warnings = warnings if warnings is not None else []
    _order, enabled = _normalized(policy)
    present = available_families(policy, which=which, warnings=warnings)

    key = letter.strip().upper() if isinstance(letter, str) else ""
    if key not in CLIMB_CEILING:
        if key:
            warnings.append(
                f"size '{letter}' is not XS, S, M or L; treating it as medium")
        key = MEDIUM_LETTER
    walk = present[:CLIMB_CEILING[key] + 1]
    start = walk[0] if walk else None
    model, host = None, None
    if start is not None:
        model, host = resolve_model(
            agent, start, config=config, environ=environ, warnings=warnings)
    return {
        "agent": agent,
        "task": task,
        "letter": key,
        "ceiling": CLIMB_CEILING[key],
        "enabled": present,
        "walk": walk,
        "family": start,
        "host": host,
        "model": model,
        "reason": _reason(task, key, letter_source, enabled, walk),
    }
