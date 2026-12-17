"""Draw a sample of notes from the collected notes and write the page the human labels them on.

Each source is a JSON list of {"id", "text", ...} records. The sample and the
page are written under a `.compass/tmp/note-kind` folder only, which is
gitignored, so the human's note text never reaches a tracked file.

  python build_sample.py SOURCE.json [SOURCE.json ...] [--contexts FILE]
                         [--carry FILE] [--out DIR]

The page is a deck of slides: an intro, one slide per note and a final save
slide. A note slide is a flow of boxes (what Compass asked, the passage the
note was written on, the note itself), five choice cards and a comment box.

With a contexts file (see build_contexts.py) a slide shows what the note
answered, and only notes whose question Compass had asked is known are drawn.
The folder then also holds context-report.txt, which lists what each drawn slide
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
ASKED_CHARS = 110
PASSAGE_CHARS = 140
TITLE_CHARS = 80
AFTER_CHARS = 160
REPORT_CHARS = 100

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

ARROW = (
    '<svg class="ar" viewBox="0 0 36 20" aria-hidden="true">'
    '<path class="ln" d="M2 10h26"/><path class="hd" d="M34 10l-8-5v10z"/></svg>'
)

INTRO_BOXES = (
    ("b-ask", "You pick a kind"),
    ("b-page", "Three guessing methods try"),
    ("b-ok", "The cheapest one that matches you is kept"),
)

CSS = """
:root { --bg:#0f1115; --panel:#181b22; --raise:#232833; --ink:#e8eaf0; --muted:#9aa1b2; --line:#2b303b;
        --violet:#7c5cff; --amber:#ff9f43; --blue:#2e86de; --green:#10ac84; --red:#ee5253; --ok:#1dd1a1; --warn:#feca57; }
* { box-sizing:border-box; }
html,body { margin:0; height:100%; background:var(--bg); color:var(--ink); font:18px/1.45 -apple-system,"Segoe UI",Roboto,sans-serif; }
.slide { display:none; position:absolute; inset:0; padding:30px 64px 76px; overflow:auto; }
.slide.on { display:block; }
h1 { font-size:40px; margin:0 0 10px; letter-spacing:-.5px; line-height:1.15; }
.kicker { display:flex; align-items:center; gap:10px; color:var(--muted); text-transform:uppercase; letter-spacing:2px; font-size:13px; margin-bottom:8px; }
.qn { display:inline-block; min-width:30px; height:24px; border-radius:12px; background:var(--violet); color:#0f1115; font-weight:800; text-align:center; line-height:24px; font-size:13px; padding:0 8px; letter-spacing:0; }
.pill { display:inline-block; padding:2px 10px; border-radius:99px; font-size:13px; font-weight:600; letter-spacing:1px; background:var(--c, var(--muted)); color:#0f1115; }
.fs { border-left:4px solid var(--warn); padding:4px 0 4px 12px; margin:0 0 16px; font-size:17px; line-height:1.4; color:var(--ink); }
.fs b { color:var(--warn); }
.line { color:var(--muted); font-size:16px; margin:0 0 12px; }
.card { background:var(--panel); border:1px solid var(--line); border-radius:14px; padding:18px 20px; }
.sr { position:absolute; opacity:0; width:1px; height:1px; }
fieldset { margin:0; padding:0; border:0; min-width:0; }
.flow { display:flex; align-items:center; gap:8px; margin:0 0 10px; }
.bx { flex:1.2 1 0; min-width:0; background:var(--raise); border:1px solid #3a4150; border-radius:14px; padding:14px 16px; }
.bx .pill { margin-bottom:8px; }
.bx-text { font-size:17px; line-height:1.35; overflow-wrap:anywhere; }
.bx-sub { color:var(--muted); font-size:14px; margin-top:6px; overflow-wrap:anywhere; }
.b-ask { --c:var(--blue); background:#172a44; border-color:#2f6db3; }
.b-page { --c:var(--amber); background:#3d2e17; border-color:#b9772f; }
.b-ok { --c:var(--green); background:#123b32; border-color:#0e8a6b; }
.b-wrote { --c:var(--violet); flex:2.6 1 0; display:flex; flex-direction:column; align-items:flex-start; background:#2c2563; border-color:var(--violet); border-width:2px; padding:16px 22px 18px; max-height:clamp(150px, calc(100vh - 540px), 400px); }
.b-wrote.alone { flex:1 1 0; }
.wrote { margin:0; width:100%; min-height:0; overflow:auto; font-size:26px; line-height:1.35; white-space:pre-wrap; overflow-wrap:anywhere; }
.ar { flex:none; width:34px; height:20px; }
.ar .ln { stroke:var(--muted); stroke-width:2; fill:none; }
.ar .hd { fill:var(--muted); }
.intro-flow .bx { flex:1 1 0; padding:26px 22px; text-align:center; }
.intro-flow .bx-text { font-size:24px; font-weight:700; }
.src, .then { color:var(--muted); font-size:14px; margin:0 0 12px; overflow-wrap:anywhere; }
.choices { display:grid; grid-template-columns:repeat(auto-fit, minmax(210px, 1fr)); gap:12px; }
.choice { position:relative; display:block; background:var(--panel); border:1px solid var(--line); border-top:4px solid var(--c); border-radius:14px; padding:10px 12px 12px; cursor:pointer; }
.choice:hover { background:var(--raise); }
.choice:focus-within { outline:3px solid var(--ink); outline-offset:2px; }
.choice .ic { width:26px; height:26px; color:var(--c); display:block; margin-bottom:4px; }
.choice .word { display:block; font-size:19px; font-weight:700; }
.choice .why { display:block; color:#cfd3dc; font-size:14px; margin-top:2px; line-height:1.35; }
.choice .key { position:absolute; top:10px; right:12px; min-width:26px; height:26px; border-radius:8px; background:var(--bg); color:var(--muted); font:700 14px/26px sans-serif; text-align:center; }
.choice.on { background:var(--c); }
.choice.on .ic, .choice.on .word, .choice.on .why { color:#0f1115; }
.choice.on .key { background:#0f1115; color:var(--c); }
.choice.on .word::after { content:" \\2713"; }
.say { display:block; margin-top:10px; }
.say .cmt-label { display:block; color:var(--muted); font-size:14px; margin-bottom:4px; }
.say.need .cmt-label { color:#ff8a8a; font-weight:700; }
.cmt { display:block; width:100%; height:40px; max-height:96px; resize:none; background:var(--raise); color:var(--ink); border:1px solid var(--line); border-radius:10px; padding:8px 12px; font:inherit; font-size:17px; line-height:1.4; }
.cmt:focus { outline:3px solid var(--ink); outline-offset:2px; }
.say.need .cmt { border:2px solid var(--red); }
.c-research { --c:#2e86de; } .c-idea { --c:#feca57; } .c-instruction { --c:#10ac84; } .c-correction { --c:#ee5253; } .c-cannot { --c:#8b92a3; }
.go { background:var(--violet); color:#fff; border:0; border-radius:10px; padding:12px 28px; font-size:19px; font-weight:700; cursor:pointer; margin-top:22px; }
.bar { display:flex; height:34px; border-radius:10px; overflow:hidden; background:var(--line); margin:22px 0 18px; }
.bar .seg { background:var(--c); flex:0 0 0; }
.bar .seg.c-open { background:#3a4150; }
.legend { list-style:none; margin:0 0 26px; padding:0; display:grid; grid-template-columns:repeat(auto-fit, minmax(200px, 1fr)); gap:10px; }
.legend li { display:flex; align-items:center; gap:10px; background:var(--panel); border:1px solid var(--line); border-left:5px solid var(--c); border-radius:10px; padding:10px 14px; }
.legend .ic { width:24px; height:24px; color:var(--c); flex:none; }
.legend .n { margin-left:auto; font-size:22px; }
.legend .c-open, .legend .c-sum { --c:#596070; }
.ic { fill:none; stroke:currentColor; stroke-width:2; stroke-linecap:round; stroke-linejoin:round; }
.note-line { color:var(--muted); font-size:15px; margin:14px 0 0; max-width:60rem; }
#status { color:var(--warn); margin-left:14px; font-size:16px; }
.top { position:fixed; top:12px; right:14px; z-index:9; background:#181b22ee; border:1px solid var(--line); border-radius:10px; padding:6px 12px; font-size:13px; color:var(--muted); }
.nav { position:fixed; bottom:18px; left:0; right:0; display:flex; justify-content:center; gap:10px; align-items:center; color:var(--muted); font-size:14px; }
.nav .step { background:var(--panel); color:var(--ink); border:1px solid var(--line); border-radius:8px; padding:6px 14px; cursor:pointer; font-size:14px; }
.nav .step:disabled { opacity:.4; cursor:default; }
.dots { display:flex; align-items:center; gap:6px; }
.dot { display:inline-block; width:10px; height:10px; padding:0; border:0; border-radius:50%; background:var(--line); cursor:pointer; }
.dot[data-l] { background:var(--c); }
.dot.on { background:var(--ink); outline:2px solid var(--ink); outline-offset:2px; }
.dot[data-l].on { background:var(--c); }
.dot.need { width:14px; border-radius:3px; background-image:repeating-linear-gradient(135deg, #0f1115 0 2px, transparent 2px 4px); box-shadow:0 0 0 2px var(--red); }
@media (min-width: 1100px) {
  .choices { grid-template-columns:repeat(5, minmax(0, 1fr)); }
}
@media (max-width: 900px) {
  .slide { padding:24px 20px 76px; }
  h1 { font-size:30px; }
  .flow { flex-direction:column; align-items:stretch; }
  .flow .ar { align-self:center; transform:rotate(90deg); }
  .b-wrote { max-height:none; }
}
"""

SCRIPT = """
(function () {
  var slides = [].slice.call(document.querySelectorAll(".slide"));
  var cards = [].slice.call(document.querySelectorAll("fieldset[data-id]"));
  var dots = [].slice.call(document.querySelectorAll(".dot"));
  var back = document.getElementById("back");
  var next = document.getElementById("next");
  var start = document.getElementById("start");
  var count = document.getElementById("count");
  var where = document.getElementById("pos");
  var status = document.getElementById("status");
  var total = cards.length;
  var ids = cards.map(function (card) { return card.dataset.id; });
  var kinds = ["needs research", "idea", "instruction", "correction", "cannot tell"];
  var pos = 0;
  var PLAIN_LABEL = "Comment for Compass, optional";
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

  function paintDot(index) {
    var dot = dots[index + 1];
    var id = ids[index];
    var label = labels[id];
    var need = needsText(id);
    if (label) {
      dot.dataset.l = label;
      dot.className = "dot c-" + slug(label) + (need ? " need" : "");
    } else {
      delete dot.dataset.l;
      dot.className = "dot";
    }
    dot.title = need ? "needs text" : "";
    dot.setAttribute(
      "aria-label",
      "Note " + (index + 1) + ", " + (label || "not labelled") + (need ? ", needs text" : "")
    );
    if (index + 1 === pos) { dot.classList.add("on"); }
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
    slides.forEach(function (slide, index) { slide.classList.toggle("on", index === pos); });
    dots.forEach(function (dot, index) { dot.classList.toggle("on", index === pos); });
    if (pos >= 1 && pos <= total) { paintCard(pos - 1); }
    if (pos === total + 1) { paintDone(); }
    paintCount();
    back.disabled = pos === 0;
    next.disabled = pos === total + 1;
    where.textContent = (pos + 1) + " / " + slides.length;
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
    paintDot(index);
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
      paintDot(index);
      paintCard(index);
      paintCount();
    });
  });
  dots.forEach(function (dot, index) {
    dot.addEventListener("click", function () { show(index); });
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
    var control = event.target && (event.target.tagName === "BUTTON" || event.target.tagName === "INPUT");
    if (key >= "1" && key <= "4") {
      if (pos >= 1 && pos <= total) { event.preventDefault(); pick(kinds[Number(key) - 1]); }
    } else if (key === "5") {
      if (pos >= 1 && pos <= total) { event.preventDefault(); pick(kinds[4]); }
    } else if (key === "ArrowRight" || key === "PageDown" || (key === " " && !control)) {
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

  for (var i = 0; i < total; i += 1) { paintDot(i); }
  if (Object.keys(labels).length || Object.keys(comments).length) { start.textContent = "Continue"; }
  show(0);
  start.focus();
}());
"""

INTRO_SENTENCE = (
    "Compass is learning which notes need new research. "
    "For each old note, pick what kind it was; nothing here is approved or changed."
)
NOTE_SENTENCE = (
    "You wrote this note when Compass asked you a question. "
    "Pick what kind of note it was; nothing is being approved."
)
KEY_HINT = (
    "Keys 1 to 5 pick a label and move on, except correction, which waits for your text. "
    "Enter in the comment box moves on. Arrow keys go back and forward. "
    "Your picks and comments are kept in this browser."
)

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Sort @@COUNT@@ old notes</title>
<style>@@CSS@@</style>
</head>
<body>
<div class="top"><span id="count"></span></div>
<section class="slide on" id="intro">
<div class="kicker"><span class="qn">@@COUNT@@ notes</span> SORT YOUR OLD NOTES</div>
<h1>Sort @@COUNT@@ of your old notes</h1>
<p class="fs"><b>In one sentence:</b> @@INTRO_SENTENCE@@</p>
@@INTRO@@<div class="flow intro-flow">
@@FLOW@@
</div>
<button class="go" id="start" type="button">Start</button>
<p class="note-line">@@KEY_HINT@@</p>
</section>
@@NOTES@@
<section class="slide" id="done">
<div class="kicker">YOUR LABELS</div>
<h1 id="done-title">All @@COUNT@@ notes labelled</h1>
<div class="bar" aria-hidden="true">@@SEGMENTS@@</div>
<ul class="legend">
@@LEGEND@@
</ul>
<button class="go" id="save" type="button">Save labels</button><span id="status"></span>
<p class="note-line">The file goes to your Downloads folder and Compass picks it up by itself.</p>
</section>
<div class="nav">
<button class="step" id="back" type="button" aria-label="Back">&larr;</button>
<div class="dots" role="group" aria-label="Progress, one dot per slide">
@@DOTS@@
</div>
<button class="step" id="next" type="button" aria-label="Next">&rarr;</button>
<span id="pos"></span>
</div>
<script>@@SCRIPT@@</script>
</body>
</html>
"""

NOTE = """<section class="slide">
<div class="kicker"><span class="qn">{position} / {count}</span> SORT YOUR OLD NOTES</div>
<h1>What kind of note was this?</h1>
<p class="fs"><b>In one sentence:</b> {sentence}</p>
<fieldset data-id="{id}">
<legend class="sr">Kind of note {position} of {count}</legend>
<div class="flow">
{flow}
</div>
{then}<div class="choices">
{choices}
</div>
<label class="say"><span class="cmt-label">Comment for Compass, optional</span><textarea class="cmt" rows="1"></textarea></label>
</fieldset>
</section>"""

CHOICE = (
    '<label class="choice card c-{slug}"><input class="sr" type="radio" name="{id}" value="{choice}">'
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


def cut(text, width):
    """A text on one line of at most `width` characters, cut at a word and ended with "..."."""
    text = " ".join(text.split())
    if len(text) <= width:
        return text
    limit = width - 3
    head = text[:limit]
    if text[limit] != " " and " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:.") + "..."


def flow_box(css, label, inner, tip=""):
    """One coloured box of a flow: an optional label pill and its content."""
    pill = f'<span class="pill">{label}</span>' if label else ""
    title = f' title="{html.escape(tip)}"' if tip else ""
    return f'<div class="bx {css}"{title}>{pill}{inner}</div>'


def render_flow(context, text):
    """The boxes joined by arrows: what Compass asked, the passage, and the note itself."""
    boxes = []
    asked = known_text(context, "asked")
    if asked:
        title = cut(known_text(context, "about_title", "about"), TITLE_CHARS)
        sub = f'<div class="bx-sub">{html.escape(title)}</div>' if title else ""
        boxes.append(
            flow_box(
                "b-ask",
                "COMPASS ASKED",
                f'<div class="bx-text">{html.escape(cut(asked, ASKED_CHARS))}</div>{sub}',
                asked,
            )
        )
    passage = known_text(context, "passage")
    if passage:
        boxes.append(
            flow_box(
                "b-page",
                "YOU WERE ON",
                f'<div class="bx-text">{html.escape(cut(passage, PASSAGE_CHARS))}</div>',
                passage,
            )
        )
    alone = " alone" if not boxes else ""
    boxes.append(
        flow_box(f"b-wrote{alone}", "YOU WROTE", f'<p class="wrote">{html.escape(text)}</p>')
    )
    return ARROW.join(boxes)


def render_then(context):
    """The small line saying what happened next, empty when it is not known."""
    after = known_text(context, "after")
    if not after:
        return ""
    return (
        f'<div class="then" title="{html.escape(after)}">'
        f"Then: {html.escape(cut(after, AFTER_CHARS))}</div>\n"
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
    """The page HTML: an intro slide, one slide per note and a final save slide.

    With contexts (note id to record) each note slide shows what its note
    answered; left_out is how many notes had no known question and were not
    drawn. carry is a (labels, comments) pair that starts the page's state for
    notes with no value saved in the browser.
    """
    count = len(notes)
    blocks, dots = [], ['<button class="dot" type="button" aria-label="Start"></button>']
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
        if contexts is None:
            context = None
            then = f'<div class="src">Written in {html.escape(name)}</div>\n' if name else ""
        else:
            context = contexts.get(note["id"])
            then = render_then(context)
        blocks.append(
            NOTE.format(
                id=note_id,
                position=position,
                count=count,
                sentence=NOTE_SENTENCE,
                flow=render_flow(context, note["text"]),
                then=then,
                choices=choices,
            )
        )
        dots.append('<button class="dot" type="button"></button>')
    dots.append('<button class="dot" type="button" aria-label="Save"></button>')
    intro = ""
    if contexts is not None and left_out:
        noun = "note was" if left_out == 1 else "notes were"
        intro = (
            f'<p class="line">{left_out} other {noun} left out because '
            "the question Compass had asked could not be found.</p>\n"
        )
    flow = ARROW.join(
        flow_box(css, "", f'<div class="bx-text">{html.escape(text)}</div>')
        for css, text in INTRO_BOXES
    )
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
        "INTRO_SENTENCE": INTRO_SENTENCE,
        "KEY_HINT": KEY_HINT,
        "INTRO": intro,
        "FLOW": flow,
        "NOTES": "\n".join(blocks),
        "SEGMENTS": segments,
        "LEGEND": legend,
        "DOTS": "\n".join(dots),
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
    """Plain text listing what each drawn slide shows and why each note without a known question was left out.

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
