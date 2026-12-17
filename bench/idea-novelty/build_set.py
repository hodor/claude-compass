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
HELD_CLAUSE = re.compile(r"\s*Held (?:in part )?by (.+?)\.(?=\s+[A-Z(\[`\"]|\s*$)")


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


def _split_idea(body):
    """Return (title, text, passage) for one bullet body."""
    body = _strip_citation(body)
    bold = BOLD_TITLE.match(body)
    title = bold.group(1).strip() if bold else body.split(". ", 1)[0]
    rest = body[bold.end() :] if bold else body[len(title) :]
    rest = RECOMMENDED.sub("", rest)
    passage = None
    held = HELD_CLAUSE.search(rest)
    if held:
        passage = held.group(1).strip()
        rest = rest[: held.start()] + rest[held.end() :]
    text = f"{title} {rest.strip()}".strip()
    return title, re.sub(r"\s+", " ", text), passage


def read_ideas(path):
    """Read every Part B idea of one review document."""
    path = Path(path)
    ideas = []
    for index, (label, body) in enumerate(
        _collect_bullets(_part_b_lines(path.read_text(encoding="utf-8"))), 1
    ):
        title, text, passage = _split_idea(body)
        if label == "held" and not passage:
            raise ValueError(f"held idea names no passage: {title[:60]}")
        ideas.append(
            {
                "id": f"{path.stem}-{index:03d}",
                "review": path.stem,
                "label": label,
                "title": title,
                "text": text,
                "passage": passage if label == "held" else None,
            }
        )
    return ideas


def build_set(paths):
    """Concatenate the ideas of several reviews; ids stay unique per review."""
    ideas = []
    for path in paths:
        ideas.extend(read_ideas(path))
    return ideas


def write_set(ideas, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(ideas, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def load_set(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def find_disputes(ideas, checker_labels):
    """Ids, in set order, where the checker's label differs from the reviewer's."""
    unchecked = [i["id"] for i in ideas if i["id"] not in checker_labels]
    if unchecked:
        raise ValueError(f"the checker gave no label for: {', '.join(unchecked)}")
    return [i["id"] for i in ideas if checker_labels[i["id"]] != i["label"]]


def settle_labels(ideas, checker_labels, settled):
    """Return the ideas with each disputed label set to the human's answer.

    A settled value is a label, or a dict with `label` and optional `passage`.
    Labels the two families agree on are never changed.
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
            if isinstance(answer, str):
                answer = {"label": answer}
            idea["label"] = answer["label"]
            idea["passage"] = (
                answer.get("passage") or idea["passage"]
                if idea["label"] == "held"
                else None
            )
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
        for idea in ideas:
            reply = parse_reply(ask(whole_prompt(idea, documents))["text"])
            labels[idea["id"]] = reply["label"]
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(labels, indent=2), encoding="utf-8")
        print(f"{len(labels)} labels written to {args.out}")
    elif args.command == "disputes":
        ideas = load_set(args.set)
        checker = json.loads(Path(args.checker).read_text(encoding="utf-8"))
        for idea_id in find_disputes(ideas, checker):
            idea = next(i for i in ideas if i["id"] == idea_id)
            print(
                f"{idea_id}\treviewer={idea['label']}\tchecker={checker[idea_id]}\t{idea['title']}"
            )
    elif args.command == "settle":
        ideas = load_set(args.set)
        checker = json.loads(Path(args.checker).read_text(encoding="utf-8"))
        answers = json.loads(Path(args.answers).read_text(encoding="utf-8"))
        write_set(settle_labels(ideas, checker, answers), args.out)
        print(f"final set written to {args.out}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        sys.exit(f"error: {error}")
