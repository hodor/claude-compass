"""Tests for the measured size of Compass command output in
`compassapi.tokens`: a result that is the only new text between two requests of
one file, besides the earlier request's own reply, takes the growth of the
prompt as its tokens instead of a share by characters. Every session file here
is invented in a temporary folder, with sizes chosen so that the characters of
a result and its measured tokens differ and each expected figure can be written
down."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sessionslib  # noqa: E402
from compassapi import parts, tokens  # noqa: E402

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
SONNET = "claude-sonnet-5-5"

COMPASS = parts.GROUP_COMPASS
OTHER = parts.GROUP_OTHER
REVIEW = "command review"
COVERAGE = "command coverage"
SYSTEM = "Claude Code's system prompt"
TOOL_CALLS = "tool calls"
TOOL_RESULTS = "tool results"

CALL = {"command": "python .claude/cli/compass review notes"}
OTHER_CALL = {"command": "python .claude/cli/compass review other-notes"}
COVERAGE_CALL = {"command": "python .claude/cli/compass coverage plan"}
SHELL_CALL = {"command": "ls"}
SEARCH_CALL = {"pattern": "needle"}
CALL_CHARS = len(json.dumps(CALL))
OTHER_CALL_CHARS = len(json.dumps(OTHER_CALL))
COVERAGE_CALL_CHARS = len(json.dumps(COVERAGE_CALL))
SHELL_CALL_CHARS = len(json.dumps(SHELL_CALL))
SEARCH_CALL_CHARS = len(json.dumps(SEARCH_CALL))

# The first request writes a 100 character prompt and replies with 7 tokens.
# The second request reads that prompt and takes in 20 + 117 tokens: the 7 of
# the reply and 130 for the result of 400 characters, whose measure is
# 237 - 100 - 7.
RESULT_CHARS = 400
FIRST_PROMPT = 100
FIRST_OUT = 7
SECOND = dict(inp=20, read=100, write=117)
MEASURED = 130


def stamp(seconds=0):
    return (NOW - timedelta(days=1, seconds=seconds)).isoformat().replace(
        "+00:00", "Z")


def write_lines(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(
        line if isinstance(line, str) else json.dumps(line) for line in lines)
    path.write_text(body + "\n", encoding="utf-8")
    return path


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    project = tmp_path / "secret-project-5521"
    (project / ".compass").mkdir(parents=True)
    folder = sessionslib.transcripts_dir(project)
    folder.mkdir(parents=True)
    return {"root": tmp_path, "project": project, "folder": folder}


def read(world, **kwargs):
    kwargs.setdefault("now", NOW)
    return tokens.read_project(world["project"], **kwargs)


# ----- record builders

def shape(shape_hash, system_chars):
    return {"type": "api-request-shape", "shapeHash": shape_hash,
            "timestamp": stamp(100),
            "shape": {"system": [{"type": "text", "text": "s" * system_chars}],
                      "tools": []}}


def api_call(request_id, shape_hash):
    return {"type": "api-request", "id": request_id, "shapeHash": shape_hash,
            "timestamp": stamp(100)}


def say(msg, seconds, ref, blocks=None, model=SONNET, inp=0, out=0, read=0,
        write=0):
    return {
        "type": "assistant", "timestamp": stamp(seconds), "requestRef": ref,
        "requestId": "req-" + msg,
        "message": {
            "id": msg, "model": model,
            "content": blocks if blocks is not None else [],
            "usage": {"input_tokens": inp, "output_tokens": out,
                      "cache_read_input_tokens": read,
                      "cache_creation_input_tokens": write}}}


def text(chars):
    return {"type": "text", "text": "t" * chars}


def typed(chars, seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": "u" * chars}}


def attach(kind, chars, seconds=50, **fields):
    record = {"type": "attachment", "timestamp": stamp(seconds),
              "attachment": dict(type=kind, **fields)}
    if chars:
        record["rendered"] = [{"content": "x" * chars}]
    return record


def tool_use(block_id, name, tool_input):
    return {"type": "tool_use", "id": block_id, "name": name,
            "input": tool_input}


def result(block_id, chars, seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": block_id,
                 "content": "r" * chars}]}}


def compaction(seconds=0):
    return {"type": "system", "subtype": "compact_boundary",
            "timestamp": stamp(seconds)}


def hook_text(chars=70, seconds=84):
    return attach("hook_additional_context", chars, seconds,
                  content=["Compass conventions for some/file.py:\nCONV-001"])


# ----- reading the split

def part_of(reading, group, part):
    for row in reading.by_part:
        if row["group"] == group and row["part"] == part:
            return row
    return None


def tokens_of(reading, group, part):
    row = part_of(reading, group, part)
    return row["tokens"] if row else {
        "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0}


def new_tokens(reading, group, part):
    """The input and cache-write tokens of a part."""
    found = tokens_of(reading, group, part)
    return found["input"] + found["cache_write"]


def assert_adds_up(reading):
    totals = reading.totals
    exact = {"input": totals["input"], "output": totals["output"],
             "cache_read": totals["cache_read"],
             "cache_write": totals["cache_write"] + totals["cache_write_1h"]}
    for kind, value in exact.items():
        assert sum(r["tokens"][kind] for r in reading.by_part) == pytest.approx(value)
        assert sum(g["tokens"][kind] for g in reading.by_group.values()) \
            == pytest.approx(value)
    if reading.cost_usd is not None:
        assert sum(r["cost_usd"] or 0 for r in reading.by_part) \
            == pytest.approx(reading.cost_usd)
        assert sum(g["cost_usd"] or 0 for g in reading.by_group.values()) \
            == pytest.approx(reading.cost_usd)


def results_of(reading):
    return reading.as_dict()["command_results"]


def step_session(world, between=(), extra_calls=(), second=None,
                 result_chars=RESULT_CHARS, shape_second="h1", after=(),
                 before=()):
    """Request 1 calls one Compass command (and any `extra_calls`); `before`
    holds the records between request 1 and the result, `between` those after
    the result and before request 2, `after` the records after request 2."""
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", FIRST_PROMPT), shape("h2", FIRST_PROMPT + 5),
        api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("c1", "Bash", CALL), *extra_calls],
            out=FIRST_OUT, write=FIRST_PROMPT),
        *before,
        result("c1", result_chars, 85),
        *between,
        api_call("q2", shape_second),
        say("m2", 80, "q2", [text(1)], out=3, **(second or SECOND)),
        *after,
    ])


def followers(count, start_prompt=237, start_out=3):
    """`count` plain requests after request 2: each reads the whole prompt of
    the one before and writes that one's reply."""
    lines, prompt, out = [], start_prompt, start_out
    for number in range(count):
        ref = "f%d" % number
        lines += [api_call(ref, "h1"),
                  say("n%d" % number, 70 - number, ref, [text(1)],
                      out=out - 1 if out > 1 else 1, read=prompt, write=out)]
        prompt, out = prompt + out, max(out - 1, 1)
    return lines


# ----- a result measured from the growth of the prompt

def test_one_result_alone_between_two_requests_gets_exactly_the_measured_size(world):
    step_session(world)
    reading = read(world)
    command = tokens_of(reading, COMPASS, REVIEW)
    assert command["input"] + command["cache_write"] == pytest.approx(MEASURED)
    # input 20 and write 117 are split by the same fraction of the 137 they hold
    assert command["input"] == pytest.approx(20 * MEASURED / 137)
    assert command["cache_write"] == pytest.approx(117 * MEASURED / 137)
    # the 7 tokens left of the 137 are the reply: the call it made
    assert new_tokens(reading, OTHER, TOOL_CALLS) == pytest.approx(
        137 - MEASURED)
    assert_adds_up(reading)


def test_the_measured_size_differs_from_the_share_by_characters(world):
    step_session(world)
    reading = read(world)
    by_characters = 137 * RESULT_CHARS / (RESULT_CHARS + CALL_CHARS)
    assert abs(by_characters - MEASURED) > 5
    assert new_tokens(reading, COMPASS, REVIEW) != pytest.approx(by_characters)


def test_a_measured_result_takes_exactly_its_tokens_as_cache_read_in_each_later_request(world):
    reads = []
    for count in range(4):
        step_session(world, after=followers(count))
        reading = read(world)
        reads.append(tokens_of(reading, COMPASS, REVIEW)["cache_read"])
        assert_adds_up(reading)
    # request 2 reads only the prompt; each request after it adds the measure
    assert reads == [pytest.approx(MEASURED * count) for count in range(4)]


def test_the_unmeasured_text_shares_the_rest_of_a_later_read_by_characters(world):
    step_session(world, after=followers(1))
    reading = read(world)
    # request 3 reads 237 tokens: 130 are the result, 107 are shared over the
    # prompt (100 characters) and the call (CALL_CHARS characters)
    rest = 237 - MEASURED
    system = tokens_of(reading, OTHER, SYSTEM)["cache_read"]
    calls = tokens_of(reading, OTHER, TOOL_CALLS)["cache_read"]
    assert system == pytest.approx(100 + rest * 100 / (100 + CALL_CHARS))
    assert calls == pytest.approx(rest * CALL_CHARS / (100 + CALL_CHARS))
    assert_adds_up(reading)


def test_the_row_of_a_measured_part_carries_its_measured_tokens(world):
    step_session(world, after=followers(2))
    reading = read(world)
    assert_adds_up(reading)
    rows = {(r["group"], r["part"]): r for r in reading.as_dict()["by_part"]}
    assert rows[(COMPASS, REVIEW)]["measured_tokens"] == pytest.approx(
        MEASURED * 3)
    for key, row in rows.items():
        if key != (COMPASS, REVIEW):
            assert row["measured_tokens"] == 0, key


def test_the_reading_counts_measured_and_estimated_results(world):
    step_session(world, after=followers(2))
    reading = read(world)
    assert results_of(reading) == {"measured": 1, "estimated": 0}
    assert_adds_up(reading)


def test_the_counting_method_number_has_passed_the_one_that_added_measures(world):
    step_session(world)
    assert tokens.METHOD >= 2
    assert read(world).as_dict()["method"] == tokens.METHOD


def test_a_measured_result_is_counted_once_however_many_requests_carry_it(world):
    step_session(world, after=followers(3))
    reading = read(world)
    assert results_of(reading) == {"measured": 1, "estimated": 0}
    assert_adds_up(reading)


# ----- steps that are not measurable

BESIDE = {
    "a hook text": ([hook_text(70)], [], 70),
    "a typed message": ([typed(30, 84)], [], 30),
    "a notice": ([attach("date_change", 17, 84)], [], 17),
    "a second tool result": (
        [result("g1", 30, 84)],
        [tool_use("g1", "Grep", SEARCH_CALL)], SEARCH_CALL_CHARS + 30),
}


@pytest.mark.parametrize("name", sorted(BESIDE))
def test_text_beside_the_result_keeps_the_share_by_characters(world, name):
    between, calls, extra = BESIDE[name]
    step_session(world, between=between, extra_calls=calls)
    reading = read(world)
    whole = CALL_CHARS + RESULT_CHARS + extra
    assert new_tokens(reading, COMPASS, REVIEW) == pytest.approx(
        137 * RESULT_CHARS / whole)
    assert results_of(reading) == {"measured": 0, "estimated": 1}
    assert_adds_up(reading)


def test_two_compass_results_in_one_step_each_keep_the_share_by_characters(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", FIRST_PROMPT), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("c1", "Bash", CALL),
                             tool_use("c2", "Bash", COVERAGE_CALL)],
            out=FIRST_OUT, write=FIRST_PROMPT),
        result("c1", RESULT_CHARS, 85), result("c2", 100, 84),
        api_call("q2", "h1"),
        say("m2", 80, "q2", [text(1)], out=3, **SECOND)])
    reading = read(world)
    whole = CALL_CHARS + COVERAGE_CALL_CHARS + RESULT_CHARS + 100
    assert new_tokens(reading, COMPASS, REVIEW) == pytest.approx(
        137 * RESULT_CHARS / whole)
    assert new_tokens(reading, COMPASS, COVERAGE) == pytest.approx(
        137 * 100 / whole)
    assert results_of(reading) == {"measured": 0, "estimated": 2}
    assert_adds_up(reading)


def test_a_shell_result_outside_compass_alone_keeps_the_share_by_characters(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", FIRST_PROMPT), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("b1", "Bash", SHELL_CALL)],
            out=FIRST_OUT, write=FIRST_PROMPT),
        result("b1", RESULT_CHARS, 85),
        api_call("q2", "h1"),
        say("m2", 80, "q2", [text(1)], out=3, **SECOND)])
    reading = read(world)
    whole = SHELL_CALL_CHARS + RESULT_CHARS
    assert new_tokens(reading, OTHER, TOOL_RESULTS) == pytest.approx(
        137 * RESULT_CHARS / whole)
    assert results_of(reading) == {"measured": 0, "estimated": 0}
    assert all(row["measured_tokens"] == 0 for row in reading.as_dict()["by_part"])
    assert_adds_up(reading)


def test_a_compaction_between_the_two_requests_gives_no_measurement(world):
    # the compaction empties the context, and the result arrives after it
    step_session(world, before=[compaction(88)])
    reading = read(world)
    assert results_of(reading) == {"measured": 0, "estimated": 1}
    # the result is all the text new since the compaction: it holds all 137
    # new tokens, not the 130 of the growth
    assert new_tokens(reading, COMPASS, REVIEW) == pytest.approx(137)
    assert_adds_up(reading)


def test_the_first_request_of_a_file_gives_no_measurement(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", FIRST_PROMPT),
        say("m0", 95, "q0", [tool_use("c1", "Bash", CALL)]),
        result("c1", RESULT_CHARS, 90),
        api_call("q1", "h1"),
        say("m1", 80, "q1", [text(1)], out=3, **SECOND)])
    reading = read(world)
    assert results_of(reading) == {"measured": 0, "estimated": 1}
    assert_adds_up(reading)


@pytest.mark.parametrize("write", [FIRST_OUT, 3])
def test_a_growth_of_zero_or_less_gives_no_measurement(world, write):
    # prompt 100 + 20 + write: growth = prompt - 100 - 7 is 0, then below 0
    second = dict(inp=0, read=100, write=write)
    step_session(world, second=second)
    reading = read(world)
    assert results_of(reading) == {"measured": 0, "estimated": 1}
    assert_adds_up(reading)


def test_a_growth_of_one_is_a_measurement(world):
    step_session(world, second=dict(inp=0, read=100, write=FIRST_OUT + 1))
    reading = read(world)
    assert results_of(reading) == {"measured": 1, "estimated": 0}
    assert new_tokens(reading, COMPASS, REVIEW) == pytest.approx(1)
    assert_adds_up(reading)


def test_a_request_with_no_cache_read_gives_no_measurement(world):
    step_session(world, second=dict(inp=237, read=0, write=0))
    reading = read(world)
    assert results_of(reading) == {"measured": 0, "estimated": 1}
    assert_adds_up(reading)


def test_a_change_of_request_shape_between_the_requests_gives_no_measurement(world):
    step_session(world, shape_second="h2")
    reading = read(world)
    assert results_of(reading) == {"measured": 0, "estimated": 1}
    assert_adds_up(reading)


def test_a_result_of_a_command_that_is_not_shipped_is_not_counted(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", FIRST_PROMPT), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use(
            "c1", "Bash", {"command": "python .claude/cli/compass my-own-tool"})],
            out=FIRST_OUT, write=FIRST_PROMPT),
        result("c1", RESULT_CHARS, 85),
        api_call("q2", "h1"),
        say("m2", 80, "q2", [text(1)], out=3, **SECOND)])
    reading = read(world)
    assert results_of(reading) == {"measured": 0, "estimated": 0}
    assert_adds_up(reading)


# ----- a measured size larger than the count it sits in

def test_measured_tokens_larger_than_the_new_tokens_are_scaled_down_to_them(world):
    # prompt 317 reads 300 against a first prompt of 100: growth 210, but only
    # 17 tokens are new
    step_session(world, second=dict(inp=0, read=300, write=17))
    reading = read(world)
    assert results_of(reading) == {"measured": 1, "estimated": 0}
    assert new_tokens(reading, COMPASS, REVIEW) == pytest.approx(17)
    assert new_tokens(reading, OTHER, TOOL_CALLS) == pytest.approx(0)
    assert_adds_up(reading)


def test_measured_tokens_larger_than_a_later_read_are_scaled_down_to_it(world):
    # request 3 reads only 100 tokens, fewer than the 130 measured
    step_session(world, after=[
        api_call("f0", "h1"),
        say("n0", 70, "f0", [text(1)], out=1, read=100, write=3)])
    reading = read(world)
    assert tokens_of(reading, COMPASS, REVIEW)["cache_read"] == pytest.approx(100)
    # request 2 read the prompt, and request 3 gives the text that is not
    # measured none of its read
    assert tokens_of(reading, OTHER, SYSTEM)["cache_read"] == pytest.approx(100)
    assert tokens_of(reading, OTHER, TOOL_CALLS)["cache_read"] == pytest.approx(0)
    assert_adds_up(reading)


# ----- a label that holds a measured and an unmeasured result

def test_a_label_with_a_measured_and_an_unmeasured_result_keeps_both_shares(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", FIRST_PROMPT), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("c1", "Bash", CALL)],
            out=FIRST_OUT, write=FIRST_PROMPT),
        result("c1", RESULT_CHARS, 85),
        api_call("q2", "h1"),
        say("m2", 80, "q2", [tool_use("c2", "Bash", OTHER_CALL)], out=3,
            **SECOND),
        result("c2", 100, 75), hook_text(70, 74),
        api_call("q3", "h1"),
        say("m3", 70, "q3", [text(1)], out=2, inp=10, read=237, write=60),
        api_call("q4", "h1"),
        say("m4", 60, "q4", [text(1)], out=1, read=307, write=2),
    ])
    reading = read(world)
    assert results_of(reading) == {"measured": 1, "estimated": 1}
    # request 3: the second result shares 70 new tokens by characters with the
    # call that made it and the hook text
    third = 70 * 100 / (OTHER_CALL_CHARS + 100 + 70)
    # request 3 and 4 read the first result at its measure; request 4 shares
    # the rest of its 307 over the text that is not measured: the prompt, the
    # two calls, the 100 characters of the second result and the hook text
    unmeasured = 100 + CALL_CHARS + OTHER_CALL_CHARS + 100 + 70
    fourth = (307 - MEASURED) * 100 / unmeasured
    command = tokens_of(reading, COMPASS, REVIEW)
    assert command["input"] + command["cache_write"] == pytest.approx(
        MEASURED + third)
    assert command["cache_read"] == pytest.approx(
        2 * MEASURED + fourth)
    assert_adds_up(reading)


# ----- every invented session adds up

def test_the_parts_of_a_session_with_several_steps_add_up_to_the_totals(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", FIRST_PROMPT), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("c1", "Bash", CALL)],
            out=FIRST_OUT, write=FIRST_PROMPT),
        result("c1", RESULT_CHARS, 85),
        api_call("q2", "h1"),
        say("m2", 80, "q2", [tool_use("c2", "Bash", COVERAGE_CALL)], out=3,
            **SECOND),
        result("c2", 250, 75),
        api_call("q3", "h1"),
        say("m3", 70, "q3", [text(1)], out=2, inp=15, read=237, write=140),
        typed(40, 65),
        api_call("q4", "h1"),
        say("m4", 60, "q4", [text(1)], out=1, read=394, write=42),
    ])
    reading = read(world)
    assert results_of(reading)["measured"] == 2
    assert_adds_up(reading)
    data = reading.as_dict()
    assert data["totals"]["requests"] == 4
    assert data["unsplit_requests"] == 0


# ----- results replayed by another file, empty results, unsplit requests

def test_a_result_replayed_by_a_forked_file_is_counted_once(world):
    step_session(world)
    parent = [json.loads(line) for line in
              (world["folder"] / "s1.jsonl").read_text(encoding="utf-8").splitlines()]
    replay = [line for line in parent if line.get("type") != "assistant"
              or line["message"]["id"] in ("m1", "m2")]
    write_lines(world["folder"] / "s2.jsonl", replay + [
        api_call("q3", "h1"),
        say("m3", 70, "q3", [text(1)], out=1, read=237, write=3)])
    reading = read(world)
    assert results_of(reading) == {"measured": 1, "estimated": 0}
    assert_adds_up(reading)


def test_an_empty_second_tool_result_keeps_the_share_by_characters(world):
    step_session(world, between=[result("g1", 0, 84)],
                 extra_calls=[tool_use("g1", "Grep", SEARCH_CALL)])
    reading = read(world)
    assert results_of(reading) == {"measured": 0, "estimated": 1}
    assert_adds_up(reading)


def test_a_result_in_a_request_that_cannot_be_split_is_not_counted(world):
    write_lines(world["folder"] / "s1.jsonl", [
        say("m1", 90, "none", [tool_use("c1", "Bash", CALL)],
            out=FIRST_OUT, write=FIRST_PROMPT),
        result("c1", RESULT_CHARS, 85),
        say("m2", 80, "none", [text(1)], out=3, **SECOND)])
    reading = read(world)
    assert reading.unsplit_requests == 2
    assert results_of(reading) == {"measured": 0, "estimated": 0}
    assert_adds_up(reading)
