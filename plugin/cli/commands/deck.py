"""`compass deck` - the review page that sits beside a record.

  check <page> [--json] [--units sections|plan] [--meaning]
        [--cold-read [--words <file>]]
  build <cards.json | page.cards.md> [--since <commit>]
  cards <page>

`check` prints one line per problem and exits 1 when there is any; warnings
(shorthand with no explanation, a script call whose address cannot be read)
print and never change the exit code. With `--json` an unreadable page prints
a document with `ok` false. The
page size in bytes prints on every run. `--units sections` also requires that
every `##` section of the record is named by a card; `--units plan` requires
a card for each part of a plan page. `--meaning` also compares each card
with the record lines it cites (`compassapi.meaning`) and runs only when the
page has no other problem: a dropped condition, an inverted negation, a
changed number or an unsupported claim is a problem, and a card with no cited
lines is a problem because it was not compared. `--cold-read` also has a blind
reader judge each card, from the human's own words and that card alone
(`compassapi.coldread`), and runs only when the page has no other problem,
after `--meaning`; `--words` names the file holding his words, else the file
kept for the record under `~/.compass/private/words/`. A page built from a card file is also
compared with the page that file builds: a missing, malformed or different
card file is a problem. A picture or a video the page names by a relative
address is a problem unless the file is in the page's folder and of a type a
review page serves.

`build` reads the agent's card list, writes the page beside its record with
the record's name and `.html`, runs `check` on it and exits 1 when the check
fails, leaving any earlier page in place. It writes the card list beside the
page as `<name>.cards.md`, the plain-text source the page is built from. The
input may be that file: the build then uses the round, the record commit and
the `--since` commit its front block holds. `--since` names the commit of the human's last review and
adds the "Since your last review" slide. `cards` prints the card list of a
page, read from its card file, with its round and record commit.
"""

import json
import sys

import decklib
from compassapi import coldread, meaning

USAGE = """\
usage: compass deck check <page> [--json] [--units sections|plan] [--meaning]
                          [--cold-read [--words <file>]]
       compass deck build <cards.json | page.cards.md> [--since <commit>]
       compass deck cards <page>

  check   Check a review page against the rules of its record. Exit 1 on any
          problem. A picture or video named by a relative address must be a
          file in the page's folder, of a type a review page serves.
    --json            print one JSON document instead of lines
    --units sections  every `##` section of the record is named by a card
    --units plan      every part of a plan page has a card
    --meaning         compare each card with the record lines it cites, one
                      blind model call for the page; a lost condition, an
                      inverted negation, a changed number or a claim the lines
                      do not state is a problem; a card with no cited lines
                      is not compared and fails. Results are kept beside the
                      card file as <name>.meaning.json
    --cold-read       a blind reader scores each card 0 to 4 from his words
                      and that card alone (does he understand it, could he
                      act on it); a score prints as a warning until a pass
                      mark is set, then a card under it fails. Results are
                      kept beside the card file as <name>.coldread.json
    --words <file>    his own words that started the work, quoted exactly;
                      default ~/.compass/private/words/<record name>.md
  build   Build the page for a card list beside its record, then check it.
          Writes the card list beside the page as <name>.cards.md; that file
          is also accepted as the input.
    --since <commit>  the commit of the last review: lists what is new,
                      changed and removed since then on the second slide
  cards   Print the card list of a page, read from its card file, as JSON.
"""

UNITS = ("sections", "plan")


def _parse(args):
    page = None
    units = None
    as_json = False
    check_meaning = False
    cold_read = False
    words = None
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg == "--json":
            as_json = True
        elif arg == "--meaning":
            check_meaning = True
        elif arg == "--cold-read":
            cold_read = True
        elif arg == "--words":
            if not rest:
                raise ValueError("--words takes a file")
            words = rest.pop(0)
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
    if words is not None and not cold_read:
        raise ValueError("--words goes with --cold-read")
    return page, units, as_json, check_meaning, cold_read, words


def _fail(command, message):
    sys.stderr.write("compass deck %s: %s\n" % (command, message))
    return 1


def _add_meaning(page, report):
    """Add the meaning check's problems and warnings to the page report. It
    runs only when the page has no other problem, so no model call is spent
    on a page that must change anyway."""
    if report["problems"]:
        report["warnings"].append(
            "meaning check skipped: fix the problems above first")
        return
    try:
        found = meaning.check(page)
    except OSError as exc:
        report["problems"].append("meaning check: cannot read %s: %s" % (
            page, exc.strerror or exc))
    except decklib.DeckError as exc:
        report["problems"].append("meaning check: %s" % exc)
    else:
        report["problems"].extend(found["problems"])
        report["warnings"].extend(found.get("warnings", []))


def _add_cold_read(page, report, words):
    """Add the blind reader's problems and warnings to the page report. It
    runs only when the page has no other problem, so no model call is spent
    on a page that must change anyway."""
    if report["problems"]:
        report["warnings"].append(
            "cold read skipped: fix the problems above first")
        return
    try:
        found = coldread.check(page, words)
    except OSError as exc:
        report["problems"].append("cold read: cannot read %s: %s" % (
            page, exc.strerror or exc))
    except decklib.DeckError as exc:
        report["problems"].append("cold read: %s" % exc)
    else:
        report["problems"].extend(found["problems"])
        report["warnings"].extend(found["warnings"])


def _run_build(args):
    cards = since = None
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg == "--since":
            if not rest:
                return _fail("build", "--since takes a commit")
            since = rest.pop(0)
        elif arg.startswith("-"):
            return _fail("build", "unknown option " + arg)
        elif cards is None:
            cards = arg
        else:
            return _fail("build", "one card list at a time")
    if cards is None:
        return _fail("build", "no card list given")
    try:
        report = decklib.build_page(cards, since)
    except decklib.DeckError as exc:
        return _fail("build", str(exc))
    for problem in report["problems"]:
        sys.stdout.write("problem: %s\n" % problem)
    for warning in report["warnings"]:
        sys.stdout.write("warning: %s\n" % warning)
    if report["problems"]:
        sys.stdout.write("failed: %d problems; no page written\n"
                         % len(report["problems"]))
        return 1
    sys.stdout.write("built %s: %d cards, round %d, %d bytes\n" % (
        report["page"], report["cards"], report["round"], report["size"]))
    sys.stdout.write("card file %s\n" % report["source"])
    if report["since"] is not None:
        sys.stdout.write("since %s: %d new, %d changed, %d removed\n" % (
            (report["commit"] or "")[:7], report["since"]["new"],
            report["since"]["changed"], report["since"]["removed"]))
    for card_id, headline in report["pictures"]:
        sys.stdout.write("picture replaced on card %s (%s): check the notes "
                         "marked on it\n" % (card_id, headline))
    return 0


def _run_cards(args):
    if len(args) != 1 or args[0].startswith("-"):
        return _fail("cards", "give one page")
    try:
        stored = decklib.read_stored_cards(args[0])
    except OSError as exc:
        return _fail("cards", "cannot read %s: %s" % (
            args[0], exc.strerror or exc))
    except decklib.DeckError as exc:
        return _fail("cards", str(exc))
    sys.stdout.write(json.dumps(stored, indent=2) + "\n")
    return 0


def run(args):
    if args and args[0] == "build":
        return _run_build(args[1:])
    if args and args[0] == "cards":
        return _run_cards(args[1:])
    if not args or args[0] != "check":
        sys.stderr.write(USAGE)
        return 1
    try:
        page, units, as_json, check_meaning, cold_read, words = _parse(
            args[1:])
    except ValueError as exc:
        sys.stderr.write("compass deck check: %s\n" % exc)
        return 1
    try:
        report = decklib.check_page(page, units)
    except OSError as exc:
        message = "cannot read %s: %s" % (page, exc.strerror or exc)
        if as_json:
            report = decklib.unreadable_report(message)
            sys.stdout.write(decklib.render_json(page, report) + "\n")
        else:
            sys.stderr.write("compass deck check: %s\n" % message)
        return 1
    try:
        report["problems"].extend(decklib.card_file_problems(page))
    except OSError as exc:
        report["problems"].append("cannot read %s: %s" % (
            page, exc.strerror or exc))
    if check_meaning:
        _add_meaning(page, report)
    if cold_read:
        _add_cold_read(page, report, words)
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
