"""Tests for the saved-reading options of `compass usage tokens`: `--save`,
`--list` and `--compare`. Every session file is invented in a temporary folder
and Compass home is a temporary folder too; nothing here opens a window or
touches a port."""

import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands import usage as usage_cmd  # noqa: E402
from compassapi import privacy  # noqa: E402
from test_usage_tokens import (  # noqa: E402,F401
    EMAIL, OWN_SKILL, PERSON, SECRET_PROJECT, SESSION_ID, as_json, invoke,
    plain_session, private_session, snapshot, world)

FIXED_LINE = ("Figures per 1,000 requests take out how much work each period "
              "held. Costs are list price, and shares are estimates as in the "
              "reading.")


@pytest.fixture(autouse=True)
def compass_home(tmp_path, monkeypatch):
    home = tmp_path / "compass-home"
    monkeypatch.setenv("COMPASS_HOME", str(home))
    return home


def saved_files(compass_home):
    root = compass_home / "token-readings"
    return sorted(root.rglob("*.json")) if root.is_dir() else []


def save(*extra):
    code, out, err = invoke("tokens", "--save", *extra)
    assert code == 0, err
    return re.search(r"\b(\d{8}-\d{6}(?:-\d+)?)\b", out).group(1)


# ----- --save

def test_save_prints_the_report_then_the_id_and_where_it_was_saved(world, compass_home):
    plain_session(world)
    code, out, err = invoke("tokens", "--save", "--label", "first")
    assert code == 0, err
    assert out.index("Cost at list price") < out.index("saved in Compass home")
    last = out.strip().splitlines()[-1]
    assert "saved in Compass home" in last
    assert re.search(r"\d{8}-\d{6}", last)
    assert len(saved_files(compass_home)) == 1


def test_save_with_json_prints_one_object_that_names_the_id(world, compass_home):
    plain_session(world)
    code, out, err = invoke("tokens", "--save", "--json")
    assert code == 0, err
    data = json.loads(out)
    assert data["saved"] == saved_files(compass_home)[0].stem
    assert data["method"] >= 1 and "by_day" in data and "sessions" in data


def test_the_json_reading_carries_method_sessions_and_by_day(world):
    plain_session(world)
    data = as_json(world)
    assert data["method"] >= 1
    assert data["sessions"] == 1
    assert isinstance(data["by_day"], list)
    assert all("requests" in row for row in data["by_part"])


def test_the_label_is_kept_in_the_saved_file(world, compass_home):
    plain_session(world)
    save("--label", "before the change")
    data = json.loads(saved_files(compass_home)[0].read_text(encoding="utf-8"))
    assert data["label"] == "before the change"


def test_a_label_given_as_label_equals_value_is_saved_as_typed(world, compass_home):
    plain_session(world)
    save("--label=equals form")
    data = json.loads(saved_files(compass_home)[0].read_text(encoding="utf-8"))
    assert data["label"] == "equals form"


def test_save_of_all_projects_is_saved_under_the_all_compass_key(world, compass_home):
    plain_session(world)
    save("--all-compass")
    assert saved_files(compass_home)[0].parent.name == "all-compass"


def test_a_save_writes_only_the_counter_and_one_file_under_token_readings(
        world, compass_home):
    plain_session(world)
    before = snapshot(world["root"])
    save("--label", "x")
    after = snapshot(world["root"])
    changed = {p for p in after if before.get(p) != after[p]}
    counter = world["project"] / ".compass" / "meta" / "usage.yaml"
    files = {str(p) for p in saved_files(compass_home)}
    assert changed == {str(counter)} | files


def test_two_saves_give_two_files(world, compass_home):
    plain_session(world)
    first, second = save(), save()
    assert first != second
    assert len(saved_files(compass_home)) == 2


# ----- --list

def test_list_shows_each_saved_reading_with_its_label(world):
    plain_session(world)
    first = save("--label", "one")
    second = save("--label", "two")
    code, out, err = invoke("tokens", "--list")
    assert code == 0, err
    assert first in out and second in out
    assert "one" in out and "two" in out
    assert out.index(first) < out.index(second)


def test_list_of_nothing_says_so_and_exits_0(world):
    code, out, err = invoke("tokens", "--list")
    assert code == 0, err
    assert "no saved readings" in out


def test_list_names_a_damaged_file_and_still_lists_the_rest(world, compass_home):
    plain_session(world)
    good = save()
    folder = saved_files(compass_home)[0].parent
    (folder / "20200101-000000.json").write_text("{nope", encoding="utf-8")
    code, out, err = invoke("tokens", "--list")
    assert code == 0, err
    assert good in out
    line = next(row for row in out.splitlines() if "20200101-000000" in row)
    assert "damaged" in line


def test_list_with_json_prints_the_rows_as_a_json_list(world):
    plain_session(world)
    reading_id = save("--label", "one")
    code, out, err = invoke("tokens", "--list", "--json")
    assert code == 0, err
    rows = json.loads(out)
    assert [r["id"] for r in rows] == [reading_id]
    assert rows[0]["label"] == "one"


# ----- --compare

def test_compare_latest_same_period_shows_no_method_warning_and_the_same_totals(
        world):
    plain_session(world)
    save("--label", "first")
    code, out, err = invoke("tokens", "--compare", "latest", "--same-period",
                            "--json")
    assert code == 0, err
    result = json.loads(out)
    assert "method" not in [w["kind"] for w in result["warnings"]]
    old, new = result["old"]["totals"], result["new"]["totals"]
    for kind in ("input", "output", "cache_read", "cache_write"):
        assert abs(new[kind] - old[kind]) <= 0.001 * max(old[kind], 1)
    assert result["same_period"] is True


def test_compare_text_prints_headers_warnings_groups_parts_then_the_fixed_line(
        world):
    plain_session(world)
    save("--label", "first")
    code, out, err = invoke("tokens", "--compare", "latest", "--same-period")
    assert code == 0, err
    lines = out.strip().splitlines()
    assert lines[-1] == FIXED_LINE
    assert out.count("first") >= 1
    marks = [out.index(text) for text in (
        "Old:", "New:", "Compass text", "rule compass-pipeline")]
    assert marks == sorted(marks), out


def test_compare_text_shows_tokens_beside_cost_for_every_row(world):
    plain_session(world)
    save()
    _, out, _ = invoke("tokens", "--compare", "latest", "--same-period")
    assert "tokens per 1,000 requests" in out
    assert "cost per 1,000 requests" in out


def test_compare_two_saved_readings_by_id(world):
    plain_session(world)
    first, second = save("--label", "a"), save("--label", "b")
    code, out, err = invoke("tokens", "--compare", first, second, "--json")
    assert code == 0, err
    result = json.loads(out)
    assert result["old"]["id"] == first and result["new"]["id"] == second
    assert result["old"]["label"] == "a" and result["new"]["label"] == "b"


def test_compare_with_one_id_reads_the_same_number_of_days_afresh(world):
    plain_session(world)
    reading_id = save("--days", "3")
    code, out, err = invoke("tokens", "--compare", reading_id, "--json")
    assert code == 0, err
    result = json.loads(out)
    assert result["old"]["id"] == reading_id
    assert result["new"]["id"] is None
    assert result["new"]["period"]["to"] > result["old"]["period"]["to"]


def test_compare_names_a_fresh_reading_in_the_text_header(world):
    plain_session(world)
    save()
    _, out, _ = invoke("tokens", "--compare", "latest")
    new_line = next(r for r in out.splitlines() if r.startswith("New:"))
    assert "fresh reading" in new_line


def test_a_label_with_braces_and_percent_signs_prints_as_typed(world):
    plain_session(world)
    save("--label", "{0} %s %d {x}")
    code, out, err = invoke("tokens", "--compare", "latest", "--same-period")
    assert code == 0, err
    assert "({0} %s %d {x})" in out


def test_a_compare_given_as_compare_equals_id_reads_that_reading(world):
    plain_session(world)
    reading_id = save()
    code, _, err = invoke("tokens", "--compare=" + reading_id, "--same-period")
    assert code == 0, err


def test_top_limits_the_part_rows_of_text_and_json(world):
    plain_session(world)
    save()
    _, text, _ = invoke("tokens", "--compare", "latest", "--same-period",
                        "--top", "2")
    _, full, _ = invoke("tokens", "--compare", "latest", "--same-period",
                        "--top", "50")
    _, raw, _ = invoke("tokens", "--compare", "latest", "--same-period",
                       "--top", "2", "--json")
    assert len(text.splitlines()) < len(full.splitlines())
    assert len(json.loads(raw)["parts"]) == 2


def test_compare_with_nothing_saved_exits_1_and_says_so(world):
    plain_session(world)
    code, out, err = invoke("tokens", "--compare", "latest")
    assert code == 1 and out == ""
    assert "no saved reading" in err


def test_compare_with_an_unknown_id_exits_1_without_echoing_it(world):
    plain_session(world)
    save()
    code, _, err = invoke("tokens", "--compare", "20250101-000000")
    assert code == 1
    assert "20250101" not in err


def test_compare_with_a_damaged_reading_exits_1(world, compass_home):
    plain_session(world)
    save()
    folder = saved_files(compass_home)[0].parent
    (folder / "29990101-000000.json").write_text("{nope", encoding="utf-8")
    code, _, err = invoke("tokens", "--compare", "29990101-000000")
    assert code == 1 and "damaged" in err


def test_compare_with_a_reading_of_a_higher_schema_exits_1_naming_it(
        world, compass_home):
    plain_session(world)
    reading_id = save()
    path = saved_files(compass_home)[0]
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema"] = 9
    path.write_text(json.dumps(data), encoding="utf-8")
    code, _, err = invoke("tokens", "--compare", reading_id)
    assert code == 1 and "schema 9" in err


def test_compare_writes_nothing_but_the_counter(world, compass_home):
    plain_session(world)
    save()
    before = snapshot(world["root"])
    invoke("tokens", "--compare", "latest", "--same-period")
    after = snapshot(world["root"])
    changed = {p for p in after if before.get(p) != after[p]}
    counter = world["project"] / ".compass" / "meta" / "usage.yaml"
    assert changed == {str(counter)}


# ----- forbidden combinations

@pytest.mark.parametrize("argv", [
    ["--save", "--compare", "latest"],
    ["--save", "--list"],
    ["--list", "--compare", "latest"],
    ["--compare", "latest", "--days", "3"],
    ["--compare", "latest", "--all-compass"],
    ["--same-period"],
    ["--label", "x"],
    ["--list", "--days", "3"],
    ["--list", "--all-compass"],
    ["--list", "--label", "x"],
    ["--compare", "latest", "--label", "x"],
    ["--compare", "latest", "latest", "--same-period"],
    ["--compare"],
    ["--save", "--label"],
    ["--save", "--label", "x" * 81],
    ["--save", "--label", "line\nbreak"],
    ["--save", "--label", "tab\there"],
])
def test_each_forbidden_combination_exits_1_with_the_usage_line(world, argv):
    plain_session(world)
    code, out, err = invoke("tokens", *argv)
    assert code == 1
    assert out == ""
    assert usage_cmd.TOKENS_USAGE_LINE in err


def test_a_label_of_80_characters_is_saved(world, compass_home):
    plain_session(world)
    save("--label", "y" * 80)
    data = json.loads(saved_files(compass_home)[0].read_text(encoding="utf-8"))
    assert data["label"] == "y" * 80


def test_a_refused_option_saves_nothing(world, compass_home):
    plain_session(world)
    invoke("tokens", "--save", "--label", "x" * 81)
    invoke("tokens", "--save", "--list")
    assert saved_files(compass_home) == []


# ----- help and the code-library lines

OPTION_ARGV = {
    "--days": (["--days", "3"], "days", 3),
    "--all-compass": (["--all-compass"], "all", True),
    "--top": (["--top", "2"], "top", 2),
    "--page": (["--page"], "page", True),
    "--json": (["--json"], "json", True),
    "--save": (["--save"], "save", True),
    "--label": (["--save", "--label", "x"], "label", "x"),
    "--list": (["--list"], "list", True),
    "--compare": (["--compare", "latest"], "compare", "latest"),
    "--same-period": (["--compare", "latest", "--same-period"], "same_period", True),
}


def test_every_option_the_usage_text_names_is_parsed():
    named = set(re.findall(r"--[a-z][a-z-]*", usage_cmd.TOKENS_HELP))
    assert named == set(OPTION_ARGV)
    for option, (argv, key, value) in OPTION_ARGV.items():
        assert usage_cmd._parse_tokens(argv)[key] == value, option


# ----- privacy

def test_no_path_id_email_or_chosen_name_reaches_the_list_or_the_comparison(
        world):
    private_session(world)
    save("--label", "mine")
    outputs = []
    for argv in (["--list"], ["--list", "--json"],
                 ["--compare", "latest", "--same-period"],
                 ["--compare", "latest", "--same-period", "--json"]):
        code, out, err = invoke("tokens", *argv)
        assert code == 0, err
        outputs.append(out)
    denylist = privacy.Denylist(
        patterns=(re.compile(PERSON), re.compile(OWN_SKILL),
                  re.compile("jordan")), skipped=0)
    for output in outputs:
        assert output.isascii()
        assert "\u2014" not in output and "\u2013" not in output
        for needle in (PERSON, OWN_SKILL, EMAIL, SESSION_ID, SECRET_PROJECT,
                       str(world["root"]), "\\Users\\", "/home/", ".jsonl"):
            assert needle not in output, needle
        assert privacy.scan_text(output, denylist=denylist, own=()) == []

