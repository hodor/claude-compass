// The Compass character of the review pages, drawn for every state and event of the review state
// list (plugin/obsidian/compass-review/machine.js). The figure is Pixel Buddy: a round blue buddy
// with its eyes and mouth on its head and a Map App disc on its belly whose arrow turns.
//
// This file is written by bench/compass-character/export_character.py: the code around the ART
// statement is bench/compass-character/preview_character.js and the pixels in ART come from the
// looks of bench/compass-character/draw.py (`STATE_LOOKS`). The words of each look are held by
// plugin/obsidian/compass-review/machine.js; the page hands them over through `words`.
//
// A look is a list of steps, each a pose, a heading of the arrow in degrees and a time in
// milliseconds. A state's look plays for a few seconds and rests on its first step. An event's look plays once, holds its last step and then
// gives way to the look of the state it leads to (its `settle`). The figure is an inline SVG on a
// 32 by 32 grid of whole-cell rects with crisp edges, drawn at 64 by 64 pixels. A pose is two
// layers, `under` (body, disc and shadow) and `over` (arms, face and mark), with the arrow between
// them. Each layer keeps one group of pixels for each pose it shows, and an animate on opacity
// shows one group at a time, so every frame is a crisp pixel picture. Only CSS and SMIL move it.
//
// With the reader's reduced-motion setting on, a state holds still on its first step and an event
// shows its held reaction.
//
//   create({ doc, root, look, onChange, words, timer }) -> { el, setState(id), playEvent(id, settle),
//                                                          say(text), dismiss(), dispose() }
//     draws one element of class "cn-character" into `root`. It carries data-look, the id of the
//     look shown, and holds the figure (class "cn-character-art", role "img", named by the look)
//     and the message (class "cn-character-message", role "status", aria-live "polite"). The
//     figure carries a title attribute (and an svg title element) holding the id of the look
//     shown, so hovering it names the state or event. `look` is a state id; any other value
//     starts in the rest state. setState(id) shows a state's look and ignores an id that is not
//     a state. playEvent(id, settle) plays an event's look once and returns true, then settles
//     into the state it leads to, or into the state look `settle` names when it is given; a
//     second event cancels the first settle; an id that is not an event returns false and
//     changes nothing. `words(id)` gives the line to say for a look, or nothing. `timer` is
//     { set(fn, ms), clear(id) }; it defaults to the window's timers. A click, Enter, Space or
//     Escape on the message hides it.
//   place({ view, size, avoid }) -> { x, y, w, h, overlap }
//     the spot of a box `size` inside `view` ({ x, y, w, h }, x and y 0 when absent) that
//     covers the least area of the rects in `avoid`. A spot that only touches a rect is free.
//     `overlap` is the area still shared with `avoid`, 0 when a free spot exists. Among
//     equal spots the one nearest the bottom right corner wins. An entry of `avoid` that is
//     not a rect is ignored.
//   STATES, EVENTS, LOOKS  the ids of the state looks, the event looks and all looks.
//
// Loaded as a script, the module is the global CompassCharacter.

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CompassCharacter = api;
})(typeof self !== "undefined" ? self : this, function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  // ART begin
  // ART end

  const CSS = [
    ".cn-character{position:fixed;right:12px;bottom:12px;width:max-content;max-width:calc(100vw - 24px);display:flex;flex-direction:column;align-items:flex-end;gap:6px;pointer-events:none;font:13px/1.4 var(--font-interface,system-ui,sans-serif)}",
    ".cn-character[data-side=left]{align-items:flex-start}",
    ".cn-character [hidden]{display:none !important}",
    ".cn-character-art{display:block;flex:none;width:64px;height:64px;pointer-events:auto}",
    ".cn-character-message{box-sizing:border-box;max-width:15rem;padding:6px 10px;color:var(--cn-fg,#f1f4f8);background:var(--cn-bg2,#1b212a);border:1px solid var(--cn-line,#46546a);border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.35);cursor:pointer;pointer-events:auto;animation:cn-character-pop .25s ease-out}",
    ".cn-character-message:focus-visible{outline:2px solid var(--cn-accent,#82c4ff);outline-offset:2px}",
    "@keyframes cn-character-pop{from{transform:translateY(4px);opacity:0}to{transform:none;opacity:1}}",
    "@media (prefers-reduced-motion:reduce){.cn-character-message{animation:none}}",
  ].join("\n");

  const LOOKS = Object.freeze(Object.keys(ART.looks));
  const STATES = Object.freeze(LOOKS.filter((id) => ART.looks[id].kind === "state"));
  const EVENTS = Object.freeze(LOOKS.filter((id) => ART.looks[id].kind === "event"));
  const GRID = ART.grid;
  const PALETTE = ART.palette;

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function isFiniteNumber(value) {
    return typeof value === "number" && Number.isFinite(value);
  }

  function isRect(value) {
    return isObject(value) && [value.x, value.y, value.w, value.h].every(isFiniteNumber) && value.w > 0 && value.h > 0;
  }

  function shared(a, b) {
    const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
    const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    return w > 0 && h > 0 ? w * h : 0;
  }

  function place(spec) {
    const given = isObject(spec) ? spec : {};
    const size = isObject(given.size) ? given.size : {};
    const w = isFiniteNumber(size.w) && size.w > 0 ? size.w : 0;
    const h = isFiniteNumber(size.h) && size.h > 0 ? size.h : 0;
    const view = isObject(given.view) ? given.view : {};
    const vx = isFiniteNumber(view.x) ? view.x : 0;
    const vy = isFiniteNumber(view.y) ? view.y : 0;
    const vw = isFiniteNumber(view.w) && view.w > 0 ? view.w : w;
    const vh = isFiniteNumber(view.h) && view.h > 0 ? view.h : h;
    const avoid = (Array.isArray(given.avoid) ? given.avoid : []).filter(isRect);
    const lastX = Math.max(vx, vx + vw - w);
    const lastY = Math.max(vy, vy + vh - h);

    const along = (first, last, edges) => {
      const found = new Set([first, last]);
      for (const edge of edges) if (edge >= first && edge <= last) found.add(edge);
      return Array.from(found);
    };
    const xs = along(vx, lastX, avoid.flatMap((r) => [r.x + r.w, r.x - w]));
    const ys = along(vy, lastY, avoid.flatMap((r) => [r.y + r.h, r.y - h]));

    let best = null;
    for (const x of xs) {
      for (const y of ys) {
        const box = { x, y, w, h };
        const overlap = avoid.reduce((sum, r) => sum + shared(box, r), 0);
        const far = (lastX - x) * (lastX - x) + (lastY - y) * (lastY - y);
        if (!best || overlap < best.overlap || (overlap === best.overlap && far < best.far)) best = { x, y, overlap, far };
      }
    }
    return { x: best.x, y: best.y, w, h, overlap: best.overlap };
  }

  function runsOf(rows) {
    const found = [];
    rows.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const letter = row[x];
        if (letter === ".") {
          x += 1;
          continue;
        }
        let end = x;
        while (end + 1 < row.length && row[end + 1] === letter) end += 1;
        found.push({ letter, x, y, length: end - x + 1 });
        x = end + 1;
      }
    });
    return found;
  }

  const rowsOf = (indexes) => indexes.map((i) => ART.rows[i]);

  // The milliseconds an event's own steps take.
  function eventMs(id) {
    return ART.looks[id].steps.reduce((sum, step) => sum + step[2], 0);
  }

  function create(options) {
    if (!options || !options.doc || !options.root) throw new Error("create needs a doc and a root element");
    const doc = options.doc;
    const win = doc.defaultView || null;
    const clock = options.timer || {
      set: (fn, ms) => (win && win.setTimeout ? win.setTimeout(fn, ms) : setTimeout(fn, ms)),
      clear: (id) => (win && win.clearTimeout ? win.clearTimeout(id) : clearTimeout(id)),
    };
    const el = doc.createElement("div");
    el.className = "cn-character";
    const style = doc.createElement("style");
    style.hidden = true;
    style.textContent = CSS;
    const message = doc.createElement("div");
    message.className = "cn-character-message";
    message.setAttribute("role", "status");
    message.setAttribute("aria-live", "polite");
    message.setAttribute("tabindex", "0");
    message.setAttribute("title", "Click to close");
    message.hidden = true;
    let art = null;
    let look = null;
    let waiting = null;
    let reduced = null;
    let onReducedChange = null;

    function svg(tag, attributes) {
      const node = doc.createElementNS(SVG_NS, tag);
      for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, String(value));
      return node;
    }

    function pixels(parent, rows, at) {
      const [ox, oy] = at || [0, 0];
      const byLetter = new Map();
      for (const run of runsOf(rows)) {
        if (!byLetter.has(run.letter)) byLetter.set(run.letter, svg("g", { fill: PALETTE[run.letter] }));
        byLetter.get(run.letter).appendChild(svg("rect", { x: ox + run.x, y: oy + run.y, width: run.length, height: 1 }));
      }
      for (const group of byLetter.values()) parent.appendChild(group);
    }

    // A state's look moves for about this long after it is entered, then rests on its first
    // step, so a page nobody changes draws nothing.
    const LOOK_PLAY_MS = 6000;

    // The group that shows while `shownAt(step)` is true, with the animate that switches it on
    // and off at the step times; a group shown at every step is plain.
    function timed(group, steps, shownAt, once) {
      const values = steps.map((step) => (shownAt(step) ? 1 : 0));
      if (values.every((v) => v === 1)) return group;
      const total = steps.reduce((sum, step) => sum + step[2], 0);
      let at = 0;
      const times = steps.map((step) => {
        const start = at / total;
        at += step[2];
        return Number(start.toFixed(5));
      });
      group.setAttribute("opacity", String(values[0]));
      const attributes = {
        attributeName: "opacity",
        calcMode: "discrete",
        values: values.join(";"),
        keyTimes: times.join(";"),
        dur: `${total}ms`,
        repeatCount: once ? "1" : String(Math.max(1, Math.ceil(LOOK_PLAY_MS / total))),
      };
      if (once) attributes.fill = "freeze";
      group.appendChild(svg("animate", attributes));
      return group;
    }

    function figure(id) {
      const data = ART.looks[id];
      const once = data.kind === "event";
      const steps = data.steps;
      const picture = svg("svg", {
        class: "cn-character-art",
        viewBox: `0 0 ${GRID} ${GRID}`,
        "shape-rendering": "crispEdges",
        role: "img",
        "aria-label": `Compass character, ${data.name}`,
        focusable: "false",
        title: id,
      });
      const hover = svg("title");
      hover.textContent = id;
      picture.appendChild(hover);
      const body = svg("g", { stroke: "none" });
      const layer = (key) => {
        for (const poseId of new Set(steps.map((step) => step[0]))) {
          const group = svg("g", { "data-pose": poseId });
          pixels(group, rowsOf(ART.poses[poseId][key]));
          body.appendChild(timed(group, steps, (step) => step[0] === poseId, once));
        }
      };
      layer("under");
      const needle = svg("g", { "data-part": "needle", "data-heading": steps[0][1] });
      const seen = new Set();
      for (const [poseId, heading] of steps) {
        const disc = ART.poses[poseId].disc;
        const key = `${heading}@${disc[0]},${disc[1]}`;
        if (seen.has(key)) continue;
        seen.add(key);
        const frame = svg("g", { "data-heading": heading });
        pixels(frame, ART.arrow[String(heading)], disc);
        needle.appendChild(timed(frame, steps, (step) => `${step[1]}@${ART.poses[step[0]].disc.join(",")}` === key, once));
      }
      body.appendChild(needle);
      layer("over");
      picture.appendChild(body);
      return { picture, total: eventMs(id) };
    }

    function holdStill(total, once) {
      if (!art || typeof art.pauseAnimations !== "function") return;
      if (reduced && reduced.matches) {
        if (typeof art.setCurrentTime === "function") art.setCurrentTime(once ? total / 1000 : 0);
        art.pauseAnimations();
      } else if (doc.hidden) art.pauseAnimations();
      else if (typeof art.unpauseAnimations === "function") art.unpauseAnimations();
    }

    // Holds or releases the running picture as the reader's motion setting or the tab's
    // visibility changes.
    function holdAgain() {
      const data = look ? ART.looks[look] : null;
      holdStill(data ? eventMs(look) : 0, !!data && data.kind === "event");
    }

    function draw(id) {
      const previous = art;
      look = id;
      const made = figure(id);
      art = made.picture;
      el.setAttribute("data-look", id);
      if (previous) {
        el.insertBefore(art, previous);
        el.removeChild(previous);
      } else {
        el.appendChild(art);
      }
      holdStill(made.total, ART.looks[id].kind === "event");
    }

    function changed() {
      if (typeof options.onChange === "function") options.onChange();
    }

    function dismiss() {
      if (message.hidden) return;
      message.hidden = true;
      changed();
    }

    function say(text) {
      message.textContent = String(text);
      message.hidden = false;
      changed();
    }

    function sayLook(id) {
      const line = typeof options.words === "function" ? options.words(id) : null;
      if (line) say(line);
    }

    function cancel() {
      if (waiting !== null) clock.clear(waiting);
      waiting = null;
    }

    function setState(id) {
      if (!STATES.includes(id)) return;
      cancel();
      if (id === look) return;
      draw(id);
      sayLook(id);
    }

    function playEvent(id, settleInto) {
      if (!EVENTS.includes(id)) return false;
      cancel();
      draw(id);
      sayLook(id);
      const settle = STATES.includes(settleInto) ? settleInto : ART.looks[id].settle;
      waiting = clock.set(() => {
        waiting = null;
        draw(settle);
      }, eventMs(id) + 100);
      return true;
    }

    message.addEventListener("click", dismiss);
    message.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " " || event.key === "Escape") {
        if (typeof event.preventDefault === "function") event.preventDefault();
        dismiss();
      }
    });

    el.appendChild(style);
    el.appendChild(message);
    if (win && typeof win.matchMedia === "function") {
      reduced = win.matchMedia("(prefers-reduced-motion: reduce)");
      onReducedChange = holdAgain;
      if (typeof reduced.addEventListener === "function") reduced.addEventListener("change", onReducedChange);
    }
    if (typeof doc.addEventListener === "function") doc.addEventListener("visibilitychange", holdAgain);
    draw(STATES.includes(options.look) ? options.look : ART.rest);
    options.root.appendChild(el);
    sayLook(look);

    function dispose() {
      cancel();
      if (typeof doc.removeEventListener === "function") doc.removeEventListener("visibilitychange", holdAgain);
      if (reduced && onReducedChange && typeof reduced.removeEventListener === "function") reduced.removeEventListener("change", onReducedChange);
      el.remove();
    }

    return { el, setState, playEvent, say, dismiss, dispose };
  }

  return { create, place, STATES, EVENTS, LOOKS };
});
