"""Token reading: every request of a project's Claude Code sessions, counted once, with exact tokens and list-price cost.

`read_project(project, days=7, all_compass=False)` reads the session files
Claude Code keeps for a project (its top-level sessions and the subagent files
beside them) and returns a `Reading`. `read_folder(folder, days=None,
label=None)` reads one Claude Code project folder (a `projects/<key>/` folder of
any config folder) by the same rules, and can hand a caller each request with
its shares. Nothing leaves the machine and nothing is written.

Counting. One API response is written as several records that share a message
id; it is one request, with the tokens of its last record that holds any, and
the timestamp of its first. A response that appears in more than one file (a
resumed or forked session, a subagent that repeats its parent's history,
sibling subagents) is counted once, in the first file read: top-level sessions
by the time of their first record, each followed by its subagent files. A
record with no tokens is no request. A request is in the period when its own
timestamp lies within the last `days` days, whatever day its session began;
one with no readable timestamp is left out and counted in `undated_requests`.

Each request keeps its input, output, cache-read and cache-write tokens (the
1-hour cache writes kept apart from the 5-minute ones), its model and the kind
of session that made it: `main`, `subagent` (with its agent type) or
`capture-worker`, a session whose first message is the lesson-capture prompt.

Cost. A request is priced with `pricelib.price` at the list rate of its model:
tokens times the rate, the 1-hour cache writes at their own rate. On a
subscription plan this is what the tokens would cost through the API, not a
charge. A model with no rate keeps its tokens, adds nothing to the cost and is
named in `unpriced_models`; a cost is never 0 for want of a price.

Reconciliation. A `cost-state` record is Claude Code's own total for one
process run that exited normally: from the run's `startTime` for its
`totalDuration`, its subagents included. A session file can hold several runs
(a resume starts a new process), and a run that was killed wrote no
`cost-state`. `reconciliation` holds one row per distinct `startTime` of each
top-level session (the last record of that run), comparing `reported`, the
tokens in the record, with `counted`, the tokens of the responses in the run's
window: the session's own file and its subagent files, each response once
within that family and not across families, timestamped from `startTime` to
`startTime + totalDuration`, each end widened by `WINDOW_SLACK`. A record with
no `startTime` or `totalDuration` has no window and counts the whole family.

A row has `reported`, `counted`, `difference` (reported minus counted),
`by_model` (the same three numbers for each model, in `reported` or
`counted`), `windowed` (whether the window applied), `restored` and
`restored_base`. The totals of `Reading` are not read from a row.

A small shortfall on the main-loop model is expected: `counted` falls 1 to 3%
below `reported`, because the process makes internal calls that the transcript
does not record. A model that serves only such internal calls, and a run that
restored the total of an earlier run that wrote no `cost-state`, show a larger
gap. A run that wrote no `cost-state` has nothing to reconcile and gets no row.

A resumed run can start from the total of an earlier run and report that total
plus its own. When `reported` is at least `counted` plus the total of an
earlier run of the same session, or of the session this one forked from (the
earlier session sharing the most responses with it), the earlier total is the
restored base: `restored` is true, `restored_base` holds it, and `reported`
and `by_model` have it subtracted.

A line that does not parse is counted in `skipped_lines`, a record of a type
the reader does not know in `unknown_records`; neither stops the reading.

Split. The session files hold the exact tokens of a request and the text of
its context, never the tokens of each piece of text. `Reading.by_part` and
`Reading.by_group` share each request's exact tokens out over the parts of the
text in its context, in proportion to their characters, so the parts add up
to the exact totals. The shares are estimates.

While reading a file the reader keeps the characters of every piece of text
that entered the context, summed by label (`parts.label`: a group and a part):
the system prompt and the tool definitions the request-shape records give,
attachments, messages, tool calls and their results (a Compass command's
result is joined to its call by the tool-use id). A request's cache-read
tokens go to the text that was already in context, its input and cache-write
tokens to the text added since the previous request (to all the text when the
request read nothing from the cache), each in proportion to characters. The
request's own output tokens go to the group of the session that wrote them. A
compaction empties the context, so text sent again after it counts to its own
part.

A cost is shared the same way: a request's cost is divided between its kinds
of tokens by their list rates, and each kind's part goes to the parts in
proportion to their tokens of that kind. A part with no priced request has no
cost.

Comparison. `METHOD` is a number that every change to how a reading counts or
shares raises, so two readings made by different methods can be told apart.
`Reading.sessions` counts the sessions that made a request. A part row carries
`requests`, the number of requests whose context carried the part (or, for the
model's own output, that wrote it), so a part that loaded less often differs
from a part that got smaller. `Reading.by_day` gives, for each UTC day, the
requests, the exact totals and cost, and each group's estimated tokens and
cost.

Measured command output. The reader keeps the result of each Compass command
(a shell call whose command line runs a shipped Compass command) as a result
of its own, beside the characters it adds to its label. A step is measurable
when its request has cache reads, the request before it is in the same file
with no compaction between them, and the only text new since that request is
that request's own reply plus the result of exactly one such call: no hook
text, attachment, message or second tool result, and no change of request
shape. The measured size of the result is the prompt of the request (input,
cache read and every cache write) minus the prompt and the output tokens of
the request before it; a size of 0 or less is no measurement. The context keeps
a measured result as its measured tokens until a compaction. When a request's
input and cache-write tokens are shared over the new text and its cache reads
over the old text, a measured result takes its measured tokens and the rest of
the count is shared over the unmeasured text by characters; measured tokens
larger than the count they sit in are scaled down to it and the unmeasured text
gets none. `command_results` counts, over the results that entered the context
of a request of the reading that could be split, those measured and those
estimated by characters, each result once;
a part row's `measured_tokens` are the tokens it holds from measured results.

General-purpose agents. A subagent of Claude Code's own type `general-purpose`
can be started by Compass or by anyone. Its `.meta.json` names the tool call
that started it (`toolUseId`); the reader finds that call in the session's own
file or in a sibling subagent file and gives the agent a link, the first of:
(1) the call carries an `attributionSkill` that names a shipped skill (exact);
(2) the call is made inside the session of a shipped agent or of the
lesson-capture worker (exact, the agent); (3) the call is made inside a linked
general-purpose agent, whose link it takes; (4) the last skill loaded in the
calling session since its last compaction, through a `Skill` call, a typed
command or a preload, is a shipped skill (an upper bound: the last skill may
not be the one that started the agent); otherwise the agent is unlinked. A
subagent file that holds a starting call is read before the file it started, so
the files of a session are read in that order; a file whose call is never found
is read last. Which sibling counts a response that two siblings repeat can
change with this order, the totals cannot. The work of a linked agent, every
item of its session that is not Compass text, takes the part of its link
(`parts.link_label`). `agent_links` counts the agents that made a request in the
reading: those whose starting call was found, and those linked exactly, linked
by an upper bound or not at all.

A request with no request-shape record in its session cannot be split: its
system prompt and tools have no known size. Its tokens and cost belong to the
part `UNSPLIT` of the group "everything else".

Folders and names. `read_folder` keeps every request when `days` is None;
`read_project` reads each folder it finds through the same code. `label` is a
function `(kind, name, how)` that names each piece of text, a `parts.Label` or
None for text to leave out; it takes the place of `parts.label`, so the groups
and parts of the reading are the caller's. The kinds, names and `how` are those
of `parts.Item`; where the reader holds a detail beside them, the detail comes
in the name after a colon (`tool call:Bash`, `tool result:Grep`, `file read:Read`,
`tool definitions:Bash`, `listing:skill_listing`, `agent message:queued_command`)
or, for the output of a shell call, in `how`; `parts.label` maps each as the name
without the detail. `how` also holds the path of the file a Read, Write, Edit or
MultiEdit result belongs to, and `meta` on a meta message that is the person's
or an agent's text; `parts.label` reads neither. A meta notice of Claude Code's
own, whose `how` is `host`, comes as `system message:meta`. A file whose path is `host` is
told with an empty `how`, the word that marks Claude Code's own text. Whether a
command result is Compass command output, and so measured, does not depend on
the group of the label a caller gives; a result the caller leaves out (None) has
no part to measure. A custom label function takes no agent or link, so the work
of a general-purpose agent is named by the caller alone. A request that cannot be split keeps the part
`UNSPLIT` of the group "everything else".

`on_request` of `read_folder` is a function `(request, shares)` called once for
each request of the reading, in the order the files are read. `shares` holds the
tokens of that request by label, `[input, output, cache read, cache write]` with
the 1-hour writes in the cache write, and adds up to the exact tokens of the
request; the part rows of the reading are the sum of them.

Each `Request` also holds `session`, the position of its file among the files
of the reading (a session file and each subagent file count one each, in the
order they were read), and `skill`, the last skill its session loaded through a
`Skill` call, a typed command, a preload or a Read of
`.claude/skills/NAME/SKILL.md` (empty before the first, kept across a
compaction). Neither is in `Reading.as_dict`. The link of a general-purpose
agent has its own rule (above): it looks at the last skill since the last
compaction and ignores Reads.
"""

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import (Any, Callable, Container, Dict, List, NamedTuple, Optional,
                    Set, Tuple, Union)

import pricelib
import sessionslib
from commands import capture_worker
from compassapi import parts

# Raised by every change to how a reading counts or shares its tokens.
METHOD = 3

MAIN = "main"
SUBAGENT = "subagent"
CAPTURE_WORKER = "capture-worker"
UNKNOWN_AGENT = "unknown"
UNKNOWN_MODEL = "unknown"
UNSPLIT = "sessions that could not be split"

# A response counts toward a run when its timestamp lies within the run's
# window widened by this much on each side.
WINDOW_SLACK = timedelta(seconds=5)

# A file last written longer before the period than this is not opened: its
# newest record cannot lie in the period.
FILE_AGE_SLACK = timedelta(days=1)

CAPTURE_PROMPT_HEAD = capture_worker.WORKER_PROMPT_TEMPLATE.split("{opp_path}")[0]

# Record types Claude Code writes; any other type is counted as unknown.
KNOWN_RECORD_TYPES = frozenset((
    "user", "assistant", "system", "attachment", "summary", "progress",
    "cost-state", "api-request", "api-request-shape", "api-request-blob",
    "api-request-route", "file-history-snapshot", "file-history-delta",
    "queue-operation", "last-prompt", "custom-title", "ai-title",
    "agent-name", "agent-setting", "mode", "permission-mode", "session-owner",
    "atis-latch", "call-started", "data-flow-records", "data-flow-incomplete",
    "tools-used", "derived-from", "pr-link", "worktree-state",
    "content-replacement", "attribution-snapshot", "tag",
))

# Characters counted for an image or document block, whose encoded data says
# nothing about its token count.
MEDIA_CHARS = 6000

# A skill body starts with this text.
SKILL_BODY_START = "Base directory for this skill"

_COMMAND_NAME = re.compile(r"<command-name>/?([^<\s]+)</command-name>")
_LEADING_TAG = re.compile(r"\s*<([A-Za-z][A-Za-z0-9_\-]*)[\s>]")
_LISTED_NAME = re.compile(
    r"^- ([A-Za-z0-9_.\-]+(?::[A-Za-z0-9_.\-]+)*)(?::\s|\s|$)")
_SHELL_TOOLS = frozenset(("Bash", "PowerShell"))
_SKILL_FILE = re.compile(
    r"(?:^|[\\/])\.claude[\\/]skills[\\/]([^\\/]+)[\\/]SKILL\.md$")
# Commands built into Claude Code, typed as `/name` with no plugin prefix. They
# act on the session and load no skill, so none of them is the last skill.
BUILTIN_COMMANDS = frozenset((
    "add-dir", "agents", "bashes", "bug", "clear", "compact", "config",
    "context", "cost", "doctor", "effort", "exit", "export", "fast", "help",
    "hooks", "ide", "init", "install-github-app", "login", "logout", "mcp",
    "memory", "model", "output-style", "permissions", "plugin", "plugins",
    "pr-comments", "privacy-settings", "quit", "release-notes", "rename",
    "resume", "rewind", "status", "statusline", "tasks", "terminal-setup",
    "theme", "todos", "upgrade", "usage", "vim",
))
# Tool calls that start a subagent.
_AGENT_TOOLS = frozenset(("Agent", "Task"))
_READ_TOOL = "Read"
# Tool calls on one file, whose result a label function is told the path of.
_FILE_TOOLS = frozenset((_READ_TOOL, "Write", "Edit", "MultiEdit"))
_LABEL_CACHE_LIMIT = 5000
# Attachments that carry the person's or an agent's own material; every other
# attachment is text Claude Code supplies.
_WORK_ATTACHMENTS = frozenset((
    "queued_command", "edited_text_file", "file", "compact_file_reference",
    "diagnostics"))

# A user turn is not always written by the person. These tags and openings
# mark text written by another agent or session, or a notice Claude Code
# writes into the conversation.
_AGENT_TAGS = frozenset((
    "task-notification", "teammate-message", "cross-session-message",
    "agent-message"))
_SYSTEM_TAGS = frozenset((
    "system-reminder", "fork-boilerplate", "local-command-caveat"))
_AGENT_OPENINGS = ("Another Claude session sent a message",
                   "The coordinator sent a message")
_SYSTEM_OPENINGS = ("[SYSTEM NOTIFICATION",)
# The origins of a queued command that are agents, not the person.
_AGENT_ORIGINS = frozenset(("task-notification", "peer", "coordinator"))

_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens",
               "cache_creation_input_tokens")
_COST_STATE_KEYS = ("inputTokens", "outputTokens", "cacheReadInputTokens",
                    "cacheCreationInputTokens")


# Names a piece of text from its kind, name and how it arrived; None leaves the
# text out.
Namer = Callable[[str, str, str], Optional[parts.Label]]


@dataclass(frozen=True)
class Request:
    """One API request with its exact tokens. `cache_write_tokens` holds the
    5-minute cache writes and `cache_write_1h_tokens` the 1-hour ones;
    `cost_usd` is None when the model has no rate. `response_id` and `file`
    locate the request in its session file; `session` is the position of that
    file in the reading and `skill` the last skill its session loaded (empty
    before the first). None of the four is in any printed form."""

    timestamp: datetime
    model: str
    kind: str
    agent_type: Optional[str]
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cache_write_1h_tokens: int
    cost_usd: Optional[float]
    response_id: str = field(default="", repr=False, compare=False)
    file: Optional[Path] = field(default=None, repr=False, compare=False)
    session: int = field(default=0, repr=False, compare=False)
    skill: str = field(default="", repr=False, compare=False)


# The tokens of one request by label `[input, output, cache read, cache write]`.
Shares = Dict[parts.Label, List[float]]
Listener = Callable[[Request, Shares], None]


def _sum_requests(requests: List[Request]) -> Dict[str, int]:
    return {
        "requests": len(requests),
        "input": sum(r.input_tokens for r in requests),
        "output": sum(r.output_tokens for r in requests),
        "cache_read": sum(r.cache_read_tokens for r in requests),
        "cache_write": sum(r.cache_write_tokens for r in requests),
        "cache_write_1h": sum(r.cache_write_1h_tokens for r in requests),
    }


def _sum_cost(requests: List[Request]) -> Optional[float]:
    costs = [r.cost_usd for r in requests if r.cost_usd is not None]
    return sum(costs) if costs else None


@dataclass
class Reading:
    """The requests of one reading and what the reader met on the way."""

    requests: List[Request] = field(default_factory=list)
    days: Optional[int] = 7
    projects: int = 1
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
    files: int = 0
    skipped_lines: int = 0
    unknown_records: int = 0
    undated_requests: int = 0
    unsplit_requests: int = 0
    unpriced_models: List[str] = field(default_factory=list)
    reconciliation: List[Dict[str, Any]] = field(default_factory=list)
    all_compass: bool = False
    results_measured: int = 0
    results_estimated: int = 0
    agents_read: int = 0
    agents_called: int = 0
    agents_exact: int = 0
    agents_bound: int = 0
    _parts: Dict[Tuple[str, str], "_PartRow"] = field(
        default_factory=dict, repr=False)
    _carried: Dict[Tuple[str, str], int] = field(
        default_factory=dict, repr=False)
    _days: Dict[str, Dict[str, "_PartRow"]] = field(
        default_factory=dict, repr=False)
    _rate_cache: Dict[Tuple[str, Optional[float]], Optional[Tuple[Optional[float], ...]]] = field(
        default_factory=dict, repr=False)
    _on_request: Optional[Listener] = field(
        default=None, repr=False, compare=False)

    @property
    def totals(self) -> Dict[str, int]:
        """The exact token totals of every request in the period."""
        return _sum_requests(self.requests)

    @property
    def cost_usd(self) -> Optional[float]:
        """The list-price cost of the priced requests; None when none is
        priced."""
        return _sum_cost(self.requests)

    @property
    def sessions(self) -> int:
        """The number of sessions that made a request in the period: a
        session file and the subagent files beside it count once."""
        found = set()
        for request in self.requests:
            path = request.file
            if path is None:
                continue
            found.add(path.parent.parent if path.parent.name == "subagents"
                      else path.with_suffix(""))
        return len(found)

    @property
    def command_results(self) -> Dict[str, int]:
        """The Compass command results that entered the context of a request in
        the reading: `measured` from the growth between requests, and
        `estimated` by characters."""
        return {"measured": self.results_measured,
                "estimated": self.results_estimated}

    @property
    def agent_links(self) -> Dict[str, int]:
        """The general-purpose agents that made a request in the reading:
        `agents` read, `calls_found` (their starting call was found), `exact`
        and `upper_bound` links, and `unlinked` (the rest)."""
        return {"agents": self.agents_read, "calls_found": self.agents_called,
                "exact": self.agents_exact, "upper_bound": self.agents_bound,
                "unlinked": self.agents_read - self.agents_exact
                - self.agents_bound}

    def by_kind(self) -> Dict[str, Dict[str, Any]]:
        """Totals and cost per session kind that made a request."""
        found: Dict[str, Dict[str, Any]] = {}
        for kind in (MAIN, SUBAGENT, CAPTURE_WORKER):
            chosen = [r for r in self.requests if r.kind == kind]
            if chosen:
                found[kind] = {"totals": _sum_requests(chosen),
                               "cost_usd": _sum_cost(chosen)}
        return found

    @property
    def by_part(self) -> List[Dict[str, Any]]:
        """The estimated share of each Compass part, one row per part with its
        `group`, `part`, `tokens` (`input`, `output`, `cache_read`,
        `cache_write` including the 1-hour writes, and their `total`),
        `cost_usd` (None when no priced request fed the part), `requests`
        (the requests whose context carried the part) and `measured_tokens`
        (the tokens that rest on measured command output), the dearest first.
        The rows add up to the exact totals."""
        rows = []
        for (group, part), row in self._parts.items():
            rows.append({
                "group": group, "part": part,
                "tokens": _kinds(row.input, row.output, row.cache_read,
                                 row.cache_write),
                "cost_usd": row.cost if row.priced else None,
                "requests": self._carried.get((group, part), 0),
                "measured_tokens": row.measured})
        rows.sort(key=lambda r: (-(r["cost_usd"] or 0.0), -r["tokens"]["total"],
                                 r["group"], r["part"]))
        return rows

    @property
    def by_group(self) -> Dict[str, Dict[str, Any]]:
        """The three groups in order (`parts.GROUP_COMPASS`,
        `parts.GROUP_AGENTS`, `parts.GROUP_OTHER`), each with its `tokens` and
        `cost_usd` (None when no request is priced) and its `token_share` and
        `cost_share` of the whole reading (None when the whole is 0)."""
        groups = {name: _PartRow() for name in (
            parts.GROUP_COMPASS, parts.GROUP_AGENTS, parts.GROUP_OTHER)}
        for (group, _part), row in self._parts.items():
            groups.setdefault(group, _PartRow()).add(row)
        priced = self.cost_usd is not None
        whole_tokens = sum(row.tokens for row in groups.values())
        whole_cost = sum(row.cost for row in groups.values())
        found = {}
        for name, row in groups.items():
            kinds = _kinds(row.input, row.output, row.cache_read, row.cache_write)
            found[name] = {
                "tokens": kinds,
                "cost_usd": row.cost if priced else None,
                "token_share": kinds["total"] / whole_tokens if whole_tokens else None,
                "cost_share": row.cost / whole_cost if priced and whole_cost else None}
        return found

    @property
    def by_day(self) -> List[Dict[str, Any]]:
        """One row per UTC day that held a request, earliest first: `day`
        (`YYYY-MM-DD`), `requests`, the exact `totals` and `cost_usd` of the
        day, and `groups`, each group's estimated `tokens` and `cost_usd`
        (None when no request of the day is priced)."""
        chosen: Dict[str, List[Request]] = {}
        for request in self.requests:
            day = _day_of(request.timestamp)
            chosen.setdefault(day, []).append(request)
        rows = []
        for day in sorted(chosen):
            requests = chosen[day]
            cost = _sum_cost(requests)
            groups = {}
            for name in (parts.GROUP_COMPASS, parts.GROUP_AGENTS,
                         parts.GROUP_OTHER):
                row = self._days.get(day, {}).get(name, _PartRow())
                groups[name] = {"tokens": row.tokens,
                                "cost_usd": row.cost if cost is not None else None}
            rows.append({"day": day, "requests": len(requests),
                         "totals": _sum_requests(requests), "cost_usd": cost,
                         "groups": groups})
        return rows

    def as_dict(self) -> Dict[str, Any]:
        """The reading as plain JSON values: the method, the totals, the cost,
        the shares of the parts and groups and of each day, the counts of what
        was skipped; no path, session id or message text."""
        return {
            "method": METHOD,
            "sessions": self.sessions,
            "days": self.days,
            "projects": self.projects,
            "period": {"from": _iso(self.period_start),
                       "to": _iso(self.period_end)},
            "files": self.files,
            "totals": self.totals,
            "cost_usd": self.cost_usd,
            "by_kind": self.by_kind(),
            "by_group": self.by_group,
            "by_part": self.by_part,
            "by_day": self.by_day,
            "command_results": self.command_results,
            "agent_links": self.agent_links,
            "unsplit_requests": self.unsplit_requests,
            "unpriced_models": list(self.unpriced_models),
            "skipped_lines": self.skipped_lines,
            "unknown_records": self.unknown_records,
            "undated_requests": self.undated_requests,
            "reconciliation": [dict(row) for row in self.reconciliation],
        }

    def add_shares(self, request: Request,
                   shares: Dict[parts.Label, List[float]],
                   carried: Optional[Set[parts.Label]] = None,
                   measured: Optional[Dict[parts.Label, float]] = None) -> None:
        """Add the shares of one request, label by label: tokens `[input,
        output, cache read, cache write]`, and the request's cost shared by
        the kind weights of `_cost_weights`. `carried` holds the labels of the
        text in the request's context; each label of it and of `shares` counts
        the request once in its part's `requests`. `measured` holds, by label,
        the tokens of `shares` that rest on measured command output."""
        for label in set(shares) | (carried or set()):
            key = (label.group, label.part)
            self._carried[key] = self._carried.get(key, 0) + 1
        day = self._days.setdefault(_day_of(request.timestamp), {})
        totals = [request.input_tokens, request.output_tokens,
                  request.cache_read_tokens,
                  request.cache_write_tokens + request.cache_write_1h_tokens]
        weights = None
        if request.cost_usd is not None:
            weights = _cost_weights(request, totals, self._rate_cache)
        for label, kinds in shares.items():
            row = self._parts.setdefault((label.group, label.part), _PartRow())
            group_row = day.setdefault(label.group, _PartRow())
            cost = None
            if weights is not None and request.cost_usd is not None:
                cost = request.cost_usd * sum(
                    weight * kinds[index] / totals[index]
                    for index, weight in enumerate(weights) if totals[index] > 0)
            held = (measured or {}).get(label, 0.0)
            for target in (row, group_row):
                target.measured += held
                target.input += kinds[0]
                target.output += kinds[1]
                target.cache_read += kinds[2]
                target.cache_write += kinds[3]
                if cost is not None:
                    target.cost += cost
                    target.priced = True


@dataclass
class _PartRow:
    """The estimated tokens by kind and the cost of one part or group.
    `priced` is whether a priced request fed it."""

    input: float = 0.0
    output: float = 0.0
    cache_read: float = 0.0
    cache_write: float = 0.0
    cost: float = 0.0
    priced: bool = False
    measured: float = 0.0

    @property
    def tokens(self) -> float:
        return self.input + self.output + self.cache_read + self.cache_write

    def add(self, other: "_PartRow") -> None:
        self.input += other.input
        self.output += other.output
        self.cache_read += other.cache_read
        self.cache_write += other.cache_write
        self.cost += other.cost
        self.measured += other.measured
        self.priced = self.priced or other.priced


def _kinds(inp: float, out: float, read: float, write: float) -> Dict[str, float]:
    return {"input": inp, "output": out, "cache_read": read,
            "cache_write": write, "total": inp + out + read + write}


def _rates(model: str, prompt: int,
           cache: Dict[Tuple[str, Optional[float]], Optional[Tuple[Optional[float], ...]]]
           ) -> Optional[Tuple[Optional[float], ...]]:
    """The list rate in dollars per token of each kind `(input, output, cache
    read, 5-minute cache write, 1-hour cache write)` at the price tier of a
    prompt of `prompt` tokens, or None when the model has no price. A kind with
    no rate is None. Rates come from pricing the prompt and 1000 more tokens of
    each kind; the result is kept per model and per cost of a cache read, which
    tells the price tiers apart."""
    base = {"cache_read": prompt}
    zero = pricelib.price("claude", model, base)
    priced = zero.get("state") == pricelib.STATE_PRICED and zero.get("usd") is not None
    tier = round(zero["usd"] / prompt, 15) if priced and prompt else 0.0
    key = (model, tier if priced else None)
    if key in cache:
        return cache[key]
    found: Optional[List[Optional[float]]] = None
    if priced:
        found = []
        for kind in ("input", "output", "cache_read", "cache_write",
                     "cache_write_1h"):
            probe = dict(base)
            probe[kind] = probe.get(kind, 0) + 1000
            more = pricelib.price("claude", model, probe)
            if more.get("state") == pricelib.STATE_PRICED and more.get("usd") is not None:
                found.append((more["usd"] - zero["usd"]) / 1000)
            else:
                found.append(None)
    cache[key] = tuple(found) if found is not None else None
    return cache[key]


def _cost_weights(request: Request, totals: List[int],
                  cache: Dict[Tuple[str, Optional[float]], Optional[Tuple[Optional[float], ...]]]
                  ) -> List[float]:
    """The fraction of a request's cost that belongs to each kind `[input,
    output, cache read, cache write]`, from the model's list rates and the
    request's token counts; the fractions add up to 1. When the rate of a kind
    the request used cannot be found, the kinds share by token counts."""
    prompt = (request.input_tokens + request.cache_read_tokens
              + request.cache_write_tokens + request.cache_write_1h_tokens)
    rates = _rates(request.model, prompt, cache)
    weights = [float(count) for count in totals]
    counts = (request.input_tokens, request.output_tokens,
              request.cache_read_tokens, request.cache_write_tokens,
              request.cache_write_1h_tokens)
    if rates is not None and all(
            rate is not None or count == 0 for rate, count in zip(rates, counts)):
        r_in, r_out, r_read, r_write, r_hour = (rate or 0.0 for rate in rates)
        weights = [request.input_tokens * r_in, request.output_tokens * r_out,
                   request.cache_read_tokens * r_read,
                   request.cache_write_tokens * r_write
                   + request.cache_write_1h_tokens * r_hour]
    whole = sum(weights)
    if whole <= 0:
        weights = [float(count) for count in totals]
        whole = sum(weights)
    return [weight / whole for weight in weights] if whole > 0 else [0.0] * 4


def _iso(moment: Optional[datetime]) -> Optional[str]:
    return moment.isoformat() if moment else None


def _day_of(moment: datetime) -> str:
    """The UTC day of a moment as `YYYY-MM-DD`."""
    return moment.astimezone(timezone.utc).date().isoformat()


def _when(value: Any) -> Optional[datetime]:
    """A timezone-aware datetime for an ISO timestamp string, else None; a
    timestamp with no zone is read as UTC."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _count(value: Any) -> Optional[int]:
    """A token count: an integer of at least 0, a missing one as 0, anything
    else None."""
    if value is None:
        return 0
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _millis(value: Any) -> Optional[int]:
    """A millisecond count: a number of at least 0 as an integer, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return int(value) if value >= 0 else None


def _usage_of(message: Dict[str, Any]) -> Optional[Tuple[int, int, int, int, int]]:
    """(input, output, cache read, 5-minute cache write, 1-hour cache write)
    of a message, or None when it has no usage, a usage with a value that is
    not a count, or no tokens at all."""
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return None
    counts = [_count(usage.get(key)) for key in _USAGE_KEYS]
    if any(count is None for count in counts):
        return None
    inp, out, read, write = counts
    if not (inp or out or read or write):
        return None
    split = usage.get("cache_creation")
    hour = _count(split.get("ephemeral_1h_input_tokens")) if isinstance(split, dict) else 0
    hour = min(hour or 0, write)
    return inp, out, read, write - hour, hour


@dataclass
class _Result:
    """The result of one Compass command in a context: its label, its size in
    characters and, once the session file is read, its measured size in tokens
    (None while unmeasured). Its characters stay in the characters of its label
    too."""

    label: parts.Label
    chars: int
    tokens: Optional[float] = None
    # Set when a response claimed by an earlier file replayed the result: the
    # earlier file already counted it.
    replayed: bool = False


class _Text(NamedTuple):
    """The text in the context at a request: characters by label, the `old`
    text the request reads from the cache and the `new` text added since the
    request before, with the Compass command results in each."""

    old: Dict[parts.Label, int]
    new: Dict[parts.Label, int]
    old_results: List[_Result]
    new_results: List[_Result]


@dataclass
class _Response:
    """A response with the usage of its last record. `context` is the text in
    the context at the request (None when the request cannot be split or is
    outside the reading). Counting a file's requests drops it. `skill` is the
    last skill the session had loaded when the response began."""

    when: Optional[datetime]
    model: str
    usage: Tuple[int, int, int, int, int]
    context: Optional[_Text] = None
    skill: str = ""


@dataclass
class _CostRun:
    """The last `cost-state` record of one process run: its start and length
    in milliseconds (None when absent or not a count) and its model usage."""

    start_ms: Optional[int]
    duration_ms: Optional[int]
    model_usage: Dict[str, Any]


def _chars(value: Any) -> int:
    """The characters of a block of text: a string, a list or mapping of them,
    the `text` or `content` of a block; an image or document counts
    `MEDIA_CHARS`."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(_chars(item) for item in value)
    if isinstance(value, dict):
        if value.get("type") in ("image", "document"):
            return MEDIA_CHARS
        if isinstance(value.get("text"), str):
            return len(value["text"])
        if "content" in value:
            return _chars(value["content"])
        return len(json.dumps(value))
    return 0


def _list_lines(lines: List[str]) -> List[Tuple[str, int]]:
    """(name, characters) of each entry of a listing: an entry starts with
    `- name` and runs to the next one, a line break counting as a character."""
    found: List[Tuple[str, int]] = []
    for line in lines:
        match = _LISTED_NAME.match(line)
        if match or not found:
            found.append((match.group(1) if match else "", len(line) + 1))
        else:
            name, size = found[-1]
            found[-1] = (name, size + len(line) + 1)
    return found


class _Context:
    """The text in one session's context, as characters summed by label. Text
    added since the last counted request is new, the rest old; the request
    prefix (system prompt and tool definitions) is held apart. `naming`, the
    `label` of `read_folder`, names each piece of text in place of
    `parts.label`."""

    def __init__(self, agent: str, manifest: parts.Manifest,
                 link: Optional[parts.Link] = None,
                 naming: Optional[Namer] = None) -> None:
        self.agent = agent
        self.manifest = manifest
        self.link = link
        self.naming = naming
        self.old: Dict[parts.Label, int] = {}
        self.new: Dict[parts.Label, int] = {}
        self.old_results: List[_Result] = []
        self.new_results: List[_Result] = []
        # Pieces of new text that are neither the reply of the request before
        # nor a Compass command result.
        self.foreign = 0
        self.prefix: Dict[parts.Label, int] = {}
        self.prefix_key: Optional[str] = None
        self.prefix_new = False
        self._labels: Dict[Tuple[str, str, str], Optional[parts.Label]] = {}

    def label(self, kind: str, name: str, how: str = "") -> Optional[parts.Label]:
        key = (kind, name, how)
        if key not in self._labels:
            if len(self._labels) >= _LABEL_CACHE_LIMIT:
                self._labels.clear()
            if self.naming is not None:
                self._labels[key] = self.naming(kind, name, how)
            else:
                self._labels[key] = parts.label(
                    parts.Item(kind, name, 1, how, self.agent), self.manifest,
                    self.link)
        return self._labels[key]

    def add(self, kind: str, name: str, chars: int, how: str = "",
            own: bool = False) -> None:
        """Add `chars` characters of text of one kind as new context. `own`
        marks the reply of the request before; any other text counts as foreign
        to a measured step."""
        if chars <= 0:
            return
        found = self.label(kind, name, how)
        if found is not None:
            self.new[found] = self.new.get(found, 0) + chars
            if not own:
                self.foreign += 1

    def _is_shipped(self, command: str, tool: str,
                    named: Optional[parts.Label]) -> bool:
        """Whether a command result is Compass command output: by the label
        `named` it was given, or by the shipped label when a caller names the
        text."""
        found = named
        if self.naming is not None:
            found = parts.label(
                parts.Item("command_output", command, 1, tool, self.agent),
                self.manifest)
        return found is not None and found.group == parts.GROUP_COMPASS

    def add_result(self, command: str, chars: int, tool: str = "") -> None:
        """Add the result of a Compass command, run by the shell tool `tool`,
        as new context. The result of a command that is not shipped is text
        like any other."""
        found = self.label("command_output", command, tool) if chars > 0 else None
        if found is None or not self._is_shipped(command, tool, found):
            self.add("command_output", command, chars, tool)
            return
        self.new[found] = self.new.get(found, 0) + chars
        self.new_results.append(_Result(found, chars))

    def aggregate(self, items: List[parts.Item]) -> Dict[parts.Label, int]:
        """The characters of `items` summed by label."""
        found: Dict[parts.Label, int] = {}
        for item in items:
            labelled = self.label(item.kind, item.name, item.how)
            if labelled is not None and item.chars > 0:
                found[labelled] = found.get(labelled, 0) + item.chars
        return found

    def set_prefix(self, key: str, prefix: Dict[parts.Label, int]) -> None:
        """Take the request prefix of the shape `key`; a different shape than
        the last one makes the whole prefix new."""
        if key != self.prefix_key:
            self.prefix_key = key
            self.prefix = prefix
            self.prefix_new = True

    def snapshot(self) -> _Text:
        """The old and new text including the prefix, copied."""
        old, new = dict(self.old), dict(self.new)
        side = new if self.prefix_new else old
        for found, size in self.prefix.items():
            side[found] = side.get(found, 0) + size
        return _Text(old, new, list(self.old_results), list(self.new_results))

    def commit(self) -> None:
        """A request has read everything: all text becomes old."""
        for found, size in self.new.items():
            self.old[found] = self.old.get(found, 0) + size
        self.new = {}
        self.old_results.extend(self.new_results)
        self.new_results = []
        self.foreign = 0
        self.prefix_new = False

    def clear(self) -> None:
        """A compaction empties the context; the prefix stays. Text that
        follows it is not measurable against the request before."""
        self.old = {}
        self.new = {}
        self.old_results = []
        self.new_results = []
        self.foreign += 1


@dataclass(frozen=True)
class _Call:
    """A call that starts a subagent: the `attributionSkill` of its record and
    the last skill loaded in its session before it (None when absent)."""

    attribution: Optional[str]
    last_skill: Optional[str]


@dataclass(frozen=True)
class _Starter:
    """A starting call with the session that made it: that session's agent type
    ("" for a main session) and its link when it is a linked general-purpose
    agent."""

    call: _Call
    agent: str
    link: Optional[parts.Link]


class _Scan:
    """One pass over a session file: its responses by id in file order, its
    `cost-state` runs (the last record of each distinct `startTime`), whether
    its first message is the lesson-capture prompt and the text of its context
    at each response that is in the period and not in `skip`.

    `agent` is the agent type of a subagent file; a top-level file is the
    lesson-capture worker or a main session. `link` is the link of a
    general-purpose agent: its work takes the part of the link. The file's
    calls that start a subagent are kept in `agent_calls` by tool-use id, with
    the last skill loaded in the session before each (a compaction forgets it).
    `skill` is the last skill the session loaded, by any of the ways of
    `Request.skill`, and a compaction leaves it.
    `call_found` is set by the reader when the call that started the file was
    found."""

    def __init__(self, path: Path, agent: str = "", subagent: bool = False,
                 manifest: Optional[parts.Manifest] = None,
                 cutoff: Optional[datetime] = None,
                 skip: Container[str] = frozenset(),
                 link: Optional[parts.Link] = None,
                 naming: Optional[Namer] = None) -> None:
        self.path = path
        self.subagent = subagent
        self.link = link
        self.call_found = False
        self.agent_calls: Dict[str, _Call] = {}
        self.last_skill: Optional[str] = None
        self.skill = ""
        self.attribution: Optional[str] = None
        self.is_capture = False if subagent else _starts_with_capture_prompt(path)
        self.agent = agent if subagent else (CAPTURE_WORKER if self.is_capture else "")
        self.responses: Dict[str, _Response] = {}
        self.cost_runs: Dict[Optional[int], _CostRun] = {}
        self.skipped = 0
        self.unknown = 0
        self.cutoff = cutoff
        self.skip = skip
        self.context = _Context(self.agent, manifest if manifest is not None
                                else parts.load_manifest(), link, naming)
        self.shapes: Dict[str, Dict[parts.Label, int]] = {}
        self.requests: Dict[str, str] = {}
        self.calls: Dict[str, Tuple[str, str]] = {}
        self.skill_calls: Dict[str, str] = {}
        self.pending: Optional[Tuple[str, str]] = None
        self.started: Set[str] = set()
        # The request before the latest one still in this file's context, and
        # each response's measurable step: (request before, the one result).
        self.last_request: Optional[str] = None
        self.steps: Dict[str, Tuple[str, _Result]] = {}
        try:
            with open(path, "rb") as handle:
                for number, raw in enumerate(handle):
                    self._line(raw, number)
        except OSError:
            pass
        self._measure()

    def _measure(self) -> None:
        """Give each result of a measurable step its measured size: the prompt
        of its request minus the prompt and the output of the request before.
        A request with no cache read, and a size of 0 or less, measure
        nothing."""
        for key, (earlier, result) in self.steps.items():
            now, before = self.responses.get(key), self.responses.get(earlier)
            if now is None or before is None or now.usage[2] <= 0:
                continue
            size = sum(now.usage) - now.usage[1] - sum(before.usage)
            if size > 0:
                result.tokens = float(size)

    def _line(self, raw: bytes, number: int) -> None:
        raw = raw.strip()
        if not raw:
            return
        try:
            record = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            self.skipped += 1
            return
        if not isinstance(record, dict):
            self.skipped += 1
            return
        kind = record.get("type")
        if kind not in KNOWN_RECORD_TYPES:
            self.unknown += 1
        try:
            self._record(record, kind, number)
        except (RecursionError, TypeError, AttributeError, ValueError):
            self.skipped += 1

    def _record(self, record: Dict[str, Any], kind: Any, number: int) -> None:
        if kind == "cost-state" and isinstance(record.get("modelUsage"), dict):
            start = _millis(record.get("startTime"))
            self.cost_runs[start] = _CostRun(
                start, _millis(record.get("totalDuration")), record["modelUsage"])
        elif kind == "assistant":
            self._assistant(record, number)
        elif kind == "user":
            self._user(record)
        elif kind == "attachment":
            self._attachment(record)
        elif kind == "system":
            if record.get("subtype") == "compact_boundary":
                self.context.clear()
                self.last_request = None
                self.last_skill = None
        elif kind == "api-request-shape" and isinstance(record.get("shapeHash"), str):
            self.shapes[record["shapeHash"]] = self._prefix_of(record.get("shape"))
        elif kind == "api-request" and isinstance(record.get("id"), str) \
                and isinstance(record.get("shapeHash"), str):
            self.requests[record["id"]] = record["shapeHash"]

    def _prefix_of(self, shape: Any) -> Dict[parts.Label, int]:
        """The characters of a request shape by label: the system prompt (a
        subagent's cut into its shipped body and the rest) and each tool
        definition."""
        items: List[parts.Item] = []
        if isinstance(shape, dict):
            size = _chars(shape.get("system"))
            if self.subagent:
                items.extend(parts.split_agent_prompt(
                    self.agent, size, (), self.context.manifest))
            else:
                items.append(parts.Item("other", "system prompt", size, "host",
                                        self.agent))
            tools = shape.get("tools")
            for tool in tools if isinstance(tools, list) else []:
                if isinstance(tool, dict):
                    items.append(parts.Item(
                        "other", _add_detail("tool definitions", tool.get("name")),
                        len(json.dumps(tool)), "host", self.agent))
        return self.context.aggregate(items)

    def _assistant(self, record: Dict[str, Any], number: int) -> None:
        message = record.get("message")
        if not isinstance(message, dict):
            return
        key = message.get("id")
        if not isinstance(key, str) or not key:
            key = record.get("requestId")
        if not isinstance(key, str) or not key:
            key = f"line-{number}@{self.path.name}"
        if key not in self.started:
            self.started.add(key)
            self.pending = None
        attribution = record.get("attributionSkill")
        self.attribution = attribution if isinstance(attribution, str) else None
        usage = _usage_of(message)
        if usage is not None:
            model = message.get("model")
            model = model if isinstance(model, str) and model else UNKNOWN_MODEL
            earlier = self.responses.get(key)
            when = earlier.when if earlier and earlier.when else _when(record.get("timestamp"))
            if earlier is None:
                self.responses[key] = _Response(
                    when, model, usage, self._request_context(record, key, when),
                    self.skill)
            else:
                self.responses[key] = _Response(when, model, usage,
                                                earlier.context, earlier.skill)
        self._response_blocks(message, usage is not None)

    def _request_context(self, record: Dict[str, Any], key: str,
                         when: Optional[datetime]) -> Optional[_Text]:
        """The text in the context at a response's first record, then every
        text in it becomes old. A response counted in an earlier file leaves the
        context as it is; a request with no known prefix cannot be split."""
        if key in self.skip:
            self.last_request = None
            for result in self.context.new_results:
                result.replayed = True
            return None
        reference = record.get("requestRef")
        shape_key = self.requests.get(reference) if isinstance(reference, str) else None
        if shape_key in self.shapes:
            self.context.set_prefix(shape_key, self.shapes[shape_key])
        found = None
        counted = when is not None and (self.cutoff is None or when >= self.cutoff)
        if counted and self.context.prefix:
            found = self.context.snapshot()
        context = self.context
        if (self.last_request is not None and not context.foreign
                and not context.prefix_new and len(context.new_results) == 1):
            self.steps[key] = (self.last_request, context.new_results[0])
        context.commit()
        self.last_request = key
        return found

    def _response_blocks(self, message: Dict[str, Any], own: bool) -> None:
        """Add the text a response wrote to the context. `own` is whether the
        response is a request with tokens, whose reply the next request's
        measured step may hold."""
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                self.context.add("other", "text", _chars(block.get("text")),
                                 own=own)
            elif kind == "thinking":
                self.context.add("other", "thinking",
                                 _chars(block.get("thinking")), own=own)
            elif kind == "tool_use":
                self._tool_call(block, own)

    def _tool_call(self, block: Dict[str, Any], own: bool) -> None:
        name = block.get("name") if isinstance(block.get("name"), str) else ""
        given = block.get("input") if isinstance(block.get("input"), dict) else {}
        self.context.add("other", _add_detail("tool call", name),
                         len(json.dumps(given)), own=own)
        identifier = block.get("id")
        if not isinstance(identifier, str):
            return
        detail = ""
        if name in _FILE_TOOLS:
            detail = _find_file_path(given)
        if name in _SHELL_TOOLS:
            command = parts.compass_command(str(given.get("command") or ""))
            detail = "compass " + command if command else ""
        elif name == "Skill" and isinstance(given.get("skill"), str):
            self.skill_calls[identifier] = given["skill"]
            self.pending = (given["skill"], "skill_call")
            self.last_skill = given["skill"]
            self.skill = given["skill"]
        elif name == _READ_TOOL:
            read = _SKILL_FILE.search(str(given.get("file_path") or ""))
            if read:
                self.skill = read.group(1)
        elif name in _AGENT_TOOLS:
            self.agent_calls.setdefault(
                identifier, _Call(self.attribution, self.last_skill))
        self.calls[identifier] = (name, detail)

    def _user(self, record: Dict[str, Any]) -> None:
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if record.get("isCompactSummary"):
            self.context.add("other", "compaction summary", _chars(content))
            return
        meta = record.get("isMeta") is True
        source = record.get("sourceToolUseID")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) \
            else content if isinstance(content, list) else []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                self._tool_result(block)
            elif block.get("type") == "text" and isinstance(block.get("text"), str):
                self._text(block["text"], meta, source)
            elif block.get("type") in ("image", "document"):
                self.context.add("other", "media", MEDIA_CHARS)

    def _tool_result(self, block: Dict[str, Any]) -> None:
        identifier = block.get("tool_use_id")
        name, detail = self.calls.pop(identifier, ("", "")) \
            if isinstance(identifier, str) else ("", "")
        size = _chars(block.get("content"))
        if size <= 0:
            self.context.foreign += 1
        if name in _SHELL_TOOLS and detail:
            self.context.add_result(detail, size, name)
        elif name in _SHELL_TOOLS:
            self.context.add("command_output", detail, size, name)
        elif name == _READ_TOOL:
            self.context.add("other", _add_detail("file read", name), size,
                             detail)
        else:
            self.context.add("other", _add_detail("tool result", name), size,
                             detail)

    def _loaded_skill(self, name: str) -> None:
        """Remember `name`, a typed command or a preload, as the last skill
        loaded; a built-in command of Claude Code starts no work and leaves the
        last skill as it was."""
        if name.lower().lstrip("/") not in BUILTIN_COMMANDS:
            self.last_skill = name
            self.skill = name

    def _text(self, text: str, meta: bool, source: Any) -> None:
        tag = _COMMAND_NAME.search(text)
        if tag and meta:
            how = "preload" if self.subagent else "command"
            self.context.add("skill_body", tag.group(1), len(text), how)
            self.pending = (tag.group(1), how)
            self._loaded_skill(tag.group(1))
        elif tag:
            self.context.add("other", "command", len(text))
            self.pending = (tag.group(1), "command")
            self._loaded_skill(tag.group(1))
        elif meta and (text.lstrip().startswith(SKILL_BODY_START)
                       or (isinstance(source, str) and source in self.skill_calls)
                       or (self.pending and self.pending[1] == "skill_call")):
            if isinstance(source, str) and source in self.skill_calls:
                name, how = self.skill_calls[source], "skill_call"
            else:
                name, how = self.pending or ("", "skill_call")
            self.context.add("skill_body", name, len(text), how)
            self.pending = None
        else:
            name, how = _written_by(text)
            if meta and how:
                name = _add_detail(name, "meta")
            elif meta:
                how = "meta"
            self.context.add("other", name, len(text), how)

    def _attachment(self, record: Dict[str, Any]) -> None:
        attachment = record.get("attachment")
        kind = attachment.get("type") if isinstance(attachment, dict) else None
        if not isinstance(kind, str) or kind == "hook_success":
            return
        size = _chars(record.get("rendered"))
        if kind == "instructions":
            self._instructions(attachment, size)
        elif size <= 0:
            return
        elif kind == "nested_memory":
            path = attachment.get("path")
            self.context.add("rule_file", path if isinstance(path, str) else "",
                             size, "nested_memory")
        elif kind == "skill_listing":
            content = attachment.get("content")
            self._listing("skill_list_line", str(content or "").split("\n"),
                          size, kind)
        elif kind == "agent_listing_delta":
            lines = attachment.get("addedLines")
            self._listing("agent_list_line",
                          [line for line in lines if isinstance(line, str)]
                          if isinstance(lines, list) else [], size, kind)
        elif kind == "invoked_skills":
            self._invoked_skills(attachment, size)
        elif kind == "hook_additional_context":
            self.context.add("hook_text", _first_line(attachment.get("content")), size)
        elif kind == "queued_command":
            origin = attachment.get("origin")
            origin = origin.get("kind") if isinstance(origin, dict) else None
            self.context.add("other",
                             _add_detail("agent message", kind)
                             if origin in _AGENT_ORIGINS else kind, size)
        else:
            self.context.add("other", kind, size,
                             "" if kind in _WORK_ATTACHMENTS else "host")

    def _instructions(self, attachment: Dict[str, Any], size: int) -> None:
        used = 0
        files = attachment.get("files")
        for entry in files if isinstance(files, list) else []:
            if not isinstance(entry, dict):
                continue
            path = entry.get("path")
            chars = _chars(entry.get("content"))
            self.context.add("rule_file", path if isinstance(path, str) else "",
                             chars, "instructions")
            used += chars
        self.context.add("other", "instructions", size - used, "host")

    def _listing(self, kind: str, lines: List[str], size: int,
                 attachment: str) -> None:
        used = 0
        for name, chars in _list_lines(lines):
            self.context.add(kind, name, chars)
            used += chars
        self.context.add("other", _add_detail("listing", attachment), size - used,
                         "host")

    def _invoked_skills(self, attachment: Dict[str, Any], size: int) -> None:
        used = 0
        skills = attachment.get("skills")
        for entry in skills if isinstance(skills, list) else []:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            chars = _chars(entry.get("content"))
            self.context.add("skill_body", name if isinstance(name, str) else "",
                             chars, "invoked_skills")
            used += chars
        self.context.add("other", "invoked skills", size - used, "host")


def _add_detail(name: str, detail: Any) -> str:
    """`name` with `detail` after a colon, or `name` alone when the detail is
    not a name."""
    return "%s:%s" % (name, detail) if isinstance(detail, str) and detail else name


def _find_file_path(given: Dict[str, Any]) -> str:
    """The file a file tool's input names, or an empty string when it names none
    or names one `host`, the `how` of Claude Code's own text."""
    path = given.get("file_path") or given.get("path")
    return path if isinstance(path, str) and path != "host" else ""


def _written_by(text: str) -> Tuple[str, str]:
    """The `(name, how)` of a message that is none of a command or a skill
    body: `agent message` for text another agent or session wrote, `system
    message` (host text) for a notice Claude Code wrote, `message` for
    anything else, which is the person's own."""
    opening = text.lstrip()
    tag = _LEADING_TAG.match(text)
    name = tag.group(1) if tag else ""
    if name in _AGENT_TAGS or opening.startswith(_AGENT_OPENINGS):
        return "agent message", ""
    if name in _SYSTEM_TAGS or opening.startswith(_SYSTEM_OPENINGS):
        return "system message", "host"
    return "message", ""


def _first_line(content: Any) -> str:
    """The first line of text of a hook's added context (a list of strings)."""
    items = content if isinstance(content, list) else [content]
    for item in items:
        if isinstance(item, str) and item.strip():
            return item.strip().split("\n", 1)[0]
    return ""


def _starts_with_capture_prompt(path: Path) -> bool:
    """Whether the first message of a session file is the lesson-capture
    prompt."""
    try:
        with open(path, "rb") as handle:
            for raw in handle:
                try:
                    record = json.loads(raw.strip().decode("utf-8-sig"))
                except (ValueError, UnicodeDecodeError, RecursionError):
                    continue
                if isinstance(record, dict) and record.get("type") == "user":
                    return _first_text(record).lstrip().startswith(CAPTURE_PROMPT_HEAD)
    except OSError:
        pass
    return False


def _first_text(record: Dict[str, Any]) -> str:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content
                       if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def _agent_meta(path: Path) -> Tuple[str, Optional[str]]:
    """The agent type of a subagent file and the id of the tool call that
    started it, from its `.meta.json`: `UNKNOWN_AGENT` and None when the
    record is missing or has neither."""
    meta = path.with_name(path.name[: -len(".jsonl")] + ".meta.json")
    try:
        data = json.loads(meta.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError, RecursionError):
        return UNKNOWN_AGENT, None
    if not isinstance(data, dict):
        return UNKNOWN_AGENT, None
    kind = data.get("agentType")
    started = data.get("toolUseId")
    return (kind if isinstance(kind, str) and kind else UNKNOWN_AGENT,
            started if isinstance(started, str) and started else None)


def _link_of(starter: _Starter, manifest: parts.Manifest) -> Optional[parts.Link]:
    """The link of the agent a call started, the first that applies: the
    call's attribution to a shipped skill, a shipped agent or the capture
    worker that made the call, the link of the general-purpose agent that made
    it, or (an upper bound) the last skill loaded in the calling session when
    it is a shipped one."""
    call = starter.call
    for found in (
            parts.link_to("skill", call.attribution or "", True, manifest),
            parts.link_to("agent", starter.agent, True, manifest),
            starter.link,
            parts.link_to("skill", call.last_skill or "", False, manifest)):
        if found is not None:
            return found
    return None


def _price(model: str, usage: Tuple[int, int, int, int, int]) -> Optional[float]:
    inp, out, read, write, hour = usage
    priced = pricelib.price("claude", model, {
        "input": inp, "output": out, "cache_read": read,
        "cache_write": write, "cache_write_1h": hour})
    usd = priced.get("usd")
    return float(usd) if priced.get("state") == pricelib.STATE_PRICED and usd is not None else None


def _reported_by_model(model_usage: Dict[str, Any]) -> Dict[str, int]:
    """The tokens a `cost-state` reports for each model; an entry that is not
    a mapping adds nothing."""
    found: Dict[str, int] = {}
    for model, entry in model_usage.items():
        if isinstance(entry, dict):
            found[str(model)] = sum(_count(entry.get(key)) or 0
                                    for key in _COST_STATE_KEYS)
    return found


def _family_responses(top: _Scan, subagents: List[_Scan]) -> Dict[str, _Response]:
    """Every response of a session family, each once: a response in several
    files of the family belongs to the first of them, the session's own file
    before its subagent files."""
    found: Dict[str, _Response] = {}
    for scan in [top, *subagents]:
        for key, response in scan.responses.items():
            found.setdefault(key, response)
    return found


def _window(run: _CostRun) -> Optional[Tuple[datetime, datetime]]:
    """The span of a run widened by `WINDOW_SLACK`, or None when the record
    gives no usable start and length."""
    if run.start_ms is None or run.duration_ms is None:
        return None
    try:
        start = datetime.fromtimestamp(run.start_ms / 1000, tz=timezone.utc)
        end = start + timedelta(milliseconds=run.duration_ms)
    except (OverflowError, OSError, ValueError):
        return None
    return start - WINDOW_SLACK, end + WINDOW_SLACK


def _counted_by_model(responses: Dict[str, _Response],
                      window: Optional[Tuple[datetime, datetime]]) -> Dict[str, int]:
    """The tokens of the responses in `window` (every response when there is
    none) for each model; a response with no timestamp is outside any window."""
    found: Dict[str, int] = {}
    for response in responses.values():
        if window is not None:
            if response.when is None or not window[0] <= response.when <= window[1]:
                continue
        found[response.model] = found.get(response.model, 0) + sum(response.usage)
    return found


@dataclass
class _Earlier:
    """A cost-state run of an earlier session, a possible restored base."""

    start_ms: Optional[int]
    by_model: Dict[str, int]

    @property
    def total(self) -> int:
        return sum(self.by_model.values())


def _restored_base(reported: int, counted: int, run: _CostRun,
                   candidates: List[_Earlier]) -> Optional[_Earlier]:
    """The latest earlier run whose total fits under `reported` beside
    `counted`: the run restored its cost from it. Only runs that started
    before this one qualify."""
    fits = [c for c in candidates
            if c.total > 0 and reported >= counted + c.total
            and (run.start_ms is None or c.start_ms is None
                 or c.start_ms < run.start_ms)]
    if not fits:
        return None
    return max(fits, key=lambda c: (c.start_ms if c.start_ms is not None else -1,
                                    c.total))


def _reconcile(run: _CostRun, responses: Dict[str, _Response],
               candidates: List[_Earlier]) -> Dict[str, Any]:
    """The reconciliation row of one run against the responses of its family;
    `candidates` are the earlier runs it may have restored its cost from."""
    window = _window(run)
    reported_by = _reported_by_model(run.model_usage)
    counted_by = _counted_by_model(responses, window)
    reported = sum(reported_by.values())
    counted = sum(counted_by.values())
    base = _restored_base(reported, counted, run, candidates)
    if base is not None:
        reported_by = {m: max(0, n - base.by_model.get(m, 0))
                       for m, n in reported_by.items()}
        reported = sum(reported_by.values())
    by_model = {}
    for model in sorted(set(reported_by) | set(counted_by)):
        rep, cnt = reported_by.get(model, 0), counted_by.get(model, 0)
        by_model[model] = {"reported": rep, "counted": cnt, "difference": rep - cnt}
    return {"reported": reported, "counted": counted,
            "difference": reported - counted, "by_model": by_model,
            "windowed": window is not None, "restored": base is not None,
            "restored_base": base.total if base else 0}


def _first_when(path: Path) -> Optional[datetime]:
    """The timestamp of the first record of a file that has a readable one."""
    try:
        with open(path, "rb") as handle:
            for raw in handle:
                try:
                    record = json.loads(raw.strip().decode("utf-8-sig"))
                except (ValueError, UnicodeDecodeError, RecursionError):
                    continue
                moment = _when(record.get("timestamp")) if isinstance(record, dict) else None
                if moment is not None:
                    return moment
    except OSError:
        pass
    return None


def _families(folders: List[Path], cutoff: Optional[datetime]
              ) -> List[Tuple[Path, List[Path]]]:
    """(top-level file, its subagent files) for each session worth reading,
    earliest first; every session when there is no `cutoff`."""
    keep_after = ((cutoff - FILE_AGE_SLACK).timestamp()
                  if cutoff is not None else None)
    found = []
    for folder in folders:
        for top in sessionslib.top_level_transcripts(folder):
            try:
                side = sessionslib.subagent_transcripts(top)
            except OSError:
                side = []
            try:
                newest = max(p.stat().st_mtime for p in [top, *side])
            except OSError:
                continue
            if keep_after is not None and newest < keep_after:
                continue
            found.append((top, side, _first_when(top)))
    floor = datetime.min.replace(tzinfo=timezone.utc)
    found.sort(key=lambda fam: (fam[2] is None, fam[2] or floor, fam[0].name))
    return [(top, side) for top, side, _ in found]


def _project_folders(project: Union[str, Path], all_compass: bool) -> List[List[Path]]:
    if all_compass:
        return [list(folders) for folders, _ in sessionslib.vault_projects()]
    try:
        folder, _ = sessionslib.project_of(project)
    except FileNotFoundError:
        root = Path(project).resolve()
        folder = sessionslib.transcripts_dir(sessionslib.main_checkout(root))
    return [[folder]]


def read_project(project: Union[str, Path], days: int = 7,
                 all_compass: bool = False,
                 now: Optional[datetime] = None) -> Reading:
    """Read the sessions of the project holding `project` (any folder under
    its `.compass` vault, or a project folder without one) and return every
    request made in the last `days` days. `all_compass` reads every project on
    the machine that has a vault. `now` fixes the end of the period: when it
    is given, a request after it is left out."""
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("days must be an integer of at least 1")
    end = now or datetime.now(timezone.utc)
    until = end if now is not None else None
    cutoff = end - timedelta(days=days)
    groups = _project_folders(project, all_compass)
    reading = Reading(days=days, projects=len(groups), period_start=cutoff,
                      period_end=end, all_compass=bool(all_compass))
    manifest = parts.load_manifest()
    claimed: Set[str] = set()
    unpriced: Set[str] = set()
    for folders in groups:
        _read_folders(reading, folders, manifest, cutoff, until, claimed,
                      unpriced, naming=None)
    return _finish(reading, unpriced)


def read_folder(folder: Union[str, Path], days: Optional[int] = None,
                label: Optional[Namer] = None,
                now: Optional[datetime] = None,
                on_request: Optional[Listener] = None) -> Reading:
    """Read the session files of one Claude Code project folder (a
    `projects/<key>/` folder of any config folder, with the subagent files
    beside its sessions) by the rules of `read_project`, and return every
    request made in the last `days` days, or every request when `days` is None.
    `label` is a function `(kind, name, how)` that names each piece of text in
    place of `parts.label` and `on_request` is called with each request and its
    shares (see the module docstring). `now` fixes the end of the period: when
    it is given, a request after it is left out."""
    if days is not None and (isinstance(days, bool)
                             or not isinstance(days, int) or days < 1):
        raise ValueError("days must be None or an integer of at least 1")
    end = now or datetime.now(timezone.utc)
    until = end if now is not None else None
    cutoff = end - timedelta(days=days) if days is not None else None
    reading = Reading(days=days, projects=1, period_start=cutoff,
                      period_end=end, _on_request=on_request)
    unpriced: Set[str] = set()
    _read_folders(reading, [Path(folder)], parts.load_manifest(), cutoff,
                  until, set(), unpriced, label)
    return _finish(reading, unpriced)


def _finish(reading: Reading, unpriced: Set[str]) -> Reading:
    """Put the requests of a reading in time order and name its unpriced
    models."""
    reading.requests.sort(key=lambda r: r.timestamp)
    reading.unpriced_models = sorted(unpriced)
    return reading


def _read_folders(reading: Reading, folders: List[Path],
                  manifest: parts.Manifest, cutoff: Optional[datetime],
                  until: Optional[datetime], claimed: Set[str],
                  unpriced: Set[str], naming: Optional[Namer]) -> None:
    """Read the sessions of the transcript folders of one project into
    `reading`: each top-level file with its subagent files, in the order of
    their first records. `claimed` holds the responses an earlier read already
    counted."""
    earlier_families: List[Tuple[Set[str], List[_Earlier]]] = []
    for top_path, side_paths in _families(folders, cutoff):
        top = _Scan(top_path, manifest=manifest, cutoff=cutoff, skip=claimed,
                    naming=naming)
        kind = CAPTURE_WORKER if top.is_capture else MAIN
        _claim(reading, top, kind, None, cutoff, until, claimed, unpriced)
        starters: Dict[str, _Starter] = {}
        _register(starters, top)
        scans = _read_subagents(reading, side_paths, starters, manifest,
                                cutoff, until, claimed, unpriced, naming)
        subagents = list(scans.values())
        responses = _family_responses(top, subagents)
        runs = sorted(top.cost_runs.values(),
                      key=lambda r: -1 if r.start_ms is None else r.start_ms)
        parent = _fork_parent(responses, earlier_families)
        own: List[_Earlier] = []
        for run in runs:
            reading.reconciliation.append(
                _reconcile(run, responses, own + parent))
            own.append(_Earlier(run.start_ms, _reported_by_model(run.model_usage)))
        earlier_families.append((set(responses), own))


def _register(starters: Dict[str, _Starter], scan: _Scan) -> None:
    """Record the calls of a scanned file that start a subagent, each under its
    tool-use id; the first file to hold a call keeps it."""
    for identifier, call in scan.agent_calls.items():
        starters.setdefault(identifier, _Starter(call, scan.agent, scan.link))


def _read_subagents(reading: Reading, paths: List[Path],
                    starters: Dict[str, _Starter], manifest: parts.Manifest,
                    cutoff: Optional[datetime], until: Optional[datetime],
                    claimed: Set[str], unpriced: Set[str],
                    naming: Optional[Namer]) -> Dict[Path, _Scan]:
    """Scan and count the subagent files of one session, each general-purpose
    agent after the file that holds the call that started it: the agents of
    other types first, in the order given, then each general-purpose agent whose
    call is known, until none is left that can be linked. A file whose call is
    never found is read last, unlinked. Returns the scans by path, in the
    order they were read."""
    metas = {path: _agent_meta(path) for path in paths}
    scans: Dict[Path, _Scan] = {}

    def read_one(path: Path, link: Optional[parts.Link], found: bool) -> None:
        agent = metas[path][0]
        side = _Scan(path, agent, True, manifest, cutoff, claimed, link, naming)
        side.call_found = found
        _claim(reading, side, SUBAGENT, agent, cutoff, until, claimed, unpriced)
        _register(starters, side)
        scans[path] = side

    waiting = []
    for path in paths:
        if metas[path][0] == parts.GENERAL_PURPOSE:
            waiting.append(path)
        else:
            read_one(path, None, False)
    progress = True
    while waiting and progress:
        progress = False
        for path in list(waiting):
            starter = starters.get(metas[path][1] or "")
            if starter is not None:
                waiting.remove(path)
                read_one(path, _link_of(starter, manifest), True)
                progress = True
    for path in waiting:
        read_one(path, None, False)
    return scans


def _fork_parent(responses: Dict[str, _Response],
                 earlier: List[Tuple[Set[str], List[_Earlier]]]) -> List[_Earlier]:
    """The cost-state runs of the earlier session that shares the most
    responses with this one, none when it shares none."""
    best, best_shared = [], 0
    for keys, runs in earlier:
        shared = len(keys.intersection(responses))
        if shared > best_shared:
            best, best_shared = runs, shared
    return best


def _claim(reading: Reading, scan: _Scan, kind: str, agent: Optional[str],
           cutoff: Optional[datetime], until: Optional[datetime],
           claimed: Set[str], unpriced: Set[str]) -> None:
    """Add the requests of one file that no earlier file claimed and that fall
    in the period (after `cutoff` when it is given, and not after `until` when
    it is given), and share each out over the parts of its context."""
    reading.files += 1
    session = reading.files - 1
    reading.skipped_lines += scan.skipped
    reading.unknown_records += scan.unknown
    before = len(reading.requests)
    for key, response in scan.responses.items():
        if key in claimed:
            continue
        claimed.add(key)
        inp, out, read, write, hour = response.usage
        if response.when is None:
            reading.undated_requests += 1
            continue
        if (cutoff is not None and response.when < cutoff) \
                or (until is not None and response.when > until):
            continue
        cost = _price(response.model, response.usage)
        if cost is None:
            unpriced.add(response.model)
        request = Request(
            timestamp=response.when, model=response.model, kind=kind,
            agent_type=agent, input_tokens=inp, output_tokens=out,
            cache_read_tokens=read, cache_write_tokens=write,
            cache_write_1h_tokens=hour, cost_usd=cost, response_id=key,
            file=scan.path, session=session, skill=response.skill)
        reading.requests.append(request)
        split = _shares(scan, response, request)
        carried, measured = None, None
        if split is None:
            reading.unsplit_requests += 1
            shares = _unsplit_shares(request)
        else:
            shares, measured = split
            text = response.context
            carried = set(text.old) | set(text.new)
            for result in text.new_results:
                if result.replayed:
                    continue
                if result.tokens is None:
                    reading.results_estimated += 1
                else:
                    reading.results_measured += 1
        reading.add_shares(request, shares, carried, measured)
        if reading._on_request is not None:
            reading._on_request(request, shares)
    for response in scan.responses.values():
        response.context = None
    if (scan.subagent and scan.agent == parts.GENERAL_PURPOSE
            and len(reading.requests) > before):
        reading.agents_read += 1
        reading.agents_called += scan.call_found
        if scan.link is not None:
            if scan.link.exact:
                reading.agents_exact += 1
            else:
                reading.agents_bound += 1


def _unsplit_shares(request: Request) -> Dict[parts.Label, List[float]]:
    """All the tokens of a request under the part `UNSPLIT`."""
    return {parts.Label(parts.GROUP_OTHER, UNSPLIT): [
        float(request.input_tokens), float(request.output_tokens),
        float(request.cache_read_tokens),
        float(request.cache_write_tokens + request.cache_write_1h_tokens)]}


def _shares(scan: _Scan, response: _Response, request: Request
            ) -> Optional[Tuple[Dict[parts.Label, List[float]],
                                Dict[parts.Label, float]]]:
    """The tokens of one request by label `[input, output, cache read, cache
    write]` and, by label, the part of them that rests on measured command
    output; None when the request has no context to share over. Cache reads go
    to the text already in context, input and cache writes to the text added
    since the last request (all of it when the request read nothing from the
    cache), each in proportion to characters, except that a measured result
    takes its measured tokens (`_share_side`). Output goes to the label of a
    response of the session, which carries the session's group."""
    text = response.context
    if text is None:
        return None
    write = request.cache_write_tokens + request.cache_write_1h_tokens
    whole = dict(text.old)
    for label, size in text.new.items():
        whole[label] = whole.get(label, 0) + size
    results = text.old_results + text.new_results
    if text.new and request.cache_read_tokens > 0:
        fresh, fresh_results = text.new, text.new_results
    else:
        fresh, fresh_results = whole, results
    kept, kept_results = (text.old, text.old_results) if text.old \
        else (whole, results)
    shares: Dict[parts.Label, List[float]] = {}
    measured: Dict[parts.Label, float] = {}
    _share_side(shares, measured, ((0, request.input_tokens), (3, write)),
                fresh, fresh_results)
    _share_side(shares, measured, ((2, request.cache_read_tokens),),
                kept, kept_results)
    if request.output_tokens:
        found = scan.context.label("other", "response", "")
        if found is not None:
            shares.setdefault(found, [0.0, 0.0, 0.0, 0.0])[1] += request.output_tokens
    return shares, measured


def _share_side(shares: Dict[parts.Label, List[float]],
                measured: Dict[parts.Label, float],
                counts: Tuple[Tuple[int, int], ...],
                chars: Dict[parts.Label, int],
                results: List[_Result]) -> None:
    """Share the token counts `(kind index, count)` of one side of a request
    over its text, adding to `shares` and, for measured text, to `measured`.
    A measured result takes its measured tokens; the rest of the count goes to
    the unmeasured characters, label by label. Measured tokens above the count
    are scaled down to it and leave the unmeasured text nothing; with no
    unmeasured text, the measured results share the whole count by their
    tokens."""
    count = sum(kind_count for _, kind_count in counts)
    if count <= 0:
        return
    held: Dict[parts.Label, float] = {}
    rest = dict(chars)
    for result in results:
        if result.tokens is not None:
            held[result.label] = held.get(result.label, 0.0) + result.tokens
            rest[result.label] = rest.get(result.label, 0) - result.chars
    rest = {label: size for label, size in rest.items() if size > 0}
    unmeasured = sum(rest.values())
    total = sum(held.values())
    if unmeasured <= 0 and total <= 0:
        return
    if unmeasured > 0:
        base = max(count, total)
        left = 1.0 - min(total, count) / count
    else:
        base, left = total, 0.0
    for index, kind_count in counts:
        if kind_count <= 0:
            continue
        for label, tokens_held in held.items():
            amount = kind_count * tokens_held / base
            shares.setdefault(label, [0.0, 0.0, 0.0, 0.0])[index] += amount
            measured[label] = measured.get(label, 0.0) + amount
        if left > 0:
            for label, size in rest.items():
                shares.setdefault(label, [0.0, 0.0, 0.0, 0.0])[index] += (
                    kind_count * left * size / unmeasured)
