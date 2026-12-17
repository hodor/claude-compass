"""Build the labelled set of ideas from the Part B sections of the review documents.

Every checkbox bullet of Part B is one idea. Its label comes from the heading
above it: "New" gives "new", "Already held" gives "held". A held idea names
its passage in a "Held by ..." or "Held in part by ..." sentence; that sentence
moves into the `passage` field and leaves the idea text.

Commands:
  build     read the reviews, write the set file
  check     a second model family labels every idea from the documents
  disputes  list the ideas where the checker and the reviewer differ
  settle    apply the human's answers to the disputed labels
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_DIR = REPO_ROOT / ".compass" / "tmp" / "idea-novelty"
DEFAULT_REVIEWS = tuple(
    Path(path) for path in os.environ.get("COMPASS_IDEA_REVIEWS", "").split(os.pathsep) if path
) or (
    REPO_ROOT / ".compass" / "research" / "REVIEW-research.md",
    REPO_ROOT / ".compass" / "research" / "REVIEW-visual.md",
)
LABEL_HEADINGS = {"New": "new", "Already held": "held"}

PART_B = re.compile(r"^# Part B\b.*$", re.MULTILINE)
HEADING = re.compile(r"^(#{1,6}) (.*?)\s*$")
IDEA_START = re.compile(r"^- \[[ xX]\] (.*)$")
BOLD_TITLE = re.compile(r"^\*\*(.+?)\*\*")
CITATION_START = re.compile(r"\s\((?:A\d+|GA|GB)\s")
RECOMMENDED = re.compile(r"^\s*\(Recommended\)\s*")
SENTENCE_END = r"\.(?=\s+[A-Z(\[`\"]|\s*$)"
HELD_CLAUSE = re.compile(r"\s*Held (?:in part )?by (.+?)" + SENTENCE_END)
HELD_CONTINUATION = re.compile(
    r"\s*((?:Also|And|Plus|Additionally|Likewise|In addition|As well as|Together with|Both"
    r"|SPEC-\d|ADR-\d|PLAN-\d|`)[^\n]*?)(?:" + SENTENCE_END + r"|\s*$)"
)


def _part_b_lines(text):
    match = PART_B.search(text)
    if not match:
        raise ValueError("no Part B heading found")
    return text[match.end() :].splitlines()


def _collect_bullets(lines):
    """Yield (label, bullet text) for each checkbox bullet, continuation lines joined."""
    label = None
    current = None
    for line in lines + [""]:
        heading = HEADING.match(line)
        start = IDEA_START.match(line)
        if (
            current is not None
            and not heading
            and not start
            and line.startswith((" ", "\t"))
            and line.strip()
        ):
            current[1].append(line.strip())
            continue
        if current is not None:
            yield current[0], " ".join(current[1])
            current = None
        if heading:
            label = (
                LABEL_HEADINGS.get(heading.group(2))
                if len(heading.group(1)) >= 2
                else None
            )
        elif start:
            if label is None:
                raise ValueError(
                    f"idea outside a New or Already held heading: {start.group(1)[:60]}"
                )
            current = (label, [start.group(1)])


def _strip_citation(body):
    """Drop the trailing source parenthetical, the last one that opens with a finding reference."""
    starts = [m.start() for m in CITATION_START.finditer(body)]
    if starts and body.rstrip().endswith(")"):
        return body[: starts[-1]].strip()
    return body.strip()


def _take_held_clause(body):
    """Split a body into (body without its held clause, passage or None).

    The clause runs to the end of its sentence and on through following
    sentences that open with a continuation word or a document reference.
    """
    held = HELD_CLAUSE.search(body)
    if not held:
        return body, None
    passage = held.group(1).strip()
    end = held.end()
    while True:
        more = HELD_CONTINUATION.match(body, end)
        if not more or more.end() == end:
            break
        passage = f"{passage}. {more.group(1).strip()}"
        end = more.end()
    return body[: held.start()] + body[end:], passage


def _split_idea(body):
    """Return (title, text, passage) for one bullet body."""
    body, passage = _take_held_clause(_strip_citation(body).strip())
    body = body.strip()
    bold = BOLD_TITLE.match(body)
    title = bold.group(1).strip() if bold else body.split(". ", 1)[0]
    if not title:
        raise ValueError("idea has no text outside its held clause")
    if bold:
        rest = RECOMMENDED.sub("", body[bold.end() :])
        text = f"{title} {rest.strip()}".strip()
    else:
        text = body
    return title, re.sub(r"\s+", " ", text), passage


def read_ideas(path, key=None):
    """Read every Part B idea of one review document.

    `key` names the review in idea ids; it defaults to the file stem.
    """
    path = Path(path)
    key = key or path.stem
    ideas = []
    for index, (label, body) in enumerate(
        _collect_bullets(_part_b_lines(path.read_text(encoding="utf-8-sig"))), 1
    ):
        title, text, passage = _split_idea(body)
        if label == "held" and not passage:
            raise ValueError(f"held idea names no passage: {title[:60]}")
        ideas.append(
            {
                "id": f"{key}-{index:03d}",
                "review": key,
                "label": label,
                "title": title,
                "text": text,
                "passage": passage if label == "held" else None,
            }
        )
    return ideas


def review_keys(paths):
    """One distinct key per review path: the file stem, widened by folder names on a clash."""
    paths = [Path(p) for p in paths]
    keys = [p.stem for p in paths]
    depth = 1
    while len(set(keys)) < len(keys) and depth < max(len(p.parts) for p in paths):
        counts = {k: keys.count(k) for k in keys}
        depth += 1
        keys = [
            "-".join([*p.resolve().parts[-depth:-1], p.stem])
            if counts[k] > 1
            else k
            for p, k in zip(paths, keys)
        ]
    if len(set(keys)) < len(keys):
        raise ValueError("the same review is listed twice")
    return keys


def build_set(paths):
    """Concatenate the ideas of several reviews; ids stay unique per review."""
    paths = list(paths)
    ideas = []
    for path, key in zip(paths, review_keys(paths)):
        ideas.extend(read_ideas(path, key))
    return ideas


def write_set(ideas, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(ideas, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def load_json(path):
    """Read a JSON file, with or without a byte-order mark."""
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def load_set(path):
    return load_json(path)


def find_disputes(ideas, checker_labels):
    """Ids, in set order, where the checker's label differs from the reviewer's."""
    unchecked = [i["id"] for i in ideas if i["id"] not in checker_labels]
    if unchecked:
        raise ValueError(f"the checker gave no label for: {', '.join(unchecked)}")
    return [i["id"] for i in ideas if checker_labels[i["id"]] != i["label"]]


def settle_labels(ideas, checker_labels, settled):
    """Return the ideas with each disputed label set to the human's answer.

    A settled value is a label, or a dict with `label` and optional `passage`.
    The label is new or held, and a held idea names a passage. Labels the two
    families agree on are never changed.
    """
    disputed = find_disputes(ideas, checker_labels)
    unsettled = [i for i in disputed if i not in settled]
    if unsettled:
        raise ValueError(
            f"disputed ideas without a settled label: {', '.join(unsettled)}"
        )
    final = []
    for idea in ideas:
        idea = dict(idea)
        if idea["id"] in disputed:
            answer = settled[idea["id"]]
            if not isinstance(answer, (str, dict)):
                raise ValueError(f"settled answer for {idea['id']} is not a label")
            if isinstance(answer, str):
                answer = {"label": answer}
            label = answer.get("label")
            if label not in ("new", "held"):
                raise ValueError(
                    f"settled label for {idea['id']} is neither new nor held: {label!r}"
                )
            passage = (answer.get("passage") or idea["passage"]) if label == "held" else None
            if label == "held" and not passage:
                raise ValueError(f"settled held idea {idea['id']} names no passage")
            idea["label"], idea["passage"] = label, passage
        final.append(idea)
    return final


def _main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument(
        "--reviews", nargs="+", default=[str(p) for p in DEFAULT_REVIEWS]
    )
    build.add_argument("--out", default=str(TMP_DIR / "set.json"))
    check = sub.add_parser("check")
    check.add_argument("--set", default=str(TMP_DIR / "set.json"))
    check.add_argument("--documents", nargs="+", required=True)
    check.add_argument("--family", default="codex")
    check.add_argument("--out", default=str(TMP_DIR / "checker.json"))
    disputes = sub.add_parser("disputes")
    disputes.add_argument("--set", default=str(TMP_DIR / "set.json"))
    disputes.add_argument("--checker", default=str(TMP_DIR / "checker.json"))
    settle = sub.add_parser("settle")
    settle.add_argument("--set", default=str(TMP_DIR / "set.json"))
    settle.add_argument("--checker", default=str(TMP_DIR / "checker.json"))
    settle.add_argument("--answers", required=True, help="JSON file: idea id to label")
    settle.add_argument("--out", default=str(TMP_DIR / "final.json"))
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    if args.command == "build":
        ideas = build_set(args.reviews)
        write_set(ideas, args.out)
        held = sum(1 for i in ideas if i["label"] == "held")
        print(
            f"{len(ideas)} ideas ({held} held, {len(ideas) - held} new) written to {args.out}"
        )
    elif args.command == "check":
        from run_methods import make_ask, parse_reply, read_documents, whole_prompt

        ideas = load_set(args.set)
        documents = read_documents(args.documents)
        ask = make_ask(args.family)
        labels = {}
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        for idea in ideas:
            try:
                reply = parse_reply(ask(whole_prompt(idea, documents))["text"])
            except (ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
                partial = Path(f"{args.out}.partial")
                partial.write_text(json.dumps(labels, indent=2), encoding="utf-8")
                raise ValueError(
                    f"idea {idea['id']}: {error}; {len(labels)} labels saved to {partial}"
                ) from error
            labels[idea["id"]] = reply["label"]
        Path(args.out).write_text(json.dumps(labels, indent=2), encoding="utf-8")
        print(f"{len(labels)} labels written to {args.out}")
    elif args.command == "disputes":
        ideas = load_set(args.set)
        checker = load_json(args.checker)
        for idea_id in find_disputes(ideas, checker):
            idea = next(i for i in ideas if i["id"] == idea_id)
            print(
                f"{idea_id}\treviewer={idea['label']}\tchecker={checker[idea_id]}\t{idea['title']}"
            )
    elif args.command == "settle":
        ideas = load_set(args.set)
        checker = load_json(args.checker)
        answers = load_json(args.answers)
        write_set(settle_labels(ideas, checker, answers), args.out)
        print(f"final set written to {args.out}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        sys.exit(f"error: {error}")
