"""`compass routing [--json]` - what ran, and what it cost.

Reads `.compass/meta/route-log.jsonl`, prices every attempt with `pricelib`,
and prints one line per family, model and agent:

    routing: family=deepseek model=deepseek-flash agent=builder tasks=2 tokens=24731 usd=0.001506

The token field is the sum the children reported, `unknown` when no child
reported one, and `24731+unknown` when some attempts reported and some did
not. The dollar field is `unpriced` for a family or model the rate table does
not price, `unknown` when there was no usage to price, and never a zero
standing in for either. The totals line follows, naming every unpriced model
in its `unpriced=` list. After the totals, one `routing: unpriced model=<id>
reason=<why>` line per unpriced model states the reason in plain words.

`--json` prints the same groups and totals as objects. An empty or missing
route log prints one line saying it holds no rows and exits 0. A malformed
route row is skipped, so one damaged line costs only itself.
"""

import json
import sys

import dispatchlib
import pricelib
import vaultlib

USAGE = """usage: compass routing [--json]

One line per family, model and agent with the task count, tokens and dollars,
then the totals. --json prints the same rows as objects.
"""

# The line printed when the vault holds no route rows.
EMPTY_LINE = "routing: no route log rows in .compass/meta/route-log.jsonl"

# Characters that would break a one-line key=value report.
_UNSAFE = str.maketrans({
    " ": "_", "\t": "_", "\r": "_", "\n": "_", "=": "_",
})


def _one_word(value):
    """A display value safe to carry in a space-separated field."""
    if not isinstance(value, str) or not value.strip():
        return "unknown"
    return value.strip().translate(_UNSAFE)


def _token_text(value, unknown):
    """The token field: the known sum, `unknown`, or both."""
    if not isinstance(value, int) or isinstance(value, bool):
        return "unknown"
    if unknown:
        return f"{value}+unknown"
    return str(value)


def _usd_text(usd, state):
    """The dollar field: a figure, `unpriced`, or a figure beside `unknown`
    when only some attempts reported usage. Never a guessed zero."""
    if state == pricelib.STATE_UNPRICED:
        return "unpriced"
    if not isinstance(usd, (int, float)):
        return "unknown"
    if state == pricelib.STATE_UNKNOWN:
        return f"{float(usd):.6f}+unknown"
    return f"{float(usd):.6f}"


def render(summary):
    """The report lines for one summary."""
    rows = summary.get("rows") if isinstance(summary, dict) else None
    totals = summary.get("totals") if isinstance(summary, dict) else None
    rows = rows if isinstance(rows, list) else []
    totals = totals if isinstance(totals, dict) else {}
    if not rows:
        return [EMPTY_LINE]
    lines = []
    for row in rows:
        tokens = _token_text(row.get("tokens"), row.get("unknown_tokens"))
        lines.append(
            f"routing: family={_one_word(row.get('family'))} "
            f"model={_one_word(row.get('model'))} "
            f"agent={_one_word(row.get('agent'))} "
            f"tasks={row.get('tasks', 0)} "
            f"tokens={tokens} "
            f"usd={_usd_text(row.get('usd'), row.get('state'))}")
    unpriced = totals.get("unpriced")
    if isinstance(unpriced, list):
        unpriced_text = ",".join(_one_word(name) for name in unpriced)
    else:
        unpriced_text = ""
    totals_tokens = _token_text(
        totals.get("tokens"), totals.get("unknown_tokens"))
    totals_usd = _usd_text(totals.get("usd"), _totals_state(totals))
    lines.append(
        f"routing: totals rows={totals.get('rows', 0)} "
        f"families={totals.get('families', 0)} "
        f"models={totals.get('models', 0)} "
        f"agents={totals.get('agents', 0)} "
        f"tasks={totals.get('tasks', 0)} "
        f"tokens={totals_tokens} "
        f"usd={totals_usd} "
        f"unpriced={unpriced_text or 'none'}")
    lines.extend(_reason_lines(rows))
    return lines


def _reason_lines(rows):
    """One line per unpriced model naming why it has no price."""
    seen = set()
    lines = []
    for row in rows:
        if row.get("state") != pricelib.STATE_UNPRICED:
            continue
        model = _one_word(row.get("model"))
        if model in seen:
            continue
        seen.add(model)
        reason = " ".join(str(row.get("reason") or "no reason recorded").split())
        lines.append(f"routing: unpriced model={model} reason={reason}")
    return lines


def _totals_state(totals):
    """The totals dollar word: unpriced only when nothing was priced, and
    unknown when any attempt left the figure incomplete."""
    if totals.get("usd") is None:
        if totals.get("unpriced"):
            return pricelib.STATE_UNPRICED
        return pricelib.STATE_UNKNOWN
    if totals.get("unknown_tokens") or totals.get("unknown_prices"):
        return pricelib.STATE_UNKNOWN
    return pricelib.STATE_PRICED


def _json_summary(summary, log_path):
    """The `--json` object: the groups, the totals and the log path read."""
    return {
        "log": log_path,
        "rows": summary.get("rows", []),
        "totals": summary.get("totals", {}),
    }


def _parse(args):
    """`(options, error)` from the arguments. Only `--json` is accepted."""
    options = {"json": False}
    for arg in args:
        if arg == "--json":
            options["json"] = True
            continue
        return None, f"unknown argument {arg}"
    return options, None


def run(args):
    options, error = _parse(args)
    if error:
        sys.stderr.write(f"compass routing: {error}\n{USAGE}")
        return 1
    try:
        vault_root = vaultlib.find_vault_root()
    except FileNotFoundError as exc:
        sys.stderr.write(f"compass routing: {exc}\n")
        return 1
    rows = dispatchlib.read_route_rows(vault_root)
    summary = pricelib.summarize(rows, base_dir=vault_root.parent)
    log_path = ".compass/" + "/".join(dispatchlib.LOG_PARTS)
    if options["json"]:
        sys.stdout.write(
            json.dumps(_json_summary(summary, log_path), ensure_ascii=False)
            + "\n")
        return 0
    sys.stdout.write("\n".join(render(summary)) + "\n")
    return 0
