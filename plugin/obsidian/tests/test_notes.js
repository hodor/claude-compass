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
//   { type: "status", status }               { state, text, step, of } or null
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
const ICONS = { note: "ic-note-91", good: "ic-good-91", bad: "ic-bad-91", resolved: "ic-resolved-91" };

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

// A page with its layer mounted. `extra.options` override or add mount options.
function startLayer(extra = {}) {
  const doc = new kit.FakeDocument();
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
    buttonNamed(ctx, /^Delete/, ensureOpen(ctx, n1)).click();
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
    buttonNamed(ctx, /^Done$/).click();
    assert.equal(stepShown(ctx), null);
  });

  it("waits while you are typing in a note, then starts once", () => {
    /** Adversarial where: the tour opens over a note you are typing in and moves focus away, or it
     *  never starts after the typing ends. */
    const ctx = startLayer({ options: tourSaved(null, []) });
    ensureOpen(ctx, "n1");
    kit.type(textareaOf(ctx, "n1"), "half a sentence");
    finishRound(ctx);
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
    buttonNamed(ctx, /^Done$/).click();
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
