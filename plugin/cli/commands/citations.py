"""`compass citations` - follow and rank citations on OpenAlex and Semantic
Scholar.

Subcommands:

- `follow --seed ID... --out LEDGER` walks each seed's references and citing
  works on both services and appends the result to the ledger.
- `view --ledger LEDGER` prints one row per work derived from the ledger.
- `rank --ledger LEDGER [--scores FILE]` orders those rows.
- `similar --seed ID... --out LEDGER` finds works related to each seed by
  direct citation, bibliographic coupling, co-citation and text similarity.
- `lookup --title TITLE [--year Y]` matches a paper by its full title.
- `verify DOCUMENT` checks the numbered source lines of a document against
  the record retrieved for each DOI or arXiv id.

Every bad input exits 1, before any request is made.
"""

import argparse
import json
import os
import sys

import citelib
import vaultlib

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

  lookup --title TITLE [--year Y] [--max-calls N] [--json]
      Ask Semantic Scholar's title match, then arXiv's title search, then
      OpenAlex's search, and stop at the first record with a DOI or arXiv id
      whose title equals TITLE once case, accents, markup, punctuation and
      spacing are ignored (and whose year equals Y, when given). Exit 0
      prints that record's ids. Otherwise exit 1 and up to 3 candidates
      marked unmatched; an id is only ever one a service returned and shaped
      like a DOI or an arXiv id. Two works of one title in different years
      with no --year are unmatched candidates. A service that was not asked
      or stopped answering is named. A talk's short name is unmatched: give
      the full title.
  verify DOCUMENT [--max-calls N]
      Read each numbered line `N. **Title.** Authors. Venue, Year. ...`,
      retrieve the record of each DOI or arXiv id before its Relevance note
      (Crossref or arXiv, then Semantic Scholar) and print one line per
      differing author (first author's surname), year, venue or title with
      the retrieved value; every surname the line lists is compared with
      the record's author at the same position, up to an "et al."; a second
      id on a line is compared on author and title. A year that differs from
      a preprint record's is compared with the published version (Semantic
      Scholar's record of the arXiv id, the Crossref record of its DOI);
      with no answer from either, the line is printed as "year not
      checkable" and counted apart, and does not set exit 1. Also prints a
      line per source with no identifier, per numbered line with an id and no
      bold title, per URL path segment shaped like a UUID (with the line's
      DOI to cite instead) and per id no service returned. Exit 1 when any
      mismatch, unread line, UUID URL or unretrieved id is found. Records
      are cached under the vault's tmp/citations folder and used after
      --max-calls is spent.

Keys: OPENALEX_API_KEY and SEMANTIC_SCHOLAR_API_KEY, read from the
environment only.
"""

SUBCOMMANDS = ("follow", "view", "rank", "similar", "lookup", "verify")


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


def _year_number(text):
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "year must be a whole number") from None


def _lookup_parser():
    parser = _Parser(prog="compass citations lookup", add_help=False)
    parser.add_argument("--title")
    parser.add_argument("--year", type=_year_number)
    parser.add_argument("--max-calls", type=_positive,
                        default=citelib.DEFAULT_MAX_CALLS)
    parser.add_argument("--json", action="store_true")
    return parser


def _verify_parser():
    parser = _Parser(prog="compass citations verify", add_help=False)
    parser.add_argument("document", nargs="?")
    parser.add_argument("--max-calls", type=_positive,
                        default=citelib.DEFAULT_MAX_CALLS)
    return parser


def _warn_incomplete(service, retry_after, http_status, error):
    print(citelib.incomplete_line({
        "service": service, "retry_after": retry_after,
        "http_status": http_status, "error": error}), file=sys.stderr)


def _id_fields(record):
    return {"doi": record["doi"] or None, "arxiv": record["arxiv"] or None,
            "title": record["title"], "year": record["year"]}


def _record_line(label, record):
    parts = [label]
    if record["doi"]:
        parts.append(f"doi {record['doi']}")
    if record["arxiv"]:
        parts.append(f"arxiv {record['arxiv']}")
    parts.append(f"year {record['year']}")
    parts.append(record["title"])
    return " | ".join(parts)


def _run_lookup(args, opener, clock):
    options = _lookup_parser().parse_args(args)
    if options.title is None:
        raise UsageError("lookup needs --title TITLE")
    if not options.title.strip():
        raise UsageError("--title must not be blank")
    client = citelib.Client(opener=opener, clock=clock,
                            max_calls=options.max_calls,
                            on_incomplete=_warn_incomplete)
    outcome = citelib.lookup_title(client, options.title.strip(), options.year)
    if outcome["stopped"]:
        print(f"stopped: --max-calls {options.max_calls} reached",
              file=sys.stderr)
    match = outcome["match"]
    candidates = [dict(_id_fields(c), status="unmatched")
                  for c in outcome["candidates"]]
    if options.json:
        payload = {"matched": match is not None,
                   "match": _id_fields(match) if match else None,
                   "candidates": candidates,
                   "skipped": outcome["skipped"]}
        print(json.dumps(payload, indent=2))
    elif match:
        print(_record_line("matched", match))
    else:
        wanted = (f"{options.title.strip()!r}"
                  + (f" from {options.year}" if options.year else ""))
        if outcome["skipped"]:
            skipped = ", ".join(f"{e['service']} ({e['reason']})"
                                for e in outcome["skipped"])
            print(f"unmatched: no work titled {wanted} found; no answer "
                  f"from: {skipped}")
        else:
            print(f"unmatched: no service lists one work titled {wanted} "
                  "with a DOI or arXiv id")
        for candidate in outcome["candidates"]:
            print("  " + _record_line("unmatched", candidate))
    return 0 if match else 1


def _verify_line(event):
    head = f"source {event['number']} ({event['title']!r})"
    kind = event["kind"]
    if kind == "mismatch" and event.get("position"):
        place = event["position"]
        return (f"{head}: {event['field']}: author {place} of the line is "
                f"{event['line']!r}, the record's author {place} is "
                f"{event['record']!r}")
    if kind == "mismatch":
        return (f"{head}: {event['field']}: the line has "
                f"{event['line']!r}, the record has {event['record']!r}")
    if kind == "year_unchecked":
        return (f"{head}: year not checkable: only a preprint record was "
                "found")
    if kind == "conference_year":
        return (f"{head}: year: conference year, record dated the next year "
                f"(the line has {event['line']!r}, the record has "
                f"{event['record']!r})")
    if kind == "year_stated":
        return (f"{head}: year: the line states the record's year (the line "
                f"has {event['line']!r}, the record has {event['record']!r})")
    if kind == "labelled":
        return (f"{head}: {event['label']} {event['id']} retrieved as "
                f"{event['record_title']!r} ({event['record_year']}); not "
                "compared with the line")
    if kind == "no_identifier":
        return f"{head}: no DOI or arXiv id, so nothing to check"
    if kind == "unparsed":
        return (f"{head}: a numbered line with a DOI or arXiv id and no bold "
                "title, so it was not checked")
    if kind == "unretrieved":
        reason = ("the call budget ended before it was asked"
                  if event["budget"] else "no service returned a record")
        label = f"{event['label']} " if event.get("label") else ""
        return f"{head}: {label}{event['id']} could not be checked: {reason}"
    cite = (f"; cite DOI {event['doi']} instead" if event["doi"]
            else "; give a DOI or an arXiv id")
    return f"{head}: a URL path holds a UUID ({event['uuid']}){cite}"


def _run_verify(args, opener, clock):
    options = _verify_parser().parse_args(args)
    if not options.document:
        raise UsageError("verify needs a DOCUMENT path")
    try:
        with open(options.document, encoding="utf-8-sig") as handle:
            text = handle.read()
    except (OSError, ValueError) as exc:
        raise UsageError(f"cannot read document {options.document}: "
                         f"{type(exc).__name__}")
    sources = [s for s in map(citelib.parse_source_line, text.splitlines())
               if s]
    try:
        vault = vaultlib.find_vault_root(
            start=os.path.dirname(os.path.abspath(options.document)))
        cache = citelib.RecordCache(
            os.path.join(str(vault), "tmp", "citations"))
        venues = citelib.load_venue_table(
            os.path.join(str(vault), "meta", "venue_names.yaml"))
    except FileNotFoundError:
        cache = citelib.RecordCache(None)
        venues = citelib.load_venue_table(os.devnull)
    client = citelib.Client(opener=opener, clock=clock,
                            max_calls=options.max_calls,
                            on_incomplete=_warn_incomplete)
    outcome = citelib.verify_sources(client, cache, sources, venues)
    if outcome["stopped"]:
        print(f"stopped: --max-calls {options.max_calls} reached",
              file=sys.stderr)
    for event in outcome["events"]:
        print(_verify_line(event))
    failed = [e for e in outcome["events"]
              if e["kind"] in ("mismatch", "uuid", "unretrieved",
                               "unparsed")]
    unchecked = [e for e in outcome["events"] if e["kind"] == "year_unchecked"]
    next_year = [e for e in outcome["events"]
                 if e["kind"] == "conference_year"]
    stated = [e for e in outcome["events"] if e["kind"] == "year_stated"]
    print(f"{len(sources)} sources read, {len(failed)} to fix, "
          f"{len(unchecked)} year not checkable, {len(next_year)} conference "
          f"year, record dated the next year, {len(stated)} year stated by "
          "the line")
    return 1 if failed else 0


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
        if name == "lookup":
            return _run_lookup(rest, opener, clock)
        if name == "verify":
            return _run_verify(rest, opener, clock)
        if name == "view":
            return _run_view(rest)
        return _run_rank(rest)
    except UsageError as exc:
        print(f"compass citations: {exc}", file=sys.stderr)
        return 1
