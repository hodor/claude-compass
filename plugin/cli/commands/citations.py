"""`compass citations` - follow and rank citations on OpenAlex and Semantic
Scholar.

Subcommands:

- `follow --seed ID... --out LEDGER` walks each seed's references and citing
  works on both services and appends the result to the ledger.
- `view --ledger LEDGER` prints one row per work derived from the ledger.
- `rank --ledger LEDGER [--scores FILE]` orders those rows.
- `similar --seed ID... --out LEDGER` finds works related to each seed by
  direct citation, bibliographic coupling, co-citation and text similarity.

Every bad input exits 1, before any request is made.
"""

import argparse
import json
import sys

import citelib

USAGE = """\
usage: compass citations <subcommand> [options]

  follow --seed ID [--seed ID ...] --out LEDGER
         [--direction backward|forward|both] [--depth N] [--limit N]
         [--max-calls N]
      Follow each seed on OpenAlex and Semantic Scholar and append works,
      paths and any service stop to LEDGER. An ID is a DOI, an arXiv id, an
      OpenAlex work id or a Semantic Scholar id. Defaults: both directions,
      depth 1, 25 works per direction, 200 calls.
  view --ledger LEDGER [--json]
      One row per work: each service's counts, disagree flag, found_by,
      every path, and the latest run's incomplete lines.
  rank --ledger LEDGER [--scores FILE] [--json]
      Order by relevance score (FILE maps a DOI, arXiv id or title to a
      number), then normalised percentile, then year. Raw citation counts
      never decide an order.
  similar --seed ID [--seed ID ...] --out LEDGER [--limit N] [--max-calls N]
          [--json]
      Candidates related to each seed by direct citation, coupling (shared
      references; strength is the shared count), co-citation (cited beside
      the seed; strength is the co-citing count) and text similarity
      (Semantic Scholar recommendations and OpenAlex related works; strength
      is 1/rank position, as neither service sends one). Each candidate
      names the relationships that found it; candidates found by more
      relationships list first. A relationship no service answered is named
      as unavailable. Candidates are appended to LEDGER. Defaults: 25 works
      per listing, 200 calls.

Keys: OPENALEX_API_KEY and SEMANTIC_SCHOLAR_API_KEY, read from the
environment only.
"""

SUBCOMMANDS = ("follow", "view", "rank", "similar")


class UsageError(Exception):
    """Bad command-line input; the message says what to fix."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)

    def exit(self, status=0, message=None):
        raise UsageError(message or "")


def _positive(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _follow_parser():
    parser = _Parser(prog="compass citations follow", add_help=False)
    parser.add_argument("--seed", action="append", dest="seeds", default=[])
    parser.add_argument("--direction", choices=citelib.DIRECTIONS,
                        default="both")
    parser.add_argument("--depth", type=_positive, default=1)
    parser.add_argument("--limit", type=_positive,
                        default=citelib.DEFAULT_LIMIT)
    parser.add_argument("--max-calls", type=_positive,
                        default=citelib.DEFAULT_MAX_CALLS)
    parser.add_argument("--out")
    return parser


def _read_parser(name, scores):
    parser = _Parser(prog=f"compass citations {name}", add_help=False)
    parser.add_argument("--ledger")
    parser.add_argument("--json", action="store_true")
    if scores:
        parser.add_argument("--scores")
    return parser


def _say(line):
    print(line)
    sys.stdout.flush()


def _similar_parser():
    parser = _Parser(prog="compass citations similar", add_help=False)
    parser.add_argument("--seed", action="append", dest="seeds", default=[])
    parser.add_argument("--limit", type=_positive,
                        default=citelib.DEFAULT_LIMIT)
    parser.add_argument("--max-calls", type=_positive,
                        default=citelib.DEFAULT_MAX_CALLS)
    parser.add_argument("--out")
    parser.add_argument("--json", action="store_true")
    return parser


def _run_follow(args, opener, clock):
    options = _follow_parser().parse_args(args)
    if not options.seeds:
        raise UsageError("follow needs at least one --seed")
    if not options.out:
        raise UsageError("follow needs --out LEDGER")
    try:
        seeds = [citelib.classify_seed(seed) for seed in options.seeds]
    except citelib.SeedError as exc:
        raise UsageError(str(exc))

    low, high = citelib.START_SET
    if not low <= len(seeds) <= high:
        print(f"warning: {len(seeds)} seeds; a start set is {low} to {high} "
              f"seeds. Running anyway.", file=sys.stderr)

    run_id = citelib.utc_stamp()
    try:
        ledger = citelib.Ledger(options.out)
    except OSError:
        raise UsageError(f"cannot write ledger: {options.out}")
    with ledger:
        def on_incomplete(service, retry_after, http_status, error):
            entry = {"service": service, "retry_after": retry_after,
                     "http_status": http_status, "error": error}
            ledger.add({"kind": "status", "run": run_id, "incomplete": True,
                        "date": citelib.utc_stamp(), **entry})
            _say(citelib.incomplete_line(entry))

        client = citelib.Client(opener=opener, clock=clock,
                                max_calls=options.max_calls,
                                on_incomplete=on_incomplete)
        try:
            counts = citelib.follow(
                client, ledger, seeds, options.direction, options.depth,
                options.limit, run_id, _say)
        except citelib.BudgetExhausted:
            _say(f"stopped: --max-calls {options.max_calls} reached")
            counts = None
    if counts is not None:
        _say(f"followed {counts['seeds']} seeds: {counts['works']} work "
             f"records, {counts['paths']} paths, {client.calls} calls "
             f"-> {options.out}")
    return 0


_LABELS = {"cocitation": "co-citation"}


def _candidate_line(candidate):
    parts = [name if name == "direct" else f"{name}={value:.3g}"
             for name, value in candidate["relationships"].items()]
    return (f"{candidate['doi'] or candidate['key']} | {candidate['title']} | "
            f"year {candidate['year']} | {' '.join(parts)}")


def _run_similar(args, opener, clock):
    options = _similar_parser().parse_args(args)
    if not options.seeds:
        raise UsageError("similar needs at least one --seed")
    if not options.out:
        raise UsageError("similar needs --out LEDGER")
    try:
        seeds = [citelib.classify_seed(seed) for seed in options.seeds]
    except citelib.SeedError as exc:
        raise UsageError(str(exc))

    run_id = citelib.utc_stamp()
    json_mode = options.json
    messages = []

    def say(line):
        if json_mode:
            messages.append(line)
        else:
            _say(line)

    try:
        ledger = citelib.Ledger(options.out)
    except OSError:
        raise UsageError(f"cannot write ledger: {options.out}")
    with ledger:
        def on_incomplete(service, retry_after, http_status, error):
            entry = {"service": service, "retry_after": retry_after,
                     "http_status": http_status, "error": error}
            ledger.add({"kind": "status", "run": run_id, "incomplete": True,
                        "date": citelib.utc_stamp(), **entry})
            say(citelib.incomplete_line(entry))

        client = citelib.Client(opener=opener, clock=clock,
                                max_calls=options.max_calls,
                                on_incomplete=on_incomplete)
        outcome = citelib.find_similar(
            client, ledger, seeds, options.limit, run_id, say)

    candidates = [c for r in outcome["results"] for c in r["candidates"]]
    unavailable = [u for r in outcome["results"] for u in r["unavailable"]]
    not_applicable = [n for r in outcome["results"]
                      for n in r["not_applicable"]]
    if json_mode:
        print(json.dumps({
            "candidates": candidates, "unavailable": unavailable,
            "not_applicable": not_applicable, "messages": messages,
            "stopped": outcome["stopped"], "calls": client.calls}, indent=2))
        return 0
    for result in outcome["results"]:
        print(f"similar to {result['seed']}: "
              f"{len(result['candidates'])} candidates")
        for candidate in result["candidates"]:
            print(f"  {_candidate_line(candidate)}")
        for entry in result["not_applicable"]:
            label = _LABELS.get(entry["relationship"], entry["relationship"])
            print(f"{label} cannot apply: {entry['reason']}")
        for entry in result["unavailable"]:
            print(f"unavailable: {entry['relationship']} "
                  f"({entry['reason']})")
    if outcome["stopped"]:
        _say(f"stopped: --max-calls {options.max_calls} reached")
    _say(f"{len(candidates)} candidates, {client.calls} calls "
         f"-> {options.out}")
    return 0


def _load_view(options):
    if not options.ledger:
        raise UsageError("needs --ledger LEDGER")
    try:
        events, unreadable = citelib.read_events(options.ledger)
    except (OSError, ValueError):
        raise UsageError(f"cannot read ledger: {options.ledger}")
    return citelib.build_view(events, unreadable)


def _row_line(row):
    counts = row["counts"]
    cited = " ".join(
        f"{name}={counts[name].get('cited_by')}"
        for name in citelib.SERVICES if name in counts)
    percentile = row.get("citation_normalized_percentile")
    percentile_text = ("n/a" if percentile is None else f"{percentile:.2f}")
    flag = " DISAGREE" if row["disagree"] else ""
    return (f"{row['doi'] or row['key']} | {row['title']} | "
            f"year {row['year']} | percentile {percentile_text} | "
            f"cited_by {cited}{flag}")


def _run_view(args):
    options = _read_parser("view", False).parse_args(args)
    view = _load_view(options)
    if options.json:
        print(json.dumps(view, indent=2))
        return 0
    print(f"{len(view['rows'])} works")
    for row in view["rows"]:
        print(_row_line(row))
        for path in row["paths"]:
            print(f"    path: {path['direction']} {path['steps']} step(s) "
                  f"from {path['seed']} via {path['parent']} "
                  f"({', '.join(path['found_by'])})")
    for entry in view["incomplete"]:
        print(citelib.incomplete_line(entry))
    if view["unreadable"]:
        print(f"{view['unreadable']} unreadable ledger lines skipped")
    return 0


def _run_rank(args):
    options = _read_parser("rank", True).parse_args(args)
    view = _load_view(options)
    scores = None
    if options.scores:
        try:
            with open(options.scores, encoding="utf-8") as handle:
                scores = citelib.normalise_scores(json.load(handle))
        except (OSError, ValueError) as exc:
            raise UsageError(f"cannot read scores {options.scores}: {exc}")
    ranked, lacking = citelib.rank_rows(view["rows"], scores)
    if options.json:
        print(json.dumps({"rows": ranked, "lacking_percentile": lacking,
                          "incomplete": view["incomplete"]}, indent=2))
        return 0
    basis = "relevance score, percentile, year" if scores is not None else (
        "percentile, year")
    print(f"ranked {len(ranked)} works by {basis}")
    for number, row in enumerate(ranked, 1):
        score = "" if row["score"] is None else f" | score {row['score']}"
        print(f"{number}. {_row_line(row)}{score}")
    print(f"{lacking} works lack a normalised percentile and follow works "
          f"that have one at equal relevance")
    for entry in view["incomplete"]:
        print(citelib.incomplete_line(entry))
    return 0


def run(args, opener=None, clock=None):
    """Run `compass citations <args>`. `opener` and `clock` replace the
    network and the wall clock in tests."""
    args = list(args)
    try:
        if not args or args[0] not in SUBCOMMANDS:
            known = ", ".join(SUBCOMMANDS)
            raise UsageError(f"subcommand must be one of: {known}")
        name, rest = args[0], args[1:]
        if name == "follow":
            return _run_follow(rest, opener, clock)
        if name == "similar":
            return _run_similar(rest, opener, clock)
        if name == "view":
            return _run_view(rest)
        return _run_rank(rest)
    except UsageError as exc:
        print(f"compass citations: {exc}", file=sys.stderr)
        return 1
