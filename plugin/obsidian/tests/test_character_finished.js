// Tests for the host message { type: "finished-seen" }: a host that sets
// `host.ackFinished` keeps a finished page drawn, and the layer tells it once the
// finished words of the character were closed. Run with `node --test`.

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

function layerWith(hostFlags) {
  const doc = new kit.FakeDocument();
  const root = doc.createElement("div");
  doc.body.appendChild(root);
  const host = Object.assign(kit.makeHost(), hostFlags);
  const clock = kit.makeClock(Date.UTC(2026, 11, 19, 12, 0, 0), 1000);
  const page = { slides: [{ id: "s1", title: "Budget", number: 1, cards: [] }] };
  const layer = notes.mount({ doc, root, host, now: clock.now, slide: "s1", measure: () => page, goTo: () => {}, character });
  const words = () => kit.descendants(doc.body).filter((e) => e.classList.contains("cn-character-message"))[0];
  return { layer, host, words };
}

describe("finished-seen", () => {
  it("is posted once when the finished words are closed, and only to a host that asked", () => {
    /** Adversarial where: the host is told before the words are read, told on
     *  every later change, told twice, or told when it never asked, which makes a
     *  served page's host reject an unknown message. */
    const asking = layerWith({ ackFinished: true });
    asking.layer.receive({ type: "finished" });
    assert.equal(asking.host.of("finished-seen").length, 0, "not before the words are closed");
    asking.words().click();
    assert.equal(asking.host.of("finished-seen").length, 1);
    asking.layer.receive({ type: "finished" });
    asking.layer.refresh();
    assert.equal(asking.host.of("finished-seen").length, 1, "once");

    const quiet = layerWith({});
    quiet.layer.receive({ type: "finished" });
    quiet.words().click();
    assert.equal(quiet.host.of("finished-seen").length, 0, "a host that did not ask is not told");
  });
});
