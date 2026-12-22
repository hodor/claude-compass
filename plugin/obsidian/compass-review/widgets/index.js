// Built-in widgets of the Compass Review layer.
//
// A widget is made by a factory registered with a declared type (see
// createWidgetRegistry in notes.js). Each factory takes a host, { doc, save(record) },
// and returns a widget with draw(parent), state(), save() and restore(record).
// save() returns { type, ...state() }; a widget calls host.save(widget.save())
// after the human changes it.
//
// The module exports { builtIns }, a list of { type, factory }. In a page that loads it
// as a script, the same list is appended to the global CompassWidgets.
//
// A host may hold `element`, markup the page already carries for the widget. A
// widget that can use it binds to it, and its draw(parent) leaves the markup in
// place and returns it.
//
// Types and their saved fields:
//   note     { id, kind, text }              a note with its kind and words
//   mark     { id, kind }                    a Good or Bad mark
//   answer   { id, choice, text }            a question's answer: one word and a text field;
//                                            a choice of "-" means none was chosen
//   choice   { id, options, picked, text }   a pick between pictures, texts or videos, and a text field
//   waiting  { id, choice, text }            a point waiting on you with its status choices
//   verdict  { id, choice, text }            the bar's verdict: approve or changes, and a note
//   done     { id, done }                    the finish control
//
// The answer of a question (not of a marked guess) and the choice between options always offer
// Other, recorded as `other`, which the text field explains.
//
// A choice whose markup holds data-sync="yes" plays its videos in step: they carry no controls of
// their own, and one play, pause and seek control drives them all.

(function (root, factory) {
  const builtIns = factory();
  if (typeof module === "object" && module.exports) module.exports = { builtIns };
  else root.CompassWidgets = (Array.isArray(root.CompassWidgets) ? root.CompassWidgets : []).concat(builtIns);
})(typeof self !== "undefined" ? self : this, function () {
  const copy = (value) => JSON.parse(JSON.stringify(value));

  function make(doc, tag, className, text) {
    const e = doc.createElement(tag);
    if (className) e.setAttribute("class", className);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function field(doc, label, onInput) {
    const ta = make(doc, "textarea", "cw-text");
    ta.setAttribute("aria-label", label);
    ta.addEventListener("input", () => onInput(ta.value));
    return ta;
  }

  function radio(doc, id, onPick) {
    const r = make(doc, "div", "cw-option");
    r.setAttribute("role", "radio");
    r.setAttribute("tabindex", "0");
    r.setAttribute("data-option", id);
    r.setAttribute("aria-checked", "false");
    r.addEventListener("click", () => onPick(id));
    r.addEventListener("keydown", (ev) => {
      if (ev.target === r && (ev.key === "Enter" || ev.key === " ")) {
        ev.preventDefault();
        onPick(id);
      }
    });
    return r;
  }

  const OTHER = "other";
  const OTHER_WORDS = "Other";
  const isOtherChoice = (word) => typeof word === "string" && word.trim().toLowerCase() === OTHER;
  // The answer of a marked guess is named `<card id>.g<number>`.
  const GUESS_ID = /\.g\d+$/;

  // Returns a function that marks the text field as the place where Other is explained, and unmarks it.
  function explainer(area) {
    const usual = area.getAttribute("placeholder");
    return (wanted) => {
      if (wanted) {
        area.setAttribute("aria-required", "true");
        area.setAttribute("placeholder", "Explain what you mean");
        return;
      }
      area.removeAttribute("aria-required");
      if (usual === null) area.removeAttribute("placeholder");
      else area.setAttribute("placeholder", usual);
    };
  }

  function widgetOf(type, blank, view) {
    return function factory(host) {
      const data = copy(blank);
      let shown = null;
      const widget = {
        draw(parent) {
          shown = view(host.doc, data, change, host.element || null);
          shown.sync();
          if (!shown.adopted) parent.appendChild(shown.root);
          return shown.root;
        },
        state() {
          return copy(data);
        },
        save() {
          return Object.assign({ type: type.name }, copy(data));
        },
        restore(record) {
          for (const name of type.fields) {
            if (record && record[name] !== undefined) data[name] = copy(record[name]);
          }
          if (shown) shown.sync();
        },
      };
      function change(patch) {
        Object.assign(data, patch);
        host.save(widget.save());
      }
      return widget;
    };
  }

  const NOTE = { name: "note", fields: ["id", "kind", "text"] };
  const MARK = { name: "mark", fields: ["id", "kind"] };
  const ANSWER = { name: "answer", fields: ["id", "choice", "text"] };
  const CHOICE = { name: "choice", fields: ["id", "options", "picked", "text"] };
  const WAITING = { name: "waiting", fields: ["id", "choice", "text"] };
  const VERDICT = { name: "verdict", fields: ["id", "choice", "text"] };
  const DONE = { name: "done", fields: ["id", "done"] };

  function adoptVerdict(data, change, element) {
    const approve = element.querySelector("[data-action=approve]");
    const changes = element.querySelector("[data-action=changes]");
    const area = element.querySelector("textarea");
    if (!approve || !changes || !area) return null;
    approve.addEventListener("click", () => change({ choice: "approve", text: area.value }));
    changes.addEventListener("click", () => change({ choice: "changes", text: area.value }));
    return { root: element, adopted: true, sync() {} };
  }

  const verdictWords = wordsView(VERDICT, ["approve", "changes"], "Verdict");

  function verdictView(doc, data, change, element) {
    return (element && adoptVerdict(data, change, element)) || verdictWords(doc, data, change, null);
  }

  function adoptNote(data, change, element) {
    const kinds = element.querySelector(".cn-kind-select");
    const area = element.querySelector("textarea");
    if (!kinds || !area) return null;
    kinds.addEventListener("change", () => change({ kind: kinds.value, text: area.value }));
    area.addEventListener("input", () => change({ kind: kinds.value, text: area.value }));
    return { root: element, adopted: true, sync() {} };
  }

  function noteView(doc, data, change, element) {
    const adopted = element && adoptNote(data, change, element);
    if (adopted) return adopted;
    const rootEl = make(doc, "div", "cw-note");
    rootEl.setAttribute("data-widget", NOTE.name);
    const badge = make(doc, "span", "cw-kind");
    const ta = field(doc, "Your note", (text) => change({ text }));
    rootEl.appendChild(badge);
    rootEl.appendChild(ta);
    return {
      root: rootEl,
      sync() {
        badge.textContent = data.kind;
        ta.value = data.text;
      },
    };
  }

  function adoptMark(data, change, element) {
    const buttons = Array.from(element.querySelectorAll("[data-kind]"));
    if (!buttons.length) return null;
    for (const b of buttons) b.addEventListener("click", () => change({ kind: b.getAttribute("data-kind") }));
    return { root: element, adopted: true, sync() {} };
  }

  function markView(doc, data, change, element) {
    const adopted = element && adoptMark(data, change, element);
    if (adopted) return adopted;
    const rootEl = make(doc, "div", "cw-mark");
    rootEl.setAttribute("data-widget", MARK.name);
    rootEl.setAttribute("role", "group");
    rootEl.setAttribute("aria-label", "Mark");
    const buttons = [];
    for (const [kind, label] of [["good", "Good"], ["bad", "Bad"]]) {
      const b = make(doc, "button", "cw-mark-" + kind, label);
      b.setAttribute("type", "button");
      b.setAttribute("data-kind", kind);
      b.addEventListener("click", () => {
        change({ kind });
        paint();
      });
      rootEl.appendChild(b);
      buttons.push(b);
    }
    function paint() {
      for (const b of buttons) b.setAttribute("aria-pressed", b.getAttribute("data-kind") === data.kind ? "true" : "false");
    }
    return { root: rootEl, sync: paint };
  }

  function wordsView(widgetType, words, label) {
    return function (doc, data, change, element) {
      const radios = element ? Array.from(element.querySelectorAll("input")).filter((r) => r.getAttribute("type") === "radio") : [];
      const area = element ? element.querySelector("textarea") : null;
      const offersOther = () => widgetType === ANSWER && !GUESS_ID.test(data.id);
      if (area && radios.length) {
        return adoptWords(data, change, element, offersOther() ? withOtherRadio(doc, radios) : radios, area);
      }
      const rootEl = make(doc, "div", "cw-" + widgetType.name);
      rootEl.setAttribute("data-widget", widgetType.name);
      const group = make(doc, "div", "cw-choices");
      group.setAttribute("role", "radiogroup");
      group.setAttribute("aria-label", label);
      const ta = field(doc, "Your words", (text) => change({ text }));
      rootEl.appendChild(group);
      rootEl.appendChild(ta);
      const explain = explainer(ta);
      function paint() {
        const other = offersOther() && isOtherChoice(data.choice);
        const chosen = other ? OTHER : data.choice;
        for (const r of group.children) r.setAttribute("aria-checked", r.getAttribute("data-option") === chosen ? "true" : "false");
        explain(other);
      }
      return {
        root: rootEl,
        sync() {
          let shownWords = words.slice();
          if (data.choice && data.choice !== "-" && !shownWords.includes(data.choice)) shownWords.push(data.choice);
          if (offersOther()) shownWords = shownWords.filter((word) => !isOtherChoice(word)).concat(OTHER);
          group.replaceChildren();
          for (const word of shownWords) {
            const r = radio(doc, word, (picked) => {
              if (ta.disabled) return;
              change({ choice: picked });
              paint();
              if (offersOther() && picked === OTHER) ta.focus();
            });
            r.textContent = word === OTHER ? OTHER_WORDS : word;
            group.appendChild(r);
          }
          ta.value = data.text;
          paint();
        },
      };
    };
  }

  // The page's radios with Other last: the one the card lists, moved there, else one added.
  function withOtherRadio(doc, radios) {
    const holderOf = (r) => (r.parentNode.localName === "label" ? r.parentNode : r);
    const last = radios[radios.length - 1];
    const beside = holderOf(last);
    let other = radios.find((r) => isOtherChoice(r.value));
    let holder = other ? holderOf(other) : null;
    if (!other) {
      holder = make(doc, "label", (beside !== last && beside.getAttribute("class")) || "choice");
      other = make(doc, "input");
      other.setAttribute("type", "radio");
      if (last.getAttribute("name")) other.setAttribute("name", last.getAttribute("name"));
      other.checked = false;
      holder.appendChild(other);
      holder.appendChild(make(doc, "span", "", OTHER_WORDS));
    }
    other.setAttribute("value", OTHER);
    other.value = OTHER;
    if (holder !== beside) {
      const siblings = Array.from(beside.parentNode.childNodes);
      beside.parentNode.insertBefore(holder, siblings[siblings.indexOf(beside) + 1] || null);
    }
    return radios.filter((r) => r !== other).concat(other);
  }

  function adoptWords(data, change, element, radios, area) {
    const explain = explainer(area);
    const otherRadio = radios.find((r) => r.value === OTHER);
    const otherChosen = () => !!otherRadio && isOtherChoice(data.choice);
    // An arrow key moves through a radio group by picking each radio it passes; the cursor stays on
    // the radios then, so the keys can go on past Other.
    let arrowing = false;
    for (const r of radios) {
      r.addEventListener("keydown", (ev) => { arrowing = String(ev.key).startsWith("Arrow"); });
      r.addEventListener("keyup", () => { arrowing = false; });
      (r.parentNode.localName === "label" ? r.parentNode : r).addEventListener("pointerdown", () => { arrowing = false; });
      r.addEventListener("change", () => {
        change({ choice: r.value });
        explain(otherChosen());
        if (r === otherRadio && !arrowing) area.focus();
      });
    }
    area.addEventListener("input", () => change({ text: area.value }));
    return {
      root: element,
      adopted: true,
      sync() {
        for (const r of radios) r.checked = r === otherRadio ? isOtherChoice(data.choice) : r.value === data.choice;
        area.value = data.text;
        explain(otherChosen());
      },
    };
  }

  function optionBody(doc, option, synced) {
    const label = typeof option.label === "string" ? option.label : "";
    const body = make(doc, "div", "cw-body");
    const media = make(doc, "div", "cw-media");
    if (option.kind === "picture" || option.kind === "video") {
      const medium = make(doc, option.kind === "picture" ? "img" : "video");
      medium.setAttribute("src", String(option.src || ""));
      if (option.kind === "picture") medium.setAttribute("alt", label);
      else {
        if (synced) {
          medium.setAttribute("preload", "auto");
          medium.setAttribute("playsinline", "");
        } else medium.setAttribute("controls", "");
        medium.setAttribute("aria-label", label);
      }
      media.setAttribute("class", "cw-media cw-media-visual");
      media.appendChild(medium);
    } else {
      media.appendChild(make(doc, "span", "cw-words", typeof option.text === "string" ? option.text : label));
    }
    body.appendChild(media);
    if (label && (option.kind !== "text" || option.text)) body.appendChild(make(doc, "div", "cw-label", label));
    return body;
  }


  // The options to draw, with Other last: the card's own option whose id, label or text says so, else
  // one added. `listedAs` is the id the card gives its own.
  function withOtherOption(options) {
    const usable = (Array.isArray(options) ? options : []).filter((option) => option && typeof option.id === "string");
    const listed = usable.find((option) => [option.id, option.label, option.text].some(isOtherChoice));
    const other = listed ? Object.assign({}, listed, { id: OTHER }) : { id: OTHER, kind: "text", text: OTHER_WORDS };
    return { shown: usable.filter((option) => option !== listed).concat(other), listedAs: listed ? listed.id : null };
  }

  // How far in seconds a video may run from the leading one before it is moved back to it.
  const DRIFT = 0.1;
  // How near its end in seconds a video counts as finished.
  const END = 0.05;

  const lengthOf = (video) => (Number.isFinite(video.duration) ? video.duration : 0);
  const heldTo = (video, at) => (lengthOf(video) ? Math.min(at, lengthOf(video)) : at);
  const finished = (video, at) => lengthOf(video) > 0 && at >= lengthOf(video) - END;
  const clock = (seconds) => Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");

  // One play, pause and seek control for the videos given to attach(). The longest video leads:
  // its timeupdate events move the others back to it, so nothing runs while the videos are paused.
  function syncedPlayer(doc) {
    const bar = make(doc, "div", "cw-sync");
    const play = make(doc, "button", "cw-play", "Play");
    play.setAttribute("type", "button");
    const seek = make(doc, "input", "cw-seek");
    seek.setAttribute("type", "range");
    seek.setAttribute("min", "0");
    seek.setAttribute("max", "0");
    seek.setAttribute("step", "any");
    seek.setAttribute("aria-label", "Seek all videos");
    const time = make(doc, "span", "cw-time");
    for (const part of [play, seek, time]) bar.appendChild(part);
    let videos = [];
    let playing = false;

    const leader = () => videos.reduce((best, v) => (lengthOf(v) > lengthOf(best) ? v : best), videos[0]);

    function paint() {
      const lead = leader();
      if (!lead) return;
      const at = lead.currentTime || 0;
      play.textContent = playing ? "Pause" : "Play";
      seek.setAttribute("max", String(lengthOf(lead)));
      seek.value = String(at);
      time.textContent = clock(at) + " / " + clock(lengthOf(lead));
    }

    function moveAll(at, tolerance, but) {
      for (const v of videos) {
        const target = heldTo(v, at);
        if (v !== but && Math.abs(v.currentTime - target) > tolerance) v.currentTime = target;
      }
    }

    function halt() {
      playing = false;
      for (const v of videos) v.pause();
      const lead = leader();
      if (lead) moveAll(lead.currentTime, 0, lead);
      paint();
    }

    // play() on an ended video starts it from the beginning, so an ended one is left alone.
    function start(video, at) {
      if (video.ended || finished(video, at)) return;
      const started = video.play();
      // A pause cuts a pending start short; any other refusal stops every video.
      if (started && started.catch) started.catch((e) => { if (!e || e.name !== "AbortError") halt(); });
    }

    play.addEventListener("click", () => {
      if (playing) return halt();
      const lead = leader();
      if (!lead) return;
      if (finished(lead, lead.currentTime)) moveAll(0, 0);
      else moveAll(lead.currentTime, 0, lead);
      playing = true;
      for (const v of videos) start(v, lead.currentTime);
      paint();
    });

    seek.addEventListener("input", () => {
      moveAll(Number(seek.value), 0);
      paint();
    });

    function follow(video) {
      const lead = leader();
      if (video !== lead) return;
      if (playing) {
        const at = lead.currentTime;
        moveAll(at, DRIFT, lead);
        for (const v of videos) if (v !== lead && v.paused) start(v, at);
      }
      paint();
    }

    return {
      root: bar,
      attach(list) {
        const replaced = videos;
        videos = list;
        for (const video of replaced) video.pause();
        playing = false;
        videos.forEach((video, i) => {
          // One sound track is heard: the first video's.
          if (i > 0) video.muted = true;
          video.addEventListener("loadedmetadata", paint);
          video.addEventListener("timeupdate", () => follow(video));
          video.addEventListener("ended", () => {
            if (playing && video === leader()) halt();
          });
          video.addEventListener("pause", () => {
            if (playing && video.paused && !video.ended && video === leader()) halt();
          });
        });
        paint();
      },
    };
  }

  const CHOICE_CSS = [
    ".cw-options{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:var(--gap,1rem);margin:0 0 .75rem}",
    ".cw-option{position:relative;display:flex;flex-direction:column;box-sizing:border-box;min-width:0;overflow:hidden;cursor:pointer;",
    "border:2px solid var(--border,#46546a);border-radius:10px;background:var(--surface,#1b212a);color:var(--fg,#f1f4f8)}",
    ".cw-option:hover{border-color:var(--muted,#b9c3d0)}",
    ".cw-option:focus-visible{outline:3px solid var(--accent,#82c4ff);outline-offset:2px}",
    ".cw-option.cw-picked,.cw-option[aria-checked=true]{border-color:var(--accent,#82c4ff)}",
    ".cw-body{display:flex;flex:1 1 auto;flex-direction:column;min-width:0}",
    ".cw-media{flex:1 1 auto;display:flex;align-items:stretch;background:var(--bg,#12161c)}",
    ".cw-media-visual{aspect-ratio:16/9;flex:none}",
    ".cw-media img,.cw-media video{display:block;width:100%;height:100%;object-fit:cover}",
    ".cw-words{display:block;padding:2.25rem .85rem .85rem;font-size:var(--fs-small,1.05rem);line-height:1.4}",
    ".cw-label{padding:.5rem .85rem .65rem;font-size:var(--fs-small,1.05rem);color:var(--muted,#b9c3d0)}",
    ".cw-dot{position:absolute;top:.55rem;left:.55rem;z-index:1;width:1.15rem;height:1.15rem;box-sizing:border-box;pointer-events:none;",
    "border:2px solid var(--fg,#f1f4f8);border-radius:50%;background:rgba(18,22,28,.75)}",
    ".cw-option.cw-picked .cw-dot,.cw-option[aria-checked=true] .cw-dot{border-color:var(--accent,#82c4ff);background:var(--accent,#82c4ff);",
    "box-shadow:inset 0 0 0 .2rem var(--bg,#12161c)}",
    ".cw-choice .cw-text,.cw-text{display:block;width:100%;box-sizing:border-box;min-height:4.5rem;padding:.6rem .75rem;resize:vertical;",
    "border:1px solid var(--border,#46546a);border-radius:8px;background:var(--surface,#1b212a);color:var(--fg,#f1f4f8);font:inherit}",
    ".cw-synced{grid-column:1/-1;min-width:0}",
    ".cw-synced .cw-options{grid-template-columns:repeat(var(--cw-videos,2),minmax(0,1fr))}",
    ".cw-synced .cw-option:not([data-media=video]){grid-column:1/-1;order:1}",
    ".cw-synced .cw-media video{object-fit:contain}",
    ".cw-sync{display:flex;align-items:center;gap:.75rem;margin:0 0 .75rem}",
    ".cw-play{min-width:6rem;padding:.4rem .9rem;cursor:pointer;font:inherit;border:1px solid var(--border,#46546a);border-radius:8px;",
    "background:var(--surface-2,#252e3a);color:var(--fg,#f1f4f8)}",
    ".cw-play:hover{border-color:var(--accent,#82c4ff)}",
    ".cw-seek{flex:1 1 auto;min-width:0;accent-color:var(--accent,#82c4ff)}",
    ".cw-time{font-size:var(--fs-small,1.05rem);font-variant-numeric:tabular-nums;color:var(--muted,#b9c3d0)}",
    "@media (max-width:40rem){.cw-synced .cw-options{grid-template-columns:minmax(0,1fr)}}",
  ].join("");
  const styled = new WeakSet();

  function ensureStyle(doc) {
    if (styled.has(doc)) return;
    styled.add(doc);
    const parent = doc.head || doc.body || doc.documentElement;
    if (!parent) return;
    const style = make(doc, "style", "", CHOICE_CSS);
    style.setAttribute("data-widget-style", CHOICE.name);
    parent.appendChild(style);
  }

  function choiceView(doc, data, change, element) {
    ensureStyle(doc);
    const rootEl = element || make(doc, "div", "cw-choice");
    if (element) {
      for (const child of Array.from(element.childNodes)) if (child.localName !== "legend") element.removeChild(child);
    }
    rootEl.setAttribute("data-widget", CHOICE.name);
    const synced = !!element && element.getAttribute("data-sync") === "yes";
    const player = synced ? syncedPlayer(doc) : null;
    if (synced) rootEl.setAttribute("class", ((rootEl.getAttribute("class") || "") + " cw-synced").trim());
    const group = make(doc, "div", "cw-options");
    group.setAttribute("role", "radiogroup");
    group.setAttribute("aria-label", "Options");
    const ta = field(doc, "Your words", (text) => change({ text }));
    ta.setAttribute("placeholder", "Why (optional)");
    if (player) rootEl.appendChild(player.root);
    rootEl.appendChild(group);
    rootEl.appendChild(ta);
    const explain = explainer(ta);
    function paint() {
      const picked = isOtherChoice(data.picked) ? OTHER : data.picked;
      for (const r of group.children) {
        const on = r.getAttribute("data-option") === picked;
        r.setAttribute("aria-checked", on ? "true" : "false");
        r.setAttribute("class", on ? "cw-option cw-picked" : "cw-option");
      }
      explain(picked === OTHER);
    }
    return {
      root: rootEl,
      adopted: !!element,
      sync() {
        group.replaceChildren();
        const { shown, listedAs } = withOtherOption(data.options);
        // A pick stored under the card's own id for Other is Other.
        if (data.picked !== null && data.picked === listedAs) data.picked = OTHER;
        const videos = [];
        for (const option of shown) {
          const r = radio(doc, option.id, (picked) => {
            if (ta.disabled) return;
            if (data.picked !== picked) {
              change({ picked });
              paint();
            }
            if (picked === OTHER) ta.focus();
          });
          r.appendChild(make(doc, "span", "cw-dot"));
          r.lastChild.setAttribute("aria-hidden", "true");
          r.appendChild(optionBody(doc, option, synced));
          if (option.kind === "video") {
            r.setAttribute("data-media", "video");
            videos.push(r.querySelector("video"));
          }
          group.appendChild(r);
        }
        if (player) {
          group.setAttribute("style", "--cw-videos:" + videos.length);
          player.attach(videos);
        }
        ta.value = data.text;
        paint();
      },
    };
  }

  function doneView(doc, data, change, element) {
    if (element) {
      element.addEventListener("click", () => change({ done: true }));
      return { root: element, adopted: true, sync() {} };
    }
    const b = make(doc, "button", "cw-done", "Finish review");
    b.setAttribute("type", "button");
    b.setAttribute("data-widget", DONE.name);
    b.addEventListener("click", () => {
      change({ done: !data.done });
      paint();
    });
    function paint() {
      b.setAttribute("aria-pressed", data.done ? "true" : "false");
    }
    return { root: b, sync: paint };
  }

  return [
    { type: NOTE, factory: widgetOf(NOTE, { id: "", kind: "note", text: "" }, noteView) },
    { type: MARK, factory: widgetOf(MARK, { id: "", kind: "" }, markView) },
    { type: ANSWER, factory: widgetOf(ANSWER, { id: "", choice: "-", text: "" }, wordsView(ANSWER, ["Yes", "No", "Not sure"], "Answer")) },
    { type: CHOICE, factory: widgetOf(CHOICE, { id: "", options: [], picked: null, text: "" }, choiceView) },
    { type: WAITING, factory: widgetOf(WAITING, { id: "", choice: "-", text: "" }, wordsView(WAITING, ["Right", "Wrong", "Not sure"], "Status")) },
    { type: VERDICT, factory: widgetOf(VERDICT, { id: "", choice: "-", text: "" }, verdictView) },
    { type: DONE, factory: widgetOf(DONE, { id: "", done: false }, doneView) },
  ];
});
