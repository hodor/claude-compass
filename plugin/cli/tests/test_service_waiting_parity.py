"""The review service's reading of a review folder against `reviewlib`'s.

`compass-review-service parity waiting <vault>` prints `[{"id", "title"}]`, the
value of `reviewlib.list_waiting_reviews`.

`compass-review-service parity open <vault>` prints `[{"id", "ends"}]`, one
entry in any order for each request file whose review `reviewlib.has_ended`
calls not ended: `id` is the file's name without `.request.json`, and `ends` is
the time `reviewindex.ReviewIndex.ends` holds for it, in seconds since the
epoch, or null when age does not end it.

Every expected value is read from `reviewlib` and `reviewindex` on the same
folder. `COMPASS_PARITY_SEEDS=<n>` compares the random folders of the seeds 0
to n-1 when n is above 40.
"""

import json
import os
import secrets
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import reviewindex
import reviewlib
from tests import servicebin, servicevaults

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SEEDS = 40
BENCH = Path(r"D:\compass\review-machine\projects")
BENCH_PROJECTS = 21
DAY = 24 * 3600
SHOWN = 4


@pytest.fixture(scope="module")
def binary():
    return servicebin.build_host_binary()


def run_parity(binary, what, vault):
    done = subprocess.run(servicebin.build_command(binary) + ["parity", what, str(vault)], capture_output=True,
                          timeout=60, creationflags=NO_WINDOW)
    assert done.returncode == 0, f"parity {what} exited {done.returncode}: {done.stderr.decode('utf-8', 'replace')}"
    return json.loads(done.stdout.decode("utf-8"))


def read_python_open(vault):
    """`{id: end time or None}` of the reviews of `vault` that have not ended."""
    index = reviewindex.ReviewIndex(Path(vault))
    found = {}
    for path in reviewlib.review_dir(vault).glob("*.request.json"):
        if not reviewlib.has_ended(path):
            rid = path.name[: -len(".request.json")]
            found[rid] = index.ends.get(rid)
    assert set(index.ends) <= set(found), "ReviewIndex gives an end time to a review has_ended calls ended"
    return found


def diff_open(binary, vault, want):
    """What `parity open` says differently from `want`, as text; empty when
    nothing differs."""
    listed = run_parity(binary, "open", vault)
    assert all(set(entry) == {"id", "ends"} for entry in listed), f"not [{{id, ends}}]: {ascii(listed[:3])}"
    got = {entry["id"]: entry["ends"] for entry in listed}
    assert len(got) == len(listed), "a review is listed twice"
    wrong = [f"only the service: {rid}" for rid in sorted(got.keys() - want.keys())]
    wrong += [f"only Python: {rid} ends {want[rid]}" for rid in sorted(want.keys() - got.keys())]
    for rid in sorted(got.keys() & want.keys()):
        a, b = got[rid], want[rid]
        if (a is None) != (b is None) or (a is not None and abs(a - b) > 0.001):
            wrong.append(f"{rid} ends: service {a}, Python {b}")
    return "; ".join(wrong[:SHOWN])


def draw_seeds():
    count = max(SEEDS, int(os.environ.get("COMPASS_PARITY_SEEDS") or 0))
    drawn = 1_000_000 + secrets.randbelow(2**31)
    return [*range(count), drawn], drawn


def report(differ, total, drawn):
    rows = "\n".join(f"  seed {seed}: {what}" for seed, what in differ[:SHOWN])
    return (f"{len(differ)} of {total} folders differ (seed drawn this run: {drawn}; "
            f"servicevaults.build_vault(<new folder>, <seed>) writes one again)\n{rows}")


def bench_vaults():
    manifest = BENCH / "manifest.json"
    if not manifest.is_file():
        pytest.skip(f"the bench projects are not on this machine: {manifest} is missing "
                    "(bench/review-machine/make_projects.py writes them)")
    projects = json.loads(manifest.read_text(encoding="utf-8"))["projects"]
    assert len(projects) == BENCH_PROJECTS
    return [Path(project["path"]) / ".compass" for project in projects]


# ----- waiting

def test_waiting_lists_equal_python_on_random_vaults(binary, tmp_path):
    """Adversarial where: a rule of the waiting list (a marker, a part answer,
    a newer request, age, an open question, a title, the order) differs on some
    combination of review files."""
    seeds, drawn = draw_seeds()
    differ, listed, unlisted = [], 0, 0
    for seed in seeds:
        vault = servicevaults.build_vault(tmp_path / f"p{seed}", seed)
        want = reviewlib.list_waiting_reviews(vault)
        got = run_parity(binary, "waiting", vault)
        listed += len(want)
        unlisted += len(list(reviewlib.review_dir(vault).glob("*.request.json"))) - len(want)
        if got != want:
            ids_got, ids_want = [r["id"] for r in got], [r["id"] for r in want]
            differ.append((seed, f"service only {sorted(set(ids_got) - set(ids_want))}, "
                                 f"Python only {sorted(set(ids_want) - set(ids_got))}, "
                                 f"titles or order {ascii([(a, b) for a, b in zip(got, want) if a != b][:2])}"))
    assert listed > len(seeds) and unlisted > len(seeds), "the folders reach too few reviews on one side"
    assert not differ, report(differ, len(seeds), drawn)


def test_waiting_lists_equal_python_on_the_bench_projects(binary):
    """Adversarial where: a folder of hundreds of reviews, written as the bench
    writes them, is read short or in another order."""
    differ, listed = [], 0
    for vault in bench_vaults():
        want = reviewlib.list_waiting_reviews(vault)
        got = run_parity(binary, "waiting", vault)
        listed += len(want)
        if got != want:
            differ.append(f"{vault.parent.name}: service {len(got)}, Python {len(want)}")
    assert listed, "no bench project holds a waiting review"
    assert not differ, differ[:SHOWN]


# A page whose answer id is written `raw`: the review whose notes answer the id Python reads is
# settled, the one whose notes answer the text as written still asks.
PAGE_IDS = {
    "named-entity": "caf&eacute;",
    "named-entity-no-semicolon": "caf&eacute",
    "named-prefix-of-a-longer-word": "&notit;",
    "decimal-no-semicolon": "q&#65",
    "hex-no-semicolon": "q&#x41",
    "windows-1252-number": "&#128;",
    "control-number-removed": "q&#1;",
    "only-a-removed-number": "&#1;",
    "number-zero": "&#0;",
    "surrogate-number": "&#xD800;",
    "number-past-unicode": "&#x110000;",
    "number-past-32-bits": "&#99999999999;",
    "lone-carriage-return": "a\rb",
}


@pytest.mark.parametrize("raw", PAGE_IDS.values(), ids=PAGE_IDS.keys())
def test_waiting_reads_a_page_answer_id_as_python_does(binary, tmp_path, raw):
    """Adversarial where: the id of a question is decoded other than
    `html.unescape` after universal newlines, so a given answer is not found or
    another one is taken for it."""
    reviews = servicevaults.Reviews(tmp_path)
    made = {}
    for number, label in ((1, "settled"), (2, "asking")):
        document = reviews.page(f"{label}.html", ids=(raw,))
        made[label] = rid = reviews.request(number, [document], revisable=True)
        reviews.answer(rid)
    page = (reviews.vault / "specs" / "settled.html").read_text(encoding="utf-8", errors="replace")
    ((decoded, _),) = reviewlib.page_answers(page)
    assert decoded != raw
    reviews.notes(made["settled"], {decoded: {"choice": "yes"}})
    reviews.notes(made["asking"], {raw: {"choice": "yes"}})
    want = reviewlib.list_waiting_reviews(reviews.vault)
    assert [entry["id"] for entry in want] == [made["asking"]]
    assert run_parity(binary, "waiting", reviews.vault) == want


def nest(levels):
    return '"extra": ' + "[" * levels + "]" * levels


# The `request` arguments of a review that waits, written with a value Python's reader takes.
REQUEST_TEXTS = {
    "lone-surrogate-in-the-title": {"title": "Beds \udc80 north"},
    "number-past-a-double": {"raw": '"weight": 1e400'},
    "negative-number-past-a-double": {"raw": '"weight": -1e400'},
    "nesting-129-deep": {"raw": nest(128)},
    "nesting-600-deep": {"raw": nest(599)},
}


@pytest.mark.parametrize("fields", REQUEST_TEXTS.values(), ids=REQUEST_TEXTS.keys())
def test_waiting_takes_a_request_python_reads(binary, tmp_path, fields):
    """Adversarial where: a stricter JSON reader drops a whole review, or
    changes its title, over one value Python accepts."""
    reviews = servicevaults.Reviews(tmp_path)
    reviews.request(1, [reviews.page("plain.html")])
    probe = reviews.request(2, [reviews.page("probe.html")], **fields)
    want = reviewlib.list_waiting_reviews(reviews.vault)
    assert probe in [entry["id"] for entry in want]
    assert run_parity(binary, "waiting", reviews.vault) == want


def answer_minus_zero_index(reviews):
    """Two part answers cover both documents, one naming its document `-0`."""
    documents = [reviews.page("one.md", text="# one\n"), reviews.page("two.md", text="# two\n")]
    rid = reviews.request(2, documents)
    reviews.put(f"{rid}.verdict.0.json", f'{{"id": "{rid}", "verdict": "approved", '
                                         f'"files": [{{"file": "f", "read": true, "index": -0}}]}}')
    reviews.answer(rid, "verdict.1", index=1)
    return rid


def answer_with_send(number, index):
    def build(reviews):
        """An aged answer with a question open, and a send nobody took."""
        rid = reviews.request(2, [reviews.page("sent.html")], revisable=True)
        reviews.answer(rid, at="2020-01-01T00:00:00+00:00")
        reviews.put(f"{rid}.send.1.json", f'{{"n": {number}, "index": {index}}}')
        return rid
    return build


# `(build, whether the review it writes waits)`.
MINUS_ZERO = {
    "part-answer-index": (answer_minus_zero_index, False),
    "send-index": (answer_with_send("1", "-0"), True),
    "send-number": (answer_with_send("-0", "0"), True),
}


@pytest.mark.parametrize("build, waits", MINUS_ZERO.values(), ids=MINUS_ZERO.keys())
def test_waiting_takes_minus_zero_as_the_integer_zero(binary, tmp_path, build, waits):
    """Adversarial where: `-0` is read as a float, so the part answer or the
    send that carries it does not count."""
    reviews = servicevaults.Reviews(tmp_path)
    control = reviews.request(1, [reviews.page("plain.html")])
    probe = build(reviews)
    want = reviewlib.list_waiting_reviews(reviews.vault)
    assert [entry["id"] for entry in want] == ([probe, control] if waits else [control])
    assert run_parity(binary, "waiting", reviews.vault) == want


# An `at` of 2020 on an answer whose file is new: read, the answer has aged; not read, the file's
# own time keeps the review open.
OLD_TIMES = {
    # A point with no digits after the seconds, a fraction of an hour and a colon before the
    # fraction are left out: Python versions read them differently.
    "week-date": "2020-W01-3T00:00:00+00:00",
    "week-date-basic": "2020W013T000000+00:00",
    "week-without-a-day": "2020-W01T00:00:00+00:00",
    "space-before-the-offset": "2020-01-01T00:00:00 +00:00",
    "space-before-z": "2020-01-01T00:00:00 Z",
    "two-spaces-before-the-offset": "2020-01-01T00:00:00  +00:00",
    "offset-minutes-past-59": "2020-01-01T00:00:00+05:99",
    "fraction-on-the-offset": "2020-01-01T00:00:00+00:00:00.5",
}


@pytest.mark.parametrize("at", OLD_TIMES.values(), ids=OLD_TIMES.keys())
def test_waiting_reads_an_answer_time_as_python_does(binary, tmp_path, at):
    """Adversarial where: a time `datetime.fromisoformat` reads is refused, or
    one it refuses is read, so the review ages on the wrong clock."""
    reviews = servicevaults.Reviews(tmp_path)
    control = reviews.request(1, [reviews.page("plain.html")])
    probe = reviews.request(2, [reviews.page("aged.html")], revisable=True)
    reviews.answer(probe, at=at)
    want = reviewlib.list_waiting_reviews(reviews.vault)
    assert control in [entry["id"] for entry in want]
    assert run_parity(binary, "waiting", reviews.vault) == want


# ----- open

def test_open_reviews_equal_python_on_random_vaults(binary, tmp_path):
    """Adversarial where: the end of a review (marker, answer, age, untaken
    work, a newer request) or its end time differs on some combination of
    review files."""
    seeds, drawn = draw_seeds()
    differ, timed, ended = [], 0, 0
    for seed in seeds:
        vault = servicevaults.build_vault(tmp_path / f"p{seed}", seed)
        want = read_python_open(vault)
        timed += sum(value is not None for value in want.values())
        ended += len(list(reviewlib.review_dir(vault).glob("*.request.json"))) - len(want)
        wrong = diff_open(binary, vault, want)
        if wrong:
            differ.append((seed, wrong))
    assert timed and ended, f"the folders reach {timed} reviews with an end time and {ended} ended ones"
    assert not differ, report(differ, len(seeds), drawn)


def test_open_reviews_equal_python_on_the_bench_projects(binary):
    """Adversarial where: the reviews of a large folder that have not ended are
    listed short, or with other end times."""
    differ = []
    for vault in bench_vaults():
        wrong = diff_open(binary, vault, read_python_open(vault))
        if wrong:
            differ.append(f"{vault.parent.name}: {wrong}")
    assert not differ, differ[:SHOWN]


def format_time(seconds_ago, form="%Y-%m-%dT%H:%M:%S.%f+00:00"):
    moment = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
    year, week, day = moment.isocalendar()
    return moment.strftime(form.replace("{week}", f"{year}-W{week:02d}-{day}"))


def answered(at_seconds_ago=None, taken=True, revisable=True, form=None, written_ago=None):
    def build(reviews):
        rid = reviews.request(2, [reviews.page("probe.md", text="# probe\n")], revisable=revisable)
        at = None
        if at_seconds_ago is not None:
            at = format_time(at_seconds_ago, form) if form else format_time(at_seconds_ago)
        written = None if written_ago is None else time.time() - written_ago
        reviews.answer(rid, at=at, taken=taken, written=written)
        return rid
    return build


def unanswered(*markers, half=False):
    def build(reviews):
        rid = reviews.request(2, [reviews.page("probe.md", text="# probe\n")])
        if half:
            path = reviews.review / f"{rid}.request.json"
            path.write_text(path.read_text(encoding="utf-8")[:25], encoding="utf-8")
        for marker in markers:
            reviews.put(f"{rid}.{marker}")
        return rid
    return build


def aged_with_untaken_send(reviews):
    rid = answered(3 * DAY)(reviews)
    reviews.put(f"{rid}.send.1.json", {"n": 1, "index": 0})
    return rid


def revised(reviews):
    rid = answered(30 * 3600)(reviews)
    reviews.answer(rid, "revision.0.1", index=0, at=format_time(3600))
    return rid


def part_answered(reviews):
    documents = [reviews.page("one.md", text="# one\n"), reviews.page("two.md", text="# two\n")]
    rid = reviews.request(2, documents, revisable=True)
    reviews.answer(rid, "verdict.0", index=0, at=format_time(3600))
    return rid


def read_only(sent_ago):
    def build(reviews):
        return reviews.request(2, [reviews.page("read.html")], read_only=True, sent=time.time() - sent_ago)
    return build


def replaced(reviews):
    rid = answered(3600)(reviews)
    reviews.request(3, ["specs/probe.md"])
    return rid


# `(build, what Python says of the review it writes)`: "ended", "open" with no end time, or
# "timed", open until a time.
STATES = {
    "unanswered": (unanswered(), "open"),
    "seen": (unanswered("seen"), "open"),
    "half-written-request": (unanswered(half=True), "open"),
    "half-written-request-closed": (unanswered("closed", half=True), "ended"),
    "closed-marker": (unanswered("closed"), "ended"),
    "answered-not-revisable": (answered(60, revisable=False), "ended"),
    "answered-an-hour-ago": (answered(3600), "timed"),
    "five-minutes-before-a-day": (answered(DAY - 300), "timed"),
    "a-minute-past-a-day": (answered(DAY + 60), "ended"),
    "aged-answer-nobody-took": (answered(3 * DAY, taken=False), "open"),
    "new-answer-nobody-took": (answered(3600, taken=False), "open"),
    "aged-with-a-send-nobody-took": (aged_with_untaken_send, "open"),
    "no-time-in-the-answer": (answered(written_ago=7200), "timed"),
    "week-date": (answered(3600, form="{week}T%H:%M:%S+00:00"), "timed"),
    "space-before-the-offset": (answered(3600, form="%Y-%m-%dT%H:%M:%S +00:00"), "timed"),
    "a-revision-restarts-the-day": (revised, "timed"),
    "part-answered": (part_answered, "open"),
    "page-to-read": (read_only(3600), "timed"),
    "page-to-read-past-a-day": (read_only(DAY + 60), "ended"),
    "replaced-by-a-newer-request": (replaced, "ended"),
}


@pytest.mark.parametrize("build, state", STATES.values(), ids=STATES.keys())
def test_open_review_and_end_time_by_state(binary, tmp_path, build, state):
    """Adversarial where: one way a review ends, stays open or gets its end
    time is missed, or the end counts from the wrong moment."""
    reviews = servicevaults.Reviews(tmp_path)
    control = reviews.request(1, [reviews.page("control.md", text="# control\n")])
    probe = build(reviews)
    want = read_python_open(reviews.vault)
    assert control in want
    found = "ended" if probe not in want else "open" if want[probe] is None else "timed"
    assert found == state
    wrong = diff_open(binary, reviews.vault, want)
    assert not wrong, wrong
