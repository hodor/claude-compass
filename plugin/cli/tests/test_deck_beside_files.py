"""Tests for a page that names its pictures and videos by an address relative to
the record's folder, where the page is built.

`compass deck build` and `compass deck check` accept such an address when the
file exists, stays inside the record's folder and is of a picture or video type
the review page route serves; a `data:` address stays accepted.

Adversarial themes: a missing file that passes, an address that climbs or
starts at a root, plain or percent-encoded, a file of the wrong family, and a
page that was good when built and lost its file afterwards.
"""
import copy

import pytest

import decklib

from . import test_deck_check as checking
from .test_deck_build import build, check_page, create_project, load_cards, pick_card, read_html
from .test_deck_check import build_repo  # noqa: F401 - a fixture

BYTES = b"\x89PNG\r\n\x1a\n not really a picture"
FILES = ("shot.png", "pics/my shot.png", "clips/walk.mp4", "clips/walk.webm",
         "notes.txt", "data.json", "other.html")
DATA_PNG = "data:image/png;base64,iVBORw0KGgo="


@pytest.fixture
def project(tmp_path):
    made = create_project(tmp_path)
    folder = made.record.parent
    for name in FILES:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(BYTES)
    # A file above the record's folder, for the addresses that climb to it.
    (folder.parent / "above.png").write_bytes(BYTES)
    return made


def build_img_doc(src):
    doc = load_cards()
    pick_card(doc, "c-finding")["picture"] = '<img id="pic-finding" alt="A chart of the timings" src="%s">' % src
    return doc


def build_svg_image_doc(href, attribute="href"):
    doc = load_cards()
    card = pick_card(doc, "c-finding")
    card["picture"] = card["picture"].replace("</svg>", '<image %s="%s" width="4" height="4"/></svg>' % (attribute, href))
    return doc


def build_option_doc(kind, src):
    doc = load_cards()
    pick_card(doc, "c-question")["options"] = [
        {"id": "opt-a", "kind": kind, "src": src, "label": "First"},
        {"id": "opt-b", "kind": "text", "text": "Keep it"}]
    return doc


ACCEPTED = {
    "img": build_img_doc("shot.png"),
    "img in a folder, encoded": build_img_doc("pics/my%20shot.png"),
    "img in a folder, with a space": build_img_doc("pics/my shot.png"),
    "img with a leading dot": build_img_doc("./shot.png"),
    "img with a query and a fragment": build_img_doc("shot.png?v=2#top"),
    "img as data": build_img_doc(DATA_PNG),
    "svg image": build_svg_image_doc("shot.png"),
    "svg image by xlink": build_svg_image_doc("shot.png", "xlink:href"),
    "option picture": build_option_doc("picture", "shot.png"),
    "option video mp4": build_option_doc("video", "clips/walk.mp4"),
    "option video webm": build_option_doc("video", "clips/walk.webm"),
    "option video as data": build_option_doc("video", "data:video/webm;base64,GkXfow=="),
}


@pytest.mark.parametrize("name", list(ACCEPTED))
def test_a_file_beside_the_record_builds_and_checks(project, name):
    run = build(project, copy.deepcopy(ACCEPTED[name]))
    assert run.code == 0, run.out
    assert check_page(project).code == 0, check_page(project).out


def test_the_page_names_the_file_and_holds_none_of_its_bytes(project):
    assert build(project, build_img_doc("shot.png")).code == 0
    page = read_html(project)
    assert 'src="shot.png"' in page
    assert "data:image/png" not in page


REFUSED_ADDRESSES = {
    "missing": "gone.png",
    "missing in a folder": "pics/gone.png",
    "a folder": "pics",
    "climbs": "../above.png",
    "climbs from a folder": "pics/../../above.png",
    "climbs, encoded": "%2e%2e/above.png",
    "climbs, encoded slash": "..%2Fabove.png",
    "backslash": "..\\above.png",
    "from the root": "/shot.png",
    "another host": "//host.example.test/shot.png",
    "web": "https://img.example.test/shot.png",
    "text file": "notes.txt",
    "page file": "other.html",
    "json file": "data.json",
    "video as a picture": "clips/walk.mp4",
}


@pytest.mark.parametrize("make", [build_img_doc, build_svg_image_doc, lambda src: build_option_doc("picture", src)],
                         ids=["img", "svg image", "option picture"])
@pytest.mark.parametrize("name", list(REFUSED_ADDRESSES))
def test_an_address_the_page_cannot_load_is_refused_and_named(project, make, name):
    address = REFUSED_ADDRESSES[name]
    run = build(project, make(address))
    assert run.code != 0, run.out
    assert address.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] in run.out, run.out
    assert not project.page.exists()


@pytest.mark.parametrize("address", ["gone.mp4", "../above.png", "shot.png", "notes.txt",
                                     "https://v.example.test/walk.mp4"])
def test_an_option_video_names_a_video_file_that_exists(project, address):
    run = build(project, build_option_doc("video", address))
    assert run.code != 0, run.out
    assert address.rsplit("/", 1)[-1] in run.out, run.out


@pytest.mark.parametrize("address", ["shot.png", "clips/walk.mp4"])
def test_check_fails_when_a_file_the_built_page_names_is_gone(project, address):
    doc = build_img_doc(address) if address.endswith(".png") else build_option_doc("video", address)
    assert build(project, doc).code == 0
    (project.record.parent / address).unlink()
    run = check_page(project)
    assert run.code == 1, run.out
    assert address in run.out, run.out


def test_a_file_in_the_folder_the_review_service_keeps_private_is_refused(project):
    """A page at the top of the vault reaches `tmp/review`, which the route
    never serves."""
    private = project.root / ".compass" / "tmp" / "review"
    private.mkdir(parents=True, exist_ok=True)
    (private / "shot.png").write_bytes(BYTES)
    page = project.root / ".compass" / "vision.html"
    page.write_text('<!doctype html><img id="extra-one" alt="x" src="tmp/review/shot.png">', encoding="utf-8")
    problems = decklib.check_page(page)["problems"]
    assert any("tmp/review/shot.png" in line for line in problems), problems


VIDEO = '<video id="extra-clip" src="%s" poster="%s"></video>'
SOURCE = '<video id="extra-clip"><source src="%s"></video>'


def check_video_page(build_repo, markup):
    folder = build_repo.page.parent
    for name in ("clip.mp4", "still.png"):
        (folder / name).write_bytes(BYTES)
    html = checking.add_in_finding(markup)(checking.load_page())
    return checking.run_check(build_repo, html)


@pytest.mark.parametrize("markup", [VIDEO % ("clip.mp4", "still.png"), SOURCE % "clip.mp4"],
                         ids=["video and poster", "source"])
def test_a_video_and_its_poster_beside_the_page_pass(build_repo, markup):  # noqa: F811
    run = check_video_page(build_repo, markup)
    assert run.code == 0, run.out


@pytest.mark.parametrize("markup,target", [
    (VIDEO % ("gone.mp4", "still.png"), "gone.mp4"),
    (VIDEO % ("clip.mp4", "gone.png"), "gone.png"),
    (VIDEO % ("clip.mp4", "clip.mp4"), "poster"),
    (VIDEO % ("still.png", "still.png"), "still.png"),
    (SOURCE % "../clip.mp4", "../clip.mp4"),
], ids=["no video", "no poster", "a video as poster", "a picture as video", "source climbs"])
def test_a_video_or_poster_the_page_cannot_load_is_one_problem_line(build_repo, markup, target):  # noqa: F811
    run = check_video_page(build_repo, markup)
    assert run.code == 1, run.out
    assert checking.count_lines_naming(run.out, target) == 1, run.out


def test_a_picture_named_by_a_frame_document_must_be_in_the_pages_folder(build_repo):  # noqa: F811
    run = check_video_page(build_repo, '<iframe srcdoc="<img src=gone.png>"></iframe>')
    assert run.code == 1, run.out
    assert checking.count_lines_naming(run.out, "gone.png") == 1, run.out


@pytest.mark.parametrize("markup,target", [
    ('<img id="extra-one" alt="x" srcset="shot.png 2x">', "shot.png"),
    ('<embed src="shot.png">', "shot.png"),
    ('<audio src="clip.mp4"></audio>', "clip.mp4"),
    ('<style>.x{background:url(shot.png)}</style>', "shot.png"),
], ids=["srcset", "embed", "audio", "css url"])
def test_a_srcset_embed_audio_or_css_address_of_a_file_beside_the_page_is_refused(build_repo, markup, target):  # noqa: F811
    build_repo.page.parent.mkdir(parents=True, exist_ok=True)
    (build_repo.page.parent / "shot.png").write_bytes(BYTES)
    run = check_video_page(build_repo, markup)
    assert run.code == 1, run.out
    assert checking.count_lines_naming(run.out, "loads %s from outside the file" % target) == 1, run.out


@pytest.mark.parametrize("href", ["", "#top", "about:blank"])
def test_a_base_address_beside_a_named_file_is_refused(build_repo, href):  # noqa: F811
    """With a base of its own the served page asks for its files elsewhere."""
    run = check_video_page(build_repo, '<base href="%s"><img id="extra-one" alt="x" src="still.png">' % href)
    assert run.code == 1, run.out
    assert checking.count_lines_naming(run.out, "base href") == 1, run.out


@pytest.mark.parametrize("markup,target", [
    ('<img id="extra-one" alt="x" src="https://img.example.test/first.png" src="still.png">', "first.png"),
    ('<img id="extra-one" alt="x" src="gone.png" src="still.png">', "gone.png"),
    ('<img id="extra-one" alt="x" src="still.png/.">', "still.png/."),
    ('<img id="extra-one" alt="x" src="still.png/%2e">', "still.png/%2e"),
    ('<img id="extra-one" alt="x" src="&nbsp;still.png">', "still.png"),
    ('<img id="extra-one" alt="x" src="still.png&nbsp;">', "still.png"),
    ('<img id="extra-one" alt="x" src="%5C%5Chost.example.test%5Cshare%5Cfar.png">', "far.png"),
    ('<img id="extra-one" alt="x" src="%2Fetc%2Frooted.png">', "rooted.png"),
], ids=["a second address", "a second address, first missing", "a last dot", "a last encoded dot",
        "a no-break space first", "a no-break space last", "an encoded share", "an encoded root"])
def test_the_address_a_browser_would_ask_for_is_the_one_checked(build_repo, markup, target):  # noqa: F811
    run = check_video_page(build_repo, markup)
    assert run.code == 1, run.out
    assert target in run.out, run.out


def test_blanks_a_browser_drops_around_an_address_are_dropped(build_repo):  # noqa: F811
    run = check_video_page(build_repo, '<img id="extra-one" alt="x" src=" &#9;still.png&#10; ">')
    assert run.code == 0, run.out


@pytest.mark.parametrize("address", ["%5C%5Chost.example.test%5Cshare%5Cx.png", "%2Fetc%2Fx.png", "C%3A/x.png"])
def test_an_encoded_path_outside_the_folder_is_refused_without_a_look_at_it(tmp_path, monkeypatch, address):
    looked = []
    monkeypatch.setattr(decklib.os.path, "isfile", lambda path: looked.append(path) or True)
    assert decklib._find_file_problem(tmp_path, address, "image")
    assert looked == []


def test_a_name_that_serves_another_type_than_it_shows_is_refused(project, monkeypatch):
    """The route sends the type of the file the name resolves to."""
    folder = project.record.parent.resolve()
    monkeypatch.setattr(decklib.reviewfiles, "find", lambda *a: folder / "data.json")
    assert decklib._find_file_problem(folder, "shot.png", "image")
