"""Tests that run the review state list (`plugin/obsidian/compass-review/machine.js`)
against the code that reads and writes a review's files.

Fixed layer: for every move of the table (an event and one of its source states)
one test reaches the source state by the shortest path of calls, fires the event
and asserts the part reads the table's target; for every refused pair (a state of a
file-read part and an action it does not allow) one test asserts that
`reviewlib.review_state` lists the refusal with a reason of the table and that the
call is refused and writes nothing.

Random layer: a Hypothesis state machine calls the library at random, moves a model
by the table's events and asserts after every call that the file-read parts of
`review_state` equal the model, that the allowed actions are the ones the table's
states allow, and that every saved send is answered or shown as unanswered.

A move or refusal the code does not carry out is in `TRANSITION_GAPS` or
`REFUSAL_GAPS` with its reason. The test of a gap entry is marked
`xfail(raises=DefectShown, strict=True)`: it reports as expected-failed with the
reason while the code lacks the behaviour, and fails once the code has it, until
the entry is removed. Moves of a live part (the agent, the connection, the page,
the tab) and live states of the send part are in the list because no review file
or call of the library shows them.

Adversarial themes: a table move the code does not make, a refusal the code
accepts, a refusal that writes before it refuses, a state no path of calls
reaches, a stale gap entry that names a move the table does not hold, a model that
asks the table for a move from the wrong state, a fault injected into the library
that the fixed layer and the random layer must each catch, and a missing
Hypothesis install that must name the file listing the test packages.
"""

import contextlib
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from commands import review as review_command  # noqa: E402
from tests import review_model  # noqa: E402
from tests.review_browser import DefectShown  # noqa: E402

MACHINE = reviewlib.load_machine()

LIVE_PART_REASONS = {
    "agent": "the agent's side is held by a waiting command and a session, which leave no review file",
    "connection": "the link between a page, the service and its address lives in the page and the service, "
                  "and no review file records it",
    "page": "the page's own memory (typed notes, the page version it holds, a reload and its replay) is in the "
            "page, and no review file records it",
    "tab": "which browser tab holds a review is service memory, and no review file records it",
}
SENDING = "the press and the state `sending` live in the page and the service until the send is saved; no file shows them"
SEND_REFUSED = "the state `refused` lives in the page; no file shows a send that failed or a repeat of one"
SAVED_UNHEARD = ("a waiting command leaves no file, so no review file tells a send nobody listens for from one a "
                 "waiting command is about to take")
SEND_STOPPED = ("the status of an agent whose session ended is not recorded, so no file tells a gone agent from one "
                "that is still working")
TOURING = "the state `touring` is page memory; no file records a tour that is stored and not yet seen"
NEXT_VERSION_OPENED_BY_THE_PAGE = "moving to the next version is a page action that no review file records"
CLOSE_NEEDS_ANSWERS = ("`reviewlib.close` writes the closed mark only once every document is answered and otherwise "
                       "returns the documents still waiting; the table closes the review from this state")
NEWER_REVIEW_LEAVES_IT = ("a newer review of the same documents leaves a review that still waits reading as it was; the "
                          "command withdraws it or moves one document, and the library never reads it as replaced")
SEND_WITHOUT_NOTES = ("`write_send` saves a send that names no notes; only the page's greyed button stops it")
VERDICT_WHILE_WORKING = ("`answer_document` and the service's answer route do not look at a send under way; only the "
                         "page greys the buttons")
RIVAL_ANSWER = ("answer files record no surface, so a write that replaces another surface's answer cannot be told "
                "from the human's revision")
SEND_ACCEPTED_AGAIN = "`write_send` saves a send while another is outstanding, and while the review has ended"
NOTE_ACCEPTED_ENDED = "`save_page_notes` writes notes into a review that ended"
VERDICT_ACCEPTED_WORKING = "`answer_document` writes an answer while a send is under way"
OPEN_QUESTIONS_AT_THE_SERVICE = ("the service's verdict and done routes refuse while a page holds a question with no "
                                 "answer; `answer_document` and `finish` read no page")

TRANSITION_GAPS = {
    ("close_command", "requested"): CLOSE_NEEDS_ANSWERS,
    ("close_command", "open"): CLOSE_NEEDS_ANSWERS,
    ("close_command", "part_answered"): CLOSE_NEEDS_ANSWERS,
    ("newer_review", "requested"): NEWER_REVIEW_LEAVES_IT,
    ("newer_review", "open"): NEWER_REVIEW_LEAVES_IT,
    ("newer_review", "part_answered"): NEWER_REVIEW_LEAVES_IT,
    ("send_pressed", "idle"): SENDING,
    ("send_pressed", "done"): SENDING,
    ("send_pressed", "touring"): TOURING,
    ("send_pressed", "refused"): SEND_REFUSED,
    ("send_pressed", "stopped"): SEND_STOPPED,
    ("save_without_listener", "sending"): SAVED_UNHEARD,
    ("send_failed", "sending"): SEND_REFUSED,
    ("reload_during_send", "sending"): SEND_REFUSED,
    ("repeat_send_kept_once", "refused"): SEND_REFUSED,
    ("send_back_on", "refused"): SEND_REFUSED,
    ("listener_lost", "saved_waiting"): SAVED_UNHEARD,
    ("waiter_takes_send", "saved_unheard"): SAVED_UNHEARD,
    ("stale_done_ignored", "saved_unheard"): SAVED_UNHEARD,
    ("send_stranded", "saved_unheard"): SAVED_UNHEARD,
    ("reload_keeps_send", "saved_unheard"): SAVED_UNHEARD,
    ("agent_done", "stopped"): SEND_STOPPED,
    ("agent_stopped", "taken"): SEND_STOPPED,
    ("agent_stopped", "working"): SEND_STOPPED,
    ("agent_returns", "stopped"): SEND_STOPPED,
    ("send_stranded", "stopped"): SEND_STOPPED,
    ("reload_keeps_send", "stopped"): SEND_STOPPED,
    ("tour_starts", "done"): TOURING,
    ("tour_ends", "touring"): TOURING,
    ("send_refused_nothing", "idle"): SEND_WITHOUT_NOTES,
    ("send_refused_nothing", "done"): SEND_WITHOUT_NOTES,
    ("rival_answer_refused", "unanswered"): RIVAL_ANSWER,
    ("rival_answer_refused", "approved"): RIVAL_ANSWER,
    ("rival_answer_refused", "changes"): RIVAL_ANSWER,
    ("answer_refused_working", "unanswered"): VERDICT_WHILE_WORKING,
    ("answer_refused_working", "approved"): VERDICT_WHILE_WORKING,
    ("answer_refused_working", "changes"): VERDICT_WHILE_WORKING,
    ("next_opened", "next_ready"): NEXT_VERSION_OPENED_BY_THE_PAGE,
    ("approve_refused_open_questions", "unanswered"): OPEN_QUESTIONS_AT_THE_SERVICE,
    ("approve_refused_open_questions", "changes"): OPEN_QUESTIONS_AT_THE_SERVICE,
    ("finish_refused_open_questions", "requested"): OPEN_QUESTIONS_AT_THE_SERVICE,
    ("finish_refused_open_questions", "open"): OPEN_QUESTIONS_AT_THE_SERVICE,
    ("finish_refused_open_questions", "part_answered"): OPEN_QUESTIONS_AT_THE_SERVICE,
    ("finish_refused_open_questions", "all_answered"): OPEN_QUESTIONS_AT_THE_SERVICE,
}
TRANSITION_GAPS.update({
    (event["id"], source): LIVE_PART_REASONS[event["part"]]
    for event in MACHINE["events"] if event["part"] in LIVE_PART_REASONS for source in event["from"]})

# Gaps where a call of the library exists and does not do what the table says; the
# random layer never calls these moves. The other gaps are moves no file shows.
CODE_GAPS = {pair for pair, reason in TRANSITION_GAPS.items() if reason in (
    CLOSE_NEEDS_ANSWERS, NEWER_REVIEW_LEAVES_IT, SEND_WITHOUT_NOTES, RIVAL_ANSWER, VERDICT_WHILE_WORKING)}

REFUSAL_GAPS = {
    ("lifecycle", "closed", "send"): SEND_ACCEPTED_AGAIN,
    ("lifecycle", "replaced", "send"): SEND_ACCEPTED_AGAIN,
    ("lifecycle", "closed", "note"): NOTE_ACCEPTED_ENDED,
    ("lifecycle", "replaced", "note"): NOTE_ACCEPTED_ENDED,
    ("send", "sending", "send"): SENDING,
    ("send", "sending", "approve"): SENDING,
    ("send", "sending", "changes"): SENDING,
    ("send", "sending", "finish"): SENDING,
    ("send", "saved_unheard", "send"): SAVED_UNHEARD,
    ("send", "saved_unheard", "approve"): SAVED_UNHEARD,
    ("send", "saved_unheard", "changes"): SAVED_UNHEARD,
    ("send", "saved_waiting", "send"): SEND_ACCEPTED_AGAIN,
    ("send", "taken", "send"): SEND_ACCEPTED_AGAIN,
    ("send", "working", "send"): SEND_ACCEPTED_AGAIN,
    ("send", "saved_waiting", "approve"): VERDICT_ACCEPTED_WORKING,
    ("send", "taken", "approve"): VERDICT_ACCEPTED_WORKING,
    ("send", "working", "approve"): VERDICT_ACCEPTED_WORKING,
    ("send", "saved_waiting", "changes"): VERDICT_ACCEPTED_WORKING,
    ("send", "taken", "changes"): VERDICT_ACCEPTED_WORKING,
    ("send", "working", "changes"): VERDICT_ACCEPTED_WORKING,
}

# Changes of the file-read parts the table lists no event for; the model asks
# for each one by name.
TABLE_HOLES = {}

# Moves a run of the random layer reaches.
RANDOM_LAYER_REACHES = {
    ("page_claims", "requested"), ("first_answer", "open"), ("last_answer", "part_answered"),
    ("send_pressed", "idle"), ("save_with_listener", "sending"), ("waiter_takes_send", "saved_waiting"),
    ("agent_working", "taken"), ("agent_done", "taken"), ("finish_pressed", "all_answered"),
    ("last_changes_approved", "preparing"),
    ("answer_written", "idle"), ("waiter_takes_answer", "saved_waiting"),
    ("send_stranded", "saved_waiting"), ("newer_review", "all_answered"), ("close_command", "all_answered"),
    ("cancelled", "requested"),
}

TRANSITIONS = review_model.transition_pairs(MACHINE)
REFUSALS = review_model.refused_pairs(MACHINE)


def known_gap(reason):
    return pytest.mark.xfail(raises=DefectShown, strict=True, reason=reason)


@contextlib.contextmanager
def shown(reason):
    """Report what a failing move or refusal observed as `DefectShown`, with the
    reason the gap list gives; other errors stay errors."""
    try:
        yield
    except review_model.Undrivable as error:
        raise DefectShown(f"{reason} ({error})") from None
    except AssertionError as error:
        raise DefectShown(f"{reason}; observed: {error}") from None


def params(pairs, gaps, name):
    return [pytest.param(*pair, id=name(pair), marks=[known_gap(gaps[pair])] if pair in gaps else [])
            for pair in pairs]


@pytest.mark.parametrize(("event", "source"), params(TRANSITIONS, TRANSITION_GAPS, lambda p: f"{p[0]}-from-{p[1]}"))
def test_a_move_of_the_table_is_made_by_the_code(event, source):
    gap = TRANSITION_GAPS.get((event, source))
    if gap is None:
        review_model.run_transition(event, source)
        return
    with shown(gap):
        review_model.run_transition(event, source)


@pytest.mark.parametrize(("part", "state", "action"),
                         params(REFUSALS, REFUSAL_GAPS, lambda p: f"{p[0]}-{p[1]}-refuses-{p[2]}"))
def test_an_action_a_state_does_not_allow_is_refused_and_writes_nothing(part, state, action):
    gap = REFUSAL_GAPS.get((part, state, action))
    if gap is None:
        review_model.run_refusal(part, state, action)
        return
    with shown(gap):
        review_model.run_refusal(part, state, action)


def test_every_move_of_the_table_is_fired_by_a_test_or_in_the_gap_list():
    every = set(TRANSITIONS)
    gaps = set(TRANSITION_GAPS)
    assert not gaps - every, f"the gap list names moves the table does not hold: {sorted(gaps - every)}"
    fired = every - gaps
    undriven = sorted(pair for pair in fired if review_model.driver_for(*pair) is None)
    assert not undriven, f"no call fires these moves and the gap list does not name them: {undriven}"
    assert len(fired) + len(gaps) == len(every)
    assert fired | gaps == every and not fired & gaps


def test_every_refused_pair_of_the_table_is_asserted_by_a_test_or_in_the_gap_list():
    every = set(REFUSALS)
    gaps = set(REFUSAL_GAPS)
    assert not gaps - every, f"the gap list names refusals the table does not hold: {sorted(gaps - every)}"
    assert len(every - gaps) + len(gaps) == len(every)


def test_every_gap_entry_has_a_reason_and_every_driver_names_a_move_of_the_table():
    assert all(reason.strip() for reason in [*TRANSITION_GAPS.values(), *REFUSAL_GAPS.values()])
    for event_id, driver in review_model.DRIVERS.items():
        event = next((e for e in MACHINE["events"] if e["id"] == event_id), None)
        assert event is not None, f"a driver is written for {event_id}, which the table does not hold"
        assert set(driver.sources or event["from"]) <= set(event["from"]), f"{event_id} names a source it lacks"


def test_a_part_whose_state_lives_in_a_running_page_or_agent_has_no_move_fired_by_a_test():
    live = {pair for pair in TRANSITIONS
            if next(e for e in MACHINE["events"] if e["id"] == pair[0])["part"] in LIVE_PART_REASONS}
    assert live <= set(TRANSITION_GAPS)
    assert not [pair for pair in live if review_model.driver_for(*pair)]


def test_a_move_that_the_code_does_not_make_is_reported_and_one_it_makes_is_not():
    with pytest.raises(DefectShown, match="a newer review of the same documents"):
        with shown(NEWER_REVIEW_LEAVES_IT):
            review_model.run_transition("newer_review", "open")
    review_model.run_transition("newer_review", "all_answered")


def test_a_fault_in_the_hand_on_of_a_send_is_caught_by_the_fixed_layer():
    with mock.patch.object(review_command, "_hand_send", lambda *args: True):
        with pytest.raises(AssertionError, match="the table says 'taken'"):
            review_model.run_transition("waiter_takes_send", "saved_waiting")


def test_a_refusal_that_writes_before_it_refuses_is_caught():
    world = review_model.ReviewWorld(1)
    try:
        def write_then_refuse():
            world.claim()
            raise reviewlib.AnswerRefused("closed", "the review is closed")

        with pytest.raises(AssertionError, match="refused and still changed"):
            world.attempt(lambda: None, write_then_refuse)
    finally:
        world.close_scratch()


def test_a_path_that_does_not_reach_its_state_is_a_broken_test_and_not_a_defect():
    with mock.patch.dict(review_model.PATHS, {("send", "taken"): []}):
        with pytest.raises(review_model.SetupBroken):
            with shown("a reason"):
                review_model.run_transition("agent_working", "taken")


def test_the_model_refuses_a_move_from_a_state_the_table_does_not_list():
    model = review_model.TableModel(MACHINE, 2)
    with pytest.raises(review_model.ModelError, match="last_answer fires from"):
        model.fire("last_answer")
    with pytest.raises(review_model.ModelError, match="the table has no event"):
        model.derive("next", "no_next")


def test_a_withdrawn_review_lists_no_document_and_no_next_version():
    world = review_model.ReviewWorld(2)
    try:
        world.cancel()
        assert world.parts() == {"lifecycle": "withdrawn", "send": "idle", "answer": "idle", "verdict": [],
                                 "next": "no_next"}
    finally:
        world.close_scratch()


def test_hypothesis_is_importable_and_listed_in_the_requirements_file():
    review_model.require_hypothesis()
    listed = review_model.REQUIREMENTS.read_text(encoding="utf-8").lower()
    assert review_model.REQUIREMENTS.name == "requirements-test.txt"
    assert "hypothesis" in listed


def test_a_missing_hypothesis_fails_with_the_name_of_the_requirements_file():
    def missing(name):
        raise ImportError(f"No module named {name!r}")

    with pytest.raises(AssertionError, match="requirements-test.txt"):
        review_model.require_hypothesis(missing)


def test_random_calls_leave_the_files_reading_as_the_table_says():
    review_model.require_hypothesis()
    machine = review_model.make_machine(CODE_GAPS, set(TABLE_HOLES))
    review_model.run_machine(machine, examples=60, steps=30)
    assert RANDOM_LAYER_REACHES <= machine.reached, sorted(RANDOM_LAYER_REACHES - machine.reached)
    assert not machine.reached & CODE_GAPS


def test_the_random_layer_catches_a_send_read_as_waiting_when_it_is_taken():
    review_model.require_hypothesis()
    real = reviewlib._send_state

    def waiting_when_taken(*args, **kwargs):
        state = real(*args, **kwargs)
        return "saved_waiting" if state == "taken" else state

    machine = review_model.make_machine(CODE_GAPS, set(TABLE_HOLES))
    with mock.patch.object(reviewlib, "_send_state", waiting_when_taken):
        with pytest.raises(AssertionError):
            review_model.run_machine(machine, examples=40, steps=30, shrink=False)
