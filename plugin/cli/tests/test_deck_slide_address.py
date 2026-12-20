"""A built page shows the card its address names, also when the address
changes after the page has loaded.

The page script runs under node against a stand-in document whose window
records its listeners and can change its address. No test opens a connection.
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
    project,
    read_html,
    write_text,
)

ADDRESS_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const input = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const documentListeners = {};
const windowListeners = {};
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
  setAttribute() {}, removeAttribute() {},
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
  addEventListener(type, fn) { (documentListeners[type] = documentListeners[type] || []).push(fn); },
  dispatchEvent() {},
};
global.window = {
  location: { hash: input.hash },
  scrollTo() {},
  addEventListener(type, fn) { (windowListeners[type] = windowListeners[type] || []).push(fn); },
};
global.history = { replaceState() {} };
global.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } };
vm.runInThisContext(input.code);

function changeAddress(hash) {
  window.location.hash = hash;
  (windowListeners.hashchange || []).forEach((fn) => fn({ type: "hashchange" }));
}
const out = { start: window.deckCurrent() };
out.steps = input.hashes.map((hash) => {
  changeAddress(hash);
  return window.deckCurrent();
});
console.log(JSON.stringify(out));
"""


def run_addresses(tmp_path, tree, first_hash, hashes):
    """The slide in view at load and after each address change."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    ids = [s.attrs["data-slide-id"] for s in list_slides(tree)]
    scripts = collect_script_text(tree)
    assert len(scripts) == 1, len(scripts)
    spec = tmp_path / "address-input.json"
    harness = tmp_path / "address-harness.js"
    write_text(spec, json.dumps({"code": scripts[0], "slideIds": ids,
                                 "hash": first_hash, "hashes": hashes}))
    write_text(harness, ADDRESS_HARNESS)
    result = subprocess.run([node, str(harness), str(spec)],
                            capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=60)
    assert result.returncode == 0, result.stderr
    return ids, json.loads(result.stdout)


@pytest.fixture(scope="module")
def page_tree(tmp_path_factory):
    proj = create_project(tmp_path_factory.mktemp("slide-address"))
    run = build(proj, load_cards())
    assert run.code == 0, run.out
    return parse_page(read_html(proj))


def test_a_changed_address_after_load_shows_the_named_card(page_tree, tmp_path):
    """Defect class: the address is read once at load, so a second address
    that differs only after the `#` leaves the first card in view."""
    ids = [s.attrs["data-slide-id"] for s in list_slides(page_tree)]
    assert len(ids) >= 3
    _, out = run_addresses(tmp_path, page_tree, "#" + ids[0],
                           ["#" + ids[2], "#" + ids[1], "#" + ids[2]])
    assert out["start"] == ids[0]
    assert out["steps"] == [ids[2], ids[1], ids[2]]


def test_an_unknown_name_leaves_the_current_card_in_view(page_tree, tmp_path):
    """Defect class: a name that matches no card jumps to the first card or
    blanks the page instead of leaving the card in view."""
    ids = [s.attrs["data-slide-id"] for s in list_slides(page_tree)]
    _, out = run_addresses(tmp_path, page_tree, "",
                           ["#" + ids[2], "#slide-no-such-card", "#", ""])
    assert out["steps"] == [ids[2]] * 4


def test_a_percent_encoded_name_is_found(page_tree, tmp_path):
    """Defect class: a name sent with percent escapes is compared as typed and
    never matches its card."""
    ids = [s.attrs["data-slide-id"] for s in list_slides(page_tree)]
    target = ids[2]
    encoded = "".join("%%%02X" % ord(c) if c == "-" else c for c in target)
    assert encoded != target
    _, out = run_addresses(tmp_path, page_tree, "", ["#" + encoded])
    assert out["steps"] == [target]


def test_a_malformed_percent_escape_does_not_stop_the_page(page_tree, tmp_path):
    """Defect class: an address with a lone `%` throws inside the listener and
    later changes are no longer followed."""
    ids = [s.attrs["data-slide-id"] for s in list_slides(page_tree)]
    _, out = run_addresses(tmp_path, page_tree, "",
                           ["#%E0%A4%A", "#" + ids[1]])
    assert out["steps"][0] == ids[0]
    assert out["steps"][1] == ids[1]
