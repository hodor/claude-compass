"""Tests for `compass usage tokens`: the terminal report of where a project's
tokens and cost went, and its JSON form. Every session file is invented in a
temporary folder, dated one day before the real clock because the command reads
the last N days up to now. Nothing here opens a window or touches a port."""

import io
import json
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
import sessionslib  # noqa: E402
from commands import usage as usage_cmd  # noqa: E402
from compassapi import parts, privacy  # noqa: E402

SONNET = "claude-sonnet-5-5"
UNPRICED = "claude-haiku-9-9"
PERSON = "invented-person-7421"
OWN_SKILL = "jordan-invented-notes"
EMAIL = "jordan.invented@somecorp-invented.io"  # privacy: fixture
SECRET_PROJECT = "secret-project-5521"
SESSION_ID = "0f8e7d6c-1234-4abc-9def-0123456789ab"
HOME_PATHS = ("C:\\Users\\" + PERSON + "\\notes\\CLAUDE.md",
              "/home/" + PERSON + "/notes/CLAUDE.md")

COMPASS = parts.GROUP_COMPASS
AGENTS = parts.GROUP_AGENTS
OTHER = parts.GROUP_OTHER

SHARES_NOTE = ("Shares are estimates: each request's exact tokens are shared "
               "out by the characters of its text. A share is how much of the "
               "total a part used, not how much removing it would save.")
COST_NOTE = ("Cost is list price times exact tokens; on a subscription plan "
             "it is not a charge.")


def stamp(seconds=0, days=1):
    moment = datetime.now(timezone.utc) - timedelta(days=days, seconds=seconds)
    return moment.isoformat().replace("+00:00", "Z")


def write_lines(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(
        line if isinstance(line, str) else json.dumps(line) for line in lines)
    path.write_text(body + "\n", encoding="utf-8")
    return path


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("COMPASS_HOME", str(tmp_path / "compass-home"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    project = tmp_path / SECRET_PROJECT
    (project / ".compass").mkdir(parents=True)
    folder = sessionslib.transcripts_dir(project)
    folder.mkdir(parents=True)
    monkeypatch.chdir(project)
    return {"root": tmp_path, "project": project, "folder": folder,
            "home": home}


# ----- record builders

def shape(shape_hash, system_chars):
    return {"type": "api-request-shape", "shapeHash": shape_hash,
            "timestamp": stamp(100),
            "shape": {"system": [{"type": "text", "text": "s" * system_chars}],
                      "tools": []}}


def api_call(request_id, shape_hash):
    return {"type": "api-request", "id": request_id, "shapeHash": shape_hash,
            "timestamp": stamp(100)}


def say(msg, seconds, ref, chars=1, model=SONNET, inp=0, out=0, read=0, write=0):
    return {
        "type": "assistant", "timestamp": stamp(seconds), "requestRef": ref,
        "requestId": "req-" + msg,
        "message": {
            "id": msg, "model": model,
            "content": [{"type": "text", "text": "t" * chars}],
            "usage": {"input_tokens": inp, "output_tokens": out,
                      "cache_read_input_tokens": read,
                      "cache_creation_input_tokens": write}}}


def typed(chars, seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": "u" * chars}}


def attach(kind, chars, seconds=50, **fields):
    record = {"type": "attachment", "timestamp": stamp(seconds),
              "attachment": dict(type=kind, **fields)}
    if chars:
        record["rendered"] = [{"content": "x" * chars}]
    return record


def instructions(*files):
    listed = [{"path": path, "type": "Project", "content": "c" * size}
              for path, size in files]
    return attach("instructions", sum(size for _, size in files), files=listed)


def skill_listing(names, per_line=40):
    lines = ["- %s: %s" % (name, "d" * per_line) for name in names]
    content = "\n".join(lines)
    return attach("skill_listing", len(content) + 1, content=content)


RULE_PATH = "/work/proj/.claude/rules/compass-pipeline.md"


def plain_session(world, name="s1", model=SONNET):
    """Two requests: 1,000,000 input and 500,000 output tokens in all, with a
    shipped rule, a person's own CLAUDE.md and a typed message in context."""
    write_lines(world["folder"] / (name + ".jsonl"), [
        typed(50, 90),
        shape("h1", 100),
        instructions((RULE_PATH, 300), (HOME_PATHS[0], 100)),
        api_call("q1", "h1"),
        say("m1", 80, "q1", model=model, inp=400_000, out=200_000,
            write=1_000_000),
        typed(20, 70),
        api_call("q2", "h1"),
        say("m2", 60, "q2", model=model, inp=600_000, out=300_000,
            read=2_000_000, write=100_000),
    ])


def many_part_session(world, count=20):
    """A session whose skill list names `count` shipped skills, so the reading
    has well over 15 parts."""
    names = sorted(parts.load_manifest()["skills"])[:count]
    assert len(names) == count
    write_lines(world["folder"] / "many.jsonl", [
        shape("h1", 100),
        skill_listing(names),
        typed(30, 90),
        api_call("q1", "h1"),
        say("m1", 80, "q1", inp=1_000_000, out=10_000, write=500_000),
        typed(5, 70),
        api_call("q2", "h1"),
        say("m2", 60, "q2", inp=1_000, out=1_000, read=1_500_000),
    ])


def invoke(*argv):
    """Run `compass usage ...` through the dispatcher; (exit code, stdout,
    stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["usage", *argv])
    return code, out.getvalue(), err.getvalue()


def as_json(world, *argv):
    code, out, err = invoke("tokens", "--json", *argv)
    assert code == 0, err
    return json.loads(out)


def tokens_of_row(row):
    """The estimated tokens of a part row: the second column."""
    return int(re.match(r"^\s+\d+\.\d%\s+([\d,]+)\s", row).group(1)
               .replace(",", ""))


def money(value):
    return "${:,.2f}".format(value)


# ----- the report in order

def test_the_report_prints_headline_totals_cost_shares_parts_then_notes_in_that_order(world):
    plain_session(world)
    code, out, err = invoke("tokens")
    assert code == 0, err
    marks = [out.index(text) for text in (
        "last 7 days", "Exact", "Cost at list price", "Share of cost",
        "parts by estimated cost", SHARES_NOTE, COST_NOTE)]
    assert marks == sorted(marks), out
    lines = out.splitlines()
    assert "1 session," in lines[0] and "2 requests" in lines[0]


def test_the_exact_totals_and_cost_are_the_same_in_text_and_json(world):
    plain_session(world)
    _, out, _ = invoke("tokens")
    data = as_json(world)
    totals = data["totals"]
    assert totals["input"] == 1_000_000 and totals["output"] == 500_000
    assert totals["cache_read"] == 2_000_000
    for kind in ("input", "output", "cache_read"):
        assert "{:,}".format(totals[kind]) in out
    write = totals["cache_write"] + totals["cache_write_1h"]
    assert write == 1_100_000 and "{:,}".format(write) in out
    assert data["cost_usd"] > 0
    assert money(data["cost_usd"]) in out
    assert totals["requests"] == 2
    assert data["sessions"] == 1


def test_the_group_line_carries_each_groups_share_of_cost(world):
    plain_session(world)
    _, out, _ = invoke("tokens")
    data = as_json(world)
    line = next(row for row in out.splitlines() if row.startswith("Share of cost"))
    for group in (COMPASS, AGENTS, OTHER):
        share = data["by_group"][group]["cost_share"]
        assert "{}: {:.1f}%".format(group, share * 100) in line, line


def test_the_part_rows_are_sorted_by_cost_and_name_their_group(world):
    plain_session(world)
    _, out, _ = invoke("tokens")
    rows = [row for row in out.splitlines() if re.match(r"^\s+\d+\.\d%", row)]
    assert rows, out
    costs = [float(re.search(r"\$([\d,]+\.\d\d)", row).group(1).replace(",", ""))
             for row in rows]
    assert costs == sorted(costs, reverse=True)
    for part in ("your messages", "Claude Code's system prompt",
                 "the model's own output"):
        assert any(OTHER + " / " + part in row for row in rows), part
    assert not any(OTHER + " / " + parts.OTHER in row for row in rows)
    assert any(COMPASS + " / rule compass-pipeline" in row for row in rows)
    assert any(OTHER + " / " + parts.OWN in row for row in rows)


def test_the_default_list_holds_15_parts_then_the_rest_summed(world):
    many_part_session(world)
    data = as_json(world)
    every = data["by_part"]
    assert len(every) > 17
    _, out, _ = invoke("tokens")
    rows = [row for row in out.splitlines() if re.match(r"^\s+\d+\.\d%", row)]
    assert len(rows) == 16, out
    rest = rows[-1]
    assert "%d more parts" % (len(every) - 15) in rest
    left = sum(r["tokens"]["total"] for r in every[15:])
    shown = tokens_of_row(rest)
    assert abs(shown - round(left)) <= 1


def test_top_n_changes_how_many_parts_show_and_zero_shows_only_the_rest(world):
    many_part_session(world)
    every = len(as_json(world)["by_part"])
    _, two, _ = invoke("tokens", "--top", "2")
    rows = [row for row in two.splitlines() if re.match(r"^\s+\d+\.\d%", row)]
    assert len(rows) == 3 and "%d more parts" % (every - 2) in rows[-1]
    code, none, _ = invoke("tokens", "--top", "0")
    rows = [row for row in none.splitlines() if re.match(r"^\s+\d+\.\d%", row)]
    assert code == 0 and len(rows) == 1 and "%d more parts" % every in rows[0]


def test_a_top_larger_than_the_parts_shows_every_part_and_no_rest_row(world):
    plain_session(world)
    every = len(as_json(world)["by_part"])
    _, out, _ = invoke("tokens", "--top", "500")
    rows = [row for row in out.splitlines() if re.match(r"^\s+\d+\.\d%", row)]
    assert len(rows) == every and "more part" not in out


def test_the_part_rows_add_up_to_the_totals_shown(world):
    many_part_session(world)
    _, out, _ = invoke("tokens", "--top", "3")
    data = as_json(world)
    rows = [row for row in out.splitlines() if re.match(r"^\s+\d+\.\d%", row)]
    tokens = sum(tokens_of_row(row) for row in rows)
    estimate = sum(r["tokens"]["total"] for r in data["by_part"])
    assert abs(tokens - estimate) <= len(rows)
    shares = sum(float(re.match(r"^\s+(\d+\.\d)%", row).group(1)) for row in rows)
    assert abs(shares - 100.0) <= 0.1 * len(rows)


# ----- the method lines

def test_the_two_fixed_lines_and_the_other_line_close_the_report(world):
    plain_session(world)
    _, out, _ = invoke("tokens")
    assert SHARES_NOTE in out and COST_NOTE in out
    tail = out.splitlines()[-3:]
    assert tail[0] == SHARES_NOTE and tail[1] == COST_NOTE
    assert tail[2].startswith("Text with no Compass name is split by kind")
    for kind in ("tool results", "file reads", "your messages",
                 "the model's own output", "the model's thinking",
                 "tool calls", "images and files"):
        assert kind in tail[2], kind
    assert "one total" not in out


# ----- measured command output

MEASURED_LINE = ("Compass command output: %d of %d results measured from the "
                 "growth between requests; the rest are estimates.")


def measured_session(world):
    """Two requests: the second takes in a Compass command's result of 400
    characters, whose growth of the prompt is 130 tokens."""
    call = {"command": "python .claude/cli/compass review notes"}
    write_lines(world["folder"] / "m1.jsonl", [
        shape("h1", 100), api_call("q1", "h1"),
        {"type": "assistant", "timestamp": stamp(90), "requestRef": "q1",
         "requestId": "req-m1",
         "message": {"id": "m1", "model": SONNET, "content": [
             {"type": "tool_use", "id": "c1", "name": "Bash", "input": call}],
             "usage": {"input_tokens": 0, "output_tokens": 7,
                       "cache_read_input_tokens": 0,
                       "cache_creation_input_tokens": 100}}},
        {"type": "user", "timestamp": stamp(85), "message": {
            "role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "c1",
                 "content": "r" * 400}]}},
        api_call("q2", "h1"),
        say("m2", 80, "q2", inp=20, out=3, read=100, write=117)])


def test_the_text_report_counts_the_measured_command_results_under_the_group_line(world):
    measured_session(world)
    code, out, err = invoke("tokens")
    assert code == 0, err
    lines = out.splitlines()
    group = next(i for i, row in enumerate(lines) if row.startswith("Share of cost"))
    assert lines[group + 1] == MEASURED_LINE % (1, 1)


def test_a_reading_with_no_command_result_still_prints_the_measured_line(world):
    plain_session(world)
    _, out, _ = invoke("tokens")
    assert MEASURED_LINE % (0, 0) in out.splitlines()


def test_the_json_reading_carries_the_method_the_result_counts_and_measured_tokens(world):
    measured_session(world)
    data = as_json(world)
    assert data["method"] == 3
    assert data["command_results"] == {"measured": 1, "estimated": 0}
    rows = {(r["group"], r["part"]): r for r in data["by_part"]}
    assert rows[(COMPASS, "command review")]["measured_tokens"] == pytest.approx(130)
    assert all(r["measured_tokens"] == 0 for key, r in rows.items()
               if key != (COMPASS, "command review"))


# ----- general-purpose agents started under a Compass skill

BOUND_LINE = ("General-purpose agents started under a Compass skill, link not "
              "certain: %s of %s (upper bound), counted in everything else.")


def blocks_say(msg, seconds, blocks, model=SONNET, inp=0, out=0, read=0,
               write=0, extra=None):
    record = {
        "type": "assistant", "timestamp": stamp(seconds), "requestRef": "q1",
        "requestId": "req-" + msg,
        "message": {"id": msg, "model": model, "content": blocks,
                    "usage": {"input_tokens": inp, "output_tokens": out,
                              "cache_read_input_tokens": read,
                              "cache_creation_input_tokens": write}}}
    record.update(extra or {})
    return record


def started_session(world, skill="build", extra=None, model=SONNET):
    """A session that loads `skill`, then starts a general-purpose agent whose
    one request holds 1,000,000 tokens beside the session's own 1,000."""
    write_lines(world["folder"] / "agents1.jsonl", [
        shape("h1", 100), api_call("q1", "h1"),
        blocks_say("m1", 90, [{"type": "tool_use", "id": "sk1", "name": "Skill",
                               "input": {"skill": skill}}],
                   model=model, out=100, write=400),
        blocks_say("m2", 80, [{"type": "tool_use", "id": "tg", "name": "Agent",
                               "input": {"subagent_type": "general-purpose",
                                         "prompt": "go"}}],
                   model=model, out=100, read=400, extra=extra)])
    side = world["folder"] / "agents1" / "subagents"
    write_lines(side / "agent-gp.jsonl", [
        shape("h1", 100), api_call("q1", "h1"), typed(40, 70),
        blocks_say("gp1", 60, [{"type": "text", "text": "t" * 10}],
                   model=model, inp=100_000, out=300_000, write=600_000)])
    (side / "agent-gp.meta.json").write_text(
        json.dumps({"agentType": "general-purpose", "toolUseId": "tg"}),
        encoding="utf-8")


def bound_share(data):
    bound = sum(r["cost_usd"] or 0.0 for r in data["by_part"]
                if r["part"].endswith("(upper bound)"))
    return bound / data["cost_usd"]


def test_the_text_report_gives_the_cost_not_certain_under_the_group_line(world):
    started_session(world)
    data = as_json(world)
    share = bound_share(data)
    assert 0.9 < share < 1.0
    _, out, _ = invoke("tokens")
    lines = out.splitlines()
    group = next(i for i, row in enumerate(lines) if row.startswith("Share of cost"))
    assert lines[group + 1] == BOUND_LINE % ("{:.1f}%".format(share * 100), "cost")
    assert lines[group + 2].startswith("Compass command output:")


def test_a_reading_with_no_price_gives_the_share_of_tokens(world):
    started_session(world, model=UNPRICED)
    _, out, _ = invoke("tokens")
    data = as_json(world)
    bound = sum(r["tokens"]["total"] for r in data["by_part"]
                if r["part"].endswith("(upper bound)"))
    whole = sum(data["totals"][k] for k in
                ("input", "output", "cache_read", "cache_write", "cache_write_1h"))
    assert BOUND_LINE % ("{:.1f}%".format(bound / whole * 100), "tokens") \
        in out.splitlines()


def test_a_certain_link_adds_no_line_and_moves_its_cost_to_work_in_compass_agents(world):
    started_session(world, extra={"attributionSkill": "compass:build"})
    _, out, _ = invoke("tokens")
    assert "link not certain" not in out
    data = as_json(world)
    names = {(r["group"], r["part"]) for r in data["by_part"]}
    assert (AGENTS, "general-purpose agents started by skill build") in names
    assert data["by_group"][AGENTS]["cost_share"] > 0.9
    assert data["agent_links"] == {"agents": 1, "calls_found": 1, "exact": 1,
                                   "upper_bound": 0, "unlinked": 0}


def test_a_reading_with_no_general_purpose_agent_adds_no_line(world):
    plain_session(world)
    _, out, _ = invoke("tokens")
    assert "link not certain" not in out
    assert as_json(world)["agent_links"]["agents"] == 0


def test_the_json_reading_carries_the_agent_link_counts(world):
    started_session(world)
    data = as_json(world)
    assert data["agent_links"] == {"agents": 1, "calls_found": 1, "exact": 0,
                                   "upper_bound": 1, "unlinked": 0}
    assert data["method"] == 3


def test_a_skill_that_is_not_shipped_gives_no_link_and_its_name_is_not_in_the_report(world):
    started_session(world, skill="my-notes")
    _, text_out, _ = invoke("tokens")
    _, json_out, _ = invoke("tokens", "--json")
    assert "link not certain" not in text_out
    for output in (text_out, json_out):
        assert "my-notes" not in output
        assert "general-purpose agents started" not in output
    assert json.loads(json_out)["agent_links"]["unlinked"] == 1
    denylist = privacy.Denylist(
        patterns=(re.compile("my-notes"),), skipped=0)
    for output in (text_out, json_out):
        assert privacy.scan_text(output, denylist=denylist, own=()) == []


# ----- models with no price

def test_a_model_with_no_price_gets_a_warning_and_never_a_zero_cost(world):
    plain_session(world, model=UNPRICED)
    code, out, _ = invoke("tokens")
    assert code == 0
    assert UNPRICED in out
    assert "no price" in out
    assert "$0.00" not in out
    data = as_json(world)
    assert data["cost_usd"] is None
    assert data["unpriced_models"] == [UNPRICED]
    assert data["totals"]["input"] == 1_000_000


def test_a_priced_model_gives_no_price_warning(world):
    plain_session(world)
    _, out, _ = invoke("tokens")
    assert "no price" not in out


# ----- privacy

def private_session(world):
    names = [OWN_SKILL, "build"]
    content = "\n".join("- %s: %s" % (name, "d" * 30) for name in names)
    write_lines(world["folder"] / (SESSION_ID + ".jsonl"), [
        {"type": "user", "timestamp": stamp(95), "cwd": str(world["project"]),
         "sessionId": SESSION_ID,
         "message": {"role": "user", "content":
                     "mail %s about %s in %s" % (EMAIL, SESSION_ID,
                                                 HOME_PATHS[1])}},
        shape("h1", 100),
        instructions((RULE_PATH, 300), (HOME_PATHS[0], 100),
                     (HOME_PATHS[1], 100)),
        attach("skill_listing", len(content) + 1, content=content),
        {"type": "assistant", "timestamp": stamp(85), "requestRef": "q1",
         "requestId": "req-p1",
         "message": {"id": "p1", "model": SONNET, "content": [
             {"type": "tool_use", "id": "tu1", "name": "Bash",
              "input": {"command": "python %s compass-%s review x" % (
                  HOME_PATHS[1], OWN_SKILL)}}],
             "usage": {"input_tokens": 1000, "output_tokens": 100,
                       "cache_read_input_tokens": 0,
                       "cache_creation_input_tokens": 5000}}},
        api_call("q1", "h1"),
        {"type": "user", "timestamp": stamp(80),
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "tu1",
              "content": "result for " + EMAIL}]}},
        api_call("q2", "h1"),
        say("p2", 60, "q2", inp=10, out=10, read=5000),
    ])
    write_lines(world["folder"] / SESSION_ID / "subagents"
                / "agent-private.jsonl", [
        shape("h2", 10), api_call("q3", "h2"),
        say("p3", 55, "q3", inp=10, out=10, write=100)])
    (world["folder"] / SESSION_ID / "subagents"
     / "agent-private.meta.json").write_text(
        json.dumps({"agentType": OWN_SKILL}), encoding="utf-8")


def test_no_path_id_email_or_chosen_name_reaches_the_text_or_the_json(world):
    private_session(world)
    _, text_out, _ = invoke("tokens")
    _, json_out, _ = invoke("tokens", "--json")
    forbidden = [PERSON, OWN_SKILL, EMAIL, SESSION_ID, SECRET_PROJECT,
                 "somecorp-invented", str(world["root"]), str(world["home"]),
                 "\\Users\\", "/home/", ".jsonl"]
    for output in (text_out, json_out):
        for needle in forbidden:
            assert needle not in output, needle
    assert "your own" in text_out
    named = {(r["group"], r["part"]) for r in json.loads(json_out)["by_part"]}
    assert (OTHER, parts.OWN) in named


def test_the_privacy_scan_finds_nothing_in_either_output(world):
    private_session(world)
    _, text_out, _ = invoke("tokens")
    _, json_out, _ = invoke("tokens", "--json")
    denylist = privacy.Denylist(
        patterns=(re.compile(PERSON), re.compile(OWN_SKILL),
                  re.compile("jordan")), skipped=0)
    for output in (text_out, json_out):
        assert privacy.scan_text(output, denylist=denylist, own=()) == []


def test_the_text_is_plain_ascii(world):
    plain_session(world)
    _, out, _ = invoke("tokens")
    assert out.isascii()
    assert "\u2014" not in out and "\u2013" not in out


# ----- sessions and projects

def test_a_subagent_file_belongs_to_its_session_in_the_count(world):
    plain_session(world, "s1")
    write_lines(world["folder"] / "s2.jsonl", [
        shape("h9", 10), api_call("q9", "h9"),
        say("z1", 30, "q9", inp=10, out=10, write=10)])
    write_lines(world["folder"] / "s1" / "subagents" / "agent-a.jsonl", [
        shape("h8", 10), api_call("q8", "h8"),
        say("y1", 40, "q8", inp=10, out=10, write=10)])
    assert as_json(world)["sessions"] == 2
    _, out, _ = invoke("tokens")
    assert "2 sessions" in out.splitlines()[0]
    assert "4 requests" in out.splitlines()[0]


def test_all_compass_reads_every_project_with_a_vault(world):
    plain_session(world)
    other = world["root"] / "second-project"
    (other / ".compass").mkdir(parents=True)
    folder = sessionslib.transcripts_dir(other)
    write_lines(folder / "o1.jsonl", [
        {"type": "user", "timestamp": stamp(95), "cwd": str(other),
         "message": {"role": "user", "content": "hi"}},
        shape("h5", 10), api_call("q5", "h5"),
        say("o1m", 30, "q5", inp=7, out=7, write=7)])
    write_lines(world["folder"] / "first.jsonl", [
        {"type": "user", "timestamp": stamp(99), "cwd": str(world["project"]),
         "message": {"role": "user", "content": "hi"}}])
    own = as_json(world)["totals"]["input"]
    wide = as_json(world, "--all-compass")
    assert wide["totals"]["input"] == own + 7
    assert wide["projects"] == 2
    _, out, _ = invoke("tokens", "--all-compass")
    assert "2 projects" in out.splitlines()[0]


def test_days_picks_the_period_and_names_it(world):
    plain_session(world)
    _, out, _ = invoke("tokens", "--days", "30")
    assert "last 30 days" in out.splitlines()[0]
    code, none, _ = invoke("tokens", "--days", "1")
    assert code == 0 and "no requests in the last 1 day" in none


# ----- arguments

@pytest.mark.parametrize("argv", [
    ["--days", "0"], ["--days", "x"], ["--days", "-3"], ["--days"],
    ["--days", "99999999999999999999"], ["--top", "-1"], ["--top", "x"],
    ["--top"], ["--bogus"], ["extra"],
])
def test_a_bad_argument_exits_1_with_a_usage_line(world, argv):
    plain_session(world)
    code, out, err = invoke("tokens", *argv)
    assert code == 1
    assert out == ""
    assert "usage: compass usage tokens" in err
    assert "--days N" in err and "--top N" in err


def test_a_bad_argument_does_not_echo_what_was_typed(world):
    code, _, err = invoke("tokens", "--" + PERSON)
    assert code == 1 and PERSON not in err


def test_the_equals_form_of_an_option_is_read(world):
    plain_session(world)
    code, out, _ = invoke("tokens", "--days=3", "--top=1")
    assert code == 0 and "last 3 days" in out.splitlines()[0]


# ----- empty and missing

def test_a_project_with_no_sessions_says_so_and_exits_0(world):
    code, out, err = invoke("tokens")
    assert code == 0, err
    assert "no requests in the last 7 days" in out
    assert "Top 15" not in out


def test_the_json_of_an_empty_project_is_valid_with_zero_totals(world):
    data = as_json(world, "--days", "3")
    assert data["totals"]["input"] == 0 and data["days"] == 3
    assert data["sessions"] == 0 and data["by_part"] == []


def test_requests_older_than_the_period_are_not_counted(world):
    plain_session(world)
    write_lines(world["folder"] / "old.jsonl", [
        shape("h3", 10), api_call("q7", "h3"),
        {**say("old1", 30, "q7", inp=999, out=1, write=1),
         "timestamp": stamp(0, days=40)}])
    assert as_json(world)["totals"]["input"] == 1_000_000


# ----- files written

def snapshot(root):
    found = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            found[str(path)] = (len(data), hash(data), path.stat().st_mtime_ns)
    return found


def test_the_only_file_written_is_the_command_counter(world):
    private_session(world)
    plain_session(world)
    before = snapshot(world["root"])
    for argv in (["tokens"], ["tokens", "--json"], ["tokens", "--top", "1"]):
        code, _, err = invoke(*argv)
        assert code == 0, err
    after = snapshot(world["root"])
    changed = {path for path in after if before.get(path) != after[path]}
    changed |= set(before) - set(after)
    counter = world["project"] / ".compass" / "meta" / "usage.yaml"
    assert changed == {str(counter)}
    assert "usage" in counter.read_text(encoding="utf-8")


# ----- bare `compass usage` and the help

def test_bare_usage_prints_the_per_command_record(world):
    meta = world["project"] / ".compass" / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    (meta / "usage.yaml").write_text(
        "since: 2020-01-01\nusage:\n  sync:\n    count: 3\n    last: 2020-01-02\n"
        "  validate:\n    count: 5\n    last: 2020-01-03\n", encoding="utf-8")
    out = io.StringIO()
    with redirect_stdout(out):
        code = usage_cmd.run([])
    assert code == 0
    names = [name for name, _ in maincli.COMMAND_SPECS]
    unused = [n for n in names if n not in ("sync", "validate")]
    expected = ("compass usage (since 2020-01-01)\n"
                "  validate                  5  last 2020-01-03\n"
                "hook-fired entry points (harness traffic, not judgment):\n"
                "  sync                      3  last 2020-01-02\n"
                "NEVER USED (%d):\n" % len(unused)
                + "".join("  %s\n" % n for n in unused))
    assert out.getvalue() == expected


def test_the_help_names_both_views_and_every_option(world):
    code, out, err = invoke("--help")
    assert code == 0 and err == ""
    assert out.strip() == usage_cmd.USAGE.strip()
    for text in ("compass usage tokens", "--days N", "--all-compass",
                 "--top N", "--json", "commands you have not run"):
        assert text in out


def test_the_command_list_line_names_both_views_and_has_the_phrase_commands_you_have_not_run():
    helps = dict(maincli.COMMAND_SPECS)
    line = helps["usage"]
    assert "commands you have not run" in line.lower()
    assert "tokens" in line


def test_a_model_name_with_control_characters_is_shown_cleaned(world):
    plain_session(world, model="odd\x1b[31m-model\n" + "z" * 100)
    _, out, _ = invoke("tokens")
    assert "\x1b" not in out
    warning = next(row for row in out.splitlines() if row.startswith("Warning"))
    assert "odd??31m-model?" in warning and len(warning) < 160


def test_the_heading_counts_the_parts_shown(world):
    plain_session(world)
    _, few, _ = invoke("tokens")
    shown = len(as_json(world)["by_part"])
    assert "Top %d parts by estimated cost" % shown in few
    _, none, _ = invoke("tokens", "--top", "0")
    assert "Top 0" not in none and "Parts by estimated cost" in none
