"""The page of a review, the files beside it and the scripts it shares, asked of
the Python review service and of the Rust one through `servicepair`.

The contract is what `reviewserve.py` answers. Each case below compares whole
answers: the status, every header but the transport's own, and every byte, the
words of a refusal included.

    GET /r/<id>/<i>/<token>               the page (`Handler.serve_page`)
    GET /r/<id>/<i>/<token>/files/<path>  a file beside it (`Handler.serve_file`)
    GET /static/<digest>.<js|css>         a script or a style of the bar

A refusal that the route table makes before a route runs (a foreign Host, a
wrong token) has its status and its JSON form compared, and its words are its own.

Adversarial themes: a tag found inside a comment or a script; a state block made
from a notes file that is half wrong; a stored status shown in place of the
judged one; a refused request that marks the review as seen; a path that leaves
the page's folder after its escapes or its links are resolved; a range off by
one; a tag of a file that loses part of its time; a video kept in memory.
"""

import hashlib
import json
import os
import random
import re
import shutil
import socket
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewfiles  # noqa: E402
import reviewlib  # noqa: E402
from tests.servicepair import compare, open_side, rust_service, token_for  # noqa: E402, F401  (fixtures)
from tests.servicevaults import Reviews, build_worked_vault  # noqa: E402
from tests.test_review_file_route import TYPES, link_folder, unlink_folder  # noqa: E402
from tests.test_review_serve_projects import wait_until  # noqa: E402
from tests.test_service_watch_post import count_resources  # noqa: E402

PLAIN = "<!doctype html><html><head><title>t</title></head><body><p>one</p></body></html>"
STATE = re.compile(r'<script type="application/json" id="compass-notes-state">(.*?)</script>', re.DOTALL)
BASE = f"<script>{reviewfiles.BASE_SCRIPT}</script>"
HOSTILE = "</script><script>alert(1)</script><!-- & \u00e9 \u2028 \U0001f33f"
PICTURE = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
SIZE = len(PICTURE)
NAVIGATE = {"Sec-Fetch-Mode": "navigate"}
MB = 1024 * 1024
VIDEO_MB = 100
GROWTH_KB = 4 * 1024
# Folders of `build_worked_vault` that show a status with each set of members a judged one can have.
WORKED_SEEDS = (0, 18)
JUDGED = {"working", "stopped", "handed_off"}
SOUPS = 100


@pytest.fixture
def reviews(tmp_path):
    return Reviews(tmp_path / "project")


def write_review(reviews, text=PLAIN, number=1, **fields):
    """A review of one page that holds `text`; its id."""
    return reviews.request(number, [reviews.page(f"p{number}.html", text=text)], revisable=True, **fields)


def read_state(answer):
    """The state block of a served page, or None."""
    found = STATE.search(answer.body.decode("utf-8"))
    return json.loads(found.group(1)) if found else None


def find_refusal_fault(answer, status):
    """What is wrong with `answer` as a refusal of the route table."""
    said = json.loads(answer.body) if answer.body[:1] == b"{" else None
    if answer.status != status or not said or not said.get("error"):
        return f"{answer.status} {answer.body[:80]!r}, not {status} with an error in JSON"
    return None


# -- where the page is changed ------------------------------------------------

# Each page is written with {base} where the base script goes in and {tail} where the state and the scripts do.
PLACES = {
    "a head and a body": "<!doctype html><html><head>{base}<title>t</title></head><body>a{tail}</body></html>",
    "tags in capitals, with spaces": "<!DOCTYPE HTML><HTML><HEAD\n>{base}</HEAD><BODY>a{tail}</BODY \t></HTML>",
    "a bracket in an attribute of the head": "<html><head data-x=\"a>b\" data-y='>'>{base}</head><body>{tail}</body>",
    "a head named in a comment": "<!doctype html><!-- <head> --><html>{base}<body>{tail}</body></html>",
    "a header is no head": "<!doctype html><html>{base}<header>h</header><body>{tail}</body></html>",
    "no head": "<!doctype html><html lang=\"en\">{base}<body>{tail}</body></html>",
    "a doctype alone": "<!doctype html>{base}<p>a{tail}</body>",
    "no opener and no body": "{base}<p>a</p>{tail}",
    "an empty file": "{base}{tail}",
    "a body closed in a comment, a script and the text of a form":
        "<html><head>{base}</head><body>a{tail}</body><!-- </body> --><script>'</body>'</script>"
        "<style></body></style><textarea></body></textarea><title></body></title></html>",
    "a body closed twice": "<html><head>{base}</head><body>a</body>b{tail}</body></html>",
    "a comment that never ends": "<html><head>{base}</head><body>a{tail}</body><!-- </body>",
    "a script that never ends": "<html><head>{base}</head><body>a{tail}</body><SCRIPT></body></scripts>",
    "a script with an end tag in capitals": "<html><head>{base}</head><script>1</SCRIPT ><body>{tail}</body>",
    "a tag that only starts like a script": "<html><scripty><head>{base}</head><body>a{tail}</body></html>",
    "a tag that only starts like a title": "<html><titles><head>{base}</head><body>a{tail}</body></html>",
    "a base of its own": "<html><head><base href=\"https://example.invalid/\"></head><body>{tail}</body></html>",
    "a base of its own on two lines": "<html><head><BASE target=\"_top\"\n HREF = x></head><body>{tail}</body></html>",
    "a base with no address": "<html><head>{base}<base target=\"_top\" data-href=\"x\"></head><body>{tail}</body>",
    "a base in a comment": "<html><head>{base}<!-- <base href=\"x\"> --></head><body>{tail}</body></html>",
    "line ends of Windows and a byte order mark": "\ufeff<!doctype html>\r\n<html>\r\n<head>{base}\r\n</head>"
                                                  "<body>\0a\r\n{tail}</body>\r\n</html>\r\n",
    "letters of four bytes before each place":
        "<!doctype html>\U0001f33f\u00e9<head>{base}\U0001f33f<body>\u4e2d{tail}</body>",
    "a page of 3 MB":
        "<html><head>{base}</head><body>" + "<i title='>'>\u00e9 &lt;</i>" * 120_000 + "{tail}</body></html>",
}


@pytest.mark.parametrize("reading", [False, True], ids=["to answer", "to read"])
def test_the_scripts_go_in_at_the_places_the_browser_reads_them(open_side, reviews, reading):  # noqa: F811
    """Adversarial where: a tag inside a comment, a script or an attribute is taken
    for a real one, a page with no such tag gets nothing, a base of the page's own
    is overruled, a place is counted in bytes and used in characters, line ends
    change, or a page to read gets the note layer or a state block."""
    rid = write_review(reviews, read_only=reading)
    side = open_side(reviews.vault.parent)

    def case(side):
        served = {}
        for name, text in PLACES.items():
            side.put(".compass/specs/p1.html", text.replace("{base}", "").replace("{tail}", ""))
            served[name] = side.ask("GET", side.page(rid, 0))
        return served

    faults = []
    for name, answer in compare(side, case).items():
        before, after = PLACES[name].replace("{base}", BASE).split("{tail}")
        body = answer.body.decode("utf-8")
        tail = body[len(before):len(body) - len(after)]
        if not (answer.status == 200 and body.startswith(before) and body.endswith(after)
                and tail.startswith("<script") and tail.endswith("</script>")):
            faults.append(f"{name}: {answer.status}, not in its place: {body[:200]!r}")
        elif bool(STATE.match(tail)) == reading or ("CompassNotes.boot(" in tail) == reading:
            faults.append(f"{name}: the scripts of the other kind of page")
    assert not faults, "\n".join(faults)


def test_bytes_that_are_not_utf_8_become_replacement_characters(open_side, reviews):  # noqa: F811
    """Adversarial where: a page saved in another encoding is refused or cut, one
    broken character becomes another count of replacements, or the hash of the page
    is taken from the text and not from its bytes."""
    broken = [b"\xff", b"\xe9t\xe9", b"\xe2\x82", b"\xf0\x9f\x98", b"\xf0\x9f\x98a", b"\xed\xa0\x80", b"\xc0\xaf",
              b"\xf5\x80\x80\x80", b"\xe2\x82\xac\xac", b"\xc3"]
    data = b"<html><head></head><body>" + b" | ".join(broken) + b"</body></html>" + broken[2]
    rid = write_review(reviews)

    def case(side):
        side.put(".compass/specs/p1.html", data)
        return side.ask("GET", side.page(rid, 0))

    seen = compare(open_side(reviews.vault.parent), case)
    assert seen.status == 200
    assert data.decode("utf-8", "replace").split("</body>")[0].split("<body>")[1] in seen.body.decode("utf-8")
    assert read_state(seen)["page"] == hashlib.sha256(data).hexdigest()


def test_a_page_of_any_markup_is_changed_alike(open_side, reviews):  # noqa: F811
    """Adversarial where: some order of openers, quotes and unclosed elements is
    read in another way by the two services. A differential property: the two
    answers to one drawn page are equal."""
    pieces = ["<head", "<html", "<!doctype html", "<body", "</body", "</head>", "<base ", "href=", " href =\"x\"", ">",
              ">", "/", " ", "\n", "\t", "\"", "'", "<!--", "-->", "--", "<script", "</script", "<style>", "</style >",
              "<title", "</title>", "<textarea>", "</TEXTAREA>", "<HEAD>", "</Body>", "<", "a", "\u00e9", "\U0001f33f",
              "=", "</"]
    seed = int(os.environ.get("COMPASS_PAGE_SEED") or random.SystemRandom().randrange(10 ** 6))
    rng = random.Random(seed)
    pages = ["".join(rng.choice(pieces) for _ in range(rng.randint(1, 40))) for _ in range(SOUPS)]
    pages.append('<head><base href="x"></head>')
    rid = write_review(reviews, read_only=True)

    def case(side):
        served = {}
        for text in pages:
            side.put(".compass/specs/p1.html", text)
            served[text] = side.ask("GET", side.page(rid, 0))
        return served

    print(f"COMPASS_PAGE_SEED={seed}")
    seen = compare(open_side(reviews.vault.parent), case)
    assert {answer.status for answer in seen.values()} == {200}
    assert 0 < sum(BASE.encode() in answer.body for answer in seen.values()) < len(seen)


# -- the state block ----------------------------------------------------------

def build_note(key, *texts):
    return {"id": key, "kind": "comment", "anchor": {"card_id": "c1", "card": "One", "quote": HOSTILE},
            "resolved": False, "deleted": False, "zebra": 1, "apple": {"z": 1e22, "a": 0.1, "n": 10 ** 30},
            "messages": [{"author": "human", "at": f"2026-01-0{n + 1}T10:00:00+00:00", "text": text}
                         for n, text in enumerate(texts)]}


def widget(key, at):
    return {"record": {"type": "slider", "id": key, "value": 2.0}, "at": at}


EMPTY = {"notes": [], "draft": "", "draft_note": None, "drafts": {}, "status": None, "tour": [], "tour_plan": [],
         "answers": {}, "widgets": []}
WHOLE = {
    "notes": [build_note("n2", "words", HOSTILE), build_note("n1", "\ud800 alone")], "draft": f"half {HOSTILE}",
    "draft_note": "n1", "drafts": {"n2": "b", "n1": "a"}, "tour": [{"card_id": "c1", "text": HOSTILE}],
    "tour_plan": [0, 2], "tour_seen": 3,
    "answers": {"q2": {"choice": "yes", "text": ""}, "q1": {"choice": None, "text": "x"}},
    "status": {"state": "done", "text": "Written", "step": None, "of": None, "extra": True},
    "widgets": {"b": widget("b", "2026-01-02"), "a": widget("a", "2026-01-01"), "c": widget("c", "2026-01-02"),
                "d": {"record": {"id": "d"}}}}

CHANGES = {"verdict": "changes", "files": [{"file": "f", "read": True, "index": 0}]}

# name: (the notes file, further files by the end of their name, the members the state block has)
STATES = {
    "no notes file": (None, {}, {"saved": EMPTY, "sends": 0, "seen_round": 0, "document": 0, "answer": "idle",
                                 "answers": 0}),
    "all of it": (WHOLE, {".send.1.json": {"n": 1, "index": 0}, ".send.10.json": {"n": 10, "index": 0},
                          ".send.10.taken": ""},
                  {"sends": 10, "seen_round": 3, "saved": {
                      **{name: WHOLE[name] for name in EMPTY}, "widgets": [
                          {"id": "d"}, *(WHOLE["widgets"][key]["record"] for key in "abc")]}}),
    "members of the wrong kind beside whole ones": (
        {"notes": [build_note("n1", "words"), "no note", None], "draft": 5, "draft_note": ["n1"],
         "drafts": {"n1": "kept", "n2": 7, "n3": None}, "status": "done", "tour": {"a": 1}, "tour_plan": [0, 1],
         "tour_seen": "3", "answers": [], "widgets": {"a": widget("a", 5), "b": "no", "c": {"record": 1}}},
        {}, {"seen_round": 0, "saved": {**EMPTY, "notes": [build_note("n1", "words"), "no note", None],
                                        "drafts": {"n1": "kept"}, "tour_plan": [0, 1],
                                        "widgets": [widget("a", 5)["record"]]}}),
    "drafts and widgets in a list": ({"notes": [], "drafts": ["a"], "widgets": [widget("a", "1")], "status": []}, {},
                                     {"saved": EMPTY}),
    "a plan with a position below 0": ({"notes": [], "tour_plan": [0, -1]}, {}, {"saved": EMPTY}),
    "a plan with a truth for a position": ({"notes": [], "tour_plan": [True]}, {}, {"saved": EMPTY}),
    "a round that is a truth": ({"notes": [], "tour_seen": True}, {}, {"seen_round": 0}),
    "a round seen on another version of the page": ({"notes": [], "tour_seen": 2, "tour_seen_page": "0" * 64}, {},
                                                    {"seen_round": 1}),
    "a round seen on this version": (
        {"notes": [], "tour_seen": 2, "tour_seen_page": hashlib.sha256(PLAIN.encode()).hexdigest()}, {},
        {"seen_round": 2}),
    "no round seen on another version": ({"notes": [], "tour_seen": 0, "tour_seen_page": "0" * 64}, {},
                                         {"seen_round": 0}),
    "a version that is no text": ({"notes": [], "tour_seen": 2, "tour_seen_page": 5}, {}, {"seen_round": 2}),
    "an answer nobody took": (None, {".verdict.0.json": CHANGES},
                              {"answer": "saved_waiting", "answers": 1}),
    "an answer taken": (None, {".verdict.0.json": CHANGES,
                               ".verdict.0.taken": ""}, {"answer": "taken", "answers": 1}),
}


@pytest.mark.parametrize("name", STATES)
def test_the_state_block_holds_what_the_files_of_the_review_say(open_side, reviews, name):  # noqa: F811
    """Adversarial where: one member of the wrong kind drops the whole file or is
    passed on to the page, members lose their order, a number or a lone surrogate
    is written in another form, text ends the script element, sends are counted by
    their files and not by their numbers, or a tour seen on an older page reads as
    seen."""
    notes, files, wanted = STATES[name]
    rid = write_review(reviews)
    if notes is not None:
        reviews.put(f"{rid}.notes.0.json", notes)
    for suffix, body in files.items():
        reviews.put(rid + suffix, {"id": rid, "at": "2026-01-09T10:00:00+00:00", **body} if body else "")
    seen = compare(open_side(reviews.vault.parent), lambda side: side.ask("GET", side.page(rid, 0)))
    assert seen.status == 200
    state = read_state(seen)
    assert {member: state[member] for member in wanted} == wanted
    assert "finished" not in state and b"alert(1)</script>" not in seen.body


def test_no_page_is_made_from_a_notes_file_until_it_is_whole(open_side, reviews):  # noqa: F811
    """Adversarial where: a page made while a program writes the notes file shows
    none of the notes, and its first save would lose them."""
    rid = write_review(reviews)
    whole = json.dumps({"notes": [build_note("n1", "words")]})
    side = open_side(reviews.vault.parent)
    path = reviewlib.review_dir(side.vault) / f"{rid}.notes.0.json"
    path.write_text(whole[:50], encoding="utf-8")
    writer = threading.Timer(0.4, path.write_text, [whole], {"encoding": "utf-8"})
    writer.start()
    answers = [side.ask("GET", side.page(rid, 0))]
    while answers[-1].status == 503 and writer.is_alive():
        answers.append(side.ask("GET", side.page(rid, 0)))
    writer.join()
    answer = answers[-1] if answers[-1].status == 200 else side.ask("GET", side.page(rid, 0))
    assert answer.status == 200 and len(answers) > 1
    assert [note["id"] for note in read_state(answer)["saved"]["notes"]] == ["n1"]


def is_steady(path, now):
    """Whether what the page of the request at `path` says of Compass stays the
    same for 90 s from `now`."""
    request = reviewlib.read_json(path)
    if request is None:
        return True
    first, last = ([reviewlib.judge_status(path, request, moment)[0], reviewlib.has_ended(path, request, moment)]
                   for moment in (now, now + 90))
    return first == last


def list_pages(path):
    """The positions of the pages that the request at `path` lists, or the first
    one when it is not whole."""
    names = reviewlib.request_files(reviewlib.read_json(path) or {"file": ".html"})
    return [index for index, name in enumerate(names) if name.lower().endswith(".html")]


def test_the_pages_of_worked_projects_are_equal(open_side, tmp_path):  # noqa: F811
    """Adversarial where: the stored status is shown and not the judged one, a
    judged status keeps a member of the stored one, a review that is over is
    refused or not marked finished, or a request that is half written or names no
    page is answered in another way. Two services read the same drawn folders."""
    seen = []
    for seed in WORKED_SEEDS:
        vault, now = build_worked_vault(tmp_path / f"seed{seed}", seed)
        pages = [(path.name[: -len(".request.json")], index)
                 for path in sorted(reviewlib.review_dir(vault).glob("*.request.json")) if is_steady(path, now)
                 for index in list_pages(path)]

        def case(side, pages=pages):
            return {f"{rid}/{index}": side.ask("GET", side.page(rid, index)) for rid, index in pages}

        seen += compare(open_side(vault.parent), case).values()
    states = [read_state(answer) for answer in seen if answer.status == 200]
    shown = {state["saved"]["status"]["state"] for state in states
             if state and state["saved"]["status"] and state["saved"]["status"].get("judged")}
    assert JUDGED <= shown, shown
    assert any(state and state.get("finished") is True for state in states)
    assert {200, 404} <= {answer.status for answer in seen}


# -- which page, and what asking for it changes -------------------------------

def test_an_address_that_names_no_page_is_refused(open_side, reviews):  # noqa: F811
    """Adversarial where: a position is read as any number the language takes, a
    record is served as a page, a withdrawn review or one whose file names another
    id still opens, or a file that is gone ends the connection with no answer."""
    record = reviews.vault / "specs" / "a.md"
    record.write_text("# a", encoding="utf-8")
    page = reviews.page("p1.html", text=PLAIN)
    rid = reviews.request(1, ["specs/a.md", page, "specs/gone.html", "specs/UPPER.HTML"], revisable=True)
    reviews.page("UPPER.HTML", text=PLAIN)
    placeless = reviews.request(2, [page], surface="nowhere")
    other = reviews.request(3, [page])
    reviews.put(f"{other}.request.json", {"id": rid, "surface": "web", "file": page})
    torn = reviews.request(4, [page])
    reviews.put(f"{torn}.request.json", '{"id": ')
    rows = {
        # name: (review, position, tail, status)
        "the page": (rid, "1", "", 200),
        "a slash after the token": (rid, "1", "/", 200),
        "a position with zeros before it": (rid, "000001", "", 200),
        "an ending in capitals": (rid, "3", "", 200),
        "a record": (rid, "0", "", 404),
        "a page whose file is gone": (rid, "2", "", 404),
        "a position past the last": (rid, "4", "", 404),
        "a position of seven digits": (rid, "0000001", "", 400),
        "a position that is no number": (rid, "x", "", 400),
        "a position with a sign": (rid, "+1", "", 400),
        "a position with a space": (rid, "%201", "", 400),
        "a position below 0": (rid, "-1", "", 400),
        "a review nobody sent": ("nope", "0", "", 404),
        "a review nobody sent, no number": ("nope", "x", "", 404),
        "the id in other letters": (rid.upper(), "1", "", 404),
        "a surface that is not known": (placeless, "0", "", 404),
        "a request that names another review": (other, "0", "", 404),
        "a request cut in the middle": (torn, "0", "", 409),
    }

    def case(side):
        served = {name: side.ask("GET", side.page(review, position, tail))
                  for name, (review, position, tail, _) in rows.items()}
        assert reviewlib.cancel(side.vault, rid)
        served["a review that was withdrawn"] = side.ask("GET", side.page(rid, 1))
        return served

    seen = compare(open_side(reviews.vault.parent), case)
    wanted = {**{name: row[3] for name, row in rows.items()}, "a review that was withdrawn": 404}
    assert {name: answer.status for name, answer in seen.items()} == wanted


def test_only_the_right_token_and_host_open_a_page_or_its_files(open_side, reviews):  # noqa: F811
    """Adversarial where: a route of the page is entered in the table for anyone, a
    token is compared by its start, or one review's token opens another's."""
    rid = write_review(reviews)
    other = write_review(reviews, number=2)
    (reviews.vault / "specs" / "a.png").write_bytes(PICTURE)
    side = open_side(reviews.vault.parent)
    right = side.token(rid)
    before = side.review_files()
    tokens = {"wrong": "0" * 64, "its last character changed": right[:-1] + ("0" if right[-1] != "0" else "1"),
              "its first half": right[:32], "one more character": right + "0", "another review's": side.token(other),
              "in capitals": right.upper(), "empty": "",
              "the key of the page's channel": token_for(side.secret, "\0".join(["channel", rid, "0"]))}
    faults = []
    for tail in ("", "/files/a.png"):
        for name, token in tokens.items():
            fault = find_refusal_fault(side.ask("GET", side.page(rid, 0, tail, token)), 403)
            faults += [f"{tail or 'page'}, {name}: {fault}"] if fault else []
        for host in ("evil.example", f"127.0.0.1.evil.example:{side.port}", None):
            fault = find_refusal_fault(side.ask("GET", side.page(rid, 0, tail), host=host), 403)
            faults += [f"{tail or 'page'}, host {host}: {fault}"] if fault else []
    assert not faults, "\n".join(faults)
    assert side.review_files() == before, "a refused request changed the review"
    assert [side.ask("GET", side.page(rid, 0, tail)).status for tail in ("", "/files/a.png")] == [200, 200]


def test_a_page_marks_its_review_as_seen_once_and_writes_nothing_else(open_side, reviews):  # noqa: F811
    """Adversarial where: a second load moves the mark's time, a page to read, a
    review that is over or a refused address leaves a mark, or the page file or the
    notes file is written."""
    fresh = write_review(reviews, number=1)
    reviews.put(f"{fresh}.notes.0.json", {"notes": [build_note("n1", "words")]})
    reading = write_review(reviews, number=2, read_only=True)
    closed = write_review(reviews, number=3)
    reviews.put(f"{closed}.closed")
    refused = write_review(reviews, number=4)
    marked = write_review(reviews, number=5)
    old = reviews.put(f"{marked}.seen", "kept")
    os.utime(old, (1_790_000_000, 1_790_000_000))

    def case(side):
        before = side.review_files()
        folder = reviewlib.review_dir(side.vault)
        asked = [side.ask("GET", side.page(rid, 0)) for rid in (fresh, reading, closed, marked)]
        asked.append(side.ask("GET", side.page(refused, 7)))
        after = side.review_files()
        assert {name: after.pop(name) for name in set(after) - set(before)} == {f"{fresh}.seen": b""}
        assert after == before
        times = []
        for _ in range(2):
            times.append([(folder / f"{rid}.seen").stat().st_mtime_ns for rid in (fresh, marked)])
            asked.append(side.ask("GET", side.page(fresh, 0)))
            time.sleep(0.05)
        assert times[0] == times[1] and times[0][1] == 1_790_000_000 * 10 ** 9
        assert (side.vault / "specs" / "p1.html").read_bytes() == PLAIN.encode()
        return asked

    seen = compare(open_side(reviews.vault.parent), case)
    assert [answer.status for answer in seen] == [200, 200, 200, 200, 404, 200, 200]
    assert [bool((read_state(answer) or {}).get("finished")) for answer in seen[:4]] == [False, False, True, False]
    assert read_state(seen[1]) is None


def test_a_later_request_in_other_letter_case_replaces_the_review(open_side, reviews):  # noqa: F811
    """Adversarial where: a later request is looked for by the exact end of its
    name, so on a disk that ignores case the page of a replaced review still takes
    answers."""
    rid = write_review(reviews)
    reviews.answer(rid)
    later = reviews.request(2, [reviews.page("p1.html", text=PLAIN)], revisable=True)
    (reviews.review / f"{later}.request.json").rename(reviews.review / f"{later}.REQUEST.JSON")

    def case(side):
        return side.ask("GET", side.page(rid, 0)), f"{rid}.seen" in side.review_files()

    answer, is_marked = compare(open_side(reviews.vault.parent), case)
    assert answer.status == 200
    if sys.platform == "win32":
        assert read_state(answer).get("finished") is True and not is_marked


# -- the files beside the page ------------------------------------------------

def write_files(side):
    """The files that the addresses below name, beside and above the page."""
    specs = ".compass/specs/"
    for name in ("beside.png", "size 10.png", "acção é.png", "100%.png", "a%20b.png", "a+b.png", "sub/deep/in.png",
                 "UPPER.PNG", ".hidden.png", "NOTE.JSON", "a.txt", "a.html", "a.jpeg", "plain", "a.png.bak", ".env",
                 ".png"):
        side.put(specs + name, PICTURE)
    for extension in TYPES:
        side.put(f"{specs}one.{extension}", b"x")
    side.put(specs + "empty.png", b"")
    side.put(specs + "dir.png/in.txt", b"x")
    side.put(".compass/outside.png", PICTURE)


def test_a_file_beside_the_page_has_its_type_its_tag_and_the_leave_it_needs(open_side, reviews):  # noqa: F811
    """Adversarial where: a type is missing or told by the case of its letters, a
    drawing opened alone runs its script, a font or data the page asks for is kept
    from it, an escape is not decoded or is decoded twice, or the tag loses the part
    of the time below a second."""
    rid = write_review(reviews)
    names = ["beside.png", "beside.png?v=2", "beside%2Epng", "size%2010.png", "ac%C3%A7%C3%A3o%20%C3%A9.png",
             "100%.png", "100%25.png", "a%2520b.png", "a+b.png", "sub/deep/in.png", "UPPER.PNG", ".hidden.png",
             "NOTE.JSON", "empty.png", *(f"one.{extension}" for extension in TYPES)]

    def case(side):
        write_files(side)
        return {name: side.ask("GET", side.page(rid, 0, "/files/" + name)) for name in names}

    seen = compare(open_side(reviews.vault.parent), case)
    assert {name: answer.status for name, answer in seen.items()} == dict.fromkeys(names, 200)
    for extension, kind in TYPES.items():
        headers = seen[f"one.{extension}"].headers
        assert headers["content-type"] == kind
        assert headers.get("access-control-allow-origin") == ("null" if extension in ("json", "woff2") else None)
        assert headers.get("content-security-policy") == ("sandbox" if extension == "svg" else None)
    assert seen["beside.png"].body == PICTURE
    assert seen["beside.png"].headers["cache-control"] == "no-cache"


# name: (file, Range, If-Range, status, first and last byte sent or the size told)
RANGES = {
    "the first bytes": ("beside.png", "bytes=0-3", None, 206, (0, 3)),
    "from a byte on": ("beside.png", "bytes=4-", None, 206, (4, SIZE - 1)),
    "the last bytes": ("beside.png", "bytes=-3", None, 206, (SIZE - 3, SIZE - 1)),
    "one byte": ("beside.png", "bytes=10-10", None, 206, (10, 10)),
    "the last byte": ("beside.png", f"bytes={SIZE - 1}-", None, 206, (SIZE - 1, SIZE - 1)),
    "an end past the file": ("beside.png", f"bytes=5-{SIZE}", None, 206, (5, SIZE - 1)),
    "more last bytes than there are": ("beside.png", f"bytes=-{SIZE + 1}", None, 206, (0, SIZE - 1)),
    "spaces around it": ("beside.png", "  bytes=0-3 ", None, 206, (0, 3)),
    "data for a script": ("NOTE.JSON", "bytes=0-3", None, 206, (0, 3)),
    "a start at the end": ("beside.png", f"bytes={SIZE}-", None, 416, SIZE),
    "no last bytes": ("beside.png", "bytes=-0", None, 416, SIZE),
    "an empty file": ("empty.png", "bytes=0-", None, 416, 0),
    "a start of 18 digits": ("beside.png", "bytes=" + "9" * 18 + "-", None, 416, SIZE),
    "a start of 19 digits": ("beside.png", "bytes=" + "9" * 19 + "-", None, 200, None),
    "two ranges": ("beside.png", "bytes=0-1,4-5", None, 200, None),
    "an end before the start": ("beside.png", "bytes=9-2", None, 200, None),
    "an end before a start past the file": ("beside.png", f"bytes={SIZE + 9}-2", None, 200, None),
    "no number": ("beside.png", "bytes=-", None, 200, None),
    "another unit": ("beside.png", "items=0-1", None, 200, None),
    "the unit in capitals": ("beside.png", "BYTES=0-1", None, 200, None),
    "a space inside": ("beside.png", "bytes= 0-1", None, 200, None),
    "a sign": ("beside.png", "bytes=+0-1", None, 200, None),
    "the tag of this copy": ("beside.png", "bytes=0-3", "{etag}", 206, (0, 3)),
    "the tag of another copy": ("beside.png", "bytes=0-3", '"other"', 200, None),
    "a range past the end of another copy": ("beside.png", f"bytes={SIZE}-", '"other"', 200, None),
}


def test_a_byte_range_is_sent_to_the_byte(open_side, reviews):  # noqa: F811
    """Adversarial where: an end is taken as the byte after it, a count of last
    bytes as a start, an end past the file is not cut, a range nobody can read is an
    error and not the whole file, or a seek after the video was made again joins
    bytes of two copies."""
    rid = write_review(reviews)

    def case(side):
        write_files(side)
        served = {}
        for name, (file, asked, copy, _, _) in RANGES.items():
            path = side.page(rid, 0, "/files/" + file)
            headers = {"Range": asked}
            if copy:
                headers["If-Range"] = copy.format(etag=side.ask("GET", path).headers.get("etag"))
            served[name] = side.ask("GET", path, headers=headers)
        return served

    faults = []
    for name, answer in compare(open_side(reviews.vault.parent), case).items():
        _, _, _, status, part = RANGES[name]
        told = answer.headers.get("content-range")
        wanted = {200: (None, PICTURE), 416: (f"bytes */{part}", b"")}
        if status == 206:
            wanted[206] = (f"bytes {part[0]}-{part[1]}/{SIZE}", PICTURE[part[0]:part[1] + 1])
        if (answer.status, told, answer.body) != (status, *wanted[status]):
            faults.append(f"{name}: {answer.status} {told} {len(answer.body)} bytes, not {status} {wanted[status][0]}")
    assert not faults, "\n".join(faults)


def test_a_file_the_browser_holds_is_not_sent_again_until_it_changes(open_side, reviews):  # noqa: F811
    """Adversarial where: the tag is made of the size alone or of whole seconds, so
    a picture drawn again is never loaded, a list of tags is read as one, or a range
    is answered though the browser holds the file."""
    rid = write_review(reviews)

    def case(side):
        write_files(side)
        address, data = (side.page(rid, 0, "/files/" + name) for name in ("beside.png", "NOTE.JSON"))
        tag = side.ask("GET", address).headers.get("etag")
        held = {"If-None-Match": tag}
        served = {
            "its tag": side.ask("GET", address, headers=held),
            "its tag in a list": side.ask("GET", address, headers={"If-None-Match": f'"a", {tag} ,"b"'}),
            "any": side.ask("GET", address, headers={"If-None-Match": "*"}),
            "its tag and a range": side.ask("GET", address, headers={**held, "Range": "bytes=0-3"}),
            "data for a script": side.ask("GET", data, headers={"If-None-Match": "*"}),
            "a weak tag": side.ask("GET", address, headers={"If-None-Match": f"W/{tag}"}),
            "another tag": side.ask("GET", address, headers={"If-None-Match": '"other"'}),
        }
        side.put(".compass/specs/beside.png", PICTURE[::-1], at=1_790_000_000_123_456_800)
        served["drawn again within a microsecond"] = side.ask("GET", address, headers=held)
        return served

    seen = compare(open_side(reviews.vault.parent), case)
    assert {name: answer.status for name, answer in seen.items()} == {
        "its tag": 304, "its tag in a list": 304, "any": 304, "its tag and a range": 304, "data for a script": 304,
        "a weak tag": 200, "another tag": 200, "drawn again within a microsecond": 200}
    assert seen["its tag"].body == b"" and seen["drawn again within a microsecond"].body == PICTURE[::-1]


def test_no_address_reaches_a_file_that_is_not_the_pages(open_side, reviews):  # noqa: F811
    """Adversarial where: `..` in some escape walks out, an absolute path replaces
    the folder, the name of a stream or a NUL slips past the type, a link is judged
    by its own place, or the list of types is a list of forbidden ones."""
    rid = write_review(reviews)
    refused = [
        "../outside.png", "%2e%2e/outside.png", "%2E%2E%2Foutside.png", "..%2foutside.png", "..%5coutside.png",
        "..\\outside.png", "sub/../../outside.png", "sub/%2e%2e/%2e%2e/outside.png", "%252e%252e/outside.png",
        "sub/../beside.png", "./beside.png", "sub//deep/in.png", "/beside.png", "%5C%5Cserver%5Cshare%5Ca.png",
        "beside.png%00.png", "%00", "beside.png::$DATA", "beside.png%3A%3A%24DATA", "beside.png/", "", "%FF.png",
        "%20beside.png", "NUL.png", "a.txt", "a.html", "a.jpeg", "plain", ".env", ".png",
        "a.png.bak", "dir.png", "sub", "missing.png", "p1.html", "x" * 300 + ".png", "linked/secret.png",
        "%6C%69nked/secret.png", "sub%2Fdeep%2Fin.png", "sub%5Cdeep%5Cin.png"]

    def case(side):
        write_files(side)
        side.put("away/secret.png", PICTURE)
        side.put(".compass/specs/real/in.png", PICTURE)
        links = {side.vault / "specs" / "linked": side.folder / "away",
                 side.vault / "specs" / "inside": side.vault / "specs" / "real"}
        for link, target in links.items():
            link_folder(target, link)
        try:
            outside = (side.vault / "outside.png").resolve().as_posix()
            served = {name: side.ask("GET", side.page(rid, 0, "/files/" + name)) for name in (*refused, *padded)}
            for name, address in (("a whole path", outside), ("a whole path in escapes",
                                                              outside.replace("/", "%2F").replace(":", "%3A"))):
                served[name] = side.ask("GET", side.page(rid, 0, "/files/" + address))
            served["a post"] = side.ask("POST", side.page(rid, 0, "/files/beside.png"), {})
            served["no slash"] = side.ask("GET", side.page(rid, 0, "/files"))
            served["a link that stays inside"] = side.ask("GET", side.page(rid, 0, "/files/inside/in.png"))
        finally:
            for link in links:
                unlink_folder(link)
        return served

    # Windows opens the file itself under these two names, so the two services agree and the status is the system's.
    padded = ("beside.png.", "beside.png%20")
    # The route table answers these two, in its own words.
    apart = ("a post", "no slash")
    seen = compare(open_side(reviews.vault.parent), lambda side: {
        name: answer.status if name in apart else answer for name, answer in case(side).items()})
    inside = seen.pop("a link that stays inside")
    assert {seen.pop(name).status for name in padded} <= {200, 404}
    assert (inside.status, inside.body) == (200, PICTURE)
    wrong = [name for name, answer in seen.items() if (answer if name in apart else answer.status) != 404]
    assert not wrong, wrong


def test_a_page_above_the_review_folder_reads_nothing_of_it(open_side, reviews):  # noqa: F811
    """Adversarial where: a page at the root of the vault reads the secret in
    `serve.json` through the folder rule, by another spelling of the folder too."""
    (reviews.vault / "root.html").write_text(PLAIN, encoding="utf-8")
    rid = reviews.request(1, ["root.html"], revisable=True)
    refused = ["tmp/review/serve.json", f"tmp/review/{rid}.request.json", "tmp/Review/serve.json",
               "tmp/%72eview/serve.json", "linked/serve.json", "tmp/REVIEW/serve.json", "tmp/serve-python.json"]

    def case(side):
        side.put(".compass/tmp/draft.json", "{}")
        side.put(".compass/tmp/serve-python.json", json.dumps({"secret": side.secret}))
        link_folder(reviewlib.review_dir(side.vault), side.vault / "linked")
        try:
            return {name: side.ask("GET", side.page(rid, 0, "/files/" + name)) for name in [*refused, "tmp/draft.json"]}
        finally:
            unlink_folder(side.vault / "linked")

    side = open_side(reviews.vault.parent)
    seen = compare(side, case)
    wanted = {**dict.fromkeys(refused, 404), "tmp/draft.json": 200}
    assert {name: answer.status for name, answer in seen.items()} == wanted
    assert not [name for name, answer in seen.items() if side.secret.encode() in answer.body]


def test_a_page_reads_no_secret_beside_a_review_folder_that_is_a_link(open_side, reviews):  # noqa: F811
    """Adversarial where: the record of the Python service is looked for beside the
    folder that the link of the review folder leads to, while the service writes it
    beside the link, so a page at the root of the vault reads the secret."""
    (reviews.vault / "root.html").write_text(PLAIN, encoding="utf-8")
    rid = reviews.request(1, ["root.html"], revisable=True)

    def case(side):
        review, kept = reviewlib.review_dir(side.vault), side.folder / "kept"
        assert wait_until(lambda: try_rename(review, kept), 5), "the review folder cannot be moved"
        link_folder(kept, review)
        try:
            side.put(".compass/tmp/draft.json", "{}")
            side.put(".compass/tmp/serve-python.json", json.dumps({"secret": side.secret}))
            return {name: side.ask("GET", side.page(rid, 0, "/files/tmp/" + name))
                    for name in ("draft.json", "review/serve.json", "serve-python.json")}
        finally:
            unlink_folder(review)
            kept.rename(review)

    side = open_side(reviews.vault.parent)
    seen = compare(side, case)
    assert not [name for name, answer in seen.items() if side.secret.encode() in answer.body]
    assert {name: answer.status for name, answer in seen.items()} == {
        "draft.json": 200, "review/serve.json": 404, "serve-python.json": 404}


def test_a_page_in_the_compass_home_does_not_read_the_secret_of_the_machine(  # noqa: F811
        open_side, reviews, request, tmp_path, monkeypatch):
    """Adversarial where: the vault of a project is the Compass home, as for one in
    the user's own folder, and a page at its root reads `review-service.json`, whose
    secret opens the page of every project."""
    rid = Reviews.name(1)
    if request.node.callspec.params["open_side"] == "rust":
        home = request.getfixturevalue("rust_service").world.home
    else:
        home = tmp_path / "home"
        home.mkdir()
        (home / "review-service.json").write_text(json.dumps({"secret": "s" * 43}), encoding="utf-8")
    page = home / "vision.html"
    reviews.request(1, [page.as_posix()], revisable=True)
    monkeypatch.setenv("COMPASS_HOME", str(home))
    side = open_side(reviews.vault.parent)
    page.write_text(PLAIN, encoding="utf-8")
    (home / "beside.json").write_text("{}", encoding="utf-8")
    secret = json.loads((home / "review-service.json").read_bytes())["secret"]
    seen = {name: side.ask("GET", side.page(rid, 0, "/files/" + name))
            for name in ("beside.json", "review-service.json")}
    assert not [name for name, answer in seen.items() if secret.encode() in answer.body]
    assert {name: answer.status for name, answer in seen.items()} == {"beside.json": 200, "review-service.json": 404}


def try_rename(path, target):
    try:
        path.rename(target)
    except PermissionError:
        return False
    return True


def test_the_files_route_asks_for_a_page_of_the_review(open_side, reviews):  # noqa: F811
    """Adversarial where: a position is not looked at because the file is found by
    its folder, a review that is over loses its pictures, or a link to a place in the
    page, which the browser asks of `files/`, does not come back to the page or
    comes back for a script too."""
    record = reviews.vault / "specs" / "a.md"
    record.write_text("# a", encoding="utf-8")
    page = reviews.page("p1.html", text=PLAIN)
    rid = reviews.request(1, ["specs/a.md", page], revisable=True)
    closed = write_review(reviews, number=2)
    reviews.put(f"{closed}.closed")
    placeless = reviews.request(3, [page], surface="nowhere")
    rows = {
        # name: (review, position, path, headers, status)
        "the page's": (rid, "1", "beside.png", {}, 200),
        "a position with a zero before it": (rid, "01", "beside.png", {}, 200),
        "a review that is over": (closed, "0", "beside.png", {}, 200),
        "a record": (rid, "0", "beside.png", {}, 404),
        "a position past the last": (rid, "2", "beside.png", {}, 404),
        "a position that is no number": (rid, "x", "beside.png", {}, 400),
        "a review nobody sent": ("nope", "0", "beside.png", {}, 404),
        "a surface that is not known": (placeless, "0", "beside.png", {}, 404),
        "a link to a place in the page": (rid, "01", "", NAVIGATE, 303),
        "a link in a review that is over": (closed, "0", "", NAVIGATE, 303),
        "a link in a review nobody sent": ("nope", "0", "", NAVIGATE, 404),
        "a link in a record": (rid, "0", "", NAVIGATE, 404),
        "a script that asks for the folder": (rid, "1", "", {"Sec-Fetch-Mode": "cors"}, 404),
        "a program that asks for the folder": (rid, "1", "", {}, 404),
        "a navigation to a file": (rid, "1", "beside.png", NAVIGATE, 200),
        "a navigation to a folder": (rid, "1", "sub/", NAVIGATE, 404),
    }

    def case(side):
        write_files(side)
        before = side.review_files()
        served = {name: side.ask("GET", side.page(review, position, "/files/" + path), headers=headers)
                  for name, (review, position, path, headers, _) in rows.items()}
        assert side.review_files() == before, "a file sent changed the review"
        return served

    side = open_side(reviews.vault.parent)
    seen = compare(side, case)
    assert {name: answer.status for name, answer in seen.items()} == {name: row[4] for name, row in rows.items()}
    assert seen["a link to a place in the page"].headers["location"] == side.page(rid, 1)


def test_the_files_of_a_page_are_those_of_the_folder_it_lies_in(open_side, reviews):  # noqa: F811
    """Adversarial where: the folder of a page that is a link is taken to be the
    link's, a page whose file is gone loses its pictures, or a page is placed by
    the letters of its request and not by those of the disk."""
    vault = reviews.vault
    for folder in ("specs", "away"):
        (vault / folder / "deep").mkdir(parents=True)
        (vault / folder / "p.html").write_text(PLAIN, encoding="utf-8")
    try:
        os.symlink(os.path.join("..", "away", "p.html"), vault / "specs" / "link.html")
    except OSError:
        pytest.skip("this account makes no links to files")
    rows = {"specs/p.html": "specs", "specs/link.html": "away", "specs/gone.html": "specs", "none/gone.html": None,
            "specs/deep/../p.html": "specs", "specs/./p.html": "specs", "none/../away/p.html": "away"}
    if sys.platform == "win32":
        rows.update({"SPECS/P.HTML": "specs", "specs/LINK.html": "away", "specs./p.html": "specs"})
    ids = {file: reviews.request(number, [file], revisable=True) for number, file in enumerate(rows, 1)}

    def case(side):
        for folder in ("specs", "away"):
            side.put(f".compass/{folder}/where.json", folder)
        return {file: side.ask("GET", side.page(rid, 0, "/files/where.json")) for file, rid in ids.items()}

    seen = compare(open_side(vault.parent), case)
    if sys.platform != "win32":
        seen.pop("none/../away/p.html")  # the system leaves a folder that is not there in its own way
        rows.pop("none/../away/p.html")
    assert {file: answer.body.decode() if answer.status == 200 else None for file, answer in seen.items()} == rows


@pytest.mark.parametrize("seconds", [0.05, 0.4], ids=["during the wait", "after it"])
def test_a_review_that_ends_while_its_notes_are_awaited_is_shown_as_over(open_side, reviews, seconds):  # noqa: F811
    """Adversarial where: the wait for a notes file that is half written ends with
    the folder as it was before, and the page of a review closed meanwhile takes
    answers nobody reads. While the file cannot be read, the answer is the page
    that loads itself again."""
    rid = write_review(reviews)
    side = open_side(reviews.vault.parent)
    folder = reviewlib.review_dir(side.vault)
    notes = folder / f"{rid}.notes.0.json"
    notes.write_text('{"notes": [', encoding="utf-8")

    def finish():
        (folder / f"{rid}.closed").write_text("", encoding="utf-8")
        notes.write_text('{"notes": []}', encoding="utf-8")

    writer = threading.Timer(seconds, finish)
    writer.start()
    try:
        answer = side.ask("GET", side.page(rid, 0))
        while answer.status == 503 and writer.is_alive():
            assert read_state(answer) is None
            answer = side.ask("GET", side.page(rid, 0))
    finally:
        writer.join()
    if answer.status == 503:
        answer = side.ask("GET", side.page(rid, 0))
    assert answer.status == 200
    assert read_state(answer).get("finished") is True
    assert not (folder / f"{rid}.seen").exists()


# -- large files --------------------------------------------------------------

def make_block(at):
    """The megabyte `at` of the video."""
    return at.to_bytes(4, "big") * (MB // 4)


def test_a_video_read_by_range_is_not_kept_in_memory(open_side, reviews):  # noqa: F811
    """Adversarial where: the range or the whole file is read before it is sent, so
    each viewer of a long video costs its size."""
    rid = write_review(reviews)
    side = open_side(reviews.vault.parent, own_process=True)
    video = side.vault / "specs" / "long.mp4"
    with open(video, "wb") as out:
        for at in range(VIDEO_MB):
            out.write(make_block(at))
    path = side.page(rid, 0, "/files/long.mp4")
    assert side.ask("GET", path, headers={"Range": "bytes=0-9"}).status == 206
    before = count_resources(side.pid)[2]
    parts = [(at * MB, (at + VIDEO_MB // 4) * MB) for at in range(0, VIDEO_MB, VIDEO_MB // 4)]
    socks = []
    try:
        for first, end in parts:
            sock = socket.create_connection(("127.0.0.1", side.port), timeout=20)
            socks.append(sock)
            sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{side.port}\r\nRange: bytes={first}-{end - 1}\r\n\r\n"
                         .encode("ascii"))
        streams = [sock.makefile("rb") for sock in socks]
        for stream, (first, end) in zip(streams, parts):
            assert b" 206 " in stream.readline()
            headers = {}
            while (line := stream.readline().strip()):
                name, _, value = line.decode("latin-1").partition(":")
                headers[name.lower()] = value.strip()
            assert headers["content-range"] == f"bytes {first}-{end - 1}/{VIDEO_MB * MB}"
        grown = []
        for step in range(VIDEO_MB // 4):
            for stream, (first, _) in zip(streams, parts):
                assert stream.read(MB) == make_block(first // MB + step)
            if step % 5 == 0:
                grown.append(count_resources(side.pid)[2] - before)
        assert max(grown) <= GROWTH_KB, f"the process grew by {max(grown)} KB"
    finally:
        for sock in socks:
            sock.close()
        assert wait_until(lambda: try_unlink(video), 5), "the service still holds the video open"


def try_unlink(path):
    try:
        path.unlink()
    except PermissionError:
        return False
    return True


# -- the scripts and styles of the bar ----------------------------------------

def test_a_script_or_style_of_the_bar_is_sent_by_its_name(open_side, reviews):  # noqa: F811
    """Adversarial where: a name that changes with the content is not kept by the
    browser, any file of the asset folder is sent, or the 304 forgets how long the
    file may be kept."""
    rid = write_review(reviews)
    side = open_side(reviews.vault.parent)
    python = side.twin or side
    bar = python.ask("GET", python.bar(rid)).body.decode("utf-8")
    names = sorted(set(re.findall(r"/static/([0-9a-f]{16}\.(?:css|js))", bar)))
    assert {name.rpartition(".")[2] for name in names} == {"css", "js"}
    unknown = ["", "page.js", "words.json", "assets.json", "../assets.json", "%2e%2e/assets.json", "0" * 16 + ".js",
               names[0].upper(), names[0][:16], names[0] + "/", "/" + names[0],
               f"%{ord(names[0][0]):02x}{names[0][1:]}"]

    def case(side):
        served = {}
        for name in names:
            tag = f'"{name[:16]}"'
            for held in (None, tag, "*", f'{tag}, "a"', f"W/{tag}", '"other"'):
                served[f"{name}, held {held}"] = side.ask("GET", f"/static/{name}", headers={"If-None-Match": held})
        served.update({f"unknown {name}": side.ask("GET", f"/static/{name}") for name in unknown})
        return served

    seen = compare(side, case)
    for name in names:
        answer = seen[f"{name}, held None"]
        assert answer.status == 200 and hashlib.sha256(answer.body).hexdigest()[:16] == name[:16]
        assert answer.headers["cache-control"] == "max-age=31536000, immutable"
    assert {answer.status for name, answer in seen.items() if name.startswith("unknown")} == {404}
    assert sorted({answer.status for name, answer in seen.items() if ", held " in name}) == [200, 304]


def test_an_open_bar_loads_the_style_of_the_assets_placed_before(open_side, reviews, request):  # noqa: F811
    """Adversarial where: assets placed while a bar is loading take its style away,
    or every folder ever placed is still sent from. The Python service holds what
    its own bars named; the asset folders are the Rust service's."""
    side = open_side(reviews.vault.parent)
    if side.twin is None:
        pytest.skip("the Python service has no asset folder")
    service = request.getfixturevalue("rust_service").world.home / "service"
    record = service / "assets.json"
    held = record.read_bytes() if record.is_file() else None
    names = [f"{number:016x}.css" for number in range(1, 4)]
    seen = []
    try:
        for number, name in enumerate(names, 1):
            folder = service / "assets" / f"{number:064x}"
            folder.mkdir(parents=True)
            (folder / name).write_text(f"b{{order:{number}}}", encoding="utf-8")
            staged = record.with_suffix(".tmp")
            stamp = {"commit": "a" * 40, "time": number, "edited": ""}
            staged.write_text(json.dumps({"digest": folder.name, "stamp": stamp}), encoding="utf-8")
            os.replace(staged, record)
            seen.append([side.ask("GET", f"/static/{one}").status for one in names])
    finally:
        if held is not None:
            record.write_bytes(held)
            side.ask("GET", "/static/" + names[0])
        for number in range(1, 4):
            shutil.rmtree(service / "assets" / f"{number:064x}", ignore_errors=True)
    assert seen == [[200, 404, 404], [200, 200, 404], [404, 200, 200]]
