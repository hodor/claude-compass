"""Draw a sample of notes from the collected notes and write the page the human labels them on.

Each source is a JSON list of {"id", "text", ...} records. The sample and the
page are written under a `.compass/tmp/note-kind` folder only, which is
gitignored, so the human's note text never reaches a tracked file.

  python build_sample.py SOURCE.json [SOURCE.json ...] [--contexts FILE]
                         [--carry FILE] [--out DIR]

With a contexts file (see build_contexts.py) a card shows what the note
answered, and only notes whose question Compass had asked is known are drawn.
The folder then also holds context-report.txt, which lists what each drawn card
shows and why any note was left out.

With a carry file (a labels file, or the storage dump shaped like
{"note-kind-labels-...": {id: label}, "...-comments": {id: text}}) the labels and
comments of drawn notes become the page's starting state, used only for a note
that has no saved value in the browser yet.
"""

import argparse
import html
import json
import random
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO_ROOT / ".compass" / "tmp" / "note-kind"
SAMPLE_SIZE = 30
SEED = 569
SCRATCH_PARTS = (".compass", "tmp", "note-kind")
CHOICES = ("needs research", "idea", "instruction", "correction")
CANNOT_TELL = "cannot tell"
ALL_CHOICES = CHOICES + (CANNOT_TELL,)
PASSAGE_LINES = 6
PASSAGE_CHARS = 500
REPORT_CHARS = 100
DOC_CHARS = 160
MORE_BUTTON = '<button class="more" type="button">show more</button>'

ICON_PATHS = {
    "research": '<circle cx="10" cy="10" r="6"/><path d="M15 15l6 6"/>',
    "idea": '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.5 1 2.5h6c0-1 .3-1.8 1-2.5A6 6 0 0 0 12 3z"/>',
    "instruction": '<path d="M4 12h15M13 6l6 6-6 6"/>',
    "correction": '<path d="M4 20l1-4L16 5l3 3L8 19z"/><path d="M14 7l3 3"/>',
    "cannot": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7M12 17h.01"/>',
}

CHOICE_INFO = {
    "needs research": ("research", "Compass must go and find something out"),
    "idea": ("idea", "Something to keep and maybe do later"),
    "instruction": ("instruction", "Do this"),
    "correction": ("correction", "This is wrong, fix it"),
    "cannot tell": ("cannot", "Not enough here to judge"),
}
CHOICE_WORDS = {"cannot tell": "I cannot tell"}

FLOW_SVG = """<svg class="flow" viewBox="0 0 560 96" role="img" aria-label="Your label, then three methods guess, then compared with you">
<rect class="bx" x="4" y="22" width="150" height="52" rx="10"/>
<text x="79" y="53" text-anchor="middle">Your label</text>
<path class="ln" d="M154 48h50"/><path class="hd" d="M204 48l-9-6v12z"/>
<rect class="bx" x="205" y="22" width="150" height="52" rx="10"/>
<text x="280" y="53" text-anchor="middle">Three methods guess</text>
<path class="ln" d="M355 48h50"/><path class="hd" d="M405 48l-9-6v12z"/>
<rect class="bx" x="406" y="22" width="150" height="52" rx="10"/>
<text x="481" y="53" text-anchor="middle">Compared with you</text>
</svg>"""

CSS = """
:root { --bg:#0f1115; --panel:#181b22; --raise:#232833; --ink:#e8eaf0; --muted:#9aa1b2; --line:#2b303b; --warn:#feca57; }
* { box-sizing:border-box; }
html, body { margin:0; min-height:100%; background:#0f1115; color:var(--ink); font:18px/1.45 -apple-system, "Segoe UI", Roboto, sans-serif; }
body { background-color:#0f1115; padding-bottom:150px; }
.slide { display:none; max-width:60rem; margin:0 auto; padding:48px 32px 24px; }
.slide.on { display:block; }
h1 { font-size:42px; margin:0 0 18px; letter-spacing:-.5px; line-height:1.15; }
h2 { font-size:30px; margin:0 0 10px; letter-spacing:-.3px; }
.kicker { color:var(--muted); text-transform:uppercase; letter-spacing:2px; font-size:13px; margin:0 0 10px; padding:0; }
.line { font-size:21px; margin:0 0 8px; color:#cfd3dc; }
.flow { display:block; width:100%; max-width:560px; height:auto; margin:26px 0 30px; background:#13161c; border-radius:12px; }
.flow .bx { fill:#232833; stroke:#3a4150; stroke-width:1; }
.flow .ln { stroke:#9aa1b2; stroke-width:2; fill:none; }
.flow .hd { fill:#9aa1b2; }
.flow text { fill:#e8eaf0; font:600 15px -apple-system, "Segoe UI", Roboto, sans-serif; }
.go { background:#7c5cff; color:#fff; border:0; border-radius:10px; padding:12px 28px; font-size:19px; font-weight:700; cursor:pointer; }
.go:disabled { opacity:.5; cursor:default; }
fieldset { display:none; margin:0; min-width:0; border:1px solid var(--line); border-radius:14px; background:var(--panel); padding:28px 30px 30px; }
fieldset.on { display:block; }
legend.kicker { float:left; width:100%; margin-bottom:6px; }
.src { clear:both; color:var(--muted); font-size:14px; margin:0 0 12px; overflow-wrap:anywhere; }
fieldset p { clear:both; margin:0 0 26px; font-size:28px; line-height:1.4; white-space:pre-wrap; overflow-wrap:anywhere; }
.choices { display:grid; grid-template-columns:repeat(auto-fit, minmax(210px, 1fr)); gap:14px; }
.choice { position:relative; display:block; background:var(--raise); border:2px solid var(--c); border-radius:14px; padding:16px 16px 16px 16px; cursor:pointer; }
.choice:hover { background:#2a303d; }
.sr { position:absolute; opacity:0; width:1px; height:1px; }
.choice:focus-within { outline:3px solid #e8eaf0; outline-offset:2px; }
.choice .ic { width:34px; height:34px; color:var(--c); display:block; margin-bottom:8px; }
.choice .word { display:block; font-size:22px; font-weight:700; }
.choice .why { display:block; color:#cfd3dc; font-size:15px; margin-top:4px; line-height:1.35; }
.choice .key { position:absolute; top:12px; right:14px; min-width:28px; height:28px; border-radius:8px; background:#0f1115; color:var(--muted); font:700 15px/28px sans-serif; text-align:center; }
.choice.on { background:var(--c); }
.choice.on .ic, .choice.on .word, .choice.on .why { color:#0f1115; }
.choice.on .key { background:#0f1115; color:var(--c); }
.choice.on .word::after { content:" \\2713"; }
.say { display:block; margin-top:16px; }
.say .cmt-label { display:block; color:var(--muted); font-size:15px; margin-bottom:6px; }
.say.need .cmt-label { color:#ff8a8a; font-weight:700; }
.cmt { display:block; width:100%; min-height:4.2em; resize:vertical; background:var(--raise); color:var(--ink); border:1px solid var(--line); border-radius:10px; padding:10px 12px; font:inherit; font-size:18px; line-height:1.4; }
.cmt:focus { outline:3px solid #e8eaf0; outline-offset:2px; }
.say.need .cmt { border:2px solid #ee5253; }
.c-research { --c:#2e86de; } .c-idea { --c:#feca57; } .c-instruction { --c:#10ac84; } .c-correction { --c:#ee5253; } .c-cannot { --c:#8b92a3; }
.aside { clear:both; color:var(--muted); font-size:15px; margin:0 0 14px; }
.ctx { clear:both; margin:0 0 16px; }
.ctx-label { color:var(--muted); font-size:14px; text-transform:uppercase; letter-spacing:1.5px; margin:0 0 6px; }
.ctx-body { font-size:22px; line-height:1.4; white-space:pre-wrap; overflow-wrap:anywhere; }
.ctx-doc { color:var(--muted); font-size:16px; margin-top:6px; white-space:pre-wrap; overflow-wrap:anywhere; }
.ctx-doc b { color:#cfd3dc; }
.ctx-doc details { margin-top:4px; }
.ctx-doc summary { cursor:pointer; color:var(--muted); font-size:14px; }
.quote { margin:0; padding:10px 16px; border-left:4px solid #3a4150; background:#13161c; border-radius:0 10px 10px 0; font-size:18px; line-height:1.45; color:#cfd3dc; white-space:pre-wrap; overflow-wrap:anywhere; }
.quote.collapsed { max-height:9.5em; overflow:hidden; }
.more { margin-top:8px; background:transparent; color:var(--muted); border:1px solid var(--line); border-radius:8px; padding:4px 14px; font-size:14px; cursor:pointer; }
.ctx-wrote .ctx-label { color:var(--ink); }
.ctx-wrote p { margin:0; }
.ctx-after .ctx-body { font-size:17px; color:#cfd3dc; }
.bar { display:flex; height:34px; border-radius:10px; overflow:hidden; background:var(--line); margin:22px 0 18px; }
.bar .seg { background:var(--c); flex:0 0 0; }
.bar .seg.c-open { background:#3a4150; }
.legend { list-style:none; margin:0 0 26px; padding:0; display:grid; grid-template-columns:repeat(auto-fit, minmax(200px, 1fr)); gap:10px; }
.legend li { display:flex; align-items:center; gap:10px; background:var(--panel); border:1px solid var(--line); border-left:5px solid var(--c); border-radius:10px; padding:10px 14px; }
.legend .ic { width:24px; height:24px; color:var(--c); flex:none; }
.legend .n { margin-left:auto; font-size:22px; }
.legend .c-open, .legend .c-sum { --c:#596070; }
.ic { fill:none; stroke:currentColor; stroke-width:2; stroke-linecap:round; stroke-linejoin:round; }
.note-line { color:var(--muted); font-size:15px; margin:14px 0 0; }
#status { color:var(--warn); margin-left:14px; font-size:16px; }
.nav { position:fixed; left:0; right:0; bottom:0; padding:12px 16px 16px; background:#0f1115ee; border-top:1px solid var(--line); }
.nav .row { max-width:60rem; margin:0 auto; display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
.nav .step { background:var(--panel); color:var(--ink); border:1px solid var(--line); border-radius:8px; padding:8px 16px; font-size:15px; cursor:pointer; }
.nav .step:disabled { opacity:.4; cursor:default; }
.strip { flex:1 1 320px; display:flex; flex-wrap:wrap; gap:4px; }
.cell { flex:1 1 20px; min-width:20px; height:28px; padding:0; border-radius:6px; border:1px solid var(--line); background:var(--panel); color:var(--muted); font-size:12px; cursor:pointer; }
.cell[data-l] { background:var(--c); border-color:var(--c); color:#0f1115; font-weight:700; }
.cell.need { min-width:34px; background-image:repeating-linear-gradient(135deg, #0f1115 0 3px, transparent 3px 7px); }
.cell.need::after { content:"!"; }
.cell.here { outline:3px solid #e8eaf0; outline-offset:1px; }
.count { color:var(--muted); font-size:14px; min-width:8rem; text-align:right; }
.key-hint { max-width:60rem; margin:8px auto 0; color:var(--muted); font-size:13px; }
@media (min-width: 1100px) {
  .slide { max-width:76rem; }
  .choices { grid-template-columns:repeat(5, minmax(0, 1fr)); }
  .choice { padding:14px 12px; }
  .choice .word { font-size:19px; }
  .choice .why { font-size:14px; }
}
@media (max-width: 640px) {
  .slide { padding:28px 16px 16px; }
  h1 { font-size:30px; }
  .line { font-size:18px; }
  fieldset { padding:20px 16px 20px; }
  fieldset p { font-size:22px; }
  .count { text-align:left; min-width:0; }
}
"""

SCRIPT = """
(function () {
  var cards = [].slice.call(document.querySelectorAll("fieldset[data-id]"));
  var cells = [].slice.call(document.querySelectorAll(".cell"));
  var intro = document.getElementById("intro");
  var notes = document.getElementById("notes");
  var done = document.getElementById("done");
  var back = document.getElementById("back");
  var next = document.getElementById("next");
  var start = document.getElementById("start");
  var count = document.getElementById("count");
  var status = document.getElementById("status");
  var total = cards.length;
  var ids = cards.map(function (card) { return card.dataset.id; });
  var kinds = ["needs research", "idea", "instruction", "correction", "cannot tell"];
  var pos = 0;
  var PLAIN_LABEL = "Your comment for Compass (optional)";
  var NEED_LABEL = "What needs to be corrected? (required)";

  function hash(text) {
    var h = 5381;
    for (var i = 0; i < text.length; i += 1) { h = ((h * 33) ^ text.charCodeAt(i)) >>> 0; }
    return h.toString(36);
  }
  var storeKey = "note-kind-labels-" + hash(ids.join("\\n"));
  var commentKey = storeKey + "-comments";

  function load() {
    try {
      var saved = JSON.parse(localStorage.getItem(storeKey) || "{}");
      var kept = {};
      ids.forEach(function (id) {
        if (kinds.indexOf(saved[id]) >= 0) { kept[id] = saved[id]; }
      });
      return kept;
    } catch (error) { return {}; }
  }
  var carry = {labels: {}, comments: {}};
  var labels = load();

  function loadComments() {
    try {
      var saved = JSON.parse(localStorage.getItem(commentKey) || "{}");
      var kept = {};
      ids.forEach(function (id) {
        if (typeof saved[id] === "string") { kept[id] = saved[id]; }
      });
      return kept;
    } catch (error) { return {}; }
  }
  var comments = loadComments();
  ids.forEach(function (id) {
    if (!labels[id] && kinds.indexOf(carry.labels[id]) >= 0) { labels[id] = carry.labels[id]; }
    if (typeof comments[id] !== "string" && typeof carry.comments[id] === "string") { comments[id] = carry.comments[id]; }
  });

  function store() {
    try { localStorage.setItem(storeKey, JSON.stringify(labels)); } catch (error) { }
  }

  function storeComments() {
    try { localStorage.setItem(commentKey, JSON.stringify(comments)); } catch (error) { }
  }

  function hasText(id) { return (comments[id] || "").trim() !== ""; }

  function needsText(id) { return labels[id] === "correction" && !hasText(id); }

  function unfinished(id) { return !labels[id] || needsText(id); }

  function firstUnfinished() {
    for (var i = 0; i < total; i += 1) { if (unfinished(ids[i])) { return i; } }
    return -1;
  }

  function boxOf(index) { return cards[index].querySelector("textarea"); }

  function autosize(box) {
    box.style.height = "auto";
    if (box.scrollHeight > 0) { box.style.height = box.scrollHeight + 2 + "px"; }
  }

  function paintCell(index) {
    var cell = cells[index];
    var id = ids[index];
    var label = labels[id];
    var need = needsText(id);
    if (label) {
      cell.dataset.l = label;
      cell.className = "cell c-" + slug(label) + (need ? " need" : "");
    } else {
      delete cell.dataset.l;
      cell.className = "cell";
    }
    cell.title = need ? "needs text" : "";
    cell.setAttribute(
      "aria-label",
      "Note " + (index + 1) + ", " + (label || "not labelled") + (need ? ", needs text" : "")
    );
    if (index === pos - 1) { cell.classList.add("here"); }
  }

  function slug(label) {
    if (label === "needs research") { return "research"; }
    return label === "cannot tell" ? "cannot" : label;
  }

  function paintCard(index) {
    var card = cards[index];
    var id = ids[index];
    var label = labels[id];
    [].forEach.call(card.querySelectorAll("input"), function (input) {
      input.checked = input.value === label;
      input.parentNode.classList.toggle("on", input.checked);
    });
    var need = label === "correction";
    var box = boxOf(index);
    var say = box.parentNode;
    say.classList.toggle("need", need && !hasText(id));
    say.querySelector(".cmt-label").textContent = need ? NEED_LABEL : PLAIN_LABEL;
    box.required = need;
    box.setAttribute("aria-required", need ? "true" : "false");
    var text = comments[id] || "";
    if (box.value !== text) { box.value = text; }
    autosize(box);
  }

  function paintCount() {
    var labelled = ids.filter(function (id) { return labels[id]; }).length;
    var waiting = ids.filter(needsText).length;
    count.textContent = labelled + " of " + total + " labelled" + (waiting ? ", " + waiting + " need text" : "");
  }

  function paintDone() {
    var tally = {};
    kinds.forEach(function (kind) { tally[kind] = 0; });
    var open = 0;
    var waiting = 0;
    var commented = 0;
    ids.forEach(function (id) {
      if (labels[id]) { tally[labels[id]] += 1; } else { open += 1; }
      if (needsText(id)) { waiting += 1; }
      if (hasText(id)) { commented += 1; }
    });
    var unfinishedCount = open + waiting;
    [].forEach.call(document.querySelectorAll("[data-count]"), function (node) {
      var kind = node.dataset.count;
      if (kind === "open") { node.textContent = open; }
      else if (kind === "needtext") { node.textContent = waiting; }
      else if (kind === "commented") { node.textContent = commented; }
      else { node.textContent = tally[kind]; }
    });
    [].forEach.call(document.querySelectorAll(".seg"), function (seg) {
      var kind = seg.dataset.kind;
      seg.style.flexGrow = kind === "open" ? open : tally[kind];
      seg.style.flexBasis = "0";
    });
    document.getElementById("save").textContent = unfinishedCount ? "Go to the first note not finished" : "Save labels";
    status.textContent = unfinishedCount ? unfinishedCount + " notes not finished" : "";
    document.getElementById("done-title").textContent = unfinishedCount ? "Nearly done" : "All " + total + " notes labelled";
  }

  function show(target) {
    pos = Math.max(0, Math.min(total + 1, target));
    intro.classList.toggle("on", pos === 0);
    notes.classList.toggle("on", pos >= 1 && pos <= total);
    done.classList.toggle("on", pos === total + 1);
    cards.forEach(function (card, index) { card.classList.toggle("on", index === pos - 1); });
    cells.forEach(function (cell, index) { cell.classList.toggle("here", index === pos - 1); });
    if (pos >= 1 && pos <= total) { paintCard(pos - 1); }
    if (pos === total + 1) { paintDone(); }
    paintCount();
    back.disabled = pos === 0;
    next.disabled = pos === total + 1;
    window.scrollTo(0, 0);
  }

  function advance() {
    if (pos >= 1 && pos <= total && needsText(ids[pos - 1])) {
      boxOf(pos - 1).focus();
      return;
    }
    show(pos + 1);
  }

  function pick(kind) {
    if (pos < 1 || pos > total) { return; }
    var index = pos - 1;
    labels[ids[index]] = kind;
    store();
    paintCell(index);
    if (kind === "correction") {
      paintCard(index);
      paintCount();
      boxOf(index).focus();
    } else {
      show(pos + 1);
    }
  }

  cards.forEach(function (card, index) {
    [].forEach.call(card.querySelectorAll("input"), function (input) {
      input.addEventListener("click", function () { pick(input.value); });
    });
    boxOf(index).addEventListener("input", function () {
      comments[ids[index]] = boxOf(index).value;
      storeComments();
      paintCell(index);
      paintCard(index);
      paintCount();
    });
  });
  cells.forEach(function (cell, index) {
    cell.addEventListener("click", function () { show(index + 1); });
  });
  [].forEach.call(document.querySelectorAll(".more"), function (button) {
    button.addEventListener("click", function () {
      var collapsed = button.previousElementSibling.classList.toggle("collapsed");
      button.textContent = collapsed ? "show more" : "show less";
    });
  });
  back.addEventListener("click", function () { show(pos - 1); });
  next.addEventListener("click", advance);
  start.addEventListener("click", function () {
    var open = firstUnfinished();
    show(open < 0 ? total + 1 : open + 1);
  });

  document.addEventListener("keydown", function (event) {
    if (event.ctrlKey || event.metaKey || event.altKey) { return; }
    var key = event.key;
    if (event.target && event.target.tagName === "TEXTAREA") {
      if (key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        advance();
      }
      return;
    }
    if (key >= "1" && key <= "4") {
      if (pos >= 1 && pos <= total) { event.preventDefault(); pick(kinds[Number(key) - 1]); }
    } else if (key === "5") {
      if (pos >= 1 && pos <= total) { event.preventDefault(); pick(kinds[4]); }
    } else if (key === "ArrowRight" || key === "PageDown") {
      event.preventDefault(); advance();
    } else if (key === "ArrowLeft" || key === "PageUp") {
      event.preventDefault(); show(pos - 1);
    }
  });

  document.getElementById("save").addEventListener("click", function () {
    var out = {labels: {}, comments: {}};
    ids.forEach(function (id) {
      if (labels[id]) { out.labels[id] = labels[id]; }
      if (hasText(id)) { out.comments[id] = comments[id].trim(); }
    });
    if (firstUnfinished() >= 0) { show(firstUnfinished() + 1); return; }
    var link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(out, null, 2)], {type: "application/json"}));
    link.download = "labels.json";
    link.click();
    status.textContent = "labels.json saved";
  });

  for (var i = 0; i < total; i += 1) { paintCell(i); }
  if (Object.keys(labels).length || Object.keys(comments).length) { start.textContent = "Continue"; }
  show(0);
  start.focus();
}());
"""

INTRO_LINES = (
    "Compass wants to learn which of your notes need new research and which are ideas or instructions.",
    "These are {count} notes you wrote on earlier reviews.",
    "Pick what each one was.",
    "Nothing here is being approved. You only say what kind of note each one was.",
    "Compass then tests three ways of guessing and keeps the cheapest one that matches you.",
)

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Label @@COUNT@@ notes</title>
<style>@@CSS@@</style>
</head>
<body>
<section class="slide on" id="intro">
<p class="kicker">Note kinds</p>
<h1>What kind of note is each one?</h1>
@@INTRO@@
@@FLOW@@
<button class="go" id="start" type="button">Start</button>
</section>
<section class="slide" id="notes">
@@NOTES@@
</section>
<section class="slide" id="done">
<p class="kicker">Your labels</p>
<h2 id="done-title">All @@COUNT@@ notes labelled</h2>
<div class="bar" aria-hidden="true">@@SEGMENTS@@</div>
<ul class="legend">
@@LEGEND@@
</ul>
<button class="go" id="save" type="button">Save labels</button><span id="status"></span>
<p class="note-line">The file goes to your Downloads folder and Compass picks it up by itself.</p>
</section>
<div class="nav">
<div class="row">
<button class="step" id="back" type="button">Back</button>
<div class="strip" role="group" aria-label="Progress, one cell per note">
@@CELLS@@
</div>
<button class="step" id="next" type="button">Next</button>
<span class="count" id="count"></span>
</div>
<div class="key-hint">Keys 1 to 5 pick a label and move on, except correction, which waits for your text. Enter in the comment box moves on. Arrow keys go back and forward. Your picks and comments are kept in this browser.</div>
</div>
<script>@@SCRIPT@@</script>
</body>
</html>
"""

NOTE = """<fieldset data-id="{id}">
<legend class="kicker">Note {position} of {count}</legend>
<div class="aside">An old note of yours. Nothing here is being approved; you are only telling Compass what kind of note it was.</div>
{source}{before}<div class="ctx ctx-wrote"><div class="ctx-label">You wrote:</div><p>{text}</p></div>
{after}<div class="choices">
{choices}
</div>
<label class="say"><span class="cmt-label">Your comment for Compass (optional)</span><textarea class="cmt" rows="3"></textarea></label>
</fieldset>"""

CHOICE = (
    '<label class="choice c-{slug}"><input class="sr" type="radio" name="{id}" value="{choice}">'
    '<span class="key">{key}</span>{icon}<span class="word">{word}</span>'
    '<span class="why">{why}</span></label>'
)


def known_text(context, field, confidence_field=None):
    """The text of one context field, empty when it is blank or marked "not found"."""
    if not isinstance(context, dict):
        return ""
    confidence = context.get("confidence")
    confidence = confidence if isinstance(confidence, dict) else {}
    if confidence.get(confidence_field or field) == "not found":
        return ""
    value = context.get(field)
    return value.strip() if isinstance(value, str) else ""


def has_context(context):
    """True when the question Compass had asked is known: without it a note cannot be judged."""
    return bool(known_text(context, "asked"))


def first_sentence(text, width=DOC_CHARS):
    """The first sentence of a text, cut at a word within `width` characters."""
    text = " ".join(text.split())
    match = re.search(r"[.!?](\s|$)", text)
    if match:
        text = text[: match.start() + 1]
    if len(text) <= width:
        return text
    return text[:width].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def render_document(title, about):
    """The small line naming the document, its first sentence, and the rest behind show more."""
    if not (title or about):
        return ""
    lead = f"In <b>{html.escape(title)}</b>" if title else ""
    short = first_sentence(about)
    joined = ": ".join(part for part in (lead, html.escape(short)) if part)
    more = ""
    if " ".join(about.split()) != short:
        more = f"<details><summary>show more</summary>{html.escape(about)}</details>"
    return f'<div class="ctx-doc">{joined}{more}</div>'


def render_before(context):
    """The blocks above the note: the question Compass had asked, then the passage."""
    asked = known_text(context, "asked")
    title = known_text(context, "about_title", "about")
    about = known_text(context, "about")
    blocks = []
    if asked:
        blocks.append(
            f'<div class="ctx ctx-asked"><div class="ctx-label">Compass had asked you:</div>'
            f'<div class="ctx-body">{html.escape(asked)}</div>{render_document(title, about)}</div>'
        )
    passage = known_text(context, "passage")
    if passage:
        long = passage.count("\n") + 1 > PASSAGE_LINES or len(passage) > PASSAGE_CHARS
        blocks.append(
            '<div class="ctx ctx-passage"><div class="ctx-label">You were answering this part:</div>'
            f'<blockquote class="quote{" collapsed" if long else ""}">{html.escape(passage)}</blockquote>'
            f'{MORE_BUTTON if long else ""}</div>'
        )
    return "".join(blocks)


def render_after(context):
    """The block below the note saying what happened next, empty when it is not known."""
    after = known_text(context, "after")
    if not after:
        return ""
    return (
        '<div class="ctx ctx-after"><div class="ctx-label">What happened next:</div>'
        f'<div class="ctx-body">{html.escape(after)}</div></div>\n'
    )


def icon(slug):
    """The inline SVG icon of one choice."""
    return f'<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">{ICON_PATHS[slug]}</svg>'


def file_name(doc):
    """The last path segment of a source record's `doc`, empty when there is none."""
    if not isinstance(doc, str):
        return ""
    return doc.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def check_out_dir(out_dir):
    """The resolved output folder, refused unless it sits under .compass/tmp/note-kind."""
    resolved = Path(out_dir).resolve()
    parts = resolved.parts
    width = len(SCRATCH_PARTS)
    inside = any(
        parts[i : i + width] == SCRATCH_PARTS for i in range(len(parts) - width + 1)
    )
    if not inside:
        raise ValueError(
            f"output folder {out_dir} is not under {'/'.join(SCRATCH_PARTS)}; "
            "note text is written only to that gitignored folder"
        )
    return resolved


def read_pool(source_paths):
    """Notes of every source in order, the first of a repeated id or text kept."""
    pool, ids, texts = [], set(), set()
    for path in source_paths:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, list):
            raise ValueError(f"{path} is not a JSON list of notes")
        for note in data:
            if not isinstance(note, dict) or not isinstance(note.get("id"), str):
                raise ValueError(f"{path} holds a record without a string id")
            if not isinstance(note.get("text"), str):
                raise ValueError(f"{path}: note {note['id']} has no text")
            if note["id"] in ids or note["text"] in texts:
                continue
            ids.add(note["id"])
            texts.add(note["text"])
            pool.append(note)
    return pool


def script_with_carry(carried):
    """The page script, with the carried labels and comments as its starting state when given."""
    if not carried or not (carried[0] or carried[1]):
        return SCRIPT
    start = "var carry = {labels: {}, comments: {}};"
    state = inert_json({"labels": carried[0], "comments": carried[1]})
    return SCRIPT.replace(start, f"var carry = {state};")


def inert_json(value):
    """JSON text safe to place inside a script element: no tag, comment or line-separator characters."""
    text = json.dumps(value)
    for char, escape in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(char, escape)
    return text


def read_carry(path):
    """(labels, comments) from a carry file: note id to label, and note id to comment text.

    Accepts {"labels": {...}, "comments": {...}} or the browser storage dump
    whose keys start with "note-kind-labels" and end with "-comments". Entries
    that are not a known label, or are blank text, are dropped.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    labels, comments = {}, {}
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        if key == "comments" or key.endswith("-comments"):
            comments.update({i: t for i, t in value.items() if isinstance(t, str) and t.strip()})
        elif key == "labels" or key.startswith("note-kind-labels"):
            labels.update({i: lab for i, lab in value.items() if lab in ALL_CHOICES})
    return labels, comments


def carried_for(notes, carry):
    """The (labels, comments) of a carry that belong to the given notes."""
    ids = {n["id"] for n in notes}
    labels, comments = carry
    return (
        {i: v for i, v in labels.items() if i in ids},
        {i: v for i, v in comments.items() if i in ids},
    )


def render_page(notes, contexts=None, left_out=0, carry=None):
    """The page HTML: an intro, one card per note with five choices, and a final save screen.

    With contexts (note id to record) each card shows what its note answered;
    left_out is how many notes had no known question and were not drawn. carry
    is a (labels, comments) pair that starts the page's state for notes with no
    value saved in the browser.
    """
    count = len(notes)
    blocks, cells = [], []
    for position, note in enumerate(notes, start=1):
        note_id = html.escape(note["id"])
        choices = "\n".join(
            CHOICE.format(
                id=note_id,
                choice=choice,
                slug=CHOICE_INFO[choice][0],
                why=CHOICE_INFO[choice][1],
                word=CHOICE_WORDS.get(choice, choice),
                icon=icon(CHOICE_INFO[choice][0]),
                key=key,
            )
            for key, choice in enumerate(ALL_CHOICES, start=1)
        )
        name = file_name(note.get("doc"))
        source = ""
        before = after = ""
        if contexts is None:
            source = f'<div class="src">Written in {html.escape(name)}</div>\n' if name else ""
        else:
            context = contexts.get(note["id"])
            before, after = render_before(context), render_after(context)
        blocks.append(
            NOTE.format(
                id=note_id,
                position=position,
                count=count,
                source=source,
                before=before,
                after=after,
                text=html.escape(note["text"]),
                choices=choices,
            )
        )
        cells.append(f'<button class="cell" type="button">{position}</button>')
    lines = [line.format(count=count) for line in INTRO_LINES]
    if contexts is not None and left_out:
        noun = "note was" if left_out == 1 else "notes were"
        lines.insert(
            2, f"{left_out} other {noun} left out because the question Compass had asked could not be found."
        )
    intro = "\n".join(f'<p class="line">{line}</p>' for line in lines)
    segments = "".join(
        f'<span class="seg c-{CHOICE_INFO[c][0]}" data-kind="{c}"></span>' for c in ALL_CHOICES
    ) + '<span class="seg c-open" data-kind="open"></span>'
    legend = "\n".join(
        f'<li class="c-{CHOICE_INFO[c][0]}">{icon(CHOICE_INFO[c][0])}<span>{c}</span>'
        f'<b class="n" data-count="{c}">0</b></li>'
        for c in ALL_CHOICES
    ) + (
        '\n<li class="c-open"><span>not labelled yet</span><b class="n" data-count="open">0</b></li>'
        '\n<li class="c-sum"><span>corrections without text</span><b class="n" data-count="needtext">0</b></li>'
        '\n<li class="c-sum"><span>notes with a comment</span><b class="n" data-count="commented">0</b></li>'
    )
    values = {
        "CSS": CSS,
        "SCRIPT": script_with_carry(carried_for(notes, carry) if carry else None),
        "COUNT": str(count),
        "INTRO": intro,
        "FLOW": FLOW_SVG,
        "NOTES": "\n".join(blocks),
        "SEGMENTS": segments,
        "LEGEND": legend,
        "CELLS": "\n".join(cells),
    }
    return re.sub(r"@@(\w+)@@", lambda match: values[match.group(1)], PAGE)


def read_contexts(path):
    """The context records of a contexts file, a JSON object of note id to record."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object of note id to context")
    return data


def one_line(text, width=REPORT_CHARS):
    """The first `width` characters of a text on one line."""
    return " ".join(str(text or "").split())[:width]


def render_report(chosen, left, contexts, eligible, carried=None):
    """Plain text listing what each drawn card shows and why each note without a known question was left out.

    eligible is how many notes had a known question, of which `chosen` were
    drawn; carried is the (labels, comments) pair the page starts from.
    """
    lines = [f"{len(chosen)} notes drawn of {eligible} with a known question, {len(left)} left out for lack of it"]
    if carried is not None:
        lines.append(f"carried into the page: {len(carried[0])} labels, {len(carried[1])} comments")
    lines.append("")
    for note in chosen:
        context = contexts[note["id"]]
        confidence = context.get("confidence") or {}
        grades = " ".join(f"{f}={confidence.get(f, 'not found')}" for f in ("asked", "about", "passage", "after"))
        lines.append(f"{note['id']}  {grades}")
        for field in ("asked", "passage"):
            lines.append(f"    {field}: {one_line(context.get(field))}")
    lines += ["", "left out:"]
    for note in left:
        context = contexts.get(note["id"])
        reason = "no context record" if not isinstance(context, dict) else "asked not found"
        lines.append(f"{note['id']}  {reason}")
    return "\n".join(lines) + "\n"


def build_sample(source_paths, out_dir, contexts_path=None, carry_path=None):
    """Draw notes and write out_dir/sample.json and out_dir/page.html.

    Without a contexts file SAMPLE_SIZE notes are drawn from the sources. With
    one, only notes whose question Compass had asked is known are drawn:
    SAMPLE_SIZE of them, or all of them when fewer; the page says how many other
    notes were left out, and out_dir/context-report.txt lists them. A carry file
    (see read_carry) gives the page the labels and comments it starts from. The
    draw is seeded, so the same sources give the same sample.
    Returns the chosen notes. Refuses an output folder outside
    .compass/tmp/note-kind, a pool smaller than the sample (a pool with no
    context at all, when contexts are given) and a note that cannot be encoded,
    all before writing anything.
    """
    out = check_out_dir(out_dir)
    pool = read_pool(source_paths)
    contexts = left = None
    if contexts_path is None:
        if len(pool) < SAMPLE_SIZE:
            raise ValueError(
                f"{len(pool)} notes in the sources, {SAMPLE_SIZE} are needed"
            )
        size = SAMPLE_SIZE
    else:
        contexts = read_contexts(contexts_path)
        left = [n for n in pool if not has_context(contexts.get(n["id"]))]
        pool = [n for n in pool if has_context(contexts.get(n["id"]))]
        if not pool:
            raise ValueError("no note in the sources has context")
        size = min(SAMPLE_SIZE, len(pool))
    chosen = random.Random(SEED).sample(pool, size)
    carry = read_carry(carry_path) if carry_path else None
    try:
        sample_bytes = json.dumps(chosen, indent=2).encode("utf-8")
        page_bytes = render_page(
            chosen, contexts, len(left) if left is not None else 0, carry
        ).encode("utf-8")
        report_bytes = (
            render_report(
                chosen, left, contexts, len(pool), carried_for(chosen, carry) if carry else None
            ).encode("utf-8")
            if contexts is not None
            else None
        )
    except UnicodeEncodeError:
        raise ValueError("a note holds text that cannot be written as UTF-8") from None
    out.mkdir(parents=True, exist_ok=True)
    (out / "sample.json").write_bytes(sample_bytes)
    (out / "page.html").write_bytes(page_bytes)
    if report_bytes is not None:
        (out / "context-report.txt").write_bytes(report_bytes)
    return chosen


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", help="JSON lists of notes")
    parser.add_argument("--contexts", help="JSON of note id to what the note answered")
    parser.add_argument("--carry", help="JSON of earlier labels and comments to start the page from")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    chosen = build_sample(args.sources, args.out, args.contexts, args.carry)
    print(f"{len(chosen)} notes; open {Path(args.out).resolve() / 'page.html'}")
    if args.carry:
        labels, comments = carried_for(chosen, read_carry(args.carry))
        print(f"carried into the page: {len(labels)} labels, {len(comments)} comments")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, OSError) as error:
        sys.exit(f"error: {error}")
