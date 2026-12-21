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
"""

import json
import math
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
    reconciliation: List[Dict[str, Any]] = field(default_factory=list)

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


@dataclass
class _CostRun:
    """The last `cost-state` record of one process run: its start and length
    in milliseconds (None when absent or not a count) and its model usage."""

    start_ms: Optional[int]
    duration_ms: Optional[int]
    model_usage: Dict[str, Any]


class _Scan:
    """One pass over a session file: its responses by id in file order, its
    `cost-state` runs (the last record of each distinct `startTime`), the time of its first record and whether
    its first message is the lesson-capture prompt."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.responses: Dict[str, _Response] = {}
        self.cost_runs: Dict[Optional[int], _CostRun] = {}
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
            start = _millis(record.get("startTime"))
            self.cost_runs[start] = _CostRun(
                start, _millis(record.get("totalDuration")), record["modelUsage"])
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
        earlier_families: List[Tuple[set, List[_Earlier]]] = []
        for top, subagents in _families(folders, cutoff):
            _claim(reading, top, subagents, cutoff, claimed, unpriced)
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
    reading.requests.sort(key=lambda r: r.timestamp)
    reading.unpriced_models = sorted(unpriced)
    return reading


def _fork_parent(responses: Dict[str, _Response],
                 earlier: List[Tuple[set, List[_Earlier]]]) -> List[_Earlier]:
    """The cost-state runs of the earlier session that shares the most
    responses with this one, none when it shares none."""
    best, best_shared = [], 0
    for keys, runs in earlier:
        shared = len(keys.intersection(responses))
        if shared > best_shared:
            best, best_shared = runs, shared
    return best


def _claim(reading: Reading, top: _Scan, subagents: List[_Scan],
           cutoff: datetime, claimed: set, unpriced: set) -> None:
    """Add the requests of a session and its subagents that no earlier file
    claimed and that fall in the period."""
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
