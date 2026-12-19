// Tests for the widgets the layer makes from a page's markup, run with `node --test`.
//
// An element of the page with data-widget="<type>" and data-answer-id (or
// data-widget-id) is made into that type's widget through the factory registered for
// the type in the mount option `widgets`. Every widget saves through one path: the
// layer posts widget { record, rev } to the host. The record the review file holds
// (saved.widgets) and the answer it holds for the id (saved.answers) start the widget.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const notes = require("../compass-review/notes.js");
const { builtIns } = require("../compass-review/widgets/index.js");

const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

const OPTIONS = [
  { id: "opt-flat", kind: "picture", src: "pic/flat.png", label: "Flat layout" },
  { id: "opt-keep", kind: "text", text: "Keep the nested layout" },
  { id: "opt-clip", kind: "video", src: "clip/walk.mp4", label: "Walkthrough" },
];

function choiceFieldset(doc, id) {
  const set = doc.createElement("fieldset");
  set.setAttribute("data-answer-id", id);
  set.setAttribute("data-widget", "choice");
  set.setAttribute("data-options", JSON.stringify(OPTIONS));
  const legend = doc.createElement("legend");
  legend.textContent = "Pick one";
  set.appendChild(legend);
  for (const option of OPTIONS) {
    const label = doc.createElement("label");
    const radio = doc.createElement("input");
    radio.setAttribute("type", "radio");
    radio.setAttribute("value", option.id);
    radio.value = option.id;
    label.appendChild(radio);
    set.appendChild(label);
  }
  const area = doc.createElement("textarea");
  area.setAttribute("aria-label", "Your words");
  set.appendChild(area);
  return set;
}

function start({ saved = {}, extra = [], mark = null } = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  root.appendChild(choiceFieldset(doc, "c-q"));
  if (mark) root.appendChild(mark(doc));
  const host = kit.makeHost();
  const layer = notes.mount({
    doc, root, host, now: kit.makeClock(Date.UTC(2026, 0, 5), 1000).now, slide: "s1",
    measure: () => ({ slides: [] }), goTo: () => {}, saved, widgets: builtIns.concat(extra),
  });
  return { doc, root, host, layer };
}

const radios = (ctx) => kit.descendants(ctx.root).filter((e) => e.getAttribute("role") === "radio");
const picked = (ctx) => radios(ctx).filter((e) => e.getAttribute("aria-checked") === "true").map((e) => e.getAttribute("data-option"));

describe("layer: the choice tiles show what is picked", () => {
  const tiles = (ctx) => radios(ctx);
  const classes = (e) => (e.getAttribute("class") || "").split(/\s+/);

  it("marks the picked tile with aria-checked and the picked class, and only that tile", () => {
    /* Adversarial where: a pick is read by a screen reader but not drawn (or drawn but not
       announced), the previous tile stays marked, or a restored pick shows no mark. */
    const ctx = start();
    assert.ok(tiles(ctx).length >= 2, "the fieldset lists options");
    assert.deepEqual(tiles(ctx).map((t) => classes(t).includes("cw-picked")), tiles(ctx).map(() => false));
    tiles(ctx)[1].click();
    assert.deepEqual(tiles(ctx).map((t) => t.getAttribute("aria-checked")), tiles(ctx).map((_, i) => (i === 1 ? "true" : "false")));
    assert.deepEqual(tiles(ctx).map((t) => classes(t).includes("cw-picked")), tiles(ctx).map((_, i) => i === 1));
    tiles(ctx)[0].click();
    assert.deepEqual(tiles(ctx).map((t) => classes(t).includes("cw-picked")), tiles(ctx).map((_, i) => i === 0));
  });

  it("saves once for a tile pressed twice, as a video's controls press it more than once", () => {
    /* Adversarial where: each click on the tile (a play press inside a video tile bubbles to it)
       saves again, so the review file is rewritten for a pick that did not change. */
    const ctx = start();
    tiles(ctx)[1].click();
    const saved = ctx.host.of("widget").length;
    tiles(ctx)[1].click();
    tiles(ctx)[1].click();
    assert.equal(ctx.host.of("widget").length, saved);
  });

  it("gives each tile a radio mark, the text field a placeholder, and the document one style element", () => {
    /* Adversarial where: tiles have no mark to show which is picked, the field has no prompt, or
       every widget drawn adds its own copy of the style. */
    const ctx = start();
    for (const t of tiles(ctx)) assert.ok(kit.descendants(t).some((e) => classes(e).includes("cw-dot")), "a tile has no radio mark");
    const area = kit.descendants(ctx.root).find((e) => e.localName === "textarea");
    assert.equal(area.getAttribute("placeholder"), "Why (optional)");
    const styles = kit.descendants(ctx.doc.body).filter((e) => e.localName === "style" && e.getAttribute("data-widget-style") === "choice");
    assert.equal(styles.length, 1);
  });
});

describe("layer: a choice from the page's markup", () => {
  it("draws the listed options with the choice widget and saves the pick and the text as one widget record", () => {
    /* Adversarial where: the page's plain radios stay beside the widget (two
       controls for one answer), the options the page lists are not the ones
       drawn, the pick posts a record that drops the options or the text, or
       mounting posts a record before the human acts. */
    const ctx = start();
    assert.deepEqual(radios(ctx).map((e) => e.getAttribute("data-option")), ["opt-flat", "opt-keep", "opt-clip"]);
    assert.equal(kit.descendants(ctx.root).filter((e) => e.localName === "input").length, 0, "the page's plain radios are replaced");
    assert.deepEqual(ctx.host.of("widget"), [], "mounting posts nothing");
    radios(ctx)[1].click();
    kit.type(kit.descendants(ctx.root).find((e) => e.localName === "textarea"), "closest to today");
    const last = ctx.host.of("widget").pop();
    assert.deepEqual(last.record, { type: "choice", id: "c-q", options: OPTIONS, picked: "opt-keep", text: "closest to today" });
    assert.ok(Number.isInteger(last.rev) && last.rev >= 1);
    assert.deepEqual(picked(ctx), ["opt-keep"]);
  });

  it("starts from the answer the review file holds and from a widget record, and posts nothing for them", () => {
    /* Adversarial where: a reload shows nothing picked, the pick comes from
       the position instead of the id, the answer of an earlier session wins
       over nothing but loses to an older widget record, or a stored text is
       lost. */
    const fromAnswer = start({ saved: { answers: { "c-q": { choice: "opt-clip", text: "stored", about: "x", at: "2026-01-05T10:00:00+00:00" } } } });
    assert.deepEqual(picked(fromAnswer), ["opt-clip"]);
    assert.equal(kit.descendants(fromAnswer.root).find((e) => e.localName === "textarea").value, "stored");
    const fromRecord = start({ saved: { widgets: [{ type: "choice", id: "c-q", options: OPTIONS, picked: "opt-flat", text: "recorded" }] } });
    assert.deepEqual(picked(fromRecord), ["opt-flat"]);
    assert.equal(kit.descendants(fromRecord.root).find((e) => e.localName === "textarea").value, "recorded");
    assert.deepEqual(fromAnswer.host.of("widget").concat(fromRecord.host.of("widget")), []);
  });
});

describe("layer: a widget the page registers", () => {
  const TYPE = { name: "example-counter", fields: ["id", "count"] };
  function factory(host) {
    let id = "";
    let count = 0;
    const widget = {
      draw(parent) {
        const button = host.doc.createElement("button");
        button.setAttribute("data-example", "counter");
        button.addEventListener("click", () => { count += 1; host.save(widget.save()); });
        parent.appendChild(button);
        return button;
      },
      state() { return { id, count }; },
      save() { return { type: TYPE.name, id, count }; },
      restore(record) { id = record.id; count = record.count || 0; },
    };
    return widget;
  }

  it("is made for its element and saves through the same widget message with no change to notes.js", () => {
    /* Adversarial where: a type the layer was not written for needs its own
       save message, or its saved record is not handed back on a reload. */
    const mark = (doc) => {
      const e = doc.createElement("div");
      e.setAttribute("data-widget", TYPE.name);
      e.setAttribute("data-widget-id", "probe-1");
      return e;
    };
    const ctx = start({ extra: [{ type: TYPE, factory }], mark, saved: { widgets: [{ type: TYPE.name, id: "probe-1", count: 4 }] } });
    const button = kit.descendants(ctx.root).find((e) => e.getAttribute("data-example") === "counter");
    assert.ok(button, "the example widget is drawn");
    button.click();
    assert.deepEqual(ctx.host.of("widget").pop().record, { type: "example-counter", id: "probe-1", count: 5 });
  });
});
