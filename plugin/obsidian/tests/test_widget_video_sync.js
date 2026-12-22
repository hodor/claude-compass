// A choice between videos played in step: one play, pause and seek control for the videos of a
// fieldset marked data-sync="yes". The videos here are stand-ins that record what they are told.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const notes = require("../compass-review/notes.js");
const { builtIns } = require("../compass-review/widgets/index.js");

const kit = (() => {
  const source = fs.readFileSync(path.join(__dirname, "test_notes.js"), "utf8");
  const start = source.indexOf("const kit = (() => {");
  const end = source.indexOf("\n})();\n", start);
  assert.ok(start >= 0 && end > start, "test_notes.js no longer holds the stand-in DOM block");
  const body = source.slice(start + "const kit = ".length, end + "\n})()".length);
  return new Function("assert", `return ${body};`)(assert);
})();

const INLINE = "data:video/webm;base64,AAAA";
const OPTIONS = [
  { id: "before", kind: "video", src: INLINE, label: "Before" },
  { id: "after", kind: "video", src: "https://example.org/after.webm", label: "After" },
  { id: "keep", kind: "text", text: "Neither" },
];

function fieldset(doc, sync) {
  const set = doc.createElement("fieldset");
  set.setAttribute("class", "answer");
  set.setAttribute("data-answer-id", "c-q");
  set.setAttribute("data-widget", "choice");
  set.setAttribute("data-options", JSON.stringify(OPTIONS));
  if (sync) set.setAttribute("data-sync", "yes");
  return set;
}

// Gives each video element the media members a browser would, and keeps a log of the calls.
function stub(videos, durations) {
  videos.forEach((v, i) => {
    Object.assign(v, { duration: durations[i], currentTime: 0, paused: true, ended: false, plays: 0, seeks: [] });
    let at = 0;
    Object.defineProperty(v, "currentTime", { get: () => at, set: (t) => { v.seeks.push(t); at = t; v.ended = false; }, configurable: true });
    v.to = (t) => { at = t; };
    v.play = () => { v.plays += 1; v.paused = false; return Promise.resolve(); };
    v.pause = () => { v.paused = true; };
  });
}

const fire = (e, type) => e.dispatchEvent({ type, bubbles: false });

function draw({ sync = true, durations = [10, 10] } = {}) {
  const doc = new kit.FakeDocument();
  const set = fieldset(doc, sync);
  doc.body.appendChild(set);
  const registry = notes.createWidgetRegistry();
  for (const entry of builtIns) registry.register(entry.type, entry.factory);
  const saved = [];
  const widget = registry.create({ type: "choice", id: "c-q", options: OPTIONS }, { doc, element: set, save: (r) => saved.push(r) });
  widget.draw(set);
  const all = () => kit.descendants(set);
  const videos = all().filter((e) => e.localName === "video");
  stub(videos, durations);
  for (const v of videos) fire(v, "loadedmetadata");
  const play = all().find((e) => e.getAttribute("class") === "cw-play");
  const seek = all().find((e) => e.getAttribute("class") === "cw-seek");
  const tiles = all().filter((e) => e.getAttribute("role") === "radio");
  return { doc, set, widget, saved, videos, play, seek, tiles };
}

const times = (ctx) => ctx.videos.map((v) => v.currentTime);
const paused = (ctx) => ctx.videos.map((v) => v.paused);
const slide = (ctx, value) => { ctx.seek.value = String(value); fire(ctx.seek, "input"); };

describe("videos played in step: what is drawn", () => {
  it("draws one play button and one seek control, and no control on a video", () => {
    /* Adversarial where: each video keeps its own controls, so one can be moved alone. */
    const ctx = draw();
    assert.equal(ctx.videos.length, 2);
    assert.equal(ctx.videos.filter((v) => v.hasAttribute("controls")).length, 0);
    assert.equal(ctx.play.textContent, "Play");
    assert.equal(ctx.seek.getAttribute("type"), "range");
    assert.ok(ctx.seek.getAttribute("aria-label"));
    assert.equal(ctx.videos[1].muted, true, "only the first video is heard");
    assert.notEqual(ctx.videos[0].muted, true);
  });

  it("leaves a card without data-sync with its own controls and no shared one", () => {
    /* Adversarial where: every video choice loses its controls. */
    const ctx = draw({ sync: false });
    assert.equal(ctx.videos.filter((v) => v.hasAttribute("controls")).length, 2);
    assert.equal(ctx.play, undefined);
    assert.equal(ctx.seek, undefined);
  });

  it("keeps a pick on each video, and pressing play picks nothing", () => {
    /* Adversarial where: the shared control sits inside a tile, or the tiles stop picking. */
    const ctx = draw();
    ctx.play.click();
    assert.deepEqual(ctx.saved, []);
    ctx.tiles[1].click();
    assert.equal(ctx.saved.pop().picked, "after");
    ctx.tiles[0].click();
    assert.equal(ctx.saved.pop().picked, "before");
  });
});

describe("videos played in step: play, pause and seek", () => {
  it("plays and pauses every video from one button, without any timer", () => {
    /* Adversarial where: one video is left running, or a polling timer drives the sync. */
    const real = [global.setInterval, global.setTimeout, global.requestAnimationFrame];
    const refuse = () => { throw new Error("a timer was started"); };
    global.setInterval = global.setTimeout = global.requestAnimationFrame = refuse;
    try {
      const ctx = draw();
      ctx.play.click();
      assert.deepEqual(paused(ctx), [false, false]);
      assert.equal(ctx.play.textContent, "Pause");
      ctx.videos[0].to(2);
      ctx.videos[1].to(2.05);
      ctx.play.click();
      assert.deepEqual(paused(ctx), [true, true]);
      assert.equal(ctx.play.textContent, "Play");
      assert.deepEqual(times(ctx), [2, 2], "paused frames show the same moment");
    } finally {
      [global.setInterval, global.setTimeout, global.requestAnimationFrame] = real;
    }
  });

  it("moves every video to the sought time, held to each one's length, while paused", () => {
    /* Adversarial where: only the first video seeks, or a short one is sent past its end. */
    const ctx = draw({ durations: [10, 4] });
    slide(ctx, 3);
    assert.deepEqual(times(ctx), [3, 3]);
    slide(ctx, 8);
    assert.deepEqual(times(ctx), [8, 4]);
    assert.deepEqual(paused(ctx), [true, true]);
  });

  it("corrects a follower more than 0.1 s from the leader, and no smaller drift", () => {
    /* Adversarial where: every update reseeks (the picture stutters), or drift grows unchecked. */
    const ctx = draw();
    ctx.play.click();
    ctx.videos[0].to(5);
    ctx.videos[1].to(4.92);
    ctx.videos[1].seeks.length = 0;
    fire(ctx.videos[0], "timeupdate");
    assert.deepEqual(ctx.videos[1].seeks, []);
    ctx.videos[1].to(4.8);
    fire(ctx.videos[0], "timeupdate");
    assert.deepEqual(ctx.videos[1].seeks, [5]);
    assert.equal(ctx.seek.value, "5");
  });

  it("takes the time from the longest video alone", () => {
    /* Adversarial where: each video's update drags the others, or a short first video leads and
       the longer one runs on past it. */
    const ctx = draw({ durations: [4, 10] });
    ctx.play.click();
    ctx.videos[0].to(2);
    ctx.videos[1].to(3);
    ctx.videos[1].seeks.length = 0;
    fire(ctx.videos[0], "timeupdate");
    assert.deepEqual(ctx.videos[1].seeks, []);
    fire(ctx.videos[1], "timeupdate");
    assert.deepEqual(times(ctx), [3, 3]);
    assert.equal(ctx.seek.getAttribute("max"), "10");
  });

  it("does not restart a shorter video that has reached its end", () => {
    /* Adversarial where: play() on an ended video starts it over while the other runs on. */
    const ctx = draw({ durations: [10, 4] });
    ctx.play.click();
    ctx.videos[1].to(4);
    ctx.videos[1].paused = true;
    ctx.videos[0].to(6);
    fire(ctx.videos[0], "timeupdate");
    assert.equal(ctx.videos[1].plays, 1);
    ctx.play.click();
    ctx.play.click();
    assert.equal(ctx.videos[1].plays, 1);
    assert.equal(ctx.videos[0].plays, 2);
  });

  it("leaves a video ended a little before the leader at its end", () => {
    /* Adversarial where: two videos of one length finish a few frames apart, and the one already
       ended is told to play, which starts it from the beginning. */
    const ctx = draw();
    ctx.play.click();
    Object.assign(ctx.videos[1], { paused: true, ended: true });
    ctx.videos[1].to(10);
    ctx.videos[0].to(9.92);
    fire(ctx.videos[0], "timeupdate");
    assert.equal(ctx.videos[1].plays, 1);
  });

  it("keeps playing when a start is cut short by a pause, and stops all when one cannot play", async () => {
    /* Adversarial where: an interrupted play() stops the next run, or a video that cannot play
       leaves the others running alone. */
    const rejecting = async (name) => {
      const ctx = draw();
      ctx.videos[1].play = () => Promise.reject(Object.assign(new Error("no"), { name }));
      ctx.play.click();
      await new Promise((done) => setImmediate(done));
      return [ctx.play.textContent, ctx.videos[0].paused];
    };
    assert.deepEqual(await rejecting("AbortError"), ["Pause", false]);
    assert.deepEqual(await rejecting("NotSupportedError"), ["Play", true]);
  });

  it("starts a shorter video again when the shared time goes back before its end", () => {
    /* Adversarial where: after a seek back during play, the finished video stays frozen. */
    const ctx = draw({ durations: [10, 4] });
    ctx.play.click();
    ctx.videos[1].to(4);
    ctx.videos[1].paused = true;
    slide(ctx, 1);
    fire(ctx.videos[0], "timeupdate");
    assert.equal(ctx.videos[1].paused, false);
  });

  it("stops at the longest video's end, and Play then starts all from the beginning", () => {
    /* Adversarial where: the button stays on Pause, or only one video rewinds. */
    const ctx = draw({ durations: [10, 4] });
    ctx.play.click();
    ctx.videos[0].to(10);
    ctx.videos[0].paused = true;
    ctx.videos[0].ended = true;
    fire(ctx.videos[0], "ended");
    assert.equal(ctx.play.textContent, "Play");
    ctx.play.click();
    assert.deepEqual(times(ctx), [0, 0]);
    assert.deepEqual(paused(ctx), [false, false]);
  });

  it("stops the videos it replaces when the widget is drawn again", () => {
    /* Adversarial where: a restored pick builds new videos while the old ones are left playing. */
    const ctx = draw();
    ctx.play.click();
    ctx.widget.restore({ picked: "after" });
    assert.deepEqual(paused(ctx), [true, true]);
    assert.equal(ctx.play.textContent, "Play");
  });

  it("stops the others when the browser pauses the leading video itself", () => {
    /* Adversarial where: a media key pauses one video and the others run on. */
    const ctx = draw();
    ctx.play.click();
    ctx.videos[0].paused = true;
    fire(ctx.videos[0], "pause");
    assert.deepEqual(paused(ctx), [true, true]);
    assert.equal(ctx.play.textContent, "Play");
  });
});

describe("videos played in step: the saved pick", () => {
  it("saves the pick without the bytes of an inline video, and keeps them on the page", () => {
    /* Adversarial where: every save carries each video's data, past the size a review service
       takes, or a redraw after a save loses the video's address. */
    const doc = new kit.FakeDocument();
    const root = doc.createElement("div");
    doc.body.appendChild(root);
    const set = fieldset(doc, true);
    set.setAttribute("data-recommended", "after");
    set.appendChild(doc.createElement("textarea"));
    root.appendChild(set);
    const host = kit.makeHost();
    const layer = notes.mount({
      doc, root, host, now: kit.makeClock(Date.UTC(2026, 0, 5), 1000).now, slide: "s1",
      measure: () => ({ slides: [] }), goTo: () => {}, saved: {}, widgets: builtIns,
    });
    stub(kit.descendants(root).filter((e) => e.localName === "video"), [10, 10]);
    layer.goWithRecommended();
    kit.descendants(root).filter((e) => e.getAttribute("role") === "radio")[0].click();
    const records = host.of("widget").map((m) => m.record);
    assert.deepEqual(records.map((r) => r.picked), ["after", "before"]);
    for (const record of records) {
      assert.deepEqual(record.options.map((o) => o.src), ["data:video/webm;base64", OPTIONS[1].src, undefined]);
    }
    const sources = kit.descendants(root).filter((e) => e.localName === "video").map((v) => v.getAttribute("src"));
    assert.deepEqual(sources, [INLINE, OPTIONS[1].src]);
  });
});
