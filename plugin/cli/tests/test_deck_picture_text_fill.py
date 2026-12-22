"""Tests for the colour of the words in a card's picture.

A review page gives the words of an SVG picture the page's text colour when the
picture does not colour them. A `fill` attribute or an inline style, on the
words or on a group around them, keeps the picture's own colour.

The colours are the ones a headless browser computes on the built page.
"""
import pytest

from tests import review_browser as rb

from .test_deck_build import build, create_project, load_cards, pick_card

CHROME = rb.find_chrome()

PICTURE = (
    '<svg id="pic-fill" viewBox="0 0 300 160" role="img" aria-label="Coloured words">'
    '<rect x="4" y="4" width="90" height="40"/><rect x="104" y="4" width="90" height="40"/>'
    '<circle cx="240" cy="24" r="18"/>'
    '<text id="t-own" x="10" y="30" fill="#111">tag</text>'
    '<text id="t-style" x="110" y="30" style="fill: #123456">tag</text>'
    '<text id="t-bare" x="10" y="70">plain</text>'
    '<g fill="#222222"><text id="t-group" x="10" y="90">group</text></g>'
    '<g style="fill: #333333"><text id="t-group-style" x="70" y="90">group</text></g>'
    '<g fill="none" stroke="#fff"><text id="t-outline-group" x="10" y="110">group</text></g>'
    '<g style="fill: none; stroke: #fff"><text id="t-outline-style" x="90" y="110">group</text></g>'
    '<g style="FILL : #666666"><text id="t-group-upper" x="150" y="110">group</text></g>'
    '<text x="10" y="130"><tspan id="t-span" fill="#444444">span</tspan></text>'
    '<style>.dark { fill: #555555; }</style>'
    '<text id="t-class" class="dark" x="80" y="130">class</text>'
    '</svg>')

ROOT_NONE = (
    '<svg id="pic-none" viewBox="0 0 300 100" fill="none" role="img" aria-label="Outlined boxes">'
    '<rect x="4" y="4" width="90" height="40"/><rect x="104" y="4" width="90" height="40"/>'
    '<circle cx="240" cy="24" r="18"/>'
    '<text id="t-root-none" x="10" y="80">plain</text>'
    '</svg>')

PAGE_TEXT = "rgb(241, 244, 248)"


@pytest.fixture(scope="module", name="fill_of")
def open_built_page(tmp_path_factory):
    """The fill colour the browser computes for an element id of the built page."""
    if CHROME is None:
        pytest.skip("no headless Chrome or Edge installed")
    project = create_project(tmp_path_factory.mktemp("fill"))
    doc = load_cards()
    cards = [c for c in doc["cards"] if c.get("picture")]
    cards[0]["picture"] = PICTURE
    cards[1]["picture"] = ROOT_NONE
    run = build(project, doc)
    assert run.code == 0, run.out
    browser = rb.HeadlessBrowser(CHROME, tmp_path_factory.mktemp("browser"))
    try:
        browser.open(project.page.as_uri())
        yield lambda element: browser.eval(
            "getComputedStyle(document.getElementById('%s')).fill" % element)
    finally:
        browser.close()


@pytest.mark.parametrize("element, colour", [
    ("t-own", "rgb(17, 17, 17)"),
    ("t-style", "rgb(18, 52, 86)"),
    ("t-group", "rgb(34, 34, 34)"),
    ("t-group-style", "rgb(51, 51, 51)"),
    ("t-span", "rgb(68, 68, 68)"),
    ("t-group-upper", "rgb(102, 102, 102)"),
    ("t-class", "rgb(85, 85, 85)"),
])
def test_words_the_picture_colours_keep_their_colour(fill_of, element, colour):
    """Adversarial where: the page's rule for picture words beats the `fill`
    attribute, the inline style, the group's colour or the picture's own style
    sheet, so dark words on a light tag turn light."""
    assert fill_of(element) == colour


@pytest.mark.parametrize("element", ["t-bare", "t-outline-group", "t-outline-style", "t-root-none"])
def test_words_with_no_colour_of_their_own_take_the_text_colour(fill_of, element):
    """Adversarial where: words take the shapes' dark fill, or vanish because a
    group or the picture draws its shapes as outlines with `fill="none"`."""
    assert fill_of(element) == PAGE_TEXT
