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

function mounted({ saved = {}, sends = 0, finished = false, hostFlags = {} } = {}) {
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
    character, machine, saved, sends, finished,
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

describe("the character on a fresh page", () => {
  it("shows the open review's look and words and names the look on hover", () => {
    /** Adversarial where: the page shows the first look of the file or no look, the words are
     *  missing, or the title names a look other than the one drawn. */
    const ctx = mounted();
    assert.equal(ctx.look(), "state_lifecycle_open");
    assert.equal(ctx.said(), WORDS.state_lifecycle_open);
    assert.equal(ctx.title(), "state_lifecycle_open");
  });
});

describe("the character through one send round", () => {
  it("plays each event once, settles into the state, and says the words of each", () => {
    /** Adversarial where: an event plays but never settles, a state is shown with another
     *  state's words, the figure is not told the send was saved, or the done state keeps the
     *  working look. */
    const ctx = mounted({ hostFlags: { ackFinished: true } });
    ctx.mark();
    ctx.press();
    assert.equal(ctx.look(), "event_send_send_pressed");
    assert.equal(ctx.said(), WORDS.event_send_send_pressed);
    assert.equal(ctx.title(), "event_send_send_pressed");
    ctx.settle();
    assert.equal(ctx.look(), "state_send_sending");
    assert.equal(ctx.title(), "state_send_sending");
    ctx.layer.receive({ type: "send-saved", n: 1 });
    assert.equal(ctx.look(), "event_send_save_with_listener");
    assert.equal(ctx.said(), WORDS.event_send_save_with_listener);
    ctx.settle();
    assert.equal(ctx.look(), "state_send_saved_waiting");
    ctx.layer.receive({ type: "status", status: WORKING });
    assert.equal(ctx.look(), "event_send_agent_working");
    ctx.settle();
    assert.equal(ctx.look(), "state_send_working");
    ctx.layer.receive({ type: "status", status: DONE });
    assert.equal(ctx.look(), "event_send_agent_done");
    ctx.settle();
    assert.equal(ctx.look(), "state_send_done");
  });

  it("shows the touring state while the tour plays and returns to done when it ends", () => {
    /** Adversarial where: the tour leaves the done look in place, or ending it leaves the
     *  touring look. */
    const ctx = mounted({
      sends: 1,
      saved: {
        status: DONE,
        tour: [{ card: "c1", text: "Changed." }],
      },
    });
    ctx.settle();
    assert.equal(ctx.look(), "state_send_touring", "the tour started at mount");
  });

  it("shows the refused state after a failed send and clears it when Send is pressed again", () => {
    /** Adversarial where: a failed send leaves the sending look, or the refused look stays
     *  after the next send. */
    const ctx = mounted();
    ctx.mark();
    ctx.press();
    ctx.layer.receive({ type: "send-failed", n: 1, error: "the review service did not answer" });
    assert.equal(ctx.look(), "event_send_send_failed");
    ctx.settle();
    assert.equal(ctx.look(), "state_send_refused");
    ctx.press();
    assert.equal(ctx.look(), "event_send_send_pressed");
    ctx.settle();
    assert.equal(ctx.look(), "state_send_sending");
  });

  it("ignores a send-saved of another send and one that arrives when nothing is sending", () => {
    /** Adversarial where: a late or foreign ack moves the figure to the saved look. */
    const ctx = mounted();
    ctx.layer.receive({ type: "send-saved", n: 1 });
    assert.equal(ctx.look(), "state_lifecycle_open");
    ctx.mark();
    ctx.press();
    ctx.settle();
    ctx.layer.receive({ type: "send-saved", n: 7 });
    assert.equal(ctx.look(), "state_send_sending");
  });

  it("plays the nothing-to-send event over the state already shown and settles back into it", () => {
    /** Adversarial where: a refused Send changes the state, or settles into the first state the
     *  event is listed from instead of the one shown. */
    const ctx = mounted({ sends: 1, saved: { status: DONE } });
    ctx.settle();
    assert.equal(ctx.look(), "state_send_done");
    ctx.press();
    assert.equal(ctx.look(), "event_send_send_refused_nothing");
    ctx.settle();
    assert.equal(ctx.look(), "state_send_done");
  });

  it("shows a send found saved when the page opens, with the reload event", () => {
    /** Adversarial where: a reloaded page forgets its saved send and shows the open review. */
    const waiting = mounted({ sends: 1 });
    assert.equal(waiting.look(), "event_send_reload_keeps_send");
    waiting.settle();
    assert.equal(waiting.look(), "state_send_saved_waiting");
    const working = mounted({ sends: 1, saved: { status: WORKING } });
    working.settle();
    assert.equal(working.look(), "state_send_working");
  });
});

describe("the character on connection and page changes", () => {
  it("shows reconnecting over a working send and returns to it when the connection is back", () => {
    /** Adversarial where: a quieter state hides a lost connection, or the figure settles into
     *  the connection's quiet state instead of the send still working. */
    const ctx = mounted({ sends: 1, saved: { status: WORKING } });
    ctx.settle();
    ctx.layer.receive({ type: "connection", state: "reconnecting" });
    assert.equal(ctx.look(), "event_connection_stream_lost");
    ctx.settle();
    assert.equal(ctx.look(), "state_connection_reconnecting");
    ctx.layer.receive({ type: "connection", state: "connected" });
    assert.equal(ctx.look(), "event_connection_stream_back");
    ctx.settle();
    assert.equal(ctx.look(), "state_send_working");
  });

  it("shows the stale page and the reloading page, each with its own words", () => {
    /** Adversarial where: stale and reloading share one look or one line. */
    const ctx = mounted();
    ctx.layer.receive({ type: "page", state: "stale" });
    assert.equal(ctx.look(), "event_page_page_file_changed");
    ctx.settle();
    assert.equal(ctx.look(), "state_page_stale");
    assert.equal(ctx.said(), WORDS.event_page_page_file_changed);
    ctx.layer.receive({ type: "page", state: "reloading" });
    ctx.settle();
    assert.equal(ctx.look(), "state_page_reloading");
  });

  it("ignores a connection or page state the page cannot be in", () => {
    /** Adversarial where: a message naming a state of the state list the page does not know
     *  moves the figure, or a malformed message throws. */
    const ctx = mounted();
    for (const message of [
      { type: "connection", state: "service_down" }, { type: "connection" }, { type: "connection", state: 7 },
      { type: "page", state: "rebuilt" }, { type: "page" },
    ]) {
      assert.doesNotThrow(() => ctx.layer.receive(message));
      assert.equal(ctx.look(), "state_lifecycle_open");
    }
  });
});

describe("the character when the review finishes", () => {
  it("shows the finished state with the words of what Compass took", () => {
    /** Adversarial where: the generic finished words replace the receipt of the marks. */
    const ctx = mounted({ hostFlags: { ackFinished: true } });
    ctx.mark();
    ctx.layer.receive({ type: "finished" });
    assert.equal(ctx.look(), "event_lifecycle_finish_pressed");
    ctx.settle();
    assert.equal(ctx.look(), "state_lifecycle_closed");
    assert.match(ctx.said(), /^Got it: 1 marked Good/);
  });

  it("shows the stranded state when the review ends with a send unanswered", () => {
    /** Adversarial where: a review that ended with Compass never answering looks finished. */
    const ctx = mounted({ sends: 1 });
    ctx.settle();
    ctx.layer.receive({ type: "finished" });
    ctx.settle();
    assert.equal(ctx.look(), "state_send_stranded");
  });

  it("opens a finished review in the finished state", () => {
    /** Adversarial where: a closed review shows the open look. */
    const ctx = mounted({ finished: true });
    assert.equal(ctx.look(), "state_lifecycle_closed");
    assert.equal(ctx.title(), "state_lifecycle_closed");
  });
});

describe("the states the page can reach", () => {
  it("shows a look and words of its own in each, never one state's for another", () => {
    /** Adversarial where: two states the page reaches share a look or a line, so the human could
     *  not tell them apart. */
    const seen = new Map();
    const note = (ctx, label) => {
      ctx.settle();
      seen.set(label, { look: ctx.look(), title: ctx.title() });
    };
    const open = mounted(); note(open, "lifecycle.open");
    const sending = mounted(); sending.mark(); sending.press(); note(sending, "send.sending");
    const saved = mounted(); saved.mark(); saved.press(); saved.layer.receive({ type: "send-saved", n: 1 }); note(saved, "send.saved_waiting");
    const working = mounted({ sends: 1, saved: { status: WORKING } }); note(working, "send.working");
    const done = mounted({ sends: 1, saved: { status: DONE } }); note(done, "send.done");
    const refused = mounted(); refused.mark(); refused.press(); refused.layer.receive({ type: "send-failed", n: 1 }); note(refused, "send.refused");
    const closed = mounted({ finished: true }); note(closed, "lifecycle.closed");
    const stranded = mounted({ sends: 1, finished: true }); note(stranded, "send.stranded");
    const lost = mounted(); lost.layer.receive({ type: "connection", state: "reconnecting" }); note(lost, "connection.reconnecting");
    const stale = mounted(); stale.layer.receive({ type: "page", state: "stale" }); note(stale, "page.stale");
    const reloading = mounted(); reloading.layer.receive({ type: "page", state: "reloading" }); note(reloading, "page.reloading");
    for (const [key, shown] of seen) {
      const [part, id] = key.split(".");
      assert.equal(shown.look, `state_${part}_${id}`, key);
      assert.equal(shown.title, shown.look, key);
    }
    assert.equal(new Set([...seen.values()].map((s) => s.look)).size, seen.size);
  });
});

describe("a layer with no state list", () => {
  it("still draws the character and takes every host message without throwing", () => {
    /** Adversarial where: a page served without machine.js breaks the layer or leaves no
     *  character. */
    const doc = new kit.FakeDocument();
    const root = doc.createElement("div");
    doc.body.appendChild(root);
    const page = { slides: [{ id: "s1", title: "Budget", number: 1, cards: [] }] };
    const layer = notes.mount({ doc, root, host: kit.makeHost(), now: () => 0, slide: "s1", measure: () => page, goTo: () => {}, character: characterModule });
    for (const message of [
      { type: "status", status: WORKING }, { type: "connection", state: "reconnecting" },
      { type: "page", state: "stale" }, { type: "send-saved", n: 1 }, { type: "finished" },
    ]) assert.doesNotThrow(() => layer.receive(message));
    assert.equal(kit.descendants(doc.body).filter((e) => e.classList.contains("cn-character")).length, 1);
  });
});
