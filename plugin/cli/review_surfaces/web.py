"""The browser as a review surface, through the note service.

A review opens as one address in the human's default browser,
`<service address>/r/<id>/<token>`: the review bar, which the service
(`reviewserve`) builds here with `bar_html`. The bar has one tab per listed
document, except that a Markdown record and the `.html` page of the same folder
and name share one tab: the page, titled as the record. Everything above the
document sits on one row: the state line, the tabs, the review's question (when
a record and its page share a tab), the slide controls of a deck page and
Finish review. A deck page in the bar reports its slide state by
`postMessage`; the bar answers `compass-deck-host`, the page hides its own
navigation row, and the bar's Previous, Next and What changed icons send
`compass-deck-command` messages to it. A page whose tour moves to a step on
another document posts `compass-tour` with that document's position and the
step's order; the bar shows that document's tab and sends `compass-tour-at`
to its page, which plays the tour from that step. A document that is an `.html` page shows its page, served with
the note layer; every tab has Approve, Needs changes with a note box, and a
control that opens its Markdown record in the editor named by `markdown_editor`
in `meta/plugin.yaml`, and "Edit here", which shows the record's Markdown in a
text area beside the document, saves it into the record through the service's
`record` route and says "Saved" once the service has read it back. A save the
service refuses because the record changed meanwhile keeps the text in the
area and says so. An answer is written to the same review files the
Obsidian add-on writes (`reviewlib.answer_document`). Two groups of buttons
answer at two levels. Inside a document's panel, "Approve this document" and
"Needs changes" answer that document alone; the review stays open, so notes,
sends and a changed answer remain possible, and a hint under the buttons says
so. A document that holds an answer says "You approved this document" or "You
asked for changes". At the end of the bar, apart from the tabs, "Finish review"
approves every document still open in this review and closes it
(`reviewlib.finish`), leaving as it is a document a newer review lists or took
over; its hint says that nothing can be changed after, and it is off while
Compass works on a send. A closed review says "Review finished: closed,
read-only" in the bar and in the state line, and has Finish review, Approve
this document and Needs changes off. The state line at the start of the row is
a green dot titled "Ready for you" while Compass is idle and "Compass is working" with a spinner
while it works. A closed review whose human asked for changes says
"Compass is preparing the next version" with a spinner until a later request
lists the same documents, then "Next version is ready" with a link to that
review; the page polls its own address and moves there when it sees the change.

A page whose questions (`data-answer-id` fieldsets) have no answer keeps Approve this
document off, and keeps Finish review off while any document holds one. A line
names the count ("Answer the N open questions first.") with a link to the first
question; the page reports its open questions to the bar by `compass-questions`, and the
link sends `compass-question-go` to the page. The service refuses an approval or a finish
that arrives with an open question (409), so a stale page cannot bypass the rule. Needs
changes stays available.

A page's frame is sandboxed (`PAGE_SANDBOX`), so the page runs in an origin of
its own and cannot answer the review, edit a record or start an editor. The
note layer's calls go through the bar (`RELAY_SCRIPT`): the page posts each
message to the bar by `postMessage`, the bar checks its frame, its channel key
and its type, makes the call, and posts back what the service answered and what
the page's event stream sends. The messages are those the Obsidian panel
exchanges with its frame. A page holds what it posts until the bar says it
relays, and says it is not saved when no bar does. The bar makes a post that was
not stored again after growing waits, until it is stored or the page writes
something newer in its place; a changed page loads again only then, and words that
the service goes on refusing are told in the page. A page's script changes the
document on screen only from the page on screen.

The "Waiting on you" list, the next version and every move link another review
through the bar's own address with `?go=<id>`, which the service answers to a
browser's navigation only, so a bar holds no token but its
own.

A bar address that ends in `#first-question` takes the human to the first open
question of the review, on its first page that holds one, once every page says it
listens; with none open the review opens at its top. A review with a page that
says it started its change tour opens at its top too, where the tour runs. The links
of the "Waiting on you" list end in it, and so does the link of the top line that
says which review this one waits behind.

A review that is a page to read (`reviewlib.is_read_only`, `compass review
--read-only`) has a bar of its own, drawn by `bar_html(..., read_only=True)`: the
review's title on a line of its own, the tabs and a state line that reads "To
read: nothing to answer". It has no Approve this document, Needs changes,
Finish review, Edit here or note box and loads no note layer; its one control,
Close, posts to the service's `close` route, which writes `<id>.closed`. The
bar keeps the slide controls of a deck page, the "Waiting on you" list and the
`live` request below.

A page also keeps one request to the service's `live` route open, naming itself
with a random page id that a reload keeps (`FOLLOW_SCRIPT`). The service tells a live page, in the
answer to that request, the address of a review that opened for the same
documents or after the page's review closed, and the page moves there with
`location.replace`, so one tab follows the human from review to review. A page
holding unsaved "Edit here" text stays and shows "A new review is waiting" with
a link. The same request carries the news of the bar: the page reads its bar
once when its review changed, and patches the list of other reviews waiting on
the human from the difference the answer holds. Nothing in the page repeats on a
timer while the request is up. A hidden tab reads nothing until its return; the
request stays open while hidden, so a tab in the background still moves to the
next review and counts the reviews waiting in its title. A request that fails is
sent again, hidden or not, after a pause that doubles from 1 to 30 seconds.

The browser is configured for a document when the document sits below a
`.compass` vault and the machine has a browser (`find_browser`), whatever
`review_editor` says. The request's `file` is relative to the vault. Delivering
a review starts the service when none answers; the review's address opens in the
browser only when no live page of the project took it (`reviewserve.arrive`).
"""

import hashlib
import html
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path, PurePosixPath, PureWindowsPath

import launchguard
import reviewlib
import vaultlib
from review_surfaces import vscode

ICON_SVG_DIR = Path(__file__).resolve().parent.parent / "icons" / "svg"
ICON_SHAPES = re.compile(r"<(?:path|circle|rect|line|polyline|polygon|ellipse)\b[^>]*/>")


def icon_svg(file_name):
    """The shipped icon `file_name` (a Lucide svg under icons/svg) as inline
    markup sized to the text, hidden from screen readers; "" when the file is
    missing, so the control keeps its accessible name alone."""
    try:
        text = (ICON_SVG_DIR / file_name).read_text(encoding="utf-8")
    except OSError:
        return ""
    shapes = "".join(ICON_SHAPES.findall(text))
    return ('<svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" '
            'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
            f'{shapes}</svg>')

NAME = "web"
label = "Browser"
TITLE_BYTES = 256 * 1024
TITLE_CHARS = 200
UNTITLED_QUESTION = "Approve this, or ask for changes?"
STATE_WORDS = {
    "open": "Ready for you",
    "working": "Compass is working on your send.",
    "closed": "Review finished: closed, read-only",
    "preparing": "Compass is preparing the next version",
    "ready": "Next version is ready",
    "saved": "Answer saved. Waiting for Compass to take it.",
    "acting": "Compass took your answer and is acting on it.",
    "to_read": "To read: nothing to answer",
}
UNTITLED_READING = "A page to read"
CLOSE_LABEL = "Close"
CLOSE_HINT = "Closes this page. Nothing is answered."
NEXT_LINK_WORDS = "Open the next version"
WAITING_HEAD = "Waiting on you"
# The end of a bar address that opens the review at its first open question.
LANDING = "#first-question"
# The reviews of the waiting list a bar shows before it is asked for more.
WAITING_SHOWN = 20
WAITING_MORE = "Show more"
WAITING_WORDS = "A new review is waiting "
WAITING_LINK = "Open it"
ACTIVITY_CHARS = 300
VERDICT_WORDS = {"approved": "You approved this document", "changes": "You asked for changes"}
APPROVE_LABEL = "Approve this document"
CHANGES_LABEL = "Needs changes"
ANSWER_HINT = "The review stays open: you can keep adding notes or change your answer."
EDIT_LABEL = "Edit here"
FINISH_LABEL = "Finish review"
OPEN_GO_WORDS = "Go to the first"
# What the review service shows in place of a page whose files it cannot read in time.
UNREACHABLE_WORDS = {
    "title": "This folder does not answer",
    "text": "Compass cannot read the files of this project now. The disk may be slow or asleep. "
            "This page loads again by itself.",
}
FINISH_HINT = "Approves anything not yet answered and closes the review. Nothing can be changed after."
HOST_INSET_BOTTOM_PX = 72
# What a review's page may do, on its frame and on the page's own answer: run its scripts and open
# its source links in tabs of their own. With no `allow-same-origin` the page's origin is its own, so
# its script reaches neither the bar nor the service.
PAGE_SANDBOX = "allow-scripts allow-popups allow-popups-to-escape-sandbox"
# What the bar's frame passes on to that origin, for the videos of a page.
PAGE_ALLOW = "autoplay *; fullscreen *"
_HTML_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
LAYER_DIR = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review"
_WIDGET_TYPE_NAME = re.compile(r'\{\s*name:\s*"([a-z][a-z0-9-]*)"\s*,\s*fields:')


def script_text(source):
    """`source` safe to sit inside a script element: no closing script tag and
    no comment opener is left in it."""
    return re.sub(r"<!--", r"<\\!--", re.sub(r"</(script)", r"<\\/\1", source, flags=re.IGNORECASE))


_TYPES_SEEN = {}
_TYPES_TIMEOUT_S = 5
_TYPES_PROBE = """
const dir = process.argv[1];
const layer = require(dir + "/notes.js");
const registry = layer.createWidgetRegistry();
for (const entry of require(dir + "/widgets/index.js").builtIns) registry.register(entry.type, entry.factory);
process.stdout.write(JSON.stringify(registry.types()));
"""


def registry_types():
    """The widget types the layer's registry holds once the built-in widgets are
    registered, asked of the registry itself by running the layer under Node.
    `None` when Node is missing or the run fails; a failed run is remembered for
    the same files, so a slow or broken Node is not started again."""
    try:
        stamp = tuple(p.stat().st_mtime_ns for p in (LAYER_DIR / "notes.js", LAYER_DIR / "widgets" / "index.js"))
    except OSError:
        return None
    if stamp in _TYPES_SEEN:
        return _TYPES_SEEN[stamp]
    node = shutil.which("node")
    if not node:
        return None
    try:
        done = subprocess.run([node, "-e", _TYPES_PROBE, str(LAYER_DIR)], capture_output=True,
                              text=True, encoding="utf-8", timeout=_TYPES_TIMEOUT_S)
        names = json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        names = None
    if not (isinstance(names, list) and all(isinstance(n, str) for n in names)):
        names = None
    _TYPES_SEEN[stamp] = names
    return names


def widget_layer():
    """The script text of the review layer and its built-in widgets, which the
    bar loads, and the names of the widget types the layer's registry holds
    with them, in registration order. The bar's script sets the list again from
    the registry in the page. `("", [])` when the files cannot be read."""
    try:
        layer = (LAYER_DIR / "notes.js").read_text(encoding="utf-8")
        widgets = (LAYER_DIR / "widgets" / "index.js").read_text(encoding="utf-8")
    except OSError:
        return "", []
    names = registry_types()
    if names is None:
        names = []
        for name in _WIDGET_TYPE_NAME.findall(widgets):
            if name not in names:
                names.append(name)
    return script_text(layer) + "\n" + script_text(widgets), names

DECK_NAV = (
    '<div class="deck-nav" hidden>'
    f'<button type="button" class="icon-only" data-deck="previous" aria-label="Previous slide" title="Previous slide">{icon_svg("chevron-left.svg")}</button>'
    '<span class="deck-count" aria-live="polite"></span>'
    f'<button type="button" class="icon-only" data-deck="next" aria-label="Next slide" title="Next slide">{icon_svg("chevron-right.svg")}</button>'
    f'<button type="button" class="icon-only" data-deck="since" aria-pressed="false" aria-label="What changed since your last review" title="What changed since your last review" hidden>{icon_svg("git-compare.svg")}</button>'
    '</div>')

BAND_STYLE = """
.review-band { position: fixed; top: 0; left: 0; right: 0; height: 5px; overflow: hidden; z-index: 10;
  pointer-events: none; background-color: #3a66c4; background-color: color-mix(in srgb, #3a66c4 30%, transparent);
  background-image: linear-gradient(90deg, transparent 0, #3a66c4 35%, #9dc0ff 50%, #3a66c4 65%, transparent 100%);
  background-size: 40% 100%; background-repeat: no-repeat; background-position: 50% 0;
  box-shadow: 0 0 12px #6c9bff; animation: review-sweep 1.8s ease-in-out 3; }
.review-band span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0);
  white-space: nowrap; }
@keyframes review-sweep { from { background-position: -100% 0; } to { background-position: 200% 0; } }
@media (prefers-reduced-motion: reduce) {
  .review-band, .review-state[data-state=working]::before, .review-state[data-state=preparing]::before,
  .review-state[data-state=acting]::before {
    animation: none; }
}
"""

BAR_STYLE = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body { display: flex; flex-direction: column; background: #0e1116; color: #e6e9ef;
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
.top { display: flex; flex-wrap: wrap; align-items: center; gap: 0 10px; padding-left: 12px;
  background: #151a22; border-bottom: 1px solid #262e3a; }
[role=tablist] { flex: 0 1 auto; align-self: flex-end; min-width: 0; display: flex; gap: 4px;
  padding: 8px 0 0; overflow-x: auto; }
.top .review-title { flex-basis: 100%; min-width: 0; margin: 0; padding: 8px 12px 0 0; background: none;
  border: 0; color: #ffffff; font-size: 17px; font-weight: 600; line-height: 1.3; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; }
.top .spacer { flex: 1 1 0; }
.top .project { flex: 0 0 auto; margin: 0; padding: 2px 8px; border: 1px solid #3a4558; border-radius: 4px;
  color: #cfd6e2; font-size: 12px; font-weight: 600; white-space: nowrap; }
.deck-nav { display: flex; align-items: center; gap: 4px; }
.deck-nav[hidden] { display: none; }
.deck-nav .deck-count { color: #aab3c2; font-size: 12px; white-space: nowrap; }
.deck-nav .deck-count:empty { display: none; }
.deck-nav [aria-pressed=true] { background: #1d2a44; border-color: #3a66c4; color: #9dc0ff; }
.finish { display: flex; align-items: center; gap: 8px; padding: 6px 12px;
  border-left: 1px solid #323c4b; }
.finish .done-note, .finish .finish-hint { margin: 0; color: #aab3c2; font-size: 12px; text-align: right; }
.finish .done-note:empty { display: none; }
.finish .finished { margin: 0; color: #6fd39b; font-weight: 600; }
button[data-action=done] { background: #5b3aa8; border-color: #7d5bd0; color: #ffffff; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
.ico { width: 18px; height: 18px; display: block; }
button.icon-only { padding: 6px; line-height: 0; }
[role=tab] { background: transparent; color: #aab3c2; border: 1px solid transparent;
  border-bottom: none; border-radius: 8px 8px 0 0; padding: 8px 14px; font: inherit;
  cursor: pointer; white-space: nowrap; }
[role=tab][aria-selected=true] { background: #0e1116; color: #ffffff; border-color: #262e3a; }
[role=tab]:focus-visible, button:focus-visible, textarea:focus-visible { outline: 2px solid #7aa7ff;
  outline-offset: 2px; }
[role=tabpanel] { flex: 1; display: flex; flex-direction: column; min-height: 0; }
[role=tabpanel][hidden] { display: none; }
.stage { flex: 1; min-height: 0; display: flex; position: relative; }
.stage iframe { flex: 1; border: 0; background: #ffffff; }
.decision { margin: auto; max-width: 42rem; padding: 32px; text-align: center; }
.decision .callout { display: inline-block; padding: 2px 12px; border-radius: 999px;
  background: #1d2a44; color: #9dc0ff; font-size: 13px; letter-spacing: .04em; text-transform: uppercase; }
.decision .question { margin: 16px 0 0; font-size: 26px; line-height: 1.3; }
.decision .record { margin: 12px 0 0; color: #8d97a8; }
.controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 6px 10px;
  background: #151a22; border-top: 1px solid #262e3a; }
.controls label { flex: 1 1 18rem; display: flex; flex-direction: column; gap: 4px; color: #aab3c2;
  font-size: 13px; }
.controls textarea { min-height: 0; height: 30px; padding: 4px 8px !important; line-height: 20px; resize: vertical; background: #0e1116; color: #e6e9ef;
  border: 1px solid #323c4b; border-radius: 8px; padding: 8px 10px; font: inherit; }
button { font: inherit; font-size: 13px; border-radius: 6px; padding: 5px 10px; cursor: pointer;
  border: 1px solid #323c4b; background: #1b212b; color: #e6e9ef; }
.answer { display: flex; gap: 6px; }
.answer .buttons { display: flex; flex-wrap: wrap; gap: 8px; }
.answer .hint { margin: 0; color: #8d97a8; font-size: 12px; }
button[data-action=approve] { background: #1f6f43; border-color: #2a8f58; color: #ffffff; }
button[data-action=changes] { background: #8a5a14; border-color: #b0771d; color: #ffffff; }
button:disabled { opacity: .55; cursor: default; }
.state { flex-basis: 100%; margin: 0; padding: 10px 14px; border-radius: 8px; font-size: 16px;
  font-weight: 600; color: #aab3c2; background: #1b212b; border: 1px solid #323c4b; }
.state:empty { display: none; }
.state[data-phase=sending] { color: #9dc0ff; background: #1d2a44; border-color: #3a66c4; }
.state[data-phase=failed] { color: #ff9a9a; background: #3a1a1a; border-color: #8a3a3a; }
.state[data-phase=sent][data-verdict=approved] { color: #6fd39b; background: #12301f; border-color: #2a8f58; }
.state[data-phase=sent][data-verdict=changes] { color: #f0b45a; background: #3a2a10; border-color: #b0771d; }
.aside { flex-basis: 100%; margin: 0; color: #aab3c2; font-size: 13px; }
.aside:empty { display: none; }
.open-questions { flex-basis: 100%; margin: 0; padding: 8px 14px; border-radius: 8px; font-size: 15px;
  color: #f0b45a; background: #3a2a10; border: 1px solid #b0771d; }
.open-questions[hidden], .open-questions-all[hidden] { display: none; }
.open-questions a, .open-questions-all a { color: inherit; font-weight: 600; }
.finish .open-questions-all { margin: 0; color: #f0b45a; font-size: 12px; text-align: right; }
button.edit-here { display: inline-flex; align-items: center; gap: 6px; }
.editor { display: flex; flex-direction: column; min-width: 0; min-height: 0; background: #151a22;
  border-left: 1px solid #262e3a; }
.editor[hidden] { display: none; }
.editor label { flex: 1; display: flex; min-height: 0; }
.editor textarea { flex: 1; width: 100%; min-height: 12rem; resize: none; padding: 12px; background: #0e1116;
  color: #e6e9ef; border: 0; font: 13px/1.5 ui-monospace, Consolas, monospace; white-space: pre-wrap;
  overflow: auto; tab-size: 2; }
.editor-panes { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.editor-preview { flex: 1; min-height: 12rem; overflow: auto; padding: 12px 16px; background: #151a22;
  border-top: 1px solid #262e3a; color: #e6e9ef; font: 14px/1.55 system-ui, sans-serif; overflow-wrap: anywhere; }
@media (min-width: 1500px) {
  .editor-panes { flex-direction: row; }
  .editor-preview { border-top: 0; border-left: 1px solid #262e3a; }
}
.editor-preview:empty { display: none; }
.editor-preview > :first-child { margin-top: 0; }
.editor-preview h1, .editor-preview h2, .editor-preview h3, .editor-preview h4, .editor-preview h5,
.editor-preview h6 { margin: 1em 0 .4em; line-height: 1.25; }
.editor-preview h1 { font-size: 1.6em; }
.editor-preview h2 { font-size: 1.35em; }
.editor-preview h3 { font-size: 1.15em; }
.editor-preview p, .editor-preview ul, .editor-preview ol, .editor-preview pre, .editor-preview table,
.editor-preview blockquote, .editor-preview details { margin: .6em 0; }
.editor-preview ul, .editor-preview ol { padding-left: 1.6em; }
.editor-preview code { padding: 1px 5px; border-radius: 4px; background: #232b38;
  font: 13px ui-monospace, Consolas, monospace; }
.editor-preview pre { padding: 10px 12px; overflow: auto; border-radius: 6px; background: #0e1116; }
.editor-preview pre code { padding: 0; background: none; white-space: pre; }
.editor-preview a { color: #9dc0ff; }
.editor-preview blockquote { padding: 2px 12px; border-left: 3px solid #3a4658; color: #c4ccd8; }
.editor-preview .callout { margin: .6em 0; padding: 8px 12px; border-left: 3px solid #3a66c4; border-radius: 4px;
  background: #1d2a44; }
.editor-preview .callout-title { margin: 0 0 .3em; }
.editor-preview .wikilink { color: #b9a6ff; }
.editor-preview .image { color: #aab3c2; font-style: italic; }
.editor-preview table { border-collapse: collapse; }
.editor-preview th, .editor-preview td { padding: 4px 10px; border: 1px solid #323c4b; }
.editor-preview th { background: #1b212b; }
.editor-preview hr { border: 0; border-top: 1px solid #323c4b; }
.editor-preview summary { cursor: pointer; color: #aab3c2; }
.editor-preview .preview-note { padding: 6px 10px; border-radius: 6px; background: #3a2a10; color: #f0b45a; }
.editor-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 6px 10px;
  border-top: 1px solid #262e3a; }
.editor-state { flex: 1 1 14rem; margin: 0; color: #aab3c2; font-size: 13px; }
.editor-state:empty { display: none; }
.editor-state[data-phase=saved] { color: #6fd39b; }
.editor-state[data-phase=sending] { color: #9dc0ff; }
.editor-state[data-phase=failed] { color: #ff9a9a; }
[role=tabpanel][data-editing] { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr) auto; }
[role=tabpanel][data-editing][hidden] { display: none; }
[data-editing] .stage { grid-column: 1; grid-row: 1; }
[data-editing] .controls { grid-column: 1; grid-row: 2; }
[data-editing] .editor { grid-column: 2; grid-row: 1 / span 2; }
button[data-sent] { opacity: .55; cursor: default; box-shadow: inset 0 0 0 2px #ffffff55; }
.review-state { flex: 0 1 auto; min-width: 0; max-width: 40%; margin: 0; padding: 4px 10px;
  border-radius: 999px; font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; }
.review-state[data-state=open] { flex: none; width: 12px; height: 12px; padding: 0; border-radius: 50%;
  color: #3ccf7f; background: #3ccf7f; box-shadow: 0 0 0 3px #12301f; text-indent: 100%; }
.review-state[data-state=working] { color: #9dc0ff; background: #1d2a44; }
.review-state[data-state=preparing] { color: #9dc0ff; background: #1d2a44; }
.review-state[data-state=saved] { color: #ffd166; background: #3a3014; }
.review-state[data-state=acting] { color: #9dc0ff; background: #1d2a44; }
.review-state[data-state=ready] { color: #6fd39b; background: #12301f; }
.review-state[data-state=closed] { color: #ffb4b4; background: #3a1a1a; }
.review-state[data-state=stopped], .review-state[data-state=handed_off], .review-state[data-state=unheard] {
  color: #ffd166; background: #3a3014; max-width: 70%; max-height: 4.2em; overflow-y: auto;
  border-radius: 10px; white-space: normal; }
.review-state[data-state=to_read] { color: #b9e8d3; background: #12302a; }
button[data-action=close] { display: inline-flex; align-items: center; gap: 6px; }
.review-state[data-state=working]::before, .review-state[data-state=preparing]::before,
.review-state[data-state=acting]::before {
  content: ""; display: inline-block; width: .85em; height: .85em; margin-right: .6em;
  vertical-align: -.1em; border: 2px solid currentColor; border-right-color: transparent;
  border-radius: 50%; animation: review-spin .9s linear 6; }
@keyframes review-spin { to { transform: rotate(360deg); } }
.review-state a { margin-left: 12px; color: inherit; text-decoration: underline; }
.review-waiting { margin: 0; padding: 6px 12px; background: #1d2a44; color: #dbe6ff; font-size: 13px; }
.review-waiting a { margin-left: 8px; color: inherit; text-decoration: underline; }
.waiting-on-you { flex: 0 0 auto; max-height: 30vh; overflow-y: auto; padding: 6px 12px; background: #2a2414;
  border-bottom: 1px solid #5a4a1c; color: #f3e3b0; font-size: 13px; }
.waiting-on-you[hidden] { display: none; }
.waiting-on-you p { margin: 0 0 2px; font-weight: 600; }
.waiting-on-you ul { margin: 0; padding-left: 18px; }
.waiting-on-you a { color: inherit; text-decoration: underline; }
""" + BAND_STYLE + f"""
:root {{ --host-inset-bottom: 0px; }}
html.in-claude-app {{ --host-inset-bottom: {HOST_INSET_BOTTOM_PX}px; }}
body {{ padding-bottom: var(--host-inset-bottom); }}
"""

PREVIEW_SCRIPT = r"""
  var PREVIEW_LIMIT = 200000;
  var LINE_LIMIT = 4000;
  var PREVIEW_PAUSE_MS = 150;
  var TABLE_COLUMNS = 40;
  var TABLE_ROWS = 1000;
  var PUNCTUATION = "\\`*_{}[]()#+-.!|~<>&\"'";
  var ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
  var HEADING = /^\s{0,3}(#{1,6})\s+(.*)$/;
  var FENCE = /^\s{0,3}(`{3,}|~{3,})/;
  var QUOTE = /^\s{0,3}>/;
  var QUOTE_MARK = /^\s{0,3}>\s?/;
  function esc(text) {
    return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function isWord(ch) { return ch !== "" && /[A-Za-z0-9]/.test(ch); }
  function linkAddress(raw) {
    var first = raw.trim().split(/\s/)[0];
    return /^(https?:\/\/|mailto:)\S+$/i.test(first) || /^#\S*$/.test(first) ? first : "";
  }
  function inline(text, depth, noLinks) {
    if (text.length > LINE_LIMIT || depth > 3) return esc(text);
    var out = "";
    var run = "";
    var i = 0;
    var n = text.length;
    var gone = {};
    function put(html) {
      if (run) { out += esc(run); run = ""; }
      out += html;
    }
    function find(needle, from) {
      if (gone[needle]) return -1;
      var at = text.indexOf(needle, from);
      if (at < 0) gone[needle] = true;
      return at;
    }
    function linkAt(start) {
      var close = find("]", start + 1);
      if (close < 0 || text.charAt(close + 1) !== "(") return null;
      var end = find(")", close + 2);
      if (end < 0) return null;
      return { label: text.slice(start + 1, close), url: text.slice(close + 2, end), end: end + 1 };
    }
    while (i < n) {
      var c = text.charAt(i);
      var next = text.charAt(i + 1);
      var found;
      if (c === "\\" && next !== "" && PUNCTUATION.indexOf(next) >= 0) { run += next; i += 2; continue; }
      if (c === "`") {
        var k = 1;
        while (text.charAt(i + k) === "`") k++;
        var ticks = text.slice(i, i + k);
        var stop = find(ticks, i + k);
        if (stop > i + k) { put("<code>" + esc(text.slice(i + k, stop).trim()) + "</code>"); i = stop + k; continue; }
        run += ticks;
        i += k;
        continue;
      }
      if (c === "!" && next === "[") {
        found = linkAt(i + 1);
        if (found) { put('<span class="image">' + esc("[image: " + found.label + "]") + "</span>"); i = found.end; continue; }
      }
      if (c === "[") {
        if (next === "[") {
          var shut = find("]]", i + 2);
          if (shut > 0) { put('<span class="wikilink">' + esc(text.slice(i, shut + 2)) + "</span>"); i = shut + 2; continue; }
        }
        found = noLinks ? null : linkAt(i);
        if (found) {
          var label = inline(found.label, depth + 1, true) || esc(found.url);
          var address = linkAddress(found.url);
          put(address ? '<a href="' + esc(address) + '" rel="noopener noreferrer" target="_blank">' + label + "</a>" : label);
          i = found.end;
          continue;
        }
      }
      if (c === "*" || c === "_" || c === "~") {
        var mark = c + c;
        var intraword = c === "_" && isWord(text.charAt(i - 1));
        if (next === c) {
          var shutTwo = intraword ? -1 : find(mark, i + 2);
          if (shutTwo > i + 2) {
            var tag = c === "~" ? "del" : "strong";
            put("<" + tag + ">" + inline(text.slice(i + 2, shutTwo), depth + 1, noLinks) + "</" + tag + ">");
            i = shutTwo + 2;
            continue;
          }
        } else if (c !== "~" && !intraword && !/\s/.test(next)) {
          var shutOne = find(c, i + 1);
          if (shutOne > i + 1 && !/\s/.test(text.charAt(shutOne - 1)) && !(c === "_" && isWord(text.charAt(shutOne + 1)))) {
            put("<em>" + inline(text.slice(i + 1, shutOne), depth + 1, noLinks) + "</em>");
            i = shutOne + 1;
            continue;
          }
        }
      }
      run += c;
      i++;
    }
    put("");
    return out;
  }
  function cellsOf(line) {
    var s = line.trim().replace(/\\\|/g, "\u0001");
    if (s.charAt(0) === "|") s = s.slice(1);
    if (s.charAt(s.length - 1) === "|") s = s.slice(0, -1);
    return s.split("|").map(function (cell) { return cell.replace(/\u0001/g, "|").trim(); });
  }
  function isSeparator(line) {
    if (line.indexOf("-") < 0) return false;
    return cellsOf(line).every(function (cell) { return /^:?-+:?$/.test(cell); });
  }
  function tableAt(lines, p) {
    return p + 1 < lines.length && lines[p].indexOf("|") >= 0 && isSeparator(lines[p + 1]) &&
      cellsOf(lines[p]).length === cellsOf(lines[p + 1]).length;
  }
  function isRule(line) {
    var s = line.replace(/\s+/g, "");
    return s.length >= 3 && /^([-*_])\1+$/.test(s);
  }
  function startsBlock(line, depth) {
    return FENCE.test(line) || HEADING.test(line) || isRule(line) || (depth < 5 && QUOTE.test(line)) || ITEM.test(line);
  }
  function nest(items, k, base, level) {
    var ordered = items[k].ordered;
    var tag = ordered ? "ol" : "ul";
    var html = "<" + tag + ">";
    while (k < items.length && items[k].indent >= base && !(items[k].indent === base && items[k].ordered !== ordered)) {
      var item = items[k];
      var li = "<li>" + inline(item.text, 0, false);
      k++;
      if (level < 6 && k < items.length && items[k].indent > item.indent) {
        var inner = nest(items, k, items[k].indent, level + 1);
        li += inner.html;
        k = inner.next;
      }
      html += li + "</li>";
    }
    return { html: html + "</" + tag + ">", next: k };
  }
  function listAt(lines, p, depth) {
    var items = [];
    var n = lines.length;
    while (p < n) {
      var m = ITEM.exec(lines[p]);
      if (m) {
        items.push({ indent: m[1].replace(/\t/g, "    ").length, ordered: /\d/.test(m[2].charAt(0)), text: m[3] });
        p++;
      } else if (lines[p].trim() && items.length && !startsBlock(lines[p], depth)) {
        items[items.length - 1].text += " " + lines[p].trim();
        p++;
      } else if (!lines[p].trim()) {
        var q = p;
        while (q < n && !lines[q].trim()) q++;
        if (q < n && ITEM.test(lines[q])) p = q; else break;
      } else break;
    }
    var html = "";
    var k = 0;
    while (k < items.length) {
      var part = nest(items, k, items[k].indent, 0);
      html += part.html;
      k = part.next;
    }
    return { html: html, next: p };
  }
  function blocks(lines, depth) {
    var out = "";
    var p = 0;
    var n = lines.length;
    while (p < n) {
      var line = lines[p];
      if (!line.trim()) { p++; continue; }
      var fence = FENCE.exec(line);
      if (fence) {
        var code = [];
        var mark = fence[1];
        p++;
        while (p < n) {
          var shut = lines[p].trim();
          if (shut.length >= mark.length && shut.charAt(0) === mark.charAt(0) && shut.split(mark.charAt(0)).join("") === "") break;
          code.push(lines[p]);
          p++;
        }
        p++;
        out += "<pre><code>" + esc(code.join("\n")) + "</code></pre>";
        continue;
      }
      var heading = HEADING.exec(line);
      if (heading) {
        var title = heading[2].trim();
        var cut = title.length;
        while (cut > 0 && title.charAt(cut - 1) === "#") cut--;
        if (cut < title.length && (cut === 0 || /\s/.test(title.charAt(cut - 1)))) title = title.slice(0, cut).trim();
        out += "<h" + heading[1].length + ">" + inline(title, 0, false) + "</h" + heading[1].length + ">";
        p++;
        continue;
      }
      if (isRule(line)) { out += "<hr>"; p++; continue; }
      if (depth < 5 && QUOTE.test(line)) {
        var inner = [];
        while (p < n && QUOTE.test(lines[p])) { inner.push(lines[p].replace(QUOTE_MARK, "")); p++; }
        var callout = /^\[!([A-Za-z-]+)\][+-]?\s*(.*)$/.exec(inner[0]);
        if (callout) {
          out += '<div class="callout"><p class="callout-title"><strong>' + esc(callout[1]) + "</strong>" +
            (callout[2] ? " " + inline(callout[2], 0, false) : "") + "</p>" + blocks(inner.slice(1), depth + 1) + "</div>";
        } else {
          out += "<blockquote>" + blocks(inner, depth + 1) + "</blockquote>";
        }
        continue;
      }
      if (ITEM.test(line)) {
        var list = listAt(lines, p, depth);
        out += list.html;
        p = list.next;
        continue;
      }
      if (tableAt(lines, p)) {
        var head = cellsOf(line).slice(0, TABLE_COLUMNS);
        var rows = "";
        var shownRows = 0;
        var skipped = 0;
        p += 2;
        while (p < n && lines[p].trim() && lines[p].indexOf("|") >= 0) {
          if (shownRows < TABLE_ROWS) {
            var cells = cellsOf(lines[p]);
            rows += "<tr>";
            for (var c = 0; c < head.length; c++) rows += "<td>" + inline(cells[c] || "", 1, false) + "</td>";
            rows += "</tr>";
            shownRows++;
          } else skipped++;
          p++;
        }
        out += "<table><thead><tr>" + head.map(function (cell) { return "<th>" + inline(cell, 1, false) + "</th>"; }).join("") +
          "</tr></thead><tbody>" + rows + "</tbody></table>" +
          (skipped ? '<p class="preview-note">' + skipped + " more table rows are not shown in the preview.</p>" : "");
        continue;
      }
      var para = [line];
      p++;
      while (p < n && lines[p].trim() && !startsBlock(lines[p], depth) && !tableAt(lines, p)) { para.push(lines[p]); p++; }
      out += "<p>" + para.map(function (text) { return inline(text, 0, false); }).join("<br>") + "</p>";
    }
    return out;
  }
  function renderPreview(source) {
    var text = String(source);
    var notes = [];
    if (text.length > PREVIEW_LIMIT) {
      notes.push("The preview shows the first " + PREVIEW_LIMIT + " of " + text.length + " characters.");
      text = text.slice(0, PREVIEW_LIMIT);
    }
    var lines = text.replace(/^\ufeff/, "").split(/\r\n|\r|\n/);
    var longLine = false;
    lines = lines.map(function (line) {
      if (line.length <= LINE_LIMIT) return line;
      longLine = true;
      return line.slice(0, LINE_LIMIT);
    });
    if (longLine) notes.push("Lines longer than " + LINE_LIMIT + " characters are cut in the preview.");
    var html = notes.length ? '<p class="preview-note">' + esc(notes.join(" ")) + "</p>" : "";
    if (lines.length && lines[0].trim() === "---") {
      var end = 1;
      while (end < lines.length && lines[end].trim() !== "---" && lines[end].trim() !== "...") end++;
      if (end < lines.length) {
        html += "<details><summary>Frontmatter</summary><pre>" + esc(lines.slice(1, end).join("\n")) + "</pre></details>";
        lines = lines.slice(end + 1);
      }
    }
    return html + blocks(lines, 0);
  }
  var previewTimers = {};
  function previewArea(i) { return panel(i).querySelector(".editor-preview"); }
  function drawPreview(i) {
    var view = previewArea(i);
    var box = recordBox(i);
    if (!view || !box) return;
    try { view.innerHTML = renderPreview(box.value); }
    catch (failure) { view.textContent = "The preview could not be drawn. Your text is unchanged."; }
  }
  function schedulePreview(i) {
    if (!previewArea(i) || typeof setTimeout !== "function") return;
    if (typeof clearTimeout === "function") clearTimeout(previewTimers[i]);
    previewTimers[i] = setTimeout(function () { drawPreview(i); }, PREVIEW_PAUSE_MS);
  }
  tabs.forEach(function (tab) {
    var box = recordBox(tab.getAttribute("data-document"));
    if (box && box.addEventListener) box.addEventListener("input", function () { schedulePreview(tab.getAttribute("data-document")); });
  });
"""

WAITING_SCRIPT = r"""  var waitingList = document.querySelector(".waiting-on-you");
  // A bar that carries the mark of its review (`data-at`) hears of every change from its `live`
  // request, so it looks on no timer.
  function pushed() {
    return Boolean(waitingList && waitingList.getAttribute && waitingList.getAttribute("data-at"));
  }
  // The review of the page, when it waits, counts in the tab title beside the listed ones.
  var own = waitingList && waitingList.getAttribute && waitingList.getAttribute("data-own") ? 1 : 0;
  // The list of other reviews waiting on the human and the tab title's count come from each new
  // copy of the bar.
  function showWaiting(text) {
    var found = /<nav class="waiting-on-you" data-count="(\d+)"([^>]*)>([\s\S]*?)<\/nav>/.exec(text);
    if (!found || !waitingList) return;
    own = / data-own="/.test(found[2]) ? 1 : 0;
    // A pushed bar keeps its list, with what it was asked to show, by difference.
    if (!pushed()) {
      waitingList.innerHTML = found[3];
      waitingList.setAttribute("data-count", found[1]);
      waitingList.hidden = found[1] === "0";
      bindMore();
    }
    var title = /<title>([\s\S]*?)<\/title>/.exec(text);
    if (title) document.title = unescapeText(title[1]);
  }
  // The list holds the newest of the reviews waiting: `__WAITING_SHOWN__`, or as many as the
  // human has asked to see (`asked`).
  var asked = 0;
  // The bar holds no token but its own: a link to another review goes through the bar's `go` route.
  function goTo(review) { return base + "?go=" + encodeURIComponent(review) + "__LANDING__"; }
  function waitingItems() {
    var list = waitingList.getElementsByTagName("ul")[0];
    if (!list) {
      waitingList.appendChild(document.createElement("p"));
      list = document.createElement("ul");
      waitingList.appendChild(list);
    }
    return list;
  }
  function dropWaiting(list, review) {
    var address = goTo(review);
    var links = list.getElementsByTagName("a");
    for (var k = links.length - 1; k >= 0; k--) {
      if (links[k].getAttribute("href") === address) list.removeChild(links[k].parentNode);
    }
  }
  function waitingItem(entry) {
    var item = document.createElement("li");
    var link = document.createElement("a");
    link.setAttribute("href", goTo(entry[0]));
    link.textContent = entry[1];
    item.appendChild(link);
    return item;
  }
  function bindMore() {
    var button = waitingList && waitingList.getElementsByTagName && waitingList.getElementsByTagName("button")[0];
    if (button) button.onclick = showMore;
    return button;
  }
  function showCount(count) {
    var shown = waitingItems().getElementsByTagName("a").length;
    waitingList.getElementsByTagName("p")[0].textContent = "__WAITING_HEAD__ (" + count + ")";
    var button = bindMore();
    if (!button && count > shown) {
      button = document.createElement("button");
      button.setAttribute("type", "button");
      button.textContent = "__WAITING_MORE__";
      button.onclick = showMore;
      waitingList.appendChild(button);
    }
    if (button) button.hidden = count <= shown;
    waitingList.setAttribute("data-count", String(count));
    waitingList.hidden = count === 0;
    var title = String(document.title || "").replace(/^\(\d+ waiting\) /, "");
    var waits = count + own;
    document.title = waits ? "(" + waits + " waiting) " + title : title;
  }
  function showMore() {
    var from = waitingItems().getElementsByTagName("a").length;
    fetch(base + "/waiting?after=" + from, { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      return response.json();
    }).then(function (more) {
      var list = waitingItems();
      more.items.forEach(function (entry) {
        dropWaiting(list, entry[0]);
        list.appendChild(waitingItem(entry));
      });
      asked = list.getElementsByTagName("a").length;
      showCount(more.count);
    }).catch(function () {});
  }
  bindMore();
  // The reviews waiting on the human change by difference: `news` adds and removes links, newest
  // first, and says how many there are.
  scope.compassWaiting = function (news) {
    if (!waitingList || !document.createElement) return;
    var list = waitingItems();
    if (news.reset) { list.textContent = ""; asked = 0; }
    (news.remove || []).forEach(function (review) { dropWaiting(list, review); });
    (news.add || []).slice().reverse().forEach(function (entry) {
      dropWaiting(list, entry[0]);
      list.insertBefore(waitingItem(entry), list.firstChild);
    });
    var links = list.getElementsByTagName("a");
    for (var k = links.length - 1; k >= Math.max(__WAITING_SHOWN__, asked); k--) {
      list.removeChild(links[k].parentNode);
    }
    showCount(typeof news.count === "number" ? news.count : list.getElementsByTagName("a").length);
  };
""".replace("__LANDING__", LANDING).replace("__WAITING_HEAD__", WAITING_HEAD).replace(
    "__WAITING_MORE__", WAITING_MORE).replace("__WAITING_SHOWN__", str(WAITING_SHOWN))

RELAY_SCRIPT = r"""
// The bar's side of its pages' messages. A page runs in an origin of its own and calls nothing on the
// service: the bar posts the note layer's messages for it, opens its event stream and hands it what
// both answer. A page is heard only from its own frame and with that frame's channel key, and only
// the address the bar gave the frame is ever called.
(function () {
  var scope = typeof window !== "undefined" ? window : {};
  if (!scope.addEventListener || typeof document === "undefined") return;
  var RELAYED = ["notes", "draft", "send", "tour", "move-accepted", "answer", "widget"];
  var ANSWERED = ["notes", "answer", "widget"];
  var WRITTEN = { notes: "notes are", answer: "answer is", widget: "answer is" };
  var FIRST_WAIT = 1000;
  var LONGEST_WAIT = 30000;
  var links = [];
  function frames() { return Array.prototype.slice.call(document.querySelectorAll(".stage iframe")); }
  function linkOf(frame) {
    for (var k = 0; k < links.length; k++) if (links[k].frame === frame) return links[k];
    var link = { frame: frame, turn: Promise.resolve(), away: false, written: 0, posting: 0, left: null, asking: null, source: null, instance: null, open: false };
    forget(link);
    links.push(link);
    return link;
  }
  function tell(link, message) {
    if (link.open && link.frame.contentWindow) link.frame.contentWindow.postMessage(message, "*");
  }
  // The box of the page: the service does not answer (`link.away`), or it answers and refuses again and
  // again what the person wrote.
  function notice(link) {
    var kept = link.failed.filter(function (post) { return post.refused && WRITTEN[post.message.type]; })[0];
    if (kept) tell(link, { type: "compass-notice", show: true, words: "Your " + WRITTEN[kept.message.type] +
      " not saved yet. Compass keeps trying. Leave this tab open." });
    else tell(link, { type: "compass-notice", show: link.away });
  }
  function close(link) {
    if (link.source) link.source.close();
    link.source = null;
    if (link.retry) clearTimeout(link.retry);
    link.retry = 0;
    link.refused = 0;
  }
  // The page in the frame is gone: what its frame shows next is told nothing until it asks.
  function leave(link) {
    close(link);
    link.open = false;
    link.instance = null;
    forget(link);
    showWaiting();
  }
  // Of the page in the frame: the newest post of each thing it writes (`newest`, by `placeOf`), the posts
  // that were not stored (`failed`), whether its file changed since it loaded, and whether the person
  // types in one of its fields.
  function forget(link) {
    (link.failed || []).forEach(function (post) { clearTimeout(post.timer); });
    stopAsking(link);
    link.newest = {};
    link.failed = [];
    link.changed = false;
    link.typing = false;
  }
  // Whether the person types in a field of the bar.
  var typingHere = false;
  // The one rule for when a page may give way to its new copy: all it posted is stored, the service
  // answers, and the person types neither on it nor in the bar.
  function mayGo(link) {
    return link.posting === 0 && link.failed.length === 0 && !link.away && !link.typing && !typingHere;
  }
  // The line of the bar that says why a changed page is still the one on screen.
  var waiting = null;
  function showWaiting() {
    var on = links.some(function (link) {
      return link.changed && link.failed.length === 0 && !link.away && (link.typing || typingHere);
    });
    if (on === (waiting !== null)) return;
    if (!on) {
      waiting.remove();
      waiting = null;
      return;
    }
    waiting = document.createElement("p");
    waiting.setAttribute("role", "status");
    waiting.setAttribute("data-new-version", "");
    waiting.setAttribute("style", "position:fixed;left:50%;top:56px;transform:translateX(-50%);z-index:50;margin:0;" +
      "padding:6px 12px;border-radius:8px;background:#1d2a44;color:#9dc0ff;font-size:13px;pointer-events:none");
    waiting.textContent = "New version ready. It loads when you stop typing.";
    document.body.appendChild(waiting);
  }
  function setTyping(link, on) {
    if (link) link.typing = on;
    else typingHere = on;
    if (!on) links.forEach(function (held) { if (held.changed) reloadWhenSaved(held); });
    showWaiting();
  }
  if (scope.CompassNotes && scope.CompassNotes.watchTyping) {
    scope.CompassNotes.watchTyping(document, function (on) { setTyping(null, on); });
    // A page is not told that its field was left for the bar: the field keeps the focus inside its frame.
    document.addEventListener("focusin", function (event) {
      if (event.target && event.target.localName === "iframe") return;
      links.forEach(function (link) { if (link.typing) setTyping(link, false); });
    });
  }
  // How often the page in `frame` wrote something so far, or -1 while something it wrote is on its way: a
  // copy asked for now may be made before that is stored.
  scope.compassWritten = function (frame) {
    var link = linkOf(frame);
    return link.posting > 0 ? -1 : link.written;
  };
  // Asks whether the page in `frame` can be taken away: `go(field)` when it wrote nothing since `written`
  // and `mayGo` allows it, else `stay()`, and the page is told to load again once `mayGo` does. `field` is
  // the one the person has the cursor in, or null. The page takes no more input before it answers, so
  // what it wrote until then has arrived. One that does not answer is judged after a moment.
  scope.compassLeave = function (frame, written, go, stay) {
    var link = linkOf(frame);
    var timer = null;
    function mustStay() { return link.written !== written || !mayGo(link); }
    function end(field) {
      if (link.left !== end) return;
      link.left = null;
      clearTimeout(timer);
      if (!mustStay()) return go(field && typeof field === "object" ? field : null);
      tell(link, { type: "compass-stay" });
      link.changed = true;
      reloadWhenSaved(link);
      stay();
    }
    link.left = end;
    if (mustStay() || !link.open) return end();
    timer = setTimeout(function () { end(); }, 500);
    tell(link, { type: "compass-leave" });
  };
  scope.compassDrop = function (frame) {
    for (var k = links.length - 1; k >= 0; k--) {
      if (links[k].frame !== frame) continue;
      leave(links[k]);
      links.splice(k, 1);
    }
  };
  function lost(status) {
    return status >= 500 || status === 403 || status === 404 || status === 410;
  }
  // The thing a message writes: all the notes of the page, the draft of one note, one answer, or, for
  // any other message, a thing that the next post of any kind takes the place of.
  function placeOf(message) {
    if (message.type === "notes") return "notes";
    if (message.type === "draft") return "draft " + message.note;
    var held = message.type === "answer" ? message : message.type === "widget" ? message.record : null;
    return held && held.id ? "answer " + held.id : "last";
  }
  function isNewest(link, message) { return link.newest[placeOf(message)] === message; }
  // A changed page loads again once `mayGo` allows it. One with a failed post stays until that post is
  // saved or something newer is written in its place.
  function reloadWhenSaved(link) {
    var waited = link.turn;
    waited.then(function () {
      if (link.turn !== waited) reloadWhenSaved(link);
      else if (link.changed && mayGo(link)) {
        link.changed = false;
        tell(link, { type: "compass-reload-now" });
      }
      showWaiting();
    });
  }
  // A browser connects a dropped stream again by itself, and ends one that is refused for good. A
  // refused one is opened again here, later each time, until its page leaves. The browser does not say
  // how it was refused, so the address is asked: one that opens nothing any more is given up.
  function listenAgain(link, served, view) {
    var source = link.source;
    var wait = Math.min(LONGEST_WAIT, FIRST_WAIT * Math.pow(2, link.refused));
    link.refused += 1;
    link.retry = setTimeout(function () {
      link.retry = 0;
      listen(link, served, view);
    }, wait);
    fetch(link.frame.getAttribute("src") + "/events", { cache: "no-store" }).then(function (response) {
      if (response.body) response.body.cancel();
      if ([403, 404, 410].indexOf(response.status) < 0 || link.source !== source) return;
      close(link);
      // The service answers: only a post that is not stored is still a reason for the box of the page.
      link.away = link.failed.length > 0 || link.asking !== null;
      notice(link);
    }, function () {});
  }
  function listen(link, served, view) {
    var dropped = false;
    var asked = [served && "page=" + served, view && "view=" + view].filter(Boolean).join("&");
    var source = new EventSource(link.frame.getAttribute("src") + "/events" + (asked ? "?" + asked : ""));
    link.source = source;
    dropped = link.refused > 0;
    source.onopen = function () {
      link.refused = 0;
      link.away = false;
      notice(link);
      if (dropped) {
        tell(link, { type: "connection", state: "connected" });
        link.failed.slice().forEach(function (post) { if (post.timer) again(link, post); });
      }
      dropped = false;
      if (link.changed) reloadWhenSaved(link);
    };
    source.onerror = function () {
      link.away = true;
      notice(link);
      if (!dropped) tell(link, { type: "connection", state: "reconnecting" });
      dropped = true;
      if (source.readyState === 2 && link.source === source && !link.retry) listenAgain(link, served, view);
    };
    source.onmessage = function (event) {
      var message;
      try { message = JSON.parse(event.data); } catch (e) { return; }
      if (!message || typeof message !== "object") return;
      tell(link, message);
      if (message.type === "page-changed") {
        close(link);
        link.changed = true;
        reloadWhenSaved(link);
      } else if (message.type === "finished") close(link);
    };
  }
  function stopAsking(link) {
    clearTimeout(link.asking);
    link.asking = null;
  }
  // Asks after `wait` whether the service is there again, when no post that is made again will tell.
  function askLater(link, wait) {
    var timer = link.asking = setTimeout(function () {
      if (!link.away) return;
      fetch("/ping", { cache: "no-store" }).then(function (response) { return response.ok; }, function () {
        return false;
      }).then(function (there) {
        if (!link.away || link.asking !== timer) return;
        if (!there) return askLater(link, Math.min(LONGEST_WAIT, wait * 2));
        stopAsking(link);
        link.away = false;
        notice(link);
        if (link.changed) reloadWhenSaved(link);
      });
    }, wait);
  }
  // Notes the outcome of a post. One that was not stored is made again after a wait that doubles, but
  // for a send, which holds no words: the page tells it as failed and the person presses it again. A
  // review that is closed (410) is not asked again.
  function settle(link, post, status) {
    var saved = status >= 200 && status < 300;
    var isSend = post.message.type === "send";
    stopAsking(link);
    link.failed = link.failed.filter(function (held) { return held !== post && isNewest(link, held.message); });
    if (isSend && status >= 500) link.away = link.away && link.failed.length > 0;
    else link.away = status === 0 || lost(status);
    if (isSend && status === 0) askLater(link, FIRST_WAIT);
    if (!saved && !isSend && isNewest(link, post.message)) {
      post.refused = status !== 0 && status !== 410 && post.tries > 0;
      link.failed.push(post);
      if (status !== 410) {
        post.timer = setTimeout(function () { again(link, post); }, Math.min(LONGEST_WAIT, FIRST_WAIT * Math.pow(2, post.tries)));
      }
    }
    notice(link);
    if (link.changed) reloadWhenSaved(link);
  }
  function again(link, post) {
    clearTimeout(post.timer);
    post.timer = null;
    post.tries += 1;
    queue(link, post);
  }
  function post(link, message) {
    link.written += 1;
    link.newest.last = link.newest[placeOf(message)] = message;
    queue(link, { message: message, tries: 0, refused: false, timer: null });
  }
  // The posts of one page follow one another, in the order the page made them. A post made again is
  // left out when the page wrote something newer in its place, or is gone.
  function queue(link, post) {
    var message = post.message;
    var address = link.frame.getAttribute("src") + "/message";
    function failed(error) {
      if (message.type === "send") tell(link, { type: "send-failed", n: message.n, error: error });
    }
    link.posting += 1;
    link.turn = link.turn.then(function () {
      if (post.tries > 0 && !isNewest(link, message)) return null;
      return fetch(address, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(message),
        cache: "no-store",
        referrerPolicy: "no-referrer"
      }).then(function (response) {
        if (!response.ok) {
          settle(link, post, response.status);
          if (message.type !== "send") return null;
          return response.json().catch(function () { return null; }).then(function (refusal) {
            failed(refusal && typeof refusal.error === "string" ? refusal.error : "the service answered " + response.status);
          });
        }
        return response.json().then(function (answer) {
          settle(link, post, response.status);
          if (message.type === "send") tell(link, { type: "send-saved", n: message.n });
          if (message.type === "draft") tell(link, { type: "draft-saved", note: message.note, rev: message.rev });
          if (answer && answer.type === "saved" && ANSWERED.indexOf(message.type) >= 0) tell(link, answer);
        });
      }).catch(function () {
        settle(link, post, 0);
        failed("the review service did not answer");
      });
    }).then(function () { link.posting -= 1; });
  }
  scope.addEventListener("message", function (event) {
    var data = event.data;
    if (!event.source || !data || typeof data !== "object") return;
    var frame = frames().filter(function (held) { return held.contentWindow === event.source; })[0];
    if (!frame) return;
    var key = frame.getAttribute("data-channel");
    if (!key || data.channel !== key) return;
    var link = linkOf(frame);
    if (data.type === "compass-ready") {
      link.open = true;
      tell(link, { type: "compass-relay" });
      if (link.instance === data.instance) return;
      close(link);
      if (link.instance) forget(link);
      link.instance = data.instance;
      link.open = true;
      var served = typeof data.page === "string" && /^[0-9a-f]{64}$/.test(data.page) ? data.page : "";
      var view = typeof data.view === "string" && /^[A-Za-z0-9]{8,40}$/.test(data.view) ? data.view : "";
      if (data.finished !== true) listen(link, served, view);
    } else if (data.type === "compass-bye") leave(link);
    else if (data.type === "compass-left") { if (link.left) link.left(data.field); }
    else if (data.type === "compass-typing") setTyping(link, data.on === true);
    else if (data.type === "compass-post" && data.message && typeof data.message === "object" &&
             RELAYED.indexOf(data.message.type) >= 0) {
      link.open = true;
      post(link, data.message);
    }
  });
  // A page that booted before this script listens is asked to say it is there.
  frames().forEach(function (frame) {
    if (frame.contentWindow) frame.contentWindow.postMessage({ type: "compass-hello" }, "*");
  });
})();
"""

BAR_SCRIPT = r"""
(function () {
  var scope = typeof window !== "undefined" ? window : {};
  var widgets = scope.CompassNotes ? scope.CompassNotes.createWidgetRegistry() : null;
  if (widgets) (scope.CompassWidgets || []).forEach(function (entry) {
    try { widgets.register(entry.type, entry.factory); } catch (e) { console.warn("a widget was not registered", e); }
  });
  scope.compassWidgets = widgets;
  if (typeof navigator !== "undefined" && /Claude\/\d+/.test(navigator.userAgent)) document.documentElement.classList.add("in-claude-app");
  var base = location.pathname.replace(/\/+$/, "");
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role=tab]'));
  var words = { approved: "__VERDICT_APPROVED__", changes: "__VERDICT_CHANGES__" };
  function panel(i) { return document.getElementById("panel-" + i); }
  var closed = document.body.hasAttribute("data-finished");
  var sent = {};
  function say(i, text, phase, verdict) {
    var line = panel(i).querySelector(".state");
    line.textContent = text;
    if (phase) line.setAttribute("data-phase", phase); else line.removeAttribute("data-phase");
    if (verdict) line.setAttribute("data-verdict", verdict); else line.removeAttribute("data-verdict");
  }
  function aside(i, text) { panel(i).querySelector(".aside").textContent = text; }
  function answerButton(i, verdict) {
    return panel(i).querySelector("[data-action=" + (verdict === "approved" ? "approve" : "changes") + "]");
  }
  var openIds = {};
  var heldByQuestions = false;
  var wordsHolder = document.querySelector("[data-open-words]");
  var openWords = wordsHolder ? wordsHolder.getAttribute("data-open-words") : "";
  function openText(count) {
    var words = openWords.replace("{n}", String(count));
    return count === 1 ? words.replace("questions", "question") : words;
  }
  function hasOpen(i) { return (openIds[i] || []).length > 0; }
  function totalOpen() {
    return tabs.reduce(function (sum, tab) { return sum + (openIds[tab.getAttribute("data-document")] || []).length; }, 0);
  }
  function firstOpen() {
    for (var k = 0; k < tabs.length; k++) {
      var at = tabs[k].getAttribute("data-document");
      if (hasOpen(at)) return { document: at, id: openIds[at][0] };
    }
    return null;
  }
  function drawOpenLine(line, count) {
    if (!line) return;
    line.hidden = closed || count === 0;
    line.setAttribute("data-count", String(count));
    var words = line.querySelector(".open-words");
    if (words) words.textContent = count ? openText(count) : "";
  }
  function syncQuestions() {
    var total = totalOpen();
    tabs.forEach(function (tab) {
      var at = tab.getAttribute("data-document");
      var count = (openIds[at] || []).length;
      drawOpenLine(panel(at).querySelector(".open-questions"), count);
      if (!closed) {
        var approve = answerButton(at, "approved");
        if (count > 0) approve.disabled = true;
        else if (approve.hasAttribute("disabled") && approve.getAttribute("data-held-by") === "questions") approve.disabled = false;
        if (count > 0) approve.setAttribute("data-held-by", "questions"); else approve.removeAttribute("data-held-by");
      }
    });
    drawOpenLine(document.querySelector(".open-questions-all"), total);
    var first = firstOpen();
    var link = document.querySelector(".open-questions-all [data-go]");
    if (link && first) link.setAttribute("data-document", first.document);
    if (!doneButton || closed) return;
    if (total > 0) {
      if (!doneButton.disabled) heldByQuestions = true;
      doneButton.disabled = true;
    } else if (heldByQuestions) {
      doneButton.disabled = false;
      heldByQuestions = false;
    }
  }
  function goToQuestion(i) {
    var at = openIds[i] && openIds[i].length ? i : (firstOpen() || {}).document;
    if (at === undefined || !hasOpen(at)) return;
    show(at);
    var frame = panel(at).querySelector(".stage iframe");
    if (!frame) return;
    // A sandboxed frame takes the focus only when its parent gives it.
    if (frame.focus) frame.focus();
    tellPage(frame, { type: "compass-question-go", id: openIds[at][0] });
  }
  // An address that ends in `__LANDING__` moves to the first open question one time, when every
  // page of the review has said it listens (`pageReady` on its frame). A page that says it started
  // its change tour keeps the review where the tour takes it. A press or a key in the bar before
  // that leaves the human where they are.
  var landing = location.hash === "__LANDING__";
  function land() {
    if (!landing) return;
    var first = firstOpen();
    var pages = Array.prototype.slice.call(document.querySelectorAll(".stage iframe"));
    if (first && !pages.every(function (page) { return page.pageReady; })) return;
    landing = false;
    if (first) goToQuestion(first.document);
  }
  ["pointerdown", "keydown"].forEach(function (type) {
    if (document.addEventListener) document.addEventListener(type, function () { landing = false; }, true);
  });
  // The fragment added to the address of an open bar loads nothing, so it lands from here.
  if (scope.addEventListener) scope.addEventListener("hashchange", function () {
    landing = location.hash === "__LANDING__";
    land();
  });
  function busy(i, on) {
    if (closed) return;
    ["approved", "changes"].forEach(function (word) {
      answerButton(i, word).disabled = on || (word === "approved" && hasOpen(i));
    });
  }
  function markSent(i, verdict) {
    sent[i] = verdict;
    ["approved", "changes"].forEach(function (word) {
      var button = answerButton(i, word);
      if (word === verdict) {
        button.setAttribute("data-sent", "true");
        button.setAttribute("aria-disabled", "true");
      } else {
        button.removeAttribute("data-sent");
        button.removeAttribute("aria-disabled");
      }
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll("[role=tabpanel]"), function (section) {
    var line = section.querySelector(".state");
    var held = line.getAttribute("data-verdict");
    if (held && line.getAttribute("data-settled") !== "false") markSent(section.getAttribute("data-document"), held);
  });
  function show(i) {
    tabs.forEach(function (tab) {
      var on = tab.getAttribute("data-document") === String(i);
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
      panel(tab.getAttribute("data-document")).hidden = !on;
    });
    renderDeck();
  }
  var deckNav = document.querySelector(".deck-nav");
  function shownFrame() {
    return document.querySelector("[role=tabpanel]:not([hidden]) .stage iframe");
  }
  function renderDeck() {
    if (!deckNav) return;
    var frame = shownFrame();
    var seen = frame && frame.deckState;
    deckNav.hidden = !seen;
    if (!seen) return;
    deckNav.querySelector(".deck-count").textContent = seen.sinceOpen ? "" : (seen.count || "");
    deckNav.querySelector("[data-deck=previous]").disabled = !!(seen.sinceOpen || seen.first);
    deckNav.querySelector("[data-deck=next]").disabled = !!(!seen.sinceOpen && seen.last);
    var since = deckNav.querySelector("[data-deck=since]");
    since.hidden = !seen.since;
    since.setAttribute("aria-pressed", seen.sinceOpen ? "true" : "false");
  }
  function frameOfWindow(source) {
    var frames = Array.prototype.slice.call(document.querySelectorAll(".stage iframe"));
    for (var k = 0; k < frames.length; k++) if (frames[k].contentWindow === source) return frames[k];
    return null;
  }
  // A message for the page in `frame`. While its new copy loads, the message waits for that copy.
  function tellPage(frame, message) {
    if (frame.queued) frame.queued.push(message);
    else if (frame.contentWindow) frame.contentWindow.postMessage(message, "*");
  }
  // Gives the messages that waited on `old` to the page that loaded in `frame`.
  function handOver(old, frame) {
    var held = old.queued || [];
    old.swapping = false;
    old.queued = null;
    held.forEach(function (message) { tellPage(frame, message); });
  }
  // Opens in the page of `frame` the field the person had the cursor in, with the focus when they had it.
  function giveField(frame, field, focused) {
    if (!field) return;
    if (focused) frame.focus();
    tellPage(frame, { type: "compass-field", field: field, focus: focused });
  }
  // A page that is about to reload asks for it here: the new copy loads in a frame nobody sees and
  // takes the old one's place once it has loaded, so the stage never shows a blank frame. The new
  // frame stays where it was added: a frame moved in the document loads its page again. A page on which
  // something was written meanwhile, or the person types, stays and asks again later (`compassLeave`).
  function swapFrame(old, source) {
    source.postMessage({ type: "compass-reload-ack" }, "*");
    if (old.swapping) return;
    old.swapping = true;
    old.queued = old.queued || [];
    var written = scope.compassWritten ? scope.compassWritten(old) : 0;
    function takeAway(go) {
      function stay() {
        dropNext();
        handOver(old, old);
      }
      if (scope.compassLeave) scope.compassLeave(old, written, go, stay);
      else go();
    }
    function dropNext() {
      if (scope.compassDrop) scope.compassDrop(next);
      if (next.remove) next.remove();
    }
    var next = document.createElement("iframe");
    next.setAttribute("title", old.getAttribute("title") || "");
    // The new copy is held as the old one is, from before it loads.
    ["sandbox", "allow", "data-channel"].forEach(function (name) {
      var value = old.getAttribute(name);
      if (value) next.setAttribute(name, value);
    });
    next.setAttribute("style", "position:absolute;left:0;top:0;width:100%;height:100%;border:0;visibility:hidden");
    var settled = false;
    var timer = setTimeout(function () {
      if (settled) return;
      settled = true;
      takeAway(function (field) {
        var focused = document.activeElement === old;
        dropNext();
        old.swapping = false;
        old.onload = function () {
          old.onload = null;
          if (old.swapping) return;
          handOver(old, old);
          giveField(old, field, focused);
        };
        old.setAttribute("src", old.getAttribute("src"));
      });
    }, 15000);
    next.addEventListener("load", function () {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      takeAway(function (field) {
        var focused = document.activeElement === old;
        next.removeAttribute("style");
        if (scope.compassDrop) scope.compassDrop(old);
        old.remove();
        handOver(old, next);
        renderDeck();
        giveField(next, field, focused);
      });
    });
    next.setAttribute("src", old.getAttribute("src"));
    old.parentNode.appendChild(next);
  }
  function tellFrames(message) {
    Array.prototype.forEach.call(document.querySelectorAll(".stage iframe"), function (frame) {
      if (frame.contentWindow) frame.contentWindow.postMessage(message, "*");
      if (frame.queued) frame.queued.push(message);
    });
  }
  if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("message", function (event) {
    var data = event.data;
    if (data && data.type === "compass-reload") {
      var old = frameOfWindow(event.source);
      if (old) swapFrame(old, event.source);
      return;
    }
    if (data && data.type === "compass-tour") {
      var from = Array.prototype.some.call(document.querySelectorAll(".stage iframe"), function (frame) {
        return frame.contentWindow === event.source;
      });
      // Only the page on screen moves the human to another document.
      var section = from && frameOfWindow(event.source).closest("[role=tabpanel]");
      if (from && !(section && section.hidden)) moveTour(data);
      return;
    }
    if (data && data.type === "compass-questions") {
      Array.prototype.forEach.call(document.querySelectorAll(".stage iframe"), function (frame) {
        if (frame.contentWindow !== event.source || !Array.isArray(data.ids)) return;
        var section = frame.closest ? frame.closest("[role=tabpanel]") : null;
        if (!section) return;
        openIds[section.getAttribute("data-document")] = data.ids.filter(function (id) { return typeof id === "string"; });
        syncQuestions();
      });
      return;
    }
    // A page says it is ready once it has booted, and again when the bar asks for it.
    if (data && data.type === "compass-ready") {
      var ready = frameOfWindow(event.source);
      if (!ready) return;
      ready.pageReady = true;
      if (data.toured === true) landing = false;
      land();
      return;
    }
    if (!data || data.type !== "compass-deck") return;
    Array.prototype.forEach.call(document.querySelectorAll(".stage iframe"), function (frame) {
      if (frame.contentWindow !== event.source) return;
      frame.deckState = data;
      if (!data.hosted) event.source.postMessage({ type: "compass-deck-host" }, "*");
    });
    renderDeck();
  });
  function frameOf(position) {
    var frames = Array.prototype.slice.call(document.querySelectorAll(".stage iframe"));
    for (var k = 0; k < frames.length; k++) {
      var at = /\/r\/[^\/]+\/([0-9]+)\//.exec(frames[k].getAttribute("src") || "");
      if (at && Number(at[1]) === position) return frames[k];
    }
    return null;
  }
  function moveTour(data) {
    if (typeof data.document !== "number") return;
    var frame = frameOf(data.document);
    if (!frame) return;
    var section = frame.closest ? frame.closest("[role=tabpanel]") : null;
    if (section) show(section.getAttribute("data-document"));
    tellPage(frame, { type: "compass-tour-at", order: data.order });
  }
  if (deckNav) {
    Array.prototype.forEach.call(deckNav.querySelectorAll("[data-deck]"), function (button) {
      button.addEventListener("click", function () {
        var frame = shownFrame();
        if (frame && frame.contentWindow) {
          frame.contentWindow.postMessage({ type: "compass-deck-command", command: button.getAttribute("data-deck") }, "*");
        }
      });
    });
  }
  tabs.forEach(function (tab, at) {
    tab.addEventListener("click", function () { show(tab.getAttribute("data-document")); });
    tab.addEventListener("keydown", function (event) {
      var to = event.key === "ArrowRight" ? at + 1 : event.key === "ArrowLeft" ? at - 1 : null;
      if (to === null) return;
      to = (to + tabs.length) % tabs.length;
      show(tabs[to].getAttribute("data-document"));
      tabs[to].focus();
      event.preventDefault();
    });
  });
  function post(tail, body) {
    return fetch(base + "/" + tail, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
      referrerPolicy: "no-referrer"
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (answer) {
        return { status: response.status, answer: answer };
      });
    });
  }
  var doneButton = document.querySelector('[data-action=done]');
  var doneNote = document.querySelector('.done-note');
  function finish() {
    doneButton.disabled = true;
    post("done", {}).then(function (result) {
      if (result.status === 200 || result.status === 410) { reviewClosed(); return; }
      doneButton.disabled = false;
      var why = result.answer && typeof result.answer.error === "string" ? result.answer.error : "";
      doneNote.textContent = result.status === 409 && /open question/.test(why) ? why
        : result.status === 409
        ? "Compass is still working on your send. __FINISH_LABEL__ is ready when Compass is done."
        : "Not finished. Run compass review --serve.";
      syncQuestions();
    }).catch(function () {
      doneButton.disabled = false;
      doneNote.textContent = "Not finished. Run compass review --serve.";
    });
  }
  var banner = document.querySelector(".review-state");
  var band = document.querySelector(".review-band");
  var bandOn = !!band;
  var bandStyled = !!band;
  var pollDelay = 3000;
  var lastBar = null;
  var movable = false;
  // Each look at the bar belongs to one generation; starting a new one (watchSoon) drops the
  // looks of the older one, so one chain of looks runs at a time.
  var pollGeneration = 0;
  // A look is scheduled or running (`looking`), or was put off while the tab was hidden (`paused`).
  var looking = false;
  var paused = false;
  function lookAfter(delay) {
    if (document.hidden) { paused = true; return; }
    var generation = pollGeneration;
    looking = true;
    setTimeout(function () { if (generation === pollGeneration) watch(); }, delay);
  }
  function pollAgain() {
    if (!pushed()) lookAgain();
  }
  // A read of the bar that failed is tried again, further apart each time.
  function lookAgain() {
    lookAfter(pollDelay);
    pollDelay = Math.min(pollDelay * 2, 30000);
  }
  function unescapeText(text) {
    return text.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
      .replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
  }
  function readBanner(text) {
    var found = /<p class="review-state"([^>]*)>([\s\S]*?)<\/p>/.exec(text);
    if (!found) return null;
    var state = /data-state="([^"]*)"/.exec(found[1]);
    var next = /data-next="([^"]*)"/.exec(found[1]);
    return {
      state: state ? state[1] : "",
      next: next ? unescapeText(next[1]) : "",
      text: unescapeText(found[2].replace(/<a[\s\S]*$/, "").trim())
    };
  }
  function showBanner(seen) {
    if (!banner) return;
    banner.setAttribute("data-state", seen.state);
    if (seen.next) banner.setAttribute("data-next", seen.next); else banner.removeAttribute("data-next");
    banner.textContent = seen.text;
    banner.setAttribute("title", seen.text);
    if (seen.next && document.createElement) {
      var link = document.createElement("a");
      link.setAttribute("href", seen.next);
      link.textContent = seen.state === "handed_off" ? "__WAITING_LINK__" : "__NEXT_LINK__";
      banner.appendChild(document.createTextNode(" "));
      banner.appendChild(link);
    }
  }
  function syncBand(seen) {
    var works = seen.state === "working" || seen.state === "preparing";
    if (works && !bandOn) {
      if (!bandStyled && document.createElement && document.head && document.head.appendChild) {
        var sheet = document.createElement("style");
        sheet.textContent = __BAND_STYLE__;
        document.head.appendChild(sheet);
        bandStyled = true;
      }
      if (!band && document.createElement) {
        band = document.createElement("div");
        band.setAttribute("class", "review-band");
        band.setAttribute("role", "status");
        var words = document.createElement("span");
        words.textContent = "Compass is working";
        band.appendChild(words);
      }
      if (band && document.body.insertBefore) {
        document.body.insertBefore(band, document.body.firstChild);
        bandOn = true;
      }
    } else if (!works && bandOn) {
      if (band.remove) band.remove(); else band.hidden = true;
      bandOn = false;
    }
  }
  // After an answer Compass usually starts work at once, so the bar looks again within a second
  // and then at the first interval.
  // A service that pushes tells of that work itself.
  function watchSoon() {
    if (pushed()) return;
    pollDelay = 3000;
    pollGeneration += 1;
    lookAfter(1000);
  }
  function moveTo(next) {
    if (/^\/r\/[^\/]+\/[^\/]+$/.test(next)) location.href = next;
  }
__WAITING_SCRIPT__  // The service's word that this review changed (`live`): read the bar once, or on the tab's
  // return.
  scope.compassChanged = function () {
    pollDelay = 3000;
    pollGeneration += 1;
    lookAfter(0);
  };
  if (document.addEventListener) document.addEventListener("visibilitychange", function () {
    if (document.hidden) {
      if (looking) { pollGeneration += 1; looking = false; paused = true; }
      return;
    }
    if (paused) { paused = false; pollDelay = 3000; pollGeneration += 1; lookAfter(0); }
  });
  function watch() {
    var generation = pollGeneration;
    fetch(base, { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      if (response.status >= 500) throw new Error("not served");
      return response.text();
    }).then(function (text) {
      if (generation !== pollGeneration) return;
      showWaiting(text);
      if (/<body[^>]*data-finished/.test(text) && !document.body.hasAttribute("data-finished")) { reviewClosed(); return; }
      if (lastBar !== null && text !== lastBar) pollDelay = 3000;
      lastBar = text;
      var seen = readBanner(text);
      looking = false;
      if (!seen) { pollAgain(); return; }
      var tag = /<button[^>]*data-action=.done.[^>]*>/.exec(text);
      if (tag && !/\bdisabled\b/.test(tag[0]) && doneButton.disabled && !closed && totalOpen() === 0) {
        doneButton.disabled = false;
        doneNote.textContent = "";
      }
      showBanner(seen);
      syncBand(seen);
      if (seen.state === "ready" && seen.next && movable) { moveTo(seen.next); return; }
      if (seen.state === "closed" || seen.state === "ready") return;
      if (seen.state === "working" || seen.state === "preparing") movable = true;
      pollAgain();
    }).catch(function () { if (generation === pollGeneration) lookAgain(); });
  }
  function failure(i, verdict, result) {
    var status = result ? result.status : 0;
    var why = result && result.answer && result.answer.error ? String(result.answer.error).replace(/[.\s]+$/, "") : "";
    if (status === 409 && /already holds/.test(why)) {
      markSent(i, verdict);
      say(i, words[verdict] + ". Already sent to Compass.", "sent", verdict);
    } else if (status === 409) say(i, "Not sent: " + (why || "Compass already has this answer") + ".", "failed");
    else if (status === 410) {
      closed = true;
      var banner = document.querySelector(".review-state");
      if (banner) {
        banner.setAttribute("data-state", "closed");
        banner.textContent = "__CLOSED_WORDS__";
      }
      ["approved", "changes"].forEach(function (word) { answerButton(i, word).disabled = true; });
      say(i, "Not sent: this review is closed.", "failed");
    }
    else if (status === 503) say(i, "Not sent: Compass could not save it just now. Try again.", "failed");
    else if (status === 400 || status === 404) say(i, "Not sent: " + (why || "Compass refused it") + ".", "failed");
    else say(i, "Not sent: could not reach Compass. Run compass review --serve.", "failed");
  }
  function answer(i, verdict) {
    if (sent[i] === verdict) {
      say(i, words[verdict] + ". Already sent to Compass.", "sent", verdict);
      return;
    }
    var box = panel(i).querySelector("textarea");
    var note = box.value;
    if (verdict === "changes" && !note.trim()) {
      say(i, "Say what should change, then choose Needs changes.", "failed");
      box.focus();
      return;
    }
    say(i, "Sending...", "sending");
    busy(i, true);
    post("verdict", { document: Number(i), verdict: verdict, note: note }).then(function (result) {
      busy(i, false);
      if (result.status !== 200) return failure(i, verdict, result);
      [Number(i)].concat((result.answer && result.answer.documents) || []).forEach(function (at) {
        if (!panel(at)) return;
        markSent(at, verdict);
        say(at, words[verdict] + ". Sent to Compass.", "sent", verdict);
      });
      showBanner({ state: "saved", next: "", text: "__SAVED_WORDS__" });
      tellFrames({ type: "compass-answered", verdict: verdict });
      watchSoon();
    }, function () { busy(i, false); failure(i, verdict, null); }).catch(function () {
      busy(i, false);
      say(i, words[verdict] + ". Sent to Compass.", "sent", verdict);
    });
  }
  function open(i) {
    post("open", { document: Number(i) }).then(function (result) {
      var answer = result.answer || {};
      var why = answer.error ? String(answer.error).replace(/[.\s]+$/, "") : "";
      if (answer.type === "blocked") aside(i, "Not opened: " + (why || "launches are off in this service") + ".");
      else if (result.status === 200) aside(i, "Opened in " + (answer.editor || "your Markdown editor") + ".");
      else aside(i, "Could not open the editor" + (why ? ": " + why : "") + ".");
    }).catch(function () { aside(i, "Could not open the editor: the service did not answer."); });
  }
  var records = {};
  var working = {};
  function recordArea(i) { return panel(i).querySelector(".editor"); }
  function recordBox(i) { return panel(i).querySelector(".editor textarea"); }
__PREVIEW_SCRIPT__
  function recordSay(i, text, phase) {
    var line = panel(i).querySelector(".editor-state");
    if (!line) return;
    line.textContent = text;
    if (phase) line.setAttribute("data-phase", phase); else line.removeAttribute("data-phase");
  }
  function recordShown(i, on) {
    var area = recordArea(i);
    if (area) area.hidden = !on;
    if (on) panel(i).setAttribute("data-editing", ""); else panel(i).removeAttribute("data-editing");
    if (on) drawPreview(i);
  }
  function recordBusy(i, on) {
    working[i] = on;
    ["save-record", "reload-record"].forEach(function (name) {
      var button = panel(i).querySelector("[data-action=" + name + "]");
      if (button) button.disabled = on;
    });
  }
  function recordWhy(result) {
    var answer = result && result.answer;
    return answer && answer.error ? String(answer.error).replace(/[.\s]+$/, "") : "";
  }
  function splitLines(text) {
    var out = [];
    var pattern = /([^\r\n]*)(\r\n|\n|\r|$)/g;
    var found;
    while ((found = pattern.exec(text)) !== null && found[0] !== "") {
      out.push({ text: found[1], eol: found[2] });
      if (found[2] === "") break;
    }
    return out;
  }
  function dominantEol(lines) {
    var counts = {};
    var best = "\n";
    var top = 0;
    lines.forEach(function (line) {
      if (!line.eol) return;
      counts[line.eol] = (counts[line.eol] || 0) + 1;
      if (counts[line.eol] > top) { top = counts[line.eol]; best = line.eol; }
    });
    return best;
  }
  function commonLines(left, right) {
    var rows = left.length + 1;
    var cols = right.length + 1;
    if (rows * cols > 1000000) return [];
    var table = [];
    for (var a = 0; a < rows; a++) table.push(new Array(cols).fill(0));
    for (var x = left.length - 1; x >= 0; x--) {
      for (var y = right.length - 1; y >= 0; y--) {
        table[x][y] = left[x].text === right[y].text ? table[x + 1][y + 1] + 1 : Math.max(table[x + 1][y], table[x][y + 1]);
      }
    }
    var pairs = [];
    var i = 0;
    var j = 0;
    while (i < left.length && j < right.length) {
      if (left[i].text === right[j].text) { pairs.push([i, j]); i++; j++; }
      else if (table[i + 1][j] >= table[i][j + 1]) i++;
      else j++;
    }
    return pairs;
  }
  function asShown(text) { return text.replace(/\r\n?/g, "\n"); }
  function sendable(held, shown) {
    var original = splitLines(held.original);
    var edited = splitLines(shown);
    var fallback = dominantEol(original);
    var head = 0;
    while (head < original.length && head < edited.length && original[head].text === edited[head].text) head++;
    var tailO = original.length;
    var tailE = edited.length;
    while (tailO > head && tailE > head && original[tailO - 1].text === edited[tailE - 1].text) { tailO--; tailE--; }
    var ends = new Array(edited.length);
    var k;
    for (k = 0; k < head; k++) ends[k] = original[k].eol;
    for (k = 0; k < edited.length - tailE; k++) ends[tailE + k] = original[tailO + k].eol;
    var middleO = original.slice(head, tailO);
    var middleE = edited.slice(head, tailE);
    var pairs = commonLines(middleO, middleE).concat([[middleO.length, middleE.length]]);
    var at = 0;
    var to = 0;
    pairs.forEach(function (pair) {
      for (var step = 0; to + step < pair[1]; step++) {
        if (at + step < pair[0]) ends[head + to + step] = middleO[at + step].eol;
      }
      if (pair[0] < middleO.length) ends[head + pair[1]] = middleO[pair[0]].eol;
      at = pair[0] + 1;
      to = pair[1] + 1;
    });
    return edited.map(function (line, n) {
      if (line.eol === "") return line.text;
      return line.text + (ends[n] ? ends[n] : fallback);
    }).join("");
  }
  function unsaved(i) {
    var held = records[i];
    var box = held ? recordBox(i) : null;
    return !!(box && box.value !== held.shown);
  }
  function anyUnsaved() {
    return tabs.some(function (tab) { return unsaved(tab.getAttribute("data-document")); });
  }
  scope.compassUnsaved = anyUnsaved;
  function reviewClosed() {
    syncBand({ state: "closed" });
    if (!anyUnsaved()) { location.reload(); return; }
    closed = true;
    tabs.forEach(function (tab) {
      var i = tab.getAttribute("data-document");
      var edit = panel(i).querySelector("[data-action=edit]");
      var save = panel(i).querySelector("[data-action=save-record]");
      if (edit) edit.disabled = true;
      if (save) save.disabled = true;
      if (unsaved(i)) recordSay(i, "The review is closed, so this text can no longer be saved. It is kept here: copy it if you need it.", "failed");
    });
  }
  function loadRecord(i) {
    if (working[i]) return;
    recordBusy(i, true);
    aside(i, "Loading the record...");
    fetch(base + "/record?document=" + encodeURIComponent(i), { cache: "no-store", referrerPolicy: "no-referrer" })
      .then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (answer) {
          return { status: response.status, answer: answer };
        });
      }).then(function (result) {
        recordBusy(i, false);
        var answer = result.answer;
        if (result.status !== 200 || !answer || typeof answer.text !== "string" || typeof answer.hash !== "string") {
          aside(i, "Could not load the record" + (recordWhy(result) ? ": " + recordWhy(result) : "") + ".");
          return;
        }
        aside(i, "");
        var box = recordBox(i);
        box.value = answer.text;
        records[i] = { hash: answer.hash, shown: box.value, original: answer.text };
        recordShown(i, true);
        recordSay(i, "", "");
        box.focus();
      }).catch(function () { recordBusy(i, false); aside(i, "Could not load the record."); });
  }
  function editRecord(i) {
    if (closed || working[i]) return;
    var box = recordBox(i);
    if (unsaved(i)) {
      recordShown(i, true);
      recordSay(i, "Your unsaved text is back. Save it, or reload to take the record as it is now.", "");
      box.focus();
      return;
    }
    loadRecord(i);
  }
  function recordFailure(i, result) {
    var status = result ? result.status : 0;
    var why = recordWhy(result);
    if (status === 409 && /changed/.test(why)) {
      recordSay(i, "Not saved: the record changed since you opened it. Your text is kept here. " +
        "Choose Discard my text and reload to take the record as it is now.", "failed");
    } else if (status === 409) {
      recordSay(i, "Not saved: Compass is working on your send. Your text is kept here. Try again when it is done.", "failed");
    } else if (status === 410) {
      closed = true;
      reviewClosed();
      recordSay(i, "Not saved: this review is closed. Your text is kept here.", "failed");
    } else if (status === 400 || status === 404 || status === 413 || status === 422) {
      recordSay(i, "Not saved: " + (why || "Compass refused it") + ". Your text is kept here.", "failed");
    } else if (status === 503) {
      recordSay(i, "Not saved: Compass could not write the record just now. Your text is kept here. Try again.", "failed");
    } else {
      recordSay(i, "Not saved: could not reach Compass. Your text is kept here. Run compass review --serve.", "failed");
    }
  }
  function saveRecord(i) {
    var held = records[i];
    var box = recordBox(i);
    if (working[i]) return;
    if (!held) { recordSay(i, "Not saved: the record is not loaded.", "failed"); return; }
    if (!box.value.trim()) {
      recordSay(i, "Not saved: an empty text would empty the record.", "failed");
      return;
    }
    var shown = box.value;
    var text = sendable(held, shown);
    recordSay(i, "Saving...", "sending");
    recordBusy(i, true);
    post("record", { document: Number(i), text: text, base: held.hash }).then(function (result) {
      recordBusy(i, false);
      if (result.status === 200 && result.answer && typeof result.answer.hash === "string") {
        records[i] = { hash: result.answer.hash, shown: shown, original: text };
        recordSay(i, "Saved.", "saved");
        return;
      }
      recordFailure(i, result);
    }, function () { recordBusy(i, false); recordFailure(i, null); });
  }
  function reloadRecord(i) {
    if (working[i]) return;
    delete records[i];
    loadRecord(i);
  }
  var asWidgets = !!(widgets && widgets.fields("done") && widgets.fields("verdict"));
  var plainActions = { open: true, edit: true, "save-record": true, "reload-record": true, "close-record": true };
  Array.prototype.forEach.call(document.querySelectorAll("[data-action]"), function (button) {
    var i = button.getAttribute("data-document");
    var action = button.getAttribute("data-action");
    if (asWidgets && !plainActions[action]) return;
    button.addEventListener("click", function () {
      if (action === "done") finish();
      else if (action === "open") open(i);
      else if (action === "edit") editRecord(i);
      else if (action === "save-record") saveRecord(i);
      else if (action === "reload-record") reloadRecord(i);
      else if (action === "close-record") recordShown(i, false);
      else answer(i, action === "approve" ? "approved" : "changes");
    });
  });
  if (asWidgets) {
    widgets.create({ type: "done", id: "review" }, {
      doc: document, element: doneButton, save: function (record) { if (record.done) finish(); }
    }).draw(doneButton.parentNode);
    Array.prototype.forEach.call(document.querySelectorAll("[role=tabpanel]"), function (section) {
      var i = section.getAttribute("data-document");
      widgets.create({ type: "verdict", id: i }, {
        doc: document, element: section,
        save: function (record) { answer(i, record.choice === "approve" ? "approved" : "changes"); }
      }).draw(section);
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-go=first-question]"), function (link) {
    link.addEventListener("click", function (event) {
      if (event.preventDefault) event.preventDefault();
      goToQuestion(link.getAttribute("data-document"));
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll(".open-questions[data-ids]"), function (line) {
    var section = line.closest ? line.closest("[role=tabpanel]") : null;
    var ids = [];
    try { ids = JSON.parse(line.getAttribute("data-ids")) || []; } catch (e) { ids = []; }
    if (section) openIds[section.getAttribute("data-document")] = ids;
  });
  land();
  heldByQuestions = totalOpen() > 0 && !!doneButton && doneButton.disabled &&
    !(banner && (banner.getAttribute("data-state") === "working" || banner.getAttribute("data-state") === "preparing"));
  var typesElement = document.querySelector("[data-widget-types]");
  if (widgets && typesElement) typesElement.setAttribute("data-widget-types", widgets.types().join(" "));
  var startState = banner ? banner.getAttribute("data-state") : null;
  if (startState === "working" || startState === "preparing" ||
      (doneButton.disabled && !document.body.hasAttribute("data-finished"))) {
    movable = startState === "preparing" || startState === "working";
    watch();
  } else if (startState !== null && startState !== "closed" && startState !== "ready") {
    pollAgain();
  }
  show(tabs.length ? tabs[0].getAttribute("data-document") : 0);
})();
""".replace("__LANDING__", LANDING).replace("__PREVIEW_SCRIPT__", PREVIEW_SCRIPT).replace(
    "__NEXT_LINK__", NEXT_LINK_WORDS).replace("__WAITING_LINK__", WAITING_LINK).replace(
    "__WAITING_SCRIPT__", WAITING_SCRIPT).replace(
    "__BAND_STYLE__", json.dumps(BAND_STYLE)).replace(
    "__VERDICT_APPROVED__", VERDICT_WORDS["approved"]).replace(
    "__VERDICT_CHANGES__", VERDICT_WORDS["changes"]).replace(
    "__FINISH_LABEL__", FINISH_LABEL).replace("__CLOSED_WORDS__", STATE_WORDS["closed"]).replace(
    "__SAVED_WORDS__", STATE_WORDS["saved"])

READ_ONLY_BAR_SCRIPT = r"""
(function () {
  if (typeof navigator !== "undefined" && /Claude\/\d+/.test(navigator.userAgent)) document.documentElement.classList.add("in-claude-app");
  var scope = typeof window !== "undefined" ? window : {};
  var base = location.pathname.replace(/\/+$/, "");
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role=tab]'));
  var closed = document.body.hasAttribute("data-finished");
  function panel(i) { return document.getElementById("panel-" + i); }
  var deckNav = document.querySelector(".deck-nav");
  function shownFrame() {
    return document.querySelector("[role=tabpanel]:not([hidden]) .stage iframe");
  }
  function renderDeck() {
    if (!deckNav) return;
    var frame = shownFrame();
    var seen = frame && frame.deckState;
    deckNav.hidden = !seen;
    if (!seen) return;
    deckNav.querySelector(".deck-count").textContent = seen.sinceOpen ? "" : (seen.count || "");
    deckNav.querySelector("[data-deck=previous]").disabled = !!(seen.sinceOpen || seen.first);
    deckNav.querySelector("[data-deck=next]").disabled = !!(!seen.sinceOpen && seen.last);
    var since = deckNav.querySelector("[data-deck=since]");
    since.hidden = !seen.since;
    since.setAttribute("aria-pressed", seen.sinceOpen ? "true" : "false");
  }
  function show(i) {
    tabs.forEach(function (tab) {
      var on = tab.getAttribute("data-document") === String(i);
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
      panel(tab.getAttribute("data-document")).hidden = !on;
    });
    renderDeck();
  }
  window.addEventListener("message", function (event) {
    var data = event.data;
    if (!data || data.type !== "compass-deck") return;
    Array.prototype.forEach.call(document.querySelectorAll(".stage iframe"), function (frame) {
      if (frame.contentWindow !== event.source) return;
      frame.deckState = data;
      if (!data.hosted) event.source.postMessage({ type: "compass-deck-host" }, "*");
    });
    renderDeck();
  });
  if (deckNav) {
    Array.prototype.forEach.call(deckNav.querySelectorAll("[data-deck]"), function (button) {
      button.addEventListener("click", function () {
        var frame = shownFrame();
        if (frame && frame.contentWindow) {
          frame.contentWindow.postMessage({ type: "compass-deck-command", command: button.getAttribute("data-deck") }, "*");
        }
      });
    });
  }
  tabs.forEach(function (tab, at) {
    tab.addEventListener("click", function () { show(tab.getAttribute("data-document")); });
    tab.addEventListener("keydown", function (event) {
      var to = event.key === "ArrowRight" ? at + 1 : event.key === "ArrowLeft" ? at - 1 : null;
      if (to === null) return;
      to = (to + tabs.length) % tabs.length;
      show(tabs[to].getAttribute("data-document"));
      tabs[to].focus();
      event.preventDefault();
    });
  });
  var closeButton = document.querySelector("[data-action=close]");
  var note = document.querySelector(".done-note");
  function notClosed() {
    if (closeButton) closeButton.disabled = false;
    if (note) note.textContent = "Not closed. Run compass review --serve.";
  }
  if (closeButton && !closed) closeButton.addEventListener("click", function () {
    closeButton.disabled = true;
    fetch(base + "/close", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      cache: "no-store",
      referrerPolicy: "no-referrer"
    }).then(function (response) {
      if (response.status === 200 || response.status === 410) location.reload(); else notClosed();
    }).catch(notClosed);
  });
  function unescapeText(text) {
    return text.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
      .replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
  }
__WAITING_SCRIPT__  // The service tells this page when its review changes (`live`): the bar is read once, so a
  // review closed by time or by a newer request shows as finished. A hidden tab reads on its
  // return, and a read that failed is tried again, further apart each time.
  var delay = 3000;
  var paused = false;
  var waiting = 0;
  function look() {
    if (waiting) { clearTimeout(waiting); waiting = 0; }
    if (document.hidden) { paused = true; return; }
    fetch(base, { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      if (response.status >= 500) throw new Error("not served");
      return response.text();
    }).then(function (text) {
      delay = 3000;
      if (/<body[^>]*data-finished/.test(text)) { location.reload(); return; }
      showWaiting(text);
    }).catch(function () {
      if (waiting) clearTimeout(waiting);
      waiting = setTimeout(look, delay);
      delay = Math.min(delay * 2, 30000);
    });
  }
  if (!closed) scope.compassChanged = look;
  if (document.addEventListener) document.addEventListener("visibilitychange", function () {
    if (!document.hidden && (paused || waiting)) { paused = false; look(); }
  });
  show(tabs.length ? tabs[0].getAttribute("data-document") : 0);
})();
""".replace("__WAITING_SCRIPT__", WAITING_SCRIPT)


FOLLOW_SCRIPT = r"""
(function () {
  if (typeof fetch !== "function" || typeof location === "undefined") return;
  var scope = typeof window !== "undefined" ? window : {};
  var base = location.pathname.replace(/\/+$/, "");
  var letters = "abcdefghijklmnopqrstuvwxyz0123456789";
  // A reload keeps the page's id, so a move queued for the page reaches it: the id is set down
  // when the page is left, and the page that loads at this address in the same tab takes it.
  var slot = "compass-page:" + base;
  var id = "";
  try { id = sessionStorage.getItem(slot) || ""; sessionStorage.removeItem(slot); } catch (error) {}
  while (id.length < 20) id += letters.charAt(Math.floor(Math.random() * letters.length));
  if (scope.addEventListener) scope.addEventListener("pagehide", function () {
    try { sessionStorage.setItem(slot, id); } catch (error) {}
  });
  var notice = null;
  function offer(address) {
    if (!document.createElement || !document.body) return;
    if (!notice) {
      notice = document.createElement("p");
      notice.setAttribute("class", "review-waiting");
      notice.setAttribute("role", "status");
      notice.appendChild(document.createTextNode("__WAITING_WORDS__"));
      var link = document.createElement("a");
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener");
      link.textContent = "__WAITING_LINK__";
      notice.appendChild(link);
      document.body.insertBefore(notice, document.body.firstChild);
    }
    notice.getElementsByTagName("a")[0].setAttribute("href", address);
  }
  var nav = document.querySelector ? document.querySelector(".waiting-on-you") : null;
  // The bar was drawn at version `data-seen` of the waiting list with `data-at` as its review's
  // mark; the answer is news when either differs.
  function address() {
    var query = base + "/live?page=" + id;
    var seen = nav && nav.getAttribute && nav.getAttribute("data-seen");
    var at = nav && nav.getAttribute && nav.getAttribute("data-at");
    if (seen) query += "&seen=" + seen;
    if (at) query += "&at=" + at;
    return query;
  }
  // A request that failed is sent again, in a hidden tab too, further apart each time, and at once
  // when the tab comes into view. `waiting` is the timer of that next try.
  var retry = 1000;
  var waiting = 0;
  function sendAgain() {
    waiting = 0;
    live();
  }
  if (document.addEventListener) document.addEventListener("visibilitychange", function () {
    if (!document.hidden && waiting) { clearTimeout(waiting); sendAgain(); }
  });
  function live() {
    var asked = Date.now();
    fetch(address(), { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      if (!response.ok) throw new Error("refused");
      return response.json();
    }).then(function (answer) {
      retry = 1000;
      var move = answer && answer.move;
      if (typeof move === "string" && /^\/r\/[^\/]+\/[^\/]+$/.test(move)) {
        if (typeof scope.compassUnsaved === "function" && scope.compassUnsaved()) offer(move);
        else { location.replace(move); return; }
      }
      if (answer && answer.changed && nav) {
        nav.setAttribute("data-at", answer.changed);
        if (typeof scope.compassChanged === "function") scope.compassChanged();
      }
      if (answer && answer.waiting && nav) {
        nav.setAttribute("data-seen", String(answer.waiting.seen));
        if (typeof scope.compassWaiting === "function") scope.compassWaiting(answer.waiting);
      }
      if (Date.now() - asked < 250) setTimeout(live, 250); else live();
    }).catch(function () {
      waiting = setTimeout(sendAgain, retry);
      retry = Math.min(retry * 2, 30000);
    });
  }
  live();
})();
""".replace("__WAITING_WORDS__", WAITING_WORDS).replace("__WAITING_LINK__", WAITING_LINK)


CONSOLE_BROWSERS = ("lynx", "w3m", "links", "elinks", "www-browser")


def _is_console_browser(browser):
    """True for a text-mode browser, which cannot render the review page and
    holds the terminal until it exits. The browser's command is judged by its
    first word, so flags (`lynx -dump`) and a quoted or full path
    (`"C:/Program Files/lynx/lynx.exe" -dump`) do not hide it."""
    command = str(getattr(browser, "name", "") or "")
    try:
        words = shlex.split(command, posix=False)
    except ValueError:
        words = command.split()
    program = words[0].strip("\"'") if words else ""
    name = PureWindowsPath(program).name.lower()
    if name.endswith(".exe"):
        name = name[: -len(".exe")]
    return name in CONSOLE_BROWSERS


_STANDARD_GET = webbrowser.get


def find_browser():
    """The browser `webbrowser.get()` finds, or None on a machine with none,
    such as a server or a container, or with only a text-mode browser."""
    # Windows has its own handler for a web address, and `webbrowser.get()`
    # spends about 0.1 s searching the PATH for named browsers before it
    # answers with it.
    if sys.platform == "win32" and webbrowser.get is _STANDARD_GET and not os.environ.get("BROWSER"):
        return os.startfile
    try:
        browser = webbrowser.get()
    except webbrowser.Error:
        return None
    return None if _is_console_browser(browser) else browser


def configuration(document):
    """`({"root", "file_root"}, None)` when `document` sits below a `.compass`
    vault and the machine has a browser, else `(None, reason)`. `root` is the
    folder holding the vault; `file_root` is the vault itself, which the
    request's `file` names are relative to."""
    root = vscode.vault_folder(document)
    if root is None:
        return None, f"no .compass vault contains {document}"
    if not find_browser():
        return None, "this machine has no browser"
    return {"root": root, "file_root": root / ".compass"}, None


def resolve(request, compass_vault):
    """The document `request` names: its `file` under the vault holding
    `compass_vault`, or None."""
    root = vscode.vault_folder(compass_vault)
    if root is None or not isinstance(request.get("file"), str):
        return None
    return root / ".compass" / request["file"]


def has_focus():
    return False


def unconfirmed_fix():
    return "reload the review's address in your browser; if it does not answer, start the service with `compass review --serve`"


def open_browser(url):
    if launchguard.blocked_browser(url):
        return
    webbrowser.open(url)


def deliver(context, request_path):
    """Start the service when none answers, then hand the review to a live page
    of the project (`reviewserve.arrive`), or open its address in the browser
    when no page took it. A service that does not start leaves the request in
    place for the waiter's hint, and one that keeps the project without
    answering is named with the way to stop it."""
    import reviewmachine
    import reviewserve

    request_path = Path(request_path)
    vault = reviewlib.vault_of_request(request_path)

    def report_silent(silent):
        sys.stderr.write("compass review: the review is saved, but its service does not answer; stop it with "
                         f"`compass review --serve --stop`, or end process {silent['pid']} if that gets no answer "
                         "either\n")

    info = reviewmachine.start_selected(vault, report_silent)
    if info is None:
        sys.stderr.write("compass review: the review service did not start; run compass review --serve\n")
        return
    review_id = request_path.name[: -len(".request.json")]
    if reviewserve.arrive(info, review_id):
        return
    open_browser(f"{reviewserve.service_address(info)}/r/{review_id}/{reviewserve.token_for(info['secret'], review_id)}")


def install(compass_vault, shipped_root=None):
    return ""


def installable(compass_vault):
    return False


def pending_step(compass_vault):
    return None


def prepare(compass_vault):
    """Start the service, as `--editor web` asks; one line saying what was
    done."""
    import reviewmachine
    import reviewserve

    info = reviewmachine.start_selected(compass_vault)
    if info is None:
        return "failed: the review service did not start; run compass review --serve"
    return f"the review service answers at {reviewserve.service_address(info)}"


def _without_browser(compass_vault, detail):
    """`("OK", detail, None)` on a machine with a browser. With none, the
    detail names the browser as missing and the Markdown editor reviews open
    in instead; the row is a `WARN` when no Markdown editor is ready or can be
    installed on the first review."""
    if find_browser():
        return "OK", detail, None
    status, editor_detail, _ = reviewlib.editor_report(compass_vault)
    if status == "OK" and editor_detail.startswith("reviews open in"):
        return "OK", f"{detail}; this machine has no browser, so {editor_detail}", None
    if status == "WARN" and "the first review installs it" in editor_detail:
        return "OK", f"{detail}; this machine has no browser, and {editor_detail}", None
    return ("WARN", f"{detail}; this machine has no browser and no Markdown editor is ready, so reviews are "
            "asked in the terminal", "install a browser, or set up a Markdown editor with `compass review --editor`")


def doctor(compass_vault):
    """`(status, detail, fix)` for reviewing in the browser: OK with the service
    address while it answers, OK when no service was ever started (the first
    review starts one), WARN when `serve.json` names a service that does not
    answer or does not hold the project's secret. On a machine with no browser
    the detail also says reviews open in the Markdown editor that takes them,
    and the row is a WARN when no Markdown editor can."""
    import reviewserve

    info = reviewserve.read_own_info(compass_vault)
    if info is None:
        return _without_browser(compass_vault, "starts with the first review")
    address = reviewserve.service_address(info)
    if reviewserve.find_running(compass_vault, takes_fixed=True) is not None:
        return _without_browser(compass_vault, f"the review service answers at {address}")
    return ("WARN", f"serve.json names a service at {address} that does not answer or does not hold this "
            "project's secret", "run `compass review --serve`")


def document_title(path, rel):
    """What a person calls the document at `path`: a `.md` record's frontmatter
    `title`, a page's `<title>`, else the file's name without its extension."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(TITLE_BYTES).decode("utf-8", errors="replace")
    except OSError:
        head = ""
    found = ""
    if rel.lower().endswith(".md"):
        data, _ = vaultlib.parse_frontmatter_text(head)
        found = data.get("title") if isinstance(data.get("title"), str) else ""
    elif rel.lower().endswith(".html"):
        match = _HTML_TITLE.search(head)
        found = html.unescape(match.group(1)) if match else ""
    found = " ".join(found.split())[:TITLE_CHARS]
    return found or PurePosixPath(rel).stem


def _split_name(rel):
    stem, extension = posixpath.splitext(rel)
    return stem, extension.lower()


def pair_documents(documents):
    """The tabs of a review: `documents` (`{"title", "page", "verdict"}` plus
    `"rel"`, the document's name as the review lists it) with each `.md` record
    and the `.html` page of the same folder and name merged into one entry,
    which sits where the earlier of the two was listed. Every entry carries
    `position`, the 0-based position of the document its controls answer (the
    record's, for a pair; the answer covers the page too), `paired`, and
    `open`, the ids of the questions of its page with no answer (the documents'
    `open_questions`, joined for a pair), and
    `settled`: False for a pair whose halves hold different answers, so the
    shown verdict is not yet what a press would send. A pair
    is titled as its record, shows the page, and holds `approved` when both
    halves do, `changes` when either does, else no verdict; the page's `channel`
    goes with its page. A document with no
    `rel`, a record with no page and a page with no record are entries of
    their own."""
    kinds = [_split_name(d["rel"]) if isinstance(d.get("rel"), str) else (None, None) for d in documents]
    pages = {}
    for at, (stem, kind) in enumerate(kinds):
        if kind == ".html":
            pages.setdefault(stem, []).append(at)
    pairs = {}
    for at, (stem, kind) in enumerate(kinds):
        if kind == ".md" and pages.get(stem):
            pairs[at] = pages[stem].pop(0)
    first = {min(record, page): (record, page) for record, page in pairs.items()}
    second = {max(record, page) for record, page in pairs.items()}
    entries = []
    for at, document in enumerate(documents):
        if at in second:
            continue
        if at in first:
            record, page = first[at]
            halves = {documents[record]["verdict"], documents[page]["verdict"]}
            verdict = ("changes" if "changes" in halves else
                       "approved" if halves == {"approved"} else None)
            held = list(documents[record].get("open_questions") or []) + list(documents[page].get("open_questions") or [])
            entries.append({**documents[record], "page": documents[page]["page"],
                            "channel": documents[page].get("channel"), "verdict": verdict,
                            "position": record, "paired": True, "settled": halves == {verdict}, "open": held})
        else:
            entries.append({**document, "position": at, "paired": False, "settled": True,
                            "open": list(document.get("open_questions") or [])})
    return entries


def _tab(position, title, selected):
    return (f'<button type="button" role="tab" id="tab-{position}" aria-controls="panel-{position}" '
            f'aria-selected="{"true" if selected else "false"}" data-document="{position}">'
            f'{html.escape(title)}</button>')


def _build_page_frame(document, title):
    """The sandboxed frame of a document's page. `channel` is the key the bar
    asks of every message of the page (`RELAY_SCRIPT`)."""
    channel = document.get("channel")
    keyed = f' data-channel="{html.escape(channel)}"' if channel else ""
    return (f'<div class="stage"><iframe src="{html.escape(document["page"])}" title="{title}" '
            f'sandbox="{PAGE_SANDBOX}" allow="{PAGE_ALLOW}"{keyed}></iframe></div>')


def _panel(document, question, selected, finished):
    position = document["position"]
    title = html.escape(document["title"])
    if document["page"]:
        stage = _build_page_frame(document, title)
    else:
        stage = (f'<div class="stage"><div class="decision"><span class="callout">You decide</span>'
                 f'<p class="question">{html.escape(question)}</p>'
                 f'<p class="record">{title}</p></div></div>')
    verdict = document["verdict"] if document["verdict"] in VERDICT_WORDS else None
    marked = f' data-phase="sent" data-verdict="{verdict}"' if verdict else ""
    if verdict and not document.get("settled", True):
        marked += ' data-settled="false"'
    held_mark = ' data-sent="true" aria-disabled="true"' if document.get("settled", True) else ""
    sent = VERDICT_WORDS[verdict] if verdict else ""
    held = {word: held_mark if verdict == word else "" for word in VERDICT_WORDS}
    off = " disabled" if finished else ""
    asked = [] if finished else list(document.get("open") or [])
    approve_off = " disabled" if finished or asked else ""
    return (
        f'<section role="tabpanel" id="panel-{position}" aria-labelledby="tab-{position}" '
        f'data-document="{position}"{"" if selected else " hidden"}>{stage}'
        f'<div class="controls"><label><span class="sr">What should change?</span>'
        f'<textarea rows="1" placeholder="What should change" data-document="{position}"{off}></textarea></label>'
        f'<div class="answer">'
        f'<button type="button" class="icon-only" data-action="approve" data-document="{position}" '
        f'aria-label="{APPROVE_LABEL}" title="{APPROVE_LABEL}. {ANSWER_HINT}"{approve_off}{held["approved"]}>{icon_svg("thumbs-up.svg")}</button>'
        f'<button type="button" class="icon-only" data-action="changes" data-document="{position}" '
        f'aria-label="{CHANGES_LABEL}" title="{CHANGES_LABEL}. {ANSWER_HINT}"{off}{held["changes"]}>{icon_svg("pencil-line.svg")}</button>'
        f'</div>'
        f'<button type="button" class="icon-only" data-action="open" data-document="{position}" '
        f'aria-label="Open in your Markdown editor" title="Open in your Markdown editor">{icon_svg("file-pen-line.svg")}</button>'
        f'<button type="button" class="edit-here" data-action="edit" data-document="{position}" '
        f'title="Show the record\'s Markdown here and edit it"{off}>{icon_svg("pencil-line.svg")}{EDIT_LABEL}</button>'
        f'<p class="state" role="status" aria-live="polite"{marked}>{html.escape(sent)}</p>'
        f'{_open_line(asked, "open-questions", position)}'
        f'<p class="aside" role="status"></p>'
        f'</div>'
        f'<div class="editor" hidden data-document="{position}">'
        f'<div class="editor-panes">'
        f'<label><span class="sr">Markdown of this record</span>'
        f'<textarea spellcheck="false" data-document="{position}"></textarea></label>'
        f'<div class="editor-preview" role="region" aria-label="Preview of this Markdown as it will read" '
        f'tabindex="0" data-document="{position}"></div>'
        f'</div>'
        f'<div class="editor-bar">'
        f'<button type="button" data-action="save-record" data-document="{position}">Save</button>'
        f'<button type="button" data-action="reload-record" data-document="{position}" '
        f'title="Replace the text here with the record as it is now">Discard my text and reload</button>'
        f'<button type="button" data-action="close-record" data-document="{position}">Close</button>'
        f'<p class="editor-state" role="status" aria-live="polite"></p>'
        f'</div></div></section>')


def _open_line(ids, name, position):
    """The line that names how many questions are open, with a link to the first;
    hidden and empty when none is. `ids` holds the open question ids."""
    count = len(ids)
    words = reviewlib.open_questions_words(count) if count else ""
    return (f'<p class="{name}" role="status" data-count="{count}" data-ids="{html.escape(json.dumps(ids), quote=True)}"'
            f'{"" if count else " hidden"}><span class="open-words">{html.escape(words)}</span> '
            f'<a href="#" data-go="first-question" data-document="{position}">{OPEN_GO_WORDS}</a></p>')


def _activity_words(activity):
    """`activity`, Compass's own words about its work, on one line and no
    longer than `ACTIVITY_CHARS`; "" for none."""
    if not isinstance(activity, str):
        return ""
    return " ".join(activity.split())[:ACTIVITY_CHARS]


def _state_line(finished, working, activity, following, answer=None, stalled=None):
    """`(state, text, next_url)` of the bar's top line: `closed` for a finished
    review, unless `following` says the human asked for changes
    (`preparing` while `following` has no `url`, `ready` once it has one);
    `working` while Compass answers a send or reports work under way
    (`activity` is not None); `saved` while the human's answer waits for Compass
    to take it and `acting` once Compass took it (`answer` names the state of
    the review state list's answer part); else `open`. `stalled`, `{"state",
    "words", "url"}` for a review that waits on the human, takes the line over
    for a review that is open or preparing its next version; its `url`, the bar
    of the review this one waits behind, is given `LANDING`."""
    words = _activity_words(activity)
    if stalled and not (finished and (following is None or following.get("url"))):
        url = stalled.get("url")
        return stalled["state"], stalled["words"], url + LANDING if url else url
    if finished:
        if following is None:
            return "closed", STATE_WORDS["closed"], None
        url = following.get("url")
        if url:
            return "ready", STATE_WORDS["ready"], url
        return "preparing", STATE_WORDS["preparing"] + (f": {words}" if words else ""), None
    if working or activity is not None:
        return "working", f"Compass is working: {words}" if words else STATE_WORDS["working"], None
    if answer == "saved_waiting":
        return "saved", STATE_WORDS["saved"], None
    if answer == "taken":
        return "acting", STATE_WORDS["acting"], None
    return "open", STATE_WORDS["open"], None


def render_waiting_list(entries, push=None, total=None, own_waits=False):
    """The `<nav class="waiting-on-you">` element for `entries`, each
    `{"title", "url"}`: a heading and one link per entry, to its `url` with
    `LANDING`, hidden and empty when there are none. `push`, `{"seen", "at"}`,
    records the version of the list and the mark of the review the page was
    drawn with. `total` is how many reviews wait, `len(entries)` when not given;
    the first `WAITING_SHOWN` are listed and a button asks for the rest.
    `own_waits` marks that the review of the page waits too, which the script
    counts in the tab title."""
    count = len(entries) if total is None else total
    entries = entries[:WAITING_SHOWN]
    drawn = ' data-own="1"' if own_waits else ""
    if push is not None:
        drawn += f' data-seen="{int(push["seen"])}" data-at="{html.escape(str(push["at"]))}"'
    if not count:
        return f'<nav class="waiting-on-you" data-count="0"{drawn} aria-label="Reviews waiting on you" hidden></nav>'
    items = "".join(f'<li><a href="{html.escape(str(w.get("url", "")) + LANDING)}">'
                    f'{html.escape(str(w.get("title", "")))}</a></li>' for w in entries)
    more = f'<button type="button">{WAITING_MORE}</button>' if count > len(entries) else ""
    return (f'<nav class="waiting-on-you" data-count="{count}"{drawn} aria-label="Reviews waiting on you">'
            f'<p>{html.escape(WAITING_HEAD)} ({count})</p><ul>{items}</ul>{more}</nav>')


def _read_only_panel(document, selected):
    """The tab panel of a page to read: the page's frame, or the document's
    title when it has no page, and no control."""
    position = document["position"]
    title = html.escape(document["title"])
    if document["page"]:
        stage = _build_page_frame(document, title)
    else:
        stage = f'<div class="stage"><div class="decision"><p class="record">{title}</p></div></div>'
    return (f'<section role="tabpanel" id="panel-{position}" aria-labelledby="tab-{position}" '
            f'data-document="{position}"{"" if selected else " hidden"}>{stage}</section>')


def _mark_bar_text(name, text):
    """`text`, a style or script of a bar, after the line by which the review
    service finds it in the asset folder (`MARKS` in `assets.rs`)."""
    return f"/* compass bar: {name} */\n{text}"


def _bar_style(has_band):
    """The style of a bar, with that of its band when it shows one."""
    if has_band:
        return _mark_bar_text("band style", BAR_STYLE)
    return _mark_bar_text("style", BAR_STYLE.replace(BAND_STYLE, ""))


def _bar_script(layer_script):
    """The script of a bar, after `layer_script`, the first text of
    `widget_layer`."""
    return _mark_bar_text("script", "\n".join((layer_script, RELAY_SCRIPT, BAR_SCRIPT, FOLLOW_SCRIPT)))


def _read_only_bar_script():
    """The script of the bar of a page to read."""
    return _mark_bar_text("reading script", f"{READ_ONLY_BAR_SCRIPT}\n{FOLLOW_SCRIPT}")


def _style_tag(text, asset):
    return f"<style>{text}</style>" if asset is None else f'<link rel="stylesheet" href="{asset("css", text)}">'


def _script_tag(text, asset):
    return f"<script>{text}</script>" if asset is None else f'<script src="{asset("js", text)}"></script>'


def _read_only_bar_html(question, documents, finished, project, waiting, push=None, waiting_count=None, asset=None):
    """The bar of a page to read (see `bar_html`): the title, the tabs, a state
    line that reads "To read: nothing to answer" (or the closed words once the
    review ended), the slide controls of a deck page and Close. It holds no
    control that answers and loads no note layer."""
    ask = " ".join(question.split()) if isinstance(question, str) and question.strip() else UNTITLED_READING
    entries = pair_documents(documents)
    tabs = "".join(_tab(d["position"], d["title"], i == 0) for i, d in enumerate(entries))
    panels = "".join(_read_only_panel(d, i == 0) for i, d in enumerate(entries))
    state = "closed" if finished else "to_read"
    words = STATE_WORDS[state]
    banner = (f'<p class="review-state" role="status" title="{html.escape(words)}" data-state="{state}">'
              f'{html.escape(words)}</p>')
    heading = f'<h1 class="review-title" title="{html.escape(ask)}">{html.escape(ask)}</h1>'
    note = (f'<p class="finished" role="status">{html.escape(STATE_WORDS["closed"])}</p>' if finished else
            '<p class="done-note" role="status"></p>')
    off = " disabled" if finished else ""
    close = (f'<div class="finish"><button type="button" data-action="close" aria-label="{CLOSE_LABEL}" '
             f'title="{CLOSE_LABEL}. {CLOSE_HINT}"{off}>{icon_svg("circle-x.svg")}{CLOSE_LABEL}</button>{note}</div>')
    name = project.strip() if isinstance(project, str) else ""
    origin = (f'<p class="project" title="Project folder: {html.escape(name)}">{html.escape(name)}</p>'
              if name else "")
    tab_title = f"{name} - {ask}" if name else ask
    entries_waiting = [w for w in (waiting or []) if isinstance(w, dict)]
    total = len(entries_waiting) if waiting_count is None else waiting_count
    if total:
        tab_title = f"({total} waiting) {tab_title}"
    marked = " data-finished" if finished else ""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(tab_title)}</title>{_style_tag(_bar_style(False), asset)}</head>'
            f'<body{marked} data-read-only><header class="top">{heading}{origin}{banner}'
            f'<div role="tablist" aria-label="Documents of this page">{tabs}</div>'
            f'<span class="spacer"></span>{DECK_NAV}{close}</header>'
            f'{render_waiting_list(entries_waiting, push, total)}{panels}'
            f'{_script_tag(_read_only_bar_script(), asset)}</body></html>')


def bar_html(question, documents, finished=False, working=False, activity=None, following=None, project=None,
              waiting=None, answer=None, push=None, waiting_count=None, read_only=False, stalled=None,
              own_waits=False, asset=None):
    """The review bar page. `question` is the review's title, or None;
    `documents` lists, in review order, `{"title", "page", "verdict", "rel"}`:
    the document's name, the route of its page or None, its current verdict
    word or None, and (optional) its name as the review lists it, by which a
    record and its page become one tab (`pair_documents`). `finished` marks a
    closed review: the top line and the bar say "Review finished: closed,
    read-only", and Finish review, Approve this document and Needs changes are
    off. `working` switches Finish review off while Compass answers a send.
    `activity` is the text of Compass's `working` status, "" when it has none
    and None when it reports no work. `following` is, for a closed review whose
    human asked for changes, `{"url": None}` while the next version is being
    prepared and `{"url": <route of its bar>}` once it exists; None otherwise.
    `answer` is the state of the human's answer, `saved_waiting` or `taken`, or
    None; the top line then holds the words of that state in place of "Ready for
    you". `stalled` is `{"state": "stopped" | "handed_off" | "unheard",
    "words", "url"}` when Compass does not work on the review, with the route of
    the bar it waits behind as `url`; None otherwise.
    `project` is the name of the project folder the review came from, or None:
    it shows at the start of the top line and of the tab title, and never as a
    path.
    A document with a page may hold `channel`, the key its frame's messages
    carry (`RELAY_SCRIPT`).
    `waiting` lists the other reviews that wait on the human, newest first, as
    `{"title", "url"}`: each becomes a link in the "Waiting on you" list. The
    tab title opens with the count of every review that waits, theirs and, with
    `own_waits`, this one. The list element is always present and hidden when
    empty, so the script can fill it. `waiting_count` is how many others wait
    when `waiting` holds only the newest of them.
    `read_only` draws the bar of a page to read instead: see
    `_read_only_bar_html`; `working`, `activity`, `following`, `answer` and
    `own_waits` are not used.
    With `asset`, the style and the script are not written into the page:
    `asset(extension, text)` keeps `text` and returns the address the page loads
    it from. Every text goes through `html.escape`."""
    if read_only:
        return _read_only_bar_html(question, documents, finished, project, waiting, push, waiting_count, asset)
    ask = " ".join(question.split()) if isinstance(question, str) and question.strip() else UNTITLED_QUESTION
    entries = pair_documents(documents)
    tabs = "".join(_tab(d["position"], d["title"], i == 0) for i, d in enumerate(entries))
    panels = "".join(_panel(d, ask, i == 0, finished) for i, d in enumerate(entries))
    asked = [] if finished else [(d["position"], i) for d in entries for i in d.get("open") or []]
    off = " disabled" if finished or working or asked else ""
    note = (f'<p class="finished" role="status">{html.escape(STATE_WORDS["closed"])}</p>' if finished else
            '<p class="done-note" role="status">Compass is working on your send.</p>' if working else
            '<p class="done-note" role="status"></p>')
    tip = FINISH_LABEL if finished else f"{FINISH_LABEL}. {FINISH_HINT}"
    done = (f'<div class="finish" data-open-words="{html.escape(reviewlib.open_questions_words("{n}"), quote=True)}"><button type="button" class="icon-only" data-action="done" '
            f'aria-label="{FINISH_LABEL}" title="{tip}"{off}>{icon_svg("square-check.svg")}</button>'
            f'{_open_line([i for _, i in asked], "open-questions-all", asked[0][0] if asked else 0)}{note}</div>')
    marked = " data-finished" if finished else ""
    state, words, url = _state_line(finished, working, activity, following, answer, stalled)
    link = WAITING_LINK if state == "handed_off" else NEXT_LINK_WORDS
    if url:
        target = html.escape(url)
        banner = (f'<p class="review-state" role="status" title="{html.escape(words)}" data-state="{state}" '
                  f'data-next="{target}">'
                  f'{html.escape(words)} <a href="{target}">{html.escape(link)}</a></p>')
    else:
        banner = (f'<p class="review-state" role="status" title="{html.escape(words)}" data-state="{state}">'
                  f'{html.escape(words)}</p>')
    heading = (f'<h1 class="review-title" title="{html.escape(ask)}">{html.escape(ask)}</h1>'
               if any(d["paired"] for d in entries) else "")
    band = ('<div class="review-band" role="status"><span>Compass is working</span></div>'
            if state in ("working", "preparing") else "")
    layer_script, widget_names = widget_layer()
    types = html.escape(" ".join(widget_names), quote=True)
    name = project.strip() if isinstance(project, str) else ""
    origin = (f'<p class="project" title="Project folder: {html.escape(name)}">{html.escape(name)}</p>'
              if name else "")
    tab_title = f"{name} - {ask}" if name else ask
    entries_waiting = [w for w in (waiting or []) if isinstance(w, dict)]
    total = len(entries_waiting) if waiting_count is None else waiting_count
    waits = total + bool(own_waits)
    if waits:
        tab_title = f"({waits} waiting) {tab_title}"
    waiting_list = render_waiting_list(entries_waiting, push, total, own_waits)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(tab_title)}</title>'
            f'{_style_tag(_bar_style(bool(band)), asset)}</head><body{marked}>'
            f'{band}<header class="top">{heading}{origin}{banner}'
            f'<div role="tablist" aria-label="Documents of this review">{tabs}</div>'
            f'<span class="spacer"></span>{DECK_NAV}{done}</header>'
            f'{waiting_list}{panels}<div hidden data-widget-types="{types}"></div>'
            f'{_script_tag(_bar_script(layer_script), asset)}</body></html>')


# -- the asset folder of the review service -----------------------------------

# The icons of the bar's own controls; those of a deck's are in `DECK_NAV`.
BAR_ICONS = ("thumbs-up.svg", "pencil-line.svg", "file-pen-line.svg", "circle-x.svg", "square-check.svg")


def _build_words(types):
    """What `words.json` holds: the words, limits, icons and file types that the
    review service shows or applies. `types` are the widget type names."""
    import reviewfiles
    import reviewserve

    return {
        "states": STATE_WORDS,
        "verdicts": VERDICT_WORDS,
        # What the state list says of a review that waits on the human; `{title}`
        # stands for the review that a handed-off one waits behind.
        "waiting_states": {state: reviewlib.word_status({"state": state, "title": "{title}"})
                           for state in ("stopped", "session_gone", "handed_off", "unheard")},
        # `{n}` stands for the count.
        "open_questions": reviewlib.open_questions_words("{n}"),
        "open_question": reviewlib.open_questions_words(1),
        "untitled_question": UNTITLED_QUESTION,
        "untitled_reading": UNTITLED_READING,
        "close_label": CLOSE_LABEL,
        "close_hint": CLOSE_HINT,
        "next_link": NEXT_LINK_WORDS,
        "waiting_head": WAITING_HEAD,
        "waiting_more": WAITING_MORE,
        "waiting_words": WAITING_WORDS,
        "waiting_link": WAITING_LINK,
        "approve_label": APPROVE_LABEL,
        "changes_label": CHANGES_LABEL,
        "answer_hint": ANSWER_HINT,
        "edit_label": EDIT_LABEL,
        "finish_label": FINISH_LABEL,
        "finish_hint": FINISH_HINT,
        "open_go_words": OPEN_GO_WORDS,
        "unreachable": UNREACHABLE_WORDS,
        "unread": reviewserve.UNREAD_WORDS,
        "landing": LANDING,
        "limits": {"waiting_shown": WAITING_SHOWN, "title_bytes": TITLE_BYTES, "title_chars": TITLE_CHARS,
                   "activity_chars": ACTIVITY_CHARS},
        "page_sandbox": PAGE_SANDBOX,
        "page_allow": PAGE_ALLOW,
        "deck_nav": DECK_NAV,
        "icons": {name.partition(".")[0]: icon_svg(name) for name in BAR_ICONS},
        "widget_types": types,
        "file_types": reviewfiles.TYPES,
    }


def _build_assets():
    """`{name: bytes}` of the asset folder but its record. ValueError when the
    state list is not sound or Node does not give the widget names."""
    import reviewfiles
    import reviewserve

    reviewlib.load_machine(reviewserve.MACHINE_FILE)
    types = registry_types()
    if not types:
        raise ValueError("Node gives no widget names: it is not on the PATH, or it cannot run the note layer with "
                         "the widgets")

    def read(*paths):
        return script_text("\n".join(path.read_text(encoding="utf-8") for path in paths))

    texts = {"page.js": read(reviewserve.MACHINE_FILE, reviewserve.LAYER_FILE, reviewserve.WIDGETS_FILE,
                             reviewserve.CHARACTER_FILE),
             "reading.js": read(reviewserve.MACHINE_FILE, reviewserve.CHARACTER_FILE),
             "redirect.js": script_text(reviewserve.REDIRECT_SCRIPT), "host.js": script_text(reviewserve.HOST_SCRIPT),
             "read-only.js": script_text(reviewserve.READ_ONLY_SCRIPT), "base.js": reviewfiles.BASE_SCRIPT}
    for extension, text in (("css", _bar_style(False)), ("css", _bar_style(True)),
                            ("js", _bar_script(widget_layer()[0])), ("js", _read_only_bar_script())):
        texts[f"{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}.{extension}"] = text
    texts["words.json"] = json.dumps(_build_words(types), ensure_ascii=False, indent=2) + "\n"
    return {name: text.encode("utf-8") for name, text in texts.items()}


def _read_source_stamp():
    """The code stamp of the plugin's sources, in the form `manifest.json` gives
    a binary's: the commit of the checkout, its time, and for uncommitted
    sources the time of their newest edit."""
    plugin = Path(__file__).resolve().parents[2]

    def run_git(*args):
        done = subprocess.run(["git", "-C", str(plugin), *args], capture_output=True, text=True, encoding="utf-8",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode:
            raise ValueError(f"git {args[0]} gives no code stamp of {plugin}: {done.stderr.strip()}")
        return done.stdout

    commit, at = run_git("log", "-1", "--format=%H %ct").split()
    listed = run_git("ls-files", "-z", "--modified", "--others", "--exclude-standard", "--",
                     str(plugin / "cli"), str(LAYER_DIR))
    changed = [path for path in (plugin / name for name in listed.split("\0") if name) if path.is_file()]
    return {"commit": commit, "time": int(at),
            "edited": int(max(path.stat().st_mtime for path in changed)) if changed else ""}


def write_assets(folder, stamp=None):
    """Replace the content of `folder`, made when absent, by what the review
    service shows and does not decide:

        page.js, reading.js        the scripts of a review's page and of a page to read
        redirect.js, host.js,
        read-only.js, base.js      the scripts beside them
        <16 hex>.css               the style of a bar and that of a bar with a band, named by their
                                   SHA-256; the first line of each says which it is
        <16 hex>.js                the scripts of the bar and of the bar of a page to read, named
                                   and marked likewise
        words.json                 `_build_words`
        assets.json                `{"digest", "stamp"}`: the digest of the other files
                                   (`reviewmachine.compute_assets_digest`), and `stamp`, that of the
                                   sources when None

    ValueError or OSError, with `folder` as it was, when the state list is not
    sound, Node does not give the widget names, or `folder` holds files and is no
    asset folder. An OSError of a write leaves it partly written."""
    import reviewmachine

    folder = Path(folder)
    if folder.is_dir() and any(folder.iterdir()) and not (folder / reviewmachine.ASSETS_RECORD).is_file():
        raise ValueError(f"{folder} holds files and is no asset folder")
    files = _build_assets()
    record = {"digest": reviewmachine.compute_assets_digest(files), "stamp": stamp or _read_source_stamp()}
    files[reviewmachine.ASSETS_RECORD] = (json.dumps(record, indent=2) + "\n").encode("utf-8")
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    for path in folder.iterdir():
        if path.name not in files:
            path.unlink()
