// Tests for the widget interface of the review layer, run with `node --test`.
//
// Every control on a page is a widget made by a factory registered with a
// declared type. The layer creates a widget only through that factory, never
// by looking a name up. The interface the tests pin:
//
//   notes.js exports createWidgetRegistry() -> registry
//   registry.register(type, factory)   type = { name, fields }, factory = (host) => widget
//                                      throws when type or factory is missing or malformed,
//                                      or when type.name is already registered; the
//                                      registry is unchanged by a refused call
//   registry.types()                   -> [name], registration order
//   registry.fields(name)              -> the declared fields, or null for an unknown name
//   registry.create(record, host)      -> widget restored from a saved record; a record whose
//                                      type has no factory gives a plain marker widget that
//                                      keeps the record whole
//   widget.draw(parent)                -> appends the widget's elements to parent, returns the root
//   widget.state()                     -> plain data of the declared fields (no `type`)
//   widget.save()                      -> { type, ...state() }, a fresh copy on every call
//   widget.restore(record)             -> sets the widget (and what it drew) from a saved record
//   host                               = { doc, save(record) }; a widget calls host.save(widget.save())
//                                        after the human changes it, the layer's one save path
//   widgets/index.js exports builtIns  -> [{ type, factory }] for the seven built-in widgets
//
// A marker for an unregistered type is an element with data-widget-missing
// holding the type name and the type name in its text.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const LAYER_DIR = path.join(__dirname, "..", "compass-review");
const NOTES_PATH = path.join(LAYER_DIR, "notes.js");
const WIDGETS_INDEX = path.join(LAYER_DIR, "widgets", "index.js");

function notes() { return require(NOTES_PATH); }
function builtIns() { return require(WIDGETS_INDEX).builtIns; }

// The stand-in DOM of test_notes.js: its source block is evaluated here so the
// two suites share one fake document.
const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

const clone = (v) => JSON.parse(JSON.stringify(v));
const BUILT_IN_NAMES = ["note", "mark", "answer", "choice", "waiting", "verdict", "done"];

function newHost() {
  const doc = new kit.FakeDocument();
  const saved = [];
  return { doc, saved, save(record) { saved.push(clone(record)); } };
}
function newStage() {
  const host = newHost();
  const parent = host.doc.createElement("div");
  host.doc.body.appendChild(parent);
  return { host, parent };
}
function registryWithBuiltIns() {
  const registry = notes().createWidgetRegistry();
  for (const entry of builtIns()) registry.register(entry.type, entry.factory);
  return registry;
}
const elementsOf = (parent) => kit.descendants(parent);
const withAttr = (parent, name, value) => elementsOf(parent).filter((e) => e.getAttribute(name) === value);

// Two saved records per built-in type: a populated one and a boundary one
// (empty text, nothing picked, done switched off). Field values avoid the
// obvious defaults so a restore that falls back to a default shows.
const SAMPLES = {
  note: [
    { type: "note", id: "n-41", kind: "needs research", text: "The p95 figure is for one region only" },
    { type: "note", id: "n-42", kind: "note", text: "" },
  ],
  mark: [
    { type: "mark", id: "m-7", kind: "bad" },
    { type: "mark", id: "m-8", kind: "good" },
  ],
  answer: [
    { type: "answer", id: "c-19", choice: "No", text: "Ship it after the Friday freeze" },
    { type: "answer", id: "c-20", choice: "-", text: "" },
  ],
  choice: [
    {
      type: "choice", id: "ch-3",
      options: [
        { id: "opt-b", kind: "picture", src: "pic/b.png", label: "Layout B" },
        { id: "opt-a", kind: "text", text: "Keep the table as it is" },
        { id: "opt-v", kind: "video", src: "clip/v.mp4", label: "Walkthrough" },
      ],
      picked: "opt-a", text: "Closest to what we use today",
    },
    { type: "choice", id: "ch-4", options: [{ id: "only", kind: "text", text: "The one option" }], picked: null, text: "" },
  ],
  waiting: [
    { type: "waiting", id: "c-19.g2", choice: "Wrong", text: "The cache was off in that run" },
    { type: "waiting", id: "c-19.g3", choice: "Not sure", text: "" },
  ],
  verdict: [
    { type: "verdict", id: "doc-2", choice: "changes", text: "Retitle slide three first" },
    { type: "verdict", id: "doc-3", choice: "approve", text: "" },
  ],
  done: [
    { type: "done", id: "d-1", done: true },
    { type: "done", id: "d-2", done: false },
  ],
};
const fieldsOf = (sample) => Object.keys(sample).filter((k) => k !== "type").sort();

// An example widget written the way the web-review skill teaches: one counter.
const EXAMPLE_TYPE = { name: "example-counter", fields: ["id", "count"] };
function exampleFactory(host) {
  let count = 0;
  let id = "";
  let label = null;
  const widget = {
    draw(parent) {
      const button = host.doc.createElement("button");
      button.setAttribute("data-example", "counter");
      label = host.doc.createTextNode(String(count));
      button.appendChild(label);
      button.addEventListener("click", () => { count += 1; label.nodeValue = String(count); host.save(widget.save()); });
      parent.appendChild(button);
      return button;
    },
    state() { return { id, count }; },
    save() { return { type: EXAMPLE_TYPE.name, id, count }; },
    restore(record) { id = record.id; count = record.count; if (label) label.nodeValue = String(count); },
  };
  return widget;
}

describe("built-in widgets share one contract", () => {
  it("the built-in list holds exactly the seven widgets of the task, each with a declared type", () => {
    /* Adversarial where: a control (the bar's verdict, Done, the waiting-on-you
       choices) stays hard-wired in the layer and never becomes a widget, or a
       built-in is declared with no field list. */
    const entries = builtIns();
    assert.deepEqual(entries.map((e) => e.type.name).sort(), [...BUILT_IN_NAMES].sort());
    for (const entry of entries) {
      assert.equal(typeof entry.factory, "function", `${entry.type.name} has a factory`);
      assert.ok(Array.isArray(entry.type.fields) && entry.type.fields.length > 0, `${entry.type.name} declares fields`);
    }
  });

  it("every built-in draws, saves what it restored, and restores after a reload", () => {
    /* Adversarial where: a widget draws nothing, saves a different record from
       the one it was given (a field dropped, a default substituted, `type`
       missing), hands out its own live state so a caller's edit leaks back, or
       cannot be rebuilt from the JSON the file holds after a reload. */
    for (const name of BUILT_IN_NAMES) {
      SAMPLES[name].forEach((sample, row) => {
        const label = `${name} row ${row}`;
        const registry = registryWithBuiltIns();
        assert.deepEqual([...registry.fields(name)].sort(), fieldsOf(sample), `${label}: declared fields`);

        const { host, parent } = newStage();
        const widget = registry.create(clone(sample), host);
        for (const method of ["draw", "state", "save", "restore"]) assert.equal(typeof widget[method], "function", `${label}: ${method}`);

        const root = widget.draw(parent);
        assert.ok(root, `${label}: draw returns its root`);
        assert.ok(elementsOf(parent).length > 0, `${label}: draw puts elements in the parent`);

        assert.deepEqual(widget.save(), sample, `${label}: save`);
        const expectedState = clone(sample); delete expectedState.type;
        assert.deepEqual(widget.state(), expectedState, `${label}: state holds the fields and no type`);

        const first = widget.save();
        first.text = "edited by the caller"; first.options = "gone";
        assert.deepEqual(widget.save(), sample, `${label}: save is a fresh copy`);

        const reloaded = newStage();
        const again = registryWithBuiltIns().create(JSON.parse(JSON.stringify(widget.save())), reloaded.host);
        again.draw(reloaded.parent);
        assert.deepEqual(again.save(), sample, `${label}: after reload`);

        const third = newStage();
        const blank = registryWithBuiltIns().create({ type: name, id: sample.id }, third.host);
        blank.draw(third.parent);
        blank.restore(clone(sample));
        assert.deepEqual(blank.save(), sample, `${label}: restore after draw`);
      });
    }
  });
});

describe("the registry", () => {
  it("refuses a factory with no usable type, a bad factory, and a type already taken", () => {
    /* Adversarial where: a widget slips in with no type (so saved data could
       never name it), with a field list that is not strings, or with no
       factory; or a second factory silently replaces a taken type (a built-in
       overridden, or a first widget's saved data read by a stranger); or a
       refused call still leaves a half-registered entry. */
    const good = (host) => exampleFactory(host);
    const rows = [
      ["no type", undefined, good],
      ["null type", null, good],
      ["type as a bare string", "example-counter", good],
      ["type with no name", { fields: ["count"] }, good],
      ["type with an empty name", { name: "", fields: ["count"] }, good],
      ["type with a numeric name", { name: 42, fields: ["count"] }, good],
      ["type with no fields", { name: "needs-fields" }, good],
      ["type with fields that are not an array", { name: "needs-fields", fields: "count" }, good],
      ["type with one field that is not a string", { name: "needs-fields", fields: ["count", 7] }, good],
      ["no factory", EXAMPLE_TYPE, undefined],
      ["factory that is a string", EXAMPLE_TYPE, "exampleFactory"],
      ["factory that is an object", EXAMPLE_TYPE, { create() {} }],
    ];
    for (const [label, type, factory] of rows) {
      const registry = notes().createWidgetRegistry();
      assert.throws(() => registry.register(type, factory), `${label} is refused`);
      assert.deepEqual(registry.types(), [], `${label} leaves nothing registered`);
    }

    const registry = registryWithBuiltIns();
    const before = registry.types();
    let marker = 0;
    const stranger = (host) => { marker += 1; return exampleFactory(host); };
    assert.throws(() => registry.register({ name: "note", fields: ["id", "kind", "text"] }, stranger), "a built-in type is taken");
    assert.deepEqual(registry.types(), before);
    registry.register(EXAMPLE_TYPE, exampleFactory);
    assert.throws(() => registry.register(EXAMPLE_TYPE, exampleFactory), "the same factory twice is refused");
    assert.throws(() => registry.register({ name: "example-counter", fields: ["other"] }, stranger), "a second factory for a taken type");
    assert.deepEqual(registry.fields("example-counter"), EXAMPLE_TYPE.fields, "the first declaration stands");
    const { host } = newStage();
    registry.create({ type: "example-counter", id: "e1", count: 2 }, host);
    assert.equal(marker, 0, "the refused factory was never used");
    assert.equal(registry.fields("not-registered"), null);

    /* Adversarial where: the registry keeps the caller's own field array, so a
       later edit to it (or to what fields() returned) rewrites the type. */
    const declared = { name: "alias-probe", fields: ["id", "count"] };
    registry.register(declared, exampleFactory);
    declared.fields.push("injected");
    registry.fields("alias-probe").push("also-injected");
    assert.deepEqual(registry.fields("alias-probe"), ["id", "count"]);
  });

  it("an example widget registered through its factory and type draws, saves and restores with notes.js untouched", () => {
    /* Adversarial where: the layer can only make widgets it names itself, so a
       new widget needs an edit to notes.js, or the registered widget draws but
       its changes never reach the layer's one save path, or its count is lost
       on reload. */
    const registry = registryWithBuiltIns();
    registry.register(EXAMPLE_TYPE, exampleFactory);
    assert.ok(registry.types().includes("example-counter"));

    const { host, parent } = newStage();
    const widget = registry.create({ type: "example-counter", id: "e9", count: 4 }, host);
    const root = widget.draw(parent);
    assert.equal(kit.visibleText(root), "4");
    root.click();
    root.click();
    assert.equal(host.saved.length, 2);
    assert.deepEqual(host.saved[1], { type: "example-counter", id: "e9", count: 6 });

    const reloaded = newStage();
    const again = registry.create(JSON.parse(JSON.stringify(host.saved[1])), reloaded.host);
    assert.equal(kit.visibleText(again.draw(reloaded.parent)), "6");
  });

  it("a record of a type with no factory is kept whole and drawn as a plain marker", () => {
    /* Adversarial where: saved data of a widget this page does not load is
       dropped, trimmed to the known fields, drawn as nothing (so the human
       thinks it is gone), or blows up the whole page; or, once the type is
       registered later, the kept record cannot become the real widget. */
    const records = [
      { type: "mystery", id: "x1", nested: { deep: [1, { two: 2 }] }, text: "kept" },
      { id: "no-type-at-all", text: "kept too" },
      { type: "", id: "empty-type" },
    ];
    const registry = registryWithBuiltIns();
    for (const record of records) {
      const { host, parent } = newStage();
      const widget = registry.create(clone(record), host);
      const root = widget.draw(parent);
      assert.ok(root, "the marker draws");
      assert.equal(root.getAttribute("data-widget-missing"), record.type || "", "the marker names the missing type");
      if (record.type) assert.ok(kit.visibleText(parent).includes(record.type), "the marker shows the type name");
      assert.deepEqual(widget.save(), record, "the whole record is saved back unchanged");
    }

    const page = [SAMPLES.note[0], records[0], SAMPLES.mark[0]];
    const order = page.map((record) => registry.create(clone(record), newHost()).save());
    assert.deepEqual(order, page, "known and unknown records keep their order and content");

    const later = notes().createWidgetRegistry();
    const kept = later.create({ type: "example-counter", id: "e2", count: 3 }, newHost()).save();
    later.register(EXAMPLE_TYPE, exampleFactory);
    const { host, parent } = newStage();
    const real = later.create(kept, host);
    assert.equal(kit.visibleText(real.draw(parent)), "3", "once registered, the kept record is the real widget");
  });
});

describe("the choice widget", () => {
  function pickedRadios(parent) { return elementsOf(parent).filter((e) => e.getAttribute("role") === "radio" && e.getAttribute("aria-checked") === "true"); }
  function optionEl(parent, id) { return withAttr(parent, "data-option", id)[0]; }

  it("a picture, a text and a video option each draw as their own medium, and the pick and the text save and restore", () => {
    /* Adversarial where: only pictures are selectable (text or video options
       draw as nothing or as a picture), the pick is saved by position instead
       of option id, more than one option reads as picked, the text field is
       lost, or a reload shows nothing picked or the first option picked. */
    const sample = SAMPLES.choice[0];
    const registry = registryWithBuiltIns();
    const { host, parent } = newStage();
    const widget = registry.create(clone({ ...sample, picked: null, text: "" }), host);
    widget.draw(parent);

    const radios = elementsOf(parent).filter((e) => e.getAttribute("role") === "radio");
    assert.equal(radios.length, 3, "one selectable element per option");
    assert.deepEqual(radios.map((e) => e.getAttribute("data-option")), ["opt-b", "opt-a", "opt-v"], "in the order listed");
    assert.equal(pickedRadios(parent).length, 0, "nothing is picked before the human picks");
    assert.ok(kit.descendants(optionEl(parent, "opt-b")).some((e) => e.localName === "img" && e.getAttribute("src") === "pic/b.png"), "the picture option holds an image");
    assert.ok(kit.visibleText(optionEl(parent, "opt-a")).includes("Keep the table as it is"), "the text option shows its words");
    assert.ok(kit.descendants(optionEl(parent, "opt-v")).some((e) => e.localName === "video" && e.getAttribute("src") === "clip/v.mp4"), "the video option holds a video");

    optionEl(parent, "opt-v").click();
    optionEl(parent, "opt-a").click();
    assert.equal(pickedRadios(parent).length, 1, "a second pick replaces the first");
    assert.equal(pickedRadios(parent)[0].getAttribute("data-option"), "opt-a");
    const field = elementsOf(parent).find((e) => e.localName === "textarea");
    assert.ok(field, "a text field comes with the options");
    kit.type(field, "Closest to what we use today");

    const last = host.saved[host.saved.length - 1];
    assert.deepEqual(last, sample, "the pick and the text save as one record");

    const reloaded = newStage();
    const again = registryWithBuiltIns().create(JSON.parse(JSON.stringify(last)), reloaded.host);
    again.draw(reloaded.parent);
    assert.deepEqual(pickedRadios(reloaded.parent).map((e) => e.getAttribute("data-option")), ["opt-a"]);
    assert.equal(elementsOf(reloaded.parent).find((e) => e.localName === "textarea").value, "Closest to what we use today");
  });

  it("a choice with no options and a choice whose pick is not among them draw and save without throwing", () => {
    /* Adversarial where: a card that lists no options, or a saved pick whose
       option was removed from the card, crashes the draw so the whole page
       loses its controls. */
    const registry = registryWithBuiltIns();
    const rows = [
      { type: "choice", id: "ch-0", options: [], picked: null, text: "" },
      { type: "choice", id: "ch-9", options: [{ id: "kept", kind: "text", text: "Kept" }], picked: "removed", text: "note" },
    ];
    for (const record of rows) {
      const { host, parent } = newStage();
      const widget = registry.create(clone(record), host);
      assert.doesNotThrow(() => widget.draw(parent));
      assert.equal(widget.save().id, record.id);
      assert.equal(widget.save().text, record.text, "the text survives");
      assert.equal(pickedRadios(parent).length, 0, "no option reads as picked for a pick it does not hold");
    }
  });
});

describe("the layer depends on the interface, not on a widget", () => {
  it("notes.js holds no lookup of a widget by name and names no built-in widget", () => {
    /* Adversarial where: the layer keeps a `widgets[name]` table or a
       per-widget branch, so a new widget needs an edit to notes.js and the
       factory rule is only on paper. */
    const code = fs.readFileSync(NOTES_PATH, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
    const lookups = [
      /\bwidgets?\s*\[/i, /\bfactories\s*\[/i, /\bregistry\s*\[/i, /\bbyName\b/, /\bwidgetByName\b/i,
      /\bgetWidget\w*\s*\(/, /\blookupWidget\w*\s*\(/,
    ];
    for (const pattern of lookups) assert.ok(!pattern.test(code), `notes.js matches ${pattern}`);
    for (const name of ["choice", "verdict", "waiting"]) {
      assert.ok(!new RegExp(`case\\s+["']${name}["']|===?\\s*["']${name}["']|["']${name}["']\\s*:`).test(code), `notes.js branches on the built-in "${name}"`);
    }
    assert.equal(typeof notes().createWidgetRegistry, "function", "notes.js exports the registry");
  });
});
