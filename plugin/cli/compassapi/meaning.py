"""Meaning check: compare each card of a review page with the record lines it cites.

`check(page)` reads the card file beside a page, reads each card's cited lines
from the record at the commit the card file names, and returns one problem per
lost meaning: a dropped condition, an inverted negation, a changed number or a
claim the cited lines do not state. A counted layer finds every number above
ten, and every decimal, that the cited lines lack, reading number words and
ordinals as digits. One model call per page finds the other three kinds and
says whether the cited lines support each whole number from 0 to 10 they do
not give in digits or words. The model runs blind: no tools, no settings, no
slash commands, no MCP servers, no saved session, started from a new empty
folder outside the project, so it judges a card only by the lines handed to
it. Results are kept beside the card file in `<name>.meaning.json` and reused
while a card and its lines stay the same. `compass deck check <page>
--meaning` runs it.
"""

import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Union

import decklib
import routinglib

MEANING_MODEL = "sonnet"
TIMEOUT_SECONDS = 600
MEANING_SUFFIX = ".meaning.json"

KIND_LABELS = {
    "dropped_condition": "dropped condition",
    "inverted_negation": "inverted negation",
    "changed_number": "changed number",
    "unsupported_claim": "unsupported claim",
}

SYSTEM_PROMPT = """\
You compare simplified cards with the record lines they cite. You see only \
what the message holds. Judge a card only against the lines the message \
gives; never fill a gap from anything you know.

The message is JSON: {"cards": [{"id", "card_words", "record_lines": \
[{"line", "text"}], "record_numbers": [...], "unmatched_numbers": \
[{"number", "written"}], "other_record_lines": [{"line", "text"}]}]}. \
"record_lines" are the lines the card cites. "record_numbers" are the numbers \
found in those lines: check what each one refers to before you decide that a \
number of the card matches it. "other_record_lines" are record lines the card \
does not cite, given as context. For each card, list every loss of these four \
kinds:
- dropped_condition: the record limits a rule with a condition (only when, \
unless, until, except, at least, at most) or states an exception, and the \
card states the rule without it. Also a result the record ties to the \
conditions it was found under (only a run with no tools, from an empty \
folder, saw nothing) that the card states without one of those conditions. \
Example: the record says "every file, except hidden files" and the card \
says "every file"; the record says "only a bare run, started from an empty \
folder, saw nothing" and the card says "a bare run saw nothing".
- inverted_negation: the card says the opposite of the record (a never that \
became always, a not that was dropped or added).
- changed_number: a number in the card that the record never gives, or gives \
for a different thing. A number the record states alone, as an end of a \
range, or as one of alternatives ("13 or 14") is not a change. Also a \
changed date or amount; a quantity word swapped for another (the record says \
"Half of the pages", the card says "Many of the pages"); and a range \
narrowed or widened (the record gives "20 to 30 as the least, 50 as a \
guide", the card says "about 20 to 50").
- unsupported_claim: the card states something the cited lines do not say. \
When a line of other_record_lines holds that claim, give its number in \
"record_line"; otherwise leave "record_line" null.

"unmatched_numbers" lists whole numbers from 0 to 10 in the card that the \
cited lines give neither in digits nor in number words. For each, say in \
"numbers" whether the cited lines support it: true when the text implies it \
(a "run 2" beside "a second run"), false when it does not.

Plainer wording that keeps the same meaning is not a loss. Quote the card's \
words and the record's words exactly as they appear.

Answer with one JSON object and nothing else: {"cards": [{"id": "<card id>", \
"losses": [{"kind": "<one of the four>", "card_words": "<quote>", \
"record_words": "<quote, empty for an unsupported_claim>", "record_line": \
<line number or null>}], "numbers": [{"number": "<as given>", "supported": \
true or false}]}]}. Include every card of the message; a card with no loss \
has "losses": []; a card with no unmatched numbers has "numbers": [].
"""

NUMBER_WORD_PAIRS = (
    ("one", "first"), ("two", "second"), ("three", "third"),
    ("four", "fourth"), ("five", "fifth"), ("six", "sixth"),
    ("seven", "seventh"), ("eight", "eighth"), ("nine", "ninth"),
    ("ten", "tenth"), ("eleven", "eleventh"), ("twelve", "twelfth"))
NUMBER_WORDS = {word: str(value)
                for value, pair in enumerate(NUMBER_WORD_PAIRS, start=1)
                for word in pair}
SMALL_NUMBER_LIMIT = 10

NUMBER = re.compile(
    r"\d+(?:[.,]\d+)*|\b(?:%s)\b" % "|".join(NUMBER_WORDS), re.I)
SVG_LABEL = re.compile(r"<(text|title|desc)\b[^>]*>(.*?)</\1>", re.S | re.I)
ARIA_LABEL = re.compile(r'aria-label=(?:"([^"]*)"|\'([^\']*)\')')
TAG = re.compile(r"<[^>]+>")


class MeaningError(Exception):
    """The model could not be run or its answer is not the expected form;
    the message is a plain sentence."""


def hash_prompt() -> str:
    """A short hash of the system prompt, kept with each saved result."""
    return hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()[:12]


def find_meaning_file(page: Union[str, Path]) -> Path:
    """The file beside a page or its card file that keeps the results."""
    name = Path(page).name
    for suffix in (decklib.CARD_FILE_SUFFIX, ".html", ".htm"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return Path(page).with_name(name + MEANING_SUFFIX)


def read_card_words(card: Dict[str, Any]) -> str:
    """The words a reader sees on a card: headline, text, labelled parts, the
    labels of its picture and the words of its options."""
    parts = [card.get("headline", "")]
    for item in card.get("text", []) or []:
        if isinstance(item, str):
            parts.append(item)
        else:
            parts.append("%s: %s" % (item.get("label", ""),
                                     item.get("text", "")))
    for option in card.get("options", []) or []:
        parts.extend(str(option.get(key, "")) for key in ("label", "text")
                     if option.get(key))
    picture = card.get("picture") or ""
    parts.extend(html.unescape(double or single)
                 for double, single in ARIA_LABEL.findall(picture))
    for _, found in SVG_LABEL.findall(picture):
        parts.append(html.unescape(TAG.sub("", found)))
    words = []
    for part in parts:
        part = part.strip() if part else ""
        if part and part not in words:
            words.append(part)
    return "\n".join(words)


def _number_key(token):
    if token.lower() in NUMBER_WORDS:
        return NUMBER_WORDS[token.lower()]
    token = token.rstrip(".,").replace(",", "")
    if "." not in token:
        token = token.lstrip("0") or "0"
    return token


def find_numbers(text: str) -> Set[str]:
    """The numbers of a text as whole tokens, so 5 never matches 50. Number
    words and ordinals from one to twelve count as their digits."""
    return {_number_key(token) for token in NUMBER.findall(text)}


def _cited_lines(card, lines, label):
    """`[(number, text)]` for the lines a card cites, or a problem sentence."""
    spec = card.get("lines") or ""
    if not spec.strip():
        return None, "card %s: not compared: it cites no record lines" % label
    try:
        numbers = decklib.parse_lines(spec)
    except ValueError:
        numbers = None
    if not numbers:
        return None, ("card %s: not compared: its cited lines %r are "
                      "malformed" % (label, spec))
    missing = [n for n in numbers if n < 1 or n > len(lines)]
    if missing:
        return None, ("card %s: not compared: cited lines %s do not exist "
                      "(the record has %d lines)" % (
                          label, ",".join(str(n) for n in missing),
                          len(lines)))
    return [(n, lines[n - 1]) for n in numbers], None


def _is_small_integer(key):
    return key.isdigit() and int(key) <= SMALL_NUMBER_LIMIT


def _entry_hash(words, cited, context):
    payload = json.dumps({"words": words, "lines": cited, "context": context,
                          "model": MEANING_MODEL, "prompt": hash_prompt()},
                         sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_claude_command(model: str = MEANING_MODEL,
                         system_prompt: str = SYSTEM_PROMPT) -> List[str]:
    """The argv of the blind model call: no tools, no settings, no slash
    commands, only the MCP servers named on the command line (none), no saved
    session, the given model and its own system prompt."""
    launch = routinglib.launch_command("claude")
    if not launch:
        raise MeaningError("the claude command is not on this machine, so "
                           "the meaning check cannot run")
    head = routinglib.cli_path("claude") or launch[0]
    return [head] + list(launch[1:]) + [
        "-p", "--model", model, "--tools", "",
        "--setting-sources", "", "--disable-slash-commands",
        "--strict-mcp-config", "--no-session-persistence",
        "--system-prompt", system_prompt]


def run_claude(user_text: str, model: str = MEANING_MODEL,
               system_prompt: str = SYSTEM_PROMPT) -> str:
    """Run the blind model on the message and return its answer text. The
    process starts in a new empty folder outside the project, removed after."""
    argv = build_claude_command(model, system_prompt)
    folder = tempfile.mkdtemp(prefix="compass-meaning-")
    try:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE_PROJECT_DIR", "GIT_"))}
        try:
            done = subprocess.run(
                argv, input=user_text, cwd=folder, env=env,
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            raise MeaningError("the model did not answer within %d seconds"
                               % TIMEOUT_SECONDS)
        except OSError as exc:
            raise MeaningError("the model could not start: %s" % exc)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        raise MeaningError("the model failed (exit %d)%s" % (
            done.returncode, ": " + detail[-1] if detail else ""))
    return done.stdout


def _is_line_number(value):
    return isinstance(value, int) and not isinstance(value, bool) \
        and value >= 1


def _parse_numbers(item):
    """`{number: supported}` from a card's `numbers` answer."""
    numbers = item.get("numbers", [])
    if not isinstance(numbers, list):
        raise MeaningError("the model's answer is not the expected form "
                           "(numbers must be a list)")
    found = {}
    for entry in numbers:
        said = entry.get("number") if isinstance(entry, dict) else None
        if isinstance(said, int) and not isinstance(said, bool):
            said = str(said)
        if not isinstance(said, str) \
                or not isinstance(entry.get("supported"), bool):
            raise MeaningError("the model's answer is not the expected form "
                               "(a number needs its text and true or false)")
        for key in find_numbers(said):
            found[key] = entry["supported"]
    return found


def _parse_answer(text, ids):
    """`{id: {"losses": [loss], "numbers": {number: supported}}}` from the
    model's answer. Raises MeaningError when the text is not the expected form
    or leaves a card out."""
    start, end = text.find("{"), text.rfind("}")
    try:
        doc = json.loads(text[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("cards"), list):
        raise MeaningError("the model's answer is not the expected form "
                           "(a JSON object with a list of cards)")
    found = {}
    for item in doc["cards"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) \
                or not isinstance(item.get("losses"), list):
            raise MeaningError("the model's answer is not the expected form "
                               "(a card without an id or a list of losses)")
        losses = []
        for loss in item["losses"]:
            kind = loss.get("kind") if isinstance(loss, dict) else None
            said = loss.get("card_words") if isinstance(loss, dict) else None
            record = loss.get("record_words") if isinstance(loss, dict) \
                else None
            if kind not in KIND_LABELS or not isinstance(said, str) \
                    or not said.strip() or not isinstance(record, str) \
                    or (not record.strip() and kind != "unsupported_claim"):
                raise MeaningError(
                    "the model's answer is not the expected form (a loss "
                    "needs one of the four kinds and the quoted words)")
            kept = {"kind": kind, "card_words": " ".join(said.split()),
                    "record_words": " ".join(record.split())}
            line = loss.get("record_line")
            if _is_line_number(line):
                kept["record_line"] = line
            losses.append(kept)
        found[item["id"]] = {"losses": losses,
                             "numbers": _parse_numbers(item)}
    left_out = [i for i in ids if i not in found]
    if left_out:
        raise MeaningError("the model's answer leaves out card%s %s" % (
            "s" if len(left_out) > 1 else "", ", ".join(left_out)))
    return {i: found[i] for i in ids}


def _finish_losses(parsed, item):
    """The losses to keep for a card: the model's own, with a `record_line`
    kept only on an unsupported claim whose line is one of the card's
    context lines, and
    one changed-number loss for each unmatched number the model did not call
    supported."""
    context = {entry["line"] for entry in item["other_record_lines"]}
    losses = []
    for loss in parsed["losses"]:
        loss = dict(loss)
        line = loss.pop("record_line", None)
        if loss["kind"] == "unsupported_claim" and line in context:
            loss["record_line"] = line
        losses.append(loss)
    for unmatched in item["unmatched_numbers"]:
        if not parsed["numbers"].get(unmatched["number"]):
            losses.append({"kind": "changed_number", "record_words": "",
                           "card_words": unmatched["written"]})
    return losses


def _valid_losses(losses):
    return isinstance(losses, list) and all(
        isinstance(item, dict) and item.get("kind") in KIND_LABELS
        and isinstance(item.get("card_words"), str)
        and isinstance(item.get("record_words"), str) for item in losses)


def _read_results(path):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    cards = doc.get("cards") if isinstance(doc, dict) else None
    return cards if isinstance(cards, dict) else {}


def _write_results(path, cards):
    Path(path).write_text(
        json.dumps({"model": MEANING_MODEL, "cards": cards}, indent=2,
                   sort_keys=True) + "\n", encoding="utf-8")


def _holds_line(loss):
    """True for an unsupported claim that a record line outside the card's
    cited lines does state."""
    return loss["kind"] == "unsupported_claim" \
        and _is_line_number(loss.get("record_line"))


def _loss_sentence(label, loss):
    if _holds_line(loss):
        return "card %s: the card says \"%s\"; the record holds it at line " \
            "%d; cite it" % (label, loss["card_words"], loss["record_line"])
    sentence = "card %s: %s: the card says \"%s\"" % (
        label, KIND_LABELS[loss["kind"]], loss["card_words"])
    if loss["record_words"]:
        sentence += "; the record says \"%s\"" % loss["record_words"]
    else:
        sentence += "; the cited lines do not say it"
    return sentence


def _project_root_of(page: Path, record: str) -> Path:
    """The project root the page sits in, found the way `deck check` finds
    it, or the working project when the page does not say."""
    name = page.name
    if name.endswith(decklib.CARD_FILE_SUFFIX):
        page = page.with_name(name[:-len(decklib.CARD_FILE_SUFFIX)] + ".html")
    try:
        return decklib._root_of_page(page, record, page.name)
    except (decklib.DeckError, OSError):
        return decklib._project_root()


def _already_counted(loss: Dict[str, str], label: str,
                     problems: List[str]) -> bool:
    """True when the counted layer already reported the number a model loss
    quotes on the same card."""
    quoted = find_numbers(loss["card_words"])
    prefix = "card %s: changed number: the card says " % label
    return any(find_numbers(p[len(prefix):].split(";", 1)[0]) & quoted
               for p in problems if p.startswith(prefix))


def check(page: Union[str, Path],
          runner: Optional[Callable[[str], str]] = None) -> Dict[str, Any]:
    """Compare the cards of a page with the record lines they cite.

    Returns `{"problems": [...], "warnings": [...], "compared": n,
    "reused": n}`; a warning is a card whose claim the record states on a
    line the card does not cite. Raises
    `decklib.DeckError` for a page with no card file and OSError for an
    unreadable one. `runner(message)` returns the model's answer text; it
    defaults to the blind `claude -p` call."""
    stored = decklib.read_stored_cards(page)
    record, commit = stored.get("record", ""), stored.get("commit", "")
    root = _project_root_of(Path(page), record)
    folder, name = decklib._file_repo(root, record) if record else (root, "")
    text = decklib._run_git(folder, ["show", "%s:%s" % (commit, name)]) \
        if commit and record else None
    problems, warnings = [], []
    cards = stored.get("cards", [])
    if not cards:
        return {"problems": ["the page holds no cards to compare"],
                "warnings": [], "compared": 0, "reused": 0}
    ids = [c.get("id") for c in cards if c.get("id")]
    for repeated in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append("card id %s is used by more than one card, so the "
                        "results cannot be kept apart" % repeated)
    if problems:
        return {"problems": problems, "warnings": [], "compared": 0,
                "reused": 0}
    if text is None:
        return {"problems": ["the record %s cannot be read at commit %s"
                             % (record, commit[:7] or "(none)")],
                "warnings": [], "compared": 0, "reused": 0}
    lines = text.splitlines()
    saved = _read_results(find_meaning_file(page))
    results = dict(saved)
    due, reused, losses_by_id, answer_ids = [], 0, {}, []
    for position, card in enumerate(stored.get("cards", []), start=1):
        label = card.get("id") or "#%d" % position
        cited, problem = _cited_lines(card, lines, label)
        if problem:
            problems.append(problem)
            continue
        words = read_card_words(card)
        known = find_numbers("\n".join(line for _, line in cited))
        seen = {}
        for token in NUMBER.findall(words):
            seen.setdefault(_number_key(token), token)
        unmatched = []
        for key, token in seen.items():
            if key in known:
                continue
            if _is_small_integer(key):
                unmatched.append({"number": key, "written": token})
                continue
            problems.append(
                "card %s: changed number: the card says %s; its cited "
                "lines (%s) do not hold it" % (label, token, card["lines"]))
        cited_numbers = {n for n, _ in cited}
        context = [{"line": n, "text": t} for n, t in enumerate(lines, 1)
                   if n not in cited_numbers and t.strip()]
        digest = _entry_hash(words, cited, context)
        entry = saved.get(label)
        if isinstance(entry, dict) and entry.get("hash") == digest \
                and _valid_losses(entry.get("losses")):
            reused += 1
            losses_by_id[label] = entry["losses"]
        else:
            due.append({"id": label, "hash": digest, "card_words": words,
                        "record_lines": [{"line": n, "text": t}
                                         for n, t in cited],
                        "record_numbers": sorted(known),
                        "unmatched_numbers": unmatched,
                        "other_record_lines": context})
    if due:
        message = json.dumps(
            {"cards": [{k: d[k] for k in (
                "id", "card_words", "record_lines", "record_numbers",
                "unmatched_numbers", "other_record_lines")} for d in due]},
            indent=1, ensure_ascii=False)
        try:
            answer = _parse_answer((runner or run_claude)(message),
                                   [d["id"] for d in due])
        except MeaningError as exc:
            problems.append("meaning check could not run: %s" % exc)
            answer = {}
        for item in due:
            if item["id"] in answer:
                answer_ids.append(item["id"])
                kept = _finish_losses(answer[item["id"]], item)
                losses_by_id[item["id"]] = kept
                results[item["id"]] = {
                    "hash": item["hash"], "model": MEANING_MODEL,
                    "losses": kept}
        _write_results(find_meaning_file(page), results)
    for position, card in enumerate(stored.get("cards", []), start=1):
        label = card.get("id") or "#%d" % position
        for loss in losses_by_id.get(label, []):
            if loss["kind"] == "changed_number" and _already_counted(
                    loss, label, problems):
                continue
            (warnings if _holds_line(loss) else problems).append(
                _loss_sentence(label, loss))
    return {"problems": problems, "warnings": warnings,
            "compared": len(answer_ids) + reused, "reused": reused}
