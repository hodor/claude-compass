// Edges of select mode that only the implementation reveals, run with `node --test`.
//
// Themes: elements of equal size, a layer whose origin is not the window's, a layout that changes under
// a visible outline, a keyboard with no pointer, an open thread with a draft, a finished review, and
// malformed entries among good ones in card.blocks and card.elements.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

// The helpers of test_notes.js (its stand-in DOM, page models and finders) are read from its source with
// `describe` and `it` made inert, so this file shares them without changing that file.
const helpers = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const inert = { describe: () => {}, it: () => {} };
  const fakeRequire = (name) => (name === "node:test" ? inert : require(name));
  const names = ["kit", "startLayer", "layerPage", "scaledPage", "cardOf", "closeBox", "everything", "badges", "buttonNamed",
    "surfaceOf", "savedNote", "writeNote", "openNote", "threadOf", "textareaOf", "isOff", "AREA", "ICONS"];
  return new Function("require", "__dirname", `${source}\n;return { ${names.join(", ")} };`)(fakeRequire, __dirname);
})();
const { kit, startLayer, layerPage, scaledPage, cardOf, closeBox, everything, badges, buttonNamed, surfaceOf, savedNote, writeNote, openNote, threadOf, textareaOf, isOff, AREA, ICONS } = helpers;

describe("select mode edges: equal boxes, offset layers, keyboard only, open threads, reflow", () => {
  const SELECT_ICON = "ic-select-91";
  const startSel = (page, extra = {}) => startLayer({ page, options: { icons: { ...ICONS, select: SELECT_ICON }, ...extra } });
  const selBtn = (ctx) => buttonNamed(ctx, /^Select$/);
  const pointer = (ctx, p) => surfaceOf(ctx).dispatchEvent({ type: "pointermove", bubbles: true, pointerId: 1, clientX: p.x, clientY: p.y });
  const outline = (ctx) => everything(ctx).find((e) => /(^|\s)cn-outline(\s|$)/.test(e.getAttribute("class") || "") && !kit.isHidden(e)) || null;
  const outBox = (e) => ({ x: parseFloat(e.style.left), y: parseFloat(e.style.top), w: parseFloat(e.style.width), h: parseFloat(e.style.height) });
  const keyOn = (ctx, name) => kit.key(surfaceOf(ctx), name);
  const layerEl = (ctx) => kit.descendants(ctx.root).find((e) => /(^|\s)cn-layer(\s|$)/.test(e.getAttribute("class") || ""));

  it("walks equal-sized overlapping elements up to the card and back down without a cycle or a skipped level", () => {
    /** Adversarial where: two text blocks with exactly the same box (and a card of that same box) tie on
     *  area, so Up from the later one finds no parent, bounces between the pair, or jumps to the card
     *  and Down then returns to the wrong sibling; boundary: equal area is the only tie rule. */
    const page = layerPage();
    const c1 = cardOf(page, "c1");
    const same = { x: 10, y: 10, w: 300, h: 100 };
    c1.blocks = [{ start: 0, end: 10, box: { ...same } }, { start: 11, end: 20, box: { ...same } }];
    const ctx = startSel(page);
    selBtn(ctx).click();
    pointer(ctx, { x: 100, y: 50 });
    closeBox(outBox(outline(ctx)), same, "the smallest at the shared box");
    const seen = [];
    for (let i = 0; i < 4; i++) {
      keyOn(ctx, "ArrowUp");
      seen.push(JSON.stringify(outBox(outline(ctx))));
    }
    assert.equal(seen[seen.length - 1], JSON.stringify(CARD_BOX_C1), "Up four times from a tied pair must have reached the card and stayed");
    assert.equal(new Set(seen).size, 2, "the walk was the tied block box, then the card box");
    for (let i = 0; i < 4; i++) keyOn(ctx, "ArrowDown");
    closeBox(outBox(outline(ctx)), same, "Down returns to the leaf");
    keyOn(ctx, "Enter");
    assert.equal(badges(ctx).length, 1);
  });
  const CARD_BOX_C1 = { x: 0, y: 0, w: 700, h: 400 };

  it("reads pointer coordinates against the layer's own origin, so a scrolled page outlines and notes what is under the pointer", () => {
    /** Adversarial where: select mode takes clientX and clientY as page coordinates, so a page scrolled or
     *  offset in its window (the layer's rect not at 0, 0) outlines the element that lies at the raw
     *  client point, and a click notes it; boundary: an origin that is not (0, 0) and negative. */
    for (const origin of [{ x: -100, y: -200 }, { x: 37, y: 11 }]) {
      const ctx = startSel(layerPage());
      layerEl(ctx)._rect = { x: origin.x, y: origin.y, width: 700, height: 1300 };
      selBtn(ctx).click();
      const clientOf = (p) => ({ x: p.x + origin.x, y: p.y + origin.y });
      pointer(ctx, clientOf({ x: 50, y: 550 }));
      closeBox(outBox(outline(ctx)), { x: 40, y: 540, w: 100, h: 50 }, `origin ${JSON.stringify(origin)}`);
      const base = { bubbles: true, pointerId: 1, button: 0, clientX: clientOf({ x: 50, y: 550 }).x, clientY: clientOf({ x: 50, y: 550 }).y };
      surfaceOf(ctx).dispatchEvent({ ...base, type: "click" });
      const id = badges(ctx)[0].getAttribute("data-note-id");
      assert.equal(savedNote(ctx, id).anchor.element_id, "node-a");
    }
  });

  it("moves the visible outline with its element when the page is laid out again (zoom or resize)", () => {
    /** Adversarial where: the outline keeps the box it was drawn with when the layer refreshes after a
     *  zoom or a window resize, so it floats over where the element was until the pointer next moves, and
     *  Enter then notes an element the person cannot see outlined; boundary: refresh with the pointer still. */
    const ctx = startSel(layerPage());
    selBtn(ctx).click();
    pointer(ctx, { x: 50, y: 550 });
    closeBox(outBox(outline(ctx)), { x: 40, y: 540, w: 100, h: 50 }, "before the zoom");
    ctx.page = scaledPage(layerPage(), 1.5);
    ctx.layer.refresh();
    const o = outline(ctx);
    assert.ok(o, "the outline vanished on refresh");
    closeBox(outBox(o), { x: 60, y: 810, w: 150, h: 75 }, "after the zoom the outline sits on the same element");
  });

  it("lets a keyboard-only person reach an element: Tab to Select, press it, then arrows and Enter with no pointer ever moved", () => {
    /** Adversarial where: select mode outlines only after a pointer move, so with no pointer yet ArrowUp,
     *  ArrowDown and Enter do nothing and a keyboard user can never reach any element, which the plan
     *  states as the reason for the arrow keys ("so a keyboard reaches every element"). */
    const ctx = startSel(layerPage());
    selBtn(ctx).focus();
    selBtn(ctx).click();
    assert.equal(ctx.doc.activeElement, surfaceOf(ctx), "focus moves to the surface so the keys reach it");
    keyOn(ctx, "ArrowDown");
    keyOn(ctx, "ArrowUp");
    const o = outline(ctx);
    assert.ok(o, "no element is outlined after arrow keys with no pointer; the keyboard cannot reach anything");
    keyOn(ctx, "Enter");
    assert.equal(badges(ctx).length, 1, "Enter notes the outlined element");
  });

  it("keeps a half-typed draft and its open thread when select mode is toggled, and treats a select-made note like a drawn one", () => {
    /** Adversarial where: pressing Select (which moves focus to the surface) or leaving select mode drops
     *  the open thread's draft or closes the thread, or a note made by select mode loses the draft of the
     *  thread that was open where drawing a note keeps it; the drawn path is the reference. */
    const rest = (second) => {
      const ctx = startSel(layerPage());
      const id1 = writeNote(ctx, "c1", AREA.first, "first");
      assert.ok(threadOf(ctx, id1) || openNote(ctx, id1), "the thread of the first note is open");
      kit.type(textareaOf(ctx, id1), "half typed");
      second(ctx);
      const drafts = ctx.host.of("draft").filter((d) => d.note === id1 && d.text !== "");
      const reopened = threadOf(ctx, id1) || openNote(ctx, id1);
      return { drafts: drafts.length > 0, value: textareaOf(ctx, id1) ? textareaOf(ctx, id1).value : null, reopened: !!reopened };
    };
    const toggled = rest((ctx) => { selBtn(ctx).click(); keyOn(ctx, "Escape"); });
    assert.equal(toggled.value, "half typed", "toggling select mode lost the draft");
    const drawn = rest((ctx) => { ctx.layer.draw({ cardId: "c2", area: AREA.c2text, kind: "note" }); });
    const selected = rest((ctx) => { selBtn(ctx).click(); pointer(ctx, { x: 50, y: 550 }); keyOn(ctx, "Enter"); });
    assert.deepEqual(selected, drawn, "a select-made note treats the open draft differently from a drawn note");
  });

  it("closes select mode for good when the review is finished, whatever state the button was in", () => {
    /** Adversarial where: a finished review leaves Select enabled, so a click turns the mode on and a
     *  later click makes a note on a closed review; boundary: the review is finished at mount. */
    const ctx = startSel(layerPage(), { finished: true });
    assert.ok(isOff(selBtn(ctx)), "Select is enabled on a finished review");
    selBtn(ctx).click();
    pointer(ctx, { x: 50, y: 550 });
    assert.equal(outline(ctx), null);
    kit.key(surfaceOf(ctx), "Enter");
    assert.equal(badges(ctx).length, 0);
  });

  it("ignores blocks and elements that are malformed next to well-formed ones, and falls back to the card", () => {
    /** Adversarial where: one bad entry in card.blocks or card.elements (offsets past the text,
     *  start equal to end, a missing or zero-size box, a NaN coordinate) throws out of the pointer handler
     *  or is outlined, so select mode dies for the whole card; asymmetric: two good entries around the bad. */
    const page = layerPage();
    const c1 = cardOf(page, "c1");
    const good = { start: 0, end: 10, box: { x: 10, y: 10, w: 100, h: 40 } };
    c1.blocks = [good, null, { start: 0, end: 99999, box: { x: 10, y: 100, w: 100, h: 40 } }, { start: 5, end: 5, box: { x: 10, y: 150, w: 100, h: 40 } },
      { start: 0, end: 10 }, { start: 0, end: 10, box: { x: 10, y: 200, w: 0, h: 40 } }, { start: 0, end: 10, box: { x: NaN, y: 250, w: 100, h: 40 } },
      { start: -1, end: 4, box: { x: 10, y: 300, w: 100, h: 40 } }, { start: 1.5, end: 4, box: { x: 10, y: 350, w: 50, h: 20 } }];
    c1.elements = [{ id: "bad", kind: "picture" }, { id: "flat", kind: "picture", box: { x: 300, y: 100, w: 50, h: 0 } }, { id: "ok", kind: "picture", box: { x: 300, y: 10, w: 50, h: 50 } }];
    const ctx = startSel(page);
    selBtn(ctx).click();
    closeBox(outBox((pointer(ctx, { x: 20, y: 20 }), outline(ctx))), good.box, "the good block");
    for (const y of [120, 170, 220, 270, 320, 360]) {
      pointer(ctx, { x: 20, y });
      closeBox(outBox(outline(ctx)), CARD_BOX_C1, `a malformed entry at y=${y} is not outlined`);
    }
    pointer(ctx, { x: 310, y: 20 });
    closeBox(outBox(outline(ctx)), { x: 300, y: 10, w: 50, h: 50 }, "the good element after bad ones");
  });
});
