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

const SVG_NS = "http://www.w3.org/2000/svg";
const GRID = 32;
const COLOUR = { body: "#82c4ff", shade: "#4a86c4", shadow: "#252e3a", tip: "#ff5a52", tail: "#9aa5b4", amber: "#ffd166", white: "#f1f4f8" };
const svgOf = (made) => all(made.el).find((e) => e.localName === "svg");
const needleOf = (made) => all(made.el).find((e) => e.getAttribute("data-part") === "needle");
const framesOf = (needle) => needle.childNodes.filter((e) => e.nodeType === 1 && e.localName === "g" && e.hasAttribute("data-heading"));
const blinkOf = (group) => group.childNodes.find((e) => e.nodeType === 1 && e.localName === "animate");

/** `{ "x,y": colour }` painted by the rects under `scope`, skipping groups for which `skip(group)` is true. */
function painted(scope, skip = () => false) {
  const found = {};
  const walk = (node, fill) => {
    if (node.localName === "g" && skip(node)) return;
    const colour = node.getAttribute("fill") || fill;
    if (node.localName === "rect") {
      const [x, y, w] = ["x", "y", "width"].map((a) => Number(node.getAttribute(a)));
      for (let dx = 0; dx < w; dx++) found[`${x + dx},${y}`] = colour;
    }
    for (const child of node.childNodes) if (child.nodeType === 1) walk(child, colour);
  };
  walk(scope, null);
  return found;
}
const cellsOf = (map, colour) => Object.entries(map).filter(([, c]) => c === colour).map(([k]) => k.split(",").map(Number));

/** The figure of a look as it shows at step `step` of its animation: the body, the face, the mark and the needle frame visible then. */
function pictureAt(made, step) {
  return painted(svgOf(made), (g) => {
    if (g.getAttribute("data-part") === "mark") return true;
    const blink = blinkOf(g);
    if (!g.hasAttribute("data-heading") || g.getAttribute("data-part") === "needle" || !blink) return false;
    return blink.getAttribute("values").split(";")[step] !== "1";
  });
}

/** The heading the red half of the arrow points at, in degrees clockwise from north, from the centres of its red and grey pixels. */
function pointing(frame) {
  const map = painted(frame);
  const centre = (cells) => cells.reduce(([sx, sy], [x, y]) => [sx + x / cells.length, sy + y / cells.length], [0, 0]);
  const [tx, ty] = centre(cellsOf(map, COLOUR.tip));
  const [gx, gy] = centre(cellsOf(map, COLOUR.tail));
  return (Math.atan2(tx - gx, gy - ty) * 180 / Math.PI + 360) % 360;
}
const apart = (a, b) => Math.min(Math.abs(a - b) % 360, 360 - (Math.abs(a - b) % 360));

describe("the figure", () => {
  it("is a 32 by 32 crisp pixel grid of whole cells, named for a screen reader per look, moved by CSS and SMIL only", () => {
    /** Adversarial where: the art is a scaled bitmap or a smooth vector drawn
     *  off the grid, a rotate or scale transform moves pixels off whole cells,
     *  two looks share one accessible name so a screen reader cannot tell them
     *  apart, or a script, image or external file does the moving. */
    const names = new Set();
    for (const look of LOOKS) {
      const { made } = standalone(look);
      const svg = svgOf(made);
      assert.ok(svg, `${look}: no inline svg`);
      assert.equal(svg.getAttribute("viewBox"), `0 0 ${GRID} ${GRID}`);
      assert.equal(svg.getAttribute("shape-rendering"), "crispEdges");
      assert.equal(svg.getAttribute("role"), "img");
      const name = kit.accName(svg);
      assert.match(name, /Compass/);
      names.add(name);
      const cells = all(svg).filter((e) => e.localName === "rect");
      assert.ok(cells.length >= 60, `${look}: a figure is drawn from pixel rects, found ${cells.length}`);
      for (const cell of cells) {
        const [x, y, w, h] = ["x", "y", "width", "height"].map((a) => Number(cell.getAttribute(a)));
        for (const v of [x, y, w, h]) assert.ok(Number.isInteger(v), `${look}: a pixel is a whole cell, got ${v}`);
        assert.ok(x >= 0 && y >= 0 && x + w <= GRID && y + h <= GRID, `${look}: a pixel stays inside the ${GRID} by ${GRID} grid`);
      }
      for (const e of all(svg)) {
        assert.ok(["g", "rect", "animate"].includes(e.localName), `${look}: ${e.localName} is not a rect, a group or an animate`);
        assert.equal(e.getAttribute("transform"), null, `${look}: a transform moves pixels off the grid`);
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
     *  spin, the spin stops short of a turn or skips headings, two frames show
     *  at once or none shows, a frame's red half points away from its
     *  data-heading, or done still moves or points off north. */
    const steps = (look) => {
      const { made } = standalone(look);
      const needle = needleOf(made);
      assert.ok(needle, `${look}: no element with data-part="needle"`);
      const frames = framesOf(needle);
      for (const frame of frames) {
        const heading = Number(frame.getAttribute("data-heading"));
        assert.ok(apart(pointing(frame), heading) <= 12, `${look}: the frame of ${heading} points at ${pointing(frame).toFixed(1)}`);
      }
      const blinks = frames.map(blinkOf);
      if (blinks.every((b) => !b)) return { needle, frames, sequence: frames.map((f) => Number(f.getAttribute("data-heading"))), dur: null };
      const values = blinks.map((b) => {
        assert.ok(b, `${look}: every frame of a moving needle has its own animate`);
        assert.equal(b.getAttribute("attributeName"), "opacity");
        assert.equal(b.getAttribute("calcMode"), "discrete");
        assert.equal(b.getAttribute("repeatCount"), "indefinite");
        return b.getAttribute("values").split(";");
      });
      const durs = new Set(blinks.map((b) => b.getAttribute("dur")));
      assert.equal(durs.size, 1, `${look}: the frames share one clock`);
      const length = values[0].length;
      const sequence = [];
      for (let step = 0; step < length; step++) {
        const shown = frames.filter((_, i) => values[i][step] === "1");
        assert.equal(shown.length, 1, `${look}: exactly one frame shows at step ${step}`);
        sequence.push(Number(shown[0].getAttribute("data-heading")));
      }
      frames.forEach((f, i) => assert.equal(f.getAttribute("opacity"), values[i][0], `${look}: a frame starts as its first step says`));
      return { needle, frames, sequence, dur: [...durs][0] };
    };

    const working = steps("working");
    assert.deepEqual(working.sequence, Array.from({ length: 24 }, (_, i) => 15 * i), "working: 24 steps of 15 degrees round a full circle");
    assert.equal(working.dur, "1.2s");
    assert.equal(working.needle.getAttribute("data-heading"), String(working.sequence[0]), "working: data-heading is the heading the turn starts at");

    const waiting = steps("waiting");
    const signed = waiting.sequence.map((h) => (h > 180 ? h - 360 : h));
    assert.deepEqual(signed, [0, 30, -30, 15, -15, 0, 0, 0], "waiting: a wobble on both sides of north that settles");
    assert.equal(waiting.dur, "1.6s");
    assert.equal(waiting.needle.getAttribute("data-heading"), "0");

    const done = steps("done");
    assert.deepEqual(done.sequence, [0], "done: one frame");
    assert.equal(done.dur, null, "done: the needle does not move");
    assert.equal(done.needle.getAttribute("data-heading"), "0", "done: the needle points north");
  });

  it("hops when done and waves when waiting, with the mark of the look blinking", () => {
    /** Adversarial where: the three looks draw one body, done stays on the
     *  ground or loses its shadow, waiting has no waving arm, the disc rim
     *  keeps one colour, or a mark is missing, does not blink or shows on the
     *  working look. */
    const looks = Object.fromEntries(LOOKS.map((look) => [look, standalone(look).made]));
    const picture = Object.fromEntries(LOOKS.map((look) => [look, pictureAt(looks[look], 0)]));
    const body = (look) => cellsOf(picture[look], COLOUR.body).concat(cellsOf(picture[look], COLOUR.shade));
    const top = (look) => Math.min(...body(look).filter(([x]) => x >= 8 && x <= 23).map(([, y]) => y));
    const bottom = (look) => Math.max(...body(look).map(([, y]) => y));
    assert.equal(top("working") - top("done"), 2, "done: the head is two cells higher");
    assert.ok(bottom("done") < bottom("working"), "done: the body leaves the ground");
    assert.ok(cellsOf(picture.done, COLOUR.shadow).every(([, y]) => y === GRID - 1) && cellsOf(picture.done, COLOUR.shadow).length >= 8, "done: a shadow on the ground");
    assert.equal(cellsOf(picture.working, COLOUR.shadow).length, 0, "working: no shadow");
    const arm = (look) => body(look).filter(([x, y]) => x <= 3 && y <= 12);
    assert.ok(arm("waiting").length >= 5, "waiting: an arm is up on the left");
    assert.equal(arm("working").length, 0, "working: no arm up");
    const rim = (look) => picture[look][`${9},${20 - (look === "done" ? 2 : 0)}`];
    assert.deepEqual(LOOKS.map(rim), [COLOUR.white, COLOUR.body, COLOUR.amber], "the disc rim: white working, blue done, amber waiting");
    const marks = Object.fromEntries(LOOKS.map((look) => [look, all(looks[look].el).find((e) => e.getAttribute("data-part") === "mark")]));
    assert.equal(marks.working, undefined, "working: no mark");
    assert.equal(blinkOf(marks.done).getAttribute("values"), "1;1;1;0");
    assert.equal(blinkOf(marks.waiting).getAttribute("values"), "1;0");
    const corner = (look) => Object.keys(painted(marks[look])).map((k) => k.split(",").map(Number));
    assert.ok(corner("done").every(([x, y]) => x < 8 && y < 8), "done: the sparkle sits top left");
    assert.ok(corner("waiting").every(([x, y]) => x >= 24 && y < 10), "waiting: the exclamation mark sits top right");
    for (const look of ["done", "waiting"]) {
      for (const key of Object.keys(painted(marks[look]))) assert.equal(picture[look][key], undefined, `${look}: the mark covers the figure at ${key}`);
    }
  });

  it("holds still under the reader's reduced-motion setting, on every look it takes, and moves again when the setting goes off", () => {
    /** Adversarial where: reduced motion is read once and a look drawn later
     *  plays its animation, the change of the setting is ignored, or dispose
     *  leaves the listener behind. */
    const proto = Object.getPrototypeOf(new kit.FakeDocument().createElementNS(SVG_NS, "svg"));
    const had = { pause: proto.pauseAnimations, unpause: proto.unpauseAnimations };
    proto.pauseAnimations = function () { this.paused = true; };
    proto.unpauseAnimations = function () { this.paused = false; };
    try {
      const listeners = new Set();
      const media = { matches: true, addEventListener: (_, f) => listeners.add(f), removeEventListener: (_, f) => listeners.delete(f) };
      const doc = new kit.FakeDocument();
      doc.defaultView = { matchMedia: (query) => { assert.match(query, /prefers-reduced-motion:\s*reduce/); return media; } };
      const root = doc.createElement("div");
      doc.body.appendChild(root);
      const made = character().create({ doc, root, look: "working" });
      assert.equal(svgOf(made).paused, true, "working: paused");
      made.setLook("waiting");
      assert.equal(svgOf(made).paused, true, "a look drawn later is paused too");
      media.matches = false;
      for (const f of listeners) f();
      assert.equal(svgOf(made).paused, false, "the setting going off plays the figure");
      made.setLook("done");
      assert.equal(svgOf(made).paused, false);
      made.dispose();
      assert.equal(listeners.size, 0, "dispose removes the listener");
    } finally {
      proto.pauseAnimations = had.pause;
      proto.unpauseAnimations = had.unpause;
    }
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
    assert.deepEqual(shown().map((e) => kit.visibleText(e)), ["Ready for you"], "only the look's own line before any say()");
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
  it("shows the working look while Compass works and the done look with the words once it is done", () => {
    /** Adversarial where: the character stays in the working look after done,
     *  shows done before Compass says so, or a second mount draws a second
     *  figure. */
    const ctx = layerWith();
    const look = () => named(ctx.doc.body, "cn-character").map((e) => e.getAttribute("data-look"));
    ctx.layer.receive({ type: "status", status: WORKING });
    assert.deepEqual(look(), ["working"]);
    assert.deepEqual(messageOf(ctx).map((e) => kit.visibleText(e)), ["Working on your notes"], "only the working line, no done message, while working");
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
