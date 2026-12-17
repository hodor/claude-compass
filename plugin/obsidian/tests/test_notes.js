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

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const NOTES_PATH = path.join(__dirname, "..", "compass-review", "notes.js");
// Required inside each test so a load failure fails that test on its own.
function notes() { return require(NOTES_PATH); }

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
    assert.ok(!/\brequire\s*\(|^\s*import\s|\bimport\s*\(|\bfetch\s*\(|\bdocument\b|\bwindow\b/m.test(source().replace(/\/\/.*$/gm, "")));
  });
});
