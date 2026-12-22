"""Tests for the page of a trial: `compassapi.usagepage.write` given the
comparison of `compassapi.trials.compare`. Every run result is invented and no
trial is kept on disk.

The page is read through this markup: a run's bar is a `<rect>` of class
`with-1`, `with-2` or `without-1`, the chance band one of class `band`,
Compass's change bar one of class `change`, each inside an `<svg>` with a
`viewBox`; a cell is an element of class `cell`; a task's label stands before
its bars and cells.

Adversarial themes: a bar whose length is not its number, a picture that says
the opposite of its verdict, a run that never happened drawn as a failure, a
typed label read as markup, and a page that loads an address or holds more
than the comparison."""

import os
import re
import sys
from html import unescape

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from compassapi import privacy, trials, usagepage  # noqa: E402
from tests.test_api_trials import (  # noqa: E402
    EMAIL, HOME_PATHS, PERSON, START, reading, result)

TITLE = "Your tasks with and without Compass"
FIXED_LINE = ("An identical run twice shows how much a result changes by "
              "chance; a difference inside that is no result.")
NO_RUN_LINE = "no run recorded yet"
TEXT = "invented trial text\n  alpha-task  pass\n"
SLOTS = ("with-1", "with-2", "without-1")
NAMES = ("alpha-task", "bravo-task", "charlie-task", "delta-task",
         "foxtrot-task")
COST_VERDICTS = (trials.TOO_FEW, trials.COSTS_MORE, trials.COSTS_LESS,
                 trials.INSIDE_CHANCE)
TEST_VERDICTS = (trials.TOO_FEW, trials.PASSES_MORE, trials.PASSES_FEWER,
                 trials.NO_RESULT)


# ----- invented comparisons

def run(cost=10.0, total=1000, passed=True, **kwargs):
    return result(cost, total, passed=passed, **kwargs)


def unpriced_run(cost, total):
    """A run whose priced cost is partial: one of its models has no price."""
    return result(read=reading(cost, total, partly_unpriced=True))


def compared(tasks, label="invented label", names=None, rejected=()):
    """The comparison of a trial holding, for each task, the recorded results
    of its first slots; `rejected` names (task, result) pairs."""
    names = names if names is not None else NAMES[:len(tasks)]
    assert len(names) == len(tasks)
    arms = dict(trials.SLOTS)
    return trials.compare({
        "schema": 1, "id": "20261201-120000", "label": label,
        "tasks": [{"label": name, "prompt": "read " + HOME_PATHS[0],
                   "test": "mail " + EMAIL, "start": START} for name in names],
        "started": {}, "open": None,
        "recorded": [
            {"task": number, "slot": slot, "arm": arms[slot], "attempt": 1,
             "result": found}
            for number, results in enumerate(tasks, 1)
            for slot, found in zip(SLOTS, results)],
        "rejected": [
            {"task": number, "slot": "with-1", "arm": "with", "attempt": 1,
             "result": found, "reason": found["arm_check"]}
            for number, found in rejected],
        "left": []})


def full(count=2, **kwargs):
    return compared([[run(10), run(12), run(5)] for _ in range(count)],
                    **kwargs)


def five_tasks(chance, change):
    """Five tasks whose `with-2 / with-1` is `chance` and whose
    `with-1 / without-1` is `change`."""
    return compared([[run(10 * change), run(10 * change * chance), run(10)]
                     for _ in NAMES])


# ----- reading the page

def write(tmp_path, data, text=TEXT):
    vault = tmp_path / "proj" / ".compass"
    vault.mkdir(parents=True, exist_ok=True)
    record, page = usagepage.write(data, vault, text=text)
    return (record.read_text(encoding="utf-8"),
            page.read_text(encoding="utf-8"))


def body(page):
    return re.sub(r"<style>.*?</style>|<title>.*?</title>", "", page,
                  flags=re.S)


def visible(markup):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", markup)).split())


def attributes(tag):
    return dict(re.findall(r'([\w-]+)="([^"]*)"', tag))


def rects(markup, *names):
    """The rects of the classes `names` that have a width, in document order,
    as dicts of `name`, `left`, `right`, `width`, `at` and `view`."""
    found = []
    for svg in re.finditer(r"<svg\b([^>]*)>(.*?)</svg>", markup, re.S):
        view = attributes(svg.group(1)).get("viewBox")
        for rect in re.finditer(r"<rect\b[^>]*>", svg.group(2)):
            given = attributes(rect.group(0))
            for name in set(given.get("class", "").split()) & set(names):
                left, width = float(given.get("x", 0)), float(given["width"])
                if width > 0:
                    found.append({"name": name, "left": left, "width": width,
                                  "right": left + width, "view": view,
                                  "at": svg.start(2) + rect.start()})
    return found


def cells(markup):
    """`(position, attributes, text)` of every element of class `cell`."""
    found = []
    for tag in re.finditer(r"<(span|div|p|li)\b([^>]*)>", markup):
        given = attributes(tag.group(2))
        if "cell" in given.get("class", "").split():
            end = markup.index("</%s>" % tag.group(1), tag.end())
            found.append((tag.start(), given,
                          visible(markup[tag.end():end])))
    return found


def is_coloured(page, given):
    """Whether a cell has a colour of its own, in its style or by a class."""
    if re.search(r"#[0-9a-fA-F]{3}|rgb|hsl", given.get("style", "")):
        return True
    style = re.search(r"<style>(.*?)</style>", page, re.S).group(1)
    return any(
        re.search(r"\.%s\b[^{]*\{[^}]*(background|border|color)"
                  % re.escape(name), style)
        for name in given.get("class", "").split() if name != "cell")


def chunks(page, names):
    """The markup of each task: from its label to the next one, the last up to
    the next section, chance figure or count."""
    text = body(page)
    starts, at = [], 0
    for name in names:
        at = text.index(name, at)
        starts.append(at)
        at += len(name)
    tail = starts[-1]
    ends = [r.start() + tail for r in re.finditer(
        r'<section\b|class="(?:band|change)"|only with', text[tail:])]
    ends = starts[1:] + [min(ends, default=len(text))]
    return [text[start:end] for start, end in zip(starts, ends)]


def outcomes(markup):
    """The pass and fail cells of a task, in order."""
    found = []
    for _, _, text in cells(markup):
        kinds = set(re.findall(r"\b(pass|fail)", text.lower()))
        if len(kinds) == 1:
            found.append(kinds.pop())
    return found


# ----- tests

def test_a_trial_is_detected_and_titled_and_the_others_still_are():
    """Adversarial where: a trial dictionary falls through to `reading`, or the
    test for `kind` moves a reading or a comparison to another kind."""
    found = reading()
    two = {"old": found, "new": found}
    rows = [({"kind": "trial"}, "trial"), (full(), "trial"),
            (found, "reading"), (two, "compare")]
    assert [usagepage.detect_kind(data) for data, _ in rows] == [
        kind for _, kind in rows]
    assert usagepage.get_title(full()) == TITLE


def test_write_names_record_and_page_as_a_trial_and_keeps_an_earlier_one(
        tmp_path):
    """Adversarial where: the trial is filed under the reading's name, a second
    write in the same second replaces the first, or the record drops the text
    it was given."""
    vault = tmp_path / "proj" / ".compass"
    vault.mkdir(parents=True)
    written = [usagepage.write(full(), vault, text=TEXT) for _ in range(3)]
    assert len({page for _, page in written}) == 3
    for record, page in written:
        assert record.parent == page.parent == vault / "tmp" / "token-readings"
        assert record.stem == page.stem
        assert re.match(r"^\d{8}-\d{6}(-\d+)?-trial$", page.stem)
        assert (record.suffix, page.suffix) == (".md", ".html")
        kept = record.read_text(encoding="utf-8")
        assert kept.startswith("# %s\n" % TITLE) and TEXT in kept
        assert "<h1>%s</h1>" % TITLE in page.read_text(encoding="utf-8")


@pytest.mark.parametrize("tasks", [
    pytest.param([[run(), run(), run()]], id="complete"),
    pytest.param([[run()]], id="incomplete"),
    pytest.param([[]], id="no-run")])
def test_a_trial_with_no_text_is_refused_and_writes_nothing(tmp_path, tasks):
    """Adversarial where: the text of another kind is drawn from the trial, or
    the refusal comes after a file is written."""
    vault = tmp_path / "proj" / ".compass"
    vault.mkdir(parents=True)
    with pytest.raises(ValueError):
        usagepage.write(compared(tasks), vault)
    assert list(vault.rglob("*-trial.*")) == []


@pytest.mark.parametrize("data, measure", [
    pytest.param(compared([[run(10, 1000), run(12, 3000), run(5, 8000)],
                           [run(3, 9000), run(9, 4000), run(6, 2000)]]),
                 "cost", id="cost-whose-order-is-not-the-tokens-order"),
    pytest.param(compared([[unpriced_run(10, 1000), unpriced_run(12, 3000),
                            unpriced_run(5, 8000)],
                           [run(3, 9000), run(9, 4000), run(6, 2000)]]),
                 "tokens", id="tokens-while-a-partial-cost-exists"),
    pytest.param(compared([[run(10), run(8), run(4)],
                           [run(2), run(6), run(9)],
                           [run(7), run(3), run(5)]],
                          names=("same", "same", "")),
                 "cost", id="two-tasks-of-one-label-and-one-of-none")])
def test_each_task_has_three_bars_as_long_as_their_measure(
        tmp_path, data, measure):
    """Adversarial where: the bars show cost while the trial is compared by
    tokens (or the reverse), a bar does not start at zero so its length is not
    its value, or tasks are keyed by label and one is lost."""
    assert data["measure"] == measure
    _, page = write(tmp_path, data)
    bars = rects(page, *SLOTS)
    assert [bar["name"] for bar in bars] == list(SLOTS) * data["tasks"]
    key = "tokens" if measure == "tokens" else "cost_usd"
    for number, task in enumerate(data["per_task"]):
        mine = bars[number * 3:number * 3 + 3]
        values = [task["runs"][slot][key] for slot in SLOTS]
        scale = mine[0]["width"] / values[0]
        assert [bar["width"] for bar in mine] == pytest.approx(
            [scale * value for value in values], rel=0.02, abs=0.2)


def test_each_bar_has_the_pass_or_fail_of_its_own_run(tmp_path):
    """Adversarial where: the cell reads the exit code, so a timed-out run that
    exited 0 passes, or the cells of one task or slot go to another."""
    hung = run(tests={"exit": 0, "passed": 3, "failed": 0, "timed_out": True})
    data = compared([
        [run(), run(passed=False), run()],
        [run(passed=False), run(), run(passed=False)],
        [hung, run(), run()]])
    _, page = write(tmp_path, data)
    assert [outcomes(chunk) for chunk in chunks(page, NAMES[:3])] == [
        ["pass", "fail", "pass"], ["fail", "pass", "fail"],
        ["fail", "pass", "pass"]]


@pytest.mark.parametrize("counts", [
    pytest.param((3, 1, 1), id="one-complete-among-incomplete"),
    pytest.param((1, 0), id="a-task-with-no-run"),
    pytest.param((2, 2), id="no-task-complete")])
def test_an_incomplete_task_is_marked_and_draws_only_its_recorded_runs(
        tmp_path, counts):
    """Adversarial where: a run that never happened is drawn as a bar or a
    failure, a complete task is marked, or a figure that is None is printed or
    drawn as a change."""
    data = compared([[run(10), run(12), run(5)][:count] for count in counts])
    _, page = write(tmp_path, data)
    for count, chunk in zip(counts, chunks(page, NAMES[:len(counts)])):
        assert [bar["name"] for bar in rects(chunk, *SLOTS)] == list(
            SLOTS[:count])
        assert outcomes(chunk) == ["pass"] * count
        assert ("not complete" in visible(chunk).lower()) == (count < 3)
    text = visible(body(page))
    assert NO_RUN_LINE not in text
    assert not re.search(r"\b(None|nan)\b", text)
    if 3 not in counts:
        assert rects(page, "change") == []


@pytest.mark.parametrize("data, needed", [
    pytest.param(compared([]), 0, id="no-task"),
    pytest.param(compared([[], []]), 6, id="tasks-and-no-run"),
    pytest.param(compared([[], []], rejected=[
        (1, run(arm_check="no Compass text in a run with Compass"))]), 6,
        id="only-a-rejected-run")])
def test_a_trial_with_no_recorded_run_draws_the_header_and_says_so(
        tmp_path, data, needed):
    """Adversarial where: an empty trial crashes the drawing, a rejected run
    counts as recorded, or bars of nothing are drawn."""
    _, page = write(tmp_path, data)
    text = visible(body(page))
    assert NO_RUN_LINE in text
    assert "invented label" in text
    assert re.search(r"\b0\b[^0-9]{0,20}\bof\b[^0-9]{0,10}\b%d\b" % needed,
                     text)
    assert rects(page, "band", "change", *SLOTS) == []
    assert not re.search(r"\b(None|nan)\b", text)


@pytest.mark.parametrize("data, measure", [
    pytest.param(compared([[run(), run(), run()]] + [[run(), run()]] * 4),
                 "cost", id="cost"),
    pytest.param(compared(
        [[unpriced_run(10, 1000), run(), run()]] + [[run(), run()]] * 4),
        "tokens", id="tokens"),
    pytest.param(compared([[run(), run(), run()]] + [[run(), run()]] * 4,
                          label=None), "cost", id="no-label")])
def test_the_head_says_the_trial_its_size_and_its_measure(
        tmp_path, data, measure):
    """Adversarial where: the runs done are shown as all the runs, a token
    comparison is called a cost, a cost is shown as a charge, or a missing
    label prints as `None`."""
    assert data["measure"] == measure
    assert (data["runs_done"], data["runs_needed"]) == (11, 15)
    _, page = write(tmp_path, data)
    text = visible(body(page))
    head = text[:text.index(data["verdicts"]["cost"])]
    if data["label"]:
        assert data["label"] in head
    assert "None" not in head
    assert re.search(r"\b5 tasks\b|\btasks:? 5\b", head, re.I)
    assert re.search(r"\b11\b[^0-9]{0,20}\bof\b[^0-9]{0,10}\b15\b", head)
    if measure == "cost":
        assert "list price" in head and "not a charge" in head
    else:
        assert "tokens" in head
        assert "list price" not in head and "charge" not in head


@pytest.mark.parametrize("cost, tests", list(zip(COST_VERDICTS,
                                                 TEST_VERDICTS)))
def test_each_verdict_stands_in_a_coloured_cell(tmp_path, cost, tests):
    """Adversarial where: a verdict is missing, is plain text, is worked out
    again by the page, or one verdict's cell serves for both."""
    data = full(5)
    data["verdicts"] = {"cost": cost, "tests": tests}
    _, page = write(tmp_path, data)
    found = cells(body(page))
    for verdict in set(COST_VERDICTS + TEST_VERDICTS):
        holding = [given for _, given, text in found if verdict in text]
        assert len(holding) == (cost, tests).count(verdict), verdict
        assert all(is_coloured(page, given) for given in holding), verdict


@pytest.mark.parametrize("with_only, without_only, flips", [
    pytest.param(17, 23, 31, id="three-different-counts"),
    pytest.param(0, 0, 0, id="all-zero")])
def test_the_three_counts_stand_in_coloured_cells(
        tmp_path, with_only, without_only, flips):
    """Adversarial where: the two one-arm counts are swapped, the flips are
    left out, or a count of 0 is not drawn."""
    data = full(5)
    data["change"].update(with_only=with_only, without_only=without_only)
    data["chance"]["flips"] = flips
    _, page = write(tmp_path, data)
    found = [(given, re.sub(r"with(out)?-\d", "", text))
             for _, given, text in cells(body(page)) if "%" not in text]

    def holding(count):
        return [(given, text) for given, text in found
                if re.search(r"(?<![\d$-])(?<!\d[.,])%d(?![\d-]|[.,]\d)"
                             % count, text)]

    for count in {with_only, without_only, flips}:
        drawn = holding(count)
        assert len(drawn) >= (with_only, without_only, flips).count(count)
        assert all(is_coloured(page, given) for given, _ in drawn), count
    assert any(re.search(r"\bonly with\b", text, re.I)
               for _, text in holding(with_only))
    assert any(re.search(r"\bonly without\b", text, re.I)
               for _, text in holding(without_only))


@pytest.mark.parametrize("chance, change, verdict, leaves", [
    pytest.param(1.5, 1.2, trials.INSIDE_CHANCE, False, id="dearer-inside"),
    pytest.param(1.5, 0.8, trials.INSIDE_CHANCE, False, id="cheaper-inside"),
    pytest.param(1.5, 1.5, trials.INSIDE_CHANCE, False, id="on-the-edge"),
    pytest.param(1.5, 1 / 1.5, trials.INSIDE_CHANCE, False,
                 id="on-the-cheaper-edge"),
    pytest.param(1.5, 2.0, trials.COSTS_MORE, True, id="dearer-outside"),
    pytest.param(1.5, 0.6, trials.COSTS_LESS, True,
                 id="40-percent-less-outside-a-50-percent-chance"),
    pytest.param(0.5, 0.45, trials.COSTS_LESS, True,
                 id="55-percent-less-outside-a-halving"),
    pytest.param(1.0, 1.2, trials.COSTS_MORE, True, id="no-chance-change"),
    pytest.param(1.01, 10.0, trials.COSTS_MORE, True, id="far-outside")])
def test_the_change_bar_leaves_the_chance_band_only_when_the_change_counts(
        tmp_path, chance, change, verdict, leaves):
    """Adversarial where: the band and the bar have scales of their own, or
    are drawn from the percents, where a cheaper change larger than chance
    looks smaller than it, so the picture denies the verdict."""
    data = five_tasks(chance, change)
    assert data["verdicts"]["cost"] == verdict
    _, page = write(tmp_path, data)
    band, bar = rects(page, "band"), rects(page, "change")
    assert len(bar) == 1
    if chance == 1.0 and not band:
        return  # any bar leaves a band of no width
    assert len(band) == 1
    assert bar[0]["view"] == band[0]["view"]
    outside = (bar[0]["left"] < band[0]["left"] - 0.05
               or bar[0]["right"] > band[0]["right"] + 0.05)
    assert outside == leaves, (band[0], bar[0])


def test_a_larger_change_draws_a_longer_bar_against_the_same_chance(tmp_path):
    """Adversarial where: the change bar has a fixed length, or is stretched to
    the band, so its size says nothing."""
    lengths = []
    for change in (1.05, 1.15, 1.3):
        _, page = write(tmp_path / str(change), five_tasks(1.5, change))
        band, bar = rects(page, "band"), rects(page, "change")
        assert len(band) == 1 and len(bar) == 1
        lengths.append(bar[0]["width"] / band[0]["width"])
    assert lengths[0] < lengths[1] < lengths[2], lengths


@pytest.mark.parametrize("data, count", [
    pytest.param(full(5), 1, id="the-standing-warning"),
    pytest.param(compared(
        [[unpriced_run(10, 1000), run(compass_changed=True), run()]],
        rejected=[(1, run(arm_check="no Compass text in a run with Compass")),
                  (1, run(arm_check="no Compass text in a run with Compass"))]),
        4, id="all-four")])
def test_each_warning_and_the_fixed_line_appear(tmp_path, data, count):
    """Adversarial where: only the first warning is drawn, the sentences are
    written by the page whether or not they hold, or the line on chance is
    missing."""
    assert len(data["warnings"]) == count
    _, page = write(tmp_path, data)
    text = visible(body(page))
    for warning in data["warnings"]:
        assert text.count(warning) == 1, warning
        assert text.index(warning) < text.index(FIXED_LINE)
    assert text.count(FIXED_LINE) == 1
    if count == 1:
        assert "rejected" not in text and "updated itself" not in text
        assert "no price" not in text


def test_the_page_reads_from_the_head_down_in_order(tmp_path):
    """Adversarial where: the figures come before the verdicts, or the warnings
    and the line on chance are not at the end."""
    data = compared(
        [[run(10), run(12), run(5)]] * 5,
        rejected=[(1, run(arm_check="no Compass text in a run with Compass"))])
    data["change"].update(with_only=17, without_only=23)
    _, page = write(tmp_path, data)
    text = body(page)
    bars = rects(text, *SLOTS)
    figures = rects(text, "band", "change")
    counts = [at for at, _, said in cells(text) if "only with" in said]
    assert bars and figures and counts
    order = [text.index("invented label"),
             text.index(data["verdicts"]["cost"]),
             text.index(NAMES[0]), bars[0]["at"], bars[-1]["at"],
             min(rect["at"] for rect in figures),
             max(rect["at"] for rect in figures), counts[0],
             text.index(data["warnings"][0][:30]),
             text.index(FIXED_LINE[:30])]
    assert order == sorted(order), order


def test_typed_labels_are_shown_as_text_and_not_read_as_markup(tmp_path):
    """Adversarial where: a trial or task label with markup characters goes
    into the page unescaped and adds a script, a bar or a closing tag."""
    label = '<b>x</b> & "q"'
    names = ('<script>alert(1)</script>', '</svg><rect class="change">')
    data = full(2, label=label, names=names)
    _, page = write(tmp_path, data)
    for typed in (label,) + names:
        assert typed not in page
        assert typed in visible(body(page))
    assert "<script" not in page and "<b>" not in page
    assert len(rects(page, *SLOTS)) == 6


@pytest.mark.parametrize("data", [
    pytest.param(full(5), id="complete"),
    pytest.param(five_tasks(1.01, 10.0), id="far-outside-chance"),
    pytest.param(compared([[unpriced_run(10, 1000), run(5, 90000)]]),
                 id="tokens-and-incomplete"),
    pytest.param(compared([[]]), id="no-run")])
def test_the_page_is_self_contained_bounded_and_private(tmp_path, data):
    """Adversarial where: the page holds a table or an address to load, a bar
    runs past its picture, or a path, prompt or test command reaches the page
    or record from somewhere other than the comparison."""
    record, page = write(tmp_path, data)
    for banned in ("<table", "<script", "@import", "url(", "://"):
        assert banned not in page, banned
    assert not re.search(r"\b(src|href)\s*=", page)
    assert page.lower().startswith("<!doctype html>")
    for bar in rects(page, "band", "change", *SLOTS):
        left, _, width, _ = [float(part) for part in bar["view"].split()]
        assert left - 0.01 <= bar["left"], bar
        assert bar["right"] <= left + width + 0.01, bar
    for text in (record, page):
        for secret in (PERSON, EMAIL, START, *HOME_PATHS, str(tmp_path),
                       str(tmp_path).replace("\\", "/")):
            assert secret not in text, secret
        found = privacy.scan_text(text, denylist=privacy.Denylist(()), own=())
        assert found == [], found
