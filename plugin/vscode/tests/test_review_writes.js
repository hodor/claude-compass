// Tests for every write the Compass Review extension for VS Code and Cursor
// makes to the review files, run with `node --test`. They drive
// plugin/vscode/compass-review/extension.js against a stub `vscode` module and
// real files in a temporary project folder, and record each call the extension
// makes to a mutating `fs` function (and each document it saves) so the writes
// are asserted as a list, not inferred.
//
// The writes, each with the call site in extension.js:
//
// - `<id>.seen`, empty, written once when a request is first taken up
//   (markSeen, called from track).
// - `<id>.verdict.tmp` then a rename to `<id>.verdict.json`, the answer to a
//   review of one document (send).
// - `<id>.verdict.tmp` then a rename to `<id>.verdict.json` when one click
//   answers every document of a several-document review and nothing was sent
//   before; `<id>.verdict.<n>.tmp` then a rename to `<id>.verdict.<n>.json` for
//   a click that answers some documents, `<n>` the lowest position answered
//   (sendRows).
// - `doc.save()` on each unsaved listed document, before either verdict write
//   decides anything (saveListed).
//
// The extension writes no other file. Notes, outside notes, the walk and the
// read marks live in its memory until a verdict carries them. It takes no
// lock, writes no `<id>.closed`, `<id>.moved.<i>`, `<id>.taken` or revision
// file, and reads neither `<id>.closed` nor `<id>.moved.<i>` before it answers.
// The tests that show where it differs from the protocol in reviewlib.py say so
// in their names.

"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");
const { makeTempDir } = require("../../obsidian/tests/tmp_folders.js");

const EXT_DIR = path.resolve(__dirname, "..", "compass-review");
const PACKAGE = JSON.parse(fs.readFileSync(path.join(EXT_DIR, "package.json"), "utf8"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// The unpatched writers: the test's own file work goes through these, so every
// call the log records was made by the extension.
const real = {
  writeFileSync: fs.writeFileSync,
  appendFileSync: fs.appendFileSync,
  renameSync: fs.renameSync,
  copyFileSync: fs.copyFileSync,
  unlinkSync: fs.unlinkSync,
  rmSync: fs.rmSync,
  mkdirSync: fs.mkdirSync,
  openSync: fs.openSync,
  linkSync: fs.linkSync,
};

class Log {
  constructor(root) {
    this.root = root;
    this.calls = [];
    this.beforeRename = null;
    this.failRename = false;
  }
  note(call, file, to) {
    this.calls.push(to ? `${call} ${path.basename(file)} -> ${path.basename(to)}` : `${call} ${path.basename(file)}`);
  }
}

// One log at a time is installed; node runs the tests of a file one after the
// other, so the patched functions always report to the test that is running.
let logNow = null;
for (const name of Object.keys(real)) {
  fs[name] = function (...args) {
    const log = logNow;
    const target = typeof args[0] === "string" ? args[0] : "";
    if (log && target.startsWith(log.root)) {
      const writes = name !== "openSync" || (typeof args[1] === "string" && args[1] !== "r");
      if (writes && name === "renameSync") {
        if (log.beforeRename) log.beforeRename(target, args[1]);
        if (log.failRename) {
          log.note("renameSync (refused)", target, args[1]);
          throw new Error("rename refused");
        }
      }
      if (writes) log.note(name, target, name === "renameSync" ? args[1] : undefined);
    }
    return real[name].apply(this, args);
  };
}

// ---- a stub `vscode` module ----

class Disposable {
  constructor(fn) { this.fn = fn; }
  dispose() { if (this.fn) this.fn(); }
}

function makeHost(folders, log) {
  const host = {
    folders,
    log,
    docs: new Map(),
    active: null,
    messages: [],
    posted: [],
    listeners: [],
    provider: null,
    view: null,
    tick: null,
    lists: { change: [], activeEditor: [] },
  };
  const uri = (fsPath) => {
    const p = path.normalize(fsPath);
    const slash = p.split(path.sep).join("/");
    return { scheme: "file", authority: "", path: slash, query: "", fragment: "", fsPath: p, toString: () => `file:///${encodeURI(slash)}` };
  };
  host.uri = uri;
  host.doc = (fsPath) => {
    const key = path.normalize(fsPath).toLowerCase();
    if (!host.docs.has(key)) {
      const doc = {
        uri: uri(fsPath),
        fileName: fsPath,
        languageId: "markdown",
        isDirty: false,
        saved: 0,
        getText: () => "x\n",
        async save() { this.saved++; this.isDirty = false; log.calls.push(`doc.save ${path.basename(fsPath)}`); return true; },
      };
      host.docs.set(key, doc);
    }
    return host.docs.get(key);
  };
  host.show = (fsPath) => {
    host.active = { document: host.doc(fsPath), viewColumn: 1 };
    for (const fn of host.lists.activeEditor) fn(host.active);
  };
  host.type = (fsPath) => {
    const doc = host.doc(fsPath);
    doc.isDirty = true;
    for (const fn of host.lists.change) fn({ document: doc, contentChanges: [{ text: "x", rangeOffset: 0, rangeLength: 0 }] });
  };
  const loose = (obj) => new Proxy(obj, {
    get(target, prop) {
      if (prop in target || typeof prop === "symbol" || prop === "then") return target[prop];
      return () => loose({ dispose() {} });
    },
  });
  const event = (list) => (fn) => { list.push(fn); return new Disposable(); };
  const message = (kind) => async (text) => { host.messages.push({ kind, text: String(text) }); return undefined; };
  const watcher = () => ({ onDidCreate: () => new Disposable(), onDidChange: () => new Disposable(), onDidDelete: () => new Disposable(), dispose() {} });
  host.api = loose({
    Uri: { file: uri, joinPath: (base, ...segs) => uri(path.join(base.fsPath, ...segs)) },
    Disposable,
    RelativePattern: class { constructor(base, pattern) { this.base = base; this.pattern = pattern; } },
    ViewColumn: { Active: -1, Beside: -2, One: 1, Two: 2 },
    workspace: loose({
      get workspaceFolders() { return folders.map((f, index) => ({ uri: uri(f), name: path.basename(f), index })); },
      get textDocuments() { return [...host.docs.values()]; },
      onDidChangeTextDocument: event(host.lists.change),
      onDidSaveTextDocument: event([]),
      onDidChangeWorkspaceFolders: event([]),
      createFileSystemWatcher: watcher,
    }),
    window: loose({
      get activeTextEditor() { return host.active || undefined; },
      get visibleTextEditors() { return host.active ? [host.active] : []; },
      get state() { return { focused: true, active: true }; },
      onDidChangeActiveTextEditor: event(host.lists.activeEditor),
      showInformationMessage: message("info"),
      showWarningMessage: message("warning"),
      showErrorMessage: message("error"),
      showTextDocument: async (target) => { host.show(target.fsPath); return host.active; },
      createOutputChannel: () => ({ appendLine() {}, dispose() {} }),
      registerWebviewViewProvider: (id, provider) => { host.provider = provider; return new Disposable(); },
    }),
    commands: loose({
      registerCommand: () => new Disposable(),
      executeCommand: async (id) => {
        if (id === "workbench.view.extension.compassReview" && !host.view && host.provider) {
          const view = {
            visible: true,
            webview: {
              options: {},
              html: "",
              cspSource: "stub:",
              asWebviewUri: (u) => ({ toString: () => `stub://${u.fsPath}` }),
              onDidReceiveMessage: (fn) => { host.listeners.push(fn); return new Disposable(); },
              postMessage: async (m) => { host.posted.push(JSON.parse(JSON.stringify(m))); return true; },
            },
            onDidChangeVisibility: () => new Disposable(),
            onDidDispose: () => new Disposable(),
          };
          host.view = view;
          await host.provider.resolveWebviewView(view);
        }
        return undefined;
      },
    }),
    env: loose({ appName: "Visual Studio Code" }),
    version: "1.100.0",
  });
  return host;
}

let currentVscode = null;
const originalLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === "vscode") return currentVscode;
  return originalLoad.apply(this, arguments);
};
function loadExtension(api) {
  currentVscode = api;
  for (const key of Object.keys(require.cache)) if (key.startsWith(EXT_DIR)) delete require.cache[key];
  return require(path.join(EXT_DIR, "extension.js"));
}

// ---- a window on a temporary project folder ----

const ID = "20261221T101500-a1b2c3";
const ID2 = "20261221T101600-d4e5f6";
const A = ".compass/specs/a.md";
const B = ".compass/plans/b.md";
const C = ".compass/plans/c.md";
const OUTSIDE = ".compass/research/elsewhere.md";
const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$/;

class Env {
  constructor(t, root, folder, host, ext, log) {
    this.root = root;
    this.folder = folder;
    this.host = host;
    this.ext = ext;
    this.log = log;
    t.after(() => {
      try {
        if (this.ext.deactivate) this.ext.deactivate();
        for (const d of this.host.context.subscriptions) if (d && typeof d.dispose === "function") { try { d.dispose(); } catch (e) { /* released with the window */ } }
      } finally {
        logNow = null;
        real.rmSync(root, { recursive: true, force: true, maxRetries: 5 });
      }
    });
  }
  abs(rel) { return path.join(this.folder, ...rel.split("/")); }
  get dir() { return path.join(this.folder, ".compass", "tmp", "review"); }
  file(name) { return path.join(this.dir, name); }
  names() { return fs.readdirSync(this.dir).sort(); }
  has(name) { return fs.existsSync(this.file(name)); }
  json(name) { return JSON.parse(fs.readFileSync(this.file(name), "utf8")); }
  put(rel, text = "x\n") {
    real.mkdirSync(path.dirname(this.abs(rel)), { recursive: true });
    real.writeFileSync(this.abs(rel), text);
  }
  request(id, files, extra = {}) {
    real.mkdirSync(this.dir, { recursive: true });
    for (const rel of files) this.put(rel);
    real.writeFileSync(this.file(`${id}.request.json`), JSON.stringify({
      id, surface: "vscode", file: files[0], files: files.map((file) => ({ file, why: "" })),
      title: "Approve the quokka plan", return: true, commit: "abc1234", session: "s", project: "orchard", ...extra,
    }));
  }
  drop(name, text = "") { real.writeFileSync(this.file(name), text); }
  // What the extension wrote, in order, since the window opened.
  writes() { return [...this.log.calls]; }
  forget() { this.log.calls.length = 0; }
  async activate() {
    const set = global.setInterval;
    global.setInterval = (fn) => { this.host.tick = fn; return { unref() {} }; };
    try {
      await this.ext.activate(this.host.context);
    } finally {
      global.setInterval = set;
    }
  }
  // Waits until the first file of a review is open in the editor.
  async ready() {
    const end = Date.now() + 3000;
    while (!(this.host.view && this.host.active)) {
      if (Date.now() > end) assert.fail("the review did not open");
      await sleep(10);
    }
    await sleep(30);
  }
  async say(msg) {
    await Promise.all(this.host.listeners.map((fn) => fn(msg)));
    await sleep(10);
  }
  card(id = ID) {
    const state = [...this.host.posted].reverse().find((m) => m.type === "state");
    return state ? state.cards.find((c) => c.id === id) : undefined;
  }
  notices() { return this.host.messages.map((m) => m.text); }
}

async function begin(t) {
  const root = makeTempDir("compass-writes-");
  const folder = path.join(root, "orchard");
  real.mkdirSync(folder, { recursive: true });
  const log = new Log(root);
  logNow = log;
  const host = makeHost([folder], log);
  const ext = loadExtension(host.api);
  host.context = {
    subscriptions: [],
    extensionUri: host.api.Uri.file(EXT_DIR),
    extensionPath: EXT_DIR,
    asAbsolutePath: (p) => path.join(EXT_DIR, p),
    globalState: { get: (k, d) => d, update: async () => {}, keys: () => [] },
    workspaceState: { get: (k, d) => d, update: async () => {}, keys: () => [] },
    extension: { packageJSON: PACKAGE, id: `${PACKAGE.publisher}.${PACKAGE.name}` },
  };
  return new Env(t, root, folder, host, ext, log);
}

// A window with a review of one document taken up and its file open.
async function oneDocument(t, extra = {}) {
  const env = await begin(t);
  env.request(ID, [A], extra);
  await env.activate();
  await env.ready();
  return env;
}

// A window with a review of three documents taken up.
async function threeDocuments(t) {
  const env = await begin(t);
  env.request(ID, [A, B, C]);
  await env.activate();
  await env.ready();
  return env;
}

const seenOnly = () => [`writeFileSync ${ID}.seen`];

// ---- <id>.seen ----

// Adversarial where: the marker is non-empty, is written again by every look
// at the folder, is written for a request another surface owns, or names the
// wrong id.
test("taking a request up writes an empty <id>.seen once, and a later look at the folder writes nothing", async (t) => {
  const env = await oneDocument(t);
  assert.deepEqual(env.writes(), seenOnly());
  assert.equal(fs.statSync(env.file(`${ID}.seen`)).size, 0);
  assert.deepEqual(env.names(), [`${ID}.request.json`, `${ID}.seen`]);
  env.host.tick();
  env.host.tick();
  assert.deepEqual(env.writes(), seenOnly());
});

// Adversarial where: a marker removed while the window holds the review is put
// back by the periodic look, which would hide the removal from whoever removed
// it.
test("<id>.seen removed while the window holds the review is not written again", async (t) => {
  const env = await oneDocument(t);
  real.unlinkSync(env.file(`${ID}.seen`));
  env.forget();
  env.host.tick();
  assert.deepEqual(env.writes(), []);
  assert.equal(env.has(`${ID}.seen`), false);
});

// Adversarial where: a marker is written for a request that is not this
// window's, is already answered, is damaged, or is a half-written temporary
// file, claiming a review the window does not hold.
test("requests the window does not take up get no <id>.seen", async (t) => {
  const env = await begin(t);
  real.mkdirSync(env.dir, { recursive: true });
  env.request("web1", [A], { surface: "web" });
  env.request("obs1", [A], { surface: "obsidian" });
  env.request("done1", [A]);
  env.drop("done1.verdict.json", JSON.stringify({ id: "done1", verdict: "approved" }));
  env.drop("broken.request.json", "{nope");
  env.drop("half.request.tmp", JSON.stringify({ id: "half", surface: "vscode", file: A }));
  await env.activate();
  await sleep(100);
  assert.deepEqual(env.writes(), []);
  assert.deepEqual(env.names().filter((n) => n.endsWith(".seen")), []);
});

// Adversarial where: a review the human or the agent closed is taken up,
// marked seen and shown as a live card, because the extension never reads
// `<id>.closed`.
test("a review whose <id>.closed exists is taken up, marked seen and shown (the extension does not read .closed)", async (t) => {
  const env = await begin(t);
  env.request(ID, [A]);
  env.drop(`${ID}.closed`);
  await env.activate();
  await env.ready();
  assert.deepEqual(env.writes(), seenOnly());
  assert.ok(env.card(ID), "the closed review is a card");
});

// ---- notes, the walk and marks write nothing ----

// Adversarial where: a note, an outside note or a step writes a draft file, so
// the review files change while the human is only composing.
test("notes, outside notes and the walk write no file", async (t) => {
  const env = await threeDocuments(t);
  env.forget();
  for (const msg of [
    { type: "ready" },
    { type: "step", id: ID, index: 1 },
    { type: "next", id: ID },
    { type: "prev", id: ID },
    { type: "nextUnread", id: ID },
    { type: "note", id: ID, index: 0, text: "tighten the opening" },
    { type: "outsideNote", id: ID, path: OUTSIDE, text: "this one too" },
  ]) await env.say(msg);
  assert.deepEqual(env.writes(), []);
  assert.deepEqual(env.names().filter((n) => !n.startsWith(`${ID}.request`) && n !== `${ID}.seen`), []);
  assert.equal(env.card(ID).files[0].note, "tighten the opening");
});

// ---- the verdict of a review of one document ----

// Adversarial where: the answer is written in place (a reader sees half of it),
// the temporary file stays behind, the fields are missing, or a lock, closed or
// taken marker appears beside it.
test("approving a review of one document stages <id>.verdict.tmp, renames it to <id>.verdict.json and writes nothing else", async (t) => {
  const env = await oneDocument(t);
  env.forget();
  await env.say({ type: "send", id: ID, verdict: "approved" });
  assert.deepEqual(env.writes(), [
    `writeFileSync ${ID}.verdict.tmp`,
    `renameSync ${ID}.verdict.tmp -> ${ID}.verdict.json`,
  ]);
  const { at, ...rest } = env.json(`${ID}.verdict.json`);
  assert.deepEqual(rest, { id: ID, file: A, verdict: "approved", notes: "", comments: [], edited: [] });
  assert.match(at, ISO);
  assert.deepEqual(env.names(), [`${ID}.request.json`, `${ID}.seen`, `${ID}.verdict.json`]);
  assert.deepEqual(env.notices(), ["Approved, sent to Claude"]);
  assert.equal(env.card(ID), undefined, "the card leaves the panel");
});

// Adversarial where: the note, the outside note or the typed edit is dropped
// from the answer, the edited file is listed twice, or the unsaved text is
// written after the verdict instead of before.
test("changes carry the note, the outside note and the typed edit, and the unsaved document is saved before the verdict is staged", async (t) => {
  const env = await oneDocument(t);
  await env.say({ type: "note", id: ID, index: 0, text: "  tighten the opening  " });
  await env.say({ type: "outsideNote", id: ID, path: OUTSIDE, text: " fix this too " });
  env.host.type(env.abs(A));
  env.host.type(env.abs(A));
  env.forget();
  await env.say({ type: "send", id: ID, verdict: "changes" });
  assert.deepEqual(env.writes(), [
    "doc.save a.md",
    `writeFileSync ${ID}.verdict.tmp`,
    `renameSync ${ID}.verdict.tmp -> ${ID}.verdict.json`,
  ]);
  const answer = env.json(`${ID}.verdict.json`);
  assert.equal(answer.verdict, "changes");
  assert.equal(answer.notes, "  tighten the opening  ");
  assert.deepEqual(answer.comments, [{ file: OUTSIDE, note: "fix this too" }]);
  assert.deepEqual(answer.edited, [A]);
});

// Adversarial where: "Needs changes" with nothing to send, or a verdict word
// that is neither of the two, writes a verdict.
test("changes with no note, outside note or edit, and an unknown verdict word, write nothing", async (t) => {
  const env = await oneDocument(t);
  env.forget();
  await env.say({ type: "send", id: ID, verdict: "changes" });
  await env.say({ type: "send", id: ID, verdict: "maybe" });
  assert.deepEqual(env.writes(), []);
  assert.deepEqual(env.notices(), []);
  assert.equal(env.has(`${ID}.verdict.json`), false);
});

// Adversarial where: a verdict another surface wrote first is replaced, or the
// refused send leaves the human's unsaved text unsaved.
test("a send after another surface answered writes no verdict, leaves the other answer and still saves the unsaved document", async (t) => {
  const env = await oneDocument(t);
  env.host.type(env.abs(A));
  env.drop(`${ID}.verdict.json`, JSON.stringify({ id: ID, verdict: "changes", notes: "from the page" }));
  env.forget();
  await env.say({ type: "send", id: ID, verdict: "approved" });
  assert.deepEqual(env.writes(), ["doc.save a.md"]);
  assert.equal(env.json(`${ID}.verdict.json`).notes, "from the page");
  assert.deepEqual(env.notices(), ["This review was already answered, so nothing was sent"]);
});

// Adversarial where: a verdict is written for a review whose request file was
// removed, leaving an answer no request owns.
test("a send after the request was withdrawn writes no verdict", async (t) => {
  const env = await oneDocument(t);
  real.unlinkSync(env.file(`${ID}.request.json`));
  env.forget();
  await env.say({ type: "send", id: ID, verdict: "approved" });
  assert.deepEqual(env.writes(), []);
  assert.deepEqual(env.notices(), ["This review was withdrawn, so nothing was sent"]);
  assert.equal(env.has(`${ID}.verdict.json`), false);
});

// Adversarial where: a closed review is refused the way answer_document refuses
// it, or answered anyway; the extension checks the request file and the verdict
// files only.
test("a send on a review closed after it was taken up still writes <id>.verdict.json (the extension does not read .closed)", async (t) => {
  const env = await oneDocument(t);
  env.drop(`${ID}.closed`);
  env.forget();
  await env.say({ type: "send", id: ID, verdict: "approved" });
  assert.deepEqual(env.writes(), [
    `writeFileSync ${ID}.verdict.tmp`,
    `renameSync ${ID}.verdict.tmp -> ${ID}.verdict.json`,
  ]);
  assert.equal(env.json(`${ID}.verdict.json`).verdict, "approved");
});

// Adversarial where: the verdict is created only when none exists, as the
// service does with an exclusive link under the answer lock, or replaces one
// that appeared after the check. The extension takes no lock and its rename
// replaces.
test("no lock is taken, and a verdict landing between the check and the rename is replaced", async (t) => {
  const env = await oneDocument(t);
  const lockedAtRename = [];
  env.log.beforeRename = (from, to) => {
    lockedAtRename.push(...env.names().filter((n) => n.endsWith(".lock")));
    real.writeFileSync(to, JSON.stringify({ id: ID, file: A, verdict: "changes", notes: "from the page" }));
  };
  env.forget();
  await env.say({ type: "send", id: ID, verdict: "approved" });
  assert.deepEqual(lockedAtRename, []);
  assert.deepEqual(env.writes().filter((w) => w.includes(".lock")), []);
  assert.equal(env.json(`${ID}.verdict.json`).verdict, "approved");
  assert.deepEqual(env.notices(), ["Approved, sent to Claude"]);
});

// Adversarial where: a failed rename loses the answer silently, drops the card
// so the human cannot send again, or a retry leaves two staged files.
test("a rename that fails leaves <id>.verdict.tmp, reports the failure, keeps the card, and a second send completes", async (t) => {
  const env = await oneDocument(t);
  env.log.failRename = true;
  await env.say({ type: "send", id: ID, verdict: "approved" });
  assert.equal(env.has(`${ID}.verdict.tmp`), true);
  assert.equal(env.has(`${ID}.verdict.json`), false);
  assert.match(env.notices()[0], /handling the card failed - rename refused/);
  assert.ok(env.card(ID), "the card stays");
  env.log.failRename = false;
  await env.say({ type: "send", id: ID, verdict: "approved" });
  assert.equal(env.has(`${ID}.verdict.json`), true);
  assert.equal(env.has(`${ID}.verdict.tmp`), false);
});

// ---- the verdicts of a review of several documents ----

// Adversarial where: "Approve all" on rows with no note writes one file per row,
// omits a document, or reorders the documents.
test("Approve all on three documents with no note writes one <id>.verdict.json listing every document in request order", async (t) => {
  const env = await threeDocuments(t);
  env.forget();
  await env.say({ type: "approveAll", id: ID });
  assert.deepEqual(env.writes(), [
    `writeFileSync ${ID}.verdict.tmp`,
    `renameSync ${ID}.verdict.tmp -> ${ID}.verdict.json`,
  ]);
  const answer = env.json(`${ID}.verdict.json`);
  assert.equal(answer.file, A);
  assert.equal(answer.verdict, "approved");
  assert.deepEqual(answer.files, [
    { file: A, read: true, verdict: "approved" },
    { file: B, read: false, verdict: "approved" },
    { file: C, read: false, verdict: "approved" },
  ]);
  assert.equal(env.card(ID), undefined);
});

// Adversarial where: a partial answer takes the whole name, takes the position
// of the click instead of the lowest position answered, carries the outside
// notes twice, or the last partial is written as the whole answer.
test("one click per document writes <id>.verdict.<n>.json named by the lowest position answered, and the last click is a partial too", async (t) => {
  const env = await threeDocuments(t);
  await env.say({ type: "outsideNote", id: ID, path: OUTSIDE, text: "see this" });
  await env.say({ type: "note", id: ID, index: 0, text: "rework the intro" });
  env.forget();
  await env.say({ type: "sendFile", id: ID, index: 1, verdict: "approved" });
  await env.say({ type: "sendFile", id: ID, index: 0, verdict: "changes" });
  await env.say({ type: "approveAll", id: ID });
  assert.deepEqual(env.writes(), [
    `writeFileSync ${ID}.verdict.1.tmp`,
    `renameSync ${ID}.verdict.1.tmp -> ${ID}.verdict.1.json`,
    `writeFileSync ${ID}.verdict.0.tmp`,
    `renameSync ${ID}.verdict.0.tmp -> ${ID}.verdict.0.json`,
    `writeFileSync ${ID}.verdict.2.tmp`,
    `renameSync ${ID}.verdict.2.tmp -> ${ID}.verdict.2.json`,
  ]);
  const first = env.json(`${ID}.verdict.1.json`);
  assert.deepEqual(first.files, [{ file: B, read: false, verdict: "approved", index: 1 }]);
  assert.deepEqual(first.comments, [{ file: OUTSIDE, note: "see this" }]);
  const second = env.json(`${ID}.verdict.0.json`);
  assert.deepEqual(second.files, [{ file: A, read: true, verdict: "changes", index: 0, note: "rework the intro" }]);
  assert.deepEqual(second.comments, [], "an outside note already sent is not sent again");
  assert.equal(env.has(`${ID}.verdict.json`), false);
  assert.equal(env.card(ID), undefined, "the card leaves once every document is sent");
});

// Adversarial where: a row sent twice writes twice, "Needs changes" on a row
// with nothing to say writes, or "Approve all" approves a row that carries a
// note.
test("a sent row, a changes row with nothing to say and a row holding a note are not written by a later click", async (t) => {
  const env = await threeDocuments(t);
  await env.say({ type: "sendFile", id: ID, index: 2, verdict: "approved" });
  env.forget();
  await env.say({ type: "sendFile", id: ID, index: 2, verdict: "approved" });
  await env.say({ type: "sendFile", id: ID, index: 1, verdict: "changes" });
  assert.deepEqual(env.writes(), []);
  await env.say({ type: "note", id: ID, index: 0, text: "not yet" });
  await env.say({ type: "approveAll", id: ID });
  assert.deepEqual(env.writes(), [
    `writeFileSync ${ID}.verdict.1.tmp`,
    `renameSync ${ID}.verdict.1.tmp -> ${ID}.verdict.1.json`,
  ]);
  assert.deepEqual(env.json(`${ID}.verdict.1.json`).files.map((f) => f.file), [B]);
});

// Adversarial where: a document another surface already answered is answered
// again, or the whole answer is written over partial answers.
test("a document covered by a <id>.verdict.<n>.json from another surface is not answered again", async (t) => {
  const env = await threeDocuments(t);
  env.drop(`${ID}.verdict.2.json`, JSON.stringify({
    id: ID, file: C, verdict: "approved", notes: "", files: [{ file: C, read: true, verdict: "approved", index: 2 }],
  }));
  env.forget();
  await env.say({ type: "sendFile", id: ID, index: 2, verdict: "approved" });
  assert.deepEqual(env.writes(), []);
  assert.deepEqual(env.notices(), ["This review was already answered, so nothing was sent"]);
});

// Adversarial where: a document a newer review took over is refused, as
// answer_document refuses it, or answered here; the extension never reads
// `<id>.moved.<i>`.
test("a document marked <id>.moved.<i> is still answered with a partial verdict (the extension does not read .moved)", async (t) => {
  const env = await threeDocuments(t);
  env.drop(`${ID}.moved.1`);
  env.forget();
  await env.say({ type: "sendFile", id: ID, index: 1, verdict: "approved" });
  assert.deepEqual(env.writes(), [
    `writeFileSync ${ID}.verdict.1.tmp`,
    `renameSync ${ID}.verdict.1.tmp -> ${ID}.verdict.1.json`,
  ]);
});

// ---- a review replaced by a newer one ----

// Adversarial where: the replaced review gets a closing or moved marker the
// protocol expects, or the new one is not marked seen.
test("a newer request listing an unsent document of an older one hides the older card and writes only the newer <id>.seen", async (t) => {
  const env = await begin(t);
  env.request(ID, [A, B]);
  await env.activate();
  await env.ready();
  env.forget();
  env.request(ID2, [B, C]);
  env.host.tick();
  await sleep(30);
  assert.deepEqual(env.writes(), [`writeFileSync ${ID2}.seen`]);
  assert.equal(env.card(ID), undefined, "the older card is gone from the panel");
  assert.ok(env.card(ID2));
  assert.deepEqual(env.names().filter((n) => n.startsWith(ID) && !n.startsWith(ID2)), [`${ID}.request.json`, `${ID}.seen`]);
});
