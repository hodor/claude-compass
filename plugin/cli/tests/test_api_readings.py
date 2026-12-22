"""Tests for the saved reading: the fields that let two readings compare (`METHOD`, `sessions`, a part's `requests`, `by_day`), and
`compassapi.readings` (save, list, load, compare, read again). Every session
file is invented in a temporary folder and Compass home is a temporary folder
too; nothing here opens a window or touches a port."""

import copy
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sessionslib  # noqa: E402
from compassapi import parts, privacy, readings, tokens  # noqa: E402
from test_usage_tokens import (  # noqa: E402,F401
    COMPASS, AGENTS, OTHER, EMAIL, OWN_SKILL, PERSON, RULE_PATH,
    SECRET_PROJECT, SESSION_ID, UNPRICED, api_call, instructions,
    plain_session, private_session, say, shape, snapshot, stamp, typed,
    world, write_lines)


@pytest.fixture(autouse=True)
def compass_home(tmp_path, monkeypatch):
    home = tmp_path / "compass-home"
    monkeypatch.setenv("COMPASS_HOME", str(home))
    return home


def read(world, **kwargs):
    return tokens.read_project(world["project"], **kwargs)


def carry_session(world):
    """Three requests: a typed message from the first request on, a shipped
    rule that enters before the second."""
    write_lines(world["folder"] / "s1.jsonl", [
        typed(50, 90),
        shape("h1", 100),
        api_call("q1", "h1"),
        say("m1", 80, "q1", inp=1_000, out=100, write=5_000),
        instructions((RULE_PATH, 300)),
        api_call("q2", "h1"),
        say("m2", 60, "q2", inp=100, out=100, read=5_000, write=300),
        typed(10, 50),
        api_call("q3", "h1"),
        say("m3", 40, "q3", inp=100, out=100, read=5_400, write=20),
    ])


def on_day(record, days, seconds=0):
    record["timestamp"] = stamp(seconds, days=days)
    return record


def two_day_session(world):
    write_lines(world["folder"] / "s1.jsonl", [
        shape("h1", 100),
        on_day(typed(50), 3, 90),
        api_call("q1", "h1"),
        on_day(say("m1", 80, "q1", inp=1_000, out=100, write=5_000), 3, 80),
        on_day(typed(50), 1, 90),
        api_call("q2", "h1"),
        on_day(say("m2", 60, "q2", inp=100, out=200, read=5_000, write=50),
               1, 60),
        on_day(say("m3", 30, "q2", inp=100, out=200, read=5_050, write=50),
               1, 30),
    ])


# ----- method, sessions, requests per part and by_day

def test_method_is_a_whole_number_and_the_dictionary_carries_it(world):
    plain_session(world)
    assert isinstance(tokens.METHOD, int) and tokens.METHOD >= 1
    assert read(world).as_dict()["method"] == tokens.METHOD


def test_sessions_count_a_session_and_its_subagent_files_once(world):
    write_lines(world["folder"] / "a.jsonl", [
        shape("h1", 10), api_call("q1", "h1"),
        say("a1", 50, "q1", inp=10, out=1)])
    write_lines(world["folder"] / "a" / "subagents" / "agent-x.jsonl", [
        shape("h2", 10), api_call("q2", "h2"),
        say("a2", 40, "q2", inp=10, out=1)])
    write_lines(world["folder"] / "b.jsonl", [
        shape("h3", 10), api_call("q3", "h3"),
        say("b1", 30, "q3", inp=10, out=1)])
    reading = read(world)
    assert reading.sessions == 2
    assert reading.as_dict()["sessions"] == 2


def test_a_part_counts_the_requests_whose_context_carried_it(world):
    carry_session(world)
    rows = {(r["group"], r["part"]): r for r in read(world).as_dict()["by_part"]}
    assert rows[(COMPASS, "rule compass-pipeline")]["requests"] == 2
    assert rows[(OTHER, "your messages")]["requests"] == 3


def test_every_part_row_has_a_request_count_within_the_total(world):
    carry_session(world)
    data = read(world).as_dict()
    for row in data["by_part"]:
        assert 1 <= row["requests"] <= data["totals"]["requests"], row


def test_by_day_sums_to_the_exact_totals_and_cost(world):
    two_day_session(world)
    reading = read(world)
    days = reading.as_dict()["by_day"]
    assert len(days) == 2
    assert [d["day"] for d in days] == sorted(d["day"] for d in days)
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\d", d["day"]) for d in days)
    for kind in ("requests", "input", "output", "cache_read", "cache_write",
                 "cache_write_1h"):
        assert sum(d["totals"][kind] for d in days) == reading.totals[kind]
    assert sum(d["cost_usd"] for d in days) == pytest.approx(reading.cost_usd)


def test_each_days_group_figures_add_up_to_that_days_exact_figures(world):
    two_day_session(world)
    for day in read(world).as_dict()["by_day"]:
        exact = sum(day["totals"][k] for k in (
            "input", "output", "cache_read", "cache_write", "cache_write_1h"))
        assert set(day["groups"]) == {COMPASS, AGENTS, OTHER}
        assert sum(g["tokens"] for g in day["groups"].values()) \
            == pytest.approx(exact)
        assert sum(g["cost_usd"] for g in day["groups"].values()) \
            == pytest.approx(day["cost_usd"])


def test_a_reading_of_no_sessions_has_an_empty_by_day(world):
    assert read(world).as_dict()["by_day"] == []


def test_a_day_is_cut_at_midnight_utc(world):
    midnight = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0)
    before = midnight - timedelta(seconds=30)
    after = midnight + timedelta(seconds=30)
    lines = [shape("h1", 10), api_call("q1", "h1")]
    first = say("m1", 0, "q1", inp=10, out=1)
    first["timestamp"] = before.isoformat().replace("+00:00", "Z")
    second = say("m2", 0, "q1", inp=10, out=1)
    second["requestId"] = "req-m2"
    second["timestamp"] = after.isoformat().replace("+00:00", "Z")
    write_lines(world["folder"] / "s1.jsonl", lines + [first, second])
    days = read(world, days=3).as_dict()["by_day"]
    assert [d["day"] for d in days] == [
        before.date().isoformat(), after.date().isoformat()]
    assert [d["requests"] for d in days] == [1, 1]


# ----- save and load

def project_folder(compass_home, world):
    key = sessionslib.project_key(
        sessionslib.main_checkout(world["project"]))
    return compass_home / "token-readings" / key


def test_a_save_then_a_load_returns_every_value_of_the_reading(world):
    plain_session(world)
    reading = read(world)
    reading_id = readings.save(reading, world["project"], label="first")
    loaded = readings.load(world["project"], reading_id)
    for key, value in reading.as_dict().items():
        assert loaded[key] == json.loads(json.dumps(value)), key
    assert loaded["schema"] == readings.SCHEMA
    assert loaded["label"] == "first"
    assert loaded["scope"] == "project"
    assert loaded["id"] == reading_id
    assert re.fullmatch(r"\d{8}-\d{6}", reading_id)
    assert datetime.fromisoformat(loaded["saved_at"]).tzinfo is not None


def test_a_save_writes_one_file_under_token_readings_and_changes_nothing_else(
        world, compass_home):
    plain_session(world)
    reading = read(world)
    before = snapshot(world["root"])
    reading_id = readings.save(reading, world["project"])
    after = snapshot(world["root"])
    added = set(after) - set(before)
    assert added == {str(project_folder(compass_home, world)
                         / (reading_id + ".json"))}
    assert {p for p in before if before[p] != after[p]} == set()


def test_the_usage_folder_of_compass_home_is_not_touched(world, compass_home):
    plain_session(world)
    (compass_home / "usage").mkdir(parents=True)
    scan = compass_home / "usage" / "scan.json"
    scan.write_text("{}", encoding="utf-8")
    readings.save(read(world), world["project"])
    assert scan.read_text(encoding="utf-8") == "{}"
    assert [p.name for p in (compass_home / "usage").iterdir()] == ["scan.json"]


def test_a_reading_of_all_projects_is_saved_under_the_all_compass_key(
        world, compass_home):
    plain_session(world)
    reading = read(world, all_compass=True)
    reading_id = readings.save(reading, world["project"])
    assert (compass_home / "token-readings" / "all-compass"
            / (reading_id + ".json")).is_file()
    assert readings.load(world["project"], reading_id)["scope"] == "all-compass"


def test_a_save_from_a_linked_worktree_lands_in_the_main_checkouts_folder(
        world, compass_home):
    plain_session(world)
    main = world["root"] / "main-checkout"
    admin = main / ".git" / "worktrees" / "wt"
    admin.mkdir(parents=True)
    (admin / "commondir").write_text("../..", encoding="utf-8")
    linked = world["root"] / "linked-worktree"
    linked.mkdir()
    (linked / ".git").write_text("gitdir: %s" % admin, encoding="utf-8")
    reading = read(world)
    reading_id = readings.save(reading, linked)
    folder = (compass_home / "token-readings"
              / sessionslib.project_key(main))
    assert (folder / (reading_id + ".json")).is_file()
    assert readings.load(main, reading_id)["id"] == reading_id


def test_a_save_from_a_folder_below_the_vault_uses_the_projects_folder(
        world, compass_home):
    plain_session(world)
    inner = world["project"] / "docs" / "deep"
    inner.mkdir(parents=True)
    reading_id = readings.save(read(world), inner)
    assert (project_folder(compass_home, world)
            / (reading_id + ".json")).is_file()


def test_two_saves_in_one_second_get_two_ids(world, monkeypatch):
    plain_session(world)
    fixed = datetime(2026, 12, 21, 10, 15, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(readings, "_utcnow", lambda: fixed)
    reading = read(world)
    ids = [readings.save(reading, world["project"]) for _ in range(3)]
    assert ids == ["20261221-101530", "20261221-101530-2", "20261221-101530-3"]
    assert [row["id"] for row in readings.listing(world["project"])] == ids


def test_latest_names_the_newest_reading(world, monkeypatch):
    plain_session(world)
    reading = read(world)
    for second in (10, 20, 30):
        monkeypatch.setattr(readings, "_utcnow", lambda s=second: datetime(
            2026, 12, 21, 10, 0, s, tzinfo=timezone.utc))
        readings.save(reading, world["project"], label="at %d" % second)
    assert readings.load(world["project"], "latest")["label"] == "at 30"


def test_the_listing_orders_by_save_time_and_names_the_label(world, monkeypatch):
    plain_session(world)
    reading = read(world)
    for second, label in ((30, "late"), (10, "early")):
        monkeypatch.setattr(readings, "_utcnow", lambda s=second: datetime(
            2026, 12, 21, 10, 0, s, tzinfo=timezone.utc))
        readings.save(reading, world["project"], label=label)
    rows = readings.listing(world["project"])
    assert [r["label"] for r in rows] == ["early", "late"]
    assert all(r["damaged"] is False for r in rows)
    assert rows[0]["requests"] == reading.totals["requests"]


def test_a_damaged_file_lists_as_damaged_and_never_stops_the_listing(
        world, compass_home):
    plain_session(world)
    good = readings.save(read(world), world["project"])
    folder = project_folder(compass_home, world)
    (folder / "20200101-000000.json").write_text("{not json", encoding="utf-8")
    (folder / "20200102-000000.json").write_text("[1, 2]", encoding="utf-8")
    (folder / "20200103-000000.json").write_text(
        json.dumps({"schema": 1}), encoding="utf-8")
    rows = {r["id"]: r for r in readings.listing(world["project"])}
    assert rows[good]["damaged"] is False
    for name in ("20200101-000000", "20200102-000000", "20200103-000000"):
        assert rows[name]["damaged"] is True
    with pytest.raises(readings.ReadingError, match="damaged"):
        readings.load(world["project"], "20200101-000000")


def test_a_part_row_or_day_row_missing_a_field_lists_as_damaged(world, compass_home):
    plain_session(world)
    good = readings.save(read(world), world["project"])
    source = project_folder(compass_home, world) / (good + ".json")
    data = json.loads(source.read_text(encoding="utf-8"))
    broken_part = copy.deepcopy(data)
    del broken_part["by_part"][0]["part"]
    broken_day = copy.deepcopy(data)
    del broken_day["by_day"][0]["day"]
    for name, body in (("20200201-000000", broken_part),
                       ("20200202-000000", broken_day)):
        (source.parent / (name + ".json")).write_text(
            json.dumps(body), encoding="utf-8")
    rows = {r["id"]: r for r in readings.listing(world["project"])}
    assert rows["20200201-000000"]["damaged"] is True
    assert rows["20200202-000000"]["damaged"] is True
    assert rows[good]["damaged"] is False


def test_latest_skips_a_damaged_newer_file(world, compass_home):
    plain_session(world)
    good = readings.save(read(world), world["project"])
    (project_folder(compass_home, world) / "29990101-000000.json").write_text(
        "{not json", encoding="utf-8")
    assert readings.load(world["project"], "latest")["id"] == good


def test_a_higher_schema_is_refused_with_its_number(world, compass_home):
    plain_session(world)
    reading_id = readings.save(read(world), world["project"])
    path = project_folder(compass_home, world) / (reading_id + ".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema"] = readings.SCHEMA + 1
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(readings.ReadingError, match="schema %d" % (
            readings.SCHEMA + 1)):
        readings.load(world["project"], reading_id)
    row = next(r for r in readings.listing(world["project"])
               if r["id"] == reading_id)
    assert row["damaged"] is True


def test_a_missing_id_and_an_empty_folder_are_refused_without_echoing_the_id(
        world):
    with pytest.raises(readings.ReadingError) as empty:
        readings.load(world["project"], "latest")
    assert "no saved reading" in str(empty.value)
    with pytest.raises(readings.ReadingError) as missing:
        readings.load(world["project"], "20250101-000000")
    assert "20250101" not in str(missing.value)


@pytest.mark.parametrize("bad", ["../escape", "..\\escape", "a/b", "",
                                 "20261221-101530.json", "x" * 200,
                                 "20261221-1015301"])
def test_an_id_that_is_not_a_reading_id_is_refused(world, bad):
    with pytest.raises(readings.ReadingError) as caught:
        readings.load(world["project"], bad)
    assert bad == "" or bad not in str(caught.value)
    assert "not the id" in str(caught.value)


def test_a_label_of_81_characters_or_a_control_character_is_refused(world):
    plain_session(world)
    reading = read(world)
    with pytest.raises(readings.ReadingError):
        readings.save(reading, world["project"], label="x" * 81)
    with pytest.raises(readings.ReadingError):
        readings.save(reading, world["project"], label="a\nb")
    readings.save(reading, world["project"], label="x" * 80)


def test_the_version_and_commit_come_from_the_vaults_plugin_yaml(world):
    plain_session(world)
    meta = world["project"] / ".compass" / "meta"
    meta.mkdir()
    (meta / "plugin.yaml").write_text(
        "plugin:\n  name: compass\n  version: 0.39.12\n"
        "  commit: c0ce45cae234927327d1fe63fe6b66fd405ed979\n"
        "review_editor: web\n", encoding="utf-8")
    data = readings.snapshot(read(world), world["project"])
    assert data["version"] == "0.39.12"
    assert data["commit"] == "c0ce45cae234927327d1fe63fe6b66fd405ed979"


def test_the_version_and_commit_are_none_without_a_plugin_yaml(world):
    plain_session(world)
    data = readings.snapshot(read(world), world["project"])
    assert data["version"] is None and data["commit"] is None


def test_a_version_with_odd_characters_is_not_saved(world):
    plain_session(world)
    meta = world["project"] / ".compass" / "meta"
    meta.mkdir()
    (meta / "plugin.yaml").write_text(
        "plugin:\n  version: C:\\Users\\x\\v1\n  commit: ok123\n",
        encoding="utf-8")
    data = readings.snapshot(read(world), world["project"])
    assert data["version"] is None and data["commit"] == "ok123"


def test_a_saved_file_holds_no_path_id_email_or_chosen_name(world, compass_home):
    private_session(world)
    reading_id = readings.save(read(world), world["project"], label="mine")
    text = (project_folder(compass_home, world)
            / (reading_id + ".json")).read_text(encoding="utf-8")
    for needle in (PERSON, OWN_SKILL, EMAIL, SESSION_ID, SECRET_PROJECT,
                   "somecorp-invented", str(world["root"]), "\\Users\\",
                   "/home/", ".jsonl"):
        assert needle not in text, needle
    denylist = privacy.Denylist(
        patterns=(re.compile(PERSON), re.compile(OWN_SKILL),
                  re.compile("jordan")), skipped=0)
    assert privacy.scan_text(text, denylist=denylist, own=()) == []
    assert parts.OWN in text


def test_a_saved_file_is_plain_ascii_json(world, compass_home):
    plain_session(world)
    reading_id = readings.save(read(world), world["project"])
    raw = (project_folder(compass_home, world)
           / (reading_id + ".json")).read_bytes()
    assert raw.isascii()
    json.loads(raw)


def test_no_temporary_file_is_left_beside_a_saved_reading(world, compass_home):
    plain_session(world)
    reading_id = readings.save(read(world), world["project"])
    names = [p.name for p in project_folder(compass_home, world).iterdir()]
    assert names == [reading_id + ".json"]


# ----- compare

def snap(world, **kwargs):
    return readings.snapshot(read(world, **kwargs), world["project"])


def scaled(data, factor):
    """The same reading with every count and cost multiplied by `factor`."""
    data = copy.deepcopy(data)

    def times(counts):
        for key in counts:
            counts[key] = counts[key] * factor

    times(data["totals"])
    if data["cost_usd"] is not None:
        data["cost_usd"] *= factor
    for group in data["by_group"].values():
        times(group["tokens"])
        if group["cost_usd"] is not None:
            group["cost_usd"] *= factor
    for row in data["by_part"]:
        times(row["tokens"])
        if row["cost_usd"] is not None:
            row["cost_usd"] *= factor
        row["requests"] *= factor
    for day in data["by_day"]:
        day["requests"] *= factor
        times(day["totals"])
        if day["cost_usd"] is not None:
            day["cost_usd"] *= factor
        for group in day["groups"].values():
            group["tokens"] *= factor
            if group["cost_usd"] is not None:
                group["cost_usd"] *= factor
    return data


def kinds(result):
    return [w["kind"] for w in result["warnings"]]


def test_a_reading_compared_with_itself_shows_zero_change_and_the_overlap_warning(
        world):
    carry_session(world)
    data = snap(world)
    result = readings.compare(data, copy.deepcopy(data))
    assert "overlap" in kinds(result)
    assert "method" not in kinds(result)
    assert result["parts"]
    for row in result["parts"]:
        assert row["status"] == "changed"
        assert row["change"]["tokens_per_1000"] == 0
        assert row["change"]["cost_per_1000"] == 0
    for row in result["groups"].values():
        assert row["old"] == row["new"]


def test_the_overlap_warning_names_the_days_the_periods_share(world):
    carry_session(world)
    data = snap(world)
    result = readings.compare(data, copy.deepcopy(data))
    warning = next(w for w in result["warnings"] if w["kind"] == "overlap")
    assert re.search(r"\d{4}-\d\d-\d\d", warning["text"])


def test_periods_that_do_not_overlap_give_no_overlap_warning(world):
    carry_session(world)
    old = snap(world)
    new = copy.deepcopy(old)
    new["period"] = {"from": "2030-01-01T00:00:00+00:00",
                     "to": "2030-01-08T00:00:00+00:00"}
    assert "overlap" not in kinds(readings.compare(old, new))


def test_periods_that_only_touch_do_not_overlap(world):
    carry_session(world)
    old = snap(world)
    new = copy.deepcopy(old)
    new["period"] = {"from": old["period"]["to"],
                     "to": "2030-01-08T00:00:00+00:00"}
    assert "overlap" not in kinds(readings.compare(old, new))


def test_two_methods_give_the_method_warning(world):
    carry_session(world)
    old = snap(world)
    new = copy.deepcopy(old)
    new["method"] = old["method"] + 1
    result = readings.compare(old, new)
    assert "method" in kinds(result)
    assert result["old"]["method"] == old["method"]
    assert result["new"]["method"] == old["method"] + 1


def test_two_scopes_give_the_scope_warning(world):
    carry_session(world)
    old = snap(world)
    new = copy.deepcopy(old)
    new["scope"] = "all-compass"
    assert "scope" in kinds(readings.compare(old, new))


def test_a_model_with_no_price_gives_a_price_warning_naming_the_model(world):
    carry_session(world)
    old = snap(world)
    new = copy.deepcopy(old)
    new["unpriced_models"] = [UNPRICED]
    result = readings.compare(old, new)
    warning = next(w for w in result["warnings"] if w["kind"] == "price")
    assert UNPRICED in warning["text"]


def test_a_part_in_one_reading_only_shows_as_new_or_gone(world):
    carry_session(world)
    old = snap(world)
    new = copy.deepcopy(old)
    dropped = new["by_part"].pop(0)
    extra = copy.deepcopy(dropped)
    extra["part"] = "a part only the new reading has"
    new["by_part"].append(extra)
    result = readings.compare(old, new)
    status = {(r["group"], r["part"]): r["status"] for r in result["parts"]}
    assert status[(dropped["group"], dropped["part"])] == "gone"
    assert status[(extra["group"], extra["part"])] == "new"
    gone = next(r for r in result["parts"] if r["status"] == "gone")
    assert gone["new"] is None and gone["old"]["tokens_per_1000"] > 0
    assert gone["change"]["tokens_per_1000"] < 0
    added = next(r for r in result["parts"] if r["status"] == "new")
    assert added["old"] is None and added["change"]["tokens_per_1000"] > 0


def test_twice_the_requests_at_the_same_cost_per_request_shows_no_change_per_1000(
        world):
    carry_session(world)
    old = snap(world)
    new = scaled(old, 2)
    result = readings.compare(old, new)
    assert result["new"]["requests"] == 2 * result["old"]["requests"]
    for row in result["parts"]:
        assert row["change"]["tokens_per_1000"] == pytest.approx(0, abs=1e-3)
        assert row["change"]["cost_per_1000"] == pytest.approx(0, abs=1e-6)
        assert row["old"]["carried_percent"] == pytest.approx(
            row["new"]["carried_percent"])
        assert row["old"]["tokens_per_carrying_request"] == pytest.approx(
            row["new"]["tokens_per_carrying_request"])
    for row in result["groups"].values():
        assert row["new"]["tokens_per_1000"] == pytest.approx(
            row["old"]["tokens_per_1000"])
        assert row["new"]["cost_per_1000"] == pytest.approx(
            row["old"]["cost_per_1000"])


def test_per_1000_figures_are_the_part_total_over_requests(world):
    carry_session(world)
    old = snap(world)
    result = readings.compare(old, old)
    for row in result["parts"]:
        source = next(r for r in old["by_part"]
                      if (r["group"], r["part"]) == (row["group"], row["part"]))
        assert row["old"]["tokens_per_1000"] == pytest.approx(
            source["tokens"]["total"] * 1000 / old["totals"]["requests"],
            abs=1e-5)
        assert row["old"]["carried_percent"] == pytest.approx(
            100.0 * source["requests"] / old["totals"]["requests"], abs=1e-5)
        assert row["old"]["tokens_per_carrying_request"] == pytest.approx(
            source["tokens"]["total"] / source["requests"], abs=1e-5)


def test_a_part_that_loaded_less_often_differs_from_a_part_that_got_smaller(world):
    carry_session(world)
    old = snap(world)
    rarer = copy.deepcopy(old)
    smaller = copy.deepcopy(old)
    key = (COMPASS, "rule compass-pipeline")

    def row_of(data):
        return next(r for r in data["by_part"]
                    if (r["group"], r["part"]) == key)

    row_of(rarer)["requests"] = 1
    for kind in row_of(smaller)["tokens"]:
        row_of(smaller)["tokens"][kind] /= 2

    def side(data):
        return next(r for r in readings.compare(old, data)["parts"]
                    if (r["group"], r["part"]) == key)["new"]

    original = next(r for r in readings.compare(old, old)["parts"]
                    if (r["group"], r["part"]) == key)["old"]
    assert side(rarer)["carried_percent"] < original["carried_percent"]
    assert side(rarer)["tokens_per_carrying_request"] \
        > original["tokens_per_carrying_request"]
    assert side(smaller)["carried_percent"] == pytest.approx(
        original["carried_percent"])
    assert side(smaller)["tokens_per_carrying_request"] \
        < original["tokens_per_carrying_request"]


def test_the_parts_are_sorted_by_the_size_of_the_change_in_cost_per_1000(world):
    carry_session(world)
    old = snap(world)
    new = copy.deepcopy(old)
    new["by_part"][-1]["cost_usd"] = (new["by_part"][-1]["cost_usd"] or 0) + 5.0
    new["by_part"][0]["cost_usd"] = (new["by_part"][0]["cost_usd"] or 0) + 1.0
    result = readings.compare(old, new)
    sizes = [abs(r["change"]["cost_per_1000"]) for r in result["parts"]]
    assert sizes == sorted(sizes, reverse=True)
    assert (result["parts"][0]["group"], result["parts"][0]["part"]) == (
        new["by_part"][-1]["group"], new["by_part"][-1]["part"])


def test_the_group_rows_carry_share_and_per_1000_figures(world):
    carry_session(world)
    old = snap(world)
    result = readings.compare(old, scaled(old, 3))
    assert set(result["groups"]) == {COMPASS, AGENTS, OTHER}
    for name, row in result["groups"].items():
        assert row["old"]["cost_share"] == pytest.approx(
            old["by_group"][name]["cost_share"])


def test_the_header_of_each_reading_names_its_id_label_period_and_figures(world):
    carry_session(world)
    reading_id = readings.save(read(world), world["project"], label="base")
    old = readings.load(world["project"], reading_id)
    result = readings.compare(old, copy.deepcopy(old))
    head = result["old"]
    assert head["id"] == reading_id and head["label"] == "base"
    assert head["scope"] == "project" and head["method"] == tokens.METHOD
    assert head["requests"] == old["totals"]["requests"]
    assert head["sessions"] == old["sessions"]
    assert head["totals"] == old["totals"]
    assert head["cost_usd"] == old["cost_usd"]
    assert head["period"] == old["period"]
    assert "version" in head


def test_the_lowest_and_highest_day_of_the_compass_text_share_are_given(world):
    two_day_session(world)
    old = snap(world)
    result = readings.compare(old, old)
    low, high = result["days"]["old"]["low"], result["days"]["old"]["high"]
    assert low["share"] <= high["share"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", low["day"])
    shares = []
    for day in old["by_day"]:
        whole = sum(g["cost_usd"] for g in day["groups"].values())
        shares.append(day["groups"][COMPASS]["cost_usd"] / whole)
    assert low["share"] == pytest.approx(min(shares))
    assert high["share"] == pytest.approx(max(shares))


def test_a_reading_with_no_days_has_no_day_range(world):
    carry_session(world)
    old = snap(world)
    old["by_day"] = []
    assert readings.compare(old, old)["days"]["old"] is None


def test_a_reading_with_no_requests_compares_without_dividing_by_zero(world):
    empty = snap(world)
    assert empty["totals"]["requests"] == 0
    result = readings.compare(empty, empty)
    assert result["old"]["requests"] == 0
    for row in result["groups"].values():
        assert row["old"]["tokens_per_1000"] is None


def test_the_comparison_is_plain_json_and_holds_no_private_text(world, compass_home):
    private_session(world)
    reading_id = readings.save(read(world), world["project"])
    old = readings.load(world["project"], reading_id)
    text = json.dumps(readings.compare(old, copy.deepcopy(old)))
    assert text.isascii()
    for needle in (PERSON, OWN_SKILL, EMAIL, SESSION_ID, str(world["root"])):
        assert needle not in text


# ----- read again

def test_reading_the_old_period_again_gives_the_old_totals_when_files_are_unchanged(
        world):
    plain_session(world)
    reading_id = readings.save(read(world), world["project"])
    old = readings.load(world["project"], reading_id)
    again = readings.fresh(old, world["project"], same_period=True)
    assert again.totals == old["totals"]
    assert again.days == old["days"]
    assert again.as_dict()["period"] == old["period"]


def test_reading_the_old_period_again_leaves_out_requests_made_after_it_ended(world):
    plain_session(world)
    reading_id = readings.save(read(world), world["project"])
    old = readings.load(world["project"], reading_id)
    later = datetime.now(timezone.utc) + timedelta(minutes=5)
    write_lines(world["folder"] / "later.jsonl", [
        shape("h9", 10), api_call("q9", "h9"),
        dict(say("late1", 0, "q9", inp=7, out=3),
             timestamp=later.isoformat().replace("+00:00", "Z"))])
    again = readings.fresh(old, world["project"], same_period=True)
    assert again.totals == old["totals"]
    assert readings.fresh(old, world["project"]).totals["requests"] \
        == old["totals"]["requests"] + 1


def test_a_fresh_reading_without_same_period_ends_now_and_keeps_the_days(world):
    plain_session(world)
    reading_id = readings.save(read(world, days=3), world["project"])
    old = readings.load(world["project"], reading_id)
    new = readings.fresh(old, world["project"])
    assert new.days == 3
    assert new.period_end >= datetime.fromisoformat(old["period"]["to"])


def test_a_fresh_reading_keeps_the_scope_of_the_old_one(world):
    plain_session(world)
    reading_id = readings.save(read(world, all_compass=True), world["project"])
    old = readings.load(world["project"], reading_id)
    assert readings.fresh(old, world["project"]).all_compass is True


def test_the_module_docstring_opens_with_its_one_line_summary():
    assert readings.__doc__.strip().splitlines()[0].startswith("Saved readings")
