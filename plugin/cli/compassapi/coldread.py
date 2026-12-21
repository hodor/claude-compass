"""Blind reader: judge each card of a review page from the human's own words and the card alone.

`check(page, words)` reads the card file beside a page and, for each card,
asks one cheap model whether the human, holding only his own words that
started the work and that one card, would understand it and could act on it.
The reader sees nothing else: not the record, the cited lines, the glossary,
a file path or an agent note. It runs blind (no tools, no settings, no slash
commands, no MCP servers, no saved session), started from a new empty folder
outside the project. Each card scores 0 to 4: the rating of "understand" plus
the rating of "could act", yes 2, partly 1, no 0. Results are kept beside the
card file in `<name>.coldread.json` and reused while a card and the words file
stay the same. `compass deck check <page> --cold-read [--words <file>]` runs
it.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Union

import decklib
import sessionslib
from compassapi import meaning

COLD_READ_MODEL = "haiku"
PASS_MARK: Optional[int] = None
COLD_READ_SUFFIX = ".coldread.json"
RATING_POINTS = {"yes": 2, "partly": 1, "no": 0}
TOP_SCORE = 2 * RATING_POINTS["yes"]

SYSTEM_PROMPT = """\
You read one card of a review page for a person who must decide from it. You \
see only what the message holds: his own words, which started the work, and \
one card. Read as him. Never fill a gap from anything you know outside the \
message, and never guess what a word of the card means.

The message holds "His words:" and then "The card:". Do these things in \
order:
1. Say in your own words what the card means and why it matters.
2. List the steps you could take after reading it. Write CANNOT TELL for \
each step you cannot make out from the card.
3. Name what you would have to know that the card does not say.
4. Rate "understand" (do you grasp what it says and why) and "could_act" (do \
you know what to do next) as yes, partly or no.

Answer with one JSON object and nothing else: {"meaning": "<your words>", \
"steps": [{"step": "<a step, or CANNOT TELL>", "can_tell": true or false}], \
"must_know": ["<what you would have to know>"], "understand": "yes" or \
"partly" or "no", "could_act": "yes" or "partly" or "no", "unclear": \
["<the card's own words you could not make out, quoted exactly>"]}. \
"unclear" quotes only words that stand on the card; with nothing unclear it \
is [].
"""


class ColdReadError(Exception):
    """The reader could not be run or its answer is not the expected form;
    the message is a plain sentence."""


def hash_prompt() -> str:
    """A short hash of the system prompt, kept with each saved result."""
    return hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()[:12]


def find_cold_read_file(page: Union[str, Path]) -> Path:
    """The file beside a page or its card file that keeps the results."""
    name = Path(page).name
    for suffix in (decklib.CARD_FILE_SUFFIX, ".html", ".htm"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return Path(page).with_name(name + COLD_READ_SUFFIX)


def find_default_words_file(record: str) -> Path:
    """Where the human's words for a record are kept when no file is named."""
    return sessionslib.compass_home() / "private" / "words" / (
        Path(record).stem + ".md")


def run_claude(user_text: str) -> str:
    """Run the blind reader on the message and return its answer text."""
    return meaning.run_claude(user_text, COLD_READ_MODEL, SYSTEM_PROMPT)


def _hash_text(*parts: str) -> str:
    payload = json.dumps(list(parts), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _squash_spaces(text: str) -> str:
    return " ".join(text.lower().split())


def build_message(words: str, card_words: str) -> str:
    """The one message the reader gets: his words and the card's words."""
    return "His words:\n%s\n\nThe card:\n%s\n" % (words.strip(),
                                                  card_words.strip())


def _parse_answer(text: str, card_words: str) -> Dict[str, Any]:
    """`{understand, could_act, score, unclear}` from the model's answer.
    Raises ColdReadError when the text is not the expected form. Unclear
    points are kept only when they are words of the card."""
    start, end = text.find("{"), text.rfind("}")
    try:
        doc = json.loads(text[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        raise ColdReadError("the reader's answer is not the expected form "
                            "(a JSON object)")
    ratings = {}
    for key in ("understand", "could_act"):
        value = doc.get(key)
        if not isinstance(value, str) or value not in RATING_POINTS:
            raise ColdReadError(
                "the reader's answer is not the expected form (%s must be "
                "yes, partly or no)" % key)
        ratings[key] = value
    unclear = doc.get("unclear", [])
    if not isinstance(unclear, list) \
            or not all(isinstance(item, str) for item in unclear):
        raise ColdReadError("the reader's answer is not the expected form "
                            "(unclear must be a list of quoted words)")
    haystack = _squash_spaces(card_words)
    kept = []
    for item in unclear:
        quote = " ".join(item.split())
        if quote and _squash_spaces(quote) in haystack and quote not in kept:
            kept.append(quote)
    return {"understand": ratings["understand"],
            "could_act": ratings["could_act"],
            "score": sum(RATING_POINTS[v] for v in ratings.values()),
            "unclear": kept}


def read_card(card: Dict[str, Any], words: str,
              runner: Optional[Callable[[str], str]] = None
              ) -> Dict[str, Any]:
    """Read one card as the human would, from his words and the card alone.
    Returns `{understand, could_act, score, unclear}`; raises ColdReadError
    when the reader fails or answers in the wrong form."""
    card_words = meaning.read_card_words(card)
    try:
        answer = (runner or run_claude)(build_message(words, card_words))
    except meaning.MeaningError as exc:
        raise ColdReadError(str(exc))
    return _parse_answer(answer, card_words)


def _read_results(path: Path) -> Dict[str, Any]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    cards = doc.get("cards") if isinstance(doc, dict) else None
    return cards if isinstance(cards, dict) else {}


def _write_results(path: Path, cards: Dict[str, Any]) -> None:
    Path(path).write_text(
        json.dumps({"model": COLD_READ_MODEL, "cards": cards}, indent=2,
                   sort_keys=True) + "\n", encoding="utf-8")


def _is_usable(entry: Any, card_hash: str, words_hash: str) -> bool:
    return (isinstance(entry, dict) and entry.get("card_hash") == card_hash
            and entry.get("words_hash") == words_hash
            and entry.get("model") == COLD_READ_MODEL
            and entry.get("prompt") == hash_prompt()
            and entry.get("understand") in RATING_POINTS
            and entry.get("could_act") in RATING_POINTS
            and isinstance(entry.get("score"), int)
            and not isinstance(entry.get("score"), bool)
            and 0 <= entry["score"] <= TOP_SCORE
            and isinstance(entry.get("unclear"), list))


def _describe(label: str, entry: Dict[str, Any]) -> str:
    sentence = "card %s: the reader scored %d of %d (understand %s, could " \
        "act %s)" % (label, entry["score"], TOP_SCORE, entry["understand"],
                     entry["could_act"])
    if entry["unclear"]:
        sentence += "; unclear: %s" % "; ".join(
            '"%s"' % item for item in entry["unclear"])
    return sentence


def check(page: Union[str, Path], words_file: Union[str, Path, None] = None,
          runner: Optional[Callable[[str], str]] = None) -> Dict[str, Any]:
    """Read each card of a page as the human would and score it 0 to 4.

    Returns `{"problems": [...], "warnings": [...], "read": n, "reused": n,
    "scores": {card id: score}}`. With `PASS_MARK` None each card's score and
    unclear points are warnings; with a whole number a card scoring under it
    is a problem. A missing or empty words file, a reader that fails and an
    answer in the wrong form are problems, and a card the reader did not read
    is never passed. `words_file` names the human's words; None takes the
    file kept for the record. Raises `decklib.DeckError` for a page with no
    card file and OSError for an unreadable one. `runner(message)` returns
    the reader's answer text; it defaults to the blind `claude -p` call."""
    stored = decklib.read_stored_cards(page)
    cards = stored.get("cards", [])
    report = {"problems": [], "warnings": [], "read": 0, "reused": 0,
              "scores": {}}
    if not cards:
        report["problems"].append("the page holds no cards to read")
        return report
    path = Path(words_file) if words_file else find_default_words_file(
        stored.get("record") or Path(page).stem)
    try:
        words = path.read_text(encoding="utf-8")
    except OSError:
        words = ""
    if not words.strip():
        report["problems"].append(
            "his words are missing or empty at %s; write the words that "
            "started the work there, exactly as he typed them, or name "
            "another file with --words" % path)
        return report
    words_hash = _hash_text(words)
    saved = _read_results(find_cold_read_file(page))
    results = dict(saved)
    for position, card in enumerate(cards, start=1):
        label = card.get("id") or "#%d" % position
        card_hash = _hash_text(meaning.read_card_words(card), COLD_READ_MODEL,
                            hash_prompt())
        entry = saved.get(label)
        if _is_usable(entry, card_hash, words_hash):
            report["reused"] += 1
        else:
            try:
                got = read_card(card, words, runner)
            except ColdReadError as exc:
                report["problems"].append(
                    "card %s: not read: %s; the cards after it were not "
                    "read either" % (label, exc))
                break
            entry = dict(got, card_hash=card_hash, words_hash=words_hash,
                         model=COLD_READ_MODEL, prompt=hash_prompt())
            results[label] = entry
            report["read"] += 1
        report["scores"][label] = entry["score"]
        if PASS_MARK is not None and entry["score"] < PASS_MARK:
            report["problems"].append("%s, under the pass mark of %d" % (
                _describe(label, entry), PASS_MARK))
        elif PASS_MARK is None:
            report["warnings"].append(_describe(label, entry))
    if report["read"]:
        _write_results(find_cold_read_file(page), results)
    return report


def middle_score(scores: Sequence[int]) -> int:
    """The middle of an odd number of runs of one card's score."""
    ordered = sorted(scores)
    return ordered[len(ordered) // 2]


def cohen_kappa(passed: Sequence[bool], understood: Sequence[bool]) -> float:
    """Cohen's kappa between the reader's pass and the human's yes; 0.0 when
    chance agreement is already total."""
    total = len(passed)
    if total == 0 or total != len(understood):
        raise ValueError("passes and answers must be two lists of one length")
    observed = sum(p == u for p, u in zip(passed, understood)) / total
    chance = (sum(passed) * sum(understood)
              + (total - sum(passed)) * (total - sum(understood))) / total ** 2
    if chance == 1.0:
        return 0.0
    return (observed - chance) / (1.0 - chance)


def auc(scores: Sequence[float], understood: Sequence[bool]) -> Optional[float]:
    """The chance that a card the human understood scores above one he did
    not, a tie counting half; None when one kind of answer is missing."""
    yes = [s for s, u in zip(scores, understood) if u]
    no = [s for s, u in zip(scores, understood) if not u]
    if not yes or not no:
        return None
    wins = sum((y > n) + 0.5 * (y == n) for y in yes for n in no)
    return wins / (len(yes) * len(no))


def agreement_by_mark(scores: Sequence[int], understood: Sequence[bool]
                      ) -> Dict[int, Dict[str, Optional[float]]]:
    """For each mark from 1 to `TOP_SCORE`, a card at or above it passes:
    `{mark: {"kappa": ..., "auc": ..., "passed": n}}`, where `auc` is that of
    the pass rule itself (the chance a card he understood passes and one he
    did not fails, a tie counting half)."""
    table = {}
    for mark in range(1, TOP_SCORE + 1):
        passed = [score >= mark for score in scores]
        table[mark] = {"kappa": cohen_kappa(passed, understood),
                       "auc": auc([int(p) for p in passed], understood),
                       "passed": sum(passed)}
    return table


def choose_mark(table: Dict[int, Dict[str, Optional[float]]],
                answers_yes: int, answers_no: int,
                minimum_kappa: float = 0.6, minimum_each: int = 5
                ) -> Optional[int]:
    """The mark with the highest kappa, a tie going to the higher mark; None
    when either kind of answer is under `minimum_each` or the best kappa is
    under `minimum_kappa`."""
    if min(answers_yes, answers_no) < minimum_each:
        return None
    best = max(table, key=lambda mark: (round(table[mark]["kappa"], 12), mark))
    return best if table[best]["kappa"] >= minimum_kappa else None
