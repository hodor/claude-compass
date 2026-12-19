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
// place and returns it, instead of building new elements.
//
// Types and their saved fields:
//   note     { id, kind, text }              a note with its kind and words
//   mark     { id, kind }                    a Good or Bad mark
//   answer   { id, choice, text }            a question's answer: one word and a text field;
//                                            a choice of "-" means none was chosen
//   choice   { id, options, picked, text }   a pick between pictures, texts or videos, and a text field
//   waiting  { id, choice, text }            a point waiting on you with its status choices
//   verdict  { id, choice, text }            the bar's verdict: approve or changes, and a note
//   done     { id, done }                    the Done control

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

  // A radio element: a div that takes a click, Enter or Space.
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

  // The factory for one type. `blank` holds each declared field's value before
  // anything is restored; `view(doc, data, change, element)` draws the widget and
  // returns { root, sync, adopted }: `change(patch)` merges a change and saves it,
  // `sync()` shows `data` again after a restore, `adopted` is true when the view
  // bound to the host's `element` and drew nothing new.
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

  // The two answer buttons and the note field of a document's panel on the review bar.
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

  // The kind select and the message field of a note's thread on the page.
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

  // The buttons a page already holds, each marked with the kind it stands for.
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

  // One word chosen from a short list, and a text field. The list is the
  // type's own words; a saved word outside it is listed too, so it shows.
  function wordsView(widgetType, words, label) {
    return function (doc, data, change, element) {
      const radios = element ? Array.from(element.querySelectorAll("input")).filter((r) => r.getAttribute("type") === "radio") : [];
      const area = element ? element.querySelector("textarea") : null;
      if (area && radios.length) return adoptWords(data, change, element, radios, area);
      const rootEl = make(doc, "div", "cw-" + widgetType.name);
      rootEl.setAttribute("data-widget", widgetType.name);
      const group = make(doc, "div", "cw-choices");
      group.setAttribute("role", "radiogroup");
      group.setAttribute("aria-label", label);
      const ta = field(doc, "Your words", (text) => change({ text }));
      rootEl.appendChild(group);
      rootEl.appendChild(ta);
      function paint() {
        for (const r of group.children) r.setAttribute("aria-checked", r.getAttribute("data-option") === data.choice ? "true" : "false");
      }
      return {
        root: rootEl,
        sync() {
          const shownWords = words.slice();
          if (data.choice && data.choice !== "-" && !shownWords.includes(data.choice)) shownWords.push(data.choice);
          group.replaceChildren();
          for (const word of shownWords) {
            const r = radio(doc, word, (picked) => {
              change({ choice: picked });
              paint();
            });
            r.textContent = word;
            group.appendChild(r);
          }
          ta.value = data.text;
          paint();
        },
      };
    };
  }

  // The answer markup a page carries: radio inputs and one textarea.
  function adoptWords(data, change, element, radios, area) {
    for (const r of radios) r.addEventListener("change", () => change({ choice: r.value }));
    area.addEventListener("input", () => change({ text: area.value }));
    return {
      root: element,
      adopted: true,
      sync() {
        for (const r of radios) r.checked = r.value === data.choice;
        area.value = data.text;
      },
    };
  }

  function optionBody(doc, option) {
    const label = typeof option.label === "string" ? option.label : "";
    if (option.kind === "picture" || option.kind === "video") {
      const medium = make(doc, option.kind === "picture" ? "img" : "video");
      medium.setAttribute("src", String(option.src || ""));
      if (option.kind === "picture") medium.setAttribute("alt", label);
      else {
        medium.setAttribute("controls", "");
        medium.setAttribute("aria-label", label);
      }
      const frame = make(doc, "div", "cw-medium");
      frame.appendChild(medium);
      if (label) frame.appendChild(make(doc, "span", "cw-caption", label));
      return frame;
    }
    return make(doc, "span", "cw-words", typeof option.text === "string" ? option.text : label);
  }

  function choiceView(doc, data, change, element) {
    const rootEl = element || make(doc, "div", "cw-choice");
    if (element) {
      for (const child of Array.from(element.childNodes)) if (child.localName !== "legend") element.removeChild(child);
    }
    rootEl.setAttribute("data-widget", CHOICE.name);
    const group = make(doc, "div", "cw-options");
    group.setAttribute("role", "radiogroup");
    group.setAttribute("aria-label", "Options");
    const ta = field(doc, "Your words", (text) => change({ text }));
    rootEl.appendChild(group);
    rootEl.appendChild(ta);
    function paint() {
      for (const r of group.children) r.setAttribute("aria-checked", r.getAttribute("data-option") === data.picked ? "true" : "false");
    }
    return {
      root: rootEl,
      adopted: !!element,
      sync() {
        group.replaceChildren();
        for (const option of Array.isArray(data.options) ? data.options : []) {
          if (!option || typeof option.id !== "string") continue;
          const r = radio(doc, option.id, (picked) => {
            change({ picked });
            paint();
          });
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
    const b = make(doc, "button", "cw-done", "Done");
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
