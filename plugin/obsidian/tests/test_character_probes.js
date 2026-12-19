// Edge and failure-path tests for the Compass character (character.js) and the words the
// note layer (notes.js) gives it. Run with `node --test`.
//
// Themes: place() given degenerate boxes and malformed obstacles; a page whose character
// module is missing or broken; a done status of an earlier send round; the counts of the
// "Got it" words with mixed marks, choices and widgets that fail.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const COMPASS_REVIEW = path.join(__dirname, "..", "compass-review");
const character = require(path.join(COMPASS_REVIEW, "character.js"));
const notes = require(path.join(COMPASS_REVIEW, "notes.js"));
const { builtIns } = require(path.join(COMPASS_REVIEW, "widgets", "index.js"));

const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

const TEXT = "The p99 target looks too low for checkout during the sale window";
const OPTIONS = [
  { id: "opt-flat", kind: "text", text: "Flat layout." },
  { id: "opt-keep", kind: "text", label: "Keep the nested layout. " },
  { id: "opt-dots", kind: "text", label: "..." },
];

function choiceSet(doc, id) {
  const set = doc.createElement("fieldset");
  set.setAttribute("data-answer-id", id);
  set.setAttribute("data-widget", "choice");
  set.setAttribute("data-options", JSON.stringify(OPTIONS));
  const area = doc.createElement("textarea");
  set.appendChild(area);
  return set;
}

function widgetSet(doc, type, id) {
  const set = doc.createElement("div");
  set.setAttribute("data-widget", type);
  set.setAttribute("data-widget-id", id);
  return set;
}

// A layer over a one-card page. `module` is the character module handed to mount.
function layerWith({ module = character, hostFlags = {}, extraWidgets = [], sets = [] } = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  for (const make of sets) root.appendChild(make(doc));
  const card = {
    id: "c1", title: "Latency budget", text: TEXT, box: { x: 0, y: 0, w: 700, h: 400 },
    runs: [{ start: 0, end: TEXT.length, box: { x: 0, y: 0, w: 700, h: 40 } }], elements: [], blocks: [],
  };
  const page = { slides: [{ id: "s1", title: "Budget", number: 1, cards: [card] }] };
  const host = Object.assign(kit.makeHost(), hostFlags);
  const clock = kit.makeClock(Date.UTC(2026, 11, 19, 12, 0, 0), 1000);
  const layer = notes.mount({
    doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {},
    character: module, widgets: builtIns.concat(extraWidgets),
  });
  const words = () => kit.descendants(doc.body).filter((e) => e.classList.contains("cn-character-message") && !kit.isHidden(e));
  const mark = (kind, text = "mark") => {
    const id = layer.draw({ cardId: "c1", area: { x: 10, y: 10, w: 100, h: 20 }, kind });
    layer.say(id, text);
    return id;
  };
  const send = () => {
    const button = kit.descendants(doc.body).find((e) => e.localName === "button" && /^Send to Compass/.test(kit.visibleText(e)));
    assert.ok(button, "the Send button is drawn");
    button.click();
  };
  return { doc, root, host, layer, words, mark, send };
}

const spoken = (ctx) => ctx.words().map((e) => kit.visibleText(e));

describe("place: degenerate boxes", () => {
  const finite = (spot) => ["x", "y", "w", "h", "overlap"].every((k) => Number.isFinite(spot[k]));
  it("returns finite numbers inside the view, or pinned to its corner when the figure is larger than the view", () => {
    /** Adversarial where: a figure larger than the view, a zero or non-finite view, a figure
     *  of no size, or an obstacle with a NaN or infinite side makes place() return NaN,
     *  Infinity or a negative coordinate, which the layer writes into left/top as "NaNpx". */
    const rows = [
      { name: "figure wider and taller than the view", spec: { view: { x: 5, y: 7, w: 50, h: 40 }, size: { w: 200, h: 100 }, avoid: [] }, at: { x: 5, y: 7 } },
      { name: "figure taller only", spec: { view: { x: 0, y: 0, w: 500, h: 40 }, size: { w: 64, h: 64 }, avoid: [] }, at: { x: 436, y: 0 } },
      { name: "zero-size view", spec: { view: { x: 3, y: 4, w: 0, h: 0 }, size: { w: 64, h: 64 }, avoid: [] }, at: { x: 3, y: 4 } },
      { name: "negative view size", spec: { view: { x: 0, y: 0, w: -10, h: -10 }, size: { w: 64, h: 64 }, avoid: [] }, at: { x: 0, y: 0 } },
      { name: "NaN view", spec: { view: { x: NaN, y: NaN, w: NaN, h: NaN }, size: { w: 64, h: 64 }, avoid: [] }, at: { x: 0, y: 0 } },
      { name: "view missing", spec: { size: { w: 64, h: 64 }, avoid: [] }, at: { x: 0, y: 0 } },
      { name: "size missing", spec: { view: { x: 0, y: 0, w: 100, h: 100 }, avoid: [] } },
      { name: "NaN size", spec: { view: { x: 0, y: 0, w: 100, h: 100 }, size: { w: NaN, h: NaN }, avoid: [] } },
      { name: "no spec", spec: undefined },
      { name: "obstacles with NaN and Infinity sides", spec: { view: { x: 0, y: 0, w: 300, h: 300 }, size: { w: 64, h: 64 }, avoid: [{ x: 0, y: 0, w: NaN, h: 300 }, { x: 0, y: 0, w: Infinity, h: 300 }, { x: 0, y: 0, w: 100, h: -5 }, { x: 10, y: 10, w: 0, h: 0 }] }, at: { x: 236, y: 236 } },
      { name: "avoid is not a list", spec: { view: { x: 0, y: 0, w: 300, h: 300 }, size: { w: 64, h: 64 }, avoid: { x: 0, y: 0, w: 300, h: 300 } }, at: { x: 236, y: 236 } },
    ];
    for (const row of rows) {
      let spot;
      assert.doesNotThrow(() => { spot = character.place(row.spec); }, row.name);
      assert.ok(finite(spot), `${row.name}: ${JSON.stringify(spot)}`);
      assert.ok(spot.overlap >= 0, `${row.name}: overlap is not negative`);
      if (row.at) assert.deepEqual({ x: spot.x, y: spot.y }, row.at, row.name);
    }
  });

  it("reports the least overlap that any position of the figure can reach", () => {
    /** Adversarial where: place() settles on a candidate spot that is not optimal (a
     *  candidate list that misses an edge of an obstacle), so the figure covers a note
     *  although a freer spot existed. Optimality is compared with a brute-force scan of
     *  every whole-pixel position on pseudo-random layouts. */
    let seed = 20261219;
    const next = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
    const shared = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
    for (let round = 0; round < 40; round++) {
      const view = { x: 0, y: 0, w: 60 + next(40), h: 60 + next(40) };
      const size = { w: 8 + next(20), h: 8 + next(20) };
      const avoid = Array.from({ length: 1 + next(5) }, () => ({ x: next(view.w), y: next(view.h), w: 1 + next(40), h: 1 + next(40) }));
      const spot = character.place({ view, size, avoid });
      let best = Infinity;
      for (let x = 0; x <= view.w - size.w; x++) {
        for (let y = 0; y <= view.h - size.h; y++) {
          best = Math.min(best, avoid.reduce((sum, r) => sum + shared({ x, y, w: size.w, h: size.h }, r), 0));
        }
      }
      assert.equal(spot.overlap, best, `round ${round}: ${JSON.stringify({ view, size, avoid })}`);
      assert.equal(avoid.reduce((sum, r) => sum + shared(spot, r), 0), spot.overlap, `round ${round}: reported overlap is the real one`);
    }
  });
});

describe("a page whose character module is missing or broken", () => {
  it("still boots, shows the review finished and takes every host message without throwing", () => {
    /** Adversarial where: a page served with no character script (an older add-on folder), a
     *  module with no create, or a create that throws, breaks the layer's own mount or its
     *  handling of status, tour and finished messages, which would take the notes down. */
    const broken = { create() { throw new Error("no svg here"); }, place() { throw new Error("not reached"); } };
    const rows = [
      { name: "undefined", module: undefined },
      { name: "null", module: null },
      { name: "empty object", module: {} },
      { name: "create throws", module: broken },
      { name: "create returns nothing", module: { create() { return undefined; } } },
    ];
    for (const row of rows) {
      const ctx = layerWith({ module: row.module, hostFlags: { ackFinished: true } });
      ctx.mark("good");
      assert.doesNotThrow(() => {
        ctx.send();
        ctx.layer.receive({ type: "tour", steps: [{ note: "n1", text: "A change." }] });
        ctx.layer.receive({ type: "status", status: { state: "working", text: "Revising", step: null, of: null } });
        ctx.layer.receive({ type: "status", status: { state: "done", text: "Done", step: null, of: null, after_send: 1 } });
        ctx.layer.refresh();
        ctx.layer.receive({ type: "finished" });
      }, row.name);
      assert.match(kit.visibleText(ctx.doc.body), /Review finished/, `${row.name}: the review still reads as finished`);
      assert.equal(ctx.host.of("send").length, 1, `${row.name}: the send was posted`);
    }
  });
});

describe("a done status of an earlier send round", () => {
  it("says nothing and keeps the working look until the done of the newest send arrives", () => {
    /** Adversarial where: a done written before the latest send (after_send below the send
     *  count) is spoken as "All done, thank you!" while Compass is working on the new send, so
     *  the page claims the work is finished and shows the done look over a pending send. */
    const ctx = layerWith();
    ctx.mark("good");
    ctx.send();
    ctx.layer.receive({ type: "tour", steps: [{ note: "ghost", text: "An old change." }] });
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Done", step: null, of: null, after_send: 0 } });
    assert.deepEqual(spoken(ctx), [], "an earlier round's done is not spoken");
    const looks = kit.descendants(ctx.doc.body).filter((e) => e.classList.contains("cn-character")).map((e) => e.getAttribute("data-look"));
    assert.deepEqual(looks, ["working"], "the figure keeps working");
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Done", step: null, of: null, after_send: 1 } });
    assert.equal(spoken(ctx).length, 1);
    assert.match(spoken(ctx)[0], /^All done, thank you!/);
  });
});

describe("the done words and the tour they announce", () => {
  it("do not promise a tour for steps whose notes do not exist", () => {
    /** Adversarial where: the words count every step the host sent ("2 changes: the tour
     *  starts now.") although the tour skips steps of notes that are gone, so the page promises a
     *  tour that never starts or counts changes it will not show. */
    const ctx = layerWith();
    ctx.mark("good");
    ctx.send();
    ctx.layer.receive({ type: "tour", steps: [{ note: "ghost-1", text: "Ghost one." }, { note: "ghost-2", text: "Ghost two." }] });
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Done", step: null, of: null, after_send: 1 } });
    const shown = kit.visibleText(ctx.doc.body);
    assert.doesNotMatch(shown, /Ghost one/, "no tour step plays for a note that does not exist");
    const words = spoken(ctx).join(" ");
    assert.doesNotMatch(words, /tour starts now/, `the words promise a tour that does not start: ${words}`);
  });
});

describe("the Got it words", () => {
  it("count each kind of mark and read a picked choice, whatever the widgets do when asked", () => {
    /** Adversarial where: the counts drop a kind or use the wrong plural ("1 needs research",
     *  "2 need research"), a picked option is named by its raw id or keeps its trailing full
     *  stop ("Flat layout..."), a widget whose save throws blanks the whole message or the
     *  other widgets' choices, or asking a widget for its record posts a widget message. */
    const boom = { name: "boom", fields: ["id"] };
    const boomFactory = (host) => ({
      draw(parent) { return parent; },
      state() { return { id: "boom-1" }; },
      save() { throw new Error("save failed"); },
      restore() {},
    });
    const ctx = layerWith({ extraWidgets: [{ type: boom, factory: boomFactory }], sets: [(doc) => widgetSet(doc, "boom", "boom-1"), (doc) => choiceSet(doc, "c-q")] });
    for (const kind of ["good", "good", "bad", "research", "note"]) ctx.mark(kind);
    const choice = kit.descendants(ctx.root).filter((e) => e.getAttribute("role") === "radio");
    assert.equal(choice.length, 3, "the choice widget is drawn");
    choice[0].click();
    const before = ctx.host.of("widget").length;
    ctx.layer.receive({ type: "finished" });
    assert.equal(ctx.host.of("widget").length, before, "asking for the record posts nothing");
    assert.deepEqual(spoken(ctx), ["Got it: 2 marked Good, 1 marked Bad, 1 needs research, 1 note. Chosen: Flat layout."]);
  });

  it("never print a Chosen entry with no words in it", () => {
    /** Adversarial where: an option whose label is all full stops and spaces loses every
     *  character to the trailing-stop trim and the message reads "Chosen: .". */
    const ctx = layerWith({ sets: [(doc) => choiceSet(doc, "c-q")] });
    const choice = kit.descendants(ctx.root).filter((e) => e.getAttribute("role") === "radio");
    choice[2].click();
    ctx.layer.receive({ type: "finished" });
    assert.doesNotMatch(spoken(ctx).join(" "), /Chosen: \./);
  });
});
