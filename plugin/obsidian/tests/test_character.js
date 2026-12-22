const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const CHARACTER_PATH = path.join(__dirname, "..", "compass-review", "character.js");
const NOTES_PATH = path.join(__dirname, "..", "compass-review", "notes.js");
function character() { return require(CHARACTER_PATH); }
function notes() { return require(NOTES_PATH); }

const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

const machine = require(path.join(__dirname, "..", "compass-review", "machine.js"));
const M = machine.MACHINE;
const STATE_IDS = M.states.map((s) => s.look);
const EVENT_IDS = M.events.map((e) => e.look);
const WORDS = Object.fromEntries([...M.states, ...M.events].map((i) => [i.look, i.message]));
const TEXT = "The p99 target looks too low for checkout during the sale window";

function timer() {
  const waiting = [];
  return {
    waiting,
    set(fn, ms) { const id = waiting.length + 1; waiting.push({ id, fn, ms, live: true }); return id; },
    clear(id) { const found = waiting.find((w) => w.id === id); if (found) found.live = false; },
    fire() { for (const w of waiting.filter((x) => x.live)) { w.live = false; w.fn(); } },
  };
}

function standalone(look, extra = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const clock = timer();
  const made = character().create({ doc, root, look, timer: clock, words: (id) => WORDS[id], ...extra });
  return { doc, root, made, clock };
}
const all = (scope) => kit.descendants(scope);
const named = (scope, cls) => all(scope).filter((e) => e.classList.contains(cls));
const numbers = (text) => String(text || "").split(/[\s;,]+/).filter(Boolean).map(Number);

function layerWith(tourNotes = 0) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const card = {
    id: "c1", title: "Latency budget", text: TEXT, box: { x: 0, y: 0, w: 700, h: 400 },
    runs: [{ start: 0, end: TEXT.length, box: { x: 0, y: 0, w: 700, h: 40 } }], elements: [], blocks: [],
  };
  const page = { slides: [{ id: "s1", title: "Budget", number: 1, cards: [card] }] };
  const host = kit.makeHost();
  const clock = kit.makeClock(Date.UTC(2026, 11, 19, 12, 0, 0), 1000);
  const saved = {
    notes: Array.from({ length: tourNotes }, (_, i) => ({
      id: `n${i}`, kind: "note", resolved: false, deleted: false,
      anchor: { slide_id: "s1", card: "c1", share: { x: 0.02, y: 0.02 + 0.1 * i, w: 0.3, h: 0.08 } },
      messages: [{ author: "human", at: `2026-12-19T11:0${i}:00.000000+00:00`, text: `note ${i}` }],
    })),
  };
  const layer = notes().mount({
    doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, character: character(), machine, saved,
  });
  return { doc, root, host, layer };
}
const messageOf = (ctx) => named(ctx.doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
const WORKING = { state: "working", text: "Revising the plan", step: null, of: null };
const DONE = { state: "done", text: "Plan revised", step: null, of: null };
const steps = (n) => Array.from({ length: n }, (_, i) => ({ note: `n${i}`, text: `Change ${i}.` }));

const SVG_NS = "http://www.w3.org/2000/svg";
const GRID = 32;
const svgOf = (made) => all(made.el).find((e) => e.localName === "svg");

describe("the shipped character module", () => {
  it("draws a look for every state and every event of the review state list and no other", () => {
    /** Adversarial where: the shipped file was exported from an older list, so a state or
     *  event of machine.js has no art and the page shows nothing for it, or a look is left
     *  over for a state the list dropped. */
    const c = character();
    assert.deepEqual([...c.STATES].sort(), [...STATE_IDS].sort());
    assert.deepEqual([...c.EVENTS].sort(), [...EVENT_IDS].sort());
    assert.equal(c.STATES.length, 46);
    assert.equal(c.EVENTS.length, 79);
  });

  it("draws a 32 by 32 crisp pixel figure of whole cells for each look, named for a screen reader and moved by CSS and SMIL only", () => {
    /** Adversarial where: the art is a scaled bitmap or a smooth vector off the grid, a
     *  transform moves pixels off whole cells, a figure has no accessible name, or a script,
     *  image or external file does the moving. */
    for (const id of STATE_IDS.concat(EVENT_IDS)) {
      const doc = new kit.FakeDocument();
      const root = doc.createElement("div");
      doc.body.appendChild(root);
      const made = character().create({ doc, root, look: STATE_IDS.includes(id) ? id : undefined, timer: timer() });
      if (EVENT_IDS.includes(id)) made.playEvent(id);
      const svg = svgOf(made);
      assert.equal(svg.getAttribute("viewBox"), `0 0 ${GRID} ${GRID}`, id);
      assert.equal(svg.getAttribute("shape-rendering"), "crispEdges", id);
      assert.equal(svg.getAttribute("role"), "img", id);
      assert.match(kit.accName(svg), /^Compass character, /, id);
      const cells = all(svg).filter((e) => e.localName === "rect");
      assert.ok(cells.length >= 40, `${id}: pixel rects, found ${cells.length}`);
      for (const cell of cells) {
        const [x, y, w, h] = ["x", "y", "width", "height"].map((a) => Number(cell.getAttribute(a)));
        for (const v of [x, y, w, h]) assert.ok(Number.isInteger(v), `${id}: a pixel is a whole cell, got ${v}`);
        assert.ok(x >= 0 && y >= 0 && x + w <= GRID && y + h <= GRID, `${id}: inside the grid`);
      }
      for (const e of all(svg)) {
        assert.ok(["g", "rect", "animate", "title"].includes(e.localName), `${id}: ${e.localName} is not allowed in the figure`);
        assert.equal(e.getAttribute("transform"), null, `${id}: a transform moves pixels off the grid`);
      }
      for (const e of all(made.el)) {
        assert.ok(!["script", "foreignobject", "image", "iframe"].includes(e.localName), `${id}: ${e.localName}`);
        for (const a of ["href", "xlink:href", "src"]) {
          const v = e.getAttribute(a);
          assert.ok(v === null || v.startsWith("#"), `${id}: ${a}=${v} points outside the figure`);
        }
        if (e.localName === "style") assert.doesNotMatch(e.textContent || "", /@import|url\(\s*["']?(?:https?:|\/\/)/i);
      }
      made.dispose();
    }
  });

  it("names the look it shows in a title attribute and a title element, for a state and while an event plays", () => {
    /** Adversarial where: the title holds the look of an earlier state after a change, an
     *  event's title is never shown, or the figure takes no pointer so the title cannot appear
     *  on hover. */
    const { made, clock, doc } = standalone("state_send_working");
    assert.equal(svgOf(made).getAttribute("title"), "state_send_working");
    assert.equal(all(svgOf(made)).find((e) => e.localName === "title").textContent, "state_send_working");
    made.setState("state_send_done");
    assert.equal(svgOf(made).getAttribute("title"), "state_send_done");
    made.playEvent("event_send_send_failed");
    assert.equal(svgOf(made).getAttribute("title"), "event_send_send_failed");
    clock.fire();
    assert.equal(svgOf(made).getAttribute("title"), "state_send_refused");
    const css = all(doc.body).filter((e) => e.localName === "style").map((e) => e.textContent).join("");
    assert.match(css, /\.cn-character-art\{[^}]*pointer-events:auto/);
  });

  it("gives every state and event its own words from the owner and its own figure", () => {
    /** Adversarial where: two looks share one drawing or one line, so the human cannot tell
     *  the states apart. */
    const seen = new Set();
    const lines = new Set();
    for (const id of STATE_IDS) {
      const { made, root } = standalone(id);
      const pic = JSON.stringify(all(svgOf(made)).filter((e) => e.localName === "rect").map((r) => ["x", "y", "width", "fill"].map((a) => r.getAttribute(a))));
      seen.add(pic);
      lines.add(kit.visibleText(named(root, "cn-character-message")[0]));
    }
    assert.equal(lines.size, STATE_IDS.length, "each state says its own words");
    assert.ok(seen.size >= 30, `the states draw distinct figures, found ${seen.size}`);
  });

  it("plays an event once, then settles into the state it leads to, or into the state the owner names", () => {
    /** Adversarial where: an event loops, never settles, settles into the wrong state, or an
     *  owner's named state that is an event is accepted. */
    const { made, clock } = standalone("state_send_idle");
    assert.equal(made.playEvent("event_send_send_pressed"), true);
    assert.equal(made.el.getAttribute("data-look"), "event_send_send_pressed");
    for (const move of all(svgOf(made)).filter((e) => e.localName === "animate")) assert.equal(move.getAttribute("repeatCount"), "1");
    clock.fire();
    assert.equal(made.el.getAttribute("data-look"), "state_send_sending");
    made.playEvent("event_send_send_refused_nothing", "state_send_done");
    clock.fire();
    assert.equal(made.el.getAttribute("data-look"), "state_send_done");
    made.playEvent("event_send_send_refused_nothing", "event_send_send_failed");
    clock.fire();
    assert.equal(made.el.getAttribute("data-look"), "state_send_idle", "an event is not a state to settle into");
    assert.equal(made.playEvent("event_made_up"), false);
    assert.equal(made.playEvent("state_send_done"), false);
  });

  it("starts in the rest state for a look it does not know, and refuses setState for an event", () => {
    /** Adversarial where: an unknown word or an event id is stored and leaves the figure blank. */
    for (const look of [undefined, "sideways", "event_send_send_pressed", "working"]) {
      const { made } = standalone(look);
      assert.equal(made.el.getAttribute("data-look"), M.rest.replace(".", "_").replace(/^/, "state_"), String(look));
    }
    const { made } = standalone("state_send_working");
    made.setState("event_send_send_failed");
    made.setState("sideways");
    assert.equal(made.el.getAttribute("data-look"), "state_send_working");
  });

  it("holds still under the reader's reduced-motion setting, shows an event's held reaction, and moves again when the setting goes off", () => {
    /** Adversarial where: reduced motion is read once and a look drawn later plays its
     *  animation, an event shows its first frame, the change of the setting is ignored, or
     *  dispose leaves the listener behind. */
    const proto = Object.getPrototypeOf(new kit.FakeDocument().createElementNS(SVG_NS, "svg"));
    const had = { pause: proto.pauseAnimations, unpause: proto.unpauseAnimations, time: proto.setCurrentTime };
    proto.pauseAnimations = function () { this.paused = true; };
    proto.unpauseAnimations = function () { this.paused = false; };
    proto.setCurrentTime = function (s) { this.at = s; };
    try {
      const listeners = new Set();
      const media = { matches: true, addEventListener: (_, f) => listeners.add(f), removeEventListener: (_, f) => listeners.delete(f) };
      const doc = new kit.FakeDocument();
      doc.defaultView = { matchMedia: (query) => { assert.match(query, /prefers-reduced-motion:\s*reduce/); return media; } };
      const root = doc.createElement("div");
      doc.body.appendChild(root);
      const made = character().create({ doc, root, look: "state_send_working", timer: timer() });
      assert.equal(svgOf(made).paused, true, "working: paused");
      made.setState("state_send_sending");
      assert.equal(svgOf(made).paused, true, "a look drawn later is paused too");
      made.playEvent("event_send_send_failed");
      assert.equal(svgOf(made).paused, true);
      assert.ok(svgOf(made).at > 0.5, "an event shows its held reaction");
      media.matches = false;
      for (const f of listeners) f();
      assert.equal(svgOf(made).paused, false, "the setting going off plays the figure");
      made.dispose();
      assert.equal(listeners.size, 0, "dispose removes the listener");
    } finally {
      proto.pauseAnimations = had.pause;
      proto.unpauseAnimations = had.unpause;
      proto.setCurrentTime = had.time;
    }
  });
});

describe("a hidden tab", () => {
  it("holds the picture while the document is hidden and plays it again on the return", () => {
    /** Adversarial where: the animation runs on in a background tab, a look drawn while hidden
     *  plays, the return leaves it still, or dispose leaves the listener behind. */
    const proto = Object.getPrototypeOf(new kit.FakeDocument().createElementNS(SVG_NS, "svg"));
    const had = { pause: proto.pauseAnimations, unpause: proto.unpauseAnimations };
    proto.pauseAnimations = function () { this.paused = true; };
    proto.unpauseAnimations = function () { this.paused = false; };
    try {
      const listeners = new Set();
      const doc = new kit.FakeDocument();
      doc.hidden = false;
      doc.addEventListener = (type, f) => { if (type === "visibilitychange") listeners.add(f); };
      doc.removeEventListener = (type, f) => { if (type === "visibilitychange") listeners.delete(f); };
      const root = doc.createElement("div");
      doc.body.appendChild(root);
      const made = character().create({ doc, root, look: "state_send_working", timer: timer() });
      doc.hidden = true;
      for (const f of listeners) f();
      assert.equal(svgOf(made).paused, true, "hidden: paused");
      made.setState("state_send_sending");
      assert.equal(svgOf(made).paused, true, "a look drawn while hidden is paused too");
      doc.hidden = false;
      for (const f of listeners) f();
      assert.equal(svgOf(made).paused, false, "visible again: playing");
      made.dispose();
      assert.equal(listeners.size, 0, "dispose removes the listener");
    } finally {
      proto.pauseAnimations = had.pause;
      proto.unpauseAnimations = had.unpause;
    }
  });
});

describe("its message", () => {
  it("is a polite status region that shows the words, closes on a click and leaves the figure", () => {
    /** Adversarial where: the words appear in a plain element a screen reader never announces,
     *  a click does nothing or removes the figure too, or a message shows before any is said. */
    const { doc, made } = standalone("state_send_done");
    const shown = () => named(doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
    assert.deepEqual(shown().map((e) => kit.visibleText(e)), [WORDS.state_send_done], "only the look's own line before any say()");
    made.say("All done, thank you! Nothing changed on this page.");
    assert.equal(shown().length, 1);
    const message = shown()[0];
    assert.equal(message.getAttribute("role"), "status");
    assert.equal(message.getAttribute("aria-live"), "polite");
    assert.equal(kit.visibleText(message), "All done, thank you! Nothing changed on this page.");
    message.click();
    assert.equal(shown().length, 0, "a click closes the message");
    assert.equal(named(doc.body, "cn-character").filter((e) => !kit.isHidden(e)).length, 1, "the figure stays");
    made.say("Second words");
    assert.equal(kit.visibleText(shown()[0]), "Second words", "a new message shows after one was closed");
  });
});

describe("place", () => {
  const VIEW = { w: 1000, h: 700 };
  const SIZE = { w: 120, h: 96 };
  const area = (r) => r.w * r.h;
  const shared = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
  const ROWS = [
    { name: "no obstacle", avoid: [], free: true },
    { name: "toolbar strip and an open note", avoid: [{ x: 0, y: 640, w: 1000, h: 60 }, { x: 600, y: 200, w: 400, h: 440 }], free: true },
    { name: "an exact fit that only touches", avoid: [{ x: 120, y: 0, w: 880, h: 700 }, { x: 0, y: 96, w: 120, h: 604 }], free: true, at: { x: 0, y: 0 } },
    { name: "a malformed entry beside real ones", avoid: [{ x: "left", y: null, w: NaN, h: 5 }, null, { x: 0, y: 640, w: 1000, h: 60 }, { x: 600, y: 0, w: 400, h: 640 }], free: true },
    { name: "no free spot at all", avoid: [{ x: 0, y: 0, w: 1000, h: 700 }], free: false },
  ];
  it("keeps the figure inside the view and off every note and control", () => {
    /** Adversarial where: the figure lands on an open note or the toolbar, a
     *  spot that only touches an obstacle counts as taken or one that overlaps
     *  by a pixel counts as free, a malformed obstacle throws or blanks the
     *  rest, and a full view makes the figure vanish or leave the view. */
    for (const row of ROWS) {
      const spot = character().place({ view: VIEW, size: SIZE, avoid: row.avoid });
      assert.ok(spot.x >= 0 && spot.y >= 0 && spot.x + spot.w <= VIEW.w && spot.y + spot.h <= VIEW.h, `${row.name}: inside the view, got ${JSON.stringify(spot)}`);
      assert.deepEqual([spot.w, spot.h], [SIZE.w, SIZE.h], `${row.name}: keeps its size`);
      const rects = row.avoid.filter((r) => r && [r.x, r.y, r.w, r.h].every(Number.isFinite));
      const total = rects.reduce((sum, r) => sum + shared(spot, r), 0);
      if (row.free) {
        assert.equal(spot.overlap, 0, `${row.name}: overlap reported`);
        assert.equal(total, 0, `${row.name}: the figure covers an obstacle`);
      } else {
        assert.ok(spot.overlap > 0 && spot.overlap <= area(SIZE), `${row.name}: overlap is reported when no spot is free`);
      }
      if (row.at) assert.deepEqual({ x: spot.x, y: spot.y }, row.at, `${row.name}: the one free cell`);
    }
  });
});

describe("the layer's messages", () => {
  it("shows the working state while Compass works and the done state with the words once it is done", () => {
    /** Adversarial where: the character stays in the working look after done, shows done before
     *  Compass says so, or a second mount draws a second figure. */
    const ctx = layerWith();
    const look = () => named(ctx.doc.body, "cn-character").map((e) => e.getAttribute("data-look"));
    ctx.layer.receive({ type: "status", status: WORKING });
    assert.deepEqual(look(), ["event_send_agent_working"]);
    assert.deepEqual(messageOf(ctx).map((e) => kit.visibleText(e)), [WORDS.event_send_agent_working]);
    ctx.layer.receive({ type: "status", status: DONE });
    assert.match(kit.visibleText(messageOf(ctx)[0]), /^All done, thank you!/);
  });

  it("names the number of tour steps, in either arrival order, and says nothing changed when there is none", () => {
    /** Adversarial where: the count comes from the wrong list, a tour that arrives after done
     *  leaves the first words in place, one change reads "1 changes", or a done with no step
     *  claims a change. */
    const rows = [
      { name: "tour then done, three", order: "tour-first", n: 3, words: "All done, thank you! 3 changes: the tour starts now." },
      { name: "done then tour, three", order: "done-first", n: 3, words: "All done, thank you! 3 changes: the tour starts now." },
      { name: "one step", order: "tour-first", n: 1, words: "All done, thank you! 1 change: the tour starts now." },
      { name: "no step", order: "done-only", n: 0, words: "All done, thank you! Nothing changed on this page." },
      { name: "an empty tour", order: "tour-first", n: 0, words: "All done, thank you! Nothing changed on this page." },
    ];
    for (const row of rows) {
      const ctx = layerWith(row.n);
      ctx.layer.receive({ type: "status", status: WORKING });
      if (row.order === "tour-first") {
        ctx.layer.receive({ type: "tour", steps: steps(row.n) });
        ctx.layer.receive({ type: "status", status: DONE });
      } else if (row.order === "done-first") {
        ctx.layer.receive({ type: "status", status: DONE });
        ctx.layer.receive({ type: "tour", steps: steps(row.n) });
      } else {
        ctx.layer.receive({ type: "status", status: DONE });
      }
      const shown = messageOf(ctx);
      assert.equal(shown.length, 1, `${row.name}: one message`);
      assert.equal(kit.visibleText(shown[0]), row.words, row.name);
    }
  });

  it("closes its message on a click and never says reload", () => {
    /** Adversarial where: a message cannot be dismissed and stays over the
     *  page, or any state of the character or the layer tells the human to
     *  reload when nothing is waiting to be seen. */
    const ctx = layerWith(3);
    const states = [];
    const snap = (label) => states.push([label, kit.visibleText(ctx.doc.body), named(ctx.doc.body, "cn-character-art").map((e) => kit.accName(e)).join(" ")]);
    ctx.layer.receive({ type: "status", status: WORKING });
    snap("working");
    ctx.layer.receive({ type: "tour", steps: steps(3) });
    ctx.layer.receive({ type: "status", status: DONE });
    snap("done");
    messageOf(ctx)[0].click();
    assert.equal(messageOf(ctx).length, 0, "a click closes the message");
    ctx.layer.receive({ type: "finished" });
    snap("finished");
    for (const [label, text, art] of states) {
      assert.doesNotMatch(text, /reload/i, `${label}: page text`);
      assert.doesNotMatch(art, /reload/i, `${label}: figure name`);
    }
  });

  it("answers a finished review with what it took before the page reads as closed", () => {
    /** Adversarial where: the human finishes the review and the page only says
     *  "Review finished", never saying that Compass took the verdict and the
     *  marks, so it looks as if nothing was received. */
    for (const kinds of [["good", "good", "good"], []]) {
      const ctx = layerWith();
      for (const kind of kinds) {
        const id = ctx.layer.draw({ cardId: "c1", area: { x: 10, y: 10, w: 100, h: 20 }, kind });
        ctx.layer.say(id, "mark");
      }
      ctx.layer.receive({ type: "finished" });
      const shown = messageOf(ctx);
      assert.equal(shown.length, 1, `${kinds.length} marks: one answer`);
      const words = kit.visibleText(shown[0]);
      assert.match(words, /^Got it:/);
      if (kinds.length) assert.match(words, /3 marked Good/);
      assert.match(kit.visibleText(ctx.doc.body), /Review finished/);
      assert.doesNotMatch(words, /reload/i);
    }
  });
});
