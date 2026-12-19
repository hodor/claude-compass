const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const COMPASS_REVIEW = path.join(__dirname, "..", "compass-review");
const character = require(path.join(COMPASS_REVIEW, "character.js"));
const notes = require(path.join(COMPASS_REVIEW, "notes.js"));

const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

const LINES = { working: "Working on your notes", done: "Ready for you", waiting: "Waiting on you" };
const WORKING = { state: "working", text: "Revising the plan", step: null, of: null };
const DONE = { state: "done", text: "Plan revised", step: null, of: null };

const named = (scope, cls) => kit.descendants(scope).filter((e) => e.classList.contains(cls));

function standalone(look) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const changes = [];
  const made = character.create({ doc, root, look, onChange: () => changes.push(true) });
  const shown = () => named(doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
  const line = () => (shown().length ? kit.visibleText(shown()[0]) : null);
  return { doc, made, shown, line, changes };
}

function layer() {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const host = kit.makeHost();
  const clock = kit.makeClock(Date.UTC(2026, 11, 19, 12, 0, 0), 1000);
  const page = { slides: [{ id: "s1", title: "Budget", number: 1, cards: [] }] };
  const mounted = notes.mount({ doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, character });
  const shown = () => named(doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
  const line = () => (shown().length ? kit.visibleText(shown()[0]) : null);
  return { layer: mounted, shown, line };
}

describe("the line of each look", () => {
  it("is said at creation and when the look changes, one line per look", () => {
    /** Adversarial where: a fresh figure stays silent, a change to the look
     *  already shown says it again, or one look speaks another look's line. */
    for (const first of Object.keys(LINES)) {
      const { made, line } = standalone(first);
      assert.equal(line(), LINES[first], `${first}: the first look speaks at creation`);
      for (const next of Object.keys(LINES).filter((l) => l !== first)) {
        made.setLook(next);
        assert.equal(line(), LINES[next], `${first} to ${next}`);
      }
    }
  });

  it("is said again only by a later change, after the reader closed it", () => {
    /** Adversarial where: a repeated setLook of the same look brings a closed
     *  line back, or a later look change stays silent because an earlier line
     *  was closed. */
    const { made, line, changes } = standalone("waiting");
    assert.equal(line(), LINES.waiting);
    made.setLook("working");
    assert.equal(line(), LINES.working);
    made.dismiss();
    assert.equal(line(), null);
    made.setLook("working");
    assert.equal(line(), null, "the same look does not speak again");
    made.setLook("done");
    assert.equal(line(), LINES.done, "a later change speaks its own line");
    assert.ok(changes.length >= 4, "the owner is told of each show and hide");
  });

  it("does not speak for a look it refuses", () => {
    /** Adversarial where: an unknown look word blanks or replaces the line
     *  that is showing. */
    const { made, line } = standalone("waiting");
    made.setLook("working");
    made.setLook("sideways");
    assert.equal(line(), LINES.working);
    assert.equal(made.el.getAttribute("data-look"), "working");
  });

  it("is replaced by words the owner says, and a say never changes the look", () => {
    /** Adversarial where: the look line stays beside later words, or a say
     *  shows the look line again afterwards. */
    const { made, line } = standalone("waiting");
    made.setLook("done");
    made.say("All done, thank you! Nothing changed on this page.");
    assert.equal(line(), "All done, thank you! Nothing changed on this page.");
    assert.equal(made.el.getAttribute("data-look"), "done");
  });

  it("reaches screen readers as a polite status and closes on click, Enter, Space and Escape", () => {
    /** Adversarial where: the line sits in an element no screen reader
     *  announces, or one of the four closing inputs leaves it showing, or a
     *  look change after a close stays hidden. */
    for (const how of ["click", "Enter", " ", "Escape"]) {
      const { doc, made, shown, line } = standalone("waiting");
      made.setLook("working");
      const message = shown()[0];
      assert.equal(message.getAttribute("role"), "status");
      assert.equal(message.getAttribute("aria-live"), "polite");
      if (how === "click") message.click();
      else kit.key(message, how);
      assert.equal(line(), null, `${JSON.stringify(how)} closes the line`);
      made.setLook("done");
      assert.equal(line(), LINES.done, `${JSON.stringify(how)}: the next look speaks`);
      assert.equal(named(doc.body, "cn-character").length, 1);
    }
  });
});

describe("the line on the review layer", () => {
  it("shows Waiting on you on a fresh page", () => {
    /** Adversarial where: a page that has not changed look yet shows the
     *  figure with no words. */
    assert.equal(layer().line(), LINES.waiting);
  });

  it("shows Working on your notes while Compass works, then Ready for you words once done", () => {
    /** Adversarial where: the layer closes the working line in the same step
     *  that draws it, or the done look shows the working line. */
    const { layer: l, line } = layer();
    l.receive({ type: "status", status: WORKING });
    assert.equal(line(), LINES.working);
    l.receive({ type: "status", status: WORKING });
    assert.equal(line(), LINES.working, "a second working status keeps the line");
    l.receive({ type: "status", status: DONE });
    assert.ok(line() && !/Working on your notes/.test(line()), `done look shows its own words, got ${line()}`);
  });

  it("returns to Waiting on you when the status is cleared", () => {
    /** Adversarial where: a cleared status leaves the previous look's words
     *  showing. */
    const { layer: l, line } = layer();
    l.receive({ type: "status", status: DONE });
    l.receive({ type: "status", status: null });
    assert.equal(line(), LINES.waiting);
  });
});
