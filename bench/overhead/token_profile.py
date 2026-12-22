"""Where a build's tokens go, read from its session transcripts.

`profile_project` reads every transcript Claude Code wrote for one project
under the sandbox config's `projects/` folder: the top-level sessions (setup,
build, capture workers) and the subagent sessions under `<session>/subagents/`.
It returns aggregates only: counts, model ids, tool names, skill names, agent
types, attachment kinds and Compass's own file names. No message text, project
path or session id reaches the result.

Reading. `compassapi.tokens.read_folder`, the reader of `compass usage tokens`,
reads the folder: it counts each response once across every file, with the
tokens of its last record that holds any, leaves out a record with no tokens or
no timestamp, and shares each request's tokens over the text of its context by
characters (cache reads over the old text, input and cache writes over the new;
a measured Compass command result keeps its measured tokens; a compaction
empties the context). A request of a session with no stored request shape keeps
its context under `sessions that could not be split`. A response's tokens are
its input, cache read and cache write tokens (its context) and its output
tokens; a weighted total uses the weights of records.py.

Sessions. A top-level session is `setup` when its first message runs
`/compass:setup` and it was typed no other message, `capture-worker` when its first message
starts the extract-lessons skill, and `build` otherwise; a subagent session is
`subagent:<agent type>`, except that a subagent session whose parent (the
`parentAgentId` of its `.meta.json`, matched exactly to another session's agent
id) is a `builder` session is `subagent:builder-review`.

Sources. `source` names each piece of text the reader meets: the request prefix
(`prefix:system prompt`, `prefix:tool <name>`), messages (`user:message`,
`user:slash command`, `user:task notification` for text another agent or
session wrote, `user:system reminder`, `user:meta` for a meta message,
`user:media`), replies (`assistant:text`, `assistant:thinking`), tool calls and
results (`tool result:<tool>`, followed for a file tool by the category of its
file), skill bodies (`skill body:<name>`, `skill body:preloaded` when no name is
known), `compaction summary` and attachments (`attachment:<kind>`). The output
tokens of a request are the source `output:<phase>`.

Phases. In a build or setup session the phase is the last skill the session
loaded when the request was made (a Skill call, a typed command, a preload, or a
Read of a skill's `SKILL.md` under `.claude/skills/`), `none` before the first;
in a subagent or capture-worker session it is the session kind. Every request's
weighted tokens also go to its phase.

Launches. For each `subagent:<type>` session kind the summary's `by_agent`
holds the session count, the mean and median weighted tokens per session, the
weighted tokens of every session (`session_weighted`) and the share of each
source family in the type's tokens.

Reconciliation. The reader compares the counted tokens of each top-level
session and its subagents with the `cost-state` total of each process run that
wrote one; the summary holds the number of runs compared and the largest gap.
`method` is the number of the reader's counting rules: two summaries are
comparable when it is the same.

    python token_profile.py PROJECT [--private-root DIR] [--json] [--by-agent [--plugin-root DIR]]
"""

import argparse
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

import launch
import records
import sessionslib
from compassapi import parts, tokens

CAPTURE_PROMPT = "Read the file .claude/skills/extract-lessons/SKILL.md"
# The kind of a subagent session whose parent is a builder session: the
# builder's own review of its diff.
BUILDER_REVIEW_KIND = "subagent:builder-review"
SETUP_COMMAND = "<command-name>/compass:setup</command-name>"
_SKILL_NAME = re.compile(r"[A-Za-z0-9:_\-.]+")
_VAULT_FOLDER = re.compile(r"(?:^|[\\/])\.compass[\\/]([^\\/]+)([\\/][^\\/]+)?")
_CLAUDE_FILE = re.compile(r"(?:^|[\\/])\.claude[\\/](.+)$")
_SAFE_PART = re.compile(r"[A-Za-z0-9_\-.]+")
_VAULT_ROOT_FILES = ("index.md", "active.md", "backlog.md", "vision.md")
# The sources of the kinds of text whose name alone gives them.
_TEXT_SOURCES = {
    "system prompt": "prefix:system prompt",
    "text": "assistant:text",
    "thinking": "assistant:thinking",
    "compaction summary": "compaction summary",
    "command": "user:slash command",
    "media": "user:media",
    "response": "output",
    "invoked skills": "attachment:invoked_skills",
}
# The sources of the turns of a conversation, by who wrote them.
_TURN_SOURCES = {
    "message": "user:message",
    "agent message": "user:task notification",
    "system message": "user:system reminder",
}
# The kinds of item that are one line or one text of an attachment.
_ITEM_ATTACHMENTS = {
    "skill_list_line": "skill_listing",
    "agent_list_line": "agent_listing_delta",
    "hook_text": "hook_additional_context",
}


def transcript_folder(project, private_root=None):
    """The folder of `project`'s transcripts in the sandbox config."""
    root = Path(private_root) if private_root is not None else launch.default_private_root()
    return root / "claude-config" / "projects" / launch.encode_cwd(os.path.abspath(project))


def _read_lines(path):
    """The JSON objects of a transcript, one per newline-terminated line: a
    Unicode line separator inside a record's text is part of the record."""
    records_ = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return records_
    for line in text.split("\n"):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            records_.append(item)
    return records_


def _skill(name):
    return name if isinstance(name, str) and _SKILL_NAME.fullmatch(name) else "unnamed"


def _path_source(path):
    """The category of a file path: a Compass vault folder, a file of the
    project's `.claude/` install, or the project's own files."""
    if not isinstance(path, str):
        return "project"
    vault = _VAULT_FOLDER.search(path)
    if vault:
        folder = vault.group(1)
        if folder in _VAULT_ROOT_FILES or (vault.group(2) is None and folder.endswith(".md")):
            return f".compass/{folder}" if folder in _VAULT_ROOT_FILES else ".compass/(file)"
        return f".compass/{folder}/" if _SAFE_PART.fullmatch(folder) else ".compass/(folder)/"
    install = _CLAUDE_FILE.search(path)
    if install:
        segments = re.split(r"[\\/]", install.group(1))
        if all(_SAFE_PART.fullmatch(segment) for segment in segments):
            return ".claude/" + "/".join(segments[:3])
        return ".claude/(file)"
    return "project"


def name_source(kind, name, how=""):
    """The source name of one piece of text, from the kind, name and `how` the
    reader gives a label function."""
    if kind == "agent_prompt":
        return "prefix:system prompt"
    if kind == "skill_body":
        if how == "invoked_skills":
            return "attachment:invoked_skills"
        return f"skill body:{_skill(name) if name else 'preloaded'}"
    if kind == "command_output":
        return f"tool result:{how}"
    if kind == "rule_file":
        return f"attachment:{how}"
    if kind in _ITEM_ATTACHMENTS:
        return f"attachment:{_ITEM_ATTACHMENTS[kind]}"
    head, _, detail = name.partition(":")
    if head in _TURN_SOURCES:
        if how == "meta" or detail == "meta":
            return "user:meta"
        return f"attachment:{detail}" if detail else _TURN_SOURCES[head]
    if head in ("tool call", "tool result", "file read"):
        tool = detail if _SKILL_NAME.fullmatch(detail) else "unknown"
        if head == "tool call":
            return f"tool call:{tool}"
        if tool in tokens._FILE_TOOLS:
            return f"tool result:{tool} {_path_source(how)}"
        return f"tool result:{tool}"
    if head == "tool definitions":
        return f"prefix:tool {detail if _SKILL_NAME.fullmatch(detail) else 'unnamed'}"
    if head == "listing":
        return f"attachment:{detail or 'unknown'}"
    return _TEXT_SOURCES.get(head) or f"attachment:{name}"


def _make_label(kind, name, how):
    """The label of one piece of text: its source as the part, the family of the
    source as the group."""
    found = name_source(kind, name, how)
    return parts.Label(group(found), found)


def _first_user_text(lines):
    for item in lines:
        if item.get("type") != "user":
            continue
        content = (item.get("message") or {}).get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "".join(block.get("text", "") for block in content if isinstance(block, dict))
    return ""


def _typed_messages(lines):
    """The number of user messages a person or the driver typed: not tool
    results, skill bodies, task notifications or reminders."""
    count = 0
    for item in lines:
        if item.get("type") != "user" or item.get("isMeta") is True or item.get("isCompactSummary"):
            continue
        content = (item.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        for block in blocks:
            if not isinstance(block, dict) or block.get("type") != "text":
                continue
            text = (block.get("text") or "").lstrip()
            if text and not text.startswith(("<task-notification>", "<system-reminder>")):
                count += 1
                break
    return count


def session_kind(lines):
    """`setup`, `capture-worker` or `build` for a top-level session's lines."""
    first = _first_user_text(lines).strip()
    if first.startswith(CAPTURE_PROMPT):
        return "capture-worker"
    if SETUP_COMMAND in first and _typed_messages(lines) <= 1:
        return "setup"
    return "build"


def _add(totals, key, kinds):
    entry = totals.setdefault(key, {"input": 0.0, "cache_read": 0.0, "cache_write": 0.0, "output": 0.0, "weighted": 0.0})
    for kind, value in kinds.items():
        entry[kind] += value


def _weight(model, kinds):
    read_weight = records.cache_read_weight(model)
    if read_weight is None:
        return 0.0
    return (
        kinds.get("input", 0.0)
        + records.OUTPUT_WEIGHT * kinds.get("output", 0.0)
        + read_weight * kinds.get("cache_read", 0.0)
        + records.CACHE_WRITE_WEIGHT * kinds.get("cache_write", 0.0)
    )


def _weigh_tokens(model, input_=0.0, cache_read=0.0, cache_write=0.0, output=0.0):
    """The tokens by kind, with their weighted total at `model`'s weights."""
    kinds = {"input": float(input_), "cache_read": float(cache_read),
             "cache_write": float(cache_write), "output": float(output)}
    kinds["weighted"] = _weight(model, kinds)
    return kinds


def weigh_request(request):
    """(model id, tokens by kind and weighted) of one request of a reading."""
    model = records._model_key(request.model)
    return model, _weigh_tokens(
        model, request.input_tokens, request.cache_read_tokens,
        request.cache_write_tokens + request.cache_write_1h_tokens, request.output_tokens,
    )


def _agent_meta(meta_path):
    """(agent type, parent agent id) of a subagent's `.meta.json`; the type is
    `unknown` and the parent `None` when the file is absent or unreadable."""
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "unknown", None
    if not isinstance(meta, dict):
        return "unknown", None
    agent = meta.get("agentType")
    parent = meta.get("parentAgentId")
    return (
        agent if isinstance(agent, str) and _SKILL_NAME.fullmatch(agent) else "unknown",
        parent if isinstance(parent, str) and parent else None,
    )


def _subagent_kinds(agent_paths):
    """{path: `subagent:<kind>`} for the subagent sessions of one top-level
    session. A session whose parent (by exact agent id) is a `builder` session
    is `subagent:builder-review`; every other session is `subagent:<agent type>`."""
    metas = {path: _agent_meta(path.with_name(path.stem + ".meta.json")) for path in agent_paths}
    types = {path.stem.removeprefix("agent-"): agent for path, (agent, _) in metas.items()}
    kinds = {}
    for path, (agent, parent) in metas.items():
        review = parent is not None and types.get(parent) == "builder"
        kinds[path] = BUILDER_REVIEW_KIND if review else f"subagent:{agent}"
    return kinds


def profile_folder(folder):
    """Aggregates over every session in a project's transcript `folder`.
    Raises ValueError when the folder holds no session."""
    folder = Path(folder)
    if not sessionslib.top_level_transcripts(folder):
        raise ValueError("the folder holds no session transcript")
    heard = []
    reading = tokens.read_folder(folder, label=_make_label, on_request=lambda request, shares: heard.append((request, shares)))
    sessions = {}
    for path in sessionslib.top_level_transcripts(folder):
        sessions[path] = _open_session(session_kind(_read_lines(path)))
        agent_paths = sessionslib.subagent_transcripts(path)
        kinds = _subagent_kinds(agent_paths)
        sessions.update((agent_path, _open_session(kinds[agent_path])) for agent_path in agent_paths)
    for request, shares in heard:
        _count(sessions[request.file], request, shares)
    return summarize(list(sessions.values()), reading.reconciliation)


def _open_session(kind):
    return {"kind": kind, "models": {}, "by_source": {}, "by_phase": {}}


def _count(session, request, shares):
    """Add one request and its shares to the aggregates of its session."""
    model, whole = weigh_request(request)
    phase = session["kind"]
    if phase in ("build", "setup"):
        phase = _skill(request.skill) if request.skill else "none"
    for label, (input_, _, cache_read, cache_write) in shares.items():
        if input_ or cache_read or cache_write:
            _add(session["by_source"], label.part, _weigh_tokens(model, input_, cache_read, cache_write))
    _add(session["by_source"], f"output:{phase}", _weigh_tokens(model, output=request.output_tokens))
    _add(session["by_phase"], phase, whole)
    _add(session["models"], model, whole)


def summarize(sessions, runs=()):
    """The summary of `sessions`; `runs` are the reconciliation rows of the
    reading they come from, one per process run that wrote a total, and
    `sessions_checked` counts the rows that report tokens."""
    by_kind, by_source, by_phase, models = {}, {}, {}, {}
    counts = {}
    launches = {}
    for session in sessions:
        counts[session["kind"]] = counts.get(session["kind"], 0) + 1
        if session["kind"].startswith("subagent:"):
            launches.setdefault(session["kind"], []).append(session)
        for model, kinds in session["models"].items():
            _add(models, model, kinds)
            _add(by_kind, session["kind"], kinds)
        for name, kinds in session["by_source"].items():
            _add(by_source, name, kinds)
        for phase, kinds in session["by_phase"].items():
            _add(by_phase, phase, kinds)
    weighted = sum(kinds["weighted"] for kinds in models.values())
    gaps = [abs(run["difference"]) / run["reported"] for run in runs if run["reported"]]
    return {
        "method": tokens.METHOD,
        "weighted": round(weighted, 1),
        "unpriced_models": _unpriced_models(models),
        "sessions": counts,
        "by_kind": _rounded(by_kind),
        "by_source": _rounded(by_source),
        "by_phase": _rounded(by_phase),
        "by_agent": _by_agent(launches),
        "models": _rounded(models),
        "reconciliation": {
            "sessions_checked": len(gaps),
            "largest_gap": round(max(gaps), 4) if gaps else None,
        },
    }


def _unpriced_models(models):
    """Sorted ids of the models that carry tokens and have no price. Such a
    model weighs 0.0, so its tokens are missing from every weighted figure."""
    return sorted(
        model for model, kinds in models.items()
        if records.cache_read_weight(model) is None
        and any(kinds.get(kind, 0.0) for kind in ("input", "cache_read", "cache_write", "output"))
    )


def unpriced_warning(summary):
    """One warning line naming every model with no price, or an empty string."""
    names = summary.get("unpriced_models") or []
    if not names:
        return ""
    return (
        f"Warning: no price for model {', '.join(names)}; its tokens weigh 0 here, "
        "so the weighted figures are understated."
        if len(names) == 1 else
        f"Warning: no price for models {', '.join(names)}; their tokens weigh 0 here, "
        "so the weighted figures are understated."
    )


def _by_agent(launches):
    """{`subagent:<type>`: {sessions, mean, median, session_weighted, families}}
    from the subagent sessions of each type; `families` is each source family's
    share of the type's weighted tokens."""
    table = {}
    for kind, sessions in sorted(launches.items()):
        weighted = [sum(kinds["weighted"] for kinds in session["models"].values()) for session in sessions]
        family_tokens = {}
        for session in sessions:
            for source, kinds in session["by_source"].items():
                family_tokens[group(source)] = family_tokens.get(group(source), 0.0) + kinds["weighted"]
        table[kind] = {
            "sessions": len(sessions),
            "mean": round(statistics.fmean(weighted), 1),
            "median": round(statistics.median(weighted), 1),
            "session_weighted": [round(value, 1) for value in weighted],
            "families": _shares(family_tokens),
        }
    return table


def _shares(amounts):
    """{name: share of the total}, empty when nothing was counted."""
    total = sum(amounts.values())
    if total <= 0:
        return {}
    return {name: round(value / total, 4) for name, value in amounts.items() if value > 0}


def _rounded(table):
    return {key: {kind: round(value, 1) for kind, value in kinds.items()} for key, kinds in table.items()}


def wait_until_quiet(folder, quiet_seconds=120, limit_seconds=900, clock=time.time, sleep=time.sleep):
    """Wait until no transcript under `folder` changed for `quiet_seconds`
    (capture workers a build started can outlive it), at most `limit_seconds`;
    True when the folder went quiet."""
    deadline = clock() + limit_seconds
    while True:
        newest = max((path.stat().st_mtime for path in Path(folder).rglob("*.jsonl")), default=0.0)
        if clock() - newest >= quiet_seconds:
            return True
        if clock() >= deadline:
            return False
        sleep(min(15, max(1, quiet_seconds - (clock() - newest))))


def profile_project(project, private_root=None, wait=True):
    folder = transcript_folder(project, private_root)
    if wait:
        wait_until_quiet(folder)
    return profile_folder(folder)


VAULT_FOLDERS = frozenset({
    "specs", "research", "plans", "decisions", "lessons", "handoffs", "prs", "archive", "meta", "tmp",
    "loops", ".annotations", "(folder)",
})
BUILT_IN_TOOLS = frozenset({
    "Agent", "Bash", "DeferredToolPlaceholder", "Edit", "Glob", "Grep", "ListAgents", "Monitor", "MultiEdit",
    "NotebookEdit", "PowerShell", "Read", "ReportFindings", "ScheduleWakeup", "SendMessage", "Skill", "Task",
    "TaskStop", "TodoWrite", "ToolSearch", "WebFetch", "WebSearch", "Workflow", "Write", "AskUserQuestion",
    "advisor",
})
_ATTACHMENT_KIND = re.compile(r"[a-z][a-z_]+")
_FIXED_SOURCES = frozenset({
    "compaction summary", "assistant:text", "assistant:thinking", "user:message", "user:slash command",
    "user:task notification", "user:system reminder", "user:meta", "user:media", "prefix:system prompt",
    tokens.UNSPLIT,
})


def compass_names(plugin_root):
    """The skill, agent and rule names the plugin at `plugin_root` ships."""
    root = Path(plugin_root)
    names = {path.name for path in (root / "skills").glob("*") if path.is_dir()}
    for folder in (root / "agents", root / "templates" / "agents", root / "templates" / "rules"):
        names |= {path.stem for path in folder.glob("*.md")}
    return frozenset(names)


def _public_name(name, known):
    """`name` when it is a Compass skill or agent (with or without the
    `compass:` prefix) or a fixed label, else `(other)`."""
    bare = name[len("compass:"):] if name.startswith("compass:") else name
    if bare in known or name in ("none", "preloaded", "unnamed", "build", "setup", "capture-worker"):
        return name
    if name.startswith("subagent:") and (
        name[len("subagent:"):] in known or name in ("subagent:general-purpose", BUILDER_REVIEW_KIND)
    ):
        return name
    return "(other)"


def _public_path(path_source, known):
    if path_source == "project":
        return path_source
    if path_source.startswith(".compass/"):
        rest = path_source[len(".compass/"):]
        folder = rest.rstrip("/")
        if rest.endswith("/") and folder in VAULT_FOLDERS:
            return path_source
        if folder in _VAULT_ROOT_FILES or folder == "(file)":
            return path_source
        return ".compass/(other)"
    segments = path_source[len(".claude/"):].split("/")
    if len(segments) >= 2 and segments[0] in ("skills", "agents", "rules"):
        name = segments[1][:-3] if segments[1].endswith(".md") else segments[1]
        if name in known:
            return path_source
    if segments and segments[0] in ("cli", "hooks"):
        return f".claude/{segments[0]}/"
    return ".claude/(other)"


def public_source(source, known):
    """`source` with any name outside the public vocabulary replaced by
    `(other)`: Compass skill and agent names from `known`, built-in tool
    names, attachment kinds, vault folders and the fixed labels pass; a skill,
    tool or path someone else named does not."""
    if source in _FIXED_SOURCES:
        return source
    head, _, rest = source.partition(":")
    if head in ("skill body", "output"):
        return f"{head}:{_public_name(rest, known)}"
    if head == "attachment":
        return source if _ATTACHMENT_KIND.fullmatch(rest) else "attachment:(other)"
    if head == "prefix" and rest.startswith("tool "):
        return source if rest[5:] in BUILT_IN_TOOLS else "prefix:tool (other)"
    if head in ("tool result", "tool call"):
        tool, _, path = rest.partition(" ")
        if tool not in BUILT_IN_TOOLS:
            return f"{head}:(other)"
        return f"{head}:{tool}" + (f" {_public_path(path, known)}" if path else "")
    return "(other)"


def public_phase(phase, known):
    return _public_name(phase, known)


def group(source):
    """The family of a source: `tool result`, `skill body`, `prefix` and so on."""
    head = source.split(":", 1)[0]
    if head == "prefix" and source.startswith("prefix:tool "):
        return "prefix:tool definitions"
    return head


def render(summary, top=25):
    total = summary["weighted"] or 1.0
    warning = unpriced_warning(summary)
    lines = [warning] if warning else []
    lines += [f"Weighted tokens: {summary['weighted']:.0f}", ""]
    lines += ["| Session kind | Sessions | Weighted | Share |", "|---|---|---|---|"]
    for kind, kinds in sorted(summary["by_kind"].items(), key=lambda pair: -pair[1]["weighted"]):
        lines.append(f"| {kind} | {summary['sessions'].get(kind, 0)} | {kinds['weighted']:.0f} | {kinds['weighted'] / total:.1%} |")
    families = {}
    for source, kinds in summary["by_source"].items():
        families[group(source)] = families.get(group(source), 0.0) + kinds["weighted"]
    lines += ["", "| Source family | Weighted | Share |", "|---|---|---|"]
    for family, value in sorted(families.items(), key=lambda pair: -pair[1]):
        lines.append(f"| {family} | {value:.0f} | {value / total:.1%} |")
    lines += ["", "| Source | Weighted | Share |", "|---|---|---|"]
    for source, kinds in sorted(summary["by_source"].items(), key=lambda pair: -pair[1]["weighted"])[:top]:
        lines.append(f"| {source} | {kinds['weighted']:.0f} | {kinds['weighted'] / total:.1%} |")
    lines += ["", "| Active skill | Weighted | Share |", "|---|---|---|"]
    for phase, kinds in sorted(summary["by_phase"].items(), key=lambda pair: -pair[1]["weighted"])[:top]:
        lines.append(f"| {phase} | {kinds['weighted']:.0f} | {kinds['weighted'] / total:.1%} |")
    gap = summary["reconciliation"]["largest_gap"]
    lines += ["", f"Largest gap to the sessions' own totals: {'none checked' if gap is None else f'{gap:.1%}'}"]
    return "\n".join(lines)


def public_by_agent(by_agent, known):
    """`by_agent` with each type outside the public vocabulary renamed
    `(other)`; the types that share a name pool their sessions."""
    pooled = {}
    for kind, entry in by_agent.items():
        pooled.setdefault(public_phase(kind, known), []).append(entry)
    table = {}
    for name, entries in pooled.items():
        sessions = [value for entry in entries for value in entry["session_weighted"]]
        family_tokens = {}
        for entry in entries:
            for family, share in entry["families"].items():
                family_tokens[family] = family_tokens.get(family, 0.0) + share * sum(entry["session_weighted"])
        table[name] = {
            "sessions": len(sessions),
            "mean": round(statistics.fmean(sessions), 1) if sessions else 0.0,
            "median": round(statistics.median(sessions), 1) if sessions else 0.0,
            "session_weighted": sessions,
            "families": _shares(family_tokens),
        }
    return table


def render_by_agent(summary, known):
    """Markdown tables of the per-agent-type launch figures of `summary`, with
    type names outside the public vocabulary shown as `(other)`."""
    by_agent = public_by_agent(summary.get("by_agent") or {}, known)
    warning = unpriced_warning(summary)
    head = [warning, ""] if warning else []
    if not by_agent:
        return "\n".join(head + ["No subagent sessions."])
    ranked = sorted(by_agent.items(), key=lambda pair: -pair[1]["mean"])
    lines = head + ["| Agent type | Sessions | Mean weighted | Median weighted |", "|---|---|---|---|"]
    for name, entry in ranked:
        lines.append(f"| {name} | {entry['sessions']} | {entry['mean']:.0f} | {entry['median']:.0f} |")
    lines += ["", "| Agent type | Source family | Share |", "|---|---|---|"]
    for name, entry in ranked:
        for family, share in sorted(entry["families"].items(), key=lambda pair: -pair[1]):
            lines.append(f"| {name} | {family} | {share:.1%} |")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("project")
    parser.add_argument("--private-root")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--top", type=int, default=25)
    parser.add_argument("--by-agent", action="store_true", help="print the per-agent-type launch table only")
    parser.add_argument("--plugin-root", default=str(Path(__file__).resolve().parents[2] / "plugin"))
    args = parser.parse_args(argv)
    summary = profile_project(args.project, args.private_root)
    warning = unpriced_warning(summary)
    if warning:
        sys.stderr.write(warning + "\n")
    if args.json:
        text = json.dumps(summary, indent=1)
    elif args.by_agent:
        text = render_by_agent(summary, compass_names(args.plugin_root))
    else:
        text = render(summary, args.top)
    sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
