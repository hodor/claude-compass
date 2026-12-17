// Draws the review cards from the state the extension posts and sends the
// human's actions back. The page holds no review state of its own: the extension
// posts the whole state when the page announces itself and after every change.
// The cards are built once per structure (reviews, files, titles) and filled in
// place afterwards, so a note being typed keeps its focus and caret.
(function () {
  "use strict";

  const vscode = acquireVsCodeApi();
  const root = document.getElementById("root");
  let cards = [];
  let signature = null;
  const built = new Map();

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  const SVG_NS = "http://www.w3.org/2000/svg";

  const SHAPE_TAGS = new Set(["path", "circle", "ellipse", "line", "polyline", "polygon", "rect"]);
  const GEOMETRY_ATTRS = new Set(["d", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "points", "width", "height"]);
  const STROKE_ATTRS = new Set(["stroke-width", "stroke-linecap", "stroke-linejoin"]);
  const ROOT_ATTRS = new Set(["xmlns", "viewBox"]);
  const PAINT_WORDS = new Set(["currentColor", "none"]);

  function attributeAllowed(tag, name, value) {
    if (name === "fill" || name === "stroke") return PAINT_WORDS.has(value);
    if (STROKE_ATTRS.has(name)) return true;
    return tag === "svg" ? ROOT_ATTRS.has(name) : GEOMETRY_ATTRS.has(name);
  }

  // Builds the icon `name` from the markup in media/icons.js with createElementNS,
  // one element per tag, so no markup is ever parsed into the page. Only the svg
  // root and the shape elements an icon template uses are built, each with the
  // geometry and stroke attributes the template uses and paint limited to
  // currentColor or none; any other element is dropped with everything inside it.
  // Returns null when the icon is not defined or is not a string.
  function icon(name, size) {
    const table = globalThis.COMPASS_ICONS;
    const markup = table && typeof table === "object" ? table[name] : null;
    if (typeof markup !== "string" || !markup) return null;
    let svg = null;
    const stack = [];
    for (const tag of markup.matchAll(/<(\/?)([a-zA-Z][\w-]*)([^>]*?)(\/?)>/g)) {
      if (tag[1]) {
        stack.pop();
        continue;
      }
      const parent = stack.length ? stack[stack.length - 1] : null;
      const wanted = svg === null && stack.length === 0 ? tag[2] === "svg" : parent !== null && SHAPE_TAGS.has(tag[2]);
      let node = null;
      if (wanted) {
        node = document.createElementNS(SVG_NS, tag[2]);
        for (const attr of tag[3].matchAll(/([\w:-]+)="([^"]*)"/g)) {
          if (attributeAllowed(tag[2], attr[1], attr[2])) node.setAttribute(attr[1], attr[2]);
        }
        if (parent) parent.append(node);
        else svg = node;
      }
      if (!tag[4]) stack.push(node);
    }
    if (!svg) return null;
    svg.setAttribute("width", String(size));
    svg.setAttribute("height", String(size));
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    return svg;
  }

  // Fills `target` with the icon `name` beside `word`; the word alone when the icon is missing.
  function iconWord(target, name, word) {
    target.textContent = "";
    const unit = el("span", "icon-word");
    const drawn = icon(name, 14);
    if (drawn) unit.append(drawn, " ");
    unit.append(word);
    target.append(unit);
  }

  function button(label, cls, onClick) {
    const b = el("button", cls, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  function buildCard(card) {
    const send = (msg) => vscode.postMessage(Object.assign({ id: card.id }, msg));
    const parts = { id: card.id, rows: [], outsideBlock: null, outsideNote: null };
    const node = el("div", "card");
    node.tabIndex = 0;
    node.dataset.id = card.id;
    parts.card = node;
    node.append(el("div", "question", card.question));

    if (card.project || card.session) {
      const who = el("div", "who");
      if (card.project) who.append(el("span", "label", "Project"), el("strong", "", card.project));
      if (card.session) who.append(el("span", "label", "Session"), el("code", "", card.session));
      node.append(who);
    }

    node.addEventListener("keydown", (event) => {
      const tag = String((event.target && event.target.tagName) || "").toLowerCase();
      if (tag === "textarea" || tag === "input") return;
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.key === "ArrowRight") {
        event.preventDefault();
        send({ type: "next" });
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        send({ type: "prev" });
      }
    });

    const nav = el("div", "nav");
    parts.pos = el("span", "pos");
    parts.prev = button("Previous", "", () => send({ type: "prev" }));
    parts.next = button("Next", "primary", () => send({ type: "next" }));
    parts.nextUnread = button("Next unread", "", () => send({ type: "nextUnread" }));
    nav.append(parts.pos, parts.prev, parts.next, parts.nextUnread);
    node.append(nav);

    const several = card.files.length > 1;
    const rows = el("div", "rows");
    card.files.forEach((f, i) => {
      const row = el("div", "row");
      const mark = el("span", "mark");
      const body = el("div", "row-body");
      const link = el("a", "file", f.title);
      link.href = "#";
      body.append(link);
      if (f.why) body.append(el("div", "fine", f.why));
      const count = el("span", "fine row-count");
      const open = () => send({ type: "step", index: i });
      link.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        open();
      });
      row.addEventListener("click", open);
      const sentMark = el("span", "fine row-sent");
      row.append(mark, " ", body, " ", count, " ", sentMark);
      let choice = null;
      let rowNote = null;
      if (several) {
        const sendVerdict = (verdict) => (event) => {
          if (event && event.stopPropagation) event.stopPropagation();
          send({ type: "sendFile", index: i, verdict });
        };
        rowNote = el("textarea", "row-note");
        rowNote.rows = 2;
        rowNote.placeholder = "Note on this file (optional)";
        rowNote.addEventListener("click", (event) => event.stopPropagation());
        rowNote.addEventListener("input", () => send({ type: "note", index: i, text: rowNote.value }));
        choice = {
          node: el("div", "row-choice"),
          approved: button("Approve", "row-approved", sendVerdict("approved")),
          changes: button("Needs changes", "row-changes", sendVerdict("changes")),
        };
        choice.node.append(choice.approved, " ", choice.changes);
        row.append(" ", rowNote, " ", choice.node);
      }
      rows.append(row);
      parts.rows.push({ row, mark, count, sentMark, choice, rowNote });
    });
    node.append(rows);

    if (!several) {
      parts.noteLabel = el("div", "label note-label");
      parts.note = el("textarea");
      parts.note.rows = 3;
      parts.note.placeholder = "Note on this file (optional)";
      parts.note.addEventListener("input", () => {
        const index = Number(parts.note.dataset.index);
        send({ type: "note", index, text: parts.note.value });
      });
      node.append(parts.noteLabel, parts.note);
    }

    parts.feedbackBlock = el("div", "feedback-block");
    parts.feedback = el("ul", "feedback");
    parts.feedbackBlock.append(el("div", "label", "Feedback so far"), parts.feedback);
    node.append(parts.feedbackBlock);

    const foot = el("div", "foot");
    parts.summary = el("div", "fine");
    const actions = el("div", "actions");
    if (several) {
      parts.approveAll = button("Approve all", "", () => send({ type: "approveAll" }));
      actions.append(parts.approveAll);
    } else {
      parts.approve = button("Approve", "primary", () => send({ type: "send", verdict: "approved" }));
      parts.changes = button("Needs changes", "", () => send({ type: "send", verdict: "changes" }));
      actions.append(parts.approve, parts.changes);
    }
    foot.append(parts.summary, actions);
    foot.append(el("div", "fine", "Project is the folder holding the vault. Session is the first six characters of the Claude Code session id."));
    if (several) {
      foot.append(el("div", "fine", "Approve or Needs changes on a file sends that file at once; the others stay open."));
      foot.append(el("div", "fine", "Left and right arrow keys move between files when this card has focus."));
    }
    node.append(foot);
    return parts;
  }

  // The "On this file" note for a markdown file outside the review, present
  // while that file is the active editor.
  function fillOutside(card, parts) {
    if (!card.outside) {
      if (parts.outsideBlock) parts.outsideBlock.remove();
      parts.outsideBlock = null;
      parts.outsideNote = null;
      return;
    }
    if (!parts.outsideBlock) {
      const block = el("div", "this-file");
      parts.outsideLabel = el("div", "label");
      parts.outsideNote = el("textarea");
      parts.outsideNote.rows = 2;
      parts.outsideNote.placeholder = "Note on this file for Claude";
      parts.outsideNote.addEventListener("input", () =>
        vscode.postMessage({ type: "outsideNote", id: card.id, path: parts.outsideNote.dataset.key, text: parts.outsideNote.value })
      );
      block.append(parts.outsideLabel, parts.outsideNote, el("div", "fine", "This file is not in the review; the note goes with your answer."));
      parts.card.insertBefore(block, parts.feedbackBlock);
      parts.outsideBlock = block;
    }
    parts.outsideLabel.textContent = `On this file: ${card.outside}`;
    if (parts.outsideNote.dataset.key !== card.outside) {
      parts.outsideNote.dataset.key = card.outside;
      parts.outsideNote.value = card.outsideNote;
    }
  }

  function fillCard(card, parts) {
    const n = card.files.length;
    parts.pos.textContent = `File ${card.index + 1} of ${n}`;
    parts.prev.disabled = card.index === 0;
    parts.next.disabled = card.index >= n - 1;
    parts.nextUnread.disabled = !card.canNextUnread;

    card.files.forEach((f, i) => {
      const { row, mark, count, sentMark, choice, rowNote } = parts.rows[i];
      mark.textContent = f.read ? "read" : "unread";
      mark.classList.toggle("is-read", f.read);
      row.classList.toggle("is-current", i === card.index);
      row.classList.toggle("is-sent", f.sent);
      if (f.hasNote) iconWord(count, "compass-message-square", "1 note");
      else count.textContent = "no note";
      if (f.sent) {
        const approved = f.verdict === "approved";
        iconWord(sentMark, approved ? "compass-thumbs-up" : "compass-pencil-line", `sent: ${approved ? "approved" : "needs changes"}`);
      } else {
        sentMark.textContent = "";
      }
      if (choice) {
        choice.approved.classList.toggle("is-chosen", f.verdict === "approved");
        choice.changes.classList.toggle("is-chosen", f.verdict === "changes");
        choice.approved.disabled = f.sent;
        choice.changes.disabled = f.sent || !f.canChanges;
        choice.changes.title = choice.changes.disabled && !f.sent ? "Write a note on this file or edit it first" : "";
      }
      if (rowNote) {
        rowNote.readOnly = f.sent;
        if (rowNote.value !== f.note && document.activeElement !== rowNote) rowNote.value = f.note;
      }
    });

    if (parts.note) {
      parts.noteLabel.textContent = card.noteLabel;
      const noteKey = `${card.id}:${card.index}`;
      if (parts.note.dataset.key !== noteKey) {
        parts.note.dataset.key = noteKey;
        parts.note.dataset.index = String(card.index);
        parts.note.value = card.note;
      }
    }

    fillOutside(card, parts);

    parts.summary.textContent = card.summary;
    parts.feedback.textContent = "";
    for (const item of card.feedback) parts.feedback.append(el("li", "", item));
    parts.feedbackBlock.classList.toggle("is-empty", card.feedback.length === 0);
    if (parts.approveAll) {
      parts.approveAll.disabled = !card.canApproveAll;
      parts.approveAll.title = "Approves every file that has no note and has not been sent";
    } else {
      parts.changes.disabled = !card.canChanges;
      parts.changes.title = parts.changes.disabled ? "Write a note first" : "";
    }
  }

  function build() {
    const focused = [...built.values()].find((p) => p.card.contains(document.activeElement));
    built.clear();
    root.textContent = "";
    root.append(el("div", "heading", "Reviews waiting on you"));
    if (cards.length === 0) {
      root.append(el("div", "fine", "No reviews pending"));
      return;
    }
    for (const card of cards) {
      const parts = buildCard(card);
      built.set(card.id, parts);
      root.append(parts.card);
    }
    const again = focused && built.get(focused.id);
    if (again) again.card.focus();
  }

  function render() {
    const next = JSON.stringify(cards.map((c) => [c.id, c.question, c.project, c.session, c.files.map((f) => [f.title, f.why])]));
    if (next !== signature) {
      signature = next;
      build();
    }
    for (const card of cards) fillCard(card, built.get(card.id));
  }

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (msg && msg.type === "state" && Array.isArray(msg.cards)) {
      cards = msg.cards;
      render();
    }
  });

  vscode.postMessage({ type: "ready" });
})();
