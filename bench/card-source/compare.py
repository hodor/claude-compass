"""Compare three file forms for a review page's card source.

A card source is the file an agent edits to change a page. The three forms:

    json      the card list as `compass deck cards` prints it
    yaml      the same document written as YAML
    markdown  a flat front block, then one `##` heading per card

Each form is measured on the same sample, the card list stored in a built
page:

    same_bytes     `deck build` from the form's reader gives the bytes of the
                   reference page, the page `deck build` writes from the card
                   list the committed page stores (a committed page built by an
                   earlier builder or with `--since` differs from any rebuild,
                   and the report says whether it does)
    reader_modules the modules the form's reader imports
    diff_lines     the zero-context diff lines (removed plus added) that
                   four single-card edits give, summed over every card: a
                   headline change, a paragraph change, a paragraph added at
                   the end, a picture change
    grep           cards whose headline sits on exactly one line of the file
    git_s          sampled cards whose changed headline, and whose changed
                   paragraph, one `git log -S` finds in exactly the commit
                   that made the change
    size, lines    bytes and lines of the file

Pass rule: a form passes when `same_bytes` is true and every module its reader
imports belongs to the standard library. Among passing forms the one with the
fewest `diff_lines` wins; a tie goes to json. No form passing gives no winner.

    python bench/card-source/compare.py --page <built page>.html [--json]
"""

import argparse
import ast
import copy
import difflib
import inspect
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI_DIR = REPO_ROOT / "plugin" / "cli"

FORMS = ("json", "yaml", "markdown")
TIE_FORM = "json"

CANONICAL_ORDER = ("id", "part", "headline", "picture", "text", "lines",
                   "sources", "choices", "recommended")


def rebuilds_same_bytes(original, rebuilt):
    """True only when the two byte strings are equal, byte for byte."""
    return bytes(original) == bytes(rebuilt)


def count_diff_lines(before, after):
    """Lines a zero-context unified diff marks removed plus lines it marks
    added, for the whole text of a file before and after a change."""
    old, new = before.splitlines(), after.splitlines()
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    changed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            changed += (i2 - i1) + (j2 - j1)
    return changed


def _stdlib_reader(modules):
    names = sys.stdlib_module_names
    return all(str(module).split(".")[0] in names for module in modules)


def form_passes(result):
    """A form passes when it rebuilds the page's bytes and its reader imports
    only standard-library modules."""
    return (result.get("same_bytes") is True
            and _stdlib_reader(result.get("reader_modules", [])))


def pick_winner(results):
    """The passing form with the fewest diff lines; a tie goes to json, then
    to the form name so the answer never depends on list order. None when no
    form passes."""
    passing = [r for r in results if form_passes(r)]
    if not passing:
        return None
    best = min(passing, key=lambda r: (
        r["diff_lines"], 0 if r["form"] == TIE_FORM else 1, r["form"]))
    return best["form"]


# --- the three forms ------------------------------------------------------
# Each reader is self-contained: the modules it imports are the modules the
# CLI would need to read the form, and `reader_modules` reads them from the
# function source.


def render_json(doc):
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def read_json(text):
    import json
    return json.loads(text)


def render_yaml(doc):
    import yaml
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True,
                          default_flow_style=False, width=1 << 30)


def read_yaml(text):
    import yaml
    return yaml.safe_load(text)


_MD_KEY_LINE = r"^(id|part|lines|recommended|choice|source|order): ?(.*)$"
_MD_FRONT_KEYS = ("record", "title", "round", "commit", "used_ids", "cards")


def _single_line(value, where):
    if not isinstance(value, str) or "\n" in value or "\r" in value:
        raise ValueError("%s is not a single-line string" % where)
    return value


def _paragraph(value, where):
    _single_line(value, where)
    if (not value.strip() or value != value.strip()
            or value.startswith(("## ", "### ", "```"))
            or re.match(_MD_KEY_LINE, value)):
        raise ValueError("%s cannot be written as a plain paragraph" % where)
    return value


def render_markdown(doc):
    """The Markdown card source for a card list. Raises ValueError for any
    card list the file cannot hold so that the reader returns it exactly."""
    if list(doc) != list(_MD_FRONT_KEYS):
        raise ValueError("the card list holds the keys %s, not exactly %s"
                         % (list(doc), list(_MD_FRONT_KEYS)))
    if type(doc["round"]) is not int:
        raise ValueError("round is not an integer")
    ids = doc["used_ids"]
    if not isinstance(ids, list) or any(
            not isinstance(i, str) or not i or "," in i or i != i.strip()
            for i in ids):
        raise ValueError("used_ids holds an id that is empty, padded or "
                         "holds a comma")
    front = ["---"]
    front.append("record: " + _single_line(doc["record"], "record"))
    front.append("title: " + _single_line(doc["title"], "title"))
    front.append("round: %d" % doc["round"])
    front.append("commit: " + _single_line(doc["commit"], "commit"))
    front.append("used_ids: " + ", ".join(ids))
    front.append("---")
    blocks = ["\n".join(front)]
    if not isinstance(doc["cards"], list):
        raise ValueError("cards is not a list")
    for card in doc["cards"]:
        where = "card %s" % card.get("id")
        unknown = set(card) - set(CANONICAL_ORDER)
        if unknown:
            raise ValueError("%s has fields %s" % (where, sorted(unknown)))
        for needed in ("id", "part", "headline", "text", "sources"):
            if needed not in card:
                raise ValueError("%s has no %s" % (where, needed))
        keys = ["id: " + _single_line(card["id"], where),
                "part: " + _single_line(card["part"], where)]
        if "lines" in card:
            keys.append("lines: " + _single_line(card["lines"], where))
        if "choices" in card:
            if not isinstance(card["choices"], list) or not card["choices"]:
                raise ValueError("%s has no choices to write" % where)
            for choice in card["choices"]:
                keys.append("choice: " + _single_line(choice, where))
        if not isinstance(card["sources"], list):
            raise ValueError("%s: sources is not a list" % where)
        for source in card["sources"]:
            if (not isinstance(source, dict)
                    or list(source) != ["label", "href"]):
                raise ValueError("%s: a source is not {label, href}" % where)
            href = _single_line(source["href"], where)
            if not href or href != href.strip() or " " in href:
                raise ValueError("%s: a source address is empty or holds "
                                 "a space" % where)
            keys.append("source: %s %s" % (
                href, _single_line(source["label"], where)))
        if "recommended" in card:
            keys.append("recommended: "
                        + _single_line(card["recommended"], where))
        expected = [k for k in CANONICAL_ORDER if k in card]
        if list(card) != expected:
            keys.append("order: " + " ".join(card))
        blocks.append("## " + _single_line(card["headline"], where))
        blocks.append("\n".join(keys))
        if not isinstance(card["text"], list):
            raise ValueError("%s: text is not a list" % where)
        for item in card["text"]:
            if isinstance(item, dict):
                if list(item) != ["label", "text"]:
                    raise ValueError("%s: a text item is not {label, text}"
                                     % where)
                blocks.append("### " + _single_line(item["label"], where))
                blocks.append(_paragraph(item["text"], where))
            else:
                blocks.append(_paragraph(item, where))
        if "picture" in card:
            picture = _single_line(card["picture"], where)
            if picture in ("```", "```svg"):
                raise ValueError("%s: the picture is a fence line" % where)
            blocks.append("```svg\n" + picture + "\n```")
    return "\n\n".join(blocks) + "\n"


def read_markdown(text):
    """The card list a Markdown card source holds. Raises ValueError for a
    file that is not one `render_markdown` writes."""
    import re
    key_line = re.compile(r"^(id|part|lines|recommended|choice|source|order)"
                          r": ?(.*)$")
    canonical = ("id", "part", "headline", "picture", "text", "lines",
                 "sources", "choices", "recommended")
    front_keys = ("record", "title", "round", "commit", "used_ids")

    lines = text.split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError("no front block")
    end = lines.index("---", 1)
    front = {}
    for line in lines[1:end]:
        name, colon, value = line.partition(":")
        if not colon or name not in front_keys or name in front:
            raise ValueError("front line %r is not a new front key" % line)
        front[name] = value[1:] if value.startswith(" ") else value
    missing = [k for k in front_keys if k not in front]
    if missing:
        raise ValueError("the front block lacks %s" % ", ".join(missing))
    doc = {"record": front["record"], "title": front["title"],
           "round": int(front["round"]), "commit": front["commit"],
           "used_ids": front["used_ids"].split(", ") if front["used_ids"]
           else [], "cards": []}

    state = {"card": None, "label": None, "keys": set()}

    def add_block(block):
        card = state["card"]
        if card is None:
            raise ValueError("text before the first card heading")
        first = block[0]
        if first == "```svg":
            kind = "picture"
        elif all(key_line.match(line) for line in block):
            kind = "keys"
        elif len(block) == 1 and first.startswith("### "):
            kind = "label"
        elif len(block) == 1:
            kind = "paragraph"
        else:
            raise ValueError("a paragraph of several lines: %r" % first)
        if state["label"] is not None and kind != "paragraph":
            raise ValueError("label %r has no paragraph" % state["label"])
        if kind == "picture":
            if "picture" in card:
                raise ValueError("a card holds two pictures")
            card["picture"] = "\n".join(block[1:-1])
        elif kind == "keys":
            for line in block:
                name, value = key_line.match(line).groups()
                if name == "choice":
                    card.setdefault("choices", []).append(value)
                elif name == "source":
                    address, _, label = value.partition(" ")
                    card["sources"].append({"label": label, "href": address})
                elif name == "order":
                    card["#order"] = value.split(" ")
                elif name in card:
                    raise ValueError("a card holds two %s lines" % name)
                else:
                    card[name] = value
        elif kind == "label":
            state["label"] = first[4:]
        elif state["label"] is not None:
            card["text"].append({"label": state["label"], "text": first})
            state["label"] = None
        else:
            card["text"].append(first)

    block, fenced = [], False

    def flush():
        if block:
            add_block(block[:])
            del block[:]

    for line in lines[end + 1:]:
        if fenced:
            if line == "```svg":
                raise ValueError("a picture fence opens inside a picture")
            block.append(line)
            if line == "```":
                fenced = False
                flush()
        elif line == "```svg":
            flush()
            fenced = True
            block.append(line)
        elif line.startswith("```"):
            raise ValueError("a fence line outside a picture: %r" % line)
        elif line.startswith("## "):
            flush()
            if state["label"] is not None:
                raise ValueError("label %r has no paragraph" % state["label"])
            state["card"] = {"headline": line[3:], "text": [], "sources": []}
            doc["cards"].append(state["card"])
        elif line == "":
            flush()
        else:
            block.append(line)
    if fenced:
        raise ValueError("a picture fence is never closed")
    flush()
    if state["label"] is not None:
        raise ValueError("label %r has no paragraph" % state["label"])

    cards = []
    for card in doc["cards"]:
        order = card.pop("#order", None)
        for needed in ("id", "part"):
            if needed not in card:
                raise ValueError("card %r has no %s line" % (
                    card["headline"], needed))
        names = [k for k in canonical if k in card]
        if order is not None:
            if sorted(order) != sorted(names):
                raise ValueError("the order line of card %r names other "
                                 "fields than the card holds"
                                 % card["headline"])
            names = order
        cards.append({k: card[k] for k in names})
    doc["cards"] = cards
    return doc


READERS = {"json": read_json, "yaml": read_yaml, "markdown": read_markdown}
RENDERERS = {"json": render_json, "yaml": render_yaml,
             "markdown": render_markdown}


def reader_modules(reader):
    """The modules a reader function imports, read from its source."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(reader)))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
    return sorted(set(found))


# --- the page rebuild -----------------------------------------------------


def _git(args, cwd, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.quotepath=off",
         "-c", "user.name=bench", "-c", "user.email=bench@example.invalid",
         "-c", "commit.gpgsign=false"] + args,
        cwd=str(cwd), env=env, capture_output=True)
    if check and done.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (
            " ".join(args), done.stderr.decode("utf-8", "replace").strip()))
    return done.stdout


def rebuild_page(doc, page_bytes):
    """The page `deck build` writes for a card list, in a scratch project.

    The scratch project is a shared clone of this repository, so the check
    can read the record at the stored commit. It holds the record as it was at
    that commit and the previous page with its round one lower, so the build
    writes the stored round. The record's commit is the one value the card
    list does not carry; the stored one stands in for it."""
    sys.path.insert(0, str(CLI_DIR))
    try:
        import decklib
    finally:
        sys.path.remove(str(CLI_DIR))
    record = doc["record"]
    record_text = _git(["show", "%s:%s" % (doc["commit"], record)], REPO_ROOT)
    page_text = page_bytes.decode("utf-8")
    round_line = '  "round": %d,' % doc["round"]
    if round_line not in page_text:
        raise RuntimeError("the page does not hold the line %r" % round_line)
    previous = page_text.replace(
        round_line, '  "round": %d,' % (doc["round"] - 1), 1)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "project"
        _git(["clone", "-q", "--shared", "--no-checkout", str(REPO_ROOT),
              str(root)], Path(tmp))
        (root / record).parent.mkdir(parents=True)
        (root / record).write_bytes(record_text)
        page_file = root / (record[:-3] + ".html")
        page_file.write_bytes(previous.encode("utf-8"))
        cards_file = Path(tmp) / "cards.json"
        cards_file.write_text(json.dumps(doc), encoding="utf-8")
        saved = (os.environ.get("CLAUDE_PROJECT_DIR"),
                 decklib._record_commit)
        os.environ["CLAUDE_PROJECT_DIR"] = str(root)
        decklib._record_commit = lambda _root, _relative: doc["commit"]
        try:
            report = decklib.build_page(str(cards_file))
        finally:
            decklib._record_commit = saved[1]
            if saved[0] is None:
                os.environ.pop("CLAUDE_PROJECT_DIR", None)
            else:
                os.environ["CLAUDE_PROJECT_DIR"] = saved[0]
        if report["problems"]:
            raise RuntimeError("build problems: %s" % report["problems"])
        return page_file.read_bytes()


# --- the edits one card gets ----------------------------------------------


def _edit_headline(card):
    card["headline"] = card["headline"] + " (edited headline)"
    return card["headline"]


def _edit_paragraph(card):
    first = card["text"][0]
    if isinstance(first, dict):
        first["text"] = first["text"] + " Edited paragraph."
        return first["text"]
    card["text"][0] = first + " Edited paragraph."
    return card["text"][0]


def _add_paragraph(card):
    card["text"].append("Added paragraph.")
    return "Added paragraph."


def _edit_picture(card):
    marked = card["picture"].replace("<rect", '<rect data-edited="1"', 1)
    if marked == card["picture"]:
        marked = card["picture"].replace("<svg", '<svg data-edited="1"', 1)
    card["picture"] = marked
    return marked


EDITS = (("headline", _edit_headline), ("paragraph", _edit_paragraph),
         ("added", _add_paragraph), ("picture", _edit_picture))


def _edited(doc, index, edit):
    changed = copy.deepcopy(doc)
    needle = edit(changed["cards"][index])
    return changed, needle


def measure_diff_lines(form, doc):
    """Diff lines per edit kind, summed over every card."""
    render = RENDERERS[form]
    base = render(doc)
    totals = {name: 0 for name, _ in EDITS}
    for index in range(len(doc["cards"])):
        for name, edit in EDITS:
            if name == "picture" and "picture" not in doc["cards"][index]:
                continue
            changed, _ = _edited(doc, index, edit)
            totals[name] += count_diff_lines(base, render(changed))
    return totals


def measure_headline_grep(form, doc):
    """Cards whose headline text sits on exactly one line of the file."""
    lines = RENDERERS[form](doc).split("\n")
    return sum(
        1 for card in doc["cards"]
        if sum(1 for line in lines if card["headline"] in line) == 1)


def measure_git_s(form, doc, sample):
    """For each sampled card, whether `git log -S` on the changed headline,
    and on the changed paragraph, names exactly the commit that changed it."""
    render = RENDERERS[form]
    found = {"headline": 0, "paragraph": 0}
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(["init", "-q"], repo)
        target = repo / "cards.src"
        target.write_bytes(render(doc).encode("utf-8"))
        _git(["add", "cards.src"], repo)
        _git(["commit", "-q", "-m", "base"], repo)
        for index in sample:
            for name, edit in (EDITS[0], EDITS[1]):
                changed, needle = _edited(doc, index, edit)
                target.write_bytes(render(changed).encode("utf-8"))
                _git(["commit", "-q", "-a", "-m", "edit"], repo)
                head = _git(["rev-parse", "HEAD"], repo).decode().strip()
                hits = _git(["log", "-S" + needle, "--format=%H",
                             "--", "cards.src"], repo).decode().split()
                if hits == [head]:
                    found[name] += 1
                _git(["reset", "-q", "--hard", "HEAD~1"], repo)
    return found


def measure_form(form, doc, page_bytes, reference, git_sample):
    """All measurements for one form. With no reference page (`reference` is
    None) the build is skipped and `same_bytes` is whether the reader gives
    back the same card list, which `deck build` turns into the same page."""
    text = RENDERERS[form](doc)
    reader = READERS[form]
    modules = reader_modules(reader)
    parsed = reader(text)
    same_doc = (json.dumps(parsed, ensure_ascii=False)
                == json.dumps(doc, ensure_ascii=False))
    if reference is None:
        same_bytes = same_doc
    else:
        same_bytes = rebuilds_same_bytes(
            reference, rebuild_page(parsed, page_bytes))
    edits = measure_diff_lines(form, doc)
    return {
        "form": form,
        "same_bytes": same_bytes,
        "reader_modules": modules,
        "round_trip_same_document": same_doc,
        "diff_lines": sum(edits.values()),
        "diff_lines_by_edit": edits,
        "headline_grep_unique": measure_headline_grep(form, doc),
        "git_s_found": measure_git_s(form, doc, git_sample),
        "size_bytes": len(text.encode("utf-8")),
        "lines": text.count("\n"),
    }


def run(page, rebuild=True):
    sys.path.insert(0, str(CLI_DIR))
    try:
        import decklib
    finally:
        sys.path.remove(str(CLI_DIR))
    page = Path(page)
    page_bytes = page.read_bytes()
    doc = decklib.read_stored_cards(page)
    sample = list(range(0, len(doc["cards"]), 5))
    reference = rebuild_page(doc, page_bytes) if rebuild else None
    results = [measure_form(form, doc, page_bytes, reference, sample)
               for form in FORMS]
    for result in results:
        result["passes"] = form_passes(result)
    return {"page": page.as_posix(), "cards": len(doc["cards"]),
            "committed_page_identical": None if reference is None
            else rebuilds_same_bytes(page_bytes, reference),
            "git_sample": len(sample), "results": results,
            "winner": pick_winner(results)}


def _print(report):
    count, sample = report["cards"], report["git_sample"]
    print("page %s: %d cards, git -S sample %d cards" % (
        report["page"], count, sample))
    print("committed page equals the rebuild from its own card list: %s"
          % ("not built" if report["committed_page_identical"] is None
             else report["committed_page_identical"]))
    for r in report["results"]:
        by = r["diff_lines_by_edit"]
        print("%-8s pass=%-5s same_bytes=%-5s reader=%s round_trip=%s" % (
            r["form"], r["passes"], r["same_bytes"],
            ",".join(r["reader_modules"]) or "-",
            r["round_trip_same_document"]))
        print("         diff_lines=%d (headline %d, paragraph %d, added %d, "
              "picture %d; %.2f per card)" % (
                  r["diff_lines"], by["headline"], by["paragraph"],
                  by["added"], by["picture"], r["diff_lines"] / count))
        print("         grep headline on one line: %d/%d; git -S headline "
              "%d/%d, paragraph %d/%d; size %d bytes, %d lines" % (
                  r["headline_grep_unique"], count,
                  r["git_s_found"]["headline"], sample,
                  r["git_s_found"]["paragraph"], sample,
                  r["size_bytes"], r["lines"]))
    print("winner: %s" % report["winner"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--page", required=True,
                        help="a page built by `compass deck build`")
    parser.add_argument("--no-rebuild", action="store_true",
                        help="skip the page build, for a page the current "
                        "builder cannot rebuild; same_bytes is then whether "
                        "the reader returns the same card list")
    parser.add_argument("--json", action="store_true",
                        help="print the measurements as JSON")
    args = parser.parse_args(argv)
    report = run(args.page, rebuild=not args.no_rebuild)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print(report)
    return 0 if report["winner"] else 1


if __name__ == "__main__":
    sys.exit(main())
