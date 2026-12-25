// Tests for the Compass Review plugin, run with `node --test`. The `obsidian`
// and `electron` modules and the DOM helpers Obsidian adds are stubbed, so
// the plugin's request, panel, bar, verdict, rename and step-aside paths run
// without Obsidian.

const test = require("node:test");
const assert = require("node:assert/strict");
const Module = require("node:module");
const path = require("node:path");
const fs = require("node:fs");

// ---- page frame stand-ins ----
// An `iframe` element has a `contentWindow` whose `postMessage` records what the
// plugin sends to the page; `pageState.posts` holds every such message in order
// and `pageState.onPost` sees each as it is posted. The host window collects
// `message` listeners in `pageState.listeners`, so a test delivers a message as
// the frame, or as any other source, would.
const pageState = { listeners: { message: [] }, posts: [], onPost: null, store: null };
function makeFrameWindow(frame) {
  return {
    frame,
    posted: [],
    postMessage(message, target) {
      const entry = { message, target, order: pageState.posts.length, store: null };
      if (pageState.onPost) pageState.onPost(entry);
      this.posted.push(entry);
      pageState.posts.push(entry);
    },
  };
}
globalThis.addEventListener = (type, fn) => { (pageState.listeners[type] = pageState.listeners[type] || []).push(fn); };
globalThis.removeEventListener = (type, fn) => {
  const list = pageState.listeners[type] || [];
  const at = list.indexOf(fn);
  if (at >= 0) list.splice(at, 1);
};
globalThis.activeWindow = globalThis;

// ---- minimal DOM: just what the plugin touches ----
// A selector is an optional tag followed by any number of `.class` parts.
function matches(el, sel) {
  const m = /^([a-z0-9]*)((?:\.[\w-]+)*)$/i.exec(sel);
  if (!m) return false;
  const have = el.cls.split(" ");
  return (!m[1] || el.tag === m[1]) && m[2].split(".").filter(Boolean).every((c) => have.includes(c));
}
class El {
  constructor(tag, opts = {}) {
    this.tag = tag;
    this.cls = opts.cls || "";
    this.text = opts.text || "";
    this.type = opts.type;
    this.placeholder = opts.placeholder;
    this.href = opts.href;
    this.value = opts.value !== undefined ? opts.value : "";
    this.dataset = {};
    this.style = {};
    this.attrs = { ...(opts.attr || {}) };
    this.children = [];
    this.parent = null;
    this.onclick = null;
    this.handlers = {};
    if (tag === "iframe") this.contentWindow = makeFrameWindow(this);
  }
  addEventListener(type, fn) { (this.handlers[type] = this.handlers[type] || []).push(fn); }
  createEl(tag, opts) { const e = new El(tag, opts); e.parent = this; this.children.push(e); return e; }
  createDiv(opts) { return this.createEl("div", opts); }
  createSpan(opts) { return this.createEl("span", opts); }
  // An element already in the tree is moved, and a moved or removed element
  // that holds focus loses it, as in a browser.
  insertBefore(el, ref) {
    if (el.parent) { blurWithin(el); el.parent.children = el.parent.children.filter((c) => c !== el); }
    el.parent = this;
    const i = ref ? this.children.indexOf(ref) : -1;
    if (i < 0) this.children.push(el); else this.children.splice(i, 0, el);
  }
  empty() { this.children.forEach((c) => { blurWithin(c); c.parent = null; }); this.children = []; }
  contains(el) { for (let n = el; n; n = n.parent) if (n === this) return true; return false; }
  // Focus is held by one element at a time; a text field keeps a caret or selection.
  focus() { document.activeElement = this; }
  setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
  // Setting the text of an element replaces everything in it, an icon included.
  setText(t) { this.text = t; this.children.forEach((c) => { c.parent = null; }); this.children = []; }
  appendText(t) { this.text += t; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  createSvg(tag, opts) { return this.createEl(tag, opts); }
  toggleClass(c, on) { if (on) { if (!this.cls.split(" ").includes(c)) this.addClass(c); } else this.removeClass(c); }
  closest(sel) { for (let n = this; n; n = n.parent) if (matches(n, sel)) return n; return null; }
  addClass(c) { this.cls = this.cls ? `${this.cls} ${c}` : c; }
  removeClass(c) { this.cls = this.cls.split(" ").filter((x) => x && x !== c).join(" "); }
  remove() { blurWithin(this); if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null; }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
  querySelector(sel) { return this.all().slice(1).find((e) => matches(e, sel)) || null; }
  querySelectorAll(sel) { return this.all().slice(1).filter((e) => matches(e, sel)); }
}
// Focus leaves an element taken out of the tree.
function blurWithin(el) {
  if (document.activeElement && el.contains(document.activeElement)) document.activeElement = null;
}
global.createDiv = (opts) => new El("div", opts);
global.document = new El("document");
document.activeElement = null;
global.window = globalThis;

// ---- obsidian and electron stubs ----
const notices = [];
const noticeDetails = [];
// `hasFocus` is what the window reports before anything raises it; raising it
// (`focus()`) gives it focus, as Electron does.
const win = { minimized: 0, focused: 0, hasFocus: false, onTop: [], restore() {}, isMinimized: () => false,
  isFocused() { return this.hasFocus; },
  setAlwaysOnTop(v) { this.onTop.push(v); }, show() {}, focus() { this.focused++; this.hasFocus = true; }, minimize() { this.minimized++; } };
const PLUGIN_ID = "compass-review";
const PLUGIN_DIR = `.obsidian/plugins/${PLUGIN_ID}`;
const MANIFEST_PATH = `${PLUGIN_DIR}/manifest.json`;
class Plugin {
  // Obsidian hands a plugin its manifest: `id`, the `version` it was loaded at and the vault-relative `dir`.
  constructor(app, manifest) {
    this.app = app;
    this.manifest = manifest || { id: PLUGIN_ID, version: "0.0.0-test", dir: PLUGIN_DIR };
    this.intervals = [];
  }
  registerEvent() {}
  // The timer is cleared at once so the test process can exit; the id is kept for assertions.
  registerInterval(id) { this.intervals.push(id); clearInterval(id); return id; }
  registerObsidianProtocolHandler(name, fn) { this.handler = fn; }
  registerView(type, factory) { this.app.viewFactories[type] = factory; }
  addCommand() {}
  // Each ribbon button asked for is kept with the icon id it names.
  addRibbonIcon(icon, title) { (this.ribbons = this.ribbons || []).push({ icon, title }); return new El("div"); }
}
// A DOM event the plugin asks Obsidian to register is added to its target.
Plugin.prototype.registerDomEvent = function (target, type, fn) { target.addEventListener(type, fn); };
// Obsidian's icon registry. `addIcon(id, svg)` stores the body of a 100 by 100
// icon; `setIcon(el, id)` empties the element, as Obsidian does, and draws the
// icon in it, leaving the id on the element for a test to read.
const iconState = { added: [], set: [] };
function addIcon(id, svg) { iconState.added.push({ id, svg }); }
function setIcon(el, id) {
  const before = { text: el.text, children: el.children.length };
  el.empty();
  el.text = "";
  el.iconId = id;
  el.createSvg("svg", { cls: "svg-icon" });
  iconState.set.push({ el, id, before });
}
// A view in a sidebar leaf: containerEl.children[0] is the header, children[1] the content.
class ItemView {
  constructor(leaf) {
    this.leaf = leaf;
    this.app = leaf.app;
    this.containerEl = new El("view-container");
    this.containerEl.createEl("div", { cls: "view-header" });
    this.contentEl = this.containerEl.createEl("div", { cls: "view-content" });
  }
  getViewType() { return ""; }
  getDisplayText() { return ""; }
  async onOpen() {}
  async onClose() {}
}
class MarkdownView { constructor(file) { this.file = file; this.saved = 0; this.containerEl = new El("view"); this.containerEl.createEl("div", { cls: "view-content" }); } async save() { this.saved++; } }
// Obsidian's own Mermaid: `loadMermaid()` resolves to an object whose `render(id, source)`
// resolves to { svg }. The svg the stub returns carries the source it drew, so a
// test reads what each chart element holds. A test sets `loadError`,
// `renderError` or `renderGate` (a promise render waits on) to steer it.
const mermaidState = { calls: [], loadError: null, renderError: null, renderGate: null };
const mermaidStub = {
  async render(id, source) {
    mermaidState.calls.push({ id, source });
    if (mermaidState.renderGate) await mermaidState.renderGate;
    if (mermaidState.renderError) throw mermaidState.renderError;
    return { svg: `<svg data-source="${encodeURIComponent(source)}"></svg>` };
  },
};
async function loadMermaid() {
  if (mermaidState.loadError) throw mermaidState.loadError;
  return mermaidStub;
}
const stubs = {
  obsidian: { Plugin, ItemView, MarkdownView, loadMermaid, addIcon, setIcon, Notice: class { constructor(m, duration) { notices.push(m); noticeDetails.push({ message: m, duration }); } } },
  electron: { remote: { getCurrentWindow: () => win, app: { hide() { win.minimized++; } } } },
};
const origResolve = Module._resolveFilename;
Module._resolveFilename = function (req, ...rest) { return stubs[req] ? req : origResolve.call(this, req, ...rest); };
for (const [name, exp] of Object.entries(stubs)) require.cache[name] = { id: name, filename: name, loaded: true, exports: exp };

const CompassReview = require(path.join(__dirname, "..", "compass-review", "main.js"));

// The plugin manifests Obsidian holds after reading the plugin folder: none
// when manifest.json is absent or cannot be parsed.
function manifestsIn(store) {
  try {
    const manifest = JSON.parse(store.get(MANIFEST_PATH));
    return manifest && typeof manifest === "object" ? { [PLUGIN_ID]: manifest } : {};
  } catch (e) {
    return {};
  }
}

// ---- a fake app over an in-memory vault ----
// Opening a file in a leaf makes it the active file and fires the workspace's
// `file-open` and `layout-change` events, as Obsidian does.
function makeApp(files) {
  const store = new Map(Object.entries(files));
  const leaves = [];
  const fileLeaves = [];
  const panelLeaves = [];
  const revealed = [];
  // Vault events by name; `modify` is the file-changed event, which the plugin
  // does not subscribe to, so firing it reaches no handler.
  const listeners = { async modify() {} };
  const wsListeners = {};
  const fire = (name, ...args) => { if (wsListeners[name]) wsListeners[name](...args); };
  // Several handlers for one event run in registration order behind one entry,
  // so a second subscriber never replaces the first.
  const chain = (map, name, fn) => {
    const prev = map[name];
    if (!prev) { map[name] = fn; return; }
    map[name] = (...args) => {
      const a = prev(...args);
      const b = fn(...args);
      return (a && a.then) || (b && b.then) ? Promise.all([a, b]) : (b || a);
    };
  };
  // Every file opened in a leaf, with the state it was opened with (a line, for
  // an eState of { line }).
  const opened = [];
  const app = {
    store,
    active: null,
    viewFactories: {},
    // Obsidian's plugin manager. `manifests` holds the manifest of each plugin as
    // Obsidian read it at start-up; only `loadManifests()` reads the plugin
    // folder again. Disabling unloads the running instance; enabling loads a new
    // one from the plugin folder's main.js at the version `manifests` holds, as
    // Obsidian does, and runs its layout-ready work. A test replaces a method to
    // model a reload that does nothing or fails, or deletes `loadManifests` to
    // model an Obsidian without it.
    plugins: {
      calls: [],
      enabledPlugins: new Set([PLUGIN_ID]),
      instance: null,
      manifests: manifestsIn(store),
      async loadManifests() {
        app.plugins.calls.push(["loadManifests"]);
        app.plugins.manifests = manifestsIn(store);
      },
      async disablePlugin(id) {
        app.plugins.calls.push(["disable", id]);
        app.plugins.enabledPlugins.delete(id);
        const old = app.plugins.instance;
        if (old && typeof old.onunload === "function") { try { await old.onunload(); } catch (e) { /* the stub models no teardown */ } }
      },
      async enablePlugin(id) {
        app.plugins.calls.push(["enable", id]);
        const manifest = app.plugins.manifests[id];
        const next = new CompassReview(app, { id, version: manifest.version, dir: PLUGIN_DIR });
        app.plugins.instance = next;
        await next.onload();
        app.plugins.enabledPlugins.add(id);
        if (app.workspace.ready) await app.workspace.ready();
      },
    },
    vault: {
      configDir: ".obsidian",
      adapter: {
        async read(p) { if (!store.has(p)) throw new Error(`ENOENT ${p}`); return store.get(p); },
        async write(p, d) { store.set(p, d); },
        async remove(p) { store.delete(p); },
        async exists(p) { return store.has(p) || [...store.keys()].some((k) => k.startsWith(p + "/")); },
        async list(dir) { return { files: [...store.keys()].filter((k) => path.posix.dirname(k) === dir), folders: [] }; },
      },
      getAbstractFileByPath(p) { return store.has(p) ? { path: p, basename: path.posix.basename(p, ".md"), extension: "md" } : null; },
      on(name, fn) { chain(listeners, name, fn); },
    },
    workspace: {
      iterateAllLeaves(fn) { for (const leaf of [...leaves, ...fileLeaves, ...panelLeaves]) fn(leaf); },
      getLeavesOfType: (type) => (type === "markdown" ? leaves : panelLeaves.filter((l) => l.view && l.view.getViewType() === type)),
      getLeaf() {
        const leaf = { view: new MarkdownView(null), async openFile(f, state) { this.view.file = f; app.active = f; opened.push({ path: f.path, state }); fire("file-open", f); fire("layout-change"); } };
        leaves.push(leaf);
        return leaf;
      },
      getRightLeaf() {
        const leaf = {
          app, view: null,
          async setViewState(state) {
            const factory = app.viewFactories[state.type];
            if (!factory) throw new Error(`no view registered for ${state.type}`);
            this.view = factory(this);
            await this.view.onOpen();
          },
        };
        panelLeaves.push(leaf);
        return leaf;
      },
      async revealLeaf(leaf) { revealed.push(leaf); },
      async openLinkText(link, _source, _newLeaf, state) {
        const f = app.vault.getAbstractFileByPath(link);
        if (!f) return;
        await this.getLeaf(false).openFile(f, state);
      },
      getActiveFile: () => app.active,
      setActiveLeaf(leaf) { if (leaf.view && leaf.view.file) app.active = leaf.view.file; },
      on(name, fn) { chain(wsListeners, name, fn); },
      onLayoutReady(fn) { this.ready = fn; },
    },
    // The `title` property of a file, as Obsidian's metadata cache reports it.
    metadataCache: {
      getFileCache(f) {
        const m = /^---\ntitle: "?([^"\n]*)"?\n---/.exec(store.get(f.path) || "");
        return m ? { frontmatter: { title: m[1] } } : {};
      },
    },
    listeners,
    wsListeners,
    opened,
    leaves,
    fileLeaves,
    panelLeaves,
    revealed,
  };
  return app;
}

async function loaded(files) {
  const app = makeApp(files);
  const plugin = new CompassReview(app);
  await plugin.onload();
  return { app, plugin };
}

const req = (id, file, extra = {}) => JSON.stringify({ id, file, title: "T", return: true, ...extra });
// The one-line bar on a reviewed document, and the review panel's cards.
const bar = (app) => app.leaves.map((l) => l.view.containerEl.querySelector(".compass-review-bar")).find(Boolean);
const button = (root, text) => root.all().find((c) => c.tag === "button" && c.text === text);

test.beforeEach(() => { notices.length = 0; noticeDetails.length = 0; win.minimized = 0; win.focused = 0; win.hasFocus = false; win.onTop = []; });

const sleep = () => new Promise((r) => setImmediate(r));
const mdFile = (p) => ({ path: p, basename: path.posix.basename(p, ".md"), extension: "md" });
const barIn = (leaf) => leaf.view.containerEl.querySelector(".compass-review-bar");
const barText = (b) => b.all().map((e) => e.text).join(" ");

// Puts a markdown file in view in a leaf, as navigating to it does.
function show(app, leaf, p) {
  const f = mdFile(p);
  leaf.view.file = f;
  app.active = f;
  if (app.wsListeners["file-open"]) app.wsListeners["file-open"](f);
  if (app.wsListeners["layout-change"]) app.wsListeners["layout-change"]();
}

const viewOfType = (app, type) => (app.panelLeaves.find((l) => l.view && l.view.getViewType() === type) || {}).view || null;
const panelView = (app) => viewOfType(app, "compass-review-panel");
const panelEl = (app) => { const v = panelView(app); return v ? v.containerEl.children[1] : null; };
const cards = (app) => { const p = panelEl(app); return p ? p.querySelectorAll(".compass-review-card") : []; };
const cardIds = (app) => cards(app).map((c) => c.dataset.id);
const cardFor = (app, id) => cards(app).find((c) => c.dataset.id === id);
const cardBtn = (app, id, text) => button(cardFor(app, id), text);
const thisFileIn = (card) => card.querySelector(".compass-review-this-file");
const fileNoteIn = (card) => { const block = thisFileIn(card); return block && block.all().find((e) => e.tag === "textarea"); };
// The note field of a one-file card; in a several-file card, the field in the
// row the walk is on.
const rowNoteIn = (card, i) => {
  const rows = card.all().filter((e) => e.cls.split(" ").includes("compass-review-row"));
  const row = i === undefined ? rows.find((r) => r.cls.split(" ").includes("is-current")) : rows[i];
  return row && row.all().find((e) => e.tag === "textarea");
};
const notesIn = (card) => {
  const inRow = rowNoteIn(card);
  if (inRow) return inRow;
  const block = thisFileIn(card);
  const inBlock = block ? block.all() : [];
  return card.all().find((e) => e.tag === "textarea" && e.cls.split(" ").includes("compass-review-notes") && !inBlock.includes(e));
};
const linkIn = (card) => card.querySelector(".compass-review-file");
const feedbackOf = (card) => {
  const list = card.querySelector(".compass-review-feedback");
  return list ? list.all().filter((e) => e.tag === "li").map((li) => li.all().map((e) => e.text).join("")) : [];
};
const trailCount = (app) => [...app.leaves.map((l) => l.view.containerEl), ...app.panelLeaves.filter((l) => l.view).map((l) => l.view.containerEl)]
  .flatMap((h) => h.querySelectorAll(".compass-review-trail")).length;
async function closePanel(app) {
  for (const l of [...app.panelLeaves]) if (l.view) await l.view.onClose();
  app.panelLeaves.length = 0;
}

// A click reaches `onclick` or a `click` listener, whichever the plugin attached.
function click(el) {
  const fn = typeof el.onclick === "function" ? el.onclick : (el.handlers.click || [])[0];
  assert.ok(fn, `no click handler on <${el.tag}> "${el.text}"`);
  return fn.call(el, { target: el, preventDefault() {}, stopPropagation() {} });
}

// A text field reports its value through its handlers: the stub DOM has no
// events, so a test sets `.value` and calls whichever of `on<type>` or the
// addEventListener handlers the plugin attached, for both `input` and `change`.
function typeInto(el, value) {
  assert.ok(el, "text field to type into is missing");
  el.value = value;
  for (const type of ["input", "change"]) {
    if (typeof el["on" + type] === "function") el["on" + type]({ target: el });
    for (const fn of el.handlers[type] || []) fn({ target: el });
  }
}

const verdictOf = (app, p) => JSON.parse(app.store.get(p));
// Whether a Needs changes click would send nothing: the button is disabled, or
// it asks for a note first.
const waitsForNote = (b) => b.disabled === true || b.dataset.needsNote === "true";
// The answer file for the documents from position `n`, and the names of every answer file of a request.
const partialOf = (app, n, id = "1") => JSON.parse(app.store.get(`tmp/review/${id}.verdict.${n}.json`));
const answerFilesOf = (app, id = "1") => [...app.store.keys()].filter((k) => k.startsWith(`tmp/review/${id}.verdict`)).sort();
// The revision files of a request, and the parsed revision `k` of the document at `i`.
const revisionFilesOf = (app, id = "1") => [...app.store.keys()].filter((k) => k.startsWith(`tmp/review/${id}.revision.`)).sort();
const revisionOf = (app, i, k, id = "1") => JSON.parse(app.store.get(`tmp/review/${id}.revision.${i}.${k}.json`));
// The "sent: ..." mark of the row at `i`.
const sentMarkOf = (app, i, id = "1") => {
  const row = cardFor(app, id).querySelectorAll(".compass-review-row")[i];
  const e = row.querySelector(".compass-review-row-sent");
  return e ? e.text : null;
};

// ---- request and verdict through the panel ----

// Adversarial where: a request opens the file but not the panel (or opens a
// panel nobody reveals), the card lacks a verdict button, or the old
// slim/verdict bar is what appears instead.
test("a request opens the file, raises the window, opens and reveals the panel with a card, and puts a bar on the document", async () => {
  const { app, plugin } = await loaded({ "specs/a.md": "x", "tmp/review/1.request.json": req("1", "specs/a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  assert.equal(app.leaves[0].view.file.path, "specs/a.md");
  assert.equal(win.focused, 1);
  assert.deepEqual(win.onTop, [true]);
  const panel = panelView(app);
  assert.ok(panel, "panel opened");
  assert.equal(panel.getViewType(), "compass-review-panel");
  assert.ok(app.revealed.includes(panel.leaf), "panel revealed");
  assert.deepEqual(cardIds(app), ["1"]);
  assert.ok(button(cardFor(app, "1"), "Approve") && button(cardFor(app, "1"), "Needs changes"));
  assert.equal(bar(app).dataset.id, "1");
});

// Adversarial where: the panel click path differs from the old bar's: the
// editor is not saved, the verdict lands at the wrong path or without the
// typed note, Obsidian does not step aside, or the card/bar outlive the verdict;
// all with a different file in view, which the old bar could never see.
test("approve from the panel while another file is in view saves the editor, writes the verdict next to the request, and steps aside", async () => {
  const { app, plugin } = await loaded({ "specs/a.md": "x", "b.md": "y", ".compass/tmp/review/1.request.json": req("1", "specs/a.md") });
  await plugin.handler({ request: ".compass/tmp/review/1.request.json" });
  const other = app.workspace.getLeaf(true);
  await other.openFile(mdFile("b.md"));
  assert.ok(thisFileIn(cardFor(app, "1")), "another file is in view");
  typeInto(notesIn(cardFor(app, "1")), "looks good");
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  const verdict = JSON.parse(app.store.get(".compass/tmp/review/1.verdict.json"));
  assert.equal(verdict.verdict, "approved");
  assert.equal(verdict.notes, "looks good");
  assert.equal(verdict.id, "1");
  assert.equal(app.leaves[0].view.saved, 1);
  assert.equal(win.minimized, 1);
  assert.equal(cardFor(app, "1"), undefined, "card removed after the verdict");
  assert.equal(bar(app), undefined, "bar removed after the verdict");
});

// Adversarial where: Needs changes from the panel ignores `return: false` on a
// review found at start-up and steps Obsidian aside anyway, or writes the wrong
// verdict word.
test("return false keeps Obsidian in front after the verdict of a review found at start-up", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/2.request.json": req("2", "a.md", { return: false }) });
  await app.workspace.ready();
  await sleep();
  await plugin.openPanel();
  typeInto(notesIn(cardFor(app, "2")), "redo");
  await click(cardBtn(app, "2", "Needs changes"));
  await sleep();
  assert.equal(JSON.parse(app.store.get("tmp/review/2.verdict.json")).verdict, "changes");
  assert.equal(win.minimized, 0);
});

// Adversarial where: answering one of two pending reviews hides Obsidian while
// the other still waits, or the step aside a `return` review asked for is lost
// because the last review answered came without it.
test("Obsidian steps aside only after the last pending review is answered", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x",
    "b.md": "y",
    "tmp/review/5.request.json": req("5", "a.md"),
    "tmp/review/6.request.json": req("6", "b.md", { return: false }),
  });
  await plugin.handler({ request: "tmp/review/5.request.json" });
  await plugin.handler({ request: "tmp/review/6.request.json" });
  await click(cardBtn(app, "5", "Approve"));
  await sleep();
  assert.equal(win.minimized, 0, "a review is still pending");
  assert.deepEqual(cardIds(app), ["6"]);
  await click(cardBtn(app, "6", "Approve"));
  await sleep();
  assert.equal(win.minimized, 1);
});

test("a link with no request reports a failure and writes nothing", async () => {
  const { app, plugin } = await loaded({ "a.md": "x" });
  await plugin.handler({});
  assert.match(notices[0], /request failed - the compass-review link names no request/);
  assert.equal(app.leaves.length, 0);
});

test("a request for a file outside the vault reports a failure", async () => {
  const { plugin } = await loaded({ "tmp/review/3.request.json": req("3", "gone.md") });
  await plugin.handler({ request: "tmp/review/3.request.json" });
  assert.match(notices[0], /file not in this vault: gone.md/);
});

test("a malformed request reports a failure", async () => {
  const { plugin } = await loaded({ "tmp/review/4.request.json": '{"file": 1}' });
  await plugin.handler({ request: "tmp/review/4.request.json" });
  assert.match(notices[0], /malformed request/);
});

// Adversarial where: the older request for a file stays as a second card (or
// the stale bar id stays) after a newer request for the same file.
test("a second request for the same file replaces the first", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "tmp/review/5.request.json": req("5", "a.md"), "tmp/review/6.request.json": req("6", "a.md") });
  await plugin.handler({ request: "tmp/review/5.request.json" });
  await plugin.handler({ request: "tmp/review/6.request.json" });
  assert.equal(bar(app).dataset.id, "6");
  assert.deepEqual([...plugin.pending.keys()], ["6"]);
  assert.deepEqual(cardIds(app), ["6"]);
});

// Adversarial where: a rename leaves the panel pointing at the old path: the
// card still treats the renamed reviewed file as "another file", or the
// verdict names the old path.
test("a renamed file keeps its bar and card, and the verdict names the new path", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/7.request.json": req("7", "a.md") });
  await plugin.handler({ request: "tmp/review/7.request.json" });
  app.leaves[0].view.file = mdFile("b.md");
  app.active = mdFile("b.md");
  app.listeners.rename({ path: "b.md" }, "a.md");
  assert.ok(bar(app), "bar follows the rename");
  assert.deepEqual(cardIds(app), ["7"]);
  assert.equal(thisFileIn(cardFor(app, "7")), null, "the renamed reviewed file is still the reviewed file");
  await click(cardBtn(app, "7", "Approve"));
  await sleep();
  assert.equal(JSON.parse(app.store.get("tmp/review/7.verdict.json")).file, "b.md");
});

test("startup scan picks up unanswered requests without raising, and skips answered ones", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y",
    "tmp/review/8.request.json": req("8", "a.md"),
    "tmp/review/9.request.json": req("9", "b.md"), "tmp/review/9.verdict.json": "{}",
    "tmp/review/bad.request.json": "{nope",
  });
  await app.workspace.ready();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual([...plugin.pending.keys()], ["8"]);
  assert.equal(win.focused, 0);
});

test("startup scan leaves a request addressed to another surface alone", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y",
    "tmp/review/10.request.json": req("10", "a.md", { surface: "vscode" }),
    "tmp/review/11.request.json": req("11", "b.md", { surface: "obsidian" }),
  });
  await app.workspace.ready();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual([...plugin.pending.keys()], ["11"]);
});

test("verdictPathFor swaps only the suffix", () => {
  assert.equal(CompassReview.verdictPathFor("x.request.json/tmp/review/1.request.json"), "x.request.json/tmp/review/1.verdict.json");
});

// ---- the panel: it stays in view while the human moves around the vault ----

// Adversarial where: the panel is created at load with nothing to review, a
// second request opens a second panel, a request does not reveal a panel that
// was already open, or navigation rebuilds or duplicates the panel.
test("the panel opens only on a request, is revealed on every request, and stays one panel through navigation", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md"), "tmp/review/2.request.json": req("2", "b.md") });
  assert.equal(app.panelLeaves.length, 0, "no panel before a request");
  assert.ok(app.viewFactories["compass-review-panel"], "the panel view type is registered");
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const first = panelView(app);
  assert.equal(app.panelLeaves.length, 1);
  await plugin.handler({ request: "tmp/review/2.request.json" });
  assert.equal(app.panelLeaves.length, 1, "a second request reuses the panel");
  assert.equal(app.revealed.filter((l) => l === first.leaf).length >= 2, true, "every request reveals the panel");
  show(app, app.leaves[0], "a.md");
  show(app, app.leaves[1], "b.md");
  assert.equal(app.panelLeaves.length, 1, "navigation leaves one panel");
  assert.equal(panelView(app), first, "navigation keeps the same panel view");
});

// Adversarial where: the question falls back wrongly: a missing title shows
// nothing, an empty-string title shows an empty question, or the title is
// shown with the file path instead.
test("a card's question is the request title, or the file name when the title is missing or empty", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "specs/c.md": "z",
    "tmp/review/1.request.json": req("1", "a.md", { title: "Approve this spec?" }),
    "tmp/review/2.request.json": req("2", "b.md", { title: undefined }),
    "tmp/review/3.request.json": req("3", "specs/c.md", { title: "" }) });
  for (const id of ["1", "2", "3"]) await plugin.handler({ request: `tmp/review/${id}.request.json` });
  const question = (id) => cardFor(app, id).querySelector(".compass-review-question").text;
  assert.equal(question("1"), "Approve this spec?");
  assert.equal(question("2"), "b");
  assert.equal(question("3"), "c");
});

// Adversarial where: cards sit in arrival order or follow which reviewed file
// was opened last, so the newest request is not on top.
test("with two reviews pending, the cards are newest first and opening a reviewed file does not reorder them", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "c.md": "z",
    "tmp/review/1.request.json": req("1", "a.md", { title: "Alpha" }),
    "tmp/review/2.request.json": req("2", "b.md", { title: "Beta" }) });
  await plugin.handler({ request: "tmp/review/2.request.json" });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  assert.deepEqual(cardIds(app), ["1", "2"]);
  assert.equal(cardFor(app, "1").querySelector(".compass-review-question").text, "Alpha");
  show(app, app.leaves[0], "b.md");
  assert.deepEqual(cardIds(app), ["1", "2"], "opening the older review's file leaves the order alone");
  show(app, app.leaves[0], "c.md");
  assert.deepEqual(cardIds(app), ["1", "2"]);
});

// Adversarial where: "On this file" shows on the reviewed file itself, shows
// for a non-markdown file or with nothing open, or is missing from cards whose
// reviewed file is not the one in view.
test("On this file shows on a card only while a markdown file other than its reviewed file is in view", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "c.md": "z", "data.json": "{}",
    "tmp/review/1.request.json": req("1", "a.md"), "tmp/review/2.request.json": req("2", "b.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await plugin.handler({ request: "tmp/review/2.request.json" });
  const rows = [
    { name: "nothing in view", file: null, one: false, two: false },
    { name: "the first review's file", file: mdFile("a.md"), one: false, two: true },
    { name: "the second review's file", file: mdFile("b.md"), one: true, two: false },
    { name: "an unrelated markdown file", file: mdFile("c.md"), one: true, two: true },
    { name: "a non-markdown file", file: { path: "data.json", basename: "data", extension: "json" }, one: false, two: false },
  ];
  for (const row of rows) {
    app.active = row.file;
    await plugin.renderPanel();
    assert.equal(Boolean(thisFileIn(cardFor(app, "1"))), row.one, `${row.name}: card 1`);
    assert.equal(Boolean(thisFileIn(cardFor(app, "2"))), row.two, `${row.name}: card 2`);
  }
});

// Adversarial where: the "Feedback so far" list lags the events (a note, an
// edit) until something else redraws the panel, lists a file twice, lists the
// bar note or an emptied note, or words the entries differently.
test("the feedback list shows each note and each edited file once, updating as they happen", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "z.md": "q",
    "tmp/review/1.request.json": req("1", "a.md", { files: [{ file: "a.md", why: "" }, { file: "z.md", why: "" }] }) });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  assert.deepEqual(feedbackOf(cardFor(app, "1")), []);
  show(app, app.leaves[0], "b.md");
  typeInto(fileNoteIn(cardFor(app, "1")), "merge D-03");
  assert.deepEqual(feedbackOf(cardFor(app, "1")), ["b.md: merge D-03"]);
  typeInto(notesIn(cardFor(app, "1")), "overall note");
  assert.deepEqual(feedbackOf(cardFor(app, "1")), ["b.md: merge D-03"], "the notes field is not feedback");
  typedIn(app, "z.md");
  typedIn(app, "z.md");
  typedIn(app, "a.md");
  assert.deepEqual([...feedbackOf(cardFor(app, "1"))].sort(), ["b.md: merge D-03", "edited: a.md", "edited: z.md"]);
  typeInto(fileNoteIn(cardFor(app, "1")), "");
  assert.deepEqual([...feedbackOf(cardFor(app, "1"))].sort(), ["edited: a.md", "edited: z.md"], "a cleared note leaves the list");
});

// Adversarial where: the reviewed document's bar still carries the notes
// input or verdict buttons, lacks the way to the panel, or cannot bring a
// closed panel back; or a slim bar survives anywhere.
test("the reviewed document carries a one-line bar that opens the panel, and no trail bar exists", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md", { title: "Alpha spec" }) });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const leaf = app.leaves[0];
  const b = barIn(leaf);
  assert.match(barText(b), /Alpha spec/);
  assert.equal(b.all().some((e) => e.tag === "input" || e.tag === "textarea"), false, "no notes field on the bar");
  assert.equal(button(b, "Approve"), undefined);
  assert.equal(button(b, "Needs changes"), undefined);
  assert.ok(button(b, "Open review panel"));
  await closePanel(app);
  assert.equal(app.panelLeaves.length, 0);
  await click(button(barIn(leaf), "Open review panel"));
  assert.equal(app.panelLeaves.length, 1, "the bar button brings the panel back");
  assert.ok(app.revealed.includes(panelView(app).leaf));
  assert.deepEqual(cardIds(app), ["1"]);
  show(app, leaf, "b.md");
  assert.equal(barIn(leaf), null, "another page carries no bar");
  assert.equal(trailCount(app), 0);
});

// Adversarial where: the panel keeps typed text only in its DOM, so closing
// and reopening it (or Obsidian rebuilding the view) loses the notes.
test("typed notes survive closing and reopening the panel", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  show(app, app.leaves[0], "b.md");
  typeInto(notesIn(cardFor(app, "1")), "keep me");
  typeInto(fileNoteIn(cardFor(app, "1")), "page note");
  await closePanel(app);
  await plugin.openPanel();
  assert.equal(notesIn(cardFor(app, "1")).value, "keep me");
  assert.equal(fileNoteIn(cardFor(app, "1")).value, "page note");
});

// Adversarial where: workspace and vault events redraw a panel that is not
// open (null dereference) or conjure one nobody asked for, or edits seen while
// no panel exists are dropped.
test("events with no panel open do not throw or open one, and the edits they carry still count", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "z.md": "q", "tmp/review/1.request.json": req("1", "a.md") });
  await app.workspace.ready();
  await sleep();
  await closePanel(app);
  app.wsListeners["file-open"](mdFile("b.md"));
  app.wsListeners["layout-change"]();
  typedIn(app, "a.md");
  app.listeners.rename({ path: "b.md" }, "b.md");
  await plugin.recheck();
  assert.equal(app.panelLeaves.length, 0, "no panel conjured by events");
  await plugin.openPanel();
  assert.ok(feedbackOf(cardFor(app, "1")).includes("edited: a.md"));
});

// ---- Wave 2 behavior, now through the panel ----

// Adversarial where: a note typed on a linked file is lost when the human
// returns to the reviewed file or moves on, a blanked-out or whitespace-only
// note is reported as an empty comment, or the verdict schema omits
// `comments`/`edited` when nothing was written.
test("notes on other files land in comments, empty ones are omitted, and the verdict carries edited", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "c.md": "z", "d.md": "w", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const leaf = app.leaves[0];
  show(app, leaf, "b.md");
  typeInto(fileNoteIn(cardFor(app, "1")), "fix the heading");
  show(app, leaf, "c.md");
  assert.equal(fileNoteIn(cardFor(app, "1")).value, "", "another file starts with its own empty note");
  typeInto(fileNoteIn(cardFor(app, "1")), "temp");
  typeInto(fileNoteIn(cardFor(app, "1")), "");
  show(app, leaf, "d.md");
  typeInto(fileNoteIn(cardFor(app, "1")), "   ");
  show(app, leaf, "b.md");
  assert.equal(fileNoteIn(cardFor(app, "1")).value, "fix the heading", "the note stays with its file");
  show(app, leaf, "a.md");
  await click(cardBtn(app, "1", "Needs changes"));
  await sleep();
  const v = verdictOf(app, "tmp/review/1.verdict.json");
  assert.deepEqual(v.comments, [{ file: "b.md", note: "fix the heading" }]);
  assert.deepEqual(v.edited, []);
  assert.equal(v.verdict, "changes");
  assert.deepEqual(Object.keys(v).sort(), ["at", "comments", "edited", "file", "id", "notes", "verdict"]);
});

// Adversarial where: edit tracking misses the reviewed file itself, counts
// non-markdown files, double-lists an autosaved file, or leaks edits made
// before the review existed into its verdict.
test("listed markdown files typed in while the review is pending land in edited, once each", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "z.md": "q",
    "tmp/review/1.request.json": req("1", "a.md", { files: [{ file: "a.md", why: "" }, { file: "b.md", why: "" }] }) });
  typedIn(app, "z.md");
  await plugin.handler({ request: "tmp/review/1.request.json" });
  typedIn(app, "b.md");
  typedIn(app, "b.md");
  typedIn(app, "a.md");
  app.wsListeners["editor-change"]({}, { file: { path: "data.json", basename: "data", extension: "json" } });
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  const v = verdictOf(app, "tmp/review/1.verdict.json");
  assert.deepEqual([...v.edited].sort(), ["a.md", "b.md"]);
  assert.equal(v.verdict, "approved");
  assert.deepEqual(v.comments, []);
});

// Adversarial where: Needs changes would send with nothing to say (the
// verdict would carry no feedback), still asks for a note after a note on
// another file or an edit, never asks again when a note is cleared or is only
// whitespace, or one review's feedback releases another card's button.
test("Needs changes asks for a note until a note, a note on another file, or an edit exists, per card", async (t) => {
  const setup = async () => {
    const r = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md") });
    await r.plugin.handler({ request: "tmp/review/1.request.json" });
    return { ...r, leaf: r.app.leaves[0] };
  };
  const changes = (app, id = "1") => cardBtn(app, id, "Needs changes");

  await t.test("nothing written", async () => {
    const { app } = await setup();
    assert.equal(waitsForNote(changes(app)), true);
    assert.notEqual(cardBtn(app, "1", "Approve").disabled, true, "Approve is never gated");
  });
  await t.test("a notes field entry, then cleared", async () => {
    const { app } = await setup();
    typeInto(notesIn(cardFor(app, "1")), "needs work");
    assert.equal(waitsForNote(changes(app)), false);
    typeInto(notesIn(cardFor(app, "1")), "");
    assert.equal(waitsForNote(changes(app)), true);
  });
  await t.test("a whitespace-only note", async () => {
    const { app } = await setup();
    typeInto(notesIn(cardFor(app, "1")), "   ");
    assert.equal(waitsForNote(changes(app)), true);
  });
  await t.test("a note on another file, then cleared", async () => {
    const { app, leaf } = await setup();
    show(app, leaf, "b.md");
    typeInto(fileNoteIn(cardFor(app, "1")), "see this");
    assert.equal(waitsForNote(changes(app)), false);
    typeInto(fileNoteIn(cardFor(app, "1")), "");
    assert.equal(waitsForNote(changes(app)), true);
  });
  await t.test("an edit to a file", async () => {
    const { app } = await setup();
    typedIn(app, "a.md");
    await sleep();
    assert.equal(waitsForNote(changes(app)), false);
  });
  await t.test("two reviews: an edit enables only the card it belongs to", async () => {
    const { app, plugin } = await setup();
    app.store.set("tmp/review/2.request.json", req("2", "b.md"));
    await plugin.handler({ request: "tmp/review/2.request.json" });
    typedIn(app, "b.md");
    assert.equal(waitsForNote(changes(app, "2")), false);
    assert.equal(waitsForNote(changes(app, "1")), true);
  });
});

// Adversarial where: a card outlives its request (the request file was
// deleted or another surface answered it), or the sweep drops every card
// instead of only the dead one, or no periodic sweep is registered at all.
test("recheck drops a review whose request file is gone or whose verdict exists, and keeps live ones", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "c.md": "z",
    "tmp/review/1.request.json": req("1", "a.md"), "tmp/review/2.request.json": req("2", "b.md") });
  assert.ok(plugin.intervals.length >= 1, "recheck is registered as an interval");
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await plugin.handler({ request: "tmp/review/2.request.json" });
  const barFor = (id) => app.leaves.map((l) => barIn(l)).find((b) => b && b.dataset.id === id);
  assert.ok(barFor("1") && barFor("2"));
  assert.deepEqual(cardIds(app), ["2", "1"]);

  app.store.delete("tmp/review/1.request.json");
  await plugin.recheck();
  assert.equal(barFor("1"), undefined, "request removed: bar gone");
  assert.equal(cardFor(app, "1"), undefined, "request removed: card gone");
  assert.ok(barFor("2"), "the other review keeps its bar");
  assert.deepEqual(cardIds(app), ["2"]);
  assert.deepEqual([...plugin.pending.keys()], ["2"]);

  show(app, app.leaves[0], "c.md");
  assert.ok(thisFileIn(cardFor(app, "2")), "the surviving card follows the page in view");
  app.store.set("tmp/review/2.verdict.json", "{}");
  await plugin.recheck();
  assert.equal(barFor("2"), undefined, "verdict exists: bar gone");
  assert.deepEqual(cardIds(app), [], "no card without a pending review");
  assert.equal(trailCount(app), 0);
  assert.equal(plugin.pending.size, 0);
});

// ---- implementation-visible edges: shared edit tracking, verdict races, rename ----

const verdictWrites = (app) => {
  const writes = [];
  const real = app.vault.adapter.write;
  app.vault.adapter.write = async (p, d) => { if (p.endsWith(".verdict.json")) writes.push(p); return real(p, d); };
  return writes;
};
const gate = () => { let release; const wait = new Promise((r) => { release = r; }); return { wait, release }; };

// Adversarial where: an edit event is attributed to a review it does not
// belong to. An edit to a reviewed file belongs to that file's review, even
// after the other review's file is opened; an edit to a file no review lists
// belongs to none, and an edit after a review is answered reaches only the
// review left.
test("with two reviews pending, an edit lands only in the review it belongs to", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "z.md": "q",
    "tmp/review/1.request.json": req("1", "a.md"), "tmp/review/2.request.json": req("2", "b.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await plugin.handler({ request: "tmp/review/2.request.json" });
  typedIn(app, "z.md");
  typedIn(app, "a.md");
  show(app, app.leaves[0], "a.md");
  typedIn(app, "b.md");
  await click(cardBtn(app, "2", "Approve"));
  await sleep();
  assert.deepEqual(verdictOf(app, "tmp/review/2.verdict.json").edited, ["b.md"], "an unlisted file's edit goes to no review, whichever reviewed file is in view");
  typedIn(app, "w.md");
  typedIn(app, "b.md");
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  assert.deepEqual(verdictOf(app, "tmp/review/1.verdict.json").edited, ["a.md"], "a reviewed file's edit goes to its own review, and later edits to other files to none");
});

// Adversarial where: with two reviews pending, a page shows the other
// review's bar or two bars, the panel's cards are lost when one review is
// answered, or a trail bar appears on a page once only one review remains.
test("on the reviewed file of a second pending review its own bar shows, and answering it leaves the other card and no trail", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y",
    "tmp/review/1.request.json": req("1", "a.md", { title: "Alpha" }),
    "tmp/review/2.request.json": req("2", "b.md", { title: "Beta" }) });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await plugin.handler({ request: "tmp/review/2.request.json" });
  assert.equal(app.leaves.length, 2, "each review opened in its own pane");
  const [alphaLeaf, betaLeaf] = app.leaves;
  show(app, alphaLeaf, "b.md");
  assert.equal(barIn(alphaLeaf).dataset.id, "2");
  assert.match(barText(barIn(alphaLeaf)), /Beta/);
  assert.equal(alphaLeaf.view.containerEl.querySelectorAll(".compass-review-bar").length, 1, "one bar per page");
  show(app, alphaLeaf, "a.md");
  assert.equal(barIn(alphaLeaf).dataset.id, "1");

  show(app, betaLeaf, "a.md");
  show(app, alphaLeaf, "b.md");
  await click(cardBtn(app, "2", "Approve"));
  await sleep();
  assert.equal(barIn(alphaLeaf), null, "answered review: bar gone");
  assert.deepEqual(cardIds(app), ["1"]);
  assert.ok(thisFileIn(cardFor(app, "1")), "b.md is another file to the remaining review");
  assert.equal(barIn(betaLeaf).dataset.id, "1");
  assert.equal(trailCount(app), 0);
});

// Adversarial where: the plugin's own save of the reviewed file (made so
// Compass reads the human's text) is lost, or counted twice, or breaks the
// verdict when the resulting editor-change event fires while the verdict is built.
test("the save made for the verdict counts as the human's edit once; a clean save adds nothing", async (t) => {
  const run = async (fireEditOnSave) => {
    const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
    await plugin.handler({ request: "tmp/review/1.request.json" });
    const leaf = app.leaves[0];
    leaf.view.save = async () => { if (fireEditOnSave) typedIn(app, "a.md"); };
    await click(cardBtn(app, "1", "Approve"));
    await sleep();
    return verdictOf(app, "tmp/review/1.verdict.json");
  };
  await t.test("dirty document: editor-change fires during save", async () => {
    assert.deepEqual((await run(true)).edited, ["a.md"]);
  });
  await t.test("clean document: no editor-change event", async () => {
    assert.deepEqual((await run(false)).edited, []);
  });
});

// Adversarial where: an editor-change event arriving after the verdict is
// written throws or resurrects the review.
test("an editor-change event after the verdict is written is ignored and leaves no review behind", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  typedIn(app, "a.md");
  assert.equal(plugin.pending.size, 0);
  assert.deepEqual(cardIds(app), []);
  assert.equal(verdictOf(app, "tmp/review/1.verdict.json").edited.length, 0);
});

// Adversarial where: a recheck that is awaiting the file system while the
// human clicks leaves the review half-dropped, throws on the entry that the
// click already removed, or loses the verdict.
test("a recheck in flight while a verdict click completes ends with the verdict written and no review pending", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const real = app.vault.adapter.exists;
  const held = gate();
  let first = true;
  app.vault.adapter.exists = async (p) => { if (first) { first = false; await held.wait; } return real(p); };
  const racing = plugin.recheck();
  await click(cardBtn(app, "1", "Approve"));
  held.release();
  await racing;
  assert.equal(verdictOf(app, "tmp/review/1.verdict.json").verdict, "approved");
  assert.equal(plugin.pending.size, 0);
  assert.equal(barIn(app.leaves[0]), null);
  assert.deepEqual(cardIds(app), []);
});

// Adversarial where: a click already waiting on the editor save writes a
// verdict for a request that was withdrawn meanwhile (the terminal answered
// and `compass review --cancel` removed the request file), leaving an orphan
// verdict file and telling the human it was sent.
test("a request withdrawn while the verdict click is saving gets no verdict file", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const held = gate();
  app.leaves[0].view.save = () => held.wait;
  const click1 = click(cardBtn(app, "1", "Approve"));
  app.store.delete("tmp/review/1.request.json");
  await plugin.recheck();
  assert.equal(cardFor(app, "1"), undefined, "the withdrawn review's card is gone");
  held.release();
  await click1;
  assert.equal(app.store.has("tmp/review/1.verdict.json"), false);
  assert.ok(!notices.some((n) => /sent to Claude/.test(n)), "no 'sent' notice for a withdrawn review");
});

// Adversarial where: two quick clicks (Approve then Needs changes) while the
// save is pending write two verdicts for one request, the second overwriting
// the first after the waiter may already have printed it.
test("two clicks while the save is pending write one verdict", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const writes = verdictWrites(app);
  const held = gate();
  app.leaves[0].view.save = () => held.wait;
  typeInto(notesIn(cardFor(app, "1")), "note");
  const approve = cardBtn(app, "1", "Approve");
  const changes = cardBtn(app, "1", "Needs changes");
  const first = click(approve);
  const second = click(changes);
  held.release();
  await Promise.all([first, second]);
  assert.equal(writes.length, 1);
});

// Adversarial where: a rename of a file that carries a note or an edit
// orphans them under the old path, or the card's link to the reviewed file
// opens the old path of a renamed reviewed file.
test("renaming a noted and edited file moves both to the new path, and the card's link follows a renamed reviewed file", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const leaf = app.leaves[0];
  show(app, leaf, "b.md");
  typeInto(fileNoteIn(cardFor(app, "1")), "tidy");
  typedIn(app, "a.md");
  app.store.set("b2.md", app.store.get("b.md"));
  app.store.delete("b.md");
  app.listeners.rename({ path: "b2.md" }, "b.md");
  app.store.set("a2.md", app.store.get("a.md"));
  app.store.delete("a.md");
  app.listeners.rename({ path: "a2.md" }, "a.md");
  show(app, leaf, "b2.md");
  assert.equal(fileNoteIn(cardFor(app, "1")).value, "tidy", "the note follows the file");
  assert.deepEqual([...feedbackOf(cardFor(app, "1"))].sort(), ["b2.md: tidy", "edited: a2.md"]);
  await click(linkIn(cardFor(app, "1")));
  assert.ok(app.leaves.some((l) => l.view.file && l.view.file.path === "a2.md"), "the link opens the renamed reviewed file");
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  const v = verdictOf(app, "tmp/review/1.verdict.json");
  assert.deepEqual(v.comments, [{ file: "b2.md", note: "tidy" }]);
  assert.deepEqual(v.edited, ["a2.md"]);
  assert.equal(v.file, "a2.md");
});

// Adversarial where: the card's link to the reviewed file does nothing when
// the human is on another file, or opens a missing file as a new empty note,
// or throws out of the click handler when the reviewed file no longer exists.
test("the card's file link reopens the reviewed file; for a deleted file it reports a failure and keeps the pane", async (t) => {
  await t.test("the file exists", async () => {
    const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md") });
    await plugin.handler({ request: "tmp/review/1.request.json" });
    show(app, app.leaves[0], "b.md");
    await click(linkIn(cardFor(app, "1")));
    assert.ok(app.leaves.some((l) => l.view.file && l.view.file.path === "a.md"));
    assert.equal(bar(app).dataset.id, "1", "the reopened document carries its bar");
  });
  await t.test("the file was deleted", async () => {
    const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md") });
    await plugin.handler({ request: "tmp/review/1.request.json" });
    const leaf = app.leaves[0];
    show(app, leaf, "b.md");
    app.store.delete("a.md");
    await click(linkIn(cardFor(app, "1")));
    assert.match(notices.join(" "), /file not in this vault: a\.md/);
    assert.equal(leaf.view.file.path, "b.md");
  });
});

// ---- edges that only the implementation reveals ----

// Adversarial where: the in-flight guard set before the editor save and the
// verdict write is never cleared when either fails, so after one failed
// click (disk error, locked file) Approve and Needs changes are dead and the
// human can never answer the review.
test("a verdict click that failed can be clicked again", async (t) => {
  const rows = {
    "the verdict write fails": (app) => { const real = app.vault.adapter.write; let n = 0; app.vault.adapter.write = async (p, d) => { if (n++ === 0) throw new Error("disk full"); return real.call(app.vault.adapter, p, d); }; },
    "the editor save fails": (app) => { const view = app.leaves[0].view; const real = view.save; let n = 0; view.save = async () => { if (n++ === 0) throw new Error("locked"); return real.call(view); }; },
  };
  for (const [name, break_] of Object.entries(rows)) {
    await t.test(name, async () => {
      const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
      await plugin.handler({ request: "tmp/review/1.request.json" });
      break_(app);
      await click(cardBtn(app, "1", "Approve")).catch(() => {});
      await sleep();
      assert.equal(app.store.has("tmp/review/1.verdict.json"), false, "the first attempt wrote nothing");
      await click(cardBtn(app, "1", "Approve")).catch(() => {});
      await sleep();
      assert.equal(verdictOf(app, "tmp/review/1.verdict.json").verdict, "approved");
    });
  }
});

// Adversarial where: events that redraw the panel (layout changes, another
// file's modify, the periodic recheck) replace the notes field being typed
// in, dropping its focus and caret, or lose the text when the active file
// changes and the card is rebuilt.
test("typing survives panel events and a file outside the review coming into view: the same field stays in place", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const field = notesIn(cardFor(app, "1"));
  typeInto(field, "half a senten");
  app.wsListeners["layout-change"]();
  app.wsListeners["file-open"](mdFile("a.md"));
  await plugin.recheck();
  typedIn(app, "a.md");
  assert.equal(notesIn(cardFor(app, "1")), field, "the notes field is the same element");
  assert.equal(field.value, "half a senten");
  show(app, app.leaves[0], "b.md");
  assert.equal(notesIn(cardFor(app, "1")), field, "the card is updated in place for the new file");
  assert.equal(field.value, "half a senten");
  assert.ok(thisFileIn(cardFor(app, "1")), "the note field for the file in view appears");
});

// Adversarial where: with many pending reviews the cards are not newest
// first, an answer removes a neighbour's card, or an edit is credited to every
// card instead of the one for that file (or to the newest for an unlisted file).
test("thirty pending reviews: newest first, one answer removes only its card, edits go to one card", async () => {
  const files = { "other.md": "o" };
  const n = 30;
  for (let i = 1; i <= n; i++) {
    files[`d${i}.md`] = "x";
    files[`tmp/review/${String(i).padStart(2, "0")}.request.json`] = req(String(i).padStart(2, "0"), `d${i}.md`);
  }
  const { app, plugin } = await loaded(files);
  for (let i = 1; i <= n; i++) await plugin.handler({ request: `tmp/review/${String(i).padStart(2, "0")}.request.json` });
  const ids = (k) => Array.from({ length: k }, (_, i) => String(i + 1).padStart(2, "0"));
  assert.deepEqual(cardIds(app), ids(n).reverse());
  typedIn(app, "d7.md");
  typedIn(app, "other.md");
  const edited = cards(app).filter((c) => feedbackOf(c).length > 0).map((c) => c.dataset.id).sort();
  assert.deepEqual(edited, ["07"]);
  await click(cardBtn(app, "15", "Approve"));
  await sleep();
  assert.equal(cardIds(app).length, n - 1);
  assert.equal(cardFor(app, "15"), undefined);
  assert.deepEqual(verdictOf(app, "tmp/review/15.verdict.json").edited, []);
  assert.equal(app.store.has("tmp/review/16.verdict.json"), false);
});

// Adversarial where: closing the panel drops the pending reviews (or their
// typed notes) with the view, or a request after the close finds no leaf and
// shows only the new card.
test("after the human closes the panel, a new request reopens it with every pending card and its typed note", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y",
    "tmp/review/1.request.json": req("1", "a.md"), "tmp/review/2.request.json": req("2", "b.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  typeInto(notesIn(cardFor(app, "1")), "keep me");
  await closePanel(app);
  assert.equal(panelView(app), null);
  await plugin.handler({ request: "tmp/review/2.request.json" });
  assert.ok(panelView(app), "a new panel view exists");
  assert.deepEqual(cardIds(app), ["2", "1"]);
  assert.equal(notesIn(cardFor(app, "1")).value, "keep me");
});

// Adversarial where: the reviewed file is deleted while its review is pending
// and Approve throws (the editor leaf holds a dead file) or sends a verdict
// naming nothing.
test("approving a review whose file was deleted still writes the verdict for the original path", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  app.store.delete("a.md");
  app.leaves[0].view.file = null;
  typeInto(notesIn(cardFor(app, "1")), "file is gone");
  app.wsListeners["layout-change"]();
  await click(cardBtn(app, "1", "Needs changes"));
  await sleep();
  const v = verdictOf(app, "tmp/review/1.verdict.json");
  assert.equal(v.file, "a.md");
  assert.equal(v.verdict, "changes");
  assert.deepEqual(notices.filter((n) => /failed/.test(n)), []);
});

// Adversarial where: unloading the plugin leaves its bars in the open panes,
// so a disabled plugin keeps a dead "Open review panel" button on the page.
test("unloading the plugin removes every bar from the panes", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y",
    "tmp/review/1.request.json": req("1", "a.md"), "tmp/review/2.request.json": req("2", "b.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await plugin.handler({ request: "tmp/review/2.request.json" });
  app.leaves.forEach((l) => document.children.push(l.view.containerEl));
  assert.equal(document.querySelectorAll(".compass-review-bar").length, 2);
  plugin.onunload();
  assert.equal(document.querySelectorAll(".compass-review-bar").length, 0);
  document.children.length = 0;
});

// ---- a review of several files: one card walks them and one answer covers them ----

const SET = ["spec.md", "plan.md", "detail.md", "study.md"];
const WHY = ["The need", "What gets built in what order", "The long text of each task", "The evidence behind the plan"];
const filesOf = (names = SET, whys = WHY) => names.map((file, i) => ({ file, why: whys[i] }));
const SESSION_A = "7f3a91c2-4d1b-4e8a-9b2f-5c06d83e1a47";
const SESSION_B = "b20e44aa-1c5d-4f60-8a37-90de12c4f5b1";

// A four-file review whose request lists SET in an order no sort would give.
async function openSet(extra = {}, vault = {}) {
  const store = {
    "elsewhere.md": "e",
    "tmp/review/1.request.json": req("1", SET[0], { files: filesOf(), project: "orchard", session: SESSION_A, ...extra }),
    ...Object.fromEntries(SET.map((f) => [f, "x"])),
    ...vault,
  };
  const r = await loaded(store);
  await r.plugin.handler({ request: "tmp/review/1.request.json" });
  return r;
}
const rowsIn = (card) => card.querySelectorAll(".compass-review-row");
const textOf = (el) => el.all().map((e) => e.text).join(" ");
const positionOf = (card) => { const e = card.all().find((x) => /^File \d+ of \d+$/.test(x.text)); return e ? e.text : null; };
const markOf = (row) => { const e = row.all().find((x) => x.text === "read" || x.text === "unread"); return e ? e.text : null; };
const summaryOf = (card) => { const e = card.all().find((x) => /files read/.test(x.text)); return e ? e.text : null; };
const labelIn = (card, text) => card.all().find((e) => e.text === text);
const marks = (app, id = "1") => rowsIn(cardFor(app, id)).map(markOf);
async function step(app, name, id = "1") { await click(cardBtn(app, id, name)); await sleep(); }
async function goToRow(app, i, id = "1") { await click(rowsIn(cardFor(app, id))[i]); await sleep(); }

// A key pressed on an element reaches the keydown handlers of it and of its ancestors.
async function press(el, key) {
  for (let n = el; n; n = n.parent) {
    for (const fn of [n.onkeydown, ...(n.handlers.keydown || [])].filter(Boolean)) {
      fn.call(n, { key, target: el, preventDefault() {}, stopPropagation() {} });
    }
  }
  await sleep();
}

// Adversarial where: the card lists files in a sorted or reversed order
// instead of the request's, drops a row's reason, marks every file read or
// none, counts the first file's opening wrongly, or omits the heading.
test("a four-file request draws one card at File 1 of 4 with a row per file in request order", async () => {
  const { app } = await openSet();
  assert.deepEqual(cardIds(app), ["1"]);
  assert.ok(panelEl(app).all().some((e) => e.text === "Reviews waiting on you"), "panel heading");
  const card = cardFor(app, "1");
  assert.equal(positionOf(card), "File 1 of 4");
  const rows = rowsIn(card);
  assert.equal(rows.length, 4);
  assert.deepEqual(rows.map((r) => WHY.findIndex((w) => textOf(r).includes(w))), [0, 1, 2, 3]);
  assert.deepEqual(marks(app), ["read", "unread", "unread", "unread"]);
  assert.match(summaryOf(card), /^1 of 4 files read, 0 notes/);
  assert.ok(button(card, "Approve") && button(card, "Needs changes"));
  assert.equal(button(card, "Previous").disabled, true);
});

// Adversarial where: Next opens the file but leaves it unread or leaves the
// position unchanged, Previous does not go back, or the buttons stay on at
// the ends of the list.
test("Next and Previous move through the files in request order, mark each read, and switch off at the ends", async (t) => {
  await t.test("Next opens the second file and marks it read", async () => {
    const { app } = await openSet();
    await step(app, "Next");
    assert.equal(positionOf(cardFor(app, "1")), "File 2 of 4");
    assert.equal(app.active.path, "plan.md");
    assert.deepEqual(marks(app), ["read", "read", "unread", "unread"]);
  });
  await t.test("Previous returns to the first file", async () => {
    const { app } = await openSet();
    await step(app, "Next");
    await step(app, "Previous");
    assert.equal(positionOf(cardFor(app, "1")), "File 1 of 4");
    assert.equal(app.active.path, "spec.md");
  });
  await t.test("Previous is off on the first file and Next is on", async () => {
    const { app } = await openSet();
    assert.equal(cardBtn(app, "1", "Previous").disabled, true);
    assert.notEqual(cardBtn(app, "1", "Next").disabled, true);
  });
  await t.test("Next is off on the last file and Previous is on", async () => {
    const { app } = await openSet();
    await goToRow(app, 3);
    assert.equal(cardBtn(app, "1", "Next").disabled, true);
    assert.notEqual(cardBtn(app, "1", "Previous").disabled, true);
  });
  await t.test("one step from the last file, Next is still on", async () => {
    const { app } = await openSet();
    await goToRow(app, 2);
    assert.notEqual(cardBtn(app, "1", "Next").disabled, true);
  });
});

// Adversarial where: Next unread stops on a read file, ignores the files
// before the current one when none after it is unread, or stays on once every
// file is read.
test("Next unread jumps to the next file not yet read and switches off when none is left", async (t) => {
  await t.test("it skips a read file that lies between", async () => {
    const { app } = await openSet();
    await goToRow(app, 2);
    await goToRow(app, 0);
    await step(app, "Next unread");
    assert.equal(positionOf(cardFor(app, "1")), "File 2 of 4");
    await step(app, "Next unread");
    assert.equal(positionOf(cardFor(app, "1")), "File 4 of 4", "detail is read, so the jump passes it");
    assert.equal(app.active.path, "study.md");
    assert.equal(cardBtn(app, "1", "Next unread").disabled, true, "every file is read");
  });
  await t.test("with only earlier files unread it goes back to the first of them", async () => {
    const { app } = await openSet();
    await goToRow(app, 3);
    await step(app, "Next unread");
    assert.equal(positionOf(cardFor(app, "1")), "File 2 of 4");
  });
  await t.test("it is on while any file is unread", async () => {
    const { app } = await openSet();
    assert.notEqual(cardBtn(app, "1", "Next unread").disabled, true);
  });
});

// Adversarial where: opening a listed file from a link or the file explorer
// leaves the walk on the old file or leaves the new one unread, or shows it
// as an outside file.
test("opening a listed file by hand moves the walk to it, marks it read, and is not an outside file", async () => {
  const { app } = await openSet();
  show(app, app.leaves[0], "detail.md");
  const card = cardFor(app, "1");
  assert.equal(positionOf(card), "File 3 of 4");
  assert.deepEqual(marks(app), ["read", "unread", "read", "unread"]);
  assert.equal(thisFileIn(card), null);
});

// Adversarial where: a click on a row does not open the file, opens it in a
// new pane although one already shows it, or does not mark it read.
test("a click on a row opens that file in the pane that shows it, else in a pane, and marks it read", async (t) => {
  await t.test("a file already shown in a pane gets no second pane", async () => {
    const { app } = await openSet();
    const other = app.workspace.getLeaf(true);
    await other.openFile(mdFile("plan.md"));
    const panes = app.leaves.length;
    await goToRow(app, 0);
    assert.equal(app.leaves.length, panes);
    assert.equal(app.active.path, "spec.md");
    assert.equal(positionOf(cardFor(app, "1")), "File 1 of 4");
  });
  await t.test("a file shown nowhere opens and is marked read", async () => {
    const { app } = await openSet();
    await goToRow(app, 3);
    assert.ok(app.leaves.some((l) => l.view.file && l.view.file.path === "study.md"));
    assert.equal(app.active.path, "study.md");
    assert.equal(positionOf(cardFor(app, "1")), "File 4 of 4");
    assert.equal(marks(app)[3], "read");
  });
});

// Adversarial where: the arrow keys do nothing, run the wrong way, walk past
// either end, or react to other keys.
test("Right and Left arrow keys on the card step to the next and previous file and stop at the ends", async () => {
  const { app } = await openSet();
  const at = () => positionOf(cardFor(app, "1"));
  await press(cardFor(app, "1"), "ArrowLeft");
  assert.equal(at(), "File 1 of 4", "Left on the first file stays");
  await press(cardFor(app, "1"), "ArrowRight");
  assert.equal(at(), "File 2 of 4");
  assert.equal(app.active.path, "plan.md");
  await press(cardFor(app, "1"), "x");
  assert.equal(at(), "File 2 of 4", "other keys do nothing");
  await press(cardFor(app, "1"), "ArrowRight");
  await press(cardFor(app, "1"), "ArrowRight");
  await press(cardFor(app, "1"), "ArrowRight");
  assert.equal(at(), "File 4 of 4", "Right on the last file stays");
  await press(cardFor(app, "1"), "ArrowLeft");
  assert.equal(at(), "File 3 of 4");
});

// Adversarial where: the row shows a path or the file name although the file
// has a `title` property (quoted or not), or a one-file card's note field is
// labelled with something other than the file's title.
test("rows and the note label use the title property, else the file name", async () => {
  const { app } = await openSet({}, { "spec.md": '---\ntitle: "Combat spec"\n---\nbody', "plan.md": "---\ntitle: Build order\n---\nbody" });
  const rows = rowsIn(cardFor(app, "1"));
  assert.ok(textOf(rows[0]).includes("Combat spec"));
  assert.ok(textOf(rows[1]).includes("Build order"));
  assert.ok(textOf(rows[2]).includes("detail"));
  assert.equal(labelIn(cardFor(app, "1"), "Note on Combat spec"), undefined, "a several-file card has no card-wide note label");
  const one = await loaded({ "a.md": '---\ntitle: "Combat spec"\n---\nbody', "tmp/review/1.request.json": req("1", "a.md") });
  await one.plugin.handler({ request: "tmp/review/1.request.json" });
  assert.ok(labelIn(cardFor(one.app, "1"), "Note on Combat spec"));
});

// Adversarial where: the note field is shared by all files (text typed on
// one file shows on the next), a note is lost when the walk moves away, a
// whitespace-only note counts, or the row and summary counts lag the typing.
test("each row has its own note field that keeps its text as the walk moves, and the rows and the summary count the notes", async () => {
  const { app } = await openSet();
  assert.equal(rowsIn(cardFor(app, "1")).every((r) => rowNoteIn(cardFor(app, "1"), rowsIn(cardFor(app, "1")).indexOf(r))), true, "a note field in every row");
  assert.equal(cardFor(app, "1").all().filter((e) => e.tag === "textarea").length, 4, "no card-wide note field");
  await step(app, "Next");
  typeInto(notesIn(cardFor(app, "1")), "reorder the tasks");
  const planRow = () => rowsIn(cardFor(app, "1"))[1];
  assert.match(textOf(planRow()), /\b1 note\b/);
  assert.match(summaryOf(cardFor(app, "1")), /^2 of 4 files read, 1 note\b/);
  await step(app, "Next");
  assert.equal(notesIn(cardFor(app, "1")).value, "", "the next file starts with its own empty note");
  typeInto(notesIn(cardFor(app, "1")), "   ");
  assert.match(summaryOf(cardFor(app, "1")), /^3 of 4 files read, 1 note\b/, "a whitespace-only note is no note");
  await step(app, "Previous");
  assert.equal(notesIn(cardFor(app, "1")).value, "reorder the tasks", "the note stays with its file");
  assert.doesNotMatch(textOf(rowsIn(cardFor(app, "1"))[0]), /\b[1-9]\d* notes?\b/);
});

// Adversarial where: the "On this file" box shows for a listed file, lacks
// the path, loses its note, or an outside note does not count toward the
// summary, enable Needs changes or travel in `comments`.
test("a file outside the review shows On this file with its own note, which counts and travels in comments", async () => {
  const { app } = await openSet();
  const card0 = () => cardFor(app, "1");
  assert.equal(thisFileIn(card0()), null);
  show(app, app.leaves[0], "elsewhere.md");
  assert.ok(textOf(thisFileIn(card0())).includes("On this file: elsewhere.md"));
  assert.equal(waitsForNote(rowButton(app, 0, "Needs changes")), true);
  typeInto(fileNoteIn(card0()), "typo on line 3");
  assert.match(summaryOf(card0()), /^1 of 4 files read, 0 notes/);
  assert.match(summaryOf(card0()), /outside/);
  assert.equal(waitsForNote(rowButton(app, 0, "Needs changes")), true, "a note outside the review decides no row");
  show(app, app.leaves[0], "plan.md");
  assert.equal(thisFileIn(card0()), null, "opening a listed file hides the box");
  assert.equal(positionOf(card0()), "File 2 of 4");
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  const v = verdictOf(app, "tmp/review/1.verdict.json");
  assert.deepEqual(v.comments, [{ file: "elsewhere.md", note: "typo on line 3" }]);
  assert.equal(v.verdict, "approved");
  assert.equal(v.notes, "");
  assert.equal(v.files.length, 4);
});

// Adversarial where: an answer sent row by row lists a file under the wrong
// position, writes `read` as a string or omits it, writes an empty `note`,
// puts the notes in another format, names the wrong `file`, or leaves an
// editor unsaved.
test("a row sent alone is one answer file for that document with its read mark, note and position, and saves each editor", async () => {
  const { app } = await openSet();
  await goToRow(app, 3);
  typeInto(rowNoteIn(cardFor(app, "1"), 3), "check source 2");
  await goToRow(app, 1);
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
  await goToRow(app, 2);
  await decide(app, 3, "Needs changes");
  assert.deepEqual(answerFilesOf(app), ["tmp/review/1.verdict.3.json"]);
  const v = partialOf(app, 3);
  assert.deepEqual(Object.keys(v).sort(), ["at", "comments", "edited", "file", "files", "id", "notes", "verdict"]);
  assert.equal(v.id, "1");
  assert.equal(v.file, "study.md");
  assert.equal(v.verdict, "changes");
  assert.deepEqual(v.files, [{ file: "study.md", read: true, verdict: "changes", index: 3, note: "check source 2" }]);
  assert.match(v.notes, /^study(\.md)?: check source 2$/);
  assert.deepEqual(v.comments, []);
  assert.deepEqual(v.edited, []);
  assert.equal(typeof v.at, "string");
  await decide(app, 1, "Approve");
  assert.deepEqual(partialOf(app, 1).files, [{ file: "plan.md", read: true, verdict: "approved", index: 1, note: "reorder" }]);
  assert.equal(app.store.has("tmp/review/1.verdict.json"), false, "rows 1 and 3 are still open");
  const shown = app.leaves.filter((l) => l.view.file && SET.includes(l.view.file.path));
  assert.ok(shown.length >= 3);
  for (const l of shown) assert.ok(l.view.saved >= 1, `${l.view.file.path} saved`);
});
// Adversarial where: a file never opened is recorded as read (the first-file
// mark leaking to all), or an unread file's entry carries a note key.
test("an answer given without reading marks the unopened files unread and carries no notes", async () => {
  const { app } = await openSet();
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  const v = verdictOf(app, "tmp/review/1.verdict.json");
  assert.deepEqual(v.files, [
    { file: "spec.md", read: true, verdict: "approved" },
    { file: "plan.md", read: false, verdict: "approved" },
    { file: "detail.md", read: false, verdict: "approved" },
    { file: "study.md", read: false, verdict: "approved" },
  ]);
  assert.equal(v.notes, "");
});

// Adversarial where: a note or an edit decides a row or sends it, a note on a
// row other than the one in view is ignored, a cleared note leaves Needs changes
// on, or Approve all approves a row the human is still writing about.
test("in a multi-file review a note or an edit enables only its own row's Needs changes and sends nothing, and Approve all passes over a row with a note", async (t) => {
  await t.test("nothing written", async () => {
    const { app } = await openSet();
    for (let i = 0; i < 4; i++) {
      assert.notEqual(rowButton(app, i, "Approve").disabled, true);
      assert.equal(waitsForNote(rowButton(app, i, "Needs changes")), true, "Needs changes waits for a note or an edit");
    }
    assert.notEqual(cardBtn(app, "1", "Approve all").disabled, true);
  });
  await t.test("a note on one row enables that row's Needs changes only, then cleared", async () => {
    const { app } = await openSet();
    typeInto(rowNoteIn(cardFor(app, "1"), 2), "see this");
    assert.equal(waitsForNote(rowButton(app, 2, "Needs changes")), false);
    assert.equal(waitsForNote(rowButton(app, 0, "Needs changes")), true);
    assert.deepEqual(answerFilesOf(app), [], "a note sends nothing");
    typeInto(rowNoteIn(cardFor(app, "1"), 2), "");
    assert.equal(waitsForNote(rowButton(app, 2, "Needs changes")), true);
  });
  await t.test("a whitespace-only note enables nothing and Approve all still approves the row", async () => {
    const { app } = await openSet();
    typeInto(rowNoteIn(cardFor(app, "1"), 1), "  ");
    assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), true);
    await click(cardBtn(app, "1", "Approve all"));
    await sleep();
    assert.deepEqual(sentVerdicts(app), ["approved", "approved", "approved", "approved"]);
  });
  await t.test("an edit to a listed file enables that row's Needs changes only", async () => {
    const { app } = await openSet();
    typedIn(app, "plan.md");
    await sleep();
    assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), false);
    assert.equal(waitsForNote(rowButton(app, 0, "Needs changes")), true);
    assert.deepEqual(answerFilesOf(app), []);
  });
  await t.test("a note on row 2, then Approve all: row 2 is not recorded approved and stays open", async () => {
    const { app } = await openSet();
    typeInto(rowNoteIn(cardFor(app, "1"), 1), "this task order is wrong");
    await click(cardBtn(app, "1", "Approve all"));
    await sleep();
    assert.equal(app.store.has("tmp/review/1.verdict.json"), false, "the request is not answered whole");
    assert.deepEqual(answerFilesOf(app), ["tmp/review/1.verdict.0.json"]);
    assert.deepEqual(partialOf(app, 0).files.map((f) => [f.file, f.index, f.verdict]), [["spec.md", 0, "approved"], ["detail.md", 2, "approved"], ["study.md", 3, "approved"]]);
    assert.ok(cardFor(app, "1"), "the card stays for the open row");
    assert.equal(rowButton(app, 1, "Approve").disabled, false);
    assert.equal(rowButton(app, 0, "Approve").disabled, true);
    assert.equal(rowNoteIn(cardFor(app, "1"), 1).value, "this task order is wrong");
    assert.equal(cardBtn(app, "1", "Approve all").disabled, true, "nothing left that Approve all may approve");
  });
});
const SECOND = {
  "dock-a.md": "x",
  "dock-b.md": "x",
  "tmp/review/2.request.json": req("2", "dock-a.md", { files: filesOf(["dock-a.md", "dock-b.md"], WHY.slice(2)), project: "harbor", session: SESSION_B }),
};

// Adversarial where: the project line shows the full session id, a session
// code of the wrong length, another card's names, or a Session label with
// nothing after it; the project falls back to the wrong folder.
test("each card names its project and the first six characters of its session, and leaves Session out when there is none", async (t) => {
  await t.test("two sessions give two cards that tell themselves apart", async () => {
    const { app, plugin } = await openSet({}, SECOND);
    await plugin.handler({ request: "tmp/review/2.request.json" });
    assert.deepEqual(cardIds(app), ["2", "1"]);
    const one = textOf(cardFor(app, "1"));
    const two = textOf(cardFor(app, "2"));
    assert.ok(labelIn(cardFor(app, "1"), "Project") && labelIn(cardFor(app, "1"), "Session"));
    assert.ok(one.includes("orchard") && one.includes("7f3a91") && !one.includes("7f3a91c") && !one.includes("harbor") && !one.includes("b20e44"));
    assert.ok(two.includes("harbor") && two.includes("b20e44") && !two.includes("b20e44a") && !two.includes("orchard") && !two.includes("7f3a91"));
  });
  await t.test("an empty session leaves the Session label out", async () => {
    const { app } = await openSet({ session: "" });
    assert.ok(labelIn(cardFor(app, "1"), "Project"));
    assert.equal(labelIn(cardFor(app, "1"), "Session"), undefined);
  });
  await t.test("with no project on the request, the folder holding the vault is named", async () => {
    for (const base of ["F:/work/orchard/.compass", "F:\\work\\orchard\\.compass"]) {
      const store = { "spec.md": "x", "tmp/review/1.request.json": req("1", "spec.md", { files: filesOf(["spec.md"], ["The need"]) }) };
      const r = await loaded(store);
      r.app.vault.adapter.getBasePath = () => base;
      await r.plugin.handler({ request: "tmp/review/1.request.json" });
      assert.ok(labelIn(cardFor(r.app, "1"), "Project"));
      assert.ok(textOf(cardFor(r.app, "1")).includes("orchard"), base);
      assert.ok(!textOf(cardFor(r.app, "1")).includes(".compass"), base);
    }
  });
});

// Adversarial where: the walk state is shared between cards, so stepping or
// answering one review moves or answers the other.
test("two cards walk and answer independently", async () => {
  const { app, plugin } = await openSet({}, SECOND);
  await plugin.handler({ request: "tmp/review/2.request.json" });
  await step(app, "Next", "2");
  assert.equal(positionOf(cardFor(app, "2")), "File 2 of 2");
  assert.equal(positionOf(cardFor(app, "1")), "File 1 of 4");
  assert.deepEqual(marks(app, "1"), ["read", "unread", "unread", "unread"]);
  assert.deepEqual(marks(app, "2"), ["read", "read"]);
  await click(cardBtn(app, "2", "Approve all"));
  await sleep();
  assert.deepEqual(verdictOf(app, "tmp/review/2.verdict.json").files, [
    { file: "dock-a.md", read: true, verdict: "approved" },
    { file: "dock-b.md", read: true, verdict: "approved" },
  ]);
  assert.equal(app.store.has("tmp/review/1.verdict.json"), false);
  assert.deepEqual(cardIds(app), ["1"]);
});

// Adversarial where: a request without a `files` list draws a card without
// the position line, leaves navigation on, or answers with a `files` list or
// a note prefixed with a file name, so an old reader of the answer breaks.
test("a one-file request draws File 1 of 1 and its answer has no files list and the note as written", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const card = cardFor(app, "1");
  assert.equal(positionOf(card), "File 1 of 1");
  assert.equal(rowsIn(card).length, 1);
  for (const name of ["Previous", "Next", "Next unread"]) assert.equal(button(card, name).disabled, true, name);
  typeInto(notesIn(card), "fine");
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  const v = verdictOf(app, "tmp/review/1.verdict.json");
  assert.equal("files" in v, false);
  assert.equal(v.notes, "fine");
});

// Adversarial where: an overlapping newer request leaves the older card
// beside it (only a request with the same first file replaces), or a request
// sharing no file replaces a live review.
test("a newer request listing any file of an older one replaces it, and one listing none leaves it", async () => {
  const { app, plugin } = await loaded({
    "spec.md": "x", "plan.md": "x", "detail.md": "x", "study.md": "x",
    "tmp/review/1.request.json": req("1", "spec.md", { files: filesOf(["spec.md", "plan.md"]) }),
    "tmp/review/2.request.json": req("2", "study.md", { files: filesOf(["study.md", "plan.md"]) }),
    "tmp/review/3.request.json": req("3", "detail.md", { files: filesOf(["detail.md"]) }) });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await plugin.handler({ request: "tmp/review/2.request.json" });
  assert.deepEqual(cardIds(app), ["2"], "the shared file was second in both lists");
  assert.deepEqual([...plugin.pending.keys()], ["2"]);
  await plugin.handler({ request: "tmp/review/3.request.json" });
  assert.deepEqual(cardIds(app), ["3", "2"]);
});

// Adversarial where: a bar says the position the walk is at instead of the
// file's place in the list, drops the question, or sits on only the first file.
test("each listed file carries a bar reading Review: question, file i of n, and an outside file carries none", async () => {
  const { app } = await openSet({ title: "Spec set", files: filesOf(SET.slice(0, 3), WHY) });
  const barOf = (leaf) => { const b = barIn(leaf); return b ? b.all().map((e) => e.text).join("") : null; };
  const first = app.leaves[0];
  assert.match(barOf(first), /Review: Spec set, file 1 of 3/);
  await step(app, "Next");
  const second = app.leaves[app.leaves.length - 1];
  assert.equal(second.view.file.path, "plan.md");
  assert.match(barOf(second), /Review: Spec set, file 2 of 3/);
  assert.match(barOf(first), /Review: Spec set, file 1 of 3/, "the walk's position does not change the first file's bar");
  show(app, first, "elsewhere.md");
  assert.equal(barIn(first), null);
});

// Adversarial where: a rename drops the walk's mark or note for the listed
// file (leaving it unread and unnoted under the new path), marks a renamed
// unread file read, or the answer names the old path.
test("a renamed listed file keeps its mark and note under the new path", async () => {
  const { app } = await openSet();
  await goToRow(app, 1);
  typeInto(notesIn(cardFor(app, "1")), "reorder");
  for (const [from, to] of [["plan.md", "plan2.md"], ["study.md", "study2.md"]]) {
    app.store.set(to, app.store.get(from));
    app.store.delete(from);
    app.listeners.rename({ path: to }, from);
  }
  const rows = rowsIn(cardFor(app, "1"));
  assert.deepEqual(marks(app), ["read", "read", "unread", "unread"]);
  assert.match(textOf(rows[1]), /\b1 note\b/);
  await goToRow(app, 1);
  assert.equal(app.active.path, "plan2.md");
  assert.equal(notesIn(cardFor(app, "1")).value, "reorder");
  await decide(app, 1, "Approve");
  assert.deepEqual(partialOf(app, 1).files, [{ file: "plan2.md", read: true, verdict: "approved", index: 1, note: "reorder" }]);
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  assert.deepEqual(partialOf(app, 0).files, [
    { file: "spec.md", read: true, verdict: "approved", index: 0 },
    { file: "detail.md", read: false, verdict: "approved", index: 2 },
    { file: "study2.md", read: false, verdict: "approved", index: 3 },
  ]);
});

// Adversarial where: an answer click waiting on the save of a later file's
// editor writes a verdict for a review withdrawn meanwhile.
test("a four-file review withdrawn while an editor is saving gets no answer", async () => {
  const { app, plugin } = await openSet();
  await step(app, "Next");
  const held = gate();
  const planLeaf = app.leaves.find((l) => l.view.file && l.view.file.path === "plan.md");
  planLeaf.view.save = () => held.wait;
  const pending = click(cardBtn(app, "1", "Approve"));
  app.store.delete("tmp/review/1.request.json");
  await plugin.recheck();
  assert.equal(cardFor(app, "1"), undefined);
  held.release();
  await pending;
  assert.equal(app.store.has("tmp/review/1.verdict.json"), false);
  assert.ok(!notices.some((n) => /sent to Claude/.test(n)));
});

// ---- post-build probes: branches the panel implementation introduced ----

// Adversarial where: the card's keydown handler steps on a modified arrow
// (Alt+Left is Obsidian's "navigate back" hotkey, Shift+Right selects), or on
// an arrow pressed inside either note field, so a keystroke meant for the
// editor or the text moves the walk.
test("arrow keys with a modifier, or typed inside a note field, do not move the walk", async () => {
  const { app } = await openSet();
  show(app, app.leaves[0], "elsewhere.md");
  const card = cardFor(app, "1");
  const at = () => positionOf(cardFor(app, "1"));
  const rows = [
    { name: "ArrowRight in the file note", el: notesIn(card), mods: {} },
    { name: "ArrowRight in the On this file note", el: fileNoteIn(card), mods: {} },
    { name: "Alt+ArrowRight on the card", el: card, mods: { altKey: true } },
    { name: "Ctrl+ArrowRight on the card", el: card, mods: { ctrlKey: true } },
    { name: "Meta+ArrowRight on the card", el: card, mods: { metaKey: true } },
    { name: "Shift+ArrowRight on the card", el: card, mods: { shiftKey: true } },
  ];
  for (const row of rows) {
    row.el.tagName = row.el.tag.toUpperCase();
    for (let n = row.el; n; n = n.parent) {
      for (const fn of [n.onkeydown, ...(n.handlers.keydown || [])].filter(Boolean)) {
        fn.call(n, { key: "ArrowRight", target: row.el, preventDefault() {}, stopPropagation() {}, ...row.mods });
      }
    }
    await sleep();
    assert.equal(at(), "File 1 of 4", row.name);
  }
});

// Adversarial where: a card rebuilt because an outside file came into view
// loses the note typed on the current listed file, or shows the previous
// file's note after the walk has moved, so the answer carries a stale note.
test("a note typed on a listed file survives an outside file coming into view and the walk moving on and back", async () => {
  const { app } = await openSet();
  await goToRow(app, 2);
  typeInto(notesIn(cardFor(app, "1")), "detail needs a table");
  show(app, app.leaves[0], "elsewhere.md");
  assert.equal(notesIn(cardFor(app, "1")).value, "detail needs a table");
  await goToRow(app, 0);
  assert.equal(notesIn(cardFor(app, "1")).value, "", "the first file has no note");
  await goToRow(app, 2);
  assert.equal(notesIn(cardFor(app, "1")).value, "detail needs a table");
  await decide(app, 2, "Needs changes");
  assert.deepEqual(partialOf(app, 2).files.map((f) => [f.verdict, f.note]), [["changes", "detail needs a table"]]);
});

// Adversarial where: a request for the same id rewritten with a shorter file
// list keeps the walk index or note field of the old list, so the note field
// shows (and writes to) a file that is no longer in the review.
test("the same request id rewritten with fewer files redraws the walk on the first file and drops the removed files from the answer", async () => {
  const { app, plugin } = await openSet();
  await goToRow(app, 3);
  typeInto(notesIn(cardFor(app, "1")), "study note");
  app.store.set("tmp/review/1.request.json", req("1", SET[0], { files: filesOf(SET.slice(0, 2), WHY.slice(0, 2)), project: "orchard" }));
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await sleep();
  const card = cardFor(app, "1");
  assert.equal(positionOf(card), "File 1 of 2");
  assert.equal(rowsIn(card).length, 2);
  assert.equal(notesIn(card).value, "");
  typeInto(notesIn(card), "spec note");
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  assert.deepEqual(partialOf(app, 1).files.map((f) => f.file), ["plan.md"], "Approve all passes over the row with a note");
  await decide(app, 0, "Approve");
  const v = partialOf(app, 0);
  assert.deepEqual(v.files.map((f) => f.file), ["spec.md"]);
  assert.equal(v.notes, "spec: spec note");
});

// Adversarial where: every file switch or outside-file redraw leaves the old
// card's elements attached to the panel, so cards pile up and the panel grows
// without bound.
test("repeated redraws leave one heading and one card in the panel", async () => {
  const { app } = await openSet();
  for (let k = 0; k < 25; k++) {
    show(app, app.leaves[0], k % 2 ? "elsewhere.md" : SET[k % 4]);
    await sleep();
  }
  const root = panelEl(app);
  assert.equal(root.children.length, 2);
  assert.equal(root.querySelectorAll(".compass-review-card").length, 1);
});

// ---- the card carries the mockup's hints ----

// Adversarial where: the outside-file box lacks its hint, a note padded with
// blanks reaches the answer as typed, or the footer hints are missing or shown
// on a card with nothing to step through.
test("the outside-file box, the Needs changes tooltip and the arrow-key hint read as the mockup draws them, and outside notes are trimmed in the answer", async (t) => {
  await t.test("outside-file hint and trimmed comment", async () => {
    const { app } = await openSet();
    show(app, app.leaves[0], "elsewhere.md");
    const box = thisFileIn(cardFor(app, "1"));
    assert.ok(textOf(box).includes("This file is not in the review; the note goes with your answer."));
    typeInto(fileNoteIn(cardFor(app, "1")), "  fix the date \n");
    await click(cardBtn(app, "1", "Approve all"));
    await sleep();
    assert.deepEqual(verdictOf(app, "tmp/review/1.verdict.json").comments, [{ file: "elsewhere.md", note: "fix the date" }]);
  });
  await t.test("Needs changes tooltip while disabled", async () => {
    const { app } = await openSet();
    assert.match(rowButton(app, 0, "Needs changes").title, /Asks for a note on this file first/);
    typeInto(rowNoteIn(cardFor(app, "1"), 0), "x");
    assert.equal(rowButton(app, 0, "Needs changes").title, "");
  });
  await t.test("arrow-key hint on a walk of several files only", async () => {
    const { app } = await openSet();
    assert.ok(textOf(cardFor(app, "1")).includes("Left and right arrow keys move between files when this card has focus."));
    const one = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
    await one.plugin.handler({ request: "tmp/review/1.request.json" });
    assert.ok(!textOf(cardFor(one.app, "1")).includes("arrow keys"));
  });
});

// Adversarial where: the card says nothing about what Project and Session mean.
test("a card explains what Project and Session are", async () => {
  const { app } = await openSet();
  assert.ok(textOf(cardFor(app, "1")).includes("Project is the folder holding the vault. Session is the first six characters of the Claude Code session id."));
});

// ---- edits come from the editor-change event alone ----

// Fires the event Obsidian raises when the human types in an editor: the editor
// first, then an info object whose `file` is the document being edited.
const typedIn = (app, p) => {
  const fn = app.wsListeners["editor-change"];
  assert.ok(fn, "the plugin listens to the workspace editor-change event");
  fn({}, { file: mdFile(p) });
};
const approveBoth = async (app) => {
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  await click(cardBtn(app, "2", "Approve all"));
  await sleep();
};

// Adversarial where: a write from a script or from Compass, which reaches the
// plugin as a file-changed (modify) event with no editor-change event, is
// listed as the human's edit, in the feedback list, in the answer's `edited`,
// or by enabling Needs changes.
test("a file-changed event with no editor-change event lists no edit", async () => {
  const { app } = await openSet();
  await app.listeners.modify(mdFile("spec.md"));
  await app.listeners.modify(mdFile("elsewhere.md"));
  await sleep();
  assert.deepEqual(feedbackOf(cardFor(app, "1")), []);
  assert.equal(waitsForNote(rowButton(app, 3, "Needs changes")), true, "no edit stands in for the changes file's own feedback");
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  assert.deepEqual(verdictOf(app, "tmp/review/1.verdict.json").edited, []);
});

// Adversarial where: an editor-change event is credited to the wrong cards. A
// file one card lists reaches that card only, a file both list reaches both,
// and a file no card lists (which the earlier rule gave to the newest card)
// reaches none; the same file typed in twice is listed once.
test("an editor-change event lands on the cards that list the file and on no other", async (t) => {
  const rows = [
    { name: "a file only the first card lists", typed: ["spec.md"], first: ["spec.md"], second: [] },
    { name: "a file only the second card lists, typed twice", typed: ["dock-b.md", "dock-b.md"], first: [], second: ["dock-b.md"] },
    { name: "a file neither card lists", typed: ["elsewhere.md"], first: [], second: [] },
    { name: "a file both cards list", shared: true, typed: ["plan.md"], first: ["plan.md"], second: ["plan.md"] },
  ];
  for (const row of rows) {
    await t.test(row.name, async () => {
      const { app, plugin } = await openSet({}, SECOND);
      await plugin.handler({ request: "tmp/review/2.request.json" });
      // Renaming the second card's dock-b.md to plan.md leaves plan.md listed by both cards.
      if (row.shared) app.listeners.rename({ path: "plan.md" }, "dock-b.md");
      for (const p of row.typed) typedIn(app, p);
      await sleep();
      assert.deepEqual(feedbackOf(cardFor(app, "1")), row.first.map((f) => `edited: ${f}`), "first card feedback");
      assert.deepEqual(feedbackOf(cardFor(app, "2")), row.second.map((f) => `edited: ${f}`), "second card feedback");
      await approveBoth(app);
      assert.deepEqual(verdictOf(app, "tmp/review/1.verdict.json").edited, row.first);
      assert.deepEqual(verdictOf(app, "tmp/review/2.verdict.json").edited, row.second);
    });
  }
});

// Adversarial where: an editor-change event after a card's answer reopens its
// edited list or rewrites its answer, or is handed to a card still pending
// that does not list the file.
test("an editor-change event after a card's answer reaches neither its answer nor another card", async () => {
  const { app, plugin } = await openSet({}, SECOND);
  await plugin.handler({ request: "tmp/review/2.request.json" });
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  const before = app.store.get("tmp/review/1.verdict.json");
  const writes = verdictWrites(app);
  typedIn(app, "spec.md");
  typedIn(app, "elsewhere.md");
  await sleep();
  assert.equal(app.store.get("tmp/review/1.verdict.json"), before, "the written answer is unchanged");
  assert.deepEqual(writes, [], "no answer is rewritten");
  assert.deepEqual(feedbackOf(cardFor(app, "2")), [], "the pending card lists neither file");
  typedIn(app, "dock-a.md");
  await click(cardBtn(app, "2", "Approve all"));
  await sleep();
  assert.deepEqual(verdictOf(app, "tmp/review/2.verdict.json").edited, ["dock-a.md"], "a listed file still counts on the pending card");
});

// Adversarial where: an editor-change event whose info carries no file (an
// editor not backed by a file) throws, or is credited to the newest card.
test("an editor-change event with no file lists nothing and does not throw", async (t) => {
  const { app } = await openSet();
  const fn = app.wsListeners["editor-change"];
  assert.ok(fn, "the plugin listens to the workspace editor-change event");
  for (const info of [undefined, null, {}, { file: null }]) {
    await t.test(`info ${JSON.stringify(info)}`, () => { fn({}, info); });
  }
  assert.deepEqual(feedbackOf(cardFor(app, "1")), []);
});

// ---- stepping aside is decided per window from how each review arrived ----

// Sends a request through the link handler with the window holding or lacking
// focus at that moment, as it stands before the plugin raises it.
async function arriveByLink(plugin, id, windowHasFocus) {
  win.hasFocus = windowHasFocus;
  await plugin.handler({ request: `tmp/review/${id}.request.json` });
}
async function approve(app, id) {
  await click(cardBtn(app, id, "Approve"));
  await sleep();
}

// Adversarial where: the window's focus is read after the plugin raises it
// (always true by then), or `return` still decides a review that arrived by
// link, so a human working in the window is hidden, or one working elsewhere
// is left looking at a window that never steps aside.
test("a review arriving by link steps aside after the answer only when the window lacked focus on arrival, whatever `return` says", async () => {
  const rows = [
    { name: "focused with return true", focus: true, ret: true, aside: 0 },
    { name: "focused with return false", focus: true, ret: false, aside: 0 },
    { name: "unfocused with return true", focus: false, ret: true, aside: 1 },
    { name: "unfocused with return false", focus: false, ret: false, aside: 1 },
    { name: "unfocused with no return field", focus: false, ret: undefined, aside: 1 },
    { name: "focused with no return field", focus: true, ret: undefined, aside: 0 },
  ];
  for (const row of rows) {
    win.minimized = 0;
    const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md", { return: row.ret }) });
    await arriveByLink(plugin, "1", row.focus);
    assert.equal(win.minimized, 0, `${row.name}: nothing steps aside before the answer`);
    await approve(app, "1");
    assert.equal(win.minimized, row.aside, row.name);
  }
});

// Adversarial where: the window is left in front forever, or hidden on every
// later answer, because the arrival record survives a step aside; or a focused
// arrival is stepped aside for on account of an earlier unfocused review that
// was already stepped aside for.
test("the arrival record is spent by a step aside, so a later focused review leaves the window in front", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "c.md": "z",
    "tmp/review/1.request.json": req("1", "a.md"),
    "tmp/review/2.request.json": req("2", "b.md"),
    "tmp/review/3.request.json": req("3", "c.md"),
  });
  await arriveByLink(plugin, "1", false);
  await approve(app, "1");
  assert.equal(win.minimized, 1, "the unfocused review stepped aside");
  await arriveByLink(plugin, "2", true);
  await approve(app, "2");
  assert.equal(win.minimized, 1, "the focused review after it leaves the window in front");
  await arriveByLink(plugin, "3", false);
  await approve(app, "3");
  assert.equal(win.minimized, 2, "a later unfocused review steps aside again");
});

// Adversarial where: stepping aside fires after the first of two answers, or
// the last answered card alone decides it, so a focused review answered last
// hides an unfocused one answered first (or the reverse).
test("with two cards the window steps aside only after the second answer, and only if either arrived without focus", async () => {
  const rows = [
    { name: "both unfocused", first: false, second: false, aside: 1 },
    { name: "first unfocused, second focused", first: false, second: true, aside: 1 },
    { name: "first focused, second unfocused", first: true, second: false, aside: 1 },
    { name: "both focused", first: true, second: true, aside: 0 },
  ];
  for (const row of rows) {
    win.minimized = 0;
    const { app, plugin } = await loaded({
      "a.md": "x", "b.md": "y",
      "tmp/review/1.request.json": req("1", "a.md", { return: !row.first }),
      "tmp/review/2.request.json": req("2", "b.md", { return: !row.second }),
    });
    await arriveByLink(plugin, "1", row.first);
    await arriveByLink(plugin, "2", row.second);
    await approve(app, "1");
    assert.equal(win.minimized, 0, `${row.name}: a review is still pending after the first answer`);
    await approve(app, "2");
    assert.equal(win.minimized, row.aside, `${row.name}: after the second answer`);
  }
});

// Adversarial where: the order of answering matters, so answering the
// unfocused card first and the focused card last (or the reverse) gives a
// different outcome from the same two arrivals.
test("two cards answered in either order give the same step aside", async () => {
  for (const order of [["1", "2"], ["2", "1"]]) {
    win.minimized = 0;
    const { app, plugin } = await loaded({
      "a.md": "x", "b.md": "y",
      "tmp/review/1.request.json": req("1", "a.md"),
      "tmp/review/2.request.json": req("2", "b.md"),
    });
    await arriveByLink(plugin, "1", false);
    await arriveByLink(plugin, "2", true);
    await approve(app, order[0]);
    assert.equal(win.minimized, 0, `order ${order}: one review still pending`);
    await approve(app, order[1]);
    assert.equal(win.minimized, 1, `order ${order}: after both answers`);
  }
});

// Adversarial where: a review found by the start-up scan has no arrival to
// measure, so the plugin reads the window's focus at answer time (or treats
// it as unfocused) instead of following the request's `return`.
test("a review found at start-up follows the request's `return`, whatever the window's focus", async () => {
  const rows = [
    { name: "return true, window focused", ret: true, focus: true, aside: 1 },
    { name: "return true, window unfocused", ret: true, focus: false, aside: 1 },
    { name: "return false, window focused", ret: false, focus: true, aside: 0 },
    { name: "return false, window unfocused", ret: false, focus: false, aside: 0 },
  ];
  for (const row of rows) {
    win.minimized = 0;
    const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md", { return: row.ret }) });
    win.hasFocus = row.focus;
    await app.workspace.ready();
    await sleep();
    await plugin.openPanel();
    await approve(app, "1");
    assert.equal(win.minimized, row.aside, row.name);
  }
});

// Adversarial where: a review the start-up scan already tracked is skipped
// when its link then arrives, so the arrival's focus is never recorded and
// `return` keeps deciding.
test("a link for a review the start-up scan already tracked records its own arrival", async () => {
  const rows = [
    { name: "return true, arrived focused", ret: true, focus: true, aside: 0 },
    { name: "return false, arrived unfocused", ret: false, focus: false, aside: 1 },
  ];
  for (const row of rows) {
    win.minimized = 0;
    const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md", { return: row.ret }) });
    await app.workspace.ready();
    await sleep();
    assert.deepEqual([...plugin.pending.keys()], ["1"], `${row.name}: tracked at start-up`);
    await arriveByLink(plugin, "1", row.focus);
    await approve(app, "1");
    assert.equal(win.minimized, row.aside, row.name);
  }
});

// Adversarial where: a start-up review pending beside a focused link review is
// decided by the link review's focus alone, so the start-up review's `return`
// is lost, or is applied when it said false.
test("a start-up review pending beside a focused link review steps aside only when the start-up review asked for return", async () => {
  const rows = [
    { name: "start-up return true", ret: true, aside: 1 },
    { name: "start-up return false", ret: false, aside: 0 },
  ];
  for (const row of rows) {
    win.minimized = 0;
    const { app, plugin } = await loaded({
      "a.md": "x", "b.md": "y",
      "tmp/review/1.request.json": req("1", "a.md", { return: row.ret }),
    });
    await app.workspace.ready();
    await sleep();
    app.store.set("tmp/review/2.request.json", req("2", "b.md", { return: false }));
    await arriveByLink(plugin, "2", true);
    await approve(app, "2");
    assert.equal(win.minimized, 0, `${row.name}: the start-up review is still pending`);
    await approve(app, "1");
    assert.equal(win.minimized, row.aside, `${row.name}: after the start-up review is answered`);
  }
});

// Adversarial where: an unfocused review answered while a second card is still
// pending leaves its step-aside debt behind when that second card is withdrawn
// (the terminal answered), so a focused review that arrives and is answered
// later hides the window although nothing about it arrived unfocused.
test("a step-aside debt does not outlive a withdrawn card into a later focused review", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "b.md": "y", "c.md": "z",
    "tmp/review/1.request.json": req("1", "a.md"),
    "tmp/review/2.request.json": req("2", "b.md"),
    "tmp/review/3.request.json": req("3", "c.md"),
  });
  await arriveByLink(plugin, "1", false);
  await arriveByLink(plugin, "2", true);
  await approve(app, "1");
  app.store.delete("tmp/review/2.request.json");
  await plugin.recheck();
  assert.equal(plugin.pending.size, 0, "the withdrawn card is gone");
  await arriveByLink(plugin, "3", true);
  await approve(app, "3");
  assert.equal(win.minimized, 0, "the focused review leaves the window in front");
});

// ---- the Compass view panel and the plan board ----
//
// The view panel is a second right-sidebar view, `compass-view-panel`, opened
// by `plugin.openViewPanel()`. It follows the active file and draws the view
// that the file's `type:` property picks. The plan board is the view for
// `type: plan`. Pure functions are static exports of main.js:
//
//   CompassReview.parsePlanTasks(text)   -> [{ id, title, wave, status, dependsOn, line }]
//   CompassReview.parsePlanChoices(text) -> [{ choice, answer, line }]
//   CompassReview.viewFor(text)          -> "plan" | null
//   CompassReview.choiceNoteLines(choices, answers) -> string[]
//   CompassReview.joinChoiceNote(note, lines)       -> string
//
// DOM the board draws, read by these tests (the panel content is
// `view.containerEl.children[1]`):
//   .compass-view-note      the one plain line for a type with no view
//   .compass-plan-board     the board root, one per plan in view
//   tr.compass-task-row     one per task, dataset.id and dataset.status, five td
//                           cells: id, task, wave, status, depends on
//   .compass-graph-node     one per task, dataset.id and dataset.status
//   .compass-graph-edge     one per dependency, dataset.from and dataset.to
//   tr.compass-choice-row   one per row of the choices table while a review of
//                           the plan is pending, dataset.choice, with an Agree
//                           button, a Change button and a note textarea
// A click on a row's first cell, or on a graph node, opens the plan with
// eState.line at the task line (0-based, as Obsidian takes it).

const VIEW_TYPE = "compass-view-panel";
const fixture = (name) => fs.readFileSync(path.join(__dirname, "fixtures", name), "utf8").replace(/\r\n/g, "\n");
const PLAN_24 = fixture("PLAN-024.md");
const PLAN_25 = fixture("PLAN-025.md");
const P24 = ".compass/plans/PLAN-024-garden-plans-are-visual.md";
const settle = async () => { await sleep(); await sleep(); };
const viewEl = (app) => { const v = viewOfType(app, VIEW_TYPE); return v ? v.containerEl.children[1] : null; };
const openDoc = async (app, p) => { await app.workspace.getLeaf().openFile(mdFile(p)); await settle(); };
const cellsOf = (row) => row.children.filter((c) => c.tag === "td");
const taskRows = (app) => viewEl(app).querySelectorAll(".compass-task-row");
const choiceRows = (app) => viewEl(app).querySelectorAll(".compass-choice-row");
const choiceRow = (app, name) => choiceRows(app).find((r) => r.dataset.choice === name);
const choiceButtons = (app) => viewEl(app).all().filter((e) => e.tag === "button" && (e.text === "Agree" || e.text === "Change"));

// A click on an element reaches the handlers of it and of its ancestors.
async function clickOn(el) {
  let fired = 0;
  for (let n = el; n; n = n.parent) {
    for (const fn of [n.onclick, ...(n.handlers.click || [])].filter((f) => typeof f === "function")) {
      fired++;
      await fn.call(n, { target: el, preventDefault() {}, stopPropagation() {} });
    }
  }
  assert.ok(fired, `nothing reacts to a click on <${el.tag}> "${el.text}"`);
}

// [task number, wave or null, status, dependency numbers, 1-based line in the fixture]
const T = (n, wave, status, deps, line) => ({ id: `TASK-${n}`, wave, status, dependsOn: deps.map((d) => `TASK-${d}`), line });
const EXPECT_24 = [
  T(189, 1, "done", [], 112), T(190, 1, "done", [189], 115), T(191, 1, "done", [189], 118), T(192, 1, "done", [189], 121),
  T(193, 1, "done", [192], 124), T(194, 1, "done", [], 127), T(195, 1, "done", [194], 130), T(196, 1, "done", [194], 133),
  T(198, 2, "done", [], 143), T(199, 2, "done", [], 146), T(200, 2, "done", [198], 149), T(225, 2, "done", [], 152),
  T(201, 2, "done", [199], 155), T(226, 3, "done", [], 163),
  T(202, 4, "ready", [], 171), T(206, 4, "waiting", [202], 174), T(227, 4, "waiting", [206], 177),
  T(228, 4, "waiting", [227], 180), T(203, 4, "waiting", [228], 183), T(204, 4, "ready", [], 186),
  T(197, null, "done", [], 194), T(207, null, "later", [], 195), T(205, null, "later", [], 196),
];
const EXPECT_25 = [
  T(208, 1, "done", [], 99), T(209, 1, "done", [208], 102), T(210, 1, "done", [], 105), T(211, 1, "done", [], 108),
  T(212, 1, "done", [], 111), T(213, 2, "done", [], 121), T(214, 2, "done", [213], 124), T(215, 2, "done", [214], 127),
  T(217, 2, "done", [], 130), T(218, 2, "done", [213, 214, 215, 217], 133), T(219, 2, "done", [218], 136),
  T(220, 3, "done", [], 146), T(221, 3, "done", [], 149), T(222, 4, "done", [], 159), T(223, 4, "done", [], 162),
  T(224, 4, "done", [222, 223], 165),
];
const shape = (tasks) => tasks.map(({ id, wave, status, dependsOn, line }) => ({ id, wave, status, dependsOn, line }));

// Adversarial where: the parser reads the task lines quoted in a fence or
// repeated under a `## Wave N elaborated` heading (PLAN-024 and PLAN-025 both
// quote their sketches there), harvests TASK ids out of a depends_on
// parenthetical ("none (PLAN-021 TASK-163 also edits...)"), mixes up the
// wave of a task, loses the line a click must open, or calls a task whose
// parents are unfinished "ready".
test("parsePlanTasks reads every task line of PLAN-024 and PLAN-025 with its wave, status, depends_on and line", async (t) => {
  await t.test("PLAN-024: 23 tasks, 4 quoted sketches under Wave 4 elaborated skipped", () => {
    assert.deepEqual(shape(CompassReview.parsePlanTasks(PLAN_24)), EXPECT_24);
  });
  await t.test("PLAN-025: 16 tasks, 5 indented lines under Wave 3 and Wave 4 elaborated skipped", () => {
    assert.deepEqual(shape(CompassReview.parsePlanTasks(PLAN_25)), EXPECT_25);
  });
  await t.test("a task's title carries no metadata", () => {
    for (const task of [...CompassReview.parsePlanTasks(PLAN_24), ...CompassReview.parsePlanTasks(PLAN_25)]) {
      assert.ok(task.title.length > 0, `${task.id} has a title`);
      assert.doesNotMatch(task.title, / - (complexity|files|depends_on|decisions|lessons|commit-upfront):/, `${task.id} title`);
    }
  });
});

// Adversarial where: a skip region ends at the wrong heading (a `###` inside
// an elaborated section reopens parsing, or the section never ends), a tilde
// fence is not a fence, TASK-1 and TASK-12 are confused by prefix, or a task
// with one finished parent and one open parent is called ready.
test("parsePlanTasks skips fences and elaborated sections exactly, and derives status from the checkbox, the Later section and the parents", () => {
  const text = [
    "---", 'title: "S"', "type: plan", "---", "",
    "# S", "", "## Phases", "",
    "### Wave 1 (detailed): first", "",
    "- [x] TASK-1: Base - complexity: S, depends_on: none, files: [a]",
    "- [ ] TASK-12: Twelve - complexity: S, depends_on: TASK-1, files: [a]",
    "- [ ] TASK-13: Thirteen - complexity: S, depends_on: TASK-12 (TASK-1 also edits a), files: [a]",
    "- [ ] TASK-14: Two parents - complexity: S, depends_on: TASK-1, TASK-12, files: [a]",
    "",
    "```markdown",
    "- [ ] TASK-90: inside a backtick fence - depends_on: none",
    "```",
    "~~~",
    "- [ ] TASK-91: inside a tilde fence",
    "~~~",
    "- [ ] TASK-15: After the fences - files: [a]",
    "",
    "## Wave 1 elaborated", "",
    "- [ ] TASK-92: sketch quoted in the elaboration - depends_on: none",
    "### A sub-heading inside the elaboration", "",
    "- [ ] TASK-93: still elaboration",
    "",
    "## Later (intent only)", "",
    "- [ ] TASK-16: Intent - files: [b]",
    "- [x] TASK-17: Done early - files: [b]",
  ].join("\n");
  const got = CompassReview.parsePlanTasks(text).map(({ id, wave, status, dependsOn }) => ({ id, wave, status, dependsOn }));
  assert.deepEqual(got, [
    { id: "TASK-1", wave: 1, status: "done", dependsOn: [] },
    { id: "TASK-12", wave: 1, status: "ready", dependsOn: ["TASK-1"] },
    { id: "TASK-13", wave: 1, status: "waiting", dependsOn: ["TASK-12"] },
    { id: "TASK-14", wave: 1, status: "waiting", dependsOn: ["TASK-1", "TASK-12"] },
    { id: "TASK-15", wave: 1, status: "ready", dependsOn: [] },
    { id: "TASK-16", wave: null, status: "later", dependsOn: [] },
    { id: "TASK-17", wave: null, status: "done", dependsOn: [] },
  ]);
});

// Adversarial where: the choices table is taken to be any table (a decoy
// above it, or one inside a fence), a `|` inside a code span splits a cell,
// or the header and separator rows come back as choices.
test("parsePlanChoices reads the Choice table of PLAN-024 and PLAN-025 and ignores other tables, fenced tables and pipes inside code spans", async (t) => {
  await t.test("PLAN-024: fifteen rows in table order", () => {
    const got = CompassReview.parsePlanChoices(PLAN_24);
    assert.deepEqual(got.map((c) => c.choice), [
      "Harvest charts", "Warnings in coloured boxes", "Bed notes in place", "Job table", "Plot map", "Printable sheet",
      "Plant names", "Watch face", "Lowest phone OS version", "Where views live", "Chart format",
      "Chart library loading", "Data that is not plans", "Views", "How much a view may do",
    ]);
    const table = got.find((c) => c.choice === "Job table");
    assert.equal(table.answer, "drawn by the app from the job lines, never written into the plan file");
    assert.equal(table.line, 84);
  });
  await t.test("PLAN-025: fifteen rows, first and last", () => {
    const got = CompassReview.parsePlanChoices(PLAN_25);
    assert.equal(got.length, 15);
    assert.equal(got[0].choice, "Several beds");
    assert.equal(got[0].line, 67);
    assert.equal(got[14].choice, "Quiet hours on tablets");
  });
  await t.test("decoy table, fenced table, and a pipe inside a code span", () => {
    const lines = [
      "---", "type: plan", "---", "",
      "| Name | Value |", "| --- | --- |", "| not a choice | decoy |", "",
      "```markdown", "| Choice | Answer |", "| --- | --- |", "| fenced choice | no |", "```", "",
      "| Choice | The plan's answer (recommended) |", "| --- | --- |",
      "| Plain | one |",
      "| Pipes | run `a | b` or `c` here |",
      "| Last | end |",
      "", "Closing prose.",
    ];
    const got = CompassReview.parsePlanChoices(lines.join("\n"));
    assert.deepEqual(got, [
      { choice: "Plain", answer: "one", line: lines.indexOf("| Plain | one |") + 1 },
      { choice: "Pipes", answer: "run `a | b` or `c` here", line: lines.indexOf("| Pipes | run `a | b` or `c` here |") + 1 },
      { choice: "Last", answer: "end", line: lines.indexOf("| Last | end |") + 1 },
    ]);
  });
});

// Adversarial where: the picker reads `type:` out of the body, a nested or
// longer key, or a longer value (`planning`), fails on a quoted value, or
// invents a view for a file with no type.
test("viewFor picks the plan view from the type property alone and no view otherwise", () => {
  const rows = [
    ["plain type", "---\ntype: plan\n---\n# x\n", "plan"],
    ["quoted value among other properties", '---\ntitle: "A"\ntype: "plan"\nstatus: draft\n---\n', "plan"],
    ["trailing spaces", "---\ntype: plan   \n---\n", "plan"],
    ["no frontmatter", "# Notes\n", null],
    ["empty file", "", null],
    ["frontmatter with no type", "---\ntitle: x\n---\n", null],
    ["type line in the body after the frontmatter", "---\ntitle: x\n---\n\ntype: plan\n", null],
    ["type line in a file with no frontmatter", "# Notes\n\ntype: plan\n", null],
    ["a longer key ending in type", "---\nsubtype: plan\n---\n", null],
    ["a longer value starting with plan", "---\ntype: planning\n---\n", null],
    ["a type that has no view", "---\ntype: lesson\n---\n", null],
  ];
  for (const [name, text, want] of rows) assert.equal(CompassReview.viewFor(text), want, name);
});

// Adversarial where: Agree adds a line (the mockup added "Note on" lines for
// agreed rows), lines come out in click order instead of table order, an
// answer for a row the plan no longer has invents a line, or a multi-line
// note breaks the one-line-per-choice shape.
test("choiceNoteLines gives one line per changed choice and none for Agree, unanswered or vanished rows", () => {
  const choices = [
    { choice: "A", answer: "a", line: 10 }, { choice: "B", answer: "b", line: 11 },
    { choice: "C", answer: "c", line: 12 }, { choice: "D", answer: "d", line: 13 },
  ];
  const agree = (note = "") => ({ state: "agree", note });
  const change = (note) => ({ state: "change", note });
  const rows = [
    ["no answers", {}, []],
    ["Agree on every choice, one with a stray note", { A: agree(), B: agree("looks fine"), C: agree(), D: agree() }, []],
    ["one Change", { A: agree(), B: change("reword it") }, ["B: reword it"]],
    ["table order, not answer order", { D: change("n4"), B: change("n2") }, ["B: n2", "D: n4"]],
    ["an answer for a row the plan does not have", { B: change("n2"), Z: change("gone") }, ["B: n2"]],
  ];
  for (const [name, answers, want] of rows) assert.deepEqual(CompassReview.choiceNoteLines(choices, answers), want, name);
  const multi = CompassReview.choiceNoteLines(choices, { C: change("first part\nsecond part") });
  assert.equal(multi.length, 1);
  assert.doesNotMatch(multi[0], /\n/);
  assert.match(multi[0], /^C: first part\s+second part$/);
});

// Adversarial where: the lines replace the typed note instead of joining it,
// a blank line or leading newline appears when the note or the lines are
// empty, or a note with no lines is altered.
test("joinChoiceNote appends the lines to the review's note on their own lines", () => {
  const rows = [
    ["note and no lines", "overall", [], "overall"],
    ["no note and lines", "", ["A: x"], "A: x"],
    ["note and two lines", "overall", ["A: x", "B: y"], "overall\nA: x\nB: y"],
    ["neither", "", [], ""],
  ];
  for (const [name, note, lines, want] of rows) assert.equal(CompassReview.joinChoiceNote(note, lines), want, name);
});

// Adversarial where: the panel is a second copy of the review panel, opening
// it opens the review panel too, or each call adds another panel.
test("openViewPanel registers its own view type, reveals one panel in the right sidebar and opens no review panel", async () => {
  const { app, plugin } = await loaded({});
  assert.equal(typeof app.viewFactories[VIEW_TYPE], "function", "view type registered");
  await plugin.openViewPanel();
  await plugin.openViewPanel();
  const leaves = app.panelLeaves.filter((l) => l.view && l.view.getViewType() === VIEW_TYPE);
  assert.equal(leaves.length, 1);
  assert.ok(app.revealed.includes(leaves[0]), "panel revealed");
  assert.equal(viewOfType(app, "compass-review-panel"), null);
});

// Adversarial where: the panel draws once for the file open at the start and
// never follows, leaves the previous board under a file with another type,
// draws a board for a plan-looking line in a body, or stacks a second board
// on a return to the plan.
test("the panel follows the open document: board for a plan, one plain line for a type with no view, no board for a file with no type", async () => {
  const { app, plugin } = await loaded({
    [P24]: PLAN_24,
    "lesson.md": "---\ntype: lesson\ntitle: L\n---\nbody\n",
    "notes.md": "# Plain notes\n",
    "body-type.md": "# Heading\n\ntype: plan\n",
  });
  await openDoc(app, P24);
  await plugin.openViewPanel();
  await settle();
  assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 1, "board for the plan open at start");

  await openDoc(app, "lesson.md");
  assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 0, "no stale board under a lesson");
  const notes = viewEl(app).querySelectorAll(".compass-view-note");
  assert.equal(notes.length, 1);
  assert.match(notes[0].text, /lesson/);

  for (const name of ["notes.md", "body-type.md"]) {
    await openDoc(app, name);
    assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 0, `${name}: no board`);
    assert.equal(viewEl(app).querySelectorAll(".compass-task-row").length, 0, `${name}: no task rows`);
  }

  await openDoc(app, P24);
  assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 1, "board returns once");
  assert.equal(viewEl(app).querySelectorAll(".compass-task-row").length, EXPECT_24.length, "one table, not two");
});

// Adversarial where: the table or graph draws fewer tasks than the plan holds
// (fenced or elaborated lines mishandled), a wrong status colors a node, a
// parenthetical's TASK ids become dependency edges, or the dependency column
// lists a different task than the graph draws.
test("the plan board draws PLAN-024's task table and its dependency graph colored by status", async () => {
  const { app, plugin } = await loaded({ [P24]: PLAN_24 });
  await openDoc(app, P24);
  await plugin.openViewPanel();
  await settle();

  const rows = taskRows(app);
  assert.deepEqual(rows.map((r) => r.dataset.id), EXPECT_24.map((t) => t.id));
  assert.deepEqual(rows.map((r) => r.dataset.status), EXPECT_24.map((t) => t.status));
  rows.forEach((row, i) => {
    const want = EXPECT_24[i];
    const cells = cellsOf(row).map((c) => textOf(c));
    assert.equal(cells.length, 5, `${want.id}: id, task, wave, status, depends on`);
    assert.equal(cells[0].trim(), want.id);
    assert.ok(cells[1].trim().length > 0, `${want.id}: task text`);
    assert.doesNotMatch(cells[1], / - (complexity|files|depends_on|decisions|lessons|commit-upfront):/, `${want.id}: no metadata in the task text`);
    if (want.wave !== null) assert.match(cells[2], new RegExp(`\\b${want.wave}\\b`), `${want.id}: wave`);
    assert.deepEqual(cells[4].match(/TASK-\d+/g) || [], want.dependsOn, `${want.id}: depends on`);
  });

  const nodes = viewEl(app).querySelectorAll(".compass-graph-node");
  assert.deepEqual(nodes.map((n) => n.dataset.id), EXPECT_24.map((t) => t.id));
  assert.deepEqual(nodes.map((n) => n.dataset.status), EXPECT_24.map((t) => t.status));
  const edges = viewEl(app).querySelectorAll(".compass-graph-edge").map((e) => `${e.dataset.from}>${e.dataset.to}`).sort();
  const wantEdges = EXPECT_24.flatMap((t) => t.dependsOn.map((d) => `${d}>${t.id}`)).sort();
  assert.equal(wantEdges.length, 12);
  assert.deepEqual(edges, wantEdges);
});

// Adversarial where: a click opens the file at the wrong line (0-based and
// 1-based mixed up), opens a different task's line, opens nothing from the
// graph while the table works (or the reverse), or opens the file twice.
test("a click on a task row or a graph node opens the plan at that task's line", async () => {
  const { app, plugin } = await loaded({ [P24]: PLAN_24 });
  await openDoc(app, P24);
  await plugin.openViewPanel();
  await settle();
  const rowFor = (id) => taskRows(app).find((r) => r.dataset.id === id);
  const nodeFor = (id) => viewEl(app).querySelectorAll(".compass-graph-node").find((n) => n.dataset.id === id);
  const targets = [
    ["row of TASK-206", () => cellsOf(rowFor("TASK-206"))[0], 174],
    ["graph node of TASK-203", () => nodeFor("TASK-203"), 183],
    ["row of TASK-189, the first task", () => cellsOf(rowFor("TASK-189"))[0], 112],
  ];
  for (const [name, pick, line] of targets) {
    const before = app.opened.length;
    await clickOn(pick());
    await settle();
    assert.equal(app.opened.length, before + 1, `${name}: one file opened`);
    const last = app.opened[app.opened.length - 1];
    assert.equal(last.path, P24, name);
    assert.equal(last.state && last.state.eState && last.state.eState.line, line - 1, `${name}: 0-based line`);
  }
});

// A pending review of the plan, and the view panel open on it, in either order.
async function pendingPlan(order, planText = PLAN_24) {
  const request = "tmp/review/1.request.json";
  const r = await loaded({ [P24]: planText, "lesson.md": "---\ntype: lesson\n---\nx\n", [request]: req("1", P24) });
  if (order === "panel-first") {
    await openDoc(r.app, P24);
    await r.plugin.openViewPanel();
    await settle();
    await r.plugin.handler({ request });
  } else {
    await r.plugin.handler({ request });
    await r.plugin.openViewPanel();
  }
  await settle();
  return r;
}
const verdictNotes = (app) => verdictOf(app, "tmp/review/1.verdict.json").notes;
const answerChange = async (app, name, note) => {
  await click(button(choiceRow(app, name), "Change"));
  typeInto(choiceRow(app, name).all().find((e) => e.tag === "textarea"), note);
};

// Adversarial where: the choices rows take no answers or show them with no
// review pending, the controls appear only when the review arrives before the
// panel (or only after), or they stay after the review is answered.
test("each choice row takes Agree or Change only while a review of this plan is pending", async (t) => {
  for (const order of ["review-first", "panel-first"]) {
    await t.test(`${order}: fifteen rows, each with Agree, Change; gone after the answer`, async () => {
      const { app } = await pendingPlan(order);
      assert.equal(choiceRows(app).length, 15);
      for (const row of choiceRows(app)) {
        assert.ok(button(row, "Agree") && button(row, "Change"), `${row.dataset.choice}: both buttons`);
      }
      await click(cardBtn(app, "1", "Approve"));
      await settle();
      assert.equal(choiceButtons(app).length, 0, "no controls once the review is answered");
    });
  }
  await t.test("a review of another file leaves the plan's rows without controls", async () => {
    const request = "tmp/review/2.request.json";
    const { app, plugin } = await loaded({ [P24]: PLAN_24, "lesson.md": "---\ntype: lesson\n---\nx\n", [request]: req("2", "lesson.md") });
    await openDoc(app, P24);
    await plugin.openViewPanel();
    await plugin.handler({ request });
    await openDoc(app, P24);
    assert.equal(taskRows(app).length, EXPECT_24.length, "the board is drawn");
    assert.equal(choiceButtons(app).length, 0);
  });
  await t.test("no review at all", async () => {
    const { app, plugin } = await loaded({ [P24]: PLAN_24 });
    await openDoc(app, P24);
    await plugin.openViewPanel();
    await settle();
    assert.equal(choiceButtons(app).length, 0);
  });
});

// Adversarial where: the board's Change answers never reach the verdict, replace
// the typed note, land in click order, survive only until the next redraw, stay
// when the human changes their mind to Agree, or an all-Agree board adds text.
test("Change answers join the review's note as one line each, in table order, and Agree adds nothing", async (t) => {
  await t.test("two Changes answered out of table order join the typed note", async () => {
    const { app } = await pendingPlan("review-first");
    await answerChange(app, "Views", "add a diagram");
    await click(button(choiceRow(app, "Bed notes in place"), "Agree"));
    await answerChange(app, "Job table", "reword it");
    typeInto(notesIn(cardFor(app, "1")), "overall");
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "overall\nJob table: reword it\nViews: add a diagram");
  });
  await t.test("Agree on every choice adds no line", async () => {
    const { app } = await pendingPlan("review-first");
    for (const row of choiceRows(app)) await click(button(row, "Agree"));
    typeInto(notesIn(cardFor(app, "1")), "overall");
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "overall");
  });
  await t.test("a Change turned into Agree adds no line", async () => {
    const { app } = await pendingPlan("review-first");
    await answerChange(app, "Job table", "reword it");
    await click(button(choiceRow(app, "Job table"), "Agree"));
    typeInto(notesIn(cardFor(app, "1")), "overall");
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "overall");
  });
  await t.test("a Change survives the panel redrawing on workspace events", async () => {
    const { app } = await pendingPlan("panel-first");
    await answerChange(app, "Plot map", "keep the cards");
    app.wsListeners["layout-change"]();
    app.wsListeners["file-open"](mdFile(P24));
    await settle();
    typeInto(notesIn(cardFor(app, "1")), "overall");
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "overall\nPlot map: keep the cards");
  });
});

// Adversarial where: opening the board, answering its rows or clicking a task
// writes into the vault (the mockup's Mark done changed task state), even a
// rewrite that leaves the bytes the same.
test("opening the board, answering its choices and clicking a task write nothing into the vault", async () => {
  const { app, plugin } = await loaded({
    [P24]: PLAN_24,
    ".compass/specs/SPEC-1.md": "---\ntype: spec\n---\nx\n",
    ".compass/tmp/review/1.request.json": req("1", P24),
  });
  await plugin.handler({ request: ".compass/tmp/review/1.request.json" });
  const before = Object.fromEntries(app.store);
  const writes = [];
  const write = app.vault.adapter.write;
  app.vault.adapter.write = async (p, d) => { writes.push(p); return write.call(app.vault.adapter, p, d); };

  await plugin.openViewPanel();
  await settle();
  assert.equal(taskRows(app).length, EXPECT_24.length, "the board is drawn");
  await click(button(choiceRow(app, "Bed notes in place"), "Agree"));
  await answerChange(app, "Job table", "reword it");
  await clickOn(cellsOf(taskRows(app)[0])[0]);
  await settle();
  app.wsListeners["layout-change"]();
  await settle();

  assert.deepEqual(writes, []);
  assert.deepEqual(Object.fromEntries(app.store), before);
});

// ---- the view panel read against the implementation ----

const planWith = (body, head = "type: plan\ntitle: P") => `---\n${head}\n---\n# P\n\n${body}`;
const choiceTable = (...names) => `| Choice | Answer |\n|---|---|\n${names.map((n) => `| ${n} | answer |`).join("\n")}\n`;
const REQ1 = "tmp/review/1.request.json";
const countNodes = (el) => el.all().length;

// Adversarial where: a dependency cycle, a task that depends on itself or on a
// task the plan does not hold sends the layout into endless recursion, drops
// the task from the board, or leaves a task waiting on a parent that cannot
// finish.
test("cycles, self-dependencies and parents absent from the plan still draw every task", async () => {
  const body = [
    "### Wave 1",
    "- [ ] TASK-1: a - files: [x], complexity: S, depends_on: TASK-2",
    "- [ ] TASK-2: b - files: [x], complexity: S, depends_on: TASK-1",
    "- [ ] TASK-3: c - files: [x], complexity: S, depends_on: TASK-3",
    "- [ ] TASK-4: d - files: [x], complexity: S, depends_on: TASK-999",
    "- [ ] TASK-5: e - files: [x], complexity: S, depends_on: TASK-4, TASK-999",
  ].join("\n");
  const { app, plugin } = await loaded({ "p.md": planWith(body) });
  await openDoc(app, "p.md");
  await plugin.openViewPanel();
  await settle();
  const status = Object.fromEntries(taskRows(app).map((r) => [r.dataset.id, r.dataset.status]));
  assert.deepEqual(status, { "TASK-1": "waiting", "TASK-2": "waiting", "TASK-3": "waiting", "TASK-4": "ready", "TASK-5": "waiting" });
  assert.equal(viewEl(app).querySelectorAll(".compass-graph-node").length, 5);
  const edges = viewEl(app).querySelectorAll(".compass-graph-edge").map((e) => `${e.dataset.from}>${e.dataset.to}`).sort();
  assert.deepEqual(edges, ["TASK-1>TASK-2", "TASK-2>TASK-1", "TASK-3>TASK-3", "TASK-4>TASK-5"]);
});

// Adversarial where: a plan with thousands of tasks, listed so each depends on
// the task after it, blows the stack of the depth walk or takes seconds to draw.
test("a plan of 3000 tasks chained against file order draws every row and node in under 5 seconds", async () => {
  const n = 3000;
  const lines = ["### Wave 1"];
  for (let i = 1; i <= n; i++) lines.push(`- [ ] TASK-${i}: t${i} - files: [x], complexity: S, depends_on: ${i < n ? `TASK-${i + 1}` : "none"}`);
  const { app, plugin } = await loaded({ "p.md": planWith(lines.join("\n")) });
  await openDoc(app, "p.md");
  const started = Date.now();
  await plugin.openViewPanel();
  await settle();
  assert.equal(taskRows(app).length, n);
  assert.equal(viewEl(app).querySelectorAll(".compass-graph-node").length, n);
  assert.ok(Date.now() - started < 5000, `drew in ${Date.now() - started} ms`);
});

// Adversarial where: a plan saved with CRLF line ends, or a byte order mark,
// leaves a carriage return in a task title, a choice name or the verdict note,
// or loses the property block and so the board.
test("a CRLF plan with a byte order mark reads like its LF twin and its verdict carries no carriage return", async () => {
  const crlf = "﻿" + PLAN_24.replace(/\n/g, "\r\n");
  assert.deepEqual(shape(CompassReview.parsePlanTasks(crlf)), shape(CompassReview.parsePlanTasks(PLAN_24)));
  assert.deepEqual(CompassReview.parsePlanChoices(crlf), CompassReview.parsePlanChoices(PLAN_24));
  const { app, plugin } = await loaded({ [P24]: crlf, [REQ1]: req("1", P24) });
  await plugin.handler({ request: REQ1 });
  await plugin.openViewPanel();
  await settle();
  assert.equal(taskRows(app).length, EXPECT_24.length);
  await answerChange(app, "Job table", "reword it");
  await click(cardBtn(app, "1", "Needs changes"));
  await settle();
  assert.equal(verdictNotes(app), "Job table: reword it");
  for (const row of taskRows(app)) assert.ok(!/\r/.test(row.all().map((e) => e.text).join("")), row.dataset.id);
});

// Adversarial where: two table rows with the same choice name share one answer,
// so one Change is sent to Claude twice.
test("a choices table that names two rows alike sends one line for the one answer", () => {
  const lines = CompassReview.choiceNoteLines(
    CompassReview.parsePlanChoices(planWith(choiceTable("Views", "Views"))),
    Object.assign(Object.create(null), { Views: { state: "change", note: "n" } })
  );
  assert.deepEqual(lines, ["Views: n"]);
});

// Adversarial where: a choice named like an Object.prototype member
// (`constructor`, `__proto__`, `hasOwnProperty`) reads as already answered, or
// a note holding a newline breaks one answer into two lines of the note.
test("choice names that are Object members and notes holding newlines give exactly one line each", async () => {
  const names = ["constructor", "__proto__", "hasOwnProperty", "toString"];
  const { app, plugin } = await loaded({ "p.md": planWith(choiceTable(...names)), [REQ1]: req("1", "p.md") });
  await plugin.handler({ request: REQ1 });
  await openDoc(app, "p.md");
  await plugin.openViewPanel();
  await settle();
  assert.deepEqual(plugin.changedChoiceLines(plugin.pending.get("1")), [], "nothing answered yet");
  await answerChange(app, "toString", "first line\nsecond: line\r\n  third");
  await answerChange(app, "constructor", "  padded  ");
  await click(cardBtn(app, "1", "Needs changes"));
  await settle();
  assert.equal(verdictNotes(app), "constructor: padded\ntoString: first line second: line third");
});

// Adversarial where: a changed choice stays in the answers after the plan
// drops its row, so Needs changes is enabled yet sends a note with no feedback.
test("Needs changes never sends an empty verdict when the answered choice vanished from the plan", async () => {
  const { app, plugin } = await loaded({ "p.md": planWith(choiceTable("Views", "Embeds")), [REQ1]: req("1", "p.md") });
  await plugin.handler({ request: REQ1 });
  await openDoc(app, "p.md");
  await plugin.openViewPanel();
  await settle();
  await answerChange(app, "Views", "add a diagram");
  app.store.set("p.md", planWith(choiceTable("Embeds")));
  const btn = cardBtn(app, "1", "Needs changes");
  if (btn.disabled) return;
  await click(btn);
  await settle();
  const sent = verdictOf(app, "tmp/review/1.verdict.json");
  assert.ok(sent.notes.trim() !== "", `Needs changes went out with notes ${JSON.stringify(sent.notes)}`);
});

// Adversarial where: in a review of several files the choice lines land in the
// first file's note (or none) instead of the plan's, or a whitespace-only
// typed note leaves a blank line ahead of them.
test("in a three-file review the plan's choice lines join the plan's own note and the combined notes", async () => {
  const { app, plugin } = await loaded({
    "a.md": "---\ntype: spec\n---\nx\n",
    "p.md": planWith(choiceTable("Views")),
    "b.md": "---\ntype: spec\n---\ny\n",
    [REQ1]: JSON.stringify({ id: "1", file: "a.md", title: "T", return: true, files: [{ file: "a.md", why: "w" }, { file: "p.md", why: "w" }, { file: "b.md", why: "w" }] }),
  });
  await plugin.handler({ request: REQ1 });
  await openDoc(app, "p.md");
  await plugin.openViewPanel();
  await settle();
  await answerChange(app, "Views", "add a diagram");
  await decide(app, 1, "Needs changes");
  await settle();
  const sent = partialOf(app, 1);
  assert.deepEqual(sent.files.map((f) => f.note), ["Views: add a diagram"]);
  assert.equal(sent.notes, "p: Views: add a diagram");
});

// Adversarial where: the review panel changes when the view panel is open:
// the same review sends another answer, or an Approve after only Agree
// answers carries text.
test("with the view panel open an Approve on a plan answered only with Agree equals the answer sent with no view panel", async () => {
  const strip = (v) => { const { at, ...rest } = v; return rest; };
  const without = await loaded({ [P24]: PLAN_24, [REQ1]: req("1", P24) });
  await without.plugin.handler({ request: REQ1 });
  await click(cardBtn(without.app, "1", "Approve"));
  await settle();
  const withPanel = await loaded({ [P24]: PLAN_24, [REQ1]: req("1", P24) });
  await withPanel.plugin.handler({ request: REQ1 });
  await withPanel.plugin.openViewPanel();
  await settle();
  for (const row of choiceRows(withPanel.app)) await click(button(row, "Agree"));
  await click(cardBtn(withPanel.app, "1", "Approve"));
  await settle();
  assert.deepEqual(strip(verdictOf(withPanel.app, "tmp/review/1.verdict.json")), strip(verdictOf(without.app, "tmp/review/1.verdict.json")));
});

// Adversarial where: the choices table of a second plan that no review lists
// takes answers because a review of the first plan is pending.
test("a review of one plan gives another plan's choices table no controls", async () => {
  const { app, plugin } = await loaded({
    "a.md": planWith(choiceTable("Views")),
    "b.md": planWith(choiceTable("Views")),
    [REQ1]: req("1", "a.md"),
  });
  await plugin.handler({ request: REQ1 });
  await openDoc(app, "a.md");
  await plugin.openViewPanel();
  await settle();
  assert.equal(choiceRows(app).length, 1);
  await openDoc(app, "b.md");
  assert.equal(choiceButtons(app).length, 0);
  assert.equal(choiceRows(app).length, 0);
  await openDoc(app, "a.md");
  assert.equal(choiceRows(app).length, 1, "the first plan's controls return");
});

// Adversarial where: a slow read of the plan finishes after the human has moved
// to another document and paints the plan's board over that document's note.
test("a plan read that finishes after the human opened another document does not repaint the board", async () => {
  const { app, plugin } = await loaded({ "p.md": planWith(choiceTable("Views")), "l.md": "---\ntype: lesson\n---\nx\n" });
  await openDoc(app, "l.md");
  await plugin.openViewPanel();
  await settle();
  const held = gate();
  const read = app.vault.adapter.read;
  app.vault.adapter.read = async (p) => { if (p === "p.md") await held.wait; return read.call(app.vault.adapter, p); };
  await app.workspace.getLeaf().openFile(mdFile("p.md"));
  app.vault.adapter.read = read;
  await app.workspace.getLeaf().openFile(mdFile("l.md"));
  await settle();
  held.release();
  await settle();
  assert.equal(taskRows(app).length, 0);
  assert.match(viewEl(app).all().map((e) => e.text).join(" "), /type lesson/);
});

// Adversarial where: every file save or workspace event adds nodes or handlers
// to the panel instead of replacing them, so a long session leaks elements.
test("fifty saves of the open plan leave the panel the size of one board", async () => {
  const { app, plugin } = await loaded({ [P24]: PLAN_24, [REQ1]: req("1", P24) });
  await plugin.handler({ request: REQ1 });
  await openDoc(app, P24);
  await plugin.openViewPanel();
  await settle();
  const size = countNodes(viewEl(app));
  for (let i = 0; i < 50; i++) {
    app.store.set(P24, PLAN_24 + `\n<!-- ${i} -->\n`);
    await app.listeners.modify(mdFile(P24));
    app.wsListeners["layout-change"]();
    await settle();
  }
  assert.equal(countNodes(viewEl(app)), size);
  assert.equal(app.panelLeaves.filter((l) => l.view && l.view.getViewType() === VIEW_TYPE).length, 1);
});

// Adversarial where: unloading the plugin throws, or a file saved after the
// unload still draws into a panel the plugin no longer owns.
test("unloading the plugin and then saving the open plan throws nothing", async () => {
  const { app, plugin } = await loaded({ [P24]: PLAN_24 });
  await openDoc(app, P24);
  await plugin.openViewPanel();
  await settle();
  plugin.onunload();
  await app.listeners.modify(mdFile(P24));
  await settle();
});

// ---- spec and research cards in the view panel ----
//
// The view panel draws `type: spec` and `type: research` documents. Pure
// functions are static exports of main.js:
//
//   CompassReview.viewFor(text) -> "plan" | "spec" | "research" | null
//   CompassReview.parseSpec(text) -> { problem, desiredOutcome, problemLine, desiredOutcomeLine,
//       decisions: [{ id, text, trackable, tags, line }], decisionState }
//       The decisions are what `compass decisions` reports (text with callout
//       markers, block id and line breaks folded away; `line` 1-based);
//       decisionState is "parsed" | "none-present" | "could-not-parse".
//       problem and desiredOutcome are the trimmed section bodies, "" and line 0
//       when the section is absent.
//   CompassReview.parseResearchFindings(text) -> [{ n, text, conf, confNote, grade, evidence, section, line }]
//       Rows of tables whose header names a "Finding" column; conf is the
//       leading "high" | "medium" | "low" of the Conf. cell, lower-cased, or "".
//   CompassReview.countFindingsBySection(findings) -> [{ name, high, medium, low, other, total }]
//   CompassReview.filterFindings(findings, confs) -> findings whose conf is in
//       the array `confs`; a finding with conf "" stays under every filter.
//   CompassReview.decisionNoteLines(decisions, answers) -> string[]
//       answers: { "D-01": { state: "agree" | "change", note } }. One
//       `D-NN: <note>` line per decision answered "change" with a non-blank
//       note, once per id, in document order, then answers whose decision left
//       the spec; the note's whitespace runs fold to one space.
//
// DOM, read by these tests (the panel content is `view.containerEl.children[1]`):
//   .compass-spec-view          root, one per spec in view
//   .compass-spec-problem       the Problem text; .compass-spec-outcome the Desired Outcome text
//   .compass-decision-card      one per decision, dataset.id "D-NN", in document order. While a
//                               review that lists the spec is pending it holds an Agree button, a
//                               Change button and a textarea. Class is-agree / is-change after an
//                               answer. A Change clicked with a blank note is refused: no is-change,
//                               and the card holds a .compass-decision-need-note element with text.
//   .compass-research-view      root, one per research document in view
//   .compass-section-bar        one per section holding findings, dataset.section, dataset.total,
//                               dataset.high, dataset.medium, dataset.low (counts as strings)
//   button.compass-conf-filter  dataset.conf "high" | "medium" | "low", class is-on while enabled
//   .compass-finding-row        one per shown finding, dataset.n; a click on the row opens the
//                               document at eState.line = finding line - 1

const SPEC_FILES = {
  "SPEC-007-plan-decisions-survive-into-the-schedule.md": fixture("SPEC-007-plan-decisions-survive-into-the-schedule.md"),
  "SPEC-023-seed-catalogue-covers-every-region.md": fixture("SPEC-023-seed-catalogue-covers-every-region.md"),
  "SPEC-031-garden-plans-are-visual.md": fixture("SPEC-031-garden-plans-are-visual.md"),
  "SPEC-callout-decisions.md": fixture("SPEC-callout-decisions.md"),
  "SPEC-malformed-decision.md": fixture("SPEC-malformed-decision.md"),
};
const SPEC_EXPECT = JSON.parse(fixture("spec-decisions.expected.json"));
const RESEARCH_TEXT = fixture("RESEARCH-garden-plans-are-visual.md");
const RESEARCH_EXPECT = JSON.parse(fixture("research-findings.expected.json"));
const SP = ".compass/specs/SPEC-900-fixture.md";
const RP = ".compass/research/RESEARCH-fixture.md";
const pickDecision = (d) => ({ id: d.id, text: d.text, trackable: d.trackable, tags: d.tags, line: d.line });
const textOfEl = (el) => el.all().map((e) => e.text).join(" ");
const decisionCards = (app) => viewEl(app).querySelectorAll(".compass-decision-card");
const decisionCard = (app, id) => decisionCards(app).find((c) => c.dataset.id === id);
const cardArea = (card) => card.all().find((e) => e.tag === "textarea");
const sectionOf = (text, from, to) => text.split(to)[0].split(from)[1].trim();

// Adversarial where: the type picks the wrong view: a spec or research
// document gets no view, a plan is taken for a spec, a lookalike type
// (specs, researcher) or a `type:` line in the body picks a view, or a
// byte order mark and CRLF hide the property.
test("viewFor picks spec and research from the type property alone", () => {
  const rows = [
    ["spec", "---\ntype: spec\n---\n# S\n", "spec"],
    ["research", "---\ntype: research\n---\n# R\n", "research"],
    ["plan stays plan", "---\ntype: plan\n---\n# P\n", "plan"],
    ["quoted type", '---\ntype: "spec"\n---\n', "spec"],
    ["CRLF and BOM", "﻿---\r\ntype: research\r\n---\r\n# R\r\n", "research"],
    ["decision has no view", "---\ntype: decision\n---\n# A\n", null],
    ["specs is not spec", "---\ntype: specs\n---\n", null],
    ["researcher is not research", "---\ntype: researcher\n---\n", null],
    ["type in the body only", "# Spec\n\ntype: spec\n", null],
    ["type below a heading after the properties", "---\ntitle: T\n---\n# H\ntype: research\n", null],
  ];
  for (const [name, text, want] of rows) assert.equal(CompassReview.viewFor(text), want, name);
});

// Adversarial where: the decisions the panel reads differ from the ones
// `compass decisions` reports for the same spec: callout markers left in
// the text, a nested `> >` bullet dropped, a block id kept in the text, a
// continuation line lost, a [deferred] tag or a discretion group still
// trackable, a fenced example counted, or a spec the CLI cannot parse
// passing as clean.
test("parseSpec reads the decisions exactly as compass decisions does, from plain bullets and from callouts", async (t) => {
  for (const [file, text] of Object.entries(SPEC_FILES)) {
    await t.test(file, () => {
      const got = CompassReview.parseSpec(text);
      assert.deepEqual(got.decisions.map(pickDecision), SPEC_EXPECT[file].decisions.map(pickDecision));
      assert.equal(got.decisionState, SPEC_EXPECT[file].outcome);
    });
  }
  await t.test("a spec with no decisions section is none-present with no cards", () => {
    const got = CompassReview.parseSpec("---\ntype: spec\n---\n## Problem\nx\n");
    assert.deepEqual(got.decisions, []);
    assert.equal(got.decisionState, SPEC_EXPECT["inline-none-present"].outcome);
  });
  await t.test("CRLF with a byte order mark gives the LF reading and the same line numbers", () => {
    const text = "﻿" + SPEC_FILES["SPEC-callout-decisions.md"].replace(/\n/g, "\r\n");
    assert.deepEqual(
      CompassReview.parseSpec(text).decisions.map(pickDecision),
      SPEC_EXPECT["SPEC-callout-decisions.md"].decisions.map(pickDecision),
    );
  });
});

// Adversarial where: the Problem or Desired Outcome shows reworded, cut at a
// sub-heading or at a heading-shaped line inside a fence, merged with the
// next section, taken from a decoy heading that only starts with "Problem",
// or invented when the section is absent.
test("parseSpec keeps the Problem and the Desired Outcome as the spec's own text", () => {
  const s31 = SPEC_FILES["SPEC-031-garden-plans-are-visual.md"];
  const got31 = CompassReview.parseSpec(s31);
  assert.equal(got31.problem, sectionOf(s31, "## Problem\n", "\n## Desired Outcome"));
  assert.equal(got31.desiredOutcome, sectionOf(s31, "## Desired Outcome\n", "\n## Decisions"));
  assert.ok(got31.problem.startsWith("Right now every garden plan in Sprout is a wall of text."));
  assert.equal(got31.problemLine, s31.split("\n").indexOf("## Problem") + 1);
  assert.equal(got31.desiredOutcomeLine, s31.split("\n").indexOf("## Desired Outcome") + 1);

  const callout = CompassReview.parseSpec(SPEC_FILES["SPEC-callout-decisions.md"]);
  assert.match(callout.problem, /^People lose track of rulings\./);
  assert.match(callout.problem, /### A sub-heading inside the problem\n\nStill the problem\.$/, "a ### heading stays inside the section");
  assert.doesNotMatch(callout.problem, /Every ruling/);
  assert.match(callout.desiredOutcome, /^Every ruling is a card\./);
  assert.match(callout.desiredOutcome, /D-99/, "a fenced `## Decisions` does not end the section");

  const decoy = CompassReview.parseSpec("---\ntype: spec\n---\n## Problem Space\nwrong\n\n## Problem\nright\n");
  assert.equal(decoy.problem, "right");
  const none = CompassReview.parseSpec("---\ntype: spec\n---\n## Context\nonly this\n");
  assert.equal(none.problem, "");
  assert.equal(none.desiredOutcome, "");
  assert.equal(none.problemLine, 0);
});

// Adversarial where: the findings read differ from the research document: the
// Methodology table's numbered rows are taken for findings (135 findings
// become 142), a row inside a fence counts, a pipe inside a code span splits a
// cell, a mixed confidence ("high (x), low (y)") reads as none or as low, a
// short row throws or shifts cells, or a row with no number is kept.
test("parseResearchFindings reads number, confidence and evidence from the evidence document and from malformed rows", async (t) => {
  await t.test("RESEARCH-garden-plans-are-visual: 135 findings, number, confidence, line and section per row", () => {
    const got = CompassReview.parseResearchFindings(RESEARCH_TEXT);
    assert.equal(got.length, RESEARCH_EXPECT.total);
    assert.deepEqual(got.map((f) => ({ n: f.n, conf: f.conf, line: f.line, section: f.section })), RESEARCH_EXPECT.rows);
  });
  await t.test("RESEARCH-garden-plans-are-visual: evidence and the full confidence cell of four rows", () => {
    const byN = new Map(CompassReview.parseResearchFindings(RESEARCH_TEXT).map((f) => [f.n, f]));
    for (const [n, want] of Object.entries(RESEARCH_EXPECT.spot)) {
      assert.equal(byN.get(Number(n)).evidence, want.evidence, `finding ${n} evidence`);
      assert.equal(byN.get(Number(n)).confNote, want.confNote, `finding ${n} confidence cell`);
    }
    assert.equal(byN.get(26).grade.toLowerCase(), "medium (survey), low (forum posts)");
  });
  await t.test("malformed rows: code-span pipe, upper case, mixed and missing confidence, short rows, fences, other tables", () => {
    const doc = [
      "---", "type: research", "---", "# R", "", "## Findings", "",
      "### A. First (axis 1)", "",
      "| # | Finding | Conf. | Grade | Evidence |", "|---|---|---|---|---|",
      "| 1 | Plain finding | high | high | `a.js:1` |",
      "| 2 | Pipe in `a|b` code | MEDIUM | low | ev2 |",
      "| 3 | Split confidence | high (x), low (y) | medium | ev3 |",
      "| 4 | No rating | n/a | | ev4 |",
      "| 5 | Short row | low |",
      "| - | Not numbered | high | high | ev |",
      "",
      "```", "| # | Finding | Conf. | Grade | Evidence |", "|---|---|---|---|---|", "| 6 | Fenced | high | high | ev6 |", "```", "",
      "### B. Other table (axis 2)", "", "| Axis | Question | Method |", "|---|---|---|", "| 7 | What | How |", "",
      "### C. Three columns", "", "| # | Finding | Conf. |", "|---|---|---|", "| 8 | Three columns | medium |", "",
    ];
    const got = CompassReview.parseResearchFindings(doc.join("\n"));
    assert.deepEqual(got.map((f) => f.n), [1, 2, 3, 4, 5, 8]);
    const by = Object.fromEntries(got.map((f) => [f.n, f]));
    assert.equal(by[1].evidence, "`a.js:1`");
    assert.equal(by[1].line, doc.indexOf("| 1 | Plain finding | high | high | `a.js:1` |") + 1);
    assert.equal(by[2].text, "Pipe in `a|b` code");
    assert.equal(by[2].conf, "medium");
    assert.equal(by[2].evidence, "ev2");
    assert.equal(by[3].conf, "high");
    assert.equal(by[3].confNote, "high (x), low (y)");
    assert.equal(by[4].conf, "");
    assert.equal(by[5].conf, "low");
    assert.equal(by[5].evidence, "");
    assert.equal(by[5].grade, "");
    assert.equal(by[8].section, "C. Three columns");
    assert.equal(by[8].evidence, "");
    assert.equal(by[1].section, "A. First (axis 1)");
  });
});

// Adversarial where: the section bars count something other than the findings
// (a section of a skipped table, a mixed confidence counted twice or as
// "other"), put sections in another order, or the confidence filter drops
// a finding with no rating or keeps one it should hide.
test("countFindingsBySection and filterFindings count by section in document order and filter by confidence", async (t) => {
  await t.test("the evidence document: ten sections whose counts match the table rows", () => {
    const got = CompassReview.countFindingsBySection(CompassReview.parseResearchFindings(RESEARCH_TEXT));
    assert.deepEqual(got, RESEARCH_EXPECT.sections);
    assert.equal(got.reduce((sum, s) => sum + s.total, 0), RESEARCH_EXPECT.total);
  });
  const mk = (n, conf, section) => ({ n, conf, section, text: "", confNote: conf, grade: "", evidence: "", line: n });
  const list = [mk(1, "high", "B"), mk(2, "low", "A"), mk(3, "", "B"), mk(4, "medium", "A"), mk(5, "high", "B")];
  await t.test("first appearance orders the sections; an unrated finding counts as other and in the total", () => {
    assert.deepEqual(CompassReview.countFindingsBySection(list), [
      { name: "B", high: 2, medium: 0, low: 0, other: 1, total: 3 },
      { name: "A", high: 0, medium: 1, low: 1, other: 0, total: 2 },
    ]);
  });
  const rows = [
    ["only high", ["high"], [1, 3, 5]],
    ["high and low", ["high", "low"], [1, 2, 3, 5]],
    ["all three", ["high", "medium", "low"], [1, 2, 3, 4, 5]],
    ["none: only the unrated stays", [], [3]],
  ];
  for (const [name, confs, want] of rows) {
    await t.test(name, () => assert.deepEqual(CompassReview.filterFindings(list, confs).map((f) => f.n), want));
  }
  await t.test("an empty document has no sections and no findings", () => {
    assert.deepEqual(CompassReview.parseResearchFindings("---\ntype: research\n---\n# R\n"), []);
    assert.deepEqual(CompassReview.countFindingsBySection([]), []);
  });
});

// Adversarial where: a changed decision sends a line even when its note is
// blank (a stale "(no note)" line), Agree adds a line, lines follow the order
// of clicks instead of the spec's, one answer sent for two decisions that
// share an id sends two lines, an answer to a decision no longer in the
// spec vanishes, or a note with a line break splits the line in two.
test("decisionNoteLines gives one D-NN line per Change with a note, in document order", async (t) => {
  const decs = ["D-01", "D-02", "D-03", "D-04"].map((id) => ({ id }));
  const rows = [
    ["Change gives the line, Agree none", { "D-02": { state: "change", note: "reword" }, "D-01": { state: "agree", note: "fine" } }, ["D-02: reword"]],
    ["document order, not answer order", { "D-04": { state: "change", note: "b" }, "D-01": { state: "change", note: "a" } }, ["D-01: a", "D-04: b"]],
    ["a blank Change gives no line", { "D-01": { state: "change", note: "" }, "D-02": { state: "change", note: " \n\t " } }, []],
    ["a one-character note is a note", { "D-03": { state: "change", note: "x" } }, ["D-03: x"]],
    ["whitespace folds and the ends trim", { "D-01": { state: "change", note: "  a\n\n b\t c  " } }, ["D-01: a b c"]],
    ["unanswered decisions give none", {}, []],
    ["a Change whose decision left the spec still goes, after the rest", { "D-09": { state: "change", note: "gone" }, "D-01": { state: "change", note: "kept" } }, ["D-01: kept", "D-09: gone"]],
  ];
  for (const [name, answers, want] of rows) {
    await t.test(name, () => assert.deepEqual(CompassReview.decisionNoteLines(decs, answers), want));
  }
  await t.test("two decisions sharing an id send the one answer once", () => {
    assert.deepEqual(CompassReview.decisionNoteLines([{ id: "D-01" }, { id: "D-01" }], { "D-01": { state: "change", note: "n" } }), ["D-01: n"]);
  });
});

// A review of the document, and the view panel open on it, in either order.
async function pendingDoc(order, docPath, text, extra = {}) {
  const r = await loaded({ [docPath]: text, [REQ1]: req("1", docPath), ...extra });
  if (order === "panel-first") {
    await openDoc(r.app, docPath);
    await r.plugin.openViewPanel();
    await settle();
    await r.plugin.handler({ request: REQ1 });
  } else {
    await r.plugin.handler({ request: REQ1 });
    await openDoc(r.app, docPath);
    await r.plugin.openViewPanel();
  }
  await settle();
  return r;
}
const decisionButtons = (app) => decisionCards(app).flatMap((c) => c.all().filter((e) => e.tag === "button" && (e.text === "Agree" || e.text === "Change")));
// Writes the note, then clicks Change.
const changeDecision = async (app, id, note) => {
  const card = decisionCard(app, id);
  typeInto(cardArea(card), note);
  await click(button(card, "Change"));
};
const CALLOUT = SPEC_FILES["SPEC-callout-decisions.md"];

// Adversarial where: the spec view shows a card for fewer or more decisions
// than the spec holds (callout ones missing, the fenced example added), the
// Problem and Desired Outcome come out reworded or swapped, a stale spec view
// stays under another document, or controls show with no review pending.
test("the panel draws a spec as its Problem, its Desired Outcome and one card per decision", async (t) => {
  await t.test("a spec with decisions in a callout: six cards in order, the human's text in each part", async () => {
    const { app, plugin } = await loaded({ [SP]: CALLOUT, "n.md": "---\ntype: lesson\n---\nx\n" });
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    assert.equal(viewEl(app).querySelectorAll(".compass-spec-view").length, 1);
    assert.deepEqual(decisionCards(app).map((c) => c.dataset.id), ["D-01", "D-02", "D-03", "D-04", "D-05", "D-06"]);
    assert.match(textOfEl(decisionCard(app, "D-04")), /Fourth ruling, nested one level deeper\./);
    assert.match(textOfEl(decisionCard(app, "D-02")), /Second ruling, tagged deferred\. continued on an indented line\./);
    assert.doesNotMatch(textOfEl(decisionCard(app, "D-03")), /\^d-03/, "the block id is not part of the ruling");
    const problem = textOfEl(viewEl(app).querySelector(".compass-spec-problem"));
    const outcome = textOfEl(viewEl(app).querySelector(".compass-spec-outcome"));
    assert.match(problem, /People lose track of rulings\./);
    assert.doesNotMatch(problem, /Every ruling is a card\./);
    assert.match(outcome, /Every ruling is a card\./);
    assert.doesNotMatch(outcome, /People lose track/);
    assert.equal(decisionButtons(app).length, 0, "no review pending, no controls");
    await openDoc(app, "n.md");
    assert.equal(viewEl(app).querySelectorAll(".compass-spec-view").length, 0, "no stale spec under a lesson");
    assert.equal(decisionCards(app).length, 0);
  });
  await t.test("SPEC-031 with plain bullets: two cards", async () => {
    const { app, plugin } = await loaded({ [SP]: SPEC_FILES["SPEC-031-garden-plans-are-visual.md"] });
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    assert.deepEqual(decisionCards(app).map((c) => c.dataset.id), ["D-01", "D-02"]);
    assert.match(textOfEl(decisionCard(app, "D-02")), /Plan pages stay as light as their text-only version\./);
  });
  await t.test("a spec with no decisions and a spec with one unreadable bullet still draw their Problem", async () => {
    for (const [name, text, problem] of [
      ["none", "---\ntype: spec\n---\n## Problem\nNo rulings yet.\n\n## Desired Outcome\nSome.\n", /No rulings yet\./],
      ["malformed", SPEC_FILES["SPEC-malformed-decision.md"], /One decision is written without its colon\./],
    ]) {
      const { app, plugin } = await loaded({ [SP]: text });
      await openDoc(app, SP);
      await plugin.openViewPanel();
      await settle();
      assert.equal(viewEl(app).querySelectorAll(".compass-spec-view").length, 1, name);
      assert.match(textOfEl(viewEl(app).querySelector(".compass-spec-problem")), problem, name);
    }
  });
});

// Adversarial where: the cards take answers with no review pending, only in
// one arrival order, for a review of another file, or keep their controls
// after the review is answered.
test("each decision card takes Agree or Change only while a review of this spec is pending", async (t) => {
  for (const order of ["review-first", "panel-first"]) {
    await t.test(`${order}: six cards each with Agree, Change and a note; gone after the answer`, async () => {
      const { app } = await pendingDoc(order, SP, CALLOUT);
      assert.equal(decisionCards(app).length, 6);
      for (const card of decisionCards(app)) {
        assert.ok(button(card, "Agree") && button(card, "Change") && cardArea(card), `${card.dataset.id}: controls`);
      }
      await click(cardBtn(app, "1", "Approve"));
      await settle();
      assert.equal(decisionButtons(app).length, 0);
      assert.equal(decisionCards(app).length, 6, "the cards stay");
    });
  }
  await t.test("a review of another file leaves the spec's cards without controls", async () => {
    const { app, plugin } = await loaded({ [SP]: CALLOUT, "o.md": "---\ntype: lesson\n---\nx\n", [REQ1]: req("1", "o.md") });
    await plugin.handler({ request: REQ1 });
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    assert.equal(decisionCards(app).length, 6);
    assert.equal(decisionButtons(app).length, 0);
  });
});

// Adversarial where: Change answers never reach the verdict, replace the typed
// note, land in click order, survive only until a redraw, stay after a
// change of mind to Agree, an all-Agree spec adds text, or the line carries a
// carriage return.
test("Change answers join the review's note as D-NN lines in document order, and Agree adds nothing", async (t) => {
  await t.test("two Changes answered out of order join the typed note", async () => {
    const { app } = await pendingDoc("review-first", SP, CALLOUT);
    await changeDecision(app, "D-05", "split it");
    await click(button(decisionCard(app, "D-02"), "Agree"));
    await changeDecision(app, "D-01", "reword\nit");
    typeInto(notesIn(cardFor(app, "1")), "overall");
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "overall\nD-01: reword it\nD-05: split it");
  });
  await t.test("Agree on every card adds no line, even with a note typed in it", async () => {
    const { app } = await pendingDoc("review-first", SP, CALLOUT);
    typeInto(cardArea(decisionCard(app, "D-03")), "a thought");
    for (const card of decisionCards(app)) await click(button(card, "Agree"));
    typeInto(notesIn(cardFor(app, "1")), "overall");
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "overall");
  });
  await t.test("a Change turned into Agree adds no line", async () => {
    const { app } = await pendingDoc("review-first", SP, CALLOUT);
    await changeDecision(app, "D-01", "reword");
    await click(button(decisionCard(app, "D-01"), "Agree"));
    typeInto(notesIn(cardFor(app, "1")), "overall");
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "overall");
  });
  await t.test("a Change survives the panel redrawing, and a CRLF spec sends no carriage return", async () => {
    const { app } = await pendingDoc("panel-first", SP, CALLOUT.replace(/\n/g, "\r\n"));
    await changeDecision(app, "D-04", "keep it");
    app.wsListeners["layout-change"]();
    app.wsListeners["file-open"](mdFile(SP));
    await settle();
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "D-04: keep it");
  });
  await t.test("an answered decision that left the spec is still sent", async () => {
    const { app } = await pendingDoc("review-first", SP, CALLOUT);
    await changeDecision(app, "D-06", "drop it");
    app.store.set(SP, CALLOUT.replace("- **D-06:** Sixth ruling, in a discretion group.\n", ""));
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "D-06: drop it");
  });
  await t.test("in a three-file review the lines join the spec's own note", async () => {
    const files = [{ file: "a.md", why: "w" }, { file: "s.md", why: "w" }, { file: "b.md", why: "w" }];
    const { app, plugin } = await loaded({
      "a.md": "---\ntype: lesson\n---\nx\n",
      "s.md": CALLOUT,
      "b.md": "---\ntype: lesson\n---\ny\n",
      [REQ1]: JSON.stringify({ id: "1", file: "a.md", title: "T", return: true, files }),
    });
    await plugin.handler({ request: REQ1 });
    await openDoc(app, "s.md");
    await plugin.openViewPanel();
    await settle();
    await changeDecision(app, "D-02", "why deferred");
    await decide(app, 1, "Needs changes");
    await settle();
    const sent = partialOf(app, 1);
    assert.deepEqual(sent.files.map((f) => f.note), ["D-02: why deferred"]);
    assert.equal(sent.notes, "s: D-02: why deferred");
  });
});

// Adversarial where: a Change with a blank note is accepted (the plan board's
// "(no note)" line), is counted as feedback so Needs changes sends an empty
// complaint, leaves the card marked as changed, or gives the human no sign why
// nothing happened; or a refusal sticks so a note typed afterwards cannot be
// sent.
test("a Change with an empty note is refused and sends nothing", async (t) => {
  for (const [name, blank] of [["empty", ""], ["spaces", "   "], ["tabs and a line break", "\t\n "]]) {
    await t.test(`${name} note`, async () => {
      const { app } = await pendingDoc("review-first", SP, CALLOUT);
      const card = decisionCard(app, "D-01");
      typeInto(cardArea(card), blank);
      await click(button(card, "Change"));
      assert.doesNotMatch(decisionCard(app, "D-01").cls, /is-change/);
      const hint = decisionCard(app, "D-01").querySelector(".compass-decision-need-note");
      assert.ok(hint && hint.text.trim() !== "", "the card says a note is needed");
      assert.equal(decisionCard(app, "D-02").querySelector(".compass-decision-need-note"), null, "another card shows no hint");
      assert.equal(waitsForNote(cardBtn(app, "1", "Needs changes")), true, "a refused Change is not feedback");
    });
  }
  await t.test("after the refusal a note and a second Change are accepted", async () => {
    const { app } = await pendingDoc("review-first", SP, CALLOUT);
    await click(button(decisionCard(app, "D-01"), "Change"));
    await changeDecision(app, "D-01", "now with a note");
    assert.match(decisionCard(app, "D-01").cls, /is-change/);
    assert.equal(decisionCard(app, "D-01").querySelector(".compass-decision-need-note"), null);
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "D-01: now with a note");
  });
  await t.test("a Change whose note is then cleared sends no line and no (no note)", async () => {
    const { app } = await pendingDoc("review-first", SP, CALLOUT);
    await changeDecision(app, "D-03", "temporary");
    await changeDecision(app, "D-02", "kept");
    typeInto(cardArea(decisionCard(app, "D-03")), "");
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictNotes(app), "D-02: kept");
  });
  await t.test("a one-character note is accepted", async () => {
    const { app } = await pendingDoc("review-first", SP, CALLOUT);
    await changeDecision(app, "D-01", "x");
    assert.match(decisionCard(app, "D-01").cls, /is-change/);
  });
});

const confBtn = (app, conf) => viewEl(app).querySelectorAll("button.compass-conf-filter").find((b) => b.dataset.conf === conf);
const findingRows = (app) => viewEl(app).querySelectorAll(".compass-finding-row");
const findingNs = (app) => findingRows(app).map((r) => r.dataset.n);
const barOf = (app, section) => viewEl(app).querySelectorAll(".compass-section-bar").find((b) => b.dataset.section === section);
const SMALL_RESEARCH = [
  "---", "type: research", "title: R", "---", "# R", "", "## Findings", "",
  "### A. First (axis 1)", "",
  "| # | Finding | Conf. | Grade | Evidence |", "|---|---|---|---|---|",
  "| 1 | First | high | high | ev-1 |",
  "| 2 | Second | medium | low | ev-2 |",
  "| 3 | Third | high | high | ev-3 |", "",
  "### B. Second (axis 2)", "",
  "| # | Finding | Conf. | Grade | Evidence |", "|---|---|---|---|---|",
  "| 4 | Fourth | low | low | ev-4 |",
  "| 5 | Fifth | high (behavior), low (maturity) | high | ev-5 |", "",
].join("\n");

// Adversarial where: the research view's bars count another thing than the
// findings of each section, the confidence filter hides the wrong rows or
// strands the human with no way back, a filter changes the bars, a row opens
// the document at the wrong line (off by one for Obsidian's 0-based lines),
// or the row leaves the finding's evidence out.
test("the panel draws research as bars per section, confidence filters and rows that open the finding's line", async (t) => {
  const open = async () => {
    const { app, plugin } = await loaded({ [RP]: SMALL_RESEARCH });
    await openDoc(app, RP);
    await plugin.openViewPanel();
    await settle();
    return app;
  };
  await t.test("bars: one per section with its counts; rows: one per finding with its evidence", async () => {
    const app = await open();
    assert.equal(viewEl(app).querySelectorAll(".compass-research-view").length, 1);
    const bars = viewEl(app).querySelectorAll(".compass-section-bar");
    assert.deepEqual(bars.map((b) => b.dataset.section), ["A. First (axis 1)", "B. Second (axis 2)"]);
    const a = barOf(app, "A. First (axis 1)").dataset;
    assert.deepEqual([a.total, a.high, a.medium, a.low], ["3", "2", "1", "0"]);
    const b = barOf(app, "B. Second (axis 2)").dataset;
    assert.deepEqual([b.total, b.high, b.medium, b.low], ["2", "1", "0", "1"], "a mixed confidence counts once, as its leading level");
    assert.deepEqual(findingNs(app), ["1", "2", "3", "4", "5"]);
    assert.match(textOfEl(findingRows(app)[3]), /ev-4/);
    assert.deepEqual(viewEl(app).querySelectorAll("button.compass-conf-filter").map((x) => x.dataset.conf), ["high", "medium", "low"]);
    for (const c of ["high", "medium", "low"]) assert.match(confBtn(app, c).cls, /is-on/, `${c} starts on`);
  });
  await t.test("each filter button hides and restores its confidence; the bars do not move", async () => {
    const app = await open();
    await click(confBtn(app, "high"));
    assert.deepEqual(findingNs(app), ["2", "4"]);
    assert.doesNotMatch(confBtn(app, "high").cls, /is-on/);
    assert.equal(barOf(app, "A. First (axis 1)").dataset.total, "3", "bars count the document, not the shown rows");
    await click(confBtn(app, "low"));
    assert.deepEqual(findingNs(app), ["2"]);
    await click(confBtn(app, "medium"));
    assert.deepEqual(findingNs(app), [], "all three off shows no row");
    await click(confBtn(app, "high"));
    await click(confBtn(app, "medium"));
    await click(confBtn(app, "low"));
    assert.deepEqual(findingNs(app), ["1", "2", "3", "4", "5"], "all back on shows every row");
  });
  await t.test("a click on a row opens the document at the finding's line, 0-based", async () => {
    const app = await open();
    const lines = SMALL_RESEARCH.split("\n");
    for (const n of ["1", "4", "5"]) {
      const row = findingRows(app).find((r) => r.dataset.n === n);
      await clickOn(row);
      await settle();
      const last = app.opened[app.opened.length - 1];
      assert.equal(last.path, RP, `finding ${n}: the research document`);
      assert.equal(last.state && last.state.eState && last.state.eState.line, lines.findIndex((l) => l.startsWith(`| ${n} |`)), `finding ${n}: 0-based line`);
    }
  });
  await t.test("the evidence document: ten bars whose totals match, and rows to filter", async () => {
    const { app, plugin } = await loaded({ [RP]: RESEARCH_TEXT });
    await openDoc(app, RP);
    await plugin.openViewPanel();
    await settle();
    const bars = viewEl(app).querySelectorAll(".compass-section-bar");
    assert.deepEqual(bars.map((b) => [b.dataset.section, b.dataset.total, b.dataset.high, b.dataset.medium, b.dataset.low]),
      RESEARCH_EXPECT.sections.map((s) => [s.name, String(s.total), String(s.high), String(s.medium), String(s.low)]));
    assert.ok(findingRows(app).length > 0);
  });
});

// Adversarial where: browsing a spec or research document writes into the
// vault (a card click or an answer saves the file), even a rewrite that leaves
// the bytes the same.
test("drawing spec and research cards, answering decisions and clicking findings write nothing into the vault", async () => {
  const { app, plugin } = await loaded({ [SP]: CALLOUT, [RP]: SMALL_RESEARCH, [REQ1]: req("1", SP) });
  await plugin.handler({ request: REQ1 });
  const before = Object.fromEntries(app.store);
  const writes = [];
  const write = app.vault.adapter.write;
  app.vault.adapter.write = async (p, d) => { writes.push(p); return write.call(app.vault.adapter, p, d); };
  await openDoc(app, SP);
  await plugin.openViewPanel();
  await settle();
  await click(button(decisionCard(app, "D-01"), "Agree"));
  await changeDecision(app, "D-02", "why");
  await openDoc(app, RP);
  await clickOn(findingRows(app)[0]);
  await click(confBtn(app, "high"));
  await settle();
  assert.deepEqual(writes, []);
  assert.deepEqual(Object.fromEntries(app.store), before);
});

// ---- post-build probes: the spec and research views against real text ----

const verdictOfId = (app, id) => verdictOf(app, `tmp/review/${id}.verdict.json`);
const REQ2 = "tmp/review/2.request.json";
const SPEC_B = ".compass/specs/SPEC-901-fixture-b.md";
const TAGS_ALLOWED = new Set(["div", "span", "code", "strong", "ul", "li", "pre", "h4", "button", "textarea", "table", "thead", "tbody", "tr", "th", "td", "a", "view-container", "svg", "path", "g", "circle", "line", "rect", "text"]);

// Adversarial where: one decision answer lands in the verdict of a different
// review because two specs number their decisions alike (D-01 in both), or
// because the answers hang on the document instead of on the review that lists it.
test("a Change on D-01 of one spec never reaches the review of another spec that also has a D-01", async (t) => {
  await t.test("two pending reviews, two specs: the answer goes only to its own review", async () => {
    const { app, plugin } = await loaded({ [SP]: CALLOUT, [SPEC_B]: CALLOUT, [REQ1]: req("1", SP), [REQ2]: req("2", SPEC_B) });
    await plugin.handler({ request: REQ1 });
    await plugin.handler({ request: REQ2 });
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    await changeDecision(app, "D-01", "only for spec A");
    await openDoc(app, SPEC_B);
    assert.equal(decisionCards(app).length, 6);
    assert.doesNotMatch(cardArea(decisionCard(app, "D-01")).value, /only for spec A/, "spec B's card starts blank");
    await changeDecision(app, "D-01", "only for spec B");
    await click(cardBtn(app, "2", "Needs changes"));
    await click(cardBtn(app, "1", "Needs changes"));
    await settle();
    assert.equal(verdictOfId(app, "2").notes, "D-01: only for spec B");
    assert.equal(verdictOfId(app, "1").notes, "D-01: only for spec A");
  });
  await t.test("one review listing two specs: each D-01 answer stays with its own file", async () => {
    const both = req("1", SP, { files: [{ file: SP, why: "" }, { file: SPEC_B, why: "" }] });
    const { app, plugin } = await loaded({ [SP]: CALLOUT, [SPEC_B]: CALLOUT, [REQ1]: both });
    await plugin.handler({ request: REQ1 });
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    await changeDecision(app, "D-01", "first spec");
    await openDoc(app, SPEC_B);
    assert.equal(cardArea(decisionCard(app, "D-01")).value, "", "the second spec's D-01 starts blank");
    await click(button(decisionCard(app, "D-01"), "Agree"));
    await openDoc(app, SP);
    assert.match(decisionCard(app, "D-01").cls, /is-change/, "the first spec keeps its Change");
    await decide(app, 0, "Needs changes");
    await decide(app, 1, "Approve");
    await settle();
    assert.deepEqual(partialOf(app, 0).files.map((f) => f.note), ["D-01: first spec"], "the first spec's file carries the line");
    assert.deepEqual(partialOf(app, 1).files.map((f) => f.note), [undefined], "the second spec's file carries none");
  });
});

// Adversarial where: text a spec or research document holds is parsed as
// markup, so an element or an attribute appears that the plugin never made
// (an img with onerror, a script, an anchor with a javascript: target), or the
// literal characters are lost.
test("markup in a spec's text and a research row is drawn as literal text, never as elements", async (t) => {
  const evil = "<img src=x onerror=\"alert(1)\"> <script>alert(2)</script> <a href=\"javascript:alert(3)\">x</a>";
  const quoted = evil.replace(/"/g, "'");
  const spec = [
    "---", "type: spec", `title: "${quoted}"`, `status: "${quoted}"`, "---", "# S", "",
    "## Problem", evil, "", `- bullet ${evil}`, "", "## Desired Outcome", `**${evil}** and \`${evil}\``, "",
    "## Decisions", "", `- **D-01 [${evil.replace(/[\[\]]/g, "")}]:** ${evil}`, "",
  ].join("\n");
  const research = [
    "---", "type: research", "---", "# R", "", `## ${evil}`, "",
    "| # | Finding | Conf. | Grade | Evidence |", "|---|---|---|---|---|",
    `| 1 | ${evil} | ${evil} | ${evil} | ${evil} |`, "",
  ].join("\n");
  for (const [name, p, text] of [["spec", SP, spec], ["research", RP, research]]) {
    await t.test(name, async () => {
      const { app, plugin } = await loaded({ [p]: text, [REQ1]: req("1", p) });
      await plugin.handler({ request: REQ1 });
      await openDoc(app, p);
      await plugin.openViewPanel();
      await settle();
      const els = viewEl(app).all();
      for (const tag of new Set(els.map((e) => e.tag))) assert.ok(TAGS_ALLOWED.has(tag), `unexpected <${tag}> element`);
      for (const e of els) {
        assert.doesNotMatch(String(e.href || ""), /javascript:/i, `href on <${e.tag}>`);
        assert.ok(!Object.keys(e.attrs).some((k) => /^on/i.test(k)), `an on* attribute on <${e.tag}>`);
        assert.ok(!("innerHTML" in e), "innerHTML was assigned");
      }
      assert.match(textOfEl(viewEl(app)), /<img src=x onerror="alert\(1\)">/, "the angle brackets are drawn literally");
    });
  }
});

// Adversarial where: a line in the Problem that merely contains three
// backticks (an inline span, or a fence word after text) opens a code block and
// swallows the rest of the section, so the human's following paragraphs vanish.
test("a Problem line that starts with an inline triple-backtick span does not swallow the paragraphs after it", async () => {
  const text = ["---", "type: spec", "---", "# S", "", "## Problem", "```inline``` is how a span starts here.", "",
    "The second paragraph must stay visible.", "", "## Desired Outcome", "Done.", ""].join("\n");
  const { app, plugin } = await loaded({ [SP]: text });
  await openDoc(app, SP);
  await plugin.openViewPanel();
  await settle();
  const problem = viewEl(app).querySelector(".compass-spec-problem");
  const shown = problem.querySelectorAll(".compass-prose-p").map((p) => textOfEl(p)).join("|");
  assert.match(shown, /The second paragraph must stay visible\./);
});

// Adversarial where: a spec with no Decisions heading, or only a prose mention
// of a decision id, throws, hides its Problem, or reads differently from the
// CLI (none-present for no mention, could-not-parse for a bare D-NN token).
test("a spec without a Decisions heading draws its words and says whether the decisions could be read", async (t) => {
  await t.test("no heading, no mention: records no decisions", async () => {
    const text = "---\ntype: spec\n---\n# S\n\n## Problem\nWords.\n\n## Desired Outcome\nMore.\n";
    assert.equal(CompassReview.parseSpec(text).decisionState, "none-present");
    const { app, plugin } = await loaded({ [SP]: text });
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    assert.equal(decisionCards(app).length, 0);
    assert.match(textOfEl(viewEl(app)), /records no decisions/);
    assert.match(textOfEl(viewEl(app)), /Words\./);
  });
  await t.test("no heading but a D-NN token in the prose: could not read, says so", async () => {
    const text = "---\ntype: spec\n---\n# S\n\n## Problem\nSee D-03 in the old spec.\n";
    assert.equal(CompassReview.parseSpec(text).decisionState, "could-not-parse");
    const { app, plugin } = await loaded({ [SP]: text });
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    assert.match(textOfEl(viewEl(app)), /could not read every decision/);
  });
  await t.test("a document with no Problem and no Desired Outcome headings says so for both", async () => {
    const { app, plugin } = await loaded({ [SP]: "---\ntype: spec\n---\n# S\n\nJust text.\n" });
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    assert.match(textOfEl(viewEl(app)), /no Problem section/);
    assert.match(textOfEl(viewEl(app)), /no Desired Outcome section/);
  });
});

// Adversarial where: research with no findings table (or findings only inside a
// fence, or a table lacking a Finding column) throws or draws phantom bars and
// rows; a `\|` in a cell splits the finding in two; an unmatched backtick in a
// cell swallows the cells after it.
test("a research document with no readable findings table draws an empty view, and cells with pipes or a lone backtick keep their columns", async (t) => {
  const head = "---\ntype: research\n---\n# R\n\n## Findings\n\n";
  const table = (rows) => ["| # | Finding | Conf. | Grade | Evidence |", "|---|---|---|---|---|", ...rows, ""].join("\n");
  const rows = [
    ["prose only", head + "Nothing tabulated yet.\n"],
    ["table in a fence", head + "```\n" + table(["| 1 | Hidden | high | high | e |"]) + "```\n"],
    ["table without a Finding column", head + "| # | Claim | Conf. |\n|---|---|---|\n| 1 | X | high |\n"],
    ["rows without a numeric first cell", head + table(["| a | Word | high | high | e |"])],
  ];
  for (const [name, text] of rows) {
    await t.test(name, async () => {
      assert.deepEqual(CompassReview.parseResearchFindings(text), []);
      const { app, plugin } = await loaded({ [RP]: text });
      await openDoc(app, RP);
      await plugin.openViewPanel();
      await settle();
      assert.equal(viewEl(app).querySelectorAll(".compass-research-view").length, 1);
      assert.equal(findingRows(app).length, 0);
      assert.equal(viewEl(app).querySelectorAll(".compass-section-bar").length, 0);
    });
  }
  await t.test("an escaped pipe and a pipe in a code span keep the finding in one cell", () => {
    const f = CompassReview.parseResearchFindings(head + table(["| 1 | a \\| b and `x|y` | medium | low | ev |"]));
    assert.equal(f.length, 1);
    assert.equal(f[0].conf, "medium");
    assert.equal(f[0].evidence, "ev");
  });
  await t.test("a backtick left open in the finding cell does not eat the confidence", () => {
    const f = CompassReview.parseResearchFindings(head + table(["| 1 | uses the ` key | high | high | ev |"]));
    assert.equal(f.length, 1);
    assert.equal(f[0].conf, "high");
  });
});

// Adversarial where: showing a spec or research document leaves the plan board
// broken: a plan opened after them keeps their cards, draws no board, or the
// board loses its rows after a round trip through the other two views.
test("the plan board still draws after the view has shown a spec and a research document", async () => {
  const { app, plugin } = await loaded({ [P24]: PLAN_24, [SP]: CALLOUT, [RP]: SMALL_RESEARCH });
  await openDoc(app, P24);
  await plugin.openViewPanel();
  await settle();
  const rowsBefore = taskRows(app).map((r) => r.dataset.id || textOfEl(r));
  assert.ok(rowsBefore.length > 0);
  await openDoc(app, SP);
  await openDoc(app, RP);
  await openDoc(app, P24);
  assert.deepEqual(taskRows(app).map((r) => r.dataset.id || textOfEl(r)), rowsBefore);
  assert.equal(viewEl(app).querySelectorAll(".compass-spec-view").length, 0);
  assert.equal(viewEl(app).querySelectorAll(".compass-research-view").length, 0);
});

// ---- what changed since a review ----
//
// When the review of a document was sent before, `compass review` saves
// `git diff <sha> -- <file>` for each listed file as `<id>.changes.diff` beside
// the request. The view panel reads it for the open file and draws the changes.
//
//   CompassReview.changesPathFor(requestPath) -> path of the diff beside a request
//   CompassReview.parseChanges(diffText, docText, docPath) -> groups
//       diffText: git's unified diff, one or more files (paths from the
//       repository top); docText: the document as it is now; docPath: its path in
//       the Obsidian vault, which equals the diff's path or ends it on a "/"
//       boundary. Only that file's hunks are read.
//       groups: [{ heading, line, hunks: [{ line, rows }] }] in document order,
//       one group per heading line (heading: its title, line: its 1-based
//       line; both null for changes above the first heading), hunks in diff order,
//       hunk.line the first changed line in the new text (1-based), rows
//       [{ kind: "ctx" | "del" | "add", parts: [{ text, changed }] }] with
//       the line's text split into parts whose texts join back to the line.
//
// DOM in the view panel for a document whose pending review has the diff:
//   .compass-changes          the section, one per view
//   .compass-changes-group    one per group, its .compass-changes-heading
//                             holding the heading title
//   .compass-change-hunk      one per hunk, with a .compass-change-open control
//                             that opens the document at hunk.line
//   .compass-change-row       one per row, class is-ctx | is-del | is-add,
//                             .compass-change-word spans holding the changed parts

// A unified diff of `rel` between two line arrays of equal length, git's default
// three lines of context, hunks merged where their context touches.
function replDiff(rel, oldLines, newLines, tab = "") {
  const spans = [];
  oldLines.forEach((l, i) => {
    if (l === newLines[i]) return;
    const lo = Math.max(0, i - 3);
    const hi = Math.min(oldLines.length - 1, i + 3);
    const last = spans[spans.length - 1];
    if (last && lo <= last.hi + 1) last.hi = hi; else spans.push({ lo, hi });
  });
  const out = [`diff --git a/${rel} b/${rel}`, "index 1111111..2222222 100644", `--- a/${rel}${tab}`, `+++ b/${rel}${tab}`];
  for (const { lo, hi } of spans) {
    out.push(`@@ -${lo + 1},${hi - lo + 1} +${lo + 1},${hi - lo + 1} @@`);
    for (let i = lo; i <= hi; i++) {
      if (oldLines[i] === newLines[i]) out.push(" " + oldLines[i]);
      else out.push("-" + oldLines[i], "+" + newLines[i]);
    }
  }
  return out.join("\n") + "\n";
}
const fileHead = (rel) => [`diff --git a/${rel} b/${rel}`, "index 1111111..2222222 100644", `--- a/${rel}`, `+++ b/${rel}`];
const joined = (lines) => lines.join("\n") + "\n";
const changeSummary = (groups) => groups.map((g) => [g.heading, g.line, g.hunks.length]);
const rowText = (r) => r.parts.map((p) => p.text).join("");
const marked = (r) => r.parts.filter((p) => p.changed).map((p) => p.text);
const rowsOf = (groups) => groups.flatMap((g) => g.hunks.flatMap((h) => h.rows));
const SPEC_REL = ".compass/specs/a.md";

// Adversarial where: a hunk is filed under the heading nearest its start or its
// end instead of the one above its first changed line (git's context lines
// reach into the next section and back into the previous one); a deletion
// directly before a heading moves under that heading; a heading-looking line in
// a code fence, or a heading the change itself adds, is mishandled; changes
// above the first heading get a phantom group; two headings with one title merge,
// or two hunks under one heading split; CRLF text leaves "\r" in titles and rows.
test("the parser groups each hunk under the heading above its first changed line", async (t) => {
  const filler = (n) => Array.from({ length: n }, (_, i) => `f${i + 1}`);
  const crlf = (s) => s.replace(/\n/g, "\r\n");
  const sameTitleOld = ["## Notes", "n1", ...filler(10), "## Notes", "n2", "tail"];
  const sameTitleNew = sameTitleOld.map((l) => (l === "n1" || l === "n2" ? l + " new" : l));
  const oneHeadOld = ["## N", "x1", ...filler(12), "x2"];
  const oneHeadNew = oneHeadOld.map((l) => (l === "x1" || l === "x2" ? l + " new" : l));
  const rows = [
    ["a heading inside the trailing context belongs to the next section",
      replDiff(SPEC_REL, ["# T", "## A", "a1", "a2 old", "## B", "b1"], ["# T", "## A", "a1", "a2", "## B", "b1"]),
      joined(["# T", "## A", "a1", "a2", "## B", "b1"]), [["A", 2, 1]]],
    ["a heading inside the leading context is above the change",
      replDiff(SPEC_REL, ["# T", "intro", "## B", "b1", "b2 old", "b3"], ["# T", "intro", "## B", "b1", "b2", "b3"]),
      joined(["# T", "intro", "## B", "b1", "b2", "b3"]), [["B", 3, 1]]],
    ["a deletion right before a heading sits under the heading it was deleted from",
      joined([...fileHead(SPEC_REL), "@@ -1,6 +1,5 @@", " # T", " ## A", " keep", "-gone", " ## B", " text"]),
      joined(["# T", "## A", "keep", "## B", "text"]), [["A", 2, 1]]],
    ["a change above the first heading has no heading",
      replDiff(SPEC_REL, ["---", "type: spec", "---", "intro old", "## A", "x"], ["---", "type: spec", "---", "intro", "## A", "x"]),
      joined(["---", "type: spec", "---", "intro", "## A", "x"]), [[null, null, 1]]],
    ["a heading-like line in a code fence is not a heading",
      replDiff(SPEC_REL, ["## A", "a1", "```", "# not a heading", "old code", "```"], ["## A", "a1", "```", "# not a heading", "code", "```"]),
      joined(["## A", "a1", "```", "# not a heading", "code", "```"]), [["A", 1, 1]]],
    ["an added heading line groups under itself",
      joined([...fileHead(SPEC_REL), "@@ -1,2 +1,4 @@", " ## A", " a1", "+## New", "+n1"]),
      joined(["## A", "a1", "## New", "n1"]), [["New", 3, 1]]],
    ["two headings with one title are two groups", replDiff(SPEC_REL, sameTitleOld, sameTitleNew),
      joined(sameTitleNew), [["Notes", 1, 1], ["Notes", 13, 1]]],
    ["two hunks under one heading are one group", replDiff(SPEC_REL, oneHeadOld, oneHeadNew), joined(oneHeadNew), [["N", 1, 2]]],
    ["CRLF text leaves no carriage return in the title", crlf(replDiff(SPEC_REL, ["## A", "a1", "a2 old"], ["## A", "a1", "a2"])),
      crlf(joined(["## A", "a1", "a2"])), [["A", 1, 1]]],
  ];
  for (const [name, diff, doc, expected] of rows) {
    await t.test(name, () => {
      const groups = CompassReview.parseChanges(diff, doc, SPEC_REL);
      assert.deepEqual(changeSummary(groups), expected);
      for (const r of rowsOf(groups)) assert.ok(!/[\r\n]/.test(rowText(r)), `row text holds a line break: ${JSON.stringify(rowText(r))}`);
    });
  }
});

// Adversarial where: the changed words of a replaced line are the whole line
// (or none), the unchanged words around them are marked, a pipe or a punctuation
// mark glues two words so the neighbour is marked too, or a context row is marked.
test("the parser marks the changed words of a replaced line on both sides", async (t) => {
  const rows = [
    ["one word", ["# T", "The quick fox jumps.", "x"], ["# T", "The slow fox jumps.", "x"], ["quick"], ["slow"]],
    ["two separate words", ["# T", "red car stops", "x"], ["# T", "blue car starts", "x"], ["red", "stops"], ["blue", "starts"]],
    ["a table cell between pipes", ["# T", "| a | b |", "x"], ["# T", "| a | c |", "x"], ["b"], ["c"]],
  ];
  for (const [name, oldLines, newLines, del, add] of rows) {
    await t.test(name, () => {
      const groups = CompassReview.parseChanges(replDiff(SPEC_REL, oldLines, newLines), joined(newLines), SPEC_REL);
      const all = rowsOf(groups);
      assert.deepEqual(all.map((r) => r.kind), ["ctx", "del", "add", "ctx"]);
      assert.deepEqual(all.map(rowText), [oldLines[0], oldLines[1], newLines[1], oldLines[2]]);
      assert.deepEqual(marked(all[1]), del);
      assert.deepEqual(marked(all[2]), add);
      assert.deepEqual(marked(all[0]).concat(marked(all[3])), []);
    });
  }
});

// Adversarial where: the diff of a file is looked for by exact path (the vault
// sits below the repository top, so a vault path is shorter than git's), by a
// plain suffix that also matches "myspecs/a.md" for "specs/a.md", or a name with
// a space (git ends the ---/+++ lines of such a name with a tab) finds nothing;
// the hunks of another file in the same diff are read as this file's.
test("the parser reads only the hunks of the file whose path ends the diff's path on a folder boundary", async (t) => {
  const aOld = ["## A", "a1 old"];
  const aNew = ["## A", "a1"];
  const docA = joined(aNew);
  const bOld = ["b1", "b2"];
  const bNew = ["b1", "b2 new"];
  const cases = [
    ["a vault path shorter than the repository path", replDiff(".compass/specs/b.md", bOld, bNew) + replDiff(SPEC_REL, aOld, aNew), "specs/a.md", ["a1 old", "a1"]],
    ["the full path", replDiff(SPEC_REL, aOld, aNew), SPEC_REL, ["a1 old", "a1"]],
    ["a name with a space and tab-ended header lines", replDiff(".compass/specs/my doc.md", aOld, aNew, "\t"), "specs/my doc.md", ["a1 old", "a1"]],
    ["a file the diff does not hold", replDiff(".compass/specs/b.md", bOld, bNew), "specs/a.md", []],
    ["a longer folder name that ends the same", replDiff(".compass/myspecs/a.md", aOld, aNew), "specs/a.md", []],
  ];
  for (const [name, diff, docPath, texts] of cases) {
    await t.test(name, () => {
      const groups = CompassReview.parseChanges(diff, docA, docPath);
      assert.deepEqual(rowsOf(groups).filter((r) => r.kind !== "ctx").map(rowText), texts);
    });
  }
  await t.test("the diff path beside a request", () => {
    assert.equal(CompassReview.changesPathFor("tmp/review/1.request.json"), "tmp/review/1.changes.diff");
    assert.equal(CompassReview.changesPathFor(".compass/tmp/review/20261028T010101-ab12cd.request.json"), ".compass/tmp/review/20261028T010101-ab12cd.changes.diff");
  });
});

// Adversarial where: a removed line "-- y" prints as "--- y" and an added
// line "++ x" as "+++ x", which a parser reads as file headers, so the hunk
// ends early, a file starts, or the rows vanish; git's "\ No newline at end of
// file" marker becomes a row.
test("the parser keeps lines that look like file headers and skips the no-newline marker", () => {
  const diff = replDiff(SPEC_REL, ["## A", "-- y", "z"], ["## A", "++ x", "z"]) + "\\ No newline at end of file\n";
  assert.ok(diff.includes("\n--- y\n") && diff.includes("\n+++ x\n"), "fixture error: the lookalike lines are missing");
  const groups = CompassReview.parseChanges(diff, joined(["## A", "++ x", "z"]), SPEC_REL);
  assert.deepEqual(changeSummary(groups), [["A", 1, 1]]);
  const all = rowsOf(groups);
  assert.deepEqual(all.map((r) => r.kind), ["ctx", "del", "add", "ctx"]);
  assert.deepEqual(all.map(rowText), ["## A", "-- y", "++ x", "z"]);
});

// ---- the changes in the view panel ----

const SPEC_CHANGED_OLD = [
  "---", "type: spec", "title: S", "---", "# S", "", "## Problem", "", "The quick fox jumps.", "", "## Desired Outcome", "",
  "Line one", "Line two", "Line three", "", "## Notes", "", "A note.",
];
const SPEC_CHANGED_NEW = SPEC_CHANGED_OLD.map((l) => (l === "The quick fox jumps." ? "The slow fox jumps." : l === "A note." ? "A memo." : l));
const SPEC_A = "specs/a.md";
const REVIEW_DIR = "tmp/review";
const reviewFiles = (id, main, extra = {}) => ({ [`${REVIEW_DIR}/${id}.request.json`]: req(id, main, extra) });
const sectionsIn = (app) => viewEl(app).querySelectorAll(".compass-changes");
const groupEls = (app) => viewEl(app).querySelectorAll(".compass-changes-group");
const headingOfGroup = (g) => textOfEl(g.querySelector(".compass-changes-heading")).trim();
const wordsIn = (el, kind) => el.querySelectorAll(".compass-change-row").filter((r) => r.cls.split(" ").includes(kind))
  .flatMap((r) => r.querySelectorAll(".compass-change-word").map((w) => w.text));
async function viewWith(files, open) {
  const r = await loaded(files);
  await openDoc(r.app, open);
  await r.plugin.openViewPanel();
  await settle();
  return r;
}

// Adversarial where: the saved diff is never read, the changes are listed flat
// instead of under the heading each sits in (the hunk's leading context holds
// the title above and its trailing context the title below), the changed words
// are not marked or the whole line is, a document vault-relative to a shorter
// path than git's is not matched, or a click opens the hunk's first context line
// or the line 1-based instead of the first changed line, 0-based.
test("a spec with a pending review and a saved diff shows its changes under their headings, with the changed words marked, and a click opens the line", async () => {
  const diff = replDiff(SPEC_REL, SPEC_CHANGED_OLD, SPEC_CHANGED_NEW);
  const { app } = await viewWith({
    [SPEC_A]: joined(SPEC_CHANGED_NEW), ...reviewFiles("1", SPEC_A), [`${REVIEW_DIR}/1.changes.diff`]: diff,
  }, SPEC_A);
  assert.equal(sectionsIn(app).length, 1);
  const groups = groupEls(app);
  assert.deepEqual(groups.map(headingOfGroup), ["Problem", "Notes"]);
  assert.deepEqual([wordsIn(groups[0], "is-del"), wordsIn(groups[0], "is-add")], [["quick"], ["slow"]]);
  assert.deepEqual([wordsIn(groups[1], "is-del"), wordsIn(groups[1], "is-add")], [["note"], ["memo"]]);
  assert.equal(groups.every((g) => g.querySelectorAll(".compass-change-hunk").length === 1), true);
  for (const [group, line] of [[groups[0], 9], [groups[1], 19]]) {
    const before = app.opened.length;
    await clickOn(group.querySelector(".compass-change-hunk").querySelector(".compass-change-open"));
    await settle();
    assert.equal(app.opened.length, before + 1);
    const last = app.opened[app.opened.length - 1];
    assert.equal(last.path, SPEC_A);
    assert.equal(last.state && last.state.eState && last.state.eState.line, line - 1);
  }
});

// Adversarial where: the section appears with no saved diff, outlives the answer
// to its review, or fills with the changes of another file of a several-file
// review.
test("no changes are shown without a saved diff, after the review is answered, or for a file the diff does not hold", async (t) => {
  const text = joined(SPEC_CHANGED_NEW);
  const diff = replDiff(SPEC_REL, SPEC_CHANGED_OLD, SPEC_CHANGED_NEW);
  const rows = [
    ["no diff file", { [SPEC_A]: text, ...reviewFiles("1", SPEC_A) }, true],
    ["a verdict already written", { [SPEC_A]: text, ...reviewFiles("1", SPEC_A), [`${REVIEW_DIR}/1.changes.diff`]: diff,
      [`${REVIEW_DIR}/1.verdict.json`]: JSON.stringify({ id: "1", file: SPEC_A, verdict: "approved", notes: "", at: "t" }) }, true],
    ["a diff of the other file in a two-file review", { [SPEC_A]: text, "specs/b.md": "---\ntype: spec\n---\n# B\n",
      ...reviewFiles("1", "specs/b.md", { files: [{ file: "specs/b.md", why: null }, { file: SPEC_A, why: null }] }),
      [`${REVIEW_DIR}/1.changes.diff`]: replDiff(".compass/specs/b.md", ["b1", "b2"], ["b1", "b2 new"]) }, false],
  ];
  for (const [name, files, noSection] of rows) {
    await t.test(name, async () => {
      const { app } = await viewWith(files, SPEC_A);
      assert.equal(viewEl(app).querySelectorAll(".compass-change-hunk").length, 0);
      assert.equal(viewEl(app).querySelectorAll(".compass-change-row").length, 0);
      if (noSection) assert.equal(sectionsIn(app).length, 0);
    });
  }
});

// Adversarial where: the changes are wired to the spec view alone, so a plan or
// a research document under review shows none; a long document's heading is
// taken from the wrong line; the trailing context of a research table reaches
// the next section's heading.
test("a plan and a research document with a pending review show their changes under the heading each sits in", async (t) => {
  const planOld = PLAN_24.split("\n");
  const planNew = planOld.map((l, i) => (i === 176 ? l.replace("complexity: M,", "complexity: L,") : l));
  assert.notEqual(planOld[176], planNew[176], "fixture error: line 177 is not the TASK-227 line");
  const resOld = SMALL_RESEARCH.split("\n");
  const resNew = resOld.map((l) => (l === "| 3 | Third | high | high | ev-3 |" ? "| 3 | Third | high | high | ev-9 |" : l));
  const rows = [
    ["plan", P24, planOld, planNew, "Wave 4 (detailed): the app draws", ["M"], ["L"]],
    ["research", RP, resOld, resNew, "A. First (axis 1)", ["ev-3"], ["ev-9"]],
  ];
  for (const [name, doc, oldLines, newLines, heading, del, add] of rows) {
    await t.test(name, async () => {
      const { app } = await viewWith({
        [doc]: newLines.join("\n"), ...reviewFiles("1", doc), [`${REVIEW_DIR}/1.changes.diff`]: replDiff(doc, oldLines, newLines),
      }, doc);
      assert.equal(sectionsIn(app).length, 1);
      const groups = groupEls(app);
      assert.deepEqual(groups.map(headingOfGroup), [heading]);
      assert.deepEqual([wordsIn(groups[0], "is-del"), wordsIn(groups[0], "is-add")], [del, add]);
    });
  }
});

// ---- what changed since a review: hostile diffs and request files ----

// Adversarial where: the diff's path is matched by a plain suffix, so in a
// vault whose root sits below the repository top a unit's file
// ".compass/unit/specs/a.md" is read as the vault's "specs/a.md" and its rows
// are mixed into that document's changes; the shortest matching path is the
// vault's own file.
test("the parser keeps a document apart from a deeper file that ends in the same path", () => {
  const old = ["## A", "a1 old"];
  const now = ["## A", "a1"];
  const diff = replDiff(".compass/unit/specs/a.md", ["## A", "unit old"], ["## A", "unit"]) + replDiff(".compass/specs/a.md", old, now);
  const groups = CompassReview.parseChanges(diff, joined(now), "specs/a.md");
  assert.deepEqual(rowsOf(groups).filter((r) => r.kind !== "ctx").map(rowText), ["a1 old", "a1"]);
});

// Adversarial where: diffs git writes without text hunks (a binary file, a pure
// rename, a mode change) throw or draw an empty group; a new file (--- /dev/null)
// or a hunk of a shrunken document puts the open-at line at 0 or past the end
// of the text, so the click opens nothing.
test("the parser draws nothing for diffs without hunks and keeps every open-at line inside the document", async (t) => {
  const binary = `diff --git a/${SPEC_REL} b/${SPEC_REL}\nindex 1111111..2222222 100644\nBinary files a/${SPEC_REL} and b/${SPEC_REL} differ\n`;
  const renamed = `diff --git a/old.md b/${SPEC_REL}\nsimilarity index 100%\nrename from old.md\nrename to ${SPEC_REL}\n`;
  const mode = `diff --git a/${SPEC_REL} b/${SPEC_REL}\nold mode 100644\nnew mode 100755\n`;
  const added = [`diff --git a/${SPEC_REL} b/${SPEC_REL}`, "new file mode 100644", "index 0000000..2222222", "--- /dev/null", `+++ b/${SPEC_REL}`,
    "@@ -0,0 +1,2 @@", "+## A", "+a1"].join("\n") + "\n";
  const farHunk = replDiff(SPEC_REL, [...Array(40).fill("x"), "tail old"], [...Array(40).fill("x"), "tail"]);
  const rows = [
    ["binary", binary, "## A\n", []],
    ["pure rename", renamed, "## A\n", []],
    ["mode change", mode, "## A\n", []],
    ["new file", added, joined(["## A", "a1"]), [1]],
    ["hunk below the end of a shrunken document", farHunk, ["## A", "a1", "tail"].join(String.fromCharCode(10)), [3]],
    ["an empty document", farHunk, "", [1]],
    ["empty diff text", "", "## A\n", []],
  ];
  for (const [name, diff, doc, lines] of rows) {
    await t.test(name, () => {
      const groups = CompassReview.parseChanges(diff, doc, SPEC_REL);
      assert.deepEqual(groups.flatMap((g) => g.hunks.map((h) => h.line)), lines);
    });
  }
});

// Adversarial where: the word comparison drops or doubles text for lines made of
// its own separators, non-ASCII text or very long table rows, so a row no longer
// reads as the line git printed; the cost guard for long lines loses the line.
test("the parser keeps the text of a replaced line whole whatever it holds", async (t) => {
  const long = (w) => Array.from({ length: 500 }, (_, i) => `${w}${i}`).join(" ");
  const rows = [
    ["only separators", "|,.;:()`[]*|", "|;.,:)(`][*|"],
    ["non-ASCII and emoji", "café ☃ 😀 naïve", "cafe ☃ 😀 naïve!"],
    ["trailing whitespace only", "x ", "x"],
    ["lines past the cost guard", long("a"), long("b")],
  ];
  for (const [name, before, after] of rows) {
    await t.test(name, () => {
      const groups = CompassReview.parseChanges(replDiff(SPEC_REL, ["## A", before], ["## A", after]), joined(["## A", after]), SPEC_REL);
      const all = rowsOf(groups);
      assert.deepEqual(all.map((r) => r.kind), ["ctx", "del", "add"]);
      assert.equal(rowText(all[1]), before);
      assert.equal(rowText(all[2]), after);
    });
  }
});

// Adversarial where: the saved diff is taken from a request that is not the
// newest pending one for the file (a stale older request's diff shows under
// a newer review that has none), from a request of another surface, or the
// plugin only looks in "tmp/review" so a project-rooted Obsidian vault
// (".compass/tmp/review", file paths led by ".compass/") shows nothing.
test("the changes come from the newest pending request of this surface in either review folder", async (t) => {
  const text = joined(SPEC_CHANGED_NEW);
  const diff = replDiff(SPEC_REL, SPEC_CHANGED_OLD, SPEC_CHANGED_NEW);
  const rows = [
    ["a newer pending request without a diff hides an older one's diff",
      { [SPEC_A]: text, ...reviewFiles("20260101T000001-aaaaaa", SPEC_A), [`${REVIEW_DIR}/20260101T000001-aaaaaa.changes.diff`]: diff,
        ...reviewFiles("20260101T000002-bbbbbb", SPEC_A) }, SPEC_A, 0],
    ["a request of another surface carries no changes for this one",
      { [SPEC_A]: text, [`${REVIEW_DIR}/1.request.json`]: req("1", SPEC_A, { surface: "vscode" }), [`${REVIEW_DIR}/1.changes.diff`]: diff }, SPEC_A, 0],
    ["a project-rooted vault keeps its review folder under .compass",
      { [".compass/specs/a.md"]: text, [".compass/tmp/review/1.request.json"]: req("1", ".compass/specs/a.md"),
        [".compass/tmp/review/1.changes.diff"]: diff }, ".compass/specs/a.md", 1],
  ];
  for (const [name, files, open, sections] of rows) {
    await t.test(name, async () => {
      const { app } = await viewWith(files, open);
      assert.equal(sectionsIn(app).length, sections);
    });
  }
});

// Adversarial where: a saved diff that is not a diff (empty, text, truncated
// mid-hunk, a hunk header with absurd counts) throws in the draw, so the plan
// board loses its task rows instead of only losing the changes section.
test("a plan board keeps its task rows when the saved diff is empty, not a diff or cut short", async (t) => {
  const withDiff = (diff) => ({ [P24]: PLAN_24, ...reviewFiles("1", P24), ...(diff === null ? {} : { [`${REVIEW_DIR}/1.changes.diff`]: diff }) });
  const base = await viewWith(withDiff(null), P24);
  const expected = taskRows(base.app).map((r) => r.dataset.id || textOfEl(r));
  assert.ok(expected.length > 0, "fixture error: the plan has no task rows");
  const rows = [
    ["an empty diff file", ""],
    ["text that is not a diff", "this is not a diff\n\u0000\u0001 binary-ish"],
    ["a hunk cut short", `diff --git a/${P24} b/${P24}\n--- a/${P24}\n+++ b/${P24}\n@@ -170,9 +170,9 @@\n context\n-gone`],
    ["a hunk header with absurd counts", `diff --git a/${P24} b/${P24}\n--- a/${P24}\n+++ b/${P24}\n@@ -1,999999 +1,999999 @@\n-a\n+b\n`],
  ];
  for (const [name, diff] of rows) {
    await t.test(name, async () => {
      const { app } = await viewWith(withDiff(diff), P24);
      assert.deepEqual(taskRows(app).map((r) => r.dataset.id || textOfEl(r)), expected);
    });
  }
});

// ---- the pipeline strip of a spec ----
//
// The view of a spec also shows where the spec stands: spec, research, plan,
// build and validate as one strip, each stage read from the properties of the
// plans and research documents that list the spec in `depends_on` and from the
// plan's task lines, with what waits on the human and what runs next.
//
// Statics:
//   CompassReview.pipelineFor(specPath, docs) -> { stages, waits, next, plans, research }
//       specPath: vault-relative path of the spec; docs: [{ path, text }], every
//       markdown document of the vault in any order, the spec itself included.
//       stages: [{ key, name, state, line, path }] in the order spec, research,
//         plan, build, validate. A spec that no plan or research document lists
//         has the spec stage alone. key is "spec" | "research" | "plan" | "build" |
//         "validate"; state is "done" | "current" | "ready" | "waiting" | "todo" |
//         "none"; line is the plain-words text drawn in the stage; path is the
//         document the stage opens, or null.
//         spec: done when status is approved, active or done, else waiting.
//         research: done when every linked research document is complete or done,
//           current otherwise.
//         plan: waiting while the first linked plan's status is not approved,
//           active or done, else done; its line names the plan id and the status.
//         build: todo while the plan waits; ready with no task done; current with
//           some done; done once every counted task line is done and at least one
//           exists. validate: ready when the build is done, else todo; path null.
//       waits: [{ text, path }] the approvals the human owes, spec first, then plan.
//       next: [{ id, title, line, path }] the plan's tasks that are ready to run
//         (not done, not intent-only, no open dependency), in file order.
//       plans: [{ path, id, status, done, open }] linked plans in the order of docs;
//         id is the PLAN-NNN of the file name; done and open count the task lines
//         parsePlanTasks reads (fenced and "Wave n elaborated" quotations left out).
//       research: [{ path, status }].
//       A document is linked when its own `depends_on` property holds a link whose
//       target is the spec: the link's path (without `#heading`, `|alias` and
//       extension) equals the spec path or ends with it on a folder boundary, or
//       the spec path ends with the link on a folder boundary; a folder spec
//       (`<folder>/index.md`) answers to its folder. Only type plan and type
//       research documents are read as stages.
//
// DOM (inside .compass-spec-view of the view panel):
//   .compass-pipeline        one per spec in view
//   .compass-pipe-stage      one per stage in order, dataset.key, dataset.state; holds
//                            .compass-pipe-name (the stage name) and .compass-pipe-line
//                            (its line). A stage with a path opens it when clicked; one
//                            without has no click handler.
//   .compass-pipe-waits      always present; one .compass-pipe-wait per wait, each with
//                            an "Open" button that opens the wait's path
//   .compass-pipe-next       always present; one .compass-pipe-task per next task,
//                            dataset.id "TASK-NNN", its text holding the id and the title
// The plugin lists the vault's documents with app.vault.getMarkdownFiles() and reads
// each with vault.adapter.read(path). A change to any listed document redraws the
// strip of the spec in view.

const PS_STEM = "SPEC-031-garden-plans-are-visual";
const PS_SPEC = `specs/planner/${PS_STEM}.md`;
const PS_PLAN = "plans/PLAN-024-garden-plans-are-visual.md";
const PS_RES = "research/planner/RESEARCH-garden-plans-are-visual.md";
const PS_SPEC_TEXT = SPEC_FILES["SPEC-031-garden-plans-are-visual.md"];
const PS_LESSON = "---\ntype: lesson\nstatus: active\n---\nx\n";
const psDoc = (type, status, fm = "", body = "") => `---\ntype: ${type}\nstatus: ${status}\n${fm}\n---\n# T\n\n${body}\n`;
const psSpec = (status = "approved") => psDoc("spec", status);
const psTasks = (marks) => marks.map((m, i) => `- [${m}] TASK-${i + 1}: work ${i + 1} - complexity: S, depends_on: none`);
const psPlan = (status, lines, fm = `depends_on: ["[[${PS_STEM}]]"]`) => psDoc("plan", status, fm, `## Phase 1\n\n${lines.join("\n")}\n\nSee [[${PS_STEM}]].`);
const pipe = (specPath, docs) => CompassReview.pipelineFor(specPath, docs.map(([p, text]) => ({ path: p, text })));
const stageOf = (r, key) => r.stages.find((s) => s.key === key);
const stageKeys = (r) => r.stages.map((s) => s.key);

// Adversarial where: the counts come from every task-shaped line instead of the
// task lines the board reads (the four quoted lines in a fence make 12 open
// where the plan holds 8), the stage names a plan that is not approved, the
// next tasks include ones still waiting on an open dependency (TASK-206 waits
// on TASK-202), or the strip depends on the order of the vault's documents.
test("for SPEC-031 the strip names PLAN-024 as approved with its done and open counts equal to its task lines", () => {
  const done = EXPECT_24.filter((t) => t.status === "done").length;
  const open = EXPECT_24.length - done;
  assert.deepEqual([done, open], [15, 8], "fixture error: expected counts");
  const naiveOpen = PLAN_24.split("\n").filter((l) => /^- \[ \] TASK-\d+:/.test(l)).length;
  assert.ok(naiveOpen > open, "fixture error: the plan quotes task lines in a fence");
  const r = pipe(PS_SPEC, [["notes/n.md", PS_LESSON], [PS_RES, RESEARCH_TEXT], [PS_PLAN, PLAN_24], [PS_SPEC, PS_SPEC_TEXT]]);
  assert.deepEqual(stageKeys(r), ["spec", "research", "plan", "build", "validate"]);
  assert.deepEqual(r.plans, [{ path: PS_PLAN, id: "PLAN-024", status: "approved", done: 15, open: 8 }]);
  assert.deepEqual(r.research, [{ path: PS_RES, status: "complete" }]);
  assert.match(stageOf(r, "plan").line, /PLAN-024/);
  assert.match(stageOf(r, "plan").line, /approved/);
  assert.equal(stageOf(r, "plan").path, PS_PLAN);
  assert.equal(stageOf(r, "research").path, PS_RES);
  assert.equal(stageOf(r, "spec").path, PS_SPEC);
  assert.match(stageOf(r, "build").line, /\b15\b/);
  assert.deepEqual(r.stages.map((s) => [s.key, s.state]), [["spec", "done"], ["research", "done"], ["plan", "done"], ["build", "current"], ["validate", "todo"]]);
  assert.equal(stageOf(r, "validate").path, null);
  assert.deepEqual(r.waits, []);
  assert.deepEqual(r.next.map((t) => [t.id, t.line, t.path]), [["TASK-202", 171, PS_PLAN], ["TASK-204", 186, PS_PLAN]]);
  assert.ok(r.next.every((t) => typeof t.title === "string" && t.title.length > 0));
});

// Adversarial where: a document counts as linking the spec because its text
// merely mentions the stem (a body link, the summary, `supersedes`), because the
// stem is a prefix or a suffix of another name, because a bare `index` or the
// same stem in another folder matches, or because the link carries an alias or
// heading, sits last in a list, or is written as a block list and is missed.
test("a document links the spec only through a depends_on link whose target is the spec", async (t) => {
  const FOLDER = "specs/SPEC-002-tile-editor/index.md";
  const CHILD = "specs/SPEC-002-tile-editor/SPEC-001-master-material.md";
  const dep = (...links) => `depends_on: [${links.map((l) => `"[[${l}]]"`).join(", ")}]`;
  const rows = [
    ["a bare stem", PS_SPEC, "plan", dep(PS_STEM), true],
    ["a path-qualified link", PS_SPEC, "plan", dep(`specs/planner/${PS_STEM}`), true],
    ["a heading and an alias", PS_SPEC, "plan", dep(`specs/planner/${PS_STEM}#Problem|the spec`), true],
    ["the last of three links", PS_SPEC, "plan", dep("SPEC-001-other", "RESEARCH-other", `specs/planner/${PS_STEM}`), true],
    ["a block list", PS_SPEC, "plan", `depends_on:\n  - "[[SPEC-001-other]]"\n  - "[[${PS_STEM}]]"`, true],
    ["a research document", PS_SPEC, "research", dep(PS_STEM), true],
    ["a folder spec by its folder name", FOLDER, "plan", dep("SPEC-002-tile-editor"), true],
    ["a folder spec by its folder path", FOLDER, "plan", dep("specs/SPEC-002-tile-editor"), true],
    ["a folder spec by its index path and alias", FOLDER, "plan", dep("specs/SPEC-002-tile-editor/index|tile editor"), true],
    ["a bare index names no folder spec", FOLDER, "plan", dep("index"), false],
    ["a child by its folder-qualified path", CHILD, "plan", dep("SPEC-002-tile-editor/SPEC-001-master-material"), true],
    ["a child by its bare stem", CHILD, "plan", dep("SPEC-001-master-material"), true],
    ["the parent link does not reach the child", CHILD, "plan", dep("SPEC-002-tile-editor"), false],
    ["the stem inside the summary only", PS_SPEC, "plan", `depends_on: []\nsummary: "builds on [[${PS_STEM}]]"`, false],
    ["supersedes holds the link", PS_SPEC, "plan", `supersedes: "[[${PS_STEM}]]"`, false],
    ["an empty depends_on", PS_SPEC, "plan", "depends_on: []", false],
    ["a longer stem that starts with ours", PS_SPEC, "plan", dep(`${PS_STEM}-extra`), false],
    ["a longer name that ends with our stem", PS_SPEC, "plan", dep(`OLD-${PS_STEM}`), false],
    ["the same stem in another folder", PS_SPEC, "plan", dep(`specs/other/${PS_STEM}`), false],
    ["a lesson that depends on the spec", PS_SPEC, "lesson", dep(PS_STEM), false],
    ["a decision that depends on the spec", PS_SPEC, "decision", dep(PS_STEM), false],
    ["a child spec that depends on the spec", PS_SPEC, "spec", dep(PS_STEM), false],
  ];
  for (const [name, specPath, type, fm, linked] of rows) {
    await t.test(name, () => {
      const doc = psDoc(type, "approved", fm, `${psTasks([" "]).join("\n")}\n[[${PS_STEM}]] and [[SPEC-002-tile-editor]]`);
      const r = pipe(specPath, [[specPath, psSpec()], ["docs/x.md", doc]]);
      assert.equal(r.plans.length + r.research.length, linked ? 1 : 0);
      assert.equal(stageKeys(r).includes(type === "research" ? "research" : "plan"), (type === "research" || type === "plan") && linked);
    });
  }
});

// Adversarial where: the approval words are tested loosely so a draft or a
// plan in review counts as approved (the boundary sits between `review` and
// `approved`), the build stage jumps at the wrong task (0, 1 and all done are
// the three edges), uppercase [X] is not a done box, the wait for the spec or
// plan is missing or in the wrong order, or a task the plan quotes in an
// elaborated section is counted.
test("the plan, build and validate stages and the waits follow the statuses and the task boxes", async (t) => {
  const quoted = ["## Wave 1 elaborated", "", "- [ ] TASK-90: quoted", "- [x] TASK-91: quoted"];
  const rows = [
    ["approved, none done", "approved", "approved", psTasks([" ", " "]), ["done", "ready", "todo"], [0, 2], []],
    ["approved, one of two done", "approved", "approved", psTasks(["x", " "]), ["done", "current", "todo"], [1, 1], []],
    ["approved, all done", "approved", "approved", psTasks(["x", "x"]), ["done", "done", "ready"], [2, 0], []],
    ["an uppercase X is done", "approved", "approved", psTasks(["X"]), ["done", "done", "ready"], [1, 0], []],
    ["quoted tasks in an elaborated section are not counted", "approved", "approved", [...psTasks(["x"]), "", ...quoted], ["done", "done", "ready"], [1, 0], []],
    ["a plan in review waits", "approved", "review", psTasks([" "]), ["waiting", "todo", "todo"], [0, 1], [PS_PLAN]],
    ["a draft plan waits", "approved", "draft", psTasks(["x"]), ["waiting", "todo", "todo"], [1, 0], [PS_PLAN]],
    ["an active plan does not wait", "approved", "active", psTasks(["x", " "]), ["done", "current", "todo"], [1, 1], []],
    ["a done plan does not wait", "approved", "done", psTasks(["x"]), ["done", "done", "ready"], [1, 0], []],
    ["a draft spec waits and the approved plan does not", "draft", "approved", psTasks([" "]), ["done", "ready", "todo"], [0, 1], [PS_SPEC]],
    ["a spec in review waits", "review", "approved", psTasks([" "]), ["done", "ready", "todo"], [0, 1], [PS_SPEC]],
    ["a draft spec and a draft plan wait, the spec first", "draft", "draft", psTasks([" "]), ["waiting", "todo", "todo"], [0, 1], [PS_SPEC, PS_PLAN]],
  ];
  for (const [name, specStatus, planStatus, lines, [plan, build, validate], [done, open], waits] of rows) {
    await t.test(name, () => {
      const r = pipe(PS_SPEC, [[PS_SPEC, psSpec(specStatus)], [PS_PLAN, psPlan(planStatus, lines)]]);
      assert.deepEqual([stageOf(r, "plan").state, stageOf(r, "build").state, stageOf(r, "validate").state], [plan, build, validate]);
      assert.deepEqual([r.plans[0].done, r.plans[0].open], [done, open]);
      assert.deepEqual(r.waits.map((w) => w.path), waits);
      assert.ok(r.waits.every((w) => typeof w.text === "string" && w.text.length > 0));
      assert.equal(stageOf(r, "spec").state, specStatus === "draft" || specStatus === "review" ? "waiting" : "done");
    });
  }
});

// Adversarial where: "every task done" is vacuously true for a plan whose
// counted task lines number zero (none written, all in a fence, all in an
// elaborated section), so the build shows finished and validation shows ready.
test("a plan with no counted task lines is never a finished build", async (t) => {
  const rows = [
    ["no task lines", ["Nothing here yet."]],
    ["task lines only in a fence", ["```markdown", ...psTasks(["x", "x"]), "```"]],
    ["task lines only in an elaborated section", ["## Wave 2 elaborated", "", ...psTasks(["x"])]],
  ];
  for (const [name, lines] of rows) {
    await t.test(name, () => {
      const r = pipe(PS_SPEC, [[PS_SPEC, psSpec()], [PS_PLAN, psPlan("approved", lines)]]);
      assert.deepEqual([r.plans[0].done, r.plans[0].open], [0, 0]);
      assert.notEqual(stageOf(r, "build").state, "done");
      assert.notEqual(stageOf(r, "validate").state, "ready");
      assert.deepEqual(r.next, []);
    });
  }
});

// Adversarial where: one unfinished research document among complete ones
// still reads as done (the first document alone is judged), a draft counts as
// complete, or the research the strip names is another spec's.
test("the research stage is done only when every linked research document is complete or done", async (t) => {
  const res = (status, dep) => psDoc("research", status, `depends_on: ["[[${dep}]]"]`);
  const rows = [
    ["one complete", [["complete", PS_STEM]], "done", 1],
    ["one with status done", [["done", PS_STEM]], "done", 1],
    ["one draft", [["draft", PS_STEM]], "current", 1],
    ["complete then draft", [["complete", PS_STEM], ["draft", PS_STEM]], "current", 2],
    ["draft then complete", [["draft", PS_STEM], ["complete", PS_STEM]], "current", 2],
    ["a draft research of another spec is not ours", [["complete", PS_STEM], ["draft", "SPEC-999-other"]], "done", 1],
  ];
  for (const [name, list, state, linked] of rows) {
    await t.test(name, () => {
      const docs = list.map(([status, dep], i) => [`research/R${i}.md`, res(status, dep)]);
      const r = pipe(PS_SPEC, [[PS_SPEC, psSpec()], ...docs]);
      assert.equal(r.research.length, linked);
      assert.equal(stageOf(r, "research").state, state);
    });
  }
});

// Adversarial where: a spec that nothing links still draws a plan or research
// stage (the mockup's five always-on chevrons), the wait for its approval is
// lost, or plans and research of other specs leak into its strip.
test("a spec no document links shows only the spec stage", async (t) => {
  const others = [
    [PS_PLAN, psPlan("approved", psTasks(["x", " "]), 'depends_on: ["[[SPEC-999-other]]"]')],
    [PS_RES, psDoc("research", "complete", 'depends_on: ["[[SPEC-999-other]]"]')],
    ["notes/n.md", PS_LESSON],
  ];
  for (const [status, state, waits] of [["approved", "done", []], ["draft", "waiting", [PS_SPEC]]]) {
    await t.test(status, () => {
      const r = pipe(PS_SPEC, [[PS_SPEC, psSpec(status)], ...others]);
      assert.deepEqual(stageKeys(r), ["spec"]);
      assert.equal(r.stages[0].state, state);
      assert.match(r.stages[0].line, new RegExp(status));
      assert.equal(r.stages[0].path, PS_SPEC);
      assert.deepEqual(r.waits.map((w) => w.path), waits);
      assert.deepEqual([r.next, r.plans, r.research], [[], [], []]);
    });
  }
});

// ---- the strip in the view panel ----

async function loadedListing(files, ghosts = []) {
  const app = makeApp(files);
  app.vault.getMarkdownFiles = () => [...app.store.keys()].filter((k) => k.endsWith(".md")).concat(ghosts).map(mdFile);
  const plugin = new CompassReview(app);
  await plugin.onload();
  return { app, plugin };
}
async function stripView(files, open, ghosts) {
  const r = await loadedListing(files, ghosts);
  await openDoc(r.app, open);
  await r.plugin.openViewPanel();
  await settle();
  return r;
}
const pipeStages = (app) => viewEl(app).querySelectorAll(".compass-pipe-stage");
const pipeStage = (app, key) => pipeStages(app).find((s) => s.dataset.key === key);
const stageLine = (app, key) => textOfEl(pipeStage(app, key).querySelector(".compass-pipe-line"));
const SV_FILES = { [PS_SPEC]: PS_SPEC_TEXT, [PS_PLAN]: PLAN_24, [PS_RES]: RESEARCH_TEXT, "notes/n.md": PS_LESSON };

// Adversarial where: the strip is missing from the spec's view or replaces the
// decision cards, stages come out of order or with the wrong state, a click on
// a stage opens the wrong document (or the validate stage, which has no
// document, reacts), the empty waits box is absent, the ready tasks are not
// listed with their ids, or drawing and clicking write into the vault.
test("the view of SPEC-031 draws the strip, its waits and next tasks beside the decision cards, and a stage opens its document", async () => {
  const { app } = await stripView(SV_FILES, PS_SPEC);
  assert.equal(viewEl(app).querySelector(".compass-spec-view").querySelectorAll(".compass-pipeline").length, 1);
  assert.deepEqual(pipeStages(app).map((s) => [s.dataset.key, s.dataset.state]),
    [["spec", "done"], ["research", "done"], ["plan", "done"], ["build", "current"], ["validate", "todo"]]);
  assert.match(stageLine(app, "plan"), /PLAN-024.*approved|approved.*PLAN-024/);
  assert.match(stageLine(app, "build"), /\b15\b/);
  assert.equal(viewEl(app).querySelector(".compass-pipe-waits").querySelectorAll(".compass-pipe-wait").length, 0);
  assert.deepEqual(viewEl(app).querySelector(".compass-pipe-next").querySelectorAll(".compass-pipe-task").map((t) => t.dataset.id), ["TASK-202", "TASK-204"]);
  assert.deepEqual(decisionCards(app).map((c) => c.dataset.id), ["D-01", "D-02"]);
  const validate = pipeStage(app, "validate");
  assert.equal(typeof validate.onclick === "function" || (validate.handlers.click || []).length > 0, false, "validate has no document to open");
  const before = Object.fromEntries(app.store);
  const writes = [];
  const write = app.vault.adapter.write;
  app.vault.adapter.write = async (p, d) => { writes.push(p); return write.call(app.vault.adapter, p, d); };
  for (const [key, target] of [["research", PS_RES], ["plan", PS_PLAN], ["spec", PS_SPEC]]) {
    await openDoc(app, PS_SPEC);
    await clickOn(pipeStage(app, key));
    await settle();
    assert.equal(app.opened[app.opened.length - 1].path, target, key);
  }
  assert.deepEqual(writes, []);
  assert.deepEqual(Object.fromEntries(app.store), before);
});

// Adversarial where: a draft plan raises no wait row (or one that opens the
// spec), the stage keeps reading approved, or the Open button on the wait does
// nothing.
test("a spec whose plan is a draft shows the plan stage waiting and a wait row that opens the plan", async () => {
  const draft = PLAN_24.replace("status: approved", "status: draft");
  assert.notEqual(draft, PLAN_24, "fixture error: the plan has no approved status");
  const { app } = await stripView({ ...SV_FILES, [PS_PLAN]: draft }, PS_SPEC);
  assert.equal(pipeStage(app, "plan").dataset.state, "waiting");
  assert.equal(pipeStage(app, "build").dataset.state, "todo");
  const waits = viewEl(app).querySelector(".compass-pipe-waits").querySelectorAll(".compass-pipe-wait");
  assert.equal(waits.length, 1);
  await clickOn(button(waits[0], "Open"));
  await settle();
  assert.equal(app.opened[app.opened.length - 1].path, PS_PLAN);
});

// Adversarial where: the strip appears under plans, research or other types, a
// spec nothing links draws stages it has no documents for, or an unreadable
// vault document stops the strip from drawing at all.
test("a spec no document links draws one stage; other documents draw no strip; an unreadable document is skipped", async () => {
  const alone = { [PS_SPEC]: PS_SPEC_TEXT, "notes/n.md": PS_LESSON, "plans/PLAN-900-other.md": psPlan("approved", psTasks([" "]), 'depends_on: ["[[SPEC-999-other]]"]') };
  const first = await stripView(alone, PS_SPEC, ["plans/ghost.md"]);
  assert.deepEqual(pipeStages(first.app).map((s) => s.dataset.key), ["spec"]);
  assert.equal(viewEl(first.app).querySelector(".compass-pipe-next").querySelectorAll(".compass-pipe-task").length, 0);
  const linked = await stripView({ ...SV_FILES }, PS_SPEC, ["plans/ghost.md"]);
  assert.equal(pipeStages(linked.app).length, 5, "a document that cannot be read leaves the strip whole");
  for (const other of [PS_PLAN, PS_RES, "notes/n.md"]) {
    await openDoc(linked.app, other);
    assert.equal(viewEl(linked.app).querySelectorAll(".compass-pipeline").length, 0, other);
  }
  await openDoc(linked.app, PS_SPEC);
  assert.equal(viewEl(linked.app).querySelectorAll(".compass-pipeline").length, 1, "back on the spec the strip returns");
});

// Adversarial where: the spec's panel is redrawn only when the spec's own text
// changes, so the agent checking off a task in the plan leaves the open spec
// showing the old counts.
test("a change to a linked plan redraws the strip of the spec in view", async () => {
  const { app } = await stripView(SV_FILES, PS_SPEC);
  assert.match(stageLine(app, "build"), /\b15\b/);
  const next = PLAN_24.replace("- [ ] TASK-228:", "- [x] TASK-228:");
  assert.notEqual(next, PLAN_24, "fixture error: TASK-228 line");
  app.store.set(PS_PLAN, next);
  await app.listeners.modify(mdFile(PS_PLAN));
  await settle();
  assert.match(stageLine(app, "build"), /\b16\b/);
  assert.doesNotMatch(stageLine(app, "build"), /\b15\b/);
});

// Adversarial where: text from a linked plan or research document (a task
// title, a status) is parsed as markup in the strip, so an element or an
// event attribute appears that the plugin never made.
test("markup in a linked plan's task titles and statuses is drawn as literal text in the strip", async () => {
  const evil = "<img src=x onerror=\"alert(1)\"> <script>alert(2)</script>";
  const plan = psPlan("approved", [`- [ ] TASK-1: ${evil} - complexity: S, depends_on: none`]);
  const research = psDoc("research", "'<b>x</b>'", `depends_on: ["[[${PS_STEM}]]"]`);
  const { app } = await stripView({ [PS_SPEC]: PS_SPEC_TEXT, [PS_PLAN]: plan, [PS_RES]: research }, PS_SPEC);
  const allowed = new Set([...TAGS_ALLOWED, "h3", "h5", "ol", "em", "b"]);
  const els = viewEl(app).all();
  for (const tag of new Set(els.map((e) => e.tag))) assert.ok(allowed.has(tag), `unexpected <${tag}> element`);
  for (const e of els) {
    assert.ok(!Object.keys(e.attrs).some((k) => /^on/i.test(k)), `an on* attribute on <${e.tag}>`);
    assert.ok(!("innerHTML" in e), "innerHTML was assigned");
  }
  assert.match(textOfEl(viewEl(app).querySelector(".compass-pipe-next")), /<img src=x onerror="alert\(1\)">/);
});

// ---- the strip under load, races and path forms ----

const PA_SPEC_ID = "SPEC-900-fixture";
const paPlan = (status, lines, link = PA_SPEC_ID) => psPlan(status, lines, `depends_on: ["[[${link}]]"]`);
const paReads = (app) => {
  const reads = [];
  const read = app.vault.adapter.read;
  app.vault.adapter.read = async (p) => { reads.push(p); return read.call(app.vault.adapter, p); };
  return reads;
};
const paQuiet = async () => { for (let i = 0; i < 12; i++) await sleep(); };

// Adversarial where: every markdown change while a spec is in view re-reads the
// whole vault with no coalescing, so a burst of saves (an agent checking off
// tasks, a sync) costs one full-vault read per event instead of a bounded few.
// Each read takes a tick, as disk reads do, so the draws overlap.
test("a burst of 100 saves while a spec is in view reads the vault a bounded number of times", async () => {
  const files = { [SP]: CALLOUT, [PS_PLAN]: paPlan("approved", psTasks([" "])) };
  for (let i = 0; i < 60; i++) files[`notes/n${i}.md`] = PS_LESSON;
  const { app, plugin } = await loadedListing(files);
  await openDoc(app, SP);
  await plugin.openViewPanel();
  await settle();
  const size = app.vault.getMarkdownFiles().length;
  const read = app.vault.adapter.read;
  app.vault.adapter.read = async (p) => { await sleep(); return read.call(app.vault.adapter, p); };
  const reads = paReads(app);
  for (let i = 0; i < 100; i++) {
    app.listeners.modify(mdFile(`notes/n${i % 60}.md`));
    await sleep();
  }
  await paQuiet();
  assert.ok(reads.length <= 10 * size, `${reads.length} reads for a vault of ${size} documents`);
});

// Adversarial where: a change while a plan or research view is showing, or a
// non-markdown change under a spec, re-reads the vault or repaints the panel.
test("a save of an unrelated file leaves a plan board, a research view and the spec strip as drawn", async (t) => {
  const files = { [SP]: CALLOUT, [PS_PLAN]: PLAN_24, [PS_RES]: RESEARCH_TEXT, "notes/n.md": PS_LESSON, "data/x.json": "{}" };
  for (const [name, open, other] of [
    ["plan board, markdown", PS_PLAN, "notes/n.md"],
    ["research view, markdown", PS_RES, "notes/n.md"],
    ["spec view, a json file", SP, "data/x.json"],
  ]) {
    await t.test(name, async () => {
      const { app, plugin } = await loadedListing(files);
      await openDoc(app, open);
      await plugin.openViewPanel();
      await settle();
      const first = viewEl(app).children[0];
      const seen = paReads(app);
      await app.listeners.modify(mdFile(other));
      await paQuiet();
      assert.deepEqual(seen, [], "the vault was read");
      assert.equal(viewEl(app).children[0], first, "the panel was repainted");
    });
  }
  await t.test("spec view, a markdown file: not repainted", async () => {
    const { app, plugin } = await loadedListing(files);
    await openDoc(app, SP);
    await plugin.openViewPanel();
    await settle();
    const first = viewEl(app).children[0];
    await app.listeners.modify(mdFile("notes/n.md"));
    await paQuiet();
    assert.equal(viewEl(app).children[0], first, "the panel was repainted");
  });
});

// Adversarial where: typed decision-card notes and Change answers are lost when
// the strip redraws because a linked plan changed, or the card is rebuilt on an
// unrelated save while the human is typing.
test("decision-card answers and a half-typed note survive saves of the plan and of unrelated files", async () => {
  const plan = paPlan("approved", psTasks([" ", " "]));
  const { app, plugin } = await loadedListing({ [SP]: CALLOUT, [REQ1]: req("1", SP), [PS_PLAN]: plan, "notes/n.md": PS_LESSON });
  await openDoc(app, SP);
  await plugin.openViewPanel();
  await settle();
  await plugin.handler({ request: REQ1 });
  await settle();
  await changeDecision(app, "D-02", "reword it");
  typeInto(cardArea(decisionCard(app, "D-04")), "half typed");
  const card4 = decisionCard(app, "D-04");
  await app.listeners.modify(mdFile("notes/n.md"));
  await paQuiet();
  assert.equal(decisionCard(app, "D-04"), card4, "an unrelated save rebuilt the card");
  app.store.set(PS_PLAN, paPlan("approved", psTasks(["x", " "])));
  await app.listeners.modify(mdFile(PS_PLAN));
  await paQuiet();
  assert.match(stageLine(app, "build"), /1 of 2/);
  assert.equal(cardArea(decisionCard(app, "D-04")).value, "half typed");
  assert.match(decisionCard(app, "D-02").cls, /is-change/);
  assert.equal(cardArea(decisionCard(app, "D-02")).value, "reword it");
  await click(cardBtn(app, "1", "Needs changes"));
  await settle();
  assert.equal(verdictNotes(app), "D-02: reword it");
});

// Adversarial where: a redraw that read the plan before it changed lands after
// a later redraw that read it after, so the strip shows the older counts.
test("of two redraws racing on a slow read of the plan, the later one is what stays drawn", async () => {
  const { app } = await stripView({ [PS_SPEC]: PS_SPEC_TEXT, [PS_PLAN]: psPlan("approved", psTasks([" ", " ", " "])) }, PS_SPEC);
  assert.match(stageLine(app, "build"), /0 of 3/);
  const read = app.vault.adapter.read;
  let hold = null;
  app.vault.adapter.read = async (p) => {
    const value = await read.call(app.vault.adapter, p);
    if (p === PS_PLAN && hold) await hold.wait;
    return value;
  };
  hold = gate();
  app.store.set(PS_PLAN, psPlan("approved", psTasks(["x", " ", " "])));
  app.listeners.modify(mdFile(PS_PLAN));
  await paQuiet();
  const slow = hold;
  hold = null;
  app.store.set(PS_PLAN, psPlan("approved", psTasks(["x", "x", " "])));
  app.listeners.modify(mdFile(PS_PLAN));
  await paQuiet();
  assert.match(stageLine(app, "build"), /2 of 3/);
  slow.release();
  await paQuiet();
  assert.match(stageLine(app, "build"), /2 of 3/);
});

// Adversarial where: the plugin attaches its vault listeners without the
// registration that detaches them at unload, so a disabled plugin keeps
// redrawing, or a save after unload with a spec in view throws.
test("every vault and workspace subscription is registered for removal, and a save after unload throws nothing", async () => {
  const app = makeApp({ [SP]: CALLOUT });
  app.vault.getMarkdownFiles = () => [mdFile(SP)];
  const made = [];
  for (const target of [app.vault, app.workspace]) {
    const on = target.on;
    target.on = (name, fn) => { on.call(target, name, fn); const ref = { name }; made.push(ref); return ref; };
  }
  const plugin = new CompassReview(app);
  const registered = [];
  plugin.registerEvent = (ref) => registered.push(ref);
  await plugin.onload();
  assert.ok(made.some((r) => r.name === "modify"), "fixture error: modify was never subscribed");
  assert.deepEqual(made.filter((r) => !registered.includes(r)).map((r) => r.name), []);
  await openDoc(app, SP);
  await plugin.openViewPanel();
  await settle();
  plugin.onunload();
  await app.listeners.modify(mdFile(SP));
  await app.listeners.modify(mdFile("notes/other.md"));
  await paQuiet();
});

// Adversarial where: the cap is off by one (6 ready tasks print "and 0 more"
// or drop one), the overflow text miscounts or mis-pluralises, or tasks that
// wait on an open dependency are counted among the ready ones.
test("the next list shows at most six ready tasks and counts the rest", async (t) => {
  const ready = (n) => Array.from({ length: n }, (_, i) => `- [ ] TASK-${i + 1}: ready ${i + 1} - complexity: S, depends_on: none`);
  const blocked = ["- [ ] TASK-90: waits - complexity: S, depends_on: TASK-1", "- [ ] TASK-91: waits too - complexity: S, depends_on: TASK-90"];
  for (const [n, shown, more] of [[0, 0, null], [1, 1, null], [5, 5, null], [6, 6, null], [7, 6, "and 1 more task ready"], [12, 6, "and 6 more tasks ready"]]) {
    await t.test(`${n} ready`, async () => {
      const { app } = await stripView({ [PS_SPEC]: PS_SPEC_TEXT, [PS_PLAN]: psPlan("approved", n > 0 ? [...ready(n), ...blocked] : ready(0)) }, PS_SPEC);
      const box = viewEl(app).querySelector(".compass-pipe-next");
      const tasks = box.querySelectorAll(".compass-pipe-task");
      assert.deepEqual(tasks.map((x) => x.dataset.id), Array.from({ length: shown }, (_, i) => `TASK-${i + 1}`));
      const text = textOfEl(box);
      if (more) assert.ok(text.includes(more), text);
      else assert.doesNotMatch(text, /\band \d+ more\b/);
      if (n === 0) assert.match(text, /No task is ready/);
    });
  }
});

// Adversarial where: a plan listing two specs shows in one of them only, a plan
// naming the spec by its bare stem and its path (or twice) counts as two plans,
// or a link into a workstream folder (a longer path ending in the root spec's
// path) is taken as naming the root spec.
test("a plan or research document counts once per spec it links and never for a spec in another folder", async (t) => {
  const SPEC_B = "specs/SPEC-901-second.md";
  await t.test("a plan linking two specs belongs to both strips", () => {
    const two = paPlan("approved", psTasks([" "]), `${PA_SPEC_ID}]]", "[[SPEC-901-second`);
    for (const spec of [SP, SPEC_B]) {
      const r = pipe(spec, [[SP, psSpec()], [SPEC_B, psSpec()], ["plans/PLAN-001-x.md", two]]);
      assert.deepEqual(r.plans.map((p) => p.id), ["PLAN-001"], spec);
      assert.deepEqual(r.next.map((x) => x.id), ["TASK-1"], spec);
    }
  });
  await t.test("the bare stem and the path-qualified link together, and a repeated link, count once", () => {
    const both = paPlan("approved", psTasks([" "]), `${PA_SPEC_ID}]]", "[[specs/${PA_SPEC_ID}]]", "[[${PA_SPEC_ID}`);
    const res = psDoc("research", "complete", `depends_on: ["[[${PA_SPEC_ID}]]", "[[${SP.replace(/\.md$/, "")}]]"]`);
    const r = pipe(SP, [[SP, psSpec()], ["plans/PLAN-001-x.md", both], ["research/R.md", res]]);
    assert.equal(r.plans.length, 1);
    assert.equal(r.research.length, 1);
    assert.ok(stageOf(r, "research").line.includes("1 document,"), stageOf(r, "research").line);
  });
  await t.test("a link into a workstream folder does not name the root spec of the same name", () => {
    const root = "specs/SPEC-001-cli.md";
    const unit = paPlan("approved", psTasks([" "]), "compass-cli/specs/SPEC-001-cli");
    const r = pipe(root, [[root, psSpec()], ["plans/PLAN-001-x.md", unit]]);
    assert.deepEqual(stageKeys(r), ["spec"]);
  });
  await t.test("a shorter suffix of the spec's path names it", () => {
    const unitSpec = "compass-cli/specs/SPEC-001-cli.md";
    const plan = paPlan("approved", psTasks([" "]), "specs/SPEC-001-cli");
    const r = pipe(unitSpec, [[unitSpec, psSpec()], ["plans/PLAN-001-x.md", plan]]);
    assert.equal(r.plans.length, 1);
  });
});

// Adversarial where: documents saved on Windows (CRLF line ends, a byte-order
// mark, quoted values) lose their properties, so the plan reads as missing, the
// status as unapproved, or a block-list link as absent.
test("plan, research and spec documents with CRLF line ends and a byte-order mark are read like LF ones", async (t) => {
  const crlf = (s, bom) => (bom ? "﻿" : "") + s.replace(/\n/g, "\r\n");
  for (const bom of [false, true]) {
    await t.test(bom ? "with a byte-order mark" : "without", () => {
      const plan = crlf(`---\ntype: plan\nstatus: "approved"\ndepends_on:\n  - "[[SPEC-001-other]]"\n  - "[[${PS_STEM}]]"\n---\n# P\n\n${psTasks(["x", " "]).join("\n")}\n`, bom);
      const res = crlf(`---\ntype: research\nstatus: 'complete'\ndepends_on: ["[[${PS_STEM}]]"]\n---\n# R\n`, bom);
      const spec = crlf("---\ntype: spec\nstatus: approved\n---\n# S\n", bom);
      const r = pipe(PS_SPEC, [[PS_SPEC, spec], [PS_PLAN, plan], [PS_RES, res]]);
      assert.deepEqual(r.stages.map((s) => [s.key, s.state]), [["spec", "done"], ["research", "done"], ["plan", "done"], ["build", "current"], ["validate", "todo"]]);
      assert.deepEqual([r.plans[0].done, r.plans[0].open], [1, 1]);
      assert.deepEqual(r.next.map((x) => x.id), ["TASK-2"]);
    });
  }
});

// ---- a loop's charts ----
//
// The view for a document of `type: loop` charts the runs in the `ledger.jsonl`
// beside it. A run record (`"type":"run"`) carries a reading when its
// `reading_after` holds a numeric `value`; a throttled run or one already at the
// set point has `reading_after: null` and carries none. Pure functions are
// static exports of main.js:
//
//   CompassReview.viewFor(text)           -> "loop" for `type: loop`
//   CompassReview.parseLedger(text)       -> { readings: number[], costs: number[], skipped: number }
//       readings: reading_after.value of each run record that carries one, in
//       file order; costs: cost_usd of those same runs, index for index (0 when
//       absent); skipped: non-blank lines that are not a JSON object.
//   CompassReview.loopChartSource(ledger, kind)
//       ledger is a parseLedger result, kind "reading" or "cost"; returns a
//       Mermaid `xychart-beta` source with one `line [..]`, or null when the
//       ledger holds no reading. The cost source's y-axis line says "estimate".
//
// DOM the loop view draws in the view panel:
//   .compass-loop-view     root, one per loop in view
//   .compass-loop-chart    one per chart, dataset.kind "reading" or "cost"; its
//                          innerHTML is the svg that mermaid.render returned
//   .compass-loop-skipped  only when lines were skipped; its text holds the count
//   .compass-view-note     the one plain line when the ledger holds no reading
// The ledger read is `<folder of the loop document>/ledger.jsonl`.

test.beforeEach(() => {
  mermaidState.calls.length = 0;
  mermaidState.loadError = null;
  mermaidState.renderError = null;
  mermaidState.renderGate = null;
});

const LEDGER_FIX = fs.readFileSync(path.join(__dirname, "fixtures", "LOOP-001-ledger.jsonl"), "utf8");
const LOOP_INDEX = fixture("LOOP-001-index.md");
const LOOP_EXPECT = JSON.parse(fixture("LOOP-001-ledger.expected.json"));
const LOOP_DIR = ".compass/loops/LOOP-001-latin-names";
const LOOP_DOC = `${LOOP_DIR}/index.md`;
const LOOP_LEDGER = `${LOOP_DIR}/ledger.jsonl`;
const loopSettle = async () => { for (let i = 0; i < 8; i++) await sleep(); };
const loopDoc = (extra = "") => `---\ntitle: "Loop: x"\ntype: loop\n${extra}---\n# Loop\n`;
const runLine = (reading, cost, extra = {}) =>
  JSON.stringify({ ts: "2026-03-02T14:00:00+00:00", type: "run", run_id: "RUN-1", cost_usd: cost, reading_before: { value: 99 }, reading_after: reading === null ? null : { value: reading, items_count: 1 }, outcome: "helpful", ...extra });
const ledgerOf = (lines) => lines.join("\n") + "\n";
const chartsOf = (app) => viewEl(app).querySelectorAll(".compass-loop-chart");
const chartOf = (app, kind) => chartsOf(app).find((c) => c.dataset.kind === kind);
const drawnSource = (chart) => decodeURIComponent(/data-source="([^"]*)"/.exec(chart.innerHTML || "")[1]);
const lineValues = (source) => {
  const m = /^\s*line\s*\[([^\]]*)\]/m.exec(source);
  assert.ok(m, `no line [..] in the chart source:\n${source}`);
  return m[1].split(",").map((s) => Number(s.trim()));
};
const closeTo = (got, want, tol, msg) => {
  assert.equal(got.length, want.length, `${msg}: count`);
  got.forEach((v, i) => assert.ok(Math.abs(v - want[i]) <= tol, `${msg}[${i}]: ${v} vs ${want[i]}`));
};
async function showLoop(files, doc = LOOP_DOC) {
  const { app, plugin } = await loaded(files);
  await openDoc(app, doc);
  await plugin.openViewPanel();
  await loopSettle();
  return { app, plugin };
}

// Adversarial where: `type: loop` falls into "no view for this type", or the
// match is loose (`loops`, a `type: loop` line in the body) and draws a chart
// view for a document that is not a loop.
test("viewFor names a document of type loop and no look-alike", () => {
  const cases = [
    ["plain", "---\ntype: loop\n---\nbody\n", "loop"],
    ["quoted", "---\ntype: \"loop\"\n---\nbody\n", "loop"],
    ["CRLF with a byte-order mark", "﻿---\r\ntype: loop\r\n---\r\nbody\r\n", "loop"],
    ["a longer type word", "---\ntype: loops\n---\nbody\n", null],
    ["another type", "---\ntype: lesson\n---\nbody\n", null],
    ["type line in the body only", "# Heading\n\ntype: loop\n", null],
  ];
  for (const [name, text, want] of cases) assert.equal(CompassReview.viewFor(text), want, name);
});

// Adversarial where: the reading is taken from the wrong field (reading_before
// gives 52 points, not 50), a run with `reading_after: null` is counted, a
// reading of 0 is dropped as falsy, or costs fall out of step with readings.
test("parseLedger reads LOOP-001's 50 readings and their costs, in order, from its 52 run records", () => {
  const got = CompassReview.parseLedger(LEDGER_FIX);
  assert.equal(LOOP_EXPECT.runRecords, 52);
  assert.equal(got.readings.length, 50);
  assert.deepEqual(got.readings, LOOP_EXPECT.readings);
  assert.equal(got.readings[got.readings.length - 1], 0, "the last reading is the real 0");
  closeTo(got.costs, LOOP_EXPECT.costs, 1e-12, "costs");
  assert.equal(got.skipped, 0);
});

// Adversarial where: records that are not runs (a transition or a review that
// happens to carry reading_after), a run with no value, a zero, a missing cost,
// or a non-integer reading are taken for or dropped from the readings.
test("parseLedger takes only run records that carry a numeric reading_after value", () => {
  const text = ledgerOf([
    runLine(10, 0.5),
    JSON.stringify({ type: "transition", reading_after: { value: 999 }, cost_usd: 7 }),
    runLine(null, 0.2, { reading_before: { value: 55 } }),
    runLine(0, 0),
    JSON.stringify({ type: "run", reading_after: { value: 7 } }),
    JSON.stringify({ type: "rerun", reading_after: { value: 888 }, cost_usd: 9 }),
    JSON.stringify({ type: "run", reading_after: { items_count: 3 }, cost_usd: 1 }),
    runLine(4.5, 0.25),
  ]);
  const got = CompassReview.parseLedger(text);
  assert.deepEqual(got.readings, [10, 0, 7, 4.5]);
  assert.deepEqual(got.costs, [0.5, 0, 0, 0.25]);
  assert.equal(got.skipped, 0);
});

// Adversarial where: one bad line aborts the whole parse (JSON.parse throws), a
// valid-but-not-an-object line (`null`, a number, an array) crashes or is
// taken as a record, a truncated last line is lost uncounted, or blank lines
// are counted as skipped; the good lines around the bad one must survive in order.
test("parseLedger skips malformed lines, counts them, and keeps the good lines around them", async (t) => {
  const good = [runLine(1, 0.1), runLine(2, 0.2), runLine(3, 0.3)];
  const rows = [
    ["a truncated record in the middle", [good[0], '{"type":"run","reading_after":{"value":9}', good[1], good[2]], 1],
    ["prose", [good[0], "not json at all", good[1], good[2]], 1],
    ["a JSON array", [good[0], "[1,2,3]", good[1], good[2]], 1],
    ["JSON null", [good[0], "null", good[1], good[2]], 1],
    ["a JSON number", [good[0], "42", good[1], good[2]], 1],
    ["a JSON string", [good[0], '"a string"', good[1], good[2]], 1],
    ["blank and whitespace-only lines are not malformed", [good[0], "", "   ", good[1], good[2]], 0],
    ["one first, one middle, one last", ["{broken", good[0], good[1], "}", good[2], "tail"], 3],
  ];
  for (const [name, lines, skipped] of rows) {
    await t.test(name, () => {
      const got = CompassReview.parseLedger(ledgerOf(lines));
      assert.deepEqual(got.readings, [1, 2, 3]);
      assert.deepEqual(got.costs, [0.1, 0.2, 0.3]);
      assert.equal(got.skipped, skipped);
    });
  }
  await t.test("a last line cut short with no line end is counted", () => {
    const got = CompassReview.parseLedger(good.join("\n") + '\n{"type":"run","reading_af');
    assert.deepEqual(got.readings, [1, 2, 3]);
    assert.equal(got.skipped, 1);
  });
  await t.test("CRLF line ends read like LF", () => {
    const got = CompassReview.parseLedger(good.join("\r\n") + "\r\n");
    assert.deepEqual(got.readings, [1, 2, 3]);
    assert.equal(got.skipped, 0);
  });
  await t.test("a ledger of nothing but garbage has no readings and counts every line", () => {
    const got = CompassReview.parseLedger(ledgerOf(["x", "{", "]"]));
    assert.deepEqual([got.readings, got.costs, got.skipped], [[], [], 3]);
  });
  await t.test("an empty ledger", () => {
    assert.deepEqual(CompassReview.parseLedger(""), { readings: [], costs: [], skipped: 0 });
  });
});

// Adversarial where: the chart source holds a different series than the ledger
// (readings reordered, truncated, or taken from reading_before), the cost axis
// is not labelled an estimate, an axis range excludes a value, a small cost is
// written in exponent notation Mermaid cannot read, or a ledger with no reading
// yields a source with an empty `line []`.
test("loopChartSource draws the ledger series in order, labels cost an estimate, and returns null with no reading", async (t) => {
  const ledger = CompassReview.parseLedger(LEDGER_FIX);
  await t.test("the reading chart holds the 50 readings in order inside its y-axis range", () => {
    const src = CompassReview.loopChartSource(ledger, "reading");
    assert.match(src, /^\s*xychart-beta\s*$/m);
    assert.deepEqual(lineValues(src), LOOP_EXPECT.readings);
    const range = /y-axis[^\n]*?(-?\d+(?:\.\d+)?)\s*-->\s*(-?\d+(?:\.\d+)?)/.exec(src);
    if (range) {
      assert.ok(Number(range[1]) <= 0 && Number(range[2]) >= 75, `y range ${range[1]}..${range[2]} excludes 0..75`);
    }
  });
  await t.test("the cost chart holds the 50 costs in order and its y-axis says estimate", () => {
    const src = CompassReview.loopChartSource(ledger, "cost");
    closeTo(lineValues(src), LOOP_EXPECT.costs, 1e-3, "cost line");
    const yAxis = src.split("\n").find((l) => /^\s*y-axis/.test(l));
    assert.ok(yAxis, `no y-axis line:\n${src}`);
    assert.match(yAxis, /estimate/i);
    const range = /(-?\d+(?:\.\d+)?)\s*-->\s*(-?\d+(?:\.\d+)?)/.exec(yAxis);
    if (range) assert.ok(Number(range[1]) <= 0.0417 && Number(range[2]) >= 0.0725, `y range ${range[1]}..${range[2]} excludes the costs`);
  });
  await t.test("a cost too small for plain notation is not written in exponent form", () => {
    const tiny = CompassReview.parseLedger(ledgerOf([runLine(5, 1e-7), runLine(4, 0.3)]));
    assert.doesNotMatch(CompassReview.loopChartSource(tiny, "cost"), /\d[eE][-+]?\d/);
  });
  await t.test("one reading still draws", () => {
    const one = CompassReview.parseLedger(ledgerOf([runLine(75, 0.2)]));
    assert.deepEqual(lineValues(CompassReview.loopChartSource(one, "reading")), [75]);
  });
  await t.test("no reading gives null for both kinds", () => {
    const none = CompassReview.parseLedger(ledgerOf([runLine(null, 0)]));
    assert.equal(CompassReview.loopChartSource(none, "reading"), null);
    assert.equal(CompassReview.loopChartSource(none, "cost"), null);
  });
});

// Adversarial where: the view never calls loadMermaid/mermaid.render, draws one
// chart instead of two, hands render a source other than the one the pure
// function builds, reuses a render id (Mermaid then draws into the wrong
// element), or leaves a loop's view mixed with a plan board or a skipped notice
// when nothing was skipped.
test("the loop view draws a reading chart and a cost chart for LOOP-001 through Obsidian's Mermaid", async () => {
  const { app } = await showLoop({ [LOOP_DOC]: LOOP_INDEX, [LOOP_LEDGER]: LEDGER_FIX });
  const view = viewEl(app);
  assert.equal(view.querySelectorAll(".compass-loop-view").length, 1);
  assert.equal(view.querySelectorAll(".compass-plan-board").length, 0);
  assert.equal(view.querySelectorAll(".compass-loop-skipped").length, 0);
  assert.deepEqual(chartsOf(app).map((c) => c.dataset.kind).sort(), ["cost", "reading"]);
  const ledger = CompassReview.parseLedger(LEDGER_FIX);
  for (const kind of ["reading", "cost"]) {
    assert.equal(drawnSource(chartOf(app, kind)), CompassReview.loopChartSource(ledger, kind), kind);
  }
  assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), LOOP_EXPECT.readings);
  assert.equal(mermaidState.calls.length, 2);
  const ids = mermaidState.calls.map((c) => c.id);
  assert.equal(new Set(ids).size, 2, "render ids are distinct");
  for (const id of ids) assert.match(id, /^[A-Za-z][\w-]*$/, "a render id is a valid element id");
});

// Adversarial where: malformed lines are skipped silently (no count shown), the
// count is off by one at the smallest and a larger value, or a skipped line
// stops the charts from drawing.
test("the loop view shows how many ledger lines were skipped and still draws the charts", async (t) => {
  for (const [name, tail, count] of [["one line, no line end", "{broken", 1], ["two lines", "garbage\n{also broken\n", 2]]) {
    await t.test(name, async () => {
      const { app } = await showLoop({ [LOOP_DOC]: LOOP_INDEX, [LOOP_LEDGER]: LEDGER_FIX + tail });
      const notes = viewEl(app).querySelectorAll(".compass-loop-skipped");
      assert.equal(notes.length, 1);
      assert.match(textOf(notes[0]), new RegExp(`\\b${count}\\b`));
      assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), LOOP_EXPECT.readings);
    });
  }
});

// Adversarial where: a ledger with no reading draws an empty chart or an
// error, calls Mermaid with a null source, stacks several lines, or (missing
// file) leaves the panel blank because the read threw.
test("a ledger with no run that carries a reading draws one plain line and no chart", async (t) => {
  const transition = JSON.stringify({ type: "transition", from: "idle", to: "sensing" });
  const rows = [
    ["an empty ledger file", ""],
    ["no ledger file", null],
    ["transitions and reviews only", ledgerOf([transition, JSON.stringify({ type: "review" })])],
    ["garbage only", ledgerOf(["{", "nope"])],
    ["runs that all carry no reading", ledgerOf([runLine(null, 0), runLine(null, 0)])],
  ];
  for (const [name, ledger] of rows) {
    await t.test(name, async () => {
      const files = { [LOOP_DOC]: LOOP_INDEX };
      if (ledger !== null) files[LOOP_LEDGER] = ledger;
      const { app } = await showLoop(files);
      const notes = viewEl(app).querySelectorAll(".compass-view-note");
      assert.equal(notes.length, 1);
      assert.match(notes[0].text, /run/i);
      assert.equal(chartsOf(app).length, 0);
      assert.equal(mermaidState.calls.length, 0);
    });
  }
});

// Adversarial where: the ledger path is joined wrongly (`./ledger.jsonl` for a
// document at the vault root misses the store), the view reads a parent's or a
// sibling loop's ledger, or assumes the document is named index.md.
test("the loop view reads the ledger in the loop document's own folder", async (t) => {
  const ledgerA = ledgerOf([runLine(1, 0.1), runLine(2, 0.1), runLine(3, 0.1)]);
  const decoys = {
    ".compass/loops/ledger.jsonl": ledgerOf([runLine(11, 0.1), runLine(12, 0.1)]),
    ".compass/loops/LOOP-002-other/ledger.jsonl": ledgerOf([runLine(21, 0.1)]),
  };
  await t.test("beside index.md, with a parent's and a sibling's ledger present", async () => {
    const { app } = await showLoop({ [LOOP_DOC]: loopDoc(), [LOOP_LEDGER]: ledgerA, ...decoys });
    assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), [1, 2, 3]);
  });
  await t.test("a loop document at the vault root reads the root ledger", async () => {
    const { app } = await showLoop({ "loop.md": loopDoc(), "ledger.jsonl": ledgerA, ...decoys }, "loop.md");
    assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), [1, 2, 3]);
  });
  await t.test("a loop document not named index.md", async () => {
    const { app } = await showLoop({ "loops/L3/notes.md": loopDoc(), "loops/L3/ledger.jsonl": ledgerA, ...decoys }, "loops/L3/notes.md");
    assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), [1, 2, 3]);
  });
});

// Adversarial where: a Mermaid that fails to load or to render throws out of
// the draw, so the panel is left blank or with a half-built view instead of a
// plain line saying the chart could not be drawn.
test("when Obsidian's Mermaid fails to load or render, the loop view says so in one plain line", async (t) => {
  for (const [name, set] of [
    ["loadMermaid rejects", () => { mermaidState.loadError = new Error("no mermaid"); }],
    ["mermaid.render rejects", () => { mermaidState.renderError = new Error("parse error"); }],
  ]) {
    await t.test(name, async () => {
      const seen = console.error;
      console.error = () => {};
      try {
        set();
        const { app } = await showLoop({ [LOOP_DOC]: LOOP_INDEX, [LOOP_LEDGER]: LEDGER_FIX });
        const notes = viewEl(app).querySelectorAll(".compass-view-note");
        assert.equal(notes.length, 1);
        assert.match(notes[0].text, /chart/i);
        assert.equal(chartsOf(app).filter((c) => c.innerHTML).length, 0, "no svg is shown");
      } finally {
        console.error = seen;
      }
    });
  }
});

// Adversarial where: the redraw signature ignores the ledger (the loop document
// is unchanged, so a run appended by the loop never shows), a redraw stacks a
// second pair of charts, or a redraw reuses a render id.
test("reopening a loop after its ledger grew draws the new run once, with fresh render ids", async () => {
  const before = ledgerOf([runLine(5, 0.1), runLine(4, 0.1), runLine(3, 0.1)]);
  const { app } = await showLoop({ [LOOP_DOC]: loopDoc(), [LOOP_LEDGER]: before });
  assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), [5, 4, 3]);
  app.store.set(LOOP_LEDGER, before + runLine(2, 0.1) + "\n");
  await openDoc(app, LOOP_DOC);
  await loopSettle();
  assert.equal(chartsOf(app).length, 2, "one pair of charts, not two");
  assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), [5, 4, 3, 2]);
  const ids = mermaidState.calls.map((c) => c.id);
  assert.equal(new Set(ids).size, ids.length, `render ids repeat: ${ids.join(", ")}`);
});

// Adversarial where: a slow render that finishes after the human moved to
// another document lands its charts under that document's view.
test("a chart render that finishes after another document was opened draws nothing into the new view", async () => {
  let release;
  mermaidState.renderGate = new Promise((r) => { release = r; });
  const { app, plugin } = await loaded({ [LOOP_DOC]: LOOP_INDEX, [LOOP_LEDGER]: LEDGER_FIX, "notes.md": "# Plain notes\n" });
  await openDoc(app, LOOP_DOC);
  plugin.openViewPanel();
  await loopSettle();
  assert.ok(mermaidState.calls.length > 0, "the render began");
  await openDoc(app, "notes.md");
  release();
  await loopSettle();
  assert.equal(chartsOf(app).length, 0);
  assert.equal(viewEl(app).querySelectorAll(".compass-loop-view").length, 0);
  assert.equal(viewEl(app).querySelectorAll(".compass-view-note").length, 1);
});

// ---- a loop's charts: values the ledger can hold that the chart source must survive ----

const ledgerFile = (p = LOOP_LEDGER) => ({ path: p, basename: "ledger", extension: "jsonl" });
const seriesOf = (values) => ({ readings: values, costs: values.map(() => 0.1), skipped: 0 });
const yAxisOf = (source) => {
  const m = /^\s*y-axis\s+"[^"]*"\s+(\S+)\s+-->\s+(\S+)/m.exec(source);
  assert.ok(m, `no y-axis in the chart source:\n${source}`);
  return [m[1], m[2]];
};

// Adversarial where: a finite but extreme reading (1e21 and up, where
// Number#toFixed switches to exponent notation) or a span that overflows to
// Infinity reaches the Mermaid source as `1e+21`, `NaN` or `Infinity`, which
// Mermaid cannot read, so one outlier run costs the human both charts; a series
// of tiny values rounds to an axis that reads `0 --> 0`.
test("loopChartSource writes every number in plain decimal notation with an axis that has a span", async (t) => {
  const rows = [
    ["a reading at 1e21, the first exponent-notation value", [3, 1e21]],
    ["a reading at 1e300", [1e300]],
    ["readings at both extremes of a double, the span overflows", [-1e308, 1e308]],
    ["two readings at the top of a double", [1.7e308, 1.7e308]],
    ["a series of readings below the six decimals the source keeps", [5e-7, 4e-7]],
  ];
  for (const [name, values] of rows) {
    for (const kind of ["reading", "cost"]) {
      await t.test(`${name} (${kind})`, () => {
        const ledger = kind === "reading" ? seriesOf(values) : { readings: values.map(() => 1), costs: values, skipped: 0 };
        const source = CompassReview.loopChartSource(ledger, kind);
        assert.doesNotMatch(source, /\d[eE][-+]?\d|NaN|Infinity/, source);
        const [low, high] = yAxisOf(source).map(Number);
        assert.ok(Number.isFinite(low) && Number.isFinite(high) && low < high, `y-axis ${low} --> ${high}`);
      });
    }
  }
});

// Adversarial where: the min/max over a very long series is taken by spreading
// it into arguments, which throws RangeError past the engine's argument limit,
// and a ledger of many runs makes the source grow faster than the runs do.
test("loopChartSource handles a ledger of thousands of runs without throwing and with a source linear in the runs", async (t) => {
  for (const runs of [5000, 200000]) {
    await t.test(`${runs} runs`, () => {
      const values = Array.from({ length: runs }, (_, i) => (i * 7) % 100);
      const source = CompassReview.loopChartSource(seriesOf(values), "reading");
      assert.ok(source.length < 12 * runs + 300, `source is ${source.length} characters`);
      assert.equal(lineValues(source).length, runs);
      assert.equal(source.split("\n").length, 5);
    });
  }
  await t.test("the 20000-line ledger is parsed and drawn through the view as one source per chart", async () => {
    const lines = Array.from({ length: 20000 }, (_, i) => runLine(i % 50, 0.01));
    const began = Date.now();
    const { app } = await showLoop({ [LOOP_DOC]: loopDoc(), [LOOP_LEDGER]: ledgerOf(lines) });
    assert.ok(Date.now() - began < 5000, "the draw took over five seconds");
    assert.equal(mermaidState.calls.length, 2);
    assert.equal(lineValues(drawnSource(chartOf(app, "reading"))).length, 20000);
  });
});

// Adversarial where: a string from the ledger (run id, outcome, timestamp) with
// quotes, newlines, a Mermaid line of its own, or markup reaches the Mermaid
// source or the panel DOM, so a run record could add a series or an element.
test("ledger strings with quotes, newlines, Mermaid lines and markup reach neither the chart source nor the panel", async () => {
  const hostile = {
    run_id: 'RUN"\n    line [999]\n<script>alert(1)</script>',
    outcome: '"]\n    title "pwned"\n<img src=x onerror=alert(1)>',
    ts: "</svg><script>alert(2)</script>",
    note: 'x-axis "evil" 1 --> 2',
  };
  const ledger = ledgerOf([runLine(3, 0.2, hostile), runLine(4, 0.3, hostile), "<b>not json</b>"]);
  const { app } = await showLoop({ [LOOP_DOC]: loopDoc(), [LOOP_LEDGER]: ledger });
  for (const kind of ["reading", "cost"]) {
    const source = drawnSource(chartOf(app, kind));
    assert.equal(source.split("\n").length, 5, source);
    assert.doesNotMatch(source, /pwned|evil|alert|999|script/);
    assert.doesNotMatch(chartOf(app, kind).innerHTML, /alert|script|onerror|pwned/);
  }
  assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), [3, 4]);
  assert.doesNotMatch(textOf(viewEl(app)), /alert|script|onerror|pwned|<b>/);
  assert.equal(viewEl(app).querySelectorAll(".compass-loop-chart").length, 2);
});

// Adversarial where: a value that is not a number but coerces to one ("5", true,
// [5]) is charted, or one bad field among good ones drops the whole run; a cost
// of the wrong type must leave the reading in and give it cost 0.
test("parseLedger takes a reading or a cost only when it is a number", async (t) => {
  const run = (after, cost) => JSON.stringify({ type: "run", reading_after: after, cost_usd: cost });
  const rows = [
    ["value as a string", run({ value: "5" }, 0.1), []],
    ["value true", run({ value: true }, 0.1), []],
    ["value an array", run({ value: [5] }, 0.1), []],
    ["value an object", run({ value: { v: 5 } }, 0.1), []],
    ["value the string NaN", run({ value: "NaN" }, 0.1), []],
    ["reading_after a bare number", run(5, 0.1), []],
    ["reading_after a string", run("5", 0.1), []],
    ["reading_after an array", run([5], 0.1), []],
    ["value 1e999, which JSON reads as Infinity", '{"type":"run","reading_after":{"value":1e999},"cost_usd":0.1}', []],
    ["a good reading with a string cost", run({ value: 6 }, "0.9"), [[6, 0]]],
    ["a good reading with a cost of 1e999", '{"type":"run","reading_after":{"value":6},"cost_usd":1e999}', [[6, 0]]],
    ["a good reading with a null cost", run({ value: 6 }, null), [[6, 0]]],
  ];
  for (const [name, line, want] of rows) {
    await t.test(name, () => {
      const got = CompassReview.parseLedger(ledgerOf([runLine(1, 0.5), line, runLine(2, 0.25)]));
      const pairs = got.readings.map((r, i) => [r, got.costs[i]]);
      assert.deepEqual(pairs, [[1, 0.5], ...want, [2, 0.25]]);
      assert.equal(got.skipped, 0);
    });
  }
});

// Adversarial where: the ledger changes while a chart render is in flight and the
// slow render lands over, or beside, the redraw the change started, leaving the
// old series on screen or two pairs of charts.
test("a ledger modified while its charts are rendering ends with one pair of charts holding the new series", async () => {
  let release;
  mermaidState.renderGate = new Promise((r) => { release = r; });
  const before = ledgerOf([runLine(5, 0.1), runLine(4, 0.1)]);
  const { app, plugin } = await loaded({ [LOOP_DOC]: loopDoc(), [LOOP_LEDGER]: before });
  await openDoc(app, LOOP_DOC);
  plugin.openViewPanel();
  await loopSettle();
  assert.ok(mermaidState.calls.length > 0, "the first render began");
  app.store.set(LOOP_LEDGER, before + runLine(1, 0.1) + "\n");
  app.listeners.modify(ledgerFile());
  await loopSettle();
  release();
  await loopSettle();
  assert.equal(chartsOf(app).length, 2, "one pair of charts");
  assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), [5, 4, 1]);
  assert.equal(viewEl(app).querySelectorAll(".compass-loop-view").length, 1);
  const ids = mermaidState.calls.map((c) => c.id);
  assert.equal(new Set(ids).size, ids.length, `render ids repeat: ${ids.join(", ")}`);
});

// Adversarial where: the file-changed event for `ledger.jsonl` redraws nothing
// (the loop view goes stale while the loop runs), or redraws for any
// `ledger.jsonl` (a sibling loop's append re-renders this loop's charts).
test("a change to the open loop's ledger redraws its charts and a change to another loop's ledger does not", async () => {
  const sibling = ".compass/loops/LOOP-002-other/ledger.jsonl";
  const before = ledgerOf([runLine(5, 0.1), runLine(4, 0.1)]);
  const { app } = await showLoop({ [LOOP_DOC]: loopDoc(), [LOOP_LEDGER]: before, [sibling]: before });
  const drawn = mermaidState.calls.length;
  app.store.set(sibling, before + runLine(9, 0.1) + "\n");
  await app.listeners.modify(ledgerFile(sibling));
  await loopSettle();
  assert.equal(mermaidState.calls.length, drawn, "a sibling's ledger redrew this loop");
  app.store.set(LOOP_LEDGER, before + runLine(2, 0.1) + "\n");
  await app.listeners.modify(ledgerFile());
  await loopSettle();
  assert.deepEqual(lineValues(drawnSource(chartOf(app, "reading"))), [5, 4, 2]);
  assert.equal(chartsOf(app).length, 2);
});

// Adversarial where: a `ledger.jsonl` beside a spec, a plan or a research
// document, or a change to it, draws loop charts in a view that is not a loop's,
// calls Mermaid, or throws out of the file-changed handler.
test("a ledger beside a spec, plan or research document leaves that view without charts", async (t) => {
  const docs = {
    spec: "---\ntitle: S\ntype: spec\nstatus: draft\n---\n# S\n\n## Problem\nx\n",
    plan: "---\ntitle: P\ntype: plan\nstatus: draft\n---\n# P\n\n## Goal\nx\n\n## Phases\n\n### Phase 1: a\n- [ ] TASK-001: do it - files: [a], complexity: S, depends_on: none\n",
    research: "---\ntitle: R\ntype: research\nstatus: draft\n---\n# R\n\n## Question\nx\n\n## Findings\n1. **F** (confidence: high)\n",
  };
  for (const [type, text] of Object.entries(docs)) {
    await t.test(type, async () => {
      const dir = `.compass/${type}s/X-001-thing`;
      const { app } = await showLoop({ [`${dir}/index.md`]: text, [`${dir}/ledger.jsonl`]: ledgerOf([runLine(5, 0.1)]) }, `${dir}/index.md`);
      await app.listeners.modify(ledgerFile(`${dir}/ledger.jsonl`));
      await loopSettle();
      assert.equal(viewEl(app).querySelectorAll(".compass-loop-view").length, 0);
      assert.equal(viewEl(app).querySelectorAll(".compass-loop-chart").length, 0);
      assert.equal(mermaidState.calls.length, 0);
    });
  }
});

// ---- a view an agent writes ----
//
// A document whose properties hold `view: views/<name>.js` gets that script's
// drawing in the view panel instead of the view its `type:` picks. The value is
// a vault path, read as written with `app.vault.adapter.read`.
//
// Module shape: the script text is evaluated as a CommonJS-style module; its
// `module.exports` (or `module.exports.default`) is a function taking
// `{ app, file, text, el, open }`, may be async, and draws into `el`. `file` is
// the open document, `text` its text, `open(path, line)` opens a document at
// the 1-based `line` (Obsidian takes `line - 1`).
//
// DOM the panel draws, read by these tests:
//   .compass-view-custom   root of an agent's drawing, one per document in view;
//                          holds the script's output
//   .compass-view-script   the script's path as written, above the drawing
//   .compass-view-note     exactly one plain line naming the script when the
//                          path is refused or the script cannot be loaded or run
// Only a path that starts with `views/` and holds no `..` segment, backslash or
// drive is read; every other value is refused without reading anything.

const AGENT_OUT = "views/out.js";
const agentDoc = (view, type = "lesson", extra = "") => `---\ntype: ${type}\ntitle: D\n${view === null ? "" : `view: ${view}\n`}${extra}---\nbody of the document\n`;
const drawScript = (label) => `module.exports = ({ el, file }) => { el.createEl("div", { cls: "agent-out", text: "RAN-${label} " + file.path }); };`;
const customOf = (app) => viewEl(app).querySelectorAll(".compass-view-custom");
const agentOuts = (app) => viewEl(app).querySelectorAll(".agent-out");
const viewText = (app) => textOf(viewEl(app));
const agentNotes = (app) => viewEl(app).querySelectorAll(".compass-view-note");
async function showAgent(files, doc = "doc.md") {
  const r = await loaded(files);
  await openDoc(r.app, doc);
  await r.plugin.openViewPanel();
  await loopSettle();
  return r;
}
async function quietly(fn) {
  const seen = console.error;
  console.error = () => {};
  try { return await fn(); } finally { console.error = seen; }
}
// One plain line names the script, nothing of it ran, and a plan opened next
// still draws its board.
async function assertRefusedAndUsable(app, name, needle) {
  const notes = agentNotes(app);
  assert.equal(notes.length, 1, `${name}: one plain line`);
  assert.ok(notes[0].text.includes(needle), `${name}: the line names ${needle}, got "${notes[0].text}"`);
  assert.doesNotMatch(viewText(app), /RAN/, `${name}: nothing of the script ran`);
  await openDoc(app, P24);
  await loopSettle();
  assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 1, `${name}: the plan board draws next`);
  assert.equal(agentNotes(app).length, 0, `${name}: the line leaves with the document`);
}

// Adversarial where: the plugin hands the script the wrong argument (no `app`,
// `text` of another file, `file` missing), does not wait for an async script so
// the drawing is empty, or shows no path above the drawing.
test("a view: under views/ draws its output, awaits an async script and shows its path above the drawing", async () => {
  const doc = agentDoc(AGENT_OUT);
  const script = `module.exports = async ({ app, file, text, el, open }) => {
    const data = await app.vault.adapter.read("data.json");
    el.createEl("div", { cls: "agent-out", text: ["RAN", file.path, data, text.length, typeof open].join(" ") });
  };`;
  const { app } = await showAgent({ "doc.md": doc, [AGENT_OUT]: script, "data.json": "DATA-77" });
  const outs = agentOuts(app);
  assert.equal(outs.length, 1);
  assert.equal(outs[0].text, `RAN doc.md DATA-77 ${doc.length} function`);
  assert.equal(customOf(app).length, 1);
  assert.ok(customOf(app)[0].all().includes(outs[0]), "the output sits in the agent's root");
  const label = viewEl(app).querySelector(".compass-view-script");
  assert.ok(label && label.text.includes(AGENT_OUT), "the path is shown");
  const order = viewEl(app).all();
  assert.ok(order.indexOf(label) < order.indexOf(outs[0]), "the path comes before the drawing");
});

// Adversarial where: only `module.exports = function` loads, so a script
// exporting an async function or a default export draws nothing.
test("the exported function may be sync, async or the default export", async (t) => {
  const out = `el.createEl("div", { cls: "agent-out", text: "RAN" });`;
  const rows = [
    ["function", `module.exports = function ({ el }) { ${out} };`],
    ["async function", `module.exports = async function ({ el }) { await null; ${out} };`],
    ["default export", `module.exports = { default: ({ el }) => { ${out} } };`],
    ["default property of the exports object", `module.exports.default = async ({ el }) => { ${out} };`],
  ];
  for (const [name, script] of rows) {
    await t.test(name, async () => {
      const { app } = await showAgent({ "doc.md": agentDoc(AGENT_OUT), [AGENT_OUT]: script });
      assert.equal(agentOuts(app).length, 1);
      assert.equal(agentNotes(app).length, 0);
    });
  }
});

// Adversarial where: `open` counts lines from 0 (the line lands one too low or
// high), a line of 1 becomes falsy and opens at the top by default, or `open`
// opens a different path than the one it was given.
test("open(path, line) opens the document at line - 1", async () => {
  const script = `module.exports = ({ el, open }) => {
    for (const [label, line] of [["seven", 7], ["one", 1]]) {
      const b = el.createEl("button", { text: label });
      b.onclick = () => open("notes.md", line);
    }
  };`;
  const { app } = await showAgent({ "doc.md": agentDoc(AGENT_OUT), [AGENT_OUT]: script, "notes.md": "# n\n" });
  for (const [label, line] of [["seven", 6], ["one", 0]]) {
    const before = app.opened.length;
    await clickOn(viewEl(app).all().find((e) => e.tag === "button" && e.text === label));
    await settle();
    assert.equal(app.opened.length, before + 1, `${label}: one file opened`);
    const last = app.opened[app.opened.length - 1];
    assert.equal(last.path, "notes.md", label);
    assert.equal(last.state && last.state.eState && last.state.eState.line, line, label);
  }
});

// Adversarial where: a path that escapes `views/` (a parent segment, an
// absolute or drive path, a backslash, a sibling folder whose name merely starts
// with `views`) is read and run, so any document can run any vault file.
test("a view: path outside views/ is refused without running anything, one plain line naming it", async (t) => {
  const rows = [
    ["parent folder", "../x.js"],
    ["absolute", "/abs.js"],
    ["absolute inside a views folder", "/views/x.js"],
    ["drive letter", "C:/x.js"],
    ["parent segment after views/", "views/../secret.js"],
    ["backslash parent segment after views/", "views/..\\x.js"],
    ["a sibling folder starting with views", "views-old/x.js"],
    ["another folder", "notes/x.js"],
    ["no folder", "x.js"],
    ["vault folder above views", ".compass/views/x.js"],
  ];
  for (const [name, view] of rows) {
    await t.test(name, async () => {
      const base = view.split(/[\\/]/).pop();
      const files = { "doc.md": agentDoc(view), [P24]: PLAN_24, [view]: drawScript("decoy"), [base]: drawScript("decoy"), [`views/${base}`]: drawScript("decoy"), "secret.js": drawScript("decoy"), "abs.js": drawScript("decoy") };
      const { app } = await quietly(() => showAgent(files));
      await assertRefusedAndUsable(app, name, view);
    });
  }
});

// Adversarial where: a missing file, a syntax error, a throw, a rejected
// promise or an export that is not a function takes the panel down or leaves it
// blank with no word, or reports two lines.
test("a missing, unparsable, throwing, rejecting or non-function script gives one plain line naming it and leaves the panel usable", async (t) => {
  const rows = [
    ["missing file", null],
    ["syntax error", "module.exports = ({ el }) => {"],
    ["throws", `module.exports = () => { throw new Error("boom"); };`],
    ["throws while loading", `throw new Error("boom at load");`],
    ["rejected promise", `module.exports = async () => { await null; throw new Error("late boom"); };`],
    ["returns a rejected promise", `module.exports = () => Promise.reject(new Error("rejected"));`],
    ["exports a number", "module.exports = 42;"],
    ["exports nothing", "// no export\n"],
  ];
  for (const [name, script] of rows) {
    await t.test(name, async () => {
      const files = { "doc.md": agentDoc("views/bad.js"), [P24]: PLAN_24 };
      if (script !== null) files["views/bad.js"] = script;
      const { app } = await quietly(() => showAgent(files));
      await assertRefusedAndUsable(app, name, "views/bad.js");
    });
  }
});

// Adversarial where: any `view:` line, even one in the body or under another
// key, runs a script; or a document with a `view:` still draws its type's view;
// or a document with no `view:` loses its ready-made view.
test("a view: property replaces the type's view; no property, or a look-alike line, keeps it", async (t) => {
  const script = drawScript("v");
  const planWithView = (value) => PLAN_24.replace("type: plan\n", `type: plan\nview: ${value}\n`);
  const drawsScript = [
    ["plain", agentDoc(AGENT_OUT)],
    ["double-quoted", agentDoc(`"${AGENT_OUT}"`)],
    ["single-quoted", agentDoc(`'${AGENT_OUT}'`)],
    ["trailing spaces", agentDoc(`${AGENT_OUT}   `)],
    ["CRLF and a byte-order mark", "\uFEFF" + agentDoc(AGENT_OUT).replace(/\n/g, "\r\n")],
    ["among other properties, no type", `---\ntitle: D\nstatus: draft\nview: ${AGENT_OUT}\ntags: [a]\n---\nbody\n`],
    ["a plan, which has a ready-made view", planWithView(AGENT_OUT)],
  ];
  for (const [name, doc] of drawsScript) {
    await t.test(`draws the script: ${name}`, async () => {
      const { app } = await showAgent({ "doc.md": doc, [AGENT_OUT]: script });
      assert.equal(agentOuts(app).length, 1);
      assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 0, "no ready-made board beside it");
      assert.equal(agentNotes(app).length, 0);
    });
  }
  const keepsView = [
    ["a plan with no view", PLAN_24, ".compass-plan-board"],
    ["a view line in the body only", `---\ntype: plan\n---\n# P\n\nview: ${AGENT_OUT}\n`, ".compass-plan-board"],
    ["a longer key ending in view", planWithView(AGENT_OUT).replace("view:", "subview:"), ".compass-plan-board"],
    ["a lesson with no view", agentDoc(null), ".compass-view-note"],
    ["no frontmatter, a view line in the text", `# Notes\n\nview: ${AGENT_OUT}\n`, null],
  ];
  for (const [name, doc, want] of keepsView) {
    await t.test(`keeps its own view: ${name}`, async () => {
      const { app } = await showAgent({ "doc.md": doc, [AGENT_OUT]: script });
      assert.equal(agentOuts(app).length, 0, "the script did not run");
      assert.equal(customOf(app).length, 0);
      if (want) assert.ok(viewEl(app).querySelectorAll(want).length >= 1, `${want} drawn`);
    });
  }
});

// Adversarial where: a redraw (a save of the document, a layout change) appends
// a second drawing instead of replacing the first, or caches the script so an
// edited script keeps drawing its old output.
test("fifty redraws leave one drawing, and an edited script draws its new output in place of the old", async () => {
  const { app } = await showAgent({ "doc.md": agentDoc(AGENT_OUT), [AGENT_OUT]: drawScript("v1") });
  for (let i = 0; i < 50; i++) {
    app.store.set("doc.md", agentDoc(AGENT_OUT, "lesson", `tags: [t${i}]\n`));
    await app.listeners.modify(mdFile("doc.md"));
    app.wsListeners["layout-change"]();
    await loopSettle();
  }
  assert.equal(customOf(app).length, 1);
  assert.equal(agentOuts(app).length, 1);
  assert.equal(viewEl(app).querySelectorAll(".compass-view-script").length, 1);

  app.store.set(AGENT_OUT, drawScript("v2"));
  await app.listeners.modify(mdFile("doc.md"));
  await loopSettle();
  assert.equal(agentOuts(app).length, 1);
  assert.match(agentOuts(app)[0].text, /RAN-v2/);
  assert.doesNotMatch(viewText(app), /RAN-v1/);
});

// Adversarial where: a slow script of a document the human has left finishes
// later and draws over the document now in view, or two redraws that overlap a
// slow script each draw and leave two drawings.
test("a slow script finishing after the human moved on draws nothing, and overlapping redraws leave one drawing", async (t) => {
  const slow = `module.exports = async ({ app, el }) => { await app.gate.wait; el.createEl("div", { cls: "agent-out", text: "RAN-slow" }); };`;
  const files = { "doc.md": agentDoc("views/slow.js"), "views/slow.js": slow, "other.md": agentDoc(null) };
  await t.test("moved to another document", async () => {
    const { app, plugin } = await loaded(files);
    app.gate = gate();
    await openDoc(app, "doc.md");
    await plugin.openViewPanel();
    await loopSettle();
    await openDoc(app, "other.md");
    await loopSettle();
    app.gate.release();
    await loopSettle();
    assert.equal(agentOuts(app).length, 0);
    assert.doesNotMatch(viewText(app), /RAN-slow/);
    assert.match(viewText(app), /lesson/);
  });
  await t.test("two redraws while the script waits", async () => {
    const { app, plugin } = await loaded(files);
    app.gate = gate();
    await openDoc(app, "doc.md");
    await plugin.openViewPanel();
    await loopSettle();
    await app.listeners.modify(mdFile("doc.md"));
    await app.listeners.modify(mdFile("doc.md"));
    await loopSettle();
    app.gate.release();
    await loopSettle();
    assert.equal(agentOuts(app).length, 1);
    assert.equal(customOf(app).length, 1);
  });
});

// ---- a view an agent writes: paths that slip a textual check, and the held document ----

// Adversarial where: the `views/` check is purely textual, so a segment that a
// file system folds into a parent step (`.. ` with a trailing space, which
// Windows reads as `..`), a segment doubled or dotted, or a differently cased
// folder name is read and run from outside the views folder.
test("a view: path that a file system could fold out of views/ is refused, one plain line naming it", async (t) => {
  const rows = [
    ["parent segment with a trailing space", "views/.. /x.js"],
    ["current-folder segment", "views/./x.js"],
    ["doubled slash", "views//x.js"],
    ["dot-dot after a dot", "views/./../x.js"],
    ["differently cased folder", "Views/x.js"],
    ["trailing slash", "views/x.js/"],
  ];
  for (const [name, view] of rows) {
    await t.test(name, async () => {
      const files = { "doc.md": agentDoc(view), [P24]: PLAN_24, [view]: drawScript("decoy"), "x.js": drawScript("decoy") };
      const { app } = await quietly(() => showAgent(files));
      await assertRefusedAndUsable(app, name, view);
    });
  }
});

// Adversarial where: a script that never settles holds the panel, so the next
// document never draws, or its pending state leaves a note behind.
test("a script that never resolves leaves the panel usable and the next document draws", async () => {
  const hang = `module.exports = () => new Promise(() => {});`;
  const { app } = await showAgent({ "doc.md": agentDoc("views/hang.js"), "views/hang.js": hang, [P24]: PLAN_24 });
  assert.equal(agentNotes(app).length, 0);
  await openDoc(app, P24);
  await loopSettle();
  assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 1);
  assert.equal(customOf(app).length, 0, "the hung drawing left with its document");
});

// Adversarial where: a script that drew part of its output and then threw leaves
// the half drawing beside the failure line, or a script that fails after the
// human moved on writes its failure line onto the document now in view.
test("a script that fails after drawing leaves only the failure line, and a late failure never reaches another document", async (t) => {
  await t.test("draws then throws", async () => {
    const script = `module.exports = ({ el }) => { el.createEl("div", { cls: "agent-out", text: "RAN-half" }); throw new Error("after half"); };`;
    const { app } = await quietly(() => showAgent({ "doc.md": agentDoc("views/half.js"), "views/half.js": script }));
    assert.equal(agentOuts(app).length, 0, "the half drawing is gone");
    assert.equal(agentNotes(app).length, 1);
    assert.match(agentNotes(app)[0].text, /views\/half\.js/);
  });
  await t.test("rejects after the human moved on", async () => {
    const script = `module.exports = async ({ app }) => { await app.gate.wait; throw new Error("late"); };`;
    const { app, plugin } = await loaded({ "doc.md": agentDoc("views/late.js"), "views/late.js": script, [P24]: PLAN_24 });
    app.gate = gate();
    await openDoc(app, "doc.md");
    await plugin.openViewPanel();
    await loopSettle();
    await openDoc(app, P24);
    await loopSettle();
    await quietly(async () => { app.gate.release(); await loopSettle(); });
    assert.equal(agentNotes(app).length, 0, "no line from the left document");
    assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 1);
  });
});

// Adversarial where: a redraw that finds nothing changed still bumps the draw
// counter, so a script that fails afterwards sees its draw as replaced, adds no
// failure line and leaves the half drawing under the script's path.
test("a script that rejects after an unchanged redraw still reports its failure", async () => {
  const script = `module.exports = async ({ app, el }) => { el.createEl("div", { cls: "agent-out", text: "RAN-part" }); await app.gate.wait; throw new Error("late boom"); };`;
  const { app, plugin } = await loaded({ "doc.md": agentDoc("views/late.js"), "views/late.js": script });
  app.gate = gate();
  await openDoc(app, "doc.md");
  await plugin.openViewPanel();
  await loopSettle();
  app.wsListeners["layout-change"]();
  await loopSettle();
  await quietly(async () => { app.gate.release(); await loopSettle(); });
  assert.equal(agentNotes(app).length, 1, "one failure line");
  assert.equal(agentOuts(app).length, 0, "no half drawing left");
});

// Adversarial where: a script left running for a document the human left calls
// `open` later; the hold then pins the panel to the drawing now shown (not the
// document the script opened), so the opened document is in view with another
// document's drawing.
test("open called by a script whose draw was replaced does not pin the panel to a stale drawing", async () => {
  const script = `module.exports = async ({ app, open }) => { await app.gate.wait; open(${JSON.stringify(P24)}, 1); };`;
  const { app, plugin } = await loaded({ "doc.md": agentDoc("views/late.js"), "views/late.js": script, "other.md": agentDoc(null), [P24]: PLAN_24 });
  app.gate = gate();
  await openDoc(app, "doc.md");
  await plugin.openViewPanel();
  await loopSettle();
  await openDoc(app, "other.md");
  await loopSettle();
  app.gate.release();
  await loopSettle();
  assert.equal(app.active.path, P24, "the late open landed");
  assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 1, "the panel shows the plan now in view");
});

// Adversarial where: `open` of a path that is already in view, or that does not
// exist, sets the hold with no file change to release it, so the drawing is
// frozen: an edited script or document never redraws while that document stays
// in view.
test("open of the document already in view, or of a missing path, leaves the drawing live", async (t) => {
  for (const [name, target] of [["its own document", "doc.md"], ["a missing path", "nowhere.md"]]) {
    await t.test(name, async () => {
      const script = (label) => `module.exports = ({ el, open }) => { const b = el.createEl("button", { text: "go" }); b.onclick = () => open(${JSON.stringify(target)}, 3); el.createEl("div", { cls: "agent-out", text: "RAN-${label}" }); };`;
      const { app } = await showAgent({ "doc.md": agentDoc(AGENT_OUT), [AGENT_OUT]: script("v1") });
      await clickOn(viewEl(app).all().find((e) => e.tag === "button" && e.text === "go"));
      await settle();
      app.store.set(AGENT_OUT, script("v2"));
      await app.listeners.modify(mdFile(AGENT_OUT));
      await loopSettle();
      assert.match(viewText(app), /RAN-v2/, "an edited script redraws");
    });
  }
});

// Adversarial where: the hold outlives the human's own navigation: after the
// script opens a document and the human goes elsewhere and comes back to it,
// the panel still shows the first document's drawing instead of that
// document's own view.
test("a document a script opened keeps the drawing only while it is in view", async () => {
  const script = `module.exports = ({ el, open }) => { const b = el.createEl("button", { text: "go" }); b.onclick = () => open("notes.md", 1); el.createEl("div", { cls: "agent-out", text: "RAN-held" }); };`;
  const { app } = await showAgent({ "doc.md": agentDoc(AGENT_OUT), [AGENT_OUT]: script, "notes.md": agentDoc(null), [P24]: PLAN_24 });
  await clickOn(viewEl(app).all().find((e) => e.tag === "button" && e.text === "go"));
  await settle();
  await loopSettle();
  assert.equal(app.active.path, "notes.md");
  assert.equal(agentOuts(app).length, 1, "kept while the opened document is in view");
  await openDoc(app, P24);
  await loopSettle();
  assert.equal(viewEl(app).querySelectorAll(".compass-plan-board").length, 1);
  assert.equal(agentOuts(app).length, 0);
  await openDoc(app, "notes.md");
  await loopSettle();
  assert.equal(agentOuts(app).length, 0, "the hold ended with the navigation");
  assert.match(viewText(app), /lesson/);
  await openDoc(app, "doc.md");
  await loopSettle();
  assert.equal(agentOuts(app).length, 1, "the script's own document draws again");
});

// Adversarial where: two documents naming one script share state (the second
// shows the first's file or text), or an unchanged text under a second path
// reuses the first drawing.
test("two documents naming one script each draw their own file and text, with no state shared between runs", async () => {
  const script = `let runs = 0; module.exports = ({ el, file, text }) => { runs++; el.createEl("div", { cls: "agent-out", text: [file.path, text.length, runs].join("|") }); };`;
  const a = agentDoc(AGENT_OUT);
  const b = agentDoc(AGENT_OUT, "lesson", "tags: [more]\n");
  const { app } = await showAgent({ "a.md": a, "b.md": b, [AGENT_OUT]: script }, "a.md");
  assert.equal(agentOuts(app)[0].text, `a.md|${a.length}|1`);
  await openDoc(app, "b.md");
  await loopSettle();
  assert.equal(agentOuts(app).length, 1);
  assert.equal(agentOuts(app)[0].text, `b.md|${b.length}|1`);
  await openDoc(app, "a.md");
  await loopSettle();
  assert.equal(agentOuts(app)[0].text, `a.md|${a.length}|1`);
  const longer = a + "more body\n";
  app.store.set("a.md", longer);
  await app.listeners.modify(mdFile("a.md"));
  await loopSettle();
  assert.equal(agentOuts(app)[0].text, `a.md|${longer.length}|1`, "text is the live file");
});

// ---- delivery confirmation: a `.seen` file beside each request this surface takes ----

const seenPaths = (app) => [...app.store.keys()].filter((k) => k.endsWith(".seen")).sort();

// Adversarial where: the plugin takes a request through the link and tells
// Compass nothing, so `compass review` withdraws a request that is on screen;
// the claim lands beside another file (a folder prefix is dropped, the
// `.request.json` suffix stays), is not empty, or a request that names no
// surface (an older Compass) is not counted as this surface's own.
test("a request taken through the link writes <id>.seen beside it, whether it names this surface or none", async () => {
  for (const [label, extra] of [["names obsidian", { surface: "obsidian" }], ["names no surface", {}]]) {
    const { app, plugin } = await loaded({
      "specs/a.md": "x",
      ".compass/tmp/review/31.request.json": req("31", "specs/a.md", extra),
    });
    await plugin.handler({ request: ".compass/tmp/review/31.request.json" });
    await sleep();
    assert.deepEqual(seenPaths(app), [".compass/tmp/review/31.seen"], label);
    assert.equal(app.store.get(".compass/tmp/review/31.seen"), "", `${label}: the claim is an empty file`);
    assert.ok(app.store.has(".compass/tmp/review/31.request.json"), "the request itself stays");
  }
});

// Adversarial where: the start-up scan shows the cards but writes no claim (a
// window opened on a waiting request is withdrawn after the window), or claims
// an answered, damaged or other-surface request.
test("the start-up scan writes <id>.seen for the unanswered requests of this surface and for no others", async () => {
  const { app } = await loaded({
    "a.md": "x", "b.md": "y", "c.md": "z", "d.md": "w",
    "tmp/review/21.request.json": req("21", "a.md", { surface: "obsidian" }),
    "tmp/review/22.request.json": req("22", "b.md", { surface: "obsidian" }), "tmp/review/22.verdict.json": "{}",
    "tmp/review/23.request.json": req("23", "c.md", { surface: "vscode" }),
    "tmp/review/24.request.json": req("24", "d.md", { surface: "cursor" }),
    "tmp/review/bad.request.json": "{nope",
  });
  await app.workspace.ready();
  await sleep();
  assert.deepEqual(seenPaths(app), ["tmp/review/21.seen"]);
});

// Adversarial where: the link handler claims a request addressed to VS Code or
// Cursor, so Compass sees it taken and the editor that should show it is never
// waited on.
test("a request addressed to another surface is given no <id>.seen by the link handler", async () => {
  for (const surface of ["vscode", "cursor"]) {
    const { app, plugin } = await loaded({
      "a.md": "x", "tmp/review/41.request.json": req("41", "a.md", { surface }),
    });
    try { await plugin.handler({ request: "tmp/review/41.request.json" }); } catch (e) { /* what the handler does with the link is not under test */ }
    await sleep();
    assert.deepEqual(seenPaths(app), [], surface);
  }
});

// Adversarial where: a request that does not parse or names no file is
// claimed, so Compass believes a review is on screen that never opened.
test("a malformed request given through the link is not claimed", async () => {
  const { app, plugin } = await loaded({
    "tmp/review/4.request.json": '{"file": 1}',
    "tmp/review/5.request.json": "{nope",
  });
  await plugin.handler({ request: "tmp/review/4.request.json" });
  await plugin.handler({ request: "tmp/review/5.request.json" });
  await sleep();
  assert.deepEqual(seenPaths(app), []);
});

// Adversarial where: the claim is written on every call that touches an
// entry, not only the one that takes it, so a re-announced request keeps
// recreating a file that was removed.
test("a request taken again after its claim was removed does not get the claim written a second time", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "tmp/review/51.request.json": req("51", "a.md", { surface: "obsidian" }),
  });
  await plugin.handler({ request: "tmp/review/51.request.json" });
  await sleep();
  assert.deepEqual(seenPaths(app), ["tmp/review/51.seen"]);
  app.store.delete("tmp/review/51.seen");
  await plugin.handler({ request: "tmp/review/51.request.json" });
  await sleep();
  assert.deepEqual(seenPaths(app), []);
});

// Adversarial where: a vault that refuses the write of the claim makes the
// handler throw, so the card never appears and the human cannot answer a
// review that was delivered.
test("a failed write of <id>.seen is not thrown, and the card still opens and answers", async () => {
  const { app, plugin } = await loaded({
    "a.md": "x", "tmp/review/61.request.json": req("61", "a.md", { surface: "obsidian" }),
  });
  const write = app.vault.adapter.write;
  app.vault.adapter.write = async (p, d) => { if (p.endsWith(".seen")) throw new Error("EACCES"); return write(p, d); };
  await plugin.handler({ request: "tmp/review/61.request.json" });
  await sleep();
  assert.deepEqual(cardIds(app), ["61"]);
  await click(cardBtn(app, "61", "Approve"));
  await sleep();
  assert.equal(JSON.parse(app.store.get("tmp/review/61.verdict.json")).verdict, "approved");
});

// ---- an updated plugin takes effect in a running Obsidian: recheck reloads on a manifest change ----

const manifestJson = (version) => JSON.stringify({ id: PLUGIN_ID, name: "Compass Review", version });
const RELOAD = [["disable", PLUGIN_ID], ["loadManifests"], ["enable", PLUGIN_ID]];

// A plugin loaded at `loadedVersion` in a vault whose plugin folder holds `diskManifest`
// (undefined: no manifest.json file).
async function loadedAs(loadedVersion, diskManifest, files = {}) {
  const app = makeApp({ ...files, ...(diskManifest === undefined ? {} : { [MANIFEST_PATH]: diskManifest }) });
  app.plugins.manifests = { [PLUGIN_ID]: { id: PLUGIN_ID, version: loadedVersion } };
  const plugin = new CompassReview(app, { id: PLUGIN_ID, version: loadedVersion, dir: PLUGIN_DIR });
  app.plugins.instance = plugin;
  await plugin.onload();
  return { app, plugin };
}

// Console output while `fn` runs.
async function withConsoleCaptured(fn) {
  const names = ["log", "info", "warn", "error", "debug"];
  const original = Object.fromEntries(names.map((n) => [n, console[n]]));
  const lines = [];
  for (const n of names) console[n] = (...args) => { lines.push([n, ...args]); };
  try { await fn(); } finally { for (const n of names) console[n] = original[n]; }
  return lines;
}

// Adversarial where: the reload decision is wrong at its edges: an identical
// version reloads (a reload every interval), a different version does not
// (the running plugin stays old and the `.seen` claim never comes), only a
// newer version counts (a downgrade or a 0.10.0 vs 0.9.0 pair is judged by
// order instead of difference), or a manifest that is absent, damaged or not
// an object throws out of recheck or reloads into a plugin that cannot be read.
test("recheck reloads the plugin when the manifest on disk names a different version, and only then", async () => {
  const rows = [
    { name: "same version", loaded: "3.2.1", disk: manifestJson("3.2.1"), reload: false },
    { name: "newer version", loaded: "3.2.1", disk: manifestJson("3.3.0"), reload: true },
    { name: "older version on disk", loaded: "3.2.1", disk: manifestJson("3.1.9"), reload: true },
    { name: "0.9.0 on disk under a loaded 0.10.0", loaded: "0.10.0", disk: manifestJson("0.9.0"), reload: true },
    { name: "no manifest.json", loaded: "3.2.1", disk: undefined, reload: false, logged: true },
    { name: "manifest that does not parse", loaded: "3.2.1", disk: "{nope", reload: false, logged: true },
    { name: "manifest that parses to null", loaded: "3.2.1", disk: "null", reload: false, logged: true },
  ];
  for (const row of rows) {
    const { app, plugin } = await loadedAs(row.loaded, row.disk);
    const logged = await withConsoleCaptured(async () => { await plugin.recheck(); await sleep(); });
    assert.deepEqual(app.plugins.calls, row.reload ? RELOAD : [], row.name);
    if (row.logged) assert.ok(logged.length > 0, `${row.name}: the failure is logged`);
  }
});

// Adversarial where: the version a reload was made for is not remembered, so
// a reload that leaves the old instance running (or fails) repeats on every
// recheck; or it is remembered once for good, so a later update is never
// reloaded; or two overlapping rechecks both reload.
test("a differing version reloads once, a further version reloads again, and overlapping rechecks reload once", async () => {
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"));
  let enableFails = false;
  app.plugins.disablePlugin = async (id) => { app.plugins.calls.push(["disable", id]); await sleep(); };
  app.plugins.enablePlugin = async (id) => { app.plugins.calls.push(["enable", id]); if (enableFails) throw new Error("reload failed"); };
  const recheckQuietly = async () => { await plugin.recheck().catch(() => {}); await sleep(); };

  await Promise.all([plugin.recheck(), plugin.recheck()]);
  await recheckQuietly();
  await recheckQuietly();
  assert.deepEqual(app.plugins.calls, RELOAD, "the running instance still reports 3.2.1, and 3.3.0 was reloaded for once");

  app.store.set(MANIFEST_PATH, manifestJson("3.4.0"));
  enableFails = true;
  await recheckQuietly();
  await recheckQuietly();
  await recheckQuietly();
  assert.deepEqual(app.plugins.calls, [...RELOAD, ...RELOAD], "3.4.0 reloads once more, and its failed reload is not retried");
});

// Adversarial where: the reload drops the reviews waiting in the window: the
// new instance does not rescan the requests, so an older plugin's pending
// review is never claimed with `<id>.seen` and `compass review` withdraws a
// review that is on screen.
test("a reload leaves a pending review claimed by the new instance with <id>.seen", async () => {
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"), {
    "a.md": "x", "tmp/review/71.request.json": req("71", "a.md"),
  });
  await plugin.handler({ request: "tmp/review/71.request.json" });
  await sleep();
  app.store.delete("tmp/review/71.seen");

  await plugin.recheck();
  await sleep();

  assert.deepEqual(app.plugins.calls, RELOAD);
  assert.notEqual(app.plugins.instance, plugin, "a new instance was loaded");
  assert.equal(app.plugins.instance.manifest.version, "3.3.0");
  assert.deepEqual(seenPaths(app), ["tmp/review/71.seen"]);
  assert.ok(app.plugins.instance.pending.has("71"), "the new instance holds the review");
  assert.equal(app.store.has("tmp/review/71.verdict.json"), false, "the reload answers nothing");
  await app.plugins.instance.recheck();
  await sleep();
  assert.deepEqual(app.plugins.calls, RELOAD, "the new instance finds nothing to reload for");
});

// ---- reload edge cases the manifest check introduces ----

// Adversarial where: a manifest.json that parses but carries no usable
// `version` (missing, empty, a number, an array) or a plugin whose `dir` is
// unknown is treated as a different version, so the plugin disables itself
// and cannot be enabled again from a file that names no version; or the
// failure throws out of recheck.
test("a manifest without a usable version, or an unknown plugin folder, neither reloads nor throws", async () => {
  const rows = [
    { name: "no version key", disk: JSON.stringify({ id: PLUGIN_ID }) },
    { name: "empty version", disk: JSON.stringify({ id: PLUGIN_ID, version: "" }) },
    { name: "numeric version", disk: JSON.stringify({ id: PLUGIN_ID, version: 3.3 }) },
    { name: "array version", disk: JSON.stringify({ id: PLUGIN_ID, version: ["3.3.0"] }) },
    { name: "manifest is an array", disk: "[]" },
    { name: "empty file", disk: "" },
  ];
  for (const row of rows) {
    const { app, plugin } = await loadedAs("3.2.1", row.disk);
    const logged = await withConsoleCaptured(async () => { await plugin.recheck(); await sleep(); });
    assert.deepEqual(app.plugins.calls, [], row.name);
    assert.ok(logged.length > 0, `${row.name}: the failure is logged`);
  }
  const app = makeApp({ [MANIFEST_PATH]: manifestJson("3.3.0") });
  for (const dir of [undefined, "", 7]) {
    const plugin = new CompassReview(app, { id: PLUGIN_ID, version: "3.2.1", dir });
    app.plugins.instance = plugin;
    await plugin.onload();
    await withConsoleCaptured(async () => { await plugin.recheck(); await sleep(); });
    assert.deepEqual(app.plugins.calls, [], `dir ${String(dir)}`);
  }
});

// Adversarial where: an unreadable manifest is logged on every 5-second
// recheck (a log flood), or logged once for good so a second, different
// failure after a good read goes unreported; the stale-problem memory must
// reset once the manifest reads again.
test("an unreadable manifest is logged once per distinct problem and again after a good read", async () => {
  const { app, plugin } = await loadedAs("3.2.1", "{nope");
  const recheckLogged = async () => (await withConsoleCaptured(async () => { await plugin.recheck(); await sleep(); })).length;

  assert.ok((await recheckLogged()) > 0, "first failure is logged");
  assert.equal(await recheckLogged(), 0, "the same failure is not logged again");
  assert.equal(await recheckLogged(), 0);

  app.store.set(MANIFEST_PATH, manifestJson("3.2.1"));
  assert.equal(await recheckLogged(), 0, "a good read logs nothing");
  app.store.set(MANIFEST_PATH, "{nope");
  assert.ok((await recheckLogged()) > 0, "the same failure after a good read is logged again");
  assert.deepEqual(app.plugins.calls, []);
});

// Adversarial where: the version check is a numeric or ordered comparison
// that mishandles non-numeric forms; any string that differs, a pre-release
// or build-metadata form included, must be reloaded for, and an identical
// pre-release string must not.
test("pre-release and build-metadata version strings are compared by difference, not by order", async () => {
  const rows = [
    { name: "same pre-release", loaded: "0.6.0-beta.1", disk: "0.6.0-beta.1", reload: false },
    { name: "pre-release to release", loaded: "0.6.0-beta.1", disk: "0.6.0", reload: true },
    { name: "release to pre-release of the same number", loaded: "0.6.0", disk: "0.6.0-rc.1", reload: true },
    { name: "build metadata only", loaded: "0.6.0+a", disk: "0.6.0+b", reload: true },
    { name: "case differs", loaded: "0.6.0-Beta", disk: "0.6.0-beta", reload: true },
    { name: "surrounding space", loaded: "0.6.0", disk: "0.6.0 ", reload: true },
  ];
  for (const row of rows) {
    const { app, plugin } = await loadedAs(row.loaded, manifestJson(row.disk));
    await plugin.recheck();
    await sleep();
    assert.deepEqual(app.plugins.calls, row.reload ? RELOAD : [], row.name);
  }
});

// Adversarial where: when the reload cannot start (disable rejects) the
// plugin is left running but the failure is thrown out of recheck, or enable
// is still attempted on a plugin that was never disabled.
test("a rejected disablePlugin is logged, enable is not attempted, and recheck still drops dead reviews", async () => {
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"), {
    "a.md": "x", "tmp/review/81.request.json": req("81", "a.md"),
  });
  await plugin.handler({ request: "tmp/review/81.request.json" });
  await sleep();
  app.plugins.disablePlugin = async (id) => { app.plugins.calls.push(["disable", id]); throw new Error("cannot disable"); };
  const logged = await withConsoleCaptured(async () => { await plugin.recheck(); await sleep(); });
  assert.deepEqual(app.plugins.calls, [["disable", PLUGIN_ID]]);
  assert.ok(logged.some((l) => l[0] === "error"), "the failure is logged as an error");
  assert.ok(plugin.pending.has("81"), "the review is still held by the running instance");
  app.store.delete("tmp/review/81.request.json");
  await plugin.recheck();
  assert.equal(plugin.pending.has("81"), false, "the recheck still runs after a failed reload on later passes");
});

// Adversarial where: the reload rebuilds the pending map from the request
// files, so what the human typed on a review card but has not sent (the note,
// the file position, the read marks) is lost when an update lands mid-review.
test("a reload keeps a note typed on a review card that has not been sent", async () => {
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"), {
    "a.md": "x", "tmp/review/91.request.json": req("91", "a.md"),
  });
  await plugin.handler({ request: "tmp/review/91.request.json" });
  await sleep();
  typeInto(notesIn(cardFor(app, "91")), "half-written thought");

  await plugin.recheck();
  await sleep();

  assert.deepEqual(app.plugins.calls, RELOAD);
  const next = app.plugins.instance;
  assert.notEqual(next, plugin, "a new instance was loaded");
  assert.equal(next.pending.get("91").states.get("a.md").note, "half-written thought");
});

// Adversarial where: a review whose request already has a verdict, or that
// belongs to another surface, is claimed by the new instance's scan after a
// reload (a `.seen` for a review Obsidian must not hold).
test("a reload does not claim a request that has a verdict or belongs to another surface", async () => {
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"), {
    "a.md": "x",
    "tmp/review/92.request.json": req("92", "a.md"),
    "tmp/review/92.verdict.json": JSON.stringify({ id: "92", verdict: "approved" }),
    "tmp/review/93.request.json": req("93", "a.md", { surface: "vscode" }),
  });
  await plugin.recheck();
  await sleep();
  assert.deepEqual(app.plugins.calls, RELOAD);
  assert.deepEqual(seenPaths(app), []);
  assert.deepEqual(cardIds(app), []);
});

// ---- a reload that cannot enable the plugin again ----

// Adversarial where: enable rejects once after disable succeeded and the plugin
// stays off for good; or it is retried without end; or the second failure goes
// unannounced so the human never learns Compass Review is switched off.
test("a failed enable after a successful disable is retried once, then the human is told to switch the plugin on", async () => {
  const waitMs = (ms) => new Promise((r) => setTimeout(r, ms));
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"));
  plugin.reloadRetryMs = 5;
  let enableFails = 1;
  const realEnable = app.plugins.enablePlugin;
  app.plugins.enablePlugin = async (id) => {
    if (enableFails-- > 0) { app.plugins.calls.push(["enable", id]); throw new Error("enable failed"); }
    return realEnable(id);
  };
  await withConsoleCaptured(async () => { await plugin.recheck(); await waitMs(40); });
  assert.deepEqual(app.plugins.calls, [["disable", PLUGIN_ID], ["loadManifests"], ["enable", PLUGIN_ID], ["enable", PLUGIN_ID]]);
  assert.equal(app.plugins.instance.manifest.version, "3.3.0", "the retry loaded the new version");
  assert.deepEqual(notices, [], "a retry that works says nothing");

  const second = await loadedAs("3.2.1", manifestJson("3.3.0"));
  second.plugin.reloadRetryMs = 5;
  second.app.plugins.enablePlugin = async (id) => { second.app.plugins.calls.push(["enable", id]); throw new Error("enable failed"); };
  await withConsoleCaptured(async () => { await second.plugin.recheck(); await waitMs(40); await second.plugin.recheck(); await waitMs(40); });
  assert.deepEqual(second.app.plugins.calls, [["disable", PLUGIN_ID], ["loadManifests"], ["enable", PLUGIN_ID], ["enable", PLUGIN_ID]]);
  assert.equal(notices.length, 1);
  assert.match(notices[0], /Settings > Community plugins/);
});

// Adversarial where: the saved state is kept after use, so a later reload
// restores a stale note over what the human has since sent or cleared.
test("the state saved for a reload is restored once and then cleared", async () => {
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"), {
    "a.md": "x", "tmp/review/95.request.json": req("95", "a.md"),
  });
  await plugin.handler({ request: "tmp/review/95.request.json" });
  await sleep();
  typeInto(notesIn(cardFor(app, "95")), "kept");
  await plugin.recheck();
  await sleep();
  assert.equal(app.plugins.instance.pending.get("95").states.get("a.md").note, "kept");
  assert.deepEqual(JSON.parse(app.store.get(`${PLUGIN_DIR}/carried-reviews.json`)), {});
});

// ---- each file of a several-file review has its own verdict ----

const rowButton = (app, i, name, id = "1") => button(rowsIn(cardFor(app, id))[i], name);
async function decide(app, i, name, id = "1") {
  const b = rowButton(app, i, name, id);
  assert.ok(b, `row ${i} has no "${name}" button`);
  await click(b);
  await sleep();
}
async function noteOn(app, i, text, id = "1") {
  await goToRow(app, i, id);
  typeInto(notesIn(cardFor(app, id)), text);
}
async function pickAll(app, picks, id = "1") {
  for (const [i, name] of picks.entries()) if (name) await decide(app, i, name, id);
}
const answered = (app) => verdictOf(app, "tmp/review/1.verdict.json");
const sentVerdicts = (app) => answered(app).files.map((f) => f.verdict);

// Adversarial where: the several-file card keeps the card-wide Approve and
// Needs changes buttons beside (or instead of) the row buttons, a row lacks its
// note field or one of its two buttons, a Send button remains, or Approve all
// is missing or waits for decisions.
test("a several-file card gives each row a note field, Approve and Needs changes and ends with Approve all alone", async () => {
  const { app } = await openSet();
  const card = cardFor(app, "1");
  const rows = rowsIn(card);
  assert.equal(rows.length, 4);
  for (const [i, row] of rows.entries()) {
    assert.ok(button(row, "Approve"), `row ${i} Approve`);
    assert.ok(button(row, "Needs changes"), `row ${i} Needs changes`);
    assert.ok(rowNoteIn(card, i), `row ${i} note field`);
  }
  for (const name of ["Approve", "Needs changes"]) {
    const all = card.all().filter((e) => e.tag === "button" && e.text === name);
    assert.equal(all.length, 4, `${name} appears once per row and nowhere else`);
    assert.ok(all.every((b) => b.closest(".compass-review-row")), `${name} sits inside a row`);
  }
  assert.equal(button(card, "Send"), undefined, "no Send button");
  assert.ok(button(card, "Approve all"), "Approve all");
  assert.notEqual(button(card, "Approve all").disabled, true, "Approve all never waits");
});
// Adversarial where: a one-file card gains per-row choices, Send or Approve
// all (its contract is unchanged), or loses its card-wide buttons.
test("a one-file card keeps its Approve and Needs changes buttons and has no row choice, Send or Approve all", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const card = cardFor(app, "1");
  for (const name of ["Approve", "Needs changes"]) {
    const all = card.all().filter((e) => e.tag === "button" && e.text === name);
    assert.equal(all.length, 1, name);
    assert.equal(all[0].closest(".compass-review-row"), null, `${name} is the card's, not the row's`);
  }
  assert.equal(button(card, "Send"), undefined);
  assert.equal(button(card, "Approve all"), undefined);
  assert.equal(button(rowsIn(card)[0], "Approve"), undefined);
  assert.equal(button(rowsIn(card)[0], "Needs changes"), undefined);
});

// Adversarial where: Needs changes sends with no note or edit, the note or edit
// of another file satisfies a row, a whitespace note counts, the rule is
// checked once and never again after the note is cleared, or a row sent as
// Approve needs anything.
test("Needs changes on a row is enabled by a note or an edit of that row alone, and Approve needs nothing", async (t) => {
  await t.test("nothing written: Approve sends, Needs changes does not", async () => {
    const { app } = await openSet();
    await decide(app, 1, "Needs changes");
    assert.deepEqual(answerFilesOf(app), []);
    await decide(app, 1, "Approve");
    assert.deepEqual(partialOf(app, 1).files.map((f) => f.verdict), ["approved"]);
  });
  await t.test("a note on the row", async () => {
    const { app } = await openSet();
    typeInto(rowNoteIn(cardFor(app, "1"), 1), "fix this");
    await decide(app, 1, "Needs changes");
    assert.deepEqual(partialOf(app, 1).files.map((f) => [f.verdict, f.note]), [["changes", "fix this"]]);
  });
  await t.test("a note on another row does not satisfy the row", async () => {
    const { app } = await openSet();
    typeInto(rowNoteIn(cardFor(app, "1"), 2), "about the detail");
    await decide(app, 1, "Needs changes");
    assert.deepEqual(answerFilesOf(app), []);
  });
  await t.test("a note cleared again switches the row off", async () => {
    const { app } = await openSet();
    typeInto(rowNoteIn(cardFor(app, "1"), 1), "fix this");
    typeInto(rowNoteIn(cardFor(app, "1"), 1), "");
    await decide(app, 1, "Needs changes");
    assert.deepEqual(answerFilesOf(app), []);
  });
  await t.test("a whitespace-only note does not count", async () => {
    const { app } = await openSet();
    typeInto(rowNoteIn(cardFor(app, "1"), 1), "  ");
    await decide(app, 1, "Needs changes");
    assert.deepEqual(answerFilesOf(app), []);
  });
  await t.test("an edit to the row's file satisfies it; an edit to another listed file does not", async () => {
    const { app } = await openSet();
    typedIn(app, "spec.md");
    await sleep();
    await decide(app, 1, "Needs changes");
    assert.deepEqual(answerFilesOf(app), []);
    typedIn(app, "plan.md");
    await sleep();
    await decide(app, 1, "Needs changes");
    const v = partialOf(app, 1);
    assert.equal(v.files[0].verdict, "changes");
    assert.deepEqual(v.edited, ["plan.md"], "only the answered document's edit travels with it");
  });
});
// Adversarial where: a row's click writes the verdict of another row, the
// top-level verdict is taken from another row, a row sent as changes is
// recorded approved, the answer waits for the other rows, or a row with no note
// gains a note key.
test("each row's click sends that document's own verdict at once and the others stay open", async () => {
  const { app } = await openSet();
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
  await decide(app, 1, "Needs changes");
  assert.deepEqual(answerFilesOf(app), ["tmp/review/1.verdict.1.json"], "only row 2 has an answer");
  const one = partialOf(app, 1);
  assert.equal(one.verdict, "changes");
  assert.deepEqual(one.files.map((f) => [f.file, f.verdict, f.index]), [["plan.md", "changes", 1]]);
  assert.deepEqual(chosenIn(app, 1), ["Needs changes"]);
  assert.deepEqual([0, 2, 3].map((i) => chosenIn(app, i)), [[], [], []]);
  await decide(app, 0, "Approve");
  const zero = partialOf(app, 0);
  assert.equal(zero.verdict, "approved");
  assert.deepEqual(zero.files.map((f) => [f.file, f.verdict, f.index, f.note]), [["spec.md", "approved", 0, undefined]]);
  assert.equal(app.store.has("tmp/review/1.verdict.json"), false);
  await decide(app, 2, "Approve");
  await decide(app, 3, "Approve");
  assert.deepEqual(answerFilesOf(app), [0, 1, 2, 3].map((n) => `tmp/review/1.verdict.${n}.json`));
  assert.deepEqual(cardIds(app), [], "the card leaves once every document is answered");
});
// Adversarial where: Approve all marks only the rows still undecided (a
// changes row stays changes), waits for every decision, sends without a
// verdict per file, or leaves the card standing.
test("Approve all approves every file at once, over earlier choices, and sends", async () => {
  const { app } = await openSet();
  await decide(app, 1, "Needs changes");
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  const v = answered(app);
  assert.equal(v.verdict, "approved");
  assert.deepEqual(v.files.map((f) => f.file), SET);
  assert.deepEqual(sentVerdicts(app), ["approved", "approved", "approved", "approved"]);
  assert.deepEqual(cardIds(app), []);
});

// Adversarial where: the sent state lives only in the card or the plugin
// instance, so a reload or a reopened panel shows a sent row as open and lets
// it be sent twice.
test("a reload and a reopened panel keep the sent rows settled and the others open", async (t) => {
  const settled = (app) => [0, 1, 2, 3].map((i) => chosenIn(app, i));
  await t.test("plugin reload", async () => {
    const { app, plugin } = await openSet();
    typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
    await decide(app, 0, "Approve");
    await decide(app, 1, "Needs changes");
    await plugin.saveCarried();
    const next = new CompassReview(app);
    await next.onload();
    await app.workspace.ready();
    await sleep();
    assert.deepEqual(settled(app), [["Approve"], ["Needs changes"], [], []]);
    assert.equal(rowButton(app, 0, "Approve").disabled, true);
    assert.equal(rowButton(app, 2, "Approve").disabled, false);
  });
  await t.test("panel closed and opened again", async () => {
    const { app, plugin } = await openSet();
    await decide(app, 0, "Approve");
    await closePanel(app);
    await plugin.openPanel();
    await sleep();
    assert.deepEqual(settled(app), [["Approve"], [], [], []]);
    assert.equal(rowButton(app, 0, "Approve").disabled, true);
  });
  await t.test("a plugin started on a part-answered request reads the answered rows from disk", async () => {
    const answer = (files) => JSON.stringify({ id: "1", file: files[0].file, verdict: "changes", notes: "", comments: [], edited: [], at: "t", files });
    const { app, plugin } = await openSet({}, { "tmp/review/1.verdict.1.json": answer([{ file: "plan.md", read: true, verdict: "changes", index: 1, note: "x" }]) });
    await plugin.scanPending();
    await sleep();
    assert.deepEqual(settled(app), [[], ["Needs changes"], [], []]);
    assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), true, "the verdict the row stands at is not sent again");
    assert.equal(rowButton(app, 1, "Approve").disabled, false, "the other verdict stays open while rows are open");
  });
  await t.test("a request whose documents are all answered by part answers is not shown", async () => {
    const answer = (files) => JSON.stringify({ id: "1", file: files[0].file, verdict: "approved", notes: "", comments: [], edited: [], at: "t", files });
    const { app, plugin } = await loaded({
      ...Object.fromEntries(SET.map((f) => [f, "x"])),
      "tmp/review/1.request.json": req("1", SET[0], { files: filesOf() }),
      "tmp/review/1.verdict.0.json": answer([{ file: "spec.md", read: true, verdict: "approved", index: 0 }, { file: "plan.md", read: true, verdict: "approved", index: 1 }]),
      "tmp/review/1.verdict.2.json": answer([{ file: "detail.md", read: true, verdict: "approved", index: 2 }, { file: "study.md", read: true, verdict: "approved", index: 3 }]),
    });
    await plugin.scanPending();
    await sleep();
    assert.deepEqual(cardIds(app), []);
  });
});
// ---- post-build probes: branches the per-file verdict implementation introduced ----

const chosenIn = (app, i, id = "1") =>
  ["Approve", "Needs changes"].filter((n) => rowButton(app, i, n, id).cls.split(" ").includes("is-chosen"));

// A click as the panel delivers it: the button's handler first, then the row's
// unless the button stopped the event.
async function bubblingClick(el) {
  let stopped = false;
  const event = { target: el, preventDefault() {}, stopPropagation() { stopped = true; } };
  for (let n = el; n && !stopped; n = n.parent) {
    for (const fn of [n.onclick, ...(n.handlers.click || [])].filter(Boolean)) await fn.call(n, event);
  }
  await sleep();
}

// Adversarial where: a click on a row's Approve or Needs changes reaches the
// row's own click handler, so choosing a verdict also opens the file, marks it
// read and moves the walk.
test("choosing a verdict on a row neither opens the file, marks it read nor moves the walk", async () => {
  const { app } = await openSet();
  for (const [i, name] of ["Approve", "Needs changes", "Approve", "Approve"].entries()) await bubblingClick(rowButton(app, i, name));
  assert.deepEqual(marks(app), ["read", "unread", "unread", "unread"]);
  assert.equal(positionOf(cardFor(app, "1")), "File 1 of 4");
  assert.equal(app.active.path, "spec.md");
});

// Adversarial where: a renamed listed file loses its sent state (the state moves
// but the verdict stays under the old path), or a later answer names the old path.
test("a renamed listed file keeps its sent state under the new path", async () => {
  const { app } = await openSet();
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
  await decide(app, 1, "Needs changes");
  app.store.set("plan2.md", app.store.get("plan.md"));
  app.store.delete("plan.md");
  app.listeners.rename({ path: "plan2.md" }, "plan.md");
  assert.deepEqual(chosenIn(app, 1), ["Needs changes"]);
  assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), true, "the renamed row stays sent as changes");
  assert.equal(sentMarkOf(app, 1), "sent: needs changes");
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  assert.deepEqual(partialOf(app, 0).files.map((f) => [f.file, f.index]), [["spec.md", 0], ["detail.md", 2], ["study.md", 3]]);
  assert.equal(partialOf(app, 1).files[0].file, "plan.md");
});
// Adversarial where: a request rewritten with fewer files keeps counting the
// removed file toward Approve all, loses the sent state or notes of the files
// that remain, or keeps the several-file buttons on a one-file card.
test("the same request id rewritten keeps the remaining rows' sent state and notes and follows the file count", async () => {
  const { app, plugin } = await openSet();
  await decide(app, 0, "Approve");
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
  const rewrite = async (names) => {
    app.store.set("tmp/review/1.request.json", req("1", names[0], { files: filesOf(names, WHY), project: "orchard", session: SESSION_A }));
    await plugin.handler({ request: "tmp/review/1.request.json" });
    await sleep();
  };
  await rewrite(SET.slice(0, 3));
  assert.deepEqual([0, 1, 2].map((i) => chosenIn(app, i)), [["Approve"], [], []]);
  assert.equal(rowNoteIn(cardFor(app, "1"), 1).value, "reorder");
  await rewrite([...SET.slice(0, 3), "elsewhere.md"]);
  assert.equal(rowButton(app, 3, "Approve").disabled, false, "a file listed again is open");
  await rewrite(["spec.md"]);
  const card = cardFor(app, "1");
  assert.ok(button(card, "Approve") && button(card, "Needs changes"));
  assert.equal(button(card, "Approve all"), undefined);
  assert.equal(rowNoteIn(card), undefined, "a one-file card has its card-wide note field only");
  await click(button(card, "Approve"));
  await sleep();
  const v = answered(app);
  assert.equal(v.verdict, "approved");
  assert.equal(v.files, undefined);
});
// Adversarial where: a newer request listing an unsent file of the older
// several-file review drops the typed note on the shared files, hands its new
// file a note it never had, or replaces a review whose shared file was already
// sent.
test("a newer request carries the notes of the unsent files it shares, and a file already sent does not replace the review", async () => {
  const { app, plugin } = await openSet({}, SECOND);
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
  await decide(app, 0, "Approve");
  app.store.set("tmp/review/3.request.json", req("3", "plan.md", { files: filesOf(["plan.md", "detail.md", "dock-a.md"], WHY), project: "orchard", session: SESSION_A }));
  await plugin.handler({ request: "tmp/review/3.request.json" });
  await sleep();
  assert.deepEqual(cardIds(app).filter((id) => id !== "2"), ["3"], "the older review shares unsent files");
  assert.equal(rowNoteIn(cardFor(app, "3"), 0).value, "reorder");
  assert.equal(rowNoteIn(cardFor(app, "3"), 2).value, "");
  assert.deepEqual([0, 1, 2].map((i) => chosenIn(app, i, "3")), [[], [], []]);
  await decide(app, 0, "Needs changes", "3");
  assert.deepEqual(partialOf(app, 0, "3").files.map((f) => [f.file, f.verdict, f.note]), [["plan.md", "changes", "reorder"]]);
});

// Adversarial where: a request listing only a document the older review has
// already answered replaces that older review, dropping the documents still
// open in it.
test("a newer request that lists only an answered document leaves the older review in place", async () => {
  const { app, plugin } = await openSet({}, SECOND);
  await decide(app, 0, "Approve");
  app.store.set("tmp/review/3.request.json", req("3", "spec.md", { files: filesOf(["spec.md", "dock-a.md"], WHY), project: "orchard", session: SESSION_A }));
  await plugin.handler({ request: "tmp/review/3.request.json" });
  await sleep();
  assert.deepEqual(cardIds(app).sort(), ["1", "3"]);
  assert.deepEqual(chosenIn(app, 0, "3"), [], "the new request starts with its documents open");
  assert.deepEqual(chosenIn(app, 0, "1"), ["Approve"]);
});
// Adversarial where: a row's send or Approve all leaves a listed editor's text
// unsaved or saves an unlisted editor.
test("a row's send and Approve all save the dirty listed editors and no others", async (t) => {
  const savedBy = async (app) => {
    const unlisted = app.workspace.getLeaf();
    await unlisted.openFile(mdFile("elsewhere.md"));
    await sleep();
    const counts = (p) => app.leaves.filter((l) => l.view.file && l.view.file.path === p).map((l) => l.view.saved);
    return { counts, unlisted };
  };
  await t.test("Approve all", async () => {
    const { app } = await openSet();
    await goToRow(app, 1);
    typedIn(app, "plan.md");
    const { counts } = await savedBy(app);
    await click(cardBtn(app, "1", "Approve all"));
    await sleep();
    assert.deepEqual(counts("plan.md"), [1]);
    assert.deepEqual(counts("elsewhere.md"), [0]);
    const v = answered(app);
    assert.equal(v.verdict, "approved");
    assert.deepEqual(v.edited, ["plan.md"]);
  });
  await t.test("Needs changes with the edit as the row's only feedback", async () => {
    const { app } = await openSet();
    await goToRow(app, 1);
    typedIn(app, "plan.md");
    await sleep();
    const { counts } = await savedBy(app);
    await decide(app, 1, "Needs changes");
    assert.deepEqual(counts("plan.md"), [1]);
    assert.equal(partialOf(app, 1).files[0].verdict, "changes");
  });
});
// Adversarial where: a sent row's verdict is sent again unchanged, Approve all
// overwrites a sent row's answer, or a click on the other verdict rewrites the
// earlier answer instead of adding a revision.
test("a sent row cannot be sent again at the verdict it stands at, by its buttons or by Approve all", async () => {
  const { app } = await openSet();
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
  await decide(app, 1, "Needs changes");
  const sent = app.store.get("tmp/review/1.verdict.1.json");
  assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), true);
  await click(rowButton(app, 1, "Needs changes"));
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  assert.equal(app.store.get("tmp/review/1.verdict.1.json"), sent);
  assert.deepEqual(answerFilesOf(app), ["tmp/review/1.verdict.0.json", "tmp/review/1.verdict.1.json"]);
  assert.deepEqual(revisionFilesOf(app), []);
});
// Adversarial where: stepping with the arrow keys clears or moves a sent row's
// state, or lights both buttons of a row.
test("the arrow keys keep every sent row's state and each row shows at most one chosen button", async () => {
  const { app } = await openSet();
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "x");
  await decide(app, 0, "Approve");
  await decide(app, 1, "Needs changes");
  const card = () => cardFor(app, "1");
  await press(card(), "ArrowRight");
  await press(card(), "ArrowRight");
  await press(card(), "ArrowLeft");
  assert.deepEqual([0, 1, 2, 3].map((i) => chosenIn(app, i)), [["Approve"], ["Needs changes"], [], []]);
});
// Adversarial where: a row counts a changed decision on another file as its own
// feedback, or ignores the decision changed on its own file, so Needs changes
// enables for the wrong row (or never enables when the human answered only on
// the decision card).
test("a decision changed on a spec is feedback for that file's row alone, and its line reaches that file's note", async () => {
  const other = "other.md";
  const files = [{ file: SP, why: null }, { file: other, why: null }];
  const { app, plugin } = await loaded({ [SP]: CALLOUT, [other]: "x", [REQ1]: req("1", SP, { files }) });
  await plugin.handler({ request: REQ1 });
  await openDoc(app, SP);
  await plugin.openViewPanel();
  await settle();
  assert.equal(waitsForNote(rowButton(app, 0, "Needs changes")), true);
  await changeDecision(app, "D-01", "reword it");
  assert.equal(waitsForNote(rowButton(app, 0, "Needs changes")), false, "the first row's decision change is its feedback");
  assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), true, "the second row has no feedback of its own");
  await decide(app, 1, "Needs changes");
  assert.deepEqual(answerFilesOf(app), [], "the second row sends nothing");
  await decide(app, 0, "Needs changes");
  await decide(app, 1, "Approve");
  await sleep();
  const first = partialOf(app, 0);
  assert.deepEqual(first.files.map((f) => [f.file, f.verdict]), [[SP, "changes"]]);
  assert.equal(first.files[0].note, "D-01: reword it");
  assert.equal(partialOf(app, 1).files[0].note, undefined);
});

// ---- a sent row's verdict can be changed while the review is open ----

// Adversarial where: a sent row locks its buttons, a click on the other verdict
// rewrites or removes the earlier answer, the revision lacks its index or
// number, or the sent mark keeps showing the first verdict.
test("approve then needs changes on a sent row writes revision 1 beside the untouched answer", async () => {
  const { app } = await openSet();
  await decide(app, 1, "Approve");
  const first = app.store.get("tmp/review/1.verdict.1.json");
  assert.equal(sentMarkOf(app, 1), "sent: approved");
  assert.equal(rowButton(app, 1, "Approve").disabled, true, "the verdict it stands at is not offered again");
  assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), true, "Needs changes still needs a note or an edit");
  assert.equal(rowNoteIn(cardFor(app, "1"), 1).readOnly, false, "the sent row's note can be written");
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "the order is wrong after all");
  assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), false);
  await decide(app, 1, "Needs changes");
  assert.equal(app.store.get("tmp/review/1.verdict.1.json"), first, "the first answer is never rewritten");
  assert.deepEqual(revisionFilesOf(app), ["tmp/review/1.revision.1.1.json"]);
  const r = revisionOf(app, 1, 1);
  assert.equal(r.id, "1");
  assert.equal(r.revision, 1);
  assert.equal(r.verdict, "changes");
  assert.deepEqual(r.files, [{ file: "plan.md", read: false, verdict: "changes", index: 1, note: "the order is wrong after all" }]);
  assert.equal(sentMarkOf(app, 1), "sent: needs changes");
  assert.deepEqual(chosenIn(app, 1), ["Needs changes"]);
  assert.equal(rowButton(app, 1, "Approve").disabled, false, "and back again stays possible");
  assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), true);
});

// Adversarial where: the second change overwrites revision 1, numbers restart,
// or the reversal to approved carries the old verdict.
test("changes then approve then changes counts revisions 1 and 2 and keeps every file", async () => {
  const { app } = await openSet();
  typeInto(rowNoteIn(cardFor(app, "1"), 2), "missing a step");
  await decide(app, 2, "Needs changes");
  await decide(app, 2, "Approve");
  assert.equal(revisionOf(app, 2, 1).verdict, "approved");
  assert.equal(sentMarkOf(app, 2), "sent: approved");
  await decide(app, 2, "Needs changes");
  assert.deepEqual(revisionFilesOf(app), ["tmp/review/1.revision.2.1.json", "tmp/review/1.revision.2.2.json"]);
  assert.equal(revisionOf(app, 2, 2).verdict, "changes");
  assert.equal(revisionOf(app, 2, 2).revision, 2);
  assert.equal(partialOf(app, 2).files[0].verdict, "changes", "the answer stays as first sent");
});

// Adversarial where: a revision number already on disk (another window, a
// half-written file) is overwritten.
test("a revision never overwrites a revision file already on disk", async () => {
  const { app } = await openSet();
  await decide(app, 0, "Approve");
  app.store.set("tmp/review/1.revision.0.1.json", '{"id": "');
  typeInto(rowNoteIn(cardFor(app, "1"), 0), "no");
  await decide(app, 0, "Needs changes");
  assert.equal(app.store.get("tmp/review/1.revision.0.1.json"), '{"id": "');
  assert.equal(revisionOf(app, 0, 2).verdict, "changes");
});

// Adversarial where: a revision is written after the review closed, because
// another surface answered the last rows, or after it was withdrawn.
test("no revision is written once the review is answered elsewhere or withdrawn", async (t) => {
  await t.test("answered by another surface", async () => {
    const { app, plugin } = await openSet();
    await decide(app, 0, "Approve");
    const rest = [1, 2, 3].map((index) => ({ file: SET[index], read: true, verdict: "approved", index }));
    app.store.set("tmp/review/1.verdict.1.json", JSON.stringify({ id: "1", file: SET[1], verdict: "approved", notes: "", comments: [], edited: [], files: rest, at: "t" }));
    typeInto(rowNoteIn(cardFor(app, "1"), 0), "no");
    await decide(app, 0, "Needs changes");
    assert.deepEqual(revisionFilesOf(app), []);
    assert.equal(plugin.pending.has("1"), false, "the closed review leaves the panel");
    assert.ok(notices.some((n) => /already answered/.test(String(n))));
  });
  await t.test("withdrawn", async () => {
    const { app, plugin } = await openSet();
    await decide(app, 0, "Approve");
    app.store.delete("tmp/review/1.request.json");
    typeInto(rowNoteIn(cardFor(app, "1"), 0), "no");
    await decide(app, 0, "Needs changes");
    assert.deepEqual(revisionFilesOf(app), []);
    assert.equal(plugin.pending.has("1"), false);
  });
});

// Adversarial where: the last row's answer leaves the card in place with
// changeable rows, so a revision lands after the review closed.
test("answering the last open row closes the review and the card leaves", async () => {
  const { app, plugin } = await openSet();
  await decide(app, 0, "Approve");
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  assert.equal(plugin.pending.has("1"), false);
  assert.deepEqual(cardIds(app), []);
  assert.deepEqual(revisionFilesOf(app), []);
});

// Adversarial where: a reload shows a revised row at its first verdict, takes
// a revision of an unanswered row as an answer, or loses the revised note.
test("a reload restores each row at its latest revision and ignores revisions of unanswered rows", async () => {
  const body = (files, extra = {}) => JSON.stringify({ id: "1", file: files[0].file, verdict: files[0].verdict, notes: "", comments: [], edited: [], at: "t", files, ...extra });
  const { app, plugin } = await openSet({}, {
    "tmp/review/1.verdict.1.json": body([{ file: "plan.md", read: true, verdict: "approved", index: 1 }]),
    "tmp/review/1.revision.1.1.json": body([{ file: "plan.md", read: true, verdict: "changes", index: 1, note: "first" }], { revision: 1 }),
    "tmp/review/1.revision.1.2.json": body([{ file: "plan.md", read: true, verdict: "changes", index: 1, note: "second" }], { revision: 2 }),
    "tmp/review/1.revision.3.1.json": body([{ file: "study.md", read: true, verdict: "approved", index: 3 }], { revision: 1 }),
  });
  await plugin.scanPending();
  await sleep();
  assert.equal(sentMarkOf(app, 1), "sent: needs changes");
  assert.equal(rowNoteIn(cardFor(app, "1"), 1).value, "second");
  assert.equal(sentMarkOf(app, 3), "", "a revision with no answer settles nothing");
  assert.equal(rowButton(app, 3, "Approve").disabled, false);
  await decide(app, 1, "Approve");
  assert.equal(revisionOf(app, 1, 3).verdict, "approved", "the next number follows the highest on disk");
});

// Adversarial where: a row whose file a newer open review lists can still be
// revised here, so two reviews answer the same document.
test("a sent row whose file a newer open review lists takes no revision", async () => {
  const { app, plugin } = await openSet();
  await decide(app, 1, "Approve");
  app.store.set("tmp/review/2.request.json", req("2", "plan.md"));
  await plugin.handler({ request: "tmp/review/2.request.json" });
  assert.ok(plugin.pending.has("1"), "the older review stays for its open rows");
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "no");
  assert.equal(waitsForNote(rowButton(app, 1, "Needs changes")), true);
  assert.equal(rowNoteIn(cardFor(app, "1"), 1).readOnly, true);
  await plugin.sendRows(plugin.pending.get("1"), [1], "changes");
  assert.deepEqual(revisionFilesOf(app), []);
});

// Adversarial where: Approve all or a several-row send revises a sent row.
test("Approve all and a several-row send never revise a sent row", async () => {
  const { app, plugin } = await openSet();
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "x");
  await decide(app, 1, "Needs changes");
  const entry = plugin.pending.get("1");
  await plugin.sendRows(entry, [1, 2], "approved");
  assert.deepEqual(revisionFilesOf(app), []);
  assert.deepEqual(partialOf(app, 2).files.map((f) => f.index), [2]);
});

// ---- a revisable review stays as an answered card until it closes ----

const ONE = (extra = {}) => ({ "specs/a.md": "x", "elsewhere.md": "e", "tmp/review/1.request.json": req("1", "specs/a.md", { revisable: true, ...extra }) });
async function openOne(extra = {}) {
  const r = await loaded(ONE(extra));
  await r.plugin.handler({ request: "tmp/review/1.request.json" });
  return r;
}
const isAnsweredCard = (app, id = "1") => cardFor(app, id).cls.split(" ").includes("is-answered");
const hoursAgo = (h) => new Date(Date.now() - h * 3600 * 1000).toISOString();

// Adversarial where: a one-document revisable review leaves on its answer, its
// Approve is offered again, Needs changes skips its note gate, or the change
// rewrites the verdict instead of adding revision 0.1.
test("a one-document revisable review stays answered and its verdict changes by revision", async () => {
  const { app, plugin } = await openOne();
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  const first = app.store.get("tmp/review/1.verdict.json");
  assert.equal(JSON.parse(first).verdict, "approved");
  assert.ok(plugin.pending.has("1"), "the answered review stays");
  assert.ok(isAnsweredCard(app), "the card is the compact answered card");
  assert.equal(sentMarkOf(app, 0), "sent: approved");
  assert.equal(win.minimized, 1, "no review waits on an answer, so Obsidian steps aside");
  assert.equal(cardBtn(app, "1", "Approve").disabled, true);
  assert.equal(waitsForNote(cardBtn(app, "1", "Needs changes")), true, "Needs changes still needs a note");
  typeInto(notesIn(cardFor(app, "1")), "the scope is too wide");
  assert.equal(waitsForNote(cardBtn(app, "1", "Needs changes")), false);
  await click(cardBtn(app, "1", "Needs changes"));
  await sleep();
  assert.equal(app.store.get("tmp/review/1.verdict.json"), first, "the answer is never rewritten");
  assert.deepEqual(revisionFilesOf(app), ["tmp/review/1.revision.0.1.json"]);
  const r = revisionOf(app, 0, 1);
  assert.equal(r.verdict, "changes");
  assert.equal(r.notes, "the scope is too wide");
  assert.equal(r.files[0].index, 0);
  assert.equal(sentMarkOf(app, 0), "sent: needs changes");
  assert.equal(cardBtn(app, "1", "Approve").disabled, false);
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  assert.equal(revisionOf(app, 0, 2).verdict, "approved");
});

// Adversarial where: the last row's answer closes a revisable review, so the
// document answered last can never be changed.
test("the last document answered in a revisable review can be revised", async () => {
  const { app, plugin } = await openSet({ revisable: true });
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  assert.ok(plugin.pending.has("1"));
  assert.ok(isAnsweredCard(app));
  assert.deepEqual([0, 1, 2, 3].map((i) => sentMarkOf(app, i)), Array(4).fill("sent: approved"));
  typeInto(rowNoteIn(cardFor(app, "1"), 3), "the evidence is thin");
  await decide(app, 3, "Needs changes");
  assert.deepEqual(revisionFilesOf(app), ["tmp/review/1.revision.3.1.json"]);
  assert.equal(revisionOf(app, 3, 1).files[0].note, "the evidence is thin");
});

// Adversarial where: an old request without the flag stays as an answered
// card, so every review answered before the flag existed comes back.
test("a request without revisable leaves on its answer and old answered ones stay closed", async () => {
  const { app, plugin } = await loaded({ "specs/a.md": "x", "tmp/review/1.request.json": req("1", "specs/a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  assert.equal(plugin.pending.has("1"), false);
  const old = await loaded({
    "specs/a.md": "x",
    "tmp/review/5.request.json": req("5", "specs/a.md"),
    "tmp/review/5.verdict.json": JSON.stringify({ id: "5", file: "specs/a.md", verdict: "approved", notes: "", at: hoursAgo(1) }),
  });
  await old.plugin.scanPending();
  assert.deepEqual(cardIds(old.app), []);
});

// Adversarial where: a revisable review never closes on its own, or closes
// before 24 hours after its newest answer or revision.
test("a revisable review closes 24 hours after its newest answer or revision", async (t) => {
  const answer = (at) => JSON.stringify({ id: "1", file: "specs/a.md", verdict: "approved", notes: "", at });
  const revision = (at) => JSON.stringify({ id: "1", file: "specs/a.md", verdict: "changes", notes: "n", at, revision: 1,
    files: [{ file: "specs/a.md", read: true, verdict: "changes", index: 0, note: "n" }] });
  await t.test("found at start-up 25 hours on, its answer taken: not shown", async () => {
    const { app, plugin } = await loaded({ ...ONE(), "tmp/review/1.verdict.json": answer(hoursAgo(25)), "tmp/review/1.verdict.taken": "" });
    await plugin.scanPending();
    assert.deepEqual(cardIds(app), []);
  });
  await t.test("25 hours on with an answer nobody took: still shown", async () => {
    const { app, plugin } = await loaded({ ...ONE(), "tmp/review/1.verdict.json": answer(hoursAgo(25)) });
    await plugin.scanPending();
    await plugin.openPanel();
    await sleep();
    assert.deepEqual(cardIds(app), ["1"]);
  });
  await t.test("23 hours on: shown answered, at its revised verdict", async () => {
    const { app, plugin } = await loaded({ ...ONE(), "tmp/review/1.verdict.json": answer(hoursAgo(30)), "tmp/review/1.revision.0.1.json": revision(hoursAgo(23)) });
    await plugin.scanPending();
    await plugin.openPanel();
    await sleep();
    assert.deepEqual(cardIds(app), ["1"], "the newest revision restarts the 24 hours");
    assert.equal(sentMarkOf(app, 0), "sent: needs changes");
  });
  await t.test("a held card is dropped by the recheck once the time is up", async () => {
    const { app, plugin } = await openOne();
    await click(cardBtn(app, "1", "Approve"));
    await sleep();
    const v = JSON.parse(app.store.get("tmp/review/1.verdict.json"));
    app.store.set("tmp/review/1.verdict.json", JSON.stringify({ ...v, at: hoursAgo(24.01) }));
    app.store.set("tmp/review/1.verdict.taken", "");
    await plugin.recheck();
    assert.equal(plugin.pending.has("1"), false);
  });
});

// Adversarial where: the close marker is ignored, so a closed review keeps
// taking revisions, or closing removes an answer.
test("an <id>.closed marker closes a revisable review and no revision follows", async () => {
  const { app, plugin } = await openOne();
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  const entry = plugin.pending.get("1");
  app.store.set("tmp/review/1.closed", "");
  typeInto(notesIn(cardFor(app, "1")), "too late");
  await plugin.verdict(entry, "changes");
  assert.deepEqual(revisionFilesOf(app), []);
  assert.equal(plugin.pending.has("1"), false);
  assert.ok(app.store.has("tmp/review/1.verdict.json"), "the answer stays");
  assert.ok(notices.some((n) => /closed/.test(String(n))));
});

// Adversarial where: a newer request for the same file leaves the older
// answered review open, so the document can be answered in two places.
test("a newer request listing the same file closes the older answered revisable review", async (t) => {
  await t.test("while both are held", async () => {
    const { app, plugin } = await openOne();
    await click(cardBtn(app, "1", "Approve"));
    await sleep();
    app.store.set("tmp/review/2.request.json", req("2", "specs/a.md", { revisable: true }));
    await plugin.handler({ request: "tmp/review/2.request.json" });
    assert.equal(plugin.pending.has("1"), false);
    assert.ok(plugin.pending.has("2"));
  });
  await t.test("found on disk", async () => {
    const files = {
      "specs/a.md": "x",
      "tmp/review/20261126T100000-aaaaaa.request.json": req("20261126T100000-aaaaaa", "specs/a.md", { revisable: true }),
      "tmp/review/20261126T100000-aaaaaa.verdict.json": JSON.stringify({ id: "20261126T100000-aaaaaa", file: "specs/a.md", verdict: "approved", notes: "", at: hoursAgo(1) }),
      "tmp/review/20261126T110000-bbbbbb.request.json": req("20261126T110000-bbbbbb", "specs/a.md", { revisable: true }),
    };
    const { app, plugin } = await loaded(files);
    await plugin.scanPending();
    await plugin.openPanel();
    await sleep();
    assert.deepEqual(cardIds(app), ["20261126T110000-bbbbbb"]);
  });
  await t.test("an earlier request does not close a later one", async () => {
    const files = {
      "specs/a.md": "x",
      "tmp/review/20261126T110000-bbbbbb.request.json": req("20261126T110000-bbbbbb", "specs/a.md", { revisable: true }),
      "tmp/review/20261126T110000-bbbbbb.verdict.json": JSON.stringify({ id: "20261126T110000-bbbbbb", file: "specs/a.md", verdict: "approved", notes: "", at: hoursAgo(1) }),
      "tmp/review/20261126T100000-aaaaaa.request.json": req("20261126T100000-aaaaaa", "specs/a.md", { revisable: true }),
      "tmp/review/20261126T100000-aaaaaa.verdict.json": JSON.stringify({ id: "20261126T100000-aaaaaa", file: "specs/a.md", verdict: "approved", notes: "", at: hoursAgo(1) }),
    };
    const { app, plugin } = await loaded(files);
    await plugin.scanPending();
    await plugin.openPanel();
    await sleep();
    assert.deepEqual(cardIds(app), ["20261126T110000-bbbbbb"]);
  });
});

// Adversarial where: a newer review of one document closes a review whose other
// documents still wait on work.
test("a newer request listing one of two documents leaves the older answered review", async (t) => {
  const older = "20261126T100000-aaaaaa";
  const newer = "20261126T110000-bbbbbb";
  const listing = (...files) => files.map((file) => ({ file }));
  const files = () => ({
    "specs/a.md": "x",
    "specs/b.md": "y",
    [`tmp/review/${older}.request.json`]: req(older, "specs/a.md", { revisable: true, files: listing("specs/a.md", "specs/b.md") }),
    [`tmp/review/${older}.verdict.json`]: JSON.stringify({ id: older, file: "specs/a.md", verdict: "changes", notes: "n", at: hoursAgo(1) }),
    [`tmp/review/${newer}.request.json`]: req(newer, "specs/a.md", { revisable: true }),
  });
  await t.test("found on disk, both are shown", async () => {
    const { app, plugin } = await loaded(files());
    await plugin.scanPending();
    await plugin.openPanel();
    await sleep();
    assert.deepEqual(cardIds(app).sort(), [older, newer]);
  });
  await t.test("once the newer reviews hold both documents, the older leaves", async () => {
    const { app, plugin } = await loaded({ ...files(), "tmp/review/20261126T120000-cccccc.request.json": req("20261126T120000-cccccc", "specs/b.md", { revisable: true }) });
    await plugin.scanPending();
    await plugin.openPanel();
    await sleep();
    assert.equal(cardIds(app).includes(older), false);
  });
});

// ---- a reload happens once per version on disk ----

// Adversarial where: Obsidian enables the plugin with the manifest it read at
// start-up, so the instance a reload loads still reports the old version; that
// instance, knowing nothing of the reload, reloads again on every recheck and
// the panel is torn down every few seconds.
test("an instance loaded with Obsidian's stale manifest does not reload again for the version on disk", async () => {
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"), {
    "a.md": "x", "tmp/review/71.request.json": req("71", "a.md"),
  });
  delete app.plugins.loadManifests;
  await plugin.handler({ request: "tmp/review/71.request.json" });
  await plugin.recheck();
  await sleep();
  const reload = [["disable", PLUGIN_ID], ["enable", PLUGIN_ID]];
  assert.deepEqual(app.plugins.calls, reload);
  const next = app.plugins.instance;
  assert.notEqual(next, plugin);
  assert.equal(next.manifest.version, "3.2.1", "the new instance reports the version Obsidian read at start-up");
  for (let k = 0; k < 4; k++) { await next.recheck(); await sleep(); }
  assert.deepEqual(app.plugins.calls, reload, "the new instance does not reload for 3.3.0 again");
  assert.ok(next.pending.has("71"), "the review is still on the panel");
  app.store.set(MANIFEST_PATH, manifestJson("3.4.0"));
  await next.recheck();
  await sleep();
  assert.deepEqual(app.plugins.calls, [...reload, ...reload], "a later version on disk still reloads once");
  const third = app.plugins.instance;
  for (let k = 0; k < 3; k++) { await third.recheck(); await sleep(); }
  assert.deepEqual(app.plugins.calls, [...reload, ...reload]);
});

// Adversarial where: the manifests are not read again before enabling, so the
// new instance reports the old version, or a failure to read them stops the
// reload and leaves the plugin disabled.
test("a reload reads the manifests again so the new instance reports the version on disk", async () => {
  const { app, plugin } = await loadedAs("3.2.1", manifestJson("3.3.0"));
  await plugin.recheck();
  await sleep();
  assert.deepEqual(app.plugins.calls, RELOAD);
  assert.equal(app.plugins.instance.manifest.version, "3.3.0");

  const failing = await loadedAs("3.2.1", manifestJson("3.3.0"));
  failing.app.plugins.loadManifests = async () => { failing.app.plugins.calls.push(["loadManifests"]); throw new Error("cannot list"); };
  const logged = await withConsoleCaptured(async () => { await failing.plugin.recheck(); await sleep(); });
  assert.deepEqual(failing.app.plugins.calls, RELOAD, "the plugin is enabled again after a failed manifest read");
  assert.ok(logged.some((l) => l[0] === "error"), "the failed manifest read is logged");
  const next = failing.app.plugins.instance;
  for (let k = 0; k < 3; k++) { await next.recheck(); await sleep(); }
  assert.deepEqual(failing.app.plugins.calls, RELOAD, "and it does not loop");
});

// ---- a note being typed keeps its focus, text and caret ----

// Puts focus in a text field with the caret or selection at start..end.
function focusAt(el, start, end = start) {
  el.focus();
  el.setSelectionRange(start, end);
}
function assertTyping(el, value, start, end, what) {
  assert.equal(document.activeElement, el, `${what}: the field keeps focus`);
  assert.equal(el.value, value, `${what}: the typed text stays`);
  assert.equal(el.selectionStart, start, `${what}: the caret start stays`);
  assert.equal(el.selectionEnd, end, `${what}: the caret end stays`);
}

// Adversarial where: the periodic recheck, a workspace event, a save of the
// reviewed file by the editor, a typed edit in it, or the title in its
// properties resolving redraws the card, so the field the human types in is
// replaced and the caret is gone.
test("a note being typed on a one-file card keeps focus, text and caret across rechecks, saves and a title change", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const field = notesIn(cardFor(app, "1"));
  typeInto(field, "half a senten");
  focusAt(field, 5, 9);
  for (let k = 0; k < 3; k++) await plugin.recheck();
  assertTyping(field, "half a senten", 5, 9, "rechecks");
  app.store.set("a.md", "---\ntitle: The real title\n---\nx");
  await app.listeners.modify(mdFile("a.md"));
  typedIn(app, "a.md");
  app.wsListeners["layout-change"]();
  await plugin.recheck();
  assertTyping(field, "half a senten", 5, 9, "a save, an edit and a title change");
  assert.ok(textOf(cardFor(app, "1")).includes("Note on The real title"), "the new title is shown in place");
});

// Adversarial where: a row note loses focus when another row is sent, when
// a sent row's verdict is revised, when a file title changes or when a file
// outside the review comes into view; or a card built again because its
// request was rewritten gives the field back without its text or caret.
test("a row note being typed keeps focus, text and caret across a send, a revision, a recheck and a rebuilt card", async () => {
  const { app, plugin } = await openSet({ revisable: true });
  await decide(app, 0, "Approve");
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
  const field = rowNoteIn(cardFor(app, "1"), 3);
  typeInto(field, "the evidence is th");
  focusAt(field, 18);
  await click(rowButton(app, 1, "Needs changes"));
  await sleep();
  assert.ok(app.store.has("tmp/review/1.verdict.1.json"), "row 1 was sent");
  assertTyping(field, "the evidence is th", 18, 18, "another row sent");
  typeInto(rowNoteIn(cardFor(app, "1"), 0), "spec wording");
  await click(rowButton(app, 0, "Needs changes"));
  await sleep();
  assert.deepEqual(revisionFilesOf(app), ["tmp/review/1.revision.0.1.json"], "row 0 was revised");
  assertTyping(field, "the evidence is th", 18, 18, "a revision written");
  app.store.set("plan.md", "---\ntitle: Renamed plan\n---\nx");
  await plugin.recheck();
  assertTyping(field, "the evidence is th", 18, 18, "a recheck after a title change");
  assert.equal(linkIn(rowsIn(cardFor(app, "1"))[1]).text, "Renamed plan", "the row title is updated in place");

  show(app, app.leaves[0], "elsewhere.md");
  assert.ok(thisFileIn(cardFor(app, "1")), "the note field for the file in view appears");
  assertTyping(field, "the evidence is th", 18, 18, "a file outside the review in view");

  app.store.set("tmp/review/1.request.json", req("1", SET[0], { files: filesOf(), project: "grove", session: SESSION_A, revisable: true }));
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await sleep();
  const again = rowNoteIn(cardFor(app, "1"), 3);
  assert.notEqual(again, field, "a rewritten request builds the card again");
  assertTyping(again, "the evidence is th", 18, 18, "a rebuilt card");
});

// Adversarial where: sending the other rows redraws the card and takes focus
// from the row being written, or a newer review arriving rebuilds every card,
// so the human typing on the older one loses the field.
test("a field keeps focus when the other rows are sent and when another review arrives", async () => {
  const { app, plugin } = await openSet({ revisable: true });
  const field = rowNoteIn(cardFor(app, "1"), 2);
  typeInto(field, "check the ord");
  focusAt(field, 13);
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  assert.equal(cardFor(app, "1").cls.split(" ").includes("is-answered"), false, "the row with a note stays open");
  assertTyping(field, "check the ord", 13, 13, "Approve all on the other rows");
  app.store.set("other.md", "o");
  app.store.set("tmp/review/2.request.json", req("2", "other.md"));
  await plugin.handler({ request: "tmp/review/2.request.json" });
  await sleep();
  await plugin.recheck();
  assert.deepEqual(cardIds(app), ["2", "1"]);
  assert.equal(rowNoteIn(cardFor(app, "1"), 2), field, "the older card is not built again");
  assertTyping(field, "check the ord", 13, 13, "a newer review on the panel");
});

// Adversarial where: the field key restores focus into the wrong card, or a
// card holding focus itself (for the arrow keys) loses it to a rebuild.
test("a rebuilt card gives focus back to its own field and a focused card keeps focus", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "c.md": "z",
    "tmp/review/1.request.json": req("1", "a.md"), "tmp/review/2.request.json": req("2", "b.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  await plugin.handler({ request: "tmp/review/2.request.json" });
  const rewrite = async (id, file, project) => {
    app.store.set(`tmp/review/${id}.request.json`, req(id, file, { project }));
    plugin.track(JSON.parse(app.store.get(`tmp/review/${id}.request.json`)), `tmp/review/${id}.request.json`);
    plugin.refresh();
  };
  const field = notesIn(cardFor(app, "1"));
  typeInto(field, "mine");
  focusAt(field, 2);
  await rewrite("1", "a.md", "grove");
  const again = notesIn(cardFor(app, "1"));
  assert.notEqual(again, field, "the rewritten request builds its card again");
  assertTyping(again, "mine", 2, 2, "the card of review 1");
  assert.equal(notesIn(cardFor(app, "2")).value, "", "the field of review 2 is untouched");
  const card2 = cardFor(app, "2");
  card2.focus();
  await rewrite("2", "b.md", "grove");
  assert.notEqual(cardFor(app, "2"), card2, "card 2 is built again");
  assert.equal(document.activeElement, cardFor(app, "2"), "the focused card keeps focus");
});

// Adversarial where: a save of the spec in view draws the decision cards again
// and the note half typed in one of them loses focus and caret.
test("a decision note being typed keeps focus, text and caret when the spec in view is drawn again", async () => {
  const { app, plugin } = await loadedListing({ [SP]: CALLOUT, [REQ1]: req("1", SP) });
  await openDoc(app, SP);
  await plugin.openViewPanel();
  await settle();
  await plugin.handler({ request: REQ1 });
  await settle();
  const note = cardArea(decisionCard(app, "D-04"));
  typeInto(note, "half typed");
  focusAt(note, 4, 10);
  app.store.set(SP, `${CALLOUT}\n`);
  await app.listeners.modify(mdFile(SP));
  await paQuiet();
  const again = cardArea(decisionCard(app, "D-04"));
  assertTyping(again, "half typed", 4, 10, "the spec drawn again");
});

// ---- a sent row that can still be revised looks live ----

// Adversarial where: a sent row keeps a class that greys it out although its
// other verdict is offered, its chosen verdict is not marked as chosen, or a
// row locked by a newer review is not marked locked.
test("a sent, revisable row marks its verdict chosen and stays unlocked; a row a newer review holds is locked", async () => {
  const { app, plugin } = await openSet({ revisable: true });
  await decide(app, 0, "Approve");
  const has = (el, c) => el.cls.split(" ").includes(c);
  const row = rowsIn(cardFor(app, "1"))[0];
  assert.ok(has(row, "is-sent"));
  assert.equal(has(row, "is-locked"), false, "a revisable sent row is not locked");
  assert.deepEqual(chosenIn(app, 0), ["Approve"]);
  assert.equal(rowButton(app, 0, "Approve").getAttribute("aria-pressed"), "true");
  assert.equal(rowButton(app, 0, "Needs changes").getAttribute("aria-pressed"), "false");
  assert.equal(rowNoteIn(cardFor(app, "1"), 0).readOnly, false);
  assert.deepEqual(chosenIn(app, 1), [], "an unsent row has no chosen verdict");
  assert.equal(has(rowsIn(cardFor(app, "1"))[1], "is-locked"), false);

  app.store.set("tmp/review/2.request.json", req("2", SET[0]));
  await plugin.handler({ request: "tmp/review/2.request.json" });
  await sleep();
  const locked = rowsIn(cardFor(app, "1"))[0];
  assert.ok(has(locked, "is-locked"), "the newer review owns the file");
  assert.equal(rowButton(app, 0, "Approve").disabled, true);
  assert.equal(waitsForNote(rowButton(app, 0, "Needs changes")), true);
  assert.equal(rowNoteIn(cardFor(app, "1"), 0).readOnly, true);
});

// Adversarial where: the stylesheet greys out every sent row, or dims a chosen
// verdict as if it were disabled, so a row that can still be revised looks dead.
test("the stylesheet dims only locked rows and shows a chosen verdict at full strength", () => {
  const css = fs.readFileSync(path.join(__dirname, "..", "compass-review", "styles.css"), "utf8");
  const rule = (sel) => [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .filter((m) => m[1].replace(/\/\*[\s\S]*?\*\//g, "").split(",").map((s) => s.trim()).includes(sel))
    .map((m) => m[2])
    .join(";");
  assert.equal(/opacity/.test(rule(".compass-review-row.is-sent")), false, "a sent row is not dimmed");
  assert.match(rule(".compass-review-row.is-locked"), /opacity/, "a locked row is dimmed");
  assert.match(rule(".compass-review-card button.is-chosen[disabled]"), /opacity:\s*1\b/, "a chosen verdict is at full strength");
});

// ---- Needs changes without a note asks for one ----

const hasCls = (el, c) => el.cls.split(" ").includes(c);
const needLineIn = (row) => row.all().find((e) => hasCls(e, "compass-review-need-note"));
const NEED_LINE = "Write what needs changing, then click Needs changes again";

// Adversarial where: Needs changes on a row with no feedback is disabled (the
// human cannot tell why), sends a changes verdict or revision with nothing to
// act on, asks in the wrong row, or the outline and line stay after the note
// is written.
test("Needs changes on a row with no note asks for one in that row and sends nothing, then sends once a note exists", async () => {
  const { app } = await openSet({ revisable: true });
  await decide(app, 1, "Approve");
  const before = [...app.store.keys()].sort();
  for (const i of [1, 2]) {
    const b = rowButton(app, i, "Needs changes");
    assert.equal(b.disabled, false, `row ${i}: Needs changes is clickable`);
    await click(b);
    await sleep();
    assert.deepEqual([...app.store.keys()].sort(), before, `row ${i}: nothing is written`);
    const note = rowNoteIn(cardFor(app, "1"), i);
    assert.equal(document.activeElement, note, `row ${i}: its note field takes focus`);
    assert.ok(hasCls(note, "is-needed"), `row ${i}: its note field is outlined`);
    assert.equal(needLineIn(rowsIn(cardFor(app, "1"))[i]).text, NEED_LINE);
  }
  assert.equal(hasCls(rowNoteIn(cardFor(app, "1"), 1), "is-needed"), false, "only the row last asked is outlined");
  assert.equal(needLineIn(rowsIn(cardFor(app, "1"))[1]).text, "");
  assert.equal(sentMarkOf(app, 1), "sent: approved", "the sent row still stands at approved");
  typeInto(rowNoteIn(cardFor(app, "1"), 2), "split this task");
  assert.equal(hasCls(rowNoteIn(cardFor(app, "1"), 2), "is-needed"), false, "the outline goes once a note is written");
  assert.equal(needLineIn(rowsIn(cardFor(app, "1"))[2]).text, "");
  await decide(app, 2, "Needs changes");
  assert.deepEqual(partialOf(app, 2).files.map((f) => [f.verdict, f.note]), [["changes", "split this task"]]);
});

// Adversarial where: a sent row moved from approved to needs changes without a
// note writes a revision, or the note asked for never lets it through.
test("a sent row moves from approved to needs changes only once its note is written", async () => {
  const { app } = await openSet({ revisable: true });
  await decide(app, 0, "Approve");
  await click(rowButton(app, 0, "Needs changes"));
  await sleep();
  assert.deepEqual(revisionFilesOf(app), [], "no revision without a note");
  assert.equal(document.activeElement, rowNoteIn(cardFor(app, "1"), 0));
  typeInto(rowNoteIn(cardFor(app, "1"), 0), "the need is wider");
  await click(rowButton(app, 0, "Needs changes"));
  await sleep();
  assert.deepEqual(revisionFilesOf(app), ["tmp/review/1.revision.0.1.json"]);
  assert.equal(revisionOf(app, 0, 1).verdict, "changes");
  assert.equal(sentMarkOf(app, 0), "sent: needs changes");
});

// Adversarial where: the one-file card sends a changes verdict with no note,
// or its note field is not the one asked for.
test("Needs changes on a one-file card with no note asks for it and never sends an empty changes verdict", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  await plugin.handler({ request: "tmp/review/1.request.json" });
  const b = cardBtn(app, "1", "Needs changes");
  assert.equal(b.disabled, false);
  await click(b);
  await sleep();
  assert.equal(app.store.has("tmp/review/1.verdict.json"), false, "nothing is sent");
  const note = notesIn(cardFor(app, "1"));
  assert.equal(document.activeElement, note);
  assert.ok(hasCls(note, "is-needed"));
  assert.ok(textOf(cardFor(app, "1")).includes(NEED_LINE));
  await plugin.verdict(plugin.pending.get("1"), "changes");
  assert.equal(app.store.has("tmp/review/1.verdict.json"), false, "the verdict path itself refuses an empty changes verdict");
  typeInto(note, "too broad");
  assert.equal(textOf(cardFor(app, "1")).includes(NEED_LINE), false);
  await click(cardBtn(app, "1", "Needs changes"));
  await sleep();
  assert.equal(verdictOf(app, "tmp/review/1.verdict.json").verdict, "changes");
});

// Adversarial where: a row locked by a newer review offers Needs changes.
test("Needs changes on a row a newer review holds stays disabled and asks for nothing", async () => {
  const { app, plugin } = await openSet({ revisable: true });
  await decide(app, 0, "Approve");
  app.store.set("tmp/review/2.request.json", req("2", SET[0]));
  await plugin.handler({ request: "tmp/review/2.request.json" });
  await sleep();
  const b = rowButton(app, 0, "Needs changes");
  assert.equal(b.disabled, true);
  assert.equal(b.dataset.needsNote, "false");
});

// ---- an answered revisable review collapses to one line ----

const slimOf = (card) => card.querySelector(".compass-review-slim-text").text;
const slimBtn = (card, text) => card.querySelector(".compass-review-slim").all().find((e) => e.tag === "button" && e.text === text);

// Adversarial where: an answered revisable review keeps its full card on the
// panel, sits above the reviews still waiting, counts its verdicts wrong, or
// Change does not open its rows.
test("an answered revisable review is one line at the bottom of the panel, and Change opens it", async () => {
  const { app, plugin } = await openSet({ revisable: true });
  typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
  await decide(app, 1, "Needs changes");
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  app.store.set("other.md", "o");
  app.store.set("tmp/review/2.request.json", req("2", "other.md"));
  await plugin.handler({ request: "tmp/review/2.request.json" });
  await sleep();
  assert.deepEqual(cardIds(app), ["2", "1"], "the waiting review comes first");
  app.store.set("third.md", "t");
  app.store.set("tmp/review/3.request.json", req("3", "third.md"));
  await plugin.handler({ request: "tmp/review/3.request.json" });
  await sleep();
  assert.deepEqual(cardIds(app), ["3", "2", "1"], "the answered review stays at the bottom");
  const card = cardFor(app, "1");
  assert.ok(hasCls(card, "is-answered") && hasCls(card, "is-collapsed"));
  assert.equal(hasCls(cardFor(app, "2"), "is-collapsed"), false, "a waiting review is not collapsed");
  assert.equal(slimOf(card), "Answered: T, 3 approved, 1 needs changes");
  await click(slimBtn(card, "Change"));
  assert.equal(hasCls(card, "is-collapsed"), false, "Change opens the rows");
  assert.ok(hasCls(card, "is-answered"));
  assert.ok(slimBtn(card, "Collapse"));
  typeInto(rowNoteIn(card, 0), "wider");
  await decide(app, 0, "Needs changes");
  assert.equal(hasCls(cardFor(app, "1"), "is-collapsed"), false, "a revision keeps it open");
  assert.equal(slimOf(cardFor(app, "1")), "Answered: T, 2 approved, 2 needs changes");
  await click(slimBtn(cardFor(app, "1"), "Collapse"));
  assert.ok(hasCls(cardFor(app, "1"), "is-collapsed"));
});

// Adversarial where: Done deletes the request or an answer, writes a marker
// other than `<id>.closed`, leaves the card on the panel, or a recheck brings
// the review back.
test("Done writes <id>.closed, removes nothing, and the review leaves the panel for good", async () => {
  const { app, plugin } = await openOne();
  await click(cardBtn(app, "1", "Approve"));
  await sleep();
  const card = cardFor(app, "1");
  assert.ok(hasCls(card, "is-collapsed"));
  assert.equal(slimOf(card), "Answered: T, 1 approved, 0 needs changes");
  const before = [...app.store.keys()];
  await click(slimBtn(card, "Done"));
  await sleep();
  assert.equal(app.store.get("tmp/review/1.closed"), "", "the marker compass review --close writes");
  for (const k of before) assert.ok(app.store.has(k), `${k} is kept`);
  assert.deepEqual([...app.store.keys()].filter((k) => !before.includes(k)), ["tmp/review/1.closed"]);
  assert.equal(plugin.pending.has("1"), false);
  assert.deepEqual(cardIds(app), []);
  await plugin.recheck();
  await plugin.scanPending();
  assert.deepEqual(cardIds(app), [], "a closed review is not found again");
});

// Adversarial where: the stylesheet shows the one-line form on cards that are
// not answered, or a collapsed card still shows its rows.
test("the stylesheet shows the answered line only on answered cards and hides the rest when collapsed", () => {
  const css = fs.readFileSync(path.join(__dirname, "..", "compass-review", "styles.css"), "utf8");
  const rule = (sel) => [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .filter((m) => m[1].replace(/\/\*[\s\S]*?\*\//g, "").split(",").map((s) => s.trim()).includes(sel))
    .map((m) => m[2])
    .join(";");
  assert.match(rule(".compass-review-slim"), /display:\s*none/);
  assert.match(rule(".compass-review-card.is-answered .compass-review-slim"), /display:\s*flex/);
  assert.match(rule(".compass-review-card.is-collapsed > :not(.compass-review-slim)"), /display:\s*none/);
  assert.match(rule(".compass-review-card textarea.is-needed"), /outline/);
  assert.match(rule(".compass-review-need-note:empty"), /display:\s*none/);
});

// ---- files on disk that Obsidian's vault index lacks ----

// Hides `paths` from the vault index while they stay on disk, as Obsidian's
// desktop file watcher does when it misses a file. The adapter's
// `reconcileInternalFile` records each call and, when `indexes` is true, adds
// the file to the index on a later tick, as Obsidian's adapter does through its
// file-created event. `app.commands` records every command run.
function hideFromIndex(app, paths, indexes) {
  const hidden = new Set(paths);
  const reconciled = [];
  const lookup = app.vault.getAbstractFileByPath;
  app.vault.getAbstractFileByPath = (p) => (hidden.has(p) ? null : lookup(p));
  app.vault.adapter.reconcileInternalFile = async (p) => {
    reconciled.push(p);
    if (indexes) setTimeout(() => hidden.delete(p), 10);
  };
  const commands = [];
  app.commands = { executeCommandById(id) { commands.push(id); return true; } };
  return { hidden, reconciled, commands };
}
const unindexedText = (row) => { const el = row.querySelector(".compass-review-unindexed"); return el.all().map((e) => e.text).join(" ").trim(); };
const reloadIn = (row) => row.all().find((e) => e.tag === "button" && e.text === "Reload");
const twoFiles = { files: [{ file: "a.md", why: "" }, { file: "b.md", why: "" }] };

// Adversarial where: a listed file the watcher missed throws "file not in this
// vault" although it is on disk, or is reconciled but opened before the index
// holds it, or only the first listed file is reconciled when the request comes.
test("a listed file missing from the vault index is reconciled when the request comes and opens", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md", twoFiles) });
  const fake = hideFromIndex(app, ["b.md"], true);
  await plugin.handler({ request: "tmp/review/1.request.json" });
  assert.deepEqual(fake.reconciled, ["b.md"], "the request reconciles every listed file the index lacks");
  assert.deepEqual(notices, []);
  const rows = rowsIn(cardFor(app, "1"));
  await click(linkIn(rows[1]));
  assert.deepEqual(notices, []);
  assert.equal(app.active.path, "b.md");
  assert.equal(unindexedText(rows[1]), "");
  assert.equal(reloadIn(rows[1]), undefined);
});

test("a first listed file missing from the index is reconciled before the request fails or opens it", async () => {
  const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
  const fake = hideFromIndex(app, ["a.md"], true);
  await plugin.handler({ request: "tmp/review/1.request.json" });
  assert.deepEqual(fake.reconciled, ["a.md"]);
  assert.deepEqual(notices, []);
  assert.equal(app.active.path, "a.md");
});

// Adversarial where: a file the adapter does not index fails silently, raises
// "file not in this vault", opens an empty note, or the Reload button's click
// also opens the row; or the line stays after the file is later indexed.
test("a listed file the adapter does not index shows the reload line and a Reload button on its row", async (t) => {
  await t.test("a second listed file", async () => {
    const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md", twoFiles) });
    plugin.indexWaitMs = 0;
    const fake = hideFromIndex(app, ["b.md"], false);
    await plugin.handler({ request: "tmp/review/1.request.json" });
    assert.deepEqual(notices, []);
    const rows = rowsIn(cardFor(app, "1"));
    assert.equal(unindexedText(rows[0]), "");
    assert.equal(unindexedText(rows[1]), "Obsidian has not indexed this file yet: reload Obsidian (Ctrl+P, Reload app without saving) Reload");
    await click(linkIn(rows[1]));
    assert.deepEqual(notices, [], "an unindexed file is reported on its row, not as a failure");
    assert.equal(app.active.path, "a.md", "nothing else opens in its place");
    assert.ok(fake.reconciled.filter((p) => p === "b.md").length >= 2, "opening the row asks the adapter again");
    await click(reloadIn(rows[1]));
    assert.deepEqual(fake.commands, ["app:reload"]);
    assert.equal(app.active.path, "a.md");
    fake.hidden.delete("b.md");
    await click(linkIn(rows[1]));
    assert.equal(app.active.path, "b.md");
    assert.equal(unindexedText(rows[1]), "", "the line leaves once the file opens");
  });
  await t.test("the only listed file", async () => {
    const { app, plugin } = await loaded({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") });
    plugin.indexWaitMs = 0;
    const fake = hideFromIndex(app, ["a.md"], false);
    await plugin.handler({ request: "tmp/review/1.request.json" });
    assert.deepEqual(notices, []);
    assert.deepEqual(cardIds(app), ["1"]);
    const rows = rowsIn(cardFor(app, "1"));
    assert.match(unindexedText(rows[0]), /^Obsidian has not indexed this file yet/);
    await click(reloadIn(rows[0]));
    assert.deepEqual(fake.commands, ["app:reload"]);
  });
  await t.test("an Obsidian without reconcileInternalFile still shows the line", async () => {
    const { app, plugin } = await loaded({ "a.md": "x", "b.md": "y", "tmp/review/1.request.json": req("1", "a.md", twoFiles) });
    plugin.indexWaitMs = 0;
    hideFromIndex(app, ["b.md"], false);
    delete app.vault.adapter.reconcileInternalFile;
    await plugin.handler({ request: "tmp/review/1.request.json" });
    assert.match(unindexedText(rowsIn(cardFor(app, "1"))[1]), /^Obsidian has not indexed this file yet/);
  });
});

// Adversarial where: a file neither on disk nor indexed waits on the adapter
// or shows the reload line instead of the failure it is.
test("a listed file that is not on disk is never reconciled and fails as missing", async () => {
  const { app, plugin } = await loaded({ "tmp/review/1.request.json": req("1", "gone.md") });
  const fake = hideFromIndex(app, [], true);
  await plugin.handler({ request: "tmp/review/1.request.json" });
  assert.deepEqual(fake.reconciled, []);
  assert.match(notices[0], /file not in this vault: gone.md/);
});

// Adversarial where: a file under a dot folder, which Obsidian never indexes,
// is handed to the adapter and shown as waiting on a reload.
test("a listed file under a dot folder is never reconciled and fails as outside the vault", async () => {
  const { app, plugin } = await loaded({ ".compass/a.md": "x", "tmp/review/1.request.json": req("1", ".compass/a.md") });
  const fake = hideFromIndex(app, [".compass/a.md"], true);
  await plugin.handler({ request: "tmp/review/1.request.json" });
  assert.deepEqual(fake.reconciled, []);
  assert.match(notices[0], /file not in this vault: \.compass\/a\.md/);
});

// ---- bundled-plugin app reload requests ----

const APP_RELOAD_REQUEST = `${PLUGIN_DIR}/reload-request.json`;
const CARRIED_REVIEWS = `${PLUGIN_DIR}/carried-reviews.json`;
const ENABLED_LIST = ".obsidian/community-plugins.json";
const appReloadRequest = (plugins = ["fountain"]) => JSON.stringify({ version: 1, plugins });
const fountainInstalledFiles = () => ({
  ".obsidian/plugins/fountain/main.js": "module.exports = class Fountain {};",
  ".obsidian/plugins/fountain/manifest.json": JSON.stringify({ id: "fountain", version: "0.34.3" }),
  ".obsidian/plugins/fountain/styles.css": ".fountain {}",
  ".obsidian/plugins/fountain/LICENSE": "MIT License",
  [`${PLUGIN_DIR}/main.js`]: "module.exports = class CompassReview {};",
  [`${PLUGIN_DIR}/styles.css`]: ".compass-review {}",
  [ENABLED_LIST]: JSON.stringify([PLUGIN_ID, "fountain"]),
});

async function reloadRequestApp(files = {}, { ready = true, running = [PLUGIN_ID] } = {}) {
  const pair = await loadedAs("3.2.1", manifestJson("3.2.1"), { ...fountainInstalledFiles(), ...files });
  const commands = [];
  pair.app.plugins.enabledPlugins = new Set(running);
  pair.app.commands = { executeCommandById(id) { commands.push(id); return true; } };
  if (ready) await pair.app.workspace.ready();
  return { ...pair, commands };
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

function assertReloadRecovery() {
  const visible = noticeDetails.filter((notice) => notice.duration === 0);
  assert.ok(visible.length > 0, "recovery remains visible until dismissed");
  const text = visible.map((notice) => String(notice.message)).join(" ");
  assert.match(text, /Reload app without saving/);
  assert.match(text, /before.*(?:plugin|switch)/i);
  assert.match(text, /(?:Settings|Community plugins)/i);
}

test("a bundled-plugin request delivered while running reloads the app once and is acknowledged", async () => {
  const { app, plugin, commands } = await reloadRequestApp();
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  await plugin.recheck();
  await plugin.recheck();
  await plugin.recheck();
  assert.deepEqual(commands, ["app:reload"]);
  assert.equal(app.store.has(APP_RELOAD_REQUEST), false, "a consumed request cannot loop after restart");
  assert.equal(app.store.get(ENABLED_LIST), JSON.stringify([PLUGIN_ID, "fountain"]));
});

test("a request present before startup waits for layout readiness", async () => {
  const { app, plugin, commands } = await reloadRequestApp({ [APP_RELOAD_REQUEST]: appReloadRequest() }, { ready: false });
  await plugin.recheck();
  assert.deepEqual(commands, []);
  assert.equal(app.store.has(APP_RELOAD_REQUEST), true);
  await app.workspace.ready();
  await plugin.recheck();
  assert.deepEqual(commands, ["app:reload"]);
});

test("startup acknowledges additions already enabled in memory without another app reload", async () => {
  const { app, plugin, commands } = await reloadRequestApp(
    { [APP_RELOAD_REQUEST]: appReloadRequest() },
    { running: [PLUGIN_ID, "fountain"] }
  );
  await plugin.recheck();
  await plugin.recheck();
  assert.deepEqual(commands, []);
  assert.equal(app.store.has(APP_RELOAD_REQUEST), false);
});

test("a later Fountain disable stays disabled when its old reload request arrives", async () => {
  const listing = JSON.stringify([PLUGIN_ID, "dataview"]);
  const { app, plugin, commands } = await reloadRequestApp({ [ENABLED_LIST]: listing });
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  await plugin.recheck();
  await plugin.recheck();
  assert.deepEqual(commands, []);
  assert.equal(app.store.get(ENABLED_LIST), listing);
  assert.equal(app.plugins.enabledPlugins.has("fountain"), false);
});

test("reload requests reject malformed data, unknown ids and incomplete installations", async (t) => {
  const cases = [
    ["broken JSON", "{"], ["null", "null"], ["array", "[]"],
    ["wrong schema", JSON.stringify({ version: 2, plugins: ["fountain"] })],
    ["non-list plugins", JSON.stringify({ version: 1, plugins: "fountain" })],
    ["empty plugins", appReloadRequest([])],
    ["unknown id", appReloadRequest(["dataview"])],
    ["mixed unknown id", appReloadRequest(["fountain", "dataview"])],
    ["non-string id", appReloadRequest(["fountain", null])],
    ["path traversal id", appReloadRequest(["../fountain"])],
  ];
  for (const [name, request] of cases) await t.test(name, async () => {
    const { app, plugin, commands } = await reloadRequestApp();
    app.store.set(APP_RELOAD_REQUEST, request);
    await withConsoleCaptured(async () => { await plugin.recheck(); await plugin.recheck(); });
    assert.deepEqual(commands, []);
  });
  for (const filename of ["main.js", "manifest.json", "styles.css", "LICENSE"]) await t.test(`missing ${filename}`, async () => {
    const { app, plugin, commands } = await reloadRequestApp();
    app.store.delete(`.obsidian/plugins/fountain/${filename}`);
    app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
    await withConsoleCaptured(async () => { await plugin.recheck(); await plugin.recheck(); });
    assert.deepEqual(commands, []);
    assert.equal(app.store.has(APP_RELOAD_REQUEST), true, "an incomplete plugin request remains unconsumed");
  });
});

test("an unreadable enabled listing blocks reload without changing its bytes", async (t) => {
  for (const listing of ["{", "null", "{}", "[7]"]) await t.test(listing, async () => {
    const { app, plugin, commands } = await reloadRequestApp({ [ENABLED_LIST]: listing });
    app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
    await withConsoleCaptured(async () => { await plugin.recheck(); await plugin.recheck(); });
    assert.deepEqual(commands, []);
    assert.equal(app.store.get(ENABLED_LIST), listing);
  });
});

test("saveCarried reports persistence success and failure", async () => {
  const { app, plugin } = await reloadRequestApp();
  assert.equal(await plugin.saveCarried(), true);
  app.vault.adapter.write = async () => { throw new Error("disk full"); };
  await withConsoleCaptured(async () => { assert.equal(await plugin.saveCarried(), false); });
});

test("a failed carried-state write blocks app reload and keeps recovery visible", async () => {
  const { app, plugin, commands } = await reloadRequestApp();
  const write = app.vault.adapter.write;
  app.vault.adapter.write = async (file, value) => {
    if (file === CARRIED_REVIEWS) throw new Error("disk full");
    return write(file, value);
  };
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  await withConsoleCaptured(async () => { await plugin.recheck(); await plugin.recheck(); });
  assert.deepEqual(commands, []);
  assertReloadRecovery();
});

test("an editor save failure blocks app reload and preserves the unsent review", async () => {
  const { app, plugin, commands } = await reloadRequestApp({ "a.md": "original", "tmp/review/401.request.json": req("401", "a.md") });
  plugin.pending.get("401").states.get("a.md").note = "unsent note";
  app.fileLeaves.push({ view: { file: { path: "script.fountain" }, async save() { throw new Error("cannot save script"); } } });
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  await withConsoleCaptured(async () => { await plugin.recheck(); await plugin.recheck(); });
  assert.deepEqual(commands, []);
  assert.equal(plugin.pending.get("401").states.get("a.md").note, "unsent note");
  assertReloadRecovery();
});

test("reload command failures keep a persistent recovery step and never loop", async (t) => {
  for (const mode of ["false", "throw", "unavailable"]) await t.test(mode, async () => {
    noticeDetails.length = 0;
    const { app, plugin } = await reloadRequestApp();
    let attempts = 0;
    if (mode === "unavailable") delete app.commands;
    else app.commands.executeCommandById = () => { attempts++; if (mode === "throw") throw new Error("reload failed"); return false; };
    app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
    await withConsoleCaptured(async () => { await plugin.recheck(); await plugin.recheck(); await plugin.recheck(); });
    assert.equal(attempts, mode === "unavailable" ? 0 : 1);
    assertReloadRecovery();
  });
});

test("overlapping polls save every open file view and carried state before one app reload", async () => {
  const { app, plugin, commands } = await reloadRequestApp({ "a.md": "old", "tmp/review/402.request.json": req("402", "a.md", { revisable: true }) });
  const entry = plugin.pending.get("402");
  entry.states.get("a.md").note = "pending note";
  entry.states.get("a.md").verdict = "changes";
  entry.comments.set("outside.md", "outside comment");
  entry.edited.add("a.md");
  entry.choiceAnswers.set("a.md", { format: { state: "selected", note: "choice note" } });
  entry.decisionAnswers.set("a.md", { "D-04": { state: "approved", note: "decision note" } });
  const saveGate = deferred();
  const saved = [];
  const markdown = app.workspace.getLeaf(false);
  markdown.view.file = mdFile("a.md");
  markdown.view.save = async () => { await saveGate.promise; app.store.set("a.md", "saved markdown"); saved.push("markdown"); };
  app.fileLeaves.push({ view: { file: { path: "script.fountain" }, async save() { await saveGate.promise; app.store.set("script.fountain", "saved script\n"); saved.push("fountain"); } } });
  app.commands.executeCommandById = (id) => {
    assert.deepEqual([...new Set(saved)].sort(), ["fountain", "markdown"]);
    const carried = JSON.parse(app.store.get(CARRIED_REVIEWS))["402"];
    assert.equal(carried.states[0][1].note, "pending note");
    assert.equal(carried.states[0][1].verdict, "changes");
    assert.deepEqual(carried.comments, [["outside.md", "outside comment"]]);
    assert.deepEqual(carried.edited, ["a.md"]);
    assert.equal(carried.choiceAnswers[0][1].format.note, "choice note");
    assert.equal(carried.decisionAnswers[0][1]["D-04"].note, "decision note");
    commands.push(id);
    return true;
  };
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  const polls = [plugin.recheck(), plugin.recheck(), plugin.recheck()];
  await sleep();
  assert.deepEqual(commands, [], "reload waits for editor writes");
  saveGate.resolve();
  await Promise.all(polls);
  await plugin.recheck();
  assert.deepEqual(commands, ["app:reload"]);
  assert.equal(app.store.get("script.fountain"), "saved script\n");
  const restarted = new CompassReview(app, plugin.manifest);
  app.plugins.enabledPlugins.add("fountain");
  await restarted.onload();
  await app.workspace.ready();
  assert.equal(restarted.pending.get("402").states.get("a.md").note, "pending note");
  assert.equal(restarted.pending.get("402").comments.get("outside.md"), "outside comment");
  await restarted.recheck();
  assert.deepEqual(commands, ["app:reload"]);
});

test("a plugin-version reload waits for the replacement instance to finish startup scanning before app reload", async () => {
  const { app, plugin, commands } = await reloadRequestApp({ "a.md": "text", "tmp/review/403.request.json": req("403", "a.md") });
  plugin.pending.get("403").states.get("a.md").note = "carried through both reloads";
  const scanGate = deferred();
  const scanStarted = deferred();
  const read = app.vault.adapter.read;
  let holdScan = false;
  app.vault.adapter.read = async (file) => {
    if (holdScan && file === "tmp/review/403.request.json") { scanStarted.resolve(); await scanGate.promise; }
    return read(file);
  };
  app.commands.executeCommandById = (id) => {
    const saved = JSON.parse(app.store.get(CARRIED_REVIEWS));
    assert.equal(saved["403"].states[0][1].note, "carried through both reloads");
    commands.push(id);
    return true;
  };
  holdScan = true;
  app.store.set(MANIFEST_PATH, manifestJson("3.3.0"));
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  const updating = plugin.recheck();
  await scanStarted.promise;
  const replacement = app.plugins.instance;
  assert.notEqual(replacement, plugin);
  const overlapping = [replacement.recheck(), replacement.recheck(), plugin.recheck()];
  await sleep();
  assert.deepEqual(commands, [], "startup scanning still holds the saved note");
  scanGate.resolve();
  await Promise.all([updating, ...overlapping]);
  await replacement.recheck();
  assert.deepEqual(commands, ["app:reload"]);
  assert.equal(replacement.pending.get("403").states.get("a.md").note, "carried through both reloads");
});

test("a failed reload remains visible on disk and is not retried by a new plugin instance", async () => {
  const { app, plugin } = await reloadRequestApp();
  let attempts = 0;
  app.commands.executeCommandById = () => { attempts++; return false; };
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  await withConsoleCaptured(async () => { await plugin.recheck(); });
  const request = JSON.parse(app.store.get(APP_RELOAD_REQUEST));
  assert.equal(typeof request.error, "string");
  assert.ok(request.error.length > 0);
  const next = new CompassReview(app, plugin.manifest);
  await next.onload();
  await app.workspace.ready();
  await withConsoleCaptured(async () => { await next.recheck(); });
  assert.equal(attempts, 1);
  assertReloadRecovery();
});

test("app reload waits for an in-progress verdict write to finish", async () => {
  const { app, plugin, commands } = await reloadRequestApp({ "a.md": "text", "tmp/review/404.request.json": req("404", "a.md", { revisable: true }) });
  const gate = deferred();
  const started = deferred();
  const write = app.vault.adapter.write;
  app.vault.adapter.write = async (file, value) => {
    if (file === "tmp/review/404.verdict.json") { started.resolve(); await gate.promise; }
    return write(file, value);
  };
  const sending = plugin.verdict(plugin.pending.get("404"), "approved");
  await started.promise;
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  const polling = plugin.recheck();
  await sleep();
  assert.deepEqual(commands, []);
  gate.resolve();
  await Promise.all([sending, polling]);
  assert.deepEqual(commands, ["app:reload"]);
  assert.equal(JSON.parse(app.store.get("tmp/review/404.verdict.json")).verdict, "approved");
  assert.equal(JSON.parse(app.store.get(CARRIED_REVIEWS))["404"].states[0][1].sent, true);
});

test("reload requests follow the vault configuration folder and the plugin manifest directory", async () => {
  const config = ".settings";
  const dir = `${config}/plugins/${PLUGIN_ID}`;
  const files = Object.fromEntries(Object.entries(fountainInstalledFiles()).map(([key, value]) => [key.replace(/^\.obsidian/, config), value]));
  files[`${dir}/manifest.json`] = manifestJson("3.2.1");
  files[`${dir}/reload-request.json`] = appReloadRequest();
  const app = makeApp(files);
  app.vault.configDir = config;
  const commands = [];
  app.commands = { executeCommandById(id) { commands.push(id); return true; } };
  const plugin = new CompassReview(app, { id: PLUGIN_ID, version: "3.2.1", dir });
  await plugin.onload();
  await app.workspace.ready();
  await plugin.recheck();
  assert.deepEqual(commands, ["app:reload"]);
  assert.equal(app.store.has(`${dir}/reload-request.json`), false);
});

test("an unreadable installed Fountain manifest prevents app reload", async (t) => {
  for (const manifest of ["{", "null", JSON.stringify({ id: "wrong", version: "0.34.3" }), JSON.stringify({ id: "fountain" })]) await t.test(manifest, async () => {
    const { app, plugin, commands } = await reloadRequestApp({ ".obsidian/plugins/fountain/manifest.json": manifest });
    app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
    await withConsoleCaptured(async () => { await plugin.recheck(); });
    assert.deepEqual(commands, []);
    assert.equal(app.store.has(APP_RELOAD_REQUEST), true);
  });
});

test("unreadable carried review state blocks app reload and remains available for recovery", async () => {
  const broken = "{broken saved reviews";
  let pair;
  await withConsoleCaptured(async () => {
    pair = await reloadRequestApp({ [CARRIED_REVIEWS]: broken, [APP_RELOAD_REQUEST]: appReloadRequest() });
    await pair.plugin.recheck();
  });
  assert.deepEqual(pair.commands, []);
  assert.equal(pair.app.store.get(CARRIED_REVIEWS), broken);
  assertReloadRecovery();
});

test("failed carried persistence prevents plugin-version replacement", async () => {
  const { app, plugin } = await reloadRequestApp();
  const write = app.vault.adapter.write;
  app.vault.adapter.write = async (file, value) => {
    if (file === CARRIED_REVIEWS) throw new Error("cannot save reviews");
    return write(file, value);
  };
  app.store.set(MANIFEST_PATH, manifestJson("3.3.0"));
  await withConsoleCaptured(async () => { await plugin.recheck(); await plugin.recheck(); });
  assert.deepEqual(app.plugins.calls, []);
  assertReloadRecovery();
});

test("edits made during the final carried-state write are saved before app reload", async () => {
  const { app, plugin, commands } = await reloadRequestApp();
  const gate = deferred();
  const started = deferred();
  let buffer = "first edit\n";
  let disk = "before edit\n";
  app.fileLeaves.push({ view: { file: { path: "script.fountain" }, getViewData() { return buffer; }, async save() { disk = buffer; } } });
  const write = app.vault.adapter.write;
  let carriedWrites = 0;
  app.vault.adapter.write = async (file, value) => {
    if (file === CARRIED_REVIEWS && ++carriedWrites === 2) { started.resolve(); await gate.promise; }
    return write(file, value);
  };
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  const polling = plugin.recheck();
  await started.promise;
  buffer = "edit while reviews save\n";
  gate.resolve();
  await polling;
  assert.deepEqual(commands, ["app:reload"]);
  assert.equal(disk, buffer);
});

test("a failed startup request read preserves carried notes and blocks app reload", async () => {
  const carried = JSON.stringify({ "405": { states: [["a.md", { note: "irreplaceable note" }]], comments: [], edited: [] } });
  const { app, plugin, commands } = await reloadRequestApp({ "a.md": "text", "tmp/review/405.request.json": req("405", "a.md"), [CARRIED_REVIEWS]: carried, [APP_RELOAD_REQUEST]: appReloadRequest() }, { ready: false });
  const read = app.vault.adapter.read;
  app.vault.adapter.read = async (file) => {
    if (file === "tmp/review/405.request.json") throw new Error("temporarily unreadable request");
    return read(file);
  };
  await withConsoleCaptured(async () => { await app.workspace.ready(); await plugin.recheck(); });
  assert.deepEqual(commands, []);
  assert.equal(app.store.get(CARRIED_REVIEWS), carried);
  assertReloadRecovery();
});

test("manual recovery with Fountain loaded acknowledges an earlier failed reload request", async () => {
  const request = JSON.stringify({ version: 1, plugins: ["fountain"], error: "App reload was unavailable." });
  const { app, plugin, commands } = await reloadRequestApp({ [APP_RELOAD_REQUEST]: request }, { running: [PLUGIN_ID, "fountain"] });
  await plugin.recheck();
  assert.deepEqual(commands, []);
  assert.equal(app.store.has(APP_RELOAD_REQUEST), false);
  assert.deepEqual(notices, []);
});

test("an unsent revision note on an answered card survives app reload", async () => {
  const { app, plugin, commands } = await reloadRequestApp({ "a.md": "text", "tmp/review/406.request.json": req("406", "a.md", { revisable: true }) });
  const entry = plugin.pending.get("406");
  entry.states.get("a.md").note = "sent note";
  await plugin.verdict(entry, "approved");
  entry.states.get("a.md").note = "new unsent revision";
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  await plugin.recheck();
  assert.deepEqual(commands, ["app:reload"]);
  const next = new CompassReview(app, plugin.manifest);
  app.plugins.enabledPlugins.add("fountain");
  await next.onload();
  await app.workspace.ready();
  const restored = next.pending.get("406").states.get("a.md");
  assert.equal(restored.note, "new unsent revision");
  assert.equal(restored.sent, true);
  assert.equal(restored.verdict, "approved");
});

test("a manifest update cannot replace a plugin while its app reload is saving editors", async () => {
  const { app, plugin, commands } = await reloadRequestApp();
  const gate = deferred();
  const started = deferred();
  app.fileLeaves.push({ view: { file: { path: "script.fountain" }, async save() { started.resolve(); await gate.promise; } } });
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  const consuming = plugin.recheck();
  await started.promise;
  app.store.set(MANIFEST_PATH, manifestJson("3.3.0"));
  const updating = plugin.recheck();
  await sleep();
  assert.deepEqual(app.plugins.calls, [], "the consumer retains ownership until saving finishes");
  gate.resolve();
  await Promise.all([consuming, updating]);
  await plugin.recheck();
  assert.deepEqual(commands, ["app:reload"]);
  assert.deepEqual(app.plugins.calls, [], "a requested app reload loads the new plugin version");
});

test("a verdict started during carried persistence finishes before plugin-version replacement", async () => {
  const { app, plugin } = await reloadRequestApp({ "a.md": "text", "tmp/review/407.request.json": req("407", "a.md", { revisable: true }) });
  const carriedGate = deferred();
  const carriedStarted = deferred();
  const verdictGate = deferred();
  const verdictStarted = deferred();
  const write = app.vault.adapter.write;
  let heldCarried = false;
  app.vault.adapter.write = async (file, value) => {
    if (file === CARRIED_REVIEWS && !heldCarried) { heldCarried = true; carriedStarted.resolve(); await carriedGate.promise; }
    if (file === "tmp/review/407.verdict.json") { verdictStarted.resolve(); await verdictGate.promise; }
    return write(file, value);
  };
  app.store.set(MANIFEST_PATH, manifestJson("3.3.0"));
  const updating = plugin.recheck();
  await carriedStarted.promise;
  const sending = plugin.verdict(plugin.pending.get("407"), "approved");
  await verdictStarted.promise;
  carriedGate.resolve();
  await sleep();
  const callsDuringWrite = [...app.plugins.calls];
  verdictGate.resolve();
  await Promise.all([updating, sending]);
  assert.deepEqual(callsDuringWrite, []);
  assert.deepEqual(app.plugins.calls, RELOAD);
  assert.equal(app.plugins.instance.pending.get("407").states.get("a.md").sent, true);
});

test("a delayed manifest read cannot replace an instance whose app reload started meanwhile", async () => {
  const { app, plugin, commands } = await reloadRequestApp();
  const manifestGate = deferred();
  const manifestStarted = deferred();
  const editorGate = deferred();
  const editorStarted = deferred();
  const read = app.vault.adapter.read;
  let firstManifest = true;
  app.vault.adapter.read = async (file) => {
    if (file === MANIFEST_PATH && firstManifest) { firstManifest = false; manifestStarted.resolve(); await manifestGate.promise; return manifestJson("3.3.0"); }
    return read(file);
  };
  app.fileLeaves.push({ view: { file: { path: "script.fountain" }, async save() { editorStarted.resolve(); await editorGate.promise; } } });
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  const updating = plugin.recheck();
  await manifestStarted.promise;
  const consuming = plugin.recheck();
  await editorStarted.promise;
  manifestGate.resolve();
  await sleep();
  const callsDuringSave = [...app.plugins.calls];
  editorGate.resolve();
  await Promise.all([updating, consuming]);
  assert.deepEqual(callsDuringSave, []);
  assert.deepEqual(commands, ["app:reload"]);
});

test("startup directory and sent-verdict restoration failures retain persistent recovery", async (t) => {
  for (const failure of ["directory", "verdict"]) await t.test(failure, async () => {
    noticeDetails.length = 0;
    const carried = JSON.stringify({ "408": { states: [["a.md", { note: "saved draft" }]] } });
    const { app, plugin, commands } = await reloadRequestApp({ "a.md": "text", "tmp/review/408.request.json": req("408", "a.md"), [CARRIED_REVIEWS]: carried, [APP_RELOAD_REQUEST]: appReloadRequest() }, { ready: false });
    if (failure === "directory") app.vault.adapter.list = async () => { throw new Error("directory unavailable"); };
    else plugin.restoreSent = async () => { throw new Error("verdict restoration unavailable"); };
    await withConsoleCaptured(async () => { await app.workspace.ready(); await plugin.recheck(); });
    assert.deepEqual(commands, []);
    assert.equal(app.store.get(CARRIED_REVIEWS), carried);
    assertReloadRecovery();
  });
});

test("a successfully retried verdict write permits automatic reload", async () => {
  const { app, plugin, commands } = await reloadRequestApp({ "a.md": "text", "tmp/review/409.request.json": req("409", "a.md", { revisable: true }) });
  const write = app.vault.adapter.write;
  let reject = true;
  app.vault.adapter.write = async (file, value) => {
    if (file === "tmp/review/409.verdict.json" && reject) { reject = false; throw new Error("transient write failure"); }
    return write(file, value);
  };
  const entry = plugin.pending.get("409");
  await assert.rejects(plugin.verdict(entry, "approved"), /transient write failure/);
  await plugin.verdict(entry, "approved");
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  await plugin.recheck();
  assert.deepEqual(commands, ["app:reload"]);
  assert.equal(JSON.parse(app.store.get("tmp/review/409.verdict.json")).verdict, "approved");
});

test("a verdict failure during carried persistence blocks app and plugin-version reloads", async (t) => {
  for (const reload of ["app", "plugin"]) await t.test(reload, async () => {
    noticeDetails.length = 0;
    const { app, plugin, commands } = await reloadRequestApp({ "a.md": "text", "tmp/review/410.request.json": req("410", "a.md", { revisable: true }) });
    const gate = deferred();
    const started = deferred();
    const write = app.vault.adapter.write;
    let held = false;
    app.vault.adapter.write = async (file, value) => {
      if (file === CARRIED_REVIEWS && !held) { held = true; started.resolve(); await gate.promise; }
      if (file === "tmp/review/410.verdict.json") throw new Error("failed verdict while saving");
      return write(file, value);
    };
    if (reload === "app") app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
    else app.store.set(MANIFEST_PATH, manifestJson("3.3.0"));
    await withConsoleCaptured(async () => {
      const polling = plugin.recheck();
      await started.promise;
      await assert.rejects(plugin.verdict(plugin.pending.get("410"), "approved"), /failed verdict while saving/);
      gate.resolve();
      await polling;
    });
    assert.deepEqual(commands, []);
    assert.deepEqual(app.plugins.calls, []);
    assertReloadRecovery();
  });
});

// ---- a document a newer review took over leaves the review's other documents open ----

// Adversarial where: a row a newer review took over stays answerable here, is
// counted as waiting so the card never settles, or Approve all sends it; or
// the other rows lock with it.
test("a moved row is locked and marked, and the other rows stay open and answerable", async () => {
  const { app, plugin } = await openSet({}, { "tmp/review/1.moved.1": "" });
  await plugin.scanPending();
  await sleep();
  assert.equal(sentMarkOf(app, 1), "moved to a newer review");
  assert.equal(rowButton(app, 1, "Approve").disabled, true);
  assert.equal(rowButton(app, 0, "Approve").disabled, false);
  assert.equal(isAnsweredCard(app), false, "rows 0, 2 and 3 still wait on the human");
  await decide(app, 0, "Approve");
  assert.deepEqual(partialOf(app, 0).files.map((f) => f.index), [0]);
  await click(cardBtn(app, "1", "Approve all"));
  await sleep();
  const sentIndexes = [...app.store.keys()]
    .filter((k) => /^tmp\/review\/1\.verdict\.\d+\.json$/.test(k))
    .flatMap((k) => JSON.parse(app.store.get(k)).files.map((f) => f.index))
    .sort();
  assert.deepEqual(sentIndexes, [0, 2, 3], "Approve all leaves the moved row out");
  assert.deepEqual(cardIds(app), [], "every row is sent or moved, so the review is answered");
});

// Adversarial where: one answered row of four is taken as the whole review
// answered, so the review closes while three documents wait for days.
test("one answered row of several leaves the review open with no time limit on the rest", async () => {
  const { app, plugin } = await openSet({ revisable: true });
  await decide(app, 2, "Approve");
  app.store.set("tmp/review/1.verdict.2.json", JSON.stringify({ ...JSON.parse(app.store.get("tmp/review/1.verdict.2.json")), at: new Date(Date.now() - 30 * 24 * 3600 * 1000).toISOString() }));
  await plugin.scanPending();
  await sleep();
  assert.deepEqual(cardIds(app), ["1"], "the card stays a month after its one answer");
  assert.equal(rowButton(app, 0, "Approve").disabled, false);
});

// ---- adversarial probes of reload requests racing with new requests and carried notes ----

// Adversarial where: a request published while the consumer is persisting is
// overwritten by the older request's error record, so the newer request is
// lost and the human sees a stale failure.
test("a request published while a reload attempt fails survives the failure record", async () => {
  const { app, plugin, commands } = await reloadRequestApp();
  const write = app.vault.adapter.write;
  const newer = appReloadRequest([PLUGIN_ID, "fountain"]);
  app.vault.adapter.write = async (file, value) => {
    if (file === CARRIED_REVIEWS) {
      app.store.set(APP_RELOAD_REQUEST, newer);
      throw new Error("disk full");
    }
    return write(file, value);
  };
  app.store.set(APP_RELOAD_REQUEST, appReloadRequest());
  await withConsoleCaptured(async () => { await plugin.recheck(); await plugin.recheck(); });
  assert.deepEqual(commands, []);
  assert.equal(app.store.get(APP_RELOAD_REQUEST), newer, "the newer request is kept as published");
});

// Adversarial where: a carried card with no typed note keeps its empty note
// over the note of a verdict another surface wrote while Obsidian reloaded.
test("a verdict note written meanwhile shows on a carried card that had no note", async () => {
  const carried = JSON.stringify({ "411": { states: [["a.md", { read: false, note: "" }]] } });
  const verdict = JSON.stringify({ verdict: "approved", notes: "checked on another surface", at: new Date().toISOString() });
  const { app, plugin } = await reloadRequestApp({
    "a.md": "text",
    "tmp/review/411.request.json": req("411", "a.md", { revisable: true }),
    "tmp/review/411.verdict.json": verdict,
    [CARRIED_REVIEWS]: carried,
  }, { ready: false });
  await app.workspace.ready();
  const state = plugin.pending.get("411").states.get("a.md");
  assert.equal(state.sent, true);
  assert.equal(state.note, "checked on another surface");
});

// ---- icons: Compass icons registered by id and shown beside their words ----
//
// The add-on registers every icon of the generated region of main.js with
// `addIcon` under its `compass-<picture>` id, and draws an icon with `setIcon`
// beside the word of the meaning it stands for. The stub `obsidian` module
// above records each `addIcon` call in `iconState.added`, and `setIcon` leaves
// the id it was given on the element as `iconId`, after emptying the element as
// Obsidian does. Which icon a meaning has is read from meanings.yaml, so a
// redrawn icon changes no test.
//
//   meaning          where the add-on shows it
//   review           review panel tab
//   view             view panel tab, ribbon button
//   waiting-on-you   the review panel heading, the strip's "Waits on you" label
//   approved         Approve and Agree buttons, the "sent: approved" mark
//   needs-changes    Needs changes and Change buttons, the "sent: needs changes" mark
//   note             the note count of a review row
//   done, ready, waiting-on-another-task, intent-only
//                    the legend and the status cell of the plan board
//   done, current, ready  the pipeline stages
//   info, warning    the view panel's plain notes

const { describe } = require("node:test");

const ICON_SOURCE = fs.readFileSync(path.join(__dirname, "..", "compass-review", "main.js"), "utf8");
const ICON_REGION = (/\/\/ BEGIN COMPASS ICONS[^\n]*\n([\s\S]*?)\/\/ END COMPASS ICONS/.exec(ICON_SOURCE) || [])[1] || "";
// id -> body of every icon in the generated region.
const BUILT_ICONS = new Map();
for (const m of ICON_REGION.matchAll(/^ {2}"(compass-[a-z0-9-]+)": ("(?:[^"\\]|\\.)*"),\r?$/gm)) BUILT_ICONS.set(m[1], JSON.parse(m[2]));

// meaning id -> icon id and word, read from meanings.yaml.
const MEANING_ICON = {};
const MEANING_WORD = {};
{
  let current = null;
  const yaml = fs.readFileSync(path.join(__dirname, "..", "..", "cli", "icons", "meanings.yaml"), "utf8");
  for (const line of yaml.split(/\r?\n/)) {
    const id = /^ {2}- id: "([^"]+)"/.exec(line);
    if (id) { current = id[1]; continue; }
    const field = /^ {4}(word|icon): "([^"]*)"/.exec(line);
    if (!field || !current) continue;
    if (field[1] === "word") MEANING_WORD[current] = field[2];
    else MEANING_ICON[current] = `compass-${field[2].replace(/\.svg$/, "")}`;
  }
}
const ICON_OF_STATUS = { done: "done", ready: "ready", waiting: "waiting-on-another-task", later: "intent-only" };

const iconsIn = (el) => el.all().filter((e) => e.iconId !== undefined);
const iconIdsIn = (el) => iconsIn(el).map((e) => e.iconId);
const wordsOf = (el) => textOf(el).replace(/\s+/g, " ").trim();
// The icons beside a word: inside the element that holds it, or in a sibling
// that holds an icon and no words.
function iconsBeside(wordEl) {
  const own = iconsIn(wordEl);
  if (own.length) return own;
  return (wordEl.parent ? wordEl.parent.children : []).filter((s) => s !== wordEl && iconsIn(s).length && wordsOf(s) === "").flatMap(iconsIn);
}
// Whether a screen reader skips the icon: the icon, the drawing inside it or an
// element around it says aria-hidden, and that element holds no words.
function hiddenFromReaders(icon) {
  const chain = [icon, ...icon.children];
  for (let n = icon.parent; n; n = n.parent) chain.push(n);
  return chain.some((e) => e.attrs["aria-hidden"] === "true" && wordsOf(e) === "");
}
const wordAround = (icon) => [icon.parent, icon.parent && icon.parent.parent].some((e) => e && wordsOf(e) !== "");
const freshIcons = () => { iconState.added.length = 0; iconState.set.length = 0; };

describe("icons: registration and the places that name an icon", () => {
  // Adversarial where: one icon of the built set is never registered, one is
  // registered twice, one goes in under Obsidian's own name or a name outside
  // `compass-`, or the registered drawing is not the generated one.
  test("icons: onload registers every built icon once under its compass- id with its generated body", async () => {
    assert.ok(BUILT_ICONS.size >= 13, `fixture error: ${BUILT_ICONS.size} icons found in the generated region`);
    assert.equal(Object.keys(MEANING_ICON).length >= 13, true, "fixture error: meanings.yaml icons");
    freshIcons();
    await loaded({});
    const ids = iconState.added.map((a) => a.id);
    assert.deepEqual([...ids].sort(), [...BUILT_ICONS.keys()].sort(), "every built id, once each");
    assert.equal(new Set(ids).size, ids.length, "no id twice");
    assert.ok(ids.every((id) => id.startsWith("compass-")), "every id is in the compass- namespace");
    for (const { id, svg } of iconState.added) assert.equal(svg, BUILT_ICONS.get(id), `${id}: the body`);
  });

  // Adversarial where: the review panel, the view panel or the ribbon button
  // still asks for Obsidian's built-in `check-circle` or `layout-dashboard`, asks
  // for a compass id that was never registered, or a new call site passes a
  // built-in name as a literal.
  test("icons: the panels and the ribbon ask for registered compass- ids, and no call names a built-in icon", async (t) => {
    freshIcons();
    const { app, plugin } = await loaded({});
    const registered = new Set(iconState.added.map((a) => a.id));
    const rows = [
      ["review panel tab", app.viewFactories["compass-review-panel"]({ app }).getIcon(), MEANING_ICON.review],
      ["view panel tab", app.viewFactories[VIEW_TYPE]({ app }).getIcon(), MEANING_ICON.view],
      ["ribbon button", (plugin.ribbons || []).map((r) => r.icon).join(","), MEANING_ICON.view],
    ];
    for (const [name, got, want] of rows) {
      await t.test(name, () => {
        assert.equal(got, want);
        assert.ok(registered.has(want), `${want} is registered`);
      });
    }
    await t.test("no literal built-in name at a call site", () => {
      const outside = ICON_SOURCE.replace(ICON_REGION, "");
      const named = [...outside.matchAll(/(?:setIcon\([^,()]+,|addRibbonIcon\()\s*"([^"]*)"/g)].map((m) => m[1]);
      assert.deepEqual(named.filter((n) => !n.startsWith("compass-")), []);
      assert.doesNotMatch(outside, /return "(?:check-circle|layout-dashboard)"/);
    });
  });

  // Adversarial where: the version carries a suffix or lacks a part, so the
  // installer cannot compare it with the copy a project already runs.
  test("icons: the manifest version is three numbers", () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "compass-review", "manifest.json"), "utf8"));
    assert.match(manifest.version, /^\d+\.\d+\.\d+$/);
  });
});

describe("icons: verdict buttons, sent marks and the note count", () => {
  // Adversarial where: a verdict button shows only its word (an icon forgotten
  // on one surface), carries another meaning's icon (Approve with the pencil),
  // draws two icons, loses its word to the icon, or loses its icon when the
  // card redraws after an answer.
  test("icons: every Approve, Needs changes, Agree and Change button holds its meaning's icon and keeps its word", async (t) => {
    const approved = MEANING_ICON.approved;
    const changes = MEANING_ICON["needs-changes"];
    const holds = (btn, label, id) => {
      assert.ok(btn, `${label}: button missing`);
      assert.equal(btn.text, label, "the word stays on the button");
      assert.deepEqual(iconIdsIn(btn), [id], `${label}: its icon, once`);
    };
    await t.test("the card's Approve and Needs changes", async () => {
      const { app } = await openOne();
      holds(cardBtn(app, "1", "Approve"), "Approve", approved);
      holds(cardBtn(app, "1", "Needs changes"), "Needs changes", changes);
    });
    await t.test("each row's Approve and Needs changes, before and after an answer", async () => {
      const { app } = await openSet();
      for (let i = 0; i < SET.length; i++) {
        holds(rowButton(app, i, "Approve"), "Approve", approved);
        holds(rowButton(app, i, "Needs changes"), "Needs changes", changes);
      }
      await decide(app, 0, "Approve");
      for (let i = 0; i < SET.length; i++) {
        holds(rowButton(app, i, "Approve"), "Approve", approved);
        holds(rowButton(app, i, "Needs changes"), "Needs changes", changes);
      }
    });
    await t.test("a decision's Agree and Change, before and after an answer", async () => {
      const { app } = await pendingDoc("review-first", SP, CALLOUT);
      const ids = decisionCards(app).map((c) => c.dataset.id);
      assert.ok(ids.length >= 2, "fixture error: decision cards");
      for (const id of ids) {
        holds(button(decisionCard(app, id), "Agree"), "Agree", approved);
        holds(button(decisionCard(app, id), "Change"), "Change", changes);
      }
      await click(button(decisionCard(app, ids[0]), "Agree"));
      await changeDecision(app, ids[1], "reword it");
      for (const id of ids) {
        holds(button(decisionCard(app, id), "Agree"), "Agree", approved);
        holds(button(decisionCard(app, id), "Change"), "Change", changes);
      }
    });
    await t.test("a plan choice's Agree and Change, before and after an answer", async () => {
      const { app } = await pendingPlan("review-first");
      assert.equal(choiceRows(app).length, 15, "fixture error: choice rows");
      for (const row of choiceRows(app)) {
        holds(button(row, "Agree"), "Agree", approved);
        holds(button(row, "Change"), "Change", changes);
      }
      await click(button(choiceRow(app, "Bed notes in place"), "Agree"));
      await answerChange(app, "Job table", "different");
      for (const row of choiceRows(app)) {
        holds(button(row, "Agree"), "Agree", approved);
        holds(button(row, "Change"), "Change", changes);
      }
    });
  });

  // Adversarial where: an unsent row draws an icon with no words beside it, the
  // mark shows an icon that does not match the verdict, a second verdict stacks
  // its icon on the first, or the sent text loses its icon on redraw.
  test("icons: a sent mark shows the verdict's icon beside its words, and an unsent mark shows none", async (t) => {
    const markIn = (app, i) => rowsIn(cardFor(app, "1"))[i].querySelector(".compass-review-row-sent");
    await t.test("rows of a several-file review", async () => {
      const { app } = await openSet();
      for (let i = 0; i < SET.length; i++) assert.deepEqual(iconIdsIn(markIn(app, i)), [], `row ${i}: nothing sent, no icon`);
      await decide(app, 0, "Approve");
      typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
      await decide(app, 1, "Needs changes");
      assert.equal(markIn(app, 0).text, "sent: approved");
      assert.deepEqual(iconIdsIn(markIn(app, 0)), [MEANING_ICON.approved]);
      assert.equal(markIn(app, 1).text, "sent: needs changes");
      assert.deepEqual(iconIdsIn(markIn(app, 1)), [MEANING_ICON["needs-changes"]]);
      for (const i of [2, 3]) assert.deepEqual(iconIdsIn(markIn(app, i)), [], `row ${i}: still unsent`);
    });
    await t.test("a revised verdict replaces the icon", async () => {
      const { app } = await openOne();
      await click(cardBtn(app, "1", "Approve"));
      await sleep();
      assert.deepEqual(iconIdsIn(markIn(app, 0)), [MEANING_ICON.approved]);
      typeInto(notesIn(cardFor(app, "1")), "the scope is too wide");
      await click(cardBtn(app, "1", "Needs changes"));
      await sleep();
      assert.equal(markIn(app, 0).text, "sent: needs changes");
      assert.deepEqual(iconIdsIn(markIn(app, 0)), [MEANING_ICON["needs-changes"]], "one icon, the new verdict's");
    });
  });

  // Adversarial where: the note count refreshes through setText, which drops an
  // icon placed inside it, so the icon is there on the first draw and gone after
  // the first keystroke; or the icon shows only when there is a note.
  test("icons: the note count keeps the note icon beside its words as the note is typed, emptied and blanked", async () => {
    const { app } = await openSet();
    const countIn = () => rowsIn(cardFor(app, "1"))[0].all().find((e) => /^(1 note|no note)$/.test(e.text.trim()));
    const rows = [
      ["before any note", null, "no note"],
      ["a note typed", "reword the title", "1 note"],
      ["the note emptied", "", "no note"],
      ["a whitespace-only note", "   ", "no note"],
    ];
    for (const [name, typed, word] of rows) {
      if (typed !== null) typeInto(rowNoteIn(cardFor(app, "1"), 0), typed);
      const count = countIn();
      assert.ok(count, `${name}: count missing`);
      assert.equal(count.text.trim(), word, name);
      assert.deepEqual(iconsBeside(count).map((e) => e.iconId), [MEANING_ICON.note], `${name}: the note icon, once`);
    }
  });
});

describe("icons: the plan board, the strip and the plain notes", () => {
  // Adversarial where: the legend keeps its colour dots only, shows one item
  // without an icon, or gives a state another state's icon (the lock on "intent
  // only").
  test("icons: each task-state legend item holds its state's icon beside its words", async () => {
    const { app, plugin } = await loaded({ [P24]: PLAN_24 });
    await openDoc(app, P24);
    await plugin.openViewPanel();
    await settle();
    const items = viewEl(app).querySelectorAll(".compass-legend-item");
    assert.equal(items.length, 4);
    for (const [status, meaning] of Object.entries(ICON_OF_STATUS)) {
      const word = MEANING_WORD[meaning];
      const item = items.find((i) => wordsOf(i).includes(word));
      assert.ok(item, `${status}: no legend item with "${word}"`);
      assert.deepEqual(iconIdsIn(item), [MEANING_ICON[meaning]], `${status}: its icon, once`);
    }
  });

  // Adversarial where: only some task rows get an icon (the first draw but not a
  // row of another status), the status cell shows an icon for the wrong state,
  // or the chip's word is replaced by the icon.
  test("icons: every task row's status cell holds its state's icon beside its state word", async () => {
    const { app, plugin } = await loaded({ [P24]: PLAN_24 });
    await openDoc(app, P24);
    await plugin.openViewPanel();
    await settle();
    const rows = taskRows(app);
    assert.deepEqual([...new Set(rows.map((r) => r.dataset.status))].sort(), ["done", "later", "ready", "waiting"], "fixture error: every state is on the board");
    for (const row of rows) {
      const cell = cellsOf(row)[3];
      const meaning = ICON_OF_STATUS[row.dataset.status];
      assert.deepEqual(iconIdsIn(cell), [MEANING_ICON[meaning]], `${row.dataset.id} (${row.dataset.status}): its icon, once`);
      const words = wordsOf(cell);
      assert.ok(words.includes(row.dataset.status) || words.includes(MEANING_WORD[meaning]), `${row.dataset.id}: a state word beside the icon, got "${words}"`);
    }
  });

  // Adversarial where: a stage draws no icon, draws another state's icon, loses
  // its name to the icon, or the "Waits on you" label has no icon; the states
  // covered are done, current, ready and the two that wait.
  test("icons: every pipeline stage holds an icon beside its name, and the waits label holds the waiting icon", async (t) => {
    const stages = (app) => pipeStages(app);
    // A stage that has begun, is waiting or is finished holds one icon; a stage
    // not yet started or not written holds at most one, and any it holds is a
    // registered Compass icon.
    const everyStageHasOne = (app) => {
      for (const s of stages(app)) {
        const ids = iconIdsIn(s);
        const required = ["done", "current", "ready", "waiting"].includes(s.dataset.state);
        assert.ok(required ? ids.length === 1 : ids.length <= 1, `${s.dataset.key} (${s.dataset.state}): ${ids.length} icons`);
        for (const id of ids) assert.ok(BUILT_ICONS.has(id), `${s.dataset.key}: ${id} is a registered compass icon`);
        assert.ok(wordsOf(s.querySelector(".compass-pipe-name")).length > 0, `${s.dataset.key}: its name stays`);
      }
    };
    const stateIcon = (app, key) => iconIdsIn(pipeStage(app, key));
    await t.test("done stages and a current build", async () => {
      const { app } = await stripView(SV_FILES, PS_SPEC);
      everyStageHasOne(app);
      for (const key of ["spec", "research", "plan"]) assert.deepEqual(stateIcon(app, key), [MEANING_ICON.done], key);
      assert.equal(pipeStage(app, "build").dataset.state, "current");
      assert.deepEqual(stateIcon(app, "build"), [MEANING_ICON.current]);
      const label = viewEl(app).querySelector(".compass-pipe-label");
      assert.equal(label.text, "Waits on you");
      assert.deepEqual(iconsBeside(label).map((e) => e.iconId), [MEANING_ICON["waiting-on-you"]]);
    });
    await t.test("a build that is ready", async () => {
      const files = { [PS_SPEC]: PS_SPEC_TEXT, [PS_PLAN]: psPlan("approved", psTasks([" ", " "])) };
      const { app } = await stripView(files, PS_SPEC);
      assert.equal(pipeStage(app, "build").dataset.state, "ready");
      everyStageHasOne(app);
      assert.deepEqual(stateIcon(app, "build"), [MEANING_ICON.ready]);
    });
    await t.test("a plan that waits for approval", async () => {
      const draft = PLAN_24.replace("status: approved", "status: draft");
      const { app } = await stripView({ ...SV_FILES, [PS_PLAN]: draft }, PS_SPEC);
      assert.equal(pipeStage(app, "plan").dataset.state, "waiting");
      assert.equal(pipeStage(app, "build").dataset.state, "todo");
      everyStageHasOne(app);
    });
  });

  // Adversarial where: the panel heading keeps its words only, or each refresh
  // adds another icon to it.
  test("icons: the review panel heading holds the waiting icon once, however many reviews arrive", async () => {
    const { app, plugin } = await loaded({
      "a.md": "x", "b.md": "y",
      "tmp/review/1.request.json": req("1", "a.md"), "tmp/review/2.request.json": req("2", "b.md"),
    });
    const heading = () => panelEl(app).querySelector(".compass-review-heading");
    await plugin.handler({ request: "tmp/review/1.request.json" });
    assert.equal(heading().text, "Reviews waiting on you");
    assert.deepEqual(iconsBeside(heading()).map((e) => e.iconId), [MEANING_ICON["waiting-on-you"]]);
    await plugin.handler({ request: "tmp/review/2.request.json" });
    assert.deepEqual(cardIds(app).sort(), ["1", "2"], "fixture error: two cards");
    assert.deepEqual(iconsBeside(heading()).map((e) => e.iconId), [MEANING_ICON["waiting-on-you"]]);
  });

  // Adversarial where: the "open a document" note or the "could not read every
  // decision" note keeps its words only, shows the other note's icon, or loses
  // the icon on the next draw of the panel.
  test("icons: the view panel's info note and warning note each hold their icon beside their words", async (t) => {
    const noteWith = (app, pattern) => viewEl(app).querySelectorAll(".compass-view-note").find((n) => pattern.test(n.text));
    await t.test("no document open: info", async () => {
      const { plugin, app } = await loaded({});
      await plugin.openViewPanel();
      await settle();
      const note = noteWith(app, /Open a document to see its view\./);
      assert.ok(note, "the note is drawn");
      assert.deepEqual(iconsBeside(note).map((e) => e.iconId), [MEANING_ICON.info]);
    });
    await t.test("a spec whose decisions could not all be read: warning", async () => {
      const text = "---\ntype: spec\n---\n# S\n\n## Problem\nSee D-03 in the old spec.\n";
      const { app, plugin } = await loaded({ [SP]: text });
      await openDoc(app, SP);
      await plugin.openViewPanel();
      await settle();
      const note = noteWith(app, /could not read every decision/);
      assert.ok(note, "the note is drawn");
      assert.deepEqual(iconsBeside(note).map((e) => e.iconId), [MEANING_ICON.warning]);
    });
  });
});

describe("icons: every icon is hidden from screen readers and sits beside words", () => {
  // Adversarial where: an icon beside a word is read out by a screen reader (no
  // aria-hidden), the aria-hidden sits on an element that also holds the word
  // and hides it, an icon stands with no word around it, an unregistered id is
  // drawn, or a surface draws no icon at all and the checks pass on nothing.
  test("icons: on the card, the plan board, the choices, the decisions, the strip and the notes", async (t) => {
    const surfaces = [
      ["a several-file card after two verdicts", async () => {
        const { app } = await openSet();
        await decide(app, 0, "Approve");
        typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
        await decide(app, 1, "Needs changes");
        return cardFor(app, "1");
      }],
      ["the review panel with a pending review", async () => {
        const { app } = await openSet();
        return panelEl(app);
      }],
      ["a plan board with its choices", async () => (viewEl((await pendingPlan("review-first")).app))],
      ["a spec with decisions under review", async () => (viewEl((await pendingDoc("review-first", SP, CALLOUT)).app))],
      ["a spec with its strip", async () => (viewEl((await stripView(SV_FILES, PS_SPEC)).app))],
      ["the view panel with no document", async () => {
        const { plugin, app } = await loaded({});
        await plugin.openViewPanel();
        await settle();
        return viewEl(app);
      }],
    ];
    for (const [name, build] of surfaces) {
      await t.test(name, async () => {
        freshIcons();
        const root = await build();
        const icons = iconsIn(root);
        assert.ok(icons.length > 0, "the surface draws icons");
        for (const icon of icons) {
          assert.ok(BUILT_ICONS.has(icon.iconId), `${icon.iconId} is a registered compass icon`);
          assert.ok(hiddenFromReaders(icon), `${icon.iconId}: hidden from screen readers without hiding a word`);
          assert.ok(wordAround(icon), `${icon.iconId}: a word beside it`);
        }
        for (const { id } of iconState.set) assert.ok(BUILT_ICONS.has(id), `${id} passed to setIcon is a registered compass icon`);
      });
    }
  });
});

// ---- icons adversarial: the add-on under an Obsidian that lacks the icon calls,
// repeated drawing, registration across reloads, and the files the icons live in ----

const { spawnSync } = require("node:child_process");

const MAIN_PATH = path.join(__dirname, "..", "compass-review", "main.js");
const STYLES_TEXT = fs.readFileSync(path.join(__dirname, "..", "compass-review", "styles.css"), "utf8");
const OUTSIDE_REGION = ICON_SOURCE.replace(ICON_REGION, "");

// The add-on's main.js loaded again against an `obsidian` module whose members
// are replaced by `overrides`; a member set to undefined is absent.
function loadMainWith(overrides) {
  const savedMain = require.cache[MAIN_PATH];
  const savedExports = require.cache.obsidian.exports;
  const replaced = { ...savedExports, ...overrides };
  for (const k of Object.keys(overrides)) if (overrides[k] === undefined) delete replaced[k];
  try {
    delete require.cache[MAIN_PATH];
    require.cache.obsidian.exports = replaced;
    return require(MAIN_PATH);
  } finally {
    require.cache.obsidian.exports = savedExports;
    require.cache[MAIN_PATH] = savedMain;
  }
}

// Surfaces that draw icons, each built from nothing.
const ICON_SURFACES = [
  ["a several-file card after two verdicts", async () => {
    const { app } = await openSet();
    await decide(app, 0, "Approve");
    typeInto(rowNoteIn(cardFor(app, "1"), 1), "reorder");
    await decide(app, 1, "Needs changes");
    return cardFor(app, "1");
  }],
  ["a one-file card", async () => cardFor((await openOne()).app, "1")],
  ["the review panel with a pending review", async () => panelEl((await openSet()).app)],
  ["a plan board with its choices", async () => viewEl((await pendingPlan("review-first")).app)],
  ["a spec with decisions under review", async () => viewEl((await pendingDoc("review-first", SP, CALLOUT)).app)],
  ["a spec with its strip", async () => viewEl((await stripView(SV_FILES, PS_SPEC)).app)],
  ["the view panel with no document", async () => {
    const { plugin, app } = await loaded({});
    await plugin.openViewPanel();
    await settle();
    return viewEl(app);
  }],
];

// Adversarial where: an Obsidian without `addIcon` or `setIcon`, or one whose
// call throws, aborts the add-on's load or the drawing of a card, a board or a
// decision, so the words and buttons that carry the meaning never appear.
describe("icons adversarial: an Obsidian whose icon calls are missing or throw", () => {
  const rows = [
    ["addIcon is missing", { addIcon: undefined }],
    ["addIcon throws", { addIcon() { throw new Error("addIcon unavailable"); } }],
    ["setIcon is missing", { setIcon: undefined }],
    ["setIcon throws", { setIcon() { throw new Error("setIcon unavailable"); } }],
  ];
  for (const [name, overrides] of rows) {
    test(`icons adversarial: ${name}, the add-on loads and every word and button still works`, async (t) => {
      const Old = loadMainWith(overrides);
      const start = async (files) => {
        const app = makeApp(files);
        const plugin = new Old(app);
        await plugin.onload();
        return { app, plugin };
      };
      await t.test("onload completes and both views and the ribbon are registered", async () => {
        const { app, plugin } = await start({});
        assert.equal(typeof app.viewFactories["compass-review-panel"], "function");
        assert.equal(typeof app.viewFactories[VIEW_TYPE], "function");
        assert.equal((plugin.ribbons || []).length, 1);
      });
      await t.test("a review card keeps its heading, words, count and working verdict button", async () => {
        const { app, plugin } = await start({ "a.md": "x", "tmp/review/1.request.json": req("1", "a.md", { revisable: true }) });
        await plugin.handler({ request: "tmp/review/1.request.json" });
        assert.equal(panelEl(app).querySelector(".compass-review-heading").text, "Reviews waiting on you");
        const card = cardFor(app, "1");
        assert.ok(card, "the card is drawn");
        assert.match(textOf(card), /no note/);
        const approve = button(card, "Approve");
        assert.ok(button(card, "Needs changes"), "Needs changes is drawn");
        assert.ok(approve, "Approve is drawn");
        await click(approve);
        await sleep();
        assert.ok(app.store.has("tmp/review/1.verdict.json"), "the verdict is written");
        assert.match(textOf(card), /sent: approved/);
      });
      await t.test("a plan board keeps its legend words and every task's state word", async () => {
        const { app, plugin } = await start({ [P24]: PLAN_24 });
        await openDoc(app, P24);
        await plugin.openViewPanel();
        await settle();
        const legend = viewEl(app).querySelectorAll(".compass-legend-item").map((i) => wordsOf(i));
        assert.deepEqual(legend, ["done", "ready to build", "waiting on another task", "intent only"]);
        const rowsOut = taskRows(app);
        assert.ok(rowsOut.length > 0, "task rows are drawn");
        for (const row of rowsOut) assert.match(wordsOf(cellsOf(row)[3]), new RegExp(row.dataset.status));
      });
      await t.test("a decision card keeps Agree and Change working", async () => {
        const request = "tmp/review/1.request.json";
        const { app, plugin } = await start({ [SP]: CALLOUT, [request]: req("1", SP) });
        await plugin.handler({ request });
        await plugin.openViewPanel();
        await openDoc(app, SP);
        await settle();
        const cards = decisionCards(app);
        assert.ok(cards.length >= 2, "decision cards are drawn");
        await click(button(cards[0], "Agree"));
        assert.match(cards[0].cls, /is-agree/);
        assert.ok(button(cards[1], "Change"), "Change is drawn");
      });
    });
  }
});

// Adversarial where: `setIcon` empties its element, so a call site that hands it
// the button, the heading, the count or the chip (instead of a span of its own)
// wipes the word; the element handed in must hold no text and no children.
describe("icons adversarial: setIcon is only ever handed an empty element", () => {
  test("icons adversarial: on every surface, each setIcon call lands on an element with no text and no children", async (t) => {
    for (const [name, build] of ICON_SURFACES) {
      await t.test(name, async () => {
        freshIcons();
        await build();
        assert.ok(iconState.set.length > 0, "the surface calls setIcon");
        for (const { id, before } of iconState.set) {
          assert.deepEqual(before, { text: "", children: 0 }, `${id}: the element held content when setIcon emptied it`);
        }
      });
    }
  });
});

// Adversarial where: the host of an icon loses its word or its click handler
// (the icon replaces the button's text), a button gains an accessible name of
// its own, or an icon is a tab stop or carries a name a screen reader announces.
describe("icons adversarial: the accessible surface of an icon and its host", () => {
  test("icons adversarial: a verdict button's accessible name is its word and its handler survives the icon", async (t) => {
    const verdicts = ["Approve", "Needs changes"];
    const check = (btn, word) => {
      assert.ok(btn, `${word}: the button is drawn`);
      assert.equal(wordsOf(btn), word, "the whole subtree reads as the word, nothing more");
      assert.equal(btn.getAttribute("aria-label"), null, `${word}: no aria-label added`);
      assert.equal(btn.getAttribute("aria-labelledby"), null, `${word}: no aria-labelledby added`);
      assert.ok(typeof btn.onclick === "function" || (btn.handlers.click || []).length > 0, `${word}: still clickable`);
      assert.ok(iconsIn(btn).length >= 1, `${word}: an icon is drawn`);
    };
    await t.test("the card", async () => {
      const { app } = await openOne();
      for (const w of verdicts) check(cardBtn(app, "1", w), w);
    });
    await t.test("the rows and Approve all", async () => {
      const { app } = await openSet();
      check(cardBtn(app, "1", "Approve all"), "Approve all");
      for (let i = 0; i < SET.length; i++) for (const w of verdicts) check(rowButton(app, i, w), w);
    });
    await t.test("decisions and plan choices", async () => {
      const dec = await pendingDoc("review-first", SP, CALLOUT);
      for (const c of decisionCards(dec.app)) for (const w of ["Agree", "Change"]) check(button(c, w), w);
      const plan = await pendingPlan("review-first");
      for (const r of choiceRows(plan.app)) for (const w of ["Agree", "Change"]) check(button(r, w), w);
    });
    await t.test("a click still reaches the handler after the buttons were drawn with icons", async () => {
      const { app } = await openOne();
      await click(cardBtn(app, "1", "Approve"));
      await sleep();
      assert.equal(verdictOf(app, "tmp/review/1.verdict.json").verdict, "approved");
    });
  });

  test("icons adversarial: every icon element is aria-hidden itself, is no tab stop, has no name, and holds no handler", async (t) => {
    for (const [name, build] of ICON_SURFACES) {
      await t.test(name, async () => {
        const root = await build();
        const icons = iconsIn(root);
        assert.ok(icons.length > 0, "the surface draws icons");
        for (const icon of icons) {
          const label = `${icon.iconId} in <${icon.parent && icon.parent.tag}> "${icon.parent && icon.parent.text}"`;
          assert.equal(icon.getAttribute("aria-hidden"), "true", `${label}: aria-hidden on the icon element`);
          assert.equal(wordsOf(icon), "", `${label}: the icon holds no words`);
          assert.ok(!["button", "a", "input", "textarea"].includes(icon.tag), `${label}: <${icon.tag}> can take focus`);
          const tab = icon.getAttribute("tabindex");
          assert.ok(tab === null || Number(tab) < 0, `${label}: tabindex ${tab}`);
          for (const attr of ["aria-label", "aria-labelledby", "title", "role"]) assert.equal(icon.getAttribute(attr), null, `${label}: ${attr} would be announced`);
          assert.equal(icon.onclick, null, `${label}: no click handler`);
          assert.deepEqual(Object.keys(icon.handlers), [], `${label}: no event handlers`);
        }
      });
    }
  });
});

// Adversarial where: a refresh redraws a host with `setText` (which drops the
// icon inside) and adds the icon again with no guard, so the count, the sent
// mark, the heading or a board gains an icon per refresh, or loses the one it had.
describe("icons adversarial: repeated drawing neither duplicates nor drops an icon", () => {
  test("icons adversarial: the note count and the sent mark hold one icon and their words through 40 refreshes", async () => {
    const { app } = await openSet();
    const card = () => cardFor(app, "1");
    const countOf = () => rowsIn(card())[0].all().find((e) => /^(1 note|no note)$/.test(e.text.trim()));
    const markOf0 = () => rowsIn(card())[0].querySelector(".compass-review-row-sent");
    await decide(app, 0, "Approve");
    for (let i = 0; i < 40; i++) {
      typeInto(rowNoteIn(card(), 0), i % 2 ? "" : `edit ${i}`);
      assert.equal(countOf().text.trim(), i % 2 ? "no note" : "1 note", `refresh ${i}: the count's word`);
      assert.deepEqual(iconIdsIn(countOf()), [MEANING_ICON.note], `refresh ${i}: the count's icon, once`);
      assert.equal(markOf0().text, "sent: approved", `refresh ${i}: the mark's word`);
      assert.deepEqual(iconIdsIn(markOf0()), [MEANING_ICON.approved], `refresh ${i}: the mark's icon, once`);
    }
  });

  test("icons adversarial: the panel heading keeps its text and one icon through 25 reviews, a close and 10 layout changes", async () => {
    const files = { "tmp/review/9.request.json": req("9", "z.md"), "z.md": "z" };
    for (let i = 1; i <= 25; i++) { files[`f${i}.md`] = "x"; files[`tmp/review/${i}.request.json`] = req(String(i), `f${i}.md`); }
    const { app, plugin } = await loaded(files);
    const heading = () => panelEl(app).querySelector(".compass-review-heading");
    for (let i = 1; i <= 25; i++) {
      await plugin.handler({ request: `tmp/review/${i}.request.json` });
      assert.equal(heading().text, "Reviews waiting on you", `after review ${i}: the heading text`);
      assert.deepEqual(iconsIn(heading()).map((e) => e.iconId), [MEANING_ICON["waiting-on-you"]], `after review ${i}: one icon`);
    }
    assert.equal(cardIds(app).length, 25);
    for (let i = 0; i < 10; i++) { app.wsListeners["layout-change"](); await sleep(); }
    assert.equal(iconsIn(heading()).length, 1, "after layout changes: one icon");
    assert.equal(heading().text, "Reviews waiting on you");
  });

  test("icons adversarial: the plan board and the strip draw the same icons after the document is opened 10 more times", async () => {
    const { app } = await stripView(SV_FILES, PS_SPEC);
    const shape = () => viewEl(app).all().filter((e) => e.iconId !== undefined).map((e) => `${e.iconId}@${e.parent.cls}`);
    const first = shape();
    assert.ok(first.length >= 4, "fixture error: the strip draws icons");
    for (let i = 0; i < 10; i++) await openDoc(app, PS_SPEC);
    assert.deepEqual(shape(), first);
    const plan = await loaded({ [P24]: PLAN_24 });
    await openDoc(plan.app, P24);
    await plan.plugin.openViewPanel();
    await settle();
    const planShape = () => viewEl(plan.app).all().filter((e) => e.iconId !== undefined).length;
    const planFirst = planShape();
    assert.ok(planFirst > 4, "fixture error: the board draws icons");
    for (let i = 0; i < 10; i++) { await plan.app.listeners.modify(mdFile(P24)); await openDoc(plan.app, P24); }
    assert.equal(planShape(), planFirst);
    for (const item of viewEl(plan.app).querySelectorAll(".compass-legend-item")) assert.equal(iconsIn(item).length, 1, wordsOf(item));
  });

  // Adversarial where: the status cell is drawn per row with its own call to
  // setIcon, so 200 rows make 200 calls and no more, and a row never holds two
  // icons nor loses its word.
  test("icons adversarial: 200 task rows draw one icon each, with one setIcon call each", async () => {
    const lines = Array.from({ length: 200 }, (_, i) => {
      const n = i + 1;
      const mark = n % 3 === 0 ? "x" : " ";
      return `- [${mark}] TASK-${n}: work ${n} - complexity: S, depends_on: ${n % 2 ? "none" : `TASK-${n - 1}`}`;
    });
    const { app, plugin } = await loaded({ [PS_PLAN]: psPlan("approved", lines), [PS_SPEC]: PS_SPEC_TEXT });
    await openDoc(app, PS_PLAN);
    freshIcons();
    await plugin.openViewPanel();
    await settle();
    const rowsOut = taskRows(app);
    assert.equal(rowsOut.length, 200);
    for (const row of rowsOut) {
      const own = iconState.set.filter((c) => row.contains(c.el));
      assert.equal(own.length, 1, `${row.dataset.id}: setIcon calls`);
      assert.deepEqual(iconsIn(row).map((e) => e.iconId), [own[0].id]);
      assert.ok(wordsOf(cellsOf(row)[3]).includes(row.dataset.status), `${row.dataset.id}: the state word stays`);
    }
    assert.ok(iconState.set.length <= 200 + 8, `${iconState.set.length} setIcon calls for 200 rows`);
  });
});

// Adversarial where: the add-on registers icons in a loop that runs more than
// once per load, or the ribbon button is added twice, or a second load after an
// unload fails on the first load's leftovers.
describe("icons adversarial: registration across unload and reload", () => {
  test("icons adversarial: three loads on one app each register every icon once and one ribbon button, and unload cleanly", async () => {
    const app = makeApp({});
    freshIcons();
    const loads = [];
    for (let i = 0; i < 3; i++) {
      const from = iconState.added.length;
      const plugin = new CompassReview(app);
      await plugin.onload();
      loads.push({ plugin, ids: iconState.added.slice(from).map((a) => a.id) });
      plugin.onunload();
    }
    for (const { plugin, ids } of loads) {
      assert.deepEqual([...ids].sort(), [...BUILT_ICONS.keys()].sort(), "each id once in this load");
      assert.equal((plugin.ribbons || []).length, 1, "one ribbon button");
      assert.equal(plugin.ribbons[0].icon, MEANING_ICON.view);
    }
  });

  test("icons adversarial: a reload through the plugin manager registers the icons again, once, and draws a card with them", async () => {
    const store = { [MANIFEST_PATH]: JSON.stringify({ id: PLUGIN_ID, version: "0.9.0" }), "a.md": "x", "tmp/review/1.request.json": req("1", "a.md") };
    const app = makeApp(store);
    const first = new CompassReview(app);
    app.plugins.instance = first;
    await first.onload();
    freshIcons();
    await app.plugins.disablePlugin(PLUGIN_ID);
    await app.plugins.enablePlugin(PLUGIN_ID);
    const next = app.plugins.instance;
    assert.notEqual(next, first);
    assert.deepEqual(iconState.added.map((a) => a.id).sort(), [...BUILT_ICONS.keys()].sort());
    assert.equal((next.ribbons || []).length, 1);
    await next.handler({ request: "tmp/review/1.request.json" });
    assert.deepEqual(iconIdsIn(cardBtn(app, "1", "Approve")), [MEANING_ICON.approved]);
  });
});

// Adversarial where: one call site names an Obsidian built-in icon (a literal,
// a constant, a command's `icon:`, a view's `getIcon`), so a theme or an Obsidian
// update that changes that icon changes Compass's.
describe("icons adversarial: no icon call names an Obsidian built-in id", () => {
  // The top-level arguments of the call that opens at `open` (the index of its parenthesis).
  function argsOf(text, open) {
    const out = [];
    let depth = 0;
    let quote = null;
    let from = open + 1;
    for (let i = open; i < text.length; i++) {
      const c = text[i];
      if (quote) { if (c === "\\") i++; else if (c === quote) quote = null; continue; }
      if (c === '"' || c === "'" || c === "`") quote = c;
      else if ("([{".includes(c)) depth++;
      else if (")]}".includes(c)) { depth--; if (depth === 0) { out.push(text.slice(from, i).trim()); break; } }
      else if (c === "," && depth === 1) { out.push(text.slice(from, i).trim()); from = i + 1; }
    }
    return out;
  }
  const iconMap = (name) => {
    const m = new RegExp(`const ${name} = \\{([\\s\\S]*?)\\};`).exec(OUTSIDE_REGION);
    assert.ok(m, `${name} is declared`);
    return [...m[1].matchAll(/(\w+):\s*([^,\n]+?),?\s*$/gm)].map((x) => [x[1], x[2].trim()]);
  };
  const iconNames = () => Object.fromEntries(iconMap("ICON").map(([k, v]) => [k, JSON.parse(v)]));

  test("icons adversarial: every id in the constants and at each call site is a registered compass- id", () => {
    const names = iconNames();
    assert.ok(Object.keys(names).length >= 13, "fixture error: the ICON constants");
    for (const [key, id] of Object.entries(names)) assert.ok(BUILT_ICONS.has(id), `ICON.${key} = ${id} is not in the generated region`);
    for (const group of ["STATUS_ICON", "STAGE_ICON"]) {
      for (const [state, ref] of iconMap(group).filter(([, v]) => v)) {
        const m = /^ICON\.(\w+)$/.exec(ref.replace(/\s*\}$/, ""));
        assert.ok(m && names[m[1]], `${group}.${state} = ${ref} is not an ICON constant`);
      }
    }
    const literal = (arg) => (/^["'`]/.test(arg) ? arg.slice(1, -1) : null);
    const checked = [];
    for (const m of OUTSIDE_REGION.matchAll(/\b(setIcon|addRibbonIcon)\(/g)) {
      const args = argsOf(OUTSIDE_REGION, m.index + m[0].length - 1);
      const idArg = m[1] === "setIcon" ? args[1] : args[0];
      checked.push(idArg);
      const lit = literal(idArg);
      if (lit !== null) assert.ok(BUILT_ICONS.has(lit), `${m[1]}(${idArg}): not a generated compass id`);
      const ref = /^ICON\.(\w+)$/.exec(idArg);
      if (ref) assert.ok(names[ref[1]], `${m[1]}(${idArg}): not an ICON constant`);
    }
    assert.ok(checked.length >= 2, "fixture error: setIcon and addRibbonIcon calls found");
    for (const m of OUTSIDE_REGION.matchAll(/\bicon:\s*("[^"]*"|`[^`]*`|[\w.]+)/g)) {
      const v = m[1];
      assert.ok(/^"compass-/.test(v) || /^ICON\./.test(v), `icon: ${v} names no compass id`);
    }
    const getters = [...OUTSIDE_REGION.matchAll(/getIcon\(\)\s*\{\s*return\s+([^;]+);/g)].map((m) => m[1].trim());
    assert.equal(getters.length, 2, "both views have a getIcon");
    for (const g of getters) assert.ok(/^ICON\.\w+$/.test(g) && names[g.slice(5)] || BUILT_ICONS.has(g.replace(/"/g, "")), `getIcon returns ${g}`);
    assert.doesNotMatch(OUTSIDE_REGION, /["'`](?:lucide-[a-z0-9-]+|check-circle|layout-dashboard)["'`]/, "a built-in id appears as a string");
  });

  test("icons adversarial: at run time every id asked of setIcon, the ribbon and the two views is a registered compass- id", async () => {
    freshIcons();
    const seen = new Set();
    for (const [, build] of ICON_SURFACES) await build();
    for (const { id } of iconState.set) seen.add(id);
    const { app, plugin } = await loaded({});
    for (const r of plugin.ribbons) seen.add(r.icon);
    seen.add(app.viewFactories["compass-review-panel"]({ app }).getIcon());
    seen.add(app.viewFactories[VIEW_TYPE]({ app }).getIcon());
    assert.ok(seen.size >= 10, `fixture error: ${seen.size} distinct ids seen`);
    for (const id of seen) assert.ok(BUILT_ICONS.has(id), `${id} is not in the generated region`);
    assert.ok(![...seen].some((id) => !id.startsWith("compass-")), "no id outside the compass- namespace");
  });
});

// Adversarial where: the generated region of main.js was edited by hand or
// built from an older icon folder, carries a fixed colour, loses a marker, or is
// registered from a loop that skips an entry the loader of these tests cannot see.
describe("icons adversarial: the generated region of main.js", () => {
  const python = spawnSync("python", ["--version"]).error ? null : "python";
  test("icons adversarial: `compass icons build --check` finds main.js identical to the icon folder", { skip: !python && "python is not on PATH" }, () => {
    const root = path.join(__dirname, "..", "..", "..");
    const r = spawnSync(python, [path.join(root, "plugin", "cli", "compass"), "icons", "build", "--check"], { cwd: root, encoding: "utf8" });
    assert.equal(r.status, 0, `${r.stdout}${r.stderr}`);
  });

  test("icons adversarial: one begin and one end marker, every entry parsed, and no body carries a fixed colour", () => {
    assert.equal((ICON_SOURCE.match(/\/\/ BEGIN COMPASS ICONS/g) || []).length, 1);
    assert.equal((ICON_SOURCE.match(/\/\/ END COMPASS ICONS/g) || []).length, 1);
    const entries = (ICON_REGION.match(/^ {2}"compass-/gm) || []).length;
    assert.equal(BUILT_ICONS.size, entries, "an entry of the region is not read by the loader");
    assert.match(ICON_REGION, /Lucide Icons and Contributors/, "the licence travels with the drawings");
    for (const [id, body] of BUILT_ICONS) {
      for (const m of body.matchAll(/\b(?:fill|stroke|color|stop-color)\s*[=:]\s*"?([^"\s;>]+)/g)) {
        assert.ok(["none", "currentColor"].includes(m[1]) || m[1].startsWith("var("), `${id}: fixed colour ${m[1]}`);
      }
      assert.doesNotMatch(body, /#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/, `${id}: a colour literal`);
      assert.match(body, /stroke="currentColor"/, `${id}: takes the text colour`);
    }
  });
});

// Adversarial where: the icon rules fix a colour or a pixel size, let a long
// word squeeze the icon to nothing, place its gap on a physical side that is the
// wrong side in right-to-left text.
describe("icons adversarial: the stylesheet of the icons", () => {
  const rules = [...STYLES_TEXT.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => ({ selector: m[1].trim(), body: m[2] }));
  const iconRules = rules.filter((r) => /\.compass-icon\b/.test(r.selector));
  const decls = (rs) => rs.flatMap((r) => r.body.split(";").map((d) => d.trim()).filter(Boolean).map((d) => {
    const i = d.indexOf(":");
    return { selector: r.selector, prop: d.slice(0, i).trim(), value: d.slice(i + 1).trim() };
  }));

  test("icons adversarial: the icon is sized and coloured from Obsidian's variables, with no fixed colour", () => {
    assert.ok(iconRules.length >= 2, "fixture error: icon rules");
    const all = decls(iconRules);
    const svg = decls(rules.filter((r) => /\.compass-icon\s+\.svg-icon/.test(r.selector)));
    for (const prop of ["width", "height"]) {
      const d = svg.find((x) => x.prop === prop);
      assert.ok(d && /^var\(--icon-[a-z-]+\)$/.test(d.value), `.svg-icon ${prop}: ${d && d.value}`);
    }
    for (const d of all.filter((x) => /^(color|fill|stroke|background|background-color|border-color)$/.test(x.prop))) {
      assert.ok(/^(inherit|currentColor|none|transparent)$/.test(d.value) || /^var\(--[a-z-]+\)$/.test(d.value), `${d.selector} { ${d.prop}: ${d.value} }`);
    }
    for (const d of all) assert.doesNotMatch(d.value, /#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/, `${d.selector} { ${d.prop}: ${d.value} }`);
  });

  test("icons adversarial: the icon keeps its size beside a long word and its gap sits on the logical side", async (t) => {
    const all = decls(iconRules);
    await t.test("it does not shrink", () => {
      const base = all.filter((d) => d.selector === ".compass-icon" || /^\.compass-icon\s+\.svg-icon$/.test(d.selector));
      const fixed = base.some((d) => (d.prop === "flex" && /^(none|0 0 auto)$/.test(d.value)) || (d.prop === "flex-shrink" && d.value === "0"));
      assert.ok(fixed, "neither .compass-icon nor its svg sets flex: none or flex-shrink: 0");
    });
    await t.test("its gap is not on a physical side", () => {
      const physical = all.filter((d) => /^(margin|padding)-(left|right)$|^(left|right)$/.test(d.prop));
      assert.deepEqual(physical.map((d) => `${d.selector} ${d.prop}`), [], "a physical side is the wrong side in right-to-left text");
    });
  });

  test("icons adversarial: the status icon colours cover every status the add-on draws", () => {
    const label = /const STATUS_LABEL = \{([\s\S]*?)\};/.exec(ICON_SOURCE);
    assert.ok(label, "fixture error: STATUS_LABEL");
    const used = [...label[1].matchAll(/(\w+):/g)].map((m) => m[1]);
    assert.ok(used.length, "fixture error: no status in STATUS_LABEL");
    const coloured = new Set(iconRules.map((r) => /\.compass-icon\.is-(\w+)/.exec(r.selector)).filter(Boolean).map((m) => m[1]));
    for (const s of used) assert.ok(coloured.has(s) || s === "done", `no colour rule for a ${s} icon`);
  });
});

// Adversarial where: an icon is added to a state that must stay words (the
// confidence chips, the read mark, the added and removed lines of a diff) because
// a shared helper draws one for every state it is handed.
describe("icons adversarial: states that keep words only get no icon", () => {
  test("icons adversarial: confidence filters and finding rows, the read mark, and the changed lines draw no icon", async (t) => {
    await t.test("research view: bars, filters and rows", async () => {
      const { app, plugin } = await loaded({ [RP]: SMALL_RESEARCH });
      await openDoc(app, RP);
      await plugin.openViewPanel();
      await settle();
      assert.ok(confBtn(app, "high"), "fixture error: the filters are drawn");
      assert.deepEqual(iconsIn(viewEl(app)), []);
    });
    await t.test("review row: read and unread marks", async () => {
      const { app } = await openSet();
      const marksOut = rowsIn(cardFor(app, "1")).map((r) => r.all().find((x) => x.text === "read" || x.text === "unread"));
      assert.ok(marksOut.every(Boolean), "fixture error: every row has a mark");
      for (const m of marksOut) assert.deepEqual(iconsIn(m), []);
      await goToRow(app, 1);
      const after = rowsIn(cardFor(app, "1")).map((r) => r.all().find((x) => x.text === "read" || x.text === "unread"));
      assert.ok(after.some((m) => m.text === "read"), "fixture error: a row was read");
      for (const m of after) assert.deepEqual(iconsIn(m), []);
    });
    await t.test("changed lines of a saved diff", async () => {
      const diff = replDiff(SPEC_REL, SPEC_CHANGED_OLD, SPEC_CHANGED_NEW);
      const { app } = await viewWith({
        [SPEC_A]: joined(SPEC_CHANGED_NEW), ...reviewFiles("1", SPEC_A), [`${REVIEW_DIR}/1.changes.diff`]: diff,
      }, SPEC_A);
      const section = sectionsIn(app)[0];
      assert.ok(section, "fixture error: the changes are drawn");
      assert.ok(section.querySelectorAll(".compass-change-row").length > 0);
      assert.deepEqual(iconsIn(section), []);
    });
  });
});

// ---- the page beside its record: the frame, the note layer and the notes files ----
//
// A review that lists a record and the page built from it (`<stem>.html`) shows
// the page in an `iframe` inside the review panel once the walk reaches it, and
// the view panel shows a record's same-name page at its top. The frame holds
// `srcdoc` (the page, the layer source read from the plugin folder's
// `notes.js`, and the state of the page's notes file), a `sandbox` of
// `allow-scripts` without `allow-same-origin`, and no `src`.
//
// Contract these tests fix:
//   - The page is the listed document at position `i`; its notes live in
//     `<id>.notes.<i>.json` and a send it makes in `<id>.send.<n>.json`, both
//     naming the page as `file` and `i` as `index`.
//   - A message from the frame arrives as a `message` event on the host window
//     whose `source` is the frame's `contentWindow`; its `data` is the layer's
//     message itself (`{ type: "notes", rev, notes }`, `{ type: "send", n, at,
//     notes }`, `{ type: "draft", note, text }`, `{ type: "tour", seen, round }`,
//     `{ type: "move-accepted", note, card_id }`). The host answers with the
//     frame's `contentWindow.postMessage(message, "*")`.
//   - The draft is stored as the notes file's `draft` and `draft_note`.
//   - A tour the page reports started is stored under a key naming `seen`.
//   - `notes.js` is read from `<plugin dir>/notes.js` through the vault adapter,
//     and the adapter's `rename(from, to)` renames over an existing file.
// A fixture page built by `compass deck build` is `fixtures/deck-page.html`.

const PG_DIR = "tmp/review";
const PG_REC = "specs/probe.md";
const PG_PAGE = "specs/probe.html";
const PG_NOTES = `${PG_DIR}/1.notes.1.json`;
const PG_LAYER_MARK = "NOTE-LAYER-SOURCE-7c1";
const PG_LAYER = `/* ${PG_LAYER_MARK} */\nwindow.CompassNotes = window.CompassNotes || {};\n`;
const PG_DECK = fs.readFileSync(path.join(__dirname, "fixtures", "deck-page.html"), "utf8").replace(/\r\n/g, "\n");
const PG_CARD_IDS = ["c-overview", "c-question", "c-finding", "c-idea", "c-sources"];
// Names the command line reads as a review's own files; a temporary file must never carry one.
const PG_REVIEW_NAME = /\.(notes|send)\.\d+\.json$|\.verdict(\.\d+)?\.json$|\.revision\.\d+\.\d+\.json$|\.request\.json$|\.closed$|\.taken$/;

const pgErrors = [];
const pgAt = (minute) => `2026-03-04T10:${String(minute).padStart(2, "0")}:00.000+00:00`;
const pgMsg = (author, minute, text) => ({ author, at: pgAt(minute), text });
const pgNote = (id, over = {}) => ({
  id, kind: "note",
  anchor: { card_id: "c-finding", card: "Findings", quote: "400 files in 12 seconds" },
  resolved: false, deleted: false,
  messages: [pgMsg("human", 0, `words of ${id}`)],
  ...over,
});
const pgBody = (notes, over = {}) => ({ id: "1", index: 1, file: PG_PAGE, notes, draft: "", status: null, tour: [], ...over });
const pgSeed = (body, at = PG_NOTES) => ({ [at]: JSON.stringify(body, null, 2) });
const pgRead = (app, at = PG_NOTES) => JSON.parse(app.store.get(at));
const pgIds = (body) => body.notes.map((n) => n.id);
const pgNotesMsg = (rev, notes) => ({ type: "notes", rev, notes });
const pgNotesFile = (at) => ({ path: at, basename: path.posix.basename(at, ".json"), extension: "json" });

const pgSleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function pgQuiet() { for (let i = 0; i < 12; i++) await sleep(); await pgSleep(25); }
async function pgUntil(pred, what, ms = 2000) {
  const end = Date.now() + ms;
  for (;;) {
    const v = await pred();
    if (v) return v;
    if (Date.now() > end) assert.fail(`timed out waiting for ${what}`);
    await pgSleep(5);
  }
}
const pgFresh = () => {
  pageState.listeners.message.length = 0;
  pageState.posts.length = 0;
  pageState.onPost = null;
  pageState.store = null;
  pgErrors.length = 0;
};
const pgFrameIn = (root) => (root ? root.all().find((e) => e.tag === "iframe") || null : null);
const pgFramesIn = (root) => (root ? root.all().filter((e) => e.tag === "iframe") : []);
const pgAttr = (el, name) => (name in el.attrs ? el.attrs[name] : el[name]);
const pgDoc = (frame) => pgAttr(frame, "srcdoc");
const pgPosted = (frame, type) => frame.contentWindow.posted.filter((p) => p.message && p.message.type === type);
const pgSavedRevs = (frame) => pgPosted(frame, "saved").map((p) => p.message.rev);

// A message event delivered to every `message` listener of the host window.
async function pgDeliver(frame, data, over = {}) {
  const event = { data, source: frame.contentWindow, origin: "null", ...over };
  for (const fn of [...pageState.listeners.message]) {
    try { await fn(event); } catch (e) { pgErrors.push(e); }
  }
}
async function pgFromFrame(frame, data, over) { await pgDeliver(frame, data, over); await pgQuiet(); }
async function pgLoad(frame) {
  for (const fn of frame.handlers.load || []) await fn({ target: frame });
  if (typeof frame.onload === "function") await frame.onload({ target: frame });
}

// The vault adapter's writes, renames and removals in order, and every value
// the store was given. `rename(from, to)` moves the file over any file at `to`.
function pgTrack(app) {
  const ad = app.vault.adapter;
  const store = app.store;
  const ops = [];
  const history = [];
  const realSet = store.set.bind(store);
  store.set = (k, v) => { history.push({ path: k, data: v }); return realSet(k, v); };
  const realWrite = ad.write;
  ad.write = async (p, d) => { ops.push({ op: "write", path: p }); return realWrite.call(ad, p, d); };
  ad.rename = async (from, to) => {
    ops.push({ op: "rename", from, to });
    if (!store.has(from)) throw new Error(`ENOENT ${from}`);
    store.set(to, store.get(from));
    store.delete(from);
  };
  const realRemove = ad.remove;
  ad.remove = async (p) => { ops.push({ op: "remove", path: p }); return realRemove.call(ad, p); };
  pageState.store = store;
  pageState.onPost = (entry) => { entry.store = new Map(store); };
  return { ops, history };
}

const pgReviewFiles = (id, rec, page, html) => ({
  [rec]: "# Probe record\n",
  [page]: html,
  ...reviewFiles(id, rec, { files: [{ file: rec, why: "" }, { file: page, why: "" }] }),
});
// The record, its page, the layer in the plugin folder and the request; a null `page` leaves the page out of the vault.
function pgFiles(extra = {}, { page = PG_DECK } = {}) {
  const files = { ...pgReviewFiles("1", PG_REC, PG_PAGE, page), [`${PLUGIN_DIR}/notes.js`]: PG_LAYER, ...extra };
  if (page === null) delete files[PG_PAGE];
  return files;
}
// Opens the review, walks to the page and returns the frame once the page loads.
async function pgOpen(extra = {}, opts = {}) {
  pgFresh();
  const r = await loaded(pgFiles(extra, opts));
  const track = pgTrack(r.app);
  await r.plugin.handler({ request: `${PG_DIR}/1.request.json` });
  await click(button(cardFor(r.app, "1"), "Next"));
  await sleep();
  const frame = await pgUntil(() => pgFrameIn(panelEl(r.app)), "the page frame in the review panel");
  await pgLoad(frame);
  await pgQuiet();
  return { ...r, ...track, frame };
}
// The notes file is written to a temporary name beside it, then renamed over it, never in place.
function pgAssertWhole(track, target) {
  assert.deepEqual(track.ops.filter((o) => o.op === "write" && o.path === target), [], `${target} is never written in place`);
  const renames = track.ops.filter((o) => o.op === "rename" && o.to === target);
  assert.ok(renames.length >= 1, `${target} is put in place by a rename`);
  for (const r of renames) {
    assert.notEqual(r.from, target);
    assert.equal(path.posix.dirname(r.from), path.posix.dirname(target), "the temporary file is beside its target");
    assert.doesNotMatch(path.posix.basename(r.from), PG_REVIEW_NAME, "the temporary name is not a name the command line reads");
    const at = track.ops.indexOf(r);
    assert.ok(track.ops.slice(0, at).some((o) => o.op === "write" && o.path === r.from), "the temporary file is written before the rename");
  }
  for (const h of track.history.filter((x) => x.path === target)) assert.doesNotThrow(() => JSON.parse(h.data), "every state the target held was whole JSON");
}
const pgLeftovers = (app) => [...app.store.keys()].filter((k) => k.startsWith(`${PG_DIR}/`) && !/\.(request\.json|seen)$/.test(k) && !/\.(notes|send)\.\d+\.json$/.test(k) && !/\.send\.\d+\.taken$/.test(k));
function pgAssertSandboxed(frame) {
  const raw = pgAttr(frame, "sandbox");
  assert.equal(typeof raw, "string", "the frame carries a sandbox attribute");
  const tokens = raw.split(/\s+/).filter(Boolean);
  assert.ok(tokens.includes("allow-scripts"), "scripts run");
  assert.ok(!tokens.includes("allow-same-origin"), "the page has no access to the add-on's origin");
  assert.deepEqual(tokens.filter((x) => x.startsWith("allow-top-navigation")), [], "the page cannot navigate the app window");
}
// A page text with each script element cut at its first closing tag, as an HTML parser ends it.
const pgOutsideScripts = (html) => html.replace(/<script\b[\s\S]*?<\/script\s*>/gi, "<script></script>");
// After the first read of the notes file once armed, a writer that does not take
// the file's turn adds a Compass reply; a held lock file skips the injection.
function pgRace(app, inject) {
  const ad = app.vault.adapter;
  const realRead = ad.read;
  const state = { armed: false, reads: 0, injected: false };
  ad.read = async function (p) {
    const out = await realRead.call(ad, p);
    if (p === PG_NOTES && state.armed) {
      state.reads++;
      if (state.reads === 1 && !app.store.has(`${PG_NOTES}.lock`)) { inject(); state.injected = true; }
    }
    return out;
  };
  return state;
}

describe("page: the frame", () => {
  // Adversarial where: the page is shown without the layer (or the layer twice),
  // the page's body is altered or cut, the state of the notes file (a draft, a
  // Compass reply) is not handed to the layer so a reload starts empty, another
  // review's or the record's own notes file is handed to the page, the frame
  // loads the page through a `src` (which a `file://` frame is refused), or the
  // review draws one frame per redraw.
  test("page: a review of a record and its page draws the page with the layer and its notes file's state in one frame", async () => {
    const seeded = {
      ...pgSeed(pgBody([pgNote("n1", { messages: [pgMsg("human", 0, "first thought"), pgMsg("compass", 1, "REPLY-ZEBRA-41")] })], { draft: "DRAFT-OTTER-52", draft_note: "n1" })),
      [`${PG_DIR}/1.notes.0.json`]: JSON.stringify(pgBody([pgNote("r1", { messages: [pgMsg("human", 0, "RECORD-NOTE-88")] })], { index: 0, file: PG_REC })),
      [`${PG_DIR}/2.notes.1.json`]: JSON.stringify(pgBody([pgNote("o1", { messages: [pgMsg("human", 0, "OTHER-REVIEW-99")] })], { id: "2" })),
    };
    const { app, frame } = await pgOpen(seeded);
    assert.equal(pgFramesIn(panelEl(app)).length, 1, "one frame");
    const doc = pgDoc(frame);
    assert.equal(typeof doc, "string");
    const bodyStart = PG_DECK.indexOf(">", PG_DECK.indexOf("<body")) + 1;
    const inner = PG_DECK.slice(bodyStart, PG_DECK.lastIndexOf("</body>"));
    const innerAt = doc.indexOf(inner);
    assert.ok(innerAt >= 0, "the page's body is in the frame whole");
    assert.equal(doc.split(PG_LAYER_MARK).length - 1, 1, "the layer source appears once");
    assert.ok(doc.indexOf(PG_LAYER_MARK) >= innerAt + inner.length, "the layer follows the page's body");
    assert.ok(doc.indexOf(PG_LAYER_MARK) < doc.lastIndexOf("</body>"), "the layer sits before the closing body tag");
    for (const id of PG_CARD_IDS) assert.equal(doc.split(`data-card-id="${id}"`).length - 1, 1, `${id} appears once`);
    for (const want of ["REPLY-ZEBRA-41", "DRAFT-OTTER-52", "first thought"]) assert.ok(doc.includes(want), `the notes file's ${want} reaches the layer`);
    for (const other of ["RECORD-NOTE-88", "OTHER-REVIEW-99"]) assert.ok(!doc.includes(other), `${other} belongs to another notes file`);
    assert.equal(pgAttr(frame, "src"), undefined, "the page is carried by srcdoc, not loaded from an address");
  });

  // Adversarial where: the frame is given `allow-same-origin` (so the page can
  // reach the add-on's origin and the vault), `allow-top-navigation`, or no
  // sandbox at all, or scripts are blocked and the layer never runs.
  test("page: the frame runs scripts without same-origin access", async () => {
    const { frame } = await pgOpen();
    pgAssertSandboxed(frame);
  });

  // Adversarial where: the layer is put at the first closing body tag, which
  // sits inside a script string or a comment and breaks the page, a closing tag
  // in capitals is missed so the layer is lost or doubled, or a page with no
  // closing tag gets no layer.
  test("page: the layer goes before the page's last closing body tag, whatever else the page holds", async (t) => {
    const rows = [
      { name: "a closing tag inside a script string", page: `<!doctype html><html><body><p data-card-id="c1">Alpha</p><script>var decoy = "</body>";</script><p id="tail">END-OF-PAGE</p></body></html>`, keep: [`var decoy = "</body>";`] },
      { name: "a closing tag in capitals", page: `<html><BODY><p>Alpha</p><p>END-OF-PAGE</p></BODY></html>`, keep: ["</BODY>"] },
      { name: "no closing body tag", page: `<p data-card-id="c1">Alpha</p><p>END-OF-PAGE</p>`, keep: [] },
      { name: "a closing tag in a comment", page: `<html><body><p>Alpha</p><!-- </body> --><p>END-OF-PAGE</p></body></html>`, keep: ["<!-- </body> -->"] },
    ];
    for (const row of rows) {
      await t.test(row.name, async () => {
        const { frame } = await pgOpen({}, { page: row.page });
        const doc = pgDoc(frame);
        assert.equal(doc.split(PG_LAYER_MARK).length - 1, 1, "the layer once");
        assert.ok(doc.indexOf(PG_LAYER_MARK) > doc.indexOf("END-OF-PAGE"), "the layer follows the page's last content");
        for (const keep of ["Alpha", "END-OF-PAGE", ...row.keep]) assert.ok(doc.includes(keep), `the page keeps ${keep}`);
      });
    }
  });

  // Adversarial where: a note or draft text holding a closing script tag or an
  // HTML comment opener ends the data block the add-on hands the layer, so the
  // text after it runs as markup in the frame.
  test("page: text in a note or a draft cannot end the script that carries it", async () => {
    const hostile = "BREAKOUT-77 </script><img src=x onerror=alert(1)> <!--<script> tail";
    const draft = "</SCRIPT><b onerror=1>BREAKOUT-77";
    const { frame } = await pgOpen(pgSeed(pgBody([pgNote("n1", { messages: [pgMsg("human", 0, hostile)] })], { draft, draft_note: "n1" })));
    const doc = pgDoc(frame);
    assert.ok(doc.includes("BREAKOUT-77"), "the text reaches the layer");
    assert.ok(!pgOutsideScripts(doc).includes("onerror"), "no markup from the text sits outside the page's script elements");
    assert.doesNotMatch(doc, /<!--\s*<script/i, "no raw comment opener followed by a script opener");
  });

  // Adversarial where: every panel redraw (a file opens, the layout changes, the
  // periodic recheck) builds a new frame, so the page reloads under the human
  // and loses what was on screen.
  test("page: the frame stays the same element through a redraw of the panel", async () => {
    const { app, plugin, frame } = await pgOpen();
    app.wsListeners["layout-change"]();
    show(app, app.leaves[0], "specs/probe.md");
    show(app, app.leaves[0], "specs/other.md");
    await plugin.recheck();
    await pgQuiet();
    const frames = pgFramesIn(panelEl(app));
    assert.equal(frames.length, 1);
    assert.equal(frames[0], frame, "the same frame element");
  });
});

describe("page: the panels", () => {
  // Adversarial where: the page is not counted read when the walk reaches it, or
  // it needs its own verdict, so a verdict written from the panel names only the
  // record, or a partial answer file is written for one of the two, or the frame
  // outlives the answered review.
  test("page: one verdict covers the record and its page, counts the page read, and takes the frame away", async () => {
    const { app } = await pgOpen();
    await click(button(cardFor(app, "1"), "Approve all"));
    await sleep();
    assert.deepEqual(answerFilesOf(app), [`${PG_DIR}/1.verdict.json`], "one answer file");
    const v = verdictOf(app, `${PG_DIR}/1.verdict.json`);
    assert.equal(v.verdict, "approved");
    assert.deepEqual(v.files.map((f) => f.file), [PG_REC, PG_PAGE]);
    assert.deepEqual(v.files.map((f) => f.verdict), ["approved", "approved"]);
    assert.equal(v.files[1].read, true, "the page counts as read");
    assert.equal(pgFrameIn(panelEl(app)), null, "no frame stays for an answered review");
  });

  // Adversarial where: a review without a page grows a frame or a notes file, a
  // listed page that is missing from the vault throws and breaks the whole card.
  test("page: a record with no page draws as before", async (t) => {
    const noFrame = (app) => {
      const roots = [panelEl(app), ...app.leaves.map((l) => l.view.containerEl)].filter(Boolean);
      assert.deepEqual(roots.flatMap(pgFramesIn), [], "no frame anywhere");
      assert.deepEqual([...app.store.keys()].filter((k) => /\.(notes|send)\./.test(k)), [], "no notes or send file");
    };
    const rows = [
      { name: "one markdown file", files: { "a.md": "x", ...reviewFiles("1", "a.md") }, walk: false },
      { name: "two markdown files", files: { "a.md": "x", "b.md": "y", ...reviewFiles("1", "a.md", { files: [{ file: "a.md", why: "" }, { file: "b.md", why: "" }] }) }, walk: true },
      { name: "a listed page missing from the vault", files: pgFiles({}, { page: null }), walk: true },
    ];
    for (const row of rows) {
      await t.test(row.name, async () => {
        pgFresh();
        const { app, plugin } = await loaded(row.files);
        await plugin.handler({ request: `${PG_DIR}/1.request.json` });
        if (row.walk) await click(button(cardFor(app, "1"), "Next"));
        await pgQuiet();
        noFrame(app);
        assert.ok(cardFor(app, "1"), "the card is drawn");
        assert.ok(button(cardFor(app, "1"), row.walk ? "Approve all" : "Approve"), "the verdict button is there");
      });
    }
  });

  // Adversarial where: the view panel draws no page for a record that has one, or
  // puts it below the board, or keeps the previous record's page under the next
  // record, or matches any `.html` in the folder instead of the same-name one, or
  // the frame there lacks the sandbox.
  test("page: the view panel shows a record's same-name page at its top and follows the open record", async () => {
    pgFresh();
    const planPage = P24.replace(/\.md$/, ".html");
    const { app, plugin } = await loaded({
      "docs/a.md": "# A\n", "docs/a.html": PG_DECK, "docs/b.md": "# B\n", "docs/stray.html": PG_DECK,
      [P24]: PLAN_24, [planPage]: PG_DECK, [`${PLUGIN_DIR}/notes.js`]: PG_LAYER,
    });
    await openDoc(app, "docs/a.md");
    await plugin.openViewPanel();
    await settle();
    const frame = await pgUntil(() => pgFrameIn(viewEl(app)), "the page in the view panel");
    pgAssertSandboxed(frame);
    assert.equal(pgDoc(frame).split(PG_LAYER_MARK).length - 1, 1, "the layer once");
    assert.ok(pgDoc(frame).includes('data-card-id="c-finding"'), "the page itself");
    assert.ok(button(viewEl(app), "Open wide"), "a way to open the page wide");

    await openDoc(app, "docs/b.md");
    assert.equal(pgFrameIn(viewEl(app)), null, "a record with no same-name page shows none, whatever else sits beside it");

    await openDoc(app, P24);
    const planFrame = await pgUntil(() => pgFrameIn(viewEl(app)), "the plan's page");
    const topIndex = (el) => viewEl(app).children.findIndex((c) => c.contains(el));
    const board = viewEl(app).querySelector(".compass-plan-board");
    assert.ok(board, "the plan board is still drawn");
    assert.ok(topIndex(planFrame) < topIndex(board), "the page is above the board");
  });
});

describe("page: notes written to the review files", () => {
  // Adversarial where: the notes file is written in place (a reader sees half a
  // file), the temporary file keeps a name the command line reads as a notes or
  // send file or is left behind, the file lacks one of the seven fields the
  // command line reads or names another document, "saved" is posted before the
  // file is whole on disk or to anything but "*", or the notes arrive changed.
  test("page: a note is written whole to the page's notes file and the page is told saved after the file is in place", async () => {
    const { app, ops, history, frame } = await pgOpen();
    const note = pgNote("n1", { kind: "good", messages: [pgMsg("human", 0, "this card is clear")] });
    await pgFromFrame(frame, pgNotesMsg(1, [note]));
    await pgUntil(() => pgSavedRevs(frame).length, "saved");
    const body = pgRead(app);
    for (const key of ["id", "index", "file", "notes", "draft", "status", "tour"]) assert.ok(key in body, `the file holds ${key}`);
    assert.equal(body.id, "1");
    assert.equal(body.index, 1);
    assert.equal(body.file, PG_PAGE);
    assert.equal(typeof body.draft, "string");
    assert.equal(body.status, null);
    assert.deepEqual(body.tour, []);
    assert.deepEqual(body.notes, [note]);
    pgAssertWhole({ ops, history }, PG_NOTES);
    assert.deepEqual(pgLeftovers(app), [], "no temporary or lock file stays");
    const saved = pgPosted(frame, "saved");
    assert.deepEqual(saved.map((p) => p.message), [{ type: "saved", rev: 1 }]);
    assert.equal(saved[0].target, "*", "a page without an origin is reached with \"*\"");
    assert.deepEqual(JSON.parse(saved[0].store.get(PG_NOTES)).notes, [note], "the file was in place when the page was told");
  });

  // Adversarial where: the write replaces the file instead of merging, so a
  // Compass reply added between the add-on's read and its write, a note the page
  // does not list, the draft, the status, the tour, a proposal on a note, or a
  // field the add-on does not know is lost; or the reply lands out of time order.
  test("page: a write keeps what Compass wrote, including a reply made while the add-on was writing", async () => {
    const m1 = pgMsg("human", 0, "first words");
    const r1 = pgMsg("compass", 1, "REPLY-ONE");
    const m2 = pgMsg("human", 2, "second words");
    const r2 = pgMsg("compass", 3, "REPLY-RACE");
    const proposal = { card_id: "c-idea", at: pgAt(1) };
    const status = { state: "working", text: "Reading", step: 2, of: 5, after_send: 1 };
    const tour = [{ note: "n1", text: "Look here." }];
    const seeded = pgBody([pgNote("n1", { messages: [m1, r1], proposal }), pgNote("n9", { messages: [pgMsg("human", 0, "kept note")] })],
      { draft: "half typed", draft_note: "n1", status, tour, x_future: { keep: [1, 2, 3] } });
    const { app, ops, history, frame } = await pgOpen(pgSeed(seeded));
    const race = pgRace(app, () => {
      const body = pgRead(app);
      body.notes[0].messages.push(r2);
      app.store.set(PG_NOTES, JSON.stringify(body, null, 2));
    });
    race.armed = true;
    await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n1", { resolved: true, messages: [m1, m2] }), pgNote("n2", { messages: [pgMsg("human", 4, "a new note")] })]));
    await pgUntil(() => pgSavedRevs(frame).length, "saved");
    assert.ok(race.reads >= 1, "the add-on reads the file before it writes");
    const body = pgRead(app);
    assert.deepEqual(pgIds(body).sort(), ["n1", "n2", "n9"]);
    const n1 = body.notes.find((n) => n.id === "n1");
    assert.deepEqual(n1.messages, race.injected ? [m1, r1, m2, r2] : [m1, r1, m2], "every message kept, in time order");
    assert.equal(n1.resolved, true, "the human's resolve is written");
    assert.deepEqual(n1.proposal, proposal);
    assert.deepEqual(body.notes.find((n) => n.id === "n9").messages, [pgMsg("human", 0, "kept note")]);
    assert.equal(body.draft, "half typed");
    assert.equal(body.draft_note, "n1");
    assert.deepEqual(body.status, status);
    assert.deepEqual(body.tour, tour);
    assert.deepEqual(body.x_future, { keep: [1, 2, 3] });
    assert.deepEqual([body.id, body.index, body.file], ["1", 1, PG_PAGE]);
    pgAssertWhole({ ops, history }, PG_NOTES);
  });

  // Adversarial where: "saved" is posted although the file read back is not what
  // was written (torn, a note missing, or the rename failed), so the page shows
  // saved over a note that is not on disk; a failed write leaves a temporary
  // file or the old file changed; or one failed write blocks the next.
  test("page: the page is not told saved when the read-back differs or the write fails, and a later write still works", async (t) => {
    const note = pgNote("n1");
    const rows = [
      { name: "the read-back is torn", arm: (ad, flag) => { const real = ad.read; ad.read = async (p) => (p === PG_NOTES && flag.on && flag.renamed ? '{"id": "1", "index": 1, "no' : real.call(ad, p)); } },
      { name: "the read-back lacks the note", arm: (ad, flag) => { const real = ad.read; ad.read = async (p) => { const out = await real.call(ad, p); if (p !== PG_NOTES || !flag.on || !flag.renamed) return out; return JSON.stringify({ ...JSON.parse(out), notes: [] }); }; } },
      { name: "the rename fails", arm: (ad, flag) => { const real = ad.rename; ad.rename = async (from, to) => { if (flag.on && to === PG_NOTES) throw new Error("EBUSY"); return real.call(ad, from, to); }; } },
    ];
    for (const row of rows) {
      await t.test(row.name, async () => {
        const seeded = pgBody([pgNote("n0")]);
        const { app, frame } = await pgOpen(pgSeed(seeded));
        const before = app.store.get(PG_NOTES);
        const flag = { on: true, renamed: false };
        const ad = app.vault.adapter;
        const realRename = ad.rename;
        ad.rename = async (from, to) => { const out = await realRename.call(ad, from, to); if (to === PG_NOTES) flag.renamed = true; return out; };
        row.arm(ad, flag);
        const noticed = notices.length;
        await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n0"), note]));
        if (row.name === "the rename fails") {
          await pgUntil(() => notices.slice(noticed).some((m) => /saving notes failed/.test(m)), "the failed save, after the rename was tried again", 3000);
        }
        assert.deepEqual(pgSavedRevs(frame), [], "no saved while the file is not what was written");
        if (row.name === "the rename fails") {
          assert.equal(app.store.get(PG_NOTES), before, "the old file is untouched");
          assert.deepEqual(pgLeftovers(app), [], "no temporary file stays");
        }
        flag.on = false;
        await pgFromFrame(frame, pgNotesMsg(2, [pgNote("n0"), note]));
        await pgUntil(() => pgSavedRevs(frame).includes(2), "saved after a good write");
        assert.deepEqual(pgIds(pgRead(app)).sort(), ["n0", "n1"]);
      });
    }
  });

  // Adversarial where: a rename the file system refuses twice is given up on at
  // once, or tried again without ever counting, or leaves a temporary file, a
  // lock or a second notes file behind once it works.
  test("page: a rename that fails twice and then works ends saved, with one notes file and no temporary file", async () => {
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n0")])));
    const ad = app.vault.adapter;
    const realRename = ad.rename;
    const tries = [];
    ad.rename = async (from, to) => {
      if (to !== PG_NOTES) return realRename.call(ad, from, to);
      tries.push(to);
      if (tries.length <= 2) throw new Error("EBUSY");
      return realRename.call(ad, from, to);
    };
    const noticed = notices.length;
    await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n0"), pgNote("n1")]));
    await pgUntil(() => pgSavedRevs(frame).includes(1), "saved after the rename worked", 3000);
    assert.equal(tries.length, 3, "the rename was tried three times");
    assert.deepEqual(pgIds(pgRead(app)).sort(), ["n0", "n1"]);
    assert.deepEqual([...app.store.keys()].filter((k) => /\.notes\./.test(k)), [PG_NOTES], "one notes file");
    assert.deepEqual(pgLeftovers(app), [], "no temporary or lock file stays");
    assert.deepEqual(notices.slice(noticed).filter((m) => /failed/.test(m)), [], "the human is not told the save failed");
  });

  // Adversarial where: two writes that follow each other at once overlap, so the
  // older read finishes last and writes over the newer notes, or "saved" for the
  // newer one is posted while its notes are not in the file.
  test("page: notes that follow each other at once end in the newest state, each saved only once it is on disk", async () => {
    const { app, frame } = await pgOpen();
    const first = pgNote("n1");
    const second = pgNote("n1", { messages: [pgMsg("human", 0, "words of n1"), pgMsg("human", 2, "an added line")] });
    const third = pgNote("n2", { messages: [pgMsg("human", 3, "a second note")] });
    await Promise.all([pgDeliver(frame, pgNotesMsg(1, [first])), pgDeliver(frame, pgNotesMsg(2, [second, third]))]);
    await pgUntil(() => pgSavedRevs(frame).includes(2), "saved 2");
    await pgQuiet();
    const body = pgRead(app);
    assert.deepEqual(pgIds(body).sort(), ["n1", "n2"]);
    assert.equal(body.notes.find((n) => n.id === "n1").messages.length, 2);
    for (const p of pgPosted(frame, "saved")) {
      const onDisk = JSON.parse(p.store.get(PG_NOTES));
      const wanted = p.message.rev === 1 ? ["n1"] : ["n1", "n2"];
      for (const id of wanted) assert.ok(pgIds(onDisk).includes(id), `saved ${p.message.rev} follows a file holding ${id}`);
    }
  });

  // Adversarial where: a draft is held only in the page (lost on reload), written
  // in place, written over the notes, dropped when a later notes write arrives,
  // not cleared when the text is emptied, or not handed back to the layer when
  // Obsidian restarts.
  test("page: a draft is stored in the notes file, survives a notes write, clears when emptied and returns on reload", async () => {
    const seeded = pgBody([pgNote("n1")], { status: { state: "working", text: "Reading", step: null, of: null, after_send: 0 }, tour: [{ note: "n1", text: "Look." }] });
    const first = await pgOpen(pgSeed(seeded));
    await pgFromFrame(first.frame, { type: "draft", note: "n1", text: "half typed ABC" });
    await pgUntil(() => pgRead(first.app).draft === "half typed ABC", "the draft in the file");
    let body = pgRead(first.app);
    assert.equal(body.draft_note, "n1");
    assert.deepEqual(pgIds(body), ["n1"]);
    assert.deepEqual(body.status, seeded.status);
    assert.deepEqual(body.tour, seeded.tour);
    pgAssertWhole({ ops: first.ops, history: first.history }, PG_NOTES);

    await pgFromFrame(first.frame, pgNotesMsg(1, [pgNote("n1"), pgNote("n2")]));
    await pgUntil(() => pgSavedRevs(first.frame).includes(1), "saved");
    body = pgRead(first.app);
    assert.equal(body.draft, "half typed ABC", "a notes write leaves the draft");
    assert.deepEqual(pgIds(body).sort(), ["n1", "n2"]);

    await pgFromFrame(first.frame, { type: "draft", note: "n1", text: "" });
    await pgUntil(() => pgRead(first.app).draft === "", "the draft cleared");
    await pgFromFrame(first.frame, { type: "draft", note: "n2", text: "second draft XYZ" });
    await pgUntil(() => pgRead(first.app).draft === "second draft XYZ", "the second draft");

    pgFresh();
    const again = await loaded(Object.fromEntries(first.app.store));
    await again.plugin.handler({ request: `${PG_DIR}/1.request.json` });
    await click(button(cardFor(again.app, "1"), "Next"));
    const frame = await pgUntil(() => pgFrameIn(panelEl(again.app)), "the frame after a reload");
    assert.ok(pgDoc(frame).includes("second draft XYZ"), "the draft is offered again");
    assert.ok(!pgDoc(frame).includes("half typed ABC"), "an earlier draft is not");
  });

  // Adversarial where: a send is written before the notes it names are in the
  // file (the waiter reads a stale file), takes the page's number instead of the
  // next one (a hostile page overwrites an earlier send or names a number far
  // ahead), is written in place, or carries the wrong index, file or id.
  test("page: a send writes the next numbered send file, whole, after the notes it carries are saved", async (t) => {
    const sendBody = (n) => ({ id: "1", n, index: 1, file: PG_PAGE, at: pgAt(n) });
    const earlier = { [`${PG_DIR}/1.send.1.json`]: JSON.stringify(sendBody(1)), [`${PG_DIR}/1.send.2.json`]: JSON.stringify(sendBody(2)), [`${PG_DIR}/1.send.2.taken`]: "" };
    const rows = [
      { name: "the page's own number", claimed: 3 },
      { name: "a number an earlier send holds", claimed: 1 },
      { name: "a number far ahead", claimed: 99 },
    ];
    for (const row of rows) {
      await t.test(row.name, async () => {
        const { app, ops, history, frame } = await pgOpen({ ...earlier, ...pgSeed(pgBody([pgNote("n1")])) });
        const sendName = `${PG_DIR}/1.send.3.json`;
        await Promise.all([
          pgDeliver(frame, pgNotesMsg(5, [pgNote("n1"), pgNote("n2", { messages: [pgMsg("human", 5, "to be sent")] })])),
          pgDeliver(frame, { type: "send", n: row.claimed, at: pgAt(30), notes: ["n1", "n2"] }),
        ]);
        await pgUntil(() => app.store.has(sendName), "the send file");
        await pgQuiet();
        const send = JSON.parse(app.store.get(sendName));
        assert.deepEqual([send.id, send.n, send.index, send.file], ["1", 3, 1, PG_PAGE]);
        assert.ok(!Number.isNaN(Date.parse(send.at)), "a readable time");
        assert.deepEqual([...app.store.keys()].filter((k) => /\.send\.\d+\.json$/.test(k)).sort(), [`${PG_DIR}/1.send.1.json`, `${PG_DIR}/1.send.2.json`, sendName]);
        assert.equal(app.store.get(`${PG_DIR}/1.send.1.json`), earlier[`${PG_DIR}/1.send.1.json`], "an earlier send is untouched");
        assert.equal(app.store.get(`${PG_DIR}/1.send.2.json`), earlier[`${PG_DIR}/1.send.2.json`]);
        pgAssertWhole({ ops, history }, sendName);
        const notesRename = ops.findIndex((o) => o.op === "rename" && o.to === PG_NOTES);
        const sendPut = ops.findIndex((o) => (o.op === "rename" && o.to === sendName) || (o.op === "write" && o.path === sendName));
        assert.ok(notesRename >= 0 && notesRename < sendPut, "the notes are in place before the send is");
        assert.ok(pgIds(pgRead(app)).includes("n2"), "the note the send names is in the file");
      });
    }
  });

  // Adversarial where: the round whose tour began is not recorded (the tour
  // starts again after every restart), a lower round written later lowers the
  // mark, or recording it drops the tour steps.
  test("page: a tour reported started is recorded as the highest round seen and keeps the steps", async () => {
    const tour = [{ note: "n1", text: "The card now names the gate." }];
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")], { tour })));
    const seenKey = () => Object.keys(pgRead(app)).find((k) => /seen/i.test(k));
    await pgFromFrame(frame, { type: "tour", seen: true, round: 3 });
    await pgUntil(() => seenKey() && pgRead(app)[seenKey()] === 3, "round 3 recorded");
    await pgFromFrame(frame, { type: "tour", seen: true, round: 2 });
    assert.equal(pgRead(app)[seenKey()], 3, "an earlier round does not lower the mark");
    assert.deepEqual(pgRead(app).tour, tour, "the steps stay");
    assert.deepEqual(pgIds(pgRead(app)), ["n1"]);
  });

  // Adversarial where: an accepted move changes nothing in the file (the anchor
  // stays on the old card), changes the thread or the other anchor fields, or a
  // move of a note the file does not hold writes something anyway.
  test("page: an accepted move writes the note's new card id and nothing else of the note", async (t) => {
    const anchor = { card_id: "c-finding", card: "Findings", quote: "400 files in 12 seconds" };
    const note = pgNote("n1", { anchor, proposal: { card_id: "c-idea", at: pgAt(1) }, messages: [pgMsg("human", 0, "move me"), pgMsg("compass", 1, "Should this note move to the card c-idea?")] });
    await t.test("a note in the file", async () => {
      const { app, frame } = await pgOpen(pgSeed(pgBody([note, pgNote("n2")])));
      await pgFromFrame(frame, { type: "move-accepted", note: "n1", card_id: "c-idea" });
      await pgUntil(() => pgRead(app).notes[0].anchor.card_id === "c-idea", "the anchor moved");
      const body = pgRead(app);
      assert.equal(body.notes[0].anchor.quote, anchor.quote);
      assert.deepEqual(body.notes[0].messages, note.messages);
      assert.deepEqual(body.notes[1], pgNote("n2"), "another note is untouched");
    });
    await t.test("a note the file does not hold", async () => {
      const { app, frame } = await pgOpen(pgSeed(pgBody([note])));
      const before = app.store.get(PG_NOTES);
      await pgFromFrame(frame, { type: "move-accepted", note: "n-nowhere", card_id: "c-idea" });
      assert.deepEqual(pgErrors, []);
      assert.equal(app.store.get(PG_NOTES), before);
    });
  });

  // Adversarial where: a message from one review's frame is written into another
  // review's notes file (the add-on keeps one "current page" and writes to it),
  // or a second open page takes the first one's saved answers.
  test("page: a note from one review's frame is written to that review's notes file only", async () => {
    pgFresh();
    const one = PG_DECK.replace("</body>", "<p>PAGE-ONE</p></body>");
    const two = PG_DECK.replace("</body>", "<p>PAGE-TWO</p></body>");
    const { app, plugin } = await loaded({
      ...pgReviewFiles("1", PG_REC, PG_PAGE, one),
      ...pgReviewFiles("2", "specs/probe2.md", "specs/probe2.html", two),
      [`${PLUGIN_DIR}/notes.js`]: PG_LAYER,
    });
    pgTrack(app);
    await plugin.handler({ request: `${PG_DIR}/1.request.json` });
    await plugin.handler({ request: `${PG_DIR}/2.request.json` });
    await click(button(cardFor(app, "1"), "Next"));
    await click(button(cardFor(app, "2"), "Next"));
    const frames = await pgUntil(() => { const f = pgFramesIn(panelEl(app)); return f.length === 2 && f; }, "two frames");
    const frameOne = frames.find((f) => pgDoc(f).includes("PAGE-ONE"));
    const frameTwo = frames.find((f) => pgDoc(f).includes("PAGE-TWO"));
    assert.ok(frameOne && frameTwo && frameOne !== frameTwo);
    await pgFromFrame(frameTwo, pgNotesMsg(1, [pgNote("n-two")]));
    await pgUntil(() => pgSavedRevs(frameTwo).length, "saved on the second page");
    assert.deepEqual(pgIds(pgRead(app, `${PG_DIR}/2.notes.1.json`)), ["n-two"]);
    assert.equal(pgRead(app, `${PG_DIR}/2.notes.1.json`).file, "specs/probe2.html");
    assert.equal(app.store.has(PG_NOTES), false, "the first review's notes file is not written");
    assert.deepEqual(pgSavedRevs(frameOne), [], "the first page is told nothing");
  });
});

describe("page: Compass's side reaches the page", () => {
  // Adversarial where: a change to the notes file on disk does not reach the page
  // (the reply shows only after a reload), the status loses `after_send` (the
  // page cannot tell a done of an earlier round), the tour is not handed on, or
  // the replies carry the thread without the Compass message.
  test("page: a change to the page's notes file reaches the page as replies, status and tour", async () => {
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const base = frame.contentWindow.posted.length;
    const status = { state: "working", text: "Reading card two", step: 2, of: 5, after_send: 1 };
    const tour = [{ note: "n1", text: "The card now names the gate." }];
    const after = pgBody([pgNote("n1", { messages: [pgMsg("human", 0, "words of n1"), pgMsg("compass", 1, "REPLY-QUOKKA-7")] })], { status, tour });
    app.store.set(PG_NOTES, JSON.stringify(after, null, 2));
    await app.listeners.modify(pgNotesFile(PG_NOTES));
    const fresh = () => frame.contentWindow.posted.slice(base).map((p) => p.message);
    await pgUntil(() => ["replies", "status", "tour"].every((type) => fresh().some((m) => m.type === type)), "replies, status and tour");
    const replies = fresh().find((m) => m.type === "replies");
    const n1 = replies.notes.find((n) => n.id === "n1");
    assert.ok(n1.messages.some((m) => m.author === "compass" && m.text === "REPLY-QUOKKA-7"), "the Compass reply");
    assert.deepEqual(fresh().find((m) => m.type === "status").status, status);
    assert.deepEqual(fresh().find((m) => m.type === "tour").steps, tour);
    assert.ok(frame.contentWindow.posted.slice(base).every((p) => p.target === "*"));
  });

  // Adversarial where: the page is not told its document position or the stored
  // plan, so it cannot number its steps across the review; the plan is not sent
  // with the tour; or a change of the plan alone is held back as already sent.
  test("page: the page is told its position and the tour's plan, and a new plan reaches it", async () => {
    const tour = [{ card: "c-finding", text: "The finding card is shorter." }];
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")], { tour, tour_plan: [1, 1] })));
    const state = JSON.parse(/<script type="application\/json" id="compass-notes-state">([\s\S]*?)<\/script>/.exec(pgDoc(frame))[1]);
    assert.equal(state.document, 1);
    assert.deepEqual(state.saved.tour_plan, [1, 1]);
    const base = frame.contentWindow.posted.length;
    app.store.set(PG_NOTES, JSON.stringify(pgBody([pgNote("n1")], { tour, tour_plan: [0, 1] }), null, 2));
    await app.listeners.modify(pgNotesFile(PG_NOTES));
    const fresh = () => frame.contentWindow.posted.slice(base).map((p) => p.message);
    const sent = await pgUntil(() => fresh().find((m) => m.type === "tour"), "the tour with its new plan");
    assert.deepEqual(sent, { type: "tour", steps: tour, plan: [0, 1] });
  });

  // Adversarial where: a tour handed to another page of the review is dropped,
  // reaches the page that handed it, is posted before the other page's frame is
  // loaded and lost, or names another step than the one handed.
  test("page: a tour handed to another page shows that page and tells it the step", async () => {
    pgFresh();
    const one = PG_DECK.replace("</body>", "<p>PAGE-ONE</p></body>");
    const two = PG_DECK.replace("</body>", "<p>PAGE-TWO</p></body>");
    const second = "specs/probe2.html";
    const { app, plugin } = await loaded({
      [PG_PAGE]: one,
      [second]: two,
      ...reviewFiles("1", PG_PAGE, { files: [{ file: PG_PAGE, why: "" }, { file: second, why: "" }] }),
      [`${PLUGIN_DIR}/notes.js`]: PG_LAYER,
    });
    pgTrack(app);
    await plugin.handler({ request: `${PG_DIR}/1.request.json` });
    await sleep();
    const frameOne = await pgUntil(() => pgFramesIn(panelEl(app)).find((f) => pgDoc(f).includes("PAGE-ONE")), "the first page");
    await pgLoad(frameOne);
    await pgQuiet();
    await pgFromFrame(frameOne, { type: "tour-hand", position: 1, order: 2 });
    const frameTwo = await pgUntil(() => pgFramesIn(panelEl(app)).find((f) => pgDoc(f).includes("PAGE-TWO")), "the second page");
    assert.deepEqual(pgPosted(frameTwo, "tour-at"), [], "nothing is posted before the frame loads");
    await pgLoad(frameTwo);
    await pgQuiet();
    assert.deepEqual(pgPosted(frameTwo, "tour-at").map((p) => p.message), [{ type: "tour-at", order: 2 }]);
    assert.deepEqual(pgPosted(frameOne, "tour-at"), [], "the page that handed the tour is not told");
    assert.deepEqual(pgErrors, []);
  });

  // Adversarial where: a change to another review's notes file, to the record's
  // own notes file or to a file that is no notes file reaches this page; or a
  // notes file caught half written is read as whole and clears what the page
  // shows; or after a torn file the page never hears of the whole one.
  test("page: only a whole notes file of this page's review reaches it", async () => {
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const base = frame.contentWindow.posted.length;
    const others = {
      [`${PG_DIR}/2.notes.1.json`]: JSON.stringify(pgBody([pgNote("n1", { messages: [pgMsg("compass", 1, "OTHER-REVIEW-REPLY")] })], { id: "2", status: { state: "working", text: "OTHER-STATUS", step: null, of: null, after_send: 0 } })),
      [`${PG_DIR}/1.notes.0.json`]: JSON.stringify(pgBody([pgNote("n1", { messages: [pgMsg("compass", 1, "RECORD-REPLY")] })], { index: 0, file: PG_REC })),
      [PG_REC]: "# Probe record, changed\n",
      [`${PG_DIR}/1.send.1.json`]: JSON.stringify({ id: "1", n: 1, index: 1, file: PG_PAGE, at: pgAt(1) }),
    };
    for (const [at, text] of Object.entries(others)) {
      app.store.set(at, text);
      await app.listeners.modify(pgNotesFile(at));
    }
    app.store.set(PG_NOTES, '{"id": "1", "index": 1, "file": "specs/probe.html", "notes": [{"id": "n1", "kind"');
    await app.listeners.modify(pgNotesFile(PG_NOTES));
    await pgQuiet();
    assert.equal(frame.contentWindow.posted.length, base, "nothing was posted to the page");
    assert.deepEqual(pgErrors, []);
    const whole = pgBody([pgNote("n1", { messages: [pgMsg("human", 0, "words of n1"), pgMsg("compass", 2, "REPLY-AFTER-TORN")] })]);
    app.store.set(PG_NOTES, JSON.stringify(whole, null, 2));
    await app.listeners.modify(pgNotesFile(PG_NOTES));
    const replies = await pgUntil(() => frame.contentWindow.posted.slice(base).map((p) => p.message).find((m) => m.type === "replies"), "the whole file's replies");
    assert.ok(replies.notes[0].messages.some((m) => m.text === "REPLY-AFTER-TORN"));
  });
});

describe("page: messages the add-on refuses", () => {
  // Adversarial where: a message from any window but the page's frame (another
  // frame, the app window, no source) is acted on, so another page or a script
  // in the app writes notes into the review.
  test("page: a message from a source that is not the page's frame is ignored", async (t) => {
    const { app, frame } = await pgOpen();
    const stranger = new El("iframe");
    const rows = [
      ["another frame", { source: stranger.contentWindow }],
      ["a plain object", { source: { postMessage() {} } }],
      ["the host window", { source: globalThis }],
      ["no source", { source: null }],
      ["a missing source", { source: undefined }],
    ];
    for (const [name, over] of rows) {
      await t.test(name, async () => {
        await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n-stranger")]), over);
        await pgFromFrame(frame, { type: "draft", note: "n-stranger", text: "STRANGER-DRAFT" }, over);
        await pgFromFrame(frame, { type: "send", n: 1, at: pgAt(1), notes: ["n-stranger"] }, over);
      });
    }
    await pgFromFrame(frame, pgNotesMsg(9, [pgNote("n-control")]));
    await pgUntil(() => pgSavedRevs(frame).includes(9), "the control saved");
    assert.deepEqual(pgSavedRevs(frame), [9]);
    const body = pgRead(app);
    assert.deepEqual(pgIds(body), ["n-control"]);
    assert.ok(!JSON.stringify(body).includes("STRANGER-DRAFT"));
    assert.deepEqual([...app.store.keys()].filter((k) => /\.send\./.test(k)), [], "no send file");
    assert.deepEqual(pgErrors, []);
  });

  // Adversarial where: a message that is not an object, has no type, has a type
  // the add-on does not know (or one that names an inherited property, or one
  // that only goes from the add-on to the page), or has a documented type with a
  // payload that is not a list is acted on or throws in the listener.
  test("page: a message with no known type, or a notes message that holds no list, is ignored", async (t) => {
    const { app, frame } = await pgOpen();
    const stray = pgNote("n-bad");
    const rows = [
      ["a string", "notes"], ["null", null], ["a number", 42], ["an array", [pgNotesMsg(1, [stray])]], ["undefined", undefined],
      ["a JSON text of a valid message", JSON.stringify(pgNotesMsg(1, [stray]))],
      ["no type", { rev: 1, notes: [stray] }],
      ["an unknown type", { type: "nope", rev: 1, notes: [stray] }],
      ["a type in capitals", { type: "NOTES", rev: 1, notes: [stray] }],
      ["a type that names an inherited property", { type: "constructor", rev: 1, notes: [stray] }],
      ["the type __proto__", { type: "__proto__", rev: 1, notes: [stray] }],
      ["the type toString", { type: "toString", rev: 1, notes: [stray] }],
      ["a type only the add-on sends: replies", { type: "replies", notes: [stray] }],
      ["a type only the add-on sends: saved", { type: "saved", rev: 1 }],
      ["a type only the add-on sends: status", { type: "status", status: { state: "done", text: "x", step: null, of: null, after_send: 0 } }],
      ["notes that is a string", { type: "notes", rev: 2, notes: "not a list" }],
      ["notes that is null", { type: "notes", rev: 3, notes: null }],
      ["notes that is an object with numbered keys", { type: "notes", rev: 4, notes: { 0: stray } }],
      ["notes that is absent", { type: "notes", rev: 5 }],
    ];
    for (const [name, data] of rows) await t.test(name, async () => { await pgFromFrame(frame, data); });
    await pgFromFrame(frame, pgNotesMsg(9, [pgNote("n-control")]));
    await pgUntil(() => pgSavedRevs(frame).includes(9), "the control saved");
    assert.deepEqual(pgSavedRevs(frame), [9], "no other message was answered saved");
    assert.deepEqual(pgIds(pgRead(app)), ["n-control"]);
    assert.deepEqual(pgErrors, [], "no listener threw");
  });

  // Adversarial where: the page is never told its send was written, so its character stays in
  // the sending look; or it is told before the file exists; or a send that failed to write is
  // reported as saved; or a send with no number is reported with a made-up one.
  test("page: a written send is reported to the frame as send-saved with the page's own number", async () => {
    const { app, frame } = await pgOpen();
    await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n1")]));
    await pgFromFrame(frame, { type: "send", n: 4, at: pgAt(2), notes: ["n1"] });
    await pgUntil(() => app.store.has(`${PG_DIR}/1.send.1.json`), "the send");
    await pgUntil(() => pgPosted(frame, "send-saved").length > 0, "the send-saved report");
    assert.deepEqual(pgPosted(frame, "send-saved").map((p) => p.message), [{ type: "send-saved", n: 4 }]);
    await pgFromFrame(frame, { type: "send", at: pgAt(3), notes: ["n1"] });
    await pgQuiet();
    assert.equal(pgPosted(frame, "send-saved").length, 1, "a send with no number is not reported");
    await pgFromFrame(frame, { type: "send", n: 5, at: pgAt(4), notes: ["n-missing"] });
    await pgQuiet();
    assert.equal(pgPosted(frame, "send-saved").length, 1, "a send that was not written is not reported");
  });

  // Adversarial where: a page that adds fields of its own to a documented message
  // (`file`, `path`, `id`, `index`, `target`) steers the write: the record or the
  // verdict is overwritten, another review's notes file is replaced, or the
  // notes file names another document.
  test("page: fields a page adds to a message cannot choose what the add-on writes", async () => {
    const { app, history, frame } = await pgOpen();
    const record = app.store.get(PG_REC);
    const page = app.store.get(PG_PAGE);
    const steer = { file: PG_REC, path: "../../evil.json", id: "9", index: 0, target: `${PG_DIR}/1.verdict.json`, request: `${PG_DIR}/1.request.json` };
    await pgFromFrame(frame, { ...pgNotesMsg(1, [pgNote("n1")]), ...steer });
    await pgFromFrame(frame, { type: "draft", note: "n1", text: "a draft", ...steer });
    await pgFromFrame(frame, { type: "send", n: 1, at: pgAt(2), notes: ["n1"], ...steer });
    await pgUntil(() => app.store.has(`${PG_DIR}/1.send.1.json`), "the send");
    await pgQuiet();
    assert.equal(app.store.get(PG_REC), record, "the record is untouched");
    assert.equal(app.store.get(PG_PAGE), page, "the page is untouched");
    assert.equal(app.store.has(`${PG_DIR}/1.verdict.json`), false, "no verdict is written");
    const body = pgRead(app);
    assert.deepEqual([body.id, body.index, body.file], ["1", 1, PG_PAGE]);
    const send = JSON.parse(app.store.get(`${PG_DIR}/1.send.1.json`));
    assert.deepEqual([send.id, send.index, send.file], ["1", 1, PG_PAGE]);
    const touched = [...new Set(history.map((h) => h.path))].filter((p) => !p.startsWith(`${PG_DIR}/`) || /\.(verdict|revision|closed)\b|\.request\.json$/.test(p));
    assert.deepEqual(touched, [], "nothing outside the review's notes and send files is written");
    assert.deepEqual([...app.store.keys()].filter((k) => k.includes("evil")), []);
  });
});

// ---- page adversarial: what only the written add-on can get wrong ----
//
// Themes: a notes file read while another write lands (an older state posted
// after a newer one), a page in the view panel that has no review to save into,
// two frames of one page writing into one notes file, a closed panel that is
// still driven, a frame that shows white before its page's own style loads,
// the add-on's turn on the notes file against the command line's turn, and the
// real `compass review` reading and writing the files the add-on writes.

const pxChild = require("node:child_process");
const { makeTempDir: pxTempDir, removeTree: pxRemoveTree } = require(path.join(__dirname, "tmp_folders.js"));

const PX_CLI_DIR = path.join(__dirname, "..", "..", "cli");
const PX_COMPASS = path.join(PX_CLI_DIR, "compass");
const PX_PYTHON = process.env.PYTHON || "python";
const PX_STALE_LOCK_SECONDS = 30;
const pxAt = (i) => `2026-03-04T11:${String(Math.floor(i / 60)).padStart(2, "0")}:${String(i % 60).padStart(2, "0")}.000+00:00`;
const pxTexts = (message) => (message.notes || []).flatMap((n) => (n.messages || []).map((m) => m.text));

// A vault adapter over a real folder, with the semantics of Node's file system:
// a rename replaces its target and fails while another process holds it open
// without share-delete access on Windows.
function pxAdapter(root) {
  const abs = (p) => path.join(root, p);
  return {
    async read(p) { return fs.promises.readFile(abs(p), "utf8"); },
    async write(p, d) { await fs.promises.writeFile(abs(p), d, "utf8"); },
    async remove(p) { await fs.promises.unlink(abs(p)); },
    async exists(p) { return fs.existsSync(abs(p)); },
    async rename(from, to) { await fs.promises.rename(abs(from), abs(to)); },
    async stat(p) { const s = await fs.promises.stat(abs(p)); return { mtime: s.mtimeMs, ctime: s.ctimeMs, size: s.size, type: "file" }; },
    async list(dir) {
      const names = fs.existsSync(abs(dir)) ? await fs.promises.readdir(abs(dir)) : [];
      const files = names.filter((n) => fs.statSync(abs(`${dir}/${n}`)).isFile()).map((n) => `${dir}/${n}`);
      return { files, folders: [] };
    },
  };
}

// A project folder holding a `.compass` vault that is also the Obsidian vault,
// with the record, its page, the layer and the review's request.
function pxVault(t) {
  const base = pxTempDir("compass-page-adv-");
  t.after(() => { pxRemoveTree(base); });
  const project = path.join(base, "project");
  const vault = path.join(project, ".compass");
  const put = (rel, text) => { fs.mkdirSync(path.dirname(path.join(vault, rel)), { recursive: true }); fs.writeFileSync(path.join(vault, rel), text); };
  put(PG_REC, "# Probe record\n");
  put(PG_PAGE, PG_DECK);
  put(`${PLUGIN_DIR}/notes.js`, PG_LAYER);
  put(`${PG_DIR}/1.request.json`, JSON.stringify({ id: "1", surface: "obsidian", file: PG_REC, files: [{ file: PG_REC }, { file: PG_PAGE }], title: "T", return: true, revisable: true }));
  fs.mkdirSync(path.join(vault, ".obsidian"), { recursive: true });
  fs.writeFileSync(path.join(project, ".gitignore"), ".compass/tmp/\n.compass/.obsidian/\n");
  const env = { ...process.env, CLAUDE_PROJECT_DIR: project, COMPASS_OBSIDIAN_CONFIG: path.join(base, "obsidian.json"), GIT_CEILING_DIRECTORIES: base, PYTHONIOENCODING: "utf-8", PYTHONDONTWRITEBYTECODE: "1" };
  delete env.CLAUDE_CODE_SESSION_ID;
  const git = (...args) => {
    const r = pxChild.spawnSync("git", ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false", ...args], { cwd: project, env, encoding: "utf8" });
    assert.equal(r.status, 0, `git ${args.join(" ")}: ${r.stderr}`);
  };
  git("init", "-q");
  git("add", "-A");
  git("commit", "-q", "-m", "first");
  return { base, project, vault, env };
}

// Runs a Python command in the project; resolves to {code, out, err}.
function pxSpawn(v, argv) {
  return new Promise((resolve, reject) => {
    const child = pxChild.spawn(PX_PYTHON, argv, { cwd: v.project, env: v.env });
    let out = "";
    let err = "";
    child.stdout.on("data", (d) => { out += d; });
    child.stderr.on("data", (d) => { err += d; });
    child.on("error", reject);
    child.on("close", (code) => resolve({ code, out, err }));
  });
}
const pxReview = (v, ...args) => pxSpawn(v, [PX_COMPASS, "review", ...args]);
// Runs a Python program with the command line's folder as its first argument.
const pxPython = (v, source, args) => pxSpawn(v, ["-c", source, PX_CLI_DIR, ...args]);

// The review panel over a real folder, walked to the page; `seed` is a notes file body.
async function pxOpenReal(t, seed = null) {
  pgFresh();
  const v = pxVault(t);
  const notes = path.join(v.vault, PG_NOTES);
  if (seed) fs.writeFileSync(notes, JSON.stringify(seed, null, 2));
  const app = makeApp({ [PG_REC]: "# Probe record\n", [PG_PAGE]: PG_DECK });
  app.vault.adapter = pxAdapter(v.vault);
  const plugin = new CompassReview(app);
  await plugin.onload();
  await plugin.handler({ request: `${PG_DIR}/1.request.json` });
  await click(button(cardFor(app, "1"), "Next"));
  await sleep();
  const frame = await pgUntil(() => pgFrameIn(panelEl(app)), "the page frame in the review panel");
  await pgLoad(frame);
  await pgQuiet();
  return { ...v, app, plugin, frame, notes, lock: `${notes}.lock` };
}
const pxRead = (ctx) => JSON.parse(fs.readFileSync(ctx.notes, "utf8"));
const pxModified = (ctx) => ctx.app.listeners.modify(pgNotesFile(PG_NOTES));
const pxNote = (id, text, i, over = {}) => pgNote(id, { messages: [{ author: "human", at: pxAt(i), text }], ...over });
const pxFresh = (frame, base) => frame.contentWindow.posted.slice(base).map((p) => p.message);
const pxFailed = () => notices.filter((m) => /failed/.test(m));
// An app whose adapter renames over an existing file, as Obsidian's does.
async function pxLoaded(files) {
  const r = await loaded(files);
  pgTrack(r.app);
  return r;
}

describe("page adversarial: the page's own writes and Compass's side arrive in order", () => {
  // Adversarial where: a notes file read that began before a newer change (a
  // poll that waits on the disk while the vault's modify event delivers the
  // newer file) resolves last and posts its older status over the newer one, so
  // the page shows "working" again after "done" until the next poll.
  test("page adversarial: a slow read of the notes file cannot turn the page's status back after a newer one", async () => {
    const { app, plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const ad = app.vault.adapter;
    const realRead = ad.read;
    const gate = { armed: true, held: false, release: null };
    ad.read = async (p) => {
      const out = await realRead.call(ad, p);
      if (p === PG_NOTES && gate.armed && !gate.held) {
        gate.held = true;
        await new Promise((resolve) => { gate.release = resolve; });
      }
      return out;
    };
    const base = frame.contentWindow.posted.length;
    const working = { state: "working", text: "Reading", step: 1, of: 2, after_send: 1 };
    const done = { state: "done", text: "Finished", step: null, of: null, after_send: 1 };
    const file = (status, reply) => JSON.stringify(pgBody([pgNote("n1", { messages: [pgMsg("human", 0, "words of n1"), pgMsg("compass", 1, reply)] })], { status }));
    app.store.set(PG_NOTES, file(working, "REPLY-OLD"));
    const poll = plugin.recheck();
    await pgUntil(() => gate.held, "the poll holding its read of the older file");
    app.store.set(PG_NOTES, file(done, "REPLY-NEW"));
    await app.listeners.modify(pgNotesFile(PG_NOTES));
    gate.armed = false;
    gate.release();
    await poll;
    await pgQuiet();
    const states = pxFresh(frame, base).filter((m) => m.type === "status").map((m) => m.status.state);
    assert.ok(states.includes("done"), "the newer status reached the page");
    assert.equal(states[states.length - 1], "done", `the page's last status is the newest one, got ${states.join(", ")}`);
  });

  // Adversarial where: a review is closed (its marker written, or its request
  // removed) while its page is drawn, and the page is never told, so the human who
  // finished it is shown no word that Compass took the verdict; or the page is
  // told again on every later recheck.
  test("page adversarial: a page is told once that its review finished, whichever way the review closes", async (t) => {
    const ways = [
      { name: "a closed marker is written", close: (app) => app.store.set(`${PG_DIR}/1.closed`, "") },
      { name: "the request file is removed", close: (app) => app.store.delete(`${PG_DIR}/1.request.json`) },
    ];
    for (const way of ways) {
      await t.test(way.name, async () => {
        const { app, plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
        const told = () => pxFresh(frame, 0).filter((m) => m && m.type === "finished");
        assert.equal(told().length, 0, "an open review's page is not told it finished");
        way.close(app);
        await plugin.recheck();
        await plugin.recheck();
        await pgQuiet();
        assert.equal(told().length, 1, "the page is told once that the review finished");
      });
    }
  });

  // Adversarial where: a closed review's card and page leave the panel in the same
  // step the page is told, so the page never shows what it took; or the page stays
  // for ever when its message is never closed; or closing the message does not let
  // the review go.
  test("page adversarial: a closed review stays in the panel until its message is closed or the hold ends", async (t) => {
    await t.test("the page closes its message", async () => {
      const { app, plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
      app.store.set(`${PG_DIR}/1.closed`, "");
      await plugin.recheck();
      await pgQuiet();
      assert.ok(plugin.pending.has("1"), "the review stays while its page says what it took");
      assert.ok(pgFrameIn(panelEl(app)), "the page is still drawn");
      await plugin.recheck();
      assert.ok(plugin.pending.has("1"), "a later recheck does not end the hold early");
      await pgFromFrame(frame, { type: "finished-seen" });
      await pgQuiet();
      assert.equal(plugin.pending.has("1"), false, "the review leaves once its message was closed");
      assert.equal(pgFrameIn(panelEl(app)), null, "and its page is dropped");
    });
    await t.test("the hold ends by itself", async () => {
      const { app, plugin } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
      plugin.finishedHoldMs = 40;
      app.store.set(`${PG_DIR}/1.closed`, "");
      await plugin.recheck();
      assert.ok(plugin.pending.has("1"));
      await new Promise((r) => setTimeout(r, 120));
      assert.equal(plugin.pending.has("1"), false, "the review leaves when the hold has passed");
    });
    await t.test("a page that is not drawn does not hold the review", async () => {
      const { app, plugin } = await loaded({ ...reviewFiles("1", "docs/a.md"), "docs/a.md": "# A\n" });
      await plugin.handler({ request: `${PG_DIR}/1.request.json` });
      app.store.set(`${PG_DIR}/1.closed`, "");
      await plugin.recheck();
      assert.equal(plugin.pending.has("1"), false);
    });
  });

  // Adversarial where: the add-on's own write is read back by the vault's modify
  // event or by the next poll and posted to the page as if Compass had written
  // it, so every save is followed by replies, a status or a tour the page has.
  test("page adversarial: a save is not echoed back to the page by the modify event or the poll", async () => {
    const status = { state: "working", text: "Reading", step: 1, of: 3, after_send: 0 };
    const { app, plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")], { status, tour: [{ note: "n1", text: "Look here." }] })));
    await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n1"), pgNote("n2")]));
    await pgUntil(() => pgSavedRevs(frame).includes(1), "saved");
    const base = frame.contentWindow.posted.length;
    await app.listeners.modify(pgNotesFile(PG_NOTES));
    await plugin.recheck();
    await pgQuiet();
    assert.deepEqual(pxFresh(frame, base), [], "nothing is posted for a file the page already has");
  });
});

describe("page adversarial: a page in the view panel with no review listing it", () => {
  const says = /\bnot\s+(?:being\s+)?(?:saved|kept|stored)\b|(?:isn't|is not|aren't|are not|won't be|will not be|cannot be|can't be)\s+(?:saved|kept|stored)\b|\bnothing\s+(?:is\s+|will be\s+)?(?:saved|kept|stored)\b/i;

  // Adversarial where: the layer is drawn in a frame whose notes go nowhere (no
  // review lists the record, or a review lists the record but not the page), the
  // human writes notes, the layer shows "Saving" for ever, and the notes vanish
  // with nothing on screen saying they are not kept.
  test("page adversarial: a page whose notes cannot be saved either offers no note-taking or says they are not saved", async (t) => {
    const rows = [
      { name: "no review lists the record", request: false },
      { name: "a review lists the record but not its page", request: true },
    ];
    for (const row of rows) {
      await t.test(row.name, async () => {
        pgFresh();
        const { app, plugin } = await pxLoaded({
          "docs/a.md": "# A\n", "docs/a.html": PG_DECK, [`${PLUGIN_DIR}/notes.js`]: PG_LAYER,
          ...(row.request ? reviewFiles("1", "docs/a.md") : {}),
        });
        if (row.request) await plugin.handler({ request: `${PG_DIR}/1.request.json` });
        await openDoc(app, "docs/a.md");
        await plugin.openViewPanel();
        await settle();
        const frame = await pgUntil(() => pgFrameIn(viewEl(app)), "the page in the view panel");
        await pgLoad(frame);
        await pgQuiet();
        await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n1")]));
        assert.deepEqual([...app.store.keys()].filter((k) => /\.(notes|send)\./.test(k)), [], "nothing is saved");
        const offered = pgDoc(frame).includes(PG_LAYER_MARK);
        const hostText = viewEl(app).all().filter((e) => e !== frame).map((e) => e.text).join(" ");
        const frameText = pgOutsideScripts(pgDoc(frame)).replace(/<style[\s\S]*?<\/style>/gi, " ").replace(/<[^>]*>/g, " ");
        assert.ok(!offered || says.test(`${hostText} ${frameText}`), "the layer is offered and no words on screen tell the human that notes are not saved here");
      });
    }
  });

  // Adversarial where: the view panel's page of a record that a review lists
  // writes into another document's notes file, or into none, or into a file named
  // after a position no review gave it.
  test("page adversarial: a page the review lists saves into the notes file of its own position", async () => {
    pgFresh();
    const { app, plugin } = await pxLoaded(pgFiles());
    await plugin.handler({ request: `${PG_DIR}/1.request.json` });
    await openDoc(app, PG_REC);
    await plugin.openViewPanel();
    await settle();
    const frame = await pgUntil(() => pgFrameIn(viewEl(app)), "the page in the view panel");
    await pgLoad(frame);
    await pgQuiet();
    await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n1")]));
    await pgUntil(() => pgSavedRevs(frame).includes(1), "saved from the view panel");
    assert.deepEqual([...app.store.keys()].filter((k) => /\.notes\./.test(k)), [PG_NOTES]);
    assert.deepEqual(pgRead(app).notes.map((n) => n.id), ["n1"]);
  });

  // Adversarial where: the view panel shows a page and the review panel shows the
  // same page at once, each layer numbers its notes from its own list, and the
  // second frame's "n1" replaces the anchor of the first frame's "n1" when the
  // add-on merges them, so two notes become one under the later anchor; or a
  // frame holding an older copy of a note takes back what the other one resolved.
  test("page adversarial: two frames of one page keep what each one wrote", async (t) => {
    const twoFrames = async () => {
      const opened = await pgOpen();
      await openDoc(opened.app, PG_REC);
      await opened.plugin.openViewPanel();
      await settle();
      const viewFrame = await pgUntil(() => pgFrameIn(viewEl(opened.app)), "the page in the view panel");
      await pgLoad(viewFrame);
      await pgQuiet();
      return { ...opened, reviewFrame: opened.frame, viewFrame };
    };
    await t.test("each frame's first note is its own note", async () => {
      const { app, reviewFrame, viewFrame } = await twoFrames();
      const first = pgNote("n1", { anchor: { card_id: "c-finding", card: "Findings", quote: "FIRST-QUOTE" }, messages: [pgMsg("human", 0, "FIRST-WORDS")] });
      const second = pgNote("n1", { anchor: { card_id: "c-idea", card: "Ideas", quote: "SECOND-QUOTE" }, messages: [pgMsg("human", 1, "SECOND-WORDS")] });
      await pgFromFrame(reviewFrame, pgNotesMsg(1, [first]));
      await pgFromFrame(viewFrame, pgNotesMsg(1, [second]));
      await pgUntil(() => pgSavedRevs(viewFrame).includes(1), "the second frame saved");
      const holding = (word) => pgRead(app).notes.filter((n) => JSON.stringify(n.messages).includes(word));
      assert.equal(holding("FIRST-WORDS").length, 1);
      assert.equal(holding("SECOND-WORDS").length, 1);
      assert.notEqual(holding("FIRST-WORDS")[0], holding("SECOND-WORDS")[0], "the two thoughts are two notes");
      assert.equal(holding("FIRST-WORDS")[0].anchor.quote, "FIRST-QUOTE", "the first note keeps its own anchor");
      assert.equal(holding("SECOND-WORDS")[0].anchor.quote, "SECOND-QUOTE");
    });
    await t.test("a frame holding an older copy of a note does not take back what the other frame resolved", async () => {
      const { app, reviewFrame, viewFrame } = await twoFrames();
      const open = pgNote("n7", { resolved: false, messages: [pgMsg("human", 2, "SHARED-WORDS")] });
      await pgFromFrame(reviewFrame, pgNotesMsg(1, [open]));
      await pgFromFrame(viewFrame, pgNotesMsg(1, [open]));
      await pgFromFrame(reviewFrame, pgNotesMsg(2, [{ ...open, resolved: true }]));
      await pgUntil(() => pgSavedRevs(reviewFrame).includes(2), "resolved and saved");
      await pgFromFrame(viewFrame, pgNotesMsg(2, [{ ...open, messages: [...open.messages, pgMsg("human", 3, "A LATER LINE")] }]));
      await pgUntil(() => pgSavedRevs(viewFrame).includes(2), "the older copy saved");
      assert.equal(pgRead(app).notes.find((n) => n.id === "n7").resolved, true);
    });
  });
});

describe("page adversarial: the accepted move and what it leaves in the note", () => {
  // Adversarial where: an accepted move deletes a proposal that names another
  // card than the one moved to (a newer proposal Compass wrote meanwhile), or
  // deletes what the proposal said (the question to the human) from the thread,
  // or leaves the proposal so a reload offers the move the note already made.
  test("page adversarial: an accepted move drops only the proposal it carried out and keeps the question in the thread", async (t) => {
    const question = pgMsg("compass", 1, "Should this note move to the card c-idea? Accept the move on the page and it moves; until then it stays where it is.");
    const other = pgMsg("compass", 2, "Should this note move to the card c-sources?");
    const note = (proposal, messages) => pgNote("n1", { proposal, messages: [pgMsg("human", 0, "move me"), ...messages] });
    const rows = [
      { name: "the proposal names the card moved to", file: note({ card_id: "c-idea", at: pgAt(1) }, [question]), keeps: null },
      { name: "a newer proposal names another card", file: note({ card_id: "c-sources", at: pgAt(2) }, [question, other]), keeps: { card_id: "c-sources", at: pgAt(2) } },
    ];
    for (const row of rows) {
      await t.test(row.name, async () => {
        const { app, frame } = await pgOpen(pgSeed(pgBody([row.file])));
        await pgFromFrame(frame, { type: "move-accepted", note: "n1", card_id: "c-idea" });
        await pgUntil(() => pgRead(app).notes[0].anchor.card_id === "c-idea", "the anchor moved");
        const held = pgRead(app).notes[0];
        assert.deepEqual(held.proposal === undefined ? null : held.proposal, row.keeps);
        assert.deepEqual(held.messages, row.file.messages, "the thread, with the question, is whole");
        pgFresh();
        const again = await loaded(Object.fromEntries(app.store));
        await again.plugin.handler({ request: `${PG_DIR}/1.request.json` });
        await click(button(cardFor(again.app, "1"), "Next"));
        const reloaded = await pgUntil(() => pgFrameIn(panelEl(again.app)), "the frame after a reload");
        const state = JSON.parse(/<script type="application\/json" id="compass-notes-state">([\s\S]*?)<\/script>/.exec(pgDoc(reloaded))[1]);
        const proposal = state.saved.notes[0].proposal;
        assert.deepEqual(proposal === undefined ? null : proposal, row.keeps, "a reload offers only a move the note has not made");
      });
    }
  });
});

describe("page adversarial: closing a panel", () => {
  // Adversarial where: a review panel closed and opened five times leaves a
  // `message` listener on the window, a `load` listener on the frame, a second
  // frame or a timer behind each time.
  test("page adversarial: five open and close cycles add no listener, frame or timer", async () => {
    const { app, plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const timers = () => process.getActiveResourcesInfo().filter((r) => r === "Timeout").length;
    await pgQuiet();
    const listeners = pageState.listeners.message.length;
    const before = timers();
    for (let i = 0; i < 5; i++) {
      await closePanel(app);
      await plugin.openPanel();
      await pgQuiet();
    }
    assert.equal(pgFramesIn(panelEl(app)).length, 1, "one frame in the reopened panel");
    assert.equal(pageState.listeners.message.length, listeners, "no message listener is added by a cycle");
    assert.ok((frame.handlers.load || []).length <= 1, "the frame's load listener is not stacked");
    assert.ok(timers() <= before, "no timer is left running by a cycle");
  });

  // Adversarial where: the review panel is closed while its review stays pending,
  // and the periodic recheck keeps reading the notes file for a frame no one can
  // see, for as long as the review stays open.
  test("page adversarial: a closed review panel's notes file is not read again by the recheck", async () => {
    const { app, plugin } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    await closePanel(app);
    plugin.refresh();
    const reads = [];
    const ad = app.vault.adapter;
    const realRead = ad.read;
    ad.read = async (p) => { if (p === PG_NOTES) reads.push(p); return realRead.call(ad, p); };
    await plugin.recheck();
    await plugin.recheck();
    await pgQuiet();
    assert.equal(reads.length, 0, `a closed panel's notes file is not read again, ${reads.length} reads`);
  });

  // Adversarial where: the view panel's frame outlives its leaf, so a recheck keeps
  // reading the notes file for a page no one sees.
  test("page adversarial: a closed view panel's page is not read or driven again", async () => {
    pgFresh();
    const { app, plugin } = await loaded(pgFiles(pgSeed(pgBody([pgNote("n1")]))));
    await plugin.handler({ request: `${PG_DIR}/1.request.json` });
    await openDoc(app, PG_REC);
    let frame = null;
    for (let i = 0; i < 5; i++) {
      await plugin.openViewPanel();
      await settle();
      frame = await pgUntil(() => pgFrameIn(viewEl(app)), "the page in the view panel");
      await closePanel(app);
      plugin.refresh();
    }
    const reads = [];
    const ad = app.vault.adapter;
    const realRead = ad.read;
    ad.read = async (p) => { if (p === PG_NOTES) reads.push(p); return realRead.call(ad, p); };
    const base = frame.contentWindow.posted.length;
    app.store.set(PG_NOTES, JSON.stringify(pgBody([pgNote("n1", { messages: [pgMsg("human", 0, "words of n1"), pgMsg("compass", 1, "REPLY-AFTER-CLOSE")] })])));
    await app.listeners.modify(pgNotesFile(PG_NOTES));
    await plugin.recheck();
    await pgQuiet();
    assert.deepEqual(pxFresh(frame, base), [], "a closed view panel's frame is handed nothing");
    assert.equal(reads.length, 0, `its notes file is not read again, ${reads.length} reads`);
  });

  // Adversarial where: the id a draft, a move or a send names is read before the first save of the
  // page's notes ran, or that save failed, so it lands on the note another page wrote under that id.
  test("page adversarial: what follows a page's first save reaches the page's own note, though the save waits or failed", async (t) => {
    const theirs = pgNote("n1", { anchor: { card_id: "c-finding", quote: "theirs" }, messages: [pgMsg("human", 0, "their words")] });
    const mine = pgNote("n1", { anchor: { card_id: "c-idea", quote: "mine" }, messages: [pgMsg("human", 1, "my words")] });
    const follow = {
      draft: { message: { type: "draft", note: "n1", text: "half typed" }, check: (body) => assert.deepEqual(body.drafts, { n2: "half typed" }) },
      move: { message: { type: "move-accepted", note: "n1", card_id: "c-new" }, check: (body) => assert.deepEqual(body.notes.map((n) => n.anchor.card_id), ["c-finding", "c-new"]) },
    };
    const openBeside = async () => {
      const page = await pgOpen();
      page.app.store.set(PG_NOTES, JSON.stringify(pgBody([theirs])));
      return page;
    };
    // The page's save is refused by the disk until the function this returns is called.
    const refuseSave = async ({ app, frame }) => {
      const ad = app.vault.adapter;
      const real = ad.rename;
      ad.rename = async (from, to) => { if (to === PG_NOTES) throw new Error("disk full"); return real.call(ad, from, to); };
      await pgFromFrame(frame, pgNotesMsg(1, [mine]));
      await pgUntil(() => notices.some((n) => /saving notes failed - disk full/.test(n)), "the failed save", 8000);
      return () => { ad.rename = real; };
    };
    for (const failed of [false, true]) {
      for (const [name, { message, check }] of Object.entries(follow)) {
        await t.test(`${name}, the save ${failed ? "failed" : "waits"}`, async () => {
          const page = await openBeside();
          if (failed) (await refuseSave(page))();
          else await pgDeliver(page.frame, pgNotesMsg(1, [mine]));
          await pgFromFrame(page.frame, message);
          await pgUntil(() => pgRead(page.app).notes.length === 2, "the page's note in the file");
          await pgQuiet();
          const body = pgRead(page.app);
          assert.deepEqual(body.notes.map((n) => [n.id, n.messages.map((m) => m.text)]), [["n1", ["their words"]], ["n2", ["my words"]]]);
          check(body);
        });
      }
    }
    await t.test("a send, the save failed", async () => {
      const page = await openBeside();
      (await refuseSave(page))();
      await pgFromFrame(page.frame, { type: "send", n: 1, at: pgAt(5), notes: ["n1"] });
      assert.deepEqual([...page.app.store.keys()].filter((k) => /\.send\./.test(k)), [], "another page's note is not sent in its place");
    });
    await t.test("a send, the save of the words failed after the mark was stored", async () => {
      const page = await openBeside();
      await pgFromFrame(page.frame, pgNotesMsg(1, [{ ...mine, messages: [] }]));
      assert.equal(pgRead(page.app).notes.length, 2, "the mark is stored");
      (await refuseSave(page))();
      const send = { type: "send", n: 1, at: pgAt(5), notes: ["n1"] };
      const sends = () => [...page.app.store.keys()].filter((k) => /\.send\./.test(k)).length;
      await pgFromFrame(page.frame, send);
      assert.equal(sends(), 0, "its words are in no file");
      await pgFromFrame(page.frame, pgNotesMsg(2, [mine]));
      await pgFromFrame(page.frame, send);
      assert.equal(sends(), 1);
    });
    await t.test("a mark moved before it has words stays one note with its draft", async () => {
      const page = await pgOpen();
      const mark = (quote) => pgNote("n1", { anchor: { card_id: "c-idea", quote }, messages: [] });
      await pgFromFrame(page.frame, pgNotesMsg(1, [mark("here")]));
      await pgFromFrame(page.frame, { type: "draft", note: "n1", text: "half typed" });
      await pgFromFrame(page.frame, pgNotesMsg(2, [mark("there")]));
      const body = pgRead(page.app);
      assert.deepEqual([body.notes.map((n) => [n.id, n.anchor.quote]), body.drafts], [[["n1", "there"]], { n1: "half typed" }]);
    });
    await t.test("a save that waits while Obsidian draws the frame again", async () => {
      const page = await openBeside();
      const ad = page.app.vault.adapter;
      const real = ad.rename;
      let letGo;
      const held = new Promise((r) => { letGo = r; });
      ad.rename = async (from, to) => { if (to === PG_NOTES) await held; return real.call(ad, from, to); };
      await pgDeliver(page.frame, { type: "tour", seen: true, round: 1 });
      await pgDeliver(page.frame, pgNotesMsg(1, [mine]));
      await pgLoad(page.frame);
      await pgQuiet();
      await pgLoad(page.frame);
      letGo();
      await pgUntil(() => pgRead(page.app).notes.length === 2, "the page's note in the file");
      await pgQuiet();
      const more = { ...theirs, messages: [...theirs.messages, pgMsg("human", 3, "one more")] };
      await pgFromFrame(page.frame, pgNotesMsg(1, [more]));
      assert.deepEqual(pgRead(page.app).notes.map((n) => [n.id, n.messages.map((m) => m.text)]),
        [["n1", ["their words", "one more"]], ["n2", ["my words"]]]);
    });
    await t.test("an id another page took after the save failed", async () => {
      const page = await openBeside();
      const letGo = await refuseSave(page);
      letGo();
      const later = pgNote("n2", { anchor: { card_id: "c-overview", quote: "later" }, messages: [pgMsg("human", 2, "later words")] });
      page.app.store.set(PG_NOTES, JSON.stringify(pgBody([theirs, later])));
      await pgFromFrame(page.frame, pgNotesMsg(2, [mine]));
      await pgUntil(() => pgRead(page.app).notes.length === 3, "the page's note in the file");
      assert.deepEqual(pgRead(page.app).notes.map((n) => n.messages.map((m) => m.text)), [["their words"], ["later words"], ["my words"]]);
    });
  });

  // Adversarial where: a message from the frame of a review that was answered (or
  // whose frame was taken away) is still written, so a late save recreates a
  // notes file for a review the human closed.
  test("page adversarial: a message from the frame of an answered review writes nothing", async () => {
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n0")])));
    await click(button(cardFor(app, "1"), "Approve all"));
    await sleep();
    const before = app.store.get(PG_NOTES);
    await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n0"), pgNote("n-late")]));
    await pgFromFrame(frame, { type: "send", n: 1, at: pgAt(5), notes: ["n0"] });
    await pgFromFrame(frame, { type: "draft", note: "n0", text: "LATE-DRAFT" });
    assert.equal(app.store.get(PG_NOTES), before, "the notes file is as the answer left it");
    assert.deepEqual([...app.store.keys()].filter((k) => /\.send\./.test(k)), []);
    assert.deepEqual(pgErrors, []);
  });
});

describe("page adversarial: the frame before the page's own style loads", () => {
  const luminance = (hex) => {
    const h = hex.replace("#", "");
    const full = h.length === 3 ? [...h].map((c) => c + c).join("") : h.slice(0, 6);
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) / 255);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  // The page as the browser's parser sees its markup: comments and script bodies removed.
  const live = (html) => pgOutsideScripts(html).replace(/<!--[\s\S]*?-->/g, "");

  // Adversarial where: the dark background rule is placed after the page's own
  // style (so the page's white shows first), lands inside a comment or script
  // string that holds the text "<head>" (so it never applies), or is missing for
  // a page with no head.
  test("page adversarial: a dark background rule comes first in the live markup of the frame, whatever the page's head looks like", async (t) => {
    const own = "<style>body{background:#fff}</style>";
    const rows = [
      { name: "the deck page", page: PG_DECK },
      { name: "a comment that mentions the head tag comes first", page: `<!doctype html><!-- the <head> follows --><html><head>${own}</head><body><p data-card-id="c1">Alpha</p></body></html>` },
      { name: "a script string that mentions the head tag comes first", page: `<!doctype html><script>var a = "<head>";</script><html><head>${own}</head><body><p>Alpha</p></body></html>` },
      { name: "no head and no html tag", page: `${own}<p data-card-id="c1">Alpha</p>` },
      { name: "a head tag with attributes in capitals", page: `<HTML><HEAD profile="x">${own}</HEAD><BODY><p>Alpha</p></BODY></HTML>` },
    ];
    for (const row of rows) {
      await t.test(row.name, async () => {
        const { frame } = await pgOpen({}, { page: row.page });
        const markup = live(pgDoc(frame));
        const firstStyle = /<style[^>]*>([\s\S]*?)<\/style>/i.exec(markup);
        assert.ok(firstStyle, "a style element is in the live markup");
        const colour = /background(?:-color)?\s*:\s*(#[0-9a-f]{3,8})\b/i.exec(firstStyle[1]);
        assert.ok(colour, `the first style sets a background, got ${firstStyle[1].slice(0, 80)}`);
        assert.ok(luminance(colour[1]) < 0.2, `the first background is dark, got ${colour[1]}`);
        const ownAt = markup.indexOf("background:#fff");
        assert.ok(ownAt < 0 || markup.indexOf(firstStyle[0]) < ownAt, "the dark rule comes before the page's own style");
      });
    }
  });

  // Adversarial where: the frame element and the slots around it have no dark
  // background, so before the srcdoc paints the panel shows a white rectangle.
  test("page adversarial: the frame and its slots are dark before anything loads", () => {
    const css = fs.readFileSync(path.join(__dirname, "..", "compass-review", "styles.css"), "utf8");
    const blocks = [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^}]*)\}/g)].map((m) => ({ selectors: m[1].split(",").map((s) => s.trim()), body: m[2] }));
    const bodyOf = (selector) => blocks.filter((b) => b.selectors.includes(selector)).map((b) => b.body).join("\n");
    const variable = /--compass-page-bg:\s*(#[0-9a-f]{3,8})/i.exec(css);
    assert.ok(variable && luminance(variable[1]) < 0.2, "the page background variable is dark");
    for (const selector of [".compass-page-frame", ".compass-review-page-slot", ".compass-view-page-frame"]) {
      assert.match(bodyOf(selector), /background:\s*(?:var\(--compass-page-bg\)|#[0-9a-f]{3,6})/i, `${selector} paints a background`);
    }
    assert.match(bodyOf(".compass-page-frame"), /color-scheme:\s*dark/);
  });

  // Adversarial where: a reload of the frame (its second load, a redraw of the
  // panel) changes the sandbox, adds a `src`, or builds the new document without
  // the dark rule or from a stale notes file.
  test("page adversarial: after reloads the frame is still sandboxed to allow-scripts only and the new document is built from the file", async () => {
    const { app, plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")], { draft: "OLD-DRAFT", draft_note: "n1" })));
    await pgFromFrame(frame, { type: "draft", note: "n1", text: "NEWEST-DRAFT" });
    await pgUntil(() => pgRead(app).draft === "NEWEST-DRAFT", "the draft in the file");
    await pgLoad(frame);
    await pgQuiet();
    app.wsListeners["layout-change"]();
    await plugin.recheck();
    await pgQuiet();
    assert.deepEqual(pgFramesIn(panelEl(app)), [frame]);
    assert.equal(pgAttr(frame, "sandbox"), "allow-scripts");
    assert.equal(pgAttr(frame, "src"), undefined);
    assert.ok(pgDoc(frame).includes("NEWEST-DRAFT") && !pgDoc(frame).includes("OLD-DRAFT"), "the reloaded page holds the draft as the file holds it");
    assert.ok(/background:#12161c/.test(pgDoc(frame)), "the reloaded document carries the dark rule");
    pgAssertSandboxed(frame);
  });
});

describe("page adversarial: a page posting forged messages", () => {
  // Adversarial where: fields inside the notes a page sends (a path as a note id,
  // a `file` or `path` key inside a note or its anchor, a `rev` that is a path or
  // not a number, a send naming ids that are paths) steer a write outside the
  // review's notes file, name another document, or are answered "saved".
  test("page adversarial: nothing a page puts inside its notes or numbers can write another file", async () => {
    const { app, history, frame } = await pgOpen(pgSeed(pgBody([pgNote("n0")])));
    const hostile = pgNote("../../evil", { file: PG_REC, path: "../../evil.json", target: `${PG_DIR}/1.verdict.json`, anchor: { card_id: "c-finding", card: "Findings", quote: "q", file: PG_REC, path: "../x" }, messages: [{ author: "human", at: pgAt(1), text: "x", file: PG_REC }] });
    const rows = [
      { type: "notes", rev: "../../evil", notes: [hostile] },
      { type: "notes", rev: { toString: "x" }, notes: [hostile] },
      { type: "notes", rev: -1, notes: [hostile] },
      { type: "notes", rev: 1.5, notes: [hostile] },
      { type: "send", n: "../../evil", at: "../../evil", notes: ["../../evil", { path: "x" }, null] },
      { type: "draft", note: "../../evil", text: "t" },
      { type: "tour", seen: true, round: "../x" },
      { type: "move-accepted", note: "../../evil", card_id: "../x" },
    ];
    for (const row of rows) await pgFromFrame(frame, row);
    await pgQuiet();
    const own = (p) => p === PG_NOTES || p.startsWith(`${PG_NOTES}.`) || p === `${PG_DIR}/1.seen` || /^tmp\/review\/1\.send\.1\.json(\.[a-z0-9]+\.tmp)?$/.test(p);
    const touched = [...new Set(history.map((h) => h.path))].filter((p) => !own(p));
    assert.deepEqual(touched, [], "only the review's notes file, its send file and their temporary files are written");
    assert.deepEqual([...app.store.keys()].filter((k) => /evil|verdict/.test(k)), []);
    assert.deepEqual([...app.store.keys()].filter((k) => /\.send\.\d+\.json$/.test(k)), [`${PG_DIR}/1.send.1.json`], "a send takes the next number whatever number the page names");
    assert.deepEqual(Object.keys(JSON.parse(app.store.get(`${PG_DIR}/1.send.1.json`))).sort(), ["at", "file", "id", "index", "n"]);
    const body = pgRead(app);
    assert.deepEqual([body.id, body.index, body.file], ["1", 1, PG_PAGE]);
    assert.ok(pgSavedRevs(frame).every((r) => Number.isInteger(r)), `saved answers carry integer revs, got ${JSON.stringify(pgSavedRevs(frame))}`);
  });
});

describe("page adversarial: notes saved in quick succession", () => {
  // Adversarial where: twenty saves sent without waiting (each listing every
  // earlier note, as the layer does, or only its own) lose a note when two writes
  // overlap or the queue drops one on an error, or "saved" is posted for a
  // revision before its notes are on disk, or out of order.
  test("page adversarial: twenty notes sent at once all end on disk and each is answered saved in order", async (t) => {
    for (const mode of ["each message lists every note so far", "each message lists only its own note"]) {
      await t.test(mode, async () => {
        const { app, frame } = await pgOpen();
        const all = Array.from({ length: 20 }, (_, i) => pxNote(`n${i + 1}`, `WORDS-${i + 1}`, i));
        await Promise.all(all.map((note, i) => pgDeliver(frame, pgNotesMsg(i + 1, mode.includes("every") ? all.slice(0, i + 1) : [note]))));
        await pgUntil(() => pgSavedRevs(frame).includes(20), "saved 20", 5000);
        await pgQuiet();
        assert.deepEqual(pgRead(app).notes.map((n) => n.id).sort(), all.map((n) => n.id).sort());
        assert.deepEqual(pgSavedRevs(frame), Array.from({ length: 20 }, (_, i) => i + 1), "every revision answered, in order");
        assert.deepEqual(pgLeftovers(app), [], "no temporary or lock file stays");
        assert.deepEqual(pgErrors, []);
      });
    }
  });
});

describe("page adversarial: the real command line and the add-on over one notes file", () => {
  // Adversarial where: the notes file the add-on writes is not one `compass review`
  // reads (a field missing or renamed, a deleted or resolved note counted as open,
  // the send not handed on), a reply, status, tour or move proposal the command
  // line writes does not reach the page, or the command line can no longer read
  // the file after the add-on has moved a note.
  test("page adversarial: compass review reads every note the add-on wrote and its replies, status, tour and proposal reach the page", async (t) => {
    const ctx = await pxOpenReal(t);
    const open = pxNote("n1", "first words of n1", 0);
    const resolved = pxNote("n2", "resolved words", 1, { resolved: true });
    const deleted = pxNote("n3", "deleted words", 2, { deleted: true });
    const bad = pxNote("n4", "second open words", 3, { kind: "bad", anchor: { card_id: "c-idea", card: "Ideas", quote: "a quote" } });
    await pgFromFrame(ctx.frame, pgNotesMsg(1, [open, resolved, deleted, bad]));
    await pgFromFrame(ctx.frame, { type: "draft", note: "n1", text: "HALF-TYPED" });
    await pgFromFrame(ctx.frame, { type: "send", n: 1, at: pxAt(10), notes: ["n1", "n4"] });
    await pgUntil(() => fs.existsSync(path.join(ctx.vault, PG_DIR, "1.send.1.json")), "the send file");

    const waited = await pxReview(ctx, "--wait", "1", "--timeout", "10");
    assert.equal(waited.code, 0, waited.out + waited.err);
    assert.match(waited.out, /^sent 1 1: specs\/probe\.html: 2 open notes$/m);
    assert.match(waited.out, /^note n1 note card "Findings": "400 files in 12 seconds"$/m);
    assert.match(waited.out, /^note n4 bad card "Ideas": "a quote"$/m);
    for (const left of ["n2", "n3", "resolved words", "deleted words"]) assert.ok(!waited.out.includes(left), `${left} is not handed on`);
    assert.ok(waited.out.includes("first words of n1") && waited.out.includes("second open words"));

    const base = ctx.frame.contentWindow.posted.length;
    const replied = await pxReview(ctx, "--reply", "1", "n1", "REPLY-FROM-CLI");
    assert.equal(replied.code, 0, replied.err);
    await pxModified(ctx);
    const seen = await pgUntil(() => pxFresh(ctx.frame, base).find((m) => m.type === "replies" && pxTexts(m).includes("REPLY-FROM-CLI")), "the reply on the page");
    assert.equal(seen.notes.find((n) => n.id === "n1").messages.at(-1).author, "compass");
    assert.equal(pxRead(ctx).draft, "HALF-TYPED", "the command line's write keeps the draft");
    assert.equal(pxRead(ctx).draft_note, "n1");

    const progressed = await pxReview(ctx, "--progress", "1", "working", "On it", "--step", "2", "--of", "5");
    assert.equal(progressed.code, 0, progressed.err);
    await pxModified(ctx);
    const status = await pgUntil(() => pxFresh(ctx.frame, base).find((m) => m.type === "status"), "the status on the page");
    const { at, ...stored } = status.status;
    assert.ok(Number.isFinite(Date.parse(at)), "the status carries the time it was written");
    assert.deepEqual(stored, { state: "working", text: "On it", step: 2, of: 5, after_send: 1, after_answers: 0 });

    const steps = path.join(ctx.base, "steps.json");
    fs.writeFileSync(steps, JSON.stringify([{ note: "n1", text: "The card now names the gate." }]));
    const toured = await pxReview(ctx, "--tour", "1", steps);
    assert.equal(toured.code, 0, toured.err);
    await ctx.plugin.recheck();
    const tour = await pgUntil(() => pxFresh(ctx.frame, base).find((m) => m.type === "tour"), "the tour on the page, through the poll");
    assert.deepEqual(tour.steps, [{ note: "n1", text: "The card now names the gate." }]);

    const proposed = await pxReview(ctx, "--propose-move", "1", "n1", "c-idea");
    assert.equal(proposed.code, 0, proposed.err);
    await pxModified(ctx);
    const proposal = await pgUntil(() => pxFresh(ctx.frame, base).filter((m) => m.type === "replies").map((m) => m.notes.find((n) => n.id === "n1")).find((n) => n && n.proposal), "the proposal on the page");
    assert.equal(proposal.proposal.card_id, "c-idea");

    await pgFromFrame(ctx.frame, { type: "move-accepted", note: "n1", card_id: "c-idea" });
    await pgUntil(() => pxRead(ctx).notes[0].anchor.card_id === "c-idea", "the anchor moved");
    const moved = pxRead(ctx).notes[0];
    assert.ok(moved.messages.some((m) => m.author === "compass" && m.text.includes("c-idea")), "the question stays in the thread");
    const after = await pxReview(ctx, "--reply", "1", "n1", "REPLY-AFTER-MOVE");
    assert.equal(after.code, 0, `the command line still reads the file after the move: ${after.err}`);
    assert.ok(pxRead(ctx).notes[0].messages.some((m) => m.text === "REPLY-AFTER-MOVE"));
    const again = await pxReview(ctx, "--wait", "1", "--timeout", "2");
    assert.doesNotMatch(again.out, /^sent /m, "the send is handed on once");
    assert.deepEqual(pxFailed(), []);
  });

  // Adversarial where: the add-on writes while the command line holds its turn on
  // the file, or the command line writes while the add-on holds its own, because
  // the two do not take the same lock file, so one write replaces the other.
  test("page adversarial: the add-on and compass review take the same lock file and a write made while one holds it is kept", async (t) => {
    const ctx = await pxOpenReal(t, pgBody([pgNote("n1")]));
    const ad = ctx.app.vault.adapter;
    const realRename = ad.rename.bind(ad);
    const gate = { reached: false, release: null, lockSeen: null };
    ad.rename = async (from, to) => {
      if (to === PG_NOTES) {
        gate.lockSeen = fs.existsSync(ctx.lock);
        gate.reached = true;
        await new Promise((resolve) => { gate.release = resolve; });
      }
      return realRename(from, to);
    };
    await pgDeliver(ctx.frame, pgNotesMsg(1, [pgNote("n1", { messages: [pgMsg("human", 0, "words of n1"), pgMsg("human", 2, "PAGE-LINE")] }), pgNote("n2")]));
    await pgUntil(() => gate.reached, "the add-on at its rename");
    assert.equal(gate.lockSeen, true, "the add-on holds <notes file>.lock while it writes");
    let finished = false;
    const cli = pxReview(ctx, "--reply", "1", "n1", "REPLY-WHILE-LOCKED").then((r) => { finished = true; return r; });
    await pgSleep(900);
    assert.equal(finished, false, "the command line waits for the add-on's turn");
    assert.ok(!fs.readFileSync(ctx.notes, "utf8").includes("REPLY-WHILE-LOCKED"));
    gate.release();
    const out = await cli;
    assert.equal(out.code, 0, out.err);
    await pgUntil(() => pgSavedRevs(ctx.frame).includes(1), "saved");
    const body = pxRead(ctx);
    assert.deepEqual(pgIds(body).sort(), ["n1", "n2"]);
    const texts = body.notes.find((n) => n.id === "n1").messages.map((m) => m.text);
    assert.ok(texts.includes("PAGE-LINE") && texts.includes("REPLY-WHILE-LOCKED"), `both writes survive, got ${texts.join(" | ")}`);
    assert.equal(fs.existsSync(ctx.lock), false, "no lock file stays");
  });

  // Adversarial where: the add-on writes while a lock the command line holds is in
  // place (it takes no turn), or it removes a lock that is not its own.
  test("page adversarial: the add-on waits for a lock the command line holds and leaves that lock alone", async (t) => {
    const ctx = await pxOpenReal(t, pgBody([pgNote("n1")]));
    fs.writeFileSync(ctx.lock, "");
    const before = fs.readFileSync(ctx.notes, "utf8");
    await pgDeliver(ctx.frame, pgNotesMsg(1, [pgNote("n1"), pgNote("n2")]));
    await pgSleep(400);
    assert.equal(fs.readFileSync(ctx.notes, "utf8"), before, "nothing is written while the other writer holds the lock");
    assert.deepEqual(pgSavedRevs(ctx.frame), []);
    assert.equal(fs.existsSync(ctx.lock), true, "the add-on does not remove a lock it does not hold");
    fs.unlinkSync(ctx.lock);
    await pgUntil(() => pgSavedRevs(ctx.frame).includes(1), "saved once the lock is gone", 3000);
    assert.deepEqual(pgIds(pxRead(ctx)).sort(), ["n1", "n2"]);
  });

  // Adversarial where: a lock a dead writer left (older than the command line's
  // thirty seconds) holds the add-on for the whole wait, though the command line
  // takes such a lock over at once, so the page shows "Saving" for half a minute.
  test("page adversarial: a lock older than the command line's stale limit is taken over at once", async (t) => {
    const ctx = await pxOpenReal(t, pgBody([pgNote("n1")]));
    fs.writeFileSync(ctx.lock, "");
    const old = new Date(Date.now() - 4 * PX_STALE_LOCK_SECONDS * 1000);
    fs.utimesSync(ctx.lock, old, old);
    try {
      await pgDeliver(ctx.frame, pgNotesMsg(1, [pgNote("n1"), pgNote("n2")]));
      await pgUntil(() => pgSavedRevs(ctx.frame).includes(1), "saved over a lock that is 2 minutes old", 3000);
    } finally {
      fs.rmSync(ctx.lock, { force: true });
      await pgQuiet();
    }
    assert.deepEqual(pgIds(pxRead(ctx)).sort(), ["n1", "n2"]);
  });

  // Adversarial where: the add-on checks that no lock exists and then writes its
  // own, so a lock the command line creates between the check and the write is
  // overwritten, both writers hold the turn at once and one write replaces the
  // other's.
  test("page adversarial: a lock another writer creates just after the add-on's check is not overwritten", async (t) => {
    const ctx = await pxOpenReal(t, pgBody([pgNote("n1")]));
    const ad = ctx.app.vault.adapter;
    const realExists = ad.exists.bind(ad);
    const realRename = ad.rename.bind(ad);
    const seen = { injected: false, released: false, renamedBeforeRelease: null };
    ad.exists = async (p) => {
      const there = await realExists(p);
      if (p === PG_NOTES + ".lock" && !there && !seen.injected) {
        seen.injected = true;
        fs.writeFileSync(ctx.lock, "");
        setTimeout(() => { seen.released = true; fs.rmSync(ctx.lock, { force: true }); }, 400);
      }
      return there;
    };
    ad.rename = async (from, to) => {
      if (to === PG_NOTES && seen.renamedBeforeRelease === null) seen.renamedBeforeRelease = !seen.released;
      return realRename(from, to);
    };
    await pgDeliver(ctx.frame, pgNotesMsg(1, [pgNote("n1"), pgNote("n2")]));
    await pgUntil(() => pgSavedRevs(ctx.frame).includes(1), "saved", 5000);
    assert.equal(seen.injected, true, "the other writer took its turn");
    assert.equal(seen.renamedBeforeRelease, false, "the add-on wrote while another writer held the turn");
  });

  // Adversarial where: the add-on's rename over the notes file fails once or twice
  // because another process has the file open for a moment (Windows refuses a
  // rename over an open file, and `compass review --wait` reads the file every
  // half second), the save is abandoned with a notice, and the human's last note
  // stays unsaved until another change; the command line retries such a rename.
  test("page adversarial: a rename that fails while another process holds the file is tried again", async () => {
    const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n0")])));
    const ad = app.vault.adapter;
    const realRename = ad.rename;
    let failures = 2;
    ad.rename = async (from, to) => {
      if (to === PG_NOTES && failures > 0) { failures -= 1; throw Object.assign(new Error("EPERM: operation not permitted, rename"), { code: "EPERM" }); }
      return realRename.call(ad, from, to);
    };
    await pgFromFrame(frame, pgNotesMsg(1, [pgNote("n0"), pgNote("n1")]));
    await pgQuiet();
    await pgSleep(300);
    assert.deepEqual(pgSavedRevs(frame), [1], "the save is answered once the file is free");
    assert.deepEqual(pgIds(pgRead(app)).sort(), ["n0", "n1"]);
    assert.deepEqual(pgLeftovers(app), [], "no temporary or lock file stays");
    assert.deepEqual(pxFailed(), [], "the human is not told the save failed");
  });
});

describe("page adversarial: the measuring script the frame runs", () => {
  // The page-side script is the last plain `<script>` of the frame document. It
  // runs here against a small stand-in for a browser page, with a spy for the layer.
  const box = (x, y, w, h) => ({ left: x, top: y, width: w, height: h });
  const textNode = (value, holder = "p", inLayer = false) => ({ nodeValue: value, parentNode: { nodeName: holder.toUpperCase(), closest: (sel) => (inLayer && sel === ".cn-layer" ? {} : null) } });
  // An element with attributes `map`, a rectangle and, for an element inside an svg, `svg: true`.
  const element = (name, map, rect, svg = false) => ({ nodeName: name, id: map.id || "", getAttribute: (k) => (k in map ? map[k] : null), getBoundingClientRect: () => rect, closest: (sel) => (svg && sel === "svg" ? {} : null) });

  function pxPage({ stateText, icons, cards, withDeck = true }) {
    const calls = { mounts: [], posted: [], listeners: { window: {}, document: {} }, goTo: [], received: [] };
    const attr = (map) => ({ getAttribute: (k) => (k in map ? map[k] : null) });
    const cardEls = cards.map((c) => ({
      ...attr({ "data-card-id": c.id }),
      getBoundingClientRect: () => c.rect,
      querySelector: (sel) => (sel === "h1,h2,h3,h4" ? (c.heading === undefined ? null : { textContent: c.heading }) : null),
      querySelectorAll: (sel) => (sel === "[id]" ? c.withIds || [] : []),
      textNodes: c.nodes || [],
    }));
    const slideEl = { ...attr({ "data-slide-id": "s1" }), querySelector: () => null, querySelectorAll: (sel) => (sel === "[data-card-id]" ? cardEls : []) };
    const api = { mount(options) { calls.mounts.push(options); return { receive: (m) => calls.received.push(m), viewSlide() {}, refresh() {} }; } };
    const win = {
      addEventListener: (type, fn) => { calls.listeners.window[type] = fn; },
      ...(withDeck ? { deckCurrent: () => "s1", deckGoTo: (id) => calls.goTo.push(id) } : {}),
    };
    const parent = { postMessage: (m, target) => calls.posted.push({ m, target }) };
    const doc = {
      getElementById: (id) => (id === "compass-notes-state" ? { textContent: stateText } : null),
      body: attr({ "data-icons": icons }),
      documentElement: { getBoundingClientRect: () => box(0, 0, 1000, 800) },
      querySelector: () => null,
      querySelectorAll: (sel) => (sel === "[data-slide-id]" ? [slideEl] : []),
      addEventListener: (type, fn) => { calls.listeners.document[type] = fn; },
      createTreeWalker: (card) => {
        let at = 0;
        return { nextNode: () => card.textNodes[at++] || null };
      },
      createRange: () => {
        const r = { setStart(node, i) { r.node = node; r.start = i; }, setEnd(node, i) { r.end = i; }, getBoundingClientRect: () => box(r.start * 10, 5, (r.end - r.start) * 10, 12) };
        return r;
      },
    };
    return { calls, win, parent, doc, api };
  }

  // Runs the frame's last plain script, which calls the layer's boot, on the stand-in page: the real
  // `boot` of notes.js reads the page's globals and mounts through the spy `mount` of `page.api`.
  // The mount options come back with `measure` and `goTo` bound to the page's globals, which boot's
  // functions read each time they run.
  async function pxBootstrapped(page, state = [pgNote("n1")]) {
    const { frame } = await pgOpen(pgSeed(pgBody(state)));
    const scripts = [...pgDoc(frame).matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
    const layer = require(path.join(__dirname, "..", "compass-review", "notes.js"));
    const onPage = (fn) => {
      const globals = ["document", "window", "NodeFilter"].map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]);
      Object.assign(globalThis, { document: page.doc, window: page.win, NodeFilter: { SHOW_TEXT: 4 } });
      try {
        return fn();
      } finally {
        for (const [k, d] of globals) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; }
      }
    };
    const realMount = layer.mount;
    page.win.CompassNotes = layer;
    layer.mount = page.api.mount;
    try {
      onPage(() => new Function("window", "document", "parent", "CompassNotes", scripts[scripts.length - 1])(page.win, page.doc, page.parent, layer));
    } finally {
      layer.mount = realMount;
    }
    const options = page.calls.mounts[0];
    const { measure, goTo } = options;
    return { ...options, measure: () => onPage(measure), goTo: (id) => onPage(() => goTo(id)) };
  }

  // Adversarial where: the layer is mounted with the notes file's state read from
  // the wrong place (nothing when the file holds notes), a page with no deck
  // navigation breaks the mount, an icon map that is absent or broken stops the
  // layer from starting, or the layer posts to a target other than the parent.
  test("page adversarial: the layer is mounted with the state of the notes file, the page's icons and its parent as host", async (t) => {
    const card = { id: "c1", rect: box(10, 20, 300, 100), heading: "Alpha" };
    const rows = [
      { name: "an icon map and a deck", icons: '{"note":"x"}', withDeck: true, want: { note: "x" } },
      { name: "no icon attribute", icons: null, withDeck: true, want: {} },
      { name: "a broken icon attribute", icons: "{not json", withDeck: true, want: {} },
      { name: "a page with no deck navigation", icons: "{}", withDeck: false, want: {} },
    ];
    for (const row of rows) {
      await t.test(row.name, async () => {
        const state = JSON.stringify({ saved: { notes: [{ id: "n9" }], draft: "D" }, sends: 7, seen_round: 4 });
        const page = pxPage({ stateText: state, icons: row.icons, cards: [card], withDeck: row.withDeck });
        const options = await pxBootstrapped(page);
        assert.deepEqual(options.icons, row.want);
        assert.deepEqual(options.saved, { notes: [{ id: "n9" }], draft: "D" });
        assert.equal(options.sends, 7);
        assert.equal(options.seenRound, 4);
        assert.equal(options.slide, row.withDeck ? "s1" : null);
        options.goTo("s2");
        assert.deepEqual(page.calls.goTo, row.withDeck ? ["s2"] : []);
        options.host.post({ type: "draft", note: "n9", text: "t" });
        assert.deepEqual(page.calls.posted, [{ m: { type: "draft", note: "n9", text: "t" }, target: "*" }]);
      });
    }
  });

  // Adversarial where: the state block is not whole JSON and the script throws
  // before the layer mounts, so the page has no notes at all; or a message to the
  // page from any window but its parent, or one that is not an object, reaches
  // the layer.
  test("page adversarial: a broken state block still mounts the layer and only the parent's object messages reach it", async () => {
    const page = pxPage({ stateText: '{"saved": {"notes": [', icons: "{}", cards: [{ id: "c1", rect: box(0, 0, 100, 50), heading: "Alpha" }] });
    const options = await pxBootstrapped(page);
    assert.deepEqual(options.saved, {});
    assert.equal(options.sends, 0);
    const listener = page.calls.listeners.window.message;
    listener({ source: { not: "the parent" }, data: { type: "saved", rev: 1 } });
    listener({ source: page.parent, data: "a string" });
    listener({ source: page.parent, data: null });
    assert.deepEqual(page.calls.received, [], "nothing reached the layer");
    listener({ source: page.parent, data: { type: "saved", rev: 1 } });
    assert.deepEqual(page.calls.received, [{ type: "saved", rev: 1 }]);
  });

  // Adversarial where: the words of a card are measured with offsets that do not
  // line up with the text (runs of spaces or line breaks counted as characters),
  // text of the layer itself, a script or a style joins the card's words, a card
  // that is not drawn gets word boxes, or a diagram part is given the wrong kind,
  // so a quote anchors to the wrong words and a mark lands on the wrong shape.
  test("page adversarial: a card's words, their boxes and its pictures are measured so that offsets slice the text", async () => {
    const withIds = [
      element("IMG", { id: "fig" }, box(30, 40, 50, 50)),
      element("svg", { id: "diagram" }, box(30, 100, 200, 80)),
      element("path", { id: "edge-1", class: "line" }, box(40, 110, 80, 4), true),
      element("g", { id: "gate", class: "box" }, box(40, 120, 60, 30), true),
      element("path", { id: "arrow-2", class: "" }, box(40, 160, 60, 4), true),
      element("g", { class: "no-id" }, box(0, 0, 1, 1), true),
      element("DIV", { id: "plain-div" }, box(0, 0, 1, 1)),
      element("SPAN", { id: "inside-nothing" }, box(0, 0, 1, 1)),
    ];
    const cards = [
      { id: "c-shown", rect: box(10, 20, 300, 100), heading: "  A   long\n title ", withIds, nodes: [textNode("  Alpha   beta\n"), textNode("var hidden = 1", "script"), textNode("body{x:1}", "style"), textNode("LAYER TEXT", "div", true), textNode("\n\tdelta"), textNode("   ")] },
      { id: "c-hidden", rect: box(0, 0, 0, 0), heading: undefined, nodes: [textNode("only words")] },
    ];
    const page = pxPage({ stateText: "{}", icons: "{}", cards });
    const options = await pxBootstrapped(page);
    const model = options.measure();
    assert.equal(model.slides.length, 1);
    assert.equal(model.slides[0].id, "s1");
    const [shown, hidden] = model.slides[0].cards;
    assert.equal(shown.id, "c-shown");
    assert.equal(shown.title, "A long title");
    assert.equal(shown.text, "Alpha beta delta");
    assert.deepEqual(shown.runs.map((r) => shown.text.slice(r.start, r.end)), ["Alpha", "beta", "delta"], "each run's offsets slice its own word");
    assert.deepEqual(shown.box, { x: 10, y: 20, w: 300, h: 100 }, "boxes are relative to the page origin");
    assert.deepEqual(shown.elements.map((e) => [e.id, e.kind]), [["fig", "picture"], ["diagram", "picture"], ["edge-1", "edge"], ["gate", "node"], ["arrow-2", "edge"]]);
    assert.equal(hidden.text, "only words");
    assert.deepEqual(hidden.runs, [], "a card that is not drawn has no word boxes");
    assert.equal(hidden.title, "c-hidden", "a card with no heading is named by its id");
  });
});

// ---- the page script is the note layer's own: the frame holds only the call ----

describe("page adversarial: the frame calls the layer's boot with a host that posts to its parent", () => {
  const lastPlainScript = (doc) => {
    const scripts = [...doc.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
    return scripts[scripts.length - 1];
  };
  // Runs the frame's last plain script with a spy for `CompassNotes.boot`; resolves to the host it was given.
  async function bootCall(parentFails = false) {
    const { frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const calls = { boots: [], posted: [], listeners: {} };
    const parent = { postMessage: (m, target) => { if (parentFails) throw new Error("no parent"); calls.posted.push({ m, target }); } };
    const api = { boot: (host) => { calls.boots.push(host); } };
    const win = { CompassNotes: api, addEventListener: (type, fn) => { (calls.listeners[type] = calls.listeners[type] || []).push(fn); } };
    const run = new Function("window", "document", "parent", "CompassNotes", lastPlainScript(pgDoc(frame)));
    run(win, {}, parent, api);
    return { calls, parent, doc: pgDoc(frame) };
  }

  // Adversarial where: the measuring script is still written into the frame as source text (a second
  // copy that drifts from the layer's), or the frame never calls the layer's boot.
  test("page adversarial: the frame text holds no copy of the measuring script and calls CompassNotes.boot", async () => {
    const { calls, doc } = await bootCall();
    assert.ok(!doc.includes("pageBootstrap"), "no pageBootstrap in the frame");
    assert.ok(!/createTreeWalker|getBoundingClientRect/.test(lastPlainScript(doc)), "the last script does not measure");
    assert.match(lastPlainScript(doc), /CompassNotes\.boot\s*\(/);
    assert.equal(calls.boots.length, 1, "boot is called once");
    assert.equal(typeof calls.boots[0].post, "function");
    assert.equal(typeof calls.boots[0].listen, "function");
  });

  // Adversarial where: the host posts to a target other than the parent or with an origin other than
  // "*", throws when the parent is gone, or hands the layer a message from another window or one that
  // is not an object.
  test("page adversarial: the frame's host posts to its parent and hands the layer only the parent's object messages", async () => {
    const { calls, parent } = await bootCall();
    const host = calls.boots[0];
    host.post({ type: "draft", note: "n1", text: "t" });
    assert.deepEqual(calls.posted, [{ m: { type: "draft", note: "n1", text: "t" }, target: "*" }]);
    const heard = [];
    host.listen((m) => heard.push(m));
    const listener = calls.listeners.message[0];
    listener({ source: { not: "the parent" }, data: { type: "saved", rev: 1 } });
    listener({ source: parent, data: "a string" });
    listener({ source: parent, data: null });
    assert.deepEqual(heard, [], "nothing reached the layer");
    listener({ source: parent, data: { type: "saved", rev: 1 } });
    assert.deepEqual(heard, [{ type: "saved", rev: 1 }]);
    const gone = await bootCall(true);
    assert.doesNotThrow(() => gone.calls.boots[0].post({ type: "draft", note: "n1", text: "t" }), "a frame with no parent has no host to tell");
  });
});

// ---- the merge of a page's notes into the notes file, shared with a Python port ----

describe("notes merge: the shared cases", () => {
  const CASES = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "cli", "tests", "fixtures", "notes_merge", "cases.json"), "utf8"));
  const exported = ["unionMessages", "claimNoteIds", "mergeNotes", "holdsNotes", "notesForFrame"];
  const clone = (v) => JSON.parse(JSON.stringify(v));

  // Adversarial where: the merge functions stay private to main.js, so the cases a second host
  // must satisfy cannot be run against the code the add-on runs.
  test("notes merge: the add-on exports the functions that merge a page's notes", () => {
    for (const name of exported) assert.equal(typeof CompassReview[name], "function", `CompassReview.${name}`);
  });

  // Adversarial where: the add-on and a second host differ on a message of one author and time with two
  // texts (keyed by author and time, as reviewlib's notes file doc says), on a time with no zone
  // (UTC in reviewlib; a reader's local zone in Date.parse, so the order depends on where it runs), or
  // on equal fields in another key order (equal in Python, unequal as JSON text); plus any drift in
  // renaming, the base copies, deleted staying deleted and the file's own fields surviving.
  test("notes merge: every case gives its file after, whatever time zone the reader runs in", async (t) => {
    const original = process.env.TZ;
    try {
      for (const zone of ["UTC", "Africa/Cairo", "Pacific/Auckland"]) {
        process.env.TZ = zone;
        for (const c of CASES.merge_cases) {
          await t.test(`${zone}: ${c.name}`, () => {
            const frame = { idMap: new Map(Object.entries(c.id_map)), base: new Map(Object.entries(clone(c.frame_base))) };
            if (c.loaded) frame.loaded = new Set(c.loaded);
            const file = clone(c.file_before);
            const claim = CompassReview.claimNoteIds(frame, clone(c.page_notes), file);
            const after = CompassReview.mergeNotes(file, claim.claimed, claim.bases);
            assert.deepEqual(after, c.file_after);
            assert.deepEqual(Object.fromEntries(frame.idMap), c.id_map_after || c.id_map, "the frame's renamed ids");
            if (c.frame_view) assert.deepEqual(CompassReview.notesForFrame(frame.idMap, after), c.frame_view, "the notes as the frame sees them");
            assert.equal(CompassReview.holdsNotes({ notes: after }, claim.claimed), true, "the file after holds what the page sent");
          });
        }
      }
    } finally {
      if (original === undefined) delete process.env.TZ; else process.env.TZ = original;
    }
  });

  // Adversarial where: holdsNotes compares message text (so the read-back of a message the first-seen
  // rule kept reads as lost and the page is never told saved), or holds a note with a message missing.
  test("notes merge: a notes file holds a page's notes when every note and message key of them is in it", () => {
    for (const c of CASES.holds_cases) assert.equal(CompassReview.holdsNotes({ notes: clone(c.file_notes) }, clone(c.notes)), c.holds, c.name);
  });
});

// ---- the merge of a page's notes: what only the code's own branches reveal ----

describe("notes merge post-build: field comparison and message times at their edges", () => {
  const fileNote = (extra) => ({ id: "n1", kind: "note", anchor: { card_id: "c", quote: "q" }, resolved: false, deleted: false, messages: [{ author: "human", at: "2026-03-04T10:00:00.000000+00:00", text: "hi" }], ...extra });

  // Merges a page note carrying `pageValue` for `field` over a file holding `fileValue`, with the page's base copy holding `baseValue`.
  const mergedField = (field, baseValue, pageValue, fileValue) => {
    const base = fileNote({ [field]: baseValue });
    const page = fileNote({ [field]: pageValue });
    const file = fileNote({ [field]: fileValue });
    return CompassReview.mergeNotes([file], [page], new Map([["n1", base]]))[0][field];
  };

  // Adversarial where: the page's value for a field is judged "unchanged" when it is a different value
  // (an array for an object, a number for its text, null for a missing key, a reordered list, a different
  // key set of the same size), so the page's edit is lost to the file; or judged "changed" when only the
  // key order of a nested object differs, so the page overwrites a newer value the file holds.
  test("notes merge post-build: a field is unchanged only when it is equal as data", async (t) => {
    const rows = [
      { name: "a nested object with its keys in another order is unchanged", base: { card_id: "c", quote: "q" }, page: { quote: "q", card_id: "c" }, file: { card_id: "c", quote: "newer" }, want: "file" },
      { name: "a list of objects with keys in another order is unchanged", base: [{ a: 1, b: 2 }], page: [{ b: 2, a: 1 }], file: [{ a: 9 }], want: "file" },
      { name: "keys reordered three levels down are unchanged", base: { x: { y: { a: 1, b: [{ c: 1, d: 2 }] } } }, page: { x: { y: { b: [{ d: 2, c: 1 }], a: 1 } } }, file: "newer", want: "file" },
      { name: "a list in another order is changed", base: [1, 2, 3], page: [3, 2, 1], file: [1, 2, 3, 4], want: "page" },
      { name: "a list with an element added is changed", base: [1, 2], page: [1, 2, 3], file: [1], want: "page" },
      { name: "a list with an element removed is changed", base: [1, 2], page: [1], file: [1, 2, 3], want: "page" },
      { name: "an array for an object holding the same index keys is changed", base: { 0: "a" }, page: ["a"], file: "newer", want: "page" },
      { name: "an object for an array holding the same index keys is changed", base: ["a"], page: { 0: "a" }, file: "newer", want: "page" },
      { name: "an empty array for an empty object is changed", base: {}, page: [], file: "newer", want: "page" },
      { name: "the text of a number for the number is changed", base: 1, page: "1", file: 5, want: "page" },
      { name: "the number for its text is changed", base: "1", page: 1, file: 5, want: "page" },
      { name: "false for 0 is changed", base: 0, page: false, file: 5, want: "page" },
      { name: "null for an empty string is changed", base: "", page: null, file: "newer", want: "page" },
      { name: "an object with one key of a different name and the same count is changed", base: { a: 1, b: 2 }, page: { a: 1, c: 2 }, file: "newer", want: "page" },
      { name: "an object with one more key is changed", base: { a: 1 }, page: { a: 1, b: null }, file: "newer", want: "page" },
      { name: "a nested null for a missing key is changed", base: { a: 1 }, page: { a: 1, extra: null }, file: { a: 1, extra: "x" }, want: "page" },
      { name: "an equal list is unchanged", base: [1, { a: 2 }], page: [1, { a: 2 }], file: [9], want: "file" },
      { name: "an equal scalar is unchanged", base: "same", page: "same", file: "newer", want: "file" },
    ];
    for (const row of rows) {
      await t.test(row.name, () => {
        const got = mergedField("tags", row.base, row.page, row.file);
        assert.deepEqual(got, row.want === "page" ? row.page : row.file);
      });
    }
  });

  // Adversarial where: a field the page never had a base copy for (the base lacks the key) and sends as
  // null reads as unchanged because null looks like missing, so the page's null never reaches the file.
  test("notes merge post-build: a key the base copy lacks counts as changed even when the page sends null", () => {
    const page = fileNote({ proposal: null });
    const file = fileNote({ proposal: { card_id: "c2", at: "2026-03-04T11:00:00.000000+00:00" } });
    const got = CompassReview.mergeNotes([file], [page], new Map([["n1", fileNote()]]))[0];
    assert.equal(got.proposal, null);
  });

  // Adversarial where: a value that is not equal to itself (NaN, which structured-clone messages can
  // carry) is always judged changed, so an untouched field overwrites the file's newer value on every merge.
  test("notes merge post-build: a field equal to its base copy is unchanged even when it is NaN", () => {
    assert.equal(mergedField("score", NaN, NaN, 7), 7);
  });

  // Adversarial where: a time with no zone is read in the reader's zone (a zoneless spelling the pattern
  // misses, or a zoned one it wrongly catches and shifts), so two messages sort differently on a machine
  // in another zone. Each row's message sits one hour either side of two zoned messages and must sort
  // between them in every zone.
  test("notes merge post-build: message times sort by their UTC instant whatever zone the reader runs in", async (t) => {
    const iso = (ms) => new Date(ms).toISOString();
    const rows = [
      { name: "date and minutes", at: "2026-03-04T10:00", hour: 10 },
      { name: "date, minutes and seconds", at: "2026-03-04T10:00:00", hour: 10 },
      { name: "a one-digit fraction", at: "2026-03-04T10:00:00.5", hour: 10 },
      { name: "microseconds", at: "2026-03-04T10:00:00.123456", hour: 10 },
      { name: "a space for the T", at: "2026-03-04 10:00", hour: 10 },
      { name: "a space for the T with a fraction", at: "2026-03-04 10:00:00.250", hour: 10 },
      { name: "a date with no time", at: "2026-03-04", hour: 0 },
      { name: "a lowercase z", at: "2026-03-04T10:00:00z", hour: 10 },
      { name: "an offset of +0000", at: "2026-03-04T10:00:00+0000", hour: 10 },
      { name: "an offset of +00:00", at: "2026-03-04T10:00:00+00:00", hour: 10 },
      { name: "an offset that is not UTC keeps its offset", at: "2026-03-04T10:00:00-03:00", hour: 13 },
      { name: "an offset ahead of UTC keeps its offset", at: "2026-03-04T10:00:00+05:30", hour: 4.5 },
    ];
    const original = process.env.TZ;
    try {
      for (const zone of ["UTC", "Pacific/Honolulu", "Pacific/Auckland", "Asia/Kolkata"]) {
        process.env.TZ = zone;
        for (const row of rows) {
          await t.test(`${zone}: ${row.name}`, () => {
            const mid = Date.UTC(2026, 2, 4) + row.hour * 3600000;
            const early = { author: "a", at: iso(mid - 3600000), text: "early" };
            const late = { author: "b", at: iso(mid + 3600000), text: "late" };
            const subject = { author: "c", at: row.at, text: "subject" };
            const got = CompassReview.unionMessages([late, subject, early]).map((m) => m.text);
            assert.deepEqual(got, ["early", "subject", "late"]);
          });
        }
      }
    } finally {
      if (original === undefined) delete process.env.TZ; else process.env.TZ = original;
    }
  });

  // Adversarial where: spellings the legacy date parser reads in the local zone but the zoneless pattern
  // does not match (a lowercase t, two spaces), so a hand-edited message sorts by the reader's zone.
  test("notes merge post-build: a hand-typed zoneless time reads as UTC in every spelling the parser accepts", async (t) => {
    const rows = [
      { name: "a lowercase t", at: "2026-03-04t10:00:00" },
      { name: "two spaces between date and time", at: "2026-03-04  10:00" },
    ];
    const original = process.env.TZ;
    try {
      for (const zone of ["Pacific/Honolulu", "Pacific/Auckland"]) {
        process.env.TZ = zone;
        for (const row of rows) {
          await t.test(`${zone}: ${row.name}`, () => {
            const mid = Date.UTC(2026, 2, 4, 10);
            const early = { author: "a", at: new Date(mid - 3600000).toISOString(), text: "early" };
            const late = { author: "b", at: new Date(mid + 3600000).toISOString(), text: "late" };
            const got = CompassReview.unionMessages([late, { author: "c", at: row.at, text: "subject" }, early]).map((m) => m.text);
            assert.deepEqual(got, ["early", "subject", "late"]);
          });
        }
      }
    } finally {
      if (original === undefined) delete process.env.TZ; else process.env.TZ = original;
    }
  });

  // Adversarial where: a message time that is not a string (a list holding a zoneless time, a number, null,
  // an object) reaches the zoneless branch or the time parse and throws, so one hand-edited message
  // stops the whole merge of a notes file.
  test("notes merge post-build: a message time that is not a string never stops the merge", async (t) => {
    const rows = [
      { name: "a list holding a zoneless time", at: ["2026-03-04T10:00"] },
      { name: "a list holding a zoned time", at: ["2026-03-04T10:00:00Z"] },
      { name: "a number", at: 1772618400000 },
      { name: "null", at: null },
      { name: "an object", at: { when: "2026-03-04T10:00" } },
      { name: "a missing time", at: undefined },
      { name: "an empty string", at: "" },
    ];
    for (const row of rows) {
      await t.test(row.name, () => {
        const odd = { author: "x", at: row.at, text: "odd" };
        const fine = { author: "y", at: "2026-03-04T10:00:00Z", text: "fine" };
        let got;
        assert.doesNotThrow(() => { got = CompassReview.unionMessages([fine, odd]); });
        assert.deepEqual(got.map((m) => m.text).sort(), ["fine", "odd"], "both messages are kept");
      });
    }
  });
});

// An answer a page frame posts, { type: "answer", id, choice, text }, is stored in
// the notes file's `answers`, keyed by id, as { choice, text, about, at }.

// Adversarial where: an answer is written beside the notes instead of in `answers`, replaces the
// other answers, is dropped by a later notes or draft write, is called saved before the file holds
// it, is not offered again on a reload, or a text of the wrong type is written as given.
test("page: an answer message is stored in answers by id, survives other writes and returns on reload", async () => {
  const seeded = pgBody([pgNote("n1")]);
  const first = await pgOpen(pgSeed(seeded));
  await pgFromFrame(first.frame, { type: "answer", id: "c-question", choice: "yes", text: "line one\nline \"two\" \u00e9", rev: 5 });
  await pgUntil(() => pgRead(first.app).answers && pgRead(first.app).answers["c-question"], "the answer in the file");
  let body = pgRead(first.app);
  const held = body.answers["c-question"];
  assert.equal(held.choice, "yes");
  assert.equal(held.text, "line one\nline \"two\" \u00e9");
  assert.equal(typeof held.about, "string");
  assert.ok(!Number.isNaN(Date.parse(held.at)), "at is a time");
  assert.deepEqual(pgIds(body), ["n1"], "the notes are untouched");
  await pgUntil(() => pgSavedRevs(first.frame).includes(5), "saved");
  for (const p of pgPosted(first.frame, "saved").filter((x) => x.message.rev === 5)) {
    assert.equal(JSON.parse(p.store.get(PG_NOTES)).answers["c-question"].text, held.text, "saved follows the file");
  }
  pgAssertWhole({ ops: first.ops, history: first.history }, PG_NOTES);

  await pgFromFrame(first.frame, { type: "answer", id: "c-overview.g1", choice: null, text: "guess words" });
  await pgUntil(() => pgRead(first.app).answers["c-overview.g1"], "the second answer");
  await pgFromFrame(first.frame, pgNotesMsg(1, [pgNote("n1"), pgNote("n2")]));
  await pgFromFrame(first.frame, { type: "draft", note: "n1", text: "half typed" });
  await pgUntil(() => pgRead(first.app).draft === "half typed", "the draft");
  await pgFromFrame(first.frame, { type: "answer", id: "c-question", choice: "no", text: "newer" });
  await pgUntil(() => pgRead(first.app).answers["c-question"].text === "newer", "the newer answer");
  body = pgRead(first.app);
  assert.deepEqual(Object.keys(body.answers).sort(), ["c-overview.g1", "c-question"]);
  assert.equal(body.answers["c-overview.g1"].choice, null);
  assert.equal(body.answers["c-question"].choice, "no");
  assert.deepEqual(pgIds(body).sort(), ["n1", "n2"]);

  await pgFromFrame(first.frame, { type: "answer", id: "c-question", choice: "no", text: 7 });
  await pgFromFrame(first.frame, { type: "answer", choice: "no", text: "no id" });
  assert.equal(pgRead(first.app).answers["c-question"].text, "newer", "a text of the wrong type is not written");
  assert.deepEqual(Object.keys(pgRead(first.app).answers).sort(), ["c-overview.g1", "c-question"]);

  pgFresh();
  const again = await loaded(Object.fromEntries(first.app.store));
  await again.plugin.handler({ request: `${PG_DIR}/1.request.json` });
  await click(button(cardFor(again.app, "1"), "Next"));
  const frame = await pgUntil(() => pgFrameIn(panelEl(again.app)), "the frame after a reload");
  assert.ok(pgDoc(frame).includes("newer"), "the stored answer is offered again");
  assert.ok(pgDoc(frame).includes("c-overview.g1"));
});

// ======================================================================
// answers post-build: the add-on's file holds what the service writes
// ======================================================================

// Adversarial where: the add-on stores a field the service does not (or leaves one out), keeps a
// choice with its padding, stores a message of the wrong shape the service refuses, or calls a
// refused message saved.
test("page: an answer is stored with the keys the service writes, a padded choice is trimmed and a malformed answer writes nothing", async () => {
  const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
  await pgFromFrame(frame, { type: "answer", id: "q1", choice: " yes ", text: "words", rev: 1 });
  await pgUntil(() => pgSavedRevs(frame).includes(1), "saved");
  const stored = pgRead(app).answers.q1;
  assert.deepEqual(Object.keys(stored).sort(), ["about", "at", "choice", "text"]);
  assert.deepEqual([stored.choice, stored.text, typeof stored.about], ["yes", "words", "string"]);
  assert.ok(!Number.isNaN(Date.parse(stored.at)), `at is not a time: ${stored.at}`);
  await pgFromFrame(frame, { type: "answer", id: "q2", choice: "", text: "only words", rev: 2 });
  await pgUntil(() => pgSavedRevs(frame).includes(2), "saved the empty choice");
  assert.equal(pgRead(app).answers.q2.choice, null, "an empty choice is none");
  const before = app.store.get(PG_NOTES);
  const rows = {
    "text is a number": { type: "answer", id: "q3", choice: "yes", text: 7, rev: 3 },
    "choice is a list": { type: "answer", id: "q3", choice: ["yes"], text: "w", rev: 3 },
    "choice has a space": { type: "answer", id: "q3", choice: "not sure", text: "w", rev: 3 },
    "no id": { type: "answer", choice: "yes", text: "w", rev: 3 },
    "id is a number": { type: "answer", id: 5, choice: "yes", text: "w", rev: 3 },
  };
  for (const [name, message] of Object.entries(rows)) {
    await pgFromFrame(frame, message);
    assert.equal(app.store.get(PG_NOTES), before, `${name}: the file changed`);
  }
  assert.ok(!pgSavedRevs(frame).includes(3), "a refused answer was called saved");
});

const OP_SECRET = "obsidian-secret-Vt5-19ac-unrelated-to-any-default";
const OP_ID_A = "20261218T101500-a1b2c3";
const OP_ID_B = "20261218T101600-d4e5f6";
const OP_ID_C = "20261218T101700-0f9e8d";
const opToken = (secret, id) => require("node:crypto").createHmac("sha256", Buffer.from(secret, "utf8")).update(id, "utf8").digest("hex");
const opBar = (port, id, secret = OP_SECRET) => `http://127.0.0.1:${port}/r/${id}/${opToken(secret, id)}`;
const opSameAddress = (a, b) => new URL(a).href === new URL(b).href;

const opPingProof = (secret, nonce) => require("node:crypto").createHmac("sha256", Buffer.from(secret, "utf8")).update(`ping\0compass-review\0${nonce}`, "utf8").digest("hex");
const opHonestPing = (secret, nonce) => JSON.stringify({ service: "compass-review", proof: opPingProof(secret, nonce) });

// The note service stand-in proves it holds `secret` as the service's `/ping` does;
// `answer(secret, nonce)` is the body of every answer and `asked` collects the paths.
async function opStandInService(t, secret = OP_SECRET, answer = opHonestPing, asked = []) {
  const server = require("node:http").createServer((rq, rs) => {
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

async function opLoaded(t, files) {
  const original = Plugin.prototype.addCommand;
  const commands = [];
  Plugin.prototype.addCommand = function (command) { commands.push(command); };
  const opened = [];
  const hadOpen = Object.prototype.hasOwnProperty.call(globalThis, "open");
  const originalOpen = globalThis.open;
  globalThis.open = (url) => { opened.push(String(url)); return null; };
  const hadShell = "shell" in stubs.electron;
  const originalShell = stubs.electron.shell;
  stubs.electron.shell = { openExternal: async (url) => { opened.push(String(url)); return true; } };
  t.after(() => {
    Plugin.prototype.addCommand = original;
    if (hadOpen) globalThis.open = originalOpen; else delete globalThis.open;
    if (hadShell) stubs.electron.shell = originalShell; else delete stubs.electron.shell;
  });
  const { app, plugin } = await loaded(files);
  Plugin.prototype.addCommand = original;
  return { app, plugin, commands, opened };
}

const OP_NAME = /open review page/i;
const opCommandOf = (commands) => {
  const found = commands.filter((c) => OP_NAME.test(c.name));
  assert.equal(found.length, 1, `commands registered: ${JSON.stringify(commands.map((c) => c.name))}`);
  return found[0];
};
async function opRun(command) {
  if (typeof command.callback === "function") await command.callback();
  else {
    assert.equal(typeof command.checkCallback, "function", "the command has neither callback nor checkCallback");
    assert.ok(command.checkCallback(true), "the command is not available");
    await command.checkCallback(false);
  }
  await sleep();
  await sleep();
}
const opRequest = (id, files, extra = {}) => req(id, files[0], { files: files.map((file) => ({ file, why: "" })), surface: "web", return: false, ...extra });

// Adversarial where: the command is never registered, is registered twice, or is
// registered under a name that misses "Open review page".
test("the plugin registers one command named Open review page, with an id", async (t) => {
  const { commands } = await opLoaded(t, { "a.md": "x" });
  const command = opCommandOf(commands);
  assert.equal(typeof command.id, "string");
  assert.ok(command.id.trim());
});

// Adversarial where: the opened address is built from the wrong review (the first
// request found, not the one listing the document), from a token not keyed by the
// secret or bound to another review id, from the wrong port, or a listing that
// matches only the first file, or stops at a request file it cannot parse.
test("with one open review listing the document, the command opens that review's bar address and nothing else", async (t) => {
  const rows = [
    {
      name: "one review of the document",
      files: (port) => ({ "specs/a.md": "x", "tmp/review/serve.json": JSON.stringify({ port, pid: 1, secret: OP_SECRET }), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]) }),
      active: "specs/a.md", expect: OP_ID_A,
    },
    {
      name: "the document is the third of the listed files",
      files: (port) => ({ "specs/a.md": "x", "plans/c.md": "x", "tmp/review/serve.json": JSON.stringify({ port, pid: 1, secret: OP_SECRET }), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md", "plans/b.md", "plans/c.md"]) }),
      active: "plans/c.md", expect: OP_ID_A,
    },
    {
      name: "two open reviews, only the later one lists the document",
      files: (port) => ({
        "specs/a.md": "x",
        "tmp/review/serve.json": JSON.stringify({ port, pid: 1, secret: OP_SECRET }),
        [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/other.md"]),
        [`tmp/review/${OP_ID_B}.request.json`]: opRequest(OP_ID_B, ["specs/a.md"]),
      }),
      active: "specs/a.md", expect: OP_ID_B,
    },
    {
      name: "a request that is not JSON and one with a numeric file sit beside the good one",
      files: (port) => ({
        "specs/a.md": "x",
        "tmp/review/serve.json": JSON.stringify({ port, pid: 1, secret: OP_SECRET }),
        [`tmp/review/${OP_ID_A}.request.json`]: "{not json",
        [`tmp/review/${OP_ID_B}.request.json`]: JSON.stringify({ id: OP_ID_B, file: 1, files: 7 }),
        [`tmp/review/${OP_ID_C}.request.json`]: opRequest(OP_ID_C, ["specs/a.md"]),
      }),
      active: "specs/a.md", expect: OP_ID_C,
    },
    {
      name: "a closed review of the document sits beside an open one",
      files: (port) => ({
        "specs/a.md": "x",
        "tmp/review/serve.json": JSON.stringify({ port, pid: 1, secret: OP_SECRET }),
        [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]),
        [`tmp/review/${OP_ID_A}.closed`]: "",
        [`tmp/review/${OP_ID_B}.request.json`]: opRequest(OP_ID_B, ["specs/a.md"]),
      }),
      active: "specs/a.md", expect: OP_ID_B,
    },
    {
      name: "the vault is the project folder and the review folder sits under .compass",
      files: (port) => ({
        ".compass/specs/a.md": "x",
        ".compass/tmp/review/serve.json": JSON.stringify({ port, pid: 1, secret: OP_SECRET }),
        [`.compass/tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, [".compass/specs/a.md"]),
      }),
      active: ".compass/specs/a.md", expect: OP_ID_A,
    },
  ];
  for (const row of rows) {
    await t.test(row.name, async (sub) => {
      const port = await opStandInService(sub);
      const { app, commands, opened } = await opLoaded(sub, row.files(port));
      app.active = mdFile(row.active);
      await opRun(opCommandOf(commands));
      assert.equal(opened.length, 1, `opened: ${JSON.stringify(opened)}`);
      assert.ok(opSameAddress(opened[0], opBar(port, row.expect)), `opened ${opened[0]}`);
    });
  }
});

// Adversarial where: a review of another document is opened because the listing
// is matched by file name, suffix or prefix; a closed review, a missing or
// unreadable service record, or no active document opens a page or throws
// instead of saying so in one line; the command shows a multi-line or empty
// message, shows two, or opens a blank address.
test("with no open review of the document, the command shows one single-line message and opens nothing", async (t) => {
  const service = (port) => ({ "tmp/review/serve.json": JSON.stringify({ port, pid: 1, secret: OP_SECRET }) });
  const rows = [
    { name: "no review at all", files: (port) => ({ "specs/a.md": "x", ...service(port) }), active: "specs/a.md" },
    {
      name: "a review lists only another document",
      files: (port) => ({ "specs/a.md": "x", ...service(port), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/b.md"]) }),
      active: "specs/a.md",
    },
    {
      name: "reviews list the same name in another folder, a longer name, and the path as a suffix",
      files: (port) => ({
        "specs/a.md": "x", ...service(port),
        [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["plans/a.md", "specs/a.md.bak", "specs/aa.md", "xx/specs/a.md", "a.md"]),
      }),
      active: "specs/a.md",
    },
    {
      name: "the only review of the document is closed",
      files: (port) => ({ "specs/a.md": "x", ...service(port), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]), [`tmp/review/${OP_ID_A}.closed`]: "" }),
      active: "specs/a.md",
    },
    {
      name: "a review lists the document and no service record exists",
      files: () => ({ "specs/a.md": "x", [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]) }),
      active: "specs/a.md",
    },
    {
      name: "a review lists the document and the service record is not JSON",
      files: () => ({ "specs/a.md": "x", "tmp/review/serve.json": "{port: ", [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]) }),
      active: "specs/a.md",
    },
    {
      name: "a review lists the document and the service record has no secret",
      files: (port) => ({ "specs/a.md": "x", "tmp/review/serve.json": JSON.stringify({ port, pid: 1 }), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]) }),
      active: "specs/a.md",
    },
    {
      name: "no document is active",
      files: (port) => ({ "specs/a.md": "x", ...service(port), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]) }),
      active: null,
    },
  ];
  for (const row of rows) {
    await t.test(row.name, async (sub) => {
      const port = await opStandInService(sub);
      const { app, commands, opened } = await opLoaded(sub, row.files(port));
      app.active = row.active ? mdFile(row.active) : null;
      const before = notices.length;
      await opRun(opCommandOf(commands));
      assert.deepEqual(opened, [], "opened an address");
      const shown = notices.slice(before);
      assert.equal(shown.length, 1, `notices: ${JSON.stringify(shown)}`);
      assert.ok(String(shown[0]).trim().length > 0, "an empty message");
      assert.ok(!/[\r\n]/.test(String(shown[0])), `the message spans lines: ${JSON.stringify(shown[0])}`);
    });
  }
});

const OP_GOLDEN_SECRET = "Zk7_q-Un0ther-secret_AbC123";
const OP_GOLDEN_ID = "20261218T101500-a1b2c3";
const OP_GOLDEN_TOKEN = "ef96dd45a698df1ae7205fdc7533656c3391d736773db200ff6a63faa9de137b";

async function opDeadPort() {
  const server = require("node:http").createServer();
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  await new Promise((resolve) => server.close(resolve));
  return port;
}

const opServe = (port, extra = {}) => JSON.stringify({ port, pid: 1, secret: OP_SECRET, ...extra });

async function opRow(sub, row) {
  const port = await opStandInService(sub);
  const { app, commands, opened } = await opLoaded(sub, row.files(port));
  app.active = row.active ? mdFile(row.active) : null;
  const before = notices.length;
  await opRun(opCommandOf(commands));
  const shown = notices.slice(before);
  if (row.expect === null) {
    assert.deepEqual(opened, [], "opened an address");
    assert.equal(shown.length, 1, `notices: ${JSON.stringify(shown)}`);
    assert.ok(!/[\r\n]/.test(String(shown[0])), `the message spans lines: ${JSON.stringify(shown[0])}`);
  } else {
    assert.equal(opened.length, 1, `opened: ${JSON.stringify(opened)}; notices: ${JSON.stringify(shown)}`);
    assert.ok(opSameAddress(opened[0], opBar(port, row.expect)), `opened ${opened[0]}`);
  }
}

// Adversarial where: only a request's `files` list is read, so the review of one
// document, whose request carries just `file`, is never found; or a request with an
// empty or unusable `files` list loses the `file` it falls back to.
test("a request that lists the document only through its file field opens that review", async (t) => {
  const request = (extra) => (port) => ({
    "specs/a.md": "x",
    "tmp/review/serve.json": opServe(port),
    [`tmp/review/${OP_ID_A}.request.json`]: req(OP_ID_A, "specs/a.md", { surface: "web", ...extra }),
  });
  const rows = [
    { name: "no files list at all", files: request({}) },
    { name: "an empty files list", files: request({ files: [] }) },
    { name: "a files list of entries without a path", files: request({ files: [null, 3, { why: "x" }] }) },
    { name: "a files list that is a string", files: request({ files: "specs/a.md" }) },
  ];
  for (const row of rows) {
    await t.test(row.name, (sub) => opRow(sub, { ...row, active: "specs/a.md", expect: OP_ID_A }));
  }
});

// Adversarial where: a request that cannot be used (empty, `null`, an array, a
// `files` list of junk) ends the search or throws, so the good review beside it is
// not found; or junk entries before the document's own entry hide it.
test("requests that cannot be used are passed over, even when they are newer than the good one", async (t) => {
  const junk = { empty: "", "JSON null": "null", "a JSON array": "[]", "a JSON string": '"specs/a.md"', "not JSON": "{not json" };
  for (const [name, text] of Object.entries(junk)) {
    await t.test(`${name} newer than the good review`, (sub) => opRow(sub, {
      files: (port) => ({
        "specs/a.md": "x",
        "tmp/review/serve.json": opServe(port),
        [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]),
        [`tmp/review/${OP_ID_B}.request.json`]: text,
        [`tmp/review/${OP_ID_C}.request.json`]: text,
      }),
      active: "specs/a.md", expect: OP_ID_A,
    }));
  }
  await t.test("junk entries come before the document in the files list", (sub) => opRow(sub, {
    files: (port) => ({
      "specs/a.md": "x",
      "tmp/review/serve.json": opServe(port),
      [`tmp/review/${OP_ID_A}.request.json`]: req(OP_ID_A, "specs/a.md", { surface: "web", files: [null, 3, { file: null }, { file: 7 }, { file: "specs/a.md", why: "" }] }),
    }),
    active: "specs/a.md", expect: OP_ID_A,
  }));
});

// Adversarial where: the document is matched against the wrong path form: a request
// written for the project folder is missed when the vault is the Compass folder;
// a project-folder path is taken for the vault path of another document when the
// vault is the project folder; or Windows separators in a listed path hide the document.
test("a listed path names the document in the vault's own form, the project form or with Windows separators", async (t) => {
  const rows = [
    {
      name: "the vault is the Compass folder and the request lists the project-relative path",
      files: (port) => ({ "specs/a.md": "x", "tmp/review/serve.json": opServe(port), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, [".compass/specs/a.md"]) }),
      active: "specs/a.md", expect: OP_ID_A,
    },
    {
      name: "the vault is the project folder and the request lists the Compass-folder path of another document",
      files: (port) => ({ "specs/a.md": "x", ".compass/tmp/review/serve.json": opServe(port), [`.compass/tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, [".compass/specs/a.md"]) }),
      active: "specs/a.md", expect: null,
    },
    {
      name: "the request lists the path with backslashes",
      files: (port) => ({ "specs/a.md": "x", "tmp/review/serve.json": opServe(port), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs\\a.md"]) }),
      active: "specs/a.md", expect: OP_ID_A,
    },
    {
      name: "the request lists the project-relative path with backslashes",
      files: (port) => ({ "specs/a.md": "x", "tmp/review/serve.json": opServe(port), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, [".compass\\specs\\a.md"]) }),
      active: "specs/a.md", expect: OP_ID_A,
    },
  ];
  for (const row of rows) await t.test(row.name, (sub) => opRow(sub, row));
});

// Adversarial where: with two reviews listing the document the oldest opens, or a
// closed newer review hides the open older one.
test("of several reviews listing the document, the newest open one opens", async (t) => {
  const base = (port) => ({ "specs/a.md": "x", "tmp/review/serve.json": opServe(port) });
  await t.test("two open reviews list the document", (sub) => opRow(sub, {
    files: (port) => ({ ...base(port), [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]), [`tmp/review/${OP_ID_B}.request.json`]: opRequest(OP_ID_B, ["specs/a.md"]) }),
    active: "specs/a.md", expect: OP_ID_B,
  }));
  await t.test("the newest is closed", (sub) => opRow(sub, {
    files: (port) => ({
      ...base(port),
      [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]),
      [`tmp/review/${OP_ID_B}.request.json`]: opRequest(OP_ID_B, ["specs/a.md"]),
      [`tmp/review/${OP_ID_B}.closed`]: "",
    }),
    active: "specs/a.md", expect: OP_ID_A,
  }));
});

// Adversarial where: a file that is not an open request counts as one (the temporary
// file of a request being written, an answer file) or a vault with no review folder
// throws instead of saying so.
test("files in the review folder that are not requests, and a vault with no review folder, count as no review", async (t) => {
  const rows = [
    { name: "no review folder at all", files: () => ({ "specs/a.md": "x" }) },
    {
      name: "the temporary file of a request being written",
      files: (port) => ({ "specs/a.md": "x", "tmp/review/serve.json": opServe(port), [`tmp/review/${OP_ID_A}.request.json.4242.tmp`]: opRequest(OP_ID_A, ["specs/a.md"]) }),
    },
    {
      name: "an answer file that lists the document",
      files: (port) => ({ "specs/a.md": "x", "tmp/review/serve.json": opServe(port), [`tmp/review/${OP_ID_A}.verdict.json`]: opRequest(OP_ID_A, ["specs/a.md"]) }),
    },
  ];
  for (const row of rows) await t.test(row.name, (sub) => opRow(sub, { ...row, active: "specs/a.md", expect: null }));
});

// Adversarial where: a service record whose port or secret is out of range or of the
// wrong type still builds an address (port 0, 65536, a fractional or string port, an
// empty or numeric secret), or a record that is not an object throws.
test("a service record without a usable port and secret opens nothing and says so in one line", async (t) => {
  const record = (text) => () => ({ "specs/a.md": "x", "tmp/review/serve.json": text, [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]) });
  const rows = {
    "port 0": JSON.stringify({ port: 0, pid: 1, secret: OP_SECRET }),
    "port 65536": JSON.stringify({ port: 65536, pid: 1, secret: OP_SECRET }),
    "a negative port": JSON.stringify({ port: -4, pid: 1, secret: OP_SECRET }),
    "a fractional port": JSON.stringify({ port: 8080.5, pid: 1, secret: OP_SECRET }),
    "a string port": JSON.stringify({ port: "8080", pid: 1, secret: OP_SECRET }),
    "an empty secret": JSON.stringify({ port: 8080, pid: 1, secret: "" }),
    "a numeric secret": JSON.stringify({ port: 8080, pid: 1, secret: 12345 }),
    "JSON null": "null",
    "a JSON array": "[]",
  };
  for (const [name, text] of Object.entries(rows)) {
    await t.test(name, (sub) => opRow(sub, { files: record(text), active: "specs/a.md", expect: null }));
  }
});

// Adversarial where: `serve.json` is left behind when the service ends, and the
// command opens an address nothing answers on instead of saying the service is not
// running.
test("a service record whose service has ended opens nothing and says so in one line", async (t) => {
  const port = await opDeadPort();
  const { app, commands, opened } = await opLoaded(t, {
    "specs/a.md": "x",
    "tmp/review/serve.json": opServe(port),
    [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]),
  });
  app.active = mdFile("specs/a.md");
  const before = notices.length;
  await opRun(opCommandOf(commands));
  await new Promise((resolve) => setTimeout(resolve, 300));
  const shown = notices.slice(before);
  assert.deepEqual(opened, [], "opened an address nothing answers on");
  assert.equal(shown.length, 1, `notices: ${JSON.stringify(shown)}`);
});

// Adversarial where: the token is not the lowercase hex HMAC-SHA256 the Python
// service computes (another digest, upper case, a key or message in another
// encoding, the two swapped).
test("the opened token equals the one the Python service computes", async (t) => {
  const port = await opStandInService(t, OP_GOLDEN_SECRET);
  const { app, commands, opened } = await opLoaded(t, {
    "specs/a.md": "x",
    "tmp/review/serve.json": JSON.stringify({ port, pid: 1, secret: OP_GOLDEN_SECRET }),
    [`tmp/review/${OP_GOLDEN_ID}.request.json`]: opRequest(OP_GOLDEN_ID, ["specs/a.md"]),
  });
  app.active = mdFile("specs/a.md");
  await opRun(opCommandOf(commands));
  assert.deepEqual(opened.map((u) => new URL(u).href), [`http://127.0.0.1:${port}/r/${OP_GOLDEN_ID}/${OP_GOLDEN_TOKEN}`]);
});

// Adversarial where: any answer on the port counts as the service, so a program
// that took the port is handed the review's token in the address the browser opens:
// a page, a proof recorded from an earlier question, a proof under another secret,
// the right proof under another name, a body that is no object, or one without end.
test("a program on the port that does not prove it holds the secret is handed no address", async (t) => {
  const recorded = opPingProof(OP_SECRET, "0".repeat(64));
  const ping = (body) => () => JSON.stringify(body);
  const rows = {
    "a page": () => "<html></html>",
    "an empty answer": () => "",
    "JSON null": () => "null",
    "the service name with no proof": ping({ service: "compass-review" }),
    "a recorded proof": ping({ service: "compass-review", proof: recorded }),
    "a proof under another secret": (secret, nonce) => opHonestPing("some-other-secret-of-the-same-length-000000", nonce),
    "a proof that is a list": (secret, nonce) => JSON.stringify({ service: "compass-review", proof: [opPingProof(secret, nonce)] }),
    "a proof cut short": (secret, nonce) => JSON.stringify({ service: "compass-review", proof: opPingProof(secret, nonce).slice(0, 63) }),
    "the proof under another service's name": (secret, nonce) => JSON.stringify({ service: "other", proof: opPingProof(secret, nonce) }),
    "the proof after a megabyte": (secret, nonce) => " ".repeat(1 << 20) + opHonestPing(secret, nonce),
  };
  for (const [name, answer] of Object.entries(rows)) {
    await t.test(name, async (sub) => {
      const port = await opStandInService(sub, OP_SECRET, answer);
      const { app, commands, opened } = await opLoaded(sub, {
        "specs/a.md": "x",
        "tmp/review/serve.json": opServe(port),
        [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]),
      });
      app.active = mdFile("specs/a.md");
      const before = notices.length;
      await opRun(opCommandOf(commands));
      await new Promise((resolve) => setTimeout(resolve, 200));
      assert.deepEqual(opened, [], "opened an address");
      assert.equal(notices.slice(before).length, 1, `notices: ${JSON.stringify(notices.slice(before))}`);
    });
  }
});

// Adversarial where: the nonce is fixed, so one recorded proof answers every later question, or the secret travels in the question.
test("each question the plugin asks carries a nonce of its own and never the secret", async (t) => {
  const asked = [];
  const port = await opStandInService(t, OP_SECRET, opHonestPing, asked);
  const { app, commands, opened } = await opLoaded(t, {
    "specs/a.md": "x",
    "tmp/review/serve.json": opServe(port),
    [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]),
  });
  app.active = mdFile("specs/a.md");
  await opRun(opCommandOf(commands));
  await opRun(opCommandOf(commands));
  await new Promise((resolve) => setTimeout(resolve, 100));
  assert.equal(opened.length, 2, `opened: ${JSON.stringify(opened)}`);
  assert.equal(asked.length, 2);
  assert.notEqual(asked[0], asked[1]);
  for (const path of asked) {
    assert.match(path, /^\/ping\?nonce=[A-Za-z0-9]{16,128}$/);
    assert.ok(!path.includes(OP_SECRET));
  }
});

// Adversarial where: the address is opened only through Electron's shell, so a
// window without `shell.openExternal` opens nothing.
test("with no Electron shell, the address opens through window.open", async (t) => {
  const port = await opStandInService(t);
  const { app, commands, opened } = await opLoaded(t, {
    "specs/a.md": "x",
    "tmp/review/serve.json": opServe(port),
    [`tmp/review/${OP_ID_A}.request.json`]: opRequest(OP_ID_A, ["specs/a.md"]),
  });
  app.active = mdFile("specs/a.md");
  for (const shell of [undefined, {}, { openExternal: "not a function" }]) {
    opened.length = 0;
    if (shell === undefined) delete stubs.electron.shell; else stubs.electron.shell = shell;
    await opRun(opCommandOf(commands));
    assert.equal(opened.length, 1, `shell ${JSON.stringify(shell)}: opened ${JSON.stringify(opened)}`);
    assert.ok(opSameAddress(opened[0], opBar(port, OP_ID_A)), `opened ${opened[0]}`);
  }
});

// Adversarial where: when the Obsidian vault is the project folder, a page
// review's `file`, relative to `.compass`, is read against the vault root and the
// document is not found; or a request of another surface is read the same way.
test("a web request's file is relative to .compass when the vault is the project folder", async (t) => {
  const webRequest = (file) => req(OP_ID_A, file, { surface: "web", files: [{ file, why: null }] });
  await t.test("the document is under .compass", (sub) => opRow(sub, {
    files: (port) => ({ ".compass/specs/a.md": "x", ".compass/tmp/review/serve.json": opServe(port), [`.compass/tmp/review/${OP_ID_A}.request.json`]: webRequest("specs/a.md") }),
    active: ".compass/specs/a.md", expect: OP_ID_A,
  }));
  await t.test("the document of that name at the project root is another document", (sub) => opRow(sub, {
    files: (port) => ({ "specs/a.md": "x", ".compass/tmp/review/serve.json": opServe(port), [`.compass/tmp/review/${OP_ID_A}.request.json`]: webRequest("specs/a.md") }),
    active: "specs/a.md", expect: null,
  }));
});

// Adversarial where: the page frame holds the layer but not the built-in widgets, so the layer
// mounts with no widget types and every control is drawn as a missing-widget marker; or the
// widgets come before the layer defines what they register into; or a vault that holds no
// widgets file loses the frame.
test("page: the frame holds the widgets file after the layer, and a missing widgets file leaves the layer", async (t) => {
  const WIDGETS_MARK = "WIDGETS-SOURCE-4d9";
  const widgets = `/* ${WIDGETS_MARK} */\nwindow.CompassWidgets = [];\n`;
  await t.test("both files are in the page, the layer first, each once", async () => {
    const { frame } = await pgOpen({ [`${PLUGIN_DIR}/widgets/index.js`]: widgets });
    const doc = pgDoc(frame);
    assert.equal(doc.split(WIDGETS_MARK).length - 1, 1, "the widgets once");
    assert.ok(doc.indexOf(PG_LAYER_MARK) >= 0 && doc.indexOf(PG_LAYER_MARK) < doc.indexOf(WIDGETS_MARK), "the layer comes first");
    assert.ok(doc.indexOf(WIDGETS_MARK) < doc.lastIndexOf("</body>"), "the widgets sit before the closing body tag");
  });
  await t.test("with no widgets file the page still holds the layer", async () => {
    const { frame } = await pgOpen();
    const doc = pgDoc(frame);
    assert.equal(doc.split(PG_LAYER_MARK).length - 1, 1);
    assert.equal(doc.includes(WIDGETS_MARK), false);
  });
});

// Adversarial where: the add-on drops a widget message (an answer or choice pick is never written),
// writes it where the page does not read it on reload, keys two records whose type and id join to
// the same text under one key, or never answers the layer's rev so the field says Saving for good.
test("page: a widget message is written to the notes file, read back at boot and answered with its rev", async (t) => {
  const record = { type: "choice", id: "c-q", options: [{ id: "opt-a", kind: "text", text: "A" }], picked: "opt-a", text: "because" };
  const keyOf = (r) => JSON.stringify([r.type, r.id]);
  await t.test("a widget record is stored whole and the layer is told saved", async () => {
    const { app, frame } = await pgOpen();
    await pgFromFrame(frame, { type: "widget", record, rev: 7 });
    await pgUntil(() => pgSavedRevs(frame).length, "saved");
    assert.deepEqual(pgSavedRevs(frame), [7]);
    assert.deepEqual(pgRead(app).widgets[keyOf(record)].record, record);
  });
  await t.test("the frame of a notes file that holds a record boots with it", async () => {
    const seeded = pgSeed(pgBody([], { widgets: { [keyOf(record)]: { record, at: "2026-01-01T00:00:00Z" }, bad: "x", worse: { at: "y" } } }));
    const { frame } = await pgOpen(seeded);
    const state = JSON.parse(/<script type="application\/json" id="compass-notes-state">([\s\S]*?)<\/script>/.exec(pgDoc(frame))[1]);
    assert.deepEqual(state.saved.widgets, [record]);
  });
  await t.test("two records whose type and id join to the same text are both kept", async () => {
    const { app, frame } = await pgOpen();
    await pgFromFrame(frame, { type: "widget", record: { type: "a:b", id: "c", n: 1 }, rev: 1 });
    await pgFromFrame(frame, { type: "widget", record: { type: "a", id: "b:c", n: 2 }, rev: 2 });
    await pgUntil(() => pgSavedRevs(frame).length >= 2, "both saved");
    assert.deepEqual(Object.values(pgRead(app).widgets).map((e) => e.record.n).sort(), [1, 2]);
  });
  await t.test("a record with no id writes no widget", async () => {
    const { app, frame } = await pgOpen();
    await pgFromFrame(frame, { type: "widget", record: { type: "choice" }, rev: 1 });
    await pgQuiet();
    assert.equal(app.store.has(PG_NOTES), false);
    assert.deepEqual(pgSavedRevs(frame), []);
  });
});

// Adversarial where: a review that closed and is held in the panel so its page can say what
// it took is then reopened, replaced by a newer review of the same file, or told by a page
// that its message closed while the review is still open. The hold's timer or the page's
// message then drops a live review, or the replacement is dropped with the old one.
test("page adversarial: the finished hold never drops a review that is open again or its replacement", async (t) => {
  const reopen = (app) => app.store.delete(`${PG_DIR}/1.closed`);
  await t.test("a review reopened during the hold stays when the hold ends", async () => {
    const { app, plugin } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    plugin.finishedHoldMs = 40;
    app.store.set(`${PG_DIR}/1.closed`, "");
    await plugin.recheck();
    assert.ok(plugin.pending.has("1"), "held while its page says what it took");
    reopen(app);
    await plugin.recheck();
    await new Promise((r) => setTimeout(r, 140));
    assert.ok(plugin.pending.has("1"), "the reopened review is still pending when the hold has passed");
  });
  await t.test("a review reopened during the hold stays when its page reports the message closed", async () => {
    const { app, plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    app.store.set(`${PG_DIR}/1.closed`, "");
    await plugin.recheck();
    reopen(app);
    await plugin.recheck();
    await pgFromFrame(frame, { type: "finished-seen" });
    await pgQuiet();
    assert.ok(plugin.pending.has("1"), "the reopened review is still pending");
  });
  await t.test("with two frames of one review drawn, the hold ends when both have closed their message", async () => {
    const opened = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const { app, plugin, frame: reviewFrame } = opened;
    await openDoc(app, PG_REC);
    await plugin.openViewPanel();
    await settle();
    const viewFrame = await pgUntil(() => pgFrameIn(viewEl(app)), "the page in the view panel");
    await pgLoad(viewFrame);
    await pgQuiet();
    app.store.set(`${PG_DIR}/1.closed`, "");
    await plugin.recheck();
    await pgQuiet();
    const told = (f) => pxFresh(f, 0).filter((m) => m && m.type === "finished").length;
    assert.equal(told(reviewFrame), 1, "the panel's frame is told");
    assert.equal(told(viewFrame), 1, "the view panel's frame is told");
    await pgFromFrame(reviewFrame, { type: "finished-seen" });
    await pgQuiet();
    assert.ok(plugin.pending.has("1"), "one frame closing its message does not end the hold");
    await pgFromFrame(viewFrame, { type: "finished-seen" });
    await pgQuiet();
    assert.equal(plugin.pending.has("1"), false, "the review leaves once every frame closed its message");
  });
  await t.test("a page that reports its message closed on an open review does not drop it", async () => {
    const { plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    await pgFromFrame(frame, { type: "finished-seen" });
    await pgQuiet();
    assert.ok(plugin.pending.has("1"), "only a review in its hold is dropped by the page's message");
  });
  await t.test("a newer review of the same file survives the old review's page closing its message", async () => {
    const { app, plugin, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    app.store.set(`${PG_DIR}/1.closed`, "");
    await plugin.recheck();
    for (const [file, text] of Object.entries(reviewFiles("2", PG_REC, { files: [{ file: PG_REC, why: "" }, { file: PG_PAGE, why: "" }] }))) app.store.set(file, text);
    await plugin.handler({ request: `${PG_DIR}/2.request.json` });
    assert.ok(plugin.pending.has("2"), "the newer review is pending");
    await pgFromFrame(frame, { type: "finished-seen" });
    await pgQuiet();
    assert.equal(plugin.pending.has("1"), false, "the old review leaves once its page said what it took");
    assert.ok(plugin.pending.has("2"), "the newer review stays");
  });
});

// ---- questions with no answer hold Approve ----

const PG_ASKED = PG_DECK.replace("</body>",
  '<fieldset class="answer" data-answer-id="q1" data-about="first"><input type="radio" name="a-q1" value="yes"></fieldset>' +
  '<fieldset class="answer" data-answer-id="q2" data-about="second"><input type="radio" name="a-q2" value="yes"></fieldset></body>');
const pgRowButton = (app, i, kind) => cardFor(app, "1").querySelectorAll(".compass-review-row")[i].querySelector(`.compass-review-row-${kind}`);
const pgOpenLine = (app) => cardFor(app, "1").querySelector(".compass-review-open");
const pgOpenText = (app) => pgOpenLine(app).children.map((c) => c.text).join("");
const pgAnswered = (id) => ({ [id]: { choice: "yes", text: "", about: "x", at: pgAt(1) } });

// Adversarial where: a page with an unanswered question can be approved from its row, the count is
// not read from the notes file on load, or the line that names the open questions is missing.
test("page questions: a question with no stored answer holds the row's Approve and the line names the count", async () => {
  const first = await pgOpen(pgSeed(pgBody([pgNote("n1")], { answers: pgAnswered("q1") })), { page: PG_ASKED });
  assert.equal(pgRowButton(first.app, 1, "approved").disabled, true, "one question is still open");
  assert.equal(pgRowButton(first.app, 0, "approved").disabled, false, "the record has none");
  assert.equal(pgRowButton(first.app, 1, "changes").disabled, false, "Needs changes stays available");
  assert.equal(pgOpenText(first.app).startsWith("Answer the 1 open question first."), true, pgOpenText(first.app));
  const both = await pgOpen({}, { page: PG_ASKED });
  assert.equal(pgRowButton(both.app, 1, "approved").disabled, true);
  assert.equal(pgOpenText(both.app).startsWith("Answer the 2 open questions first."), true);
});

// Adversarial where: the page answers its last question and Approve stays off, or a question
// reopened by the page does not hold it again.
test("page questions: the page's report of its open questions turns Approve on and off", async () => {
  const r = await pgOpen({}, { page: PG_ASKED });
  await pgFromFrame(r.frame, { type: "questions", total: 2, open: 0, ids: [], first: null });
  assert.equal(pgRowButton(r.app, 1, "approved").disabled, false);
  assert.equal(pgOpenText(r.app), "");
  await pgFromFrame(r.frame, { type: "questions", total: 2, open: 1, ids: ["q2"], first: "q2" });
  assert.equal(pgRowButton(r.app, 1, "approved").disabled, true);
  assert.equal(pgOpenText(r.app).startsWith("Answer the 1 open question first."), true);
  await pgFromFrame(r.frame, { type: "questions", total: 2, open: "x", ids: "q1" });
  assert.equal(pgRowButton(r.app, 1, "approved").disabled, true, "a report that is not a list changes nothing");
});

// Adversarial where: Approve all approves the page whose question is open.
test("page questions: Approve all leaves a row with an open question out", async () => {
  const r = await pgOpen({}, { page: PG_ASKED });
  await click(button(cardFor(r.app, "1"), "Approve all"));
  await sleep();
  const files = answerFilesOf(r.app);
  const sent = files.map((f) => JSON.parse(r.app.store.get(f)));
  const approved = sent.flatMap((s) => (s.files || []).map((e) => e.file));
  assert.deepEqual(approved, [PG_REC]);
});

// Adversarial where: a page's Other is refused because its radios do not list it, an Other with no
// explanation lets the page be approved, or a marked guess takes the question's rule.
test("page questions: Other is stored for a question and holds Approve until it is explained", async () => {
  const other = (text) => ({ q1: { choice: "other", text, about: "first", at: pgAt(1) }, ...pgAnswered("q2") });
  const unexplained = await pgOpen(pgSeed(pgBody([pgNote("n1")], { answers: other("  ") })), { page: PG_ASKED });
  assert.equal(pgRowButton(unexplained.app, 1, "approved").disabled, true);
  assert.equal(pgOpenText(unexplained.app).startsWith("Answer the 1 open question first."), true);
  const explained = await pgOpen(pgSeed(pgBody([pgNote("n1")], { answers: other("on Fridays") })), { page: PG_ASKED });
  assert.equal(pgRowButton(explained.app, 1, "approved").disabled, false);

  const r = await pgOpen({}, { page: PG_ASKED });
  await pgFromFrame(r.frame, { type: "answer", id: "q1", choice: "other", text: "a third way", rev: 4 });
  await sleep();
  const stored = [...r.app.store.values()].map(String).filter((v) => v.includes('"a third way"'));
  assert.equal(stored.length, 1, "the notes file holds the answer");
  assert.equal(JSON.parse(stored[0]).answers.q1.choice, "other");
});

// ---- a loaded page frame stays where it is ----
//
// A browser loads an iframe's page again when the frame, or an element around
// it, is inserted in the document a second time. The stand-in below does the
// same: a frame that was inserted or given a srcdoc loads it, and the layer in
// it starts the tour and reports it seen when the state it was built with says
// the review is done and the round is unseen.
function pgBrowser(t) {
  const { insertBefore, setAttribute } = El.prototype;
  El.prototype.insertBefore = function (el, ref) {
    insertBefore.call(this, el, ref);
    for (const e of el.all()) if (e.tag === "iframe") e.booted = null;
  };
  El.prototype.setAttribute = function (k, v) {
    setAttribute.call(this, k, v);
    if (k === "srcdoc") this.booted = null;
  };
  t.after(() => Object.assign(El.prototype, { insertBefore, setAttribute }));
  const loads = [];
  return {
    loads,
    async run(app) {
      for (let round = 0; round < 8; round++) {
        await pgQuiet();
        const due = pgFramesIn(panelEl(app)).filter((f) => !f.booted);
        if (due.length === 0) return;
        for (const frame of due) {
          frame.booted = true;
          frame.contentWindow = makeFrameWindow(frame);
          const state = JSON.parse(/<script type="application\/json" id="compass-notes-state">([\s\S]*?)<\/script>/.exec(pgDoc(frame))[1]);
          const tourRound = Math.max(state.sends, 1);
          frame.playing = !!state.saved.status && state.saved.status.state === "done" && state.saved.tour.length > 0 && tourRound > state.seen_round;
          loads.push(frame);
          if (frame.playing) await pgFromFrame(frame, { type: "tour", seen: true, round: tourRound });
          await pgLoad(frame);
        }
      }
      assert.fail("the page frame never stops loading");
    },
  };
}
const PG_TOUR_SEED = () => pgSeed(pgBody([pgNote("n1")], { status: { state: "done", after_send: 0 }, tour: [{ note: "n1", text: "Look here." }] }));
async function pgOpenInBrowser(t) {
  pgFresh();
  const browser = pgBrowser(t);
  const r = await loaded(pgFiles({ ...PG_TOUR_SEED(), "docs/b.md": "# B\n" }));
  pgTrack(r.app);
  await r.plugin.handler({ request: `${PG_DIR}/1.request.json` });
  await click(button(cardFor(r.app, "1"), "Next"));
  await sleep();
  const frame = await pgUntil(() => pgFrameIn(panelEl(r.app)), "the page frame in the review panel");
  await browser.run(r.app);
  assert.equal(frame.playing, true, "the tour plays when the page opens");
  assert.equal(pgRead(r.app).tour_seen, 1, "the round is recorded as seen");
  return { ...r, browser, frame };
}
function pgAssertUntouched({ app, browser, frame }) {
  assert.deepEqual(pgFramesIn(panelEl(app)), [frame], "the same frame, alone");
  assert.equal(frame.playing, true, "the tour is still on screen");
  assert.equal(browser.loads.length, 1, "the page loaded once");
}
// Writes review 1 again under the same id with `files` as [file, why] pairs and hands it to the add-on.
async function pgRewrite({ app, plugin, browser }, files) {
  app.store.set(`${PG_DIR}/1.request.json`, req("1", PG_REC, { files: files.map(([file, why]) => ({ file, why })) }));
  await plugin.handler({ request: `${PG_DIR}/1.request.json` });
  await browser.run(app);
}

// Adversarial where: a newer review's card is answered and sorts below, and the
// cards are reordered by moving the one that holds the page, whose second load
// finds the round its first load reported seen and shows no tour.
test("page tour: answering another review reorders the cards around the page's frame", async (t) => {
  const r = await pgOpenInBrowser(t);
  r.app.store.set(`${PG_DIR}/2.request.json`, req("2", "docs/b.md", { revisable: true }));
  await r.plugin.handler({ request: `${PG_DIR}/2.request.json` });
  await r.browser.run(r.app);
  assert.deepEqual(cardIds(r.app), ["2", "1"]);
  pgAssertUntouched(r);
  await click(cardBtn(r.app, "2", "Approve"));
  await r.browser.run(r.app);
  assert.deepEqual(cardIds(r.app), ["1", "2"], "the answered review sorts below");
  pgAssertUntouched(r);
});

// Adversarial where: a card whose reasons changed is thrown away and built
// again, and the page's frame is carried into the new card.
test("page tour: a card built again for a changed reason keeps the page's frame in place", async (t) => {
  const r = await pgOpenInBrowser(t);
  await pgRewrite(r, [[PG_REC, ""], [PG_PAGE, "REASON-HERON-12"]]);
  assert.match(cardFor(r.app, "1").all().map((e) => e.text).join(" "), /REASON-HERON-12/, "the card says the new reason");
  assert.equal(cardIds(r.app).length, 1);
  assert.equal(r.app.store.has(PG_NOTES), true);
  pgAssertUntouched(r);
  await click(button(cardFor(r.app, "1"), "Previous"));
  await r.browser.run(r.app);
  assert.equal(r.frame.style.display, "none", "the rebuilt card still drives the page");
  await click(button(cardFor(r.app, "1"), "Next"));
  await r.browser.run(r.app);
  assert.equal(r.frame.style.display, "");
  pgAssertUntouched(r);
});

// Adversarial where: keeping the frame in place also keeps the old page on
// screen after the record was sent again with a new page.
test("page: a card built again reads the page again when its text changed", async (t) => {
  const r = await pgOpenInBrowser(t);
  r.app.store.set(PG_PAGE, PG_DECK.replace("</body>", "<p>SECOND-PAGE-TEXT</p></body>"));
  await pgRewrite(r, [[PG_REC, ""], [PG_PAGE, "sent again"]]);
  const frames = pgFramesIn(panelEl(r.app));
  assert.deepEqual(frames, [r.frame], "the frame stays");
  assert.ok(pgDoc(r.frame).includes("SECOND-PAGE-TEXT"), "it holds the new page");
});

// Adversarial where: the slot kept from the old card still holds the frame of a
// page the review no longer lists.
test("page: a card built again without the page takes its frame away", async (t) => {
  const r = await pgOpenInBrowser(t);
  await pgRewrite(r, [[PG_REC, "page withdrawn"]]);
  assert.deepEqual(pgFramesIn(panelEl(r.app)), []);
  assert.equal(r.plugin.pages.size, 0);
});

// Adversarial where: a second review panel takes the frame for itself, and each
// redraw passes it from one panel to the other.
test("page tour: a second review panel does not take the page's frame", async (t) => {
  const r = await pgOpenInBrowser(t);
  const leaf = r.app.workspace.getRightLeaf();
  await leaf.setViewState({ type: "compass-review-panel" });
  r.plugin.renderPanel();
  await r.browser.run(r.app);
  r.plugin.renderPanel();
  await r.browser.run(r.app);
  pgAssertUntouched(r);
  assert.deepEqual(pgFramesIn(leaf.view.containerEl), []);
  assert.doesNotMatch(leaf.view.containerEl.querySelector(".compass-review-page-slot").cls, /is-open/, "no empty page space");
});

// Adversarial where: the panel is closed and opened again, and the new panel
// waits for a page whose frame is still in the closed one.
test("page: a panel opened again makes its own frame at once", async (t) => {
  const r = await pgOpenInBrowser(t);
  r.app.panelLeaves.length = 0;
  await r.plugin.openPanel();
  await r.browser.run(r.app);
  const frames = pgFramesIn(panelEl(r.app));
  assert.equal(frames.length, 1, "the new panel shows the page");
  assert.notEqual(frames[0], r.frame);
});

// Adversarial where: a second rewrite starts its own reload while the first one
// is loading, the first load is taken for the second's, and the second's load
// for a panel move, so the page loads once more than its text changed and the
// tour it started is lost.
test("page: a page rewritten again while it loads is read after that load, once", async () => {
  const { app, plugin, frame } = await pgOpen();
  const docs = [];
  const setAttribute = frame.setAttribute.bind(frame);
  frame.setAttribute = (k, v) => { if (k === "srcdoc") docs.push(v); setAttribute(k, v); };
  const send = async (mark) => {
    app.store.set(PG_PAGE, PG_DECK.replace("</body>", `<p>${mark}</p></body>`));
    app.store.set(`${PG_DIR}/1.request.json`, req("1", PG_REC, { files: [{ file: PG_REC, why: "" }, { file: PG_PAGE, why: mark }] }));
    await plugin.handler({ request: `${PG_DIR}/1.request.json` });
    await pgQuiet();
  };
  await send("TEXT-OF-SECOND");
  await send("TEXT-OF-THIRD");
  assert.equal(docs.length, 1, "the next text waits for the load in flight");
  await pgLoad(frame);
  await pgQuiet();
  assert.equal(docs.length, 2);
  assert.ok(docs[1].includes("TEXT-OF-THIRD"), "the newest text is read");
  await pgLoad(frame);
  await pgQuiet();
  assert.equal(docs.length, 2, "the load of the newest text is the last");
});

// Adversarial where: the page says or deletes its half typed words, and newer text that was typed
// in the same note on another page is cleared with them.
test("page: an emptied draft clears its own texts and the one the page was loaded with, no other", async () => {
  const typed = (text) => (body) => ({ ...body, draft: text, draft_note: "n1", drafts: { n1: text }, drafts_by: { n1: "0123456789abcdef" } });
  const { app, frame } = await pgOpen(pgSeed(typed("LOADED")(pgBody([pgNote("n1")]))));
  const store = (text) => app.store.set(PG_NOTES, JSON.stringify(typed(text)(pgRead(app)), null, 2));
  const empty = async () => {
    await pgFromFrame(frame, { type: "draft", note: "n1", text: "" });
    const { drafts, draft } = pgRead(app);
    return [drafts, draft];
  };
  assert.deepEqual(await empty(), [{}, ""], "the text it was loaded with");
  await pgFromFrame(frame, { type: "draft", note: "n1", text: "own" });
  assert.deepEqual(await empty(), [{}, ""], "its own text");
  store("from another page");
  const before = app.store.get(PG_NOTES);
  assert.deepEqual(await empty(), [{ n1: "from another page" }, "from another page"]);
  assert.equal(app.store.get(PG_NOTES), before, "the file is left alone");
  await pgFromFrame(frame, { type: "draft", note: "n1", text: "typed over it" });
  assert.deepEqual(await empty(), [{}, ""]);
});

// Adversarial where: the page is told its text is stored before it is, or is not told at all and says Saving for ever.
test("page: the panel tells the page which half typed text is stored, once it is", async () => {
  const { app, frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
  const told = () => pgPosted(frame, "draft-saved").map((p) => [p.message.note, p.message.rev]);
  await pgFromFrame(frame, { type: "draft", note: "n1", text: "wa", rev: 1 });
  assert.deepEqual(told(), [["n1", 1]]);
  assert.equal(JSON.parse(pgPosted(frame, "draft-saved")[0].store.get(PG_NOTES)).drafts.n1, "wa");
  const write = app.vault.adapter.write;
  app.vault.adapter.write = async (p, ...rest) => { if (!p.endsWith(".lock")) throw new Error("the disk is full"); return write.call(app.vault.adapter, p, ...rest); };
  await pgFromFrame(frame, { type: "draft", note: "n1", text: "water", rev: 2 });
  app.vault.adapter.write = write;
  assert.deepEqual(told(), [["n1", 1]]);
  app.store.set(PG_NOTES, JSON.stringify({ ...pgRead(app), drafts: { n1: "from another page" }, draft: "from another page" }));
  await pgFromFrame(frame, { type: "draft", note: "n1", text: "", rev: 3 });
  assert.deepEqual(told(), [["n1", 1], ["n1", 3]], "an emptied field has nothing left to store");
});

describe("page: a file that changes while a person types on its page", () => {
  const FIELD = { note: { id: "n1", anchor: {}, words: [] }, text: "half typed", start: 2, end: 4 };
  // The page with the focus of the window, its text rewritten by `rewrite(mark)`; `docs` holds each
  // text its frame was given since it opened.
  async function open(focused = true) {
    const ctx = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const docs = [];
    const setAttribute = ctx.frame.setAttribute.bind(ctx.frame);
    ctx.frame.setAttribute = (k, v) => { if (k === "srcdoc") docs.push(v); setAttribute(k, v); };
    document.activeElement = focused ? ctx.frame : null;
    const rewrite = async (mark) => {
      ctx.app.store.set(PG_PAGE, PG_DECK.replace("</body>", `<p>${mark}</p></body>`));
      ctx.app.store.set(`${PG_DIR}/1.request.json`, req("1", PG_REC, { files: [{ file: PG_REC, why: "" }, { file: PG_PAGE, why: mark }] }));
      await ctx.plugin.handler({ request: `${PG_DIR}/1.request.json` });
      await pgQuiet();
    };
    const asked = () => pgPosted(ctx.frame, "field-ask").length;
    return { ...ctx, docs, rewrite, asked };
  }

  // Adversarial where: the frame is loaded again between two letters, or the new text never comes.
  test("the page stays until the typing stops, says that it is old, and then loads the newest text once", async () => {
    const r = await open(false);
    await pgFromFrame(r.frame, { type: "typing", on: true });
    await r.rewrite("SECOND-TEXT");
    await r.rewrite("THIRD-TEXT");
    assert.equal(r.docs.length, 0, "the page is not loaded again");
    assert.ok(pgPosted(r.frame, "page").some((p) => p.message.state === "stale"));
    await pgFromFrame(r.frame, { type: "typing", on: false });
    assert.equal(r.docs.length, 1);
    assert.ok(r.docs[0].includes("THIRD-TEXT"));
    await pgLoad(r.frame);
    await r.rewrite("FOURTH-TEXT");
    assert.equal(r.docs.length, 2, "nobody types on the new page");
  });

  // Adversarial where: the field keeps the focus inside its frame, so the page never says it was left.
  test("the page loads at once when another part of the window takes the focus", async () => {
    const r = await open();
    await pgFromFrame(r.frame, { type: "typing", on: true });
    await r.rewrite("SECOND-TEXT");
    assert.equal(r.docs.length, 0);
    document.activeElement = null;
    for (const fn of pageState.listeners.focusin || []) fn({ target: panelEl(r.app) });
    await pgQuiet();
    assert.equal(r.docs.length, 1);
  });

  // Adversarial where: the new page has the words and no cursor, or takes the focus from a field of the window.
  test("the new page is given the field, the focus and the cursor the old one had", async () => {
    const r = await open();
    await r.rewrite("SECOND-TEXT");
    assert.deepEqual([r.asked(), r.docs.length], [1, 0], "the old page is asked before it goes");
    await pgFromFrame(r.frame, { type: "field", field: FIELD });
    assert.equal(r.docs.length, 1);
    document.activeElement = null;
    await pgLoad(r.frame);
    assert.deepEqual(pgPosted(r.frame, "field-go").map((p) => p.message), [{ type: "field-go", field: FIELD, focus: true }]);
    assert.equal(document.activeElement, r.frame, "a sandboxed frame takes the focus only from its parent");
    document.activeElement = null;
    await r.rewrite("THIRD-TEXT");
    await pgLoad(r.frame);
    assert.equal(r.asked(), 1, "a page without the focus has no cursor to keep");
    assert.equal(pgPosted(r.frame, "field-go").length, 1);
    assert.equal(document.activeElement, null);
  });

  // Adversarial where: the person went on to a document while the new page loaded, and it takes the keyboard from it.
  test("the new page takes the focus back only from the frame or from nothing", async () => {
    const editor = createDiv();
    const cases = [["another field", () => editor, false], ["the frame", (r) => r.frame, true], ["nothing", () => null, true]];
    const { body } = document;
    document.body = createDiv();
    try {
      for (const [name, active, taken] of [...cases, ["the body", () => document.body, true]]) {
        const r = await open();
        await r.rewrite("SECOND-TEXT");
        await pgFromFrame(r.frame, { type: "field", field: FIELD });
        document.activeElement = active(r);
        await pgLoad(r.frame);
        assert.equal(document.activeElement === r.frame, taken, name);
        assert.deepEqual(pgPosted(r.frame, "field-go").map((p) => p.message), [{ type: "field-go", field: FIELD, focus: taken }], name);
      }
    } finally {
      document.body = body;
      document.activeElement = null;
    }
  });

  // Adversarial where: a page of an older version never answers, so its new text never comes.
  test("a page that does not say its field loads all the same, and one on which typing begins stays", async () => {
    const r = await open();
    await r.rewrite("SECOND-TEXT");
    await pgUntil(() => r.docs.length === 1, "the load");
    await pgLoad(r.frame);
    await r.rewrite("THIRD-TEXT");
    await pgDeliver(r.frame, { type: "typing", on: true });
    await pgFromFrame(r.frame, { type: "field", field: FIELD });
    assert.equal(r.docs.length, 1);
    assert.equal(pgPosted(r.frame, "field-stay").length, 1, "it takes keys again at once");
  });

  // Adversarial where: the last letters are on their way to the notes file when the new page is built from it.
  test("the new page is built after the words of the old one are stored", async () => {
    const r = await open(false);
    await pgFromFrame(r.frame, { type: "typing", on: true });
    await r.rewrite("SECOND-TEXT");
    const write = r.app.vault.adapter.write;
    r.app.vault.adapter.write = async (...args) => { await pgSleep(20); return write.apply(r.app.vault.adapter, args); };
    await pgDeliver(r.frame, { type: "draft", note: "n1", text: "LAST-LETTERS" });
    await pgDeliver(r.frame, { type: "typing", on: false });
    await pgUntil(() => r.docs.length === 1, "the load");
    assert.ok(r.docs[0].includes("LAST-LETTERS"));
  });

  // Adversarial where: the script in the frame never watches the typing, or lets a key in that would go with the page.
  test("the script of the frame tells the typing and the field, and takes no key once it told the field", async () => {
    const { frame } = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const posted = [];
    const listeners = {};
    let tell = null;
    let ended = 0;
    const parent = { postMessage: (m) => posted.push(m) };
    const hosts = [];
    const api = {
      boot: (host) => { hosts.push(host); host.listen(() => {}); return { heldField: () => FIELD }; },
      watchTyping: (doc, told) => { tell = told; return () => { ended += 1; }; },
    };
    const win = { CompassNotes: api, addEventListener: (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); } };
    const scripts = [...pgDoc(frame).matchAll(/<script>([\s\S]*?)<\/script>/g)];
    new Function("window", "document", "parent", "CompassNotes", scripts.at(-1)[1])(win, {}, parent, api);
    const key = () => {
      let taken = true;
      for (const fn of listeners.keydown || []) fn({ type: "keydown", preventDefault() { taken = false; }, stopImmediatePropagation() {} });
      return taken;
    };
    tell(true);
    assert.deepEqual(posted.splice(0), [{ type: "typing", on: true }]);
    hosts[0].post({ type: "draft", note: "n1", text: "t" });
    assert.equal(ended, 0);
    hosts[0].post({ type: "send", n: 1, notes: [] });
    assert.equal(ended, 1, "Send ends the typing");
    posted.length = 0;
    assert.equal(key(), true);
    for (const fn of listeners.message) fn({ source: parent, data: { type: "field-ask" } });
    assert.deepEqual(posted, [{ type: "field", field: FIELD }]);
    assert.equal(key(), false);
    for (const fn of listeners.message) fn({ source: parent, data: { type: "field-stay" } });
    assert.equal(key(), true, "a page that is told to stay takes keys at once");
    for (const fn of listeners.message) fn({ source: parent, data: { type: "field-ask" } });
    assert.equal(key(), false);
    await pgSleep(1100);
    assert.equal(key(), true, "a page that stays takes keys again");
  });
});

describe("page: a write of the page that fails", () => {
  // The page with a disk that takes nothing but locks while `disk.full`; `wait()` runs the waiting
  // timers of a second or more, and `waits` holds how long each of them was set for.
  async function open(t) {
    const ctx = await pgOpen(pgSeed(pgBody([pgNote("n1")])));
    const docs = [];
    const setAttribute = ctx.frame.setAttribute.bind(ctx.frame);
    ctx.frame.setAttribute = (k, v) => { if (k === "srcdoc") docs.push(v); setAttribute(k, v); };
    document.activeElement = null;
    const disk = { full: false };
    const { adapter } = ctx.app.vault;
    const { write } = adapter;
    adapter.write = async (p, ...rest) => {
      if (disk.full && !p.endsWith(".lock")) throw new Error("the disk is full");
      return write.call(adapter, p, ...rest);
    };
    const real = { setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout };
    const held = new Map();
    const waits = [];
    globalThis.setTimeout = (fn, ms, ...rest) => {
      if (!(ms >= 1000)) return real.setTimeout(fn, ms, ...rest);
      const timer = { unref() {} };
      waits.push(ms);
      held.set(timer, fn);
      return timer;
    };
    globalThis.clearTimeout = (timer) => { if (!held.delete(timer)) real.clearTimeout(timer); };
    t.after(() => Object.assign(globalThis, real));
    const wait = async () => {
      for (const [timer, fn] of [...held]) if (held.delete(timer)) fn();
      await pgQuiet();
    };
    const change = async (mark) => {
      ctx.app.store.set(PG_PAGE, PG_DECK.replace("</body>", `<p>${mark}</p></body>`));
      await ctx.plugin.rereadPage([...ctx.plugin.pages][0]);
      await pgQuiet();
    };
    const type = (text, rev, note = "n1") => pgFromFrame(ctx.frame, { type: "draft", note, text, rev });
    const told = () => pgPosted(ctx.frame, "draft-saved").map((p) => p.message.rev);
    return { ...ctx, docs, disk, wait, waits, held, change, type, told };
  }

  // Adversarial where: the new page is built from a file that lacks the words, and they are on no page.
  test("keeps the page until it is stored, and the new page holds it", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await r.type("LOST-WORDS", 1);
    document.activeElement = r.frame;
    await r.change("SECOND-TEXT");
    document.activeElement = null;
    assert.equal(r.docs.length, 0);
    assert.equal(pgPosted(r.frame, "field-ask").length, 0, "a page that stays takes keys all the time");
    r.disk.full = false;
    await r.wait();
    assert.deepEqual(r.told(), [1]);
    assert.equal(r.docs.length, 1, "the new page comes by itself");
    assert.ok(r.docs[0].includes("LOST-WORDS") && r.docs[0].includes("SECOND-TEXT"));
  });

  // Adversarial where: it is tried once more and dropped, tried without a rest, or named to the person each time.
  test("is made again after growing waits until it is stored, and is named once", async (t) => {
    const r = await open(t);
    const before = notices.length;
    r.disk.full = true;
    await r.type("water", 1);
    for (let i = 0; i < 6; i++) await r.wait();
    assert.deepEqual(r.waits, [1000, 2000, 4000, 8000, 16000, 30000, 30000]);
    await assert.rejects(() => r.plugin.finishReviewWrites(), "the add-on does not load itself again over it");
    assert.equal(notices.slice(before).filter((n) => /saving notes failed/.test(n)).length, 1);
    r.disk.full = false;
    await r.wait();
    assert.equal(pgRead(r.app).drafts.n1, "water");
    assert.equal(r.held.size, 0);
    await r.plugin.finishReviewWrites();
  });

  // Adversarial where: the older text of a note is written over the newer one, or the text of one note takes the place of another's.
  test("gives way to what the page wrote later in its place, and to nothing else", async (t) => {
    const r = await open(t);
    await pgFromFrame(r.frame, pgNotesMsg(1, [pgNote("n1"), pgNote("n2")]));
    r.disk.full = true;
    await r.type("older", 1);
    await r.type("other note", 2, "n2");
    r.disk.full = false;
    await r.type("newer", 3);
    await r.wait();
    assert.deepEqual(pgRead(r.app).drafts, { n1: "newer", n2: "other note" });
    assert.deepEqual(r.told(), [3, 2]);
  });

  // Adversarial where: only a draft is made again, and a message, an answer or a pick is lost.
  test("is made again whatever the page wrote", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await pgFromFrame(r.frame, pgNotesMsg(5, [pgNote("n1"), pgNote("n2")]));
    await pgFromFrame(r.frame, { type: "widget", record: { type: "w", id: "q9", picked: "a" }, rev: 6 });
    await pgFromFrame(r.frame, { type: "tour", seen: true, round: 1 });
    await r.change("SECOND-TEXT");
    assert.equal(r.docs.length, 0);
    r.disk.full = false;
    await r.wait();
    const body = pgRead(r.app);
    assert.deepEqual(pgIds(body), ["n1", "n2"]);
    assert.equal(Object.keys(body.widgets).length, 1);
    assert.equal(body.tour_seen, 1);
    assert.deepEqual(pgSavedRevs(r.frame), [5, 6]);
    assert.equal(r.docs.length, 1);
  });

  // Adversarial where: the panel was closed with a write waiting: its words are dropped, or they come
  // later over what was typed since, or a review that is gone gets its notes file back.
  test("is made again for a page that is gone, over nothing newer and into no review that is gone", async (t) => {
    const r = await open(t);
    const [rec] = r.plugin.pages;
    r.disk.full = true;
    await r.type("half typed", 1);
    r.plugin.dropPage(rec);
    r.disk.full = false;
    await r.wait();
    assert.equal(pgRead(r.app).drafts.n1, "half typed");
    const again = await open(t);
    again.disk.full = true;
    await again.type("older", 1);
    again.plugin.dropPage([...again.plugin.pages][0]);
    again.disk.full = false;
    again.app.store.set(PG_NOTES, JSON.stringify({ ...pgRead(again.app), draft: "newer", draft_note: "n1", drafts: { n1: "newer" } }));
    await again.wait();
    assert.equal(pgRead(again.app).drafts.n1, "newer");
    const closed = await open(t);
    closed.disk.full = true;
    await closed.type("late", 1);
    closed.disk.full = false;
    for (const key of [`${PG_DIR}/1.request.json`, PG_NOTES]) closed.app.store.delete(key);
    await closed.wait();
    assert.equal(closed.app.store.has(PG_NOTES), false);
    assert.equal(closed.held.size, 0);
  });

  // Adversarial where: another writer of the notes stored a newer text of the note while the write waited,
  // and the older one is written over it.
  test("is not made again over a text that another page stored meanwhile", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await r.type("older", 1);
    r.disk.full = false;
    r.app.store.set(PG_NOTES, JSON.stringify({ ...pgRead(r.app), draft: "newer", draft_note: "n1", drafts: { n1: "newer" } }));
    await r.wait();
    assert.equal(pgRead(r.app).drafts.n1, "newer");
  });

  // Adversarial where: the accepted move waits, the person draws the note on a third card, and the note
  // gets the card of the older move with the place of the newer one.
  test("puts no note back on the card of an accepted move after the note was moved on", async (t) => {
    const r = await open(t);
    const card = () => pgRead(r.app).notes.find((n) => n.id === "n1").anchor.card_id;
    const on = (card_id) => [pgNote("n1", { anchor: { ...pgNote("n1").anchor, card_id } })];
    await pgFromFrame(r.frame, pgNotesMsg(1, on("c1")));
    r.disk.full = true;
    await pgFromFrame(r.frame, { type: "move-accepted", note: "n1", card_id: "c2" });
    await pgFromFrame(r.frame, pgNotesMsg(2, on("c2")));
    r.disk.full = false;
    await pgFromFrame(r.frame, pgNotesMsg(3, on("c3")));
    assert.equal(card(), "c3");
    await r.wait();
    assert.equal(card(), "c3");
  });

  // Adversarial where: Obsidian moves the panel and draws the frame again while the write waits, the
  // person types and empties the field on the new page, and the text of the old page comes back.
  test("brings no text of an earlier page back into a field that was emptied since", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await r.type("older", 1);
    await pgLoad(r.frame);
    await pgQuiet();
    r.disk.full = false;
    await pgLoad(r.frame);
    await r.type("newer", 1);
    await r.type("", 2);
    await r.wait();
    assert.deepEqual(pgRead(r.app).drafts || {}, {});
  });

  const other = (r, change) => {
    const body = pgRead(r.app);
    change(body);
    r.app.store.set(PG_NOTES, JSON.stringify(body));
  };

  // Adversarial where: another page emptied the draft while the write waited, and the text it sent as a message comes back as a draft.
  test("is not made again over a draft that another page emptied, and the label does not say it is stored", async (t) => {
    const r = await open(t);
    await r.type("first", 1);
    r.disk.full = true;
    await r.type("first and more", 2);
    r.disk.full = false;
    other(r, (body) => { body.drafts = {}; body.draft = ""; delete body.draft_note; });
    await r.wait();
    assert.deepEqual(pgRead(r.app).drafts, {});
    assert.deepEqual(r.told(), [1]);
    assert.equal(r.held.size, 0);
  });

  // Adversarial where: the first try could not read the file, so what it held then is not known.
  test("gives way after a first try that read nothing, and is stored over what the page itself wrote", async (t) => {
    const r = await open(t);
    const { adapter } = r.app.vault;
    const { read } = adapter;
    const blind = (on) => { adapter.read = on ? async (p) => { if (p === PG_NOTES) throw new Error("locked"); return read.call(adapter, p); } : read; };
    await r.type("mine", 1);
    blind(true);
    await r.type("mine, longer", 2);
    blind(false);
    await r.wait();
    assert.equal(pgRead(r.app).drafts.n1, "mine, longer");
    blind(true);
    await r.type("mine, longest", 3);
    blind(false);
    other(r, (body) => { body.drafts.n1 = body.draft = "of another page"; });
    await r.wait();
    assert.equal(pgRead(r.app).drafts.n1, "of another page");
  });

  // Adversarial where: the older text of one panel comes back into a field the person filled and emptied in another.
  test("gives way to what another panel of the page wrote later", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await r.type("older", 1);
    r.disk.full = false;
    await openDoc(r.app, PG_REC);
    await r.plugin.openViewPanel();
    await settle();
    const second = await pgUntil(() => pgFrameIn(viewEl(r.app)), "the page in the view panel");
    await pgLoad(second);
    await pgFromFrame(second, { type: "draft", note: "n1", text: "newer", rev: 1 });
    await pgFromFrame(second, { type: "draft", note: "n1", text: "", rev: 2 });
    await r.wait();
    assert.deepEqual(pgRead(r.app).drafts, {});
  });

  // Adversarial where: an answer or a pick of another page, stored under an earlier clock while the write waited, is written over.
  test("leaves an answer, a pick and a field of a note that another page stored meanwhile, and stores the rest", async (t) => {
    const r = await open(t);
    const mine = { type: "w", id: "q9", picked: "a" };
    const theirs = { type: "w", id: "q9", picked: "b" };
    const said = { author: "human", at: "2026-07-01T10:00:00Z", text: "my words" };
    r.disk.full = true;
    await pgFromFrame(r.frame, { type: "widget", record: mine, rev: 1 });
    await pgFromFrame(r.frame, pgNotesMsg(2, [pgNote("n1", { kind: "good", resolved: true, messages: [...pgNote("n1").messages, said] })]));
    r.disk.full = false;
    other(r, (body) => {
      body.widgets = { [JSON.stringify(["w", "q9"])]: { record: theirs, at: "2020-01-01T00:00:00.000Z" } };
      body.notes[0].kind = "bad";
    });
    await r.wait();
    const body = pgRead(r.app);
    assert.deepEqual(Object.values(body.widgets).map((w) => w.record.picked), ["b"]);
    const [note] = body.notes;
    assert.deepEqual([note.kind, note.resolved, note.messages.at(-1).text], ["bad", true, "my words"]);
    assert.equal(r.held.size, 0);
  });

  // Adversarial where: the page posts all its notes again for a new one, and an older mark that failed goes over another page's.
  test("gives way also as part of the next save of the notes, whose new marks are stored", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await pgFromFrame(r.frame, pgNotesMsg(1, [pgNote("n1", { kind: "good" })]));
    r.disk.full = false;
    other(r, (body) => { body.notes[0].kind = "bad"; });
    await pgFromFrame(r.frame, pgNotesMsg(2, [pgNote("n1", { kind: "good", resolved: true }), pgNote("n2")]));
    const [note, added] = pgRead(r.app).notes;
    assert.deepEqual([note.kind, note.resolved, added.id], ["bad", true, "n2"]);
    await pgFromFrame(r.frame, pgNotesMsg(3, [pgNote("n1", { kind: "research", resolved: true }), pgNote("n2")]));
    assert.equal(pgRead(r.app).notes[0].kind, "research");
  });

  // Adversarial where: the page posts all its notes again for a message, and the change that failed before takes
  // its own second post for a newer write: it is dropped, and the page is told that it is stored.
  test("stores a change of a note that failed in two saves of the page, when nobody else wrote", async (t) => {
    const changes = { kind: "good", resolved: true, deleted: true, anchor: { ...pgNote("n1").anchor, card_id: "c-idea" } };
    for (const [key, value] of Object.entries(changes)) {
      const r = await open(t);
      const mark = pgNote("n1", { [key]: value });
      await pgFromFrame(r.frame, pgNotesMsg(1, [pgNote("n1"), pgNote("n2")]));
      r.disk.full = true;
      await pgFromFrame(r.frame, pgNotesMsg(2, [mark, pgNote("n2")]));
      await pgFromFrame(r.frame, pgNotesMsg(3, [mark, pgNote("n2", { messages: [...pgNote("n2").messages, pgMsg("human", 9, "more")] })]));
      r.disk.full = false;
      await r.wait();
      assert.deepEqual(pgRead(r.app).notes[0][key], value, key);
    }
  });

  // Adversarial where: a message said in one panel empties a draft that panel never had, and the half typed
  // text that waits in the other panel is taken for older and dropped.
  test("keeps a half typed text that waits while another panel says a message in the same note", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await r.type("half typed", 1);
    r.disk.full = false;
    await openDoc(r.app, PG_REC);
    await r.plugin.openViewPanel();
    await settle();
    const second = await pgUntil(() => pgFrameIn(viewEl(r.app)), "the page in the view panel");
    await pgLoad(second);
    await pgFromFrame(second, { type: "draft", note: "n1", text: "", rev: 1 });
    await pgFromFrame(second, pgNotesMsg(2, [pgNote("n1", { messages: [...pgNote("n1").messages, pgMsg("human", 9, "said")] })]));
    await r.wait();
    assert.equal((pgRead(r.app).drafts || {}).n1, "half typed");
  });

  // Adversarial where: two picks of one id and different types take one place, and the first is dropped.
  test("holds a place for each pick by its type and id", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await pgFromFrame(r.frame, { type: "widget", record: { type: "scale", id: "q9", value: 3 }, rev: 1 });
    await pgFromFrame(r.frame, { type: "widget", record: { type: "order", id: "q9", value: [2, 1] }, rev: 2 });
    r.disk.full = false;
    await r.wait();
    assert.deepEqual(Object.values(pgRead(r.app).widgets).map((w) => w.record.type).sort(), ["order", "scale"]);
  });

  // Adversarial where: the note went on to a third card, and the proposal that was accepted asks again.
  test("answers the proposal of an accepted move also where the note went on", async (t) => {
    const r = await open(t);
    const on = (card_id) => [pgNote("n1", { anchor: { ...pgNote("n1").anchor, card_id } })];
    other(r, (body) => { body.notes[0].proposal = { card_id: "c2", at: null }; });
    r.disk.full = true;
    await pgFromFrame(r.frame, { type: "move-accepted", note: "n1", card_id: "c2" });
    r.disk.full = false;
    await pgFromFrame(r.frame, pgNotesMsg(2, on("c3")));
    await r.wait();
    const [note] = pgRead(r.app).notes;
    assert.deepEqual([note.anchor.card_id, note.proposal], ["c3", undefined]);
  });

  // Adversarial where: the timer of a waiting write, or of one on its way, writes for an add-on that is switched off.
  test("waits no more once the add-on is unloaded", async (t) => {
    const r = await open(t);
    r.disk.full = true;
    await r.type("waits", 1);
    assert.equal(r.held.size, 1);
    const { adapter } = r.app.vault;
    const { write } = adapter;
    let fail;
    adapter.write = async (p, ...rest) => (p.endsWith(".lock") ? write.call(adapter, p, ...rest) : new Promise((_, no) => { fail = no; }));
    await pgDeliver(r.frame, { type: "draft", note: "n2", text: "on its way", rev: 2 });
    await pgUntil(() => fail, "the write");
    r.plugin.onunload();
    assert.equal(r.held.size, 0);
    fail(new Error("the disk is full"));
    await pgQuiet();
    assert.equal(r.held.size, 0);
  });

  // Adversarial where: the person waits for a page that does not come and nothing says why, or the words stay after the text is stored.
  test("is named as what holds the new version back until it is stored", async (t) => {
    const r = await open(t);
    const states = () => pgPosted(r.frame, "page").map((p) => p.message);
    await pgFromFrame(r.frame, { type: "typing", on: true });
    await r.change("SECOND-TEXT");
    assert.deepEqual(states(), [{ type: "page", state: "stale" }]);
    r.disk.full = true;
    await r.type("water", 1);
    await r.wait();
    assert.deepEqual(states().slice(1), [{ type: "page", state: "stale", unsaved: true }]);
    r.disk.full = false;
    await r.type("water and light", 2);
    assert.deepEqual(states().slice(2), [{ type: "page", state: "stale" }]);
    r.app.store.set(PG_PAGE, PG_DECK);
    await pgFromFrame(r.frame, { type: "typing", on: false });
    assert.deepEqual([states().at(-1), r.docs.length], [{ type: "page", state: "idle" }, 0], "the file is again as the page shows it");
  });

  // Adversarial where: the page's file goes away, or cannot be drawn, while its page tells the field, and the page takes no keys.
  test("a page that was asked for its field is told to stay when the new one cannot come", async (t) => {
    const r = await open(t);
    const [rec] = r.plugin.pages;
    const field = { type: "field", field: null };
    document.activeElement = r.frame;
    t.after(() => { document.activeElement = null; });
    const stays = () => pgPosted(r.frame, "field-stay").length;
    r.app.store.set(PG_PAGE, PG_DECK.replace("</body>", "<p>SECOND</p></body>"));
    let over = r.plugin.rereadPage(rec).catch(() => {});
    await pgUntil(() => pgPosted(r.frame, "field-ask").length === 1, "the question");
    r.app.store.delete(PG_PAGE);
    await pgFromFrame(r.frame, field);
    await over;
    assert.equal(stays(), 1);
    r.app.store.set(PG_PAGE, PG_DECK.replace("</body>", "<p>THIRD</p></body>"));
    r.plugin.pageSrcdoc = async () => { throw new Error("no layer"); };
    over = r.plugin.rereadPage(rec);
    await pgUntil(() => pgPosted(r.frame, "field-ask").length === 2, "the question");
    await pgFromFrame(r.frame, field);
    await over;
    assert.equal(stays(), 2);
  });
});

describe("the status of a review no one reports on", () => {
  const OWNER = "s-1";
  const turnFile = "tmp/turns/s-1.json";
  const turn = (state) => JSON.stringify({ state, at: Date.now() / 1000, ended_at: state === "running" ? null : Date.now() / 1000, pid: null, last: "Waiting for the seeds" });
  const seed = () => ({
    [`${PLUGIN_DIR}/machine.js`]: fs.readFileSync(path.join(__dirname, "..", "compass-review", "machine.js"), "utf8"),
    [`${PG_DIR}/1.owner`]: OWNER,
    [`${PG_DIR}/1.verdict.1.json`]: JSON.stringify({ id: "1", verdict: "changes", files: [{ index: 1, file: PG_PAGE, read: true, verdict: "changes" }], at: new Date().toISOString() }),
    [`${PG_DIR}/1.verdict.1.taken`]: "",
    [turnFile]: turn("running"),
  });

  test("tells an open page that Compass stopped once the owning session's turn ends", async () => {
    /** Adversarial where: the host only forwards the notes file, so a page keeps reading working
     *  after the turn that was working on it has ended. */
    const ctx = await pgOpen(seed());
    ctx.app.vault.adapter.stat = async () => ({ mtime: Date.now() - 60000 });
    await ctx.plugin.recheck();
    const told = () => pgPosted(ctx.frame, "status").map((p) => p.message.status);
    await pgUntil(() => told().some((s) => s && s.state === "working") || pgDoc(ctx.frame).includes('"state":"working"'), "the working status");
    ctx.app.store.set(turnFile, turn("ended"));
    await ctx.plugin.recheck();
    const stopped = await pgUntil(() => told().find((s) => s && s.state === "stopped"), "the stopped status");
    assert.equal(stopped.last, "Waiting for the seeds");
    const count = told().length;
    await ctx.plugin.recheck();
    await pgQuiet();
    assert.equal(told().length, count, "an unchanged status is told once");
  });
});

describe("page: files beside the page load in the frame", () => {
  const address = (p) => `app://vault-id/C:/garden%20vault/${p}?1700000000000`;
  const page = '<!doctype html><html><head><meta charset="utf-8"></head><body>' +
    '<section data-slide-id="s1"><article data-card-id="c-finding"><img src="probe/size-10.png">' +
    '<a href="#s1">here</a></article></section></body></html>';
  const openWithAddresses = async (html) => {
    pgFresh();
    const r = await loaded(pgFiles({}, { page: html }));
    r.app.vault.adapter.getResourcePath = address;
    await r.plugin.handler({ request: `${PG_DIR}/1.request.json` });
    await click(button(cardFor(r.app, "1"), "Next"));
    await sleep();
    return pgDoc(await pgUntil(() => pgFrameIn(panelEl(r.app)), "the page frame"));
  };

  test("page: the frame's base is the page file's address in the vault, ahead of every relative address", async () => {
    const doc = await openWithAddresses(page);
    const base = `<base href="${address(PG_PAGE)}">`;
    assert.equal(doc.split("<base ").length - 1, 1);
    assert.ok(doc.indexOf(base) >= 0 && doc.indexOf(base) < doc.indexOf('src="probe/size-10.png"'), doc.slice(0, 200));
    assert.equal(new URL("probe/size-10.png", address(PG_PAGE)).href, "app://vault-id/C:/garden%20vault/specs/probe/size-10.png");
  });

  test("page: a fragment link and a history change stay in the frame's own document under the base", async () => {
    const doc = await openWithAddresses(page);
    const source = /<base [^>]*><script>([\s\S]*?)<\/script>/.exec(doc)[1];
    const calls = [];
    const clicks = [];
    const history = { pushState: () => {}, replaceState: (state, title, url) => calls.push(url) };
    const location = { href: "about:srcdoc#old", hash: "#old" };
    const window = { addEventListener: (type, fn) => type === "click" && clicks.push(fn) };
    new Function("history", "location", "window", source)(history, location, window);
    history.replaceState(null, "", "#s1");
    history.replaceState(null, "", "other");
    assert.deepEqual(calls, ["about:srcdoc#s1", "other"]);
    let prevented = false;
    const link = { getAttribute: (name) => (name === "href" ? "#s1" : null) };
    clicks[0]({ button: 0, target: { closest: () => link }, preventDefault: () => { prevented = true; } });
    assert.equal(location.hash, "#s1");
    assert.ok(prevented);
  });

  test("page: a page with no head or html tag keeps its doctype first", async () => {
    const doc = await openWithAddresses('<!doctype html><section data-slide-id="s1"><img src="a.png"></section>');
    assert.ok(doc.startsWith("<!doctype html><base "), doc.slice(0, 80));
  });

  test("page: a page that sets its own base keeps it", async () => {
    const doc = await openWithAddresses(page.replace("<head>", '<head><base href="https://example.invalid/">'));
    assert.equal(doc.split("<base ").length - 1, 1);
    assert.ok(doc.includes('<base href="https://example.invalid/">'));
  });
});
