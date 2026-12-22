"""Tests for the rendering of a card's picture that names image files relative
to the record's folder: `coldread.render_picture(card, out, folder)`.

The browser is a stand-in that reads the folder of the page it is given, so
each test sees the files the real browser would find there.

Adversarial themes: a named file that is absent beside the rendered page, a
file nothing names that travels along, and an address the deck check refuses
that still renders, or reads outside the record's folder.
"""
from pathlib import Path

import pytest

import decklib
from compassapi import coldread

DATA_PNG = "data:image/png;base64,iVBORw0KGgo="


def make_card(href, attribute="href"):
    return {"id": "c-one", "picture":
            '<svg viewBox="0 0 40 20"><image %s="%s" width="40" height="20"/></svg>' % (attribute, href)}


@pytest.fixture
def folder(tmp_path):
    record = tmp_path / "vault" / "plans"
    for name, data in (("shot.png", b"shot"), ("shots/my list.png", b"list"),
                       ("unnamed.png", b"unnamed"), ("notes.txt", b"notes")):
        (record / name).parent.mkdir(parents=True, exist_ok=True)
        (record / name).write_bytes(data)
    (record.parent / "above.png").write_bytes(b"above")
    return record


@pytest.fixture
def renders(monkeypatch):
    """The files beside each page the browser was asked to shoot."""
    seen = []

    def fake_take(target, out, width, height, wait_ms=0, full_page=False):
        beside = Path(target).parent
        seen.append({p.relative_to(beside).as_posix(): p.read_bytes()
                     for p in beside.rglob("*") if p.is_file() and p != Path(target)})
        Path(out).write_bytes(b"PNG")

    monkeypatch.setattr(coldread.shot, "take", fake_take)
    return seen


@pytest.mark.parametrize("href,attribute,expected", [
    ("shot.png", "href", {"shot.png": b"shot"}),
    ("shot.png", "xlink:href", {"shot.png": b"shot"}),
    ("shots/my%20list.png", "href", {"shots/my list.png": b"list"}),
    ("./shots/my list.png?v=2#top", "href", {"shots/my list.png": b"list"}),
    (DATA_PNG, "href", {}),
], ids=["href", "xlink href", "encoded, in a folder", "dot, query and fragment", "data"])
def test_the_named_files_and_no_others_stand_beside_the_rendered_page(
        tmp_path, folder, renders, href, attribute, expected):
    out = tmp_path / "out.png"
    assert coldread.render_picture(make_card(href, attribute), out, folder) == out
    assert renders == [expected]


@pytest.mark.parametrize("href", [
    "gone.png", "../above.png", "%2e%2e/above.png", "..%2Fabove.png", "/shot.png",
    "https://img.example.test/far.png", "notes.txt", "shots",
])
def test_an_address_the_deck_check_refuses_is_named_and_nothing_is_rendered(
        tmp_path, folder, renders, href):
    out = tmp_path / "out.png"
    with pytest.raises(coldread.ColdReadError) as refused:
        coldread.render_picture(make_card(href), out, folder)
    assert href in str(refused.value)
    assert renders == [] and not out.exists()


def test_a_style_that_loads_a_file_is_refused(tmp_path, folder, renders):
    card = {"picture": '<svg viewBox="0 0 4 4"><rect style="fill:url(shot.png)"/></svg>'}
    with pytest.raises(coldread.ColdReadError, match="shot.png"):
        coldread.render_picture(card, tmp_path / "out.png", folder)
    assert renders == []


def test_a_picture_that_names_a_file_needs_the_records_folder(tmp_path, renders):
    with pytest.raises(coldread.ColdReadError, match="shot.png"):
        coldread.render_picture(make_card("shot.png"), tmp_path / "out.png")
    assert renders == []


def test_a_data_picture_renders_with_no_folder(tmp_path, renders):
    assert coldread.render_picture(make_card(DATA_PNG), tmp_path / "out.png")
    assert renders == [{}]


def test_a_label_that_reads_as_a_path_renders_because_it_loads_nothing(tmp_path, renders):
    card = {"picture": '<svg viewBox="0 0 40 20"><text>/tmp/cache</text></svg>'}
    assert coldread.render_picture(card, tmp_path / "out.png")


def test_an_empty_folder_name_is_the_working_folder(tmp_path, folder, renders, monkeypatch):
    monkeypatch.chdir(folder)
    assert coldread.render_picture(make_card("shot.png"), tmp_path / "out.png", "")
    assert renders == [{"shot.png": b"shot"}]


def test_a_named_folder_called_like_the_rendered_page_renders(tmp_path, folder, renders):
    (folder / "picture.html").mkdir()
    (folder / "picture.html" / "shot.png").write_bytes(b"inner")
    assert coldread.render_picture(make_card("picture.html/shot.png"), tmp_path / "out.png", folder)
    assert renders == [{"picture.html/shot.png": b"inner"}]


def test_a_file_named_twice_is_copied_and_reported_once(tmp_path, folder, renders):
    card = {"picture": make_card("shot.png")["picture"].replace("</svg>", '<image href="shot.png"/></svg>')}
    assert decklib.find_named_files(card["picture"], folder) == ([Path("shot.png")], [])
    assert len(decklib.find_named_files(card["picture"], None)[1]) == 1


def test_a_file_that_cannot_be_copied_is_named(tmp_path, folder, renders, monkeypatch):
    def refuse(*args):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(coldread.shutil, "copyfile", refuse)
    with pytest.raises(coldread.ColdReadError, match="shot.png"):
        coldread.render_picture(make_card("shot.png"), tmp_path / "out.png", folder)
    assert renders == []


@pytest.mark.parametrize("markup", [
    '<image href="shot.png"><set attributeName="href" to="swap.png"/></image>',
    '<image href="shot.png"><animate attributeName="xlink:href" values="shot.png;swap.png"/></image>',
    '<foreignObject><table background="swap.png"></table></foreignObject>',
    '<foreignObject><body background="https://img.example.test/swap.png"></body></foreignObject>',
], ids=["set", "animate", "table background", "body background"])
def test_an_address_an_animation_or_a_background_attribute_loads_is_refused(tmp_path, folder, renders, markup):
    card = {"picture": '<svg viewBox="0 0 4 4">%s</svg>' % markup}
    with pytest.raises(coldread.ColdReadError, match="swap.png"):
        coldread.render_picture(card, tmp_path / "out.png", folder)
    assert renders == []


def test_an_animation_of_a_position_or_a_fragment_address_renders(tmp_path, renders):
    card = {"picture": '<svg viewBox="0 0 4 4"><rect><animate attributeName="x" values="0;2"/></rect>'
                       '<use href="#a"><set attributeName="href" to="#b"/></use></svg>'}
    assert coldread.render_picture(card, tmp_path / "out.png")
