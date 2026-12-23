"""Reading pages: draw a token reading, or a comparison of two, as a Markdown record and a page with bars.

`write(data, vault, text=None)` takes the dictionary of
`tokens.Reading.as_dict()`, of `readings.compare()` or of `trials.compare()`
and writes two files of one name in `<vault>/tmp/token-readings/`, a folder
git ignores: `<UTC time>-reading`, `<UTC time>-compare` or
`<UTC time>-trial`, as `.md` and `.html`. The record holds the text of
`compass usage tokens`, or for a trial the text the caller gives, which a
trial requires. The page is drawn from the numbers alone, holds its own styles
and inline SVG bars, runs no script and loads nothing from an address. It
holds what the dictionary holds: no path, session id or message text.

A reading page shows the period and totals, one bar cut into the three groups,
the 15 dearest parts and the rest, the Compass text share of each day and the
method. A comparison page shows both readings and the warnings, a pair of bars
for each group and for each part that changed most per 1,000 requests, and the
daily range of the Compass text share of each reading as a band. A reading
with no price draws tokens where it would draw cost.

A trial page shows the two verdicts, three bars for each task on one scale,
each with its pass or fail, Compass's change as a bar over the band of the
chance change, the counts of tasks that pass with one arm only, and the
warnings. The band and the change bar lie on `log1p(percent / 100)`, the scale
the cost verdict compares, so the bar leaves the band when the change is larger
than chance.
"""

import math
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import vaultlib
from commands import usage as report
from compassapi import parts, trials

SUBDIR = "token-readings"
READING = "reading"
COMPARE = "compare"
TRIAL = "trial"
TITLES = {READING: "Where Compass's tokens went",
          COMPARE: "Two readings compared",
          TRIAL: "Your tasks with and without Compass"}
TOP = 15
TRIAL_CHANCE_NOTE = ("An identical run twice shows how much a result changes "
                     "by chance; a difference inside that is no result.")
NO_RUN_LINE = "no run recorded yet"

_GROUP_COLOURS = {parts.GROUP_COMPASS: "#2563eb",
                  parts.GROUP_AGENTS: "#d97706",
                  parts.GROUP_OTHER: "#94a3b8"}
_OLD_COLOUR = "#94a3b8"
_NEW_COLOUR = "#2563eb"
_BAND_COLOUR = "#93c5fd"
_MARK_COLOUR = "#1e3a8a"
_GOOD_COLOUR = "#16a34a"
_BAD_COLOUR = "#dc2626"
_LEVEL_COLOUR = "#64748b"
_OPEN_COLOUR = "#b45309"
_VERDICT_COLOURS = {trials.TOO_FEW: _OPEN_COLOUR,
                    trials.COSTS_MORE: _BAD_COLOUR,
                    trials.COSTS_LESS: _GOOD_COLOUR,
                    trials.INSIDE_CHANCE: _LEVEL_COLOUR,
                    trials.PASSES_MORE: _GOOD_COLOUR,
                    trials.PASSES_FEWER: _BAD_COLOUR,
                    trials.NO_RESULT: _LEVEL_COLOUR}
_RUN_ROWS = {"with-1": ("with Compass", _NEW_COLOUR),
             "with-2": ("with Compass again", "#60a5fa"),
             "without-1": ("without Compass", _OLD_COLOUR)}

_STYLE = """\
body{margin:0;background:#fff;color:#0f172a;font:15px/1.45 system-ui,sans-serif}
main{max-width:60rem;margin:0 auto;padding:1.5rem}
h1{font-size:1.4rem;margin:0 0 1rem}
h2{font-size:1.05rem;margin:1.6rem 0 .5rem}
.cells{display:flex;flex-wrap:wrap;gap:.35rem;align-items:center;margin:.35rem 0}
.cell{background:#f1f5f9;border-radius:4px;padding:.1rem .45rem;white-space:nowrap}
.warn{background:#fef3c7;border-left:4px solid #b45309;padding:.35rem .6rem;margin:.35rem 0}
.row{display:grid;grid-template-columns:minmax(10rem,19rem) minmax(5rem,1fr) 4rem 12rem 6rem;gap:.5rem;align-items:center;margin:.2rem 0}
.day{display:grid;grid-template-columns:7rem 1fr 5rem;gap:.5rem;align-items:center;margin:.15rem 0}
.pair{display:block;margin:.6rem 0}
.line{display:grid;grid-template-columns:3rem 1fr 9rem;gap:.5rem;align-items:center;margin:.1rem 0}
.name{overflow-wrap:anywhere}
.bar{display:block;width:100%;height:.85rem;background:#f8fafc}
.note{background:#f1f5f9;border-radius:4px;padding:.35rem .6rem;color:#334155}
"""

_TRIAL_STYLE = """\
.task{margin:.9rem 0}
.task .name{font-weight:600;margin:0 0 .2rem}
.run{display:grid;grid-template-columns:10rem minmax(5rem,1fr) 8rem 3.5rem;gap:.5rem;align-items:center;margin:.1rem 0}
.figure .bar{height:2.4rem}
.axis{display:flex;justify-content:space-between;color:#475569;font-size:.85rem}
"""


def detect_kind(data: Dict[str, Any]) -> str:
    """`trial` for the dictionary of a trial's comparison, `compare` for that
    of two readings, else `reading`."""
    if data.get("kind") == TRIAL:
        return TRIAL
    return COMPARE if "old" in data and "new" in data else READING


def get_title(data: Dict[str, Any]) -> str:
    """The heading of the page of `data`, also the title of its review."""
    return TITLES[detect_kind(data)]


def write(data: Dict[str, Any], vault: Union[str, Path],
          text: Optional[str] = None) -> Tuple[Path, Path]:
    """Write the record and the page of the reading or comparison `data` below
    the `.compass` folder `vault` and return `(record, page)`. `text` is the
    record's text; without it the text of `compass usage tokens` is drawn from
    `data`. A trial has no such text, so it raises `ValueError` without one and
    writes nothing."""
    kind = detect_kind(data)
    style = _STYLE
    if kind == TRIAL:
        if text is None:
            raise ValueError("the record of a trial needs its text")
        body, style = _draw_trial_body(data), _STYLE + _TRIAL_STYLE
    elif kind == COMPARE:
        text = report.format_comparison(data) if text is None else text
        body = _draw_compare_body(data)
    else:
        text = report.format_report(data) if text is None else text
        body = _draw_reading_body(data)
    record, page = _pick_names(Path(vault) / "tmp" / SUBDIR, kind)
    record.parent.mkdir(parents=True, exist_ok=True)
    ignore = record.parent / ".gitignore"
    if not ignore.exists():
        vaultlib.write_text_lf(ignore, "*\n")
    vaultlib.write_text_lf(record, "# %s\n\n```text\n%s```\n"
                           % (TITLES[kind], text))
    vaultlib.write_text_lf(page, _draw_document(TITLES[kind], body, style))
    return record, page


def _pick_names(folder: Path, kind: str) -> Tuple[Path, Path]:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    number = 1
    while True:
        middle = "" if number == 1 else "-%d" % number
        base = "%s%s-%s" % (stamp, middle, kind)
        record, page = folder / (base + ".md"), folder / (base + ".html")
        if not record.exists() and not page.exists():
            return record, page
        number += 1


def _draw_document(heading: str, body: str, style: str) -> str:
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            "<title>%s</title>\n<style>\n%s</style>\n</head>\n<body>\n<main>\n"
            "<h1>%s</h1>\n%s</main>\n</body>\n</html>\n"
            % (escape(heading), style, escape(heading), body))


# ----- pieces


def _draw_section(name: str, heading: str, inner: Sequence[str]) -> str:
    head = "<h2>%s</h2>\n" % escape(heading) if heading else ""
    return '<section id="%s">%s%s</section>\n' % (name, head, "\n".join(inner))


def _draw_cell(text: str, colour: str = "") -> str:
    style = ' style="border-left:.7rem solid %s"' % colour if colour else ""
    return '<span class="cell"%s>%s</span>' % (style, escape(text))


def _draw_cells(*items: str) -> str:
    return '<p class="cells">%s</p>' % " ".join(items)


def _draw_warning(text: str) -> str:
    return '<p class="warn">%s</p>' % escape(text)


def _draw_rect(css: str, x: float, width: float, colour: str,
               y: int = 0, height: int = 10) -> str:
    return ('<rect class="%s" x="%.2f" y="%d" width="%.2f" height="%d" '
            'fill="%s"/>' % (css, x, y, width, height, colour))


def _draw_svg(*rects: str) -> str:
    return ('<svg class="bar" viewBox="0 0 100 10" preserveAspectRatio="none" '
            'aria-hidden="true">%s</svg>' % "".join(rects))


def _measure_length(value: Optional[float], whole: float) -> float:
    """`value` as a length of a bar whose full length, 100, stands for
    `whole`."""
    if not value or whole <= 0:
        return 0.0
    return max(0.0, min(100.0, value / whole * 100.0))


def _draw_bar(css: str, value: Optional[float], whole: float,
              colour: str) -> str:
    return _draw_svg(_draw_rect(css, 0, _measure_length(value, whole), colour))


def _format_percent(share: Optional[float]) -> str:
    return "{:.1f}%".format((share or 0.0) * 100)


# ----- the reading page


def _draw_reading_body(data: Dict[str, Any]) -> str:
    priced = data.get("cost_usd") is not None
    view = report.view_reading(data)
    return "".join((
        _draw_reading_head(data), _draw_group_bar(data, priced),
        _draw_part_bars(data, priced), _draw_day_bars(data),
        _draw_reading_notes(data, view, priced)))


def _draw_reading_head(data: Dict[str, Any]) -> str:
    totals = data["totals"]
    requests = totals["requests"]
    if not requests:
        return _draw_section("head", "", [_draw_cells(_draw_cell(
            "no requests in the last %s"
            % report.format_count(data["days"], "day")))])
    period = data.get("period") or {}
    tokens = sum(totals[key] for key in (
        "input", "output", "cache_read", "cache_write", "cache_write_1h"))
    items = [
        _draw_cell("%s to %s" % ((period.get("from") or "?")[:10],
                                 (period.get("to") or "?")[:10])),
        _draw_cell(report.format_count(data["sessions"], "session")),
        _draw_cell(report.format_count(requests, "request")),
        _draw_cell("{:,} tokens, exact".format(tokens)),
        _draw_cell("no price" if data.get("cost_usd") is None
                   else "%s at list price, not a charge"
                   % report.format_money(data["cost_usd"]))]
    if data.get("projects", 1) > 1:
        items.insert(2, _draw_cell(
            report.format_count(data["projects"], "project")))
    inner = [_draw_cells(*items)]
    for model in data.get("unpriced_models") or []:
        inner.append(_draw_warning(
            "No price for model %s; its tokens are counted and add no cost."
            % report.clean_name(model)))
    if data.get("unsplit_requests"):
        inner.append(_draw_warning(
            "%s could not be split (their session has no request shape) and "
            "show as one part."
            % report.format_count(data["unsplit_requests"], "request")))
    return _draw_section("head", "", inner)


def _draw_group_bar(data: Dict[str, Any], priced: bool) -> str:
    key = "cost_share" if priced else "token_share"
    rects, legend, start = [], [], 0.0
    for name, row in data["by_group"].items():
        width = _measure_length(row.get(key), 1.0)
        colour = _GROUP_COLOURS.get(name, _OLD_COLOUR)
        rects.append(_draw_rect("group", start, width, colour))
        share = _format_percent(row.get(key))
        legend.append(_draw_cell("%s %s" % (name, share), colour))
        start += width
    return _draw_section("groups", "Share of %s by group"
                    % ("cost" if priced else "tokens"),
                         [_draw_svg(*rects), _draw_cells(*legend)])


def _pick_amount(row: Dict[str, Any], priced: bool) -> float:
    return (row["cost_usd"] or 0.0) if priced else row["tokens"]["total"]


def _draw_part_bars(data: Dict[str, Any], priced: bool) -> str:
    rows = data["by_part"]
    shown, rest = rows[:TOP], rows[TOP:]
    drawn = [("part", "%s / %s" % (r["group"], r["part"]),
              _GROUP_COLOURS.get(r["group"], _OLD_COLOUR), _pick_amount(r, priced),
              r["tokens"]["total"], r["cost_usd"]) for r in shown]
    if rest:
        costs = [r["cost_usd"] for r in rest if r["cost_usd"] is not None]
        drawn.append((
            "rest", "other (%s)" % report.format_count(len(rest), "more part"),
            "#cbd5e1", sum(_pick_amount(r, priced) for r in rest),
            sum(r["tokens"]["total"] for r in rest),
            sum(costs) if costs else None))
    whole = sum(_pick_amount(r, priced) for r in rows)
    longest = max((entry[3] for entry in drawn), default=0.0)
    inner = []
    for css, name, colour, amount, tokens, cost in drawn:
        inner.append(
            '<div class="row"><span class="name">%s</span>%s%s%s%s</div>' % (
                escape(name), _draw_bar(css, amount, longest, colour),
                _draw_cell(_format_percent(amount / whole if whole else 0.0)),
                _draw_cell("{:,} tokens".format(round(tokens))),
                _draw_cell(report.format_money(cost))))
    heading = "Top %d parts by estimated %s" % (
        len(shown), "cost" if priced else "tokens")
    return _draw_section("parts", heading, inner)


def _compute_day_share(day: Dict[str, Any]) -> float:
    key = "tokens" if day.get("cost_usd") is None else "cost_usd"
    whole = sum((g.get(key) or 0.0) for g in day["groups"].values())
    mine = (day["groups"].get(parts.GROUP_COMPASS) or {}).get(key) or 0.0
    return mine / whole if whole > 0 else 0.0


def _draw_day_bars(data: Dict[str, Any]) -> str:
    shares = [(day["day"], _compute_day_share(day)) for day in data["by_day"]]
    largest = max((share for _, share in shares), default=0.0)
    colour = _GROUP_COLOURS[parts.GROUP_COMPASS]
    inner = ['<div class="day"><span>%s</span>%s%s</div>' % (
        escape(day), _draw_bar("day", share, largest, colour),
        _draw_cell(_format_percent(share))) for day, share in shares]
    return _draw_section("days", "Compass text share by day", inner)


def _draw_reading_notes(data: Dict[str, Any], view: Any, priced: bool) -> str:
    lines: List[str] = []
    if data["totals"]["requests"]:
        lines.append(report.format_measured_line(view))
        lines.extend(report.list_bound_lines(view, priced))
    lines.append("%s Counting method %d." % (report.SHARES_NOTE,
                                             data["method"]))
    return _draw_section("notes", "", [
        '<p class="note">%s</p>' % escape(line) for line in lines])


# ----- the comparison page


def _draw_compare_body(data: Dict[str, Any]) -> str:
    return "".join((
        _draw_compare_head(data), _draw_group_pairs(data), _draw_part_pairs(data),
        _draw_bands(data),
        '<p class="note">%s</p>\n' % escape(report.COMPARE_NOTE)))


def _draw_reading_cells(name: str, head: Dict[str, Any], fresh_name: str,
                        colour: str) -> str:
    which = head.get("id") or fresh_name
    if head.get("label"):
        which += " (%s)" % head["label"]
    total = head["totals"]
    tokens = sum(total[key] for key in (
        "input", "output", "cache_read", "cache_write", "cache_write_1h"))
    return _draw_cells(
        _draw_cell("%s: %s" % (name, which), colour),
        _draw_cell("last %s to %s" % (report.format_count(head["days"], "day"),
                                      (head["period"].get("to") or "?")[:10])),
        _draw_cell(head["scope"]),
        _draw_cell("Compass %s" % (head.get("version") or "unknown")),
        _draw_cell("method %d" % head["method"]),
        _draw_cell(report.format_count(head["sessions"], "session")),
        _draw_cell(report.format_count(head["requests"], "request")),
        _draw_cell("{:,} tokens".format(tokens)),
        _draw_cell(report.format_money(head.get("cost_usd"))))


def _draw_compare_head(data: Dict[str, Any]) -> str:
    fresh_name = "same period read again" if data.get("same_period") \
        else "fresh reading"
    inner = [_draw_reading_cells("Old", data["old"], "reading", _OLD_COLOUR),
             _draw_reading_cells("New", data["new"], fresh_name, _NEW_COLOUR)]
    inner.extend(_draw_warning(w["text"]) for w in data["warnings"])
    return _draw_section("readings", "", inner)


def _draw_pair(key: str, label: str,
               sides: Sequence[Tuple[str, Optional[float]]],
               whole: float, figure: str) -> str:
    """One labelled pair of bars; `sides` names each side to draw, `old` or
    `new`, with its value."""
    lines = []
    for side, value in sides:
        colour = _OLD_COLOUR if side == "old" else _NEW_COLOUR
        lines.append('<span class="line"><span>%s</span>%s%s</span>' % (
            side, _draw_bar(side, value, whole, colour),
            _draw_cell(report.format_figure(value, figure))))
    return ('<div class="pair" data-pair="%s"><span class="name">%s</span>%s'
            "</div>" % (escape(key), escape(label), "".join(lines)))


def _draw_group_pairs(data: Dict[str, Any]) -> str:
    inner = []
    for metric, unit, figure in (("tokens_per_1000", "tokens", "count"),
                                 ("cost_per_1000", "cost", "money")):
        longest = max((group[side].get(metric) or 0.0
                       for group in data["groups"].values()
                       for side in ("old", "new")), default=0.0)
        for name, group in data["groups"].items():
            inner.append(_draw_pair(
                "%s:%s" % (name, unit), "%s, %s" % (name, unit),
                [(side, group[side].get(metric)) for side in ("old", "new")],
                longest, figure))
    return _draw_section("groups", "Groups, per 1,000 requests", inner)


def _draw_part_pairs(data: Dict[str, Any]) -> str:
    shown = data["parts"][:TOP]

    def get_value(part: Dict[str, Any], side: str,
                  metric: str) -> Optional[float]:
        return (part.get(side) or {}).get(metric)

    priced = any(data[side].get("cost_usd") is not None
                 for side in ("old", "new"))
    metric = "cost_per_1000" if priced else "tokens_per_1000"
    longest = max((get_value(p, side, metric) or 0.0
                   for p in shown for side in ("old", "new")), default=0.0)
    inner = []
    for part in shown:
        name = "%s / %s" % (part["group"], part["part"])
        tag = "" if part["status"] == "changed" else " (%s)" % part["status"]
        sides = [(side, get_value(part, side, metric))
                 for side in ("old", "new") if part.get(side) is not None]
        inner.append(_draw_pair(name, name + tag, sides, longest,
                                "money" if priced else "count"))
    heading = "Top %d of %d parts by change in %s per 1,000 requests" % (
        len(shown), data.get("parts_total", len(data["parts"])),
        "cost" if priced else "tokens")
    return _draw_section("parts", heading, inner)


def _pick_overall_share(data: Dict[str, Any], side: str) -> float:
    group = (data["groups"].get(parts.GROUP_COMPASS) or {}).get(side) or {}
    share = group.get("cost_share")
    return (group.get("token_share") if share is None else share) or 0.0


def _draw_bands(data: Dict[str, Any]) -> str:
    sides = [(side, data["days"][side]) for side in ("old", "new")]
    tops = [entry["high"]["share"] for _, entry in sides if entry]
    tops.extend(_pick_overall_share(data, side) for side, _ in sides)
    scale = min(1.0, max(tops, default=0.0) * 1.1) or 1.0
    inner = []
    for side, entry in sides:
        if entry is None:
            inner.append(_draw_cells(_draw_cell("%s: no days" % side)))
            continue
        low, high = entry["low"], entry["high"]
        overall = _pick_overall_share(data, side)
        start = _measure_length(low["share"], scale)
        width = max(_measure_length(high["share"], scale) - start, 1.0)
        inner.append('<span class="line"><span>%s</span>%s%s</span>' % (
            side,
            _draw_svg(
                _draw_rect("band", min(start, 100.0 - width), width,
                           _BAND_COLOUR),
                _draw_rect("mark", min(_measure_length(overall, scale), 99.0),
                           1.0, _MARK_COLOUR)),
            _draw_cell("whole period %s" % _format_percent(overall))))
        inner.append(_draw_cells(*(
            _draw_cell("%s %s on %s" % (
                name, _format_percent(entry[key]["share"]), entry[key]["day"]))
            for name, key in (("lowest", "low"), ("highest", "high")))))
    inner.append(_draw_cells(
        _draw_cell("band: lowest to highest day", _BAND_COLOUR),
        _draw_cell("line: the whole period", _MARK_COLOUR),
        _draw_cell("full width is %s" % _format_percent(scale))))
    return _draw_section("days", "Daily range of the Compass text share", inner)


# ----- the trial page


def _draw_trial_body(data: Dict[str, Any]) -> str:
    if data["runs_done"]:
        found = (_draw_trial_verdicts(data) + _draw_trial_tasks(data)
                 + _draw_trial_change(data) + _draw_trial_counts(data))
    else:
        found = _draw_section("runs", "", [_draw_cells(
            _draw_cell(NO_RUN_LINE, _OPEN_COLOUR))])
    notes = [_draw_warning(warning) for warning in data["warnings"]]
    notes.append('<p class="note">%s</p>' % escape(TRIAL_CHANCE_NOTE))
    return (_draw_trial_head(data) + found
            + _draw_section("notes", "", notes))


def _draw_trial_head(data: Dict[str, Any]) -> str:
    facts = [data["label"]] if data["label"] else []
    facts.append(report.format_count(data["tasks"], "task"))
    facts.append("%d of %d runs done" % (data["runs_done"],
                                         data["runs_needed"]))
    facts.append("compared by tokens"
                 if data["measure"] == trials.MEASURE_TOKENS
                 else "cost at list price, not a charge")
    return _draw_section("head", "", [
        "<p>%s</p>" % " &middot; ".join(escape(fact) for fact in facts)])


def _draw_trial_verdicts(data: Dict[str, Any]) -> str:
    cells = [
        _draw_cell("%s: %s" % (name, data["verdicts"][key]),
                   _VERDICT_COLOURS[data["verdicts"][key]])
        for name, key in ((data["measure"], "cost"), ("tests", "tests"))]
    return _draw_section("verdicts", "", [_draw_cells(*cells)])


def _draw_trial_tasks(data: Dict[str, Any]) -> str:
    """Three bars for each task, the longest run of the trial filling the
    width."""
    by_tokens = data["measure"] == trials.MEASURE_TOKENS
    key = "tokens" if by_tokens else "cost_usd"
    longest = max((run[key] or 0.0 for task in data["per_task"]
                   for run in task["runs"].values()), default=0.0)
    inner = []
    for task in data["per_task"]:
        name = escape(task["label"] or "task %d" % task["task"])
        if not task["complete"]:
            name += " " + _draw_cell("not complete", _OPEN_COLOUR)
        rows = ['<p class="name">%s</p>' % name]
        for slot, (title, colour) in _RUN_ROWS.items():
            run = task["runs"].get(slot)
            if run is None:
                continue
            value = ("{:,} tokens".format(run[key]) if by_tokens
                     else report.format_money(run[key]))
            passed = run["passed"]
            rows.append(
                '<div class="run"><span>%s</span>%s<span>%s</span>%s</div>' % (
                    title, _draw_bar(slot, run[key], longest, colour),
                    escape(value),
                    _draw_cell("pass" if passed else "fail",
                               _GOOD_COLOUR if passed else _BAD_COLOUR)))
        inner.append('<div class="task">%s</div>' % "".join(rows))
    return _draw_section("tasks", "Each task, run three times", inner)


def _measure_log(percent: float) -> float:
    """A percent of change as a log ratio, so a halving and a doubling have the
    same size."""
    return math.log1p(max(percent / 100.0, -0.999999))


def format_chance_range(percent: float) -> str:
    """The chance change to both sides: the fall and the rise of the same size
    as `percent`, each with its sign."""
    return "%+.1f%% to %+.1f%%" % (
        math.expm1(-_measure_log(percent)) * 100, percent)


def _draw_trial_change(data: Dict[str, Any]) -> str:
    """Compass's change as a bar from the middle, over the band that reaches as
    far as the chance change to each side."""
    change = data["change"]["percent"]
    chance = data["chance"]["percent"]
    heading = "Compass's change against the chance change"
    if change is None:
        return _draw_section("change", heading, [
            '<p class="note">No change to draw yet.</p>'])
    moved = _measure_log(change)
    spread = None if chance is None else _measure_log(chance)
    half = max(abs(moved), spread or 0.0) * 1.1 or 1.0
    scale = 50.0 / half
    rects, legend = [], []
    if spread is not None:
        rects.append(_draw_rect("band", 50.0 - spread * scale,
                                2 * spread * scale, _BAND_COLOUR))
        legend.append(_draw_cell("band: chance change "
                                 + format_chance_range(chance), _BAND_COLOUR))
    rects.append(_draw_rect("change", 50.0 + min(moved, 0.0) * scale,
                            abs(moved) * scale, _MARK_COLOUR, y=3, height=4))
    rects.append(_draw_rect("middle", 49.85, 0.3, _LEVEL_COLOUR))
    legend.append(_draw_cell("bar: Compass's change %+.1f%%" % change,
                             _MARK_COLOUR))
    unit = data["measure"]
    axis = ('<div class="axis"><span>%s %s with Compass</span>'
            "<span>no change</span><span>more %s with Compass</span></div>"
            % ("fewer" if unit == trials.MEASURE_TOKENS else "less",
               unit, unit))
    return _draw_section("change", heading, [
        '<div class="figure">%s%s</div>' % (_draw_svg(*rects), axis),
        _draw_cells(*legend)])


def _draw_trial_counts(data: Dict[str, Any]) -> str:
    change = data["change"]
    return _draw_section("counts", "Tasks by their tests", [_draw_cells(
        _draw_cell("pass only with Compass: %d" % change["with_only"],
                   _GOOD_COLOUR),
        _draw_cell("pass only without Compass: %d" % change["without_only"],
                   _BAD_COLOUR),
        _draw_cell("differ between the two runs with Compass: %d"
                   % data["chance"]["flips"], _BAND_COLOUR))])
