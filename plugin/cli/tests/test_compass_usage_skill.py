"""The `compass-usage` skill: its frontmatter, the commands its text tells the
agent to run, and the `compass usage tokens` view those commands name. The
description loads into every session's skill list, so its size is held down."""

import io
import os
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
from commands import usage as usage_cmd  # noqa: E402
from compassapi import parts  # noqa: E402

PLUGIN = Path(__file__).resolve().parents[2]
SKILL = PLUGIN / "skills" / "compass-usage" / "SKILL.md"
DESCRIPTION_LIMIT = 100
FENCE = re.compile(r"```[a-z]*\n(.*?)```", re.DOTALL)
CLI_WORD = re.compile(r'(?:^|\s)(?:\S*/)?compass"?\s+([a-z][a-z-]*)(.*)$')


@pytest.fixture(scope="module")
def text():
    return SKILL.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def front(text):
    block = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert block, "the skill has no frontmatter"
    data = {}
    for line in block.group(1).splitlines():
        key, _, value = line.partition(":")
        data[key.strip()] = value.strip().strip('"')
    return data


def body_of(text):
    return text.split("\n---\n", 1)[1]


def compass_lines(text):
    """(command, rest of the line) of every `compass <command>` line inside a
    fenced block of the skill."""
    found = []
    for block in FENCE.findall(body_of(text)):
        for line in block.splitlines():
            match = CLI_WORD.search(line)
            if match:
                found.append((match.group(1), match.group(2).strip()))
    return found


# ----- frontmatter

def test_the_frontmatter_names_the_skill_and_its_one_tool(front):
    assert front["name"] == "compass-usage"
    assert front["allowed-tools"] == "[Bash]"
    assert front["argument-hint"] == "[days]"
    assert front["when_to_use"].strip()


def test_the_description_is_one_short_sentence(front):
    description = front["description"].strip()
    assert 0 < len(description) <= DESCRIPTION_LIMIT, description
    assert description.count(". ") == 0 and description.count("\n") == 0
    assert description.endswith(".")


def test_the_plugin_manifest_lists_the_compass_usage_skill():
    assert "compass-usage" in parts.load_manifest()["skills"]


# ----- the commands it runs

def test_the_skill_runs_compass_usage_tokens_in_both_path_forms(text):
    lines = [row for row in text.splitlines() if "usage tokens" in row]
    assert any('python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" usage tokens' in row
               for row in lines)
    assert any("python3 .claude/cli/compass usage tokens" in row for row in lines)


def test_every_compass_command_in_the_skill_is_one_the_cli_dispatches(text):
    found = compass_lines(text)
    assert found
    for command, _ in found:
        assert command in maincli.VALID_COMMANDS, command


def test_the_view_the_skill_names_is_one_usage_accepts_with_its_flags(text):
    views = [(rest.split()[0], rest.split()[1:])
             for command, rest in compass_lines(text)
             if command == "usage" and rest]
    assert views
    for view, flags in views:
        flags = ["3" if re.match(r"^<.*>$|^N$", flag) else flag for flag in flags]
        out = io.StringIO()
        with redirect_stdout(out):
            code = usage_cmd.run([view, *flags, "--help"])
        assert code == 0, (view, flags)
        assert out.getvalue() == usage_cmd.USAGE


# ----- what it says after the report

def test_the_skill_shows_the_output_as_printed_and_adds_at_most_three_lines(text):
    body = body_of(text)
    assert "as printed" in body
    assert "at most three" in body.lower()


def test_the_skill_never_reruns_the_command_or_opens_a_page(text):
    body = body_of(text)
    assert "never run the command again" in body.lower() \
        or "do not run the command again" in body.lower()
    assert "page" in body.lower()
    assert "do not open a page" in body.lower() \
        or "never open a page" in body.lower()


def test_the_skill_says_shares_are_estimates_and_sends_nothing(text):
    body = body_of(text).lower()
    assert "estimates" in body
    assert "sends nothing" in body or "nothing leaves" in body


def test_the_skill_text_has_no_dash_characters(text):
    assert "\u2014" not in text and "\u2013" not in text
