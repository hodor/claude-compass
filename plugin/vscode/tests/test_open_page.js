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
const path = require("node:path");
const Module = require("node:module");
const { makeTempDir } = require("../../obsidian/tests/tmp_folders.js");

const EXT_DIR = path.resolve(__dirname, "..", "compass-review");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// A leaked watcher or timer must not keep the process alive after the last test.
test.after(() => { setTimeout(() => process.exit(process.exitCode || 0), 2000).unref(); });

const tokenFor = (secret, id) => crypto.createHmac("sha256", Buffer.from(secret, "utf8")).update(id, "utf8").digest("hex");

// ---- the note service stand-in: proves it holds `secret` as the service's `/ping` does ----

const pingProof = (secret, nonce) => crypto.createHmac("sha256", Buffer.from(secret, "utf8")).update(`ping\0compass-review\0${nonce}`, "utf8").digest("hex");
const honestPing = (secret, nonce) => JSON.stringify({ service: "compass-review", proof: pingProof(secret, nonce) });

// `answer(secret, nonce)` is the body of every answer; `asked` collects the paths asked.
async function standInService(t, secret = SECRET, answer = honestPing, asked = []) {
  const server = http.createServer((rq, rs) => {
    asked.push(rq.url);
    const nonce = new URL(rq.url, "http://127.0.0.1").searchParams.get("nonce");
    rs.writeHead(200, { "content-type": "application/json" });
    rs.end(answer(secret, nonce));
  });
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
  const root = makeTempDir("compass-open-page-");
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
    const port = await standInService(sub, "harbor-secret-Qm3-88-unlike-the-first");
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

// ---- what the note service record and the request files can hold ----
//
// The rows below drive the command through the shapes the Compass writer and the
// service leave on disk: a request for one document that carries only `file`,
// request files that cannot be used, the same relative path in another workspace
// folder, a document named in another case or with Windows separators, a service
// record that names no usable port, and a record whose service has ended.

const GOLDEN_SECRET = "Zk7_q-Un0ther-secret_AbC123";
const GOLDEN_ID = "20261218T101500-a1b2c3";
// `hmac.new(secret.encode(), id.encode(), sha256).hexdigest()` of the Python service.
const GOLDEN_TOKEN = "ef96dd45a698df1ae7205fdc7533656c3391d736773db200ff6a63faa9de137b";
const WINDOWS_ONLY = { skip: process.platform !== "win32" && "paths are case-blind and use backslashes on Windows only" };

async function deadPort() {
  const server = http.createServer();
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  await new Promise((resolve) => server.close(resolve));
  return port;
}

// Runs one row: `setup(env, port)` lays out the project, `expect` is the review id
// whose bar opens, or null for one line and nothing opened.
async function runRow(sub, row) {
  const port = await standInService(sub);
  const env = await begin(sub, { folders: row.folders });
  await row.setup(env, port);
  await activated(env);
  await env.run();
  if (row.expect === null) {
    assert.deepEqual(env.host.opened, [], "opened an address");
    assert.equal(env.host.messages.length, 1, `messages: ${JSON.stringify(env.host.messages)}`);
    assert.ok(!/[\r\n]/.test(env.host.messages[0].text), `the message spans lines: ${JSON.stringify(env.host.messages[0].text)}`);
  } else {
    assert.equal(env.host.opened.length, 1, `opened: ${JSON.stringify(env.host.opened)}; messages: ${JSON.stringify(env.host.messages)}`);
    assert.ok(sameAddress(env.host.opened[0], env.barOf(port, row.expect)), `opened ${env.host.opened[0]}`);
  }
}

const rawRequest = (env, id, body) => env.put(`.compass/tmp/review/${id}.request.json`, typeof body === "string" ? body : JSON.stringify(body));

// Adversarial where: only a request's `files` list is read, so the review of one
// document, whose request carries just `file`, is never found; or a request with an
// empty or unusable `files` list loses the `file` it falls back to.
test("a request that lists the document only through its file field opens that review", async (t) => {
  const request = (extra) => (env, port) => {
    env.show(".compass/specs/a.md");
    rawRequest(env, ID_A, { id: ID_A, surface: "vscode", file: ".compass/specs/a.md", title: "T", return: true, ...extra });
    env.serve(port);
  };
  const rows = [
    { name: "no files list at all", setup: request({}) },
    { name: "an empty files list", setup: request({ files: [] }) },
    { name: "a files list of entries without a path", setup: request({ files: [null, 3, { why: "x" }] }) },
    { name: "a files list that is a string", setup: request({ files: ".compass/specs/a.md" }) },
  ];
  for (const row of rows) await t.test(row.name, (sub) => runRow(sub, { ...row, expect: ID_A }));
});

// Adversarial where: a request that cannot be used (empty, `null`, an array, a
// `files` list of junk) ends the search or throws, so the good review beside it is
// not found; or junk entries before the document's own entry hide it.
test("requests that cannot be used are passed over, even when they are newer than the good one", async (t) => {
  const junk = { empty: "", "JSON null": "null", "a JSON array": "[]", "a JSON string": '"x"', "not JSON": "{not json" };
  for (const [name, text] of Object.entries(junk)) {
    await t.test(`${name} newer than the good review`, (sub) => runRow(sub, {
      setup: (env, port) => {
        env.show(".compass/specs/a.md");
        env.request(ID_A, [".compass/specs/a.md"]);
        rawRequest(env, ID_B, text);
        rawRequest(env, ID_C, text);
        env.serve(port);
      },
      expect: ID_A,
    }));
  }
  await t.test("junk entries come before the document in the files list", (sub) => runRow(sub, {
    setup: (env, port) => {
      env.show(".compass/specs/a.md");
      rawRequest(env, ID_A, { id: ID_A, surface: "web", file: ".compass/specs/a.md", files: [null, 3, { file: null }, { file: 7 }, { file: "../a.md" }, { file: ".compass/specs/a.md", why: "" }] });
      env.serve(port);
    },
    expect: ID_A,
  }));
});

// Adversarial where: the document is matched against the wrong folder's reviews
// (the same relative path in another workspace folder), a document outside every
// folder is matched by a path that leaves the folder, or on Windows a listed path
// with backslashes or a document path in another case hides the document.
test("a review lists the document only when its path names this document in its own folder", async (t) => {
  await t.test("another workspace folder holds a review of the same relative path", (sub) => runRow(sub, {
    folders: ["orchard", "harbor"],
    setup: (env, port) => {
      env.show(".compass/specs/a.md", env.dirs[0]);
      env.put(".compass/specs/a.md", "x\n", env.dirs[1]);
      env.request(ID_B, [".compass/specs/a.md"], {}, env.dirs[1]);
      env.serve(port, SECRET, env.dirs[1]);
    },
    expect: null,
  }));
  await t.test("the document sits outside every workspace folder and a review lists a path that leaves the folder", (sub) => runRow(sub, {
    setup: (env, port) => {
      const outside = path.join(env.root, "elsewhere", "a.md");
      fs.mkdirSync(path.dirname(outside), { recursive: true });
      fs.writeFileSync(outside, "x\n");
      env.host.active = { document: { uri: env.host.uri(outside), fileName: outside, languageId: "markdown", getText: () => "x\n" }, viewColumn: 1 };
      env.request(ID_A, ["../elsewhere/a.md"]);
      env.serve(port);
    },
    expect: null,
  }));
  await t.test("the request lists the path with backslashes", WINDOWS_ONLY, (sub) => runRow(sub, {
    setup: (env, port) => { env.show(".compass/specs/a.md"); env.request(ID_A, [".compass\\specs\\a.md"]); env.serve(port); },
    expect: ID_A,
  }));
  await t.test("the document path is in another case than the listed path", WINDOWS_ONLY, (sub) => runRow(sub, {
    setup: (env, port) => {
      env.show(".compass/specs/a.md");
      const shouted = env.abs(".compass/specs/a.md").toUpperCase();
      env.host.active = { document: { uri: env.host.uri(shouted), fileName: shouted, languageId: "markdown", getText: () => "x\n" }, viewColumn: 1 };
      env.request(ID_A, [".compass/specs/a.md"]);
      env.serve(port);
    },
    expect: ID_A,
  }));
});

// Adversarial where: with two reviews listing the document the oldest opens, or a
// closed newer review hides the open older one.
test("of several reviews listing the document, the newest open one opens", async (t) => {
  await t.test("two open reviews list the document", (sub) => runRow(sub, {
    setup: (env, port) => { env.show(".compass/specs/a.md"); env.request(ID_A, [".compass/specs/a.md"]); env.request(ID_B, [".compass/specs/a.md"]); env.serve(port); },
    expect: ID_B,
  }));
  await t.test("the newest is closed", (sub) => runRow(sub, {
    setup: (env, port) => {
      env.show(".compass/specs/a.md");
      env.request(ID_A, [".compass/specs/a.md"]);
      env.request(ID_B, [".compass/specs/a.md"]);
      env.put(`.compass/tmp/review/${ID_B}.closed`, "");
      env.serve(port);
    },
    expect: ID_A,
  }));
});

// Adversarial where: a file that is not an open request counts as one (the temporary
// file of a request being written, an answer file) or a project with no review
// folder throws instead of saying so.
test("files in the review folder that are not requests, and a project with no review folder, count as no review", async (t) => {
  const rows = [
    { name: "no review folder at all", setup: (env) => { env.show(".compass/specs/a.md"); } },
    {
      name: "the temporary file of a request being written",
      setup: (env, port) => { env.show(".compass/specs/a.md"); env.put(`.compass/tmp/review/${ID_A}.request.json.4242.tmp`, JSON.stringify({ id: ID_A, file: ".compass/specs/a.md" })); env.serve(port); },
    },
    {
      name: "an answer file that lists the document",
      setup: (env, port) => { env.show(".compass/specs/a.md"); env.put(`.compass/tmp/review/${ID_A}.verdict.json`, JSON.stringify({ id: ID_A, file: ".compass/specs/a.md", files: [{ file: ".compass/specs/a.md" }] })); env.serve(port); },
    },
  ];
  for (const row of rows) await t.test(row.name, (sub) => runRow(sub, { ...row, expect: null }));
});

// Adversarial where: a service record whose port or secret is out of range or of the
// wrong type still builds an address (port 0, 65536, a fractional or string port, an
// empty or numeric secret), or a record that is not an object throws.
test("a service record without a usable port and secret opens nothing and says so in one line", async (t) => {
  const rows = {
    "port 0": { port: 0, pid: 1, secret: SECRET },
    "port 65536": { port: 65536, pid: 1, secret: SECRET },
    "a negative port": { port: -4, pid: 1, secret: SECRET },
    "a fractional port": { port: 8080.5, pid: 1, secret: SECRET },
    "a string port": { port: "8080", pid: 1, secret: SECRET },
    "an empty secret": { port: 8080, pid: 1, secret: "" },
    "a numeric secret": { port: 8080, pid: 1, secret: 12345 },
    "JSON null": null,
    "a JSON array": [],
  };
  for (const [name, record] of Object.entries(rows)) {
    await t.test(name, (sub) => runRow(sub, {
      setup: (env) => { env.show(".compass/specs/a.md"); env.request(ID_A, [".compass/specs/a.md"]); env.put(".compass/tmp/review/serve.json", JSON.stringify(record)); },
      expect: null,
    }));
  }
});

// Adversarial where: `serve.json` is left behind when the service ends, and the
// command opens an address nothing answers on instead of saying the service is not
// running.
test("a service record whose service has ended opens nothing and says so in one line", async (t) => {
  const port = await deadPort();
  const env = await begin(t);
  env.show(".compass/specs/a.md");
  env.request(ID_A, [".compass/specs/a.md"]);
  env.serve(port);
  await activated(env);
  await env.run();
  await sleep(300);
  assert.deepEqual(env.host.opened, [], "opened an address nothing answers on");
  assert.equal(env.host.messages.length, 1, `messages: ${JSON.stringify(env.host.messages)}`);
});

// Adversarial where: the token is not the lowercase hex HMAC-SHA256 the Python
// service computes (another digest, upper case, a key or message in another
// encoding, the two swapped).
test("the opened token equals the one the Python service computes", async (t) => {
  const port = await standInService(t, GOLDEN_SECRET);
  const env = await begin(t);
  env.show(".compass/specs/a.md");
  env.request(GOLDEN_ID, [".compass/specs/a.md"]);
  env.serve(port, GOLDEN_SECRET);
  await activated(env);
  await env.run();
  assert.deepEqual(env.host.opened.map((u) => new URL(u).href), [`http://127.0.0.1:${port}/r/${GOLDEN_ID}/${GOLDEN_TOKEN}`]);
});

// Adversarial where: a path is read against the project folder whatever surface
// the request names, so a page review, whose `file` is relative to `.compass`
// (`root / ".compass" / file`), is never found; or the same reading takes a
// project-root document for the `.compass` document of that name.
test("a request's file is read against the root of the surface it names", async (t) => {
  await t.test("a web request lists the document relative to .compass", (sub) => runRow(sub, {
    setup: (env, port) => { env.show(".compass/specs/a.md"); rawRequest(env, ID_A, { id: ID_A, surface: "web", file: "specs/a.md", files: [{ file: "specs/a.md", why: null }] }); env.serve(port); },
    expect: ID_A,
  }));
  await t.test("a web request for specs/a.md does not list the project-root specs/a.md", (sub) => runRow(sub, {
    setup: (env, port) => { env.show("specs/a.md"); rawRequest(env, ID_A, { id: ID_A, surface: "web", file: "specs/a.md", files: [{ file: "specs/a.md", why: null }] }); env.serve(port); },
    expect: null,
  }));
  await t.test("a vscode request for specs/a.md does not list .compass/specs/a.md", (sub) => runRow(sub, {
    setup: (env, port) => { env.show(".compass/specs/a.md"); rawRequest(env, ID_A, { id: ID_A, surface: "vscode", file: "specs/a.md", files: [{ file: "specs/a.md", why: null }] }); env.serve(port); },
    expect: null,
  }));
});

// Adversarial where: any answer on the port counts as the service, so a program
// that took the port is handed the review's token in the address the browser opens:
// a page, a proof recorded from an earlier question, a proof under another secret,
// the right proof under another name, a body that is no object, or one without end.
test("a program on the port that does not prove it holds the secret is handed no address", async (t) => {
  const recorded = pingProof(SECRET, "0".repeat(64));
  const ping = (body) => () => JSON.stringify(body);
  const rows = {
    "a page": () => "<html></html>",
    "an empty answer": () => "",
    "JSON null": () => "null",
    "the service name with no proof": ping({ service: "compass-review" }),
    "a recorded proof": ping({ service: "compass-review", proof: recorded }),
    "a proof under another secret": (secret, nonce) => honestPing("some-other-secret-of-the-same-length-000000", nonce),
    "a proof that is a list": (secret, nonce) => JSON.stringify({ service: "compass-review", proof: [pingProof(secret, nonce)] }),
    "a proof cut short": (secret, nonce) => JSON.stringify({ service: "compass-review", proof: pingProof(secret, nonce).slice(0, 63) }),
    "the proof under another service's name": (secret, nonce) => JSON.stringify({ service: "other", proof: pingProof(secret, nonce) }),
    "the proof after a megabyte": (secret, nonce) => " ".repeat(1 << 20) + honestPing(secret, nonce),
  };
  for (const [name, answer] of Object.entries(rows)) {
    await t.test(name, async (sub) => {
      const port = await standInService(sub, SECRET, answer);
      const env = await begin(sub);
      env.show(".compass/specs/a.md");
      env.request(ID_A, [".compass/specs/a.md"]);
      env.serve(port);
      await activated(env);
      await env.run();
      await sleep(200);
      assert.deepEqual(env.host.opened, [], "opened an address");
      assert.equal(env.host.messages.length, 1, `messages: ${JSON.stringify(env.host.messages)}`);
    });
  }
});

// Adversarial where: the nonce is fixed, so one recorded proof answers every later question, or the secret travels in the question.
test("each question carries a nonce of its own and never the secret", async (t) => {
  const asked = [];
  const port = await standInService(t, SECRET, honestPing, asked);
  const env = await begin(t);
  env.show(".compass/specs/a.md");
  env.request(ID_A, [".compass/specs/a.md"]);
  env.serve(port);
  await activated(env);
  await env.run();
  await env.run();
  await sleep(100);
  assert.equal(env.host.opened.length, 2, `opened: ${JSON.stringify(env.host.opened)}`);
  assert.equal(asked.length, 2);
  assert.notEqual(asked[0], asked[1]);
  for (const path of asked) {
    assert.match(path, /^\/ping\?nonce=[A-Za-z0-9]{16,128}$/);
    assert.ok(!path.includes(SECRET));
  }
});
