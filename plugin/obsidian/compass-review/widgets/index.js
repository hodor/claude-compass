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
  const isOther = (word) => typeof word === "string" && word.trim().toLowerCase() === OTHER;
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
        const other = offersOther() && isOther(data.choice);
        const chosen = other ? OTHER : data.choice;
        for (const r of group.children) r.setAttribute("aria-checked", r.getAttribute("data-option") === chosen ? "true" : "false");
        explain(other);
      }
      return {
        root: rootEl,
        sync() {
          let shownWords = words.slice();
          if (data.choice && data.choice !== "-" && !shownWords.includes(data.choice)) shownWords.push(data.choice);
          if (offersOther()) shownWords = shownWords.filter((word) => !isOther(word)).concat(OTHER);
          group.replaceChildren();
          for (const word of shownWords) {
            const r = radio(doc, word, (picked) => {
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

  // The page's radios with Other among them: the one the card lists, else one added after the last.
  function withOtherRadio(doc, radios) {
    const listed = radios.find((r) => isOther(r.value));
    if (listed) {
      listed.setAttribute("value", OTHER);
      listed.value = OTHER;
      return radios;
    }
    const last = radios[radios.length - 1];
    const beside = last.parentNode.localName === "label" ? last.parentNode : last;
    const label = make(doc, "label", (beside !== last && beside.getAttribute("class")) || "choice");
    const input = make(doc, "input");
    input.setAttribute("type", "radio");
    if (last.getAttribute("name")) input.setAttribute("name", last.getAttribute("name"));
    input.setAttribute("value", OTHER);
    input.value = OTHER;
    input.checked = false;
    label.appendChild(input);
    label.appendChild(make(doc, "span", "", OTHER_WORDS));
    const siblings = Array.from(beside.parentNode.childNodes);
    beside.parentNode.insertBefore(label, siblings[siblings.indexOf(beside) + 1] || null);
    return radios.concat(input);
  }

  function adoptWords(data, change, element, radios, area) {
    const explain = explainer(area);
    const otherRadio = radios.find((r) => r.value === OTHER);
    const otherChosen = () => !!otherRadio && isOther(data.choice);
    // An arrow key moves through a radio group by picking each radio it passes; the cursor stays on
    // the radios then, so the keys can go on past Other.
    let arrowing = false;
    for (const r of radios) {
      r.addEventListener("keydown", (ev) => { arrowing = String(ev.key).startsWith("Arrow"); });
      r.addEventListener("keyup", () => { arrowing = false; });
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
        for (const r of radios) r.checked = r === otherRadio ? isOther(data.choice) : r.value === data.choice;
        area.value = data.text;
        explain(otherChosen());
      },
    };
  }

  function optionBody(doc, option) {
    const label = typeof option.label === "string" ? option.label : "";
    const body = make(doc, "div", "cw-body");
    const media = make(doc, "div", "cw-media");
    if (option.kind === "picture" || option.kind === "video") {
      const medium = make(doc, option.kind === "picture" ? "img" : "video");
      medium.setAttribute("src", String(option.src || ""));
      if (option.kind === "picture") medium.setAttribute("alt", label);
      else {
        medium.setAttribute("controls", "");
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


  // The options to draw, the card's own with Other among them: the one whose id, label or text says
  // so, else one added at the end.
  function withOtherOption(options) {
    let found = false;
    const shown = (Array.isArray(options) ? options : [])
      .filter((option) => option && typeof option.id === "string")
      .map((option) => {
        if (found || ![option.id, option.label, option.text].some(isOther)) return option;
        found = true;
        return Object.assign({}, option, { id: OTHER });
      });
    return found ? shown : shown.concat({ id: OTHER, kind: "text", text: OTHER_WORDS });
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
    const group = make(doc, "div", "cw-options");
    group.setAttribute("role", "radiogroup");
    group.setAttribute("aria-label", "Options");
    const ta = field(doc, "Your words", (text) => change({ text }));
    ta.setAttribute("placeholder", "Why (optional)");
    rootEl.appendChild(group);
    rootEl.appendChild(ta);
    const explain = explainer(ta);
    function paint() {
      const picked = isOther(data.picked) ? OTHER : data.picked;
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
        for (const option of withOtherOption(data.options)) {
          const r = radio(doc, option.id, (picked) => {
            if (data.picked !== picked) {
              change({ picked });
              paint();
            }
            if (picked === OTHER) ta.focus();
          });
          r.appendChild(make(doc, "span", "cw-dot"));
          r.lastChild.setAttribute("aria-hidden", "true");
          r.appendChild(optionBody(doc, option));
          group.appendChild(r);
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
