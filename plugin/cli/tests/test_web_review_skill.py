"""Tests for the `web-review` skill and its pointer in the guide: the text that
steers an agent while it makes a review page from a record, sends it, answers a
send as Compass, reports its work, revises the page and leads the human through
the changes.

A skill is text, so the tests hold it to what can be checked without a model:

- every `compass ...` command the skill writes is parsed out of its code spans
  and fences and run against the real launcher in an empty directory, where a
  well-formed call gets past argument parsing and a malformed one prints the
  usage text; the flags it uses must sit together on one usage line;
- the file shapes it names (the progress states, the tour steps, the finding
  card parts, the card parts) are compared with `reviewlib` and `decklib`;
- the order of duties is read from the offsets of the calls in the text;
- what the human ruled out for a page may appear in the skill only as a
  prohibition.

Adversarial themes: a command or flag that does not exist, a call with too few
operands, a progress state `compass review` refuses, a tour example the notes
layer rejects, `--progress working` placed after the work it announces, a
revision that builds with `--since` before the card list is read back, a page
built before its record is committed, a review that lists only one of the two
files, a rule that appears only as a negation of itself, a prohibition the
skill states as an instruction, home paths and private names, a research-run
citation a reader of the skill cannot follow, and a skill past the size its
neighbours keep.

Cases are rows: each test below is one behaviour of the skill and its
`subTest` rows are the individual rules.
"""

import functools
import getpass
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from collections import namedtuple
from unittest import mock
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import decklib  # noqa: E402
import reviewlib  # noqa: E402
import vaultlib  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
SKILLS = REPO / "plugin" / "skills"
SKILL = SKILLS / "web-review" / "SKILL.md"
GUIDE = SKILLS / "guide" / "SKILL.md"
COMPASS = REPO / "plugin" / "cli" / "compass"

# Neighbouring workflow skills run from about 4,400 bytes (annotate) to over
# 23,000 bytes (setup). The ceiling keeps this skill within the middle of that
# range; the floor is what the duties listed in the tests below need to be
# written down.
MIN_BYTES = 2500
MAX_BYTES = 13000
MAX_DESCRIPTION = 1024

# Commands whose usage text `--help` prints without running anything.
USAGE_COMMANDS = ("review", "deck", "icons")
# `compass review` flags that make a run a mode of its own (not a send).
REVIEW_MODES = {"--status", "--wait", "--cancel", "--close", "--reply", "--progress",
                "--tour", "--propose-move", "--install", "--editor"}
# Runs that write outside the project when given real arguments.
NEVER_RUN = {"--install", "--editor"}
NUMBER_FLAGS = ("--step", "--of", "--timeout")

Invocation = namedtuple("Invocation", "offset raw command tokens")

CALL = re.compile(r"""(?<![\w:.-])compass["']?[ \t]+(?=[a-z])""")
CUT = re.compile(r"\s(?:&&|&|\|\||\||;|>>?|2>|#)(?:\s|$)")
FENCE = re.compile(r"(?ms)^[ \t]*```[^\n]*\n.*?^[ \t]*```[ \t]*$")
SPAN = re.compile(r"`([^`\n]+)`")
PLACEHOLDER = re.compile(r"<([^<>]*)>")
PROGRESS_STATE = re.compile(r"--progress\s+(?:<[^<>]*>|\S+)\s+<?([\w|]+)>?")
NEGATION = re.compile(
    r"\b(?:do not|don't|must not|mustn't|never|no|none|nothing|avoid\w*|forbid\w*|refus\w*|"
    r"reject\w*|fails?)\b")
NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four"}


# ------------------------------------------------------------------ reading


def read_text(path):
    if not path.is_file():
        raise AssertionError(f"the file is missing: {path}")
    return path.read_text(encoding="utf-8")


def count_bytes(text):
    return len(text.encode("utf-8"))


def split_frontmatter(text):
    """The `key: value` fields between the opening and closing `---` lines."""
    found = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if found is None:
        raise AssertionError("the skill has no frontmatter block")
    fields = {}
    last = None
    for line in found.group(1).splitlines():
        if line[:1] in (" ", "\t") and last is not None:
            fields[last] += " " + line.strip()
            continue
        key = re.match(r"([A-Za-z_][\w-]*):\s*(.*)$", line)
        if key:
            last = key.group(1)
            fields[last] = key.group(2).strip()
    return fields


def strip_quotes(value):
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def read_tools(value):
    inner = value.strip().lstrip("[").rstrip("]")
    return [tool.strip() for tool in inner.split(",") if tool.strip()]


def split_units(text):
    """Lowercase sentences and list lines of `text` with markup removed."""
    units = []
    for line in text.replace("*", "").replace("`", "").splitlines():
        line = re.sub(r"\s+", " ", line).strip().lower()
        if line:
            units.extend(part for part in re.split(r"(?<=[.!?])\s+", line) if part)
    return units


def has_unit(units, *patterns, span=2):
    """Whether `span` consecutive units together match every pattern."""
    for start in range(len(units)):
        joined = " ".join(units[start:start + span])
        if all(re.search(pattern, joined) for pattern in patterns):
            return True
    return False


def first_offset(text, pattern):
    found = re.search(pattern, text, re.I)
    return None if found is None else found.start()


# -------------------------------------------------------------- invocations


def split_arguments(rest):
    """Tokens of the text after the command word, with placeholders replaced
    by a token that names no file, optional brackets removed and the value of
    a numeric flag made a number."""
    rest = PLACEHOLDER.sub(
        lambda found: (found.group(1).split("|")[0].strip().replace(" ", "-") or "x"), rest)
    rest = rest.replace("[", " ").replace("]", " ")
    try:
        tokens = shlex.split(rest)
    except ValueError:
        tokens = rest.split()
    tokens = [token for token in tokens if token not in ("...", "\u2026")]
    for index, token in enumerate(tokens[:-1]):
        if token in NUMBER_FLAGS and not re.fullmatch(r"\d+(?:\.\d+)?", tokens[index + 1]):
            tokens[index + 1] = "1"
    return tokens


def find_calls(context, base):
    found = []
    for match in CALL.finditer(context):
        line_end = context.find("\n", match.end())
        rest = context[match.end(): len(context) if line_end < 0 else line_end]
        cut = CUT.search(rest)
        if cut:
            rest = rest[:cut.start()]
        word = re.match(r"[a-z][a-z-]*", rest)
        if word is None:
            continue
        found.append(Invocation(base + match.end(), rest.strip(), word.group(0),
                                split_arguments(rest[word.end():])))
    return found


def find_invocations(text):
    """Every `compass <command> ...` the text writes inside a code span or a
    fenced block, in text order."""
    found = []
    masked = list(text)
    for fence in FENCE.finditer(text):
        body = fence.group(0)
        continued = body.replace("\\\n", "  ")
        found.extend(find_calls(continued, fence.start()))
        for index in range(fence.start(), fence.end()):
            if masked[index] != "\n":
                masked[index] = " "
    for span in SPAN.finditer("".join(masked)):
        found.extend(find_calls(span.group(1), span.start(1)))
    return sorted(found, key=lambda call: call.offset)


def flags_of(call):
    return [token for token in call.tokens if token.startswith("--")]


def states_of(call):
    found = PROGRESS_STATE.search(call.raw)
    return set(found.group(1).split("|")) if found else set()


def file_operands(call):
    operands = []
    skip = False
    for token in call.tokens:
        if skip:
            skip = False
        elif token in ("--title", "--why", "--timeout"):
            skip = True
        elif not token.startswith("--"):
            operands.append(token)
    return operands


def is_send(call):
    return call.command == "review" and not set(flags_of(call)) & REVIEW_MODES


def build_since(call):
    return call.command == "deck" and call.tokens[:1] == ["build"] and "--since" in call.tokens


def calls_matching(calls, predicate):
    return [call for call in calls if predicate(call)]


# ------------------------------------------------------------ the real CLI


def run_compass(args, cwd):
    dropped = ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PROJECT_DIR")
    env = {key: value for key, value in os.environ.items() if key not in dropped}
    env["PYTHONUTF8"] = "1"
    done = subprocess.run(
        [sys.executable, str(COMPASS), *args], cwd=str(cwd), env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=60)
    return done.returncode, done.stdout + "\n" + done.stderr


@functools.lru_cache(maxsize=None)
def read_usage(command, cwd):
    code, output = run_compass([command, "--help"], cwd)
    return output if code == 0 else ""


@functools.lru_cache(maxsize=None)
def list_commands(cwd):
    _, output = run_compass(["--help"], cwd)
    return set(re.findall(r"(?m)^    ([a-z][a-z-]*)\s", output))


def find_problems(call, cwd):
    """What is wrong with one call: an unknown command, subcommand or flag, a
    flag set no usage line holds together, or arguments the launcher's own
    parser refuses."""
    problems = []
    cwd = str(cwd)
    if call.command not in list_commands(cwd):
        return [f"compass has no command {call.command!r}"]
    if call.command not in USAGE_COMMANDS:
        return problems
    usage = read_usage(call.command, cwd)
    if not usage:
        return [f"compass {call.command} --help printed no usage"]
    flags = flags_of(call)
    if call.command != "review" and call.tokens and not call.tokens[0].startswith("--"):
        sub = re.escape(call.tokens[0])
        if not re.search(rf"(?m)(?:compass {call.command} |^\s+){sub}\b", usage):
            problems.append(f"compass {call.command} has no subcommand {call.tokens[0]!r}")
    if flags and not any(all(flag in line for flag in flags) for line in usage.splitlines()):
        problems.append(f"no usage line of compass {call.command} holds {' '.join(flags)}")
    operands = call.tokens if call.command == "review" else call.tokens[1:]
    carries_value = any(not token.startswith("--") for token in operands)
    if problems or not carries_value or set(flags) & NEVER_RUN:
        return problems
    code, output = run_compass([call.command, *call.tokens], cwd)
    if call.command == "deck":
        if "cannot read" not in output:
            problems.append(f"compass deck {' '.join(call.tokens)} was not taken as a well-formed call: "
                            f"{output.strip()[:120]}")
    elif call.command == "review" and ("usage:" in output or "unknown flag" in output):
        problems.append(f"compass review {' '.join(call.tokens)} was refused: {output.strip()[:120]}")
    return problems


def make_empty_directory():
    """A directory with no `.compass` above it, so a call that gets past
    argument parsing stops at the missing vault."""
    holder = tempfile.TemporaryDirectory()
    root = Path(holder.name).resolve()
    try:
        vaultlib.find_vault_root(root, honor_env=False)
    except FileNotFoundError:
        return holder, root
    holder.cleanup()
    raise unittest.SkipTest("the temporary directory sits inside a Compass vault")


# -------------------------------------------------------------------- tests


class WebReviewSkillTest(unittest.TestCase):
    def setUp(self):
        self.text = read_text(SKILL)
        self.units = split_units(self.text)
        self.calls = find_invocations(self.text)
        holder, self.empty = make_empty_directory()
        self.addCleanup(holder.cleanup)
        self.addCleanup(read_usage.cache_clear)
        self.addCleanup(list_commands.cache_clear)

    def check_rows(self, rows):
        for name, patterns in rows:
            with self.subTest(rule=name):
                self.assertTrue(has_unit(self.units, *patterns), f"the skill never states: {name}")

    def test_frontmatter_carries_the_fields_other_skills_have(self):
        """Adversarial where: a skill whose name differs from its folder is not
        found by `/compass:web-review`, one without `allowed-tools` naming Bash
        cannot run any `compass` call it teaches, and an `argument-hint` that is
        missing leaves the record argument undocumented."""
        fields = split_frontmatter(self.text)
        self.assertEqual(strip_quotes(fields.get("name", "")), "web-review", "name differs from the folder")
        description = strip_quotes(fields.get("description", ""))
        self.assertGreaterEqual(len(description), 40, "description names no trigger")
        self.assertLessEqual(len(description), MAX_DESCRIPTION, "description too long")
        self.assertGreaterEqual(len(strip_quotes(fields.get("when_to_use", ""))), 20, "no when_to_use")
        self.assertRegex(strip_quotes(fields.get("version", "")), r"^\d+\.\d+\.\d+$", "version is not x.y.z")
        self.assertTrue(strip_quotes(fields.get("argument-hint", "")).strip(), "no argument-hint")
        tools = read_tools(fields.get("allowed-tools", ""))
        known = set()
        for other in SKILLS.glob("*/SKILL.md"):
            if other != SKILL:
                known.update(read_tools(split_frontmatter(read_text(other)).get("allowed-tools", "")))
        for needed in ("Bash", "Read"):
            self.assertIn(needed, tools, f"{needed} is not an allowed tool")
        self.assertTrue({"Write", "Edit"} & set(tools), "no tool to write the record")
        self.assertLessEqual(set(tools), known, "a tool no other skill allows")

    def test_skill_is_no_stub_and_no_larger_than_its_neighbours(self):
        """Adversarial where: a skill of a few lines cannot hold the duties
        below, and one larger than every neighbouring workflow skill costs every
        session that loads it."""
        self.assertGreaterEqual(count_bytes(self.text), MIN_BYTES, "the skill is a stub")
        self.assertLessEqual(count_bytes(self.text), MAX_BYTES, "larger than its neighbours")

    def test_every_compass_call_exists_and_is_well_formed(self):
        """Adversarial where: a skill that names a flag or subcommand the CLI
        lacks, or a call with too few operands, sends an agent into a usage
        error; the checker must itself refuse invented forms and accept the
        review calls the shipped skills already make, or every row below would
        pass without proving anything."""
        invented = [
            "`compass review --frobnicate`",
            "`compass review --reply <id> <note>`",
            "`compass deck frobnicate page.html`",
            "`compass deck build <cards.json> --until <commit>`",
            "`compass nosuchcommand x`",
        ]
        for text in invented:
            with self.subTest(invented=text):
                calls = find_invocations(text)
                self.assertEqual(len(calls), 1)
                self.assertTrue(find_problems(calls[0], self.empty), "the checker accepted it")
        shipped = []
        for name in ("research", "spec", "plan"):
            shipped.extend(find_invocations(read_text(SKILLS / name / "SKILL.md")))
        shipped = [call for call in shipped if call.command in USAGE_COMMANDS]
        self.assertTrue(shipped, "no review call found in the shipped skills")
        for call in shipped:
            with self.subTest(shipped=call.raw):
                self.assertEqual(find_problems(call, self.empty), [])
        self.assertTrue(self.calls, "the skill names no compass command")
        for call in self.calls:
            with self.subTest(call=call.raw):
                self.assertEqual(find_problems(call, self.empty), [])

    def test_skill_gives_a_call_for_every_duty(self):
        """Adversarial where: a skill that describes sending, answering,
        reporting, revising and touring but never writes the call for one of
        them leaves the agent to guess it, and a progress state outside
        `reviewlib.PROGRESS_STATES` is refused at the first use."""
        rows = (
            ("send the record and its page in one review",
             lambda c: is_send(c) and len(file_operands(c)) >= 2 and "--title" in c.tokens),
            ("wait for the next send", lambda c: "--wait" in c.tokens),
            ("reply in a note", lambda c: "--reply" in c.tokens),
            ("report progress working",
             lambda c: "--progress" in c.tokens and "working" in states_of(c)),
            ("report progress done",
             lambda c: "--progress" in c.tokens and "done" in states_of(c)),
            ("count the steps of long work",
             lambda c: "--progress" in c.tokens and "--step" in c.tokens and "--of" in c.tokens),
            ("store the tour", lambda c: "--tour" in c.tokens),
            ("propose a move", lambda c: "--propose-move" in c.tokens),
            ("build the page", lambda c: c.command == "deck" and c.tokens[:1] == ["build"]),
            ("build the page against the last review", build_since),
            ("read the card list back", lambda c: c.command == "deck" and c.tokens[:1] == ["cards"]),
            ("check the page", lambda c: c.command == "deck" and c.tokens[:1] == ["check"]),
        )
        for name, predicate in rows:
            with self.subTest(duty=name):
                self.assertTrue(calls_matching(self.calls, predicate), f"no call for: {name}")
        for call in calls_matching(self.calls, lambda c: "--progress" in c.tokens):
            with self.subTest(progress=call.raw):
                self.assertTrue(states_of(call), "no state named")
                self.assertLessEqual(states_of(call), set(reviewlib.PROGRESS_STATES))

    def test_round_runs_in_the_order_the_page_shows_it(self):
        """Adversarial where: `--progress working` written after the replies or
        the revision announces work that has already happened; `deck build
        --since` before `deck cards` rebuilds without the ids the notes sit on;
        a tour stored before the page is rebuilt describes changes that are not
        there yet; `--progress done` before the tour tells the human to review
        while the tour is still unwritten; a record revised after the card list
        is read back leaves the page and its record apart."""
        def offset(predicate):
            found = calls_matching(self.calls, predicate)
            return found[0].offset if found else None

        working = offset(lambda c: "--progress" in c.tokens and "working" in states_of(c))
        done = offset(lambda c: "--progress" in c.tokens and "done" in states_of(c))
        reply = offset(lambda c: "--reply" in c.tokens)
        cards = offset(lambda c: c.command == "deck" and c.tokens[:1] == ["cards"])
        since = offset(build_since)
        tour = offset(lambda c: "--tour" in c.tokens)
        revised = first_offset(
            self.text, r"revis\w*[^.\n]{0,60}\brecord|\brecord[^.\n]{0,60}revis\w*")
        pairs = (
            ("progress working before the first reply", working, reply),
            ("progress working before the card list is read back", working, cards),
            ("the record is revised before the card list is read back", revised, cards),
            ("the card list is read back before the page is rebuilt", cards, since),
            ("the page is rebuilt before the tour is stored", since, tour),
            ("the tour is stored before progress done", tour, done),
        )
        for name, earlier, later in pairs:
            with self.subTest(order=name):
                self.assertIsNotNone(earlier, f"missing: {name}")
                self.assertIsNotNone(later, f"missing: {name}")
                self.assertLess(earlier, later)
        self.check_rows((
            ("progress working at the start of each round",
             (r"--progress working|progress[^.]{0,20}working", r"start", r"(?:each|every) (?:round|send)")),
        ))

    def test_page_is_made_record_first_in_one_commit_and_one_review(self):
        """Adversarial where: a page built before its record is committed cites
        lines that later edits move; a page and record sent as two reviews or
        committed apart leave the human judging a page whose record he never
        saw."""
        built = calls_matching(self.calls, lambda c: c.command == "deck" and c.tokens[:1] == ["build"])
        sends = calls_matching(self.calls, is_send)
        self.assertTrue(built and sends)
        commit = first_offset(self.text, r"\bcommit")
        self.assertIsNotNone(commit, "the skill never says to commit")
        self.assertLess(commit, built[0].offset, "the page is built before any commit is named")
        self.assertLess(built[0].offset, sends[0].offset, "the review is sent before the page is built")
        self.check_rows((
            ("the record is written and committed first", (r"\brecord\b", r"\bfirst\b", r"commit")),
            ("record and page go in one commit", (r"one commit", r"record", r"page")),
            ("one review holds both", (r"one review", r"(?:both|record and (?:its )?page)")),
        ))

    def test_page_rules_match_what_the_builder_and_checker_enforce(self):
        """Adversarial where: a card rule the skill omits (a picture that is the
        card's own content, its kind following the card's shape, a source beside
        a picture on a claim, a text label on icons, the three finding parts,
        ideas last, no plain table, a read of the page against its record) is a
        card the checker or the human sends back; the finding parts and the card
        parts are compared with `decklib`, not with strings typed here."""
        self.check_rows((
            ("one card per point", (r"one card (?:per|for each|for every) point",)),
            ("a card opens with its plain sentence", (r"open\w*", r"plain sentence")),
            ("a picture shows the card's own content, never decoration",
             (r"picture", r"\bown\b|that card'?s? (?:structure|content|numbers)")),
            ("steps are drawn as a flow", (r"steps?\b[^.]{0,30}\bflow",)),
            ("parts are drawn as a grid", (r"parts?\b[^.]{0,30}\bgrid",)),
            ("options are drawn side by side", (r"options?\b[^.]{0,40}side by side",)),
            ("a picture on a claim sits with its source", (r"picture", r"claim", r"source")),
            ("icons carry a text label", (r"icons?", r"label")),
            ("no plain table", (r"plain table",)),
            ("ideas come last", (r"\bideas?\b", r"\blast\b")),
            ("a shorthand pass on the warnings deck check prints", (r"shorthand", r"deck check|warning")),
            ("an overview card says what the page shows", (r"overview", r"card")),
            ("the page shows only what its record holds", (r"\bpage\b", r"\bonly\b", r"\brecord\b")),
            ("the agent reads the page against its record",
             (r"\bread\b|\bcompare|\bcheck", r"\bpage\b", r"against", r"\brecord\b")),
        ))
        lowered = self.text.lower()
        for key, shown in decklib.FINDING_PARTS:
            with self.subTest(finding_part=key):
                self.assertIn(key, lowered, f"the finding part {shown!r} is not named")
        for part in ("overview", "finding", "idea"):
            with self.subTest(card_part=part):
                self.assertIn(part, decklib.PARTS)
                self.assertRegex(self.text, rf"[`\"']{part}[`\"']")
        for key in ("record", "cards", "part", "headline", "picture", "id"):
            with self.subTest(card_list_key=key):
                self.assertRegex(self.text, rf"[`\"']{key}[`\"']", f"the card list key {key!r} is not named")

    def test_replies_answer_as_compass_one_per_open_note(self):
        """Adversarial where: a reply signed with the model's name instead of
        the product's, one reply for several notes, new ideas applied silently
        instead of proposed in the note, a note moved to another card without
        the human's say, a decision marked on a card that never reaches the
        record, and a note the page cannot place left without a proposal."""
        self.check_rows((
            ("replies are made as Compass", (r"\bcompass\b", r"repl(?:y|ies)|answer")),
            ("one reply in each open note", (r"repl(?:y|ies)", r"(?:each|every) (?:open )?note")),
            ("ideas that follow from the notes are proposed in the note",
             (r"\bideas?\b", r"propos\w+", r"\bnotes?\b")),
            ("nothing moves unasked", (r"propose-move", r"ask|accept|unless|until|confirm")),
            ("a note the page cannot place gets a proposed card",
             (r"(?:cannot|can't|can not|unable to|no longer|not)\b[^.]{0,30}\bplace\w*|unplaced|no card",
              r"propose-move|propos\w+")),
            ("a decision marked on a card goes into the record",
             (r"decisions from the review",)),
        ))
        for call in calls_matching(self.calls, lambda c: "--reply" in c.tokens):
            with self.subTest(reply=call.raw):
                self.assertNotRegex(call.raw, r"(?i)claude|anthropic|\bgpt\b|\bas an ai\b")

    def test_ids_stay_the_same_through_a_revision(self):
        """Adversarial where: a revision that rebuilds from a fresh card list
        gives every card a new id, so every note on the page loses its card; the
        skill must say the ids are kept and tie that to reading the list back
        with `deck cards`."""
        read_back = calls_matching(
            self.calls, lambda c: c.command == "deck" and c.tokens[:1] == ["cards"])
        self.assertTrue(read_back)
        lines = self.text.splitlines()
        for call in read_back:
            number = self.text.count("\n", 0, call.offset)
            window = " ".join(lines[max(0, number - 2): number + 3]).lower()
            with self.subTest(line=number + 1):
                self.assertRegex(window, r"\bids?\b")
                self.assertRegex(window, r"keep|kept|same|reuse|carr(?:y|ies)|stay|unchanged|preserv")

    def test_tour_has_one_short_step_per_change_and_leads_with_what_others_build_on(self):
        """Adversarial where: a tour step of three sentences is refused whole by
        `compass review --tour`; a tour in the wrong order puts a change before
        the change it rests on; a tour not stored inside the notes leaves the
        step and the note it answers apart; a tour made once for the whole life
        of a page instead of once for each send."""
        limit = reviewlib.TOUR_STEP_SENTENCES
        word = NUMBER_WORDS[limit]
        self.check_rows((
            ("one step for each change",
             (r"one step (?:per|for each|for every) change|(?:each|every) change (?:gets|has|is) (?:one|a|its own) step",)),
            (f"a step is at most {limit} sentences",
             (rf"(?:one or {word}|up to {word}|at most {word}|no more than {word}|{word} or fewer|{limit} or fewer) sentences?",)),
            ("a step says what changed and why", (r"step", r"what changed", r"why")),
            ("changes others build on come first", (r"build on|depend on|rest on", r"\bfirst\b")),
            ("a step's text also goes into its note as a message", (r"\bstep", r"\bnote\b", r"message")),
            ("the tour is made once for each send", (r"\btour\b", r"(?:each|every|per) (?:send|round)|once for each")),
        ))
        for key in ("note", "text"):
            with self.subTest(step_key=key):
                self.assertRegex(self.text, rf"[`\"']{key}[`\"']", f"the tour step key {key!r} is not named")

    def test_tour_examples_are_accepted_by_review(self):
        """Adversarial where: a tour example whose steps `reviewlib.set_tour`
        refuses (an unknown note, an empty text, a third sentence) teaches the
        agent a file the review layer then rejects whole; every JSON block that
        shows tour steps is stored into a stand-in review."""
        examples = []
        for fence in FENCE.finditer(self.text):
            body = re.sub(r"\A[ \t]*```[^\n]*\n|\n[ \t]*```[ \t]*\Z", "", fence.group(0))
            try:
                data = json.loads(body)
            except ValueError:
                continue
            if isinstance(data, list) and data and all(isinstance(s, dict) and "text" in s and ("note" in s or "card" in s)
                                                       for s in data):
                examples.append(data)
        self.assertTrue(examples, "the skill shows no tour example")
        for number, steps in enumerate(examples, 1):
            with self.subTest(example=number), tempfile.TemporaryDirectory() as folder, mock.patch.object(
                    reviewlib, "page_cards", lambda _path, held={s["card"] for s in steps if "card" in s}: {0: held}):
                request = Path(folder) / "r1.request.json"
                notes = [{"id": step["note"], "kind": "comment",
                          "anchor": {"card_id": "c", "card": "Card", "quote": "words"},
                          "resolved": False, "deleted": False,
                          "messages": [{"author": "human", "at": "2026-01-01T10:00:00+00:00",
                                        "text": "a note"}]} for step in steps if "note" in step]
                (Path(folder) / "r1.notes.0.json").write_text(json.dumps(
                    {"id": "r1", "index": 0, "file": "a.md", "notes": notes, "draft": "",
                     "status": None, "tour": []}), encoding="utf-8")
                reviewlib.set_tour(request, steps)
                stored = json.loads((Path(folder) / "r1.notes.0.json").read_text(encoding="utf-8"))
                self.assertEqual([(s.get("note"), s.get("card")) for s in stored["tour"]],
                                 [(s.get("note"), s.get("card")) for s in steps])

    def test_things_the_human_ruled_out_appear_only_as_prohibitions(self):
        """Adversarial where: a skill sentence that tells the agent to add a
        tour button, queue sends, ship a card with no picture, use a decorative
        picture, a plain table of text rows or a white page is an instruction to
        build what the human ruled out; every sentence that names one must carry
        a prohibition beyond the words that name it (or sit right after a
        sentence that does)."""
        forbidden = (
            ("a tour button", r"tour button"),
            ("a queue for sends", r"\bqueue"),
            ("a card without a picture",
             r"cards? (?:without|with no|lacking) (?:a |its own )?(?:picture|image)|text[- ]only cards?"),
            ("a decorative picture", r"decorat\w*"),
            ("a plain table of text rows", r"plain table|table of text|text rows?"),
            ("a white page", r"white (?:page|background|slide)"),
        )
        for name, pattern in forbidden:
            with self.subTest(forbidden=name):
                for index, unit in enumerate(self.units):
                    if re.search(pattern, unit):
                        context = (self.units[index - 1] + " " if index else "") + unit
                        remainder = re.sub(pattern, " ", context)
                        self.assertRegex(remainder, NEGATION, f"{name} is not stated as a prohibition: {unit!r}")

    def test_text_has_no_dashes_private_data_or_project_residue(self):
        """Adversarial where: an em or en dash, a home path or the name of the
        machine's user, a citation of a research run, a decision id or an issue
        number from this repository, or wording that dates the text to a
        conversation or a plan reaches every user who installs the skill."""
        for name, code in (("em dash", 0x2014), ("en dash", 0x2013)):
            with self.subTest(character=name):
                self.assertNotIn(chr(code), self.text)
        with self.subTest(check="local path"):
            self.assertIsNone(decklib.LOCAL_PATH.search(self.text))
        lowered = self.text.lower()
        for private in {getpass.getuser(), Path.home().name}:
            if len(private) >= 3:
                with self.subTest(check="user name"):
                    self.assertNotIn(private.lower(), lowered)
        residue = (
            r"as we discussed", r"\bfor now\b", r"\bcurrently\b", r"\btier[- ]?\d", r"\bphase \d",
            r"\bfirst pass\b", r"to begin with", r"renamed from", r"previously called",
            r"despite the name", r"to avoid confusion", r"\b(?:axis|gap) \w+ f\d+",
            r"\bd-\d{2}\b", r"\bissue \d+\b",
        )
        for pattern in residue:
            with self.subTest(residue=pattern):
                self.assertIsNone(re.search(pattern, lowered))

    def test_guide_lists_the_skill(self):
        """Adversarial where: a skill the guide never names is one the human is
        never pointed to when they ask what Compass can do."""
        self.assertIn("/compass:web-review", read_text(GUIDE))
