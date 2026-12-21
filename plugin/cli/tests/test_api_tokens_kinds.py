"""Tests for the kinds of unnamed text in `compassapi.tokens`: text with no
Compass name is split by what it is (tool results, file reads, messages, the
model's own output and thinking, tool calls, images and files, and the text
Claude Code supplies), in both the group of Compass's agents and everything
else, and the parts still add up to the exact totals and cost. Every session
file is invented in a temporary folder, with sizes chosen so that one
character is one token."""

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

AGENTS = parts.GROUP_AGENTS
OTHER = parts.GROUP_OTHER

TOOL_RESULTS = "tool results"
FILE_READS = "file reads"
MESSAGES = "your messages"
MODEL_OUTPUT = "the model's own output"
THINKING = "the model's thinking"
TOOL_CALLS = "tool calls"
MEDIA = "images and files"
SYSTEM = "Claude Code's system prompt"
TOOL_DEFINITIONS = "tool definitions"
NOTICES = "Claude Code notices"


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
    project = tmp_path / "invented-project-4410"
    (project / ".compass").mkdir(parents=True)
    folder = sessionslib.transcripts_dir(project)
    folder.mkdir(parents=True)
    return {"root": tmp_path, "project": project, "folder": folder}


def read(world):
    return tokens.read_project(world["project"], now=NOW)


def shape(shape_hash, system_chars, tools=()):
    return {"type": "api-request-shape", "shapeHash": shape_hash,
            "timestamp": stamp(100),
            "shape": {"system": [{"type": "text", "text": "s" * system_chars}],
                      "tools": list(tools)}}


def api_call(request_id, shape_hash):
    return {"type": "api-request", "id": request_id, "shapeHash": shape_hash,
            "timestamp": stamp(100)}


def say(msg, seconds, ref, blocks, inp=0, out=0, read=0, write=0):
    return {
        "type": "assistant", "timestamp": stamp(seconds), "requestRef": ref,
        "requestId": "req-" + msg,
        "message": {
            "id": msg, "model": SONNET, "content": blocks,
            "usage": {"input_tokens": inp, "output_tokens": out,
                      "cache_read_input_tokens": read,
                      "cache_creation_input_tokens": write}}}


def text(chars):
    return {"type": "text", "text": "t" * chars}


def thinking(chars):
    return {"type": "thinking", "thinking": "k" * chars, "signature": "sig"}


def tool_use(block_id, name, tool_input):
    return {"type": "tool_use", "id": block_id, "name": name,
            "input": tool_input}


def typed(chars, seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": "u" * chars}}


def result(block_id, chars, seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": block_id,
                 "content": "r" * chars}]}}


def picture(kind="image", seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": [
                {"type": kind, "source": {"type": "base64", "data": "AAAA"}}]}}


def attach(kind, chars, seconds=50, **fields):
    record = {"type": "attachment", "timestamp": stamp(seconds),
              "attachment": dict(type=kind, **fields)}
    if chars:
        record["rendered"] = [{"content": "x" * chars}]
    return record


def part_of(reading, group, part):
    for row in reading.by_part:
        if row["group"] == group and row["part"] == part:
            return row
    return None


def tokens_of(reading, group, part):
    row = part_of(reading, group, part)
    return row["tokens"] if row else {
        "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0}


def assert_adds_up(reading):
    totals = reading.totals
    exact = {"input": totals["input"], "output": totals["output"],
             "cache_read": totals["cache_read"],
             "cache_write": totals["cache_write"] + totals["cache_write_1h"]}
    for kind, value in exact.items():
        assert sum(r["tokens"][kind] for r in reading.by_part) == pytest.approx(value)
        assert sum(g["tokens"][kind] for g in reading.by_group.values()) \
            == pytest.approx(value)
    assert sum(r["cost_usd"] or 0 for r in reading.by_part) \
        == pytest.approx(reading.cost_usd)


READ_CALL = {"file_path": "invented/notes.txt"}
SHELL_CALL = {"command": "ls"}
SEARCH_CALL = {"pattern": "needle"}
COMPASS_CALL = {"command": "python .claude/cli/compass review notes"}
TOOL = {"name": "Bash", "description": "runs a command"}


def every_kind_session(world):
    """Request 1 writes a prompt (100), one tool definition and a typed message
    (50). Request 2 adds, as input: a reply of 40 characters of text, 30 of
    thinking and five tool calls; their results (a Read of 70, a shell
    command of 20, a search of 30, a Compass command of 15); an image; 25
    characters of an attached file, 12 of a queued command and 17 of a Claude
    Code reminder."""
    calls = [READ_CALL, SHELL_CALL, SEARCH_CALL, COMPASS_CALL]
    sizes = [len(json.dumps(call)) for call in calls]
    tool_chars = len(json.dumps(TOOL))
    write_lines(world["folder"] / "s1.jsonl", [
        typed(50, 90),
        shape("h1", 100, [TOOL]),
        api_call("q1", "h1"),
        say("m1", 80, "q1", [
            text(40), thinking(30),
            tool_use("r1", "Read", READ_CALL),
            tool_use("b1", "Bash", SHELL_CALL),
            tool_use("g1", "Grep", SEARCH_CALL),
            tool_use("c1", "Bash", COMPASS_CALL)],
            inp=0, out=7, write=100 + tool_chars + 50),
        result("r1", 70, 70), result("b1", 20, 69), result("g1", 30, 68),
        result("c1", 15, 67),
        picture("image", 66),
        attach("file", 25, 65),
        attach("queued_command", 12, 64),
        attach("date_change", 17, 63),
        api_call("q2", "h1"),
        say("m2", 40, "q2", [text(1)], inp=40 + 30 + sum(sizes) + 70 + 20 + 30
            + 15 + tokens.MEDIA_CHARS + 25 + 12 + 17, out=3,
            read=100 + tool_chars + 50),
    ])
    return sizes, tool_chars


def test_each_kind_of_unnamed_text_gets_its_own_part_with_its_exact_share(world):
    sizes, tool_chars = every_kind_session(world)
    reading = read(world)
    # request 2 reads everything of request 1, so each part's input is its
    # own new characters
    assert tokens_of(reading, OTHER, MODEL_OUTPUT)["input"] == pytest.approx(40)
    assert tokens_of(reading, OTHER, THINKING)["input"] == pytest.approx(30)
    assert tokens_of(reading, OTHER, TOOL_CALLS)["input"] == pytest.approx(
        sizes[0] + sizes[1] + sizes[2] + sizes[3])
    assert tokens_of(reading, OTHER, FILE_READS)["input"] == pytest.approx(70 + 25)
    # the shell result, the search result, the Compass command result (a Compass
    # part, not a tool result) and the queued command
    assert tokens_of(reading, OTHER, TOOL_RESULTS)["input"] == pytest.approx(20 + 30)
    assert tokens_of(reading, parts.GROUP_COMPASS, "command review")["input"] \
        == pytest.approx(15)
    assert tokens_of(reading, OTHER, MESSAGES)["input"] == pytest.approx(12)
    assert tokens_of(reading, OTHER, MEDIA)["input"] == pytest.approx(
        tokens.MEDIA_CHARS)
    assert tokens_of(reading, OTHER, NOTICES)["input"] == pytest.approx(17)
    # the cache read of request 2 goes to what request 1 wrote
    assert tokens_of(reading, OTHER, SYSTEM)["cache_read"] == pytest.approx(100)
    assert tokens_of(reading, OTHER, TOOL_DEFINITIONS)["cache_read"] \
        == pytest.approx(tool_chars)
    assert tokens_of(reading, OTHER, MESSAGES)["cache_read"] == pytest.approx(50)
    # the output of both responses is the model's own output
    assert tokens_of(reading, OTHER, MODEL_OUTPUT)["output"] == pytest.approx(10)
    assert_adds_up(reading)


def test_no_text_of_a_known_kind_is_left_in_the_part_named_other(world):
    every_kind_session(world)
    reading = read(world)
    assert part_of(reading, OTHER, parts.OTHER) is None
    assert part_of(reading, AGENTS, parts.OTHER) is None


def test_an_image_and_a_document_both_count_as_images_and_files(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 90, "q1", [text(1)], write=10),
        picture("image", 85), picture("document", 84),
        api_call("q2", "h1"),
        say("m2", 40, "q2", [text(1)], read=10,
            inp=1 + 2 * tokens.MEDIA_CHARS)])
    reading = read(world)
    assert tokens_of(reading, OTHER, MEDIA)["input"] == pytest.approx(
        2 * tokens.MEDIA_CHARS)
    assert_adds_up(reading)


def test_a_result_of_a_shell_command_outside_compass_is_a_tool_result(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("b1", "PowerShell", SHELL_CALL)], write=10),
        result("b1", 44, 85),
        api_call("q2", "h1"),
        say("m2", 40, "q2", [text(1)], read=10,
            inp=len(json.dumps(SHELL_CALL)) + 44)])
    reading = read(world)
    assert tokens_of(reading, OTHER, TOOL_RESULTS)["input"] == pytest.approx(44)
    assert part_of(reading, OTHER, parts.OTHER) is None
    assert_adds_up(reading)


def test_a_result_with_no_matching_call_is_a_tool_result_not_a_file_read(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 90, "q1", [text(1)], write=10),
        result("never-called", 33, 85),
        api_call("q2", "h1"),
        say("m2", 40, "q2", [text(1)], read=10, inp=1 + 33)])
    reading = read(world)
    assert tokens_of(reading, OTHER, TOOL_RESULTS)["input"] == pytest.approx(33)
    assert tokens_of(reading, OTHER, FILE_READS)["total"] == 0
    assert_adds_up(reading)


def test_the_kinds_split_inside_a_compass_agent_session_too(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("hm", 10), api_call("qm", "hm"),
        say("mm", 100, "qm", [text(1)], write=10)])
    folder = world["folder"] / "s1" / "subagents"
    write_lines(folder / "agent-b1.jsonl", [
        typed(200, 95),
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 80, "q1", [text(40), thinking(30),
                             tool_use("r1", "Read", READ_CALL)],
            write=10 + 200, out=9),
        result("r1", 70, 70),
        api_call("q2", "h1"),
        say("m2", 60, "q2", [text(1)], read=210,
            inp=40 + 30 + len(json.dumps(READ_CALL)) + 70, out=4)])
    (folder / "agent-b1.meta.json").write_text(
        json.dumps({"agentType": "builder"}), encoding="utf-8")
    reading = read(world)
    assert tokens_of(reading, AGENTS, MESSAGES)["cache_write"] == pytest.approx(200)
    assert tokens_of(reading, AGENTS, MODEL_OUTPUT)["input"] == pytest.approx(40)
    assert tokens_of(reading, AGENTS, MODEL_OUTPUT)["output"] == pytest.approx(13)
    assert tokens_of(reading, AGENTS, THINKING)["input"] == pytest.approx(30)
    assert tokens_of(reading, AGENTS, TOOL_CALLS)["input"] == pytest.approx(
        len(json.dumps(READ_CALL)))
    assert tokens_of(reading, AGENTS, FILE_READS)["input"] == pytest.approx(70)
    # the main session's prompt; the subagent's 10 characters of prompt are
    # shorter than the shipped body of its agent and belong to that body
    assert tokens_of(reading, OTHER, SYSTEM)["cache_write"] == pytest.approx(10)
    assert part_of(reading, AGENTS, parts.OTHER) is None
    assert_adds_up(reading)


def test_the_text_of_a_subagent_that_is_not_compass_stays_in_everything_else(world):
    folder = world["folder"] / "s1" / "subagents"
    write_lines(world["folder"] / "s1.jsonl", [
        shape("hm", 10), api_call("qm", "hm"),
        say("mm", 100, "qm", [text(1)], write=10)])
    write_lines(folder / "agent-g1.jsonl", [
        typed(60, 95), shape("h1", 10), api_call("q1", "h1"),
        say("m1", 80, "q1", [text(1)], write=70, out=5)])
    (folder / "agent-g1.meta.json").write_text(
        json.dumps({"agentType": "general-purpose"}), encoding="utf-8")
    reading = read(world)
    assert tokens_of(reading, OTHER, MESSAGES)["cache_write"] == pytest.approx(60)
    assert tokens_of(reading, AGENTS, MESSAGES)["total"] == 0
    assert_adds_up(reading)
