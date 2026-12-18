"""Tests for the hooks a built deck page offers to scripts outside its own:
`window.show(index)` moves to a slide by its position, the way the review
notes layer's guided tour moves, and keeps the page's own navigation in step.

Adversarial themes: a `show` that lives only inside the page's closure, so an
outside caller finds nothing; an outside call that marks the slide but leaves
the slide counter, the slide list, the address or the `deck:slide` event
behind, so the arrow keys then start from the old slide; an index past either
end that marks no slide or two.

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
    create_project,
    list_slides,
    load_cards,
    parse_page,
    read_html,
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
