// Offsets of card.blocks as the page's measuring script (`boot` in notes.js) writes them, run with `node --test`.
//
// Themes: text blocks measured over words that hold astral characters, combining marks and CRLF line ends;
// blocks that hold only text the layer skips; nested blocks.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const layer = require(path.join(__dirname, "..", "compass-review", "notes.js"));

const rect = (x, y, w, h) => ({ left: x, top: y, width: w, height: h });
const node = (value, holder) => ({ nodeValue: value, parentNode: holder });
// A text block element holding the given text nodes; `within` names the selectors its closest() answers.
function block(name, nodes, box, { within = [] } = {}) {
  const el = { nodeName: name, getBoundingClientRect: () => box, contains: (n) => nodes.includes(n), closest: (sel) => (within.includes(sel) ? el : null) };
  for (const n of nodes) n.parentNode = { nodeName: name, closest: (sel) => (within.includes(sel) ? el : null) };
  return el;
}

// Boots the layer on a one-card page and returns the card as measured.
function measuredCard(blocks, nodes) {
  const cardEl = {
    getAttribute: (k) => (k === "data-card-id" ? "c1" : null),
    getBoundingClientRect: () => rect(0, 0, 500, 400),
    querySelector: () => null,
    querySelectorAll: (sel) => (/^p,li/.test(sel) ? blocks : []),
  };
  const slideEl = { getAttribute: (k) => (k === "data-slide-id" ? "s1" : null), querySelector: () => null, querySelectorAll: (sel) => (sel === "[data-card-id]" ? [cardEl] : []) };
  let at = 0;
  const doc = {
    getElementById: () => ({ textContent: "{}" }),
    body: { getAttribute: () => "{}" },
    documentElement: { getBoundingClientRect: () => rect(0, 0, 1000, 800) },
    querySelector: () => null,
    querySelectorAll: (sel) => (sel === "[data-slide-id]" ? [slideEl] : []),
    addEventListener() {},
    createTreeWalker: () => { at = 0; return { nextNode: () => nodes[at++] || null }; },
    createRange: () => {
      const r = { setStart(n, i) { r.start = i; }, setEnd(n, i) { r.end = i; }, getBoundingClientRect: () => rect(r.start * 10, 5, (r.end - r.start) * 10, 12) };
      return r;
    },
  };
  const win = { addEventListener() {} };
  const saved = ["document", "window", "NodeFilter"].map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]);
  Object.assign(globalThis, { document: doc, window: win, NodeFilter: { SHOW_TEXT: 4 } });
  const realMount = layer.mount;
  let options = null;
  layer.mount = (o) => { options = o; return { receive() {}, viewSlide() {}, refresh() {}, reposition() {} }; };
  try {
    layer.boot({ post() {}, listen() {} });
    return options.measure().slides[0].cards[0];
  } finally {
    layer.mount = realMount;
    for (const [k, d] of saved) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; }
  }
}

describe("page measuring of text blocks: offsets slice the card's own text", () => {
  const words = (s) => s.match(/\S+/g).join(" ");

  it("gives each block offsets that slice exactly its own words out of card.text", () => {
    /** Adversarial where: block offsets are counted in code points or graphemes instead of the UTF-16
     *  units card.text is sliced in (an emoji or a combining mark shifts every later block), a CRLF or a
     *  run of blanks inside a block is counted as characters, a block that follows a block of skipped
     *  text starts at the wrong place, or an end lands one past the block's last word. */
    const rows = [
      { name: "astral and combining marks before a second block", texts: ["\u{1F600} caf\u0065\u0301 \u{1F468}\u200D\u{1F469}", "after  the\r\nmarks"] },
      { name: "CRLF and blanks only", texts: ["one\r\ntwo\r\n", "\t three  \r\n four"] },
      { name: "single character blocks", texts: ["a", "b", "c"] },
    ];
    for (const row of rows) {
      const nodes = row.texts.map((t) => node(t));
      const blocks = nodes.map((n, i) => block("P", [n], rect(0, 20 * i, 400, 18)));
      const card = measuredCard(blocks, nodes);
      assert.equal(card.blocks.length, row.texts.length, row.name);
      card.blocks.forEach((b, i) => assert.equal(card.text.slice(b.start, b.end), words(row.texts[i]), `${row.name}: block ${i}`));
    }
  });

  it("measures a block holding text from several nodes as one stretch, and skips a block with only the layer's text", () => {
    /** Adversarial where: a block split over inline elements takes only its first node's words, a block
     *  holding only text of the layer or of a data-answer-id widget gets a block of offsets into words
     *  that are not its own (or start 0, end 0), or a block after it is shifted by the skipped text. */
    const a1 = node("Hello "), a2 = node("wor"), a3 = node("ld");
    const skippedText = node("LAYER TEXT");
    const tail = node("tail \u{1F600}x");
    const split = block("P", [a1, a2, a3], rect(0, 0, 400, 18));
    const hidden = block("P", [skippedText], rect(0, 20, 400, 18), { within: [".cn-layer"] });
    const last = block("LI", [tail], rect(0, 40, 400, 18));
    skippedText.parentNode.nodeName = "DIV";
    const card = measuredCard([split, hidden, last], [a1, a2, a3, skippedText, tail]);
    assert.equal(card.blocks.length, 2, "the layer-only block is not a block");
    assert.equal(card.text.slice(card.blocks[0].start, card.blocks[0].end), "Hello wor ld");
    assert.equal(card.text.slice(card.blocks[1].start, card.blocks[1].end), "tail \u{1F600}x");
  });

  it("keeps a nested block and its container as two blocks, each slicing its own words, and omits an undrawn block", () => {
    /** Adversarial where: a list item holding a paragraph (or a block quote holding a paragraph) drops
     *  one of the pair, gives the inner block the outer's offsets, or reports a block with a zero box that
     *  the layer can never outline; boundary: a box of width 0 beside a box of height 1. */
    const n1 = node("outer words"), n2 = node("inner words"), n3 = node("flat"), n4 = node("thin");
    const outer = block("LI", [n1, n2], rect(0, 0, 400, 40));
    const inner = block("P", [n2], rect(0, 20, 400, 18));
    const flat = block("P", [n3], rect(0, 60, 0, 18));
    const thin = block("P", [n4], rect(0, 80, 400, 1));
    const card = measuredCard([outer, inner, flat, thin], [n1, n2, n3, n4]);
    assert.deepEqual(card.blocks.map((b) => card.text.slice(b.start, b.end)), ["outer words inner words", "inner words", "thin"]);
  });
});
