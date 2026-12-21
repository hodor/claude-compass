"""Tests for text that arrives as a user turn but is written by something other
than the person: a task notification, a message from another agent or session,
a notice Claude Code supplies. Such text is not part of "your messages":
agent-written text is a part of its own, notices go with the text Claude Code
supplies, and the person's own typing stays in "your messages". Every session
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
MESSAGES = "your messages"
AGENT_MESSAGES = "task and agent messages"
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
    project = tmp_path / "invented-project-7731"
    (project / ".compass").mkdir(parents=True)
    folder = sessionslib.transcripts_dir(project)
    folder.mkdir(parents=True)
    return {"root": tmp_path, "project": project, "folder": folder}


def read(world):
    return tokens.read_project(world["project"], now=NOW)


def shape(shape_hash, system_chars):
    return {"type": "api-request-shape", "shapeHash": shape_hash,
            "timestamp": stamp(100),
            "shape": {"system": [{"type": "text", "text": "s" * system_chars}],
                      "tools": []}}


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


def padded(opening, chars):
    """A text of exactly `chars` characters that starts with `opening`."""
    assert len(opening) <= chars
    return opening + "p" * (chars - len(opening))


def user(content, seconds=0, meta=False):
    record = {"type": "user", "timestamp": stamp(seconds),
              "message": {"role": "user", "content": content}}
    if meta:
        record["isMeta"] = True
    return record


def queued(chars, origin, seconds=50):
    attachment = {"type": "queued_command"}
    if origin is not None:
        attachment["origin"] = origin
    return {"type": "attachment", "timestamp": stamp(seconds),
            "attachment": attachment, "rendered": [{"content": "q" * chars}]}


def hook_context(chars_first_line, seconds=50):
    first = padded("Compass conventions for x", chars_first_line)
    return {"type": "attachment", "timestamp": stamp(seconds),
            "attachment": {"type": "hook_additional_context",
                           "hookEvent": "PostToolUse", "content": [first]},
            "rendered": [{"content": first}]}


def tokens_of(reading, group, part):
    for row in reading.by_part:
        if row["group"] == group and row["part"] == part:
            return row["tokens"]
    return {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0,
            "total": 0}


def assert_adds_up(reading):
    totals = reading.totals
    exact = {"input": totals["input"], "output": totals["output"],
             "cache_read": totals["cache_read"],
             "cache_write": totals["cache_write"] + totals["cache_write_1h"]}
    for kind, value in exact.items():
        assert sum(r["tokens"][kind] for r in reading.by_part) == pytest.approx(value)
    assert sum(r["cost_usd"] or 0 for r in reading.by_part) \
        == pytest.approx(reading.cost_usd)


def session_with(world, new_records, new_chars, path=None, prompt=100):
    """Request 1 holds a system prompt of `prompt` characters and a typed
    message of 50; request 2 reads all of that from the cache and takes
    `new_records` as new input, `new_chars` characters in all, beside the reply
    of request 1 (10 characters)."""
    target = path or world["folder"] / "s1.jsonl"
    write_lines(target, [
        user("u" * 50, 90),
        shape("h1", prompt),
        api_call("q1", "h1"),
        say("m1", 80, "q1", [{"type": "text", "text": "t" * 10}],
            write=prompt + 50, out=2),
        *new_records,
        api_call("q2", "h1"),
        say("m2", 40, "q2", [{"type": "text", "text": "t"}],
            inp=10 + new_chars, read=prompt + 50, out=3)])


# ----- text written by another agent

AGENT_TEXT = [
    ("a task notification",
     lambda n: user(padded("<task-notification>", n), 70)),
    ("a teammate message",
     lambda n: user(padded('<teammate-message teammate_id="lead">', n), 70)),
    ("a message from another session",
     lambda n: user(padded("Another Claude session sent a message: ", n), 70,
                    meta=True)),
    ("a message from the coordinator",
     lambda n: user(padded("The coordinator sent a message while you were "
                           "working", n), 70, meta=True)),
]


@pytest.mark.parametrize("name,make", AGENT_TEXT, ids=[a[0] for a in AGENT_TEXT])
def test_text_written_by_another_agent_is_not_your_message(world, name, make):
    session_with(world, [make(60)], 60)
    reading = read(world)
    assert tokens_of(reading, OTHER, AGENT_MESSAGES)["input"] == pytest.approx(60)
    assert tokens_of(reading, OTHER, MESSAGES)["input"] == 0
    assert_adds_up(reading)


def test_the_persons_own_typing_stays_in_your_messages(world):
    session_with(world, [user("n" * 33, 70)], 33)
    reading = read(world)
    assert tokens_of(reading, OTHER, MESSAGES)["input"] == pytest.approx(33)
    assert tokens_of(reading, OTHER, AGENT_MESSAGES)["total"] == 0
    assert_adds_up(reading)


def test_a_message_that_only_mentions_a_notification_tag_is_still_yours(world):
    mentions = [
        "please explain what a <task-notification> block is",
        "the text Another Claude session sent a message is odd",
        "<task-notificationx> is not the tag",
        "<teammate-messages> neither",
    ]
    records = [user(text + "." * (40 - len(text)) if len(text) < 40 else text,
                    70 - i) for i, text in enumerate(mentions)]
    chars = sum(len(r["message"]["content"]) for r in records)
    session_with(world, records, chars)
    reading = read(world)
    assert tokens_of(reading, OTHER, MESSAGES)["input"] == pytest.approx(chars)
    assert tokens_of(reading, OTHER, AGENT_MESSAGES)["total"] == 0


def test_a_tag_after_leading_whitespace_still_marks_a_task_notification(world):
    session_with(world, [user("\n  " + padded("<task-notification>", 40), 70)],
                 43)
    reading = read(world)
    assert tokens_of(reading, OTHER, AGENT_MESSAGES)["input"] == pytest.approx(43)


def test_a_text_block_inside_a_list_is_read_the_same_way(world):
    block = {"type": "text", "text": padded("<task-notification>", 30)}
    session_with(world, [user([block], 70)], 30)
    reading = read(world)
    assert tokens_of(reading, OTHER, AGENT_MESSAGES)["input"] == pytest.approx(30)


# ----- notices Claude Code writes

SYSTEM_TEXT = [
    ("a system notification",
     lambda n: user(padded("[SYSTEM NOTIFICATION - NOT USER INPUT] ", n), 70,
                    meta=True)),
    ("a system reminder",
     lambda n: user(padded("<system-reminder>\n", n), 70, meta=True)),
    ("a fork notice",
     lambda n: user(padded("<fork-boilerplate>", n), 70)),
    ("a local command caveat",
     lambda n: user(padded("<local-command-caveat>", n), 70, meta=True)),
]


@pytest.mark.parametrize("name,make", SYSTEM_TEXT, ids=[s[0] for s in SYSTEM_TEXT])
def test_text_claude_code_supplies_is_a_notice_not_your_message(world, name, make):
    session_with(world, [make(45)], 45)
    reading = read(world)
    assert tokens_of(reading, OTHER, NOTICES)["input"] == pytest.approx(45)
    assert tokens_of(reading, OTHER, MESSAGES)["input"] == 0
    assert_adds_up(reading)


def test_a_notice_in_a_compass_agent_session_stays_in_everything_else(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("hm", 10), api_call("qm", "hm"),
        say("mm", 100, "qm", [{"type": "text", "text": "t"}], write=10)])
    folder = world["folder"] / "s1" / "subagents"
    session_with(world, [
        user(padded("<system-reminder>\n", 45), 70, meta=True),
        user(padded("<task-notification>", 55), 69)], 100,
        path=folder / "agent-b1.jsonl", prompt=10)
    (folder / "agent-b1.meta.json").write_text(
        json.dumps({"agentType": "builder"}), encoding="utf-8")
    reading = read(world)
    assert tokens_of(reading, OTHER, NOTICES)["input"] == pytest.approx(45)
    assert tokens_of(reading, AGENTS, NOTICES)["total"] == 0
    assert tokens_of(reading, AGENTS, AGENT_MESSAGES)["input"] == pytest.approx(55)
    assert tokens_of(reading, AGENTS, MESSAGES)["total"] > 0
    assert_adds_up(reading)


# ----- queued commands

@pytest.mark.parametrize("origin,part", [
    ({"kind": "task-notification"}, AGENT_MESSAGES),
    ({"kind": "peer", "from": "invented"}, AGENT_MESSAGES),
    ({"kind": "coordinator"}, AGENT_MESSAGES),
    ({"kind": "human"}, MESSAGES),
    ({"kind": "unclassified"}, MESSAGES),
    ({"kind": "a-kind-not-seen-before"}, MESSAGES),
    ({}, MESSAGES),
    (None, MESSAGES),
    ("task-notification", MESSAGES),
])
def test_a_queued_command_goes_by_who_sent_it(world, origin, part):
    session_with(world, [queued(24, origin)], 24)
    reading = read(world)
    assert tokens_of(reading, OTHER, part)["input"] == pytest.approx(24)
    assert_adds_up(reading)


def test_each_origin_of_queued_commands_lands_in_its_own_part_together(world):
    session_with(world, [
        queued(12, {"kind": "task-notification"}, 60),
        queued(14, {"kind": "peer"}, 59),
        queued(16, {"kind": "coordinator"}, 58),
        queued(18, {"kind": "human"}, 57),
        queued(20, {"kind": "unclassified"}, 56),
        queued(22, None, 55)], 12 + 14 + 16 + 18 + 20 + 22)
    reading = read(world)
    assert tokens_of(reading, OTHER, AGENT_MESSAGES)["input"] == pytest.approx(42)
    assert tokens_of(reading, OTHER, MESSAGES)["input"] == pytest.approx(60)
    assert_adds_up(reading)


# ----- Compass hook text

def test_hook_text_compass_adds_is_a_compass_part_and_never_your_message(world):
    session_with(world, [hook_context(37, 60), user("n" * 20, 59)], 37 + 20)
    reading = read(world)
    assert tokens_of(reading, parts.GROUP_COMPASS, "hook conventions")["input"] \
        == pytest.approx(37)
    assert tokens_of(reading, OTHER, MESSAGES)["input"] == pytest.approx(20)
    assert_adds_up(reading)


# ----- the labels

@pytest.mark.parametrize("name,how,agent,expected", [
    ("agent message", "", "", (parts.GROUP_OTHER, AGENT_MESSAGES)),
    ("agent message", "", "builder", (parts.GROUP_AGENTS, AGENT_MESSAGES)),
    ("agent message", "", "general-purpose", (parts.GROUP_OTHER, AGENT_MESSAGES)),
    ("system message", "host", "", (parts.GROUP_OTHER, NOTICES)),
    ("system message", "host", "builder", (parts.GROUP_OTHER, NOTICES)),
])
def test_the_labels_of_agent_and_system_messages(name, how, agent, expected):
    found = parts.label(parts.Item("other", name, 5, how, agent))
    assert found == expected


# ----- the Compass command a command line runs

@pytest.mark.parametrize("line,command", [
    ("compass review 2>&1", "review"),
    ("python .claude/cli/compass sync 2>/dev/null", "sync"),
    ("compass 2>&1", ""),
    ("compass 2> /dev/null", ""),
    ("compass > out.txt", ""),
    ("compass >> out.txt review", "review"),
    ("compass --help", ""),
    ("compass -h", ""),
    ("compass --version 2>&1", ""),
    ("python .claude/cli/compass --help", ""),
    ("compass review --help", "review"),
    ("compass", ""),
    ("compass sync", "sync"),
])
def test_a_redirection_or_an_option_is_never_the_command_name(line, command):
    assert parts.compass_command(line) == command


def test_compass_output_with_a_redirection_is_not_labelled_your_own():
    for line in ("compass 2>&1", "compass --help", "compass --version"):
        assert parts.label(parts.Item("command_output", line, 5)) == (
            parts.GROUP_OTHER, parts.TOOL_RESULTS), line
    assert parts.label(parts.Item("command_output", "compass review 2>&1", 5)) \
        == (parts.GROUP_COMPASS, "command review")
