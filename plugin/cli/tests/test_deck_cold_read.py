"""Tests for the blind reader (`compassapi.coldread`, `compass deck check
--cold-read`).

Adversarial themes: the message the model gets holds his words and one card's
words and nothing else (three sentences planted in the record, in a cited line
and in the glossary never reach it); the command line holds every blind flag,
the cheap model and its own system prompt, and runs from an empty folder
outside the repository; the scores 2, 1 and 0 add to 0 to 4; a pass mark of
None warns and never fails, a set mark fails a card under it and passes a card
at it; an edited card or an edited words file is read again and nothing else
is; the result file keeps no line of his words; a missing words file, a model
that fails and an answer in the wrong form each fail in plain words and never
pass a card that was not read; the meaning check's own command line is
unchanged.

No test starts a model: the model call is a function the tests replace, and
the command-line test replaces `subprocess.run`.
"""

import base64
import json
import subprocess
from pathlib import Path

import pytest

import cardsourcelib
import decklib
from commands import deck
from compassapi import coldread, meaning

REAL_RUN_CLAUDE = coldread.run_claude
RECORD = ".compass/plans/rec.md"
RECORD_SENTENCE = "The record alone says the vault is sealed on Fridays."
CITED_SENTENCE = "The cited line alone says the archive is mirrored twice."
GLOSSARY_SENTENCE = "The glossary alone says a lantern means a review."
WORDS = ("I want the importer to retry failed uploads.\n"
         "Tell me in plain words what to set up.\n")


def make_card(card_id, text, headline=None):
    headline = headline or "Card %s." % card_id
    return {"id": card_id, "part": "finding", "headline": headline,
            "text": [text], "lines": "2", "sources": []}


class Reader:
    """A stand-in for the model: rates each card by its id and records every
    message it receives."""

    def __init__(self, ratings=None, unclear=None):
        self.ratings = ratings or {}
        self.unclear = unclear or {}
        self.messages = []

    def __call__(self, message):
        self.messages.append(message)
        understand, act = self.find_rating(message)
        return json.dumps({
            "meaning": "it explains the upload",
            "steps": [{"step": "retry", "can_tell": True}],
            "must_know": [],
            "understand": understand, "could_act": act,
            "unclear": self.find_unclear(message)})

    def find_rating(self, message):
        for card_id, pair in self.ratings.items():
            if card_id in message:
                return pair
        return ("yes", "yes")

    def find_unclear(self, message):
        for card_id, points in self.unclear.items():
            if card_id in message:
                return points
        return []


@pytest.fixture
def setup(tmp_path, monkeypatch):
    plans = tmp_path / ".compass" / "plans"
    plans.mkdir(parents=True)
    (tmp_path / RECORD).write_text(
        "# Record\n%s\n%s\n" % (RECORD_SENTENCE, CITED_SENTENCE),
        encoding="utf-8")
    (tmp_path / ".compass" / "glossary.md").write_text(
        GLOSSARY_SENTENCE + "\n", encoding="utf-8")
    words = tmp_path / "words.md"
    words.write_text(WORDS, encoding="utf-8")
    monkeypatch.setenv("COMPASS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(coldread, "run_claude", refuse_model)
    monkeypatch.setattr(coldread, "PASS_MARK", None)

    class Setup:
        root = tmp_path
        page = plans / "rec.html"
        card_file = plans / "rec.cards.md"
        words_file = words
        result_file = plans / "rec.coldread.json"

        def write_cards(self, cards):
            stored = {"record": RECORD, "title": "rec", "round": 1,
                      "commit": "", "used_ids": [c["id"] for c in cards],
                      "cards": cards}
            self.card_file.write_text(cardsourcelib.render_markdown(stored),
                                      encoding="utf-8", newline="\n")

        def check(self, cards, reader, words=True):
            self.write_cards(cards)
            return coldread.check(self.page,
                                  self.words_file if words else None,
                                  runner=reader)

    return Setup()


def refuse_model(message):
    raise AssertionError("a test reached the real model")


# ----- what the model is given

def test_the_message_holds_his_words_and_the_cards_words_and_nothing_else(
        setup):
    reader = Reader()
    cards = [make_card("c-one", "Retries wait ten seconds.", "Retries")]
    setup.check(cards, reader)
    assert len(reader.messages) == 1
    message = reader.messages[0]
    for line in WORDS.splitlines():
        assert line in message
    assert "Retries wait ten seconds." in message
    assert "Retries" in message
    for planted in (RECORD_SENTENCE, CITED_SENTENCE, GLOSSARY_SENTENCE):
        assert planted not in message
    assert RECORD not in message and "rec.md" not in message
    assert str(setup.root) not in message


def test_one_call_is_made_for_each_card(setup):
    reader = Reader()
    cards = [make_card("c-a", "First card text."),
             make_card("c-b", "Second card text."),
             make_card("c-c", "Third card text.")]
    setup.check(cards, reader)
    assert len(reader.messages) == 3
    for message, text in zip(reader.messages, ("First", "Second", "Third")):
        assert text in message
        assert sum(t in message for t in ("First", "Second", "Third")) == 1


def test_a_picture_label_reaches_the_reader_as_card_words(setup):
    card = make_card("c-pic", "A card with a picture.")
    card["picture"] = ('<svg id="p" role="img" aria-label="Three steps" '
                       'viewBox="0 0 9 9"><text x="1" y="1">Open the '
                       'page</text></svg>')
    reader = Reader()
    setup.check([card], reader)
    assert "Three steps" in reader.messages[0]
    assert "Open the page" in reader.messages[0]


def test_the_default_words_file_is_named_for_the_record_under_the_home(
        setup):
    words = setup.root / "home" / "private" / "words" / "rec.md"
    words.parent.mkdir(parents=True)
    words.write_text("his default words\n", encoding="utf-8")
    reader = Reader()
    setup.write_cards([make_card("c-a", "A card.")])
    report = coldread.check(setup.page, None, runner=reader)
    assert report["problems"] == []
    assert "his default words" in reader.messages[0]


# ----- scores

@pytest.mark.parametrize("understand,act,score", [
    ("yes", "yes", 4), ("yes", "partly", 3), ("partly", "partly", 2),
    ("partly", "no", 1), ("no", "partly", 1), ("no", "no", 0),
    ("yes", "no", 2)])
def test_ratings_score_two_one_and_zero_and_a_card_sums_them(
        setup, understand, act, score):
    reader = Reader({"c-x": (understand, act)})
    report = setup.check([make_card("c-x", "A card.")], reader)
    assert report["scores"] == {"c-x": score}


def test_read_card_scores_one_card_alone(setup):
    reader = Reader({"c-x": ("partly", "no")}, {"c-x": ["a hard word"]})
    card = make_card("c-x", "A card with a hard word in it.")
    got = coldread.read_card(card, WORDS, runner=reader)
    assert got["score"] == 1
    assert got["understand"] == "partly" and got["could_act"] == "no"


def test_with_no_mark_a_low_card_warns_and_the_check_passes(setup):
    reader = Reader({"c-low": ("partly", "no")},
                    {"c-low": ["a hard word"]})
    report = setup.check([make_card("c-low", "A card with a hard word.")],
                         reader)
    assert report["problems"] == []
    text = "\n".join(report["warnings"])
    assert "c-low" in text and "1" in text and "a hard word" in text


def test_a_mark_of_3_fails_a_card_scoring_2_and_names_it(setup, monkeypatch):
    monkeypatch.setattr(coldread, "PASS_MARK", 3)
    reader = Reader({"c-two": ("partly", "partly")},
                    {"c-two": ["the setting name"]})
    report = setup.check([make_card("c-two", "Set the setting name.")],
                         reader)
    assert len(report["problems"]) == 1
    problem = report["problems"][0]
    assert "c-two" in problem and "2" in problem
    assert "the setting name" in problem


def test_a_mark_of_3_passes_a_card_scoring_3_and_a_card_scoring_4(
        setup, monkeypatch):
    monkeypatch.setattr(coldread, "PASS_MARK", 3)
    reader = Reader({"c-three": ("yes", "partly")})
    cards = [make_card("c-three", "Three card."),
             make_card("c-four", "Four card.")]
    assert setup.check(cards, reader)["problems"] == []


def test_the_pass_mark_is_unset_until_it_is_chosen():
    assert coldread.PASS_MARK is None or isinstance(coldread.PASS_MARK, int)
    assert coldread.COLD_READ_MODEL == "haiku"


# ----- the saved results

def test_an_edited_card_is_read_again_and_an_unedited_one_is_not(setup):
    cards = [make_card("c-a", "Alpha card."), make_card("c-b", "Beta card.")]
    first = Reader()
    setup.check(cards, first)
    assert len(first.messages) == 2
    cards[1] = make_card("c-b", "Beta card, edited.")
    second = Reader()
    report = setup.check(cards, second)
    assert len(second.messages) == 1 and "edited" in second.messages[0]
    assert report["reused"] == 1 and report["read"] == 1


def test_an_edited_words_file_makes_every_card_read_again(setup):
    cards = [make_card("c-a", "Alpha card."), make_card("c-b", "Beta card.")]
    setup.check(cards, Reader())
    setup.words_file.write_text(WORDS + "And keep it short.\n",
                                encoding="utf-8")
    again = Reader()
    setup.check(cards, again)
    assert len(again.messages) == 2


def test_an_unchanged_run_reads_nothing(setup):
    cards = [make_card("c-a", "Alpha card.")]
    setup.check(cards, Reader())
    again = Reader()
    report = setup.check(cards, again)
    assert again.messages == [] and report["reused"] == 1


def test_the_result_file_holds_no_line_of_his_words(setup):
    reader = Reader({"c-a": ("no", "no")},
                    {"c-a": ["Alpha card.", "Tell me in plain words what "
                             "to set up."]})
    setup.check([make_card("c-a", "Alpha card.")], reader)
    saved = setup.result_file.read_text(encoding="utf-8")
    for line in WORDS.splitlines():
        assert line not in saved
    entry = json.loads(saved)["cards"]["c-a"]
    assert entry["model"] == "haiku" and entry["score"] == 0
    assert entry["card_hash"] and entry["words_hash"]
    assert entry["unclear"] == ["Alpha card."]


def test_unclear_points_quote_only_the_cards_words(setup):
    reader = Reader({"c-a": ("partly", "partly")},
                    {"c-a": ["Set the review editor", "words not on card"]})
    report = setup.check([make_card("c-a", "Set the review editor now.")],
                         reader)
    entry = json.loads(setup.result_file.read_text(
        encoding="utf-8"))["cards"]["c-a"]
    assert entry["unclear"] == ["Set the review editor"]
    assert "words not on card" not in "\n".join(report["warnings"])


def test_a_saved_entry_missing_its_ratings_is_read_again(setup):
    cards = [make_card("c-a", "Alpha card.")]
    setup.check(cards, Reader())
    saved = json.loads(setup.result_file.read_text(encoding="utf-8"))
    del saved["cards"]["c-a"]["understand"]
    setup.result_file.write_text(json.dumps(saved), encoding="utf-8")
    again = Reader()
    report = setup.check(cards, again)
    assert len(again.messages) == 1 and report["problems"] == []


# ----- failures

def test_a_missing_words_file_fails_naming_the_path(setup):
    setup.write_cards([make_card("c-a", "Alpha.")])
    missing = setup.root / "nope.md"
    report = coldread.check(setup.page, missing, runner=Reader())
    assert len(report["problems"]) == 1
    assert str(missing) in report["problems"][0]


def test_an_empty_words_file_fails_naming_the_path(setup):
    setup.words_file.write_text("  \n", encoding="utf-8")
    reader = Reader()
    report = setup.check([make_card("c-a", "Alpha.")], reader)
    assert len(report["problems"]) == 1
    assert str(setup.words_file) in report["problems"][0]
    assert reader.messages == []


def test_a_missing_default_words_file_names_the_default_path(setup):
    setup.write_cards([make_card("c-a", "Alpha.")])
    report = coldread.check(setup.page, None, runner=Reader())
    assert len(report["problems"]) == 1
    assert "rec.md" in report["problems"][0]
    assert "words" in report["problems"][0]


def test_a_model_error_fails_and_no_card_passes_unread(setup):
    def fail_model(message):
        raise meaning.MeaningError("the model failed (exit 1): no key")

    report = setup.check([make_card("c-a", "Alpha.")], fail_model)
    assert len(report["problems"]) == 1
    assert "c-a" in report["problems"][0]
    assert "no key" in report["problems"][0]
    assert report["scores"] == {}


@pytest.mark.parametrize("answer", [
    "not json at all",
    json.dumps({"understand": "maybe", "could_act": "yes", "unclear": []}),
    json.dumps({"understand": "yes", "unclear": []}),
    json.dumps({"understand": "yes", "could_act": "yes", "unclear": "x"}),
    json.dumps([1, 2]),
    json.dumps({"understand": 2, "could_act": 2, "unclear": []}),
    json.dumps({"understand": ["yes"], "could_act": {"a": 1},
                "unclear": []}),
])
def test_an_answer_in_the_wrong_form_fails_in_plain_words(setup, answer):
    report = setup.check([make_card("c-a", "Alpha.")], lambda m: answer)
    assert len(report["problems"]) == 1
    assert "c-a" in report["problems"][0]
    assert "expected form" in report["problems"][0]
    assert report["scores"] == {}
    assert not setup.result_file.exists() or \
        "c-a" not in json.loads(setup.result_file.read_text(
            encoding="utf-8"))["cards"]


def test_an_answer_inside_a_code_fence_is_read(setup):
    fenced = "```json\n%s\n```" % json.dumps(
        {"understand": "yes", "could_act": "yes", "unclear": []})
    report = setup.check([make_card("c-a", "Alpha.")], lambda m: fenced)
    assert report["problems"] == [] and report["scores"] == {"c-a": 4}


def test_a_page_with_no_card_file_raises_a_deck_error(setup):
    setup.page.write_text("<html></html>", encoding="utf-8")
    with pytest.raises(decklib.DeckError):
        coldread.check(setup.page, setup.words_file, runner=Reader())


# ----- the command line

def test_the_command_line_is_blind_and_runs_from_an_empty_folder(
        setup, monkeypatch):
    monkeypatch.setattr(meaning.routinglib, "launch_command",
                        lambda family, which=None: ["claude"])
    monkeypatch.setattr(meaning.routinglib, "cli_path",
                        lambda family, which=None: "/bin/claude")
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen["cwd"] = kwargs["cwd"]
        seen["input"] = kwargs["input"]
        seen["was_empty"] = list(Path(kwargs["cwd"]).iterdir()) == []
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    monkeypatch.setattr(meaning.subprocess, "run", fake_run)
    REAL_RUN_CLAUDE("the message")
    argv = seen["argv"]
    for flag in ("-p", "--strict-mcp-config", "--no-session-persistence",
                 "--disable-slash-commands"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--model") + 1] == "haiku"
    prompt = argv[argv.index("--system-prompt") + 1]
    assert prompt == coldread.SYSTEM_PROMPT
    assert prompt != meaning.SYSTEM_PROMPT
    assert seen["input"] == "the message"
    assert seen["was_empty"]
    folder = Path(seen["cwd"]).resolve()
    assert setup.root.resolve() not in folder.parents
    assert Path(__file__).resolve().parents[3] not in folder.parents
    assert not folder.exists()


def test_the_meaning_checks_command_line_is_unchanged(monkeypatch):
    monkeypatch.setattr(meaning.routinglib, "launch_command",
                        lambda family, which=None: ["claude"])
    monkeypatch.setattr(meaning.routinglib, "cli_path",
                        lambda family, which=None: "claude")
    assert meaning.build_claude_command() == [
        "claude", "-p", "--model", meaning.MEANING_MODEL, "--tools", "",
        "--setting-sources", "", "--disable-slash-commands",
        "--strict-mcp-config", "--no-session-persistence",
        "--system-prompt", meaning.SYSTEM_PROMPT]
    assert meaning.MEANING_MODEL == "sonnet"


def test_the_system_prompt_asks_for_the_trial_readers_questions():
    prompt = coldread.SYSTEM_PROMPT
    for word in ("CANNOT TELL", "understand", "could_act", "yes", "partly",
                 "no"):
        assert word in prompt


# ----- `compass deck check --cold-read`

@pytest.fixture
def clean_page_check(monkeypatch):
    monkeypatch.setattr(decklib, "check_page", lambda page, units=None: {
        "problems": [], "warnings": [], "slides": 1, "cards": 1, "size": 1})
    monkeypatch.setattr(decklib, "card_file_problems", lambda page: [])


def test_check_with_cold_read_passes_and_prints_the_score_as_a_warning(
        setup, clean_page_check, monkeypatch, capsys):
    setup.write_cards([make_card("c-a", "Alpha.")])
    monkeypatch.setattr(coldread, "run_claude",
                        Reader({"c-a": ("partly", "no")}))
    code = deck.run(["check", str(setup.page), "--cold-read",
                     "--words", str(setup.words_file)])
    out = capsys.readouterr().out
    assert code == 0
    assert "warning:" in out and "c-a" in out


def test_check_with_cold_read_exits_1_under_a_set_mark(
        setup, clean_page_check, monkeypatch, capsys):
    setup.write_cards([make_card("c-a", "Alpha.")])
    monkeypatch.setattr(coldread, "PASS_MARK", 3)
    monkeypatch.setattr(coldread, "run_claude",
                        Reader({"c-a": ("no", "no")}))
    code = deck.run(["check", str(setup.page), "--cold-read",
                     "--words", str(setup.words_file)])
    out = capsys.readouterr().out
    assert code == 1
    assert "problem:" in out and "c-a" in out


def test_cold_read_does_not_run_while_the_page_has_another_problem(
        setup, monkeypatch, capsys):
    setup.write_cards([make_card("c-a", "Alpha.")])
    monkeypatch.setattr(decklib, "check_page", lambda page, units=None: {
        "problems": ["an unrelated problem"], "warnings": [], "slides": 1,
        "cards": 1, "size": 1})
    monkeypatch.setattr(decklib, "card_file_problems", lambda page: [])
    code = deck.run(["check", str(setup.page), "--cold-read",
                     "--words", str(setup.words_file)])
    out = capsys.readouterr().out
    assert code == 1
    assert "skipped" in out


def test_cold_read_beside_meaning_runs_after_it_and_stops_on_its_problem(
        setup, clean_page_check, monkeypatch, capsys):
    setup.write_cards([make_card("c-a", "Alpha.")])
    monkeypatch.setattr(meaning, "check", lambda page: {
        "problems": ["card c-a: changed number"], "warnings": [],
        "compared": 1, "reused": 0})
    monkeypatch.setattr(coldread, "run_claude", refuse_model)
    code = deck.run(["check", str(setup.page), "--meaning", "--cold-read",
                     "--words", str(setup.words_file)])
    out = capsys.readouterr().out
    assert code == 1
    assert "changed number" in out and "skipped" in out


def test_words_without_cold_read_is_refused(setup, capsys):
    code = deck.run(["check", str(setup.page), "--words",
                     str(setup.words_file)])
    assert code == 1


def test_words_needs_a_file_name(setup, capsys):
    code = deck.run(["check", str(setup.page), "--cold-read", "--words"])
    assert code == 1


def test_the_deck_usage_names_cold_read(capsys):
    assert deck.run([]) == 1
    assert "--cold-read" in capsys.readouterr().err


# Agreement with the human's answers: how the pass mark is chosen.

def test_the_middle_of_three_runs_is_the_score():
    assert coldread.middle_score([4, 1, 2]) == 2
    assert coldread.middle_score([3, 3, 0]) == 3


def test_kappa_is_one_for_full_agreement_and_zero_by_chance():
    assert coldread.cohen_kappa([True, False, True, False],
                                [True, False, True, False]) == 1.0
    assert coldread.cohen_kappa([True, True, True, True],
                                [True, False, True, False]) == 0.0
    assert coldread.cohen_kappa([True, False, True, False],
                                [False, True, False, True]) == -1.0


def test_kappa_rejects_lists_of_unequal_length():
    with pytest.raises(ValueError):
        coldread.cohen_kappa([True], [True, False])


def test_auc_counts_a_tie_as_half_and_needs_both_kinds_of_answer():
    assert coldread.auc([3, 1], [True, False]) == 1.0
    assert coldread.auc([2, 2], [True, False]) == 0.5
    assert coldread.auc([1, 3], [True, False]) == 0.0
    assert coldread.auc([1, 2], [True, True]) is None


def test_the_best_mark_wins_and_a_tie_goes_to_the_higher_one():
    scores = [4, 4, 3, 3, 1, 1]
    understood = [True, True, True, False, False, False]
    table = coldread.agreement_by_mark(scores, understood)
    assert [table[m]["passed"] for m in (1, 2, 3, 4)] == [6, 4, 4, 2]
    assert table[2]["kappa"] == table[3]["kappa"]
    assert table[4]["kappa"] == table[3]["kappa"]
    assert coldread.choose_mark(table, 5, 5, minimum_kappa=0.0) == 4


def test_a_mark_needs_five_answers_of_each_kind_and_a_kappa_of_0_6():
    scores = [4, 4, 4, 4, 4, 0, 0, 0, 0, 0]
    understood = [True] * 5 + [False] * 5
    table = coldread.agreement_by_mark(scores, understood)
    assert coldread.choose_mark(table, 5, 5) == 4
    assert coldread.choose_mark(table, 6, 4) is None
    assert coldread.choose_mark(table, 4, 6) is None
    blurred = coldread.agreement_by_mark([2, 2, 1, 1], [True, False, True, False])
    assert coldread.choose_mark(blurred, 5, 5) is None


# ----- the reader's views of a card: words, page context, picture

PICTURE_LABEL = "Builder sends the full report to the writer"


def make_picture_card(card_id, headline, text, label=PICTURE_LABEL,
                      quote="'"):
    svg = ("<svg id={q}pic-{i}{q} xmlns={q}http://www.w3.org/2000/svg{q} "
           "viewBox={q}0 0 462 170{q} role={q}img{q} aria-label={q}{l}{q}>"
           "<rect width={q}462{q} height={q}170{q} fill={q}#1e293b{q}/>"
           "</svg>").format(q=quote, i=card_id, l=label)
    card = make_card(card_id, text, headline)
    card["picture"] = svg
    return card


PAGE_CARDS = [
    make_card("c-one", "First body sentence of one.", "First headline"),
    make_picture_card("c-two", "Second headline", "Second body sentence.",
                      quote='"'),
    make_card("c-three", "Third body sentence of three.", "Third headline"),
]


def test_the_variants_are_named_and_each_one_turns_four_parts_on_or_off():
    assert list(coldread.VARIANTS) == [
        "card", "context", "picture", "headline-picture", "full"]
    for spec in coldread.VARIANTS.values():
        assert set(spec) == {"text", "labels", "picture", "page"}
    assert coldread.VARIANTS["card"] == {
        "text": True, "labels": True, "picture": False, "page": False}
    assert coldread.VARIANTS["headline-picture"]["text"] is False
    assert coldread.VARIANTS["headline-picture"]["picture"] is True
    assert coldread.VARIANTS["context"]["page"] is True
    assert coldread.VARIANTS["context"]["picture"] is False
    assert coldread.VARIANTS["full"]["page"] is True
    assert coldread.VARIANTS["full"]["picture"] is True


def test_view_words_with_labels_and_text_equal_the_cards_words():
    card = make_picture_card("c-q", "Quoted", "Body.", quote='"')
    assert coldread.view_card_words(card, text=True, labels=True) \
        == meaning.read_card_words(card)
    assert PICTURE_LABEL in meaning.read_card_words(card)


def test_view_words_without_labels_leave_out_the_picture_labels_only():
    card = make_picture_card("c-q", "Quoted", "Body.", quote='"')
    words = coldread.view_card_words(card, text=True, labels=False)
    assert "Quoted" in words and "Body." in words
    assert PICTURE_LABEL not in words


def test_view_words_without_text_hold_the_headline_alone():
    card = make_picture_card("c-x", "Only this headline", "Hidden body text.")
    words = coldread.view_card_words(card, text=False, labels=False)
    assert words == "Only this headline"


def test_the_page_context_names_the_title_the_place_and_every_headline():
    context = coldread.describe_page("rec-page", PAGE_CARDS, 1)
    assert "rec-page" in context
    assert "card 2 of 3" in context
    for headline in ("First headline", "Second headline", "Third headline"):
        assert headline in context
    marked = [line for line in context.splitlines() if "Second headline" in line]
    assert len(marked) == 1 and "this card" in marked[0]


def test_the_page_context_holds_no_other_cards_body_text_or_picture_labels():
    context = coldread.describe_page("rec-page", PAGE_CARDS, 0)
    for body in ("First body sentence of one.", "Second body sentence.",
                 "Third body sentence of three.", PICTURE_LABEL):
        assert body not in context


def test_the_page_context_holds_the_cards_part_name():
    cards = [dict(card) for card in PAGE_CARDS]
    cards[2]["part"] = "decision"
    assert 'part "decision"' in coldread.describe_page("t", cards, 2)


def test_a_message_without_page_context_holds_his_words_then_the_card():
    message = coldread.build_message(WORDS, "words of the card")
    assert message == "His words:\n%s\n\nThe card:\nwords of the card\n" % (
        WORDS.strip())


def test_a_message_with_page_context_puts_it_between_his_words_and_the_card():
    message = coldread.build_message(WORDS, "words of the card",
                                     page="page lines")
    assert message.index("His words:") < message.index("The page:") \
        < message.index("The card:")
    assert "page lines" in message


def test_the_card_variants_prompt_equals_the_system_prompt():
    assert coldread.find_system_prompt("card") == coldread.SYSTEM_PROMPT


def test_a_picture_variant_prompt_tells_the_reader_the_picture_is_an_image():
    for name in ("picture", "headline-picture", "full"):
        prompt = coldread.find_system_prompt(name)
        assert prompt.startswith(coldread.SYSTEM_PROMPT)
        assert "image" in prompt[len(coldread.SYSTEM_PROMPT):]
    assert "image" not in coldread.find_system_prompt("context")


def test_a_page_variant_prompt_tells_the_reader_what_the_page_section_is():
    for name in ("context", "full"):
        assert "The page:" in coldread.find_system_prompt(name)[
            len(coldread.SYSTEM_PROMPT):]
    assert "The page:" not in coldread.find_system_prompt("picture")


def test_an_unknown_variant_is_refused():
    with pytest.raises(ValueError):
        coldread.find_system_prompt("everything")


class ViewReader:
    """A stand-in runner that records the extra arguments a call carries."""

    def __init__(self):
        self.calls = []

    def __call__(self, message, **extra):
        self.calls.append((message, extra))
        return json.dumps({"meaning": "m", "steps": [], "must_know": [],
                           "understand": "yes", "could_act": "yes",
                           "unclear": []})


def test_read_card_card_variant_calls_the_runner_with_the_message_alone():
    runner = ViewReader()
    coldread.read_card(PAGE_CARDS[0], WORDS, runner=runner)
    assert len(runner.calls) == 1
    message, extra = runner.calls[0]
    assert extra == {}
    assert "The page:" not in message


def test_read_card_context_variant_passes_the_prompt_and_the_page_lines():
    runner = ViewReader()
    coldread.read_card(PAGE_CARDS[2], WORDS, runner=runner, variant="context",
                       page_title="rec-page", page_cards=PAGE_CARDS, index=2)
    message, extra = runner.calls[0]
    assert "The page:" in message and "card 3 of 3" in message
    assert extra == {"system_prompt": coldread.find_system_prompt("context")}


def test_read_card_picture_variant_passes_the_image_and_leaves_labels_out(
        tmp_path):
    image = tmp_path / "c-two.png"
    image.write_bytes(b"PNG")
    runner = ViewReader()
    coldread.read_card(PAGE_CARDS[1], WORDS, runner=runner, variant="picture",
                       image=image)
    message, extra = runner.calls[0]
    assert PICTURE_LABEL not in message
    assert "Second body sentence." in message
    assert extra["image"] == image
    assert extra["system_prompt"] == coldread.find_system_prompt("picture")


def test_read_card_headline_picture_variant_sends_no_body_text(tmp_path):
    image = tmp_path / "c-two.png"
    image.write_bytes(b"PNG")
    runner = ViewReader()
    coldread.read_card(PAGE_CARDS[1], WORDS, runner=runner,
                       variant="headline-picture", image=image)
    message, _ = runner.calls[0]
    assert "Second headline" in message
    assert "Second body sentence." not in message


def test_read_card_full_variant_holds_his_words_the_page_and_the_image(
        tmp_path):
    image = tmp_path / "c-two.png"
    image.write_bytes(b"PNG")
    runner = ViewReader()
    coldread.read_card(PAGE_CARDS[1], WORDS, runner=runner, variant="full",
                       page_title="rec-page", page_cards=PAGE_CARDS, index=1,
                       image=image)
    message, extra = runner.calls[0]
    for line in WORDS.splitlines():
        assert line in message
    assert "card 2 of 3" in message
    assert extra["image"] == image


def test_a_picture_variant_without_an_image_is_refused_before_any_call():
    runner = ViewReader()
    with pytest.raises(coldread.ColdReadError):
        coldread.read_card(PAGE_CARDS[1], WORDS, runner=runner,
                           variant="picture")
    assert runner.calls == []


def test_a_page_variant_without_the_page_cards_is_refused_before_any_call():
    runner = ViewReader()
    with pytest.raises(coldread.ColdReadError):
        coldread.read_card(PAGE_CARDS[1], WORDS, runner=runner,
                           variant="context")
    assert runner.calls == []


def test_no_view_carries_the_record_a_cited_line_or_the_glossary(tmp_path):
    image = tmp_path / "c-two.png"
    image.write_bytes(b"PNG")
    for name in coldread.VARIANTS:
        runner = ViewReader()
        coldread.read_card(PAGE_CARDS[1], WORDS, runner=runner, variant=name,
                           page_title="rec-page", page_cards=PAGE_CARDS,
                           index=1, image=image)
        message, _ = runner.calls[0]
        for planted in (RECORD_SENTENCE, CITED_SENTENCE, GLOSSARY_SENTENCE):
            assert planted not in message
        assert RECORD not in message


# ----- the picture as an image

def test_a_picture_is_rendered_to_a_png_the_size_of_its_view_box(
        tmp_path, monkeypatch):
    seen = {}

    def fake_take(target, out, width, height, wait_ms=0, full_page=False):
        seen.update(target=str(target), out=str(out), width=width,
                    height=height,
                    html=Path(str(target)).read_text(encoding="utf-8"))
        Path(out).write_bytes(b"PNG")
        return None

    monkeypatch.setattr(coldread.shot, "take", fake_take)
    out = tmp_path / "pics" / "c-two.png"
    got = coldread.render_picture(PAGE_CARDS[1], out)
    assert got == out and out.read_bytes() == b"PNG"
    assert (seen["width"], seen["height"]) == (462, 170)
    assert "<svg" in seen["html"] and PICTURE_LABEL in seen["html"]
    assert not Path(seen["target"]).exists()


def record_sizes(monkeypatch, sizes):
    """Replace the browser with a function that records each size asked for
    and writes a stand-in PNG."""
    monkeypatch.setattr(
        coldread.shot, "take",
        lambda target, out, width, height, wait_ms=0, full_page=False:
        (sizes.append((width, height)), Path(out).write_bytes(b"x")))


def test_a_view_box_in_double_quotes_gives_the_same_size(tmp_path, monkeypatch):
    sizes = []
    record_sizes(monkeypatch, sizes)
    card = make_picture_card("c-d", "H", "T", quote='"')
    coldread.render_picture(card, tmp_path / "d.png")
    assert sizes == [(462, 170)]


def test_a_card_with_no_picture_renders_nothing_and_starts_no_browser(
        tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a browser was started for a card with no picture")

    monkeypatch.setattr(coldread.shot, "take", refuse)
    assert coldread.render_picture(PAGE_CARDS[0], tmp_path / "x.png") is None
    assert not (tmp_path / "x.png").exists()


def test_a_picture_with_no_view_box_is_rendered_at_a_default_size(
        tmp_path, monkeypatch):
    sizes = []
    record_sizes(monkeypatch, sizes)
    card = make_card("c-n", "Body.", "Headline")
    card["picture"] = "<svg xmlns='http://www.w3.org/2000/svg'></svg>"
    coldread.render_picture(card, tmp_path / "n.png")
    assert sizes == [coldread.DEFAULT_PICTURE_SIZE]


# ----- the command line that sends an image

def fake_stream(result_text, is_error=False):
    lines = [json.dumps({"type": "system"}),
             json.dumps({"type": "assistant"}),
             json.dumps({"type": "result", "is_error": is_error,
                         "result": result_text})]
    return "\n".join(lines) + "\n"


def patch_launch(monkeypatch):
    monkeypatch.setattr(meaning.routinglib, "launch_command",
                        lambda family, which=None: ["claude"])
    monkeypatch.setattr(meaning.routinglib, "cli_path",
                        lambda family, which=None: "/bin/claude")


def test_an_image_call_is_blind_streams_one_user_message_and_reads_the_result(
        tmp_path, monkeypatch):
    patch_launch(monkeypatch)
    image = tmp_path / "pic.png"
    image.write_bytes(b"\x89PNGdata")
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen["cwd"] = kwargs["cwd"]
        seen["input"] = kwargs["input"]
        seen["was_empty"] = list(Path(kwargs["cwd"]).iterdir()) == []
        return subprocess.CompletedProcess(argv, 0, fake_stream("the answer"),
                                           "")

    monkeypatch.setattr(meaning.subprocess, "run", fake_run)
    answer = REAL_RUN_CLAUDE("the message", image=image, model="sonnet",
                             system_prompt="my prompt")
    assert answer == "the answer"
    argv = seen["argv"]
    for flag in ("-p", "--strict-mcp-config", "--no-session-persistence",
                 "--disable-slash-commands", "--verbose"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--system-prompt") + 1] == "my prompt"
    assert argv[argv.index("--input-format") + 1] == "stream-json"
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    lines = seen["input"].splitlines()
    assert len(lines) == 1
    sent = json.loads(lines[0])
    assert sent["type"] == "user" and sent["message"]["role"] == "user"
    blocks = sent["message"]["content"]
    kinds = [block["type"] for block in blocks]
    assert sorted(kinds) == ["image", "text"]
    picture = [b for b in blocks if b["type"] == "image"][0]["source"]
    assert picture["type"] == "base64" and picture["media_type"] == "image/png"
    assert base64.b64decode(picture["data"]) == b"\x89PNGdata"
    assert [b for b in blocks if b["type"] == "text"][0]["text"] \
        == "the message"
    assert seen["was_empty"]
    assert not Path(seen["cwd"]).exists()
    assert Path(__file__).resolve().parents[3] not in Path(
        seen["cwd"]).resolve().parents


def test_an_image_call_that_reports_an_error_raises_in_plain_words(
        tmp_path, monkeypatch):
    patch_launch(monkeypatch)
    image = tmp_path / "pic.png"
    image.write_bytes(b"x")
    monkeypatch.setattr(
        meaning.subprocess, "run",
        lambda argv, **kw: subprocess.CompletedProcess(
            argv, 0, fake_stream("boom", is_error=True), ""))
    with pytest.raises(meaning.MeaningError):
        REAL_RUN_CLAUDE("m", image=image)


def test_an_image_call_with_no_result_line_raises(tmp_path, monkeypatch):
    patch_launch(monkeypatch)
    image = tmp_path / "pic.png"
    image.write_bytes(b"x")
    monkeypatch.setattr(
        meaning.subprocess, "run",
        lambda argv, **kw: subprocess.CompletedProcess(
            argv, 0, json.dumps({"type": "system"}) + "\nnot json\n", ""))
    with pytest.raises(meaning.MeaningError):
        REAL_RUN_CLAUDE("m", image=image)


def test_an_image_call_that_exits_nonzero_raises(tmp_path, monkeypatch):
    patch_launch(monkeypatch)
    image = tmp_path / "pic.png"
    image.write_bytes(b"x")
    monkeypatch.setattr(
        meaning.subprocess, "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "bad"))
    with pytest.raises(meaning.MeaningError):
        REAL_RUN_CLAUDE("m", image=image)


def test_an_image_of_an_unknown_file_type_raises_before_any_process_starts(
        tmp_path, monkeypatch):
    patch_launch(monkeypatch)
    image = tmp_path / "pic.bmp"
    image.write_bytes(b"x")

    def refuse(*args, **kwargs):
        raise AssertionError("a process started")

    monkeypatch.setattr(meaning.subprocess, "run", refuse)
    with pytest.raises(meaning.MeaningError):
        REAL_RUN_CLAUDE("m", image=image)


def test_an_image_that_cannot_be_read_raises_before_any_process_starts(
        tmp_path, monkeypatch):
    patch_launch(monkeypatch)

    def refuse(*args, **kwargs):
        raise AssertionError("a process started")

    monkeypatch.setattr(meaning.subprocess, "run", refuse)
    with pytest.raises(meaning.MeaningError):
        REAL_RUN_CLAUDE("m", image=tmp_path / "missing.png")


def test_the_model_and_prompt_are_named_never_taken_by_position():
    with pytest.raises(TypeError):
        REAL_RUN_CLAUDE("m", "image.png")


def test_a_text_call_with_a_model_and_prompt_changes_only_those_flags(
        monkeypatch):
    patch_launch(monkeypatch)
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen["input"] = kwargs["input"]
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    monkeypatch.setattr(meaning.subprocess, "run", fake_run)
    REAL_RUN_CLAUDE("the message", model="opus", system_prompt="p")
    argv = seen["argv"]
    assert argv[argv.index("--model") + 1] == "opus"
    assert argv[argv.index("--system-prompt") + 1] == "p"
    assert "--input-format" not in argv
    assert seen["input"] == "the message"


def test_a_model_error_inside_a_view_run_becomes_a_reader_error():
    def fail_with_model_error(message, **extra):
        raise meaning.MeaningError("the model did not answer")

    with pytest.raises(coldread.ColdReadError):
        coldread.read_card(PAGE_CARDS[0], WORDS, runner=fail_with_model_error)


def test_unclear_points_in_a_picture_view_keep_the_headline_and_picture_words_only(
        tmp_path):
    card = make_picture_card("c-q", "Retry headline", "Hidden body sentence.",
                             quote='"')
    image = tmp_path / "c-q.png"
    image.write_bytes(b"PNG")

    class Quoting(ViewReader):
        def __call__(self, message, **extra):
            return json.dumps({
                "meaning": "m", "steps": [], "must_know": [],
                "understand": "partly", "could_act": "no",
                "unclear": ["Retry headline", PICTURE_LABEL,
                            "Hidden body sentence."]})

    got = coldread.read_card(card, WORDS, runner=Quoting(),
                             variant="headline-picture", image=image)
    assert got["unclear"] == ["Retry headline", PICTURE_LABEL]


def test_unclear_points_in_a_page_view_never_quote_another_cards_headline():
    class Quoting(ViewReader):
        def __call__(self, message, **extra):
            return json.dumps({
                "meaning": "m", "steps": [], "must_know": [],
                "understand": "partly", "could_act": "no",
                "unclear": ["Third headline", "Second body sentence."]})

    got = coldread.read_card(PAGE_CARDS[1], WORDS, runner=Quoting(),
                             variant="context", page_title="p",
                             page_cards=PAGE_CARDS, index=1)
    assert got["unclear"] == ["Second body sentence."]


def test_a_view_box_of_zero_size_is_rendered_at_the_default_size(
        tmp_path, monkeypatch):
    sizes = []
    record_sizes(monkeypatch, sizes)
    card = make_card("c-z", "Body.", "Headline")
    card["picture"] = "<svg viewBox='0 0 0 0'></svg>"
    coldread.render_picture(card, tmp_path / "z.png")
    assert sizes == [coldread.DEFAULT_PICTURE_SIZE]
