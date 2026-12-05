"""Routing policy: the cost order, the enabled set, the CLI and model-policy
host per model family, the per-task climb ceiling, and the reason a family
was chosen.

The shipped order is DeepSeek, then Kimi, then ChatGPT, then Claude, cheapest
first. The shipped enabled set is DeepSeek and Claude: Kimi and ChatGPT are
named in the order but switched off until each CLI carries a Compass
automatic step, so a family is a name in the order, not a promise to run
work there. A project changes either list by writing a `routing:` block in
`.compass/meta/models.yaml`, so the default the project ships is data one
line can change:

    routing:
      order: [deepseek, kimi, chatgpt, claude]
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
family this machine cannot run. Only the model policy's own table names a
model: `resolve_model` calls the same resolver that names every agent's
model today, on the host the family stands for, and a family the table does
not name resolves to `inherit`, the CLI's own default.

Nothing here asks a question or raises. A malformed `routing:` block falls
back to the shipped policy with one warning, an unknown family name in the
order or the enabled set is skipped with a warning naming it, and an empty
enabled set resolves to Claude alone, so a broken policy degrades to today
rather than to nothing.
"""

import re
import shutil
from pathlib import Path

import modelslib
import vaultlib

# Every model family this build knows. The shipped order below is the
# shipped sequence of them, cheapest first.
FAMILIES = frozenset({"deepseek", "kimi", "chatgpt", "claude"})

# The shipped cost order, cheapest first, and the shipped enabled set.
SHIPPED_ORDER = ("deepseek", "kimi", "chatgpt", "claude")
SHIPPED_ENABLED = ("deepseek", "claude")

# The CLI that runs a family, and the model-policy host that family stands
# for. A host absent from `modelslib.HOST_CATALOGS` resolves every tier to
# `inherit`, which is the CLI's own default model.
FAMILY_CLI = {
    "deepseek": "dsh",
    "kimi": "kimi",
    "chatgpt": "codex",
    "claude": "claude",
}
FAMILY_HOST = {
    "deepseek": "dsh",
    "kimi": "kimi-code",
    "chatgpt": "codex",
    "claude": "claude-code",
}

# How many families past the start a task of each size may reach. The size
# letter caps the walk; it never moves the start.
CLIMB_CEILING = {"XS": 0, "S": 0, "M": 1, "L": 2}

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


def cli_path(family, which=None):
    """The path of the family's CLI, or None when the family names no CLI or
    the CLI is not on `PATH`."""
    command = FAMILY_CLI.get(family)
    if not command:
        return None
    finder = which or shutil.which
    try:
        return finder(command)
    except Exception:
        return None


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
    """The enabled families whose CLI is on `PATH`, cheapest first. An
    enabled family that is absent is left out and named in `warnings` when a
    list is given."""
    order, enabled = _normalized(policy)
    present = []
    for family in order:
        if family not in enabled:
            continue
        if cli_path(family, which) is None:
            if warnings is not None:
                warnings.append(
                    f"{family} is enabled but '{FAMILY_CLI.get(family, 'its CLI')}' "
                    f"is not on PATH; it is left out of this machine's choice")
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
            f"{family} needs {FAMILY_CLI.get(family, 'its CLI')}"
            for family in enabled)
        return (
            f"no enabled family's command is on PATH on this machine "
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