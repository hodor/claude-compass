"""Tests for the page side of "Edit here" on the review bar: the bar script
loads the record's Markdown into a text area, saves it and says so, and keeps
the human's text when a save is refused.

What they pin (builds on `test_review_web_edit.py`, which holds the routes).

    Edit here    `GET <bar>/record?document=<i>`; on 200 the text area of the
                 tab (`.editor textarea`) holds the answer's `text`, the editor
                 (`.editor`) is shown and the tab carries `data-editing`.
    Save         `POST <bar>/record` with `{"document": <i as a number>, "text":
                 <the area's text>, "base": <the hash the area was loaded
                 with>}`. A 200 says "Saved." (phase `saved`) in
                 `.editor-state` and the answer's hash is the base of the next
                 save. An empty area posts nothing and says why.
    Refusal      A 409 whose reason says the record changed keeps the text in
                 the area, says the record changed and leaves the base as it
                 was; any other refusal keeps the text too, and none says Saved.
    Closing      Close hides the editor and keeps the text; Edit here shows the
                 kept text again without loading, so unsaved text is never
                 replaced by the load. Discard my text and reload takes the
                 record as it is now.

Adversarial themes: a conflict that wipes what the human typed, a conflict
that moves the base on so the next save overwrites the other edit, "Saved"
shown for a refused save, an empty area posted as a save, a reopen that loads
over unsaved text, and a save whose base is the hash of the text sent instead of
the hash the service answered.
"""

import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject, web_module  # noqa: E402

HARNESS = r"""
const vm = require("vm");
const script = require("fs").readFileSync(process.argv[2], "utf8");
const scenario = JSON.parse(process.argv[3]);

function El(attrs) {
  this.attrs = Object.assign({}, attrs);
  this.textContent = "";
  this.value = "";
  this.disabled = false;
  this.hidden = false;
  this.tabIndex = 0;
  this.listeners = {};
  this.children = {};
}
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.hasAttribute = function (k) { return k in this.attrs; };
El.prototype.addEventListener = function (t, f) { this.listeners[t] = f; };
El.prototype.focus = function () { this.focused = true; };
El.prototype.querySelector = function (sel) { return this.children[sel] || null; };

const buttons = [];
const done = new El({ "data-action": "done" });
buttons.push(done);
const panel = new El({ "data-document": "0" });
panel.children[".state"] = new El({});
panel.children[".aside"] = new El({});
panel.children["textarea"] = new El({});
const editor = new El({});
editor.hidden = true;
const box = new El({});
let boxValue = "";
Object.defineProperty(box, "value", {
  get() { return boxValue; },
  set(v) { boxValue = String(v).replace(/\r\n?/g, "\n"); },
  configurable: true,
});
const line = new El({});
panel.children[".editor"] = editor;
panel.children[".editor textarea"] = box;
panel.children[".editor-state"] = line;
["approve", "changes", "open", "edit", "save-record", "reload-record", "close-record"].forEach(function (action) {
  const button = new El({ "data-action": action, "data-document": "0" });
  panel.children["[data-action=" + action + "]"] = button;
  buttons.push(button);
});
const tab = new El({ role: "tab", "data-document": "0" });

const document = {
  body: new El({}),
  documentElement: { classList: { add() {} } },
  querySelectorAll(sel) {
    if (sel === "[role=tab]") return [tab];
    if (sel === "[role=tabpanel]") return [panel];
    if (sel === "[data-action]") return buttons;
    return [];
  },
  getElementById() { return panel; },
  querySelector(sel) { return sel === "[data-action=done]" ? done : sel === ".done-note" ? new El({}) : null; },
};

const calls = [];
let reloads = 0;
let reply = null;
function fetch(url, options) {
  const post = options && options.method === "POST";
  calls.push({ method: post ? "POST" : "GET", url, body: post ? JSON.parse(options.body) : null });
  if (reply.network) return Promise.reject(new Error("offline"));
  return Promise.resolve({ status: reply.status, json: () => Promise.resolve(reply.body || {}) });
}
vm.runInNewContext(script, {
  document, fetch, navigator: { userAgent: "x" }, location: { pathname: "/r/id/token", reload() { reloads += 1; } },
  setTimeout() {}, Promise, JSON, Number, String, Math, RegExp, Array, Object, encodeURIComponent,
});

const tick = () => new Promise((r) => setImmediate(r));
function look() {
  return { text: box.value, shown: !editor.hidden, editing: panel.hasAttribute("data-editing"),
           line: line.textContent, phase: line.getAttribute("data-phase"), aside: panel.children[".aside"].textContent,
           saveDisabled: panel.children["[data-action=save-record]"].disabled,
           editDisabled: panel.children["[data-action=edit]"].disabled, reloads };
}
(async function () {
  const log = [];
  for (const step of scenario.steps) {
    reply = step.reply || { status: 200, body: {} };
    if (step.type !== undefined) box.value = step.type;
    const before = calls.length;
    (step.click === "done" ? done : panel.children["[data-action=" + step.click + "]"]).listeners.click();
    for (let i = 0; i < 8; i++) await tick();
    log.push({ calls: calls.slice(before), look: look() });
  }
  console.log(JSON.stringify(log));
})();
"""

RECORD = {"status": 200, "body": {"type": "record", "document": 0, "text": "# Plan\nbody\n", "hash": "h1"}}


class EditPage(WebProject):
    def run_steps(self, steps):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = self.base / "bar.js"
        harness = self.base / "harness.js"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        harness.write_text(HARNESS, encoding="utf-8")
        done = subprocess.run([node, str(harness), str(script), json.dumps({"steps": steps})],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_edit_here_loads_the_record_into_the_text_area_and_shows_the_editor(self):
        """Adversarial where: the click loads nothing, loads the wrong position,
        or leaves the editor hidden so the text cannot be seen."""
        log = self.run_steps([{"click": "edit", "reply": RECORD}])
        self.assertEqual([(c["method"], c["url"]) for c in log[0]["calls"]], [("GET", "/r/id/token/record?document=0")])
        look = log[0]["look"]
        self.assertEqual(look["text"], "# Plan\nbody\n")
        self.assertTrue(look["shown"] and look["editing"])

    def test_a_save_posts_the_text_with_the_loaded_hash_and_says_saved(self):
        """Adversarial where: the save posts the old text, a base other than the
        loaded hash, a position that is a string, or says Saved for a refusal."""
        saved = {"status": 200, "body": {"type": "saved", "document": 0, "hash": "h2"}}
        log = self.run_steps([
            {"click": "edit", "reply": RECORD},
            {"click": "save-record", "type": "# Plan\nedited\n", "reply": saved},
            {"click": "save-record", "type": "# Plan\nedited twice\n", "reply": saved},
        ])
        first = log[1]["calls"][0]
        self.assertEqual((first["method"], first["url"]), ("POST", "/r/id/token/record"))
        self.assertEqual(first["body"], {"document": 0, "text": "# Plan\nedited\n", "base": "h1"})
        self.assertEqual((log[1]["look"]["line"], log[1]["look"]["phase"]), ("Saved.", "saved"))
        self.assertEqual(log[2]["calls"][0]["body"]["base"], "h2")
        self.assertFalse(log[1]["look"]["saveDisabled"])

    def test_a_save_that_finds_the_record_changed_keeps_the_text_and_the_old_base(self):
        """Adversarial where: the refusal wipes the human's text, moves the base
        on so the next save overwrites the other edit, or says Saved."""
        conflict = {"status": 409, "body": {"error": "the record changed since this page loaded it"}}
        log = self.run_steps([
            {"click": "edit", "reply": RECORD},
            {"click": "save-record", "type": "my careful edit", "reply": conflict},
            {"click": "save-record", "reply": conflict},
        ])
        look = log[1]["look"]
        self.assertEqual(look["text"], "my careful edit")
        self.assertEqual(look["phase"], "failed")
        self.assertIn("record changed", look["line"])
        self.assertNotIn("Saved", look["line"])
        self.assertEqual(log[2]["calls"][0]["body"]["base"], "h1")

    def test_other_refusals_keep_the_text_and_none_says_saved(self):
        """Adversarial where: a 409 while Compass works, a closed review or a
        service that does not answer is shown as saved or clears the area."""
        rows = {
            "Compass works": ({"status": 409, "body": {"error": "Compass is working on your send"}}, "working"),
            "closed": ({"status": 410, "body": {"error": "the review is closed"}}, "closed"),
            "no answer": ({"network": True}, "reach"),
            "write failed": ({"status": 503, "body": {"error": "x"}}, "write"),
        }
        for name, (reply, word) in rows.items():
            with self.subTest(name):
                log = self.run_steps([{"click": "edit", "reply": RECORD},
                                      {"click": "save-record", "type": "kept text", "reply": reply}])
                look = log[1]["look"]
                self.assertEqual((look["text"], look["phase"]), ("kept text", "failed"))
                self.assertIn(word, look["line"])
                self.assertNotIn("Saved", look["line"])

    def test_an_empty_text_area_posts_nothing(self):
        """Adversarial where: clearing the area and pressing Save asks the
        service to empty the record."""
        log = self.run_steps([{"click": "edit", "reply": RECORD}, {"click": "save-record", "type": ""}])
        self.assertEqual(log[1]["calls"], [])
        self.assertEqual(log[1]["look"]["phase"], "failed")

    def test_reopening_after_close_keeps_unsaved_text_and_a_reload_replaces_it(self):
        """Adversarial where: Close then Edit here loads over what the human typed
        and never saved; or Discard my text and reload leaves the old text."""
        newer = {"status": 200, "body": {"type": "record", "document": 0, "text": "newer on disk", "hash": "h9"}}
        log = self.run_steps([
            {"click": "edit", "reply": RECORD},
            {"click": "close-record", "type": "unsaved typing"},
            {"click": "edit", "reply": newer},
            {"click": "reload-record", "reply": newer},
            {"click": "save-record", "type": "after reload", "reply": {"status": 200, "body": {"hash": "h10"}}},
        ])
        self.assertFalse(log[1]["look"]["shown"])
        self.assertEqual(log[1]["look"]["text"], "unsaved typing")
        self.assertEqual(log[2]["calls"], [])
        self.assertTrue(log[2]["look"]["shown"])
        self.assertEqual(log[2]["look"]["text"], "unsaved typing")
        self.assertEqual(log[3]["look"]["text"], "newer on disk")
        self.assertEqual(log[4]["calls"][0]["body"]["base"], "h9")

    def test_a_record_that_cannot_be_loaded_says_so_and_shows_no_editor(self):
        """Adversarial where: a failed load shows an empty editor whose Save
        would empty the record."""
        log = self.run_steps([{"click": "edit", "reply": {"status": 404, "body": {"error": "no record beside this document"}}}])
        self.assertFalse(log[0]["look"]["shown"])
        self.assertIn("Could not load", log[0]["look"]["aside"])

    def test_a_record_with_crlf_line_ends_is_sent_back_with_crlf_and_is_not_unsaved_when_untouched(self):
        """Adversarial where: the text area (which turns CRLF into LF) makes every
        save rewrite the record's line ends, or an untouched CRLF record counts
        as unsaved text so a reopen never reloads it."""
        crlf = {"status": 200, "body": {"type": "record", "document": 0, "text": "a\r\nb\r\n", "hash": "c1"}}
        saved = {"status": 200, "body": {"hash": "c2"}}
        log = self.run_steps([
            {"click": "edit", "reply": crlf},
            {"click": "close-record"},
            {"click": "edit", "reply": crlf},
            {"click": "save-record", "type": "a\nb\nc\n", "reply": saved},
        ])
        self.assertEqual(log[0]["look"]["text"], "a\nb\n")
        self.assertEqual([c["method"] for c in log[2]["calls"]], ["GET"])
        self.assertEqual(log[3]["calls"][0]["body"]["text"], "a\r\nb\r\nc\r\n")

    def test_a_text_of_only_white_space_is_not_posted(self):
        """Adversarial where: spaces and line ends count as text and empty the
        record in effect."""
        log = self.run_steps([{"click": "edit", "reply": RECORD}, {"click": "save-record", "type": " \n\n  "}])
        self.assertEqual(log[1]["calls"], [])
        self.assertEqual(log[1]["look"]["phase"], "failed")

    def test_finishing_the_review_with_unsaved_text_keeps_the_page_and_the_text(self):
        """Adversarial where: Finish review reloads the page and the text typed
        and never saved is gone; or the edit controls stay on after the close."""
        log = self.run_steps([
            {"click": "edit", "reply": RECORD},
            {"click": "save-record", "type": "typed but not saved", "reply": {"status": 409, "body": {"error": "the record changed since this page loaded it"}}},
            {"click": "done", "reply": {"status": 200, "body": {"type": "finished"}}},
        ])
        look = log[2]["look"]
        self.assertEqual(look["reloads"], 0)
        self.assertEqual(look["text"], "typed but not saved")
        self.assertTrue(look["editDisabled"] and look["saveDisabled"])
        self.assertIn("review is closed", look["line"])

    def test_finishing_the_review_with_nothing_unsaved_reloads_the_page(self):
        """Adversarial where: the guard for unsaved text stops the reload of every
        finished review, so the bar never shows Review finished."""
        log = self.run_steps([{"click": "edit", "reply": RECORD},
                              {"click": "done", "reply": {"status": 200, "body": {"type": "finished"}}}])
        self.assertEqual(log[1]["look"]["reloads"], 1)

    def test_lines_keep_their_own_line_ends_when_others_are_added_removed_or_changed(self):
        """Adversarial where: an inserted, deleted or changed line moves the
        line ends of the lines around it, or a new line takes a line end other
        than the one most of the record uses."""
        mixed = "one\r\ntwo\r\nthree\nfour\r\n"
        record = {"status": 200, "body": {"type": "record", "document": 0, "text": mixed, "hash": "m1"}}
        saved = {"status": 200, "body": {"hash": "m2"}}
        rows = {
            "a line inserted in the middle": ("one\ntwo\nnew\nthree\nfour\n", "one\r\ntwo\r\nnew\r\nthree\nfour\r\n"),
            "a line deleted": ("one\nthree\nfour\n", "one\r\nthree\nfour\r\n"),
            "a changed line keeps the end of the line it replaces": ("one\nTWO\nTHREE\nfour\n", "one\r\nTWO\r\nTHREE\nfour\r\n"),
            "a line added at the end of an unterminated record": ("one\ntwo\nthree\nfour\nfive", "one\r\ntwo\r\nthree\nfour\r\nfive"),
            "a final line end added": ("one\ntwo\nthree\nfour\n\n", "one\r\ntwo\r\nthree\nfour\r\n\r\n"),
        }
        for name, (typed, wanted) in rows.items():
            with self.subTest(name):
                log = self.run_steps([{"click": "edit", "reply": record},
                                      {"click": "save-record", "type": typed, "reply": saved}])
                self.assertEqual(log[1]["calls"][0]["body"]["text"], wanted)

    def test_a_second_save_diffs_against_what_the_first_sent(self):
        """Adversarial where: the second save of a page diffs against the text
        first loaded and so rewrites the line ends the first save set."""
        record = {"status": 200, "body": {"type": "record", "document": 0, "text": "a\r\nb\r\n", "hash": "c1"}}
        saved = {"status": 200, "body": {"hash": "c2"}}
        log = self.run_steps([
            {"click": "edit", "reply": record},
            {"click": "save-record", "type": "a\nb\nc\n", "reply": saved},
            {"click": "save-record", "type": "a\nb\nc\nd\n", "reply": saved},
        ])
        self.assertEqual(log[2]["calls"][0]["body"]["text"], "a\r\nb\r\nc\r\nd\r\n")
