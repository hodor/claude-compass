"""Tests that the review bar's verdict buttons and Done are widgets.

The bar script runs in node against a small stand-in document. Its layer and
the built-in widgets are loaded first, as the served bar loads them. The bar
makes a `verdict` widget for each document's panel and a `done` widget for the
Done button, both bound to the markup the server renders (the buttons keep
their `data-action`), and writes the types the live registry holds into the
`data-widget-types` element.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import web_module  # noqa: E402

NODE = shutil.which("node")

HARNESS = r"""
const cfg = JSON.parse(require("fs").readFileSync(0, "utf8"));
function el(attrs, kids) {
  return { attrs, kids: kids || {}, listeners: {}, disabled: false, value: "", textContent: "", parentNode: null,
    getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; },
    setAttribute(n, v) { this.attrs[n] = String(v); },
    removeAttribute(n) { delete this.attrs[n]; },
    hasAttribute(n) { return n in this.attrs; },
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    click() { if (!this.disabled) (this.listeners.click || []).forEach((f) => f({})); },
    querySelector(s) { return this.kids[s] || null; },
    querySelectorAll(s) { return s in this.kids ? [].concat(this.kids[s]) : []; },
    focus() {} };
}
const approve = el({ "data-action": "approve", "data-document": "0" });
const changes = el({ "data-action": "changes", "data-document": "0" });
const box = el({});
const panel = el({ "data-document": "0", role: "tabpanel" }, {
  ".state": el({}), ".aside": el({}), textarea: box, "[data-action=approve]": approve, "[data-action=changes]": changes });
const header = el({});
const done = el({ "data-action": "done" });
done.parentNode = header;
const note = el({});
const types = el({ "data-widget-types": "stale" });
const fetched = [];
global.window = global;
global.self = global;
global.module = undefined;
global.location = { pathname: "/r/abc/tok", reload() {} };
global.document = {
  documentElement: { classList: { add() {} } },
  body: { hasAttribute() { return false; } },
  createElement(tag) { return el({}); },
  createTextNode(text) { return { data: text }; },
  getElementById(id) { return id === "panel-0" ? panel : null; },
  querySelector(s) { return s === "[data-action=done]" ? done : s === ".done-note" ? note : s === "[data-widget-types]" ? types : null; },
  querySelectorAll(s) {
    return s === "[data-action]" ? [approve, changes, done] : s === "[role=tabpanel]" ? [panel] : [];
  },
};
global.fetch = (url, init) => {
  fetched.push({ url, body: init && init.body ? JSON.parse(init.body) : null });
  return Promise.resolve({ status: 200, ok: true, text: () => Promise.resolve(""), json: () => Promise.resolve({ documents: [] }) });
};
global.setTimeout = () => 0;
new Function(cfg.layer)();
new Function(cfg.script)();
(async () => {
  const flush = async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); };
  box.value = "";
  changes.click();
  await flush();
  const refused = { say: panel.kids[".state"].textContent, fetched: fetched.length };
  box.value = "Retitle slide three";
  changes.click();
  await flush();
  approve.click();
  await flush();
  done.click();
  await flush();
  console.log(JSON.stringify({ refused, fetched, types: types.attrs["data-widget-types"] }));
})();
"""


def run_bar():
    web = web_module()
    layer_script, _ = web.widget_layer()
    config = {"layer": layer_script.replace("<\\/script", "</script"), "script": web.BAR_SCRIPT}
    done = subprocess.run([NODE, "-e", HARNESS], input=json.dumps(config), capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


@unittest.skipUnless(NODE, "node is needed to run the page scripts")
class BarControlsAreWidgets(unittest.TestCase):
    def test_the_verdict_buttons_and_done_work_through_their_widgets(self):
        """Adversarial where: the bar keeps its own click handlers beside the
        widgets (a click sends twice), or the widgets are made but never
        bound to the buttons (a click sends nothing), or the verdict loses the
        note typed in the box, or a Needs changes with a blank note is sent."""
        seen = run_bar()
        self.assertEqual(seen["refused"]["fetched"], 0, "a blank Needs changes sends nothing")
        self.assertIn("Say what should change", seen["refused"]["say"])
        posts = [(f["url"].rsplit("/", 1)[-1], f["body"]) for f in seen["fetched"]]
        self.assertEqual(posts, [("verdict", {"document": 0, "verdict": "changes", "note": "Retitle slide three"}),
                                 ("verdict", {"document": 0, "verdict": "approved", "note": "Retitle slide three"}),
                                 ("done", {})])

    def test_the_widget_types_element_lists_what_the_live_registry_holds(self):
        """Adversarial where: the attribute still shows the types read from the
        widgets file when the registry holds others, or is left as the
        server wrote it when the registry is empty."""
        seen = run_bar()
        self.assertEqual(sorted(seen["types"].split()),
                         sorted(["note", "mark", "answer", "choice", "waiting", "verdict", "done"]))
        self.assertNotEqual(seen["types"], "stale")
