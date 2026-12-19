"""Score the card-picture judging from the notes files.

    python score.py ASSIGNMENT NOTES_DIR [--start ISO]

A mark is a live note of kind "good" or "bad" anchored on a card; the first
word of its latest human message that starts with sure, maybe or guess says
how sure the reviewer was; the time of the mark is its first human message.
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

CONFIDENCE = {"guess": 1, "maybe": 2, "sure": 3}
CAVEAT = "One reviewer and %d cards give an indication, not proof."
ARMS = (("with_picture", True, "with picture"),
        ("without_picture", False, "without picture"))


def _moment(value):
    if not isinstance(value, str):
        raise ValueError("a time is text, not %r" % (value,))
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _confidence(text):
    words = text.split() if isinstance(text, str) else []
    return CONFIDENCE.get(words[0].lower().rstrip(".,;:!?")) if words else None


def _latest_confidence(said):
    """The confidence of the latest human message whose first word is one, else
    None. A verdict press seeds the note with its own word, so the confidence
    can sit in any later message."""
    for _, message in sorted(said, key=lambda pair: pair[0], reverse=True):
        found = _confidence(message.get("text"))
        if found is not None:
            return found
    return None


def _human_messages(note):
    """[(moment, message)] for the human messages of a note whose time reads."""
    said = []
    messages = note.get("messages")
    for message in messages if isinstance(messages, list) else []:
        if not isinstance(message, dict) or message.get("author") != "human":
            continue
        try:
            said.append((_moment(message.get("at")), message))
        except ValueError:
            continue
    return said


def read_marks(notes_dir):
    """{card id: {"call", "confidence", "at"}}, the latest mark of each card.

    A message whose time cannot be read is skipped; the marks around it stay.
    """
    marks = {}
    for path in sorted(Path(notes_dir).glob("*.notes.*.json")):
        try:
            notes = json.loads(path.read_text(encoding="utf-8"))["notes"]
            if not isinstance(notes, list):
                raise TypeError("notes is not a list")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            sys.stderr.write("score: %s is not read: %r\n" % (path.name, exc))
            continue
        for note in notes:
            if not isinstance(note, dict):
                continue
            anchor = note.get("anchor")
            card = anchor.get("card_id") if isinstance(anchor, dict) else None
            if (note.get("deleted") or note.get("kind") not in ("good", "bad")
                    or not card):
                continue
            said = _human_messages(note)
            if not said:
                continue
            moment, first = min(said, key=lambda pair: pair[0])
            if card in marks and _moment(marks[card]["at"]) >= moment:
                continue
            marks[card] = {"call": note["kind"],
                           "confidence": _latest_confidence(said),
                           "at": first["at"]}
    return marks


def _mean(values):
    return sum(values) / len(values) if values else None


def score_marks(assignment, marks, start=None):
    """Counts and means for the cards with and without a picture."""
    entries = {entry["id"]: entry for entry in assignment["cards"]}
    seconds = {}
    previous = _moment(start) if start else None
    for card in sorted((c for c in marks if c in entries),
                       key=lambda c: _moment(marks[c]["at"])):
        moment = _moment(marks[card]["at"])
        if previous is not None:
            seconds[card] = (moment - previous).total_seconds()
        previous = moment

    result = {}
    for arm, picture, _ in ARMS:
        cards = [e for e in entries.values() if e["picture"] is picture]
        marked = [e for e in cards if e["id"] in marks]
        flawed = [e for e in marked if e["flaw"]]
        clean = [e for e in marked if not e["flaw"]]
        found = sum(marks[e["id"]]["call"] == "bad" for e in flawed)
        false_alarms = sum(marks[e["id"]]["call"] == "bad" for e in clean)
        sure = [marks[e["id"]]["confidence"] for e in marked]
        result[arm] = {
            "cards": len(cards),
            "marked": len(marked),
            "right_calls": found + len(clean) - false_alarms,
            "flaws_planted": sum(bool(e["flaw"]) for e in cards),
            "flaws_found": found,
            "false_alarms": false_alarms,
            "mean_confidence": _mean([c for c in sure if c is not None]),
            "mean_seconds": _mean([seconds[e["id"]] for e in marked
                                   if e["id"] in seconds]),
        }
    result["unmarked"] = sorted(c for c in entries if c not in marks)
    return result


def _one_decimal(value):
    return "n/a" if value is None else "%.1f" % value


def format_report(result):
    lines = []
    for arm, _, name in ARMS:
        row = result[arm]
        lines.append(
            "%s: right calls %d of %d, flaws found %d of %d, false alarms %d, "
            "sure %s, seconds %s" % (
                name, row["right_calls"], row["marked"], row["flaws_found"],
                row["flaws_planted"], row["false_alarms"],
                _one_decimal(row["mean_confidence"]),
                _one_decimal(row["mean_seconds"])))
    if result["unmarked"]:
        lines.append("unmarked: %s" % ", ".join(result["unmarked"]))
    lines.append(CAVEAT % (result["with_picture"]["cards"] + result["without_picture"]["cards"]))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("assignment")
    parser.add_argument("notes_dir")
    parser.add_argument("--start")
    args = parser.parse_args(argv)
    try:
        assignment = json.loads(
            Path(args.assignment).read_text(encoding="utf-8"))
        print(format_report(score_marks(
            assignment, read_marks(args.notes_dir), start=args.start)))
    except (OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        sys.stderr.write("score: %r\n" % exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
