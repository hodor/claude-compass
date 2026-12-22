// Tests that the review layer shows the look and words of the state the page is in: it asks the
// review state list (machine.js) for the loudest state of the parts it knows, plays the look of the
// event that caused a change once, and settles into the state's look.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const COMPASS_REVIEW = path.join(__dirname, "..", "compass-review");
const characterModule = require(path.join(COMPASS_REVIEW, "character.js"));
const machine = require(path.join(COMPASS_REVIEW, "machine.js"));
const notes = require(path.join(COMPASS_REVIEW, "notes.js"));

const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

const M = machine.MACHINE;
const WORDS = Object.fromEntries([...M.states, ...M.events].map((i) => [i.look, i.message]));
const WORKING = { state: "working", text: "Revising", step: null, of: null };
const DONE = { state: "done", text: "Done", step: null, of: null, after_send: 1 };
const TEXT = "The p99 target looks too low for checkout during the sale window";

function mounted({ saved = {}, sends = 0, finished = false, hostFlags = {}, extra = {} } = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const waiting = [];
  const timer = {
    set(fn) { const w = { fn, live: true }; waiting.push(w); return w; },
    clear(w) { if (w) w.live = false; },
  };
  const character = { ...characterModule, create: (options) => characterModule.create({ ...options, timer }) };
  const card = {
    id: "c1", title: "Latency budget", text: TEXT, box: { x: 0, y: 0, w: 700, h: 400 },
    runs: [{ start: 0, end: TEXT.length, box: { x: 0, y: 0, w: 700, h: 40 } }], elements: [], blocks: [],
  };
  const page = { slides: [{ id: "s1", title: "Budget", number: 1, cards: [card] }] };
  const host = Object.assign(kit.makeHost(), hostFlags);
  const clock = kit.makeClock(Date.UTC(2026, 11, 19, 12, 0, 0), 1000);
  const layer = notes.mount({
    doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {},
    character, machine, saved, sends, finished, ...extra,
  });
  const figure = () => kit.descendants(doc.body).find((e) => e.classList.contains("cn-character"));
  const art = () => kit.descendants(figure()).find((e) => e.getAttribute("class") === "cn-character-art");
  return {
    doc, root, host, layer,
    look: () => figure().getAttribute("data-look"),
    title: () => art().getAttribute("title"),
    said: () => {
      const m = kit.descendants(doc.body).filter((e) => e.classList.contains("cn-character-message") && !kit.isHidden(e));
      return m.length ? kit.visibleText(m[0]) : null;
    },
    settle() { for (const w of waiting.filter((x) => x.live)) { w.live = false; w.fn(); } },
    press() {
      const button = kit.descendants(doc.body).find((e) => e.localName === "button" && /^Send to Compass/.test(kit.visibleText(e)));
      assert.ok(button, "the Send button is drawn");
      button.click();
    },
    mark() {
      const id = layer.draw({ cardId: "c1", area: { x: 10, y: 10, w: 100, h: 20 }, kind: "good" });
      layer.say(id, "mark");
    },
  };
}

describe("the character after the human answers", () => {
  it("shows the answer saved, then taken, each with its own look and words", () => {
    /** Adversarial where: the character keeps saying the review is open or ready after an answer,
     *  or an answer nobody took reads like one Compass is acting on. */
    const ctx = mounted();
    ctx.layer.receive({ type: "answer-state", state: "saved_waiting", answers: 1 });
    assert.equal(ctx.look(), "event_answer_answer_written");
    assert.equal(ctx.said(), WORDS.event_answer_answer_written);
    ctx.settle();
    assert.equal(ctx.look(), "state_answer_saved_waiting");
    ctx.layer.receive({ type: "answer-state", state: "taken", answers: 1 });
    assert.equal(ctx.look(), "event_answer_waiter_takes_answer");
    ctx.settle();
    assert.equal(ctx.look(), "state_answer_taken");
    assert.notEqual(WORDS.state_answer_saved_waiting, WORDS.state_answer_taken);
  });

  it("shows the states of a page that opens with an answer waiting", () => {
    for (const [answer, look] of [["saved_waiting", "state_answer_saved_waiting"], ["taken", "state_answer_taken"]]) {
      const ctx = mounted({ extra: { answer, answers: 1 } });
      assert.equal(ctx.look(), look, answer);
      assert.equal(ctx.said(), WORDS[look]);
    }
  });

  it("takes the click's local mark only from idle, and the service's reading after it", () => {
    /** Adversarial where: the mark made at the click puts a saved look over a taken state. */
    const ctx = mounted();
    ctx.layer.receive({ type: "answer-state", state: "saved_waiting", local: true });
    ctx.settle();
    assert.equal(ctx.look(), "state_answer_saved_waiting");
    ctx.layer.receive({ type: "answer-state", state: "taken", answers: 1 });
    ctx.layer.receive({ type: "answer-state", state: "saved_waiting", local: true });
    ctx.settle();
    assert.equal(ctx.look(), "state_answer_taken");
  });

  it("does not show an earlier round's done over a new answer", () => {
    /** Adversarial where: an old done turns the figure to done the moment an answer is given. */
    const ctx = mounted({ sends: 1, saved: { status: DONE } });
    ctx.settle();
    assert.equal(ctx.look(), "state_send_done");
    ctx.layer.receive({ type: "answer-state", state: "saved_waiting", answers: 1 });
    ctx.settle();
    assert.equal(ctx.look(), "state_answer_saved_waiting");
    ctx.layer.receive({ type: "status", status: { ...DONE, after_answers: 0 } });
    ctx.settle();
    assert.equal(ctx.look(), "state_answer_saved_waiting");
  });

  it("ignores a done that does not count the newest answer and takes one that does", () => {
    const ctx = mounted();
    ctx.layer.receive({ type: "answer-state", state: "taken", answers: 2 });
    ctx.layer.receive({ type: "status", status: { ...DONE, after_answers: 1 } });
    ctx.settle();
    assert.equal(ctx.look(), "state_answer_taken");
    ctx.layer.receive({ type: "status", status: { ...DONE, after_answers: 2 } });
    ctx.layer.receive({ type: "answer-state", state: "idle", answers: 2 });
    ctx.settle();
    assert.equal(ctx.look(), "state_send_done");
  });

  it("refuses an unknown state, and an answer message after the review finished", () => {
    const ctx = mounted();
    ctx.layer.receive({ type: "answer-state", state: "sideways" });
    assert.equal(ctx.look(), "state_lifecycle_open");
    ctx.layer.receive({ type: "finished" });
    ctx.settle();
    ctx.layer.receive({ type: "answer-state", state: "taken", answers: 1 });
    ctx.settle();
    assert.equal(ctx.look(), "state_lifecycle_closed");
  });

  it("shows Review finished for a finished review, and the page's reloading words over an answer", () => {
    const done = mounted({ finished: true });
    assert.equal(done.look(), "state_lifecycle_closed");
    assert.match(done.said(), /^Review finished/);
    assert.doesNotMatch(done.said(), /Ready for you/);
    const ctx = mounted();
    ctx.layer.receive({ type: "answer-state", state: "taken", answers: 1 });
    ctx.layer.receive({ type: "page", state: "reloading" });
    ctx.settle();
    assert.equal(ctx.look(), "state_page_reloading");
    assert.equal(ctx.said(), WORDS.event_page_reload_when_quiet);
  });
});
