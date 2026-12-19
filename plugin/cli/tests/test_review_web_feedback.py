"""Tests for what the review bar shows after Approve or Needs changes is
pressed, and for the answered state a reloaded bar carries.

What they pin (builds on `test_review_web.py`).

    A tab's controls hold one status line, `<p class="state" role="status">`,
    with `data-phase` (`sending`, `sent` or `failed`) and, once a verdict is
    sent, `data-verdict` (`approved` or `changes`). It is empty before any
    answer.
      - Pressing Approve or Needs changes sets "Sending..." (phase `sending`)
        at once and switches both answer buttons of the tab off while the
        request runs.
      - A 200 answer sets "You approved this document. Sent to Compass." or
        "You asked for changes. Sent to Compass." (phase `sent`, `data-verdict` set), marks the pressed
        button `data-sent` and `aria-disabled`, and switches the buttons back on.
      - Pressing the verdict that was already sent says "Already sent to
        Compass: <word>." and sends nothing.
      - A refused or failed request says why in words (phase `failed`): 400 and
        404 with the service's own reason, 409 "already holds" as already sent,
        any other 409 with its reason, 410 "this review is closed" with both
        answer buttons switched off, 503 "could not save it just now", no answer "could not reach Compass".
      - A needs-changes press with a blank note says what to do and sends
        nothing.
      - A pair whose two documents hold different answers carries
        `data-settled="false"` on the status line and no `data-sent` mark, so
        every answer can still be sent.
      - A served bar carries the sent state of a document already answered: the
        status line, `data-phase="sent"`, `data-verdict`, and `data-sent` on the
        answered button.
      - Open writes its result to a separate `<p class="aside">`, leaving the
        status line as it was.

Adversarial themes: a click with no visible effect, a refusal that changes
nothing on screen, a second click that sends a second answer, a failure that
leaves the buttons off, an Open message that wipes the sent state, a reloaded
bar that forgets what was sent.
"""

import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject, web_module  # noqa: E402

HARNESS = r"""
const vm = require("vm");
const scenario = JSON.parse(process.argv[3]);
const script = require("fs").readFileSync(process.argv[2], "utf8");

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

const panels = {};
const buttons = [];
const tabs = [];
const done = new El({ "data-action": "done" });
const doneNote = new El({});
buttons.push(done);
scenario.panels.forEach(function (spec) {
  const id = String(spec.id);
  const panel = new El({ "data-document": id });
  const state = new El(spec.verdict ? { "data-phase": "sent", "data-verdict": spec.verdict } : {});
  if (spec.settled === false) state.setAttribute("data-settled", "false");
  state.textContent = spec.verdict ? "Sent to Compass" : "";
  panel.children[".state"] = state;
  panel.children[".aside"] = new El({});
  panel.children["textarea"] = new El({});
  ["approve", "changes", "open"].forEach(function (action) {
    const button = new El({ "data-action": action, "data-document": id });
    button.disabled = Boolean(scenario.finished) && action !== "open";
    panel.children["[data-action=" + action + "]"] = button;
    buttons.push(button);
  });
  panels[id] = panel;
  tabs.push(new El({ role: "tab", "data-document": id }));
});

const document = {
  body: new El(scenario.finished ? { "data-finished": "" } : {}),
  documentElement: { classList: { add() {} } },
  querySelectorAll(sel) {
    if (sel === "[role=tab]") return tabs;
    if (sel === "[role=tabpanel]") return Object.keys(panels).map((k) => panels[k]);
    if (sel === "[data-action]") return buttons;
    return [];
  },
  getElementById(id) { return panels[id.replace("panel-", "")] || null; },
  querySelector(sel) { return sel === "[data-action=done]" ? done : sel === ".done-note" ? doneNote : null; },
};

const sent = [];
let reply = null;
function fetch(url, options) {
  sent.push({ url, body: JSON.parse(options.body) });
  if (reply.network) return Promise.reject(new Error("offline"));
  return Promise.resolve({ status: reply.status, json: () => Promise.resolve(reply.nullBody ? null : reply.body || {}) });
}
vm.runInNewContext(script, {
  document, fetch, navigator: { userAgent: "x" }, location: { pathname: "/r/id/token", reload() {} },
  setTimeout() {}, Promise, JSON, Number, String, Math, RegExp, Array, Object,
});

function snapshot(id) {
  const panel = panels[id];
  const state = panel.children[".state"];
  const out = {
    text: state.textContent, phase: state.getAttribute("data-phase"), verdict: state.getAttribute("data-verdict"),
    aside: panel.children[".aside"].textContent,
  };
  ["approve", "changes", "open"].forEach(function (a) {
    const b = panel.children["[data-action=" + a + "]"];
    out[a] = { disabled: b.disabled, sent: b.hasAttribute("data-sent"), aria: b.getAttribute("aria-disabled") };
  });
  return out;
}
const tick = () => new Promise((r) => setImmediate(r));

(async function () {
  const log = [snapshot(scenario.panels[0].id)];
  for (const step of scenario.steps) {
    reply = step.reply || { status: 200, body: {} };
    const id = String(step.panel);
    if (step.note !== undefined) panels[id].children["textarea"].value = step.note;
    const before = sent.length;
    panels[id].children["[data-action=" + step.click + "]"].listeners.click();
    const during = snapshot(id);
    for (let i = 0; i < 6; i++) await tick();
    log.push({ during, after: snapshot(id), posts: sent.length - before, last: sent[sent.length - 1] || null,
               focused: panels[id].children["textarea"].focused === true });
  }
  console.log(JSON.stringify(log));
})();
"""


class Feedback(WebProject):
    def run_script(self, panels, steps, finished=False):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = self.base / "bar.js"
        harness = self.base / "harness.js"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        harness.write_text(HARNESS, encoding="utf-8")
        done = subprocess.run(
            [node, str(harness), str(script), json.dumps({"panels": panels, "steps": steps, "finished": finished})],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def press(self, verdict, reply, note="because", panels=({"id": 0},), more=()):
        steps = [{"panel": 0, "click": verdict, "note": note, "reply": reply}, *more]
        return self.run_script(list(panels), steps)

    def test_a_press_says_sending_at_once_and_switches_the_answer_buttons_off(self):
        """Adversarial where: nothing on screen changes between the click and
        the answer, so the human cannot tell the click was taken, or the
        buttons stay on and a second press sends a second answer."""
        log = self.press("changes", {"status": 200, "body": {"documents": [0]}})
        during = log[1]["during"]
        self.assertEqual((during["text"], during["phase"]), ("Sending...", "sending"))
        self.assertTrue(during["approve"]["disabled"] and during["changes"]["disabled"])

    def test_a_sent_verdict_is_shown_prominently_and_the_buttons_come_back(self):
        """Adversarial where: the success text is the small line it was before,
        names no verdict, leaves the buttons off, or does not mark the answered
        button."""
        for word, label in (("changes", "You asked for changes"), ("approve", "You approved this document")):
            with self.subTest(word):
                log = self.press(word, {"status": 200, "body": {"documents": [0]}})
                after = log[1]["after"]
                self.assertEqual(after["text"], f"{label}. Sent to Compass.")
                self.assertEqual((after["phase"], after["verdict"]), ("sent", "approved" if word == "approve" else word))
                self.assertFalse(after["approve"]["disabled"] or after["changes"]["disabled"])
                self.assertTrue(after[word]["sent"])
                self.assertEqual(after[word]["aria"], "true")
                other = "changes" if word == "approve" else "approve"
                self.assertFalse(after[other]["sent"])
                self.assertEqual(log[1]["posts"], 1)

    def test_the_request_carries_the_position_the_verdict_and_the_note(self):
        """Adversarial where: the visible state reports a send that never
        carried the note."""
        log = self.press("changes", {"status": 200}, note="fix the intro")
        self.assertEqual(log[1]["last"]["body"], {"document": 0, "verdict": "changes", "note": "fix the intro"})
        self.assertTrue(log[1]["last"]["url"].endswith("/verdict"))

    def test_a_second_press_of_the_sent_verdict_says_so_and_sends_nothing(self):
        """Adversarial where: a second click sends a second answer, or is
        silent."""
        log = self.press("changes", {"status": 200, "body": {"documents": [0]}},
                         more=[{"panel": 0, "click": "changes", "note": "again", "reply": {"status": 200}}])
        again = log[2]
        self.assertEqual(again["posts"], 0)
        self.assertEqual(again["after"]["text"], "You asked for changes. Already sent to Compass.")
        self.assertEqual(again["after"]["phase"], "sent")

    def test_the_other_verdict_after_a_sent_one_is_sent(self):
        """Adversarial where: the sent state blocks a change of mind the review
        allows."""
        log = self.press("approve", {"status": 200, "body": {"documents": [0]}}, note="",
                         more=[{"panel": 0, "click": "changes", "note": "rework", "reply": {"status": 200}}])
        self.assertEqual(log[2]["posts"], 1)
        self.assertEqual(log[2]["after"]["text"], "You asked for changes. Sent to Compass.")
        self.assertTrue(log[2]["after"]["changes"]["sent"])
        self.assertFalse(log[2]["after"]["approve"]["sent"])

    def test_every_refusal_says_why_in_words_and_leaves_the_buttons_on(self):
        """Adversarial where: a refused request changes nothing on screen,
        shows the sending line forever, or leaves the buttons off."""
        rows = {
            "400 with a reason": ({"status": 400, "body": {"error": "the note is text"}}, "Not sent: the note is text."),
            "404": ({"status": 404, "body": {"error": "the review has no such document"}},
                    "Not sent: the review has no such document."),
            "409 newer review": ({"status": 409, "body": {"error": "a newer review holds this document"}},
                                 "Not sent: a newer review holds this document."),
            "503": ({"status": 503, "body": {"error": "lock"}},
                    "Not sent: Compass could not save it just now. Try again."),
            "400 without a body": ({"status": 400}, "Not sent: Compass refused it."),
            "no answer": ({"network": True}, "Not sent: could not reach Compass. Run compass review --serve."),
        }
        for name, (reply, text) in rows.items():
            with self.subTest(name):
                after = self.press("changes", reply)[1]["after"]
                self.assertEqual((after["text"], after["phase"], after["verdict"]), (text, "failed", None))
                self.assertFalse(after["approve"]["disabled"] or after["changes"]["disabled"])
                self.assertFalse(after["approve"]["sent"] or after["changes"]["sent"])

    def test_a_sent_answer_the_page_cannot_draw_still_says_it_was_sent(self):
        """Adversarial where: a 200 whose body the page cannot read is reported
        as "could not reach Compass", so the human sends again an answer that
        already arrived."""
        log = self.press("changes", {"status": 200, "nullBody": True})
        after = log[1]["after"]
        self.assertTrue(after["text"].startswith("You asked for changes. Sent to Compass."), after["text"])
        self.assertNotIn("could not reach", after["text"])
        self.assertFalse(after["approve"]["disabled"] or after["changes"]["disabled"])

    def test_a_410_says_the_review_is_closed_and_keeps_the_buttons_off(self):
        """Adversarial where: a closed review's refusal switches the buttons
        back on, so every press sends another doomed request."""
        after = self.press("changes", {"status": 410, "body": {"error": "the review is closed"}})[1]["after"]
        self.assertEqual((after["text"], after["phase"]), ("Not sent: this review is closed.", "failed"))
        self.assertTrue(after["approve"]["disabled"] and after["changes"]["disabled"])

    def test_a_document_served_unsettled_sends_the_verdict_it_shows(self):
        """Adversarial where: a pair loaded as "Needs changes" with one half
        approved says "Already sent" and writes nothing."""
        log = self.run_script([{"id": 0, "verdict": "changes", "settled": False}],
                              [{"panel": 0, "click": "changes", "note": "rework", "reply": {"status": 200}}])
        self.assertEqual(log[1]["posts"], 1)
        self.assertEqual(log[1]["after"]["text"], "You asked for changes. Sent to Compass.")

    def test_a_409_that_says_the_document_already_holds_the_verdict_counts_as_sent(self):
        """Adversarial where: an answer another surface already wrote shows an
        error, though Compass holds exactly what the human chose."""
        reply = {"status": 409, "body": {"error": "the document already holds the verdict approved"}}
        after = self.press("approve", reply, note="")[1]["after"]
        self.assertEqual((after["text"], after["phase"], after["verdict"]),
                         ("You approved this document. Already sent to Compass.", "sent", "approved"))
        self.assertTrue(after["approve"]["sent"])

    def test_a_needs_changes_press_with_a_blank_note_says_what_to_do_and_sends_nothing(self):
        """Adversarial where: a blank note is posted and refused by the
        service, or the refusal is not visible."""
        log = self.press("changes", {"status": 200}, note="   ")
        self.assertEqual(log[1]["posts"], 0)
        self.assertEqual(log[1]["after"]["text"], "Say what should change, then choose Needs changes.")
        self.assertEqual(log[1]["after"]["phase"], "failed")
        self.assertTrue(log[1]["focused"])

    def test_a_document_answered_before_the_page_loaded_shows_its_sent_state(self):
        """Adversarial where: the script forgets the served state, so a second
        press of the sent verdict posts again."""
        log = self.run_script([{"id": 0, "verdict": "changes"}],
                              [{"panel": 0, "click": "changes", "note": "x", "reply": {"status": 200}}])
        self.assertEqual(log[1]["posts"], 0)
        self.assertEqual(log[1]["after"]["text"], "You asked for changes. Already sent to Compass.")
        self.assertTrue(log[1]["after"]["changes"]["sent"])

    def test_open_reports_in_its_own_line_and_leaves_the_sent_state(self):
        """Adversarial where: the Open message replaces "Sent to Compass"."""
        log = self.press("approve", {"status": 200, "body": {"documents": [0]}}, note="",
                         more=[{"panel": 0, "click": "open", "reply": {"status": 200}}])
        after = log[2]["after"]
        self.assertEqual(after["aside"], "Opened in your Markdown editor.")
        self.assertEqual(after["text"], "You approved this document. Sent to Compass.")

    def test_a_closed_review_keeps_its_buttons_off_through_a_press(self):
        """Adversarial where: the press path switches the buttons of a finished
        review back on."""
        log = self.run_script([{"id": 0}], [{"panel": 0, "click": "approve",
                                              "reply": {"status": 410, "body": {"error": "closed"}}}], finished=True)
        for phase in ("during", "after"):
            self.assertTrue(log[1][phase]["approve"]["disabled"] and log[1][phase]["changes"]["disabled"], phase)


class ServedState(WebProject):
    def test_a_bar_for_an_unanswered_document_carries_an_empty_status_line_and_no_sent_mark(self):
        """Adversarial where: the served page claims a send nobody made."""
        self.start(self.plan)
        text = self.bar()[2]
        line = re.search(r'<p class="state"[^>]*>([^<]*)</p>', text)
        self.assertEqual(line.group(1), "")
        markup = re.sub(r"<(style|script)>.*?</\1>", "", text, flags=re.DOTALL)
        self.assertNotIn("data-sent", markup)
        self.assertNotIn("data-phase", markup)

    def test_a_bar_for_an_answered_document_carries_the_sent_state(self):
        """Adversarial where: a reload forgets what was sent: the line is
        empty, the verdict attribute is missing, or the wrong button is marked."""
        self.start(self.plan)
        self.assertEqual(self.verdict(0, "changes", "rework"), 200)
        text = self.bar()[2]
        line = re.search(r'<p class="state"([^>]*)>([^<]*)</p>', text)
        self.assertEqual(line.group(2), "You asked for changes")
        self.assertIn('data-phase="sent"', line.group(1))
        self.assertIn('data-verdict="changes"', line.group(1))
        changes = re.search(r'<button[^>]*data-action="changes"[^>]*>', text).group(0)
        approve = re.search(r'<button[^>]*data-action="approve"[^>]*>', text).group(0)
        self.assertIn('data-sent="true"', changes)
        self.assertIn('aria-disabled="true"', changes)
        self.assertNotIn("data-sent", approve)

    def test_the_status_line_is_announced_and_styled_for_every_phase(self):
        """Adversarial where: the state is set but invisible: no live region
        and no style for a phase."""
        self.start(self.plan)
        text = self.bar()[2]
        self.assertRegex(text, r'<p class="state" role="status" aria-live="polite"')
        for rule in (r"\.state\[data-phase=sending\]", r"\.state\[data-phase=failed\]",
                     r"\.state\[data-phase=sent\]\[data-verdict=approved\]",
                     r"\.state\[data-phase=sent\]\[data-verdict=changes\]", r"\.state:empty\s*\{\s*display:\s*none"):
            self.assertRegex(text, rule)
