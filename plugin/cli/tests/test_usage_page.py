"""Tests for the page of a token reading and of a comparison of two readings:
`compassapi.usagepage.write` and `compass usage tokens --page`. Sessions are
invented, the vault is a git repository in a temporary folder, and the delivery
of the review is a recorder, so no service starts and no window opens.

Adversarial themes: a bar whose length disagrees with its number, a new or gone
part drawn as a pair, a table of text rows, a page that loads an address or runs
a script, private text on the page, a page asked for where none can be shown,
and two live pages after two runs.
"""

import json
import os
import re
import subprocess
import sys
from html import unescape
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from compassapi import parts, privacy, readings, tokens, usagepage  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.test_usage_tokens import (  # noqa: E402,F401
    COMPASS, EMAIL, HOME_PATHS, OWN_SKILL, PERSON, SECRET_PROJECT,
    SESSION_ID, UNPRICED, invoke, many_part_session, plain_session,
    private_session, world)

READING_TITLE = "Where Compass's tokens went"
COMPARE_TITLE = "Two readings compared"


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t",
                    "-c", "user.email=t@example.com",
                    "-c", "core.autocrlf=false", *args],
                   check=True, capture_output=True)


@pytest.fixture
def shown(world, monkeypatch):
    """The world with a committed vault that sends reviews to the browser;
    yields the request files handed to the browser surface."""
    vault = world["project"] / ".compass"
    (vault / ".gitignore").write_bytes(b"tmp/\n")
    (vault / "meta").mkdir(exist_ok=True)
    (vault / "meta" / "plugin.yaml").write_bytes(b"review_editor: web\n")
    (vault / "index.md").write_bytes(b"# Index\n")
    git(vault, "init", "-q")
    git(vault, "add", "-A")
    git(vault, "commit", "-q", "-m", "vault")
    delivered = []
    monkeypatch.setattr(web, "find_browser", lambda: object())
    monkeypatch.setattr(web, "deliver",
                        lambda context, path: delivered.append(Path(path)))
    world["vault"] = vault
    world["delivered"] = delivered
    return world


def made(vault, kind):
    folder = vault / "tmp" / "token-readings"
    return (sorted(folder.glob("*-%s.md" % kind)),
            sorted(folder.glob("*-%s.html" % kind)))


def section(page, name):
    found = re.search(r'<section id="%s">(.*?)</section>' % name, page, re.S)
    assert found, "no section " + name
    return found.group(1)


def widths(text, css):
    return [float(w) for w in re.findall(
        r'<rect class="%s"[^>]*\bwidth="([\d.]+)"' % css, text)]


def pairs(text):
    """{pair name: its markup} of a section."""
    return {unescape(name): markup for name, markup in re.findall(
        r'<div class="pair" data-pair="([^"]*)">(.*?)</div>', text, re.S)}


def reading_data(world):
    return tokens.read_project(world["project"], days=7).as_dict()


def write_reading(world, data):
    record, page = usagepage.write(data, world["project"] / ".compass")
    return (record.read_text(encoding="utf-8"),
            page.read_text(encoding="utf-8"), record, page)


# ----- the reading page

def test_write_names_record_and_page_alike_in_the_vaults_tmp(world):
    plain_session(world)
    _, _, record, page = write_reading(world, reading_data(world))
    folder = world["project"] / ".compass" / "tmp" / "token-readings"
    assert record.parent == page.parent == folder
    assert record.stem == page.stem
    assert re.match(r"^\d{8}-\d{6}-reading$", record.stem)
    assert (record.suffix, page.suffix) == (".md", ".html")


def test_a_second_write_in_the_same_second_keeps_the_first(world):
    plain_session(world)
    data = reading_data(world)
    written = [usagepage.write(data, world["project"] / ".compass")[1]
               for _ in range(3)]
    assert len(set(written)) == 3 and all(p.is_file() for p in written)
    assert all(p.stem.endswith("-reading") for p in written)


def test_the_page_holds_one_bar_per_top_part_as_long_as_its_cost(world):
    many_part_session(world)
    data = reading_data(world)
    _, page, _, _ = write_reading(world, data)
    listed = section(page, "parts")
    lengths = widths(listed, "part")
    assert len(lengths) == 15
    assert lengths == sorted(lengths, reverse=True)
    costs = [row["cost_usd"] for row in data["by_part"][:15]]
    for length, cost in zip(lengths, costs):
        assert length == pytest.approx(lengths[0] * cost / costs[0], abs=0.02)
    rest = widths(listed, "rest")
    assert len(rest) == 1 and rest[0] > 0
    assert "other (%d more part" % (len(data["by_part"]) - 15) in listed


def test_a_reading_of_few_parts_draws_no_other_bar(world):
    plain_session(world)
    data = reading_data(world)
    assert len(data["by_part"]) <= 15
    _, page, _, _ = write_reading(world, data)
    assert len(widths(section(page, "parts"), "part")) == len(data["by_part"])
    assert widths(section(page, "parts"), "rest") == []


def test_the_group_bar_is_cut_in_three_that_fill_it(world):
    plain_session(world)
    _, page, _, _ = write_reading(world, reading_data(world))
    cut = widths(section(page, "groups"), "group")
    assert len(cut) == 3
    assert sum(cut) == pytest.approx(100, abs=0.1)


def test_every_part_row_gives_its_bar_the_same_room(world):
    many_part_session(world)
    _, page, _, _ = write_reading(world, reading_data(world))
    columns = re.search(r"\.row\{[^}]*grid-template-columns:([^;]*);", page)
    assert columns and "auto" not in columns.group(1)


def test_there_is_one_bar_for_each_day(world):
    from tests.test_usage_tokens import api_call, say, shape, stamp, write_lines

    old = say("m0", 0, "q0", inp=1000, out=10)
    old["timestamp"] = stamp(days=3)
    write_lines(world["folder"] / "older.jsonl",
                [shape("h1", 100), api_call("q0", "h1"), old])
    plain_session(world)
    data = reading_data(world)
    assert len(data["by_day"]) >= 2
    _, page, _, _ = write_reading(world, data)
    assert len(widths(section(page, "days"), "day")) == len(data["by_day"])


def test_the_head_and_the_method_line_say_what_the_figures_are(world):
    plain_session(world)
    data = reading_data(world)
    record, page, _, _ = write_reading(world, data)
    assert "list price, not a charge" in page
    assert "Compass command output:" in page
    assert "Shares are estimates" in page
    assert "Counting method %d" % data["method"] in page
    assert "Shares are estimates" in record


def test_a_reading_with_no_compass_text_draws_an_empty_compass_bar(world):
    from tests.test_usage_tokens import say, typed, write_lines

    write_lines(world["folder"] / "bare.jsonl",
                [typed(50, 90), say("m1", 80, None, inp=1000, out=100)])
    data = reading_data(world)
    assert data["by_group"][COMPASS]["cost_share"] == 0
    _, page, _, _ = write_reading(world, data)
    assert widths(section(page, "groups"), "group")[0] == 0
    assert widths(section(page, "days"), "day") == [0]


def test_a_reading_with_no_price_draws_bars_by_tokens(world):
    plain_session(world, model=UNPRICED)
    data = reading_data(world)
    assert data["cost_usd"] is None
    _, page, _, _ = write_reading(world, data)
    listed = section(page, "parts")
    assert "estimated tokens" in listed
    assert max(widths(listed, "part")) > 0
    assert "list price" not in section(page, "head")
    assert "No price for model" in page


def test_an_empty_reading_still_writes_a_page(world):
    data = reading_data(world)
    record, page, _, _ = write_reading(world, data)
    assert "no requests" in page and "no requests" in record


def test_the_page_is_self_contained_and_runs_nothing(world):
    many_part_session(world)
    _, page, _, _ = write_reading(world, reading_data(world))
    for banned in ("<table", "<script", "@import", "url(", "://"):
        assert banned not in page, banned
    assert not re.search(r"\b(src|href)\s*=", page)
    assert page.lower().startswith("<!doctype html>")


def test_no_private_text_reaches_the_page_or_the_record(world):
    private_session(world)
    record, page, _, _ = write_reading(world, reading_data(world))
    for text in (record, page):
        for secret in (PERSON, OWN_SKILL, EMAIL, SECRET_PROJECT, SESSION_ID,
                       *HOME_PATHS, str(world["home"]), str(world["root"])):
            assert secret not in text, secret
        names = privacy.Denylist((re.compile(PERSON), re.compile("jordan", re.I)))
        found = privacy.scan_text(text, denylist=names, own=())
        assert found == [], found


def test_a_label_the_person_typed_is_escaped(world):
    plain_session(world)
    reading = tokens.read_project(world["project"], days=7)
    old = readings.snapshot(reading, world["project"], "<b>old</b>")
    old["id"] = "20260101-000000"
    new = readings.snapshot(reading, world["project"])
    result = readings.compare(old, new)
    _, page = usagepage.write(result, world["project"] / ".compass")
    text = page.read_text(encoding="utf-8")
    assert "<b>old</b>" not in text and "&lt;b&gt;old" in text


# ----- the comparison page

def compared(world):
    """A comparison of an old reading with one part gone and a new one with a
    part added, of another method, over the same period."""
    plain_session(world)
    reading = tokens.read_project(world["project"], days=7)
    old = readings.snapshot(reading, world["project"])
    new = json.loads(json.dumps(old))
    old["id"] = "20260101-000000"
    new["method"] = old["method"] + 1
    moved = dict(new["by_part"][0], part="skill: added-part")
    new["by_part"] = new["by_part"][1:] + [moved]
    return readings.compare(old, new)


def test_the_comparison_draws_a_pair_of_bars_for_each_group(world):
    result = compared(world)
    _, page = usagepage.write(result, world["project"] / ".compass")
    assert page.stem.endswith("-compare")
    drawn = pairs(section(page.read_text(encoding="utf-8"), "groups"))
    assert len(drawn) == 2 * len(result["groups"])
    for markup in drawn.values():
        assert len(widths(markup, "old")) == 1
        assert len(widths(markup, "new")) == 1


def test_a_new_or_gone_part_is_drawn_with_one_bar(world):
    result = compared(world)
    _, page = usagepage.write(result, world["project"] / ".compass")
    drawn = pairs(section(page.read_text(encoding="utf-8"), "parts"))
    assert len(drawn) == len(result["parts"])
    seen = set()
    for row in result["parts"]:
        markup = [m for name, m in drawn.items() if name.endswith(row["part"])]
        assert len(markup) == 1, row["part"]
        old, new = widths(markup[0], "old"), widths(markup[0], "new")
        expected = {"new": (0, 1), "gone": (1, 0), "changed": (1, 1)}
        assert (len(old), len(new)) == expected[row["status"]], row
        seen.add(row["status"])
    assert seen == {"new", "gone", "changed"}


def test_the_comparison_leads_with_both_readings_and_the_warnings(world):
    result = compared(world)
    assert {w["kind"] for w in result["warnings"]} >= {"method", "overlap"}
    record, page = usagepage.write(result, world["project"] / ".compass")
    text = page.read_text(encoding="utf-8")
    head = section(text, "readings")
    assert "Old" in head and "New" in head and "20260101-000000" in head
    assert "The counting method differs" in head
    assert "The periods overlap" in head
    assert text.index('id="readings"') < text.index('id="groups"')
    assert "Figures per 1,000 requests" in text
    assert "Figures per 1,000 requests" in record.read_text(encoding="utf-8")


def test_a_comparison_that_lists_no_part_still_speaks_of_cost(world):
    result = compared(world)
    result["parts_total"], result["parts"] = len(result["parts"]), []
    _, page = usagepage.write(result, world["project"] / ".compass")
    assert "change in cost" in section(page.read_text(encoding="utf-8"), "parts")


def test_the_daily_range_of_each_reading_is_a_band(world):
    result = compared(world)
    _, page = usagepage.write(result, world["project"] / ".compass")
    drawn = section(page.read_text(encoding="utf-8"), "days")
    assert len(widths(drawn, "band")) == 2
    assert all(w > 0 for w in widths(drawn, "band"))


def test_the_comparison_page_has_no_table_and_no_script(world):
    _, page = usagepage.write(compared(world), world["project"] / ".compass")
    text = page.read_text(encoding="utf-8")
    for banned in ("<table", "<script", "@import", "url(", "://"):
        assert banned not in text, banned


# ----- compass usage tokens --page

def last_line(out):
    return out.rstrip("\n").splitlines()[-1]


def test_page_sends_the_record_and_the_page_as_a_page_to_read(shown):
    plain_session(shown)
    _, plain, _ = invoke("tokens")
    code, out, err = invoke("tokens", "--page")
    assert code == 0, err
    assert out.startswith(plain)
    assert len(shown["delivered"]) == 1
    request = json.loads(shown["delivered"][0].read_text(encoding="utf-8"))
    assert request["read_only"] is True
    assert request["title"] == READING_TITLE
    records, pages = made(shown["vault"], "reading")
    assert [Path(f["file"]).name for f in request["files"]] == [
        records[0].name, pages[0].name]
    assert last_line(out) == "page: " + request["id"]
    assert plain in records[0].read_text(encoding="utf-8")


def test_page_prints_the_address_of_the_review_bar(shown, monkeypatch):
    info = {"port": 1, "secret": "invented"}
    monkeypatch.setattr(reviewserve, "find_running", lambda vault, **options: info)
    plain_session(shown)
    code, out, err = invoke("tokens", "--page")
    assert code == 0, err
    review_id = json.loads(shown["delivered"][0].read_text(encoding="utf-8"))["id"]
    assert last_line(out) == "page: %s http://127.0.0.1:1/r/%s/%s" % (
        review_id, review_id, reviewserve.token_for(info["secret"], review_id))


def test_page_goes_with_a_comparison(shown):
    plain_session(shown)
    assert invoke("tokens", "--save")[0] == 0
    code, out, err = invoke("tokens", "--compare", "latest", "--same-period",
                            "--page")
    assert code == 0, err
    request = json.loads(shown["delivered"][0].read_text(encoding="utf-8"))
    assert request["title"] == COMPARE_TITLE
    assert last_line(out) == "page: " + request["id"]
    assert made(shown["vault"], "compare")[1]


def test_running_again_leaves_one_live_page_of_each_kind(shown):
    plain_session(shown)
    assert invoke("tokens", "--save")[0] == 0
    invoke("tokens", "--page")
    invoke("tokens", "--compare", "latest", "--page")
    invoke("tokens", "--page")
    first, comparison, second = shown["delivered"]
    closed = [reviewlib.closed_path(p).exists()
              for p in (first, comparison, second)]
    assert closed == [True, False, False]


def test_a_surface_that_cannot_show_it_says_so_and_exits_0(shown, monkeypatch):
    plain_session(shown)
    (shown["vault"] / "meta" / "plugin.yaml").write_bytes(
        b"review_editor: obsidian\nreview_prefers: markdown\n")
    git(shown["vault"], "commit", "-aqm", "editor")
    code, out, err = invoke("tokens", "--page")
    assert code == 0, err
    assert last_line(out) == ("page not shown: a page to read opens in the "
                              "browser (compass review --editor web)")
    assert "Cost at list price" in out
    assert shown["delivered"] == []


def test_a_service_that_does_not_start_is_not_reported_as_shown(shown, monkeypatch):
    def no_service(context, path):
        sys.stderr.write("compass review: the review service did not start; "
                         "run compass review --serve\n")

    monkeypatch.setattr(web, "deliver", no_service)
    plain_session(shown)
    code, out, _ = invoke("tokens", "--page")
    assert code == 0
    assert last_line(out).startswith("page not shown: the review service did not start")


def test_a_vault_that_does_not_ignore_tmp_still_shows_the_page(shown):
    plain_session(shown)
    (shown["vault"] / ".gitignore").write_bytes(b"")
    git(shown["vault"], "commit", "-aqm", "tmp not ignored")
    code, out, _ = invoke("tokens", "--page")
    assert code == 0
    assert last_line(out).startswith("page: ")
    assert len(shown["delivered"]) == 1


def test_a_refusal_of_the_review_names_no_folder_and_closes_no_older_page(
        shown, monkeypatch):
    plain_session(shown)
    invoke("tokens", "--page")

    def refuse(document, label=None):
        raise reviewlib.GitUnavailable("%s is not in a git repository" % label)

    monkeypatch.setattr(reviewlib, "repo_of", refuse)
    code, out, _ = invoke("tokens", "--page")
    assert code == 0
    assert last_line(out).startswith("page not shown: .compass")
    assert not reviewlib.closed_path(shown["delivered"][0]).exists()
    assert str(shown["root"]) not in out
    assert str(shown["root"]).replace("\\", "/") not in out


def test_with_no_vault_the_reason_says_so(world, tmp_path, monkeypatch):
    import vaultlib

    def none(*args, **kwargs):
        raise FileNotFoundError("none")

    plain_session(world)
    monkeypatch.setattr(vaultlib, "find_vault_root", none)
    code, out, err = invoke("tokens", "--page")
    assert code == 0, err
    assert last_line(out) == "page not shown: no .compass vault"


@pytest.mark.parametrize("extra", [["--json"], ["--list"], ["--save"]])
def test_page_is_refused_with_json_list_and_save(shown, extra):
    plain_session(shown)
    code, out, err = invoke("tokens", "--page", *extra)
    assert code == 1 and out == ""
    assert "usage: compass usage tokens" in err and "--page" in err
    assert shown["delivered"] == []
    assert not (shown["vault"] / "tmp" / "token-readings").exists()


def test_the_usage_text_names_the_option():
    code, out, _ = invoke("tokens", "--help")
    assert code == 0 and "--page" in out


def test_the_group_names_on_the_page_are_the_readings(world):
    plain_session(world)
    _, page, _, _ = write_reading(world, reading_data(world))
    for name in (parts.GROUP_COMPASS, parts.GROUP_AGENTS, parts.GROUP_OTHER):
        assert name.replace("'", "&#x27;") in page
