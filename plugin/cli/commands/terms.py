"""`compass terms` - grow, count and check candidate field words.

Subcommands:

- `grow --seed ID... [--rounds N]` counts the terms OpenAlex and Semantic
  Scholar list for known good papers.
- `count TERM...` prints each term's title-and-abstract hit count and the
  query that ran.
- `check TERM...` places each term in `use`, `doubtful`, `not found` or
  `unchecked`.

Every bad input exits 1, before any request is made. A term made only of
punctuation has no phrase to search for: it is named in the output as refused
and no request is made for it. A stopped service or a spent call budget
leaves partial results and exits 0.
"""

import argparse
import json
import sys

import citelib
import termslib

USAGE = """\
usage: compass terms <subcommand> [options]

  grow --seed ID [--seed ID ...] [--rounds N] [--max-calls N] [--json]
      Count the terms each seed carries: OpenAlex keywords and topics, and
      Semantic Scholar fields of study when it returns them. An ID is a DOI,
      an arXiv id, an OpenAlex work id or a Semantic Scholar id. Rounds
      after the first search the works matching the most widely carried
      terms, leaving out the broad fields of study, and list the new terms
      they carry. A paper named twice counts as one seed. Default rounds:
      {rounds}.
  count TERM [TERM ...] [--max-calls N] [--json]
      Print the number of works carrying each term in title or abstract, and
      the query that ran.
  check TERM [TERM ...] [--max-calls N] [--json]
      Group each term: use ({min_hits} or more hits), doubtful (1 to 19 hits, or an
      OpenAlex keyword with no hits), not found, or unchecked (the service
      stopped or the call budget ended before the term was answered).

Keys: OPENALEX_API_KEY and SEMANTIC_SCHOLAR_API_KEY, read from the
environment only.
""".format(rounds=termslib.DEFAULT_ROUNDS, min_hits=termslib.MIN_HITS)

SUBCOMMANDS = ("grow", "count", "check")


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


def _parser(name):
    parser = _Parser(prog=f"compass terms {name}", add_help=False)
    parser.add_argument("--max-calls", type=_positive,
                        default=termslib.DEFAULT_MAX_CALLS)
    parser.add_argument("--json", action="store_true")
    if name == "grow":
        parser.add_argument("--seed", action="append", dest="seeds",
                            default=[])
        parser.add_argument("--rounds", type=_positive,
                            default=termslib.DEFAULT_ROUNDS)
    else:
        parser.add_argument("terms", nargs="*")
    return parser


class _Run:
    """One run's client and the services that stopped during it."""

    def __init__(self, opener, clock, max_calls, as_json):
        self.incomplete = []
        self.as_json = as_json
        self.max_calls = max_calls
        self.client = citelib.Client(
            opener=opener, clock=clock, max_calls=max_calls,
            on_incomplete=self._on_incomplete)

    def _on_incomplete(self, service, retry_after, http_status, error):
        self.incomplete.append({"service": service,
                                "retry_after": retry_after,
                                "http_status": http_status, "error": error})

    def stop_lines(self, stopped):
        lines = [citelib.incomplete_line(e) for e in self.incomplete]
        if stopped:
            lines.append(f"stopped: --max-calls {self.max_calls} reached")
        return lines


def _emit(run, payload, stopped, lines):
    """Print `lines` or the JSON `payload`; stop notices go to stdout in
    plain output and into the payload (and stderr) in JSON output."""
    notices = run.stop_lines(stopped)
    if run.as_json:
        payload["incomplete"] = run.incomplete
        payload["budget_exhausted"] = bool(stopped)
        print(json.dumps(payload, indent=2))
        for line in notices:
            print(line, file=sys.stderr)
        return
    for line in lines + notices:
        print(line)


def _run_grow(args, opener, clock):
    options = _parser("grow").parse_args(args)
    if not options.seeds:
        raise UsageError("grow needs at least one --seed")
    try:
        seeds = [citelib.classify_seed(seed) for seed in options.seeds]
    except citelib.SeedError as exc:
        raise UsageError(str(exc))

    run = _Run(opener, clock, options.max_calls, options.json)
    result = termslib.grow(run.client, seeds, options.rounds)
    payload = {"seeds_read": result["seeds_read"],
               "unread": result["unread"],
               "repeated": result["repeated"],
               "terms": [{**r, "group": termslib.seed_group(r["seeds"])}
                         for r in result["terms"]],
               "grown": result["grown"]}
    distinct = result["seeds_read"] + len(result["unread"])
    lines = [f"read {result['seeds_read']} of {distinct} seeds"]
    for value in result["unread"]:
        lines.append(f"not read: {value}")
    for value in result["repeated"]:
        lines.append(f"same paper as an earlier seed: {value}")
    shared = [r for r in payload["terms"] if r["group"] == "use"]
    single = [r for r in payload["terms"] if r["group"] == "doubtful"]
    for heading, rows in (("use (carried by 2 or more seeds)", shared),
                          ("doubtful (carried by 1 seed)", single)):
        if rows:
            lines.append(heading)
            for row in rows:
                lines.append(f"  {row['term']} | seeds {row['seeds']} | "
                             f"{', '.join(row['sources'])}")
    if result["grown"]:
        lines.append("grown from matching works")
        for row in result["grown"]:
            lines.append(f"  {row['term']} | works {row['works']} | "
                         f"found by {row['query']}")
    _emit(run, payload, result["stopped"], lines)
    return 0


def _terms_from(options, name):
    """`(terms to ask about, terms refused for having no letter or digit)`."""
    terms = termslib.unique_terms(options.terms)
    if not terms:
        raise UsageError(f"{name} needs at least one term")
    usable, refused = termslib.split_terms(terms)
    if not usable:
        named = ", ".join(repr(t) for t in refused)
        raise UsageError(f"{name} needs a term with a letter or digit; "
                         f"refused: {named}")
    return usable, refused


def _refused_lines(refused):
    return [f"refused (no letter or digit): {term}" for term in refused]


def _hits_text(hits):
    return "unchecked" if hits is None else f"{hits} hits"


def _run_count(args, opener, clock):
    options = _parser("count").parse_args(args)
    terms, refused = _terms_from(options, "count")
    run = _Run(opener, clock, options.max_calls, options.json)
    records, stopped = termslib.count_terms(run.client, terms)
    lines = [f"{r['term']} | {_hits_text(r['hits'])} | query {r['query']}"
             for r in records]
    _emit(run, {"terms": records, "refused": refused}, stopped,
          lines + _refused_lines(refused))
    return 0


def _run_check(args, opener, clock):
    options = _parser("check").parse_args(args)
    terms, refused = _terms_from(options, "check")
    run = _Run(opener, clock, options.max_calls, options.json)
    records, stopped = termslib.check_terms(run.client, terms)
    lines = []
    for group in termslib.GROUPS:
        rows = [r for r in records if r["group"] == group]
        if not rows:
            continue
        lines.append(f"{group} ({len(rows)})")
        for row in rows:
            note = _hits_text(row["hits"])
            if row["keyword"]:
                note += " | OpenAlex keyword"
            lines.append(f"  {row['term']} | {note}")
    _emit(run, {"terms": records, "refused": refused}, stopped,
          lines + _refused_lines(refused))
    return 0


def run(args, opener=None, clock=None):
    """Run `compass terms <args>`. `opener` and `clock` replace the network
    and the wall clock in tests."""
    args = list(args)
    try:
        if not args or args[0] not in SUBCOMMANDS:
            known = ", ".join(SUBCOMMANDS)
            raise UsageError(f"subcommand must be one of: {known}")
        name, rest = args[0], args[1:]
        if name == "grow":
            return _run_grow(rest, opener, clock)
        if name == "count":
            return _run_count(rest, opener, clock)
        return _run_check(rest, opener, clock)
    except UsageError as exc:
        print(f"compass terms: {exc}", file=sys.stderr)
        print(USAGE, file=sys.stderr, end="")
        return 1
