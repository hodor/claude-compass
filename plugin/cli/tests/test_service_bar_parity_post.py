"""The bar, `?go=` and `/waiting` of the two review services while the files of
a project change under them: a review closed or taken over while its bar is open,
a file written again with the same size and time, names and folders in other
scripts, and who may read the list.

Adversarial themes: two ways to one review that disagree about it; a request
that takes a change for itself and hides it from the next one; a name that is
cut, folded or read as markup.
"""

import contextlib
import ctypes
import http.client
import json
import os
import time

import pytest

from tests.servicepair import compare, open_side, rust_service  # noqa: F401
from tests.servicevaults import Reviews, format_utc
from tests.test_service_bar_parity import (  # noqa: F401
    NAVIGATION,
    OWN_WORDS,
    QUESTION,
    REVIEW,
    compare_bars,
    read_bar,
    read_every_review_first,
    read_state_line,
    read_waiting,
)


def look(side, own):
    """The bar of the review `own`."""
    return side.ask("GET", side.bar(own))


@contextlib.contextmanager
def keep_open(side, own):
    """The bar of `own` as a browser shows it: its live request is held, for
    which each service watches the review folder."""
    connection = http.client.HTTPConnection("127.0.0.1", side.port, timeout=20)
    try:
        connection.request("GET", side.bar(own, "/live?page=abcdefgh12345678"))
        time.sleep(SETTLE_SECONDS)
        look(side, own)
        yield
    finally:
        connection.close()


def go(side, own, target):
    """The address that the bar of `own` sends a browser to for `target`."""
    return side.ask("GET", side.bar(own, f"?go={target}"), headers=NAVIGATION).headers.get("location")


def list_rest(side, own):
    """The whole waiting list as the bar of `own` asks for it."""
    return json.loads(side.ask("GET", side.bar(own, "/waiting?after=0")).body)


def write_answered(folder, count):
    """The ids of `count` answered reviews that wait, each with a question open
    on a page of its own in one folder, and of one more that has no answer."""
    reviews = Reviews(folder)
    asked = [reviews.request(n, [reviews.page(f"p{n}.html")], revisable=True) for n in range(1, count + 1)]
    for rid in asked:
        reviews.answer(rid, at=format_utc(time.time() - 60))
    return asked, reviews.request(count + 1, ["specs/plain.md"])


# How long the notice of a written file may take to reach a service.
SETTLE_SECONDS = 1


# -- one change and the requests after it -------------------------------------

ORDERS = {"go, then bar": "gb", "bar, then go": "bg", "list, then go, then bar": "lgb", "go twice, then list": "ggl"}


@pytest.mark.parametrize("order", ORDERS.values(), ids=ORDERS.keys())
def test_no_request_hides_a_change_from_the_next(open_side, tmp_path, order):  # noqa: F811
    """Adversarial where: the first request after a change takes the notice of it,
    and the next one shows the review as it was. The answer is written again with
    the size and the time it had, so the notice alone tells of it; the time it
    names says whether its review is over."""
    reviews = Reviews(tmp_path / "project")
    own = reviews.request(1, ["specs/a.md"])
    other = reviews.request(2, [reviews.page("b.html")], revisable=True)
    reviews.put(f"{other}.verdict.taken")
    times = {"new": format_utc(int(time.time()) - 60), "old": "2020-01-01T00:00:00+00:00"}
    assert len(times["new"]) == len(times["old"])

    def case(side):
        seen = []
        ask = {"g": lambda: go(side, own, other) == side.bar(other), "l": lambda: list_rest(side, own)["count"] == 1,
               "b": lambda: read_waiting(read_bar(look(side, own)))[0] == 1}
        with keep_open(side, own):
            for age in ("new", "old", "new"):
                body = {"id": other, "verdict": "approved", "at": times[age]}
                side.put(f"{REVIEW}/{other}.verdict.json", json.dumps(body))
                time.sleep(SETTLE_SECONDS)
                seen.append([ask[step]() for step in order])
        return seen

    seen = compare(open_side(tmp_path / "project"), case)
    assert seen == [[waits] * len(order) for waits in (True, False, True)]


def test_a_review_that_ends_under_its_open_bar(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a bar, a link and the list say different things of one
    review as it is closed, opened again, asked to change and taken over by two
    later requests that write its document in other ways."""
    reviews = Reviews(tmp_path / "project")
    page = reviews.page("Garden.html", ids=())
    own, other = reviews.request(1, [page], revisable=True), reviews.request(2, ["specs/b.md"])

    def case(side):
        seen = []

        def step(name):
            time.sleep(0.05)
            bar = look(side, own)
            seen.append((name, bar, go(side, other, own) == side.bar(own), go(side, own, Reviews.name(8))
                         == side.bar(Reviews.name(8)), go(side, own, Reviews.name(9)) == side.bar(Reviews.name(9)),
                         list_rest(side, other), list_rest(side, own)["count"]))

        def ask(number, file):
            body = {"id": Reviews.name(number), "surface": "web", "file": file, "title": f"Later {number}"}
            side.put(f"{REVIEW}/{Reviews.name(number)}.request.json", json.dumps(body))

        step("open")
        side.put(f"{REVIEW}/{own}.closed", "")
        step("closed")
        (side.vault / "tmp" / "review" / f"{own}.closed").unlink()
        step("open again")
        side.put(f"{REVIEW}/{own}.verdict.json",
                 json.dumps({"id": own, "verdict": "changes", "files": [], "at": now}))
        side.put(f"{REVIEW}/{own}.verdict.taken", "")
        step("asked to change")
        ask(8, "specs/x/../GARDEN.html" if os.name == "nt" else page)
        step("taken over")
        ask(9, page)
        step("taken over twice")
        side.put(f"{REVIEW}/{Reviews.name(9)}.closed", "")
        step("the last one closed")
        (side.vault / "tmp" / "review" / f"{Reviews.name(9)}.request.json").unlink()
        step("the last one withdrawn")
        return [{"step": name, "bar": bar, "rest": rest} for name, bar, *rest in seen]

    now = format_utc(time.time() - 60)
    seen = compare_bars(open_side(tmp_path / "project"), case)
    found = {row["step"]: (read_state_line(read_bar(row["bar"]))[0], *row["rest"][:3]) for row in seen}
    assert found["open"] == found["open again"] == ("open", True, False, False)
    assert found["closed"] == ("closed", False, False, False)
    assert found["taken over"] == ("ready", False, True, False)
    assert found["taken over twice"] == ("ready", False, True, True)
    # A closed later request is the next version all the same.
    assert found["the last one closed"] == ("ready", False, True, True)
    assert found["the last one withdrawn"] == ("ready", False, True, False)


def test_a_later_request_that_lists_another_document_gives_the_first_one_back(open_side, tmp_path):  # noqa: F811
    """Adversarial where: only the documents a request lists now are looked at
    when it is written again, so the review of the one it let go stays off the
    list."""
    asked, own = write_answered(tmp_path / "project", 2)
    later = Reviews.name(8)

    def case(side):
        seen = [list_rest(side, own)]
        for number in (1, 2):
            body = {"id": later, "surface": "web", "file": f"specs/p{number}.html", "title": "x" * number}
            side.put(f"{REVIEW}/{later}.request.json", json.dumps(body))
            look(side, own)
            seen.append(list_rest(side, own))
        return seen

    seen = compare(open_side(tmp_path / "project"), case)
    listed = [{rid for rid, _ in rest["items"]} for rest in seen]
    assert listed == [set(asked), {asked[1], later}, {asked[0], later}]


@contextlib.contextmanager
def keep_from_readers(path):
    """The file `path` as another process holds it that lets nobody read it."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateFileW.restype = ctypes.c_void_p
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    assert handle != ctypes.c_void_p(-1).value
    try:
        yield
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


@pytest.mark.skipif(os.name != "nt", reason="a file is kept from its readers on Windows alone")
def test_an_answer_that_was_held_is_read_once_it_is_let_go(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a file that could not be read counts as looked at, so
    the review keeps the state from before it, though nothing changes again."""
    (rid,), own = write_answered(tmp_path / "project", 1)

    def case(side):
        counts = [list_rest(side, own)["count"]]
        notes = side.put(f"{REVIEW}/{rid}.notes.0.json", json.dumps({"answers": {"q1": {"choice": "yes"}}}))
        with keep_from_readers(notes):
            counts.append(read_waiting(read_bar(look(side, own)))[0])
        return counts + [read_waiting(read_bar(look(side, own)))[0], list_rest(side, own)["count"]]

    assert compare(open_side(tmp_path / "project"), case) == [1, 1, 0, 0]


def test_a_request_that_names_another_review_is_not_listed(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a copy of a request under another file name puts its
    review on the list a second time, or one that has no bar to open."""
    reviews = Reviews(tmp_path / "project")
    first = reviews.request(1, ["specs/a.md"])
    reviews.request(2, ["specs/b.md"], id=first)
    reviews.request(3, ["specs/c.md"], id="elsewhere")
    seen = compare(open_side(tmp_path / "project"), lambda side: list_rest(side, "nobody"))
    assert seen == {"items": [[first, "Review 1"]], "count": 1}


# -- names --------------------------------------------------------------------

FOLDERS = ["\u5ead & <b>'x' \U0001f33f", "\u0645\u0634\u0631\u0648\u0639 \u05d2\u05df", "e\u0301 \u00e9 \u0130\u1e9e",
           "%7Bask%7D {ask} {&open}"]
TITLES = ["{ask} {project} {&open} {waits}", "\u202eabc\u202c \u05d2\u05df \u0645\u0634", "\u5ead\u5712" * 400,
          "\x00\x01\x1f\x85\xa0\u200b", "&amp;lt; &#0; &nbsp",
          "</title></h1><script>", "a\u0301" * 150 + "\U0001f469\u200d\U0001f33e", "'\"`=/\\"]


@pytest.mark.parametrize("folder", FOLDERS, ids=["markup", "right-to-left", "accents", "templates"])
def test_names_in_any_script_are_written_as_python_writes_them(open_side, tmp_path, folder):  # noqa: F811
    """Adversarial where: a title, a document or a project folder that holds a
    name of the bar's own template, a mark of direction or an accent of its own
    is replaced, joined or cut otherwise."""
    folder = folder.replace("<", "(").replace(">", ")") if os.name == "nt" else folder
    reviews = Reviews(tmp_path / folder)
    rids = [reviews.request(n, [reviews.page(f"{n} {{ask}} \u5ead.md", text=f"# {title}\n"),
                                reviews.page(f"{n} e\u0301.html", text=f"<title>{title}</title>{QUESTION}")],
                            title=title, sent=1_790_000_000 + n) for n, title in enumerate(TITLES, 1)]
    seen = compare_bars(open_side(tmp_path / folder), lambda side: {rid: look(side, rid) for rid in rids})
    assert {answer.status for answer in seen.values()} == {200}
    assert "<script>" not in read_waiting(read_bar(seen[rids[0]]))[2][1]


def test_a_list_of_no_and_of_one_review(open_side, tmp_path):  # noqa: F811
    """Adversarial where: an empty list is refused or counted as one, or a bar
    counts itself in the list it shows."""
    reviews = Reviews(tmp_path / "project")
    own = reviews.request(1, ["specs/a.md"])

    def case(side):
        alone = [look(side, own), list_rest(side, own), list_rest(side, "nobody")]
        side.put(f"{REVIEW}/{own}.closed", "")
        return alone + [look(side, own), list_rest(side, own), list_rest(side, "nobody")]

    seen = compare_bars(open_side(tmp_path / "project"), case)
    assert seen[1:3] == [{"items": [], "count": 0}, {"items": [[own, "Review 1"]], "count": 1}]
    assert seen[4] == seen[5] == {"items": [], "count": 0}
    assert (read_waiting(read_bar(seen[0]))[:2], read_waiting(read_bar(seen[3]))[:2]) == ((0, True), (0, False))


# -- who may read -------------------------------------------------------------

def test_the_list_and_the_way_to_a_bar_are_for_the_holder_of_the_token(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a name that leads to this computer, or the token of
    another review or of a page, reads the titles of the project."""
    reviews = Reviews(tmp_path / "project")
    own, other = (reviews.request(n, [reviews.page(f"{n}.html")]) for n in (1, 2))
    tails = ("", "/waiting?after=0", f"?go={other}")

    def case(side):
        port = side.port
        asks = {"plain": {}, "no host": {"host": None}, "a name": {"host": f"site.example:{port}"},
                "localhost": {"host": f"localhost:{port}"}, "no port": {"host": "127.0.0.1"},
                "another port": {"host": f"127.0.0.1:{port + 1}"},
                "another origin": {"origin": "http://site.example"}, "a null origin": {"origin": "null"},
                "its own origin": {"origin": f"http://127.0.0.1:{port}"}}
        seen = {f"{name}{tail}": side.ask("GET", side.bar(own, tail), headers=NAVIGATION, **how)
                for name, how in asks.items() for tail in tails}
        tokens = {"of another": side.token(other), "none": "", "zeros": "0" * 64, "cut": side.token(own)[:-1],
                  "upper": side.token(own).upper(), "of a page": side.token(f"channel\0{own}\0{0}")}
        for name, token in tokens.items():
            for tail in tails:
                seen[f"token {name}{tail}"] = side.ask("GET", side.bar(own, tail, token=token), headers=NAVIGATION)
        seen["a post"] = side.ask("POST", side.bar(own, "/waiting?after=0"), {})
        return {name: (answer.status, answer.headers.get("location")) for name, answer in seen.items()}

    side = open_side(tmp_path / "project")
    seen = compare(side, case, accepted=[OWN_WORDS])
    assert [seen[f"plain{tail}"][0] for tail in tails] == [200, 200, 303]
    let_in = {name for name, (status, _) in seen.items() if status in (200, 303)}
    refused = ("token", "a name", "no host", "another port", "a post")
    assert not [name for name in let_in if name.startswith(refused)], let_in


# -- files that are reached by another name -----------------------------------

@pytest.mark.parametrize("count", [7, 8], ids=["seven pages", "eight pages"])
def test_a_page_written_through_another_name_leaves_the_list(open_side, tmp_path, count):  # noqa: F811
    """Adversarial where: the size and time of a page come from the listing of
    its folder, which Windows brings up to date for the name a file was written
    by alone. A page that has a second name keeps its old question on the list of
    every other bar, for as long as nothing opens it."""
    asked, own = write_answered(tmp_path / "project", count)

    def case(side):
        seen = [read_waiting(read_bar(look(side, own)))[0]]
        os.link(side.vault / "specs" / "p1.html", side.vault / "second.html")
        (side.vault / "second.html").write_text("<p>no question is left on it</p>", encoding="utf-8")
        seen += [read_waiting(read_bar(look(side, own)))[0], list_rest(side, own)["count"]]
        return seen

    assert compare(open_side(tmp_path / "project"), case) == [count, count - 1, count - 1]


@pytest.mark.skipif(os.name != "nt", reason="the rule is the Windows file system's")
def test_a_notes_file_in_another_letter_case_is_read_when_it_is_named(open_side, tmp_path):  # noqa: F811
    """Adversarial where: what was read of a file is held by the name it was
    asked for and dropped by the name on the disk, so a file named in another
    letter case, written again with its size and time, is never read again."""
    (rid,), own = write_answered(tmp_path / "project", 1)
    texts = [json.dumps({"answers": {"q1": {"choice": choice}}}) for choice in ("yes", "   ")]
    name = f"{REVIEW}/{rid}.Notes.0.json"

    def case(side):
        seen = []
        with keep_open(side, own):
            for text in texts:
                side.put(name, text)
                time.sleep(SETTLE_SECONDS)
                seen.append(read_waiting(read_bar(look(side, own)))[0])
        return seen

    assert compare(open_side(tmp_path / "project"), case) == [0, 1]
