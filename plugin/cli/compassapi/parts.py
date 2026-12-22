"""Compass parts: label each piece of context text as Compass text, work inside Compass's agents, or everything else.

A reader of Claude Code session files hands this module one `Item` per piece of
text that sat in a request's context. `label(item)` returns a `Label` of the
item's group and its part name, or `None` for text the model never saw.

The groups are `GROUP_COMPASS` ("Compass text": the rules, skills, agents,
hook text and command output Compass ships), `GROUP_AGENTS` ("work inside
Compass's agents": what the shipped agents and the lesson-capture worker read
and write besides their shipped text) and `GROUP_OTHER` ("everything else").
A part is one shipped thing: `skill build`, `agent builder`, `rule
compass-pipeline`, `hook conventions`, `command review`. A name outside the
shipped list gets the part `OWN` ("your own"). Text with no name gets a part
for its kind: `TOOL_RESULTS`, `FILE_READS`, `YOUR_MESSAGES`, `MODEL_OUTPUT`,
`MODEL_THINKING`, `TOOL_CALLS`, `MEDIA`, `AGENT_MESSAGES` (task notifications
and messages from other agents or sessions, which arrive as turns of the
conversation but are not the person's words), and for the text Claude Code
supplies `SYSTEM_PROMPT`, `TOOL_DEFINITIONS` and `NOTICES`. `OTHER` holds text
of no known kind.

The kinds of `Item`, each with the fields `name` and `chars`:

- `rule_file`: name is the file path; `how` is `instructions` or `nested_memory`.
  Compass text when the file sits in a `.claude/rules/` folder under a shipped name.
- `skill_list_line`: name is the skill; one line of the skill list.
- `skill_body`: name is the skill; `how` is `skill_call`, `command`,
  `invoked_skills` or `preload`.
- `agent_list_line`: name is the agent type; one line of the agent list.
- `agent_prompt`: name is the agent type; `how` is `body` (the shipped body) or
  `rest` (the part of the prompt Claude Code wrote). `split_agent_prompt` cuts a
  prompt into these.
- `hook_text`: name is the first line of text a hook added to the context.
  `hook_success` records are never labelled: the model never sees them.
- `command_output`: name is the command line of the shell call; `how` is the
  name of the shell tool (`Bash`, `PowerShell`). The label depends on the
  command line alone. Compass text when the command runs `cli/compass <name>`
  or `compass <name>` with a listed name.
- `other`: any other text; `how` is `host` for text Claude Code supplies. Its
  `name` is the kind of text: `tool result`, `file read`, `message`, `command`,
  `text`, `response`, `compaction summary`, `thinking`, `tool call`, `media`,
  `system prompt`, `tool definitions`, `agent message`, `system message` (a
  notice written into the conversation, with `how` of `host`), the type of an
  attachment, or the remainder of a host attachment (`instructions`,
  `listing`, `invoked skills`).

A name of kind `other` may carry a detail after a colon: `tool call:NAME`,
`tool result:NAME`, `file read:NAME` and `tool definitions:NAME` hold the tool's
name, `listing:KIND` and `agent message:KIND` the kind of the attachment the text
came from. The detail serves a caller that names the text itself; `label` gives
the item the part of its name without the detail.

`Item.agent` is the agent type of the session the item came from ("" for a main
session). An unlabelled item in a session of a shipped agent type, or of the
lesson-capture worker (`CAPTURE_WORKER`), is `GROUP_AGENTS` work, unless its
`how` is `host` or it is the `rest` of an agent prompt.

A general-purpose agent is a subagent of Claude Code's own type, which Compass
or anyone can start. A `Link` ties one to the shipped skill or agent behind the
call that started it, and `label(item, manifest, link)` then gives every item
of the agent's session that is not Compass text the part of the link: for a
certain link (`exact`) the part "general-purpose agents started by skill NAME"
or "... by agent NAME" in `GROUP_AGENTS`; for an upper bound the part
"general-purpose agents started under skill NAME (upper bound)" in
`GROUP_OTHER`. Compass text inside the agent keeps its own part. A link is made
only from a shipped name (`link_to`), so no name a person chose reaches a part.

The shipped names live in `parts.json` beside this file: every skill folder,
every agent with the skills it preloads and the character count of its body,
every rule file, every command of the CLI and every slash command file
(`slash_commands`). `manifest_from_plugin` builds that list from
the `plugin/` folder, `check_manifest` reports where it differs from the files,
and `write_manifest` saves it:

    compass code -c "from compassapi import parts; parts.write_manifest(parts.manifest_from_plugin('plugin'))"
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple, Union

GROUP_COMPASS = "Compass text"
GROUP_AGENTS = "work inside Compass's agents"
GROUP_OTHER = "everything else"
OWN = "your own"
OTHER = "other"
TOOL_RESULTS = "tool results"
FILE_READS = "file reads"
YOUR_MESSAGES = "your messages"
AGENT_MESSAGES = "task and agent messages"
MODEL_OUTPUT = "the model's own output"
MODEL_THINKING = "the model's thinking"
TOOL_CALLS = "tool calls"
MEDIA = "images and files"
SYSTEM_PROMPT = "Claude Code's system prompt"
TOOL_DEFINITIONS = "tool definitions"
NOTICES = "Claude Code notices"
CAPTURE_WORKER = "capture-worker"
GENERAL_PURPOSE = "general-purpose"
UPPER_BOUND = " (upper bound)"
_LINK_HEAD = GENERAL_PURPOSE + " agents started"
PREFIX = "compass:"
MANIFEST_PATH = Path(__file__).with_name("parts.json")

Manifest = Dict[str, Any]

_HOOK_MARKERS = (
    ("Compass conventions for", "conventions"),
    ("Compass session state", "session state"),
    ("Capture opportunity", "capture"),
    ("The detached capture worker for", "capture"),
)
_WORD = re.compile(
    r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|[^\s;|&"'])+|&&|\|\||[;|&\n]""")
_OPERATORS = {"&&", "||", ";", "|", "&", "\n"}
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PYTHON_WORD = re.compile(r"^(?:python[0-9.]*|py)(?:\.exe)?$")
_FLAGS_WITH_VALUE = {"-X", "-W", "-Q"}
_SHELL_WORDS = {"if", "then", "else", "elif", "do", "while", "until"}
_WRAPPER_WORDS = {"nohup", "time", "exec", "sudo", "command", "env", "timeout"}
_DURATION = re.compile(r"^[0-9.]+[smhd]?$")
_HEREDOC = re.compile(r"^<<-?(\w*)$")
_CLI_WORD = re.compile(r"^(?:(?:.*/)?cli/)?compass(?:\.cmd)?$")
_REDIRECT = re.compile(r"^(?:\d*>>?|\d*<|&>>?)")

_cache = {}  # type: Dict[str, Tuple[Tuple[int, int], Manifest]]


@dataclass(frozen=True)
class Item:
    """One piece of context text: its `kind`, `name`, size in `chars`, how it
    arrived (`how`) and the agent type of its session (`agent`)."""

    kind: str
    name: str
    chars: int
    how: str = ""
    agent: str = ""


class Label(NamedTuple):
    """The group and the part of one labelled item."""

    group: str
    part: str


class Link(NamedTuple):
    """The shipped skill or agent behind the call that started a
    general-purpose agent: `kind` is `skill` or `agent`, `name` the bare
    shipped name, `exact` whether the link is certain."""

    kind: str
    name: str
    exact: bool


# ----- the shipped list

def load_manifest(path: Optional[Union[str, Path]] = None) -> Manifest:
    """The list of Compass's own names read from `parts.json` (or `path`).
    The result is shared between calls and must not be changed."""
    target = Path(path) if path is not None else MANIFEST_PATH
    info = target.stat()
    stamp = (info.st_mtime_ns, info.st_size)
    cached = _cache.get(str(target))
    if cached is not None and cached[0] == stamp:
        return cached[1]
    manifest = json.loads(target.read_text(encoding="utf-8"))
    _cache[str(target)] = (stamp, manifest)
    return manifest


def write_manifest(manifest: Manifest,
                   path: Optional[Union[str, Path]] = None) -> Path:
    """Write the list as sorted, indented JSON to `parts.json` (or `path`)
    and return the path written."""
    target = Path(path) if path is not None else MANIFEST_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    target.write_bytes(text.encode("utf-8"))
    return target


def manifest_from_plugin(plugin_dir: Union[str, Path],
                         commands: Optional[Iterable[str]] = None) -> Manifest:
    """The list of names the `plugin/` folder ships: each skill folder holding
    a `SKILL.md`, each agent of `templates/agents` with the skills it preloads
    and the character count of its body, each file of `templates/rules`, each
    command (`maincli.COMMAND_SPECS` unless `commands` is given) and each slash
    command file of `templates/commands`."""
    root = Path(plugin_dir)
    skills_dir = root / "skills"
    skills = sorted(path.name for path in skills_dir.iterdir()
                    if (path / "SKILL.md").is_file()) \
        if skills_dir.is_dir() else []
    agents = {}  # type: Dict[str, Any]
    agents_dir = root / "templates" / "agents"
    if agents_dir.is_dir():
        for path in sorted(agents_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8-sig")
            agents[path.stem] = {"skills": _preloaded(text),
                                 "body_chars": len(_body(text))}
    rules_dir = root / "templates" / "rules"
    rules = sorted(path.name for path in rules_dir.glob("*.md")) \
        if rules_dir.is_dir() else []
    slash_dir = root / "templates" / "commands"
    slash_commands = sorted(path.name for path in slash_dir.glob("*.md")) \
        if slash_dir.is_dir() else []
    if commands is None:
        import maincli
        commands = [name for name, _ in maincli.COMMAND_SPECS]
    return {"skills": skills, "agents": agents, "rules": rules,
            "commands": sorted(commands), "slash_commands": slash_commands}


def check_manifest(manifest: Manifest, plugin_dir: Union[str, Path],
                   commands: Optional[Iterable[str]] = None) -> List[str]:
    """One line per difference between `manifest` and the files of
    `plugin_dir`: a name that ships and is not listed, a name listed that no
    longer ships, an agent body of another size, an agent that preloads other
    skills. An empty list means the list matches the files."""
    shipped = manifest_from_plugin(plugin_dir, commands)
    problems = []  # type: List[str]
    for key, noun in (("skills", "skill"), ("agents", "agent"),
                      ("rules", "rule"), ("commands", "command"),
                      ("slash_commands", "slash command")):
        listed = set(manifest.get(key, ()))
        found = set(shipped[key])
        for name in sorted(found - listed):
            problems.append("%s %s ships but is not in parts.json"
                            % (noun, name))
        for name in sorted(listed - found):
            problems.append("%s %s is listed in parts.json but no longer ships"
                            % (noun, name))
    for name in sorted(set(manifest.get("agents", {})) & set(shipped["agents"])):
        listed_agent = manifest["agents"][name]
        found_agent = shipped["agents"][name]
        if listed_agent.get("body_chars") != found_agent["body_chars"]:
            problems.append(
                "agent %s body is %d characters but parts.json lists %s"
                % (name, found_agent["body_chars"],
                   listed_agent.get("body_chars")))
        if listed_agent.get("skills") != found_agent["skills"]:
            problems.append(
                "agent %s preloads %s but parts.json lists %s"
                % (name, _joined(found_agent["skills"]),
                   _joined(listed_agent.get("skills") or [])))
    return problems


def agent_skills(agent_type: str,
                 manifest: Optional[Manifest] = None) -> List[str]:
    """The skills a shipped agent preloads; an empty list for any other type."""
    entry = _agents(manifest).get(_bare(agent_type))
    return list(entry.get("skills", ())) if entry else []


def agent_body_chars(agent_type: str,
                     manifest: Optional[Manifest] = None) -> int:
    """The character count of a shipped agent's body; 0 for any other type."""
    entry = _agents(manifest).get(_bare(agent_type))
    return int(entry.get("body_chars", 0)) if entry else 0


# ----- labelling

def label(item: Item, manifest: Optional[Manifest] = None,
          link: Optional[Link] = None) -> Optional[Label]:
    """The `Label` of an item, or `None` for a `hook_success` item, whose text
    the model never sees. `manifest` replaces the shipped list. With a `link`,
    an item that is not Compass text takes the part of the link."""
    if item.kind == "hook_success":
        return None
    listed = manifest if manifest is not None else load_manifest()
    found = _own_label(item, listed)
    if link is not None and found.group != GROUP_COMPASS:
        return link_label(link)
    return found


def shipped_skill(name: str, manifest: Optional[Manifest] = None) -> Optional[str]:
    """The bare name of a shipped skill, given with or without the `compass:`
    prefix or a leading slash; `None` for any other name."""
    listed = manifest if manifest is not None else load_manifest()
    bare = _bare(name)
    return bare if bare and bare in listed.get("skills", ()) else None


def shipped_agent(name: str, manifest: Optional[Manifest] = None) -> Optional[str]:
    """The bare name of a shipped agent or of the lesson-capture worker
    (`CAPTURE_WORKER`), given with or without the `compass:` prefix; `None` for
    any other name."""
    listed = manifest if manifest is not None else load_manifest()
    return _bare(name) if _is_compass_agent(name, listed) else None


def link_to(kind: str, name: str, exact: bool,
            manifest: Optional[Manifest] = None) -> Optional[Link]:
    """A `Link` to the shipped skill (`kind` is `skill`) or agent (`agent`)
    called `name`, or `None` when `kind` is neither or the name is not
    shipped."""
    if kind == "skill":
        found = shipped_skill(name, manifest)
    elif kind == "agent":
        found = shipped_agent(name, manifest)
    else:
        found = None
    return Link(kind, found, bool(exact)) if found else None


def link_label(link: Link) -> Label:
    """The part a link names: `general-purpose agents started by skill NAME`
    (or `agent NAME`) in `GROUP_AGENTS` for a certain link, and
    `general-purpose agents started under skill NAME (upper bound)` in
    `GROUP_OTHER` for one that is not."""
    if link.exact:
        return Label(GROUP_AGENTS, "%s by %s %s"
                     % (_LINK_HEAD, link.kind, link.name))
    return Label(GROUP_OTHER, "%s under %s %s%s"
                 % (_LINK_HEAD, link.kind, link.name, UPPER_BOUND))


def is_upper_bound(part: str) -> bool:
    """Whether a part name is the part of a link that is not certain."""
    return part.startswith(_LINK_HEAD) \
        and part.endswith(UPPER_BOUND)


def _own_label(item: Item, listed: Manifest) -> Label:
    handler = _HANDLERS.get(item.kind)
    if handler is not None:
        found = handler(item, listed)
        if found is not None:
            return found
    if item.kind in _NAMED_KINDS:
        return Label(GROUP_OTHER, OWN)
    if item.kind == "other":
        return _plain(item, listed)
    return _unnamed(item, listed)


def split_agent_prompt(agent_type: str, chars: int,
                       preloaded: Iterable[Tuple[str, int]] = (),
                       manifest: Optional[Manifest] = None) -> List[Item]:
    """Cut an agent's system prompt of `chars` characters into items: the
    shipped body (`how` is `body`), each preloaded skill as `(name, chars)` in
    `preloaded` (`how` is `preload`), and the rest (`how` is `rest`). Pieces of
    zero size are left out and the sizes add up to `chars`."""
    agent = _bare(agent_type)
    remaining = max(int(chars), 0)
    items = []  # type: List[Item]
    body = min(agent_body_chars(agent, manifest), remaining)
    if body > 0:
        items.append(Item("agent_prompt", agent, body, "body", agent))
        remaining -= body
    for name, size in preloaded:
        take = min(max(int(size), 0), remaining)
        if take > 0:
            items.append(Item("skill_body", name, take, "preload", agent))
            remaining -= take
    if remaining > 0:
        items.append(Item("agent_prompt", agent, remaining, "rest", agent))
    return items


# ----- helpers

def _agents(manifest: Optional[Manifest]) -> Dict[str, Any]:
    listed = manifest if manifest is not None else load_manifest()
    return listed.get("agents", {})


def _bare(name: str) -> str:
    text = name.strip().lstrip("/")
    if text.startswith(PREFIX):
        text = text[len(PREFIX):]
    return text.strip()


def _joined(names: Iterable[str]) -> str:
    names = list(names)
    return ", ".join(names) if names else "no skills"


def _body(text: str) -> str:
    lines = text.split("\n")
    if lines and lines[0].rstrip() == "---":
        for index in range(1, len(lines)):
            if lines[index].rstrip() == "---":
                return "\n".join(lines[index + 1:]).strip()
    return text.strip()


def _preloaded(text: str) -> List[str]:
    import vaultlib
    data, _ = vaultlib.parse_frontmatter_text(text)
    value = data.get("skills", "")
    names = value if isinstance(value, list) else str(value).split(",")
    return [name.strip() for name in names if name.strip()]


def _is_compass_agent(agent: str, manifest: Manifest) -> bool:
    bare = _bare(agent)
    return bool(bare) and (bare in manifest.get("agents", {})
                           or bare == CAPTURE_WORKER)


def _unnamed(item: Item, manifest: Manifest, part: str = OTHER) -> Label:
    if item.how != "host" and _is_compass_agent(item.agent, manifest):
        return Label(GROUP_AGENTS, part)
    return Label(GROUP_OTHER, part)


def _plain(item: Item, manifest: Manifest) -> Label:
    """The label of text with no Compass name, whose part is the kind of text
    the item's name gives. Host text of an unlisted name is a notice."""
    part = _PLAIN_PARTS.get(_strip_detail(item.name))
    if part is None:
        part = NOTICES if item.how == "host" else OTHER
    return _unnamed(item, manifest, part)


def _strip_detail(name: str) -> str:
    """`name` without the detail after its colon, for the names that carry one
    (`_DETAILED`); any other name is returned as it is."""
    head, colon, _ = name.partition(":")
    return head if colon and head in _DETAILED else name


def _skill(item: Item, manifest: Manifest) -> Optional[Label]:
    name = _bare(item.name)
    if name in manifest.get("skills", ()):
        return Label(GROUP_COMPASS, "skill " + name)
    return None


def _agent_line(item: Item, manifest: Manifest) -> Optional[Label]:
    name = _bare(item.name)
    if name in manifest.get("agents", {}):
        return Label(GROUP_COMPASS, "agent " + name)
    return None


def _agent_prompt(item: Item, manifest: Manifest) -> Optional[Label]:
    if item.how == "rest":
        return Label(GROUP_OTHER, SYSTEM_PROMPT)
    return _agent_line(item, manifest)


def _rule(item: Item, manifest: Manifest) -> Optional[Label]:
    path = "/" + item.name.replace("\\", "/")
    folder, _, name = path.rpartition("/")
    if folder.endswith("/.claude/rules") and name in manifest.get("rules", ()):
        stem = name[:-3] if name.endswith(".md") else name
        return Label(GROUP_COMPASS, "rule " + stem)
    return None


def _hook(item: Item, manifest: Manifest) -> Optional[Label]:
    first = item.name.lstrip()
    for marker, part in _HOOK_MARKERS:
        if first.startswith(marker):
            return Label(GROUP_COMPASS, "hook " + part)
    return None


def _command(item: Item, manifest: Manifest) -> Optional[Label]:
    name = compass_command(item.name)
    if name and name in manifest.get("commands", ()):
        return Label(GROUP_COMPASS, "command " + name)
    if name:
        return Label(GROUP_OTHER, OWN)
    return _unnamed(item, manifest, TOOL_RESULTS)


def compass_command(command_line: str) -> str:
    """The Compass command a Bash command line runs (`review` for `python
    .claude/cli/compass review x`), or an empty string when no part of the line
    runs the Compass CLI. A line runs it when a command of the line starts with
    `compass` or with a path ending in `cli/compass`, after any `NAME=value`
    words, shell keywords such as `then`, a wrapper such as `nohup` or
    `timeout 60`, and a leading `python`, `python3` or `py` with its flags.
    The lines of a here-document are text, never commands."""
    segment = []  # type: List[str]
    heredoc = ""
    after_newline = False
    words = _WORD.findall(command_line) + ["\n"]
    for index, word in enumerate(words):
        if heredoc:
            if word == heredoc and after_newline:
                heredoc = ""
            after_newline = word == "\n"
            continue
        if word in _OPERATORS:
            found = _segment_command(segment)
            if found:
                return found
            segment = []
            after_newline = word == "\n"
            continue
        word = word.replace('"', "").replace("'", "")
        marker = _HEREDOC.match(word)
        if marker:
            heredoc = marker.group(1) or (words[index + 1]
                                          if index + 1 < len(words) else "")
            after_newline = False
        segment.append(word)
    return ""


def _segment_command(words: List[str]) -> str:
    index = 0
    while index < len(words):
        word = words[index].lstrip("({$`!")
        if not word or _ENV_ASSIGNMENT.match(word) or word in _SHELL_WORDS:
            index += 1
        elif word in _WRAPPER_WORDS:
            index += 1
            if word == "timeout" and index < len(words) \
                    and _DURATION.match(words[index]):
                index += 1
        else:
            break
    if index >= len(words):
        return ""
    if _PYTHON_WORD.match(
            words[index].replace("\\", "/").rsplit("/", 1)[-1].lower()):
        index += 1
        while index < len(words) and words[index].startswith("-"):
            flag = words[index]
            index += 1
            if flag in ("-c", "-m"):
                return ""
            if flag in _FLAGS_WITH_VALUE:
                index += 1
    if index + 1 >= len(words):
        return ""
    if not _CLI_WORD.match(words[index].replace("\\", "/").lstrip("({$`")):
        return ""
    name = _first_argument(words[index + 1:]).strip("`)};")
    return "" if name.startswith("-") else name


def _first_argument(words: List[str]) -> str:
    """The first word that is not a redirection (`2>&1`, `>out`, `> out`), or
    an empty string when there is none."""
    index = 0
    while index < len(words):
        found = _REDIRECT.match(words[index])
        if not found:
            return words[index]
        index += 1 if len(words[index]) > found.end() else 2
    return ""


_HANDLERS = {
    "skill_list_line": _skill,
    "skill_body": _skill,
    "agent_list_line": _agent_line,
    "agent_prompt": _agent_prompt,
    "rule_file": _rule,
    "hook_text": _hook,
    "command_output": _command,
}
_PLAIN_PARTS = {
    "tool result": TOOL_RESULTS,
    "diagnostics": TOOL_RESULTS,
    "file read": FILE_READS,
    "file": FILE_READS,
    "edited_text_file": FILE_READS,
    "compact_file_reference": FILE_READS,
    "message": YOUR_MESSAGES,
    "command": YOUR_MESSAGES,
    "queued_command": YOUR_MESSAGES,
    "agent message": AGENT_MESSAGES,
    "system message": NOTICES,
    "text": MODEL_OUTPUT,
    "response": MODEL_OUTPUT,
    "compaction summary": MODEL_OUTPUT,
    "thinking": MODEL_THINKING,
    "tool call": TOOL_CALLS,
    "media": MEDIA,
    "system prompt": SYSTEM_PROMPT,
    "tool definitions": TOOL_DEFINITIONS,
}
# The names of kind `other` that may carry a detail after a colon.
_DETAILED = frozenset(("tool call", "tool result", "file read",
                       "tool definitions", "listing", "agent message"))
_NAMED_KINDS = {"skill_list_line", "skill_body", "agent_list_line",
                "agent_prompt", "rule_file", "hook_text"}
