"""Tests for the split of `compassapi.tokens`: each request's exact tokens are
shared out over the Compass part of the text in its context, by the characters
of each part, so the parts add up to the exact totals. Every session file here
is invented in a temporary folder, with sizes chosen so that one character is
one token and each expected share can be written down."""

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
UNPRICED = "claude-haiku-9-9"
SECRET_TEXT = "invented-private-sentence-7431"
SECRET_OWN = "invented-own-skill-9917"
SECRET_PATH = "/srv/invented-user-3318/notes/CLAUDE.md"
RULE_PATH = "/work/proj/.claude/rules/compass-pipeline.md"

COMPASS = parts.GROUP_COMPASS
AGENTS = parts.GROUP_AGENTS
OTHER = parts.GROUP_OTHER

SYSTEM = "Claude Code's system prompt"
NOTICES = "Claude Code notices"
MESSAGES = "your messages"
MODEL_OUTPUT = "the model's own output"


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

def shape(shape_hash, system_chars, tools=()):
    return {"type": "api-request-shape", "shapeHash": shape_hash,
            "timestamp": stamp(100),
            "shape": {"system": [{"type": "text", "text": "s" * system_chars}],
                      "tools": list(tools)}}


def api_call(request_id, shape_hash):
    return {"type": "api-request", "id": request_id, "shapeHash": shape_hash,
            "timestamp": stamp(100)}


def say(msg, seconds, ref, blocks=None, model=SONNET, inp=0, out=0, read=0,
        write=0):
    """One assistant record of response `msg` that read request `ref`."""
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
    """An attachment whose rendered text is `chars` characters."""
    record = {"type": "attachment", "timestamp": stamp(seconds),
              "attachment": dict(type=kind, **fields)}
    if chars:
        record["rendered"] = [{"content": "x" * chars}]
    return record


def instructions(*files, rendered=None):
    """An `instructions` attachment of (path, content characters) files."""
    listed = [{"path": path, "type": "Project", "content": "c" * size}
              for path, size in files]
    return attach("instructions", rendered or sum(s for _, s in files),
                  files=listed)


def tool_use(block_id, name, tool_input):
    return {"type": "tool_use", "id": block_id, "name": name,
            "input": tool_input}


def result(block_id, chars, seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": block_id,
                 "content": "r" * chars}]}}


def meta_text(chars, seconds=0, source=None, lead=None):
    body = (lead or "Base directory for this skill: ") + "b" * chars
    record = {"type": "user", "timestamp": stamp(seconds), "isMeta": True,
              "message": {"role": "user",
                          "content": [{"type": "text", "text": body}]}}
    if source:
        record["sourceToolUseID"] = source
    return record


def command_tag(name, seconds=0, meta=False):
    body = ("<command-message>%s</command-message>\n"
            "<command-name>/%s</command-name>" % (name, name))
    record = {"type": "user", "timestamp": stamp(seconds),
              "message": {"role": "user",
                          "content": [{"type": "text", "text": body}]}}
    if meta:
        record["isMeta"] = True
    return record, len(body)


def subagent(world, session, name, lines, agent_type="builder"):
    folder = world["folder"] / session / "subagents"
    path = write_lines(folder / f"agent-{name}.jsonl", lines)
    (folder / f"agent-{name}.meta.json").write_text(
        json.dumps({"agentType": agent_type}), encoding="utf-8")
    return path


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


def assert_adds_up(reading):
    """The parts and the groups hold exactly the tokens and the cost of the
    requests."""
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


def two_request_session(world):
    """Request 1 writes 600 characters of context; request 2 reads them and
    adds 60 more. System prompt 100, rule 300, own CLAUDE.md 100, 50 left over
    in the instructions attachment, typed message 50."""
    write_lines(world["folder"] / "s1.jsonl", [
        typed(50, 90),
        shape("h1", 100),
        instructions((RULE_PATH, 300), (SECRET_PATH, 100), rendered=450),
        api_call("q1", "h1"),
        say("m1", 80, "q1", [text(40)], inp=60, out=7, write=600),
        typed(20, 70),
        api_call("q2", "h1"),
        say("m2", 60, "q2", [text(1)], inp=5, out=3, read=600, write=60),
    ])


# ----- the shares of each request

def test_a_request_is_shared_out_by_characters_and_the_parts_add_up(world):
    two_request_session(world)
    reading = read(world)
    rule = tokens_of(reading, COMPASS, "rule compass-pipeline")
    own = tokens_of(reading, OTHER, parts.OWN)
    system = tokens_of(reading, OTHER, SYSTEM)
    notices = tokens_of(reading, OTHER, NOTICES)
    typed_text = tokens_of(reading, OTHER, MESSAGES)
    written = tokens_of(reading, OTHER, MODEL_OUTPUT)
    # request 1: input 60 and cache write 600 over the 600 characters present
    # (rule 300, own 100, prompt 100, 50 left in the instructions, typed 50);
    # request 2: input 5 and write 60 over the 60 new characters (typed 20,
    # reply 40), read 600 over the 600 already there.
    assert rule["input"] == pytest.approx(30)
    assert rule["cache_write"] == pytest.approx(300)
    assert rule["cache_read"] == pytest.approx(300)
    assert own["input"] == pytest.approx(10)
    assert own["cache_write"] == pytest.approx(100)
    assert own["cache_read"] == pytest.approx(100)
    assert system["input"] == pytest.approx(10)
    assert system["cache_write"] == pytest.approx(100)
    assert system["cache_read"] == pytest.approx(100)
    assert notices["input"] == pytest.approx(5)
    assert notices["cache_write"] == pytest.approx(50)
    assert notices["cache_read"] == pytest.approx(50)
    assert typed_text["input"] == pytest.approx(5 + 5 * 20 / 60)
    assert typed_text["cache_write"] == pytest.approx(50 + 20)
    assert typed_text["cache_read"] == pytest.approx(50)
    assert written["input"] == pytest.approx(5 * 40 / 60)
    assert written["cache_write"] == pytest.approx(40)
    assert written["output"] == pytest.approx(10)
    assert tokens_of(reading, OTHER, parts.OTHER)["total"] == 0
    assert_adds_up(reading)


def test_a_part_costs_the_request_cost_times_its_share_of_each_kind(world):
    two_request_session(world)
    reading = read(world)
    rule = part_of(reading, COMPASS, "rule compass-pipeline")
    # request 1: 30 input at 2.0 and 300 write at 2.5; request 2: 300 read at 0.1
    expected = (30 * 2.0 + 300 * 2.5 + 300 * 0.1) / 1_000_000
    assert rule["cost_usd"] == pytest.approx(expected, rel=1e-6)
    assert_adds_up(reading)


def test_a_rule_present_in_five_requests_takes_a_share_of_each_cache_read(world):
    lines = [shape("h1", 100), instructions((RULE_PATH, 300), rendered=300)]
    reads = [100, 200, 300, 400, 500]
    for index, amount in enumerate(reads):
        lines += [api_call("q%d" % index, "h1"),
                  say("m%d" % index, 80 - index, "q%d" % index, [text(1)],
                      read=amount)]
    write_lines(world["folder"] / "s1.jsonl", lines)
    reading = read(world)
    # the rule and the prompt (400 characters) are old from the second request
    # on; each reply (1 character) joins them once the next request has read it
    held = [400, 400, 401, 402, 403]
    expected = sum(amount * 300 / size for amount, size in zip(reads, held))
    rule = tokens_of(reading, COMPASS, "rule compass-pipeline")
    assert rule["cache_read"] == pytest.approx(expected)
    assert_adds_up(reading)


def test_text_sent_again_after_compaction_counts_to_its_own_part(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 100),
        instructions((RULE_PATH, 300), rendered=300),
        typed(10000, 90),
        api_call("q1", "h1"),
        say("m1", 80, "q1", [text(1)], write=10400),
        {"type": "system", "subtype": "compact_boundary",
         "timestamp": stamp(70)},
        {"type": "user", "isCompactSummary": True, "timestamp": stamp(69),
         "message": {"role": "user", "content": "k" * 200}},
        instructions((RULE_PATH, 300), rendered=300),
        api_call("q2", "h1"),
        say("m2", 60, "q2", [text(1)], inp=100, read=100),
    ])
    reading = read(world)
    rule = tokens_of(reading, COMPASS, "rule compass-pipeline")
    summary = tokens_of(reading, OTHER, MODEL_OUTPUT)
    system = tokens_of(reading, OTHER, SYSTEM)
    # request 1 wrote 10,400 characters, 300 of them the rule. Request 2 holds
    # the prompt (100, already cached), the summary (200) and the rule (300)
    # again: input 100 splits 60 to the rule and 40 to the summary, and the
    # cache read goes to the prompt. The 10,000 characters before the boundary
    # take no part of request 2.
    assert rule["cache_write"] == pytest.approx(300)
    assert rule["input"] == pytest.approx(60)
    assert rule["cache_read"] == pytest.approx(0)
    assert summary["input"] == pytest.approx(40)
    assert system["cache_read"] == pytest.approx(100)
    assert_adds_up(reading)


# ----- a session that cannot be split

def test_a_session_without_request_shapes_shows_as_one_unsplit_line(world):
    write_lines(world["folder"] / "s1.jsonl", [
        instructions((RULE_PATH, 300), rendered=300),
        say("m1", 80, "q1", [text(5)], inp=10, out=2, read=30, write=40),
        say("m2", 60, "q2", [text(5)], inp=1, out=1, read=70, write=3),
    ])
    reading = read(world)
    line = part_of(reading, OTHER, tokens.UNSPLIT)
    assert line is not None
    assert line["tokens"]["total"] == pytest.approx(10 + 2 + 30 + 40 + 1 + 1 + 70 + 3)
    assert [r["part"] for r in reading.by_part] == [tokens.UNSPLIT]
    assert reading.unsplit_requests == 2
    assert tokens_of(reading, COMPASS, "rule compass-pipeline")["total"] == 0
    assert_adds_up(reading)


def test_an_unsplit_session_beside_a_split_one_keeps_both_exact(world):
    two_request_session(world)
    write_lines(world["folder"] / "s2.jsonl", [
        say("n1", 30, "none", [text(5)], inp=10, out=2, read=30, write=40)])
    reading = read(world)
    assert tokens_of(reading, OTHER, tokens.UNSPLIT)["total"] == pytest.approx(82)
    assert reading.unsplit_requests == 1
    assert tokens_of(reading, COMPASS, "rule compass-pipeline")["input"] \
        == pytest.approx(30)
    assert_adds_up(reading)


# ----- the groups of one session

def test_output_goes_to_the_group_of_the_session_that_wrote_it(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 80, "q1", [text(1)], out=11, write=10)])
    subagent(world, "s1", "b1", [
        shape("h2", 10), api_call("q2", "h2"),
        say("m2", 70, "q2", [text(1)], out=13, write=10)], "builder")
    subagent(world, "s1", "g1", [
        shape("h3", 10), api_call("q3", "h3"),
        say("m3", 65, "q3", [text(1)], out=17, write=10)], "general-purpose")
    write_lines(world["folder"] / "worker.jsonl", [
        {"type": "user", "timestamp": stamp(120), "message": {
            "role": "user", "content": tokens.CAPTURE_PROMPT_HEAD + "x"}},
        shape("h4", 10), api_call("q4", "h4"),
        say("m4", 60, "q4", [text(1)], out=19, write=10)])
    reading = read(world)
    assert tokens_of(reading, AGENTS, MODEL_OUTPUT)["output"] == pytest.approx(13 + 19)
    assert tokens_of(reading, OTHER, MODEL_OUTPUT)["output"] == pytest.approx(11 + 17)
    assert_adds_up(reading)


def test_a_compass_agent_splits_body_skills_and_work_into_their_groups(world):
    body = parts.agent_body_chars("builder")
    assert body > 0
    lead, lead_chars = command_tag("obsidian", 85, meta=True)
    prefix = len("Base directory for this skill: ")
    write_lines(world["folder"] / "s1.jsonl", [
        shape("hm", 10), api_call("qm", "hm"),
        say("mm", 100, "qm", [text(1)], write=10)])
    subagent(world, "s1", "b1", [
        typed(200, 95), lead, meta_text(800, 84),
        shape("h1", body + 500), api_call("q1", "h1"),
        say("m1", 80, "q1", [text(1)],
            write=body + 500 + 200 + lead_chars + prefix + 800)], "builder")
    reading = read(world)

    def written(group, part):
        return tokens_of(reading, group, part)["cache_write"]

    assert written(COMPASS, "agent builder") == pytest.approx(body)
    assert written(COMPASS, "skill obsidian") == pytest.approx(
        lead_chars + prefix + 800)
    # the rest of its system prompt (500) and the main session's prompt (10)
    assert written(OTHER, SYSTEM) == pytest.approx(510)
    # the brief it was given
    assert written(AGENTS, MESSAGES) == pytest.approx(200)
    assert_adds_up(reading)


# ----- where each kind of text is recognized

def test_skill_and_agent_lines_split_into_one_part_each(world):
    skill_lines = ["- build: Plan and build.", "- compass:spec: Write a spec.",
                   "- %s: %s" % (SECRET_OWN, "Mine.")]
    agent_lines = ["- builder: Builds code.", "- %s: %s" % (SECRET_OWN, "Mine.")]
    skill_chars = sum(len(line) + 1 for line in skill_lines) + 40
    agent_chars = sum(len(line) + 1 for line in agent_lines) + 15
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10),
        attach("skill_listing", skill_chars, content="\n".join(skill_lines),
               names=["build"]),
        attach("agent_listing_delta", agent_chars, addedLines=agent_lines),
        api_call("q1", "h1"),
        say("m1", 80, "q1", [text(1)], write=10 + skill_chars + agent_chars)])
    reading = read(world)

    def written(group, part):
        return tokens_of(reading, group, part)["cache_write"]

    assert written(COMPASS, "skill build") == pytest.approx(len(skill_lines[0]) + 1)
    assert written(COMPASS, "skill spec") == pytest.approx(len(skill_lines[1]) + 1)
    assert written(COMPASS, "agent builder") == pytest.approx(len(agent_lines[0]) + 1)
    assert written(OTHER, parts.OWN) == pytest.approx(
        len(skill_lines[2]) + 1 + len(agent_lines[1]) + 1)
    # the prompt, and the text around the lists
    assert written(OTHER, SYSTEM) == pytest.approx(10)
    assert written(OTHER, NOTICES) == pytest.approx(40 + 15)
    assert_adds_up(reading)


def test_skill_bodies_arrive_by_call_command_and_after_compaction(world):
    tag, tag_chars = command_tag("handoff", 70)
    prefix = len("Base directory for this skill: ")
    call = {"skill": "compass:build"}
    call_chars = len(json.dumps(call))
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("tu1", "Skill", call)], write=10),
        result("tu1", 20, 85),
        meta_text(1000, 84, source="tu1"),
        tag, meta_text(300, 60),
        {"type": "attachment", "timestamp": stamp(55),
         "attachment": {"type": "invoked_skills", "skills": [
             {"name": "compass:build", "path": "p", "content": "i" * 400},
             {"name": SECRET_OWN, "path": "p", "content": "j" * 60}]},
         "rendered": [{"content": "x" * 500}]},
        api_call("q2", "h1"),
        say("m2", 40, "q2", [text(1)], read=10,
            write=call_chars + 20 + (prefix + 1000) + tag_chars
            + (prefix + 300) + 500)])
    reading = read(world)

    def written(group, part):
        return tokens_of(reading, group, part)["cache_write"]

    assert written(COMPASS, "skill build") == pytest.approx(prefix + 1000 + 400)
    assert written(COMPASS, "skill handoff") == pytest.approx(prefix + 300)
    assert written(OTHER, parts.OWN) == pytest.approx(60)
    # the prompt (10, written by request 1), the call, its result, the typed
    # command and the wrapper of the invoked skills (500 less the two bodies)
    assert written(OTHER, SYSTEM) == pytest.approx(10)
    assert written(OTHER, parts.TOOL_CALLS) == pytest.approx(call_chars)
    assert written(OTHER, parts.TOOL_RESULTS) == pytest.approx(20)
    assert written(OTHER, MESSAGES) == pytest.approx(tag_chars)
    assert written(OTHER, NOTICES) == pytest.approx(40)
    assert_adds_up(reading)


def test_a_compass_command_result_and_a_hook_text_are_parts_of_their_own(world):
    compass_call = {"command": "python .claude/cli/compass review notes"}
    other_call = {"command": "git commit -m 'fix compass review'"}
    calls = len(json.dumps(compass_call)) + len(json.dumps(other_call))
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("tu1", "Bash", compass_call),
                             tool_use("tu2", "Bash", other_call)], write=10),
        result("tu1", 400, 85), result("tu2", 100, 84),
        attach("hook_additional_context", 70, content=[
            "Compass conventions for some/file.py:\nCONV-001"]),
        attach("hook_additional_context", 33,
               content=["Somebody's own hook text"]),
        attach("hook_success", 999, hookName="PostToolUse:Read"),
        api_call("q2", "h1"),
        say("m2", 40, "q2", [text(1)], read=10,
            write=calls + 400 + 100 + 70 + 33)])
    reading = read(world)

    def written(group, part):
        return tokens_of(reading, group, part)["cache_write"]

    assert written(COMPASS, "command review") == pytest.approx(400)
    assert written(COMPASS, "hook conventions") == pytest.approx(70)
    assert written(OTHER, parts.OWN) == pytest.approx(33)
    # the prompt (10, written by request 1), the two calls and the result of
    # the other command
    assert written(OTHER, SYSTEM) == pytest.approx(10)
    assert written(OTHER, parts.TOOL_CALLS) == pytest.approx(calls)
    assert written(OTHER, parts.TOOL_RESULTS) == pytest.approx(100)
    assert_adds_up(reading)


def test_a_hook_success_record_never_counts_toward_a_part(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10),
        attach("hook_success", 5000, hookName="PostToolUse:Read"),
        api_call("q1", "h1"),
        say("m1", 80, "q1", [text(1)], write=10)])
    reading = read(world)
    assert tokens_of(reading, OTHER, SYSTEM)["cache_write"] == pytest.approx(10)
    assert [r["part"] for r in reading.by_part] == [SYSTEM]


# ----- sums, models and what is printed

def test_a_response_in_two_files_is_shared_out_once(world):
    two_request_session(world)
    original = (world["folder"] / "s1.jsonl").read_text(encoding="utf-8")
    (world["folder"] / "s2.jsonl").write_text(original, encoding="utf-8")
    reading = read(world)
    assert reading.totals["requests"] == 2
    assert tokens_of(reading, COMPASS, "rule compass-pipeline")["input"] == pytest.approx(30)
    assert_adds_up(reading)


def test_a_model_without_a_price_keeps_part_tokens_and_no_cost(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 80, "q1", [text(1)], model=UNPRICED, inp=10, write=10)])
    reading = read(world)
    row = part_of(reading, OTHER, SYSTEM)
    assert row["tokens"]["total"] == pytest.approx(20)
    assert row["cost_usd"] is None
    assert all(g["cost_usd"] is None for g in reading.by_group.values())


def test_the_groups_are_always_listed_with_their_shares_of_the_total(world):
    two_request_session(world)
    groups = read(world).by_group
    assert list(groups) == [COMPASS, AGENTS, OTHER]
    assert groups[AGENTS]["tokens"]["total"] == 0
    assert groups[COMPASS]["cost_share"] + groups[AGENTS]["cost_share"] \
        + groups[OTHER]["cost_share"] == pytest.approx(1)
    assert groups[COMPASS]["token_share"] == pytest.approx(
        groups[COMPASS]["tokens"]["total"]
        / sum(g["tokens"]["total"] for g in groups.values()))


def test_the_dictionary_form_holds_no_path_name_or_message_text(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10),
        instructions((RULE_PATH, 30), (SECRET_PATH, 40)),
        attach("skill_listing", 60, content="- %s: %s" % (SECRET_OWN, SECRET_TEXT)),
        api_call("q1", "h1"),
        say("m1", 90, "q1", [
            {"type": "text", "text": SECRET_TEXT},
            tool_use("tu1", "Bash", {"command": "echo " + SECRET_TEXT})], write=100),
        result("tu1", 20, 85),
        api_call("q2", "h1"),
        say("m2", 80, "q2", [text(1)], read=100, inp=20)])
    reading = read(world)
    dumped = json.dumps(reading.as_dict())
    for secret in (SECRET_TEXT, SECRET_OWN, SECRET_PATH, "invented-user-3318"):
        assert secret not in dumped
    assert '"by_part"' in dumped and '"by_group"' in dumped
    assert_adds_up(reading)


def test_a_skill_body_after_a_skill_call_is_named_by_the_call_without_its_lead_text(world):
    call = {"skill": "build"}
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("m1", 90, "q1", [tool_use("tu1", "Skill", call)], write=10),
        {"type": "user", "isMeta": True, "timestamp": stamp(80),
         "message": {"role": "user", "content": [
             {"type": "text", "text": "w" * 120}]}},
        api_call("q2", "h1"),
        say("m2", 40, "q2", [text(1)], read=10,
            write=len(json.dumps(call)) + 120)])
    reading = read(world)
    assert tokens_of(reading, COMPASS, "skill build")["cache_write"] \
        == pytest.approx(120)
    assert_adds_up(reading)


def test_a_price_tier_with_other_rates_still_shares_the_whole_cost(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 100), instructions((RULE_PATH, 300), rendered=300),
        api_call("q1", "h1"),
        say("m1", 90, "q1", [text(1)], model="claude-haiku-5-5", inp=500,
            out=40, read=150_000, write=400),
        api_call("q2", "h1"),
        say("m2", 80, "q2", [text(1)], model="claude-haiku-5-5", inp=50,
            out=40, read=2_000, write=40)])
    reading = read(world)
    assert reading.cost_usd is not None
    assert part_of(reading, COMPASS, "rule compass-pipeline")["cost_usd"] > 0
    assert_adds_up(reading)


def test_records_of_the_wrong_shape_are_skipped_and_the_rest_still_splits(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 10),
        {"type": "api-request", "id": "q0", "shapeHash": ["not", "a", "hash"]},
        {"type": "attachment", "attachment": {"type": "instructions",
                                              "files": "nonsense"},
         "rendered": 12},
        {"type": "attachment", "attachment": ["not a mapping"]},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": ["x"], "content": "r" * 9},
            "plain string block", {"type": "text", "text": 7}]}},
        api_call("q1", "h1"),
        say("m1", 90, "q1", [
            {"type": "text", "text": 5}, {"type": "tool_use", "id": ["y"],
                                          "name": "Bash", "input": "oops"},
            "not a block"], write=10),
        {"type": "assistant", "message": {"id": "bad", "content": "text",
                                          "usage": "none"}}])
    reading = read(world)
    assert reading.totals["requests"] == 1
    assert {row["group"] for row in reading.by_part} == {OTHER}
    assert part_of(reading, OTHER, SYSTEM) is not None
    assert tokens_of(reading, OTHER, parts.OTHER)["total"] == 0
    assert_adds_up(reading)
