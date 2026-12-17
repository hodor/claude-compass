"""`compass deck` - checks for the review page that sits beside a record.

  check <page> [--json] [--units sections|plan]

`check` prints one line per problem and exits 1 when there is any; warnings
(shorthand with no explanation) print and never change the exit code. The
page size in bytes prints on every run. `--units sections` also requires that
every `##` section of the record is named by a card; `--units plan` requires
a card for each part of a plan page.
"""

import sys

import decklib

USAGE = """\
usage: compass deck check <page> [--json] [--units sections|plan]

  Check a review page against the rules of its record. Exit 1 on any problem.
  --json            print one JSON document instead of lines
  --units sections  every `##` section of the record is named by a card
  --units plan      every part of a plan page has a card
"""

UNITS = ("sections", "plan")


def _parse(args):
    page = None
    units = None
    as_json = False
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg == "--json":
            as_json = True
        elif arg == "--units":
            if not rest or rest[0] not in UNITS:
                raise ValueError("--units takes one of: " + ", ".join(UNITS))
            units = rest.pop(0)
        elif arg.startswith("-"):
            raise ValueError("unknown option " + arg)
        elif page is None:
            page = arg
        else:
            raise ValueError("one page at a time")
    if page is None:
        raise ValueError("no page given")
    return page, units, as_json


def run(args):
    if not args or args[0] != "check":
        sys.stderr.write(USAGE)
        return 1
    try:
        page, units, as_json = _parse(args[1:])
    except ValueError as exc:
        sys.stderr.write("compass deck check: %s\n" % exc)
        return 1
    try:
        report = decklib.check_page(page, units)
    except OSError as exc:
        sys.stderr.write("compass deck check: cannot read %s: %s\n"
                         % (page, exc.strerror or exc))
        return 1
    failed = bool(report["problems"])
    if as_json:
        sys.stdout.write(decklib.render_json(page, report) + "\n")
        return 1 if failed else 0
    for problem in report["problems"]:
        sys.stdout.write("problem: %s\n" % problem)
    for warning in report["warnings"]:
        sys.stdout.write("warning: %s\n" % warning)
    summary = "%d slides, %d cards, %d bytes" % (
        report["slides"], report["cards"], report["size"])
    if failed:
        sys.stdout.write("failed: %d problems; %s\n"
                         % (len(report["problems"]), summary))
        return 1
    sys.stdout.write("ok: %s\n" % summary)
    return 0
