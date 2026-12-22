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

const machine = require(path.join(COMPASS_REVIEW, "machine.js"));
const M = machine.MACHINE;
const WORDS = Object.fromEntries([...M.states, ...M.events].map((i) => [i.look, i.message]));
const WORKING = { state: "working", text: "Revising the plan", step: null, of: null };
const DONE = { state: "done", text: "Plan revised", step: null, of: null };
const SAYS = (id) => WORDS[id];

const named = (scope, cls) => kit.descendants(scope).filter((e) => e.classList.contains(cls));

function standalone(look) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const changes = [];
  const made = character.create({ doc, root, look, words: SAYS, timer: { set: () => 1, clear: () => {} }, onChange: () => changes.push(true) });
  const shown = () => named(doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
  const line = () => (shown().length ? kit.visibleText(shown()[0]) : null);
  return { doc, made, shown, line, changes };
}

function layer(options = {}) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const host = kit.makeHost();
  const clock = kit.makeClock(Date.UTC(2026, 11, 19, 12, 0, 0), 1000);
  const page = { slides: [{ id: "s1", title: "Budget", number: 1, cards: [] }] };
  const mounted = notes.mount({ doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, character, machine, ...options });
  const shown = () => named(doc.body, "cn-character-message").filter((e) => !kit.isHidden(e));
  const line = () => (shown().length ? kit.visibleText(shown()[0]) : null);
  return { layer: mounted, shown, line };
}

describe("the line of each state", () => {
  const STATES = ["state_send_working", "state_send_done", "state_lifecycle_open", "state_connection_reconnecting"];

  it("is said at creation and when the state changes, one line per state", () => {
    /** Adversarial where: a fresh figure stays silent, a change to the state already shown says
     *  it again, or one state speaks another state's line. */
    for (const first of STATES) {
      const { made, line } = standalone(first);
      assert.equal(line(), WORDS[first], `${first}: the first state speaks at creation`);
      for (const next of STATES.filter((l) => l !== first)) {
        made.setState(next);
        assert.equal(line(), WORDS[next], `${first} to ${next}`);
      }
    }
  });

  it("is said again only by a later change, after the reader closed it", () => {
    /** Adversarial where: a repeated setState of the same state brings a closed line back, or a
     *  later change stays silent because an earlier line was closed. */
    const { made, line, changes } = standalone("state_lifecycle_open");
    made.setState("state_send_working");
    assert.equal(line(), WORDS.state_send_working);
    made.dismiss();
    assert.equal(line(), null);
    made.setState("state_send_working");
    assert.equal(line(), null, "the same state does not speak again");
    made.setState("state_send_done");
    assert.equal(line(), WORDS.state_send_done, "a later change speaks its own line");
    assert.ok(changes.length >= 4, "the owner is told of each show and hide");
  });

  it("says the words of an event when it plays", () => {
    /** Adversarial where: an event plays silent or says the line of the state it settles into. */
    const { made, line } = standalone("state_send_idle");
    made.playEvent("event_send_send_failed");
    assert.equal(line(), WORDS.event_send_send_failed);
  });

  it("does not speak for a state it refuses", () => {
    /** Adversarial where: an unknown word blanks or replaces the line that is showing. */
    const { made, line } = standalone("state_lifecycle_open");
    made.setState("state_send_working");
    made.setState("sideways");
    assert.equal(line(), WORDS.state_send_working);
    assert.equal(made.el.getAttribute("data-look"), "state_send_working");
  });

  it("is replaced by words the owner says, and a say never changes the look", () => {
    /** Adversarial where: the look line stays beside later words, or a say shows the look line
     *  again afterwards. */
    const { made, line } = standalone("state_lifecycle_open");
    made.setState("state_send_done");
    made.say("All done, thank you! Nothing changed on this page.");
    assert.equal(line(), "All done, thank you! Nothing changed on this page.");
    assert.equal(made.el.getAttribute("data-look"), "state_send_done");
  });

  it("reaches screen readers as a polite status and closes on click, Enter, Space and Escape", () => {
    /** Adversarial where: the line sits in an element no screen reader announces, or one of the
     *  four closing inputs leaves it showing, or a change after a close stays hidden. */
    for (const how of ["click", "Enter", " ", "Escape"]) {
      const { doc, made, shown, line } = standalone("state_lifecycle_open");
      made.setState("state_send_working");
      const message = shown()[0];
      assert.equal(message.getAttribute("role"), "status");
      assert.equal(message.getAttribute("aria-live"), "polite");
      if (how === "click") message.click();
      else kit.key(message, how);
      assert.equal(line(), null, `${JSON.stringify(how)} closes the line`);
      made.setState("state_send_done");
      assert.equal(line(), WORDS.state_send_done, `${JSON.stringify(how)}: the next state speaks`);
      assert.equal(named(doc.body, "cn-character").length, 1);
    }
  });
});

describe("the line on the review layer", () => {
  it("shows the open review's words on a fresh page", () => {
    /** Adversarial where: a page that has not changed state yet shows the figure with no words. */
    assert.equal(layer().line(), WORDS.state_lifecycle_open);
  });

  it("says Compass's progress text while it works, a newer text in its place, and the done words after", () => {
    /** Adversarial where: the generic working line hides what Compass wrote, a newer text is
     *  never said because the state did not change, or the done state keeps a working line. */
    const { layer: l, line } = layer();
    l.receive({ type: "status", status: WORKING });
    assert.equal(line(), "Compass is working: Revising the plan");
    l.receive({ type: "status", status: WORKING });
    assert.equal(line(), "Compass is working: Revising the plan", "a second working status keeps the line");
    l.receive({ type: "status", status: { ...WORKING, text: "Building the page" } });
    assert.equal(line(), "Compass is working: Building the page");
    l.receive({ type: "status", status: DONE });
    assert.ok(line() && !line().startsWith("Compass is working"), `done shows its own words, got ${line()}`);
  });

  it("says the working event's words when Compass starts and wrote nothing", () => {
    /** Adversarial where: an empty text leaves "Compass is working: " with nothing after it. */
    const { layer: l, line } = layer();
    l.receive({ type: "status", status: { ...WORKING, text: "" } });
    assert.equal(line(), WORDS.event_send_agent_working);
  });

  it("says that Compass stopped, with its last words, in place of the working line", () => {
    /** Adversarial where: a stopped status is dropped as unknown and the working line stays, or
     *  the generic stopped line hides the words Compass left. */
    const { layer: l, line } = layer();
    l.receive({ type: "status", status: WORKING });
    l.receive({ type: "status", status: { state: "stopped", text: "Waiting for the seeds", last: "Waiting for the seeds",
      judged: true, after_send: 0, after_answers: 1 } });
    assert.equal(line(), "Compass stopped. Last words: Waiting for the seeds");
  });

  it("says how to wake a session that is gone", () => {
    /** Adversarial where: a gone session reads like a stopped turn and names no next step. */
    const { layer: l, line } = layer();
    l.receive({ type: "status", status: { state: "session_gone", last: "", judged: true, after_send: 0 } });
    assert.match(line(), /Open Claude Code here and send any message\./);
  });

  it("says which review it waits on", () => {
    /** Adversarial where: the hand off reads as stopped or names no review. */
    const { layer: l, line } = layer();
    l.receive({ type: "status", status: { state: "handed_off", title: "The planting plan", judged: true, after_send: 0 } });
    assert.equal(line(), "Waiting for your answer in The planting plan.");
  });

  it("promises no pickup of a send once nothing is left to do", () => {
    /** Adversarial where: a rest status falls through to a send that waits to be picked up. */
    const { layer: l, line } = layer({ sends: 1 });
    l.receive({ type: "status", status: { state: "rest", judged: true, after_send: 1, after_answers: 1 } });
    assert.notEqual(line(), WORDS.state_send_saved_waiting);
  });

  it("returns to the open review's words when the status is cleared", () => {
    /** Adversarial where: a cleared status leaves the previous state's words showing. */
    const { layer: l, line } = layer();
    l.receive({ type: "status", status: DONE });
    l.receive({ type: "status", status: null });
    assert.equal(line(), WORDS.state_lifecycle_open);
  });
});
