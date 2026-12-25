"""What the review bar does with a save of a page that the service did not store.

The bar (`web.RELAY_SCRIPT`) posts what a page writes. A post that was not stored is
posted again after growing waits until it is stored or the page writes the same thing
again; a page whose file changed loads again once nothing it wrote waits; and words the
service goes on refusing are told in the page. The script runs under Node with the script
of a served page (`tests/page_in_bar.py`), first on answers the test gives, then on those
of a running service.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402
from tests.test_review_notes import make_message, make_note  # noqa: E402
from tests.test_review_serve import PAGE_INDEX, ServeProject  # noqa: E402

NODE = shutil.which("node")
NOT_SAVED = "Your notes are not saved yet. Compass keeps trying. Leave this tab open."
ANSWER_NOT_SAVED = "Your answer is not saved yet. Compass keeps trying. Leave this tab open."
NEW_VERSION = "New version ready. It loads when you stop typing."
NO_SERVICE = "not saved: run compass review --serve"

HARNESS = PAGE_IN_BAR + r"""
let refused = {};
const posted = [];
let barTypes = null;
const page = pageInBar({ barLate: true, host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT, state: { page: "" },
  fetch: (url, init) => {
    if (url === "/ping") return "ping" in refused ? Promise.reject(new TypeError("Failed to fetch")) : Promise.resolve({ ok: true });
    const message = JSON.parse(init.body);
    posted.push(message);
    const status = message.type in refused ? refused[message.type] : 200;
    if (status === "cut") return Promise.resolve({ status: 200, ok: true, json: () => Promise.reject(new SyntaxError("cut off")) });
    if (status === "slow") return new Promise((r) => setTimeout(r, 20)).then(() => ({ status: 200, ok: true, json: () => Promise.resolve({}) }));
    if (status === 0) return Promise.reject(new TypeError("Failed to fetch"));
    const answer = status === 200 ? { type: "saved", rev: "rev" in message ? message.rev : null } : { error: "refused" };
    return Promise.resolve({ status, ok: status === 200, json: () => Promise.resolve(answer) });
  } });
page.barWindow.CompassNotes = { watchTyping(document, tell) { barTypes = tell; } };
page.startBar();
(async () => {
  await settle();
  const seen = [];
  const went = [];
  let written = 0;
  let during = null;
  for (const step of JSON.parse(process.env.STEPS)) {
    const from = posted.length;
    if (step.refuse) refused = step.refuse;
    if (step.post) page.layer.post(step.post);
    if (step.stream) page.sources[0].onmessage({ data: JSON.stringify(step.stream) });
    if (step.drop) page.sources[0].onerror();
    if (step.back) page.sources[0].onopen();
    if (step.leave) page.leave();
    if (step.sleep) await new Promise((r) => setTimeout(r, step.sleep));
    if (step.asked) written = page.barWindow.compassWritten(page.frame);
    if (step.swap) {
      page.barWindow.compassLeave(page.frame, written, (field) => went.push("goes", ...(field ? [field] : [])), () => went.push("stays"));
      if (step.late) page.layer.post(step.late);
      await new Promise((r) => setImmediate(() => setImmediate(r)));
      during = page.input("keydown");
    }
    if ("types" in step) page.types(step.types);
    if ("barTypes" in step) barTypes(step.barTypes);
    if (step.focusBar) page.barListeners.focusin({ target: { localName: step.focusBar } });
    if (step.wait) for (const timer of page.barTimers.splice(0)) timer.fn();
    if (step.drop_page) page.barWindow.compassDrop(page.frame);
    await settle();
    seen.push({ went: went.splice(0), during, input: page.input("keydown"), line: page.line && page.line.textContent, posted: posted.slice(from), box: page.box(), waits: page.barTimers.map((t) => t.ms),
      reloads: page.toBar.filter((m) => m.type === "compass-reload").length,
      drafts: page.delivered.filter((m) => m.type === "draft-saved").map((m) => [m.note, m.rev]),
      saved: page.delivered.filter((m) => m.type === "saved").map((m) => m.rev) });
  }
  console.log(JSON.stringify(seen));
})();
"""


def scripts(**more):
    return dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT, **more)


def run_steps(*steps):
    done = subprocess.run([NODE, "-e", HARNESS], env=scripts(STEPS=json.dumps(steps)), capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def notes(rev):
    return {"post": {"type": "notes", "rev": rev, "notes": []}}


def answer(key, text, kind="answer"):
    if kind == "widget":
        return {"post": {"type": "widget", "record": {"type": "text", "id": key, "text": text}}}
    return {"post": {"type": "answer", "id": key, "text": text, "choice": None}}


DRAFT = {"post": {"type": "draft", "note": "n1", "text": "half typed"}}
CHANGED = {"stream": {"type": "page-changed"}}
WAIT = {"wait": True}


def refuse(step, **statuses):
    return {**step, "refuse": statuses}


@unittest.skipUnless(NODE, "node is needed to run the bar's script")
class TakenAway(unittest.TestCase):
    """The new copy of a changed page takes the old one's place only when nothing was written since."""

    def test_a_page_on_which_nothing_was_written_goes(self):
        *_, swap = run_steps(notes(1), {"asked": True}, {"swap": True})
        self.assertEqual((swap["went"], swap["reloads"]), (["goes"], 0))
        self.assertFalse(swap["during"], "it takes no input while the bar decides")

    def test_a_page_with_something_written_stays_and_asks_again_once_that_is_saved(self):
        """Adversarial where: only what waits counts, so words that were saved after the new
        copy was made are in the file and not on the page."""
        *_, saved, swap = run_steps({"asked": True}, notes(1), {"swap": True})
        self.assertEqual((swap["went"], swap["reloads"], swap["input"]), (["stays"], 1, True))
        *_, swap, again = run_steps({"asked": True}, refuse(notes(1), notes=503), {"swap": True}, refuse(WAIT))
        self.assertEqual((swap["went"], swap["reloads"], again["reloads"], again["saved"]), (["stays"], 0, 1, [1]))

    def test_words_that_are_on_their_way_to_the_bar_when_it_decides_are_seen(self):
        *_, swap = run_steps({"asked": True}, {"swap": True, "late": notes(1)["post"]})
        self.assertEqual((swap["went"], swap["input"], swap["saved"], swap["reloads"]), (["stays"], True, [1], 1))

    def test_a_copy_asked_for_while_a_save_is_on_its_way_does_not_take_the_page_away(self):
        """Adversarial where: the copy is made before the words are stored, and they are stored
        by the time it has loaded, so they are in the file and not on the page."""
        *_, swap = run_steps(refuse(notes(1), notes="slow"), {"asked": True}, {"sleep": 40}, {"swap": True})
        self.assertEqual(swap["went"], ["stays"])

    def test_a_page_on_which_the_person_types_stays_until_that_stops(self):
        """Adversarial where: all is stored, so the copy takes the place between two letters."""
        *_, swap, stopped = run_steps({"asked": True}, {"types": True}, {"swap": True}, {"types": False})
        self.assertEqual((swap["went"], swap["reloads"], swap["line"]), (["stays"], 0, NEW_VERSION))
        self.assertEqual((stopped["reloads"], stopped["line"]), (1, None))

    def test_a_page_kept_while_the_service_is_away_goes_once_it_is_back(self):
        *_, swap, back = run_steps({"asked": True}, {"drop": True}, {"swap": True}, {"back": True})
        self.assertEqual((swap["went"], swap["reloads"], back["reloads"]), (["stays"], 0, 1))

    def test_a_page_that_does_not_answer_is_judged_after_a_moment(self):
        """Adversarial where: a page of an older version never says it is ready, so it never goes."""
        *_, gone, swap = run_steps({"asked": True}, {"leave": True}, {"swap": True})
        self.assertEqual(swap["went"], ["goes"])


@unittest.skipUnless(NODE, "node is needed to run the bar's script")
class NotUnderTheHands(unittest.TestCase):
    """A changed page waits for as long as the person types, on it or in the bar."""

    def test_a_changed_page_waits_while_the_person_types_and_the_bar_says_so(self):
        """Adversarial where: the page is asked to load again as soon as all is stored."""
        types, changed, saved, stopped = run_steps({"types": True}, CHANGED, notes(1), {"types": False})
        self.assertIsNone(types["line"], "nothing waits yet")
        self.assertEqual([(s["reloads"], s["line"]) for s in (changed, saved, stopped)],
                         [(0, NEW_VERSION), (0, NEW_VERSION), (1, None)])

    def test_words_that_are_not_stored_still_hold_the_page_once_the_typing_stops(self):
        steps = run_steps({"types": True}, refuse(notes(1), notes=503), CHANGED, {"types": False}, refuse(WAIT))
        self.assertEqual([s["reloads"] for s in steps], [0, 0, 0, 0, 1])
        self.assertEqual({s["line"] for s in steps}, {None}, "the line promises no load that the save holds back")

    def test_typing_in_the_box_of_the_bar_holds_the_page_too(self):
        steps = run_steps({"barTypes": True}, CHANGED, {"types": True}, {"types": False}, {"barTypes": False})
        self.assertEqual([s["reloads"] for s in steps], [0, 0, 0, 0, 1])
        self.assertEqual([s["line"] for s in steps], [None, NEW_VERSION, NEW_VERSION, NEW_VERSION, None])

    def test_a_field_of_the_page_is_left_when_a_control_of_the_bar_takes_the_focus(self):
        """Adversarial where: the field keeps the focus inside its frame, so the page never says it was left."""
        *_, frame, button = run_steps({"types": True}, CHANGED, {"focusBar": "iframe"}, {"focusBar": "button"})
        self.assertEqual((frame["reloads"], button["reloads"]), (0, 1))

    def test_a_page_that_is_gone_leaves_no_line(self):
        *_, gone = run_steps({"types": True}, CHANGED, {"leave": True})
        self.assertIsNone(gone["line"])


@unittest.skipUnless(NODE, "node is needed to run the bar's script")
class SaveAgain(unittest.TestCase):
    def test_a_changed_page_loads_again_once_its_failed_notes_are_stored(self):
        """Adversarial where: the save failed, a draft after it is saved and the page
        changed: nothing posts the notes again, so the page stays old for good."""
        for status in (0, 409, 503):
            with self.subTest(status):
                failed, draft, changed, again = run_steps(refuse(notes(1), notes=status), DRAFT, CHANGED, refuse(WAIT))
                self.assertEqual([failed["reloads"], draft["reloads"], changed["reloads"]], [0, 0, 0])
                self.assertEqual([m["rev"] for m in again["posted"]], [1])
                self.assertEqual((again["reloads"], again["saved"], again["box"], again["waits"]), (1, [1], None, []))

    def test_notes_that_stay_refused_are_tried_after_growing_waits_and_the_page_says_so(self):
        """Adversarial where: the box goes away with the next thing that is saved, the
        wait grows without end, or the bar posts as fast as it is refused."""
        steps = run_steps(refuse(notes(1), notes=409), CHANGED, *[WAIT] * 7, DRAFT, refuse(WAIT))
        self.assertEqual([s["waits"] for s in steps[:-1]],
                         [[1000], [1000], [2000], [4000], [8000], [16000], [30000], [30000], [30000], [30000]])
        self.assertEqual([s["box"] for s in steps], [None, None, *[NOT_SAVED] * 8, None])
        self.assertEqual([s["reloads"] for s in steps], [0] * 10 + [1])

    def test_a_service_that_does_not_answer_is_named_until_it_answers_and_refuses(self):
        steps = run_steps(refuse(notes(1), notes=0), WAIT, refuse(WAIT, notes=503), refuse(WAIT, notes=0), refuse(WAIT))
        self.assertEqual([s["box"] for s in steps], [NO_SERVICE, NO_SERVICE, NOT_SAVED, NO_SERVICE, None])

    def test_a_stored_save_whose_answer_was_cut_off_is_made_again(self):
        """Adversarial where: the page never hears that the save was stored and says
        Saving for good, or loads again before it knows."""
        cut, changed, again = run_steps({**notes(1), "refuse": {"notes": "cut"}}, CHANGED, refuse(WAIT))
        self.assertEqual((cut["saved"], changed["reloads"]), ([], 0))
        self.assertEqual((again["saved"], again["reloads"]), ([1], 1))

    def test_older_notes_are_not_posted_again_after_newer_ones(self):
        """Adversarial where: the save that failed is stored over the one after it."""
        for refused in ({}, {"notes": 503}):
            with self.subTest(refused):
                _, _, again = run_steps(refuse(notes(1), notes=503), refuse(notes(2), **refused), refuse(WAIT))
                self.assertEqual([m["rev"] for m in again["posted"]], [2] if refused else [])

    def test_each_answer_is_kept_until_it_is_stored_or_given_again(self):
        """Adversarial where: another answer that is saved says that this one is too, or
        an old answer is stored over the new one, as an answer or as a widget."""
        for kind in ("answer", "widget"):
            with self.subTest(kind):
                steps = run_steps(refuse(answer("q1", "one", kind), **{kind: 503}), refuse(answer("q2", "two")), CHANGED,
                                  WAIT)
                self.assertEqual([s["reloads"] for s in steps], [0, 0, 0, 1])
                self.assertEqual(len(steps[-1]["posted"]), 1)
                steps = run_steps(refuse(answer("q1", "one"), answer=503), refuse(answer("q1", "new", kind)), CHANGED, WAIT)
                self.assertEqual(([s["reloads"] for s in steps], steps[-1]["posted"]), ([0, 0, 1, 1], []))
        *_, last = run_steps(refuse(answer("q1", "one"), answer=409), WAIT)
        self.assertEqual(last["box"], ANSWER_NOT_SAVED)

    def test_a_failed_draft_is_saved_again_unless_its_note_was_typed_in_since(self):
        failed, changed, again = run_steps(refuse(DRAFT, draft=503), CHANGED, refuse(WAIT))
        self.assertEqual((failed["reloads"], changed["reloads"], len(again["posted"]), again["reloads"]), (0, 0, 1, 1))
        *_, again = run_steps(refuse(DRAFT, draft=503), refuse({"post": {**DRAFT["post"], "text": ""}}), WAIT)
        self.assertEqual(again["posted"], [], "the text was said, and is not half typed again")
        *_, again = run_steps(refuse(DRAFT, draft=503), refuse(notes(1)), WAIT)
        self.assertEqual([m["text"] for m in again["posted"]], ["half typed"])

    def test_a_failed_send_leaves_no_box_and_holds_no_page_once_the_service_answers(self):
        """Adversarial where: all is saved, and the box says for good that nothing is, the
        changed page stays old, or it loads again from a service that is away."""
        send = {"post": {"type": "send", "n": 1, "notes": []}}
        failed, changed = run_steps(refuse(send, send=503), CHANGED)
        self.assertEqual((failed["box"], changed["reloads"]), (None, 1))
        steps = run_steps(refuse(send, send=0, ping=0), CHANGED, WAIT, WAIT, refuse(WAIT))
        self.assertEqual([s["box"] for s in steps], [NO_SERVICE] * 4 + [None])
        self.assertEqual([s["waits"] for s in steps], [[1000], [1000], [2000], [4000], []])
        self.assertEqual([s["reloads"] for s in steps], [0, 0, 0, 0, 1])
        steps = run_steps(refuse(notes(1), notes=503), refuse(send, send=503, notes=503), CHANGED, refuse(WAIT))
        self.assertEqual([(s["box"], s["reloads"]) for s in steps], [(NO_SERVICE, 0)] * 3 + [(None, 1)])

    def test_a_page_that_goes_while_the_service_is_asked_for_is_asked_for_no_more(self):
        """Adversarial where: the question that is out asks again for a page that is gone, for
        as long as the service is away."""
        send = {"post": {"type": "send", "n": 1, "notes": []}}
        *_, gone, later = run_steps(refuse(send, send=0, ping=0), {"wait": True, "drop_page": True}, WAIT)
        self.assertEqual((gone["waits"], later["waits"]), ([], []))

    def test_a_page_is_told_which_text_of_a_note_is_stored(self):
        """Adversarial where: a refused text is told as stored, or its number is taken for that of a save of notes."""
        def draft(text, rev):
            return {"post": {"type": "draft", "note": "n1", "text": text, "rev": rev}}
        stored, refused, again = run_steps(draft("wa", 1), refuse(draft("water", 2), draft=503), refuse(WAIT))
        self.assertEqual([s["drafts"] for s in (stored, refused, again)], [[["n1", 1]], [["n1", 1]], [["n1", 1], ["n1", 2]]])
        self.assertEqual(again["saved"], [])

    def test_a_send_is_not_pressed_again_by_itself_and_a_closed_review_is_not_asked_again(self):
        """Adversarial where: the send the page told as failed goes out later, beside
        the one the human pressed again."""
        send = {"post": {"type": "send", "n": 1, "notes": []}}
        self.assertEqual(run_steps(refuse(send, send=503))[0]["waits"], [])
        self.assertEqual(run_steps(refuse(notes(1), notes=410))[0]["waits"], [])

    def test_a_service_that_is_back_is_given_the_notes_at_once(self):
        steps = run_steps(refuse(notes(1), notes=0), WAIT, WAIT, {"drop": True}, refuse({"back": True}), WAIT)
        self.assertEqual([m["rev"] for m in steps[4]["posted"]], [1])
        self.assertEqual((steps[4]["waits"], steps[4]["box"], steps[5]["posted"]), ([], None, []))

    def test_a_page_that_is_gone_posts_nothing_more(self):
        """Adversarial where: the answer to a page that was left says to the next page
        in the frame that its own notes are saved."""
        *_, gone, later = run_steps(refuse(notes(1), notes=503), {"leave": True}, refuse(WAIT))
        self.assertEqual((later["posted"], later["saved"]), ([], []))


HTTP_HARNESS = PAGE_IN_BAR + r"""
const fs = require("fs");
const { BASE, ADDRESS, STATE, NOTES_FILE, PAGE_FILE, NOTE } = process.env;
const real = (url) => BASE + url.replace("/r/abc/1/" + "a".repeat(64), ADDRESS);
const answers = [];
class Stream {
  constructor(url) {
    this.stop = new AbortController();
    this.read(url).catch(() => {});
  }
  async read(url) {
    const response = await fetch(real(url), { signal: this.stop.signal });
    this.onopen();
    let text = "";
    for await (const part of response.body) {
      text += Buffer.from(part).toString("utf8");
      const events = text.split("\n\n");
      text = events.pop();
      for (const event of events) {
        const data = event.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5)).join("\n");
        if (data) this.onmessage({ data });
      }
    }
  }
  close() { this.stop.abort(); }
}
const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT, state: JSON.parse(STATE),
  barClock: true, EventSource: Stream,
  fetch: async (url, init) => {
    const response = await fetch(real(url), { ...init, headers: { ...init.headers, Origin: BASE } });
    answers.push([JSON.parse(init.body).type, response.status]);
    return response;
  } });
const until = async (what, isTrue) => {
  for (let i = 0; i < 1500; i++) {
    if (isTrue()) return;
    await new Promise((r) => setTimeout(r, 20));
  }
  throw new Error("not seen: " + what + " " + JSON.stringify({ answers, box: page.box(), told: page.delivered }));
};
const count = (type, ok) => answers.filter(([t, s]) => t === type && (s === 200) === ok).length;
const reloads = () => page.toBar.filter((m) => m.type === "compass-reload").length;
(async () => {
  await until("the stream", () => page.delivered.length > 0);
  const whole = fs.readFileSync(NOTES_FILE, "utf8");
  fs.writeFileSync(NOTES_FILE, "{torn");
  page.layer.post({ type: "notes", rev: 1, notes: [JSON.parse(NOTE)] });
  await until("a refused save", () => count("notes", false) === 1);
  fs.writeFileSync(NOTES_FILE, whole);
  page.layer.post({ type: "draft", note: "n0", text: "half typed" });
  await until("the saved draft", () => count("draft", true) === 1);
  const held = fs.readFileSync(NOTES_FILE, "utf8");
  fs.writeFileSync(NOTES_FILE, "{torn");
  fs.appendFileSync(PAGE_FILE, "<!-- changed -->");
  await until("the change", () => page.delivered.some((m) => m.type === "page" && m.state === "stale"));
  await until("the words that say the notes are not saved", () => page.box() !== null);
  const refused = { box: page.box(), reloads: reloads() };
  fs.writeFileSync(NOTES_FILE, held);
  await until("the reload", () => reloads() === 1);
  console.log(JSON.stringify({ refused, box: page.box(), statuses: answers }));
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(NODE, "node is needed to run the bar's script")
class SaveAgainOverHttp(ServeProject):
    def test_notes_the_service_refused_are_stored_and_then_the_changed_page_loads_again(self):
        """Adversarial where: the page asks to load again before the service holds the
        words, or never does."""
        service = self.serve(own=True)
        state = self.page_state(self.get_page(service)[2])
        note = make_note("n1", quote="mine", messages=[make_message("human", "my words", 2)])
        self.write_notes(self.rid, [make_note("n0")], index=PAGE_INDEX, file="specs/SPEC-001-x.html")
        request = reviewlib.read_json(self.request_path(self.rid))
        page_file = reviewlib.locate(service.vault, request)[1][PAGE_INDEX][1]
        done = subprocess.run([NODE, "-e", HTTP_HARNESS], capture_output=True, text=True, encoding="utf-8", timeout=120,
                              env=scripts(BASE=f"http://127.0.0.1:{service.port}", ADDRESS=self.path(), STATE=json.dumps(state),
                                          NOTES_FILE=str(reviewlib.notes_path(self.request_path(self.rid), PAGE_INDEX)),
                                          PAGE_FILE=str(page_file), NOTE=json.dumps(note)))
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertEqual((out["refused"], out["box"]), ({"box": NOT_SAVED, "reloads": 0}, None))
        body = self.notes_body()
        self.assertEqual([[m["text"] for m in n["messages"]] for n in body["notes"] if n["anchor"]["quote"] == "mine"],
                         [["my words"]])
        self.assertEqual(body["drafts"], {"n0": "half typed"})


if __name__ == "__main__":
    unittest.main()
