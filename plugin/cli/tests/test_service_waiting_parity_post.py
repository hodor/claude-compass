"""Review folders whose values sit where Python and Rust read them unalike.

Each row writes one review beside an ordinary one and compares what
`compass-review-service parity waiting` and `parity open` print with what
`reviewlib` and `reviewindex` say of the same folder. Every expected value
comes from those two modules; `state` names what they say of the probe review,
so a row whose folder stops exercising its rule fails on its own.
"""

import os
import time
from datetime import datetime, timezone

import pytest

import reviewlib
from tests import servicebin, servicevaults
from tests.test_service_waiting_parity import diff_open, read_python_open, run_parity

OLD = "2020-01-01T00:00:00+00:00"
WINDOWS = pytest.mark.skipif(os.name != "nt", reason="the rule is the Windows file system's")
ARABIC_ONE = "\u0661"
PAST_64_BITS = str(2**64)


@pytest.fixture(scope="module")
def binary():
    return servicebin.build_host_binary()


def describe(reviews, rid):
    """What Python says of review `rid`: whether it waits, and whether it is
    ended, open with no end time, or open until a time."""
    waits = rid in [entry["id"] for entry in reviewlib.list_waiting_reviews(reviews.vault)]
    open_now = read_python_open(reviews.vault)
    end = "ended" if rid not in open_now else "open" if open_now[rid] is None else "timed"
    return f"{'waits' if waits else 'quiet'} {end}"


def check(binary, reviews, rid, state):
    """The service's two lists equal Python's, and Python reads `rid` as `state`."""
    assert describe(reviews, rid) == state
    wrong = []
    want = reviewlib.list_waiting_reviews(reviews.vault)
    got = run_parity(binary, "waiting", reviews.vault)
    if got != want:
        wrong.append(f"waiting: service {ascii(got)}, Python {ascii(want)}")
    open_wrong = diff_open(binary, reviews.vault, read_python_open(reviews.vault))
    if open_wrong:
        wrong.append(f"open: {ascii(open_wrong)}")
    assert not wrong, "; ".join(wrong)


def start(tmp_path):
    """A folder that holds one ordinary waiting review."""
    reviews = servicevaults.Reviews(tmp_path)
    reviews.request(1, [reviews.page("control.html")])
    return reviews


def put_answer(reviews, rid, suffix, indexes, at=OLD, taken=True):
    """`<rid>.<suffix>.json`, an approval of the documents at `indexes`."""
    body = {"id": rid, "verdict": "approved", "at": at,
            "files": [{"file": "f", "read": True, "index": i} for i in indexes]}
    reviews.put(f"{rid}.{suffix}.json", body)
    if taken:
        reviews.put(f"{rid}.{suffix}.taken")


def aged(reviews):
    """An answered review with a question open, whose day has passed."""
    rid = reviews.request(2, [reviews.page("probe.html")], revisable=True)
    reviews.answer(rid, at=OLD)
    return rid


# ----- integers

@pytest.mark.parametrize("raw, state", [
    ('"w": ' + "1" * 4300, "waits open"),
    ('"w": ' + "1" * 4301, "quiet open"),
    ('"w": -' + "1" * 4301, "quiet open"),
    ('"w": [{"deep": ' + "1" * 4301 + "}]", "quiet open"),
], ids=["4300-digits", "4301-digits", "negative-4301-digits", "nested-4301-digits"])
def test_a_file_holding_an_integer_past_4300_digits_is_refused(binary, tmp_path, raw, state):
    """Adversarial where: Python refuses a whole file that holds an integer of
    more than 4300 digits, so a service that reads it lists a review Python
    does not."""
    reviews = start(tmp_path)
    rid = reviews.request(2, [reviews.page("probe.html")], raw=raw)
    check(binary, reviews, rid, state)


@pytest.mark.parametrize("number, index", [
    (PAST_64_BITS, "0"),
    ("1", PAST_64_BITS),
    (str(-2**63 - 1), "0"),
    ("1" + "0" * 400, "0"),
], ids=["n-past-64-bits", "index-past-64-bits", "n-below-64-bits", "n-past-a-double"])
def test_a_send_with_integers_of_any_size_is_a_send(binary, tmp_path, number, index):
    """Adversarial where: a send whose `n` or `index` is wider than 64 bits is
    a whole send to Python and keeps its aged review open."""
    reviews = start(tmp_path)
    rid = aged(reviews)
    reviews.put(f"{rid}.send.1.json", f'{{"n": {number}, "index": {index}}}')
    check(binary, reviews, rid, "waits open")


# ----- file names

def padded_alone(reviews):
    """Two documents answered by `.verdict.00.json`, taken by its own marker."""
    documents = [reviews.page("one.html"), reviews.page("two.html")]
    rid = reviews.request(2, documents, revisable=True)
    put_answer(reviews, rid, "verdict.00", [0, 1], taken=False)
    reviews.put(f"{rid}.verdict.00.taken")
    return rid


def padded_beside_another(reviews):
    """`.verdict.00.json` beside an aged part answer, taken by `.verdict.0.taken`."""
    documents = [reviews.page("one.html"), reviews.page("two.html")]
    rid = reviews.request(2, documents, revisable=True)
    put_answer(reviews, rid, "verdict.00", [0], taken=False)
    put_answer(reviews, rid, "verdict.1", [1])
    reviews.put(f"{rid}.verdict.0.taken")
    return rid


@pytest.mark.parametrize("build, state", [
    (padded_alone, "waits open"),
    (padded_beside_another, "quiet ended"),
], ids=["marker-named-as-the-file", "marker-named-by-the-number"])
def test_a_zero_padded_part_answer_is_named_by_its_number(binary, tmp_path, build, state):
    """Adversarial where: Python names the file and the marker of a part answer
    by its number, so `.verdict.00.json` gives no time and its own marker does
    not take it."""
    reviews = start(tmp_path)
    rid = build(reviews)
    check(binary, reviews, rid, state)


def numbered_part(suffix):
    def build(reviews):
        documents = [reviews.page("one.md", text="one"), reviews.page("two.md", text="two")]
        rid = reviews.request(2, documents)
        put_answer(reviews, rid, "verdict.0", [0])
        put_answer(reviews, rid, f"verdict.{suffix}", [1])
        return rid
    return build


def numbered_send(suffix):
    def build(reviews):
        rid = aged(reviews)
        reviews.put(f"{rid}.send.{suffix}.json", {"n": 1, "index": 0})
        return rid
    return build


def numbered_revision(suffix):
    def build(reviews):
        rid = aged(reviews)
        put_answer(reviews, rid, f"revision.0.{suffix}", [0], taken=False)
        return rid
    return build


@pytest.mark.parametrize("build, state", [
    (numbered_part(PAST_64_BITS), "quiet ended"),
    (numbered_part(ARABIC_ONE), "quiet ended"),
    (numbered_send(PAST_64_BITS), "waits open"),
    (numbered_send(ARABIC_ONE), "waits open"),
    (numbered_revision(PAST_64_BITS), "waits open"),
    (numbered_revision(ARABIC_ONE), "waits open"),
], ids=["part-past-64-bits", "part-arabic-digit", "send-past-64-bits", "send-arabic-digit",
        "revision-past-64-bits", "revision-arabic-digit"])
def test_a_file_number_of_any_digits_counts(binary, tmp_path, build, state):
    """Adversarial where: the number in a file name is any run of decimal
    digits of any script and size to Python, and the file counts."""
    reviews = start(tmp_path)
    rid = build(reviews)
    check(binary, reviews, rid, state)


def closed_marker(reviews):
    rid = aged(reviews)
    (reviews.review / f"{rid}.verdict.taken").unlink()
    reviews.put(f"{rid}.CLOSED")
    return rid


def taken_marker(reviews):
    rid = aged(reviews)
    (reviews.review / f"{rid}.verdict.taken").unlink()
    reviews.put(f"{rid}.verdict.TAKEN")
    return rid


def notes_file(reviews):
    rid = reviews.request(2, [reviews.page("probe.html")], revisable=True)
    reviews.answer(rid)
    reviews.put(f"{rid}.Notes.0.json", {"notes": [], "answers": {"q1": {"choice": "yes"}}})
    return rid


@WINDOWS
@pytest.mark.parametrize("build, state", [
    (closed_marker, "quiet ended"),
    (taken_marker, "quiet ended"),
    (notes_file, "quiet timed"),
], ids=["closed-marker", "taken-marker", "notes-file"])
def test_windows_finds_a_review_file_in_any_case(binary, tmp_path, build, state):
    """Adversarial where: Windows finds a marker or a notes file whatever the
    case of its name, and a lookup in a list of names does not."""
    reviews = start(tmp_path)
    rid = build(reviews)
    check(binary, reviews, rid, state)


@pytest.mark.parametrize("stem", ["a.b", "serve", "", "x.tmp"], ids=["two-dots", "serve", "empty", "tmp"])
def test_a_request_name_the_index_files_elsewhere_has_no_end_time(binary, tmp_path, stem):
    """Adversarial where: `ReviewIndex` takes the review of a file from the
    name up to its first dot, so such a request has no end time."""
    reviews = start(tmp_path)
    document = reviews.page("probe.md", text="probe")
    reviews.put(f"{stem}.request.json", {"id": "probe", "surface": "web", "file": document, "revisable": True})
    reviews.put(f"{stem}.verdict.json", {"id": "probe", "verdict": "approved"})
    reviews.put(f"{stem}.verdict.taken")
    check(binary, reviews, stem, "quiet open")


def test_a_request_file_named_with_a_lone_surrogate_is_listed(binary, tmp_path):
    """Adversarial where: a request file whose name is not Unicode text is a
    review to Python and is passed over by a reader of text names."""
    reviews = start(tmp_path)
    reviews.put("a\udc80.request.json",
                {"id": "probe", "surface": "web", "file": reviews.page("probe.html")})
    assert "probe" in [entry["id"] for entry in reviewlib.list_waiting_reviews(reviews.vault)]
    check(binary, reviews, "a\udc80", "quiet open")


# ----- values

@pytest.mark.parametrize("title", [
    "\udc80 \U0010F800", "\udc80 \U0010FC80", "\udc80 \U0010FFFF",
], ids=["first-stand-in", "same-as-the-surrogate", "last-character"])
def test_a_title_keeps_a_surrogate_and_a_character_past_u10f800_apart(binary, tmp_path, title):
    """Adversarial where: a real character of U+10F800 to U+10FFFF is taken for
    the stand-in of a surrogate and printed as one."""
    reviews = start(tmp_path)
    rid = reviews.request(2, [reviews.page("probe.html")], title=title)
    check(binary, reviews, rid, "waits open")


@pytest.mark.parametrize("sent, answered", [
    ("null", None),
    ("7", "7.0"),
    ("1", "true"),
], ids=["null-and-absent", "integer-and-float", "one-and-true"])
def test_an_answer_id_equal_by_value_answers_the_request(binary, tmp_path, sent, answered):
    """Adversarial where: an answer's `id` equals the request's by Python's
    `==`, so its time starts the day that ends the review."""
    reviews = start(tmp_path)
    reviews.request(2, [reviews.page("probe.md", text="probe")], revisable=True, raw=f'"id": {sent}')
    rid = reviews.name(2)
    member = "" if answered is None else f', "id": {answered}'
    at = datetime.now(timezone.utc).isoformat()
    written = reviews.put(f"{rid}.verdict.json", f'{{"verdict": "approved", "at": "{at}"{member}}}')
    os.utime(written, (time.time() - 5000,) * 2)
    reviews.put(f"{rid}.verdict.taken")
    check(binary, reviews, rid, "quiet timed")


@pytest.mark.parametrize("tag", [
    "<field\u017fet", "<f\u0131eldset", "<F\u0130ELDSET",
], ids=["long-s", "dotless-i", "dotted-capital-i"])
def test_a_fieldset_tag_spelled_with_a_fold_of_its_letters_holds_a_question(binary, tmp_path, tag):
    """Adversarial where: Python's case-blind match takes the long s and the
    dotless and dotted i for the letters of `fieldset`."""
    reviews = start(tmp_path)
    rid = reviews.request(2, [reviews.page("probe.html", text=f'{tag} data-answer-id="q1">')], revisable=True)
    reviews.answer(rid)
    check(binary, reviews, rid, "waits timed")


@pytest.mark.parametrize("name", [
    "C:x.md", "c:", "C:/", "\\\\server\\share", "//server/share/",
], ids=["drive-relative", "drive-alone", "drive-root", "share-backslashes", "share-slashes"])
def test_a_review_with_no_title_is_named_as_python_names_a_path(binary, tmp_path, name):
    """Adversarial where: the file name of a path with a drive or a share is
    not its last part."""
    reviews = start(tmp_path)
    rid = reviews.request(2, [name], title="")
    check(binary, reviews, rid, "waits open")


@pytest.mark.parametrize("first, second, state", [
    ("specs/a.md", "specs/a.md.", "quiet ended"),
    ("specs/a.md", "specs/a.md ", "quiet ended"),
    ("specs/a.md", "specs/a.md::$DATA", None),
    ("specs/a.md", "{drive}specs/a.md", None),
    ("specs/\u0130.md", "specs/i\u0307.md", None),
    ("specs/\u1e9e.md", "specs/\u00df.md", None),
], ids=["trailing-dot", "trailing-space", "data-stream", "drive-relative", "dotted-capital-i", "capital-sharp-s"])
@WINDOWS
def test_two_spellings_replace_a_review_only_when_they_name_one_document(binary, tmp_path, first, second, state):
    """Adversarial where: a newer request replaces an older one only when both
    paths name one document by Python's resolved, case-blind form."""
    reviews = start(tmp_path)
    for name in {first, "specs/a.md"}:
        (reviews.vault / name).write_text("text", encoding="utf-8")
    rid = reviews.request(2, [first], revisable=True)
    reviews.answer(rid)
    reviews.request(3, [second.replace("{drive}", reviews.vault.drive)], revisable=True)
    check(binary, reviews, rid, state or describe(reviews, rid))


def test_request_files_older_than_1970_keep_their_order(binary, tmp_path):
    """Adversarial where: a modification time before 1970 is negative and still
    orders the list."""
    reviews = start(tmp_path)
    rid = reviews.request(2, [reviews.page("two.html")])
    reviews.request(3, [reviews.page("three.html")])
    try:
        os.utime(reviews.review / f"{rid}.request.json", (-1000, -1000))
        os.utime(reviews.review / f"{reviews.name(3)}.request.json", (-2000, -2000))
    except (OSError, OverflowError):
        pytest.skip("this file system holds no time before 1970")
    check(binary, reviews, rid, "waits open")


# ----- characters Python's `\w` leaves out

@pytest.mark.parametrize("tag, state", [
    ('<fieldset\u093e data-answer-id="q1">', "waits timed"),
    ('<fieldset\u05b0 data-answer-id="q1">', "waits timed"),
    ('<fieldset\u24b6 data-answer-id="q1">', "waits timed"),
    ('<fieldset x\u093edata-answer-id="q1">', "waits timed"),
    ('<fieldset x\u05b0data-answer-id="q1">', "waits timed"),
    ('<fieldset x\u24b6data-answer-id="q1">', "waits timed"),
    ('<fieldset\u00e9 data-answer-id="q1">', "quiet timed"),
    ('<fieldset x\u00e9data-answer-id="q1">', "quiet timed"),
], ids=["vowel-sign-after-tag", "point-after-tag", "circled-letter-after-tag",
        "vowel-sign-before-attribute", "point-before-attribute", "circled-letter-before-attribute",
        "letter-after-tag", "letter-before-attribute"])
def test_a_mark_or_symbol_beside_a_name_leaves_it_a_whole_word(binary, tmp_path, tag, state):
    """Adversarial where: a combining mark or a circled letter is no word
    character to Python, so it does not join `fieldset` or `data-answer-id`,
    and a reader that counts it as a letter loses the question."""
    reviews = start(tmp_path)
    rid = reviews.request(2, [reviews.page("probe.html", text=tag)], revisable=True)
    reviews.answer(rid)
    check(binary, reviews, rid, state)


# ----- links

def make_link(link, target, folder=False):
    try:
        os.symlink(target, link, target_is_directory=folder)
    except (OSError, NotImplementedError):
        pytest.skip("this account makes no symbolic link")


def link_to_old_file(reviews, name, seconds_old):
    """The review file `name`, moved out of the folder, dated `seconds_old`
    ago and linked back."""
    target = reviews.vault / "held"
    target.mkdir(exist_ok=True)
    (reviews.review / name).replace(target / name)
    os.utime(target / name, (time.time() - seconds_old,) * 2)
    make_link(reviews.review / name, target / name)


def linked_waiting(reviews):
    rid = reviews.request(2, [reviews.page("probe.html")])
    os.utime(reviews.review / f"{reviews.name(1)}.request.json", (time.time() - 100,) * 2)
    link_to_old_file(reviews, f"{rid}.request.json", 1000)
    return rid


def linked_page_to_read(reviews):
    rid = reviews.request(2, [reviews.page("read.html")], read_only=True)
    link_to_old_file(reviews, f"{rid}.request.json", 3 * 86400)
    return rid


def linked_answer(reviews):
    rid = reviews.request(2, [reviews.page("probe.md", text="probe")], revisable=True)
    reviews.answer(rid)
    link_to_old_file(reviews, f"{rid}.verdict.json", 3 * 86400)
    return rid


@pytest.mark.parametrize("build, state", [
    (linked_waiting, "waits open"),
    (linked_page_to_read, "quiet ended"),
    (linked_answer, "quiet ended"),
], ids=["request-order", "page-to-read-age", "answer-age"])
def test_a_linked_review_file_has_the_time_of_its_target(binary, tmp_path, build, state):
    """Adversarial where: Python's `stat` follows a link and a directory
    listing gives the link's own time, so the order and the age differ."""
    reviews = start(tmp_path)
    rid = build(reviews)
    check(binary, reviews, rid, state)


def replaced_through(reviews, first, second):
    """An answered review of `first`, then a newer request for `second`."""
    rid = reviews.request(2, [first], revisable=True)
    reviews.answer(rid)
    reviews.request(3, [second], revisable=True)
    return rid


@pytest.mark.parametrize("parts", [128, 129, 160])
def test_a_link_in_a_document_path_of_any_length_is_followed(binary, tmp_path, parts):
    """Adversarial where: a path of many parts is compared as written, so two
    spellings through a link are two documents."""
    reviews = start(tmp_path)
    make_link(reviews.vault / "alias", reviews.vault / "specs", folder=True)
    deep = "x/" * (parts - len(reviews.vault.resolve().parts) - 2) + "b.md"
    assert len((reviews.vault / "specs" / deep).resolve().parts) == parts
    rid = replaced_through(reviews, f"specs/{deep}", f"alias/{deep}")
    check(binary, reviews, rid, "quiet ended")


@pytest.mark.skipif(os.name == "nt", reason="Windows takes `..` from the path as written")
def test_dot_dot_after_a_link_leaves_the_folder_the_link_names(binary, tmp_path):
    """Adversarial where: `..` is applied to the written path, so it leaves the
    link's own folder and names another document."""
    reviews = start(tmp_path)
    (reviews.vault / "specs" / "sub").mkdir()
    (reviews.vault / "specs" / "a.md").write_text("text", encoding="utf-8")
    make_link(reviews.vault / "link", reviews.vault / "specs" / "sub", folder=True)
    rid = replaced_through(reviews, "specs/a.md", "link/../a.md")
    check(binary, reviews, rid, "quiet ended")


# ----- nesting

def nested(levels, core):
    return "[" * levels + core + "]" * levels


@pytest.mark.parametrize("levels", [31, 32, 40])
def test_an_answer_id_that_differs_deep_down_is_another_id(binary, tmp_path, levels):
    """Adversarial where: a value past a nesting depth is read as null, so two
    ids that differ below it compare as equal and the answer counts."""
    reviews = start(tmp_path)
    reviews.request(2, [reviews.page("probe.md", text="probe")], revisable=True,
                    raw=f'"id": {nested(levels, "1")}')
    rid = reviews.name(2)
    reviews.put(f"{rid}.verdict.json", f'{{"id": {nested(levels, "2")}, "verdict": "approved", "at": "{OLD}"}}')
    reviews.put(f"{rid}.verdict.taken")
    check(binary, reviews, rid, "quiet open")


# ----- a request with no id

@pytest.mark.parametrize("member", [{"id": "probe"}, {}], ids=["answer-with-an-id", "answer-without-an-id"])
def test_a_request_with_no_id_takes_no_verdict_as_an_answer(binary, tmp_path, member):
    """Adversarial where: the rule that compares an answer's id with the
    request's raises on a request that has none, and every reading of the
    review's state fails with it."""
    reviews = start(tmp_path)
    rid = reviews.name(2)
    request = {"surface": "web", "file": reviews.page("probe.md", text="probe"), "revisable": True}
    verdict = {"verdict": "approved", "at": OLD, **member}
    reviews.put(f"{rid}.request.json", request)
    reviews.put(f"{rid}.verdict.json", verdict)
    reviews.put(f"{rid}.verdict.taken")
    assert reviewlib.valid_verdict(verdict, request) is False
    check(binary, reviews, rid, "quiet open")
