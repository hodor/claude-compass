// Tests for an `obsidian://compass-review` link that carries
// `at=first-question`: the add-on shows the first page that holds an open
// question and sends that page `question-go`, the message of its "Go to the
// first" link, once the page has loaded.
//
// The stubbed Obsidian, DOM, vault and page frame are those of test_main.js,
// compiled here with its tests switched off.

const test = require("node:test");
const assert = require("node:assert/strict");
const Module = require("node:module");
const fs = require("node:fs");
const path = require("node:path");

const harness = (() => {
  const file = path.join(__dirname, "test_main.js");
  const source = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
  const end = source.indexOf("\nfunction pgAssertWhole(");
  assert.ok(end > 0, "test_main.js no longer holds the page helpers this file loads");
  const quiet = "const __off = Object.assign(() => {}, { beforeEach() {}, afterEach() {}, before() {}, after() {}, describe() {} });\n";
  const names = "loaded, pgFresh, pgFiles, pgSeed, pgBody, pgAt, pgFromFrame, pgLoad, pgQuiet, pgUntil, pgFrameIn, pgDoc, panelEl, reviewFiles, PG_DECK, PG_DIR, PG_REC, PG_PAGE, PG_LAYER, PLUGIN_DIR, pgNote";
  const compiled = new Module(file, module);
  compiled.filename = file;
  compiled.paths = Module._nodeModulePaths(__dirname);
  compiled._compile(`${quiet}${source.slice(0, end).replaceAll('require("node:test")', "__off")}\nmodule.exports = { ${names} };\n`, file);
  return compiled.exports;
})();

const {
  loaded, pgFresh, pgFiles, pgSeed, pgBody, pgAt, pgFromFrame, pgLoad, pgQuiet, pgUntil, pgFrameIn, pgDoc,
  panelEl, reviewFiles, PG_DECK, PG_DIR, PG_REC, PG_PAGE, PG_LAYER, PLUGIN_DIR, pgNote,
} = harness;

const asking = (...ids) => PG_DECK.replace("</body>", ids.map((id) =>
  `<fieldset class="answer" data-answer-id="${id}" data-about="${id}"><input type="radio" name="a-${id}" value="yes"></fieldset>`).join("") + "</body>");
const answered = (...ids) => Object.fromEntries(ids.map((id) => [id, { choice: "yes", text: "", about: "x", at: pgAt(1) }]));
const notesOf = (index, file, ids) => pgSeed(pgBody([], { index, file, answers: answered(...ids) }), `${PG_DIR}/1.notes.${index}.json`);

const SECOND = "specs/other.html";
// The record with its page, and a second page after them.
const twoPages = (first, second, notes) => ({
  [PG_REC]: "# Probe record\n",
  [PG_PAGE]: first,
  [SECOND]: second,
  ...reviewFiles("1", PG_REC, { files: [PG_REC, PG_PAGE, SECOND].map((file) => ({ file, why: "" })) }),
  [`${PLUGIN_DIR}/notes.js`]: PG_LAYER,
  ...notes,
});

// Follows the link and, when a page frame appears, loads it. The frame records
// every message; `gone()` lists the `question-go` ids posted since its load,
// since a message posted to a page that has not loaded is lost.
async function follow(files, params = {}) {
  pgFresh();
  const r = await loaded(files);
  await r.plugin.handler({ request: `${PG_DIR}/1.request.json`, ...params });
  await pgQuiet();
  const frame = pgFrameIn(panelEl(r.app));
  if (!frame) return { ...r, frame, gone: () => [] };
  const before = frame.contentWindow.posted.length;
  await pgLoad(frame);
  await pgQuiet();
  const gone = () => frame.contentWindow.posted.slice(before)
    .filter((p) => p.message && p.message.type === "question-go").map((p) => p.message.id);
  return { ...r, frame, gone };
}

const report = (frame, ids) => pgFromFrame(frame, { type: "questions", total: 2, open: ids.length, ids, first: ids[0] || null });

// Follows the link and checks the page shown holds `shown` and is sent `id`.
async function lands(files, shown, id) {
  const r = await follow(files, { at: "first-question" });
  assert.ok(r.frame, "no page was shown");
  assert.ok(pgDoc(r.frame).includes(`data-answer-id="${shown}"`), `the page shown holds no question ${shown}`);
  await report(r.frame, [id]);
  await pgUntil(() => r.gone().length > 0, "question-go sent to the loaded page");
  assert.deepEqual([...new Set(r.gone())], [id]);
  return r;
}

// Adversarial where: the link opens the record as before, the first question is
// sent although it holds an answer, or the message goes out before the page can
// hear it.
test("landing: at=first-question shows the page and sends it its first open question", async (t) => {
  await t.test("the first question holds an answer", async () => {
    await lands(pgFiles(notesOf(1, PG_PAGE, ["q1"]), { page: asking("q1", "q2") }), "q2", "q2");
  });
  await t.test("no question holds an answer", async () => {
    await lands(pgFiles({}, { page: asking("q1", "q2") }), "q1", "q1");
  });
});

// Adversarial where: only the first page is looked at, or a page with every
// question answered is shown before the one that waits.
test("landing: a review of several pages opens the first page with an open question", async (t) => {
  await t.test("the first page is answered", async () => {
    await lands(twoPages(asking("q1", "q2"), asking("q3", "q4"), notesOf(1, PG_PAGE, ["q1", "q2"])), "q3", "q3");
  });
  await t.test("both pages wait", async () => {
    await lands(twoPages(asking("q1", "q2"), asking("q3", "q4"), notesOf(1, PG_PAGE, ["q1"])), "q2", "q2");
  });
});

// Adversarial where: every later report of the page's open questions moves the
// person again.
test("landing: the page is moved to the question once", async () => {
  const r = await lands(pgFiles({}, { page: asking("q1", "q2") }), "q1", "q1");
  const sent = r.gone().length;
  await report(r.frame, ["q2"]);
  await report(r.frame, ["q1", "q2"]);
  assert.equal(r.gone().length, sent);
});

// Adversarial where: a link with no `at`, an unknown `at`, or a review with no
// open question still walks to a page and moves it.
test("landing: without an open question or at=first-question the review opens at its top", async (t) => {
  const rows = [
    ["no at", pgFiles({}, { page: asking("q1", "q2") }), {}],
    ["an unknown at", pgFiles({}, { page: asking("q1", "q2") }), { at: "top" }],
    ["every question answered", pgFiles(notesOf(1, PG_PAGE, ["q1", "q2"]), { page: asking("q1", "q2") }), { at: "first-question" }],
  ];
  for (const [name, files, params] of rows) {
    await t.test(name, async () => {
      const r = await follow(files, params);
      assert.equal(r.app.active && r.app.active.path, PG_REC, "the review opens on its first document");
      assert.deepEqual(r.gone(), []);
    });
  }
});

const step = (card) => ({ card, text: "Look here." });
const toured = (index, file, over = {}) => pgSeed(
  pgBody([], { index, file, tour: [step("c-finding")], status: { state: "done", text: "Ready" }, ...over }),
  `${PG_DIR}/1.notes.${index}.json`);
const sendFile = (n) => ({ [`${PG_DIR}/1.send.${n}.json`]: JSON.stringify({ id: "1", n, index: 1, file: PG_PAGE, at: pgAt(2) }) });

// Adversarial where: the link moves the person to the question while the page runs its change
// tour, only the page with the question is asked for a tour, or a tour shown in an earlier
// round counts for the round after a send.
test("landing: a review whose page holds an unseen tour opens at its top", async (t) => {
  const rows = [
    ["a tour not shown", pgFiles(toured(1, PG_PAGE), { page: asking("q1", "q2") })],
    ["a tour not shown on the second page", twoPages(asking("q1"), asking("q3"), toured(2, SECOND))],
    ["a tour shown before the newest send", pgFiles({ ...toured(1, PG_PAGE, { tour_seen: 1 }), ...sendFile(2) }, { page: asking("q1", "q2") })],
  ];
  for (const [name, files] of rows) {
    await t.test(name, async () => {
      const r = await follow(files, { at: "first-question" });
      assert.equal(r.app.active && r.app.active.path, PG_REC, "the review opens on its first document");
      assert.deepEqual(r.gone(), []);
    });
  }
});

// Adversarial where: a stored tour keeps every later link at the top once it has been shown.
test("landing: a tour that has been shown does not hold the review at its top", async (t) => {
  await t.test("shown before any send", async () => {
    await lands(pgFiles(toured(1, PG_PAGE, { tour_seen: 1 }), { page: asking("q1", "q2") }), "q1", "q1");
  });
  await t.test("shown in the round of the newest send", async () => {
    await lands(pgFiles({ ...toured(1, PG_PAGE, { tour_seen: 2 }), ...sendFile(2) }, { page: asking("q1", "q2") }), "q1", "q1");
  });
});

// Adversarial where: a stored tour that the page layer would not start keeps the review at its
// top: Compass not done, the steps of a later page, a step whose card and note are gone, or a
// half-typed note on the page.
test("landing: a stored tour that no page is about to run does not hold the review", async (t) => {
  const working = { status: { state: "working", text: "Reading" } };
  const rows = [
    ["Compass is not done", pgFiles(toured(1, PG_PAGE, working), { page: asking("q1", "q2") })],
    ["the steps of a page the tour reaches later", pgFiles(toured(1, PG_PAGE, { tour_plan: [3, 1] }), { page: asking("q1", "q2") })],
    ["a step on a card that left the page", pgFiles(toured(1, PG_PAGE, { tour: [step("c-gone")] }), { page: asking("q1", "q2") })],
    ["a half-typed note", pgFiles(toured(1, PG_PAGE, { notes: [pgNote("n1")], drafts: { n1: "half typed" } }), { page: asking("q1", "q2") })],
  ];
  for (const [name, files] of rows) {
    await t.test(name, async () => {
      await lands(files, "q1", "q1");
    });
  }
});
