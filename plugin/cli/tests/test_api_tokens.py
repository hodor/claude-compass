"""Tests for `compassapi.tokens`: every request of a project's sessions is
counted once with its exact tokens, priced from the rate table, and the
reading carries no path, session id or message text. Every session file here
is invented in a temporary folder."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pricelib  # noqa: E402
import sessionslib  # noqa: E402
from commands import capture_worker  # noqa: E402
from compassapi import tokens  # noqa: E402

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
SONNET = "claude-sonnet-5-5"
OPUS = "claude-opus-5-5"
UNPRICED = "claude-haiku-9-9"
SECRET_TEXT = "invented-private-sentence-7431"
SECRET_ID = "sess-aaaa-secret-id"


def stamp(days_ago=0.0, seconds=0):
    return (NOW - timedelta(days=days_ago, seconds=seconds)).isoformat().replace(
        "+00:00", "Z")


def usage(inp=0, out=0, read=0, write=0, hour=None):
    """A usage block; `hour` is the 1-hour part of `write`."""
    block = {"input_tokens": inp, "output_tokens": out,
             "cache_read_input_tokens": read,
             "cache_creation_input_tokens": write}
    if hour is not None:
        block["cache_creation"] = {"ephemeral_1h_input_tokens": hour,
                                   "ephemeral_5m_input_tokens": write - hour}
    return block


def reply(msg, when, model=SONNET, request=None, text=SECRET_TEXT, **counts):
    """One assistant record; records sharing `msg` are one response."""
    return {
        "type": "assistant", "timestamp": when, "sessionId": SECRET_ID,
        "requestId": request or "req-" + msg,
        "message": {"id": msg, "model": model,
                    "content": [{"type": "text", "text": text}],
                    "usage": usage(**counts)},
    }


def typed(text, when):
    return {"type": "user", "timestamp": when, "sessionId": SECRET_ID,
            "message": {"role": "user", "content": text}}


def write_lines(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(
        line if isinstance(line, str) else json.dumps(line) for line in lines)
    path.write_text(body + "\n", encoding="utf-8")
    return path


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A project with a vault and an empty transcript folder in a scratch
    Claude config dir."""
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


def subagent(world, session, name, lines, agent_type="builder"):
    folder = world["folder"] / session / "subagents"
    path = write_lines(folder / f"agent-{name}.jsonl", lines)
    (folder / f"agent-{name}.meta.json").write_text(
        json.dumps({"agentType": agent_type}), encoding="utf-8")
    return path


# ----- counting each response once

def test_a_response_written_as_three_records_counts_once_with_its_last_usage(world):
    write_lines(world["folder"] / "s1.jsonl", [
        typed("hello", stamp(1, 30)),
        reply("m1", stamp(1, 20), inp=1, out=2, read=100, write=10),
        reply("m1", stamp(1, 19), inp=1, out=5, read=100, write=10),
        reply("m1", stamp(1, 18), inp=1, out=40, read=100, write=10),
    ])
    reading = read(world)
    assert len(reading.requests) == 1
    assert reading.requests[0].output_tokens == 40
    assert reading.totals == {
        "requests": 1, "input": 1, "output": 40, "cache_read": 100,
        "cache_write": 10, "cache_write_1h": 0}


def test_a_request_is_dated_by_its_first_record(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1, 20), out=1), reply("m1", stamp(0, 5), out=9)])
    assert read(world).requests[0].timestamp == NOW - timedelta(days=1, seconds=20)


def test_one_response_in_two_top_level_files_counts_once(world):
    original = [reply("m1", stamp(1), inp=3, out=4, read=50, write=5)]
    write_lines(world["folder"] / "a.jsonl", original)
    write_lines(world["folder"] / "b.jsonl",
                original + [reply("m2", stamp(0.5), inp=1, out=1)])
    reading = read(world)
    assert reading.totals["requests"] == 2
    assert reading.totals["input"] == 4
    assert reading.totals["cache_read"] == 50


def test_one_response_in_two_sibling_subagent_files_counts_once(world):
    write_lines(world["folder"] / "s1.jsonl", [reply("m0", stamp(1), out=1)])
    shared = reply("m9", stamp(1), inp=7, out=8, read=70)
    subagent(world, "s1", "one", [shared])
    subagent(world, "s1", "two", [shared])
    reading = read(world)
    assert reading.totals["requests"] == 2
    assert reading.totals["output"] == 9
    assert reading.totals["cache_read"] == 70


def test_a_forked_subagent_does_not_count_the_responses_it_repeats(world):
    parent = reply("m1", stamp(1), inp=2, out=3)
    write_lines(world["folder"] / "s1.jsonl", [parent])
    subagent(world, "s1", "fork", [parent, reply("m2", stamp(1, -5), out=6)])
    reading = read(world)
    assert reading.totals["requests"] == 2
    assert reading.totals["output"] == 9
    kinds = sorted(r.kind for r in reading.requests)
    assert kinds == ["main", "subagent"]


def test_a_response_with_no_message_id_uses_its_request_id(world):
    first = reply("x", stamp(1), out=4)
    second = reply("y", stamp(1), out=4)
    for record in (first, second):
        del record["message"]["id"]
        record["requestId"] = "same"
    write_lines(world["folder"] / "s1.jsonl", [first, second])
    assert read(world).totals["requests"] == 1


def test_records_with_no_usage_count_nothing(world):
    zero = reply("m2", stamp(1))
    no_usage = reply("m3", stamp(1))
    del no_usage["message"]["usage"]
    write_lines(world["folder"] / "s1.jsonl",
                [reply("m1", stamp(1), out=1), zero, no_usage])
    assert read(world).totals["requests"] == 1


# ----- who made the request

def test_a_subagent_file_counts_under_its_agent_type(world):
    write_lines(world["folder"] / "s1.jsonl", [reply("m1", stamp(1), out=1)])
    subagent(world, "s1", "a", [reply("m2", stamp(1), out=2)], "tester")
    subagent(world, "s1", "b", [reply("m3", stamp(1), out=3)], "builder")
    reading = read(world)
    by = {r.agent_type: r for r in reading.requests if r.kind == "subagent"}
    assert sorted(by) == ["builder", "tester"]
    assert by["tester"].output_tokens == 2


def test_a_subagent_with_no_meta_file_is_unknown(world):
    write_lines(world["folder"] / "s1" / "subagents" / "agent-z.jsonl",
                [reply("m1", stamp(1), out=1)])
    write_lines(world["folder"] / "s1.jsonl", [reply("m0", stamp(1), out=1)])
    agents = {r.agent_type for r in read(world).requests if r.kind == "subagent"}
    assert agents == {"unknown"}


def test_a_session_started_by_the_capture_prompt_is_a_capture_worker(world):
    head = capture_worker.WORKER_PROMPT_TEMPLATE.split("{opp_path}")[0]
    prompt = head + "/scratch/opp-1` and the rest of the prompt"
    write_lines(world["folder"] / "w.jsonl", [
        typed(prompt, stamp(1, 9)), reply("m1", stamp(1), out=5)])
    write_lines(world["folder"] / "m.jsonl", [
        typed("Read the file .claude/skills/other/SKILL.md", stamp(1, 9)),
        reply("m2", stamp(1), out=6)])
    kinds = {r.output_tokens: r.kind for r in read(world).requests}
    assert kinds == {5: "capture-worker", 6: "main"}


def test_a_capture_prompt_in_a_list_of_blocks_still_matches(world):
    head = capture_worker.WORKER_PROMPT_TEMPLATE.split("{opp_path}")[0]
    record = typed("", stamp(1, 9))
    record["message"]["content"] = [{"type": "text", "text": head + "x`"}]
    write_lines(world["folder"] / "w.jsonl",
                [record, reply("m1", stamp(1), out=5)])
    assert read(world).requests[0].kind == "capture-worker"


# ----- the period

def test_a_request_older_than_the_period_is_left_out_but_a_newer_one_counts(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("old", stamp(9), out=100),
        reply("new", stamp(2), out=7),
    ])
    reading = read(world, days=7)
    assert [r.output_tokens for r in reading.requests] == [7]


def test_the_period_edge_is_inclusive_and_one_second_earlier_is_out(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("edge", stamp(7), out=1),
        reply("early", stamp(7, 1), out=2),
    ])
    assert [r.output_tokens for r in read(world, days=7).requests] == [1]


def test_a_request_with_no_readable_timestamp_is_left_out_and_counted(world):
    bad = reply("m1", "not a date", out=5)
    gone = reply("m2", stamp(1), out=6)
    del gone["timestamp"]
    write_lines(world["folder"] / "s1.jsonl",
                [bad, gone, reply("m3", stamp(1), out=7)])
    reading = read(world)
    assert reading.totals["output"] == 7
    assert reading.undated_requests == 2


def test_a_timestamp_without_a_zone_reads_as_utc(world):
    naive = (NOW - timedelta(days=1)).replace(tzinfo=None).isoformat()
    write_lines(world["folder"] / "s1.jsonl", [reply("m1", naive, out=3)])
    assert read(world).requests[0].timestamp == NOW - timedelta(days=1)


def test_a_file_untouched_since_before_the_period_is_not_read(world):
    path = write_lines(world["folder"] / "s1.jsonl",
                       [reply("m1", stamp(1), out=3)])
    old = (NOW - timedelta(days=30)).timestamp()
    os.utime(path, (old, old))
    reading = read(world, days=7)
    assert reading.requests == [] and reading.files == 0


# ----- pricing

def rates(model):
    return pricelib.PRICES[model]


def test_the_cost_of_a_request_is_its_tokens_at_the_list_rate(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), model=OPUS, inp=1000, out=2000, read=30000,
              write=4000)])
    reading = read(world)
    r = rates(OPUS)
    expected = (1000 * r["input"] + 2000 * r["output"] + 30000 * r["cache_read"]
                + 4000 * r["cache_write"]) / 1e6
    assert reading.cost_usd == pytest.approx(expected)
    assert reading.requests[0].cost_usd == pytest.approx(expected)
    assert reading.unpriced_models == []


def test_one_hour_cache_writes_are_priced_once_at_the_one_hour_rate(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), inp=0, write=1000, hour=400)])
    reading = read(world)
    r = rates(SONNET)
    expected = (600 * r["cache_write"] + 400 * r["cache_write_1h"]) / 1e6
    assert reading.cost_usd == pytest.approx(expected)
    assert reading.cost_usd != pytest.approx(1000 * r["cache_write"] / 1e6)
    assert reading.cost_usd != pytest.approx(
        (1000 * r["cache_write"] + 400 * r["cache_write_1h"]) / 1e6)
    assert reading.totals["cache_write"] == 600
    assert reading.totals["cache_write_1h"] == 400


def test_a_one_hour_part_larger_than_the_write_total_is_clamped(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), write=100, hour=900)])
    request = read(world).requests[0]
    assert (request.cache_write_tokens, request.cache_write_1h_tokens) == (0, 100)


def test_a_write_with_no_split_is_priced_at_the_five_minute_rate(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), write=1000)])
    reading = read(world)
    assert reading.totals["cache_write"] == 1000
    assert reading.cost_usd == pytest.approx(
        1000 * rates(SONNET)["cache_write"] / 1e6)


def test_a_model_with_no_price_keeps_its_tokens_and_adds_no_cost(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), model=UNPRICED, inp=10, out=20),
        reply("m2", stamp(1), model=SONNET, out=1000),
    ])
    reading = read(world)
    assert reading.totals["input"] == 10 and reading.totals["output"] == 1020
    unpriced = [r for r in reading.requests if r.model == UNPRICED][0]
    assert unpriced.cost_usd is None
    assert reading.unpriced_models == [UNPRICED]
    assert reading.cost_usd == pytest.approx(1000 * rates(SONNET)["output"] / 1e6)


def test_a_reading_of_only_unpriced_models_has_no_cost_not_zero(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), model=UNPRICED, out=20)])
    reading = read(world)
    assert reading.cost_usd is None
    assert reading.unpriced_models == [UNPRICED]


def test_a_request_with_no_model_is_unpriced(world):
    record = reply("m1", stamp(1), out=5)
    del record["message"]["model"]
    write_lines(world["folder"] / "s1.jsonl", [record])
    reading = read(world)
    assert reading.requests[0].cost_usd is None
    assert reading.unpriced_models == ["unknown"]


def test_a_cost_the_file_reports_never_replaces_the_list_price(world):
    record = reply("m1", stamp(1), out=1000)
    record["message"]["usage"]["cost_usd"] = 99.0
    record["costUSD"] = 99.0
    write_lines(world["folder"] / "s1.jsonl", [record])
    assert read(world).cost_usd == pytest.approx(
        1000 * rates(SONNET)["output"] / 1e6)


# ----- bad input

def test_a_broken_line_and_an_unknown_record_type_are_skipped_and_counted(world):
    write_lines(world["folder"] / "s1.jsonl", [
        "{this is not json",
        '["a", "list"]',
        {"type": "from-a-newer-claude-code", "payload": 1},
        {"type": "assistant"},
        reply("m1", stamp(1), out=9),
        "",
    ])
    reading = read(world)
    assert reading.totals["output"] == 9
    assert reading.skipped_lines == 2
    assert reading.unknown_records == 1


def test_known_record_types_are_not_counted_as_unknown(world):
    known = ["user", "assistant", "system", "attachment", "summary",
             "cost-state", "api-request", "api-request-shape",
             "file-history-snapshot", "queue-operation", "last-prompt"]
    write_lines(world["folder"] / "s1.jsonl",
                [{"type": kind} for kind in known])
    assert read(world).unknown_records == 0


def test_a_negative_or_text_token_count_makes_no_request(world):
    bad = reply("m1", stamp(1), out=5)
    bad["message"]["usage"]["input_tokens"] = -3
    text = reply("m2", stamp(1), out=5)
    text["message"]["usage"]["output_tokens"] = "lots"
    write_lines(world["folder"] / "s1.jsonl",
                [bad, text, reply("m3", stamp(1), out=2)])
    reading = read(world)
    assert reading.totals["output"] == 2


def test_a_folder_with_no_session_returns_an_empty_reading(world):
    reading = read(world)
    assert reading.requests == []
    assert reading.totals["requests"] == 0
    assert reading.cost_usd is None
    assert reading.files == 0 and reading.reconciliation == []


def test_a_project_with_no_transcript_folder_returns_an_empty_reading(world):
    other = world["root"] / "other"
    other.mkdir()
    assert tokens.read_project(other, now=NOW).totals["requests"] == 0


def test_a_project_without_a_vault_is_read_from_its_own_folder(world):
    bare = world["root"] / "bare"
    bare.mkdir()
    folder = sessionslib.transcripts_dir(bare)
    write_lines(folder / "s1.jsonl", [reply("m1", stamp(1), out=4)])
    assert tokens.read_project(bare, now=NOW).totals["output"] == 4


# ----- reconciliation with the session's own totals

RUN_ORIGIN = NOW - timedelta(days=1)


def at(seconds):
    """A timestamp `seconds` after the origin every run below is measured from."""
    return (RUN_ORIGIN + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def cost_state(started=None, lasted=None, **per_model):
    """A cost-state record; `started` is seconds after the run origin and
    `lasted` the run length in seconds."""
    record = {"type": "cost-state", "modelUsage": {
        model: {"inputTokens": c[0], "outputTokens": c[1],
                "cacheReadInputTokens": c[2], "cacheCreationInputTokens": c[3]}
        for model, c in per_model.items()}}
    if started is not None:
        record["startTime"] = int((RUN_ORIGIN.timestamp() + started) * 1000)
    if lasted is not None:
        record["totalDuration"] = int(lasted * 1000)
    return record


def rows(reading, *keys):
    """The reconciliation rows cut down to `keys`."""
    return [{k: row[k] for k in keys} for row in reading.reconciliation]


def test_the_reading_keeps_the_gap_between_a_sessions_own_total_and_the_count(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), inp=10, out=20, read=300, write=40),
        cost_state(**{SONNET: (10, 20, 300, 40)}),
    ])
    reading = read(world)
    assert rows(reading, "reported", "counted", "difference") == [
        {"reported": 370, "counted": 370, "difference": 0}]


def test_the_counted_side_of_the_gap_includes_the_sessions_subagents(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), out=100),
        cost_state(**{SONNET: (5, 160, 0, 0)}),
    ])
    subagent(world, "s1", "a", [reply("m2", stamp(1), out=30)])
    reading = read(world)
    assert rows(reading, "reported", "counted", "difference") == [
        {"reported": 165, "counted": 130, "difference": 35}]


def test_the_last_cost_state_of_a_session_is_the_one_kept(world):
    write_lines(world["folder"] / "s1.jsonl", [
        cost_state(**{SONNET: (1, 1, 1, 1)}),
        reply("m1", stamp(1), out=10),
        cost_state(**{SONNET: (0, 10, 0, 0)}),
    ])
    assert read(world).reconciliation[0]["reported"] == 10


def test_a_session_with_no_cost_state_adds_no_reconciliation_row(world):
    write_lines(world["folder"] / "s1.jsonl", [reply("m1", stamp(1), out=10)])
    assert read(world).reconciliation == []


def test_a_cost_state_with_a_broken_model_entry_is_read_as_far_as_it_goes(world):
    state = cost_state(**{SONNET: (0, 10, 0, 0)})
    state["modelUsage"]["junk"] = "text"
    write_lines(world["folder"] / "s1.jsonl", [reply("m1", stamp(1), out=10), state])
    assert read(world).reconciliation[0]["reported"] == 10


# ----- reconciliation windows, families and restored totals

def test_a_killed_earlier_run_is_not_counted_against_the_run_that_reported(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("old1", at(0), out=400),
        reply("old2", at(60), out=500),
        reply("new1", at(7200), out=30),
        reply("new2", at(7260), out=20),
        cost_state(started=7190, lasted=100, **{SONNET: (0, 50, 0, 0)}),
    ])
    row = read(world).reconciliation
    assert [(r["reported"], r["counted"], r["difference"]) for r in row] == [(50, 50, 0)]
    assert row[0]["windowed"] is True and row[0]["restored"] is False


def test_each_run_that_wrote_a_cost_state_gets_its_own_row_in_start_order(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(0), out=10),
        reply("b", at(7200), out=20),
        cost_state(started=7190, lasted=100, **{SONNET: (0, 20, 0, 0)}),
        cost_state(started=0, lasted=100, **{SONNET: (0, 10, 0, 0)}),
    ])
    assert rows(read(world), "reported", "counted") == [
        {"reported": 10, "counted": 10}, {"reported": 20, "counted": 20}]


def test_a_run_counts_only_its_own_family_and_a_fork_keeps_the_responses_it_shares(world):
    shared = [reply("m1", at(10), out=100), reply("m2", at(20), out=200)]
    write_lines(world["folder"] / "s1.jsonl", [
        *shared, cost_state(started=0, lasted=60, **{SONNET: (0, 300, 0, 0)})])
    write_lines(world["folder"] / "s2.jsonl", [
        *shared, reply("m3", at(30), out=40),
        cost_state(started=0, lasted=60, **{SONNET: (0, 340, 0, 0)})])
    reading = read(world)
    assert rows(reading, "reported", "counted", "restored") == [
        {"reported": 300, "counted": 300, "restored": False},
        {"reported": 340, "counted": 340, "restored": False}]
    assert reading.totals["output"] == 340


def test_a_subagent_repeating_its_parents_response_counts_it_once_in_the_family(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", at(10), out=100),
        cost_state(started=0, lasted=60, **{SONNET: (0, 130, 0, 0)})])
    subagent(world, "s1", "a", [reply("m1", at(10), out=100), reply("m2", at(20), out=30)])
    assert rows(read(world), "reported", "counted") == [{"reported": 130, "counted": 130}]


@pytest.mark.parametrize("offset,inside", [
    (-tokens.WINDOW_SLACK.total_seconds(), True),
    (-tokens.WINDOW_SLACK.total_seconds() - 1, False),
    (100 + tokens.WINDOW_SLACK.total_seconds(), True),
    (100 + tokens.WINDOW_SLACK.total_seconds() + 1, False)])
def test_the_window_reaches_the_slack_on_each_side_and_no_further(world, offset, inside):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("in", at(50), out=10),
        reply("edge", at(offset), out=7),
        cost_state(started=0, lasted=100, **{SONNET: (0, 10, 0, 0)})])
    assert read(world).reconciliation[0]["counted"] == (17 if inside else 10)


def test_a_response_with_no_timestamp_is_outside_a_window(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(10), out=10), reply("b", "not-a-time", out=5),
        cost_state(started=0, lasted=100, **{SONNET: (0, 10, 0, 0)})])
    assert read(world).reconciliation[0]["counted"] == 10


def test_a_cost_state_with_a_start_but_no_length_counts_the_whole_family(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(0), out=10), reply("b", at(99999), out=5),
        cost_state(started=0, **{SONNET: (0, 15, 0, 0)})])
    row = read(world).reconciliation[0]
    assert (row["counted"], row["windowed"]) == (15, False)


def test_a_resumed_run_that_restored_the_earlier_total_has_it_subtracted(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(0), out=100),
        cost_state(started=0, lasted=60, **{SONNET: (0, 100, 0, 0)}),
        reply("b", at(7200), out=50),
        cost_state(started=7190, lasted=100, **{SONNET: (0, 150, 0, 0)}),
    ])
    first, second = read(world).reconciliation
    assert (first["reported"], first["restored"], first["restored_base"]) == (100, False, 0)
    assert (second["reported"], second["counted"], second["difference"]) == (50, 50, 0)
    assert (second["restored"], second["restored_base"]) == (True, 100)
    assert second["by_model"][SONNET] == {"reported": 50, "counted": 50, "difference": 0}


def test_a_later_run_with_its_own_total_only_is_not_marked_restored(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(0), out=100),
        cost_state(started=0, lasted=60, **{SONNET: (0, 100, 0, 0)}),
        reply("b", at(7200), out=50),
        cost_state(started=7190, lasted=100, **{SONNET: (0, 50, 0, 0)}),
    ])
    second = read(world).reconciliation[1]
    assert (second["reported"], second["restored"], second["restored_base"]) == (50, False, 0)


def test_a_run_resumed_twice_subtracts_only_the_latest_earlier_total(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(0), out=100),
        cost_state(started=0, lasted=60, **{SONNET: (0, 100, 0, 0)}),
        reply("b", at(7200), out=50),
        cost_state(started=7190, lasted=100, **{SONNET: (0, 150, 0, 0)}),
        reply("c", at(14400), out=20),
        cost_state(started=14390, lasted=100, **{SONNET: (0, 170, 0, 0)}),
    ])
    third = read(world).reconciliation[2]
    assert (third["reported"], third["counted"], third["restored_base"]) == (20, 20, 150)


def test_a_fork_that_restored_its_parents_total_has_it_subtracted(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("p1", at(0), out=100),
        cost_state(started=0, lasted=60, **{SONNET: (0, 100, 0, 0)})])
    write_lines(world["folder"] / "s2.jsonl", [
        reply("p1", at(0), out=100),
        reply("f1", at(7200), out=30),
        cost_state(started=7190, lasted=100, **{SONNET: (0, 130, 0, 0)})])
    parent, fork = read(world).reconciliation
    assert parent["restored"] is False
    assert (fork["reported"], fork["counted"], fork["restored"], fork["restored_base"]) == (
        30, 30, True, 100)


def test_the_restored_base_is_taken_away_model_by_model(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(0), model=OPUS, out=100),
        cost_state(started=0, lasted=60, **{OPUS: (0, 100, 0, 0)}),
        reply("b", at(7200), model=SONNET, out=40),
        reply("c", at(7210), model=OPUS, out=10),
        cost_state(started=7190, lasted=100,
                   **{OPUS: (0, 110, 0, 0), SONNET: (0, 40, 0, 0)}),
    ])
    second = read(world).reconciliation[1]
    assert second["by_model"] == {
        OPUS: {"reported": 10, "counted": 10, "difference": 0},
        SONNET: {"reported": 40, "counted": 40, "difference": 0}}


def test_each_row_breaks_reported_and_counted_down_by_model(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(1), model=OPUS, inp=10, out=90),
        reply("b", at(2), model=SONNET, out=40),
        reply("c", at(3), model=UNPRICED, out=7),
        cost_state(started=0, lasted=60, **{OPUS: (10, 95, 0, 0), SONNET: (0, 40, 0, 0)}),
    ])
    row = read(world).reconciliation[0]
    assert row["by_model"] == {
        OPUS: {"reported": 105, "counted": 100, "difference": 5},
        SONNET: {"reported": 40, "counted": 40, "difference": 0},
        UNPRICED: {"reported": 0, "counted": 7, "difference": -7}}
    assert (row["reported"], row["counted"], row["difference"]) == (145, 147, -2)


def test_the_reconciliation_leaves_the_request_totals_unchanged(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("a", at(0), out=100), reply("b", at(7200), out=50),
        cost_state(started=7190, lasted=100, **{SONNET: (0, 50, 0, 0)})])
    assert read(world).totals["output"] == 150


def test_the_module_documents_the_shortfall_and_the_runs_with_no_cost_state():
    doc = " ".join(tokens.__doc__.split())
    assert "1 to 3%" in doc and "internal calls" in doc
    assert "wrote no `cost-state` has nothing to reconcile" in doc


# ----- scope

def test_all_compass_reads_every_project_with_a_vault(world):
    second = world["root"] / "second"
    (second / ".compass").mkdir(parents=True)
    write_lines(world["folder"] / "s1.jsonl", [
        {"type": "user", "cwd": str(world["project"]), "timestamp": stamp(1),
         "message": {"content": "x"}},
        reply("m1", stamp(1), out=1)])
    write_lines(sessionslib.transcripts_dir(second) / "s2.jsonl", [
        {"type": "user", "cwd": str(second), "timestamp": stamp(1),
         "message": {"content": "x"}},
        reply("m2", stamp(1), out=2)])
    write_lines(sessionslib.transcripts_dir(world["root"] / "novault")
                / "s3.jsonl", [
        {"type": "user", "cwd": str(world["root"] / "novault"),
         "timestamp": stamp(1), "message": {"content": "x"}},
        reply("m3", stamp(1), out=400)])
    (world["root"] / "novault").mkdir()
    one = read(world)
    both = read(world, all_compass=True)
    assert one.totals["output"] == 1
    assert both.totals["output"] == 3
    assert both.projects == 2


def test_a_linked_worktree_reads_the_main_checkouts_sessions(world, monkeypatch):
    write_lines(world["folder"] / "s1.jsonl", [reply("m1", stamp(1), out=6)])
    seen = []
    real = sessionslib.main_checkout

    def fake(path):
        seen.append(Path(path))
        return real(path)

    monkeypatch.setattr(sessionslib, "main_checkout", fake)
    assert read(world).totals["output"] == 6
    assert seen


# ----- privacy of the reading

def test_the_reading_holds_no_path_session_id_or_message_text(world):
    write_lines(world["folder"] / "s1.jsonl", [
        typed(SECRET_TEXT, stamp(1, 9)),
        reply("resp-7f3a-1", stamp(1), out=5),
        cost_state(**{SONNET: (0, 5, 0, 0)}),
    ])
    subagent(world, "s1", "a", [reply("resp-7f3a-2", stamp(1), out=3)])
    reading = read(world)
    shown = "\n".join([repr(reading), repr(reading.requests),
                       repr(reading.totals), repr(reading.reconciliation),
                       json.dumps(reading.as_dict())])
    for private in (SECRET_TEXT, SECRET_ID, str(world["root"]),
                    world["project"].name, "resp-7f3a", "agent-a"):
        assert private not in shown


def test_as_dict_is_the_json_form_of_the_totals(world):
    write_lines(world["folder"] / "s1.jsonl", [
        reply("m1", stamp(1), inp=1, out=2, read=3, write=4)])
    data = read(world).as_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["totals"]["output"] == 2
    assert data["days"] == 7 and data["unpriced_models"] == []


def test_the_module_is_named_in_the_code_library_summary():
    assert tokens.__doc__.strip().splitlines()[0].startswith("Token reading")
