// Select mode where the pointer, the keyboard, the layout and the slide in view meet, run with `node --test`.
//
// Themes: a click away from the pointer position the outline came from, a keyboard with no pointer, an
// outline that survives a slide change, Escape pressed inside an open note, a slide id the page does not
// hold, and a pointer that leaves the page.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

// The helpers of test_notes.js are read from its source with `describe` and `it` made inert.
const helpers = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const inert = { describe: () => {}, it: () => {} };
  const fakeRequire = (name) => (name === "node:test" ? inert : require(name));
  const names = ["kit", "startLayer", "layerPage", "cardOf", "closeBox", "everything", "badges", "buttonNamed",
    "surfaceOf", "savedNote", "writeNote", "openNote", "threadOf", "textareaOf", "AREA", "ICONS"];
  return new Function("require", "__dirname", `${source}\n;return { ${names.join(", ")} };`)(fakeRequire, __dirname);
})();
const { kit, startLayer, layerPage, closeBox, everything, badges, buttonNamed, surfaceOf, savedNote, writeNote, threadOf, textareaOf, AREA, ICONS } = helpers;

describe("select mode: click targets, keyboard start, slide changes, Escape, unknown slide, pointer leave", () => {
  const start = (extra = {}) => startLayer({ page: layerPage(), options: { icons: { ...ICONS, select: "ic-select-91" }, ...extra } });
  const selBtn = (ctx) => buttonNamed(ctx, /^Select$/);
  const at = (ctx, type, p) => surfaceOf(ctx).dispatchEvent({ type, bubbles: true, pointerId: 1, button: 0, clientX: p.x, clientY: p.y });
  const outline = (ctx) => everything(ctx).find((e) => /(^|\s)cn-outline(\s|$)/.test(e.getAttribute("class") || "") && !kit.isHidden(e)) || null;
  const outBox = (e) => ({ x: parseFloat(e.style.left), y: parseFloat(e.style.top), w: parseFloat(e.style.width), h: parseFloat(e.style.height) });
  const key = (ctx, name) => kit.key(surfaceOf(ctx), name);
  const cardOfPage = (ctx) => ctx.page.slides[0].cards[0];
  const IN_NODE_A = { x: 50, y: 550 };
  const IN_PIC_ONLY = { x: 300, y: 640 };
  const IN_C2_ONLY = { x: 500, y: 600 };
  const IN_C1 = { x: 600, y: 300 };

  it("notes the outlined parent for a click anywhere inside it, and re-targets for a click outside it", () => {
    /** Adversarial where: the click after ArrowUp outlines again from the click point and notes the
     *  element under it instead of the parent the keys chose; boundary: a click at another point of the
     *  parent's box, and a click outside the box that must act as a fresh pointer move. */
    const inside = start();
    selBtn(inside).click();
    at(inside, "pointermove", IN_NODE_A);
    key(inside, "ArrowUp");
    at(inside, "click", IN_PIC_ONLY);
    assert.equal(savedNote(inside, badges(inside)[0].getAttribute("data-note-id")).anchor.element_id, "pic");

    const outside = start();
    selBtn(outside).click();
    at(outside, "pointermove", IN_NODE_A);
    key(outside, "ArrowUp");
    at(outside, "click", IN_C2_ONLY);
    const anchor = savedNote(outside, badges(outside)[0].getAttribute("data-note-id")).anchor;
    assert.equal(anchor.card_id, "c2");
    assert.equal(anchor.element_id ?? null, null, "a click outside the parent is not a note on the parent");
  });

  it("starts at the first card for the arrow keys with no pointer, walks down into the card, and Enter alone notes nothing", () => {
    /** Adversarial where: with no pointer position the arrow keys do nothing, so a keyboard cannot
     *  reach an element, or Down from the card cannot enter it; boundary: Enter before any arrow key. */
    const ctx = start();
    selBtn(ctx).click();
    key(ctx, "Enter");
    assert.equal(badges(ctx).length, 0);
    key(ctx, "ArrowDown");
    closeBox(outBox(outline(ctx)), { x: 0, y: 0, w: 700, h: 400 }, "the first card");
    key(ctx, "Escape");
    selBtn(ctx).click();
    key(ctx, "ArrowUp");
    closeBox(outBox(outline(ctx)), { x: 0, y: 0, w: 700, h: 400 }, "Up with no pointer also starts at the first card");

    const deep = start();
    cardOfPage(deep).blocks = [{ start: 0, end: 28, box: { x: 0, y: 10, w: 224, h: 50 } }, { start: 29, end: 64, box: { x: 232, y: 10, w: 280, h: 50 } }];
    selBtn(deep).click();
    key(deep, "ArrowDown");
    key(deep, "ArrowDown");
    closeBox(outBox(outline(deep)), { x: 232, y: 10, w: 280, h: 50 }, "Down with no Up path goes to the largest element inside");
    key(deep, "ArrowDown");
    closeBox(outBox(outline(deep)), { x: 232, y: 10, w: 280, h: 50 }, "Down at a leaf stays");
  });

  it("hides the outline when the slide in view changes", () => {
    /** Adversarial where: the outline of a card of the slide left behind stays over the next slide. */
    const ctx = start();
    selBtn(ctx).click();
    at(ctx, "pointermove", IN_C1);
    assert.ok(outline(ctx));
    ctx.layer.viewSlide("s2");
    assert.equal(outline(ctx), null);
  });

  it("leaves select mode on Escape pressed in an open note, makes no note, and does not close the thread", () => {
    /** Adversarial where: Escape typed in a note's text field is taken only by the thread, so select
     *  mode stays on; boundary: the key is pressed on the textarea, not on the surface or bar. */
    const ctx = start();
    const id = writeNote(ctx, "c1", AREA.first, "first");
    const thread = threadOf(ctx, id);
    assert.ok(thread, "the thread is open");
    selBtn(ctx).click();
    kit.key(textareaOf(ctx, id), "Escape");
    assert.equal(selBtn(ctx).getAttribute("aria-pressed"), "false");
    assert.equal(badges(ctx).length, 1, "no new note");
    assert.ok(threadOf(ctx, id), "the one Escape ended select mode only");
  });

  it("outlines nothing and notes nothing when the slide in view is not on the page", () => {
    /** Adversarial where: an unknown slide id falls back to every slide, so a click notes a card of a
     *  slide that is not in view; boundary: the slide id of the mount option names no slide. */
    const ctx = start({ slide: "nowhere" });
    selBtn(ctx).click();
    at(ctx, "pointermove", IN_C1);
    assert.equal(outline(ctx), null);
    at(ctx, "click", IN_C1);
    assert.equal(badges(ctx).length, 0);
    assert.equal(selBtn(ctx).getAttribute("aria-pressed"), "true");
  });

  it("hides the outline when the pointer leaves the page, and outlines again when it returns", () => {
    /** Adversarial where: the outline stays over the last element after the pointer went to the toolbar. */
    const ctx = start();
    selBtn(ctx).click();
    at(ctx, "pointermove", IN_NODE_A);
    assert.ok(outline(ctx));
    surfaceOf(ctx).dispatchEvent({ type: "pointerleave", bubbles: false });
    assert.equal(outline(ctx), null);
    at(ctx, "pointermove", IN_NODE_A);
    closeBox(outBox(outline(ctx)), { x: 40, y: 540, w: 100, h: 50 }, "outlined again at the same point");
  });

  it("skips a null or non-object entry among the card's elements and still outlines the good ones", () => {
    /** Adversarial where: one null entry in card.elements throws out of the pointer handler, so select mode
     *  dies for the whole slide; asymmetric: a good element sits after the bad entries. */
    const ctx = start();
    const c2 = ctx.page.slides[0].cards[1];
    c2.elements = [null, 7, "pic", ...c2.elements];
    selBtn(ctx).click();
    at(ctx, "pointermove", IN_NODE_A);
    closeBox(outBox(outline(ctx)), { x: 40, y: 540, w: 100, h: 50 }, "the good node after bad entries");
  });

  it("shows a focus ring on the surface for keyboard focus while select mode is on, in the page palette", () => {
    /** Adversarial where: the surface hides its focus outline, so a keyboard user in select mode sees no
     *  sign that the keys reach it; the ring must be a :focus-visible rule on the select-mode surface and
     *  use the layer's accent colour, and the plain :focus rule must not out-rank it. */
    const ctx = start();
    const css = kit.descendants(ctx.root).filter((e) => e.localName === "style").map((e) => e.textContent).join("\n");
    const rule = /\.cn-layer\[data-select\] \.cn-surface:focus-visible\{([^}]*)\}/.exec(css);
    assert.ok(rule, "no :focus-visible rule for the select-mode surface");
    assert.match(rule[1], /outline:\s*2px solid var\(--cn-accent\)/);
    assert.doesNotMatch(rule[1], /outline:\s*none/);
  });
});
