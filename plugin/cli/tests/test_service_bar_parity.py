"""The review bar, the way from one bar to another and the rest of the waiting
list, asked of the two review services on equal copies of one project.

A bar is compared byte for byte once `data-seen` and `data-at` are blanked: each
service counts the versions of its waiting list and makes its marks by itself.
A refusal is compared by its status, and by its body being a JSON object whose
`error` holds words; the words are each service's own.

`COMPASS_PARITY_SEEDS=<n>` compares the random folders of the seeds 0 to n-1
when n is above 40.

Adversarial themes: text of a review or a document that reaches the bar as
markup, cut or read by another rule; a state shown for another; a bar that
gives away the token of another review; a list that skips, repeats or miscounts
reviews; a look at a bar that changes files.
"""

import html
import json
import os
import re
import secrets
import time
from types import SimpleNamespace
from unittest import mock

import pytest

import reviewserve
from tests import servicevaults
from tests.servicepair import Accepted, Answer, compare, open_side, rust_service  # noqa: F401
from tests.servicevaults import Reviews, build_worked_vault, format_utc

SEEDS = 40
# The seeds drawn on the Python service alone, where no second service is compared.
SEEDS_ALONE = 6
SHOWN = 4
REVIEW = ".compass/tmp/review"
NAVIGATION = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
TITLE_BYTES = 256 * 1024
LEAF = "\U0001f33f"
MARKUP = f"""<script>alert("a")</script> & 'b' {LEAF}"""
QUESTION = '<fieldset data-answer-id="q1"></fieldset>'

DRAWN_WITH = re.compile(rb' data-seen="([0-9]+)" data-at="([0-9a-f]{16}|gone)"')
# The words of a status keep the line breaks they were written with.
STATE_LINE = re.compile(
    r'<p class="review-state" role="status" title="([^"]*)" data-state="([^"]*)"[^>]*>(.*?)</p>', re.DOTALL)
TAB = re.compile(r'<button type="button" role="tab" id="tab-([0-9]+)"[^>]*>(.*?)</button>', re.DOTALL)
WAITING = re.compile(r'<nav class="waiting-on-you" data-count="([0-9]+)"( data-own="1")?[^>]*?( hidden)?>(.*?)</nav>')
HEX_64 = re.compile(r"[0-9a-f]{64}")


def blank_marks(value):
    """An answer with the version and the mark of its bar left out, and with
    them the length they change."""
    if not isinstance(value, Answer) or not DRAWN_WITH.search(value.body):
        return value
    assert value.headers.get("content-length") in (None, str(len(value.body)))
    headers = {name: held for name, held in value.headers.items() if name != "content-length"}
    return value._replace(headers=headers, body=DRAWN_WITH.sub(b' data-seen="" data-at=""', value.body))


def drop_words(value):
    """A refusal with whether it holds words in place of them."""
    if not isinstance(value, Answer) or value.status < 400:
        return value
    return value._replace(headers={"content-type": value.headers.get("content-type")}, body=holds_words(value))


def holds_words(answer):
    try:
        body = json.loads(answer.body)
    except ValueError:
        return False
    return isinstance(body, dict) and isinstance(body.get("error"), str) and body["error"].strip() != ""


@pytest.fixture(autouse=True)
def read_every_review_first(monkeypatch):
    """The Python service reads its reviews in slices between its first requests,
    and a bar drawn meanwhile lists those read so far. One slice reads them all."""
    monkeypatch.setattr(reviewserve, "BUILD_SECONDS", 60)


OWN_MARKS = Accepted("each service counts its list and makes its marks by itself", blank_marks)
OWN_WORDS = Accepted("each service words a refusal by itself", drop_words)


def compare_bars(side, case):
    return compare(side, case, accepted=[OWN_MARKS, OWN_WORDS])


def draw_all(rids):
    """The case that draws the bar of each of `{name: review id}`."""
    return lambda side: {name: side.ask("GET", side.bar(rid)) for name, rid in rids.items()}


def read_bar(answer):
    assert answer.status == 200, (answer.status, answer.body[:200])
    return answer.body.decode("utf-8")


def read_state_line(bar):
    """`(state, words, address of the link or None, words of the link or None)`."""
    title, state, inside = STATE_LINE.search(bar).groups()
    link = re.search(r' <a href="([^"]*)">([^<]*)</a>$', inside)
    words = inside[: link.start()] if link else inside
    assert words == title
    return (state, html.unescape(words)) + (tuple(map(html.unescape, link.groups())) if link else (None, None))


def read_tabs(bar):
    return {int(position): html.unescape(title) for position, title in TAB.findall(bar)}


def read_panels(bar):
    """For each document of the bar, in its order: `(position, whether it shows a
    page, verdict or None, whether both halves of a pair hold it, ids of its open
    questions, whether Approve is on)`."""
    found = []
    for panel in bar.split('<section role="tabpanel" ')[1:]:
        verdict = re.search(r'<p class="state"[^>]*? data-verdict="([a-z]+)"( data-settled="false")?', panel)
        ids = re.search(r'<p class="open-questions"[^>]*? data-ids="([^"]*)"', panel).group(1)
        approve = re.search(r'<button [^>]*data-action="approve"[^>]*>', panel).group(0)
        found.append((int(re.match(r'id="panel-([0-9]+)"', panel).group(1)), "<iframe " in panel,
                      verdict and verdict.group(1), not (verdict and verdict.group(2)),
                      json.loads(html.unescape(ids)), " disabled" not in approve))
    return found


def read_waiting(bar):
    """`(count, whether the review of the bar waits too, [title as its markup],
    [address], whether more can be asked for)`."""
    count, own, hidden, inside = WAITING.search(bar).groups()
    assert (hidden is not None) == (count == "0")
    links = re.findall(r'<li><a href="([^"]*)">(.*?)</a></li>', inside)
    return (int(count), own is not None, [title for _, title in links],
            [html.unescape(address) for address, _ in links], "<button" in inside)


# -- random folders -----------------------------------------------------------

def test_the_bars_of_random_folders_are_equal(open_side, tmp_path):  # noqa: F811
    """Adversarial where: some combination of documents, answers, owners, turns,
    marks and half-written files is drawn otherwise, or writes another file. The
    folders are two seconds old when drawn, so no wait of the status rules ends
    between the two services."""
    drawn = 1_000_000 + secrets.randbelow(2**31)
    earlier = SimpleNamespace(time=lambda: time.time() - 2)
    differ, states = [], set()
    for at in range(max(SEEDS, int(os.environ.get("COMPASS_PARITY_SEEDS") or 0)) + 1):
        seed = drawn if at == 0 else at - 1
        with mock.patch.object(servicevaults, "time", earlier):
            build_worked_vault(tmp_path / f"p{seed}", seed)
        side = open_side(tmp_path / f"p{seed}")
        rids = sorted(name[: -len(".request.json")] for name in side.review_files() if name.endswith(".request.json"))

        def case(side):
            return {"bars": draw_all({rid: rid for rid in rids})(side), "files": side.review_files()}

        try:
            # The mark is blanked, and making it is half of the time of a bar.
            with mock.patch.object(reviewserve.Service, "bar_mark", return_value="0" * 16):
                seen = compare_bars(side, case)
        except AssertionError as error:
            differ.append(f"seed {seed}: {error}")
            if len(differ) == SHOWN:
                break
            continue
        for answer in seen["bars"].values():
            states.add(read_state_line(answer.body.decode("utf-8"))[0] if answer.status == 200 else answer.status)
        if side.name == "python" and at == SEEDS_ALONE:
            break
    assert not differ, (f"seed drawn this run: {drawn}; servicevaults.build_worked_vault(<new folder>, <seed>) writes "
                        "one again\n" + "\n".join(differ))
    assert states >= {"open", "working", "stopped", "closed", "preparing", 404}, "the folders miss a case"


# -- the state line -----------------------------------------------------------

LONG = """Writing  <b>a</b>
 & "b" """ + LEAF * 300
LONG_WORDS = " ".join(LONG.split())


def write_state(reviews, number, word=None, answered=5000, taken=True, send=None, status=None, turn=None, last="",
                behind="", closed=False, following=False, pages=1, **fields):
    """Review `number` with what Compass left beside it. Times are seconds ago.
    `send` says whether the one send is taken, `status` is `(text, its age)` of a
    working status, `behind` the title, or None, of a review its session asked for
    after the answer, and `following` whether a later review lists its first document."""
    now = time.time()
    files = [reviews.page(f"s{number}-{n}.html", text="<title>Probe</title>") for n in range(pages)]
    rid = reviews.request(number, files, sent=now - 9000, **{"revisable": True, **fields})
    if word is not None:
        reviews.put(f"{rid}.verdict.json", {"id": rid, "verdict": word, "files": [], "at": format_utc(now - answered)})
        if taken:
            os.utime(reviews.put(f"{rid}.verdict.taken"), (now - answered, now - answered))
    if send is not None:
        reviews.put(f"{rid}.send.1.json", {"n": 1, "index": 0})
        if send:
            reviews.put(f"{rid}.send.1.taken")
    if status is not None:
        reviews.put(f"{rid}.progress.json", {"state": "working", "text": status[0], "at": format_utc(now - status[1])})
    if turn is not None:
        reviews.put(f"{rid}.owner", f"session-{number}")
        (reviews.vault / "tmp" / "turns").mkdir(exist_ok=True)
        (reviews.vault / "tmp" / "turns" / f"session-{number}.json").write_text(
            json.dumps({"state": turn, "at": now, "ended_at": now, "last": last}), encoding="utf-8")
    if behind != "":
        reviews.request(number + 1, [f"specs/s{number}/behind.md"], title=behind, session=f"session-{number}")
    if following:
        reviews.request(number + 2, files[:1])
    if closed:
        reviews.put(f"{rid}.closed")
    return rid


# `(what write_state is given, state, words)`, and the offset of the review the line links to.
STATES = {
    "nothing answered": ({}, "open", "Ready for you"),
    "an answer nobody took": (
        {"word": "approved", "taken": False}, "saved", "Answer saved. Waiting for Compass to take it."),
    "an answer taken": ({"word": "approved"}, "acting", "Compass took your answer and is acting on it."),
    "a send nobody took": ({"send": False}, "working", "Compass is working on your send."),
    "a send taken": ({"send": True}, "working", "Compass is working on your send."),
    "work with words": ({"status": (LONG, 5)}, "working", f"Compass is working: {LONG_WORDS[:300]}"),
    "work with no words": ({"status": (" \n", 5)}, "working", "Compass is working on your send."),
    "work before an answer is taken": (
        {"status": ("One", 5), "word": "approved", "taken": False}, "working", "Compass is working: One"),
    "a turn that ended on an answer": ({"word": "changes", "turn": "ended"}, "stopped", "Compass stopped."),
    "a turn that ended with words": (
        {"word": "changes", "turn": "ended", "last": LONG}, "stopped",
        f"Compass stopped. Last words: {LONG_WORDS[:240]}"),
    "work left for an hour": (
        {"word": "changes", "status": ("  Half\n <i>way</i>", 4000)}, "stopped",
        "Compass stopped. Last words: Half\n <i>way</i>"),
    "a session that closed": (
        {"word": "changes", "turn": "closed"}, "stopped",
        "Compass is not running. Open Claude Code here and send any message."),
    "put off for another review": (
        {"word": "changes", "turn": "ended", "behind": "Read <b>this</b> & 'that'..."}, "handed_off",
        "Waiting for your answer in Read <b>this</b> & 'that'.", 1),
    "put off for a review with no title": (
        {"word": "changes", "turn": "ended", "behind": None}, "handed_off", "Waiting for your answer in behind.md.", 1),
    "an answer no session can take": (
        {"word": "changes", "taken": False, "turn": "ended"}, "unheard",
        "Saved. Send Claude Code any message and Compass takes it."),
    "closed": ({"closed": True}, "closed", "Review finished: closed, read-only"),
    "closed while Compass reports work": (
        {"closed": True, "status": ("One", 5)}, "closed", "Review finished: closed, read-only"),
    "changes asked for": ({"word": "changes", "closed": True}, "preparing", "Compass is preparing the next version"),
    "changes asked for, with words": (
        {"word": "changes", "closed": True, "status": ("Drawing\n it", 5)}, "preparing",
        "Compass is preparing the next version: Drawing it"),
    "changes asked for and Compass stopped": (
        {"word": "changes", "closed": True, "turn": "ended"}, "stopped", "Compass stopped."),
    "changes asked for a day ago": (
        {"word": "changes", "closed": True, "answered": 100_000}, "closed", "Review finished: closed, read-only"),
    "a next version": (
        {"word": "changes", "closed": True, "following": True}, "ready", "Next version is ready", 2),
    "a next version of one document of two, and Compass stopped": (
        {"word": "changes", "closed": True, "following": True, "pages": 2, "turn": "ended"}, "ready",
        "Next version is ready", 2),
    "a next version of a review nobody closed": (
        {"word": "changes", "following": True}, "ready", "Next version is ready", 2),
    "a page to read": ({"read_only": True}, "to_read", "To read: nothing to answer"),
    "a page to read, closed": (
        {"read_only": True, "closed": True}, "closed", "Review finished: closed, read-only"),
}


def build_states(folder):
    """`{name: review id}` of the reviews of STATES in the new project `folder`."""
    reviews = Reviews(folder)
    return {name: write_state(reviews, 10 * at, **row[0]) for at, (name, row) in enumerate(STATES.items(), 1)}


def test_each_state_of_a_review_has_its_line(open_side, tmp_path):  # noqa: F811
    """Adversarial where: one state is taken for another or two that hold at once
    are asked in another order, its words are cut, joined or escaped otherwise,
    or its link leads elsewhere."""
    rids = build_states(tmp_path / "project")
    side = open_side(tmp_path / "project")
    seen = compare_bars(side, draw_all(rids))
    found, wanted = {}, {}
    for name, (_, state, words, *linked) in STATES.items():
        found[name] = read_state_line(read_bar(seen[name]))
        address = label = None
        if linked:
            other = Reviews.name(10 * (list(STATES).index(name) + 1) + linked[0])
            landing, label = ("#first-question", "Open it") if state == "handed_off" else ("", "Open the next version")
            address = f"{side.bar(rids[name])}?go={other}{landing}"
        wanted[name] = (state, words, address, label)
    assert found == wanted


def test_a_bar_holds_no_token_but_its_own(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a link of the state line or of the waiting list holds
    the token of the review it leads to, which any program that reads one bar
    then has."""
    rids = build_states(tmp_path / "project")
    side = open_side(tmp_path / "project")
    for name in ("nothing answered", "put off for another review", "a next version", "a page to read"):
        rid = rids[name]
        bar = read_bar(side.ask("GET", side.bar(rid)))
        assert "?go=" in bar
        assert set(HEX_64.findall(bar)) <= {side.token(rid), reviewserve.make_channel_key(side.secret, rid, 0)}, name


# -- titles -------------------------------------------------------------------

def fill_to(start, end, length):
    """`start`, filler and `end`, `length` bytes together."""
    return start + b"x" * (length - len(start) - len(end)) + end


# `{file name: (its bytes, the title of its tab)}`; None stands for the name without its extension.
RECORDS = {
    "plain": (b"---\ntitle: A plan\n---\n# Other", "A plan"),
    "no-frontmatter": (b"# A heading\ntitle: x\n", None),
    "double-quoted": (rb'''---
title: "A: \"b\" \\ c\n\u00e9"
---''', r'A: "b" \ c\n\u00e9'),
    "single-quoted": (b"---\ntitle: 'it''s \\\\ so'\n---", "it's \\\\ so"),
    "one-quote": (b'---\ntitle: "half\n---', '"half'),
    "a-quote-alone": (b"---\ntitle: '\n---", "'"),
    "quoted-then-more": (b'---\ntitle: "a" and "b"\n---', 'a" and "b'),
    "colons-and-a-hash": (b"---\ntitle: a: b: c # d\n---", "a: b: c # d"),
    "no-space": (b"---\ntitle:tight\n---", "tight"),
    "a-space-before-the-colon": (b"---\ntitle : x\n---", None),
    "folded": (b"---\ntitle: >\n  one\n    two\n\n  three\nstatus: x\n---", "one two three"),
    "literal": (b"---\ntitle: |-\n\n    one\n  two\nstatus: x\n---", "one two"),
    "a-fence-inside-a-block": (b"---\ntitle: >+\n  one\n  ---\n  two\n---", "one --- two"),
    "text-after-the-mark": (b"---\ntitle: > one\n  two\n---", "> one"),
    "continued": (b"---\ntitle: one\n  two\n---", "one"),
    "a-list": (b"---\ntitle: [a, b]\n---", None),
    "a-list-below": (b"---\ntitle: x\n- a\n---", None),
    "empty": (b"---\ntitle:\nstatus: x\n---", None),
    "blanks-in-quotes": (b'---\ntitle: "  "\n---', None),
    "a-number": (b"---\ntitle: 0012\n---", "0012"),
    "null": (b"---\ntitle: null\n---", "null"),
    "twice": (b"---\ntitle: one\ntitle: two\n---", "two"),
    "emptied": (b"---\ntitle: one\ntitle:\n---", None),
    "inside-another": (b"---\nmeta:\n  title: x\n---", None),
    "another-case": (b"---\nTitle: x\n---", None),
    "a-comment": (b"---\n# title: x\n---", None),
    "no-end": (b"---\ntitle: x\n", None),
    "an-indented-end": (b"---\ntitle: x\n ---\n", None),
    "after-the-end": (b"---\nstatus: x\n---\ntitle: x\n---", None),
    "a-line-before": (b"\n---\ntitle: x\n---", None),
    "byte-order-mark": (b"\xef\xbb\xbf---\ntitle: x\n---", None),
    "carriage-returns": (b"---\r\ntitle: x\r\nstatus: y\r---\r\n", "x"),
    "a-form-feed": (b"---\ntitle: a\x0cb\n---", "a"),
    "a-line-separator": ("---\ntitle: a\u2028title: b\x85c\n---".encode(), "b"),
    "a-group-separator": (b"---\ntitle: a\x1db\n---", "a"),
    "spaces": ("---\ntitle: a\u00a0\u3000 b\tc\x1f\u200bd\n---".encode(), "a b c \u200bd"),
    "not-utf-8": (b"---\ntitle: caf\xe9 \xe2\x82 \xf0\x80\x80 \xed\xa0\x80\n---",
                  "caf\ufffd \ufffd \ufffd\ufffd\ufffd \ufffd\ufffd\ufffd"),
    "200-characters": (f"---\ntitle: {LEAF * 201}\n---".encode(), LEAF * 200),
    "a-space-as-the-200th": (b"---\ntitle: " + b"a" * 199 + b" b\n---", "a" * 199 + " "),
    "markup": (f"---\ntitle: {MARKUP}\n---".encode(), MARKUP),
    "ends-at-the-limit": (fill_to(b"---\ntitle: far\npad: ", b"\n---", TITLE_BYTES), "far"),
    "ends-after-the-limit": (fill_to(b"---\ntitle: far\npad: ", b"\n---", TITLE_BYTES + 1), None),
}
PAGES = {
    "page-plain": (b"<html><head><title>A page</title></head>", "A page"),
    "page-attributes": (b'<TITLE\nlang="x">A\n  <b>page</b></tItLe>', "A <b>page</b>"),
    "page-longer-name": (b"<titles>x</title><title>y</title>", "x"),
    "page-in-a-comment": (b"<!-- <title>x</title> --><title>y</title>", "x"),
    "page-no-end": (b"<title>x", None),
    "page-another-end": (b"<title>x</title ><title>y</title>", "x</title ><title>y"),
    "page-empty": (b"<title> </title><title>y</title>", None),
    "page-entities": (b"<title>&lt;b&gt; &amp;amp; &eacute &#x1F33F; &#150; &notit; &copy2 &bogus; &quot</title>",
                      f"<b> &amp; \u00e9 {LEAF} \u2013 \u00acit; \u00a92 &bogus; \""),
    "page-odd-numbers": (b"<title>a&#0;b&#xD800;c&#x110000;d&#1;e&nbsp;f&#;g&#99999999999;</title>",
                         "a\ufffdb\ufffdc\ufffdde f&#;g\ufffd"),
    "page-not-utf-8": (b"<title>caf\xe9</title>", "caf\ufffd"),
    "page-frontmatter": (b"---\ntitle: x\n---\n", None),
    "page-ends-at-the-limit": (fill_to(b"", b"<title>far</title>", TITLE_BYTES), "far"),
    "page-ends-after-the-limit": (fill_to(b"", b"<title>far</title>", TITLE_BYTES + 1), None),
}


def test_a_tab_is_named_by_the_title_of_its_document(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a title is read by the rules of whole YAML or whole
    HTML, or by its bytes and not its characters; a document with none, one that
    is gone or one of another kind is not named by its file; a name with two dots
    loses both; a long file is read past its first part."""
    reviews = Reviews(tmp_path / "project")
    wanted = {}
    for extension, table in ((".md", RECORDS), (".html", PAGES)):
        for name, (data, title) in table.items():
            (reviews.vault / "specs" / f"{name}{extension}").write_bytes(data)
            wanted[f"specs/{name}{extension}"] = name if title is None else title
    (reviews.vault / "specs" / "UPPER.MD").write_bytes(b"---\ntitle: Upper\n---")
    (reviews.vault / "specs" / "other.txt").write_bytes(b"---\ntitle: x\n---\n<title>x</title>")
    wanted.update({"specs/UPPER.MD": "Upper", "specs/other.txt": "other", "specs/gone.v2.md": "gone.v2",
                   "specs/no & end": "no & end"})
    rid = reviews.request(1, list(wanted))
    seen = compare_bars(open_side(tmp_path / "project"), draw_all({"it": rid}))["it"]
    assert read_tabs(read_bar(seen)) == dict(enumerate(wanted.values()))


# `(title of the request, what the bar calls the review, what another bar calls it)`
REVIEW_TITLES = {
    "markup": (MARKUP, MARKUP, MARKUP),
    "lines and separators": ("  Two\n lines\x1c\u00a0here ", "Two lines here", "Two lines here"),
    "none": (None, "Approve this, or ask for changes?", "t3.md"),
    "blank": (" \n", "Approve this, or ask for changes?", "t4.md"),
    "a number": (5, "Approve this, or ask for changes?", "t5.md"),
}


def test_a_review_is_named_as_text(open_side, tmp_path):  # noqa: F811
    """Adversarial where: the title of a review, of a question to answer, of a
    listed review or of the project's folder reaches the bar as markup; or a
    review with no title is named otherwise."""
    folder = tmp_path / "R&D 'x' \u00e9"
    reviews = Reviews(folder)
    rids = {}
    for at, (name, (title, _, _)) in enumerate(REVIEW_TITLES.items(), 1):
        files = [reviews.page(f"t{at}.md", text="# x"), reviews.page(f"t{at}.html", text="<p>x</p>"),
                 reviews.page(f"u{at}.md", text="# x")]
        rids[name] = reviews.request(at, files, title=title, sent=2_000_000_000 - at)
    seen = compare_bars(open_side(folder), draw_all(rids))
    for name, (_, own, _) in REVIEW_TITLES.items():
        bar, shown, project = read_bar(seen[name]), html.escape(own), html.escape(folder.name)
        heads = [f"<title>(5 waiting) {project} - {shown}</title>",
                 f'<h1 class="review-title" title="{shown}">{shown}</h1>', f'<p class="question">{shown}</p>',
                 f'<p class="project" title="Project folder: {project}">{project}</p>']
        assert [head for head in heads if head not in bar] == [], name
        assert read_waiting(bar)[2] == [html.escape(listed) for other, (_, _, listed) in REVIEW_TITLES.items()
                                        if other != name], name


@pytest.mark.parametrize("open_side", ["rust"], indirect=True)
def test_half_a_surrogate_pair_breaks_no_bar(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a JSON string that holds half of a pair, as a cut
    emoji leaves it, makes the bar of its review or of every review that lists it
    fail. The rest of the string is shown."""
    reviews = Reviews(tmp_path / "project")
    rids = {}
    for at, name in enumerate(("title", "file", "progress", "last words", "another review"), 1):
        half = '"title": "half \\ud83d title"' if name == "title" else None
        files = ["specs/half \ud83d file.md"] if name == "file" else [reviews.page(f"h{at}.md", text="# x")]
        rids[name] = reviews.request(at, files, raw=half, revisable=True)
    reviews.put(f"{rids['progress']}.progress.json", {"state": "working", "text": "half \ud83d progress"})
    reviews.answer(rids["last words"])
    reviews.put(f"{rids['last words']}.verdict.json",
                {"id": rids["last words"], "verdict": "changes", "files": [], "at": format_utc(time.time() - 60)})
    reviews.put(f"{rids['last words']}.owner", "session")
    (reviews.vault / "tmp" / "turns").mkdir()
    (reviews.vault / "tmp" / "turns" / "session.json").write_text(
        json.dumps({"state": "ended", "at": time.time(), "ended_at": time.time(), "last": "half \udc00 last words"}),
        encoding="utf-8")
    side = open_side(tmp_path / "project")
    shown = {"another review": "title"}
    for name, answer in draw_all(rids)(side).items():
        assert re.search(rf"half .{{1,3}} {shown.get(name, name)}", read_bar(answer)), name


# -- the documents of a review ------------------------------------------------

def ask(*ids):
    return "".join(f'<fieldset data-answer-id="{html.escape(one)}"></fieldset>' for one in ids)


ODD_IDS = ["a \"b\" <c>", "it's & so", LEAF, "\u00e9\\"]
# `({file: text}, {position: verdict}, {position: answers}, the panels as read_panels gives them)`
DOCUMENTS = {
    "a record then its page": ({"a.md": "", "a.html": ""}, {}, {}, [(0, True, None, True, [], True)]),
    "a page then its record": ({"a.html": "", "a.md": ""}, {}, {}, [(1, True, None, True, [], True)]),
    "a page between a record and its page": (
        {"a.md": "", "b.html": "", "a.html": ""}, {}, {},
        [(0, True, None, True, [], True), (1, True, None, True, [], True)]),
    "names of another case": (
        {"a.MD": "", "a.HTML": "", "B.md": "", "b.html": ""}, {}, {},
        [(0, True, None, True, [], True), (2, False, None, True, [], True), (3, True, None, True, [], True)]),
    "one name in two folders": (
        {"a.md": "", "c/a.html": ""}, {}, {}, [(0, False, None, True, [], True), (1, True, None, True, [], True)]),
    "both halves approved": (
        {"a.md": "", "a.html": ""}, {0: "approved", 1: "approved"}, {}, [(0, True, "approved", True, [], True)]),
    "one half approved": ({"a.md": "", "a.html": ""}, {1: "approved"}, {}, [(0, True, None, True, [], True)]),
    "changes on one half": (
        {"a.md": "", "a.html": ""}, {0: "approved", 1: "changes"}, {}, [(0, True, "changes", False, [], True)]),
    "a verdict for each document": (
        {"a.md": "", "b.md": "", "c.md": ""}, {0: "approved", 1: "changes"}, {},
        [(0, False, "approved", True, [], True), (1, False, "changes", True, [], True),
         (2, False, None, True, [], True)]),
    "one question": ({"a.html": ask("q1")}, {}, {}, [(0, True, None, True, ["q1"], False)]),
    "questions of a page with a record": (
        {"a.md": ask("no"), "a.html": ask("q2", "q1")}, {}, {}, [(0, True, None, True, ["q2", "q1"], False)]),
    "a question of the second page": (
        {"a.html": "", "b.html": ask("q1", "q2")}, {}, {1: {"q1": {"choice": "yes"}}},
        [(0, True, None, True, [], True), (1, True, None, True, ["q2"], False)]),
    "a question answered": (
        {"a.html": ask("q1")}, {}, {0: {"q1": {"choice": "yes"}}}, [(0, True, None, True, [], True)]),
    "names with markup": ({"a.html": ask(*ODD_IDS)}, {}, {}, [(0, True, None, True, ODD_IDS, False)]),
}


def test_the_documents_of_a_review_have_their_tabs_and_buttons(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a record and its page are two tabs, or two documents
    are one; a button answers for another document; a pair shows a verdict only
    one half holds; or Approve and Finish are on while a question is open, or off
    with none."""
    reviews = Reviews(tmp_path / "project")
    rids = {}
    for at, (name, (files, verdicts, answers, _)) in enumerate(DOCUMENTS.items(), 1):
        for file, text in files.items():
            path = reviews.vault / "specs" / f"d{at}" / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        rids[name] = rid = reviews.request(at, [f"specs/d{at}/{file}" for file in files], revisable=True)
        for position, word in verdicts.items():
            reviews.put(f"{rid}.verdict.{position + 1}.json",
                        {"id": rid, "verdict": word, "files": [{"file": "f", "read": True, "index": position}]})
        for position, held in answers.items():
            reviews.notes(rid, held, index=position)
    seen = compare_bars(open_side(tmp_path / "project"), draw_all(rids))
    bars = {name: read_bar(answer) for name, answer in seen.items()}
    assert {name: read_panels(bar) for name, bar in bars.items()} == {name: row[3] for name, row in DOCUMENTS.items()}
    for name, bar in bars.items():
        finish = re.search(r'<button [^>]*data-action="done"[^>]*>', bar).group(0)
        assert (" disabled" in finish) == any(ids for *_, ids, _ in DOCUMENTS[name][3]), name


# -- the waiting list ---------------------------------------------------------

def test_the_list_of_a_bar_follows_the_folder(open_side, tmp_path):  # noqa: F811
    """Adversarial where: the list holds its own review, more than twenty, or
    another order than the newest first; "Show more" is there with nothing more
    to show or is not there; a review whose name no address can hold is linked;
    or a bar drawn after a change shows the list before it."""
    reviews = Reviews(tmp_path / "project")
    base = 1_790_000_000
    own = reviews.request(500, ["specs/own.md"], sent=base + 1000)
    # Two reviews for each time, so that the name decides between them.
    others = [reviews.request(n, [f"specs/w{n}.md"], sent=base - n // 2) for n in range(1, 22)]
    order = sorted(others, key=lambda rid: (-(int(rid[-3:]) // 2), rid), reverse=True)
    odd = "20261110T090600-no address"
    path = reviews.put(f"{odd}.request.json", {"id": odd, "surface": "web", "file": "specs/o.md", "title": "Odd"})
    os.utime(path, (base + 2000, base + 2000))

    def case(side):
        seen = []
        for closing in ([], [odd], order[:1], order[1:20], order[20:], [own]):
            for rid in closing:
                side.put(f"{REVIEW}/{rid}.closed", "")
            seen.append(side.ask("GET", side.bar(own)))
        return seen

    side = open_side(tmp_path / "project")
    bars = [read_bar(answer) for answer in compare_bars(side, case)]
    links = [f"{side.bar(own)}?go={rid}#first-question" for rid in order]
    assert [(count, waits, addresses, more) for count, waits, _, addresses, more in map(read_waiting, bars)] == [
        (22, True, links[:19], True), (21, True, links[:20], True), (20, True, links[1:21], False),
        (1, True, links[20:], False), (0, True, [], False), (0, False, [], False)]
    assert [re.search(r"<title>(\([0-9]+ waiting\) )?project - ", bar).group(1) for bar in bars] == [
        "(23 waiting) ", "(22 waiting) ", "(21 waiting) ", "(2 waiting) ", "(1 waiting) ", None]


def test_a_bar_says_which_list_and_state_it_was_drawn_with(open_side, tmp_path):  # noqa: F811
    """Adversarial where: the version or the mark of a bar stays the same when
    what it shows changes, so its page is told no news, or changes when nothing
    did, so the page draws the bar again without end."""
    reviews = Reviews(tmp_path / "project")
    rid = reviews.request(1, [reviews.page("a.md", text="# x")], revisable=True)
    side = open_side(tmp_path / "project")

    def look():
        found = DRAWN_WITH.search(side.ask("GET", side.bar(rid)).body)
        assert found, "the bar names no version and no mark"
        return int(found.group(1)), found.group(2)

    first = look()
    assert look() == first
    side.put(f"{REVIEW}/{Reviews.name(2)}.request.json",
             json.dumps({"id": Reviews.name(2), "surface": "web", "file": "specs/b.md"}))
    joined = look()
    assert joined[0] > first[0] and joined[1] == first[1]
    side.put(f"{REVIEW}/{rid}.progress.json", json.dumps({"state": "working", "text": "One"}))
    worked = look()
    assert worked[0] == joined[0] and worked[1] != joined[1]


TITLES = {7: "half \ud83d", 8: MARKUP, 9: "\u2028\x7f\u00e9\\", 10: "", 11: " a \n b "}


@pytest.fixture(scope="module")
def thousand(tmp_path_factory):
    """`(folder, review ids newest first)` of a project with 1,000 reviews that
    wait, two for each second, and one more whose name no address can hold."""
    folder = tmp_path_factory.mktemp("thousand") / "project"
    reviews = Reviews(folder)
    base = 1_790_000_000
    order = {}
    for n in range(1, 1001):
        at = base + n * 37 % 500
        order[reviews.request(n, [f"specs/w{n}.md"], title=TITLES.get(n, f"Review {n}"), sent=at)] = at
    odd = "20261110T099999-no address"
    path = reviews.put(f"{odd}.request.json", {"id": odd, "surface": "web", "file": "specs/o.md"})
    os.utime(path, (base - 1, base - 1))
    return folder, sorted(order, key=lambda rid: (order[rid], rid), reverse=True)


def test_the_rest_of_the_list_pages_through_every_review(open_side, thousand):  # noqa: F811
    """Adversarial where: two pages share a review or miss one, the review of the
    bar is listed or counted, a title is written in another form of JSON, or a
    page with no request file for its own review is refused."""
    folder, order = thousand
    own = order[30]
    side = open_side(folder)

    def case(side):
        return {"waits": [side.ask("GET", side.bar(own, f"/waiting?after={after}")) for after in range(0, 1020, 20)],
                "unknown": side.ask("GET", side.bar("nobody", "/waiting?after=990"))}

    seen = compare(side, case)
    pages = [json.loads(answer.body) for answer in seen["waits"]]
    assert [rid for page in pages for rid, _ in page["items"]] == [rid for rid in order if rid != own]
    assert {page["count"] for page in pages} == {1000}
    assert {len(page["items"]) for page in pages[:49]} == {20}
    unknown = json.loads(seen["unknown"].body)
    assert ([rid for rid, _ in unknown["items"]], unknown["count"]) == (order[990:], 1001)


# `{the query: the number of the first review it gives, or None for a refusal}`
AFTERS = {
    "?after=0": 0, "?after=19": 19, "?after=0019": 19, "?after=999": 999, "?after=5&after=7": 5, "?x=1&after=3": 3,
    "?after=%31": 1, "?after=1001": 1001, "?after=999999999999999": 1001, "?after=1000000000000000": None,
    "?after=": None, "": None, "?after": None, "?after=-1": None, "?after=+1": None, "?after=1.0": None,
    "?after=1%0A": None, "?after=%D9%A1": None, "?After=1": None,
}


def test_the_rest_of_the_list_starts_after_a_number(open_side, thousand):  # noqa: F811
    """Adversarial where: a start that is no plain number of 1 to 15 digits is
    taken for zero or breaks the service, or the end of the list is an error."""
    folder, order = thousand

    def case(side):
        return {query: side.ask("GET", side.bar("nobody", f"/waiting{query}")) for query in AFTERS}

    seen = compare(open_side(folder), case, accepted=[OWN_WORDS])
    found = {query: (answer.status, [rid for rid, _ in json.loads(answer.body).get("items", ())])
             for query, answer in seen.items() if answer.body}
    assert found == {query: (400, []) if first is None else (200, order[first: first + 20])
                     for query, first in AFTERS.items()}


# -- from one bar to another --------------------------------------------------

CHANGED, OPEN, CLOSED, NEXT, READING, TORN = (Reviews.name(number) for number in range(1, 7))
# `(the review whose bar is held, the query, the browser's headers, the review whose bar is the answer)`;
# None for a refusal, and `drawn` for the bar itself.
GO = {
    "an open review": (CHANGED, OPEN, {}, OPEN),
    "a closed review": (CHANGED, CLOSED, {}, CHANGED),
    "a review that is not there": (CHANGED, "nobody", {}, CHANGED),
    "the next version, itself closed": (CHANGED, NEXT, {}, NEXT),
    "the next version of another review": (OPEN, NEXT, {}, OPEN),
    "the review itself, closed": (CHANGED, CHANGED, {}, CHANGED),
    "a page to read": (OPEN, READING, {}, READING),
    "a request cut short": (OPEN, TORN, {}, OPEN),
    "from a review that is not there": ("nobody", OPEN, {}, OPEN),
    "a name with a path": (OPEN, "..%2Freview%2F" + CHANGED, {}, OPEN),
    "a name of 81 characters": (OPEN, "n" * 81, {}, OPEN),
    "a name with a line break": (OPEN, "a%0D%0AX-Other:%20b", {}, OPEN),
    "a name in escapes": (CHANGED, f"%{ord(OPEN[0]):02x}{OPEN[1:]}", {}, OPEN),
    "two names": (CHANGED, f"{OPEN}&go={NEXT}", {}, OPEN),
    "no name": (OPEN, "", {}, "drawn"),
    "into a frame": (CHANGED, OPEN, {"Sec-Fetch-Dest": "iframe"}, OPEN),
    "a script": (CHANGED, OPEN, {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}, None),
    "a picture": (CHANGED, OPEN, {"Sec-Fetch-Dest": "image"}, None),
    "no mode": (CHANGED, OPEN, {"Sec-Fetch-Mode": None}, None),
    "no destination": (CHANGED, OPEN, {"Sec-Fetch-Dest": None}, None),
    "a program, back to its own bar": (OPEN, "nobody", {"Sec-Fetch-Mode": None, "Sec-Fetch-Dest": None}, None),
}


def build_go(folder):
    reviews = Reviews(folder)
    shared = reviews.page("shared.md", text="# x")
    reviews.request(1, [shared], revisable=True)
    reviews.put(f"{CHANGED}.verdict.json", {"id": CHANGED, "verdict": "changes", "files": [],
                                            "at": format_utc(time.time() - 60)})
    for number, files in ((2, ["specs/b.md"]), (3, ["specs/c.md"]), (4, [shared])):
        reviews.request(number, files)
    reviews.request(5, ["specs/e.md"], read_only=True)
    reviews.put(f"{TORN}.request.json", '{"id": ')
    for rid in (CHANGED, CLOSED, NEXT):
        reviews.put(f"{rid}.closed")
    return reviews


def test_a_link_leads_to_an_open_review_or_the_next_version(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a program that is no browser is told the address of
    another review, which holds its token; a link leads to a review that is over;
    or a name goes into a header as it came."""
    build_go(tmp_path / "project")

    def case(side):
        return {name: side.ask("GET", side.bar(own, f"?go={query}"), headers={**NAVIGATION, **headers})
                for name, (own, query, headers, _) in GO.items()}

    side = open_side(tmp_path / "project")
    seen = compare_bars(side, case)
    found = {name: (answer.status, answer.headers.get("location")) for name, answer in seen.items()}
    assert found == {name: (403, None) if to is None else (200, None) if to == "drawn" else (303, side.bar(to))
                     for name, (_, _, _, to) in GO.items()}


# -- the address of a bar -----------------------------------------------------

def test_one_slash_after_the_token_names_the_same_bar(open_side, tmp_path):  # noqa: F811
    """Adversarial where: an address with a slash at its end is refused, loses
    its query, or any number of slashes opens the bar."""
    build_go(tmp_path / "project")

    def case(side):
        return {"plain": side.ask("GET", side.bar(OPEN)), "slash": side.ask("GET", side.bar(OPEN, "/")),
                "query": side.ask("GET", side.bar(OPEN, "/?x=1")),
                "go": side.ask("GET", side.bar(CHANGED, f"/?go={OPEN}"), headers=NAVIGATION)}

    side = open_side(tmp_path / "project")
    seen = compare_bars(side, case)
    assert read_state_line(read_bar(seen["plain"]))[0] == "open"
    assert seen["slash"].body == seen["query"].body == seen["plain"].body
    assert (seen["go"].status, seen["go"].headers["location"]) == (303, side.bar(OPEN))
    assert side.ask("GET", side.bar(OPEN, "//")).status in (403, 404)


def test_a_bar_is_shown_in_the_services_own_frames_alone(open_side, tmp_path):  # noqa: F811
    """Adversarial where: another site frames a bar and has the human press its
    buttons, a browser keeps a bar and shows it out of date, or a bar is read as
    another type."""
    build_go(tmp_path / "project")
    seen = compare_bars(open_side(tmp_path / "project"), draw_all({"open": OPEN, "closed": CLOSED, "read": READING}))
    wanted = {"content-type": "text/html; charset=utf-8", "content-security-policy": "frame-ancestors 'self'",
              "x-frame-options": "SAMEORIGIN", "cache-control": "no-store", "referrer-policy": "no-referrer",
              "x-content-type-options": "nosniff"}
    for name, answer in seen.items():
        assert (answer.status, {key: answer.headers.get(key) for key in wanted}) == (200, wanted), name


def test_a_review_with_no_bar_is_refused_in_words(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a request file that is torn, names another review or
    lists nothing the service can place breaks the service, or draws a bar with
    no document."""
    reviews = build_go(tmp_path / "project")
    rows = {"a review that is there": (OPEN, 200), "one that is not": ("nobody", 404),
            "a request cut short": (TORN, 409)}
    for number, (name, fields) in enumerate({
            "a request of another review": {"id": OPEN}, "a request whose id is a number": {"id": 7},
            "a surface nobody knows": {"surface": "nope"}, "no surface": {"surface": None},
            "no document": {"raw": '"file": null, "files": []'}}.items(), 20):
        rows[name] = (reviews.request(number, ["specs/r.md"], **fields), 404)
    seen = compare_bars(open_side(tmp_path / "project"), draw_all({name: rid for name, (rid, _) in rows.items()}))
    found = {name: answer.status for name, answer in seen.items()}
    assert found == {name: status for name, (_, status) in rows.items()}
    assert [name for name, answer in seen.items() if answer.status == 404 and not holds_words(answer)] == []


# -- what a look writes -------------------------------------------------------

def test_the_first_bar_of_an_open_review_marks_it_seen(open_side, tmp_path):  # noqa: F811
    """Adversarial where: a bar leaves its review unseen, marks one that is over
    or only to read, writes a mark again, which wakes every page of the project,
    or a list, a link or a refused bar writes a file."""
    reviews = build_go(tmp_path / "project")
    held = reviews.request(8, ["specs/h.md"])
    unplaced = reviews.request(9, ["specs/i.md"], surface="nope")
    before = {path.name for path in reviews.review.iterdir()} | {f"{held}.seen"}

    def case(side):
        mark = side.put(f"{REVIEW}/{held}.seen", "held")
        at = mark.stat().st_mtime_ns
        side.ask("GET", side.bar(OPEN, "/waiting?after=0"))
        side.ask("GET", side.bar(CHANGED, f"?go={OPEN}"), headers=NAVIGATION)
        side.ask("GET", side.bar(OPEN, token="0" * 64))
        found = [sorted(side.review_files())]
        statuses = [side.ask("GET", side.bar(rid)).status
                    for rid in (CHANGED, CLOSED, READING, unplaced, held, OPEN, OPEN)]
        return found + [side.review_files(), statuses, mark.stat().st_mtime_ns == at]

    early, late, statuses, untouched = compare(open_side(tmp_path / "project"), case)
    assert statuses == [200, 200, 200, 404, 200, 200, 200]
    assert set(early) == before and set(late) == before | {f"{OPEN}.seen"}
    assert (late[f"{OPEN}.seen"], late[f"{held}.seen"], untouched) == (b"", b"held", True)
