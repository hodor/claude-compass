// The "Other" choice of a question card: the last choice of the one-word answer and of the
// picture, text or video options, answered only once the human explains it.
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

// A question as `compass deck build` writes it: the radios inside one `div.choices`, then the text field.
function wordsFieldset(doc, id, words, recommended) {
  const set = doc.createElement("fieldset");
  set.setAttribute("data-answer-id", id);
  if (recommended) set.setAttribute("data-recommended", recommended);
  const choices = doc.createElement("div");
  choices.setAttribute("class", "choices");
  for (const word of words) {
    const label = doc.createElement("label");
    label.setAttribute("class", "choice");
    const radio = doc.createElement("input");
    radio.setAttribute("type", "radio");
    radio.setAttribute("name", `answer-${id}`);
    radio.setAttribute("value", word);
    radio.value = word;
    radio.checked = false;
    const span = doc.createElement("span");
    span.textContent = word;
    label.appendChild(radio);
    label.appendChild(span);
    choices.appendChild(label);
  }
  set.appendChild(choices);
  const area = doc.createElement("textarea");
  area.setAttribute("aria-label", `Your words on ${id}`);
  set.appendChild(area);
  return set;
}

function optionsFieldset(doc, id, options) {
  const set = wordsFieldset(doc, id, options.map((o) => o.id));
  set.setAttribute("data-widget", "choice");
  set.setAttribute("data-options", JSON.stringify(options));
  return set;
}

function start(fieldsets, saved = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  for (const make of fieldsets) root.appendChild(make(doc));
  const host = kit.makeHost();
  const layer = notes.mount({
    doc, root, host, now: kit.makeClock(Date.UTC(2026, 0, 5), 1000).now, slide: "s1",
    measure: () => ({ slides: [] }), goTo: () => {}, saved, widgets: builtIns,
  });
  return { doc, root, host, layer };
}

const YES_NO = ["yes", "no", "not-sure"];
const words = (id, list = YES_NO, recommended) => (doc) => wordsFieldset(doc, id, list, recommended);
const OPTIONS = [
  { id: "opt-flat", kind: "picture", src: "pic/flat.png", label: "Flat layout" },
  { id: "opt-keep", kind: "text", text: "Keep the nested layout" },
];
const options = (id, list = OPTIONS) => (doc) => optionsFieldset(doc, id, list);

const setOf = (ctx, id) => ctx.doc.querySelectorAll("[data-answer-id]").find((e) => e.getAttribute("data-answer-id") === id);
const radiosOf = (ctx, id) => setOf(ctx, id).querySelectorAll("input").filter((e) => e.getAttribute("type") === "radio");
const tilesOf = (ctx, id) => kit.descendants(setOf(ctx, id)).filter((e) => e.getAttribute("role") === "radio");
const areaOf = (ctx, id) => setOf(ctx, id).querySelector("textarea");
const lastRecord = (ctx, id) => ctx.host.of("widget").filter((m) => m.record.id === id).pop().record;
const openIds = (ctx) => ctx.layer.openQuestions().ids;

function choose(ctx, id, value) {
  const radios = radiosOf(ctx, id);
  for (const r of radios) r.checked = r.value === value;
  const picked = radios.find((r) => r.value === value);
  for (const type of ["click", "input", "change"]) picked.dispatchEvent({ type, bubbles: true });
}

describe("Other on a one-word question", () => {
  it("is the last choice, in the same radio group, shown as Other", () => {
    const ctx = start([words("q1")]);
    const radios = radiosOf(ctx, "q1");
    assert.deepEqual(radios.map((r) => r.value), ["yes", "no", "not-sure", "other"]);
    const added = radios[3];
    assert.equal(added.getAttribute("name"), "answer-q1");
    assert.equal(added.parentNode.textContent, "Other");
    assert.equal(added.parentNode.parentNode.getAttribute("class"), "choices", "it sits with the other choices");
    assert.deepEqual(ctx.host.of("widget"), [], "mounting posts nothing");
  });

  it("keeps the question open until the explanation holds text", () => {
    const ctx = start([words("q1")]);
    choose(ctx, "q1", "other");
    assert.equal(lastRecord(ctx, "q1").choice, "other");
    assert.deepEqual(openIds(ctx), ["q1"]);
    kit.type(areaOf(ctx, "q1"), "  \n ");
    assert.deepEqual(openIds(ctx), ["q1"]);
    kit.type(areaOf(ctx, "q1"), "only on Fridays");
    assert.deepEqual(openIds(ctx), []);
    assert.deepEqual([lastRecord(ctx, "q1").choice, lastRecord(ctx, "q1").text], ["other", "only on Fridays"]);
    kit.type(areaOf(ctx, "q1"), "");
    assert.deepEqual(openIds(ctx), ["q1"]);
  });

  it("asks for the explanation in the text box, and stops asking once another word is picked", () => {
    const ctx = start([words("q1")]);
    const before = areaOf(ctx, "q1").getAttribute("placeholder");
    assert.equal(areaOf(ctx, "q1").getAttribute("aria-required"), null);
    choose(ctx, "q1", "other");
    assert.equal(areaOf(ctx, "q1").getAttribute("aria-required"), "true");
    assert.match(areaOf(ctx, "q1").getAttribute("placeholder"), /explain/i);
    assert.equal(ctx.doc.activeElement, areaOf(ctx, "q1"), "a press on Other puts the cursor in the box");
    choose(ctx, "q1", "no");
    assert.equal(areaOf(ctx, "q1").getAttribute("aria-required"), null);
    assert.equal(areaOf(ctx, "q1").getAttribute("placeholder"), before);
    assert.deepEqual(openIds(ctx), []);
  });

  it("leaves the focus on the radios when the arrow keys pass over Other", () => {
    const ctx = start([words("q1")]);
    const [, , notSure] = radiosOf(ctx, "q1");
    kit.key(notSure, "ArrowRight");
    choose(ctx, "q1", "other");
    assert.notEqual(ctx.doc.activeElement, areaOf(ctx, "q1"));
    assert.equal(areaOf(ctx, "q1").getAttribute("aria-required"), "true");
  });

  for (const listed of ["Other", "OTHER", "other"]) {
    it(`is the listed ${listed} when the card names it, moved last and recorded as other`, () => {
      const ctx = start([words("q1", ["Flat", listed, "Nested"])]);
      assert.deepEqual(radiosOf(ctx, "q1").map((r) => r.value), ["Flat", "Nested", "other"]);
      choose(ctx, "q1", "other");
      assert.equal(lastRecord(ctx, "q1").choice, "other");
      assert.deepEqual(openIds(ctx), ["q1"]);
    });
  }

  it("takes the cursor on a press after an arrow key that picked nothing", () => {
    const ctx = start([words("q1")]);
    const radios = radiosOf(ctx, "q1");
    kit.key(radios[2], "ArrowRight");
    radios[3].parentNode.dispatchEvent({ type: "pointerdown", bubbles: true });
    choose(ctx, "q1", "other");
    assert.equal(ctx.doc.activeElement, areaOf(ctx, "q1"));
  });

  it("is not added to a marked guess", () => {
    const ctx = start([words("q1"), words("q1.g1", ["right", "wrong", "not-sure"])]);
    assert.deepEqual(radiosOf(ctx, "q1.g1").map((r) => r.value), ["right", "wrong", "not-sure"]);
  });

  it("shows the stored Other and its explanation after a reload", () => {
    const ctx = start([words("q1")], { answers: { q1: { choice: "other", text: "stored", about: "x" } } });
    assert.deepEqual(radiosOf(ctx, "q1").map((r) => !!r.checked), [false, false, false, true]);
    assert.equal(areaOf(ctx, "q1").value, "stored");
    assert.equal(areaOf(ctx, "q1").getAttribute("aria-required"), "true");
    assert.deepEqual(openIds(ctx), []);
    assert.deepEqual(ctx.host.of("widget"), []);
  });

  it("is what Go with recommended picks for a card that recommends its listed Other, still open", () => {
    const ctx = start([words("q1", ["Flat", "Other"], "Other")]);
    assert.equal(ctx.layer.goWithRecommended(), 1);
    assert.equal(lastRecord(ctx, "q1").choice, "other");
    assert.deepEqual(openIds(ctx), ["q1"]);
  });
});

describe("Other on a pick between options", () => {
  it("is the last tile, and the record keeps the card's own options", () => {
    const ctx = start([options("c-q")]);
    assert.deepEqual(tilesOf(ctx, "c-q").map((t) => t.getAttribute("data-option")), ["opt-flat", "opt-keep", "other"]);
    assert.equal(tilesOf(ctx, "c-q")[2].textContent, "Other");
    tilesOf(ctx, "c-q")[2].click();
    assert.deepEqual(lastRecord(ctx, "c-q"), { type: "choice", id: "c-q", options: OPTIONS, picked: "other", text: "" });
    assert.equal(ctx.doc.activeElement, areaOf(ctx, "c-q"));
    assert.equal(areaOf(ctx, "c-q").getAttribute("aria-required"), "true");
    assert.match(areaOf(ctx, "c-q").getAttribute("placeholder"), /explain/i);
    assert.deepEqual(openIds(ctx), ["c-q"]);
    kit.type(areaOf(ctx, "c-q"), "a third layout");
    assert.deepEqual(openIds(ctx), []);
    tilesOf(ctx, "c-q")[0].click();
    assert.equal(areaOf(ctx, "c-q").getAttribute("aria-required"), null);
    assert.equal(areaOf(ctx, "c-q").getAttribute("placeholder"), "Why (optional)");
  });

  it("shows the stored Other after a reload", () => {
    const ctx = start([options("c-q")], { answers: { "c-q": { choice: "other", text: "stored", about: "x" } } });
    assert.deepEqual(tilesOf(ctx, "c-q").map((t) => t.getAttribute("aria-checked")), ["false", "false", "true"]);
    kit.type(areaOf(ctx, "c-q"), "stored and more");
    assert.equal(lastRecord(ctx, "c-q").picked, "other");
  });

  for (const [label, listed] of [
    ["id", { id: "Other", kind: "text", text: "Something else" }],
    ["label", { id: "opt-z", kind: "picture", src: "z.png", label: "OTHER" }],
    ["text", { id: "opt-z", kind: "text", text: "other" }],
  ]) {
    it(`is the listed option when its ${label} is Other, moved last, and there is only one`, () => {
      const ctx = start([options("c-q", [listed, ...OPTIONS])]);
      assert.deepEqual(tilesOf(ctx, "c-q").map((t) => t.getAttribute("data-option")), ["opt-flat", "opt-keep", "other"]);
      tilesOf(ctx, "c-q")[2].click();
      assert.equal(lastRecord(ctx, "c-q").picked, "other");
      assert.deepEqual(openIds(ctx), ["c-q"]);
    });
  }
});

describe("a pick between options and the rest of the review", () => {
  it("shows a pick stored under the card's own id for Other as Other", () => {
    const listed = { id: "opt-z", kind: "text", text: "Other" };
    const ctx = start([options("c-q", [listed, ...OPTIONS])], { answers: { "c-q": { choice: "opt-z", text: "", about: "x" } } });
    assert.deepEqual(tilesOf(ctx, "c-q").map((t) => t.getAttribute("aria-checked")), ["false", "false", "true"]);
    assert.deepEqual(openIds(ctx), ["c-q"]);
  });

  it("takes the recommended option with Go with recommended and leaves a picked one", () => {
    const recommending = (doc) => {
      const set = optionsFieldset(doc, "c-q", OPTIONS);
      set.setAttribute("data-recommended", "opt-keep");
      return set;
    };
    const ctx = start([recommending]);
    assert.equal(ctx.layer.goWithRecommended(), 1);
    assert.equal(lastRecord(ctx, "c-q").picked, "opt-keep");
    assert.deepEqual(openIds(ctx), []);
    tilesOf(ctx, "c-q")[0].click();
    assert.equal(ctx.layer.goWithRecommended(), 0);
    assert.equal(lastRecord(ctx, "c-q").picked, "opt-flat");
  });

  it("takes no pick on a tile once the review is finished", () => {
    const ctx = start([options("c-q")]);
    ctx.layer.receive({ type: "finished" });
    const before = ctx.host.of("widget").length;
    tilesOf(ctx, "c-q")[2].click();
    assert.equal(ctx.host.of("widget").length, before);
    assert.deepEqual(tilesOf(ctx, "c-q").map((t) => t.getAttribute("aria-checked")), ["false", "false", "false"]);
  });
});

describe("Other in a widget drawn without page markup", () => {
  function drawn(record) {
    const doc = new kit.FakeDocument();
    const parent = doc.createElement("div");
    doc.body.appendChild(parent);
    const registry = notes.createWidgetRegistry();
    for (const entry of builtIns) registry.register(entry.type, entry.factory);
    const widget = registry.create(record, { doc, save() {} });
    widget.draw(parent);
    return kit.descendants(parent).filter((e) => e.getAttribute("role") === "radio").map((e) => e.getAttribute("data-option"));
  }

  it("ends the answer words of a question, and no guess or waiting point", () => {
    assert.deepEqual(drawn({ type: "answer", id: "q1", choice: "-", text: "" }), ["Yes", "No", "Not sure", "other"]);
    assert.deepEqual(drawn({ type: "answer", id: "q1.g1", choice: "-", text: "" }), ["Yes", "No", "Not sure"]);
    assert.deepEqual(drawn({ type: "waiting", id: "w1", choice: "-", text: "" }), ["Right", "Wrong", "Not sure"]);
  });
});
