// Edges of the widgets the layer makes from a page's markup, run with `node --test`.
//
// Themes: a pick the card no longer offers, and a review file written by an older layer.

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
  { id: "opt-a", kind: "text", text: "Option A" },
  { id: "opt-b", kind: "text", text: "Option B" },
];

function start(saved) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const set = doc.createElement("fieldset");
  set.setAttribute("data-answer-id", "c-q");
  set.setAttribute("data-widget", "choice");
  set.setAttribute("data-options", JSON.stringify(OPTIONS));
  set.appendChild(doc.createElement("textarea"));
  root.appendChild(set);
  const host = kit.makeHost();
  const layer = notes.mount({
    doc, root, host, now: kit.makeClock(Date.UTC(2026, 0, 5), 1000).now, slide: "s1",
    measure: () => ({ slides: [] }), goTo: () => {}, saved, widgets: builtIns,
  });
  return { doc, root, host, layer };
}

const tiles = (ctx) => kit.descendants(ctx.root).filter((e) => e.getAttribute("role") === "radio");

describe("layer: a choice whose stored pick is no longer an option of the card", () => {
  it("shows no tile picked and never posts the removed option as the pick", () => {
    /* Adversarial where: the pick the review file holds names an option the card dropped, and
       the next word typed posts that removed id as the pick, which the page's answer check
       refuses, so the human's text is never saved. */
    for (const [label, saved] of [
      ["from an answer", { answers: { "c-q": { choice: "opt-gone", text: "earlier", about: "x" } } }],
      ["from a widget record", { widgets: [{ type: "choice", id: "c-q", options: OPTIONS, picked: "opt-gone", text: "earlier" }] }],
    ]) {
      const ctx = start(saved);
      assert.deepEqual(tiles(ctx).map((t) => t.getAttribute("aria-checked")), ["false", "false"], label);
      kit.type(kit.descendants(ctx.root).find((e) => e.localName === "textarea"), "more words");
      const record = ctx.host.of("widget").pop().record;
      assert.equal(record.text, "more words", label);
      assert.ok(record.picked === null || OPTIONS.some((o) => o.id === record.picked), `${label}: posted picked ${record.picked}`);
    }
  });
});

describe("layer: a review file written by an older layer", () => {
  it("mounts and posts nothing when widgets is not a list of records", () => {
    /* Adversarial where: a notes body with widgets as an object, a string, null or a list
       holding entries of the wrong shape (one record among them) throws while mounting or
       starts a widget from a record that is not its own. */
    const good = { type: "choice", id: "c-q", options: OPTIONS, picked: "opt-b", text: "kept" };
    for (const [label, widgets] of [
      ["an object", { "choice:c-q": good }], ["a string", "x"], ["null", null],
      ["wrong entries", [null, "s", 5, { type: 5 }, {}, { type: "choice" }]],
      ["one record among wrong entries", [null, { type: "choice", id: "other", picked: "opt-a" }, good, 7]],
    ]) {
      const ctx = start({ widgets });
      assert.deepEqual(ctx.host.of("widget"), [], label);
      const picked = tiles(ctx).filter((t) => t.getAttribute("aria-checked") === "true").map((t) => t.getAttribute("data-option"));
      assert.deepEqual(picked, label === "one record among wrong entries" ? ["opt-b"] : [], label);
    }
  });
});
