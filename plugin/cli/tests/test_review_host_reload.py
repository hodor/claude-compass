"""The served page's host script and the review bar swap a rebuilt page in without a blank frame.

When the stream reports the page file changed, the page tells its layer the page is reloading and then
asks the bar around it (`compass-reload` to its parent) to load the new copy out of sight. The bar
acknowledges, loads the page in a second frame that is hidden, and replaces the old frame once the new
one has loaded; a page the bar does not answer within half a second reloads itself. The bar tells its
page frames when the human's answer was accepted (`compass-answered`) and the page's layer hears it as a
local `answer-state`.

Adversarial themes: a page that reloads itself while its bar swaps it, a frame replaced before the new
one has loaded, a frame left hidden for ever after a page that never loads, a bar that swaps a frame
that did not ask, an answer message
from a window that is not the page's parent.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402

HOST_HARNESS = PAGE_IN_BAR + r"""
const scenario = JSON.parse(process.env.SCENARIO);
const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT,
  state: { finished: false, page: "" },
  fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(null) }) });
const relayed = ["compass-ready", "compass-post"];
(async () => {
  await settle();
  for (const step of scenario.steps) {
    if (step.kind === "stream") page.sources[0].onmessage({ data: JSON.stringify(step.message) });
    else if (step.kind === "window") page.fromBar(step.message, step.from === "parent" ? null : {});
    else if (step.kind === "post") page.layer.post(step.message);
    else if (step.kind === "timers") { for (const t of page.pageTimers.splice(0)) t.fn(); }
    await settle();
  }
  console.log(JSON.stringify({ delivered: page.delivered, reloads: page.reloads,
    posts: page.toBar.filter((m) => !relayed.includes(m.type)), timers: page.pageTimers.map((t) => t.ms) }));
})();
"""


def run_host(steps):
    env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT,
               SCENARIO=json.dumps({"steps": steps}))
    done = subprocess.run([shutil.which("node"), "-e", HOST_HARNESS], env=env, capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


CHANGED = {"kind": "stream", "message": {"type": "page-changed"}}


@unittest.skipUnless(shutil.which("node"), "node is needed to run the host script")
class PageReload(unittest.TestCase):
    def test_a_page_in_a_bar_shows_reloading_then_asks_the_bar_and_does_not_reload_itself(self):
        """Adversarial where: the page reloads at once, so the frame goes white while it loads."""
        out = run_host([CHANGED, {"kind": "window", "from": "parent", "message": {"type": "compass-reload-ack"}},
                        {"kind": "timers"}])
        states = [m["state"] for m in out["delivered"] if m["type"] == "page"]
        self.assertEqual(states, ["stale", "reloading"])
        self.assertEqual(out["posts"], [{"type": "compass-reload"}])
        self.assertEqual(out["reloads"], 0)

    def test_a_bar_that_does_not_answer_leaves_the_page_to_reload_itself(self):
        """Adversarial where: a host that is not the review bar leaves the page stale for ever."""
        out = run_host([CHANGED, {"kind": "timers"}])
        self.assertEqual(out["posts"], [{"type": "compass-reload"}])
        self.assertEqual(out["reloads"], 1)

    def test_an_acknowledgement_from_another_window_is_not_an_answer(self):
        """Adversarial where: any window can stop the page's own reload."""
        out = run_host([CHANGED, {"kind": "window", "from": "other", "message": {"type": "compass-reload-ack"}},
                        {"kind": "timers"}])
        self.assertEqual(out["reloads"], 1)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the host script")
class AnswerReachesThePage(unittest.TestCase):
    def test_the_bars_message_becomes_a_local_saved_answer_state(self):
        out = run_host([{"kind": "window", "from": "parent", "message": {"type": "compass-answered", "verdict": "approved"}}])
        self.assertEqual([m for m in out["delivered"] if m["type"] == "answer-state"],
                         [{"type": "answer-state", "state": "saved_waiting", "local": True}])

    def test_a_message_from_a_window_that_is_not_the_parent_is_ignored(self):
        """Adversarial where: another page tells this one an answer was saved."""
        out = run_host([{"kind": "window", "from": "other", "message": {"type": "compass-answered"}}])
        self.assertEqual([m for m in out["delivered"] if m["type"] == "answer-state"], [])


BAR_HARNESS = r"""
const vm = require("vm");
const scenario = JSON.parse(process.env.SCENARIO);
const script = process.env.BAR_SCRIPT;
function El(attrs) {
  this.attrs = Object.assign({}, attrs); this.textContent = ""; this.value = ""; this.disabled = false; this.hidden = false;
  this.tabIndex = 0; this.listeners = {}; this.children = {}; this.kids = []; this.parentNode = null; this.style = {};
}
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.hasAttribute = function (k) { return k in this.attrs; };
El.prototype.addEventListener = function (t, f) { this.listeners[t] = f; };
El.prototype.focus = function () {};
El.prototype.appendChild = function (c) { c.parentNode = this; c.inserts = (c.inserts || 0) + 1; this.kids.push(c); return c; };
El.prototype.replaceChild = function (n, o) { this.kids = this.kids.filter((k) => k !== n); const i = this.kids.indexOf(o); this.kids[i] = n; n.parentNode = this; n.inserts = (n.inserts || 0) + 1; o.parentNode = null; return o; };
El.prototype.remove = function () { if (this.parentNode) this.parentNode.kids = this.parentNode.kids.filter((k) => k !== this); this.parentNode = null; };
El.prototype.querySelector = function (s) { return this.children[s] || null; };
El.prototype.closest = function () { return null; };
const banner = new El({ "data-state": scenario.start });
banner.textContent = "";
const done = new El({ "data-action": "done" });
const stage = new El({});
const frames = scenario.frames.map((src, n) => {
  const f = new El({ src, title: "Page " + n });
  f.sent = [];
  f.contentWindow = { postMessage(m) { f.sent.push(m); } };
  f.closest = () => panel;
  stage.appendChild(f);
  return f;
});
const panel = new El({ "data-document": "0" });
panel.children[".state"] = new El({});
panel.children[".aside"] = new El({});
panel.children["textarea"] = new El({});
const buttons = [done];
["approve", "changes", "open"].forEach((a) => {
  const b = new El({ "data-action": a, "data-document": "0" });
  panel.children["[data-action=" + a + "]"] = b; buttons.push(b);
});
panel.children[".stage iframe"] = frames[0];
const tab = new El({ role: "tab", "data-document": "0" });
const handlers = [];
const created = [];
const goLink = new El({ "data-document": "0" });
const openLine = new El({ "data-ids": '["q1"]' });
openLine.closest = () => panel;
const document = {
  body: new El({}), documentElement: { classList: { add() {} } },
  // A new frame holds a blank document until it loads: a message posted to it before then is lost.
  createElement(n) { const e = new El({ tag: n }); e.sent = []; e.contentWindow = { postMessage(m) { if (e.ready) e.sent.push(m); } }; created.push(e); return e; },
  createTextNode(text) { return { text }; },
  querySelectorAll(sel) {
    if (sel === "[role=tab]") return [tab];
    if (sel === "[role=tabpanel]") return [panel];
    if (sel === "[data-action]") return buttons;
    if (sel === "[data-go=first-question]") return [goLink];
    if (sel === ".open-questions[data-ids]") return scenario.openQuestion ? [openLine] : [];
    if (sel === ".stage iframe") return stage.kids.filter((k) => k.attrs.tag === undefined || k.attrs.tag === "iframe" || k.attrs.src !== undefined);
    return [];
  },
  getElementById() { return panel; },
  querySelector(sel) {
    return sel === "[data-action=done]" ? done : sel === ".done-note" ? new El({}) : sel === ".review-state" ? banner : null;
  },
};
const fetched = [];
const timers = [];
let answered = scenario.verdictStatus || 200;
function fetch(url, init) {
  fetched.push(url);
  if (/\/verdict$/.test(url)) return Promise.resolve({ status: answered, json: () => Promise.resolve({ type: "answered", documents: [] }) });
  return Promise.resolve({ status: 200, text: () => Promise.resolve(scenario.bar) });
}
const dropped = [];
const asked = [];
const window = { addEventListener(t, f) { if (t === "message") handlers.push(f); },
  ...(scenario.leave ? { compassWritten: () => 7, compassLeave(frame, written, go, stay) {
    asked.push([frames.indexOf(frame), written]);
    (scenario.leave === "stays" && asked.length === 1 ? stay : go)();
  } } : {}),
  compassDrop(frame) { dropped.push(created.indexOf(frame) >= 0 ? "new" : "old"); } };
vm.runInNewContext(script, { document, fetch, window, navigator: { userAgent: "x" }, location: { pathname: "/r/old/token", reload() {}, href: "" },
  Promise, JSON, Number, String, Math, RegExp, Array, Object, clearTimeout() {}, setTimeout(fn, delay) { timers.push({ fn, delay }); } });
const tick = () => new Promise((r) => setImmediate(r));
(async () => {
  const out = {};
  for (let i = 0; i < 4; i++) await tick();
  out.fetchedAtStart = fetched.filter((u) => !/verdict/.test(u)).length;
  out.timersAtStart = timers.map((t) => t.delay).filter((d) => d !== 5000);
  if (scenario.press) {
    buttons[1].listeners.click();
    for (let i = 0; i < 6; i++) await tick();
    out.sent = frames.map((f) => f.sent);
    out.banner = { state: banner.getAttribute("data-state"), text: banner.textContent };
    out.delays = timers.map((t) => t.delay);
  }
  if (scenario.apart) {
    const other = new El({ "data-document": "1" });
    other.hidden = true;
    frames[1].closest = () => other;
  }
  if (scenario.reload !== undefined) {
    const asker = frames[scenario.reload];
    for (const h of handlers) h({ source: scenario.reload === -1 ? {} : asker.contentWindow, data: { type: "compass-reload" } });
    out.acks = frames.map((f) => f.sent);
    out.afterAsk = { kids: stage.kids.length, hidden: created.map((c) => c.attrs.style || null), srcs: created.map((c) => c.attrs.src) };
    for (const step of scenario.during || []) {
      if (step.tour) for (const h of handlers) h({ source: frames[step.tour.from].contentWindow, data: Object.assign({ type: "compass-tour" }, step.tour) });
      if (step.question) goLink.listeners.click({});
      if (step.answer) { buttons[1].listeners.click(); for (let i = 0; i < 6; i++) await tick(); }
    }
    const got = (f) => f.sent.filter((m) => m.type !== "compass-reload-ack");
    out.during = { old: asker ? got(asker).slice() : [], next: created.length ? created[0].sent.slice() : [] };
    if (scenario.load !== false && created.length) {
      created[0].ready = true;
      created[0].listeners.load && created[0].listeners.load();
      out.afterLoad = { kids: stage.kids.map((k) => k.attrs.src), style: created[0].attrs.style || null, oldGone: stage.kids.indexOf(frames[scenario.reload]) < 0,
        inserts: created[0].inserts };
      out.delivered = { old: got(asker), next: created[0].sent };
      out.leave = { asked: asked.slice(), dropped: dropped.slice() };
      if (scenario.askAgain) {
        for (const h of handlers) h({ source: asker.contentWindow, data: { type: "compass-reload" } });
        out.askedAgain = { frames: created.length };
        created[1].ready = true;
        created[1].listeners.load();
        out.askedAgain.kids = stage.kids.length;
        out.askedAgain.oldGone = stage.kids.indexOf(asker) < 0;
      }
    } else if (created.length) {
      for (const t of timers.splice(0)) t.fn();
      out.afterTimeout = { kids: stage.kids.length, src: frames[scenario.reload].attrs.src, sent: got(asker).slice(),
        dropped: dropped.slice() };
      if (scenario.askAgain) {
        for (const h of handlers) h({ source: asker.contentWindow, data: { type: "compass-reload" } });
        out.askedAgain = { frames: created.length };
      }
      if (asker.onload) asker.onload();
      if (scenario.askAgain && created[1]) {
        out.askedAgain.held = got(asker).slice();
        created[1].ready = true;
        created[1].listeners.load();
        out.askedAgain.next = created[1].sent;
      }
      out.delivered = { old: got(asker) };
    }
  }
  console.log(JSON.stringify(out));
})();
"""


def run_bar(scenario):
    bar = web.bar_html("Ship it?", [{"title": "Plan", "page": None, "verdict": None}])
    env = dict(os.environ, BAR_SCRIPT=web.BAR_SCRIPT, SCENARIO=json.dumps({"bar": bar, "frames": ["/r/x/1/tok"], **scenario}))
    done = subprocess.run([shutil.which("node"), "-e", BAR_HARNESS], env=env, capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the bar script")
class BarAnswersAtOnce(unittest.TestCase):
    def test_an_accepted_answer_changes_the_bar_and_tells_every_page_frame_at_once(self):
        """Adversarial where: the character learns of the answer only when a stream message arrives."""
        out = run_bar({"start": "open", "press": True})
        self.assertEqual(out["sent"], [[{"type": "compass-answered", "verdict": "approved"}]])
        self.assertEqual(out["banner"]["state"], "saved")
        self.assertEqual(out["banner"]["text"], web.STATE_WORDS["saved"])

    def test_a_refused_answer_tells_no_frame(self):
        """Adversarial where: a 409 or 410 marks the answer saved."""
        out = run_bar({"start": "open", "press": True, "verdictStatus": 410})
        self.assertEqual(out["sent"], [[]])
        self.assertNotEqual(out["banner"]["state"], "saved")

    def test_the_bar_plans_a_look_at_the_service_in_every_state_that_has_not_ended(self):
        """Adversarial where: an idle review is never looked at again, so an answer taken or a done
        written elsewhere shows only after a reload."""
        for state in ("open", "saved", "acting"):
            self.assertEqual(run_bar({"start": state})["timersAtStart"], [3000], state)
        for state in ("working", "preparing"):
            self.assertGreaterEqual(run_bar({"start": state})["fetchedAtStart"], 1, state)
        for state in ("closed", "ready"):
            out = run_bar({"start": state})
            self.assertEqual((out["fetchedAtStart"], out["timersAtStart"]), (0, []), state)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the bar script")
class BarSwapsTheFrame(unittest.TestCase):
    def test_the_new_page_loads_hidden_and_takes_the_old_one_s_place_once_loaded(self):
        """Adversarial where: the old frame goes before the new one has loaded, or the new one is shown at once."""
        out = run_bar({"start": "closed", "reload": 0})
        self.assertEqual(out["acks"], [[{"type": "compass-reload-ack"}]])
        self.assertEqual(out["afterAsk"]["kids"], 2, "the old frame stays until the new one loads")
        self.assertIn("visibility:hidden", out["afterAsk"]["hidden"][0])
        self.assertEqual(out["afterAsk"]["srcs"], ["/r/x/1/tok"])
        self.assertEqual(out["afterLoad"]["kids"], ["/r/x/1/tok"])
        self.assertTrue(out["afterLoad"]["oldGone"])
        self.assertIsNone(out["afterLoad"]["style"])
        self.assertEqual(out["afterLoad"]["inserts"], 1, "a frame moved in the document loads its page again")

    def test_a_page_that_never_loads_leaves_the_old_frame_and_reloads_it(self):
        """Adversarial where: a failed load leaves the stage showing a hidden frame for ever."""
        out = run_bar({"start": "closed", "reload": 0, "load": False})
        self.assertEqual(out["afterTimeout"]["kids"], 1)

    def test_the_stream_opened_for_a_page_that_never_loads_is_dropped_with_it(self):
        """Adversarial where: the new copy asked the bar for its stream and was
        removed, and the connection stays open for the life of the tab."""
        out = run_bar({"start": "closed", "reload": 0, "load": False})
        self.assertEqual(out["afterTimeout"]["dropped"], ["new"])

    def test_a_page_on_which_something_was_written_stays_and_gets_a_later_copy(self):
        """Adversarial where: the new copy takes the place of words that wait, or the page that
        stayed is refused the copy it asks for next."""
        out = run_bar({"start": "closed", "reload": 0, "leave": "stays", "askAgain": True})
        self.assertEqual(out["leave"], {"asked": [[0, 7]], "dropped": ["new"]})
        self.assertEqual((out["afterLoad"]["kids"], out["afterLoad"]["oldGone"]), (["/r/x/1/tok"], False))
        self.assertEqual(out["askedAgain"], {"frames": 2, "kids": 1, "oldGone": True})

    def test_a_step_that_waited_for_a_copy_that_was_dropped_reaches_the_page_that_stayed(self):
        out = run_bar({**TWO_PAGES, "leave": "stays", "during": [TOUR_STEP]})
        self.assertEqual(out["delivered"]["old"], [TOUR_AT])

    def test_a_page_with_something_written_is_not_reloaded_when_its_new_copy_never_loads(self):
        """Adversarial where: the wait for the copy ends, and the old page is loaded again over
        words that are only on it."""
        out = run_bar({**TWO_PAGES, "load": False, "leave": "stays", "during": [TOUR_STEP]})
        self.assertEqual((out["afterTimeout"]["kids"], out["afterTimeout"]["dropped"]), (2, ["new"]))
        self.assertEqual(out["afterTimeout"]["sent"], [TOUR_AT], "the page that stays is told at once")

    def test_a_window_that_is_not_a_page_frame_gets_no_swap(self):
        out = run_bar({"start": "closed", "reload": -1})
        self.assertEqual(out["afterAsk"]["kids"], 1)
        self.assertEqual(out["afterAsk"]["srcs"], [])


TOUR_STEP = {"tour": {"from": 0, "document": 1, "order": 3}}
TOUR_AT = {"type": "compass-tour-at", "order": 3}
TWO_PAGES = {"start": "closed", "frames": ["/r/x/0/tok", "/r/x/1/tok"], "reload": 1}


@unittest.skipUnless(shutil.which("node"), "node is needed to run the bar script")
class APageThatSwitchesTheDocument(unittest.TestCase):
    def test_a_tour_step_from_a_page_that_is_not_shown_changes_nothing(self):
        """Adversarial where: a hidden page's script brings another document
        under the human's pointer."""
        out = run_bar({"start": "open", "apart": True, "frames": ["/r/x/0/tok", "/r/x/1/tok"], "reload": 0,
                       "during": [{"tour": {"from": 1, "document": 0, "order": 2}}]})
        self.assertEqual(out["delivered"]["next"], [])


@unittest.skipUnless(shutil.which("node"), "node is needed to run the bar script")
class MessagesDuringASwap(unittest.TestCase):
    def test_a_tour_step_sent_while_the_new_page_loads_reaches_the_new_page(self):
        """Adversarial where: the step goes to the old frame, which is removed a moment later."""
        out = run_bar({**TWO_PAGES, "during": [TOUR_STEP]})
        self.assertEqual(out["during"], {"old": [], "next": []}, "the step waits for the new page")
        self.assertEqual(out["delivered"], {"old": [], "next": [TOUR_AT]})

    def test_steps_sent_during_a_swap_arrive_in_the_order_sent(self):
        later = {"tour": {"from": 0, "document": 1, "order": 5}}
        out = run_bar({**TWO_PAGES, "during": [TOUR_STEP, later]})
        self.assertEqual(out["delivered"]["next"], [TOUR_AT, {"type": "compass-tour-at", "order": 5}])

    def test_a_question_to_go_to_while_the_new_page_loads_reaches_the_new_page(self):
        """Adversarial where: the link scrolls a page that is about to be replaced."""
        out = run_bar({"start": "closed", "reload": 0, "openQuestion": True, "during": [{"question": True}]})
        self.assertEqual(out["delivered"]["next"], [{"type": "compass-question-go", "id": "q1"}])

    def test_an_answer_accepted_during_a_swap_is_told_to_the_page_on_screen_and_to_the_new_one(self):
        """Adversarial where: the new page, built before the answer, is never told of it."""
        answered = {"type": "compass-answered", "verdict": "approved"}
        out = run_bar({"start": "open", "reload": 0, "during": [{"answer": True}]})
        self.assertEqual(out["during"]["old"], [answered])
        self.assertEqual(out["delivered"]["next"][-1], answered)

    def test_a_new_page_that_never_loads_leaves_the_step_to_the_old_one_once_it_has_reloaded(self):
        """Adversarial where: the step is dropped with the frame that failed, or sent into the reload."""
        out = run_bar({**TWO_PAGES, "load": False, "during": [TOUR_STEP]})
        self.assertEqual(out["afterTimeout"]["sent"], [], "nothing is sent to a page that is loading")
        self.assertEqual(out["delivered"]["old"], [TOUR_AT])

    def test_a_page_that_asks_again_while_it_reloads_gets_its_new_copy_and_the_waiting_step(self):
        """Adversarial where: the request is acknowledged and dropped, so the page stays stale for ever."""
        out = run_bar({**TWO_PAGES, "load": False, "during": [TOUR_STEP], "askAgain": True})
        self.assertEqual(out["askedAgain"], {"frames": 2, "held": [], "next": [TOUR_AT]})


if __name__ == "__main__":
    unittest.main()
