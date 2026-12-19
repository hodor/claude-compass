// The Compass character of the review pages: a small pixel-art compass that shows
// whether Compass is working, is done, or is waiting on the reader, and says short
// messages beside it.
//
// The figure is an inline SVG on a 16 by 16 grid of whole-cell rects with crisp edges: a
// blue case with a dark dial, a red north mark, a needle and a face. Colours are the
// character's own and do not follow the page. Only CSS and SMIL move it, and the SVG is made of
// rects and groups alone.
//
// Looks:
//   working  the needle turns through a full circle in four quarter turns
//   done     the needle points north, the face smiles and a sparkle twinkles
//   waiting  the needle swings north, east, north, west, the brows lift and an exclamation mark blinks
//
// With the reader's reduced-motion setting on, the SMIL timeline of the figure is paused
// and the CSS animations are off, so the figure holds still.
//
//   create({ doc, root, look, onChange }) -> { el, setLook(look), say(text), dismiss(), dispose() }
//     draws one element of class "cn-character" into `root`. It carries data-look and holds
//     the figure (class "cn-character-art", role "img", named by look) and the message
//     (class "cn-character-message", role "status", aria-live "polite"). The message is
//     hidden until say(text) fills it, and a click, Enter, Space or Escape on it hides it
//     again; the figure stays. `onChange()` is called after the message shows or hides, since the
//     figure's box changes with it. The needle is the element with data-part="needle"; its
//     data-heading is its heading in degrees clockwise from north when the animation starts.
//   place({ view, size, avoid }) -> { x, y, w, h, overlap }
//     the spot of a box `size` inside `view` ({ x, y, w, h }, x and y 0 when absent) that
//     covers the least area of the rects in `avoid`. A spot that only touches a rect is free.
//     `overlap` is the area still shared with `avoid`, 0 when a free spot exists. Among
//     equal spots the one nearest the bottom right corner wins. An entry of `avoid` that is
//     not a rect is ignored.
//
// Loaded as a script, the module is the global CompassCharacter.

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CompassCharacter = api;
})(typeof self !== "undefined" ? self : this, function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const GRID = 16;
  const HUB = 8;
  const LOOKS = Object.freeze(["working", "done", "waiting"]);
  const NAMES = {
    working: "Compass character, working",
    done: "Compass character, done",
    waiting: "Compass character, waiting on you",
  };
  const PALETTE = {
    o: "#0b1118", // outline
    b: "#82c4ff", // case
    B: "#4a86c4", // case shade
    d: "#252e3a", // dial
    r: "#ff8078", // north mark
    w: "#f1f4f8", // face and hub
    n: "#ff5a52", // needle tip
    y: "#ffd166", // sparkle and exclamation mark
  };

  // The case, the dial, the north mark and three ticks, drawn under the needle.
  const UNDER = [
    "......oooo......",
    "....oobbbboo....",
    "...obbbrrbbbo...",
    "..obbddddddbbo..",
    ".obbddddddddbbo.",
    ".obddddddddddBo.",
    "obbddddddddddBBo",
    "oboddddddddddoBo",
    "oboddddddddddoBo",
    "obbddddddddddBBo",
    ".obddddddddddBo.",
    ".obbddddddddBBo.",
    "..obbddddddBBo..",
    "...obBBooBBBo...",
    "....ooBBBBoo....",
    "......oooo......",
  ];
  // The needle pointing north: a red tip and a blue tail, turned about the hub.
  const NEEDLE = [
    "................",
    "................",
    "................",
    ".......nn.......",
    ".......nn.......",
    ".......nn.......",
    ".......nn.......",
    ".......nn.......",
    ".......nn.......",
    ".......bb.......",
    ".......bb.......",
    "................",
    "................",
    "................",
    "................",
    "................",
  ];
  // The face and the hub of each look, drawn over the needle.
  const FACE = {
    working: [
      "................",
      "................",
      "................",
      "................",
      "................",
      "....ww....ww....",
      "....ww....ww....",
      ".......ww.......",
      ".......ww.......",
      "................",
      "................",
      ".......ww.......",
      "................",
      "................",
      "................",
      "................",
    ],
    done: [
      "................",
      "................",
      "................",
      "................",
      "................",
      ".....w....w.....",
      "....w.w..w.w....",
      ".......ww.......",
      ".......ww.......",
      "................",
      ".....w....w.....",
      "......w..w......",
      ".......ww.......",
      "................",
      "................",
      "................",
    ],
    waiting: [
      "................",
      "................",
      "................",
      "................",
      "....ww....ww....",
      "................",
      "....ww....ww....",
      "....ww.ww.ww....",
      ".......ww.......",
      "................",
      "................",
      ".......ww.......",
      ".......ww.......",
      "................",
      "................",
      "................",
    ],
  };
  // The corner mark of a look: a sparkle when done, an exclamation mark when waiting.
  const MARK = {
    done: [
      "................",
      ".y..............",
      "yyy.............",
      ".y..............",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
    ],
    waiting: [
      "..............yy",
      "..............yy",
      "..............yy",
      "................",
      "..............yy",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
      "................",
    ],
  };
  // How each look moves its needle and its mark. `rest` is the heading the needle starts at.
  const SPIN_STEPS = 4;
  const WOBBLE = [0, 90, 0, -90];
  const MOTION = {
    working: { rest: 90, seconds: 1.2 },
    done: { rest: 0 },
    waiting: { rest: 0, seconds: 1.6 },
  };
  const MARK_BLINK = { done: { values: "1;1;1;0", seconds: 1.6 }, waiting: { values: "1;0", seconds: 0.8 } };

  const CSS = [
    ".cn-character{position:fixed;right:12px;bottom:12px;width:max-content;max-width:calc(100vw - 24px);display:flex;flex-direction:column;align-items:flex-end;gap:6px;pointer-events:none;font:13px/1.4 var(--font-interface,system-ui,sans-serif)}",
    ".cn-character[data-side=left]{align-items:flex-start}",
    ".cn-character [hidden]{display:none !important}",
    ".cn-character-art{display:block;flex:none;width:64px;height:64px}",
    ".cn-character-message{box-sizing:border-box;max-width:15rem;padding:6px 10px;color:var(--cn-fg,#f1f4f8);background:var(--cn-bg2,#1b212a);border:1px solid var(--cn-line,#46546a);border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.35);cursor:pointer;pointer-events:auto;animation:cn-character-pop .25s ease-out}",
    ".cn-character-message:focus-visible{outline:2px solid var(--cn-accent,#82c4ff);outline-offset:2px}",
    "@keyframes cn-character-pop{from{transform:translateY(4px);opacity:0}to{transform:none;opacity:1}}",
    "@media (prefers-reduced-motion:reduce){.cn-character-message{animation:none}}",
  ].join("\n");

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

    // A spot that is free can always slide until it touches the view or a rect, so these
    // coordinates hold every spot worth testing.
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

  // The horizontal runs of each letter in `rows`, as { letter, x, y, length }.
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

  function create(options) {
    if (!options || !options.doc || !options.root) throw new Error("create needs a doc and a root element");
    const doc = options.doc;
    const win = doc.defaultView || null;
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
    let reduced = null;
    let onReducedChange = null;

    function svg(tag, attributes) {
      const node = doc.createElementNS(SVG_NS, tag);
      for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, String(value));
      return node;
    }

    // One group of rects for each letter of `rows`, filled with the letter's colour.
    function pixels(parent, rows) {
      const byLetter = new Map();
      for (const run of runsOf(rows)) {
        if (!byLetter.has(run.letter)) byLetter.set(run.letter, svg("g", { fill: PALETTE[run.letter] }));
        byLetter.get(run.letter).appendChild(svg("rect", { x: run.x, y: run.y, width: run.length, height: 1 }));
      }
      for (const group of byLetter.values()) parent.appendChild(group);
    }

    function needleOf(name) {
      const motion = MOTION[name];
      const needle = svg("g", { "data-part": "needle", "data-heading": motion.rest });
      pixels(needle, NEEDLE);
      if (name === "done") return needle;
      needle.setAttribute("transform", `rotate(${motion.rest} ${HUB} ${HUB})`);
      let headings;
      if (name === "working") headings = Array.from({ length: SPIN_STEPS + 1 }, (_, i) => motion.rest + (360 * i) / SPIN_STEPS);
      else headings = WOBBLE.concat(WOBBLE[0]);
      const last = headings.length - 1;
      needle.appendChild(svg("animateTransform", {
        attributeName: "transform",
        type: "rotate",
        calcMode: "discrete",
        values: headings.map((h) => `${h} ${HUB} ${HUB}`).join(";"),
        keyTimes: headings.map((_, i) => String(Math.round((i / last) * 1e5) / 1e5)).join(";"),
        dur: `${motion.seconds}s`,
        repeatCount: "indefinite",
      }));
      return needle;
    }

    function markOf(name) {
      if (!MARK[name]) return null;
      const mark = svg("g", { "data-part": "mark" });
      pixels(mark, MARK[name]);
      const blink = MARK_BLINK[name];
      mark.appendChild(svg("animate", {
        attributeName: "opacity",
        calcMode: "discrete",
        values: blink.values,
        dur: `${blink.seconds}s`,
        repeatCount: "indefinite",
      }));
      return mark;
    }

    function figure(name) {
      const picture = svg("svg", {
        class: "cn-character-art",
        viewBox: `0 0 ${GRID} ${GRID}`,
        "shape-rendering": "crispEdges",
        role: "img",
        "aria-label": NAMES[name],
        focusable: "false",
      });
      const body = svg("g", { stroke: "none" });
      pixels(body, UNDER);
      body.appendChild(needleOf(name));
      pixels(body, FACE[name]);
      const mark = markOf(name);
      if (mark) body.appendChild(mark);
      picture.appendChild(body);
      return picture;
    }

    // Pauses the figure's animation timeline while the reader asks for reduced motion.
    function holdStill() {
      if (!art || typeof art.pauseAnimations !== "function") return;
      if (reduced && reduced.matches) art.pauseAnimations();
      else if (typeof art.unpauseAnimations === "function") art.unpauseAnimations();
    }

    function setLook(next) {
      if (!LOOKS.includes(next) || next === look) return;
      const previous = art;
      look = next;
      art = figure(next);
      el.setAttribute("data-look", next);
      if (previous) {
        el.insertBefore(art, previous);
        el.removeChild(previous);
      } else {
        el.appendChild(art);
      }
      holdStill();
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

    message.addEventListener("click", dismiss);
    message.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " " || event.key === "Escape") {
        if (typeof event.preventDefault === "function") event.preventDefault();
        dismiss();
      }
    });

    el.appendChild(style);
    el.appendChild(message);
    setLook(LOOKS.includes(options.look) ? options.look : "waiting");
    options.root.appendChild(el);
    if (win && typeof win.matchMedia === "function") {
      reduced = win.matchMedia("(prefers-reduced-motion: reduce)");
      onReducedChange = () => holdStill();
      if (typeof reduced.addEventListener === "function") reduced.addEventListener("change", onReducedChange);
      holdStill();
    }

    function dispose() {
      if (reduced && onReducedChange && typeof reduced.removeEventListener === "function") reduced.removeEventListener("change", onReducedChange);
      el.remove();
    }

    return { el, setLook, say, dismiss, dispose };
  }

  return { create, place, LOOKS };
});
