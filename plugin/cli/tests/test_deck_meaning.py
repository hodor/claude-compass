"""Tests for the meaning check (`compassapi.meaning`, `compass deck check --meaning`).

Adversarial themes: one planted mistake for each of the four kinds of lost
meaning, each of which must fail and name its card and its kind; a number
that is only a prefix of the record's number (5 against 50); a card left
alone that must pass; a cache that must reuse an unedited card and compare an
edited one again; a model that fails, answers in the wrong form or leaves a
card out, none of which may pass a card; a card with no cited lines, or lines
past the end of the record, which is never passed as compared; lines that a
later edit of the record must not move; and the exact blind command line.

No test starts a model: the model call is a function the tests replace, and
the command-line test replaces `subprocess.run`.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import cardsourcelib
import decklib
from commands import deck
from compassapi import meaning

REAL_RUN_CLAUDE = meaning.run_claude
LAUNCHER = Path(__file__).resolve().parent.parent / "compass"
RECORD = ".compass/plans/rec.md"
RECORD_TEXT = (
    "# Upload study\n"
    "The importer retries a failed upload up to 3 times, but only when the "
    "file is under 50 MB.\n"
    "It never deletes the source file before the upload is confirmed.\n"
    "The nightly job starts at 02:00 and takes about 40 minutes.\n"
    "Retries wait 10 seconds between tries.\n")


def run_git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    out = subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.test",
         "-c", "commit.gpgsign=false", *args], cwd=str(root), env=env,
        capture_output=True, text=True, encoding="utf-8", check=True)
    return out.stdout.strip()


class Repo:
    def __init__(self, root):
        self.root = root
        self.page = root / ".compass" / "plans" / "rec.html"
        self.card_file = root / ".compass" / "plans" / "rec.cards.md"
        self.commit = run_git(root, "rev-parse", "HEAD")

    def write_cards(self, cards):
        stored = {"record": RECORD, "title": "rec", "round": 1,
                  "commit": self.commit, "used_ids": [c["id"] for c in cards],
                  "cards": cards}
        self.card_file.write_text(cardsourcelib.render_markdown(stored),
                                  encoding="utf-8", newline="\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / ".compass" / "plans").mkdir(parents=True)
    run_git(root, "init", "-q")
    (root / RECORD).write_text(RECORD_TEXT, encoding="utf-8", newline="\n")
    run_git(root, "add", RECORD)
    run_git(root, "commit", "-q", "-m", "record")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.setattr(meaning, "run_claude", _no_model)
    return Repo(root)


def _no_model(message):
    raise AssertionError("a test reached the real model")


def make_card(card_id, text, lines, picture=None):
    item = {"id": card_id, "part": "finding", "headline": "A plain headline.",
            "text": [text], "lines": lines, "sources": []}
    if picture:
        item["picture"] = picture
    return item


class Model:
    """A stand-in for the model: reports the losses it is told about, per
    card id, says each unmatched number of a card is supported when it is in
    `supported` (or `"all"`), and records every message it receives."""

    def __init__(self, losses=None, supported=()):
        self.losses = losses or {}
        self.supported = supported
        self.messages = []

    def __call__(self, message):
        self.messages.append(message)
        cards = json.loads(message)["cards"]
        return json.dumps({"cards": [
            {"id": c["id"], "losses": self.losses.get(c["id"], []),
             "numbers": [{"number": u["number"],
                          "supported": self.supported == "all"
                          or u["number"] in self.supported}
                         for u in c["unmatched_numbers"]]}
            for c in cards]})

    def ids_asked(self):
        return [[c["id"] for c in json.loads(m)["cards"]]
                for m in self.messages]

    def read_sent_card(self, index=0, card=0):
        return json.loads(self.messages[index])["cards"][card]


def make_loss(kind, said="the card words", record="the record words",
              record_line=None):
    loss = {"kind": kind, "card_words": said, "record_words": record}
    if record_line is not None:
        loss["record_line"] = record_line
    return loss


def run(repo, cards, runner):
    repo.write_cards(cards)
    return meaning.check(repo.page, runner=runner)


# ----- the four kinds, one planted pair each

def test_four_planted_pairs_give_four_failures_naming_card_and_kind(repo):
    cards = [
        make_card("c-drop", "The importer retries a failed upload up to 3 "
                       "times.", "2"),
        make_card("c-neg", "It deletes the source file before the upload is "
                      "confirmed.", "3"),
        make_card("c-num", "The importer retries up to 5 times, but only when "
                      "the file is under 50 MB.", "2"),
        make_card("c-claim", "The importer also emails the team after each "
                        "failure.", "2"),
    ]
    model = Model({
        "c-drop": [make_loss("dropped_condition", "up to 3 times",
                        "but only when the file is under 50 MB")],
        "c-neg": [make_loss("inverted_negation", "deletes", "never deletes")],
        "c-claim": [make_loss("unsupported_claim", "emails the team", "")],
    })
    report = run(repo, cards, model)
    problems = report["problems"]
    assert len(problems) == 4, problems
    expected = {"c-drop": "dropped condition", "c-neg": "inverted negation",
                "c-num": "changed number", "c-claim": "unsupported claim"}
    for card_id, kind in expected.items():
        mine = [p for p in problems if "card %s:" % card_id in p]
        assert len(mine) == 1 and kind in mine[0], (card_id, problems)
    assert "never deletes" in [p for p in problems if "c-neg" in p][0]


def test_an_unchanged_card_passes(repo):
    cards = [make_card("c-ok", "The importer retries a failed upload up to 3 "
                          "times, but only when the file is under 50 MB.",
                  "2")]
    report = run(repo, cards, Model())
    assert report["problems"] == []
    assert report["compared"] == 1


# ----- the counted layer

def test_a_changed_number_fails_when_the_model_reports_nothing(repo):
    cards = [make_card("c-num", "Retries wait 12 seconds between tries.", "5")]
    report = run(repo, cards, Model())
    assert len(report["problems"]) == 1
    assert "c-num" in report["problems"][0]
    assert "changed number" in report["problems"][0]
    assert "12" in report["problems"][0]


def test_a_number_that_is_a_prefix_of_the_records_number_still_fails(repo):
    cards = [make_card("c-prefix", "Files under 5 MB are retried.", "2")]
    report = run(repo, cards, Model())
    assert any("changed number" in p and "5" in p
               for p in report["problems"])


def test_a_number_in_a_picture_label_is_counted(repo):
    picture = ('<svg id="pic-a" role="img" aria-label="x" viewBox="0 0 9 9">'
               '<title>Retries</title><text x="1" y="1">9 times</text></svg>')
    cards = [make_card("c-pic", "The importer retries a failed upload.", "2",
                  picture)]
    report = run(repo, cards, Model())
    assert any("changed number" in p and "9" in p for p in report["problems"])


def test_the_same_numbers_written_differently_pass(repo):
    cards = [make_card("c-same", "The job starts at 2:00, after retries of 10 "
                            "seconds.", "4,5")]
    report = run(repo, cards, Model())
    assert report["problems"] == []


def test_a_number_repeated_on_one_card_is_reported_once(repo):
    picture = ('<svg id="pic-a" role="img" aria-label="x" viewBox="0 0 9 9">'
               '<title>Retries</title><text x="1" y="1">12 seconds</text>'
               '</svg>')
    cards = [make_card("c-rep", "Retries wait 12 seconds between tries.", "5",
                  picture)]
    report = run(repo, cards, Model())
    assert len(report["problems"]) == 1


@pytest.mark.parametrize("spec", ["abc", "5-", "5,,6", "-3"])
def test_malformed_cited_lines_fail_as_not_compared(repo, spec):
    cards = [make_card("c-bad", "Retries wait 10 seconds.", spec)]
    report = run(repo, cards, Model())
    assert len(report["problems"]) == 1
    assert "not compared" in report["problems"][0]


def test_a_page_with_no_cards_fails(repo):
    report = run(repo, [], Model())
    assert report["problems"] == ["the page holds no cards to compare"]


def test_two_cards_with_one_id_fail_before_any_comparison(repo):
    cards = [make_card("c-x", "Retries wait 10 seconds.", "5"),
             make_card("c-x", "The nightly job starts at 02:00.", "4")]
    model = Model()
    report = run(repo, cards, model)
    assert len(report["problems"]) == 1 and "c-x" in report["problems"][0]
    assert model.messages == []


def test_a_model_answer_that_leaves_one_card_out_fails_every_card(repo):
    cards = [make_card("c-a", "Retries wait 10 seconds.", "5"),
             make_card("c-b", "The nightly job starts at 02:00.", "4")]
    partial = '{"cards": [{"id": "c-a", "losses": []}]}'
    report = run(repo, cards, lambda message: partial)
    assert len(report["problems"]) == 1 and "c-b" in report["problems"][0]
    assert report["compared"] == 0


def test_a_second_changed_number_found_by_the_model_is_still_reported(repo):
    cards = [make_card("c-two", "Retries wait 12 seconds, 10 times.", "5")]
    model = Model({"c-two": [make_loss("changed_number", "10 times",
                                       "10 seconds")]})
    report = run(repo, cards, model)
    assert any("12" in p for p in report["problems"])
    assert any("10 times" in p for p in report["problems"])


def test_a_hand_edited_saved_entry_is_compared_again_not_trusted(repo):
    cards = [make_card("c-a", "Retries wait 10 seconds between tries.", "5")]
    run(repo, cards, Model())
    path = meaning.find_meaning_file(repo.page)
    saved = json.loads(path.read_text("utf-8"))
    saved["cards"]["c-a"]["losses"] = [{}]
    path.write_text(json.dumps(saved), encoding="utf-8")
    again = Model()
    report = run(repo, cards, again)
    assert again.ids_asked() == [["c-a"]] and report["problems"] == []


def test_a_number_in_a_pictures_aria_label_is_counted(repo):
    picture = ('<svg id="pic-a" role="img" aria-label="9 retries" '
               'viewBox="0 0 9 9"><title>Retries</title></svg>')
    cards = [make_card("c-aria", "The importer retries a failed upload.",
                       "2", picture)]
    report = run(repo, cards, Model())
    assert any("changed number" in p and "9" in p for p in report["problems"])


def test_the_model_and_the_count_do_not_report_one_number_twice(repo):
    cards = [make_card("c-twice", "Retries wait 12 seconds.", "5")]
    model = Model({"c-twice": [make_loss("changed_number", "12 seconds",
                                    "10 seconds")]})
    report = run(repo, cards, model)
    assert len(report["problems"]) == 1


# ----- cited lines

def test_a_card_with_no_cited_lines_fails_as_not_compared(repo):
    model = Model()
    cards = [{"id": "c-none", "part": "finding", "headline": "Plain.",
              "text": ["Retries wait 10 seconds."], "sources": []}]
    report = run(repo, cards, model)
    assert len(report["problems"]) == 1
    assert "c-none" in report["problems"][0]
    assert "not compared" in report["problems"][0]
    assert model.messages == []
    assert report["compared"] == 0


def test_cited_lines_past_the_end_of_the_record_fail(repo):
    cards = [make_card("c-far", "Retries wait 10 seconds.", "5,99")]
    report = run(repo, cards, Model())
    assert len(report["problems"]) == 1
    assert "99" in report["problems"][0]
    assert "not compared" in report["problems"][0]


def test_a_later_edit_of_the_record_does_not_move_the_cited_lines(repo):
    (repo.root / RECORD).write_text("# Changed\nNothing here.\n",
                                    encoding="utf-8", newline="\n")
    run_git(repo.root, "add", RECORD)
    run_git(repo.root, "commit", "-q", "-m", "edit")
    model = Model()
    cards = [make_card("c-old", "Retries wait 10 seconds between tries.", "5")]
    report = run(repo, cards, model)
    assert report["problems"] == []
    sent = json.loads(model.messages[0])["cards"][0]["record_lines"]
    assert sent == [{"line": 5,
                     "text": "Retries wait 10 seconds between tries."}]


# ----- the saved results

def test_an_edited_card_is_compared_again_and_an_unedited_one_is_not(repo):
    first = [make_card("c-a", "Retries wait 10 seconds between tries.", "5"),
             make_card("c-b", "The nightly job starts at 02:00.", "4")]
    model = Model()
    run(repo, first, model)
    assert model.ids_asked() == [["c-a", "c-b"]]
    assert meaning.find_meaning_file(repo.page).is_file()

    again = Model()
    report = run(repo, first, again)
    assert again.messages == []
    assert report["reused"] == 2

    edited = [first[0], make_card("c-b", "The nightly job takes about 40 "
                                    "minutes.", "4")]
    third = Model()
    run(repo, edited, third)
    assert third.ids_asked() == [["c-b"]]


def test_a_saved_loss_still_fails_the_page_when_the_card_is_unedited(repo):
    cards = [make_card("c-neg", "It deletes the source file.", "3")]
    run(repo, cards, Model({"c-neg": [make_loss("inverted_negation", "deletes",
                                           "never deletes")]}))
    again = Model()
    report = run(repo, cards, again)
    assert again.messages == []
    assert len(report["problems"]) == 1 and "inverted negation" in \
        report["problems"][0]


def test_results_are_kept_beside_the_card_file_with_hash_model_and_losses(repo):
    cards = [make_card("c-a", "Retries wait 10 seconds between tries.", "5")]
    run(repo, cards, Model())
    saved = json.loads(meaning.find_meaning_file(repo.page).read_text("utf-8"))
    entry = saved["cards"]["c-a"]
    assert entry["model"] == meaning.MEANING_MODEL
    assert entry["losses"] == [] and len(entry["hash"]) == 64
    assert meaning.find_meaning_file(repo.card_file).name == "rec.meaning.json"


# ----- a model that fails

def test_a_model_error_fails_with_a_plain_sentence_and_passes_no_card(repo):
    def broken(message):
        raise meaning.MeaningError("the model did not answer within 600 "
                                   "seconds")
    cards = [make_card("c-a", "Retries wait 10 seconds between tries.", "5")]
    report = run(repo, cards, broken)
    assert report["problems"] == [
        "meaning check could not run: the model did not answer within 600 "
        "seconds"]


@pytest.mark.parametrize("answer", [
    "I could not find any problems.",
    '{"cards": "none"}',
    '{"cards": [{"id": "c-a", "losses": [{"kind": "wrong_kind", '
    '"card_words": "x", "record_words": "y"}]}]}',
    '{"cards": [{"id": "c-a", "losses": [{"kind": "changed_number", '
    '"card_words": "x"}]}]}',
    '{"cards": []}',
])
def test_an_answer_in_the_wrong_form_fails_the_page(repo, answer):
    cards = [make_card("c-a", "Retries wait 10 seconds between tries.", "5")]
    report = run(repo, cards, lambda message: answer)
    assert len(report["problems"]) == 1
    assert report["problems"][0].startswith("meaning check could not run")
    assert not meaning.find_meaning_file(repo.page).is_file() or json.loads(
        meaning.find_meaning_file(repo.page).read_text("utf-8"))["cards"] == {}


def test_an_answer_wrapped_in_a_code_fence_is_read(repo):
    cards = [make_card("c-a", "Retries wait 10 seconds between tries.", "5")]
    fenced = '```json\n{"cards": [{"id": "c-a", "losses": []}]}\n```'
    assert run(repo, cards, lambda message: fenced)["problems"] == []


# ----- the command line

def test_the_command_line_is_blind_and_runs_from_an_empty_folder(
        repo, monkeypatch):
    monkeypatch.setattr(meaning.routinglib, "launch_command",
                        lambda family, which=None: ["claude"])
    monkeypatch.setattr(meaning.routinglib, "cli_path",
                        lambda family, which=None: "/bin/claude")
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen["cwd"] = kwargs["cwd"]
        seen["input"] = kwargs["input"]
        seen["was_empty"] = os.listdir(kwargs["cwd"]) == []
        return subprocess.CompletedProcess(argv, 0, '{"cards": []}', "")

    monkeypatch.setattr(meaning.subprocess, "run", fake_run)
    REAL_RUN_CLAUDE("the cards")
    argv = seen["argv"]
    for flag in ("-p", "--strict-mcp-config", "--no-session-persistence",
                 "--disable-slash-commands"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--model") + 1] == meaning.MEANING_MODEL
    prompt = argv[argv.index("--system-prompt") + 1]
    assert prompt == meaning.SYSTEM_PROMPT and "dropped_condition" in prompt
    assert seen["input"] == "the cards"
    assert seen["was_empty"]
    folder = Path(seen["cwd"]).resolve()
    assert repo.root.resolve() not in folder.parents
    assert Path(__file__).resolve().parents[3] not in folder.parents
    assert not folder.exists()


def test_a_missing_claude_command_is_a_plain_failure(repo, monkeypatch):
    monkeypatch.setattr(meaning.routinglib, "launch_command",
                        lambda family, which=None: None)
    with pytest.raises(meaning.MeaningError, match="not on this machine"):
        REAL_RUN_CLAUDE("the cards")


def test_a_model_that_exits_with_an_error_raises_a_plain_failure(
        repo, monkeypatch):
    monkeypatch.setattr(meaning.routinglib, "launch_command",
                        lambda family, which=None: ["claude"])
    monkeypatch.setattr(meaning.routinglib, "cli_path",
                        lambda family, which=None: "claude")
    monkeypatch.setattr(
        meaning.subprocess, "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "no key"))
    with pytest.raises(meaning.MeaningError, match="exit 1.*no key"):
        REAL_RUN_CLAUDE("the cards")


# ----- `compass deck check --meaning`

@pytest.fixture
def clean_page_check(monkeypatch):
    monkeypatch.setattr(decklib, "check_page", lambda page, units=None: {
        "problems": [], "warnings": [], "slides": 1, "cards": 1, "size": 1})
    monkeypatch.setattr(decklib, "card_file_problems", lambda page: [])


def test_check_with_meaning_exits_1_on_a_loss_and_names_the_card(
        repo, clean_page_check, monkeypatch, capsys):
    repo.write_cards([make_card("c-neg", "It deletes the source file.", "3")])
    monkeypatch.setattr(meaning, "run_claude", Model({
        "c-neg": [make_loss("inverted_negation", "deletes", "never deletes")]}))
    code = deck.run(["check", str(repo.page), "--meaning"])
    out = capsys.readouterr().out
    assert code == 1
    assert "c-neg" in out and "inverted negation" in out


def test_check_with_meaning_exits_0_when_every_card_keeps_its_meaning(
        repo, clean_page_check, monkeypatch, capsys):
    repo.write_cards([make_card("c-ok", "Retries wait 10 seconds.", "5")])
    monkeypatch.setattr(meaning, "run_claude", Model())
    assert deck.run(["check", str(repo.page), "--meaning"]) == 0
    assert "ok:" in capsys.readouterr().out


def test_check_without_meaning_never_calls_the_model(
        repo, clean_page_check, capsys):
    repo.write_cards([make_card("c-neg", "It deletes the source file.", "3")])
    assert deck.run(["check", str(repo.page)]) == 0


def test_check_with_meaning_json_lists_the_problems(
        repo, clean_page_check, monkeypatch, capsys):
    repo.write_cards([make_card("c-num", "Retries wait 12 seconds.", "5")])
    monkeypatch.setattr(meaning, "run_claude", Model())
    code = deck.run(["check", str(repo.page), "--meaning", "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 1 and doc["ok"] is False
    assert any("changed number" in p for p in doc["problems"])


def test_check_with_meaning_on_a_page_without_a_card_file_fails(
        repo, clean_page_check, capsys):
    code = deck.run(["check", str(repo.page), "--meaning"])
    assert code == 1
    assert "meaning" in capsys.readouterr().out


def test_the_deck_usage_names_the_meaning_option():
    done = subprocess.run([sys.executable, str(LAUNCHER), "deck"],
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=60)
    assert done.returncode == 1
    assert "--meaning" in done.stderr


def test_the_meaning_module_is_listed_by_compass_code():
    done = subprocess.run([sys.executable, str(LAUNCHER), "code", "--list"],
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=60)
    assert any(line.startswith("meaning") for line in done.stdout.splitlines())


# ----- number words, small unmatched numbers, range and quantity losses,
# ----- uncited-line warnings

WORDS_RECORD = (
    "# Run study\n"
    "The team did a second run of the check after the first one failed.\n"
    "Run 3 passed.\n"
    "The middle page had 13 or 14 words in the headline.\n"
    "The headline takes 20 to 30 as the least, and 50 as a guide.\n"
    "Half of the pages passed on the first try.\n"
    "The check opens every file, except hidden files.\n"
    "The archive is kept for 2.5 years.\n"
    "Twelve pages were read in the last pass.\n"
    "An unrelated line about the archive.\n")


def use_record(repo, text):
    (repo.root / RECORD).write_text(text, encoding="utf-8", newline="\n")
    run_git(repo.root, "add", RECORD)
    run_git(repo.root, "commit", "-q", "-m", "words")
    repo.commit = run_git(repo.root, "rev-parse", "HEAD")


def test_number_words_and_digits_match_on_both_sides(repo):
    use_record(repo, WORDS_RECORD)
    model = Model()
    cards = [make_card("c-digit", "Run 2 came after run 1.", "2"),
             make_card("c-word", "The third run passed.", "3")]
    report = run(repo, cards, model)
    assert report["problems"] == []
    assert [u["unmatched_numbers"] for u in
            json.loads(model.messages[0])["cards"]] == [[], []]


def test_a_number_word_above_ten_is_a_hard_count_even_if_the_model_agrees(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-twelve", "The pass read twelve pages.", "9"),
             make_card("c-eleven", "The pass read eleven pages.", "9")]
    report = run(repo, cards, Model(supported="all"))
    assert len(report["problems"]) == 1
    assert "c-eleven" in report["problems"][0]
    assert "changed number" in report["problems"][0]


def test_a_decimal_is_a_hard_count_even_if_the_model_agrees(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-dec", "The archive is kept for 2.6 years.", "8")]
    report = run(repo, cards, Model(supported="all"))
    assert len(report["problems"]) == 1 and "2.6" in report["problems"][0]


def test_an_unmatched_small_number_reaches_the_model_message(repo):
    use_record(repo, WORDS_RECORD)
    model = Model(supported="all")
    cards = [make_card("c-small", "Run 4 passed after eight tries.", "3")]
    run(repo, cards, model)
    sent = model.read_sent_card()["unmatched_numbers"]
    assert {u["number"] for u in sent} == {"4", "8"}
    assert {u["written"] for u in sent} == {"4", "eight"}


def test_a_small_number_the_model_calls_supported_is_not_a_problem(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-implied", "This was run 1 of the check.", "3")]
    report = run(repo, cards, Model(supported={"1"}))
    assert report["problems"] == []


def test_a_small_number_the_model_calls_unsupported_stays_a_problem(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-bad", "This was run 7 of the check.", "2")]
    report = run(repo, cards, Model())
    assert len(report["problems"]) == 1
    assert "c-bad" in report["problems"][0]
    assert "changed number" in report["problems"][0]
    assert "7" in report["problems"][0]


def test_an_unsupported_small_number_is_kept_with_the_saved_results(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-bad", "This was run 7 of the check.", "2")]
    run(repo, cards, Model())
    again = Model()
    report = run(repo, cards, again)
    assert again.messages == [] and report["reused"] == 1
    assert len(report["problems"]) == 1 and "7" in report["problems"][0]


def test_a_real_swap_of_14_for_3_is_found_when_the_model_reports_it(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-swap", "The middle page had 3 words.", "4")]
    model = Model({"c-swap": [make_loss("changed_number", "3 words",
                                        "13 or 14 words")]})
    report = run(repo, cards, model)
    assert len(report["problems"]) == 1
    assert "c-swap" in report["problems"][0]
    assert "13 or 14" in report["problems"][0]


def test_a_swap_reported_only_in_the_number_answers_is_found(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-swap", "The middle page had 3 words.", "4")]
    report = run(repo, cards, Model())
    assert len(report["problems"]) == 1 and "3" in report["problems"][0]


def test_one_of_two_alternatives_is_not_counted_as_a_change(repo):
    use_record(repo, WORDS_RECORD)
    model = Model()
    cards = [make_card("c-alt", "The middle page had 14 words.", "4")]
    report = run(repo, cards, model)
    assert report["problems"] == []
    assert model.read_sent_card()["unmatched_numbers"] == []


def test_the_prompt_states_the_range_and_alternatives_rule():
    prompt = meaning.SYSTEM_PROMPT
    assert "A number the record states alone, as an end of a range, or as " \
        "one of alternatives" in prompt
    assert "is not a change" in prompt


def test_the_prompt_names_range_quantity_and_exception_losses():
    prompt = meaning.SYSTEM_PROMPT.lower()
    assert "narrowed" in prompt and "widened" in prompt
    assert "quantity word" in prompt and "half" in prompt and "many" in prompt
    assert "exception" in prompt


@pytest.mark.parametrize("kind, said, record", [
    ("changed_number", "about 20 to 50", "20 to 30 as the least, and 50 as "
                                         "a guide"),
    ("changed_number", "Many of the pages passed", "Half of the pages passed"),
    ("dropped_condition", "opens every file", "except hidden files"),
])
def test_range_quantity_and_exception_losses_are_reported_as_found(
        repo, kind, said, record):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-loss", "The check opens every file.", "5,6,7")]
    report = run(repo, cards, Model({"c-loss": [make_loss(kind, said,
                                                          record)]}))
    assert len(report["problems"]) == 1
    assert said in report["problems"][0]


def test_the_numbers_of_the_cited_lines_are_sent_with_each_card(repo):
    use_record(repo, WORDS_RECORD)
    model = Model()
    run(repo, [make_card("c-nums", "The middle page had 14 words.", "4")],
        model)
    assert model.read_sent_card()["record_numbers"] == ["13", "14"]


def test_the_record_lines_the_card_does_not_cite_are_sent_as_context(repo):
    use_record(repo, WORDS_RECORD)
    model = Model()
    run(repo, [make_card("c-ctx", "The middle page had 14 words.", "4")],
        model)
    sent = model.read_sent_card()
    context = {item["line"] for item in sent["other_record_lines"]}
    assert 4 not in context and {1, 2, 3, 5, 6}.issubset(context)
    assert [item["line"] for item in sent["record_lines"]] == [4]


def test_blank_record_lines_are_not_sent_as_context(repo):
    use_record(repo, "# T\n\nThe check runs 5 times.\n\n   \nA last line.\n")
    model = Model()
    run(repo, [make_card("c-b", "The check runs 5 times.", "3")], model)
    context = [i["line"] for i in model.read_sent_card()["other_record_lines"]]
    assert context == [1, 6]


def test_a_claim_held_by_an_uncited_line_is_a_warning_not_a_problem(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-moved", "Half of the pages passed.", "2")]
    model = Model({"c-moved": [make_loss("unsupported_claim",
                                         "Half of the pages passed", "",
                                         record_line=6)]})
    report = run(repo, cards, model)
    assert report["problems"] == []
    assert len(report["warnings"]) == 1
    assert "c-moved" in report["warnings"][0]
    assert "the record holds it at line 6; cite it" in report["warnings"][0]


@pytest.mark.parametrize("line", [2, 99, 0, "6", True])
def test_a_record_line_that_is_cited_or_not_a_line_stays_a_problem(repo, line):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-claim", "Half of the pages passed.", "2")]
    model = Model({"c-claim": [make_loss("unsupported_claim",
                                         "Half of the pages passed", "",
                                         record_line=line)]})
    report = run(repo, cards, model)
    assert len(report["problems"]) == 1 and report["warnings"] == []


def test_a_cite_warning_survives_the_saved_results(repo):
    use_record(repo, WORDS_RECORD)
    cards = [make_card("c-moved", "Half of the pages passed.", "2")]
    model = Model({"c-moved": [make_loss("unsupported_claim",
                                         "Half of the pages passed", "",
                                         record_line=6)]})
    run(repo, cards, model)
    again = Model()
    report = run(repo, cards, again)
    assert again.messages == [] and report["problems"] == []
    assert len(report["warnings"]) == 1


def test_deck_check_prints_a_cite_warning_and_still_exits_0(
        repo, clean_page_check, monkeypatch, capsys):
    use_record(repo, WORDS_RECORD)
    repo.write_cards([make_card("c-moved", "Half of the pages passed.", "2")])
    monkeypatch.setattr(meaning, "run_claude", Model({
        "c-moved": [make_loss("unsupported_claim", "Half of the pages "
                              "passed", "", record_line=6)]}))
    code = deck.run(["check", str(repo.page), "--meaning"])
    out = capsys.readouterr().out
    assert code == 0
    assert "warning:" in out and "cite it" in out


@pytest.mark.parametrize("numbers", ["x", [3], [{"number": "4"}],
                                     [{"supported": True}]])
def test_a_numbers_answer_in_the_wrong_form_fails_the_page(repo, numbers):
    use_record(repo, WORDS_RECORD)
    answer = json.dumps({"cards": [{"id": "c-a", "losses": [],
                                    "numbers": numbers}]})
    cards = [make_card("c-a", "Run 4 passed.", "3")]
    report = run(repo, cards, lambda message: answer)
    assert len(report["problems"]) == 1
    assert "meaning check could not run" in report["problems"][0]


def test_a_card_part_shown_twice_is_read_once():
    picture = ('<svg id="pic-a" role="img" aria-label="Four habits" '
               'viewBox="0 0 9 9"><title>Four habits</title>'
               '<text x="1" y="1">Four habits</text>'
               '<text x="1" y="2">No page</text></svg>')
    words = meaning.read_card_words(
        {"headline": "A plain headline.", "text": ["Text."],
         "picture": picture}).splitlines()
    assert words == ["A plain headline.", "Text.", "Four habits", "No page"]


@pytest.mark.parametrize("said", [4, "4th", "run 4"])
def test_a_number_answer_in_another_form_still_matches_its_number(repo, said):
    use_record(repo, WORDS_RECORD)
    answer = json.dumps({"cards": [{"id": "c-a", "losses": [], "numbers": [
        {"number": said, "supported": True}]}]})
    cards = [make_card("c-a", "Run 4 passed.", "3")]
    report = run(repo, cards, lambda message: answer)
    assert report["problems"] == []


def test_a_record_line_that_is_blank_stays_a_problem(repo):
    use_record(repo, "# T\n\nThe check runs 5 times.\n")
    cards = [make_card("c-b", "The check runs 5 times.", "3")]
    model = Model({"c-b": [make_loss("unsupported_claim", "runs 5 times", "",
                                     record_line=2)]})
    report = run(repo, cards, model)
    assert len(report["problems"]) == 1 and report["warnings"] == []


def test_read_card_words_reads_picture_labels_in_either_quote():
    card = {"headline": "H", "text": [],
            "picture": "<svg aria-label=\"double label\"></svg>"
                       "<svg aria-label='single label'></svg>"}
    words = meaning.read_card_words(card)
    assert "double label" in words
    assert "single label" in words
