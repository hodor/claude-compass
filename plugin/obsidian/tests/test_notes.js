// Tests for the note layer of the Compass Review add-on
// (`plugin/obsidian/compass-review/notes.js`), run with `node --test`.
//
// The layer's anchoring functions work on a plain-data model of a page, so
// these tests need no DOM and no Obsidian:
//
//   page  = { slides: [slide] }
//   slide = { id, title, number, cards: [card] }
//   card  = { id, title, text, box, runs: [run], elements: [element] }
//   run   = { start, end, box }       a stretch of card.text and where it is drawn
//   element = { id, kind, box }       a picture, diagram node or diagram edge
//   box   = { x, y, w, h }            page coordinates
//
// Anchoring exports exercised here:
//   recordAnchor(page, { cardId, area }) -> record
//   findAnchor(page, record)             -> { status, slideId, cardId, elementId, box }
//   moveAnchor(record, share, by)        -> record
//
// A record is { slideId, cardId, elementId, share, quote, prefix, suffix,
// slideTitle, cardTitle, byHand } where `share` is the area as fractions of the
// element's box (the card's box when elementId is null) and `byHand` is true
// once the mark was placed by hand.

const { describe, it, mock, afterEach } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const NOTES_PATH = path.join(__dirname, "..", "compass-review", "notes.js");
// Required inside each test so a load failure fails that test on its own.
function notes() { return require(NOTES_PATH); }

// `code` with the body of the function `boot` (the one place that reads the page's
// own document and window) cut out.
function withoutBoot(code) {
  const head = /\bfunction\s+boot\s*\(|\bboot\s*[:=]\s*(?:async\s+)?(?:function\b|\([^)]*\)\s*=>)|\bboot\s*\([^)]*\)\s*\{/.exec(code);
  if (!head) return code;
  const open = code.indexOf("{", head.index);
  let depth = 0;
  let end = open;
  for (; end < code.length; end++) {
    if (code[end] === "{") depth++;
    else if (code[end] === "}" && --depth === 0) break;
  }
  return code.slice(0, head.index) + code.slice(end + 1);
}

// ---- stand-in page ----
const CHAR_W = 8;
const CARD_BOX = { x: 60, y: 40, w: 1200, h: 800 };

function wordSpans(text) {
  const spans = [];
  let pos = 0;
  for (const w of text.split(" ")) { spans.push({ start: pos, end: pos + w.length }); pos += w.length + 1; }
  return spans;
}
function makeCard(id, title, text, opts = {}) {
  const box = { ...(opts.box || CARD_BOX) };
  const runs = wordSpans(text).map((s) => ({
    start: s.start, end: s.end,
    box: { x: box.x + s.start * CHAR_W, y: box.y + 20, w: (s.end - s.start) * CHAR_W, h: 16 },
  }));
  return { id, title, text, box, runs, elements: opts.elements || [] };
}
function makeSlide(id, title, number, cards) { return { id, title, number, cards }; }
// The area over words `from`..`to` (inclusive) of a card's text, inset by one
// pixel so it overlaps no neighbouring word.
function wordArea(card, from, to) {
  const spans = wordSpans(card.text);
  const a = spans[from], b = spans[to];
  return { x: card.box.x + a.start * CHAR_W + 1, y: card.box.y + 22, w: (b.end - a.start) * CHAR_W - 2, h: 12 };
}
const clone = (v) => JSON.parse(JSON.stringify(v));
function slideOf(page, id) { return page.slides.find((s) => s.id === id); }
function cardOf(page, id) { for (const s of page.slides) for (const c of s.cards) if (c.id === id) return c; return null; }
function indexOfSlide(page, id) { return page.slides.findIndex((s) => s.id === id); }
function fillerSlide(id, n) {
  return makeSlide(id, `Section ${n}`, n, [makeCard(`card-${id}`, `Topic ${n}`, `Slide ${n} covers topic ${n} and nothing else from the latency work`)]);
}
function closeBox(actual, expected, label = "box") {
  for (const k of ["x", "y", "w", "h"]) {
    assert.ok(Math.abs(actual[k] - expected[k]) < 1e-6, `${label}.${k}: ${actual[k]} vs ${expected[k]}`);
  }
}
// Every slide and card property that could place a mark by position or title throws when read.
function poison(page) {
  const trap = (obj, key) => {
    delete obj[key];
    Object.defineProperty(obj, key, { get() { throw new Error(`placement read ${key}`); }, enumerable: false, configurable: true });
  };
  for (const s of page.slides) {
    for (const k of ["title", "number", "index"]) trap(s, k);
    for (const c of s.cards) trap(c, "title");
  }
  return page;
}

const LATENCY_TEXT = "The p95 latency rose to 480 ms after the cache change while the median stayed near 90 ms across all three regions";
// Twelve slides; slide 6 holds the card the notes sit on.
function twelveSlidePage() {
  const slides = [];
  for (let n = 1; n <= 12; n++) {
    if (n === 6) slides.push(makeSlide("s6", "Results", 6, [makeCard("c6", "Latency findings", LATENCY_TEXT)]));
    else slides.push(fillerSlide(`s${n}`, n));
  }
  return { slides };
}
// Three notes on card c6: words 1-2, 4-6 and 9-10 of LATENCY_TEXT.
const NOTE_WORDS = [[1, 2], [4, 6], [9, 10]];
function recordsOnSlideSix(page) {
  const card = cardOf(page, "c6");
  return NOTE_WORDS.map(([a, b]) => ({ area: wordArea(card, a, b), record: notes().recordAnchor(page, { cardId: "c6", area: wordArea(card, a, b) }) }));
}
function insertSlides(page, at, count) {
  const out = clone(page);
  const added = [];
  for (let i = 1; i <= count; i++) {
    // The first inserted slide reuses the title of the slide the notes sit on, to catch title matching.
    const title = i === 1 ? "Results" : `Inserted ${i}`;
    const cardTitle = i === 1 ? "Latency findings" : `Inserted card ${i}`;
    added.push(makeSlide(`n${i}`, title, 0, [makeCard(`nc${i}`, cardTitle, `Inserted slide ${i} has fresh words that match no note`)]));
  }
  out.slides.splice(at, 0, ...added);
  return out;
}

// ---- recording ----
describe("anchoring: recording a mark", () => {
  it("records ids, share of the card, quote with 32 characters around it, and titles", () => {
    /** Adversarial where: a record that drops one of the fields find needs (card id, share,
     *  quote, prefix, suffix) or the titles kept for the agent's check, or that stores the
     *  area in absolute pixels instead of as a share of the card. */
    const page = twelveSlidePage();
    const card = cardOf(page, "c6");
    const record = notes().recordAnchor(page, { cardId: "c6", area: wordArea(card, 1, 2) });
    assert.equal(record.slideId, "s6");
    assert.equal(record.cardId, "c6");
    assert.equal(record.elementId, null);
    assert.equal(record.quote, "p95 latency");
    assert.equal(record.prefix, "The ");
    assert.equal(record.suffix, LATENCY_TEXT.slice(15, 47));
    assert.equal(record.suffix.length, 32);
    assert.equal(record.slideTitle, "Results");
    assert.equal(record.cardTitle, "Latency findings");
    closeBox(record.share, { x: 33 / 1200, y: 22 / 800, w: 86 / 1200, h: 12 / 800 }, "share");
  });

  it("takes at most 32 characters of context and no padding at the text's edges", () => {
    /** Adversarial where: an off-by-one in the context window (31 or 33 characters), padding
     *  where the text begins or ends, or a quote spanning two words losing its second word. */
    const rows = [];
    for (const n of [31, 32, 33]) {
      const text = `${"p".repeat(n - 1)} TARGET ${"q".repeat(n - 1)}`;
      rows.push({ name: `${n} characters on each side`, text, from: 1, to: 1, quote: "TARGET", prefix: text.slice(Math.max(0, n - 32), n), suffix: text.slice(n + 6, n + 6 + Math.min(32, n)) });
    }
    rows.push({ name: "two-word quote", text: "aa bb cc dd", from: 1, to: 2, quote: "bb cc", prefix: "aa ", suffix: " dd" });
    rows.push({ name: "first word has no prefix", text: "aa bb cc dd", from: 0, to: 0, quote: "aa", prefix: "", suffix: " bb cc dd" });
    rows.push({ name: "last word has no suffix", text: "aa bb cc dd", from: 3, to: 3, quote: "dd", prefix: "aa bb cc ", suffix: "" });
    for (const row of rows) {
      const card = makeCard("k", "K", row.text);
      const page = { slides: [makeSlide("a", "A", 1, [card])] };
      const rec = notes().recordAnchor(page, { cardId: "k", area: wordArea(card, row.from, row.to) });
      assert.equal(rec.quote, row.quote, `${row.name}: quote`);
      assert.equal(rec.prefix, row.prefix, `${row.name}: prefix`);
      assert.equal(rec.suffix, row.suffix, `${row.name}: suffix`);
    }
  });

  it("records an empty quote for an area with no text under it", () => {
    /** Adversarial where: an area over a picture or blank space recording text from a card
     *  run it does not overlap, which would later place the mark by unrelated words. */
    const card = makeCard("c-img", "Chart", "Caption below the chart", {
      elements: [{ id: "img-1", kind: "image", box: { x: 100, y: 200, w: 400, h: 200 } }],
    });
    const page = { slides: [makeSlide("s1", "S", 1, [card])] };
    const rec = notes().recordAnchor(page, { cardId: "c-img", area: { x: 200, y: 300, w: 100, h: 50 } });
    assert.equal(rec.quote, "");
  });

  it("anchors to the smallest element that holds the whole area, else to the card", () => {
    /** Adversarial where: picking the first or last containing element instead of the smallest,
     *  treating an area that pokes out of an element as inside it, or excluding an area that
     *  exactly equals an element's box (the boundary). */
    const fig = { id: "fig", kind: "image", box: { x: 100, y: 100, w: 600, h: 400 } };
    const node = { id: "node-a", kind: "node", box: { x: 150, y: 150, w: 100, h: 60 } };
    const rows = [
      { name: "inside the node", area: { x: 160, y: 160, w: 50, h: 30 }, expect: "node-a" },
      { name: "inside the picture only", area: { x: 400, y: 300, w: 50, h: 30 }, expect: "fig" },
      { name: "equal to the node's box", area: { x: 150, y: 150, w: 100, h: 60 }, expect: "node-a" },
      { name: "one pixel past the node's right edge", area: { x: 150, y: 150, w: 101, h: 60 }, expect: "fig" },
      { name: "one pixel past the picture's bottom edge", area: { x: 400, y: 300, w: 50, h: 201 }, expect: null },
      { name: "outside every element", area: { x: 800, y: 600, w: 40, h: 40 }, expect: null },
    ];
    for (const order of [[fig, node], [node, fig]]) {
      const page = { slides: [makeSlide("s1", "S", 1, [makeCard("c-dia", "Diagram", "Diagram card", { elements: order })])] };
      for (const row of rows) {
        const rec = notes().recordAnchor(page, { cardId: "c-dia", area: row.area });
        assert.equal(rec.elementId, row.expect, `${row.name} (order ${order[0].id} first)`);
      }
    }
    // The share is taken against the chosen element: node box 100x60 at (150,150).
    const page = { slides: [makeSlide("s1", "S", 1, [makeCard("c-dia", "Diagram", "Diagram card", { elements: [fig, node] })])] };
    const rec = notes().recordAnchor(page, { cardId: "c-dia", area: { x: 160, y: 156, w: 50, h: 30 } });
    closeBox(rec.share, { x: 0.1, y: 0.1, w: 0.5, h: 0.5 }, "share");
  });
});

// ---- finding ----
describe("anchoring: finding a mark after a revision", () => {
  it("keeps all three notes on the same slide and card after ten slides are inserted before it", () => {
    /** Adversarial where: placing a mark by slide position, so notes on slide 6 slide to
     *  whichever slide now holds that number, or by title, so the inserted slide that reuses
     *  slide 6's title takes them. */
    const before = twelveSlidePage();
    const recorded = recordsOnSlideSix(before);
    const after = insertSlides(before, 2, 10);
    assert.equal(indexOfSlide(after, "s6"), 15);
    assert.equal(recorded.length, 3);
    for (const { area, record } of recorded) {
      const found = notes().findAnchor(after, record);
      assert.equal(found.status, "placed");
      assert.equal(found.slideId, "s6");
      assert.equal(found.cardId, "c6");
      assert.equal(found.elementId, null);
      closeBox(found.box, area);
    }
  });

  it("keeps notes when a slide and its card are renamed together", () => {
    /** Adversarial where: matching on slide or card titles, which lose every note once both
     *  are renamed in one edit, or a rename of the old title onto a different slide
     *  stealing the notes. */
    const before = twelveSlidePage();
    const recorded = recordsOnSlideSix(before);
    const after = clone(before);
    slideOf(after, "s6").title = "Speed results";
    cardOf(after, "c6").title = "Speed results detail";
    slideOf(after, "s2").title = "Results";
    cardOf(after, "card-s2").title = "Latency findings";
    for (const { area, record } of recorded) {
      const found = notes().findAnchor(after, record);
      assert.equal(found.status, "placed");
      assert.equal(found.cardId, "c6");
      assert.equal(found.slideId, "s6");
      closeBox(found.box, area);
    }
  });

  it("follows the card to another slide when it moves", () => {
    /** Adversarial where: remembering the slide id and looking for the card only inside it. */
    const before = twelveSlidePage();
    const [{ area, record }] = recordsOnSlideSix(before);
    const after = clone(before);
    const card = slideOf(after, "s6").cards.pop();
    slideOf(after, "s11").cards.push(card);
    const found = notes().findAnchor(after, record);
    assert.equal(found.status, "placed");
    assert.equal(found.cardId, "c6");
    assert.equal(found.slideId, "s11");
    closeBox(found.box, area);
  });

  it("finds a card whose id was dropped by its quoted text, even with small edits", () => {
    /** Adversarial where: giving up when the card id is gone, requiring an exact quote, or
     *  matching against the first card by index instead of the one holding the text. */
    const before = twelveSlidePage();
    const card = cardOf(before, "c6");
    const area = wordArea(card, 4, 6); // "to 480 ms"
    const record = notes().recordAnchor(before, { cardId: "c6", area });
    const rows = [
      { name: "id changed, text identical", text: LATENCY_TEXT, id: "c6-new" },
      { name: "text edited outside the quote", text: LATENCY_TEXT.replace("The p95", "Overall the p95").replace("three regions", "all regions"), id: "c6-new" },
      { name: "one character changed inside the quote", text: LATENCY_TEXT.replace("480 ms", "490 ms"), id: "c6-new" },
    ];
    for (const row of rows) {
      const after = clone(before);
      const holder = slideOf(after, "s6");
      holder.cards = [makeCard(row.id, "Renamed", row.text)];
      const found = notes().findAnchor(after, record);
      assert.equal(found.status, "placed", row.name);
      assert.equal(found.cardId, row.id, row.name);
      assert.equal(found.slideId, "s6", row.name);
    }
    // The same card, id dropped, moved to a different slide.
    const moved = clone(before);
    slideOf(moved, "s6").cards = [];
    slideOf(moved, "s9").cards.push(makeCard("c6-new", "Renamed", LATENCY_TEXT));
    const found = notes().findAnchor(moved, record);
    assert.equal(found.status, "placed");
    assert.equal(found.cardId, "c6-new");
    assert.equal(found.slideId, "s9");
  });

  it("goes by the card id over a quote that now appears on another card", () => {
    /** Adversarial where: running the text match first, so a mark whose card id is on the
     *  page jumps to another card that happens to hold the same words. */
    const before = twelveSlidePage();
    const area = wordArea(cardOf(before, "c6"), 1, 2); // "p95 latency"
    const record = notes().recordAnchor(before, { cardId: "c6", area });
    const after = clone(before);
    cardOf(after, "c6").text = "Totally rewritten summary with no trace of the earlier wording at all";
    cardOf(after, "c6").runs = makeCard("c6", "x", cardOf(after, "c6").text).runs;
    slideOf(after, "s3").cards.push(makeCard("copy", "Copy", LATENCY_TEXT));
    const found = notes().findAnchor(after, record);
    assert.equal(found.status, "placed");
    assert.equal(found.cardId, "c6");
    assert.equal(found.slideId, "s6");
  });

  it("weighs the text before and after the quote when two cards hold the same quote", () => {
    /** Adversarial where: taking the first (or last) card containing the quote and ignoring
     *  the 32 characters of context that tell the cards apart. */
    const original = makeCard("cx", "Checkout", "Checkout latency rose to 480 ms after restart on the replica fleet");
    const recordPage = { slides: [makeSlide("s1", "S", 1, [original])] };
    const record = notes().recordAnchor(recordPage, { cardId: "cx", area: wordArea(original, 2, 4) }); // "rose to 480"
    assert.equal(record.quote, "rose to 480");
    const other = makeCard("cA", "Search", "Search latency rose to 480 ms after deploy on the primary tier only");
    const match = makeCard("cB", "Checkout", "Checkout latency rose to 480 ms after restart on the replica pool");
    for (const order of [[other, match], [match, other]]) {
      const page = { slides: [makeSlide("s1", "S", 1, order.map(clone))] };
      const found = notes().findAnchor(page, record);
      assert.equal(found.status, "placed", `order ${order[0].id} first`);
      assert.equal(found.cardId, "cB", `order ${order[0].id} first`);
    }
  });

  it("places on neither card when two cards match the quote equally", () => {
    /** Adversarial where: breaking a tie by page order, which puts a note on content the
     *  reviewer never marked. */
    const original = makeCard("cx", "Checkout", "Checkout latency rose to 480 ms after restart on the replica fleet");
    const record = notes().recordAnchor({ slides: [makeSlide("s1", "S", 1, [original])] }, { cardId: "cx", area: wordArea(original, 2, 4) });
    const twin1 = makeCard("t1", "One", original.text);
    const twin2 = makeCard("t2", "Two", original.text);
    const page = { slides: [fillerSlide("f1", 1), makeSlide("s2", "Two", 2, [twin1]), makeSlide("s3", "Three", 3, [twin2])] };
    const found = notes().findAnchor(page, record);
    assert.notEqual(found.status, "placed");
    assert.equal(found.cardId, null);
    assert.equal(found.elementId, null);
  });

  it("turns a mark whose content is gone into the removed marker", () => {
    /** Adversarial where: placing a mark on the nearest or most similar card when nothing
     *  matches, or an empty quote (a picture area) matching every card. */
    const before = twelveSlidePage();
    const textRecord = notes().recordAnchor(before, { cardId: "c6", area: wordArea(cardOf(before, "c6"), 4, 6) });
    const withPicture = clone(before);
    cardOf(withPicture, "c6").elements = [{ id: "img-6", kind: "image", box: { x: 100, y: 200, w: 400, h: 200 } }];
    const pictureRecord = notes().recordAnchor(withPicture, { cardId: "c6", area: { x: 200, y: 300, w: 100, h: 50 } });
    assert.equal(pictureRecord.quote, "");
    const gone = clone(before);
    slideOf(gone, "s6").cards = [];
    const unrelated = clone(before);
    unrelated.slides[5].cards = [makeCard("c6-new", "New", "Totally unrelated paragraph about invoices and shipping rules for next year")];
    const rows = [
      { name: "card deleted, text gone", page: gone, record: textRecord },
      { name: "id dropped and text replaced", page: unrelated, record: textRecord },
      { name: "picture mark whose card was deleted", page: gone, record: pictureRecord },
    ];
    for (const row of rows) {
      const found = notes().findAnchor(row.page, row.record);
      assert.equal(found.status, "removed", row.name);
      assert.equal(found.cardId, null, row.name);
      assert.equal(found.elementId, null, row.name);
    }
  });

  it("puts a mark on the element holding its id and falls back to the card when that id is gone", () => {
    /** Adversarial where: a mark inside a diagram landing on the card, or on a different
     *  element, after the diagram is laid out again with every box moved and the elements
     *  reordered. */
    const nodeA = { id: "node-a", kind: "node", box: { x: 100, y: 100, w: 120, h: 60 } };
    const nodeB = { id: "node-b", kind: "node", box: { x: 400, y: 100, w: 120, h: 60 } };
    const edge = { id: "edge-ab", kind: "edge", box: { x: 220, y: 110, w: 180, h: 40 } };
    const before = { slides: [makeSlide("s1", "S", 1, [makeCard("c-dia", "Diagram", "Diagram card", { elements: [nodeA, nodeB, edge] })])] };
    const onNode = notes().recordAnchor(before, { cardId: "c-dia", area: { x: 430, y: 110, w: 60, h: 30 } });
    const onEdge = notes().recordAnchor(before, { cardId: "c-dia", area: { x: 250, y: 120, w: 90, h: 20 } });
    assert.equal(onNode.elementId, "node-b");
    assert.equal(onEdge.elementId, "edge-ab");
    const laidOut = { slides: [makeSlide("s1", "S", 1, [makeCard("c-dia", "Diagram", "Diagram card", {
      elements: [
        { id: "edge-ab", kind: "edge", box: { x: 260, y: 220, w: 90, h: 160 } },
        { id: "node-b", kind: "node", box: { x: 100, y: 380, w: 160, h: 80 } },
        { id: "node-a", kind: "node", box: { x: 500, y: 300, w: 120, h: 60 } },
      ],
    })])] };
    const foundNode = notes().findAnchor(laidOut, onNode);
    assert.equal(foundNode.elementId, "node-b");
    // share of node-b: x 30/120, y 10/60, w 60/120, h 30/60 -> applied to the new 160x80 box at (100,380)
    closeBox(foundNode.box, { x: 100 + 0.25 * 160, y: 380 + (10 / 60) * 80, w: 80, h: 40 });
    const foundEdge = notes().findAnchor(laidOut, onEdge);
    assert.equal(foundEdge.elementId, "edge-ab");
    closeBox(foundEdge.box, { x: 260 + (30 / 180) * 90, y: 220 + (10 / 40) * 160, w: 45, h: 80 });
    const noElement = clone(laidOut);
    noElement.slides[0].cards[0].elements = [];
    const fallback = notes().findAnchor(noElement, onNode);
    assert.equal(fallback.status, "placed");
    assert.equal(fallback.cardId, "c-dia");
    assert.equal(fallback.elementId, null);
  });

  it("covers the same share of its element at another screen size or card size", () => {
    /** Adversarial where: storing the area in pixels, so a 390 px wide layout or a resized
     *  card puts the mark over different content. */
    const image = { id: "img-1", kind: "image", box: { x: 100, y: 200, w: 400, h: 200 } };
    const before = { slides: [makeSlide("s1", "S", 1, [makeCard("c-img", "Chart", "Caption below the chart", { elements: [image] })])] };
    const record = notes().recordAnchor(before, { cardId: "c-img", area: { x: 200, y: 210, w: 100, h: 50 } });
    closeBox(record.share, { x: 0.25, y: 0.05, w: 0.25, h: 0.25 }, "share");
    const rows = [
      { name: "390 px wide layout", box: { x: 20, y: 90, w: 156, h: 70 } },
      { name: "card resized wider", box: { x: 100, y: 200, w: 800, h: 300 } },
    ];
    for (const row of rows) {
      const after = clone(before);
      after.slides[0].cards[0].elements[0].box = row.box;
      const found = notes().findAnchor(after, record);
      assert.equal(found.elementId, "img-1", row.name);
      closeBox(found.box, {
        x: row.box.x + 0.25 * row.box.w, y: row.box.y + 0.05 * row.box.h, w: 0.25 * row.box.w, h: 0.25 * row.box.h,
      }, row.name);
    }
  });

  it("never reads a slide number or a slide or card title to place a mark", () => {
    /** Adversarial where: any fallback, tie-break or cleanup path that reads slide.title,
     *  slide.number, slide.index or card.title while placing; those reads throw here. */
    const before = twelveSlidePage();
    const recorded = recordsOnSlideSix(before);
    const inserted = poison(insertSlides(before, 2, 10));
    for (const { record } of recorded) {
      assert.equal(notes().findAnchor(inserted, record).cardId, "c6");
    }
    const idDropped = clone(before);
    slideOf(idDropped, "s6").cards = [makeCard("c6-new", "Renamed", LATENCY_TEXT)];
    assert.equal(notes().findAnchor(poison(idDropped), recorded[1].record).cardId, "c6-new");
    const gone = clone(before);
    slideOf(gone, "s6").cards = [];
    assert.equal(notes().findAnchor(poison(gone), recorded[0].record).status, "removed");
  });
});

// ---- placing by hand ----
describe("anchoring: a mark moved by hand", () => {
  const before = twelveSlidePage();
  const originalArea = wordArea(cardOf(before, "c6"), 1, 2);
  const byHand = { x: 0.5, y: 0.6, w: 0.1, h: 0.05 };
  const byAgent = { x: 0.2, y: 0.3, w: 0.15, h: 0.1 };
  const secondHand = { x: 0.7, y: 0.1, w: 0.2, h: 0.2 };
  const boxOf = (share) => ({ x: CARD_BOX.x + share.x * CARD_BOX.w, y: CARD_BOX.y + share.y * CARD_BOX.h, w: share.w * CARD_BOX.w, h: share.h * CARD_BOX.h });
  const start = () => notes().recordAnchor(before, { cardId: "c6", area: originalArea });

  it("keeps your placement over an agent's move and still lets you move it again", () => {
    /** Adversarial where: an agent's move overwriting a mark you moved or resized, the order
     *  of the two moves deciding who wins, or a hand move being ignored after the first. */
    const rows = [
      { name: "agent move on an untouched mark applies", steps: [[byAgent, "agent"]], expect: byAgent },
      { name: "hand move applies", steps: [[byHand, "you"]], expect: byHand },
      { name: "agent move after a hand move is ignored", steps: [[byHand, "you"], [byAgent, "agent"]], expect: byHand },
      { name: "agent move before a hand move loses", steps: [[byAgent, "agent"], [byHand, "you"]], expect: byHand },
      { name: "a second hand move replaces the first", steps: [[byHand, "you"], [byAgent, "agent"], [secondHand, "you"]], expect: secondHand },
    ];
    for (const row of rows) {
      let record = start();
      for (const [share, by] of row.steps) record = notes().moveAnchor(record, share, by);
      const found = notes().findAnchor(before, record);
      assert.equal(found.status, "placed", row.name);
      closeBox(found.box, boxOf(row.expect), row.name);
    }
  });
});

// ---- adversarial: fixtures ----
// Seeded generator, so a population test is the same on every run.
function seeded(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function vocabulary(rand, size) {
  const syl = ["ba", "ke", "lo", "mi", "nu", "ra", "so", "ti", "vu", "za", "dre", "ply", "gon", "shi"];
  const words = new Set();
  while (words.size < size) {
    let w = "";
    for (let n = 2 + Math.floor(rand() * 3); n > 0; n--) w += syl[Math.floor(rand() * syl.length)];
    words.add(w);
  }
  return [...words];
}
function randomText(rand, vocab, minChars) {
  const words = [];
  let len = 0;
  while (len < minChars) { const w = vocab[Math.floor(rand() * vocab.length)]; words.push(w); len += w.length + 1; }
  return words.join(" ");
}
function shuffled(rand, list) {
  const out = list.slice();
  for (let i = out.length - 1; i > 0; i--) { const j = Math.floor(rand() * (i + 1)); [out[i], out[j]] = [out[j], out[i]]; }
  return out;
}
const hasLoneSurrogate = (str) => /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/.test(str);
const finiteBox = (b) => ["x", "y", "w", "h"].every((k) => Number.isFinite(b[k]));
// Every status findAnchor may return, and the fields an unplaced result nulls.
const UNPLACED_FIELDS = ["slideId", "cardId", "elementId", "box"];

// ---- adversarial: recording ----
describe("anchoring adversarial: recording at the edges of the geometry", () => {
  it("records a finite share, or refuses, when the element or the card has no size", () => {
    /** Adversarial where: dividing the area by a collapsed element or card box (width or
     *  height 0, as a hidden node or an unlaid-out card reports) stores NaN in the share, which
     *  serialises to null and later places the mark at NaN coordinates. */
    const area = { x: 100, y: 100, w: 0, h: 0 };
    const rows = [
      { name: "element with no width or height", card: makeCard("c", "C", "aa bb cc", { elements: [{ id: "z", kind: "image", box: { x: 100, y: 100, w: 0, h: 0 } }] }) },
      { name: "element with no width", card: makeCard("c", "C", "aa bb cc", { elements: [{ id: "z", kind: "image", box: { x: 100, y: 90, w: 0, h: 40 } }] }) },
      { name: "element with no height", card: makeCard("c", "C", "aa bb cc", { elements: [{ id: "z", kind: "image", box: { x: 90, y: 100, w: 40, h: 0 } }] }) },
      { name: "card with no size", card: makeCard("c", "C", "aa bb cc", { box: { x: 100, y: 100, w: 0, h: 0 } }) },
    ];
    const bad = [];
    for (const row of rows) {
      const page = { slides: [makeSlide("s", "S", 1, [row.card])] };
      let rec = null;
      try { rec = notes().recordAnchor(page, { cardId: "c", area }); } catch (err) { continue; }
      for (const k of ["x", "y", "w", "h"]) if (!Number.isFinite(rec.share[k])) bad.push(`${row.name}: share.${k} is ${rec.share[k]}`);
    }
    assert.deepEqual(bad, []);
  });

  it("refuses a call with no area, no spec or an unknown card instead of recording nothing", () => {
    /** Adversarial where: a missing area or an id not on the page returning a record (or
     *  half of one) that find can never place. */
    const page = twelveSlidePage();
    const card = cardOf(page, "c6");
    assert.throws(() => notes().recordAnchor(page, { cardId: "c6" }));
    assert.throws(() => notes().recordAnchor(page, { cardId: "c6", area: null }));
    assert.throws(() => notes().recordAnchor(page));
    assert.throws(() => notes().recordAnchor(page, { cardId: "nope", area: wordArea(card, 1, 2) }));
    assert.throws(() => notes().recordAnchor({ slides: [] }, { cardId: "c6", area: wordArea(card, 1, 2) }));
  });

  it("includes a word only when the area overlaps its box, not when it merely touches it", () => {
    /** Adversarial where: an inclusive overlap test that pulls the neighbouring word into the
     *  quote when the area ends exactly on that word's edge, in either axis, or an exclusive
     *  one that drops a word the area covers by one pixel. */
    const card = makeCard("k", "K", "aa bb cc dd");
    const page = { slides: [makeSlide("s", "S", 1, [card])] };
    // "bb" occupies x 60+24..60+40 = 84..100, y 60..76. "cc" starts at x 108.
    const rows = [
      { name: "ends exactly on the next word's left edge", area: { x: 84, y: 62, w: 24, h: 12 }, quote: "bb" },
      { name: "reaches one pixel into the next word", area: { x: 84, y: 62, w: 25, h: 12 }, quote: "bb cc" },
      { name: "starts exactly on the previous word's right edge", area: { x: 100, y: 62, w: 8, h: 12 }, quote: "" },
      { name: "bottom edge exactly on the run's top", area: { x: 84, y: 48, w: 16, h: 12 }, quote: "" },
      { name: "bottom edge one pixel into the run", area: { x: 84, y: 48, w: 16, h: 13 }, quote: "bb" },
      { name: "point inside a word", area: { x: 90, y: 66, w: 0, h: 0 }, quote: "bb" },
    ];
    for (const row of rows) {
      const rec = notes().recordAnchor(page, { cardId: "k", area: row.area });
      assert.equal(rec.quote, row.quote, row.name);
    }
  });

  it("keeps the context free of split surrogate pairs and the quote whole around emoji", () => {
    /** Adversarial where: slicing the 32-character context by UTF-16 unit, which cuts an emoji
     *  in half at the window edge and leaves a lone surrogate that becomes U+FFFD once the
     *  record is written to a UTF-8 file. */
    const rows = [
      { name: "emoji straddling the prefix edge", text: `\u{1F680}${"x".repeat(30)} TARGET tail` },
      { name: "emoji run before the quote", text: `${"\u{1F680}".repeat(20)} TARGET tail` },
      { name: "emoji straddling the suffix edge", text: `head TARGET ${"x".repeat(30)}\u{1F680} end` },
      { name: "emoji run after the quote", text: `head TARGET ${"\u{1F680}".repeat(20)}` },
    ];
    const bad = [];
    for (const row of rows) {
      const words = row.text.split(" ");
      const idx = words.indexOf("TARGET");
      const card = makeCard("k", "K", row.text);
      const page = { slides: [makeSlide("s", "S", 1, [card])] };
      const rec = notes().recordAnchor(page, { cardId: "k", area: wordArea(card, idx, idx) });
      assert.equal(rec.quote, "TARGET", row.name);
      for (const part of ["prefix", "suffix"]) if (hasLoneSurrogate(rec[part])) bad.push(`${row.name}: ${part} holds a lone surrogate`);
    }
    assert.deepEqual(bad, []);
  });
});

// ---- adversarial: moving ----
describe("anchoring adversarial: moving a mark", () => {
  const before = twelveSlidePage();
  const area = wordArea(cardOf(before, "c6"), 1, 2);
  const fresh = () => notes().recordAnchor(before, { cardId: "c6", area });
  const handShare = { x: 0.51, y: 0.62, w: 0.11, h: 0.07 };
  const agentShare = { x: 0.21, y: 0.33, w: 0.16, h: 0.12 };

  it("never lets a caller change a saved record through a move's result or its share argument", () => {
    /** Adversarial where: an ignored agent move returning the very record it was given, so a
     *  caller that edits the result edits the saved note, or a share argument kept by reference
     *  so a later change to it moves the mark. */
    const saved = notes().moveAnchor(fresh(), handShare, "you");
    const snapshot = clone(saved);
    const ignored = notes().moveAnchor(saved, agentShare, "agent");
    ignored.share.x = 0.99;
    ignored.cardId = "tampered";
    assert.deepEqual(saved, snapshot, "mutating an ignored agent move's result changed the saved record");
    const shareArg = { ...agentShare };
    const moved = notes().moveAnchor(fresh(), shareArg, "you");
    shareArg.x = 0.01;
    assert.equal(moved.share.x, agentShare.x, "the share argument is kept by reference");
  });

  it("leaves the record it was given untouched for every author", () => {
    /** Adversarial where: moving a mark by assigning into the input record, so the saved note
     *  changes even when the caller discards the result. */
    for (const by of ["you", "agent"]) {
      const rec = fresh();
      const snapshot = clone(rec);
      notes().moveAnchor(rec, handShare, by);
      assert.deepEqual(rec, snapshot, `author ${by}`);
    }
  });

  it("refuses an author that is neither you nor the agent", () => {
    /** Adversarial where: an unknown, mis-cased or missing author treated as the agent (so a
     *  typo overwrites a hand placement) or as you (so it locks a mark against the agent). */
    for (const by of ["Agent", "YOU", "user", "", " you", undefined, null, 1]) {
      assert.throws(() => notes().moveAnchor(fresh(), handShare, by), `author ${JSON.stringify(by)}`);
    }
  });

  it("does not turn a missing or non-numeric share into a mark placed at NaN", () => {
    /** Adversarial where: a hand move with a missing, partial or NaN share saved as given, so
     *  the next view places the mark at NaN coordinates and drops it from the page. */
    const rows = [
      { name: "undefined share", share: undefined },
      { name: "empty share", share: {} },
      { name: "NaN member", share: { x: NaN, y: 0.1, w: 0.1, h: 0.1 } },
      { name: "missing width and height", share: { x: 0.1, y: 0.1 } },
    ];
    const bad = [];
    for (const row of rows) {
      let moved = null;
      try { moved = notes().moveAnchor(fresh(), row.share, "you"); } catch (err) { continue; }
      const found = notes().findAnchor(before, moved);
      if (found.status === "placed" && !finiteBox(found.box)) bad.push(`${row.name}: placed at ${JSON.stringify(found.box)}`);
    }
    assert.deepEqual(bad, []);
  });

  it("moves a record saved before the hand flag existed, and keeps the hand flag after a hand move", () => {
    /** Adversarial where: a record with no byHand field (undefined) treated as hand-placed and
     *  so frozen against the agent, or a record missing optional fields throwing on a move. */
    const old = { cardId: "c6", share: { x: 0.1, y: 0.1, w: 0.1, h: 0.1 }, quote: "p95 latency" };
    const byAgent = notes().moveAnchor(old, agentShare, "agent");
    assert.deepEqual(byAgent.share, agentShare);
    const byYou = notes().moveAnchor(old, handShare, "you");
    assert.equal(byYou.byHand, true);
    assert.equal(notes().moveAnchor(byYou, agentShare, "agent").share.x, handShare.x);
  });
});

// ---- adversarial: finding ----
describe("anchoring adversarial: combined edits never put a note on the wrong card", () => {
  it("keeps most notes and places none on another card after slides are inserted, cards renamed, moved, re-id'd and edited", () => {
    /** Adversarial where: a fuzzy match that lets a note land on a different card once ids,
     *  titles, order, slide count and text change in the same revision; wrong placement is worse
     *  than the removed marker, so a placed mark must sit on the card it was drawn on and a
     *  deleted card's marks must not land anywhere. */
    const rand = seeded(564);
    const vocab = vocabulary(rand, 600);
    const slides = [];
    for (let i = 0; i < 40; i++) {
      const cards = [0, 1].map((j) => makeCard(`c${i}-${j}`, `Card ${i}-${j}`, randomText(rand, vocab, 150)));
      slides.push(makeSlide(`s${i}`, `Slide ${i}`, i + 1, cards));
    }
    const before = { slides };
    const flat = slides.flatMap((s) => s.cards);
    const marks = flat.slice(0, 77).map((card, index) => {
      const count = card.text.split(" ").length;
      const length = 3 + Math.floor(rand() * 3);
      const from = 1 + Math.floor(rand() * (count - length - 2));
      const to = from + length - 1;
      return { index, id: card.id, from, to, record: notes().recordAnchor(before, { cardId: card.id, area: wordArea(card, from, to) }) };
    });
    const deleted = new Set([5, 30, 61]);
    const newId = new Map();
    const survivors = [];
    flat.forEach((card, index) => {
      if (deleted.has(index)) return;
      const mark = marks.find((m) => m.index === index);
      let id = card.id;
      let text = card.text;
      if (index % 3 === 0) {
        id = `renamed-${card.id}`;
        const words = text.split(" ");
        if (mark && index % 6 === 0) {
          const at = mark.to + 1 < words.length ? mark.to + 1 : 0;
          words[at] = vocab[(index * 31) % vocab.length];
        } else if (mark) {
          const at = mark.from + 1;
          words[at] = `Q${words[at].slice(1)}`;
        }
        text = words.join(" ");
      }
      newId.set(card.id, id);
      survivors.push(makeCard(id, `Renamed card ${index}`, text));
    });
    const shuffledCards = shuffled(rand, survivors);
    const after = { slides: [] };
    for (let i = 0; i < 40; i++) after.slides.push(makeSlide(`s${i}`, `Renamed slide ${i}`, 0, shuffledCards.splice(0, 2)));
    after.slides = shuffled(rand, after.slides.filter((s) => s.cards.length > 0));
    for (let k = 0; k < 10; k++) {
      const at = Math.floor(rand() * after.slides.length);
      after.slides.splice(at, 0, makeSlide(`ins${k}`, `Inserted ${k}`, 0, [makeCard(`ins-card${k}`, "New", randomText(rand, vocab, 150))]));
    }
    const wrong = [];
    let kept = 0;
    let droppedKept = 0;
    let droppedTotal = 0;
    for (const mark of marks) {
      if (mark.index % 3 === 0 && !deleted.has(mark.index)) droppedTotal++;
      const found = notes().findAnchor(after, mark.record);
      if (deleted.has(mark.index)) {
        if (found.status === "placed") wrong.push(`note ${mark.index} on deleted card landed on ${found.cardId}`);
      } else if (found.status === "placed") {
        if (found.cardId === newId.get(mark.id)) { kept++; if (mark.index % 3 === 0) droppedKept++; }
        else wrong.push(`note ${mark.index} (${mark.id}) landed on ${found.cardId}, expected ${newId.get(mark.id)}`);
      }
    }
    assert.deepEqual(wrong, []);
    const keepable = marks.length - [...deleted].filter((i) => i < marks.length).length;
    assert.ok(kept >= Math.floor(keepable * 0.9), `kept ${kept} of ${keepable} notes`);
    assert.ok(droppedKept >= Math.floor(droppedTotal * 0.85), `kept ${droppedKept} of ${droppedTotal} notes on cards that lost their id`);
  });

  it("does not move a note to a sibling card with the same wording and a different figure", () => {
    /** Adversarial where: a template of near-identical cards (same sentence, another region
     *  and another number) taking a note whose own card was deleted, because the quote is only
     *  one or three digits away from the sibling's. */
    const regions = ["North", "South", "East", "West", "Central", "Coastal", "Inland", "Remote"];
    const figures = [480, 310, 295, 520, 405, 360, 445, 275];
    const build = (skip, idPrefix) => regions.map((r, i) => (i === skip ? null : makeCard(`${idPrefix}${r}`, r, `Region ${r} p95 latency rose to ${figures[i]} ms after the cache change while the median stayed near 90 ms`))).filter(Boolean);
    const original = build(-1, "r-");
    const recordPage = { slides: [makeSlide("s", "S", 1, original)] };
    const east = original[2];
    const record = notes().recordAnchor(recordPage, { cardId: east.id, area: wordArea(east, 3, 7) });
    assert.equal(record.quote, "latency rose to 295 ms");
    const withoutEast = { slides: [makeSlide("s", "S", 1, build(2, "r-"))] };
    const gone = notes().findAnchor(withoutEast, record);
    assert.notEqual(gone.status, "placed", `landed on ${gone.cardId}`);
    assert.equal(gone.cardId, null);
    const allRenamed = { slides: [makeSlide("s", "S", 1, build(-1, "new-"))] };
    const found = notes().findAnchor(allRenamed, record);
    assert.equal(found.status, "placed");
    assert.equal(found.cardId, "new-East");
  });
});

describe("anchoring adversarial: short and repeated quotes", () => {
  it("never places a short quote on a card whose surrounding text is unrelated", () => {
    /** Adversarial where: an exact hit of a one-word quote (2 or 3 characters) in an unrelated
     *  card scoring enough on the quote alone to take the note, with the context entirely
     *  different, once the marked card is gone or its id and the quote changed. */
    const make = (text, wordFrom, wordTo) => {
      const card = makeCard("own", "Own", text);
      return { page: { slides: [makeSlide("s", "S", 1, [card])] }, card, record: notes().recordAnchor({ slides: [makeSlide("s", "S", 1, [card])] }, { cardId: "own", area: wordArea(card, wordFrom, wordTo) }) };
    };
    const rows = [
      { name: "two-character quote, own card deleted", ...make("Latency stayed near 90 ms across all regions in the sample run", 4, 4), after: [makeCard("x", "X", "Team lead notes mention ms only as a typo in the shipping rules")] },
      { name: "three-character quote edited, same figure elsewhere", ...make("Latency rose to 480 across the sample while the cache warmed", 3, 3), after: [makeCard("own2", "Own", "Latency rose to 490 across the sample while the cache warmed"), makeCard("y", "Y", "Order 480 shipped to the warehouse on Monday morning as planned")] },
    ];
    const bad = [];
    for (const row of rows) {
      assert.ok(row.record.quote.length < 4, `${row.name}: fixture quote ${JSON.stringify(row.record.quote)}`);
      const found = notes().findAnchor({ slides: [makeSlide("s", "S", 1, row.after)] }, row.record);
      const ownReplacement = row.after.find((c) => c.id === "own2");
      if (found.status === "placed" && !(ownReplacement && found.cardId === "own2")) bad.push(`${row.name}: placed on ${found.cardId}`);
    }
    assert.deepEqual(bad, []);
  });

  it("survives one edited character from four quoted characters up, and gives up below that", () => {
    /** Adversarial where: the fuzzy window rejecting a 4-character quote with one edit (the
     *  smallest similarity that still clears the cut), or a 3-character quote with one edit
     *  being placed on a card it cannot be shown to belong to. */
    const rows = [
      { name: "4 characters, one edited", quote: "abcd", edited: "abXd", survives: true },
      { name: "3 characters, one edited", quote: "abc", edited: "aXc", survives: false },
    ];
    for (const row of rows) {
      const text = `Intro words for the long card ${row.quote} then the closing words of the card`;
      const card = makeCard("own", "Own", text);
      const record = notes().recordAnchor({ slides: [makeSlide("s", "S", 1, [card])] }, { cardId: "own", area: wordArea(card, 6, 6) });
      assert.equal(record.quote, row.quote, row.name);
      const revised = makeCard("own2", "Own", text.replace(row.quote, row.edited));
      const found = notes().findAnchor({ slides: [makeSlide("s", "S", 1, [revised])] }, record);
      if (row.survives) assert.equal(found.cardId, "own2", row.name);
      else assert.ok(found.status !== "placed" || found.cardId === "own2", row.name);
    }
  });

  it("finds a quote that occurs many times in its card, and prefers the card whose context matches", () => {
    /** Adversarial where: many equal hits inside one card counted as a tie between cards (so
     *  the note is dropped), or a single hit in another card with different context beating
     *  the card that holds the marked occurrence. */
    const text = "go go go go go go go go";
    const card = makeCard("rep", "Rep", text);
    const record = notes().recordAnchor({ slides: [makeSlide("s", "S", 1, [card])] }, { cardId: "rep", area: wordArea(card, 4, 4) });
    assert.equal(record.quote, "go");
    const other = makeCard("other", "Other", "Plan to go and review the new cache design with the team on Friday");
    for (const order of [[makeCard("rep2", "Rep", text), other], [other, makeCard("rep2", "Rep", text)]]) {
      const found = notes().findAnchor({ slides: [makeSlide("s", "S", 1, order)] }, record);
      assert.equal(found.status, "placed");
      assert.equal(found.cardId, "rep2");
    }
  });
});

describe("anchoring adversarial: ties, statuses and the context window", () => {
  const needleText = "headline words go here before the quoted needle phrase that follows and then some tail words end";
  function needleRecord() {
    const card = makeCard("n", "N", needleText);
    const idx = needleText.split(" ").indexOf("needle");
    return notes().recordAnchor({ slides: [makeSlide("s", "S", 1, [card])] }, { cardId: "n", area: wordArea(card, idx, idx + 1) });
  }
  const change = (text, at) => `${text.slice(0, at)}#${text.slice(at + 1)}`;

  it("breaks a tie only on the 32 characters of context on each side", () => {
    /** Adversarial where: a context window that reads 31 or 33 characters, so twins that
     *  differ at the window's edge are wrongly split or wrongly tied. */
    const record = needleRecord();
    assert.equal(record.quote, "needle phrase");
    const at = needleText.indexOf("needle phrase");
    const afterEnd = at + "needle phrase".length;
    const rows = [
      { name: "differs one character beyond the prefix window", twin: change(needleText, at - 33), unplaced: true },
      { name: "differs on the first character of the prefix window", twin: change(needleText, at - 32), unplaced: false },
      { name: "differs on the last character of the suffix window", twin: change(needleText, afterEnd + 31), unplaced: false },
      { name: "differs one character beyond the suffix window", twin: change(needleText, afterEnd + 32), unplaced: true },
    ];
    for (const row of rows) {
      const page = { slides: [makeSlide("s", "S", 1, [makeCard("a", "A", needleText), makeCard("b", "B", row.twin)])] };
      const found = notes().findAnchor(page, record);
      if (row.unplaced) assert.notEqual(found.status, "placed", row.name);
      else { assert.equal(found.status, "placed", row.name); assert.equal(found.cardId, "a", row.name); }
    }
  });

  it("returns only the statuses placed, removed or ambiguous, and nulls every field of an unplaced result", () => {
    /** Adversarial where: a tie producing a status the removed-marker code does not know, or
     *  an unplaced result that still carries a slide, card, element or box, so a caller draws
     *  the mark somewhere. A tie result must differ from removed only in its status. */
    const record = needleRecord();
    const twins = { slides: [makeSlide("s", "S", 1, [makeCard("a", "A", needleText), makeCard("b", "B", needleText), makeCard("c", "C", needleText)])] };
    const results = {
      threeWayTie: notes().findAnchor(twins, record),
      gone: notes().findAnchor({ slides: [makeSlide("s", "S", 1, [makeCard("z", "Z", "Nothing alike in this unrelated paragraph about shipping")])] }, record),
      placed: notes().findAnchor({ slides: [makeSlide("s", "S", 1, [makeCard("n", "N", needleText)])] }, record),
    };
    for (const [name, found] of Object.entries(results)) {
      assert.ok(["placed", "removed", "ambiguous"].includes(found.status), `${name}: status ${found.status}`);
    }
    assert.equal(results.placed.status, "placed");
    for (const name of ["threeWayTie", "gone"]) {
      assert.notEqual(results[name].status, "placed", name);
      for (const field of UNPLACED_FIELDS) assert.equal(results[name][field], null, `${name}.${field}`);
    }
    assert.deepEqual(Object.keys(results.threeWayTie).sort(), Object.keys(results.gone).sort());
  });

  it("changes neither the page nor the record while finding, on every path", () => {
    /** Adversarial where: sorting, splicing or normalising the page's cards or the record's
     *  quote in place, which corrupts a page model or a saved note shared across calls. */
    const record = needleRecord();
    const pages = [
      { name: "id hit", page: { slides: [makeSlide("s", "S", 1, [makeCard("n", "N", needleText)])] } },
      { name: "fuzzy hit", page: { slides: [makeSlide("s", "S", 1, [makeCard("q", "Q", needleText.replace("needle", "needles")), makeCard("r", "R", "unrelated words about shipping rules")])] } },
      { name: "tie", page: { slides: [makeSlide("s", "S", 1, [makeCard("a", "A", needleText), makeCard("b", "B", needleText)])] } },
      { name: "removed", page: { slides: [makeSlide("s", "S", 1, [makeCard("z", "Z", "Nothing alike here")])] } },
    ];
    for (const row of pages) {
      const pageBefore = JSON.stringify(row.page);
      const recordBefore = JSON.stringify(record);
      const first = notes().findAnchor(row.page, record);
      const second = notes().findAnchor(row.page, record);
      assert.equal(JSON.stringify(row.page), pageBefore, `${row.name}: page changed`);
      assert.equal(JSON.stringify(record), recordBefore, `${row.name}: record changed`);
      assert.deepEqual(second, first, `${row.name}: second call differs`);
    }
  });

  it("does not hand back a box that shares storage with the card", () => {
    /** Adversarial where: returning the card's own box object for a mark that fell back to the
     *  whole card, so a caller that moves the mark moves the page model. */
    const nodeless = makeCard("c-dia", "D", "Diagram card", { elements: [] });
    const page = { slides: [makeSlide("s", "S", 1, [nodeless])] };
    const withNode = clone(page);
    withNode.slides[0].cards[0].elements = [{ id: "gone-node", kind: "node", box: { x: 100, y: 100, w: 100, h: 50 } }];
    const record = notes().recordAnchor(withNode, { cardId: "c-dia", area: { x: 110, y: 110, w: 20, h: 10 } });
    assert.equal(record.elementId, "gone-node");
    const found = notes().findAnchor(page, record);
    found.box.x = -999;
    assert.equal(page.slides[0].cards[0].box.x, CARD_BOX.x);
  });
});

describe("anchoring adversarial: ids, empty pages and records of an older shape", () => {
  it("round-trips ids with quotes, spaces, CSS-special and prototype names through JSON", () => {
    /** Adversarial where: an id used to build a selector or an object key, which breaks or
     *  collides for quotes, spaces, brackets, dots, newlines, empty strings and `__proto__`. */
    const ids = ['a"b', "a b", "a.b#c[d]>e", "a'b", "  ", "", "__proto__", "constructor", "toString", "a\nb", "\u65E5\u672C", "a\\b"];
    for (const id of ids) {
      const card = makeCard(id, "T", "one two three four five");
      const other = makeCard("plain", "P", "completely different words about shipping");
      const page = { slides: [makeSlide(id, "S", 1, [other, card])] };
      const record = JSON.parse(JSON.stringify(notes().recordAnchor(page, { cardId: id, area: wordArea(card, 1, 2) })));
      const found = notes().findAnchor(page, record);
      assert.equal(found.status, "placed", JSON.stringify(id));
      assert.equal(found.cardId, id, JSON.stringify(id));
      assert.equal(found.slideId, id, JSON.stringify(id));
    }
  });

  it("places on a card bearing a duplicated id, the same one every time, without throwing", () => {
    /** Adversarial where: two cards with the same id on one page making find throw, return
     *  nothing, or alternate between the two cards from one call to the next. */
    const first = makeCard("dup", "One", "alpha beta gamma delta");
    const second = makeCard("dup", "Two", "epsilon zeta eta theta");
    const page = { slides: [makeSlide("s1", "S1", 1, [first]), makeSlide("s2", "S2", 2, [second])] };
    const record = notes().recordAnchor(page, { cardId: "dup", area: wordArea(first, 1, 1) });
    const results = [0, 1, 2].map(() => notes().findAnchor(page, record));
    assert.equal(results[0].status, "placed");
    assert.equal(results[0].cardId, "dup");
    assert.deepEqual(results[1], results[0]);
    assert.deepEqual(results[2], results[0]);
  });

  it("answers removed for a page with no slides, a slide with no cards, or cards with no text", () => {
    /** Adversarial where: an empty page or a half-built card (no text, no runs, no elements)
     *  throwing in the text match instead of giving the removed marker. */
    const record = { cardId: "gone", share: { x: 0.1, y: 0.1, w: 0.2, h: 0.2 }, quote: "some quoted words", prefix: "before ", suffix: " after" };
    const pages = [
      { name: "no slides", page: { slides: [] } },
      { name: "slide without cards", page: { slides: [{ id: "s", cards: [] }] } },
      { name: "card without text, runs or elements", page: { slides: [{ id: "s", cards: [{ id: "q", box: { x: 0, y: 0, w: 10, h: 10 } }] }] } },
    ];
    for (const row of pages) {
      const found = notes().findAnchor(row.page, record);
      assert.equal(found.status, "removed", row.name);
    }
  });

  it("places a record that lacks its optional fields, by id and by quote", () => {
    /** Adversarial where: a note saved before byHand, elementId, prefix, suffix, titles or the
     *  slide id existed making find throw on the missing field, or reading an undefined prefix
     *  as a zero-length context that ties every card. */
    const card = makeCard("c", "C", "alpha beta gamma delta epsilon zeta");
    const old = { cardId: "c", share: { x: 0.25, y: 0.1, w: 0.1, h: 0.05 }, quote: "beta gamma" };
    const byId = notes().findAnchor({ slides: [makeSlide("s", "S", 1, [card])] }, old);
    assert.equal(byId.status, "placed");
    assert.equal(byId.cardId, "c");
    const renamed = makeCard("c2", "C", "alpha beta gamma delta epsilon zeta");
    const decoy = makeCard("d", "D", "unrelated words about invoices and shipping rules");
    const byQuote = notes().findAnchor({ slides: [makeSlide("s", "S", 1, [decoy, renamed])] }, old);
    assert.equal(byQuote.status, "placed");
    assert.equal(byQuote.cardId, "c2");
    assert.ok(finiteBox(byQuote.box));
  });

  it("matches a record with no card id by its quote when the page cards have no ids either", () => {
    /** Adversarial where: `undefined === undefined` treating a record without a card id and
     *  a card without an id as the same card, so the note lands on the first id-less card. */
    const firstBox = { x: 10, y: 10, w: 400, h: 300 };
    const secondBox = { x: 500, y: 10, w: 400, h: 300 };
    const first = { text: "unrelated opening paragraph about invoices", box: firstBox, runs: [], elements: [] };
    const second = { text: "the quoted needle phrase sits in this card only", box: secondBox, runs: [], elements: [] };
    const record = { share: { x: 0, y: 0, w: 1, h: 1 }, quote: "needle phrase", prefix: "the quoted ", suffix: " sits in this card" };
    const found = notes().findAnchor({ slides: [{ id: "s", cards: [first, second] }] }, record);
    if (found.status === "placed") closeBox(found.box, secondBox, "placed box");
    else assert.ok(["removed", "ambiguous"].includes(found.status));
  });
});

describe("anchoring adversarial: unicode around the context window", () => {
  it("finds the card again, by its dropped id, for right-to-left text, emoji and combining marks", () => {
    /** Adversarial where: a context or quote slice that breaks on right-to-left runs, astral
     *  characters (two UTF-16 units) or a base letter followed by a combining accent, so an
     *  unedited card, or one with a single edited letter inside the quote, is not found. */
    const rows = [
      { name: "right-to-left words", text: "Greeting in English then \u05E9\u05DC\u05D5\u05DD \u05E2\u05D5\u05DC\u05DD in Hebrew and back to English at the end", from: 4, to: 5, edit: ["\u05E9\u05DC\u05D5\u05DD", "\u05E9\u05DC\u05D5\u05D1"] },
      { name: "emoji", text: "Launch \u{1F680}\u{1F680} went well and the team celebrated with a long dinner afterwards", from: 1, to: 2, edit: ["went", "wend"] },
      { name: "combining accent", text: "The cafe\u0301 menu changed and the cafe\u0301 closed early on Friday for the holiday", from: 1, to: 2, edit: ["menu", "mens"] },
    ];
    for (const row of rows) {
      const card = makeCard("k", "K", row.text);
      const record = notes().recordAnchor({ slides: [makeSlide("s", "S", 1, [card])] }, { cardId: "k", area: wordArea(card, row.from, row.to) });
      const unedited = notes().findAnchor({ slides: [makeSlide("s", "S", 1, [makeCard("k2", "K", row.text)])] }, record);
      assert.equal(unedited.status, "placed", `${row.name}: unedited`);
      assert.equal(unedited.cardId, "k2", `${row.name}: unedited`);
      closeBox(unedited.box, wordArea(card, row.from, row.to), row.name);
      assert.ok(record.quote.includes(row.edit[0]) || row.name === "emoji", `${row.name}: fixture quote ${record.quote}`);
      const editedText = row.text.replace(row.edit[0], row.edit[1]);
      const edited = notes().findAnchor({ slides: [makeSlide("s", "S", 1, [makeCard("k2", "K", editedText)])] }, record);
      assert.equal(edited.cardId, "k2", `${row.name}: one letter edited`);
    }
  });
});

describe("anchoring adversarial: cost on a large page", () => {
  it("places 100 notes whose card ids were dropped, across 200 cards of 2,000 characters, in under a second", () => {
    /** Adversarial where: running the fuzzy window scan, with an edit-distance table per
     *  window, over every card even when no card but the marked one holds the quote exactly;
     *  at this size that takes minutes and freezes the page the moment a deck is revised. */
    const rand = seeded(7);
    const vocab = vocabulary(rand, 800);
    const cards = [];
    for (let i = 0; i < 200; i++) cards.push(makeCard(`p${i}`, `P${i}`, randomText(rand, vocab, 2000)));
    const before = { slides: [makeSlide("s", "S", 1, cards)] };
    const marks = [];
    for (let i = 0; i < 100; i++) {
      const card = cards[i * 2];
      marks.push({ id: card.id, record: notes().recordAnchor(before, { cardId: card.id, area: wordArea(card, 100, 101) }) });
    }
    const after = { slides: [makeSlide("s", "S", 1, cards.map((c) => makeCard(`new-${c.id}`, c.title, c.text)))] };
    const budgetMs = 1000;
    const started = performance.now();
    let placed = 0;
    let wrong = 0;
    for (const mark of marks) {
      if (performance.now() - started > budgetMs) break;
      const found = notes().findAnchor(after, mark.record);
      if (found.status === "placed" && found.cardId === `new-${mark.id}`) placed++;
      else wrong++;
    }
    const elapsed = performance.now() - started;
    assert.equal(wrong, 0);
    assert.ok(elapsed < budgetMs && placed === 100, `placed ${placed} of 100 notes in ${Math.round(elapsed)} ms (budget ${budgetMs} ms)`);
  });

  it("places 100 notes whose card ids are on the page in well under a second", () => {
    /** Adversarial where: the id path doing text work, or a linear scan per note that is
     *  quadratic in the card count. */
    const rand = seeded(11);
    const vocab = vocabulary(rand, 800);
    const cards = [];
    for (let i = 0; i < 200; i++) cards.push(makeCard(`p${i}`, `P${i}`, randomText(rand, vocab, 2000)));
    const page = { slides: [makeSlide("s", "S", 1, cards)] };
    const records = cards.slice(0, 100).map((card) => notes().recordAnchor(page, { cardId: card.id, area: wordArea(card, 50, 52) }));
    const started = performance.now();
    for (const record of records) assert.equal(notes().findAnchor(page, record).status, "placed");
    assert.ok(performance.now() - started < 500, `took ${Math.round(performance.now() - started)} ms`);
  });
});

describe("anchoring adversarial: loading the layer", () => {
  const fs = require("node:fs");
  const vm = require("node:vm");
  const source = () => fs.readFileSync(NOTES_PATH, "utf8");

  it("loads as a plain script with no module system and exposes the three functions on a global", () => {
    /** Adversarial where: a require, import or module.exports left unguarded, which throws when
     *  the add-on injects the file into a page before </body>, or an export name that differs
     *  between node and the page. */
    for (const name of ["page with self", "bare global"]) {
      const sandbox = name === "page with self" ? (() => { const w = {}; w.self = w; w.window = w; return w; })() : {};
      vm.createContext(sandbox);
      vm.runInContext(source(), sandbox, { filename: "notes.js" });
      assert.equal(typeof sandbox.CompassNotes, "object", name);
      assert.deepEqual(Object.keys(sandbox.CompassNotes).sort(), Object.keys(notes()).sort(), name);
      const page = twelveSlidePage();
      const record = sandbox.CompassNotes.recordAnchor(page, { cardId: "c6", area: wordArea(cardOf(page, "c6"), 1, 2) });
      const found = sandbox.CompassNotes.findAnchor(page, record);
      assert.equal(found.status, "placed", name);
      assert.equal(found.cardId, "c6", name);
    }
  });

  it("has no dependency of its own", () => {
    /** Adversarial where: a require, import, fetch or DOM access added to the layer, which is
     *  injected into a page that has none of them guaranteed. */
    const code = source().replace(/\/\/.*$/gm, "");
    assert.ok(!/\brequire\s*\(|^\s*import\s|\bimport\s*\(|\bfetch\s*\(/m.test(code));
    assert.ok(!/\bdocument\b|\bwindow\b/.test(withoutBoot(code)), "the page's document and window are read in boot only");
  });
});

// ======================================================================
// The interactive layer
//
// notes.js also exports mount(options), which draws marks, threads, the
// Send button, the status line and the tour into a DOM it is given. The layer
// names no global: the document, the page model and the clock are options, so
// these tests run it against the small stand-in DOM below. Every message
// leaves and arrives synchronously: no timers.
//
//   mount({ doc, root, measure, host, now, icons, slide, goTo,
//           saved, sends, seenRound }) -> layer
//     doc        the document the layer builds elements with
//     root       the element the layer draws into
//     measure()  the page model of the anchoring functions, read again on every view
//     host       { post(message) }
//     now()      milliseconds since the epoch
//     icons      the page's data-icons map: { note, good, bad, resolved } -> symbol id
//     slide      id of the slide in view
//     goTo(id)   the page's own navigation to a slide
//     saved      the notes file as read: { notes, draft, draft_note, status, tour }
//     sends      how many sends earlier sessions made (default 0)
//     seenRound  the highest round whose tour was already shown (default 0)
//   layer.draw({ cardId, area, kind }) -> note id      kind: note | good | bad
//   layer.say(noteId, text)            you write a message in the note's thread
//   layer.placeMark(noteId, area)      you move or resize a mark (page coordinates)
//   layer.markBox(noteId) -> box | null
//   layer.viewSlide(slideId)           the slide in view changed
//   layer.refresh()                    the page was revised or laid out again
//   layer.receive(message)             a message from the host
//
// Messages to the host:
//   { type: "notes", rev, notes }            the whole note list, deleted notes included
//   { type: "send", n, at, notes: [id...] }  the open notes handed to Compass
//   { type: "draft", note, text }            the text typed and not yet written
//   { type: "tour", seen: true, round }      the round's tour started
//   { type: "move-accepted", note, card_id }
// Messages from the host:
//   { type: "saved", rev }                   the file was read back
//   { type: "replies", notes }               the notes file's notes
//   { type: "status", status }               { state, text, step, of, after_send } or null; a done
//                                            with an after_send below the latest send is of an earlier round
//   { type: "tour", steps }                  [{ note, text }]
//   { type: "move-proposal", note, card_id }
//
// A saved note is { id, kind, anchor: { card_id, card, quote, ... }, resolved,
// deleted, messages: [{ author: "human" | "compass", at, text }] }.
// DOM contract the tests read: a mark's badge is a <button data-note-id>
// with data-kind, aria-expanded and, while a reply is unread, data-unread
// "true"; an open thread is an element with role "comment", data-note-id,
// data-save "saved" | "unsaved" and tabindex; each message in it carries
// data-author. Elements hide with the hidden attribute or an inline
// display:none.
// ======================================================================

const kit = (() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const camel = (k) => String(k).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
  const kebab = (k) => String(k).replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());

  function makeStyle() {
    const props = {};
    const api = {
      setProperty(k, v) { props[camel(k)] = String(v); },
      getPropertyValue(k) { return props[camel(k)] === undefined ? "" : props[camel(k)]; },
      removeProperty(k) { const old = props[camel(k)] || ""; delete props[camel(k)]; return old; },
    };
    return new Proxy({}, {
      get(_, k) {
        if (typeof k !== "string") return undefined;
        if (k === "__props") return props;
        if (k in api) return api[k];
        if (k === "cssText") return Object.entries(props).map(([a, b]) => `${kebab(a)}: ${b}`).join("; ");
        return props[camel(k)] === undefined ? "" : props[camel(k)];
      },
      set(_, k, v) {
        if (k === "cssText") {
          for (const key of Object.keys(props)) delete props[key];
          for (const part of String(v).split(";")) {
            const at = part.indexOf(":");
            if (at > 0) props[camel(part.slice(0, at).trim())] = part.slice(at + 1).trim();
          }
        } else if (v === "" || v === null || v === undefined) delete props[camel(k)];
        else props[camel(k)] = String(v);
        return true;
      },
      deleteProperty(_, k) { delete props[camel(k)]; return true; },
      has(_, k) { return k in api || camel(k) in props; },
    });
  }

  function makeDataset(el) {
    const names = () => [...el._attrs.keys()].filter((k) => k.startsWith("data-")).map((k) => camel(k.slice(5)));
    return new Proxy({}, {
      get(_, k) { if (typeof k !== "string") return undefined; const v = el.getAttribute("data-" + kebab(k)); return v === null ? undefined : v; },
      set(_, k, v) { el.setAttribute("data-" + kebab(k), v); return true; },
      has(_, k) { return el.hasAttribute("data-" + kebab(k)); },
      deleteProperty(_, k) { el.removeAttribute("data-" + kebab(k)); return true; },
      ownKeys() { return names(); },
      getOwnPropertyDescriptor(_, k) { return names().includes(k) ? { value: el.getAttribute("data-" + kebab(k)), enumerable: true, configurable: true, writable: true } : undefined; },
    });
  }

  function makeClassList(el) {
    const read = () => (el.getAttribute("class") || "").split(/\s+/).filter(Boolean);
    const write = (list) => el.setAttribute("class", list.join(" "));
    return {
      add(...c) { const l = read(); for (const x of c) if (!l.includes(x)) l.push(x); write(l); },
      remove(...c) { write(read().filter((x) => !c.includes(x))); },
      contains(c) { return read().includes(c); },
      toggle(c, force) { const has = read().includes(c); const on = force === undefined ? !has : !!force; if (on) this.add(c); else this.remove(c); return on; },
      replace(a, b) { const l = read(); const i = l.indexOf(a); if (i < 0) return false; l[i] = b; write(l); return true; },
      item(i) { return read()[i] || null; },
      get length() { return read().length; },
      toString() { return read().join(" "); },
    };
  }

  // ---- selectors: tag, #id, .class, [attr], [attr op value], descendant and child combinators, commas ----
  function splitTop(sel, sepTest) {
    const parts = []; let cur = ""; let depth = 0; let quote = null;
    for (const ch of sel) {
      if (quote) { cur += ch; if (ch === quote) quote = null; continue; }
      if (ch === '"' || ch === "'") { quote = ch; cur += ch; continue; }
      if (ch === "[") depth++;
      if (ch === "]") depth--;
      if (depth === 0 && sepTest(ch)) { parts.push(cur); cur = ""; if (ch === ">") parts.push(">"); continue; }
      cur += ch;
    }
    parts.push(cur);
    return parts.map((p) => p.trim()).filter((p) => p !== "");
  }
  function parseCompound(src) {
    const out = { tag: null, id: null, classes: [], attrs: [] };
    let rest = src;
    const tag = /^(?:[a-zA-Z][\w-]*|\*)/.exec(rest);
    if (tag) { out.tag = tag[0] === "*" ? null : tag[0].toLowerCase(); rest = rest.slice(tag[0].length); }
    while (rest.length) {
      let m;
      if ((m = /^\.([\w-]+)/.exec(rest))) out.classes.push(m[1]);
      else if ((m = /^#([\w-]+)/.exec(rest))) out.id = m[1];
      else if ((m = /^\[([\w:-]+)(?:([~^$*|]?=)(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/.exec(rest))) {
        out.attrs.push({ name: m[1].toLowerCase(), op: m[2] || null, value: m[3] !== undefined ? m[3] : m[4] !== undefined ? m[4] : m[5] });
      } else throw new Error(`stand-in DOM: unsupported selector part "${rest}" in "${src}"`);
      rest = rest.slice(m[0].length);
    }
    return out;
  }
  function parseSelector(sel) {
    return splitTop(sel, (c) => c === ",").map((complex) => {
      const tokens = splitTop(complex, (c) => /\s/.test(c) || c === ">");
      const chain = [];
      let combinator = " ";
      for (const t of tokens) {
        if (t === ">") { combinator = ">"; continue; }
        chain.push({ combinator, compound: parseCompound(t) });
        combinator = " ";
      }
      return chain;
    });
  }
  function matchCompound(el, c) {
    if (c.tag && el.localName !== c.tag) return false;
    if (c.id && el.getAttribute("id") !== c.id) return false;
    const have = (el.getAttribute("class") || "").split(/\s+/);
    if (!c.classes.every((x) => have.includes(x))) return false;
    return c.attrs.every((a) => {
      const v = el.getAttribute(a.name);
      if (v === null) return false;
      if (!a.op) return true;
      if (a.op === "=") return v === a.value;
      if (a.op === "^=") return v.startsWith(a.value);
      if (a.op === "$=") return v.endsWith(a.value);
      if (a.op === "*=") return v.includes(a.value);
      if (a.op === "~=") return v.split(/\s+/).includes(a.value);
      throw new Error(`stand-in DOM: unsupported attribute operator ${a.op}`);
    });
  }
  function matchChain(el, chain, at) {
    const { combinator, compound } = chain[at];
    if (!matchCompound(el, compound)) return false;
    if (at === 0) return true;
    if (combinator === ">") return !!el.parentElement && matchChain(el.parentElement, chain, at - 1);
    for (let p = el.parentElement; p; p = p.parentElement) if (matchChain(p, chain, at - 1)) return true;
    return false;
  }
  function matchesSelector(el, sel) {
    return parseSelector(sel).some((chain) => matchChain(el, chain, chain.length - 1));
  }

  // ---- nodes ----
  class FakeNode {
    constructor(doc, nodeType) {
      this.ownerDocument = doc;
      this.nodeType = nodeType;
      this.parentNode = null;
      this.childNodes = [];
      this._listeners = new Map();
    }
    get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
    get firstChild() { return this.childNodes[0] || null; }
    get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
    get children() { return this.childNodes.filter((n) => n.nodeType === 1); }
    get childElementCount() { return this.children.length; }
    get firstElementChild() { return this.children[0] || null; }
    get lastElementChild() { const c = this.children; return c[c.length - 1] || null; }
    get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === this.ownerDocument || n.nodeType === 9; }
    contains(other) { for (let n = other; n; n = n.parentNode) if (n === this) return true; return false; }
    appendChild(child) { return this.insertBefore(child, null); }
    insertBefore(child, ref) {
      if (child.nodeType === 11) { for (const c of [...child.childNodes]) this.insertBefore(c, ref); return child; }
      if (child.contains(this)) throw new Error("stand-in DOM: a node cannot hold its own ancestor");
      if (child.parentNode) child.parentNode.removeChild(child);
      const at = ref ? this.childNodes.indexOf(ref) : this.childNodes.length;
      if (at < 0) throw new Error("stand-in DOM: the reference node is not a child");
      this.childNodes.splice(at, 0, child);
      child.parentNode = this;
      return child;
    }
    removeChild(child) {
      const at = this.childNodes.indexOf(child);
      if (at < 0) throw new Error("stand-in DOM: the node is not a child");
      const doc = this.ownerDocument || this;
      if (doc.activeElement && child.contains(doc.activeElement)) doc.activeElement = doc.body;
      this.childNodes.splice(at, 1);
      child.parentNode = null;
      return child;
    }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    append(...items) { for (const i of items) this.appendChild(typeof i === "string" ? this.ownerDocument.createTextNode(i) : i); }
    prepend(...items) { const first = this.firstChild; for (const i of items) this.insertBefore(typeof i === "string" ? this.ownerDocument.createTextNode(i) : i, first); }
    replaceChildren(...items) { for (const c of [...this.childNodes]) this.removeChild(c); this.append(...items); }
    get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
    set textContent(v) { for (const c of [...this.childNodes]) this.removeChild(c); if (v !== "" && v !== null && v !== undefined) this.appendChild(this.ownerDocument.createTextNode(String(v))); }

    addEventListener(type, fn, opts) {
      const capture = typeof opts === "boolean" ? opts : !!(opts && opts.capture);
      const once = !!(opts && typeof opts === "object" && opts.once);
      const list = this._listeners.get(type) || [];
      if (list.some((l) => l.fn === fn && l.capture === capture)) return;
      list.push({ fn, capture, once });
      this._listeners.set(type, list);
    }
    removeEventListener(type, fn, opts) {
      const capture = typeof opts === "boolean" ? opts : !!(opts && opts.capture);
      this._listeners.set(type, (this._listeners.get(type) || []).filter((l) => !(l.fn === fn && l.capture === capture)));
    }
    dispatchEvent(input) {
      const ev = {};
      for (const k of ["type", "bubbles", "cancelable", "detail", "key", "code", "shiftKey", "ctrlKey", "altKey", "metaKey", "clientX", "clientY", "button", "pointerId"]) if (input[k] !== undefined) ev[k] = input[k];
      Object.assign(ev, Object.getPrototypeOf(input) === Object.prototype ? input : {});
      if (ev.bubbles === undefined) ev.bubbles = true;
      ev.target = this;
      ev.defaultPrevented = false;
      let stopped = false;
      ev.preventDefault = () => { ev.defaultPrevented = true; };
      ev.stopPropagation = () => { stopped = true; };
      ev.stopImmediatePropagation = () => { stopped = true; };
      const path = [];
      for (let n = this.parentNode; n; n = n.parentNode) path.push(n);
      const run = (node, phase) => {
        ev.currentTarget = node;
        for (const l of [...(node._listeners.get(ev.type) || [])]) {
          if (phase === "capture" && !l.capture) continue;
          if (phase === "bubble" && l.capture) continue;
          if (l.once) node.removeEventListener(ev.type, l.fn, l.capture);
          if (typeof l.fn === "function") l.fn.call(node, ev); else l.fn.handleEvent(ev);
        }
      };
      for (const node of [...path].reverse()) { if (stopped) break; run(node, "capture"); }
      if (!stopped) run(this, "target");
      if (ev.bubbles) for (const node of path) { if (stopped) break; run(node, "bubble"); }
      return !ev.defaultPrevented;
    }
  }

  class FakeText extends FakeNode {
    constructor(doc, data) { super(doc, 3); this.data = String(data); }
    get textContent() { return this.data; }
    set textContent(v) { this.data = String(v); }
    get nodeValue() { return this.data; }
  }

  const NATIVE_FOCUS = new Set(["button", "textarea", "select"]);
  const REFLECTED = {
    id: "id", title: "title", type: "type", placeholder: "placeholder", name: "name", href: "href", role: "role",
    ariaLabel: "aria-label", ariaExpanded: "aria-expanded", ariaPressed: "aria-pressed", ariaHidden: "aria-hidden",
    ariaDisabled: "aria-disabled", ariaLive: "aria-live", ariaLabelledBy: "aria-labelledby",
  };

  class FakeElement extends FakeNode {
    constructor(doc, tag, ns) {
      super(doc, 1);
      this.namespaceURI = ns || "http://www.w3.org/1999/xhtml";
      this.localName = ns === SVG_NS ? tag : tag.toLowerCase();
      this.tagName = ns === SVG_NS ? tag : tag.toUpperCase();
      this.nodeName = this.tagName;
      this._attrs = new Map();
      this._rect = null;
      this._scrollHeight = null;
      this.style = makeStyle();
      this.dataset = makeDataset(this);
      this.classList = makeClassList(this);
      this.value = "";
      this.scrollTop = 0;
    }
    getAttribute(k) { const v = this._attrs.get(String(k).toLowerCase()); return v === undefined ? null : v; }
    setAttribute(k, v) { this._attrs.set(String(k).toLowerCase(), String(v)); }
    setAttributeNS(_ns, k, v) { this.setAttribute(k, v); }
    getAttributeNS(_ns, k) { return this.getAttribute(k); }
    hasAttribute(k) { return this._attrs.has(String(k).toLowerCase()); }
    removeAttribute(k) { this._attrs.delete(String(k).toLowerCase()); }
    toggleAttribute(k, force) { const on = force === undefined ? !this.hasAttribute(k) : !!force; if (on) this.setAttribute(k, ""); else this.removeAttribute(k); return on; }
    get className() { return this.getAttribute("class") || ""; }
    set className(v) { this.setAttribute("class", v); }
    get hidden() { return this.hasAttribute("hidden"); }
    set hidden(v) { this.toggleAttribute("hidden", !!v); }
    get disabled() { return this.hasAttribute("disabled"); }
    set disabled(v) { this.toggleAttribute("disabled", !!v); }
    get tabIndex() { const v = this.getAttribute("tabindex"); if (v !== null && !Number.isNaN(parseInt(v, 10))) return parseInt(v, 10); return NATIVE_FOCUS.has(this.localName) || this.localName === "input" ? 0 : -1; }
    set tabIndex(v) { this.setAttribute("tabindex", v); }
    get innerHTML() { return ""; }
    set innerHTML(v) {
      if (v !== "") throw new Error("stand-in DOM: innerHTML takes only an empty string; build elements with createElement and set text with textContent");
      this.textContent = "";
    }
    get innerText() { return this.textContent; }
    set innerText(v) { this.textContent = v; }
    get scrollHeight() {
      if (this._scrollHeight !== null) return this._scrollHeight;
      const text = this.localName === "textarea" ? this.value : this.textContent;
      return text.split("\n").reduce((sum, line) => sum + Math.max(1, Math.ceil(line.length / 40)) * 16, 0);
    }
    set scrollHeight(v) { this._scrollHeight = v; }
    get clientHeight() { return this.scrollHeight; }
    getBoundingClientRect() {
      const r = this._rect || { x: 0, y: 0, width: 0, height: 0 };
      return { x: r.x, y: r.y, width: r.width, height: r.height, left: r.x, top: r.y, right: r.x + r.width, bottom: r.y + r.height };
    }
    matches(sel) { return matchesSelector(this, sel); }
    closest(sel) { for (let n = this; n && n.nodeType === 1; n = n.parentNode) if (n.matches(sel)) return n; return null; }
    querySelectorAll(sel) { return descendants(this).filter((e) => e.matches(sel)); }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    click() { if (this.disabled) return; this.dispatchEvent({ type: "click", bubbles: true, button: 0 }); }
    focus() {
      const doc = this.ownerDocument;
      if (!doc || !isFocusable(this) || !this.isConnected) return;
      const prev = doc.activeElement;
      if (prev === this) return;
      if (prev && prev !== doc.body) { prev.dispatchEvent({ type: "blur", bubbles: false }); prev.dispatchEvent({ type: "focusout", bubbles: true }); }
      doc.activeElement = this;
      this.dispatchEvent({ type: "focus", bubbles: false });
      this.dispatchEvent({ type: "focusin", bubbles: true });
    }
    blur() {
      const doc = this.ownerDocument;
      if (doc.activeElement !== this) return;
      this.dispatchEvent({ type: "blur", bubbles: false });
      this.dispatchEvent({ type: "focusout", bubbles: true });
      doc.activeElement = doc.body;
    }
    setSelectionRange(a, b) { this.selectionStart = a; this.selectionEnd = b; }
  }
  for (const [prop, attr] of Object.entries(REFLECTED)) {
    Object.defineProperty(FakeElement.prototype, prop, {
      get() { const v = this.getAttribute(attr); return v === null ? "" : v; },
      set(v) { if (v === null) this.removeAttribute(attr); else this.setAttribute(attr, v); },
    });
  }

  class FakeFragment extends FakeNode { constructor(doc) { super(doc, 11); } }

  class FakeDocument extends FakeNode {
    constructor() {
      super(null, 9);
      this.documentElement = this.createElement("html");
      this.body = this.createElement("body");
      this.appendChild(this.documentElement);
      this.documentElement.appendChild(this.body);
      this.activeElement = this.body;
      this.defaultView = null;
    }
    createElement(tag) { return new FakeElement(this, tag, null); }
    createElementNS(ns, tag) { return new FakeElement(this, tag, ns); }
    createTextNode(text) { return new FakeText(this, text); }
    createDocumentFragment() { return new FakeFragment(this); }
    querySelectorAll(sel) { return descendants(this).filter((e) => e.matches(sel)); }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    getElementById(id) { return descendants(this).find((e) => e.getAttribute("id") === id) || null; }
  }

  function isHidden(el) {
    for (let n = el; n && n.nodeType === 1; n = n.parentNode) {
      if (n.hasAttribute("hidden") || n.style.display === "none" || n.style.visibility === "hidden") return true;
    }
    return false;
  }
  function isFocusable(el) {
    if (el.disabled || isHidden(el)) return false;
    if (el.localName === "a" && el.hasAttribute("href")) return true;
    if (el.localName === "input" && el.getAttribute("type") !== "hidden") return true;
    if (NATIVE_FOCUS.has(el.localName)) return true;
    if (el.hasAttribute("tabindex") && !Number.isNaN(parseInt(el.getAttribute("tabindex"), 10))) return true;
    return el.getAttribute("contenteditable") === "true" || el.getAttribute("contenteditable") === "";
  }
  function descendants(node) {
    const out = [];
    const walk = (n) => { for (const c of n.childNodes) { if (c.nodeType === 1) { out.push(c); walk(c); } } };
    walk(node);
    return out;
  }

  // ---- reading the layer's output ----
  function visibleText(node) {
    if (node.nodeType === 3) return node.data;
    if (node.nodeType !== 1 || node.hasAttribute("hidden") || node.style.display === "none") return "";
    return node.childNodes.map(visibleText).join(" ").replace(/\s+/g, " ").trim();
  }
  function accName(el) {
    const label = el.getAttribute("aria-label");
    if (label && label.trim()) return label.trim();
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const doc = el.ownerDocument;
      const text = by.split(/\s+/).map((id) => { const t = doc.getElementById(id); return t ? visibleText(t) : ""; }).join(" ").trim();
      if (text) return text;
    }
    return visibleText(el);
  }
  function useId(useEl) {
    const href = useEl.getAttribute("href") || useEl.getAttribute("xlink:href") || "";
    return href.startsWith("#") ? href.slice(1) : href;
  }
  function makeHost() {
    const log = [];
    return {
      log,
      post(message) { log.push(structuredClone(message)); },
      of(type) { return log.filter((m) => m && m.type === type); },
      last(type) { const l = log.filter((m) => m && m.type === type); return l.length ? l[l.length - 1] : null; },
    };
  }
  function makeClock(start, step) {
    let ms = start;
    return { now() { const v = ms; ms += step; return v; }, set(v) { ms = v; } };
  }
  function type(el, text) {
    el.focus();
    el.value = text;
    el.dispatchEvent({ type: "input", bubbles: true });
  }
  function key(target, name) { return target.dispatchEvent({ type: "keydown", key: name, bubbles: true }); }

  return { SVG_NS, FakeDocument, descendants, isHidden, visibleText, accName, useId, makeHost, makeClock, type, key, matchesSelector };
})();

// ---- layer fixtures ----
const T0 = Date.UTC(2026, 0, 5, 10, 0, 0, 0);
const isoMicro = (ms) => new Date(ms).toISOString().replace("Z", "000+00:00");
const STAMP_FORMAT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+00:00$/;
const ICONS = { note: "ic-note-91", good: "ic-good-91", bad: "ic-bad-91", "needs research": "ic-research-91", resolved: "ic-resolved-91", minimize: "ic-minimize-91" };

const LAYER_TEXT = {
  c1: "The p99 target looks too low for checkout during the sale window",
  c2: "Roll out to ten percent of traffic first then watch the error rate",
  c3: "A cold cache doubles the first request time after every deploy",
};
// Slide s1 holds cards c1 and c2 (c2 has a picture holding two diagram nodes); slide s2 holds card c3.
function layerPage() {
  const c1 = makeCard("c1", "Latency budget", LAYER_TEXT.c1, { box: { x: 0, y: 0, w: 700, h: 400 } });
  const c2 = makeCard("c2", "Rollout plan", LAYER_TEXT.c2, {
    box: { x: 0, y: 420, w: 700, h: 400 },
    elements: [
      { id: "pic", kind: "picture", box: { x: 20, y: 520, w: 400, h: 200 } },
      { id: "node-a", kind: "node", box: { x: 40, y: 540, w: 100, h: 50 } },
      { id: "node-b", kind: "node", box: { x: 200, y: 540, w: 100, h: 50 } },
    ],
  });
  const c3 = makeCard("c3", "Cold start risk", LAYER_TEXT.c3, { box: { x: 0, y: 900, w: 700, h: 400 } });
  return { slides: [makeSlide("s1", "Budget", 1, [c1, c2]), makeSlide("s2", "Risks", 2, [c3])] };
}
function scaledPage(page, k) {
  const out = clone(page);
  const scale = (b) => ({ x: b.x * k, y: b.y * k, w: b.w * k, h: b.h * k });
  for (const s of out.slides) for (const c of s.cards) {
    c.box = scale(c.box);
    for (const r of c.runs) r.box = scale(r.box);
    for (const e of c.elements) e.box = scale(e.box);
  }
  return out;
}

// A page with its layer mounted. `extra.options` override or add mount options; `extra.view` is the
// window the document reports as its own.
function startLayer(extra = {}) {
  const doc = new kit.FakeDocument();
  if (extra.view) doc.defaultView = extra.view;
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const clock = kit.makeClock(T0, 1000);
  const host = kit.makeHost();
  const ctx = { doc, root, host, clock, page: extra.page || layerPage(), goToLog: [], currentSlide: "s1", layer: null };
  const options = Object.assign({
    doc, root, host, now: clock.now, slide: "s1",
    measure: () => ctx.page,
    goTo: (id) => { ctx.goToLog.push(id); ctx.currentSlide = id; if (ctx.layer) ctx.layer.viewSlide(id); },
  }, extra.options || {});
  assert.equal(typeof notes().mount, "function", "notes.js exports mount(options), the interactive layer");
  ctx.layer = notes().mount(options);
  return ctx;
}
// A sprite the page builder put in: one symbol per id of the map.
function addSprite(ctx, ids = Object.values(ICONS)) {
  const sprite = ctx.doc.createElementNS(kit.SVG_NS, "svg");
  for (const id of ids) {
    const symbol = ctx.doc.createElementNS(kit.SVG_NS, "symbol");
    symbol.setAttribute("id", id);
    sprite.appendChild(symbol);
  }
  ctx.doc.body.appendChild(sprite);
  return sprite;
}

const everything = (ctx) => kit.descendants(ctx.doc.body);
function badgeOf(ctx, id) {
  const found = everything(ctx).find((e) => e.localName === "button" && e.getAttribute("data-note-id") === id);
  assert.ok(found, `no badge button for note ${id}`);
  return found;
}
const badges = (ctx) => everything(ctx).filter((e) => e.localName === "button" && e.hasAttribute("data-note-id"));
const openThreads = (ctx) => everything(ctx).filter((e) => e.getAttribute("role") === "comment" && !kit.isHidden(e));
function threadOf(ctx, id) { return openThreads(ctx).find((e) => e.getAttribute("data-note-id") === id) || null; }
function buttonNamed(ctx, pattern, scope) {
  const found = kit.descendants(scope || ctx.doc.body).find((e) => (e.localName === "button" || e.getAttribute("role") === "button") && !kit.isHidden(e) && pattern.test(kit.accName(e)));
  assert.ok(found, `no visible button named ${pattern}`);
  return found;
}
const hasButton = (ctx, pattern, scope) => kit.descendants(scope || ctx.doc.body).some((e) => (e.localName === "button" || e.getAttribute("role") === "button") && !kit.isHidden(e) && pattern.test(kit.accName(e)));
const pageText = (ctx) => kit.visibleText(ctx.doc.body);
const isOff = (el) => el.disabled === true || el.getAttribute("aria-disabled") === "true";
const expanded = (ctx, id) => badgeOf(ctx, id).getAttribute("aria-expanded");
const lastNotes = (ctx) => { const m = ctx.host.last("notes"); assert.ok(m, "no notes message was posted"); return m.notes; };
function savedNote(ctx, id) {
  const found = lastNotes(ctx).find((n) => n.id === id);
  assert.ok(found, `note ${id} is not in the posted notes`);
  return found;
}
const textareaOf = (ctx, id) => kit.descendants(threadOf(ctx, id) || ctx.doc.body).find((e) => e.localName === "textarea");
function openNote(ctx, id) { badgeOf(ctx, id).click(); return threadOf(ctx, id); }

// Draw a mark and write its first message; return the note id.
function writeNote(ctx, cardId, area, text, kind = "note") {
  const id = ctx.layer.draw({ cardId, area, kind });
  ctx.layer.say(id, text);
  return id;
}
const cardAreas = () => {
  const page = layerPage();
  const c1 = cardOf(page, "c1");
  return {
    first: wordArea(c1, 1, 2), mid: wordArea(c1, 4, 6), far: wordArea(c1, 8, 10),
    left: wordArea(c1, 0, 2), right: wordArea(c1, 2, 4),
    c2text: wordArea(cardOf(page, "c2"), 1, 2), c3text: wordArea(cardOf(page, "c3"), 1, 2),
    inNodeA: { x: 50, y: 550, w: 30, h: 20 }, inPicOnly: { x: 300, y: 640, w: 50, h: 30 },
  };
};
const AREA = cardAreas();

// A note as the CLI writes it: an anchor of card id, card title and quote only.
function cliNote(id, cardId, cardTitle, messages, flags = {}) {
  return {
    id, kind: "note", anchor: { card_id: cardId, card: cardTitle, quote: "" },
    resolved: !!flags.resolved, deleted: !!flags.deleted, messages,
  };
}
const msg = (author, text, offsetSeconds) => ({ author, at: isoMicro(T0 + offsetSeconds * 1000), text });

function ensureOpen(ctx, id) {
  const thread = threadOf(ctx, id) || openNote(ctx, id);
  assert.ok(thread, `the thread of note ${id} did not open`);
  return thread;
}
const sendButton = (ctx) => buttonNamed(ctx, /^Send to Compass/);
const replyTo = (id, messages, extra = {}) => ({ id, messages, ...extra });

// ---- drawing marks ----
describe("layer: drawing a mark", () => {
  it("anchors the drawn area to the element it covers and saves the card id, the card title and the quote", () => {
    /** Adversarial where: a drawn area anchors to the card when it lies inside a picture or a diagram
     *  node, to the picture when a node holds it, or the saved anchor loses the card title or the
     *  quoted words the agent reads back. */
    const rows = [
      { name: "an area inside a diagram node", cardId: "c2", area: AREA.inNodeA, elementId: "node-a", quote: "" },
      { name: "an area inside the picture, outside both nodes", cardId: "c2", area: AREA.inPicOnly, elementId: "pic", quote: "" },
      { name: "an area over words", cardId: "c1", area: AREA.first, elementId: null, quote: "p99 target" },
    ];
    for (const row of rows) {
      const ctx = startLayer();
      const id = writeNote(ctx, row.cardId, row.area, "check this");
      const anchor = savedNote(ctx, id).anchor;
      assert.equal(anchor.card_id, row.cardId, row.name);
      assert.equal(anchor.card, cardOf(ctx.page, row.cardId).title, row.name);
      assert.equal(anchor.quote, row.quote, row.name);
      assert.equal(anchor.element_id ?? null, row.elementId, row.name);
      closeBox(ctx.layer.markBox(id), row.area, row.name);
    }
  });

  it("keeps the kind of a Note, Good and Bad mark and shows its label on the badge, not only a colour", () => {
    /** Adversarial where: every mark saves as a plain note, or the kind is carried by colour alone so
     *  a Good mark and a Bad mark read the same without sight of the colour. */
    for (const [kind, label] of [["note", "Note"], ["good", "Good"], ["bad", "Bad"]]) {
      const ctx = startLayer();
      const id = writeNote(ctx, "c1", AREA.first, "words", kind);
      assert.equal(savedNote(ctx, id).kind, kind, kind);
      const badge = badgeOf(ctx, id);
      assert.equal(badge.getAttribute("data-kind"), kind, kind);
      assert.ok(kit.visibleText(badge).includes(label), `${kind} badge text: ${kit.visibleText(badge)}`);
    }
  });

  it("offers the Note, Good and Bad modes as buttons", () => {
    /** Adversarial where: a mode exists only as a pointer gesture or a colour swatch, so a keyboard or
     *  screen-reader user cannot choose the kind of the next mark. */
    const ctx = startLayer();
    for (const name of ["Note", "Good", "Bad"]) buttonNamed(ctx, new RegExp(`^${name}$`));
  });

  it("saves a written note in the shape of the notes file", () => {
    /** Adversarial where: a saved note carries other field names than the file the command line reads
     *  (`card_id` against `cardId`, `human` against `you`), a missing resolved or deleted flag, or an
     *  extra key on a message, and the whole list is not posted with an increasing revision. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "make this clearer");
    const first = ctx.host.last("notes");
    assert.ok(Number.isInteger(first.rev));
    const note = savedNote(ctx, id);
    for (const k of ["id", "kind", "anchor", "resolved", "deleted", "messages"]) assert.ok(k in note, `note.${k}`);
    assert.equal(note.resolved, false);
    assert.equal(note.deleted, false);
    for (const k of ["card_id", "card", "quote"]) assert.equal(typeof note.anchor[k], "string", `anchor.${k}`);
    assert.equal(note.messages.length, 1);
    assert.deepEqual(Object.keys(note.messages[0]).sort(), ["at", "author", "text"]);
    assert.equal(note.messages[0].author, "human");
    assert.equal(note.messages[0].text, "make this clearer");
    ctx.layer.say(id, "and shorter");
    assert.ok(ctx.host.last("notes").rev > first.rev, "a later change posts a later revision");
  });

  it("stamps every message in one sortable format and gives no two messages one stamp", () => {
    /** Adversarial where: the page writes a `Z` or millisecond stamp that sorts wrongly against the
     *  command line's `+00:00` microsecond stamps, or two messages written in one millisecond share a
     *  stamp and the union keyed by author and time keeps only one. */
    const ctx = startLayer({ options: { now: () => Date.UTC(2026, 0, 5, 10, 0, 0, 123) } });
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    for (const text of ["one", "two", "three"]) ctx.layer.say(id, text);
    const messages = savedNote(ctx, id).messages;
    assert.deepEqual(messages.map((m) => m.text), ["one", "two", "three"]);
    assert.equal(messages[0].at, "2026-01-05T10:00:00.123000+00:00");
    for (const m of messages) assert.match(m.at, STAMP_FORMAT);
    assert.ok(messages[0].at < messages[1].at && messages[1].at < messages[2].at, messages.map((m) => m.at).join(" "));
  });

  it("sorts a message written after a reply behind it even when the page clock runs behind the reply", () => {
    /** Adversarial where: a human message stamped by a slow clock sorts before Compass's reply, so the
     *  note reads as answered and Send never hands it on. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "first");
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "answer", 3600)])] });
    ctx.layer.say(id, "still unclear");
    const messages = savedNote(ctx, id).messages;
    assert.deepEqual(messages.map((m) => m.text), ["first", "answer", "still unclear"]);
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send")[0].notes, [id]);
  });

  it("records the anchor again when a mark is moved or resized and finds it there after a reload", () => {
    /** Adversarial where: the new placement is drawn but the saved anchor keeps the old one, so a
     *  reload puts the mark back, or the move records the new size against the wrong element. */
    const rows = [
      { name: "moved to other words", area: AREA.mid },
      { name: "resized smaller over the same words", area: { ...AREA.first, w: AREA.first.w / 2 } },
    ];
    for (const row of rows) {
      const ctx = startLayer();
      const id = writeNote(ctx, "c1", AREA.first, "words");
      closeBox(ctx.layer.markBox(id), AREA.first, row.name);
      const before = clone(savedNote(ctx, id).anchor);
      ctx.layer.placeMark(id, row.area);
      closeBox(ctx.layer.markBox(id), row.area, row.name);
      assert.notDeepEqual(savedNote(ctx, id).anchor, before, row.name);
      const reloaded = startLayer({ options: { saved: { notes: lastNotes(ctx), draft: "", status: null, tour: [] } } });
      closeBox(reloaded.layer.markBox(id), row.area, `${row.name} after reload`);
    }
  });

  it("loads the notes file: open, resolved and deleted notes, anchors of a card id alone, and new ids that never repeat", () => {
    /** Adversarial where: a deleted note is dropped on load and so from the next save, an anchor
     *  written by the command line (no geometry) throws or lands off its card, or a new note takes an
     *  id the file already holds. */
    const saved = {
      notes: [
        cliNote("n2", "c1", "Latency budget", [msg("human", "open words", 0)]),
        cliNote("n7", "c3", "Cold start risk", [msg("human", "settled", 1)], { resolved: true }),
        cliNote("n9", "c2", "Rollout plan", [msg("human", "gone", 2)], { deleted: true }),
      ],
      draft: "", status: null, tour: [],
    };
    const ctx = startLayer({ options: { saved } });
    const ids = badges(ctx).map((b) => b.getAttribute("data-note-id")).sort();
    assert.deepEqual(ids, ["n2", "n7"]);
    const box = ctx.layer.markBox("n2");
    const card = cardOf(ctx.page, "c1").box;
    assert.ok(box && box.x >= card.x - 1e-6 && box.y >= card.y - 1e-6 && box.x + box.w <= card.x + card.w + 1e-6 && box.y + box.h <= card.y + card.h + 1e-6, JSON.stringify(box));
    assert.equal(ctx.layer.markBox("n9"), null);
    assert.equal(expanded(ctx, "n2"), "false");
    const a = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    const b = ctx.layer.draw({ cardId: "c1", area: AREA.far, kind: "note" });
    assert.ok(![a, b].some((id) => ["n2", "n7", "n9"].includes(id)) && a !== b, `new ids ${a}, ${b}`);
    ctx.layer.say(a, "new");
    const out = lastNotes(ctx);
    assert.equal(out.find((n) => n.id === "n7").resolved, true);
    const gone = out.find((n) => n.id === "n9");
    assert.equal(gone.deleted, true);
    assert.deepEqual(gone.messages.map((m) => m.text), ["gone"]);
  });

  it("places every mark again from the page as it is on each refresh", () => {
    /** Adversarial where: the box of a mark is cached, so another screen size leaves it over empty
     *  space, a card that lost its id loses its notes, or a deleted card leaves a mark with no sign
     *  that its content is gone. */
    const rows = [
      {
        name: "laid out again at twice the size",
        revise: (ctx) => { ctx.page = scaledPage(ctx.page, 2); },
        expect: (ctx, id) => closeBox(ctx.layer.markBox(id), { x: AREA.first.x * 2, y: AREA.first.y * 2, w: AREA.first.w * 2, h: AREA.first.h * 2 }),
      },
      {
        name: "card id dropped, text kept",
        revise: (ctx) => { cardOf(ctx.page, "c1").id = "c1-renamed"; },
        expect: (ctx, id) => closeBox(ctx.layer.markBox(id), AREA.first),
      },
      {
        name: "card and its text deleted",
        revise: (ctx) => { ctx.page.slides[0].cards = ctx.page.slides[0].cards.filter((c) => c.id !== "c1"); },
        expect: (ctx, id) => {
          assert.equal(ctx.layer.markBox(id), null);
          const b = badgeOf(ctx, id);
          assert.match(`${kit.accName(b)} ${kit.visibleText(b)}`, /removed/i);
        },
      },
    ];
    for (const row of rows) {
      const ctx = startLayer();
      const id = writeNote(ctx, "c1", AREA.first, "words");
      row.revise(ctx);
      ctx.layer.refresh();
      row.expect(ctx, id);
    }
  });
});

// ---- threads ----
describe("layer: threads", () => {
  it("takes a deleted note off the page and keeps it, with every message, in the saved notes", () => {
    /** Adversarial where: delete removes the note from the saved list (Compass destroys information),
     *  drops the messages, leaves the badge on the page, lets a later reply bring it back, or hands it
     *  on as open at the next Send. */
    const ctx = startLayer();
    const n1 = writeNote(ctx, "c1", AREA.first, "first words");
    const n2 = writeNote(ctx, "c1", AREA.far, "another note");
    ctx.layer.receive({ type: "replies", notes: [replyTo(n1, [msg("compass", "an answer", 50)])] });
    ctx.clock.set(T0 + 100000);
    ctx.layer.say(n1, "after the answer");
    buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, n1)).click();
    assert.ok(!badges(ctx).some((b) => b.getAttribute("data-note-id") === n1), "badge left on the page");
    assert.equal(threadOf(ctx, n1), null);
    const kept = savedNote(ctx, n1);
    assert.equal(kept.deleted, true);
    assert.equal(kept.resolved, false);
    assert.deepEqual(kept.messages.map((m) => m.text), ["first words", "an answer", "after the answer"]);
    assert.equal(savedNote(ctx, n2).deleted, false);
    ctx.layer.receive({ type: "replies", notes: [replyTo(n1, [msg("compass", "late answer", 700)])] });
    assert.ok(!badges(ctx).some((b) => b.getAttribute("data-note-id") === n1), "a reply brought the note back");
    ctx.layer.say(n2, "touch");
    assert.equal(savedNote(ctx, n1).deleted, true);
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send")[0].notes, [n2]);
  });

  it("never lets a message from Compass set resolved or deleted, and reads those flags only from the file it loads", () => {
    /** Adversarial where: a reply payload carrying `resolved: true`, `deleted: true` or `resolved:
     *  false` (on the note or on the message) changes a note's state, so Compass resolves, deletes or
     *  reopens notes that only you may. */
    const ctx = startLayer();
    const n1 = writeNote(ctx, "c1", AREA.first, "open note");
    const n2 = writeNote(ctx, "c1", AREA.far, "resolved note");
    buttonNamed(ctx, /^Resolve$/, ensureOpen(ctx, n2)).click();
    assert.equal(savedNote(ctx, n2).resolved, true);
    ctx.layer.receive({
      type: "replies",
      notes: [
        replyTo(n1, [{ ...msg("compass", "done", 800), resolved: true, deleted: true }], { resolved: true, deleted: true }),
        replyTo(n2, [msg("compass", "maybe reopen", 801)], { resolved: false, deleted: false }),
      ],
    });
    writeNote(ctx, "c2", AREA.c2text, "third");
    const out = lastNotes(ctx);
    const one = out.find((n) => n.id === n1);
    const two = out.find((n) => n.id === n2);
    assert.deepEqual([one.resolved, one.deleted], [false, false], "open note");
    assert.deepEqual([two.resolved, two.deleted], [true, false], "resolved note");
    assert.ok(one.messages.some((m) => m.text === "done") && two.messages.some((m) => m.text === "maybe reopen"), "the replies are kept");
    assert.ok(badges(ctx).some((b) => b.getAttribute("data-note-id") === n1));
  });

  it("merges the page's thread with the file's copy, keeping each side's new message once and in time order", () => {
    /** Adversarial where: the merge keeps one copy and drops the other's new message, appends instead
     *  of ordering by time, duplicates the message both copies hold, or lets a stale copy remove a
     *  message. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    ctx.clock.set(T0 + 1000);
    ctx.layer.say(id, "first");
    ctx.clock.set(T0 + 20000);
    ctx.layer.say(id, "third");
    const mine = savedNote(ctx, id).messages;
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [mine[0], msg("compass", "second", 10)])] });
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [mine[0]])] });
    writeNote(ctx, "c2", AREA.c2text, "other note");
    assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text), ["first", "second", "third"]);
    const shown = kit.descendants(ensureOpen(ctx, id)).filter((e) => e.hasAttribute("data-author"));
    assert.deepEqual(shown.map((e) => e.getAttribute("data-author")), ["human", "compass", "human"]);
    const wordOf = (e) => ["first", "second", "third"].find((w) => kit.visibleText(e).includes(w));
    assert.deepEqual(shown.map(wordOf), ["first", "second", "third"]);
  });

  it("shows you as you and the agent as Compass", () => {
    /** Adversarial where: the thread labels Compass's messages with the stored word `agent` or labels
     *  both authors alike. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "my words");
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "an answer", 900)])] });
    const shown = kit.descendants(ensureOpen(ctx, id)).filter((e) => e.hasAttribute("data-author"));
    const mine = kit.visibleText(shown.find((e) => e.getAttribute("data-author") === "human"));
    const theirs = kit.visibleText(shown.find((e) => e.getAttribute("data-author") === "compass"));
    assert.match(theirs, /Compass/);
    assert.doesNotMatch(theirs, /agent/i);
    assert.doesNotMatch(mine, /Compass/);
  });

  it("resolves and reopens a note from its thread and hands on a reopened note again", () => {
    /** Adversarial where: a resolved note is still handed on, Reopen is missing from the resolved
     *  badge's thread, or Reopen adds a message or leaves the note resolved. */
    const ctx = startLayer();
    const n1 = writeNote(ctx, "c1", AREA.first, "settle me");
    const n2 = writeNote(ctx, "c1", AREA.far, "still open");
    buttonNamed(ctx, /^Resolve$/, ensureOpen(ctx, n1)).click();
    assert.equal(savedNote(ctx, n1).resolved, true);
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send")[0].notes, [n2]);
    ctx.layer.receive({ type: "status", status: { state: "done", text: "ready", step: null, of: null } });
    const thread = ensureOpen(ctx, n1);
    assert.ok(hasButton(ctx, /^Reopen$/, thread));
    assert.ok(!hasButton(ctx, /^Resolve$/, thread));
    buttonNamed(ctx, /^Reopen$/, thread).click();
    assert.equal(savedNote(ctx, n1).resolved, false);
    assert.equal(savedNote(ctx, n1).messages.length, 1);
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send")[1].notes.sort(), [n1, n2].sort());
  });

  it("highlights the badge of a closed note when a new reply arrives and clears it when the thread opens", () => {
    /** Adversarial where: an unread reply gives no sign, a reply to a thread you are reading counts as
     *  unread, or the same reply delivered twice marks a read note unread again. */
    const ctx = startLayer();
    const n1 = writeNote(ctx, "c1", AREA.first, "one");
    const n2 = writeNote(ctx, "c1", AREA.far, "two");
    const unread = (id) => badgeOf(ctx, id).getAttribute("data-unread") === "true";
    badgeOf(ctx, n1).click();
    assert.equal(expanded(ctx, n1), "false");
    assert.ok(!unread(n1));
    const answer = replyTo(n1, [msg("compass", "an answer", 1000)]);
    ctx.layer.receive({ type: "replies", notes: [answer] });
    assert.ok(unread(n1), "closed note, new reply");
    ctx.layer.receive({ type: "replies", notes: [replyTo(n2, [msg("compass", "to the open one", 1001)])] });
    assert.ok(!unread(n2), "open note, new reply");
    ensureOpen(ctx, n1);
    assert.ok(!unread(n1), "opened");
    badgeOf(ctx, n1).click();
    ctx.layer.receive({ type: "replies", notes: [answer] });
    assert.ok(!unread(n1), "the same reply again");
  });

  it("renders message text as text", () => {
    /** Adversarial where: a message is written as markup, so a note holding `<img onerror=...>` runs
     *  script in the page or shows as blank. */
    const hostile = '<img src=x onerror="alert(1)"><b>bold</b> & <script>1</script>';
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, hostile);
    const thread = ensureOpen(ctx, id);
    const tags = kit.descendants(thread).map((e) => e.localName);
    for (const bad of ["img", "b", "script"]) assert.ok(!tags.includes(bad), `a <${bad}> was created`);
    assert.ok(kit.visibleText(thread).includes(hostile));
  });

  it("ignores host messages it cannot read and keeps its state", () => {
    /** Adversarial where: a half-formed message from the host (no type, no rev, a note list that is not
     *  a list, a null entry, an unknown note or an unknown state) throws or flips a note to saved. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    const rows = [
      undefined, null, 7, {}, { type: "nonsense" }, { type: "saved" }, { type: "saved", rev: "latest" }, { type: "saved", rev: -1 },
      { type: "replies" }, { type: "replies", notes: "x" }, { type: "replies", notes: [null, 3, {}, { id: "ghost", messages: [msg("compass", "x", 1)] }, { id: id, messages: "x" }] },
      { type: "status" }, { type: "status", status: { state: "sideways", text: "x" } },
      { type: "tour" }, { type: "tour", steps: [{}, null, { note: "ghost" }] },
      { type: "move-proposal" }, { type: "move-proposal", note: "ghost", card_id: "c9" },
    ];
    for (const row of rows) assert.doesNotThrow(() => ctx.layer.receive(row), JSON.stringify(row));
    assert.equal(threadOf(ctx, id).getAttribute("data-save"), "unsaved");
    assert.deepEqual(badges(ctx).map((b) => b.getAttribute("data-note-id")), [id]);
    assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text), ["words"]);
  });
});

// ---- opening notes ----
describe("layer: opening notes", () => {
  it("closes the open notes its box would overlap and leaves distant and edge-touching notes open", () => {
    /** Adversarial where: opening a note leaves an overlapping thread on top of it, closes every other
     *  note, treats two boxes that only share an edge as overlapping, or misses an overlap of one
     *  pixel. */
    const rows = [
      { name: "overlapping", a: AREA.left, b: AREA.right, aOpen: "false" },
      { name: "far apart", a: AREA.first, b: AREA.far, aOpen: "true" },
      { name: "sharing an edge", a: { x: 100, y: 30, w: 50, h: 12 }, b: { x: 150, y: 30, w: 50, h: 12 }, aOpen: "true" },
      { name: "one pixel over", a: { x: 100, y: 30, w: 50, h: 12 }, b: { x: 149, y: 30, w: 50, h: 12 }, aOpen: "false" },
    ];
    for (const row of rows) {
      const ctx = startLayer();
      const c = writeNote(ctx, "c2", AREA.c2text, "bystander");
      const a = writeNote(ctx, "c1", row.a, "note a");
      assert.equal(expanded(ctx, a), "true", `${row.name}: a drawn mark opens its thread`);
      const b = writeNote(ctx, "c1", row.b, "note b");
      assert.equal(expanded(ctx, b), "true", row.name);
      assert.equal(expanded(ctx, a), row.aOpen, `${row.name}: the first note`);
      assert.equal(expanded(ctx, c), "true", `${row.name}: the bystander`);
      if (row.aOpen === "false") {
        badgeOf(ctx, a).click();
        assert.equal(expanded(ctx, a), "true", `${row.name}: reopened`);
        assert.equal(expanded(ctx, b), "false", `${row.name}: the second note closes`);
        assert.equal(expanded(ctx, c), "true", `${row.name}: the bystander again`);
      }
    }
  });

  it("keeps typing focus in the thread it opens and keeps the typed text through updates from the host", () => {
    /** Adversarial where: opening a note leaves focus on the badge or the body, or an update (saved, a
     *  reply to another note, a status line) draws the thread again and loses the half-typed text and
     *  the caret. */
    const ctx = startLayer();
    const a = writeNote(ctx, "c1", AREA.left, "note a");
    const b = writeNote(ctx, "c1", AREA.right, "note b");
    badgeOf(ctx, a).click();
    const box = textareaOf(ctx, a);
    assert.ok(box, "an open thread has a text field");
    assert.equal(ctx.doc.activeElement, box);
    kit.type(box, "half typed");
    const rev = ctx.host.last("notes").rev;
    const updates = [
      { type: "saved", rev }, { type: "status", status: { state: "working", text: "Reading", step: 1, of: 2 } },
      { type: "replies", notes: [replyTo(b, [msg("compass", "to the other", 1100)])] },
      { type: "replies", notes: [replyTo(a, [msg("compass", "to this one", 1101)])] },
      { type: "status", status: { state: "done", text: "Ready", step: null, of: null } },
    ];
    for (const update of updates) {
      ctx.layer.receive(update);
      assert.equal(ctx.doc.activeElement, box, `focus after ${update.type}`);
      assert.equal(box.value, "half typed", `text after ${update.type}`);
      assert.ok(box.isConnected, `field after ${update.type}`);
    }
  });

  it("renders no message with a fixed height", () => {
    /** Adversarial where: a message or its text field is cut to a fixed height or clipped, so a long
     *  message needs its own scrollbar; only the list of messages may scroll. */
    const ctx = startLayer();
    const long = Array.from({ length: 12 }, (_, i) => `line ${i} of a long message that runs on and on past one line of the thread`).join("\n");
    const id = writeNote(ctx, "c1", AREA.first, "short");
    ctx.layer.say(id, long);
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", long + " answer", 1200)])] });
    const thread = ensureOpen(ctx, id);
    kit.type(textareaOf(ctx, id), long + "\n" + long);
    const shown = kit.descendants(thread).filter((e) => e.hasAttribute("data-author"));
    assert.equal(shown.length, 3);
    const parts = [...shown.flatMap((m) => [m, ...kit.descendants(m)]), textareaOf(ctx, id)];
    for (const el of parts) {
      const s = el.style;
      assert.equal(s.maxHeight, "", `${el.localName} max-height`);
      for (const prop of [s.overflow, s.overflowY]) assert.ok(!["hidden", "auto", "scroll", "clip"].includes(prop), `${el.localName} overflow ${prop}`);
      if (s.height !== "" && s.height !== "auto") {
        const px = /^(\d+(?:\.\d+)?)px$/.exec(s.height);
        assert.ok(px, `${el.localName} height ${s.height}`);
        assert.ok(Number(px[1]) >= el.scrollHeight && Number(px[1]) <= el.scrollHeight + 16, `${el.localName} height ${s.height} against content ${el.scrollHeight}px`);
      }
    }
  });
});

// ---- Send to Compass ----
describe("layer: Send to Compass", () => {
  const fileNotes = () => [
    cliNote("n1", "c1", "Latency budget", [msg("human", "first", 0)]),
    cliNote("n2", "c1", "Latency budget", [msg("human", "asked", 1), msg("compass", "answered", 2)]),
    cliNote("n3", "c2", "Rollout plan", [msg("human", "settled", 3)], { resolved: true }),
    cliNote("n4", "c2", "Rollout plan", [msg("human", "gone", 4)], { deleted: true }),
    cliNote("n5", "c1", "Latency budget", [msg("human", "a", 5), msg("compass", "b", 6), msg("human", "still unclear", 7)]),
    cliNote("n6", "c1", "Latency budget", []),
  ];
  const savedWith = (notesList, extra = {}) => ({ saved: { notes: notesList, draft: "", status: null, tour: [], ...extra } });

  it("sends the open notes only: not resolved, not deleted, not answered, your message last", () => {
    /** Adversarial where: a resolved, deleted or already-answered note is handed on, a note whose
     *  earlier message was yours but whose last is Compass's counts as open, or a note with no message
     *  at all counts as open. */
    const ctx = startLayer({ options: savedWith(fileNotes()) });
    sendButton(ctx).click();
    const sends = ctx.host.of("send");
    assert.equal(sends.length, 1);
    assert.deepEqual([...sends[0].notes].sort(), ["n1", "n5"]);
    assert.equal(sends[0].n, 1);
    assert.match(sends[0].at, STAMP_FORMAT);
    const posted = ctx.host.last("notes");
    if (posted) assert.deepEqual(posted.notes.map((n) => n.id).sort(), ["n1", "n2", "n3", "n4", "n5", "n6"]);
  });

  it("switches Send off from the press until Compass is done and writes no send when it is pressed meanwhile", () => {
    /** Adversarial where: Send stays on while Compass works, a press while it works is queued and goes
     *  out at done, a second press right after the first sends the same notes twice, or the button stays
     *  off after done. */
    const ctx = startLayer({ options: savedWith([cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])]) });
    assert.ok(!isOff(sendButton(ctx)));
    sendButton(ctx).click();
    assert.equal(ctx.host.of("send").length, 1);
    assert.ok(isOff(sendButton(ctx)), "off right after the press");
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: { state: "working", text: "Reading", step: 1, of: 3 } });
    assert.ok(isOff(sendButton(ctx)), "off while working");
    sendButton(ctx).click();
    assert.equal(ctx.host.of("send").length, 1, "presses meanwhile write nothing");
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Ready", step: null, of: null } });
    assert.equal(ctx.host.of("send").length, 1, "nothing was held for later");
    assert.ok(!isOff(sendButton(ctx)), "on again at done");
    sendButton(ctx).click();
    const sends = ctx.host.of("send");
    assert.deepEqual(sends.map((s) => s.n), [1, 2]);
  });

  it("starts with Send off when the file says Compass is already working", () => {
    /** Adversarial where: a reload in the middle of a round shows an enabled Send, so a press sends the
     *  notes again while Compass still works on them. */
    const status = { state: "working", text: "Reading", step: 2, of: 5 };
    const ctx = startLayer({ options: savedWith([cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])], { status }) });
    assert.ok(isOff(sendButton(ctx)));
    sendButton(ctx).click();
    assert.equal(ctx.host.of("send").length, 0);
  });

  it("saves a note written while Compass works at once and sends it after done with the other open notes", () => {
    /** Adversarial where: a note written during a round waits for done before it is saved, or Send
     *  after done leaves it out, or hands on a note Compass already answered. */
    const ctx = startLayer({ options: savedWith([
      cliNote("n1", "c1", "Latency budget", [msg("human", "one", 0)]),
      cliNote("n2", "c1", "Latency budget", [msg("human", "two", 1)]),
    ]) });
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: { state: "working", text: "Reading", step: null, of: null } });
    ctx.layer.receive({ type: "replies", notes: [replyTo("n1", [msg("compass", "answered", 3000)])] });
    const n3 = writeNote(ctx, "c2", AREA.c2text, "a new thought");
    assert.equal(savedNote(ctx, n3).messages[0].text, "a new thought");
    assert.equal(ctx.host.of("send").length, 1);
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Ready", step: null, of: null } });
    sendButton(ctx).click();
    const sends = ctx.host.of("send");
    assert.equal(sends.length, 2);
    assert.deepEqual([...sends[1].notes].sort(), ["n2", n3].sort());
  });

  it("posts the draft as you type, clears it once the message is written and restores it after a reload", () => {
    /** Adversarial where: the draft goes out only when the message is written (a reload loses the
     *  half-typed text), a written message leaves its text in the draft so a reload brings it back, or
     *  a reload drops the draft. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    const box = textareaOf(ctx, id);
    kit.type(box, "half");
    kit.type(box, "half a thought");
    assert.deepEqual(ctx.host.of("draft").filter((d) => d.text !== "").map((d) => [d.note, d.text]), [[id, "half"], [id, "half a thought"]]);
    ctx.layer.say(id, "half a thought");
    assert.equal(ctx.host.last("draft").text, "");
    assert.equal(textareaOf(ctx, id).value, "");
    kit.type(textareaOf(ctx, id), "");
    assert.equal(ctx.host.last("draft").text, "");
    const reloaded = startLayer({ options: savedWith([cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])], { draft: "half typed", draft_note: "n1" }) });
    assert.ok(threadOf(reloaded, "n1"), "the thread with the draft is open");
    assert.equal(textareaOf(reloaded, "n1").value, "half typed");
  });

  it("shows Compass's status line with its step and clears what no longer applies", () => {
    /** Adversarial where: a step count stays on the line after a status without one, the done line
     *  lacks its words, a null status leaves the last line up, or a missing field prints as `null` or
     *  `undefined`. */
    const ctx = startLayer({ options: savedWith([cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])]) });
    const status = (s) => ctx.layer.receive({ type: "status", status: s });
    status({ state: "working", text: "Reading your notes", step: 2, of: 5 });
    let text = pageText(ctx);
    assert.ok(text.includes("Compass is working") && text.includes("Reading your notes"), text);
    assert.match(text, /step 2 of 5/i);
    status({ state: "working", text: "Writing the answer", step: null, of: null });
    text = pageText(ctx);
    assert.ok(text.includes("Writing the answer"));
    assert.doesNotMatch(text, /step \d/i);
    assert.doesNotMatch(text, /undefined|null|NaN/);
    status({ state: "done", text: "Ready for your review", step: null, of: null });
    text = pageText(ctx);
    assert.ok(text.includes("Compass is done: ready for your review"), text);
    assert.ok(!text.includes("Compass is working"));
    status(null);
    text = pageText(ctx);
    assert.ok(!text.includes("Compass is done") && !text.includes("Compass is working"), text);
  });

  it("marks the working status with a loading indicator and drops the mark with the status", () => {
    /** Adversarial where: a working status draws only words, so the human cannot tell loading from
     *  idle; the done line keeps the working mark; a null status leaves the mark on the hidden line;
     *  the layer style lacks the rule that draws the indicator. */
    const ctx = startLayer({ options: savedWith([cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])]) });
    const statusLine = () => kit.descendants(ctx.doc.body).find((e) => e.getAttribute("class") === "cn-status");
    const status = (s) => ctx.layer.receive({ type: "status", status: s });
    status({ state: "working", text: "Reading your notes", step: null, of: null });
    assert.equal(statusLine().getAttribute("data-state"), "working");
    const css = kit.descendants(ctx.doc.head || ctx.doc.body).filter((e) => e.localName === "style").map((e) => e.textContent).join("");
    assert.match(css, /\.cn-status\[data-state=working\] \.cn-status-mark/);
    assert.match(css, /animation:cn-spin/);
    assert.match(css, /@keyframes cn-spin/);
    status({ state: "done", text: "Ready for your review", step: null, of: null });
    assert.equal(statusLine().getAttribute("data-state"), "done");
    status({ state: "working", text: "Again", step: null, of: null });
    status(null);
    assert.equal(statusLine().getAttribute("data-state"), null);
    assert.ok(kit.isHidden(statusLine()));
  });

  it("shows saved only once the half typed text of the note is stored too", () => {
    /** Adversarial where: the text typed last is refused and the note says Saved, an answer for an
     *  earlier letter or for another note is taken for it, or a stored text never says Saved. */
    const ctx = startLayer();
    const [id, other] = [AREA.first, AREA.far].map((area) => ctx.layer.draw({ cardId: "c1", area }));
    ctx.layer.receive({ type: "saved", rev: ctx.host.last("notes").rev });
    const thread = (of) => everything(ctx).find((e) => e.getAttribute("role") === "comment" && e.getAttribute("data-note-id") === of);
    const field = (of) => kit.descendants(thread(of)).find((e) => e.localName === "textarea");
    const states = () => [id, other].map((of) => thread(of).getAttribute("data-save"));
    const typed = (text, of = id) => { kit.type(field(of), text); return ctx.host.last("draft"); };
    const stored = (draft) => ctx.layer.receive({ type: "draft-saved", note: draft.note, rev: draft.rev });
    assert.deepEqual(states(), ["saved", "saved"]);
    const first = typed("wa");
    assert.deepEqual(states(), ["unsaved", "saved"]);
    stored(first);
    assert.deepEqual(states(), ["saved", "saved"]);
    const second = typed("wat");
    const third = typed("wa");
    stored(second);
    assert.deepEqual(states(), ["unsaved", "saved"], "an earlier text");
    ctx.layer.receive({ type: "saved", rev: ctx.host.last("notes").rev });
    assert.deepEqual(states(), ["unsaved", "saved"], "an answer for the notes");
    const theirs = typed("x", other);
    stored(theirs);
    assert.deepEqual(states(), ["unsaved", "saved"], "the text of another note");
    for (const wrong of [{}, { note: id }, { note: id, rev: "3" }, { note: "none", rev: third.rev }]) ctx.layer.receive({ type: "draft-saved", ...wrong });
    assert.deepEqual(states(), ["unsaved", "saved"]);
    stored(third);
    assert.deepEqual(states(), ["saved", "saved"]);
    stored(typed(""));
    assert.deepEqual(states(), ["saved", "saved"]);
  });

  it("shows saved only after the host answers that it read the file back", () => {
    /** Adversarial where: saved shows as soon as the change is posted, an answer for an earlier
     *  revision marks a newer change saved, or a later change leaves the old saved sign up. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    ctx.layer.say(id, "one");
    const r1 = ctx.host.last("notes").rev;
    const state = () => threadOf(ctx, id).getAttribute("data-save");
    const sawSaved = () => /\bSaved\b/.test(kit.visibleText(threadOf(ctx, id)));
    assert.equal(state(), "unsaved");
    assert.ok(!sawSaved());
    ctx.layer.receive({ type: "saved", rev: r1 - 1 });
    assert.equal(state(), "unsaved", "an older revision");
    ctx.layer.receive({ type: "saved", rev: r1 });
    assert.equal(state(), "saved");
    assert.ok(sawSaved());
    ctx.layer.say(id, "two");
    const r2 = ctx.host.last("notes").rev;
    assert.ok(r2 > r1);
    assert.equal(state(), "unsaved", "a newer change");
    assert.ok(!sawSaved());
    ctx.layer.receive({ type: "saved", rev: r1 });
    assert.equal(state(), "unsaved", "a stale answer");
    ctx.layer.receive({ type: "saved", rev: r2 });
    assert.equal(state(), "saved");
  });
});

// ---- the tour ----
describe("layer: the tour", () => {
  const TOUR_STEPS = [{ note: "n2", text: "The card now names the gate." }, { note: "n1", text: "The target moved to 400 ms." }];
  const tourNotes = () => [
    cliNote("n1", "c1", "Latency budget", [msg("human", "too low", 0)]),
    cliNote("n2", "c3", "Cold start risk", [msg("human", "name the gate", 1)]),
  ];
  const tourSaved = (status, tour, extra = {}) => ({ saved: { notes: tourNotes(), draft: "", status, tour, ...extra } });
  const DONE = { state: "done", text: "Ready for your review", step: null, of: null };
  const WORKING = { state: "working", text: "Reading", step: null, of: null };
  const stepShown = (ctx) => pageText(ctx).match(/step (\d+) of (\d+)/i);
  // One round: press Send, Compass works, writes its tour and is done.
  function finishRound(ctx, order = "tour then done") {
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: WORKING });
    if (order === "tour then done") {
      ctx.layer.receive({ type: "tour", steps: TOUR_STEPS });
      ctx.layer.receive({ type: "status", status: DONE });
    } else {
      ctx.layer.receive({ type: "status", status: DONE });
      ctx.layer.receive({ type: "tour", steps: TOUR_STEPS });
    }
  }
  const seen = (ctx) => ctx.host.of("tour").filter((m) => m.seen === true);

  it("starts when Compass is done: step 1 of M on its slide, its note open, the change inside it, and the round marked seen", () => {
    /** Adversarial where: the tour never starts by itself, starts only for one order of the done line
     *  and the steps, opens a note on a slide that is not in view, shows the change outside the note,
     *  or does not tell the host the round was seen. */
    for (const order of ["tour then done", "done then tour"]) {
      const ctx = startLayer({ options: tourSaved(null, []) });
      finishRound(ctx, order);
      assert.deepEqual(stepShown(ctx).slice(1), ["1", "2"], order);
      assert.equal(ctx.currentSlide, "s2", `${order}: slide of the first step`);
      const thread = threadOf(ctx, "n2");
      assert.ok(thread, `${order}: the step's note is open`);
      assert.ok(kit.visibleText(thread).includes(TOUR_STEPS[0].text), `${order}: the change shows inside the note`);
      assert.deepEqual(seen(ctx).map((m) => m.round), [1], order);
    }
  });

  it("plays a stored tour on a page opened before any send, once", () => {
    /** Adversarial where: a revised page that arrives with its tour and a done status shows no tour
     *  because no send was made on it, or plays it again after it was seen. */
    const fresh = startLayer({ options: { ...tourSaved(DONE, TOUR_STEPS), sends: 0, seenRound: 0 } });
    assert.deepEqual(stepShown(fresh).slice(1), ["1", "2"]);
    assert.deepEqual(seen(fresh).map((m) => m.round), [1]);
    const again = startLayer({ options: { ...tourSaved(DONE, TOUR_STEPS), sends: 0, seenRound: 1 } });
    assert.equal(stepShown(again), null);
    const working = startLayer({ options: { ...tourSaved(WORKING, TOUR_STEPS), sends: 0, seenRound: 0 } });
    assert.equal(stepShown(working), null);
  });

  it("asks the page to show a step's slide even when that slide is already in view", () => {
    /** Adversarial where: a step on the slide in view skips the page's navigation, so a page that
     *  covers its slides (the "Since your last review" box) keeps the step's card hidden under it. */
    const steps = [{ note: "n1", text: "The target moved to 400 ms." }, { note: "n2", text: "The card now names the gate." }];
    const ctx = startLayer({ options: { ...tourSaved(DONE, steps), sends: 0, seenRound: 0 } });
    assert.deepEqual(stepShown(ctx).slice(1), ["1", "2"]);
    assert.equal(ctx.currentSlide, "s1");
    assert.deepEqual(ctx.goToLog, ["s1"], "the first step's slide went through the page's navigation");
  });

  it("names the tour's closing button End tour, so no button but the bar's reads Done", () => {
    /** Adversarial where: the tour's button reads Done, a word reserved for finishing the review, so a
     *  person (or a test of the bar) takes ending the tour for finishing the review. */
    const ctx = startLayer({ options: tourSaved(null, []) });
    finishRound(ctx);
    assert.ok(hasButton(ctx, /^End tour$/), "no End tour button");
    assert.ok(!hasButton(ctx, /^Done$/), "a button reads Done");
  });

  it("moves between steps with Back and Next and ends with Done", () => {
    /** Adversarial where: Next skips a step or stays on the slide of the last one, Back is missing, the
     *  step text stays in the previous note, or Done leaves the tour on the page. */
    const ctx = startLayer({ options: tourSaved(null, []) });
    finishRound(ctx);
    buttonNamed(ctx, /^Next$/).click();
    assert.deepEqual(stepShown(ctx).slice(1), ["2", "2"]);
    assert.equal(ctx.currentSlide, "s1");
    assert.ok(kit.visibleText(threadOf(ctx, "n1")).includes(TOUR_STEPS[1].text));
    buttonNamed(ctx, /^Back$/).click();
    assert.deepEqual(stepShown(ctx).slice(1), ["1", "2"]);
    assert.equal(ctx.currentSlide, "s2");
    buttonNamed(ctx, /^Next$/).click();
    buttonNamed(ctx, /^End tour$/).click();
    assert.equal(stepShown(ctx), null);
  });

  it("waits while you are typing in a note, then starts once", () => {
    /** Adversarial where: the tour opens over a note you are typing in and moves focus away, or it
     *  never starts after the typing ends. */
    const ctx = startLayer({ options: tourSaved(null, []) });
    ensureOpen(ctx, "n1");
    sendButton(ctx).click();
    kit.type(textareaOf(ctx, "n1"), "half a sentence");
    ctx.layer.receive({ type: "status", status: WORKING });
    ctx.layer.receive({ type: "tour", steps: TOUR_STEPS });
    ctx.layer.receive({ type: "status", status: DONE });
    assert.equal(stepShown(ctx), null, "typing in progress");
    assert.equal(seen(ctx).length, 0);
    assert.equal(textareaOf(ctx, "n1").value, "half a sentence");
    ctx.layer.say("n1", "half a sentence and the rest");
    assert.deepEqual(stepShown(ctx).slice(1), ["1", "2"], "typing finished");
    assert.equal(seen(ctx).length, 1);
  });

  it("starts a round's tour once and again only after the next send", () => {
    /** Adversarial where: the same done status or tour delivered again restarts the tour, a reload of a
     *  finished round shows it again, a reload of an unseen round never shows it, or the next round's
     *  tour is swallowed by the first. */
    const ctx = startLayer({ options: tourSaved(null, []) });
    finishRound(ctx);
    buttonNamed(ctx, /^Next$/).click();
    buttonNamed(ctx, /^End tour$/).click();
    ctx.layer.receive({ type: "status", status: DONE });
    ctx.layer.receive({ type: "tour", steps: TOUR_STEPS });
    ctx.layer.receive({ type: "status", status: DONE });
    assert.equal(stepShown(ctx), null, "same round again");
    assert.equal(seen(ctx).length, 1);
    finishRound(ctx);
    assert.deepEqual(stepShown(ctx).slice(1), ["1", "2"], "next round");
    assert.deepEqual(seen(ctx).map((m) => m.round), [1, 2]);
    const finished = startLayer({ options: { ...tourSaved(DONE, TOUR_STEPS), sends: 1, seenRound: 1 } });
    assert.equal(stepShown(finished), null, "a reload of a seen round");
    const unseen = startLayer({ options: { ...tourSaved(DONE, TOUR_STEPS), sends: 1, seenRound: 0 } });
    assert.deepEqual(stepShown(unseen).slice(1), ["1", "2"], "a reload of an unseen round");
  });

  it("skips a step whose note is not on the page", () => {
    /** Adversarial where: a step naming a note that was deleted or never existed throws and the whole
     *  tour never starts. */
    const ctx = startLayer({ options: tourSaved(null, []) });
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: WORKING });
    assert.doesNotThrow(() => ctx.layer.receive({ type: "tour", steps: [{ note: "ghost", text: "The ghost moved." }, TOUR_STEPS[1]] }));
    assert.doesNotThrow(() => ctx.layer.receive({ type: "status", status: DONE }));
    for (let i = 0; i < 3; i++) {
      const thread = threadOf(ctx, "n1");
      if (thread && kit.visibleText(thread).includes(TOUR_STEPS[1].text)) break;
      if (hasButton(ctx, /^Next$/)) buttonNamed(ctx, /^Next$/).click();
    }
    assert.ok(kit.visibleText(threadOf(ctx, "n1")).includes(TOUR_STEPS[1].text));
  });

  const tourCard = (ctx) => everything(ctx).find((e) => /\bcn-tour-card\b/.test(e.getAttribute("class") || ""));

  it("moves to the card of each step when every step answers the same note", () => {
    /** Adversarial where: steps that answer one note but changed different cards all show on that
     *  note's slide, so Next stays on the same slide and the same note; or a card-only step's text is
     *  not shown, or the card is not outlined. */
    const steps = [
      { note: "n1", card: "c1", text: "The budget card names the owner." },
      { card: "c3", text: "The risk card has a new picture." },
      { card: "c2", text: "The rollout plan lost a step." },
    ];
    const ctx = startLayer({ options: tourSaved(DONE, steps, { sends: 0, seenRound: 0 }) });
    assert.deepEqual(stepShown(ctx).slice(1), ["1", "3"]);
    assert.equal(ctx.currentSlide, "s1");
    assert.ok(kit.visibleText(threadOf(ctx, "n1")).includes(steps[0].text));
    buttonNamed(ctx, /^Next$/).click();
    assert.deepEqual(stepShown(ctx).slice(1), ["2", "3"]);
    assert.equal(ctx.currentSlide, "s2", "the slide of the second step's card");
    assert.ok(pageText(ctx).includes(steps[1].text), "the card-only step's text is shown");
    assert.ok(!threadOf(ctx, "n1") || !kit.visibleText(threadOf(ctx, "n1")).includes(steps[1].text));
    assert.ok(tourCard(ctx) && !kit.isHidden(tourCard(ctx)), "the step's card is outlined");
    buttonNamed(ctx, /^Next$/).click();
    assert.equal(ctx.currentSlide, "s1", "back to the slide of the third step's card");
    assert.ok(pageText(ctx).includes(steps[2].text));
    assert.ok(!pageText(ctx).includes(steps[1].text), "the earlier step's text is gone");
    buttonNamed(ctx, /^End tour$/).click();
    assert.ok(kit.isHidden(tourCard(ctx)), "the outline ends with the tour");
    assert.ok(!pageText(ctx).includes(steps[2].text));
  });

  it("skips a card-only step whose card is not on the page", () => {
    /** Adversarial where: a step naming a card the page lacks throws, or counts as a step and leaves an
     *  empty stop in the tour. */
    const steps = [{ card: "c-gone", text: "Gone." }, { card: "c3", text: "Here." }];
    const ctx = startLayer({ options: tourSaved(DONE, steps, { sends: 0, seenRound: 0 }) });
    assert.deepEqual(stepShown(ctx).slice(1), ["1", "1"]);
    assert.ok(pageText(ctx).includes("Here."));
  });

  it("numbers the steps across the review's documents and hands Next and Back to the host at a page's edge", () => {
    /** Adversarial where: a page counts only its own steps, plays its part of the tour at the same time
     *  as the other page, ends the tour at its last step instead of handing over, hands over to the
     *  wrong document or step, or ignores the host when the tour comes back to it. */
    const steps = [{ card: "c1", text: "First here." }, { card: "c3", text: "Third here." }];
    const ctx = startLayer({ options: { ...tourSaved(DONE, steps, { tour_plan: [0, 1, 0], sends: 0, seenRound: 0 }), position: 0 } });
    assert.deepEqual(stepShown(ctx).slice(1), ["1", "3"]);
    assert.ok(pageText(ctx).includes("First here."));
    buttonNamed(ctx, /^Next$/).click();
    assert.deepEqual(ctx.host.of("tour-hand").map((m) => [m.position, m.order]), [[1, 2]]);
    assert.equal(stepShown(ctx), null, "the tour leaves this page");
    ctx.layer.receive({ type: "tour-at", order: 3 });
    assert.deepEqual(stepShown(ctx).slice(1), ["3", "3"]);
    assert.equal(ctx.currentSlide, "s2");
    assert.ok(!hasButton(ctx, /^Next$/), "the last step of the review");
    buttonNamed(ctx, /^Back$/).click();
    assert.deepEqual(ctx.host.of("tour-hand").map((m) => [m.position, m.order]), [[1, 2], [1, 2]]);
    assert.deepEqual(seen(ctx).map((m) => m.round), [1], "the round is marked seen once");
  });

  it("leaves a page that does not hold the first step waiting until the tour is handed to it", () => {
    /** Adversarial where: every page of the review starts its own part of the tour at done, a page
     *  handed the tour shows another step than the one it was handed, or a page that does not know its
     *  position drops its steps instead of playing them on its own. */
    const steps = [{ card: "c3", text: "Second." }];
    const unplaced = startLayer({ options: tourSaved(null, []) });
    unplaced.layer.receive({ type: "tour", steps, plan: [0, 1] });
    unplaced.layer.receive({ type: "status", status: DONE });
    assert.deepEqual(stepShown(unplaced).slice(1), ["1", "1"], "a page with no position plays its own steps");
    const placed = startLayer({ options: { ...tourSaved(null, []), position: 1 } });
    placed.layer.receive({ type: "tour", steps, plan: [0, 1] });
    placed.layer.receive({ type: "status", status: DONE });
    assert.equal(stepShown(placed), null, "no tour before it is handed over");
    assert.equal(seen(placed).length, 0);
    placed.layer.receive({ type: "tour-at", order: 2 });
    assert.deepEqual(stepShown(placed).slice(1), ["2", "2"]);
    assert.equal(placed.currentSlide, "s2");
    assert.ok(pageText(placed).includes("Second."));
    buttonNamed(placed, /^Back$/).click();
    assert.deepEqual(placed.host.of("tour-hand").map((m) => [m.position, m.order]), [[0, 1]]);
  });
});

// ---- move proposals ----
describe("layer: move proposals", () => {
  it("moves a note to the proposed card only when you accept, and tells the host", () => {
    /** Adversarial where: the anchor moves when Compass proposes (not when you accept), the accepted
     *  move is not saved so a reload puts the note back, the host is not told, or Accept stays on the
     *  thread after it was used. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "belongs elsewhere");
    const before = clone(savedNote(ctx, id).anchor);
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "Should this note move to the card c3?", 1300)], { proposal: { card_id: "c3", at: isoMicro(T0 + 1300000) } })] });
    ctx.layer.receive({ type: "move-proposal", note: id, card_id: "c3" });
    const thread = ensureOpen(ctx, id);
    assert.ok(hasButton(ctx, /accept/i, thread), "the thread offers the move");
    ctx.clock.set(T0 + 2000000);
    ctx.layer.say(id, "let me think");
    assert.deepEqual(savedNote(ctx, id).anchor, before, "unchanged before accepting");
    buttonNamed(ctx, /accept/i, ensureOpen(ctx, id)).click();
    assert.deepEqual(ctx.host.of("move-accepted").map((m) => [m.note, m.card_id]), [[id, "c3"]]);
    const anchor = savedNote(ctx, id).anchor;
    assert.equal(anchor.card_id, "c3");
    assert.equal(anchor.card, "Cold start risk");
    assert.ok(ctx.layer.markBox(id).y >= cardOf(ctx.page, "c3").box.y, "the mark sits on the new card");
    assert.match(kit.accName(badgeOf(ctx, id)), /Cold start risk/);
    const reloaded = startLayer({ options: { saved: { notes: lastNotes(ctx), draft: "", status: null, tour: [] } } });
    assert.ok(reloaded.layer.markBox(id).y >= cardOf(reloaded.page, "c3").box.y, "after a reload");
    ctx.layer.viewSlide("s2");
    assert.ok(!hasButton(ctx, /accept/i, ensureOpen(ctx, id)), "the proposal is used up");
  });
});

// ---- keyboard and screen reader ----
describe("layer: keyboard and screen reader", () => {
  it("makes every badge a button named by its number, card and first words, with aria-expanded kept in step with its thread", () => {
    /** Adversarial where: a badge is a div or a span (unreachable by Tab), has no name or only a colour,
     *  carries the whole message as its name, or its aria-expanded disagrees with whether the thread is
     *  shown, for a resolved note and a removed one too. */
    const ctx = startLayer();
    const longMessage = "the p99 target looks too low for the sale " + Array.from({ length: 36 }, (_, i) => `word${i}`).join(" ");
    const n1 = writeNote(ctx, "c1", AREA.first, longMessage);
    const n2 = writeNote(ctx, "c2", AREA.c2text, "Ten percent is too fast", "good");
    const n3 = writeNote(ctx, "c1", AREA.far, "settle this");
    buttonNamed(ctx, /^Resolve$/, ensureOpen(ctx, n3)).click();
    const name = kit.accName(badgeOf(ctx, n1));
    assert.ok(name.startsWith("Note 1 on Latency budget: the p99 target"), name);
    assert.ok(!name.includes("word35"), `the name carries the whole message: ${name}`);
    assert.ok(kit.accName(badgeOf(ctx, n2)).includes("Rollout plan"));
    for (const b of badges(ctx)) {
      assert.equal(b.localName, "button");
      assert.ok(["true", "false"].includes(b.getAttribute("aria-expanded")), `aria-expanded ${b.getAttribute("aria-expanded")}`);
      assert.equal(b.getAttribute("aria-expanded") === "true", threadOf(ctx, b.getAttribute("data-note-id")) !== null, kit.accName(b));
    }
    badgeOf(ctx, n2).click();
    assert.equal(expanded(ctx, n2), "false");
    assert.equal(threadOf(ctx, n2), null);
  });

  it("makes every open thread a named comment region with a tab stop and shows none for a closed note", () => {
    /** Adversarial where: a thread is an unnamed div a screen reader skips, cannot be reached by Tab,
     *  or a closed note still leaves its region in the reading order. */
    const ctx = startLayer();
    const n1 = writeNote(ctx, "c1", AREA.first, "one");
    const n2 = writeNote(ctx, "c2", AREA.c2text, "two");
    const regions = openThreads(ctx);
    assert.equal(regions.length, 2);
    for (const region of regions) {
      assert.equal(region.getAttribute("role"), "comment");
      assert.equal(region.getAttribute("tabindex"), "0");
      assert.ok(kit.accName(region).trim().length > 0, "unnamed region");
      region.focus();
      assert.equal(ctx.doc.activeElement, region);
    }
    assert.ok(kit.accName(threadOf(ctx, n1)).includes("Latency budget"));
    badgeOf(ctx, n2).click();
    assert.deepEqual(openThreads(ctx).map((e) => e.getAttribute("data-note-id")), [n1]);
  });

  it("moves between notes with the arrow keys and closes a thread with Escape, returning to its badge", () => {
    /** Adversarial where: an arrow key does nothing or moves to the body, runs off either end and
     *  loses focus, or Escape leaves the thread open or drops focus on the page. */
    const ctx = startLayer();
    const ids = [writeNote(ctx, "c1", AREA.first, "one"), writeNote(ctx, "c1", AREA.mid, "two"), writeNote(ctx, "c1", AREA.far, "three")];
    for (const [forward, back] of [["ArrowRight", "ArrowLeft"], ["ArrowDown", "ArrowUp"]]) {
      badgeOf(ctx, ids[0]).focus();
      kit.key(ctx.doc.activeElement, forward);
      assert.equal(ctx.doc.activeElement, badgeOf(ctx, ids[1]), forward);
      kit.key(ctx.doc.activeElement, forward);
      assert.equal(ctx.doc.activeElement, badgeOf(ctx, ids[2]), forward);
      kit.key(ctx.doc.activeElement, forward);
      assert.ok(badges(ctx).includes(ctx.doc.activeElement), `${forward} past the last note`);
      badgeOf(ctx, ids[2]).focus();
      kit.key(ctx.doc.activeElement, back);
      assert.equal(ctx.doc.activeElement, badgeOf(ctx, ids[1]), back);
    }
    ensureOpen(ctx, ids[1]);
    textareaOf(ctx, ids[1]).focus();
    kit.key(ctx.doc.activeElement, "Escape");
    assert.equal(expanded(ctx, ids[1]), "false");
    assert.equal(ctx.doc.activeElement, badgeOf(ctx, ids[1]));
  });

  it("shows only the marks of the slide in view and hides all of them from one control", () => {
    /** Adversarial where: marks of other slides stay on the page, the one control hides only the marks
     *  of the slide in view, or changing the slide while marks are hidden shows them again. */
    const ctx = startLayer();
    const n1 = writeNote(ctx, "c1", AREA.first, "on slide one");
    ctx.layer.viewSlide("s2");
    const n3 = writeNote(ctx, "c3", AREA.c3text, "on slide two");
    ctx.layer.viewSlide("s1");
    const hidden = (id) => kit.isHidden(badgeOf(ctx, id));
    assert.deepEqual([hidden(n1), hidden(n3)], [false, true]);
    ctx.layer.viewSlide("s2");
    assert.deepEqual([hidden(n1), hidden(n3)], [true, false]);
    ctx.layer.viewSlide("s1");
    buttonNamed(ctx, /marks/i).click();
    assert.deepEqual([hidden(n1), hidden(n3)], [true, true], "hidden");
    ctx.layer.viewSlide("s2");
    assert.deepEqual([hidden(n1), hidden(n3)], [true, true], "a slide change keeps them hidden");
    buttonNamed(ctx, /marks/i).click();
    assert.deepEqual([hidden(n1), hidden(n3)], [true, false], "shown again");
  });
});

// ---- icons ----
describe("layer: icons from the page's sprite", () => {
  it("draws each mark's label beside a use of its meaning's symbol and adds no icon of its own", () => {
    /** Adversarial where: the layer draws an image or its own svg path instead of the page's symbol, a
     *  kind takes another kind's id, the resolved badge keeps the note icon, or the label is dropped
     *  for the icon. */
    const ctx = startLayer({ options: { icons: ICONS } });
    const sprite = addSprite(ctx);
    const symbolCount = kit.descendants(ctx.doc.body).filter((e) => e.localName === "symbol").length;
    const ids = {
      note: writeNote(ctx, "c1", AREA.first, "n", "note"),
      good: writeNote(ctx, "c1", AREA.far, "g", "good"),
      bad: writeNote(ctx, "c2", AREA.c2text, "b", "bad"),
    };
    for (const [kind, label] of [["note", "Note"], ["good", "Good"], ["bad", "Bad"]]) {
      const b = badgeOf(ctx, ids[kind]);
      const uses = kit.descendants(b).filter((e) => e.localName === "use");
      assert.deepEqual(uses.map(kit.useId), [ICONS[kind]], kind);
      assert.ok(kit.visibleText(b).includes(label), `${kind} label`);
      assert.ok(kit.descendants(sprite).some((e) => e.localName === "symbol" && e.getAttribute("id") === ICONS[kind]), `${kind} symbol in the sprite`);
    }
    buttonNamed(ctx, /^Resolve$/, ensureOpen(ctx, ids.note)).click();
    assert.deepEqual(kit.descendants(badgeOf(ctx, ids.note)).filter((e) => e.localName === "use").map(kit.useId), [ICONS.resolved]);
    const all = kit.descendants(ctx.doc.body);
    assert.equal(all.filter((e) => e.localName === "img").length, 0, "an image draws an icon");
    assert.equal(all.filter((e) => e.localName === "symbol").length, symbolCount, "the layer put in symbols of its own");
  });

  it("shows the label alone when the page has no icon map or lacks a meaning", () => {
    /** Adversarial where: a page with no `data-icons` map still gets an icon element, a meaning missing
     *  from the map draws `#undefined`, or the missing meaning takes down the marks that do have one. */
    const rows = [
      { name: "no map", icons: undefined, goodHasIcon: false, badHasIcon: false },
      { name: "an empty map", icons: {}, goodHasIcon: false, badHasIcon: false },
      { name: "a map without bad", icons: { note: ICONS.note, good: ICONS.good, resolved: ICONS.resolved }, goodHasIcon: true, badHasIcon: false },
    ];
    for (const row of rows) {
      const ctx = startLayer({ options: { icons: row.icons } });
      const good = writeNote(ctx, "c1", AREA.first, "g", "good");
      const bad = writeNote(ctx, "c1", AREA.far, "b", "bad");
      const iconsIn = (id) => kit.descendants(badgeOf(ctx, id)).filter((e) => ["svg", "use", "img"].includes(e.localName));
      assert.equal(iconsIn(good).length > 0, row.goodHasIcon, `${row.name}: good`);
      assert.equal(iconsIn(bad).length, 0, `${row.name}: bad`);
      assert.ok(kit.visibleText(badgeOf(ctx, bad)).includes("Bad"), `${row.name}: the label stands alone`);
      for (const use of kit.descendants(ctx.doc.body).filter((e) => e.localName === "use")) assert.doesNotMatch(kit.useId(use), /undefined|null/, row.name);
    }
  });

  it("draws the Minimize control of an open note as its icon alone, named and titled", () => {
    /** Adversarial where: the word stays beside the icon, the icon replaces the accessible name, the
     *  tooltip is lost, the icon is drawn from another meaning's symbol, or the icon button no longer
     *  minimizes the note and hands focus back to its badge. */
    const ctx = startLayer({ options: { icons: ICONS } });
    addSprite(ctx);
    const id = writeNote(ctx, "c1", AREA.first, "words");
    const thread = ensureOpen(ctx, id);
    const minimize = buttonNamed(ctx, /^Minimize this note$/, thread);
    assert.deepEqual(kit.descendants(minimize).filter((e) => e.localName === "use").map(kit.useId), [ICONS.minimize]);
    assert.equal(kit.visibleText(minimize), "", "no word beside the icon");
    assert.equal(minimize.getAttribute("title"), "Minimize");
    assert.equal(minimize.getAttribute("type"), "button");
    minimize.click();
    assert.equal(threadOf(ctx, id), null, "the thread is minimized");
    assert.equal(ctx.doc.activeElement, badgeOf(ctx, id), "focus returns to the badge");
  });

  it("shows the word Minimize, still named and titled, when the page has no icon for it", () => {
    /** Adversarial where: a page without a minimize icon gets an empty button with no name, an icon
     *  element pointing at `#undefined`, or loses the tooltip; an empty or non-text id counts as an icon. */
    const rows = [
      { name: "no map", icons: undefined },
      { name: "an empty map", icons: {} },
      { name: "a map without minimize", icons: { note: ICONS.note, good: ICONS.good } },
      { name: "an empty id", icons: { minimize: "" } },
      { name: "a number as id", icons: { minimize: 7 } },
      { name: "null as id", icons: { minimize: null } },
    ];
    for (const row of rows) {
      const ctx = startLayer({ options: { icons: row.icons } });
      const id = writeNote(ctx, "c1", AREA.first, "words");
      const thread = ensureOpen(ctx, id);
      const minimize = buttonNamed(ctx, /^Minimize this note$/, thread);
      assert.equal(kit.visibleText(minimize), "Minimize", row.name);
      assert.equal(minimize.getAttribute("title"), "Minimize", row.name);
      assert.deepEqual(kit.descendants(minimize).filter((e) => ["svg", "use", "img"].includes(e.localName)), [], row.name);
      minimize.click();
      assert.equal(threadOf(ctx, id), null, `${row.name}: the word button minimizes too`);
    }
  });
});

// ---- loading the layer ----
describe("layer: loading", () => {
  it("runs a whole round in a bare script context through the document it is given", () => {
    /** Adversarial where: the layer reaches for `document`, `window`, a timer or `console`, which a
     *  page that injects the file as a plain script before </body> may not offer the same way, or the
     *  global export lacks `mount`. */
    const fs = require("node:fs");
    const vm = require("node:vm");
    const sandbox = {};
    vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync(NOTES_PATH, "utf8"), sandbox, { filename: "notes.js" });
    assert.equal(typeof sandbox.CompassNotes.mount, "function");
    const doc = new kit.FakeDocument();
    const root = doc.createElement("div");
    doc.body.appendChild(root);
    const host = kit.makeHost();
    const clock = kit.makeClock(T0, 1000);
    const layer = sandbox.CompassNotes.mount({ doc, root, host, now: clock.now, measure: () => layerPage(), slide: "s1", goTo() {} });
    const id = layer.draw({ cardId: "c1", area: AREA.first, kind: "good" });
    layer.say(id, "hello");
    assert.equal(host.last("notes").notes[0].messages[0].text, "hello");
    const send = kit.descendants(doc.body).find((e) => e.localName === "button" && /^Send to Compass/.test(kit.accName(e)));
    assert.ok(send, "a Send button");
    send.click();
    assert.deepEqual(host.of("send")[0].notes, [id]);
  });
});

// ======================================================================
// Layer adversarial tests: thread placement and round status, loss of information,
// hostile input, lifecycle, the tour, pointer gestures, keyboard and icons.
// ======================================================================

const layerElOf = (ctx) => ctx.root.firstElementChild;
const surfaceOf = (ctx) => kit.descendants(ctx.root).find((e) => e.getAttribute("class") === "cn-surface");
const gripOf = (ctx, id) => kit.descendants(badgeOf(ctx, id).parentNode).find((e) => e.getAttribute("class") === "cn-grip");
// One pointer gesture on `target`: press at `from`, move to `to`, then end it.
function gesture(target, from, to, opts = {}) {
  const base = { bubbles: true, pointerId: opts.pointerId === undefined ? 1 : opts.pointerId };
  target.dispatchEvent({ ...base, type: "pointerdown", clientX: from.x, clientY: from.y, button: opts.button === undefined ? 0 : opts.button });
  target.dispatchEvent({ ...base, type: "pointermove", clientX: to.x, clientY: to.y });
  target.dispatchEvent({ ...base, type: opts.end || "pointerup", clientX: to.x, clientY: to.y });
}
const isLive = (e) => {
  for (let n = e; n && n.nodeType === 1; n = n.parentNode) {
    if (["status", "alert"].includes(n.getAttribute("role")) || ["polite", "assertive"].includes(n.getAttribute("aria-live"))) return true;
  }
  return false;
};
const postedStamps = (ctx, id) => savedNote(ctx, id).messages.map((m) => m.at);
const HOSTILE = '<img src=x onerror="alert(1)"></script><script>alert(2)</script><b>bold</b>&amp;';
const DONE_STATUS = { state: "done", text: "Ready", step: null, of: null };
const WORKING_STATUS = { state: "working", text: "Reading", step: null, of: null };

// ---- thread placement, round status and unread flags ----
describe("layer adversarial: thread placement, round status and unread flags", () => {
  it("keeps a thread inside the layer when its mark sits at the right edge", () => {
    /** Adversarial where: a thread is placed at its mark's left edge with a fixed width, so a mark near
     *  the right edge of the page puts the text field off the screen where it cannot be read or typed in. */
    const ctx = startLayer({ options: { slide: "s2" } });
    layerElOf(ctx)._rect = { x: 0, y: 0, width: 700, height: 1300 };
    const id = writeNote(ctx, "c3", { x: 600, y: 950, w: 90, h: 30 }, "a note at the right edge");
    const thread = threadOf(ctx, id);
    assert.ok(thread, "the thread is open");
    const left = parseFloat(thread.style.left);
    assert.ok(left + 416 <= 700 + 0.5, `the thread starts at ${left}px and is 26rem (416px) wide in a layer 700px wide`);
  });

  it("keeps a thread inside the layer when its mark sits at the bottom edge", () => {
    /** Adversarial where: a thread is placed below its mark with no room check, so a mark at the foot of
     *  the last card puts the whole thread below the page where the human cannot reach it. */
    const ctx = startLayer({ options: { slide: "s2" } });
    layerElOf(ctx)._rect = { x: 0, y: 0, width: 700, height: 1300 };
    const id = writeNote(ctx, "c3", { x: 40, y: 1265, w: 90, h: 30 }, "a note at the bottom edge");
    const thread = threadOf(ctx, id);
    assert.ok(thread, "the thread is open");
    const top = parseFloat(thread.style.top);
    assert.ok(top + 120 <= 1300, `the thread starts at ${top}px; the head, one message and the field need 120px below it in a layer 1300px high`);
  });

  it("keeps Send off for a done line that belongs to an earlier round", () => {
    /** Adversarial where: any `done` status, including one replayed from the previous round's file,
     *  re-enables Send while Compass works on the round just sent, so a second send goes out mid-round.
     *  The status carries `after_send`, the newest taken send when it was written. */
    const ctx = startLayer({ options: { sends: 1, seenRound: 1, saved: { notes: [cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])], draft: "", status: DONE_STATUS, tour: [] } } });
    sendButton(ctx).click();
    assert.equal(ctx.host.of("send").length, 1);
    ctx.layer.receive({ type: "status", status: { ...DONE_STATUS, after_send: 1 } });
    assert.ok(isOff(sendButton(ctx)), "Send is on again before Compass has said it is working or finished this round");
    ctx.layer.receive({ type: "status", status: { ...DONE_STATUS, after_send: 2 } });
    assert.ok(!isOff(sendButton(ctx)), "the done of this round did not turn Send on");
  });

  it("lets a done with no after_send end the round, as an older writer's status does", () => {
    /** Adversarial where: the guard against a stale done also blocks a status written without
     *  `after_send`, so Send stays off for good after a round. */
    const ctx = startLayer({ options: { sends: 1, seenRound: 1, saved: { notes: [cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])], draft: "", status: null, tour: [] } } });
    sendButton(ctx).click();
    assert.ok(isOff(sendButton(ctx)));
    ctx.layer.receive({ type: "status", status: DONE_STATUS });
    assert.ok(!isOff(sendButton(ctx)));
  });

  it("ends a round with working then done and allows the next Send", () => {
    /** Adversarial where: a guard against a stale done also blocks the real done, so Send stays off
     *  for good after the first round. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "first");
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: WORKING_STATUS });
    assert.ok(isOff(sendButton(ctx)));
    ctx.layer.receive({ type: "status", status: DONE_STATUS });
    assert.ok(!isOff(sendButton(ctx)));
    ctx.layer.say(id, "one more thing");
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send").map((m) => m.n), [1, 2]);
  });

  it("flags a reply that arrives for an open note while another slide is in view", () => {
    /** Adversarial where: a reply is flagged unread only when the note's thread is closed, so a note left
     *  open on a slide that is not in view takes the reply unseen and the badge shows nothing on return. */
    const ctx = startLayer();
    writeNote(ctx, "c1", AREA.first, "on slide one");
    ctx.layer.viewSlide("s2");
    const far = writeNote(ctx, "c3", AREA.c3text, "on slide two");
    assert.equal(expanded(ctx, far), "true");
    ctx.layer.viewSlide("s1");
    ctx.layer.receive({ type: "replies", notes: [replyTo(far, [msg("compass", "the card now names the gate", 3600)])] });
    ctx.layer.viewSlide("s2");
    assert.equal(badgeOf(ctx, far).getAttribute("data-unread"), "true");
  });

  it("flags a reply that arrives for an open note while the marks are hidden", () => {
    /** Adversarial where: hiding the marks hides the open thread too, and a reply that arrives meanwhile
     *  is taken as read although its thread was never shown. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    buttonNamed(ctx, /marks/i).click();
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "an answer", 3600)])] });
    buttonNamed(ctx, /marks/i).click();
    assert.equal(badgeOf(ctx, id).getAttribute("data-unread"), "true");
  });

  it("keeps the unread highlight of a closed note on another slide until its thread opens", () => {
    /** Adversarial where: a slide change or a refresh clears the highlight, so a reply that arrived for
     *  a note on another slide is lost when the human goes there. */
    const ctx = startLayer();
    ctx.layer.viewSlide("s2");
    const far = writeNote(ctx, "c3", AREA.c3text, "on slide two");
    badgeOf(ctx, far).click();
    ctx.layer.viewSlide("s1");
    ctx.layer.receive({ type: "replies", notes: [replyTo(far, [msg("compass", "an answer", 3600)])] });
    ctx.layer.refresh();
    ctx.layer.viewSlide("s2");
    assert.equal(badgeOf(ctx, far).getAttribute("data-unread"), "true");
    badgeOf(ctx, far).click();
    assert.equal(badgeOf(ctx, far).getAttribute("data-unread"), null);
  });

  it("announces whatever it says when Send is pressed with no open note, and posts no send", () => {
    /** Adversarial where: the layer writes a hint nobody asked for into a node that is not a live
     *  region, so a screen-reader user presses Send and hears nothing; or the empty press posts a send
     *  and uses up a round number. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "answered", 3600)])] });
    sendButton(ctx).click();
    assert.equal(ctx.host.of("send").length, 0);
    const spoken = kit.descendants(ctx.doc.body).filter((e) => !kit.isHidden(e) && /nothing to send/i.test(kit.visibleText(e)));
    if (spoken.length) assert.ok(spoken.some(isLive), "the text is shown but is not in a live region");
    ctx.layer.say(id, "a follow-up");
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send").map((m) => m.n), [1], "the empty press used no round number");
  });

  it("announces the hint when a drag lands outside every card", () => {
    /** Adversarial where: a drag over empty space makes no note and says why in a node a screen reader
     *  never reads. */
    const ctx = startLayer();
    buttonNamed(ctx, /^Note$/).click();
    gesture(surfaceOf(ctx), { x: 900, y: 10 }, { x: 960, y: 60 });
    assert.equal(badges(ctx).length, 0);
    const spoken = kit.descendants(ctx.doc.body).filter((e) => !kit.isHidden(e) && /draw the mark/i.test(kit.visibleText(e)) && e.children.length === 0);
    if (spoken.length) assert.ok(spoken.some(isLive), "the text is shown but is not in a live region");
  });
});

// ---- losing nothing ----
describe("layer adversarial: nothing the human wrote is lost", () => {
  it("keeps the draft, the caret and the focus of the note he types in when replies for that note arrive, however many", () => {
    /** Adversarial where: a reply for the open note redraws the thread, so the half-typed text, the
     *  selection or the focus is lost, or the host is told the draft is empty. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "first");
    const field = textareaOf(ctx, id);
    kit.type(field, "my half-written follow-up");
    field.setSelectionRange(5, 9);
    const drafts = ctx.host.of("draft").length;
    for (let i = 0; i < 5; i++) {
      ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", `answer ${i}`, 3600 + i)])] });
      assert.equal(textareaOf(ctx, id), field, "the field is the same element");
      assert.equal(field.value, "my half-written follow-up");
      assert.equal(ctx.doc.activeElement, field);
      assert.deepEqual([field.selectionStart, field.selectionEnd], [5, 9]);
    }
    assert.equal(ctx.host.of("draft").length, drafts, "no draft message was posted by a reply");
    assert.equal(kit.descendants(threadOf(ctx, id)).filter((e) => e.getAttribute("data-author") === "compass").length, 5);
  });

  it("takes nothing from another page's note that the file holds under the id of one of its own", () => {
    /** Adversarial where: two pages number their notes alike, and the words or the proposal of the
     *  other page's note join this one, whose next save writes them as its own. */
    const ctx = startLayer();
    const theirs = (id) => replyTo(id, [msg("human", "their words", -500), msg("compass", "an answer to them", 3600)],
      { anchor: { card_id: "c3", quote: "their quote" }, proposal: { card_id: "c3", at: isoMicro(T0) } });
    const written = writeNote(ctx, "c1", AREA.first, "my words");
    const bare = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    ctx.layer.receive({ type: "replies", notes: [theirs(written), theirs(bare)] });
    ctx.layer.say(bare, "my second words");
    assert.deepEqual(savedNote(ctx, written).messages.map((m) => m.text), ["my words"]);
    assert.deepEqual(savedNote(ctx, bare).messages.map((m) => m.text), ["my second words"]);
    assert.equal(savedNote(ctx, written).proposal, undefined);
    const own = savedNote(ctx, written).messages;
    ctx.layer.receive({ type: "replies", notes: [replyTo(written, [...own, msg("compass", "an answer to me", 3601)])] });
    ctx.layer.say(bare, "one more");
    assert.deepEqual(savedNote(ctx, written).messages.map((m) => m.text), ["my words", "an answer to me"]);
  });

  it("takes the answer to a message he deleted since, on a note another writer moved", () => {
    /** Adversarial where: a note left with no words is told from another page's note by its place
     *  alone, so the answer to what he had said is dropped. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "my words");
    const said = savedNote(ctx, id).messages;
    const button = ctx.doc.querySelector(".cn-msg-delete");
    assert.ok(button, "a message of his can be deleted");
    button.click();
    assert.deepEqual(savedNote(ctx, id).messages, []);
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [...said, msg("compass", "an answer", 3600)], { anchor: { card_id: "c3", quote: "elsewhere" } })] });
    ctx.layer.say(id, "thanks");
    assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text), ["an answer", "thanks"]);
  });

  it("takes the answers to a note it was loaded with, or whose message he deleted elsewhere", () => {
    /** Adversarial where: the words the page shows were deleted in another tab, so none of them is in
     *  the file, and the page takes its own note for another page's from then on. */
    const first = msg("human", "one", -500);
    const saved = { notes: [{ id: "n1", kind: "note", anchor: { card_id: "c1", quote: "" }, resolved: false, deleted: false, messages: [first] }], draft: "", status: null, tour: [] };
    const loaded = startLayer({ options: { saved } });
    const made = startLayer();
    const id = writeNote(made, "c1", AREA.first, "one");
    for (const [ctx, note, gone] of [[loaded, "n1", []], [made, id, savedNote(made, id).messages]]) {
      ctx.layer.receive({ type: "replies", notes: [replyTo(note, [msg("human", "two", 3600), msg("compass", "an answer", 3601)],
        { removed: gone.map((m) => ({ author: m.author, at: m.at })) })] });
      ctx.layer.say(note, "thanks");
      assert.deepEqual(savedNote(ctx, note).messages.map((m) => m.text).slice(-3), ["two", "an answer", "thanks"]);
    }
  });

  it("takes a mark with no words here for another page's at the same place until its save is confirmed", () => {
    /** Adversarial where: marks over pictures of one card have one place and no quote, so the words
     *  said on the other page's mark, or the answer to words deleted there, join this one. */
    const theirWords = [msg("human", "their words", 3600), msg("compass", "an answer to them", 3601)];
    const entries = {
      said: { messages: theirWords },
      deleted: { messages: theirWords.slice(1), removed: [{ author: "human", at: theirWords[0].at }] },
    };
    for (const [name, entry] of Object.entries(entries)) {
      const ctx = startLayer();
      const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
      const { anchor } = savedNote(ctx, id);
      const told = { type: "replies", notes: [{ id, anchor, ...entry }] };
      ctx.layer.receive(told);
      ctx.layer.say(id, "mine");
      assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text), ["mine"], `${name}: not confirmed`);
      const own = startLayer();
      const mark = own.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
      own.layer.receive({ type: "saved", rev: own.host.last("notes").rev });
      own.layer.receive({ ...told, notes: [{ ...told.notes[0], id: mark }] });
      own.layer.say(mark, "more");
      assert.deepEqual(savedNote(own, mark).messages.map((m) => m.text), [...entry.messages.map((m) => m.text), "more"], `${name}: confirmed`);
    }
  });

  it("takes nothing Compass wrote on another page's mark that has no words either", () => {
    /** Adversarial where: only the human's words tell another page's note, so on a mark with none an
     *  answer of Compass and a move it proposed join this page's mark, whose save writes them. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "about the other mark", 3600)],
      { anchor: { card_id: "c3", quote: "their quote" }, proposal: { card_id: "c3", at: isoMicro(T0) } })] });
    ctx.layer.say(id, "my words");
    assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text), ["my words"]);
    assert.equal(savedNote(ctx, id).proposal, undefined);
  });

  it("shows what he wrote in another tab on a mark of this one that he moved there", () => {
    /** Adversarial where: a saved mark with no words here is told by its place alone, so once it is
     *  moved in another tab, the words he gave it there and the answers to them never show here. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    ctx.layer.receive({ type: "saved", rev: ctx.host.last("notes").rev });
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("human", "from the other tab", 3600), msg("compass", "an answer", 3601)],
      { anchor: { card_id: "c3", quote: "elsewhere" } })] });
    ctx.layer.say(id, "from here");
    assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text).sort(), ["an answer", "from here", "from the other tab"]);
  });

  it("takes nothing of another note on a mark that was stored bare and whose words are not confirmed", () => {
    /** Adversarial where: the words are stored and their answer was lost, the file no longer names the
     *  page, and the other page's note is told under the id this page gave its own. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    ctx.layer.receive({ type: "saved", rev: ctx.host.last("notes").rev });
    ctx.layer.say(id, "my words");
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("human", "their words", 3600)], { anchor: { card_id: "c3", quote: "" } })] });
    ctx.layer.say(id, "more");
    assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text), ["my words", "more"]);
  });

  describe("typing", () => {
    const typing = () => {
      const ctx = startLayer({});
      const id = ctx.layer.draw({ cardId: "c1", area: cardAreas().first });
      const field = textareaOf(ctx, id);
      const told = [];
      mock.timers.enable({ apis: ["setTimeout"] });
      const end = notes().watchTyping(ctx.doc, (on) => told.push(on));
      field.focus();
      const fire = (type, target = field) => target.dispatchEvent({ type, bubbles: true });
      return { ctx, field, told, end, fire, pass: (ms) => mock.timers.tick(ms), took: () => told.splice(0) };
    };
    afterEach(() => mock.timers.reset());

    it("lasts until five seconds after the last key", () => {
      const t = typing();
      assert.deepEqual(t.took(), [], "a field with the focus and no key");
      t.fire("keydown");
      t.pass(4900);
      t.fire("input");
      t.pass(4900);
      assert.deepEqual(t.took(), [true, true]);
      t.pass(200);
      assert.deepEqual(t.took(), [false]);
    });

    it("ends at once when the field is left or the typing is ended", () => {
      const t = typing();
      t.fire("keydown");
      // In a browser no field has the focus any more when `focusout` arrives.
      t.ctx.doc.activeElement = t.ctx.doc.body;
      t.fire("focusout");
      assert.deepEqual(t.took(), [true, false]);
      t.field.focus();
      t.fire("keydown");
      t.end();
      t.end();
      assert.deepEqual(t.took(), [true, false]);
      t.pass(9000);
      assert.deepEqual(t.took(), []);
    });

    it("goes on when only the window loses the focus", () => {
      const t = typing();
      t.fire("keydown");
      t.fire("focusout");
      assert.deepEqual(t.took(), [true]);
    });

    it("lasts for as long as a composition is open in the field", () => {
      const t = typing();
      t.fire("compositionstart");
      t.fire("input");
      t.pass(60000);
      assert.deepEqual(t.took(), [true, true]);
      t.fire("compositionend");
      t.pass(5100);
      assert.deepEqual(t.took(), [true, false]);
      t.fire("compositionstart");
      t.ctx.doc.activeElement = t.ctx.doc.body;
      t.pass(5100);
      assert.deepEqual(t.took(), [true, false], "the field was taken off the page");
    });

    it("is no key on a button", () => {
      const t = typing();
      const button = kit.descendants(t.ctx.doc.body).find((e) => e.localName === "button");
      button.focus();
      t.took();
      t.fire("keydown", button);
      assert.deepEqual(t.took(), []);
    });
  });

  describe("a field handed to a new copy of the page", () => {
    const words = (...texts) => texts.map((text, i) => msg("human", text, i));
    const open = (list, drafts) => startLayer({ options: { saved: { drafts, status: null, tour: [], notes: list } } });
    const note = (id, messages, quote = "") => ({ id, kind: "note", anchor: { card_id: "c1", quote }, resolved: false, deleted: false, messages });
    const held = (ctx, id, start, end) => {
      openNote(ctx, id);
      const field = textareaOf(ctx, id);
      field.focus();
      field.setSelectionRange(start, end);
      return JSON.parse(JSON.stringify(ctx.layer.heldField()));
    };
    const go = (ctx, field, focus = true) => ctx.layer.receive({ type: "field-go", field, focus });

    it("opens its note with the text, the focus and the cursor", () => {
      const saved = [[note("n1", words("one")), note("n2", words("two"))], { n1: "half typed" }];
      const field = held(open(...saved), "n1", 2, 4);
      const ctx = open(...saved);
      go(ctx, field);
      const area = textareaOf(ctx, "n1");
      assert.equal(ctx.doc.activeElement, area);
      assert.deepEqual([area.value, area.selectionStart, area.selectionEnd], ["half typed", 2, 4]);
      const quiet = open(...saved);
      go(quiet, field, false);
      assert.notEqual(quiet.doc.activeElement, textareaOf(quiet, "n1"));
    });

    it("finds its note under another id and never opens another note that has the old id", () => {
      /** Adversarial where: the next letters go to a note of another page that is called n1 in the file. */
      const field = held(open([note("n1", words("mine"))], { n1: "half typed" }), "n1", 1, 1);
      const moved = open([note("n1", [msg("human", "theirs", 50)]), note("n2", words("mine"))], { n2: "half typed" });
      go(moved, field);
      assert.equal(moved.doc.activeElement, textareaOf(moved, "n2"));
      const gone = open([note("n1", [msg("human", "theirs", 50)])], {});
      go(gone, field);
      assert.notEqual(gone.doc.activeElement, textareaOf(gone, "n1"));
    });

    it("knows a note with no message by its half typed text, or by its place when it has none", () => {
      const field = held(open([note("n1", [])], { n1: "half typed" }), "n1", 9, 9);
      const typed = open([note("n1", []), note("n2", [])], { n2: "half typed" });
      go(typed, field);
      assert.equal(typed.doc.activeElement, textareaOf(typed, "n2"));
      const empty = held(open([note("n1", [], "here")], {}), "n1", 0, 0);
      const placed = open([note("n1", [], "there"), note("n2", [], "here")], {});
      go(placed, empty);
      assert.equal(placed.doc.activeElement, textareaOf(placed, "n2"));
    });

    it("takes no note that holds a reply or half typed text for an empty mark at the same place", () => {
      /** Adversarial where: only the person's own messages are looked at, and the next letters go into
       *  the half typed text of a note that Compass answered. */
      const reply = [msg("compass", "a reply", 5)];
      const mark = held(open([note("n4", [], "here")], {}), "n4", 0, 0);
      const ctx = open([note("n1", reply, "here"), note("n2", [], "here"), note("n8", [], "here")], { n1: "another text", n2: "one more" });
      go(ctx, mark);
      assert.equal(ctx.doc.activeElement, textareaOf(ctx, "n8"));
      const none = open([note("n1", reply, "here"), note("n2", [], "here")], { n2: "one more" });
      go(none, mark);
      for (const id of ["n1", "n2"]) assert.notEqual(none.doc.activeElement, textareaOf(none, id));
      const answered = open([note("n1", [], "here"), note("n2", reply, "here")], {});
      go(answered, held(open([note("n4", reply, "here")], {}), "n4", 0, 0));
      assert.equal(answered.doc.activeElement, textareaOf(answered, "n2"), "a note with only a reply is known by it");
    });

    it("keeps the cursor inside a shorter text and takes no field that is not one", () => {
      const field = held(open([note("n1", words("one"))], { n1: "half typed" }), "n1", 9, 9);
      const ctx = open([note("n1", words("one"))], { n1: "half" });
      go(ctx, field);
      assert.equal(textareaOf(ctx, "n1").selectionStart, 4);
      for (const wrong of [null, 5, {}, { note: 5 }, { note: { words: 1 } }, { answer: "none" }]) go(ctx, wrong);
      assert.equal(open([note("n1", words("one"))], {}).layer.heldField(), null, "nothing has the focus");
    });
  });

  it("clears a draft it took over when another tab said it, and never text typed here", () => {
    /** Adversarial where: the same words are said once more by the Send of this tab, or words typed
     *  here, the same or others, are gone. */
    const words = "half typed";
    const open = () => startLayer({ options: { saved: { drafts: { n1: words }, status: null, tour: [], notes: [
      { id: "n1", kind: "note", anchor: { card_id: "c1", quote: "" }, resolved: false, deleted: false, messages: [msg("human", "one", -500)] }] } } });
    const hear = (ctx, author, text) => ctx.layer.receive({ type: "replies", notes: [replyTo("n1", [msg("human", "one", -500), msg(author, text, 3600)])] });
    const left = (type, author, text) => {
      const ctx = open();
      openNote(ctx, "n1");
      if (type !== null) kit.type(textareaOf(ctx, "n1"), type);
      hear(ctx, author, text);
      return textareaOf(ctx, "n1").value;
    };
    assert.equal(left(null, "human", words), "");
    assert.equal(left(words, "human", words), words, "typed here again");
    assert.equal(left("half typed, more", "human", words), "half typed, more");
    assert.equal(left(null, "human", "other words"), words);
    assert.equal(left(null, "compass", words), words);
  });

  it("does not take a move proposed for another page's note under the id of its own", () => {
    /** Adversarial where: the note told first is left out as another page's, and the move proposed for
     *  it comes in a message that names only the id. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "my words");
    const proposals = () => kit.descendants(ctx.root).filter((e) => e.classList && e.classList.contains("cn-proposal") && !e.hidden).length;
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("human", "their words", -500)])] });
    ctx.layer.receive({ type: "move-proposal", note: id, card_id: "c3" });
    const taken = proposals();
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, savedNote(ctx, id).messages)] });
    ctx.layer.receive({ type: "move-proposal", note: id, card_id: "c3" });
    assert.deepEqual([taken, proposals()], [0, 1]);
  });

  it("does not drop a note he created and the host has not yet seen saved when replies omit it or hold fewer of its messages", () => {
    /** Adversarial where: `replies` is taken as the whole truth, so a note created after the file was
     *  read vanishes, or a stale copy with fewer messages truncates a thread. */
    const ctx = startLayer();
    const a = writeNote(ctx, "c1", AREA.first, "a one");
    ctx.layer.say(a, "a two");
    const b = writeNote(ctx, "c1", AREA.far, "b one");
    ctx.layer.say(b, "b two");
    for (const notesList of [[], [replyTo(a, [msg("compass", "an answer", 3600)])], [replyTo(b, [])], [replyTo(b, [savedNote(ctx, b).messages[0]])]]) {
      ctx.layer.receive({ type: "replies", notes: notesList });
    }
    assert.deepEqual(badges(ctx).map((e) => e.getAttribute("data-note-id")).sort(), [a, b].sort());
    ctx.layer.say(a, "a three");
    assert.deepEqual(savedNote(ctx, b).messages.map((m) => m.text), ["b one", "b two"]);
    assert.deepEqual(savedNote(ctx, a).messages.map((m) => m.text), ["a one", "a two", "an answer", "a three"]);
  });

  it("shows saved only for the newest revision it posted, after two changes before the first answer", () => {
    /** Adversarial where: the first answer marks the page saved although a later change is still not
     *  read back, a replayed older answer takes it back, or an answer for a revision never sent marks it
     *  saved. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    ctx.layer.say(id, "one");
    ctx.layer.say(id, "two");
    const revs = ctx.host.of("notes").map((m) => m.rev);
    assert.equal(revs.length, 3);
    assert.ok(revs[0] < revs[1] && revs[1] < revs[2], `revisions ${revs}`);
    const state = () => threadOf(ctx, id).getAttribute("data-save");
    ctx.layer.receive({ type: "saved", rev: revs[0] });
    assert.equal(state(), "unsaved", "the first revision is not the newest");
    ctx.layer.receive({ type: "saved", rev: revs[1] });
    assert.equal(state(), "unsaved", "the second revision is not the newest");
    ctx.layer.receive({ type: "saved", rev: revs[2] + 5 });
    assert.equal(state(), "unsaved", "a revision never sent");
    assert.ok(!/\bSaved\b/.test(kit.visibleText(threadOf(ctx, id))), kit.visibleText(threadOf(ctx, id)));
    ctx.layer.receive({ type: "saved", rev: revs[2] });
    assert.equal(state(), "saved");
    ctx.layer.receive({ type: "saved", rev: revs[0] });
    assert.equal(state(), "saved", "an older answer replayed later changes nothing");
    ctx.layer.say(id, "three");
    assert.equal(state(), "unsaved", "a new change makes it unsaved again");
  });

  it("keeps a deleted note, with its whole thread and fields the layer does not know, in every later notes message", () => {
    /** Adversarial where: a deleted note drops out of the posted list at the next change of another
     *  note, a later reply for it resurrects its badge, or fields the layer does not know are lost when
     *  the whole file is written again. */
    const stored = cliNote("n4", "c1", "Latency budget", [msg("human", "first", 0), msg("compass", "second", 1)]);
    stored.agent_flag = { seen: true, tags: ["x"] };
    stored.anchor.extra_anchor_field = 7;
    const ctx = startLayer({ options: { saved: { notes: [stored, cliNote("n5", "c2", "Rollout plan", [msg("human", "other", 2)])], draft: "", status: null, tour: [] } } });
    buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, "n4")).click();
    const fresh = writeNote(ctx, "c3", AREA.c3text, "after the delete");
    ctx.layer.placeMark(fresh, { ...AREA.c3text, w: AREA.c3text.w / 2 });
    buttonNamed(ctx, /^Resolve$/, ensureOpen(ctx, "n5")).click();
    ctx.layer.receive({ type: "replies", notes: [replyTo("n4", [msg("compass", "a late answer", 3600)])] });
    ctx.layer.say(fresh, "again");
    assert.ok(!badges(ctx).some((b) => b.getAttribute("data-note-id") === "n4"), "a reply brought the deleted note back");
    const kept = lastNotes(ctx).find((n) => n.id === "n4");
    assert.ok(kept, "the deleted note left the posted list");
    assert.equal(kept.deleted, true);
    assert.deepEqual(kept.messages.map((m) => m.text), ["first", "second", "a late answer"]);
    assert.deepEqual(kept.agent_flag, { seen: true, tags: ["x"] });
    assert.equal(kept.anchor.extra_anchor_field, 7);
  });

  it("marks a note carried from an earlier review in its title and keeps the field when the file is written again", () => {
    /** Adversarial where: the hint shows on a note that was written in this review, or the layer drops
     *  `carried_from` at the next whole write so the mark is lost. */
    const carried = cliNote("n1", "c1", "Latency budget", [msg("human", "old words", 0), msg("compass", "old reply", 1)]);
    carried.carried_from = "20260101T000000-abc123";
    const own = cliNote("n2", "c2", "Rollout plan", [msg("human", "new words", 2)]);
    const ctx = startLayer({ options: { saved: { notes: [carried, own], draft: "", status: null, tour: [] } } });
    const shown = (id) => kit.visibleText(threadOf(ctx, ensureOpen(ctx, id) && id));
    assert.match(shown("n1"), /\(from the last version\)/);
    assert.ok(!/from the last version/.test(shown("n2")), "a note of this review is not marked");
    ctx.layer.say("n2", "more");
    assert.equal(lastNotes(ctx).find((n) => n.id === "n1").carried_from, "20260101T000000-abc123");
  });

  it("keeps fields of a stored message that the layer does not know when it writes the file again", () => {
    /** Adversarial where: a message read from the file is rebuilt from author, time and text only, so a
     *  field the command line or a newer page added to a message is erased by the next whole write. */
    const stored = cliNote("n1", "c1", "Latency budget", [{ ...msg("human", "words", 0), edited_at: isoMicro(T0 + 5000), pinned: true }]);
    const ctx = startLayer({ options: { saved: { notes: [stored], draft: "", status: null, tour: [] } } });
    ctx.layer.say("n1", "a second message");
    const first = savedNote(ctx, "n1").messages[0];
    assert.equal(first.pinned, true, JSON.stringify(first));
    assert.equal(first.edited_at, isoMicro(T0 + 5000));
  });

  it("keeps a stored message whose author the layer does not know when it writes the file again", () => {
    /** Adversarial where: a message by an author other than you and Compass is dropped on load, so the
     *  next whole write erases it from the file. */
    const stored = cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0), { author: "reviewer-bot", at: isoMicro(T0 + 1000), text: "a third voice" }]);
    const ctx = startLayer({ options: { saved: { notes: [stored], draft: "", status: null, tour: [] } } });
    ctx.layer.say("n1", "more");
    assert.ok(savedNote(ctx, "n1").messages.some((m) => m.text === "a third voice"), JSON.stringify(savedNote(ctx, "n1").messages));
  });

  it("restores a stored draft into its note and keeps unsent text when the note closes and reopens", () => {
    /** Adversarial where: a draft read from the file is dropped for a note that starts closed, or closing
     *  a thread with Escape empties the field or posts an empty draft. */
    const saved = { notes: [cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])], draft: "the half sentence", draft_note: "n1", status: null, tour: [] };
    const ctx = startLayer({ options: { saved } });
    assert.equal(textareaOf(ctx, "n1").value, "the half sentence");
    kit.key(textareaOf(ctx, "n1"), "Escape");
    assert.equal(expanded(ctx, "n1"), "false");
    assert.deepEqual(ctx.host.of("draft"), [], "closing the thread posts no draft");
    badgeOf(ctx, "n1").click();
    assert.equal(textareaOf(ctx, "n1").value, "the half sentence");
  });

  it("keeps the text of a thread that an overlapping note closed", () => {
    /** Adversarial where: opening a note closes an overlapping one whose typed text is then cleared, so
     *  half a sentence disappears without a word. */
    const ctx = startLayer();
    const a = writeNote(ctx, "c1", AREA.left, "note a");
    kit.type(textareaOf(ctx, a), "unsent words");
    writeNote(ctx, "c1", AREA.right, "note b");
    assert.equal(expanded(ctx, a), "false");
    badgeOf(ctx, a).click();
    assert.equal(textareaOf(ctx, a).value, "unsent words");
  });

  it("changes resolved and deleted only on a human action, whatever the host sends, in any order", () => {
    /** Adversarial where: a replies, tour or move-proposal message carrying flags in an unexpected shape
     *  (strings, numbers, on the message) resolves, reopens or deletes a note. */
    const stored = [
      cliNote("n1", "c1", "Latency budget", [msg("human", "open", 0)]),
      cliNote("n2", "c1", "Latency budget", [msg("human", "resolved", 1)], { resolved: true }),
    ];
    const ctx = startLayer({ options: { saved: { notes: stored, draft: "", status: null, tour: [] } } });
    const hostile = [
      replyTo("n1", [{ ...msg("compass", "x", 10), resolved: true, deleted: true }], { resolved: "true", deleted: 1, state: "resolved", status: "deleted" }),
      replyTo("n2", [msg("compass", "y", 11)], { resolved: false, deleted: false, reopened: true }),
      { id: "n1", resolved: true, deleted: true },
      { id: "n2", resolved: false },
    ];
    for (const order of [hostile, [...hostile].reverse()]) {
      ctx.layer.receive({ type: "replies", notes: order });
      ctx.layer.receive({ type: "tour", steps: [{ note: "n1", text: "x", resolved: true }] });
      ctx.layer.receive({ type: "move-proposal", note: "n2", card_id: "c2", resolved: false });
      ctx.layer.say("n1", "keep it going");
      const out = lastNotes(ctx);
      assert.deepEqual([out[0].resolved, out[0].deleted, out[1].resolved, out[1].deleted], [false, false, true, false]);
    }
    buttonNamed(ctx, /^Reopen$/, ensureOpen(ctx, "n2")).click();
    assert.equal(savedNote(ctx, "n2").resolved, false, "the human reopens");
    ctx.layer.receive({ type: "replies", notes: [replyTo("n2", [msg("compass", "z", 12)], { resolved: true })] });
    assert.equal(savedNote(ctx, "n2").resolved, false);
  });

  it("sends exactly the open notes, each with his message last, after a posted copy of every one of them", () => {
    /** Adversarial where: the send names a resolved, deleted, answered or empty note, leaves out an open
     *  note on another slide, numbers a refused press, or goes out before the host has the notes it
     *  names. */
    const stored = [
      cliNote("open-a", "c1", "Latency budget", [msg("human", "q", 0)]),
      cliNote("open-b", "c3", "Cold start risk", [msg("human", "q", 1), msg("compass", "a", 2), msg("human", "again", 3)]),
      cliNote("answered", "c1", "Latency budget", [msg("human", "q", 4), msg("compass", "a", 5)]),
      cliNote("resolved", "c2", "Rollout plan", [msg("human", "q", 6)], { resolved: true }),
      cliNote("deleted", "c2", "Rollout plan", [msg("human", "q", 7)], { deleted: true }),
      cliNote("empty", "c2", "Rollout plan", []),
    ];
    const ctx = startLayer({ options: { saved: { notes: stored, draft: "", status: null, tour: [] } } });
    const made = writeNote(ctx, "c1", AREA.far, "new note");
    sendButton(ctx).click();
    const sent = ctx.host.of("send");
    assert.equal(sent.length, 1);
    assert.deepEqual([...sent[0].notes].sort(), ["open-a", "open-b", made].sort());
    assert.equal(sent[0].n, 1);
    assert.match(sent[0].at, STAMP_FORMAT);
    const sendAt = ctx.host.log.findIndex((m) => m.type === "send");
    const before = ctx.host.log.slice(0, sendAt).filter((m) => m.type === "notes").pop();
    assert.ok(before, "no notes message before the send");
    for (const id of sent[0].notes) {
      const note = before.notes.find((n) => n.id === id);
      assert.ok(note, `${id} was not in the notes posted before the send`);
      assert.equal(note.messages[note.messages.length - 1].author, "human", id);
      assert.ok(!note.resolved && !note.deleted, id);
    }
    const newest = Math.max(...before.notes.flatMap((n) => n.messages.filter((m) => n.id === made).map((m) => Date.parse(m.at.slice(0, 23) + "Z"))));
    assert.ok(Date.parse(sent[0].at.slice(0, 23) + "Z") >= newest, "the send is stamped before his newest message");
  });

  it("gives a forced press on the switched-off Send button no effect", () => {
    /** Adversarial where: only the disabled attribute guards the press, so an event that reaches the
     *  handler anyway (a screen reader's activate, a script) sends while Compass works. */
    const ctx = startLayer();
    writeNote(ctx, "c1", AREA.first, "words");
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: WORKING_STATUS });
    const button = sendButton(ctx);
    assert.ok(isOff(button));
    button.dispatchEvent({ type: "click", bubbles: true });
    button.dispatchEvent({ type: "click", bubbles: true });
    assert.equal(ctx.host.of("send").length, 1);
  });

  it("numbers sends after the sends of earlier sessions and keeps every number once", () => {
    /** Adversarial where: the counter restarts at one after a reload, so the new send overwrites the
     *  file of an earlier send. */
    const ctx = startLayer({ options: { sends: 4 } });
    const id = writeNote(ctx, "c1", AREA.first, "words");
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: DONE_STATUS });
    ctx.layer.say(id, "more");
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send").map((m) => m.n), [5, 6]);
  });

  it("never reuses the id of a deleted note and never overwrites a note whose id looks odd", () => {
    /** Adversarial where: the next id is derived from the live notes only, so a deleted note's id is
     *  taken again and the two notes merge in the file; ids like n07 or n999999999999 break the counter. */
    const stored = [cliNote("n07", "c1", "Latency budget", [msg("human", "a", 0)]), cliNote("n999999999999", "c1", "Latency budget", [msg("human", "b", 1)], { deleted: true }), cliNote("n3", "c1", "Latency budget", [msg("human", "c", 2)], { deleted: true })];
    const ctx = startLayer({ options: { saved: { notes: stored, draft: "", status: null, tour: [] } } });
    const seen = new Set(["n07", "n999999999999", "n3"]);
    for (let i = 0; i < 4; i++) {
      const id = writeNote(ctx, "c1", AREA.far, `new ${i}`);
      assert.ok(!seen.has(id), `id ${id} was used before`);
      seen.add(id);
      buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, id)).click();
    }
    assert.equal(lastNotes(ctx).length, 7);
  });
});

// ---- stamps ----
describe("layer adversarial: message time stamps", () => {
  it("gives 1,000 messages written in one millisecond strictly increasing stamps in the sortable format", () => {
    /** Adversarial where: a clock that returns the same millisecond gives equal stamps, or a carry out
     *  of the microsecond part breaks the format or the order. */
    const ctx = startLayer({ options: { now: () => T0 } });
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    for (let i = 0; i < 1000; i++) ctx.layer.say(id, `m${i}`);
    const stamps = postedStamps(ctx, id);
    assert.equal(stamps.length, 1000);
    for (let i = 0; i < stamps.length; i++) {
      assert.match(stamps[i], STAMP_FORMAT, `message ${i}`);
      if (i) assert.ok(stamps[i - 1] < stamps[i], `message ${i}: ${stamps[i - 1]} then ${stamps[i]}`);
    }
    assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text), Array.from({ length: 1000 }, (_, i) => `m${i}`));
  });

  it("keeps the order of messages written while the clock goes backward, jumps forward and back, or reads behind a reply", () => {
    /** Adversarial where: a clock set back (a sleeping laptop, a time sync) gives a later message an
     *  earlier stamp, so it sorts above the thread it answers, and the note is not open any more. */
    let ms = T0;
    const steps = [0, -5000, -5000, +86400000, -86400000 * 3, 0, +1];
    let at = 0;
    const ctx = startLayer({ options: { now: () => { ms += steps[at++ % steps.length]; return ms; } } });
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    for (let i = 0; i < 14; i++) {
      ctx.layer.say(id, `m${i}`);
      if (i === 6) ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "reply", 86400 * 40)])] });
    }
    const texts = savedNote(ctx, id).messages.map((m) => m.text);
    const mine = texts.filter((t) => t !== "reply");
    assert.deepEqual(mine, Array.from({ length: 14 }, (_, i) => `m${i}`), "his messages keep the order he wrote them");
    assert.ok(texts.indexOf("reply") < texts.indexOf("m7"), `the reply sits before what he wrote after it: ${texts}`);
    const stamps = postedStamps(ctx, id);
    assert.deepEqual([...stamps].sort(), stamps, "the stamps sort the same as the thread");
    assert.equal(new Set(stamps).size, stamps.length);
  });

  it("stamps a message after the last message of a note read from the file when the new session's clock is behind it", () => {
    /** Adversarial where: the stamp floor starts at zero in each session, so a note whose last message
     *  was stamped by a clock ahead of this one gets a new message sorted before it. */
    const stored = cliNote("n1", "c1", "Latency budget", [msg("human", "q", 100000), msg("compass", "a", 100001)]);
    const ctx = startLayer({ options: { saved: { notes: [stored], draft: "", status: null, tour: [] } } });
    ctx.layer.say("n1", "follow-up");
    assert.deepEqual(savedNote(ctx, "n1").messages.map((m) => m.text), ["q", "a", "follow-up"]);
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send")[0].notes, ["n1"]);
  });
});

// ---- host messages in any order ----
describe("layer adversarial: host messages in any order", () => {
  it("takes the same replies, status and tour any number of times, in any order, without a second copy or a throw", () => {
    /** Adversarial where: a duplicated replies message doubles the thread or raises the unread flag
     *  again after the thread was read, a repeated status restarts the tour, a stray field throws. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    const closed = writeNote(ctx, "c2", AREA.c2text, "other");
    badgeOf(ctx, closed).click();
    const replies = { type: "replies", unknown_field: { a: [1, 2] }, notes: [replyTo(id, [msg("compass", "once", 3600)], { surprise: 1 }), replyTo(closed, [msg("compass", "closed one", 3601)])] };
    const list = [replies, { type: "status", status: { state: "working", text: "x", step: 1, of: 2, extra: 1 }, extra: 1 }, replies, { type: "saved", rev: 1, extra: 1 }, replies, { type: "tour", steps: [], extra: 1 }];
    for (const m of [...list, ...[...list].reverse()]) assert.doesNotThrow(() => ctx.layer.receive(m));
    const shownBy = (noteId) => kit.descendants(ctx.doc.body).filter((e) => e.getAttribute("data-author") === "compass" && e.closest("[data-note-id]").getAttribute("data-note-id") === noteId);
    assert.deepEqual(shownBy(id).map((e) => kit.visibleText(e)), ["Compass once"]);
    assert.equal(badgeOf(ctx, closed).getAttribute("data-unread"), "true");
    badgeOf(ctx, closed).click();
    ctx.layer.receive(replies);
    assert.equal(badgeOf(ctx, closed).getAttribute("data-unread"), null, "a replayed reply is not new");
    assert.deepEqual(shownBy(closed).map((e) => kit.visibleText(e)), ["Compass closed one"]);
  });

  it("takes messages whose fields have the wrong type or are hostile without throwing or changing a note", () => {
    /** Adversarial where: a field of the wrong type (a step as a string, a time as a number, an id that is
     *  an object, a prototype key) reaches code that assumes the shape and throws, ends the layer, or
     *  pollutes every object. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    const before = JSON.stringify(lastNotes(ctx));
    const rows = [
      { type: "replies", notes: [{ id: { toString() { throw new Error("x"); } }, messages: [] }] },
      { type: "replies", notes: [replyTo(id, [{ author: "compass", at: 5, text: "x" }, { author: "compass", at: "", text: "x" }, { author: "compass", at: "2026-01-05T10:00:00", text: null }, { author: ["compass"], at: "x", text: "x" }, null, [], "m"])] },
      { type: "replies", notes: [JSON.parse('{"id":"__proto__","messages":[{"author":"compass","at":"2026-01-05T11:00:00.000000+00:00","text":"p"}]}')] },
      { type: "replies", notes: [JSON.parse(`{"id":"${id}","__proto__":{"resolved":true},"constructor":{"prototype":{"deleted":true}},"messages":[]}`)] },
      { type: "status", status: { state: "working", step: "2", of: "5", text: { a: 1 } } },
      { type: "status", status: { state: "working", step: 9, of: 3, text: "x" } },
      { type: "status", status: { state: "working", step: 1.5, of: 3, text: "x" } },
      { type: "status", status: [] },
      { type: "tour", steps: "abc" }, { type: "tour", steps: [{ note: id, text: 7 }, { note: 7, text: "x" }] },
      { type: "saved", rev: 1.5 }, { type: "saved", rev: Infinity }, { type: "saved", rev: NaN }, { type: "saved", rev: 0 },
      { type: "move-proposal", note: id, card_id: 7 }, { type: "move-proposal", note: id, card_id: { a: 1 } },
      { type: ["replies"] }, { type: "REPLIES" },
    ];
    for (const row of rows) assert.doesNotThrow(() => ctx.layer.receive(row), JSON.stringify(row));
    assert.equal(({}).resolved, undefined, "Object.prototype was polluted");
    assert.equal(({}).deleted, undefined, "Object.prototype was polluted");
    assert.equal(JSON.stringify(savedNote(ctx, id).messages), JSON.stringify(JSON.parse(before).find((n) => n.id === id).messages));
    assert.deepEqual(badges(ctx).map((b) => b.getAttribute("data-note-id")), [id]);
    assert.equal(threadOf(ctx, id).getAttribute("data-save"), "unsaved");
  });

  it("loads a notes file with malformed notes without throwing and keeps the notes that are well formed", () => {
    /** Adversarial where: one bad entry in the file (a null, a note without messages, an anchor that is a
     *  string, a kind that is a number) throws on load so no note of the file shows at all. */
    const good = cliNote("good", "c1", "Latency budget", [msg("human", "fine", 0)]);
    const saved = {
      notes: [null, 5, "x", [], {}, { id: 5 }, { id: "noanchor", messages: null }, { id: "stranchor", anchor: "c1", kind: 7, messages: [msg("human", "m", 1)] }, good, { id: "good", messages: [] }],
      draft: 7, draft_note: { a: 1 }, status: "working", tour: "x",
    };
    let ctx;
    assert.doesNotThrow(() => { ctx = startLayer({ options: { saved } }); });
    const ids = badges(ctx).map((b) => b.getAttribute("data-note-id"));
    assert.ok(ids.includes("good") && ids.includes("noanchor") && ids.includes("stranchor"), ids.join(","));
    assert.equal(ids.filter((i) => i === "good").length, 1);
    ctx.layer.say("good", "still works");
    assert.deepEqual(savedNote(ctx, "good").messages.map((m) => m.text), ["fine", "still works"]);
  });
});

// ---- random sequences ----
describe("layer adversarial: random sequences keep what was written", () => {
  function lcg(seed) { let s = seed >>> 0; return () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; }; }

  for (const seed of [1, 7, 42, 20261217]) {
    it(`never loses a note or message and never lets the host change a flag (seed ${seed})`, () => {
      /** Adversarial where: some order of drawing, saying, resolving, deleting, moving, replies, saved
       *  answers, status lines, tours and slide changes loses a note or a message from the posted list,
       *  repeats a revision, gives two messages one stamp, or lets a host message flip resolved or deleted. */
      const rnd = lcg(seed);
      const pick = (list) => list[Math.floor(rnd() * list.length)];
      let tick = 0;
      const ctx = startLayer({ options: { now: () => T0 + (rnd() < 0.3 ? 0 : (tick += Math.floor(rnd() * 3000) - 800)) } });
      const humanResolved = new Set();
      const humanDeleted = new Set();
      const everSeen = new Map();
      const slideOfNote = new Map();
      let lastRev = 0;
      const areas = [AREA.first, AREA.mid, AREA.far, AREA.left, AREA.right];
      const ids = () => [...everSeen.keys()];
      const liveIds = () => ids().filter((i) => !humanDeleted.has(i));
      const check = (step) => {
        const out = ctx.host.last("notes");
        if (!out) return;
        assert.ok(out.rev >= lastRev, `step ${step}: rev went back`);
        lastRev = out.rev;
        for (const id of ids()) assert.ok(out.notes.some((n) => n.id === id), `step ${step}: note ${id} left the list`);
        for (const n of out.notes) {
          const keys = new Set(n.messages.map((m) => `${m.author}|${m.at}`));
          assert.equal(keys.size, n.messages.length, `step ${step}: ${n.id} has two messages at one time`);
          for (const k of everSeen.get(n.id) || []) assert.ok(keys.has(k), `step ${step}: a message of ${n.id} was lost: ${k}`);
          everSeen.set(n.id, keys);
          assert.equal(n.resolved, humanResolved.has(n.id), `step ${step}: resolved of ${n.id}`);
          assert.equal(n.deleted, humanDeleted.has(n.id), `step ${step}: deleted of ${n.id}`);
          const sorted = [...n.messages].sort((a, b) => (a.at < b.at ? -1 : 1));
          assert.deepEqual(n.messages.map((m) => m.at), sorted.map((m) => m.at), `step ${step}: ${n.id} out of order`);
        }
        assert.deepEqual(badges(ctx).map((b) => b.getAttribute("data-note-id")).sort(), liveIds().sort(), `step ${step}: badges`);
      };
      for (let step = 0; step < 220; step++) {
        const roll = rnd();
        const live = liveIds();
        if (roll < 0.14 || live.length === 0) {
          const cardId = pick(["c1", "c2", "c3"]);
          const id = ctx.layer.draw({ cardId, area: cardId === "c3" ? AREA.c3text : pick(areas), kind: pick(["note", "good", "bad"]) });
          everSeen.set(id, new Set());
          slideOfNote.set(id, cardId === "c3" ? "s2" : "s1");
        } else if (roll < 0.34) ctx.layer.say(pick(live), `text ${step}`);
        else if (roll < 0.40) {
          const id = pick(live);
          ctx.layer.viewSlide(slideOfNote.get(id));
          const t = ensureOpen(ctx, id);
          const b = kit.descendants(t).find((e) => e.localName === "button" && /^(Resolve|Reopen)$/.test(kit.accName(e)));
          const was = humanResolved.has(id);
          b.click();
          if (was) humanResolved.delete(id); else humanResolved.add(id);
        } else if (roll < 0.44) {
          const id = pick(live);
          ctx.layer.viewSlide(slideOfNote.get(id));
          buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, id)).click();
          humanDeleted.add(id);
        } else if (roll < 0.50) { const id = pick(live); ctx.layer.placeMark(id, slideOfNote.get(id) === "s2" ? AREA.c3text : pick(areas)); }
        else if (roll < 0.70) {
          const entries = ids().filter(() => rnd() < 0.5).map((id) => replyTo(id, rnd() < 0.2 ? [] : [msg(pick(["compass", "human"]), `r${step}`, Math.floor(rnd() * 5000))], rnd() < 0.5 ? { resolved: rnd() < 0.5, deleted: rnd() < 0.5 } : {}));
          ctx.layer.receive({ type: "replies", notes: entries });
        } else if (roll < 0.78) ctx.layer.receive({ type: "saved", rev: Math.floor(rnd() * (lastRev + 3)) });
        else if (roll < 0.84) ctx.layer.receive({ type: "status", status: pick([{ state: "working", text: "w", step: 1, of: 3 }, { state: "done", text: "d" }, null]) });
        else if (roll < 0.88) ctx.layer.receive({ type: "tour", steps: ids().slice(0, 3).map((id) => ({ note: id, text: `s ${step}` })) });
        else if (roll < 0.94) ctx.layer.viewSlide(pick(["s1", "s2"]));
        else ctx.layer.refresh();
        check(step);
      }
    });
  }
});

// ---- hostile text and cost ----
describe("layer adversarial: hostile text and large pages", () => {
  const MARKUP_TAGS = ["img", "script", "iframe", "object", "embed", "link", "a", "form", "input", "b", "i", "svg"];
  // Everything the page holds apart from the layer's own style element and the sprite icons.
  function assertInert(ctx, label) {
    for (const e of kit.descendants(ctx.doc.body)) {
      if (e.localName === "svg" || e.localName === "use") continue;
      assert.ok(!MARKUP_TAGS.includes(e.localName), `${label}: a <${e.localName}> element exists`);
      for (const name of e._attrs.keys()) assert.ok(!name.startsWith("on"), `${label}: ${e.localName} has the attribute ${name}`);
    }
    assert.ok(kit.descendants(ctx.doc.body).filter((e) => e.localName === "style").length <= 1, `${label}: more than the layer's own style`);
  }

  it("shows markup in a note, a reply, a card title, a status line and a tour step as text and builds no element from it", () => {
    /** Adversarial where: any of the five places that carry foreign text is written with innerHTML or as
     *  an attribute value that breaks out, so `<img onerror>` or `</script>` runs or the text shows
     *  blank; the card title is the most exposed because it reaches an aria-label and a heading. */
    const page = layerPage();
    cardOf(page, "c1").title = HOSTILE;
    const ctx = startLayer({ page });
    const id = writeNote(ctx, "c1", AREA.first, HOSTILE);
    sendButton(ctx).click();
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", HOSTILE, 3600)])] });
    ctx.layer.receive({ type: "status", status: { state: "working", text: HOSTILE, step: 1, of: 2 } });
    ctx.layer.receive({ type: "tour", steps: [{ note: id, text: HOSTILE }] });
    ctx.layer.receive({ type: "status", status: DONE_STATUS });
    assertInert(ctx, "after the tour started");
    const thread = threadOf(ctx, id) || ensureOpen(ctx, id);
    const text = kit.visibleText(thread);
    assert.ok(text.includes(HOSTILE), "the note and reply texts show whole");
    assert.ok(kit.visibleText(ctx.doc.body).includes("What changed: " + HOSTILE), "the tour step shows whole");
    assert.ok(kit.accName(badgeOf(ctx, id)).includes(HOSTILE.split(/\s+/)[0]), kit.accName(badgeOf(ctx, id)));
    ctx.layer.receive({ type: "status", status: { state: "working", text: HOSTILE, step: null, of: null } });
    assert.ok(kit.visibleText(ctx.doc.body).includes(HOSTILE), "the status line shows whole");
    assertInert(ctx, "after the status line");
  });

  it("writes no content with innerHTML, insertAdjacentHTML, outerHTML, document.write, eval or Function", () => {
    /** Adversarial where: a content path added later uses a markup string; the stand-in DOM throws on
     *  innerHTML, but a page's real one does not, so only the source can show it. */
    const fs = require("node:fs");
    const code = fs.readFileSync(NOTES_PATH, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    assert.doesNotMatch(code, /insertAdjacentHTML|outerHTML|document\.write|\beval\s*\(|new\s+Function|\bFunction\s*\(/);
    for (const use of code.match(/innerHTML\s*=\s*[^;]*/g) || []) assert.match(use, /innerHTML\s*=\s*(""|'')\s*$/, use);
  });

  it("shows a 100 KB note, reply, single word and status line without throwing and names the badge in a bounded length", () => {
    /** Adversarial where: a 100 KB text is processed a second time per refresh, a 100 KB word without a
     *  space becomes the whole accessible name of the badge, or the textarea sizing loops on it. */
    const big = "w".repeat(100 * 1024);
    const spaced = "word ".repeat(20 * 1024);
    const ctx = startLayer();
    const started = Date.now();
    const id = writeNote(ctx, "c1", AREA.first, big);
    ctx.layer.say(id, spaced);
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", big, 3600)])] });
    ctx.layer.receive({ type: "status", status: { state: "working", text: big, step: 1, of: 2 } });
    ctx.layer.refresh();
    assert.ok(Date.now() - started < 1500, `${Date.now() - started} ms`);
    assert.equal(savedNote(ctx, id).messages[0].text.length, big.length);
    assert.ok(kit.accName(badgeOf(ctx, id)).length < 400, `the badge name is ${kit.accName(badgeOf(ctx, id)).length} characters long`);
    assert.ok(kit.accName(threadOf(ctx, id)).length < 400, "the thread name is bounded");
  });

  it("takes a note id and a stored text full of selector and markup characters", () => {
    /** Adversarial where: an id from the file is put into a selector or an attribute string unescaped, so
     *  a quote or a bracket breaks the lookup of that note and the note cannot be opened or deleted. */
    const weird = ['a"b', "a'b", "a]b", "a b", "<x>", "a\\b", "__proto__", "constructor"];
    const stored = weird.map((id, i) => cliNote(id, "c1", "Latency budget", [msg("human", `t${i}`, i)]));
    let ctx;
    assert.doesNotThrow(() => { ctx = startLayer({ options: { saved: { notes: stored, draft: "", status: null, tour: [] } } }); });
    for (const id of weird) {
      const b = badges(ctx).find((e) => e.getAttribute("data-note-id") === id);
      assert.ok(b, `no badge for ${id}`);
      b.click();
      assert.ok(openThreads(ctx).some((e) => e.getAttribute("data-note-id") === id), `${id} did not open`);
    }
    ctx.layer.say("__proto__", "x");
    assert.deepEqual(lastNotes(ctx).map((n) => n.id).sort(), [...weird].sort());
    assert.equal(({}).t0, undefined);
  });

  it("mounts 300 notes on one slide and refreshes, changes slide and opens a note in well under a second", () => {
    /** Adversarial where: placing, naming or showing a note walks every other note, so cost grows with
     *  the square of the notes and a review with a few hundred marks stalls the page. */
    const stored = Array.from({ length: 300 }, (_, i) => cliNote(`n${i + 1}`, "c1", "Latency budget", [msg("human", `note number ${i} about the budget`, i)]));
    const t0 = Date.now();
    const ctx = startLayer({ options: { saved: { notes: stored, draft: "", status: null, tour: [] } } });
    const mounted = Date.now() - t0;
    const t1 = Date.now();
    ctx.layer.refresh();
    ctx.layer.viewSlide("s2");
    ctx.layer.viewSlide("s1");
    const refreshed = Date.now() - t1;
    const t2 = Date.now();
    badgeOf(ctx, "n150").click();
    ctx.layer.say("n150", "one more");
    const touched = Date.now() - t2;
    assert.equal(badges(ctx).length, 300);
    assert.ok(mounted < 500, `mount took ${mounted} ms`);
    assert.ok(refreshed < 500, `a refresh and two slide changes took ${refreshed} ms`);
    assert.ok(touched < 500, `opening and writing took ${touched} ms`);
  });

  it("draws 300 notes one after another, each new note costing at most in proportion to the notes already drawn", () => {
    /** Adversarial where: each new note re-posts, re-places and renames every earlier note in a way that
     *  grows faster than the number of notes.
     *  The check compares two costs measured in the same run, so a slow or loaded machine slows both:
     *  a batch of draws onto a layer that holds 30 notes, and the same batch onto a layer that holds 300.
     *  A draw that does work in proportion to the notes it holds costs about 10 times more at 300 notes;
     *  a draw that grows with the square of the notes costs about 100 times more. The limit of 30 times,
     *  plus a small constant for timer and collector noise, sits between the two. Each cost is the
     *  fastest of three batches, so one pause of the collector does not decide the result. */
    const started = Date.now();
    const fill = (n) => {
      const ctx = startLayer();
      for (let i = 0; i < n; i++) writeNote(ctx, "c1", i % 2 ? AREA.first : AREA.far, `note ${i}`);
      return ctx;
    };
    const batch = (ctx) => {
      const t = process.hrtime.bigint();
      for (let i = 0; i < 5; i++) writeNote(ctx, "c1", AREA.first, `extra ${i}`);
      return Number(process.hrtime.bigint() - t) / 1e6;
    };
    batch(fill(30));
    const small = Math.min(batch(fill(30)), batch(fill(30)), batch(fill(30)));
    const ctx = fill(300);
    assert.equal(badges(ctx).length, 300);
    const large = Math.min(batch(ctx), batch(ctx), batch(ctx));
    assert.equal(badges(ctx).length, 315);
    assert.ok(large <= 30 * small + 50, `5 draws took ${large.toFixed(1)} ms at 300 notes and ${small.toFixed(1)} ms at 30 notes`);
    assert.ok(Date.now() - started < 15000, `the whole check took ${Date.now() - started} ms`);
  });
});

// ---- mounting more than once ----
describe("layer adversarial: mounting again", () => {
  const saved = () => ({ notes: [cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)]), cliNote("n2", "c1", "Latency budget", [msg("human", "more", 1)])], draft: "", status: null, tour: [] });

  it("leaves one layer, one badge per note and one Send button when it is mounted twice on the same root", () => {
    /** Adversarial where: a second mount (a view panel drawn again, a page that injects the script twice)
     *  adds a second layer on the first, so every note has two badges and two Send buttons that each post
     *  to the host. */
    const ctx = startLayer({ options: { saved: saved() } });
    const options = { doc: ctx.doc, root: ctx.root, host: ctx.host, now: ctx.clock.now, slide: "s1", measure: () => ctx.page, goTo() {}, saved: saved() };
    notes().mount(options);
    assert.equal(kit.descendants(ctx.root).filter((e) => e.getAttribute("class") === "cn-layer").length, 1, "layers in the root");
    assert.equal(badges(ctx).filter((b) => b.getAttribute("data-note-id") === "n1").length, 1, "badges of n1");
    assert.equal(kit.descendants(ctx.doc.body).filter((e) => e.localName === "button" && /^Send to Compass/.test(kit.accName(e))).length, 1, "Send buttons");
  });

  it("works again, with one badge per note and one Send button, when the root was emptied and mounted again", () => {
    /** Adversarial where: removing the layer's element leaves the first layer's state or listeners wired
     *  to the root, so the second mount shows nothing, duplicates a badge or sends twice. */
    const ctx = startLayer({ options: { saved: saved() } });
    ctx.root.replaceChildren();
    const host = kit.makeHost();
    const layer = notes().mount({ doc: ctx.doc, root: ctx.root, host, now: ctx.clock.now, slide: "s1", measure: () => ctx.page, goTo() {}, saved: saved() });
    assert.deepEqual(badges(ctx).map((b) => b.getAttribute("data-note-id")).sort(), ["n1", "n2"]);
    layer.say("n1", "again");
    const send = kit.descendants(ctx.doc.body).filter((e) => e.localName === "button" && /^Send to Compass/.test(kit.accName(e)));
    assert.equal(send.length, 1);
    send[0].click();
    assert.equal(host.of("send").length, 1);
    assert.equal(ctx.host.of("send").length, 0, "the first layer posted nothing");
  });

  it("starts two layers on two roots without one touching the other", () => {
    /** Adversarial where: the layer keeps state or the stamp floor in a module variable, so a second page
     *  shares notes, ids or stamps with the first. */
    const a = startLayer();
    const b = startLayer({ options: { now: () => T0 } });
    const ida = writeNote(a, "c1", AREA.first, "in a");
    const idb = writeNote(b, "c1", AREA.first, "in b");
    assert.equal(ida, idb, "ids restart in each page");
    assert.equal(savedNote(b, idb).messages[0].at, isoMicro(T0), "the second page's clock is its own");
    assert.deepEqual(lastNotes(a).map((n) => n.messages[0].text), ["in a"]);
  });
});

// ---- the tour ----
describe("layer adversarial: the tour", () => {
  const TOUR_NOTES = () => [
    cliNote("n1", "c1", "Latency budget", [msg("human", "one", 0)]),
    cliNote("n2", "c1", "Latency budget", [msg("human", "two", 1)]),
    cliNote("n3", "c3", "Cold start risk", [msg("human", "three", 2)]),
  ];
  const stepsFor = (ids) => ids.map((note, i) => ({ note, text: `Change ${i + 1}.` }));
  const label = (ctx) => (pageText(ctx).match(/step (\d+) of (\d+)/i) || []).slice(1).join("/") || null;
  function runTour(steps, notesList = TOUR_NOTES(), extra = {}) {
    const ctx = startLayer({ options: { saved: { notes: notesList, draft: "", status: null, tour: [] }, ...extra } });
    // The notes are open in the file, so the human presses Send as the first thing.
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: WORKING_STATUS });
    ctx.layer.receive({ type: "tour", steps });
    ctx.layer.receive({ type: "status", status: DONE_STATUS });
    return ctx;
  }

  it("counts only the steps that name a note on the page, and starts on the first of them", () => {
    /** Adversarial where: unknown and repeated step ids stay in the count, so the tour says step 1 of 5
     *  and shows nothing, or the first step of the tour is an empty one. */
    const ctx = runTour(stepsFor(["ghost", "n2", "ghost2", "n3", "n2"]));
    assert.equal(label(ctx), "1/3");
    assert.ok(kit.visibleText(threadOf(ctx, "n2")).includes("Change 2."));
  });

  it("skips a step whose note he deleted during the tour, with the count and the callout still agreeing", () => {
    /** Adversarial where: a note deleted after the tour started stays a step with nothing in it, so Next
     *  lands on an empty step ("step 2 of 3" and no change shown) or the tour ends early. */
    const ctx = runTour(stepsFor(["n1", "n2", "n3"]));
    assert.equal(label(ctx), "1/3");
    buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, "n2")).click();
    assert.ok(hasButton(ctx, /^Next$/), "the tour ended when a later step's note was deleted");
    buttonNamed(ctx, /^Next$/).click();
    const shown = openThreads(ctx).find((t) => /What changed/.test(kit.visibleText(t)));
    assert.ok(shown, `no step is showing a change: ${label(ctx)}`);
    assert.equal(shown.getAttribute("data-note-id"), "n3", "the deleted note's step was skipped");
  });

  it("leaves Back off at step 1 and Next off at the last step, whatever presses them", () => {
    /** Adversarial where: Back at step 1 wraps or goes to step 0, Next at the last step goes past the
     *  end, or a forced event on the hidden or switched-off button moves the tour out of range. */
    const ctx = runTour(stepsFor(["n1", "n2"]));
    const back = buttonNamed(ctx, /^Back$/);
    assert.ok(isOff(back));
    back.dispatchEvent({ type: "click", bubbles: true });
    assert.equal(label(ctx), "1/2");
    buttonNamed(ctx, /^Next$/).click();
    assert.equal(label(ctx), "2/2");
    assert.ok(!hasButton(ctx, /^Next$/), "Next is still offered at the last step");
    const nextEl = kit.descendants(ctx.doc.body).find((e) => e.localName === "button" && e.textContent === "Next");
    nextEl.dispatchEvent({ type: "click", bubbles: true });
    assert.equal(label(ctx), "2/2");
    buttonNamed(ctx, /^End tour$/).click();
    assert.equal(label(ctx), null);
  });

  it("offers only Done on a tour of one step and shows it", () => {
    /** Adversarial where: a tour of one step offers a Next that goes nowhere or a Back that wraps. */
    const ctx = runTour(stepsFor(["n3"]));
    assert.equal(label(ctx), "1/1");
    assert.ok(!hasButton(ctx, /^Next$/));
    assert.ok(isOff(buttonNamed(ctx, /^Back$/)));
    assert.equal(ctx.currentSlide, "s2");
    buttonNamed(ctx, /^End tour$/).click();
    assert.equal(label(ctx), null);
  });

  it("never starts for a round whose steps all name notes that are gone, and starts later for a good tour", () => {
    /** Adversarial where: a tour of nothing marks the round seen, so the real tour of the same round is
     *  swallowed, or it throws on an empty list. */
    const ctx = startLayer({ options: { saved: { notes: TOUR_NOTES(), draft: "", status: null, tour: [] } } });
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: WORKING_STATUS });
    ctx.layer.receive({ type: "tour", steps: stepsFor(["ghost"]) });
    assert.doesNotThrow(() => ctx.layer.receive({ type: "status", status: DONE_STATUS }));
    assert.equal(label(ctx), null);
    assert.deepEqual(ctx.host.of("tour").filter((m) => m.seen), [], "an empty tour was marked seen");
    ctx.layer.receive({ type: "tour", steps: stepsFor(["n1"]) });
    assert.equal(label(ctx), "1/1");
  });

  it("starts the tour once per round and marks the round seen once, whatever the host repeats", () => {
    /** Adversarial where: each repeated done, tour or input event posts the seen message again or
     *  restarts the tour at step 1 while the human is on step 2. */
    const ctx = runTour(stepsFor(["n1", "n2", "n3"]));
    buttonNamed(ctx, /^Next$/).click();
    for (let i = 0; i < 3; i++) {
      ctx.layer.receive({ type: "status", status: DONE_STATUS });
      ctx.layer.receive({ type: "tour", steps: stepsFor(["n1", "n2", "n3"]) });
    }
    assert.equal(label(ctx), "2/3");
    assert.deepEqual(ctx.host.of("tour").filter((m) => m.seen).map((m) => m.round), [1]);
  });

  it("starts after the typing ends by writing, by clearing the field or by deleting the note, and never over text", () => {
    /** Adversarial where: the tour is checked only when the status changes, so clearing the field by hand
     *  never lets it start, or it starts while a field still holds text. */
    const rows = [
      { name: "write the message", end: (ctx) => ctx.layer.say("n1", "typed") },
      { name: "clear the field", end: (ctx) => kit.type(textareaOf(ctx, "n1"), "") },
      { name: "delete the note", end: (ctx) => buttonNamed(ctx, /^Delete note$/, threadOf(ctx, "n1")).click() },
    ];
    for (const row of rows) {
      const ctx = startLayer({ options: { saved: { notes: TOUR_NOTES(), draft: "", status: null, tour: [] } } });
      sendButton(ctx).click();
      ensureOpen(ctx, "n1");
      kit.type(textareaOf(ctx, "n1"), "half a thought");
      ctx.layer.receive({ type: "status", status: WORKING_STATUS });
      ctx.layer.receive({ type: "tour", steps: stepsFor(["n2", "n3"]) });
      ctx.layer.receive({ type: "status", status: DONE_STATUS });
      assert.equal(label(ctx), null, `${row.name}: over text`);
      row.end(ctx);
      assert.equal(label(ctx), "1/2", row.name);
    }
  });

  it("starts the next round's tour even when the last round's was never closed with Done", () => {
    /** Adversarial where: an open tour blocks the next round's, or Send leaves the old callouts on the
     *  notes. */
    const ctx = runTour(stepsFor(["n1", "n2"]));
    assert.equal(label(ctx), "1/2");
    ctx.layer.say("n3", "another thought");
    ctx.layer.receive({ type: "status", status: DONE_STATUS });
    sendButton(ctx).click();
    assert.equal(label(ctx), null, "pressing Send closes the old tour");
    assert.ok(!/What changed/.test(pageText(ctx)), "an old callout stays");
    ctx.layer.receive({ type: "status", status: WORKING_STATUS });
    ctx.layer.receive({ type: "tour", steps: stepsFor(["n3"]) });
    ctx.layer.receive({ type: "status", status: DONE_STATUS });
    assert.equal(label(ctx), "1/1");
    assert.deepEqual(ctx.host.of("tour").filter((m) => m.seen).map((m) => m.round), [1, 2]);
  });
});

// ---- pointer gestures ----
describe("layer adversarial: pointer gestures", () => {
  function inMode(ctx, name) { buttonNamed(ctx, new RegExp(`^${name}$`)).click(); }

  it("draws a mark by dragging in each mode, whichever corner the drag starts from, and leaves the mode", () => {
    /** Adversarial where: a drag toward the top left gives a negative width and no note, the mode keeps
     *  its kind after the mark is drawn so the next drag makes another, or the kind is not the mode's. */
    for (const [mode, kind] of [["Note", "note"], ["Good", "good"], ["Bad", "bad"]]) {
      for (const [from, to] of [[{ x: 50, y: 30 }, { x: 200, y: 70 }], [{ x: 200, y: 70 }, { x: 50, y: 30 }], [{ x: 200, y: 30 }, { x: 50, y: 70 }]]) {
        const ctx = startLayer();
        inMode(ctx, mode);
        gesture(surfaceOf(ctx), from, to);
        const made = badges(ctx);
        assert.equal(made.length, 1, `${mode} ${JSON.stringify(from)}`);
        assert.equal(made[0].getAttribute("data-kind"), kind);
        const box = ctx.layer.markBox(made[0].getAttribute("data-note-id"));
        assert.ok(box && box.w > 0 && box.h > 0, JSON.stringify(box));
        gesture(surfaceOf(ctx), { x: 300, y: 100 }, { x: 400, y: 150 });
        assert.equal(badges(ctx).length, 1, "a second drag after the mode ended drew another mark");
        assert.equal(ctx.host.of("notes").length, 1);
      }
    }
  });

  it("draws nothing for a drag that is a click, for another mouse button, or with no mode chosen", () => {
    /** Adversarial where: a click leaves a 0 by 0 mark, a right-button drag draws, or a drag draws before
     *  any of Note, Good or Bad was chosen. */
    const ctx = startLayer();
    gesture(surfaceOf(ctx), { x: 50, y: 30 }, { x: 200, y: 70 });
    assert.equal(badges(ctx).length, 0, "no mode");
    inMode(ctx, "Note");
    gesture(surfaceOf(ctx), { x: 50, y: 30 }, { x: 52, y: 31 });
    assert.equal(badges(ctx).length, 0, "a click");
    gesture(surfaceOf(ctx), { x: 50, y: 30 }, { x: 200, y: 70 }, { button: 2 });
    assert.equal(badges(ctx).length, 0, "the right button");
    assert.equal(kit.descendants(ctx.root).filter((e) => e.getAttribute("class") === "cn-rubber").length, 0, "a rubber band stays on the page");
  });

  it("puts a drag across two cards on the card it covers most and a drag over another slide's card on none", () => {
    /** Adversarial where: the first card in the list wins, a card of a slide that is not in view takes
     *  the mark, or a drag over empty space is given to the nearest card. */
    const ctx = startLayer();
    inMode(ctx, "Note");
    gesture(surfaceOf(ctx), { x: 20, y: 350 }, { x: 300, y: 600 });
    assert.equal(savedNote(ctx, badges(ctx)[0].getAttribute("data-note-id")).anchor.card_id, "c2");
    const count = badges(ctx).length;
    inMode(ctx, "Note");
    gesture(surfaceOf(ctx), { x: 20, y: 950 }, { x: 300, y: 1100 });
    assert.equal(badges(ctx).length, count, "a card of slide two took a mark made on slide one");
    inMode(ctx, "Note");
    gesture(surfaceOf(ctx), { x: 900, y: 10 }, { x: 960, y: 60 });
    assert.equal(badges(ctx).length, count, "empty space took a mark");
  });

  it("makes no mark when the browser cancels the drag", () => {
    /** Adversarial where: a cancelled pointer (a touch taken over by scrolling, a lost capture) is ended
     *  like a release, so a mark appears under a gesture the human did not finish. */
    const ctx = startLayer();
    inMode(ctx, "Note");
    gesture(surfaceOf(ctx), { x: 50, y: 30 }, { x: 200, y: 70 }, { end: "pointercancel" });
    assert.equal(badges(ctx).length, 0);
    assert.equal(ctx.host.of("notes").length, 0);
    assert.equal(kit.descendants(ctx.root).filter((e) => e.getAttribute("class") === "cn-rubber").length, 0, "the rubber band stays");
  });

  it("makes no move when the browser cancels a drag of a badge or its grip", () => {
    /** Adversarial where: a cancelled move or resize is committed at the cancel position, so the saved
     *  anchor changes under a gesture the human did not finish. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    const before = JSON.stringify(savedNote(ctx, id).anchor);
    const posts = ctx.host.of("notes").length;
    gesture(badgeOf(ctx, id), { x: 100, y: 30 }, { x: 160, y: 90 }, { end: "pointercancel" });
    gesture(gripOf(ctx, id), { x: 100, y: 30 }, { x: 160, y: 90 }, { end: "pointercancel" });
    assert.equal(JSON.stringify(savedNote(ctx, id).anchor), before);
    assert.equal(ctx.host.of("notes").length, posts);
  });

  it("moves a mark by dragging its badge and resizes it by its grip, one saved change each, and opens on a click that did not travel", () => {
    /** Adversarial where: a drag also toggles the thread, a click that moved a pixel counts as a drag, a
     *  resize shrinks a mark below a size it can be grabbed by, or one gesture saves more than once. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    const start = ctx.layer.markBox(id);
    const posts = ctx.host.of("notes").length;
    badgeOf(ctx, id).click();
    assert.equal(expanded(ctx, id), "false");
    gesture(badgeOf(ctx, id), { x: 100, y: 30 }, { x: 101, y: 31 });
    badgeOf(ctx, id).click();
    assert.equal(ctx.host.of("notes").length, posts, "a press that did not travel saved a change");
    assert.equal(expanded(ctx, id), "true");
    gesture(badgeOf(ctx, id), { x: 100, y: 30 }, { x: 260, y: 130 });
    assert.equal(ctx.host.of("notes").length, posts + 1);
    const moved = ctx.layer.markBox(id);
    assert.ok(Math.abs(moved.x - (start.x + 160)) < 2 && Math.abs(moved.y - (start.y + 100)) < 2 && Math.abs(moved.w - start.w) < 2, JSON.stringify([start, moved]));
    badgeOf(ctx, id).click();
    assert.equal(expanded(ctx, id), "true", "the click that ends a drag was taken as a toggle");
    gesture(gripOf(ctx, id), { x: 0, y: 0 }, { x: -5000, y: -5000 });
    const shrunk = ctx.layer.markBox(id);
    assert.ok(shrunk.w >= 6 && shrunk.h >= 6, JSON.stringify(shrunk));
  });

  it("opens a note with the next click on its badge after the mark was resized by its grip", () => {
    /** Adversarial where: a resize leaves the next real click on the badge (a key press on it, a tap)
     *  swallowed as the click that ended the drag, so the first press on the badge does nothing. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    badgeOf(ctx, id).click();
    assert.equal(expanded(ctx, id), "false");
    gesture(gripOf(ctx, id), { x: 100, y: 30 }, { x: 160, y: 60 });
    badgeOf(ctx, id).click();
    assert.equal(expanded(ctx, id), "true", "the first click after a resize did nothing");
  });
});

// ---- keyboard and names ----
describe("layer adversarial: keyboard and names", () => {
  it("keeps Escape and the arrow keys in a text field from leaving it or changing the text, and closes only on Escape", () => {
    /** Adversarial where: an arrow key typed in the field moves focus to another badge (so the caret
     *  cannot move), preventDefault stops the caret, or Escape empties the field. */
    const ctx = startLayer();
    const a = writeNote(ctx, "c1", AREA.first, "one");
    writeNote(ctx, "c1", AREA.far, "two");
    ensureOpen(ctx, a);
    const field = textareaOf(ctx, a);
    kit.type(field, "line one\nline two");
    for (const key of ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "Tab", "Enter"]) {
      const accepted = kit.key(field, key);
      assert.ok(accepted, `${key} was cancelled in the field`);
      assert.equal(ctx.doc.activeElement, field, `${key} moved the focus`);
      assert.equal(field.value, "line one\nline two");
      assert.equal(expanded(ctx, a), "true", `${key} closed the thread`);
    }
    kit.key(field, "Escape");
    assert.equal(expanded(ctx, a), "false");
    assert.equal(field.value, "line one\nline two", "Escape emptied the field");
    assert.equal(ctx.doc.activeElement, badgeOf(ctx, a));
  });

  it("writes the message only on Ctrl+Enter or Meta+Enter with text, and keeps an empty or blank field unwritten", () => {
    /** Adversarial where: plain Enter submits half a line, Shift+Enter submits, or a blank field makes an
     *  empty message that Send then hands to Compass. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    const field = textareaOf(ctx, id);
    kit.type(field, "a line");
    for (const ev of [{ key: "Enter" }, { key: "Enter", shiftKey: true }, { key: "Enter", altKey: true }]) {
      field.dispatchEvent({ type: "keydown", bubbles: true, ...ev });
    }
    assert.equal(savedNote(ctx, id).messages.length, 0);
    for (const blank of ["", "   ", "\n\n"]) {
      kit.type(field, blank);
      field.dispatchEvent({ type: "keydown", bubbles: true, key: "Enter", ctrlKey: true });
    }
    assert.equal(savedNote(ctx, id).messages.length, 0, "a blank message was written");
    kit.type(field, "the message");
    field.dispatchEvent({ type: "keydown", bubbles: true, key: "Enter", metaKey: true });
    assert.deepEqual(savedNote(ctx, id).messages.map((m) => m.text), ["the message"]);
    assert.equal(field.value, "");
  });

  it("renumbers every badge and thread name and keeps aria-expanded true to its thread after a delete in the middle", () => {
    /** Adversarial where: names are fixed when a note is made, so after a delete two notes are both
     *  "Note 2" or the count has a hole, or aria-expanded stays from before the renumbering. */
    const ctx = startLayer();
    const ids = [writeNote(ctx, "c1", AREA.first, "alpha one"), writeNote(ctx, "c1", AREA.mid, "beta two"), writeNote(ctx, "c1", AREA.far, "gamma three")];
    buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, ids[1])).click();
    const names = ids.filter((id) => id !== ids[1]).map((id) => kit.accName(badgeOf(ctx, id)));
    assert.match(names[0], /^Note 1 on Latency budget: alpha one/);
    assert.match(names[1], /^Note 2 on Latency budget: gamma three/);
    for (const b of badges(ctx)) assert.equal(b.getAttribute("aria-expanded") === "true", threadOf(ctx, b.getAttribute("data-note-id")) !== null);
    ensureOpen(ctx, ids[2]);
    assert.match(kit.accName(threadOf(ctx, ids[2])), /Note 2 on Latency budget/);
    assert.match(kit.visibleText(threadOf(ctx, ids[2])), /Note 2 on/);
    assert.equal(badges(ctx).length, 2);
  });

  it("names a resolved note and a note whose content is gone, and keeps every badge reachable by Tab", () => {
    /** Adversarial where: a resolved or removed note is a badge a screen reader reads as the same as an
     *  open one, or sits in a hidden container that Tab skips. */
    const ctx = startLayer();
    const a = writeNote(ctx, "c1", AREA.first, "settle this");
    const b = writeNote(ctx, "c1", AREA.far, "this card goes");
    buttonNamed(ctx, /^Resolve$/, ensureOpen(ctx, a)).click();
    ctx.page.slides[0].cards = ctx.page.slides[0].cards.filter((c) => c.id !== "c1");
    ctx.layer.refresh();
    assert.match(kit.accName(badgeOf(ctx, a)), /resolved/i);
    assert.match(kit.accName(badgeOf(ctx, b)), /removed/i);
    for (const id of [a, b]) {
      const badge = badgeOf(ctx, id);
      assert.ok(!kit.isHidden(badge), `${id} is hidden`);
      badge.focus();
      assert.equal(ctx.doc.activeElement, badge, `${id} cannot take focus`);
      assert.equal(badge.tabIndex, 0, `${id} is out of the tab order`);
    }
  });

  it("moves with the arrow keys over the notes that are shown only, and does not stop on a hidden or deleted one", () => {
    /** Adversarial where: an arrow key goes to a badge on another slide or one that was deleted, so the
     *  focus lands on an element nobody can see. */
    const ctx = startLayer();
    const first = writeNote(ctx, "c1", AREA.first, "one");
    const mid = writeNote(ctx, "c1", AREA.mid, "two");
    ctx.layer.viewSlide("s2");
    writeNote(ctx, "c3", AREA.c3text, "other slide");
    ctx.layer.viewSlide("s1");
    const last = writeNote(ctx, "c1", AREA.far, "three");
    buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, mid)).click();
    badgeOf(ctx, first).focus();
    kit.key(ctx.doc.activeElement, "ArrowRight");
    assert.equal(ctx.doc.activeElement, badgeOf(ctx, last));
    kit.key(ctx.doc.activeElement, "ArrowRight");
    assert.equal(ctx.doc.activeElement, badgeOf(ctx, last), "an arrow past the last shown badge moved the focus");
    assert.ok(!kit.isHidden(ctx.doc.activeElement));
  });

  it("gives every control a name a screen reader can read", () => {
    /** Adversarial where: an icon-only or empty button, a field with no label or a toolbar with no name
     *  is added to the layer. */
    const ctx = startLayer({ options: { icons: ICONS } });
    addSprite(ctx);
    const id = writeNote(ctx, "c1", AREA.first, "words");
    ensureOpen(ctx, id);
    for (const e of kit.descendants(ctx.root)) {
      if (e.localName === "button" || e.localName === "textarea") assert.ok(kit.accName(e).trim().length > 0, `an unnamed ${e.localName}: ${e.getAttribute("class")}`);
      if (["toolbar", "region", "comment"].includes(e.getAttribute("role"))) assert.ok(kit.accName(e).trim().length > 0, `an unnamed ${e.getAttribute("role")}`);
    }
  });
});

// ---- icons ----
describe("layer adversarial: icons", () => {
  it("shows the word and throws for a map that is partial, empty, mistyped or names a symbol the sprite lacks", () => {
    /** Adversarial where: a value that is not a string, an id with quote or space characters, an array
     *  map or a map naming a symbol that is not in the sprite throws, draws a broken reference with no
     *  label, or takes the label away. */
    const maps = [
      null, undefined, [], "ic", 7, {}, { note: 5, good: null, bad: {}, resolved: [] }, { note: "", good: " " },
      { note: 'a"b c', good: "x y", bad: "#already", resolved: "</use>" }, { note: "ic-missing", good: "ic-missing", bad: "ic-missing", resolved: "ic-missing" },
      Object.assign(Object.create({ note: "inherited" }), {}),
    ];
    for (const icons of maps) {
      let ctx;
      assert.doesNotThrow(() => { ctx = startLayer({ options: { icons } }); }, JSON.stringify(icons));
      addSprite(ctx, ["unrelated"]);
      const n = writeNote(ctx, "c1", AREA.first, "n", "note");
      const g = writeNote(ctx, "c1", AREA.far, "g", "good");
      const bd = writeNote(ctx, "c2", AREA.c2text, "b", "bad");
      buttonNamed(ctx, /^Resolve$/, ensureOpen(ctx, n)).click();
      for (const [id, word] of [[n, "Resolved"], [g, "Good"], [bd, "Bad"]]) {
        assert.ok(kit.visibleText(badgeOf(ctx, id)).includes(word), `${JSON.stringify(icons)}: ${word}`);
        assert.ok(kit.accName(badgeOf(ctx, id)).length > 0);
      }
      for (const use of kit.descendants(ctx.doc.body).filter((e) => e.localName === "use")) assert.doesNotMatch(kit.useId(use), /undefined|null|^$/, JSON.stringify(icons));
      for (const mode of ["Note", "Good", "Bad"]) assert.ok(kit.visibleText(buttonNamed(ctx, new RegExp(`^${mode}$`))).includes(mode));
    }
  });
});

// ---- move proposals ----
describe("layer adversarial: move proposals", () => {
  const propose = (ctx, id, cardId) => ctx.layer.receive({ type: "replies", notes: [replyTo(id, [], { proposal: { card_id: cardId, at: isoMicro(T0 + 1300000) } })] });
  const offers = (ctx, id) => hasButton(ctx, /accept/i, threadOf(ctx, id) || ensureOpen(ctx, id));

  it("does not offer a proposal again after it was accepted or declined, however often the host repeats it", () => {
    /** Adversarial where: the host's copy of the file still holds the proposal until it reads the new
     *  one, so a replayed replies message brings back a question the human already answered. */
    for (const [answer, slide] of [[/accept/i, "s2"], [/keep here/i, "s1"]]) {
      const ctx = startLayer();
      const id = writeNote(ctx, "c1", AREA.first, "words");
      propose(ctx, id, "c3");
      assert.ok(offers(ctx, id), "the proposal is offered");
      buttonNamed(ctx, answer, ensureOpen(ctx, id)).click();
      for (let i = 0; i < 3; i++) {
        propose(ctx, id, "c3");
        ctx.layer.receive({ type: "move-proposal", note: id, card_id: "c3" });
      }
      ctx.layer.viewSlide(slide);
      assert.ok(!offers(ctx, id), `${answer} was offered again`);
      assert.equal(savedNote(ctx, id).proposal ?? null, null, "the answered proposal is still in the posted file");
    }
  });

  it("keeps a declined note where it was and tells the host nothing about a move", () => {
    /** Adversarial where: declining moves the anchor, or posts a move-accepted message the host would
     *  act on. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    const before = clone(savedNote(ctx, id).anchor);
    propose(ctx, id, "c3");
    buttonNamed(ctx, /keep here/i, ensureOpen(ctx, id)).click();
    assert.deepEqual(savedNote(ctx, id).anchor, before);
    assert.deepEqual(ctx.host.of("move-accepted"), []);
  });

  it("accepts a proposal once when the button is pressed twice and does nothing when the card has gone", () => {
    /** Adversarial where: a second press posts a second move-accepted message, or accepting a move to a
     *  card that was removed from the page points the anchor at nothing. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    propose(ctx, id, "c3");
    const accept = buttonNamed(ctx, /accept/i, ensureOpen(ctx, id));
    accept.dispatchEvent({ type: "click", bubbles: true });
    accept.dispatchEvent({ type: "click", bubbles: true });
    assert.equal(ctx.host.of("move-accepted").length, 1);
    const gone = startLayer();
    const other = writeNote(gone, "c1", AREA.first, "words");
    propose(gone, other, "c3");
    const press = buttonNamed(gone, /accept/i, ensureOpen(gone, other));
    gone.page.slides[1].cards = [];
    gone.layer.refresh();
    press.dispatchEvent({ type: "click", bubbles: true });
    assert.deepEqual(gone.host.of("move-accepted"), []);
    assert.equal(savedNote(gone, other).anchor.card_id, "c1");
  });

  it("shows no offer and throws nothing for a proposal naming a card the page lacks or a note that is deleted", () => {
    /** Adversarial where: a proposal for an unknown card shows a button that cannot work, or a proposal
     *  for a deleted note brings the note back or is written into the file. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "words");
    const dead = writeNote(ctx, "c1", AREA.far, "to delete");
    buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, dead)).click();
    assert.doesNotThrow(() => propose(ctx, id, "no-such-card"));
    assert.doesNotThrow(() => propose(ctx, dead, "c3"));
    assert.doesNotThrow(() => ctx.layer.receive({ type: "move-proposal", note: dead, card_id: "c3" }));
    assert.ok(!offers(ctx, id), "an offer for a card that does not exist");
    ctx.layer.say(id, "go on");
    assert.equal(lastNotes(ctx).find((n) => n.id === dead).proposal ?? null, null);
    assert.ok(!badges(ctx).some((b) => b.getAttribute("data-note-id") === dead));
  });
});

// ======================================================================
// boot(host): the one page script for every host
//
// `boot(host)` measures the page it runs in, mounts the layer on it and wires
// it to the page's slide navigation and to `host`, `{ post(message),
// listen(handler) }`. `post` takes what the layer sends; `listen` takes a
// function that is called with each message object the host has for the layer.
// The page is the stand-in of page_standin.js built from the fixture deck
// page; `fixtures/deck-page.measure.json` holds what the frame script of the
// Obsidian add-on measured on that page before the script moved here.
// ======================================================================

const fsBoot = require("node:fs");
const { installPage } = require("./page_standin.js");
const DECK_HTML = fsBoot.readFileSync(path.join(__dirname, "fixtures", "deck-page.html"), "utf8");
const OLD_MEASURE = JSON.parse(fsBoot.readFileSync(path.join(__dirname, "fixtures", "deck-page.measure.json"), "utf8"));

// Runs `body(ctx)` with a page whose globals boot reads; `options.deck` false leaves out the page's
// slide navigation, `options.state` is the text of the state block (null for none).
function withBootedPage(options, body) {
  const doc = new kit.FakeDocument();
  installPage(doc, DECK_HTML, { state: options.state === undefined ? "{}" : options.state });
  const listeners = {};
  const goTo = [];
  const win = {
    listeners,
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
  };
  const ctx = { doc, win, goTo, current: options.current || "slide-c-overview", handlers: [], host: kit.makeHost() };
  if (options.deck !== false) {
    win.deckCurrent = () => ctx.current;
    win.deckGoTo = (id) => goTo.push(id);
  }
  ctx.host.listen = (handler) => ctx.handlers.push(handler);
  ctx.deliver = (message) => { for (const h of ctx.handlers) h(message); };
  const saved = ["document", "window", "NodeFilter"].map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]);
  Object.assign(globalThis, { document: doc, window: win, NodeFilter: { SHOW_TEXT: 4 } });
  try {
    assert.equal(typeof notes().boot, "function", "notes.js exports boot(host)");
    notes().boot(ctx.host);
    if (options.origin) {
      // The layer sits at `origin` in the page's coordinates, and so does everything the page drew.
      const o = options.origin;
      for (const el of kit.descendants(doc.body)) if (el._rect && el.getAttribute("class") !== "cn-layer") el._rect = { ...el._rect, x: el._rect.x + o.x, y: el._rect.y + o.y };
      kit.descendants(doc.body).find((e) => e.getAttribute("class") === "cn-layer")._rect = { x: o.x, y: o.y, width: 1000, height: 4000 };
      ctx.origin = o;
    }
    return body(ctx);
  } finally {
    for (const [k, d] of saved) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; }
  }
}
const bootDescendants = (ctx) => kit.descendants(ctx.doc.body);
const bootButton = (ctx, pattern) => bootDescendants(ctx).find((e) => e.localName === "button" && !kit.isHidden(e) && pattern.test(kit.accName(e)));
// A drag over `area` in the Note mode of the booted page.
function bootDraw(ctx, area) {
  const before = ctx.host.of("notes").length;
  bootButton(ctx, /^Note$/).click();
  const surface = bootDescendants(ctx).find((e) => e.getAttribute("class") === "cn-surface");
  const o = ctx.origin || { x: 0, y: 0 };
  gesture(surface, { x: o.x + area.x, y: o.y + area.y }, { x: o.x + area.x + area.w, y: o.y + area.y + area.h });
  assert.equal(ctx.host.of("notes").length, before + 1, "the drag drew one mark");
  const list = ctx.host.last("notes").notes;
  return list[list.length - 1];
}
const bootModelCard = (id) => OLD_MEASURE.slides.flatMap((s) => s.cards).find((c) => c.id === id);
const spanOf = (boxes) => {
  const x = Math.min(...boxes.map((b) => b.x)), y = Math.min(...boxes.map((b) => b.y));
  return { x, y, w: Math.max(...boxes.map((b) => b.x + b.w)) - x, h: Math.max(...boxes.map((b) => b.y + b.h)) - y };
};

describe("boot: the layer on a page for any host", () => {
  it("mounts the layer on the page and a note drawn and written reaches host.post", () => {
    /** Adversarial where: boot is missing, returns before mounting (a guard on a global the page does
     *  not have), mounts with a host other than the one it was given, or leaves the layer unwired so a
     *  drawn and written note never reaches host.post. */
    withBootedPage({}, (ctx) => {
      assert.ok(bootDescendants(ctx).some((e) => e.getAttribute("class") === "cn-layer"), "the layer is in the page");
      const card = bootModelCard("c-overview");
      const note = bootDraw(ctx, spanOf(card.runs.slice(0, 3).map((r) => r.box)));
      assert.equal(note.anchor.card_id, "c-overview");
      const field = bootDescendants(ctx).find((e) => e.localName === "textarea");
      kit.type(field, "a words note");
      field.dispatchEvent({ type: "keydown", bubbles: true, key: "Enter", ctrlKey: true });
      assert.deepEqual(ctx.host.last("notes").notes[0].messages.map((m) => m.text), ["a words note"]);
    });
  });

  it("measures the fixture page as the frame script did: every drawn anchor equals the one the old measurement gives", () => {
    /** Adversarial where: the moved measuring changes what it reads (a card's words joined across
     *  elements, text of script or the layer counted, a picture or diagram part given the wrong kind, a
     *  box taken from the wrong origin, a slide or card title read from the wrong element), so a mark
     *  anchors to other words, another shape or another share of the card than before. */
    withBootedPage({ origin: { x: 30, y: 20 } }, (ctx) => {
      let drawn = 0;
      for (const slide of OLD_MEASURE.slides) {
        ctx.doc.dispatchEvent({ type: "deck:slide", detail: { id: slide.id } });
        for (const card of slide.cards) {
          const areas = [
            ["first three words", spanOf(card.runs.slice(0, 3).map((r) => r.box))],
            ["words from the middle", spanOf(card.runs.slice(8, 11).map((r) => r.box))],
            ...card.elements.map((e) => [`inside ${e.id}`, { x: e.box.x + 5, y: e.box.y + 5, w: e.box.w - 10, h: e.box.h - 10 }]),
          ];
          for (const [name, area] of areas) {
            const want = notes().recordAnchor(OLD_MEASURE, { cardId: card.id, area });
            const got = bootDraw(ctx, area).anchor;
            const label = `${card.id}, ${name}`;
            assert.equal(got.slide_id, want.slideId, label);
            assert.equal(got.card_id, want.cardId, label);
            assert.equal(got.element_id, want.elementId, label);
            assert.equal(got.slide, want.slideTitle, label);
            assert.equal(got.card, want.cardTitle, label);
            assert.equal(got.quote, want.quote, label);
            assert.equal(got.prefix, want.prefix, label);
            assert.equal(got.suffix, want.suffix, label);
            closeBox(got.share, want.share, label);
            drawn++;
          }
        }
      }
      assert.ok(drawn >= 15, `the fixture page gave ${drawn} anchors to compare`);
      assert.ok(OLD_MEASURE.slides.some((s) => s.cards.some((c) => c.elements.some((e) => e.kind === "edge"))), "fixture error: the page has a diagram edge");
    });
  });

  it("starts the layer from the state block: its notes, its send count and its seen round", () => {
    /** Adversarial where: the state block is read from nowhere, so a reload starts empty; the send count
     *  or the seen round is dropped or swapped, so the next send is numbered 1 again or a tour that
     *  was already shown starts again; or a broken or missing block stops the layer. */
    const saved = { notes: [{ id: "n1", kind: "note", anchor: { card_id: "c-finding", card: "Findings", quote: "" }, resolved: false, deleted: false, messages: [msg("human", "saved words", 0)] }], draft: "" };
    const rows = [
      { name: "a whole block", state: JSON.stringify({ saved, sends: 7, seen_round: 4 }), badges: 1, tourRound: 7 },
      { name: "a round already seen", state: JSON.stringify({ saved, sends: 7, seen_round: 7 }), badges: 1, tourRound: null },
      { name: "a block that is not JSON", state: '{"saved": {"notes": [', badges: 0, tourRound: null },
      { name: "no block", state: null, badges: 0, tourRound: null },
    ];
    for (const row of rows) {
      withBootedPage({ state: row.state }, (ctx) => {
        assert.equal(badges(ctx).length, row.badges, row.name);
        ctx.deliver({ type: "status", status: { state: "done", text: "Ready", step: null, of: null, after_send: 7 } });
        ctx.deliver({ type: "tour", steps: [{ note: "n1", text: "Look here." }] });
        const tours = ctx.host.of("tour");
        assert.deepEqual(tours.map((t) => t.round), row.tourRound === null ? [] : [row.tourRound], row.name);
      });
    }
    withBootedPage({ state: JSON.stringify({ saved, sends: 7, seen_round: 7 }) }, (ctx) => {
      sendButtonOf(ctx).click();
      assert.deepEqual(ctx.host.of("send").map((m) => m.n), [8], "the next send follows the ones already made");
    });
  });

  it("takes messages for the layer through host.listen only", () => {
    /** Adversarial where: boot listens on the page's own message event (tied to a parent frame, so a
     *  second host never reaches the layer), or never registers a handler, so Compass's replies are lost. */
    const saved = { notes: [{ id: "n1", kind: "note", anchor: { card_id: "c-finding", card: "Findings", quote: "" }, resolved: false, deleted: false, messages: [msg("human", "saved words", 0)] }], draft: "" };
    withBootedPage({ state: JSON.stringify({ saved }) }, (ctx) => {
      assert.equal(ctx.handlers.length, 1, "one handler is given to host.listen");
      assert.deepEqual(ctx.win.listeners.message || [], [], "boot does not listen on the window's message event");
      ctx.deliver({ type: "replies", notes: [{ id: "n1", messages: [msg("compass", "the card now names the gate", 60)] }] });
      assert.equal(badgeOf(ctx, "n1").getAttribute("data-unread"), "true");
    });
  });

  it("follows the page's own slide navigation and its resizing", () => {
    /** Adversarial where: the slide in view is never read (marks of every slide show and a drag lands on
     *  a hidden slide's card), a slide change on the page does not reach the layer, a page with no
     *  navigation functions stops boot, or a resize does not place the marks again. */
    const saved = { notes: [{ id: "n1", kind: "note", anchor: { slide_id: "slide-c-finding", card_id: "c-finding", card: "Findings", quote: "", share: { x: 0.1, y: 0.1, w: 0.2, h: 0.2 } }, resolved: false, deleted: false, messages: [msg("human", "on the finding slide", 0)] }], draft: "" };
    withBootedPage({ state: JSON.stringify({ saved }), current: "slide-c-overview" }, (ctx) => {
      assert.ok(kit.isHidden(badgeOf(ctx, "n1")), "a mark of another slide is hidden at the start");
      ctx.doc.dispatchEvent({ type: "deck:slide", detail: { id: "slide-c-finding" } });
      assert.ok(!kit.isHidden(badgeOf(ctx, "n1")), "the mark shows when its slide comes into view");
      ctx.doc.dispatchEvent({ type: "deck:slide", detail: { id: "slide-c-idea" } });
      assert.ok(kit.isHidden(badgeOf(ctx, "n1")), "and hides when the slide leaves");
    });
    withBootedPage({ state: JSON.stringify({ saved }), deck: false }, (ctx) => {
      assert.ok(!kit.isHidden(badgeOf(ctx, "n1")), "with no navigation on the page every mark shows");
    });
    withBootedPage({ state: JSON.stringify({ saved }), current: "slide-c-finding" }, (ctx) => {
      const mark = badgeOf(ctx, "n1").parentNode;
      const left = parseFloat(mark.style.left);
      for (const card of kit.descendants(ctx.doc.body).filter((e) => e.hasAttribute("data-card-id"))) card._rect = { ...card._rect, x: card._rect.x + 50 };
      assert.ok((ctx.win.listeners.resize || []).length >= 1, "boot listens for a resize of the window");
      for (const fn of ctx.win.listeners.resize) fn({ type: "resize" });
      assert.notEqual(parseFloat(mark.style.left), left, "the mark is placed again against the moved card");
    });
  });
});
function sendButtonOf(ctx) { return bootButton(ctx, /^Send to Compass/); }

// ======================================================================
// boot(host): what a host can do to it
// ======================================================================

// Boots the fixture deck page with a host built by `makeHost(ctx)` (merged over the logging host) and runs `body(ctx)`.
function bootWithHost(makeHost, state, body) {
  const doc = new kit.FakeDocument();
  installPage(doc, DECK_HTML, { state });
  const listeners = {};
  const win = {
    listeners,
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    deckCurrent: () => "slide-c-overview",
    deckGoTo() {},
  };
  const ctx = { doc, win, handlers: [], host: kit.makeHost() };
  ctx.deliver = (message) => { for (const h of ctx.handlers) h(message); };
  Object.assign(ctx.host, { listen: (handler) => ctx.handlers.push(handler) }, makeHost(ctx));
  const saved = ["document", "window", "NodeFilter"].map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]);
  Object.assign(globalThis, { document: doc, window: win, NodeFilter: { SHOW_TEXT: 4 } });
  try {
    return body(ctx);
  } finally {
    for (const [k, d] of saved) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; }
  }
}

describe("boot post-build: the host contract at its edges", () => {
  const savedState = () => JSON.stringify({ saved: { notes: [{ id: "n1", kind: "note", anchor: { card_id: "c-finding", card: "Findings", quote: "" }, resolved: false, deleted: false, messages: [msg("human", "saved words", 0)] }], draft: "" }, sends: 2 });

  it("hands the layer every message the host delivers without throwing, whatever its shape", () => {
    /** Adversarial where: a host that does not filter (a second host has no frame source check) delivers
     *  null, a string, a number, an array or an object of unknown type, and the layer's receive throws or
     *  changes state on a message that is not a layer message, so one stray message stops a review. */
    bootWithHost(() => ({}), savedState(), (ctx) => {
      notes().boot(ctx.host);
      const before = badges(ctx).length;
      const shapes = [["null", null], ["undefined", undefined], ["a string", "saved"], ["a number", 42], ["true", true], ["an empty array", []], ["an array holding a message", [{ type: "saved", rev: 0 }]], ["an empty object", {}], ["an unknown type", { type: "no-such-type" }], ["replies with no list", { type: "replies" }], ["replies with a list of non-objects", { type: "replies", notes: [null, 3, "x"] }], ["a status that is not an object", { type: "status", status: 5 }], ["a tour with no steps list", { type: "tour" }]];
      for (const [name, shape] of shapes) assert.doesNotThrow(() => ctx.deliver(shape), name);
      assert.equal(badges(ctx).length, before, "no note appeared or went");
      assert.deepEqual(ctx.host.log, [], "the layer sent nothing in answer");
      sendButtonOf(ctx).click();
      assert.deepEqual(ctx.host.of("send").map((m) => m.n), [3], "the layer still sends after the stray messages");
    });
  });

  it("registers its listeners once per boot call", () => {
    /** Adversarial where: a second call to boot on the same page (a host that re-runs the page script on
     *  navigation) mounts a second layer and registers a second set of listeners, so every message from
     *  the host is handled twice and a Send posts two sends. */
    bootWithHost(() => ({}), savedState(), (ctx) => {
      notes().boot(ctx.host);
      const layersAfterOne = kit.descendants(ctx.doc.body).filter((e) => e.getAttribute("class") === "cn-layer").length;
      const resizeAfterOne = (ctx.win.listeners.resize || []).length;
      notes().boot(ctx.host);
      assert.equal(ctx.handlers.length, 1, "the host has one handler for the page");
      assert.equal(kit.descendants(ctx.doc.body).filter((e) => e.getAttribute("class") === "cn-layer").length, layersAfterOne, "one layer in the page");
      assert.equal((ctx.win.listeners.resize || []).length, resizeAfterOne, "one resize listener");
    });
  });

  it("does not stop at the first message a throwing host.post refuses", () => {
    /** Adversarial where: a host whose post throws (a closed channel) stops boot before it registers the
     *  handler for the host's messages, or leaves the page half set up, so the page shows a layer that
     *  never hears Compass. */
    bootWithHost(() => ({ post() { throw new Error("channel closed"); } }), savedState(), (ctx) => {
      assert.doesNotThrow(() => notes().boot(ctx.host), "boot does not post while it starts");
      assert.equal(ctx.handlers.length, 1, "the handler is registered");
      assert.ok(badges(ctx).length >= 1, "the saved note is drawn");
    });
  });

  it("takes a slide change that names no slide", () => {
    /** Adversarial where: a page's deck:slide event with no detail (or a detail with no id) reaches the
     *  layer as a slide it cannot read, and the marks of every slide hide or the listener throws. */
    bootWithHost(() => ({}), savedState(), (ctx) => {
      notes().boot(ctx.host);
      assert.doesNotThrow(() => ctx.doc.dispatchEvent({ type: "deck:slide" }), "no detail");
      assert.doesNotThrow(() => ctx.doc.dispatchEvent({ type: "deck:slide", detail: null }), "a null detail");
      assert.doesNotThrow(() => ctx.doc.dispatchEvent({ type: "deck:slide", detail: {} }), "a detail with no id");
    });
  });
});

// ======================================================================
// the notes list: every note findable from the layer's toolbar
// ======================================================================
//
// DOM contract of the notes list. The tests find every part by role, attribute or
// class, never by position, and read names the way a screen reader does (`aria-label`,
// else the visible text).
//
//   control   a `button` inside the element with role="toolbar" (the layer's bar),
//             named exactly "Notes (N)", N the number of notes that are not deleted;
//             a filter never changes N. `aria-expanded` is "false" while the list is
//             closed and "true" while it is open; a click toggles it.
//   panel     one element with the class "cn-notes-panel", always in the layer; it
//             carries the `hidden` attribute while the list is closed.
//   filters   four `button`s in the panel that are not rows, named by their first
//             word (a count may follow it): All, Open, Unread, Resolved. The chosen
//             one has aria-pressed="true", the others "false". All is chosen each
//             time the layer starts. All shows every note; Open shows the notes that
//             are not resolved; Unread the notes with an unread reply, resolved or
//             not; Resolved the resolved notes.
//   list      one element with role="list" in the panel; each shown note has one
//             element with role="listitem" in it that holds its row.
//   row       a `button` with the class "cn-notes-row" and the attribute
//             data-row-note-id="<note id>". It never carries data-note-id (that
//             attribute marks the badge on the page). Rows are in page order: slide
//             order, then the top of the note's box; where a note without a slide
//             (its content removed) sits is not fixed here.
//             - data-state: "waiting" (the last message is yours and the note is not
//               resolved), "replied" (the last message is Compass's and the note is
//               not resolved), "resolved", or "removed" (the note's place is gone and
//               it is not resolved).
//             - data-unread="true" while a reply is unread; the attribute is absent
//               otherwise (the same convention as the badge).
//             - visible text holds: "Note <k>" with k the number in the badge's name
//               ("Note k on ..."), "Slide <number>" and the card title (as the badge
//               name gives it), the kind label (Note, Good or Bad), the state in
//               words ("Waiting on Compass", "Compass replied", "Resolved",
//               "Content removed") and the first words of the note's first message,
//               cut as the badge name cuts them (eight words, then "...").
//             - the accessible name holds the same words and "new reply" while unread.
//             - the kind's icon is a `use` of the page's symbol for that kind, drawn
//               by the same icon map as the badge; a missing map leaves the label.
//   choosing  a click on a row calls options.goTo(<the note's slide id>) when the note
//             has a slide, and opens the note (it is not toggled: an open note stays
//             open); a note with no slide calls goTo with nothing. Unread clears.
//   keyboard  every row is a native button in the tab order (no tabindex -1);
//             ArrowDown and ArrowUp move the focus to the next and the previous row,
//             and stay on the last and the first row; an arrow key never chooses.
//   updates   the control, the rows and their states follow the layer while the list
//             is open: a note added, deleted, replied to, written in or resolved.

const nlBar = (ctx) => everything(ctx).find((e) => e.getAttribute("role") === "toolbar");
function nlControl(ctx) {
  const bar = nlBar(ctx);
  assert.ok(bar, "the layer has no toolbar");
  const found = kit.descendants(bar).find((e) => e.localName === "button" && /^Notes \(\d+\)$/.test(kit.accName(e)));
  assert.ok(found, 'no button named "Notes (N)" in the toolbar');
  return found;
}
const nlPanel = (ctx) => everything(ctx).find((e) => /(^|\s)cn-notes-panel(\s|$)/.test(e.getAttribute("class") || ""));
function nlOpen(ctx) {
  const control = nlControl(ctx);
  if (control.getAttribute("aria-expanded") !== "true") control.click();
  const panel = nlPanel(ctx);
  assert.ok(panel && !kit.isHidden(panel), "the list did not open");
  return panel;
}
function nlRows(ctx) {
  const panel = nlPanel(ctx);
  assert.ok(panel, "there is no notes panel");
  return kit.descendants(panel).filter((e) => e.localName === "button" && e.hasAttribute("data-row-note-id") && !kit.isHidden(e));
}
const nlIds = (ctx) => nlRows(ctx).map((r) => r.getAttribute("data-row-note-id"));
function nlRow(ctx, id) {
  const found = nlRows(ctx).find((r) => r.getAttribute("data-row-note-id") === id);
  assert.ok(found, `no row for note ${id} among ${nlIds(ctx).join(", ")}`);
  return found;
}
const nlText = (row) => `${kit.visibleText(row)} | ${kit.accName(row)}`;
function nlFilter(ctx, word) {
  const panel = nlPanel(ctx);
  assert.ok(panel, "there is no notes panel");
  const found = kit.descendants(panel).find((e) => e.localName === "button" && !e.hasAttribute("data-row-note-id") && new RegExp(`^${word}\\b`).test(kit.accName(e)));
  assert.ok(found, `no filter button named ${word}`);
  return found;
}
const nlNumber = (ctx, id) => /^Note (\d+) on/.exec(kit.accName(badgeOf(ctx, id)))[1];
const nlSaved = (list) => ({ saved: { notes: list, draft: "" } });
const nlGood = (id, cardId, cardTitle, messages, flags = {}) => ({ ...cliNote(id, cardId, cardTitle, messages, flags), kind: "good" });
const nlBad = (id, cardId, cardTitle, messages, flags = {}) => ({ ...cliNote(id, cardId, cardTitle, messages, flags), kind: "bad" });
const nlReply = (ctx, id, text = "Compass answers", at = 1100) => ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", text, at)])] });

describe("notes list: the control", () => {
  it("is a named Notes (N) button in the toolbar whose aria-expanded follows the list", () => {
    /** Adversarial where: the control is a div or an unnamed icon (no name for a screen reader, no Tab
     *  stop), N counts deleted notes or is stuck at its first value, aria-expanded is missing or
     *  disagrees with whether the list is shown, or an empty page offers no control at all. */
    const rows = [
      { name: "no notes", list: [], label: "Notes (0)" },
      {
        name: "three notes and one deleted",
        list: [
          cliNote("a", "c1", "Latency budget", [msg("human", "one", 0)]),
          cliNote("b", "c2", "Rollout plan", [msg("human", "two", 1)]),
          cliNote("c", "c3", "Cold start risk", [msg("human", "three", 2)], { resolved: true }),
          cliNote("d", "c1", "Latency budget", [msg("human", "four", 3)], { deleted: true }),
        ],
        label: "Notes (3)",
      },
    ];
    for (const row of rows) {
      const ctx = startLayer({ options: nlSaved(row.list) });
      const control = nlControl(ctx);
      assert.equal(control.localName, "button", row.name);
      assert.equal(kit.accName(control), row.label, row.name);
      assert.equal(control.getAttribute("aria-expanded"), "false", `${row.name}: closed`);
      const closedPanel = nlPanel(ctx);
      assert.ok(!closedPanel || kit.isHidden(closedPanel), `${row.name}: the list shows while closed`);
      control.click();
      assert.equal(control.getAttribute("aria-expanded"), "true", `${row.name}: open`);
      assert.ok(!kit.isHidden(nlPanel(ctx)), `${row.name}: the list is hidden while open`);
      control.click();
      assert.equal(control.getAttribute("aria-expanded"), "false", `${row.name}: closed again`);
      assert.ok(kit.isHidden(nlPanel(ctx)), `${row.name}: the list stays after closing`);
    }
  });

  it("counts a note when it is added and stops counting it when it is deleted, with the list open", () => {
    /** Adversarial where: N and the rows are built once at start, so a note drawn later is missing, a
     *  deleted note stays counted and listed, or a note written while the list is open shows only
     *  after the list is closed and opened again. */
    const ctx = startLayer();
    assert.equal(kit.accName(nlControl(ctx)), "Notes (0)");
    nlOpen(ctx);
    const a = writeNote(ctx, "c1", AREA.first, "first words");
    assert.equal(kit.accName(nlControl(ctx)), "Notes (1)");
    const b = writeNote(ctx, "c2", AREA.c2text, "second words");
    assert.equal(kit.accName(nlControl(ctx)), "Notes (2)");
    assert.deepEqual(nlIds(ctx).slice().sort(), [a, b].sort());
    buttonNamed(ctx, /^Delete note$/, ensureOpen(ctx, a)).click();
    assert.equal(kit.accName(nlControl(ctx)), "Notes (1)");
    assert.deepEqual(nlIds(ctx), [b]);
    assert.equal(nlControl(ctx).getAttribute("aria-expanded"), "true", "the list stays open through the changes");
  });
});

describe("notes list: what the list holds", () => {
  it("holds every note that is not deleted and none that is", () => {
    /** Adversarial where: the list is built from every saved note, so a deleted note (its words and its
     *  slide) still reads in it, or it drops a resolved note, a note whose reply Compass wrote last, or
     *  a note with no place. */
    const ctx = startLayer({
      options: nlSaved([
        cliNote("waiting", "c1", "Latency budget", [msg("human", "still waiting words", 0)]),
        cliNote("replied", "c2", "Rollout plan", [msg("human", "asked this", 1), msg("compass", "answered that", 2)]),
        cliNote("resolved", "c3", "Cold start risk", [msg("human", "settled words", 3)], { resolved: true }),
        cliNote("removed", "gone-card", "Old card", [msg("human", "orphan words", 4)]),
        cliNote("buried", "c1", "Latency budget", [msg("human", "buried words", 5)], { deleted: true }),
        cliNote("buried-resolved", "c3", "Cold start risk", [msg("human", "buried resolved words", 6)], { deleted: true, resolved: true }),
      ]),
    });
    nlOpen(ctx);
    assert.deepEqual(nlIds(ctx).slice().sort(), ["removed", "replied", "resolved", "waiting"]);
    assert.doesNotMatch(kit.visibleText(nlPanel(ctx)), /buried/);
  });

  it("keeps slide order and then the top of the slide, also after ten slides are inserted before the notes", () => {
    /** Adversarial where: rows follow the order the notes were written (or saved), sort by card instead
     *  of by the top of the mark, sort slide ids as text, or take the slide number once at start so
     *  an inserted slide leaves the rows in the old order or with the old number. */
    const ctx = startLayer();
    ctx.layer.viewSlide("s2");
    const late = writeNote(ctx, "c3", AREA.c3text, "on the second slide");
    ctx.layer.viewSlide("s1");
    const low = writeNote(ctx, "c1", { x: 100, y: 300, w: 80, h: 20 }, "low on the card");
    const high = writeNote(ctx, "c1", { x: 100, y: 30, w: 80, h: 20 }, "high on the card");
    const mid = writeNote(ctx, "c2", AREA.c2text, "on the lower card");
    nlOpen(ctx);
    assert.deepEqual(nlIds(ctx), [high, low, mid, late], "before the insert");
    assert.match(nlText(nlRow(ctx, high)), /\bSlide 1\b/);
    assert.match(nlText(nlRow(ctx, late)), /\bSlide 2\b/);

    const fillers = Array.from({ length: 10 }, (_, i) => fillerSlide(`f${i + 1}`, i + 1));
    const revised = { slides: [...fillers, ...clone(layerPage().slides)] };
    revised.slides.forEach((s, i) => { s.number = i + 1; });
    ctx.page = revised;
    ctx.layer.refresh();
    assert.deepEqual(nlIds(ctx), [high, low, mid, late], "after ten slides are inserted before");
    assert.match(nlText(nlRow(ctx, high)), /\bSlide 11\b/);
    assert.match(nlText(nlRow(ctx, mid)), /\bSlide 11\b/);
    assert.match(nlText(nlRow(ctx, late)), /\bSlide 12\b/);
    assert.doesNotMatch(nlText(nlRow(ctx, high)), /\bSlide 1\b/, "the old slide number");
  });

  it("names each note's number, slide, card, kind, state and first words", () => {
    /** Adversarial where: a row names the note by colour or position only, takes the kind or the state
     *  of another note, shows the whole first message, leaves the slide or card out, numbers the note
     *  differently from its badge, or draws no icon of the kind beside the label. */
    const longWords = "the p99 target looks too low for the sale " + Array.from({ length: 36 }, (_, i) => `word${i}`).join(" ");
    const ctx = startLayer({
      options: {
        icons: ICONS,
        ...nlSaved([
          cliNote("a", "c1", "Latency budget", [msg("human", longWords, 0)]),
          nlGood("b", "c2", "Rollout plan", [msg("human", "Ten percent is fine", 1), msg("compass", "agreed, shipping it", 2)]),
          nlBad("c", "c3", "Cold start risk", [msg("human", "cold cache doubles it", 3), msg("compass", "fixed", 4)], { resolved: true }),
        ]),
      },
    });
    addSprite(ctx);
    nlOpen(ctx);
    const table = [
      { id: "a", slide: "Slide 1", card: "Latency budget", kind: "Note", state: "waiting", words: /Waiting on Compass/i, first: "the p99 target looks too low for the", icon: ICONS.note },
      { id: "b", slide: "Slide 1", card: "Rollout plan", kind: "Good", state: "replied", words: /Compass replied/i, first: "Ten percent is fine", icon: ICONS.good },
      { id: "c", slide: "Slide 2", card: "Cold start risk", kind: "Bad", state: "resolved", words: /Resolved/i, first: "cold cache doubles it", icon: null },
    ];
    for (const row of table) {
      const el = nlRow(ctx, row.id);
      const text = nlText(el);
      assert.equal(el.getAttribute("data-state"), row.state, row.id);
      assert.match(text, new RegExp(`\\bNote ${nlNumber(ctx, row.id)}\\b`), `${row.id}: the number of its badge`);
      assert.match(text, new RegExp(`\\b${row.slide}\\b`), `${row.id}: slide`);
      assert.ok(text.includes(row.card), `${row.id}: card in ${text}`);
      assert.ok(text.includes(row.kind), `${row.id}: kind label in ${text}`);
      assert.match(text, row.words, `${row.id}: state in words`);
      assert.ok(text.includes(row.first), `${row.id}: first words in ${text}`);
      if (row.icon) assert.ok(kit.descendants(el).some((e) => e.localName === "use" && kit.useId(e) === row.icon), `${row.id}: the ${row.kind} icon`);
    }
    assert.ok(nlText(nlRow(ctx, "a")).includes("..."), "a cut message ends in an ellipsis");
    assert.ok(!nlText(nlRow(ctx, "a")).includes("word35"), "the whole first message is in the row");
  });

  it("reads content removed for a note whose place is gone, and a missing title never shows as undefined", () => {
    /** Adversarial where: a note whose card left the page keeps its old state words or draws "Slide
     *  undefined" and "null" for the slide and the card, a note saved with no card title (or on a card
     *  whose title is empty) leaves a hole or the word undefined in the row, or choosing such a row
     *  calls goTo with nothing and throws. */
    const bare = { id: "bare", kind: "note", anchor: { card_id: "lost-card", quote: "" }, resolved: false, deleted: false, messages: [msg("human", "no title was saved", 2)] };
    const page = layerPage();
    page.slides[0].cards.push(makeCard("c9", "", "A card whose heading is empty so it has no title", { box: { x: 0, y: 1400, w: 700, h: 200 } }));
    const ctx = startLayer({
      page,
      options: nlSaved([
        cliNote("gone", "old-card", "Old card", [msg("human", "words of the removed card", 0)]),
        bare,
        cliNote("untitled", "c9", "", [msg("human", "on the empty title", 3)]),
      ]),
    });
    nlOpen(ctx);
    const gone = nlRow(ctx, "gone");
    assert.equal(gone.getAttribute("data-state"), "removed");
    assert.match(nlText(gone), /content removed/i);
    assert.ok(nlText(gone).includes("Old card"), "the card title saved with the note");
    assert.ok(nlText(gone).includes("words of the removed card"));
    assert.match(nlText(nlRow(ctx, "bare")), /content removed/i);
    assert.ok(nlText(nlRow(ctx, "bare")).includes("no title was saved"));
    for (const id of ["gone", "bare", "untitled"]) {
      assert.doesNotMatch(nlText(nlRow(ctx, id)), /undefined|null|NaN|Slide 0\b/, `${id}: ${nlText(nlRow(ctx, id))}`);
    }
    assert.match(nlText(nlRow(ctx, "untitled")), /\bSlide 1\b/, "a placed note still names its slide");
    for (const id of ["gone", "bare"]) {
      assert.doesNotThrow(() => nlRow(ctx, id).click(), `${id}: choosing a removed note`);
      assert.ok(ctx.goToLog.every((slideId) => typeof slideId === "string" && slideId !== ""), `goTo got ${JSON.stringify(ctx.goToLog)}`);
      assert.equal(badgeOf(ctx, id).getAttribute("aria-expanded"), "true", `${id}: the note opens`);
      nlOpen(ctx);
    }
  });
});

describe("notes list: unread replies and choosing a note", () => {
  it("marks a note with an unread reply, also a resolved one, and clears the mark when the note opens", () => {
    /** Adversarial where: the mark is drawn from the first message and never changes, a resolved note
     *  loses it, opening the note from the page leaves it on the row, a reply to a note whose thread
     *  is open is marked, or the row's name does not say there is a new reply. */
    const ctx = startLayer({
      options: nlSaved([
        cliNote("quiet", "c1", "Latency budget", [msg("human", "no reply here", 0)]),
        cliNote("fresh", "c2", "Rollout plan", [msg("human", "asked", 1)]),
        cliNote("closed", "c3", "Cold start risk", [msg("human", "was settled", 2)], { resolved: true }),
      ]),
    });
    nlReply(ctx, "fresh");
    nlReply(ctx, "closed", "one more thing after resolving", 1101);
    nlOpen(ctx);
    const unread = (id) => nlRow(ctx, id).getAttribute("data-unread");
    assert.equal(unread("fresh"), "true");
    assert.equal(unread("closed"), "true", "a resolved note with an unread reply");
    assert.equal(nlRow(ctx, "closed").getAttribute("data-state"), "resolved");
    assert.equal(unread("quiet"), null);
    assert.match(kit.accName(nlRow(ctx, "fresh")), /new reply/i);
    assert.doesNotMatch(kit.accName(nlRow(ctx, "quiet")), /new reply/i);

    nlRow(ctx, "fresh").click();
    nlOpen(ctx);
    assert.equal(unread("fresh"), null, "choosing the row clears the mark");
    assert.equal(badgeOf(ctx, "fresh").getAttribute("data-unread"), null);
    assert.equal(unread("closed"), "true", "another note keeps its mark");
    badgeOf(ctx, "closed").click();
    assert.equal(unread("closed"), null, "opening the note from its badge clears the row's mark");
    assert.equal(kit.accName(nlControl(ctx)), "Notes (3)");
  });

  it("goes to the slide of the chosen note and opens it, and leaves an open note open", () => {
    /** Adversarial where: choosing a row opens the thread but stays on the slide in view (the thread
     *  stays hidden), calls goTo with the slide's title or number instead of its id, goes to the
     *  slide and leaves the note closed, or toggles an open note shut like a click on its badge. */
    const ctx = startLayer({
      options: nlSaved([
        cliNote("here", "c1", "Latency budget", [msg("human", "on the slide in view", 0)]),
        cliNote("there", "c3", "Cold start risk", [msg("human", "on the second slide", 1)]),
      ]),
    });
    nlOpen(ctx);
    nlRow(ctx, "there").click();
    assert.deepEqual(ctx.goToLog, ["s2"], "goTo got the id of the slide");
    assert.equal(ctx.currentSlide, "s2");
    assert.ok(threadOf(ctx, "there"), "the thread of the chosen note shows");
    assert.equal(expanded(ctx, "there"), "true");

    nlOpen(ctx);
    nlRow(ctx, "here").click();
    assert.equal(ctx.goToLog[ctx.goToLog.length - 1], "s1");
    assert.ok(threadOf(ctx, "here"), "the thread of the note on the first slide shows");

    nlOpen(ctx);
    nlRow(ctx, "here").click();
    assert.equal(expanded(ctx, "here"), "true", "choosing the row of an open note keeps it open");
    assert.ok(ctx.goToLog.every((slideId) => slideId === "s1" || slideId === "s2"), JSON.stringify(ctx.goToLog));
  });
});

describe("notes list: filters", () => {
  it("shows all, open, unread or resolved notes, in page order, with the choice in aria-pressed", () => {
    /** Adversarial where: the Unread filter shows every note with a message from Compass (read or not),
     *  drops a resolved note that has an unread reply, Open keeps a resolved note, a filter reorders
     *  the rows, the pressed state stays on All, or a filter with no match throws or leaves old rows. */
    const ctx = startLayer({
      options: nlSaved([
        cliNote("a", "c1", "Latency budget", [msg("human", "waiting for Compass", 0)]),
        cliNote("b", "c2", "Rollout plan", [msg("human", "asked", 1)]),
        cliNote("c", "c3", "Cold start risk", [msg("human", "settled and read", 2), msg("compass", "done", 3)], { resolved: true }),
        cliNote("d", "c1", "Latency budget", [msg("human", "settled", 4)], { resolved: true }),
      ]),
    });
    nlReply(ctx, "b");
    nlReply(ctx, "d", "a late word after resolving", 1101);
    nlOpen(ctx);
    const all = nlIds(ctx);
    assert.deepEqual(all.slice().sort(), ["a", "b", "c", "d"]);
    assert.equal(nlFilter(ctx, "All").getAttribute("aria-pressed"), "true", "All is chosen on open");
    const inOrder = (ids) => all.filter((id) => ids.includes(id));

    nlFilter(ctx, "Unread").click();
    assert.deepEqual(nlIds(ctx), inOrder(["b", "d"]), "unread");
    assert.equal(nlFilter(ctx, "Unread").getAttribute("aria-pressed"), "true");
    assert.equal(nlFilter(ctx, "All").getAttribute("aria-pressed"), "false");

    nlFilter(ctx, "Resolved").click();
    assert.deepEqual(nlIds(ctx), inOrder(["c", "d"]), "resolved");

    nlFilter(ctx, "Open").click();
    const open = nlIds(ctx);
    assert.ok(open.includes("a"), "a note waiting on Compass is open");
    assert.ok(!open.includes("c") && !open.includes("d"), `a resolved note is not open: ${open}`);

    nlFilter(ctx, "All").click();
    assert.deepEqual(nlIds(ctx), all, "all again");
    assert.equal(kit.accName(nlControl(ctx)), "Notes (4)", "a filter never changes N");

    badgeOf(ctx, "b").click();
    badgeOf(ctx, "d").click();
    nlFilter(ctx, "Unread").click();
    assert.deepEqual(nlIds(ctx), [], "no unread note is left");
    assert.equal(kit.accName(nlControl(ctx)), "Notes (4)");
  });
});

describe("notes list: keyboard and updates", () => {
  it("puts every row, filter and the control in the tab order and moves between rows with the arrow keys", () => {
    /** Adversarial where: rows are divs or carry tabindex -1 so Tab cannot reach them, an arrow key
     *  does nothing, runs off the first or the last row and drops the focus, or chooses the row it
     *  moves to (calls goTo or opens a thread). */
    const ctx = startLayer({
      options: nlSaved([
        cliNote("a", "c1", "Latency budget", [msg("human", "one", 0)]),
        cliNote("b", "c2", "Rollout plan", [msg("human", "two", 1)]),
        cliNote("c", "c3", "Cold start risk", [msg("human", "three", 2)]),
      ]),
    });
    nlOpen(ctx);
    const rows = nlRows(ctx);
    assert.equal(rows.length, 3);
    for (const stop of [nlControl(ctx), nlFilter(ctx, "All"), nlFilter(ctx, "Open"), nlFilter(ctx, "Unread"), nlFilter(ctx, "Resolved"), ...rows]) {
      assert.ok(!kit.isHidden(stop) && stop.tabIndex >= 0, `not in the tab order: ${kit.accName(stop)}`);
      stop.focus();
      assert.equal(ctx.doc.activeElement, stop, `cannot take focus: ${kit.accName(stop)}`);
    }
    rows[0].focus();
    kit.key(ctx.doc.activeElement, "ArrowDown");
    assert.equal(ctx.doc.activeElement, rows[1], "down to the second row");
    kit.key(ctx.doc.activeElement, "ArrowDown");
    assert.equal(ctx.doc.activeElement, rows[2], "down to the third row");
    kit.key(ctx.doc.activeElement, "ArrowDown");
    assert.equal(ctx.doc.activeElement, rows[2], "down from the last row stays on it");
    kit.key(ctx.doc.activeElement, "ArrowUp");
    assert.equal(ctx.doc.activeElement, rows[1], "up to the second row");
    rows[0].focus();
    kit.key(ctx.doc.activeElement, "ArrowUp");
    assert.equal(ctx.doc.activeElement, rows[0], "up from the first row stays on it");
    assert.deepEqual(ctx.goToLog, [], "an arrow key chose a row");
    assert.equal(openThreads(ctx).length, 0, "an arrow key opened a note");
  });

  it("follows a reply, a message and a resolve in the open list", () => {
    /** Adversarial where: the row's state is read once, so a reply from Compass leaves "waiting", the
     *  next message of yours leaves "replied", or resolving the note from its thread leaves the row
     *  in the old state (and in the Open filter). */
    const ctx = startLayer({ options: nlSaved([cliNote("a", "c1", "Latency budget", [msg("human", "first", 0)])]) });
    nlOpen(ctx);
    const state = () => nlRow(ctx, "a").getAttribute("data-state");
    assert.equal(state(), "waiting");
    nlReply(ctx, "a");
    assert.equal(state(), "replied");
    assert.equal(nlRow(ctx, "a").getAttribute("data-unread"), "true");
    ctx.layer.say("a", "thank you");
    assert.equal(state(), "waiting", "a new message of yours");
    buttonNamed(ctx, /^Resolve$/, ensureOpen(ctx, "a")).click();
    assert.equal(state(), "resolved");
    nlFilter(ctx, "Open").click();
    assert.deepEqual(nlIds(ctx), [], "a resolved note leaves the Open filter");
    assert.equal(nlControl(ctx).getAttribute("aria-expanded"), "true");
  });
});

describe("notes list: on the booted page", () => {
  it("shows the control on a booted page and goes to the slide of the chosen note through the page's deckGoTo", () => {
    /** Adversarial where: the list works only through mount with a stand-in goTo, so the page script
     *  boot wires (the browser and Obsidian alike) has no control, counts the wrong notes, or calls
     *  the page's own navigation with something other than the slide's id. */
    const state = JSON.stringify({
      saved: {
        notes: [
          { id: "f", kind: "note", anchor: { card_id: "c-finding", card: "Findings", quote: "" }, resolved: false, deleted: false, messages: [msg("human", "about the finding", 0)] },
          { id: "o", kind: "note", anchor: { card_id: "c-overview", card: "Overview", quote: "" }, resolved: false, deleted: false, messages: [msg("human", "about the overview", 1)] },
        ],
        draft: "",
      },
      sends: 0,
    });
    withBootedPage({ state }, (ctx) => {
      const control = bootButton(ctx, /^Notes \(2\)$/);
      assert.ok(control, 'the booted page has no "Notes (2)" button');
      assert.equal(control.getAttribute("aria-expanded"), "false");
      control.click();
      const panel = bootDescendants(ctx).find((e) => /(^|\s)cn-notes-panel(\s|$)/.test(e.getAttribute("class") || ""));
      assert.ok(panel && !kit.isHidden(panel), "the list did not open");
      const rows = kit.descendants(panel).filter((e) => e.localName === "button" && e.hasAttribute("data-row-note-id"));
      assert.deepEqual(rows.map((r) => r.getAttribute("data-row-note-id")), ["o", "f"], "the overview slide comes before the finding slide");
      rows[1].click();
      assert.deepEqual(ctx.goTo, ["slide-c-finding"]);
    });
  });
});

// ======================================================================
// notes list: defects the implementation can introduce (post-build)
// ======================================================================

const pbSaved = (ids, make) => nlSaved(ids.map(make));
const pbMsgs = (text) => [msg("human", text, 0)];
const pbShare = (y) => ({ x: 0.02, y, w: 0.3, h: 0.08 });
const pbPanelRows = (ctx) => {
  const panel = bootDescendants(ctx).find((e) => /(^|\s)cn-notes-panel(\s|$)/.test(e.getAttribute("class") || ""));
  return kit.descendants(panel).filter((e) => e.localName === "button" && e.hasAttribute("data-row-note-id")).map((r) => r.getAttribute("data-row-note-id"));
};

describe("notes list: post-build defects", () => {
  it("orders notes by the top of their mark on a slide the page does not show, as on the slide in view", () => {
    /** Adversarial where: a slide the page does not show measures every card at zero size, so every
     *  mark there has the same top and the rows fall back to the order of the notes file; two notes on
     *  one hidden card, the lower one written first, must still list the higher one first. */
    const low = { id: "low", kind: "note", anchor: { card_id: "c-finding", card: "Findings", quote: "", share: pbShare(0.7) }, resolved: false, deleted: false, messages: pbMsgs("the lower mark, written first") };
    const high = { id: "high", kind: "note", anchor: { card_id: "c-finding", card: "Findings", quote: "", share: pbShare(0.1) }, resolved: false, deleted: false, messages: pbMsgs("the higher mark, written second") };
    const state = JSON.stringify({ saved: { notes: [low, high], draft: "" }, sends: 0 });
    const hideOthers = (ctx, shown) => {
      // The page's own style gives a slide that is not on display no size at all.
      for (const card of ctx.doc.querySelectorAll("[data-card-id]")) {
        if (card.closest("[data-slide-id]").getAttribute("data-slide-id") !== shown) card._rect = { x: 0, y: 0, width: 0, height: 0 };
      }
      ctx.doc.dispatchEvent({ type: "deck:slide", detail: { id: shown }, bubbles: false });
    };
    for (const row of [{ name: "the slide of the notes is in view", hide: false }, { name: "the slide of the notes is not in view", hide: true }]) {
      withBootedPage({ state, current: "slide-c-overview" }, (ctx) => {
        if (row.hide) hideOthers(ctx, "slide-c-overview");
        bootButton(ctx, /^Notes \(2\)$/).click();
        assert.deepEqual(pbPanelRows(ctx), ["high", "low"], row.name);
      });
    }
  });

  it("keeps the focus on a row when a note joins the list before or after it", () => {
    /** Adversarial where: the list swaps every row out whenever the number of rows changes, so a
     *  reply that makes another note unread while you move along the Unread rows with the keyboard
     *  drops the focus to the page; both a row joining before the focused one and one after it. */
    for (const row of [{ name: "a row joins before the focused one", focus: "c", reply: "b", unread: ["a", "c"] }, { name: "a row joins after the focused one", focus: "a", reply: "c", unread: ["a"] }]) {
      const ctx = startLayer({ options: nlSaved([
        cliNote("a", "c1", "Latency budget", pbMsgs("one")),
        cliNote("b", "c2", "Rollout plan", pbMsgs("two")),
        cliNote("c", "c3", "Cold start risk", pbMsgs("three")),
      ]) });
      for (const id of row.unread) nlReply(ctx, id);
      nlOpen(ctx);
      nlFilter(ctx, "Unread").click();
      assert.deepEqual(nlIds(ctx), row.unread, row.name);
      const focused = nlRow(ctx, row.focus);
      focused.focus();
      nlReply(ctx, row.reply, "new answer", 1200);
      assert.equal(nlIds(ctx).length, row.unread.length + 1, `${row.name}: the new unread note is listed`);
      assert.ok(ctx.doc.activeElement === focused, `${row.name}: the focus left the row`);
    }
  });

  it("changes the text of the row that has the focus when a reply arrives, and keeps the focus", () => {
    /** Adversarial where: a row is refilled only when its words change, so a reply that leaves
     *  "Waiting on Compass" on the row you are standing on, or that drops the focus when it does
     *  change the row. */
    const ctx = startLayer({ options: nlSaved([cliNote("a", "c1", "Latency budget", pbMsgs("first")), cliNote("b", "c2", "Rollout plan", pbMsgs("second"))]) });
    nlOpen(ctx);
    const row = nlRow(ctx, "a");
    row.focus();
    assert.match(nlText(row), /Waiting on Compass/);
    nlReply(ctx, "a", "Compass answers");
    assert.ok(ctx.doc.activeElement === row, "the focus left the row");
    assert.ok(nlRow(ctx, "a") === row, "the row is a new element");
    assert.match(nlText(row), /Compass replied/);
    assert.match(kit.accName(row), /new reply/);
    assert.doesNotMatch(nlText(row), /Waiting on Compass/);
  });

  it("keeps the focus in the layer when the note of the focused row is deleted", () => {
    /** Adversarial where: deleting the note whose row has the focus removes the row and leaves the
     *  focus on the page body, so a keyboard user has to tab in from the top again. */
    const ctx = startLayer({ options: nlSaved([cliNote("a", "c1", "Latency budget", pbMsgs("first")), cliNote("b", "c2", "Rollout plan", pbMsgs("second"))]) });
    nlOpen(ctx);
    const thread = ensureOpen(ctx, "a");
    nlRow(ctx, "a").focus();
    buttonNamed(ctx, /^Delete note$/, thread).click();
    assert.deepEqual(nlIds(ctx), ["b"]);
    assert.equal(nlControl(ctx).textContent, "Notes (1)");
    assert.notEqual(ctx.doc.activeElement, ctx.doc.body, "the focus fell to the page body");
    assert.ok(nlPanel(ctx).contains(ctx.doc.activeElement) || nlBar(ctx).contains(ctx.doc.activeElement), "the focus is outside the toolbar and the list");
  });

  it("empties the Unread list when its last unread note is read, and leaves the count of notes alone", () => {
    /** Adversarial where: reading the last unread note on the page leaves its row in the Unread
     *  list, counts the filter wrongly, or lowers the count in the Notes (N) control; and the row
     *  comes back under All. */
    const ctx = startLayer({ options: nlSaved([cliNote("a", "c1", "Latency budget", pbMsgs("first")), cliNote("b", "c2", "Rollout plan", pbMsgs("second"))]) });
    nlReply(ctx, "a");
    nlOpen(ctx);
    nlFilter(ctx, "Unread").click();
    assert.deepEqual(nlIds(ctx), ["a"]);
    badgeOf(ctx, "a").click();
    assert.deepEqual(nlIds(ctx), [], "the read note stays in the Unread list");
    assert.equal(nlFilter(ctx, "Unread").getAttribute("aria-pressed"), "true");
    assert.match(kit.accName(nlFilter(ctx, "Unread")), /\b0\b/);
    assert.match(kit.accName(nlFilter(ctx, "All")), /\b2\b/);
    assert.equal(nlControl(ctx).textContent, "Notes (2)");
    nlFilter(ctx, "All").click();
    assert.deepEqual(nlIds(ctx), ["a", "b"]);
    assert.equal(nlRow(ctx, "a").getAttribute("data-unread"), null);
  });

  it("closes the list on Escape from a row or a filter, returns the focus to the control and leaves an open note open", () => {
    /** Adversarial where: Escape from inside the list does nothing, closes the list but leaves the
     *  focus in the hidden panel, leaves aria-expanded "true", or also closes the open note whose
     *  thread is on the page. */
    for (const from of ["a row", "a filter"]) {
      const ctx = startLayer({ options: nlSaved([cliNote("a", "c1", "Latency budget", pbMsgs("first")), cliNote("b", "c2", "Rollout plan", pbMsgs("second"))]) });
      ensureOpen(ctx, "b");
      nlOpen(ctx);
      const target = from === "a row" ? nlRow(ctx, "a") : nlFilter(ctx, "Open");
      target.focus();
      kit.key(ctx.doc.activeElement, "Escape");
      assert.ok(kit.isHidden(nlPanel(ctx)), `${from}: the list stayed open`);
      assert.equal(nlControl(ctx).getAttribute("aria-expanded"), "false", from);
      assert.ok(ctx.doc.activeElement === nlControl(ctx), `${from}: the focus is not on the control`);
      assert.ok(threadOf(ctx, "b"), `${from}: Escape closed the open note`);
    }
  });

  it("shows the words of a note, a card title and a reply as text, never as markup", () => {
    /** Adversarial where: a note that quotes HTML (an image with an onerror handler, a bold tag) is
     *  written into a row as markup, in the visible words or in the aria-label. */
    const page = layerPage();
    page.slides[0].cards[0].title = "<b>Latency</b> <i>budget</i>";
    const ctx = startLayer({ page, options: nlSaved([cliNote("a", "c1", "ignored", pbMsgs('<img src=x onerror="alert(1)"> and <b>bold</b> words'))]) });
    nlReply(ctx, "a", "<script>steal()</script> reply");
    const row = nlOpen(ctx) && nlRow(ctx, "a");
    const tags = kit.descendants(row).filter((e) => ["img", "b", "i", "script"].includes(e.localName));
    assert.deepEqual(tags.map((e) => e.localName), [], "markup was built from note text");
    assert.match(kit.visibleText(row), /<img src=x onerror="alert\(1\)"> and <b>bold<\/b>|<img src=x/);
    assert.match(kit.visibleText(row), /<b>Latency<\/b>/);
    assert.match(kit.accName(row), /<img src=x/);
  });

  it("lists 200 notes in slide order with the right count, and follows replies without slowing down", () => {
    /** Adversarial where: every refresh re-sorts, re-measures or rebuilds the whole list in a way
     *  that grows faster than the number of notes, or the count and order go wrong past a few rows. */
    const cards = [["c1", "Latency budget"], ["c2", "Rollout plan"], ["c3", "Cold start risk"]];
    const list = [];
    for (let i = 0; i < 200; i++) {
      const [cardId, title] = cards[(i * 7) % 3];
      list.push(cliNote(`n${i}`, cardId, title, pbMsgs(`note number ${i}`)));
    }
    const began = Date.now();
    const ctx = startLayer({ options: nlSaved(list) });
    nlOpen(ctx);
    assert.equal(nlControl(ctx).textContent, "Notes (200)");
    const ids = nlIds(ctx);
    assert.equal(ids.length, 200);
    const cardOfId = (id) => cards[(Number(id.slice(1)) * 7) % 3][0];
    assert.deepEqual(ids.map(cardOfId), [...ids.map(cardOfId)].sort(), "rows are not in slide order");
    for (let i = 0; i < 20; i++) nlReply(ctx, `n${i * 10}`, `answer ${i}`, 1100 + i);
    nlFilter(ctx, "Unread").click();
    assert.equal(nlIds(ctx).length, 20);
    assert.ok(Date.now() - began < 8000, `200 notes took ${Date.now() - began} ms`);
  });

  it("does not move the page to a slide that is gone when a removed note is chosen", () => {
    /** Adversarial where: a note whose card is gone still carries its old slide id, and choosing its
     *  row sends the page and the layer to that id, so the marks of the slide in view all hide. */
    const gone = { id: "gone", kind: "note", anchor: { slide_id: "s-gone", card_id: "c-gone", card: "Removed card", quote: "" }, resolved: false, deleted: false, messages: pbMsgs("about a card the revision dropped") };
    const ctx = startLayer({ options: nlSaved([cliNote("a", "c1", "Latency budget", pbMsgs("on the slide in view")), gone]) });
    assert.equal(nlControl(ctx).textContent, "Notes (2)");
    nlOpen(ctx);
    assert.equal(nlRow(ctx, "gone").getAttribute("data-state"), "removed");
    nlRow(ctx, "gone").click();
    assert.ok(!ctx.goToLog.includes("s-gone"), `goTo was called with ${JSON.stringify(ctx.goToLog)}`);
    assert.ok(!kit.isHidden(badgeOf(ctx, "a").parentNode || badgeOf(ctx, "a")), "the marks of the slide in view were hidden");
  });

  it("puts the list after its control in the tab order", () => {
    /** Adversarial where: the open list sits before the toolbar in the document, so Tab from the
     *  Notes control skips it and only Shift+Tab reaches the rows. */
    const ctx = startLayer({ options: nlSaved([cliNote("a", "c1", "Latency budget", pbMsgs("first"))]) });
    nlOpen(ctx);
    const order = everything(ctx);
    const control = order.indexOf(nlControl(ctx));
    for (const stop of [nlFilter(ctx, "All"), nlRow(ctx, "a")]) {
      assert.ok(order.indexOf(stop) > control, `${kit.accName(stop)} comes before the Notes control in the document`);
    }
  });

  it("opens the thread of a resolved note on another slide and goes to its slide", () => {
    /** Adversarial where: a resolved note, which the page no longer outlines, is listed but choosing
     *  it neither goes to its slide nor opens its thread. */
    const ctx = startLayer({ options: nlSaved([cliNote("a", "c1", "Latency budget", pbMsgs("on slide one")), cliNote("r", "c3", "Cold start risk", pbMsgs("done"), { resolved: true })]) });
    nlOpen(ctx);
    nlRow(ctx, "r").click();
    assert.deepEqual(ctx.goToLog, ["s2"]);
    assert.ok(threadOf(ctx, "r"), "the thread of the resolved note did not open");
  });
});

function answerField(doc, id, choices) {
  const set = doc.createElement("fieldset");
  set.setAttribute("data-answer-id", id);
  for (const value of choices) {
    const label = doc.createElement("label");
    const radio = doc.createElement("input");
    radio.setAttribute("type", "radio");
    radio.setAttribute("name", `answer-${id}`);
    radio.setAttribute("value", value);
    radio.value = value;
    radio.checked = false;
    label.appendChild(radio);
    label.appendChild(doc.createTextNode(value));
    set.appendChild(label);
  }
  const area = doc.createElement("textarea");
  area.setAttribute("aria-label", `Your words on ${id}`);
  set.appendChild(area);
  return set;
}
function startAnswerLayer(saved = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  for (const [id, choices] of [["q1", ["yes", "no", "not-sure"]], ["q1.g1", ["right", "wrong", "not-sure"]]]) {
    root.appendChild(answerField(doc, id, choices));
  }
  const clock = kit.makeClock(T0, 1000);
  const host = kit.makeHost();
  const page = layerPage();
  const layer = notes().mount({ doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, saved, widgets: require("../compass-review/widgets/index.js").builtIns });
  return { doc, root, host, layer };
}
const answerSet = (ctx, id) => ctx.doc.querySelectorAll("[data-answer-id]").find((e) => e.getAttribute("data-answer-id") === id);
const radiosOf = (set) => set.querySelectorAll("input").filter((e) => e.getAttribute("type") === "radio");
function chooseRadio(ctx, id, value) {
  const radios = radiosOf(answerSet(ctx, id));
  for (const r of radios) r.checked = r.value === value;
  const picked = radios.find((r) => r.value === value);
  for (const type of ["click", "input", "change"]) picked.dispatchEvent({ type, bubbles: true });
}
const typeInto = (ctx, id, text) => kit.type(answerSet(ctx, id).querySelector("textarea"), text);
const lastAnswer = (ctx, id) => {
  const sent = ctx.host.of("widget").filter((m) => m.record.id === id).pop();
  return sent && { ...sent.record };
};

describe("layer: answers on questions and guesses", () => {
  it("says Saved of a note or an answer only when that one is stored", () => {
    /** Adversarial where: the notes and the answers count their saves together, so an answer stored
     *  after a refused save of notes shows the notes as saved, or notes an answer that was refused. */
    const ctx = startAnswerLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    const drawn = ctx.host.last("notes").rev;
    typeInto(ctx, "q1", "an answer");
    const said = ctx.host.of("widget").pop().rev;
    const states = () => [threadOf(ctx, id), answerSet(ctx, "q1")].map((e) => e.getAttribute("data-save"));
    assert.deepEqual(states(), ["unsaved", "unsaved"]);
    ctx.layer.receive({ type: "saved", rev: said });
    assert.deepEqual(states(), ["unsaved", "saved"]);
    typeInto(ctx, "q1", "another");
    ctx.layer.say(id, "words");
    ctx.layer.receive({ type: "saved", rev: ctx.host.last("notes").rev });
    assert.deepEqual(states(), ["saved", "unsaved"], `${drawn}`);
  });

  it("posts the whole answer as the reader types and as the reader chooses, keeping the other half", () => {
    /** Adversarial where: typing posts only the text and loses the chosen word, choosing posts only
     *  the word and loses the typed text, a text with a line break or a quote is changed on the way,
     *  or an answer is posted under the id of the other field. */
    const ctx = startAnswerLayer();
    typeInto(ctx, "q1", "first\nline \"quoted\" na\u00efve");
    let m = lastAnswer(ctx, "q1");
    assert.equal(m.type, "answer");
    assert.equal(m.text, "first\nline \"quoted\" na\u00efve");
    assert.ok(m.choice === "-" || m.choice === "" || m.choice === undefined, `choice ${m.choice}`);
    chooseRadio(ctx, "q1", "no");
    m = lastAnswer(ctx, "q1");
    assert.equal(m.choice, "no");
    assert.equal(m.text, "first\nline \"quoted\" na\u00efve");
    typeInto(ctx, "q1", "second");
    m = lastAnswer(ctx, "q1");
    assert.deepEqual([m.choice, m.text], ["no", "second"]);
    assert.equal(lastAnswer(ctx, "q1.g1"), undefined, "the guess was not touched");
    chooseRadio(ctx, "q1.g1", "wrong");
    m = lastAnswer(ctx, "q1.g1");
    assert.deepEqual([m.choice, m.text], ["wrong", ""]);
    assert.equal(lastAnswer(ctx, "q1").choice, "no");
  });

  it("shows the stored answer after a reload and posts nothing for it", () => {
    /** Adversarial where: a reload shows empty fields so the next keystroke posts a text that drops the
     *  stored choice, the stored choice is drawn on the wrong radio or on two, an answer for an id the
     *  page does not hold throws, or mounting itself posts an answer. */
    const saved = {
      answers: {
        q1: { choice: "yes", text: "stored\nwords \"q\"", about: "Which layout?", at: "2026-01-05T10:00:00+00:00" },
        "q1.g1": { choice: null, text: "only text", about: "the disk was idle", at: "2026-01-05T10:00:01+00:00" },
        "gone.g9": { choice: "right", text: "no field", about: "x", at: "2026-01-05T10:00:02+00:00" },
      },
    };
    const ctx = startAnswerLayer(saved);
    const q1 = radiosOf(answerSet(ctx, "q1"));
    assert.deepEqual(q1.map((r) => [r.value, !!r.checked]), [["yes", true], ["no", false], ["not-sure", false], ["other", false]]);
    assert.equal(answerSet(ctx, "q1").querySelector("textarea").value, "stored\nwords \"q\"");
    assert.deepEqual(radiosOf(answerSet(ctx, "q1.g1")).map((r) => !!r.checked), [false, false, false]);
    assert.equal(answerSet(ctx, "q1.g1").querySelector("textarea").value, "only text");
    assert.deepEqual(ctx.host.of("widget"), []);
    typeInto(ctx, "q1", "stored words, more");
    assert.deepEqual([lastAnswer(ctx, "q1").choice, lastAnswer(ctx, "q1").text], ["yes", "stored words, more"]);
  });
});

// ---- a finished review ----
// A review the person finished with Done is closed. The host tells the layer in
// two ways: the mount option `finished: true` (the page's state block carries
// `finished`, which `boot` passes on) and the host message `{ type: "finished" }`
// sent to an open page. Under either the layer draws "Review finished", Send, the
// Note / Good / Bad modes and any review Done control are off or gone, and a mark
// or a message drawn afterwards does nothing.
describe("layer: a finished review", () => {
  const finNotes = () => [cliNote("n1", "c1", "Latency budget", [msg("human", "first", 0)])];
  const finSaved = (extra = {}) => ({ saved: { notes: finNotes(), draft: "", status: null, tour: [] }, ...extra });
  const offOrGone = (ctx, pattern) => kit.descendants(ctx.doc.body)
    .filter((e) => (e.localName === "button" || e.getAttribute("role") === "button") && !kit.isHidden(e) && pattern.test(kit.accName(e)))
    .every(isOff);
  const finished = (ctx) => pageText(ctx).includes("Review finished");
  const everyControlOff = (ctx, label) => {
    assert.ok(offOrGone(ctx, /^Send to Compass/), `${label}: Send is on`);
    assert.ok(offOrGone(ctx, /^Done\b/), `${label}: a Done control is on`);
    for (const mode of ["Note", "Good", "Bad"]) assert.ok(offOrGone(ctx, new RegExp(`^${mode}$`)), `${label}: the ${mode} mode is on`);
  };

  it("draws Review finished and switches Send and Done off, from the mount option and from the host message", () => {
    /** Adversarial where: the layer learns of the finish only on a reload (an open page keeps Send on
     *  and takes a note into a closed review), only through one of the two ways the host tells it, a
     *  review that is not finished already says it is or has Send off, or the finished layer hides the
     *  notes the person wrote. */
    const control = startLayer({ options: finSaved() });
    assert.ok(!finished(control), "an open review says it is finished");
    assert.ok(!isOff(sendButton(control)), "Send is off on an open review");
    const unset = startLayer({ options: finSaved({ finished: false }) });
    assert.ok(!finished(unset) && !isOff(sendButton(unset)), "finished: false counts as finished");
    const rows = {
      "the mount option": () => startLayer({ options: finSaved({ finished: true }) }),
      "the host message": () => {
        const ctx = startLayer({ options: finSaved() });
        ctx.layer.receive({ type: "finished" });
        return ctx;
      },
    };
    for (const [name, make] of Object.entries(rows)) {
      const ctx = make();
      assert.ok(finished(ctx), `${name}: ${pageText(ctx)}`);
      everyControlOff(ctx, name);
      assert.ok(badgeOf(ctx, "n1"), `${name}: the note is still drawn`);
      if (hasButton(ctx, /^Send to Compass/)) sendButton(ctx).click();
      assert.equal(ctx.host.of("send").length, 0, `${name}: a press on Send wrote a send`);
    }
  });

  it("does nothing when a mark is drawn or a message is written after the review is finished", () => {
    /** Adversarial where: drawing still saves a note into a closed review (the service refuses it and
     *  the page shows a note that was never saved), a message on an existing note is posted, a throw
     *  leaves the layer half drawn, or a later Compass status of done turns Send back on. */
    const ctx = startLayer({ options: finSaved() });
    ctx.layer.receive({ type: "finished" });
    const marks = badges(ctx).length;
    const posted = ctx.host.of("notes").length;
    assert.doesNotThrow(() => ctx.layer.draw({ cardId: "c1", area: AREA.mid, kind: "note" }));
    assert.doesNotThrow(() => ctx.layer.draw({ cardId: "c2", area: AREA.c2text, kind: "bad" }));
    assert.doesNotThrow(() => ctx.layer.say("n1", "one more thought"));
    assert.equal(badges(ctx).length, marks, "a badge was added");
    assert.equal(ctx.host.of("notes").length, posted, "a notes message was posted");
    assert.equal(ctx.host.of("draft").filter((d) => d.text !== "").length, 0, "a draft was posted");
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Ready", step: null, of: null } });
    ctx.layer.receive({ type: "replies", notes: [replyTo("n1", [msg("compass", "answered", 5)])] });
    assert.ok(finished(ctx), "a later status or reply removed Review finished");
    everyControlOff(ctx, "after a later status");
  });

  it("starts finished from the saved state and posts nothing while mounting", () => {
    /** Adversarial where: mounting a finished review posts a notes, draft or tour message (a write the
     *  service refuses on every reload), or a half-typed draft in the file makes the finished layer post
     *  the draft again. */
    const ctx = startLayer({ options: finSaved({ finished: true, saved: { notes: finNotes(), draft: "half typed", draft_note: "n1", status: null, tour: [] } }) });
    assert.ok(finished(ctx));
    for (const type of ["notes", "draft", "send", "tour"]) assert.deepEqual(ctx.host.of(type), [], type);
  });
});

// ---- a finished review: the parts only the implementation shows ----
describe("layer: a finished review, answers and tour", () => {
  const SAVED_ANSWERS = {
    q1: { choice: "yes", text: "stored words", about: "Which layout?", at: "2026-01-05T10:00:00+00:00" },
  };
  function startFinishable(options = {}) {
    const doc = new kit.FakeDocument();
    const root = doc.createElement("div");
    doc.body.appendChild(root);
    for (const [id, choices] of [["q1", ["yes", "no", "not-sure"]], ["q1.g1", ["right", "wrong", "not-sure"]]]) {
      root.appendChild(answerField(doc, id, choices));
    }
    const clock = kit.makeClock(T0, 1000);
    const host = kit.makeHost();
    const page = layerPage();
    const saved = { notes: [cliNote("n1", "c1", "Latency budget", [msg("human", "first", 0)])], draft: "", status: null, tour: [], answers: SAVED_ANSWERS };
    const layer = notes().mount({ doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, saved, ...options });
    return { doc, root, host, layer };
  }
  const allFieldsOff = (ctx) => ["q1", "q1.g1"].every((id) => {
    const set = answerSet(ctx, id);
    return isOff(set.querySelector("textarea")) && radiosOf(set).every(isOff);
  });

  it("switches every answer field off and posts no answer after the review is finished, by option or by message", () => {
    /** Adversarial where: the answer fields of the questions and guesses stay on in a finished review
     *  (the reader types words that the service refuses and the page shows as saved), only the fields
     *  that held a stored answer are switched off, or the handler still posts when the field fires. */
    const rows = {
      "the mount option": () => startFinishable({ finished: true }),
      "the host message": () => {
        const ctx = startFinishable();
        assert.ok(!allFieldsOff(ctx), "an open review has its answer fields off");
        ctx.layer.receive({ type: "finished" });
        return ctx;
      },
    };
    for (const [name, make] of Object.entries(rows)) {
      const ctx = make();
      assert.ok(allFieldsOff(ctx), `${name}: an answer field is still on`);
      chooseRadio(ctx, "q1", "no");
      typeInto(ctx, "q1", "late words");
      chooseRadio(ctx, "q1.g1", "wrong");
      typeInto(ctx, "q1.g1", "late guess");
      assert.deepEqual(ctx.host.of("widget"), [], `${name}: an answer was posted`);
    }
  });

  it("ends a running tour when the review is finished and a later status or reply starts nothing again", () => {
    /** Adversarial where: the tour stays on the page of a closed review, ends but is started again by
     *  the next done status or a later reply, Send is turned on again by a done status, or ending the
     *  tour posts a seen mark to a review that refuses it. */
    const notesList = [cliNote("n1", "c1", "Latency budget", [msg("human", "too low", 0)]), cliNote("n2", "c3", "Cold start risk", [msg("human", "name the gate", 1)])];
    const steps = [{ note: "n2", text: "The card now names the gate." }, { note: "n1", text: "The target moved to 400 ms." }];
    const ctx = startLayer({ options: { saved: { notes: notesList, draft: "", status: null, tour: [] } } });
    sendButton(ctx).click();
    ctx.layer.receive({ type: "status", status: { state: "working", text: "Reading", step: null, of: null } });
    ctx.layer.receive({ type: "tour", steps });
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Ready for your review", step: null, of: null } });
    assert.match(pageText(ctx), /step 1 of 2/i, "the tour did not start");
    const postedBefore = ["notes", "send", "draft", "tour", "answer", "widget"].map((t) => ctx.host.of(t).length);
    ctx.layer.receive({ type: "finished" });
    assert.doesNotMatch(pageText(ctx), /step \d+ of \d+/i, "the tour is still on the page");
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Ready again", step: null, of: null } });
    ctx.layer.receive({ type: "tour", steps });
    ctx.layer.receive({ type: "replies", notes: [replyTo("n1", [msg("compass", "answered", 5)])] });
    assert.doesNotMatch(pageText(ctx), /step \d+ of \d+/i, "a later status or tour started the tour again");
    assert.ok(isOff(sendButton(ctx)), "Send is on again");
    assert.ok(pageText(ctx).includes("Review finished"));
    assert.deepEqual(["notes", "send", "draft", "tour", "answer", "widget"].map((t) => ctx.host.of(t).length), postedBefore, "something was posted after the finish");
  });
});

// ======================================================================
// answers post-build: what the layer measures around an answer field
// ======================================================================

// The fixture deck page with an answer field after the text of the card `c-overview`.
const ANSWER_FIELD_HTML = '<fieldset class="answer" data-answer-id="c-overview" data-about="Which layout?"><legend>Your answer</legend>'
  + '<label class="choice"><input type="radio" name="answer-c-overview" value="yes"><span>Yes</span></label>'
  + '<label class="choice"><input type="radio" name="answer-c-overview" value="no"><span>No</span></label>'
  + '<textarea name="answer-c-overview-text" aria-label="Your words on: Which layout?"></textarea></fieldset>';
const DECK_WITH_ANSWER = DECK_HTML.replace(/(<article data-card-id="c-overview"[\s\S]*?)(<\/div><\/article>)/, `$1${ANSWER_FIELD_HTML}$2`);

describe("answers post-build: the card text a note anchors to", () => {
  it("keeps the anchor of a note on the last words of a card when its answer field holds 2000 typed characters and a longer legend", () => {
    /** Adversarial where: the words of the answer field (the legend, the choice labels, the text typed
     *  into the textarea) are counted in the card's measured text, so the context window of a note on
     *  the last words of the card changes the moment the reader types and the note turns ambiguous or
     *  moves to other words. */
    assert.notEqual(DECK_WITH_ANSWER, DECK_HTML, "the answer field was not injected into the fixture page");
    const doc = new kit.FakeDocument();
    installPage(doc, DECK_WITH_ANSWER, { state: "{}" });
    const listeners = {};
    const win = {
      listeners,
      addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
      deckCurrent: () => "slide-c-overview",
      deckGoTo() {},
    };
    const ctx = { doc, win, handlers: [], host: kit.makeHost() };
    ctx.host.listen = (handler) => ctx.handlers.push(handler);
    const saved = ["document", "window", "NodeFilter"].map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]);
    Object.assign(globalThis, { document: doc, window: win, NodeFilter: { SHOW_TEXT: 4 } });
    try {
      notes().boot(ctx.host);
      const card = bootModelCard("c-overview");
      const last = spanOf(card.runs.slice(-3).map((r) => r.box));
      const before = bootDraw(ctx, last).anchor;
      assert.equal(before.card_id, "c-overview");
      const set = doc.querySelectorAll("[data-answer-id]").find((e) => e.getAttribute("data-answer-id") === "c-overview");
      const area = set.querySelector("textarea");
      area.appendChild(doc.createTextNode("typed words ".repeat(170)));
      set.appendChild(doc.createTextNode("more words ".repeat(180)));
      set.querySelector("legend").appendChild(doc.createTextNode(" and a much longer legend than before"));
      for (const fn of listeners.resize || []) fn({ type: "resize" });
      const after = bootDraw(ctx, last).anchor;
      assert.deepEqual(after, before, "the anchor on the same words changed after the reader typed");
      const posted = ctx.host.last("notes").notes;
      assert.equal(posted.length, 2);
      assert.deepEqual(posted[0].anchor, before, "the first note's anchor was rewritten by the refresh");
    } finally {
      for (const [k, d] of saved) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; }
    }
  });
});

// ======================================================================
// Placing a note panel: placePanel, the open panel's controls and the host's bottom strip
// ======================================================================

const VIEW = { x: 0, y: 0, w: 1252, h: 931 };
const MARGIN = 8;
const hit = (a, b) => Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > 0 && Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > 0;
const insideView = (r, view = VIEW, inset = 0) => r.x >= view.x && r.y >= view.y && r.x + r.w <= view.x + view.w && r.y + r.h <= view.y + view.h - inset;

describe("placePanel: a pure choice of place for a panel", () => {
  const PANEL = { w: 416, h: 300 };

  it("puts the panel below its anchor, left edges together, when nothing else is in the way", () => {
    /** Adversarial where: a placement that centres, or hugs a corner, or sits beside the anchor even
     *  when the free room below it is plain, so a note opens far from the mark it belongs to. */
    const anchor = { x: 200, y: 100, w: 90, h: 30 };
    const spot = notes().placePanel({ anchor, size: PANEL, viewport: VIEW, reserved: [] });
    assert.equal(spot.x, 200);
    assert.equal(spot.y, 100 + 30 + 8);
    assert.equal(spot.overlap, 0);
  });

  it("keeps clear of each reserved rectangle wherever it sits, and of the anchor", () => {
    /** Adversarial where: one reserved rectangle (toolbar, deck navigation, notes list) is read from a
     *  position the placement does not test, so the panel lands on it; or the panel lands on its own
     *  marker. Every spot is tried: below the anchor, above it, beside it, at each edge. */
    const anchor = { x: 500, y: 400, w: 120, h: 40 };
    const spots = {
      "just below the anchor": { x: 400, y: 450, w: 600, h: 80 },
      "just above the anchor": { x: 400, y: 80, w: 600, h: 300 },
      "right of the anchor": { x: 640, y: 380, w: 300, h: 200 },
      "left of the anchor": { x: 60, y: 380, w: 420, h: 200 },
      "the top band": { x: 0, y: 0, w: 1252, h: 120 },
      "the bottom band": { x: 300, y: 840, w: 650, h: 80 },
    };
    for (const [name, rect] of Object.entries(spots)) {
      const spot = notes().placePanel({ anchor, size: PANEL, viewport: VIEW, reserved: [rect] });
      assert.ok(!hit(spot, rect), `${name}: the panel ${JSON.stringify(spot)} covers ${JSON.stringify(rect)}`);
      assert.ok(!hit(spot, anchor), `${name}: the panel covers its anchor`);
      assert.ok(insideView(spot), `${name}: the panel leaves the viewport`);
      assert.equal(spot.overlap, 0, name);
    }
  });

  it("keeps clear of several reserved rectangles at once", () => {
    /** Adversarial where: the placement dodges the first reserved rectangle into the second, so the panel
     *  clears the toolbar but lands on the deck's navigation. */
    const anchor = { x: 300, y: 200, w: 100, h: 30 };
    const reserved = [
      { x: 0, y: 0, w: 1252, h: 60 },
      { x: 0, y: 60, w: 1252, h: 50 },
      { x: 250, y: 238, w: 700, h: 120 },
      { x: 300, y: 850, w: 650, h: 70 },
    ];
    const spot = notes().placePanel({ anchor, size: PANEL, viewport: VIEW, reserved });
    for (const r of reserved) assert.ok(!hit(spot, r), `the panel covers ${JSON.stringify(r)}`);
    assert.ok(!hit(spot, anchor));
    assert.ok(insideView(spot));
  });

  it("flips above the anchor when the anchor sits at the bottom of the viewport", () => {
    /** Adversarial where: the panel is always put below its anchor, so a note near the foot of the page
     *  has its field and its Add message button below the visible area where they cannot be clicked. */
    const anchor = { x: 100, y: 880, w: 90, h: 30 };
    const spot = notes().placePanel({ anchor, size: PANEL, viewport: VIEW, reserved: [] });
    assert.ok(spot.y + spot.h <= anchor.y, `the panel runs ${spot.y} to ${spot.y + spot.h}, over the anchor at ${anchor.y}`);
    assert.ok(insideView(spot));
  });

  it("keeps a panel taller than the viewport inside it by cutting its height", () => {
    /** Adversarial where: the panel keeps the height of its content, so a long thread runs past the
     *  bottom and the composer at its foot is out of reach; the cut height lets the list scroll inside. */
    const spot = notes().placePanel({ anchor: { x: 100, y: 300, w: 90, h: 30 }, size: { w: 416, h: 5000 }, viewport: VIEW, reserved: [] });
    assert.ok(spot.h <= VIEW.h - 2 * MARGIN, `the panel is ${spot.h} high in a viewport ${VIEW.h} high`);
    assert.ok(insideView(spot));
  });

  it("keeps a panel wider than the viewport inside it", () => {
    /** Adversarial where: a narrow window leaves the panel's right edge, with its buttons, off screen. */
    const spot = notes().placePanel({ anchor: { x: 100, y: 300, w: 90, h: 30 }, size: { w: 416, h: 200 }, viewport: { x: 0, y: 0, w: 300, h: 600 }, reserved: [] });
    assert.ok(spot.x >= 0 && spot.x + spot.w <= 300);
  });

  it("never enters the bottom inset", () => {
    /** Adversarial where: the host's bottom strip is subtracted from nothing, so a panel opened at the
     *  foot of the page puts its composer under the host's annotation toolbar. */
    for (const y of [100, 600, 800, 880, 925]) {
      const spot = notes().placePanel({ anchor: { x: 100, y, w: 90, h: 30 }, size: PANEL, viewport: VIEW, bottomInset: 72, reserved: [] });
      assert.ok(spot.y + spot.h <= VIEW.h - 72, `anchor at ${y}: the panel ends at ${spot.y + spot.h}`);
    }
    const tall = notes().placePanel({ anchor: { x: 100, y: 300, w: 90, h: 30 }, size: { w: 416, h: 5000 }, viewport: VIEW, bottomInset: 72, reserved: [] });
    assert.ok(tall.y + tall.h <= VIEW.h - 72, "a tall panel ends inside the inset");
  });

  it("cuts the panel to a free gap between the reserved rectangles when no spot holds it whole", () => {
    /** Adversarial where: the panel is only ever moved at full height, so a short viewport whose nav sits at
     *  the top and toolbar at the foot leaves it on the toolbar, composer under it, although a free band
     *  between them holds a shorter panel. The geometry is a frame 1252 by 535 with the deck navigation
     *  across the top 140px and the toolbar at x 313 to 939, y 449 to 525. */
    const view = { x: 0, y: 0, w: 1252, h: 535 };
    const nav = { x: 0, y: 0, w: 1252, h: 140 };
    const dock = { x: 313, y: 449, w: 626, h: 76 };
    const anchor = { x: 100, y: 160, w: 90, h: 30 };
    const spot = notes().placePanel({ anchor, size: { w: 416, h: 380 }, viewport: view, reserved: [nav, dock] });
    assert.ok(!hit(spot, nav), `the panel ${JSON.stringify(spot)} covers the navigation`);
    assert.ok(!hit(spot, dock), `the panel ${JSON.stringify(spot)} covers the toolbar`);
    assert.ok(!hit(spot, anchor), "the panel covers its anchor");
    assert.ok(insideView(spot, view), JSON.stringify(spot));
    assert.equal(spot.overlap, 0);
    assert.ok(spot.h >= 180 && spot.h < 380, `the panel is ${spot.h} high`);
  });

  it("cuts the panel to the gap beside the toolbar when the panel is pushed to the right edge", () => {
    /** Adversarial where: the cut is tried only for the spot nearest the anchor, so a panel clamped to the
     *  right edge (x 828 to 1244) over the toolbar's right end keeps its full height and its overlap. */
    const view = { x: 0, y: 0, w: 1252, h: 535 };
    const nav = { x: 0, y: 0, w: 1252, h: 140 };
    const dock = { x: 313, y: 449, w: 626, h: 76 };
    const anchor = { x: 1100, y: 160, w: 90, h: 30 };
    const spot = notes().placePanel({ anchor, size: { w: 416, h: 380 }, viewport: view, reserved: [nav, dock] });
    assert.ok(!hit(spot, nav) && !hit(spot, dock) && !hit(spot, anchor), JSON.stringify(spot));
    assert.equal(spot.overlap, 0);
    assert.ok(spot.h >= 180);
  });

  it("prefers a panel that fits whole to a cut one, and the less cut of two cut ones", () => {
    /** Adversarial where: the cut candidates win a tie they should lose, so a roomy viewport hands out
     *  short panels, or a tall gap is passed over for a shorter one. */
    const roomy = notes().placePanel({ anchor: { x: 100, y: 100, w: 90, h: 30 }, size: { w: 416, h: 300 }, viewport: VIEW, reserved: [{ x: 600, y: 0, w: 100, h: 400 }] });
    assert.equal(roomy.h, 300);
    const view = { x: 0, y: 0, w: 500, h: 700 };
    const bands = [{ x: 0, y: 200, w: 500, h: 20 }, { x: 0, y: 480, w: 500, h: 20 }];
    const spot = notes().placePanel({ anchor: null, size: { w: 416, h: 600 }, viewport: view, reserved: bands });
    for (const band of bands) assert.ok(!hit(spot, band), JSON.stringify(spot));
    assert.ok(spot.h >= 244, `the panel was cut to ${spot.h} when a 244 high gap is free`);
  });

  it("does not cut a panel below the minimum height", () => {
    /** Adversarial where: a gap too short to show the thread and the composer is taken, so the panel is a
     *  sliver; the panel falls back to the least overlap at its full height instead. */
    const view = { x: 0, y: 0, w: 500, h: 400 };
    const bands = [{ x: 0, y: 0, w: 500, h: 100 }, { x: 0, y: 250, w: 500, h: 150 }];
    const spot = notes().placePanel({ anchor: null, size: { w: 416, h: 300 }, viewport: view, reserved: bands });
    assert.equal(spot.h, 300);
    assert.ok(spot.overlap > 0);
  });

  it("cuts a panel only as far as the room asks and leaves a short panel its own height", () => {
    /** Adversarial where: the minimum height is applied as a floor to a panel shorter than it, which grows
     *  the panel, or as the cut height. */
    const view = { x: 0, y: 0, w: 500, h: 400 };
    const spot = notes().placePanel({ anchor: null, size: { w: 300, h: 120 }, viewport: view, reserved: [{ x: 0, y: 0, w: 500, h: 380 }] });
    assert.ok(spot.h <= 120);
  });

  it("keeps a cut panel out of the bottom inset", () => {
    /** Adversarial where: the gap below the last reserved rectangle runs to the viewport's edge, into the
     *  host's strip. */
    const view = { x: 0, y: 0, w: 1252, h: 931 };
    const bar = { x: 0, y: 300, w: 1252, h: 300 };
    const spot = notes().placePanel({ anchor: null, size: { w: 416, h: 900 }, viewport: view, bottomInset: 72, reserved: [bar] });
    assert.ok(spot.y + spot.h <= 931 - 72, JSON.stringify(spot));
  });

  it("falls back to the least weighted overlap when no spot is free", () => {
    /** Adversarial where: when every spot is covered the placement gives up and returns the first one, or
     *  adds overlaps up without their weights, so the panel lands on the costly rectangle. */
    const view = { x: 0, y: 0, w: 400, h: 200 };
    const cheap = { x: 0, y: 0, w: 200, h: 200 };
    const costly = { x: 200, y: 0, w: 200, h: 200, weight: 3 };
    const spot = notes().placePanel({ anchor: null, size: { w: 100, h: 50 }, viewport: view, reserved: [costly, cheap] });
    assert.ok(!hit(spot, costly), `the panel covers the costly rectangle: ${JSON.stringify(spot)}`);
    assert.equal(spot.overlap, 100 * 50);
    const swapped = notes().placePanel({ anchor: null, size: { w: 100, h: 50 }, viewport: view, reserved: [{ ...cheap, weight: 3 }, { ...costly, weight: 1 }] });
    assert.ok(!hit(swapped, cheap), "the weights did not decide the spot");
  });

  it("covers the toolbar before it covers its own marker when it must cover one", () => {
    /** Adversarial where: the anchor counts for no more than a toolbar, so in a viewport with no free room
     *  the panel hides the marker that opens and closes it. */
    const view = { x: 0, y: 0, w: 420, h: 170 };
    const anchor = { x: 10, y: 10, w: 100, h: 30 };
    const toolbar = { x: 0, y: 40, w: 420, h: 130 };
    const spot = notes().placePanel({ anchor, size: { w: 300, h: 120 }, viewport: view, reserved: [toolbar] });
    assert.ok(!hit(spot, anchor), `the panel covers the marker: ${JSON.stringify(spot)}`);
  });

  it("ignores reserved entries that are empty or not rectangles", () => {
    /** Adversarial where: a toolbar not yet laid out (no width), a missing entry or a NaN corner is
     *  treated as a wall, so the panel runs from a rectangle that is not there. */
    const anchor = { x: 200, y: 100, w: 90, h: 30 };
    const clean = notes().placePanel({ anchor, size: PANEL, viewport: VIEW, reserved: [] });
    const dirty = notes().placePanel({ anchor, size: PANEL, viewport: VIEW, reserved: [null, undefined, { x: 0, y: 0, w: 0, h: 0 }, { x: NaN, y: 0, w: 10, h: 10 }, { x: 150, y: 130, w: 0, h: 500 }, "bar"] });
    assert.deepEqual(dirty, clean);
  });

  it("leaves the panel just below its anchor when the viewport has no area", () => {
    /** Adversarial where: a layer not yet measured (zero size) clamps the panel to a zero box, so its
     *  place is lost; the panel stays below its anchor until a size is known. */
    const spot = notes().placePanel({ anchor: { x: 200, y: 100, w: 90, h: 30 }, size: PANEL, viewport: { x: 0, y: 0, w: 0, h: 0 }, reserved: [] });
    assert.deepEqual([spot.x, spot.y, spot.w, spot.h], [200, 138, 416, 300]);
  });

  it("clamps an anchor that lies partly outside the viewport", () => {
    /** Adversarial where: a mark scrolled half off screen puts the panel at a negative coordinate. */
    for (const anchor of [{ x: -60, y: -20, w: 90, h: 30 }, { x: 1230, y: 910, w: 90, h: 30 }]) {
      const spot = notes().placePanel({ anchor, size: PANEL, viewport: VIEW, reserved: [] });
      assert.ok(insideView(spot), JSON.stringify(spot));
    }
  });

  it("follows a viewport that is not at the origin", () => {
    /** Adversarial where: the viewport's own offset is dropped, so a scrolled page places panels in the
     *  part of the layer that is above the visible window. */
    const view = { x: 0, y: 2000, w: 1252, h: 931 };
    const spot = notes().placePanel({ anchor: { x: 100, y: 2850, w: 90, h: 30 }, size: PANEL, viewport: view, reserved: [] });
    assert.ok(insideView(spot, view), JSON.stringify(spot));
  });
});

describe("hostBottomInset: the strip a host draws over the page", () => {
  const CLAUDE = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Claude/0.14.2 Chrome/130.0.0.0 Electron/33.0.0 Safari/537.36";
  const CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36";

  it("is 72 for a user agent that names the Claude desktop app and 0 for any other", () => {
    /** Adversarial where: the pattern matches any agent with the word Claude (a crawler) or no agent
     *  with a version, so a plain browser loses its bottom 72px or the desktop app keeps none. */
    assert.equal(notes().hostBottomInset(CLAUDE), 72);
    assert.equal(notes().hostBottomInset(CHROME), 0);
    assert.equal(notes().hostBottomInset("ClaudeBot/1.0"), 0);
    assert.equal(notes().hostBottomInset("Claude/ unversioned"), 0);
    assert.equal(notes().hostBottomInset(""), 0);
  });

  it("looks at every agent given and ignores values that are not text", () => {
    /** Adversarial where: only the first agent is read, so the top window's agent (the one that names the
     *  host when the page sits in a frame) is missed; or a null from a window with no navigator throws. */
    assert.equal(notes().hostBottomInset([CHROME, CLAUDE]), 72);
    assert.equal(notes().hostBottomInset([CLAUDE, CHROME]), 72);
    assert.equal(notes().hostBottomInset([CHROME, null, undefined, 42, {}]), 0);
    assert.equal(notes().hostBottomInset([]), 0);
    assert.equal(notes().hostBottomInset(undefined), 0);
    assert.equal(notes().hostBottomInset(null), 0);
  });
});

// ---- the open panel on a page ----
const CLAUDE_AGENT = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko) Claude/0.14.2 Chrome/130.0.0.0 Electron/33.0.0 Safari/537.36";
const PLAIN_AGENT = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36";
const rectOfElement = (el) => ({ x: el._rect.x, y: el._rect.y, w: el._rect.width, h: el._rect.height });
const threadElements = (ctx) => everything(ctx).filter((e) => e.getAttribute("role") === "comment");
const toolbarOf = (ctx) => everything(ctx).find((e) => e.getAttribute("role") === "toolbar");
const dockOf = (ctx) => everything(ctx).find((e) => e.getAttribute("class") === "cn-dock");
const layerEl = (ctx) => everything(ctx).find((e) => e.getAttribute("class") === "cn-layer");
const windowOf = (agent, top) => {
  const win = { innerWidth: 1252, innerHeight: 931, navigator: { userAgent: agent || PLAIN_AGENT } };
  win.top = top || win;
  return win;
};
// A layer of 1252 by 931 whose panels are 416 wide and `height` high once measured.
function placedLayer(extra = {}, height = 300) {
  const ctx = startLayer({ view: extra.view || windowOf(), options: { slide: "s1", ...(extra.options || {}) } });
  layerEl(ctx)._rect = { x: 0, y: 0, width: 1252, height: 931 };
  ctx.panelHeight = height;
  return ctx;
}
// The panel of a note as a rectangle, sized as a browser would measure it.
function panelRect(ctx, id) {
  const thread = threadElements(ctx).find((e) => e.getAttribute("data-note-id") === id);
  assert.ok(thread && !kit.isHidden(thread), `the panel of ${id} is not shown`);
  return { x: parseFloat(thread.style.left), y: parseFloat(thread.style.top), w: 416, h: ctx.panelHeight };
}
function measurePanels(ctx) {
  for (const t of threadElements(ctx)) t._rect = { x: 0, y: 0, width: 416, height: ctx.panelHeight };
  ctx.layer.refresh();
}
// A note over card c2 (y 420 to 820 on slide s1) with a first message; its panel is open and measured.
function openedNote(ctx, area) {
  const id = writeNote(ctx, "c2", area, "a note about the rollout");
  measurePanels(ctx);
  ensureOpen(ctx, id);
  measurePanels(ctx);
  return id;
}
function closeNoteFor(ctx, id) { if (threadOf(ctx, id)) badgeOf(ctx, id).click(); }

describe("layer: an open panel is placed against its marker, the toolbar and the deck navigation", () => {
  it("never covers its own marker, whatever part of the page the mark sits on", () => {
    /** Adversarial where: the panel is put at the mark's left edge in front of the mark, so the badge that
     *  closes it is under the panel and the human cannot minimize or close the note. */
    for (const area of [{ x: 40, y: 450, w: 90, h: 30 }, { x: 560, y: 450, w: 90, h: 30 }, { x: 300, y: 700, w: 90, h: 30 }, { x: 40, y: 790, w: 90, h: 30 }]) {
      const ctx = placedLayer();
      const id = openedNote(ctx, area);
      const panel = panelRect(ctx, id);
      const mark = ctx.layer.markBox(id);
      assert.ok(!hit(panel, mark), `mark ${JSON.stringify(mark)} lies under the panel ${JSON.stringify(panel)}`);
      const badgeStrip = { x: mark.x - 2, y: mark.y - 28, w: 96, h: 26 };
      assert.ok(!hit(panel, badgeStrip), `the badge ${JSON.stringify(badgeStrip)} lies under the panel ${JSON.stringify(panel)}`);
    }
  });

  it("avoids the badge as the browser measured it", () => {
    /** Adversarial where: the placement trusts its own estimate of the badge, so a wider badge (a long label
     *  such as "Resolved: content removed") sits under the panel. */
    const ctx = placedLayer();
    const id = writeNote(ctx, "c2", { x: 40, y: 450, w: 90, h: 30 }, "words");
    badgeOf(ctx, id)._rect = { x: 38, y: 420, width: 400, height: 28 };
    measurePanels(ctx);
    ensureOpen(ctx, id);
    measurePanels(ctx);
    const panel = panelRect(ctx, id);
    assert.ok(!hit(panel, { x: 38, y: 420, w: 400, h: 28 }), JSON.stringify(panel));
  });

  it("opens inside the viewport with its composer visible when the mark is at the foot of the page", () => {
    /** Adversarial where: the panel opens below a mark near the bottom, so its Add message button is under
     *  the fold and cannot be clicked. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 790, w: 90, h: 30 });
    const panel = panelRect(ctx, id);
    assert.ok(panel.y >= 0 && panel.y + panel.h <= 931, `the panel runs ${panel.y} to ${panel.y + panel.h} in a viewport 931 high`);
    const mark = ctx.layer.markBox(id);
    assert.ok(panel.y + panel.h <= mark.y, "the panel is above the mark");
  });

  it("gives the panel a height limit that fits the viewport so its thread scrolls inside it", () => {
    /** Adversarial where: a panel with a long thread keeps its natural height past the window, with the
     *  composer beyond reach; the limit lets the message list scroll while the composer stays. */
    const ctx = placedLayer({}, 2000);
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    const thread = threadOf(ctx, id);
    const limit = parseFloat(thread.style.maxHeight);
    assert.ok(limit > 0 && limit <= 931 - 2 * 8, `max-height ${thread.style.maxHeight}`);
    const composer = kit.descendants(thread).find((e) => e.getAttribute("class") === "cn-composer");
    assert.ok(composer && composer.contains(textareaOf(ctx, id)), "the field is in the composer");
    assert.ok(kit.descendants(composer).some((e) => e.localName === "button" && /^Add message/.test(kit.accName(e))), "Add message is in the composer");
    assert.ok(!composer.contains(kit.descendants(thread).find((e) => e.getAttribute("class") === "cn-list")), "the message list is outside the composer so it scrolls on its own");
  });

  it("avoids the toolbar", () => {
    /** Adversarial where: the toolbar (Note, Good, Bad, Notes, Hide marks) is fixed at the foot of the
     *  window and the panel opens under it, so it covers the field the human is typing in. */
    const ctx = placedLayer();
    const bar = toolbarOf(ctx);
    bar._rect = { x: 300, y: 860, width: 650, height: 56 };
    const id = openedNote(ctx, { x: 320, y: 600, w: 90, h: 30 });
    const panel = panelRect(ctx, id);
    assert.ok(!hit(panel, rectOfElement(bar)), `the panel ${JSON.stringify(panel)} covers the toolbar`);
  });

  it("avoids the toolbar and the notes list opened above it", () => {
    /** Adversarial where: the open notes list, which grows above the toolbar, is not part of the toolbar's
     *  rectangle, so a panel opens under the list. */
    const ctx = placedLayer();
    toolbarOf(ctx)._rect = { x: 300, y: 860, width: 650, height: 56 };
    const list = everything(ctx).find((e) => e.getAttribute("class") === "cn-notes-panel");
    list._rect = { x: 300, y: 520, width: 608, height: 330 };
    const id = writeNote(ctx, "c2", { x: 320, y: 440, w: 90, h: 30 }, "words");
    buttonNamed(ctx, /^Notes \(\d+\)$/).click();
    measurePanels(ctx);
    ensureOpen(ctx, id);
    measurePanels(ctx);
    const panel = panelRect(ctx, id);
    assert.ok(!hit(panel, rectOfElement(list)), `the panel ${JSON.stringify(panel)} covers the notes list`);
    assert.ok(!hit(panel, rectOfElement(toolbarOf(ctx))));
  });

  it("avoids the deck's navigation controls the page names", () => {
    /** Adversarial where: a panel opened near the top covers the slide count and the slide links, so the
     *  human cannot move on from the slide. */
    const holder = {};
    const ctx = placedLayer({ options: { avoid: () => holder.nav || [] } });
    const deckBar = ctx.doc.createElement("div");
    deckBar._rect = { x: 0, y: 0, width: 1252, height: 56 };
    const slides = ctx.doc.createElement("nav");
    slides._rect = { x: 0, y: 56, width: 1252, height: 44 };
    holder.nav = [deckBar, slides];
    const id = openedNote(ctx, { x: 40, y: 140, w: 90, h: 30 });
    const panel = panelRect(ctx, id);
    assert.ok(!hit(panel, rectOfElement(deckBar)) && !hit(panel, rectOfElement(slides)), `the panel ${JSON.stringify(panel)} covers the navigation`);
  });

  it("avoids a navigation element that appears after the layer was mounted", () => {
    /** Adversarial where: the navigation is read once at mount, so a bar the page draws later, or one that
     *  grows when the window narrows, is not avoided. */
    const holder = { nav: [] };
    const ctx = placedLayer({ options: { avoid: () => holder.nav } });
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    const before = panelRect(ctx, id);
    const late = ctx.doc.createElement("div");
    late._rect = { x: before.x, y: before.y, width: 500, height: 120 };
    holder.nav = [late];
    ctx.layer.reposition();
    assert.ok(!hit(panelRect(ctx, id), rectOfElement(late)), "the panel stayed under the bar that appeared");
  });

  it("survives an avoid function that throws or returns nothing", () => {
    /** Adversarial where: a page whose navigation lookup fails breaks every redraw of the layer. */
    for (const avoid of [() => { throw new Error("no navigation"); }, () => null, () => undefined]) {
      const ctx = placedLayer({ options: { avoid } });
      const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
      assert.ok(panelRect(ctx, id));
    }
  });

  it("places panels against the viewport of a scrolled page, not the whole layer", () => {
    /** Adversarial where: the layer is taller than the window, so a mark below the fold keeps its panel
     *  below the fold too; the viewport sits where the page is scrolled to. */
    const ctx = placedLayer();
    layerEl(ctx)._rect = { x: 0, y: -400, width: 1252, height: 3000 };
    const id = writeNote(ctx, "c2", { x: 40, y: 790, w: 90, h: 30 }, "words");
    measurePanels(ctx);
    ensureOpen(ctx, id);
    measurePanels(ctx);
    const panel = panelRect(ctx, id);
    assert.ok(panel.y >= 400 && panel.y + panel.h <= 400 + 931, `the panel runs ${panel.y} to ${panel.y + panel.h}; the window shows 400 to 1331 of the layer`);
  });
});

describe("layer: an open panel in a short frame", () => {
  it("is cut to the band between the deck navigation and the toolbar and keeps its composer in view", () => {
    /** Adversarial where: in a frame 1252 by 535 the panel keeps its measured height of 380px, lands on the
     *  toolbar and has its composer under it; the cut height is set on the panel so its thread scrolls. */
    const win = windowOf();
    win.innerHeight = 535;
    const nav = { _rect: { x: 0, y: 0, width: 1252, height: 140 } };
    const holder = { nav: [] };
    const ctx = startLayer({ view: win, options: { slide: "s1", avoid: () => holder.nav } });
    layerEl(ctx)._rect = { x: 0, y: 0, width: 1252, height: 535 };
    const deckBar = ctx.doc.createElement("div");
    deckBar._rect = nav._rect;
    holder.nav = [deckBar];
    toolbarOf(ctx)._rect = { x: 313, y: 449, width: 626, height: 76 };
    ctx.panelHeight = 380;
    const id = openedNote(ctx, { x: 100, y: 160, w: 90, h: 30 });
    const thread = threadOf(ctx, id);
    const panel = { x: parseFloat(thread.style.left), y: parseFloat(thread.style.top), w: 416, h: parseFloat(thread.style.maxHeight) };
    assert.ok(!hit(panel, rectOfElement(deckBar)), `the panel ${JSON.stringify(panel)} covers the navigation`);
    assert.ok(!hit(panel, rectOfElement(toolbarOf(ctx))), `the panel ${JSON.stringify(panel)} covers the toolbar`);
    assert.ok(panel.h >= 180 && panel.h < 380, `the height limit is ${panel.h}`);
    assert.ok(panel.y + panel.h <= 535, "the composer is below the frame");
  });

  it("gets its full height back when the room returns", () => {
    /** Adversarial where: a height limit set for a cramped moment stays on the panel after the toolbar moves
     *  away, so the panel stays short in a roomy window. */
    const win = windowOf();
    win.innerHeight = 535;
    const ctx = startLayer({ view: win, options: { slide: "s1" } });
    layerEl(ctx)._rect = { x: 0, y: 0, width: 1252, height: 535 };
    toolbarOf(ctx)._rect = { x: 0, y: 300, width: 1252, height: 140 };
    ctx.panelHeight = 380;
    const id = openedNote(ctx, { x: 100, y: 450, w: 90, h: 30 });
    const cut = parseFloat(threadOf(ctx, id).style.maxHeight);
    assert.ok(cut < 380, `the panel was not cut: ${cut}`);
    toolbarOf(ctx)._rect = { x: 0, y: 0, width: 0, height: 0 };
    ctx.layer.reposition();
    ctx.layer.reposition();
    assert.ok(parseFloat(threadOf(ctx, id).style.maxHeight) > cut, "the limit stayed at the cramped height");
  });
});

describe("layer: the host's bottom strip", () => {
  it("lifts the toolbar above the strip when the page's user agent names the Claude desktop app", () => {
    /** Adversarial where: the toolbar stays at the foot of the window, under the host's annotation toolbar,
     *  so Note, Good and Bad cannot be clicked. */
    const ctx = placedLayer({ options: { userAgents: [CLAUDE_AGENT] } });
    assert.equal(dockOf(ctx).style.bottom, "84px");
    const plain = placedLayer({ options: { userAgents: [PLAIN_AGENT] } });
    assert.ok(!dockOf(plain).style.bottom, `a plain browser's toolbar was moved to ${dockOf(plain).style.bottom}`);
  });

  it("reads the agent of the page's own window", () => {
    /** Adversarial where: only a mount option is read, so the real page (which passes none) never
     *  detects the host. */
    const ctx = placedLayer({ view: windowOf(CLAUDE_AGENT) });
    assert.equal(dockOf(ctx).style.bottom, "84px");
  });

  it("keeps the toolbar and the panels at the window's edge when the page sits in a frame", () => {
    /** Adversarial where: a frame of the host's review bar (which already keeps the bottom strip clear)
     *  is given the strip again, so the toolbar is lifted into the middle of a short frame; the host's
     *  agent is named by the frame's own window and by the top window alike. */
    for (const [name, win] of [
      ["the frame's agent names the host", windowOf(CLAUDE_AGENT, windowOf(CLAUDE_AGENT))],
      ["only the top window names the host", windowOf(PLAIN_AGENT, windowOf(CLAUDE_AGENT))],
    ]) {
      const ctx = placedLayer({ view: win });
      assert.ok(!dockOf(ctx).style.bottom, `${name}: the toolbar was lifted to ${dockOf(ctx).style.bottom}`);
      const id = openedNote(ctx, { x: 40, y: 790, w: 90, h: 30 });
      assert.ok(parseFloat(threadOf(ctx, id).style.maxHeight) > 931 - 72 - 16, `${name}: the panel keeps out of a strip`);
    }
  });

  it("treats a page whose top window cannot be read as a frame", () => {
    /** Adversarial where: a frame of another origin throws when its top window is read, and the layer either
     *  never mounts or takes the unreadable top for the page itself and lifts the toolbar. */
    const win = windowOf(PLAIN_AGENT);
    Object.defineProperty(win, "top", { get() { throw new Error("SecurityError"); } });
    const ctx = placedLayer({ view: win });
    assert.ok(toolbarOf(ctx));
    assert.ok(!dockOf(ctx).style.bottom);
    const host = windowOf(CLAUDE_AGENT);
    Object.defineProperty(host, "top", { get() { throw new Error("SecurityError"); } });
    assert.ok(!dockOf(placedLayer({ view: host })).style.bottom, "an unreadable top window was taken for the page's own");
  });

  it("applies the strip in a top window and not in a frame, with the same agent", () => {
    /** Adversarial where: the frame check is a stub that answers yes for every window, or no for every one. */
    const top = windowOf(CLAUDE_AGENT);
    assert.equal(dockOf(placedLayer({ view: top })).style.bottom, "84px");
    const framed = windowOf(CLAUDE_AGENT, top);
    assert.ok(!dockOf(placedLayer({ view: framed })).style.bottom);
    assert.ok(!dockOf(placedLayer({ view: framed, options: { userAgents: [CLAUDE_AGENT] } })).style.bottom, "an agent option lifted a framed page's toolbar");
  });

  it("goes on when a window has no navigator", () => {
    /** Adversarial where: a window stand-in with no navigator throws while the agents are collected. */
    const ctx = placedLayer({ view: { innerWidth: 1252, innerHeight: 931 } });
    assert.ok(toolbarOf(ctx));
  });

  it("keeps panels, and so every composer, out of the strip", () => {
    /** Adversarial where: the toolbar is lifted but a panel opened at the foot of the page still ends in the
     *  bottom 72px, so its composer sits under the host's toolbar. */
    const ctx = placedLayer({ options: { userAgents: [CLAUDE_AGENT] } });
    for (const area of [{ x: 40, y: 790, w: 90, h: 30 }, { x: 40, y: 450, w: 90, h: 30 }]) {
      const id = openedNote(ctx, area);
      const panel = panelRect(ctx, id);
      assert.ok(panel.y + panel.h <= 931 - 72, `the panel ends at ${panel.y + panel.h}, inside the bottom strip that begins at ${931 - 72}`);
      assert.ok(parseFloat(threadOf(ctx, id).style.maxHeight) <= 931 - 72 - 16, "the height limit leaves the strip");
      closeNoteFor(ctx, id);
    }
  });

  it("gives a plain browser the whole window", () => {
    /** Adversarial where: the strip applies everywhere, so a plain browser loses 72px at the bottom. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    assert.ok(parseFloat(threadOf(ctx, id).style.maxHeight) > 931 - 72 - 16);
  });
});

describe("layer: the open panel's minimize control", () => {
  it("has a Minimize button in the header that hides the panel and keeps the marker", () => {
    /** Adversarial where: the only way to close a note is the marker, which a panel can cover, so the human
     *  cannot get rid of a panel; or minimizing deletes or resolves the note. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    const thread = threadOf(ctx, id);
    const head = kit.descendants(thread).find((e) => e.getAttribute("class") === "cn-head");
    const minimize = kit.descendants(head).find((e) => e.localName === "button" && /Minimize/.test(kit.accName(e)));
    assert.ok(minimize, "no Minimize button in the header");
    assert.ok(!kit.isHidden(minimize));
    const posts = ctx.host.of("notes").length;
    minimize.click();
    assert.equal(threadOf(ctx, id), null, "the panel is still open");
    assert.equal(expanded(ctx, id), "false");
    assert.ok(!kit.isHidden(badgeOf(ctx, id)), "the marker is gone");
    assert.equal(ctx.host.of("notes").length, posts, "minimizing saved a change to the note");
    assert.equal(savedNote(ctx, id).resolved, false);
    assert.equal(savedNote(ctx, id).deleted, false);
  });

  it("is outside the message list so it stays visible however long the thread is", () => {
    /** Adversarial where: the control sits in the scrolling list or the composer, so a long thread scrolls
     *  it away or a sticky composer hides it. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    for (let i = 0; i < 30; i++) ctx.layer.say(id, `message ${i}`);
    const thread = threadOf(ctx, id);
    const minimize = kit.descendants(thread).find((e) => e.getAttribute("class") === "cn-minimize");
    assert.ok(minimize);
    for (const scroller of kit.descendants(thread).filter((e) => ["cn-list", "cn-composer"].includes(e.getAttribute("class")))) {
      assert.ok(!scroller.contains(minimize), `Minimize sits in ${scroller.getAttribute("class")}`);
    }
  });

  it("reopens from the marker and closes from the marker", () => {
    /** Adversarial where: the marker opens a panel but never closes it again. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    assert.equal(expanded(ctx, id), "true");
    badgeOf(ctx, id).click();
    assert.equal(expanded(ctx, id), "false");
    assert.equal(threadOf(ctx, id), null);
    badgeOf(ctx, id).click();
    assert.equal(expanded(ctx, id), "true");
    assert.ok(threadOf(ctx, id));
  });

  it("moves focus to the marker after minimizing so the keyboard is not left on a hidden control", () => {
    /** Adversarial where: the focused button is hidden with the panel, so the next key press goes nowhere. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    kit.descendants(threadOf(ctx, id)).find((e) => e.getAttribute("class") === "cn-minimize").click();
    assert.equal(ctx.doc.activeElement, badgeOf(ctx, id));
  });

  it("still minimizes in a finished review", () => {
    /** Adversarial where: finishing a review disables every button of the panel, Minimize included, so a
     *  panel opened before the finish cannot be put away. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    ctx.layer.receive({ type: "finished" });
    const minimize = kit.descendants(threadOf(ctx, id)).find((e) => e.getAttribute("class") === "cn-minimize");
    assert.ok(!isOff(minimize));
    minimize.click();
    assert.equal(threadOf(ctx, id), null);
  });
});

describe("layer: the open panel's kind switch", () => {
  const kindSelect = (ctx, id) => kit.descendants(threadOf(ctx, id)).find((e) => e.getAttribute("class") === "cn-kind-select");
  const choose = (select, value) => { select.value = value; select.dispatchEvent({ type: "change", bubbles: true }); };

  it("shows the note's kind and lists note, good, bad and research", () => {
    /** Adversarial where: the switch always starts on Note, so a Good note reads as a Note and the next
     *  change is made from the wrong state. */
    const ctx = placedLayer();
    const id = writeNote(ctx, "c2", { x: 40, y: 450, w: 90, h: 30 }, "words", "good");
    ensureOpen(ctx, id);
    const select = kindSelect(ctx, id);
    assert.ok(select, "no kind switch in the panel");
    assert.equal(select.value, "good");
    assert.deepEqual(kit.descendants(select).filter((e) => e.localName === "option").map((e) => e.getAttribute("value")), ["note", "good", "bad", "research"]);
    assert.ok(kit.accName(select).trim().length > 0, "the switch has no name");
  });

  it("saves the new kind through the notes message and restyles the marker and the panel", () => {
    /** Adversarial where: the change only recolours the page and is lost on reload, or the marker keeps
     *  the old colour until the next unrelated redraw. */
    const ctx = placedLayer();
    const id = writeNote(ctx, "c2", { x: 40, y: 450, w: 90, h: 30 }, "words");
    ensureOpen(ctx, id);
    const posts = ctx.host.of("notes").length;
    choose(kindSelect(ctx, id), "bad");
    assert.equal(ctx.host.of("notes").length, posts + 1, "one save for one change");
    assert.equal(savedNote(ctx, id).kind, "bad");
    assert.equal(badgeOf(ctx, id).getAttribute("data-kind"), "bad");
    assert.equal(badgeOf(ctx, id).parentNode.getAttribute("data-kind"), "bad");
    assert.equal(threadOf(ctx, id).getAttribute("data-kind"), "bad");
    assert.match(badgeOf(ctx, id).getAttribute("aria-label"), /\(Bad\)/);
    choose(kindSelect(ctx, id), "good");
    assert.equal(savedNote(ctx, id).kind, "good");
    assert.equal(kindSelect(ctx, id).value, "good");
  });

  it("keeps the note's messages, anchor and state when the kind changes", () => {
    /** Adversarial where: the save rebuilds the note from the kind alone and loses what it said or where it
     *  sat. */
    const ctx = placedLayer();
    const id = writeNote(ctx, "c2", { x: 40, y: 450, w: 90, h: 30 }, "the first words");
    ctx.layer.say(id, "and some more");
    const before = savedNote(ctx, id);
    ensureOpen(ctx, id);
    choose(kindSelect(ctx, id), "good");
    const after = savedNote(ctx, id);
    assert.deepEqual({ ...after, kind: "note" }, before);
  });

  it("does not save when the same kind is chosen again or the value is not a kind", () => {
    /** Adversarial where: every change event posts a save, or a value outside the three kinds is written
     *  to the notes file. */
    const ctx = placedLayer();
    const id = writeNote(ctx, "c2", { x: 40, y: 450, w: 90, h: 30 }, "words", "good");
    ensureOpen(ctx, id);
    const posts = ctx.host.of("notes").length;
    choose(kindSelect(ctx, id), "good");
    choose(kindSelect(ctx, id), "urgent");
    choose(kindSelect(ctx, id), "");
    assert.equal(ctx.host.of("notes").length, posts);
    assert.equal(savedNote(ctx, id).kind, "good");
    assert.equal(kindSelect(ctx, id).value, "good", "the switch shows a value that is not the note's kind");
  });

  it("changes the kind through the layer's setKind call, and ignores unknown and finished notes", () => {
    /** Adversarial where: the call throws on a note that is gone or writes after the review is closed. */
    const ctx = placedLayer();
    const id = writeNote(ctx, "c2", { x: 40, y: 450, w: 90, h: 30 }, "words");
    ctx.layer.setKind(id, "bad");
    assert.equal(savedNote(ctx, id).kind, "bad");
    const posts = ctx.host.of("notes").length;
    assert.doesNotThrow(() => ctx.layer.setKind("n99", "good"));
    assert.doesNotThrow(() => ctx.layer.setKind(id, "weird"));
    assert.doesNotThrow(() => ctx.layer.setKind(id, undefined));
    assert.equal(ctx.host.of("notes").length, posts);
    ensureOpen(ctx, id);
    ctx.layer.receive({ type: "finished" });
    ctx.layer.setKind(id, "good");
    assert.equal(ctx.host.of("notes").length, posts, "a finished review took a change");
    assert.equal(kindSelect(ctx, id).disabled, true);
  });

  it("does not change a deleted note", () => {
    /** Adversarial where: a note deleted on the page is given a kind and written back as it was. */
    const ctx = placedLayer();
    const id = writeNote(ctx, "c2", { x: 40, y: 450, w: 90, h: 30 }, "words");
    ensureOpen(ctx, id);
    buttonNamed(ctx, /^Delete note/).click();
    const posts = ctx.host.of("notes").length;
    ctx.layer.setKind(id, "good");
    assert.equal(ctx.host.of("notes").length, posts);
  });

  it("starts a stored note on its stored kind", () => {
    /** Adversarial where: the switch reads the kind from the draw call only, so a note loaded from the file
     *  shows Note whatever it is. */
    const stored = [{ ...cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)]), kind: "bad" }];
    const ctx = placedLayer({ options: { saved: { notes: stored, draft: "", status: null, tour: [] } } });
    ensureOpen(ctx, "n1");
    assert.equal(kindSelect(ctx, "n1").value, "bad");
  });
});

describe("layer: the deck's keyboard navigation with a panel open", () => {
  it("lets arrow, page and Home keys on the panel's controls and on the panel reach the page", () => {
    /** Adversarial where: the panel stops key events from leaving it, so with a panel open and the focus not
     *  in a text field the deck cannot be moved with the keyboard and the human is stuck on a slide. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    const seen = [];
    ctx.doc.addEventListener("keydown", (ev) => seen.push([ev.key, ev.target.localName, ev.defaultPrevented]));
    const thread = threadOf(ctx, id);
    const minimize = kit.descendants(thread).find((e) => e.getAttribute("class") === "cn-minimize");
    for (const target of [minimize, thread, kit.descendants(thread).find((e) => e.getAttribute("class") === "cn-kind-select"), buttonNamed(ctx, /^Add message/, thread)]) {
      for (const name of ["ArrowRight", "ArrowLeft", "PageDown", "PageUp", "Home", "End"]) {
        seen.length = 0;
        kit.key(target, name);
        assert.equal(seen.length, 1, `${name} on a ${target.localName} did not reach the page`);
        assert.equal(seen[0][2], false, `${name} on a ${target.localName} was cancelled`);
      }
    }
  });

  it("lets the keys through from the marker too, and closes a panel on Escape without leaking it", () => {
    /** Adversarial where: the marker swallows the arrow keys, or Escape both closes the panel and moves the
     *  deck. */
    const ctx = placedLayer();
    const id = openedNote(ctx, { x: 40, y: 450, w: 90, h: 30 });
    const seen = [];
    ctx.doc.addEventListener("keydown", (ev) => seen.push(ev.key));
    kit.key(badgeOf(ctx, id), "ArrowRight");
    assert.deepEqual(seen, ["ArrowRight"]);
    seen.length = 0;
    kit.key(threadOf(ctx, id), "Escape");
    assert.equal(threadOf(ctx, id), null);
    assert.deepEqual(seen, [], "Escape reached the page");
  });
});

describe("boot: panels on the deck page", () => {
  const sizeBootLayer = (ctx) => {
    const layer = bootDescendants(ctx).find((e) => e.getAttribute("class") === "cn-layer");
    layer._rect = { x: 0, y: 0, width: 1252, height: 931 };
    Object.assign(ctx.win, { innerWidth: 1252, innerHeight: 931, navigator: { userAgent: PLAIN_AGENT }, top: ctx.win });
    ctx.doc.defaultView = ctx.win;
    return layer;
  };
  const fire = (ctx, type) => { for (const fn of ctx.win.listeners[type] || []) fn({ type }); };
  const openPanel = (ctx) => {
    const card = bootModelCard("c-overview");
    bootDraw(ctx, spanOf(card.runs.slice(0, 3).map((r) => r.box)));
    for (const t of bootDescendants(ctx).filter((e) => e.getAttribute("role") === "comment")) t._rect = { x: 0, y: 0, width: 416, height: 260 };
    fire(ctx, "resize");
    const thread = bootDescendants(ctx).find((e) => e.getAttribute("role") === "comment" && !kit.isHidden(e));
    assert.ok(thread, "no panel is open");
    return thread;
  };
  const rectOfThread = (thread) => ({ x: parseFloat(thread.style.left), y: parseFloat(thread.style.top), w: 416, h: 260 });

  it("keeps a panel off the deck bar and the slide links the page draws", () => {
    /** Adversarial where: boot gives the layer no way to find the page's navigation, so a panel opened near
     *  the top covers the slide numbers and the human is stuck on the slide. */
    withBootedPage({}, (ctx) => {
      sizeBootLayer(ctx);
      const deckBar = bootDescendants(ctx).find((e) => e.getAttribute("class") === "deck-bar");
      const slideNav = bootDescendants(ctx).find((e) => e.localName === "nav" && e.getAttribute("class") === "slides");
      assert.ok(deckBar && slideNav, "the fixture page has no deck bar or slide navigation");
      deckBar._rect = { x: 0, y: 0, width: 1252, height: 56 };
      slideNav._rect = { x: 0, y: 56, width: 1252, height: 44 };
      const panel = rectOfThread(openPanel(ctx));
      assert.ok(!hit(panel, rectOfElement(deckBar)), `the panel ${JSON.stringify(panel)} covers the deck bar`);
      assert.ok(!hit(panel, rectOfElement(slideNav)), `the panel ${JSON.stringify(panel)} covers the slide links`);
    });
  });

  it("places panels again when the page scrolls", () => {
    /** Adversarial where: the toolbar is fixed to the window while the layer scrolls with the page, so a
     *  panel placed clear of the toolbar ends under it after a scroll and stays there. */
    withBootedPage({}, (ctx) => {
      sizeBootLayer(ctx);
      const thread = openPanel(ctx);
      const before = rectOfThread(thread);
      const bar = bootDescendants(ctx).find((e) => e.getAttribute("role") === "toolbar");
      bar._rect = { x: before.x, y: before.y, width: 500, height: 80 };
      assert.ok((ctx.win.listeners.scroll || []).length > 0, "boot listens for no scroll");
      fire(ctx, "scroll");
      const after = rectOfThread(thread);
      assert.ok(!hit(after, rectOfElement(bar)), `after a scroll the panel ${JSON.stringify(after)} is under the toolbar`);
    });
  });
});

// ======================================================================
// A verdict on a whole card: good or bad, then how sure.
// ======================================================================
describe("layer: a verdict on each card", () => {
  const TITLES = { c1: "Latency budget", c2: "Rollout plan", c3: "Cold start risk" };
  const groupOf = (ctx, cardId) => {
    const found = kit.descendants(ctx.doc.body).find((e) => e.getAttribute("aria-label") === `Verdict on ${TITLES[cardId]}`);
    assert.ok(found, `no verdict control on ${cardId}`);
    return found;
  };
  const markOf = (ctx, cardId, kind) => buttonNamedIn(groupOf(ctx, cardId), new RegExp(`^Mark this card ${kind}$`));
  const sureOf = (ctx, cardId, word) => buttonNamedIn(groupOf(ctx, cardId), new RegExp(`^${word}$`));
  function buttonNamedIn(scope, pattern) {
    const found = kit.descendants(scope).find((e) => e.localName === "button" && pattern.test(kit.accName(e)));
    assert.ok(found, `no button named ${pattern}`);
    return found;
  }
  const pressed = (b) => b.getAttribute("aria-pressed") === "true";
  const liveNotes = (ctx) => lastNotes(ctx).filter((n) => !n.deleted);
  const wholeCard = { x: 0, y: 0, w: 1, h: 1 };

  it("saves one note on the whole card when good is pressed, seeded with one human message holding the verdict word", () => {
    /** Adversarial where: the verdict anchors to a quote or an element, the share is not the whole
     *  card, a second press makes a second note, the kind is saved as a plain note, or the button does
     *  not say it is pressed. */
    const ctx = startLayer({ options: { icons: ICONS } });
    markOf(ctx, "c1", "good").click();
    const notes = liveNotes(ctx);
    assert.equal(notes.length, 1);
    assert.equal(notes[0].kind, "good");
    assert.deepEqual(notes[0].messages.map((m) => [m.author, m.text]), [["human", "good"]]);
    assert.equal(notes[0].anchor.card_id, "c1");
    assert.equal(notes[0].anchor.card, "Latency budget");
    assert.equal(notes[0].anchor.element_id, null);
    assert.equal(notes[0].anchor.quote, "");
    assert.deepEqual(notes[0].anchor.share, wholeCard);
    assert.deepEqual([pressed(markOf(ctx, "c1", "good")), pressed(markOf(ctx, "c1", "bad"))], [true, false]);
    assert.equal(openThreads(ctx).length, 1, "the thread opens for a comment");
  });

  it("hides the confidence choices until a verdict is given", () => {
    /** Adversarial where: sure, maybe and guess are offered on a card with no verdict. */
    const ctx = startLayer();
    const sure = sureOf(ctx, "c1", "sure");
    assert.ok(kit.isHidden(sure), "hidden before a verdict");
    markOf(ctx, "c1", "bad").click();
    assert.ok(!kit.isHidden(sureOf(ctx, "c1", "sure")), "shown after a verdict");
  });

  it("changes the kind of the same note when the other verdict is pressed", () => {
    /** Adversarial where: a change of verdict creates a second note, deletes and recreates the note
     *  under a new id, or leaves the old button pressed. */
    const ctx = startLayer();
    markOf(ctx, "c1", "good").click();
    const id = liveNotes(ctx)[0].id;
    markOf(ctx, "c1", "bad").click();
    const notes = lastNotes(ctx);
    assert.equal(notes.length, 1);
    assert.equal(notes[0].id, id);
    assert.equal(notes[0].kind, "bad");
    assert.deepEqual([pressed(markOf(ctx, "c1", "good")), pressed(markOf(ctx, "c1", "bad"))], [false, true]);
  });

  it("sets the confidence as a field of the note, changes it in place, clears it on a second press, and adds no message", () => {
    /** Adversarial where: a confidence press adds a message to the thread, a change keeps the old word
     *  pressed, a second press of the pressed word leaves it set or sets another, the cleared state is
     *  not saved (so the file keeps the old word), or the time of the change is not after the seed. */
    const ctx = startLayer();
    markOf(ctx, "c1", "good").click();
    const shown = () => ["sure", "maybe", "guess"].map((w) => pressed(sureOf(ctx, "c1", w)));
    sureOf(ctx, "c1", "sure").click();
    let note = liveNotes(ctx)[0];
    assert.deepEqual(note.messages.map((m) => [m.author, m.text]), [["human", "good"]]);
    assert.equal(note.confidence, "sure");
    assert.ok(note.confidence_at > note.messages[0].at, "the change is stamped after the seed");
    assert.deepEqual(shown(), [true, false, false]);
    sureOf(ctx, "c1", "maybe").click();
    note = liveNotes(ctx)[0];
    assert.deepEqual([note.confidence, note.messages.length], ["maybe", 1]);
    assert.deepEqual(shown(), [false, true, false]);
    const before = note.confidence_at;
    sureOf(ctx, "c1", "maybe").click();
    note = liveNotes(ctx)[0];
    assert.equal(note.confidence, null, "a press of the pressed word clears it");
    assert.ok(note.confidence_at > before);
    assert.deepEqual(shown(), [false, false, false]);
    assert.equal(note.messages.length, 1);
    const id = note.id;
    assert.ok(!kit.descendants(ensureOpen(ctx, id)).some((e) => e.hasAttribute("data-author") && /sure|maybe|guess/.test(e.textContent)), "no confidence word in the thread");
  });

  it("hands a verdict whose confidence changed after Compass answered to Compass at the next Send", () => {
    /** Adversarial where: a confidence change after a reply is lost to Compass because the last message
     *  is Compass's, or a verdict note with no change since the reply is sent again. */
    const ctx = startLayer();
    markOf(ctx, "c1", "good").click();
    const id = liveNotes(ctx)[0].id;
    ctx.layer.receive({ type: "replies", notes: [{ id, messages: [{ author: "compass", at: isoMicro(T0 + 500000), text: "noted" }] }] });
    ctx.clock.set(T0 + 600000);
    sendButton(ctx).click();
    assert.equal(ctx.host.of("send").length, 0, "nothing changed since the reply");
    sureOf(ctx, "c1", "guess").click();
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.last("send").notes, [id]);
  });

  it("keeps a half-typed message in the note's thread when a confidence is pressed", () => {
    /** Adversarial where: choosing a confidence goes through the Add message path and wipes the text
     *  the reader is typing in the same note. */
    const ctx = startLayer();
    markOf(ctx, "c1", "good").click();
    const id = liveNotes(ctx)[0].id;
    ensureOpen(ctx, id);
    textareaOf(ctx, id).value = "half typed thought";
    sureOf(ctx, "c1", "guess").click();
    assert.equal(textareaOf(ctx, id).value, "half typed thought");
  });

  it("clears the verdict by pressing the active one, and a later press makes a fresh note", () => {
    /** Adversarial where: the second press changes the kind or does nothing, the note stays live, the
     *  confidence choices stay shown, or the deleted note is dropped from the saved notes. */
    const ctx = startLayer();
    markOf(ctx, "c1", "good").click();
    sureOf(ctx, "c1", "sure").click();
    const first = liveNotes(ctx)[0].id;
    markOf(ctx, "c1", "good").click();
    assert.equal(liveNotes(ctx).length, 0);
    assert.equal(lastNotes(ctx).find((n) => n.id === first).deleted, true, "the cleared note stays in the file as deleted");
    assert.deepEqual([pressed(markOf(ctx, "c1", "good")), pressed(markOf(ctx, "c1", "bad"))], [false, false]);
    assert.ok(kit.isHidden(sureOf(ctx, "c1", "sure")));
    markOf(ctx, "c1", "bad").click();
    const again = liveNotes(ctx);
    assert.equal(again.length, 1);
    assert.notEqual(again[0].id, first);
    assert.deepEqual(again[0].messages.map((m) => m.text), ["bad"]);
    assert.equal(again[0].confidence, null, "no confidence is carried over");
  });

  it("restores the kind and the confidence from saved notes", () => {
    /** Adversarial where: a reload shows no verdict, shows the kind without the confidence, or shows a
     *  cleared confidence as set. */
    const first = startLayer();
    markOf(first, "c1", "bad").click();
    sureOf(first, "c1", "sure").click();
    sureOf(first, "c1", "guess").click();
    const reloaded = startLayer({ options: { saved: { notes: lastNotes(first) } } });
    assert.deepEqual([pressed(markOf(reloaded, "c1", "good")), pressed(markOf(reloaded, "c1", "bad"))], [false, true]);
    assert.deepEqual(["sure", "maybe", "guess"].map((w) => pressed(sureOf(reloaded, "c1", w))), [false, false, true]);
    sureOf(first, "c1", "guess").click();
    const cleared = startLayer({ options: { saved: { notes: lastNotes(first) } } });
    assert.deepEqual(["sure", "maybe", "guess"].map((w) => pressed(sureOf(cleared, "c1", w))), [false, false, false]);
  });

  it("reads a note saved with confidence messages: the latest is the confidence and none is shown as a comment", () => {
    /** Adversarial where: an older notes file (each confidence a human message) loads with no confidence,
     *  the first word instead of the latest, Compass's word as the reader's, the words left in the thread,
     *  the words brought back by the next save, or a plain note's message "sure" taken as a confidence. */
    const first = startLayer();
    markOf(first, "c1", "bad").click();
    const id = liveNotes(first)[0].id;
    const old = clone(lastNotes(first));
    const legacy = old.find((n) => n.id === id);
    delete legacy.confidence;
    delete legacy.confidence_at;
    legacy.messages.push(
      { author: "human", at: isoMicro(T0 + 100000), text: "sure" },
      { author: "human", at: isoMicro(T0 + 200000), text: "a real comment" },
      { author: "human", at: isoMicro(T0 + 300000), text: "Guess" },
      { author: "compass", at: isoMicro(T0 + 400000), text: "maybe" });
    const plain = { id: "n9", kind: "note", anchor: { card_id: "c1", card: "Latency budget", quote: "" }, resolved: false, deleted: false,
      messages: [{ author: "human", at: isoMicro(T0 + 100000), text: "sure" }] };
    const ctx = startLayer({ options: { saved: { notes: old.concat([plain]) } } });
    assert.deepEqual(["sure", "maybe", "guess"].map((w) => pressed(sureOf(ctx, "c1", w))), [false, false, true]);
    const texts = (nid) => kit.descendants(ensureOpen(ctx, nid)).filter((e) => e.hasAttribute("data-author")).map((r) => kit.descendants(r).find((e) => e.className === "cn-text").textContent);
    assert.deepEqual(texts(id), ["bad", "a real comment", "maybe"]);
    assert.deepEqual(texts("n9"), ["sure"], "a plain note keeps its message");
    ctx.layer.say(id, "after reload");
    const saved = savedNote(ctx, id);
    assert.equal(saved.confidence, "guess");
    assert.deepEqual(saved.messages.map((m) => m.text), ["bad", "a real comment", "maybe", "after reload"]);
    assert.deepEqual(saved.removed.map((r) => r.at), [isoMicro(T0 + 100000), isoMicro(T0 + 300000)]);
  });

  it("follows a confidence that arrives from the service, and only a newer one", () => {
    /** Adversarial where: a reply carrying a newer confidence leaves the control showing the old one, an
     *  older copy takes back a newer press, or a human word in a reply to a new verdict note becomes a
     *  confidence. */
    const ctx = startLayer();
    markOf(ctx, "c1", "good").click();
    const id = liveNotes(ctx)[0].id;
    const shown = () => ["sure", "maybe", "guess"].map((w) => pressed(sureOf(ctx, "c1", w)));
    ctx.layer.receive({ type: "replies", notes: [{ id, messages: [], confidence: "maybe", confidence_at: isoMicro(T0 + 500000) }] });
    assert.deepEqual(shown(), [false, true, false]);
    ctx.layer.receive({ type: "replies", notes: [{ id, messages: [], confidence: "sure", confidence_at: isoMicro(T0 + 400000) }] });
    assert.deepEqual(shown(), [false, true, false], "an older copy does not win");
    ctx.layer.receive({ type: "replies", notes: [{ id, messages: [{ author: "human", at: isoMicro(T0 + 600000), text: "guess" }] }] });
    assert.deepEqual(shown(), [false, true, false], "a typed word is a comment");
  });

  it("is switched off, and posts nothing, when the review is closed", () => {
    /** Adversarial where: a finished review still takes a verdict, only some of the five buttons are
     *  disabled, or a click on a disabled button still changes a saved note. */
    const open = startLayer();
    markOf(open, "c1", "good").click();
    const saved = { notes: lastNotes(open) };
    const rows = [
      { name: "finished at mount", ctx: startLayer({ options: { saved, finished: true } }) },
      { name: "finished by the host", ctx: (() => { const c = startLayer({ options: { saved } }); c.layer.receive({ type: "finished" }); return c; })() },
    ];
    for (const row of rows) {
      const group = groupOf(row.ctx, "c1");
      const buttons = kit.descendants(group).filter((e) => e.localName === "button");
      assert.equal(buttons.length, 6, row.name);
      for (const b of buttons) assert.ok(isOff(b), `${row.name}: ${kit.accName(b)} is on`);
      const before = row.ctx.host.of("notes").length;
      markOf(row.ctx, "c1", "good").click();
      markOf(row.ctx, "c1", "bad").click();
      sureOf(row.ctx, "c1", "sure").click();
      assert.equal(row.ctx.host.of("notes").length, before, `${row.name}: nothing posted`);
    }
    assert.ok(pressed(markOf(rows[0].ctx, "c1", "good")), "the saved verdict still shows");
  });

  it("keeps the verdicts of two cards apart", () => {
    /** Adversarial where: one card's control reads or changes another card's note, or clearing one
     *  card clears both. */
    const ctx = startLayer();
    markOf(ctx, "c1", "good").click();
    sureOf(ctx, "c1", "sure").click();
    markOf(ctx, "c2", "bad").click();
    sureOf(ctx, "c2", "maybe").click();
    assert.deepEqual(liveNotes(ctx).map((n) => [n.anchor.card_id, n.kind, n.messages.map((m) => m.text), n.confidence]), [["c1", "good", ["good"], "sure"], ["c2", "bad", ["bad"], "maybe"]]);
    markOf(ctx, "c1", "good").click();
    assert.deepEqual(liveNotes(ctx).map((n) => n.anchor.card_id), ["c2"]);
    assert.deepEqual([pressed(markOf(ctx, "c2", "bad")), pressed(sureOf(ctx, "c2", "maybe"))], [true, true]);
    assert.deepEqual([pressed(markOf(ctx, "c1", "good")), pressed(sureOf(ctx, "c1", "sure"))], [false, false]);
  });

  it("keeps a drawn note and a verdict on one card, and clearing the verdict leaves the drawn note", () => {
    /** Adversarial where: a drawn Good note over words is taken for the card's verdict, a verdict press
     *  changes or deletes the drawn note, or a note the CLI wrote with only a card id is taken over. */
    const ctx = startLayer();
    const drawn = writeNote(ctx, "c1", AREA.first, "check the p99", "good");
    ctx.layer.receive({ type: "replies", notes: [] });
    assert.deepEqual([pressed(markOf(ctx, "c1", "good")), pressed(markOf(ctx, "c1", "bad"))], [false, false], "a drawn note is not a verdict");
    markOf(ctx, "c1", "bad").click();
    assert.equal(liveNotes(ctx).length, 2);
    assert.equal(savedNote(ctx, drawn).kind, "good");
    markOf(ctx, "c1", "bad").click();
    assert.deepEqual(liveNotes(ctx).map((n) => n.id), [drawn]);
    assert.equal(savedNote(ctx, drawn).deleted, false);

    const cli = startLayer({ options: { saved: { notes: [cliNote("n1", "c1", "Latency budget", [msg("human", "keep this", 1)])] } } });
    markOf(cli, "c1", "good").click();
    assert.equal(lastNotes(cli).length, 2, "the CLI note is left alone");
    assert.equal(lastNotes(cli).find((n) => n.id === "n1").kind, "note");
  });

  it("shows only the controls of the slide in view, as buttons the keyboard reaches", () => {
    /** Adversarial where: the controls of cards on a hidden slide stay on the page, a control is a
     *  div with a click handler, or a button is taken out of the tab order. */
    const ctx = startLayer();
    assert.ok(kit.isHidden(groupOf(ctx, "c3")), "slide two's card has no control while slide one shows");
    assert.ok(!kit.isHidden(groupOf(ctx, "c1")));
    ctx.layer.viewSlide("s2");
    assert.ok(!kit.isHidden(groupOf(ctx, "c3")));
    assert.ok(kit.isHidden(groupOf(ctx, "c1")));
    markOf(ctx, "c3", "good").click();
    sureOf(ctx, "c3", "guess").click();
    for (const b of kit.descendants(groupOf(ctx, "c3")).filter((e) => e.localName === "button")) {
      assert.notEqual(b.getAttribute("tabindex"), "-1", kit.accName(b));
      assert.equal(b.getAttribute("type"), "button");
    }
  });

  it("draws the good and bad controls as icons, and as words when the page has none", () => {
    /** Adversarial where: the icon replaces the name, the word stays beside the icon, or a page without
     *  icons leaves an empty button. */
    const withIcons = startLayer({ options: { icons: ICONS } });
    addSprite(withIcons);
    for (const kind of ["good", "bad"]) {
      const b = markOf(withIcons, "c1", kind);
      assert.deepEqual(kit.descendants(b).filter((e) => e.localName === "use").map(kit.useId), [ICONS[kind]], kind);
      assert.equal(kit.visibleText(b), "", kind);
    }
    const bare = startLayer();
    assert.equal(kit.visibleText(markOf(bare, "c1", "good")), "Good");
    assert.equal(kit.visibleText(markOf(bare, "c1", "bad")), "Bad");
    assert.deepEqual(kit.descendants(groupOf(bare, "c1")).filter((e) => ["svg", "use", "img"].includes(e.localName)), []);
  });
});

// ======================================================================
// The research kind, one colour per kind, verdict comments and Go with recommended.
// ======================================================================
describe("layer: research kind and kind colours", () => {
  const kindSelect = (ctx, id) => kit.descendants(threadOf(ctx, id)).find((e) => e.getAttribute("class") === "cn-kind-select");
  const choose = (select, value) => { select.value = value; select.dispatchEvent({ type: "change", bubbles: true }); };
  const KIND_WORDS = [["note", "Note"], ["good", "Good"], ["bad", "Bad"], ["research", "Needs research"]];
  const layerCss = (ctx) => kit.descendants(ctx.root).find((e) => e.localName === "style").textContent;
  const colourOf = (css, kind) => new RegExp(`\\[data-kind=${kind}\\]\\{--cn-kind:var\\((--cn-[a-z]+)\\)\\}`).exec(css)
    || (kind === "note" ? /\[data-kind\]\{--cn-kind:var\((--cn-[a-z]+)\)\}/.exec(css) : null);
  const valueOf = (css, variable) => new RegExp(`${variable}:var\\([^,]+,var\\([^,]+,(#[0-9a-f]{6})\\)\\)`).exec(css)[1];

  it("round-trips a research note through save and reload, and reads an unknown kind as a note", () => {
    /** Adversarial where: research is saved as a plain note, lost on reload, or a kind the layer does
     *  not know is kept and drawn with no colour or label. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "needs a source", "research");
    assert.equal(savedNote(ctx, id).kind, "research");
    const reloaded = startLayer({ options: { saved: { notes: lastNotes(ctx) } } });
    assert.equal(badgeOf(reloaded, id).getAttribute("data-kind"), "research");
    assert.ok(kit.visibleText(badgeOf(reloaded, id)).includes("Needs research"));
    const odd = startLayer({ options: { saved: { notes: [{ ...cliNote("n1", "c1", "Latency budget", [msg("human", "x", 1)]), kind: "banana" }] } } });
    assert.equal(badgeOf(odd, "n1").getAttribute("data-kind"), "note");
    const refused = startLayer();
    const rid = writeNote(refused, "c1", AREA.first, "words", "good");
    refused.layer.setKind(rid, "banana");
    assert.equal(savedNote(refused, rid).kind, "good", "an unknown kind is refused");
  });

  it("offers Needs research in the toolbar modes and the panel's kind switch, with its icon", () => {
    /** Adversarial where: the kind is missing from one of the places a kind is chosen, or has no icon. */
    const ctx = startLayer({ options: { icons: ICONS } });
    addSprite(ctx);
    const mode = buttonNamed(ctx, /^Needs research$/);
    assert.equal(mode.getAttribute("data-kind"), "research");
    assert.ok(kit.descendants(mode).some((e) => e.localName === "use" && e.getAttribute("href") === `#${ICONS["needs research"]}`), "the mode button carries the research icon");
    mode.click();
    assert.equal(mode.getAttribute("aria-pressed"), "true");
    const id = writeNote(ctx, "c1", AREA.first, "words", "research");
    const select = kindSelect(ctx, id);
    choose(select, "note");
    assert.equal(savedNote(ctx, id).kind, "note");
    choose(select, "research");
    assert.equal(savedNote(ctx, id).kind, "research");
  });

  it("gives each kind its own colour on the marker, the panel and the verdict buttons", () => {
    /** Adversarial where: two kinds share a colour, the research kind falls back to the note colour, a
     *  surface (badge, thread, verdict button) lacks the kind attribute the colour hangs on, or the
     *  colour is the only cue because the label or icon is missing. */
    const ctx = startLayer({ options: { icons: ICONS } });
    addSprite(ctx);
    const css = layerCss(ctx);
    const variables = KIND_WORDS.map(([kind]) => colourOf(css, kind)[1]);
    assert.equal(new Set(variables).size, 4, `kinds share a colour variable: ${variables}`);
    assert.equal(new Set(variables.map((v) => valueOf(css, v))).size, 4, "kinds share a colour value");
    for (const [kind, label] of KIND_WORDS) {
      const id = writeNote(ctx, "c1", AREA.first, "words", kind);
      assert.equal(badgeOf(ctx, id).getAttribute("data-kind"), kind);
      assert.equal(ensureOpen(ctx, id).getAttribute("data-kind"), kind);
      assert.ok(kit.visibleText(badgeOf(ctx, id)).includes(label), `${kind} badge names itself`);
    }
    for (const kind of ["good", "bad", "research"]) {
      const b = kit.descendants(ctx.doc.body).find((e) => e.localName === "button" && e.getAttribute("class") === "cn-verdict-kind" && e.getAttribute("data-kind") === kind);
      assert.ok(b, `no verdict button of kind ${kind}`);
      assert.ok(kit.descendants(b).some((e) => e.localName === "use"), `${kind} verdict button has an icon`);
      assert.ok(kit.accName(b).length > 0);
    }
  });
});

describe("layer: a verdict press opens its note for a comment", () => {
  const TITLE = "Latency budget";
  const group = (ctx) => kit.descendants(ctx.doc.body).find((e) => e.getAttribute("aria-label") === `Verdict on ${TITLE}`);
  const inGroup = (ctx, pattern) => kit.descendants(group(ctx)).find((e) => e.localName === "button" && pattern.test(kit.accName(e)));
  const live = (ctx) => lastNotes(ctx).filter((n) => !n.deleted);

  it("focuses the note's text field after Good, Bad, Needs research and a confidence, and a typed comment lands in that note", () => {
    /** Adversarial where: the press leaves the thread closed or focus elsewhere, the comment starts a
     *  second note, replaces the verdict word, or a confidence press does not open the note. */
    for (const [button, kind, word] of [[/^Mark this card good$/, "good", "good"], [/^Mark this card bad$/, "bad", "bad"], [/^Mark this card needs research$/, "research", "needs research"]]) {
      const ctx = startLayer();
      inGroup(ctx, button).click();
      const id = live(ctx)[0].id;
      assert.equal(live(ctx)[0].kind, kind);
      assert.equal(ctx.doc.activeElement, textareaOf(ctx, id), `${kind}: the text field has focus`);
      kit.type(textareaOf(ctx, id), "because the budget is too low");
      buttonNamed(ctx, /^Add message$/, threadOf(ctx, id)).click();
      assert.equal(live(ctx).length, 1, "one note");
      assert.deepEqual(live(ctx)[0].messages.map((m) => [m.author, m.text]), [["human", word], ["human", "because the budget is too low"]]);
    }
    const ctx = startLayer();
    inGroup(ctx, /^Mark this card good$/).click();
    const id = live(ctx)[0].id;
    buttonNamed(ctx, /^Minimize this note$/, threadOf(ctx, id)).click();
    assert.equal(threadOf(ctx, id), null);
    inGroup(ctx, /^sure$/).click();
    assert.equal(ctx.doc.activeElement, textareaOf(ctx, id), "a confidence press opens the note with the field focused");
    kit.type(textareaOf(ctx, id), "sure about it");
    buttonNamed(ctx, /^Add message$/, threadOf(ctx, id)).click();
    assert.deepEqual(live(ctx)[0].messages.map((m) => m.text), ["good", "sure about it"]);
    assert.equal(live(ctx)[0].confidence, "sure");
  });

  it("keeps the confidence reading and the seed word when the verdict is changed", () => {
    /** Adversarial where: a switch from Good to Bad leaves "good" as the seed text, drops a typed
     *  comment, or the seed word is read as a confidence. */
    const ctx = startLayer();
    inGroup(ctx, /^Mark this card good$/).click();
    inGroup(ctx, /^Mark this card bad$/).click();
    assert.deepEqual(live(ctx)[0].messages.map((m) => m.text), ["bad"]);
    inGroup(ctx, /^Mark this card needs research$/).click();
    assert.deepEqual(live(ctx)[0].messages.map((m) => m.text), ["needs research"]);
    assert.equal(inGroup(ctx, /^sure$/).getAttribute("aria-pressed"), "false");
    const id = live(ctx)[0].id;
    ctx.layer.say(id, "my comment");
    inGroup(ctx, /^Mark this card good$/).click();
    assert.deepEqual(live(ctx)[0].messages.map((m) => m.text), ["needs research", "my comment"], "a comment is never rewritten");
    assert.equal(live(ctx)[0].kind, "good");
  });

  it("makes a bare verdict an open note that Send hands on", () => {
    /** Adversarial where: a verdict with no confidence and no comment has no message, so Send reports
     *  nothing to send; a pressed-off verdict (a deleted note) is still sent. */
    const ctx = startLayer();
    inGroup(ctx, /^Mark this card bad$/).click();
    const id = live(ctx)[0].id;
    sendButton(ctx).click();
    const sent = ctx.host.last("send");
    assert.deepEqual(sent.notes, [id]);
    const none = startLayer();
    inGroup(none, /^Mark this card bad$/).click();
    inGroup(none, /^Mark this card bad$/).click();
    sendButton(none).click();
    assert.equal(none.host.of("send").length, 0, "a cleared verdict is not sent");
  });
});

describe("layer: Go with recommended", () => {
  function recommendedLayer(saved = {}) {
    const doc = new kit.FakeDocument();
    const root = doc.createElement("div");
    doc.body.appendChild(root);
    const rows = [["q1", ["yes", "no", "not-sure"], "yes"], ["q2", ["a", "b"], "b"], ["q3", ["yes", "no"], null], ["q1.g1", ["right", "wrong", "not-sure"], "right"]];
    for (const [id, choices, want] of rows) {
      const set = answerField(doc, id, choices);
      if (want) set.setAttribute("data-recommended", want);
      root.appendChild(set);
    }
    const clock = kit.makeClock(T0, 1000);
    const host = kit.makeHost();
    const page = layerPage();
    const layer = notes().mount({ doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, saved, widgets: require("../compass-review/widgets/index.js").builtIns });
    return { doc, root, host, layer };
  }
  const chosen = (ctx, id) => { const r = radiosOf(answerSet(ctx, id)).find((e) => e.checked); return r ? r.value : null; };

  it("sets the recommended choice on every unanswered answer, never overwrites, and says how many", () => {
    /** Adversarial where: an answer the reader already gave is replaced, an answer with no recommended
     *  choice gets a guess, a typed comment is wiped, a set answer is not posted, or the count is wrong. */
    const ctx = recommendedLayer();
    chooseRadio(ctx, "q2", "a");
    typeInto(ctx, "q1", "my words");
    const button = buttonNamed(ctx, /^Go with recommended$/);
    button.click();
    assert.deepEqual(["q1", "q2", "q3", "q1.g1"].map((id) => chosen(ctx, id)), ["yes", "a", null, "right"]);
    assert.equal(answerSet(ctx, "q1").querySelector("textarea").value, "my words");
    assert.deepEqual([lastAnswer(ctx, "q1").choice, lastAnswer(ctx, "q1").text], ["yes", "my words"]);
    assert.deepEqual([lastAnswer(ctx, "q1.g1").choice, lastAnswer(ctx, "q2").choice], ["right", "a"]);
    assert.equal(lastAnswer(ctx, "q3"), undefined, "an answer with no recommendation is not touched");
    assert.ok(pageText(ctx).includes("Set 2 answers"), pageText(ctx));
    const posts = ctx.host.of("widget").length;
    button.click();
    assert.equal(ctx.host.of("widget").length, posts, "a second press sets nothing");
    assert.ok(pageText(ctx).includes("Nothing to set"));
  });

  it("leaves a stored answer alone and is absent from a page with no recommendation", () => {
    /** Adversarial where: a stored answer from an earlier session is replaced on load or by the press,
     *  or the control shows on a page that has nothing to set. */
    const ctx = recommendedLayer({ answers: { q1: { choice: "no", text: "", about: "x", at: isoMicro(T0) } } });
    buttonNamed(ctx, /^Go with recommended$/).click();
    assert.equal(chosen(ctx, "q1"), "no");
    assert.equal(chosen(ctx, "q2"), "b");
    const plain = startAnswerLayer();
    assert.equal(hasButton(plain, /^Go with recommended$/), false);
    const bare = startLayer();
    assert.equal(hasButton(bare, /^Go with recommended$/), false);
  });

  it("is switched off when the review is finished", () => {
    /** Adversarial where: a finished review still sets answers. */
    const ctx = recommendedLayer();
    ctx.layer.receive({ type: "finished" });
    assert.ok(isOff(buttonNamed(ctx, /^Go with recommended$/)));
    assert.equal(ctx.layer.goWithRecommended(), 0);
    assert.equal(chosen(ctx, "q1"), null);
  });
});

describe("layer: open questions", () => {
  function questionLayer(rows, saved = {}) {
    const doc = new kit.FakeDocument();
    const root = doc.createElement("div");
    doc.body.appendChild(root);
    for (const [id, choices, want] of rows) {
      const set = answerField(doc, id, choices);
      if (want) set.setAttribute("data-recommended", want);
      root.appendChild(set);
    }
    const clock = kit.makeClock(T0, 1000);
    const host = kit.makeHost();
    const page = layerPage();
    const layer = notes().mount({ doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, saved, widgets: require("../compass-review/widgets/index.js").builtIns });
    return { doc, root, host, layer };
  }
  const THREE = [["q1", ["yes", "no"], "yes"], ["q2", ["a", "b"], "b"], ["q3", ["x", "y"], null]];
  const told = (ctx) => ctx.host.of("questions");

  it("counts the questions with no answer, in page order, and names the first", () => {
    /** Adversarial where: an answered question is counted open, the order is not the page's, or the
     *  first is not the first open one. */
    const ctx = questionLayer(THREE);
    assert.deepEqual(ctx.layer.openQuestions(), { total: 3, open: 3, ids: ["q1", "q2", "q3"], first: "q1" });
    chooseRadio(ctx, "q1", "no");
    assert.deepEqual(ctx.layer.openQuestions(), { total: 3, open: 2, ids: ["q2", "q3"], first: "q2" });
  });

  it("counts a text with no choice as an answer and a cleared field as none", () => {
    /** Adversarial where: only a choice counts, or a field emptied again still counts as answered. */
    const ctx = questionLayer(THREE);
    typeInto(ctx, "q3", "my reasons");
    assert.equal(ctx.layer.openQuestions().open, 2);
    typeInto(ctx, "q3", "   ");
    assert.equal(ctx.layer.openQuestions().open, 3);
  });

  it("starts from the stored answers", () => {
    /** Adversarial where: a reload forgets what was answered and shows every question open. */
    const ctx = questionLayer(THREE, { answers: { q2: { choice: "a", text: "", about: "x", at: isoMicro(T0) } } });
    assert.deepEqual(ctx.layer.openQuestions().ids, ["q1", "q3"]);
  });

  it("tells the host the open questions at the start and after each change, and says nothing when the count did not change", () => {
    /** Adversarial where: the host never learns the count, hears it again on every keystroke, or is
     *  not told when the last question is answered. */
    const ctx = questionLayer(THREE);
    assert.equal(told(ctx).length, 1);
    assert.deepEqual(told(ctx)[0], { type: "questions", total: 3, open: 3, ids: ["q1", "q2", "q3"], first: "q1" });
    typeInto(ctx, "q1", "a");
    typeInto(ctx, "q1", "ab");
    assert.equal(told(ctx).length, 2, "one message for the change, none for the next keystroke");
    chooseRadio(ctx, "q2", "a");
    chooseRadio(ctx, "q3", "x");
    const last = told(ctx).pop();
    assert.deepEqual([last.open, last.ids, last.first], [0, [], null]);
  });

  it("sends nothing on a page with no question, and nothing once the review is finished", () => {
    /** Adversarial where: a page with no question still posts a count, or a finished review posts. */
    const none = questionLayer([]);
    assert.equal(told(none).length, 0);
    assert.deepEqual(none.layer.openQuestions(), { total: 0, open: 0, ids: [], first: null });
    const ctx = questionLayer(THREE);
    ctx.layer.receive({ type: "finished" });
    const before = told(ctx).length;
    ctx.layer.goWithRecommended();
    assert.equal(told(ctx).length, before);
  });

  it("counts a question as answered once Go with recommended applies its recommended choice", () => {
    /** Adversarial where: a recommended choice that is only shown counts as given, a question with no
     *  recommendation is counted answered, or the count does not follow the press. */
    const ctx = questionLayer(THREE);
    assert.equal(ctx.layer.openQuestions().open, 3);
    buttonNamed(ctx, /^Go with recommended$/).click();
    assert.deepEqual(ctx.layer.openQuestions().ids, ["q3"]);
    assert.deepEqual(told(ctx).pop().ids, ["q3"]);
  });

  it("brings the asked question into view and focuses its first control when the host asks", () => {
    /** Adversarial where: the link from the bar goes to the wrong question or to none. */
    const ctx = questionLayer(THREE);
    const shown = [];
    const focused = [];
    for (const id of ["q1", "q3"]) {
      const set = answerSet(ctx, id);
      set.scrollIntoView = () => shown.push(id);
      for (const control of [...radiosOf(set), set.querySelector("textarea")]) control.focus = () => focused.push(id);
    }
    ctx.layer.receive({ type: "question-go", id: "q3" });
    assert.deepEqual(shown, ["q3"]);
    assert.deepEqual(focused, ["q3"]);
    ctx.layer.receive({ type: "question-go", id: "missing" });
    assert.deepEqual(shown, ["q3"]);
  });
});

describe("layer: note and mark controls are made by the registered factories", () => {
  const builtIns = require("../compass-review/widgets/index.js").builtIns;
  const storedNote = () => ({ notes: [cliNote("n1", "c1", "Latency budget", [msg("human", "words", 0)])], draft: "", status: null, tour: [] });
  const without = (...types) => builtIns.filter((w) => !types.includes(w.type.name));
  const modeButton = (ctx, kind) => everything(ctx).find((e) => e.localName === "button" && e.getAttribute("data-kind") === kind && /cn-mode/.test(e.getAttribute("class") || ""));
  const kindSelectOf = (ctx, id) => kit.descendants(threadOf(ctx, id)).find((e) => e.getAttribute("class") === "cn-kind-select");

  it("takes the kind select and the message field of a thread through the note factory, whose record the layer reads", () => {
    /** Adversarial where: the thread listens to its select itself, so a replaced note factory is never
     *  asked and a custom note control cannot change a note's kind or its draft words. */
    const hosts = [];
    const standIn = { type: { name: "note", fields: ["id", "kind", "text"] }, factory: (host) => { hosts.push(host); return { draw() {}, state: () => ({}), save: () => ({}), restore() {} }; } };
    const ctx = startLayer({ options: { saved: storedNote(), widgets: without("note").concat(standIn) } });
    assert.equal(hosts.length, 1, "one note widget for one note");
    assert.equal(hosts[0].element.getAttribute("data-note-id"), "n1", "the widget is handed the thread's markup");
    hosts[0].save({ type: "note", id: "n1", kind: "bad", text: "" });
    assert.equal(lastNotes(ctx).find((n) => n.id === "n1").kind, "bad");
    hosts[0].save({ type: "note", id: "n1", kind: "bad", text: "half a thought" });
    assert.equal(ctx.host.last("draft").text, "half a thought");
  });

  it("changes a note's kind and posts its draft through the built-in note widget", () => {
    /** Adversarial where: the widget binds to the markup but its saved record is read wrongly, so a
     *  kind switch posts nothing or a typed word is lost. */
    const ctx = startLayer({ options: { saved: storedNote(), widgets: builtIns } });
    badges(ctx).find((b) => b.getAttribute("data-note-id") === "n1").click();
    const select = kindSelectOf(ctx, "n1");
    select.value = "good";
    select.dispatchEvent({ type: "change", bubbles: true });
    assert.equal(lastNotes(ctx).find((n) => n.id === "n1").kind, "good");
    const field = kit.descendants(threadOf(ctx, "n1")).find((e) => e.localName === "textarea");
    kit.type(field, "typed words");
    assert.equal(ctx.host.last("draft").text, "typed words");
  });

  it("sets the marking kind through the mark factory and shows the pressed button", () => {
    /** Adversarial where: the kind buttons take their own clicks, so a replaced mark factory never sees
     *  the bar, or a second press of the same kind leaves the mode on. */
    const hosts = [];
    const standIn = { type: { name: "mark", fields: ["id", "kind"] }, factory: (host) => { hosts.push(host); return { draw() {}, state: () => ({}), save: () => ({}), restore() {} }; } };
    const ctx = startLayer({ options: { widgets: without("mark").concat(standIn) } });
    assert.equal(hosts.length, 1);
    hosts[0].save({ type: "mark", id: "mode", kind: "good" });
    assert.equal(modeButton(ctx, "good").getAttribute("aria-pressed"), "true");
    hosts[0].save({ type: "mark", id: "mode", kind: "good" });
    assert.equal(modeButton(ctx, "good").getAttribute("aria-pressed"), "false");
    modeButton(ctx, "good").click();
    assert.equal(modeButton(ctx, "good").getAttribute("aria-pressed"), "false", "the button takes no press of its own");
  });

  it("presses the kind buttons through the built-in mark widget", () => {
    /** Adversarial where: the adopted buttons bind twice or not at all, so a press toggles the mode
     *  twice (and ends off) or does nothing. */
    const ctx = startLayer({ options: { widgets: builtIns } });
    modeButton(ctx, "bad").click();
    assert.equal(modeButton(ctx, "bad").getAttribute("aria-pressed"), "true");
    assert.equal(modeButton(ctx, "good").getAttribute("aria-pressed"), "false");
    modeButton(ctx, "bad").click();
    assert.equal(modeButton(ctx, "bad").getAttribute("aria-pressed"), "false");
  });
});

describe("select mode: any element of the page can be noted", () => {
  const SELECT_ICON = "ic-select-91";
  const BLOCK_A = { x: 0, y: 10, w: 224, h: 50 };
  const BLOCK_B = { x: 232, y: 10, w: 280, h: 50 };
  const NODE_A = { x: 40, y: 540, w: 100, h: 50 };
  const NODE_B = { x: 200, y: 540, w: 100, h: 50 };
  const IN_NODE_B = { x: 210, y: 550 };
  const CARD_C1 = { x: 0, y: 0, w: 700, h: 400 };
  const CARD_C2 = { x: 0, y: 420, w: 700, h: 400 };
  const PIC = { x: 20, y: 520, w: 400, h: 200 };
  const IN_NODE_A = { x: 50, y: 550 };
  const IN_PIC_ONLY = { x: 300, y: 640 };
  const IN_C2_ONLY = { x: 500, y: 600 };
  const IN_BLOCK_A = { x: 50, y: 30 };
  const IN_BLOCK_B = { x: 300, y: 30 };
  const BETWEEN_BLOCKS = { x: 228, y: 30 };
  const IN_C1_ONLY = { x: 600, y: 300 };

  function selectPage() {
    const page = layerPage();
    const c1 = cardOf(page, "c1");
    c1.blocks = [{ start: 0, end: 28, box: { ...BLOCK_A } }, { start: 29, end: 64, box: { ...BLOCK_B } }];
    return page;
  }
  function startSelect(page) {
    return startLayer({ page: page || selectPage(), options: { icons: { ...ICONS, select: SELECT_ICON } } });
  }
  const selectButton = (ctx) => buttonNamed(ctx, /^Select$/);
  const hover = (ctx, p) => surfaceOf(ctx).dispatchEvent({ type: "pointermove", bubbles: true, pointerId: 1, clientX: p.x, clientY: p.y });
  function clickAt(ctx, p) {
    const base = { bubbles: true, pointerId: 1, clientX: p.x, clientY: p.y, button: 0 };
    surfaceOf(ctx).dispatchEvent({ ...base, type: "pointermove" });
    surfaceOf(ctx).dispatchEvent({ ...base, type: "pointerdown" });
    surfaceOf(ctx).dispatchEvent({ ...base, type: "pointerup" });
    surfaceOf(ctx).dispatchEvent({ ...base, type: "click" });
  }
  const press = (ctx, name) => kit.key(surfaceOf(ctx), name);
  const outlineOf = (ctx) => everything(ctx).find((e) => /(^|\s)cn-outline(\s|$)/.test(e.getAttribute("class") || "") && !kit.isHidden(e)) || null;
  const outlineBox = (el) => ({ x: parseFloat(el.style.left), y: parseFloat(el.style.top), w: parseFloat(el.style.width), h: parseFloat(el.style.height) });
  const onlyBadge = (ctx) => { assert.equal(badges(ctx).length, 1, "one note was expected"); return badges(ctx)[0].getAttribute("data-note-id"); };
  function drawnAnchor(cardId, area, kind = "note") {
    const ctx = startSelect();
    return JSON.stringify(savedNote(ctx, writeNote(ctx, cardId, area, "x", kind)).anchor);
  }
  const boxOf = (page, cardId, elementId) => {
    const card = cardOf(page, cardId);
    return elementId ? card.elements.find((e) => e.id === elementId).box : card.box;
  };

  it("offers Select as a named toggle button with its icon and label", () => {
    /** Adversarial where: the control is an icon alone with no name, aria-pressed is missing or stuck
     *  after a second press, the icon is a mark of the layer's own instead of the page's `select`
     *  symbol, or a page whose icon map has no `select` draws a use of `#undefined`. */
    const ctx = startSelect();
    addSprite(ctx, [...Object.values(ICONS), SELECT_ICON]);
    const button = selectButton(ctx);
    assert.ok(nlBar(ctx).contains(button), "Select sits in the toolbar");
    assert.equal(button.getAttribute("aria-pressed"), "false");
    assert.deepEqual(kit.descendants(button).filter((e) => e.localName === "use").map(kit.useId), [SELECT_ICON]);
    assert.ok(kit.visibleText(button).includes("Select"), "the label is shown beside the icon");
    button.click();
    assert.equal(selectButton(ctx).getAttribute("aria-pressed"), "true");
    selectButton(ctx).click();
    assert.equal(selectButton(ctx).getAttribute("aria-pressed"), "false");
    const bare = startLayer({ page: selectPage(), options: { icons: ICONS } });
    assert.equal(kit.descendants(selectButton(bare)).filter((e) => e.localName === "use").length, 0, "a use of a symbol the map does not name");
  });

  it("outlines the smallest element under the pointer, and nothing when select mode is off or nothing is selectable there", () => {
    /** Adversarial where: the outline takes the first candidate in the list instead of the smallest, a
     *  node is outlined as its picture or its card, a text block with no id is skipped, the gap between two
     *  blocks is given to a block, a card of a slide that is not in view is outlined, or the outline
     *  follows the pointer with select mode off. */
    const rows = [
      { name: "a diagram node inside a picture inside a card", at: IN_NODE_A, box: NODE_A },
      { name: "the picture outside both nodes", at: IN_PIC_ONLY, box: PIC },
      { name: "the card outside its picture", at: IN_C2_ONLY, box: CARD_C2 },
      { name: "a text block with no id", at: IN_BLOCK_A, box: BLOCK_A },
      { name: "the next text block", at: IN_BLOCK_B, box: BLOCK_B },
      { name: "the gap between two text blocks is the card", at: BETWEEN_BLOCKS, box: CARD_C1 },
      { name: "the card outside its blocks", at: IN_C1_ONLY, box: CARD_C1 },
    ];
    const ctx = startSelect();
    hover(ctx, IN_NODE_A);
    assert.equal(outlineOf(ctx), null, "an outline with select mode off");
    selectButton(ctx).click();
    for (const row of rows) {
      hover(ctx, row.at);
      const outline = outlineOf(ctx);
      assert.ok(outline, `${row.name}: no outline`);
      closeBox(outlineBox(outline), row.box, row.name);
    }
    for (const [name, at] of [["empty space", { x: 900, y: 10 }], ["a card of a slide that is not in view", { x: 50, y: 950 }]]) {
      hover(ctx, at);
      assert.equal(outlineOf(ctx), null, name);
    }
  });

  it("moves the outline to the parent with Up and back to the child with Down, and stops at the card and at the leaf", () => {
    /** Adversarial where: Up from a node jumps to the card and skips the picture, Down goes to the first
     *  child in the list instead of the one Up came from, Up at the card leaves the page or throws, Down
     *  at the smallest element moves on, or a key press makes a note. */
    const ctx = startSelect();
    selectButton(ctx).click();
    hover(ctx, IN_NODE_A);
    const seen = (label, box) => closeBox(outlineBox(outlineOf(ctx)), box, label);
    press(ctx, "ArrowUp");
    seen("parent of the node", PIC);
    press(ctx, "ArrowUp");
    seen("parent of the picture", CARD_C2);
    press(ctx, "ArrowUp");
    seen("Up at the card", CARD_C2);
    press(ctx, "ArrowDown");
    seen("child of the card", PIC);
    press(ctx, "ArrowDown");
    seen("child of the picture is the node Up came from", NODE_A);
    press(ctx, "ArrowDown");
    seen("Down at the leaf", NODE_A);
    hover(ctx, IN_NODE_B);
    seen("a new pointer position starts again at the smallest element", NODE_B);
    press(ctx, "ArrowUp");
    press(ctx, "ArrowDown");
    seen("Up then Down under node b", NODE_B);
    assert.equal(badges(ctx).length, 0, "an arrow key made a note");
  });

  it("makes a note on the whole clicked element, anchored as a drawn area over it is, and ends select mode", () => {
    /** Adversarial where: the note anchors to the card when the click was on a node, takes the pointer's
     *  point as a tiny area instead of the element's whole box, drops the quote of a block with no id,
     *  records a block by its place in the card with no quote, ignores the kind chosen, or leaves select
     *  mode on so the next click makes a second note. */
    const rows = [
      { name: "a diagram node", at: IN_NODE_A, cardId: "c2", elementId: "node-a", whole: boxOf(selectPage(), "c2", "node-a") },
      { name: "a picture", at: IN_PIC_ONLY, cardId: "c2", elementId: "pic", whole: boxOf(selectPage(), "c2", "pic") },
      { name: "a text block with no id", at: IN_BLOCK_A, cardId: "c1", elementId: null, whole: BLOCK_A, quote: "p99 target looks too low" },
      { name: "the second text block", at: IN_BLOCK_B, cardId: "c1", elementId: null, whole: BLOCK_B, quote: "checkout during the sale window" },
      { name: "a card", at: IN_C1_ONLY, cardId: "c1", elementId: null, whole: CARD_C1 },
    ];
    for (const row of rows) {
      const ctx = startSelect();
      selectButton(ctx).click();
      clickAt(ctx, row.at);
      const anchor = savedNote(ctx, onlyBadge(ctx)).anchor;
      assert.equal(anchor.card_id, row.cardId, row.name);
      assert.equal(anchor.element_id ?? null, row.elementId, row.name);
      assert.equal(JSON.stringify(anchor), drawnAnchor(row.cardId, row.whole), `${row.name}: not the anchor of a drawn area over the whole element`);
      if (row.quote) assert.ok(anchor.quote.includes(row.quote), `${row.name}: quote ${JSON.stringify(anchor.quote)}`);
      assert.equal(selectButton(ctx).getAttribute("aria-pressed"), "false", `${row.name}: select mode stayed on`);
      assert.equal(outlineOf(ctx), null, `${row.name}: the outline stayed`);
      clickAt(ctx, IN_C1_ONLY);
      assert.equal(badges(ctx).length, 1, `${row.name}: a second click made a second note`);
    }
  });

  it("makes the note of the kind chosen before Select", () => {
    /** Adversarial where: a note made by select mode is always a plain note, so a Good or Bad chosen in
     *  the toolbar is lost the moment Select is pressed. */
    for (const [button, kind] of [["Good", "good"], ["Bad", "bad"], ["Needs research", "research"]]) {
      const ctx = startSelect();
      buttonNamed(ctx, new RegExp(`^${button}$`)).click();
      selectButton(ctx).click();
      clickAt(ctx, IN_NODE_A);
      const id = onlyBadge(ctx);
      assert.equal(savedNote(ctx, id).kind, kind, button);
      assert.equal(badgeOf(ctx, id).getAttribute("data-kind"), kind, button);
    }
    const plain = startSelect();
    selectButton(plain).click();
    clickAt(plain, IN_NODE_A);
    assert.equal(savedNote(plain, onlyBadge(plain)).kind, "note", "no kind chosen");
  });

  it("makes a note on the element the keys moved the outline to, with Enter or a click, and on nothing when no element is outlined", () => {
    /** Adversarial where: Enter or the click notes the element under the pointer instead of the one the
     *  arrow keys chose, so a keyboard user reaches only the smallest element, or Enter with no outline
     *  makes an empty note. */
    for (const [name, act] of [["Enter", (ctx) => press(ctx, "Enter")], ["a click where the pointer stands", (ctx) => clickAt(ctx, IN_NODE_A)]]) {
      const ctx = startSelect();
      selectButton(ctx).click();
      hover(ctx, IN_NODE_A);
      press(ctx, "ArrowUp");
      act(ctx);
      const anchor = savedNote(ctx, onlyBadge(ctx)).anchor;
      assert.equal(anchor.element_id, "pic", `${name}: the note is not on the picture`);
    }
    const idle = startSelect();
    selectButton(idle).click();
    press(idle, "Enter");
    assert.equal(badges(idle).length, 0, "Enter with no outline made a note");
    assert.equal(idle.host.of("notes").length, 0);
  });

  it("makes no note for a click where nothing is selectable, and stays in select mode", () => {
    /** Adversarial where: a click on empty space or on a card of another slide notes the nearest card, or
     *  ends select mode so the human must press Select again after a missed click. */
    const ctx = startSelect();
    selectButton(ctx).click();
    clickAt(ctx, { x: 900, y: 10 });
    clickAt(ctx, { x: 50, y: 950 });
    assert.equal(badges(ctx).length, 0);
    assert.equal(ctx.host.of("notes").length, 0);
    assert.equal(selectButton(ctx).getAttribute("aria-pressed"), "true");
    clickAt(ctx, IN_NODE_A);
    assert.equal(badges(ctx).length, 1, "select mode did not survive the missed click");
  });

  it("leaves select mode on Escape without making a note, and a click afterwards makes none", () => {
    /** Adversarial where: Escape closes the outline but leaves the mode on, makes a note of the outlined
     *  element, or leaves select mode on after the second Escape. */
    const ctx = startSelect();
    selectButton(ctx).click();
    hover(ctx, IN_NODE_A);
    assert.ok(outlineOf(ctx));
    press(ctx, "Escape");
    assert.equal(selectButton(ctx).getAttribute("aria-pressed"), "false");
    assert.equal(outlineOf(ctx), null);
    assert.equal(badges(ctx).length, 0);
    assert.equal(ctx.host.of("notes").length, 0);
    clickAt(ctx, IN_NODE_A);
    hover(ctx, IN_NODE_A);
    assert.equal(badges(ctx).length, 0, "a click after Escape made a note");
    assert.equal(outlineOf(ctx), null, "the outline came back after Escape");
  });

  it("keeps a selected note on the same element when 10 slides are inserted before it and the page is laid out again", () => {
    /** Adversarial where: the note is placed by the slide's number or its position in the deck, or by the
     *  card's title (an inserted slide reuses the title "Results" and a card titled like the note's
     *  card), so after ten inserted slides and a shifted layout the mark sits on another element or
     *  on none. */
    const DY = 100;
    const rows = [
      { name: "a diagram node", at: IN_NODE_A, area: (page) => boxOf(page, "c2", "node-a") },
      { name: "a text block with no id", at: IN_BLOCK_B, area: (page) => cardOf(page, "c1").blocks[1].box },
    ];
    for (const row of rows) {
      const ctx = startSelect();
      selectButton(ctx).click();
      clickAt(ctx, row.at);
      const id = onlyBadge(ctx);
      const moved = clone(ctx.page);
      for (const c of moved.slides[0].cards) {
        const shift = (b) => { b.y += DY; };
        shift(c.box);
        c.runs.forEach((r) => shift(r.box));
        c.elements.forEach((e) => shift(e.box));
        (c.blocks || []).forEach((b) => shift(b.box));
      }
      ctx.page = insertSlides(moved, 0, 10);
      ctx.layer.refresh();
      const expected = { ...row.area(moved) };
      closeBox(ctx.layer.markBox(id), expected, row.name);
      assert.equal(badgeOf(ctx, id).getAttribute("data-note-id"), id);
    }
  });
});

const WK_ICONS = { current: "ic-current-693", ready: "ic-ready-693" };
const wkClasses = (e) => String(e.getAttribute("class") || "").split(/\s+/);
const wkAll = (ctx, cls) => kit.descendants(ctx.doc.body).filter((e) => wkClasses(e).includes(cls));
const wkStatus = (ctx, s) => ctx.layer.receive({ type: "status", status: s });
const wkWorking = (text = "Revising the plan", extra = {}) => ({ state: "working", text, step: null, of: null, ...extra });
const wkDone = { state: "done", text: "Plan revised", step: null, of: null };
function wkCss(ctx) {
  return kit.descendants(ctx.doc.head || ctx.doc.body).filter((e) => e.localName === "style").map((e) => e.textContent).join("");
}
function wkBlock(css, head) {
  const at = head.exec(css);
  if (!at) return null;
  const open = css.indexOf("{", at.index);
  let depth = 0;
  let end = open;
  for (; end < css.length; end++) {
    if (css[end] === "{") depth++;
    else if (css[end] === "}" && --depth === 0) break;
  }
  return css.slice(open + 1, end);
}

describe("layer: Compass working band and status mark", () => {
  it("shows one band and the status mark, each a status region with the words, on every slide and with the notes list open", () => {
    /** Adversarial where: the band is drawn inside a note panel or the status line, so it vanishes with
     *  a closed note, the open notes list or a slide change; a second working status stacks a second
     *  band; the band or the mark lacks role=status or the words; the band is built hidden or covers
     *  the toolbar by taking the pointer. */
    const rows = [
      { name: "no text", status: wkWorking(""), words: /Compass is working/ },
      { name: "text and step", status: wkWorking("Reading your notes", { step: 2, of: 5 }), words: /Compass is working/ },
    ];
    for (const row of rows) {
      const ctx = startLayer({ options: { ...nlSaved([cliNote("a", "c1", "Latency budget", [msg("human", "one", 0)])]), icons: WK_ICONS } });
      assert.equal(wkAll(ctx, "cn-band").length, 0, `${row.name}: a band before any status`);
      wkStatus(ctx, row.status);
      wkStatus(ctx, row.status);
      const check = (where) => {
        const bands = wkAll(ctx, "cn-band");
        assert.equal(bands.length, 1, `${row.name} ${where}: bands`);
        const band = bands[0];
        assert.equal(band.getAttribute("role"), "status", `${row.name} ${where}`);
        assert.ok(!kit.isHidden(band), `${row.name} ${where}: hidden`);
        assert.match(kit.visibleText(band), row.words, `${row.name} ${where}`);
        for (let n = band.parentNode; n && n.nodeType === 1; n = n.parentNode) {
          assert.notEqual(n.getAttribute("role"), "comment", `${row.name} ${where}: inside a note`);
        }
        const line = wkAll(ctx, "cn-status")[0];
        assert.equal(line.getAttribute("role"), "status", `${row.name} ${where}: status line`);
        assert.match(kit.visibleText(line), row.words, `${row.name} ${where}: status words`);
        assert.equal(wkAll(ctx, "cn-status-mark").filter((m) => line.contains ? line.contains(m) : kit.descendants(line).includes(m)).length, 1, `${row.name} ${where}: mark`);
      };
      check("closed list");
      nlControl(ctx).click();
      assert.equal(nlControl(ctx).getAttribute("aria-expanded"), "true");
      check("list open");
      ctx.layer.viewSlide("s2");
      check("slide s2 with the list open");
      nlControl(ctx).click();
      ctx.layer.viewSlide("s1");
      check("slide s1");
    }
  });

  it("removes the band when the status turns done or null, shows ready, ignores a bogus state and returns on a new working status", () => {
    /** Adversarial where: the band stays after done (Compass looks busy forever), the done line keeps
     *  the working words or lacks "ready", a null status leaves the band, a status with an unknown
     *  state draws a band, or the band cannot come back for a second send. */
    const ctx = startLayer({ options: { icons: WK_ICONS } });
    wkStatus(ctx, wkWorking());
    assert.equal(wkAll(ctx, "cn-band").length, 1);
    wkStatus(ctx, wkDone);
    assert.equal(wkAll(ctx, "cn-band").length, 0, "band after done");
    const line = wkAll(ctx, "cn-status")[0];
    assert.match(kit.visibleText(line), /ready/i);
    assert.doesNotMatch(kit.visibleText(line), /Compass is working/);
    wkStatus(ctx, wkWorking("Again"));
    assert.equal(wkAll(ctx, "cn-band").length, 1, "band on the second send");
    wkStatus(ctx, null);
    assert.equal(wkAll(ctx, "cn-band").length, 0, "band after null");
    wkStatus(ctx, wkWorking());
    wkStatus(ctx, { state: "loading", text: "x", step: null, of: null });
    assert.equal(wkAll(ctx, "cn-band").filter((b) => !kit.isHidden(b)).length, 1, "an unknown state must leave the last good status as it was");
    wkStatus(ctx, wkDone);
    wkStatus(ctx, { state: "loading", text: "x", step: null, of: null });
    assert.equal(wkAll(ctx, "cn-band").length, 0, "an unknown state after done");
  });

  it("draws the mark with the icon set's current icon while working and its ready icon once done, and words alone with no icon map", () => {
    /** Adversarial where: the mark uses the note icons or one icon for both states, the done mark keeps
     *  the working icon, or a page with no icon map breaks the status line or prints `#undefined`. */
    const uses = (ctx) => wkAll(ctx, "cn-status-mark").flatMap((m) => kit.descendants(m).filter((e) => e.localName === "use").map(kit.useId));
    const ctx = startLayer({ options: { icons: WK_ICONS } });
    addSprite(ctx, Object.values(WK_ICONS));
    wkStatus(ctx, wkWorking());
    assert.deepEqual(uses(ctx), [WK_ICONS.current]);
    wkStatus(ctx, wkDone);
    assert.deepEqual(uses(ctx), [WK_ICONS.ready]);
    for (const icons of [undefined, {}, { ready: WK_ICONS.ready }]) {
      const bare = startLayer({ options: { icons } });
      wkStatus(bare, wkWorking());
      assert.equal(wkAll(bare, "cn-band").length, 1, JSON.stringify(icons));
      assert.match(kit.visibleText(wkAll(bare, "cn-status")[0]), /Compass is working/);
      assert.ok(!uses(bare).includes("undefined") && !uses(bare).includes(undefined), JSON.stringify(icons));
    }
  });

  it("moves the band by a style rule and stops it, keeping it shown with its words, under reduced motion", () => {
    /** Adversarial where: the band has no keyframes so it never moves, the animation names a keyframe
     *  that is not defined, reduced motion leaves the band or the mark moving, reduced motion hides
     *  the band (so the human cannot tell Compass works), or the band takes pointer events. */
    const ctx = startLayer();
    const css = wkCss(ctx);
    const media = wkBlock(css, /@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)/);
    assert.ok(media, "no prefers-reduced-motion block");
    const bandRule = wkBlock(css.replace(media, ""), /\.cn-band\s*\{/);
    assert.ok(bandRule, "no .cn-band rule outside the media block");
    const named = /animation\s*:\s*([A-Za-z_][\w-]*)/.exec(bandRule);
    assert.ok(named, `the band rule has no animation: ${bandRule}`);
    assert.match(css, new RegExp(`@keyframes\\s+${named[1]}\\b`));
    assert.match(bandRule, /pointer-events\s*:\s*none/);
    assert.match(bandRule, /position\s*:\s*fixed/);
    assert.match(bandRule, /top\s*:\s*0/);
    for (const cls of ["cn-band", "cn-status-mark"]) {
      const rule = wkBlock(media, new RegExp(`\\.${cls}[^{]*\\{`));
      assert.ok(rule, `reduced motion does not mention .${cls}`);
      assert.match(rule, /animation(-name)?\s*:\s*none/, cls);
      assert.doesNotMatch(rule, /display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0\s*[;}]/, `${cls} hidden under reduced motion`);
    }
    wkStatus(ctx, wkWorking());
    assert.match(kit.visibleText(wkAll(ctx, "cn-band")[0]), /Compass is working/);
  });
});

describe("layer: Compass working band when the review closes", () => {
  it("removes the band when the host reports the review finished while the status is working", () => {
    /** Adversarial where: `finished` is handled apart from the status, so a review closed while Compass
     *  reports working keeps its band moving over a page nothing works on. */
    const ctx = startLayer();
    wkStatus(ctx, wkWorking());
    assert.equal(wkAll(ctx, "cn-band").length, 1);
    ctx.layer.receive({ type: "finished" });
    assert.equal(wkAll(ctx, "cn-band").length, 0, "the band stays on a finished review");
  });
});

describe("layer: Send carries unsaved note text and changed answers", () => {
  it("sends a note whose text was typed but not yet saved", () => {
    /** Adversarial where: words typed in a note's field without saving it are left out, so Send says
     *  there is nothing to send while the reader sees their note on the page. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    const n = ctx.doc.querySelectorAll("textarea").filter((t) => !kit.isHidden(t)).pop();
    kit.type(n, "typed, never saved");
    sendButton(ctx).click();
    const sends = ctx.host.of("send");
    assert.equal(sends.length, 1);
    assert.deepEqual(sends[0].notes, [id]);
    assert.equal(savedNote(ctx, id).messages.pop().text, "typed, never saved");
  });

  it("turns Send back on after the host could not save a send, says why, and the next Send resaves the notes", () => {
    /** Adversarial where: a send the service refused leaves the page sent with Send off and nothing
     *  said, an old send's failure undoes a later send, or the retry goes without the notes the
     *  service lacked. */
    const ctx = startLayer();
    const id = ctx.layer.draw({ cardId: "c1", area: AREA.first, kind: "note" });
    const n = ctx.doc.querySelectorAll("textarea").filter((t) => !kit.isHidden(t)).pop();
    kit.type(n, "typed, never saved");
    sendButton(ctx).click();
    assert.equal(ctx.host.of("send").length, 1);
    assert.ok(sendButton(ctx).disabled, "Send is off while the send is out");
    ctx.layer.receive({ type: "send-failed", n: 7, error: "stale" });
    assert.ok(sendButton(ctx).disabled, "the failure of a send that is not the latest turned Send on");
    const notesBefore = ctx.host.of("notes").length;
    ctx.layer.receive({ type: "send-failed", n: 1, error: "the notes file does not hold it" });
    assert.ok(!sendButton(ctx).disabled, "Send stayed off after the send failed");
    assert.match(pageText(ctx), /Not sent: the notes file does not hold it/);
    sendButton(ctx).click();
    const sends = ctx.host.of("send");
    assert.equal(sends.length, 2);
    assert.equal(sends[1].n, 1, "the retry reuses the number of the send that did not go");
    assert.deepEqual(sends[1].notes, [id]);
    assert.ok(ctx.host.of("notes").length > notesBefore, "the retry did not save the notes again");
  });

  it("names the unsaved text that holds a new version back, and takes the words away once it is stored", () => {
    /** Adversarial where: the person waits for a page that does not come and nothing says why, or the
     *  words stay after the text is stored or show for a page that only waits for the typing. */
    const ctx = startLayer();
    const line = () => {
      const held = kit.descendants(ctx.doc.body).find((e) => e.getAttribute("class") === "cn-held-back");
      assert.equal(held.getAttribute("role"), "status");
      return kit.isHidden(held) ? null : held.textContent;
    };
    assert.equal(line(), null);
    ctx.layer.receive({ type: "page", state: "stale" });
    assert.equal(line(), null);
    ctx.layer.receive({ type: "page", state: "stale", unsaved: true });
    assert.equal(line(), "A new version waits until your text is stored.");
    ctx.layer.receive({ type: "page", state: "stale" });
    assert.equal(line(), null);
    ctx.layer.receive({ type: "page", state: "stale", unsaved: true });
    ctx.layer.receive({ type: "page", state: "idle" });
    assert.equal(line(), null);
  });

  it("sends when only an answer changed, and not again until an answer changes", () => {
    /** Adversarial where: a page whose only input is a written answer refuses Send with "no open
     *  notes", or the same unchanged answers are sent again and use up a round. */
    const ctx = startAnswerLayer();
    typeInto(ctx, "q1", "different faces for each");
    buttonNamed(ctx, /^Send to Compass/).click();
    assert.equal(ctx.host.of("send").length, 1);
    assert.deepEqual(ctx.host.of("send")[0].notes, []);
    const ready = { type: "status", status: { state: "done", text: "Ready", step: null, of: null } };
    ctx.layer.receive(ready);
    buttonNamed(ctx, /^Send to Compass/).click();
    assert.equal(ctx.host.of("send").length, 1, "unchanged answers were sent again");
    chooseRadio(ctx, "q1.g1", "wrong");
    buttonNamed(ctx, /^Send to Compass/).click();
    assert.equal(ctx.host.of("send").length, 2);
  });
});

// ======================================================================
// Deleting one message of the human from a note.
// ======================================================================
describe("layer: deleting one message", () => {
  const rowsOf = (ctx, id) => kit.descendants(ensureOpen(ctx, id)).filter((e) => e.hasAttribute("data-author"));
  const deleteIn = (row) => kit.descendants(row).find((e) => e.localName === "button" && kit.accName(e) === "Delete this message") || null;
  const rowText = (row) => kit.descendants(row).find((e) => e.className === "cn-text").textContent;
  const rowNamed = (ctx, id, text) => {
    const found = rowsOf(ctx, id).find((r) => rowText(r) === text);
    assert.ok(found, `no message "${text}" in note ${id}`);
    return found;
  };

  it("takes one of several messages of the human out of the note, records it in removed and keeps the note", () => {
    /** Adversarial where: the delete takes the whole note, the wrong message (the first or the last),
     *  a message of Compass, leaves the row on the page, or saves without naming what it took out. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "one");
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "an answer", 30)])] });
    ctx.clock.set(T0 + 60000);
    ctx.layer.say(id, "two");
    ctx.layer.say(id, "three");
    const gone = savedNote(ctx, id).messages.find((m) => m.text === "two");
    deleteIn(rowNamed(ctx, id, "two")).click();
    const saved = savedNote(ctx, id);
    assert.equal(saved.deleted, false, "the note itself stays");
    assert.deepEqual(saved.messages.map((m) => [m.author, m.text]), [["human", "one"], ["compass", "an answer"], ["human", "three"]]);
    assert.deepEqual(saved.removed, [{ author: "human", at: gone.at }]);
    assert.deepEqual(rowsOf(ctx, id).map(rowText), ["one", "an answer", "three"]);
    assert.ok(badges(ctx).some((b) => b.getAttribute("data-note-id") === id), "the badge stays");
  });

  it("offers Delete on each message of the human and on none from Compass", () => {
    /** Adversarial where: a message of Compass can be deleted, a message of the human has no control,
     *  the control has no accessible name, or it is not a native button the keyboard reaches. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "mine");
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [msg("compass", "theirs", 30), msg("compass", "more", 31)])] });
    ctx.clock.set(T0 + 60000);
    ctx.layer.say(id, "mine again");
    const rows = rowsOf(ctx, id);
    assert.deepEqual(rows.map((r) => [r.getAttribute("data-author"), !!deleteIn(r)]),
      [["human", true], ["compass", false], ["compass", false], ["human", true]]);
    const control = deleteIn(rows[0]);
    assert.equal(control.localName, "button");
    assert.equal(control.getAttribute("type"), "button");
    assert.ok(/Delete/.test(kit.visibleText(control)), "the control shows the word Delete");
  });

  it("leaves a note whose only message was deleted on the page with no messages, and Send leaves it out", () => {
    /** Adversarial where: deleting the last message deletes or resolves the note, or the empty note is
     *  handed to Compass as open at the next Send. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "only words");
    deleteIn(rowNamed(ctx, id, "only words")).click();
    const saved = savedNote(ctx, id);
    assert.deepEqual([saved.deleted, saved.resolved, saved.messages.length, saved.removed.length], [false, false, 0, 1]);
    assert.ok(badges(ctx).some((b) => b.getAttribute("data-note-id") === id));
    assert.equal(rowsOf(ctx, id).length, 0);
    sendButton(ctx).click();
    assert.equal(ctx.host.of("send").length, 0, "an empty note was sent");
    ctx.layer.say(id, "fresh words");
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send")[0].notes, [id], "a message added later makes it open again");
  });

  it("never brings a deleted message back: not from a reply, not from a stale saved copy at reload", () => {
    /** Adversarial where: the union of the page's messages with a reply that still holds the deleted
     *  message (the file merged before the delete reached it) adds it back, or a reload from a file that
     *  still lists it shows it again. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "keep this");
    ctx.layer.say(id, "take this out");
    const stale = clone(savedNote(ctx, id));
    deleteIn(rowNamed(ctx, id, "take this out")).click();
    ctx.layer.receive({ type: "replies", notes: [{ id, messages: stale.messages.concat([msg("compass", "an answer", 900)]) }] });
    assert.deepEqual(rowsOf(ctx, id).map(rowText), ["keep this", "an answer"]);
    ctx.layer.say(id, "later");
    assert.ok(!savedNote(ctx, id).messages.some((m) => m.text === "take this out"), "the next save carries it again");
    const file = clone(lastNotes(ctx));
    file.find((n) => n.id === id).messages.push(stale.messages[1]);
    const reloaded = startLayer({ options: { saved: { notes: file } } });
    assert.deepEqual(rowsOf(reloaded, id).map(rowText), ["keep this", "an answer", "later"]);
  });

  it("does not hand a deleted message to Compass: a note whose last message of the human is deleted after a reply is not sent", () => {
    /** Adversarial where: Send still names a note whose open message was deleted, or drops a note that
     *  still ends with a message of the human. */
    const ctx = startLayer();
    const a = writeNote(ctx, "c1", AREA.first, "still open");
    const b = writeNote(ctx, "c1", AREA.far, "asked");
    ctx.layer.receive({ type: "replies", notes: [replyTo(b, [msg("compass", "answered", 30)])] });
    ctx.clock.set(T0 + 60000);
    ctx.layer.say(b, "a follow up I take back");
    deleteIn(rowNamed(ctx, b, "a follow up I take back")).click();
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.of("send")[0].notes, [a]);
    assert.ok(!lastNotes(ctx).some((n) => n.messages.some((m) => m.text === "a follow up I take back")));
  });

  it("moves focus to the next Delete, else the text field, and is switched off when the review is finished", () => {
    /** Adversarial where: focus is lost to the page body after a delete, or a finished review still
     *  takes a delete. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "first");
    ctx.layer.say(id, "second");
    deleteIn(rowNamed(ctx, id, "first")).click();
    assert.equal(ctx.doc.activeElement, deleteIn(rowNamed(ctx, id, "second")));
    deleteIn(rowNamed(ctx, id, "second")).click();
    assert.equal(ctx.doc.activeElement, textareaOf(ctx, id));
    ctx.layer.say(id, "third");
    ctx.layer.receive({ type: "finished" });
    const control = deleteIn(rowNamed(ctx, id, "third"));
    assert.ok(isOff(control));
    const before = ctx.host.of("notes").length;
    control.click();
    assert.equal(ctx.host.of("notes").length, before, "a finished review saved a delete");
  });
});

// ======================================================================
// One order for notes everywhere: their place in the document.
// ======================================================================
describe("layer: notes keep document order", () => {
  // Written in an order unlike the document's: the far words of c1, card c3 (slide 2), the first
  // words of c1, then card c2. Document order: first words of c1, far words of c1, c2, c3.
  function written(ctx) {
    const far = writeNote(ctx, "c1", AREA.far, "far words");
    const onC3 = writeNote(ctx, "c3", AREA.c3text, "on the cold start card");
    const first = writeNote(ctx, "c1", AREA.first, "first words");
    const onC2 = writeNote(ctx, "c2", AREA.c2text, "on the rollout card");
    return { order: [first, far, onC2, onC3] };
  }
  const threadIds = (ctx) => everything(ctx).filter((e) => e.getAttribute("role") === "comment").map((e) => e.getAttribute("data-note-id"));
  const badgeIds = (ctx) => badges(ctx).map((b) => b.getAttribute("data-note-id"));
  const numberOf = (ctx, id) => /^Note (\d+) on /.exec(badgeOf(ctx, id).getAttribute("aria-label"))[1];
  function assertOrder(ctx, order, when) {
    assert.deepEqual(threadIds(ctx), order, `${when}: threads`);
    assert.deepEqual(badgeIds(ctx), order, `${when}: marks`);
    assert.deepEqual(order.map((id) => numberOf(ctx, id)), ["1", "2", "3", "4"], `${when}: numbers`);
    nlOpen(ctx);
    assert.deepEqual(nlIds(ctx), order, `${when}: the notes list`);
  }

  it("lists threads, marks, numbers, the notes list and Send in document order before and after replies and a reload", () => {
    /** Adversarial where: notes keep the order they were written in, a reply moves its note to the top
     *  or the end (ordered by last activity), Send names notes in another order, or a reload of the file
     *  with the replies orders them otherwise. */
    const ctx = startLayer();
    const { order } = written(ctx);
    assertOrder(ctx, order, "as written");
    const [first, far, onC2, onC3] = order;
    ctx.layer.receive({ type: "replies", notes: [
      replyTo(onC3, [msg("compass", "answer on c3", 100)]),
      replyTo(first, [msg("compass", "answer on first", 300)]),
      replyTo(onC2, [msg("compass", "answer on c2", 200)]),
    ] });
    assertOrder(ctx, order, "after replies");
    ctx.clock.set(T0 + 400000);
    ctx.layer.say(far, "more on far");
    assertOrder(ctx, order, "after a later message");
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.last("send").notes, [far], "only the note waiting on Compass");
    for (const id of [first, onC2, onC3]) ctx.layer.say(id, "follow up");
    ctx.layer.receive({ type: "status", status: { state: "done", text: "Ready", step: null, of: null } });
    sendButton(ctx).click();
    assert.deepEqual(ctx.host.last("send").notes, order, "Send names the notes in document order");
    const reloaded = startLayer({ options: { saved: { notes: lastNotes(ctx) } } });
    assertOrder(reloaded, order, "after a reload");
  });

  it("inserts a new note at its place and leaves the others in order", () => {
    /** Adversarial where: a new note goes to the end or the start, or its arrival reorders the rest. */
    const ctx = startLayer();
    const { order } = written(ctx);
    const mid = writeNote(ctx, "c1", AREA.mid, "middle words");
    const want = [order[0], mid, ...order.slice(1)];
    assert.deepEqual(threadIds(ctx), want);
    assert.deepEqual(badgeIds(ctx), want);
    nlOpen(ctx);
    assert.deepEqual(nlIds(ctx), want);
  });

  it("shows the messages of a thread oldest first, the human's and Compass's by time, whatever zone a time is written in", () => {
    /** Adversarial where: replies are appended after the human's later messages, messages are grouped by
     *  author, or a time with a zone offset is read as UTC and sorts out of place. */
    const ctx = startLayer();
    const id = writeNote(ctx, "c1", AREA.first, "opening");
    ctx.clock.set(T0 + 100000);
    ctx.layer.say(id, "second, from the human");
    const second = savedNote(ctx, id).messages[1].at;
    const before = new Date(Date.parse(second.replace("000+00:00", "Z")) - 30000);
    const shifted = `${new Date(before.getTime() + 2 * 3600000).toISOString().slice(0, 19)}.000000+02:00`;
    ctx.layer.receive({ type: "replies", notes: [replyTo(id, [
      { author: "compass", at: isoMicro(T0 + 900000), text: "latest, from Compass" },
      { author: "compass", at: shifted, text: "between, from Compass" },
    ])] });
    const texts = kit.descendants(ensureOpen(ctx, id)).filter((e) => e.hasAttribute("data-author")).map((r) => kit.descendants(r).find((e) => e.className === "cn-text").textContent);
    assert.deepEqual(texts, ["opening", "between, from Compass", "second, from the human", "latest, from Compass"]);
    const reloaded = startLayer({ options: { saved: { notes: lastNotes(ctx).map((n) => (n.id === id ? { ...n, messages: n.messages.concat([{ author: "compass", at: shifted, text: "between, from Compass" }, { author: "compass", at: isoMicro(T0 + 900000), text: "latest, from Compass" }]) } : n)) } } });
    const again = kit.descendants(ensureOpen(reloaded, id)).filter((e) => e.hasAttribute("data-author")).map((r) => kit.descendants(r).find((e) => e.className === "cn-text").textContent);
    assert.deepEqual(again, texts, "a reload shows the same order");
  });
});

// ======================================================================
// The page's order of notes, shared with reviewlib.notes_in_page_order.
// ======================================================================
describe("notes in page order: the cases shared with the wait", () => {
  const fs = require("node:fs");
  const CASES = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "cli", "tests", "fixtures", "notes_order", "cases.json"), "utf8"));

  it("orders every shared case as the wait does", () => {
    /** Adversarial where: the page and the wait order notes by different rules, so the notes Compass is
     *  handed come in another order than the human sees them. */
    for (const c of CASES.cases) assert.deepEqual(notes().notesInPageOrder(clone(c.notes), CASES.slides).map((n) => n.id), c.order, c.name);
  });

  // Two cards side by side on slide s1 and one card on slide s2.
  function sideBySide() {
    const left = makeCard("left", "Left card", "words on the left card", { box: { x: 0, y: 0, w: 300, h: 400 } });
    const right = makeCard("right", "Right card", "words on the right card", { box: { x: 320, y: 0, w: 300, h: 400 } });
    const lower = makeCard("lower", "Lower card", "words on the lower card", { box: { x: 0, y: 500, w: 620, h: 300 } });
    return { slides: [makeSlide("s1", "One", 1, [left, right]), makeSlide("s2", "Two", 2, [lower])] };
  }

  it("writes each mark's spot on its slide, so the saved notes order as the page shows them", () => {
    /** Adversarial where: the page saves no spot (the wait cannot know the place on the slide), the spot
     *  is relative to the card (so a low mark on the right card sorts before a high mark on the left one),
     *  or the page's own order and the order of its saved notes differ for cards side by side. */
    const page = sideBySide();
    const ctx = startLayer({ page });
    const ids = [
      ctx.layer.draw({ cardId: "left", area: { x: 20, y: 300, w: 40, h: 20 } }),
      ctx.layer.draw({ cardId: "right", area: { x: 400, y: 60, w: 40, h: 20 } }),
      ctx.layer.draw({ cardId: "lower", area: { x: 20, y: 600, w: 40, h: 20 } }),
      ctx.layer.draw({ cardId: "left", area: { x: 20, y: 60, w: 40, h: 20 } }),
      ctx.layer.draw({ cardId: "right", area: { x: 400, y: 200, w: 40, h: 20 } }),
    ];
    for (const id of ids) ctx.layer.say(id, `words of ${id}`);
    const want = [ids[3], ids[1], ids[4], ids[0], ids[2]];
    assert.deepEqual(badges(ctx).map((b) => b.getAttribute("data-note-id")), want, "the page's order");
    const saved = lastNotes(ctx);
    for (const n of saved) assert.ok(Number.isFinite(n.anchor.spot.y) && Number.isFinite(n.anchor.spot.x), `${n.id} has no spot`);
    const slides = page.slides.map((s) => ({ id: s.id, cards: s.cards.map((c) => c.id) }));
    assert.deepEqual(notes().notesInPageOrder(saved, slides).map((n) => n.id), want, "the saved notes' order");
    const right = saved.find((n) => n.id === ids[1]).anchor.spot;
    assert.ok(right.x > 0.5 && right.y < 0.25, `the spot ${JSON.stringify(right)} is not on the slide`);
  });
});

describe("layer: every note's unsent words come back", () => {
  it("puts the words of each note's draft back in that note's field when the page loads", () => {
    /** Adversarial where: the page restores one draft only, so a page that loads again shows the words
     *  of the note typed last and drops the words typed in every other note. */
    const saved = {
      notes: [cliNote("n1", "c1", "Latency budget", [msg("human", "too low", 0)]),
        cliNote("n2", "c3", "Cold start risk", [msg("human", "name the gate", 1)])],
      draft: "second words", draft_note: "n2",
      drafts: { n1: "first words", n2: "second words" },
      status: null, tour: [],
    };
    const ctx = startLayer({ options: { saved } });
    const values = ctx.doc.querySelectorAll("textarea").map((t) => t.value);
    assert.ok(values.includes("first words"), JSON.stringify(values));
    assert.ok(values.includes("second words"), JSON.stringify(values));
  });
});
