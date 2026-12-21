"""What a dispatched task cost: tokens from a route row, dollars from a vendor
rate table.

A route log row names the family, the model, the agent and the task; the
tokens come from the child that did the work. Each family reports usage in
its own shape: Claude prints a `total_cost_usd` result envelope, codex prints
`token_count` events, Kimi prints `usage` records, and a dsh child prints
nothing, so its tokens are summed from the zstd session log a row names.
`usage_of` reads the shape a row carries, and `read_dsh_session` decompresses
a dsh log through a small `node` helper, because Python before 3.14 has no zstd
module. A row that names no usage and no session stays unknown.

`price` turns a normalized usage into dollars. The rate table is data below,
with the vendor page each figure was read from and the date it was read. A
model outside the table is `unpriced`, never zero: a report that charges an
unknown model zero makes the cheapest family look free. A Kimi run is
`unpriced` too, because Kimi Code bills subscription quota and publishes no
readable per-token price. A Gemini run is `unpriced` because its usage output
is not parsed. A model with no usage report is `tokens: unknown`, which is a
different word from zero.

The DeepSeek table has a peak and an off-peak rate. Peak hours are 01:00 to
04:00 and 06:00 to 10:00 UTC, Monday through Friday; every other hour is
off-peak. The window is read from the route row's timestamp, so a run that
carries no readable timestamp is `unknown` rather than silently cheap. Chinese
public holidays are not modeled.

`summarize` groups priced rows by family, model and agent for the `routing`
command: the task count, the known tokens, the dollars, and the models it
could not price.
"""

import datetime
import json
import math
import shutil
import subprocess
from pathlib import Path

import routinglib
import sensorlib

# The date the DeepSeek, OpenAI and Kimi prices below were read from their
# vendor pages.
PRICES_READ = "2026-12-04"

# The date the Anthropic prices below were read from their vendor page.
ANTHROPIC_PRICES_READ = "2026-12-21"

# The read date of each vendor whose table differs from `PRICES_READ`.
VENDOR_PRICES_READ = {"anthropic": ANTHROPIC_PRICES_READ}

# The vendor pages behind the rate table.
DEEPSEEK_PRICES_URL = "https://api-docs.deepseek.com/quick_start/pricing"
OPENAI_PRICES_URL = "https://developers.openai.com/api/docs/pricing"
ANTHROPIC_PRICES_URL = (
    "https://platform.claude.com/docs/en/about-claude/pricing")
KIMI_SUBSCRIPTION_URL = "https://www.kimi.com/en/help/kimi-code/benefits"

# USD per 1M tokens.
#
# DeepSeek, read 2026-12-04 from
# https://api-docs.deepseek.com/quick_start/pricing
# "Model prices are listed per 1M tokens": deepseek-flash cache hit $0.006
# peak and $0.003 off-peak, cache miss $0.30 peak and $0.15 off-peak, output
# $1.20 peak and $0.60 off-peak; deepseek-v4-pro cache hit $0.044 and $0.022,
# cache miss $1.32 and $0.66, output $3.96 and $1.98. The vendor bills a
# retired alias of deepseek-v4-flash as Flash, so both names resolve to the
# Flash row below.
#
# OpenAI, read 2026-12-04 from
# https://developers.openai.com/api/docs/pricing
# gpt-6-astra: short context input $10.00, output $50.00, cached input $1.00,
# 30m cache writes $12.50 and 12h cache writes $25.00; long context (input
# over 272K tokens) input $20.00, output $75.00 and cached input $2.00. The
# long context column publishes no cache write price, so a long context write
# is unknown rather than charged as fresh input.
#
# Anthropic, read 2026-12-21 from
# https://platform.claude.com/docs/en/about-claude/pricing
# "Model pricing" table, columns base input, 5m cache writes, 1h cache
# writes, cache hits and refreshes, output:
# Claude Fable 5.2: $8, $10, $16, $0.20, $40.
# Claude Opus 5.6 and Claude Opus 5.5: $4, $5, $8, $0.20, $20.
# Claude Sonnet 5.6 and Claude Sonnet 5.5: $2, $2.50, $4, $0.10, $10.
# Claude Haiku 5.5, prompts up to 100,000 tokens: $0.10, $0.125, $0.20,
# $0.01, $0.50; prompts over 100,000 tokens: $0.50, $0.625, $1, $0.05, $2.50.
# "Long context pricing": a Haiku 5.5 prompt's length counts all of its input
# tokens, cache reads and cache writes included, and each request is priced
# on its own.
PRICES = {
    "deepseek-flash": {
        "vendor": "deepseek",
        "peak": {
            "input": 0.30,
            "cache_read": 0.006,
            "cache_write": 0.30,
            "output": 1.20,
        },
        "off_peak": {
            "input": 0.15,
            "cache_read": 0.003,
            "cache_write": 0.15,
            "output": 0.60,
        },
    },
    "deepseek-v4-pro": {
        "vendor": "deepseek",
        "peak": {
            "input": 1.32,
            "cache_read": 0.044,
            "cache_write": 1.32,
            "output": 3.96,
        },
        "off_peak": {
            "input": 0.66,
            "cache_read": 0.022,
            "cache_write": 0.66,
            "output": 1.98,
        },
    },
    "gpt-6-astra": {
        "vendor": "openai",
        "short": {
            "input": 10.0,
            "cache_read": 1.0,
            # The 30m write column; the 12h write is $25.00.
            "cache_write": 12.50,
            "output": 50.0,
        },
        "long": {
            "input": 20.0,
            "cache_read": 2.0,
            "output": 75.0,
        },
    },
    "claude-fable-5-2": {
        "vendor": "anthropic",
        "input": 8.0,
        "output": 40.0,
        "cache_read": 0.20,
        "cache_write": 10.0,
        "cache_write_1h": 16.0,
    },
    "claude-opus-5-6": {
        "vendor": "anthropic",
        "input": 4.0,
        "output": 20.0,
        "cache_read": 0.20,
        "cache_write": 5.0,
        "cache_write_1h": 8.0,
    },
    "claude-opus-5-5": {
        "vendor": "anthropic",
        "input": 4.0,
        "output": 20.0,
        "cache_read": 0.20,
        "cache_write": 5.0,
        "cache_write_1h": 8.0,
    },
    "claude-sonnet-5-5": {
        "vendor": "anthropic",
        "input": 2.0,
        "output": 10.0,
        "cache_read": 0.10,
        "cache_write": 2.50,
        "cache_write_1h": 4.0,
    },
    "claude-sonnet-5-6": {
        "vendor": "anthropic",
        "input": 2.0,
        "output": 10.0,
        "cache_read": 0.10,
        "cache_write": 2.50,
        "cache_write_1h": 4.0,
    },
    "claude-haiku-5-5": {
        "vendor": "anthropic",
        # A prompt (input, cache reads and cache writes) over this many
        # tokens pays the long column.
        "long_context_over": 100_000,
        "short": {
            "input": 0.10,
            "output": 0.50,
            "cache_read": 0.01,
            "cache_write": 0.125,
            "cache_write_1h": 0.20,
        },
        "long": {
            "input": 0.50,
            "output": 2.50,
            "cache_read": 0.05,
            "cache_write": 0.625,
            "cache_write_1h": 1.0,
        },
    },
}

# Model ids as each log and the model policy spell them, resolved to the row
# above. A retired or provider-prefixed name is the same model and the same
# price.
MODEL_ALIASES = {
    "deepseek-flash": "deepseek-flash",
    "deepseek-v4-flash": "deepseek-flash",
    "deepseek-v4-flash-vision-exp": "deepseek-flash",
    "deepseek-v4.1-flash-1017": "deepseek-flash",
    "deepseek-official/deepseek-v4-flash": "deepseek-flash",
    "deepseek-v4-pro": "deepseek-v4-pro",
    "deepseek-pro": "deepseek-v4-pro",
    "deepseek-official/deepseek-v4-pro": "deepseek-v4-pro",
    "gpt-6-astra": "gpt-6-astra",
    "claude-opus-5-5": "claude-opus-5-5",
    "claude-opus-5.5": "claude-opus-5-5",
    "claude-sonnet-5-5": "claude-sonnet-5-5",
    "claude-sonnet-5.5": "claude-sonnet-5-5",
    "claude-fable-5-2": "claude-fable-5-2",
    "claude-fable-5.2": "claude-fable-5-2",
    "claude-opus-5-6": "claude-opus-5-6",
    "claude-opus-5.6": "claude-opus-5-6",
    "claude-sonnet-5-6": "claude-sonnet-5-6",
    "claude-sonnet-5.6": "claude-sonnet-5-6",
    "claude-haiku-5-5": "claude-haiku-5-5",
    "claude-haiku-5.5": "claude-haiku-5-5",
}

# A bare Claude family name, as the model policy writes it. It names whichever
# model of that family the rate table prices. A family with no row is absent
# here and prices as unpriced, with a reason naming the family.
CLAUDE_FAMILY_ALIASES = {
    "sonnet": "claude-sonnet-5-5",
    "claude-sonnet": "claude-sonnet-5-5",
    "opus": "claude-opus-5-5",
    "claude-opus": "claude-opus-5-5",
    "haiku": "claude-haiku-5-5",
    "claude-haiku": "claude-haiku-5-5",
}
CLAUDE_FAMILY_NAMES = frozenset(
    ("sonnet", "opus", "haiku", "claude-sonnet", "claude-opus", "claude-haiku"))

# The context switch in OpenAI's table: a request above this many input
# tokens pays the long context column.
OPENAI_LONG_CONTEXT = 272_000

# Attempt state words. A priced row carries dollars, an unpriced row has no
# published rate, and an unknown row has no token report to apply a rate to.
STATE_PRICED = "priced"
STATE_UNPRICED = "unpriced"
STATE_UNKNOWN = "unknown"

# The usage fields each normalized count reads, most specific first. The
# same count arrives spelled differently by dsh, codex, Kimi and Claude.
_USAGE_KEYS = {
    "input": (
        "input", "input_tokens", "inputTokens", "prompt_tokens",
        "promptTokens", "inputOther",
    ),
    "cache_read": (
        "cache_read", "cache_read_tokens", "cacheReadTokens",
        "cache_read_input_tokens", "cached_input_tokens", "inputCacheRead",
        "cached_tokens", "cacheRead",
    ),
    "cache_write": (
        "cache_write", "cache_write_tokens", "cacheWriteTokens",
        "cache_creation_input_tokens", "cacheCreationInputTokens",
        "inputCacheCreation", "cache_write_input_tokens", "cacheCreation",
    ),
    "cache_write_1h": (
        "cache_write_1h", "cache_write_1h_tokens",
        "cache_creation_1h_tokens",
    ),
    "output": (
        "output", "output_tokens", "outputTokens", "completion_tokens",
        "completionTokens",
    ),
    "total": ("total", "total_tokens", "totalTokens", "total_token_usage"),
    "cost_usd": ("cost_usd", "total_cost_usd", "costUSD", "cost"),
}

# The row keys a structured child's output may travel under.
_TEXT_KEYS = ("stdout", "output", "result", "report_text", "text")

# The row keys naming a dsh session log.
_SESSION_KEYS = ("session", "session_file", "session_path", "session_log")

# The Node reader for a dsh session. The log is a run of zstd frames; Node
# decompresses each frame from its magic bytes and ignores the trailing data a
# slice carries, so every frame in the run reaches stdout as JSON lines.
DSH_READER = r"""const fs = require('fs');
const zlib = require('zlib');
let file;
try { file = process.argv[1]; } catch (e) { process.exit(2); }
let buffer;
try { buffer = fs.readFileSync(file); } catch (e) { process.exit(2); }
const magic = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);
let text = '';
let at = buffer.indexOf(magic, 0);
while (at !== -1) {
  try {
    text += zlib.zstdDecompressSync(buffer.subarray(at)).toString('utf8');
    if (text.length && text[text.length - 1] !== '\n') text += '\n';
  } catch (e) { /* not a frame start */ }
  at = buffer.indexOf(magic, at + 4);
}
if (!text) text = buffer.toString('utf8');
process.stdout.write(text);
"""

# How long the Node reader may take on one session log.
READ_TIMEOUT_SECONDS = 60


def _number(value):
    """`value` as a non-negative int or float, or None. A bool, a negative,
    NaN or an infinity is not a token count or a dollar figure."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if not math.isfinite(value) or value < 0:
            return None
    except (OverflowError, ValueError):
        return None
    return value


def _count(value):
    """`value` as a non-negative int, or None."""
    number = _number(value)
    return int(number) if number is not None else None


def canonical_model(model):
    """The rate table key for a logged model id, or None when the id is not a
    string with a non-empty name. A provider prefix and a context suffix are
    part of the logged spelling, not a different model."""
    if not isinstance(model, str):
        return None
    text = model.strip().lower()
    if not text:
        return None
    if text.endswith("]") and "[" in text:
        text = text[:text.rindex("[")]
    if text in MODEL_ALIASES:
        return MODEL_ALIASES[text]
    tail = text.rsplit("/", 1)[-1]
    if tail in MODEL_ALIASES:
        return MODEL_ALIASES[tail]
    return text


def _first_field(source, keys):
    """The first field of `keys` in `source` that holds a value."""
    for key in keys:
        if key in source and source[key] is not None:
            return source[key]
    return None


def _normalize_once(value):
    """`value` as a usage dict, or None when it carries no count and no cost."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        count = _count(value)
        return {"total": count} if count is not None else None
    if isinstance(value, (list, tuple)):
        merged = None
        for item in value:
            merged = _merge_usage(merged, _normalize_once(item))
        return merged
    if not isinstance(value, dict):
        return None
    usage = {}
    for name, keys in _USAGE_KEYS.items():
        raw = _first_field(value, keys)
        if name == "cost_usd":
            number = _number(raw)
            if number is not None:
                usage["cost_usd"] = float(number)
            continue
        count = _count(raw)
        if count is not None:
            usage[name] = count
    # OpenAI's `cached_input_tokens` (and its `cached_tokens` alias) is a
    # subset of `input_tokens`, not a second bucket, so the uncached input is
    # the remainder. dsh's and Claude's cache read fields are already
    # separate buckets.
    if (("cached_input_tokens" in value or "cached_tokens" in value)
            and "input" in usage and "cache_read" in usage):
        usage["input"] = max(0, usage["input"] - usage["cache_read"])
    return usage or None


def normalize_usage(value):
    """A usage dict with the counts this module prices, or None.

    Counts are `input` (uncached prompt tokens), `cache_read`, `cache_write`,
    `cache_write_1h`, `output` and an optional `total`; `cost_usd` is the
    child's own dollar figure when it reports one. A negative or non-numeric
    count is left out, so a damaged field costs its own value only. A list is
    summed, and a bare number is a total.
    """
    return _normalize_once(value)


def _merge_usage(base, extra):
    """`base` and `extra` added field by field. A count present in both is
    summed; `cost_usd` keeps the first reported figure, and the first known
    `total` is kept unless both carry one, in which case they are summed."""
    if not extra:
        return base
    if not base:
        return dict(extra)
    merged = dict(base)
    for key, value in extra.items():
        if key == "cost_usd":
            if "cost_usd" not in merged:
                merged["cost_usd"] = value
        elif key == "total":
            if "total" in merged:
                merged["total"] += value
            else:
                merged["total"] = value
        elif key in merged:
            merged[key] += value
        else:
            merged[key] = value
    return merged


def total_tokens(usage):
    """The total token count of a normalized usage, or None when there is no
    count at all. The child's own total wins; otherwise the counts are added."""
    if not isinstance(usage, dict):
        return None
    total = _count(usage.get("total"))
    if total is not None:
        return total
    known = False
    summed = 0
    for key in ("input", "cache_read", "cache_write", "cache_write_1h",
                "output"):
        if key not in usage:
            continue
        count = _count(usage.get(key))
        if count is None:
            continue
        known = True
        summed += count
    return summed if known else None


def parse_claude(text):
    """Usage from a `claude -p --output-format json` result envelope, read
    through `sensorlib.parse_result`, the parser the CLI already uses. None
    when the text is not one complete envelope."""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        event = sensorlib.parse_result(text)
    except (sensorlib.NoResultEvent, ValueError, TypeError):
        return None
    except Exception:
        return None
    usage = {
        "input": event.input_tokens,
        "output": event.output_tokens,
        "cache_read": event.cache_read_tokens,
        "cache_write": event.cache_creation_tokens,
        "cost_usd": event.cost_usd,
    }
    return normalize_usage(usage)


def parse_codex(text):
    """Usage from codex `--json` lines.

    A `token_count` event carries a cumulative `total_token_usage` and a
    `last_token_usage`; the last cumulative total is the run's usage, and the
    last-turn figures are summed only when no cumulative total appears. A
    `turn_context` line names the model. None when no usage event appears.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    total = None
    last = None
    model = None
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, TypeError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            payload = event
        kind = payload.get("type") or event.get("type")
        if kind == "turn_context":
            name = payload.get("model") or event.get("model")
            if isinstance(name, str) and name.strip():
                model = name
            continue
        if kind != "token_count":
            continue
        info = payload.get("info")
        candidates = []
        if isinstance(info, dict):
            candidates.append(info)
        candidates.append(payload)
        for candidate in candidates:
            cumulative = candidate.get("total_token_usage")
            if isinstance(cumulative, dict):
                total = normalize_usage(cumulative)
                break
            turn = candidate.get("last_token_usage")
            if isinstance(turn, dict):
                last = _merge_usage(last, normalize_usage(turn))
    usage = total or last
    if usage and model:
        usage = dict(usage)
        usage["model"] = model
    return usage


def parse_kimi(text):
    """Usage from Kimi `stream-json` lines. A `usage` record is incremental,
    so every record is added; a line naming a model keeps the last name."""
    if not isinstance(text, str) or not text.strip():
        return None
    summed = None
    model = None
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, TypeError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        name = event.get("model") or event.get("modelAlias")
        if isinstance(name, str) and name.strip():
            model = name
        records = []
        if isinstance(event.get("usage"), dict):
            records.append(event["usage"])
        else:
            message = event.get("message")
            if (isinstance(message, dict)
                    and isinstance(message.get("usage"), dict)):
                records.append(message["usage"])
        for record in records:
            summed = _merge_usage(summed, normalize_usage(record))
    if summed and model:
        summed = dict(summed)
        summed["model"] = model
    return summed


def parse_dsh_text(text):
    """Usage from decompressed dsh session JSON lines: every
    `assistant/message` usage is added, and the `request/context` event names
    the model. None when no assistant message appears."""
    if not isinstance(text, str) or not text.strip():
        return None
    summed = None
    model = None
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, TypeError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "request/context":
            name = event.get("model")
            if isinstance(name, str) and name.strip():
                model = name
            continue
        if event.get("type") != "assistant/message":
            continue
        summed = _merge_usage(summed, normalize_usage(event.get("usage")))
    if summed and model:
        summed = dict(summed)
        summed["model"] = model
    return summed


def _node_executable(node):
    """The node interpreter to run, or None. `node` may be a callable lookup
    (the shape `shutil.which` has) or an already resolved path."""
    if callable(node):
        try:
            return node("node")
        except Exception:
            return None
    if isinstance(node, str) and node.strip():
        return node
    try:
        return shutil.which("node")
    except Exception:
        return None


def read_dsh_session(path, node=None, timeout=None):
    """The usage a dsh session log holds, or None.

    The log is a multi-frame zstd file Python before 3.14 cannot read, so a small
    `node` helper decompresses it. A missing file, a missing node or a helper
    that fails all read as None, which the caller records as unknown tokens.
    """
    if not isinstance(path, (str, Path)):
        return None
    try:
        log = Path(path)
        if not log.is_file():
            return None
    except (OSError, ValueError):
        return None
    executable = _node_executable(node)
    if not executable:
        return None
    try:
        proc = subprocess.run(
            [executable, "-e", DSH_READER, str(log)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout or READ_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    if proc.returncode != 0:
        return None
    return parse_dsh_text(proc.stdout)


def usage_from_text(family, text):
    """Usage parsed from a child's structured output for `family`, or None."""
    name = family.lower() if isinstance(family, str) else ""
    if name == "claude":
        return parse_claude(text)
    if name == "chatgpt":
        return parse_codex(text)
    if name == "kimi":
        return parse_kimi(text)
    if name == "deepseek":
        return parse_dsh_text(text)
    return None


def _read_report(row, base_dir):
    """The report file a row names, as text, or None."""
    report = row.get("report")
    if not isinstance(report, str) or not report.strip() or base_dir is None:
        return None
    try:
        path = Path(report)
        if not path.is_absolute():
            path = Path(base_dir) / path
        return path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return None


def usage_of(row, node=None, base_dir=None):
    """The usage a route row carries, or None when it reports none.

    The row's own `usage` object, its token fields and its structured output
    are read first; a report file and a dsh session log named by the row are
    the fallback. Every absent or unreadable source yields None rather than a
    zero, so a run nobody measured is never charged nothing.
    """
    if not isinstance(row, dict):
        return None
    usage = None
    if isinstance(row.get("usage"), dict):
        usage = _merge_usage(usage, normalize_usage(row["usage"]))
    if isinstance(row.get("token_usage"), dict):
        usage = _merge_usage(usage, normalize_usage(row["token_usage"]))
    usage = _merge_usage(usage, normalize_usage(row))
    tokens = _count(row.get("tokens"))
    if tokens is not None:
        usage = _merge_usage(usage, {"total": tokens})

    family = row.get("family")
    if usage is None or (total_tokens(usage) is None
                         and usage.get("cost_usd") is None):
        for key in _TEXT_KEYS:
            text = row.get(key)
            parsed = usage_from_text(family, text)
            if parsed:
                usage = _merge_usage(usage, parsed)
                break
    if usage is None or (total_tokens(usage) is None
                         and usage.get("cost_usd") is None):
        parsed = usage_from_text(family, _read_report(row, base_dir))
        if parsed:
            usage = _merge_usage(usage, parsed)
    if usage is None or (total_tokens(usage) is None
                         and usage.get("cost_usd") is None):
        for key in _SESSION_KEYS:
            session = row.get(key)
            if isinstance(session, str) and session.strip():
                parsed = read_dsh_session(session, node=node)
                if parsed:
                    usage = _merge_usage(usage, parsed)
                    break
    return usage


def deepseek_window(ts):
    """`"peak"`, `"off_peak"` or None for a timestamp. Peak is 01:00 to 04:00
    and 06:00 to 10:00 UTC, Monday through Friday; the windows are half open,
    so 04:00 and 10:00 are off-peak. An unreadable timestamp is None, never a
    guessed window."""
    moment = _timestamp(ts)
    if moment is None:
        return None
    if moment.weekday() >= 5:
        return "off_peak"
    minutes = moment.hour * 60 + moment.minute
    if 60 <= minutes < 240 or 360 <= minutes < 600:
        return "peak"
    return "off_peak"


def _timestamp(ts):
    """A timezone-aware UTC datetime from an ISO string or a datetime."""
    if isinstance(ts, datetime.datetime):
        if ts.tzinfo is None:
            return ts.replace(tzinfo=datetime.timezone.utc)
        return ts.astimezone(datetime.timezone.utc)
    if not isinstance(ts, str) or not ts.strip():
        return None
    text = ts.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.datetime.fromisoformat(text)
    except (ValueError, TypeError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.astimezone(datetime.timezone.utc)


def _rate_key(entry, usage, ts):
    """`(rate dict, window name or context name)` for one table entry, or
    `(None, reason)` when the rate cannot be chosen."""
    vendor = entry.get("vendor")
    if vendor == "deepseek":
        window = deepseek_window(ts)
        if window is None:
            return None, (
                "the row has no readable timestamp to choose the DeepSeek "
                "peak or off-peak rate")
        return entry[window], window
    if vendor == "openai":
        inputs = 0
        seen_split = False
        for key in ("input", "cache_read", "cache_write"):
            count = _count(usage.get(key)) if isinstance(usage, dict) else None
            if count is not None:
                inputs += count
                seen_split = True
        if not seen_split:
            inputs = _count(usage.get("total")) if isinstance(usage, dict) else 0
            inputs = inputs or 0
        window = "long" if inputs > OPENAI_LONG_CONTEXT else "short"
        return entry[window], window
    if "long_context_over" in entry:
        # A total with no input split is priced in the short column, the
        # cheapest class it could be, as `_usd` prices it as uncached input.
        prompt = 0
        for key in ("input", "cache_read", "cache_write", "cache_write_1h"):
            count = _count(usage.get(key)) if isinstance(usage, dict) else None
            if count is not None:
                prompt += count
        window = "long" if prompt > entry["long_context_over"] else "short"
        return entry[window], window
    return entry, "standard"


def _usd(usage, rates):
    """Dollars for a normalized usage at one rate dict. Counts absent from
    either side contribute nothing; a total with no split is priced as
    uncached input, the cheapest class it could be."""
    total = 0.0
    seen_split = False
    for key in ("input", "cache_read", "cache_write", "cache_write_1h",
                "output"):
        count = _count(usage.get(key))
        if count is None:
            continue
        seen_split = True
        rate = rates.get(key, rates.get("input", 0.0))
        total += count * rate / 1_000_000.0
    if not seen_split:
        count = _count(usage.get("total"))
        if count is None:
            return None
        total = count * rates.get("input", 0.0) / 1_000_000.0
    return total


def price(family, model, usage, ts=None):
    """What one route row cost.

    Returns `family`, `model` (the logged spelling), `model_key` (the rate
    table key or None), `tokens` (total tokens or None), `usd` (dollars or
    None), `state` (`priced`, `unpriced` or `unknown`) and `reason`.

    An unpriced family or model is never 0: Kimi bills subscription quota,
    Gemini's usage output is not parsed, and a model outside the table has
    no published rate to apply. A row with
    no token report is `unknown`, and a DeepSeek row without a readable
    timestamp is `unknown` too. A child that reports its own dollar figure
    (Claude's result envelope) is priced at that figure.
    """
    family_name = family.lower() if isinstance(family, str) else ""
    if not family_name:
        family_name = "unknown"
    model_name = model.strip() if isinstance(model, str) and model.strip() \
        else None
    if model_name is None and isinstance(usage, dict):
        parsed = usage.get("model")
        if isinstance(parsed, str) and parsed.strip():
            model_name = parsed.strip()
    display = model_name or "unknown"
    key = canonical_model(model_name)
    if family_name == "claude" and key in CLAUDE_FAMILY_ALIASES:
        key = CLAUDE_FAMILY_ALIASES[key]
    tokens = total_tokens(usage)

    if family_name == "gemini":
        return {
            "family": family_name,
            "model": display,
            "model_key": key,
            "tokens": tokens,
            "usd": None,
            "state": STATE_UNPRICED,
            "reason": "the gemini CLI's usage output is not parsed",
        }
    if family_name == "kimi":
        return {
            "family": family_name,
            "model": display,
            "model_key": key,
            "tokens": tokens,
            "usd": None,
            "state": STATE_UNPRICED,
            "reason": (
                "Kimi Code bills subscription quota and publishes no readable "
                f"per-token rate ({KIMI_SUBSCRIPTION_URL}, read "
                f"{PRICES_READ})"),
        }
    if key is None or key not in PRICES:
        read = ANTHROPIC_PRICES_READ if family_name == "claude" \
            else PRICES_READ
        if family_name == "claude" and key in CLAUDE_FAMILY_NAMES:
            reason = (
                f"the model id '{display}' is a Claude family name with no "
                f"priced model in the rate table read {read}")
        else:
            reason = (
                f"the model id '{display}' is not in the rate table read "
                f"{read}")
        return {
            "family": family_name,
            "model": display,
            "model_key": key,
            "tokens": tokens,
            "usd": None,
            "state": STATE_UNPRICED,
            "reason": reason,
        }

    reported = _number(usage.get("cost_usd")) if isinstance(usage, dict) else None
    if reported is not None:
        return {
            "family": family_name,
            "model": display,
            "model_key": key,
            "tokens": tokens,
            "usd": float(reported),
            "state": STATE_PRICED,
            "reason": "the child reported its own cost",
        }
    if tokens is None:
        return {
            "family": family_name,
            "model": display,
            "model_key": key,
            "tokens": None,
            "usd": None,
            "state": STATE_UNKNOWN,
            "reason": "the child reported no token usage",
        }
    rates, window = _rate_key(PRICES[key], usage, ts)
    if rates is None:
        return {
            "family": family_name,
            "model": display,
            "model_key": key,
            "tokens": tokens,
            "usd": None,
            "state": STATE_UNKNOWN,
            "reason": window,
        }
    # A write count with no published write rate is unknown. Charging it as
    # fresh input invents a price the vendor page never gave, which is the
    # case for OpenAI's long context column.
    for write_key in ("cache_write", "cache_write_1h"):
        count = _count(usage.get(write_key)) if isinstance(usage, dict) else None
        if count and write_key not in rates:
            return {
                "family": family_name,
                "model": display,
                "model_key": key,
                "tokens": tokens,
                "usd": None,
                "state": STATE_UNKNOWN,
                "reason": (
                    f"the {window} rates publish no {write_key} price"),
            }
    dollars = _usd(usage, rates)
    if dollars is None:
        return {
            "family": family_name,
            "model": display,
            "model_key": key,
            "tokens": tokens,
            "usd": None,
            "state": STATE_UNKNOWN,
            "reason": "the usage holds no priced count",
        }
    vendor = PRICES[key]["vendor"]
    return {
        "family": family_name,
        "model": display,
        "model_key": key,
        "tokens": tokens,
        "usd": dollars,
        "state": STATE_PRICED,
        "reason": f"{key} priced at the {vendor} {window} rates read "
                  f"{VENDOR_PRICES_READ.get(vendor, PRICES_READ)}",
    }


def price_row(row, node=None, base_dir=None):
    """`price` for one route row, reading the usage the row carries."""
    if not isinstance(row, dict):
        return price(None, None, None)
    return price(row.get("family"), row.get("model"),
                 usage_of(row, node=node, base_dir=base_dir),
                 row.get("ts"))


def _text(value, fallback):
    """A non-empty one-word display value, or `fallback`."""
    if isinstance(value, str):
        text = value.strip()
        if text:
            return text
    return fallback


def _looks_like_route_row(row):
    """Whether a dict carries any field a route row names. A JSON object with
    no family, model, agent, task or dispatch id is a damaged line, not a run
    on an unknown family."""
    return any(isinstance(row.get(key), str) and row.get(key).strip()
               for key in ("family", "model", "agent", "task", "dispatch_id"))


def _family_order(family):
    try:
        return (routinglib.SHIPPED_ORDER.index(family), family)
    except ValueError:
        return (len(routinglib.SHIPPED_ORDER), family)


def summarize(rows, node=None, base_dir=None):
    """Group route rows by family, model and agent.

    Returns `{"rows": [...], "totals": {...}}`. Each group carries the number
    of distinct tasks, the attempts behind them, the known token sum, the
    number of attempts whose tokens are unknown, the number of attempts whose
    dollars are unknown, the priced dollar sum, the state and the reason. A
    group is `unpriced` when any attempt's model has no published rate; it is
    `unknown` when a known token sum has an unknown price. It is never charged
    0. `totals` names every unpriced model in its `unpriced` list.
    """
    groups = {}
    tasks_all = set()
    families = set()
    models = set()
    agents = set()
    unpriced = set()
    total_known = 0
    total_known_any = False
    total_unknown = 0
    total_usd = 0.0
    total_priced_any = False
    total_unknown_prices = 0
    attempts = 0

    for row in rows if isinstance(rows, (list, tuple)) else []:
        if not isinstance(row, dict) or not _looks_like_route_row(row):
            continue
        priced = price_row(row, node=node, base_dir=base_dir)
        family = _text(priced.get("family"), "unknown")
        model = _text(priced.get("model"), "unknown")
        agent = _text(row.get("agent"), "unknown")
        key = (family, model, agent)
        group = groups.setdefault(key, {
            "family": family,
            "model": model,
            "agent": agent,
            "tasks": set(),
            "attempts": 0,
            "tokens": 0,
            "known_tokens": 0,
            "unknown_tokens": 0,
            "unknown_prices": 0,
            "usd": 0.0,
            "priced_any": False,
            "unpriced": False,
            "reasons": [],
        })
        attempts += 1
        group["attempts"] += 1
        task = row.get("task")
        if isinstance(task, str) and task.strip():
            group["tasks"].add(task.strip())
            tasks_all.add(task.strip())
        families.add(family)
        models.add(model)
        agents.add(agent)
        reason = priced.get("reason")
        if isinstance(reason, str) and reason not in group["reasons"]:
            group["reasons"].append(reason)
        state = priced.get("state")
        tokens = priced.get("tokens")
        if isinstance(tokens, int) and not isinstance(tokens, bool):
            group["tokens"] += tokens
            group["known_tokens"] += 1
            total_known += tokens
            total_known_any = True
        else:
            group["unknown_tokens"] += 1
            total_unknown += 1
        if state == STATE_UNPRICED:
            group["unpriced"] = True
            unpriced.add(model)
        elif state == STATE_PRICED and isinstance(priced.get("usd"), float):
            group["usd"] += priced["usd"]
            group["priced_any"] = True
            total_usd += priced["usd"]
            total_priced_any = True
        elif state == STATE_UNKNOWN:
            # Known tokens but no readable price (a DeepSeek row without a
            # timestamp) still leaves the group's dollar figure incomplete.
            group["unknown_prices"] += 1
            total_unknown_prices += 1

    group_rows = []
    for key in sorted(groups, key=lambda item: (
            _family_order(item[0]), item[1].lower(), item[2].lower())):
        group = groups[key]
        if group["unpriced"]:
            state = STATE_UNPRICED
        elif group["unknown_tokens"] or group["unknown_prices"]:
            state = STATE_UNKNOWN
        else:
            state = STATE_PRICED
        group_rows.append({
            "family": group["family"],
            "model": group["model"],
            "agent": group["agent"],
            "tasks": len(group["tasks"]) or group["attempts"],
            "attempts": group["attempts"],
            "tokens": group["tokens"] if group["known_tokens"] else None,
            "unknown_tokens": group["unknown_tokens"],
            "unknown_prices": group["unknown_prices"],
            "usd": group["usd"] if group["priced_any"] else None,
            "state": state,
            "reason": "; ".join(group["reasons"]),
        })

    totals = {
        "rows": attempts,
        "families": len(families),
        "models": len(models),
        "agents": len(agents),
        "tasks": len(tasks_all),
        "tokens": total_known if total_known_any else None,
        "unknown_tokens": total_unknown,
        "unknown_prices": total_unknown_prices,
        "usd": total_usd if total_priced_any else None,
        "unpriced": sorted(unpriced),
    }
    return {"rows": group_rows, "totals": totals}
