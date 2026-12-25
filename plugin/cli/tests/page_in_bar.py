"""A served page and the review bar's relay, run together under Node.

`PAGE_IN_BAR` defines `pageInBar(options)`: `options.host` (the script the
service adds to a page) and `options.relay` (the bar's `web.RELAY_SCRIPT`) each
run in a context of its own and reach the other only by `postMessage`, the bar
calling `options.fetch` and opening the event streams of `sources`. It returns
`delivered` (what the note layer was told), `layer` (the host the layer posts
to), `toBar` (what the page posted), `sources`, `pageTimers`, `reloads` and
`fromBar(message, source)`, a message put to the page. With `options.barLate` the
relay starts at `startBar()`, and what the page posts before it is heard by no
one. `alerts` holds the words of each notice as the page puts it up, and `box()` the
words of the one it shows now, or null. `leave()` tells the bar the page is gone.
`types(on)` tells the bar that the person types in the page, or stopped, and `line` is the line the
bar shows over the page. `barWindow` is the window of the bar, `barListeners` holds what listens on its
document and `frame` is the frame of the page in it. `input(type)` says whether the page takes an
input of that type. The timers of the bar wait in `barTimers`, each `{fn, ms}`, until a test runs them, or run by the clock with
`options.barClock`. `settle()` waits for the messages and replies in flight.
"""

PAGE_IN_BAR = r"""
const vm = require("vm");
function pageInBar(options) {
  const held = { delivered: [], toBar: [], sources: [], pageTimers: [], reloads: 0, layer: null, alerts: [], barTimers: [], inputs: {} };
  let shown = null;
  held.box = () => (shown ? shown.textContent : null);
  const barClock = options.barClock ? { setTimeout, clearTimeout } : {
    setTimeout(fn, ms) { const timer = { fn, ms }; held.barTimers.push(timer); return timer; },
    clearTimeout(timer) { held.barTimers = held.barTimers.filter((t) => t !== timer); },
  };
  const pageHandlers = [];
  const barHandlers = [];
  const state = Object.assign({ channel: "d".repeat(64) }, options.state);
  const copy = (m) => JSON.parse(JSON.stringify(m));
  const bar = { postMessage(m) {
    const data = copy(m);
    held.toBar.push(data);
    setImmediate(() => barHandlers.forEach((f) => f({ source: frameWindow, data })));
  } };
  const frameWindow = { postMessage(m) {
    const data = copy(m);
    setImmediate(() => pageHandlers.forEach((f) => f({ source: bar, data })));
  } };
  held.fromBar = (data, source) => pageHandlers.forEach((f) => f({ source: source || bar, data }));
  held.leave = () => bar.postMessage({ type: "compass-bye", channel: state.channel });
  const attrs = { src: "/r/abc/1/" + "a".repeat(64), "data-channel": state.channel };
  const frame = { contentWindow: frameWindow, getAttribute: (n) => (n in attrs ? attrs[n] : null) };
  function EventSource(url) {
    this.url = url;
    this.closed = false;
    this.close = () => { this.closed = true; };
    held.sources.push(this);
  }
  held.barWindow = { addEventListener(t, f) { if (t === "message") barHandlers.push(f); } };
  held.frame = frame;
  held.barListeners = {};
  held.line = null;
  held.makeLine = () => ({ setAttribute() {}, remove() { held.line = null; } });
  // The person types in the page, or stops, as the page's own watch tells the bar.
  held.types = (on) => bar.postMessage({ type: "compass-typing", channel: state.channel, on });
  held.startBar = () => vm.runInNewContext(options.relay, {
    window: held.barWindow,
    document: { addEventListener(t, f) { held.barListeners[t] = f; }, createElement: () => held.makeLine(),
      body: { appendChild(line) { held.line = line; } }, querySelectorAll: (s) => (s === ".stage iframe" ? [frame] : []) },
    ...barClock, EventSource: options.EventSource || EventSource, fetch: options.fetch,
  });
  if (!options.barLate) held.startBar();
  const CompassNotes = { boot(host) { held.layer = host; host.listen((m) => held.delivered.push(m)); } };
  const window = { CompassNotes, parent: bar, addEventListener(t, f) {
    if (t === "message") pageHandlers.push(f);
    else (held.inputs[t] = held.inputs[t] || []).push(f);
  } };
  // Whether the page takes an input of this type now.
  held.input = (type) => {
    let taken = true;
    for (const f of held.inputs[type] || []) f({ type, preventDefault() { taken = false; }, stopImmediatePropagation() {} });
    return taken;
  };
  vm.runInNewContext(options.host, {
    window, CompassNotes,
    location: { reload() { held.reloads += 1; } },
    document: {
      createElement: () => ({ setAttribute() {}, style: {}, remove() { shown = null; } }),
      body: { appendChild(notice) { shown = notice; held.alerts.push(notice.textContent); } },
      getElementById: () => ({ textContent: JSON.stringify(state) }),
    },
    setTimeout(fn, ms) { const timer = { fn, ms }; held.pageTimers.push(timer); return timer; },
    clearTimeout(timer) { held.pageTimers = held.pageTimers.filter((t) => t !== timer); },
  });
  return held;
}
const settle = async () => { for (let i = 0; i < 16; i++) await new Promise((r) => setImmediate(r)); };
"""
