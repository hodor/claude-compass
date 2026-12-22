const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const COMPASS_REVIEW = path.join(__dirname, "..", "compass-review");
const character = require(path.join(COMPASS_REVIEW, "character.js"));
const notes = require(path.join(COMPASS_REVIEW, "notes.js"));
const machine = require(path.join(COMPASS_REVIEW, "machine.js"));

const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

const words = (key) => machine.MACHINE.states.find((s) => `${s.part}.${s.id}` === key).message;
const SAVED = words("answer.saved_waiting");
const TAKEN = words("answer.taken");
const RELOADING = words("page.reloading");
const DONE = { state: "done", text: "Plan revised", step: null, of: null, after_send: 0 };
const named = (scope, cls) => kit.descendants(scope).filter((e) => e.classList.contains(cls));

function layer(extra = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const host = kit.makeHost();
  const clock = kit.makeClock(Date.UTC(2026, 11, 19, 12, 0, 0), 1000);
  const page = { slides: [{ id: "s1", title: "Budget", number: 1, cards: [] }] };
  const mounted = notes.mount({ doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, character, machine, ...extra });
  const shown = () => named(doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
  const line = () => (shown().length ? kit.visibleText(shown()[0]) : null);
  const look = () => named(doc.body, "cn-character")[0].getAttribute("data-look");
  return { layer: mounted, line, look, host };
}

describe("a review that is finished", () => {
  it("says Review finished at boot and never Ready for you", () => {
    /** Adversarial where: a finished page maps to the done look and speaks its
     *  line, telling the reader the review is ready for them. */
    const { line, look } = layer({ finished: true });
    assert.match(line(), /^Review finished/);
    assert.equal(look(), "done");
  });

  it("says Review finished when the host reports the end, then the answer words of the layer", () => {
    const { layer: l, line } = layer();
    l.receive({ type: "finished" });
    assert.ok(line(), "something is said");
    assert.doesNotMatch(line(), /Ready for you/);
  });

  it("says Review finished even where the state list is not loaded", () => {
    /** Adversarial where: a page with no table throws or stays silent. */
    const { line } = layer({ finished: true, machine: null });
    assert.equal(line(), "Review finished");
  });
});

describe("an answer the human gave", () => {
  it("shows the saved words, then the taken words, each with the look of its state", () => {
    /** Adversarial where: the two states read alike, so the page cannot tell
     *  an answer nobody took from one Compass acts on. */
    const { layer: l, line, look } = layer();
    l.receive({ type: "answer-state", state: "saved_waiting", answers: 1 });
    assert.equal(line(), SAVED);
    assert.equal(look(), machine.MACHINE.looks[machine.MACHINE.states.find((s) => s.part === "answer" && s.id === "saved_waiting").look].base);
    l.receive({ type: "answer-state", state: "taken", answers: 1 });
    assert.equal(line(), TAKEN);
    assert.notEqual(SAVED, TAKEN);
  });

  it("shows the words of the state the page boots in", () => {
    for (const [state, expected] of [["saved_waiting", SAVED], ["taken", TAKEN]]) {
      assert.equal(layer({ answer: state }).line(), expected, state);
    }
  });

  it("never says Ready for you while an answer waits, even when an earlier round is done", () => {
    /** Adversarial where: an old done status turns the character to Ready for
     *  you the moment the human answers. */
    const { layer: l, line } = layer({ saved: { status: DONE } });
    l.receive({ type: "answer-state", state: "saved_waiting", answers: 1 });
    assert.equal(line(), SAVED);
    l.receive({ type: "status", status: DONE });
    assert.equal(line(), SAVED, "a done status does not speak while an answer waits");
  });

  it("ignores a done written before the newest answer was handed on", () => {
    /** Adversarial where: a done that does not count the newest answer ends the
     *  round, so the page says all done while Compass has not finished. */
    const { layer: l, line } = layer();
    l.receive({ type: "answer-state", state: "taken", answers: 2 });
    l.receive({ type: "status", status: { ...DONE, after_answers: 1 } });
    assert.equal(line(), TAKEN);
    l.receive({ type: "answer-state", state: "idle", answers: 2 });
    assert.doesNotMatch(String(line()), /All done/, "the stale done was not kept");
  });

  it("speaks the end of the round when a done that counts the answer arrives and the state turns idle", () => {
    const { layer: l, line, look } = layer();
    l.receive({ type: "answer-state", state: "taken", answers: 1 });
    l.receive({ type: "status", status: { ...DONE, after_answers: 1 } });
    l.receive({ type: "answer-state", state: "idle", answers: 1 });
    assert.match(line(), /All done/);
    assert.equal(look(), "done");
  });

  it("takes the local answered mark only from idle, and the stream is the authority after it", () => {
    /** Adversarial where: the local mark made on the click overrides a taken
     *  state the stream already reported. */
    const { layer: l, line } = layer();
    l.receive({ type: "answer-state", state: "saved_waiting", local: true });
    assert.equal(line(), SAVED);
    l.receive({ type: "answer-state", state: "taken", answers: 1 });
    l.receive({ type: "answer-state", state: "saved_waiting", local: true });
    assert.equal(line(), TAKEN);
  });

  it("refuses an unknown state and a message after the review finished", () => {
    const { layer: l, line } = layer();
    l.receive({ type: "answer-state", state: "sideways" });
    assert.equal(line(), "Waiting on you");
    l.receive({ type: "finished" });
    l.receive({ type: "answer-state", state: "taken", answers: 1 });
    assert.doesNotMatch(String(line()), new RegExp(TAKEN.slice(0, 12)));
  });
});

describe("a page that is about to reload", () => {
  it("shows the reloading words, ahead of an answer state", () => {
    const { layer: l, line } = layer();
    l.receive({ type: "answer-state", state: "taken", answers: 1 });
    l.receive({ type: "page-state", state: "reloading" });
    assert.equal(line(), RELOADING);
  });

  it("does not cover the finished words", () => {
    const { layer: l, line } = layer({ finished: true });
    l.receive({ type: "page-state", state: "reloading" });
    assert.match(line(), /^Review finished/);
  });
});
