// Tests for the Compass character of the review page
// (`plugin/obsidian/compass-review/character.js`, shown by the note layer in
// `notes.js`), run with `node --test`.
//
// What they pin.
//
//   character.js exports create(options), place(spec) and LOOKS (the same object is
//   the browser global CompassCharacter).
//
//   create({ doc, root, look }) draws into `root` one element of class "cn-character"
//   carrying data-look ("working", "done" or "waiting") and returns
//   { el, setLook(look), say(text), dismiss() }.
//     - The figure is an inline SVG (class "cn-character-art") on a 16 by 16 grid:
//       viewBox "0 0 16 16", shape-rendering "crispEdges", role "img", an accessible
//       name that holds "Compass" and differs between the three looks. Its pixels are
//       <rect> elements on whole-number cells inside the grid.
//     - The needle is the element with data-part="needle" and data-heading, the angle
//       in degrees clockwise from north. working: SMIL <animateTransform type="rotate">
//       repeating indefinitely through a full turn. done: still, data-heading "0". waiting:
//       an indefinite <animateTransform type="rotate"> that stays within 90 degrees of
//       north (a wobble, not a spin).
//     - Only CSS and SMIL move it: no script, foreignObject, image or external url.
//     - say(text) fills the element of class "cn-character-message", role "status",
//       aria-live "polite" and shows it; a click on it hides it; the figure stays.
//   place({ view, size, avoid }) -> { x, y, w, h, overlap }: where the figure and its
//   message sit, inside `view`, off every rect of `avoid`; `overlap` is the area still
//   shared with `avoid` (0 when a free spot exists). An entry of `avoid` that is not a
//   rect is ignored.
//
// The note layer takes the module as the mount option `character`. It shows the
// working look on a status { state: "working" }; on status { state: "done" } the done
// look and the message "All done, thank you! N changes: the tour starts now." (N the
// steps of the tour; "1 change" for one) or "All done, thank you! Nothing changed on this
// page." with no step. A finished review (host message { type: "finished" }) gets the
// message "Got it: <n> marked <Kind>." naming what it took, before it reads as closed.
// No message the layer or the character shows says "reload".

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

const LOOKS = ["working", "done", "waiting"];
const TEXT = "The p99 target looks too low for checkout during the sale window";

function standalone(look) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const made = character().create({ doc, root, look });
  return { doc, root, made };
}
const all = (scope) => kit.descendants(scope);
const named = (scope, cls) => all(scope).filter((e) => e.classList.contains(cls));
const numbers = (text) => String(text || "").split(/[\s;,]+/).filter(Boolean).map(Number);

// A page with the note layer mounted and the character module given to it. The layer holds
// the notes n0 .. n(tourNotes - 1), the notes the tour steps of `steps()` name.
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
    doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, character: character(), saved,
  });
  return { doc, root, host, layer };
}
const messageOf = (ctx) => named(ctx.doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
const WORKING = { state: "working", text: "Revising the plan", step: null, of: null };
const DONE = { state: "done", text: "Plan revised", step: null, of: null };
const steps = (n) => Array.from({ length: n }, (_, i) => ({ note: `n${i}`, text: `Change ${i}.` }));

describe("the figure", () => {
  it("is a 16 by 16 crisp pixel grid of whole cells, named for a screen reader per look, moved by CSS and SMIL only", () => {
    /** Adversarial where: the art is a scaled bitmap or a smooth vector drawn
     *  off the grid, two looks share one accessible name so a screen reader
     *  cannot tell them apart, or a script, image or external file does the
     *  moving. */
    const names = new Set();
    for (const look of LOOKS) {
      const { made } = standalone(look);
      const svg = all(made.el).find((e) => e.localName === "svg");
      assert.ok(svg, `${look}: no inline svg`);
      assert.equal(svg.getAttribute("viewBox"), "0 0 16 16");
      assert.equal(svg.getAttribute("shape-rendering"), "crispEdges");
      assert.equal(svg.getAttribute("role"), "img");
      const name = kit.accName(svg);
      assert.match(name, /Compass/);
      names.add(name);
      const cells = all(svg).filter((e) => e.localName === "rect");
      assert.ok(cells.length >= 12, `${look}: a figure is drawn from pixel rects, found ${cells.length}`);
      for (const cell of cells) {
        const [x, y, w, h] = ["x", "y", "width", "height"].map((a) => Number(cell.getAttribute(a)));
        for (const v of [x, y, w, h]) assert.ok(Number.isInteger(v), `${look}: a pixel is a whole cell, got ${v}`);
        assert.ok(x >= 0 && y >= 0 && x + w <= 16 && y + h <= 16, `${look}: a pixel stays inside the 16 by 16 grid`);
      }
      for (const e of all(made.el)) {
        assert.ok(!["script", "foreignobject", "image", "iframe"].includes(e.localName), `${look}: ${e.localName} is not allowed`);
        for (const a of ["href", "xlink:href", "src"]) {
          const v = e.getAttribute(a);
          assert.ok(v === null || v.startsWith("#"), `${look}: ${a}=${v} points outside the figure`);
        }
        if (e.localName === "style") assert.doesNotMatch(e.textContent || "", /@import|url\(\s*["']?(?:https?:|\/\/)/i);
      }
    }
    assert.equal(names.size, 3, "each look has its own accessible name");
  });

  it("moves its needle by the look: working turns a full circle, waiting wobbles near north, done points north and is still", () => {
    /** Adversarial where: the three looks share one animation, the wobble is a
     *  spin, the spin stops short of a turn, or done still moves or points off
     *  north. */
    const rotation = (look) => {
      const { made } = standalone(look);
      const needle = all(made.el).find((e) => e.getAttribute("data-part") === "needle");
      assert.ok(needle, `${look}: no element with data-part="needle"`);
      const moves = all(needle).concat(all(made.el).filter((e) => e.parentNode === needle)).filter((e) => e.localName === "animatetransform" || e.localName === "animateTransform");
      return { needle, moves: [...new Set(moves)] };
    };
    const working = rotation("working");
    assert.equal(working.moves.length, 1, "working: one rotating animation on the needle");
    const spin = working.moves[0];
    assert.equal(spin.getAttribute("type"), "rotate");
    assert.equal(spin.getAttribute("repeatCount"), "indefinite");
    const turn = numbers(spin.getAttribute("values") || `${spin.getAttribute("from")} ${spin.getAttribute("to")}`).filter((v) => !Number.isNaN(v));
    assert.ok(Math.max(...turn) - Math.min(...turn) >= 360, `working: the needle goes through a full turn, got ${turn}`);

    const waiting = rotation("waiting");
    assert.equal(waiting.moves.length, 1, "waiting: one rotating animation on the needle");
    assert.equal(waiting.moves[0].getAttribute("type"), "rotate");
    assert.equal(waiting.moves[0].getAttribute("repeatCount"), "indefinite");
    const swing = numbers(waiting.moves[0].getAttribute("values") || `${waiting.moves[0].getAttribute("from")} ${waiting.moves[0].getAttribute("to")}`);
    assert.ok(Math.max(...swing.map(Math.abs)) <= 90 && Math.max(...swing) !== Math.min(...swing), `waiting: a wobble within 90 degrees of north, got ${swing}`);

    const done = rotation("done");
    assert.equal(done.needle.getAttribute("data-heading"), "0", "done: the needle points north");
    for (const move of done.moves) assert.notEqual(move.getAttribute("repeatCount"), "indefinite", "done: nothing repeats");
  });

  it("changes look in place with setLook and refuses an unknown look", () => {
    /** Adversarial where: a look change draws a second figure beside the
     *  first, leaves data-look on the old value, or an unknown word is stored
     *  and leaves the figure blank. */
    const { root, made } = standalone("working");
    for (const look of ["done", "waiting", "working"]) {
      made.setLook(look);
      assert.equal(named(root, "cn-character").length, 1);
      assert.equal(made.el.getAttribute("data-look"), look);
    }
    made.setLook("sideways");
    assert.ok(LOOKS.includes(made.el.getAttribute("data-look")), "an unknown look leaves a valid look in place");
    assert.equal(named(root, "cn-character").length, 1);
  });
});

describe("its message", () => {
  it("is a polite status region that shows the words, closes on a click and leaves the figure", () => {
    /** Adversarial where: the words appear in a plain element a screen reader
     *  never announces, a click does nothing or removes the figure too, or a
     *  message shows before any is said. */
    const { doc, made } = standalone("done");
    const shown = () => named(doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
    assert.equal(shown().length, 0, "no message before say()");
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
    // The only room left is the 120 by 96 cell at the top left, touching both obstacles along an edge.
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
  it("shows the working look while Compass works and the done look with the words once it is done", () => {
    /** Adversarial where: the character stays in the working look after done,
     *  shows done before Compass says so, or a second mount draws a second
     *  figure. */
    const ctx = layerWith();
    const look = () => named(ctx.doc.body, "cn-character").map((e) => e.getAttribute("data-look"));
    ctx.layer.receive({ type: "status", status: WORKING });
    assert.deepEqual(look(), ["working"]);
    assert.equal(messageOf(ctx).length, 0, "no done message while working");
    ctx.layer.receive({ type: "status", status: DONE });
    assert.deepEqual(look(), ["done"]);
    assert.match(kit.visibleText(messageOf(ctx)[0]), /^All done, thank you!/);
  });

  it("names the number of tour steps, in either arrival order, and says nothing changed when there is none", () => {
    /** Adversarial where: the count comes from the wrong list, a tour that
     *  arrives after done leaves the first words in place, one change reads
     *  "1 changes", or a done with no step claims a change. */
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
