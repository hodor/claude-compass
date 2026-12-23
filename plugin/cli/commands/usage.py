"""`compass usage` - the per-command invocation record and its report (ADR-017).

`maincli.dispatch` calls `record()` on every invocation, so the record is
harness-owned bookkeeping: command name, count, and last date land in
`.compass/meta/usage.yaml`, with a `since:` stamp written once so a zero
means "never in the measured window", not "unknown". Recording never raises,
never touches an exit code, skips silently outside a vault, and rewrites a
corrupt record file rather than dying on it - the command being measured
must never pay for the measurement.

The report separates three groups: hook-fired entry points (their counts
measure the harness, not judgment), judgment-invoked commands, and NEVER
USED - zero-count commands listed explicitly, because the visible zero is
the observable miss SPEC-017 exists to create. A dead capability shows up
here as a name with a zero next to it instead of waiting for a human to
notice a symptom.

`compass usage tokens` is the second view: where the tokens and the list-price
cost of the project's Claude Code sessions went, by part of Compass. It reads
the session files on this machine through `compassapi.tokens`, prints the exact
totals, the share of each of the three groups and the dearest parts, and
writes nothing but the command counter above. No path, session id, message
text or name the person chose reaches the output.

`--page` also writes a reading or a comparison as a page with bars, through
`compassapi.usagepage`, below the vault's ignored `tmp/`, and sends it to the
browser as a review page to read, closing the older open page of the same
kind.

`--save` also writes the reading to Compass home through `compassapi.readings`,
`--list` lists the saved readings, and `--compare OLD [NEW]` sets a saved
reading beside another or beside a fresh one, per 1,000 requests, so a change
to Compass shows its effect on each part.

`compass usage trial` is the third view: the project's own tasks, each run with
Compass twice and without it once. `compassapi.trials` keeps the trial and
compares its runs, and `triallib` prepares and finishes each run folder. `next`
prints the run folder and the prompt of one run, `done` records what the run
did, and `show` prints the comparison, which holds no path, prompt, test
command or session id. A run folder that was in use stays listed in the trial,
and every action tries to remove it again. The result of a finished run is also
kept as `<run name>.result.json` in the trial's folder, and `done` records it
from there when the run is still open.
"""

import datetime
import io
import json
import os
import re
import shlex
import shutil
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import vaultlib

RECORD_FILE = "meta/usage.yaml"

TOKENS_HELP = """\
usage: compass usage [tokens [--days N] [--all-compass] [--top N] [--json]
                      [--save [--label TEXT]] | --list |
                      --compare OLD [NEW] [--same-period] [--page]]

  compass usage          the per-command record: commands run by judgment, run
                         by an automatic step, and commands you have not run
  compass usage tokens   where the tokens and the cost of your Claude Code
                         sessions went, by part of Compass

  --days N        the last N days (default 7)
  --all-compass   every project on this machine that has a vault
  --top N         show the N dearest parts (default 15); with --compare, the
                  N parts whose cost per 1,000 requests changed most
  --json          print the reading, the list or the comparison as JSON
  --save          also save the reading in Compass home
  --label TEXT    name a saved reading (at most 80 printable ASCII characters)
  --list          list the saved readings
  --compare OLD [NEW]
                  compare the saved reading OLD (an id, or latest) with the
                  saved reading NEW, or with a fresh reading of OLD's days
  --same-period   with --compare OLD: read OLD's own period again with the
                  current method, so only the method and the files that have
                  gone differ
  --page          also open the reading or the comparison as a page with bars
                  in the browser; nothing on it waits for an answer
"""

TRIAL_HELP = """\

  compass usage trial    your own tasks, each run with Compass twice and without
                         it once, so you see what it costs and what it changes

  compass usage trial new [--label TEXT]
  compass usage trial add --label TEXT --prompt-file FILE --test CMD
                          [--start REV] [--trial ID]
  compass usage trial next [--trial ID]
  compass usage trial done [--drop] [--trial ID]
  compass usage trial show [--json | --page] [--trial ID]

  new             make a trial
  add             add a task, before the first run: --label names it (at most
                  40 characters), FILE holds its prompt, CMD is the test that
                  judges it and REV the commit it starts from (default HEAD)
  next            make the folder of the next run and print what to do in it
  done            run the test of the open run and record its tokens and cost
  done --drop     leave the open run out; it comes again
  show            compare the runs; --page also opens the comparison as a page
  --trial ID      the trial to act on (default: the newest)
"""

USAGE = TOKENS_HELP + TRIAL_HELP

TOKENS_USAGE_LINE = ("usage: compass usage tokens [--days N] [--all-compass] "
                     "[--top N] [--json] [--save [--label TEXT]] [--list] "
                     "[--compare OLD [NEW] [--same-period]] [--page]")
TRIAL_USAGE_LINE = ("usage: compass usage trial new [--label TEXT] | add "
                    "--label TEXT --prompt-file FILE --test CMD [--start REV] "
                    "| next | done [--drop] | show [--json | --page], each but "
                    "new with [--trial ID]")
# The options each action of `usage trial` takes; flags take no value.
TRIAL_ACTIONS = {
    "new": ("--label",),
    "add": ("--label", "--prompt-file", "--test", "--start", "--trial"),
    "next": ("--trial",),
    "done": ("--drop", "--trial"),
    "show": ("--json", "--page", "--trial"),
}
TRIAL_FLAGS = ("--drop", "--json", "--page")
RESULT_SUFFIX = ".result.json"
COMPARE_NOTE = ("Figures per 1,000 requests take out how much work each period "
                "held. Costs are list price, and shares are estimates as in "
                "the reading.")
DEFAULT_DAYS = 7
DEFAULT_TOP = 15
# A count with more digits than this is refused before int() reads it.
MAX_DIGITS = 9

SHARES_NOTE = ("Shares are estimates: each request's exact tokens are shared "
               "out by the characters of its text. A share is how much of the "
               "total a part used, not how much removing it would save.")
COST_NOTE = ("Cost is list price times exact tokens; on a subscription plan "
             "it is not a charge.")
BOUND_LINE = ("General-purpose agents started under a Compass skill, link not "
              "certain: %s of %s (upper bound), counted in everything else.")
OTHER_NOTE = ("Text with no Compass name is split by kind: tool results, file "
              "reads, your messages, task and agent messages, the model's own "
              "output, the model's thinking, tool calls, images and files, and "
              "the text Claude Code supplies. A part named 'other' holds text "
              "of no known kind.")

# Entry points invoked by hooks rather than by an agent's judgment; the
# report separates them so harness traffic does not read as adoption.
HOOK_COMMANDS = {"sync", "capture-check", "capture-signal", "capture-worker", "self-update"}

ROW = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
FIELD = re.compile(r"^    (count|last):\s*(\S+)\s*$")
SINCE = re.compile(r"^since:\s*(\S+)\s*$")


def _parse(text):
    """Return (since, {command: {count, last}}). Tolerates any garbage by
    returning what parsed; a wholly corrupt file parses as empty."""
    since = None
    rows = {}
    current = None
    for line in text.split("\n"):
        m = SINCE.match(line)
        if m:
            since = m.group(1)
            continue
        m = ROW.match(line)
        if m:
            current = m.group(1)
            rows[current] = {"count": 0, "last": ""}
            continue
        m = FIELD.match(line) if current else None
        if m:
            key, value = m.groups()
            if key == "count":
                try:
                    rows[current]["count"] = int(value)
                except ValueError:
                    rows[current]["count"] = 0
            else:
                rows[current]["last"] = value
    return since, rows


def _render(since, rows):
    lines = [
        "# Generated by compass; per-command invocation record (ADR-017).",
        f"since: {since}",
        "usage:",
    ]
    for name in sorted(rows):
        lines.append(f"  {name}:")
        lines.append(f"    count: {rows[name]['count']}")
        lines.append(f"    last: {rows[name]['last']}")
    return "\n".join(lines) + "\n"


def record(command, vault_root=None):
    """Bump `command`'s row in the vault `vault_root` (default: the current
    project's). Never raises."""
    try:
        vault_root = vault_root or vaultlib.find_vault_root()
        path = vault_root / RECORD_FILE
        text = vaultlib.read_vault_text(path) if path.is_file() else ""
        since, rows = _parse(text)
        today = datetime.date.today().isoformat()
        since = since or today
        row = rows.setdefault(command, {"count": 0, "last": ""})
        row["count"] += 1
        row["last"] = today
        path.parent.mkdir(parents=True, exist_ok=True)
        vaultlib.write_text_lf(path, _render(since, rows))
    except Exception:
        pass


def run(args):
    if args and args[0] == "tokens":
        return _tokens(list(args[1:]))
    if args and args[0] == "trial":
        return _run_trial(list(args[1:]))
    return _commands_report()


def _commands_report():
    import maincli

    vault_root = vaultlib.find_vault_root()
    path = vault_root / RECORD_FILE
    since, rows = _parse(vaultlib.read_vault_text(path)) if path.is_file() else (None, {})

    all_commands = [name for name, _ in maincli.COMMAND_SPECS]
    judgment, hooks, dead = [], [], []
    for name in all_commands:
        row = rows.get(name)
        if row is None or row["count"] == 0:
            dead.append(name)
        elif name in HOOK_COMMANDS:
            hooks.append((name, row))
        else:
            judgment.append((name, row))

    window = f"since {since}" if since else "no record yet"
    sys.stdout.write(f"compass usage ({window})\n")
    for name, row in sorted(judgment, key=lambda r: -r[1]["count"]):
        sys.stdout.write(f"  {name:20} {row['count']:6}  last {row['last']}\n")
    if hooks:
        sys.stdout.write("hook-fired entry points (harness traffic, not judgment):\n")
        for name, row in sorted(hooks, key=lambda r: -r[1]["count"]):
            sys.stdout.write(f"  {name:20} {row['count']:6}  last {row['last']}\n")
    if dead:
        sys.stdout.write(f"NEVER USED ({len(dead)}):\n")
        for name in dead:
            sys.stdout.write(f"  {name}\n")
    return 0


# ----- compass usage tokens


class _UsageError(Exception):
    """A malformed argument; the message holds no text the person typed."""


def _count(raw, name, least):
    if raw is None or not raw.isdigit() or len(raw) > MAX_DIGITS:
        raise _UsageError("%s needs a whole number of at least %d" % (name, least))
    value = int(raw)
    if value < least:
        raise _UsageError("%s needs a whole number of at least %d" % (name, least))
    return value


def _parse_tokens(args):
    options = {"days": DEFAULT_DAYS, "top": DEFAULT_TOP, "all": False,
               "json": False, "help": False, "save": False, "label": None,
               "list": False, "compare": None, "compare_new": None,
               "same_period": False, "page": False, "given": set()}
    index = 0
    while index < len(args):
        arg = args[index]
        name, equals, inline = arg.partition("=")
        following = inline if equals else (
            args[index + 1] if index + 1 < len(args) else None)
        if arg in ("-h", "--help"):
            options["help"] = True
        elif arg == "--all-compass":
            options["all"] = True
            options["given"].add("all")
        elif arg == "--json":
            options["json"] = True
        elif arg == "--save":
            options["save"] = True
        elif arg == "--page":
            options["page"] = True
        elif arg == "--list":
            options["list"] = True
        elif arg == "--same-period":
            options["same_period"] = True
        elif name in ("--days", "--top"):
            key = name[2:]
            options[key] = _count(following, name, 1 if key == "days" else 0)
            options["given"].add(key)
            if not equals:
                index += 1
        elif name == "--label":
            if following is None:
                raise _UsageError("--label needs a text")
            options["label"] = following
            if not equals:
                index += 1
        elif name == "--compare":
            if following is None or following.startswith("-"):
                raise _UsageError("--compare needs the id of a saved reading")
            options["compare"] = following
            if not equals:
                index += 1
            nxt = args[index + 1] if index + 1 < len(args) else None
            if nxt is not None and not nxt.startswith("-"):
                options["compare_new"] = nxt
                index += 1
        else:
            raise _UsageError("unknown argument")
        index += 1
    _check_combination(options)
    return options


def _check_combination(options):
    """Refuse options that do not go together; the messages name only the
    options."""
    from compassapi import readings

    given = options["given"]
    if options["page"] and (options["json"] or options["list"]
                            or options["save"]):
        raise _UsageError("--page goes with a reading or with --compare, not "
                          "with --json, --list or --save")
    if options["save"] + options["list"] + bool(options["compare"]) > 1:
        raise _UsageError("--save, --list and --compare cannot be combined")
    if options["compare"] and (given & {"days", "all"}):
        raise _UsageError("--compare reads the days and scope of the saved "
                          "reading; --days and --all-compass do not apply")
    if options["list"] and given:
        raise _UsageError("--list takes no --days, --all-compass or --top")
    if options["same_period"] and not options["compare"]:
        raise _UsageError("--same-period needs --compare")
    if options["same_period"] and options["compare_new"]:
        raise _UsageError("--same-period reads the old period again, so it "
                          "takes no second reading")
    if options["label"] is not None and not options["save"]:
        raise _UsageError("--label needs --save")
    try:
        readings.check_label(options["label"])
    except readings.ReadingError as exc:
        raise _UsageError(str(exc)) from None


def format_count(count, noun):
    """`count` with `noun`, plural unless the count is 1."""
    return "{:,} {}{}".format(count, noun, "" if count == 1 else "s")


def format_money(value):
    """A cost in dollars; `no price` for None."""
    if value is None:
        return "no price"
    if 0 < value < 0.005:
        return "<$0.01"
    return "${:,.2f}".format(value)


def clean_name(name):
    """A model name cut to 60 characters, with any character outside letters,
    digits and `._:/@-` shown as `?`."""
    return re.sub(r"[^A-Za-z0-9._:/@-]", "?", name[:60])


def _percent(share):
    return "{:5.1f}%".format((share or 0.0) * 100)


def _tokens(args):
    from compassapi import readings

    saved = None
    try:
        options = _parse_tokens(args)
        if options["help"]:
            sys.stdout.write(USAGE)
            return 0
        if options["list"]:
            return _list(options)
        if options["compare"]:
            return _compare(options)
        reading = _read(options)
        if options["save"]:
            saved = readings.save(reading, Path.cwd(), options["label"])
    except _UsageError as exc:
        sys.stderr.write("compass usage tokens: %s\n%s\n"
                         % (exc, TOKENS_USAGE_LINE))
        return 1
    except readings.ReadingError as exc:
        sys.stderr.write("compass usage tokens: %s\n" % exc)
        return 1
    except OSError as exc:
        sys.stderr.write("compass usage tokens: could not read or write the "
                         "files it needs (%s)\n" % type(exc).__name__)
        return 1
    if options["json"]:
        data = reading.as_dict()
        if saved:
            data["saved"] = saved
        sys.stdout.write(json.dumps(data) + "\n")
        return 0
    text = _text(reading, reading.sessions, options)
    sys.stdout.write(text)
    if saved:
        sys.stdout.write("\nReading %s saved in Compass home.\n" % saved)
    if options["page"]:
        _show_page(reading.as_dict(), text)
    return 0


def _read(options):
    from compassapi import tokens

    try:
        return tokens.read_project(Path.cwd(), days=options["days"],
                                   all_compass=options["all"])
    except OverflowError:
        raise _UsageError("--days is too large") from None


def view_reading(data):
    """The attributes of a `tokens.Reading` that the report reads, taken from
    the dictionary of `as_dict`."""
    return SimpleNamespace(requests=data["totals"]["requests"], **data)


def format_report(data):
    """The report of a reading given as its dictionary, with the default
    number of parts."""
    options = {"top": DEFAULT_TOP,
               "all": data.get("scope") == "all-compass"
               or data.get("projects", 1) > 1}
    return _text(view_reading(data), data["sessions"], options)


def _text(reading, sessions, options):
    days = format_count(reading.days, "day")
    totals = reading.totals
    if not reading.requests:
        return "no requests in the last %s\n" % days
    lines = []
    head = "Tokens in the last %s: %s, %s" % (
        days, format_count(sessions, "session"),
        format_count(totals["requests"], "request"))
    if options["all"]:
        head += ", " + format_count(reading.projects, "project")
    lines.append(head)
    write = totals["cache_write"] + totals["cache_write_1h"]
    lines.append("Exact: {:,} input, {:,} output, {:,} cache read, {:,} cache write"
                 .format(totals["input"], totals["output"],
                         totals["cache_read"], write))
    cost = reading.cost_usd
    lines.append("Cost at list price: " + format_money(cost))
    for model in reading.unpriced_models:
        lines.append("Warning: no price for model %s; its tokens are counted "
                     "and add no cost." % clean_name(model))
    if reading.unsplit_requests:
        lines.append("%s could not be split (their session has no request "
                     "shape) and show as one part." %
                     format_count(reading.unsplit_requests, "request"))
    lines.append("")
    lines.extend(_groups(reading, cost is not None))
    lines.extend(list_bound_lines(reading, cost is not None))
    lines.append(format_measured_line(reading))
    lines.append("")
    lines.extend(_parts(reading, cost is not None, options["top"]))
    lines.append("")
    lines.extend((SHARES_NOTE, COST_NOTE, OTHER_NOTE))
    return "\n".join(lines) + "\n"


def _groups(reading, priced):
    key = "cost_share" if priced else "token_share"
    shown = ["%s: %s" % (name, _percent(row[key]).strip())
             for name, row in reading.by_group.items()]
    return ["Share of %s: %s" % ("cost" if priced else "tokens", ", ".join(shown))]


def list_bound_lines(reading, priced):
    """The line for general-purpose agents linked to a Compass skill only by
    the last skill their session loaded: their share of the reading, which the
    groups count in everything else. An empty list when no such part holds any
    cost (or tokens, for a reading with no price)."""
    from compassapi import parts

    rows = reading.by_part

    def amount(row):
        return (row["cost_usd"] or 0.0) if priced else row["tokens"]["total"]

    whole = sum(amount(row) for row in rows)
    bound = sum(amount(row) for row in rows if parts.is_upper_bound(row["part"]))
    if bound <= 0 or whole <= 0:
        return []
    return [BOUND_LINE % ("{:.1f}%".format(bound / whole * 100),
                          "cost" if priced else "tokens")]


def format_measured_line(reading):
    """How many Compass command results were measured, as one line."""
    found = reading.command_results
    return ("Compass command output: %d of %d results measured from the "
            "growth between requests; the rest are estimates."
            % (found["measured"], found["measured"] + found["estimated"]))


def _parts(reading, priced, top):
    rows = reading.by_part
    shown, rest = rows[:top], rows[top:]
    whole_cost = sum(r["cost_usd"] or 0.0 for r in rows)
    whole_tokens = sum(r["tokens"]["total"] for r in rows)

    def share(cost, tokens):
        if priced:
            return cost / whole_cost if whole_cost else 0.0
        return tokens / whole_tokens if whole_tokens else 0.0

    table = []
    for row in shown:
        table.append((share(row["cost_usd"] or 0.0, row["tokens"]["total"]),
                      row["tokens"]["total"], row["cost_usd"],
                      "%s / %s" % (row["group"], row["part"])))
    if rest:
        cost = [r["cost_usd"] for r in rest if r["cost_usd"] is not None]
        tokens = sum(r["tokens"]["total"] for r in rest)
        table.append((share(sum(cost), tokens), tokens,
                      sum(cost) if cost else None,
                      format_count(len(rest), "more part")))
    cells = [(_percent(fraction).strip(), "{:,}".format(round(tokens)),
              format_money(cost), name) for fraction, tokens, cost, name in table]
    widths = [max([len(head)] + [len(cell[index]) for cell in cells])
              for index, head in enumerate(("share", "estimated tokens",
                                            "estimated cost"))]
    what = "estimated " + ("cost" if priced else "tokens")
    lines = ["Top %d parts by %s" % (len(shown), what) if shown
             else "Parts by " + what,
             "  %s  %s  %s  part" % (
                 "share".rjust(widths[0]), "estimated tokens".rjust(widths[1]),
                 "estimated cost".rjust(widths[2]))]
    for share_text, tokens_text, cost_text, name in cells:
        lines.append("  %s  %s  %s  %s" % (
            share_text.rjust(widths[0]), tokens_text.rjust(widths[1]),
            cost_text.rjust(widths[2]), name))
    return lines


# ----- the page


def _show_page(data, text):
    """Write the page of `data` with `text` as its record and send it to the
    browser as a page to read; print `page: <review id> <address>` or `page not
    shown: <reason>`."""
    try:
        sent, reason = _send_page(data, text)
    except Exception as exc:  # the report is printed; a page is an extra
        sent, reason = None, "the page could not be made (%s)" \
            % type(exc).__name__
    sys.stdout.write("page: %s\n" % sent if sent
                     else "page not shown: %s\n" % reason)


def _send_page(data, text):
    """`(sent, None)` once the page of `data` is with the review surface, where
    `sent` is the review id and the address of its bar, else `(None, reason)`.
    The reason names no folder above the vault."""
    import reviewlib
    from commands import review
    from compassapi import usagepage

    try:
        vault = vaultlib.find_vault_root()
    except FileNotFoundError:
        return None, "no .compass vault"
    record, page = usagepage.write(data, vault, text)
    try:
        review._prepare([str(record), str(page)], True)
    except reviewlib.GitUnavailable:
        pass  # `review.run` words the refusal; the earlier page stays open
    else:
        _close_earlier_pages(vault, record)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = review.run([str(record), str(page), "--read-only",
                           "--title", usagepage.get_title(data)])
    said = (err.getvalue() + out.getvalue()).strip()
    requested = re.search(r"^requested (\S+) ", out.getvalue(), re.M)
    if code == 0 and requested and "did not start" not in said:
        review_id = requested.group(1)
        return review_id + review.get_address(vault, review_id), None
    lines = said.splitlines() or ["the review did not start"]
    reason = re.sub(r"^(compass review|not shown|not configured): ", "",
                    lines[0])
    for folder in (str(vault.parent) + os.sep, vault.parent.as_posix() + "/"):
        reason = reason.replace(folder, "")
    return None, reason


def _close_earlier_pages(vault, record):
    """Close the open pages to read of earlier records of the same kind as
    `record`, so one page of each kind is live."""
    import reviewlib

    what = record.stem.rsplit("-", 1)[1]
    oldest = time.time() - reviewlib.REVISE_SECONDS
    for earlier in record.parent.glob("*-%s.md" % what):
        if earlier == record or earlier.stat().st_mtime < oldest:
            continue
        for path, _ in reviewlib.open_answered(vault, earlier, read_only=True):
            reviewlib.closed_path(path).write_bytes(b"")


# ----- compass usage trial


def _run_trial(args):
    import triallib
    from compassapi import readings, trials

    if any(arg in ("-h", "--help") for arg in args):
        sys.stdout.write(USAGE)
        return 0
    try:
        action, options = _parse_trial(args)
        project = _find_trial_project()
        _remove_left(project)
        if action == "new":
            _make_trial(project, options)
        else:
            trial = trials.load(project, options.get("--trial", trials.LATEST))
            views = {"add": _add_task, "next": _start_next_run, "done": _end_run,
                     "show": _show_trial}
            views[action](project, trial, options)
    except _UsageError as exc:
        sys.stderr.write("compass usage trial: %s\n%s\n"
                         % (exc, TRIAL_USAGE_LINE))
        return 1
    except (trials.TrialError, triallib.TrialRunError,
            readings.ReadingError) as exc:
        sys.stderr.write("compass usage trial: %s\n" % exc)
        return 1
    except OSError as exc:
        sys.stderr.write("compass usage trial: could not read or write the "
                         "files it needs (%s)\n" % type(exc).__name__)
        return 1
    return 0


def _parse_trial(args):
    """`(action, {option: value})`; a flag's value is True."""
    from compassapi import readings

    if not args or args[0] not in TRIAL_ACTIONS:
        raise _UsageError("name one of %s" % ", ".join(TRIAL_ACTIONS))
    action = args[0]
    options = {}
    index = 1
    while index < len(args):
        name, equals, value = args[index].partition("=")
        if name not in TRIAL_ACTIONS[action]:
            raise _UsageError("%s does not take that argument" % action)
        if name in TRIAL_FLAGS:
            if equals:
                raise _UsageError("%s takes no value" % name)
            value = True
        elif not equals:
            index += 1
            if index == len(args):
                raise _UsageError("%s needs a value" % name)
            value = args[index]
        options[name] = value
        index += 1
    if action == "add":
        for name in ("--label", "--prompt-file", "--test"):
            if not options.get(name, "").strip():
                raise _UsageError("add needs %s" % name)
    if "--json" in options and "--page" in options:
        raise _UsageError("--page does not go with --json")
    try:
        readings.check_label(options.get("--label"))
    except readings.ReadingError as exc:
        raise _UsageError(str(exc)) from None
    return action, options


def _find_trial_project():
    """The folder above the project's vault, else the current folder."""
    try:
        return vaultlib.find_vault_root(honor_env=False).parent
    except FileNotFoundError:
        return Path.cwd()


def _get_open_folder(trial):
    return Path(trial["open"]["folder"]) if trial["open"] else None


def _remove_left(project):
    """Try again to remove the run folders every trial still lists, the folder
    of an open run excepted."""
    import triallib
    from compassapi import trials

    for row in trials.listing(project):
        if row["damaged"]:
            continue
        try:
            trial = trials.load(project, row["id"])
            open_folder = _get_open_folder(trial)
            for folder in trials.left(trial):
                if folder != open_folder and triallib.remove(folder):
                    trials.clear_left(project, row["id"], folder)
        except (OSError, trials.TrialError, triallib.TrialRunError):
            continue  # still listed, so a later action tries again


def _make_trial(project, options):
    from compassapi import trials

    print("made trial %s" % trials.new(project, options.get("--label")))


def _read_prompt(path):
    try:
        text = Path(path).read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _UsageError("the prompt file is not UTF-8") from None
    except OSError:
        raise _UsageError("the prompt file cannot be read") from None
    if not text.strip():
        raise _UsageError("the prompt file is empty")
    return text.replace("\r\n", "\n")


def _add_task(project, trial, options):
    import triallib
    from compassapi import trials

    prompt = _read_prompt(options["--prompt-file"])
    start = triallib.resolve_start(project, options.get("--start", "HEAD"))
    number = trials.add_task(project, trial["id"], options["--label"], prompt,
                             options["--test"], start)
    print("added task %d" % number)


def _quote_word(word):
    """`word` as one word of a command line of this platform."""
    if os.name != "nt":
        return shlex.quote(word)
    return word if re.fullmatch(r"[\w.:/-]+", word) else '"%s"' % word


def _name_interpreter():
    """The first words of a command line that runs a Python script: the name of
    this interpreter when the shell finds it, else the `py` launcher of Windows,
    else this interpreter's path."""
    name = re.sub(r"(?i)\.exe$", "",
                  os.path.basename(sys.executable or "python"))
    if shutil.which(name):
        return name
    if os.name == "nt" and shutil.which("py"):
        return "py -3"
    return _quote_word(sys.executable or name)


def _name_launcher():
    """`<interpreter> <launcher>`: the words that run this CLI again, naming the
    launcher as it was run. A relative launcher is given in full when it goes up
    a folder or was run from outside the project's folder, so the words also run
    from that folder."""
    launcher = sys.argv[0]
    if not os.path.isabs(launcher) and (
            ".." in Path(launcher).parts
            or Path.cwd().resolve() != _find_trial_project().resolve()):
        launcher = os.path.abspath(launcher)
    if os.name == "nt" and launcher.startswith("\\\\"):
        launcher = launcher.replace("\\", "/")
    return "%s %s" % (_name_interpreter(), _quote_word(launcher))


def _build_command(action, trial, options):
    """The command line of `action` that reaches the same trial as `options`."""
    named = " --trial %s" % trial["id"] if "--trial" in options else ""
    return "%s usage trial %s%s" % (_name_launcher(), action, named)


def _start_next_run(project, trial, options):
    from compassapi import trials

    if trial["open"] is None:
        if not trial["tasks"]:
            raise trials.TrialError("the trial has no task: add one with %s"
                                    % _build_command("add", trial, options))
        run = trials.next_run(trial)
        if run is None:
            print("all runs done: %s" % _build_command("show", trial, options))
            return
        _open_run(project, trial, run)
        trial = trials.load(project, trial["id"])
    _print_run(trial, options)


def _open_run(project, trial, run):
    """Prepare the folder of `run` and mark the run open. The folder is listed
    as left until the run is open, so a preparation that stops part way is
    removed, at once or by a later action."""
    import triallib
    from compassapi import trials

    task = trial["tasks"][run["task"] - 1]
    folder = (trials.folder(project, trial["id"]) / "runs"
              / trials.run_name(run))
    if os.path.lexists(folder):
        raise triallib.TrialRunError(
            "the run folder %s already exists: close what has it open, or move "
            "it away" % folder)
    trials.leave(project, trial["id"], folder)
    try:
        # git refuses a path it still lists as a worktree: one whose folder
        # was deleted by hand, or one left locked by a `worktree add` that
        # was killed.
        triallib.prune_worktree(project, folder)
        base = triallib.prepare(project, folder, task["start"], run["arm"])
        trials.open_run(project, trial["id"], run, folder, base)
    except BaseException:
        _abandon_run(project, trial["id"], folder)
        raise
    trials.clear_left(project, trial["id"], folder)


def _abandon_run(project, trial_id, folder):
    """Remove the folder of a run that did not open."""
    import triallib
    from compassapi import trials

    try:
        open_folder = _get_open_folder(trials.load(project, trial_id))
        if open_folder != folder and triallib.remove(folder):
            trials.clear_left(project, trial_id, folder)
    except (OSError, trials.TrialError, triallib.TrialRunError):
        pass  # the folder stays listed; the failure that led here is raised


def _print_run(trial, options):
    opened = trial["open"]
    task = trial["tasks"][opened["task"] - 1]
    lines = [
        "Task %d: %s (%s, attempt %d), %s Compass"
        % (opened["task"], task["label"], opened["slot"], opened["attempt"],
           opened["arm"]),
        "Run folder: %s" % opened["folder"],
    ]
    if not _is_run_folder(opened["folder"]):
        lines.append("The run folder is gone or incomplete: run `%s --drop`, "
                     "then `%s`."
                     % (_build_command("done", trial, options),
                        _build_command("next", trial, options)))
    lines += [
        "===== prompt starts =====",
        task["prompt"].rstrip("\n"),
        "===== prompt ends =====",
        "1. Open Claude Code in the run folder.",
        "2. Give it the prompt, and take the recommended option at every "
        "question it asks.",
        "3. When the task is done, close the session and run `%s` from the "
        "project's own folder." % _build_command("done", trial, options),
    ]
    print("\n".join(lines))


def _end_run(project, trial, options):
    import triallib
    from compassapi import trials

    opened = trial["open"]
    if opened is None:
        raise trials.TrialError("no run is open")
    name = trials.run_name(opened)
    folder = Path(opened["folder"])
    out_dir = trials.folder(project, trial["id"])
    if "--drop" in options:
        line = "%s: dropped; its slot comes again." % name
        if folder.is_dir() and not _is_run_folder(folder):
            # Its changes cannot be saved as a patch, so it is not removed.
            removed = True
            line += " Its folder is incomplete and stays where it is."
        else:
            removed = triallib.discard(folder, opened["base"], out_dir, name)
    else:
        result = _finish_run(
            trial, out_dir, name,
            _build_command("done", trial, options) + " --drop")
        removed = result["removed"]
        line = _format_done(name, result)
    # Listed before the run closes, so a closed run never loses its folder.
    if not removed:
        trials.leave(project, trial["id"], folder)
    if "--drop" in options:
        trials.drop_run(project, trial["id"])
    else:
        trials.record_run(project, trial["id"], result)
    print(line)
    if not removed:
        print("The folder of %s is in use; a later action removes it, so make "
              "no more changes in it." % name)


def _is_run_folder(folder):
    """Whether `folder` still holds the link to its worktree, which saving its
    changes needs."""
    return os.path.isfile(os.path.join(folder, ".git"))


def _finish_run(trial, out_dir, name, drop_command):
    """The result of the open run: the one kept from an earlier `done` that
    could not record it, else what `triallib.finish` gives, kept at once. A
    run folder that outlived a kept result has its changes saved again, as
    `<name>-later.patch`, before it is removed."""
    import triallib

    opened = trial["open"]
    folder = Path(opened["folder"])
    kept = out_dir / (name + RESULT_SUFFIX)
    try:
        result = json.loads(kept.read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        result = None
    if isinstance(result, dict) and "arm_check" in result:
        if _is_run_folder(folder):
            result["removed"] = triallib.discard(
                folder, opened["base"], out_dir, name + "-later")
        else:
            result["removed"] = not os.path.lexists(folder)
        return result
    if not _is_run_folder(folder):
        raise triallib.TrialRunError(
            "the run folder is gone or incomplete: run %s" % drop_command)
    result = triallib.finish(
        folder, trial["tasks"][opened["task"] - 1]["test"], opened["base"],
        out_dir, opened["arm"], name)
    temporary = kept.with_name(kept.name + ".tmp")
    try:
        temporary.write_bytes(json.dumps(result).encode("utf-8"))
        os.replace(temporary, kept)
    except OSError:
        pass  # `record_run`, which follows, then holds the only copy
    return result


def _has_passed(tests):
    return tests["exit"] == 0 and not tests["timed_out"]


def _format_done(name, result):
    reading = result["reading"]
    totals = reading["totals"]
    tokens = sum(totals.get(key, 0) for key in (
        "input", "output", "cache_read", "cache_write", "cache_write_1h"))
    cost = None if reading.get("unpriced_models") else reading.get("cost_usd")
    tests = result["tests"]
    outcome = "pass" if _has_passed(tests) else "fail"
    if tests["timed_out"]:
        outcome += " (timed out)"
    elif tests["passed"] is not None:
        outcome += " (%d passed, %d failed)" % (tests["passed"],
                                                tests["failed"])
    check = result["arm_check"]
    if check != "ok":
        check = "failed: %s; the run is rejected and its slot comes again" % check
    return "%s: %s tokens, %s, tests %s, arm check %s" % (
        name, "{:,}".format(tokens), format_money(cost), outcome, check)


def _show_trial(project, trial, options):
    from compassapi import trials

    data = trials.compare(trial)
    if "--json" in options:
        print(json.dumps(data))
        return
    text = format_trial(data)
    sys.stdout.write(text)
    if "--page" in options:
        _show_page(data, text)


def _format_change(percent, pattern):
    return "not known yet" if percent is None else pattern.format(percent)


def format_trial(data):
    """The report of a trial: the dictionary of `trials.compare`."""
    from compassapi import trials, usagepage

    by_tokens = data["measure"] == trials.MEASURE_TOKENS
    head = "Trial %s" % data["id"]
    if data["label"]:
        head += " (%s)" % data["label"]
    head += ": %s, %d of %d runs done, %s" % (
        format_count(data["tasks"], "task"), data["runs_done"],
        data["runs_needed"],
        "compared by tokens" if by_tokens else "cost at list price")
    lines = [head]
    for entry in data["per_task"]:
        cells = []
        for slot, _ in trials.SLOTS:
            run = entry["runs"].get(slot)
            if run is None:
                cells.append("%s not run" % slot)
                continue
            figure = "{:,} tokens".format(run["tokens"]) if by_tokens \
                else format_money(run["cost_usd"])
            cells.append("%s %s %s" % (slot, figure,
                                       "pass" if run["passed"] else "fail"))
        lines.append("Task %d, %s: %s"
                     % (entry["task"], entry["label"], ", ".join(cells)))
    chance, change = data["chance"], data["change"]
    lines.append("")
    spread = "not known yet" if chance["percent"] is None \
        else usagepage.format_chance_range(chance["percent"])
    lines.append("Chance change: %s (with-2 against with-1); tasks whose test "
                 "result differs between them: %d" % (spread, chance["flips"]))
    lines.append("Compass change: %s (with-1 against without-1); tasks that "
                 "pass only with Compass: %d, only without it: %d"
                 % (_format_change(change["percent"],
                                   "{:+.1f}% " + data["measure"]),
                    change["with_only"], change["without_only"]))
    lines.append("Verdict on %s: %s" % (data["measure"],
                                        data["verdicts"]["cost"]))
    lines.append("Verdict on tests: %s" % data["verdicts"]["tests"])
    lines.extend("Warning: " + warning for warning in data["warnings"])
    lines.append("")
    lines.extend((usagepage.TRIAL_CHANCE_NOTE, COST_NOTE))
    return "\n".join(lines) + "\n"


# ----- saved readings


def _list(options):
    from compassapi import readings

    try:
        rows = readings.listing(Path.cwd())
    except OSError as exc:
        sys.stderr.write("compass usage tokens: could not read the saved "
                         "readings (%s)\n" % type(exc).__name__)
        return 1
    if options["json"]:
        sys.stdout.write(json.dumps(rows) + "\n")
        return 0
    if not rows:
        sys.stdout.write("no saved readings\n")
        return 0
    lines = ["Saved readings, oldest first"]
    for row in rows:
        if row["damaged"]:
            lines.append("  %s  %s" % (row["id"], row["reason"]))
            continue
        lines.append("  %s  last %s  %s  method %d  %s%s" % (
            row["id"], format_count(row["days"], "day"), row["scope"],
            row["method"], format_count(row["requests"], "request"),
            "  " + row["label"] if row["label"] else ""))
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def _compare(options):
    from compassapi import readings

    cwd = Path.cwd()
    try:
        old = readings.load(cwd, options["compare"])
        if options["compare_new"]:
            new = readings.load(cwd, options["compare_new"])
        else:
            new = readings.snapshot(
                readings.fresh(old, cwd, options["same_period"]), cwd)
    except readings.ReadingError as exc:
        sys.stderr.write("compass usage tokens: %s\n" % exc)
        return 1
    except OSError as exc:
        sys.stderr.write("compass usage tokens: could not read the files it "
                         "needs (%s)\n" % type(exc).__name__)
        return 1
    result = readings.compare(old, new, options["same_period"])
    result["parts_total"] = len(result["parts"])
    result["parts"] = result["parts"][:options["top"]]
    if options["json"]:
        sys.stdout.write(json.dumps(result) + "\n")
        return 0
    text = format_comparison(result)
    sys.stdout.write(text)
    if options["page"]:
        _show_page(result, text)
    return 0


def _head_line(name, head, fresh_name):
    what = head["id"] or fresh_name
    if head["label"]:
        what += " (%s)" % head["label"]
    period = head["period"].get("to") or "?"
    total = head["totals"]
    tokens = (total["input"] + total["output"] + total["cache_read"]
              + total["cache_write"] + total["cache_write_1h"])
    return "%s: %s, last %s to %s, %s, Compass %s, method %d, %s, %s, %s tokens, %s" % (
        name, what, format_count(head["days"], "day"), period[:10], head["scope"],
        head["version"] or "unknown", head["method"],
        format_count(head["sessions"], "session"),
        format_count(head["requests"], "request"), "{:,}".format(tokens),
        format_money(head["cost_usd"]))


def format_figure(value, kind):
    """A figure of a comparison as text: `money`, `percent` (0 to 100),
    `share` (0 to 1) or a count; `-` for None."""
    if value is None:
        return "-"
    if kind == "money":
        return "${:,.2f}".format(value) if value >= 0.005 else (
            "$0.00" if value == 0 else "<$0.01")
    if kind == "percent":
        return "{:.1f}%".format(value)
    if kind == "share":
        return "{:.1f}%".format(value * 100)
    return "{:,.0f}".format(value)


def _grid(supers, rows):
    """Aligned lines: a first column of names, then pairs of old and new
    figures under the headings in `supers`."""
    head2 = [""] + ["old", "new"] * len(supers)
    table = [head2] + rows
    widths = [max(len(row[i]) for row in table) for i in range(len(head2))]
    for i, title in enumerate(supers):
        span = widths[1 + 2 * i] + 2 + widths[2 + 2 * i]
        if len(title) > span:
            widths[2 + 2 * i] += len(title) - span
    lines = []
    top = ["".ljust(widths[0])]
    for i, title in enumerate(supers):
        top.append(title.ljust(widths[1 + 2 * i] + 2 + widths[2 + 2 * i]))
    lines.append("  " + "  ".join(top).rstrip())
    for row in table:
        cells = [row[0].ljust(widths[0])] + [
            cell.rjust(widths[i + 1]) for i, cell in enumerate(row[1:])]
        lines.append("  " + "  ".join(cells))
    return lines


def _share_range(entry):
    if entry is None:
        return "no days"
    return "lowest {} on {}, highest {} on {}".format(
        format_figure(entry["low"]["share"], "share"), entry["low"]["day"],
        format_figure(entry["high"]["share"], "share"), entry["high"]["day"])


def format_comparison(result):
    """The report of a comparison: `readings.compare`'s dictionary, its parts
    cut to the ones to list and `parts_total` holding their full count."""
    fresh_name = "same period read again" if result["same_period"] \
        else "fresh reading"
    lines = [_head_line("Old", result["old"], "reading"),
             _head_line("New", result["new"], fresh_name)]
    for warning in result["warnings"]:
        lines.append("Warning: " + warning["text"])
    lines.append("")
    rows = []
    for name, group in result["groups"].items():
        rows.append([name] + [
            format_figure(group[side][key], kind) for key, kind in (
                ("cost_share", "share"), ("tokens_per_1000", "count"),
                ("cost_per_1000", "money")) for side in ("old", "new")])
    lines.append("Groups")
    lines.extend(_grid(("share of cost", "tokens per 1,000 requests",
                        "cost per 1,000 requests"), rows))
    lines.append("")
    shown = result["parts"]
    lines.append("Top %d of %d parts by change in cost per 1,000 requests"
                 % (len(shown), result.get("parts_total", len(shown))))
    rows = []
    for part in shown:
        tag = "" if part["status"] == "changed" else " (%s)" % part["status"]
        cells = ["%s / %s%s" % (part["group"], part["part"], tag)]
        for key, kind in (("carried_percent", "percent"),
                          ("tokens_per_carrying_request", "count"),
                          ("tokens_per_1000", "count"),
                          ("cost_per_1000", "money")):
            for side in ("old", "new"):
                cells.append(format_figure((part[side] or {}).get(key), kind))
        rows.append(cells)
    lines.extend(_grid(("requests carrying it", "tokens per carrying request",
                        "tokens per 1,000 requests", "cost per 1,000 requests"),
                       rows))
    lines.append("")
    lines.append("Compass text share of cost by day, old: %s; new: %s" % (
        _share_range(result["days"]["old"]), _share_range(result["days"]["new"])))
    lines.append(COMPARE_NOTE)
    return "\n".join(lines) + "\n"
