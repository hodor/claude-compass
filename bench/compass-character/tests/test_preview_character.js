// Tests of the character.js written by
// `python bench/compass-character/export_character.py`, run with
// `node --test`. The file to test is the one the review pages use
// (plugin/obsidian/compass-review/character.js), or the one the environment
// variable PREVIEW_JS names; bench/compass-character/tests/
// test_preview_renderer.py names a fresh export.
//
// Adversarial themes: an event animation that loops instead of playing once; a
// settle that never comes or comes twice; a state that restarts its animation
// on every call; a figure left in the page after dispose; reduced motion that
// shows the first frame of an event instead of the held reaction.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const PREVIEW = process.env.PREVIEW_JS
  || path.join(__dirname, "..", "..", "..", "plugin", "obsidian", "compass-review", "character.js");
const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "..", "..", "..", "plugin", "obsidian", "tests", "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

function character() {
  return require(path.resolve(PREVIEW));
}
const all = (scope) => kit.descendants(scope);
const withTag = (scope, tag) => all(scope).filter((e) => e.localName === tag);

function timer() {
  const waiting = [];
  return {
    waiting,
    set(fn, ms) { const id = waiting.length + 1; waiting.push({ id, fn, ms, live: true }); return id; },
    clear(id) { const found = waiting.find((w) => w.id === id); if (found) found.live = false; },
    fire() { for (const w of waiting.filter((x) => x.live)) { w.live = false; w.fn(); } },
    live() { return waiting.filter((w) => w.live); },
  };
}

function made(look, extra = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const clock = timer();
  const api = character().create({ doc, root, look, timer: clock, ...extra });
  return { doc, root, api, clock };
}
const artOf = (api) => all(api.el).find((e) => e.getAttribute("class") === "cn-character-art");

describe("the preview character", () => {
  it("lists every state and event look", () => {
    const c = character();
    assert.ok(c.STATES.length === 47 && c.EVENTS.length === 80);
    assert.deepEqual([...c.LOOKS].sort(), [...c.STATES, ...c.EVENTS].sort());
    assert.ok(c.STATES.every((id) => id.startsWith("state_")));
    assert.ok(c.EVENTS.every((id) => id.startsWith("event_")));
  });

  it("draws a figure of the look it is given, with its name", () => {
    const { api } = made("state_send_idle");
    const figure = artOf(api);
    assert.equal(api.el.getAttribute("data-look"), "state_send_idle");
    assert.equal(figure.getAttribute("role"), "img");
    assert.equal(figure.getAttribute("viewBox"), "0 0 32 32");
    assert.ok(/No send/.test(figure.getAttribute("aria-label")));
    assert.ok(withTag(figure, "rect").length > 50);
  });

  it("starts in a state when given an event or nothing known", () => {
    for (const look of [undefined, "nonsense", "event_send_send_pressed"]) {
      const { api } = made(look);
      assert.ok(api.el.getAttribute("data-look").startsWith("state_"), String(look));
    }
  });

  it("plays a state's animation for a few seconds and holds a one-step state still", () => {
    const loops = made("state_send_working");
    const spin = withTag(artOf(loops.api), "animate");
    assert.ok(spin.length >= 24);
    for (const move of spin) {
      const seconds = (Number(move.getAttribute("repeatCount")) * parseFloat(move.getAttribute("dur"))) / 1000;
      assert.ok(seconds >= 5 && seconds < 12, `${seconds} s`);
    }
    const still = made("state_send_idle");
    assert.equal(withTag(artOf(still.api), "animate").length, 0);
  });

  it("turns the arrow through 24 headings in a working state", () => {
    const { api } = made("state_send_working");
    const headings = new Set(all(artOf(api)).filter((e) => e.getAttribute("data-heading") !== null && e.getAttribute("data-part") === null).map((e) => e.getAttribute("data-heading")));
    assert.equal(headings.size, 24);
  });

  it("changes the figure when the state changes, and ignores an unknown one", () => {
    const { api } = made("state_send_idle");
    const first = artOf(api);
    api.setState("state_send_done");
    assert.equal(api.el.getAttribute("data-look"), "state_send_done");
    assert.notEqual(artOf(api), first);
    const held = artOf(api);
    api.setState("state_does_not_exist");
    api.setState("event_send_send_pressed");
    assert.equal(api.el.getAttribute("data-look"), "state_send_done");
    assert.equal(artOf(api), held);
  });

  it("does not redraw a state that is already shown", () => {
    const { api } = made("state_send_working");
    const figure = artOf(api);
    api.setState("state_send_working");
    assert.equal(artOf(api), figure);
  });

  it("plays an event once, freezes its last step and settles into its state", () => {
    const { api, clock } = made("state_send_sending");
    assert.equal(api.playEvent("event_send_save_with_listener"), true);
    assert.equal(api.el.getAttribute("data-look"), "event_send_save_with_listener");
    const moves = withTag(artOf(api), "animate");
    assert.ok(moves.length > 0);
    for (const move of moves) {
      assert.equal(move.getAttribute("repeatCount"), "1");
      assert.equal(move.getAttribute("fill"), "freeze");
    }
    assert.equal(clock.live().length, 1);
    clock.fire();
    assert.equal(api.el.getAttribute("data-look"), "state_send_saved_waiting");
    assert.equal(clock.live().length, 0);
  });

  it("settles an event that leaves the state as it is into the state it left", () => {
    const { api, clock } = made("state_send_saved_waiting");
    api.playEvent("event_send_delivery_repeated");
    clock.fire();
    assert.equal(api.el.getAttribute("data-look"), "state_send_saved_waiting");
  });

  it("restarts at once when a second event arrives, and settles only into the last", () => {
    const { api, clock } = made("state_send_idle");
    api.playEvent("event_send_send_pressed");
    api.playEvent("event_send_send_failed");
    assert.equal(clock.live().length, 1, "the first settle is cancelled");
    clock.fire();
    assert.equal(api.el.getAttribute("data-look"), "state_send_refused");
  });

  it("refuses an event it does not know and keeps the figure", () => {
    const { api, clock } = made("state_send_idle");
    assert.equal(api.playEvent("event_made_up"), false);
    assert.equal(api.playEvent("state_send_done"), false);
    assert.equal(api.el.getAttribute("data-look"), "state_send_idle");
    assert.equal(clock.live().length, 0);
  });

  it("times the settle by the steps of the event", () => {
    const { api, clock } = made("state_send_idle");
    api.playEvent("event_send_send_failed");
    const ms = clock.live()[0].ms;
    assert.ok(ms >= 800 && ms <= 3000, String(ms));
  });

  it("shows the held reaction of an event when the reader asks for less motion", () => {
    const seen = { seek: null, paused: false };
    const win = {
      matchMedia: () => ({ matches: true, addEventListener() {}, removeEventListener() {} }),
    };
    const doc = new kit.FakeDocument();
    doc.defaultView = win;
    const root = doc.createElement("div");
    doc.body.appendChild(root);
    const clock = timer();
    const api = character().create({ doc, root, look: "state_send_idle", timer: clock });
    const original = doc.createElementNS.bind(doc);
    doc.createElementNS = (ns, tag) => {
      const node = original(ns, tag);
      if (tag === "svg") {
        node.setCurrentTime = (t) => { seen.seek = t; };
        node.pauseAnimations = () => { seen.paused = true; };
        node.unpauseAnimations = () => {};
      }
      return node;
    };
    api.playEvent("event_send_send_failed");
    assert.ok(seen.seek > 0.5, "the figure is moved to the end of the event");
    assert.equal(seen.paused, true);
  });

  it("says a line and hides it again", () => {
    const { api } = made("state_send_idle");
    api.say("Sent.");
    const message = all(api.el).find((e) => e.getAttribute("role") === "status");
    assert.equal(message.hidden, false);
    assert.equal(message.textContent, "Sent.");
    api.dismiss();
    assert.equal(message.hidden, true);
  });

  it("says the words of a look when the page hands them over", () => {
    const words = (id) => (id === "state_send_done" ? "All done." : null);
    const { api } = made("state_send_idle", { words });
    api.setState("state_send_done");
    const message = all(api.el).find((e) => e.getAttribute("role") === "status");
    assert.equal(message.textContent, "All done.");
  });

  it("removes its element and cancels a waiting settle when it is disposed", () => {
    const { api, clock, root } = made("state_send_idle");
    api.playEvent("event_send_send_failed");
    api.dispose();
    assert.equal(clock.live().length, 0);
    assert.equal(all(root).filter((e) => e === api.el).length, 0);
  });

  it("draws every state and plays every event without error", () => {
    const c = character();
    const { api, clock } = made("state_send_idle");
    for (const id of c.STATES) { api.setState(id); assert.equal(api.el.getAttribute("data-look"), id); }
    for (const id of c.EVENTS) {
      assert.equal(api.playEvent(id), true, id);
      assert.equal(api.el.getAttribute("data-look"), id);
      clock.fire();
      assert.ok(api.el.getAttribute("data-look").startsWith("state_"), id);
    }
  });

  it("names the look it shows on the figure so a hover tells the state or event", () => {
    const { api, clock } = made("state_send_working");
    const figure = artOf(api);
    assert.equal(figure.getAttribute("title"), "state_send_working");
    assert.equal(withTag(figure, "title")[0].textContent, "state_send_working");
    api.playEvent("event_send_send_failed");
    assert.equal(artOf(api).getAttribute("title"), "event_send_send_failed");
    clock.fire();
    assert.equal(artOf(api).getAttribute("title"), "state_send_refused");
  });

  it("lets the figure take the pointer so its title shows on hover", () => {
    const { doc } = made("state_send_idle");
    const css = all(doc.body).filter((e) => e.localName === "style").map((e) => e.textContent).join("");
    assert.match(css, /\.cn-character-art\{[^}]*pointer-events:auto/);
  });

  it("settles an event into the state the caller names, and into its own when the name is not a state", () => {
    const { api, clock } = made("state_send_idle");
    api.playEvent("event_send_send_refused_nothing", "state_send_done");
    clock.fire();
    assert.equal(api.el.getAttribute("data-look"), "state_send_done");
    api.playEvent("event_send_send_refused_nothing", "event_send_send_failed");
    clock.fire();
    assert.equal(api.el.getAttribute("data-look"), "state_send_idle", "an event id is not a state to settle into");
    api.playEvent("event_send_send_refused_nothing", "nonsense");
    clock.fire();
    assert.equal(api.el.getAttribute("data-look"), "state_send_idle");
  });

  it("keeps the place helper of the shipped character", () => {
    const { place } = character();
    const spot = place({ view: { w: 100, h: 100 }, size: { w: 20, h: 20 }, avoid: [{ x: 80, y: 80, w: 20, h: 20 }] });
    assert.equal(spot.overlap, 0);
  });
});
