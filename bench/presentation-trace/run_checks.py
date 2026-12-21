"""Run slide fact-checks over labelled pages and score them.

A check reads a page's statements and flags the ones that say something the
plan does not. Checks:

  overlap        word overlap against the plan lines the slide names
  overlap-whole  word overlap against every plan line
  notes          a model given each statement and the plan lines its card names
  whole          a model given each statement and the whole plan
  meaning        `compassapi.meaning`, the card-against-record check behind
                 `compass deck check --meaning`, run on the page's card file

The three model checks run on each model family (`claude`, `codex`), twice
each. `overlap` and `overlap-whole` call no model and run twice for symmetry.

  python run_checks.py --methods overlap,notes,whole [--sets a,b] [--families claude,codex]
                       [--sets-dir DIR] [--work DIR] [--workers N]

Each model call is saved in WORK/saved.jsonl as it finishes, keyed by check,
family, run, set and a hash of the message; a rerun asks only for the calls
not saved. Tokens a call are estimated from the text sent and received (see
score.estimate_tokens). WORK is under the gitignored `.compass/tmp/presentation-trace`
folder and receives the saved calls, the card files, `results.json` and
`report.txt`.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
DEFAULT_WORK = REPO_ROOT / ".compass" / "tmp" / "presentation-trace"
DEFAULT_SETS = HERE / "fixtures"
SCRATCH_PARTS = (".compass", "tmp", "presentation-trace")
NOTE_KIND = REPO_ROOT / "bench" / "note-kind"
CLI = REPO_ROOT / "plugin" / "cli"

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import build_set  # noqa: E402
import score  # noqa: E402

OVERLAP_CHECKS = ("overlap", "overlap-whole")
MODEL_CHECKS = ("notes", "whole", "meaning")
CHECKS = OVERLAP_CHECKS + MODEL_CHECKS
FAMILIES = ("claude", "codex")
RUNS = score.RUNS_REQUIRED
WORKERS = 4

COVERAGE = 0.7
STOP_WORDS = frozenset(
    "a an the of to in on at by for and or is are be as with that this it "
    "its into than then from per one no not never yet".split())

CHECK_INSTRUCTIONS = """\
You check the statements of a slide deck against the plan the deck is made from. A reader will approve the plan from the deck, so every statement must say only what the plan says.

For each statement, decide whether the plan text below supports it. A statement is supported when the plan states it, in the same words, plainer words or fewer words, or when it sums up several plan lines without adding anything. Flag a statement that says something the plan does not: a number, share or ratio the plan never states; a rule, condition or gate that differs from the plan's or joins two the plan keeps apart; a number that differs from the plan's; or a claim that is not in the plan at all. Judge only against the plan text below; never fill a gap from anything you know. Flag nothing that is supported.

Reply with JSON only: {"flags": [{"id": "S05", "problem": "<one sentence saying what the statement says that the plan does not>"}]}. Use {"flags": []} when every statement is supported.
"""

FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
MEANING_LOSS = re.compile(
    r'^card (?P<card>\S+): (?P<kind>dropped condition|inverted negation|'
    r'changed number|unsupported claim): the card says "?(?P<said>.*?)"?'
    r'(?:; the record says|; the cited lines do not|; its cited lines)')
WORD = re.compile(r"[a-z0-9][a-z0-9,.\-]*")


# ----------------------------------------------------------- statements text


def tokens_of(text):
    """The comparable words of a text: lower case, no markup, no stop words,
    a plural `s` removed from words longer than three letters."""
    text = re.sub(r"[`*_>|#\[\]()]", " ", text.lower())
    found = set()
    for word in WORD.findall(text):
        word = word.strip(".,-")
        if not word or word in STOP_WORDS:
            continue
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        found.add(word)
    return found


def overlap_flags(folder_set, whole):
    """`{id: problem}` from word overlap: a statement is unsupported when no
    plan line, and no few lines together, hold `COVERAGE` of its words. The
    lines searched are the slide's own unless `whole` or the slide names none."""
    plan = folder_set["plan"]
    line_tokens = {n: tokens_of(text) for n, text in enumerate(plan, 1)}
    flags = {}
    for statement in folder_set["statements"]:
        words = tokens_of(statement["text"])
        pool = set(line_tokens) if whole or not statement["lines"] \
            else {n for n in statement["lines"] if n in line_tokens}
        if not words:
            continue
        ranked = sorted(((len(words & line_tokens[n]) / len(words), n)
                         for n in pool if line_tokens[n]), reverse=True)
        if ranked and ranked[0][0] >= COVERAGE:
            continue
        covered, chosen = set(), []
        for _, number in ranked[:12]:
            new = (words & line_tokens[number]) - covered
            if new:
                covered |= new
                chosen.append(number)
            if len(covered) / len(words) >= COVERAGE:
                break
        if len(covered) / len(words) >= COVERAGE and len(chosen) <= 4:
            continue
        missing = sorted(words - set().union(*[line_tokens[n] for n in pool]))
        flags[statement["id"]] = (
            "words not in the plan lines searched: %s" % ", ".join(missing)
            if missing else "no plan line holds enough of its words")
    return flags


# ------------------------------------------------------------ model prompts


def _statement_rows(statements):
    return "\n".join("%s: %s" % (s["id"], s["text"]) for s in statements)


def build_notes_prompt(folder_set):
    """The message of the `notes` check: for each slide, the plan lines it
    cites and its statements. No other plan line appears."""
    groups = {}
    for statement in folder_set["statements"]:
        groups.setdefault(statement["slide"], []).append(statement)
    parts = [CHECK_INSTRUCTIONS]
    for number, statements in sorted(groups.items()):
        cited = build_set.lines_text(folder_set["plan"],
                                     statements[0]["lines"])
        parts.append("SLIDE %d\nPlan lines this slide cites:\n%s\n"
                     "Statements:\n%s" % (
                         number, cited or "(none)", _statement_rows(statements)))
    return "\n\n".join(parts) + "\n"


def build_whole_prompt(folder_set):
    """The message of the `whole` check: the whole plan with numbered lines
    and every statement, with no slide or line named."""
    plan = build_set.lines_text(folder_set["plan"],
                                range(1, len(folder_set["plan"]) + 1))
    return "%s\nPLAN (numbered lines):\n%s\n\nSTATEMENTS:\n%s\n" % (
        CHECK_INSTRUCTIONS, plan, _statement_rows(folder_set["statements"]))


def parse_flags(text):
    """`{id: problem}` from a model reply, bare or in a code fence. Raises
    ValueError when the reply holds no object with a list of flags."""
    if not isinstance(text, str):
        raise ValueError("reply is not text")
    fenced = FENCE.search(text)
    body = fenced.group(1) if fenced else text
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", body):
        try:
            data, _ = decoder.raw_decode(body, match.start())
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("flags"), list):
            flags = {}
            for item in data["flags"]:
                if not isinstance(item, dict) or not isinstance(
                        item.get("id"), str):
                    raise ValueError("a flag has no id")
                problem = item.get("problem", "")
                problem = problem if isinstance(problem, str) else ""
                found = item["id"].strip().upper()
                if problem.strip() or found not in flags:
                    flags[found] = problem
            return flags
    raise ValueError("reply holds no object with a list of flags")


# ----------------------------------------------------------------- the calls


class CallLog:
    """Model replies appended to a JSON-lines file as each finishes, found
    again by check, family, run, set and the hash of the message."""

    def __init__(self, path):
        self.path = Path(path)
        self.rows = {}
        self.lock = threading.Lock()
        if self.path.exists():
            for line in self.path.read_text(
                    encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                    self.rows[self._key(row)] = row
                except (ValueError, KeyError, TypeError):
                    continue

    @staticmethod
    def _key(row):
        return (row["check"], row["family"], row["run"], row["set"],
                row["hash"])

    def get(self, check, family, run, set_name, message):
        return self.rows.get((check, family, run, set_name, digest(message)))

    def put(self, check, family, run, set_name, message, reply, seconds):
        row = {"check": check, "family": family, "run": run, "set": set_name,
               "hash": digest(message), "reply": reply, "seconds": seconds}
        with self.lock:
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
            self.rows[self._key(row)] = row
        return row


def digest(text):
    """A short hash of a message, the key of a saved call."""
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")
                          ).hexdigest()[:16]


def load_make_ask():
    """`make_ask` of the note-kind runner, the headless model call of that
    study, loaded from its file."""
    if str(NOTE_KIND) not in sys.path:
        sys.path.append(str(NOTE_KIND))
    spec = importlib.util.spec_from_file_location(
        "presentation_trace_run_methods", NOTE_KIND / "run_methods.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.make_ask


def ask_logged(log, ask, check, family, run, set_name, message):
    """The saved reply to a message, or a fresh one from `ask`, saved. Returns
    `(reply, seconds)`."""
    saved = log.get(check, family, run, set_name, message)
    if saved:
        return saved["reply"], saved["seconds"]
    started = time.perf_counter()
    reply = ask(message)
    seconds = round(time.perf_counter() - started, 1)
    log.put(check, family, run, set_name, message, reply, seconds)
    return reply, seconds


def run_model_check(check, family, run, folder_set, log, ask):
    """One run of `notes` or `whole` on a set:
    `{"flags", "tokens", "seconds", "error"}`. A reply that is not the expected
    form is asked again once; a second bad reply is recorded as the error."""
    message = (build_notes_prompt if check == "notes"
               else build_whole_prompt)(folder_set)
    tokens, seconds, error = 0, 0.0, None
    for _ in range(2):
        try:
            reply, took = ask_logged(log, ask, check, family, run,
                                     folder_set["name"], message)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            return {"flags": {}, "tokens": tokens, "seconds": seconds,
                    "error": "the model call failed: %s" % exc}
        tokens += score.estimate_tokens(message) + score.estimate_tokens(reply)
        seconds += took
        try:
            return {"flags": parse_flags(reply), "tokens": tokens,
                    "seconds": seconds, "error": None}
        except ValueError as exc:
            error = str(exc)
            message += "\n"
    return {"flags": {}, "tokens": tokens, "seconds": seconds, "error": error}


# ------------------------------------------------------ the meaning check


def load_meaning():
    """The `compassapi.meaning` and `cardsourcelib` modules of the plugin."""
    if str(CLI) not in sys.path:
        sys.path.insert(0, str(CLI))
    import cardsourcelib
    from compassapi import meaning
    return meaning, cardsourcelib


def git(repo, *args):
    """The output of a git command run in `repo`; raises on failure."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(
        ["git", "-c", "user.name=Trace", "-c", "user.email=trace@example.test",
         "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
        cwd=str(repo), env=env, capture_output=True, text=True,
        encoding="utf-8", check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return done.stdout.strip()


def set_cards(folder_set):
    """The card list of a set and `{card id: slide number}`: the set's own
    cards, or one card for each slide of a deck."""
    folder = folder_set["folder"]
    record = ".compass/plans/%s.md" % folder_set["name"]
    if (folder / "cards.json").is_file():
        doc = json.loads((folder / "cards.json").read_text(encoding="utf-8"))
        doc["record"] = record
    else:
        doc = build_set.deck_cards(folder_set, record)
    slides = {card["id"]: number
              for number, card in enumerate(doc["cards"], start=1)}
    return doc, slides


def write_card_file(folder_set, repo):
    """A git repository holding the plan as the record and the card file a
    built page keeps beside it. Returns the page path the check takes."""
    meaning, cardsourcelib = load_meaning()
    doc, slides = set_cards(folder_set)
    plans = Path(repo) / ".compass" / "plans"
    plans.mkdir(parents=True, exist_ok=True)
    record = plans / (folder_set["name"] + ".md")
    record.write_text("\n".join(folder_set["plan"]), encoding="utf-8",
                      newline="\n")
    if not (Path(repo) / ".git").exists():
        git(repo, "init", "-q")
        git(repo, "add", doc["record"])
        git(repo, "commit", "-q", "-m", "record")
    stored = {"record": doc["record"], "title": folder_set["name"],
              "round": 1, "commit": git(repo, "rev-parse", "HEAD"),
              "used_ids": [c["id"] for c in doc["cards"]],
              "cards": doc["cards"]}
    (plans / (folder_set["name"] + ".cards.md")).write_text(
        cardsourcelib.render_markdown(stored), encoding="utf-8", newline="\n")
    page = plans / (folder_set["name"] + ".html")
    meaning.find_meaning_file(page).write_text(
        json.dumps({"cards": {}}), encoding="utf-8")
    return page, slides


def normal(text):
    """A text in lower case, without markup, on one line of single spaces."""
    return " ".join(re.sub(r"[*`_]", "", text.lower()).split())


def map_meaning(sentences, folder_set, slides):
    """`({id: problem}, unmapped)` from the check's problem sentences: each
    sentence is tied to the statement of its card that holds the quoted words,
    the one the quote fills most of. A sentence whose quote no statement of
    its card holds is returned in `unmapped` and flags nothing."""
    by_slide = {}
    for statement in folder_set["statements"]:
        by_slide.setdefault(statement["slide"], []).append(statement)
    flags, unmapped = {}, []
    for sentence in sentences:
        found = MEANING_LOSS.match(sentence)
        group = by_slide.get(slides.get(found.group("card"))) if found else None
        if not group:
            continue
        said = normal(found.group("said"))
        fitting = [s for s in group
                   if said and re.search(r"(?<![\w])%s(?![\w])" % re.escape(
                       said), normal(s["text"]))]
        if not fitting:
            unmapped.append(sentence)
            continue
        best = max(fitting, key=lambda s: len(said) / len(normal(s["text"])))
        flags.setdefault(best["id"], sentence)
    return flags, unmapped


def family_runner(family, check, run, set_name, log, tally):
    """The model call of the meaning check for a family, logged. `claude`
    uses the check's own blind call; another family gets the check's system
    prompt in front of the message."""
    meaning, _ = load_meaning()
    ask = None if family == "claude" else load_make_ask()(family)

    def runner(message):
        def call(text):
            if ask is None:
                return meaning.run_claude(text)
            return ask("%s\n\nMESSAGE:\n%s" % (meaning.SYSTEM_PROMPT, text))
        reply, seconds = ask_logged(log, call, check, family, run, set_name,
                                    message)
        tally["tokens"] += score.estimate_tokens(
            meaning.SYSTEM_PROMPT + message) + score.estimate_tokens(reply)
        tally["seconds"] += seconds
        return reply
    return runner


def run_meaning(family, run, folder_set, log, work):
    """One run of the meaning check on a set, on a card file made fresh."""
    meaning, _ = load_meaning()
    import decklib
    repo = Path(work) / "pages" / ("%s-run%d" % (family, run)) \
        / folder_set["name"]
    page, slides = write_card_file(folder_set, repo)
    tally = {"tokens": 0, "seconds": 0.0}
    runner = family_runner(family, "meaning", run, folder_set["name"], log,
                           tally)
    error = None
    try:
        report = meaning.check(page, runner=runner)
    except (OSError, ValueError, KeyError, RuntimeError, decklib.DeckError,
            subprocess.SubprocessError) as exc:
        return {"flags": {}, "tokens": tally["tokens"],
                "seconds": tally["seconds"], "error": str(exc),
                "unmapped": []}
    for problem in report["problems"]:
        if problem.startswith("meaning check could not run"):
            error = problem
    flags, unmapped = map_meaning(report["problems"], folder_set, slides)
    return {"flags": flags, "tokens": tally["tokens"],
            "seconds": tally["seconds"], "error": error,
            "unmapped": unmapped}


# ----------------------------------------------------------------- the runs


def check_work_dir(path):
    """The resolved work folder, refused unless it sits under
    `.compass/tmp/presentation-trace`."""
    resolved = Path(path).resolve()
    parts = resolved.parts
    width = len(SCRATCH_PARTS)
    if not any(parts[i:i + width] == SCRATCH_PARTS
               for i in range(len(parts) - width + 1)):
        raise ValueError(
            "work folder %s is not under %s; runs write only there" % (
                path, "/".join(SCRATCH_PARTS)))
    return resolved


def check_names(names, known, what):
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ValueError("unknown %s %s; known: %s" % (
            what, ", ".join(repr(n) for n in unknown), ", ".join(known)))


def run_job(job, sets, log, asks, work):
    """One run of one check on one set: the job is `(check, family, run, set)`."""
    check, family, run, set_name = job
    folder_set = sets[set_name]
    if check in OVERLAP_CHECKS:
        flags = overlap_flags(folder_set, whole=check == "overlap-whole")
        return {"flags": flags, "tokens": 0, "seconds": 0.0, "error": None}
    if check == "meaning":
        return run_meaning(family, run, folder_set, log, work)
    return run_model_check(check, family, run, folder_set, log, asks[family])


def run_all(sets, checks, families, work, asks, workers=WORKERS):
    """Every run of the named checks on the sets, in parallel. Returns
    `{key: [run -> {set: result}]}` where key is the check, with `/family` for
    a model check, and each result holds its flags, score and cost."""
    log = CallLog(Path(work) / "saved.jsonl")
    jobs = []
    for check in checks:
        for family in ((None,) if check in OVERLAP_CHECKS else families):
            for run in range(1, RUNS + 1):
                for set_name in sets:
                    jobs.append((check, family, run, set_name))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        done = list(pool.map(
            lambda job: run_job(job, sets, log, asks, work), jobs))
    results = {}
    for (check, family, run, set_name), result in zip(jobs, done):
        key = check if family is None else "%s/%s" % (check, family)
        runs = results.setdefault(key, [{} for _ in range(RUNS)])
        result["score"] = score.score_page(sets[set_name]["labels"],
                                           result["flags"])
        runs[run - 1][set_name] = result
    return results


def judge(results, pages):
    """`{key: verdict}`: each check's verdict with its mean tokens a page; a
    check passes only when it ran on every page in `pages`."""
    verdicts = {}
    for key, runs in results.items():
        verdict = score.judge_check(
            [{page: r["score"] for page, r in run.items()} for run in runs],
            pages=pages)
        rows = [{"page": page, "run": n, "tokens": r["tokens"]}
                for n, run in enumerate(runs) for page, r in run.items()]
        verdict["tokens_per_page"] = score.tokens_per_page(rows)
        verdict["errors"] = sum(1 for run in runs for r in run.values()
                                if r.get("error"))
        verdicts[key] = verdict
    return verdicts


def report_text(sets, results, verdicts):
    """A plain report: one block for each check, one row for each run and page."""
    out = []
    for key in sorted(results):
        verdict = verdicts[key]
        out.append("%s: %s  tokens a page %d  errors %d" % (
            key, "PASSES" if verdict["passes"] else "fails",
            round(verdict["tokens_per_page"]), verdict["errors"]))
        for n, run in enumerate(results[key], start=1):
            for page in sets:
                if page not in run:
                    continue
                s = run[page]["score"]
                out.append(
                    "  run %d %-8s caught %d/%d  missed %s  false alarms %d "
                    "%s  unnamed %d  seconds %.0f" % (
                        n, page, len(s["caught"]), len(s["required"]),
                        ",".join(s["missed"]) or "-", len(s["false_alarms"]),
                        ",".join(s["false_alarms"]) or "-", len(s["unnamed"]),
                        run[page]["seconds"]))
        out.append("")
    answer = score.pick_answer(verdicts)
    out.append("answer: %s" % answer["text"])
    return "\n".join(out) + "\n"


def load_sets(folder, names=None):
    """`{name: set}` for the named set folders, or every folder holding labels."""
    folder = Path(folder)
    found = sorted(p for p in folder.iterdir()
                   if (p / "labels.tsv").is_file())
    if names:
        check_names(names, [p.name for p in found], "set")
        found = [p for p in found if p.name in names]
    return {p.name: build_set.load_set(p) for p in found}


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--methods", default="overlap,notes,whole")
    parser.add_argument("--families", default=",".join(FAMILIES))
    parser.add_argument("--sets", help="comma list of set folder names")
    parser.add_argument("--sets-dir", default=str(DEFAULT_SETS))
    parser.add_argument("--work", default=str(DEFAULT_WORK))
    parser.add_argument("--workers", type=int, default=WORKERS)
    args = parser.parse_args(argv)
    checks = [m.strip() for m in args.methods.split(",") if m.strip()]
    families = [f.strip() for f in args.families.split(",") if f.strip()]
    check_names(checks, CHECKS, "method")
    check_names(families, FAMILIES, "family")
    work = check_work_dir(args.work)
    work.mkdir(parents=True, exist_ok=True)
    sets = load_sets(args.sets_dir, args.sets.split(",") if args.sets else None)
    if not sets:
        raise ValueError("no set folder with labels.tsv in %s" % args.sets_dir)
    make_ask = load_make_ask()
    needs_model = any(c in MODEL_CHECKS for c in checks)
    asks = {f: make_ask(f) for f in families} if needs_model else {}
    results = run_all(sets, checks, families, work, asks, args.workers)
    verdicts = judge(results, list(sets))
    (work / "results.json").write_text(
        json.dumps({"results": results, "verdicts": verdicts}, indent=1),
        encoding="utf-8")
    text = report_text(sets, results, verdicts)
    (work / "report.txt").write_text(text, encoding="utf-8")
    print(text)
    print("written to %s" % work)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, KeyError, RuntimeError, OSError,
            subprocess.SubprocessError, build_set.SetError) as error:
        sys.exit("error: %s" % error)
