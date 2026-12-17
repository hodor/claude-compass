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
// slideTitle, cardTitle } where `share` is the area as fractions of the
// element's box (the card's box when elementId is null).

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const NOTES_PATH = path.join(__dirname, "..", "compass-review", "notes.js");
// Loaded inside each test so a missing or broken module fails that test on its own.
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
    const area = wordArea(card, 4, 6); // "480 ms after"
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
