"""Tests of `score.py`: the pass rule, the token caps and the repair stop rule
of the animation engine trial, from fixture measurements.

The pass rule is fixed in `score.py` before any run: an engine passes when its
page opens from disk with no network request, plays, replays and pauses in
both hosts, keeps a note on its card, an agent writes all three contents from
code alone, and its licence is open source. A note leaving a moving element is
recorded and never fails an engine.
"""

import copy

import pytest

import score

HOSTS = ("file", "served")
CONTENTS = ("process", "change", "flow")


def host_ok():
    return {"opens": True, "network_requests": 0, "plays": True, "replays": True,
            "pauses": True, "first_frame_seconds": 0.4, "reduced_motion_last_step": True}


def run_of(tokens, built=True, rounds=1):
    """One writing run: `rounds` rounds, the first holding all `tokens`."""
    return {"built": built,
            "rounds": [{"input_tokens": tokens // 2, "output_tokens": tokens - tokens // 2, "error": None}
                       for _ in range(rounds)]}


def engine(name="waapi", tokens=1000, **changes):
    record = {
        "engine": name,
        "license": "MIT",
        "open_source": True,
        "editor_only": False,
        "hosts": {host: {content: host_ok() for content in CONTENTS} for host in HOSTS},
        "note": {content: {"saves": True, "stays_on_card": True, "stays_on_moving_element": True}
                 for content in CONTENTS},
        "writing": {content: [run_of(tokens), run_of(tokens)] for content in CONTENTS},
        "still_tokens": {content: [500, 500] for content in CONTENTS},
    }
    record.update(changes)
    return record


def failing(record, *path, value):
    """A copy of `record` with the nested key at `path` set to `value`."""
    changed = copy.deepcopy(record)
    target = changed
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return changed


def test_an_engine_meeting_every_rule_passes():
    result = score.judge_engine(engine())
    assert result["passes"] is True
    assert result["failures"] == []


@pytest.mark.parametrize("host", HOSTS)
@pytest.mark.parametrize("measure", ["opens", "plays", "replays", "pauses"])
def test_an_engine_failing_one_playback_measure_in_one_host_fails(host, measure):
    record = failing(engine(), "hosts", host, "flow", measure, value=False)
    result = score.judge_engine(record)
    assert result["passes"] is False
    assert any(host in failure and measure in failure for failure in result["failures"])


def test_a_page_making_one_network_request_fails_the_engine():
    record = failing(engine(), "hosts", "file", "process", "network_requests", value=1)
    result = score.judge_engine(record)
    assert result["passes"] is False
    assert any("network" in failure for failure in result["failures"])


def test_a_note_that_does_not_save_fails_the_engine():
    result = score.judge_engine(failing(engine(), "note", "change", "saves", value=False))
    assert result["passes"] is False


def test_a_note_that_leaves_its_card_fails_the_engine():
    result = score.judge_engine(failing(engine(), "note", "change", "stays_on_card", value=False))
    assert result["passes"] is False
    assert any("card" in failure for failure in result["failures"])


def test_an_engine_that_needs_an_editor_app_fails_even_with_perfect_playback():
    result = score.judge_engine(engine(editor_only=True))
    assert result["passes"] is False
    assert any("editor" in failure for failure in result["failures"])


def test_a_closed_licence_fails_the_engine():
    result = score.judge_engine(engine(open_source=False, license="proprietary"))
    assert result["passes"] is False
    assert any("licence" in failure for failure in result["failures"])


def test_a_note_leaving_a_moving_element_is_recorded_and_does_not_fail():
    record = failing(engine(), "note", "process", "stays_on_moving_element", value=False)
    result = score.judge_engine(record)
    assert result["passes"] is True
    assert result["moving_element_note_lost"] == ["process"]


def test_a_moving_element_note_never_measured_is_not_recorded_as_lost():
    record = failing(engine(), "note", "process", "stays_on_moving_element", value=None)
    assert score.judge_engine(record)["moving_element_note_lost"] == []


def test_an_engine_whose_agent_could_not_write_one_content_in_either_run_fails():
    record = failing(engine(), "writing", "flow", value=[run_of(900, built=False), run_of(900, built=False)])
    result = score.judge_engine(record)
    assert result["passes"] is False
    assert any("flow" in failure for failure in result["failures"])


def test_one_content_written_in_one_of_two_runs_counts_as_written():
    record = failing(engine(), "writing", "flow", value=[run_of(900, built=False), run_of(900)])
    assert score.judge_engine(record)["passes"] is True


def test_a_content_never_attempted_fails_the_engine():
    record = engine()
    del record["writing"]["change"]
    result = score.judge_engine(record)
    assert result["passes"] is False
    assert any("change" in failure for failure in result["failures"])


def test_a_host_never_measured_fails_the_engine():
    record = engine()
    del record["hosts"]["served"]
    assert score.judge_engine(record)["passes"] is False


def test_tokens_of_a_run_add_every_round_input_and_output():
    run = {"built": True, "rounds": [{"input_tokens": 100, "output_tokens": 40, "error": "x"},
                                     {"input_tokens": 120, "output_tokens": 30, "error": None}]}
    assert score.run_tokens(run) == 290


def test_tokens_per_animation_is_the_median_of_the_built_runs_of_every_content():
    record = engine(writing={"process": [run_of(1000), run_of(3000)],
                             "change": [run_of(2000), run_of(9000, built=False)],
                             "flow": [run_of(500), run_of(700)]})
    assert score.tokens_per_animation(record) == 1000


def test_tokens_per_animation_is_none_when_no_run_built():
    record = engine(writing={content: [run_of(1000, built=False)] for content in CONTENTS})
    assert score.tokens_per_animation(record) is None


def test_the_answer_is_the_passing_engine_with_the_fewest_tokens():
    cheap = engine("waapi", tokens=800)
    dear = engine("theatre", tokens=2400)
    broken = failing(engine("lottie", tokens=100), "hosts", "file", "flow", "plays", value=False)
    answer = score.pick_answer([dear, broken, cheap])
    assert answer["engine"] == "waapi"
    assert [row["engine"] for row in answer["passing"]] == ["waapi", "theatre"]
    assert answer["failing"] == ["lottie"]


def test_when_no_engine_passes_the_answer_says_so_and_names_rendered_video():
    answer = score.pick_answer([engine(editor_only=True), failing(engine(), "note", "flow", "saves", value=False)])
    assert answer["engine"] is None
    assert "rendered video" in answer["text"]


def test_a_tie_in_tokens_goes_to_the_engine_named_first_alphabetically():
    answer = score.pick_answer([engine("theatre", tokens=1000), engine("lottie", tokens=1000)])
    assert answer["engine"] == "lottie"


def test_the_cap_is_twice_the_still_picture_when_that_is_lower_than_the_median():
    record = engine(tokens=5000, still_tokens={content: [500, 700] for content in CONTENTS})
    cap = score.small_flow_cap(record)
    assert cap == 1200


def test_the_cap_is_the_engines_median_when_that_is_lower_than_twice_the_still():
    record = engine(tokens=900, still_tokens={content: [2000, 2000] for content in CONTENTS})
    assert score.small_flow_cap(record) == 900


def test_the_cap_uses_the_stills_of_the_small_flow_card_only():
    record = engine(tokens=50000)
    record["still_tokens"] = {"process": [9000, 9000], "change": [9000, 9000], "flow": [400, 600]}
    assert score.small_flow_cap(record) == 1000


def test_repair_stops_when_the_same_error_comes_back_twice():
    assert score.should_stop_repair(["boom at line 3"]) is False
    assert score.should_stop_repair(["boom at line 3", "other"]) is False
    assert score.should_stop_repair(["boom at line 3", "other", "boom at line 3"]) is True


def test_repair_compares_errors_without_their_line_and_column_numbers():
    assert score.should_stop_repair(["TypeError: x is not a function (a.js:10:5)",
                                     "TypeError: x is not a function (a.js:22:9)"]) is True


def test_repair_stops_at_the_round_ceiling_even_when_every_error_differs():
    errors = [chr(97 + n) * 4 for n in range(score.MAX_REPAIR_ROUNDS)]
    assert score.should_stop_repair(errors) is True
    assert score.should_stop_repair(errors[:-1]) is False


def test_a_build_that_passed_has_no_error_to_stop_on():
    assert score.should_stop_repair([]) is False


def test_repair_cost_lists_the_tokens_and_rounds_each_repair_took():
    record = engine(writing={
        "process": [{"built": True, "rounds": [
            {"input_tokens": 100, "output_tokens": 50, "error": "e1"},
            {"input_tokens": 130, "output_tokens": 40, "error": None}]}, run_of(300)],
        "change": [run_of(300), run_of(300)],
        "flow": [run_of(300), run_of(300)]})
    cost = score.repair_cost(record)
    assert cost["runs_repaired"] == 1
    assert cost["rounds_of_repair"] == [1]
    assert cost["tokens_of_repair"] == [170]
    assert cost["median_tokens_of_repair"] == 170


def test_repair_cost_is_empty_when_nothing_needed_repair():
    cost = score.repair_cost(engine())
    assert cost["runs_repaired"] == 0
    assert cost["median_tokens_of_repair"] is None


def test_the_pass_rule_text_is_part_of_the_module_so_it_is_fixed_before_any_run():
    assert "no network request" in score.PASS_RULE
    assert "licence" in score.PASS_RULE


def test_a_rendered_baseline_is_judged_but_never_picked_as_the_engine():
    video = engine("manim", tokens=100, kind="rendered")
    script = engine("theatre", tokens=5000)
    answer = score.pick_answer([video, script])
    assert answer["engine"] == "theatre"
    assert [row["engine"] for row in answer["passing"]] == ["theatre"]
    assert answer["rendered_baseline"] == [{"engine": "manim", "passes": True, "tokens_per_animation": 100}]


def test_when_only_the_rendered_baseline_passes_no_engine_is_picked():
    answer = score.pick_answer([engine("manim", kind="rendered"), engine("waapi", editor_only=True)])
    assert answer["engine"] is None
    assert answer["rendered_baseline"][0]["passes"] is True
