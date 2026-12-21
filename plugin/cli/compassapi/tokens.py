"""Token reading: every request of a project's Claude Code sessions, counted once, with exact tokens and list-price cost.

`read_project(project, days=7, all_compass=False)` reads the session files
Claude Code keeps for a project (its top-level sessions and the subagent files
beside them) and returns a `Reading`. Nothing leaves the machine and nothing
is written.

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

Reconciliation. For each top-level session that wrote a `cost-state` record,
`reconciliation` holds the tokens of the last one (`reported`), the tokens
counted for that session and its subagent files (`counted`) and their
difference.

A line that does not parse is counted in `skipped_lines`, a record of a type
the reader does not know in `unknown_records`; neither stops the reading.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import pricelib
import sessionslib
from commands import capture_worker

MAIN = "main"
SUBAGENT = "subagent"
CAPTURE_WORKER = "capture-worker"
UNKNOWN_AGENT = "unknown"
UNKNOWN_MODEL = "unknown"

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

_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens",
               "cache_creation_input_tokens")
_COST_STATE_KEYS = ("inputTokens", "outputTokens", "cacheReadInputTokens",
                    "cacheCreationInputTokens")


@dataclass(frozen=True)
class Request:
    """One API request with its exact tokens. `cache_write_tokens` holds the
    5-minute cache writes and `cache_write_1h_tokens` the 1-hour ones;
    `cost_usd` is None when the model has no rate. `response_id` and `file`
    locate the request in its session file and stay out of every printed
    form."""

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
    days: int = 7
    projects: int = 1
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
    files: int = 0
    skipped_lines: int = 0
    unknown_records: int = 0
    undated_requests: int = 0
    unpriced_models: List[str] = field(default_factory=list)
    reconciliation: List[Dict[str, int]] = field(default_factory=list)

    @property
    def totals(self) -> Dict[str, int]:
        """The exact token totals of every request in the period."""
        return _sum_requests(self.requests)

    @property
    def cost_usd(self) -> Optional[float]:
        """The list-price cost of the priced requests; None when none is
        priced."""
        return _sum_cost(self.requests)

    def by_kind(self) -> Dict[str, Dict[str, Any]]:
        """Totals and cost per session kind that made a request."""
        found: Dict[str, Dict[str, Any]] = {}
        for kind in (MAIN, SUBAGENT, CAPTURE_WORKER):
            chosen = [r for r in self.requests if r.kind == kind]
            if chosen:
                found[kind] = {"totals": _sum_requests(chosen),
                               "cost_usd": _sum_cost(chosen)}
        return found

    def as_dict(self) -> Dict[str, Any]:
        """The reading as plain JSON values: the totals, the cost, the counts
        of what was skipped; no path, session id or message text."""
        return {
            "days": self.days,
            "projects": self.projects,
            "period": {"from": _iso(self.period_start),
                       "to": _iso(self.period_end)},
            "files": self.files,
            "totals": self.totals,
            "cost_usd": self.cost_usd,
            "by_kind": self.by_kind(),
            "unpriced_models": list(self.unpriced_models),
            "skipped_lines": self.skipped_lines,
            "unknown_records": self.unknown_records,
            "undated_requests": self.undated_requests,
            "reconciliation": [dict(row) for row in self.reconciliation],
        }


def _iso(moment: Optional[datetime]) -> Optional[str]:
    return moment.isoformat() if moment else None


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


def _first_text(record: Dict[str, Any]) -> str:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content
                       if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


@dataclass
class _Response:
    when: Optional[datetime]
    model: str
    usage: Tuple[int, int, int, int, int]


class _Scan:
    """One pass over a session file: its responses by id in file order, the
    last `cost-state` model usage, the time of its first record and whether
    its first message is the lesson-capture prompt."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.responses: Dict[str, _Response] = {}
        self.cost_state: Optional[Dict[str, Any]] = None
        self.first_when: Optional[datetime] = None
        self.is_capture = False
        self.skipped = 0
        self.unknown = 0
        self._seen_user = False
        try:
            with open(path, "rb") as handle:
                for number, raw in enumerate(handle):
                    self._line(raw, number)
        except OSError:
            pass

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
        if self.first_when is None:
            self.first_when = _when(record.get("timestamp"))
        if kind == "user" and not self._seen_user:
            self._seen_user = True
            self.is_capture = _first_text(record).lstrip().startswith(CAPTURE_PROMPT_HEAD)
        elif kind == "cost-state" and isinstance(record.get("modelUsage"), dict):
            self.cost_state = record["modelUsage"]
        elif kind == "assistant":
            self._assistant(record, number)

    def _assistant(self, record: Dict[str, Any], number: int) -> None:
        message = record.get("message")
        if not isinstance(message, dict):
            return
        usage = _usage_of(message)
        if usage is None:
            return
        key = message.get("id")
        if not isinstance(key, str) or not key:
            key = record.get("requestId")
        if not isinstance(key, str) or not key:
            key = f"line-{number}@{self.path.name}"
        model = message.get("model")
        model = model if isinstance(model, str) and model else UNKNOWN_MODEL
        earlier = self.responses.get(key)
        when = earlier.when if earlier and earlier.when else _when(record.get("timestamp"))
        self.responses[key] = _Response(when, model, usage)


def _agent_type(path: Path) -> str:
    meta = path.with_name(path.name[: -len(".jsonl")] + ".meta.json")
    try:
        data = json.loads(meta.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError, RecursionError):
        return UNKNOWN_AGENT
    kind = data.get("agentType") if isinstance(data, dict) else None
    return kind if isinstance(kind, str) and kind else UNKNOWN_AGENT


def _price(model: str, usage: Tuple[int, int, int, int, int]) -> Optional[float]:
    inp, out, read, write, hour = usage
    priced = pricelib.price("claude", model, {
        "input": inp, "output": out, "cache_read": read,
        "cache_write": write, "cache_write_1h": hour})
    usd = priced.get("usd")
    return float(usd) if priced.get("state") == pricelib.STATE_PRICED and usd is not None else None


def _reported_tokens(model_usage: Dict[str, Any]) -> int:
    total = 0
    for entry in model_usage.values():
        if isinstance(entry, dict):
            total += sum(_count(entry.get(key)) or 0 for key in _COST_STATE_KEYS)
    return total


def _families(folders: List[Path], cutoff: datetime) -> List[Tuple[_Scan, List[_Scan]]]:
    """(top-level scan, its subagent scans) for each session worth reading,
    earliest first."""
    keep_after = (cutoff - FILE_AGE_SLACK).timestamp()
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
            if newest < keep_after:
                continue
            found.append((_Scan(top), [_Scan(p) for p in side]))
    floor = datetime.min.replace(tzinfo=timezone.utc)
    found.sort(key=lambda fam: (fam[0].first_when is None,
                                fam[0].first_when or floor, fam[0].path.name))
    return found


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
    the machine that has a vault. `now` fixes the end of the period."""
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("days must be an integer of at least 1")
    end = now or datetime.now(timezone.utc)
    cutoff = end - timedelta(days=days)
    groups = _project_folders(project, all_compass)
    reading = Reading(days=days, projects=len(groups), period_start=cutoff,
                      period_end=end)
    claimed = set()
    unpriced = set()
    for folders in groups:
        for top, subagents in _families(folders, cutoff):
            counted = _claim(reading, top, subagents, cutoff, claimed, unpriced)
            if top.cost_state is not None:
                reported = _reported_tokens(top.cost_state)
                reading.reconciliation.append({
                    "reported": reported, "counted": counted,
                    "difference": reported - counted})
    reading.requests.sort(key=lambda r: r.timestamp)
    reading.unpriced_models = sorted(unpriced)
    return reading


def _claim(reading: Reading, top: _Scan, subagents: List[_Scan],
           cutoff: datetime, claimed: set, unpriced: set) -> int:
    """Add the requests of a session and its subagents that no earlier file
    claimed and that fall in the period; return the tokens of every response
    the session claimed, in the period or not."""
    counted = 0
    for scan in [top, *subagents]:
        is_top = scan is top
        kind = (CAPTURE_WORKER if scan.is_capture else MAIN) if is_top else SUBAGENT
        agent = None if is_top else _agent_type(scan.path)
        reading.files += 1
        reading.skipped_lines += scan.skipped
        reading.unknown_records += scan.unknown
        for key, response in scan.responses.items():
            if key in claimed:
                continue
            claimed.add(key)
            inp, out, read, write, hour = response.usage
            counted += inp + out + read + write + hour
            if response.when is None:
                reading.undated_requests += 1
                continue
            if response.when < cutoff:
                continue
            cost = _price(response.model, response.usage)
            if cost is None:
                unpriced.add(response.model)
            reading.requests.append(Request(
                timestamp=response.when, model=response.model, kind=kind,
                agent_type=agent, input_tokens=inp, output_tokens=out,
                cache_read_tokens=read, cache_write_tokens=write,
                cache_write_1h_tokens=hour, cost_usd=cost, response_id=key,
                file=scan.path))
    return counted
