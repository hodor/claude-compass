"""Tests for the hooks a built deck page offers to scripts outside its own:
`window.show(index)` moves to a slide by its position, the way the review
notes layer's guided tour moves, and keeps the page's own navigation in step;
and the "Since your last review" page a revision opens on, which sits before
the slides.

Adversarial themes: a `show` that lives only inside the page's closure, so an
outside caller finds nothing; an outside call that marks the slide but leaves
the slide counter, the slide list, the address or the `deck:slide` event
behind, so the arrow keys then start from the old slide; an index past either
end that marks no slide or two; a since page drawn as a slide, counted in
"Slide N of M" or listed among the slide links; a since page on a first build,
or one that leaves a slide marked `on` behind it, so notes on that slide are
placed against a hidden slide; Start, Enter or the right arrow that lead
anywhere but slide 1; a "What changed" control that does not bring the page
back.

The page is built by the real launcher, and its script runs under node against
a stand-in document. No test opens a connection.
"""

import json
import shutil
import subprocess

import pytest

from .test_deck_build import (  # noqa: F401  (project is a fixture)
    build,
    collect_script_text,
    commit_page,
    create_project,
    find_since_slide,
    has_class,
    list_slides,
    load_cards,
    parse_page,
    pick_card,
    project,
    read_html,
    with_second_finding,
    write_text,
)

HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const input = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const listeners = {};
const events = [];
const addresses = [];
function classList() {
  const set = new Set();
  return {
    add(c) { set.add(c); }, remove(c) { set.delete(c); },
    contains(c) { return set.has(c); },
    toggle(c, force) {
      const on = force === undefined ? !set.has(c) : !!force;
      if (on) set.add(c); else set.delete(c);
      return on;
    },
  };
}
const slides = input.slideIds.map((id) => ({
  classList: classList(),
  getAttribute(name) { return name === "data-slide-id" ? id : null; },
}));
const links = input.slideIds.map(() => ({
  attrs: {},
  setAttribute(k, v) { this.attrs[k] = v; },
  removeAttribute(k) { delete this.attrs[k]; },
}));
const count = { textContent: "" };
global.document = {
  documentElement: { classList: classList() },
  querySelectorAll(selector) {
    if (selector === "section.slide") return slides;
    if (selector === "nav.slides a") return links;
    return [];
  },
  getElementById(id) {
    if (id === "deck-count") return count;
    return { addEventListener() {} };
  },
  addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
  dispatchEvent(event) { events.push(event); },
};
global.window = { location: { hash: "" }, scrollTo() {} };
global.history = { replaceState(a, b, url) { addresses.push(url); } };
global.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } };
vm.runInThisContext(input.code);

function state() {
  return {
    on: slides.filter((s) => s.classList.contains("on")).map((s) => s.getAttribute("data-slide-id")),
    current: window.deckCurrent(),
    count: count.textContent,
    marked: links.map((l, n) => (l.attrs["aria-current"] === "true" ? n : -1)).filter((n) => n >= 0),
    address: addresses[addresses.length - 1] || null,
    event: events.length ? events[events.length - 1].detail.id : null,
  };
}
function press(key) {
  const event = { key, target: { tagName: "DIV" }, altKey: false, ctrlKey: false, metaKey: false,
    preventDefault() {} };
  (listeners.keydown || []).forEach((fn) => fn(event));
}
const out = { type: typeof window.show, start: state() };
window.show(2);
out.shown = state();
press("ArrowRight");
out.after_key = state();
window.show(999);
out.past_end = state();
window.show(-5);
out.before_start = state();
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    proj = create_project(tmp_path_factory.mktemp("template-hooks"))
    run = build(proj, load_cards())
    assert run.code == 0, run.out
    return parse_page(read_html(proj))


def run_page(tmp_path, tree):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    ids = [s.attrs["data-slide-id"] for s in list_slides(tree)]
    assert len(ids) >= 4, ids
    scripts = collect_script_text(tree)
    assert len(scripts) == 1, len(scripts)
    spec = tmp_path / "hooks-input.json"
    harness = tmp_path / "hooks-harness.js"
    write_text(spec, json.dumps({"code": scripts[0], "slideIds": ids}))
    write_text(harness, HARNESS)
    result = subprocess.run([node, str(harness), str(spec)], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=60)
    assert result.returncode == 0, result.stderr
    return ids, json.loads(result.stdout)


def test_window_show_moves_to_a_slide_and_keeps_the_page_navigation_in_step(
        page, tmp_path):
    """Adversarial where: `show` is reachable only inside the page script, or
    an outside call marks the slide `on` while the counter, the marked slide
    link, the address, the `deck:slide` event or the arrow keys still follow
    the slide shown before."""
    ids, out = run_page(tmp_path, page)
    assert out["type"] == "function"
    assert out["start"]["on"] == [ids[0]]
    shown = out["shown"]
    assert shown["on"] == [ids[2]]
    assert shown["current"] == ids[2]
    assert shown["count"] == "Slide 3 of %d" % len(ids)
    assert shown["marked"] == [2]
    assert shown["address"] == "#" + ids[2]
    assert shown["event"] == ids[2]
    assert out["after_key"]["on"] == [ids[3]]


def test_window_show_past_either_end_shows_the_last_or_the_first_slide(
        page, tmp_path):
    """Adversarial where: an index past the end or below zero marks no slide,
    two slides, or throws."""
    ids, out = run_page(tmp_path, page)
    assert out["past_end"]["on"] == [ids[-1]]
    assert out["before_start"]["on"] == [ids[0]]


SINCE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const input = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const listeners = {};
const clicks = {};
function classList() {
  const set = new Set();
  return {
    add(c) { set.add(c); }, remove(c) { set.delete(c); },
    contains(c) { return set.has(c); },
    toggle(c, force) {
      const on = force === undefined ? !set.has(c) : !!force;
      if (on) set.add(c); else set.delete(c);
      return on;
    },
  };
}
const slides = input.slideIds.map((id) => ({
  classList: classList(),
  getAttribute(name) { return name === "data-slide-id" ? id : null; },
}));
const links = input.slideIds.map(() => ({
  attrs: {},
  setAttribute(k, v) { this.attrs[k] = v; },
  removeAttribute(k) { delete this.attrs[k]; },
}));
const count = { textContent: "" };
const root = { classList: classList() };
const sincePage = input.since ? { id: "since-page" } : null;
function element(id) {
  return { id, focus() {}, addEventListener(type, fn) { if (type === "click") clicks[id] = fn; } };
}
global.document = {
  documentElement: root,
  querySelectorAll(selector) {
    if (selector === "section.slide") return slides;
    if (selector === "nav.slides a") return links;
    if (selector === "div.since-page") return sincePage ? [sincePage] : [];
    return [];
  },
  getElementById(id) {
    if (id === "deck-count") return count;
    if ((id === "since-start" || id === "deck-since") && !sincePage) return null;
    return element(id);
  },
  addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
  dispatchEvent() {},
};
global.window = { location: { hash: input.hash || "" }, scrollTo() {} };
global.history = { replaceState() {} };
global.CustomEvent = class { constructor(type, init) { this.detail = init && init.detail; } };
vm.runInThisContext(input.code);

function state() {
  return {
    open: root.classList.contains("since-open"),
    on: slides.filter((s) => s.classList.contains("on")).map((s) => s.getAttribute("data-slide-id")),
    count: count.textContent,
  };
}
function press(key, tagName) {
  const event = { key, target: { tagName: tagName || "BUTTON" }, altKey: false, ctrlKey: false,
    metaKey: false, preventDefault() {} };
  (listeners.keydown || []).forEach((fn) => fn(event));
}
const out = { start: state() };
if (input.since) {
  clicks["since-start"]();
  out.after_start = state();
  clicks["deck-since"]();
  out.reopened = state();
  press("Enter");
  out.after_enter = state();
  window.show(3);
  clicks["deck-since"]();
  press("ArrowRight", "DIV");
  out.after_right = state();
  clicks["deck-since"]();
  press("ArrowLeft", "DIV");
  out.after_left = state();
  press("Enter", "A");
  out.after_enter_on_link = state();
}
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def revised(tmp_path_factory):
    """A page built, committed, revised and rebuilt with `--since`."""
    proj = create_project(tmp_path_factory.mktemp("template-since"))
    doc = with_second_finding()
    assert build(proj, doc).code == 0
    last = commit_page(proj)
    pick_card(doc, "c-finding")["text"][0]["text"] = "We timed both twice."
    doc["cards"].remove(pick_card(doc, "c-finding-b"))
    run = build(proj, doc, "--since", last)
    assert run.code == 0, run.out
    return {"tree": parse_page(read_html(proj)), "cards": len(doc["cards"])}


def run_since(tmp_path, tree, since, hash_text=""):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    ids = [s.attrs["data-slide-id"] for s in list_slides(tree)]
    scripts = collect_script_text(tree)
    assert len(scripts) == 1, len(scripts)
    spec = tmp_path / "since-input.json"
    harness = tmp_path / "since-harness.js"
    write_text(spec, json.dumps({"code": scripts[0], "slideIds": ids,
                                 "since": since, "hash": hash_text}))
    write_text(harness, SINCE_HARNESS)
    result = subprocess.run([node, str(harness), str(spec)], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=60)
    assert result.returncode == 0, result.stderr
    return ids, json.loads(result.stdout)


def test_the_since_page_is_not_a_slide_nor_counted_nor_listed(revised):
    """Adversarial where: the summary is a `section.slide`, sits inside the
    slide container, adds a slide link, or makes the slide count one more
    than the cards."""
    tree = revised["tree"]
    page = find_since_slide(tree)
    assert page is not None
    node = page
    while node is not None:
        assert node.tag != "section" and node.tag != "main", node.tag
        assert not has_class(node, "slide")
        node = node.parent
    assert len(list_slides(tree)) == revised["cards"]
    nav = [n for n in tree.walk() if n.tag == "nav"]
    assert len(nav) == 1
    assert "Since your last review" not in nav[0].text()
    assert len([n for n in nav[0].walk() if n.tag == "a"]) == revised["cards"]
    tags = [" ".join(n.text().split()) for n in page.walk()
            if has_class(n, "since-tag")]
    assert sorted(tags) == ["Changed", "Removed"], tags
    assert "c-finding-b" not in page.everything()


def test_the_since_page_shows_first_and_start_enter_or_right_go_to_slide_1(
        revised, tmp_path):
    """Adversarial where: the page opens on a slide, leaves a slide marked
    `on` while the summary shows, counts the summary, or Start, Enter or the
    right arrow land anywhere but slide 1; or Enter on a row link is taken
    for Start; or "What changed" does not bring the summary back."""
    ids, out = run_since(tmp_path, revised["tree"], True, "#" + ids_hash(revised))
    total = len(ids)
    assert out["start"]["open"] is True
    assert out["start"]["on"] == []
    assert out["after_start"] == {"open": False, "on": [ids[0]],
                                  "count": "Slide 1 of %d" % total}
    assert out["reopened"]["open"] is True and out["reopened"]["on"] == []
    assert out["after_enter"]["on"] == [ids[0]] and not out["after_enter"]["open"]
    assert out["after_right"]["on"] == [ids[0]] and not out["after_right"]["open"]
    assert out["after_left"]["open"] is True and out["after_left"]["on"] == []
    assert out["after_enter_on_link"]["open"] is True


def ids_hash(revised):
    return [s.attrs["data-slide-id"] for s in list_slides(revised["tree"])][2]


def test_a_first_build_opens_on_slide_1_with_no_since_page(page, tmp_path):
    """Adversarial where: a page with no since block hides its slides behind
    an empty summary, or offers a "What changed" control."""
    assert find_since_slide(page) is None
    assert not [n for n in page.walk() if n.attrs.get("id") == "deck-since"]
    ids, out = run_since(tmp_path, page, False)
    assert out["start"]["open"] is False
    assert out["start"]["on"] == [ids[0]]
