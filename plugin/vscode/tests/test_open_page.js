// Tests for the "Open review page" command of the Compass Review extension for
// VS Code and Cursor, run with `node --test`. They drive
// plugin/vscode/compass-review/extension.js and its package.json against a stub
// `vscode` module, real files in a temporary project folder and a real HTTP
// server on 127.0.0.1 standing in for the Compass note service.
//
// What the command satisfies:
//
// - package.json contributes a command whose title names "Open review page",
//   and the extension registers that command id when it is activated.
// - The command opens, in the browser (`vscode.env.openExternal`), the bar of
//   the open review that lists the document of the active editor, and nothing
//   else: `http://127.0.0.1:<port>/r/<id>/<token>`. The note service is found
//   from `<folder>/.compass/tmp/review/serve.json` (`{"port", "pid", "secret"}`)
//   and `<token>` is the lowercase hex HMAC-SHA256 of the review id keyed with
//   the secret, as the service computes it.
// - A review is open while `<folder>/.compass/tmp/review/<id>.request.json`
//   exists and `<id>.closed` does not. The request's `files` is a list of
//   `{file, why}` with `file` relative to the folder, `/`-separated.
// - With no open review of the document (no active editor, no review, a review
//   of other documents, a closed review, no service), the command shows exactly
//   one single-line message through `showInformationMessage`,
//   `showWarningMessage` or `showErrorMessage`, and opens nothing.

"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const Module = require("node:module");

const EXT_DIR = path.resolve(__dirname, "..", "compass-review");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// A leaked watcher or timer must not keep the process alive after the last test.
test.after(() => { setTimeout(() => process.exit(process.exitCode || 0), 2000).unref(); });

const tokenFor = (secret, id) => crypto.createHmac("sha256", Buffer.from(secret, "utf8")).update(id, "utf8").digest("hex");

// ---- the note service stand-in: answers every request, remembers none of it ----

async function standInService(t) {
  const server = http.createServer((rq, rs) => { rs.writeHead(200, { "content-type": "text/html" }); rs.end("<html></html>"); });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise((resolve) => {
    if (server.closeAllConnections) server.closeAllConnections();
    server.close(() => resolve());
  }));
  return server.address().port;
}

// ---- a stub `vscode` module ----

class Disposable { constructor(fn) { this.fn = fn; } dispose() { if (this.fn) this.fn(); } }

function makeHost(folders) {
  const host = { folders, opened: [], messages: [], commands: new Map(), active: null };
  const uri = (fsPath) => {
    const p = path.normalize(fsPath);
    const slash = p.split(path.sep).join("/");
    return { scheme: "file", authority: "", path: slash, query: "", fragment: "", fsPath: p, toString: () => `file:///${encodeURI(slash)}` };
  };
  host.uri = uri;
  const loose = (obj) => new Proxy(obj, {
    get(target, prop) {
      if (prop in target || typeof prop === "symbol" || prop === "then") return target[prop];
      return () => loose({ dispose() {} });
    },
  });
  const message = (kind) => async (text) => { host.messages.push({ kind, text: String(text) }); return undefined; };
  const folderOf = (fsPath) => folders.find((d) => !path.relative(d, fsPath).startsWith(".."));
  host.api = loose({
    Uri: {
      file: uri,
      joinPath: (base, ...segs) => uri(path.join(base.fsPath, ...segs)),
      parse: (s) => ({ scheme: String(s).split(":")[0], path: String(s), fsPath: String(s), toString: () => String(s) }),
    },
    Disposable,
    EventEmitter: class { constructor() { this.fns = []; this.event = (fn) => { this.fns.push(fn); return new Disposable(); }; } fire(v) { this.fns.forEach((f) => f(v)); } dispose() {} },
    RelativePattern: class { constructor(base, pattern) { this.base = typeof base === "string" ? base : (base.uri || base).fsPath; this.pattern = pattern; } },
    ViewColumn: { Active: -1, Beside: -2, One: 1, Two: 2, Three: 3 },
    workspace: loose({
      get workspaceFolders() { return folders.length ? folders.map((f, index) => ({ uri: uri(f), name: path.basename(f), index })) : undefined; },
      get textDocuments() { return []; },
      getWorkspaceFolder: (u) => { const f = folderOf(u.fsPath); return f ? { uri: uri(f), name: path.basename(f), index: folders.indexOf(f) } : undefined; },
      asRelativePath: (p) => path.relative(folderOf(typeof p === "string" ? p : p.fsPath) || folders[0] || "", typeof p === "string" ? p : p.fsPath).split(path.sep).join("/"),
      getConfiguration: () => ({ get: (k, d) => d, has: () => false, update: async () => {} }),
      openTextDocument: async (arg) => ({ uri: uri(typeof arg === "string" ? arg : arg.fsPath), getText: () => "", lineCount: 1 }),
      fs: {
        readFile: async (u) => fs.promises.readFile(u.fsPath),
        writeFile: async (u, bytes) => fs.promises.writeFile(u.fsPath, bytes),
        stat: async (u) => { const s = await fs.promises.stat(u.fsPath); return { type: s.isDirectory() ? 2 : 1, size: s.size, ctime: s.ctimeMs, mtime: s.mtimeMs }; },
        readDirectory: async (u) => (await fs.promises.readdir(u.fsPath, { withFileTypes: true })).map((d) => [d.name, d.isDirectory() ? 2 : 1]),
        createDirectory: async (u) => { await fs.promises.mkdir(u.fsPath, { recursive: true }); },
        delete: async (u) => { await fs.promises.rm(u.fsPath, { recursive: true, force: true }); },
      },
    }),
    window: loose({
      get activeTextEditor() { return host.active || undefined; },
      get visibleTextEditors() { return host.active ? [host.active] : []; },
      get state() { return { focused: true, active: true }; },
      showInformationMessage: message("info"),
      showWarningMessage: message("warning"),
      showErrorMessage: message("error"),
      createOutputChannel: () => ({ appendLine() {}, append() {}, show() {}, clear() {}, dispose() {} }),
    }),
    commands: loose({
      registerCommand: (id, fn) => { host.commands.set(id, fn); return new Disposable(() => host.commands.delete(id)); },
      getCommands: async () => [...host.commands.keys()],
      executeCommand: async (id, ...args) => {
        if (host.commands.has(id)) return host.commands.get(id)(...args);
        if (id === "vscode.open" && args[0] && /^https?:/.test(String(args[0]))) host.opened.push(String(args[0]));
        return undefined;
      },
    }),
    env: loose({
      appName: "Visual Studio Code",
      uriScheme: "vscode",
      language: "en",
      openExternal: async (target) => { host.opened.push(String(target)); return true; },
    }),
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

const PACKAGE = JSON.parse(fs.readFileSync(path.join(EXT_DIR, "package.json"), "utf8"));
const OPEN_PAGE = /open review page/i;
const contributedOpenPage = () => (PACKAGE.contributes.commands || []).filter((c) => OPEN_PAGE.test(c.title));

// ---- a window on temporary project folders with the extension activated ----

const ID_A = "20261218T101500-a1b2c3";
const ID_B = "20261218T101600-d4e5f6";
const ID_C = "20261218T101700-0f9e8d";
const SECRET = "vscode-secret-Zk7-pq41-unrelated-to-any-default";

class Env {
  constructor(t, root, dirs, host, ext) {
    this.root = root;
    this.dirs = dirs;
    this.host = host;
    this.ext = ext;
    t.after(async () => {
      try {
        if (ext.deactivate) await ext.deactivate();
        for (const d of host.context.subscriptions) if (d && typeof d.dispose === "function") { try { d.dispose(); } catch (e) { /* released with the window */ } }
      } finally {
        try { fs.rmSync(root, { recursive: true, force: true, maxRetries: 5 }); } catch (e) { /* the folder is temporary */ }
      }
    });
  }
  abs(rel, folder = this.dirs[0]) { return path.join(folder, ...rel.split("/")); }
  reviewDir(folder = this.dirs[0]) { return path.join(folder, ".compass", "tmp", "review"); }
  put(rel, text, folder = this.dirs[0]) {
    const file = this.abs(rel, folder);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
  }
  serve(port, secret = SECRET, folder = this.dirs[0]) {
    this.put(".compass/tmp/review/serve.json", JSON.stringify({ port, pid: process.pid, secret }), folder);
  }
  request(id, files, extra = {}, folder = this.dirs[0]) {
    this.put(`.compass/tmp/review/${id}.request.json`, JSON.stringify({
      id, surface: "web", file: files[0], files: files.map((file) => ({ file, why: null })),
      title: "Approve the quokka plan", return: true, commit: "abc1234", session: "s", project: "orchard", ...extra,
    }), folder);
  }
  show(rel, folder = this.dirs[0]) {
    const fsPath = this.abs(rel, folder);
    this.put(rel, "x\n", folder);
    this.host.active = { document: { uri: this.host.uri(fsPath), fileName: fsPath, languageId: "markdown", getText: () => "x\n" }, viewColumn: 1 };
  }
  commandId() {
    const [contributed] = contributedOpenPage();
    assert.ok(contributed, "package.json contributes no command titled Open review page");
    return contributed.command;
  }
  async run() {
    const id = this.commandId();
    const fn = this.host.commands.get(id);
    assert.equal(typeof fn, "function", `the extension registered no command ${id}`);
    await fn();
    await sleep(30);
  }
  barOf(port, id, secret = SECRET) { return `http://127.0.0.1:${port}/r/${id}/${tokenFor(secret, id)}`; }
}

async function begin(t, { folders = ["orchard"] } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "compass-open-page-"));
  const dirs = folders.map((name) => path.join(root, name));
  for (const dir of dirs) fs.mkdirSync(dir, { recursive: true });
  const host = makeHost(dirs);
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
  const env = new Env(t, root, dirs, host, ext);
  return env;
}

async function activated(env) {
  await env.ext.activate(env.host.context);
  await sleep(50);
}

const sameAddress = (a, b) => new URL(a).href === new URL(b).href;

// ---- the command is contributed and registered ----

// Adversarial where: the command is registered in code but never contributed (so
// the palette cannot list it), contributed under a title that misses "Open
// review page", or contributed with an id the activation never registers.
test("package.json contributes one Open review page command and activation registers its id", async (t) => {
  const contributed = contributedOpenPage();
  assert.equal(contributed.length, 1, "one command titled Open review page");
  assert.equal(typeof contributed[0].command, "string");
  assert.ok(contributed[0].command.trim());
  const env = await begin(t);
  await activated(env);
  assert.ok(env.host.commands.has(contributed[0].command), `activation registers ${contributed[0].command}`);
});

// ---- the command opens the review of the document shown ----

// Adversarial where: the opened address is built from the wrong review (the first
// request found, not the one listing the document), from a token not keyed by the
// secret or bound to another review id, from the wrong port, or a listing that
// matches only the first file, only the surface "vscode", or stops at a request
// file it cannot parse.
test("with one open review listing the document, the command opens that review's bar address and nothing else", async (t) => {
  const rows = [
    {
      name: "one review of the document",
      setup: (env, port) => { env.show(".compass/specs/a.md"); env.request(ID_A, [".compass/specs/a.md"]); env.serve(port); },
      expect: ID_A,
    },
    {
      name: "the document is the third of the listed files",
      setup: (env, port) => { env.show(".compass/plans/c.md"); env.request(ID_A, [".compass/specs/a.md", ".compass/plans/b.md", ".compass/plans/c.md"]); env.serve(port); },
      expect: ID_A,
    },
    {
      name: "the review was asked for by this window",
      setup: (env, port) => { env.show(".compass/specs/a.md"); env.request(ID_A, [".compass/specs/a.md"], { surface: "vscode" }); env.serve(port); },
      expect: ID_A,
    },
    {
      name: "two open reviews, only the later one lists the document",
      setup: (env, port) => {
        env.show(".compass/specs/a.md");
        env.request(ID_A, [".compass/specs/other.md"]);
        env.request(ID_B, [".compass/specs/a.md"]);
        env.serve(port);
      },
      expect: ID_B,
    },
    {
      name: "a request that is not JSON and one with a numeric file sit beside the good one",
      setup: (env, port) => {
        env.show(".compass/specs/a.md");
        env.put(`.compass/tmp/review/${ID_A}.request.json`, "{not json");
        env.put(`.compass/tmp/review/${ID_B}.request.json`, JSON.stringify({ id: ID_B, file: 1, files: 7 }));
        env.request(ID_C, [".compass/specs/a.md"]);
        env.serve(port);
      },
      expect: ID_C,
    },
    {
      name: "a closed review of the document sits beside an open one",
      setup: (env, port) => {
        env.show(".compass/specs/a.md");
        env.request(ID_A, [".compass/specs/a.md"]);
        env.put(`.compass/tmp/review/${ID_A}.closed`, "");
        env.request(ID_B, [".compass/specs/a.md"]);
        env.serve(port);
      },
      expect: ID_B,
    },
  ];
  for (const row of rows) {
    await t.test(row.name, async (sub) => {
      const port = await standInService(sub);
      const env = await begin(sub);
      row.setup(env, port);
      await activated(env);
      await env.run();
      assert.equal(env.host.opened.length, 1, `opened: ${JSON.stringify(env.host.opened)}`);
      assert.ok(sameAddress(env.host.opened[0], env.barOf(port, row.expect)), `opened ${env.host.opened[0]}`);
    });
  }
  await t.test("a review in the second workspace folder opens with that folder's service", async (sub) => {
    const port = await standInService(sub);
    const env = await begin(sub, { folders: ["orchard", "harbor"] });
    const harbor = env.dirs[1];
    env.show(".compass/specs/a.md", harbor);
    env.request(ID_B, [".compass/specs/a.md"], {}, harbor);
    env.serve(port, "harbor-secret-Qm3-88-unlike-the-first", harbor);
    await activated(env);
    await env.run();
    assert.equal(env.host.opened.length, 1, `opened: ${JSON.stringify(env.host.opened)}`);
    assert.ok(sameAddress(env.host.opened[0], env.barOf(port, ID_B, "harbor-secret-Qm3-88-unlike-the-first")), `opened ${env.host.opened[0]}`);
  });
});

// ---- no open review of the document ----

// Adversarial where: a review of another document is opened because the listing
// is matched by file name, suffix or prefix; a closed review, a missing or
// unreadable service record, or an editor with no document opens a page or
// throws instead of saying so in one line; the command shows a multi-line or
// empty message, shows two, or opens a blank address.
test("with no open review of the document, the command shows one single-line message and opens nothing", async (t) => {
  const rows = [
    { name: "no review at all", setup: (env, port) => { env.show(".compass/specs/a.md"); env.serve(port); } },
    {
      name: "a review lists only another document",
      setup: (env, port) => { env.show(".compass/specs/a.md"); env.request(ID_A, [".compass/specs/b.md"]); env.serve(port); },
    },
    {
      name: "reviews list the same name in another folder, a longer name, and the path as a suffix",
      setup: (env, port) => {
        env.show(".compass/specs/a.md");
        env.request(ID_A, [".compass/plans/a.md", ".compass/specs/a.md.bak", ".compass/specs/aa.md", "xx/.compass/specs/a.md"]);
        env.serve(port);
      },
    },
    {
      name: "the only review of the document is closed",
      setup: (env, port) => {
        env.show(".compass/specs/a.md");
        env.request(ID_A, [".compass/specs/a.md"]);
        env.put(`.compass/tmp/review/${ID_A}.closed`, "");
        env.serve(port);
      },
    },
    {
      name: "a review lists the document and no service record exists",
      setup: (env) => { env.show(".compass/specs/a.md"); env.request(ID_A, [".compass/specs/a.md"]); },
    },
    {
      name: "a review lists the document and the service record is not JSON",
      setup: (env) => {
        env.show(".compass/specs/a.md");
        env.request(ID_A, [".compass/specs/a.md"]);
        env.put(".compass/tmp/review/serve.json", "{port: ");
      },
    },
    {
      name: "a review lists the document and the service record has no secret",
      setup: (env, port) => {
        env.show(".compass/specs/a.md");
        env.request(ID_A, [".compass/specs/a.md"]);
        env.put(".compass/tmp/review/serve.json", JSON.stringify({ port, pid: process.pid }));
      },
    },
    {
      name: "no editor is active",
      setup: (env, port) => { env.request(ID_A, [".compass/specs/a.md"]); env.serve(port); env.host.active = null; },
    },
  ];
  for (const row of rows) {
    await t.test(row.name, async (sub) => {
      const port = await standInService(sub);
      const env = await begin(sub);
      row.setup(env, port);
      await activated(env);
      await env.run();
      assert.deepEqual(env.host.opened, [], "opened an address");
      assert.equal(env.host.messages.length, 1, `messages: ${JSON.stringify(env.host.messages)}`);
      const text = env.host.messages[0].text;
      assert.ok(text.trim().length > 0, "an empty message");
      assert.ok(!/[\r\n]/.test(text), `the message spans lines: ${JSON.stringify(text)}`);
    });
  }
});
